---
status: completed
---
# Make a Claude Code compaction carry the work

Brief: [2026-12-23-compaction-carries-the-work.md](../briefs/2026-12-23-compaction-carries-the-work.md)

## Goal

Around a compaction on Claude Code, a worker receives nothing of its lead, a resumed session
gets back the hand-off it works from, a session with no operator message gets back the prompts
it was given, and the summary is asked for the working state. The operator's machine then
compacts at about 200,000 tokens.

## Ownership

One lead session owns every step: it writes M1 and M2 with their tests, runs the native
verification, the documentation and the closure. A fresh reviewer judges each gate. The work
lives on branch `compaction-carry` in a linked worktree. The two files of the
`2026-12-16-unified-role-model-selection` brief and plan in the main checkout belong to another
session and are not touched or staged.

## Dependencies

- M2 changes the hook function M1 gates, so M1 lands first.
- M3 needs M1 and M2 together.
- M4 changes the operator's machine and needs M3 to have passed.
- M5 documents what M3 and M4 measured.
- The final review judges the evidence of M3 and M4, so the release follows both.

## Before M1 — control evidence (lead)

Each native scenario of M3 ran once against the unchanged code, in the same isolated layout, to
prove that its checks can fail and to exercise the harness before any change.

- Resumed session: after each of five compactions the kit's text held the resume command and no
  part of the hand-off, no adoption existed, and no summary held the section. The files followed
  the rule all the same, carried by the client's own summary: that check does not tell the old
  code from the new, the check on the kit's text does.
- Worker: after each of its five compactions the subagent's transcript received the lead's
  operator message, and the store recorded five deliveries for a lead that never compacted.
- Headless task: after two compactions the kit printed nothing and recorded no delivery.

## M1 — Worker gate and summary instructions

1. `shared/memory/slices.py`: `compaction_instructions(worker=False)` returns the text the
   `PreCompact` hook prints, in the `after-compaction` envelope the hook already uses. The lead
   text asks the summary for a section titled "Working state" with one line per member of
   `checkpoint.HANDOFF_FIELDS`, says what each line holds, and asks for identifiers to be copied
   exactly. The worker text asks for the task the worker was given word for word, the state of
   the work, the next step and what the session that started it expects back. Neither text
   mentions what is restored after the compaction, and neither holds the hand-off delimiters:
   the summary is not a hand-off.
2. `shared/scripts/session_recall.py`, `_do_hook`: after the `PostToolUse` return and before the
   import, a Claude Code call whose input carries a non-empty `agent_id` is a worker's. For
   `PreCompact` it prints the worker text. For every event it returns without importing,
   without printing the lead's text and without recording a delivery. The lead's `PreCompact`
   branch prints the lead text.
3. Tests in `tests/test_memory_core.py`, through the hook entry point with a payload on stdin:
   a worker's `SessionStart` (`compact`) prints nothing and leaves no delivery row, while the
   same payload without `agent_id` prints the text and records one; a worker's and a lead's
   `PreCompact` print their own text; both texts stay under 10,000 characters and hold no
   hand-off delimiter; the lead text names every hand-off field. The test that pins the old
   note through the registered command's `; exit 0` wrapper is updated to the new text.

## M2 — Adopted hand-off and the after-compaction text

1. `shared/memory/store.py`: `CATALOG_SCHEMA` gains
   `adoptions(project_root, client, session_id, from_client, from_session_id, at)` with primary
   key `(client, session_id)`. `record_adoption` upserts, so the latest adoption wins, and
   `adoption_for(catalog, project_root, client, session_id)` reads the row of that project.
   `forget_project` deletes the project's rows and `_rekey_catalog_project` re-keys them.
2. `shared/memory/checkpoint.py`: `latest_valid_checkpoint` takes an optional `before`, so the
   adopted hand-off is the one that existed when it was adopted.
3. `shared/scripts/session_recall.py`: `recall resume` takes `--adopt CLIENT`, with `claude` the
   only value. When a session is found, differs from the asking one, and
   `CLAUDE_CODE_SESSION_ID` names the asking session, `cmd_resume` records the adoption and ends
   its output with one line saying so. Otherwise that line says the adoption was not recorded
   and why. `--json` carries an `adopted` member. Without the flag the output is unchanged.
   The control shows only that the variable no longer names the cleared session; that it names
   the new one is what the first check of M3 run 1 establishes.
