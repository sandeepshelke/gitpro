# Releasing

llmpro ships in the gitpro package and has its version (from 0.5.1): `llmpro --version` and the MCP
server print gitpro's. A gitpro release publishes llmpro. Its Release workflow at the repo root
(`.github/workflows/release.yml`), started with `releasepro run --as LOGIN`, builds the gitpro package and
the `llmpro` package in `pypi/`, and publishes both to PyPI and both server.json files to the MCP
Registry.

The `llmpro` package on PyPI holds no code: it installs gitpro at the same version and gives the same
commands, so `pipx install llmpro` and `uvx llmpro mcp` work. Its pyproject and server.json hold no
version in git; the release writes it (`scripts/versions.py --stamp`).

When a change to llmpro goes into a release, say what changed for users in gitpro's `CHANGELOG.md`, then
release gitpro (its `src/gitpro/VERSION` and `CHANGELOG.md`, then `releasepro run --as LOGIN` at the repo
root). llmpro's own `CHANGELOG.md` stops at 0.1.4.

PyPI takes the `llmpro` upload only from a trusted publisher set up on the llmpro project for this repo:
owner `sandeepshelke`, repository `gitpro`, workflow `release.yml`, environment `pypi`.

To install a release on a machine: `pipx install gitpro` (or `pipx install llmpro`), and `pipx upgrade`.

The VS Code extension `yantrakar.llmpro` is a placeholder from `names/vscode`; there is no extension
build yet.
