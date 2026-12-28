"""The capabilities: what the token's rights allow, and what happens when it loses one."""

import asyncio
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pylekto import LektoConnectionError, LektoForbiddenError
from pylekto.models import Problem
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.repairs import (
    process_repair_fix_flow,
    start_repair_fix_flow,
)

from custom_components.lekto.capabilities import ENTITY_KEYS, RIGHTS, Capability, capabilities
from custom_components.lekto.const import CONF_CAPABILITIES, DOMAIN
from custom_components.lekto.repairs import async_create_fix_flow
from custom_components.lekto.sensor import SENSORS

from . import answer_as, next_update, setup_integration
from .const import ENTRY_DATA, INSTANCE_ID, me, streams, version

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant
    from pylekto.models import MeAny
    from pytest_homeassistant.typing import ClientSessionGenerator

MINIMAL = ["admin:count_all", "documents:count"]
FULL: list[str] = sorted(me().rights)
WITHOUT_SYSTEM = [right for right in FULL if right != "system:read"]
DIAGNOSTIC_SENSORS = [
    "sensor.lekto_jobs_failed",
    "sensor.lekto_jobs_waiting",
    "sensor.lekto_search_index_waiting",
    "update.lekto",
]
FORBIDDEN = LektoForbiddenError(Problem(title="Forbidden", status=403))


def _entry(capabilities: list[str] | None = None) -> MockConfigEntry:
    data = dict(ENTRY_DATA)
    if capabilities is not None:
        data[CONF_CAPABILITIES] = capabilities
    return MockConfigEntry(domain=DOMAIN, title="Lekto", unique_id=INSTANCE_ID, data=data)


