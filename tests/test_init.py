"""Setting up and unloading the integration."""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.loader import async_get_integration
from pylekto import (
    LektoApiError,
    LektoAuthenticationError,
    LektoConflictError,
    LektoConnectionError,
    LektoError,
    LektoForbiddenError,
    LektoNotFoundError,
    LektoRateLimitError,
    LektoResponseError,
    LektoServerError,
    LektoTimeoutError,
    LektoUnsupportedError,
    LektoValidationError,
    WebhookVerificationError,
)
from pylekto.models import Problem
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.lekto import connect_error
from custom_components.lekto.const import DOMAIN, MINIMUM_LEKTO

from . import next_update, setup_integration
from .const import ENTRY_DATA, INSTANCE_ID, NEW_URL, TOKEN, URL, me

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
    from pylekto.models import Me

# Each of pylekto's errors with what connecting names it: another server's refusal leads
# elsewhere, a busy or failing one may be Lekto.
CONNECT_ERRORS: list[tuple[LektoError, str]] = [
    (LektoError("surprise"), "cannot_connect"),
    (LektoConnectionError("refused"), "cannot_connect"),
    (LektoTimeoutError("timed out"), "cannot_connect"),
    (LektoResponseError("no instance_id"), "unsupported"),
    (LektoApiError(Problem(title="Method Not Allowed", status=405)), "unsupported"),
    (LektoAuthenticationError(Problem(title="Unauthorized", status=401)), "invalid_auth"),
    (LektoForbiddenError(Problem(title="Forbidden", status=403)), "missing_rights"),
    (LektoNotFoundError(Problem(title="Not Found", status=404)), "unsupported"),
    (LektoConflictError(Problem(title="Conflict", status=409)), "unsupported"),
    (LektoValidationError(Problem(title="Unprocessable Content", status=422)), "unsupported"),
    (LektoRateLimitError(Problem(title="Too Many Requests", status=429), None), "cannot_connect"),
    (LektoServerError(Problem(title="Bad Gateway", status=502)), "cannot_connect"),
    (LektoUnsupportedError("needs Lekto 0.20.0"), "cannot_connect"),
    (WebhookVerificationError("unsigned"), "cannot_connect"),
]


# What the setup makes of each error: a later try, no further try, or a new token.
SETUP_STATES: dict[type[LektoError], ConfigEntryState] = {
    LektoError: ConfigEntryState.SETUP_RETRY,
    LektoConnectionError: ConfigEntryState.SETUP_RETRY,
    LektoTimeoutError: ConfigEntryState.SETUP_RETRY,
    LektoResponseError: ConfigEntryState.SETUP_ERROR,
    LektoApiError: ConfigEntryState.SETUP_RETRY,
    LektoAuthenticationError: ConfigEntryState.SETUP_ERROR,
    LektoForbiddenError: ConfigEntryState.SETUP_ERROR,
    LektoNotFoundError: ConfigEntryState.SETUP_RETRY,
    LektoConflictError: ConfigEntryState.SETUP_RETRY,
    LektoValidationError: ConfigEntryState.SETUP_RETRY,
    LektoRateLimitError: ConfigEntryState.SETUP_RETRY,
    LektoServerError: ConfigEntryState.SETUP_RETRY,
    LektoUnsupportedError: ConfigEntryState.SETUP_RETRY,
    WebhookVerificationError: ConfigEntryState.SETUP_RETRY,
}


def _subclasses(cls: type[LektoError]) -> set[type[LektoError]]:
    """Return a class with every class below it."""
    return {cls}.union(*(_subclasses(sub) for sub in cls.__subclasses__()))


async def test_integration(hass: HomeAssistant) -> None:
    """The manifest names the integration as a custom one of this repository."""
    integration = await async_get_integration(hass, DOMAIN)

    assert integration.name == "Lekto"
    assert not integration.is_built_in
    assert integration.pkg_path == "custom_components.lekto"


