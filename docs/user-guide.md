# PA²S User Guide

<!-- doc-scope:start -->
Scope: End-to-end user guide for installing PA²S, running the interactive tutorial, switching clients across sessions, managing dynamic role budgets, using the shared board and local dashboard, and troubleshooting or uninstalling.
<!-- doc-scope:end -->

pa2s (Persistent Agents Across Sessions). This guide
walks from installation to daily workflows across **Claude Code**, **Codex**,
**Antigravity (`agy`)**, **OpenCode**, and **Muse Code (`muse`)**.

---

## 1. Install and setup

Run the bootstrap installer in a Linux terminal (Bash, `python3`, `tar`, and
`curl` or `wget` required; no `sudo`):

```bash
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | sh
```

The installer:
1. Detects **Claude Code**, **Codex**, and **OpenCode** on your machine (and
   populates `~/.agents/skills/` for **Antigravity (`agy`)** and **Muse Code**
   whenever Codex or `~/.agents/skills/` is detected, or when `--clients codex`
   / `--clients all` is passed).
2. Installs workflows, skills, and role agents in standalone `copy` mode under
   `~/.config/mrcall-ai-kit/` and each client's config directory, backing up
   any replaced files.
3. Explains that `ai-new`, `ai-resume`, and on-demand `recall` already work
   without background hooks, and asks whether to enable automatic hooks now.

### Common installer flags

Pass flags after `sh -s --`:

- `--clients claude,codex` — install only selected clients (`claude`, `codex`, `opencode`, `both`, or `all`).
- `--features LIST` — comma-separated features or `all` (default: `doc-harness,memory`; add `board`, `dashboard`, and `supervision` for multi-client coordination, the `127.0.0.1` dashboard, and cross-runtime supervision).
- `--activate-memory` / `--no-activate-memory` — enable or keep automatic hooks dormant without prompting.
- `--yes` — non-interactive install (keeps hooks dormant unless `--activate-memory` is also set).
- `--dry-run` — preview actions without modifying your home directory.
- `--ref TAG` — install a specific branch or tag instead of `main`.

From a local Git clone, run `./install.sh --help` (adds `--mode symlink` for
developing the kit itself). After installing or updating, **restart any open
coding client** so it loads the new skills and commands.

If you enabled Codex hooks, open Codex once, run `/hooks`, and trust the PA²S
hooks so turn-end capture can execute.

---

## 2. Interactive tutorial inside your agent

You do not need to memorize flags before trying PA²S. Open any supported coding
agent (**Claude Code**, **Codex**, **Antigravity (`agy`)**, **OpenCode**, or
**Muse Code**) and say:

```text
I want to do a pa2s tutorial
```

