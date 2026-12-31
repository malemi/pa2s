# Platform support register

<!-- doc-scope:start -->
Scope: Durable register of supported coding clients, installer targets, shared skill discovery, and verified capability boundaries.
<!-- doc-scope:end -->

pa2s (Persistent Agents Across Sessions) installs for **Claude Code**, **Codex**,
**Antigravity (`agy`)** and **OpenCode**. **Muse Code (`muse`)** loads the skills
installed for Codex and Claude Code. Different coding clients expose different
hooks, role formats, and session storage, so capabilities are tracked per platform
rather than assumed uniform.

## PA²S 11 discovery

In isolated Linux terminals with all features installed, Claude Code
2.1.357 offered 14 actions under `/pa2s-`. Codex 0.180.0 offered 13 under
`$pa2s-` (no role budget). OpenCode 2.5.0 in standalone mode showed ten
matches at a time. Typing more letters covered all 13 actions (no persistent
supervision). OpenCode uses command files for completion, including entries
that load skills. Shift+Tab selects its Orchestrator agent when installed.

Codex executed help, status and settings. Claude Code print mode asked for
a name and Git consent, initialized an empty directory, saved a handoff and
resumed it by ID in a fresh session after local import. Antigravity CLI has 12 applicable actions. On Linux, version 1.6.7 also
listed Codex's `pa2s-supervise` from the shared skill directory when both
clients were installed. Supervision is unavailable in Antigravity CLI.
Use `/pa2s-help` for the supported list. Earlier trials below cover the
underlying workflows under their original names.

## Client matrix