def test_connect_errors_cover_pylekto() -> None:
    """Every error pylekto has is named below, so that a new one gets a key on purpose."""
    named = {type(error) for error, _ in CONNECT_ERRORS}

    assert named == _subclasses(LektoError)


def test_setup_states_cover_pylekto() -> None:
    """Every error pylekto has is named with what the setup makes of it."""
    assert set(SETUP_STATES) == _subclasses(LektoError)


@pytest.mark.parametrize(("error", "key"), CONNECT_ERRORS)
def test_connect_error(error: LektoError, key: str) -> None:
    """Each error of connecting gets the key of its flows' error and setup message."""
    assert connect_error(error) == key


async def test_setup_and_unload(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The entry connects, keeps the client in its coordinator and unloads again."""
    assert await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data.client is lekto

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    unloaded = hass.config_entries.async_get_entry(config_entry.entry_id)
    assert unloaded is not None
    assert unloaded.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            LektoAuthenticationError(Problem(title="Unauthorized", status=401)),
            (ConfigEntryState.SETUP_ERROR, "invalid_auth", None),
        ),
        (
            LektoForbiddenError(Problem(title="Forbidden", status=403)),
            (
                ConfigEntryState.SETUP_ERROR,
                "missing_rights",
                {"rights": "admin:count_all, documents:count"},
            ),
        ),
        (
            LektoResponseError("no instance_id"),
            (ConfigEntryState.SETUP_ERROR, "unsupported", {"minimum": MINIMUM_LEKTO}),
        ),
        (
            LektoNotFoundError(Problem(title="Not Found", status=404)),
            (ConfigEntryState.SETUP_RETRY, "unsupported", {"minimum": MINIMUM_LEKTO}),
        ),
        (
            LektoConnectionError("refused"),
            (ConfigEntryState.SETUP_RETRY, "cannot_connect", None),
        ),
    ],
)
async def test_setup_error(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    error: Exception,
    expected: tuple[ConfigEntryState, str, dict[str, str] | None],
) -> None:
    """A revoked token or a server that is no Lekto fails the setup; an unreachable one retries."""
    lekto.connect.side_effect = error

    await setup_integration(hass, config_entry)

    assert (
        config_entry.state,
        config_entry.error_reason_translation_key,
        config_entry.error_reason_translation_placeholders,
    ) == expected


@pytest.mark.parametrize("error", [error for error, _ in CONNECT_ERRORS], ids=repr)
async def test_setup_state_per_error(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    error: LektoError,
) -> None:
    """Only an answer that is no Lekto's, or a refused token, ends the setup for good."""
    lekto.connect.side_effect = error

    await setup_integration(hass, config_entry)

    assert config_entry.state is SETUP_STATES[type(error)]


async def test_setup_retries_a_refusal_while_lekto_starts(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A proxy answers 404 until Lekto is healthy: the entry loads by itself, with its message."""
    lekto.connect.side_effect = [
        LektoNotFoundError(Problem(title="Not Found", status=404)),
        lekto.connect.return_value,
    ]
    await setup_integration(hass, config_entry)
    waiting = (config_entry.state, config_entry.error_reason_translation_key)
    assert waiting == (ConfigEntryState.SETUP_RETRY, "unsupported")
    assert config_entry.error_reason_translation_placeholders == {"minimum": MINIMUM_LEKTO}

    await next_update(hass, freezer)

    assert config_entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (me(instance_id="0195f3c2-7a10-7c4e-9b1d-2f6a8e4c1dff"), ("wrong_instance", None)),
        (
            me(rights=["documents:count"]),
            ("missing_rights", {"rights": "admin:count_all"}),
        ),
    ],
)
async def test_setup_no_longer_fits(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    answer: Me,
    expected: tuple[str, dict[str, str] | None],
) -> None:
    """Another instance behind the address, or a token without the rights, fails the setup."""
    lekto.connect.return_value = answer

    await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert (
        config_entry.error_reason_translation_key,
        config_entry.error_reason_translation_placeholders,
    ) == expected


@pytest.mark.parametrize(
    ("error", "answer"),
    [
        (LektoAuthenticationError(Problem(title="Unauthorized", status=401)), None),
        (LektoForbiddenError(Problem(title="Forbidden", status=403)), None),
        (None, me(rights=["documents:read"])),
    ],
)
async def test_setup_starts_reauth(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    error: Exception | None,
    answer: Me | None,
) -> None:
    """A refused token, or one without the rights, asks for a new token."""
    lekto.connect.side_effect = error
    if answer is not None:
        lekto.connect.return_value = answer

    await setup_integration(hass, config_entry)

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_reconfigure_repairs_wrong_instance(
    hass: HomeAssistant, lekto_class: MagicMock, config_entry: MockConfigEntry
) -> None:
    """An entry whose address leads to another instance sets up after reconfiguring it."""
    lekto = lekto_class.return_value
    lekto.connect.return_value = me(instance_id="0195f3c2-7a10-7c4e-9b1d-2f6a8e4c1dff")
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR

    lekto.connect.return_value = me()
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: NEW_URL, CONF_VERIFY_SSL: True}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    reloaded = hass.config_entries.async_get_entry(config_entry.entry_id)
    assert reloaded is not None
    assert reloaded.state is ConfigEntryState.LOADED
    assert lekto_class.call_args.args == (NEW_URL, TOKEN)


async def test_setup_address_with_user(
    hass: HomeAssistant, lekto_class: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """An entry whose address names a user fails as a wrong address and sends nothing."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Lekto",
        unique_id=INSTANCE_ID,
        data=ENTRY_DATA | {CONF_URL: "https://jane:madeup@lekto.example.com"},
    )

    await setup_integration(hass, entry)

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "url_with_user"
    lekto_class.assert_not_called()
    assert {type(record.exc_info[1]) for record in caplog.records if record.exc_info} == {
        ConfigEntryError
    }

    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: URL, CONF_VERIFY_SSL: True}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    reloaded = hass.config_entries.async_get_entry(entry.entry_id)
    assert reloaded is not None
    assert reloaded.state is ConfigEntryState.LOADED


