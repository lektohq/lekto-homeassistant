"""The coordinator of the Lekto integration: the household's numbers, every 60 seconds.

Why it is built so: .knowledge/architecture/homeassistant-reasons-stream.md.
"""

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
        ClassifierStatusOutAny,
        Health,
        InboxSummaryOut,
        JobsSummaryOut,
        MeAny,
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
    classifier: ClassifierStatusOutAny | None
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
        """Return Lekto's own state; raise where the token may not read it."""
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
        me: MeAny,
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
        """Set the entry up again when Lekto names other rights than at setup."""
        # One check at a time, and none once a reload is planned.
        if self._checking or self._reload_planned:
            return
        # A call that comes while Lekto is asked returns above.
        self._checking = True
        try:
            me = await self.client.auth.me()
        except LektoError:
            return
        finally:
            self._checking = False
        changed = missing_rights(me.rights) or capabilities(me.rights) != self.capabilities
        # No second reload when one was planned meanwhile.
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
        # Another version of Lekto than at the last fetch: set up again.
        before = self.data.diagnostics if self.data else None
        if (
            diagnostics is not None
            and before is not None
            and diagnostics.version.lekto_version != before.version.lekto_version
            and not self._reload_planned
        ):
            self._plan_reload()
        # Numbers back after a failed fetch: a lost stream tries at once.
        if not self.last_update_success:
            self.stream.wake()
        return LektoData(inbox=inbox, documents=count.total, health=health, diagnostics=diagnostics)

    def _wait(self, err: LektoError) -> float | None:
        """Return the wait Lekto asks for, a day at most, or None where the interval stays."""
        if not isinstance(err, LektoRateLimitError) or err.retry_after is None:
            return None
        wait = min(err.retry_after, RETRY_AFTER_MAX)
        # At setup any wait counts, later only one longer than the interval.
        return wait if not self.data or wait > UPDATE_INTERVAL.total_seconds() else None

    async def _diagnostics(self) -> tuple[LektoDiagnostics | None, dict[str, LektoServerError]]:
        """Fetch the state of the jobs, the services and the versions, if the token may.

        The services that did not answer come with their error.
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
        """Return the answer of a request, or the error of a service that does not answer."""
        try:
            return await request
        except LektoServerError as err:
            return err

    def _log_services(self, silent: dict[str, LektoServerError]) -> None:
        """Say once that a service stopped answering, and once that it is back.

        Called only after a fetch that worked as a whole.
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
    """Return ``lekto_too_old`` for a request Lekto does not take yet, else ``key``."""
    return "lekto_too_old" if isinstance(err, LektoUnsupportedError) else key
