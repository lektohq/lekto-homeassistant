"""Constants of the Lekto integration.

Why it is built so: .knowledge/architecture/homeassistant-reasons-setup.md.
"""

from typing import Final

from homeassistant.config_entries import SETUP_RETRY_AFTER_MAX_WAIT
from pylekto import APIS

DOMAIN: Final = "lekto"

# The oldest Lekto the integration runs with: the release of the oldest API pylekto speaks.
MINIMUM_LEKTO: Final = min(APIS.values(), key=lambda version: tuple(map(int, version.split("."))))

# The rights of the household's numbers, which every entry needs.
REQUIRED_RIGHTS: Final = frozenset({"admin:count_all", "documents:count"})

# The key of the capabilities an entry has had.
CONF_CAPABILITIES: Final = "capabilities"

# What the document event may carry beside the document's id; the user picks in the options.
CONF_EVENT_FIELDS: Final = "event_fields"
EVENT_FIELDS: Final = ("title", "document_date", "contact", "document_type", "tags", "space")

# The lanes Lekto sorts a processed document into, best first.
LANES: Final = ("green", "yellow", "red")

# Lekto's Retry-After counts for a day at most.
RETRY_AFTER_MAX: Final = float(SETUP_RETRY_AFTER_MAX_WAIT)