async def test_minimal(hass: HomeAssistant, lekto: MagicMock) -> None:
    """With only the household's numbers there are no diagnostics, no events and no stream."""
    answer_as(lekto, rights=MINIMAL)
    entry = _entry()

    await setup_integration(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.lekto_inbox_open") is not None
    assert hass.states.get("sensor.lekto_health") is not None
    for entity_id in [*DIAGNOSTIC_SENSORS, "event.lekto_document"]:
        assert hass.states.get(entity_id) is None, entity_id
    lekto.jobs.summary.assert_not_called()
    lekto.search.status.assert_not_called()
    lekto.classifier.status.assert_not_called()
    assert entry.data[CONF_CAPABILITIES] == []
    # No repair for a capability the token never had.
    assert [issue for domain, issue in ir.async_get(hass).issues if domain == DOMAIN] == []


@pytest.mark.parametrize(("rights", "fetched"), [(FULL, 1), (MINIMAL, 0)], ids=["names", "none"])
async def test_names_at_setup(
    hass: HomeAssistant, lekto: MagicMock, rights: list[str], fetched: int
) -> None:
    """The names the token may list are fetched at setup, before the first event needs them."""
    answer_as(lekto, rights=rights)

    await setup_integration(hass, _entry())
    await hass.async_block_till_done(wait_background_tasks=True)

    assert lekto.contacts.list.await_count == fetched


@pytest.mark.stream
async def test_minimal_without_stream(hass: HomeAssistant, lekto: MagicMock) -> None:
    """Without the rights of the events the stream is not opened."""
    answer_as(lekto, rights=MINIMAL)

    await setup_integration(hass, _entry())

    lekto.events.listen.assert_not_called()


async def test_lost_while_running(
    hass: HomeAssistant, lekto: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    """A right lost while running sets the entry up again without it, and raises a repair."""
    entry = _entry()
    await setup_integration(hass, entry)
    assert entry.data[CONF_CAPABILITIES] == [
        "diagnostics",
        "documents",
        "events",
        "mail",
        "names",
        "spaces",
        "upload",
    ]

    answer_as(lekto, rights=WITHOUT_SYSTEM)
    lekto.jobs.summary.side_effect = FORBIDDEN
    await next_update(hass, freezer)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert lekto.connect.await_count == 2
    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"{entry.entry_id}_diagnostics_lost")
    assert issue is not None
    assert issue.translation_placeholders == {"name": "Lekto", "rights": "system:read"}
    assert entry.data[CONF_CAPABILITIES] == [
        "diagnostics",
        "documents",
        "events",
        "mail",
        "names",
        "spaces",
        "upload",
    ]


async def test_refused_without_lost_right(
    hass: HomeAssistant, lekto: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    """A refused request while Lekto still names the rights does not set the entry up again."""
    entry = _entry()
    await setup_integration(hass, entry)

    lekto.jobs.summary.side_effect = FORBIDDEN
    await next_update(hass, freezer)

    assert lekto.connect.await_count == 1
    state = hass.states.get("sensor.lekto_inbox_open")
    assert state is not None
    assert state.state == "unavailable"


async def test_minimal_loses_required(hass: HomeAssistant, lekto: MagicMock) -> None:
    """A token with only the required rights that loses one sets the entry up again."""
    answer_as(lekto, rights=MINIMAL)
    entry = _entry()
    await setup_integration(hass, entry)
    lekto.auth.me.return_value = me(rights=["documents:count"])

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await entry.runtime_data.reload_if_rights_changed()

    reload.assert_called_once_with(entry.entry_id)


async def test_rights_unknown(
    hass: HomeAssistant, lekto: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    """When Lekto cannot say which rights the token has, nothing is set up again."""
    entry = _entry()
    await setup_integration(hass, entry)

    lekto.jobs.summary.side_effect = FORBIDDEN
    lekto.auth.me.side_effect = LektoConnectionError("refused")
    await next_update(hass, freezer)

    assert lekto.connect.await_count == 1


async def test_required_lost(
    hass: HomeAssistant, lekto: MagicMock, freezer: FrozenDateTimeFactory
) -> None:
    """Losing a right the integration cannot do without asks for a new token."""
    entry = _entry()
    await setup_integration(hass, entry)

    answer_as(lekto, rights=["documents:count"])
    lekto.inbox.summary.side_effect = FORBIDDEN
    await next_update(hass, freezer)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_lost_while_off(hass: HomeAssistant, lekto: MagicMock) -> None:
    """A right lost while Home Assistant was off raises the repair at setup."""
    answer_as(lekto, rights=MINIMAL)
    entry = _entry(["diagnostics", "documents", "events", "mail", "names", "spaces", "upload"])

    await setup_integration(hass, entry)

    registry = ir.async_get(hass)
    for capability in ("diagnostics", "events"):
        assert registry.async_get_issue(DOMAIN, f"{entry.entry_id}_{capability}_lost")


@pytest.mark.usefixtures("lekto")
async def test_back(hass: HomeAssistant) -> None:
    """A token with the rights again clears the repair."""
    entry = _entry(["diagnostics", "documents", "events", "mail", "names", "spaces", "upload"])
    entry.add_to_hass(hass)
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"{entry.entry_id}_diagnostics_lost",
        config_entry_id=entry.entry_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="diagnostics_lost",
    )

    await setup_integration(hass, entry)

    assert ir.async_get(hass).async_get_issue(DOMAIN, f"{entry.entry_id}_diagnostics_lost") is None


async def _repair(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, lekto: MagicMock
) -> tuple[MockConfigEntry, str]:
    """Set up an entry whose token lost system:read, and open the repair's flow."""
    entry = _entry()
    await setup_integration(hass, entry)
    answer_as(lekto, rights=WITHOUT_SYSTEM)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await async_setup_component(hass, "repairs", {})
    client = await hass_client()
    result = await start_repair_fix_flow(client, DOMAIN, f"{entry.entry_id}_diagnostics_lost")
    assert result["type"] == "menu"
    assert result["menu_options"] == ["new_token", "remove_entities"]
    assert result["description_placeholders"] == {"name": "Lekto", "rights": "system:read"}
    return entry, result["flow_id"]


async def test_repair_remove_entities(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    lekto: MagicMock,
    entity_registry: er.EntityRegistry,
) -> None:
    """Removing the entities forgets the capability, and the repair does not come back."""
    entry, flow_id = await _repair(hass, hass_client, lekto)
    assert entity_registry.async_get("sensor.lekto_jobs_failed") is not None
    client = await hass_client()

    result = await process_repair_fix_flow(client, flow_id, {"next_step_id": "remove_entities"})
    assert result["step_id"] == "remove_entities"
    result = await process_repair_fix_flow(client, flow_id, {})

    assert result["type"] == "create_entry"
    for entity_id in DIAGNOSTIC_SENSORS:
        assert entity_registry.async_get(entity_id) is None, entity_id
    assert entity_registry.async_get("sensor.lekto_inbox_open") is not None
    assert entry.data[CONF_CAPABILITIES] == [
        "documents",
        "events",
        "mail",
        "names",
        "spaces",
        "upload",
    ]
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"{entry.entry_id}_diagnostics_lost") is None


async def test_repair_new_token(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, lekto: MagicMock
) -> None:
    """Choosing a new token opens the dialog for it."""
    flow_id = (await _repair(hass, hass_client, lekto))[1]
    client = await hass_client()

    result = await process_repair_fix_flow(client, flow_id, {"next_step_id": "new_token"})

    assert result["type"] == "abort"
    assert result["reason"] == "reauth_started"
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]
    entry_id = hass.config_entries.async_entries(DOMAIN)[0].entry_id
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"{entry_id}_diagnostics_lost")


