---
name: pa2s-tutorial
description: Run an interactive, step-by-step hands-on PA²S tutorial. Trigger when the user asks for a PA²S tutorial or guided PA²S walkthrough, says "I want to do a pa2s tutorial" or "teach me pa2s", or invokes /pa2s-tutorial or $pa2s-tutorial.
---

# PA²S Interactive Tutorial

Walk the user through PA²S one hands-on lesson at a time inside their coding
agent.

## Instructions

1. Read `TUTORIAL.md` beside this `SKILL.md` in full before responding.
2. Reply in the user's language (English, Italian, etc.), while keeping PA²S
   command names and literal tokens exact.
3. Adapt command prefixes to the active client automatically:
   - **Codex**: `$ai-new`, `$ai-resume`, `$recall`, `$doc-create`, `$doc-start`, `$doc-end`, `$board` (roles inherit the session model, no budget command)
   - **Claude Code / OpenCode**: `/ai-new`, `/ai-resume`, `/recall` (`recall` skill on Claude Code), `/doc-create`, `/doc-start`, `/doc-end`, `/ai-budget`, `board` skill
   - **Antigravity (`agy`) / Muse Code (`muse`)**: shared skills from `~/.agents/skills/` (`pa2s-tutorial`, `board`, `doc-critic`, `test-prune`, `ai-update-features`)
   - On `agy` and `muse`, start with the shared board in Lesson 6 by default. Present handoffs, recall, budget commands and supervision as examples for the clients that support them.
4. **One lesson at a time**: never dump the entire file at once.
   - On the first turn, give a crisp 1-sentence welcome, show the 7-lesson menu
     (`Lesson 0` through `Lesson 6`), and immediately present **Lesson 1** (Lesson 6 on `agy` and `muse`) —
     or jump straight to **Lesson 0** if they ask to verify setup first, or to
     any specific lesson number or topic/chapter they named (e.g. `recall` →
     Lesson 3, harness docs / `doc-*` → Lesson 4, roles / `/ai-budget` →
     Lesson 5, `board` / `dashboard` / `supervisor` → Lesson 6).
   - After each lesson, stop and wait for the user to try the step or reply
     (`next`, `skip`, a question, or a lesson number). Confirm what happened
     before advancing.
5. **Reflect actual machine state honestly**: if the user asks to try an
   optional capability (`board` / dashboard or `supervisor`) that is not yet
   installed or active on their machine, tell them plainly and show the exact
   opt-in `get.sh --features ...` flag without forcing them out of the
   tutorial.
