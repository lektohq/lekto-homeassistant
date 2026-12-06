"""The names of Lekto's contacts, document types, tags and spaces, fetched and kept.

Why it is built so: .knowledge/architecture/homeassistant-reasons-actions.md.
"""

import asyncio
import logging
from enum import StrEnum
from time import monotonic
from typing import TYPE_CHECKING, Final, Protocol

from pylekto import LektoError
from pylekto.models import SpaceOut

from .capabilities import Capability

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection, Sequence
    from uuid import UUID

    from pylekto import LektoClient

_LOGGER = logging.getLogger(__name__)

MAX_AGE: Final = 3600.0
# An unknown name fetches the names again, at most once in this many seconds.
MIN_AGE: Final = 60.0


class Kind(StrEnum):
    """What a name stands for."""

    CONTACT = "contact"
    DOCUMENT_TYPE = "document_type"
    TAG = "tag"
    SPACE = "space"


# The fields of a document that Lekto names by id, and what each stands for.
FIELD_KINDS: Final = {
    "contact": Kind.CONTACT,
    "document_type": Kind.DOCUMENT_TYPE,
    "tags": Kind.TAG,
    "space": Kind.SPACE,
}
NEEDS: Final = {
    Kind.CONTACT: Capability.NAMES,
    Kind.DOCUMENT_TYPE: Capability.NAMES,
    Kind.TAG: Capability.NAMES,
    Kind.SPACE: Capability.SPACES,
}


class _Named(Protocol):
    """What the names read of a model of pylekto's lists."""

    @property
    def id(self) -> UUID: ...

    @property
    def name(self) -> str: ...


class _Document(Protocol):
    """The ids a model of a document names."""

    @property
    def contact_id(self) -> UUID | None: ...

    @property
    def document_type_id(self) -> UUID | None: ...

    @property
    def space_id(self) -> UUID | None: ...

    @property
    def tag_ids(self) -> Sequence[UUID]: ...


class LektoNames:
    """The names of one instance, fetched when needed and at most hourly."""

    def __init__(self, client: LektoClient, capabilities: frozenset[Capability]) -> None:
        """Keep the client; only kinds the token may list are fetched."""
        self._client = client
        self._capabilities = capabilities
        self._names: dict[Kind, dict[UUID, str]] = {}
        self._fetched: dict[Kind, float] = {}
        self._failed: dict[Kind, tuple[float, LektoError]] = {}
        # Callers at the same time fetch once.
        self._locks = {kind: asyncio.Lock() for kind in Kind}

    def may(self, kind: Kind) -> bool:
        """Whether the token may list the names of ``kind``."""
        return NEEDS[kind] in self._capabilities

    async def ids(self, kind: Kind, name: str) -> list[UUID]:
        """Return the ids of everything of ``kind`` called ``name``, whatever its case.

        A name not found fetches the names again, unless they were fetched a minute ago. Where
        Lekto could not be asked, its error is raised.
        """
        found = self._ids(await self._get(kind, MAX_AGE), name)
        if not found:
            found = self._ids(await self._get(kind, MIN_AGE), name)
        if not found and kind in self._failed:
            raise self._failed[kind][1].with_traceback(None)
        return found

    async def name(self, kind: Kind, item_id: UUID) -> str | None:
        """Return the name of ``item_id``, or None if Lekto does not know it (any more)."""
        names = await self._get(kind, MAX_AGE)
        if item_id not in names:
            names = await self._get(kind, MIN_AGE)
        return names.get(item_id)

    async def load(self) -> None:
        """Fetch every kind the token may list."""
        for kind in Kind:
            if not self.may(kind):
                continue
            # A kind that cannot be fetched now is fetched when first needed.
            try:
                await self._get(kind, MAX_AGE)
            except LektoError as err:
                _LOGGER.debug("Could not fetch the names of kind %s: %s", kind, err)

    @staticmethod
    def _ids(names: dict[UUID, str], name: str) -> list[UUID]:
        wanted = name.casefold()
        return [item_id for item_id, known in names.items() if known.casefold() == wanted]

    async def _get(self, kind: Kind, max_age: float) -> dict[UUID, str]:
        async with self._locks[kind]:
            now = monotonic()
            stale = kind not in self._fetched or now - self._fetched[kind] > max_age
            # A refusing Lekto is asked again after a minute, not on every call.
            failed_lately = kind in self._failed and now - self._failed[kind][0] <= MIN_AGE
            if stale and not failed_lately:
                try:
                    items: Sequence[_Named] = await self._lists()[kind]()
                except LektoError as err:
                    # The names known from before stay.
                    self._failed[kind] = (monotonic(), err)
                    _LOGGER.debug("Could not fetch the names of kind %s again: %s", kind, err)
                else:
                    self._names[kind] = {item.id: _label(item) for item in items}
                    self._fetched[kind] = monotonic()
                    self._failed.pop(kind, None)
                    _LOGGER.debug("Fetched %d names of kind %s", len(items), kind)
            if kind not in self._names:
                # Without names from before, the error of the last fetch is raised.
                raise self._failed[kind][1].with_traceback(None)
            return self._names[kind]

    def _lists(self) -> dict[Kind, Callable[[], Awaitable[Sequence[_Named]]]]:
        client = self._client
        return {
            Kind.CONTACT: client.contacts.list,
            Kind.DOCUMENT_TYPE: client.document_types.list,
            # Only the tags of documents, no groups or topics.
            Kind.TAG: lambda: client.tags.list(scope="document"),
            # Every space of the household, not only the token's user's.
            Kind.SPACE: lambda: client.spaces.list(all_users=True),
        }


def _label(item: _Named) -> str:
    """Return an item's name; a personal space goes by its user's."""
    if isinstance(item, SpaceOut) and item.personal_of is not None:
        for member in item.members:
            if member.user_id == item.personal_of:
                return member.display_name or member.username
    return item.name


async def name_or_none(names: LektoNames, kind: Kind, item_id: UUID) -> str | None:
    """Return the name of ``item_id``, or None also when Lekto cannot give it now."""
    try:
        return await names.name(kind, item_id)
    except LektoError:
        return None


async def document_names(
    names: LektoNames, document: _Document, wanted: Collection[str]
) -> tuple[dict[str, str | None], list[str] | None]:
    """Return the names behind a document's ids: of its ``wanted`` single fields, and of its tags.

    A name Lekto does not know, cannot give now or may not give to this token is None, and left
    out of the tags. The tags are None when they are not wanted or the token may not list them.
    """
    item_ids = {
        "contact": document.contact_id,
        "document_type": document.document_type_id,
        "space": document.space_id,
    }
    single: dict[str, str | None] = {}
    for field, item_id in item_ids.items():
        kind = FIELD_KINDS[field]
        if field in wanted:
            single[field] = (
                await name_or_none(names, kind, item_id)
                if item_id is not None and names.may(kind)
                else None
            )
    if "tags" not in wanted or not names.may(Kind.TAG):
        return single, None
    tags = [await name_or_none(names, Kind.TAG, tag_id) for tag_id in document.tag_ids]
    return single, [tag for tag in tags if tag is not None]
