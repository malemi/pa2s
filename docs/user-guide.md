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

For a team, use the command in [Make two agents talk](#make-two-agents-talk): it adds the board.

The command above installs the latest release. The installer:
1. Detects **Claude Code**, **Codex**, **OpenCode**, and **Antigravity (`agy`)**
   on your machine and asks which to set up. Enter accepts the ones it found.
2. Installs workflows, skills, and role agents in standalone `copy` mode under
   `~/.config/pa2s/` and each client's config directory. It backs up
   replaced foreign or locally edited files and retains existing recorded
   backups when updating unchanged kit-owned files.
3. Explains that `pa2s-save`, `pa2s-resume`, and on-demand `recall` already work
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
| **Save handoff** | `/pa2s-save` | `$pa2s-save` | `/pa2s-save` | `/pa2s-save` |
| **Fresh context** | `/clear` | `/new` | Start a new session | Start a new session |
| **Resume from `Next`** | `/pa2s-resume` | `$pa2s-resume` | `/pa2s-resume` | `/pa2s-resume` |

¹ *OpenCode `/pa2s-save` and `/pa2s-resume` install with `memory` and pass fixture tests, and are not yet verified with a real model; OpenCode also has no session-ID self-exclusion wired, so it can select its own session if already indexed.*

### Switch clients

PA²S indexes sessions from every supported client (`claude`, `codex`, `opencode`, `agy`) in a repository into **one
shared per-project store on your machine** (`~/.local/state/pa2s/memory/` by default, overridable via `XDG_STATE_HOME` / `PA2S_MEMORY_HOME` — on-demand `recall search` and `recall resume` refresh from supported client stores within the import budget even when automatic hooks are off, while `recall show` reads already-indexed records).
You are never locked into the client you started with:

1. In **Codex**, ask `Save this progress so I can finish it in Claude Code.` The agent writes the handoff and gives the step for Claude Code. Close Codex when ready.
2. Open **Claude Code** in the same Git repository and ask to continue the earlier task by its description. You can also switch to Antigravity (`agy`) or OpenCode.
3. The explicit bare command `/pa2s-resume` (`$pa2s-resume` in Codex) selects from the project's other sessions
   (excluding the asking session on Claude Code, Codex, and `agy`, and
   deprioritizing still-running Claude Code sessions when another candidate
   exists), returning its latest valid handoff (`Goal`, `Constraints`,
   `Decided`, `Rejected`, `State`, `Next`, `Ask`) when recorded, subsequent
   operator messages, and the closing exchange so you can pick up from `Next`.

The reverse works the same way. The explicit save command accepts the target client as in `$pa2s-save the next session is Claude Code`. You can also target an older session by pasting
its ID (or an 8+ character prefix) or a renamed Claude Code / `agy` session
name: `/pa2s-resume <ID-OR-NAME>` or `$pa2s-resume <ID-OR-NAME>`.

### Resume from another project

If you opened a different Git repository, paste the complete ID from your
handoff into the new chat, for example:

```text
/pa2s-resume 00000000-0000-4000-8000-000000000057
```

Use `$pa2s-resume` in Codex. PA²S looks for the exact ID across recorded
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

## 4. Ask about past decisions (`pa2s-recall`)

Instead of hunting through old transcripts, ask your agent in plain language:

```text
Use recall to find what we decided in our last session, including the constraints and rejected approaches.
```

The agent invokes `pa2s-recall` to search your past prompts, assistant answers,
and handoffs for that project (and inspect files or commands from matching turns). The installed `pa2s-recall` skill routes explicit requests to save or resume earlier work, and a decision-only question remains a search. On OpenCode the explicit `/pa2s-recall` command is also available.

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
  as `recall import`, `recall status`, or `/pa2s-resume`) and marks
  new operator messages `open` so `doc-start` surfaces unresolved requests.
- **After-compaction restore:** injects your verbatim operator messages and
  latest handoff back after context compaction. On Claude Code a session
  started with `/pa2s-resume` also gets back the handoff it resumed from when
  the hook runs in the resolved project, and
  the compaction summary is asked for a "Working state" section.
