"""The config flow: address and token, checked against Lekto."""

from typing import TYPE_CHECKING
from unittest.mock import patch

import httpx2
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.data_entry_flow import FlowResultType
from pylekto import (
    LektoAuthenticationError,
    LektoConnectionError,
    LektoForbiddenError,
    LektoNotFoundError,
    LektoResponseError,
    LektoServerError,
)
from pylekto.models import Problem

from custom_components.lekto.const import DOMAIN

from .const import ENTRY_DATA, INSTANCE_ID, NEW_TOKEN, NEW_URL, TOKEN, URL, me

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry

pytestmark = pytest.mark.usefixtures("mock_setup_entry")

# What each flow shows when connecting fails.
ERRORS = [
    (LektoAuthenticationError(Problem(title="Unauthorized", status=401)), "invalid_auth"),
    (LektoForbiddenError(Problem(title="Forbidden", status=403)), "missing_rights"),
    (LektoResponseError("no instance_id"), "unsupported"),
    (LektoNotFoundError(Problem(title="Not Found", status=404)), "unsupported"),
    (LektoConnectionError("refused"), "cannot_connect"),
    (LektoServerError(Problem(title="Bad Gateway", status=502)), "cannot_connect"),
    (RuntimeError("surprise"), "unknown"),
]

# Tokens no header carries, which pylekto refuses to send.
REFUSED_TOKENS = ["lekto_madeup TokenForTests", "lekto_madeupTökenForTests"]


@pytest.mark.usefixtures("lekto")
async def test_user(hass: HomeAssistant) -> None:
    """A token with the required rights sets the instance up under its id."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: f" {URL}/ ", CONF_API_TOKEN: TOKEN, CONF_VERIFY_SSL: True},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "lekto.example.com"
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == INSTANCE_ID


@pytest.mark.usefixtures("lekto")
@pytest.mark.parametrize(
    ("url", "title"),
    [
        ("http://127.128.129.23:8000", "127.128.129.23:8000"),
        ("https://lekto.example.com:8443/", "lekto.example.com:8443"),
        ("http://[fd00::23]:8000", "[fd00::23]:8000"),
    ],
)
async def test_user_title(hass: HomeAssistant, url: str, title: str) -> None:
    """A new entry is named by the host of its address, with the port the address names."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_URL: url}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == title


@pytest.mark.parametrize(
    ("url", "address"),
    [
        (f"{URL}/ui/inbox", URL),
        (f"{URL}/ui/", URL),
        (f"{URL}/ui/documents/12345?q=Muster#top", URL),
        ("https://lekto.example.com/lekto/ui/inbox", "https://lekto.example.com/lekto"),
        ("https://lekto.example.com/ui/lekto/ui/inbox", "https://lekto.example.com/ui/lekto"),
        ("https://lekto.example.com/uix/inbox", "https://lekto.example.com/uix/inbox"),
    ],
)
async def test_user_web_interface_address(
    hass: HomeAssistant, lekto_class: MagicMock, url: str, address: str
) -> None:
    """An address copied from the web interface keeps only the path before its last ``ui``."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_URL: url}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == address
    assert lekto_class.call_args.args == (address, TOKEN)


@pytest.mark.parametrize(
    "url", ["https://jane@lekto.example.com", "https://jane:madeup@lekto.example.com/"]
)
async def test_user_address_with_user(
    hass: HomeAssistant, lekto_class: MagicMock, url: str
) -> None:
    """An address with a user or a password is refused at its field, before anything is sent."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_URL: url}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_URL: "url_with_user"}
    lekto_class.assert_not_called()

    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == ENTRY_DATA


async def test_user_unreadable_address(hass: HomeAssistant, lekto: MagicMock) -> None:
    """An address that cannot be read names no user; connecting to it tells what is wrong."""
    lekto.connect.side_effect = LektoConnectionError("Lekto's address is no URL: InvalidURL")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_URL: "https://[fd00::23"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.parametrize("token", [f"{TOKEN}\n", f" {TOKEN}\r\n", f"\t{TOKEN} "])
