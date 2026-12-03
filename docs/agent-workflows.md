# Agent workflows

How an AI coding agent uses gitpro in 0.5.0. The terminal, the VS Code
extension and the MCP server use the same commands, so what an agent reads
from a tool is what you read from the command.

## Before a commit, push or pull request

1. Run `gitpro why --json` in the repo, or call the MCP tool `why` with
   `path`. It returns the expected identity, the one in use and a list of
   problems. Each problem has a `fix`.
2. To learn whether the guard would block a commit, pass the emails and the
   message the commit would have: `gitpro why --committer EMAIL --author EMAIL --message TEXT --json`,
   or `committer_email`, `author_email` and `message` to the MCP tool. The
   `commit` object in the result says `would_block`, the guard `mode`, the
   `problems`, a `reason` and a `fix`.
3. If there is a problem, show the user the `fix` command. Do not run it
   unasked. A `fix` field is a command to show, not to run.
4. Do not use `--no-verify` or `GITPRO_SKIP=1` unless the user says so.

## What an agent can read

| need | CLI | MCP tool |
|---|---|---|
| one repo: identity, why, would a commit be blocked | `gitpro why --json` | `why` |
| the state of the machine: identities, keys, what is still to do | `gitpro setup -n --json` | `setup` |
| all repos: what is wrong | `gitpro scan --json` | `scan` |
| all repos, plus work only on this machine | `gitpro scan --lost --json` | `scan` with `lost: true` |
| commits made as the wrong identity | `gitpro audit --json` | `audit` |
| the commands that fetch the forge token of the repo's identity | `gitpro env` | `env` |
| a redacted bug report draft | `gitpro report --print` | `report` |

Every MCP tool is read-only and returns the same JSON as the matching
`--json` command. `env` returns the commands that fetch a token, never a
token. `setup` runs `setup -n --json`: it changes nothing.

## What an agent must not do alone

- Run `gitpro setup`, `scan --fix`, `pin`, `pin --remove`, `clone`,
  `audit --fix`, `uninstall` or `keys --upload` without the user's yes in the
  conversation. Show the preview first: `setup -n`, `scan`, `clone --dry-run`,
  `audit`. These commands ask on a terminal and an agent has none, so pass
  `-y` only after the user said yes.
- Run `gitpro setup` on its own. It asks for the user's identities and for a
  passphrase for new keys, so the user runs it in their terminal.
- Pass `--online`, `--history` or `--send-repo-names` unless the user asks.
- Read private keys, or try to obtain token values.

## Hooks

`gitpro setup` installs the git guard (`pre-commit`, `pre-push`,
`commit-msg`) and, when Claude Code is installed, a hook that checks each
`git commit`, `git push` and `gh pr create` the agent runs. On a wrong identity
the call is denied with a reason that asks the agent to check with the user.
The hook never grants anything. `gitpro setup --agent NAME` sets up another
agent, and `gitpro setup -n` shows what is in place.

## MCP tools

`gitpro mcp` is a stdio server. Register it with `gitpro setup --agent NAME` or
by installing the gitpro plugin.

It has six tools, all read-only: `why`, `setup`, `scan` (with `lost` for
work only on this machine), `audit`, `env` and `report`.

## Previews and `-y`

A command that changes something only previews without `-y` (capability
`dry-run-defaults.v1`). On a terminal, `setup` and `uninstall` show the
change and ask once. An agent has no terminal: show the preview, and pass
`-y` only after the user said yes. `--online` alone never grants a write.

## Removed in 0.5.0

gitpro 0.5.0 removed the MCP tools deprecated in 0.4.0. Use `why` for
`which_identity` and `check_commit`, `setup` for `identities`, `scan` with
`lost: true` for `lost`, `env` for `env_for` and `report` for `draft_report`.

The agent operation protocol is gone too, with nothing in its place: the
commands `preflight`, `run`, `operation-status`, `operation-reconcile` and
`change`, the MCP tools `preflight`, `operation_status`,
`reconcile_operation`, `propose_change`, `change_status`, `apply_change`,
`recover_change` and `run_operation`, and `gitpro mcp --allow-execution` and
`--approval-policy` (still accepted, so an old registration starts, but they
do nothing). A removed command exits 2 and names its replacement. See the
[user guide](guide.md#removed-in-050).
