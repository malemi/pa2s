---
status: completed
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
     `shared/supervision/cron.py`, `codex/supervision/transport.py`,
     `claude/supervision/transport.py`, `shared/session_scan.py`,
     `tests/test_supervision_cross_runtime.py`,
     `tests/test_supervision_ledger.py`, `tests/test_supervision_cron.py`,
     `tests/test_supervision_spend_readings.py`,
     `tests/test_supervision_cleanup_delivery.py`.
   - **M3a — Coordinated two-DB claim ordering (Finding 2):**
     - *Ownership check.* `Store._claim_alive()` becomes the single
       three-valued check — `held`, `free` or `unknown` — used by every
       acquisition and by every reader of ledger claims, which is the park
       challenge in `shared/supervision/review.py` (`apply_challenge()`). It
       reads the recorded owner's committed state through a separate
       read-only connection opened with an escaped SQLite URI, also when the
       owner is this same state root, so a change the current transaction has
       not committed can neither free nor grant a target. `free` needs
       positive evidence: the owner's `state.sqlite3` is confirmed absent (a
       permission or other filesystem error is `unknown`), or it is readable
       and shows that the task is absent, is not `active` or
       `blocked`, sits under a binding that is not `active`, is not a
       completion task, or carries a well-formed target list without that
       session. An unreadable database, an SQLite error or a malformed payload
       is `unknown`: an acquisition is refused with an error that names the
       owner and the cause, and a reader treats the target as held. The
       ledger's backfill readers open state databases through the same
       escaped URI.
     - *Identity form and trust boundary.* A state root and the ledger are
       private files that only the kit writes, and every session id the kit
       stores as a binding participant or a task target has passed
       `identity()` since the first supervision release, so those ids are
       canonical by construction; worker identifiers and the `dashboard`
       operator sentinel are opaque. Ids that enter from outside are
       canonicalized where they enter — `cli.py` before any observation, for
       targets and for the operator session alike, `_task_payload()` and
       `normalize_binding_input()` — and a new or updated task refuses a
       target listed twice. A duplicated target stored by an earlier release
       is one target and is processed once. The kit does not harden its
       in-root operations against a record altered by other means; it fails
       closed on target ownership at three points only. The ownership check
       answers `unknown` unless the owner's task record has a known mode and
       a target list that is a list of canonical session ids, non-empty for a
       completion task; a record of the first contract, which carries no mode
       and never held a claim, is `free`, and a repeated target is valid.
       Claim staging refuses a task whose mode or target list fails that same
       validation. The ledger, under its write lock and
       in `holder()`, refuses when any persisted claim key is not a canonical
       session id, naming the key. No code resolves two spellings of one id,
       and stored records are not rewritten on load. A record deleted or
       replaced by another well-formed record is outside any guarantee.
     - *Starting point.* The ordering keeps a consistent account consistent;
       it does not repair one. Releases up to `v9.16.0` released a task's old
       claim when a target update failed while its state rolled back, which
       leaves a live task without its claim, and exclusivity spans every
       state root that shares the ledger. The one-time recovery therefore
       covers all of them before supervision resumes: each live completion
       task is paused, which makes it hold nothing, and then resumed, which
       re-acquires its claims; a task whose resume is refused because another
       live task holds a target stays paused until that conflict is resolved,
       and a task parked on a question in an operator session stays paused,
       holding nothing, until a newer operator message permits its resume.
       M5 documents this in the release notes and in `docs/supervision.md`,
       with the exact commands verified through the CLI.
     - *One final claim set per task.* `Store.transaction()` in
       `shared/supervision/store.py` reduces the claim changes its body stages
       to one final claim set per task: a release is the empty set, and a
       later stage for a task replaces an earlier one, so repeated staging
       never deletes a claim the final state needs. A transaction in which two
       tasks end with the same target is refused. Because ownership is read
       from committed state, a transaction that demotes one task and acquires
       its target for another is refused as well: such a transfer takes two
       transactions.
     - *Order.* Each phase is one ledger transaction over the whole batch.
       First, one committed `ledger.sqlite3` transaction keeps without an
       ownership check every claim already recorded for this exact state root
       and task, refuses every target recorded for a different owner that is
       `held` or `unknown`, and upserts every claim the final sets need,
       deleting nothing. Second, a new ledger
       `BEGIN IMMEDIATE` re-validates, inside that write lock, that every
       required claim still names this exact state root and task, and aborts
       when one was lost or cannot be verified; `state.sqlite3` commits while
       the lock is held, and only then are each task's own claims that its
       final set no longer needs deleted and the ledger committed.
     - *Failure.* A transaction entered while its connection is already
       inside one is refused before any rollback handling, so the caller's
       transaction is left untouched. Each `BEGIN` sits inside the handler
       that rolls it back, so
       an exception raised as soon as a transaction opens leaves no lock held.
       The evidence that the state is committed is the `COMMIT` statement
       returning: an exception raised by that statement means nothing was
       committed, whether SQLite rolled the transaction back itself or left
       it open to be rolled back, and it is reported as an ordinary failure.
       An exception delivered asynchronously, such as the `KeyboardInterrupt`
       of a signal, is a process interruption: the kit installs no signal
       handler that raises into a store transaction, and its commands end
       when one arrives. It propagates as itself: it is never turned into the
       committed-outcome error or replaced by a rollback failure, which is
       attached to it as a note. The claim invariant still holds, because
       only surplus claims can remain. One such exception delivered at any
       line of the transaction code leaves no transaction open: the rollback
       handling runs, and an outer guard closes the connection when that
       handling was itself interrupted. Python has no construct that is
       atomic against an asynchronous exception, so two cases are bounded
       rather than excluded. An interruption during context-manager
       dispatch can leave a transaction open until the suspended generator
       completes cleanup, the connection closes or the process exits. A
       second interruption during cleanup can likewise leave a transaction
       open until connection close or process exit. An error before the
       `state.sqlite3` commit completes rolls back `state.sqlite3` and the
       open ledger transaction. A rollback that itself fails closes its
       connection and raises one error naming both failures. An error after it
       rolls back only the open ledger transaction, never `store.conn`, and
       raises a distinct `StoreError` subclass stating that the state change
       is committed and carrying the committed result, so a caller that
       undoes other work on failure can tell a committed outcome from a
       failed one without a further read. No compensation runs and no error
       is swallowed: the residue of any failure or process death is only
       surplus claims that no live task holds, each of which the ownership
       check reports as `free` once its recorded owner no longer holds that
       target; a surplus row neither blocks an acquisition nor establishes
       ownership. In `shared/supervision/cron.py`, `activate()` goes on when
       its bind is committed and raises the original crontab error when its
       undoing detach is committed, and `deactivate_owned()` counts a
       committed detach as detached and reports the ledger error at the end.
     - The non-batch ledger claim methods (`claim()`, `release()`,
       `replace_claims()`, `release_many()`) are removed: no production code
       calls them and they assume a two-valued ownership answer.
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
       `Scheduler._observe()`. Exclude increases attributable to an
       exclusion interval and preserve every increase confirmed during
       participation, subject to the brief's rule for usage
       indistinguishable across a boundary.
     - Every baseline capture applies the reading rule of the brief's
       Constraints through one helper: a baseline comes only from a reading
       its own observation obtained, numerically valid, and acquired at or
       after the window's start. Start the creation window at its launch
       observation. A valid reading acquired specifically for the current
       insertion establishes the starting reading and window start. A newer
       observation supplies the latest counter without replacing that
       starting reading. Otherwise use the first valid reading independently
       acquired during the current window. The caller supplies the reading
       acquired for this insertion, its acquisition time and the task
       revision against which the insertion began. Reject a revision
       conflict. An intervening scheduler update that preserves the revision
       does not invalidate the reading. A worker confirmed to have been created during the window
       starts at zero. A counter of a latest reading that is itself valid
       advances the last known usage even when another counter of that
       reading is not, so the lower bound keeps every confirmed increase. A session or
       worker without a baseline reads unknown, and a session or worker
       whose latest reading is unavailable or invalid is reported unknown
       by both spend readers, `Store.spend()` and
       `shared/dashboard/data.py:_ro_task_spend()`, while its last known
       usage stays in the lower bound. Usage arithmetic goes through one helper
       that returns nothing instead of raising on a non-numeric counter,
       and a transport's cached reading is dropped when the file it came
       from is replaced. Table-driven tests in
       `tests/test_supervision_spend_readings.py` cover the combinations of
       observation outcome, worker reading and participation phase.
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
     non-string `board_project`) in any store degrades only that section; a
     task whose project cannot be resolved is listed in the overview's
     `project_errors` and shown in the browser UI.
   - **Private environment:** a Codex probe imports `websockets` only from
     supervision's prepared private environment and is refused with the setup
     instruction when that environment is absent.
   - **Committed outcome (depends on M3a):** when task creation reports a
     committed state whose claim cleanup failed, `launch_supervision()` keeps
     the cron block and the binding it installed and reports the launch as
     committed together with that error; regression tests cover an existing
     binding and a newly attached one.

