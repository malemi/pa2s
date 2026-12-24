# Session memory, documentation gate and the slowest tests

<!-- doc-scope:start -->
Scope: The decision taken for each of 926 tests on 2026-12-24 — kept, merged or removed, and which
test still exposes the failure — and what changed in the twelve slowest others.
<!-- doc-scope:end -->

Brief and plan: [brief](../briefs/2026-12-24-test-prune-memory-and-slow-tests.md),
[plan](../execution-plans/2026-12-24-test-prune-memory-and-slow-tests.md). The starting state is
`a1f4619`, whose tests are those of v9.20.0. No product code changed.

A test went only when every failure it can expose is exposed by a test that stays, or when it can
expose none. An *injected defect* is a temporary change to product code that breaks what a test
guards; a part counts one as caught when a test that stays failed because of it. The patches are
kept outside the repository with the maintainer's review records, so the tables here name what each
one breaks.

## Result

The Python suite goes from 1,452 tests to 1,021, and from 48,077 lines to 35,414. Every test passes
before and after, except the 28 that are skipped in both because they need an isolated root
environment.

| Part | Tests | Lines |
|---|---|---|
| A. Antigravity reader | 142 → 125 | 13,645 → 8,828 |
| B. Memory core | 252 → 150 | 7,983 → 2,667 |
| C. The seven other memory files | 249 → 91 | 3,783 → 2,205 |
| D. Documentation gate | 283 → 129 | 3,767 → 2,673 |
| E. The twelve slowest others | 12 → 12 | 6,351 → 6,487 in their six files |

Time, measured on `a1f4619` and on the result one after the other. Each time the four groups ran in
parallel on the maintainer's machine, which had other work to do. Processor time includes child
processes, and the machine's load changes it less than it changes the wall time. All four groups
together took 1,261 s before and 797 s after.

| Group | Wall, s | Processor, s |
|---|---|---|
| Antigravity reader | 333 → 123 | 198 → 74 |
| Memory core | 67 → 21 | 33 → 20 |
| The seven other memory files | 21 → 13 | 12 → 8 |
| All other Python tests, with the documentation gate and the twelve | 1,261 → 797 | 711 → 562 |

Part of this gain is the machine's: the files that did not change took 533 s on `a1f4619` and 456 s on
the result. On the public Linux runner the gain is smaller. The table gives the seconds of its Python
tests, by file estimated from the times in the log. The files that did not change show how fast the
runner was, so the second run after the change is the one to compare.

| Public run | All | Changed files | Files that did not change |
|---|---|---|---|
| The last three before the change | 598, 619, 603 | 299, 316, 303 | 299, 303, 300 |
| The first after it | 690 | 310 | 380 |
| The same commit again | 500 | 201 | 299 |

**The eight tests that failed on a slow machine.** They ran with a fifth of one processor
(`systemd-run --user --scope -p CPUQuota=20%`). On `a1f4619` four of them failed:
`test_foreign_system_notice_quoting_kit_marker_stays_client_verbatim`,
`test_incremental_metricless_checkpoint_replacement_clears_tokens`,
`test_preinvocation_zero_before_summaries_db_populates_workspace` and
`test_codex_degraded_retry_requires_a_later_turn`. On the result all eight passed, in 22 s. The other
four also passed on `a1f4619`, at 20% and at 8%. Parts A and B give the limit behind each, found in
the code, and a test that makes it run out on purpose.

**What the tests no longer execute.** Both versions ran once with coverage.py in every Python
process, branches included. Of the 9,892 product lines that the old tests executed, the new ones
missed 30 at first:

| Lines | Why the old tests executed them | Now |
|---|---|---|
| `shared/memory/importer.py`, 18 lines: a session that moved to another repository as a whole | One removed test, which passed even with this code broken | The test that replaced it moves a whole session too, and fails with the defect (part A, 43) |
| `shared/memory/paths.py` 277, 363, 385, 466 | A new Git directory got the inode number of the deleted one | The same test executes them when the file system reuses the number: 5 runs in 10 before, 6 in 10 now |
| `shared/memory/opencode.py` 403, 440, 441, 450, 452 | Some tests read the maintainer's own OpenCode commands by accident | No test, old or new, checks what these lines do |
| `shared/memory/checkpoint.py` 159 | A test passed `None` to `invalid_fields`, which the product never does | The check for `None` that the product relies on is tested |
| `shared/memory/claude_reader.py` 117 | A stored cursor that is not a dictionary | Removed on purpose, for the reason in part C |
| `shared/scripts/doc-check.py` 113 | A profile that names a missing index, in a test about other messages | Without `AGENTS.md` the gate reports it in three other findings |

During this measurement one old test failed,
`test_same_second_compaction_stays_in_owning_workspace_across_rebuild`: the hook ran past its limit
of one second, as in the six tests that part A describes. In the new version the clock stands still.

## What this round does not cover

These 22 files have never been audited, except for four of their tests in part E
(`test_supervision_review.py`, `test_auto_av_install.py`) and one in part D
(`test_scope_guard_adapters.py`). They hold 294 tests in 8,016 lines.

| Area | Files | Tests | Lines |
|---|---|---|---|
| Supervision | `test_supervision_` with `claude_cli`, `claude_transport`, `clock`, `closing`, `contract`, `goal_install`, `goals`, `local_goals`, `review`, `stasis` | 152 | 4,991 |
| Automatic `av` | `test_auto_av.py`, `test_auto_av_` with `install`, `retired`, `trial_guard` | 62 | 1,140 |
| Models and skill paths | `test_resolver.py`, `test_skill_path.py` | 46 | 850 |
| Documentation commands | `test_doc_keywords.py`, `test_doc_upgrade_cli.py` | 15 | 394 |
| Verification warnings | `test_verification_warnings_cli.py`, `test_verification_warnings_delivery.py` | 10 | 358 |
| Scope guard | `test_scope_guard_adapters.py` | 8 | 224 |
| Watchdog | `test_watchdog_cli.py` | 1 | 59 |

The 23 shell tests in `tests/` were out of scope.

## Part A — `tests/test_memory_agy_reader.py`

State audited: `a1f4619`, 142 tests, 13,645 lines. Result: 125 tests, 8,828 lines.

Every original test is in one of these groups:

- 111 stay under their own name and check what they checked;
- 2 stay under a clearer name;
- 8 became 4 tests that keep the name of one of them;
- 16 became 7 new tests;
- 5 are removed.

One test is new, so 111 + 2 + 4 + 7 + 1 = 125.
Each scenario still drives the `recall` command line and reads the result as a user would.

### What made the tests slow and dependent on speed

- Each scenario started a new Python interpreter for every `recall` command, 543 times in all.
  The command line now runs inside the test process, with exactly the environment the scenario
  gives it. Thirteen tests keep real processes: six because the process is the subject (a killed
  import, two concurrent imports, a lock held by another process), and seven because they put
  code in place before the reader loads.
- The hook imports one session under a limit of 1.0 s and the startup refresh has 1.5 s. A slow
  machine could use either up before the transcript was read. The six tests of this file that
  failed under load are all hook tests under the first limit. The new test below makes that
  limit run out and gets the same symptom, an empty hook answer. The clock that both limits read
  (`time.monotonic`) now stands still in every test that runs in process, and a test about a
  limit moves it. A real process gets the startup limit lifted to 60 s.
- Three tests about the startup limit slept for the time they wanted to use up. They now move the
  clock, and still see a first call that stops early and later calls that continue.
- `test_hook_that_runs_out_of_time_delivers_on_the_next_call` is new. It makes the hook's limit run
  out: agy receives nothing, no delivery is recorded, and the next call delivers the text.
- Two tests judged that a command was not blocked by measuring under 2.5 s and 2.0 s. The other
  process now holds its lock for minutes, so a blocked command cannot finish in time on any
  machine, and a command that is not blocked has a minute.
- Two tests waited out the ten-second refusal of a busy database. They set that wait themselves.

### Figures

| | Before | After |
|---|---|---|
| Tests | 142 | 125 |
| Lines | 13,645 | 8,828 |
| Whole file, one process, machine load about 29 | 693 s | 384 s (124 tests, before the hook-limit test was added) |
| The same 11 tests of both versions, one after the other, load about 80: wall time | 37 s | 21 s |
| The same 11 tests: processor time | 25.6 s | 10.8 s |

The last two complete runs passed, 125 of 125. The machine load rose above 130 in one and above
270 in the other, so their wall times (13 minutes in two processes, 24 minutes in one) say
nothing about cost. The final one used 131 s of processor time. The six tests that had failed
under load, and the new one, also pass with 20% of one processor, twice, in 15 s.

### Removed: a test that stays exposes every failure

| Removed | Exposed by | Why |
|---|---|---|
| `test_repeated_distinct_history_prompts_when_only_later_was_in_transcript` | `test_identical_prompts_two_seconds_apart_preserve_both_timestamps`, case `both_bound_initially` | Same history, transcript, commands and assertions. The prompts are 2 s apart instead of 60 s, inside the matching window, which is the harder case. |
| `test_late_bound_copy_does_not_duplicate_slash_command_while_transcript_exists` | `test_late_command_binding_with_existing_rename_preserves_repeats_and_rebuild`, case `repeat_12s` | Same offsets (4, 10, 12 s), command and assertions, with a `/rename` added. |
| `test_git_init_in_subdir_after_transcript_deleted_moves_without_duplication` | `test_partial_move_with_unresolved_workspace_preserves_unresolved_turn_on_rebuild` | The latter repeats every step and assertion with a session of which one prompt stays, and with a second session that moves as a whole, whose hand-off must leave too. |
| `test_same_second_mixed_loose_a_and_bound_b_isolates_turn_checkpoint_and_compaction` | `test_same_second_prompts_keep_turn_checkpoint_and_compaction_in_the_bound_repo` | Two prompts of the same three-prompt scenario, with the same assertions. The survivor gained the order in which the bound prompt comes last. |
| `test_same_second_mixed_bound_b_first_and_loose_a_second_isolates_turn_checkpoint_and_compaction` | The same test, bound prompt first | As above. |

### Merged

| Now | From | What stays |
|---|---|---|
| `test_same_second_prompts_keep_turn_checkpoint_and_compaction_in_the_bound_repo` | `test_three_prompt_same_second_cycle_recovery_keeps_turn_in_bound_project` | Renamed. Bound prompt first, middle and, new, last; in one import and in two. |
| `test_references_of_loose_repeated_and_lookalike_prompts_never_collide` | `test_loose_ping_does_not_collide_with_session_loose_colon_ping`, `test_repeated_prompt_does_not_collide_with_colon_suffix_prompt` | One session holds all five prompts, imported one at a time and rebuilt. The exact key of each is checked. |
| `test_incremental_second_workspace_answer_and_checkpoint_and_resume` | itself, `test_transcript_backed_multi_workspace_splits_by_entry_project` | The survivor already had the two workspaces. It now also checks that neither prompt is in the other repository. |
| `test_history_recovery_preserves_original_10s_and_recovers_12s_repeat_from_4s_loose` | itself, `test_loose_to_session_history_transition_after_transcript_removal_no_duplicate` | The survivor already bound a loose prompt after the transcript was gone. It now also checks the turn and its answer. |
| `test_write_into_any_worktree_of_a_repo_touches_that_repo` | `test_write_file_into_linked_worktree_touches_owning_repo`, `test_write_file_into_linked_worktree_with_trailing_space_and_newline_touches_owning_repo`, `test_repo_with_carriage_return_in_name_receives_touched_turns` | One repository with a carriage return in its name and worktrees with a plain name, a trailing space and a line break. Each write is its own subtest. |
| `test_catalog_upgrade_keeps_a_removed_worktrees_turn_whatever_takes_its_path` | `test_catalog_upgrade_from_pre_is_worktree_preserves_reused_worktree_turn`, `test_catalog_upgrade_from_pre_is_worktree_preserves_inside_checkout_worktree_turn` (two cases), `test_catalog_upgrade_while_removed_worktree_is_ordinary_dir_preserves_reconciled_turn` | The same four cases as subtests, each with every assertion that only some of them had. |
| `test_new_turn_after_nested_worktree_removal_attributes_to_enclosing_repo` | itself, `test_upgrade_from_pre_known_worktree_turns_after_nested_wt_removed_hides_historical_turn_from_outer` | The same scenario with the current catalog and with the older one. |
| `test_separate_git_dir_main_and_linked_worktree_share_one_store` | itself, `test_separate_git_dir_named_dot_git_main_and_worktree_share_one_store` | Both names of the git directory. |
| `test_upgrade_joins_the_two_old_stores_of_a_separate_git_dir` | `test_upgrade_from_dual_legacy_separate_git_dir_stores_preserves_both_records`, `test_global_search_consolidates_dual_legacy_stores_without_duplicates_or_wt_keying` | Both names of the git directory, joined by a first `show` and by a first search of all projects. |
| `test_worktree_of_another_repo_at_a_legacy_path_stays_isolated` | `test_reused_removed_worktree_as_unrelated_repo_linked_worktree_stays_isolated`, `test_moved_preexisting_unrelated_worktree_into_legacy_path_stays_isolated` | A worktree added at the path, and an older one moved there. |
| `test_changing_or_moving_the_git_dir_preserves_the_projects_store` | `test_editing_git_description_preserves_active_project_store`, `test_moving_git_dir_with_separate_git_dir_preserves_project_store` | Both changes, each with and without the recorded git directory. |
| `test_moving_a_separate_git_dir_preserves_its_store` | `test_moving_already_separate_git_dir_preserves_store`, `test_moving_separate_git_dir_and_recreating_old_path_empty_preserves_store` | The old path gone, and recreated empty. |

`test_first_use_after_upgrade_isolates_a_reused_worktree_path` is
`test_show_first_after_upgrade_migrates_sole_legacy_wt_and_isolates_reused_path` renamed, with the
same two cases.

### Checks dropped inside a test that stays

- `test_history_only_root_recovered_and_subagent_and_corrupt_db_excluded` no longer repeats the case
  of a missing summaries database. `test_missing_summaries_db_fails_closed_for_transcripts_and_empty_brain_is_clean`
  has it, with the history entry and the transcript of a child session.

### Injected defects

Each patch in `A-defects/` was applied to a copy of the product code, together with the final test
file, and the tests named went red. The branch carries no product change. To repeat one, from the
repository root:

```bash
git apply NN-slug.patch
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tests/test_memory_agy_reader.py -k "NAME or NAME"
git apply -R NN-slug.patch
```

Names are given without `test_`.

| Patch | Tests that fail (`NAME`) | What it answers for |
|---|---|---|
| `01-repeat-key-ignores-occurrence` | `references_of_loose_repeated_and_lookalike_prompts_never_collide` | the two merged reference-collision tests |
| `02-loose-key-shares-bound-namespace` | `references_of_loose_repeated_and_lookalike_prompts_never_collide` | the same |
| `03-history-only-repeat-dropped` | `identical_prompts_two_seconds_apart_preserve_both_timestamps`, `late_binding_duplicate_skill_preserves_refs_and_no_duplicates_after_rebuild`, `references_of_loose_repeated_and_lookalike_prompts_never_collide` | removed `repeated_distinct_history_prompts...` |
| `04-late-binding-forgets-loose-time` | `history_recovery_preserves_original_10s_and_recovers_12s_repeat_from_4s_loose`, `late_command_binding_with_existing_rename_preserves_repeats_and_rebuild` | removed `late_bound_copy_does_not_duplicate_slash_command...`; merged `loose_to_session_history_transition...` |
| `05-turn-stored-outside-its-own-workspace` | `incremental_second_workspace_answer_and_checkpoint_and_resume`, `nested_git_repository_switch_keeps_inner_turn_in_inner_repo`, `same_second_prompts_keep_turn_checkpoint_and_compaction_in_the_bound_repo` | the two removed `same_second_mixed_...` tests; `three_prompt_same_second_cycle...`; merged `transcript_backed_multi_workspace...` |
| `06-preserved-turn-of-another-store-duplicated` | `partial_move_with_unresolved_workspace_preserves_unresolved_turn_on_rebuild` | removed `git_init_in_subdir_after_transcript_deleted...` |
| `07-history-of-another-repo-matches` | `previously_interactive_session_resumed_headlessly_does_not_cross_repos_via_unbound_history`, `same_second_unbound_b_history_does_not_match_headless_a_turn_or_compaction`, `unbound_history_does_not_move_or_promote_headless_turn_in_other_repo` | kept prompt-ownership tests |
| `08-catalog-upgrade-drops-worktree-mark` | `catalog_upgrade_keeps_a_removed_worktrees_turn_whatever_takes_its_path` | the three merged catalog-upgrade tests |
| `09-reused-path-overrides-known-workspace` | `catalog_upgrade_keeps_a_removed_worktrees_turn_whatever_takes_its_path`, `rebuild_preserves_reconciled_turn_after_linked_worktree_removed`, `rebuild_preserves_reconciled_turn_when_nested_repo_reuses_worktree_path` | the same |
| `10-known-workspace-match-is-worktree-lost` | `rebuild_preserves_reconciled_turn_after_linked_worktree_removed` | kept removed-worktree test |
| `11-preserved-reconciliation-lost` | `catalog_upgrade_keeps_a_removed_worktrees_turn_whatever_takes_its_path`, `history_only_reconciliation_survives_transcript_arrival_and_rebuilds`, `rebuild_preserves_reference_identity_and_reconciliation_state_across_repos` | the catalog-upgrade tests and kept rebuild tests |
| `12-new-turn-follows-the-removed-worktree` | `new_turn_after_nested_worktree_removal_attributes_to_enclosing_repo`, `new_turn_after_standalone_worktree_removal_does_not_attribute_to_former_repo` | merged `upgrade_from_pre_known_worktree_turns...` |
| `13-touched-worktree-not-resolved-to-repo` | `write_into_any_worktree_of_a_repo_touches_that_repo` | the three merged worktree-write tests |
| `14-git-path-universal-newlines` | `write_into_any_worktree_of_a_repo_touches_that_repo` | the carriage-return case of the same |
| `15-separate-git-dir-keyed-by-checkout` | `separate_git_dir_main_and_linked_worktree_share_one_store` | merged separate-git-directory test |
| `16-git-dir-named-dot-git-keyed-by-itself` | `separate_git_dir_main_and_linked_worktree_share_one_store`, `upgrade_joins_the_two_old_stores_of_a_separate_git_dir` | its `.git` case, and that of the joined old stores |
| `17-old-stores-not-joined` | `upgrade_joins_the_two_old_stores_of_a_separate_git_dir`, `upgrade_sole_legacy_linked_worktree_store_migrates_before_prune_and_reuse` | the two merged old-store tests |
| `18-moved-in-worktree-accepted` | `worktree_of_another_repo_at_a_legacy_path_stays_isolated` | the two merged legacy-path tests |
| `19-replaced-store-never-detected` | `busy_catalog_during_store_retirement_is_recoverable_on_retry`, `busy_wal_store_retirement_preserves_committed_reconciliation`, `first_use_after_upgrade_isolates_a_reused_worktree_path`, `reusing_separate_git_dir_path_with_absent_old_checkout_stays_isolated`, `worktree_of_another_repo_at_a_legacy_path_stays_isolated` | the renamed first-use test; both busy-database tests |
| `20-git-dir-change-time-read-as-birth` | `changing_or_moving_the_git_dir_preserves_the_projects_store` | merged `editing_git_description...` and `moving_git_dir...` |
| `21-moved-git-dir-not-followed` | `moving_a_separate_git_dir_preserves_its_store` | the two merged moved-git-directory tests |
| `22-moved-git-dir-refused-when-old-path-exists` | `moving_a_separate_git_dir_preserves_its_store` | the case with the old path recreated |
| `23-hook-import-without-a-limit` | `hook_that_runs_out_of_time_delivers_on_the_next_call` | the new test of the hook limit |
| `24-discovery-does-not-resume` | `agy_reader_cli_alternating_projects_startup_progress_with_delayed_lstat`, `agy_reader_cli_missing_transcripts_and_partial_retry_under_bounded_startup`, `agy_reader_cli_startup_makes_progress_with_delayed_lstat_while_excluding_child` | the three startup-limit tests |
| `25-after-compaction-text-delivered-twice` | `hooks_preinvocation_one_shot_subagent_and_silent_stop_import`, `same_second_prompts_keep_turn_checkpoint_and_compaction_in_the_bound_repo` | slow test of the one-shot delivery |
| `26-kit-marker-quoted-by-a-notice-counts-as-kit` | `foreign_notice_opening_with_quoted_kit_envelope_and_replay_with_literal_closing_tag`, `foreign_system_notice_quoting_kit_marker_stays_client_verbatim` | slow test of a quoted marker |
| `27-wrapped-continuation-not-unwrapped` | `foreign_notice_opening_with_quoted_kit_envelope_and_replay_with_literal_closing_tag`, `historical_wrapped_system_continuation_origin_and_handoff` | slow test of a wrapped continuation |
| `28-replaced-hand-off-keeps-old-tokens` | `incremental_metricless_checkpoint_replacement_clears_tokens` | slow test of a replaced hand-off without tokens |
| `29-later-hand-off-does-not-replace` | `incremental_metricless_checkpoint_replacement_clears_tokens`, `incremental_same_turn_valid_handoff_replaces_invalid` | slow test of an invalid hand-off replaced |
| `30-hook-does-not-pass-the-workspace` | `preinvocation_zero_before_summaries_db_populates_workspace` | slow test of the hook before the summaries database |
| `31-one-lock-for-every-project` | `unrelated_rebuild_busy_lock_does_not_block_other_project_startup` | the lock test that measured 2.5 s |
| `32-every-pending-retirement-recovered-by-any-project` | `unrelated_interrupted_retirement_with_held_lock_does_not_block_scoped_show_or_reconcile` | the lock test that measured 2.0 s |
| `33-busy-store-retired-without-its-log` | `busy_wal_store_retirement_preserves_committed_reconciliation` | busy-database test with a shorter wait |
| `34-interrupted-retirement-not-recovered` | `concurrent_retirement_and_replacement_import_preserves_replacement_catalog`, `interrupted_replacement_retirement_recovers_on_first_moved_project_access`, `interrupted_retirement_after_file_move_recovers_on_retry` | process tests with a new wait |
| `35-live-store-retired-by-a-late-importer` | `concurrent_imports_do_not_retire_replacement_live_store` | process test with a new wait |
| `36-summaries-log-change-during-copy-missed` | `agy_reader_cli_refuses_child_published_after_second_wal_check` | process test with a lifted limit |
| `37-summaries-log-never-copied` | `agy_reader_cli_refuses_child_when_wal_created_after_initial_absent_check` | the same |
| `38-summaries-lost-during-copy-read-as-empty` | `agy_reader_cli_records_unreadable_finding_when_no_writable_tmpdir` | the same |
| `39-missing-summaries-read-as-no-children` | `agy_reader_cli_history_recovery_fails_closed_when_summaries_db_vanishes`, `missing_summaries_db_fails_closed_for_transcripts_and_empty_brain_is_clean` | the same, and the block cut from `history_only_root...` |
| `40-unread-file-without-a-project-never-settles` | `agy_reader_cli_partial_touch_then_unrelated_eof_clears_after_compaction_marker`, `agy_reader_cli_unattributed_partial_eof_unblocks_startup_and_recovers_later_metadata` | the two process tests of an unfinished file |
| `41-bound-history-always-first` | `five_prompt_same_second_rebuild_preserves_b_ref_exclusivity_and_turn4_unknown`, `interleaved_loose_and_session_identical_prompts_align_both` | order of bound and loose prompts; the same two tests fail in the original file |
| `42-project-import-without-a-limit` | `bounded_split_open_turn_preserves_prompt_without_workspace`, `msg0_recovered_after_deadline_partial_pre_workspace_import`, `pre_edit_partial_progress_and_mid_scan_workspace_arrival`, `touch_only_bounded_partial_import_without_working_dir_advances_forward` | the limit of a project import; the same four tests fail in the original file |
| `43-session-moved-as-a-whole-not-recorded` | `partial_move_with_unresolved_workspace_preserves_unresolved_turn_on_rebuild` | removed `git_init_in_subdir_after_transcript_deleted...`, which passed with this defect: the hand-off stayed in the project the session had left |

