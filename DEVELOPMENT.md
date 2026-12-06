# Developing the integration

How the integration is built, tested and released, and the rules for its code. What it does for
its users: [README.md](README.md) and [`docs/`](docs/README.md).

## Setup and checks

Open the repository in its devcontainer (`.devcontainer/`, `Dockerfile.dev`: Python 3.14, uv,
gh, Claude Code; the virtual environment lives in `/home/vscode/.local/dev-venv`). It runs
`script/setup` once (dependencies, Git hooks) and `script/bootstrap` at every start
(dependencies). Outside the devcontainer, `script/setup` creates a local `.venv` first.

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                    # with coverage; fails below 95 %
uv run typos
uv run yamllint .
uv run prek run --all-files      # every hook at once, as before each commit
python3 -m unittest discover -s .github/scripts   # every action is pinned to a commit
script/develop                   # Home Assistant with the integration on http://localhost:8123
```

Run all checks before every commit; `script/setup` installs them as a Git hook (`prek install`).
CI also runs hassfest, Home Assistant's own check of the integration, from its image
`ghcr.io/home-assistant/hassfest` of the release the tests run against. hassfest skips
`quality_scale.yaml` and the checks of its rules for a custom integration:
`tests/test_quality_scale.py` holds what it would check.

## Layout

| Path | Content |
| --- | --- |
| `custom_components/lekto/` | The integration: `manifest.json` (version `0.0.0`, set from the tag on release), `__init__.py` (setup), `capabilities.py` (what the token's rights allow), `repairs.py` (a right the token lost, a Lekto too old), `config_flow.py` (also the options: the document event's fields), `names.py` (kept names of contacts, types, tags, spaces), `coordinator.py` (the numbers, every 60 s), `stream.py` (Lekto's events, connected again when lost; it knows whether the stream flows), `entity.py` (the base entity with the device, and the one that follows the coordinator), `sensor.py`, `event.py` (the document event), `update.py` (the newest release of Lekto), `services.py` and `services.yaml` (the actions), `diagnostics.py`, `const.py`, `icons.json`, `translations/` (en, de), `quality_scale.yaml` (the state of every rule; all done, Platinum in `manifest.json`), `brand/` (the owl as icon) |
| `docs/` | The user documentation, after the `docs-*` rules of the quality scale |
| `hacs.json` | What the Marketplace reads: name, Home Assistant from 2026.11.0, a release as `lekto.zip` |
| `tests/` | pytest with the fixtures of `pytest-homeassistant` (`hass`, `MockConfigEntry`, …); `setup_integration` in `tests/__init__.py` sets an entry up; `tests/ruff.toml` adjusts the rules for tests |
| `config/` | The Home Assistant of `script/develop`: only `configuration.yaml` is in git |
| `script/` | `setup`, `bootstrap`, `develop` (Home Assistant with the integration on port 8123) |
| `.github/` | Workflows (`ci.yml`, `release.yml`, `site.yml` (rebuilds lekto.dev on a release), Release Drafter, labels, stale, lock), labels, templates, `scripts/` (the test of the action pins) |

## Rules for the code

- The integration talks to Lekto only through pylekto; no HTTP of its own. `manifest.json` pins
  pylekto exactly (`pylekto==<version>`), as Home Assistant requires, and the dev group of
  `pyproject.toml` the same, so the tests run what users get; Renovate raises it.
- The integration runs with every Lekto from `MINIMUM_LEKTO` on (`const.py`: the release of the
  oldest API the pinned pylekto speaks, `pylekto.APIS`;
  `.knowledge/decisions/2026-12-03-client-compatibility.md`). A repair comes only for an older
  Lekto; a newer one runs on with a line in the log. Texts name Lekto versions, never the
  version of the API, which stays in the diagnostics. A request the connected Lekto does not take
  yet (`LektoUnsupportedError`) fails as `lekto_too_old`. The documentation names the minimum as
  "Lekto X or newer"; a test keeps it equal to `MINIMUM_LEKTO`.
- Home Assistant comes with `pytest-homeassistant`, one package per Home Assistant release, which
  pins `homeassistant` exactly. The dev group pins `pytest-homeassistant` exactly too, and a test
  holds the tag of the image of hassfest equal to `homeassistant` in `uv.lock`, so the upkeep of
  the lock cannot raise Home Assistant alone; Renovate raises pin, lock and image together, to
  the newest release without the days it waits for other updates.
- The minimum Home Assistant is raised by hand only; `hacs.json` is its one source. A test ties
  the README, the pages of `docs/`, `.github/release-drafter.yml`, `CLAUDE.md` and this file to
  it and keeps the pin in `pyproject.toml` from falling below it. CI tests twice: against
  `uv.lock` (the newest release) and, in `tests-minimum`, against the minimum of `hacs.json`.
- The integration aims at the highest tier of Home Assistant's quality scale (Platinum);
  `quality_scale.yaml` holds the state of every rule. Nobody else checks the tier: a rule is
  `done` only with the code, the tests and the documentation it asks for. mypy runs with what
  Home Assistant adds to strict for its own integrations (`pyproject.toml`), but for its two
  plugins: the integration builds no pydantic models, and `enum_identity_compare` only the
  repository of the core has.
- The config entry is `LektoConfigEntry` everywhere; only `coordinator.py` names Home Assistant's
  `ConfigEntry`. A new entry is titled by the host of its address; the device is always "Lekto",
  so entity ids do not depend on the title.
- The document event follows the event stream, not the numbers: unavailable from a loss until
  pylekto's `on_connected` (the stream's first line), which also logs the return; an event taken
  before a loss still shows first. The wait before the next try starts short again only after a
  stream that flowed for more than five seconds, and ends when the numbers come back after a
  failure meanwhile (`LektoStream.wake`, which skips the fetch before that try), unless Lekto
  asked for it; Lekto's `Retry-After` counts for a day at most (`RETRY_AFTER_MAX`), for
  connecting, the stream and the numbers alike. The documented triggers skip changes from
  `unavailable` alone: Home Assistant restores no time of the last event from an entity that was
  unavailable, so the next event comes from `unknown`. Entities of the numbers build on
  `LektoCoordinatorEntity`; what `system:read` opens is read through `LektoData.system`.
- What stands in two places is held equal by a test: `services.yaml` and the selectors' texts
  with the schemas and constants of `services.py`, `ENTITY_KEYS` with the sensors.
- Ruff (`select = ["ALL"]`) and mypy (`strict`) report nothing on new or changed code. The scripts
  of the workflows follow Ruff's rules too, for the Python 3.12 of the runners
  (`.github/scripts/ruff.toml`).
- No suppressions (`# noqa`, `# type: ignore` and the like): fix the cause. Only `# noqa: F401` on
  a re-export in an `__init__.py` is allowed without asking.
