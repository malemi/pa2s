# PA²S User Guide

<!-- doc-scope:start -->
Scope: End-to-end user guide for installing PA²S, setting up project documentation, running the interactive tutorial, switching clients across sessions, managing and refreshing role budgets, using the shared board, local dashboard, cross-runtime supervision, and OpenCode orchestration, and troubleshooting or uninstalling.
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
to inspect your installation. If the short command is unavailable, inspect the installation with
`curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --maintenance status`.
The installer links the launcher into a safe,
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
- `--maintenance COMMAND [ARGS...]` — run an installed public maintenance command
  through the bootstrap when the local launcher is missing or too old.
  For example, `--maintenance dashboard status` performs the same operation as
  `pa2s dashboard status` without reinstalling.
- `--preserve-installed` — update the verified client and feature selections of an existing copy installation in the current layout, including older installations without the maintenance launcher. Combine with `--dry-run` to preview.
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

When a session gets long or you are wrapping up for the day, ask your agent:

```text
Save this progress so I can finish it in a fresh session.
```

Open a new context in the same repository when it confirms the handoff. Give the new agent an explicit request to continue the earlier task. For example:

```text
Continue the earlier report-export work; honor the decision we made.
```

Use your actual task description. When the request identifies earlier work, the agent inspects the recorded candidates, chooses the matching session and restores its actual handoff. It asks for a recognizable choice if the available evidence is ambiguous. A missing or incompletely imported record is reported as an evidence gap. Ordinary current-session continuation, file saving and new tasks do not request handoffs.

The explicit command route remains available:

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

1. In **Codex**, ask `Save this progress so I can finish it in Claude Code.` The agent writes the handoff and gives the step for Claude Code. Close Codex when ready.
2. Open **Claude Code** in the same Git repository and ask to continue the earlier task by its description. You can also switch to Antigravity (`agy`) or OpenCode.
3. The explicit bare command `/ai-resume` (`$ai-resume` in Codex) selects from the project's other sessions
   (excluding the asking session on Claude Code, Codex, and `agy`, and
   deprioritizing still-running Claude Code sessions when another candidate
   exists), returning its latest valid handoff (`Goal`, `Constraints`,
   `Decided`, `Rejected`, `State`, `Next`, `Ask`) when recorded, subsequent
   operator messages, and the closing exchange so you can pick up from `Next`.

The reverse works the same way. The explicit save command accepts the target client as in `$ai-new the next session is Claude Code`. You can also target an older session by pasting
its ID (or an 8+ character prefix) or a renamed Claude Code / `agy` session
name: `/ai-resume <ID-OR-NAME>` or `$ai-resume <ID-OR-NAME>`.

### Resume from another project

If you opened a different Git repository, paste the complete ID from your
handoff into the new chat, for example:

```text
/ai-resume 00000000-0000-4000-8000-000000000057
```

Use `$ai-resume` in Codex. PA²S looks for the exact ID across recorded
projects on this machine. If several match, choose the project and client
before the agent reads the handoff. Names, shorter prefixes, descriptions
and requests for the latest session stay in the current project.

