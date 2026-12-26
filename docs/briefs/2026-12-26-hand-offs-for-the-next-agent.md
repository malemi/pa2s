# Hand-offs written for the next agent

Scope: What `ai-new` must ask a session to write, and which closing instruction it gives; intent, limits and acceptance of this change.

## Problem

A hand-off written with `ai-new` for a session of another client ran to about 13,400 characters of
dates, quotations and history, and what the next agent needed was hard to find in it. The command
causes part of this. It asks for the goal in the operator's own words, for every instruction that
narrows the solution space, and for every field to rest on what the operator said. It says nothing
about length, about what to leave out, or about the reader. Its closing line also names the resume
step of the client it runs in, even when the operator says that the next session is another client.

## Wanted

A hand-off that an agent with no knowledge of the session can start working from at once:

- The goal is stated in plain words. The operator is quoted only where the exact words matter: an
  authorisation, once, or a sentence that can be read in more than one way.
- Dates, times and history appear only when they change what the next agent does.
- The next steps are in order, with exact commands and paths, what may run in parallel, and how to
  tell that each is done. Long work comes with the reminder to use workers, each with a model
  suited to its task.
- What is authorised and what is not is explicit. A limit of one client is not passed on to another.
- What a document already holds is a path. The hand-off is as short as the work allows: before
  printing it, the session removes every sentence that would not change what the next agent does.
- The closing line gives the resume step of the client that the operator named.

## Limits

- Claude Code, Codex, OpenCode and Antigravity CLI get the same instructions.
- The delimiters, the seven field names and the validity rule stay, so stored hand-offs stay
  readable and nothing is migrated.
- This is a rewrite of instructions. No length limit is enforced in code.
- `ai-resume` changes only where the new hand-off would mislead it: it tells the next agent to weigh
  a limit that is not in the operator's own words, and the new hand-off seldom quotes him.
- The fields that `slices.py` requests for a compaction summary are checked for the same fault.

## Acceptance

- The four clients have it installed from a release.
- A session with long work behind it writes a hand-off with the new instructions, for Codex. The
  record accepts it as a valid checkpoint, and the closing line names the Codex step.
- A new Codex session resumes it by id and starts the right first step without a question.
- The existing memory tests pass.