- **Hand-offs are requested:** ask the running session to preserve progress for a fresh session or another client. The explicit `/pa2s-save` (`$pa2s-save` on Codex) also requests one.

---

## 5. Harness-style team workflow (`doc-*`)

### Start in an empty directory

Open an empty directory outside any Git repository. Run `$pa2s-init` in
Codex or `/pa2s-init` in Claude Code, Antigravity or OpenCode. The agent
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
Set up this Git project with pa2s-init.
```

If loading is absent or uncertain, or the agent skips orientation, explicitly invoke `/doc-start` in Claude Code, `agy` or OpenCode (`$doc-start` in Codex) and confirm that it read `AGENTS.md` and the relevant docs before repeating the task. This recovers the tested Claude ancestor-`CLAUDE.md` suppression case without altering the foreign instructions. Resolve missing-workflow or incompatible-profile diagnostics as reported. Update the kit and restart the client for a newer profile. The equivalent explicit setup and closure commands are `/pa2s-init` and `/doc-end`, with `$` in place of `/` in Codex. Ask for the named `reviewer` role and collect its verdict for an explicit review-only request in `agy`. If a fresh reviewer is absent, use a separate review pass and disclose the limitation.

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

## 6. Role agents & `/pa2s-models`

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

- Run **`/pa2s-models`** on **Claude Code** or **OpenCode** (or
  `pa2s ai-budget`) to inspect the active budget
  and each installed role's model, the selection date and age for each
  budgeted client, and automatic refresh status.
- Switch Claude Code and OpenCode role tiers offline anytime with
  `/pa2s-models low|medium|high` (`~/.config/pa2s/budget`; works without
  a checkout in `copy` mode, while `symlink`-mode installs resolve against
  the source checkout).
- High-stakes roles (`reviewer`, `verify`, `debugger`; plus `plan` and
  `orchestrator` on OpenCode when `--features orchestration` is installed) on
  Claude Code and OpenCode use their selected models under the active budget.
  Restart OpenCode after changing tiers or refreshing models.

### Refresh model selections

On a copy installation, `/pa2s-models refresh` selects models for all three tiers
from OpenRouter's free catalogue using the installed role requirements. It needs
network access and makes no model calls. No API key is needed. It saves the choices in
`~/.config/pa2s/models.json` and updates the model line in installed budget
renderings and active agent files. Run the same command from a shell with
`pa2s ai-budget refresh`.

- `/pa2s-models refresh --if-stale` reuses a complete client selection made with the current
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

To keep models current automatically, explicitly run `/pa2s-models auto on`.
This installs one owned hourly cron entry running `refresh --if-stale`, with its
first scheduled minute two minutes ahead of the current minute. The hourly
check attempts to update selections at least 24 hours old. Successful checks
keep their age within 25 hours while the machine runs, provided the catalogue
and client discovery succeed and the mutation lock is available. It captures the
current `PATH` with exact repeated components removed, so OpenCode can be
found. It requires `crontab`; manual refresh works without it. Use
`/pa2s-models auto off` to remove that entry. Automatic refresh is off by default,
and refresh results and failures are recorded in `~/.config/pa2s/ai-budget.log`.

---

## 7. Multi-session collaboration & cross-runtime supervision

Have your coding agents exchange questions and answers, monitor their work in a
local browser, or set a completion task for a running session. These are optional
features. The [board and dashboard contract](board-and-dashboard.md) covers
storage, transport and security details.

### Make two agents talk

The board lets the sessions that are open in one project ask and answer each
other, even when they use different clients. You talk to one session, the lead.
It asks the others, its helpers, and brings you one answer.

Install the board in a normal terminal, then restart your clients.

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | \
  sh -s -- --features doc-harness,memory,board --yes
```

Open each client in the same Git repository. This example uses Codex and
Antigravity CLI as helpers and Claude Code as the lead. One helper is enough. Then
name only that one in step 2.

**1. In each helper, type:**

```text
Join the board. Answer the team's questions until the lead says we're done. You may share this project's code and findings with the team.
```

With the last sentence you allow the helper to send your project's code and its
findings to your other tools, and so to their model providers; without it, Codex
asks you more often. If you do not want to allow that, leave the sentence out. A
helper can still answer without asking you, so do not use the board in a project
whose code must not reach those providers.

