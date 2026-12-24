---
status: completed
---
# Fewer, faster tests that fail only for a defect

Brief: [2026-12-24-test-prune-memory-and-slow-tests.md](../briefs/2026-12-24-test-prune-memory-and-slow-tests.md)

## Goal

Every test of session memory and of the documentation gate has a recorded decision, the twelve
slowest other tests cost less, and no audited test fails because the machine is slow.

## Ownership

The lead owns this plan, the brief, the audit, `docs/README.md` and `docs/active-context.md`. Five
workers take one part each, in their own worktree on a branch from this plan's commit, and change
only the files of their part. No part changes product code.

| Part | Files | Tests |
|---|---|---|
| A | `tests/test_memory_agy_reader.py` | 142, six of them among the eight |
| B | `tests/test_memory_core.py` | 252, one of the eight |
| C | The other seven memory files: `test_memory_{resume,checkpoint,codex_reader,opencode_reader}.py`, `test_session_recall_{native_v2,cli}.py`, `test_register_status_wording.py` | 249 |
| D | `shared/scripts/tests/`, and the one test of the eight in `tests/test_scope_guard_adapters.py` | 283 + 1 |
| E | The twelve slowest others, in `test_supervision_{review,cleanup_delivery,cross_runtime,install}.py`, `test_auto_av_install.py`, `test_board_dashboard_install.py` | 12 |

## M1 — The five parts, at the same time

Each worker, for its part:

1. Reads every test with its setup and the product code it reaches, and writes the decisions before
   editing: keep (equivalent keeps may be grouped by the failure they expose), remove, or merge. A
   removal names the test that stays, or says why the removed one could expose nothing.
2. Applies them. Setup repeated from test to test becomes shared where that makes the file shorter
   and leaves each test readable alone. No new framework, and no single test that proves ten things.
3. For each merge, each changed slow or speed-dependent test and each removal in the brief's
   protected categories, breaks the product code on purpose in its own worktree, sees the surviving
   test fail for that reason, and undoes the change. The defect stays as a numbered patch outside
   the repository. One patch may serve every test that guards the same thing.
4. Runs its own files once at the end, and hands back a branch and its section of the audit.

A test that depends on speed gets its limit from the test, not from the machine. One test per limit
sets it to run out and checks what the user then sees. How a test sets each limit without a change
to product code:

- Importing one session, 1.0 s by default (`import_session` in `shared/memory/importer.py`): a
  direct call passes `budget=`. The hook passes none, but `_do_hook` receives the importer as an
  argument, so a test hands it a wrapper that sets the budget.
- Startup and after-compaction refresh, 1.5 s and 1.0 s: module constants of `session_recall.py`,
  set as `UNHURRIED_CLI` in `test_memory_core.py` already does.
- The scope guard's 0.2 s window for a retry in the same turn: the Codex test starts the hook as a
  process, where the constant is out of reach. It runs the hook in the test's own process, or
  states times that do not depend on when the process starts. The window itself is already covered
  with a set clock by `test_codex_same_turn_retry_opens_after_visible_reason_window`.

These causes come from reading the code. Each worker confirms its own by making the limit run out
before changing the test.

Part E asks what each slow test repeats: installing the whole kit again for each case, sweeping
every statement of an operation when the statements fall into few kinds, waiting in real time for
something a test can set. The deliberate choices of the earlier audits are read first. The sweeps
interrupt an operation at every line or statement it executes, counted while it runs, so a line
added later is swept too. Their first saving is in the cost of each point: setup, waiting, a new
process or store. A sweep may visit fewer points only when all three hold, and otherwise it keeps
them all:

- The points are chosen while the test runs, by a rule tied to the transaction steps of the product
  code, never from a fixed list.
- Every point that an earlier audit names stays.
- The shortened sweep fails on a defect injected at a point it no longer visits.

Part E runs its installer tests one at a time, because they take the user's real cron lock. A
refusal of that lock is reported as such and run again, not counted as a failure of the test.

### The slow machine

`systemd-run --user --scope -p CPUQuota=20%` slows the tests alone and leaves the server's other
work untouched. On the commit before the change, with that share, these four of the eight failed:
`test_foreign_system_notice_quoting_kit_marker_stays_client_verbatim`,
`test_incremental_metricless_checkpoint_replacement_clears_tokens`,
`test_preinvocation_zero_before_summaries_db_populates_workspace` and
`test_codex_degraded_retry_requires_a_later_turn`. The other four passed at 20% and at 8%, so their
cause is shown in the code and by making the limit run out, as the brief's acceptance 3 says.

## M2 — Integration (lead)

1. Merge the five branches and assemble the audit,
   `docs/test-audits/2026-12-24-memory-gate-and-slow-tests.md`: decisions, defects, commands, and
   the files that this round does not cover.
2. Run the eight tests, or what replaced them, at `CPUQuota=20%`.
3. Measure as the brief did, with the same four groups in parallel, on the commit before and on the
   result one after the other, because the machine's load changes from hour to hour.
4. A fresh reviewer checks the integration and repeats a sample of defects of their own choice. The
   sample includes plain removals, for which the reviewer injects a defect of their own. They also
   look for a protection that no test holds any more.

## Closure (lead)

Link the audit from `docs/README.md`, run `doc-end` and the separate final review, merge to `main`
and see both public jobs pass on that commit. There is no release: nothing that an installed kit
does changes. Remove the worktrees and branches.

## Verification

| Acceptance | Shown by |
|---|---|
| 1. Every test accounted for | Test identities collected before the change, compared with the audit |
| 2. Defects caught | The patches of M1, and the reviewer's own sample in M2 |
| 3. No dependence on speed | M2 step 2, and the test per limit |
| 4. Full suite | M2 step 3 with the shell tests on the maintainer's machine; the public run on `main` |
| 5. Before and after | M2 step 3 |

## Results

### M1

The five parts are merged, each with its section of the audit. The injected defects kept as patches
are 43 for part A, 116 for B, 107 for C, 77 for D and 19 for E. Each has its row in the audit.

### M2

1. The audit accounts for every test collected on `a1f4619`.
2. The eight tests pass at `CPUQuota=20%`.
3. The whole Python suite passed on `6d8af7f`, with 993 tests and 28 skipped, and then on `a1f4619`,
   with 1,424 and 28 skipped. The audit has the figures. One core test changed after that run. On
   `9dad34a`, which holds the change, the files of parts A to D passed again and so did the 23 shell
   tests.
4. The integration review of `9dad34a` asked for one repair. Of ten defects of the reviewer's own,
   the remaining tests caught nine. Only a removed test had caught the tenth, `recall resume <id>`
   finding the session that asks.
5. Comparing the product lines that the old and the new tests execute showed one more lost
   protection: a session that moves to another repository as a whole.
6. `ea3997f` restores both in tests that stay. Each fails with its defect, C 107 and A 43.
7. The same reviewer approved `ea3997f`. Four more defects of its own showed no protection that the
   pruning removed. Three of them fail no test, old or new, and the audit lists them as gaps from
   before, two in part A and one in part C.
8. Both public jobs passed on `fb135fb`, the result merged with `main`, and the Linux job passed again
   when repeated. At equal speed of the runner its Python tests take 500 s instead of about 600.

## Rollback

Test files, an audit and links: `git revert` of the merge commits. A removed test that turns out to
be needed comes back alone from the commit before the merge.
