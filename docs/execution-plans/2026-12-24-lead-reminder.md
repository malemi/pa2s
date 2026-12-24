---
status: active
---
# Remind the operator's session to use documents and workers

[Approved brief](https://github.com/malemi/pa2s/blob/main/docs/briefs/2026-12-24-lead-reminder.md)

One owner, one milestone, no dependency on other open plans. The work is merged only after patch release 9.20.1 and the test pruning that precedes it; `main` is taken in before the final review.

## Design

The `verification-warnings` feature becomes the home of two independent advisory notices. No new installer feature is added.

**Hook**, `claude/scripts/lead-reminder-hook.py`, installed beside the existing Claude adapter. It uses the standard library only and keeps one small file per session under `verification-warnings/state/lead-reminder/`, holding the calls and characters counted since the last operator message, or a mark that the reminder is spent.

| Event | Action |
|---|---|
| `UserPromptSubmit` | Write a zero count, unless the prompt opens with a tag the client writes on machine messages: `<task-notification`, `<agent-message` or `<cross-session-message`. Remove files older than a week. |
| `PostToolBatch` | Without a count on file, do nothing: no operator message has been seen, as when the reminder is switched on in the middle of a turn. A call to `Agent`, `Task`, `Workflow` or `SendMessage` marks the reminder as spent. Calls that only coordinate are ignored: `TaskOutput`, `TaskStop`, `ListAgents`, `ToolSearch`, `ReadNotifications`, `Monitor`, `TodoWrite`, `AskUserQuestion`, `ExitPlanMode`, `SendFeedback`. Every other call adds one call and the characters of its result. At 20 calls or 60,000 characters, mark it as spent, then print the text as `additionalContext`. |

It stops before reading or writing any count when the payload carries `agent_id`, which marks a worker, or when `CLAUDE_CODE_SESSION_ATTENDED` is not `1`, which marks a headless run. A worker's payload names the lead's session, so this is also what keeps its calls out of the lead's count. The mark is saved before the text is printed, so a failure can lose a reminder but cannot repeat one.

**Text.** "Reminder from the PA²S kit, advice only. Since the operator's last message this session has made N tool calls itself and has handed nothing to a worker. It needs its context for the operator. If you have not checked the documents yet, open the one that the index (`docs/README.md`) names for this subject. If that does not settle it, give what is left to a worker: state the goal and tell it to start from `docs/`. If little is left, just finish."

**Registration**, `shared/scripts/verification_warnings_register.py`. A `--notice lead-reminder` option selects the new notice for `on`, `off` and `status`; without it these actions keep their present meaning. `unregister`, which the uninstaller calls, removes both. Switching the reminder off by either route also deletes its counters. The registered command is `python3 -I -S "<hook>" 2>/dev/null; exit 0` with a one-second timeout, the most that a hang can add to a batch. The closing `exit 0` is what keeps a missing script from ending the turn.

**Command**, `claude/commands/lead-reminder.md`: `/lead-reminder on|off|status`. `/ai-help` prints its state.

## M1 — Reminder, switch and proof

1. Hook, registration, installer lines, command and `/ai-help` line.
2. `tests/test_lead_reminder.py` runs the exact registered command from an installed copy: each threshold alone, once per operator message, no restart on a worker's report, coordination calls not counted, a worker's calls neither counted nor written, silence for headless runs, after delegation, without a count on file and with a damaged one; then the two switches' independence, foreign hooks and uninstall.
3. `tests/lead_reminder_native.py` drives the real client in an isolated home against a scripted local model and reads the recorded requests, covering the brief's acceptance on the real client, including the delay a hang adds. Its local model answers with scripted tool calls, which the existing one cannot do. It spends no model tokens.
4. Documentation: `docs/verification-warnings.md` gains the reminder's behavior, limits and measured rates; the document index, command table, tutorial, installer text and `CHANGELOG.md` (`Unreleased`) name it.

Verification: both new tests, the existing tests that name `verification-warnings`, the installer and tutorial coverage tests, `doc-check.py`, and the measured time of one hook call.

An independent milestone review follows. Then `doc-end` with `doc-critic`, `main` taken in, and a separate final review that repeats the native test. The branch is handed over unmerged; merging, releasing and switching on belong to the requester.

## Rollback

`/lead-reminder off` stops it at once. Reverting the branch removes the code; nothing else stores data or depends on it.
