---
name: pa2s-settings
description: Show or change PA²S settings, memory capture, scope guard, verification warnings, lead reminders, answer checks, autonomy, OpenCode migration or orchestration.
---

# PA²S settings

Use the active client (`claude`, `codex`, `opencode`, `agy`) and kit
directory `${PA2S_HOME:-$HOME/.config/pa2s}`. Check installed files before
offering controls. With no arguments or a request to list settings, show
only available choices, effects and an example for this client, such as
`$pa2s-settings scope-guard status` in Codex. Use `pa2s-status` for
read-only health and memory registration. Listing settings never changes
state or applies an instruction override.

Look under `actions/<client>/` in the kit directory. Claude Code and
OpenCode use `<control>.md`, Codex uses `<control>/SKILL.md`. Antigravity
CLI has no private action files. Use only these fixed controls. Use the private filename given in
parentheses where it differs from the action name.

- `scope-guard` manages checks against the declared work scope.
- `verification-warnings` manages advisory checks before completion.
- `lead-reminder` manages Claude Code reminders for the lead.
- `recheck QUESTION` (`sc`) reviews an answer against a checklist. Claude Code
  also supports `on`, `off`, `status` and `unregister`.
- `answer QUESTION` (`nr`) answers from memory without investigating.
- `autonomy [TASK]` (`av`) resumes autonomous work on the requested task.
- In OpenCode, `migrate-check` checks migration readiness. For
  `migrate-from-cc`, read `migrate-from-cc/SKILL.md` in the same directory.
  For `orchestrator`, use the installed orchestrator agent and read both
  `orchestrator.md` and `orchestrator/SKILL.md` there. If the current
  agent cannot switch to the primary orchestrator, tell the operator
  to select orchestrator in the agent picker and repeat the task there. Reading a
  command file alone does not switch agents.

For a requested control, read its entire installed workflow and follow
it with only the requested arguments. Resolve sibling files beside that
workflow. Treat embedded command substitutions as steps to run yourself.
Explain the effect and scope before applying an explicitly requested
change. Never infer activation from a question or a status request.

For `memory on` or `memory off`, check that the client has `pa2s-recall`.
Explain that this changes automatic session capture for that client and
keeps stored sessions. Use the installed launcher directly. Inspect
`python3 -B "${PA2S_HOME:-$HOME/.config/pa2s}/pa2s" recall on --help`
or the same command with `off`, then run that launcher without `--help`
with the active client as its argument. Use `--dry-run` for a preview. For role budgets,
direct users to `pa2s-models` where installed.

For unknown, missing or unsupported controls, explain the limitation
and show the available choices. Use `pa2s status` to diagnose missing
files. Never substitute another client's workflow or build a file path
or shell command from arbitrary user text.
