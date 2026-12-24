# Fewer, faster tests that fail only for a defect

Scope: Which tests to remove, merge or make cheaper after v9.20.0, and by what rule; the execution
plan of the same date carries the steps and the audit carries every decision.

## Intent

The Python suite has 1,452 tests in 48,000 lines. A release waits for all of them, 31 minutes on
the maintainer's machine at its best and 47 under load; the public Linux job takes 14. Two audits
have covered the board, the dashboard and part of supervision. The tests of session memory and of
the documentation gate have never been audited, and memory alone holds more than half of the lines.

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
   scenario.
2. Make the twelve slowest tests of the last row cheaper without losing what they protect. Eight
   come from files the earlier audits covered and four do not (`test_supervision_review.py`,
   `test_auto_av_install.py`). The question for each is what it repeats while proving its point.
3. Diagnose the eight tests that failed in the measurement, and remove the dependence on the
   machine's speed where it is the cause. The same goes for any other test the audit meets with it.
4. Record every decision in one audit under `docs/test-audits/`.

Out of scope: the rest of 22 files that no audit has covered. With the four slow tests above they
hold 294 tests, 7,931 lines and 1,276 s, of which the four take 405 s. The first four rows hold 60%
of the suite's lines, so they come first, and what this round yields decides whether a second one is
worth its cost. The audit names these files as not covered, so that nobody reads this round as
complete.

## Rule for a removal

A test goes only when every failure it can expose is exposed by a test that stays, or when it can
expose none. There is no third case: a check that is still worth something is kept or moved.

## Constraints

- No target number. A justified test stays, and a small gain is a valid result.
- Product code does not change. A defect found on the way is reported, not hidden by an edit to a
  test. A wall-clock limit that a user meets stays covered by one test that sets the clock itself.
- Some tests protect against a wrong target, lost or duplicated history, one session's text reaching
  another, damage to foreign files, concurrency, restart recovery or the migration of an old store.
  Each removal or merge among them needs its own injected defect, caught by a test that stays.
- A failing test is diagnosed, never removed for failing.
- The shell tests are out of scope, except where one already proves what a Python test repeats.

## Acceptance

1. The audit accounts for every test of the first four rows, and names for each removal the test
   that still exposes the failure, or why the test could expose none.
2. An injected defect is a temporary change to product code that breaks what a test guards. Every
   merge, every test changed under scopes 2 and 3, and every removal in the protected categories
   has one, recorded in the audit, that makes the surviving or changed test fail. One defect may
   serve several tests when they guard the same thing. An independent
   reviewer repeats a sample of their own choice, including plain removals.
3. The eight tests are run under a load that the audit states, on the commit before the change. Each
   one that fails there passes there afterwards. For one that does not fail again, the audit gives
   the cause found in the code and shows it by making the limit in question run out.
4. The full suite passes once on the maintainer's machine and in both public jobs.
5. The audit states tests, lines and time before and after, measured the same way.