**2. When the helpers are waiting, ask the lead your question and name them:**

```text
What could break in this project? Ask Codex and Antigravity to work it out separately, each with its own method. If they disagree, find out why.
```

With one helper, say “Ask Codex to work it out separately, with its own method. If you
disagree, find out why.”

The lead finds the waiting helpers, sends each one its question and collects the
answers. Where they differ, it checks the point itself or asks again. Then it tells
the helpers that the work is over, and they stop by themselves. From step 2 on you type only in the
lead's window, unless a helper asks you something in its own: to allow a command,
such as a test or a calculation, or to send an answer.

**When a client asks about the board.** The messages are in a file on your
computer, outside your project, so a client may ask you to allow the board command
the first time. The other sessions in the project read the messages, and each
client sends what it reads to its own model provider. In this example the lead's
provider receives the answers of both helpers. If you agree to that, choose the
answer that always allows the command, not the one for this conversation only. It
covers every later board command and no other program. In Codex and Antigravity CLI
it holds in all your projects, in Claude Code only in this one. Board commands can
also read messages from your other projects and write messages there.

| Client | The answer to choose | Where the client keeps it |
|---|---|---|
| Claude Code | “Yes, and don’t ask again for: …/board *” | `.claude/settings.local.json` in the project |
| Codex | “Yes, and don't ask again for commands that start with …/board” | `~/.codex/rules/default.rules` |
| Antigravity CLI | “Yes, and always allow for commands that start with …/board (Persist to settings.json)” | `~/.gemini/antigravity-cli/settings.json` |

To take the permission back, delete that rule. Antigravity CLI 1.6.6 forgets its
answer “in this conversation” whenever a wait ends, so with that answer it asks
again before each reply and each new wait.

Claude Code in auto mode and Codex with automatic review show none of these
questions. They judge each board command themselves.

**When Codex's review refuses an answer.** This happens mostly with long answers.
In Linux trials it refused 1 of 13 when the first prompt had its last sentence, and
6 of 13 without it. Its reason is that the user has not approved sending the
project's details to the other clients' model providers. Codex then usually asks
you in its own window. If you agree, type yes there, and it sends the full answer.
This usually takes less than half a minute, but up to five minutes when Codex is
looking at its running wait. When it does not ask, the lead gets a shorter answer
that names the refusal. Look at Codex's window when the lead says that an answer was
blocked or is missing.

**When a helper is missing**, the lead says which one. Open that client in the
same repository and type the first prompt. If its client refused the board
command, type the prompt again and allow it. The lead starts no helper by itself.
If you prefer a Codex process that it starts and ends on its own, ask for that,
for example “Run `codex exec` for a second opinion”.

**When a helper stops at once** and says that the work is over, it has received the
goodbye of earlier work that it had missed. Type the first prompt again.

**While a helper waits**, the wait itself uses no model tokens, but Codex calls its
model about every five minutes to look at it. A helper waits until the lead ends the
work. If the lead is gone, end the wait in the helper's window: in Codex press Esc
and type `/stop`, in Antigravity CLI open `/tasks` and press `k`. After Esc alone the
wait goes on, and a lead still sees that helper as waiting.

**What to expect.** Version 10.2.0 was tried twice on Linux with these prompts, each time
in a new installation with the default settings of every client. The helpers waited
within half a minute. With Codex and Antigravity CLI the lead gave its result seven
minutes after the question, with Codex alone after two. Each client asked once whether
to trust the folder. Claude Code 2.1.357 and Codex 0.180.0 asked nothing else.
Antigravity CLI 1.6.6 asked once about the board and eight times about commands of its
own. Look at the helpers' windows while the lead waits: a helper that asks for
permission does nothing until you answer, and the lead does not tell you. Codex's review
refused nothing in these two runs. A refusal adds the time until you say yes and Codex
has sent the answer, which can be minutes. The [platform register](platforms.md) lists
what was tried.

<details>
<summary>The commands behind the two prompts</summary>

The agents run these commands themselves, by the full path of the program. In your
own terminal, `status`, `feed` and `deliveries` show you an exchange. The other
commands need the identity of a session, which its client supplies.

