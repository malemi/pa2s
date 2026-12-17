---
status: active
---
# Post-v9.16.0 Hardening and Documentation Closure (`v9.16.1`)

Brief: [2026-12-16-v9161-hardening-and-docs.md](../briefs/2026-12-16-v9161-hardening-and-docs.md)

## Goal and delivery contract

Resolve every blocking finding raised during post-`v9.16.0` reviews across
`board`, cross-runtime `supervision`, the `127.0.0.1` `dashboard`, public docs,
landing page, and SVG assets, complete full `doc-check.py --completion`
verification and independent milestone + final `reviewer` gates (`APPROVED`),
and cut `v9.16.1` via `shared/scripts/release.sh v9.16.1`.

Ordered dependencies:
- **M1 (`f55f25f`)** and **M2 (`770cc65`)** established Layer 1 (`shared/board/`)
  and initial Layer 2–3 / doc fixes; an independent final review on `770cc65`
  returned `REVISE` with 10 blocking findings.
- **M3** (supervision transaction/state machine, worker/allowance/upgrade
  invariants) precedes **M4** (dashboard launch/degradation, which imports
  `shared/supervision/`) and precedes **M5** (docs/active-context/CHANGELOG
  reconciliation, completion gate chain, and Phase 5 release).
- Inside **M3**, coordinated two-DB transaction staging (**M3a**, `ledger.py` +
  `Store.transaction()`) precedes lifecycle target-exclusivity enforcement
  (**M3b**, `create_task`/`update_task`/`task_state`/`detach`/`reactivate`/
  `record_dashboard_operator_reply`).

## Milestones

1. **M1 — Initial Layer 1–3 hardening & doc reconciliation (`f55f25f`, closed)**
   - Hardened `shared/board/` (`mode=ro`/`immutable=1` + `quote()`,
     `PRAGMA recursive_triggers=ON`, `.lock` `os.fstat()`, global `lift`/`reply`).
   - Added initial Layer 2–3 hardening and documentation reconciliation; final
     review on `v9.16.0..e81675d` returned `REVISE` (12 findings).

2. **M2 — Remediation pass (`770cc65`, closed)**
   - Addressed initial 12 findings with verified primary (`27 passed`),
     supervision (`120 passed`), script (`279 passed`), and shell checks plus
     `doc-critic` (`APPROVED`).
   - Independent final review on `v9.16.0..770cc65` returned `REVISE` with 10
     remaining blocking findings (reproduced edge regressions, remaining
     skill/SVG/guide discrepancies, and missing `doc-check.py --completion`
     trace).

3. **M3 — Supervision atomicity, exclusivity, review/worker/allowance/upgrade invariants**
   - *Owned files:* `shared/supervision/ledger.py`, `shared/supervision/store.py`,
     `shared/supervision/review.py`, `shared/supervision/observe.py`,
     `shared/supervision/scheduler.py`, `shared/supervision/cli.py`,
     `tests/test_supervision_cross_runtime.py`.
   - **M3a — Coordinated two-DB claim ordering (Finding 2):**
     - `Store.transaction()` in `shared/supervision/store.py` collects the
       claim changes its body stages and applies them around the
       `state.sqlite3` commit in a fixed order. First, one committed
       `ledger.sqlite3` transaction refuses a target that another live task
       holds and upserts every claim the new state needs, deleting nothing.
       Second, a new ledger `BEGIN IMMEDIATE` re-validates, inside that write
       lock, that every required claim still names this exact state root and
       task, and aborts when one was lost or cannot be verified;
       `state.sqlite3` commits while the lock is held, and only then are this
       task's own claims that the new state no longer needs deleted and the
       ledger committed.
     - An error before the `state.sqlite3` commit completes rolls back
       `state.sqlite3` and the open ledger transaction. An error after it
       rolls back only the open ledger transaction, never `store.conn`, and
       propagates. No compensation runs and no error is swallowed: the residue
       of any failure or process death is only surplus claims that no live
       task holds, each of which `Store._claim_alive()` reports as free once
       its recorded owner no longer holds that target.
     - Every reader of ledger claims treats a claim as held only when
       `Store._claim_alive()` confirms it.
     - All claim mutations stage through `_stage_claim()` and
       `_stage_release()`, including batch `detach()` and terminal
       `task_state()` exits.
   - **M3b — Target exclusivity across lifecycle transitions (Finding 1):**
     - Acquire claims via `_stage_claim()` on every transition into `'active'`
       or `'blocked'` (`create_task`, `update_task`, `task_state` `block` and
       `resume`, `reactivate`, `record_dashboard_operator_reply`), passing
       `staged` through `observe.raise_triggers()`.
     - Reject CLI `task_state(..., action='resume')` when a `blocked`
       dashboard-channel task has an open park; when a `paused`
       dashboard-channel task with an open park executes CLI `resume`, reclaim
       its targets via `_stage_claim()` and transition its status back to
       `'blocked'` (keeping the park open for `POST /api/supervision/park-reply`).
   - **M3c — In-flight review invalidation & target preservation (Finding 3):**
     - In `Store._fence()`, mark open `convergence` reviews (`requested`,
       `running`) as `'invalidated'`.
     - In `review.collect()`, abort update without overwriting if DB status is no
       longer `'running'`.
     - In `review.apply_convergence()`, skip invalidated/inactive reviews and
       refuse redirecting a verdict whose non-null `target` is absent from
       `task['target_ids']`.
   - **M3d — Per-target worker windows (Finding 4):**
     - Record `payload['target_since']` in `Store.create_task()` and update it
       per added/removed target in `Store.update_task()`.
     - Use `observe.session_since(task, session_id)` in
       `observe.worker_baselines()`, `observe.refresh()`, and
       `Scheduler._observe()` so worker tokens spent while a target was excluded
       never count after re-insertion.
   - **M3e — `allowance_percent` baselining & unknown handling (Finding 5):**
     - Initialize `counters.state['allowance']` in `Store._init_allowance_tracker()`
       on `create_task()` and when `update_task()` switches spend units to
       `'allowance_percent'`; refresh spenders in `cli.update_task_cli()` on
       unit switches.
     - Restrict `observe.track_allowance()` to `[binding['session_id'], *task['target_ids']]`
       and set `readable=False` when current spender readings disappear.
     - In both `Store.spend()` and `shared/dashboard/data.py:_ro_task_spend()`,
       retain last-known `lower_bound` while setting `value=None` and non-empty
       `unknown` whenever any spender has `stale_since`, `'allowance'` in
       `unknown`, or missing `allowance`.
   - **M3f — Upgrade-safe Claude message deduplication (Finding 6):**
     - In `observe.store_messages()`, skip unprefixed legacy `v9.16.0` rows in
       `messages` matching `(text, turn_id, client_id)` when a non-Codex runtime
       re-scans an existing transcript.

