"""The translations: both languages agree, and every text the code and its files ask for exists."""

import ast
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import load_yaml_dict
from pytest_homeassistant.common import MockConfigEntry

from custom_components.lekto import const
from custom_components.lekto.capabilities import ENTITY_KEYS
from custom_components.lekto.const import DOMAIN, EVENT_FIELDS
from custom_components.lekto.event import REVIEW_LANES

from . import setup_integration

if TYPE_CHECKING:
    from collections.abc import Iterator

INTEGRATION = Path(__file__).parent.parent / "custom_components" / "lekto"
LANGUAGES = ("en", "de")
STRINGS: dict[str, Any] = {
    language: json.loads((INTEGRATION / "translations" / f"{language}.json").read_text("utf-8"))
    for language in LANGUAGES
}
PLACEHOLDER = re.compile(r"\{(\w+)\}")
RAISED = re.compile(r"(Error|Failed|NotReady)$")
# The keys of an f-string the code builds; any other f-string fails the test until it is listed.
EXPANDED = {"f'{capability}_lost'": {f"{capability}_lost" for capability in ENTITY_KEYS}}


def _flat(node: Any, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], str]:
    """Return the texts of a translation file by the path of their keys."""
    if isinstance(node, dict):
        return {k: v for key, child in node.items() for k, v in _flat(child, (*path, key)).items()}
    return {path: node}


def _names(text: str) -> set[str]:
    return set(PLACEHOLDER.findall(text))


def _modules() -> Iterator[tuple[str, ast.Module]]:
    for path in sorted(INTEGRATION.glob("*.py")):
        yield path.name, ast.parse(path.read_text(encoding="utf-8"))


def _constants(nodes: Iterator[ast.AST]) -> set[str]:
    found: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
    return found


def _returned(name: str) -> set[str]:
    """Return the texts a function of the integration returns as constants."""
    return _constants(
        node.value
        for _, tree in _modules()
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef) and function.name == name
        for node in ast.walk(function)
        if isinstance(node, ast.Return) and node.value is not None
    )


def _dict_keys(node: ast.AST) -> set[str]:
    return _constants(
        key
        for child in ast.walk(node)
        if isinstance(child, ast.Dict)
        for key in child.keys
        if key is not None
    )


def _keys(node: ast.expr) -> set[str]:
    """Return the keys a ``translation_key`` expression may name."""
    match node:
        case ast.Constant(value=str() as value):
            return {value}
        case ast.IfExp():
            return _keys(node.body) | _keys(node.orelse)
        case ast.Call(func=ast.Name(id="too_old_or"), args=[_, second]):
            return {"lekto_too_old"} | _keys(second)
        case ast.JoinedStr():
            return EXPANDED[ast.unparse(node)]
        case ast.Name(id="key"):
            return _returned("connect_error")
    pytest.fail(f"The test cannot read the translation key {ast.unparse(node)}")


def _filled(node: ast.expr | None, tree: ast.Module) -> set[str]:
    """Return the placeholders an expression may fill: the keys of its dicts, or of a function's."""
    match node:
        case ast.Dict():
            return _dict_keys(node)
        case ast.IfExp():
            return _filled(node.body, tree) | _filled(node.orelse, tree)
        case ast.Call(func=ast.Name(id=name)):
            return {
                key
                for function in ast.walk(tree)
                if isinstance(function, ast.FunctionDef) and function.name == name
                for key in _dict_keys(function)
            }
    return set()


def _raises() -> Iterator[tuple[set[str], set[str]]]:
    """Return the keys and the placeholders of each exception the code raises with a key."""
    for _, tree in _modules():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            match node.func:
                case ast.Subscript():
                    pass
                case ast.Name(id=name) | ast.Attribute(attr=name) if RAISED.search(name):
                    pass
                case _:
                    continue
            arguments = {keyword.arg: keyword.value for keyword in node.keywords}
            if "translation_key" in arguments:
                yield (
                    _keys(arguments["translation_key"]),
                    _filled(arguments.get("translation_placeholders"), tree),
                )


