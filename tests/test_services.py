"""The actions: upload a file, fetch the mailboxes, count and list documents."""

import json
import re
from datetime import date
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch
from uuid import UUID

import probatio
import pytest
from homeassistant.components.media_source import Unresolvable
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import MediaSelector
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml_dict
from pylekto import (
    LektoApiError,
    LektoConflictError,
    LektoConnectionError,
    LektoServerError,
    LektoUnsupportedError,
    LektoValidationError,
)
from pylekto.models import Problem, TagOut

from custom_components.lekto.capabilities import RIGHTS, Capability
from custom_components.lekto.const import DOMAIN, EVENT_FIELDS
from custom_components.lekto.names import MIN_AGE, Kind
from custom_components.lekto.services import (
    ACCEPT,
    COUNT_SCHEMA,
    DEFAULT_LIMIT,
    FETCH_MAIL_SCHEMA,
    LANE_FILTERS,
    LIST_FIELDS,
    LIST_SCHEMA,
    MAX_LIMIT,
    UPLOAD_SCHEMA,
)

from . import setup_integration
from .const import (
    ACCEPTED,
    CONTACTS,
    DOCUMENT_ID,
    DOCUMENT_TYPES,
    LISTED,
    MAILBOXES,
    PAGE,
    SPACES,
    TAGS,
    URL,
    me,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry

INTEGRATION = Path(__file__).parent.parent / "custom_components" / "lekto"
SCHEMAS = {
    "upload": UPLOAD_SCHEMA,
    "fetch_mail": FETCH_MAIL_SCHEMA,
    "count": COUNT_SCHEMA,
    "list_documents": LIST_SCHEMA,
}
ACTIONS_DOC = Path(__file__).parent.parent / "docs" / "actions.md"
# Lekto's description of GET /documents and /documents/count, which pylekto does not bring: a
# repeated filter takes "any contact, type, space, group, topic or lane, all tags".
ALL_TAGS = {
    "en": "Only documents with all of these tags",
    "de": "Nur Dokumente mit allen diesen Tags",
}
# Every text that names rights, and the capabilities whose rights it names.
RIGHTS_IN_TEXTS = {
    "issues.lekto_older.description": {Capability.DIAGNOSTICS},
    "options.abort.no_events": {Capability.EVENTS},
    "options.step.init.data_description.event_fields": {Capability.NAMES, Capability.SPACES},
    **{
        f"services.{action}.fields.{field}.description": {Capability.NAMES}
        for action in ("count", "list_documents")
        for field in ("contact", "document_type", "tag")
    },
    **{
        f"services.{action}.fields.space.description": {Capability.SPACES}
        for action in ("count", "list_documents", "upload")
    },
    "services.list_documents.fields.fields.description": {Capability.NAMES, Capability.SPACES},
}
RIGHT = re.compile(r"\b[a-z_]+:[a-z_]+\b")
MEDIA_ID = "media-source://media_source/local/bill.pdf"
FILE = {"media_content_id": MEDIA_ID, "media_content_type": "application/pdf"}


@pytest.fixture
def media(tmp_path: Path) -> Iterator[Path]:
    """Stand for a file in Home Assistant's media, and resolve the media id to it."""
    path = tmp_path / "bill.pdf"
    path.write_bytes(b"%PDF-1.7 made up")
    with patch(
        "custom_components.lekto.services.async_resolve_media",
        return_value=MagicMock(path=path),
    ):
        yield path


def _never_named(entry: MockConfigEntry) -> None:
    """Stand for names Lekto has not given yet: it keeps those it gave once."""
    names = entry.runtime_data.names
    names._names.clear()
    names._fetched.clear()


async def _call(hass: HomeAssistant, entry: MockConfigEntry, action: str, **data: Any) -> Any:
    return await hass.services.async_call(
        DOMAIN,
        action,
        {"config_entry_id": entry.entry_id, **data},
        blocking=True,
        return_response=True,
    )


@pytest.mark.usefixtures("media")
async def test_upload(hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry) -> None:
    """A file goes to Lekto under its own name; the answer names the document and its link."""
    response = await _call(hass, loaded, "upload", file=FILE)

    lekto.documents.upload.assert_awaited_once_with(b"%PDF-1.7 made up", "bill.pdf", space_id=None)
    assert response == {
        "document_id": str(ACCEPTED.id),
        "url": f"{URL}/ui/documents/{ACCEPTED.id}",
    }


@pytest.mark.usefixtures("media")
async def test_upload_named_into_space(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A given name and a space by its name go along."""
    await _call(
        hass,
        loaded,
        "upload",
        file=FILE,
        name="Electricity.pdf",
        space="HOUSEHOLD",
    )

    lekto.documents.upload.assert_awaited_once_with(
        b"%PDF-1.7 made up", "Electricity.pdf", space_id=str(SPACES[0].id)
    )


@pytest.mark.usefixtures("media")
@pytest.mark.parametrize(
    ("spaces", "key"),
    [
        ([], "unknown_name"),
        ([SPACES[0], SPACES[0].model_copy(update={"id": "x"})], "ambiguous_name"),
    ],
)
async def test_upload_space_not_one(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry, spaces: list[Any], key: str
) -> None:
    """A space name that matches none, or more than one, is refused."""
    lekto.spaces.list.return_value = spaces
    loaded.runtime_data.names._fetched.clear()

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, loaded, "upload", file=FILE, space="Household")

    assert raised.value.translation_key == key


@pytest.mark.usefixtures("media")
async def test_upload_already_in_lekto(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A file Lekto holds already names the document it holds."""
    existing = UUID("0195f3c2-7a10-7c4e-9b1d-2f6a8e4c2599")
    lekto.documents.upload.side_effect = LektoConflictError(
        Problem(title="Conflict", status=409, existing_document_id=existing)
    )

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, loaded, "upload", file=FILE)

    assert raised.value.translation_key == "already_in_lekto"
    assert raised.value.translation_placeholders == {"document_id": str(existing)}


@pytest.mark.usefixtures("media")
@pytest.mark.parametrize(
    "error",
    [
        LektoConnectionError("refused"),
        LektoServerError(Problem(title="Internal Server Error", status=500)),
    ],
    ids=["unreachable", "failing"],
)
async def test_upload_failed(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry, error: Exception
) -> None:
    """Lekto not answering, or failing itself, fails the action."""
    lekto.documents.upload.side_effect = error

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, loaded, "upload", file=FILE)

    assert type(raised.value) is HomeAssistantError
    assert raised.value.translation_key == "action_failed"


