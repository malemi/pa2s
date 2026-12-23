# Antigravity CLI (`agy`) Client Support

Make Google Antigravity CLI (`agy`, natively probed on installed `1.5.29`) the fourth first-class client of `mrcall-ai-kit`, alongside Claude Code, Codex, and OpenCode, so the operator works in `agy` with the same kit: documentation harness skills, role agents, session memory (`record`, `recall`, checkpoint, after-compaction delivery), and `ai-new` / `ai-resume` session hand-off.

The December 17 decision to retire automatic hand-off requests applies to every client, including agy. Only an explicit `/ai-new` asks agy to write a hand-off. Ordinary turns still record session history, and native compaction still triggers context restoration.

## Native substrate (`agy 1.5.29`)

Isolated-home probes under disposable workspaces (`HOME` isolated, `ANTIGRAVITY_*` unset) established the following behavior on `agy 1.5.29`:

- **Session storage**: `~/.gemini/antigravity-cli/brain/<conversation_uuid>/.system_generated/logs/transcript_full.jsonl` (and compact `transcript.jsonl`), `conversations/<uuid>.db`, `conversation_summaries.db` (`conversation_summaries`, `conversation_parents`), and `history.jsonl`.
  - Root vs subagent separation: each subagent gets its own `brain/<subagent_uuid>/` directory and is recorded in `conversation_summaries.db` with non-empty `parent_conversation_id`, `nesting_depth > 0`, and a row in `conversation_parents`.
  - `USER_INPUT` steps wrap raw typed text in `<USER_REQUEST>\n...\n</USER_REQUEST>` followed by `<ADDITIONAL_METADATA>...</ADDITIONAL_METADATA>`; slash invocations (`/skill arg1 arg2`) keep the raw typed command in `<USER_REQUEST>` and expand the skill body inside `<ADDITIONAL_METADATA><SKILL>`.
  - `PLANNER_RESPONSE` steps include `model`, `input_tokens`, `cache_read_tokens`, `output_tokens`, `content`, and `tool_calls`.
  - Interactive sessions write `history.jsonl`; the first prompt of a new conversation is written twice (first without `conversationId`, then with `conversationId`), and `/rename <NAME>` writes a `{"type": "slash_command", "display": "/rename <NAME>", "conversationId": "<uuid>"}` entry while updating `conversation_summaries.title` (distinguishing operator renames from auto-generated titles). Non-interactive `-p` runs write no `history.jsonl` entries.
  - Manual/auto compaction writes a `type: "CHECKPOINT", source: "SYSTEM"` step to `transcript_full.jsonl`. `/context` reports `AGY_CLI_AUTO_COMPACT_OVERRIDE` (`800000`, `800K`, `80%`) or `server default`.
- **Global rules and skills**:
  - `~/.gemini/config/AGENTS.md` loads globally both as a regular file and as a symlink to `~/.agents/AGENTS.md`; bare `~/.agents/AGENTS.md` without `~/.gemini/config/AGENTS.md` does not load.
  - Global skills load from both `~/.gemini/config/skills/` and `~/.agents/skills/` (copy or symlink), with `~/.gemini/config/skills/` taking precedence on name collisions.
- **Custom agents**:
  - `agy agents` discovers `~/.gemini/config/agents/*.md` (copy or symlink), not `~/.agents/agents/`.
  - `subagent: true` with omitted `model:` inherits the session model. Read-only roles with shell (`debugger`, `plan`, `reviewer`, `verify`) use `tools: [read_file, run_command]` (confirmed to omit `write_file` and `edit_file`); `execute` uses `tools: [read_file, write_file, edit_file, run_command]`.
- **Hooks (`~/.gemini/config/hooks.json`)**:
  - Executes without an interactive trust step. Supports `SessionStart`, `PreInvocation`, `PostInvocation`, `PreToolUse`, `PostToolUse`, `Stop` (no `UserPromptSubmit`, `SessionEnd`, or `PreCompact`).
  - `Stop` fires after `transcript_full.jsonl` already contains the final `PLANNER_RESPONSE` and tool calls (zero lag). Returning `{"decision": "continue", "reason": "..."}` when `continuationActive` is `false` continues the turn, records the reason as `type: "SYSTEM_MESSAGE", source: "SYSTEM"`, and sets `continuationActive: true` on the follow-up `Stop`.
  - `SessionStart` does not re-fire after `/compact`. `PreInvocation` (`invocationNum == 0`) supports `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`, injecting `type: "SYSTEM_MESSAGE", source: "SYSTEM_SDK"` which persists in the conversation trajectory across turns.
  - Inside `run_command` tool calls, `agy` sets `ANTIGRAVITY_CONVERSATION_ID` and `ANTIGRAVITY_ROOT_CONVERSATION_ID`.

