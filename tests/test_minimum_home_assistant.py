"""The minimum Home Assistant: hacs.json is the one source, everything else follows it."""

import json
import re
import tomllib
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
MINIMUM = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))["homeassistant"]
SHORT = ".".join(MINIMUM.split(".")[:2])
# A release ends at a digit, so one at a sentence's end counts and 2026.11.0.1 is no release.
RELEASE = r"(?<![\d.])20[0-9]{2}\.[0-9]+(?:\.[0-9]+)?(?!\.?\d)"
PAGES = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "docs").glob("*.md"))


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def test_minimum_is_a_release() -> None:
    """The minimum names a release, as ``YYYY.M.P``."""
    assert re.fullmatch(r"[0-9]{4}\.[0-9]{1,2}\.[0-9]+", MINIMUM)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("README.md", f"Home Assistant {SHORT} or newer"),
        ("docs/installation.md", f"Home Assistant {SHORT} or newer"),
        (".github/release-drafter.yml", f"Home Assistant ({SHORT} or later)"),
        ("CLAUDE.md", f"Home Assistant {SHORT} or newer"),
        ("DEVELOPMENT.md", f"Home Assistant from {MINIMUM}"),
    ],
)
def test_texts_name_the_minimum(path: str, text: str) -> None:
    """The texts a user reads name the minimum of hacs.json, as ``YYYY.M``."""
    words = " ".join((ROOT / path).read_text(encoding="utf-8").split())

    assert text in words


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("Tested with Home Assistant 2026.12.", ["2026.12"]),
        ("Home Assistant 2026.11.0, or newer", ["2026.11.0"]),
        ("Home Assistant 2026.11.0.1", []),
        ("version 12026.11 and 2026.11a", ["2026.11"]),
    ],
)
def test_a_release_is_found_where_it_stands(text: str, named: list[str]) -> None:
    """A release at a sentence's end is found, one with a further part is not read in half."""
    assert re.findall(RELEASE, text) == named


@pytest.mark.parametrize(
    "path", ["README.md", ".github/release-drafter.yml", "CLAUDE.md", "DEVELOPMENT.md", *PAGES]
)
def test_texts_name_no_other_release(path: str) -> None:
    """Each release of Home Assistant a text names is the minimum, none beside it."""
    text = (ROOT / path).read_text(encoding="utf-8")

    assert set(re.findall(RELEASE, text)) <= {SHORT, MINIMUM}


def test_dev_group_pins_home_assistant_not_below_the_minimum() -> None:
    """The dev group pins pytest-homeassistant exactly, at the minimum or newer."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    pins = [
        requirement
        for requirement in project["dependency-groups"]["dev"]
        if re.match(r"pytest-homeassistant\b", requirement)
    ]

    assert len(pins) == 1
    pinned = re.fullmatch(r"pytest-homeassistant==([0-9.]+)", pins[0])
    assert pinned is not None
    assert _version(pinned[1]) >= _version(MINIMUM)


def test_hassfest_image_is_the_locked_release() -> None:
    """The tag of the hassfest image is the Home Assistant of uv.lock."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    image = re.search(r"HASSFEST_IMAGE: \S+:([^:@\s]+)@", workflow)
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {package["name"]: package["version"] for package in lock["package"]}

    assert image is not None
    assert image[1] == locked["homeassistant"]


def test_the_lock_is_not_older_than_the_minimum() -> None:
    """The tests run a Home Assistant at least as new as the one the integration promises."""
    assert _version(metadata.version("homeassistant")) >= _version(MINIMUM)


def test_ci_tests_the_minimum() -> None:
    """The CI job of the minimum reads hacs.json and the final check waits for it."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "jq -r .homeassistant hacs.json" in workflow
    assert (
        re.findall(r"pytest-homeassistant==[^\"\s]+", workflow)
        == ["pytest-homeassistant==${minimum}"] * 2
    )
    assert re.search(r"needs: \[[^\]]*\btests-minimum\b", workflow)
