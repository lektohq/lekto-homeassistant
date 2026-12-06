"""Every action the workflows use is pinned to a commit.

Run with `python3 -m unittest discover -s .github/scripts`. A tag can be moved to other code
after the fact, a commit cannot; `release.yml` attaches the archive to the release with
`contents: write`. The version stands in a comment beside the commit (`@<sha> # v6.1.0`):
Renovate reads it to update both, and leaves a commit without one alone. The image of hassfest
stands with its tag and digest for the same reason, and no checkout leaves the token in the
working tree.
"""

import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(\S+)(.*)$")
PINNED = re.compile(r"[^@\s]+@[0-9a-f]{40}")
VERSION = re.compile(r"\s+#\s*v\d+(?:\.\d+){0,2}\s*")
IMAGE = re.compile(r"^\s*(?:[A-Z_]*IMAGE|image|container):\s*(\S+)\s*(?:#.*)?$")
PINNED_IMAGE = re.compile(r"[^@:\s]+(?::\d+)?[^@\s]*:[^@\s]+@sha256:[0-9a-f]{64}")
CHECKOUT = re.compile(r"^(\s*)(-\s+)?uses:\s*actions/checkout@")
DASH = re.compile(r"^(\s*)-\s")
# Whatever the registry: a tag alone can be moved.
COMMAND = re.compile(r"\bdocker\s+(?:(?:container|image)\s+)?(?:run|pull|create)\b")
VARIABLE = re.compile(r"\$\{?[A-Za-z_]*IMAGE\}?")
SEPARATOR = re.compile(r"&&|\|\||;|\|")
REGISTRY_IMAGE = re.compile(r"(?:ghcr\.io|docker\.io|quay\.io|gcr\.io)/[^\s\"']+")


def uses() -> list[tuple[str, str, str]]:
    """Every `uses:` of the workflows: where it stands, what it names, what follows."""
    found = []
    for workflow in sorted(WORKFLOWS.glob("*.y*ml")):
        for number, line in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
            match = USES.match(line)
            if match is not None:
                found.append((f"{workflow.name}:{number}", match.group(1), match.group(2)))
    return found


def _names_pinned_image(command: str) -> bool:
    """Whether a word of one command is a variable of an image or an image with its digest."""
    words = [word.strip("\"'") for word in command.split()]
    return any(VARIABLE.fullmatch(word) or PINNED_IMAGE.fullmatch(word) for word in words)


def unpinned_images(lines: list[str]) -> list[int]:
    """Return the numbers of the lines that name an image in a command without tag and digest."""
    found = []
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith("#") or IMAGE.match(line):
            continue
        if any(not PINNED_IMAGE.fullmatch(image) for image in REGISTRY_IMAGE.findall(line)) or any(
            COMMAND.search(command) and not _names_pinned_image(command)
            for command in SEPARATOR.split(line)
        ):
            found.append(number)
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


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def checkouts_keeping_the_token_in(lines: list[str]) -> list[int]:
    """Return the numbers of the checkouts among `lines` without `persist-credentials: false`."""
    found = []
    for number, line in enumerate(lines):
        match = CHECKOUT.match(line)
        if match is None:
            continue
        start = number
        # A `uses:` below a `- name:` belongs to the step that the dash above it opens.
        while match[2] is None and not (
            DASH.match(lines[start]) and _indent(lines[start]) < _indent(line)
        ):
            start -= 1
        # The step ends at the next line that is no deeper than its dash.
        step = [lines[start].strip()]
        for following in lines[start + 1 :]:
            if following.strip() and _indent(following) <= _indent(lines[start]):
                break
            step.append(following.strip())
        if "persist-credentials: false" not in step:
            found.append(number + 1)
    return found


def checkouts_keeping_the_token() -> list[str]:
    """Every checkout of the workflows without `persist-credentials: false` in its own step."""
    return [
        f"{workflow.name}:{number}"
        for workflow in sorted(WORKFLOWS.glob("*.y*ml"))
        for number in checkouts_keeping_the_token_in(
            workflow.read_text(encoding="utf-8").splitlines()
        )
    ]


