---
status: planned
---
# A lighter closure that settles what the operator said

[Brief](../briefs/2026-12-26-lighter-closure-from-the-record.md)

One owner, on a branch in its own worktree. M1 and M2 are merged and released together; M3 follows. Automatic closure has no milestone here: the plan is complete without it.

## M1 — The checker and `recall` do the clerical work

- `shared/scripts/session_recall.py`: `recall open` accepts `--session ID` and `--since DATE`.
- `shared/scripts/doc-check.py` and `doc-evidence.py`: flags for `init`, `attest`, `focused` and `result` build the data that `--input` carries today and pass it to the same validation. The checker fills in the schema version, the binding, the workflow paths, the scope digest and the file hashes, and stores the envelope in its own record directory. The caller still states the outcome, producer, report, reviewed documents, shape, deferrals, version comparisons, and the `snapshot` and `evidence_digest` that the reviewer was given.
- `attest reconciliation` takes a decision per message: settled in a document, nothing durable, or left open with a reason. When a store exists and the session is known (`CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID`, or given by flag), it refuses if an open message of that session has no decision, or if one left open is not cited in `docs/active-context.md`. A message that arrives later stays open for the next closure.
- `finalize` writes the marks through `recall reconcile` after the documents are finalized. If that fails it says so and prints the `recall reconcile` commands that remain. Running it again completes the marks while the baseline is not yet committed.

Check: `shared/scripts/tests/test_doc_evidence.py` and the `recall` tests pass with new cases for: a record built from flags equal to one built from JSON; a stale snapshot refused; a message without a decision, or left open and not cited, refused; no mark after a refused finalization; marks completed on a second run; no store. Then a milestone review.

## M2 — `doc-end` in 10 KB, settling messages

- Rewrite `shared/commands/doc-end.md` around what needs judgment: what is true now, what is history, where each message went. Commands use the flags of M1. Explanations that the closing session does not act on go.
- The release phase and the document-size verdicts become two files under `shared/doc-end/`, installed once in the kit's directory for all clients and read only when a release is due or a new oversized document is reported. `install.sh` and `uninstall.sh` own them.
- The gather step reads `recall open --session` and `recall open --since <baseline date>`, and reports how many older messages are open. A fast-path closure without a completion record marks its messages with `recall reconcile`.
- Regenerate the Codex and Antigravity CLI copies. Update `docs/documentation-harness.md`, `docs/memory.md`, `docs/commands.md` and `docs/harness-runtime-support.md`, the last with the bytes delivered before and after.
- Before the rewrite, list every obligation and refusal of the present text with its new place or the reason it goes. A new place is the checker, the workflow or one of the two conditional files; `docs/documentation-harness.md` does not count, because it is not installed. The milestone reviewer checks that list against both versions.
- After installation, one worker makes the single pass over this project's backlog that the brief describes, and reports only counts.

Check: the entry file and workflow of each client total at most 10,240 bytes; the install and uninstall tests pass for the four clients. Native closures in a disposable repository with its own store: a documentation closure on Claude Code and one on Codex, and a development closure with a pending release on Claude Code. Each one passes its gates, writes no JSON by hand and leaves none of its session's messages without a decision; the last loads the release file and cuts the release in the fixture. OpenCode and Antigravity CLI are checked by installed content only, and that limit is written in `docs/harness-runtime-support.md`. Then the milestone review, and a release.

## M3 — Each entry of the snapshot can be checked

- `shared/skills/doc-critic/SKILL.md` reports an entry of `State now` or `Unresolved` that has neither a check nor a message reference, blocking only for entries that the closure wrote or changed; `doc-end` asks for one when it writes an entry, inside its 10 KB. A machine without the store reports a reference that it cannot resolve as an advisory.
- Bring this repository's `docs/active-context.md` to the rule. A reference stands beside a generic paraphrase, because the repository is public.

Check: the critic finds no such entry in the rewritten snapshot and blocks on one that a fixture's closure wrote. For an older, unchanged entry in the fixture it gives an advisory and the closure passes. Then the final review and closure of the whole plan with the new `doc-end`.

## Cost and rollback

Native closures are the main cost: three, estimated at 1 to 7 million input-side tokens each, mostly cache reads. Read the first one's usage before starting the second, and stop native runs at 15 million in total, reporting what was not run. The backlog pass is separate, with a limit of 300,000 tokens. Rollback is a revert and a reinstallation of the previous release: the flags are additive, old records stay readable, and message marks remain valid.
