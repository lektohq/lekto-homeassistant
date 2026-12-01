"""The repair that tells when Lekto speaks another version of its API."""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pylekto import API_VERSION, LektoResponseError
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.lekto.const import DOMAIN

from . import setup_integration
from .const import me

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory


def _api(lekto: MagicMock, api_version: str) -> None:
    lekto.connect.return_value = me(api_version=api_version)
    lekto.auth.me.return_value = me(api_version=api_version)


@pytest.mark.parametrize(
    ("api_version", "key"),
    [("0.14", "api_newer"), ("0.1", "api_older"), ("0.2.1", "api_unknown")],
)
async def test_repair(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    api_version: str,
    key: str,
) -> None:
    """Another API raises a repair that says which side to update; the integration goes on."""
    _api(lekto, api_version)

    await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"{config_entry.entry_id}_api_version")
    assert issue is not None
    assert issue.translation_key == key
    assert not issue.is_fixable
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.config_entry_id == config_entry.entry_id
    assert issue.translation_placeholders == {
        "name": "Lekto",
        "lekto_version": "0.18.0",
        "api_version": api_version,
        "integration_api": API_VERSION,
    }


async def test_fits(hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry) -> None:
    """The API this integration speaks raises no repair."""
    _api(lekto, API_VERSION)

    await setup_integration(hass, config_entry)

    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, f"{config_entry.entry_id}_api_version") is None
    )


async def test_gone_once_it_fits(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Set up again with an API that fits, the repair goes; a lost right's repair stays."""
    _api(lekto, "0.14")
    await setup_integration(hass, config_entry)
    issues = ir.async_get(hass)
    assert issues.async_get_issue(DOMAIN, f"{config_entry.entry_id}_api_version") is not None
    rights = [r for r in me().rights if r != "system:read"]
    lekto.connect.return_value = me(rights=rights)
    lekto.auth.me.return_value = me(rights=rights)

    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()

    assert issues.async_get_issue(DOMAIN, f"{config_entry.entry_id}_api_version") is None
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
    issue = issues.async_get_issue(DOMAIN, f"{config_entry.entry_id}_api_version")
    assert issue is not None
    assert issue.translation_key == "api_older"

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
    assert issues.async_get_issue(DOMAIN, f"{config_entry.entry_id}_api_version") is None
