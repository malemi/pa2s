---
name: pa2s-status
description: Inspect PA²S installation, project, memory, board and dashboard health without making changes.
---

# PA²S status

In the current working directory run
`python3 -B "${PA2S_HOME:-$HOME/.config/pa2s}/pa2s" status`.
Append `--json` when requested. Report the observed state and any
recommended recovery steps, including unknown or unavailable results.
If the command fails, give its diagnostic. Do not repair, activate
services, import sessions or run `recall status` as part of this check.