4. **M4 — Dashboard pre-validation, cron rollback, and JSON error isolation**
   - *Owned files:* `shared/dashboard/data.py`, `shared/dashboard/server.py`,
     `shared/dashboard/ui.py`, `tests/test_dashboard_server.py`.
   - **Finding 7:** Validate full task shape (`id`, `mode`, nonempty
     `target_ids` for `completion`, `instruction`, `scope`, `acceptance`
     including caller-supplied item ids, `interval_seconds`) in
     `launch_supervision()` before transport probes, so that no input the
     store rejects on shape reaches a probe;
     verify live spender usage before cron activation or mandate recording;
     roll back newly attached bindings and newly installed/modified cron rows
     on late failures without disturbing preexisting active cron entries or
     tasks.
   - **Finding 8:** Catch `(sqlite3.Error, DashboardError, ValueError, KeyError, TypeError)`
     across `_read_supervision_root()`, `read_recall()`, `read_board()`, and
     `overview()` so corrupt JSON or a wrongly typed stored value (such as a
     non-string `board_project`) in any store degrades only that section.
   - **Private environment:** a Codex probe imports `websockets` only from
     supervision's prepared private environment and is refused with the setup
     instruction when that environment is absent.

5. **M5 — Public docs/SVGs, living-context shape, completion gate, and `v9.16.1` release**
   - *Owned files:* `shared/skills/pa2s-tutorial/SKILL.md`,
     `docs/assets/pa2s-hero.svg`, `docs/assets/pa2s-pillars.svg`,
     `docs/user-guide.md`, `docs/active-context.md`, `CHANGELOG.md`.
   - **Finding 9:** Align `SKILL.md:16-19` (`agy`/`muse` under `~/.agents/skills/`,
     no `$ai-budget` on Codex), `pa2s-hero.svg:3`, `pa2s-pillars.svg:3,84-90`
     (`MULTI-CLIENT.` with 5-client `board` + `Claude ↔ Codex` supervision),
     `docs/user-guide.md:214` (token-only mixed-runtime limits), `CHANGELOG.md`,
     and `docs/active-context.md` (~120-line living snapshot, preserving displaced
     prose in `docs/active-context-archive.md` if needed).
   - **Finding 10 & Phase 5 release order:**
     1. Commit M3–M5 changes explicitly (`status` remains `active`), then run
        independent milestone reviews (`M3`, `M4`, `M5`), `--completion attest`
        (`startup`, `impact`, `reconciliation`), `--completion mechanical`,
        `--completion focused` (preserving `content_unchanged: true`),
        `--completion snapshot`, `doc-critic` (`gate_kind: "critic"`), and
        `--completion check --phase pre-review`.
     2. Run independent `final-review` (`reviewer` gate) and register envelope
        with exact `snapshot`, `evidence_digest`, and `approved_versions`
        SHA-256 comparisons.
     3. Run `--completion finalize` (`active -> completed` and baseline update),
        commit consolidation (`docs/active-context.md`, plan), then promote
        `CHANGELOG.md` to `## v9.16.1 — <release date>` and commit `CHANGELOG.md`
        alone; initialize a fresh documentation completion task bound to that
        HEAD, complete its doc checks + `--completion finalize`, commit docs
        bump, `git push origin main`, and run `shared/scripts/release.sh v9.16.1`.

## Verification & closure evidence

- **Automated M3/M4 regressions:** dedicated test assertions covering every
  invariant in Findings 1–8 (`test_supervision_cross_runtime.py`,
  `test_dashboard_server.py`) plus full `tests/test_board_*.py`,
  `tests/test_dashboard_*.py`, `tests/test_supervision_*.py`,
  `shared/scripts/tests`, and all 21 `tests/test_*.sh` scripts (and `node` DOM
  execution of `ui.APP_JS`).
- **Real-user probes:** isolated `PYTHONNOUSERSITE=1` supervision venv
  `runtime.py setup` + `python3 -I` Codex preview import check; isolated XDG
  install/board/dashboard/uninstall E2E flow (`E2E_REAL_USER_TRIAL: PASS`).
- **Docs & shape checks:** SVG XML parse across `docs/assets/*.svg`,
  `node --check` on `docs/index.html` script, `doc-check.py --repo .`,
  `docs/active-context.md` shape check (canonical headings, ~120-line target),
  explicit `doc-critic` (`APPROVED`), and full `doc-check.py --completion check`
  and `release.sh v9.16.1` execution.

## Work-trace decision

Keep this `2026-12-16-v9161-hardening-and-docs` brief + plan pair in Git as
the v9.16.1 hotfix trace linked from `docs/active-context.md` (`active ->
completed` via `doc-check.py --completion finalize` after final approval).
