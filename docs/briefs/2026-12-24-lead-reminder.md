# Remind the operator's session to use documents and workers

## Intent

The session the operator talks to should hold goals and outcomes, and keep its context for him. It loses that context by doing itself what a document or a worker should do. A question about a stopped service once cost 200,000 tokens of source analysis while a document named the pause switch. Written instructions already ask for documents first and for workers; deep in a long turn, sessions do not follow them. One reminder at that moment puts the instruction back in view.

## Scope

Claude Code gets one advisory reminder, off until the operator switches it on. It says two things: open the document that the repository's index names for this subject, and if that does not settle it, give the rest to a worker that starts from `docs/`.

It appears at most once per operator message, when the session has made 20 tool calls of its own or received 60,000 characters of tool output. The hook counts characters, not tokens; 60,000 is between 20,000 and 26,000 tokens, depending on the text. Starting a worker, or sending one a message, silences it until the next operator message. Calls that only coordinate, such as waiting, stopping a worker or asking the operator, are not counted; the plan lists them.

It is for the session the operator talks to. Workers and headless runs never see it.

Extend the existing optional advisory hooks (`verification-warnings`): their registration, installation, removal and status. Keep the two switches independent. The router hook was the other candidate, but its switch turns on a different way of working. Codex, OpenCode and Antigravity CLI are out: only Claude Code sessions were measured, and each other client needs an adapter of its own.

## Evidence

One month of recorded interactive Claude Code sessions, 440 operator messages, replayed against candidate rules. "Right" means that the session went on to take in at least 60,000 more characters of tool output, or to compact, before the next operator message. "Useless" means fewer than 15,000 more characters and fewer than five more calls of its own. Both measure size; neither reads intent.

| Rule | Reminders | Right | Useless |
|---|---|---|---|
| 20 calls or 60,000 characters, silent once a worker is started | 72 | 72% | 7% |
| the same, silent also once a worker is sent a message (chosen) | 63 | 76% | 6% |
| a separate documents reminder at the third investigating call | 60 | 10–15% | — |

Nothing here shows that sessions will obey the reminder. That can be measured only after it has been in use.

## What else fills the context

Shares of what is added after a window starts, from a linear fit of the growth in prompt tokens between 9,597 pairs of consecutive requests on the characters of each kind of content added between them (R² 0.98): own tool output 44%, text and commands the session writes 22%, reasoning 22%, messages from other sessions 5%, worker reports 2.5%, everything else 5%.

The size of the window matters more. On one client version, windows compacted at or below 240,000 tokens left a median of 105,000 tokens of room and lasted 14 requests; larger ones left 251,000 and lasted 61. About 98,000 tokens are already used when a compacted window starts, 52,000 of them before any conversation: system prompt, tool definitions, instructions and listings. Removing all own tool output would lengthen a window at most 1.8 times; the larger window gives 2.4 times the room. Without a configured window, this client version compacted at a median of 368,000 tokens. The recommendation is to leave the automatic compaction window unset, or set it to 400,000 or more, and to remove unused connectors and listings. That is a setting for the operator, and this work does not touch it.

## Constraints

The reminder never denies a call and never asks for confirmation. When it fails, it stays silent and the turn goes on. This needs care: on the real client a hook whose script is missing ends the turn, because Python exits with status 2. A hook that hangs holds each batch of calls until its timeout, so the timeout is one second.

## Acceptance

The real Claude Code client, in an isolated home and talking to a scripted local model, shows that:

1. the operator's session receives the reminder once, not again in the same turn, and again only after a new operator message;
2. a worker and a headless run that pass the threshold never receive it;
3. with the script missing, crashing or hanging, the turn completes, and a hang adds at most about one second to each batch.

The registered command, run from an installed copy, shows that:

1. each threshold fires without the other;
2. a worker started or messaged before the threshold silences it, a worker's report does not start the count again, and coordination calls do not count;
3. it installs switched off; on, off and status leave verification warnings and foreign hooks as they were; uninstalling removes it.

In normal use it adds less than a tenth of a second to each batch.

## Addition: no broken hook of the kit stops the client

The rule that the reminder follows must hold for every hook that the kit registers: a hook whose script is missing, crashes or hangs never stops the call or the turn. Python exits with status 2 when it cannot open its script, and Claude Code and Codex take status 2 as an order to block. With the script missing, on the real clients:

- `verification-warnings` made Claude Code 2.1.357 and Codex 0.180.0 refuse every call;
- the model router made Claude Code refuse every prompt;
- the re-read hook, which runs when a turn ends, did not stop Claude Code, but it had no time limit;
- the memory hooks already end in `exit 0`;
- OpenCode 2.5.0 went on, both without the plugin files and without the scripts that they start.

The scope guard is outside this rule. It is documented to deny what it cannot check, and it stays as it is.

Accepted when:

1. with their scripts missing, crashing or hanging, the hooks registered in Claude Code and Codex let the call and the turn go on, on the real clients;
2. an update corrects the older registrations of the router and re-read hooks, and that of `verification-warnings` when it includes this optional feature; without it, the installer says how to correct that hook. It changes nothing else in the settings;
3. the test fails without the correction.
