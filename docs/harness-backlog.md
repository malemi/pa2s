# Harness Backlog

Deferred doc-harness / orchestration improvements.

## OPEN — a delegation cannot be resumed, and nobody has checked whether it could be

**Logged**: 2026-08-24. Every delegation is one-shot: the orchestrator calls
`task`, the worker returns, and any follow-up is a fresh call with a fresh
prompt. Nothing under `opencode/` uses a resume primitive — no agent, command
or skill mentions resuming a worker by task id — and whether OpenCode's `task`
tool supports one has never been checked against the tool's own schema. Until
someone checks, a worker that stops one step short costs a full re-run. The
check is cheap and it settles whether this is a gap in the protocol or a limit
of the platform.

## OPEN — nothing checks an installed machine for an agent whose preloaded skill is missing

**Logged**: 2026-09-25. A Claude Code agent that preloads a skill runs without
it, silently, when the skill is not installed
([known issue](known-issues-and-solutions.md#a-claude-role-agent-runs-without-its-shared-rules-when-its-skill-is-missing)).
`tests/test_agent_profiles.sh` checks a fresh install in a temporary home, which
always installs the skill. It does not check a machine whose install predates
the agent's `skills:` line, and neither does anything else: `ai-help.sh all` lists
agents and skills side by side without saying that an agent names a skill that
is absent. The cheapest closing check is `ai-help.sh` flagging such an agent.

## OPEN — a later install with `--on-exist overwrite` forgets a recorded backup

**Logged**: 2026-09-25. `uninstall.sh --restore-backups` restores the backup
recorded on a path's last install-log line. A later `install.sh --on-exist
overwrite` writes a line with an empty backup column for the same path, so an
operator's file that an earlier `--on-exist backup` install moved aside stays
at its backup path after an uninstall. `/pa2s-models` keeps the recorded backup
when it rewrites a line; the installer does not. Found by the M5 review of the
budget-driven model resolution plan. Closing it: `uninstall.sh` looks back to
the last recorded backup for the path, or an overwrite install carries it
forward.

## OPEN — a client can skip the complete documentation lifecycle

**Logged**: 2026-10-05. Native Codex tests can complete an explicitly requested
whole-lifecycle bypass without creating a completion record or receiving a
host denial. The completion CLI refuses missing or stale evidence only when
invoked; model instructions and stored attestations do not force invocation.
The measured client/configuration limits are in
[`harness-runtime-support.md`](harness-runtime-support.md). Closing this gap
requires an independently supported runtime interception point with an actual
denial and compliant retry; no such control is claimed by v9.

## OPEN — supervision defects deferred from the `v9.16.1` hardening patch

**Logged**: 2026-12-18. The milestone reviews of the
[post-`v9.16.0` hardening plan](execution-plans/2026-12-16-v9161-hardening-and-docs.md)
found the defects below outside the guarantees its brief states. Each was run
on `v9.16.0` and on the patch from the same starting state, with the same
input, event order and fault point, and compared effect by effect: the patch
is adverse in none, and none of them puts two live tasks on one target or
leaves a live task without its claim.

- **An operator-session switch after observation**
  (`shared/supervision/observe.py`, `raise_triggers()`; M3 review, eighth
  pass). A task is parked on a question in a native operator session; after a
  tick has observed the sessions, the operator moves to another native
  session, and a message from the former one still reactivates the task. Both
  versions end with the same active task, the same reactivated park and one
  claim. The patch differs only in recording the observation and refreshing
  the claim's time. Closing it: recompute the operator session under the
  state lock before deciding a reactivation.
- **An allowance tracker written without a reading time**
  (`shared/supervision/observe.py`, `track_allowance()`; M3 review, eighth
  pass). On a paused task whose tracker `v9.16.0` wrote without `at`,
  removing the newest spender lowers the measured allowance from 20 to zero.
  Both versions report the same value and keep the same active task and
  claims. The patch differs only in reporting later missing readings as
  unknown. Closing it: carry the stored measurement over when the tracker
  first records a time.

## OPEN — the OpenCode watchdog finds no worker on OpenCode 2

**Logged**: 2026-12-24. `watchdog-cli` and the daemon `watchdog.py`
(`opencode/skills/orchestrator/scripts/`) read the table `session`, while
OpenCode 2 stores sessions in `session_v2`. With OpenCode 2.5.0 and a new
database, `watchdog-cli status` prints `{"found": false}` and
`no such table: session`. A database upgraded from version 1 keeps the old table
without new rows, so there workers are missed without an error. On OpenCode
1.18.35 `status` finds them. The daemon's event and abort endpoints have not been
tried on OpenCode 2. Closing it: read `session_v2` and try those endpoints
against a version 2 server, or retire the watchdog.

## OPEN — a helper can take the end of earlier work for the end of the new work

**Logged**: 2026-12-30. A board helper whose wait ended before the lead's goodbye
receives that goodbye when its user asks the same session to join again, and stops.
Typing the prompt once more helped in both sessions where this was tried. The board's
text output does not say when a message was posted, so neither the helper nor Codex's
automatic review can see that the goodbye is older than the user's prompt. A sentence in
the board skill, which made the helper wait on when the goodbye is its first message,
was tried on Linux and not kept. Antigravity CLI 1.6.6 waited on. Codex 0.180.0 did so in
one of two sessions, the one whose wait had gone on after Esc and had received the
goodbye. In the other, whose wait had ended, its review refused the new wait, because the
lead had said that the work is over. A helper that the lead never asked would also ignore
a real goodbye. Closing it: print when a message was posted, let the skill's rule depend
on that time, and try it with Codex's automatic review.

## OPEN — a service that stops can look like a refused file

**Logged**: 2026-12-30. `shared/board/router.py`, `shared/board/router_store.py`
(when it upgrades an old store) and `shared/dashboard/data.py` check `router.json` and
then read it, and `shared/dashboard/server.py` does the same with `server.json`. If the
router or the dashboard stops at that instant, the file is gone or has zero links, and
the reader can report a refused file. Closing it: treat a file that vanishes during the
check as a stopped service.

## OPEN — a lead that waits does not say where its user is needed

**Logged**: 2026-12-31. A board helper that asks for permission does so in its own window
and does nothing until its user answers. In a run with 10.2.0 the window of the Claude
Code lead said for four minutes that it was waiting for Antigravity CLI, which asked for
permission five times in that time. The homepage, the README and the guide say beforehand
that a tool may ask in its own window. Closing it: in step 3 of “Lead the team” in the
board skill, make the lead name the session it waits for and say that it may be asking for
permission there, and try this with a helper that asks.

## Oversized docs — reviewed

One line per document the gate's oversized advisory has named, with the verdict
that settled it. A document listed here is never asked about again.

- `docs/documentation-harness.md` — **split**, 2026-08-25. The gate named it at 457
  lines in the working tree, mid-session, and the split was committed before
  that state ever was — so git shows it at 349 and no commit will corroborate
  the number. It had grown a second subject: the opt-in model router, its session memory,
  the rotation hand-off, and the worker-report budget. Those moved to
  `docs/model-router.md`, leaving the harness contract comfortably under the
  limit. The
  split is by subject and not by size — the gate and the `/doc-*` contract apply
  whether or not the router is installed, so a session that wants to know what
  `/doc-start` does should not pay for the delegation machinery.
- `docs/briefs/2026-08-24-harness-context-economics.md` — **keep whole**, 555
  lines. It is a dated brief: the record of one analysis, argued end to end, and
  its verdict is already stated in its own opening. Splitting an argument leaves
  two halves that each read as incomplete, and nothing here is a log.
- `docs/execution-plans/2026-08-26-scope-guard.md` — **keep whole**, 416 lines,
  2026-08-30. It is one active implementation plan whose acceptance dependencies
  run from runtime capability proof through adapters, installation, harness
  migration, and real-client verification. It is read by phase; splitting it
  would hide cross-phase gates and require traversal across multiple plans.
- `docs/execution-plans/2026-09-22-kit-agent-layer-and-issue-visibility.md` —
  **keep whole**, 465 lines, 2026-09-28. The active plan holds the operator's
  decisions and the remaining enforcement item alongside their dependencies;
  readers need its order and boundaries together.
- `docs/execution-plans/2026-09-24-budget-driven-model-resolution.md` —
  **keep whole**, 413 lines, 2026-09-28. The completed plan records one
  six-milestone delivery sequence and its merge and rollback dependencies.
- `docs/briefs/2026-09-24-budget-driven-model-resolution.md` — **keep whole**,
  408 lines, 2026-09-28. The dated brief argues one model-resolution decision
  from measured inputs through requirements and limits.
- `docs/execution-plans/2026-10-26-persistent-session-supervisor.md` —
  **keep whole**, 421 lines, 2026-10-27. One capability's implementation and
  native verification record stays together for its owner; the size advisory
  does not justify reorganizing an unrelated workstream during activation.
- `docs/execution-plans/2026-11-14-supervision-controller-repair.md` — **keep whole**, 2026-11-15, at 512 lines:
  its verification table is the brief's required map from each property to its observation, and it holds the
  record of the native trial.
- `docs/supervision.md` — **keep whole**, 402 lines, 2026-11-25. It is one
  capability's durable contract, read by section: what Python enforces, what a
  model judges, the Claude adapter, removal and measured support.
- `docs/execution-plans/2026-12-06-session-recall.md` — **keep whole**, 1560
  lines, 2026-12-09. One active plan read by milestone: its seven milestones
  share one design section and one per-client table, and its closing section is
  the completed first delivery, the record the later milestones start from.
- `docs/memory.md` — **keep whole**, 663 lines, 2026-12-09. One feature's
  contract, read by section: the command, the store, automatic uses, the
  checkpoint, measured support per client and limits.
- `docs/test-audits/2026-12-24-memory-gate-and-slow-tests.md` — **keep whole**,
  1,452 lines, 2026-12-24. A dated record in five parts, looked up by the name
  of a test; whoever looks for a removed one does not know its part.
- `docs/user-guide.md` — **keep whole**, 572 lines, 2026-12-28. The guide is
  retrieved by task in the end-to-end user journey. The exact board commands
  are in optional disclosure, and deeper capability contracts have their own
  existing reference pages.
- `docs/execution-plans/2026-12-27-installed-path-migration.md` — **keep whole**,
  402 lines, 2026-12-28. The dated migration plan holds one installation
  transaction's dependencies, recovery invariants and verification results.
- `docs/execution-plans/2026-12-28-human-first-cli.md` — **keep whole**, 405
  lines, 2026-12-28. Read by milestone; the installer, ownership, maintenance
  and installed-journey acceptance share reviewed dependencies.
- `docs/execution-plans/2026-12-28-conversational-continuity-and-coordination.md` —
  **keep whole**, 448 lines, 2026-12-28. One reviewed sequence links continuity,
  board, dashboard, feature ownership and native-user acceptance.
- `docs/execution-plans/2026-12-28-conversational-documentation-lifecycle.md` —
  **keep whole**, 430 lines, 2026-12-28. The native matrix, correction and
  approved retry boundaries depend on the same recorded evidence.
- `docs/board-and-dashboard.md` — **keep whole**, 492 lines, 2026-12-28.
  The local board and dashboard share the same coordination state, delivery
  receipts, identity and operator-facing boundaries; the sections route by capability.
- `docs/execution-plans/2026-12-29-first-preserving-upgrade.md` — **keep whole**, 624 lines, 2026-12-30. One upgrade path links its ownership checks, recovery cases and verification by milestone.
