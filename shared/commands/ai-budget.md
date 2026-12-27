---
description: Set the machine budget to low, medium or high, refresh model choices, manage hourly refresh, or show the budget and installed models with their selection dates.
allowed-tools: Bash(python3 *)
---

Print the block below verbatim and stop. Do not re-read any file, do not
re-describe a model, do not add a summary, a recommendation, or a closing line.
The script has already done the work; relaying what it printed is the whole
job.

Argument: `$ARGUMENTS` — `low`, `medium` or `high` switches this machine's
budget without network access; `refresh` chooses again now; `auto on` or
`auto off` enables or disables hourly refresh. With no argument, show the
current budget, models, selection dates and refresh status.

!`python3 "$HOME/.config/pa2s/ai-budget.py" --report $ARGUMENTS`

The script prints something for every outcome, a refusal included. If the block
above is empty or reports a missing script, the script did not run. Give the
operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh` to install or update
the kit, then restart the client. Do not execute the updater.

Never choose a budget level for the user or name a model to use instead.
The kit chooses each role's model for each budget. Automatic refresh is off
until the user enables it and does not apply to a symlink installation.
