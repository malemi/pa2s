---
description: Run a quick audit of the current project's Claude Code → OpenCode migration status
allowed-tools: [bash, glob, grep, read]
---

## Project Migration Check

1. Detect project root via `git rev-parse --show-toplevel`
2. Check for `.claude/` directory and list its contents
3. Check for `.opencode/` directory and list its contents
4. Check for `opencode.json` at project root
5. Check for `CLAUDE.md` at project root
6. List agents in `.claude/agents/` and `.opencode/agents/` (if they exist)
7. List commands in `.claude/commands/` and `.opencode/commands/` (if they exist)
8. Run `opencode --version` and check whether `opencode-claude-hooks` is present (symlinked or
   copied into a plugin directory). Presence is not activity: on OpenCode 2.x the engine refuses
   this plugin's export shape and logs `failed to load plugin` for it, so report CC hooks as
   **not portable** there regardless of whether the file is present
   (docs/known-issues-and-solutions.md#opencode-2-refuses-a-plugin-that-has-no-default-definition).
   On OpenCode 1.x, report the plugin as present when it is, but say that whether it actually
   loads and runs is unverified by this kit — never report hooks as "active" or "handled" from
   presence alone.
9. Produce a migration status report

The report format should match what's in the SKILL.md at `~/.config/pa2s/actions/opencode/migrate-from-cc/SKILL.md` — look at the "Report Format" section for the exact template.
