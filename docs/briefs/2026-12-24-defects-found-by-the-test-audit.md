# Defects that the test audit found in the product

Scope: Four faults or gaps in the product met while pruning the tests on 2026-12-24, and what
correcting them must achieve. The pruning itself has its own brief of the same date.

## Intent

The test audit does not change product code, so what it found is corrected here, for a patch release.

1. **One project's text reaches another.** With Antigravity, a turn belongs to the project of the
   files it wrote. Repository B has a linked worktree at a path, a turn writes there, and the
   worktree is removed. Repository C then adds a worktree at the same path. From the next import,
   `recall search` in C also finds B's prompt; it goes away only with a rebuild made after C's
   worktree is removed too. The import asks who owns the path now, and asks who owned it when the
   turn was written only if the path is gone. Reproduced on unchanged code, in one session and
   across two. Temporary worktrees that reuse a path are ordinary where agents work in parallel.
2. **A document that is not UTF-8 stops the documentation gate with a Python traceback.** So does
   the startup check, which every session runs first. Neither names the file.
3. **An old number in a message.** The gate refuses an external scope with "harness v8 requires
   inline scope"; the installed protocol is 9.
4. **Two gate checks have no test**: `INVENTORY DRIFT` and `DUPLICATE INDEX`, which run only in a
   repository that contains others. A gate check that silently stops working reads as a clean gate.

## Constraints

- A turn whose worktree still exists, or was removed and never reused, keeps the project it has now.
  So does a turn whose repository moved.
- When the evidence cannot tell who owned a path at the time, the turn must not appear in a project
  on the strength of today's owner alone if an earlier owner of that path is on record.
- What existing stores already hold wrongly is corrected by the ordinary import or by the rebuild
  that a layout change already triggers, or the release notes say which command corrects it. No
  history that exists only in the store is lost for it.
- The hook keeps its one second: no new work per turn that grows with the size of the store.
- The gate reports a file it cannot decode as a violation with its path, keeps checking the others,
  and prints none of the file's content.

## Acceptance

1. With two repositories that use one worktree path in turn, each finds its own turn and not the
   other's: before and after a rebuild, with the second worktree present and removed, within one
   session and across two, whichever project is imported first.
2. The same holds for the other clients whose import resolves a written file or a working directory
   by the path's present owner, or the brief's follow-up states why they cannot meet the fault.
3. Forgetting which removed worktree a turn wrote to makes a test fail (today none does).
4. The gate and the startup check, run as a user runs them on a repository with one Latin-1
   document, name that document and still report a second, unrelated violation.
5. The message names the protocol by the constant the gate already holds.
6. Each of the two untested checks has a test that fails when the check is removed.
