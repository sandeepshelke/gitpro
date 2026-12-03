# 00 — releasepro: one gated release run for any repo

Written 2026-10-21. Status: 0.1.0 built; 0.2.0 specified, not built (section 10 and
[spec 01](01-local-and-azure.md)). Source: the release pipeline of
[sandeepshelke/gitpro](https://github.com/sandeepshelke/gitpro) at main 24cf9f9 (release 0.4.3),
described in its `docs/spec/20-release.md`. Facts about other services were checked on
2026-10-21 and carry their source. Anything not checked says **unverified**.

## 1. What it is

releasepro takes a repo from "the version file says X.Y.Z" to "every channel lists X.Y.Z",
in one GitHub Actions run:
- a person approves each channel at its gate;
- no token is stored anywhere;
- the announcement goes last;
- the release notes and a draft announcement are written from the repo's changelog, and
  are ready when the version is.

A repo can use it in two ways:
- **refer**: call releasepro's workflows by path at a pinned commit or tag;
- **copy**: write the workflows into the repo, which owns them from then on.

Coding agents can set it up and run it from the repo's own instructions, and stop where a
person must decide.

The promise: **a version is announced only once it can be installed from every channel,
and nothing is published without a person's yes.**

From 0.2.0 there is a second way to run it, **local mode** (`[release] mode = "local"`),
for a repo that cannot have GitHub environments or has no version file. releasepro then
runs check, build, deploy and verify itself on the person's machine, the person's yes at
the terminal is the gate, and a release is named by its commit. Its first channel is Azure
Static Web Apps. [Spec 01](01-local-and-azure.md) defines it. Everything else in this
file describes the default, `mode = "github"`.

## 2. Where it comes from

gitpro releases to six places from one run. Run 24cf9f9, 2026-10-21, all times UTC:

| Job | Gate (environment) | Signs in with | Finished |
|---|---|---|---|
| github: tag and GitHub release | `release` | the job's token | 00:12:55 |
| pypi | `pypi` | PyPI trusted publishing | 00:13:32 |
| marketplace | `marketplace` | Microsoft Entra managed identity, GitHub OIDC | 00:13:21 |
| openvsx | `openvsx` | Open VSX trusted publishing | 00:13:25 |
| mcp-registry (needs pypi) | `mcp-registry` | registry GitHub OIDC login | 00:13:50 |
| site, last | `github-pages` | Pages OIDC | 00:14:08 |

`scripts/release.py` (583 lines) runs a release:
- it starts the run, or picks up the run on the same commit;
- it approves each gate as it appears, under one named account, without switching the
  global gh account;
- it re-runs failed jobs;
- it then checks every channel lists the version. It polls the Marketplace, Open VSX and
  the site, which show a version minutes late, for up to 20 minutes.

## 3. Rules

These are carried over from gitpro spec 20, where they held for releases 0.4.1 to 0.4.3.

1. **A gate per channel.** Each publishing job runs in a GitHub environment with a
   required reviewer. The CLI approves only through the same API as the "Review
   deployments" button, never after a failed job, and only when the person said yes or
   passed `--yes` themselves.
2. **No stored secret.** Every channel signs in with OIDC. No secret, token or key is
   read, printed or logged by the CLI. Output is passed through a masker before printing.
3. **Announce last.** The announcement job needs every channel job. It runs only if none
   failed, was rejected or was cancelled. A channel that is off is skipped and doesn't
   block it.
4. **Every job is safe to run again.** It keeps a tag and release already at this commit,
   skips a file or version the channel already has, and fails on anything else.
5. **The version is written in one place**, a file the repo names. Files that need it
   inside them are stamped at build time and never committed.
6. **Checked, not assumed.** The run is done when each channel answers that it lists the
   version, not when the jobs end.

In local mode the rules hold as spec 01, section 3 says. Rule 2 needs no exception there:
the SWA CLI fetches the deployment token itself, and releasepro never reads it (spec 01,
section 5.2).

## 4. What can be shared across repos (checked 2026-10-21)

A workflow in releasepro, called from another repo with `uses:`, runs with the caller's
`github` context. Whether each channel accepts its token:

| Channel | Shared workflow works? | Why | Source |
|---|---|---|---|
| PyPI | **No.** The job stays in the caller's own file. | Warehouse matches `job_workflow_ref`, the file that runs the job, under the caller's repository. | pypi/warehouse `warehouse/oidc/models/github.py` (main @7be988e); docs.pypi.org/trusted-publishers/troubleshooting/ ("cannot currently be used"); pypi/warehouse#11096 open; pypa/gh-action-pypi-publish README |
| Open VSX | Yes | It matches repository_id, repository_owner_id, `workflow_ref` (the caller's top-level file) and the environment. Owner and repo must be typed in GitHub's case. | eclipse-openvsx/openvsx `GitHubTrustedPublishingProviderSupport.java` (main @15d4d82); gitpro spec 20 section 13 |
| VS Code Marketplace | Yes, with one Entra federated credential per caller repo | `sub` is `repo:<caller>:environment:<name>`. Entra has no wildcards and allows 20 credentials per app. | docs.github.com, "OIDC with reusable workflows"; learn.microsoft.com, workload-identity-federation-create-trust |
| MCP Registry | Yes | It checks issuer, audience and `repository_owner`, and grants `io.github.<owner>/*`. | modelcontextprotocol/registry `internal/api/handlers/v0/auth/github_oidc.go` (main @11b7b0e) |
| GitHub Pages | Probably | actions/deploy-pages targets `GITHUB_REPOSITORY`, the caller. | actions/deploy-pages `src/internal/context.js`; **unverified by a run** |
| GitHub release | Yes | It uses the caller's `github.token` with `contents: write` granted by the caller. | docs.github.com, "Reuse workflows" |

Limits that shape the design:
- the calling job can't set `environment:`; the job inside the called workflow does;
- permissions can only shrink down the chain;
- `secrets: inherit` works only within one org or enterprise;
- 10 levels of nesting at most;
- workflow-level `env` isn't passed.

Source: docs.github.com, "Reuse workflows" and "Reusing workflow configurations".

**Unverified, and to be tested before release 1:** whether the caller repo's required
reviewers gate a job inside a workflow from another repo. Test it with a throwaway caller
repo (section 9).

## 5. Pieces

### 5.1 Channel workflows (`.github/workflows/`, `on: workflow_call`)

Workflows: `github-release.yml`, `vscode-marketplace.yml`, `openvsx.yml`,
`mcp-registry.yml`, `pages.yml`.

- Each takes the tag and its channel's settings as inputs.
- Each runs one job in the channel's environment.
- Each reads the `dist` artifact or the release assets.
- Each follows rule 4.

There is no `pypi.yml` to call, because of section 4. The PyPI job is a block in the
template that every repo carries in its own file.

### 5.2 The template `release.yml`

`releasepro init` writes it into the repo. Its jobs:
1. `check`: on main; the version is X.Y.Z; the tag is new.
2. `ci`: the repo's own CI, called.
3. `build`: the repo's build command, then SHA256SUMS. It uploads the `dist` artifact.
4. `github`: calls `github-release.yml`.
5. `pypi`: in this file.
6. `marketplace` and `openvsx`: called, each on only when its repository variable says so.
7. `mcp-registry`: needs `pypi` when the server is a PyPI package.
8. `site`: needs every channel job, with
   `if: ${{ !cancelled() && !failure() && <required channels> == 'success' }}`.

In refer mode the called workflows are `sandeepshelke/releasepro/.github/workflows/<x>.yml@<sha>`.
In copy mode they are `./.github/workflows/<x>.yml`.

### 5.3 `releasepro.toml`

It replaces what is hard-coded in gitpro's `release.py`:
- `REPO`, `WORKFLOW`, `EXTENSION`, `MCP_NAME`, `PUBLISHER_URL`, `SITE_URL`, `OPENVSX_API`;
- the gate texts;
- the asset names;
- the PyPI project;
- the `gitpro why` preflight.

Draft:

```toml
[release]
repo = "Owner/name"
version_file = "src/pkg/VERSION"   # first word of line 1 is X.Y.Z
branch = "main"
workflow = "release.yml"
preflight = ["gitpro why"]         # extra commands that must exit 0; optional

[channel.pypi]
project = "name"
also = ["name-cli"]                # optional: more projects the same run uploads
[channel.vscode-marketplace]
extension = "publisher.name"
also = ["publisher.name-cli"]      # optional: more extensions the same run publishes
vsix = "{name}-{v}.vsix"           # optional: the VSIX to upload by hand when the job is skipped
[channel.openvsx]
extension = "namespace/name"
also = ["namespace/name-cli"]      # optional
[channel.mcp-registry]
name = "io.github.Owner/name"
also = ["io.github.Owner/name-cli"]   # optional: more servers the same run publishes
[channel.site]
url = "https://example.dev/"
names_version = '"softwareVersion": "{v}"'   # what the page must contain
```

From 0.2.0, `[release] mode` (`"github"` by default) and `[release] version` (`"file"` by
default) choose how a repo is released.

`also`: the extra names one run publishes to the same channel. Each gets its own check
in `verify` and its own line in the release notes, and the gate text names all of them. In `vsix`,
`{name}` is the extension's name after the publisher; when the Marketplace job didn't publish, `run`
offers each extension the Marketplace doesn't list yet for upload by hand, one after the other. Local mode's keys and the
`[channel.azure-static-web-apps]` table are in spec 01, section 2.

### 5.4 The CLI `releasepro`

| Command | Does | Changes anything? |
|---|---|---|
| `init [--copy\|--refer]` | writes `releasepro.toml` and the workflows; prints the setup each channel still needs (environments, reviewers, trusted publishers, Entra credential) | writes files in the repo only |
| `doctor` | checks the setup it can read: environments exist with a reviewer, variables are set, the workflow file is the one registered | no |
| `run [--yes] [--run ID]` | gitpro's `release.py` steps 1 to 5 | starts the run and approves gates |
| `verify X.Y.Z` | step 5 alone: which channels list the version | no |
| `version` | prints X.Y.Z from the version file, for a workflow's `check` job | no |
| `notes X.Y.Z [--check] [--write DIR]` | the release notes and the announcement draft (section 5.7) | `--write` writes two files in DIR |

- Every command has `--json`.
- Exit codes: 0 done, 1 a check failed or a job failed, 2 usage or setup error, 130
  stopped.
- In local mode (0.2.0), `run [--yes] [--dry-run]` and `verify [COMMIT]` work on a
  commit, and `version` and `notes` are setup errors (spec 01, sections 3, 6 and 7). The
  exit codes stay.
- The gh account: `--as LOGIN`, without switching the global gh account, through gitpro's
  `forge` (decision 3). Every gh call goes through `forge.run(Account("github.com", "gh",
  LOGIN), …)`, as in gitpro's `release.py`:
  - `forge.gh_env` runs `gh auth token -u LOGIN -h HOST` (gh 2.40 or newer);
  - the token goes only into the child process's environment;
  - every printed line passes through `forge.redact` and `forge.safe`.
  The default preflight is `gitpro why`, so a release commit has the expected identity.

### 5.5 A listed action (`action.yml` at the root)

The GitHub Marketplace lists one root `action.yml` per repo and no reusable workflows
(docs.github.com, "Publishing actions in GitHub Marketplace" and "Reusing workflow
configurations"). The listed action is `verify`:
- it takes a version and the channels;
- it passes once each channel lists the version, and fails if one does not when a time limit passes.

None of the release tools surveyed on 2026-10-21 documents this check (section 7).

### 5.6 For coding agents

The setup follows agents.md and agentskills.io:
- `AGENTS.md`: what releasepro is, how to set it up, the rules in section 3, and what an
  agent must leave to a person (approving a gate, creating a trusted publisher, an Entra
  credential or an environment);
- `CLAUDE.md` containing `@AGENTS.md`;
- `.agents/skills/releasepro/SKILL.md` (name equals the folder, description of 1024
  characters or fewer, body under 500 lines), with `.claude/skills` pointing to it.

Codex reads `.agents/skills`. Copilot reads `.github/skills`, `.claude/skills` or
`.agents/skills`. Claude Code reads `.claude/skills`. Sources: agentskills.io/specification
and each tool's docs, checked 2026-10-21.

`init` offers to add a short section to the using repo's own `AGENTS.md`, so its agents
know a release goes through `releasepro run`.

### 5.7 Release notes and marketing notes

Both are made from the repo's changelog, which the owner writes. releasepro adds no
claim of its own: every sentence is the owner's, copied from the changelog or from
`releasepro.toml`. What releasepro adds is fixed text with no claim in it: the name and
the version, the headings ("Get it", the changelog's `###` headings), one install line
per channel, and the links.

The changelog section for X.Y.Z:
- the file is `[notes] changelog`, `CHANGELOG.md` by default;
- the section starts at a level-2 heading whose first word is `X.Y.Z` or `[X.Y.Z]`, as
  Keep a Changelog writes it (`## 0.4.3 (2026-10-21)`, `## [1.0.0] - 2026-01-02`);
- it ends at the next level-2 heading;
- a missing or empty section stops the release before anything is written:
  `notes --check` runs in the `check` job, and `run` checks it before it starts or
  follows a run (`--run ID` too), together with a `short_limit` too small for the name,
  the version and the link (exit 2).

The two files `notes --write DIR` writes:

| File | Content | Where it goes |
|---|---|---|
| `RELEASE_NOTES.md` | the changelog section as written, then a "Get it" list with one line per channel that is on | the body of the GitHub release (`gh release create --notes-file`) |
| `ANNOUNCEMENT.md` | a draft post: a short text of at most `[notes] short_limit` characters (280 by default, every character counted, links in full) and a long text | a release asset |

The short text is plain text for a post: a Markdown link or image in a changelog sentence keeps its text and drops its URL (`[name](url)` becomes `name`). The long text keeps the sentence as written.

The announcement is built from:
- `[notes] summary`, one line the owner writes about the project;
- the first sentence of each top-level bullet in the changelog section, in order, under
  its `###` heading in the long text; the short text takes as many whole sentences as fit;
- the install lines and the links (the GitHub release, `[channel.site] url`).

Releasing the version doesn't post it anywhere. `run` prints the short text once every
channel lists the version, and says it is ready to post; it names `ANNOUNCEMENT.md` as
being on the release only when `[channel.github] assets` lists it. When a channel does
not list the version, nothing is offered for posting. Posting is the person's. An agent
may reword the draft, using only what the changelog says (section 5.6).

## 6. Out of scope for release 1

- choosing the next version or writing the changelog; the notes are made from it
  (section 5.7);
- posting the announcement anywhere;
- channels other than the six in section 2 (npm, crates.io, container registries,
  Homebrew), except Azure Static Web Apps in local mode (spec 01);
- creating anything in Azure (an account, a resource group, a Static Web App) or in
  GitHub (an environment, its reviewers); a person does that (spec 01, section 9);
- other CI systems than GitHub Actions. Local mode runs on the person's machine, not in
  CI.

## 7. Prior art (each tool's docs, 2026-10-21)

| Tool | Announces last | VS Code / Open VSX / MCP Registry | Checks listings after publishing |
|---|---|---|---|
| GoReleaser | yes, `announce` ends the pipeline | MCP Registry, experimental since v2.13 | not documented |
| JReleaser | yes, step 11 of 11 | no | not documented |
| semantic-release + semantic-release-vsce | no | Marketplace and Open VSX | no, `verify` runs before publishing |
| release-please | no | no; no package publishing | no |
| dist (cargo-dist) | yes, un-drafts the release last | no | no |
| changesets | no | no | checks npm before publishing only |
| python-semantic-release | no | no; PyPI is left to pypa's action | no |

"Not documented" means not found, which doesn't prove a tool lacks it.

## 8. Decisions for the owner, one at a time

1. Name: **releasepro**, chosen 2026-10-21. On 2026-10-21 it was free on PyPI, npm and
   github.com/Yantrakar. USPTO serial 78027782, RELEASEPRO for release-automation
   software, is Dead, Cancelled. Serial 50160335, RELEASEPRO for massage apparatus
   (class 10), is live and pending.
2. License: **MIT**, chosen 2026-10-21, as gitpro.
3. The gh account: **depend on gitpro**, chosen 2026-10-21 ("add gitpro as dependency.
   that is better for our product"). So:
   - gitpro must treat what releasepro imports as a public API, with a test in gitpro that
     fails when it changes: `forge.Account`, `forge.GITHUB`, `forge.run`, `forge.redact`,
     `forge.safe` and `config.ConfigError`;
   - releasepro declares a gitpro version range. Its lower bound is the first release
     whose `forge.run` takes `stdin` as `release.py` uses it (to check);
   - gitpro's own dependencies come along: `rich>=13`, and `tomli>=1.1` on Python older
     than 3.11.
4. The CLI's language and floor: Python, because it imports gitpro. The floor is at
   least gitpro's `requires-python = ">=3.9"`.
5. Publish the CLI on PyPI and the `verify` action on the GitHub Marketplace: **both**,
   chosen 2026-10-21 ("yes release and claim"). PyPI holds a name only from its first
   upload; a pending trusted publisher "does not create a project or reserve a project's
   name until it is actually used to publish" (docs.pypi.org, "Creating a PyPI project with
   a Trusted Publisher", checked 2026-10-21).
6. The GitHub repo: created public on 2026-10-21 as github.com/sandeepshelke/releasepro, moved to
   github.com/sandeepshelke/releasepro on 2026-11-26.
7. Release notes and marketing notes: **releasepro makes both**, asked for on 2026-10-21
   ("releasepro should create rlease notes, marketing notes available"). Made from the
   changelog, published with the release, posted by a person (section 5.7).
8. Local mode and Azure Static Web Apps: **in 0.2.0**, the user, 2026-10-21. Why: a
   private repo on GitHub Free can have no environment and no required reviewer
   (docs.github.com), and a static website has no version file. So:
   - `[release] mode = "local"` and `version = "commit"`; the defaults keep 0.1.0's
     behaviour;
   - the gate is the person's yes at the terminal, or their `--yes`. It has no second
     person and no audit trail on GitHub;
   - the channel deploys with the SWA CLI pinned at 2.0.10, signed in through the
     person's `az login` session. The SWA CLI fetches the deployment token itself, so
     rule 2 holds with no exception. Confirmed from the SWA CLI source at tag `v2.0.10`,
     not yet by a run;
   - the shared workflows, the template, `init`, `doctor` and gitpro switching move to a
     later release.

   Spec 01 has the details and the sources.

## 9. Steps

1. Test what section 4 left unverified, with a throwaway caller repo and environment:
   cross-repo reviewers and Pages. It needs the owner to create the repo.
2. Generalize `release.py` and its 61 tests into the CLI, driven by `releasepro.toml`.
   gitpro's test cases are the acceptance tests.
3. Write the channel workflows and the template. Their tests parse the YAML the way
   gitpro's `test_the_site_goes_last_and_mcp_registry_needs_only_pypi` does.
4. Write AGENTS.md, the skill and `doctor`.
5. Switch gitpro to releasepro on a branch. The next gitpro release through it must
   publish the same files to the same six channels, in the same order.
6. Publish releasepro (decision 5).

## 10. Releases

### 0.1.0

0.1.0 is gitpro's release tool as it was at 0.4.3, made generic, and it releases
releasepro itself. The owner asked for "a functional version as it is today"
(2026-10-21). It contains:
- `releasepro run`, `verify` and `notes`, driven by `releasepro.toml`;
- releasepro's own `release.yml`: check, ci, build, github (gate `release`), pypi
  (gate `pypi`), with no other channel;
- the `verify` action, `action.yml` at the root;
- `AGENTS.md`, `CLAUDE.md` and the skill.

### 0.2.0

0.2.0 holds local mode and the Azure Static Web Apps channel (decision 8,
[spec 01](01-local-and-azure.md)):
- `[release] mode = "local"` and `version = "commit"`, with github mode unchanged;
- `releasepro run` in local mode: check, build in a detached worktree of HEAD, the
  person's yes, deploy, verify; `--dry-run`;
- `releasepro verify [COMMIT]` in local mode;
- the `azure-static-web-apps` channel.

Left for a later release: `init`, `doctor`, the shared channel workflows (section 5.1),
the template (section 5.2), and gitpro switching to releasepro (section 9, step 5).

### 0.2.2

0.2.2 fixes what the first gitpro release through releasepro (0.4.4, 2026-10-22) and
`verify 0.4.3` ran into:
- `verify` looks at the MCP Registry the way it looks at the late channels: every 30 s
  for up to 20 minutes. Once, it did not find a version it found on the next run, and
  `verify 0.4.3` failed (2026-10-22).
- A gate answered on the run's page while `run` asks about it: GitHub refuses the
  approval with "No pending deployment requests", and `run` stopped (2026-10-22). Now,
  when an approval fails, `run` reads the pending gates again. If the gate is no longer
  pending, it says the gate was answered elsewhere and goes on following the run, which
  reports that job's result like any other. Otherwise it stops with the error, as
  before. It never sends a second approval for that gate.
- A failed job names its own log. `gh run view RUN --log-failed` answers only once the
  whole run is complete, and a run that waits at another gate is not complete. The
  message gives the job's page and `gh api repos/OWNER/REPO/actions/jobs/ID/logs`, which
  works while the run waits, then `gh run view RUN --log-failed` for after the run.
- When the Open VSX job fails, the message adds that Open VSX matches a trusted
  publisher by the repository's id and its owner's id (section 4), so a repository
  deleted and created again needs its trusted publisher registered again. gitpro's
  recreated repository hit this on 2026-10-22: "No trusted publisher matches the
  presented token".

### Unreleased (in gitpro, after 0.5.0)

releasepro now ships inside the gitpro package; this folder is `releasepro/` of the gitpro
repo, and gitpro's root `releasepro.toml` and `.github/workflows/release.yml` are the
working example. What gitpro 0.5.0's release (2026-12-02) ran into:
- Run again while a run that has a failed job still goes on, `run` followed it and stopped
  at the same failure: GitHub re-runs jobs only once the run has ended. Now `run`, picking
  up such a run, waits for it to end and approves nothing. A run held at a gate never
  ends by itself, so `run` asks to cancel it (`gh run cancel`), then offers the re-run as
  for any ended run. A failure met while following a run still stops at once, with the
  job's log.
- A re-run uses the same commit, so it helps only when the cause is outside the code (a
  runner, the network, a flaky test). The message after a failed job says so, and that a
  fix in the code is a new commit to merge, which `run` then starts a new run on; once the
  tag exists, that needs a new version.
- The `verify` action (section 5.5) is no longer at a repo root, so the Marketplace cannot
  list it; it is used as `sandeepshelke/gitpro/releasepro@SHA`. It installed
  `$ACTION_PATH`, which has no `pyproject.toml` since the move, and failed; it installs
  the repo root now.