@pytest.mark.usefixtures("media")
@pytest.mark.parametrize(
    "case",
    [
        ("documents.upload", "upload", {"file": FILE}),
        ("spaces.list", "upload", {"file": FILE, "space": "Household"}),
        ("documents.count", "count", {}),
        ("contacts.list", "count", {"contact": ["Example Energy"]}),
        ("documents.page", "list_documents", {}),
        ("mailboxes.list", "fetch_mail", {}),
        ("mailboxes.fetch", "fetch_mail", {}),
    ],
)
async def test_lekto_too_old(
    hass: HomeAssistant,
    lekto: MagicMock,
    loaded: MockConfigEntry,
    case: tuple[str, str, dict[str, Any]],
) -> None:
    """Every request of the actions the connected Lekto does not take yet says to update Lekto."""
    failing, action, data = case
    message = "A request needs Lekto 0.20.0 or newer; this is Lekto 0.19.1"
    resource, method = failing.split(".")
    getattr(getattr(lekto, resource), method).side_effect = LektoUnsupportedError(message)
    _never_named(loaded)

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, loaded, action, **data)

    assert raised.value.translation_key == "lekto_too_old"
    assert raised.value.translation_placeholders is not None
    assert raised.value.translation_placeholders["error"] == message


async def test_upload_not_local(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Media that is no file in Home Assistant cannot go to Lekto."""
    with (
        patch(
            "custom_components.lekto.services.async_resolve_media",
            return_value=MagicMock(path=None),
        ),
        pytest.raises(ServiceValidationError) as raised,
    ):
        await _call(hass, loaded, "upload", file=FILE)

    assert raised.value.translation_key == "not_a_local_file"


async def test_upload_unreadable(hass: HomeAssistant, loaded: MockConfigEntry, media: Path) -> None:
    """A file that cannot be read fails the action."""
    await hass.async_add_executor_job(media.unlink)

    with pytest.raises(HomeAssistantError):
        await _call(hass, loaded, "upload", file=FILE)


@pytest.mark.usefixtures("media")
async def test_upload_space_without_rights(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A space by name needs the right to list the spaces."""
    lekto.connect.return_value = me(rights=[r for r in me().rights if r != "spaces:read"])
    assert await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, config_entry, "upload", file=FILE, space="Household")

    assert raised.value.translation_key == "action_lacks_rights"


