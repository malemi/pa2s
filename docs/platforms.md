# Platform support register

<!-- doc-scope:start -->
Scope: Durable register of supported coding clients, installer targets, shared skill discovery, and verified capability boundaries.
<!-- doc-scope:end -->

pa2s (Persistent Agents Across Sessions) runs across **Claude Code**, **Codex**,
**Antigravity (`agy`)**, **OpenCode**, and **Muse Code (`muse`)**. Different
coding clients expose different hooks, role formats, and session storage, so
capabilities are tracked per platform rather than assumed uniform.

## Client matrix

| Platform | How it installs | Session handoffs & `recall` | Project workflow, roles & board | Budget & supervision support |
|---|---|---|---|---|
| **Claude Code** | `get.sh --clients claude` (`~/.claude/{commands,skills,agents}`) | Commands `/ai-new`, `/ai-resume`; `recall` skill + lifecycle hooks (`Stop`, `StopFailure`, `SessionStart`, `SessionEnd`, `PreCompact`). | `/doc-create`, `/doc-start`, `/doc-end`, `doc-critic`, `pa2s-tutorial`, `board` skill, optional `/router`. | Pre-rendered `/ai-budget` `.md` roles (`execute`, `verify`, `reviewer`, `debugger`); experimental `supervisor` (same or cross-runtime with Codex). |
| **Codex** | `get.sh --clients codex` (`~/.agents/skills`, `~/.codex/agents`) | Skills `$ai-new`, `$ai-resume`, `$recall`; turn/session hooks (`Stop`, `SessionStart`, `SessionEnd`) via one-time `/hooks` trust. | `$doc-create`, `$doc-start`, `$doc-end`, `$doc-critic`, `pa2s-tutorial`, `board` skill. | Physical-copy `.toml` roles (`execute`, `verify`, `plan`, `reviewer`, `debugger`) inheriting the session model; experimental `supervisor` (same or cross-runtime with Claude Code). |
| **Antigravity (`agy`)** | Discovers `~/.agents/skills` (shared skills via `get.sh --clients codex` or `all`) | No `recall` session reader or runtime hooks on `main`. | Shared skills in `~/.agents/skills` (`pa2s-tutorial`, `board`, `doc-critic`, `test-prune`, `ai-update-features`). | No role-agent pinning or native `supervisor` transport on `main` (`agy` participates via shared skills and the shared `board`). |
| **OpenCode** | `get.sh --clients opencode` (`~/.config/opencode/{commands,skills,agents}`) | Commands `/ai-new`, `/ai-resume`, `/recall` and `mrcall-memory.ts` plugin. | `/doc-create`, `/doc-start`, `/doc-end`, `doc-critic`, `pa2s-tutorial`, `board` skill, `/orchestrator`, `/migrate-check`. | Pre-rendered `/ai-budget` roles (`execute`, `verify`, `debugger`, `build`, `plan`, `reviewer`, `orchestrator`); no `supervisor` (uses `/orchestrator`). |
| **Muse Code (`muse`)** | Discovers `~/.agents/skills` (shared skills via `get.sh --clients codex` or `all`) | No `recall` session reader or runtime hooks. | Shared skills in `~/.agents/skills` (`pa2s-tutorial`, `board`, `doc-critic`, `test-prune`, `ai-update-features`). | No role-agent pinning or native supervision (`muse` uses shared skills and the shared `board`). |

On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`. The OpenCode handoff commands have been tested with a fixture provider only.

## Measured boundaries

- **No cross-client hook parity**: Claude Code supports pre-delivery stop
  hooks, mid-turn checkpoints (opt-in), and automatic growth checkpoints;
  Codex `Stop` and `SessionEnd` hooks run at turn/session boundaries
  (checkpoint requests are `Stop`-only), `SessionStart` (`source=compact`)
  restores context after compaction, and registered Codex hooks require one-time
  `/hooks` trust; OpenCode uses a `setup` plugin (`mrcall-memory.ts`) and has
  no `PostToolUse` hook; Antigravity (`agy`) and Muse Code (`muse`) discover
  shared skills under `~/.agents/skills/` and have no `recall` session readers
  or runtime hooks on `main`.
- **Persistent supervision vs. `/orchestrator`**: `supervisor` is experimental,
  Linux-only, and limited to already-running **Claude Code** and **Codex**
  sessions (schema 3 same-runtime or cross-runtime Claude ↔ Codex; never spawns
  client daemons). Autonomous supervisory judgment has not demonstrated lower
  spend or better independent error detection in native trials. OpenCode uses
  its own in-session `/orchestrator` lead instead.
- **Shared local board & dashboard (`--features board`, `--features dashboard`)**:
  optional `--features board` installs `$KIT_GLOBAL/board` and the shared
  `board` skill (`claude`, `codex`, `opencode`, `agy`, `muse`; env attribution
  for Claude Code and Codex, `--runtime`/`--session-id` for other clients).
  Optional `--features dashboard` installs `$KIT_GLOBAL/dashboard` on
  `127.0.0.1` (`SameSite=Strict`, ephemeral token, CSRF/Host/Origin checks).
  The dashboard alone can read existing supervision tasks and recorded spend.
  Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature.
  Dashboard checks block remote and cross-origin browser access and establish
  provenance for well-behaved runs, not cryptographic isolation from a same-UID
  agent with shell access or (per RFC 6265 §8.5 cookie host-scoping) untrusted
  web services hosted on another port of `127.0.0.1`. See [Shared board and local operator dashboard](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md).
- **Private machine record vs. shared repo**: `recall` and `board` data stay
  privately on your machine under `~/.local/state/mrcall-ai-kit/`. A teammate who
  pulls your Git repository gets committed briefs, plans, and decisions under
  `docs/` and `AGENTS.md`, never your local session store.

## Further details

- [Complete Command & Skill Reference](https://github.com/malemi/pa2s/blob/main/docs/commands.md)
- [PA²S User Guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md)
- [Session memory and per-client measurements](https://github.com/malemi/pa2s/blob/main/docs/memory.md)
- [Documentation harness contract](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md)
- [Persistent supervision](https://github.com/malemi/pa2s/blob/main/docs/supervision.md)
- [Shared board and local operator dashboard](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md)
