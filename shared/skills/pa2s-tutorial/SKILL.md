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
   - **Codex**: `$ai-new`, `$ai-resume`, `$recall`, `$doc-create`, `$doc-start`, `$doc-end`, `$board` (roles inherit the session model, `~/.config/mrcall-ai-kit/ai-help.sh` and `ai-tutorial.sh` for inventory/notes)
   - **Claude Code / Antigravity (`agy`) / OpenCode**: `/ai-new`, `/ai-resume`, `/recall` (`recall` skill on Claude Code), `/doc-create`, `/doc-start`, `/doc-end`, `/board` (or `board` skill), plus `/ai-budget` & `/ai-help` on Claude Code and OpenCode (`~/.config/mrcall-ai-kit/ai-help.sh` on `agy`)
   - **Muse Code (`muse`)**: shared skills from `~/.agents/skills/` (`pa2s-tutorial`, `board`, `doc-critic`, `test-prune`, `ai-update-features`)
4. **One lesson at a time**: never dump the entire file at once.
   - On the first turn, give a crisp 1-sentence welcome and show the 7-lesson menu
     (`Lesson 0` through `Lesson 6`).
   - On **Claude Code**, **Codex**, **Antigravity (`agy`)**, and **OpenCode**
     when `--features memory` is installed (`ai-new`/`ai-resume`/`recall`
     present), immediately present **Lesson 1** — or jump straight to
     **Lesson 0** if asked to verify setup first, or to any specific lesson
     number or topic/chapter named (e.g. `recall` → Lesson 3, harness docs /
     `doc-*` → Lesson 4, roles / `/ai-budget` → Lesson 5, `board` /
     `dashboard` / `supervisor` → Lesson 6). When only `doc-harness` is
     installed (no `memory`), start with **Lesson 0** or the named `doc-*`/role
     chapter (`Lesson 4`/`Lesson 5`) and note that Lessons 1–3 require
     `--features doc-harness,memory`.
   - On **Muse Code (`muse`)**, because Muse Code lacks Muse-specific
     handoff/`recall` reader and hook support (even if a Codex install places
     Codex skills in `~/.agents/skills/`), open with **Lesson 0** (checking
     shared skills in `~/.agents/skills/`) and jump straight to the Muse
     shared-skills path in **Lesson 4** (`doc-critic`, `test-prune`,
     `ai-update-features`) and **Lesson 6** (`board`), noting that Lessons
     1–3 require Claude Code, Codex, `agy`, or OpenCode with `memory`.
   - After each lesson, stop and wait for the user to try the step or reply
     (`next`, `skip`, a question, or a lesson number). Confirm what happened
     before advancing.
5. **Reflect actual machine state honestly**: if the user asks to try an
   optional capability (`board` / dashboard or `supervisor`) that is not yet
   installed or active on their machine, tell them plainly and show the exact
   opt-in `get.sh --features ...` flag without forcing them out of the
   tutorial.
