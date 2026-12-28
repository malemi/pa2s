---
status: completed
---

# Supervision project-root validation

## Approved scope and evidence

The [brief](../briefs/2026-12-28-supervision-project-root-validation.md) at
`b686ba39` is independently approved by Claude Code (review session
`2cb159e0-3f5b-4a60-9941-29467a056bf1`) and Antigravity CLI (review session
`d0d87c04-7467-49f5-98c8-09e0e849591b`), with lead approval. Retain the exact
brief and review reports. Obtain one fresh plan-review verdict before source
implementation.

The local release gate at `f4e033a` exits 1. All 23 shell tests pass, and Python has
1 failure, 1211 passes and 28 skips. The original board-veto test reproduces
under the actual default temporary directory and passes under clean scratch.
The diagnosis and canonical-path probe establish the first divergence.
`store.canonical_project_path` treats an invalid ancestor marker as an actual
repository, so the intended board project is lost before intervention.
The optional board module and existing SQL fallback both resolve the
non-repository child correctly. Keep the foreign `/tmp/.git` untouched.

## Progress

- M1: independently approved, commit `98a01d6`. The original unchanged
  default-temporary-directory test passes. The full affected cross-runtime
  suite (61 tests), board core (8 tests) and four focused review/clock tests
  pass. Actual symlink installs select their own board and memory modules or
  the standalone fallback with explicit kit-home and with `PA2S_HOME` unset.
- M2: independently approved, product commit `98a01d6`, durable contract
  commit `617b583`. Six installed copy/symlink configurations pass all 78
  project identity checks and 52 board comparisons through 237 actual
  `runtime.py run` invocations with controlled transport. Real board VETO and
  lift, blocked-event no-send, missing-board no-init, explicit old-value
  correction and assessment invalidation, four dashboard previews and two
  private generated cron launches pass. Two early fixture mandates predate the
  newly created ledger epoch; initialization through actual `ledger-backfill`
  resolves those fixture rows without changing product bytes. The original
  default `/tmp` test runs with `TMPDIR`, `TMP` and `TEMP` unset and passes;
  the foreign marker's metadata and entries are unchanged. The final installed
  command reference matches its committed bytes. Raw reviews and verification
  references are retained under Git metadata
  `doc-completion/ux-supervision-project-root-validation/`.

## Milestones and ownership

| Milestone | Deliverable | Owner and dependency |
|---|---|---|
| M1 | Canonical project identity and deterministic regression | Implementation worker after plan approval |
| M2 | Installed intervention journey and durable contract | Verification/documentation worker after M1 review |
| M3 | Scoped documentation closure, independent final review and integrated publication gate | Lead and release verification worker after M2 review |

Use the existing task scratch for fixtures and reports. Keep source changes
in an isolated clean worktree for current `main`. Stage only owned paths, no
foreign state modifications. Preserve exact evidence and remove disposable
state on completion. Reviews record actual results and remaining limits.

## M1 — Correct the shared supervision resolution path

The implementation worker owns `shared/supervision/store.py`,
`shared/supervision/control.py` and focused regression tests in
`tests/test_supervision_cross_runtime.py`. A narrowly required installed
launcher/package-context adjustment is in scope if actual installed discovery
requires it; reuse the current installed asset list, with no new dependency
or feature. Do not change the board, memory or dashboard resolver contracts.

`Store._task_payload()` is the common entry for `preview_task`, `create_task`
and `update_task`. Replace its unvalidated marker walk with a single
supervision project-resolution path.

- When the board package is available in the effective installation, load
  and invoke its existing `canonical_project()` for the supplied path. This
  preserves the same project identity the send-time board gate uses, including
  memory-backed normalization when available. Reuse the optional module
  discovery already in `control._load_board_store_module` and the existing
  Git-validating `_canonical_project_fallback` when board is absent. Move the
  shared low-level functions into the existing installed `store.py` (or an
  equivalent already-installed location that introduces no circular import).
  Keep `control._load_board_store_module` and `_canonical_project_fallback`
  callable for existing tests and their optional-board mock seam. Failure
  loading a selected module must remain visible; absence alone chooses the
  standalone fallback.
- Preserve the existing source-checkout, installed copy and symlink and
  explicit kit-home package paths. Verify actual installed package selection
  rather than accidentally proving the standalone fallback through modules in
  the source checkout. In particular, if a symlinked entry point resolves to a
  source file, distinguish installed optional assets from checkout-only assets
  using the effective launcher/package context. Use the already-installed
  `store.py` and avoid a new file list or cyclic `store`/`control` import.
  The dashboard loader must remain able to load supervision's registered
  package and preview a task. Keep optional board/memory installation semantics.
- Use the existing Git-validated resolution semantics. A directory inside a
  valid standard Git repository maps to its root, a standard linked worktree
  to the main root, and an existing non-Git or absent path retains its resolved
  explicit value. An invalid ancestor directory or pointer file cannot become
  the root. The existing board convention for an explicitly supplied regular
  file is its resolved file path, even inside a repository; align supervision
  with it rather than probing the file's parent. Preserve the observed custom
  metadata distinction. `git init --separate-git-dir` and a linked worktree
  using a custom common directory map to the metadata identity with the
  memory-backed board in the probed fixture, and to their checkout root with
  the memory-free board or standalone fallback. Use the actual installed board
  contract for each configuration; do not normalize all configurations to a
  guessed common identity.
