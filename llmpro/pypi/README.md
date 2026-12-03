# llmpro

llmpro keeps what your AI assistants know in one place, and keeps secrets out of it.

Claude Code, Codex, Copilot, Copilot CLI and opencode each keep their own chats, memories, instruction files and skills. llmpro collects them into one plain-text git repo, the store (default `~/.agents`). Every assistant can read it. Secrets are redacted on the way in and checked before every commit and push.

llmpro ships in the [gitpro](https://pypi.org/project/gitpro/) package and has its version. This package installs gitpro at the same version, with its `llmpro`, `gitpro` and `releasepro` commands:

    pipx install llmpro        # or: pipx install gitpro
    llmpro setup -n

The MCP server runs without installing: `uvx llmpro mcp`.

Documentation: https://github.com/sandeepshelke/gitpro/blob/main/llmpro/README.md

<!-- mcp-name: io.github.sandeepshelke/llmpro -->
