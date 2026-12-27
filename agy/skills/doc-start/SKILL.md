---
name: doc-start
description: Start repository work by loading high-signal documentation, checking mechanical integrity, baseline drift, working-tree state, and open plans.
---

# Start a documented work session

Read `WORKFLOW.md` beside this selected `SKILL.md` completely, then execute it.
Use the catalog-declared skill path unless repository instructions require a
local override and that individual entry exists. Resolve support files relative
to the selected entry, never another skill's directory.

The shared workflow may contain Claude-style command metadata or pre-injected shell snippets. Treat metadata as capability guidance and run indicated commands with Antigravity CLI tools at the relevant step. Do not assume an index was auto-loaded unless this Antigravity CLI session confirms it. Preserve the concise output contract.

If an installed PA²S workflow cannot be read, report the missing entry and give
the operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`.
Restart the client after updating; do not execute the updater or substitute another workflow.
