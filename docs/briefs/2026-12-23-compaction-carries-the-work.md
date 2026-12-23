# Make a Claude Code compaction carry the work

Scope: Why and what to change so that the text a session receives around a compaction on Claude
Code carries the work it was doing; the execution plan of the same date carries the steps.

## Intent

A long Claude Code session renews its context by compacting: the client replaces the
conversation with a summary it writes itself. The memory feature already acts twice around that
moment. Before it, the `PreCompact` hook hands a note to the summary. After it, the
`SessionStart` hook (source `compact`) gives the session its own operator messages back,
verbatim, with its latest valid hand-off.

The operator wants this renewal, which already happens, to carry the work, and wants that shown
with a known phrase before the point where his machine compacts is lowered to about 200,000
tokens. Four observed failures stand in the way today.

1. **A worker receives the lead's text.** When a subagent's context compacts, Claude Code fires
   `PreCompact` and `SessionStart` (`compact`) with the lead session's id. The worker's summary
   is told that operator messages and a hand-off will be restored, the worker then receives the
   lead's after-compaction text in the middle of its task, and the store records a delivery to
   the lead that the lead never saw.
2. **A resumed session loses the hand-off it works from.** A session started with `ai-resume`
   works from another session's hand-off. After a compaction it gets back only its own operator
   messages; for a session resumed by id that is the one line of the resume command.
3. **A session given its task by a script gets nothing.** A headless session has no operator
   message and no hand-off of its own, so the after-compaction text is empty.
4. **The summary is asked for nothing.** The `PreCompact` note requests no content, and it
   tells the summary that part of the context comes back, which invites the summary to drop it.

## Scope

Change:

- **Worker gate** (`shared/scripts/session_recall.py`, `_do_hook`). A Claude Code hook call
  whose input carries `agent_id` fires inside a subagent or an in-process teammate, not in the
  session's own thread. `SessionStart` then prints nothing and records no delivery; `PreCompact`
  prints instructions written for a worker. Neither imports the lead's session.
- **Adopted hand-off.** `recall resume --adopt claude [NAME]` records that the asking Claude
  Code session works from the hand-off of the session it resumes. The record lives in the
  machine-wide catalog (a new table beside the other facts no client file can re-derive), so a
  `--rebuild` of the project store keeps it. `claude/commands/ai-resume.md` passes the flag.
- **After-compaction text, on Claude Code only** (`shared/memory/slices.py`). One function
  builds this text for all four clients, so each new branch states what makes it Claude-only:
  - It carries the adopted hand-off when the session has adopted one more recently than it
    wrote its own, labelled with the session it comes from and the command that prints it
    whole. When the resumed session left no valid hand-off, one line names it and that command.
    An adoption is recorded only for Claude Code, so no other client reaches this branch.
  - An adopted hand-off is older than every message of the session that adopted it, so it must
    not crowd out the operator's newer words: of the room in the bound, the messages and an
    adopted hand-off are each guaranteed half, and either takes what the other leaves unused. A
    session's own hand-off keeps today's rule on every client.
  - When a Claude Code session has no operator message, the text carries the prompts it was
    given (origin `unknown`) under a line saying their origin is not established as the
    operator's, newest first like operator messages: the prompt being worked on is kept and
    earlier ones are cut or counted as left out. The branch is taken only when the client is
    Claude Code.

  On Codex, OpenCode and Antigravity CLI, and for a Claude Code session with operator messages
  and no adoption, the text stays byte for byte what it is today.
- **Summary instructions.** The `PreCompact` text asks the summary for a "Working state"
  section in the hand-off's seven fields, with identifiers kept exact, and no longer mentions
  what is restored afterwards. A worker gets a shorter variant about the task it was given.
- **The operator's machine.** After the native checks below pass, the Claude Code compaction
  window is set so that a session compacts at about 200,000 tokens.

Keep unchanged: the registered hook events, the project store's schema and `LAYOUT_VERSION`,
the 8,192-byte bound, the hand-off format and its validity rule, `ai-new`, the other clients'
command bodies and delivery mechanisms, and the rule that a hand-off is written only when the
operator runs `ai-new`.

Not in this work:

- storing the client's summary, or any part of it, as a checkpoint;
- a count of summaries that followed the instructions;
- recording an adopted hand-off on Codex, OpenCode and Antigravity CLI, whose `ai-resume`
  bodies stay as they are;
- the link between a delivery and its compaction, which on Claude Code names the previous
  compaction because the client writes the boundary record after the hook has run.

## Constraints

- Hooks never fail a turn: the existing exit-0 wrappers stay, and a failure in any new step
  leaves the hook's output as it is today or empty.
- Claude Code caps a hook's output at 10,000 characters; every text printed here stays below it.
- No new hook event is registered. An existing installation must still read as currently
  registered after an update, with no `recall on` needed.
- Persistent data: no existing row changes. The new catalog table is created in place; an older
  installed copy of the module must keep working against the same catalog and project stores,
  and a later rollback must need no rebuild.
- The automatic checkpoint request stays retired: nothing here asks a running session for a
  hand-off.
- A shell can hold more than one client's session variable (a client started from another
  client's shell), so the adopting client is named on the command line, never guessed.
