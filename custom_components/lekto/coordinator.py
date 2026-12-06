"""The coordinator of the Lekto integration: the household's numbers, every 60 seconds."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Final, override

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from pylekto import (
    LektoAuthenticationError,
    LektoError,
    LektoForbiddenError,
    LektoRateLimitError,
    LektoServerError,
    LektoUnsupportedError,
)

from .capabilities import Capability, capabilities, missing_rights
from .const import DOMAIN, RETRY_AFTER_MAX
from .names import LektoNames
from .stream import LektoStream

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from homeassistant.core import HomeAssistant
    from pylekto import LektoClient
    from pylekto.models import (
        ClassifierStatusOut,
        Health,
        InboxSummaryOut,
        JobsSummaryOut,
        Me,
        SearchStatusOut,
        VersionOut,
    )

_LOGGER = logging.getLogger(__name__)

UPDATE_INTERVAL: Final = timedelta(seconds=60)

SERVICES: Final = ("search index", "classifier")

type LektoConfigEntry = ConfigEntry[LektoCoordinator]


@dataclass(frozen=True)
class LektoDiagnostics:
    """The state of Lekto's jobs and services and its versions: what ``system:read`` opens."""

    jobs: JobsSummaryOut
    search: SearchStatusOut | None
    classifier: ClassifierStatusOut | None
    version: VersionOut


@dataclass(frozen=True)
class LektoData:
    """The numbers of every user's documents, and Lekto's own state where the token may read it."""

    inbox: InboxSummaryOut
    documents: int
    health: Health
    diagnostics: LektoDiagnostics | None

    @property
    def system(self) -> LektoDiagnostics:
        """Return Lekto's own state, for the entities that exist only where the token reads it."""
        if self.diagnostics is None:
            msg = "Lekto's state is fetched only with the right system:read"
            raise RuntimeError(msg)
        return self.diagnostics


class LektoCoordinator(DataUpdateCoordinator[LektoData]):
    """Fetch the numbers of the whole household from one Lekto instance."""

    config_entry: LektoConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: LektoConfigEntry,
        client: LektoClient,
        me: Me,
        given: frozenset[Capability],
    ) -> None:
        """Keep the client and what Lekto said about itself when it connected."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.instance_id = str(me.instance_id)
        self.lekto_version = me.lekto_version
        self.api_version = me.api_version
        self.rights = sorted(me.rights)
        self.capabilities = given
        self.names = LektoNames(client, given)
        self.stream = LektoStream(self)
        self._checking = False
        self._reload_planned = False
        self._missing: set[str] = set()

    async def reload_if_rights_changed(self) -> None:
        """Set the entry up again when Lekto names other rights than at setup.

        A refused request alone does not tell; reloading on it could loop.
        """
        # The stream and the numbers may both be refused at once; one check is enough.
        if self._checking or self._reload_planned:
            return
        # Set before asking: the second refusal comes while Lekto still answers the first.
        self._checking = True
        try:
            me = await self.client.auth.me()
        except LektoError:
            return
        finally:
            self._checking = False
        changed = missing_rights(me.rights) or capabilities(me.rights) != self.capabilities
        # An update seen while the check ran has planned the reload already.
        if changed and not self._reload_planned:
            self._plan_reload()

    def _plan_reload(self) -> None:
        """Set the entry up again, once however many reasons come."""
        self._reload_planned = True
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    @override
    async def _async_update_data(self) -> LektoData:
        """Fetch the inbox's summary, the count of documents and the state of the services."""
        try:
            inbox, count, health, (diagnostics, silent) = await asyncio.gather(
                self.client.inbox.summary(all_users=True),
                self.client.documents.count(all_users=True),
                self.client.health.get(),
                self._diagnostics(),
            )
        except LektoAuthenticationError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except LektoError as err:
            if isinstance(err, LektoForbiddenError):
                await self.reload_if_rights_changed()
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key=too_old_or(err, "update_failed"),
                translation_placeholders={"error": str(err)},
                retry_after=self._wait(err),
            ) from err
        self._log_services(silent)
        # An updated Lekto may speak another API: set up again. So do replicas that take turns.
        before = self.data.diagnostics if self.data else None
        if (
            diagnostics is not None
            and before is not None
            and diagnostics.version.lekto_version != before.version.lekto_version
            and not self._reload_planned
        ):
            self._plan_reload()
        # Numbers back after a failed fetch: a lost stream tries at once, as events missed are lost.
        if not self.last_update_success:
            self.stream.wake()
        return LektoData(inbox=inbox, documents=count.total, health=health, diagnostics=diagnostics)

    def _wait(self, err: LektoError) -> float | None:
        """Take Lekto's wait only where it cannot hasten the fetches, and for a day at most."""
        if not isinstance(err, LektoRateLimitError) or err.retry_after is None:
            return None
        wait = min(err.retry_after, RETRY_AFTER_MAX)
        # At setup the wait only delays the next try; later it stands in place of the interval.
        return wait if not self.data or wait > UPDATE_INTERVAL.total_seconds() else None

    async def _diagnostics(self) -> tuple[LektoDiagnostics | None, dict[str, LektoServerError]]:
        """Fetch the state of the jobs, the services and the versions, if the token may.

        The services that did not answer come with their error, as the log waits for the rest.
        """
        if Capability.DIAGNOSTICS not in self.capabilities:
            return None, {}
        jobs, search, classifier, version = await asyncio.gather(
            self.client.jobs.summary(),
            self._unless_missing(self.client.search.status()),
            self._unless_missing(self.client.classifier.status()),
            self.client.version.get(),
        )
        silent = {
            service: answer
            for service, answer in zip(SERVICES, (search, classifier), strict=True)
            if isinstance(answer, LektoServerError)
        }
        diagnostics = LektoDiagnostics(
            jobs=jobs,
            search=None if isinstance(search, LektoServerError) else search,
            classifier=None if isinstance(classifier, LektoServerError) else classifier,
            version=version,
        )
        return diagnostics, silent

    async def _unless_missing[T](self, request: Awaitable[T]) -> T | LektoServerError:
        """Lekto runs without a search index or a classifier, and answers 503 for them then."""
        try:
            return await request
        except LektoServerError as err:
            return err

    def _log_services(self, silent: dict[str, LektoServerError]) -> None:
        """Say once that a service stopped answering, and once that it is back.

        Only a fetch that worked as a whole says so: while Lekto is down as a whole, Home
        Assistant's own line is the one.
        """
        for service in SERVICES:
            if (err := silent.get(service)) is not None:
                if service not in self._missing:
                    self._missing.add(service)
                    _LOGGER.info("Lekto's %s does not answer: %s", service, err)
            elif service in self._missing:
                self._missing.discard(service)
                _LOGGER.info("Lekto's %s answers again", service)


def too_old_or(err: LektoError, key: str) -> str:
    """Name a request the connected Lekto does not take yet apart: updating Lekto fixes it."""
    return "lekto_too_old" if isinstance(err, LektoUnsupportedError) else key