def _issues() -> Iterator[tuple[set[str], set[str]]]:
    for _, tree in _modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("async_create_issue"):
                arguments = {keyword.arg: keyword.value for keyword in node.keywords}
                yield (
                    _keys(arguments["translation_key"]),
                    _filled(arguments.get("translation_placeholders"), tree),
                )


def _keyword_constants(module: str, argument: str) -> set[str]:
    tree = ast.parse((INTEGRATION / module).read_text(encoding="utf-8"))
    return _constants(
        keyword.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == argument
    )


def test_languages_have_the_same_keys() -> None:
    """German has every text English has, and no other."""
    english, german = (set(_flat(STRINGS[language])) for language in LANGUAGES)

    assert english - german == set()
    assert german - english == set()


def test_languages_have_the_same_placeholders() -> None:
    """A text names the same placeholders in both languages."""
    english, german = (_flat(STRINGS[language]) for language in LANGUAGES)

    differing = {
        ".".join(key): (_names(english[key]), _names(german[key]))
        for key in english.keys() & german.keys()
        if _names(english[key]) != _names(german[key])
    }

    assert not differing


@pytest.mark.parametrize("language", LANGUAGES)
def test_exceptions_have_their_texts(language: str) -> None:
    """Each key the code raises has a text, which names only placeholders the code fills."""
    texts = {key: value["message"] for key, value in STRINGS[language]["exceptions"].items()}
    raised = list(_raises())
    used = set().union(*(keys for keys, _ in raised))

    assert used
    assert used <= texts.keys()
    for key in used:
        filled = set().union(*(names for keys, names in raised if key in keys))
        assert _names(texts[key]) <= filled, key
    for keys, names in raised:
        assert names <= set().union(*(_names(texts[key]) for key in keys)), keys


@pytest.mark.parametrize("language", LANGUAGES)
def test_issues_have_their_texts(language: str) -> None:
    """Each repair the code raises has a title, and its texts name only placeholders it fills."""
    issues = STRINGS[language]["issues"]
    raised = list(_issues())
    used = set().union(*(keys for keys, _ in raised))

    assert used
    assert used <= issues.keys()
    for key in used:
        filled = set().union(*(names for keys, names in raised if key in keys))
        texts = {
            path: text
            for path, text in _flat(issues[key]).items()
            if path[-1] in {"title", "description"} and "fix_flow" not in path
        }
        assert any(path == ("title",) for path in texts), key
        assert all(_names(text) <= filled for text in texts.values()), key


@pytest.mark.parametrize("language", LANGUAGES)
def test_repair_flows_have_their_texts(language: str) -> None:
    """The steps and aborts of the repairs have texts, with only placeholders the flow fills."""
    tree = ast.parse((INTEGRATION / "repairs.py").read_text(encoding="utf-8"))
    filled = set().union(
        *(
            _filled(keyword.value, tree)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            for keyword in node.keywords
            if keyword.arg == "description_placeholders"
        )
    )
    flows = [
        issue["fix_flow"] for issue in STRINGS[language]["issues"].values() if "fix_flow" in issue
    ]
    steps = set().union(*(flow["step"].keys() for flow in flows))
    aborts = set().union(*(flow["abort"].keys() for flow in flows))

    assert _keyword_constants("repairs.py", "step_id") <= steps
    assert _keyword_constants("repairs.py", "reason") <= aborts
    for flow in flows:
        for text in _flat(flow).values():
            assert _names(text) <= filled


