---
doc_baseline_commit: a38dc2f4e1550afef4163665951b9b9e8a2ce919
doc_baseline_date: 2026-12-16
---

# Active Context

<!-- doc-scope:start -->
Scope: Volatile snapshot of current verified state, unresolved work, and immediate next actions; never session history or durable design.
<!-- doc-scope:end -->

## State now

The session record and the `recall` command ([contract](memory.md)) are active on the
maintainer's machine for Claude Code, Codex and OpenCode (`recall status` shows the store, the
registrations and the hook log); Codex runs the kit's hooks once the operator trusts them in the client. The
[memory plan](execution-plans/2026-12-06-session-recall.md) has completed M1 to M3 (inputs
frozen, baseline sealed: `python3 -m unittest tests.test_session_recall_native_v2`), not M4
to M7. The checkpoint asks a Claude Code session for a hand-off at each threshold of growth: 100,000
tokens by default, 200,000 on the maintainer's machine through
`MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS`. Each registered memory hook runs a command that exits 0
whatever the script does, with a timeout, and `recall status` names an older registration; the
maintainer's Claude Code and Codex registrations carry that form. `doc-check.py --startup` reports a
memory health advisory for recent hook failures, a lost registration or an unreadable session file
(`python3 ~/.config/mrcall-ai-kit/doc-check.py --repo . --startup --json`, `advisories.memory`).
`ai-new` records an explicit hand-off. `ai-resume` can reopen the most recent other
project session without an ID. The explicit round trip has native evidence on
Claude Code and Codex; OpenCode's `/ai-new` and `/ai-resume` install and remain
unverified with a real model. `get.sh` provides a POSIX `curl | sh` bootstrapper
over `install.sh` (which accepts comma-separated `--environment` lists while
keeping `memory` dormant by default); client capabilities live in
[the platform register](platforms.md). Automatic continuity at every start remains open.