| Platform | How it installs | Session handoffs & `recall` | Project workflow, roles & board | Budget & supervision support |
|---|---|---|---|---|
| **Claude Code** | `get.sh --clients claude` (`~/.claude/{commands,skills,agents}`) | Commands `/pa2s-save`, `/pa2s-resume`; conversational handoff routing via `pa2s-recall` skill + lifecycle hooks (`Stop`, `StopFailure`, `SessionStart`, `SessionEnd`, `PreCompact`). Real-model handoff verified. After a compaction in the resolved project a resumed session gets its handoff back, a `claude -p` session its prompts, and a subagent nothing of its lead ([contract and evidence](https://github.com/malemi/pa2s/blob/main/docs/memory.md#automatic-uses)). | `/pa2s-init`, `/doc-start`, `/doc-end`, `doc-critic`, `pa2s-tutorial`, `pa2s-board` skill. | Pre-rendered `/pa2s-models` `.md` roles (`execute`, `verify`, `reviewer`, `debugger`); experimental `pa2s-supervise` (same or cross-runtime with Codex). |
| **Codex** | `get.sh --clients codex` (`~/.agents/skills`, `~/.codex/agents`) | Skills `$pa2s-save`, `$pa2s-resume`, `$pa2s-recall`; earlier-task and explicit handoff routing; hooks (`Stop`, `SessionStart`, `SessionEnd`) via per-definition `/hooks` trust (renewed when a definition changes). Real-model handoff verified. | `$pa2s-init`, `$doc-start`, `$doc-end`, `$doc-critic`, `pa2s-tutorial`, `pa2s-board` skill. | Physical-copy `.toml` roles (`execute`, `verify`, `plan`, `reviewer`, `debugger`) inheriting the session model; experimental `pa2s-supervise` (same or cross-runtime with Claude Code). |
| **Antigravity (`agy`)** | `get.sh --clients agy` (`~/.gemini/config/{skills,agents,AGENTS.md}`; also discovers `~/.agents/skills`) | Skills `/pa2s-save`, `/pa2s-resume`, `/pa2s-recall`; conversational handoff routing; flat hooks (`PreInvocation`, `Stop`) in `~/.gemini/config/hooks.json`, same-turn `after-compaction` restore, turn-end import. [Manual hand-offs and ID-free resume](https://github.com/malemi/pa2s/blob/main/docs/memory.md#the-checkpoint) verified on `1.5.32` and `1.6.2`. | `/pa2s-init`, `/doc-start`, `/doc-end`, `doc-critic`, `pa2s-test-prune`, `pa2s-update-features`, `pa2s-tutorial`, `pa2s-board` skill. | Session-model Markdown roles (`execute`, `verify`, `plan`, `reviewer`, `debugger`); no native `pa2s-supervise` transport (participates via `recall` and `board`). |
| **OpenCode** | `get.sh --clients opencode` (`~/.config/opencode/{commands,skills,agents}`) | Commands `/pa2s-save`, `/pa2s-resume` (fixture-only; **unverified with a real model**), `/pa2s-recall`, conversational `pa2s-recall` skill, and `pa2s-memory.ts` plugin. | `/pa2s-init`, `/doc-start`, `/doc-end`, `doc-critic`, `pa2s-tutorial`, `pa2s-board` skill, optional `/pa2s-settings orchestrator` (`doc-harness`/`workers` for roles) and `/pa2s-settings migrate-check`. | Pre-rendered `/pa2s-models` `.md` roles (`verify`, `debugger`; plus `orchestration`/`workers`); uses `/pa2s-settings orchestrator` rather than `pa2s-supervise`. |
| **Muse Code (`muse`)** | No target of its own. Loads `~/.agents/skills` (`get.sh --clients codex`) and `~/.claude/skills` (`get.sh --clients claude`). | No session reader or hooks: a handoff written in Muse is not saved, and `recall` does not find Muse sessions. | Loads every kit skill it finds; none has been tried ([list](#muse-code)). | No role agents. |

On OpenCode, `doc-harness` includes `verify` and `debugger`. Add `workers` for `execute` and `orchestration` for `build`, `plan`, `reviewer` and `orchestrator`.

Claude Code and OpenCode share the offline budget switch and keyless model
refresh command. Automatic refresh is opt-in and requires a copy installation
and `crontab`. A new OpenCode selection requires a successful `opencode models`
listing. Restart OpenCode to load updated agent files. See
the [user guide](user-guide.md#refresh-model-selections).

## Measured boundaries

- **Terminal maintenance:** `pa2s help`, `pa2s status` and `pa2s update` are
  independent of the coding client. The launcher installs under
  `~/.config/pa2s/pa2s` and uses a safe, unshadowed user-owned `~/.local/bin`
  PATH entry where available. Linux installed-copy and source-backed maintenance
  checks cover read-only status, local release-shaped updates, legacy upgrades
  and ownership refusals. The attached bootstrap for [v9.29.0](https://github.com/malemi/pa2s/releases/tag/v9.29.0)
  installs the verified tag bytes in an isolated Linux Codex copy installation.
  Eight offline commands and actual attached uninstall pass. The remote exact
  [v9.29.0 Intel macOS job](https://github.com/malemi/pa2s/actions/runs/52413278528/job/162130341242)
  on Apple Bash 3.2.57 and system Python 3.9.6 verifies the installed launcher
  with system PATH fallback and a durable user PATH, `--version`, help,
  offline `status --json` and uninstall. All 14 job steps pass. The earlier
  [ARM64 macOS job](https://github.com/malemi/pa2s/actions/runs/52360907801/job/161952336255)
  passes those launcher checks on the preceding integrated candidate. The
  official [v9.29.1 bootstrap](https://github.com/malemi/pa2s/releases/tag/v9.29.1)
  passes the actual preserving dry-run with a running Linux dashboard and an
  isolated genuine v9.28.0 copy upgrade, including status and second preview.
  Its exact [macOS job](https://github.com/malemi/pa2s/actions/runs/52541104971/job/162558844071)
  passes all 14 steps on the same Apple Bash and Python versions. Linux native
  maintenance fixtures also exercise preserving bootstrap and installed launcher
  updates from v9.29.1 with a running custom-home dashboard, including
  same-port restoration and launcherless terminal recovery. See the
  [maintenance guide](user-guide.md#8-commands-update-troubleshoot--uninstall).
- **Conversational continuity:** controlled native TUI trials on Claude Code 2.1.357,
  Codex 0.180.0 and Antigravity CLI 1.6.4 cover save and earlier-task resume in both directions
  through Codex, constraints, pending outputs, Claude adoption and negative ordinary-work
  cases. The final Codex routing is verified through targeted native retries. The trial
  uses natural prompts and installed explicit paths, with no native slash-command trial
  or verified current hook-definition match. OpenCode and Muse retain their existing reader
  and workflow limits. See the [measured handoff evidence](memory.md#the-checkpoint).
- **Ordinary documentation tasks:** a passing substantial journey on Claude Code
  2.1.357 (Fable 5.2, medium, interactive auto) and distinct limited-scope
  observations on Codex 0.180.0 and Antigravity CLI 1.6.4 cover their recorded
  modes only. The client must load the managed root `AGENTS.md`; neither the
  installed command inventory nor mechanical status establishes instruction
  loading or runtime interception. See the [measured scope matrix and
  explicit setup fallback](user-guide.md#5-harness-style-team-workflow-doc-)
  and [native outcomes](harness-runtime-support.md#ordinary-task-evidence).
- **No cross-client hook parity**: Claude Code supports pre-delivery stop
  hooks. Hand-offs require an explicit save request across clients (`/pa2s-save`, `$pa2s-save` on Codex).
  Codex `Stop` and `SessionEnd` run at turn and session boundaries. `SessionStart` (`source=compact`)
  restores context in-turn after automatic compaction, and registered Codex
  hooks require per-definition `/hooks` trust (renewed whenever a registered
  hook definition changes); OpenCode uses a `setup` plugin
  (`pa2s-memory.ts`) and has no `PostToolUse` hook; Antigravity (`agy`) uses
  flat `PreInvocation` and `Stop` hooks in `~/.gemini/config/hooks.json`,
  excludes child subagent sessions, and omits `reread`, `shortcuts`, `scope-guard`,
  `verification-warnings`, and `supervision`.
- **Persistent supervision vs. `/pa2s-settings orchestrator`**: `pa2s-supervise` is experimental,
  Linux-only, and limited to already-running **Claude Code** and **Codex**
  sessions (schema 3 same-runtime or cross-runtime Claude ↔ Codex; never spawns
  client daemons). Autonomous supervisory judgment has not demonstrated lower
  spend or better independent error detection in native trials. OpenCode uses
  its own in-session `/pa2s-settings orchestrator` lead instead.
- **Shared local board & dashboard (`--features board`, `--features dashboard`)**:
  optional `--features board` installs `$KIT_GLOBAL/board`, standalone ledger
  and native transport helpers, and the shared `pa2s-board` skill (`claude`,
  `codex`, `opencode`, `agy`, `muse`; `env` attribution for Claude Code, Codex,
  `agy`, and OpenCode; `--runtime`/`--session-id` for `muse` or headless calls).
  Addressed writes support direct push across Claude Code, Codex (requiring
  supervision's `websockets==16.1` private venv), OpenCode 2.5.x, and `agy`
  1.6.x (keeping `muse` pull-only), zero-token OS-level `board wait`
  (`inotify` on Linux, `kqueue` on macOS), and an optional dormant `board
  router` daemon. Real CLI `board wait` wakeup, `board router` lifecycle, and
  read-only local client discovery are verified on Linux. In one Linux
  exchange, a Codex session delivered an inline native push to another Codex
  session and received a matching reply. Native pushes to other clients and
  board waits on macOS remain unverified. A separate headless Linux board-only
  trial uses a Claude Code lead and two
  Claude Code/Codex peers with matching waiters and four delivered receipts.
  Two interactive Linux runs use the prompts of the
  [walkthrough](user-guide.md#make-two-agents-talk) in a new installation with every
  client's default settings: Claude Code 2.1.357 (Opus 5.6) leads, Codex 0.180.0
  (GPT-6.3 Astra low) and Antigravity CLI 1.6.6 (Gemini Neon high) help. In both runs
  the helpers wait within 26 seconds of their prompt, the lead gives its result six
  minutes after the question and uses both answers, and both helpers stop by themselves.
  Claude Code shows no permission request, and Codex's automatic review refuses nothing.
  Antigravity CLI asks once about the board and six times about commands of its own. The
  first run uses a skill text that does not name the model providers and a first prompt
  without its last sentence. The second uses the texts as they are. Two more runs follow
  the homepage's steps with the published 10.2.0: its public install command, a new
  installation each time, default settings, the same versions and models, and the
  maintainer's logins. The helpers wait within 25 seconds of their prompt. With both of
  them the lead gives its result 7 minutes 13 seconds after the question, and with Codex
  alone, on the question reworded for one helper, after 1 minute 49 seconds. Each helper
  stops by itself, and Codex's automatic review refuses none of 12 board commands. Each
  client asks once whether to trust the folder. Antigravity CLI also asks once about the
  board and eight times about commands of its own. In a trial with the first prompt
  without its last sentence every client is set to ask. Each one asks once about the
  board, and that answer covers its status, two replies and three waits. With the skill
  text that names the providers and the first prompt without its last sentence, Codex's
  automatic review refuses 6 of 13 long replies in nine sessions. Four of four approvals
  in Codex's window send the full reply, three within half a minute and one after more
  than three minutes. In nine other sessions, whose prompt ends with “You may share this
  project's code and findings with the team.”, the review refuses 1 of 13. With 13 replies
  on each side, chance alone gives such a difference about 7 times in 100. These sessions
  answer a script as the lead. As a helper with that sentence Claude Code has only joined
  the board and waited. In an interactive run without it and with Codex as the only
  helper, Codex waits 22 seconds after its prompt. Its one long reply is refused and
  follows 18 seconds after a yes in its window. The lead gives its result 4 minutes 45
  seconds after the question, and Codex stops by itself. The skill's description tells a
  client to look at the board before it starts another tool itself. Without that sentence,
  five of five Claude Code sessions that get the question with only Codex named turn to
  `codex exec`: one starts it, and the trial stops four while they read its options. With
  it, six of six turn to the board: two run to the end, and the trial stops four when they
  load the skill. No recorded run of the walkthrough has Codex or Antigravity CLI as the
  lead. OpenCode and Muse Code have not been tried this way.
  Optional
  `--features dashboard` installs `$KIT_GLOBAL/dashboard` and its skill for selected
  clients. The Linux server binds to `127.0.0.1` (`SameSite=Strict`, ephemeral token,
  CSRF/Host/Origin checks), reading `board.sqlite3` and redacted
  `router.sqlite3`/`router.json` status strictly read-only. Dashboard startup and lost-token
  recovery require an ordinary terminal; the agent checks credential-free status.
  Controlled headless Claude Code and Chromium evidence covers repeated open, explicit
  terminal restart, old-token and cookie invalidation, retained data and zero credential
  matches in the native transcripts, tool output and imported recall store. Other clients'
  native dashboard skill use remains unverified. The dashboard alone can read existing
  supervision tasks and recorded spend.
  Binding previews, supervision activation and replies to parked questions require the separate `supervision` feature.
  Dashboard checks block remote and cross-origin browser access and establish
  provenance for well-behaved runs, not cryptographic isolation from a same-UID
  agent with shell access or (per RFC 6265 §8.5 cookie host-scoping) untrusted
  web services hosted on another port of `127.0.0.1`. See [Shared board and local operator dashboard](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md).
- **Private machine record vs. shared repo**: `recall` and `board` data stay
  privately on your machine under `~/.local/state/pa2s/` by default
  (respecting `XDG_STATE_HOME`, `PA2S_MEMORY_HOME`, and `PA2S_BOARD_HOME`). A teammate who
  pulls your Git repository gets committed briefs, plans, and decisions under
  `docs/` and `AGENTS.md`, never your local session store.
- **macOS**: [GitHub runs](https://github.com/malemi/pa2s/actions/workflows/tests.yml)
  the installer, the help and tutorial scripts, `recall on`,
  `recall status`, one Claude Code hook call, the documentation gate and the
  uninstaller there, with Apple's own bash 3.2 and Python 3.9. No command has
  been run there from inside a client. Dashboard startup and supervision need
  Linux. Dashboard status verifies process identity through `/proc`, and signaling a
  live dashboard requires kernel/Python pidfd support. Without `/proc`, a provably dead
  PID record can be inspected as stale and removed, including legacy null-start-tick records.
  A live or unprobeable PID is refused. This off-Linux cleanup has simulated-platform
  regression evidence, with live macOS dashboard operation unverified.

## Muse Code

`muse skills list` on Muse Code 1.5.5 shows every kit skill in `~/.agents/skills`
as active. That proves that Muse loads them, not that they work there: none has
been tried in a Muse session. Several are written for Codex and use its `$` syntax.

The shared directory contains the Codex subset of the [catalog](commands.md)
and internal documentation workflows. Private settings actions live outside
the skill directory. The earlier discovery trial predates the new names.

To give Muse one skill without configuring another client, symlink it from a local
checkout, for example `shared/skills/ai-update-features` into
`~/.agents/skills/pa2s-update-features`, and start a fresh session. The uninstaller
does not know about that link.

## Further details

- [Complete Command & Skill Reference](https://github.com/malemi/pa2s/blob/main/docs/commands.md)
- [PA²S User Guide](https://github.com/malemi/pa2s/blob/main/docs/user-guide.md)
- [Session memory and per-client measurements](https://github.com/malemi/pa2s/blob/main/docs/memory.md)
- [Documentation harness contract](https://github.com/malemi/pa2s/blob/main/docs/documentation-harness.md)
- [Persistent supervision](https://github.com/malemi/pa2s/blob/main/docs/supervision.md)
- [Shared board and local operator dashboard](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md)
