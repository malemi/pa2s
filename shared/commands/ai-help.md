---
description: List what mrcall-ai-kit has installed for the runtime you are in right now — commands, skills and agents, read from disk. Pass `all` to include the other runtimes.
allowed-tools: Bash(bash *)
---

Print the block below verbatim and stop. Do not re-read any file, do not
re-describe an entry, do not add a summary, a recommendation, or a closing line.
The listing arrives already formatted; relaying it is the whole job, and
anything you add is a description of the inventory rather than the inventory.

Argument: `$ARGUMENTS` — empty for this runtime only, `all` for every runtime
installed on this machine.

!`bash "$HOME/.config/pa2s/ai-help.sh" $ARGUMENTS`

If the block above is empty or reports a missing script, say that the kit
needs installation or updating. Give the operator
`curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`, then restart the client.
Do not execute the updater.

Descriptions are one line on purpose. This is an index, and an entry that needs
more than a line is asking to be opened rather than summarised here — including
the trigger an entry declares for itself, which lives in its own description.
