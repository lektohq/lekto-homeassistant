"""The event stream of the Lekto integration: what happens to documents, as it happens.

Why it is built so: .knowledge/architecture/homeassistant-reasons-stream.md.
"""

import logging
from asyncio import Timeout, sleep, timeout
from contextlib import suppress
from time import monotonic
from typing import TYPE_CHECKING, Final

from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pylekto import (
    LektoAuthenticationError,
    LektoError,
    LektoForbiddenError,
    LektoRateLimitError,
)

from .const import DOMAIN, RETRY_AFTER_MAX

if TYPE_CHECKING:
    from pylekto.models import EventMessage

    from .coordinator import LektoConfigEntry, LektoCoordinator

_LOGGER = logging.getLogger(__name__)

RETRY_FIRST: Final = 5.0
RETRY_LAST: Final = 300.0

# The events after which the numbers are fetched again.
COUNTED: Final = frozenset(
    {
        "document.received",
        "document.filed",
        "document.review_required",
        "document.lane_changed",
        "document.confirmed",
        "document.moved",
        # Into the trash and back out of it (Lekto 0.22.0); deleted is then for good.
        "document.trashed",
        "document.restored",
        "document.deleted",
        # Hidden and shown again (Lekto 0.23.0): a hidden document counts nowhere.
        "document.hidden",
        "document.unhidden",
    }
)


def signal(entry: LektoConfigEntry) -> str:
    """Return the dispatcher signal the entry's events go out on."""
    return f"{DOMAIN}_{entry.entry_id}_event"


def connection_signal(entry: LektoConfigEntry) -> str:
    """Return the dispatcher signal that goes out when the entry's stream is lost or flows again."""
    return f"{DOMAIN}_{entry.entry_id}_stream"


class LektoStream:
    """Lekto's events of one entry: passed on as they come, the stream connected again when lost."""

    def __init__(self, coordinator: LektoCoordinator) -> None:
        """Start without a connection; ``listen`` makes it."""
        self._coordinator = coordinator
        self._retry = RETRY_FIRST
        self._lost = False
        self._since = 0.0
        self._waiting: Timeout | None = None
        self.connected = False

    async def listen(self) -> None:
        """Listen to Lekto's events until the entry unloads, connecting again when the stream ends.

        The numbers are fetched again before each new connection.
        """
        try:
            await self._listen()
        except Exception:
            # An unexpected error ends the listening; the stream counts as lost.
            self._lose("an unexpected error")
            raise

    async def _listen(self) -> None:
        coordinator = self._coordinator
        while True:
            asked = False
            try:
                async for event in coordinator.client.events.listen(on_connected=self._flows):
                    self._handle(event)
            except LektoAuthenticationError as err:
                self._lose(err)
                coordinator.config_entry.async_start_reauth(coordinator.hass)
                return
            except LektoForbiddenError as err:
                self._lose(err)
                await coordinator.reload_if_rights_changed()
            except LektoRateLimitError as err:
                self._lose(err)
                self._retry = max(self._retry, min(err.retry_after or 0, RETRY_AFTER_MAX))
                asked = True
            except LektoError as err:
                self._lose(err)
            else:
                self._lose("Lekto ended it")
            woken = await self._pause(asked=asked)
            self._retry = min(self._retry * 2, RETRY_LAST)
            # No fetch after a wait the numbers ended.
            if not woken:
                await coordinator.async_request_refresh()

    async def _pause(self, *, asked: bool) -> bool:
        """Wait before the next try and say whether ``wake`` cut it short.

        A wait Lekto asked for is not cut short.
        """
        if asked:
            await sleep(self._retry)
            return False
        # A timeout that never comes by itself: wake() reschedules it to end the wait now.
        try:
            with suppress(TimeoutError):
                async with timeout(None) as waiting:
                    self._waiting = waiting
                    await sleep(self._retry)
            return waiting.expired()
        finally:
            self._waiting = None

    @callback
    def wake(self) -> None:
        """End the wait before the next try."""
        if self._waiting is not None and not self._waiting.expired():
            self._waiting.reschedule(0)

    @callback
    def _flows(self) -> None:
        """Take pylekto's sign that the stream flows."""
        self._since = monotonic()
        if self._lost:
            _LOGGER.info("The event stream is back")
            self._lost = False
        self._set_connected(connected=True)

    def _lose(self, reason: object) -> None:
        """One line in the log for each loss, however many tries it takes to come back."""
        # The wait starts short again after a stream that flowed for a while.
        if self.connected and monotonic() - self._since > RETRY_FIRST:
            self._retry = RETRY_FIRST
        if not self._lost:
            _LOGGER.info("Lost the event stream: %s", reason)
            self._lost = True
        self._set_connected(connected=False)

    def _set_connected(self, *, connected: bool) -> None:
        """Send the signal of the connection only when it changes."""
        if connected == self.connected:
            return
        self.connected = connected
        coordinator = self._coordinator
        async_dispatcher_send(coordinator.hass, connection_signal(coordinator.config_entry))

    def _handle(self, event: EventMessage) -> None:
        """Send every event out, and fetch the numbers again for one that changes them."""
        coordinator = self._coordinator
        entry = coordinator.config_entry
        async_dispatcher_send(coordinator.hass, signal(entry), event)
        if event.type in COUNTED:
            entry.async_create_task(coordinator.hass, coordinator.async_request_refresh())
