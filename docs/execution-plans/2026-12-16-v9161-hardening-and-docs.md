---
status: active
---
# Post-v9.16.0 Hardening and Documentation Closure (`v9.16.1`)

Brief: [2026-12-16-v9161-hardening-and-docs.md](../briefs/2026-12-16-v9161-hardening-and-docs.md)

## Goal and delivery contract

Resolve every blocking finding raised during the multi-model post-`v9.16.0`
reviews and `gpt-6.3-astra` (`xhigh`) `REVISE` verdict, reconcile public docs,
landing site, and SVGs with `main` code reality, verify end-to-end, obtain a
fresh `gpt-6.3-astra` `APPROVED` verdict, and cut `v9.16.1` via
`shared/scripts/release.sh v9.16.1`.

Note: Because remediation lands as hotfix `v9.16.1` directly on top of
`v9.16.0` (`main` commits `33b9c9d..e81675d` plus remediation commits), the
ordered milestones below record the paired brief/plan trace, intermediate
reviews, and final release gates for the integrated `v9.16.0..v9.16.1` delta.

## Milestones

1. **M1 — Initial Layer 1–3 hardening & doc reconciliation (`f55f25f`)**
   - Hardened `shared/board/` (`mode=ro`/`immutable=1`, `urllib.parse.quote`,
     `recursive_triggers=ON`, `.lock` `fstat`, global `lift`/`reply`),
     `shared/supervision/` (`review.deliver()` veto/observation check, cron env
     propagation, atomic `replace_claims`, cross-runtime `refresh` keys,
     dashboard channel reply rules), and `shared/dashboard/` (private venv
     support, isolated preview, `launch_supervision` validation, `flock` /
     race-safe `stop_dashboard`, `401` UTF-8 token check).
   - Ran 21 `tests/test_*.sh`, isolated `PYTHONNOUSERSITE=1` venv probe,
     isolated real-user E2E dashboard/board/supervision trial, 500 affected
     pytest tests (28 root-only skipped), `doc-check.py`, and two `doc-critic`
     passes (`APPROVED` on the 6 doc fixes prior to `e81675d`).
   - Fresh `gpt-6.3-astra` (`xhigh`) final review on `v9.16.0..e81675d` returned
     **REVISE** with 12 concrete blocking findings plus the missing `v9.16.1`
     work trace.

2. **M2 — First remediation pass (`770cc65`)**
   - **Finding 1 (cron rollback):** `cron.activate()` preserves preexisting
     active bindings on cron failure; `launch_supervision()` activates cron
     before creating the dashboard mandate/task so failed cron launches neither
     pause existing tasks nor orphan the new task ID.
   - **Finding 2 (atomic claim updates):** `create_task()`, `update_task()`,
     `task_state()`, and `detach()` validate `actor` up front and execute
     `_claim()` / `_release()` only after SQLite mutations, triggers, and
     audit rows succeed.
   - **Finding 3 (cumulative worker-replacement spend):** `update_task()`
     retires removed targets' deltas into `retired_spend` / `retired_by_session` /
     `retired_unknown` and clears their baselines; both `Store.spend()` and
     `dashboard/data.py:_ro_task_spend()` accumulate retired + active spend.
   - **Finding 4 (stale/removed-target review delivery):** `_fence()` clears
     `review_message`, `review.py` stamps `generation` onto queued
     `review_message` state, and `deliver()` refuses delivery if `target` was
     removed or `generation` drifted.
   - **Finding 5 (dashboard channel CLI boundary):** `task_state(..., action='resume')`
     refuses resuming parked or challenging dashboard-channel tasks via CLI.
   - **Finding 6 (schema-2 target collision & runtime message keys):**
     `Store.bind()` checks existing binding `target_ids` in schema < 3;
     `observe.store_messages()` scopes non-Codex `messages.id` and `ref` by
     runtime so colliding UUID + message ID across Claude and Codex persist
     without overwriting.
   - **Finding 7 (validate before observe):** `cli.create_task()` and
     `cli.update_task_cli()` validate targets/binding/revision/changes before
     calling `observe.baseline()`; `dashboard/data.py` validates
     `task.supervisor_id` and `task.target_ids` before transport probes or
     staging.
   - **Finding 8 (stale allowance freshness):** `observe_session()` clears stale
     `allowance` when `allowance` is missing or flagged `unknown`; `_measurable()`
     refuses `stale_since` or `'allowance' in unknown`.
   - **Finding 9 (`--board-home` cron propagation):** `server.py` passes
     `self.state.board_home` into `launch_supervision(..., board_home=...)`,
     exporting `MRCALL_KIT_BOARD_HOME` to `Cron`.
   - **Finding 10 (private venv `websockets` precedence):** `launch_supervision()`
     prepends `site_packages_dir` to `sys.path[0]`, evicts non-venv
     `websockets*` modules from `sys.modules`, and catches `ModuleNotFoundError`
     in `importlib.util.find_spec()`.
   - **Finding 11 (overview per-section degradation & UI fields):** `overview()`
     catches errors independently across `recall`, `board`, and `supervision`;
     `ui.py` renders `section.error`, `park.request.item`, and
     `park.request.cites` safely via `textContent`.
   - **Finding 12 (public promises & SVGs):** `README.md`, `docs/index.html`,
     `docs/assets/pa2s-flow.svg`, `docs/assets/pa2s-hero.svg`, and
     `docs/assets/pa2s-pillars.svg` aligned with token-only mixed-runtime
     limits and current `main` client continuity (`Claude Code`, `Codex`,
     `OpenCode`, with zero unshipped branch claims on `agy`).
   - Fresh `gpt-6.3-astra` (`xhigh`) final review on `v9.16.0..770cc65` returned
     **REVISE** with 10 blocking findings (8 functional/edge regressions,
     remaining doc/SVG contradictions, and missing `doc-check.py --completion`
     evidence chain).

