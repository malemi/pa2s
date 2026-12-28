# PA²S User Guide

<!-- doc-scope:start -->
Scope: End-to-end user guide for installing PA²S, running the interactive tutorial, switching clients across sessions, managing and refreshing role budgets, using the shared board, local dashboard, cross-runtime supervision, and OpenCode orchestration, and troubleshooting or uninstalling.
<!-- doc-scope:end -->

pa2s (Persistent Agents Across Sessions). This guide
walks from installation to daily workflows across **Claude Code**, **Codex**,
**Antigravity (`agy`)**, **OpenCode**, and **Muse Code (`muse`)**.

---

## 1. Install and setup

Run the bootstrap installer in a terminal on Linux or macOS. It needs bash 3.2 or
newer, Python 3.9 or newer (on macOS the Command Line Tools provide it), `tar`,
and `curl` or `wget`. It does not use `sudo`.

```bash
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh
```

This installs the latest release. The installer:
1. Detects **Claude Code**, **Codex**, **OpenCode**, and **Antigravity (`agy`)**
   on your machine and asks which to set up. Enter accepts the ones it found.
2. Installs workflows, skills, and role agents in standalone `copy` mode under
   `~/.config/pa2s/` and each client's config directory. It backs up
   replaced foreign or locally edited files and retains existing recorded
   backups when updating unchanged kit-owned files.
3. Explains that `ai-new`, `ai-resume`, and on-demand `recall` already work
   without hooks, and asks whether to turn the automatic hooks on. Enter leaves
   them off, and the installer prints the command that turns them on later.