@pytest.mark.parametrize("data", [None, {"entry_id": "gone", "capability": "diagnostics"}])
async def test_repair_without_entry(
    hass: HomeAssistant, data: dict[str, str | int | float | None] | None
) -> None:
    """A repair whose entry is gone, or that carries nothing, cannot be fixed."""
    with pytest.raises(ValueError, match="entry"):
        await async_create_fix_flow(hass, "issue", data)


@pytest.mark.stream
async def test_stream_refused_after_lost_right(hass: HomeAssistant, lekto: MagicMock) -> None:
    """The stream refused because the token lost the events' rights sets the entry up again."""
    lekto.events.listen.side_effect = streams(FORBIDDEN)
    lekto.connect.side_effect = [me(), me(rights=MINIMAL)]
    lekto.auth.me.return_value = me(rights=MINIMAL)
    entry = _entry()

    await setup_integration(hass, entry)
    await hass.async_block_till_done()

    assert lekto.connect.await_count == 2
    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"{entry.entry_id}_events_lost")


def test_rights() -> None:
    """Each capability needs every right Lekto asks for its requests, all users' documents too."""
    assert {
        Capability.DIAGNOSTICS: {"system:read"},
        Capability.EVENTS: {"documents:read", "admin:documents_all"},
        Capability.NAMES: {"master_data:read"},
        Capability.SPACES: {"spaces:read", "admin:documents_all"},
        Capability.UPLOAD: {"documents:upload"},
        Capability.MAIL: {"system:read", "system:write", "manage:intake"},
        Capability.DOCUMENTS: {"documents:read", "admin:documents_all"},
    } == RIGHTS


@pytest.mark.parametrize("right", ["admin:mailboxes", "manage:intake"])
def test_mail_by_either_name(right: str) -> None:
    """The right over the mailboxes counts by its name and by the one an older Lekto gives it."""
    assert Capability.MAIL in capabilities(["system:read", "system:write", right])


def test_renamed_right_changes_nothing() -> None:
    """A Lekto updated to the new name leaves the capabilities as they are: no reload."""
    renamed = ["manage:intake" if right == "admin:mailboxes" else right for right in FULL]
    assert renamed != FULL
    assert capabilities(renamed) == capabilities(FULL) == frozenset(Capability)


@pytest.mark.parametrize(
    "capability", [None, *ENTITY_KEYS], ids=lambda capability: capability or "none"
)
async def test_entity_keys(
    hass: HomeAssistant,
    lekto: MagicMock,
    entity_registry: er.EntityRegistry,
    capability: Capability | None,
) -> None:
    """The repair removes exactly the entities each capability brings."""
    rights = MINIMAL if capability is None else [*MINIMAL, *RIGHTS[capability]]
    answer_as(lekto, rights=rights)
    entry = _entry()

    await setup_integration(hass, entry)

    keys = {
        registered.unique_id.removeprefix(f"{INSTANCE_ID}_")
        for registered in er.async_entries_for_config_entry(entity_registry, entry.entry_id)
    }
    always = {d.key for d in SENSORS if d.capability is None}
    assert keys - always == (set() if capability is None else ENTITY_KEYS[capability])


