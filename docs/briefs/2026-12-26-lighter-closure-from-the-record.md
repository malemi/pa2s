# A lighter closure that settles what the operator said

It carries over what is still useful from the [memory plan](../execution-plans/2026-12-06-session-recall.md), which is closed. The operator approved the four items and their order.

## Problem

- `recall open` lists the operator messages that no closure has settled. `doc-end` never uses it, so the list only grows: here it holds several hundred messages and none is marked. It cannot say what is still owed.
- `shared/commands/doc-end.md` is 38,018 bytes, read whole at every closure, while its release and document-size rules apply to few of them. The session also assembles the completion record as JSON by hand, including hashes the checker can compute.
- `docs/active-context.md` states facts and decisions, and the critic does not ask how each can be checked.
- Nothing closes a session that the operator leaves without a closure.

## Outcome, in order of priority

1. **A closure settles messages.** It decides each open message of its own session: the document that now carries it, nothing durable, or left open with a reason. A message left open gets an entry in `Unresolved` that cites its reference, so later closures and sessions still see what is owed. It also settles messages of other sessions that its work answered. Marks are written only when the closure has succeeded. Texts and marks stay in the private store; a tracked file may cite a reference beside a generic paraphrase, as the [memory contract](../memory.md) already allows.
2. **`doc-end` is light.** A closure that cuts no release and meets no new oversized document reads at most 10 KB of workflow, the client's entry file included and the `doc-critic` skill excluded. The completion record needs no hand-written JSON.
3. **Each entry of the snapshot can be checked.** Every entry of `State now` and `Unresolved` names a command, file or document that checks it, or the reference of the operator message it comes from. The critic reports an entry with neither: it blocks when this closure wrote or changed the entry, and is an advisory when the entry is older, so no repository is stopped by its existing snapshot.
4. **Automatic closure** is described below and is not part of this delivery.

Items 1 and 2 are delivered together, because both change `doc-end`.

## Guarantees that stay

The mechanical gate, the critic with an active-context shape check, the brief, plan, milestone and final reviews, the focused real check, the lead's startup, impact and reconciliation decisions, and the refusal of stale evidence. The snapshot and evidence digests that a reviewer judged are still passed explicitly: if the checker filled them in when the result is recorded, an old review would pass for new content. The reviewer's judgments on approved versions (`scope_preserved`, `substantive_changes`, the reason) have no default either. Nothing is archived without its text being preserved, and the release keeps its skips, its order and its limits.

## Decisions

- **Existing backlog.** One worker reads this project's open messages once and settles those that a document carries or that hold nothing durable. The rest go to the lead, who settles them or gives them an `Unresolved` entry. There is no bulk marking by date, because it would record a judgment that nobody made. Other projects get no such pass: a closure there reads its own session and what arrived since the last baseline, and reports the older messages as a number.
- **No memory, no obligation.** Without a store, or where the client's session is unknown, the closure says so and continues.
- **The JSON input stays accepted**, so existing records and callers keep working. Repositories need no migration and the protocol version does not change.

## Automatic closure, a later step

The operator called it the goal on 2026-12-06, and has since moved to hand-offs that he starts himself. It would work as follows: when a project has open messages and no session has been active for a quiet period, a scheduled headless run closes from the record in its own worktree. It publishes documents only, and only if the gate and the critic pass; otherwise it leaves everything open. It cuts no release and does not advance the baseline over unreviewed work. It needs a detector, a launcher, a scheduler entry, a lock, a ceiling per run and a daily limit, on each client that can run headless.

Its running cost is not measured. The memory plan assumed 1 million input-side tokens per closure. Its similar assumption for short sessions proved six to seven times too low; if the same error applies here, a run costs up to 7 million, mostly cache reads. It depends on items 1 and 2: without them it would close from a list that says nothing, at the present weight. After they are in use, the measured cost of a closure and the number of messages that sessions leave open tell whether it is worth its own brief. The operator decides that.

## Out of scope

Continuity text at every session start, the before/after memory measurement, and the `ai-new` hand-off.
