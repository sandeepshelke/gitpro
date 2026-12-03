# Releasing

llmpro ships inside the gitpro package, so a gitpro release publishes it: the Release workflow at the
repo root (`.github/workflows/release.yml`), started with `releasepro run`, as gitpro's own release
notes say. llmpro has no workflow, PyPI project or tag of its own any more; the `llmpro` package on PyPI
stopped at 0.1.4.

llmpro keeps its own version, which `llmpro --version` and the MCP server print. When a change to llmpro
goes into a gitpro release:

1. Write the new version as the first line of `src/llmpro/VERSION`:
   `X.Y.Z  YYYY-MM-DD  <one line on what changed>`, above the older lines. The version is written
   nowhere else; the Claude Code plugin has no version (Claude Code sees an update from the commit).
2. In `CHANGELOG.md` here, give that version a section `## X.Y.Z (YYYY-MM-DD)`, and check it in this
   folder with `releasepro notes --check`. Say what changed for users in gitpro's `CHANGELOG.md` too:
   gitpro's release notes are made from that one.
3. Release gitpro (its `src/gitpro/VERSION` and `CHANGELOG.md`, then `releasepro run --as LOGIN` at the
   repo root).

To install a release on a machine: `pipx install gitpro`, or `pipx upgrade gitpro`.

The VS Code extension `yantrakar.llmpro` is a placeholder from `names/vscode`; there is no extension
build yet.
