# Post-v9.16.0 Hardening and Documentation Closure (`v9.16.1`)

## Intent

Close all security, isolation, state-integrity, and documentation findings
raised during multi-model post-`v9.16.0` review on `main` across `board`,
cross-runtime `supervision`, the local `127.0.0.1` `dashboard`, and public
user documentation before cutting `v9.16.1`.

## Scope

1. **Board (`shared/board/`):** read-only WAL-safe SQLite opens (`mode=ro` /
   `mode=ro&immutable=1` with `urllib.parse.quote()`), `PRAGMA
   recursive_triggers=ON` append-only trigger enforcement, `.lock` descriptor
   validation via `os.fstat()` before `os.fchmod()`, and global `lift`/`reply`
   with explicit `--project` verification.
2. **Cross-runtime supervision (`shared/supervision/`):**
   - `review.deliver()` observation-task refusal, read-only board `veto` check,
     and generation/target staleness gating (`_fence()` clears pending
     `review_message`).
   - Cron environment propagation (`XDG_STATE_HOME`, `MRCALL_KIT_BOARD_HOME`),
     schema-2 cross-runtime refusal before `dry_run` return, and cron rollback
     that preserves preexisting active bindings/tasks.
   - Target exclusivity across every task lifecycle transition
     (`create_task`, `update_task`, `task_state`
     `pause`/`block`/`resume`/`complete`/`fail`/`cancel`, `detach`,
     `reactivate`, and `record_dashboard_operator_reply`), coordinated two-DB
     claim ordering between `state.sqlite3` and `ledger.sqlite3` (under the
     ledger write lock, a target's claim is validated against its recorded
     owner and committed before the state that depends on it; that lock is
     then re-acquired, every required claim is re-validated against this exact
     state root and task, and the lock is held through the state commit, which
     aborts when a claim was lost or cannot be verified; only this task's own
     obsolete claims are deleted, and only after the state that drops them has
     committed; no error is swallowed and no compensation runs, so any failure
     or process death leaves only surplus claims, each reclaimable once its
     recorded owner is confirmed to no longer hold that target), and
     invalidation of in-flight
     convergence reviews during `_fence()` without target redirection when a
     verdict's target has been removed.
   - Cumulative `retired_spend` preservation with per-target `target_since`
     worker baseline windows across exclusion and re-insertion, pre-observation
     target/binding validation in `create_task` / `update_task_cli`, initial and
     unit-switched `allowance_percent` baselining plus explicit unreadable/unknown
     reporting, schema-2 target UUID collision rejection, upgrade-safe
     deduplication of pre-`v9.16.1` unprefixed Claude messages alongside
     runtime-scoped `store_messages()` keys, and strict dashboard-channel
     enforcement (`task_state` rejects CLI `resume` on a `blocked` dashboard
     park, while resuming a `paused` dashboard-channel task with an open park
     returns it to `blocked` after reclaiming its targets so
     `POST /api/supervision/park-reply` can answer).
3. **Local dashboard (`shared/dashboard/`, `shared/scripts/dashboard.py`):**
   - Symlink install root preservation across `start_daemon`, single-instance
     `fcntl.flock` + `(pid, start_ticks)` stop check, UTF-8 `401` token check,
     standalone stdlib `read_board()`, and per-section degradation across
     `recall`, `board`, and `supervision` (including malformed JSON / value
     errors) in `overview()`.
   - Private Codex `websockets==16.1` venv isolation (a Codex probe imports
     `websockets` only from supervision's prepared private environment, evicts
     a stale module, and is refused with the setup instruction when that
     environment is absent, never falling back to a globally importable
     copy), `--board-home` propagation to launched cron environments,
     pre-probe validation of task shape (`target_ids`, `supervisor_id`,
     `instruction`, `scope`, `acceptance` including caller-supplied item ids,
     `interval_seconds`) so that no input the store rejects on shape reaches a
     transport probe, non-destructive cron-first launch ordering plus
     post-cron rollback when counter reads or creation fail, `retired_spend` and
     `allowance` unknown reporting in read-only spend summaries, and full DOM
     rendering of `park.request` (`completed`, `item`, `cites`, `questions`,
     `recommendation`) and `positions` via `textContent`.
4. **Public documentation, landing page, visuals, and closure trace:** reconcile
   `README.md`, `docs/`, `docs/index.html`, `docs/assets/`, `shared/skills/`,
   and `CHANGELOG.md` so no unshipped capability or mixed-runtime currency/agy
   promise remains on `main`, and record the `doc-check.py --completion`
   evidence chain (brief/plan/milestone/critic/final reviews) prior to baseline
   advancement.

