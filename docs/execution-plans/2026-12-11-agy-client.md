---
status: planned
created: 2026-12-11
brief: ../briefs/2026-12-11-agy-client.md
---

# Antigravity CLI (`agy`) Client Support

Brief APPROVED by fresh external `codex exec` reviewer (round 3), SHA-256 `0bbcdfb07ecd073e229ae39e7cc6f8ea9c7f7ea40df53a0b0bf063be6b5aaa22`, Git blob `ff79875a000d6a33c9a63253b0d7e5d389b54c0d`.

All implementation tests and native `agy 1.5.29` probes run in isolated `$PROBE_HOME` directories under `/tmp/` with `HOME`, `MRCALL_KIT_HOME`, `MRCALL_KIT_MEMORY_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, and `ANTIGRAVITY_*` redirected or unset. Never install over the maintainer's live `$HOME` or primary checkout from this worktree.

Each milestone ends with an independent `codex exec --sandbox read-only --ephemeral` review against this plan and the approved brief before dependent work starts. Immutable approved artifact snapshots and raw verdict reports are retained outside the repository (under `/tmp/agy-probes/reviews/`) at each gate.

## M1 — Documentation harness skills, role agents, global AGENTS block, and installer

**Dependencies**: none (first milestone).

**Ownership**:
- `shared/roles/`: `agents.json`, `agents/agy--{debugger,execute,plan,reviewer,verify}.md`, `agy-lead.template.md`, `shared/scripts/build-agents.py`, and generated outputs `agy/agents/{debugger,execute,plan,reviewer,verify}.md` and `agy/AGENTS.block.md`.
  - Read-only roles (`debugger`, `plan`, `reviewer`, `verify`) declare `subagent: true` and `tools: [read_file, run_command]` with no `model:` line (inheriting the session model, outside `/ai-budget`). `execute` declares `subagent: true` and `tools: [read_file, write_file, edit_file, run_command]`.
  - Inline common rules, three blocks, `worker-report.md`, and `reread-checklist.md` (same composition pattern as Codex/OpenCode).
- `agy/skills/`: `doc-create`, `doc-start`, `doc-end` ONLY (thin wrappers around `WORKFLOW.md` modeled on `codex/skills/doc-*` adapted for `agy` tools). Memory skills (`recall`, `ai-new`, `ai-resume`) belong to M2.
- Global AGENTS block helper: generalize `codex/scripts/agent-roster.py` (or add a shared parameterized helper used by both Codex and `agy`) so `~/.gemini/config/AGENTS.md` receives `<!-- mrcall-ai-kit:agy-agents:start/end -->` while preserving foreign prose, Codex markers, and `~/.gemini/config/AGENTS.md -> ~/.agents/AGENTS.md` symlinks; uninstall removes only the unmodified kit block.
- `install.sh`, `uninstall.sh`, `shared/scripts/ai-help.sh`, `shared/scripts/ai-tutorial.sh`:
  - `--environment agy` and `all` (Claude Code + Codex + OpenCode + Antigravity CLI; `both` remains Claude Code + OpenCode).
  - `doc-harness` installs `agy/skills/{doc-create,doc-start,doc-end}` + `shared/skills/{doc-critic,test-prune}` to `~/.gemini/config/skills/`, `agy/agents/*.md` to `~/.gemini/config/agents/`, and the `agy` global block to `~/.gemini/config/AGENTS.md`.
  - Non-applicable features (`supervision`, `scope-guard`, `verification-warnings`, `reread`, `shortcuts`, `router`, `orchestration`, `workers`, `migrate`) skip/ignore `agy` cleanly without error.
  - `ai-help.sh` and `ai-tutorial.sh` detect `ANTIGRAVITY_AGENT` and inspect `~/.gemini/config/` when `agy` or `all` is shown.
- Tests: `tests/test_agy_install.sh` (copy/symlink `doc-harness` install, `--on-exist`, `AGENTS.md` block preservation through symlink, non-applicable feature flags, `uninstall.sh` cleanup, `ai-help.sh`/`ai-tutorial.sh`), updates to `tests/test_agents_generated.sh`, `tests/test_help_is_complete.sh`, `tests/test_tutorial_covers_features.sh`, plus isolated-home native `agy` verification of `agy agents`, `invoke_subagent` (`reviewer` omits `write_file`/`edit_file`; `execute` holds write/edit/shell), and an isolated `agy` project loading root `AGENTS.md`, bootstrapping with `doc-create`, running `doc-start`, and closing a small change with `doc-end` and `doc-critic`.

**Verification**:
- `python3 shared/scripts/build-agents.py --check`
- `bash tests/test_agents_generated.sh && bash tests/test_agent_profiles.sh && bash tests/test_agy_install.sh && bash tests/test_help_is_complete.sh && bash tests/test_tutorial_covers_features.sh`
- Isolated-home native `agy` harness and subagent checks above.

**Rollback**: Revert M1 changes (`git checkout -- ...` / remove `agy/` and `tests/test_agy_install.sh`); live `$HOME` untouched.

## M2 — Session memory reader, skills, registration, checkpoint, and after-compaction

**Dependencies**: M1 (installer `--environment agy` plumbing and M1 milestone review `APPROVED`).

**Ownership**:
- `agy/skills/`: `recall`, `ai-new` (using `ANTIGRAVITY_CONVERSATION_ID`), and `ai-resume` (adapted for `agy` `/resume` / new session wording), installed to `~/.gemini/config/skills/` by `install.sh --features memory` for `agy`.
- `shared/memory/paths.py`: `agy_home(env)` (`~/.gemini/antigravity-cli`) and `agy_config_dir(env)` (`~/.gemini/config`).
- `shared/memory/agy_reader.py`: implement `reader.py` contract (`CLIENT = 'agy'`, `COMPLETE_HISTORY = True`):
  - `discover_session_files`: `brain/<uuid>/.system_generated/logs/transcript_full.jsonl`, excluding subagents via `conversation_summaries.db` (`parent_conversation_id != ''` or `nesting_depth > 0`) and `conversation_parents`.
  - `read_session`: incremental byte-offset JSONL scan with `deadline` support; parse `USER_INPUT` (`<USER_REQUEST>` body, stripping `<ADDITIONAL_METADATA>`), `PLANNER_RESPONSE` (`model`, `input_tokens + cache_read_tokens`, `content`, `tool_calls` for `files`/`commands`), `SYSTEM_MESSAGE` (`source == 'SYSTEM'` splits continuation turn; `SYSTEM_SDK` skipped), and `CHECKPOINT` (`source == 'SYSTEM'` recorded as `Compaction`).
  - `session_meta`, `session_name` (operator title only when `history.jsonl` has `/rename <NAME>` `type: "slash_command"` for that `conversationId`; `None` for auto-titles), `read_prompt_history` (deduping first-prompt double-write), and `history_project`.
- `shared/memory/importer.py`: register `'agy': 'agy_reader'` in `CLIENT_MODULES`.
- `shared/memory/checkpoint.py`: `AGY_CLI_AUTO_COMPACT_OVERRIDE` (integer, `K`, `%` against `AGY_DEFAULT_WINDOW = 200_000`) + `default-200k` fallback when unset, and `MRCALL_KIT_SESSION_MEMORY_AGY_HEADLESS_CHECKPOINT` opt-in gate.
- `shared/memory/register.py`: `'agy'` in `CLIENTS` (not in `NAMED_ONLY`), registering `"mrcall-memory"` in `~/.gemini/config/hooks.json` with flat `PreInvocation` and `Stop` handler lists (`; exit 0`, 15s timeout); `refresh_registered_commands`, `state()`, `active_clients()`, `retention()`. Bare `recall on` activates installed non-`NAMED_ONLY` clients (`agy`-only activates only `agy`; `all` activates `claude`, `opencode`, `agy` while leaving `codex` `NAMED_ONLY`); explicit `recall on <client>` keeps strict `installed(runtime)` checks.
- Upgrade-safe `install.sh` and `uninstall.sh`:
  - Under `install.sh --on-exist skip` when BOTH `WANT_AGY` and `DO_MEMORY` are selected, if `$KIT_GLOBAL/recall` or `$KIT_GLOBAL/memory` already exists on disk and lacks `'agy'` support (or differs from the checkout's `register.CLIENTS`), `install.sh` refuses in preflight before writing any `agy` memory skill or artifacts, telling the operator to pass `--on-exist overwrite` or `--on-exist backup` (matching `install.sh`'s existing Codex role conflict preflight). If `WANT_AGY` or `DO_MEMORY` is not selected together, `--on-exist skip` proceeds normally; `install.sh` refreshes hooks via the checkout's `shared/memory/register.py`.
  - `uninstall.sh` queries `"$MEMORY_REGISTER"`'s supported `CLIENTS` before passing `agy` to `unregister`, so an older retained copy of `register.py` preserved under `--on-exist skip` still unregisters `claude codex opencode` cleanly without exiting 2 while a current `register.py` unregisters `claude codex opencode agy`.
- `shared/memory/slices.py`: include `'agy'` in `_registration_losses`.
- `shared/scripts/session_recall.py`: `--client agy` in `import` and `hook`, camelCase payload normalization, subagent skip (`conversationId != rootConversationId`), `Stop` continuation JSON `{"decision": "continue", "reason": ...}` with `continuationActive` guard, `PreInvocation` one-shot-per-compaction `injectSteps` delivery tracked against `after_compaction_deliveries`, and `ANTIGRAVITY_CONVERSATION_ID` / `ANTIGRAVITY_ROOT_CONVERSATION_ID` exclusion in `cmd_resume` and `cmd_slice("startup")`.
- Tests: `tests/test_memory_agy_reader.py` (reader, `/rename` vs auto-title, dedup, continuation turn splitting, `CHECKPOINT`, `PreInvocation` one-shot injection, `Stop` continue JSON, `AGY_CLI_AUTO_COMPACT_OVERRIDE`, `ANTIGRAVITY_CONVERSATION_ID` exclusion, and an isolated reader/import check before hook activation), plus updates to `tests/test_memory_install.sh` (dormant `agy` memory install, bare `recall on` on `agy`-only vs `all` homes, `--on-exist skip` refusal over a pre-`agy` copy install for `--environment agy --features memory`, `--on-exist overwrite` upgrade -> `recall on agy` -> `uninstall.sh` preserving foreign hooks, and `--on-exist skip` non-`agy` install + `uninstall.sh` against a pre-`agy` `register.py` stub preserving foreign hooks) and `tests/test_memory_core.py` / `tests/test_memory_resume.py`.

**Verification**:
- `python3 -m unittest tests.test_memory_agy_reader tests.test_memory_core tests.test_memory_checkpoint tests.test_memory_resume tests.test_session_recall_cli tests.test_session_recall_native_v2`
- `bash tests/test_memory_install.sh && bash tests/test_agy_install.sh`

**Rollback**: Revert M2 files; `recall off agy` / isolated homes keep live state untouched.

## M3 — End-to-end native `agy 1.5.29` verification and full regression suite

**Dependencies**: M2 (and M2 milestone review `APPROVED`).

**Ownership**:
- Native isolated-home verification scripts/tests under `tests/` exercising the real `agy 1.5.29` binary in isolated `$PROBE_HOME` directories (all live overrides redirected/unset):
  1. `install.sh --environment agy --features doc-harness,memory` (`copy` and `symlink`), bare `recall on` on both `agy`-only and `all` homes, explicit `recall on agy`, and `uninstall.sh`.
  2. Full isolated `agy` project harness run: root `AGENTS.md` loaded, `doc-create`, `doc-start` (surfacing `startup` memory while excluding the asking session), and `doc-end` with `doc-critic`.
  3. Role check: `agy agents` and `invoke_subagent` (`reviewer`/`verify` omit `write_file`/`edit_file`; `execute` holds write/edit/shell).
  4. Reader/import verification on a real `agy` session before and after hook activation, plus interactive PTY end-to-end memory checks:
     - `operator` messages recorded without duplicating the first prompt; `/rename` sets session name; `recall --operator` returns the recorded message with its `op-` reference from the shared project store.
     - Manual `/compact` delivers `<mrcall-kit-memory kind="after-compaction">` once via `PreInvocation`.
     - Mid-turn automatic compaction (`AGY_CLI_AUTO_COMPACT_OVERRIDE`) during a multi-tool turn produces a native trace proving the automatic `CHECKPOINT` step is visible before the next same-turn `PreInvocation` (`invocationNum > 0`) and triggers **exactly one** `after-compaction` injection (this is a strict pass condition; if `agy` does not expose same-turn `CHECKPOINT` before the next `PreInvocation`, stop and re-plan rather than downgrading acceptance).
     - Lowered-threshold `Stop` checkpoint stores a valid hand-off (`is_valid_checkpoint` / `missing_fields_json: []`) while preserving the original answer and without looping.
     - `/ai-new` -> new session -> `/ai-resume` completes without a manual session id.
- Full repository regression suite (`tests/test_*.sh`, `python3 -m unittest discover -s tests -p "test_*.py"`).

**Verification**: Complete logs and traces retained under `/tmp/agy-probes/m3/` and all unit/shell/native commands passing.

**Rollback**: Fix root cause in source if any native check fails; never ship workarounds.

## M4 — Documentation closure (`doc-end`), completion check, final review, rebase, and merge

**Dependencies**: M3 (and M3 milestone review `APPROVED`, with immutable approved snapshots and raw reports retained for `brief`, `plan`, `M1`, `M2`, and `M3`).

**Ownership**:
- Ownership:
  - Reconcile all affected docs to observed reality: `AGENTS.md`, `README.md`, `shared/roles/README.md`, `docs/memory.md`, `docs/documentation-harness.md`, `docs/harness-runtime-support.md`, `docs/active-context.md`, `docs/active-context-archive.md` (if pruning), `docs/execution-plans/2026-12-11-agy-client.md` (predeclare `active -> completed` for checker finalization; keep `status: active` until `--completion finalize`), and `CHANGELOG.md` (`Unreleased`).
  - Live repository-relative milestone review sources declared in `--completion init` (`reviews.milestones`) and retained with immutable pre-review copies + SHA-256 + raw reports:
    - `brief`: `docs/briefs/2026-12-11-agy-client.md`
    - `plan`: `docs/execution-plans/2026-12-11-agy-client.md`
    - `M1`: `agy/AGENTS.block.md` (verified alongside the full M1 diff)
    - `M2`: `shared/memory/agy_reader.py` (verified alongside the full M2 diff)
    - `M3`: `tests/memory_agy_native.py` (the isolated-home native verification suite, verified alongside full M3 traces/regression results)
- Closure, review, and merge sequence:
  1. Rebase `agy-client` onto current `main` (if `main` moved, re-run affected tests before closure), compare each rebased approved source (`brief`, `plan`, `M1`, `M2`, `M3`) against its retained approved snapshot and obtain fresh gate review(s) plus replacement immutable snapshots/reports for any substantively changed source, and commit all reconciled source/doc changes (keeping plan `status: active` and pre-finalization `doc_baseline_commit`) so `HEAD` holds the rebased candidate before recording closure evidence.
  2. Initialize completion task (`doc-check.py --completion init --json`) declaring `reviews` (`brief`, `plan`, `milestones: {M1, M2, M3}` using the exact live relative paths above), `plan_transition` (`active -> completed`), and `scope`; for each of `brief`, `plan`, `M1`, `M2`, and `M3`, build a task-bound `--completion result` envelope referencing this task's `task_id`/`scope_digest`, the current valid immutable approved artifact snapshot (`path`, `sha256`, including any replacement from step 1), and the raw verdict `report` path (never reusing an envelope from an earlier task). Submit lead `startup`/`impact`/`reconciliation` attestations, `--completion mechanical`, `--completion focused` (the final real-user native check), and `--completion snapshot` + explicit `doc-critic` via fresh `codex exec` + task-bound critic `--completion result`.
  3. Run `python3 shared/scripts/doc-check.py --repo . --completion check --task <id> --context-id <ctx> --phase pre-review --json`.
  4. Obtain `APPROVED` **final review** via fresh external `codex exec` over the rebased snapshot, `snapshot`, `evidence_digest`, `approved_versions` SHA-256 comparison, milestone verdicts, final-user evidence, and `doc-critic` result; record the task-bound `final-review` `--completion result`.
  5. Run full `--completion check --context-id <ctx> --json` (without `--phase`), then `--completion finalize --context-id <ctx> --json` (checker-only baseline/plan-status metadata update), and commit that finalized metadata commit alone.
  6. Fast-forward merge `agy-client` into `main` if `main` has not moved since step 1. If `main` moved after step 5's metadata commit, do not rebase the finalized `status: completed` commit directly: reset/rebuild the candidate from the pre-finalization commit (where plan `status` is still `active`), rebase onto the new `main`, re-run affected tests, obtain fresh gate review(s) if rebasing substantively changed any approved source, initialize a fresh completion task on the new `HEAD` with fresh task-bound `--completion result` envelopes referencing the current immutable approved artifacts and raw verdicts, refresh closure evidence + `doc-critic`, obtain a fresh `APPROVED` final review, run `--completion check` + `--completion finalize`, commit the new finalized metadata, and fast-forward into `main`. Never install over live `$HOME` from this worktree.
