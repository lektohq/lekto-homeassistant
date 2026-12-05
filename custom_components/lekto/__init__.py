"""The Lekto integration: Lekto DMS in Home Assistant."""

import warnings
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.httpx_client import get_async_client
from pylekto import (
    LektoApiError,
    LektoAuthenticationError,
    LektoClient,
    LektoError,
    LektoForbiddenError,
    LektoRateLimitError,
    LektoResponseError,
    LektoServerError,
    LektoVersionWarning,
)

from .capabilities import Capability, capabilities, missing_rights, rights_text
from .const import DOMAIN, MINIMUM_LEKTO, REQUIRED_RIGHTS, RETRY_AFTER_MAX
from .coordinator import LektoConfigEntry, LektoCoordinator
from .repairs import note_issues
from .services import async_setup_services

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

PLATFORMS: list[Platform] = [Platform.EVENT, Platform.SENSOR, Platform.UPDATE]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# pylekto's warning tells to update pylekto or Lekto; the repair and the log say it in the
# integration's words (repairs.note_issues).
warnings.filterwarnings("ignore", category=LektoVersionWarning)

# What a failed connection means for the entry: a new token, no further try, or a later one.
SETUP_ERRORS: Final[dict[str, type[HomeAssistantError]]] = {
    "invalid_auth": ConfigEntryAuthFailed,
    "missing_rights": ConfigEntryAuthFailed,
    "unsupported": ConfigEntryError,
    "cannot_connect": ConfigEntryNotReady,
}


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Register the actions, so they exist even while no entry is loaded."""
    async_setup_services(hass)
    return True


def create_client(hass: HomeAssistant, data: Mapping[str, Any]) -> LektoClient:
    """Return a client of the instance in ``data`` on Home Assistant's shared httpx2 client."""
    return LektoClient(
        data[CONF_URL],
        data[CONF_API_TOKEN],
        client=get_async_client(hass, verify_ssl=data[CONF_VERIFY_SSL]),
    )


def carries_user(url: str) -> bool:
    """Whether an address names a user or a password, which httpx2 sends in place of the token."""
    try:
        netloc = urlsplit(url).netloc
    except ValueError:
        # An address that cannot be read fails when connecting, with its own error.
        return False
    return "@" in netloc


def connect_error(err: LektoError) -> str:
    """Name why connecting failed: the key of the flows' error and of the setup's message."""
    if isinstance(err, LektoAuthenticationError):
        return "invalid_auth"
    # An upload token may not even ask who it is.
    if isinstance(err, LektoForbiddenError):
        return "missing_rights"
    # A server that is busy or failing may be Lekto, and a later try may reach it.
    if isinstance(err, LektoRateLimitError | LektoServerError):
        return "cannot_connect"
    # Any other refusal, such as the 404 of another web server, says the address leads elsewhere.
    if isinstance(err, LektoResponseError | LektoApiError):
        return "unsupported"
    return "cannot_connect"


def _setup_placeholders(key: str) -> dict[str, str] | None:
    """Name what the message of a failed setup names: the rights, or the oldest Lekto."""
    if key == "missing_rights":
        return {"rights": rights_text(REQUIRED_RIGHTS)}
    if key == "unsupported":
        return {"minimum": MINIMUM_LEKTO}
    return None


async def async_setup_entry(hass: HomeAssistant, entry: LektoConfigEntry) -> None:
    """Connect to Lekto and check that the token still fits the entry."""
    # An entry made before the flows refused such an address may still hold one.
    if carries_user(entry.data[CONF_URL]):
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="url_with_user")
    try:
        client = create_client(hass, entry.data)
    except ValueError as err:
        # What pylekto refuses beside such an address is a token no header carries.
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from err
    try:
        me = await client.connect()
    except LektoRateLimitError as err:
        # A proxy that throttles waits as long as it asks, as the numbers and the stream do.
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            retry_after=None if err.retry_after is None else min(err.retry_after, RETRY_AFTER_MAX),
        ) from err
    except LektoError as err:
        key = connect_error(err)
        error = SETUP_ERRORS[key]
        if isinstance(err, LektoApiError) and key == "unsupported":
            # A proxy answers such a refusal, a 404 mostly, while Lekto starts behind it.
            error = ConfigEntryNotReady
        raise error(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders=_setup_placeholders(key),
        ) from err
    if str(me.instance_id) != entry.unique_id:
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="wrong_instance")
    if missing := missing_rights(me.rights):
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN,
            translation_key="missing_rights",
            translation_placeholders={"rights": rights_text(missing)},
        )
    given = capabilities(me.rights)
    note_issues(hass, entry, me, given)
    coordinator = LektoCoordinator(hass, entry, client, me, given)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, coordinator.names.load(), f"{DOMAIN} names")
    if Capability.EVENTS in given:
        entry.async_create_background_task(
            hass, coordinator.stream.listen(), f"{DOMAIN} event stream"
        )


async def async_unload_entry(hass: HomeAssistant, entry: LektoConfigEntry) -> None:
    """Unload the entry's platforms; the httpx2 client is Home Assistant's and stays open."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
