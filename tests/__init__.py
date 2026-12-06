"""Tests of the Lekto integration.

Why they and the CI are built so: .knowledge/architecture/homeassistant-reasons-tests-ci.md.
"""

from datetime import timedelta
from typing import TYPE_CHECKING

from pytest_homeassistant.common import async_fire_time_changed

from .const import me

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    """Set the entry up, adding it to Home Assistant first if it is new; say whether it loaded."""
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    loaded = await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return loaded


async def next_update(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let the coordinator's interval pass and its refresh finish."""
    # One second past the coordinator's interval.
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def answer_as(lekto: MagicMock, **changes: object) -> None:
    """Make Lekto answer who the token is, and how it connects, with ``changes`` to the defaults."""
    lekto.connect.return_value = me(**changes)
    lekto.auth.me.return_value = me(**changes)
