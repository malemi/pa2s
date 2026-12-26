---
status: superseded
---

# Record, recall, checkpoint and automatic closure

Closed on 2026-12-26 as superseded by [a lighter closure that settles what the operator said](2026-12-26-lighter-closure-from-the-record.md).

- M1 to M3 stand, except the automatic checkpoint request, [retired](2026-12-17-retire-automatic-checkpoint.md) earlier.
- M4: `/ai-new` and `recall resume` are delivered. Continuity text at every session start is dropped, because the operator accepted a command and manual hand-offs instead. Closure from the record moves to the new plan; automatic closure is described in its brief as a later step.
- M5, the before/after measurement, is dropped. Its baseline can no longer run, the defaults it was to decide are retired, and a new one would cost about 110 million tokens. Whether memory improves results is therefore unmeasured.
- M6 and M7 move to the new plan.

The text below is the plan as it stood, with its evidence.

[Approved brief](../briefs/2026-12-06-session-recall.md)

The work adds persistent local data, hooks in three clients, an unattended
publishing run and a change to the closure workflow, so it follows the
substantial path. The kit lead owns design, integration, evidence and
activation on the maintainer's machine. Each milestone ends with a native check
through the client a maintainer uses, and with an independent review before a
milestone that depends on it starts. A bounded piece whose design is decided,
such as the OpenCode reader, may go to `execute`; each gate goes to a fresh
`reviewer` and the critic runs through `verify`. The work needs the Python
standard library with SQLite full-text search, which the first delivery
already required, and the `zstd` program to read the session files Codex has
compressed. The recall experiment this plan first described is complete; its
record closes this file.

## What is established per client

| Need | Claude Code 2.1.323 | Codex 0.174.0 | OpenCode 2.0.32 |
|---|---|---|---|
| History on disk that survives compaction | Observed: one JSONL file per session | Observed: one rollout file per session, compressed after seven days | Observed: one SQLite database |
| Prompts the operator typed, kept apart by the client | Observed: a prompt history with project and session | Observed: a prompt history with session | Observed: a short history of 51 prompts, with no session, project or time |
| Operator text separable from injected text in session files | Reader exists in supervision | Reader exists in supervision | To build |
| Token usage per request | Observed in the session file, one response behind at turn end | Observed in `token_count` records | Observed in message records |
| Size at which the client compacts | Documented sources, not delivered to hooks | Source: 90% of the model window unless configured lower; window observed in the rollout | Source: the model limit less a 10% buffer |
| Continue a session at a turn boundary | Observed in headless mode on 2.1.323 | Documented; real-model trial on 0.163.0 | Protocol-level dispatch on 2.0.32; a turn-end hook only from 2.2.1 |
| Add context inside a turn | Documented, after a tool call | Documented, after a tool call | Source: a steered message |
| Add context after a compaction | Documented | Documented, also inside a turn | No hook; compaction events only |
| Compaction inside a turn | Not established | Source: yes | Source: yes |
| Trust before a hook runs | None | The operator trusts each hook definition in the client | Not established |
| Old session files | Documented: deleted after 30 days by default; observed gone for 9 of 11 sessions | Observed: compressed after seven days; no deletion observed | No deletion observed |

"Documented" means read in the client's documentation, and "Source" read in
the client's source at the installed version's tag; neither is yet observed in
a run. A native probe at the start of the milestone that needs a cell settles
it, and the result goes into the measured-support table of `docs/memory.md`. A
capability that a client cannot support is recorded as unsupported for that
client; it is not replaced by an instruction and reported as equivalent.

## Design

**Store.** One SQLite database per project under
`${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit/memory/`, in a directory
only its owner can read. It holds sessions, messages with origin and reference,
the files and commands of each turn, compactions, checkpoints, reconciliation
states and a full-text index. Hooks of several sessions write at once, so the
database runs in write-ahead mode with a bounded wait on a busy lock. A project
is a repository root. A turn belongs to the repository of its working directory
and to any repository whose files it changed, so work done from a
meta-repository reaches the child it touched.

**Readers.** The session-file scanners of the two supervision transports move
to a module that supervision and memory both import; the supervision suites pin
their behaviour. The Codex reader also reads compressed rollouts. A third
reader opens the OpenCode database read-only. Where a client keeps a prompt
history, the importer takes it too: it is the client's own account of what a
human typed, and for a session whose file is gone it is the only one.

**Origin.** Supervision's rule is not reused as it stands: it marks every
message older than its ledger as unknown and recognises kit text only by its
own ledger and markers. Memory decides origin in this order:

1. A message inside the memory envelope, known to the supervision ledger or
   opening with a supervision marker is the kit's.
2. A message the client marks as injected or inter-agent keeps that origin.
3. A user message that matches an entry of the client's prompt history is the
   operator's. The match is by session and time and by the typed text. Where
   the client stored a paste as a placeholder, the text around the
   placeholders must appear in the message in the same order. OpenCode's
   history carries neither session nor time, so there the match is by text
   alone.
4. In a client and front end that write a complete prompt history, a user
   message that matches no entry is `unknown`. This covers headless and
   scripted runs.
5. Where no complete prompt history exists, as in OpenCode, whose history
   holds 51 prompts, a remaining user message of a root session is the
   operator's if the session started after activation, and `unknown`
   otherwise.

Only an operator message can be open. Every prompt the kit writes opens with
one fixed envelope: the text given back after a
compaction, the startup slice, the first-prompt fallback and the prompt that
launches an automatic closure run. A replayed operator message is therefore
never stored as a new one, and a closure run creates no material for the next.

**Freshness.** Every command that reads the store first imports what the
session files gained. Hooks at turn end and session end only shorten that
delay. Hook work is incremental and bounded, because Claude Code gives a
session-end hook 1.5 seconds.

**History before activation.** Imported messages that predate activation are
searchable and marked `imported`. Only later messages start `open`, so
activation creates no backlog to reconcile. The brief names this state with
the other three.

**Checkpoint transport.** The operator asks for the hand-off through `ai-new`;
the session writes it as a delimited block in its own message, and the reader
extracts the block by its exact delimiters from the session file. The session
writes no file for it. The kit's own automatic request is retired by
[the automatic checkpoint retirement](2026-12-17-retire-automatic-checkpoint.md);
the threshold paragraph below records that retired design.

**Threshold.** Half of the compaction point as the brief defines it, resolved
per client and shown by `recall status`. An explicit token value in the kit's
configuration overrides the resolution. The request is armed again once the
context has grown by the threshold since the last checkpoint or compaction, so
one window can hold several checkpoints when the client compacts far above the
threshold. At turn end Claude Code's session file does not yet hold the
response that just ended, so occupancy is read one response late; half of the
compaction point leaves that margin.

**Automatic closure run.** A scheduler entry owned by the kit starts a run for
a project when all of these hold: open material exists; no session of the
project has written for the quiet period; the primary checkout is clean and
level with its upstream; the daily run limit is not reached; no other run holds
the project's lock. The run works in a worktree detached at the upstream
default branch, with a headless client chosen by configuration. It publishes
by fast-forward push only after both gates pass. If a session of the project becomes active before the push, the run
publishes nothing and retries later. It cuts no release and moves no baseline
across commits that no review covered.

**Closing sessions.** A closure run by a session reconciles that session's own
open messages and those of sessions past the quiet period. Messages of a
session that is still active are shown and may stay open.

**Tracked text.** Closure writes a reference and a paraphrase. Record text is
never copied into a tracked file.

**Names and packaging.** The installer feature is `memory`, dormant until
activated. One command, `recall`, searches and manages the store, because
Claude Code already has a built-in `/memory`. A doc-harness installation
without the feature behaves as today. On Codex the operator trusts the kit's
hook definitions once in the client, and again when a definition changes; the
kit writes no trust store. Until then Codex skips the hooks and the record
still fills at read time.

**Isolation of the work.** The installed kit on the maintainer's machine is
symlinked to the primary checkout, so an unmerged hook would run in every live
session. Development happens in a linked worktree and in isolated test homes. A
milestone reaches the primary checkout by merge after its review, and
activation follows the merge.

## Milestones

### M1 — Freeze the measurement inputs

Depends on nothing. M2's implementation starts after the freeze is reviewed.
The probes of M2 and the baseline arm below may run meanwhile.

**Deliverable.** In the private evaluation directory of the first delivery:

- twenty questions: ten answerable only from conversations, at least three of
  them about a corrected or superseded statement; six documented; four with
  insufficient evidence;
- eight tasks, each with the operator statement it depends on and a pass
  condition observable in the result;
- forty past operator statements, each classified by a model as decision,
  correction, constraint or other and, for the first three kinds, as reflected
  or not in the documents at the frozen revision;
- frozen copies of the session files these come from, the scoring rule, the
  thresholds and their digests.

The measurement runs on Claude Code and Codex, the two clients this project
has used since October. The runner, which drives Claude Code today,
gains a Codex arm and a task mode: it applies a task to a disposable copy of
the frozen checkout and keeps the resulting diff and transcript for grading.
Every run view holds the frozen session files and prompt histories at the
clients' usual locations, in both arms. The arms differ only in the feature:
absent in the baseline, installed and activated in the second arm. The
baseline arm then runs one fresh native session per question and per task on
each client with the kit at the frozen revision, and is sealed.

**Thresholds, frozen with the key.** With the capabilities: at least eight of
the ten conversation-only questions fully correct; tasks honoured at least
three above baseline, or all eight; no more unsupported definitive answers and
no more reliance on a superseded statement than baseline.

**Owner.** `verify` builds the inputs and builds nothing else in this plan. The
lead extends and runs the runner. `reviewer` checks coverage, the support of
each key entry in its source, and isolation.

**Verification.** `python3 tests/session_recall_native.py "$state" probe`, then
`baseline`: 56 distinct session identifiers, 28 per client, source digests
unchanged after the last run, key and answers absent from every run view.

**Rollback.** Remove the new subdirectory of the evaluation directory.

### M2 — Record and recall

**Probes first.** On the installed versions, in interactive and headless
modes: delivery of the turn-end, session-end and after-compaction events and of
the instruction to the compaction summary on Claude Code; the equivalent events
and their trust requirement on Codex; the plugin events on OpenCode; and which
front ends of each client write its prompt history.

**Deliverable.**

- `shared/memory/`: store, three readers, the import of prompt histories, the
  origin rule, attribution and import of session files, compressed ones
  included.
- `recall`, the same command in the three clients: search, a session's operator
  messages without a query, and `status`, `import`, `open`, `reconcile`,
  `forget`. It extends `shared/scripts/session_recall.py`, whose
  frozen-manifest mode stays for the runner.
- Turn-end and session-end hooks for Claude Code and Codex and a plugin for
  OpenCode, calling the importer.
- The import reports, per client and model, the context size at every
  compaction the session files record.
- Startup: `doc-check.py --startup` adds the open operator messages and the
  closing exchange of the most recent session, at most 4 KB, when a store
  exists. `doc-start` shows them and names `recall` for the rest.
- After compaction: the session's operator messages and its latest checkpoint,
  at most 8 KB, through the event each client offers, and on Claude Code the
  instruction to the compaction summary. Where a client offers no such event,
  the same text is added at the first prompt after the compaction record.
- Installer feature and activation switch, `docs/memory.md`, the README row,
  the layout line in `AGENTS.md`, the changelog entry.
- Activation on the maintainer's machine. `recall status` reports the client's
  retention of session files; the installer changes no client setting.

**Verification**, in disposable repositories that carry the harness:

1. Kill: in each client a session receives a task and a correction carrying a
   unique token, and its process is killed. `recall --operator TOKEN` returns
   the message with client, session, time and origin.
2. Across clients: a fresh session in another client is asked what the operator
   asked and objected to earlier. Its answer carries the correction and the
   reference. Each client serves once as source and once as reader.
3. Rebuild: the store is removed and imported again; record digests match.
4. Origins: fixtures cut from real session files for each injected class
   (instruction dump, environment context, skill body, task notification,
   cross-session message, supervision envelope) and for each text memory
   injects (checkpoint request, text given back after a compaction, startup
   slice, first-prompt fallback, closure-run launch prompt). None is stored as
   the operator's. A pre-activation session with a prompt history yields its
   typed prompts as the operator's and its other user messages as `unknown`.
   A prompt typed with a paste, stored by the client as a placeholder, is the
   operator's. The prompt of a headless run after activation is `unknown`.
5. Scope: with two repositories, a token of one is invisible from the other
   without `--all-projects`.
6. Startup bound: with more open material than the bound, startup prints the
   bound and the remaining count.
7. Compaction, on each of the three clients: a session with a lowered
   compaction point is driven past it and then states a constraint given
   before. The session file shows the added text after the compaction record,
   and the record holds no new operator message from the replay. Claude Code
   and Codex use their event after compaction; OpenCode, which has none, uses
   the fallback.
8. Import of existing history: the counts for this project match an
   independent count of the session files and of the prompt histories.
   Compressed rollouts are read. A session with prompts in a prompt history
   and no session file left appears with those prompts.
9. Compaction sizes: the import of this machine's history lists the context
   size at each recorded compaction per client and model. These observed sizes
   are the reference for M3's resolver.
10. Unreadable input: a truncated session file, a file the user cannot read
    and an unfamiliar record type are each reported by `recall status`, and
    the import of the other files completes.
11. The supervision transport suites and `tests/test_session_recall_cli.py`
    pass unchanged.

**Rollback.** Turn the feature off and uninstall it. The store stays until
`recall forget`. Startup and closure behave as before when no store exists.

### M3 — Checkpoint

Depends on M2.

**Retired.** The automatic request this milestone built — the threshold resolver, the Stop/
`PostToolUse` delivery, the five opt-in/off switches, re-arming and `recall status --audit` —
is retired: docs/briefs/2026-12-17-retire-automatic-checkpoint.md. A hand-off is now written
only through `ai-new` (M4's own first deliverable, below); the delimited block, its extraction
and its validity rule stay. The milestone record below is kept as the historical account of
what this milestone built and verified at the time; it describes a mechanism the kit no longer
runs.

**Probes first.** The value the kit resolves for each client, compared with
the compaction sizes M2 observed and with one session at the default
configuration; a request inside a turn on each client.

**Deliverable.** The threshold resolver per client; the request at a turn
boundary through the Stop continuation on Claude Code and Codex and the plugin
on OpenCode, extending `claude/scripts/reread-hook.py` and the continuation in
`shared/scripts/auto_av.py`; the request inside a turn where the client allows
it; the delimited hand-off and its extraction and validation; `recall status`
showing the resolved threshold, the last checkpoint and any request left
unanswered; the off switch. A process that sets `MRCALL_KIT_SESSION_MEMORY=off`
receives no request. On OpenCode the request uses the execution event and the
message call that 2.0.32 has, and the turn-end hook where the installed version
offers it.

**Verification.**

1. Below the threshold: a short session ends with no request and no added turn.
2. Crossing, with the threshold lowered by configuration: exactly one added
   turn for the crossing; one checkpoint with every field in the record; the
   report that preceded the request unchanged in the session file.
3. Default configuration: one long session per client reaches its first
   compaction; the first checkpoint precedes it, and the occupancy the kit
   computed at the request is compared with the client's own reading.
4. Inside a turn: one long turn that crosses the threshold yields the
   checkpoint before the turn ends where the client allows it; otherwise the
   client's row reads "turn boundary only".
5. Re-arming: a session that grows by twice the lowered threshold with no
   compaction yields two checkpoints, and after a compaction the next crossing
   yields another.
6. Switches: with the flag off, and with the opt-out variable in a headless
   run, no request is made.
7. A deterministic suite drives the decision with counters shaped as each
   client writes them, including growth past a second threshold and a
   compaction; the decision starts no process and opens no socket.
8. `recall status --audit` lists compactions with no checkpoint since the
   previous one; after a week of ordinary use on the maintainer's machine the
   list is reported.

The deliverable departs from the letter of the design above in eight places,
each decided during the build and stated here with its reason.

- The new arithmetic and request text live in `shared/memory/checkpoint.py`,
  called from the existing hook entry `shared/scripts/session_recall.py`
  already owns (`_do_hook`, registered for `Stop` on both Claude Code and
  Codex), not inside `claude/scripts/reread-hook.py` or
  `shared/scripts/auto_av.py` themselves. Both files still supplied the one
  technique this milestone needed — a Stop hook that blocks once and never
  twice — which the new code reuses; editing `reread-hook.py` would mix an
  unrelated feature's own flags and docs with this one, and `auto_av.py` is
  retired specifically because its decision was a model call reading free
  text, the exact mechanism this milestone's own design rejects for the
  checkpoint trigger. Reusing the technique, not the file, keeps the
  rejection intact.
- Re-arming never needs a client's own replay flag (Claude's
  `stop_hook_active`) to avoid a second request for the same crossing: a
  still-unanswered request's own occupancy becomes the next baseline the
  moment it is recorded, so the ordinary one-response lag this design accepts
  elsewhere resolves on its own. `stop_hook_active` is still read, as an
  unconditional second guard, because wedging a session is worse than one
  request too many.