- Preserve the schema-3 field, `None` clearing behavior, schema-2 refusal, and
  validation of explicit inputs. New tasks, previews and an explicitly changed
  `board_project` use the corrected resolver. Unrelated task changes preserve
  the recorded project identity; they cannot discover a lost original child
  path. An operator-provided `task-update` with the intended `board_project`,
  current revision and active nonterminal task corrects an old stored value
  through existing validation and invalidates prior assessments as usual.
  No automatic rewriting of legacy task rows or state migration.
- Keep `control._board_active_vetoes` and its normal module and standalone SQL
  paths, the same read-only/ownership/permissions/SQLite checks, and existing
  handling of a missing board. Use the same board resolver or actual-Git
  fallback for send-time project matching. Preserve `control.admit`,
  `review.deliver`, the spend-ceiling and notice exceptions, and the harness
  repo fallback. No changed intervention authorization, message or DB schema.

Prior to the change, reproduce and record both malformed marker
cases in owned scratch, including real Git exit status and the differing roots.
Keep the original default-temporary-directory test unchanged and verify it
passes after the fix without changing the existing foreign marker. Build the
new regressions under clean scratch with an empty `.git` directory, a malformed
pointer, normal repo root/nested directory/file, linked worktree and its
subdirectory, separate Git dir and custom linked worktree, nonrepo and missing
paths. Compare actual board and supervision identities with and without memory
and actual-Git fallback. Cover task create/preview/update with the same project,
explicit reassignment from an old incorrectly persisted ancestor, unchanged
identity across unrelated update, field clearing and valid legacy behavior.
Run `tests/test_supervision_cross_runtime.py` and `tests/test_board_core.py`
with the affected fail-closed, worktree, convergence-review and spend exception
checks. Report the first failing and passing actual output, with no test change
that merely relocates the original regression. Obtain M1 integration review.

## M2 — Installed path and durable contract

After M1 approval, verification worker owns a focused installed regression or
probe, using `tests/test_supervision_install.py` and its existing isolated
installation/controlled transport fixtures where appropriate. Run actual copy
and symlink installed supervision paths, including standalone without board or
memory, combined with board, and with board and memory. Record actual module
selection, root identity and installed source bytes; ensure the dashboard
supervision loader can import the same source and preview the intended project.
Reuse fixture scope across checks and avoid repeating broad suites.

Use a real board CLI subprocess to create a `VETO` and `lift` on the explicit
non-Git child of an owned malformed-marker ancestor. Start with a missing board
root and a valid supervised task, verify normal authorized intervention creates
no board store, then record the actual VETO. Exercise the installed supervision
JSON command dispatch for task preview/creation/update and intervention using
an isolated state root and controlled target transport (replace only the
runtime transport boundary). Verify the stored path, refusal containing the
actual VETO ID, absence of a send with the blocked event ID, then the authorized
send after lift. In the actual supervision-only installation use a separately
installed board CLI against the same isolated board state to establish veto
and lift; confirm the standalone SQL fallback is exercised with no optional
board module loaded. Verify malformed-marker identity under both paths.
Demonstrate the explicit `task-update` correction of a task with the old wrong
ancestor, assessment invalidation, and blocking of a new intervention until
lift, with no inferred original project. Record normal source and installed
outcomes, no access to live operator tasks or model calls.

Documentation worker owns the affected passages in `docs/supervision.md`,
`shared/supervision/COMMANDS.md` and `docs/board-and-dashboard.md`, and a distinct
v9.29.0 bug bullet in `CHANGELOG.md` (already prepared and unpublished). Describe
the actual validated project identity and optional resolver differences, the
explicit file-path behavior, continued read-only/fail-closed gate, and the
limitation of an old wrong stored identity. Make the supported task-update
recovery concrete with the operator's intended path, current revision and
required fresh assessment. Do not imply automatic recovery. Verify links,
English present tense, mechanical gate and exact installed command reference.
Obtain M2 integration review of installed evidence and documentation.

## M3 — Scoped closure and existing release obligation

Lead records actual M1/M2 reviews and evidence, updates the task plan/results and
reconciles affected durable docs and living context through `doc-end`, preserving
archive history and previous completion evidence. Record exact approved brief
and plan versions, obtain `doc-critic` and repair stale claims, run mechanical
and task completion checks, obtain one separate fresh final reviewer for this
repair through the installed user path, and finalize the baseline only after
approval. Do not repeat the broad release suite for this scoped development
review; its full-test and publication obligations remain pending in the existing
v9.29.0 release preparation gate.

After development closure, rebind the release-preparation documentation
completion evidence and freeze the final candidate on `main`. The already
reviewed [release CI allocation recovery](2026-12-28-human-first-cli.md#release-ci-allocation-recovery-amendment)
remains available. Both Linux and macOS must actually pass on that exact SHA,
with the unchanged full test commands and Apple system-toolchain preflight;
separate same-SHA dispatches are permitted. Require the normal full local
`shared/scripts/release.sh` shell and Python gates on the default environment
before the tag; do not substitute a clean TMPDIR for the original regression.
If the release candidate changes, previous test outcomes remain historical and
revalidate the new exact commit. No tag or publication before both CI and
local gates pass. Keep exact run/job/step evidence outside the frozen commit.
Once published, use the actual attached bootstrap/archive in an isolated home
to verify released source/identity and installed updated supervision bytes,
completing the pending agreed release verification. Record the published
result and remaining native-model limitations.

## Failure and rollback

The fix changes project resolution only. If a valid root or optional-path
regression appears, repair it through the reviewed milestone before integration.
Keep any already-recorded erroneous task path until the operator supplies the
intended project via the existing task-update route. Do not disable the VETO
gate as a rollback or publish a partial repair. The release remains pending if
any actual test fails or no eligible macOS runner completes; retain prior
failures and continue the existing reviewed recovery path.
