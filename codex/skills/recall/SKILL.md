---
name: recall
description: Search this project's own record of earlier sessions across Codex, Claude Code, OpenCode and Antigravity CLI (agy) — what the operator said, decided, corrected or rejected — including sessions this client never ran. Use when a question depends on what was said earlier, not only on what the documents say now.
---

Run `python3 "${PA2S_HOME:-${MRCALL_KIT_HOME:-$HOME/.config/pa2s}}/recall" ...` with a shell tool.

If the installed `recall` helper is missing or incompatible, report its failure
and give the operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
with the `memory` feature selected. Restart the client after updating, then retry.
Do not execute the updater.

The command imports from the clients' files when it reads. The hooks that keep the record current
between reads are dormant until `recall on codex` has registered them on this machine, and Codex
then requires the operator to trust those hook definitions once in the client itself (the TUI's
"Trust all and continue" at startup, or `/hooks` to review and trust them individually). A missing
store means nothing has been imported yet, not that nothing was said.

| Form | Use it for |
|---|---|
| `recall [--operator] [--session ID] [--context N] TERM...` | Full-text search, newest first. `--operator` keeps operator messages only. `--context N` adds N surrounding turns with their final answers, files and commands. |
| `recall session [ID]` | One session's operator messages in order, with no query; the most recent session when ID is omitted. |
| `recall resume [NAME]` | The project's most recent other session, checkpoint or not, or the one named — its latest valid checkpoint when it has one, its operator messages (after the checkpoint when it has one, all of them when it does not), and its closing exchange. No session id needed; `$ai-new` writes a checkpoint on request, and `$ai-resume` runs this and continues. |
| `recall show REF` | One operator message with its turn, by its `op-` reference. For a hit that is not an operator message, use `--context N` on the search. |
| `recall open` | This project's open operator messages — not yet reflected in a document. |
| `recall status` | Store size, counts by client/origin/state, last import time, findings, and what the operator still has to do (Codex's hook trust). |

Every hit reports its reference, time, client, session and origin (`operator`, `kit`, `client`,
`inter-agent`, `unknown`); only `operator` is the maintainer's own words. `--project PATH` names
another repository; `--all-projects` widens a search beyond the current one. `--json` on any
reading form. A search with no hits cannot establish that something was never said — the store
may be unimported, disabled, or simply missing that session's file.

Cite the reference and quote the passage when you act on it. A later message can correct or
supersede an earlier one; prefer the newest reference on the same question. This is a private,
per-machine store: never copy its text into a tracked file of a public repository — cite the
reference and a generic paraphrase instead.