- Dependencies in `pyproject.toml` state lower bounds only, except pylekto (pinned as in
  `manifest.json`) and `pytest-homeassistant` (pinned exactly); `uv.lock` pins the development
  environment.
- No `from __future__ import annotations`, as in Home Assistant's core.
- Keep try clauses minimal: wrap only the statement that can raise, catch only the expected
  exceptions. An `@asynccontextmanager` always uses `try`/`finally`.
- Docstrings and comments say briefly what the code does and may point to a note of the vault
  (`.knowledge/<folder>/<name>.md`); why, who and when stand there. A comment is one short line
  or none, in code a full sentence ending with a period (a label after a rule code in a
  configuration file may stay short); no section or divider comments. Docstrings: a one-line
  summary, Google-style `Args:` where it helps; private `_` symbols one or two lines. No
  `Example::` blocks.
- `tests/test_one_home.py` fails on who and when in the repository: they stand in the vault.

## Releases

The repository carries the version `0.0.0`; the labels of the pull requests decide the next one
(`breaking-change` or `major`: major; `new-feature` or `minor`: minor; else patch). Publishing a
release on GitHub runs `.github/workflows/release.yml`: it sets the version from the tag in
`manifest.json`, packs `custom_components/lekto` as `lekto.zip` and attaches it to the release,
which the Marketplace downloads (`hacs.json`: `zip_release`).

The integration is not in the Marketplace's catalog (`hacs/default`), and CI runs no
`hacs/action` (`.knowledge/decisions/2026-11-19-homeassistant-repo.md`, 4 and 12); users add the
repository themselves.

Every action in a workflow is pinned to its commit with the version in a comment
(`uses: actions/checkout@<sha> # v7.0.1`, which Renovate updates); a test in `.github/scripts`
fails on a tag.
