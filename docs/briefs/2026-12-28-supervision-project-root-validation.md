# Supervision project-root validation

## Intent

A supervision task linked to a local board project must recognize that project's
active `VETO` and refuse interventions until it is lifted. An invalid `.git`
marker in a containing directory must not redirect the task to a different
project or defeat this gate.

The local v9.29.0 release test at `f4e033a` exits 1 after all 23 shell tests
pass, with 1 Python failure, 1211 passes and 28 skips. The failing test is
`tests/test_supervision_cross_runtime.py::SupervisionCrossRuntimeTests::test_board_veto_blocks_intervene_until_lift_without_creating_missing_db`
(line 496). The unchanged test reproduces under `/tmp` and passes with a clean
scratch `TMPDIR`. The observed `/tmp/.git` is an empty directory that Git rejects
(`git -C /tmp rev-parse --show-toplevel` exits 128). For the disposable non-Git
project `/tmp/<fixture>/proj`, `shared/supervision/store.py:canonical_project_path`
returns `/tmp` based on marker existence, while `shared/board/store.py:canonical_project`
returns the specified project. The persisted task therefore checks a different
project's board and sends an intervention despite the active `VETO`.

## Scope

- Align supervision's project identity at task creation, preview and update
  with the existing Git-validated board project discovery contract. Reuse the
  closest existing resolution logic, including the supervision-only fallback
  in `shared/supervision/control.py`, where it preserves the contract.
- An empty or malformed `.git` directory or pointer file cannot establish a
  repository root. Discover genuine Git roots and standard linked worktrees
  with the same project identity used by the board. Preserve the supported
  explicit non-repository and missing-path behavior instead of attributing
  those paths to an invalid ancestor. Retain the existing treatment of valid
  external or custom Git metadata as applicable to the board contract.
- Keep only the necessary helper, call-site, packaging, regression and durable
  supervision/board contract documentation changes. The implementation must
  work with the standalone supervision feature, where neither board nor memory
  modules need to be installed; it must also work with them installed.

## Constraints

- Keep task schema and legitimate persisted project identities intact. No
  speculative migration of an existing task whose originally requested path
  cannot be recovered from its stored value. If an earlier affected task has
  the wrong stored project, identify the limitation and the existing explicit
  task-update route for correcting it from the operator's intended project.
- Keep supervision's existing authority, read-only board check, fail-closed
  handling of unsafe or unreadable board stores, spend-safety exceptions, and
  missing-board behavior. The root fix must not create a board database merely
  to test for a `VETO` or change the convergence-review delivery gate.
- Keep the implementation and tests independent of the accidental machine
  environment. Use owned disposable fixtures for malformed marker cases and
  do not remove or repair the observed foreign `/tmp/.git`.
- No new feature, migration, external service, or paid model trial is needed.

## Acceptance

1. Reproduce the original discrepancy before the fix. In an isolated fixture
   with an invalid ancestor `.git` (empty directory and malformed pointer
   file), verify Git rejects that marker and the supervision and board resolve
   the same explicitly requested project after the fix. Include genuine Git
   repository root and nested directory, standard linked worktree, and plain
   non-Git or nonexistent path cases. Verify existing valid-path behavior and
   the supervision-only installed resolution path.
2. Exercise an actual board CLI `veto` and the normal supervision task and
   intervention path in the malformed-ancestor fixture, using an isolated
   state root and controlled target transport. The task persists the intended
   project's identity, refuses the intervention with the actual `VETO` ID,
   sends nothing while blocked, and permits the authorized intervention after
   a real `lift`. Verify the missing-board query creates no database and that
   the board-module and standalone read-only fallback agree. Existing linked
   worktree, convergence-review and fail-closed tests must still pass.
3. The original unchanged failing test passes in the original default temporary
   environment, without editing the foreign marker. Run the new deterministic
   regressions and affected supervision/board tests; the complete release shell
   and Python test gates pass. Run the configured Linux and macOS CI on the
   exact integrated release candidate and retain actual results before release.
   Reconcile the durable contract and complete the existing publication gate.

## Assumptions

The release check has exposed a real product defect even though clean hosted
CI environments can miss it. The original intent of each affected task must
come from its operator or existing task record; an invalid stored ancestor
alone does not identify a lost child project. Existing board and supervision
project-discovery and safety contracts provide the basis for the repair.