@pytest.mark.usefixtures("media")
async def test_upload_space_unreachable(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """Lekto not giving the spaces, and never having given them, fails the action."""
    _never_named(loaded)
    lekto.spaces.list.side_effect = LektoConnectionError("refused")

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, loaded, "upload", file=FILE, space="Household")

    assert raised.value.translation_key == "action_failed"


@pytest.mark.parametrize(
    "case",
    [
        ("upload", "documents:upload", "documents:upload", {"file": FILE}),
        # By both names: which one Lekto offers depends on its version.
        ("fetch_mail", "admin:mailboxes", "admin:mailboxes / manage:intake", {}),
    ],
)
async def test_lacks_rights(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    case: tuple[str, str, str, dict[str, Any]],
) -> None:
    """An action whose rights the token lacks names them."""
    action, right, named, data = case
    lekto.connect.return_value = me(rights=[r for r in me().rights if r != right])
    assert await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, config_entry, action, **data)

    assert raised.value.translation_key == "action_lacks_rights"
    assert raised.value.translation_placeholders is not None
    assert named in raised.value.translation_placeholders["rights"].split(", ")


async def test_fetch_mail_by_the_new_name(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A Lekto that calls the right over the mailboxes `manage:intake` fetches them too."""
    rights = ["manage:intake" if right == "admin:mailboxes" else right for right in me().rights]
    lekto.connect.return_value = me(rights=rights)
    assert await setup_integration(hass, config_entry)

    assert await _call(hass, config_entry, "fetch_mail") == {"mailboxes": ["Family"]}


async def test_fetch_mail(hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry) -> None:
    """Without a name every active mailbox is fetched."""
    response = await _call(hass, loaded, "fetch_mail")

    lekto.mailboxes.fetch.assert_awaited_once_with(MAILBOXES[0].id)
    assert response == {"mailboxes": ["Family"]}


async def test_fetch_one_mailbox(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A named mailbox is fetched, active or not."""
    response = await _call(hass, loaded, "fetch_mail", mailbox="old")

    lekto.mailboxes.fetch.assert_awaited_once_with(MAILBOXES[1].id)
    assert response == {"mailboxes": ["Old"]}


async def test_fetch_unknown_mailbox(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """A name no mailbox has is refused."""
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, loaded, "fetch_mail", mailbox="Nobody")

    assert raised.value.translation_key == "unknown_name"


@pytest.mark.parametrize(("failing", "key"), [("list", "action_failed"), ("fetch", "fetch_failed")])
async def test_fetch_failed(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry, failing: str, key: str
) -> None:
    """Lekto not answering fails the action, naming the mailbox it stopped at."""
    getattr(lekto.mailboxes, failing).side_effect = LektoConnectionError("refused")

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, loaded, "fetch_mail")

    assert raised.value.translation_key == key


