---
status: active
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

A test that depends on speed gets its limit from the test, not from the machine: the product
functions already take the limit as an argument or read a module constant that a test can set. One
test per limit sets it to run out and checks what the user then sees.

Part E asks what each slow test repeats: installing the whole kit again for each case, sweeping
every statement of an operation when the statements fall into few kinds, waiting in real time for
something a test can set. A sweep may lose points only when the audit shows which kind each lost
point belongs to and which point of that kind stays. The deliberate choices of the earlier audits
are read first.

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
4. A fresh reviewer checks the integration, repeats defects of their own choice, and looks for a
   protection that no test holds any more.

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

## Rollback

Test files, an audit and links: `git revert` of the merge commits. A removed test that turns out to
be needed comes back alone from the commit before the merge.
