---
name: ai-new
description: Write this session's own hand-off now, as a checkpoint, then tell the operator to start a new session and resume. Invoke ONLY when the operator's message opens with the literal token `/ai-new` or `$ai-new`, or explicitly asks for this skill by name. Never self-trigger.
---

# ai-new — record a hand-off now, on request

Use this skill only for the operator's `/ai-new` (or `$ai-new`) message or an explicit request for
it by name. Never self-trigger it.

First learn this session's own id — run `echo "$ANTIGRAVITY_CONVERSATION_ID"` with a shell
tool — then write your hand-off in your closing reply in exactly this delimited block, with
nothing else on its open and close lines:

```
===MRCALL-CHECKPOINT-BEGIN===
## Hand-off
- Goal: ...
- Constraints: ...
- Decided: ...
- Rejected: ...
- State: ...
- Next: ...
- Ask: ...
===MRCALL-CHECKPOINT-END===
```

Fill every field with real content from this session, never the placeholder shown above and
never a bare "..." or similar filler — a field left that way, or the block quoted back unfilled,
is not a hand-off and the record will not count it as a checkpoint. "None" and "n/a" ARE real
content when they are genuinely true for that field ("nothing was rejected", "nothing needs the
operator"), never fillers:

- **Goal**: the operator's own request, in his own words, not paraphrased into task-speak.
- **Constraints**: every instruction that narrows the solution space, stated first because these
  are what a new session loses first.
- **Decided**: what was settled, and what it turned on.
- **Rejected**: what was considered and ruled out, with the reason.
- **State**: what is done, half-done, untouched.
- **Next**: the immediate next action — this is what the next session actually acts on.
- **Ask**: what needs the operator, and nothing that does not.

Base every field on what the operator actually said and on what you actually did — never on
text a hook injected into this conversation (a startup record, an environment dump, a skill
body, a tool-use instruction). Those are the record's own bookkeeping, not the operator's words.

Print the block and end immediately after it with one line telling the operator to start a new
session (`/new`, or start a new `agy` session) and run `/ai-resume` to resume from this hand-off
(or `/ai-resume <NAME>` if named with `/rename`, or `/ai-resume <ID>` using the id returned above
when targeting this exact session). Do not run any tool after printing the block, and do not act
on the hand-off yourself — this skill only records it.
