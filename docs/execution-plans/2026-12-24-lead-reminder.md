---
status: completed
---
# Remind the operator's session to use documents and workers

[Approved brief](https://github.com/malemi/pa2s/blob/main/docs/briefs/2026-12-24-lead-reminder.md)

One owner, two milestones, no dependency on other open plans. The work is merged only after patch release 9.20.1 and the test pruning that precedes it; `main` is taken in before the closure and the final review.

## Design

The `verification-warnings` feature becomes the home of two independent advisory notices. No new installer feature is added.

**Hook**, `claude/scripts/lead-reminder-hook.py`, installed beside the existing Claude adapter. It uses the standard library only and keeps one small file per session under `verification-warnings/state/lead-reminder/`, holding the calls and characters counted since the last operator message, or a mark that the reminder is spent.

| Event | Action |
|---|---|
| `UserPromptSubmit` | Write a zero count, unless the prompt opens with a tag the client writes on machine messages: `<task-notification`, `<agent-message` or `<cross-session-message`. Remove files older than a week. |
| `PostToolBatch` | Without a count on file, do nothing: no operator message has been seen, as when the reminder is switched on in the middle of a turn. A call to `Agent`, `Task`, `Workflow` or `SendMessage` marks the reminder as spent. Calls that only coordinate are ignored: `TaskOutput`, `TaskStop`, `ListAgents`, `ToolSearch`, `ReadNotifications`, `Monitor`, `TodoWrite`, `AskUserQuestion`, `ExitPlanMode`, `SendFeedback`. Every other call adds one call and the characters of its result. At 20 calls or 60,000 characters, mark it as spent, then print the text as `additionalContext`. |

It stops before reading or writing any count when the payload carries `agent_id`, which marks a worker, or when `CLAUDE_CODE_SESSION_ATTENDED` is not `1`, which marks a headless run. A worker's payload names the lead's session, so this is also what keeps its calls out of the lead's count. The mark is saved before the text is printed, so a failure can lose a reminder but cannot repeat one.

**Text.** "Reminder from the PA²S kit, advice only. Since the operator's last message this session has made N tool calls itself, taken in M characters of their output, and handed nothing to a worker. It needs its context for the operator. If you have not checked the documents yet, open the one that the index (`docs/README.md`) names for this subject. If that does not settle it, give what is left to a worker: state the goal and tell it to start from `docs/`. If little is left, just finish."

**Registration**, `shared/scripts/verification_warnings_register.py`. A `--notice lead-reminder` option selects the new notice for `on`, `off` and `status`; without it these actions keep their present meaning. `unregister`, which the uninstaller calls, removes both. Switching the reminder off by either route also deletes its counters. The registered command is `python3 -I -S "<hook>" 2>/dev/null; exit 0` with a one-second timeout, the most that a hang can add to a batch. The closing `exit 0` is what keeps a missing script from ending the turn.

**Command**, `claude/commands/lead-reminder.md`: `/lead-reminder on|off|status`. `/ai-help` prints its state.

## M1 — Reminder, switch and proof

1. Hook, registration, installer lines, command and `/ai-help` line.
2. `tests/test_lead_reminder.py` runs the exact registered command from an installed copy: each threshold alone, once per operator message, no restart on a worker's report, coordination calls not counted, a worker's calls neither counted nor written, silence for headless runs, after delegation, without a count on file and with a damaged one; then the two switches' independence, foreign hooks and uninstall.
3. `tests/lead_reminder_native.py` drives the real client in an isolated home against a scripted local model and reads the recorded requests, covering the brief's acceptance on the real client, including the delay a hang adds. Its local model answers with scripted tool calls, which the existing one cannot do. It spends no model tokens.
4. Documentation: `docs/verification-warnings.md` gains the reminder's behavior, limits and measured rates; the document index, command table, tutorial, installer text and `CHANGELOG.md` (`Unreleased`) name it.

Verification: both new tests, the existing tests that name `verification-warnings`, the installer and tutorial coverage tests, `doc-check.py`, and the measured time of one hook call.

A fresh reviewer judges the whole change from the diff and the recorded results below. This is the milestone review of M1; the same reviewer checks the repairs it asks for. The branch then waits for patch release 9.20.1. The closure and the final review run once, on the merged content that ships, and a different fresh reviewer gives the final verdict. Merging, releasing and switching on belong to the requester.

## Results

`tests/lead_reminder_native.py` passes on Claude Code 2.1.357 and 2.1.323, on Linux, with all eight checks:

- 25 calls bring one reminder, with the result of call 20; the next message starts a new count, and 75,000 characters bring one;
- a session that starts a worker and then makes 25 calls gets none; the 78 calls that this worker makes after the next operator message bring none to it or to the session;
- with the script missing, or exiting with status 2, a turn of 25 calls ends in 3 to 4 seconds; with the script hanging, in 30 seconds, about one for each batch;
- a headless run makes 25 calls and gets none.

The proof fails where it should. In a copy without the worker check, the worker's calls bring a reminder. Without the headless check, the headless run gets one. When starting a worker does not count as handing over, the session gets one.

One call of the registered command takes a median of 35 milliseconds, and at most 64 in 40 calls, with a result of 30,000 characters.

Three `Read` calls of 25,000 characters each also bring the reminder on 2.1.357, so the results of `Read` are counted as those of `Bash` are.

The milestone review approved commit `8b03a32` and asked for no repairs. Its remark that no test held the one-second timeout is answered by an assertion in `tests/test_lead_reminder.py`. Two remarks are left open: calls to task-list tools such as `TaskCreate`, where the client has them, count toward the 20; and `unregister` removes both hooks for Claude Code but names only verification warnings in its message.

## M2 — No broken hook of the kit stops the client

Every command that the kit registers ends in `; exit 0` and has a time limit. That was missing from `verification-warnings` (Claude Code and Codex), from the model router and from the re-read pass; the last two had no time limit either.

- `verification_warnings_register.py` writes the guarded form and still recognizes the older one, so `on`, `off` and `status` work before an update has corrected it. `/router` and `/sc` give the guarded form in the entry that they tell the session to write.
- `shared/scripts/repair_hooks.py` corrects older registrations. `install.sh` runs it for each selected client, whatever features are selected. It appends to the kit's own commands where they stand, and leaves alone any command that is more than Python and one of the kit's scripts. If an older `register.py` stays installed, which `--on-exist skip` allows, it leaves `verification-warnings` alone and says so, because that script could not switch the new form off. An update that leaves the feature out, as the default one does, therefore brings the current `register.py` along where it finds the older hook, and nothing else of the feature.
- Codex runs a changed hook only after the operator trusts it again in `/hooks`; the installer says so.
- The scope guard keeps refusing when its script is missing.

`tests/test_hook_guards.py` takes the commands from the register scripts and from the two command documents, runs each without its script, and runs an update over older registrations. `tests/hook_guards_native.py` breaks all the hooks at once in Claude Code 2.1.357 and Codex 0.180.0. With the scripts missing or crashing, a turn ends in 1 to 2 seconds. With all of them hanging it still ends, after 73 seconds for two calls in Claude Code and 42 for one in Codex, because each hook is given up to its limit: 10 seconds for a call or a prompt. With `--before`, the same test shows what the older commands stopped.

OpenCode was tried once with a changed copy of `tests/opencode_plugins_native.py`: a write goes on when the plugin links point nowhere, and when the plugins load but their scripts are missing. Antigravity CLI was not run. Its only kit hook is the memory hook, whose command the fast test runs without its script.

The reviewer who approved M1 approved this addition on commit `fe4095a` and asked for no repairs.

Rollback: revert the commits of M2. The corrected registrations keep working with the older scripts; an older `register.py` cannot remove them, so switch the feature off first.

## Closure

The branch contains 9.20.1. On that content both real-client tests pass with the results given above: the reminder on Claude Code 2.1.357 and 2.1.323, the hooks on Claude Code 2.1.357 and Codex 0.180.0. The tests that name `verification-warnings` pass, and so do the installer, help and tutorial tests. On the pull request, GitHub passes the whole suite on Linux and its macOS job. With several times more processes waiting than the machine has cores, one call of the reminder's command took a median of 45 milliseconds.

In an isolated home set up with 9.20.0, the default update corrected the `verification-warnings` hook where it was on, on Claude Code and Codex, and changed no other setting. The hook could then be switched off, and the next update left it off. `docs/scope-guard.md` says what the guard does without its script and how to go on.

The completion record is `doc-completion/lead-reminder-2.json` in the Git directory of the branch's worktree. The approved versions and the reviewers' reports are beside it, in `lead-reminder-evidence/`. Removing the worktree deletes both. The final verdict comes from a reviewer who has not judged this work before; the full completion check and `finalize` follow it.

## Rollback

`/lead-reminder off` stops it at once. Reverting the branch removes the code; nothing else stores data or depends on it.
