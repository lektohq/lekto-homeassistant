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
        ("CLAUDE.md", f"Home Assistant from {MINIMUM}"),
    ],
)
def test_texts_name_the_minimum(path: str, text: str) -> None:
    """The texts a user reads name the minimum of hacs.json, as ``YYYY.M``."""
    words = " ".join((ROOT / path).read_text(encoding="utf-8").split())

    assert text in words


@pytest.mark.parametrize(
    "path", ["README.md", "docs/installation.md", ".github/release-drafter.yml", "CLAUDE.md"]
)
def test_texts_name_no_other_release(path: str) -> None:
    """Each release of Home Assistant a text names is the minimum, none beside it."""
    text = (ROOT / path).read_text(encoding="utf-8")

    named = set(re.findall(r"(?<![\d.])20[0-9]{2}\.[0-9]+(?:\.[0-9]+)?(?![\d.])", text))

    assert named <= {SHORT, MINIMUM}


def test_dev_group_starts_at_the_minimum() -> None:
    """The lower bound of the Home Assistant in the dev group is the minimum."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    bounds = [
        requirement
        for requirement in project["dependency-groups"]["dev"]
        if re.match(r"pytest-homeassistant\b", requirement)
    ]

    assert bounds == [f"pytest-homeassistant>={MINIMUM}"]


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