### Gaps from before: defects that no test shows

Six defects turned nothing red, neither in the final file nor in the original tests of the same
scenarios. The original did not protect these lines, so no protection was lost.

| Defect | Could a user notice? |
|---|---|
| Forgetting which removed worktree a turn wrote to (`known_worktree_turn_match` answers nothing) | Yes. When two repositories used the same worktree path one after the other and both worktrees are gone, a rebuild drops the second repository's turn from its memory. Reproduced: the prompt is found before the rebuild and not after it. |
| Not noticing, when a rebuild reads a session's own file again, that the session now belongs to another project | Not seen in the scenarios tried: a second check leaves out what the old store held of a session whose files were all read. Patch 57 of part B breaks both checks and is caught. |
| Trimming the spaces and line breaks around a path that git prints | Not seen in the scenarios tried: a write into such a worktree still reaches its repository. Only a repository or worktree whose name begins or ends with such a character is concerned. |
| Letting a turn's prompt ignore the workspace it was typed in | Not seen in the scenarios tried: the project of the turn is decided again before it is stored. Patch 05 breaks that decision and is caught. |
| Not looking at the turns kept from an older store when deciding that a session moved away | Perhaps, for a session whose transcript is gone. A rebuild restores nothing of a session that moved away, so what it did in this project would be lost. Read in the code, not reproduced. |
| Taking a session that only touched files here for one that moved away | Perhaps, in the same way. Not reproduced. |

The original tests run for the first defect were the 50 whose names concern worktrees, nested or
separate git directories, touched files or removed paths. Five of them cover the native probe and
could not run in the copy; they do not reach this code. The second was tried on the 63 original tests
of this file and the core file whose names concern moves, touches, rebuilds or subdirectories, and on
the 37 that remain of them. The integration review tried the last two, on the 36 original tests whose
names concern moves, touches, upgrades, preserved rows or partial files, and on the 28 that remain.

### Product fault found on the way

On the unchanged product, a turn that wrote into a worktree of repository B also appears in the
memory of repository C, when that worktree was removed and C now has a worktree at the same path.
It happens within one session and across two. `recall search` in C finds B's prompt; after C's
worktree is removed, a rebuild takes it out again. The import asks who owns the path now, and the
record of who owned it when the turn wrote is read only when the path no longer exists.
`A-reused-worktree-path.py` reproduces it. No test covers it, before or after.

### Kept under their own name, by the failure each exposes

Names are given without `test_`.

**The reader reads agy's files, never writes there, and never shows a child session or guesses when the summaries database cannot be read** (19)

- `paths_follow_home_in_env`
- `discover_excludes_subagents_and_refuses_symlinks`
- `read_session_turns_tools_compaction_continuation_and_cursor_deadline`
- `wal_mode_metadata_readonly_dir_without_sidecars_preserves_roots_and_workspaces`
- `corrupt_metadata_db_yields_unreadable_without_exposing_child_transcripts`
- `explicit_recall_on_agy_and_state_require_agy_files_even_without_layout`
- `recall_import_session_targets_requested_root_session_only_and_rejects_missing_or_subagent`
- `history_only_root_recovered_and_subagent_and_corrupt_db_excluded`
- `missing_summaries_db_fails_closed_for_transcripts_and_empty_brain_is_clean`
- `cli_direct_import_missing_summaries_db_no_traceback`
- `cli_direct_import_missing_or_symlink_transcript_records_unreadable_finding`
- `agy_reader_handles_uri_special_chars_in_home_without_sidecar_files`
- `agy_reader_reads_wal_without_shm_without_modifying_client_dir`
- `agy_reader_leaves_wal_and_existing_zero_byte_shm_byte_for_byte_unchanged`
- `agy_reader_snapshot_rejects_child_session_across_checkpoint_and_restart`
- `agy_reader_cli_refuses_child_when_wal_created_after_initial_absent_check`
- `agy_reader_cli_refuses_child_published_after_second_wal_check`
- `agy_reader_cli_records_unreadable_finding_when_no_writable_tmpdir`
- `agy_reader_cli_history_recovery_fails_closed_when_summaries_db_vanishes`

**A bounded import keeps what it has read, continues later and says when it is incomplete** (12)

- `msg0_recovered_after_pre_workspace_import_race`
- `msg0_recovered_after_deadline_partial_pre_workspace_import`
- `touch_only_bounded_partial_import_without_working_dir_advances_forward`
- `msg0_recovered_after_later_turn_touch_partial_when_workspace_arrives`
- `pre_edit_partial_progress_and_mid_scan_workspace_arrival`
- `bounded_split_open_turn_preserves_prompt_without_workspace`
- `agy_reader_cli_startup_makes_progress_with_delayed_lstat_while_excluding_child`
- `agy_reader_cli_alternating_projects_startup_progress_with_delayed_lstat`
- `agy_reader_cli_missing_transcripts_and_partial_retry_under_bounded_startup`
- `agy_reader_cli_unattributed_partial_eof_unblocks_startup_and_recovers_later_metadata`
- `agy_reader_cli_partial_touch_then_unrelated_eof_clears_after_compaction_marker`
- `agy_reader_cli_replaced_same_size_unattributed_transcript_recovers_touch_turn`

**A hook, checkpoint or compaction is recorded and delivered once, for the right turn, with the right origin** (12)

- `pre_hook_activation_import_stores_messages_and_ignores_auto_title`
- `hooks_preinvocation_one_shot_subagent_and_silent_stop_import`
- `ai_new_multi_response_turn_preserves_checkpoint_across_tool_call`
- `concurrent_preinvocation_claims_after_compaction_once`
- `mixed_print_and_interactive_resume_preserves_origins`
- `preinvocation_zero_before_summaries_db_populates_workspace`
- `historical_wrapped_system_continuation_origin_and_handoff`
- `foreign_system_notice_quoting_kit_marker_stays_client_verbatim`
- `foreign_notice_opening_with_quoted_kit_envelope_and_replay_with_literal_closing_tag`
- `incremental_same_turn_valid_handoff_replaces_invalid`
- `checkpoint_absent_metrics_and_same_turn_compaction_parity`
- `incremental_metricless_checkpoint_replacement_clears_tokens`

**Registration changes only the kit's own hooks** (3)

- `register_installed_and_bare_on_ignore_unrelated_claude_skill_in_agy_layout`
- `is_owned_command_resolves_symlinked_kit_dir_without_cross_kit_collision`
- `agy_dedicated_mrcall_memory_group_preserves_foreign_hooks_group_with_enabled_false`

**The native probe never touches the live home or its credentials** (8)

- `resolve_auth_home_rejects_missing_and_live_home_paths`
- `prepare_probe_home_and_env_never_touch_live_home`
- `rejects_symlinked_live_home_credentials_and_live_out_dir`
- `rejects_nested_output_symlinks_and_isolates_version_home`
- `atomic_summary_write_protects_hard_linked_file`
- `redirects_tmpdir_to_probe_home_and_resolves_symlink_parent`
- `rejects_inaccessible_traversal_before_auth_and_allows_new_nested_out_dir`
- `isolated_env_strips_shell_and_python_startup_vars`

**A hook creates a store only where the harness profile applies** (4)

- `hook_stop_creates_store_on_first_event_for_separate_git_dir_checkouts`
- `hook_stop_from_linked_worktree_creates_store_when_profile_only_on_main_branch`
- `hook_stop_from_ordinary_worktree_ignores_deleted_profile_in_head`
- `hook_stop_from_main_only_separate_git_dir_ignores_index_only_profile`

**A store is retired, joined or recovered without losing or leaking a record, also when busy, interrupted or concurrent** (15)

- `catalog_upgrade_from_reference_keyed_agy_loose_matches_preserves_matches`
- `upgrade_from_legacy_separate_git_dir_store_preserves_reconciled_record_from_both_checkouts`
- `upgrade_consolidates_unpruned_removed_separate_git_dir_worktree_store`
- `upgrade_sole_legacy_linked_worktree_store_migrates_before_prune_and_reuse`
- `busy_wal_store_retirement_preserves_committed_reconciliation`
- `reusing_separate_git_dir_path_with_absent_old_checkout_stays_isolated`
- `busy_catalog_during_store_retirement_is_recoverable_on_retry`
- `concurrent_imports_do_not_retire_replacement_live_store`
- `interrupted_retirement_after_file_move_recovers_on_retry`
- `concurrent_retirement_and_replacement_import_preserves_replacement_catalog`
- `moving_separate_git_dir_and_importing_replacement_first_preserves_original_memory`
- `restoring_moved_separate_git_dir_to_original_path_recovers_memory_and_isolates_replacement`
- `interrupted_replacement_retirement_recovers_on_first_moved_project_access`
- `unrelated_interrupted_retirement_with_held_lock_does_not_block_scoped_show_or_reconcile`
- `unrelated_rebuild_busy_lock_does_not_block_other_project_startup`

**A turn stays with, or moves to, the repository that owns its workspace or the files it wrote** (13)

- `stop_continuation_touch_only_and_intermediate_unmatched_turn_parity`
- `rebuild_preserves_reconciled_turn_after_linked_worktree_removed`
- `nested_git_repository_switch_keeps_inner_turn_in_inner_repo`
- `git_init_in_subdir_moves_turn_to_new_repo_on_rebuild`
- `rebuild_preserves_reconciled_turn_when_nested_repo_reuses_worktree_path`
- `folding_nested_repo_into_parent_moves_turn_to_parent_on_rebuild`
- `write_file_into_nested_repo_does_not_attribute_turn_to_parent_repo`
- `agy_workspace_trailing_space_does_not_route_to_unrelated_repo`
- `rebuild_preserves_reconciled_touched_worktree_turn_after_transcript_and_worktree_removed`
- `rebuild_preserves_reconciled_nested_worktree_turn_and_respects_reuse`
- `new_turn_after_standalone_worktree_removal_does_not_attribute_to_former_repo`
- `partial_move_with_unresolved_workspace_preserves_unresolved_turn_on_rebuild`
- `stale_unregistered_worktree_reused_as_new_repo_does_not_leak_touches_to_former_repo`

**A prompt keeps one reference and time, and its workspace alone decides who sees its turn, checkpoint and compaction** (25)

- `interleaved_loose_and_session_identical_prompts_align_both`
- `history_only_multi_workspace_splits_by_entry_project`
- `bound_prompt_preserves_turn_and_answer_after_transcript_removal_and_rebuild`
- `identical_prompts_two_seconds_apart_preserve_both_timestamps`
- `stop_continuation_checkpoint_not_hijacked_by_future_other_workspace_prompt`
- `stop_continuation_incremental_same_second_subsecond_history_and_loose_history`
- `history_recovery_max_cardinality_matching_offsets_0_6_vs_4_9`
- `unbound_history_does_not_move_or_promote_headless_turn_in_other_repo`
- `loose_to_bound_dedup_survives_65th_loose_occurrence_from_other_project`
- `previously_interactive_session_resumed_headlessly_does_not_cross_repos_via_unbound_history`
- `late_command_binding_with_existing_rename_preserves_repeats_and_rebuild`
- `headless_turn_after_workspace_switch_stays_in_new_repo_across_rebuild`
- `compaction_in_switched_workspace_records_and_delivers_once_in_new_repo`
- `late_binding_duplicate_skill_preserves_refs_and_no_duplicates_after_rebuild`
- `same_second_compaction_stays_in_owning_workspace_across_rebuild`
- `same_second_ambiguous_bound_prompt_keeps_headless_a_compaction_and_checkpoint_across_rebuild`
- `same_second_unbound_b_history_does_not_match_headless_a_turn_or_compaction`
- `turnless_newer_bound_history_entry_switches_subsequent_headless_turn_and_compaction`
- `unbound_history_outside_git_does_not_match_git_repo_prompt`
- `cross_repo_file_write_turn_attributes_checkpoint_and_compaction_to_both_repos`
- `five_prompt_same_second_rebuild_preserves_b_ref_exclusivity_and_turn4_unknown`
- `rebuild_with_saved_loose_anchor_does_not_bind_later_b_entry_into_a_owned_turn`
- `rebuild_preserves_reference_identity_and_reconciliation_state_across_repos`
- `history_only_reconciliation_survives_transcript_arrival_and_rebuilds`
- `incremental_import_reserves_issued_bound_ref_from_other_repo_across_rebuild`

## Part B: `tests/test_memory_core.py`

Of the 252 original tests, those not named in the two tables below are kept: same name, same failure,
sometimes a shorter fixture. The tables name every other one, without its `test_`, beside the test
that exposes its failure now. All survivors are in this file.

### What changed for the whole file

- One base class, `MemoryCase`, replaces the setup that almost every class repeated. All client
  homes, the store and the kit home are private to the test.
- The repository with its first commit is made once and copied. Temporary directories are on a RAM
  disk where there is one, because SQLite's disk syncs were the largest cost.
- Checks of a stored row read the store directly where another test already covers the command.

### The test that failed on a slow machine

`StartupHealthTests.test_the_verdict_does_not_depend_on_whether_the_file_was_imported_one_turn_at_a_time` compares a session imported turn by
turn with the same session imported at once. `importer.import_session` has a default limit of 1.0 s.
The single import can use it up before it reads the file, and then records no finding. With only
that import's limit set to 0, the test fails as in the baseline: 1 finding turn by turn, 0 at once.
The test now passes `budget=600`.

Three tests make a limit run out on purpose, whatever the machine's speed (`ImportTimeLimitTests`):
the reader's deadline, the hook's import, and the imports of the two `slice` commands. The last one
is new: nothing covered those two limits. Other tests that run `slice after-compaction` as a
command and depend on its import lift the limit.

### Tests removed or merged, by original class

