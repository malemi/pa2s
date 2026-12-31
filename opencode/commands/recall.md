---
description: Search this project's sessions across OpenCode, Claude Code, Codex and Antigravity CLI (agy), or manage the store (status/import/open/forget).
---
# Recall

Searches what the operator said and what each turn did, across available sessions of this project in
Claude Code, Codex, OpenCode and Antigravity CLI (agy). The private record lives outside this
repository. Never copy it into a tracked file, a commit message or a reply shown elsewhere.

Run: `python3 "${PA2S_HOME:-$HOME/.config/pa2s}/recall" $ARGUMENTS`

If the installed `recall` helper is missing or incompatible, report its failure
and give the operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
with the `memory` feature selected. Restart the client after updating, then retry.
Do not execute the updater.


Common forms:
- `recall TERM...` — full-text search, newest first. Add `--operator` for operator messages
  only, `--context N` for N surrounding turns, `--json` for machine output.
- `recall session [ID]` — one session's operator messages in order, no query needed.
- `recall resume [ID-OR-NAME]` — a full ID can select another recorded project. Otherwise use the project's most recent other session, checkpoint or not, or the
  one named; its latest valid checkpoint when it has one, its operator messages (after the
  checkpoint when it has one, all of them when it does not), and its closing exchange. No
  session id needed; `/pa2s-save` writes a checkpoint on request, and `/pa2s-resume` runs this and
  continues.
- `recall open` — this project's still-open operator messages.
- `recall status` — store size, counts, findings, and what each client still needs for
  activation.

With no arguments, run `recall status` and summarize it. Never invent a reference or a quote: if
a search returns nothing, say so plainly instead of guessing what the operator meant.
