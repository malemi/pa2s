---
status: active
---
# Defects that the test audit found in the product

Brief: [2026-12-24-defects-found-by-the-test-audit.md](../briefs/2026-12-24-defects-found-by-the-test-audit.md)

## Goal

Patch release 9.20.1. A turn stays with the repository that held its path, the documentation gate
goes on past a document it cannot decode, and a review that delivered its verdict is recorded as
delivered.

## Ownership

The branch first takes in `main` with the pruned tests, because both parts add tests to files that
the pruning rewrote. Two workers then start at the same time, each in a worktree of its own. Neither
part waits for the other: if M is not ready, G ships as 9.20.1 and M follows in the next patch.

| Part | Brief items | Product files | Tests |
|---|---|---|---|
| G | 2 to 5 | `shared/scripts/doc-check.py`, `shared/supervision/review.py` | `shared/scripts/tests/test_doc_check.py`, `tests/test_supervision_review.py` |
| M | 1 | `shared/memory/store.py`, `shared/memory/importer.py` and what they call | `tests/test_memory_core.py` and the reader tests of the other three clients |

The lead owns the brief, this plan, `CHANGELOG.md`, `docs/memory.md`, `docs/documentation-harness.md`
and the living context, and merges.

## Part G — Gate and review

1. **A document that cannot be decoded.** Every read of a document in the gate goes through one
   function. For bytes that are not UTF-8 it records one violation with the file's path and nothing
   of its content. The file adds no second violation that follows only from not having been read.
   The full gate and `--startup` behave alike, in text and in `--json`.
2. **The message** takes the protocol number from `HARNESS_VERSION`.
3. **`INVENTORY DRIFT` and `DUPLICATE INDEX`** each get a test, in a repository that contains
   others, that fails when the check is taken out of the gate.
4. **The verdict.** `collect()` reads it again once the reviewer's process has ended, before it
   decides the status. The test replaces the process check with one that writes the verdict and then
   answers that the process has ended.

## Part M — Memory

Decisions, which the worker may correct with evidence:

1. **One record per turn and path.** `known_worktree_turns` keeps, for a written file, the
   repository that held its linked worktree at the first import that saw the turn. The same record
   is written for the session's directory and for the workspace that an Antigravity prompt names, by
   any project's import and for all four clients. `INSERT OR IGNORE` keeps the first.
2. **One decision, per turn.** One function answers for a turn and a path: the owner on record, or
   today's owner of the path without one. Imports and rebuilds use it for every turn they read, and
   no row that a rebuild saved, because its transcript is gone, is dropped for its answer. It
   replaces the checks that read the record only when the path is gone, and the Antigravity rule that
   gives a whole session to its first owner.
3. **When the record does not decide.** Someone ran `git init` in a folder of the recorded
   repository or of its worktree: `_is_live_nested_git_init` already tells this from a repository
   created where the worktree was, and a record in this table always means a linked worktree. Or the
   recorded root no longer exists, which is a repository renamed before it had a store of its own.
4. **Memory written up to 9.20.0.** `files.own_belongs=1` and `known_workspaces` may name an owner
   for a whole session. That settles the turns that the named project's store holds, and each gets
   its record at two moments. One is when an import decides a turn that has none. The other is before
   an import or a rebuild puts another owner in such a row: then every turn of the session that the
   named store holds gets its record, because an import never looks again at a turn it has read. When
   the named store is the one being rebuilt, the rows saved before the drop answer for it. Another
   project's store is opened only when such a row names it, so an ordinary session costs one query.
5. **Rebuilds.** In the owner on record a rebuild keeps the turn's rows, its reconciliation mark and
   its delivery record while another repository holds the path. In another project it removes the
   turn, with that project's marks on it, only where it reads the transcript again. A copy whose
   transcript is gone stays, and a test holds this. Without a record a rebuild does what 9.20.0 does.

Order of work: the scenarios of the experiment become tests that fail on the unchanged code, one for
each client and kind of path, on one shared setup. Then the correction. Then the two experiment
scripts run on the corrected product, with this expected result:

- Path taken by another repository: every scenario where some import saw the turn before the change
  of hands is correct. Those without a record are as before.
- Memory written by 9.20.0 and then read by the corrected version: correct where its catalog names
  the earlier owner and that owner's store holds the turn, and no row worse than under 9.20.0. The
  tests take one session that ran in the path under both owners. In one the earlier owner's ordinary
  import comes first, in the other its rebuild does.
- Controls (`git init`, rename, worktree added again, added during the turn, moved away and back,
  restored copies): as before. Only the controls that are themselves a reuse with a record change,
  and the turn stays with its first owner.

The worker also shows two things. The time of a hook import of a long session is the same before and
after, measured side by side. And 9.20.0 reads a catalog written by the corrected version, because a
machine can go back.

## Integration (lead)

1. Merge G and M, then run the whole suite once, shell tests included.
2. A fresh reviewer repeats scenarios and injects defects of their own choice.
3. `doc-end`: `docs/memory.md` (genuine moves, and the limit without a record),
   `docs/documentation-harness.md` (the new violation), and `CHANGELOG.md`, which names
   `recall import --rebuild`, to be run in both projects, and that limit.
4. A separate final review installs the kit in an isolated home. It runs the installed `recall`
   through a change of hands, and the installed gate on a repository with a Latin-1 document.
5. Merge to `main`, release v9.20.1 with `release.sh`, see both public jobs pass, and update the
   maintainer's installation.

## Verification

| Acceptance | Shown by |
|---|---|
| 1. Each turn with its owner | The new tests, those on memory that 9.20.0 wrote included, and the experiment on the corrected product |
| 2. Other changes as before | The controls of the experiment |
| 3. Forgotten record caught | The defect that part A of the audit found uncaught, injected again |
| 4. Latin-1 document | A test of each command, and the final review |
| 5. Protocol number | The test of that violation |
| 6. Two checks | Each check removed once, its test failing |
| 7. Late verdict | The test of `collect()` |

## Rollback

`git revert` of the merge commits and a patch release. The new records are rows of an existing table
that 9.20.0 already reads, so a store needs no conversion in either direction.
