---
doc_baseline_commit: a38dc2f4e1550afef4163665951b9b9e8a2ce919
doc_baseline_date: 2026-12-16
---

# Active Context

<!-- doc-scope:start -->
Scope: Volatile snapshot of current verified state, unresolved work, and immediate next actions; never session history or durable design.
<!-- doc-scope:end -->

## State now

Session recording and `recall` ([contract](memory.md)) are active on the maintainer's machine for Claude Code, Codex, and OpenCode (`recall status`), with Codex running hooks once trusted. The [memory plan](execution-plans/2026-12-06-session-recall.md) has completed M1–M3 (`tests.test_session_recall_native_v2`), not M4–M7; Claude checkpoints default to 100,000 tokens (overridable via `MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS`, set to 200,000 on the maintainer's machine), hooks use best-effort exit-0 wrappers, and `doc-check.py --startup` surfaces `advisories.memory`. Explicit `ai-new`/`ai-resume` handoffs have native evidence on Claude Code and Codex (OpenCode installs unverified); `get.sh` / `install.sh` keep `memory` dormant by default ([platform register](platforms.md)), and automatic continuity at every start stays open.

The supervision controller, debugger role, opt-in shared `board`, and opt-in local `dashboard` ([board-and-dashboard](board-and-dashboard.md), [delivery plan](execution-plans/2026-12-16-shared-board-and-dashboard.md), [v9.16.1 hardening plan](execution-plans/2026-12-16-v9161-hardening-and-docs.md)) ship on `main`. Python observes Codex and Claude Code across same-runtime or mixed schema-3 bindings (`target_runtimes`), checks board `veto` markers before `intervene` and convergence interventions (`review.deliver()`), enforces `operator_channel: {"kind": "dashboard"}` via `POST /api/supervision/park-reply`, keeps a trigger clock, preserves `retired_spend`, uses per-target `target_since` worker windows, measures `tokens`-only spend across mixed runtimes, validates tasks/targets before probes, stages SQLite/ledger claims atomically (`staged_replace_claims`/`staged_release_many`) across `block`/`resume`/`detach`, invalidates in-flight convergence reviews on fence changes, requires non-stale `allowance` snapshots (`value: null` + `unknown` when readings vanish), deduplicates pre-`v9.16.1` Claude messages, and logs every kit message (`supervision.md`). Schema 1 (read/stop-only) and Schema 2 (single-runtime) roots keep their existing contracts without forced migration. Opt-in `board` isolates peer SQLite (`0700`/`0600`, `fcntl.flock`, `recursive_triggers=ON`, `mode=ro`/`immutable=1`, canonical repo resolution); opt-in `dashboard` binds `127.0.0.1` (bearer auth, `SameSite=Strict`, `X-PA2S-CSRF`, strict `textContent` CSP, corrupt JSON / store error degradation, isolated temp-ledger preview, pre-probe validation + cron rollback, supervision `websockets==16.1` venv isolation, single-instance flock, `uninstall.sh` shutdown). Deterministic CLI/HTTP/install suites, local replays, passive Codex 0.169.0 reads, a Claude 2.1.323 adapter probe, and non-spawning CLI probes (`claude` 2.1.323, `codex` 0.177.4) pass with no live cron/supervisor active; role contract: [roles README](../shared/roles/README.md#diagnostic-handoff).

Persistent Codex goals run in the existing user account by default (optional Linux-user isolation in `supervision.md#persistent-goals`); automatic stasis intervention is verified by fixture checks and one native lead run ([stasis plan](execution-plans/2026-11-01-goal-stasis-intervention.md)). Harness v9 uses root `AGENTS.md` and task-bound completion evidence (`documentation-harness.md`), leaving downstream profiles explicit and migration staging link-safe. Codex roles inherit the session model while Claude/OpenCode follow `/ai-budget` (`reread-guard.md`). Scope guard is accepted; verification notifications remain dormant; automatic `av` stays off (`runtime-completion.md`).

## Unresolved

- `agy` and `muse` support shared skills and opt-in `board` (`--runtime`/`--session-id`), without `recall` readers or runtime hooks in the current repository.
- Live mixed-runtime peer turns, convergence-review park challenges, spend-ceiling stops, task conclusions, and live Codex `turn/interrupt` remain unexercised end-to-end (`thread/list` in sandboxed probes and Claude reads without an active root session fail explicitly; bypassed Claude sessions hold kit messages for approval).
- On Codex, memory hooks are terminal-observed only; split resumed sessions and automatic checkpoints remain unobserved, and `/hooks` re-trusts changed definitions without content verification in `recall status`.
- Memory record open items: non-atomic prompt-history import, 10s busy lock wait, symlinked `settings.json` / `CLAUDE_CONFIG_DIR` / `MRCALL_KIT_HOME` gaps, partial `recall on` failures, unobserved OpenCode native round trip (isolated homes only; mid-turn Claude checkpoints refused by API), and ungraded benchmark answers.
- Under a parked task, Python enforces no spend ceiling, cannot stop a runaway lead, and does not re-check acceptance against later operator messages; the local goal service is stopped and disabled (predating the account ledger).
- Deterministic runtime interception does not cover whole-lifecycle bypasses, `doc-critic` read boundaries, routed session-memory skips, or `nr` misuse; OpenCode plugin notifications (`2.5.0`) and OpenCode 1 remain unverified, and Claude `execute` at low/medium sits below its coding floor.

## Next

- Release `Unreleased` (`CHANGELOG.md`) as `v9.16.1` via `shared/scripts/release.sh` after M3/M5 reviews, `doc-critic`, and final review.
- Memory plan: finish M4 auto-continuity text/checks before remaining M4–M7 (M5 waits for operator spend limit).
- Complete native verification for [supervisor token reminder](execution-plans/2026-10-27-supervisor-token-reminder.md); keep downstream profile orientation, migration, verification bindings, and model-resolution refreshes explicit.