That triggers
[`pa2s-tutorial`](https://github.com/malemi/pa2s/blob/main/shared/skills/pa2s-tutorial/SKILL.md), adapts every
command prefix automatically to the client you are using, and walks you through
7 short, hands-on lessons (`Lesson 0` to `Lesson 6`) one step at a time.

---

## 3. Save, resume, and switch clients

### Same-client handoff

When a session gets long or you are wrapping up for the day, save a handoff,
open a fresh context, and resume:

| Step | Claude Code | Codex | OpenCode |
|---|---|---|---|
| **Save handoff** | `/ai-new` | `$ai-new` | `/ai-new` |
| **Fresh context** | `/clear` | `/new` | Start a new session |
| **Resume from `Next`** | `/ai-resume` | `$ai-resume` | `/ai-resume` |

The OpenCode handoff commands have been tested with a fixture provider only.

### Switch clients

PA²S indexes sessions from every enabled client of a repository into **one
shared per-project store on your machine** (`~/.local/state/mrcall-ai-kit/memory/`).
You are never locked into the client you started with:

1. In **Codex**, save your work with `$ai-new` and close Codex.
2. Open **Claude Code** or **OpenCode** in the same Git repository and type
   `/ai-resume`.
3. Your new client reads the Codex handoff (`Goal`, `Constraints`, `Decided`,
   `Rejected`, `State`, `Next`, `Ask`) plus the closing exchange and picks up
   straight from `Next`.

The reverse works the same way (`/ai-new` in Claude Code or OpenCode → close →
`$ai-resume` in Codex). You can also target an older session by pasting its ID
(or an 8+ character prefix) or session name: `/ai-resume <ID-OR-NAME>` or
`$ai-resume <ID-OR-NAME>`.

**Antigravity (`agy`)** and **Muse Code (`muse`)** discover shared skills in
`~/.agents/skills/` (`pa2s-tutorial`, `board`, `doc-critic`, `test-prune`,
`ai-update-features`) and do not ship a `recall` session reader or runtime hooks
on `main`. See [`platforms.md`](https://github.com/malemi/pa2s/blob/main/docs/platforms.md).

---

## 4. Ask about past decisions (`recall`)

Instead of hunting through old transcripts, ask your agent in plain language:

> *"What did we decide last week about retry idempotency, and what did I reject?"*

The agent invokes `recall` (a skill on Claude Code, `/recall` on OpenCode,
`$recall` on Codex) to search your past prompts, assistant answers, and
handoffs for that project.

### What stays local vs. what goes in Git

- **Private on your machine:** session transcripts, the `recall` SQLite store,
  and the local `board` stay outside the repository and are never committed or
  pushed.
- **Shared in Git:** briefs, execution plans, and `docs/active-context.md` live
  under `docs/` so teammates receive reviewed project context on `git pull`.

### What automatic hooks add

- **Turn-end capture:** keeps the local store updated continuously and marks
  new operator messages `open` so `doc-start` surfaces unresolved requests.
- **After-compaction restore:** injects your verbatim operator messages and
  latest handoff back after context compaction.
- **Growth checkpoints:** Claude Code automatically requests a handoff at token
  thresholds; Codex auto-checkpoint is opt-in (use `$ai-new` to request a handoff manually).

---

## 5. Harness-style team workflow (`doc-*`)

Coding agents lose reliability when `docs/` goes stale or edits start without alignment. PA²S turns `AGENTS.md`, `docs/active-context.md`, briefs, plans, and `doc-critic` into a live, checked loop so every new session — and every teammate on `git pull` — starts from verified reality rather than outdated prose.

To give a repository durable project memory and review gates, run `/doc-create`
(Claude Code / OpenCode) or `$doc-create` (Codex) inside the repo. Once set up:

- **Start work (`doc-start`):** loads `AGENTS.md`, `docs/README.md`,
  `docs/active-context.md`, checks mechanical integrity (`doc-check.py`), and
  surfaces open plans and open session requests.
- **Small fixes:** follow the fast path (implement, run one focused real check,
  state documentation impact).
- **Substantial changes:** write a brief (`docs/briefs/YYYY-MM-DD-<slug>.md`) →
  fresh reviewer `APPROVED` → write an execution plan
  (`docs/execution-plans/YYYY-MM-DD-<slug>.md`) → fresh reviewer `APPROVED` →
  implement with milestone reviews → close.
- **Close work (`doc-end`):** updates `docs/active-context.md`, runs `doc-critic`
  to verify doc claims against actual code, runs independent final review,
  advances the documentation baseline, and cuts a release when configured and
  `Unreleased` is non-empty.

---

## 6. Role agents & `/ai-budget`

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex also includes `plan` and inherits the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

- `execute` — implements already-decided work cleanly (`satisfice` policy).
- `debugger` — traces failing data function by function to the first divergence without editing product code (`maximise`).
- `verify` — checks runtime truth independently (`maximise`).
- `plan` — builds a milestone plan from an approved brief, read-only (`maximise`).
- `reviewer` — runs lifecycle gates (`brief`, `plan`, milestones, final review) (`maximise`).

### Offline budget tiers across Claude Code & OpenCode

One canonical role policy (`shared/roles/requirements.json`) renders static role
files for three budget tiers (`low`, `medium` default, `high`) under
`~/.config/mrcall-ai-kit/agents/` during installation:

- Run **`/ai-budget`** on **Claude Code** or **OpenCode** (or `python3
  ~/.config/mrcall-ai-kit/ai-budget.py`) to inspect the active budget and each
  role's pinned model.
- Switch tiers offline anytime with `/ai-budget low|medium|high` (`~/.config/mrcall-ai-kit/budget`).
- **Codex** roles inherit the session model and are not switched by `/ai-budget`.

---

## 7. Multi-session collaboration & cross-runtime supervision

Working in **Codex** and want an **Anthropic Claude** session to perform an independent review — or want to run parallel specialist agents across **Claude Code** and **Codex** under **one project-manager supervisor**, while **OpenCode**, **`agy`**, and **Muse Code** share coordination state? PA²S pairs three local layers to make multi-harness workflows practical without vendor lock-in ([contract & security details](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md)):

### Shared local `board` (`--features board`) & local `127.0.0.1` dashboard (`--features dashboard`)

Install with `--features doc-harness,memory,board,dashboard` to add:

- **Shared local message board (`board` skill & CLI):** an owner-only SQLite
  blackboard under `~/.local/state/mrcall-ai-kit/board/` (`0700`/`0600`). Any
  client (`claude`, `codex`, `agy`, `opencode`, `muse`) can post attributed
  notes, claim work without silent double-claims, link handoffs, and raise or
  lift `HOLD` / `VETO` coordination markers.
- **Local operator dashboard (`127.0.0.1`, dormant by default):** a stdlib
  Python web server with an ephemeral RAM auth token (`SameSite=Strict` cookie +
  CSRF checks). It gives you one browser control room over per-project `recall`
  handoffs and live `board` feed. `supervision` spend counters, non-spawning
  supervision activation over already-running sessions, and browser replies to
  parked questions also need the kit installed with `--features supervision`;
  without it the dashboard reports its supervision section as unavailable
  and refuses those actions.

### `/orchestrator` vs. cross-runtime `supervisor`

These two features solve different problems on different clients:

- **`/orchestrator` (OpenCode only, features `orchestration,workers`):** an in-session
  autonomous engineering lead inside OpenCode driving `build`, `plan`,
  `execute`, `verify`, `debugger`, and `reviewer` through review gates inside
  one OpenCode workspace.
- **`supervisor` (experimental, Linux-only, feature `supervision`):**
  A cron job checks progress and board vetoes over already-running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`. See [`supervision.md`](https://github.com/malemi/pa2s/blob/main/docs/supervision.md).

---

## 8. Commands, update, troubleshoot & uninstall

- **Full command reference:** see [`commands.md`](https://github.com/malemi/pa2s/blob/main/docs/commands.md) for every
  command, skill, role, and opt-in feature (`router`, `shortcuts`, `reread`,
  `scope-guard`, `verification-warnings`, `migrate`).
- **Update:** re-run `curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/get.sh | sh`
  (existing hooks stay active and refresh in place), then restart open clients.
- **Check memory health:** inside any Git repository, run:

```bash
python3 ~/.config/mrcall-ai-kit/recall status
```

Look under `Activation` (`'enabled': True`), check `todo` (for example Codex
`/hooks` trust), and inspect `hook_log` for recent errors. Full troubleshooting
lives in [`memory.md`](https://github.com/malemi/pa2s/blob/main/docs/memory.md).

- **Uninstall:** remove all kit-installed files and hook registrations (foreign
  configs and your local `recall` / `board` stores are preserved) with:

```bash
curl -fsSL https://raw.githubusercontent.com/malemi/pa2s/main/uninstall.sh | bash -s -- --yes
```

Replace `--yes` with `--dry-run` to preview what would be removed first.