async def test_repair_after_rights_came_back(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    lekto: MagicMock,
    entity_registry: er.EntityRegistry,
) -> None:
    """A repair left open while a new token brought the rights back removes nothing."""
    entry, flow_id = await _repair(hass, hass_client, lekto)
    client = await hass_client()
    result = await process_repair_fix_flow(client, flow_id, {"next_step_id": "remove_entities"})

    answer_as(lekto, rights=FULL)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    result = await process_repair_fix_flow(client, flow_id, {})

    assert result["type"] == "abort"
    assert result["reason"] == "issue_gone"
    assert entity_registry.async_get("sensor.lekto_jobs_failed") is not None
    assert entry.data[CONF_CAPABILITIES] == [
        "diagnostics",
        "documents",
        "events",
        "mail",
        "names",
        "spaces",
        "upload",
    ]


async def test_entry_removed(hass: HomeAssistant, lekto: MagicMock) -> None:
    """Removing the entry removes its repairs."""
    answer_as(lekto, rights=MINIMAL)
    entry = _entry(["diagnostics"])
    await setup_integration(hass, entry)
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, f"{entry.entry_id}_diagnostics_lost")

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert registry.async_get_issue(DOMAIN, f"{entry.entry_id}_diagnostics_lost") is None


async def test_unknown_capability(hass: HomeAssistant, lekto: MagicMock) -> None:
    """A capability of another version is kept, and its repair goes."""
    answer_as(lekto, rights=MINIMAL)
    entry = _entry(["mail"])
    entry.add_to_hass(hass)
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"{entry.entry_id}_mail_lost",
        config_entry_id=entry.entry_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="mail_lost",
    )

    await setup_integration(hass, entry)

    assert entry.data[CONF_CAPABILITIES] == ["mail"]
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"{entry.entry_id}_mail_lost") is None


async def test_one_reload(hass: HomeAssistant, lekto: MagicMock) -> None:
    """Refused twice at once, the entry is set up again only once."""
    entry = _entry()
    await setup_integration(hass, entry)
    coordinator = entry.runtime_data

    async def answer() -> MeAny:
        # The second refusal comes while Lekto still answers the first.
        await asyncio.sleep(0)
        return me(rights=WITHOUT_SYSTEM)

    lekto.auth.me.side_effect = answer

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await asyncio.gather(
            coordinator.reload_if_rights_changed(), coordinator.reload_if_rights_changed()
        )
        await coordinator.reload_if_rights_changed()

    reload.assert_called_once_with(entry.entry_id)
    assert lekto.auth.me.await_count == 1


@pytest.mark.parametrize(
    "answer", [me(), LektoConnectionError("refused")], ids=["same rights", "no answer"]
)
async def test_reload_after_check_without_change(
    hass: HomeAssistant, lekto: MagicMock, answer: MeAny | Exception
) -> None:
    """A refusal that changed nothing leaves the next one free to set the entry up again."""
    entry = _entry()
    await setup_integration(hass, entry)
    coordinator = entry.runtime_data
    lekto.auth.me.side_effect = [answer, me(rights=WITHOUT_SYSTEM)]

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await coordinator.reload_if_rights_changed()
        reload.assert_not_called()
        await coordinator.reload_if_rights_changed()

    reload.assert_called_once_with(entry.entry_id)


@pytest.mark.parametrize("rights", [None, WITHOUT_SYSTEM], ids=["same rights", "other rights"])
async def test_update_during_rights_check(
    hass: HomeAssistant,
    lekto: MagicMock,
    freezer: FrozenDateTimeFactory,
    rights: list[str] | None,
) -> None:
    """An update seen while the check of the rights runs sets the entry up again, once."""
    entry = _entry()
    await setup_integration(hass, entry)
    coordinator = entry.runtime_data
    answered = asyncio.Event()

    async def slow_me() -> MeAny:
        await answered.wait()
        return me() if rights is None else me(rights=rights)

    lekto.auth.me.side_effect = slow_me
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        check = asyncio.ensure_future(coordinator.reload_if_rights_changed())
        await asyncio.sleep(0)
        lekto.version.get.return_value = version(
            lekto_version="0.20.0", latest=None, update_available=False
        )
        await next_update(hass, freezer)
        answered.set()
        await check
        await next_update(hass, freezer)

    reload.assert_called_once_with(entry.entry_id)