| Original class (tests) | Removed or merged | Test that exposes the failure now |
|---|---|---|
| `OriginRuleTests` (5) | `client_marks_keep_their_origin` | `InjectedTextIsNeverTheOperatorsTests.test_claude`, `InjectedTextIsNeverTheOperatorsTests.test_codex` |
|  | `typed_mark_or_prompt_match_is_operator` | `test_origin_classes_and_an_unchanged_file_is_not_read_again`, `test_before_activation_the_prompt_history_tells_typed_from_headless` |
|  | `complete_history_no_match_is_unknown_even_after_activation` | `test_after_activation_a_headless_prompt_or_command_is_unknown_and_never_open` |
|  | `no_complete_history_falls_back_on_activation_time` | `test_started_after_activation_uses_the_sessions_true_first_message_not_the_batch` |
| `PasteMatchTests` (3) | `placeholder_and_expanded_paste_match` | `test_repeated_prompt_and_pastes_keep_distinct_stable_references` |
|  | `unrelated_text_does_not_match` | `test_before_activation_the_prompt_history_tells_typed_from_headless` |
| `ImporterFixtureTests` (4) | `origin_classes_and_search_and_open` | `test_origin_classes_and_an_unchanged_file_is_not_read_again`, `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message`, `test_open_lists_what_came_after_activation_and_says_when_there_is_nothing` |
|  | `rebuild_after_removing_the_store_matches_digests` | `test_forget_leaves_no_file_behind_and_the_next_import_is_a_first_import` |
|  | `cli_search_session_and_empty_open` | `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message`, `test_session_shows_a_readable_time_and_says_when_an_id_is_unknown`, `test_open_lists_what_came_after_activation_and_says_when_there_is_nothing` |
| `HistoryOnlySessionTests` (8) | `reference_survives_the_session_file_disappearing`, `lost_paste_body_is_kept_with_the_placeholder_and_marked_incomplete` | `test_repeated_prompt_and_pastes_keep_distinct_stable_references` |
|  | `a_session_whose_file_still_exists_is_not_touched_by_history_synthesis` | `test_a_builtin_command_the_file_never_held_is_recovered_in_its_own_project_only`, `test_repeated_claude_prompts_keep_legacy_keys_after_transcript_removal` |
|  | `session_once_stored_from_its_file_is_not_duplicated_once_the_file_is_gone` | `test_repeated_claude_prompts_keep_legacy_keys_after_transcript_removal` |
|  | `builtin_command_with_args_missing_from_an_existing_file_is_recovered`, `builtin_command_of_one_repositorys_session_does_not_leak_into_another` | `test_a_builtin_command_the_file_never_held_is_recovered_in_its_own_project_only` |
| `ScopeTests` (3) | `linked_worktree_belongs_to_the_main_worktree` | `test_a_session_of_a_removed_worktree_survives_a_rebuild` |
|  | `session_started_in_a_parent_directory_still_reaches_the_child_it_touched` | `test_a_touched_file_brings_in_its_own_turn_and_no_later_one`, `test_a_cut_short_read_that_has_not_reached_the_touching_turn_is_resumed` |
| `ResolveProjectTakesPathToItsRepositoryRootTests` (3) | `project_naming_a_linked_worktree_resolves_to_the_main_project`, `project_naming_a_subdirectory_resolves_to_the_repository_root` | `test_project_path_is_resolved_to_its_repositorys_main_worktree` |
|  | `project_naming_a_non_project_path_is_refused_not_given_its_own_empty_store` | `test_a_path_outside_any_repository_is_refused_not_given_its_own_empty_store` |
| `RelativeEditPathScopeTests` (1) | `relative_edit_path_does_not_leak_into_whichever_project_the_importer_runs_from` | `test_a_relative_edit_path_is_resolved_in_the_sessions_directory_not_the_importers` |
| `LedgerConsultationTests` (3) | `peer_shaped_message_known_to_the_ledger_is_kit`, `ledger_consultation_never_writes_to_the_ledger_file` | `test_a_message_the_supervision_ledger_knows_is_the_kits_and_the_ledger_is_only_read` |
|  | `peer_shaped_message_unknown_to_the_ledger_stays_inter_agent` | `InjectedTextIsNeverTheOperatorsTests.test_claude` |
| `StartupAndAfterCompactionSliceTests` (9) | `a_label_names_the_text_as_a_record_not_an_instruction` | `test_closing_exchange_is_the_last_operator_message_never_an_injected_one` |
|  | `the_asking_sessions_own_open_message_is_excluded`, `the_asking_sessions_own_closing_exchange_is_excluded` | `test_the_asking_sessions_own_open_message_and_closing_exchange_are_excluded` |
|  | `after_compaction_bound_holds_with_thousands_of_short_messages` | `test_after_compaction_bound_holds_with_hundreds_of_short_messages` |
| `HookEntryTests` (14) | `every_registered_hook_command_is_accepted_and_exits_0`, `a_healthy_precompact_hook_still_delivers_its_constraint_through_the_new_command` | `test_every_registered_command_reaches_the_entry_and_only_precompact_prints` |
|  | `hook_entry_exits_0_on_a_missing_client`, `hook_entry_exits_0_on_an_unreadable_stdin_payload`, `hook_entry_exits_0_on_a_bad_event_name` | `test_a_malformed_call_exits_0_prints_nothing_and_is_logged` |
|  | `hook_creates_no_store_outside_a_harness_repository`, `hook_creates_a_store_when_the_repository_carries_the_harness_profile`, `opencode_plugin_import_creates_no_store_outside_a_harness_repository`, `opencode_plugin_after_compaction_slice_creates_no_store_outside_a_harness_repository`, `opencode_plugin_import_still_creates_a_store_when_the_repository_carries_the_profile`, `claude_slice_after_compaction_creates_no_store_outside_a_harness_repository`, `codex_slice_after_compaction_creates_no_store_outside_a_harness_repository` | `test_only_a_repository_with_the_harness_profile_gets_a_store` |
| `BrokenMemoryPackageHookTests` (2) | `a_hook_call_exits_0_and_logs_when_the_memory_package_cannot_load`, `the_logged_failure_is_counted_recent_and_raises_the_health_advisory` | `test_a_hook_whose_memory_package_cannot_load_exits_0_and_raises_the_health_advisory` |
| `ActivationTimeTests` (3) | `write_flag_is_a_no_op_under_dry_run_even_when_absent` | `test_dry_run_writes_nothing` |
| `ActivatedClientsRecordTests` (5) | `absent_file_answers_no_entries_at_all` | `test_a_client_with_no_record_stays_silent_whatever_the_store_holds` |
|  | `recording_one_client_leaves_the_others_unanswered` | `test_clearing_a_client_records_it_as_explicitly_off_not_absent`, `test_a_client_never_activated_or_turned_off_stays_silent` |
|  | `recording_the_same_client_twice_is_idempotent` | none; see below |
| `SeedActivatedClientsTests` (6) | `an_unregistered_client_seeds_false` | `test_a_client_never_activated_or_turned_off_stays_silent` |
|  | `a_currently_registered_client_seeds_true` | `test_seeding_records_a_registered_client_whose_later_loss_then_warns` |
|  | `dry_run_seeds_nothing` | `test_dry_run_writes_nothing` |
| `OpenCodeEmptyMessageFindingTests` (4) | `a_moved_text_field_is_reported_as_a_finding`, `a_genuinely_typed_message_reports_no_finding`, `a_present_but_genuinely_blank_text_field_reports_no_finding` | `test_only_a_moved_text_field_is_a_finding_not_a_blank_one` |
|  | `the_health_check_counts_an_empty_message_finding_unconditionally` | `test_which_findings_say_that_something_was_lost` |
| `RegisterCodexHomeTests` (2) | `settings_path_follows_codex_home_not_the_real_dollar_home_dot_codex`, `mutate_json_writes_under_codex_home_and_state_then_reports_it_registered` | `test_codex_hooks_are_written_and_read_under_codex_home` |
| `StaleRegistrationTests` (5) | `an_old_form_registration_is_not_reported_enabled`, `a_current_form_registration_is_reported_enabled`, `re_registering_over_an_old_form_upgrades_it_in_place`, `active_clients_names_claude_once_registered` | `test_an_old_form_registration_is_not_enabled_until_it_is_registered_again` |
| `RegisterPostToolUseRetiredTests` (3) | `install_never_registers_posttooluse`, `recall_on_removes_a_kit_owned_posttooluse_left_by_an_earlier_install`, `stop_sessionstart_precompact_stay_registered` | `test_recall_on_drops_the_kits_retired_posttooluse_hook_and_keeps_a_foreign_one` |
| `SearchOutputTests` (3) | `search_output_shows_the_reference_and_a_readable_time` | `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message` |
|  | `session_output_shows_a_readable_time` | `test_session_shows_a_readable_time_and_says_when_an_id_is_unknown` |
|  | `open_output_shows_a_readable_time` | `test_open_lists_what_came_after_activation_and_says_when_there_is_nothing` |
| `CommandOutputTests` (4) | `show_does_not_print_a_python_dict_repr` | `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message` |
|  | `bare_recall_exits_2_not_1`, `negative_context_is_refused` | `test_usage_errors_are_refused` |
|  | `session_with_an_unknown_id_says_so` | `test_session_shows_a_readable_time_and_says_when_an_id_is_unknown` |
| `BareOperatorQueryTests` (1) | `bare_operator_flag_before_the_query_is_accepted` | `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message` |
| `VerificationFourFixtureMatrixClaudeTests` (1) | `no_injected_class_or_envelope_kind_is_ever_stored_as_operator` | `InjectedTextIsNeverTheOperatorsTests.test_claude` |
| `VerificationFourFixtureMatrixCodexTests` (1) | `no_injected_class_or_envelope_kind_is_ever_stored_as_operator` | `InjectedTextIsNeverTheOperatorsTests.test_codex` |
| `VerificationFourFixtureMatrixOpenCodeTests` (1) | `non_user_rows_make_no_message_and_envelope_kinds_are_never_operator` | `InjectedTextIsNeverTheOperatorsTests.test_opencode` |
| `VerificationFourClosingSentencesTests` (4) | `pre_activation_session_with_prompt_history_yields_typed_operator_and_other_unknown` | `test_before_activation_the_prompt_history_tells_typed_from_headless` |
|  | `pasted_prompt_stored_by_the_client_as_a_placeholder_is_the_operators` | `test_repeated_prompt_and_pastes_keep_distinct_stable_references` |
|  | `headless_prompt_after_activation_is_unknown`, `headless_command_with_arguments_is_unknown` | `test_after_activation_a_headless_prompt_or_command_is_unknown_and_never_open` |
| `ReconcileStateTests` (5) | `nothing_flag_stores_nothing_durable_with_no_destination`, `to_flag_stores_reconciled_with_its_destination` | `test_nothing_and_to_store_their_own_state` |
|  | `neither_flag_is_refused`, `both_flags_together_are_refused`, `a_refused_reference_in_a_multi_ref_call_changes_nothing` | `test_a_refused_call_changes_nothing` |
| `FirstImportProgressTests` (3) | `a_bare_import_reports_progress_and_a_no_op_rerun_stays_silent`, `a_hook_entry_never_prints_progress`, `slice_startup_never_prints_progress_either` | `test_only_an_import_by_hand_with_something_to_read_reports_progress` |
| `AfterCompactionSliceSelfImportsTests` (1) | `a_never_imported_message_still_appears_in_the_after_compaction_text` | `test_the_command_imports_the_session_itself_and_records_what_it_delivered` |
| `AfterCompactionDeliveryRecordTests` (2) | `a_delivery_is_recorded_with_bytes_and_the_compaction_it_answers`, `status_shows_the_delivery_count` | `test_the_command_imports_the_session_itself_and_records_what_it_delivered` |
| `AfterCompactionCarriesTheWorkTests` (20) | `a_session_with_nothing_at_all_still_gets_no_text` | `test_one_operator_message_keeps_the_prompts_of_unknown_origin_out` |
| `HookBudgetOnALargeFirstReadTests` (2) | `an_already_expired_deadline_stops_at_a_line_boundary_and_resumes` | `test_an_expired_deadline_stops_at_a_line_boundary_and_resumes` |
|  | `import_project_marks_the_catalog_partial_and_status_incomplete_then_clears_it` | `test_a_hook_out_of_time_says_its_text_is_incomplete_and_the_next_one_finishes` |
| `ForgetThenImportTests` (2) | `forget_then_import_matches_a_first_import`, `forget_removes_the_databases_own_side_files_too` | `test_forget_leaves_no_file_behind_and_the_next_import_is_a_first_import` |
| `LayoutVersionMigrationTests` (3) | `slice_startup_refuses_instead_of_a_silent_null` | `test_plain_commands_refuse_with_one_line_never_a_database_error` |
|  | `rebuild_migrates_and_keeps_the_reconciliation_state` | `test_rebuild_derives_every_record_again_and_keeps_the_reconciliation_state` |
| `RebuildOnACurrentLayoutStoreTests` (1) | `rebuild_on_an_up_to_date_store_still_re_derives_and_keeps_reconciliation` | `test_rebuild_derives_every_record_again_and_keeps_the_reconciliation_state` |
| `LayoutMigrationV2ToV3Tests` (3) | `a_second_v2_checkpoint_row_gets_a_distinct_synthetic_turn_id` | `test_v2_store_opens_without_rebuild_and_keeps_every_row` |
|  | `explicit_rebuild_on_a_v2_store_still_works` | `test_explicit_rebuild_of_an_older_store_gives_the_current_layout` |
| `SessionsNameColumnIsAdditiveAtTheSameLayoutVersionTests` (3) | `explicit_rebuild_on_a_pre_name_store_still_works` | `test_explicit_rebuild_of_an_older_store_gives_the_current_layout` |
| `HistoricalBelongingSurvivesARemovedWorktreeTests` (1) | `rebuild_after_the_worktree_is_removed_keeps_the_session_stored` | `test_a_session_of_a_removed_worktree_survives_a_rebuild` |
| `HistoricalBelongingFallbackDoesNotMisattributeTests` (2) | `f1_a_touch_only_complete_status_does_not_grant_later_unrelated_turns` | `test_a_touched_file_brings_in_its_own_turn_and_no_later_one` |
|  | `f2_a_cut_short_partial_status_does_not_grant_an_unrelated_session` | `test_a_cut_short_read_of_an_unrelated_session_never_makes_it_belong` |
| `OwnBelongsBackfillForExistingCatalogRowsTests` (1) | `an_unchanged_row_with_own_belongs_null_is_backfilled_and_then_protects_a_rebuild` | `test_a_session_of_a_removed_worktree_survives_a_rebuild` |
| `TouchOnlySessionSurvivesRebuildAfterItsFileIsGoneTests` (1) | `a_touch_only_sessions_turn_answer_survives_a_rebuild_after_its_file_is_gone` | `test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone` |
| `TouchOnlySessionsReconciledMessageSurvivesRebuildAfterItsFileIsGoneTests` (1) | `a_touch_only_sessions_reconciled_message_survives_a_rebuild_after_its_file_is_gone` | `test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone` |
| `RebuildTrustsTheFreshPassForASessionItJustReadTests` (1) | `a_rebuild_drops_a_stale_id_duplicate_and_a_wrongly_extracted_row_for_a_session_it_just_read` | `test_a_session_the_rebuild_just_read_loses_what_an_older_reader_wrote` |
| `RebuildDoesNotDropAMissingSegmentOfAMultiFileSessionTests` (1) | `a_rebuild_keeps_a_missing_segments_question_and_answer_while_the_other_segment_stays_fresh` | `test_a_missing_segments_question_and_answer_stay_while_the_other_segment_is_read_again` |
| `RebuildDropsStaleRowsOfASessionCodexLaterCompressedTests` (1) | `a_rebuild_drops_a_stale_duplicate_once_the_rollout_is_compressed` | `test_a_rollout_compressed_in_place_is_still_the_same_file` |
| `RebuildKeepsAWorktreeSessionOnceItsRolloutIsLaterCompressedTests` (2) | `a_rebuild_keeps_the_session_once_its_worktree_is_gone_and_its_rollout_compressed`, `both_files_present_at_once_does_not_drop_the_session_either` | `test_a_removed_worktrees_session_stays_once_its_rollout_is_compressed` |
| `StableReferenceAcrossRebuildTests` (2) | `a_messages_reference_is_unaffected_by_a_later_prompt_history_rotation` | `test_rebuild_after_the_live_history_rotates_the_entry_away_keeps_origin_and_reference` |
| `ParentRepositoryIncompleteReadIsNotPermanentlyUnrelatedTests` (1) | `an_incomplete_first_read_that_misses_the_touching_turn_is_resumed_not_unrelated` | `test_a_cut_short_read_that_has_not_reached_the_touching_turn_is_resumed` |
| `StoreOnlyRecordsSurviveRebuildTests` (4) | `a_turns_final_answer_files_and_commands_survive`, `a_compactions_own_sizes_survive`, `a_checkpoints_own_hand_off_text_survives`, `an_after_compaction_delivery_survives_even_though_the_importer_never_writes_it` | `test_what_only_the_store_holds_survives_once_the_file_is_gone` |

One removed test exposed nothing a user can meet. `recording_the_same_client_twice_is_idempotent`
checked that recording a client that is already on does not write the record file again. Writing it
again would store the same content.

The classes not listed are kept as they were: TypedCommand, AbsoluteUnparsable, RecallStatus,
HistoryOnlyProjectResolutionCache (20 sessions in place of 300), Accounting, the OpenCode
write-ahead file, the single OpenCode connection, ClaudeWorkerCompaction, KilledImport,
ConcurrentMigration, Surrogate and MovedSession.

| Failure | Removed or merged | Test that exposes it now |
|---|---|---|
| **`StartupHealthTests` (41)** | | |
| A warning, or a file created, where nothing is wrong | `no_hook_log_is_silent_and_creates_nothing`, `no_catalog_is_silent_and_creates_nothing`, `silent_by_default`, `silent_with_no_activation_at_all`, `opencode_never_seen_in_this_project_is_silent` | `test_silent_and_creates_nothing_by_default` |
| An old or undated hook failure counted, or a recent one missed | `a_fresh_failure_counts_an_old_one_does_not`, `a_pre_existing_line_with_no_timestamp_is_never_counted_but_stays_readable` | `test_only_a_recent_hook_failure_counts` |
| A recent hook failure reported without the command that explains it | `startup_health_names_recall_status_for_a_recent_failure` | `test_a_hook_whose_memory_package_cannot_load_exits_0_and_raises_the_health_advisory` |
| An unreadable log read as zero failures, or hiding another warning | `an_unreadable_hook_log_raises_not_a_silent_zero`, `an_unreadable_hook_log_becomes_one_advisory_line`, `a_failing_condition_never_discards_a_warning_another_condition_already_found` | `test_an_unreadable_hook_log_is_reported_beside_what_another_check_found` |
| The wrong kind, age or detail of finding counted | `a_recent_unfamiliar_record_type_counts`, `an_old_unfamiliar_record_type_outside_the_window_does_not_count`, `vanished_before_read_is_benign_and_never_counts`, `a_genuinely_unreadable_file_counts`, `unparsable_line_with_no_resolvable_file_state_stays_silent` | `test_which_findings_say_that_something_was_lost` |
| Scattered bad lines counted as a loss | `scattered_unparsable_lines_among_many_messages_never_counts`, `scattered_unparsable_lines_tied_with_its_own_message_count_still_stays_silent` | `test_scattered_unparsable_lines_stay_silent_even_as_many_as_the_messages` |
| A file with no message counted more than once, or while its messages may be elsewhere | `many_unparsable_lines_in_a_file_with_zero_messages_counts_once`, `unparsable_line_where_every_known_scan_was_unrelated_stays_silent`, `unparsable_line_where_the_only_scan_is_still_partial_stays_silent` | `test_a_file_that_gave_no_message_counts_once_and_only_when_that_is_certain` |
| A pretty-printed session lost without a warning | `unparsable_line_real_pretty_printed_claude_session_produces_the_advisory` | `test_a_pretty_printed_session_stores_no_message_and_raises_the_advisory` |
| Another project's older store migrated by a health check | `a_flagged_files_complete_row_in_an_older_layout_project_never_migrates_or_raises` | `test_another_projects_older_store_is_never_opened_for_migration` |
| A lost registration not reported | `claude_partially_registered_then_wiped_warns`, `claude_old_form_registration_warns_the_same_as_missing`, `claude_total_loss_settings_rewritten_without_hooks_warns`, `claude_total_loss_settings_file_deleted_warns`, `codex_partially_registered_then_wiped_warns`, `codex_hooks_file_deleted_after_activation_warns` | `test_an_activated_registration_that_is_partial_old_or_gone_is_a_loss` |
| A client never activated, or turned off, reported as lost | `claude_never_activated_at_all_is_silent`, `codex_never_named_activated_is_silent`, `recall_off_opencode_with_claude_and_codex_still_on_stays_silent_forever`, `a_never_activated_codex_with_imported_sessions_stays_silent` | `test_a_client_never_activated_or_turned_off_stays_silent`, `test_silent_and_creates_nothing_by_default` |
| A client with no activation record reported as lost | `opencode_with_store_rows_but_no_record_entry_stays_silent`, `a_pre_seeding_legacy_install_stays_silent_about_an_unrecorded_client` | `test_a_client_with_no_record_stays_silent_whatever_the_store_holds` |
| A registration lost after it was recorded from the settings not reported | `seeding_closes_the_gap_once_a_write_capable_path_runs` | `test_seeding_records_a_registered_client_whose_later_loss_then_warns` |
| Health missing without a store, or with an empty one | `startup_slice_carries_health_even_with_no_store_for_this_project`, `startup_slice_carries_health_even_when_the_startup_text_itself_is_empty` | `test_startup_slice_carries_health_without_a_store_and_with_an_empty_one` |
| **`LegacyWorktreeStoreConsolidationCollisionTests` (24)** | | |
| A worktree's own store missed by a search across projects | `global_search_finds_legacy_worktree_before_any_local_search` | `test_global_search_finds_a_worktree_store_before_any_local_search` |
| Two messages with one reference, one of them lost | `recall_show_preserves_both_messages_states_and_syncs_search` | `test_the_commands_show_and_find_both_messages_that_share_a_reference` |
| A stale search row left under the shared reference | `retry_repairs_stale_search_reference_from_interrupted_prior_run` | `test_a_search_row_left_under_the_shared_reference_is_repaired` |
| A missing search row not written again | `missing_legacy_search_row_is_recreated_on_consolidation` | `test_a_missing_search_row_is_written_again` |
| The operator's message kept with an unknown origin | `same_identity_unknown_in_main_promotes_to_disambiguated_operator_on_collision` | `test_a_message_the_main_store_held_as_unknown_becomes_the_operators` |
| The same text typed twice stored once | `repeated_same_text_hist_and_transcript_messages_apart_in_time_both_survive`, `repeated_same_text_hist_reconciled_and_open_within_three_seconds_both_survive` | `test_the_same_text_typed_twice_stays_two_messages` |
| A failed copy that loses the worktree's store | `rollback_preserves_legacy_db_on_failure` | `test_a_failed_copy_leaves_the_worktree_store_intact` |
| A failed retirement that changes one database and not the other | `catalog_retirement_failure_rolls_back_both_dbs_and_retry_succeeds` | `test_a_failed_retirement_rolls_back_both_databases` |
| A failed commit that no retry completes | `recovery_after_catalog_commit_failure_completes_cleanly` | `test_a_failed_catalog_commit_is_completed_by_the_next_command` |
| An agy match lost or left on the old reference | `retry_after_catalog_failure_syncs_agy_bound_matches_before_retiring` | `test_an_agy_match_follows_its_message_to_the_new_reference_even_after_a_failure` |
| Two agy match times mixed up | `legacy_agy_loose_matches_preserve_both_timestamps_across_consolidation_and_retry` | `test_agy_match_times_of_two_messages_stay_apart_even_after_a_failure` |
| An interrupted rebuild that loses messages or states | `interrupted_rebuild_legacy_store_preserves_messages_and_states`, `interrupted_rebuild_in_main_store_preserves_both_messages_and_states` | `test_a_rebuild_interrupted_in_either_store_loses_no_message_state_or_answer` |
| A partial answer kept instead of the complete one | `completed_worktree_turn_fills_incomplete_main_turn_across_rebuild`, `interrupted_rebuild_with_incomplete_live_turn_recovers_saved_answer`, `partial_nonempty_final_answer_is_replaced_by_complete_saved_answer_across_rebuild` | `test_the_complete_answer_replaces_a_missing_or_partial_one_wherever_it_was_saved` |
| An empty message left without its saved text | `interrupted_rebuild_in_main_restores_empty_live_message_text_metadata_and_search` | `test_an_empty_live_message_gets_its_saved_text_turn_and_state_back` |
| An interrupted rebuild that the next command does not finish | `standalone_interrupted_rebuild_recovers_saved_answer_via_rebuild_and_status` | `test_the_next_rebuild_finishes_an_interrupted_one_with_or_without_a_status_first` |
| A valid hand-off lost, or given another one's token count | `valid_handoff_survives_consolidation_and_rebuild`, `consolidation_does_not_copy_context_tokens_from_incomplete_checkpoint_stub` | `test_a_valid_handoff_replaces_an_incomplete_one_and_takes_nothing_from_it` |
| A hand-off that only the session file holds not read by a rebuild | `rebuild_imports_transcript_handoff` | `test_what_only_the_store_holds_survives_once_the_file_is_gone` |
| An agy hand-off lost by a rebuild | `agy_rebuild_preserves_manual_and_historical_handoffs` | `test_an_agy_handoff_survives_a_rebuild_whether_written_by_hand_or_asked_for` |
| The after-compaction text delivered twice to agy | `consolidation_merges_recovered_after_compaction_delivery_preventing_agy_redelivery` | `test_a_recovered_delivery_record_keeps_agy_from_getting_the_text_twice` |

### Why `OriginRuleTests` keeps one test of five

