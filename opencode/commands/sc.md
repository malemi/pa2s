---
description: Answer a question with one in-turn re-read against the installed checklist. Invoke as /pa2s-settings recheck <question>; no always-on mode.
---

Question: $ARGUMENTS

If the question is empty, reply with exactly one line: `Usage: /pa2s-settings recheck <question>`.
If the entire argument is `on`, `off`, `status`, or `unregister`, reply with
exactly one line: `This /pa2s-settings recheck supports questions only; use /pa2s-settings recheck <question>.` Stop
in either case. Ignore the sections below; they apply only to a question.

For a question, read `~/.config/pa2s/sc-core.md` and
`~/.config/pa2s/reread-checklist.md` in full. Follow the supplied procedure
with that checklist. If either file is missing, empty or unreadable,
identify the missing component, give `./install.sh --features reread`
and stop without claiming a pass.
