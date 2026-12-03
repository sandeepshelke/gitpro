# AGENTS.md

releasepro runs a repo's release in one GitHub Actions run: a person says yes at
each channel's gate, no token is stored, every channel is checked until it lists the
version, and the release notes and an announcement draft come from the changelog.
In local mode it runs every step on the person's machine instead, with their yes at
the terminal as the gate, and deploys a commit to Azure Static Web Apps.
The specs are docs/spec/00-product.md and docs/spec/01-local-and-azure.md; read them
before changing behaviour.

## Working in this repo

- This folder is part of the gitpro repo; the gitpro package (pyproject.toml one
  level up) ships releasepro and llmpro with it. Python 3.11 or newer, src layout,
  no runtime dependency beyond gitpro.
- Set up, from the repo root: `python3 -m venv .venv && .venv/bin/pip install -e . pytest`.
- Test: `.venv/bin/pytest -q releasepro/tests`. No test touches the network: gh, git,
  HTTP, the browser, the clock and questions are replaced in tests/test_run.py.
- releasepro's version is written only in src/releasepro/VERSION, and moves apart
  from gitpro's (src/gitpro/VERSION at the root), which names the package. Do not
  write either anywhere else (docs, README, notes).
- Every user-visible change gets a line in CHANGELOG.md under the next version's
  section; the release notes and the announcement are made from it.
- Update the spec before the code when behaviour changes.
- Conventional Commits, header of 50 characters or fewer.

## Rules that must hold (spec section 3)

1. A gate per channel; releasepro approves only after the person's yes or their
   `--yes`, never after a failed job, and never a gate it does not know.
2. No secret is read, printed or logged. Every gh call goes through gitpro's
   `forge.run` as the named account; every printed line passes through
   `forge.redact` and `forge.safe`.
3. The announcement goes last.
4. Every job is safe to run again.
5. The version is in one file.
6. A release is done when each channel answers that it lists the version.

## Leave to a person

- approving a gate, or passing `--yes` for them;
- starting a release run, merging a release PR;
- creating a GitHub environment or its reviewers, a PyPI or Open VSX trusted
  publisher, or a Microsoft Entra credential;
- posting the announcement.

## Using releasepro in another repo

See the skill in .agents/skills/releasepro/SKILL.md.