## Scope

Extend existing shared kit modules and scripts rather than building parallel machinery:

1. **Documentation harness and skills (`agy`)**:
   - Install `doc-create`, `doc-start`, `doc-end`, `doc-critic`, and `test-prune` to `~/.gemini/config/skills/` (`--features doc-harness`), avoiding collisions with Codex's `~/.agents/skills/` while ensuring `agy` precedence.
   - Install `recall`, `ai-new`, and `ai-resume` skills (`agy/skills/`, with `ANTIGRAVITY_CONVERSATION_ID` self-identification for `/ai-new` and `agy` `/resume`/new-session wording) to `~/.gemini/config/skills/` (`--features memory`).
   - Add `agy/AGENTS.block.md` and `agy/scripts/agent-roster.py` (or generalize the shared global-block helper) to manage a distinct `<!-- mrcall-ai-kit:agy-agents:start/end -->` block inside `~/.gemini/config/AGENTS.md` while preserving foreign prose, Codex markers, and `~/.gemini/config/AGENTS.md -> ~/.agents/AGENTS.md` symlinks cleanly.
2. **Role agents (`agy`)**:
   - Extend `shared/roles/agents.json`, `shared/roles/agents/agy--*.md`, and `shared/scripts/build-agents.py` to generate `agy/agents/{debugger,execute,plan,reviewer,verify}.md` (inheriting the session model, outside `/ai-budget`), and install them to `~/.gemini/config/agents/` with `doc-harness`.
3. **Memory feature (`agy`)**:
   - Add `shared/memory/agy_reader.py` implementing the `reader.py` contract: root-session discovery (`brain/<uuid>/.system_generated/logs/transcript_full.jsonl`, excluding subagents via `conversation_summaries.db`/`conversation_parents`), incremental JSONL scanning, `<USER_REQUEST>` extraction and `<ADDITIONAL_METADATA>` stripping, `CHECKPOINT` compaction extraction, `PLANNER_RESPONSE` live token occupancy (`input_tokens + cache_read_tokens`) and tool-call `files`/`commands`, `Stop` continuation turn splitting so checkpoints do not overwrite the operator turn's closing answer, and `history.jsonl` reading (deduplicating the first-prompt double-write and resolving operator `/rename` names distinct from auto-titles).
   - Extend `shared/memory/paths.py`, `importer.py`, `slices.py` (include `agy` in registration-loss checks), and `shared/scripts/session_recall.py` (`--client agy`, camelCase hook payload normalization, subagent skip when `conversationId != rootConversationId`, `Stop` import of completed turns and explicit hand-offs, `PreInvocation` one-shot-per-compaction `injectSteps` delivery tracked against `after_compaction_deliveries`, and `ANTIGRAVITY_CONVERSATION_ID` / `ANTIGRAVITY_ROOT_CONVERSATION_ID` exclusion in `recall resume` and `recall slice startup`).
   - Extend `shared/memory/register.py` (`agy` in `CLIENTS` — included in default `recall on` since no interactive trust step is needed; bare `recall on` activates only non-`NAMED_ONLY` clients whose memory artifacts are installed, rather than failing on an uninstalled OpenCode adapter or touching an unselected client on an `agy`-only install, while explicit `recall on <client>` keeps strict checks — writing `"mrcall-memory"` into `~/.gemini/config/hooks.json` with `PreInvocation` and `Stop` flat handler lists, `; exit 0`, 15s timeout; `refresh_registered_commands`, `state()`, `active_clients()`) and `uninstall.sh` (`agy` unregistration).
4. **Installer, introspection, tests, and documentation**:
   - Extend `install.sh` (`--environment agy`, `all` = Claude Code + Codex + OpenCode + Antigravity CLI, `both` unchanged = Claude Code + OpenCode), `shared/scripts/ai-help.sh`, and `shared/scripts/ai-tutorial.sh`.
   - Reconcile `AGENTS.md`, `README.md`, `docs/memory.md`, `docs/documentation-harness.md`, `docs/harness-runtime-support.md`, `shared/roles/README.md`, `docs/active-context.md`, and `CHANGELOG.md` (`Unreleased`).

### Out of scope

- `supervision`, `scope-guard`, `verification-warnings`, `reread` (`sc`), `shortcuts` (`nr`, `av`), `router`, `orchestration`, `workers`, and `migrate` for `agy` (selecting `--environment agy` with those features must skip/ignore cleanly with clear messaging rather than failing).
- Live installation over the maintainer's `$HOME` from this worktree; all install and native tests must run in isolated `$PROBE_HOME` directories.
- Cross-session or unrelated-repo records; tracked files contain generic technical design only.

