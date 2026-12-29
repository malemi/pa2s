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

- M3 development closure and independent final approval complete at `e4a0e55`.
  The release preparation baseline is rebound at `32cc5e3`. Previous approved
  artifacts, verification and completion records remain historical evidence.
- The exact [release-candidate CI](https://github.com/malemi/pa2s/actions/runs/52400528255)
  at `32cc5e3` passes all 14 macOS steps on the Intel runner (macOS 15.8.3,
  Apple Bash 3.2.57 and Python 3.9.6) and all 23 Linux shell tests. Linux
  Python has 3 failures, 1212 passes, 28 skips and 748 passing subtests.
  The two retained registration migration cases (copy and symlink) fail at
  uninstall after name refresh imports the new supervision `control.py`
  with the earlier `store.py`, which lacks its required helper. The dashboard
  worktree/preview test fails because an overbroad process-spawn mock rejects
  the resolver's read-only Git discovery. These regressions reopen the same
  repair and require a fresh amendment review, renewed milestone checks and
  scoped final approval. Release and publication remain pending.

- Renewed M1 is approved at `e84b4af`, integrated at `ad350a7`. The retained
  refresh verifies the five related supervision modules together, writes
  dependencies before importers, preserves the group and associated cron when
  a required member cannot be verified, and converges after interruption.
  The original three CI failures pass locally. Actual partial updates from
  v9.27.1 and v9.28.0 pass in copy and symlink modes, as do the v9.25.1
  compatibility update and v9.24.0 unchanged-package hold in both modes.
  The seven tagged predecessors pass 164 logical import stages. The final
  migration suite passes 38 cases and installed integration passes 3.
  The unchanged dashboard (23), environment migration (13) and original
  default `/tmp` VETO (1) results carry over from the preceding revision.
  The dashboard test permits only fixture-scoped read-only Git discovery.
  The foreign `/tmp/.git` remains untouched. A missing primary without a
  retained refresh trigger requires explicit reinstall; pre-v9.24.0
  directory migration with a modified store remains unverified.
- Renewed M2 is approved at `02a2cbf`. An independent actual v9.28.0 symlink
  supervision/dashboard installation updated with only `doc-harness` passes
  all 15 commands, including actual runtime status, CLI/dashboard preview,
  logical installed imports of all five updated modules and uninstall. User
  data, installed modes, foreign files/configuration and cron survive; no
  optional board or memory package leaks from a checkout. The prior six-case
  resolver/VETO evidence remains applicable by identity of all 11 measured
  product blobs. The tagged archive lacks Git metadata, so maintenance status
  correctly reports 18 unavailable source provenances and one earlier unknown
  dashboard selection. Unselected `COMMANDS.md` remains the predecessor's
  bytes; the current reference was checked on the earlier fresh copy install.
  The supervision and user guides document the exact retained-group triggers,
  hold and explicit recovery. No live model or live cron activation is part
  of the renewed probe. Renewed reviews and evidence are retained under Git
  metadata `doc-completion/ux-supervision-project-root-validation-renewal/`.
- Extra focused verification passes the actual held v9.24.0 installation's
  explicit supervision reinstall and subsequent uninstall in copy and symlink
  modes, preserving state and foreign configuration. A separate older
  v9.24.0 symlink case with retained board exposes a pre-existing uninstall
  failure (the old launcher dispatches the old CLI without `router`). The
  published v9.28.0 and repaired inventories select the same board package
  and leave the same launcher; this is outside the approved retained
  supervision repair. Explicit board recovery on that combination is untested.

- The release obligation completes with
  [v9.29.0](https://github.com/malemi/pa2s/releases/tag/v9.29.0) at `1b3ad4e` on
  2026-12-29. The exact [Linux/macOS
  CI](https://github.com/malemi/pa2s/actions/runs/52413278528) passes both jobs,
  and the normal full local release retry passes 23 shell tests and 1229 Python
  tests (28 skipped). The initial local cache-only failure, its cleanup and
  successful retry are recorded in the [release verification
  results](2026-12-28-human-first-cli.md#progress). No tracked product bytes
  change between the approved compatibility repair and tag. The actual attached
  release probe verifies all seven selected supervision asset identities,
  including the five resolver/cron dependency files and command reference, and
  the offline installed board/supervision resolvers agree on both
  malformed-marker cases (Git exits 128). Actual attached uninstall passes,
  preserving foreign state. No live maintainer update or native model trial is
  performed. Explicit board recovery remains unverified for the older v9.24.0
  combination described above.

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

## Release regression repair amendment

The approved project-identity repair remains the scope. A fresh reviewer must
approve this amendment before a worker changes source. Previously approved
results stay in the evidence record and are reused where exact affected assets
and paths remain valid.

### Retained supervision dependency compatibility

The installation worker owns the minimum necessary change in
`shared/scripts/path-migrate.py` and its integration in `install.sh`, or the
existing supervision helpers if an equivalent smaller compatibility repair
proves correct. The failure occurs in `retained_brand_inventory`, which selects
an earlier manifest-owned `control.py` for predecessor identifier refresh even
when `supervision` is omitted from the requested features. The current module
imports helpers moved into the current `store.py`, so a retained refresh
against v9.27.1 leaves a package that cannot import at uninstall. The amendment
review also runs `brand_changes` against the genuine v9.28.0 tagged sources,
the currently published predecessor. Its supervision package is already
canonically named, but moving `_load_board_store_module` removes the legacy
`MRCALL_KIT_HOME` fallback from `control.py`, which the name-change rule sees
as a refresh. It selects only `control.py` from that package, leaving `store.py`
and `cli.py` old. The v9.27.1 rule selects `control.py` and `cli.py` among its
15 supervision assets while retaining the old `store.py`. The v9.28.0 symlink
CLI may also import old checkout siblings and conceal a mixed installed
package. These are source-rule observations, with actual installed acceptance
required for both tags. Compare the actual import dependencies and both old/new
module directions across `control.py`, `store.py` and the logical-entry `cli.py`
adjustment. Reuse the existing resolver and retained refresh mechanism.
Choose the smallest proven
compatible implementation without a duplicate resolver or circular import.

If the retained refresh needs companion assets, derive the necessary closure
for that retained package through the existing installer inventory and manifest
last-row/digest/link ownership rules. Before any member is replaced, verify the
complete required group, its sources and each retained member's recorded mode
(including the actual copy/symlink exceptions). A board-only installation with
its retained ledger and transport helpers but no supervision package is not an
incomplete supervision group. An absent, locally changed, foreign or otherwise
unverifiable required companion preserves the entire retained group, with no
partial member replacement or related registration/name change. Report the
exact path and explicit safe recovery instructions. Where the existing
installer can safely continue unrelated selections, clearly report that the
retained group remains unrefreshed. Preserve any applicable existing refusal of
the operation, the ordinary explicit-selected-feature policy and
`--on-exist skip` behavior. Do not claim a coherent updated package unless the
actual retained dependency closure is verified. Keep the existing rechecks
before writing. Order or otherwise protect compatible dependency replacement so an interrupted or refused refresh does
not strand a newer importer with an older missing dependency. Verify the
chosen compatibility boundary in real mixed-version packages; no broad
unselected-feature upgrades, schema changes, foreign-file replacement, lost
backups, activation changes or data/registration migration beyond the existing
retained naming contract.

### Dashboard test process boundary

The worker also owns the focused dashboard test correction in
`tests/test_dashboard_server.py`. In
`test_recall_checkpoint_validity_worktree_filter_and_currency_worker_spend`,
the global `subprocess.Popen` assertion forbids every executable although the
actual contract forbids spawning coding-client binaries. Preserve the original
real Git fixture and dashboard launch/preview, rollback, state absence, worktree
filtering and spend assertions. Permit only the exact read-only Git discovery
commands needed by the validated resolver (including core-worktree lookup if
actually needed), using the original `Popen` against the known fixture paths.
Continue rejecting client binaries, shell commands and any unrelated executable
or Git mutation. Record the observed allowed calls and prove the guard still
rejects a forbidden invocation. Do not bypass project validation in product code.

### Renewed milestones and release verification

Reproduce the original three CI failures locally and rerun their exact test
entry points after repair, including both copy/symlink modes of
`tests/test_kit_path_migration.py::test_current_root_rename_preserves_retained_registrations`
and the dashboard test above. Add focused regression cases for the retained
package's necessary ownership/dependency closure, including a modified or
missing companion with no partial refresh, preservation of member modes and
manifest records, and any mixed-version ordering the solution depends on.
Install genuine tagged v9.27.1 and v9.28.0 archives in isolated copy and symlink
homes (four cases), then run the actual partial-feature update omitting
supervision. Verify retained feature selections, registrations, foreign assets
and user data. In each case import the actual installed supervision package
through the dashboard package loader or equivalent logical installed-package
entry, as well as running real installed status and uninstall. Record loaded
`control.py`, `store.py` and `cli.py` paths, resolved source identities/hashes and
manifest modes. A successful old symlink CLI that loads checkout siblings does
not alone establish installed-package compatibility. Verify the board-only
ledger/transport case remains valid. Run the full
affected `tests/test_kit_path_migration.py`,
`tests/test_kit_path_migration_integration.py` and `tests/test_dashboard_server.py`
suites. The original unchanged default `/tmp` VETO test must still pass with
`TMPDIR`, `TMP` and `TEMP` unset and the foreign marker unchanged. Recheck
additional supervision/board regressions if the source change touches their
resolver or control path. Obtain the same M1 reviewer for renewed integration.

For M2, retest the affected retained installed path, optional-feature selection,
actual dashboard preview and command/source identities. Reuse the previously
approved six installed root/VETO journeys only for the unaffected exact assets
or re-exercise the affected cases. Reconcile affected durable installation,
supervision/board and dashboard contract docs and the prepared release notes
as needed, then obtain renewed M2 integration review of actual evidence.

Repeat the scoped M3 documentation closure and separate fresh final reviewer
for this repair, preserving the earlier finalized record. Once approved,
finalize its renewed baseline, rebind the release-preparation completion evidence
and freeze the new exact release commit. Run the actual complete Linux and
macOS configured CI and normal full local release gates on that SHA, with
unchanged Apple Bash 3.2/Python 3.9 preflight, exact-SHA runner recovery if
needed, and default local temporary environment. No tag until both CI jobs
and local gates actually pass. Record the previous CI failure and final results
outside the frozen candidate. Complete actual attached-archive install checks
after publication. Development review must use focused evidence before the
single full release gate instead of duplicating broad suites.

## Failure and rollback

The product fix changes project resolution and the minimal retained-package
compatibility needed to deliver it. Repair a valid-root, optional-path or
retained-package regression through the reviewed milestone before integration.
Keep any already-recorded erroneous task path until the operator supplies the
intended project via the existing task-update route. Do not disable the VETO
gate as a rollback or publish a partial repair. The release remains pending if
any actual test fails or no eligible macOS runner completes; retain prior
failures and continue the existing reviewed recovery path.