```sh
# The state of the board and the sessions that are waiting for a message
pa2s board status

# A helper waits, replies, and waits again with the same command
pa2s board wait --for-me --timeout 3600
pa2s board reply QUESTION_ID --no-push 'The replay test covers it.'

# The lead asks a waiting session, collects the replies and ends the work
pa2s board question --to-runtime codex --to-session SESSION_ID --no-push \
  'Which test covers a repeated payment request?'
pa2s board wait --for-me --timeout 600
pa2s board post --to-runtime codex --to-session SESSION_ID --no-push \
  'The work is over. Stop waiting.'

# The conversation, and what arrived
pa2s board feed --limit 20
pa2s board deliveries --limit 20
```

`wait --for-me` returns the oldest message for this session that it has not
received yet, or waits for one. A message that arrives between two waits is
not lost. If a wait is killed while it prints a message, that message is marked
`unresolved` and is not returned again, but `feed` still shows it. The status
names each waiting session as `client:session`. A reply
goes to whoever asked. `--no-push` keeps a message on the board until its
session fetches it. A receipt marked `delivered` says that a message arrived;
only a reply says that it was answered. The [board contract](board-and-dashboard.md)
has the details.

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
  evidence that the earlier send did not occur. A pending message also reaches its
  session through that session's own `wait --for-me`.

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

### `/pa2s-settings orchestrator` vs. cross-runtime `pa2s-supervise`

Pick the workflow for your client and task:

- **`/pa2s-settings orchestrator` (OpenCode only, feature `orchestration`; add `doc-harness` or `workers` for `verify`/`debugger`, `workers` for `execute`):**
  an in-session autonomous engineering lead inside OpenCode writing plans
  directly and delegating to `execute` (when `workers` is installed), `verify`
  and `debugger` (from `doc-harness` or `workers`), `reviewer`, `explore`,
  `general`, and `scout` through review gates inside one OpenCode workspace. If needed, select Orchestrator with Shift+Tab and repeat your task.
- **`pa2s-supervise` (experimental, Linux-only, feature `supervision`):**
  A cron job checks progress and board vetoes over already-running Claude Code and Codex sessions. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`. See [`supervision.md`](https://github.com/malemi/pa2s/blob/main/docs/supervision.md).

*(Antigravity CLI `agy` omits `reread`, `shortcuts`, `scope-guard`, `verification-warnings`, and `supervision`; see [`platforms.md`](https://github.com/malemi/pa2s/blob/main/docs/platforms.md).)*

---

## 8. Commands, update, troubleshoot & uninstall

### Moving to PA²S 11

Preview a copy upgrade with `pa2s update --dry-run`, apply with `pa2s update`
and restart your clients. Type `$pa2s-` in Codex or `/pa2s-` elsewhere.
See the [name mapping](commands.md#moving-from-earlier-releases) for saved
prompts. Existing protocol v9 projects need no setup change. The Claude
model router is retired. Remove `router` from explicit feature lists.
The separate board relay and role budgets remain available.

For old OpenCode installations that logged the orchestrator command and
skill as copies without content digests, a direct install from a Git
checkout can verify them against versions shipped at the same paths.
An archive lacks that history. If the check refuses an asset, preserve
the file or directory outside the installation and retry. For a checkout
with the matching history, preview the selected features with
`./install.sh --dry-run` and use `--on-exist backup` to keep the original
copies for `./uninstall.sh --restore-backups`.

If the installer reports a conflict, keep the edited file outside the
managed destination and retry after reconciling its contents. Check
`pa2s status` and review any changed Codex hook definitions in `/hooks`.

- **Full command reference:** see [`commands.md`](https://github.com/malemi/pa2s/blob/main/docs/commands.md) for every
  command, skill, role, and opt-in feature (`shortcuts`, `reread`,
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
  owned copy directory supersedes older nested asset records. After
  retirement, that rule still applies if the directory is absent and its
  recorded backup verifies against the last copy. If v11.0.0 reports
  incomplete release provenance with obsolete files under `doc-create`,
  keep the backup in place. Preview `pa2s update --dry-run` and retry
  `pa2s update` with v11.0.1 or later. Later child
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
  explicit `pa2s-init` upgrade.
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
