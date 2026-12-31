# PA²S Command & Skill Reference

<!-- doc-scope:start -->
Scope: Complete user-facing reference of every PA²S command, skill, role, and opt-in workflow across supported coding clients.
<!-- doc-scope:end -->

Type `$pa2s-` in Codex or `/pa2s-` in Claude Code, OpenCode or
Antigravity CLI (`agy`). Start with **`$pa2s-help`** or **`/pa2s-help`** to
see what is installed for your client. Each action has its own entry.
The tables omit the client marker. In a terminal, use [`pa2s` with a space](#7-terminal-install--maintenance).

The full catalog has twelve main actions and two [developer tools](#6-developer-tools-and-settings).
An installation includes the actions supported by its selected features and
clients. The default features are `doc-harness` and `memory`. Muse Code can
read the Codex skills in `~/.agents/skills/` by name. PA²S has no Muse session
reader, and skill behavior there is unverified.

## 1. Session continuity & local recall

All three actions use the `memory` feature. They work on demand with automatic
session recording turned off.

| Action | Use it to |
|---|---|
| `pa2s-save` | Write a handoff for a fresh session with Goal, Constraints, Decided, Rejected, State, Next and Ask. |
| `pa2s-resume [ID or NAME]` | Continue from the latest valid handoff and closing exchange, or use available operator messages when no checkpoint is recorded. |
| `pa2s-recall` | Search local prompts, answers and decisions across supported clients. Transcripts stay out of Git. |

For example, enter `$pa2s-save` in Codex, open a fresh session with `/new`
and enter `$pa2s-resume`. You can also ask to save progress or name an earlier
task to resume. To find a specific task, the agent uses
`pa2s recall resume --candidates --json` to inspect candidates without adopting
a session. When several fit, choose one. Asking about a past decision alone
does not request a handoff.

Bare resume looks in the current project. Claude Code, Codex and `agy` can
exclude the caller's session. OpenCode lacks that identification. Claude Code
deprioritizes sessions still running and records adoption so the handoff can
return after compaction when the project's hook runs. Imports can be incomplete.
See [memory](memory.md#the-checkpoint) for the selection rules and measured limits.

A full session ID can select another recorded Git project on this machine.
Use `pa2s recall resume ID --json` to see the resolved `project_root`.
To limit lookup to a specific project, run `pa2s recall resume --project PATH ID`.
When clients share an ID there, add `--client CLIENT` using the indicated client.
A name, prefix, task description or bare resume stays local.
See [project selection](memory.md#cross-project-resume) for limits.

Enable automatic recording and restoration after compaction with
`pa2s recall on` for Claude Code, OpenCode and `agy`, or `pa2s recall on codex`
plus `/hooks` trust for Codex. Hooks initialize the store in repositories with
`docs/.doc-profile`. Elsewhere, initialize it with `pa2s recall import`,
`pa2s recall status` or `pa2s-resume`. Request a handoff explicitly before
switching sessions.

## 2. Interactive tutorial & discovery

| Action | What it does | Feature |
|---|---|---|
| `pa2s-help [all]` | Shows the actions installed for this client, or all clients with `all`. | Any |
| `pa2s-tutorial` | Guides you through one hands-on lesson at a time. Ask for printed notes on one capability or all topics for a quick reference. | `doc-harness` |
| `pa2s-status [--json]` | Inspects installation, project, memory and service health without imports, repairs or activation. | Any |
| `pa2s-settings` | Lists available controls. Specify a [control and arguments](#6-developer-tools-and-settings) to use it. | Any |

You can also say “I want to do a pa2s tutorial”. In a terminal,
`~/.config/pa2s/ai-help.sh [all]` lists installed commands, skills and agents.
Use `~/.config/pa2s/ai-help.sh --catalog [CLIENT]` for the public catalog
and `~/.config/pa2s/ai-tutorial.sh [CAPABILITY|all]` for printed notes.

## 3. Repository workflow (`doc-harness`)

Run **`pa2s-init`** to set up or migrate the project instructions and
documentation. Once the client loads the managed v9 block in the root
`AGENTS.md`, ask for the task itself.

```text
Add a command that exports the current project's report as JSON. Make sure it works and finish the work.
```

This example passed on Claude Code 2.1.357, Fable 5.2 medium, interactive auto
mode. See [measured request scopes](user-guide.md#verified-ordinary-request-scopes)
for Codex and Antigravity limits. Inspect setup with `pa2s status`. If
instruction loading is uncertain, invoke `doc-start` explicitly and confirm
startup before work.

These v9 protocol dependencies may also appear in client menus.

| Internal entry | Purpose |
|---|---|
| `doc-start` | Loads project documents, runs structural checks and surfaces open plans and available session requests. |
| `doc-end` | Reconciles documents, runs checks and reviews, records evidence and advances the baseline after approval. Settles messages when the store and session are available and writable. Cuts a release when configured and eligible. |
| `doc-critic` | Compares affected documents with the implementation and checks the shape of `docs/active-context.md`. |
| `kit-role-rules` | Supplies the shared role instructions. Installed for Claude Code and OpenCode. |

### Start in an empty directory

Run `pa2s-init` in your agent for the whole setup. To perform only the
Git step in your own terminal, run the following in the empty directory.

```sh
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/doc-migrate.py" init --repo "$PWD"
```

Accept the suggested directory name or enter another README title. Confirm
to create the first commit on `main`. Then run `pa2s-init` in your agent.
See [initialization and recovery](documentation-harness.md#starting-in-an-empty-directory)
for the chat interface and failure handling.

## 4. Dedicated role agents & `/pa2s-models`

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex and Antigravity CLI (`agy`) also include `plan` and inherit the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

PA²S separates implementation, debugging, verification, planning, and adversarial
review into dedicated role agents driven by one canonical policy
(`shared/roles/requirements.json`) and three budget tiers (`low`, `medium`
default, `high`, with offline renderings stored under
`~/.config/pa2s/agents/`) for **Claude Code** and **OpenCode**. **Codex**
(`~/.codex/agents/*.toml`) and **Antigravity (`agy`)**
(`~/.gemini/config/agents/*.md`) roles inherit the active session model instead
of pinning per-budget models.

| Role / Command | How it is used | Model selection policy | Clients | Feature |
|---|---|---|---|---|
| **`execute`** | Implements decided changes cleanly. | `satisfice` on Claude Code & OpenCode; inherits session model on Codex & `agy`. | Claude Code, Codex, `agy`, OpenCode | `doc-harness` (Claude Code, Codex, `agy`); `workers` (OpenCode) |
| **`debugger`** | Traces failing data function by function to the first divergence without editing product code. | `maximise` on Claude Code & OpenCode; inherits session model on Codex & `agy`. | Claude Code, Codex, `agy`, OpenCode | `doc-harness` or OpenCode `workers` |
| **`verify`** | Independently checks runtime behavior and truth claims. | `maximise` on Claude Code & OpenCode; inherits session model on Codex & `agy`. | Claude Code, Codex, `agy`, OpenCode | `doc-harness` or OpenCode `workers` |
| **`plan`** | Produces milestone plans from an approved brief (read-only). | `maximise` on OpenCode (`orchestration`); inherits session model on Codex & `agy`. | Codex, `agy`, OpenCode (`orchestration`) | `doc-harness` (Codex, `agy`); `orchestration` (OpenCode) |
| **`reviewer`** | Judges briefs, plans, milestones, and final delivery (`APPROVED` / `REVISE`). | `maximise` on Claude Code & OpenCode (`orchestration`); inherits session model on Codex & `agy`. | Claude Code, Codex, `agy`, OpenCode (`orchestration`) | `doc-harness` (Claude Code, Codex, `agy`); `orchestration` (OpenCode) |
| **`pa2s-models`** | `/pa2s-models [low\|medium\|high\|refresh\|auto on\|auto off]` (Claude Code, OpenCode) or `pa2s ai-budget` with the same arguments. | Inspect models and selection dates, switch tiers offline, refresh from the free catalogue without an API key, or enable/disable hourly refresh (off by default). | Claude Code, OpenCode | `doc-harness` *(default)* |

Refresh applies to copy installations. See the [user guide](user-guide.md#refresh-model-selections)
for cache behavior, automatic scheduling and symlink checkouts.

---

## 5. Multi-session collaboration & supervision

The dashboard alone can read existing supervision tasks and recorded spend. Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.

| Capability | Invoke as | Supported clients | What it does | Feature |
|---|---|---|---|---|
| **`pa2s-board`** | `pa2s-board` or `pa2s board` | Claude Code, Codex, `agy`, OpenCode, Muse Code (`muse` pull-only) | Owner-only local message board (`~/.local/state/pa2s/board/` by default; honors `PA2S_BOARD_HOME`, `0700`/`0600`) with reactive four-client peer push (`claude`, `codex`, `opencode`, `agy`), zero-token OS-level `board wait`, optional dormant `board router`, `presence`, `deliveries`, loop/spend guards, claims, handoffs, and `HOLD`/`VETO` markers. | `board` *(opt-in)* |
| **`pa2s-dashboard`** | Ask `Open the PA²S dashboard.` (`pa2s-dashboard` skill), or `pa2s dashboard` | Selected Claude Code, Codex, `agy`, OpenCode skills; local browser on Linux | Credential-free status and verified URL, operator-terminal first startup or lost-token restart. Displays existing `recall`, `board` and `supervision` data. Board writes require `board`, supervision previews, launch and park replies require `supervision` ([contract](board-and-dashboard.md)). | `dashboard` *(opt-in, dormant)* |
| **`pa2s-supervise`** | `$pa2s-supervise` or `/pa2s-supervise` | Claude Code & Codex on Linux (same-runtime or cross-runtime Claude ↔ Codex) | Experimental external cron watcher over already-running sessions. Tracks spend, checks acceptance progress, and sends bounded wake-ups (`supervision.md`). | `supervision` *(opt-in, experimental)* |
| **OpenCode lead** | `pa2s-settings orchestrator` | OpenCode only | In-session OpenCode engineering lead writing plans directly and delegating to `execute` (when `workers` is installed), `verify` and `debugger` (from `doc-harness` or `workers`), `reviewer`, `explore`, `general`, and `scout` through review gates inside one workspace. | `orchestration` *(opt-in; add `doc-harness` or `workers` for `verify`/`debugger`, `workers` for `execute`)* |

For the board CLI, run `pa2s board --help` or add
`--help` after a subcommand. Common operations are `status`, which names the
sessions that wait for a message, `wait --for-me --timeout 3600`,
`question --to-runtime codex --to-session ID 'question'`,
`reply ENTRY_ID 'answer'`, `feed --limit 20`, `deliveries --limit 20`, and
`router start|status|stop`. `--json` works after every subcommand.
Use `--no-push` on addressed writes for a board-only exchange. Follow the
[walkthrough](user-guide.md#make-two-agents-talk) for one lead with one or several helpers and for the permission each client asks for. The guide also covers [native delivery and receipts](user-guide.md#deliver-to-receptive-sessions-automatically). For the dashboard use `pa2s dashboard status` (credential-free), `start`, `restart` and `stop`. Run token-printing `start` and `restart` only in your own ordinary terminal and enter the token directly into the local browser. Recovery ends existing browser sessions.

---

## 6. Developer tools and settings

Both developer tools come with `doc-harness` on all four clients.
`pa2s-update-features` creates or refreshes a customer-facing feature catalog
from local Git history. `pa2s-test-prune` audits and consolidates redundant
tests while recording how the remaining tests cover functional risks.

Use **`pa2s-settings`** with no arguments to see the available controls and
their effects. For example, `$pa2s-settings scope-guard status` in Codex checks
registration. Asking for status does not activate a hook. The following
controls apply to Claude Code, Codex and OpenCode unless indicated otherwise.

| Arguments after `pa2s-settings` | Effect | Feature |
|---|---|---|
| `memory on` or `memory off` | Switch automatic session capture for this client, including `agy`. Stored sessions remain available. | `memory` |
| `answer QUESTION` | Answer a single question from memory without investigating. | `shortcuts` |
| `autonomy [TASK]` | Resume open work or take the named task through completion. | `shortcuts` |
| `recheck QUESTION` | Review the answer against the [editable checklist](reread-guard.md). Claude Code also accepts `on`, `off`, `status` and `unregister`. | `reread` |
| `scope-guard` | Manage the [guard for scoped Markdown edits](scope-guard.md). | `scope-guard` |
| `verification-warnings` | Manage [advisories for missing or stale evidence](verification-warnings.md). | `verification-warnings` |
| `lead-reminder` | Manage [reminders to consult documents and delegate](verification-warnings.md#the-lead-reminder) on Claude Code only. | `verification-warnings` |
| `orchestrator` | Use the OpenCode engineering lead. | `orchestration` |
| `migrate-check` or `migrate-from-cc` | Inspect or migrate Claude Code project configuration to OpenCode. | `migrate` |

For the guard, warnings and reminder, append `status`, `on` or `off`.
Installation leaves these controls dormant by default. The private workflows
live under `~/.config/pa2s/actions/CLIENT/`.

## Moving from earlier releases

PA²S 11 keeps documentation protocol 9. Existing v9 projects need no
migration. Preview a copy update with `pa2s update --dry-run`, apply with
`pa2s update`, then restart your clients. For older launchers, symlinks or
conflicts, see [maintenance](#7-terminal-install--maintenance). Preserve any
local edits before resolving a reported conflict. The update retires verified
old entries without installing aliases. Update saved prompts using this table.

| Earlier chat entry | Current chat entry |
|---|---|
| `ai-help` | `pa2s-help` |
| `ai-tutorial`, `pa2s-tutorial` | `pa2s-tutorial`. Ask for printed notes to read a reference topic. |
| `doc-create` | `pa2s-init` |
| `ai-new` | `pa2s-save` |
| `ai-resume` | `pa2s-resume` |
| `recall`, `board`, `dashboard` | `pa2s-recall`, `pa2s-board`, `pa2s-dashboard` |
| `supervisor` | `pa2s-supervise` |
| `ai-budget` | `pa2s-models`. The terminal command remains `pa2s ai-budget`. |
| `ai-update-features`, `test-prune` | `pa2s-update-features`, `pa2s-test-prune` |
| `nr`, `av`, `sc` | `pa2s-settings answer`, `pa2s-settings autonomy`, `pa2s-settings recheck` |
| `scope-guard`, `verification-warnings`, `lead-reminder` | Put `pa2s-settings` before the old name and arguments. |
| `orchestrator`, `migrate-check`, `migrate-from-cc` | Put `pa2s-settings` before the old name in OpenCode. |
| Claude Code `router` | Retired. The independent `pa2s board router` relay is unchanged. |

A preserving update removes the owned Claude model router registration,
flag and files. It keeps existing session notes and unrelated hooks.
If the router was the only feature, the maintenance launcher remains.
Use the default installer below to add the documentation and memory tools.

## 7. Terminal install & maintenance

Use these commands for setup and troubleshooting in a terminal.

- **Discover:** `pa2s help` (or `pa2s --help`). Use `pa2s status --help` and
  `pa2s update --help`, `pa2s dashboard --help`, `pa2s board --help`, and
  `pa2s recall --help` for the public subcommands. The optional feature
  dispatchers `pa2s ai-budget`, `pa2s env-migrate`, `pa2s supervision`, and
  `pa2s supervision-runtime` also provide their own help.
- **Inspect without changes:** `pa2s status` (`--json` for structured output)
  reports installation, memory, optional services and project health offline.
  `pa2s --version` reports the same local version observation. No session store
  is created or imported.
- **Update:** `pa2s update --dry-run` previews verified selections for a copy
  installation, including the automatic restart of a verified active dashboard
  and concrete recovery actions for any remaining service preconditions. Apply
  with `pa2s update`. `--ref REF`, `--yes` and repeatable
  `--retire-asset PATH` are supported; preview any explicit retirement first.
  A symlink installation prints its manual checkout/reinstall procedure.
  Resolve refused or unknown selections using the
  [maintenance guide](user-guide.md#8-commands-update-troubleshoot--uninstall).
- **First preserving upgrade of an older current-root copy installation:**
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --preserve-installed --dry-run`
  Review the groups, resolve apply preconditions and repeat without `--dry-run`.
  If the inventory cannot establish the selections or predecessor paths need
  migration, follow its explicit recovery instructions and the maintenance guide.
- **Maintenance when the launcher is missing or too old:**
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --maintenance dashboard status`
  runs the verified installed dashboard command without reinstalling. The same
  form supports `board`, `recall`, `env-migrate`, `ai-budget`, `supervision`,
  and `supervision-runtime`, followed by their normal arguments.
- **Install defaults (`doc-harness,memory`):**
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
- **Add shared board & local `127.0.0.1` dashboard:**
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --features doc-harness,memory,board,dashboard --yes`
- **Dry run:**
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --dry-run`
  downloads the kit to a temporary directory and runs its installer in report-only
  mode: it executes the downloaded code and writes nothing to your configuration.
  Add `--verbose` for per-file installation details.
- **Detailed memory recording diagnostics inside a Git repo (may import and initialize the store):**
  `pa2s recall status`
- **Preview legacy environment-name migration:**
  `pa2s env-migrate --cron`. Add `--apply` to migrate
  selected shell profiles and owned cron commands. See the [upgrade guide](user-guide.md#8-commands-update-troubleshoot--uninstall).
- **Enable or disable automatic memory hooks:**
  `pa2s recall on` (Claude Code, OpenCode, `agy`; leaves Codex in its pre-existing state — use `pa2s recall on codex` plus `/hooks` trust for Codex) / `pa2s recall off`
- **Uninstall cleanly (keeps foreign configs and your local store intact):**
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/uninstall.sh | bash -s -- --yes`