The agent should name the project and follow its instructions there. A
terminal command cannot move the client itself. If the client lacks access,
open it in the reported project and repeat the command. If the session has
never been indexed, try again in the original repository. For terminal
diagnostics and explicit scope see the [command reference](commands.md#1-session-continuity--local-recall).

### Verified client transitions within one project

Controlled native TUI evidence covers Claude Code → Codex → Antigravity CLI → Codex → Claude Code transitions, including exact pending actions, constraints, a newer unrelated session and current-task boundaries. The reviewed Codex routing instructions pass both targeted resume retries; the earlier routing and permission-driver interruptions remain in the [execution evidence](execution-plans/2026-12-28-conversational-continuity-and-coordination.md). OpenCode's natural-language skill and explicit commands have installed/fixture evidence, with real-model handoff still unverified.

**Muse Code (`muse`)** loads the kit's skills, but the kit does not read its
sessions: a handoff written there is not saved, and `recall` does not find it. See
[`platforms.md`](https://github.com/malemi/pa2s/blob/main/docs/platforms.md).

---

## 4. Ask about past decisions (`recall`)

Instead of hunting through old transcripts, ask your agent in plain language:

```text
Use recall to find what we decided in our last session, including the constraints and rejected approaches.
```

The agent invokes `recall` to search your past prompts, assistant answers,
and handoffs for that project (and inspect files or commands from matching turns). The installed recall skill routes explicit requests to save or resume earlier work, and a decision-only question remains a search. On OpenCode the explicit `/recall` command is also available.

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
  started with `/ai-resume` also gets back the handoff it resumed from when
  the hook runs in the resolved project, and
  the compaction summary is asked for a "Working state" section.
- **Hand-offs are requested:** ask the running session to preserve progress for a fresh session or another client. The explicit `/ai-new` (`$ai-new` on Codex) also requests one.

---

## 5. Harness-style team workflow (`doc-*`)

### Start in an empty directory

Open an empty directory outside any Git repository. Run `$doc-create` in
Codex or `/doc-create` in Claude Code, Antigravity or OpenCode. The agent
offers the directory name as the project name. Accept it or choose a
different README title, then confirm that you want a local Git repository
and a first commit. Declining leaves the directory empty.

The script creates `main` and commits only `README.md`. The directory keeps
its name. No remote is created. The agent then sets up and checks the
documentation in the same request. The documentation files remain uncommitted.
For terminal prompts instead, see the [command reference](commands.md#start-in-an-empty-directory).

### Work in an existing repository

Once your Git repository has the v9 documentation harness and the client loads its managed root `AGENTS.md` instructions, give your agent an ordinary task. For example, in a project with an existing report command:

```text
Add a command that exports the current project's report as JSON. Make sure it works and finish the work.
```

State the result you need. The loaded instructions guide the agent to read the project state, classify the request and perform the appropriate checks. Model compliance still needs observation, and normal host permission prompts can occur.

**Setup and fallback:** inspect `pa2s status` in the project. Its mechanical status does not establish that the current client loaded the instructions. For an unmanaged repository, ask:

```text
Set up this Git project with doc-create.
```

If loading is absent or uncertain, or the agent skips orientation, explicitly invoke `/doc-start` in Claude Code, `agy` or OpenCode (`$doc-start` in Codex) and confirm that it read `AGENTS.md` and the relevant docs before repeating the task. This recovers the tested Claude ancestor-`CLAUDE.md` suppression case without altering the foreign instructions. Resolve missing-workflow or incompatible-profile diagnostics as reported. Update the kit and restart the client for a newer profile. The equivalent explicit setup and closure commands are `/doc-create` and `/doc-end`, with `$` in place of `/` in Codex. Ask for the named `reviewer` role and collect its verdict for an explicit review-only request in `agy`. If a fresh reviewer is absent, use a separate review pass and disclose the limitation.

### Verified ordinary request scopes

| Client and measured mode | Passing request scopes |
|---|---|
| Claude Code 2.1.357, Fable 5.2 medium, interactive auto | Substantial development (the JSON-export example above), including all applicable reviews and documentation closure. |
| Claude Code 2.1.357, Fable 5.2 medium, headless auto | Explanation only. |
| Codex 0.180.0, `gpt-6.2-sol` high, headless `danger-full-access`, approvals never | Brief-only, documentation-only and incompatible-profile refusal. The default workspace sandbox is outside these measured mutation results. |
| Antigravity CLI 1.6.4, `gemini-4-neon-high`, single-model interactive `accept-edits` | Fast-path variable rename, with one-time host permissions. The passing run exhausts its ten-generation test limit. Orchestrator/headless fast-path trials and the candidate review-only trial did not pass. |

OpenCode 2.5.0 has current installed-content and fixture evidence for this workflow. Its default role set lacks a dedicated `reviewer`. Use a separate review pass and disclose the limitation. Earlier native trials apply to their recorded versions. Renewed mutation trials use dormant memory hooks and establish no message settlement. See the [full runtime evidence](harness-runtime-support.md#ordinary-task-evidence), including failed attempts. These are configuration-specific observations, not a guarantee of automatic or unattended closure.

### How the workflow runs

- **Start work (`doc-start`):** loads `AGENTS.md`, `docs/README.md`,
  `docs/active-context.md`, runs `doc-check.py`, a script that checks links,
  metadata and structure, and surfaces open plans and open session requests.
- **Read-only, brief-only and review-only requests:** return the requested answer, artifact or verdict within scope.
- **Small fixes:** follow the fast path (implement, run one focused real check,
  state documentation impact), closing docs proportionately if affected.
- **Documentation-only changes:** run reconciliation, mechanical and semantic checks, and completion without a development review chain.
- **Substantial changes:** write a brief (`docs/briefs/YYYY-MM-DD-<slug>.md`) →
  fresh reviewer `APPROVED` → write an execution plan
  (`docs/execution-plans/YYYY-MM-DD-<slug>.md`) → fresh reviewer `APPROVED` →
  implement with milestone reviews → enter closure after milestone approval.
- **Close applicable work (`doc-end`):** updates `docs/active-context.md`, runs `doc-critic`,
  a model that compares the documents affected by the work with the code and
  reports what does not match, runs independent final review for
  substantial development (other applicable closures still run completion checks),
  retains exact approved versions and reports in private Git metadata, and advances the
  baseline after passing checks. When commits are authorized, commit content before the
  reviewed snapshot, check again immediately after finalization, then commit metadata alone.
  When `release` is configured and the operator has not withheld it, the
  workflow cuts a release on the release branch with no unrelated tracked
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
  `pa2s ai-budget`) to inspect the active budget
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
`pa2s ai-budget refresh`.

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

For several peers, start two receiving sessions in the same project and give each the first waiting prompt. Once both are waiting, talk only to your lead session:

```text
Ask our two waiting agents independently about the fixture questions, then give me their combined answers. Use the board only.
```

Give the lead your actual independent questions instead of fixture questions. It discovers ready waiters, addresses one question to each and gathers matching replies under a finite deadline. It reports separately which questions are saved, delivered and answered. A controlled headless Linux trial uses Claude Code as lead, Claude Code and Codex as the two peers, and one operator prompt after peer setup. It records two questions, two matching replies and four delivered receipts. The agents exchange no native pushes in this path.

<details>
<summary>Exact commands for the agent to run</summary>

These are the shell operations behind the two prompts. They run through the
respective agent's shell tool, which must be allowed to wait for the specified
timeout. The sender discovers the registered recipient instead of asking the
operator to copy IDs.

**1. In Codex, register and wait for a question.**

```sh
pa2s board active
pa2s board feed --limit 1
pa2s board presence register
pa2s board wait --for-me --kind question --since M --timeout 300 --progress
```

`M` is the newest sequence from `feed --limit 1`, or zero for an empty board.
Codex records the cursor before registering, so an addressed question arriving
before the wait starts is still eligible. Let the shell tool run for the full
timeout.

**2. In Claude Code, address the question to Codex.**

```sh
pa2s board active
pa2s board presence register
pa2s board --json presence list --runtime-filter codex --wait-kind question
pa2s board feed --limit 1
pa2s board question --to-runtime codex \
  --to-session CODEX_SESSION_ID --no-push "Which test covers retry idempotency?"
```

Choose a matching `board_wait_ready: true` receiver and replace `CODEX_SESSION_ID` with its ID. Save the newest feed sequence as `N` before sending any questions (zero for an empty board). Record each committed question's ID and sequence. After all sends, wait once on the lead identity using the original cursor:

```sh
pa2s board --json wait --for-me --kind reply --since N --timeout 300 --progress
```

This also finds a reply written before a later question or the first wait. Match `ref_id` against every saved question ID, ignore unrelated replies, and advance only to `last_sequence` with the time remaining under the original deadline. `deliveries --entry-id ENTRY_ID` confirms delivery when its state is `delivered`. A matching reply confirms an answer. The progress line is on stderr.

**3. In Codex, answer the question.**

```sh
pa2s board reply QUESTION_ENTRY_ID --no-push \
  "The integration test for a replayed payment request covers it."
```

Replace `QUESTION_ENTRY_ID` with the `bd-…` ID from the question Codex
received. The reply automatically addresses the original sender. Claude's wait
returns the reply, and both sessions can inspect the conversation:

```sh
pa2s board feed --limit 20
pa2s board deliveries --limit 20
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
Open the PA²S dashboard.
```

The agent checks credential-free status and returns the verified local URL if the dashboard is running. Existing browser sessions remain signed in. If the dashboard is stopped, run the exact start command it supplies in your own ordinary terminal:

```sh
pa2s dashboard start
```

Enter the displayed token directly in the local browser's login form. For a lost token, ask the agent for the recovery command and run it in your own terminal:

```sh
pa2s dashboard restart
```

Restart invalidates the old token and all existing browser sessions while keeping the same verified port, configuration and local data. Include the original `--dashboard-home` for a custom instance. Never send the token to the agent or run token-printing commands in the coding session. If the optional skill is missing for the selected client, add `dashboard` while retaining your other desired features and restart the client. The [dashboard contract](board-and-dashboard.md) covers Linux process identity, permissions and safe recovery.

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
  `pa2s supervision-runtime setup` to prepare it.
- If a sender is sandboxed or the target cannot currently accept native input,
  start the optional local relay from a regular terminal with the necessary
  access. It remains off until explicitly started and can use existing sessions:

  ```sh
  pa2s board router start --max-project-tokens 200000
  pa2s board router status
  pa2s board deliveries --limit 20
  pa2s board router stop
  ```

- Inspect the committed message with `board feed` and its receipt with
  `board deliveries` before retrying. `pending_relay` indicates deferred
  delivery. Reconcile `uncertain` through the existing authorized router.
  `unresolved` is terminal and requires inspection. Any subsequent send needs
  evidence that the earlier send did not occur. A waiting session can consume eligible
  pending entries using the appropriate `--since` cursor.

Native delivery can wake model work and incur its usual cost. Linux CLI wait
wakeup, router lifecycle and read-only native discovery are verified. In one
Linux exchange, a Codex session delivered an inline native push to another
Codex session and received a matching reply. Native pushes to other clients
and board waits on macOS remain unverified. See the [board
contract](board-and-dashboard.md)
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
- **Update a copy installation:** preview the update first, while your
  installation is still in use:

  ```sh
  pa2s update --dry-run
  ```

  The updater downloads the release bootstrap and preserves the verified
  installed client/feature groups, including different feature selections for
  different clients. It keeps active memory hooks active and dormant hooks
  dormant and retains the chosen optional features. Activating a dormant
  service requires a separate explicit action. Preview and apply report the
  current client and phase, with elapsed-time messages during slow installer
  steps. The preview reports planned dashboard suspension and restoration and
  public recovery commands for remaining apply preconditions. A verified running dashboard is
  stopped and restarted automatically, with its routing and original port.
  Finish active board waits and sends, stop the router if active, pause
  supervision writers, and resolve any unverified service status as reported.
  Close older coding sessions before applying:

  ```sh
  pa2s update
  ```

  The apply checks every selected group for required quiescence before
  writing installed assets and rechecks before each group's actual install.
  If a process interruption leaves a dashboard launcher transition pending
  and an older launcher cannot resolve the installed selections, run the
  preserving bootstrap below to resume the transition.
  A restored dashboard creates a fresh login token and expires old browser
  sessions. Follow the terminal login instructions or run `pa2s dashboard restart`
  in your own terminal if you need a new token.
  If a service starts during a multi-group update, a later group may refuse
  after earlier groups have committed. Resolve the condition, preview again
  and retry the preserving update. Already established dashboard clients
  remain recorded even when only some groups have published a receipt. Use
  `--ref REF` for a selected Git ref and `--yes` for non-interactive use.
  A failed download leaves the installation untouched. An inconclusive
  inventory, conflicting asset or unsupported target refuses the preserving
  update; follow the reported recovery instructions. A target that omits an
  owned asset prints a preview command with `--retire-asset PATH` (one option
  per asset). Review the preview before repeating it without `--dry-run`.
  Unchanged retired assets are backed up; resolve modified or foreign assets
  separately. Restart clients and any needed services after updating and
  review Codex `/hooks` when definitions change.
- **Update a symlink installation:** `pa2s update` prints the checkout and
  reinstall steps for the verified selections. It does not modify the source
  checkout. Resolve local changes, close affected clients and stop incompatible
  kit services before following the procedure. If the source or selections
  cannot be established, restore or confirm them before reinstalling in symlink
  mode.
- **First upgrade of an older copy installation:** if a launcher is missing
  or its earlier inventory cannot resolve the installed selections, use the
  latest bootstrap's preserving preview for the current `~/.config/pa2s/`
  layout:

  ```sh
  curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
    sh -s -- --preserve-installed --dry-run
  ```

  Review the retained groups, planned dashboard restart and any remaining apply
  preconditions. Use the printed public recovery instructions, which include
  a bootstrap maintenance command when the local launcher is too old. Close
  older coding sessions and run the same preserving bootstrap without `--dry-run`:

  ```sh
  curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
    sh -s -- --preserve-installed
  ```

  The latest bootstrap reads the existing ownership history, even if an
  earlier release did not write an installation receipt. A verified later
  owned copy directory supersedes older nested asset records. Later child
  records, actual ownership conflicts, historical backups and the raw
  manifest are preserved. For a legacy global dashboard installation, the
  inventory recognizes complete ordered installer feature blocks in the
  supported v9.26.0–v9.28.0 layouts. These include all-client board or memory
  blocks and `doc-harness` blocks with sufficient evidence of selected and
  omitted client assets. The layout fingerprints bind the reviewed release
  content and permission bits. Genuine bootstrap installations with
  `umask 002` and `022` exercise this proof. Additional reviewed variants
  derive from archive extraction and copying with `000`, `007`, `027`,
  `077` and selected filtered archive extractions. Other permission patterns,
  such as inherited set-group-ID bits on directories, can leave historical
  dashboard selection unresolved, including for a v9.29.0 partial-client
  receipt. Use the explicit dashboard recovery below in that case. Ordinary
  installed asset ownership and content checks still require the exact
  recorded identity. The inventory combines positively established
  dashboard clients across batches, verified receipt records and installed
  client-specific dashboard skills. For the earlier launcher-bearing
  development build `64b636b` between v9.28.0 and v9.29.0, it also recognizes
  the reviewed immediate closing, launcher and inventory writes followed by
  the receipt record. Their exact content and permission fingerprints must
  match, and the receipt's recorded digest must verify the selected clients,
  using the owned receipt or its historical publication evidence. Earlier
  unknown dashboard writes still require their own proof. That development
  build's dashboard installs with `scope-guard` or `shortcuts` can require
  explicit selection because the additional writes differ from this reviewed
  layout.

  The old manifest has no invocation ID.
  An abort exactly between complete feature blocks can leave history
  indistinguishable from a genuine complete run. The earlier receipt-bearing
  build has a similar limit if a run aborts just before receipt publication
  and a same-source rerun skips existing assets. Other partial, skipped,
  unrecognized or older unbounded dashboard writes can leave the selection
  unresolved unless every supported dashboard client is already positively
  established. A partial receipt does not erase the earlier proven choices.
  Keep the installation receipt and its manifest records. Removing both can
  leave the full historical selection genuinely ambiguous, even after the
  current client-specific dashboard skills are installed. In that case the
  inventory retains the positively proven clients and requests explicit
  recovery for the unresolved selection.

  If the preview reports an unresolved dashboard selection, confirm all
  intended dashboard clients (including those already established). Replace
  `CHOOSE_CLIENTS` with the actual comma-separated client list in the
  dashboard-only recovery preview:

  ```sh
  curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
    sh -s -- --clients CHOOSE_CLIENTS --features dashboard --yes --dry-run
  ```

  After checking the preview and quiescing affected services, repeat this
  explicit dashboard install without `--dry-run`, then retry the preserving
  preview. It records the confirmed selection when the installed assets are
  verified. For other ownership or receipt conflicts, resolve the reported
  problem and confirm the exact retained client/feature groups before using
  the explicit bootstrap. For example, an existing Codex installation with
  only the default features uses this preview:

  ```sh
  curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
    sh -s -- --clients codex --features doc-harness,memory --yes --dry-run
  ```

  Adapt both choices to what is installed. If clients have different features,
  use the actual selection for each group. Repeat without `--dry-run` after
  reviewing and resolving the preview, then restart clients. Preserve
  source-backed installations with their local checkout procedure above.
  Use `--verbose` for per-file installation details.
- **Upgrade predecessor layouts:** a bootstrap update moves the default predecessor configuration, state and kit-owned
  data roots to their corresponding `pa2s` directories. The migration retains
  installed features, client hooks and activation settings, budget, ownership
  records, backups and local data. An update of an existing PA²S installation
  also refreshes verified owned assets and registrations carrying predecessor
  identifiers, including retained optional features. Locally modified or
  foreign assets are preserved. Owned cron marker and assignment migration
  preserves the schedule.
  A preserving bootstrap refuses if predecessor roots remain or a migration
  journal is pending. For predecessor roots, preview the explicit bootstrap
  with `--clients RETAINED_CLIENTS --features RETAINED_FEATURES --yes --dry-run`,
  replacing both placeholders with the actual retained selections. Review and
  apply explicitly before retrying the preserving command. With a pending
  journal, rerun the original explicit bootstrap with its retained client and
  feature selections to recover that operation, then repeat the preserving
  preview.
  When moving predecessor directories, the migration also installs required
  dependencies of retained model-budget and supervision commands. On a partial
  update of the current PA²S layout, supervision's five related resolver and
  cron files refresh together after their ownership is verified. If a required
  companion is missing or changed when that refresh is needed, the installer preserves the retained
  supervision package and its cron, identifies the problem and can continue
  unrelated safe updates. This includes v9.24.0 installations missing the
  later `cron_lock.py`. Follow the [explicit supervision reinstall procedure](supervision.md#retained-supervision-updates)
  after resolving reported ownership conflicts. Explicit custom roots outside
  the moved trees retain their paths. Existing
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
  use the router stop command (`pa2s board router stop`) from a normal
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
  pa2s env-migrate --cron
  pa2s env-migrate --apply --cron
  eval "$(pa2s env-migrate --shell)"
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
