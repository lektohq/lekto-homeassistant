"""Every action the workflows use is pinned to a commit: `python3 -m unittest discover -s
.github/scripts`.

A tag can be moved to other code after the fact, a commit cannot; `release.yml` attaches the
archive to the release with `contents: write`. The version stands in a comment beside the commit
(`@<sha> # v6.1.0`): Renovate reads it to update both, and leaves a commit without one alone.
The image of hassfest stands with its tag and digest for the same reason, and no checkout leaves
the token in the working tree."""

import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)(.*)$")
PINNED = re.compile(r"[^@\s]+@[0-9a-f]{40}")
VERSION = re.compile(r"\s+#\s*v\d+(?:\.\d+){0,2}\s*")
IMAGE = re.compile(r"^\s*(?:[A-Z_]*IMAGE|image):\s*(\S+)\s*$")
PINNED_IMAGE = re.compile(r"[^@:\s]+(?::\d+)?[^@\s]*:[^@\s]+@sha256:[0-9a-f]{64}")
CHECKOUT = re.compile(r"^(\s*)-\s+uses:\s*actions/checkout@")


def uses() -> list[tuple[str, str, str]]:
    """Every `uses:` of the workflows: where it stands, what it names, what follows."""
    found = []
    for workflow in sorted(WORKFLOWS.glob("*.y*ml")):
        for number, line in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
            match = USES.match(line)
            if match is not None:
                found.append((f"{workflow.name}:{number}", match.group(1), match.group(2)))
    return found


def images() -> list[tuple[str, str]]:
    """Every image the workflows name in an `image:` or `*_IMAGE:`: where it stands, what it is."""
    found = []
    for workflow in sorted(WORKFLOWS.glob("*.y*ml")):
        for number, line in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
            match = IMAGE.match(line)
            if match is not None:
                found.append((f"{workflow.name}:{number}", match.group(1)))
    return found


def checkouts_keeping_the_token() -> list[str]:
    """Every checkout of the workflows without `persist-credentials: false` in its own step."""
    found = []
    for workflow in sorted(WORKFLOWS.glob("*.y*ml")):
        lines = workflow.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines):
            match = CHECKOUT.match(line)
            if match is None:
                continue
            # The step ends at the next line that is no deeper than the dash of its `uses:`.
            step = []
            for following in lines[number + 1 :]:
                if following.strip() and len(following) - len(following.lstrip()) <= len(match[1]):
                    break
                step.append(following.strip())
            if "persist-credentials: false" not in step:
                found.append(f"{workflow.name}:{number + 1}")
    return found


class PinnedActionsTest(unittest.TestCase):
    def test_finds_the_actions(self) -> None:
        self.assertGreater(len(uses()), 10)

    def test_every_action_is_pinned_to_a_commit_with_its_version(self) -> None:
        unpinned = [
            f"{where}: {target}{rest}"
            for where, target, rest in uses()
            if not target.startswith("./")  # An action of this repository is not pinned.
            and not (PINNED.fullmatch(target) and VERSION.fullmatch(rest))
        ]
        self.assertEqual(unpinned, [])

    def test_a_tag_or_a_commit_without_its_version_is_unpinned(self) -> None:
        sha = "d23441a48e516b6c34aea4fa41551a30e30af803"
        for line, pinned in [
            (f"      - uses: actions/checkout@{sha} # v6.1.0", True),
            (f"        uses: actions/cache/save@{sha} # v5", True),
            ("      - uses: actions/checkout@v6", False),
            ("      - uses: actions/checkout@v6.1.0 # v6.1.0", False),
            (f"      - uses: actions/checkout@{sha}", False),
            (f"      - uses: actions/checkout@{sha[:12]} # v6.1.0", False),
        ]:
            match = USES.match(line)
            assert match is not None
            target, rest = match.groups()
            ok = bool(PINNED.fullmatch(target) and VERSION.fullmatch(rest))
            self.assertEqual(ok, pinned, line)

    def test_finds_the_images(self) -> None:
        self.assertGreaterEqual(len(images()), 1)

    def test_every_image_has_its_tag_and_digest(self) -> None:
        unpinned = [
            f"{where}: {image}" for where, image in images() if not PINNED_IMAGE.fullmatch(image)
        ]
        self.assertEqual(unpinned, [])

    def test_a_tag_alone_or_a_digest_alone_is_unpinned(self) -> None:
        digest = "sha256:" + "0123456789abcdef" * 4
        for image, pinned in [
            (f"ghcr.io/home-assistant/hassfest:2026.11.0@{digest}", True),
            ("ghcr.io/home-assistant/hassfest:2026.11.0", False),
            (f"ghcr.io/home-assistant/hassfest@{digest}", False),
            (f"ghcr.io/home-assistant/hassfest:latest@{digest[:-1]}", False),
        ]:
            self.assertEqual(bool(PINNED_IMAGE.fullmatch(image)), pinned, image)

    def test_no_checkout_keeps_the_token(self) -> None:
        self.assertEqual(checkouts_keeping_the_token(), [])


if __name__ == "__main__":
    unittest.main()