## Constraints

- Preserve backward compatibility for active Schema 1 and Schema 2 supervision
  state roots and keep `dashboard` / `board` / `supervision` strictly opt-in.
- State roots and the account ledger are private files (`0700` directories,
  `0600` files, owner- and link-checked) that only the kit writes. The
  invariants of Scope item 2 are promised for records the kit wrote, starting
  from an account in which every live task, across all state roots that share
  the ledger, holds its claims. Releases up to `v9.16.0` could leave a live
  task without its claim after a failed target update, and upgrading does not
  repair that by itself: before supervision resumes, the release notes have
  the operator pause and then resume each live completion task in every such
  state root, so that it re-acquires its claims. A task whose resume is
  refused because another live task holds a target stays paused until that
  conflict is resolved, and a task parked on a question in an operator
  session stays paused, holding nothing, until a newer operator message
  permits its resume. Against a record altered by
  other means the kit fails closed on target ownership only: the ownership
  check answers `unknown` for an owner whose mode or target list it cannot
  validate, claim staging refuses such a task, and the ledger refuses every
  acquisition while any claim it holds is keyed by something that is not a
  canonical session id. A record of the first schema, which carries no mode,
  and a target repeated in a task of a later schema are kit-written and are
  not malformed. A record deleted or replaced by another well-formed record
  is outside any guarantee, because file permissions do not establish
  authenticity, and the kit promises nothing further about status reads,
  observation or spend accounting over an altered record.
- Spend is measured from cumulative counters that the native runtimes write
  and the kit reads at intervals, so the spend guarantees of Scope item 2 are
  bounded by what a reading establishes. A reading is valid when the
  observation reporting it obtained it itself and every required counter is
  a finite number within the allowed range for that counter, with cumulative
  token counts non-negative.
  A valid reading acquired for task creation or target insertion establishes
  that participant's starting reading. Otherwise the starting reading is the
  first valid reading independently acquired during its current
  participation window. A worker confirmed to have been created during that
  window starts at zero, so its first valid reading counts in full. Until a
  session or worker has a starting reading, its spend is reported unknown,
  and a latest reading the kit could not obtain or validate is reported as
  unknown, never as a known value. The kit excludes increases attributable
  to an exclusion interval and preserves every increase confirmed within a
  participation window. Usage published late by the runtime or otherwise
  indistinguishable across a boundary may cause undercounting or
  overcounting. Only that attribution uncertainty qualifies for
  consideration under the release bar.
- Keep all local paths under `~/.config/mrcall-ai-kit/` and
  `~/.local/state/mrcall-ai-kit/` unchanged while public URLs target
  `malemi/pa2s`.
- Complete `doc-check.py`, `doc-critic`, regression/shell/real-user probes, and
  an independent `reviewer` gate returning `APPROVED` before finalizing
  baseline metadata and releasing `v9.16.1`.

## Acceptance criteria

- All Layer 1–3 fixes implemented with dedicated regression coverage and passing
  shell + Python test suites (`tests/test_*.sh`, `pytest tests shared/scripts/tests`).
- Isolated real-user verification passes for `PYTHONNOUSERSITE=1` supervision
  venv setup and real dashboard/board/supervision/uninstall flows.
- `python3 shared/scripts/doc-check.py --repo .`, `tests/test_tutorial_covers_features.sh`,
  and independent `doc-critic` pass without `STALE` findings.
- Separate independent `final-review` (`reviewer` gate) returns `Verdict: APPROVED`
  against the commit preceding changelog/baseline release cuts under
  `doc-check.py --completion check`.
- Release bar. Every guarantee the Scope states, every Constraint and every
  other Acceptance criterion is mandatory: a finding that shows one of them
  failing blocks the release, whether or not a regression covers that
  sequence. A finding about a defect outside those guarantees blocks too,
  unless all of the following hold, in which case it is recorded as a
  nonblocking deferral. First, `v9.16.0` and the patch are run from the same
  starting state with the same input, event ordering and fault point, their
  observable effects are compared one by one, and the patch is adverse in
  none of them; an inconclusive comparison counts as adverse. Second, the
  sequence does not let two live tasks hold one target, or leave a live task
  without its claim, from kit-written state or ordinary input. Third, the
  finding is written into `docs/harness-backlog.md` with its reproduction,
  both comparison results and the reason it qualifies, so that the next
  supervision workstream starts from it.

## Assumptions

- Preexisting root-only tests in `test_supervision_goal*` skip under non-root
  execution as already documented in `docs/active-context.md`.