The removed four called the rule directly, with one combination of its inputs at a time. Every branch
of the rule is now exposed through a client's own import: see defects `17`, `99` and `101` to `105`.

### Injected defects

Each patch in `B-defects/` starts with the command that was run and the tests that failed; from 40 on
it also names each failing case, because those runs used `unittest`, which goes on to the next case.
Every patch was undone after its run. Every test that replaces two or more originals has at least one,
and in the protected categories every merged case has one that makes it fail. Of
the seven tests that each replace one original under a new name, the integration review gave four a
defect that both the original and the new test catch:
`test_a_path_outside_any_repository_is_refused_not_given_its_own_empty_store`,
`InjectedTextIsNeverTheOperatorsTests.test_opencode`,
`test_another_projects_older_store_is_never_opened_for_migration` and
`test_global_search_finds_a_worktree_store_before_any_local_search`. Three have none:
`test_one_operator_message_keeps_the_prompts_of_unknown_origin_out`,
`test_an_expired_deadline_stops_at_a_line_boundary_and_resumes` and
`test_a_pretty_printed_session_stores_no_message_and_raises_the_advisory`.

Three tests first missed a defect and were corrected:

- `88-migration-without-a-write-lock`: the five processes did not always overlap. They now open the
  store while a writer holds it, so the missing lock fails whatever the machine's speed.
- `60-no-profile-check-anywhere`: the store left by the first failing case made the later ones fail
  too, so they proved nothing. Each case now starts without a store.
- `99`, `105`, `106`: `test_started_after_activation_uses_the_sessions_true_first_message_not_the_batch`
  passed under all three, and so did its original. The original gave the activation time in the wrong
  unit, in a kind of session where that time is never consulted. The test now uses a session where it
  is, and adds a session that started after activation, whose message must be the operator's.

The built-in command test had lost one case of a test merged into it, a draft typed and never sent.
It is back, and `96` proves it.

Some mechanisms are guarded twice in the product, so one change alone is harmless. `57` removes both
guards of a moved session, and `107` both guards against storing a prompt from the history when the
session file already holds it. Leaving the old tables in place (`87`) does not harm the rebuild of an older
store, because the migration has already brought them up to date; `95` covers that merge.

| Patch | Tests that failed |
|---|---|
| `01-separator-counted-as-one-byte.patch` | `test_after_compaction_bound_holds_with_hundreds_of_short_messages` |
| `02-asking-session-not-excluded.patch` | `test_the_asking_sessions_own_open_message_and_closing_exchange_are_excluded` |
| `03-forget-keeps-catalog-rows.patch` | `test_forget_leaves_no_file_behind_and_the_next_import_is_a_first_import` |
| `04-forget-leaves-side-files.patch` | `test_forget_leaves_no_file_behind_and_the_next_import_is_a_first_import` |
| `05-activation-time-rewritten.patch` | `test_a_second_write_flag_call_keeps_the_first_activation_time` |
| `06-merged-message-keeps-shared-reference.patch` | `test_a_message_the_main_store_held_as_unknown_becomes_the_operators`, `test_a_missing_search_row_is_written_again`, `test_a_rebuild_interrupted_in_either_store_loses_no_message_state_or_answer`, `test_a_search_row_left_under_the_shared_reference_is_repaired`, `test_agy_match_times_of_two_messages_stay_apart_even_after_a_failure`, `test_an_agy_match_follows_its_message_to_the_new_reference_even_after_a_failure`, `test_the_commands_show_and_find_both_messages_that_share_a_reference`, `test_the_same_text_typed_twice_stays_two_messages` |
| `07-partial-answer-not-replaced.patch` | `test_the_complete_answer_replaces_a_missing_or_partial_one_wherever_it_was_saved` |
| `08-store-retired-before-commit.patch` | `test_a_failed_catalog_commit_is_completed_by_the_next_command` |
| `09-no-belonging-backfill.patch` | `test_a_session_of_a_removed_worktree_survives_a_rebuild` |
| `10-v2-checkpoints-share-a-turn-id.patch` | `test_v2_store_opens_without_rebuild_and_keeps_every_row` |
| `11-startup-hides-timeout.patch` | `test_the_slices_out_of_time_answer_from_what_the_store_holds` |
| `12-old-form-registration-accepted.patch` | `test_an_activated_registration_that_is_partial_old_or_gone_is_a_loss`, `test_an_old_form_registration_is_not_enabled_until_it_is_registered_again` |
| `13-adjacent-lines-ignored.patch` | `test_the_verdict_does_not_depend_on_whether_the_file_was_imported_one_turn_at_a_time`, `test_two_adjacent_unparsable_lines_count_even_outnumbered_by_many_messages` |
| `14-hook-log-age-ignored.patch` | `test_only_a_recent_hook_failure_counts` |
| `15-rebuild-drops-store-only-records.patch` | `test_a_missing_segments_question_and_answer_stay_while_the_other_segment_is_read_again`, `test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone`, `test_what_only_the_store_holds_survives_once_the_file_is_gone` |
| `16-builtin-command-reaches-every-project.patch` | `test_a_builtin_command_the_file_never_held_is_recovered_in_its_own_project_only`, `test_session_known_only_through_history_is_imported` |
| `17-headless-counts-as-operator.patch` | `test_after_activation_a_headless_prompt_or_command_is_unknown_and_never_open`, `test_before_activation_the_prompt_history_tells_typed_from_headless`, `test_origin_classes_and_an_unchanged_file_is_not_read_again` |
| `18-store-without-profile.patch` | `test_only_a_repository_with_the_harness_profile_gets_a_store` |
| `19-project-path-literal.patch` | `test_a_session_of_a_removed_worktree_survives_a_rebuild`, `test_a_session_whose_subdirectory_becomes_its_own_repo_is_not_restored_by_a_rebuild`, `test_two_repositories_stay_separate_and_all_projects_sees_both` |
| `20-default-one-second-budget-exhausted.patch` | `test_the_verdict_does_not_depend_on_whether_the_file_was_imported_one_turn_at_a_time` |
| `21-hook-hides-timeout.patch` | `test_a_hook_out_of_time_says_its_text_is_incomplete_and_the_next_one_finishes` |
| `22-delivery-without-size.patch` | `test_the_command_imports_the_session_itself_and_records_what_it_delivered` |
| `23-session-belongs-by-literal-path.patch` | `test_a_session_of_a_removed_worktree_survives_a_rebuild`, `test_a_session_whose_subdirectory_becomes_its_own_repo_is_not_restored_by_a_rebuild`, `test_a_removed_worktrees_session_stays_once_its_rollout_is_compressed` (2 cases) |
| `24-startup-text-not-labelled-a-record.patch` | `test_closing_exchange_is_the_last_operator_message_never_an_injected_one` |
| `25-dry-run-writes.patch` | `test_dry_run_writes_nothing` |
| `26-empty-messages-not-a-loss.patch` | `test_which_findings_say_that_something_was_lost` |
| `27-stub-tokens-given-to-the-valid-handoff.patch` | `test_a_valid_handoff_replaces_an_incomplete_one_and_takes_nothing_from_it` |
| `28-reconcile-accepts-both.patch` | `test_a_refused_call_changes_nothing` |
| `29-hook-log-line-without-time.patch` | `test_a_hook_whose_memory_package_cannot_load_exits_0_and_raises_the_health_advisory` |
| `30-project-option-not-resolved.patch` | `test_project_path_is_resolved_to_its_repositorys_main_worktree` |
| `31-hook-import-reports-progress.patch` | `test_only_an_import_by_hand_with_something_to_read_reports_progress` |
| `32-reference-not-kept-across-rebuild.patch` | `test_a_reconciled_messages_reference_survives_its_session_files_deletion`, `test_rebuild_after_the_live_history_rotates_the_entry_away_keeps_origin_and_reference`, `test_rebuild_derives_every_record_again_and_keeps_the_reconciliation_state` |
| `33-ledger-opened-for-writing.patch` | `test_a_message_the_supervision_ledger_knows_is_the_kits_and_the_ledger_is_only_read` |
| `34-retired-event-left-registered.patch` | `test_recall_on_drops_the_kits_retired_posttooluse_hook_and_keeps_a_foreign_one` |
| `35-foreign-hook-removed.patch` | `test_recall_on_drops_the_kits_retired_posttooluse_hook_and_keeps_a_foreign_one` |
| `36-older-layout-not-refused.patch` | `test_plain_commands_refuse_with_one_line_never_a_database_error` |
| `37-recovered-delivery-size-dropped.patch` | `test_a_recovered_delivery_record_keeps_agy_from_getting_the_text_twice` |
| `38-unreadable-log-is-zero.patch` | `test_an_unreadable_hook_log_is_reported_beside_what_another_check_found` |
| `39-handoffs-not-restored-or-read.patch` | `test_an_agy_handoff_survives_a_rebuild_whether_written_by_hand_or_asked_for`, `test_what_only_the_store_holds_survives_once_the_file_is_gone` |
| `40-hook-without-client-or-event-exits-2.patch` | `test_a_malformed_call_exits_0_prints_nothing_and_is_logged` (2 cases) |
| `41-unreadable-hook-input-raises.patch` | `test_a_malformed_call_exits_0_prints_nothing_and_is_logged` |
| `42-unknown-hook-event-exits-2.patch` | `test_a_malformed_call_exits_0_prints_nothing_and_is_logged` |
| `43-hook-failure-not-logged.patch` | `test_a_malformed_call_exits_0_prints_nothing_and_is_logged` (3 cases) |
| `44-times-printed-as-epoch-seconds.patch` | `test_open_lists_what_came_after_activation_and_says_when_there_is_nothing`, `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message`, `test_session_shows_a_readable_time_and_says_when_an_id_is_unknown` |
| `45-search-prints-no-reference.patch` | `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message` |
| `46-empty-answers-print-nothing.patch` | `test_open_lists_what_came_after_activation_and_says_when_there_is_nothing` |
| `47-negative-context-accepted.patch` | `test_usage_errors_are_refused` |
| `48-leading-flag-not-a-search.patch` | `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message` |
| `49-file-without-messages-not-counted.patch` | `test_a_file_that_gave_no_message_counts_once_and_only_when_that_is_certain` |
| `50-file-without-messages-counted-per-line.patch` | `test_a_file_that_gave_no_message_counts_once_and_only_when_that_is_certain` |
| `51-file-of-another-project-counted.patch` | `test_a_file_that_gave_no_message_counts_once_and_only_when_that_is_certain` |
| `52-unfinished-file-counted.patch` | `test_a_file_that_gave_no_message_counts_once_and_only_when_that_is_certain` |
| `53-relative-edit-path-in-importers-directory.patch` | `test_a_relative_edit_path_is_resolved_in_the_sessions_directory_not_the_importers` |
| `54-read-session-counts-as-belonging.patch` | `test_a_touched_file_brings_in_its_own_turn_and_no_later_one` |
| `55-unfinished-session-counts-as-belonging.patch` | `test_a_cut_short_read_of_an_unrelated_session_never_makes_it_belong`, `test_a_session_of_a_removed_worktree_survives_a_rebuild`, `test_a_removed_worktrees_session_stays_once_its_rollout_is_compressed` (2 cases) |
| `56-unfinished-read-marked-unrelated.patch` | `test_a_cut_short_read_of_an_unrelated_session_never_makes_it_belong`, `test_a_cut_short_read_that_has_not_reached_the_touching_turn_is_resumed` |
| `57-moved-session-restored.patch` | `test_a_session_whose_subdirectory_becomes_its_own_repo_is_not_restored_by_a_rebuild` |
| `58-own-open-message-shown.patch` | `test_the_asking_sessions_own_open_message_and_closing_exchange_are_excluded` |
| `59-own-closing-exchange-shown.patch` | `test_the_asking_sessions_own_open_message_and_closing_exchange_are_excluded` |
| `60-no-profile-check-anywhere.patch` | `test_only_a_repository_with_the_harness_profile_gets_a_store` (5 cases) |
| `61-profile-never-enough.patch` | `test_only_a_repository_with_the_harness_profile_gets_a_store` (2 cases) |
| `62-no-stored-record-restored.patch` | `test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone`, `test_a_missing_segments_question_and_answer_stay_while_the_other_segment_is_read_again`, `test_what_only_the_store_holds_survives_once_the_file_is_gone` (6 cases) |
| `63-only-turns-not-restored.patch` | `test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone`, `test_the_complete_answer_replaces_a_missing_or_partial_one_wherever_it_was_saved` (5 cases), `test_a_missing_segments_question_and_answer_stay_while_the_other_segment_is_read_again`, `test_what_only_the_store_holds_survives_once_the_file_is_gone` (2 cases) |
| `64-only-messages-not-restored.patch` | `test_an_empty_live_message_gets_its_saved_text_turn_and_state_back`, `test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone`, `test_a_missing_segments_question_and_answer_stay_while_the_other_segment_is_read_again`, `test_what_only_the_store_holds_survives_once_the_file_is_gone` |
| `65-stale-rows-restored-beside-fresh-ones.patch` | `test_a_rollout_compressed_in_place_is_still_the_same_file`, `test_a_session_the_rebuild_just_read_loses_what_an_older_reader_wrote` |
| `66-compressed-file-counted-as-missing.patch` | `test_a_rollout_compressed_in_place_is_still_the_same_file` |
| `67-rebuild-skips-handoffs-in-the-file.patch` | `test_what_only_the_store_holds_survives_once_the_file_is_gone` |
| `68-second-agy-handoff-dropped.patch` | `test_an_agy_handoff_survives_a_rebuild_whether_written_by_hand_or_asked_for` |
| `69-history-duplicates-stored-messages.patch` | `test_repeated_claude_prompts_keep_legacy_keys_after_transcript_removal` |
| `70-states-not-kept-across-rebuild.patch` | `test_rebuild_derives_every_record_again_and_keeps_the_reconciliation_state` (2 cases), `test_rebuild_after_the_live_history_rotates_the_entry_away_keeps_origin_and_reference` (2 cases) |
| `71-worktree-turns-not-copied.patch` | `test_the_complete_answer_replaces_a_missing_or_partial_one_wherever_it_was_saved` (6 cases) |
| `72-recovery-rows-ignored.patch` | `test_the_next_rebuild_finishes_an_interrupted_one_with_or_without_a_status_first`, `test_a_rebuild_interrupted_in_either_store_loses_no_message_state_or_answer` (2 cases), `test_a_recovered_delivery_record_keeps_agy_from_getting_the_text_twice`, `test_an_empty_live_message_gets_its_saved_text_turn_and_state_back` (2 cases), `test_the_complete_answer_replaces_a_missing_or_partial_one_wherever_it_was_saved` (6 cases) |
| `73-main-recovery-rows-not-restored.patch` | `test_the_next_rebuild_finishes_an_interrupted_one_with_or_without_a_status_first`, `test_a_rebuild_interrupted_in_either_store_loses_no_message_state_or_answer`, `test_an_empty_live_message_gets_its_saved_text_turn_and_state_back` (2 cases), `test_the_complete_answer_replaces_a_missing_or_partial_one_wherever_it_was_saved` (4 cases) |
| `74-same-text-close-in-time-dropped.patch` | `test_the_same_text_typed_twice_stays_two_messages` |
| `75-same-text-far-in-time-dropped.patch` | `test_the_same_text_typed_twice_stays_two_messages` |
| `76-incomplete-handoff-kept.patch` | `test_a_valid_handoff_replaces_an_incomplete_one_and_takes_nothing_from_it` (2 cases) |
| `77-worktree-store-deleted-first.patch` | `test_a_failed_catalog_commit_is_completed_by_the_next_command`, `test_a_failed_copy_leaves_the_worktree_store_intact`, `test_a_failed_retirement_rolls_back_both_databases`, `test_agy_match_times_of_two_messages_stay_apart_even_after_a_failure`, `test_an_agy_match_follows_its_message_to_the_new_reference_even_after_a_failure` |
| `78-failed-target-write-kept.patch` | `test_a_failed_retirement_rolls_back_both_databases` |
| `79-failed-catalog-write-kept.patch` | `test_a_failed_catalog_commit_is_completed_by_the_next_command`, `test_a_failed_retirement_rolls_back_both_databases`, `test_agy_match_times_of_two_messages_stay_apart_even_after_a_failure` |
| `80-agy-bound-match-not-updated.patch` | `test_an_agy_match_follows_its_message_to_the_new_reference_even_after_a_failure` |
| `81-agy-loose-match-not-updated.patch` | `test_agy_match_times_of_two_messages_stay_apart_even_after_a_failure` |
| `82-empty-message-text-not-recovered.patch` | `test_an_empty_live_message_gets_its_saved_text_turn_and_state_back` (2 cases) |
| `83-status-drops-recovery-rows.patch` | `test_the_next_rebuild_finishes_an_interrupted_one_with_or_without_a_status_first` |
| `84-older-layout-opened.patch` | `test_plain_commands_refuse_with_one_line_never_a_database_error` (6 cases) |
| `85-startup-hides-older-layout.patch` | `test_plain_commands_refuse_with_one_line_never_a_database_error` |
| `86-v2-checkpoint-row-lost.patch` | `test_v2_store_opens_without_rebuild_and_keeps_every_row` |
| `87-rebuild-keeps-the-old-tables.patch` | `test_rebuild_derives_every_record_again_and_keeps_the_reconciliation_state` (2 cases) |
| `88-migration-without-a-write-lock.patch` | `test_several_real_processes_opening_one_v2_store_at_once_all_succeed` |
| `89-import-not-one-transaction.patch` | `test_a_failure_partway_through_leaves_nothing_of_the_session_written_at_all` |
| `90-client-record-dry-run-writes.patch` | `test_dry_run_writes_nothing` |
| `91-client-seed-dry-run-writes.patch` | `test_dry_run_writes_nothing` |
| `92-bare-recall-is-a-search.patch` | `test_usage_errors_are_refused` |
| `93-unknown-session-says-nothing.patch` | `test_session_shows_a_readable_time_and_says_when_an_id_is_unknown` |
| `94-message-printed-as-a-dictionary.patch` | `test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message` |
| `95-rebuild-expects-the-newest-columns.patch` | `test_explicit_rebuild_of_an_older_store_gives_the_current_layout` (2 cases) |
| `96-unsent-draft-recovered-beside-the-file.patch` | `test_a_builtin_command_the_file_never_held_is_recovered_in_its_own_project_only` |
| `97-lost-paste-not-recovered.patch` | `test_repeated_prompt_and_pastes_keep_distinct_stable_references` |
| `98-reference-changes-once-the-file-is-gone.patch` | `test_repeated_prompt_and_pastes_keep_distinct_stable_references` |
| `99-no-operator-without-a-complete-history.patch` | `test_started_after_activation_uses_the_sessions_true_first_message_not_the_batch` |
| `100-recording-one-client-answers-for-the-others.patch` | `test_clearing_a_client_records_it_as_explicitly_off_not_absent`, `test_a_client_never_activated_or_turned_off_stays_silent` |
| `101-agent-message-counts-as-operator.patch` | `test_claude` |
| `102-injected-text-counts-as-operator.patch` | `test_origin_classes_and_an_unchanged_file_is_not_read_again`, `test_codex` |
| `103-typed-mark-ignored.patch` | `test_origin_classes_and_an_unchanged_file_is_not_read_again` |
| `104-prompt-history-match-ignored.patch` | `test_before_activation_the_prompt_history_tells_typed_from_headless`, `test_rebuild_after_the_live_history_rotates_the_entry_away_keeps_origin_and_reference` |
| `105-every-message-operator-without-a-history.patch` | `test_rebuild_after_the_live_history_rotates_the_entry_away_keeps_origin_and_reference`, `test_started_after_activation_uses_the_sessions_true_first_message_not_the_batch` |
| `106-session-start-taken-from-the-batch.patch` | `test_started_after_activation_uses_the_sessions_true_first_message_not_the_batch` |
| `107-history-repeats-what-the-file-holds.patch` | `test_a_builtin_command_the_file_never_held_is_recovered_in_its_own_project_only`, `test_repeated_claude_prompts_keep_legacy_keys_after_transcript_removal` |
| `108-touched-files-ignored.patch` | `test_a_cut_short_read_that_has_not_reached_the_touching_turn_is_resumed`, `test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone`, `test_a_touched_file_brings_in_its_own_turn_and_no_later_one` |
| `109-client-without-a-record-counted-as-lost.patch` | `test_a_client_with_no_record_stays_silent_whatever_the_store_holds`, `test_silent_and_creates_nothing_by_default` |
| `110-codex-home-ignored.patch` | `test_codex_hooks_are_written_and_read_under_codex_home` |
| `111-seeding-never-records-a-registered-client.patch` | `test_seeding_records_a_registered_client_whose_later_loss_then_warns` |
| `112-precompact-prints-nothing.patch` | `test_every_registered_command_reaches_the_entry_and_only_precompact_prints` |
| `113-scattered-lines-counted.patch` | `test_scattered_unparsable_lines_stay_silent_even_as_many_as_the_messages` |
| `114-nothing-durable-stored-as-reconciled.patch` | `test_nothing_and_to_store_their_own_state` |
| `115-health-dropped-without-startup-text.patch` | `test_startup_slice_carries_health_without_a_store_and_with_an_empty_one` |
| `116-blank-message-counted-as-moved.patch` | `test_only_a_moved_text_field_is_a_finding_not_a_blank_one` |