async def test_setup_token_refused(
    hass: HomeAssistant, lekto: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """An entry whose token no header carries fails as a refused token and asks for a new one."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Lekto",
        unique_id=INSTANCE_ID,
        data=ENTRY_DATA | {CONF_API_TOKEN: "lekto_madeup TokenForTests"},
    )

    await setup_integration(hass, entry)

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "invalid_auth"
    lekto.connect.assert_not_awaited()
    assert {type(record.exc_info[1]) for record in caplog.records if record.exc_info} <= {
        ConfigEntryAuthFailed
    }
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


@pytest.mark.parametrize("where", ["connect", "numbers"])
async def test_setup_rate_limited(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    where: str,
) -> None:
    """Refused for a while at setup, the next try waits as long as Lekto asks, however short."""
    limited = LektoRateLimitError(Problem(title="Too Many Requests", status=429), 30.0)
    if where == "connect":
        lekto.connect.side_effect = limited
    else:
        lekto.inbox.summary.side_effect = limited
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    tried = lekto.connect.await_count

    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert lekto.connect.await_count == tried
    freezer.tick(timedelta(seconds=20))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert lekto.connect.await_count == tried + 1


# What Lekto asks a client to wait, and how long the next try waits: a day at most, else as usual.
WAITS = [(3600.0, 3600), (3 * 86400.0, 86400), (None, 5)]


@pytest.mark.parametrize("asked", WAITS)
async def test_setup_rate_limited_connecting(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    asked: tuple[float | None, int],
) -> None:
    """Refused when connecting, the next try waits as asked, a day at most, else as usual."""
    retry_after, wait = asked
    lekto.connect.side_effect = LektoRateLimitError(
        Problem(title="Too Many Requests", status=429), retry_after
    )
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert config_entry.error_reason_translation_key == "cannot_connect"

    freezer.tick(timedelta(seconds=wait - 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert lekto.connect.await_count == 1
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert lekto.connect.await_count == 2