- The main checkout holds another session's untracked files; this work happens in a linked
  worktree and stages by explicit path.
- Public repository: no customer or operator detail in tracked files.

## Acceptance

Every native check runs a real Claude Code session in a disposable harness repository, with the
kit installed from this branch into an isolated kit home and store, and a lowered compaction
window. Prompts meant to count as the operator's are typed through a terminal.

1. **Resumed session, known phrase.** The operator's own sequence, in one client process:
   session A is given a constraint that contains a unique phrase and writes a hand-off with
   `/ai-new`; after `/clear`, session B runs `/ai-resume <A>`, works until it has compacted at
   least twice, and is then asked for an action whose correct result depends on the phrase.
   The kit's after-compaction text in B's transcript carries the phrase inside the adopted
   hand-off after each compaction, the store records one delivery per compaction for B, and
   the action honours the phrase. The same run against the unchanged code shows the kit's text
   without the phrase, so the check can fail.
2. **Worker.** A subagent of a session with operator messages compacts. The subagent's
   transcript holds no after-compaction text of the lead, the store records no delivery for the
   lead at those times, and the summary request of the worker carries the worker instructions.
3. **Headless task.** A headless session given a prompt that contains a unique phrase compacts.
   Its after-compaction text carries the prompt, labelled as not established as the operator's.
4. **Summary instructions.** In checks 1 and 3 the first summary after a compaction holds a
   "Working state" section, and in check 1 the phrase stands under its constraints.
5. The memory deterministic suites pass, with new tests for the gate, the adoption record
   (including `recall forget` and a `--rebuild`), each branch of the after-compaction text, the
   hard bound under the new split, a session given several prompts, and the instruction
   texts' size. Tests pin what must not change: a Codex, an OpenCode and an Antigravity CLI
   session with prompts of origin `unknown` and no operator message still get no text, and a
   session's own hand-off larger than half the bound is still kept ahead of its messages, on
   Claude Code as elsewhere.
6. **Compatibility with the released version.** In one isolated store root, the new code
   creates the catalog table and records an adoption. The released version then runs `recall
   import`, `status` and `resume` there without error and with no rebuild, and the new code
   afterwards still reads its adoption: a rollback followed by a return loses nothing. Last,
   the released version runs `recall forget --yes` there without error. After installing over
   an existing installation, `recall status` reports the Claude Code registration as current
   without `recall on`.
7. `docs/memory.md`, `docs/commands.md`, the `ai-resume` command text, `CHANGELOG.md`,
   `docs/active-context.md` and the active memory plan
   (`docs/execution-plans/2026-12-06-session-recall.md`, which says the after-compaction text
   carries operator messages only and leaves open whether a subagent's hook call carries its
   parent's session id) describe the behaviour above, name Claude Code as the only client
   where it was observed natively, and state the measured compaction point.
8. On the operator's machine, after checks 1 to 4 pass, the `autoCompactWindow` setting is
   lowered and a real session is observed compacting with the new texts in place, at a size
   the client records between 195,000 and 230,000 tokens (its record is the last request's
   size plus an estimate of what was added since, so it overshoots the limit by up to one
   step).

## Assumptions

Observed on Claude Code 2.1.357 on 2026-12-23, in disposable repositories with only probe hooks
registered, and in the client's own record of a long real session:

- A subagent's compaction fires `PreCompact`, `SessionStart` (`compact`) and `PostCompact` with
  the parent's `session_id` and `transcript_path` plus `agent_id` and `agent_type`; the lead's
  own events carry no `agent_id`. The boundary records are written to the subagent's own file.
  The documentation defines `agent_id` as the identifier of "the subagent or in-process teammate
  the hook fires in" and `agent_type` as also present in a session started with `--agent`, so
  the gate reads `agent_id` alone. A teammate's compaction was not observed.
- The `PreCompact` hook's output is appended to the summary request as additional instructions,
  also when the client prepares the summary in the background before the boundary (seven of
  seven requests, three of them prepared in advance). The documentation states the first and is
  silent on the second.
- Summaries followed a `PreCompact` instruction in 21 of 21 compactions observed (headless,
  interactive, and a subagent's).
- A session compacts when the last request's size plus an estimate of what was added since
  reaches a limit below its window: between 63,000 and 65,400 tokens with a 100,000 window,
  about 368,000 with the default 400,000 of a model with a 1,000,000-token context. That is
  32,000 to 37,000 below the window. The background summary starts at about 80% of the window.
  The documentation gives the 400,000 figure ("at about 367K tokens") and no rule.
- The window is the `autoCompactWindow` setting, at least 100,000. Set to 100,000 in a
  settings file with no environment variable, it moved the compaction to the same point as the
  `CLAUDE_CODE_AUTO_COMPACT_WINDOW` variable the other probes used.
- A headless prompt is stored with origin `unknown`. Origin `inter-agent` also holds task
  notifications and subagent reports, so it is not used as "the task the session was given".
- The 83 valid hand-offs recorded on the maintainer's machine range from 1,228 to 13,085 bytes,
  median 3,899; 35 exceed 4,096 bytes and 9 exceed 7,000. A hand-off therefore often shares the
  bound with the messages or is cut, and the text names the command that prints it whole.
