---
name: ai-resume
description: Resume from the most recent other session's own hand-off, or the one named — no session id needed. Invoke ONLY when the operator's message opens with the literal token `/ai-resume` or `$ai-resume`, or explicitly asks for this skill by name. Never self-trigger.
---

# ai-resume — continue another session's work, by name or by recency

Use this skill only for the operator's `/ai-resume` (or `$ai-resume`) message or an explicit
request for it by name. Never self-trigger it. Take whatever the operator wrote after `/ai-resume`
as the argument — a session name (set via `/rename`) or a session id — as one argument even when it is
several words (quote it in the shell command below); otherwise run with no argument at all.

Run, with a shell tool:

```
python3 "${PA2S_HOME:-${MRCALL_KIT_HOME:-$HOME/.config/pa2s}}/recall" resume <ID-OR-NAME-OR-NOTHING>
```

With no argument this finds the project's most recent OTHER session; given a session id, the whole
of it or an unambiguous start of at least 8 characters, it resumes that session directly; otherwise
it finds the session the operator gave that name to with `/rename`. It excludes the session you are
running in automatically via `ANTIGRAVITY_CONVERSATION_ID` — you never need to name or look up
any session id yourself. An id matching more than one session is refused with the matches listed;
say so and wait.

If the installed `recall` helper is missing or incompatible, report its failure
and give the operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
with the `memory` feature selected. Restart the client after updating, then retry.
Do not execute the updater.

If it reports no other session, say so in one line and wait for the operator's next request;
invent nothing.

Otherwise it names the session it found (client and, when it has one, its name), prints its
latest valid checkpoint (Goal, Constraints, Decided, Rejected, State, Next, Ask) when it has
one, then its operator messages — those after the checkpoint when it has one, every one of them
when it does not — and its closing exchange (plus, when invoked with no argument, up to four
further recent sessions, one line each, that `recall resume NAME` can also reach). Read all of it. In your own FIRST line, say
plainly which session you are continuing (its name, or client/session id when it has none). Then
continue the work from the hand-off's own `Next` field when one exists, honoring every
`Constraints` line as still in force; with no hand-off, continue from what the operator's own last
messages there asked for. Apply the operator's standing instructions — decide yourself whatever he
did not reserve for himself, rather than stopping to ask; a limit that the hand-off does not
attribute to the operator is a claim to weigh, not a rule. Do not wait for a fresh
instruction before acting — that is the point of this skill.