Restart the installed clients. If you enabled Codex hooks, trust them in `/hooks`. Then open a Git project and [try the interactive tutorial](#2-interactive-tutorial-inside-your-agent). The options below add features.

Run `pa2s help` to discover the terminal maintenance commands or `pa2s status`
to inspect your installation. If the short command is unavailable, run
`~/.config/pa2s/pa2s status`. The installer links the launcher into a safe,
user-owned `~/.local/bin` already on PATH, without replacing an earlier or
foreign `pa2s` executable. To enable the short command, put a safe
`~/.local/bin` on PATH and reinstall with your chosen clients and features.
Resolve a conflicting executable explicitly before retrying.

### Common installer flags

Pass flags after `sh -s --`:

- `--clients claude,codex,agy` — install only selected clients (`claude`, `codex`, `agy`, `opencode`, `both`, or `all`).
- `--features LIST` — comma-separated features or `all` (default: `doc-harness,memory`; add `board`, `dashboard`, `workers`, and `supervision` for multi-client coordination, the `127.0.0.1` dashboard, OpenCode `execute` role, and cross-runtime supervision).
- `--activate-memory` / `--no-activate-memory` — enable or keep automatic hooks dormant without prompting (`--no-activate-memory` leaves already-active hooks enabled on re-install).
- `--yes` — non-interactive install (keeps hooks dormant on a fresh install unless `--activate-memory` is also set; preserves existing active hooks on re-install).
- `--dry-run` — downloads the kit to a temporary directory and runs its installer in report-only
  mode: it executes the downloaded code and writes nothing to your configuration.
- `--verbose` — list per-file installation details and verification output.
- `--ref REF` — install another tag or branch instead of the release that `get.sh` came with. `--ref main` is the development version. A ref older than `agy` support refuses `--clients agy`, and refuses to install `memory` over active `agy` hooks until you run `recall off agy`.

To install one exact version, download `get.sh` from that release:
`https://github.com/malemi/pa2s/releases/download/vX.Y.Z/get.sh`.

From a local Git clone, run `./install.sh --help` (adds `--mode symlink` for
developing the kit itself). After installing or updating, **restart any open
coding client** so it loads the new skills and commands.

If you enabled Codex hooks, open Codex once, run `/hooks`, and trust the PA²S
hooks so turn-end capture can execute.

---

## 2. Interactive tutorial inside your agent

You do not need to memorize flags before trying PA²S. Open **Claude Code**,
**Codex**, **Antigravity (`agy`)** or **OpenCode** and say:

```text
I want to do a pa2s tutorial
```

That triggers
[`pa2s-tutorial`](https://github.com/malemi/pa2s/blob/main/shared/skills/pa2s-tutorial/SKILL.md), adapts every
command prefix automatically to the client you are using, and walks you through
7 short, hands-on lessons (`Lesson 0` to `Lesson 6`) one step at a time.
**Muse Code (`muse`)** loads the skill too, but it has not been tried there. In
Muse the tutorial skips the handoff and `recall` lessons.

---

## 3. Save, resume, and switch clients

### Same-client handoff

When a session gets long or you are wrapping up for the day, save a handoff,
open a fresh context, and resume:

| Step | Claude Code | Codex | Antigravity (`agy`) | OpenCode¹ |
|---|---|---|---|---|
| **Save handoff** | `/ai-new` | `$ai-new` | `/ai-new` | `/ai-new` |
| **Fresh context** | `/clear` | `/new` | Start a new session | Start a new session |
| **Resume from `Next`** | `/ai-resume` | `$ai-resume` | `/ai-resume` | `/ai-resume` |

¹ *OpenCode `/ai-new` and `/ai-resume` install with `memory` and pass fixture tests, and are not yet verified with a real model; OpenCode also has no session-ID self-exclusion wired, so it can select its own session if already indexed.*

### Switch clients

PA²S indexes sessions from every supported client (`claude`, `codex`, `opencode`, `agy`) in a repository into **one
shared per-project store on your machine** (`~/.local/state/pa2s/memory/` by default, overridable via `XDG_STATE_HOME` / `PA2S_MEMORY_HOME` — on-demand `recall search` and `recall resume` refresh from supported client stores within the import budget even when automatic hooks are off, while `recall show` reads already-indexed records).
You are never locked into the client you started with:

1. In **Codex**, save your work with `$ai-new` and close Codex. If you say which client comes next,
   as in `$ai-new the next session is Claude Code`, the closing line gives the step for that client.
2. Open **Antigravity (`agy`)**, **Claude Code**, or **OpenCode** in the same Git
   repository and type `/ai-resume`.
3. Without arguments, your new client picks from the project's other sessions
   (excluding the asking session on Claude Code, Codex, and `agy`, and
   deprioritizing still-running Claude Code sessions when another candidate
   exists), returning its latest valid handoff (`Goal`, `Constraints`,
   `Decided`, `Rejected`, `State`, `Next`, `Ask`) when recorded, subsequent
   operator messages, and the closing exchange so you can pick up from `Next`.

The reverse works the same way (`/ai-new` in `agy`, Claude Code, or OpenCode →
close → `$ai-resume` in Codex). You can also target an older session by pasting
its ID (or an 8+ character prefix) or a renamed Claude Code / `agy` session
name: `/ai-resume <ID-OR-NAME>` or `$ai-resume <ID-OR-NAME>`.

**Muse Code (`muse`)** loads the kit's skills, but the kit does not read its
sessions: a handoff written there is not saved, and `recall` does not find it. See
[`platforms.md`](https://github.com/malemi/pa2s/blob/main/docs/platforms.md).

---

## 4. Ask about past decisions (`recall`)

Instead of hunting through old transcripts, ask your agent in plain language:

```text
Use recall to find what we decided in our last session, including the constraints and rejected approaches.
```

The agent invokes `recall` (a skill on Claude Code and `agy`, `/recall` on
OpenCode, `$recall` on Codex) to search your past prompts, assistant answers,
and handoffs for that project (and inspect files or commands from matching turns).

### What stays local vs. what goes in Git

- **Private on your machine:** session transcripts, the `recall` SQLite store,
  and the local `board` stay outside the repository by default (`~/.local/state/pa2s/`;
  explicit overrides such as `PA2S_MEMORY_HOME` or `PA2S_BOARD_HOME`
  change those paths) and are never committed or pushed. What your agent reads
  from them goes to its model, like the rest of the session. A key pasted into a
  session is stored with it ([limits](https://github.com/malemi/pa2s/blob/main/docs/memory.md#limits)).
- **Shared in Git:** briefs, execution plans, and `docs/active-context.md` live
  under `docs/` so teammates receive reviewed project context on `git pull`.

### What automatic memory hooks add

Ask your agent to enable the automatic PA²S memory hooks for the clients you use. Then trust the Codex definitions in `/hooks` if applicable. [Memory activation reference](memory.md).

- **Turn-end capture:** keeps the local store updated continuously (in repos
  with `docs/.doc-profile`, hooks initialize it on first event; in Git repos
  without `docs/.doc-profile`, initialize it first with an explicit command such
  as `recall import`, `recall status`, or `/ai-resume`) and marks
  new operator messages `open` so `doc-start` surfaces unresolved requests.
- **After-compaction restore:** injects your verbatim operator messages and
  latest handoff back after context compaction. On Claude Code a session
  started with `/ai-resume` also gets back the handoff it resumed from, and
  the compaction summary is asked for a "Working state" section.
- **Hand-offs are manual:** nothing asks a session for one on its own; run
  `/ai-new` (`$ai-new` on Codex) whenever you want one written.

---

## 5. Harness-style team workflow (`doc-*`)

Coding agents lose reliability when `docs/` goes stale or edits start without alignment. With PA²S every new session, and every teammate on `git pull`, starts from `AGENTS.md` and `docs/active-context.md`, and the documents are checked when work closes.

To give a repository durable project memory and review gates, ask your agent in the project:

```text
Set up this Git project with doc-create.
```

For subsequent work, include this in the task request:

```text
Use doc-start before working on my task, follow the project’s review workflow, and run doc-end when finished.
```

The equivalent explicit commands are `/doc-create`, `/doc-start`, and `/doc-end` in Claude Code, `agy`, and OpenCode, with `$` in place of `/` in Codex. The workflow:

- **Start work (`doc-start`):** loads `AGENTS.md`, `docs/README.md`,
  `docs/active-context.md`, runs `doc-check.py`, a script that checks links,
  metadata and structure, and surfaces open plans and open session requests.
- **Small fixes:** follow the fast path (implement, run one focused real check,
  state documentation impact).
- **Substantial changes:** write a brief (`docs/briefs/YYYY-MM-DD-<slug>.md`) →
  fresh reviewer `APPROVED` → write an execution plan
  (`docs/execution-plans/YYYY-MM-DD-<slug>.md`) → fresh reviewer `APPROVED` →
  implement with milestone reviews → close.
- **Close work (`doc-end`):** updates `docs/active-context.md`, runs `doc-critic`,
  a model that compares the documents affected by the work with the code and
  reports what does not match, runs independent final review for
  substantial development (other applicable closures still run completion checks),
  advances the documentation baseline, and — when `release` is configured and
  not withheld — cuts a release on the release branch with no unrelated tracked
  changes if `Unreleased` is non-empty (or retries the newest pending version,
  including incomplete kit publication even when `Unreleased` is empty; see
  [`documentation-harness.md`](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md)).

---

## 6. Role agents & `/ai-budget`

Ask your agent for an independent specialist when you need one. For example, paste this next to the plan you want reviewed:

```text
Ask an independent reviewer to check this plan against my requirements. Tell me the verdict and any issues.
```

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex and Antigravity CLI (`agy`) also include `plan` and inherit the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

- `execute` — implements already-decided work cleanly (`satisfice` policy).
- `debugger` — traces failing data function by function to the first divergence without editing product code (`maximise`).
- `verify` — checks runtime truth independently (`maximise`).
- `plan` — builds a milestone plan from an approved brief, read-only (`maximise`).
- `reviewer` — runs lifecycle gates (`brief`, `plan`, milestones, final review) (`maximise`).

### Offline budget tiers & session-model inheritance

One canonical role policy (`shared/roles/requirements.json`) governs model
choices for **Claude Code** and **OpenCode** across three budget tiers
(`low`, `medium` default, `high`). Each tier's role files are installed under
`~/.config/pa2s/agents/` with the release's pre-resolved model choices
(`shared/roles/models.json`).
**Codex** (`~/.codex/agents/*.toml`) and **Antigravity (`agy`)**
(`~/.gemini/config/agents/*.md`) roles inherit your active session model:

- Run **`/ai-budget`** on **Claude Code** or **OpenCode** (or
  `python3 ~/.config/pa2s/ai-budget.py`) to inspect the active budget
  and each installed role's model, the selection date and age for each
  budgeted client, and automatic refresh status.
- Switch Claude Code and OpenCode role tiers offline anytime with
  `/ai-budget low|medium|high` (`~/.config/pa2s/budget`; works without
  a checkout in `copy` mode, while `symlink`-mode installs resolve against
  the source checkout).
- High-stakes roles (`reviewer`, `verify`, `debugger`; plus `plan` and
  `orchestrator` on OpenCode when `--features orchestration` is installed) on
  Claude Code and OpenCode use their selected models under the active budget.
  Restart OpenCode after changing tiers or refreshing models.

### Refresh model selections

On a copy installation, `/ai-budget refresh` selects models for all three tiers
from OpenRouter's free catalogue using the installed role requirements. It needs
network access and makes no model calls. No API key is needed. It saves the choices in
`~/.config/pa2s/models.json` and updates the model line in installed budget
renderings and active agent files. Run the same command from a shell with
`python3 ~/.config/pa2s/ai-budget.py refresh`.

- `/ai-budget refresh --if-stale` reuses a complete client selection made with the current
  requirements less than 24 hours ago (and a verified OpenCode route listing
  for OpenCode), and applies it to the installed files.
  This also restores cached choices after a kit update installs shipped
  renderings. Otherwise it attempts to refresh that client.
- If `opencode models` is unavailable or fails, the previous OpenCode selection
  and its date are retained while Claude Code can refresh. A failed catalogue
  download, malformed answer or missing eligible model refuses the new
  selection before changing agent files. Tier switches work offline.
- Refresh and tier switches check file digests against the installation manifest
  and leave locally edited role files alone. Updated owned files retain their
  recorded backup references. A tier switch refuses to proceed if an owned
  agent's required rendering is missing or has been edited.
- Symlink installations refuse installed refresh and automatic refresh. From
  their source checkout, run `python3 shared/scripts/resolve-models.py --apply`
  and `python3 shared/scripts/build-agents.py` to regenerate the source agents.

To keep models current automatically, explicitly run `/ai-budget auto on`.
This installs one owned hourly cron entry running `refresh --if-stale`, with its
first scheduled minute two minutes ahead of the current minute. The hourly
check attempts to update selections at least 24 hours old. Successful checks
keep their age within 25 hours while the machine runs, provided the catalogue
and client discovery succeed and the mutation lock is available. It captures the
current `PATH` with exact repeated components removed, so OpenCode can be
found. It requires `crontab`; manual refresh works without it. Use
`/ai-budget auto off` to remove that entry. Automatic refresh is off by default,
and refresh results and failures are recorded in `~/.config/pa2s/ai-budget.log`.

---

## 7. Multi-session collaboration & cross-runtime supervision

Have your coding agents exchange questions and answers, monitor their work in a
local browser, or set a completion task for a running session. These are optional
features. The [board and dashboard contract](board-and-dashboard.md) covers
storage, transport and security details.

### Make two agents talk

The board lets two running sessions in the same project exchange questions and
answers even when they use different clients. Try it without the dashboard,
supervisor, relay or native client messaging first.

Install the board in a normal terminal, then restart your clients.

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board --yes
```

Open Codex and Claude Code in the same Git repository.

**1. In Codex, paste this into its chat:**

```text
Use the board skill. Register this session, then wait up to five minutes for a question addressed to you. Investigate it and reply on the board without native push.
```

**2. Once Codex is registered and waiting, paste this into Claude Code:**

```text
Use the board skill. Find the registered Codex session in this project, ask it which test covers retry handling, and wait for its reply. Use the board only, without native push. Show me the answer.
```

Codex investigates and replies. Claude gives you the answer and can show its
delivery receipt. The agents handle the session IDs, question ID and wait cursor.
If several registered Codex sessions match, choose which one to ask. Waiting
uses no model tokens while the shell command is blocked. Investigation and
answer generation use your usual model. These exact prompts completed a
board-only exchange in a disposable project through real Codex 0.180.0 and
Claude Code 2.1.357 headless sessions on Linux, with both delivery receipts.
The interactive TUI was not separately exercised.

<details>
<summary>Exact commands for the agent to run</summary>

These are the shell operations behind the two prompts. They run through the
respective agent's shell tool, which must be allowed to wait for the specified
timeout. The sender discovers the registered recipient instead of asking the
operator to copy IDs.

**1. In Codex, register and wait for a question.**

```sh
python3 ~/.config/pa2s/board feed --limit 1
python3 ~/.config/pa2s/board presence register
python3 ~/.config/pa2s/board wait --for-me --kind question --since M --timeout 300
```

`M` is the newest sequence from the first command, or zero for an empty board.
Codex records the cursor before registering, so an addressed question arriving
before the wait starts is still eligible. Let the shell tool run for the full
timeout.

**2. In Claude Code, address the question to Codex.**

```sh
python3 ~/.config/pa2s/board presence register
python3 ~/.config/pa2s/board presence list --runtime-filter codex
python3 ~/.config/pa2s/board question --to-runtime codex \
  --to-session CODEX_SESSION_ID --no-push "Which test covers retry idempotency?"
```

Replace `CODEX_SESSION_ID` with the actual ID from the Codex registration.
Note the numeric sequence (shown as `#N`) and entry ID (shown as `bd-…`) of
the question. To wait for the answer, replace `N` with that sequence:

```sh
python3 ~/.config/pa2s/board wait --for-me --kind reply --since N --timeout 300
```

Using that cursor also finds a reply written before Claude starts waiting.
Verify that the reply references the question ID and continue within the
original time limit if a different reply arrives first.

**3. In Codex, answer the question.**

```sh
python3 ~/.config/pa2s/board reply QUESTION_ENTRY_ID --no-push \
  "The integration test for a replayed payment request covers it."
```

Replace `QUESTION_ENTRY_ID` with the `bd-…` ID from the question Codex
received. The reply automatically addresses the original sender. Claude's wait
returns the reply, and both sessions can inspect the conversation:

```sh
python3 ~/.config/pa2s/board feed --limit 20
python3 ~/.config/pa2s/board deliveries --limit 20
```

`--no-push` keeps these writes on the local board. Waiting sessions consume the
messages and record receipts.

</details>

### See activity in your browser

Install `dashboard` with the board if you want to see handoffs, messages and
recorded supervision tasks together. The dashboard is local to your machine,
Linux-only and dormant until started.

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board,dashboard --yes
```

Restart your client and paste into its chat:

```text
Start the local PA²S dashboard and tell me how to sign in.
```

Open the printed local URL and sign in with the startup token. When finished,
ask the agent to stop the dashboard. If the client restricts local background
processes, run the dashboard in your regular terminal. Startup syntax and
other details are in the [dashboard contract](board-and-dashboard.md).

### Deliver to receptive sessions automatically

Omit `--no-push` on addressed messages to allow automatic delivery. A matching
waiter takes priority. Otherwise the board tries native input to a receptive
Claude Code, Codex, OpenCode or `agy` session, or queues for the optional router
if running. Muse Code pulls messages from the board.

- Use `--to-runtime codex --to-session ID` to choose a particular session.
  A runtime-only address such as `--to-runtime codex` requires a single
  eligible target. Inspect presence and choose the ID when multiple sessions
  are eligible. Use `--max-hops 4 --max-tokens 50000` on a question to bound
  its push chain and native target spend. The spend guard refuses native
  delivery when the necessary usage readings are unavailable.
- The board detects the session's identity from its client environment.
  If the environment lacks an ID, pass `--runtime` and `--session-id`
  with the actual session identity before the subcommand. Register from an
  `agy` session to capture its private endpoint. Codex native push requires
  supervision's private transport environment (`websockets==16.1`).
  Installing the optional `supervision` feature provides
  `python3 ~/.config/pa2s/supervision/runtime.py setup` to prepare it.
- If a sender is sandboxed or the target cannot currently accept native input,
  start the optional local relay from a regular terminal with the necessary
  access. It remains off until explicitly started and can use existing sessions:

  ```sh
  python3 ~/.config/pa2s/board router start --max-project-tokens 200000
  python3 ~/.config/pa2s/board router status
  python3 ~/.config/pa2s/board deliveries --limit 20
  python3 ~/.config/pa2s/board router stop
  ```

- Inspect the committed message with `board feed` and its receipt with
  `board deliveries` before retrying. `pending_relay` indicates deferred
  delivery. `uncertain` or `unresolved` requires reconciliation or
  inspection before another send. A waiting session can consume eligible
  pending entries using the appropriate `--since` cursor.

Native delivery can wake model work and incur its usual cost. Linux CLI wait
wakeup, router lifecycle and read-only native discovery are verified;
live writes to external client daemons and macOS watcher execution have
simulated coverage only. See the [board contract](board-and-dashboard.md)
for transport prerequisites, delivery guards and receipt states.

### Supervise an already-running session

On Linux, optionally install `supervision` alongside the board and dashboard
for Claude Code and Codex:

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --clients claude,codex --features doc-harness,memory,board,dashboard,supervision --yes
```

Restart both clients. Start a task in one session, then ask a separate Claude
Code or Codex session to supervise it. For example:

```text
Use supervisor to follow my already-running Codex session fixing retry handling, with a ceiling of 50,000 tokens. Success means a verified fix and passing replay test. Show the authority preview before starting.
```

Adapt the target, task, acceptance criteria and token limit to your work. The
supervisor discovers the running session and checks the authority and spend
configuration before creating the task. This feature is experimental. See
[supervision](supervision.md) for setup, target selection, runtime prerequisites
and verified limits.

### `/orchestrator` vs. cross-runtime `supervisor`

Pick the workflow for your client and task:

- **`/orchestrator` (OpenCode only, feature `orchestration`; add `doc-harness` or `workers` for `verify`/`debugger`, `workers` for `execute`):**
  an in-session autonomous engineering lead inside OpenCode writing plans
  directly and delegating to `execute` (when `workers` is installed), `verify`
  and `debugger` (from `doc-harness` or `workers`), `reviewer`, `explore`,
  `general`, and `scout` through review gates inside one OpenCode workspace.
- **`supervisor` (experimental, Linux-only, feature `supervision`):**
  A cron job checks progress and board vetoes over already-running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`. See [`supervision.md`](https://github.com/malemi/pa2s/blob/main/docs/supervision.md).

*(Antigravity CLI `agy` omits `reread`, `shortcuts`, `scope-guard`, `verification-warnings`, and `supervision`; see [`platforms.md`](https://github.com/malemi/pa2s/blob/main/docs/platforms.md).)*

---

## 8. Commands, update, troubleshoot & uninstall

- **Full command reference:** see [`commands.md`](https://github.com/malemi/pa2s/blob/main/docs/commands.md) for every
  command, skill, role, and opt-in feature (`router`, `shortcuts`, `reread`,
  `scope-guard`, `verification-warnings`, `migrate`).
- **Inspect:** use `pa2s status` from any directory. It reports the locally
  established release or source revision, installation mode and selections,
  memory registration, board and dashboard availability, and mechanical
  project/documentation health when applicable. It works offline and does not
  open session databases, import transcripts, start services or change settings.
  A mixed or unknown version is a genuine lack of verified release provenance.
  An unavailable reading stays unknown. A stored Codex trust entry does not
  establish that it matches the current hook definition; review `/hooks` in Codex.
  `pa2s status --json` provides the same safe observations in structured form.
  `pa2s --version` reports the same locally established version.
- **Update a copy installation:** close older coding sessions and quiesce
  incompatible running board router, wait commands, dashboard or supervision
  writers. Preview, then apply:

  ```sh
  pa2s update --dry-run
  pa2s update
  ```

  The updater downloads the release bootstrap and preserves the verified
  installed client/feature groups, including different feature selections for
  different clients. It keeps existing activation settings and does not add
  new client or feature selections merely because they are defaults. Use
  `--ref REF` for a selected Git ref and `--yes` for non-interactive use.
  A failed download leaves the installation untouched. An inconclusive
  inventory, conflicting asset or unsupported target refuses the preserving
  update; follow the reported recovery instructions. A target that omits an
  owned asset prints a preview command with `--retire-asset PATH` (one option
  per asset). Review the preview before repeating it without `--dry-run`.
  Unchanged retired assets are backed up; resolve modified or foreign assets
  separately. Restart clients after updating and review Codex `/hooks` when
  definitions change.
- **Update a symlink installation:** `pa2s update` prints the checkout and
  reinstall steps for the verified selections. It does not modify the source
  checkout. Resolve local changes, close affected clients and stop incompatible
  kit services before following the procedure. If the source or selections
  cannot be established, restore or confirm them before reinstalling in symlink
  mode.
- **First upgrade from an installation without `pa2s`:** use the bootstrap
  with your actual retained clients and features. For example, an existing
  Codex installation with only the default features uses:

  ```sh
  curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
    sh -s -- --clients codex --features doc-harness,memory --yes
  ```

  Adapt both choices to what is installed. If different clients have different
  features, run the explicit selection for each group. Preserve source-backed
  installations with their local checkout procedure above. Restart clients
  afterward. The current bootstrap also accepts `--preserve-installed` for
  verified copy selections; if it refuses, resolve the reported ambiguity
  before using explicit selections. For a first installation or update preview
  through the bootstrap, `--dry-run` lists changes and `--verbose` gives the
  per-file output.
- **Upgrade predecessor layouts:** a bootstrap update moves the default predecessor configuration, state and kit-owned
  data roots to their corresponding `pa2s` directories. The migration retains
  installed features, client hooks and activation settings, budget, ownership
  records, backups and local data. An update of an existing PA²S installation
  also refreshes verified owned assets and registrations carrying predecessor
  identifiers, including retained optional features. Locally modified or
  foreign assets are preserved. Owned cron marker and assignment migration
  preserves the schedule.
  It also installs new dependencies of retained model-budget and supervision
  commands when those features are omitted from the update selection. Explicit
  custom roots outside the moved trees retain their paths. Existing
  disjoint data-root entries merge. Conflicting roots, busy writers and
  unsupported archived sidecars produce a diagnostic and preserve the data;
  retry the installer after resolving the reported condition. An interrupted
  migration rolls back before the durable publication boundary or resumes
  forward afterward. The old roots are removed on success, without
  compatibility symlinks.
  The downloaded copy-mode bootstrap also upgrades legacy symlink installations:
  verified source-backed kit assets become standalone copies, including those
  of retained features omitted from the update selection. Their source checkout
  is preserved. To retain symlink-mode assets instead, update a persistent Git
  checkout and run `./install.sh --mode symlink` with the desired client and
  feature choices. The bootstrap refuses legacy-layout refs while the PA²S
  installation is present.
  Before updating a running reactive board installation, let in-flight pushes
  finish, ask an agent to stop the router and end outstanding board waits, or
  use the router stop command (`~/.config/pa2s/board router stop`) from a normal
  terminal. The next writer upgrades the router database from schema 1 to 2.
  Restart the router with its usual options when needed.
  Session workflows report a bootstrap recovery command when a kit helper is missing
  or too old. Select the needed feature along with your retained selections,
  restart the client and retry. A
  repository with an older supported documentation profile still requires an
  explicit `doc-create` upgrade.
  Repositories still carrying the old v9 managed block can be upgraded with the
  [document migration helper](documentation-harness.md#profile-and-version-handshake).
- **Migrate environment overrides:** use the canonical `PA2S_*` names for
  configuration overrides. A nonempty canonical value takes precedence over
  a recognized predecessor alias. The installed utility can preview and
  migrate your shell profiles and verified kit cron assignments:

  ```sh
  python3 ~/.config/pa2s/env-migrate.py --cron
  python3 ~/.config/pa2s/env-migrate.py --apply --cron
  eval "$(python3 ~/.config/pa2s/env-migrate.py --shell)"
  ```

  Pass explicit shell file paths to select other profiles. The utility reports
  name conflicts or ambiguous shell references (including legacy names in
  Bash array subscripts) before writes and never displays values. Review a
  refused profile manually. The cron option
  covers verified kit-owned commands, preserving their schedule and other
  lines. The shell command retains the legacy HOME alias for custom kit roots;
  file migration leaves predecessor HOME definitions by default. If you use
  a custom kit root, define `PA2S_HOME` persistently to that path before
  restarting updated clients. Keep the predecessor HOME alias temporarily for
  older repository instructions. Update those blocks using the document
  migration helper, then remove the redundant predecessor definition. Use
  `--include-home` when only the predecessor definition exists in the selected
  profile; the utility refuses profiles that define both names.
- **Check memory health:** in your coding session, ask:

```text
Check PA²S memory health and tell me if any action is needed.
```

The agent can inspect `pa2s status` for a read-only summary, including activation,
Codex `/hooks` actions and recent hook errors. For detailed recording history,
use `recall status` in a Git project; it can initialize the project store and
import sessions. On Python older than 3.11 the trust record is unavailable.
Full troubleshooting lives in [memory.md](memory.md).

- **Uninstall:** remove unchanged kit-installed files and kit hook
  registrations (locally modified files, foreign configs, and your local `recall`
  and `board` stores are preserved) with:

```bash
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/uninstall.sh | bash -s -- --yes
```

Replace `--yes` with `--dry-run` to preview what would be removed first.
The uninstaller removes the unchanged kit-owned maintenance launcher and PATH
link with the other owned assets, preserving foreign commands.
