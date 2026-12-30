<!-- Source for /ai-tutorial. One section per CAPABILITY, not per file, across
     the four runtimes.

     Each section is tagged with the installed artifact that proves the
     capability is present. `ai-tutorial.sh` prints only the sections whose
     proof it finds on disk, so a reader is never taught something they do not
     have. `tests/test_tutorial_covers_features.sh` fails when the kit ships a
     command with no section here, which is what stops this file rotting. -->

<!-- capability: doc-harness | proof: commands/doc-start.md | covers: doc-start doc-create doc-end doc-critic -->
## The documentation harness

Keeps a repository's documentation current across sessions. With the v9 harness
set up and the client loading its managed root `AGENTS.md`, state your actual
task. For example:

```text
Add a command that exports the current project's report as JSON. Make sure it works and finish the work.
```

The full substantial example passed on Claude Code 2.1.357, Fable 5.2 medium,
interactive auto. Codex and Antigravity have separately measured limited scopes
([runtime evidence](https://github.com/malemi/pa2s/blob/main/docs/harness-runtime-support.md#ordinary-task-evidence)).

For an unmanaged repository, ask “Set up this Git project with doc-create.”
Inspect setup with `pa2s status`. If loading is uncertain or orientation was
omitted, explicitly invoke `doc-start`, confirm loaded instructions, then ask for
your task. The explicit entries are `/doc-create`, `/doc-start`, `/doc-end` in
Claude Code, Antigravity and OpenCode. In Codex use `$doc-create`, `$doc-start`
and `$doc-end`. Follow the reported recovery for a missing workflow or incompatible
profile before work. `doc-start` reports mechanical integrity, working-tree
state, and drift. `doc-end` reconciles applicable docs, runs `doc-critic`,
retains gate evidence, and advances the baseline after passing checks.

Reach for it when you are about to do real work in a repository you will come
back to. The pay-off is not the writing; it is that six weeks later nobody has
to reconstruct why something is the way it is.

The v9 instruction entry is the managed block in root `AGENTS.md`; detailed
procedures remain in the workflows. The lead loads routing and relevant docs
before source investigation. Limited explanation, brief, and review requests
stay limited. Fast-path edits state documentation impact; documentation-only
edits run reconciliation, mechanical verification, the explicit critic, and a
living-context shape check. Substantial development provides these results to
final review before advancing the baseline.

The mechanical half is `doc-check.py`, including a compact `--startup --json`
result. It checks structure and state, never semantic truth. `doc-migrate.py`
provides inspect, dry-run, apply, and saved-transaction rollback. `doc-create`
uses that helper for an explicit upgrade and preserves project prose. Layout
migration needs no compatibility report; an explicitly supplied report must
validate. Customized CLAUDE files lead to a preservation proposal and exact-file
adoption consent, with original bytes retained for rollback. Installed commands
alone do not prove client compliance, and a
client can still bypass the instruction-based lifecycle.

<!-- capability: ai-update-features | proof: skills/ai-update-features/SKILL.md | covers: ai-update-features -->
## `ai-update-features` — maintain a customer-facing feature catalog

Creates or refreshes a customer-facing feature catalog (`docs/features.md` by
default, plus its sibling state file) from one or more local Git repositories,
verifying user-facing benefits, availability, and announcement candidates
incrementally without fetching, committing, or editing product code.

Reach for it when communications or product teams need an evidence-backed
feature catalog updated from local Git history. Installed by `doc-harness` on
all four runtimes (Claude Code, Codex, OpenCode, and Antigravity CLI).

<!-- capability: ai-help | proof: commands/ai-help.md | covers: ai-help ai-tutorial pa2s-tutorial -->
## `ai-help` — what you actually have

Ask your agent “What PA²S skills are installed?” It can list the commands,
skills and agents for your current runtime from disk. For explicit syntax, invoke `/ai-help`
(`/ai-help all` for every runtime) on Claude Code and OpenCode, or run
`~/.config/pa2s/ai-help.sh` (`ai-help.sh all`) on Codex and Antigravity
CLI (with `~/.config/pa2s/ai-tutorial.sh` for printed capability notes).
For a guided, step-by-step hands-on walkthrough across any client, ask your
agent *"I want to do a pa2s tutorial"* to invoke the `pa2s-tutorial` skill.

In a terminal, `pa2s help` discovers maintenance commands. `pa2s status`
reports local installation, hook and project health without creating a store
or importing sessions. If the short command is unavailable, use
`~/.config/pa2s/pa2s status`. The discovery and tutorial helpers support
`-h` and `--help` for their own syntax.

Reach for it when you cannot remember whether something is installed here or on
the other machine, or after an install, to see what landed. It reports the
Claude router's persistent flag and registration state. When the re-read hook
script is installed, it also reports that guard's persistent flag and
registration state. This does not prove a hook executed in the client.

<!-- capability: sc | proof: commands/sc.md | covers: sc -->
## `sc` — a re-read pass over one answer

Reach for it when an answer needs a deliberate check against the installed
checklist: an explanation, a design decision, or a short answer where wording
matters. The checklist is `~/.config/pa2s/reread-checklist.md` and you
can edit it.

On Claude Code, `/sc <question>` arms a Stop hook. For an answer of at least
`SC_MIN_CHARS` characters (500 by default), the runtime hands the finished
answer back once with the checklist before delivery. A shorter answer skips
the pass and spends the one-shot arming. `/sc on` and `/sc off` control the
persistent mode on Claude Code only.

On OpenCode, `/sc <question>` inserts the installed checklist into the prompt
and instructs the model to re-read its answer in the current turn. On Codex, ask for the `$sc <question>`
skill to do the same. Both include short answers. Their pass depends on the
model following the instruction; neither runtime offers the Claude Stop-hook
guarantee or an always-on mode.

<!-- capability: router | proof: commands/router.md | covers: router -->
## `/router` — cheap session, expensive workers

The operator chooses the conversation model; the router is designed for a
lower-cost primary session that delegates substantial work to role agents.
`/router on` activates its session-memory hook, and `/router off` stops it.

It names a shared memory path under `docs/sessions/` and instructs the routed
session to create and use that file across delegations. A subagent starts with
an empty context, so the file carries context the next worker needs.

Reach for it on long sessions with a lot of mechanical work in them. Not for a
single hard question, where the delegation costs more than it saves.

`/router sweep` lists open session files with their start time and a transcript
recency label, so you can spot ones a dead session left behind. It never
closes one itself.

<!-- capability: scope-guard | proof: commands/scope-guard.md | covers: scope-guard -->
## `/scope-guard` — protect marked Markdown documents

The opt-in guard is designed to intercept supported file edits to a Markdown
document with an inline `doc-scope` declaration, deny the first attempt, and
present the declaration before an eligible retry. A Claude Code main-session
`Edit` and an OpenCode 2.5.0 scoped `write` denial have been verified natively;
other runtime paths remain unverified. Shell writes and other unhandled tools
can bypass it.

Reach for it when an agent may edit declared documents and you need a scope
check on a verified tool path. It installs dormant until activated for that
runtime.

<!-- capability: shortcuts | proof: commands/nr.md | covers: nr av -->
## `nr` and `av` — two instruction overrides, pulled on demand

`$nr <question>` answers one question immediately: no tools, no subagents, no
work trace, no review gates. It suspends the machinery for a single turn, never
the gates that govern doing work. If the answer is not already known it says so
and names what would have to be checked, rather than guessing.

`$av <task>` restates the engineering-lead stance — decide and finish rather
than routing problems upward. Reach for it when a session has drifted into
asking instead of deciding.

Invoke either with its literal token at the start of your message or ask for
it explicitly by name. Neither is inferred from a plain task. On Codex they
install as skills, because Codex has no typed commands.

<!-- capability: orchestration | proof: commands/orchestrator.md | covers: orchestrator -->
## The orchestrator — OpenCode's reviewed delivery flow

A primary agent that runs substantial work through gates: a brief, a fresh
reviewer, a milestone plan, another reviewer, then execution in reviewable
pieces with a separate final review. Its profile denies task delegations by
default (`"*": deny`) and allows the kit roles `execute`, `verify`,
`debugger` and `reviewer`, plus OpenCode's `explore`, `general` and `scout`
roles. `orchestration` itself installs `/orchestrator`, `build`, `plan`, and
`reviewer`; delegating to `verify` and `debugger` requires `doc-harness` or
`workers`, and delegating to `execute` requires `workers`.

Reach for it when the work is large enough that getting the frame wrong is
expensive. Skip it for a local, obvious, reversible change — the flow says so
itself, and returns a fast path instead.

<!-- capability: workers | proof: agents/execute.md | covers: execute verify debugger -->
## The role agents — one job each

Subagents that do bounded work in a fresh context and report back briefly:
`execute` carries out work whose decisions are already made, `verify` judges
whether something is actually true, and `debugger` traces actual failing data to its
first demonstrated divergence without changing product code. Their
rules are written once in `shared/roles/` and composed into each definition by
`shared/scripts/build-agents.py`; a gate fails if a shipped file and its source
disagree.

Claude Code includes `execute`, `debugger`, `verify` and `reviewer` with `doc-harness`. Codex and Antigravity CLI (`agy`) also include `plan` and inherit the session model. On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

Reach for one when the work is substantial and self-contained, and a fresh
context is worth more than the cost of briefing it. Never for a trivial local
edit: the briefing costs more than doing it.

An agent is named for its job. Claude Code and OpenCode get a model field from
the kit's budget resolution. Codex and Antigravity CLI get the same role
instructions in custom agents and inherit the session model. Pick the role the
job needs, and never
a cheaper one to save money — the cheap wrong answer is the expensive one.

<!-- capability: reviewer | proof: agents/reviewer.md | covers: reviewer -->
## The reviewer role — lifecycle gates

Ask your agent: “Ask an independent reviewer to check this plan against my
requirements. Tell me the verdict and any issues.”

`reviewer` runs a fresh-context gate over briefs, plans, milestones, and final
delivery against the artifact and observed checks. It ships with `doc-harness`
on Claude Code, Codex, and Antigravity CLI, and with `orchestration` on
OpenCode.

Reach for it at every harness review gate that expects a fresh critique before
advancing, rather than reviewing your own draft inline.

<!-- capability: plan | proof: agents/plan.md | covers: plan -->
## The plan role — planning from an approved brief

`plan` turns an approved brief into a reviewable execution plan without
editing product code. It ships with `doc-harness` on Codex and Antigravity
CLI, and with `orchestration` on OpenCode.

Reach for it after a brief is approved and before implementation starts,
when you want read-only milestone planning in a fresh context.

<!-- capability: ai-budget | proof: commands/ai-budget.md | covers: ai-budget -->
## `/ai-budget` — how much the role agents may cost

One knob for Claude Code and OpenCode on this machine: `low`, `medium` or
`high`. For every role and budget on those runtimes, the kit has chosen a model
under the budget's price ceiling when possible. A role can be marked below
its score floor when no qualifying candidate is available; `/ai-budget low` switches the installed
agents to the low choices offline, and so on. With no argument it shows the
budget and each agent's model, the selection dates and automatic refresh
status. A machine that never runs it runs medium.

`high` sets no ceiling. Roles with a `maximise` rule take the highest-scoring
candidate; roles with a `satisfice` rule take the cheapest qualifying candidate.

Reach for it when the bill matters more than the last point of capability, or
the other way round. Never to pick a model: there is none to pick. When a chosen
model disappoints, the recourse is the budget, or a change to the role's
requirements in the kit.

On a copy installation, `/ai-budget refresh` chooses again for every tier using
the free catalogue without an API key. If the catalogue fails, the installed
models stay in place. If `opencode models` fails or is unavailable, the previous
OpenCode choice is retained while Claude Code can refresh. Locally edited role
files are left alone.

`/ai-budget auto on` enables one hourly cron entry, checking each client's
selection age and requirements before fetching new choices. It is off by
default. `/ai-budget auto off` removes the entry. On a symlink installation,
refresh the source checkout with `python3 shared/scripts/resolve-models.py --apply`
and regenerate its agents with `python3 shared/scripts/build-agents.py`.

Claude Code uses the new models from its next delegation, in sessions already
open too. OpenCode reads its agents when it starts, so a running OpenCode keeps
its models until it is restarted.
Codex and Antigravity CLI roles inherit the session model; this budget switch does not change them.

<!-- capability: migrate | proof: commands/migrate-check.md | covers: migrate-check migrate-from-cc -->
## `/migrate-check` — moving a repository to OpenCode

Reports what a repository configured for Claude Code would need in order to run
under OpenCode, and what will not carry over. The `migrate-from-cc` skill does
the move.

Reach for it before assuming a repo works in both, not after.

<!-- capability: lead-reminder | proof: commands/lead-reminder.md | covers: lead-reminder -->
## `/lead-reminder` — keeping the session you talk to free

Reach for it when the session you talk to loses track of what you agreed, because
long work of its own has filled its context.

`/lead-reminder on` makes Claude Code tell that session, at most once per message
of yours, to look in the documents first and to hand the rest to a worker. That
happens after 20 tool calls, or 60,000 characters of their output, without a
worker. It only advises, and workers and headless runs never receive it. `off`
stops it and `status` says whether it is on. It comes with the
`verification-warnings` feature, switched off.

<!-- capability: verification-warnings | proof: commands/verification-warnings.md | covers: verification-warnings -->
## Verification warnings

Reach for it when recorded verification must stay visible during a task without blocking tools.

Optional advisory hooks report missing, failed, content-changing or stale required
mechanical/focused receipts for an explicitly bound task. Install the
`verification-warnings` feature, then use `/verification-warnings on` on Claude
Code/OpenCode or invoke the Codex skill. Installation stays dormant by default.
`off` removes only this feature's registrations and bindings; `status` reports
registration, with Codex trust unverified until confirmed in `/hooks`.

Bind an actual available native session ID to the canonical repository and task
using the installed `verification_warnings.py bind` CLI. Without a known session
ID, use its direct `check --repo PATH --task ID`; hooks remain silent. Warnings
are deduplicated and never block tools or replace completion gates. They inspect
recorded execution, not natural-language claims. On OpenCode 2.5.0, the plugin
loads and evaluates advisories on tool calls without showing a visible
notification; native display visibility and OpenCode 1 remain unverified.


<!-- capability: memory | proof: skills/recall/SKILL.md | covers: recall ai-new ai-resume -->
## `recall` — this project's own record of earlier sessions

Reach for it when a question depends on what was actually said or decided
earlier — a correction, a rejected alternative, a reason — not only on what
the current documents say now. A private, per-machine store indexes available root sessions
for this project in Claude Code, Codex, OpenCode and
Antigravity CLI (`agy`, excluding child subagent conversations), read from the
clients' own session files and prompt histories, so a session in one client can
recall what happened in another.

Install the `memory` feature, then ask “Use recall to find what we decided in
our last session, including the constraints and rejected approaches.”
On-demand recall works without hooks. Ask your agent to enable the automatic
memory hooks for your clients if you want turn-end capture and compaction
restore. The helper is `python3 ~/.config/pa2s/recall on [CLIENT...]`, which can register that client's hooks (Claude Code, Codex, Antigravity CLI's
`PreInvocation`/`Stop` hooks in `~/.gemini/config/hooks.json`) or plugin
(OpenCode); installing the feature alone creates no flag, no hook, no store.
Bare `python3 ~/.config/pa2s/recall on` activates installed Claude Code,
OpenCode, and Antigravity CLI clients while leaving Codex in its existing state
(whether off or already enabled): to activate Codex, name it explicitly
(`python3 ~/.config/pa2s/recall on codex`) and then trust the
registered hooks inside Codex's `/hooks` view.

Use `pa2s status` for a read-only health summary. Detailed `recall status`
can initialize a project store and refresh its session history.
Run `python3 ~/.config/pa2s/recall` with `TERM...` to search newest
first; `session`, `show`, `open`, and `status` (with `--json` for per-file
finding details) cover a session's own messages, one message's context, this
project's still-open messages, and the store's own health. `off` reverses
activation; `forget` removes the store.

`doc-check.py --startup --json` carries a bounded `memory` member once a
store exists, so startup already surfaces what is open; reach for `recall`
itself for a full search, another session or another project. A message is `operator` only by the origin rule of `docs/memory.md`;
everything else is marked `kit`, `client`, `inter-agent` or `unknown`, and is
never read back as the maintainer's own words.

Ask `Save this progress so I can finish it in Codex.` Name your actual next client, or ask for a fresh session in your current client. The agent routes the explicit save request through `ai-new`. Open the fresh session in the same project and ask to continue the earlier task by its description. The agent inspects `recall resume --candidates --json` and restores the selected session once its recorded evidence matches. A decision-only question uses search. Ordinary current-task continuation, file saving and new work request no checkpoint.

The explicit `/ai-new` (Claude Code, Antigravity CLI or OpenCode) or `$ai-new` (Codex) command also saves a hand-off. Claude Code, Codex and Antigravity CLI have
native round-trip evidence. The agent writes a delimited block and tells you to
start a new session and resume there — filling in its own id on Claude Code
and Codex (`/ai-resume <ID>`, `$ai-resume <ID>`), instructing bare
`/ai-resume` by default on Antigravity CLI (with optional `/ai-resume <NAME>`
after `/rename` or `/ai-resume <ID>`), and instructing bare `/ai-resume` on
OpenCode (where no session id is wired into the kit's exclusion). When the
next session is another client, say so (`/ai-new the next session is Codex`):
the agent then names that client's step.
`recall resume [ID-OR-NAME]` — and the matching `/ai-resume` (Claude Code,
Antigravity CLI), `$ai-resume` (Codex) — then prints the project's most
recent other session (excluding the asking session by session ID on Claude
Code, Codex, and Antigravity CLI — OpenCode has no self-exclusion ID wired,
so there it may select the calling session if already indexed and newest —
and preferring, on Claude Code, one it can tell has stopped over one still
running), or the session named by that id (exact, or an
unambiguous 8-character-or-longer prefix) or indexed operator-given name
(via `/rename` on Claude Code or Antigravity CLI), its latest valid hand-off
when it has one, the operator messages (those after the checkpoint when one
exists, or all available operator messages when none does), and its closing
exchange — continuing from the hand-off's `Next` field when present or from
the operator's last requests when no valid checkpoint exists. Neither command needs a session id typed
by hand, though `/ai-new`'s own id can be pasted back. `/ai-new` and
`/ai-resume` also install as OpenCode commands with the same feature, but
these two commands are UNVERIFIED with a real model there — only ever proven
against a fixture provider (the OpenCode memory plugin's own import is
separately verified with a real model). A block whose fields are empty,
placeholders, or the request's own field descriptions quoted back is never
counted as a checkpoint, by `recall resume` or anywhere else a checkpoint is
read.

<!-- capability: supervision | proof: skills/supervisor/SKILL.md | covers: supervisor -->
## Persistent supervision — Codex/Claude sessions and their workers

This feature is experimental and Linux-only. Spend units depend on the supervisor and the task’s selected targets. Mixed Claude Code and Codex tasks accept only `tokens`. On one runtime, choose `tokens` or `currency`. Only all-Codex tasks also accept `allowance_percent`.

Reach for it when existing sessions need recurring checks against the result
and acceptance you entrusted to them. The dedicated supervisor reads changes,
retains decisions and failures in SQLite, and sends bounded corrective messages
to explicitly connected leads. Workers remain under their lead's ownership.

Install the `supervision` feature for Codex or Claude, then ask a separate
session to supervise an already-running target. For example:

```text
Use supervisor to follow my already-running Codex session fixing retry handling, with a ceiling of 50,000 tokens. Success means a verified fix and passing replay test. Show the authority preview before starting.
```

Adapt the target, task, acceptance criteria and token limit. The skill prepares the owned
Python environment and enables one owned cron entry. Installation, including
`--yes` or `--features all`, does neither. Cron runs Python each minute; only
due assessments invoke the model, with a default ten-minute task interval.

Ask the skill to inspect tasks and health, change a schedule, pause or detach.
An accepted message is not proof that the target complied. Detachment stops
supervision without cancelling the underlying work. Uninstall disables owned
cron entries before removing helpers and retains task and memory history.
Claude uses a version-gated Linux inbox/transcript adapter; socket submission
remains uncertain until history proves delivery. OpenCode orchestration is a
separate capability.

<!-- capability: board | proof: skills/board/SKILL.md | covers: board -->
## Shared coordination board (`board`)

Reach for it when multiple sessions across Claude Code, Codex, OpenCode, `agy`,
or `muse` work in the same Git repository and need an append-only local place
for status updates, scope `claim`/`release`, `handoff`, advisory `hold`, blocking
`veto`/`lift`, and `question`/`reply`. Install with `--features board`. The board
creates its folder and databases when a session first writes or waits.

Restart your clients and open each one in the same Git repository. One session is
the lead, the others are its helpers. In each helper, for example Codex and
Antigravity CLI, type:

```text
Join the board. Answer the team's questions until the lead says we're done. You may share this project's code and findings with the team.
```

When the helpers are waiting, ask the lead, for example Claude Code:

```text
What could break in this project? Ask Codex and Antigravity to work it out separately, each with its own method. If they disagree, find out why.
```

The lead asks each helper, compares the answers and gives you one result. Then the
helpers stop by themselves. The board is a file on your computer. The other
sessions read the messages, and each client sends what it reads to its own model
provider. With the last sentence of the first prompt you allow this for your
project's code and the helper's findings. A client may ask you to allow the board
command the first time. If you agree, choose the answer that always allows it, not
the one for this conversation only. In Codex and Antigravity CLI that answer holds
in all your projects, and board commands can read and write messages in each of
them. Codex may also ask in its own window before it sends a long answer. See the [walkthrough](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md#make-two-agents-talk).

<!-- capability: dashboard | proof: scripts/dashboard.py | covers: dashboard -->
## Local PA²S operator dashboard (`dashboard`)

Reach for it when you want a loopback-only browser UI (`127.0.0.1`) joining
`recall` hand-offs, live board feeds, supervision parks/spend, and a
non-spawning cross-runtime launcher over already-live Claude Code and Codex root
sessions. Board writes require `board`. The dashboard alone can read existing supervision tasks and recorded spend.
Binding previews, supervision activation and replies to parked questions require
the separate `supervision` feature. Install with `--features dashboard`, restart
your client and ask:

```text
Open the PA²S dashboard.
```

With the dashboard skill installed for this client, the agent checks
credential-free status and returns the verified local URL if it is running.
If the skill is missing, select `dashboard` for this client with the installer
and retain your other desired features. The CLI remains usable directly. If
stopped, run the supplied command in your own ordinary terminal:

```sh
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/dashboard" start
```

Enter the terminal's login token directly into the local browser login form.
For a lost token, run the recovery command in your own terminal:

```sh
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/dashboard" restart
```

Restart ends existing browser sessions, invalidates the old token and issues
a fresh one. Enter it directly in the browser. The agent must never run the
token-printing start or recovery command or receive the token.

**Advanced: two repositories in one dashboard**

Use four already-running root chats. In `~/src/api`, ask a Claude Code
supervisor to oversee a Codex target fixing a failing API test. In
`~/src/web`, ask a different Codex supervisor to oversee a different Claude
Code target updating a form. Give each supervisor its own target UUID,
token ceiling and supervision state directory (`~/.local/state/api-sup`
and `~/.local/state/web-sup`, respectively). Both use the same account
ledger for target claims. Separate directories organize tasks without
isolating access.

In your own ordinary terminal, start one dashboard for both sets of tasks. It opens no client chats.

```bash
~/.config/pa2s/dashboard start \
  --supervision-state-dir "$HOME/.local/state/api-sup" \
  --supervision-state-dir "$HOME/.local/state/web-sup"
```

Open the printed URL and enter the terminal token directly in the browser login form. The combined
overview refreshes about every five seconds. **Project Root** sets the
destination of a board post. Both projects remain visible.
