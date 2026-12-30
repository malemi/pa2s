# PA²S Command & Skill Reference

<!-- doc-scope:start -->
Scope: Complete user-facing reference of every PA²S command, skill, role, and opt-in workflow across supported coding clients.
<!-- doc-scope:end -->

Use this page as a quick lookup for everything installed by PA²S across **Claude
Code**, **Codex**, **OpenCode**, **Antigravity (`agy`)**, and **Muse Code (`muse`)**.
Commands use `/` on Claude Code, `agy`, and OpenCode, and `$` skills on Codex.
Muse Code has no column of its own: it loads every skill of the Codex column from
`~/.agents/skills/`. None has been tried there.

> Prefer learning by doing? Open your coding agent and type **`"I want to do a pa2s tutorial"`**.
> It launches [`pa2s-tutorial`](https://github.com/malemi/pa2s/blob/main/shared/skills/pa2s-tutorial/SKILL.md)
> and walks you through PA²S one lesson at a time.

---

## 1. Session continuity & local recall

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | What it does | Feature |
|---|---|---|---|---|---|---|
| **`ai-new`** | `/ai-new` | `$ai-new` | `/ai-new` | `/ai-new` | Writes a 7-field handoff (`Goal`, `Constraints`, `Decided`, `Rejected`, `State`, `Next`, `Ask`) so the next session picks up cleanly. | `memory` *(default)* |
| **`ai-resume`** | `/ai-resume [ID\|NAME]` | `$ai-resume [ID\|NAME]` | `/ai-resume [ID\|NAME]` | `/ai-resume [ID\|NAME]` | Selects among the project's other sessions automatically on Claude Code, Codex, and `agy` (deprioritizing still-running Claude Code sessions when another candidate exists, so an older non-running candidate may be selected; OpenCode has no session-ID self-exclusion wired), or targets a specific ID prefix / name, returning the latest valid handoff (when recorded and imported; imports can be incomplete), available operator messages, and closing exchange to continue from `Next` (or available operator messages when no valid checkpoint exists). On Claude Code it also records that the new session works from the resumed one, so that session's handoff comes back after a compaction when the hook runs in the resolved project. | `memory` *(default)* |
| **`recall`** | Ask naturally or `recall` skill | Ask naturally or `$recall` | Ask naturally or `/recall` | Ask naturally, `recall` skill or `/recall` | Imports and queries supported local client readers (`claude`, `codex`, `opencode`, `agy`; even when hooks are disabled) for prompts, answers, and handoffs. Never pushes transcripts to Git. | `memory` *(default)* |

A full session ID can select another recorded Git project on this machine.
Use `pa2s recall resume ID --json` to see the resolved `project_root`.
To limit lookup to a specific project, run `pa2s recall resume --project PATH ID`.
When clients share an ID there, add `--client CLIENT` using the indicated client.
A name, prefix, task description or bare resume stays local.
See [project selection](memory.md#cross-project-resume) for limits.

Ask to save progress for a fresh session, resume an explicit earlier task, or recover a recorded decision. For a task-specific resume the agent uses `recall resume --candidates --json` to inspect the project's eligible records and bounded task clues without resuming or recording adoption. It resolves the matching session and then runs the existing exact-ID resume. An ambiguous intent requires a recognizable session choice. Explicit bare/name/ID resume and existing recency rules remain available. Ordinary new work, current-task continuation, file saving and decision-only search do not request a handoff. See [memory](memory.md#the-checkpoint) for the selection contract and measured limits. OpenCode handoff commands and routing have installed/fixture evidence only.

Enable automatic recording and context restoration after compaction with `recall on` for Claude Code, OpenCode and agy, or `recall on codex` plus `/hooks` trust for Codex.
Hooks initialize the store in repositories with `docs/.doc-profile`. Elsewhere, initialize it with `recall import`, `recall status` or `/ai-resume`.
Handoffs require an explicit save-for-new-session request or `ai-new`. The kit does not read Muse sessions, so a handoff written there is not saved.

---

## 2. Interactive tutorial & discovery

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | What it does | Feature |
|---|---|---|---|---|---|---|
| **`pa2s-tutorial`** | Ask *"I want to do a pa2s tutorial"* | Ask *"I want to do a pa2s tutorial"* or `$pa2s-tutorial` | Ask *"I want to do a pa2s tutorial"* or `/pa2s-tutorial` | Ask *"I want to do a pa2s tutorial"* | Interactive, one-lesson-at-a-time walkthrough adapting to installed client capabilities. | `doc-harness` *(default)* |
| **`ai-help`** | `/ai-help [all]` | `~/.config/pa2s/ai-help.sh [all]` | `~/.config/pa2s/ai-help.sh [all]` | `/ai-help [all]` | Reads disk to list what commands, skills, and role agents are actually installed right now. | `doc-harness` *(default)* |
| **`ai-tutorial`** | `/ai-tutorial [CAPABILITY\|all]` | `~/.config/pa2s/ai-tutorial.sh [CAPABILITY\|all]` | `~/.config/pa2s/ai-tutorial.sh [CAPABILITY\|all]` | `/ai-tutorial [CAPABILITY\|all]` | Prints concise reference notes for the capabilities installed on your machine. | `doc-harness` *(default)* |

---

## 3. Repository workflow (`doc-harness`)

With the v9 harness set up and the managed root `AGENTS.md` instructions loaded by your client, ask for the task itself. For example:

```text
Add a command that exports the current project's report as JSON. Make sure it works and finish the work.
```

This substantial example passed on Claude Code 2.1.357, Fable 5.2 medium, interactive auto mode. See the [measured request scopes](user-guide.md#verified-ordinary-request-scopes) for Codex and Antigravity limits. Inspect setup with `pa2s status`. Use the explicit `doc-create` entry if the repository has no harness, and the explicit `doc-start` entry when instruction loading is uncertain or orientation is omitted. Confirm startup before the task. The commands below also provide direct troubleshooting and applicable closure; a client can still bypass an omitted workflow.

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | What it does | Feature |
|---|---|---|---|---|---|---|
| **`doc-create`** | `/doc-create` | `$doc-create` | `/doc-create` | `/doc-create` | Sets up project instructions and documentation. In an empty directory outside Git, offers to initialize a local repository first. | `doc-harness` *(default)* |
| **`doc-start`** | `/doc-start` | `$doc-start` | `/doc-start` | `/doc-start` | Loads the project's documents before work, runs `doc-check.py` for links, metadata and structure, and surfaces open plans and available open session requests. | `doc-harness` *(default)* |
| **`doc-end`** | `/doc-end` | `$doc-end` | `/doc-end` | `/doc-end` | Reconciles applicable docs, runs `doc-check.py`, `doc-critic` and applicable reviews, retains gate evidence, and advances the baseline after passing checks. Settles messages when the store and session are available and writable. Cuts a release when configured and eligible. | `doc-harness` *(default)* |
| **`doc-critic`** | `doc-critic` skill | `$doc-critic` | `doc-critic` skill | `doc-critic` skill | A model compares the documents affected by the work with the code and reports what does not match. It also checks the shape of `docs/active-context.md`. | `doc-harness` *(default)* |

---

### Start in an empty directory

Run `doc-create` in your agent for the whole setup. To perform only the
Git step in your own terminal, run the following in the empty directory.

```sh
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/doc-migrate.py" init --repo "$PWD"
```

Accept the suggested directory name or enter another README title. Confirm
to create the first commit on `main`. Then run `doc-create` in your agent.
See [initialization and recovery](documentation-harness.md#starting-in-an-empty-directory)
for the chat interface and failure handling.

## 4. Dedicated role agents & `/ai-budget`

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
| **`ai-budget`** | `/ai-budget [low\|medium\|high\|refresh\|auto on\|auto off]` (Claude Code, OpenCode) or `pa2s ai-budget` with the same arguments. | Inspect models and selection dates, switch tiers offline, refresh from the free catalogue without an API key, or enable/disable hourly refresh (off by default). | Claude Code, OpenCode | `doc-harness` *(default)* |

Refresh applies to copy installations. See the [user guide](user-guide.md#refresh-model-selections)
for cache behavior, automatic scheduling and symlink checkouts.

---

## 5. Multi-session collaboration & supervision

The dashboard alone can read existing supervision tasks and recorded spend. Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.

| Capability | Invoke as | Supported clients | What it does | Feature |
|---|---|---|---|---|
| **`board`** | `board` skill (or local `board` CLI) | Claude Code, Codex, `agy`, OpenCode, Muse Code (`muse` pull-only) | Owner-only local message board (`~/.local/state/pa2s/board/` by default; honors `PA2S_BOARD_HOME`, `0700`/`0600`) with reactive four-client peer push (`claude`, `codex`, `opencode`, `agy`), zero-token OS-level `board wait`, optional dormant `board router`, `presence`, `deliveries`, loop/spend guards, claims, handoffs, and `HOLD`/`VETO` markers. | `board` *(opt-in)* |
| **Local Dashboard** | Ask `Open the PA²S dashboard.` (`dashboard` skill), or `pa2s dashboard` | Selected Claude Code, Codex, `agy`, OpenCode skills; local browser on Linux | Credential-free status and verified URL, operator-terminal first startup or lost-token restart. Displays existing `recall`, `board` and `supervision` data. Board writes require `board`, supervision previews, launch and park replies require `supervision` ([contract](board-and-dashboard.md)). | `dashboard` *(opt-in, dormant)* |
| **`supervisor`** | `supervisor` skill (Codex `$supervisor` / Claude Code) | Claude Code & Codex on Linux (same-runtime or cross-runtime Claude ↔ Codex) | Experimental external cron watcher over already-running sessions. Tracks spend, checks acceptance progress, and sends bounded wake-ups (`supervision.md`). | `supervision` *(opt-in, experimental)* |
| **`/orchestrator`** | `/orchestrator` | OpenCode only | In-session OpenCode engineering lead writing plans directly and delegating to `execute` (when `workers` is installed), `verify` and `debugger` (from `doc-harness` or `workers`), `reviewer`, `explore`, `general`, and `scout` through review gates inside one workspace. | `orchestration` *(opt-in; add `doc-harness` or `workers` for `verify`/`debugger`, `workers` for `execute`)* |

For the board CLI, run `pa2s board --help` or add
`--help` after a subcommand. Common operations are `status`, which names the
sessions that wait for a message, `wait --for-me --timeout 3600`,
`question --to-runtime codex --to-session ID 'question'`,
`reply ENTRY_ID 'answer'`, `feed --limit 20`, `deliveries --limit 20`, and
`router start|status|stop`. `--json` works after every subcommand.
Use `--no-push` on addressed writes for a board-only exchange. Follow the
[walkthrough](user-guide.md#make-two-agents-talk) for one lead with one or several helpers and for the permission each client asks for. The guide also covers [native delivery and receipts](user-guide.md#deliver-to-receptive-sessions-automatically). For the dashboard use `pa2s dashboard status` (credential-free), `start`, `restart` and `stop`. Run token-printing `start` and `restart` only in your own ordinary terminal and enter the token directly into the local browser. Recovery ends existing browser sessions.

---

## 6. Catalogs, tests & on-demand overrides

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | What it does | Feature |
|---|---|---|---|---|---|---|
| **`ai-update-features`** | Skill | `$ai-update-features` | Skill (`~/.gemini/config/skills/` & shared) | Skill | Creates or refreshes a customer-facing feature catalog from local Git history. | `doc-harness` *(default)* |
| **`test-prune`** | Skill | `$test-prune` | Skill (`~/.gemini/config/skills/` & shared) | Skill | Audits and consolidates redundant tests while keeping functional risk coverage recorded. | `doc-harness` *(default)* |
| **`nr`** | `/nr <question>` | `$nr <question>` | — | `/nr <question>` | Answers one question immediately with no tools, subagents, trace, or review gates. | `shortcuts` *(opt-in)* |
| **`av`** | `/av <task>` | `$av <task>` | — | `/av <task>` | Restates the engineering-lead stance and resumes open work without unnecessary stops. | `shortcuts` *(opt-in)* |
| **`sc`** | `/sc <q>` / `on` / `off` | `$sc <q>` | — | `/sc <q>` | Runs a re-read check against `~/.config/pa2s/reread-checklist.md` (Stop hook on Claude Code; in-turn pass on Codex/OpenCode). | `reread` *(opt-in)* |
| **`/router`** | `/router on\|off\|status\|sweep` | — | — | — | Opt-in Claude Code prompt router with shared `docs/sessions/` memory tracking. | `router` *(opt-in)* |
| **`scope-guard`** | `/scope-guard` | `$scope-guard` | — | `/scope-guard` | Opt-in edit guard enforcing inline `doc-scope` boundaries on protected Markdown docs. | `scope-guard` *(opt-in)* |
| **`verification-warnings`** | `/verification-warnings` | `$verification-warnings` | — | `/verification-warnings` | Dormant advisory hook surfacing missing or stale task verification receipts. | `verification-warnings` *(opt-in)* |
| **`lead-reminder`** | `/lead-reminder` | — | — | — | Advisory reminder, off until switched on, that sends the operator's session to the documents and to workers when it does long work itself. | `verification-warnings` *(opt-in)* |
| **`migrate-check`** / **`migrate-from-cc`** | — | — | — | `/migrate-check` + skill | Inspects and migrates a Claude Code repo configuration to OpenCode. | `migrate` *(opt-in)* |

---

## 7. Terminal install & maintenance

Most day-to-day work happens inside your agent with `/...` or `$...`. Keep these
handy for setup and troubleshooting in a terminal:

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
