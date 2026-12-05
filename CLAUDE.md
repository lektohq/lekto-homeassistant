# CLAUDE.md

lekto-homeassistant is the Home Assistant integration (domain `lekto`) of Lekto DMS
(`lektohq/lekto`), installed through Home Assistant's Marketplace; it talks to Lekto only through
pylekto (`lektohq/pylekto`). Python 3.14 only, Home Assistant 2026.11 or newer.

## Knowledge

The knowledge lives in the private vault `lektohq/lekto-knowledge`, checked out beside this
repository at `../lekto-knowledge` and linked as `.knowledge/` (lekto's
`.devcontainer/siblings.sh` clones and links it; by hand: clone it there and
`ln -s ../lekto-knowledge .knowledge`). Read `.knowledge/INDEX.md` first (area `homeassistant`),
then the notes the task needs and the `process/` notes it touches; `.knowledge/decisions/` is
binding, the architecture is `.knowledge/architecture/homeassistant.md`. Commit and push every
change to the vault straight to its `main`.

Each piece of knowledge has one home (`.knowledge/process/one-home-per-knowledge.md`):

| Where | For | Content |
| --- | --- | --- |
| `README.md`, `docs/` | users (GitHub, the Marketplace) | what the integration does; how to install, set up and use it |
| `DEVELOPMENT.md` | developers | how the code is built, tested and released; its rules |
| docstrings, comments | developers | what the code does, briefly; `.knowledge/<folder>/<name>.md` |
| `.knowledge/` | the maintainer and Claude | why, who and when: decisions, plans, open points, process, history |

Why, who and when stand in the vault only, nowhere in this repository; `tests/test_one_home.py`
holds it.

## Rules

- Plan first and wait for approval, then build in the chat; ask when a decision is missing
  (`.knowledge/process/plan-first.md`, `.knowledge/process/build-in-chat.md`).
- Push, open a pull request or merge only when asked; merge as a squash with green CI
  (`.knowledge/process/push-and-merge.md`). A pull request carries one label and fills
  `## Release notes` when a user notices it (`.knowledge/process/labels.md`,
  `.knowledge/process/release-notes.md`).
- A change a user notices changes its page in `docs/` in the same pull request.
- This repository is public: no real data, only made-up values
  (`.knowledge/process/public-repo-hygiene.md`).
- New dependencies need agreement (`.knowledge/process/dependencies.md`).
- Chat in German; code, commits, pull requests and documentation in English
  (`.knowledge/process/language.md`).
- Small, separate commits. Keep answers short.

## Checks

Before every commit (`script/setup` installs them as a Git hook):

```sh
uv run prek run --all-files                       # Ruff, mypy, pytest (coverage ≥ 95 %), typos, yamllint
python3 -m unittest discover -s .github/scripts   # every action is pinned to a commit
```

## Layout

| Path | Content |
| --- | --- |
| `custom_components/lekto/` | the integration ([DEVELOPMENT.md](DEVELOPMENT.md)) |
| `docs/` | the user documentation |
| `tests/` | pytest with the fixtures of `pytest-homeassistant` |
| `config/`, `script/` | the Home Assistant of `script/develop`; setup |
| `.github/` | workflows, labels, templates, `scripts/` |
| `.devcontainer/`, `Dockerfile.dev` | the devcontainer |
