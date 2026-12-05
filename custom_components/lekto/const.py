"""Constants of the Lekto integration."""

from typing import Final

from homeassistant.config_entries import SETUP_RETRY_AFTER_MAX_WAIT
from pylekto import APIS

DOMAIN: Final = "lekto"

# The oldest Lekto the integration runs with: the release of the oldest API pylekto speaks.
MINIMUM_LEKTO: Final = min(APIS.values(), key=lambda version: tuple(map(int, version.split("."))))

# The household's numbers are the least the integration does; everything else is optional.
REQUIRED_RIGHTS: Final = frozenset({"admin:count_all", "documents:count"})

# The capabilities an entry has had, so that one the token lost can be named.
CONF_CAPABILITIES: Final = "capabilities"

# What the document event may carry beside the document's id; the user picks in the options.
CONF_EVENT_FIELDS: Final = "event_fields"
EVENT_FIELDS: Final = ("title", "document_date", "contact", "document_type", "tags", "space")

# The lanes Lekto sorts a processed document into, best first.
LANES: Final = ("green", "yellow", "red")

# Lekto's Retry-After counts for a day at most, as Home Assistant bounds one at a setup.
RETRY_AFTER_MAX: Final = float(SETUP_RETRY_AFTER_MAX_WAIT)