@pytest.mark.parametrize("language", LANGUAGES)
def test_flows_have_their_texts(language: str) -> None:
    """The steps, aborts and errors of the config and options flows have texts."""
    strings = STRINGS[language]
    steps = set(strings["config"]["step"]) | set(strings["options"]["step"])
    aborts = set(strings["config"]["abort"]) | set(strings["options"]["abort"])
    errors = set(strings["config"]["error"]) | set(strings["options"].get("error", {}))
    tree = ast.parse((INTEGRATION / "config_flow.py").read_text(encoding="utf-8"))
    raised = {
        value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and (
            (isinstance(key, ast.Constant) and key.value == "base")
            or (isinstance(key, ast.Name) and key.id.startswith("CONF_"))
        )
    } | _returned("connect_error")

    assert _keyword_constants("config_flow.py", "step_id") <= steps
    assert _keyword_constants("config_flow.py", "reason") <= aborts
    assert raised <= errors


@pytest.mark.parametrize("language", LANGUAGES)
async def test_forms_have_their_texts(
    hass: HomeAssistant, lekto: object, config_entry: MockConfigEntry, language: str
) -> None:
    """Each field of a form has a label, and no text names a placeholder the form does not fill."""
    assert lekto
    assert await setup_integration(hass, config_entry)
    forms = {
        "config": [
            await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER}),
            await config_entry.start_reauth_flow(hass),
            await config_entry.start_reconfigure_flow(hass),
        ],
        "options": [await hass.config_entries.options.async_init(config_entry.entry_id)],
    }
    strings = STRINGS[language]

    for section, results in forms.items():
        for result in results:
            assert result["type"] == "form"
            step = strings[section]["step"][result["step_id"]]
            filled = set(result["description_placeholders"] or {})
            assert result["data_schema"] is not None
            assert {str(key) for key in result["data_schema"].schema} <= step["data"].keys()
            for text in (value for path, value in _flat(step).items() if path[0] != "data"):
                assert _names(text) <= filled, result["step_id"]
            for text in strings[section].get("error", {}).values():
                assert _names(text) <= filled, result["step_id"]


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.usefixtures("lekto")
async def test_entities_have_their_texts(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    language: str,
) -> None:
    """Each entity has a name, each enum state, event type, event attribute and lane a text."""
    assert await setup_integration(hass, config_entry)
    entities = STRINGS[language]["entity"]
    registered = er.async_entries_for_config_entry(entity_registry, config_entry.entry_id)

    named = [entry for entry in registered if entry.translation_key]
    assert named
    for entry in named:
        entity = entities[entry.domain][entry.translation_key]
        assert "name" in entity, entry.entity_id
        for option in (entry.capabilities or {}).get("options", []):
            assert option in entity["state"], (entry.entity_id, option)
        for event_type in (entry.capabilities or {}).get("event_types", []):
            assert event_type in entity["state_attributes"]["event_type"]["state"], event_type

    attributes = entities["event"]["document"]["state_attributes"]
    for attribute in ("document_id", "lane", *EVENT_FIELDS):
        assert "name" in attributes[attribute], attribute
    for lane in REVIEW_LANES:
        assert lane in attributes["lane"]["state"], lane


@pytest.mark.parametrize("language", LANGUAGES)
def test_services_have_their_texts(language: str) -> None:
    """Each action and each field has a name and a description; each selector has its options."""
    services = STRINGS[language]["services"]
    described = load_yaml_dict(str(INTEGRATION / "services.yaml"))

    assert services.keys() == described.keys()
    for name, service in described.items():
        assert {"name", "description"} <= services[name].keys(), name
        fields = services[name].get("fields", {})
        assert fields.keys() == service.get("fields", {}).keys(), name
        for field, text in fields.items():
            assert {"name", "description"} <= text.keys(), (name, field)
    selected = {
        field["selector"]["select"]["translation_key"]
        for service in described.values()
        for field in service.get("fields", {}).values()
        if "translation_key" in field.get("selector", {}).get("select", {})
    } | {
        getattr(const, keyword.value.id)
        for node in ast.walk(
            ast.parse((INTEGRATION / "config_flow.py").read_text(encoding="utf-8"))
        )
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "translation_key" and isinstance(keyword.value, ast.Name)
    }
    assert selected
    assert all("options" in STRINGS[language]["selector"][key] for key in selected)
