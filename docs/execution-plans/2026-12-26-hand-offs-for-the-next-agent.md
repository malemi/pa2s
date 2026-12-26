---
status: completed
---

# Plan: hand-offs written for the next agent

Scope: Steps, checks and rollback for the [brief](../briefs/2026-12-26-hand-offs-for-the-next-agent.md).

1. **`ai-new`, four files** (`claude/commands/ai-new.md`, `opencode/commands/ai-new.md`,
   `codex/skills/ai-new/SKILL.md`, `agy/skills/ai-new/SKILL.md`). One text, identical in all four,
   covers the reader, the seven fields, what to leave out and the last pass before printing. It asks
   for lists on indented lines directly under their field, because `checkpoint.py` reads a field's
   value that way and calls a field with an unindented list empty. The closing line gives the
   client's own resume step, or that of the client the operator named: for Codex, open Codex in the
   project folder and type `$ai-resume <ID>`, because the record is searched by
   repository. OpenCode cannot learn its session id, so its line stays without one.
2. **`ai-resume`, four files.** The limit to weigh becomes the one that the hand-off does not
   attribute to the operator, since `Constraints` now says whose each limit is.
3. **`shared/memory/slices.py`.** The lead's `Goal` is asked for in plain words, and `Constraints`
   only for the instructions that still limit the work. `Constraints` stays word for word, with who
   gave each: after a compaction the session gets back only its newest operator messages, so this
   line can hold the only exact copy of an early limit, and a paraphrase would be paraphrased again
   at the next compaction. A worker's `Task` stays word for word for the same reason.
4. **Documents.** `docs/memory.md`, the hand-off template in `docs/model-router.md`,
   `docs/user-guide.md`, `shared/tutorial.md`, `CHANGELOG.md`.
5. **Checks.** The shared text is identical in the four files. The Python memory suites and the
   documentation gate pass. Then the trial of the brief: a Claude Code session with real work behind
   it, `/ai-new` for Codex, then `$ai-resume <ID>` in a new Codex session, both in the same
   disposable clone, because `recall resume` searches the store of the repository it runs in.
   `recall resume` prints the hand-off, which shows that it is valid.
6. **Release and install** a patch version for the four clients, then compare the installed files
   with the source.

Rollback: install the previous release. No stored data changes.

## Results

One long Claude Code session wrote its hand-off for a Codex session with the branch's text: 6,219
characters, against 12,518 from the same session with the 9.21.0 text. Two Codex sessions resumed it
in a disposable clone, and neither asked anything.

- First run: the clone still held a tag with the finished work. The hand-off told Codex to report the
  tag and continue from step 1. Codex began the checks of step 1, then moved the branch to the tag.
  The text of `Ask` now says to settle such a thing or to make settling it the first step.
- Second run: a clone without the tag, and the hand-off without its two mentions of it (5,827
  characters). Codex committed step 1 as written, then ran steps 2 and 3 in parallel with workers.

No hand-off has been written since the change to `Ask`, and none has been tried natively from
Codex, OpenCode or agy.
