---
status: completed
---
# Retire the automatic checkpoint request

Brief: [2026-12-17-retire-automatic-checkpoint.md](../briefs/2026-12-17-retire-automatic-checkpoint.md)

## Goal

Hand-offs are written only through `ai-new`. Nothing in the kit asks a session for one on
its own, on any client.

## Ownership

One lead session owns every step. One `execute` worker carries out M1 (code and tests
together) and M2 (documentation) from this plan; the lead runs the control run, M3 (operator
machine and native verification) and the closure. Files under `shared/supervision/`,
`tests/test_supervision_cross_runtime.py` and the `2026-12-16-unified-role-model-selection`
brief and plan belong to another session and are not touched or staged.

## Before M1 — control evidence (lead)

With the pre-change code, run the M3.2 interactive Claude Code scenario once with
`MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS=1000`, and confirm it does block `Stop` and records
a `checkpoint_requests` row. This proves the post-change run in M3.2 can fail. Copy that
scratch store aside as the fixture for M3.3.

## M1 — Code removal with its tests

1. `shared/scripts/session_recall.py`: delete `_emit_checkpoint_request_if_due`, the
   `PostToolUse` branch of `_do_hook`, the `Stop` call to the emitter (the `Stop` import
   stays), the `slice checkpoint-request` kind and its argparse wiring
   (`--opencode-model-limit` if nothing else uses it), `recall status`'s
   `checkpoint_thresholds` / `checkpoint_requests_pending` output with their helpers, and
   `recall status --audit`'s compaction-gap list (`_checkpoint_audit`; the `--audit` flag goes
   if nothing else is left under it). A `PostToolUse` hook call that still arrives from a stale
   registration returns at once, with no import, so an install that was not refreshed pays
   nothing per tool call.
2. `shared/memory/checkpoint.py`: keep `HANDOFF_FIELDS`, the delimiters, `extract_checkpoint`,
   `is_valid_checkpoint`, `latest_valid_checkpoint` and whatever template text the validity
   rule needs to recognise a quoted, unfilled template (under a name that says so). Delete
   `REQUEST_TEXT` as a hook payload, the threshold constants, `resolve_threshold`, the
   Claude/Codex config readers, `_latest_mark`, `decide`, `decide_from_store`,
   `record_request`, `has_pending_request`, all five switches with their helpers, and
   `valid_checkpoint_times` / the `require_tokens` parameter if only the audit and the
   re-arming arithmetic used them. Rewrite the module docstring to what remains.
3. `shared/memory/store.py`: remove `checkpoint_requests` from `PROJECT_SCHEMA`,
   `_PROJECT_TABLES`, the store-only table lists, the `answered_at` update in
   `insert_checkpoint` (otherwise every `ai-new` checkpoint fails once the table is gone), the
   `--rebuild` restore branch that reinserts preserved `checkpoint_requests` rows, and
   `insert_checkpoint_request`. Add an idempotent in-place `DROP TABLE IF EXISTS
   checkpoint_requests` run from `open_project_db` under the same double-checked
   `BEGIN IMMEDIATE` pattern as `_ensure_sessions_name_column`; no `LAYOUT_VERSION` bump.
   The v2→v3 migration stays correct for a v2 store.