4. `shared/memory/slices.py`. `after_compaction_slice` reads the adoption from the catalog only
   when the client is `claude`, and passes it to `_build_after_compaction_text`; a failure to
   read it leaves the text as it is without one. `claim_after_compaction_delivery`, the
   Antigravity CLI path, passes none. In `_build_after_compaction_text`:
   - With an adoption more recent than the session's own latest valid hand-off, the hand-off
     shown is the adopted session's, under a line that begins `Hand-off this session works
     from` and names that session and `recall resume <id>`, the command that prints it whole.
     It is fitted into `max(half, room - what the messages need)` of the room that today goes
     to the hand-off first, so the messages keep at least half of that room. When the adopted
     session left no valid hand-off, one line names it and that command.
   - With no operator message and client `claude`, the session's messages of origin `unknown`
     take their place, newest first, under a line saying their origin is not established as
     the operator's; cuts carry the plain mark and the omission notice counts prompts.
   - On Claude Code the text is empty only when the session has no operator message, no prompt
     of origin `unknown`, no valid hand-off of its own and no adoption. On the other clients it
     is empty exactly when it is today: no operator message and no valid hand-off.
   - In every other case the code path and the bytes produced are today's.
5. `claude/commands/ai-resume.md`: the command runs `recall resume --adopt claude $ARGUMENTS`,
   and one sentence says what the flag records.
6. Tests. `tests/test_memory_resume.py`: recording, the missing session id, the session that
   names itself, the latest adoption winning, `recall forget`, and a `--rebuild` that keeps the
   adoption. `tests/test_memory_core.py`: each branch of the text; the hard bound with
   oversized messages, an oversized adopted hand-off and both at once; a session given several
   prompts; and what must not change — a Codex, an OpenCode and an Antigravity CLI session with
   `unknown` prompts and no operator message still get no text, and a session's own hand-off
   larger than half the bound is still fitted before its messages on Claude Code as elsewhere.

Verification of M1 and M2: `python3 -m pytest -q tests/test_memory_core.py
tests/test_memory_resume.py tests/test_memory_checkpoint.py tests/test_session_recall_cli.py
tests/test_memory_agy_reader.py tests/test_memory_codex_reader.py
tests/test_memory_opencode_reader.py tests/test_register_status_wording.py`,
`bash tests/test_memory_install.sh`, `bash tests/test_get_install.sh` and
`python3 shared/scripts/doc-check.py --repo .`. Baseline before the change: the first four files
give 318 passing tests and the gate exits 0.

## M3 — Native verification in isolation (lead)

Each run uses a real Claude Code session in a new disposable harness repository. A kit home
whose `recall` entry points at this branch, an empty memory store, and a settings file that
registers the kit's five hook events in the installer's own command form are passed to the
client with `--settings` and `--setting-sources project,local`, so the installed kit's hooks do
not act. The repository's own `.claude/commands/` holds this branch's `ai-new` and
`ai-resume`; with these setting sources the client's command menu offers only that project
copy, so the installed commands do not act either. The window is 100,000 tokens. Evidence stays
under `~/.local/state/mrcall-ai-kit/reviews/compaction-carry-20261223/`.

1. Resumed session (interactive, typed through tmux): session A is told a rule whose required
   last line is one unique token, and a task of twelve files, and runs `/ai-new`; after
   `/clear`, session B runs `/ai-resume <A>` and does the task; a last typed request asks for
   one more file under the rule. Checks: the command B ran holds `--adopt claude`, and the
   catalog holds B's adoption of A under the session id the client's hook input gives for B;
   after each compaction of B the `SessionStart:compact` hook output in B's transcript holds
   the token inside the adopted hand-off; the store holds one delivery per compaction for B;
   every file follows the rule; the first summary holds a "Working state" section with the
   token under its constraints.
2. Worker (interactive lead, typed): the lead is given an operator message and starts one
   subagent that reads enough to compact. Checks: the subagent's transcript holds no
   after-compaction text; the store holds no delivery for the lead at those times; the
   worker's summary request carries the worker text.
3. Headless task: `claude -p` with a prompt containing a unique phrase, long enough to
   compact. Checks: the hook output after the compaction holds the prompt under the
   origin-not-established line; the store records the delivery; the summary holds the
   "Working state" section.
4. Compatibility with the released version, in the store root of run 1 copied aside: the
   installed `recall` runs `import`, `status` and `resume` there without error and with no
   rebuild; this branch's `recall` afterwards still reads B's adoption; last, the installed
   `recall` runs `forget --yes` without error.

## M4 — The operator's machine (lead)

These steps run before the final review, which judges their evidence.

1. Install this branch over the existing installation the way that installation was made: a
   detached worktree of the commit M3 verified, and `install.sh` with the mode, environments
   and features already in use, after a dry run and a backup of what it replaces.
2. `recall status` reports the Claude Code registration as current, with no `recall on` run.
3. Set `autoCompactWindow` to 232,000 in the user settings file, keeping a copy of the file
   beside the evidence.
4. One run of scenario 1 as the operator works: the client starts with its user settings, no
   window override and no project copy of the commands, so the installed hooks, the installed
   `ai-new` and `ai-resume` and the machine's window are the ones that act. Only the memory
   store is isolated, and hooks that only record are added. The task is long enough to compact
   at this window, one file per request. Checks: those of M3 run 1, and each compaction
   recorded between 195,000 and 230,000 tokens.
5. The results are recorded in this plan and in `docs/active-context.md`.

A failure in step 2 or 4 is repaired on the branch, installed again and rechecked before the
final review. If it cannot be repaired there, the previous release is installed again and the
setting removed.

## M5 — Documentation

`docs/memory.md` ("After a compaction", the commands table, the catalog's tables, "Measured
support", "Limits"), `docs/commands.md`, `CHANGELOG.md` (`Unreleased`),
`docs/active-context.md`, and the memory plan `2026-12-06-session-recall.md` where it says the
after-compaction text carries operator messages only and where it leaves open whether a
subagent's hook call carries its parent's session id. They name Claude Code as the only client
where the behaviour was observed natively, and state the measured compaction point: how far
below its window the client compacts, with the windows it was measured at. "Limits" says that
a version older than the `adoptions` table leaves a forgotten or moved project's rows in it,
unread. Verification: the mechanical gate and `doc-critic` at closure.

## Closure

Milestone review of M1 and M2 by a fresh reviewer before M3. Final review by a fresh reviewer
on the evidence of M3 and M4 and on the documentation, before the release. Then `doc-end`
(mechanical gate, `doc-critic`, completion check and finalize), `main` fast-forwarded to the
branch, and the release through `shared/scripts/release.sh`. The release is installed over the
pre-release installation, `recall status` is read once more, and the pre-release worktree is
removed. A different reading there is a defect of the release and reopens this plan.

## Results

### M1 and M2

Commits `df8b5ff` and `21fb2ac`. The eight test files of the verification list give 523 passing
tests, both installation scripts exit 0 and the gate exits 0. The after-compaction text of the
released code and of this branch was compared for every session in a copy of the maintainer's
stores: 1,240 sessions, 1,229 identical, 11 different. All 11 are Claude Code sessions with no
operator message, whose text was empty before; none exceeds the bound. The milestone review
approved both milestones with one note on a sentence of `ai-resume.md`, repaired in `21fb2ac`.

### M3 — isolated native runs (Claude Code 2.1.357, commit `21fb2ac`, window 100,000)

1. Resumed session: all five checks pass. The command B ran held `--adopt claude` and the
   catalog holds B's adoption of A under the session id the hook input gives for B. B compacted
   five times, recorded at 67,816 to 68,178 tokens. Each of the five texts B received (1,993
   bytes) holds the token inside the adopted hand-off, the store holds five deliveries, the
   thirteen files follow the rule, and all five summaries hold the section, the first with the
   token under its constraints. A first run passed the same checks; a manual read of its store
   afterwards added a delivery row, so it was set aside and the scenario repeated untouched.
2. Worker: all six checks pass. The subagent compacted five times, recorded at 63,972 to
   66,437 tokens, and the lead never did. The subagent's transcript holds no kit text, the store
   holds no delivery for the lead, all five summary requests carry the worker text, and all
   five summaries hold the section with the task.
3. Headless task: all five checks pass. Two compactions, recorded at 70,420 and 72,645 tokens.
   Both texts (539 bytes) hold the prompt under the origin line, the store holds two
   deliveries, and both summaries hold the section.
4. Compatibility: on a copy of run 1's store the released `recall` (v9.18.0) ran `import`,
   `status` and `resume` with exit 0 and no rebuild, and `resume` printed A's hand-off. This
   branch then still read B's adoption. The released `forget --yes` exited 0 and left the
   adoption row in the catalog.
5. Added to the plan's four runs: a chain of three sessions, because `ai-new` tells a session
   not to base a hand-off on text a hook injected. A states the rule and hands off; B resumes A,
   compacts three times and hands off; C resumes B. All four checks pass: B's hand-off holds the
   rule under its constraints, C works from B, and the file C wrote follows the rule. One run.

### M4 — the maintainer's installation (Claude Code 2.1.357)

1. Commit `21fb2ac` is installed from a detached worktree over the existing installation, with
   the mode, environments and features in use, after a dry run and a backup of the 204 paths
   it replaces.
2. `recall status` reports the Claude Code registration installed and enabled with nothing to
   do, its registered events equal to the expected ones. The activation of the four clients
   reads the same as before the installation. No `recall on` ran.
3. `autoCompactWindow` is 232,000 in the user settings file. A copy of the file as it was is
   kept beside the evidence. The key reaches a client started after it is written. The session
   that wrote it kept its window and compacted at 369,094 tokens. In an isolated probe with the
   key at 100,000 an open session, and then the one `/clear` opened in the same process, passed
   150,000 tokens without compacting; a client started afterwards compacted four times on the
   same files.
4. Scenario 1 with the user settings, the installed hooks and commands, and forty files: all
   six checks pass. B compacted twice, recorded at 199,082 and 201,008 tokens, both times from
   a summary the client had prepared in the background. Both texts B received (1,827 bytes)
   hold the token inside the adopted hand-off, the store holds two deliveries, the forty-one
   files follow the rule, and both summaries hold the section, the first with the token under
   its constraints.

## Rollback

Revert the implementation commits and install the previous release, whose tree stays in place
until the new one is installed. The `adoptions` table stays in the catalog, unread; no project
store changes shape, so no rebuild is needed. Remove the `autoCompactWindow` key to return the
machine to the client's default window.