async def test_entry_not_loaded(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """An action on an entry that is not set up is refused."""
    assert await async_setup_component(hass, DOMAIN, {})
    config_entry.add_to_hass(hass)

    with pytest.raises(ServiceValidationError):
        await _call(hass, config_entry, "fetch_mail")


@pytest.mark.usefixtures("media")
async def test_upload_already_in_unreadable(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A file Lekto holds in a document the token may not read is refused without an id."""
    lekto.documents.upload.side_effect = LektoConflictError(Problem(title="Conflict", status=409))

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, loaded, "upload", file=FILE)

    assert raised.value.translation_key == "already_in_lekto_unreadable"


@pytest.mark.usefixtures("media")
@pytest.mark.parametrize(
    "error",
    [
        LektoValidationError(Problem(title="Unprocessable Content", status=422)),
        LektoApiError(Problem(title="Unsupported Media Type", status=415)),
        LektoApiError(Problem(title="Content Too Large", status=413)),
    ],
    ids=["content", "type", "size"],
)
async def test_upload_refused(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry, error: LektoApiError
) -> None:
    """A file Lekto refuses for its content, type or size is the user's to change."""
    lekto.documents.upload.side_effect = error

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, loaded, "upload", file=FILE)

    assert type(raised.value) is ServiceValidationError
    assert raised.value.translation_key == "file_refused"
    assert raised.value.translation_placeholders == {"error": str(error)}


async def test_upload_from_media_folder(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry, tmp_path: Path
) -> None:
    """A file in Home Assistant's own media goes; one whose name tells no type is refused."""
    hass.config.media_dirs = {"local": str(tmp_path)}
    for name in ("bill.pdf", "scan"):
        await hass.async_add_executor_job((tmp_path / name).write_bytes, b"%PDF-1.7 made up")
    assert await setup_integration(hass, config_entry)

    await _call(hass, config_entry, "upload", file=FILE)
    lekto.documents.upload.assert_awaited_once_with(b"%PDF-1.7 made up", "bill.pdf", space_id=None)
    with pytest.raises(ServiceValidationError) as raised:
        await _call(
            hass,
            config_entry,
            "upload",
            file=FILE | {"media_content_id": "media-source://media_source/local/scan"},
        )

    assert raised.value.translation_key == "file_without_type"


async def test_upload_unresolvable(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Media Home Assistant cannot resolve is refused."""
    with (
        patch(
            "custom_components.lekto.services.async_resolve_media",
            side_effect=Unresolvable("Unknown source"),
        ),
        pytest.raises(ServiceValidationError) as raised,
    ):
        await _call(hass, loaded, "upload", file=FILE)

    assert raised.value.translation_key == "not_a_local_file"


@pytest.mark.usefixtures("media")
async def test_upload_name_keeps_extension(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A given name without an extension keeps the file's."""
    await _call(hass, loaded, "upload", file=FILE, name="Electricity")

    lekto.documents.upload.assert_awaited_once_with(
        b"%PDF-1.7 made up", "Electricity.pdf", space_id=None
    )


@pytest.mark.usefixtures("media")
async def test_upload_without_response(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """The action runs without asking for its response, too."""
    await hass.services.async_call(
        DOMAIN, "upload", {"config_entry_id": loaded.entry_id, "file": FILE}, blocking=True
    )

    lekto.documents.upload.assert_awaited_once()


async def test_fetch_ambiguous_mailbox(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A name two mailboxes share is refused."""
    lekto.mailboxes.list.return_value = [MAILBOXES[0], MAILBOXES[0]]

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, loaded, "fetch_mail", mailbox="Family")

    assert raised.value.translation_key == "ambiguous_name"
    lekto.mailboxes.fetch.assert_not_awaited()


async def test_count_all(hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry) -> None:
    """Without filters every document of the household counts."""
    response = await _call(hass, loaded, "count")

    lekto.documents.count.assert_awaited_with(all_users=True)
    assert response == {"count": 1234}


async def test_count_filtered(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """Names become ids; a name several share takes all of them."""
    await _call(
        hass,
        loaded,
        "count",
        inbox=True,
        lane=["red", "processing"],
        contact=["sample insurance"],
        document_type="Invoice",
        tag=["Car"],
        space=["Household"],
        date_from="2026-01-01",
        date_to="2026-11-30",
    )

    lekto.documents.count.assert_awaited_with(
        all_users=True,
        in_inbox=True,
        lane=["red", "processing"],
        contact_id=[CONTACTS[1].id, CONTACTS[2].id],
        document_type_id=[DOCUMENT_TYPES[0].id],
        tag_id=[TAGS[0].id],
        space_id=[SPACES[0].id],
        document_date_from=date(2026, 1, 1),
        document_date_to=date(2026, 11, 30),
    )


async def test_count_tag_of_documents(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A tag's name stands for a tag of documents, not for a contact group called alike."""
    group = TagOut.model_construct(
        id=UUID("0195f3c2-7a10-7c4e-9b1d-2f6a8e4c2202"), name="Car", scope="contact"
    )

    async def tags(*, scope: str | None = None) -> list[TagOut]:
        return [tag for tag in [*TAGS, group] if scope is None or tag.scope == scope]

    lekto.tags.list.side_effect = tags
    assert await setup_integration(hass, config_entry)

    await _call(hass, config_entry, "count", tag=["Car"])

    lekto.tags.list.assert_awaited_with(scope="document")
    assert lekto.documents.count.await_args.kwargs["tag_id"] == [TAGS[0].id]


@pytest.mark.parametrize(("action", "method"), [("count", "count"), ("list_documents", "page")])
async def test_several_tags_take_all(
    hass: HomeAssistant,
    lekto: MagicMock,
    config_entry: MockConfigEntry,
    action: str,
    method: str,
) -> None:
    """Several tags go to Lekto in one filter, which takes all of them; the texts say so."""
    other = TagOut.model_construct(
        id=UUID("0195f3c2-7a10-7c4e-9b1d-2f6a8e4c2203"), name="Insurance", scope="document"
    )
    lekto.tags.list.return_value = [*TAGS, other]
    assert await setup_integration(hass, config_entry)

    await _call(hass, config_entry, action, tag=["Car", "Insurance"])

    assert getattr(lekto.documents, method).await_args.kwargs["tag_id"] == [TAGS[0].id, other.id]
    for language, wording in ALL_TAGS.items():
        path = INTEGRATION / "translations" / f"{language}.json"
        texts = json.loads(path.read_text(encoding="utf-8"))["services"][action]["fields"]
        assert texts["tag"]["description"].startswith(wording)
    rows = ACTIONS_DOC.read_text(encoding="utf-8").splitlines()
    assert next(row for row in rows if row.startswith("| `tag` |")).startswith(
        f"| `tag` | {ALL_TAGS['en']}"
    )


async def test_outside_the_inbox(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """Off takes the documents not in the inbox."""
    await _call(hass, loaded, "list_documents", inbox=False)

    lekto.documents.page.assert_awaited_once_with(
        limit=10, sort="-created_at", all_users=True, in_inbox=False
    )


async def test_count_unknown_name(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """A name Lekto does not know is refused."""
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, loaded, "count", contact=["Nobody"])

    assert raised.value.translation_key == "unknown_name"


@pytest.mark.parametrize(
    ("asking", "key"),
    [(LektoConnectionError("refused"), "action_failed"), (None, "unknown_name")],
    ids=["Lekto cannot be asked", "Lekto answered"],
)
async def test_count_new_name_later(
    hass: HomeAssistant,
    lekto: MagicMock,
    loaded: MockConfigEntry,
    asking: LektoConnectionError | None,
    key: str,
) -> None:
    """A name not known after a refetch is unknown only when Lekto could be asked."""
    now = [monotonic()]
    with patch("custom_components.lekto.names.monotonic", lambda: now[0]):
        await loaded.runtime_data.names.ids(Kind.TAG, "Car")
        now[0] += MIN_AGE + 1
        lekto.tags.list.side_effect = asking

        with pytest.raises(HomeAssistantError) as raised:
            await _call(hass, loaded, "count", tag=["Tax 2026"])

    assert raised.value.translation_key == key


async def test_count_name_without_rights(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A filter by name needs the right to list the names."""
    lekto.connect.return_value = me(rights=[r for r in me().rights if r != "master_data:read"])
    assert await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, config_entry, "count", tag=["Car"])

    assert raised.value.translation_key == "action_lacks_rights"


async def test_count_names_never_fetched(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """While Lekto has given no names yet, a filter by name fails as Lekto does, not as unknown."""
    lekto.contacts.list.side_effect = LektoConnectionError("refused")
    assert await setup_integration(hass, config_entry)
    await hass.async_block_till_done(wait_background_tasks=True)

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, config_entry, "count", contact=["Example Energy"])

    assert raised.value.translation_key == "action_failed"
    assert lekto.contacts.list.await_count == 1


async def test_count_failed(hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry) -> None:
    """Lekto not answering fails the action."""
    lekto.documents.count.side_effect = LektoConnectionError("refused")

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, loaded, "count")

    assert raised.value.translation_key == "action_failed"


async def test_list(hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry) -> None:
    """The newest ten of the household, each with id, title, date and link."""
    response = await _call(hass, loaded, "list_documents")

    lekto.documents.page.assert_awaited_once_with(limit=10, sort="-created_at", all_users=True)
    link = f"{URL}/ui/documents/{DOCUMENT_ID}"
    assert response == {
        "documents": [
            {
                "id": DOCUMENT_ID,
                "title": "Electricity bill November",
                "date": "2026-11-03",
                "url": link,
            },
            {"id": DOCUMENT_ID, "title": "Electricity bill November", "date": None, "url": link},
        ]
    }


async def test_list_fields(hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry) -> None:
    """Asked fields come with their names; one Lekto cannot name stays empty."""
    response = await _call(
        hass,
        loaded,
        "list_documents",
        limit=1,
        fields=["lane", "contact", "document_type", "tags", "space"],
    )

    lekto.documents.page.assert_awaited_once_with(limit=1, sort="-created_at", all_users=True)
    first = response["documents"][0]
    assert {key: first[key] for key in ("lane", "contact", "document_type", "tags", "space")} == {
        "lane": "red",
        "contact": "Example Energy",
        "document_type": None,
        "tags": ["Car"],
        "space": "Household",
    }


async def test_list_fields_without_names(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Without the rights to list names, the named fields stay empty."""
    rights = [r for r in me().rights if r not in {"master_data:read", "spaces:read"}]
    lekto.connect.return_value = me(rights=rights)
    assert await setup_integration(hass, config_entry)

    response = await _call(hass, config_entry, "list_documents", fields=["contact", "tags"])

    assert response["documents"][0]["contact"] is None
    assert response["documents"][0]["tags"] == []


async def test_list_failed(hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry) -> None:
    """Lekto not answering fails the action."""
    lekto.documents.page.side_effect = LektoConnectionError("refused")

    with pytest.raises(HomeAssistantError) as raised:
        await _call(hass, loaded, "list_documents")

    assert raised.value.translation_key == "action_failed"


async def test_list_without_rights(
    hass: HomeAssistant, lekto: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The list needs the rights to read the household's documents."""
    lekto.connect.return_value = me(rights=["admin:count_all", "documents:count"])
    assert await setup_integration(hass, config_entry)

    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, config_entry, "list_documents")

    assert raised.value.translation_key == "action_lacks_rights"


async def test_list_limit(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """More than 50 is refused."""
    with pytest.raises(probatio.Invalid):
        await _call(hass, loaded, "list_documents", limit=51)


async def test_single_values(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A single lane or field may come without a list."""
    response = await _call(
        hass, loaded, "list_documents", lane="red", contact="Example Energy", fields="lane"
    )

    lekto.documents.page.assert_awaited_once_with(
        limit=10,
        sort="-created_at",
        all_users=True,
        lane=["red"],
        contact_id=[CONTACTS[0].id],
    )
    assert response["documents"][0]["lane"] == "red"


@pytest.mark.parametrize("data", [{"lane": ["purple"]}, {"fields": ["title"]}])
async def test_refused_values(
    hass: HomeAssistant, loaded: MockConfigEntry, data: dict[str, Any]
) -> None:
    """A lane or field the action does not know is refused."""
    with pytest.raises(probatio.Invalid):
        await _call(hass, loaded, "list_documents", **data)


async def test_list_processing_and_unnamed(
    hass: HomeAssistant, lekto: MagicMock, loaded: MockConfigEntry
) -> None:
    """A document in processing has no lane; a name Lekto has not given yet is empty."""
    lekto.documents.page.return_value = PAGE.model_copy(
        update={"items": [LISTED.model_copy(update={"lane": None})]}
    )
    _never_named(loaded)
    lekto.contacts.list.side_effect = LektoConnectionError("refused")

    response = await _call(hass, loaded, "list_documents", fields=["lane", "contact"])

    assert response["documents"][0]["lane"] is None
    assert response["documents"][0]["contact"] is None


def _selector(key: str, validator: Any) -> dict[str, Any]:
    """Return the selector, with the settings it must have, that offers what ``validator`` takes."""
    if key == ATTR_CONFIG_ENTRY_ID:
        return {"config_entry": {"integration": DOMAIN}}
    if isinstance(validator, MediaSelector):
        return {"media": {"accept": validator.config["accept"]}}
    simple = {str: "text", cv.boolean: "boolean", cv.date: "date"}
    if not isinstance(validator, probatio.All):
        return {simple[validator]: None}
    first, second = validator.validators
    if isinstance(second, probatio.Range):
        return {"number": {"min": second.min, "max": second.max}}
    assert first is cv.ensure_list
    (item,) = second
    if isinstance(item, probatio.In):
        return {"select": {"options": item.container, "multiple": True}}
    assert item is cv.string
    return {"text": {"multiple": True}}


def test_services_yaml_in_step() -> None:
    """The action editor offers what the schemas take: fields, selectors, choices, the limit."""
    described = load_yaml_dict(str(INTEGRATION / "services.yaml"))

    assert {
        action: {name: field["required"] for name, field in described[action]["fields"].items()}
        for action in described
    } == {
        action: {key.schema: isinstance(key, probatio.Required) for key in schema.schema}
        for action, schema in SCHEMAS.items()
    }
    for action, schema in SCHEMAS.items():
        for key, validator in schema.schema.items():
            selector = described[action]["fields"][key.schema]["selector"]
            ((kind, settings),) = _selector(key.schema, validator).items()
            assert list(selector) == [kind], (action, key.schema)
            assert (settings or {}).items() <= (selector[kind] or {}).items(), (action, key)
    listed = described["list_documents"]["fields"]
    counted = described["count"]["fields"]
    assert counted == {name: listed[name] for name in counted}
    assert described["upload"]["fields"]["file"]["selector"]["media"]["accept"] == ACCEPT
    assert listed["lane"]["selector"]["select"]["options"] == LANE_FILTERS
    assert listed["fields"]["selector"]["select"]["options"] == LIST_FIELDS
    assert listed["limit"]["default"] == DEFAULT_LIMIT
    assert listed["limit"]["selector"]["number"]["max"] == MAX_LIMIT


@pytest.mark.parametrize("language", ["en", "de"])
def test_selectors_translated(language: str) -> None:
    """Every choice a selector offers has its text, and no text stands for a choice long gone."""
    path = INTEGRATION / "translations" / f"{language}.json"
    selectors = json.loads(path.read_text(encoding="utf-8"))["selector"]

    assert {name: list(selector["options"]) for name, selector in selectors.items()} == {
        "document_fields": LIST_FIELDS,
        "event_fields": list(EVENT_FIELDS),
        "lane": LANE_FILTERS,
    }


def _texts(texts: dict[str, Any], path: str = "") -> Iterator[tuple[str, str]]:
    for key, value in texts.items():
        if isinstance(value, dict):
            yield from _texts(value, f"{path}{key}.")
        else:
            yield f"{path}{key}", value


@pytest.mark.parametrize("language", ["en", "de"])
def test_rights_in_texts(language: str) -> None:
    """Every right a text names is one of what its capabilities need, and none is missing."""
    path = INTEGRATION / "translations" / f"{language}.json"
    texts = json.loads(path.read_text(encoding="utf-8"))

    named = {key: set(rights) for key, text in _texts(texts) if (rights := RIGHT.findall(text))}

    assert named == {
        key: set().union(*(RIGHTS[capability] for capability in capabilities))
        for key, capabilities in RIGHTS_IN_TEXTS.items()
    }
