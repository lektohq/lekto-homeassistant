"""The event stream: events pass on, the numbers follow, the stream comes back."""

import asyncio
import logging
import time
from contextlib import suppress
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from pylekto import (
    LektoAuthenticationError,
    LektoConnectionError,
    LektoError,
    LektoForbiddenError,
    LektoRateLimitError,
    LektoTimeoutError,
)
from pylekto.models import EventMessage, Problem
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.lekto.const import DOMAIN, RETRY_AFTER_MAX
from custom_components.lekto.coordinator import UPDATE_INTERVAL, LektoCoordinator
from custom_components.lekto.names import MAX_AGE
from custom_components.lekto.stream import RETRY_FIRST, RETRY_LAST, connection_signal, signal

from . import setup_integration
from .const import event, me, streams

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry

pytestmark = pytest.mark.stream

ROOT = Path(__file__).parent.parent


def _logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "custom_components.lekto.stream"
    ]


async def _set_up(hass: HomeAssistant, config_entry: MockConfigEntry) -> list[EventMessage]:
    received: list[EventMessage] = []
    config_entry.add_to_hass(hass)

    @callback
    def take(message: EventMessage) -> None:
        received.append(message)

    async_dispatcher_connect(hass, signal(config_entry), take)
    await setup_integration(hass, config_entry)
    return received


@pytest.mark.parametrize(
    ("message", "fetches"),
    [
        (event("document.received"), 1),
        (event("document.filed"), 1),
        (event("document.review_required", lane="yellow"), 1),
        (event("document.lane_changed", lane="red"), 1),
        (event("document.confirmed"), 1),
        (event("document.moved"), 1),
        (event("document.deleted"), 1),
        (event("document.node_started", node="ocr", run=1), 0),
    ],
    ids=lambda value: value.type if isinstance(value, EventMessage) else None,
)
async def test_events(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    message: EventMessage,
    fetches: int,
) -> None:
    """Every event passes on; one that changes the numbers fetches them again."""
    lekto.events.listen.side_effect = streams([message])

    received = await _set_up(hass, config_entry)

    assert received == [message]
    assert lekto.inbox.summary.await_count == 1 + fetches
    assert await hass.config_entries.async_unload(config_entry.entry_id)