async def test_user_token_trimmed(hass: HomeAssistant, lekto_class: MagicMock, token: str) -> None:
    """Blanks and line ends around the token, as a copy may bring them, are left out."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_API_TOKEN: token}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == ENTRY_DATA
    assert lekto_class.call_args.args == (URL, TOKEN)


@pytest.mark.parametrize("token", REFUSED_TOKENS)
async def test_user_token_refused(hass: HomeAssistant, lekto: MagicMock, token: str) -> None:
    """A token no header carries shows at its field as one Lekto does not accept."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_API_TOKEN: token}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_API_TOKEN: "invalid_auth"}
    lekto.connect.assert_not_awaited()

    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)

    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_shared_client(hass: HomeAssistant, lekto_class: MagicMock) -> None:
    """The client sends through Home Assistant's httpx2 client, verifying TLS as asked."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    with patch("custom_components.lekto.get_async_client") as get_async_client:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], ENTRY_DATA | {CONF_VERIFY_SSL: False}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    get_async_client.assert_called_once_with(hass, verify_ssl=False)
    lekto_class.assert_called_once_with(URL, TOKEN, client=get_async_client.return_value)


async def test_user_verifies_tls_by_default(hass: HomeAssistant, lekto_class: MagicMock) -> None:
    """Left as it comes, the form verifies the certificate, when checking and in the entry."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    with patch("custom_components.lekto.get_async_client") as get_async_client:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_URL: URL, CONF_API_TOKEN: TOKEN}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_VERIFY_SSL] is True
    get_async_client.assert_called_once_with(hass, verify_ssl=True)
    lekto_class.assert_called_once_with(URL, TOKEN, client=get_async_client.return_value)


@pytest.mark.parametrize(("error", "base"), ERRORS)
async def test_user_error(
    hass: HomeAssistant, lekto: MagicMock, error: Exception, base: str
) -> None:
    """A failed check shows its error; the next try with a fixed cause succeeds."""
    lekto.connect.side_effect = error
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": base}

    lekto.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(("status", "base"), [(404, "unsupported"), (502, "cannot_connect")])
async def test_user_another_server(hass: HomeAssistant, status: int, base: str) -> None:
    """The 404 page of another web server leads elsewhere; a failing server may be Lekto."""

    def answer(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            status, content=b"<html>Muster Webserver</html>", headers={"Content-Type": "text/html"}
        )

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as http:
        with patch("custom_components.lekto.get_async_client", return_value=http):
            result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": base}


@pytest.mark.parametrize(
    "rights",
    [
        ["admin:documents_all", "documents:read", "system:read"],
        ["documents:upload", "system:read"],
    ],
)
async def test_user_missing_rights(
    hass: HomeAssistant, lekto: MagicMock, rights: list[str]
) -> None:
    """A token that may not count the household is refused; one that may sets the instance up."""
    lekto.connect.return_value = me(rights=rights)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(result["flow_id"], ENTRY_DATA)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "missing_rights"}
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    assert placeholders["rights"] == "admin:count_all, documents:count"

    lekto.connect.return_value = me()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == ENTRY_DATA | {CONF_API_TOKEN: NEW_TOKEN}


async def test_user_already_configured(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The same instance is set up only once, whatever the token and its rights."""
    lekto.connect.return_value = me(rights=["documents:upload"])
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], ENTRY_DATA | {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant, lekto_class: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A new token of the same instance replaces the old one; nothing else changes."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data == ENTRY_DATA | {CONF_API_TOKEN: NEW_TOKEN}
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert lekto_class.call_args.args == (URL, NEW_TOKEN)


@pytest.mark.parametrize("token", [f"{NEW_TOKEN}\n", f" {NEW_TOKEN}\r\n"])
async def test_reauth_token_trimmed(
    hass: HomeAssistant, lekto_class: MagicMock, config_entry: MockConfigEntry, token: str
) -> None:
    """Blanks and line ends around the new token are left out as well."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: token}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data == ENTRY_DATA | {CONF_API_TOKEN: NEW_TOKEN}
    assert lekto_class.call_args.args == (URL, NEW_TOKEN)


@pytest.mark.parametrize("token", REFUSED_TOKENS)
async def test_reauth_token_refused(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry, token: str
) -> None:
    """A new token no header carries shows at its field, and the old one stays."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: token}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_API_TOKEN: "invalid_auth"}
    assert config_entry.data == ENTRY_DATA
    lekto.connect.assert_not_awaited()

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"


@pytest.mark.parametrize(("error", "base"), ERRORS)
async def test_reauth_error(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    error: Exception,
    base: str,
) -> None:
    """A failed check shows its error; the next try with a fixed cause saves the token."""
    config_entry.add_to_hass(hass)
    lekto.connect.side_effect = error
    result = await config_entry.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": base}

    lekto.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"


async def test_reauth_missing_rights(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A new token without the rights is refused, and the old one stays until one has them."""
    config_entry.add_to_hass(hass)
    lekto.connect.return_value = me(rights=["documents:read"])
    result = await config_entry.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "lekto_madeupTokenWithoutRights"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "missing_rights"}
    assert config_entry.data == ENTRY_DATA

    lekto.connect.return_value = me()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data == ENTRY_DATA | {CONF_API_TOKEN: NEW_TOKEN}