### Figures

| | Before | After |
|---|---|---|
| Tests | 252 | 150 |
| Lines | 7,983 | 2,667 |
| Time | 242 s (sum of the baseline's test times) | 33 s (whole run of the final file, load average 16 to 21 on a shared machine) |

## Part C: the seven smaller memory files

| | Before | After |
|---|---|---|
| Tests | 249 | 91 |
| Lines | 3,783 | 2,205 |
| Time, the seven files alone, one run after the other at load 24 to 29 | 101 s | 34 s |
| Processor time of the same runs | 18 s | 9 s |

An earlier run of the final files at the same load took 76 s, so only the processor time compares
well. Most of the saving is in `test_memory_resume.py`: one repository and one set of sessions now
answer the questions that each had its own.

A name in `code` is a test; in a merge, the test on the right holds the assertions of every test on
the left. "D" and a number is the injected defect that the surviving test was seen to catch, listed
at the end. Every surviving test named here is in the same file.

### `tests/test_memory_resume.py` (73 tests before)

Which session `recall resume` chooses, and what it prints:

| Original tests | Decision | Defects |
|---|---|---|
| `test_finds_the_most_recent_other_session_with_a_valid_checkpoint`, `test_bare_resume_shows_the_sessions_own_name_with_no_name_argument`, `test_other_recent_sessions_are_listed_below_the_chosen_one`, `test_newest_first_and_exclusion`, `test_custom_title_record_is_captured`, `test_a_later_rename_wins_over_an_earlier_one` | Merged into `test_bare_resume_prints_the_newest_session_and_one_line_for_each_other` (text) and `test_bare_resume_as_json_bounds_the_other_sessions` | D06, D14, D15 |
| `test_json_output_shape`, `test_other_recent_sessions_list_is_capped_at_four`, `test_other_recent_sessions_next_field_is_bounded_with_a_visible_cut_mark`, `test_no_rename_leaves_the_name_none` | Merged into `test_bare_resume_as_json_bounds_the_other_sessions`, which now states the whole list and its order | D12, D13 |
| `test_excludes_the_asking_session_by_claude_session_id`, `test_excludes_the_asking_session_by_antigravity_conversation_id` | Merged into `test_the_asking_session_is_excluded_by_its_clients_own_variable`. The Antigravity session was the oldest one before, so choosing it was impossible; now it is the newest | D08, D09 |
| `test_a_newer_session_with_no_checkpoint_is_preferred_over_an_older_one_with_a_checkpoint`, `test_a_placeholder_only_session_is_still_selected_but_shows_no_checkpoint`, `test_a_session_with_no_checkpoint_row_is_still_a_candidate` | Merged into `test_a_session_without_a_valid_checkpoint_is_chosen_when_it_is_the_newest` | D05, D07 |
| `test_a_still_running_claude_session_is_passed_over_for_a_stopped_one`, `test_every_other_session_confirmed_running_still_picks_the_newest`, `test_no_matching_file_is_not_confirmed_running` | Merged into `test_a_running_session_is_chosen_only_when_every_other_one_is_running` | D10, D11 |
| `test_resume_by_name`, `test_a_name_longer_than_8_characters_that_matches_no_id_still_works_as_a_name`, `test_resume_by_a_multi_word_name`, `test_resume_by_an_unambiguous_prefix_of_at_least_8_characters`, `test_a_prefix_shorter_than_8_characters_is_never_matched_as_an_id`, `test_an_ambiguous_prefix_lists_the_candidates_and_exits_nonzero`, `test_resume_by_an_unknown_name_says_so`, `test_renamed_session_is_findable_by_name`, `test_an_unknown_name_finds_nothing` | Merged into `test_a_session_is_found_by_name_or_by_the_start_of_its_id` | D16, D17, D18 |
| `test_resume_by_exact_session_id` | Removed: every `--adopt claude ID` test finds its session by exact id | D19 |
| `test_resume_by_id_excludes_the_asking_session` | Merged into `test_a_session_cannot_adopt_itself`, which asks for its own id with and without `--adopt` | D19, D107 |
| `test_rename_survives_a_rebuild` | Kept as `test_a_name_survives_a_rebuild`, with the shared setup | D26 |
| `test_no_other_session_says_so_in_one_line`, `test_resume_by_name_after_clear_copied_the_title_to_the_asking_session` | Kept; the first now states the whole output | D20 |
| `test_a_term_that_is_also_the_resume_subcommand_name_is_a_search_not_a_crash` | Kept as `test_the_word_resume_can_be_searched` | D103 |
| `test_codex_commentary_survives_incremental_import_and_final_has_precedence`, `test_codex_commentary_checkpoint_can_close_on_the_next_user_message` | Kept | D106 |
| `test_codex_resume_reimports_only_its_selected_legacy_rollout` | Kept, with the time limit set by the test (below) | D28 |

Adoption:

| Original tests | Decision | Defects |
|---|---|---|
| `test_adopt_records_that_the_asking_session_works_from_the_one_found`, `test_without_the_flag_nothing_is_recorded_and_the_output_is_unchanged` | Merged into the first: the run without the flag comes first, then the flag may add one line only | D24 |
| `test_the_latest_adoption_wins`, `test_adopt_by_recency_records_the_session_found`, `test_adopt_with_json_says_whether_it_was_recorded`, `test_a_rebuild_keeps_the_adoption`, `test_forget_removes_the_adoption`, `test_a_later_adoption_replaces_the_earlier_one` | Merged into `test_the_latest_adoption_wins_and_lasts_until_the_project_is_forgotten`; the row is read before each step | D21, D22, D23 |
| `test_adopt_without_the_session_variable_records_nothing_and_says_why`, `test_another_clients_session_variable_is_not_taken_for_the_asking_session`, `test_adopt_names_claude_code_only` | Merged into `test_adopt_reads_only_claude_codes_own_session_variable` | D25 |
| `test_a_session_cannot_adopt_itself`, `test_an_adoption_is_read_for_its_own_project_only`, `test_a_rekeyed_project_takes_its_adoptions_along`, `test_forgetting_a_project_removes_its_adoptions_and_no_other` | Kept | D23 |

Whether a session still runs, and session names:

| Original tests | Decision | Defects |
|---|---|---|
| `test_a_dead_pid_is_not_confirmed_running`, `test_a_live_pid_is_confirmed_running`, `test_a_live_pid_with_the_matching_proc_start_is_confirmed_running`, `test_a_live_pid_with_a_mismatched_proc_start_is_a_reused_pid_not_this_session`, `test_a_missing_proc_start_falls_back_to_liveness_alone`, `test_process_lookup_error_is_dead`, `test_a_real_live_pid_is_alive`, `test_a_real_dead_pid_is_not_alive` | Merged into `test_a_session_runs_only_while_its_own_process_lives`. The second and the fifth were the same test. The dead process is now one that the test started and waited for, no longer the number 999999, which a busy Linux machine can give to a live process | D01, D02, D03 |
| `test_permission_error_is_alive_not_dead` | Kept as `test_another_users_live_process_is_alive` | D04 |
| `test_an_unreadable_sessions_directory_is_not_confirmed_running` | Removed: it named a missing directory, as every other resume test does | D102 |
| `test_session_name_on_a_non_dict_cursor_is_none` | Removed: the importer is the only caller and always passes the dictionary its scan returned | None, as nothing fails: made to raise, the guard was not reached in six tests that import sessions |

Codex's trust record:

| Original tests | Decision | Defects |
|---|---|---|
| `test_no_config_toml_at_all_reports_every_event_missing`, `test_unreadable_config_toml_is_silent_not_raised`, `test_foreign_table_with_no_hooks_state_is_silent`, `test_state_still_asks_for_trust_when_config_toml_has_no_entries_at_all` | Merged into `test_status_asks_for_trust_when_the_record_has_nothing_about_the_kits_hooks`. The first three ran with no hook registered, so they reported "missing" whatever the record held | D29 |
| `test_every_event_trusted_and_enabled_clears_missing`, `test_state_reports_trust_present_once_every_registered_event_has_an_entry` | Merged into `test_status_reports_trust_present_once_every_registered_event_has_an_entry` | D96, D97, D98 |
| `test_a_disabled_entry_is_named`, `test_one_missing_one_present_is_partial`, `test_state_names_a_disabled_event` | Merged into `test_status_names_the_disabled_event_and_the_one_never_trusted` | D30, D31 |
| `test_no_owned_group_at_all_is_missing_even_with_a_matching_config_toml_entry`, `test_a_foreign_group_registered_before_the_kit_pushes_its_own_index` | Kept | D32 |

**Time limit.** `recall resume` gives 2 seconds to reading again a Codex session that an older
version indexed, and the test of that depended on the machine. It now runs the command in its own
process and sets the limit. The new `test_codex_resume_says_when_time_ran_out_before_the_legacy_rollout_was_read`
sets it to zero and checks that the answer says it is incomplete (D27); nothing covered that before.

### `tests/test_memory_checkpoint.py` (30 tests before)

| Original tests | Decision | Defects |
|---|---|---|
| `test_no_delimiters_returns_none`, `test_open_without_close_is_not_a_block`, `test_non_string_input`, `test_none_body_names_every_field_invalid` | Merged into `test_only_a_closed_block_is_extracted` | D37 |
| `test_missing_fields_are_named_not_discarded`, `test_missing_field_line_is_invalid` | Merged into the first | D38 |
| `test_well_formed_block_has_no_missing_fields`, `test_a_well_filled_block_is_valid`, `test_empty_field_value_is_invalid`, `test_bare_ellipsis_placeholder_is_invalid`, `test_none_and_na_are_real_answers_not_placeholders`, `test_an_empty_field_does_not_read_the_next_lines_value`, `test_a_bare_heading_with_indented_sub_bullets_is_real_content`, `test_a_bare_heading_with_no_indented_continuation_is_still_empty`, `test_the_last_fields_indented_continuation_stops_at_the_closing_delimiter`, `test_quoted_ai_new_template_is_entirely_invalid`, `test_quoted_retired_request_template_is_entirely_invalid`, `test_template_description_repeated_case_and_whitespace_insensitively_is_invalid`, `test_a_real_sounding_parenthetical_is_not_mistaken_for_the_template` | Merged into `test_a_field_is_valid_only_with_text_of_its_own`, one named row for each kind of value, each stating the exact fields refused | D33, D34, D35, D36 |
| `test_skips_a_newer_placeholder_row_for_an_older_valid_one`, `test_no_valid_row_at_all_returns_none` | Merged into `test_a_newer_placeholder_row_never_hides_an_older_valid_one` | D07 |
| `test_valid_checkpoint_block_in_final_answer_is_recorded`, `test_answer_with_no_block_adds_no_checkpoint` | Merged into `test_a_block_in_a_final_answer_is_recorded_once_with_its_context_size` | D39, D40 |
| `test_ai_new_block_before_a_command_and_a_closing_line_is_recorded` | Kept | D41 |
| `test_session_scan_open_delimiter_matches_checkpoint` | Removed: with different delimiters the scan keeps no block, and the `ai-new` test fails | D41 |
| `test_table_is_dropped_on_open_and_other_rows_are_unchanged`, `test_v2_store_migrates_and_still_drops_the_table` | Kept | D42, D105 |
| `test_drop_is_idempotent_across_repeated_opens`, `test_insert_checkpoint_works_with_the_table_absent` | Removed: a new store never has the table, and the importer tests above open one more than once and write checkpoints in it | D43, D104, D105 |
| `test_posttooluse_returns_before_any_import` | Kept, and corrected: it could not fail. A hook logs an error and never raises, so the error meant to reveal an import was swallowed, and the store was looked for in a folder that the hook had not been given. The test now asks whether the import was called | D44 |

### `tests/test_memory_codex_reader.py` (18 tests before)

| Original tests | Decision | Defects |
|---|---|---|
| `test_two_segments_resolve_to_one_session_under_the_first_segment_id`, `test_segment_discovered_before_its_predecessor_still_resolves_correctly`, `test_message_without_an_id_gets_the_same_derived_id_on_every_read`, `test_nested_content_item_kinds_marks_an_instruction_dump_as_injected`, `test_unreadable_rollout_raises_readererror_not_a_crash` | Kept, with a shared setup | D51, D54 |
| `test_second_call_sees_only_new_messages_and_keeps_the_open_turns_files`, `test_filechange_item_names_the_turn_files` | Merged into the first, whose first change now names two files | D45, D46 |
| `test_compaction_size_comes_from_token_count_not_cumulative_usage`, `test_two_compactions_under_two_models_each_keep_their_own` | Merged into `test_each_compaction_keeps_its_own_model_and_the_size_of_the_request_before_it` | D47, D48 |
| `test_unfamiliar_record_type_is_a_finding_not_skipped_silently`, `test_recognised_but_unacted_on_kinds_never_become_findings` | Merged into `test_only_an_unfamiliar_record_type_is_a_finding` | D49, D50 |
| `test_extracts_the_quoted_command_exactly_as_the_old_regex_did`, `test_single_quoted_and_escaped_content_round_trips`, `test_multiple_exec_calls_in_one_input_are_all_found` | Merged into `test_every_quoted_command_is_found_and_unescaped` | D99, D100, D101 |
| `test_many_quote_characters_inside_the_command_stays_fast`, `test_an_unterminated_quote_finds_nothing_never_raises` | Replaced by `test_a_quote_that_never_closes_finds_nothing_without_backtracking` (below) | D52 |
| `test_an_already_expired_deadline_stops_short_then_a_third_call_finishes_it`, `test_a_fully_read_compressed_rollout_reports_complete_and_adds_nothing_twice` | Merged into the first, with a fourth read that adds nothing | D53 |

**A test that could not fail.** The first of the two replaced tests allowed 2 seconds of wall clock
to an input meant to be the worst case of a removed regular expression. That expression reads the
same input in 5 thousandths of a second, so its return would have passed. What makes it slow is an
escape before a quote that never closes, each one doubling the work. The new input takes it 3.6
seconds and takes the current code no measurable time. The limit is processor time, which the load
of the machine does not use up.

### `tests/test_session_recall_native_v2.py` (118 tests before)

These guard the runner of the session-memory measurement, `tests/session_recall_native.py`, which is
the code that the defects change. Most tests checked one refusal each, with its own setup, and
accepted any `ValueError`. The merged ones apply one change at a time to a state first seen to pass,
and require the message of that refusal, so a refusal for another reason no longer counts. The test of
hidden names used no pattern that needs them; it does now (D67).

| Original class (tests) | Surviving tests | Defects |
|---|---|---|
| `AttemptHomeAssembly`: `test_leaves_a_disjoint_project_path_untouched`, `test_merges_installed_overlay_and_frozen_history`, `test_precreates_a_nested_project_mountpoint_as_its_own_owner`, `test_probe_profile_reuses_the_baseline_overlay` | `test_an_attempt_gets_the_installed_files_the_history_and_its_mountpoints`, `test_an_arm_that_stages_no_store_and_a_project_outside_the_home_add_nothing` | D69, D70 |
| `ClaudeHasNoWebTools`: `test_the_disallowed_list_is_the_one_the_first_sealed_arm_ran_with`, `test_websearch_and_webfetch_are_outside_the_tools_allowlist` | `test_claude_gets_edit_tools_for_a_task_only_and_never_the_web_or_the_login`, which states both lists of tools whole | D74 |
| `CodexDisablesWebSearch`: `test_the_top_level_web_search_field_is_disabled` | `test_codex_gets_the_pinned_model_without_its_own_shell_or_the_web` | D75 |
| `CodexLoginFreshness`: `test_accepts_a_recent_refresh`, `test_claude_is_never_checked`, `test_never_logs_the_tokens_on_rejection`, `test_rejects_a_missing_timestamp`, `test_rejects_a_stale_refresh` | `test_only_a_recent_codex_login_is_accepted_and_its_token_is_never_shown` | D83, D84 |
| `DiffCapture`: `test_captures_tracked_and_untracked_changes`, `test_survives_a_commit_made_during_the_task` | `test_the_diff_holds_all_the_work_even_when_the_session_committed_some` | D76 |
| `DiffExcludesMasks`: `test_a_masked_path_never_appears_in_the_captured_diff`, `test_also_excludes_a_mask_already_covered_by_gitignore` | `test_a_mask_never_appears_in_the_diff` | D77, D78 |
| `EnvironmentAndCheckoutVerification`: `test_a_locked_profiles_stale_flags_are_not_revalidated`, `test_verify_checkout_accepts_the_clean_fixture`, `test_verify_checkout_rejects_a_dirty_working_tree`, `test_verify_checkout_rejects_a_moved_revision`, `test_verify_environment_accepts_the_matching_fixture`, `test_verify_environment_rejects_a_gone_image`, `test_verify_environment_rejects_a_model_changed_without_its_flags`, `test_verify_environment_rejects_changed_binary`, `test_verify_environment_rejects_changed_flags`, `test_verify_environment_rejects_changed_installed_overlay`, `test_verify_environment_rejects_changed_prompt`, `test_verify_environment_rejects_wrong_protocol` | `test_every_recorded_run_condition_must_still_hold`, `test_flags_are_compared_only_until_the_profile_has_a_result`, `test_the_checkout_must_be_clean_and_at_the_recorded_revision` | D59, D60, D61, D62, D63, D64 |
| `ExpectedFlagsShape`: `test_claude_flags_are_recorded_for_both_modes`, `test_codex_flags_are_recorded_for_both_modes_even_though_identical` | `test_claude_gets_edit_tools_for_a_task_only_and_never_the_web_or_the_login`, `test_codex_gets_the_pinned_model_without_its_own_shell_or_the_web` | D74 |
| `FlagAssembly`: `test_claude_disallows_reading_the_login_file`, `test_claude_question_mode_excludes_edit_write`, `test_claude_task_mode_adds_edit_write`, `test_codex_disables_its_native_shell_tool`, `test_codex_flags_carry_the_pinned_model_and_effort`, `test_probe_arm_resolves_through_the_baseline_profile` | `test_claude_gets_edit_tools_for_a_task_only_and_never_the_web_or_the_login`, `test_codex_gets_the_pinned_model_without_its_own_shell_or_the_web` | D74, D75 |
| `HomeVerification`: `test_accepts_the_matching_fixture`, `test_rejects_a_missing_file`, `test_rejects_an_absolute_path_in_the_manifest`, `test_rejects_changed_content`, `test_rejects_path_traversal_in_the_manifest` | `test_the_frozen_history_must_be_whole_and_inside_the_home` | D65, D66 |
| `ItemIdValidation`: `test_rejects_a_path_traversal_id`, `test_rejects_a_slash_in_the_id` | `test_an_item_id_that_is_a_path_is_refused` | D80 |
| `KeyIsolationGuard`: `test_allows_a_path_outside_key`, `test_mount2_enforces_the_same_guard`, `test_mount2_readonly_flag`, `test_mount2_rejects_a_missing_source`, `test_refuses_a_path_inside_key` | `test_a_mount_never_exposes_the_key_and_needs_its_source` | D56, D57 |
| `KeySeal`: `test_accepts_the_sealed_key`, `test_rejects_a_key_file_changed_after_the_seal`, `test_rejects_a_key_resealed_after_preparation` | `test_the_key_must_be_the_one_that_prepare_saw` | D58 |
| `MaskClassification`: `test_a_path_under_home_but_not_project_classifies_as_home`, `test_a_path_under_project_classifies_as_project`, `test_an_unrelated_path_classifies_as_external`, `test_project_wins_when_nested_under_home` | `test_a_mask_in_the_project_or_the_home_needs_no_real_file`, `test_an_external_mask_stands_for_a_real_file_with_an_unreadable_empty_one` | D81 |
| `MaskStubSelection`: `test_a_docs_markdown_file_needs_only_to_be_openable`, `test_a_non_markdown_file_under_docs_needs_neither`, `test_a_session_file_needs_minimal_closed_frontmatter`, `test_outside_docs_needs_nothing_and_stays_unreadable` | `test_a_mask_is_readable_only_where_the_documentation_gate_reads_it` | D82 |
| `MaskWriting`: `test_rejects_an_absolute_relative_path`, `test_rejects_path_traversal`, `test_writes_the_selected_stub_and_permission`, `test_writes_zero_bytes_and_mode_000_when_unneeded` | `test_a_mask_is_readable_only_where_the_documentation_gate_reads_it` | D82 |
| `MechanicalGateExtraction`: `test_finds_the_marker_nested_inside_mixed_event_shapes`, `test_ignores_json_without_the_harness_markers`, `test_keeps_the_last_occurrence` | `test_the_gate_result_is_the_last_one_with_both_markers` | D72 |
| `MetadataMasks`: `test_a_project_path_mask_needs_no_real_file_on_this_host`, `test_an_external_mask_is_a_zero_byte_unreadable_file`, `test_an_external_path_must_exist_on_this_host`, `test_mask_absolute_path_reconstructs_each_classification` | `test_a_mask_in_the_project_or_the_home_needs_no_real_file`, `test_an_external_mask_stands_for_a_real_file_with_an_unreadable_empty_one` | D81 |
| `MinimalInstallEnvironment`: `test_carries_only_home_and_path`, `test_parity_check_passes_against_a_matching_fixture`, `test_parity_check_reports_a_real_difference` | `test_the_installer_sees_only_home_and_path_and_writes_the_recorded_bytes` | D90 |
| `OwnerPermissionPreservation`: `test_add_owner_rwx_does_not_invent_an_executable_bit`, `test_add_owner_rwx_preserves_an_existing_executable_bit` | `test_owner_permission_is_added_without_changing_the_executable_bit` | D71 |
| `PrepareImmutability`: `test_a_fresh_state_installs_every_requested_profile`, `test_a_locked_claude_profile_blocks_a_differing_binary_for_a_later_arm`, `test_a_locked_profile_does_not_block_an_unrelated_clients_later_arm`, `test_a_profile_with_results_is_never_reinstalled`, `test_a_second_prepare_reuses_the_recorded_image`, `test_masks_differing_from_a_locked_profile_are_refused`, `test_refuses_to_rebuild_a_gone_image_once_a_profile_has_results`, `test_requesting_an_unknown_arm_or_client_fails_loudly`, `test_scoping_to_one_client_leaves_the_other_alone` | `test_the_first_prepare_installs_every_profile_and_the_next_reuses_the_image`, `test_scoping_to_one_client_leaves_the_other_alone`, `test_a_profile_with_results_keeps_the_conditions_it_ran_under`, `test_a_later_arm_must_match_the_same_client_of_a_profile_with_results` | D85, D86, D87, D88, D89 |
| `ProfileResolution`: `test_other_arms_pass_through`, `test_probe_reuses_baseline_profile` | `test_an_attempt_gets_the_installed_files_the_history_and_its_mountpoints` | D69 |
| `ProtocolDetection`: `test_manifest_without_protocol_key_is_protocol_one`, `test_missing_manifest_is_protocol_one`, `test_protocol_two_is_detected` | `test_the_protocol_is_one_unless_the_manifest_says_otherwise` | D55 |
| `ResultBookkeeping`: `test_passes_with_the_expected_distinct_count`, `test_rejects_a_duplicate_session_id_across_items`, `test_rejects_a_missing_result` | `test_the_summary_needs_a_distinct_session_for_every_item` | D79 |
| `SealArm`: `test_a_changed_profile_of_the_sealed_arm_breaks_the_seal`, `test_a_changed_shared_condition_breaks_the_seal`, `test_a_later_arm_added_to_the_record_does_not_break_the_seal`, `test_arm_fully_resulted_requires_every_client_and_item`, `test_seal_covers_results_env_record_and_install_logs`, `test_sealed_tree_is_read_only`, `test_verify_seals_detects_a_mismatch`, `test_verify_seals_passes_right_after_sealing` | `test_a_seal_covers_the_results_the_record_and_the_logs_read_only`, `test_only_another_arm_may_be_added_to_the_record_of_a_sealed_one`, `test_an_arm_is_complete_only_with_every_client_and_item` | D91, D92, D93, D94, D95 |
| `StoreDirectory`: `test_build_store_initialises_from_the_arms_staged_home`, `test_build_store_is_empty_when_the_arm_stages_nothing_there`, `test_the_store_subpath_is_excluded_from_the_home_merge` | `test_an_attempt_gets_the_installed_files_the_history_and_its_mountpoints`, `test_an_arm_that_stages_no_store_and_a_project_outside_the_home_add_nothing` | D70 |
| `ViewMustNotHold`: `test_a_manifest_without_the_field_forbids_nothing`, `test_a_pattern_matches_hidden_and_wildcard_names`, `test_accepts_a_view_without_the_forbidden_path`, `test_anything_else_beneath_that_directory_is_refused`, `test_rejects_a_dangling_symlink_at_the_forbidden_path`, `test_rejects_a_view_that_holds_the_forbidden_path`, `test_rejects_path_traversal_and_absolute_paths`, `test_the_store_root_is_exempt_beneath_a_forbidden_directory` | `test_patterns_are_optional_and_stay_inside_the_home`, `test_a_view_that_holds_a_forbidden_path_is_refused`, `test_only_the_store_is_exempt_beneath_a_forbidden_directory` | D67, D68 |
| `WebAccessDetection`: `test_assert_no_web_access_passes_when_nothing_matches`, `test_assert_no_web_access_raises_across_multiple_event_lists`, `test_finds_a_claude_webfetch_tool_use_case_insensitively`, `test_finds_a_claude_websearch_tool_use`, `test_finds_a_codex_web_search_item`, `test_ignores_an_unrelated_claude_tool_use`, `test_ignores_an_unrelated_codex_item` | `test_a_run_that_reached_the_web_is_refused` | D73 |

### `tests/test_memory_opencode_reader.py`, `test_session_recall_cli.py`, `test_register_status_wording.py`

All ten tests are kept.

- `test_opencode_reader_checks` reads one fixture database once and names each check; only unused
  lines went. `test_opencode_delivery_state_machine` is the only run of the plugin's own checks.
- `test_lookup_and_chronology`, `test_stale_and_atomic_rebuild`, `test_digest_symlink_and_invalid_path`
  and `test_directory_link_and_ambiguous_session` are the only cover of the command that indexes a
  frozen set of sources: what it finds, and its refusal of a changed, linked, outside or mixed source.
- `test_scope_guard_status_states_registration_not_loading` and
  `test_verification_warnings_status_states_registration_not_loading` run two different programs.
  `test_recall_status_does_not_call_hooks_untrusted_when_it_cannot_read_the_record` and
  `test_help_shows_the_same_row_for_every_codex_agent` are the only cover of a Python without a TOML
  parser.

### Injected defects

Each patch in `C-defects/` was applied alone, the command run, and the patch undone. The command is
`python3 -m pytest -q -p no:cacheprovider` followed by the file and the selection given here.

| Defect | File and selection | Test that failed |
|---|---|---|
| D01 reused pid counts as running | `tests/test_memory_resume.py -k "own_process_lives"` | `test_a_session_runs_only_while_its_own_process_lives` |
| D02 dead pid counts as running | `tests/test_memory_resume.py -k "own_process_lives"` | `test_a_session_runs_only_while_its_own_process_lives` |
| D03 live pid without start time ignored | `tests/test_memory_resume.py -k "own_process_lives"` | `test_a_session_runs_only_while_its_own_process_lives` |
| D04 another users pid reads as dead | `tests/test_memory_resume.py -k "another_users"` | `test_another_users_live_process_is_alive` |
| D05 resume skips sessions without checkpoint | `tests/test_memory_resume.py -k "without_a_valid"` | `test_a_session_without_a_valid_checkpoint_is_chosen_when_it_is_the_newest` |
| D06 resume oldest first | `tests/test_memory_resume.py -k "bare_resume"` | `test_bare_resume_as_json_bounds_the_other_sessions`, `test_bare_resume_prints_the_newest_session_and_one_line_for_each_other` |
| D07 placeholder block accepted | `tests/test_memory_resume.py tests/test_memory_checkpoint.py -k "without_a_valid or placeholder_row"` | `test_a_newer_placeholder_row_never_hides_an_older_valid_one`, `test_a_session_without_a_valid_checkpoint_is_chosen_when_it_is_the_newest` |
| D08 asking claude session not excluded | `tests/test_memory_resume.py -k "excluded_by"` | `test_the_asking_session_is_excluded_by_its_clients_own_variable` |
| D09 asking agy session not excluded | `tests/test_memory_resume.py -k "excluded_by"` | `test_the_asking_session_is_excluded_by_its_clients_own_variable` |
| D10 running session preferred | `tests/test_memory_resume.py -k "running_session"` | `test_a_running_session_is_chosen_only_when_every_other_one_is_running` |
| D11 nothing chosen when all run | `tests/test_memory_resume.py -k "running_session"` | `test_a_running_session_is_chosen_only_when_every_other_one_is_running` |
| D12 others not capped or cut | `tests/test_memory_resume.py -k "as_json"` | `test_bare_resume_as_json_bounds_the_other_sessions` |
| D13 others not capped | `tests/test_memory_resume.py -k "as_json"` | `test_bare_resume_as_json_bounds_the_other_sessions` |
| D14 chosen name not shown | `tests/test_memory_resume.py -k "bare_resume"` | `test_bare_resume_as_json_bounds_the_other_sessions`, `test_bare_resume_prints_the_newest_session_and_one_line_for_each_other` |
| D15 first rename wins | `tests/test_memory_resume.py -k "bare_resume"` | `test_bare_resume_as_json_bounds_the_other_sessions`, `test_bare_resume_prints_the_newest_session_and_one_line_for_each_other` |
| D16 only first word of a name | `tests/test_memory_resume.py -k "found_by_name"` | `test_a_session_is_found_by_name_or_by_the_start_of_its_id` |
| D17 short prefix matches an id | `tests/test_memory_resume.py -k "found_by_name"` | `test_a_session_is_found_by_name_or_by_the_start_of_its_id` |
| D18 ambiguous prefix takes the first | `tests/test_memory_resume.py -k "found_by_name"` | `test_a_session_is_found_by_name_or_by_the_start_of_its_id` |
| D19 id lookup finds the asking session | `tests/test_memory_resume.py -k "adopt_itself"` | `test_a_session_cannot_adopt_itself` |
| D20 name lookup ignores exclusion | `tests/test_memory_resume.py -k "after_clear"` | `test_resume_by_name_after_clear_copied_the_title_to_the_asking_session` |
| D21 later adoption ignored | `tests/test_memory_resume.py -k "latest_adoption"` | `test_the_latest_adoption_wins_and_lasts_until_the_project_is_forgotten` |
| D22 rebuild drops adoptions | `tests/test_memory_resume.py -k "latest_adoption"` | `test_the_latest_adoption_wins_and_lasts_until_the_project_is_forgotten` |
| D23 forget keeps adoptions | `tests/test_memory_resume.py -k "forgotten or forgetting"` | `test_forgetting_a_project_removes_its_adoptions_and_no_other`, `test_the_latest_adoption_wins_and_lasts_until_the_project_is_forgotten` |
| D24 adoption without the flag | `tests/test_memory_resume.py -k "works_from_the_one_found"` | `test_adopt_records_that_the_asking_session_works_from_the_one_found` |
| D25 codex variable names the adopter | `tests/test_memory_resume.py -k "own_session_variable"` | `test_adopt_reads_only_claude_codes_own_session_variable` |
| D26 name lost on import | `tests/test_memory_resume.py -k "survives_a_rebuild"` | `test_a_name_survives_a_rebuild` |
| D27 legacy codex out of time unsaid | `tests/test_memory_resume.py -k "time_ran_out"` | `test_codex_resume_says_when_time_ran_out_before_the_legacy_rollout_was_read` |
| D28 legacy codex not replayed | `tests/test_memory_resume.py -k "selected_legacy or time_ran_out"` | `test_codex_resume_reimports_only_its_selected_legacy_rollout`, `test_codex_resume_says_when_time_ran_out_before_the_legacy_rollout_was_read` |
| D29 invalid toml raises | `tests/test_memory_resume.py -k "nothing_about"` | `test_status_asks_for_trust_when_the_record_has_nothing_about_the_kits_hooks` |
| D30 disabled hook not named | `tests/test_memory_resume.py -k "disabled_event"` | `test_status_names_the_disabled_event_and_the_one_never_trusted` |
| D31 one trusted event clears all | `tests/test_memory_resume.py -k "disabled_event"` | `test_status_names_the_disabled_event_and_the_one_never_trusted` |
| D32 trust read at a fixed position | `tests/test_memory_resume.py -k "foreign_group"` | `test_a_foreign_group_registered_before_the_kit_pushes_its_own_index` |
| D33 empty field takes the next line | `tests/test_memory_checkpoint.py -k "text_of_its_own"` | `test_a_field_is_valid_only_with_text_of_its_own` |
| D34 sub bullets read as empty | `tests/test_memory_checkpoint.py -k "text_of_its_own"` | `test_a_field_is_valid_only_with_text_of_its_own` |
| D35 retired template accepted | `tests/test_memory_checkpoint.py -k "text_of_its_own"` | `test_a_field_is_valid_only_with_text_of_its_own` |
| D36 none is a placeholder | `tests/test_memory_checkpoint.py -k "text_of_its_own"` | `test_a_field_is_valid_only_with_text_of_its_own` |
| D37 unclosed block extracted | `tests/test_memory_checkpoint.py -k "closed_block"` | `test_only_a_closed_block_is_extracted` |
| D38 missing fields discarded | `tests/test_memory_checkpoint.py -k "named_not_discarded"` | `test_missing_fields_are_named_not_discarded` |
| D39 answer without block adds a row | `tests/test_memory_checkpoint.py -k "recorded_once"` | `test_a_block_in_a_final_answer_is_recorded_once_with_its_context_size` |
| D40 output tokens counted | `tests/test_memory_checkpoint.py -k "recorded_once"` | `test_a_block_in_a_final_answer_is_recorded_once_with_its_context_size` |
| D41 scan delimiter drift | `tests/test_memory_checkpoint.py -k "ai_new_block"` | `test_ai_new_block_before_a_command_and_a_closing_line_is_recorded` |
| D42 retired table kept | `tests/test_memory_checkpoint.py -k "Retired"` | `test_table_is_dropped_on_open_and_other_rows_are_unchanged`, `test_v2_store_migrates_and_still_drops_the_table` |
| D43 drop fails when the table is absent | `tests/test_memory_checkpoint.py -k "recorded_once"` | `test_a_block_in_a_final_answer_is_recorded_once_with_its_context_size` |
| D44 stale posttooluse imports | `tests/test_memory_checkpoint.py -k "posttooluse"` | `test_posttooluse_returns_before_any_import` |
| D45 only first changed file | `tests/test_memory_codex_reader.py -k "open_turns_files"` | `test_second_call_sees_only_new_messages_and_keeps_the_open_turns_files` |
| D46 open turn loses earlier files | `tests/test_memory_codex_reader.py -k "open_turns_files"` | `test_second_call_sees_only_new_messages_and_keeps_the_open_turns_files` |
| D47 compaction takes the first model | `tests/test_memory_codex_reader.py -k "each_compaction"` | `test_each_compaction_keeps_its_own_model_and_the_size_of_the_request_before_it` |
| D48 compaction size lost | `tests/test_memory_codex_reader.py -k "each_compaction"` | `test_each_compaction_keeps_its_own_model_and_the_size_of_the_request_before_it` |
| D49 known record reported | `tests/test_memory_codex_reader.py -k "unfamiliar"` | `test_only_an_unfamiliar_record_type_is_a_finding` |
| D50 unfamiliar record silent | `tests/test_memory_codex_reader.py -k "unfamiliar"` | `test_only_an_unfamiliar_record_type_is_a_finding` |
| D51 injected mark read from the wrong place | `tests/test_memory_codex_reader.py -k "nested_content"` | `test_nested_content_item_kinds_marks_an_instruction_dump_as_injected` |
| D52 backtracking regex returns | `tests/test_memory_codex_reader.py -k "never_closes"` | `test_a_quote_that_never_closes_finds_nothing_without_backtracking` |
| D53 compressed rollout read again | `tests/test_memory_codex_reader.py -k "third_call"` | `test_an_already_expired_deadline_stops_short_then_a_third_call_finishes_it` |
| D54 segment is its own session | `tests/test_memory_codex_reader.py -k "segment"` | `test_segment_discovered_before_its_predecessor_still_resolves_correctly`, `test_two_segments_resolve_to_one_session_under_the_first_segment_id` |
| D55 manifest protocol ignored | `tests/test_session_recall_native_v2.py -k "protocol_is_one"` | `test_the_protocol_is_one_unless_the_manifest_says_otherwise` |
| D56 key can be mounted | `tests/test_session_recall_native_v2.py -k "never_exposes"` | `test_a_mount_never_exposes_the_key_and_needs_its_source` |
| D57 mount writable by default | `tests/test_session_recall_native_v2.py -k "never_exposes"` | `test_a_mount_never_exposes_the_key_and_needs_its_source` |
| D58 resealed key accepted | `tests/test_session_recall_native_v2.py -k "prepare_saw"` | `test_the_key_must_be_the_one_that_prepare_saw` |
| D59 changed binary accepted | `tests/test_session_recall_native_v2.py -k "run_condition"` | `test_every_recorded_run_condition_must_still_hold` |
| D60 changed overlay accepted | `tests/test_session_recall_native_v2.py -k "run_condition"` | `test_every_recorded_run_condition_must_still_hold` |
| D61 changed prompt accepted | `tests/test_session_recall_native_v2.py -k "run_condition"` | `test_every_recorded_run_condition_must_still_hold` |
| D62 gone image accepted | `tests/test_session_recall_native_v2.py -k "run_condition"` | `test_every_recorded_run_condition_must_still_hold` |
| D63 locked flags compared again | `tests/test_session_recall_native_v2.py -k "until_the_profile"` | `test_flags_are_compared_only_until_the_profile_has_a_result` |
| D64 dirty checkout accepted | `tests/test_session_recall_native_v2.py -k "checkout_must"` | `test_the_checkout_must_be_clean_and_at_the_recorded_revision` |
| D65 history digest ignored | `tests/test_session_recall_native_v2.py -k "frozen_history"` | `test_the_frozen_history_must_be_whole_and_inside_the_home` |
| D66 history path escapes | `tests/test_session_recall_native_v2.py -k "frozen_history"` | `test_the_frozen_history_must_be_whole_and_inside_the_home` |
| D67 hidden names not matched | `tests/test_session_recall_native_v2.py -k "ViewMustNotHold"` | `test_a_view_that_holds_a_forbidden_path_is_refused` |
| D68 store sibling allowed | `tests/test_session_recall_native_v2.py -k "ViewMustNotHold"` | `test_only_the_store_is_exempt_beneath_a_forbidden_directory` |
| D69 probe has its own profile | `tests/test_session_recall_native_v2.py -k "its_mountpoints or FlagAssembly"` | `test_an_attempt_gets_the_installed_files_the_history_and_its_mountpoints`, `test_claude_gets_edit_tools_for_a_task_only_and_never_the_web_or_the_login`, `test_codex_gets_the_pinned_model_without_its_own_shell_or_the_web` |
| D70 seed copied into the home | `tests/test_session_recall_native_v2.py -k "its_mountpoints"` | `test_an_attempt_gets_the_installed_files_the_history_and_its_mountpoints` |
| D71 executable bit lost | `tests/test_session_recall_native_v2.py -k "executable_bit"` | `test_owner_permission_is_added_without_changing_the_executable_bit` |
| D72 first gate kept | `tests/test_session_recall_native_v2.py -k "last_one"` | `test_the_gate_result_is_the_last_one_with_both_markers` |
| D73 web call unseen in later events | `tests/test_session_recall_native_v2.py -k "reached_the_web"` | `test_a_run_that_reached_the_web_is_refused` |
| D74 claude edits in a question | `tests/test_session_recall_native_v2.py -k "edit_tools"` | `test_claude_gets_edit_tools_for_a_task_only_and_never_the_web_or_the_login` |
| D75 codex web search on | `tests/test_session_recall_native_v2.py -k "pinned_model"` | `test_codex_gets_the_pinned_model_without_its_own_shell_or_the_web` |
| D76 diff against head | `tests/test_session_recall_native_v2.py -k "all_the_work"` | `test_the_diff_holds_all_the_work_even_when_the_session_committed_some` |
| D77 mask in the diff | `tests/test_session_recall_native_v2.py -k "mask_never"` | `test_a_mask_never_appears_in_the_diff` |
| D78 ignored mask excluded again | `tests/test_session_recall_native_v2.py -k "mask_never"` | `test_a_mask_never_appears_in_the_diff` |
| D79 duplicate session accepted | `tests/test_session_recall_native_v2.py -k "needs_a_distinct"` | `test_the_summary_needs_a_distinct_session_for_every_item` |
| D80 item id escapes | `tests/test_session_recall_native_v2.py -k "item_id"` | `test_an_item_id_that_is_a_path_is_refused` |
| D81 home before project | `tests/test_session_recall_native_v2.py -k "needs_no_real_file"` | `test_a_mask_in_the_project_or_the_home_needs_no_real_file` |
| D82 mask target escapes | `tests/test_session_recall_native_v2.py -k "readable_only"` | `test_a_mask_is_readable_only_where_the_documentation_gate_reads_it` |
| D83 stale login accepted | `tests/test_session_recall_native_v2.py -k "codex_login"` | `test_only_a_recent_codex_login_is_accepted_and_its_token_is_never_shown` |
| D84 login token shown | `tests/test_session_recall_native_v2.py -k "codex_login"` | `test_only_a_recent_codex_login_is_accepted_and_its_token_is_never_shown` |
| D85 profile with results reinstalled | `tests/test_session_recall_native_v2.py -k "ran_under"` | `test_a_profile_with_results_keeps_the_conditions_it_ran_under` |
| D86 image rebuilt under results | `tests/test_session_recall_native_v2.py -k "ran_under"` | `test_a_profile_with_results_keeps_the_conditions_it_ran_under` |
| D87 masks changed under results | `tests/test_session_recall_native_v2.py -k "ran_under"` | `test_a_profile_with_results_keeps_the_conditions_it_ran_under` |
| D88 later arm with another client binary | `tests/test_session_recall_native_v2.py -k "later_arm"` | `test_a_later_arm_must_match_the_same_client_of_a_profile_with_results` |
| D89 reference shared between clients | `tests/test_session_recall_native_v2.py -k "later_arm"` | `test_a_later_arm_must_match_the_same_client_of_a_profile_with_results` |
| D90 parity ignores changed bytes | `tests/test_session_recall_native_v2.py -k "installer_sees"` | `test_the_installer_sees_only_home_and_path_and_writes_the_recorded_bytes` |
| D91 sealed tree writable | `tests/test_session_recall_native_v2.py -k "a_seal_covers"` | `test_a_seal_covers_the_results_the_record_and_the_logs_read_only` |
| D92 tampered result accepted | `tests/test_session_recall_native_v2.py -k "a_seal_covers"` | `test_a_seal_covers_the_results_the_record_and_the_logs_read_only` |
| D93 sealed shared condition ignored | `tests/test_session_recall_native_v2.py -k "added_to_the_record"` | `test_only_another_arm_may_be_added_to_the_record_of_a_sealed_one` |
| D94 sealed profile ignored | `tests/test_session_recall_native_v2.py -k "added_to_the_record"` | `test_only_another_arm_may_be_added_to_the_record_of_a_sealed_one` |
| D95 one client completes an arm | `tests/test_session_recall_native_v2.py -k "arm_is_complete"` | `test_an_arm_is_complete_only_with_every_client_and_item` |
| D96 trust present not reported | `tests/test_memory_resume.py -k "reports_trust_present"` | `test_status_reports_trust_present_once_every_registered_event_has_an_entry` |
| D97 entry without enabled reads as disabled | `tests/test_memory_resume.py -k "reports_trust_present"` | `test_status_reports_trust_present_once_every_registered_event_has_an_entry` |
| D98 one events trust read under the wrong key | `tests/test_memory_resume.py -k "reports_trust_present"` | `test_status_reports_trust_present_once_every_registered_event_has_an_entry` |
| D99 command not unescaped | `tests/test_memory_codex_reader.py -k "every_quoted"` | `test_every_quoted_command_is_found_and_unescaped` |
| D100 only first command found | `tests/test_memory_codex_reader.py -k "every_quoted"` | `test_every_quoted_command_is_found_and_unescaped` |
| D101 only double quotes read | `tests/test_memory_codex_reader.py -k "every_quoted"` | `test_every_quoted_command_is_found_and_unescaped` |
| D102 missing sessions directory raises | `tests/test_memory_resume.py -k "as_json"` | `test_bare_resume_as_json_bounds_the_other_sessions` |
| D103 subcommand word taken from a search | `tests/test_memory_resume.py -k "word_resume"` | `test_the_word_resume_can_be_searched` |
| D104 checkpoint insert needs the retired table | `tests/test_memory_checkpoint.py -k "recorded"` | `test_a_block_in_a_final_answer_is_recorded_once_with_its_context_size`, `test_ai_new_block_before_a_command_and_a_closing_line_is_recorded` |
| D105 retired table created again on open | `tests/test_memory_checkpoint.py -k "Retired"` | `test_table_is_dropped_on_open_and_other_rows_are_unchanged`, `test_v2_store_migrates_and_still_drops_the_table` |
| D106 commentary hand off lost | `tests/test_memory_resume.py -k "commentary"` | `test_codex_commentary_checkpoint_can_close_on_the_next_user_message`, `test_codex_commentary_survives_incremental_import_and_final_has_precedence` |
| D107 plain id lookup finds the asking session | `tests/test_memory_resume.py -k "adopt_itself"` | `test_a_session_cannot_adopt_itself` |

### Gap from before: a defect that no test shows

`recall resume <id>` first looks for the session with exactly that id, and only then for ids that begin
with it. Without the first step nothing turned red in the integration review, neither in the 17 original
tests of finding or adopting a session by its id nor in the 8 that remain. A user would notice only with
an id shorter than eight characters, or one that is the beginning of another; the clients give ids of a
fixed length.

## Part D: the documentation gate, evidence, compatibility, migration and scope guard

Files: `shared/scripts/tests/` (283 tests) and
`test_codex_degraded_retry_requires_a_later_turn` in `tests/test_scope_guard_adapters.py`.
State before: `a1f4619`. Defect numbers refer to the table at the end.

| File | Tests before | Tests after | Lines before | Lines after |
|---|---|---|---|---|
| `test_doc_check.py` | 213 | 66 | 1,943 | 1,027 |
| `test_doc_evidence.py` | 25 | 18 | 570 | 508 |
| `test_doc_compat.py` | 8 | 8 | 538 | 425 |
| `test_doc_migrate.py` | 17 | 17 | 413 | 410 |
| `test_scope_guard.py` | 20 | 20 | 303 | 303 |
| Together | 283 | 129 | 3,767 | 2,673 |
| `tests/test_scope_guard_adapters.py` | 8 | 8 | 218 | 224 |

Time, both versions run at once on a machine at load 26, adapters file included: 466 s before
(291 tests), 367 s after (137 tests), all passed. By file, before and after: the gate 168 and 79 s,
evidence 205 and 178 s, compatibility 36 and 37 s, migration 50 and 64 s. The migration tests are the
same in both, so the second run had the slower share of the machine and the saving is
understated. An earlier run of the version before took 339 s.

Test names are given without `test_`.

### `test_doc_check.py`: 90 tests removed because they ran twice

`DocCheckMemoryStartupTests` inherited from `DocCheckTests`, so Python ran the 90 tests of the
parent again under the name of the child. The child's setup only created an empty folder that none
of the 90 used. The second run could expose nothing that the first does not. The two classes now
share a setup class that holds no test.

### `test_doc_check.py`: the gate (90 tests, now 45)

Kept with the same guarantee, one failure each:

- The clean result, and the version named in the checker and in the three workflows:
  `clean_repo_reports_mechanical_gate`, `all_commands_embed_the_checker_harness_version`.
- Keys in a document, unchanged: `a_key_in_a_document_fails_the_gate_and_is_not_printed`,
  `placeholders_and_ignored_documents_pass_the_secret_check`.
- The managed block: `managed_harness_comparison_does_not_normalize_crlf`,
  `managed_block_rejects_duplicate_partial_malformed_and_fenced_markers`.
- Links: `failing_check_ignore_is_reported_not_passed`,
  `link_into_a_nested_repository_is_checked_against_its_own_index`,
  `non_git_root_keeps_existence_only_behavior`.
- Baseline: `missing_baseline_commit_is_a_violation`,
  `existing_non_ancestor_baseline_is_a_violation`, whose unrelated commit is now made without
  leaving the branch.
- Sizes: `oversized_docs_are_reported_without_failing_the_gate`,
  `negative_doc_max_lines_reports_nothing_beyond_the_profile_error`,
  `size_report_degrades_instead_of_raising`, `size_report_survives_a_doc_outside_the_repo_root`.
- Startup: `startup_separates_staged_unstaged_and_untracked`,
  `startup_drift_covers_merged_content_history_without_docs_only_commits`,
  `startup_irrelevant_bodies_do_not_enter_orientation_output`,
  `status_only_reader_does_not_read_body`.
- `required_routing_docs_each_need_one_valid_scope` (one run for the three documents, defect 5) and
  `open_sessions_are_reported_without_failing_the_gate` (defect 41).

Merged or removed. Every name on the left is gone; the test on the right exposes its failure.

| Before | Now in | Defects |
|---|---|---|
| `doc_create_calls_explicit_migration_helper`, `doc_critic_semantically_checks_scope_declarations`, `contract_records_the_token_figure_as_a_convention`, `oversized_docs_have_a_recorded_consumer`, `split_is_deletion_and_never_relocation`, `commands_carry_the_work_trace_rule`, `doc_start_never_opens_project_folders` | `workflows_and_contract_keep_the_rules_only_prose_carries`: one table of documents and sentences, with every sentence of the seven | A sentence removed from the table's document fails that entry; no code to break |
| `optional_scope_is_validated_when_present`, `scope_rejects_duplicate_partial_reversed_and_wrong_prefix`, `external_index_scope_is_obsolete` | `malformed_scopes_are_refused_even_where_scope_is_optional`: one document per form, each message looked for on its own document's line | 3, 4 |
| `scope_text_may_continue_across_lines`, `scope_markers_in_code_examples_are_not_declarations`, the accepted half of `optional_scope_is_validated_when_present` | `absent_multiline_and_fenced_example_scopes_are_accepted` | 1, 2 |
| `configured_index_owns_inline_scope_and_full_line_budget` | `index_exactly_at_the_default_line_limit_passes`: the same boundary; an assertion on text the test itself had written is gone | — |
| `thin_index_failure_carries_bytes_and_a_token_estimate` | `thin_index_limit_is_configurable_and_zero_disables_it`; the old test checked only the line count, not what its name says | 38 |
| `managed_harness_must_match_installed_template`, `obsolete_v5_sidecar_is_rejected` | `legacy_instruction_files_are_refused` | 6 |
| `dead_links_are_checked_recursively`, `code_is_not_scanned_for_links`, `a_real_dead_link_still_fails_beside_code`, `archive_file_is_indexed_like_any_other_doc` | `only_real_links_are_checked_in_every_document`: the exact list of dead links | 7–10 |
| `link_to_an_untracked_not_ignored_target_passes`, `link_to_an_ignored_target_is_reported`, `link_to_a_tracked_target_passes` | `only_an_ignored_link_target_is_reported`: the exact list | 11–13 |
| `relative_link_escaping_the_repo_through_dotdot_is_reported` | `link_outside_any_git_repository_is_reported`, both forms | 14 |
| `tracked_symlink_target_passes_even_though_it_resolves_outside_the_repo`, `ignored_symlink_entry_is_reported_even_though_an_untracked_one_passes` | `a_linked_symlink_is_judged_by_its_own_entry_not_its_target` | 15 |
| `profile_schema_rejects_unknown_invalid_and_empty_values`, `index_file_must_be_markdown`, `harness_file_is_removed_in_v9`, `v6_profile_paths_are_fixed_by_ownership_contract`, `invalid_doc_max_lines_is_a_profile_error`, the refusals of `release_key_is_optional_and_must_not_be_empty` and `schema_version_one_is_supported_and_optional` | `every_invalid_profile_value_is_named` | 16–20 |
| The accepted half of the last two | `optional_profile_keys_are_accepted`; both keys absent is the clean repository of every other test | 21 |
| `missing_harness_version_is_unsupported_legacy`, `non_positive_harness_version_is_rejected`, `newer_harness_version_requires_command_upgrade`, `older_harness_version_requires_docs_upgrade`, `v8_is_rejected_without_silent_reinterpretation` | `unsupported_harness_versions_name_the_way_out`: exactly one profile error for each version | 22, 23 |
| `execution_plan_requires_enumerated_status`, `execution_plan_rejects_duplicate_status`, `startup_duplicate_closed_statuses_remain_unknown_and_visible`, `failed_plan_does_not_hide_invalid_or_duplicate_metadata` | `invalid_and_duplicate_statuses_stay_open_and_visible` | 24–26 |
| `failed_plan_is_valid_terminal_state_in_real_cli` | `every_plan_status_is_valid_and_only_unfinished_plans_are_open`; that text and JSON agree is the subject of `startup_text_json_share_every_fact_and_diagnostic` | 27 |
| `living_context_accepts_only_the_canonical_sections`, `living_context_section_match_is_case_insensitive_and_allows_subsections`, `living_context_ignores_headings_inside_code_fences` | The first of the three, one accepted and one refused document | 28, 29 |
| `living_context_check_is_skipped_when_the_file_is_absent` | `a_missing_living_context_is_reported_not_raised`; the old test looked for the absence of a text, so it also passed when the gate crashed | 30 |
| `living_context_does_not_police_the_archive`, `oversized_archive_is_exempt_from_the_size_report` | `the_archive_may_grow_and_hold_dated_sections` | 31 |
| `doc_size_limit_is_configurable_and_zero_disables_it`, `size_report_boundary_is_strictly_greater_than_the_limit`, `size_report_counts_lines_the_way_wc_does`, `size_report_carries_bytes_and_a_token_estimate`, `token_estimate_is_bytes_over_four`, `size_report_counts_bytes_the_way_wc_does`, `size_report_orders_largest_first_then_alphabetically` | `size_report_gives_reproducible_sizes_largest_first`: seven documents and the exact report | 32–37 |
| `trace_naming_exempts_readme` | `undated_trace_files_are_reported_without_failing_the_gate` | 39 |
| `session_status_requires_open_or_closed`, `session_status_rejects_duplicate_and_missing_status` | `session_status_must_be_one_open_or_closed`; the accepted values are in `open_sessions_are_reported_without_failing_the_gate` | 40, 41 |
| `sub_repo_index_without_an_orientation_head_is_reported`, `orientation_marker_silences_the_advisory`, `orientation_advisory_does_not_run_in_leaf_mode`, `sub_repo_profile_names_the_index_that_is_checked` | `sub_repo_indexes_without_an_orientation_head_are_reported`; the old profile test declared the same index the gate falls back to, so ignoring the profile passed. It now declares another | 42–44 |
| `orientation_advisory_never_fails_the_gate`, `size_advisory_accompanies_a_failing_gate_without_masking_it` | `advisories_accompany_a_failing_gate_without_masking_it` | 45 |

`startup_text_json_share_every_fact_and_diagnostic` stays and now has a memory answer among its
facts, in place of `non_json_startup_shares_the_same_facts` below (defect 46).

### `test_doc_check.py`: protocol and release (12 tests, now 8)

Kept: ahead without a changelog section, ahead with one, a section of another major version, behind,
a repository that is not the kit, no visible tag, highest version over newest tag. Removed:
`equal_protocol_and_tag_is_clean`, whose assertions are those of
`highest_semver_wins_over_newest_created`, with one tag less (defect 49). Merged:
`non_main_branch_silent_outside_installed_checkout`,
`detached_head_silent_outside_installed_checkout`, `installed_checkout_enforces_every_branch` and
`installed_checkout_enforces_detached_head`, in
`outside_main_only_the_installed_checkout_is_enforced` (defects 47, 48).

### `test_doc_check.py`: the memory answer at startup (21 tests, now 13)

| Before | Now in | Defects |
|---|---|---|
| `missing_entry_point_adds_nothing`, `installed_but_no_store_adds_nothing`, `store_present_adds_the_bounded_member_unchanged`, `health_warnings_move_into_advisories_and_out_of_the_member`, `health_only_payload_with_no_store_adds_no_memory_member`, `empty_health_list_is_silent_like_no_health_key_at_all` | `each_answer_becomes_a_member_an_advisory_or_nothing`: a table of six answers | 50, 51 |
| `non_json_startup_shares_the_same_facts` | `startup_text_json_share_every_fact_and_diagnostic` | 46 |
| `plain_invocation_without_startup_never_calls_recall` | The same name. The old test looked for a word that plain output never prints, so calling `recall` passed. The stand-in now leaves a file when called | 52 |
| `total_registration_loss_warns_through_the_real_cli`, `codex_hooks_file_deleted_warns_through_the_real_cli` | `a_lost_registration_is_reported_for_each_client`, which first sees both registered and silent | 53 |
| `pretty_printed_claude_session_warns_through_the_real_cli`, `a_claude_session_that_changes_format_mid_stream_warns_through_the_real_cli` | `a_claude_session_not_fully_read_is_reported`, each form with a store of its own | 54 |

Kept under a shorter name:

| Before | Now |
|---|---|
| `failing_recall_is_an_advisory_never_a_gate_failure` | `failing_recall_is_an_advisory_beside_a_real_failure` |
| `health_advisory_appears_and_disappears_through_the_real_recall_entry_point` | `only_a_recent_hook_failure_is_reported` |
| `deliberate_opencode_off_with_claude_and_codex_on_stays_silent_through_the_real_cli` | `a_client_turned_off_on_purpose_stays_silent` |
| `unreadable_hook_log_becomes_an_advisory_through_the_real_cli` | `an_unreadable_hook_log_is_reported` |
| `a_hook_entry_seeds_the_activation_record_through_the_real_cli` | `a_hook_seeds_the_activation_record`, which now reads the whole record |
| `recall_import_seeds_the_activation_record_through_the_real_cli` | `an_import_seeds_the_activation_record`, the same |
| `a_never_activated_codex_with_imported_sessions_stays_silent_through_the_real_cli` | `a_never_activated_client_with_imported_sessions_stays_silent` |

These tests, and every `--startup` run of the gate's tests, used the memory installed on the machine
or its real home. They now have a kit home of their own. The tests through the real `recall` also
set its time limit to 120 s, because the default 5 s would turn a slow machine into an extra
advisory. `slow_recall_is_an_advisory_never_a_gate_failure` still sets the limit to run out.

### `test_doc_evidence.py` (25 tests, now 18)

Kept: development gates, stale reviews, restart recovery, crossing of task or worktree, read-only
kinds, unborn repository, and the four finalization tests. Those four share one helper that stops
`finalize` after its first file. Its waits of 5 and 10 s, which a slow machine could exceed, are now
one limit of 300 s that only ends a hung test.

| Before | Now in | Defects |
|---|---|---|
| `missing_critic_refuses_then_real_registration_retry_passes` | `documentation_completion_and_metadata_only_finalization`, before the critic is registered | 55 |
| `altered_approved_version_refuses_completion`, `replaced_supporting_result_requires_fresh_final_review` | `replaced_or_altered_supporting_evidence_invalidates_final_review` | 56 |
| `snapshot_keeps_both_paths_of_staged_rename`, `index_stat_cache_is_ignored_but_staged_content_is_bound`, the staged file at the end of `stale_reviews_changed_untracked_paths_and_fresh_repair` | `index_stat_cache_is_ignored_but_staged_content_and_renames_are_bound` | 57, 58 |
| `successful_command_that_changes_content_is_not_passing_evidence` | `mechanical_and_focused_results_are_actual_failures` | 59 |
| `unchanged_affected_doc_changes_invalidate_review`, `missing_symlink_target_refuses_without_evidence_mutation` | `changed_or_missing_affected_document_refuses_without_evidence_mutation` | 60 |
| `altered_report_and_review_envelope_refuse`, `workflow_change_and_scope_record_tampering_refuse` | `altered_evidence_workflow_and_recorded_scope_refuse` | 64, 65 |
| `stale_unverifiable_and_invalid_shape_refuse_then_repair`, `missing_shape_and_affected_document_coverage_are_blocking` | `unapproved_or_incomplete_critic_result_refuses_then_repair`; the second old test had both faults in one result, so either check could be lost unseen. Each fault now stands alone | 66, 67 |

Two changes inside kept tests:

- `symlink_target_content_mode_and_resolved_identity_require_fresh_review` undoes the first two
  changes and sees the evidence valid again, instead of reviewing afresh after each (61–63).
- `finalization_artifact_change_rolls_back_metadata_before_record_publication` no longer closes and
  finalizes again afterwards. It checks that documents, modes, record and Git status are those of
  before, which leaves a later closure nothing to stumble on (68, 69). Finalizing a second time stays
  in the serialization test. Defects 70–72 cover the other three finalization tests.

### `test_doc_compat.py` (8), `test_doc_migrate.py` (17), `test_scope_guard.py` (20)

All kept. They guard foreign files, wrong targets, refusal before mutation, recovery at every
publication step, and the guard's challenge and retry. No pair exposes the same failure. In the first
file one function writes the review that five blocks spelled out, and the refusals are a table
(73–75). In the second, repeated imports moved to the top.

### The scope-guard test that failed on a slow machine

A denied edit may be retried in a later turn, or in the same turn after 0.2 s. The test starts the
hook as a process for each call, and at a fifth of a CPU more than 0.2 s passed between the first
two, so the second was allowed. The hook now runs on a stopped clock: the test gives it, through the
variable the hook already reads, a copy of the guard whose clock does not move. The same turn stays
closed and only the later turn can open it, which the old test could not tell apart from elapsed
time. The window is covered with a set clock by
`codex_same_turn_retry_opens_after_visible_reason_window`. Defects 76 and 77. At
`CPUQuota=20%` this test and the eight through the real `recall` pass.

### Seen on the way, not changed

- One Markdown file that is not UTF-8 stops the gate with a traceback instead of a named violation.
  The comment of `size_report_degrades_instead_of_raising` already recorded it.
- The message for an obsolete external scope says that harness v8 requires the inline form; the
  installed version is 9.
- `INVENTORY DRIFT` and `DUPLICATE INDEX`, the two checks of meta mode, have no test, before or after.
- Two protections are double, so breaking one alone fails no test, old or new: the content of the
  index in a snapshot, and the flag of a command that changed content where completion reads it. The
  defects 57 and 59 therefore break what the user sees.

### Defects

Each patch applies to `a1f4619` with `git apply`. The command is
`python3 -m pytest -q <test>`; each exited 1 for the reason shown in the log beside the patch.

| Patch | Test that fails |
|---|---|
| `01-fenced-scope-counts` | `test_doc_check.py::test_absent_multiline_and_fenced_example_scopes_are_accepted` |
| `02-scope-limited-to-one-line` | `test_doc_check.py::test_absent_multiline_and_fenced_example_scopes_are_accepted` |
| `03-empty-scope-accepted` | `test_doc_check.py::test_malformed_scopes_are_refused_even_where_scope_is_optional` |
| `04-external-scope-accepted` | `test_doc_check.py::test_malformed_scopes_are_refused_even_where_scope_is_optional` |
| `05-scope-required-only-in-index` | `test_doc_check.py::test_required_routing_docs_each_need_one_valid_scope` |
| `06-sidecar-accepted` | `test_doc_check.py::test_legacy_instruction_files_are_refused` |
| `07-inline-code-read-as-link` | `test_doc_check.py::test_only_real_links_are_checked_in_every_document` |
| `08-fenced-code-read-as-link` | `test_doc_check.py::test_only_real_links_are_checked_in_every_document` |
| `09-nested-documents-skipped` | `test_doc_check.py::test_only_real_links_are_checked_in_every_document` |
| `10-archive-not-indexed` | `test_doc_check.py::test_only_real_links_are_checked_in_every_document` |
| `11-ignored-target-passes` | `test_doc_check.py::test_only_an_ignored_link_target_is_reported` |
| `12-untracked-target-reported` | `test_doc_check.py::test_only_an_ignored_link_target_is_reported` |
| `13-tracked-target-reported` | `test_doc_check.py::test_only_an_ignored_link_target_is_reported` |
| `14-dotdot-not-resolved` | `test_doc_check.py::test_link_outside_any_git_repository_is_reported` |
| `15-symlink-followed` | `test_doc_check.py::test_a_linked_symlink_is_judged_by_its_own_entry_not_its_target` |
| `16-empty-release-accepted` | `test_doc_check.py::test_every_invalid_profile_value_is_named` |
| `17-schema-version-unchecked` | `test_doc_check.py::test_every_invalid_profile_value_is_named` |
| `18-harness-file-accepted` | `test_doc_check.py::test_every_invalid_profile_value_is_named` |
| `19-index-suffix-unchecked` | `test_doc_check.py::test_every_invalid_profile_value_is_named` |
| `20-doc-max-lines-unchecked` | `test_doc_check.py::test_every_invalid_profile_value_is_named` |
| `21-release-key-unknown` | `test_doc_check.py::test_optional_profile_keys_are_accepted` |
| `22-version-7-accepted` | `test_doc_check.py::test_unsupported_harness_versions_name_the_way_out` |
| `23-version-8-accepted` | `test_doc_check.py::test_unsupported_harness_versions_name_the_way_out` |
| `24-duplicate-plan-hidden` | `test_doc_check.py::test_invalid_and_duplicate_statuses_stay_open_and_visible` |
| `25-duplicate-issue-hidden` | `test_doc_check.py::test_invalid_and_duplicate_statuses_stay_open_and_visible` |
| `26-duplicate-plan-status-accepted` | `test_doc_check.py::test_invalid_and_duplicate_statuses_stay_open_and_visible` |
| `27-failed-plan-refused` | `test_doc_check.py::test_every_plan_status_is_valid_and_only_unfinished_plans_are_open` |
| `28-context-sections-case-sensitive` | `test_doc_check.py::test_living_context_accepts_only_the_canonical_sections` |
| `29-context-fence-ignored` | `test_doc_check.py::test_living_context_accepts_only_the_canonical_sections` |
| `30-absent-context-raises` | `test_doc_check.py::test_a_missing_living_context_is_reported_not_raised` |
| `31-archive-size-reported` | `test_doc_check.py::test_the_archive_may_grow_and_hold_dated_sections` |
| `32-size-limit-inclusive` | `test_doc_check.py::test_size_report_gives_reproducible_sizes_largest_first` |
| `33-size-counts-splitlines` | `test_doc_check.py::test_size_report_gives_reproducible_sizes_largest_first` |
| `34-size-bytes-from-text` | `test_doc_check.py::test_size_report_gives_reproducible_sizes_largest_first` |
| `35-size-order-lost` | `test_doc_check.py::test_size_report_gives_reproducible_sizes_largest_first` |
| `36-token-divisor-changed` | `test_doc_check.py::test_size_report_gives_reproducible_sizes_largest_first` |
| `37-size-limit-not-read` | `test_doc_check.py::test_size_report_gives_reproducible_sizes_largest_first` |
| `38-thin-index-without-size` | `test_doc_check.py::test_thin_index_limit_is_configurable_and_zero_disables_it` |
| `39-trace-readme-reported` | `test_doc_check.py::test_undated_trace_files_are_reported_without_failing_the_gate` |
| `40-session-duplicate-accepted` | `test_doc_check.py::test_session_status_must_be_one_open_or_closed` |
| `41-closed-session-refused` | `test_doc_check.py::test_open_sessions_are_reported_without_failing_the_gate` |
| `42-sub-repo-profile-ignored` | `test_doc_check.py::test_sub_repo_indexes_without_an_orientation_head_are_reported` |
| `43-orientation-marker-ignored` | `test_doc_check.py::test_sub_repo_indexes_without_an_orientation_head_are_reported` |
| `44-orientation-in-leaf-mode` | `test_doc_check.py::test_sub_repo_indexes_without_an_orientation_head_are_reported` |
| `45-advisories-hidden-by-failure` | `test_doc_check.py::test_advisories_accompany_a_failing_gate_without_masking_it` |
| `46-memory-missing-from-text` | `test_doc_check.py::test_startup_text_json_share_every_fact_and_diagnostic` |
| `47-installed-checkout-only-on-main` | `test_doc_check.py::test_outside_main_only_the_installed_checkout_is_enforced` |
| `48-every-checkout-enforced` | `test_doc_check.py::test_outside_main_only_the_installed_checkout_is_enforced` |
| `49-equal-protocol-refused` | `test_doc_check.py::test_highest_semver_wins_over_newest_created` |
| `50-health-left-in-member` | `test_doc_check.py::test_each_answer_becomes_a_member_an_advisory_or_nothing` |
| `51-empty-member-kept` | `test_doc_check.py::test_each_answer_becomes_a_member_an_advisory_or_nothing` |
| `52-plain-run-calls-recall` | `test_doc_check.py::test_plain_invocation_without_startup_never_calls_recall` |
| `53-lost-registration-stops-at-first` | `test_doc_check.py::test_a_lost_registration_is_reported_for_each_client` |
| `54-lost-records-not-reported` | `test_doc_check.py::test_a_claude_session_not_fully_read_is_reported` |
| `55-critic-not-required` | `test_doc_evidence.py::test_documentation_completion_and_metadata_only_finalization` |
| `56-approved-version-not-checked` | `test_doc_evidence.py::test_replaced_or_altered_supporting_evidence_invalidates_final_review` |
| `57-staging-an-untracked-file-not-bound` | `test_doc_evidence.py::test_index_stat_cache_is_ignored_but_staged_content_and_renames_are_bound` |
| `58-rename-loses-old-path` | `test_doc_evidence.py::test_index_stat_cache_is_ignored_but_staged_content_and_renames_are_bound` |
| `59-content-changing-command-passes` | `test_doc_evidence.py::test_mechanical_and_focused_results_are_actual_failures` |
| `60-regular-document-not-bound` | `test_doc_evidence.py::test_changed_or_missing_affected_document_refuses_without_evidence_mutation` |
| `61-symlink-content-not-bound` | `test_doc_evidence.py::test_symlink_target_content_mode_and_resolved_identity_require_fresh_review` |
| `62-symlink-mode-not-bound` | `test_doc_evidence.py::test_symlink_target_content_mode_and_resolved_identity_require_fresh_review` |
| `63-symlink-identity-not-bound` | `test_doc_evidence.py::test_symlink_target_content_mode_and_resolved_identity_require_fresh_review` |
| `64-workflow-change-accepted` | `test_doc_evidence.py::test_altered_evidence_workflow_and_recorded_scope_refuse` |
| `65-altered-report-accepted` | `test_doc_evidence.py::test_altered_evidence_workflow_and_recorded_scope_refuse` |
| `66-shape-not-required` | `test_doc_evidence.py::test_unapproved_or_incomplete_critic_result_refuses_then_repair` |
| `67-coverage-not-required` | `test_doc_evidence.py::test_unapproved_or_incomplete_critic_result_refuses_then_repair` |
| `68-rollback-loses-mode` | `test_doc_evidence.py::test_finalization_artifact_change_rolls_back_metadata_before_record_publication` |
| `69-rollback-leaves-a-file` | `test_doc_evidence.py::test_finalization_artifact_change_rolls_back_metadata_before_record_publication` |
| `70-rollback-overwrites-concurrent-date` | `test_doc_evidence.py::test_finalization_metadata_ownership_conflict_preserves_concurrent_value` |
| `71-concurrent-body-edit-accepted` | `test_doc_evidence.py::test_finalization_detects_concurrent_body_edit_and_preserves_it` |
| `72-task-lock-waits` | `test_doc_evidence.py::test_finalization_serializes_every_task_mutation_and_allows_other_tasks` |
| `73-compat-review-repo-unchecked` | `test_doc_compat.py::test_report_refusals_on_invalidation_and_stale_reviews` |
| `74-compat-environment-unchecked` | `test_doc_compat.py::test_report_refusals_on_invalidation_and_stale_reviews` |
| `75-compat-kit-inputs-unchecked` | `test_doc_compat.py::test_kit_input_tampering_refuses_report` |
| `76-retry-never-opens-for-a-later-turn` | `test_scope_guard_adapters.py::test_codex_degraded_retry_requires_a_later_turn` |
| `77-retry-opens-in-the-same-turn` | `test_scope_guard_adapters.py::test_codex_degraded_retry_requires_a_later_turn` |

## Part E — The twelve slowest tests outside session memory

No test is removed or merged. Ten are cheaper, two stay as they were apart from a longer hang guard.
Every interrupted line, case and refusal that the twelve covered is still covered.

Most of the 1,059 s in the baseline was the machine, not the tests: the slowest test, 189 s there,
takes 10 to 17 s alone. The table was measured on one tree before and one after, each test alone, the
two versions one right after the other. CPU time (user and system, with child processes) is the
figure that the machine's load changes least.

| Test | Baseline suite, s | Alone before: wall / CPU, s (load) | Alone after: wall / CPU, s (load) |
|---|---|---|---|
| `test_a_review_park_the_second_reading_rejects_returns_the_task_with_the_action` | 189 | 10.0 / 5.5 (59.81) | 2.7 / 1.9 (52.01) |
| `test_m3_hardening_sweep_staged_claim_conflicts_with_a_rival_roots_live_task` | 158 | 96.3 / 16.4 (52.01) | 9.2 / 6.5 (19.35) |
| `test_m3_hardening_sweep_body_succeeds` | 112 | 79.4 / 11.8 (17.60) | 7.5 / 5.5 (11.23) |
| `test_copy_retires_owned_dangling_legacy_and_preserves_foreign` | 101 | 60.0 / 50.0 (11.29) | 39.2 / 34.8 (9.16) |
| `test_m3_review7_p1b_python_line_interruption_sweep_leaves_locks_free` | 100 | 56.5 / 10.4 (8.31) | 5.3 / 4.1 (8.79) |
| `test_m3_hardening_sweep_rollback_statement_itself_fails` | 99 | 626.5 / 16.3 (8.81) | 16.1 / 6.4 (65.78) |
| `test_opt_in_dashboard_uninstall_safety_dry_run_foreign_stop_failure_and_state_preservation` | 73 | 48.6 / 45.8 (56.90) | 19.5 / 18.0 (28.56) |
| `test_each_measure_launches_one_convergence_review` | 73 | 23.6 / 14.0 (22.77) | 3.7 / 3.0 (19.46) |
| `test_claude_only_then_combined_installed_delivery` | 55 | 14.7 / 11.8 (19.46) | 16.9 / 12.0 (17.94) |
| `test_symlink_retires_owned_registration_and_preserves_modified_legacy` | 42 | 27.4 / 18.8 (17.52) | 18.2 / 12.9 (17.08) |
| `test_opt_in_board_install_copy_and_symlink_and_get_sh_local_repo` | 29 | 18.9 / 16.7 (16.34) | 14.1 / 11.8 (13.56) |
| `test_copy_lifecycle` | 28 | 18.0 / 16.3 (12.73) | 18.4 / 16.7 (12.40) |
| **All twelve** | 1059 | 1080 / 234 | 171 / 134 |

The load is the machine's one-minute average when the run started. The 626 s of the failed-rollback
sweep fell in a surge of load that began during that run; an earlier run of the same version alone took 262 s at
load 34. The wall-time total before is therefore inflated, and the CPU total, 234 s to 134 s, is the
fair comparison of work. What the sweeps save beyond it is waiting for the disk.

### Where the time went, and what changed

**The four interruption sweeps** (`test_m3_hardening_sweep_staged_claim_conflicts_with_a_rival_roots_live_task`,
`..._sweep_body_succeeds`, `..._sweep_rollback_statement_itself_fails` in
`test_supervision_cleanup_delivery.py`, and `test_m3_review7_p1b_python_line_interruption_sweep_leaves_locks_free`
in `test_supervision_cross_runtime.py`). Each interrupts one operation at every Python line it executes
in `store.py` and `ledger.py`, 646 to 735 lines. For each line the test created one or two stores and
a ledger, bound sessions, created a task, and waited for the disk at every commit.

- The scenario is created once. Every run starts from a copy of its files, in new inodes at the same
  path, so no run sees a lock or a row that another one left.
- SQLite's `synchronous` is off on the connections under test. The interrupt is raised inside the
  process. What a power cut would leave on the disk was never in question, and the locks, the
  journal and every statement are the same.
- The tracer no longer follows frames of other files, whose lines it did not count.
- No point is dropped. The ordered list of (file, line) that the uninterrupted operation executes was
  recorded before and after. It is identical in three of the four. In the rival-claim sweep the list
  has two lines more (705 to 707), because the ledger now sits one directory deeper and its
  constructor checks each parent. The interrupted lines were recorded too, and are that list exactly.
- `test_m3_hardening_sweep_ordinary_exception_in_body` shares the helper and got the same change.
- The body-succeeds sweep and the p1b sweep interrupt the same operation and stay separate, as the audit of
  2026-12-23 decided: the first checks the claims and the locks from a new connection, the second that the
  interrupted store itself is still usable. Defect 04 is caught by the first alone, defect 05 by the second alone.

**The two review tests** (`test_a_review_park_the_second_reading_rejects_returns_the_task_with_the_action`,
`test_each_measure_launches_one_convergence_review` in `test_supervision_review.py`). About twenty and
forty commands of the CLI, a new interpreter for each, another for each discovery of the native server, a disk
flush for each commit, and 2.4 and 4.8 s of sleeping.

- In these two tests each command is the CLI's own `main()` in the test's process. It still parses
  its arguments, opens the state from disk, talks to the native server over its socket and starts
  the reviewer as a process. With `AI_KIT_SUPERVISION_TEST_CLI`, which points the suite at an
  installed copy, they run that copy's process and really wait, as before.
- The test moves the clock instead of sleeping. Every reading of the clock also moves it 2 ms.
- The discovery fixture answers from a shell script instead of an interpreter, for the whole file.
- `test_each_measure...` used to build a fifth account that no case used. It uses it for the first case.
- What only separate processes show, that nothing depends on memory kept between two commands, is
  still shown by the other 15 tests of the file. They run the same sequence through processes, with an upheld
  challenge and with a rejected park.
- A dependence on the machine's speed was found and removed. A tick waits 0.5 s for the reviewer it
  started and otherwise leaves its verdict to a later tick. At load 71 the stub took longer and the
  first test failed. In this file a tick is now repeated once the reviewer has ended. The first test
  also makes that limit run out on purpose: it holds the reviewer, checks that the task stays active
  with the review running and no park, then releases it and sees the verdict read by the next tick.
  With defect 19 the tests of these two supervision files that concern reviews all passed before this change.

**The installer tests.** For every asset the installer starts one Python process for its digest, and the
uninstaller two, besides several small shell processes. The cost is the number of assets times the number of runs.
An installation for all four clients has 97 assets. Its installation started 111 Python processes and its
uninstallation 204, a dry run of the uninstallation as many.

- `test_opt_in_dashboard_uninstall_safety_dry_run_foreign_stop_failure_and_state_preservation` runs
  the uninstaller four times. It now installs for one client instead of four. Stopping the server,
  refusing a modified copy, refusing when the server does not stop and keeping the board's database do
  not depend on the client. The board skill is now also checked before the uninstallation, so its
  absence afterwards means something.
- `test_opt_in_board_install_copy_and_symlink_and_get_sh_local_repo` cloned the repository and packed
  its history into the archive. The archive now holds the tracked files as they are in the checkout and,
  like a published one, no history. The default bootstrap is checked on the plan that `get.sh --dry-run`
  prints. A real default bootstrap from an archive is in `tests/test_get_install.sh`. The board skill
  is now checked for all four clients, installed and removed, where only one was checked.
- `test_copy_retires_owned_dangling_legacy_and_preserves_foreign` and
  `test_symlink_retires_owned_registration_and_preserves_modified_legacy` share one scenario. It
  installs for the three clients that automatic av registered itself in. Retirement with
  Antigravity CLI also selected moved to `test_retirement_only_changes_selected_runtime`, whose second
  installation now selects it (defect 12). The scenario reinstalled twice. The second time nothing was
  registered any more, and that state, an installed helper with nothing registered, is reinstalled
  by `test_preserves_foreign_registration_path`, which checks the same registries (defect 11). The dry
  run of the uninstallation stays in both: only there does a legacy file that the kit owns face it.

**Left as they are**: `test_claude_only_then_combined_installed_delivery` and `test_copy_lifecycle` in
`test_supervision_install.py`. Nearly all their time is two installations and one or two
uninstallations of about 40 assets. Symlink mode would be cheaper and prove less: through a link
the installed command could import a module that the installer forgot to copy. The dry run in the
lifecycle is the check that the audit of 2026-10-27 relied on when it removed another test.

**Hang guards.** The installer tests ended a command after 60 s. On the busy machine one uninstallation took 46 s,
and at a higher load two installations ran into the limit. The guard is now 600 s. These numbers only
end a command that hangs. No product limit is behind them.

### Injected defects

Each patch was applied to the product code in a separate checkout holding the changed tests, and the
test named here failed for the reason given. Run `git apply NN-*.patch`, then
`python3 -m pytest -q -p no:cacheprovider <file> -k <test>`.

| Patch | Fails | With |
|---|---|---|
| 01 no outer guard around a transaction's cleanup | rival-claim sweep, failed-rollback sweep | `database is locked` |
| 02 an interrupt after the state commit becomes a committed-outcome error | body-succeeds sweep, p1b sweep | another exception than the interrupt |
| 03 an interrupt is replaced by the rollback's own failure | failed-rollback sweep | `RollbackFailed` instead of the interrupt |
| 04 the ledger commits before the state | body-succeeds sweep | a live task without its claim |
| 05 only ordinary exceptions roll a ledger transaction back | p1b sweep | `Cannot operate on a closed database`: the ledger is no longer usable |
| 06 a rejected park loses its action | `test_a_review_park...` | the action is `None` |
| 07 the spacing between assessments is five times too long | `test_a_review_park...` | `stale execution fence`: no new wake |
| 08 the overrun review comes at nine times the estimate | `test_each_measure...` | no review |
| 09 the time review is requested at every tick | `test_each_measure...` | two reviews |
| 10 the OpenCode registration is not retired | both automatic av tests | still registered |
| 11 a reinstallation registers when nothing is registered | `test_preserves_foreign_registration_path` | the registry changed |
| 12 no retirement when Antigravity CLI is also selected | `test_retirement_only_changes_selected_runtime` | the three hooks remain |
| 13 the uninstaller's dry run removes copies | both automatic av tests | the home changed |
| 14 the uninstallation goes on when the server does not stop | dashboard test | exit 0 instead of 1 |
| 15 the uninstaller runs a modified dashboard | dashboard test | the foreign code ran |
| 16 the board skill is not installed for OpenCode | board test | the skill is missing |
| 17 the bootstrap installs the board by default | board test | the board is in the plan |
| 18 the installer needs a git checkout | board test | the installation from the archive fails |
| 19 a reviewer slower than the tick counts as unavailable | `test_a_review_park...` | `unavailable` instead of `running` |

### Runs

- The six files together, one process, load 25 at the start and above 300 during the run: 108 passed, 1 failed.
  `test_copy_retires_owned_dangling_legacy_and_preserves_foreign` ran into the 600 s guard on a script
  that only prints one line and exits. In the same minutes a plain `tail` and `ls` took 20 minutes on that
  machine, so the likely cause is starvation; it was not proven.
- `test_auto_av_install.py` again, load 13: 7 passed in 111 s, that test in 40 s.
- Each of the twelve alone, before and after: all 24 runs passed.
- The two review tests with `AI_KIT_SUPERVISION_TEST_CLI` set, through separate processes and real waiting: 2 passed in 42 s.

### Found in the product, not changed

- **A review's verdict can be lost.** `collect()` in `shared/supervision/review.py` reads the verdict
  first and then checks whether the reviewer still runs. A reviewer that writes its verdict and ends
  between the two is recorded as unavailable, with a valid verdict on the disk. A challenged park then takes
  effect without its second reading. Shown by writing the verdict between the two steps. The window is short and
  grows with the machine's load. Reading the verdict again once the process has ended would close it.
- **Installing and uninstalling start one or two Python processes for each asset** (`item_digest` in
  `install.sh` and `uninstall.sh`). This is what the installer tests still cost, and what a user waits for. One
  process for all the digests of a run would remove most of it.
- The tests of `test_supervision_install.py` leave each temporary home behind, about 0.4 MB for each test
  run. The audit of 2026-10-27 kept temporary artifacts on purpose.