async def test_reconnect(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A lost stream is logged once, connected again with growing waits, and its return logged."""
    lost = LektoConnectionError("refused")
    lekto.events.listen.side_effect = streams(lost, lost, [])

    with (
        caplog.at_level(logging.INFO, "custom_components.lekto.stream"),
        patch("custom_components.lekto.stream.sleep", AsyncMock()) as sleep,
        patch.object(LektoCoordinator, "async_request_refresh", AsyncMock()) as refresh,
    ):
        received = await _set_up(hass, config_entry)

    assert [call.args[0] for call in sleep.await_args_list] == [RETRY_FIRST, RETRY_FIRST * 2]
    assert refresh.await_count == 2
    assert _logged(caplog) == ["Lost the event stream: refused", "The event stream is back"]
    assert received == []
    assert await hass.config_entries.async_unload(config_entry.entry_id)


async def test_second_loss_logged(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A stream lost again after it came back is logged again, and so is its return."""
    lekto.events.listen.side_effect = streams(
        LektoConnectionError("refused"), [LektoConnectionError("broken off")], []
    )

    with (
        caplog.at_level(logging.INFO, "custom_components.lekto.stream"),
        patch("custom_components.lekto.stream.sleep", AsyncMock()),
    ):
        await _set_up(hass, config_entry)

    assert _logged(caplog) == [
        "Lost the event stream: refused",
        "The event stream is back",
        "Lost the event stream: broken off",
        "The event stream is back",
    ]
    assert await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    "loss",
    [
        [],
        [LektoConnectionError("broken off")],
        LektoRateLimitError(Problem(title="Too Many Requests", status=429), 42.0),
        LektoForbiddenError(Problem(title="Forbidden", status=403)),
    ],
    ids=["ended", "broken off", "rate limited", "forbidden"],
)
async def test_every_loss_logged(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
    loss: list[EventMessage | Exception] | Exception,
) -> None:
    """However the stream is lost, the log says so once, and once that it is back."""
    lekto.events.listen.side_effect = streams(loss, [])
    failure = loss[0] if isinstance(loss, list) and loss else loss
    reason = "Lekto ended it" if isinstance(failure, list) else str(failure)

    with (
        caplog.at_level(logging.INFO, "custom_components.lekto.stream"),
        patch("custom_components.lekto.stream.sleep", AsyncMock()),
    ):
        await _set_up(hass, config_entry)

    assert _logged(caplog) == [f"Lost the event stream: {reason}", "The event stream is back"]
    assert await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    "lost", [LektoConnectionError("refused"), LektoTimeoutError("no answer in time")]
)
async def test_reconnect_waits_at_most(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    lost: LektoError,
) -> None:
    """Each try that fails waits twice as long, however long the try took, up to the longest."""
    failing = streams(*([lost] * 9), [event("document.filed")])

    def listen(**arguments: Any) -> AsyncIterator[EventMessage]:
        # pylekto gives a connection up after ten seconds: longer than the first wait.
        freezer.tick(10)
        return failing(**arguments)

    lekto.events.listen.side_effect = listen

    with patch("custom_components.lekto.stream.sleep", AsyncMock()) as sleep:
        await _set_up(hass, config_entry)

    waits = [call.args[0] for call in sleep.await_args_list]
    assert waits[:3] == [RETRY_FIRST, RETRY_FIRST * 2, RETRY_FIRST * 4]
    assert waits[-2:] == [RETRY_LAST, RETRY_LAST]
    assert await hass.config_entries.async_unload(config_entry.entry_id)


