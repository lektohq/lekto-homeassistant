"""The repair that tells when Lekto is too old for the integration; a newer one runs on."""

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pylekto import API_VERSION, LektoResponseError, LektoUnsupportedError
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.lekto.const import DOMAIN, MINIMUM_LEKTO

from . import setup_integration
from .const import me, version

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory


ISSUE = "{}_lekto_older"


def _api(lekto: MagicMock, api_version: str) -> None:
    lekto.connect.return_value = me(api_version=api_version)
    lekto.auth.me.return_value = me(api_version=api_version)


@pytest.mark.parametrize("api_version", ["0.1", "0.2.1"])
async def test_repair(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry, api_version: str
) -> None:
    """An older Lekto, or an unreadable API version, raises a repair; the integration goes on."""
    _api(lekto, api_version)

    await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id))
    assert issue is not None
    assert issue.translation_key == "lekto_older"
    assert not issue.is_fixable
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.config_entry_id == config_entry.entry_id
    # Lekto versions only: the version of the API stays among machines.
    assert issue.translation_placeholders == {
        "name": "Lekto",
        "lekto_version": "0.19.1",
        "minimum": MINIMUM_LEKTO,
    }


async def test_a_newer_lekto_runs_on(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A Lekto newer than pylekto knows raises no repair, a line in the log."""
    _api(lekto, "0.99")
    lekto.connect.return_value = me(lekto_version="0.30.0", api_version="0.99")

    with caplog.at_level(logging.INFO):
        await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is None
    assert "Lekto 0.30.0 is newer than this integration knows" in caplog.text


async def test_fits(hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry) -> None:
    """The API this integration speaks raises no repair."""
    _api(lekto, API_VERSION)

    await setup_integration(hass, config_entry)

    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is None


async def test_gone_once_it_fits(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Set up again with an API that fits, the repair goes; a lost right's repair stays."""
    _api(lekto, "0.1")
    await setup_integration(hass, config_entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is not None
    rights = [r for r in me().rights if r != "system:read"]
    lekto.connect.return_value = me(rights=rights)
    lekto.auth.me.return_value = me(rights=rights)

    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()

    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is None
    assert issues.async_get_issue(DOMAIN, f"{config_entry.entry_id}_diagnostics_lost") is not None


async def test_older_lekto_lacks_what_is_read(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """An older Lekto that lacks what the integration reads: no setup until it is updated."""
    lekto.connect.return_value = me(lekto_version="0.17.3", api_version="0.9")
    lekto.auth.me.return_value = me(lekto_version="0.17.3", api_version="0.9")
    lekto.inbox.summary.side_effect = LektoResponseError(
        "Lekto's answer to GET /api/v1/inbox/summary is no InboxSummaryOut"
    )

    await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert config_entry.error_reason_translation_key == "update_failed"
    issues = ir.async_get(hass)
    issue = issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id))
    assert issue is not None
    assert issue.translation_key == "lekto_older"

    _api(lekto, API_VERSION)
    lekto.connect.return_value = me()
    lekto.auth.me.return_value = me()
    lekto.inbox.summary.side_effect = None
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    retried = hass.config_entries.async_get_entry(config_entry.entry_id)
    assert retried is not None
    assert retried.state is ConfigEntryState.LOADED
    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is None


async def test_a_request_lekto_does_not_take_yet(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Refused before sending: the message says to update Lekto."""
    lekto.inbox.summary.side_effect = LektoUnsupportedError(
        "GET /inbox/summary needs Lekto 0.20.0 or newer; this is Lekto 0.19.1"
    )

    await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert config_entry.error_reason_translation_key == "lekto_too_old"


async def _minutes_pass(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int) -> None:
    """Let the numbers and any try of the setup run as often as they would in ``minutes``."""
    for _ in range(minutes):
        freezer.tick(timedelta(seconds=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_unreadable_lekto_waits_for_a_reload(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A Lekto whose answer to who the token is cannot be read is not tried again: reload it."""
    lekto.connect.side_effect = LektoResponseError("Lekto's answer to GET /auth/me is no Me")
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert config_entry.error_reason_translation_key == "unsupported"

    lekto.connect.side_effect = None
    await _minutes_pass(hass, freezer, 20)

    states = [config_entry.state]
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    states.append(config_entry.state)
    assert states == [ConfigEntryState.SETUP_ERROR, ConfigEntryState.LOADED]


async def test_repair_without_system_read_waits_for_a_reload(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without system:read nothing sees Lekto updated: the repair stays until a reload."""
    rights = [r for r in me().rights if r != "system:read"]
    lekto.connect.return_value = me(rights=rights, lekto_version="0.17.3", api_version="0.9")
    await setup_integration(hass, config_entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is not None

    lekto.connect.return_value = me(rights=rights)
    await _minutes_pass(hass, freezer, 10)

    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is not None
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is None


async def test_repair_with_system_read_goes_by_itself(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """With system:read the numbers see Lekto updated and set the entry up again."""
    lekto.connect.return_value = me(lekto_version="0.17.3", api_version="0.9")
    lekto.version.get.return_value = version(lekto_version="0.17.3")
    await setup_integration(hass, config_entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is not None

    lekto.connect.return_value = me()
    lekto.version.get.return_value = version()
    await _minutes_pass(hass, freezer, 2)

    assert issues.async_get_issue(DOMAIN, ISSUE.format(config_entry.entry_id)) is None
