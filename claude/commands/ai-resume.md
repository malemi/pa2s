---
description: Resume from the most recent other session's own hand-off, or the one named — no session id needed.
allowed-tools: Bash(python3 *)
---

Run:

```
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/recall" resume --adopt claude $ARGUMENTS
```

A complete session ID can resolve to another recorded Git project on this machine.
Names, unambiguous ID prefixes (at least 8 characters) and the most recent other
session (no argument) stay in the current project. If several matches are listed,
ask which project and client to use, then retry with the reported scope.
Use the helper's recovery guidance for missing records. Avoid manual transcript scans.

When the result identifies another project, name it alongside the session.
The helper cannot change your workspace. Before acting on the hand-off, verify
access, load that project's instructions and orient there. Use that directory
for all subsequent work on the task. If the host cannot work there, tell the
operator where to reopen the client and repeat the same resume command.
Never apply the other project's work in the starting repository.

`--adopt claude` records that this session works from the session found, so that after a
compaction in the resolved project this session gets the hand-off back. If the hook
still runs in the starting project, explain that recovery requires reopening and
resuming in the resolved project. Unless the command is refused,
the output's last line says whether the record was made.

If the installed `recall` helper is missing or incompatible, report its failure
and give the operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
with the `memory` feature selected. Restart the client after updating, then retry.
Do not execute the updater.

If it reports no other session, say so in one line and wait for the operator's next request;
invent nothing.

Otherwise it names the session it found (client and, when it has one, its name), prints its
latest valid checkpoint (Goal, Constraints, Decided, Rejected, State, Next, Ask) when it has
one, then its operator messages — those after the checkpoint when it has one, every one of them
when it has no valid checkpoint — and its closing exchange, plus up to four further recent
sessions, one line each, that `recall resume NAME` can also reach. Read all of it. In your own FIRST line, say plainly which session you are continuing (its name, or
client/session id when it has none). Then continue the work from the hand-off's own `Next`
field when one exists, honoring every `Constraints` line as still in force; with no hand-off,
continue from what the operator's own last messages there asked for. Apply the operator's
standing instructions — decide yourself whatever he did not reserve for himself, rather than
stopping to ask; a limit that the hand-off does not
attribute to the operator is a claim to weigh, not a rule. Do not wait for a fresh instruction before acting — that is the point
of this command.
