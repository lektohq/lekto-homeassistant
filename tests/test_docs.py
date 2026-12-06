"""The documentation: what it names has to exist."""

import re
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from . import setup_integration

ROOT = Path(__file__).parent.parent
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
ENTITY_ID = re.compile(r"\b(?:sensor|event|update)\.lekto\w*")
TABLE_ROW = re.compile(r"^\| .* \| `(?P<en>\w+\.\w+)` \| `(?P<de>\w+\.\w+)` \|$", re.MULTILINE)


def table() -> dict[str, set[str]]:
    """Return the ids of the table in docs/sensors.md, by language."""
    rows = TABLE_ROW.findall((ROOT / "docs" / "sensors.md").read_text())
    return {"en": {en for en, _ in rows}, "de": {de for _, de in rows}}


@pytest.mark.parametrize("language", ["en", "de"])
@pytest.mark.usefixtures("lekto")
async def test_entity_ids(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    language: str,
) -> None:
    """The table names every entity's id in the language the integration was set up in."""
    await hass.config.async_update(language=language)

    await setup_integration(hass, config_entry)

    ids = {
        e.entity_id
        for e in er.async_entries_for_config_entry(entity_registry, config_entry.entry_id)
    }
    assert table()[language] == ids


def test_examples_name_english_ids() -> None:
    """Every id the pages name outside the table is an English one."""
    named = {
        entity_id
        for page in PAGES
        for entity_id in ENTITY_ID.findall(TABLE_ROW.sub("", page.read_text()))
    }
    assert named
    assert named <= table()["en"]


@pytest.mark.parametrize("page", [p for p in PAGES if p.name != "sensors.md"], ids=lambda p: p.name)
def test_pages_with_ids_point_to_the_table(page: Path) -> None:
    """A page that names an id says where to look up one's own, the table of sensors.md."""
    text = page.read_text()

    if ENTITY_ID.search(TABLE_ROW.sub("", text)):
        assert "sensors.md#entity-ids" in text


def test_sensors_page_holds_the_entity_ids_section() -> None:
    """The anchor the pages point to exists."""
    text = (ROOT / "docs" / "sensors.md").read_text()

    assert re.search(r"^#+ Entity ids$", text, re.MULTILINE)