The supervision controller, debugger role, opt-in shared `board`, and opt-in
local `dashboard` (`board-and-dashboard.md`,
[delivery plan](execution-plans/2026-12-16-shared-board-and-dashboard.md),
[v9.16.1 hardening plan](execution-plans/2026-12-16-v9161-hardening-and-docs.md)) are
on `main`. Python observes Codex and Claude Code across same-runtime or mixed
schema-3 bindings (`target_runtimes`), checks active board `veto` markers
read-only before `intervene` and convergence-review interventions
(`review.deliver()`), enforces `operator_channel: {"kind": "dashboard"}` via
`POST /api/supervision/park-reply`, keeps a trigger clock, preserves
`retired_spend` across target replacements, uses per-target `target_since`
worker windows, measures closures and `tokens`-only spend across mixed
runtimes, validates tasks/targets before session reads, stages ledger claims
across atomic SQLite commits (`staged_replace_claims`/`staged_release_many`)
and `block`/`resume`/`detach` exclusivity, invalidates in-flight convergence
reviews on fence changes, requires non-stale `allowance` snapshots for
`allowance_percent` (returning `value: null` with `unknown` when readings
vanish), deduplicates pre-`v9.16.1` unprefixed Claude messages, records every
kit message in the account ledger, and refuses unsupported actions;
`supervision.md` states what it enforces and what a model judges. Schema 1
(read/stop-only) and Schema 2 (single-runtime) state roots stay active without
migration. Opt-in `board` isolates peer SQLite (`0700`/`0600`, `fcntl.flock` WAL
init, `recursive_triggers=ON` append-only triggers, WAL-safe
`mode=ro`/`immutable=1` reads, canonical repo resolution) from `doc-harness`;
opt-in `dashboard` binds `127.0.0.1` with ephemeral bearer auth, `HttpOnly;
SameSite=Strict`, `X-PA2S-CSRF`, strict CSP with `textContent` rendering,
per-section error degradation on corrupt `tasks.payload` JSON or unhealthy
stores, isolated temp-ledger preview, pre-probe launch validation with strict
binding/cron rollback, supervision `websockets==16.1` venv isolation,
single-instance flock, and `uninstall.sh` shutdown. Deterministic
CLI/HTTP/install suites, isolated XDG install/board/dashboard/uninstall trials,
local supervision replays, passive Codex 0.169.0 reads, a Claude 2.1.323
adapter probe, and non-spawning CLI probes (`claude` 2.1.323 and `codex`
0.177.4 `supports_interrupt`, `codex app-server` `initialize`) pass; no live
supervision cron entry or supervisor session remains. Role-discipline and
test-blocker judgment remain unverified model instructions. Role contract:
[the role document](../shared/roles/README.md#diagnostic-handoff).

Persistent Codex goals run a Python controller in the existing account by default;
separate Linux users and sudo are optional protected-deployment requirements.
Local setup retains existing sessions and lifecycle/acceptance checks. Same-account
operator authority follows instructions, not a security boundary. Deployment,
verification status and supported limits are in `supervision.md#persistent-goals`.
Automatic stasis detection observes consumed lead turns and injects corrective
prompts after failed acceptance with report-only activity. Installed fixture
checks cover delivery, restart and execution/unknown/active distinctions. Native corrective delivery is verified for one bound lead. Useful model behavior and product restoration remain separate
acceptance obligations. The
[stasis plan](execution-plans/2026-11-01-goal-stasis-intervention.md) retains
reviewed mechanics and deployment evidence.

Harness v9 uses root AGENTS.md and task-bound completion evidence. Installed
commands/checker use v9; each downstream repository still requires its own profile
check and explicit migration when needed. The checker rejects stale/missing evidence
when invoked; whole-lifecycle bypass and agent judgment are not authenticated.
`documentation-harness.md` owns skill resolution, reviewed delivery, customized
migration, preservation/rollback and releases. Migration compatibility reports are
optional. [Migration staging](documentation-harness.md#profile-and-version-handshake)
preserves sibling links and validates links back into the target against staged content.

Codex roles inherit the session model; Claude/OpenCode roles follow `/ai-budget`.
Generated agents carry bounded mandate-completion and final-answer re-read rules.
Private reasoning and long-session reliability are unverified. Existing sessions
need discovery refresh for new profiles. Runtime-specific support and installation
limits remain in `reread-guard.md` and the role contract.

Scope guard is accepted within its measured limits; further native trials are
waived. Verification notification adapters remain dormant. Direct task-bound
verification warnings are advisory; native display and Codex hook trust are
unverified. Their durable contracts retain the actual evidence boundaries.
Automatic av remains disabled; manual av is available. Installation preserves
foreign registrations/history and does not reload cached sessions. The protected
goal service does not reactivate this retired path (`runtime-completion.md`).

## Unresolved

- `agy` and `muse` support shared skills and opt-in `board` (`--runtime`/`--session-id`), without `recall` readers or runtime hooks in the current repository.
- Live mixed-runtime peer turns remain unexercised end-to-end: non-spawning probes check `claude` 2.1.323 and `codex` 0.177.4 `supports_interrupt` and `codex app-server` `initialize`, while `thread/list` in the sandboxed probe and Claude transcript reads without an active root session fail explicitly.
- On Codex the kit's memory hooks are observed from the terminal client only; a resumed session split over several files is unobserved. Its automatic checkpoint request is opt-in. The retained native trials produced no hand-off through that hook. Codex runs a changed hook definition only after the operator trusts it again in `/hooks`; `recall status` reads Codex's trust table and says whether an entry exists, not whether it matches the current definition.
- Open from the independent review of the record: the prompt-history import is not one transaction and its matching ignores time; a hook waits up to the store's busy timeout (about 10 s) on a locked store; registration does not keep a symlinked `settings.json`, ignores `CLAUDE_CONFIG_DIR`, misses the kit's hooks after `MRCALL_KIT_HOME` changes, and a multi-client `recall on` is not all-or-nothing.
- A checkpoint is recorded from a real Claude Code session (2026-12-09, `missing_fields_json: []`); OpenCode's own round trip with a real model is still unobserved. Its mid-turn request on Claude Code is off: the API refused both real trials. Its frequency waits for M5.
- The OpenCode memory plugin is verified with a real model in isolated homes only; in the maintainer's installation it imported one headless session whose model call failed.
- The memory measurement has no second arm, grader view or report; its answers are ungraded.
- The controller repair is merged into `main` without a native trial
  conclusion; its [plan](execution-plans/2026-11-14-supervision-controller-repair.md)
  is failed. Never observed on live sessions: the challenge on a park requested by a convergence review, a spend
  ceiling with its stop, and the conclusion of a task. `turn/interrupt` on a live
  Codex turn is unverified.
- While a task is parked Python enforces no spend ceiling, and a park does not
  stop the lead: a lead that keeps working under a parked task has no hard stop.
- Python does not compare acceptance items with later operator messages; a task
  the supervisor did not update is read as written by every fresh-context run.
- A Claude Code session in bypass-permissions mode holds a kit message for its
  user's approval; this is read from the client and not exercised.
- The goal service on this machine is stopped and disabled; its deployed copy
  predates the account ledger.
- The critic's documentation read boundary in the shipped build has no native
  trial evidence; native evidence covers the M2 prototype and the pre-repair
  integrated-v2 build. The operator waived a further native matrix.
- Whole-lifecycle bypass remains possible. The deliberate native bypass still
  completed without evidence creation or an independent runtime denial.
- The tested Claude 2.1.280 print configuration fails startup/documentation
  migration requirements: router-created files exceed limited task scope, and
  documentation edits encounter the scope guard. Instruction loading also
  depends on coexistence settings; do not infer support from the version alone.
- OpenCode's measured explicit-directory paths do not establish substantial
  development, interactive behavior, or its `orchestrator` role.
- Scope-guard capabilities beyond the documented real-client paths are unverified. On the installed
  OpenCode 2.5.0 the verification-warnings plugin loads and shows no notification; both ported plugins are unverified on OpenCode 1.
- A routed session can skip its instructed session-memory file. A model can
  also misuse an installed model-invocable `nr`; both boundaries still rely on
  instructions rather than deterministic interception.
- Claude `execute` at low/medium remains below its recorded coding floor in
  the existing model selection. Role quality on real tasks, other machines'
  installations, and other OpenCode providers are not established.

## Next

- Release `Unreleased` (`CHANGELOG.md`) as `v9.16.1` via `shared/scripts/release.sh` after verification and final review.
- Memory plan: the rest of M4's first deliverable (the automatic continuity text at every start and after a clear, and its native checks), then the rest of M4 onward in the plan's order. M5's long task waits for the operator's spending limit after its three probe sessions.
- The [supervisor token plan](execution-plans/2026-10-27-supervisor-token-reminder.md)
  keeps its reminder in every kit message to an entrusted session, the question
  for the operator excepted; its native behavioral verification remains pending.
- Continue downstream orientation from each target's actual profile; migration
  remains an explicit task and legacy profiles must not be upgraded implicitly.
- Activate verification notifications only when wanted, with an explicit native
  session/task binding; direct checks remain available without that binding.
- Refresh resolved models when their evidence changes, using the documented
  resolver and generation workflow.
