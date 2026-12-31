# Worker reports and legacy session files

The Claude model router is retired. [Upgrade instructions](user-guide.md#8-commands-update-troubleshoot--uninstall)
cover the transition. Existing local `docs/sessions/` files remain private.
The documentation gate still checks their status and reports open records.
Use [session memory](memory.md) for handoffs and [role budgets](user-guide.md#refresh-model-selections)
for model selection. The [board relay](board-and-dashboard.md) is independent.

## Worker reports and proportional execution

A worker exists to keep work out of the delegating session's context. A worker
that returns a diff, a file listing or a stack trace hands that context straight
back and cancels the delegation it just performed — which is a thing that
happens, not a hypothetical.

**The budget**: at most twenty lines, no diff, no file listing, no stack trace,
no more than three consecutive lines of command output. Evidence longer than
that goes to `$TMPDIR/pa2s/<task-id>/<worker>.log`, and the report
carries the path on its `Evidence:` line. The location is outside the repository
on purpose: a worker's scratch output is not repository knowledge, and it must
not be one missing `.gitignore` line away from a commit. It is lost on reboot,
which is the right trade — it exists to be read in the minutes after the worker
returns, not to be kept.

**The `Unverified:` line** is part of the block and is never dropped for
brevity. It is the counterweight to the budget: a short report that quietly
omits what was not checked is worse than a long one that admits it.

**On the caller's side**: relay the worker's verdict and its evidence path in
your own words, and never paste the report verbatim. The caller owns routine
technical decisions, failure recovery, integration, and the final synthesis;
worker output is evidence, not something to forward to the operator. This rule
binds the caller rather than the worker, so the managed `AGENTS.md` block
carries it; a worker definition cannot make the caller obey it.

**Report checks.** The OpenCode orchestrator includes an optional report
checker at `actions/opencode/orchestrator/scripts/post_task_gate.py` in the kit
directory. When invoked, it rejects a report over twenty non-empty lines, a
pasted diff, a Python traceback or a missing `- Unverified:` line. Passing
`--budget-lines 0` disables these checks. Claude Code relies on the report
instructions in the worker definition.

**The caller's execution budget** is the task's consequence. Narrow,
reversible work stays local when delegation would cost as much as doing it; its
investigation and verification stay focused. Broader or riskier work earns
fresh worker context and broader evidence. Nothing imposes a line, duration, or
test-count quota: the routing invariant is that coordination must have positive
expected value, not that delegation must happen.
