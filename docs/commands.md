# PA²S Command & Skill Reference

<!-- doc-scope:start -->
Scope: Complete user-facing reference of every PA²S command, skill, role, and opt-in workflow across supported coding clients.
<!-- doc-scope:end -->

Use this page as a quick lookup for everything installed by PA²S across **Claude
Code**, **Codex**, **OpenCode**, **Antigravity (`agy`)**, and **Muse Code (`muse`)**.
Commands use `/` on Claude Code and OpenCode, and `$` skills on Codex.
Antigravity (`agy`) and Muse Code (`muse`) discover shared skills from `~/.agents/skills/`.

> Prefer learning by doing? Open your coding agent and type **`"I want to do a pa2s tutorial"`**.
> It launches [`pa2s-tutorial`](https://github.com/malemi/pa2s/blob/main/shared/skills/pa2s-tutorial/SKILL.md)
> and walks you through PA²S one lesson at a time.

---

## 1. Session continuity & local recall

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | What it does | Feature |
|---|---|---|---|---|---|---|
| **`ai-new`** | `/ai-new` | `$ai-new` | — | `/ai-new` | Writes a 7-field handoff (`Goal`, `Constraints`, `Decided`, `Rejected`, `State`, `Next`, `Ask`) so the next session picks up cleanly. | `memory` *(default)* |
| **`ai-resume`** | `/ai-resume [ID\|NAME]` | `$ai-resume [ID\|NAME]` | — | `/ai-resume [ID\|NAME]` | Finds the project's latest other session automatically (no ID needed) across enabled clients, or targets a specific ID prefix / name, and continues from `Next`. | `memory` *(default)* |
| **`recall`** | Ask naturally or `recall` skill | Ask naturally or `$recall` | — | Ask naturally or `/recall` | Searches your private local project history (prompts, answers, handoffs) across enabled clients. Never pushes transcripts to Git. | `memory` *(default)* |

The OpenCode handoff commands have been tested with a fixture provider only.

When automatic memory hooks are enabled (`recall on` during or after install),
turns are captured continuously, context is restored after compaction, and growth
checkpoints trigger automatically in supported clients (Claude Code; Codex
auto-checkpoint is opt-in, use `$ai-new` for a manual handoff). `agy` and `muse`
have no `recall` readers or runtime hooks on `main`.

---

## 2. Interactive tutorial & discovery

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | Muse Code | What it does | Feature |
|---|---|---|---|---|---|---|---|
| **`pa2s-tutorial`** | Ask *"I want to do a pa2s tutorial"* | Ask *"I want to do a pa2s tutorial"* or `$pa2s-tutorial` | Ask *"I want to do a pa2s tutorial"* | Ask *"I want to do a pa2s tutorial"* | Ask *"I want to do a pa2s tutorial"* | Interactive, one-lesson-at-a-time walkthrough from first handoff to multi-client board and budgets. | `doc-harness` *(default)* |
| **`ai-help`** | `/ai-help [all]` | — | — | `/ai-help [all]` | — | Reads disk to list what commands, skills, and role agents are actually installed right now. | `doc-harness` *(default)* |
| **`ai-tutorial`** | `/ai-tutorial [CAPABILITY\|all]` | — | — | `/ai-tutorial [CAPABILITY\|all]` | — | Prints concise reference notes for the capabilities installed on your machine. | `doc-harness` *(default)* |

---

## 3. Repository workflow (`doc-harness`)

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | Muse Code | What it does | Feature |
|---|---|---|---|---|---|---|---|
| **`doc-create`** | `/doc-create` | `$doc-create` | — | `/doc-create` | — | Bootstraps `AGENTS.md`, `docs/README.md`, `docs/active-context.md`, `docs/briefs/`, and `docs/execution-plans/` in a Git repo. | `doc-harness` *(default)* |
| **`doc-start`** | `/doc-start` | `$doc-start` | — | `/doc-start` | — | Loads repo reality at session start, checks mechanical doc drift, and surfaces open plans and open session requests. | `doc-harness` *(default)* |
| **`doc-end`** | `/doc-end` | `$doc-end` | — | `/doc-end` | — | Reconciles living docs with code, triggers `doc-critic`, runs final checks, advances the doc baseline, and cuts a release when configured. | `doc-harness` *(default)* |
| **`doc-critic`** | `doc-critic` skill | `$doc-critic` | Shared skill | `doc-critic` skill | Shared skill | Independently audits affected docs against actual code and verifies `docs/active-context.md` shape. | `doc-harness` *(default)* |

---

## 4. Dedicated role agents & offline `/ai-budget`

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex also includes `plan` and inherits the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

PA²S separates implementation, debugging, verification, planning, and adversarial
review into dedicated role agents driven by one canonical policy
(`shared/roles/requirements.json`) and pre-rendered offline budget tiers
(`low`, `medium` default, `high`) stored under `~/.config/mrcall-ai-kit/agents/`.

| Role / Command | How it is used | Model selection policy | Clients | Feature |
|---|---|---|---|---|
| **`execute`** | Implements decided changes cleanly. | `satisfice` (pre-rendered on Claude Code / OpenCode; Codex inherits session model). | Claude Code, Codex, OpenCode | `doc-harness` / `workers` |
| **`debugger`** | Traces failing data function by function to the first divergence without editing product code. | `maximise` (pre-rendered on Claude Code / OpenCode; Codex inherits session model). | Claude Code, Codex, OpenCode | `doc-harness` or OpenCode `workers` |
| **`verify`** | Independently checks runtime behavior and truth claims. | `maximise` on Claude Code and OpenCode. Codex inherits the session model.. | Claude Code, Codex, OpenCode | `doc-harness` / `workers` |
| **`plan`** | Produces milestone plans from an approved brief (read-only). | `maximise` (pre-rendered on OpenCode; Codex inherits session model). | Codex, OpenCode (`orchestration`) | `doc-harness` / `orchestration` |
| **`reviewer`** | Judges briefs, plans, milestones, and final delivery (`APPROVED` / `REVISE`). | `maximise` (pre-rendered on Claude Code / OpenCode; Codex inherits session model). | Claude Code, Codex, OpenCode (`orchestration`) | `doc-harness` / `orchestration` |
| **`ai-budget`** | `/ai-budget [low\|medium\|high]` (or `~/.config/mrcall-ai-kit/ai-budget.py`). | Offline switcher inspecting or changing pre-rendered Claude Code and OpenCode role files; Codex roles inherit the session model. | Claude Code, OpenCode | `doc-harness` *(default)* |

---

## 5. Multi-session collaboration & supervision

The dashboard alone can read existing supervision tasks and recorded spend. Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.

| Capability | Invoke as | Supported clients | What it does | Feature |
|---|---|---|---|---|
| **`board`** | `board` skill (or local `board` CLI) | Claude Code, Codex, `agy`, OpenCode, Muse Code | Owner-only local message board (`~/.local/state/mrcall-ai-kit/board/`, `0700`/`0600`) for attributed notes, task claims, handoff links, and `HOLD`/`VETO` markers across all 5 clients. | `board` *(opt-in)* |
| **Local Dashboard** | Local `127.0.0.1` web UI (`~/.config/mrcall-ai-kit/dashboard`) | Watches all `recall`, `board`, and `supervision` state | Opt-in, ephemeral-token local browser view showing per-project `recall` handoffs, live `board` feed, spend summaries, non-spawning supervision launcher over already-running sessions, and browser replies to parked questions ([dashboard details](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md)). | `dashboard` *(opt-in, dormant)* |
| **`supervisor`** | `supervisor` skill (Codex `$supervisor` / Claude Code) | Claude Code & Codex on Linux (same-runtime or cross-runtime Claude ↔ Codex) | Experimental external cron watcher over already-running sessions. Tracks spend, checks acceptance progress, and sends bounded wake-ups (`supervision.md`). | `supervision` *(opt-in, experimental)* |
| **`/orchestrator`** | `/orchestrator` | OpenCode only | In-session OpenCode engineering lead driving `build`, `plan`, `execute`, `verify`, `debugger`, and `reviewer` through review gates inside one workspace. | `orchestration,workers` *(opt-in)* |

---

## 6. Catalogs, tests & on-demand overrides

| Command / Skill | Claude Code | Codex | Antigravity (`agy`) | OpenCode | Muse Code | What it does | Feature |
|---|---|---|---|---|---|---|---|
| **`ai-update-features`** | Skill | `$ai-update-features` | Shared skill | Skill | Shared skill | Creates or refreshes a customer-facing feature catalog from local Git history. | `doc-harness` *(default)* |
| **`test-prune`** | Skill | `$test-prune` | Shared skill | Skill | Shared skill | Audits and consolidates redundant tests while keeping functional risk coverage recorded. | `doc-harness` *(default)* |
| **`nr`** | `/nr <question>` | `$nr <question>` | — | `/nr <question>` | — | Answers one question immediately with no tools, subagents, trace, or review gates. | `shortcuts` *(opt-in)* |
| **`av`** | `/av <task>` | `$av <task>` | — | `/av <task>` | — | Restates the engineering-lead stance and resumes open work without unnecessary stops. | `shortcuts` *(opt-in)* |
| **`sc`** | `/sc <q>` / `on` / `off` | `$sc <q>` | — | `/sc <q>` | — | Runs a re-read check against `~/.config/mrcall-ai-kit/reread-checklist.md` (Stop hook on Claude Code; in-turn pass on Codex/OpenCode). | `reread` *(opt-in)* |
| **`/router`** | `/router on\|off\|status\|sweep` | — | — | — | — | Opt-in Claude Code prompt router with shared `docs/sessions/` memory tracking. | `router` *(opt-in)* |
| **`scope-guard`** | `/scope-guard` | `$scope-guard` | — | `/scope-guard` | — | Opt-in edit guard enforcing inline `doc-scope` boundaries on protected Markdown docs. | `scope-guard` *(opt-in)* |
| **`verification-warnings`** | `/verification-warnings` | `$verification-warnings` | — | `/verification-warnings` | — | Dormant advisory hook surfacing missing or stale task verification receipts. | `verification-warnings` *(opt-in)* |
| **`migrate-check`** / **`migrate-from-cc`** | — | — | — | `/migrate-check` + skill | — | Inspects and migrates a Claude Code repo configuration to OpenCode. | `migrate` *(opt-in)* |

---

## 7. Terminal install & maintenance

Most day-to-day work happens inside your agent with `/...` or `$...`. Keep these
handy for setup and troubleshooting in a Linux terminal:

- **Install or update defaults (`doc-harness,memory`):**
  `curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | sh`
- **Add shared board & local `127.0.0.1` dashboard:**
  `curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | sh -s -- --features doc-harness,memory,board,dashboard --yes`
- **Check memory & hook health inside any Git repo:**
  `python3 ~/.config/mrcall-ai-kit/recall status`
- **Enable or disable automatic memory hooks:**
  `python3 ~/.config/mrcall-ai-kit/recall on` / `python3 ~/.config/mrcall-ai-kit/recall off`
- **Uninstall cleanly (keeps foreign configs and your local store intact):**
  `curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/uninstall.sh | bash -s -- --yes`