3. **M3 — Remediation of `770cc65` review findings (1–10) & completion chain (current)**
   - **Finding 1 (target exclusivity across `pause`/`block`/`resume`/`reactivate`):**
     every transition in `shared/supervision/store.py` into `active` or `blocked`
     (`create_task`, `update_task`, `task_state`, `reactivate`,
     `record_dashboard_operator_reply`) acquires exclusive target claims via
     `_stage_claim()`, and `pause`/`complete`/`fail`/`cancel` release via
     `_stage_release()`. Resuming a `paused` dashboard-channel task with an
     open park moves it back to `blocked` (keeping the park open until answered
     via `POST /api/supervision/park-reply`) once its targets are claimed.
   - **Finding 2 (coordinated two-DB commit & atomic batch release):**
     `Ledger.release_many()`, `Ledger.staged_replace_claims()`, and
     `Ledger.staged_release_many()` run inside `Store.transaction()` so
     `state.sqlite3` commits before `ledger.sqlite3` commits and any SQLite
     `COMMIT` error rolls back both databases cleanly.
   - **Finding 3 (invalidate in-flight convergence reviews):** `_fence()` marks
     open `convergence` reviews (`requested`/`running`) as `invalidated`;
     `review.collect()` stops overwriting invalidated rows;
     `review.apply_convergence()` skips invalidated/inactive reviews and refuses
     to redirect verdicts targeting removed targets.
   - **Finding 4 (per-target `target_since` worker windows):** `create_task()` and
     `update_task()` track `payload['target_since'][sid]`; `observe.session_since()`
     drives `worker_baselines()`, `observe.refresh()`, and `Scheduler._observe()`
     so post-exclusion/pre-reinsertion worker tokens are excluded.
   - **Finding 5 (`allowance_percent` baseline & unknown propagation):**
     `Store._init_allowance_tracker()` records the initial allowance on task
     creation and on unit switch to `allowance_percent`; `cli.update_task_cli()`
     refreshes allowance snapshots on unit switches; `observe.track_allowance()`
     marks `readable=False` when current spender readings disappear; both
     `Store.spend()` and `dashboard/data.py:_ro_task_spend()` report `value=None`
     and non-empty `unknown` when readings go missing.
   - **Finding 6 (upgrade-safe Claude message deduplication):**
     `observe.store_messages()` skips unprefixed legacy `v9.16.0` rows in
     `messages` with matching text/turn/client ID so upgrades never mint
     duplicate `ref` tokens or spuriously reactivate blocked tasks.
   - **Finding 7 (dashboard launch pre-validation & post-cron rollback):**
     `launch_supervision()` validates task structure and targets before
     transport probes, checks spender usage before cron activation or mandate
     recording, and rolls back newly bound entries and newly installed cron rows
     on late failures.
   - **Finding 8 (`overview()` malformed JSON isolation):**
     `_read_supervision_root()`, `read_recall()`, `read_board()`, and
     `overview()` catch `(sqlite3.Error, DashboardError, ValueError, KeyError, TypeError)`
     per section so corrupt DB JSON degrades only its section.
   - **Finding 9 (remaining docs, skill, and SVG alignment):** update
     `shared/skills/pa2s-tutorial/SKILL.md`, `docs/assets/pa2s-hero.svg`,
     `docs/assets/pa2s-pillars.svg`, `docs/user-guide.md`, `docs/active-context.md`,
     and `CHANGELOG.md`.
   - **Finding 10 (`doc-check.py --completion` evidence chain):** initialize
     task `v9161` against `v9.16.0` base, record immutable approved artifacts
     and independent `brief-review`, `plan-review`, `M3` `milestone-review`,
     `critic` (`doc-critic`), `pre-review` check (`--completion check --phase pre-review`),
     fresh `gpt-6.3-astra` `xhigh` `final-review`, and `--completion finalize`.

## Verification & closure evidence

- Recorded M1/M2 checks prior to M3: primary suites `27 passed` (`73.80s`),
  core & Claude supervision suites `120 passed` (`392.37s`), `shared/scripts/tests`
  `279 passed` (`113.84s`), all 21 `tests/test_*.sh`, isolated
  `PYTHONNOUSERSITE=1` supervision venv probe, and isolated XDG E2E trial
  (`E2E_REAL_USER_TRIAL: PASS`).
- M3 verification, regression tests for Findings 1–8, `doc-critic`, and
  `final-review` (`gpt-6.3-astra` `xhigh`) are tracked and bound to exact
  content digests under `doc-check.py --completion check --task v9161`.

## Work-trace decision

Keep this `2026-12-16-v9161-hardening-and-docs` brief + plan pair in Git as
the v9.16.1 hotfix trace linked from `docs/active-context.md` (status
transitions from `active` to `completed` via `doc-check.py --completion finalize`
after final review approval).