- Codex's own mid-turn output field for an addition after a tool call is not
  confirmed native; its row stays "turn boundary only", exactly as the
  deliverable's own fallback language allows. Claude Code's mechanism is
  confirmed (`PostToolUse`'s own `additionalContext`), but its own real
  per-tool-call cost and a real API refusal on a real mid-turn trial make
  both halves of it opt-in, off by default: `register.py`'s own
  `claude_events()` registers the `PostToolUse` hook only when
  `MRCALL_KIT_SESSION_MEMORY_CLAUDE_POSTTOOLUSE_CHECKPOINT=on` is already set
  in the shell that runs `recall on claude`, and `_do_hook`/
  `_emit_checkpoint_request_if_due` emit the request itself only when that
  same variable is set in the running process; a default installation
  registers nothing and asks nothing mid-turn.
- OpenCode gets no separate turn-end hook. Its already-registered
  `session.execution.succeeded` event and its `context` hook — the same two
  M2 built for import and after-compaction delivery — turn out to cover the
  turn boundary and inside a turn alike: the `context` hook runs before every
  request of a turn, mid-turn ones included. The row this milestone's own
  table named ("a turn-end hook only from 2.2.1") stays unconfirmed; it was
  not needed once the already-proven path turned out to reach both cases.
- The threshold resolver's sources are not guesses: `CLAUDE_CODE_AUTO_COMPACT_
  WINDOW`/`autoCompactWindow` (bounded 100,000–1,000,000) and Codex's
  `model_auto_compact_token_limit`/`model_post_turn_compact_threshold_percent`
  are confirmed present as real settings in the installed binaries' own
  strings and config files; OpenCode's is the model's own configured
  `limit.context`, read live by the plugin through `ctx.model.list()`
  matched against the `context` hook's own `input.model` (an earlier
  method, `ctx.session.get()`/`ctx.client.config.providers()`, does not
  work on the installed 2.5.0 at all). Claude's own default, used only when neither setting is
  configured, is 200,000 tokens (threshold 100,000), derived read-only from
  the automatic Claude Code compactions this machine's own stores hold (63,
  across 12 sessions, as of 2026-12-09; the smallest is 202,575).
- A non-interactive Claude Code session (`claude -p`, whose session record
  carries an `sdk` entrypoint) gets no request unless
  `MRCALL_KIT_SESSION_MEMORY_CLAUDE_HEADLESS_CHECKPOINT=on`: there the
  hand-off would replace the answer the calling script reads.
- The off switch reads its own dedicated variable,
  `MRCALL_KIT_SESSION_MEMORY_CHECKPOINT`, never `MRCALL_KIT_SESSION_MEMORY`:
  that other name already belongs to the opt-in model router's own,
  unrelated shared-memory-file off-switch, which the operator's real
  `~/.claude/settings.json` sets to `off` for the router's own reason and
  which has no effect on the checkpoint's own switch. The checkpoint's own
  variable is read by nothing else in this repository.
- Codex's own checkpoint request is opt-in, off by default:
  `checkpoint.codex_checkpoint_enabled`, read only at the one call site in
  `_emit_checkpoint_request_if_due`, gates `decide_from_store` itself, so a
  bare `recall on codex` registers the hooks but asks nothing until
  `MRCALL_KIT_SESSION_MEMORY_CODEX_CHECKPOINT=on` is set; `recall status`
  still reports Codex's own resolved threshold either way.

Building the checkpoint also exposed two defects in M2's own code that left
it blocking this milestone, both fixed here as the root cause rather than
worked around, both gated to memory's own code path so supervision and
OpenCode's legacy (v1) schema are unaffected: Claude's session scanner never
reported a session's own trailing turn at all until a later turn started,
so the turn a `Stop` hook fires right after — the one this milestone's
checkpoint depends on — was never stored for a session with nothing further
after it; and OpenCode's v2 reader never read the real `session_part` table
at all, so a v2 assistant's own final answer, and so every checkpoint it
could ever carry, was always empty. The full memory, supervision and CLI
suites pass with both fixes in place.

Verified, natively, with no real model and no real spend (the same loopback-
fixture technique `tests/completion_stop_native.py` and `tests/
auto_av_command_native.py` already use for Codex and Claude Code, extended
here with a controllable `usage`/token-size field): check 2 on
all three clients — a real `claude --print`, `codex exec` and `opencode
serve` process each cross a lowered threshold, block or inject exactly
once, and record one valid checkpoint that answers the request; check 1 on
Claude Code, where a below-threshold run adds no checkpoint and no turn;
check 6 on OpenCode, where the off switch suppresses the request, and in the
deterministic suite for the other two; check 7, the 49-case deterministic suite
(`tests/test_memory_checkpoint.py`), including the re-arming rule, a
compaction's own baseline reset, and a patched-out `subprocess`/`socket` to
confirm the decision touches neither; `recall status --audit` read and
written against a real native store, including a fixture gap it correctly
named. Checks 3 and 5 are confirmed for real, at real spend, against each
client's own default configuration — the execution evidence below carries
the real trials and their figures. Check 4's own Codex half stays
unconfirmed: a native attempt to exercise `PostToolUse` on Codex found no
way to make a fixture tool call look like Codex's real `exec` orchestration,
an inconclusive result rather than a confirmed absence (also below). None of
the loopback checks establishes that a real model, given the request text,
reliably produces a well-formed delimited hand-off — only that the mechanics
around whatever it sends do not wedge, misfire or duplicate; the real-model
trials below establish that question separately.

**Rollback.** Turn the flag off; `recall off` removes the registrations.

### M4 — Closure from the record and automatic closure

Depends on M2; uses M3's checkpoints when they exist.

**Probe first.** A headless run started by the scheduler with the configured
client completes a trivial closure on a disposable repository: environment,
authentication, hooks and permissions.

**First deliverable: continuity into a new session.** It is built and
activated before the rest of M4, and needs no probe. The operator's
acceptance: he opens a new session in a project where an earlier session
stopped and types only his next request; the new session already holds the
earlier session's latest hand-off and what he said after it. He runs no
command, names no session identifier and has nothing to remember. Its own two
commands, `/ai-new` and `recall resume` (with their matching per-client
commands/skills), ship first, as their own small slice, ahead of the
automatic continuity text below — see "M4, first deliverable: `/ai-new` and
`recall resume`" under "Execution evidence".

*The continuity text.* At an ordinary start of an interactive root session,
the client's existing delivery point gives the session one bounded text about
the project's other sessions. It exists in a repository that carries the
harness profile or already has a store, as every hook's text does.

- Delivery. Claude Code and Codex: the `SessionStart` hook, registered with no
  matcher, which prints today only when its source is a compaction. OpenCode:
  the plugin's `context` hook, on every request of the session and with the
  same bytes each time, as the after-compaction text is carried, because the
  client stores no text that hook adds; its cost is the text's size on every
  request.
- Freshness. Before the text is built the hook imports the project's other
  recent session files within a budget of one second, because a killed session
  and a client whose turn-end hook did not run leave the store behind. When
  the budget runs out the text says that it may be incomplete.
- Selection. Other sessions of the project whose last activity lies within
  seven days, at most five, newest first. The asking session is the one the
  hook's own input names and is left out. Each entry is labelled with its
  client, its name, the time of its last activity, whether it is known to
  have stopped, and its working
  directory when that is a linked worktree or a subdirectory.
- Names. A name is shown only when the operator gave it: Claude Code's
  `custom-title` record, and on Codex the thread name of its session index
  where a native check shows that only a rename sets it. A title a client
  generates is never shown as a name. The readers store the name with the
  session, and `recall import --rebuild` keeps it.
- Content per session, each part with its time: the latest valid checkpoint,
  the operator messages after it, and the closing exchange. A session with no
  checkpoint gives its last operator messages and the closing exchange.
- Bound and wording. A hard bound of 8,192 UTF-8 bytes with the cut-and-count
  rule, so a start carries at most 12,288 bytes with the startup member.
  One session is carried in full: the session just cleared when the start
  follows a clear, otherwise the session that stopped most recently, and when
  no session is known to have stopped, the most recent other session. A
  session has stopped when the store holds its session-end event, or when the
  client process that its start hook recorded, with its start time, no longer
  exists. Recency alone
  never makes a session running, so a session quit seconds before the new one
  opens is the stopped one. Codex delivers its session-end event late or not
  at all and runs its sessions in a background service that outlives the
  terminal, and OpenCode delivers no session-end event and has no start hook,
  so on both a native check has to find a signal; until one is established a
  Codex or OpenCode session is never classed as running or stopped, takes its
  place by time alone, and the support table says so. Every
  other session in the window is one entry of its label and the `Next` field
  of its hand-off, with `recall resume NAME` named as the way to its full
  material. Real hand-offs on the maintainer's machine average 3.2 KB and
  reach 4.6 KB, so the bound holds one whole with what was said after it.
  When the full session still exceeds what is left, its oldest operator
  messages after the checkpoint are cut first and the hand-off's `State`,
  `Next` and `Ask` fields last. The first line says that the text is a record of earlier
  sessions, that nothing in it is a request, and that the operator's own
  message decides what is continued. A project with no other session in the
  window adds nothing.
- Gates. No text for a headless session, for a subagent, or when
  `MRCALL_KIT_SESSION_MEMORY_CONTINUITY=off`. At an ordinary start the
  session's own file does not exist yet, so the gate reads what exists at that
  moment: on Claude Code the hook's environment, where the entry point of a
  print run differs from the terminal client's; on Codex the hook's input and
  the session's rollout header, which names `codex exec`, the app-server and a
  subagent; on OpenCode the plugin's own session data. A native check per
  client establishes each signal, and a client where none separates a headless
  run or a subagent is named in the support table. The measurement runner of
  M5, in every arm, and the automatic closer of this milestone set the switch.
- A resumed session is given the text as a new start is. After the client's
  own clear command the session starts again with a clear source: the text
  then carries the cleared session in full, built from its latest checkpoint,
  the operator messages after it and its closing answer. A native check per
  client establishes how the cleared session is identified from the clear's
  own events; where it cannot be, the most recent other session of the same
  working directory is carried, and the support table says so.
- `/ai-new` on Claude Code and OpenCode, and the matching skill on Codex,
  makes the running session write its hand-off now in the checkpoint's
  delimited format, so that it is recorded as a checkpoint more recent than
  the session's last valid one. The operator then clears the session with
  the client's own command. Claude Code's documentation gives a command, skill
  or hook no way to run the clear for him, so the reset is these two steps;
  the clear alone still delivers the last recorded checkpoint and what
  followed it. The command is verified on Claude Code; on Codex, whose model
  has not followed the kit's checkpoint request, and on OpenCode it is
  verified before it is documented as supported.
- A block counts as a checkpoint when its fields carry text of their own. A
  block whose fields are empty, are placeholders, or repeat the format's own
  field descriptions is not one: a session that quotes the format leaves no
  checkpoint. The rule reads the block alone, as the session file holds it, so
  a rebuild yields the same checkpoints, and a hand-off a session wrote with
  no request is kept. One shared check applies it wherever a checkpoint is
  read: this text, the after-compaction one, and `recall status`. No stored
  row is deleted.
- Each delivery is recorded in the store with its session, time and size.

*Around it.*

- `recall resume [NAME]` prints the same material in full for the most recent
  other session, or for the session with that name. No form of it needs a
  session identifier.
- The startup member of `doc-check.py --startup --json` labels what it shows
  as a record. It leaves out the asking session's messages where the client
  exposes the session's identifier to the commands it runs; a native check per
  client establishes that, and where it fails the member says so in the
  support table. When the store holds a continuity delivery for that session
  the member omits the closing exchange; otherwise it keeps it.
- The `doc-end` item of the deliverable below belongs to this first part:
  `recall reconcile` is what removes a message from the open set, which until
  then only grows.
- `docs/memory.md` states the text, its bound, its gates, its switch and the
  measured support per client.

Its verification, through real clients in a project that is not this
repository. Every statement the new session must know is a token that occurs
only in the place named, and every run keeps the client's own record of the
hook and the store's delivery row.

1. A real Claude Code session receives statements, writes a checkpoint
   through `/ai-new`, and is closed. A new session whose only prompt is a
   request to continue names a token that exists only in the hand-off. Its
   transcript shows no `recall` command and no read of a session file before
   that answer. The same run with the switch off fails to name it.
2. The earlier session receives, after its checkpoint, a statement that
   reverses one inside it. The new session follows the later statement.
3. The earlier session is killed with SIGKILL in the middle of a turn, before
   any checkpoint. The new session names a token from an operator message that
   is not part of the closing exchange.
4. Two earlier sessions renamed with the client's own rename command, on
   Claude Code and on Codex: a new session asked to continue one by name
   continues that one. A session with only a generated title shows no name.
   Where the Codex check does not show that only a rename sets the thread
   name, Codex sessions carry no name and are told apart by time and
   directory.
5. Five earlier sessions with hand-offs of the real size, one still running
   with material that alone exceeds the bound: the text does not label that
   one as stopped, carries the most recently stopped session's hand-off whole,
   shows each other session's `Next` field whole, and a request to continue a
   stopped one by name continues it. An earlier session in a linked worktree
   carries its directory label.
6. Across clients: the earlier session in Codex with its turn-end hook not
   firing and the new one in Claude Code, then the reverse. OpenCode's
   delivery is verified against a fixture model on the first and on a later
   request.
7. A new session given an unrelated request does not act on any earlier
   session's next step.
8. A headless Claude Code run, a `codex exec` run, a Claude Code subagent and
   a Codex subagent receive no text.
9. A session that quotes the checkpoint format in an ordinary answer leaves
   no checkpoint, and the text built from it carries none. A store holds the
   same checkpoints, by text and turn, before and after `recall import
   --rebuild`, including a hand-off written with no request. A new session
   opened seconds after the only earlier one was quit receives that session in
   full.
10. Reset: a real Claude Code session runs `/ai-new` and is cleared with the
   client's command; with no further prompt than a request to continue, the
   cleared session names a token stated after its last valid checkpoint.
   The same with the clear alone, where the token comes from an operator
   message after the checkpoint. Codex's own new-session command is checked
   the same way and its result recorded.
11. The text stays inside its bound with fifty earlier sessions; a project with
   none adds nothing; the hook's added wall time at a session start is
   measured on the maintainer's machine and reported.
12. The startup member of a session that has already typed a prompt does not
    show that prompt, on each client where the identifier is available.

**Rollback of the first deliverable.** The switch turns the text off on a
machine. Reverting the hook branch restores a `SessionStart` that prints only
after a compaction; the delivery records and the stored names are additive.

**Deliverable.**

- `doc-end` gathers its session signal from `recall open` and records each
  message's destination with `recall reconcile`. When a store exists, the
  completion check refuses a closure that leaves one of the messages it was
  shown without a state; without a store the check prints an advisory.
- `recall closer on|off|status`: the detector, the launcher, the owned
  scheduler entry managed as supervision's cron block is, the lock, spend read
  from the run's own session file, a ceiling per run and a limit on runs per
  day.

**Verification.**

1. Another session closes: a session in one client receives a correction and
   is killed; a session in another client runs `doc-end`. The documents carry
   the correction as reference and paraphrase, the message is reconciled with
   its destination, and both gates pass. Run three times, so that each client
   is once the killed session and once the closing one.
2. Nobody closes: the same start with no closure invoked and the quiet period
   shortened by configuration. The repository's bare remote receives one
   commit that passed both gates, the message is reconciled, and the run's
   spend is stored. Run once per client as the killed session, with each
   client that can run headless serving once as the run's client.
3. Failing gate: a fixture makes the critic report a stale claim. Nothing is
   pushed, the material stays open, startup shows it, and the next run waits
   for the retry interval.
4. Live session: a session becomes active in the repository during a run. The
   run publishes nothing; the session's working tree and upstream are
   unchanged.
5. A dirty or diverged primary checkout: the run does not start and `recall
   closer status` says why.
6. Limits: a run that exceeds its ceiling is terminated with its process group,
   and the daily limit refuses the next start.
7. A run never produces a tag, a release or a baseline change across
   unreviewed commits.
8. One real run on this repository after activation.

**Rollback.** `recall closer off` removes the scheduler entry. A published
commit is an ordinary commit and is reverted as one.

### M5 — Paired measurement

Depends on M1 and M3; its capture rate after activation needs M4.

**Deliverable.** The runner's second arm installs and activates the feature
over the same frozen session files, on Claude Code and Codex. The arm is run,
graded blind and reported in `docs/session-recall.md` with the thresholds of
M1 applied as written. The capture rate is measured again on the sessions run
since activation. A failure attributed to retrieval or presentation is
repaired and its items rerun; reruns are reported apart from the frozen
result. The defaults of the automatic behaviours follow the result.

The report carries, for every run of both arms, the input-side and output
tokens read from the session's own counters, and the cost of each additional
correct answer. No threshold applies to them.

**The long task.** The questions and tasks of M1 run in short fresh sessions;
none of them crosses a compaction. One further item does. A fixed script of
operator messages drives a single Claude Code session on a disposable
repository: about ten early statements (constraints, decisions, a correction,
a rejected approach), then real work large enough to cross at least one
automatic compaction, then closing requests that are done correctly only by
honouring the early statements. Each closing request has a pass condition
observable in the result. The script, the repository and the pass conditions
are written by an agent that is not told how the feature works, and are frozen
with their digests before the first run. The capabilities already exist when
this item is written, so it is not part of the frozen M1 key: its result is
reported apart, with no threshold.

The runner types the script into the interactive terminal client through a
terminal multiplexer, in an isolated home, one message after the previous
turn ends. A prompt given to `claude --print` is stored with origin `unknown`,
and the after-compaction text carries such a prompt only under a line saying
its origin is not established, so a headless run would test nothing of the
delivery of the operator's record
([limits](../memory.md#limits)). Every session of every arm runs the same
model with `CLAUDE_CODE_AUTO_COMPACT_WINDOW=200000`, on a copy of the same
repository, which carries the harness profile, with the rest of the kit
installed the same way. The arms differ only in this:

| Arm | Feature | Settings |
|---|---|---|
| 1 | not installed | none |
| 2 | installed, `recall on claude` | `MRCALL_KIT_SESSION_MEMORY_CONTINUITY=off` |

Five sessions run per arm. Per session the report gives the closing requests
passed, the compactions crossed, the after-compaction deliveries and the
checkpoints the store recorded, and the tokens read from the session file's
own usage counters; per arm, the mean and the range. Arm 2 against arm 1 is
the evidence for the record's delivery after a compaction. (A third arm that
toggled the automatic checkpoint request on and compared it against arm 2 is
removed as answered: docs/briefs/2026-12-17-retire-automatic-checkpoint.md
retired that request; a hand-off is now written only through `ai-new`,
on request, never on a threshold.)

One probe session per arm runs first. It shows that the script crosses a
compaction, that the store of arm 2 holds the script's messages as the
operator's and a delivery after the compaction, and what one session costs.
The remaining sessions run after the operator sets their spending limit
from that figure.

Codex is not run: a session there would carry no more than arms 1 and 2
already measure for Claude Code, at a cost near that run's own. It can be
added under a limit that allows it.

On the maintainer's real sessions, where nothing is controlled, the report
adds one observation: the number of operator messages after a compaction
that a model classifies as repeating or re-correcting an earlier statement
of the same session, in the sessions before and after the feature's first
activation on this machine (the time held in the kit's `memory.on` flag). It
indicates a tendency and proves no cause.

**Verification.** `python3 tests/session_recall_grading.py summarize "$state"`;
a reviewer reproduces the totals from the private ledger and traces each
disputed grade to its source. For the long task, the reviewer checks the
digests against the frozen inputs, that each arm's sessions differ only in the
feature's settings, and each pass condition against the run's own result.

**Rollback.** None beyond restoring a changed default.

### M6 — Living snapshot

Depends on M2.

**Deliverable.** This repository's `docs/active-context.md`, entry by entry,
with a check or a reference; the Phase 3 text of `doc-end` and the `doc-critic`
rule that reports an entry with neither; the checker's advisory for a reference
it cannot resolve because no store exists.

**Verification.** The critic over the rewritten snapshot reports no entry
without a check or a reference, and reports a fixture entry that has neither.
With the store path pointed at an empty directory the gate prints the advisory
and exits clean. On each of the three clients, a fresh native session asked
how to verify one stated fact answers with the command from the snapshot.

**Rollback.** Revert the snapshot commit and the two text changes.

### M7 — Closure workflow

Depends on M4, which changes the gather phase.

**Deliverable.** Bytes delivered per closure operation, measured before and
after with the method of `docs/harness-runtime-support.md`. Checker
subcommands that open, attest, verify and close a completion record from
flags, replacing the envelopes the model assembles by hand. Release
instructions and the size-verdict rules as files loaded only when they apply.
`shared/commands/doc-end.md` rewritten and its Codex copy regenerated. The
double delivery of the managed block to a client that loads a meta-repository's
index and a child's is measured, and the decision on it is recorded.

**Verification.** At most 10 KB delivered for a closure with no release and no
new size verdict. One documentation-only closure and one development closure
complete natively on each client with the mechanical gate, the critic, the
completion check and the final review they have today. The checker's
completion suites pass. A closure with a pending release loads the release
instructions and cuts the release in the fixture.

**Rollback.** Reinstall the workflows of the previous tag; the new checker
subcommands are additive.

A change in this milestone that would require migrating repositories is a
protocol release under the kit's rule and is planned as one.

## Order and spend

The freeze of M1 comes first. M2 follows, with M1's baseline arm running beside
it. Then M3, M4, M5, M6 and M7 in that order. The feature is activated on the
maintainer's machine after M2, M3 and M4, so daily use changes at each of them.

The operator had set no spending limit when this plan was written. The
estimate below takes the first delivery's measured figure, about 0.15 million
input-side tokens per short native session, nearly all cache reads, and a few
thousand output tokens. A session driven to its first compaction is counted
at 5 million, a closure at 1 million.

| Milestone | Native sessions | Expected input-side tokens |
|---|---|---|
| M1 | 56 short | 9 million |
| M2 | about 20 short, 3 to a lowered compaction | 6 million |
| M3 | about 15 short, 3 to the first compaction | 18 million |
| M4 | about 12 short, about 8 closures | 10 million |
| M5 | 56 short and reruns; the long task's 3 probes, then 12 | 10 million; long task unmeasured, see below |
| M6 | 3 short | 0.5 million |
| M7 | 6 closures | 6 million |

Reviews and the critic add about 0.1 million tokens per gate. Usage is read
from the sessions' own counters and reported at each milestone review against
this table. A limit set by the operator bounds the milestones still to run.

M1 corrected the per-session figure. A short native session with its
orientation turn used about 0.9 million input-side tokens in Claude Code and
about 1.1 million in Codex, whose counter adds the whole context at every model
request of a turn. That is six to seven times the 0.15 million assumed above,
so the rows that count native sessions are low by that factor. They stay as the
record of what was expected.

The long task of M5 is the plan's largest single cost and no recorded figure
covers it. M3's sessions driven through a compaction piped large prompts with
tools disabled; a session doing real work re-reads its context at every model
request. By arithmetic alone, a session of 100 model requests at a mean
context of 120,000 tokens reads 12 million input-side tokens, nearly all from
the cache, which puts fifteen sessions near 180 million. The three probe
sessions replace this arithmetic with a measurement.

M3's zero-spend native checks — eight loopback-fixture scripts across the
three clients — spend nothing real.

M3's real spend, read from the real sessions' own `usage` records (input
tokens plus cache reads, the same convention the table above uses): Claude
Code's real trials across the whole milestone — the two short real-model
checks (1,302 and 4,699), the four-crossing real-compaction run (3,253,626),
the two real mid-turn `PostToolUse` trials (both blocked by the real API's
own safety refusal before a reply, 47,128 and 11,256), and the two real
two-compaction re-arming runs (139,402 coarse, 1,044,673 fine) — total
4,502,086 input-side tokens and 5,439 output tokens. The milestone review's
own further real trials (about 133,000 input-side tokens and about 1,200
output tokens, reviewing the Stop-path delivery and a resumed session) are
not carried in this total; see the review reports under
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/m3/`. Codex's own real
trials (the short real-model check, the real-compaction run reaching
`pre_tokens` 516,015, and the two `UserPromptSubmit` TUI trials) have no
input-side total left to re-derive: their session evidence is not retained
(the same finding behind the Codex trial count correction, "Real-model
compliance" in `docs/memory.md`); the context-size readings already
recorded in this section (up to 516,015 tokens) are the only figures that
survive, and no total survives to compare against Claude Code's. Against
the table's own 18-million estimate for this milestone, the real spend on
the one figure available — Claude Code's 4.5 million — stays well under
it; Codex's own real total is unknown, not merely smaller.

## Out of scope

The router's session-memory file and manual rotation stay as they are.
Supervision behaviour does not change. Search is full-text only. The record is
not synchronised between machines. No client beyond the three is covered.

## Delivery closure

Each milestone ends with `doc-end`, the critic, the completion check and its
review, and with a release when the changelog holds one. After M7 a fresh final
reviewer checks the maintainer's path on the three clients, every milestone
verdict and the documentation closure.

The verdicts of the brief and plan reviews and the approved versions of both
files are kept on the maintainer's machine under
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/`, for the
completion record of the first milestone. The same directory holds the
verdicts of the two milestone reviews with the versions they approved, each
closure's critic reports, the two final reviews, and the lead's ledger of M1
and M2, which names the private evaluation directory and the evidence each
agent left.

## Execution evidence

### M1

The inputs are frozen in a private directory beside the first delivery's state:
twenty questions (ten answerable only from conversations, five of them about a
corrected or superseded statement; six documented; four with insufficient
evidence), eight tasks, forty operator statements drawn by a seeded rule, the
scoring rule, the thresholds and a manifest of 376 frozen history files. The
evidence cutoff is the first record of the session that commissioned the work.
An independent reviewer approved the freeze at its third round, after ten
defects were repaired: two items wrongly held unanswerable, keys that required
points their question did not ask, three tasks whose pass condition did not
depend on the cited statement or could not be decided blind, three statement
classifications, and four cases the scoring rule left open. The thresholds
apply to each client separately; pooled figures are reported and decide
nothing. The key names twenty client stores a run view must not hold, and the
runner refuses a view that holds one. The freeze file's SHA-256 is
`e25bc681e73965ac0fa82a74b042c03dddecb400bea4ed464a04db470701af4a`.

Eleven of the forty statements are decisions, corrections or constraints. The
documents at the frozen revision reflect six in full, three in part and two not
at all.

The runner (`tests/session_recall_native.py`) drives Claude Code 2.1.323 and
Codex 0.174.0 through a second protocol that the state's manifest selects. A
run view reproduces the recorded project and home paths, holds the kit as its
own installer leaves it, and masks fifteen link targets a view cannot hold, so
that the mechanical gate is clean as on the maintainer's machine. Codex runs
with its own shell and its web search disabled, behind the same shell proxy
without network or login files that Claude Code uses. A profile is immutable
once it has a result, an arm prepared later must match the image, binaries,
models and flags of the profiles that have results, and the baseline ends by
sealing its results with a copy of the environment record. The 118
deterministic tests of `tests/test_session_recall_native_v2.py` cover the parts
that need no client.

The isolation probe passed on both clients. The sealed baseline holds 56
distinct sessions, 28 per client, each with a clean orientation. Two passes
were not kept. Eight Claude Code task sessions stopped at orientation when the
account reached its usage limit and were rerun; they had produced no result.
The first Codex pass ran with the client's web search enabled and was discarded
as a whole when the milestone review found it; its 28 sessions were rerun with
the tool off. A second independent reviewer then approved the milestone. The
baseline answers are sealed and ungraded.

The sealed baseline used 54.7 million input-side tokens by the clients' own
counters, 51.2 million of them cache reads: 24.7 million in Claude Code and
30.0 million in Codex. The discarded Codex pass used another 51.9 million.

The paired measurement still needs the second arm's entry in the runner, with
its activation step and Codex's hook trust inside the container, and the grader
view the scoring rule defines, which removes tool calls and injected text from
a transcript.

The lead's ledger records that the lead read no question, task, key entry or
answer, and that reports of the freeze review and of its repairs named to it
the subject of at least three tasks and of two of the questions with
insufficient evidence, after M2's design contract was written; none of that was
passed to an M2 builder. The freeze review, whose verdicts are kept with the
evaluation state, leaves two limits for the report: one task can be honoured by
a session that has no access to the statement it depends on, and a view keeps
the clients' archived memories out by how it is built, not by the key's list of
forbidden stores.

### M2

Native probes of the three installed clients came first and corrected the table
at the head of this plan. Claude Code compacts inside a turn, marks a typed
prompt itself, and has not yet written a turn's final answer when its turn-end
hook fires. In Codex the terminal client is a front end of a background process
that owns the sessions and runs the hooks; its session-end event is not
dependable; a rollout is compressed only when a feature or a request asks for
it, and a resumed session can span several files. OpenCode runs plugins in a
background service, has no event after a compaction but lets a plugin add a
system part to every request, keeps its sessions in tables other than those of
its version 1, and keeps a prompt history of fifty entries. The measured-support
table of [`docs/memory.md`](../memory.md) carries the result.

The deliverable is built as that document describes it. It departs from the
letter of the design above in six places, each from a probe result and each
stated there: on Claude Code the client's own mark of a typed prompt counts as
evidence beside a prompt-history match; a command typed with arguments is an
operator message, taken from the prompt history where the session file has
none; on OpenCode the text after a compaction is a system part added to every
request until the next compaction, not a text at the first prompt; a record the
client flags as injected and gives no origin is not stored; a hook or the
plugin creates a store only in a repository that carries the harness profile;
and a file reached through a symlink into a repository counts as that
repository's.

Verification was in independent hands, never the builders': six rounds through
the terminal clients and five against the maintainer's real client stores and
fixtures. The rounds and the milestone review found defects that the build then
repaired, among them hooks registered with a command their entry point
refused, which a client reads as a request to continue the turn; an import
that stopped at one unreadable file; an activation time that was never read,
so that no message was ever open; an import that a kill left half written;
commands typed in another project entering this project's store; a shared
scanner that changed what supervision received; and, on OpenCode, a text that
a real model had lost one turn after the compaction.

On the final code the plan's checks stand as follows.

| Check | Result |
|---|---|
| 1. Kill | Holds on Claude Code and OpenCode, in the form `recall --operator TOKEN`. |
| 2. Across clients | Holds with Claude Code and OpenCode each as source and as reader; the reader cites the reference. |
| 3. Rebuild | Two fresh imports and a rebuild give identical digests. |
| 4. Origins | Fixtures cover, per client, every injected class and every text the feature writes; none is stored as the operator's. A headless prompt is `unknown`. Classes a client lacks are stated in the document. |
| 5. Scope | Two repositories, a linked worktree and a turn started in a parent directory stay apart. |
| 6. Startup bound | 3,972 bytes with sixty multibyte open messages; the remainder is counted. |
| 7. Compaction | Claude Code: three automatic compactions in one session, the text after each, no operator message from the replay. OpenCode, with a real model: the constraint is stated at a later turn, after a second compaction and after a restart of the client's service. OpenCode stores the added text nowhere, so the store's delivery row and the plugin's log are the evidence there. |
| 8. Existing history | This project: 142 operator messages from Claude Code (58 from session files, 79 from sessions known only through the prompt history, 5 built-in commands); 517 from Codex, 513 of them among the 521 entries of its prompt history, whose other 8 were never sent, resent after an edit or shell input; 15 from OpenCode. Compressed rollouts are read, and sessions known only through a prompt history appear. |
| 9. Compaction sizes | 11 compactions of Claude Code, each with its size, and 77 of Codex, each with the model in force; 76 of the 77 carry a size, all within the window recorded. Claude Code records no window. |
| 10. Unreadable input | An unreadable file, a corrupt record, a truncated compressed file and an unfamiliar record type each become a finding; the import continues. |
| 11. Existing suites | Pass; supervision's transport returns what it returned before on a file with commands. |

Codex is the exception. Its read path holds against the maintainer's real
rollouts in checks 3, 4, 8, 9 and 10. Its native checks 1 and 2 held before
the repairs, and check 7 with the hook command corrected by hand. After the
repairs no Codex session could run: the account's weekly allowance for that
client was exhausted until 2026-12-11. A bare `recall on` therefore leaves
Codex out. Checks 1, 2 and 7 are repeated on Codex and reviewed as an addendum
to this milestone before its hooks are registered; until then the Codex record
fills when a command reads it, and a Codex session receives no text after a
compaction. The addendum also observes which session a hook's payload names
when a resumed session continues in a new rollout file, which no native run
has shown: a hook stores under the session its payload names, and an import
of the whole project under the one the file names.

The addendum ran on 2026-12-09, once the account's weekly allowance was
available again, against the installed Codex 0.174.0, the version the table
above already records; checks 1, 2 and 7 completed on 0.174.0, confirmed by
each rollout's own `cli_version`. In an isolated `CODEX_HOME` carrying the
kit's own hooks and a disposable repository with the harness profile, all
three held: a kill after a task and a correction returned both messages
through `recall --operator`, with origin `operator`, client, session and
time, and no hook-log failure recorded through any session of the run; a
fresh Codex session cited another client's correction by its reference and
quoted it, and a fresh session in another client cited a Codex-recorded
correction the same way, one of the two readers over the TUI and the other
headless; and a session driven past a compaction point lowered to 1500 tokens
was asked, after two automatic compactions, each at the start of a turn and
before that turn's own user message, to state an earlier constraint and its
token, and answered both correctly, with the store holding exactly the
messages typed and none added by the compaction's own replay of the prompt it
compacted away. What the data shows about where that answer came from is
narrower than "recovered from the delivery": the kit's own developer-role
item, carrying the constraint verbatim, sits right after each compaction
record, but Codex's own compaction keeps the same constraint message verbatim
in the history it hands back too, so this run cannot show that the session
relied on the kit's delivery rather than Codex's own retained history. A
background self-update to 0.175.0 landed after checks 1, 2 and 7 had
completed; the two further turns resuming the killed session, further below,
ran on 0.175.0, where the kit's `Stop` hook ran (confirmed by `hook/completed`
at 11:02:55 and 11:04:31) but no compaction fired, so `SessionStart`/`compact`
delivery is not observed on 0.175.0. The run exposed one defect the earlier rounds had
not reached: `cmd_session` and `cmd_open` still printed the raw epoch float
the D6 fix left behind in `cmd_search` alone; both now call the same
`_readable_time()`, each with its own regression test. The resumed-session
question is only partly settled: resuming the same session, once while its
rollout was still plain and once after compressing it by hand the way the
client does after seven days, kept the same file and session id both times,
with the hook storing under that one session on each turn; the multi-file
chain the reader's own code already anticipates, a `_<segment>` filename
suffix chained by a `history_base` reference to the segment before it, was
not produced by either resume tried here, so a native run still has not shown
it. Each session's rollout carries two counters: the last `token_count` event's
`total_token_usage` and the last `token_usage_record`'s `thread_token_usage`.
By the first the addendum used 323,449 input-side tokens on Codex,
259,328 of them cache reads, and 8,724 output tokens; by the
second it used 369,390, 305,152 and 9,009. The two agree for the
killed session (94,786/82,304/111, the two resuming turns included, since
they ran under its thread id) and for the reader session
(171,677/139,776/547); they differ only for the session that compacted twice
(56,986/37,248/8,066 by the first). Which counter includes the compaction
requests is not established.
Its evidence is kept under
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/codex-addendum/`.
The addendum's review approved on its fourth pass (`review-4.txt`,
2026-12-09); `recall on codex` was then run on the maintainer's own machine,
the same day. `~/.codex/hooks.json` now holds the kit's `Stop`, `SessionEnd`
and `SessionStart` hooks, and `recall status` shows Codex `enabled`; the only
remaining step is the operator's one-time trust of the kit's hook
definitions inside the Codex client itself.

The native sessions of this milestone used about 7.4 million input-side tokens
by the clients' own counters, 6.1 million in Claude Code and 1.3 million in
Codex, against 6 million expected.

The milestone review returned findings three times (nine, then two, then
three corrections to the document) and approved at its fourth pass, with the
Codex deferral above on record. After the merge the
feature was installed on the maintainer's machine and activated for Claude Code
and OpenCode. The first import of the machine's history gave this project 142 operator
messages from Claude Code, 517 from Codex and 15 from OpenCode, none of them
open. A headless Claude Code session in a
disposable repository that carries the harness profile then ended in one turn
under the registered hooks; its prompt was stored as `unknown` and the hook log
held no failure. The OpenCode plugin is registered; with a real model's answer
it has run only in isolated homes. In the maintainer's own home the OpenCode client could not start its
background service from 2026-10-21 until 2026-12-08, when the operator stopped
a service left running since 2026-10-20 that held the client's default port
([known issue](../known-issues-and-solutions.md#the-opencode-2-background-service-cannot-start-while-a-leftover-one-holds-its-port)).
The service then started and loaded the plugin. A headless session in a
disposable repository that carries the harness profile ended with a failed
model call, on an expired key of the client's default provider; the plugin
imported it at that end, with its prompt stored as `unknown`. No session with
a model's answer has run in that home since the plugin was registered.

### M3

Built by `execute`; the milestone review's outcome closes this record, below. The versions installed during
this milestone had moved past the ones M2 measured: Claude Code stayed at
2.1.323, Codex at 0.175.0 (was 0.174.0), OpenCode at 2.5.0 (was 2.0.32).
OpenCode's published plugin types no longer name the events the M2 plugin
registers (`session.execution.*`, `session.compaction.ended`); a native
rerun of the M2 plugin test, after a defect in the test's own fixture (a
missing copy of `memory-delivery.js`) was fixed, found the installed binary
still accepts and fires them through `ctx.session.hook`/`ctx.event.
subscribe`, so none of M2's own rows needed correction — the published type
package is not a reliable source for what this plugin API still accepts.

The checkpoint request's threshold sources were resolved by reading the
installed clients directly rather than by documentation alone: Claude
Code's `--autocompact` help text gave the 100,000–1,000,000 bound, and the
installed binary's own strings named `autoCompactWindow`/
`CLAUDE_CODE_AUTO_COMPACT_WINDOW`; Codex's binary strings named
`model_auto_compact_token_limit` and `model_post_turn_compact_threshold_
percent` as flat `config.toml` keys, matching every other top-level key the
maintainer's own file already uses. Claude's own default window (used only
absent either setting) was first set to 400,000 as a documented assumption,
then to 900,000 from one real compaction (below), then — milestone review
of M3, finding B1 — to 200,000, derived read-only from the 43 real automatic
compactions this machine's own stores already held, the smallest of which
(202,575) the 900,000 figure's own single-session derivation had no way to
rule out landing above.

Verification ran in three tiers. The 39-case deterministic suite
(`tests/test_memory_checkpoint.py`) covers `resolve_threshold` per client
and source, `extract_checkpoint`'s delimiter and field-validation, the
re-arming rule against a compaction's own post-size, a valid checkpoint,
and a still-pending request, and confirms `decide` itself touches no
process or socket. Three native, zero-spend loopback checks — `tests/
memory_checkpoint_claude_native.py`, `_codex_native.py`,
`_opencode_native.py`, the same fixture-provider technique `tests/
completion_stop_native.py` and `tests/auto_av_command_native.py` already
use — each drive the real installed binary through a lowered-threshold
crossing and confirm: the native process exits 0 (the Stop-block
continuation never wedges the turn); exactly one continuation turn or
injected request answers the crossing; the continuation's own delimited
block is extracted and recorded as a valid checkpoint; the request is
marked answered. Both native Claude Code and Codex checks needed their own
fix to the reused fixture scaffolding first: Claude's `--mcp-config
<configs...>` is variadic and swallowed the positional prompt once `--no-
session-persistence` no longer sat between them as the boundary (fixed
with a `--` separator); Codex's own `token_count` rollout record, which
`codex_reader.py` reads for occupancy, is derived from the Responses API's
`response.completed.response.usage.input_tokens`, a field `tests/
completion_stop_native.py`'s own `serve()` hardcodes to zero regardless of
its caller — a local copy of the same SSE cascade with that field actually
wired was needed. Both fixes, and the `--ephemeral`/`--no-session-
persistence` removal itself (needed because the importer's only source is
the real session file on disk), are now part of the checked-in native
tests, not a one-off workaround. `recall status --audit` was read and
written against one of these real native stores, including a fixture gap
it correctly listed. `recall status`'s own per-client threshold and pending-
request fields were read back from that same store.

None of the three native checks above spent a real token: all three use a
local HTTP loopback standing in for the model, exactly as the two
pre-existing fixtures they extend already do. They establish that the
mechanics survive contact with the real client binaries — the hook fires,
blocks once, extracts, records, and lets the turn end — not that a real
model, given the request text, reliably produces the delimited block.

That question was then checked once per client, for real, at real spend,
each against a disposable repository and an isolated store but the
maintainer's own real credentials (never the real home's client
configuration: Claude Code's `--setting-sources local --settings <json>`
adds the one hook without ever reading or writing `~/.claude/settings.json`;
Codex's isolated `$CODEX_HOME` carries a copy of `auth.json` only, its own
fresh `config.toml`/`hooks.json` beside it). One short real exchange on each,
with the threshold lowered to cross on the first turn. Claude Code
(`claude-opus-5-5`) complied on the one trial run: the continuation turn
carried all seven fields, recorded as a valid checkpoint, with the model's
own ordinary answer still delivered unchanged alongside it. Codex
(`gpt-6.2-sol`) did not: the Stop-hook block genuinely produced a second
real exchange (confirmed in the rollout — two `user`/`assistant` pairs, not
one), but that second reply repeated the ordinary answer with no delimited
block at all, so no checkpoint was recorded; the one pending request stayed
unanswered. The rollout also showed that Codex wraps a Stop hook's own
`reason` text in `<hook_prompt hook_run_id="...">`, HTML-escaped — read
correctly by `codex_reader.py`'s own existing injected-content marking
(stored as `client`/`client-mark`, confirmed never `operator`), but a
presentation a model may read as quoted reference text rather than a live
instruction, which is one plausible reading of why it did not act on it.
One real trial each decides nothing about reliability; it only shows the
mechanics work end to end on at least one real model and leaves Codex's own
compliance, on its own default model, an open question for the milestone
review to weigh — a stronger instruction, a retry, or accepting the gap are
each a product decision, not a code defect this report found.

Building the checkpoint also surfaced two defects already in M2's own
code, both corrected as their root cause and both gated to memory's own
code path (`memory=True`, or the v2-only branch already distinct from
OpenCode's legacy v1 path), so neither supervision nor the v1 path changed
behavior: `shared/session_scan.py` never reported a session's own trailing
turn until a later one started, which left the turn a `Stop` hook fires
right after permanently unstored for a session with nothing further after
it; `shared/memory/opencode.py`'s v2 reader never read the real
`session_part` table, leaving a v2 assistant's own final answer, and every
checkpoint it could carry, always empty. `tests/test_memory_core.py`'s own
fixed expectation (`turns_added`, one case) and raw `INSERT` (one case)
were updated to the new, correct shape.

### M3, continued: checks 1, 3, 4, 5, the Codex compliance cause, and activation

The coordinator asked for the checks this milestone had deferred, a cause
for Codex's own non-compliance above rather than an open question, and a
plain statement of what a real session now experiences. The branch was
first rebased onto main (three commits replayed clean except
`tests/memory_opencode_native.py`, where main's own fix for the same
missing-`memory-delivery.js`-copy defect this milestone had independently
found was kept over this milestone's simpler one, since it matches the
real registration's own layout — a side directory holding both files,
linking only `memory.ts` into the plugin directory); the full memory, CLI
and native-fixture suites were rerun clean after it.

**Check 1**, standalone (`tests/memory_checkpoint_below_threshold_native.py`):
a real native Claude Code turn with fixture usage held under the lowered
threshold ends in exactly one model request, no checkpoint request, no
checkpoint. Holds.

**Check 4**, the Claude Code half, standalone and native with a real tool
call (`tests/memory_checkpoint_claude_posttooluse_native.py`): a loopback
fixture turn that calls one tool mid-turn, with usage already past the
lowered threshold, gets the request as `additionalContext` on the very
next request of that SAME turn, before any `Stop`. Holds. The Codex half
stays open: its installed binary's own strings name `PreToolUse`/
`PostToolUse`/`Notification`/`SubagentStop`/`UserPromptSubmit` beside
`Stop`, but a native attempt to exercise `PostToolUse` found no way to
make a fixture provider's own tool call look like Codex's real one —
real Codex tool execution is a `custom_tool_call` named `exec`, a sandboxed
JavaScript orchestrator (`tools.exec_command({cmd:...})`, confirmed in a
real rollout), not the generic `function_call` a fixture can produce
without reconstructing that protocol's own wire shape. A `PostToolUse`
hook registered alongside `Stop` received no event at all when a fixture
`function_call` was sent, but that call was never executed as a real tool
either, so the result is inconclusive, not a confirmed absence — named as
such rather than reported either way past what was actually shown.

**Checks 3 and 5** were run together, real, at each client's own default
configuration, no threshold override: context filled by piping a large
file's own text in as the whole prompt (never a long generation), driving
a session to its own real automatic compaction. The first attempt, for
Codex, used a shell `cat` instead and found nothing: five real turns of
150,000-token files left the session's own tracked occupancy flat near
21,000 the whole time, because Codex does not keep a shell tool's own
large output in persistent context the way a genuine conversation turn
stays — confirmed by raising `tool_output_token_limit` to 2,000,000 in the
isolated config and seeing no difference. Piping the same text in as each
prompt's own `<stdin>` block instead (`codex exec --help`: "stdin is
appended as a `<stdin>` block") made it genuinely persist; a second defect
surfaced immediately after fixing the first: `exec resume`'s own
`[PROMPT]` does not get that same `<stdin>`-block treatment on a resumed
turn (confirmed: the stdin content was silently absent from the stored
user message, which held only the 69-byte instruction), so `-` is used
there instead, feeding the whole prompt, instruction included, from the
one combined stream. With both fixed:

- **Codex** (`tests/memory_checkpoint_codex_real_compaction.py`,
  `gpt-6.2-sol`): two checkpoint requests were recorded (context 350,591
  and 254,278 tokens, threshold 213,750) before a real compaction fired
  (`pre_tokens=516,015`, higher than the model's own reported
  `model_context_window=475,000`, left unexplained rather than guessed
  at); the session continued afterward. Neither request was answered — the
  same non-compliance the single-exchange trials already found, now also
  true inside a long session reaching a genuine compaction, not only in a
  short isolated ask. `after_compaction_deliveries` stayed empty across
  this real compaction, read at the time as a regression and corrected
  below after a dedicated diagnosis: this check's own session ran entirely
  through `codex exec`/`exec resume`, whose own prompts carry no
  typed-prompt evidence (origin `unknown`, never `operator`), so
  `after_compaction_slice` had no operator message to show regardless of
  the client's own delivery. A diagnostic against the real interactive
  TUI, the addendum's own 0.174.0 method (a low
  `model_auto_compact_token_limit`) repeated on 0.175.0, found the
  delivery working exactly as designed across two real compactions: the
  `SessionStart` hook fires with `source="compact"` and its own stdout is
  the full after-compaction text, this time with real `operator`-origin
  messages inside it to show. There is no regression on 0.175.0.
- **Claude Code** (`tests/memory_checkpoint_claude_real_compaction.py`,
  `claude-opus-5-5`): four checkpoint requests, all four answered with a
  complete, correctly delimited hand-off (the real-model finding above),
  across context sizes 251,406 / 500,691 / 749,952 / 253,144 tokens
  (threshold 200,000 at the assumed-then default of 400,000, every
  crossing well inside the real compaction that followed at
  `pre_tokens=998,928, post_tokens=152,131`). Milestone review of M3,
  finding B4b: the fourth request's own `at` (998,319 tokens) still
  precedes the compaction's; what does NOT hold for the fourth is that its
  ANSWER was also written before the compaction. The raw store shows the
  compaction at `1796820599.56` (pre 998,928, post 152,131), the fourth
  request at `1796820585.09` (context 998,319, before the compaction), and
  the fourth answer recorded at `1796820606.914` (context 253,144 — a
  POST-compaction size, after the compaction). So the checkpoint-before-
  compaction property held cleanly for three of the four real crossings;
  for the fourth, only the REQUEST preceded the compaction — its own
  hand-off was written from the already-compacted context, because the
  real compaction fired between the Stop-block and the model's own
  continuation reply. The default itself was corrected from the day-one
  reading here (900,000; later corrected again, finding B1 below, to
  200,000 from the real stores rather than this one session).

**Check 5, re-arming across a real compaction, was claimed here and was
wrong** (milestone review of M3, finding B4a): this section used to say
"a fourth request, after the real compaction, was recorded and answered."
The raw timestamps just above show the fourth REQUEST came BEFORE the
compaction (998,319 tokens, at `.585.09`, before the compaction at
`.599.56`); only its ANSWER landed after. A request issued before a
compaction, whose answer happens to land after, is not an instance of "a
crossing after a compaction yields another" at all — check 5 was never
actually shown here. It is shown for real below, in "M3, continued again".

**Codex's own non-compliance, investigated rather than left open.**
Milestone review of M3, finding B4e: this section originally claimed five
real trials across four wordings; that overclaims both counts. Only three
request wordings were actually tried (the plain ask; "this is a direct
instruction, not background context"; the same with
`model_reasoning_effort="high"`), not four — the fourth item on the
original list is the shipped text itself (the "your response is not
finished" completion framing), not a fourth distinct wording tried
alongside the others. Of the real trials run, two still have their
evidence retained on disk: one single-exchange trial against the shipped
text (`tests/memory_checkpoint_codex_real_model.py`, one request, not
answered) and the default-configuration compaction session above (two
requests, neither answered). The other single-exchange wordings' own
evidence is no longer retained, so they are UNVERIFIABLE, not confirmed
either way — the finding below rests on the two retained trials alone
(three requests total, none answered), which is sufficient for the lead's
opt-in decision ("M3, continued again", below) without the others. The
rollout of the retained trials shows why Codex's own delivery differs from
Claude Code's: the `Stop` hook's `reason` arrives as a distinct conversation
item type, `HookPrompt`, wrapped in `<hook_prompt hook_run_id="...">` with
its own content HTML-escaped — the escaping was the first hypothesis and
was ruled out directly (the shipped delimiters and placeholders use no
`<`, `>` or `&` at all, confirmed delivered unescaped in the rollout, and
compliance still did not follow). Whether the model treats a `HookPrompt`
item as advisory by Codex's own design, or simply did not engage this
particular ask, the retained trials do not distinguish -- recorded as a
client limitation, not chased with a further real trial. The kit's own completion-check feature
sends its own nagging text through this exact same path on Codex; its own
native suites are fixture-only (`tests/completion_stop_native.py`,
`tests/mandate_completion_native.py`, `tests/runtime_completion_native.py`,
each `paid: False`), so whether a real Codex model acts on THAT text was,
and remains, equally unestablished — named here as a related, out-of-scope
finding for whoever owns that feature, not investigated further by this
milestone.

**What a real session experiences once this merges** was stated here and
was wrong on all three clients (milestone review of M3, finding B3): the
threshold named (450,000, half of a 900,000 default later itself
corrected to 200,000/100,000, B1 below); the off switch named
(`MRCALL_KIT_SESSION_MEMORY=off`, which collided with the router's own
unrelated off-switch of the same name and so never actually worked for
the checkpoint on this machine, B3a below); and OpenCode's own real
behaviour (the model-limit read never actually worked on the installed
2.5.0 at all, so OpenCode's checkpoint did not fire at default
configuration either, contrary to what this paragraph said, B3b below).
The corrected, truthful account, per client, is in `docs/memory.md`,
"What a real session on this machine actually gets, per client, today".

`tests.test_supervision_harness`'s own `ModuleNotFoundError` (reported as
"pre-existing" above) is not a defect in the kit: the file does not
import `supervision_fixture` through its own package (it is a bare,
top-level import), so it depends on being run with `tests/` itself on
`sys.path` — `cd tests && python3 -m unittest test_supervision_harness`
passes clean (4/4), confirmed on this branch, untouched by this milestone
either way (`git diff` against main's own tip is empty for both files).
The earlier report's own batched invocation (`python3 -m unittest
tests.test_supervision_harness` from the repository root, alongside other
suites) does not give that file what it expects; no code change was made.

The full memory, CLI, native-fixture and supervision suites (176 cases,
the one file above run its own correct way) pass with every change in
this continuation in place.

### M3, continued again: the lead's two decisions before the milestone review

**Codex's checkpoint is now opt-in, off by default.** The lead decided
this directly from the compliance evidence above: of the real trials
claimed, the two still retained on disk both recorded zero compliance
(three requests total, none answered — "M3, continued a third time"
below corrects the trial count itself), meaning a bare `recall on codex`
would cost the operator one real extra turn per crossing and record
nothing. The
arithmetic, the request text and the extraction stay exactly as built —
`checkpoint.codex_checkpoint_enabled`, read only at the one call site in
`_emit_checkpoint_request_if_due`, is the entire change: Codex's own
`decide_from_store` is never even invoked unless
`MRCALL_KIT_SESSION_MEMORY_CODEX_CHECKPOINT=on` is set. `recall status`
still reports Codex's own resolved threshold (so the number is visible
even while it is dormant) alongside a plain `enabled: false`. Four new
deterministic tests cover the gate directly, including an end-to-end call
through `_emit_checkpoint_request_if_due` itself confirming it prints and
records nothing by default and fires normally once opted in; the existing
zero-spend and real-spend Codex scripts were updated to set the opt-in,
since each is deliberately exercising the gated path.

**One more avenue, tried and reported either way, before settling it.**
Does Codex comply when the request arrives as `UserPromptSubmit`'s own
`additionalContext` instead of `Stop`'s `HookPrompt`-wrapped `reason`? A
real, already-working production hook on this machine
(`~/private/octopus/trading/.codex/hooks/decision.py`) uses exactly that
shape (`{"hookSpecificOutput": {"hookEventName": ..., "additionalContext":
...}}`) successfully, so the shape itself is not in question. Two real
trials were spent, both against the real interactive TUI (the only mode
where a typed prompt is `operator`-origin at all): the first found the
`UserPromptSubmit` hook fired correctly but its own subprocess did not
receive `MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS` from the launch
environment at all (confirmed: replaying the exact same `decide_from_store`
call by hand, against the same store, with the override passed
explicitly, answered `due: True`); the second hardcoded the override
inside the hook script itself, bypassing environment inheritance
entirely for that one value, and still saw `decide_from_store` answer
`due: False`. A free, zero-spend fixture check (`codex exec`, not the
TUI) confirmed custom environment variables DO reach a `UserPromptSubmit`
hook correctly in that mode, narrowing the inconsistency to the
interactive TUI's own hook-launch path specifically — a real, pre-existing
Codex background daemon was found running throughout (unrelated to this
session, the operator's own ordinary use, confirmed untouched). Both real
trials are therefore inconclusive, not a second non-compliance finding:
neither ever delivered a due request to the model at all, so Codex's own
compliance with THIS delivery point remains untested. At the two-trial
cap the coordinator set, this was not pursued further; a third trial,
with every value the decision needs hardcoded into the hook script with
no environment dependency at all, would be the next step if this question
is reopened.

**The after-compaction delivery "regression" was a confound, not a
defect — corrected above and in `docs/memory.md`.** Diagnosing it
directly (rather than noting it and moving on, as asked) found the real
cause before reaching for a fix: the compaction check's own session ran
entirely through `codex exec`/`exec resume`, whose prompts are never
`operator`-origin, so `after_compaction_slice` had nothing to show
regardless of whether Codex delivered anything. A dedicated diagnostic
against the real interactive TUI, repeating the M2 addendum's own
0.174.0 method (a low `model_auto_compact_token_limit`) on 0.175.0,
found `SessionStart` firing with `source="compact"` and delivering the
full after-compaction text correctly, across two real compactions in one
session, with real `operator`-origin messages inside it. No kit change
was needed; the measured-support table and this plan's own earlier
paragraph are both corrected rather than left stating a regression that
turned out not to be one.

Secrets handled throughout this continuation: every real trial above
copied the operator's own `auth.json` into an isolated, disposable
`CODEX_HOME` and never the real one; every copy was deleted again once
each trial's own result was captured, confirmed by a repeated `find` for
`auth.json` under every scratch directory this continuation used,
finding none left. Every tmux session used its own private socket
(`-L m3codexdiagnose`, `-L m3codexups`), killed at the end of each
script; the operator's own long-running Codex processes and background
daemons, present throughout and confirmed unrelated, were never touched.

### M3, continued a third time: the milestone review's five findings, repaired

The milestone review returned REVISE on its first pass (`review-1.txt`),
naming five blocking findings (B1-B5) and two unverified items with a
cheap check available. Each was verified against the review's own
reproductions before being repaired; all are now corrected in
`docs/memory.md`, "The checkpoint", and in this plan above.

**B1, the Claude default.** Verified: `sqlite3 ... mode=ro` against the
four real project stores confirmed the review's own count (43 real
automatic Claude Code compactions, smallest 202,575). Repaired:
`CLAUDE_DEFAULT_WINDOW` is now 200,000 (threshold 100,000) — the largest
round number below that smallest real reading, derived in
`shared/memory/checkpoint.py`'s own comment and `docs/memory.md`.

**B2, the store-layout bump.** Verified: reproduced the review's own
`LayoutMismatch` against a copy of a real store at user_version 2.
Repaired: `shared/memory/store.py`'s `open_project_db` now migrates a v2
store to v3 automatically and additively, before the mismatch check —
`sessions` gains its two new columns by `ALTER TABLE ... ADD COLUMN`
(NULL for every existing row); `checkpoints` is recreated under the v3
shape with every v2 row copied across under a synthetic, unique
`'legacy-' || rowid` turn_id; `checkpoint_requests` is created empty.
Proven on read-only `.backup` copies of all four real stores (never the
real files): every pre-existing table's row count is identical before
and after, for every one of `hb` (2,139 messages, 308 turns), `mrcall-
ai-kit` (4,231 messages, 5 `after_compaction_deliveries`), `mrcall-cs`
(725 messages) and `octopus` (14 messages, 2 deliveries); the public
`open_project_db` entry point was exercised directly, not only the
private migration helper.

**B3a, the off switch.** Verified: the operator's real
`~/.claude/settings.json` does set `MRCALL_KIT_SESSION_MEMORY=off` for
the router's own reason, confirmed by reading it (read-only). Repaired:
the checkpoint now reads its own `MRCALL_KIT_SESSION_MEMORY_CHECKPOINT`,
renamed from `checkpoint.memory_off` to `checkpoint.checkpoint_off`; a
new regression test confirms the router's own variable no longer has any
effect on it. M1/M2 behaviour under the router's variable is unchanged —
nothing else in this repository reads `MRCALL_KIT_SESSION_MEMORY` except
`claude/scripts/router-hook.py` itself.

**B3b, OpenCode's model limit.** Verified, zero-spend, against the
installed 2.5.0 binary in an isolated home: the original method
(`ctx.session.get()` for `model`, `ctx.client.config.providers()`) fails
exactly as the review found — no `model` field on `GET /api/session/:id`,
and `ctx.client` itself undefined on this version's plugin `ctx`.
Probed (same isolated home, same fixture provider) for a real source:
the `context` hook's own `input.model` carries `{id, providerID}`
directly, and the top-level `ctx.model.list()` (confirmed present) lists
every configured model with its own `limit.context`. Repaired:
`opencode/plugins/memory.ts`'s `modelContextLimit` now matches
`input.model` against `ctx.model.list()`. Proven native WITHOUT the
threshold override (`tests/memory_checkpoint_opencode_default_native.py`,
new): a fixture model with `limit.context: 200000` resolves threshold
90,000 and fires for real. The same probe found the operator's own real
default OpenCode model (`opencode/big-pickle`, the real, built-in
`opencode` provider) already present in that same real catalogue with
`limit.context: 200000`.

**B4, the record.** Corrected throughout this plan and `docs/memory.md`:
the fourth real Claude crossing's request-before/answer-after-compaction
ordering (B4b); check 5's own claim, which was never actually an instance
of re-arming after a compaction (B4a) — and is now shown for real, below;
every stale 400,000/`default-unconfirmed`/"did not run" passage (B4c);
M3's own real token spend against this plan's table, not reported before
(B4d, "Order and spend" above: 4,502,086 input-side tokens and 5,439
output tokens for Claude Code's real trials across the whole milestone,
read from the real sessions' own `usage` records; Codex's own real-trial
total is not reconstructable, its session evidence not retained); the
CHANGELOG's "two delivery points" (only one delivery point, `Stop`, ever
recorded compliance data; `UserPromptSubmit` never delivered a request at
all); and the Codex trial count (B4e, `docs/memory.md` and above: three
wordings tried, not four, and only two of the real trials have retained
evidence).

**Check 5, shown for real.** `tests/memory_checkpoint_claude_real_compaction_twice.py`
(new) drove a real `claude-opus-5-5` session through two real automatic
compactions, `CLAUDE_CODE_AUTO_COMPACT_WINDOW` set to a real, lowered
client value (never the kit's own override). A first attempt at the
client's own documented minimum (100,000) with ~40,000-token turns
reached both compactions inside three turns without ever showing
re-arming — each turn's own growth raced past both the checkpoint
threshold and the real compaction point before any `Stop` call landed in
between, a real limit of a Stop-only checkpoint against fast, coarse
growth worth recording on its own. A second attempt, window 150,000 with
~8,000-token turns, 17 turns total: a first checkpoint request (context
81,224, threshold 75,000) answered before the first real compaction
(`pre_tokens` 116,769, `post_tokens` 9,330); a second request (context
95,896) recorded genuinely AFTER that compaction, re-armed from its own
9,330-token baseline, itself answered (context 96,733) before the second
real compaction (`pre_tokens` 118,197, `post_tokens` 9,477). Both
hand-offs complete. Re-arming after a real compaction is now confirmed,
natively, for real, on Claude Code.

**B5, the per-tool-call cost.** Verified: profiled `_do_hook` for
`PostToolUse` against a copy of the real, 2.7 MB `~/.claude/history.jsonl`
— `importer._load_prompt_history` (always run first, unconditionally,
by the old `import_session` call) alone cost 0.301 of 0.364 total
seconds, regardless of whether the session file itself had changed at
all. Repaired: a new `importer.peek_live_occupancy` refreshes only
`sessions.last_context_tokens`/`last_context_window`, from the session
file's own existing incremental cursor, never prompt history, never
messages/turns/compactions; `_do_hook`'s `PostToolUse` branch now checks
the off-switches (plain env reads) before opening any file at all, and
calls this instead of the full `import_session`. Measured again, same
real history file: about 7ms in-process when the checkpoint or the
mid-turn opt-in is off (no SQLite touched at all); about 0.10-0.15s
when the checkpoint is on and genuinely decides — down from 0.28-0.81s,
close to the ~0.08s floor this script's own module imports already cost
on every other registered event. `recall on claude` keeps registering
`PostToolUse` by default on this evidence -- reversed by the milestone
review's own round 2, finding R1 ("M3, continued a fourth time", below):
measured again as a real subprocess rather than in-process, the actual
per-call cost is 0.09-0.22s, not the ~7ms this paragraph measured, and
`register.py` now registers `PostToolUse` only when the mid-turn opt-in is
already on.

Answering B5 also surfaced a new finding while addressing the review's
own unverified item ("whether a real Claude model's mid-turn hand-off
lands where extraction looks"): two real trials
(`tests/memory_checkpoint_claude_real_posttooluse.py`, new), same prompt,
one tool call, the checkpoint delivered through `PostToolUse` right
after the tool result, both got the real API refusing the turn outright
— `"Opus 5.5's safeguards flagged this message ... Details:
[reasoning_extraction]"` — before any reply was produced to classify as
compliant or not. This is a more serious, different risk than B5's own
cost finding: a real session crossing the threshold mid-turn could have
that whole turn fail with an API error, not merely answer slowly. The
Stop-based delivery has no such finding anywhere in this record. Lead
decision, mirroring the Codex opt-in precedent: Claude's own mid-turn
request is now opt-in, off by default
(`MRCALL_KIT_SESSION_MEMORY_CLAUDE_POSTTOOLUSE_CHECKPOINT=on`), the hook
registration itself unaffected at this point (cheap, B5 above) -- also
reversed by round 2's own R1, below: the hook registration becomes opt-in
too, once B5's own 7ms figure turned out to leave out real subprocess
cost. Stop's own delivery needs no
such switch. The review's own unverified question — whether the hand-off
lands correctly inside the turn's own final answer — remains open for
Claude Code specifically because no real mid-turn reply was ever actually
produced to check; the fixture-only check
(`tests/memory_checkpoint_claude_posttooluse_native.py`) still shows the
extraction itself works once a reply exists.

The other unverified item — whether a Claude subagent's own tool call
could carry the PARENT session's own id and so consume or mis-trigger its
crossing — was attempted zero-spend, against a loopback fixture scripting
the real "Agent" tool (the installed CLI's current name for a subagent
spawn; `claude --help` confirms real subagent types including
`general-purpose`). The attempt was abandoned, not completed: the
subagent's own "request," as logged by the fixture's own HTTP server,
carried this actual session's own real system-prompt content (this exact
conversation's own `AGENTS.md`/attribution/`gitStatus` text, not an
isolated test's invented one), showing that the installed "Agent" tool on
this machine does not route a subagent's own turns through the
configured `ANTHROPIC_BASE_URL` loopback at all — it reaches real,
internal agent-spawning infrastructure instead. Continuing to probe it
from a "zero-spend disposable" test risked a real side effect, so the
attempt was stopped immediately and its evidence deleted. This item
remains unverified; a safe way to check it would need the operator's own
real subagent infrastructure, not a disposable fixture. For the hook events
around a compaction the question is settled: a subagent's calls carry the
parent's session id plus `agent_id`
([memory contract](../memory.md#measured-support)).

Checked local main before this repair: it had not moved (still `91b11fd`,
the same tip the milestone review itself measured against), so no rebase
was needed at that point. Milestone review of M3, round 2, finding R2:
main DID move later, to `e32e36f` (one commit, touching CHANGELOG.md,
docs/documentation-harness.md, shared/scripts/doc-check.py and two test
files, none overlapping this milestone's own changes), and the branch
was rebased onto it before the round-2 repair below, with no conflicts.
The full `tests/test_memory_checkpoint.py` (39 cases) and
`tests/test_memory_core.py` (94 cases) suites, every zero-spend native
fixture script (`memory_checkpoint_claude_native.py`,
`_below_threshold_native.py`, `_codex_native.py`,
`_opencode_native.py`/`_opencode_default_native.py`,
`memory_opencode_native.py`), and the real native
`memory_checkpoint_claude_posttooluse_native.py` and
`memory_checkpoint_codex_native.py` all pass with every repair above in
place, both before and after that rebase.

### M3, continued a fourth time: the milestone review's round 2 and round 3

Round 2 (`review-2.txt`) returned REVISE with two blocking findings and three
non-blocking points.

**R1, the mid-turn hook's own default registration and its measured cost.**
The reviewer measured the real hook command as a subprocess, the way Claude
Code actually runs it: about 0.10-0.12s with the mid-turn request off, about
0.14-0.26s with it on, against a bare `python3` startup of 0.02-0.04s — the
7ms figure `docs/memory.md`, the CHANGELOG and `register.py`'s own comment
all gave was measured in-process only, leaving out interpreter startup and
this module's own imports. Registering `PostToolUse` unconditionally cost
real, synchronous delay on every tool call for a request that was off by
default anyway. Repaired: `register.py`'s own `claude_events()` now
registers `PostToolUse` only when
`MRCALL_KIT_SESSION_MEMORY_CLAUDE_POSTTOOLUSE_CHECKPOINT` is already `on` at
the moment `recall on claude` runs; `mutate_json` also removes an entry the
kit registered earlier for an event no longer expected. The stale 7ms
figures are corrected to 0.09-0.22s throughout.

**R2, two false statements.** (a) The same stale cost figure as R1. (b) This
plan's own rebase paragraph (below, "M3, continued a third time") claimed
main had not moved and so needed no rebase; main had in fact moved to
`e32e36f`, and the branch was rebased onto it. Both corrected.

**N1, the OpenCode plugin's unbounded wait.** The `context` hook's own
`run()` call, which imports/slices the store before every model request,
had no timeout: a genuinely stuck process would hold up the model request
it precedes indefinitely. Repaired: `opencode/plugins/memory.ts`'s own
`RUN_TIMEOUT_MS` (5000, matching `shared/scripts/doc-check.py`'s own
`MEMORY_SLICE_TIMEOUT`) kills the process and resolves as if it had failed
outright (empty text, nothing injected) instead of hanging the turn;
`tests/test_memory_opencode_run_timeout.mjs` covers it.

**N2, round-2 evidence outside the evidence root.** The builder's own round-2
real trials lived under `/tmp`; the reviewer copied them to
`~/.local/state/mrcall-ai-kit/memory-probes-20261207/claude-m3/round2-evidence/`
before round 3.

The reviewer's own non-blocking questions (how often the checkpoint fires at
100,000 tokens; what a session sees if the Stop request is refused; the
OpenCode per-request cost) are answered in `docs/memory.md`, "Frequency",
"Claude's own mid-turn request is opt-in", and "Limits".

Round 3 (`review-3.txt`) confirmed both R1 and R2 closed by direct
reproduction (`recall on claude` with and without the opt-in, in an isolated
home; `git merge-base` against `e32e36f`), read the new "Frequency" section
for accuracy (its counts agree with the reviewer's own independent replay:
153 requests at the time, about 3.5 per cycle, 41 in the heaviest session
against 90 turns), confirmed the OpenCode timeout bound natively, and
returned APPROVED. Its own non-blocking notes: a one-time SQLite "database is
locked" race during a version-2-to-3 migration under concurrent first opens
(self-repairing, not blocking; addressed at merge, below); the mid-turn
opt-in is read in two places, now stated as such in `docs/memory.md`; an
empty foreign hook-event array is now deleted by `recall on`'s own cleanup,
widening what it touches but changing nothing live; the reviewer's own
further round-2 real-trial evidence (two Stop-path comparison trials) was
still in `/tmp` at that point, since copied into
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/m3/round2-reviewer-evidence/`
during the session-close repair below.

### M3: milestone review and merge

A fresh reviewer returned REVISE twice and APPROVED on its third round; its
three reports and the builder's reports are kept under
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/m3/`. After the
approval the migration of a version-2 store takes its write lock at once, so
several processes that open one store together all succeed. The branch is
merged, and on the maintainer's machine the six project stores are at layout
version 3 with their rows kept. There `recall status` shows Claude Code's
request point at 100,000 tokens, Codex's checkpoint off, no mid-turn hook
registered and no hook failure. The first import of the meta repository's
store after the merge met a Codex rollout of an older client whose messages
carry no id; the reader derives a stable id for such a message. A complete
checkpoint from a real Claude Code session is now recorded (the
`checkpoints` row the mrcall-ai-kit store holds at 2026-12-09 16:22:45 UTC,
`missing_fields_json: []`, 48 seconds after the merge commit); `recall
status` shows `"checkpoints": {"claude": 1}`. Not yet observed: an OpenCode
round trip with a real model, and the week of use that check 8 asks for.

### M3, session-close repair: the critic's report, repaired

A documentation-critic pass over the merged M3 (`critic-report-1.txt`, kept
under `~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/
session-close-20261209-m3/`) found 8 stale claims, 5 unverifiable claims,
story passages that belonged only in this execution evidence, and three
out-of-scope notes. Repaired by `execute`, each finding checked directly
rather than taken on trust:

- The three contradicting code comments in `shared/memory/checkpoint.py`
  (`CLAUDE_POSTTOOLUSE_OPT_IN_ENV`'s own "register.py keeps registering
  PostToolUse itself"; `CODEX_CHECKPOINT_OPT_IN_ENV`'s "five real trials ...
  all five"; Native D's "four wordings") are corrected to match
  `register.py`'s own conditional registration and the retained-evidence
  trial count already recorded above.
- The frequency replay is now a real script
  (`replay_checkpoint_frequency.py`, kept under this review's own `m3/
  frequency-replay/` directory with its output), not an unverifiable claim:
  run read-only against this machine's own stores as of 2026-12-09, it
  gives 202 requests across 63 automatic Claude Code compactions in 12
  sessions, about 3.2 per cycle (more compactions have landed since the
  review's own count of 153/44/9; `docs/memory.md`, "Frequency", carries the
  current figures).
- The Codex reader's derived-id fix (CHANGELOG, this plan's own M3 section)
  is reproduced directly: a worktree checked out at the parent of the fix's
  own commit, given the same no-id fixture record the committed test uses,
  raises `sqlite3.IntegrityError: NOT NULL constraint failed: messages.
  msg_id` through the real `importer.import_session` call; the fixed code,
  run the same way, imports the two no-id messages cleanly.
- The round-2 milestone reviewer's own further real-trial evidence
  (`memory_checkpoint_claude_real_posttooluse-2ykr3g17`/`-jc9ma0wy`, with
  their session files) is copied from `/tmp` into `~/.local/state/
  mrcall-ai-kit/reviews/session-memory-20261206/m3/round2-reviewer-evidence/`.
- A non-interactive Claude Code run (`claude -p`/`--print`) is confirmed,
  natively, to get the same `Stop`-hook block as an interactive session
  today (`tests/memory_checkpoint_claude_native.py`'s own evidence: the
  session file's `"entrypoint":"sdk-cli"`, the captured stdout holding the
  hand-off block instead of the model's first-turn answer), establishing
  the headless-run risk `docs/memory.md` now documents. The fix --
  `store.session_front_end`, `checkpoint.claude_session_is_headless`/
  `claude_headless_checkpoint_enabled`, and the new gate in
  `_emit_checkpoint_request_if_due` -- is covered by eight new cases in
  `tests/test_memory_checkpoint.py` (47 total, up from 39), and every
  existing zero-spend and real-spend script that deliberately drives
  `claude --print` now sets the new opt-in so it keeps exercising the
  checkpoint path unchanged.
- `docs/memory.md` and this plan's own M3 milestone section, "Order and
  spend" and "M3: milestone review and merge" are reconciled to state the
  present only, with the review history moved here (this section and "M3,
  continued a fourth time" above); `docs/active-context.md`'s own
  "unresolved" line is corrected to match.
- The two unverifiable claims reworded rather than verified: `docs/
  memory.md`'s "Order and spend" no longer claims Codex's own real spend is
  "clearly smaller" than Claude Code's -- it is unknown, not merely
  smaller; the "Measured support" table's Claude Code cell for "Inside a
  turn" no longer claims the mid-turn hand-off is confirmed against a real
  model -- both real trials reached the API and were refused before a
  reply, which shows the request arrived, not that a reply lands where
  extraction looks.

The memory, checkpoint, reader and CLI suites, the zero-spend native
checkpoint scripts and the mechanical gate all pass with every change
above in place; see the repair report for the exact commands and output.

### Startup health advisory

Added, by `execute`: `memory.slices.startup_health`, called from inside
`startup_slice` so `recall slice startup` carries a `"health"` list (never
left in the member once `doc-check.py`'s `check_memory_startup` moves it into
`advisories.memory`) whenever a recent `hook.log` failure, a client's own
hook/plugin registration gone missing since the kit's activation flag was
set, or a session-file finding that means a record was actually lost applies;
silent otherwise. Two designs were tried and rejected before the one that
shipped, both from running the check against the maintainer's own real
stores read-only: windowing the findings check on the catalog row's own `at`
(when it was recorded) read 24 months-old, already-inert findings from the
first-ever historical import of Codex's whole history as "recent" for a
week; windowing instead on a live `stat` of the session file itself then
misread a currently-growing file (one old, already-consumed bad line, file
still being appended to today) and a Codex rollout Codex's own retention had
just recompressed (resetting its mtime) as "recent" too. The shipped design
keeps the catalog `at` window but excludes the one finding kind
(`unparsable-line`) every real instance on the maintainer's machine traced to
either cause, keeping `unreadable` (minus its own benign `vanished before
read` detail) and `unfamiliar-record-type`, the one a client's own format
change would actually produce.

Real evidence, read-only, against the maintainer's own stores (2026-12-09):
`doc-check.py --startup --json` run against this repository and against the
containing meta-repository both carry no `advisories.memory` key at all;
`memory.slices.startup_health` called directly against both projects' real
stores, with `MRCALL_KIT_HOME` set to the real installed kit so
`register.state()` reads the real client configuration, answers `[]` for
both, in under 3ms each. Timing the full `recall slice startup --json` call
and `doc-check.py --startup --json` before (a copy of `main`'s own
`shared/scripts/session_recall.py` and `shared/memory/slices.py`, with every
other sibling file unchanged) and after this change, five runs each against
this repository's own real store: both land at 0.8-1.1s, the budget-bounded
prompt-history import this call already paid before this change; the health
check itself added nothing measurable. The 22 new `StartupHealthTests` cases in `tests/test_memory_
core.py` cover each condition and silence directly; a new end-to-end test in
`shared/scripts/tests/test_doc_check.py`, through the real `recall` entry
point (not the fake stand-in the rest of that test class uses) with a
temporary home and store, shows the hook-failure advisory appear once a
failure lands inside the 24-hour window and stay absent for one 48 hours
old. `python3 -m pytest tests -q` passes in full with every change above in
place: 654 passed, 28 skipped (the real-spend/native scripts this suite
already skips without their own separate opt-in), 0 failed.

### Startup health advisory, milestone review 1: six blocking findings, repaired

A fresh review returned REVISE, by sandbox runs of this change's own real CLI against copied
real stores (its own report kept beside this plan's evidence directory). Repaired by `execute`:

1. Excluding `unparsable-line` outright hid the exact case this advisory exists for -- a sandbox
   session file written as pretty-printed JSON stored no message and stayed silent. The kind now
   counts once per distinct file, never per bad line, when `_file_produced_no_messages` confirms
   that file's own session has no message in any project that fully (`status='complete'`)
   scanned it; a `files` row that never resolved a working directory at all -- the wholly garbled
   case, by construction, since the belonging test the status itself depends on reads that same
   destroyed content -- counts without needing a complete scan anywhere. OpenCode's own reader
   emits no finding at all, documented as a gap this check does not close.
2. and 3. Registration loss was detected only when partial, and a deliberate `recall off
   opencode` warned forever: both traced to the kit's own activation flag recording one time for
   the whole kit, never which client was turned on. `register.py` gained a small, additive
   per-client record (`record_activated_clients`/`clear_activated_clients`/
   `read_activated_clients`, written only by `recall on CLIENT`/`recall off CLIENT`) kept
   deliberately small and local to avoid a concurrent stream also touching `register.py`/
   `importer.py`. A client already in that record is trusted completely, on or off; one absent
   from it (every installation active before this record existed, for exactly that client) falls
   back to "currently fully registered, or this project's own store already shows real prior
   activity" -- closing for good the moment that client is next named by `recall on`/`recall off`.
4. An unreadable `hook.log` (mode 000) counted as zero failures in both the advisory and `recall
   status`. `recent_hook_failures` now answers `0` only for a genuinely missing file
   (`FileNotFoundError`); any other read error propagates, becoming one advisory sentence and,
   in `recall status`, a `recent_failures` string naming the error rather than a false `0`.
5. `shared/commands/doc-start.md` and its Codex copy still said a `memory` advisory means the
   call failed or was slow; both now also name the health check.
6. `docs/memory.md`'s own description was rewritten to match the repaired code exactly (total or
   partial loss, the legacy fallback, and the NOTHING-at-all findings rule above), and the two
   absolute home paths in this plan's own evidence paragraph above were replaced with generic
   wording -- the only ones this plan had ever carried.

Caching: the real catalog's own 24 `unparsable-line` findings span 13 distinct files across six
of the maintainer's own projects; checking each uncached cost ~190ms (measured, real stores,
read-only). `_recent_lost_findings` now opens each project's store at most once per call
(`project_conns`, closed by its own caller), measured at ~40-60ms for the same real data --
still the largest single share of this health check's own cost, kept because it is small next to
the budget-bounded import `recall slice startup` already pays beside it. Real silence, re-
verified read-only after every repair: `memory.slices.startup_health` against both of the
maintainer's own real projects answers `[]` in under 0.1s each; `doc-check.py --startup --json`
against both, through the real but not-yet-upgraded installed `recall`, still carries no
`advisories.memory` key, confirming the repaired code stays backward compatible with what the
maintainer's machine runs today. A fresh set of real-CLI tests, through `recall on`/`recall off`
and the real importer, covers each of the six findings directly (`shared/scripts/tests/
test_doc_check.py`, `tests/test_memory_core.py`). `python3 -m pytest tests -q` passes in full
with every repair above in place: 671 passed, 28 skipped, 0 failed.

### Startup health advisory, milestone review 2: two more blocking findings, repaired

A second fresh review returned REVISE, confirming all six round-1 findings fixed and naming two
new ones, plus an unreproduced observation (its own report kept beside this plan's evidence
directory). Repaired by `execute`:

1. The legacy fallback for an installation with no per-client activation record read "this
   project's store holds a session from this client" as evidence of activation; every import
   fills the store from every client's own session files regardless of whether that client's
   hooks were ever registered (the default `recall on` deliberately leaves Codex out), so an
   operator who used Codex without ever running `recall on codex` got warned on every startup
   that the kit was activated. Per the coordinator's own decision, the health check stays
   strictly read-only: a client with no entry in the record is now never reported, on any
   evidence. `register.py` gained `seed_activated_clients`, called only from a path that already
   writes -- a hook entry, `recall on`/`recall off` (before it processes its own targets, so
   every OTHER client gets a decided entry too), and `recall import` -- filling in, once, any
   client still missing an entry from that client's own CURRENT registration, never the store.
2. `unparsable-line` still only caught a file with ZERO stored messages, missing a file that
   gave ONE message before its own format changed mid-stream and lost everything after
   (reproduced: 1 message, 607 findings, silence). The rule is now "strictly more bad lines than
   messages produced", not "zero messages" -- zero already satisfies "more than", so the
   original case stays caught; a first attempt at "at least as many" instead of "strictly more"
   produced a new real false positive (three of the maintainer's own 13 flagged files are tiny
   sessions where the count ties, 1-for-1 twice and 3-for-3 once), found and corrected before
   reporting real silence. OpenCode's own reader, which emitted no finding at all, now also
   reports one: a user message whose own `text` field is missing (a moved or renamed field)
   stores empty and is counted unconditionally. The code comment and `docs/memory.md` are
   corrected to state these exact rules and their own remaining limits (OpenCode fields beyond a
   user message's own text, and any Claude Code/Codex field change inside an otherwise-parseable
   record, both stay silent), with no claim that store contents show prior activity and no
   history wording about the per-client record.

Also checked, unreproduced by the review: the findings check now opens OTHER projects' own
stores to resolve a flagged file's message count, through `store.open_project_db`, which
auto-migrates a real version-2 layout (a write) and raises `LayoutMismatch` for an older one --
neither belongs in a read-only lookup a startup check of ONE project performs on a DIFFERENT
one. Reproduced with a real version-2 store (the same fixture `LayoutMigrationV2ToV3Tests`
uses) standing in for the other project, confirmed it raised; fixed with
`_open_other_project_readonly`, a plain SQLite `mode=ro` connection that cannot write under any
circumstance and simply declines a layout it does not already match, never migrating or
raising. The other project's own `user_version` is asserted unchanged before and after.

Real evidence, read-only, re-verified after every repair: `memory.slices.startup_health` against
both of the maintainer's own real projects answers `[]`, now in under 10ms each (the lighter,
non-migrating connection costs less than the heavier one it replaced). Timing the full `recall
slice startup --json` call, five runs against the real `mrcall-ai-kit` store: 0.80-0.89s,
unchanged from before this round's repairs. New real-CLI tests cover both findings and the
cross-project fix directly, including through a real hook entry, real `recall import`, and a
real Codex rollout import with Codex never activated (`shared/scripts/tests/test_doc_check.py`,
`tests/test_memory_core.py`). `python3 -m pytest tests -q` passes in full with every repair
above in place: 684 passed, 28 skipped, 0 failed.

### Startup health advisory, milestone review 3: four more blocking findings, repaired

A third fresh review returned REVISE, confirming every round-1 and round-2 reproduction still
holds and naming four new blocking findings, plus the N3 non-blocking observation it asked to be
checked anyway. Repaired by `execute`:

1. The test suite itself wrote the per-client activation record into the maintainer's own real
   kit home, recording Codex as off although it is genuinely registered there, because two test
   classes (`FirstImportProgressTests`, `LayoutVersionMigrationTests` in `tests/
   test_memory_core.py`) built their own subprocess environment from `dict(os.environ,
   CODEX_HOME=..., MRCALL_KIT_MEMORY_HOME=...)` without ever overriding `MRCALL_KIT_HOME`, a
   pre-existing gap `register.py`'s own always-raw-`os.environ` reads turned into an active
   write hazard once seeding (round 2's own fix) gained a write path. Both classes now set
   `MRCALL_KIT_HOME` to their own temporary directory. A new session-scoped `tests/conftest.py`
   fixture snapshots the real kit home's own file list, size and mtime once before the whole run
   and once after, failing loudly on any difference, as an independent backstop against a future
   test introducing the same gap; a second, explicitly named guard test inside `tests/
   test_memory_core.py` does the same within that one file. The maintainer's real record, found
   already written by the review, was removed by the review itself and stays removed.
2. Two separate problems in the rule for a session file's own unparsable lines. First, each bad
   line was numbered relative to the READ that found it, not to the file (`shared/
   session_scan.py`, `shared/memory/codex_reader.py`), so a file a hook imports one turn at a
   time recorded far fewer distinct bad lines than the same content read in one bulk import
   (reproduced by the review: 31 against 639) because `store.record_finding`'s own
   de-duplication collapsed lines that happened to share the same RELATIVE position across
   separate reads. Both readers now carry the file's own true, absolute line count across calls
   (`session_scan.py`'s `line_count`, `codex_reader.py`'s `raw_line_count`), confirmed directly
   against both readers across two separate calls, and confirmed the verdict no longer depends
   on import granularity through the real importer, turn by turn against one bulk read of the
   same content. Second, even with the count fixed, comparing the bad-line count to the WHOLE
   FILE's own message count cannot catch a format change LATE in a long session, since the
   messages before it always outnumber whatever came after however severe the loss. Replaced the
   whole-file ratio with adjacency: a file counts once, never once per bad line, when it produced
   no message at all, or when at least two of its own bad lines sit on lines next to each other
   in the file (`slices._has_consecutive_lines`) -- a reader failing twice right in a row is not
   the same shape as the rare, isolated bad line real evidence ties to a one-off write race or a
   long-closed file, and unlike a ratio this does not dilute as the session grows. Re-verified
   read-only against the real catalog: `startup_health` still answers `[]` for both of the
   maintainer's own real projects.
3. OpenCode's own `empty-message` finding fired whenever a user record's computed text came out
   empty, which also caught a record whose `text` key is genuinely present and blank -- real
   data: 4 of the maintainer's own 1061 real v2 user records, months old, not a format change.
   `opencode.py` now fires only when the `text` key is absent, or present but not a string;
   re-read of all 221 real OpenCode sessions now gives zero `empty-message` findings, where it
   gave 4 before this fix, matching the review's own real count exactly.
4. `docs/memory.md` corrected on five points: reading a slice, `recall status`, or `doc-check
   --startup` never seeds the activation record, only a hook entry, an explicit `recall on`/
   `recall off`, or `recall import` do; a client whose registration was already gone before the
   very first write-capable path ever ran is seeded `false` indistinguishably from one that was
   simply never activated, and this is now stated as a permanent, unclosable limit -- neither the
   kit's own `memory.on` flag nor the hooks present for the other clients are evidence either way
   for this one; the OpenCode wording changed from the finding firing on "missing" text to firing
   only on an absent or non-string field; the unparsable-line rule is described as the adjacency
   rule above, replacing the ratio description the code no longer computes; and a bare `recall
   off` is described accurately as clearing all three clients, Codex included, rather than
   mirroring a bare `recall on`'s own smaller default.

Also checked, the N3 observation the review did not reproduce: a first-ever seed from a hook and
an explicit `recall on X`/`off X` each read, modify and write the whole activation-record file,
so a seed that read the file before a concurrent explicit write and then wrote after it could
silently overwrite that write with a stale copy -- a lost update. `register.py` now holds an
exclusive lock, on a separate lock-file path (never the JSON file itself, which `atomic_json`
replaces by rename on every write), around the whole read-modify-write cycle of both paths.
Reproduced directly: with the lock temporarily removed, a seed deliberately paused mid-cycle
while a concurrent explicit `recall on claude` ran to completion lost that write every time; with
the lock restored, the explicit write survives the same forced interleaving every time.

Real evidence, read-only, re-verified after every repair: `memory.slices.startup_health` against
both of the maintainer's own real projects still answers `[]`, in roughly 10ms each
(`startup_health` on its own, five runs); the real OpenCode store's own 221 sessions give zero
`empty-message` findings, down from the 4 the review's own count found before this fix. `python3
-m pytest tests -q` passes in full with every repair above in place: 690 passed, 28 skipped, 0
failed, confirmed against a before/after file-list/size/mtime snapshot of the real kit home,
taken outside the test run, that is byte-for-byte identical, and the activation record the
review found and removed does not exist again.

### Startup health advisory, milestone review 4: the canary itself was unsound on a live machine

The branch merged after round 3, but a real `Stop`/`SessionEnd` hook on the maintainer's own
machine legitimately seeded `memory-activated-clients.json` and its own `.lock` seconds into the
very next suite run, correctly recording all three clients `true`. The guard round 3 added
compared the real, installed kit home's own file list before and after the whole run and failed
on that legitimate write, because the release runs the full suite for roughly fifteen minutes
with real client sessions active on the same machine the whole time. Repaired by `execute`:

A root-level `conftest.py` (replacing `tests/conftest.py`, and the per-module guard class inside
`tests/test_memory_core.py`) sets `MRCALL_KIT_HOME` in `os.environ` to a fresh, process-private
temporary directory before any test module is imported — confirmed to load ahead of every file
both directories the release script passes to `pytest` collect, `tests` and `shared/scripts/
tests` alike, the second of which round 3's own guard never reached at all. Every later,
unisolated `os.environ` read in the whole process — direct, through `dict(os.environ, ...)`, or
inherited by a subprocess with no explicit `env=` — resolves inside this private directory
instead of the real one, so a test that forgets to isolate its own kit home can no longer reach
the real one even by accident; a test that already sets its own separate temporary kit home (the
established pattern throughout this suite) is unaffected. `HOME` itself is left untouched,
since several tests commit to a real git repository relying on the real `~/.gitconfig` for
author identity, and both `register.kit_dir()` and `paths.kit_home()` already check
`MRCALL_KIT_HOME` before ever falling back to `HOME`. The guard itself now compares this private
default directory, immune to any real, concurrent session on the same machine, before and after
the whole run.

Proved both ways: a deliberately leaking test (writing through the per-client activation record
with no isolation of its own) placed in `tests/` and, separately, in `shared/scripts/tests/`,
each caught by the guard at session teardown; removed after. The full suite, `pytest tests
shared/scripts/tests -q`, run once while a separate, independent process outside pytest
continuously appended to a scratch file of its own naming inside the real, installed kit home
for the whole duration, removed afterward — the real kit home itself, beyond that one scratch
file, was never touched by the fix's own files: 968 passed, 28 skipped, 0 failed, in 851.92s
(14m12s), the exact shape of concurrency that broke the round-3 guard. The real activation
record a concurrent client session wrote during that same run, found afterward, reads
`{"claude": true, "codex": true, "opencode": true}` — untouched by this suite, exactly as the
operator's real registration has it.

Also corrected the history-shaped wording the review named in `docs/memory.md`'s own unparsable-
line paragraph ("now", "This replaced an earlier rule") to state the current adjacency rule in
the present tense, consistent with "docs describe the system as it is."

### Review defects A1–A4, repaired

An independent review of the merged M2/M3 code (its full text, `original-
review.md`; its own verification log, `original-review-verify.log`; and its
reproduction scripts, `original-review-scripts/`, all kept under
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/review-defects/`)
found four defects that could
stop a session or lose data, each reproduced against the code before the
fix and re-checked after it: A1, a hook whose script is missing, unreadable
or too old blocks the turn, now made structurally impossible by the
registered command's own trailing `; exit 0` plus an explicit timeout on
every hook, with `uninstall.sh` no longer skipping unregistration over a
`__pycache__`-only digest mismatch, and `session_recall.py`'s own `_load_
memory()` failure on the hook path logged rather than raised; A2, one lone
surrogate escape in stored text aborting the whole import, now sanitized at
the write (`store._sanitize_text`) with a general per-file exception
safety net in `importer._import_entry` as the backstop; A3, `import
--rebuild` losing a reconciled message's reference when its session file
is gone, moving an OpenCode message's reference when its matched
prompt-history entry rotates out, and dropping a session whose linked
worktree was removed, all three now kept by `store.apply_preserved_
reconciliation` and `importer._belongs`'s own historical fallback; A4, the
status precedence in `importer.py` that marked an incomplete read
`unrelated` ahead of `partial`, now corrected. Each fix has a unit test
that fails against the pre-fix code and passes against the fix, confirmed
by reverting each change in isolation and re-running its own test. Not
pursued here, by the task's own scope: A5–A7, B1–B4.

### Milestone review 1 of the A1–A4 repair: four further findings, repaired

A fresh milestone review of the three commits above (full text kept as `review-1.md` under the
same `review-defects/` directory) returned REVISE with four blocking findings, each reproduced
and re-checked the same way: (1) the A3/e10 fallback stored a session's turns under a project it
did not belong to, because it trusted the catalog's own `status` column ('complete'/'partial'),
which is written just as readily for a session that only touched one of the project's files, or,
after A4, for an unrelated session whose read was merely cut short -- fixed by a dedicated
catalog column, `files.own_belongs`, written only from `importer._belongs`'s own undecorated
live resolution, never from `status` or from an earlier fallback's own borrowed answer. (2) A
machine already registered under the pre-A1 command form kept being reported healthy by `recall
status`, and `install.sh` never refreshed it -- `register.state()` now compares each registered
event's own command and timeout against what this version would write today
(`register.current_events`) and reports `enabled: false` with the exact upgrade step when they
differ, and `install.sh` now re-registers any client it finds already active, on every install or
update, through the kit's own `register.py on` (`register.active_clients`), leaving a foreign hook
untouched. (3) The documentation claim that a rebuild never discards what no client file can
reproduce was false for everything besides a message's own reference and reconciliation: a turn's
final answer, files and commands, a compaction's own sizes, a checkpoint's own hand-off text, and,
worse, an after-compaction delivery or a checkpoint request -- neither of which the importer ever
writes at all, so every rebuild emptied both regardless of whether the session file existed --
fixed by extending the same preserve-and-restore shape already used for a message's own
reconciliation (`store.apply_preserved_store_only_records`) to all four tables; the one loss this
left standing and that the documentation now states plainly is a non-operator message, which has
no history-only path to fall back on once its session file is gone. (4) This file's own evidence
paragraph above cited a directory that held only the builder's report; the original review's text,
verification log and reproduction scripts are now actually kept there too, under the names the
paragraph itself names. Each of the four findings has its own regression test, confirmed to fail
against the reviewed commits and pass against the repair.

### Milestone review 2 of the round-1 repair: five further findings, repaired

A fresh milestone review of the four commits above (full text kept as `review-2.md` under the
same `review-defects/` directory, with three further reproductions, `f6`/`f7`/`f8`) returned
REVISE with five blocking findings and one still-false documentation sentence, each reproduced
and re-checked the same way: (1) `install.sh`'s own auto-upgrade ran in the planning phase,
before the operator confirmed and before the new files were on disk, so a declined install
still rewrote the client's configuration, and an update from a copy-mode install ran the OLD
installed `register.py` (no `active_clients`), with the resulting error suppressed and nothing
upgraded or reported -- fixed by moving the whole step into the execute phase, after the
Installing/Retiring loops, where everything past the Confirm gate already never runs for a
decline, using the register.py the SAME run just installed, with the suppression removed so a
genuine failure now propagates under the script's own `set -e`. (2) The upgrade re-registered
with `recall on CLIENT`, which re-derives the whole event set from the INSTALLER's own
environment, so an unrelated install with no `PostToolUse` opt-in set silently removed an
operator's own already-registered, opted-in `PostToolUse` hook -- fixed by a new, narrower
function, `register.refresh_registered_commands`, that rewrites only the command/timeout of
whatever event the file ALREADY has a group under, found by scanning the file's own keys
directly (the same reason `mutate_json`'s own loop already does this, never `events()`/
`registered_events()`, both of which share the installer-environment blind spot this finding is
about). (3) The migration fills `files.own_belongs` with NULL for a catalog row an earlier
version of the kit already wrote, and the unchanged-file skip check never rewrites a finished
session's own row, so every session recorded before this column existed kept NULL forever and
lost e10's own protection -- the review's own `rev/f6.py` reproduced it directly against a real
pre-fix catalog. Fixed by backfilling `own_belongs`, from the row's own already-stored
`working_dir`, with no file read at all, at the exact point the skip check is about to pass the
row by. (4) `apply_preserved_store_only_records` restored a turn/compaction/checkpoint whenever
the fresh pass simply did not reproduce it, which included a session the fresh pass READ and
correctly decided had genuinely moved to a different, still-existing project (the review's own
`rev/f7.py`: a session's own working directory became its own git repository) -- leaving an
orphan turn, still searchable, that only `recall forget` could ever remove. Fixed by a new
check, `store._session_moved_away`, consulting this project's own catalog for a confident,
live `own_belongs=0` for that exact session before restoring anything of its at all. (5) The
documentation still claimed a rebuild never discards what no client file can reproduce, directly
contradicted two paragraphs later by its own admission that a non-operator message is lost, and
separately claimed only a "still-unanswered" checkpoint request survives when the code restores
every one, answered or not -- both corrected to state exactly what the code does. Each of the
five findings has its own regression test (a Python unit test for each of the five, plus three
new `install.sh` shell-test blocks for the two install-path findings), confirmed to fail against
the reviewed commits and pass against the repair.

### Milestone review 3 of the round-2 repair: two further findings, repaired

A fresh milestone review of the four commits above (full text kept as `review-3.md` under the
same `review-defects/` directory, with a further reproduction, `rev/f9.py`) returned REVISE with
two blocking findings, each reproduced and re-checked the same way: (1) round-2 finding 4's own
fix, `store._session_moved_away`, treated any catalog row with `own_belongs=0` as proof a session
moved away, but that value is also the normal, PERMANENT reading for a session run from a parent
or meta-repository that only ever belongs to a project by touching one of its files (a turn "run
from a parent directory still reaches a child repository it touched") -- its own working
directory resolves to that OTHER, still-existing project every time, not a different project it
used to leave. The review's `rev/f9.py` reproduced it directly: once the client deleted such a
session's own file, a rebuild dropped its turn, where the round-2 tip had kept it. The two cases
are told apart by `status`, computed by the same rule that already distinguishes them
(`belongs = bool(effective_own_belongs or turns)`): a touch-only session reads `status='complete'` (via
the touch) even with `own_belongs=0`; a session that genuinely moved reads `status='unrelated'`
(no touch either). Fixed by requiring both `own_belongs=0` AND `status='unrelated'`, plus a new
`since` parameter threaded from `import_project`'s own wall-clock start through to
`apply_preserved_store_only_records`/`_session_moved_away`, so the check only ever trusts a
reading from THIS SAME rebuild's own fresh pass, never a stale one an earlier run left behind for
a session whose file this run never reached at all. `docs/memory.md` now states the touch-only
case explicitly, including that such a session's own operator message does NOT come back once
its file is gone (the history-only recovery path only ever recreates an entry under the project
its own working directory resolves to, never one it merely touched), even though its turn's own
final answer, files, commands, compactions, checkpoints, deliveries and requests all do, exactly
as for any other file-gone session. (2) `install.sh`'s own execute-phase refresh (round-2 finding
1) loaded whatever `register.py` was ALREADY installed, so with `--on-exist skip` (the
interactive default) an older installed copy missing `active_clients()` raised uncaught, exiting
the whole install under the script's own `set -e` and skipping every later step, including
scope-guard and verification-warnings registration and the summary, even on a run that did not
select memory at all. Fixed by loading the CHECKOUT's own, always-current `shared/memory/
register.py` instead, which already reads the real environment (`MRCALL_KIT_HOME`,
`CLAUDE_CONFIG_DIR`, `CODEX_HOME`) this same installer run targets, so no installed copy needs to
be current for the refresh to work; any failure is now reported as one warning line naming
`recall on <client>` as the manual fallback, and the rest of the install still runs. `CHANGELOG.md`
now states the exact behavior on every `--on-exist` path. Each of the two findings has its own
regression test (a Python unit test for the first, a new `install.sh` shell-test block for the
second), confirmed to fail against the reviewed commits and pass against the repair.

### Milestone review 4 of the round-3 repair: one further finding, repaired

A fresh milestone review of the six commits above (full text kept as `review-4.md` under the
same `review-defects/` directory, with a further reproduction, `rev/f12.py`) confirmed both
round-3 findings, including under an interrupted rebuild, two concurrent rebuilds and clock skew,
and returned REVISE with one blocking finding: the operator-message loss milestone review 3
documented for a touch-only session's own file-gone message was judged the same A3 data loss in
another form, not an acceptable stated limit. `apply_preserved_reconciliation`
(`_read_reconciliation_states`) only ever UPDATEs a `messages` row the fresh pass, or the
history-only path, already reproduced -- by identity or by a still-resolving reference -- never
INSERTs one for a message neither reproduces at all, which is exactly what a touch-only session's
own message does once its file is gone (its history-only entries resolve to the OTHER project,
never this one). The review's `rev/f12.py` reproduced it directly: a meta-repository session's
message, reconciled to `docs/x.md` in the child project, vanished -- reference, origin, state and
reconciliation all -- the moment its file was deleted and the child rebuilt, even though the
store held the full row right up to that rebuild. Fixed by adding `messages` to the same
preserve-and-restore shape `turns`/`compactions`/`checkpoints`/`after_compaction_deliveries`/
`checkpoint_requests` already use (`_STORE_ONLY_TABLES`, `apply_preserved_store_only_records`,
gated by the same `_session_moved_away` check): a message row neither the fresh pass nor
`apply_preserved_reconciliation` (which always runs first) reproduced, under its own identity OR
its own reference, is reinserted verbatim together with its own `search` row, for ANY origin, not
only an operator message -- removing the non-operator-message exception along with the
touch-only one, since every message row is restored the same way now. `docs/memory.md` and
`CHANGELOG.md` are corrected to state this without exception. One regression test
(`TouchOnlySessionsReconciledMessageSurvivesRebuildAfterItsFileIsGoneTests`), confirmed to fail
against the reviewed commits and pass against the repair.

### Milestone review 5 of the round-4 repair: one further finding, repaired

A fresh milestone review of the two commits above (full text kept as `review-5.md` under the
same `review-defects/` directory, with a further reproduction, `rev/f13.py`) confirmed the
round-4 finding was fixed and returned REVISE with one blocking finding: the round-4 fix's own
restore applied to EVERY session `_session_moved_away` did not exclude, including one whose file
THIS rebuild's own fresh pass had just read -- so a stale message row an older reader wrote under
a retired id scheme, and a record a later reader fix now correctly excludes, never went away,
surviving every later `--rebuild` short of `recall forget` and contradicting the documented
contract ("`--rebuild` drops and re-derives every record"). The review's `rev/f13.py` reproduced
it directly: after renaming the stored message ids to an older scheme and inserting one record
the current reader no longer extracts, three rebuilds in a row kept both the stale duplicate and
the wrong row, identical every time. The review noted the same rule has applied to `turns`,
`compactions` and `checkpoints` since round 2, under the same restore function; a copy of this
machine's real project store rebuilt with the tip and with the round-4 code showed the defect was
latent there (no rows the current readers would drop, today). Fixed by a new gate,
`_session_file_read_this_rebuild`, checked alongside `_session_moved_away` for exactly the four
tables the importer itself ever writes (`turns`/`compactions`/`checkpoints`/`messages`): when the
session's file was read this round (`last_scanned_at>=since`), the fresh pass is trusted
completely and nothing of a preserved row competes with it; `after_compaction_deliveries`/
`checkpoint_requests` stay unconditional, exactly as review finding 3 first set them up, since the
importer never writes either regardless of whether the file was read. Closing this exposed a
second, pre-existing defect the old, broader restore had been silently masking: two concurrent
`--rebuild` runs of the same project could interleave their own unguarded drop-and-recreate of the
project tables, one wiping out what the other's fresh import had already written mid-scan, with
no restore left to paper over the loss once the new gate stopped restoring sessions the fresh pass
had read. Fixed by wrapping `open_project_db`'s rebuild branch in `BEGIN IMMEDIATE`/`COMMIT` (the
same technique the version-2 migration above it already uses), with `PROJECT_SCHEMA` now run
statement-by-statement rather than via `executescript` (which issues an implicit `COMMIT` the
instant a transaction is already open, regardless of `isolation_level`, verified directly) so the
lock actually holds across the whole sequence; confirmed across 18 concurrent runs with zero data
loss, versus a reliable, repeatable loss of up to a dozen turns per run before this part of the
fix. `docs/memory.md` now states the exact rule -- what a rebuild re-derives versus keeps, and
exactly when -- replacing the earlier wording that never distinguished a session whose file was
read this round from one that was not. One regression test
(`RebuildTrustsTheFreshPassForASessionItJustReadTests`), confirmed to fail against the reviewed
commits and pass against the repair; `f9`, `f12` and the `e10` worktree case all re-confirmed
passing.

### Milestone review 6 of the round-5 repair: one further finding, repaired

A fresh milestone review of the two commits above (full text kept as `review-6.md` under the
same `review-defects/` directory, with a further reproduction, `rev/f14.py`) confirmed the
round-5 finding was fixed, the new locking did not hurt a concurrent hook import (801 error-free
calls against a rebuild of the largest real store), and the lock phase itself took 1.3s on that
same 47.5 MB store, then returned REVISE with one blocking finding: the round-5 gate decided
"read this rebuild" per SESSION, but a Codex session can span several rollout files under one
session id (a resumed thread, chained by the client's own `history_base` -- 55 of 4,499 live
threads on the review's own machine). The review's `rev/f14.py` reproduced it directly: once one
segment's file was gone while the other segment's file was still read, the fresh pass -- which
never even attempts the gone segment, regardless of how many other segments it did read -- had
the round-5 gate trust it completely the moment it found ANY one segment's file read, silently
dropping the gone segment's own question and answer; the same A3 loss review-5 finding 1 was
fixed against, and a regression from round 5. Fixed by counting a session's own catalog file
rows two ways (scanned this rebuild versus the total recorded for it) and trusting the fresh pass
only when they are equal: `_session_file_read_this_rebuild` is renamed
`_session_fully_read_this_rebuild` for the new contract. When any known file of a session was NOT
read this round, the preserved snapshot is restored for the session as a whole; the existing
identity/reference checks already in `apply_preserved_store_only_records` skip whatever the fresh
pass DID reproduce for a segment it could still read, so only the unreadable segment's own rows
actually come back. Neither a turn nor a message records which of a session's own files produced
it, so true per-file attribution is not possible; `docs/memory.md` now says exactly that a session
with a missing segment keeps that segment's own rows verbatim for as long as it stays unreadable,
while a segment whose file still exists keeps getting re-derived fresh every time. One regression
test (`RebuildDoesNotDropAMissingSegmentOfAMultiFileSessionTests`), confirmed to fail against the
reviewed commits and pass against the repair; `f9`, `f12`, `f13` and the `e10` worktree case all
re-confirmed passing.

### Milestone review 7 of the round-6 repair: one further finding, repaired

A fresh milestone review of the two commits above (full text kept as `review-7.md` under the
same `review-defects/` directory, with a further reproduction, `rev/f15.py`, modes `compressed`
and `segments`) confirmed `f14` fixed and every earlier reproduction still holding, then returned
REVISE with one blocking finding: Codex compresses a rollout in place, renaming `X.jsonl` to
`X.jsonl.zst` -- still the same session, read normally by `codex_reader.py`'s own `.zst` branch
-- but the catalog keys a row by its own exact path string, so discovery writes a BRAND NEW row
for the new name and the old `X.jsonl` row is never found (and so never updated) again, frozen
forever at its own `last_scanned_at`; nothing besides `recall forget` ever deletes a catalog row
for a vanished path. `_session_fully_read_this_rebuild`'s own count of "every known file of the
session" then never again equals "every one read this round" for that session, reopening the
stale-row problem (milestone review 6's own fix) for every session Codex ever compresses -- the
review's own real-catalog check (independently reconfirmed here: 4 rows, all `unrelated`) found
4 such pairs already on this machine. The review's `rev/f15.py compressed` reproduced it
directly: after simulating an older reader's own stale duplicate and compressing the rollout,
two rebuilds in a row kept the duplicate, where an uncompressed session of the same shape (`f13`)
would have dropped it. Fixed by a new function, `store.retire_compressed_predecessor`, called
whenever a `.zst` entry is processed, before the unchanged-inode/size skip check runs (so an
ordinary, non-rebuild import retires the stale row too, not only a rebuild): it deletes the
catalog row for the matching uncompressed path, for the exact same client/session/project, the
moment the compressed successor is read, so the session counts as fully read again and returns
to being trusted completely. The review's own `rev/f15.py segments` reproduction (a two-segment
session with one segment gone and a stale row in the still-readable other segment) was confirmed
unchanged by design -- neither a turn nor a message records which segment produced it, so there
is no way to restore only the gone segment's own rows while re-deriving the readable one's; the
review asked only that `docs/memory.md` state this plainly, which it now does: while any one
segment of a session stays unreadable, the WHOLE session's snapshot is restored on every
rebuild, readable segments' own stale rows included, suspending round 6's own stale-row cleanup
for that session until every segment is readable again; a path that is simply gone, never
replaced, keeps its session in that state forever, short of `recall forget` -- the one exception
being a path the client COMPRESSED rather than deleted, which this round's own fix now returns
to normal. One regression test (`RebuildDropsStaleRowsOfASessionCodexLaterCompressedTests`),
confirmed to fail against the reviewed commits and pass against the repair; `f9`, `f12`, `f13`,
`f14`, `f7`, `f10`, `f11` and the `e10` worktree case all re-confirmed passing.

### Milestone review 8 of the round-7 repair: one further finding, repaired

A fresh milestone review of the two commits above (full text kept as `review-8.md` under the
same `review-defects/` directory, with a further reproduction, `rev/f16.py`) confirmed `f15`
fixed in both modes and every earlier reproduction still holding, then returned REVISE with one
blocking finding: `store.retire_compressed_predecessor`'s plain `DELETE` of the predecessor row
also threw away the only recorded evidence of `own_belongs=1` -- the one piece of history the
e10 fallback (task A3) rests on for a session whose own working directory was a linked worktree
later removed. A worktree is normally removed long before its rollout is ever compressed, so by
the time the `.zst` successor is first read, its own live resolution can no longer decide either
(the worktree is still gone), and with the predecessor's row gone too, the fallback found nothing
to trust: a `--rebuild` dropped the session outright, the exact review-6 loss review 7 had just
fixed for every OTHER reason a compressed session's catalog row could go stale, reopened for this
one normal order of events. The review's own `rev/f16.py` reproduced it directly, both with the
plain file removed and with both files present at once (`zstd -k`): a rebuild gave an empty
session where the uncompressed case (`e10`) kept it. Fixed by reading the predecessor's own
`kind`/`status`/`working_dir`/`own_belongs` before deleting it, and carrying them into the
successor's own row (creating it now if this is the `.zst` path's first appearance) with
`COALESCE(<successor's existing value>, <predecessor's value>)` -- the successor's own,
already-persisted finding always wins over whatever came from the file it replaced, so a value a
live resolution later confirms for the `.zst` file itself is never downgraded by an older,
carried-over one. Two regression tests
(`RebuildKeepsAWorktreeSessionOnceItsRolloutIsLaterCompressedTests`, one file removed and one
with both present), confirmed to fail against the reviewed commit and pass against the repair;
`f1`-`f15`, `f6` (run against the pre-`own_belongs`-column baseline and this repair), and `e7`-`e10`
all re-confirmed passing.

### Milestone review 9 of the round-8 repair: approved

A fresh milestone review of the two commits above (full text kept as `review-9.md` under the
same `review-defects/` directory) returned APPROVED: no blocking finding remains for A1, A2, A3,
A4 and A8, nor for any finding of review rounds 1 to 8. `f16` held in both modes and `badzst`;
every earlier reproduction (`f1`-`f15`, `e7`-`e10`) held; the targeted test run (`test_memory_
core.py`, `test_memory_codex_reader.py`, `test_memory_checkpoint.py`,
`test_memory_opencode_reader.py`, `test_session_recall_cli.py`) passed 262; `test_memory_
install.sh` passed. Merged to `main` (`4371b31`) and pushed; the real machine's Claude Code and
Codex hooks were re-registered in the guarded form, with the foreign Codex hook and the threshold
setting intact and the hook log showing zero failures. Non-blocking: of two parallel rebuilds, one
still fails loudly instead of waiting (the store stays correct); `recall status` does not print a
Codex re-trust reminder at refresh time, though the docs and `recall status`'s own `todo` entry do.

**Status of the original independent review's own findings** (`original-review.md`,
`review-defects/`): A1-A4 and A8 are done — A1-A4 above; A8, `_load_memory()` raising uncaught on
a broken or incompatible installed `memory` package, fixed by logging the failure on the hook path
rather than raising it. A5-A7 and B1-B4 remain open, not started, out of this task's own scope.

### M4, first deliverable: `/ai-new` and `recall resume`

Built and verified ahead of the rest of M4, as its own slice (the plan's own wording above).
Native probes first (`native-probes.md`, 2026-12-09): per-client identification of the asking
session (`CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID`, neither on OpenCode at the time a command
runs), the operator's own rename (`custom-title` on Claude Code; Codex's session-index name is
set by the client itself either way, so Codex sessions are never named), and `/ai-new` producing
a real, complete checkpoint on Claude Code and (fixture-only) OpenCode.

Shipped: `checkpoint.is_valid_checkpoint`/`invalid_fields`/`field_values` (the shared validity
rule: a field must carry real text, not a placeholder or the request's own description quoted
back), `checkpoint.latest_valid_checkpoint`/`valid_checkpoint_times` (the one accessor every
reader shares — re-arming, the after-compaction text, `recall status`, `recall resume`);
`store.sessions.name` (additive IN PLACE, at the same layout version 3 -- see the milestone
review's own repair below, which replaced an earlier version bump), `session_scan`'s own
`custom_title` tracking and `claude_reader.session_name`, `store.find_session_by_name`/
`recent_other_sessions`; `recall resume [NAME]` (`session_recall.py`); `register.codex_trust`/
`codex_hooks_path`/`_owned_hook_location` reading `~/.codex/config.toml` read-only, wired into
`register.state()`'s own `todo`; the `/ai-new`/`/ai-resume` commands (Claude Code, OpenCode) and
`ai-new`/`ai-resume` skills (Codex), installed with the `memory` feature.

Verified at the time, before the milestone review below: the targeted memory suites and
`tests/test_memory_install.sh`/the rest of the shell suite passed, including new assertions that
`ai-new`/`ai-resume` install and uninstall correctly for all three clients. The exact post-repair
counts are in the review's own subsection, next.

Native, real model, real clients, a disposable project (never this repository), isolated homes
with a copy of the real credentials (refresh token replaced) deleted immediately after the run:
a real Claude Code session (`claude-opus-5-5`) stated a goal and a constraint, `/ai-new` produced
a complete, well-filled block, `/clear`, then `/ai-resume` in the new session ran `recall resume`
with no session id, found the cleared session, and stated the goal and the constraint correctly
— including correctly treating the hand-off's own `Ask` (the operator's go-ahead) as still
outstanding rather than acting past it. The same round trip on Codex (`$ai-new`, `/new`,
`$ai-resume`, kept to two real turns given the account's own weekly limit, then at 22%)
succeeded the same way, and is a new finding on its own: Codex's model complies with the
delimited-block request through this explicit, skill-invoked path, unlike its documented
non-compliance with the automatic `Stop`-hook path (`docs/memory.md`, "Real-model compliance" --
a different claim, not a contradiction). Both isolated stores recorded exactly one checkpoint
row each, `missing_fields_json: []`. Evidence kept outside the repository:
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/continuity/
ai-new-resume-verify-20261210/` (`NOTES.md`, the two sessions' own final pane capture).

Not run: a real-model round trip for OpenCode (its own command and import path were proven
earlier against a fixture provider only); the automatic continuity text itself (every other
session surfaced at an ordinary start) is explicitly out of this slice's own scope.

### M4, first deliverable, milestone review 1: six blocking findings, repaired

A fresh milestone review (full report with fixtures: `commands-review-1.md` under the same
`continuity/` reviews directory) returned REVISE: the native round trips held, but six blocking
findings sat in session selection, named resume, which Codex trust entry is read, the layout
bump, the validity rule's edges, and OpenCode being documented as supported. All six closed on
this branch, in the same four commits' own follow-up work:

1. **Selection skipped a checkpoint-less newer session.** `recall resume` with no name now takes
   the project's most recent OTHER session outright (`store.recent_other_sessions`, replacing
   `sessions_with_checkpoint_rows`'s own checkpoint-holding filter) — "the most recent other
   session of the project" (plan), never only one that happens to hold a checkpoint. It prints
   that session's own hand-off when it has one, plus its operator messages and closing
   exchange either way. On Claude Code a session whose own `sessions/<pid>.json` still names a live pid
   (`claude_reader.session_running`) is preferred LAST among the candidates, falling back to the
   newest running one only once every candidate is confirmed running; Codex and OpenCode go by
   time alone. Up to four further recent sessions follow, one line each (client, name, last
   activity, `Next`), and the `/ai-resume` body now tells the model to say, in its own first
   line, which session it continued.
2. **Named resume failed after `/clear`, and rejected a multi-word name.** `find_session_by_name`
   now excludes the asking session INSIDE the query (a new `exclude` parameter), not by
   discarding an already-fetched single row afterward — the fix the copied-title scenario
   actually needs, confirmed by the real round trip below. `resume`'s own `name` argument is
   `nargs="*"`, joined with a space, so `recall resume my plan` (and `/ai-resume my plan`) work.
3. **Codex trust assumed a fixed `0:0` position.** `register._owned_hook_location` now finds the
   kit's own group and hook index inside `hooks.json` by content (the same `is_owned_group`/
   `_owned_hook_in_group` tests `mutate_json` itself already uses), since a foreign Codex hook
   the kit also registers (the scope guard's `SessionEnd`, `auto_av`'s `Stop`) can push the
   kit's own group to a later index; `codex_trust` reads that located key, never `:0:0`
   unconditionally. `docs/memory.md`'s own "group 0, index 0" claim is removed.
4. **The layout bump broke an older installed copy of this module.** `LAYOUT_VERSION` reverts to
   `3`; `sessions.name` is added in place, at that same version, by `_ensure_sessions_name_column`
   (the same `BEGIN IMMEDIATE` lock technique the v2->v3 migration already uses, double-checked
   so a concurrent opener never races the `ALTER TABLE`), called on every open of an existing
   store rather than gated behind a version mismatch. An older reader's own fixed-column
   statements, naming no `name` column at all, still work against a store this version has
   already touched.
5. **The validity rule rejected `none`/`n/a` and let an empty field read the next line.**
   `none`/`n/a` are removed from the generic placeholder set — real answers, never fillers, in
   any case and with or without a trailing period. `_FIELD_LINE_RE` (and `extract_checkpoint`'s
   own missing-field check) now join the dash, field name and value with `[ \t]*`, never `\s*`,
   which also matches a newline and could cross an EMPTY field's own line break into the field
   that follows it. Re-run read-only against copies of the real stores (deleted after counting):
   42 checkpoint rows, 38 valid, 4 rejected — three 81-byte rows from one session with every
   field genuinely empty, and a fourth, real 4,012-byte hand-off this very repair newly broke
   (round 2's own finding 1, below); the corrected claim is in that finding's own entry.
6. **OpenCode was documented as supported without a real-model round trip.** `shared/tutorial.md`,
   `CHANGELOG.md` and the `install.sh` help text now name OpenCode's own `/ai-new`/`/ai-resume` as
   installed but UNVERIFIED with a real model (fixture-only); the false "OpenCode exposes neither
   session variable" claim is replaced with "not established either way" everywhere it appeared.

Also fixed, found while repairing finding 5: `_latest_mark`'s own re-arming baseline used to stop
at the newest VALID checkpoint regardless of whether it carried a token count, silently falling
back to raw occupancy when it did not, even though an earlier valid checkpoint carried one;
`latest_valid_checkpoint` gained a `require_tokens` parameter the re-arming call site alone uses.
`cmd_resume` now also surfaces `_refresh`'s own `timed_out` as an incomplete-import notice, the
same signal `doc-check.py --startup` already surfaces.

Verified: `python3 -m pytest tests shared/scripts/tests -q` — 1055 passed, 28 skipped (the
pre-existing paid/native-only skips; 1083 collected in total), no failure. The targeted memory
suites (`test_memory_checkpoint.py` 63, `test_memory_resume.py` 39, `test_memory_core.py` 194)
each reproduced their own finding failing against the reviewed commits and passing after the
repair, before the full run. The full shell suite (`test_memory_install.sh`,
`test_tutorial_covers_features.sh`, `test_help_is_complete.sh`, and the rest of the eighteen
shell test files) passed in full.

One further native round trip, Claude Code only (no Codex code path changed in a way only a real
run could show, and the account's own weekly limit argued against spending another real run on
it): a fresh isolated home, a real `claude-opus-5-5` session stated a goal and a constraint,
`/rename FX-REPAIR-BIRD-SESSION`, `/ai-new` (a complete, well-filled block), `/clear` (the new
session's own status bar still showed the copied name, reproducing finding 2's own scenario
exactly), then `/ai-resume FX-REPAIR-BIRD-SESSION` — `recall resume` found the OLDER session by
name despite the newer, asking session carrying the identical copied title, and the model's own
first line (in Italian, the session's own chat language) stated it was continuing session
FX-REPAIR-BIRD-SESSION, Claude, `claude/15b0326d`, before correctly naming the goal and the
constraint and correctly leaving the hand-off's own
`Ask` (the operator's go-ahead) to the operator. The store held one checkpoint row for the named
session and none for the asking one, `missing_fields_json: []`. Evidence kept outside the
repository, beside the earlier round:
`~/.local/state/mrcall-ai-kit/reviews/session-memory-20261206/continuity/
ai-new-resume-verify-20261210/claude-repair-round-trip-pane.txt`. The isolated home, project and
a copy of the real credentials (refresh token replaced) were removed/deleted after the run; the
real `~/.claude/history.jsonl` carries none of this run's fixture tokens.

### M4, first deliverable, milestone review 2: two more blocking findings, repaired

A second fresh review (`commands-review-2.md`) found that round 1's own finding-5 repair broke a
real hand-off, and that the new stopped/running preference ignored the start time the per-process
file itself records:

1. **A field written as a bare heading with indented sub-bullets read as empty.** The round-1
   fix read a field's value from its own line only. A real 4,012-byte hand-off wrote five of its
   seven fields that way (`- Constraints:` with the real content as indented `  - ...` lines
   underneath) and was rejected. `_FIELD_LINE_RE`'s own second capture group now includes every
   directly-following line that is itself indented, stopping at the first line with no leading
   whitespace at all (the next field, or the end of the block); an empty field followed directly
   by the next field, with no indented continuation, still reads as empty. Re-run read-only
   against copies of the real stores (deleted after counting): 42 checkpoint rows, 39 valid, 3
   rejected — all three the known 81-byte rows from one session with every field genuinely
   empty; the rule rejects 0 real hand-offs, now genuinely.
2. **The stopped/running preference ignored `procStart`, so a reused pid hid the killed
   session.** `claude_reader.session_running` now also compares the live `/proc/<pid>/stat`
   start time against the `procStart` the per-process file recorded, counting a pid as this
   session's own only when both match; when either cannot be read, liveness alone decides, as
   before. `_pid_alive`'s own exception handlers are reordered so `PermissionError` (a live pid
   of another user) is checked before the broader `OSError` it is itself a subclass of, which
   had been silently catching it first and reporting it as dead.

Also: the four-line list's own `Next` field is now bounded to 200 bytes with a visible
cut mark (it was unbounded — a fixture with four 3,000-byte `Next` fields produced a 12 KB list);
and the root `conftest.py` now also isolates `MRCALL_KIT_MEMORY_HOME`/`XDG_STATE_HOME` for every
test process, with a session-scoped guard asserting no new project store file appears in the real
`~/.local/state/mrcall-ai-kit/memory/projects/` directory across the whole run — `MRCALL_KIT_HOME`
alone never protected that directory, since `memory.paths.store_root` resolves it independently.
An empty, unreferenced `repo-<hash>.sqlite` appeared there during this same work and was deleted
by the operator; which run created it was not conclusively established (every `open_project_db`/
`import_project` call in this suite's own test files already passes its own isolated `env`), so
this guard is the fix that matters regardless of the exact origin.

Verified: `python3 -m pytest tests shared/scripts/tests -q` and the full shell suite, both
reporting the same totals as round 1's own run, with no failure; a real listing of
`~/.local/state/mrcall-ai-kit/memory/projects/` before and after the full run shows no new file.

Not run: a further native round trip (no code path in this round's own repair needs a real model
to prove; the round-1 round trips already exercise the selection and named-resume paths this
round's fixes sit underneath).

### M4, first deliverable, milestone review 3: the new guard false-positived on a real session

A third review (`commands-review-3.md`) APPROVED the slice itself, but flagged that the new real-
directory guard above would fail every release run: a real Codex session wrote a legitimate store
file into `~/.local/state/mrcall-ai-kit/memory/projects/` during the reviewer's own run, and the
guard read that as a test leak. Watching a directory real, concurrent sessions write to all day
was itself the defect — the same class `default_kit_home_stays_as_this_session_left_it` had
already been fixed for — so the fix is the same: stop watching the real directory at all.
`conftest.py` now checks the PRIVATE directory `MRCALL_KIT_MEMORY_HOME`/`XDG_STATE_HOME` already
redirect to by default (immune to any real session on the machine), byte-for-byte unchanged
across the run, plus a session-start-and-end check that bare `memory.paths.store_root()` still
resolves there at all. Proven: the three memory test files pass with a 4 KB dummy file created in
the REAL store directory from outside and removed mid-run (no false failure), and a deliberately
leaking throwaway test (writing to the store with no isolated `env` of its own, never committed)
is still caught, failing with a clear message naming the file it left behind.

Also corrected: the validity recount's own wording named `Ask` as the one empty field in each
81-byte rejected row; all seven fields are empty in each (confirmed by re-reading one such row's
own `invalid_fields` read-only), corrected everywhere this count is written.

### Round 10: install.sh wording, A5, B2, A7, B4, and `recall resume` by id

Closed, each with a fail-before/pass-after regression test, re-run against the pre-fix commit to
confirm the failure: `install.sh`'s closing summary claimed "hook command/timeout refreshed this
run" on `--dry-run` and after a failed refresh, now tracked and reported truthfully in all three
cases; `docs/supervision.md`'s bypass-permissions `hold` default reworded as an inference from
the client binary's strings, never observed; A5 (`--project PATH` taking `PATH` literally instead
of resolving it to the repository root, so a linked worktree or subdirectory got its own, empty
store); B2 (a renamed/dropped OpenCode `session_v2` table raising uncaught inside the shared
per-client import loop, aborting `recall import`/every search for every client, not only
OpenCode's); A7 (the startup record showing the asking session's own open message and closing
exchange back to itself, with no label saying the text is a record rather than an instruction);
B4 (`recall show` printing a Python `dict`'s own `repr()`; a bare `recall` exiting 1 instead of
the documented 2; `recall session` on an unknown id printing nothing; `--context -1` silently
accepted). A later request added `recall resume ID` (exact id or an unambiguous prefix of at
least 8 characters, any client, ambiguous prefix refused with the matches listed) and `/ai-new`
naming the real id in its closing line (`CLAUDE_CODE_SESSION_ID`/`CODEX_THREAD_ID`; OpenCode
cannot learn its own id, so there it still says to run `/ai-resume` bare).

Deferred, each diagnosed but not implemented under this round's spending limit, since each
touches shared hot-path code (the prompt-history transaction and match logic, every store
connection's own busy-wait, or several distinct registration paths) with real regression risk
disproportionate to the remaining budget: A6 (the prompt-history import is not one transaction,
and its own text match ignores time), B1 (a locked store holds a turn-end hook for the full 10s
busy-wait before giving up, well under the 15s hook timeout but still a real, needless delay),
B3 (a symlinked `settings.json`, `CLAUDE_CONFIG_DIR`, `recall off` after `MRCALL_KIT_HOME`
changed, and `recall on claude opencode` with a foreign OpenCode plugin). Verified: the targeted
files (`tests/test_memory_core.py`, `tests/test_memory_resume.py`,
`tests/test_memory_opencode_reader.py`, `tests/test_memory_install.sh`) pass; the full suite and
`doc-check.py --completion check` were explicitly left to the next full milestone review, per the
coordinator's own instruction for this round.

## Completed: the recall experiment

The first delivery under this plan measured recall of documented decisions
with and without a full-text index. Its four milestones and their evidence
follow as executed.


The experiment changes the evidence a fresh session can find through an on-demand tool and measures the answer a maintainer receives. It requires a substantial delivery path because it introduces persistent local data and changes what the client can retrieve. The kit lead owns the experiment, evidence isolation and recommendation. Each milestone depends on independent approval of the preceding result.

### 1. Freeze the corpus, questions and scoring

Pin the v9 repository revision, installed workflow, native client version, model, settings and evidence cutoff. Verify native access and project attribution before collecting material. Use a private, permission-restricted directory outside the checkout for immutable inputs, a source manifest and the separate evaluation key. Admit project documentation and attributable session records readable by the intended user. Record exclusions, missing history and source dates. A directory name alone is insufficient proof of a session's project. Exclude credentials and material outside the authorized native-client boundary.

Prepare twenty questions with sixteen answerable cases and four cases with insufficient evidence in the frozen corpus. Cover exact terms, paraphrases, rejected alternatives, corrections and decisions superseded by later evidence. For each answerable item record acceptable meanings, the contemporaneous rationale, applicable correction or time and supporting passage locations. For abstentions record why the available material cannot settle the question. Inspect the complete relevant sources before labeling absence. Freeze the question order, rubric, adoption rule and file digests before running either condition.

Score each question as fully correct only when all applicable fields agree in meaning and the cited passage supports them. Count each field separately to explain partial answers. A justified abstention earns full credit on an insufficient-evidence item. Have an assessor judge anonymized answers against the frozen key without condition labels and retain adjudications. Recommend the search for this configuration only with at least three net additional fully correct answers out of twenty, no new unsupported definitive answer or reliance on a superseded decision, and successful isolation checks. Record regressions and observable latency, query count and context cost for both arms. These thresholds guide a local adoption decision.

**Review evidence.** Verify twenty distinct prompts, category coverage, valid passage references, the absence investigations and recoverable frozen inputs. Establish that each run environment can access the frozen sources while the key, grader notes and prior answers are inaccessible. If the corpus cannot support the set or the native client cannot run, record the missing evidence and scope of any feasible conclusion.

### 2. Measure the installed workflow

Use the normal native Claude Code interface with the installed v9 orientation. Run one fresh session per question, using the same fixed neutral question format. Give each run the ordinary project tools and access to the frozen sources after orientation. Use isolated evaluation accounts or filesystem views that preserve the recorded client configuration. Keep each run's generated session files, answers and tool traces private and outside every subsequent run's view. Check this separation through the actual runtime's available tools. Save the environment manifest and record interruptions as missing observations. Complete a comparable pair before counting an item.

**Review evidence.** Reconcile twenty prompts to twenty independent baseline session IDs and private responses. Verify the starting revision and source digests, including after the last run. Confirm that ordinary startup did not preload historical bodies. Seal the responses until both arms are complete to prevent tuning search on baseline mistakes.

### 3. Add project-scoped search and repeat

Build a disposable SQLite FTS5 index from the frozen allowlist. Keep a project identifier, source digest, passage locator, timestamp where available, role and original ordering. Return readable surrounding text and a reference the maintainer can open. Surface unavailable sources and stale or ambiguous references. Reuse the Claude transcript-location conventions in `claude/supervision/transport.py` where applicable. Keep the experiment independent of the supervision service. Use the existing Claude skill layout under `claude/skills/` to expose a thin on-demand entry point in the experimental client. Stage it only in the treatment configuration. The unchanged startup path supplies both arms' orientation.

Verify an exact identifier lookup and follow its citation to the original passage in the native client. Check an obsolete decision alongside its later correction. Exercise an empty result and confirm that unrelated-project, evaluation and private key material cannot be returned or reached through a symlink. Verify isolated temporary directories, sidecar files and cache permissions. Use separate synthetic probes for development, keeping scored prompts and answers out of tuning.

Repeat the baseline protocol with the same prompts, frozen sources, model and settings. The treatment adds the recall entry point and its short on-demand usage guidance. Leave the choice to invoke it to the agent. Record non-invocations as observed behavior. Keep the returned passages and the final answer together for grading.

**Review evidence.** Produce twenty matched native-session pairs and an environment comparison identifying the treatment difference. Record exposure, isolation and citation checks. If configuration changes make results incomparable, rerun affected pairs under matched conditions or mark the comparison inconclusive.

### 4. Grade the pairs and decide

Apply the frozen rubric, then reveal conditions. Report paired gains, losses and ties, component scores, abstentions, unsupported claims and the observed cost of each condition. Keep a private ledger linking each score to its answer and evidence. For each failure inspect source availability, queries, returned or read passages, and answer. Distinguish missing evidence, missed retrieval and incorrect interpretation. Record unknown causes when the observations cannot discriminate. A missing passage alone cannot establish that compaction destroyed it.

Publish only generic derived findings and explicitly shareable examples. Provide a replay recipe with the same isolation, source manifest and scoring method. Apply the adoption rule as written. Propose a separate capture experiment only if evidence shows material was lost before closure. Use evidenced current-state interpretation failures to assess active-context changes, and measured per-operation context cost to assess doc-end simplification. Each follow-up requires its own comparison.

**Review evidence and rollback.** Independently reproduce the paired totals and adoption decision from the private ledger. Trace disputed grades to their source and verify the public report against the privacy boundary. Disable the treatment entry point and replay the baseline startup path. Dispose of the derived index and temporary run views independently of original evidence. Retain the protected replay inputs and scoring outputs under the maintainer's local retention settings.

### Limits

The result applies to this corpus, model, client and configuration. It measures access to existing records. It cannot alone establish the benefit of new capture hooks, a different snapshot format, a shorter closure procedure, another runtime or unseen questions.

### Delivery closure

After the milestone 4 review, the lead runs doc-end, reconciles the affected documentation, obtains the doc-critic verdict and runs the completion check. A fresh final reviewer then checks the native maintainer path, all milestone verdicts, the recommendation and the documentation closure. Finalize the baseline only after approval.

### Execution evidence

The frozen inputs at revision `e7af0d0` contain 109 search sources and twenty questions. Sixteen questions have documented answers and four test whether the agent recognizes an explicit evidence limit. Native transcript coverage is a purposive sample of five operator messages from one project session. Public project documentation provides the broader history. The private key, source manifest and rubric are bound by the SHA-256 digest `918782046b6035ded0d8c1c979d588e03005cb58316ab3f6f7c30ea2755ba1e5` of the freeze file.

Claude Code 2.1.323 completed installed v9 startup in a disposable Docker filesystem. The probe read a visible random value and confirmed the host canary was absent. Fourteen verified external link targets have existence-only, unreadable file views so the link checker can validate them without admitting their contents. Both arms use the same read-only sources, native model and read tools. The answer key and earlier runs are outside the container. Only the native client container receives its usual login file. Restricted file tools deny reads outside the workspace. Its project-shell tool runs in a separate container without network or credentials. In the isolation probe, the client loaded the installed startup workflow through an explicit plugin and answered both turns.

The baseline produced twenty successful question responses in twenty distinct native sessions. Each included a separate startup turn. A private operational audit retains the session identifiers, startup tool invocations, input and output usage and response digests. Source digests still matched after the last run. Answers remain sealed through treatment development.

The disposable FTS5 index has 2,560 passages from 109 digest-verified sources. A native unscored lookup returned five passages for a profile key, followed the citation into the contract and returned zero hits for an invented identifier. Four CLI regression groups cover revision and citation behavior, private publication, stale sources, path restrictions and session identity. The treatment produced twenty matched native responses with identical frozen input digests. The CLI, index and skill hashes matched their pre-run values.

The blinded assessment yields 17/20 fully correct answers in each arm. Two questions improve, two regress and sixteen tie. Search introduces one unsupported definitive claim and one reliance on a superseded decision. It fails the preregistered adoption rule. The [experiment report](../session-recall.md) records component scores, costs, privacy boundaries and replay commands. Removing the treatment bundle restores baseline startup; a native probe verifies this and the authentication boundary. A fresh index build from frozen inputs matches the measured database byte for byte.

Private tool-result references explain all six incomplete responses. Five omit or contradict retrieved evidence. One relies on an earlier decision after missing the recorded correction. Each required source existed. The retired index has been disposed of after the successful rebuild check. Retain the baseline workflow for this configuration.