## Constraints and limits

- **Shell access in read-only roles**: `tools: [read_file, run_command]` prevents `write_file`/`edit_file` calls, but shell commands remain available for read-only checks (matching Codex/OpenCode limits) and are not a purity sandbox.
- **No `PreCompact` or `SessionEnd` hooks**: `agy` omits both; turn-end recording uses `Stop` (zero lag) and after-compaction restoration uses `PreInvocation`. Stage 0 proved `PreInvocation` runs before every model call (`invocationNum` 0, 1, 2, ...) and sees a manual `/compact` `CHECKPOINT` at the next turn's `invocationNum == 0`. That an automatic compaction occurring mid-turn makes its `CHECKPOINT` step visible in `transcript_full.jsonl` before the next same-turn `PreInvocation` is an assumption to verify natively; once seen and not yet recorded in `after_compaction_deliveries`, `PreInvocation` injects `after-compaction` once and `systemMessage` persists across subsequent turns without re-injecting on every call.
- **Headless origin**: `agy -p` writes no `history.jsonl`, so headless user inputs stay `unknown` origin. The kit never requests a continuation at `Stop` in interactive or headless mode.

## Acceptance

All isolated-home tests and native runs redirect or unset kit, memory, and other client environment overrides (`HOME`, `MRCALL_KIT_HOME`, `MRCALL_KIT_MEMORY_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `ANTIGRAVITY_*`) so the live maintainer home and primary checkout are never read or mutated.

1. `python3 shared/scripts/build-agents.py --check` passes and generates all five `agy/agents/*.md` roles plus `agy/AGENTS.block.md`.
2. Deterministic unit and install tests pass (`tests/test_agy_install.sh`, `tests/test_memory_agy_reader.py`, and existing shell/Python suites without regression), including bare `recall on` behavior on both an `agy`-only install and a multi-client (`all`) install, and `install.sh` hook refresh behavior on already-registered clients.
3. Isolated-home native verification on the installed host `agy` binary (`1.5.29+`; host auto-updated `1.5.29` -> `1.5.30` -> `1.5.31`, verified end-to-end on `1.5.30` and `1.5.31`) succeeds end-to-end:
   - `install.sh --environment agy --features doc-harness,memory --mode copy|symlink` installs cleanly into isolated `HOME`, and `uninstall.sh` removes only kit-owned assets and unregisters `agy` hooks.
   - Harness lifecycle in an isolated `agy` project repository: `agy` loads the project's root `AGENTS.md`, bootstraps `docs/` via `doc-create`, runs `doc-start` (surfacing `startup` memory while excluding the asking session), and closes a small change via `doc-end` with an explicit `doc-critic` pass.
   - `agy agents` lists all five kit roles; `invoke_subagent` verifies read-only (`reviewer`/`verify`) omits `write_file`/`edit_file` and `execute` holds write/edit/shell tools.
   - Bare `recall on` (on both `agy`-only and multi-client homes) and `recall on agy` register `~/.gemini/config/hooks.json`; an interactive PTY session records `operator` messages (without duplicating the first prompt), captures `/rename`, queries `recall --operator` and finds the recorded message with its `op-` reference in the shared project store, delivers `<mrcall-kit-memory kind="after-compaction">` once per compaction via `PreInvocation` after manual `/compact` and after automatic compaction (`AGY_CLI_AUTO_COMPACT_OVERRIDE`, including a native mid-turn automatic-compaction trace showing the `CHECKPOINT` step, the next same-turn `PreInvocation`, and exactly one injection).
   - With the retired threshold forced low, an ordinary interactive turn ends with the original answer intact. `Stop` imports the turn without requesting a hand-off. Explicit `/ai-new` records a valid hand-off (`is_valid_checkpoint` / `missing_fields_json: []`) that `/ai-resume` retrieves in a fresh session without a manual session ID.
4. Before any project-local search, `recall search --all-projects` returns a message stored only in a legacy linked-worktree database exactly once with its original reference, even when an unrelated project sorts first and the canonical database is absent.
5. The impact inventory and `doc-critic` review cover the public site, platform register and all four affected diagrams in `docs/assets/` (`pa2s-flow.svg`, `pa2s-hero.svg`, `pa2s-pillars.svg`, `pa2s-supervision.svg`).
6. Independent Codex reviewer sessions pass at the brief, plan, milestone, and final gates; during closure (`doc-end`), the mechanical gate (`doc-check.py --repo .`), explicit `doc-critic`, and `--completion check` pass before final review; rebase onto current `main` (refreshing affected checks and re-reviewing if rebase alters the snapshot), obtain `APPROVED` final review, run `--completion finalize`, and merge that exact reviewed snapshot into `main`.
