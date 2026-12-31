---
name: pa2s-help
description: List installed PA²S actions when the user asks for help, available commands, skills or the PA²S menu.
---

# PA²S help

Run `bash "${PA2S_HOME:-$HOME/.config/pa2s}/ai-help.sh" --catalog` with
the current client as its last argument (`claude`, `codex`, `opencode` or
`agy`). Use `all` instead when requested. Show the resulting groups and
exact invocations, including the separate developer tools when present.
Keep the list specific to the installation. If the helper fails, report
the error and suggest `pa2s status` in a terminal.