4. `shared/memory/register.py`: Claude registers its current event set minus `PostToolUse`,
   unconditionally; drop the `PostToolUse` opt-in. `recall on claude` and
   `refresh_registered_commands` (the installer's refresh) remove a kit-owned `PostToolUse`
   group left by an earlier install, without touching groups the kit did not write. Update
   the matching `install.sh` comments.
5. `shared/memory/importer.py`: delete `peek_live_occupancy` (its only caller was the removed
   `PostToolUse` branch); leave live-occupancy columns that other readers fill.
6. `opencode/plugins/memory.ts`: delete `checkpointRequestText`, its helper(s) used only by
   it, and the call in the `context` hook; the after-compaction delivery is unchanged.
7. `shared/memory/origin.py`: keep the `checkpoint-request` envelope kind (stored
   continuation turns from before this change must stay classified as non-operator text).
8. `shared/session_scan.py`: rewrite the comments that describe the threshold.
9. Tests, in the same milestone so its gate can pass:
   - delete `tests/memory_checkpoint_*.py` (native and real-model scripts for the automatic
     request only); anything in them that checks `ai-new` extraction and is covered nowhere
     else moves into `tests/test_memory_checkpoint.py`;
   - `tests/test_memory_checkpoint.py` and `tests/test_memory_core.py`: delete the threshold,
     switch, decide, gate-integration, audit, `checkpoint_requests` and `PostToolUse` opt-in
     tests (`RegisterPostToolUseOptInTests` and similar); keep extraction, validity and
     `latest_valid_checkpoint` tests minus re-arming-baseline cases; add tests for the
     in-place drop (other tables' rows unchanged, idempotent, v2 store still migrates,
     `insert_checkpoint` works with the table absent) and for a stale `PostToolUse` hook call
     returning without import;
   - `tests/test_memory_install.sh` (the case near lines 291-306 that asserts an opted-in
     `PostToolUse` hook survives install): rewrite it to seed, in an isolated `HOME`, a
     kit-owned `PostToolUse` group and a foreign one, run `install.sh` and `recall on claude`,
     and assert the kit group is gone, the foreign group stays, and `Stop`, `SessionStart`,
     `PreCompact` stay.

Verification (one gate for M1): `python3 -m unittest discover -s tests -p 'test_memory_*.py'`
passes; `bash tests/test_memory_install.sh` passes; `python3 tests/memory_opencode_native.py`
(real `opencode` binary against its local fixture provider) shows the edited `memory.ts` loads
and still delivers the after-compaction text; `git grep` for the five removed variables,
`checkpoint_requests`, `decide_from_store`, `resolve_threshold`, `peek_live_occupancy` and the
`checkpoint-request` slice returns only `origin.py`'s envelope kind, the in-place drop and its
test, `CHANGELOG.md`, briefs, plans and the archive.

## M2 — Documentation

1. Docs describe the system as it is: `docs/memory.md` (remove the automatic-request,
   threshold, real-model compliance, mid-turn and audit sections; state that hand-offs are
   manual via `ai-new`), `docs/user-guide.md`, `docs/platforms.md`, `docs/commands.md`,
   `README.md`, `docs/index.html`, `docs/pa2s.md`, `shared/tutorial.md`,
   `claude/skills/recall/SKILL.md` and its Codex/OpenCode counterparts, and the `ai-new` /
   `ai-resume` command texts where they mention automatic requests, thresholds or `--audit`.
2. `CHANGELOG.md` `Unreleased` records the removal and the five retired variables.
3. The memory plan (`2026-12-06-session-recall.md`), per brief acceptance item 8:
   - M3's automatic request marked retired by this plan;
   - M4 verification step 1 reaches its checkpoint through `ai-new`; step 10 and the
     `/ai-new` bullet compare against the last valid checkpoint; the validity bullet drops the
     re-arming arithmetic; the continuity clause "unless its checkpoint was opted into" goes;
   - M5: arm 3 (the threshold arm) and the "whether the checkpoint stays on by default"
     question are removed as answered; arm 2 stays as the after-compaction-delivery
     comparison against arm 1, with only its `MRCALL_KIT_SESSION_MEMORY_CHECKPOINT=off`
     setting dropped; the paragraph naming `MRCALL_KIT_SESSION_MEMORY_CODEX_CHECKPOINT`, the
     observation of tokens spent answering checkpoint requests, and the "with checkpoint
     requests off" clause in the automatic-closure paragraph are rewritten without the
     request.
4. `docs/active-context.md` drops the 100,000/200,000 threshold sentence and the Codex
   automatic-checkpoint mention (lead, during closure).

Verification: `python3 shared/scripts/doc-check.py --repo .` is clean; `git grep` for the
removed variables finds nothing in current docs.

## M3 — Operator machine and native verification (lead)

1. Remove `MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS` from `~/.claude/settings.json` (keep
   `MRCALL_KIT_SESSION_MEMORY=off`, which belongs to the model router). Re-run the installer's
   memory refresh from this checkout; confirm `Stop`, `SessionStart`, `PreCompact` remain and
   no kit `PostToolUse` group exists.
2. Interactive Claude Code session in tmux, in a scratch harness repository with an isolated
   `MRCALL_KIT_MEMORY_HOME` and `MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS=1000` exported
   (the same scenario as the control run): turns past the old threshold end with the model's
   ordinary answer, no `Stop` block, no `checkpoint_requests` table. Then the real `/ai-new`
   in that session records a valid checkpoint, and `recall resume` from a second session
   returns it.
3. Copy the control store into a fresh isolated `MRCALL_KIT_MEMORY_HOME` with no new client
   files; record per-table row counts; run `recall status --json`; assert no threshold or
   pending-request fields, the table is gone, and every other table's count is unchanged.

## M3 finding — `/ai-new` hand-off missed on Claude Code

The M3.2 run showed `/ai-new` printing a valid block that `recall resume` did not find: the
Claude reader extracted blocks only from a turn's final answer, and `/ai-new` ends its turn with
the resume line after running a command. The automatic request had masked this, because its
block was the final answer. Fixed in scope, since `ai-new` is now the only hand-off path:
`shared/session_scan.py` keeps the latest assistant text of a turn carrying the open delimiter,
`claude_reader.py` and `opencode.py` pass its valid block as the turn's fallback checkpoint
(`checkpoint.valid_handoff`), and `tests/test_memory_checkpoint.py` covers the split turn and the
delimiter's single source. Verified natively: a fresh interactive session ran `/ai-new`, `/clear`
and `/ai-resume <ID>`, and the resumed session restated the hand-off, with no rebuild.

## Closure

Milestone review of M1+M2 by a fresh reviewer before M3; final review through the user path;
`doc-end` (doc-critic, completion check/finalize, release decision per
`docs/documentation-harness.md`).

## Rollback

Revert the implementation commits and re-run the installer so the installed copy and hook
registration match the reverted code. A store whose `checkpoint_requests` table was dropped
gets it recreated empty by the older code's `CREATE TABLE IF NOT EXISTS`; the lost rows were
request bookkeeping only. Restore the settings line by hand if wanted.
