"""What the token lets the integration do, read from the rights Lekto names in GET /auth/me.

Why it is built so: .knowledge/architecture/homeassistant-reasons-setup.md.
"""

from enum import StrEnum
from typing import TYPE_CHECKING, Final

from .const import REQUIRED_RIGHTS

if TYPE_CHECKING:
    from collections.abc import Iterable


class Capability(StrEnum):
    """A function of the integration that the token may lack."""

    DIAGNOSTICS = "diagnostics"
    EVENTS = "events"
    NAMES = "names"
    SPACES = "spaces"
    UPLOAD = "upload"
    MAIL = "mail"
    DOCUMENTS = "documents"


RIGHTS: Final[dict[Capability, frozenset[str]]] = {
    Capability.DIAGNOSTICS: frozenset({"system:read"}),
    Capability.EVENTS: frozenset({"documents:read", "admin:documents_all"}),
    Capability.NAMES: frozenset({"master_data:read"}),
    Capability.SPACES: frozenset({"spaces:read", "admin:documents_all"}),
    Capability.UPLOAD: frozenset({"documents:upload"}),
    Capability.MAIL: frozenset({"system:read", "system:write", "manage:intake"}),
    # The rights of the events, as a capability of its own.
    Capability.DOCUMENTS: frozenset({"documents:read", "admin:documents_all"}),
}

# Rights that had another name, with the one an older Lekto gives them; either counts.
FORMER_NAMES: Final[dict[str, str]] = {"manage:intake": "admin:mailboxes"}

# The entities each capability brings; the repair removes them from the entity registry.
# A capability without entities raises no repair.
ENTITY_KEYS: Final[dict[Capability, frozenset[str]]] = {
    Capability.DIAGNOSTICS: frozenset(
        {
            "jobs_failed",
            "jobs_due",
            "worker_last_started",
            "search_queued",
            "classifier_confirmed_since",
            "update",
        }
    ),
    Capability.EVENTS: frozenset({"document"}),
}


def rights_text(rights: Iterable[str]) -> str:
    """Write ``rights`` as a message names them, sorted; a renamed one by both names."""
    return ", ".join(
        sorted(
            f"{FORMER_NAMES[right]} / {right}" if right in FORMER_NAMES else right
            for right in rights
        )
    )


def missing_rights(rights: Iterable[str]) -> list[str]:
    """Return the rights the integration cannot do without that ``rights`` lack, sorted."""
    return sorted(REQUIRED_RIGHTS.difference(rights))


def capabilities(rights: Iterable[str]) -> frozenset[Capability]:
    """Return the capabilities ``rights`` give."""
    given = set(rights)
    given |= {right for right, former in FORMER_NAMES.items() if former in given}
    return frozenset(capability for capability, needs in RIGHTS.items() if needs <= given)
