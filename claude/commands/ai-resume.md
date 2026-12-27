---
description: Resume from the most recent other session's own hand-off, or the one named — no session id needed.
allowed-tools: Bash(python3 *)
---

Run:

```
python3 "${PA2S_HOME:-${MRCALL_KIT_HOME:-$HOME/.config/pa2s}}/recall" resume --adopt claude $ARGUMENTS
```

With no argument this finds the project's most recent OTHER session (preferring one it can tell
has stopped over one still running); given a session id, the whole of it or an unambiguous start
of at least 8 characters, it resumes that session directly; otherwise it treats the argument as a
name and finds the session the operator gave that name to with his own rename command — a name
can be more than one word. It excludes the session you are running in automatically — you never
need to name or look up any session id yourself, though `/ai-new` prints one for you to pass
back. An id matching more than one session is refused with the matches listed; say so and wait.
`--adopt claude` records that this session works from the session found, so that after a
compaction this session is given that session's hand-off back; unless the command is refused,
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
