# Defects that the test audit found in the product

Scope: Five faults or gaps in the product met while pruning the tests on 2026-12-24, and what
correcting them must achieve. The pruning itself has its own brief of the same date.

## Intent

The test audit does not change product code, so what it found is corrected here, for patch release
9.20.1. The work has two parts, and neither waits for the other: the documentation gate and the
supervision review (items 2 to 5), and session memory (item 1).

1. **One project's text reaches another when a worktree path changes hands.** Repository B has a
   linked worktree at a path, and a session runs there or writes a file there. The worktree is
   removed, and repository C adds one at the same path. The import asks who owns the path now. It
   consults its own record of the earlier owner only when the path is gone. An experiment on
   unchanged code, with the four clients, showed three effects:
   - C's store takes B's turn. This happens at C's next import when C had not imported the turn
     before, and at C's next rebuild otherwise. With Antigravity and a written file it always
     happens at the next import.
   - A rebuild in B while C holds the path removes the turn from B. The turn's reconciliation mark
     and its after-compaction delivery record cannot be derived again. On Antigravity, if the
     transcript was also deleted by hand, the text itself is lost.
   - With Antigravity, when one session runs in the path under both owners, C's turn goes to B.

   This is rare. The maintainer's own catalog has 76 paths on record, 18 of them linked worktrees,
   and none was recorded under two repositories. The correction therefore stays small: it uses the
   records that the import already keeps, and adds no new kind of evidence.
2. **A document that is not UTF-8 stops the documentation gate with a Python traceback.** So does
   the startup check, which every session runs first. Neither names the file.
3. **An old number in a message.** The gate refuses an external scope with "harness v8 requires
   inline scope"; the installed protocol is 9.
4. **Two gate checks have no test**: `INVENTORY DRIFT` and `DUPLICATE INDEX`, which run only in a
   repository that contains others. A gate check that silently stops working reads as a clean gate.
5. **A review that delivered its verdict can be recorded as failed.** The supervisor looks for the
   verdict first and asks afterwards whether the reviewer still runs. When the reviewer writes its
   verdict and exits between the two, the review is recorded as `unavailable` and its verdict is
   ignored.

## Who owns a turn when its path has changed hands

- **An earlier owner on record keeps the turn.** An import that saw the turn while B still held the
  path is the proof that the turn is B's. It does not matter which project ran that import. From
  then on the turn belongs to B, whether the path is gone or taken by another repository, and no
  other project receives it through that path.
- **Today's owner receives every other turn**, including the later turns of a session that began
  under the earlier owner.
- **Without a record nothing changes: today's owner receives the turn.** This is wrong when nobody
  had imported B's turn before C took the path. It is right when one repository removes its
  worktree and adds it again at the same path, which leaves the same evidence. Refusing the turn
  in both cases would take ordinary turns away from their own project in order to prevent the rare
  case. `docs/memory.md` states this limit.
- **A genuine move still wins over the record.** A folder inside B that becomes a repository of its
  own (`git init`) takes its turns with it, as now: B's root contains that folder, and no record
  calls it a linked worktree. A repository that is renamed keeps its turns under its new root.

## Out of scope

- The times that Git keeps for a worktree, as further evidence. They would settle part of the turns
  without a record, but lose genuine turns when the same repository adds its worktree again.
- A repository restored from a copy, or deleted and created again at its path. A separate rule
  already sets its store aside, before the question of the path arises.
- A written file whose turn was imported only by a version before 9.17.0: those versions recorded no
  owner for it. It stays as now, under the third rule above.

## Constraints

- A turn whose path never went to another repository keeps the project it has now.
- No history that exists only in a store is lost, by an import or by a rebuild, in whatever order
  the projects are imported.
- `recall import --rebuild` in a project removes what an earlier version put there wrongly, when an
  earlier owner is on record. The release notes name the command.
- The hook keeps its one second: no new work per turn that grows with the size of a store or with
  the number of projects.
- The gate reports a file that it cannot decode as a violation with its path, keeps checking the
  others, and prints none of the file's content.

## Acceptance

1. Two repositories use one path in turn, and some project imported B's turn while B held it. Then B
   finds its turn and C does not, and C finds its own turn and B does not: after the next import,
   after a rebuild in C, after a rebuild in B while C holds the path, and again once C's worktree is
   removed. The rebuild in B keeps the reconciliation mark and the delivery record. This holds for
   Claude Code, Codex, OpenCode and Antigravity; for a written file, for the session's directory,
   and for the workspace that an Antigravity prompt names; within one session and across two;
   whichever project was imported first; and when C is a repository created at the path. The suite
   holds a test for each client and each kind of path.
2. The changes that are not a change of hands give the same result as before: `git init` in a folder
   of the repository, the repository renamed, its worktree removed and added again, added during the
   turn, or moved away and back. The scenarios of the experiment are run again on the corrected
   product to show it.
3. Forgetting which removed worktree a turn wrote to makes a test fail (today none does).
4. The gate and the startup check, run as a user runs them on a repository with one Latin-1
   document, name that document and still report a second, unrelated violation.
5. The message names the protocol by the constant the gate already holds.
6. Each of the two untested checks has a test that fails when the check is removed.
7. A verdict that arrives after the supervisor's first look and before the reviewer ends is recorded
   as delivered. A test places it there without depending on timing.
