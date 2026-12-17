# Retire the automatic checkpoint request

Scope: Why and what to remove so that a session hand-off is written only when the operator asks
for it (`ai-new`); the execution plan of the same date carries the steps.

## Intent

The memory feature asks a running session for a hand-off (a delimited checkpoint) by itself
whenever the session's context grows past a token threshold: 100,000 tokens by default, which
the operator's machine raises to 200,000 through `MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS`.
The operator wants this automatic request gone. A hand-off is written only when the operator
runs `ai-new` (Claude Code `/ai-new`, Codex `$ai-new`, OpenCode `/ai-new`).

The request fires unasked in practice only on Claude Code (the `Stop` hook blocks the turn
once and asks for the hand-off). It is also wired on OpenCode, where the plugin injects it as a
system part on by default, and on Codex behind an opt-in. The operator's framing is that it
works only for Claude; the removal covers every client, because the same mechanism exists on
all three and keeping it for one client would contradict the request.

## Scope

Remove, for every client:

- the trigger: `_emit_checkpoint_request_if_due` and its callers in
  `shared/scripts/session_recall.py` (Claude/Codex `Stop`, Claude `PostToolUse`), and the
  `recall slice checkpoint-request` entry point the OpenCode plugin calls;
- the OpenCode plugin's checkpoint-request call in `opencode/plugins/memory.ts`;
- in `shared/memory/checkpoint.py`: the request text, threshold resolution, due-ness
  arithmetic, request bookkeeping and every switch that only governs the automatic request
  (`MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS`, `MRCALL_KIT_SESSION_MEMORY_CHECKPOINT`,
  `MRCALL_KIT_SESSION_MEMORY_CODEX_CHECKPOINT`,
  `MRCALL_KIT_SESSION_MEMORY_CLAUDE_POSTTOOLUSE_CHECKPOINT`,
  `MRCALL_KIT_SESSION_MEMORY_CLAUDE_HEADLESS_CHECKPOINT`);
- Claude's optional `PostToolUse` registration in `shared/memory/register.py`, and any
  `PostToolUse` entry an earlier install registered on the machine, which `recall on` and the
  installer remove on upgrade;
- the store's `checkpoint_requests` table and its writes (including the `answered_at` update
  `store.insert_checkpoint` runs on every stored checkpoint, and the `--rebuild` restore of
  that table), and `recall status`'s resolved thresholds and pending requests;
- `recall status --audit`'s compaction-gap list (every compaction with no valid checkpoint
  since the previous one): a gap means something only while a request is expected before each
  compaction, and with manual hand-offs it would flag almost every compaction;
- the deterministic, native and real-model tests that exercise only the automatic request;
- the operator machine's own `MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS` setting in
  `~/.claude/settings.json`.

Keep unchanged: `ai-new` / `ai-resume`, checkpoint extraction and validity
(`extract_checkpoint`, `is_valid_checkpoint`, `latest_valid_checkpoint`), the `checkpoints`
table, the after-compaction text, `PreCompact`, and the `Stop` / `SessionStart` imports that
keep the store current.

## Constraints

- Persistent data: existing project stores keep every row of every other table; dropping
  `checkpoint_requests` must not require `--rebuild` and must not make an older installed copy
  of the module refuse the store (no `LAYOUT_VERSION` bump).
- Hooks never fail a turn: the existing exit-0 wrappers stay.
- The working tree holds another session's uncommitted supervision changes; this work touches
  none of those files and stages by explicit path.
- Public repository: no customer or operator detail in tracked files.

## Acceptance

1. A real interactive Claude Code session in a harness repository, with the memory hooks
   installed from this checkout, crosses what used to be the threshold (forced low with the old
   variable still set) and its turn ends normally: no blocked `Stop`, no hand-off requested,
   no `checkpoint_requests` row.
2. `/ai-new` in a real Claude Code session still records a valid checkpoint that
   `recall resume` / `ai-resume` returns.
3. `recall status` runs on an existing store that holds a `checkpoint_requests` table and
   reports no threshold or pending-request fields; the table is gone afterwards and every other
   table's row count is unchanged.
4. After `install.sh` (or `recall on claude`) on a machine with the old `PostToolUse` entry,
   `~/.claude/settings.json` has no kit `PostToolUse` hook; `Stop`, `SessionStart` and
   `PreCompact` entries remain.
5. The OpenCode plugin no longer calls the checkpoint-request slice; the plugin still loads and
   still delivers the after-compaction text (deterministic plugin checks).
6. The memory deterministic suites pass; `git grep` finds none of the five removed variables
   outside history (`CHANGELOG.md`, briefs, plans, archive).
7. `docs/memory.md`, `docs/user-guide.md`, `docs/platforms.md`, `docs/commands.md`,
   `README.md`, `docs/index.html`, `docs/pa2s.md`, `shared/tutorial.md` (the `ai-tutorial`
   text) and `docs/active-context.md` describe hand-offs as manual only and name none of the
   removed thresholds or switches.
8. The memory plan (`docs/execution-plans/2026-12-06-session-recall.md`) stays consistent with
   the system: M3's automatic request is marked retired by this brief; M4 verification step 1
   reaches its checkpoint through `ai-new` instead of a lowered threshold; step 10 and the
   `/ai-new` bullet compare against the session's last valid checkpoint instead of its last
   threshold crossing; the validity bullet drops the re-arming arithmetic; M5's long-task
   arms that toggle `MRCALL_KIT_SESSION_MEMORY_CHECKPOINT` or the threshold, and the question
   "whether the checkpoint stays on by default", are removed as answered.

## Assumptions

- No other feature reads `checkpoint_requests` or the threshold; the `checkpoint-request`
  envelope kind in `origin.py` stays so that already-stored continuation turns keep being
  classified as non-operator text.
- The memory plan's M3 automatic request is superseded by this brief. Its M4 and M5 items
  that used the threshold as a test harness or measured the request are rewritten as in
  acceptance item 8; no other M4 deliverable needs the automatic request.
- An older installed copy of the module still recreates an empty `checkpoint_requests` table
  on open (its schema runs `CREATE TABLE IF NOT EXISTS`); this causes no refusal, and the
  current code drops it again on its next open.