async def test_refused(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A token Lekto does not accept ends the stream for good, logged, and asks for a new one."""
    lekto.events.listen.side_effect = streams(
        LektoAuthenticationError(Problem(title="Unauthorized", status=401))
    )

    with caplog.at_level(logging.INFO, "custom_components.lekto.stream"):
        await _set_up(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert lekto.events.listen.call_count == 1
    assert _logged(caplog) == ["Lost the event stream: 401 Unauthorized"]
    state = hass.states.get("event.lekto_document")
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_cancelled_is_no_loss(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unloading or stopping cancels the listening, which is no loss.

    A loss at shutdown would turn the entity unavailable, and its last event could not be restored.
    """
    lekto.events.listen.side_effect = streams([event("document.received")])

    with caplog.at_level(logging.INFO, "custom_components.lekto.stream"):
        await _set_up(hass, config_entry)
        stream = config_entry.runtime_data.stream
        assert await hass.config_entries.async_unload(config_entry.entry_id)
        await hass.async_block_till_done()

    assert stream.connected
    assert _logged(caplog) == []


async def test_stream_ends_with_its_entry(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """One stream is open after setup and after a reload, none after unloading.

    A stream left open by a reload would pass every event on once more, and Lekto refuses a
    user's streams beyond its limit.
    """
    open_streams: list[int] = []

    async def stream(
        *, on_connected: Callable[[], None], **_filters: object
    ) -> AsyncIterator[EventMessage]:
        open_streams.append(1)
        try:
            on_connected()
            await asyncio.Event().wait()
            yield event("document.received")
        finally:
            open_streams.pop()

    lekto.events.listen.side_effect = stream
    await setup_integration(hass, config_entry)
    assert len(open_streams) == 1

    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert len(open_streams) == 1

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert open_streams == []


async def test_unexpected_error(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """An error that is none of pylekto's ends the listening; the stream counts as lost then."""
    lekto.connect.return_value = me(rights=["admin:count_all", "documents:count"])
    lekto.events.listen.side_effect = streams([RuntimeError("a bug")])
    await setup_integration(hass, config_entry)
    stream = config_entry.runtime_data.stream
    seen: list[bool] = []

    @callback
    def note() -> None:
        seen.append(stream.connected)

    async_dispatcher_connect(hass, connection_signal(config_entry), note)

    with pytest.raises(RuntimeError, match="a bug"):
        await stream.listen()

    assert seen == [True, False]


async def test_flowing_stream_resets_wait(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After a stream that flowed a while the wait starts short again, not after one that broke."""
    lost = LektoConnectionError("refused")
    lekto.events.listen.side_effect = streams(
        lost, lost, [60.0, lost], [RETRY_FIRST, lost], [lost], [], [], passes=freezer.tick
    )

    with patch("custom_components.lekto.stream.sleep", AsyncMock()) as sleep:
        await _set_up(hass, config_entry)

    waits = [call.args[0] for call in sleep.await_args_list]
    assert waits == [
        RETRY_FIRST,
        RETRY_FIRST * 2,
        RETRY_FIRST,
        RETRY_FIRST * 2,
        RETRY_FIRST * 4,
        RETRY_FIRST * 8,
    ]
    assert await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    ("retry_after", "waited"), [(42.0, 42.0), (864000.0, RETRY_AFTER_MAX), (None, RETRY_FIRST)]
)
async def test_rate_limited(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    retry_after: float | None,
    waited: float,
) -> None:
    """Lekto's Retry-After stretches the wait, for a day at most."""
    lekto.events.listen.side_effect = streams(
        LektoRateLimitError(Problem(title="Too Many Requests", status=429), retry_after),
        [event("document.filed")],
    )

    with patch("custom_components.lekto.stream.sleep", AsyncMock()) as sleep:
        await _set_up(hass, config_entry)

    assert [call.args[0] for call in sleep.await_args_list] == [waited]
    assert await hass.config_entries.async_unload(config_entry.entry_id)


async def _flows_after_numbers(hass: HomeAssistant, entry: MockConfigEntry, within: float) -> bool:
    """Fetch the numbers and say whether the stream flows again ``within`` seconds."""
    flows = asyncio.Event()

    @callback
    def note() -> None:
        flows.set()

    async_dispatcher_connect(hass, connection_signal(entry), note)
    await entry.runtime_data.async_refresh()
    # The stream is a background task, which Home Assistant's waiting leaves out.
    with suppress(TimeoutError):
        async with asyncio.timeout(within):
            await flows.wait()
    return flows.is_set()


async def test_numbers_end_the_wait(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Numbers back after a failed fetch show Lekto answers: the stream tries at once."""
    lekto.events.listen.side_effect = streams(LektoConnectionError("refused"), [])

    with (
        patch("custom_components.lekto.stream.sleep", lambda _: asyncio.Event().wait()),
        patch.object(LektoCoordinator, "async_request_refresh", AsyncMock()) as refresh,
    ):
        await _set_up(hass, config_entry)
        assert not config_entry.runtime_data.stream.connected
        lekto.inbox.summary.side_effect = LektoConnectionError("refused")
        await config_entry.runtime_data.async_refresh()
        lekto.inbox.summary.side_effect = None

        assert await _flows_after_numbers(hass, config_entry, within=1)

    assert lekto.events.listen.call_count == 2
    # The numbers that woke the stream are not fetched a second time before the try.
    refresh.assert_not_awaited()
    assert await hass.config_entries.async_unload(config_entry.entry_id)


async def test_stream_held_by_a_proxy(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Numbers that keep coming do not hasten a stream that a proxy holds back."""
    tries: list[float] = []

    class Held:
        def __aiter__(self) -> Held:
            return self

        async def __anext__(self) -> EventMessage:
            tries.append(time.monotonic())
            await asyncio.sleep(30)
            msg = "read timed out"
            raise LektoTimeoutError(msg)

    lekto.events.listen.side_effect = lambda **_filters: Held()
    await setup_integration(hass, config_entry)
    for _ in range(30 * 12):
        freezer.tick(5)
        async_fire_time_changed(hass)
        for _ in range(20):
            await asyncio.sleep(0)
        await hass.async_block_till_done()

    gaps = [round(later - earlier) for earlier, later in pairwise(tries)]
    assert gaps == [35, 40, 50, 70, 110, 190, 330, 330, 330]
    # The sensors' own fetches are one a minute; each try adds at most one.
    assert lekto.inbox.summary.await_count <= 31 + len(tries)
    assert await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    ("loss", "numbers"),
    [
        (LektoConnectionError("refused"), (LektoConnectionError("refused"),)),
        (LektoConnectionError("refused"), (None,)),
        (
            LektoRateLimitError(Problem(title="Too Many Requests", status=429), 42.0),
            (LektoConnectionError("refused"), None),
        ),
    ],
    ids=["numbers fail", "numbers never failed", "Lekto asked to wait"],
)
async def test_wait_not_ended(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    loss: LektoError,
    numbers: tuple[LektoError | None, ...],
) -> None:
    """Numbers that fail or never failed end no wait, nor do they end one Lekto asked for."""
    lekto.events.listen.side_effect = streams(loss, [])

    with patch("custom_components.lekto.stream.sleep", lambda _: asyncio.Event().wait()):
        await _set_up(hass, config_entry)
        # Numbers that fail and come back would wake a wait that Lekto did not ask for.
        for before in numbers[:-1]:
            lekto.inbox.summary.side_effect = before
            await config_entry.runtime_data.async_refresh()
        lekto.inbox.summary.side_effect = numbers[-1]

        assert not await _flows_after_numbers(hass, config_entry, within=0.1)

    assert lekto.events.listen.call_count == 1
    assert await hass.config_entries.async_unload(config_entry.entry_id)


async def test_numbers_fetched_after_a_wait_lekto_asked_for(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """After the wait of a 429 the numbers are fetched before the next try, as after any wait."""
    order: list[str] = []
    listen = streams(LektoRateLimitError(Problem(title="Too Many Requests", status=429), 42.0), [])

    def listening(**kwargs: object) -> object:
        order.append("listen")
        return listen(**kwargs)

    async def wait(_: float) -> None:
        order.append("wait")

    async def fetch(_: object) -> None:
        order.append("fetch")

    lekto.events.listen.side_effect = listening

    with (
        patch("custom_components.lekto.stream.sleep", wait),
        patch.object(LektoCoordinator, "async_request_refresh", fetch),
    ):
        await _set_up(hass, config_entry)

    assert order == ["listen", "wait", "fetch", "listen"]
    assert await hass.config_entries.async_unload(config_entry.entry_id)


@pytest.mark.parametrize(
    ("path", "phrase", "constant", "seconds"),
    [
        ("README.md", "updated every 60 seconds", UPDATE_INTERVAL.total_seconds(), 60),
        ("docs/sensors.md", "fetched every 60 seconds", UPDATE_INTERVAL.total_seconds(), 60),
        ("docs/sensors.md", "Lekto found, every 60 seconds", UPDATE_INTERVAL.total_seconds(), 60),
        ("docs/limitations.md", "Numbers every 60 seconds", UPDATE_INTERVAL.total_seconds(), 60),
        ("docs/troubleshooting.md", "up to a minute after", UPDATE_INTERVAL.total_seconds(), 60),
        ("docs/events.md", "fetches at most hourly", MAX_AGE, 3600),
        ("docs/troubleshooting.md", "five seconds after a stream", RETRY_FIRST, 5),
        ("docs/troubleshooting.md", "up to five minutes", RETRY_LAST, 300),
        ("docs/sensors.md", "up to five minutes", RETRY_LAST, 300),
        ("docs/troubleshooting.md", "a day at most", RETRY_AFTER_MAX, 86400),
    ],
)
def test_documented_times(path: str, phrase: str, constant: float, seconds: float) -> None:
    """Each time the documentation names is the one the code waits."""
    text = " ".join((ROOT / path).read_text(encoding="utf-8").split())

    assert phrase in text
    assert constant == seconds