async def test_reauth_other_instance(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A token of another instance is refused, and the old one stays."""
    config_entry.add_to_hass(hass)
    lekto.connect.return_value = me(instance_id="0195f3c2-7a10-7c4e-9b1d-2f6a8e4c1dff")
    result = await config_entry.start_reauth_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: NEW_TOKEN}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert config_entry.data == ENTRY_DATA


async def test_reconfigure(
    hass: HomeAssistant, lekto_class: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A new address of the same instance replaces the old one; the token stays."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    assert placeholders["name"] == "Lekto"
    # The form comes filled with what the entry holds, so only the change needs typing.
    assert result["data_schema"] is not None
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description
    }
    assert suggested == {CONF_URL: URL, CONF_VERIFY_SSL: True}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: f"{NEW_URL}/", CONF_VERIFY_SSL: False}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data == ENTRY_DATA | {CONF_URL: NEW_URL, CONF_VERIFY_SSL: False}
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert lekto_class.call_args.args == (NEW_URL, TOKEN)


async def test_reconfigure_web_interface_address(
    hass: HomeAssistant, lekto_class: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A new address copied from the web interface is saved without the path from ``ui`` on."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: f" {NEW_URL}/ui/inbox ", CONF_VERIFY_SSL: True}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data == ENTRY_DATA | {CONF_URL: NEW_URL}
    assert lekto_class.call_args.args == (NEW_URL, TOKEN)


async def test_reconfigure_address_with_user(
    hass: HomeAssistant, lekto_class: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A new address with a user or a password is refused at its field; the old one stays."""
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: "https://jane:madeup@documents.example.com", CONF_VERIFY_SSL: True},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_URL: "url_with_user"}
    assert config_entry.data == ENTRY_DATA
    lekto_class.assert_not_called()

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: NEW_URL, CONF_VERIFY_SSL: True}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"


@pytest.mark.parametrize(("error", "base"), ERRORS)
async def test_reconfigure_error(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    error: Exception,
    base: str,
) -> None:
    """A failed check shows its error; the next try with a fixed cause saves the address."""
    config_entry.add_to_hass(hass)
    lekto.connect.side_effect = error
    result = await config_entry.start_reconfigure_flow(hass)
    new = {CONF_URL: NEW_URL, CONF_VERIFY_SSL: True}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": base}

    lekto.connect.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"


async def test_reconfigure_missing_rights(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Behind the new address the token lacks rights: the old address stays until it has them."""
    config_entry.add_to_hass(hass)
    lekto.connect.return_value = me(rights=["documents:read"])
    result = await config_entry.start_reconfigure_flow(hass)
    new = {CONF_URL: NEW_URL, CONF_VERIFY_SSL: True}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "missing_rights"}
    assert config_entry.data == ENTRY_DATA

    lekto.connect.return_value = me()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], new)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data == ENTRY_DATA | new


async def test_reconfigure_other_instance(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """An address of another instance is refused, and the old one stays."""
    config_entry.add_to_hass(hass)
    lekto.connect.return_value = me(instance_id="0195f3c2-7a10-7c4e-9b1d-2f6a8e4c1dff")
    result = await config_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: NEW_URL, CONF_VERIFY_SSL: True}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert config_entry.data == ENTRY_DATA