class PinnedActionsTest(unittest.TestCase):
    """The pins of the actions, the images and the checkouts of the workflows."""

    def test_finds_the_actions(self) -> None:
        """The workflows are found: they use more than ten actions."""
        self.assertGreater(len(uses()), 10)

    def test_every_action_is_pinned_to_a_commit_with_its_version(self) -> None:
        """Every action stands with its commit and its version in a comment."""
        unpinned = [
            f"{where}: {target}{rest}"
            for where, target, rest in uses()
            if not target.startswith("./")  # An action of this repository is not pinned.
            and not (PINNED.fullmatch(target) and VERSION.fullmatch(rest))
        ]
        self.assertEqual(unpinned, [])

    def test_a_tag_or_a_commit_without_its_version_is_unpinned(self) -> None:
        """A tag, a short commit and a commit without its version count as unpinned."""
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
        """The workflows name at least one image."""
        self.assertGreaterEqual(len(images()), 1)

    def test_every_image_has_its_tag_and_digest(self) -> None:
        """Every image stands with its tag and its digest."""
        unpinned = [
            f"{where}: {image}" for where, image in images() if not PINNED_IMAGE.fullmatch(image)
        ]
        self.assertEqual(unpinned, [])

    def test_a_tag_alone_or_a_digest_alone_is_unpinned(self) -> None:
        """A tag alone, a digest alone and a short digest count as unpinned."""
        digest = "sha256:" + "0123456789abcdef" * 4
        for image, pinned in [
            (f"ghcr.io/home-assistant/hassfest:2026.11.0@{digest}", True),
            ("ghcr.io/home-assistant/hassfest:2026.11.0", False),
            (f"ghcr.io/home-assistant/hassfest@{digest}", False),
            (f"ghcr.io/home-assistant/hassfest:latest@{digest[:-1]}", False),
        ]:
            self.assertEqual(bool(PINNED_IMAGE.fullmatch(image)), pinned, image)

    def test_no_checkout_keeps_the_token(self) -> None:
        """No checkout of the workflows leaves the token in the working tree."""
        self.assertEqual(checkouts_keeping_the_token(), [])

    def test_a_checkout_keeps_the_token_in_each_form_of_its_step(self) -> None:
        """A checkout that keeps the token is found, with or without a name before it."""
        use = "actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803 # v6.1.0"
        safe = "        with:\n          persist-credentials: false"
        named = f"      - name: Check out\n        uses: {use}"
        for step, keeps in [
            (f"      - uses: {use}", True),
            (f"      - uses: {use}\n        with:\n          ref: x", True),
            (f"      - uses: {use}\n{safe}", False),
            (named, True),
            (f"{named}\n{safe}", False),
            (f"{named}\n      - name: Other\n{safe}", True),
        ]:
            lines = ["steps:", *step.splitlines()]
            self.assertEqual(bool(checkouts_keeping_the_token_in(lines)), keeps, step)

    def test_an_image_in_a_command_has_its_tag_and_digest(self) -> None:
        """A docker command names its image as a variable or with its tag and digest."""
        digest = "sha256:" + "0123456789abcdef" * 4
        pinned = f"ghcr.io/home-assistant/hassfest:2026.11.0@{digest}"
        for line, unpinned in [
            (f'      - run: docker run --rm "{pinned}"', False),
            ("      - run: docker run --rm ghcr.io/home-assistant/hassfest:latest", True),
            ("      - run: docker run --rm homeassistant/hassfest:latest", True),
            ("      - run: docker run --rm alpine:3.20 true", True),
            ("      - run: docker run --rm mcr.microsoft.com/devcontainers/python:3.14", True),
            ("      - run: docker pull alpine", True),
            ("      - run: docker container run --rm alpine:3.20 true", True),
            ("      - run: docker image pull alpine:3.20", True),
            (
                '      - run: docker pull "$HASSFEST_IMAGE" && docker run --rm alpine:3.20 true',
                True,
            ),
            (
                '      - run: docker pull "$HASSFEST_IMAGE" && docker run --rm "$HASSFEST_IMAGE"',
                False,
            ),
            ("      - run: docker create ${HASSFEST_IMAGE}", False),
            (f"      - run: docker run --rm ghcr.io/home-assistant/hassfest@{digest}", True),
            ('      - run: docker run --rm "$HASSFEST_IMAGE"', False),
            ("      # renovate: datasource=docker depName=ghcr.io/home-assistant/hassfest", False),
            ("      HASSFEST_IMAGE: ghcr.io/home-assistant/hassfest:latest", False),
        ]:
            self.assertEqual(bool(unpinned_images([line])), unpinned, line)

    def test_a_container_is_read_like_an_image(self) -> None:
        """A job's `container:` is read like an `image:`, also with a comment after it."""
        digest = "sha256:" + "0123456789abcdef" * 4
        for line, pinned in [
            (f"    container: python:3.14-slim@{digest}", True),
            ("    container: python:3.14-slim", False),
            (f"    container: python:3.14-slim@{digest} # raised by hand", True),
            ("    container: python:3.14-slim # raised by hand", False),
            ("      image: python:3.14-slim # raised by hand", False),
        ]:
            match = IMAGE.match(line)
            assert match is not None
            self.assertEqual(bool(PINNED_IMAGE.fullmatch(match[1])), pinned, line)

    def test_no_command_names_an_unpinned_image(self) -> None:
        """No command of the workflows names an image without its tag and digest."""
        self.assertEqual(
            [
                f"{workflow.name}:{number}"
                for workflow in sorted(WORKFLOWS.glob("*.y*ml"))
                for number in unpinned_images(workflow.read_text(encoding="utf-8").splitlines())
            ],
            [],
        )


if __name__ == "__main__":
    unittest.main()