5. **M5 — Public docs/SVGs, living-context shape, completion gate, and `v9.16.1` release**
   - *Owned files:* `shared/skills/pa2s-tutorial/SKILL.md`,
     `docs/assets/pa2s-hero.svg`, `docs/assets/pa2s-pillars.svg`,
     `docs/user-guide.md`, `docs/active-context.md`, `CHANGELOG.md`,
     `README.md`, `docs/index.html`, `docs/board-and-dashboard.md`,
     `docs/supervision.md`; `docs/harness-backlog.md` is written by the lead
     at each gate and reconciled here.
   - **Deferrals (lead-owned, at every gate):** when a review defers a
     finding under the brief's release bar, the lead writes it into
     `docs/harness-backlog.md` under one dated heading for this patch — the
     file, the reproduction, the effect-by-effect comparison against
     `v9.16.0`, the reason it qualifies and the review that raised it — and
     commits that entry before recording the review's verdict with the
     matching nonblocking deferral. M5 only reconciles the backlog's wording
     with the other documents. A deferral that changes content a gate has
     already reviewed requires that review to be renewed and the affected
     evidence refreshed.
   - **Integration onto `main`:** the work lives on branch `v9161-hardening`
     in its own worktree while another workstream commits to `main`. Before
     the closure chain, `git fetch origin`, rebase the branch onto `main` so
     that the other workstream's commits are preserved, reconcile the files
     both edit, and rerun the complete suites on the rebased head; the
     closure chain and the final review run on that head. After final
     approval `main` is fast-forwarded to the branch. If `main` has moved
     again by then, the branch is rebased again and every verification and
     approval whose reviewed content changed is refreshed before the
     fast-forward. `shared/scripts/release.sh` then runs from the checkout
     that holds `main`, once its tracked tree is clean.
   - **Finding 9:** Align `SKILL.md:16-19` (`agy`/`muse` under `~/.agents/skills/`,
     no `$ai-budget` on Codex), `pa2s-hero.svg:3`, `pa2s-pillars.svg:3,84-90`
     (`MULTI-CLIENT.` with 5-client `board` + `Claude ↔ Codex` supervision),
     `docs/user-guide.md:214` (token-only mixed-runtime limits), `CHANGELOG.md`,
     and `docs/active-context.md` (~120-line living snapshot, preserving displaced
     prose in `docs/active-context-archive.md` if needed).
   - **Spend eligibility and prerequisites:** in `README.md`,
     `docs/index.html` and `docs/user-guide.md`, state spend-unit eligibility
     by the task's actual participants — the supervisor and the targets the
     task selects — rather than by the binding: `tokens` only when they span
     both runtimes, `tokens` or `currency` on one runtime, and
     `allowance_percent` only when all of them are Codex. State that
     dashboard supervision activation and park replies need the separately
     installed `supervision` feature.
   - **Finding 10 & Phase 5 release order:**
     1. Commit each milestone's changes explicitly (`status` remains `active`)
        and run its independent milestone review before the milestone that
        depends on it starts: `M3` before the `M4` work that consumes its
        committed-outcome signal, and `M4` before `M5`. After the `M5` review
        run `--completion attest`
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
  `test_dashboard_server.py`), including for M3a a failure injected at each
  ledger and state statement and commit, a process interrupted between the
  two ledger phases and after the state commit, two state roots claiming one
  target concurrently, repeated staging for one task, malformed or
  unreadable owners, a stored task or ledger claim key spelled in upper
  case or without hyphens against a second state root asking for the
  canonical id, a `COMMIT` that SQLite rolls back by itself, a nested
  transaction, a duplicated target stored by an earlier release, and a task
  keeping a target it already holds across update, block, resume,
  reactivation and dashboard reply. For a single interruption in
  transaction code, verify exception identity, rollback-failure notes and
  independent writer access to both databases. Only ordinary failures invoke
  the committed-outcome protocol. Test sessions and workers through valid
  baseline, confirmed increase, missing or invalid reading, and retirement,
  and an insertion with a second observation and a scheduler assessment
  claim between the acquisition of its reading and the task update.
  Both spend readers retain the confirmed increase in the lower bound and
  report unknown while the latest reading is unavailable or invalid. For M4
  the private-environment refusal with a
  globally importable `websockets` and the stale-module eviction. The
  complete `pytest tests shared/scripts/tests` run passes before the final
  review, plus full `tests/test_board_*.py`,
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
