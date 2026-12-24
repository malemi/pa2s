# Fewer, faster tests that fail only for a defect

Scope: Which tests to remove, merge or make cheaper after v9.20.0, and by what rule; the execution
plan of the same date carries the steps and the audit carries every decision.

## Intent

The Python suite has 1,452 tests in 48,000 lines. A release waits for all of them, 31 minutes on
the maintainer's machine at its best and 47 under load; the public Linux job takes 14. Two audits
have pruned supervision, the board and the dashboard. The tests of session memory and of the
documentation gate have never been audited, and memory alone holds more than half of the lines.

Some tests also fail without a defect. Four runs of v9.19.0's release were needed, two of them lost
to such failures, and a measurement at load 44 failed eight tests that pass alone. A suite that
fails by chance teaches people to run it again instead of reading it.

## Measured at `ea4257f`

Four groups in parallel on a loaded machine. The times compare tests with each other and are not
the suite's duration.

| Files | Tests | Lines | Time |
|---|---|---|---|
| `test_memory_agy_reader.py` | 142 | 13,645 | 693 s |
| `test_memory_core.py` | 252 | 7,983 | 242 s |
| Other memory tests (seven files) | 249 | 3,783 | 130 s |
| `shared/scripts/tests/` (documentation gate, evidence, migration, scope guard) | 283 | 3,767 | 174 s |
| Twelve slowest tests of supervision, automatic av, board and installers | 12 | — | 1,059 s |

## Scope

1. Audit every test of the first four rows and decide: keep, remove, or merge into a surviving
   scenario. A test goes only when the failure it can expose is exposed by one that stays, or when
   it can expose none.
2. Make the twelve slowest tests of the last row cheaper without losing what they protect. The two
   earlier audits kept their guarantees on purpose; the question here is what each one repeats
   while proving it.
3. Remove the dependence on the machine's speed from the eight tests that failed in the
   measurement, and from any other the audit meets with the same cause.
4. Record every decision in one audit under `docs/test-audits/`.

## Constraints

- No target number. A justified test stays, and a small gain is a valid result.
- Product code does not change. A defect found on the way is reported, not hidden by an edit to a
  test. A wall-clock limit that a user meets stays covered by one test that sets the clock itself.
- Tests for wrong targets, lost or duplicated history, one session's text reaching another, foreign
  files, concurrency, restart recovery and migration of old stores are the last to go.
- A failing test is diagnosed, never removed for failing.
- The shell tests are out of scope, except where one already proves what a Python test repeats.

## Acceptance

1. The audit accounts for every test of the first four rows, and names for each removal the test
   that still exposes the failure, or the check given up on purpose.
2. For a sample of removals chosen by an independent reviewer, breaking the product code that the
   removed test guarded makes a surviving test fail.
3. The full suite passes once on the maintainer's machine and in both public jobs.
4. The eight tests, or what replaced them, pass while the machine is loaded on purpose.
5. The audit states tests, lines and time before and after, measured the same way.
