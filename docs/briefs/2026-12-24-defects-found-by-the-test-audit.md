# Defects that the test audit found in the product

Scope: Five faults or gaps in the product met while pruning the tests on 2026-12-24, and what
correcting them must achieve. The pruning itself has its own brief of the same date.

## Intent

The test audit does not change product code, so what it found is corrected here, for patch release
9.20.1. The work has two parts, and neither waits for the other: the documentation gate and the
supervision review (items 2 to 5), and session memory (item 1). If item 1 is not ready, 9.20.1 ships
the other four and item 1 follows in the next patch.

1. **One project's text reaches another when a worktree path changes hands.** Repository B has a
   linked worktree at a path, and a session runs there or writes a file there. The worktree is
   removed, and repository C adds one at the same path or is created there. The import asks who owns
   the path now. It records the earlier owner turn by turn only for written files, and consults that
   record only when the path is gone. For the session's directory it keeps at most one owner for the
   whole session. An experiment on unchanged code, with the four clients, showed three effects:
   - C's store takes B's turn. This happens at C's next import when C had not imported the turn
     before, and at C's next rebuild otherwise. With Antigravity and a written file it always
     happens at the next import.
   - A rebuild in B while C holds the path removes the turn from B. The turn's reconciliation mark
     and its after-compaction delivery record cannot be derived again. On Antigravity, if the
     transcript was also deleted by hand, the text itself is lost.
   - With Antigravity, when one session runs in the path under both owners, C's turn goes to B.

   This is rare. The maintainer's own catalog has 76 paths on record, 18 of them linked worktrees,
   and none under two repositories. It does not record the session directories of Codex and OpenCode.
   Of those inside a repository, Codex's uncompressed session files name 12 and OpenCode's own store
   60, and none is a worktree that changed hands. The correction therefore stays small: it extends to
   every client and kind of path the record that the import already keeps for written files, and looks
   for no evidence outside the session memory.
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

- **The import records the owner of each turn.** It does so for every client and for every path that
  ties a turn to a repository through a linked worktree: a written file, the session's directory, the
  workspace that an Antigravity prompt names. The first import that sees the turn writes the record,
  whichever project runs it, and nothing overwrites it.
- **The owner on record keeps the turn**, whether the path is gone or taken by another repository,
  and no other project receives it through that path.
- **Today's owner receives every other turn**, including the later turns of a session that began
  under the earlier owner.
- **Memory written up to 9.20.0** has that record only for written files. For the rest its catalog
  may name one owner for the whole session. That proves the owner of the turns that the named
  project's store holds, and says nothing of the others. The corrected import uses it before anything
  overwrites it, and writes the record of each turn it proves.
- **Without a record nothing changes**: today's owner receives the turn, and a rebuild in the earlier
  owner drops it, as in 9.20.0. This is wrong when no import had seen B's turn before C took the
  path. It is right when one repository removes its worktree and adds it again at the same path,
  which leaves the same evidence. Refusing the turn in both cases would take ordinary turns away
  from their own project in order to prevent the rare case. `docs/memory.md` states this limit.
- **A genuine move still wins over the record.** A folder inside B that becomes a repository of its
  own (`git init`) takes its turns with it, as now: B's root contains that folder, and no record
  calls it a linked worktree. A repository that is renamed keeps its turns under its new root.

## Out of scope

- The times that Git keeps for a worktree, as further evidence. They would settle part of the turns
  without a record, but lose genuine turns when the same repository adds its worktree again.
- A repository restored from a copy, or deleted and created again at its path. A separate rule
  already sets its store aside, before the question of the path arises.
- Turns of earlier versions that no record covers: a written file imported only before 9.17.0, or a
  session directory whose recorded owner a later import had already replaced. The same holds for a
  later turn that Antigravity's rule had already given to the first owner of the session. They stay
  as in 9.20.0.

## Constraints

- A turn whose path never went to another repository keeps the project it has now.
- Nothing that 9.20.0 keeps is lost: no turn, reconciliation mark or delivery record, by an import
  or by a rebuild, in whatever order the projects are imported. The one exception is the wrong copy
  that the next point removes.
- `recall import --rebuild` in a project removes what an earlier version put there wrongly, when an
  earlier owner is on record and the turn's transcript can still be read. The marks made on that copy
  go with it, so the turn's own project may show the message as open. A copy whose transcript is gone
  stays, because it may be the last one. The release notes name the command, to be run in both
  projects, and the limit without a record.
- The hook keeps its one second: no new work per turn that grows with the size of a store or with
  the number of projects.
- The gate reports a file that it cannot decode as a violation with its path, keeps checking the
  others, and prints none of the file's content.

## Acceptance

1. B's worktree path passes to C, and some project imported B's turn while B held it. Then B
   finds its turn and C does not, and C finds its own turn and B does not: after the next import,
   after a rebuild in C, after a rebuild in B while C holds the path, and again once C's worktree is
   removed. The rebuild in B keeps the reconciliation mark and the delivery record. This holds for
   Claude Code, Codex, OpenCode and Antigravity; for a written file, for the session's directory,
   and for the workspace that an Antigravity prompt names; within one session and across two;
   whichever project was imported first; and when C is a repository created at the path. The suite
   holds a test for each client and each kind of path. One more starts from memory that 9.20.0 wrote:
   where its catalog names B for the session and B's store holds the turn, the result is the same.
2. The changes that are not a change of hands give the same result as before: `git init` in a folder
   of the repository, the repository renamed, its worktree removed and added again, added during the
   turn, or moved away and back. The scenarios of the experiment are run again on the corrected
   product to show it. Its scripts are kept with the maintainer's review records, and the reviewers
   are given their place.
3. Forgetting which removed worktree a turn wrote to makes a test fail (today none does).
4. The gate and the startup check, run as a user runs them on a repository with one Latin-1
   document, name that document and still report a second, unrelated violation.
5. The message names the protocol by the constant the gate already holds.
6. Each of the two untested checks has a test that fails when the check is removed.
7. A verdict that arrives after the supervisor's first look and before the reviewer ends is recorded
   as delivered. A test places it there without depending on timing.
