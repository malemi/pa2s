# Changelog

Versions are `MAJOR.MINOR.PATCH`. Product majors 9, 10 and 11 use documentation
protocol 9. The compatibility rule and release command are in [`docs/documentation-harness.md`](docs/documentation-harness.md),
section "Releasing". Each released section below is the body of its GitHub
Release, after an optional first line naming the commit.

## Unreleased

## v11.0.1 — 2026-12-31

- **Shared skill discovery.** If Antigravity CLI lists the Codex supervision skill, the skill explains which clients support it. Use `/pa2s-help` for the actions available in Antigravity CLI.

- **Preserving upgrades from older installations.** PA²S keeps obsolete file records inactive when the directory that replaced them is retired with a verified backup. This fixes a false mixed version and missing `doc-create` files after the v11 rename. If v11.0.0 reported incomplete release provenance for these files, keep the backups in place, preview with `pa2s update --dry-run` and retry with `pa2s update`.

## v11.0.0 — 2026-12-31

- **Breaking change to chat commands.** Type `$pa2s-` in Codex or `/pa2s-` in Claude Code, OpenCode or Antigravity CLI. Choose from twelve actions according to your client and installed features. The two developer tools remain separate as `pa2s-update-features` and `pa2s-test-prune`.
- Use `pa2s-init` for project setup, `pa2s-save` and `pa2s-resume` for handoffs, `pa2s-models` for role budgets and `pa2s-settings` for specialist controls. See the [complete name mapping](https://github.com/malemi/pa2s/blob/v11.0.0/docs/commands.md#moving-from-earlier-releases). Natural requests still work.
- The Claude model router is retired. Remove `router` from explicit install selections. The board relay, role budgets and stored sessions are independent.
- For a copy installation preview with `pa2s update --dry-run`, apply with `pa2s update` and restart clients. Check `pa2s status` and review changed Codex definitions in `/hooks`. Existing protocol v9 projects require no migration.

## v10.2.0 — 2026-12-31

- **Your coding tools work as one team.** Tell each helper “Join the board. Answer the team's questions until the lead says we're done. You may share this project's code and findings with the team.” Then talk only to your lead, unless a helper asks for your permission. The lead finds the waiting sessions, asks them, compares the answers and tells them when the work is over, and they stop by themselves. When you say “ask Codex”, your lead looks on the board for a waiting session before it starts Codex itself. When none is waiting, it tells you what to type. This has been tried with Claude Code as the lead.
- **One permission for the board.** The board skill starts every command with the full path of the board program. The answer that always allows it in the dialog of Claude Code, Codex or Antigravity CLI covers the board and no other program. In Codex and Antigravity CLI it holds in all your projects, in Claude Code only in the present one. After the update, a client that asked you about the board before asks once more, because the command has a new form. If Claude Code saved a rule for all `python3` commands when you allowed the earlier board, you can remove it. The skill and the request that Codex shows say where the messages go: the board is a file on this computer, the other sessions in the project read it, and each client sends what it reads to its own model provider. With the last sentence of the prompt above you allow the helper to send your project's code and its findings to those sessions and providers. Without it, Codex's automatic review refuses more of the long answers until you say yes in Codex's window.
- **One wait that never changes.** `board wait --for-me` returns the oldest message that the session has not received yet, or waits for one. A message sent between two waits is not lost, also when a push of it failed or a guard such as a VETO refused the push. A new session does not receive messages that were sent to its whole client before it joined. After the update, a session that has used the board before first gets older messages that it never received through `wait --for-me` or a push, each once. `wait --for-me --since N` still returns the messages after `N` that the session has not received, at most 200 per call, now also those whose push failed or was refused by a guard. A second wait of the same session fails and names the one that is running.
- **A wait survives a slow disk.** `board wait` ended with “database is locked” when another process held the board for more than a second. It now keeps trying for at least 30 seconds.
- **An idle wait no longer keeps a processor busy.** On Linux, after the first messages on a board, every `board wait` read the board without a pause and used most of a processor core. It now sleeps until the board is written.
- **Sessions that use the board at the same moment no longer fail by chance.** Opening the board, its delivery record or the supervision ledger could fail with “hard-linked … file refused” while another process deleted a temporary database file. Nothing was linked. A real hard link is still refused.
- **`doc-create` starts a project below an empty `.git` folder.** Git ignores such a folder, which Codex's sandbox can leave behind, but PA²S took it for a project and refused.
- The board program without a subcommand shows the status, which names the sessions that wait for a message. A client's sandbox can hide those sessions. The status then says `unknown` and asks to run the command outside the sandbox. `--json` works after every board subcommand.

## v10.1.0 — 2026-12-30

- Start `doc-create` in an empty directory. Choose a project name and confirm
  once to initialize local Git, commit a README on `main` and continue with
  documentation setup. The directory keeps its name and no remote is created.

## v10.0.0 — 2026-12-30

- Resume a recorded session by full ID from another Git repository on the same machine. PA²S identifies the project and asks for a choice when several match. Names, prefixes and automatic selection stay local.
- PA²S v10 retains documentation protocol v9. Existing v9 projects need no migration.

## v9.30.1 — 2026-12-29

- Preserving updates show the current client and phase, with elapsed-time messages during slow installer steps.

## v9.30.0 — 2026-12-29

- Preserving updates automatically suspend and restore verified running dashboards, including custom homes, with recovery after interrupted or partial updates.
- Public maintenance commands are discoverable through `pa2s help` and the bootstrap `--maintenance` fallback. Update failures identify the blocking service or process and give supported recovery and retry commands.

## v9.29.1 — 2026-12-29

- **First preserving upgrade and active-service previews.** The latest bootstrap recovers verifiable legacy copy selections, including historical dashboard clients and superseded nested asset records, and retains proven choices across multi-group retries. Ambiguous selections and genuine ownership conflicts provide actionable recovery instructions. A preserving preview reports active or unverified service apply preconditions without stopping services. Actual updates still require the strict all-group quiescence check before writing installed assets and recheck each group before replacement. Existing activation settings are preserved.

## v9.29.0 — 2026-12-28

- **One terminal command for maintenance.** `pa2s help`, `pa2s status` and `pa2s --version` discover and inspect an installation offline; `status --json` reports safe observations without importing sessions or opening stores. `pa2s update` preserves verified client and feature selections on copy installations, with explicit retirement previews and safe source-backed recovery instructions. The maintained launcher remains available when no suitable PATH entry exists.
- **Concise installation and reliable help.** Default installer output summarizes actual selections and next actions; `--verbose` retains per-file detail. Discovery, tutorial, budget and recall commands have conventional help, unknown tutorial sections fail with recovery guidance, and board status accepts `--json` on either side of the subcommand. Detailed `recall status` retains its existing initialization and import behavior.

- **Conversational continuity and coordination.** Explicit natural-language save and earlier-task resume requests use existing handoffs and attributed candidate evidence, with ordinary work and decision-only search kept separate. The optional board exposes matching waiter readiness and wait progress for one lead coordinating several prepared peers. The optional dashboard skill opens verified status without credentials and directs first login or lost-token recovery to the operator's ordinary terminal. Recovery preserves the same verified configuration and local data while invalidating prior browser sessions and tokens.

- **Ordinary tasks with the documentation harness.** With managed repository instructions loaded, describe the task directly. Explicit setup and lifecycle invocations remain available for recovery. The verified substantial journey uses Claude Code 2.1.357 interactive Fable 5.2, with separate measured Codex and Antigravity request scopes. Closure retains exact approved artifacts and reports in private Git metadata, requires milestone approval before substantial closure, and checks finalization before any metadata-only commit.

- **Supervision project identity and VETO enforcement.** Task preview, creation and explicit project updates share the board's Git-validated project resolver or the standalone fallback. Invalid ancestor Git markers cannot redirect a task to the wrong board project. Symlink installations use their selected optional packages, and existing incorrectly stored task projects can be corrected through the revision-checked task update while retaining the read-only VETO gate. Partial upgrades refresh the verified supervision resolver and cron dependency group together when the retained refresh is needed. If a companion cannot be verified, the retained supervision package and cron are preserved with explicit reinstall guidance.

## v9.28.0 — 2026-12-28

- **PA²S naming.** Current messages, handoff delimiters, memory wrappers, managed instructions, plugins, environment override names and user-facing help use PA²S. Historical messages and checkpoints retain their provenance and readability. Existing manifest-owned releases, including retained optional features and archive-based symlink upgrades, migrate verified identifiers while preserving custom files and local state. Stop active board wait/router, dashboard and supervision writers before updating and restart clients afterward.
- **Session-first onboarding.** The site, README, user guide and tutorials present installation and copyable prompts for daily tasks, including a two-prompt cross-client board exchange verified through real Codex and Claude Code headless sessions. Low-level commands remain in the reference.
- **Mixed-version ownership safety.** Cron migration and uninstall recognize verified installed and source-backed invocation paths; predecessor and current writers share exclusion guards. A verified existing supervision runtime can refresh its ownership marker without rebuilding dependencies.
- **Concurrent ledger writes.** Inspect optional SQLite sidecars atomically with a single metadata read, accepting a journal that disappears during another commit while retaining existing-file validation.

## v9.27.1 — 2026-12-27

- **Board delivery and recovery.** Automatic routing requires explicit metadata, retains a single selected target across restarts, coordinates filtered waiters with durable delivery receipts, recovers interrupted submissions conservatively, and reserves rate capacity at submission time. Router schema v1 upgrades transactionally to v2; stop old router and waiter processes and finish in-flight pushes before the update.
- **Transport safety.** Loopback HTTP redirects are refused, ambiguous native errors retain an uncertain outcome, and runtime-only OpenCode discovery excludes stale inactive presence.
- **Maintenance recovery.** Ambiguous Bash array references refuse environment migration before any write, reinstalling an absent owned destination retains its recorded backup, and an interrupted GitHub Release can resume at the exact intended tag and asset identity.

## v9.27.0 — 2026-12-27

- **Reactive zero-token cross-provider `board` messaging.** Addressed `board post`, `question`, `reply`, and `handoff` writes push directly to live Claude Code, Codex (`websockets==16.1`), OpenCode 2.5.x, and Antigravity CLI (`agy`) 1.6.x sessions while keeping Muse Code (`muse`) pull-only. `board.sqlite3` remains schema v1 append-only, with mutable presence, wait leases, delivery receipts, and circuit breakers stored in sibling `0600` WAL `router.sqlite3`.
- **Zero-token OS cursor watcher (`board wait`) and optional dormant `board router`.** `board wait --for-me` uses Linux `inotify` and macOS `kqueue` (watching both directory and `-wal`) with `wait_leases` coordination to wake without polling loops or duplicate pushes. `board router start|status|stop|run-once` adds optional relay, 250ms burst coalescing, `uncertain` reconciliation, `AI_KIT_BOARD_MESSAGE` / ledger `kind='board'` provenance, active `veto` blocking, `max_hops`, 3-round-trip ping-pong circuit breaking, sliding-window rate limits, fail-closed `--max-tokens` / `--max-project-tokens` spend ceilings, and 3-failure circuit breakers.
- **Dashboard router visibility, standalone `board` install, and clean router uninstall.** Dashboard `/api/board` and `/api/overview` surface redacted `router.sqlite3` presence, deliveries, and `router.json` status strictly read-only without WAL sidecars; standalone `--features board` installs ledger and native transport helpers without `supervision/store.py`; `uninstall.sh` and path migration stop and preserve live `board router` state cleanly while honoring `PA2S_BOARD_HOME`.

## v9.26.0 — 2026-12-27

- **PA²S environment names.** Existing kit overrides are also available as `PA2S_*`, with the new names taking precedence and legacy aliases remaining compatible. The installed `env-migrate.py` utility previews or renames shell profile variables and verified kit cron assignments; current shell values can be migrated without exposing them.

## v9.25.1 — 2026-12-27

- **Update legacy symlink installations through the copy bootstrap.** Verified owned source-backed assets and new dependencies become standalone copies in the recoverable path migration, even for omitted retained features. The previous checkout and recorded backups are preserved.
- **Actionable session setup diagnostics.** Missing or incompatible kit helpers and newer documentation profiles show the published update command, while project migration remains explicit.

## v9.25.0 — 2026-12-27

- **Keep Claude Code and OpenCode role models current automatically.** `/ai-budget refresh` selects current models for all three budgets from the free OpenRouter catalogue. `/ai-budget auto on` enables an hourly freshness check, off by default. Offline budget switches use the cached selection, existing edited role files and backups are preserved, and status reports model selection dates per client.

- **Direct upgrades from the old installation path retain new dependencies.** The migration installs required files of previously installed model-budget and supervision commands, even when the update omits those features.

## v9.24.0 — 2026-12-27

- **The installed directories use the PA²S name.** Updating a former default installation relocates its configuration, local state and kit-owned data to `pa2s`, preserving recorded backups, settings, hook registrations and local databases. The migration uses a recoverable transaction, and existing repository v9 managed blocks can be upgraded with `doc-migrate.py`.

## v9.23.0 — 2026-12-27

- **Current role models, without an OpenRouter key.** Claude Code and OpenCode role choices use the free catalogue’s embedded Artificial Analysis scores. The medium OpenCode planning and lead roles retain a $6 per million output-token ceiling.
- **Installer updates retain recorded backups.** Unchanged kit-owned files can be replaced without creating another backup, including when a new release changes their contents.

## v9.22.0 — 2026-12-26

- **Closing a session reads a quarter of the text.** The `doc-end` workflow goes from 38 KB to about 10 KB on every
  client. The release steps and the rules for oversized documents are separate files, read only when they apply.
- **No more JSON by hand.** `doc-check.py --completion` takes flags for every step and fills in hashes, paths and
  bindings itself. Judgments, and the digests a reviewer was given, still come from the person or agent who closes.
  `--input FILE` keeps working.
- **A closure settles what you said.** Every open message of the session being closed is settled in a document,
  marked as nothing durable, or left open with a reason in `docs/active-context.md`. The marks are written only once
  the documents are final.
- `recall open` accepts `--session ID` and `--since DATE`.
- Known limit: Codex's default sandbox keeps the message store read-only, so a closure there completes but settles no
  message, and says so.

## v9.21.1 — 2026-12-26

- **`ai-new` writes for the agent that comes next, on every client.** The hand-off states the goal in plain
  words, says what is authorised and who set each limit, and lists the next steps in order, with commands and
  the sign that each is done. Quotations, dates, history and anything a document already holds stay out unless
  they change what the next agent does. Hand-offs already written stay readable.
- **The closing line follows the client you name.** On Claude Code, `/ai-new the next session is
  Codex` ends with "open Codex in the project folder and type `$ai-resume <ID>`". Until now it always named the client it ran in.
- On Claude Code, a compaction summary is asked for the goal in plain words and only for the instructions that
  still limit the work.

## v9.21.0 — 2026-12-24

- **New, off until you switch it on (Claude Code):** `/lead-reminder on` helps the session you talk to keep
  its context. When it has made 20 tool calls, or taken in 60,000 characters of their output, without
  starting a worker, it is reminded to open the document that the index names and to give the rest to a
  worker. That happens at most once per message of yours. It only advises, and workers and headless runs
  never receive it. It comes with the `verification-warnings` feature.
- **Fixed: Claude Code and Codex go on when a script of the kit is missing**, except for the scope guard
  (below). With its script gone, the `verification-warnings` hook refused every tool call and the model router
  refused every prompt. The update corrects the hooks that you have switched on, and changes nothing else in
  your settings. If `verification-warnings` is on in Codex, Codex then asks you once, in `/hooks`, to trust the
  changed hook. With `--on-exist skip` the installer leaves an older `verification-warnings` hook as it is and
  warns you. The router and re-read hooks now also have a limit of 10 seconds.
- **The scope guard refuses every edit when its script is missing**, on Claude Code and Codex: a guard that
  disappears without a word is worse than one that stops you. `/scope-guard off` (`$scope-guard off` on Codex)
  switches it off without the script, and this restores the script:
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --features scope-guard`.

## v9.20.1 — 2026-12-24

- Session memory keeps a turn with the repository it ran in when the path of a removed linked
  worktree goes to another repository. Until now such a turn could move to the new repository, or
  show up in both. The first import that sees the turn records its owner, and later imports and
  rebuilds follow that record. `git init` in a folder still counts as a real move, and so does a
  repository that was deleted, renamed or folded into another one.
- To remove a copy that an earlier version left in the wrong project, run `recall import --rebuild`
  in that project. If the turn is then missing from its own project, run it there too. A message that
  was reconciled only in the wrong copy is open again. A copy whose transcript the client has deleted
  stays.
- A turn that no import saw before the path changed hands still goes to the repository that holds
  the path now, and `recall import --rebuild` in the earlier one drops it there. The other cases that
  cannot be told apart are under "Limits" in `docs/memory.md`.
- The documentation gate names a document that is not UTF-8 and goes on with the others. It stopped
  with a traceback, also at session start.
- Supervision reads a verdict that an independent review writes as it ends. It could count that
  review as unavailable, and a park that the review had rejected took effect.
- The gate's message about an obsolete scope delimiter names the current harness protocol.

## v9.20.0 — 2026-12-24

- **Changed default:** the documents promote one install command, and it installs the latest release
  instead of the tip of `main`:
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`. Each release
  attaches `uninstall.sh` and a `get.sh` that installs that release, so
  `releases/download/vX.Y.Z/get.sh` always installs that exact version. `release.sh` refuses before
  tagging when it cannot prepare them, and titles tags and releases `PA²S vX.Y.Z`.
- **Changed default:** Enter at `get.sh`'s question about the memory hooks leaves them off. Whenever
  hooks stay off, `get.sh` prints the command that turns them on.
- `install.sh` and `uninstall.sh` run on bash 3.2, the bash a Mac ships
  ([#1](https://github.com/malemi/pa2s/pull/1)): the installer no longer stops on an empty array
  under `set -u`, and the uninstaller, which did not parse there, holds its manifest in indexed
  arrays. Same output, files and manifest as before on bash 5; `tests/test_bash32_scripts.sh` runs
  both installers and the installed help scripts on bash 3.2, and is skipped on a newer bash.
- The kit installs, runs and uninstalls on Python 3.9, the version macOS ships. `auto_av.py`
  imported `tomllib` (Python 3.11) when it loaded, which stopped both installers on older versions.
  There, `recall status` and `get.sh` say that Codex's trust record cannot be read, instead of
  failing; `/ai-help` lists the Codex agents instead of printing a traceback for each; and an
  interrupt during a failed rollback of the supervision ledger is reported as itself.
- On a Mac, `uninstall.sh` stopped before removing anything when the supervision feature was
  installed (since v9.16.1). The lock that supervision takes before it changes the crontab was a
  socket name that only Linux has; elsewhere it is now a lock on the account's home directory
  (`shared/supervision/cron.py`).
- `get.sh` refuses a Python older than 3.9 and names the version it found. Its help names the version
  the copy installs and says that `--dry-run` executes the downloaded code.
- The tests run on GitHub for every pull request and every push to `main`: the whole suite on Linux,
  and on macOS an installation, a hook, the documentation gate and the uninstallation with Apple's
  own bash 3.2 and Python 3.9 (`.github/workflows/tests.yml`).
- The documentation gate fails when a document holds a private key, or a full-length key of
  Anthropic, OpenAI, GitHub, AWS or Slack. It names the file, the line and the kind of key, never the
  value. Placeholders pass. A repository whose documents hold such a key fails after updating.
- `docs/memory.md` says how to be rid of a secret pasted into a session: `recall forget` alone does
  not remove it.
- The README opens with what the kit is, whom it is for and the one command. The README and the user
  guide state the requirements (bash 3.2, Python 3.9), what a dry run executes, and that Enter leaves
  the memory hooks off.
- The public documents, the landing page and its diagrams say which check does what: `doc-check.py`,
  a script, checks links, metadata and structure; `doc-critic`, a model, compares the documents
  affected by the work with the code.
- `docs/platforms.md` lists the kit skills that Muse Code loads, says that none has been tried there,
  and names what is tested on macOS. The dashboard is documented as Linux-only.
- `watchdog-cli status <task>` no longer ends in a NameError when a worker session matches the
  task (`opencode/skills/orchestrator/scripts/watchdog_client.py`).
- Retiring automatic av removes its Claude Code and Codex hooks whichever Python interpreter
  registered them (`shared/scripts/auto_av.py`). Hooks registered under another `python3` used to
  stay in the settings file while `status` and `off` reported no registered events.
- `requirements-dev.txt` declares what the Python tests need on a fresh clone. The tests no longer
  take their git identity from `~/.gitconfig` or `websockets` from `~/.local`, and the automatic av
  installer tests pass from a virtualenv.
- The dashboard's cron test uses a `claude` of its own instead of the one installed on the machine.
- Eighteen assertions in the install tests could never fail, because `set -e` ignores `! grep`. They
  now fail on a match; none revealed anything left behind.
- The October 2026 audit of the supervision tests moved from the repository root to
  `docs/test-audits/2026-10-27-supervision-test-pruning.md`.

## v9.19.0 — 2026-12-23

- On Claude Code a compaction carries the work across (`shared/memory/slices.py`,
  `shared/scripts/session_recall.py`, `shared/memory/store.py`, `shared/memory/checkpoint.py`,
  `claude/commands/ai-resume.md`):
  - A hook call that fires inside a subagent (its input carries `agent_id`) no longer imports
    the lead's session, prints the lead's after-compaction text into the worker or records a
    delivery for the lead. A worker's `PreCompact` prints summary instructions of its own.
  - `/ai-resume` runs `recall resume --adopt claude`, which records in a new catalog table
    (`adoptions`) that the asking session works from the session found. After a compaction
    that session is given the adopted hand-off back, ahead of its own operator messages,
    until it writes a hand-off of its own.
  - A session with no operator message, such as one a script starts with `claude -p`, is given
    its prompts back, under a line saying their origin is not established as the operator's.
  - The `PreCompact` hook asks the client's summary for a "Working state" section in the
    hand-off's seven fields.
  - On Codex, OpenCode and Antigravity CLI the after-compaction text is unchanged.
    `docs/memory.md` ("After a compaction", "Measured support") holds the rules and the native
    observations, including where the client compacts relative to its window.
- Two shell tests failed by chance, one of them in 6 runs of 60: under `pipefail`, `grep -q` could
  stop reading before `echo` had written everything. Three memory tests failed on an overloaded
  machine. None of them depends on timing any more.

## v9.18.0 — 2026-12-23

- The local dashboard refreshes automatically while signed in. Updates
  preserve form drafts and keep the cursor in replies to open board
  questions and parked tasks.

## v9.17.0 — 2026-12-23

- Antigravity CLI (`agy`) support across documentation harness, bootstrapper, installer, and session memory:
  - Install `doc-harness` (`doc-create`, `doc-start`, `doc-end`, `doc-critic`, `test-prune`,
    `ai-update-features`, `pa2s-tutorial`), opt-in `board` (`--features board`), five custom role
    profiles (`debugger`, `execute`, `plan`, `reviewer`, `verify`) under `~/.gemini/config/agents/`,
    and the `agy/AGENTS.block.md` global block; update `get.sh`, comma-separated `install.sh --environment`,
    `resolve-models.py` (excluding `agy` for session-model inheritance), `ai-budget`, `ai-help`, and `ai-tutorial`.
  - Add `shared/memory/agy_reader.py`, extend `match.py` for per-normalized-text monotonic `agy`
    prompt alignment, and add `recall`/`ai-new`/`ai-resume` skills for `agy`, registering `"mrcall-memory"`
    `PreInvocation` and `Stop` flat hooks in `~/.gemini/config/hooks.json`, interactive vs headless
    origin separation, manual hand-offs, and same-turn `after-compaction` injection.
  - Mark `agy` as a supported `recall` reader in `shared/dashboard/data.py` (`CLIENT_COVERAGE_NOTE`),
    add unit and installer tests plus isolated native checks on `agy 1.5.32` and `1.6.2`, including turn-end
    recording without continuation and manual hand-offs across sessions (`tests/memory_agy_native.py`), and update `README.md`, `docs/platforms.md`, `docs/commands.md`,
    `docs/board-and-dashboard.md`, `docs/index.html`, `docs/user-guide.md`, `docs/pa2s.md`, and SVG visuals.

- Retire the memory feature's automatic checkpoint request (`shared/memory/checkpoint.py`,
  `shared/scripts/session_recall.py`, `shared/memory/register.py`,
  `shared/memory/store.py`, `shared/memory/importer.py`, `opencode/plugins/memory.ts`):
  a hand-off is now written only through `ai-new`, on every client, never on a session's own
  initiative. Removes the five environment switches
  (`MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS`, `MRCALL_KIT_SESSION_MEMORY_CHECKPOINT`,
  `MRCALL_KIT_SESSION_MEMORY_CODEX_CHECKPOINT`,
  `MRCALL_KIT_SESSION_MEMORY_CLAUDE_POSTTOOLUSE_CHECKPOINT`,
  `MRCALL_KIT_SESSION_MEMORY_CLAUDE_HEADLESS_CHECKPOINT`), Claude's `PostToolUse`
  registration, the `recall slice checkpoint-request` entry point, and the store's
  `checkpoint_requests` table (dropped in place on open, no store rebuild or layout-version
  bump needed); `recall status --audit` is removed with it. Checkpoint extraction and
  validity, the `checkpoints` table, and the after-compaction delivery are unchanged.
- Record an `/ai-new` hand-off on Claude Code when the block sits in an earlier assistant
  message of the turn than its final answer (`shared/session_scan.py`,
  `shared/memory/claude_reader.py`): `/ai-new` prints the block, runs a command for the session
  id and then writes its closing line, so the importer used to miss it and `recall resume`
  reported no checkpoint. The OpenCode reader (`shared/memory/opencode.py`) applies the same
  fallback defensively. A hand-off from a session indexed earlier is
  recovered with `recall import --rebuild`.
- Include records held only in legacy linked worktrees on the first global `recall search --all-projects`.

## v9.16.1 — 2026-12-22

**One-time supervision recovery for upgrades from v9.16.0 or earlier.**
A failed target update can leave a live task without a claim. Before
restarting supervision, use the upgraded CLI in **every state root sharing
the ledger**. Follow the [recovery commands](https://github.com/malemi/pa2s/blob/main/docs/supervision.md#upgrade-recovery-through-v9160).
Use `status` and `task-state` to pause all active and blocked completion
tasks across those roots, then resume each with its current revision to
reacquire claims. Leave conflicts paused until resolved. A paused session
question needs a cited newer operator message. Resuming a paused dashboard
question returns it to blocked until answered in the dashboard.

- Board reads handle WAL and special path characters. Writes validate the
  lock file before changing permissions and enforce append-only triggers
  on replacement. `lift` and `reply` resolve IDs globally and respect an
  explicit project.
- Supervision commits claims before task state, rechecks ownership under
  lock and releases obsolete claims after the state commit. Cleanup can
  fail after a committed change. Check status before retrying. Reviews
  respect board vetoes, observation mode and target changes. Cron carries
  state and board paths. Schema 2 rejects mixed bindings even in dry runs.
  Rescanning Claude history recognizes earlier message records.
- Spend retains confirmed target and worker increases across replacement.
  Missing or invalid readings report unknown with a lower bound. Late
  readings can overcount or undercount usage across participation boundaries.
  For currency, the CLI and dashboard retain cached and uncached increases
  separately and price unclassified input at the cheaper rate. Removing a
  target preserves the lower bound and any uncertainty.
- Copy and symlink dashboard installs respect feature selection. Board
  writes require `board`. An explicit `MRCALL_KIT_HOME` takes precedence
  for optional packages. Direct checkout runs use packages under `shared/`.
- Dashboard preview uses temporary databases and validates input before
  probes. Codex requires supervision's private environment. Launch and kit
  cron changes share a per-user lock. Failed launches attempt to restore
  their own changes. Committed launches report cleanup issues in
  `ledger_problems`. Overview errors stay local to the affected section.
  The UI shows full park questions and review positions. Daemon control
  preserves symlink installs and checks process identity before stopping.
- Update the guides, tutorial and landing page to distinguish five-client
  board access from Claude Code and Codex supervision. Tasks spanning
  both runtimes accept only token limits.

## v9.16.0 — 2026-12-16

- Revamp the PA²S showcase (`README.md`, `docs/pa2s.md`, `docs/user-guide.md`,
  `docs/platforms.md`), add the full command/skill reference
  (`docs/commands.md`), and ship the interactive `pa2s-tutorial` skill across
  default `doc-harness` installs (`install.sh`, `shared/skills/pa2s-tutorial/`).
- Add opt-in `--features board`: client-agnostic SQLite coordination board
  (`shared/board/`, `$KIT_GLOBAL/board`, `shared/skills/board/`) scoped by
  canonical Git repository root (`shared/memory/paths.py:project_root()`), with
  messages, exclusive scope claims, handoff pointers, advisory `hold`, hard
  `veto`, and Q&A (`0700`/`0600` private permissions, `fcntl.flock` WAL init),
  plus explicit `doc-harness` skill installation in `install.sh` so optional
  skills stay isolated from default installs.
- Advance `shared/supervision/` to schema 3: allow cross-runtime supervision
  bindings across Claude Code and Codex (`target_runtimes`, dual-runtime
  `cron.activate`, `tokens`-only spend on mixed runtimes, `supports_interrupt`),
  add a fail-closed read-only board `veto` gate in `control.admit()`, and add
  `operator_channel: {"kind": "dashboard"}` support while preserving read/stop
  compatibility on schema 1 and schema 2 state roots.
- Add opt-in `--features dashboard`: local-only `127.0.0.1` stdlib operator
  dashboard (`shared/dashboard/`, `$KIT_GLOBAL/dashboard`) with ephemeral
  RAM-only token auth, `HttpOnly; SameSite=Strict` + `X-PA2S-CSRF`, strict CSP
  and DOM `textContent` rendering, `?mode=ro` SQLite inspection across `recall`,
  `board`, and `supervision`, non-spawning supervision preview/launch, and
  clean shutdown on `uninstall.sh`.

## v9.15.0 — 2026-12-15

- Add `get.sh`, a POSIX `sh` bootstrapper for `curl -fsSL ... | sh` installs
  with client detection, `/dev/tty` prompts when piped, non-interactive flags
  (`--clients`, `--activate-memory`, `--no-activate-memory`, `--yes`, `--dry-run`),
  explicit `recall on` client activation, and non-Git-dependent verification.
- Extend `install.sh --environment` to accept comma-separated client lists
  (`claude,codex,opencode`) while keeping `memory` dormant by default.
- Redesign `README.md` and `docs/pa2s.md` around one-line install and agent-native
  handoffs, add pop-editorial SVG visuals (`docs/assets/pa2s-hero.svg`,
  `docs/assets/pa2s-flow.svg`), and split platform capability tracking into
  `docs/platforms.md`.

## v9.14.0 — 2026-12-14

- Add `ai-update-features` for incremental customer feature catalogs from
  local repositories and a platform register covering shared skill discovery.

## v9.13.1 — 2026-12-12

- Recover Codex hand-offs written before the final answer, including in
  previously indexed sessions.

## v9.13.0 — 2026-12-11

- `install.sh`'s closing summary now reports the memory hook refresh truthfully: it says
  "refreshed this run" only after a refresh genuinely ran and succeeded, says the refresh would
  happen on `--dry-run`, and says it did NOT happen when the refresh itself failed, instead of
  claiming success unconditionally in all three cases.
- `recall resume` accepts a session id — exact, or an unambiguous prefix of at least 8
  characters, matched across every client of the project — as well as a name; an ambiguous
  prefix lists the matches and exits nonzero. `/ai-new`/`$ai-new` now tells the operator to run
  `/ai-resume <ID>`/`$ai-resume <ID>` with the session's own id filled in (Claude Code, Codex);
  OpenCode, which cannot learn its own id, still says to run it bare.
- `--project PATH` resolves to its repository's own root (a linked worktree's main worktree, a
  subdirectory's own repository), the same way running with no `--project` already does, instead
  of taking `PATH` literally and creating a separate, empty store for it. Hit by `doc-check.py
  --startup` inside a linked worktree and by the OpenCode plugin, which always passes
  `--project`.
- `recall show` prints a readable line and the message text instead of a Python `dict`'s own
  `repr()`; a bare `recall` with nothing at all now exits 2 (usage error) as documented, instead
  of 1; `recall session` on an unknown id says so instead of printing nothing; `--context -1` is
  refused instead of silently accepted.
- An OpenCode database whose own `session_v2` table has been renamed or dropped (an upstream
  format drift) now becomes one finding for OpenCode's own share of the import, instead of an
  uncaught error that aborted `recall import`/every search for every client, Claude Code and
  Codex included.
- The startup `memory` member excludes the asking session's own open message and its own closing
  exchange (where the client exposes its session id), and, when it has anything to show, opens
  with one line naming it a record of earlier sessions rather than an instruction to act on.

## v9.12.0 — 2026-12-10

- Two commands, shipped ahead of the automatic continuity text: `/ai-new` (a Claude Code and
  OpenCode command, `$ai-new` skill on Codex) writes the running session's own checkpoint right
  now, in the request's exact delimited format, then tells the operator in one line to clear or
  start a new session and resume there. `recall resume [NAME]` (and the matching `/ai-resume`
  command, `$ai-resume` skill on Codex) finds the project's most recent other session — on
  Claude Code, preferring one it can tell has stopped over one still running, by matching a
  live pid's own start time against the one its per-process file recorded, so a pid the kernel
  has since reused for an unrelated process is never mistaken for that session — or, given a
  name (one or more words), the session the operator renamed to that; prints its own name
  whenever it has one, its hand-off when it has a valid one, plus its operator messages and
  closing exchange either way; lists up to four further recent sessions each named by client,
  name, last activity and `Next` (cut to 200 bytes with a visible mark when longer); and tells
  the model, in its own first line, which session it continued. Neither needs a session id.
  Confirmed with a real model on Claude Code and Codex, a disposable project, isolated homes;
  Codex's model complies with the delimited-block request through this explicit, skill-invoked
  path, unlike its documented non-compliance with the automatic `Stop`-hook one. OpenCode's own
  `/ai-new`/`/ai-resume` install the same way but are UNVERIFIED with a real model.
- A checkpoint's own validity is a shared rule, applied at read time wherever a checkpoint is
  consulted (the re-arming baseline, the after-compaction text, `recall resume`, `recall
  status`'s own count and `--audit`): every field must carry real text — not empty, not a bare
  placeholder such as "..." or "tbd", and not the request's own field description quoted back.
  "None" and "n/a" are real answers, not placeholders, in any case and with or without a
  trailing period. A field written as a bare heading with its real content in indented
  sub-bullets underneath still counts as filled in. A session that quotes the request's own
  template leaves a stored row (nothing is ever deleted) but is never read back as a hand-off.
- `recall status` reads Codex's own hook-trust state from its `config.toml`, read-only, locating
  the kit's own hook by its command rather than assuming a fixed position (a foreign Codex hook
  the kit itself also registers, such as the scope guard's, can sit before it): the "trust the
  kit's hook definitions" reminder clears once every registered event has a trust entry there,
  replaced by a note that the match itself is not verified, and a trusted event Codex itself has
  disabled is named.
- Claude Code's own rename (`custom-title`) reaches the store, so `recall resume NAME` can find
  a session by the operator's own name for it. `sessions` gains this `name` column in place, at
  the same store layout version, so an older installed copy of the memory package keeps opening
  the same store.

## v9.11.0 — 2026-12-10

- The `memory` feature's startup orientation gains a health advisory: a recent hook-log failure,
  a client whose own per-client activation record says it is on while its current registration
  is not fully present, or a session file the readers lost most or all of, each becomes one
  plain sentence naming `recall status` in `doc-check.py --startup`'s own `advisories.memory`,
  silent when none applies and detailed, with its exact rules and limits, in `docs/memory.md`.
  `recall status` also reports the hook log's own recent-failure count alongside its existing
  fields.
- A registered hook always exits 0, so a missing, unreadable or outdated entry point can never
  make a client treat a turn as unfinished; a due checkpoint's own blocking JSON still reaches
  the client unchanged, and every hook carries an explicit timeout (15 seconds, 1 second for
  `SessionEnd`) so a wedged call is killed rather than left to hang. An install or an update
  refreshes an already-registered client's hook command and timeout in place, in the execute
  phase, once the operator confirms; a declined install changes nothing, and a failure to
  refresh is one warning line naming `recall on <client>` as the manual fallback, never an
  abort of the rest of the install. The refresh touches only the events that client already
  has, never the full set a fresh `recall on` would derive, so an unrelated install never
  silently drops an operator's own opted-in `PostToolUse` hook; on Codex, either path changes
  the hashed hook definition, so the operator must trust it again there.
- `recall status` reports a registered hook as not enabled when its own command or timeout is
  an older form than this version would write, naming the exact fix, rather than showing it as
  healthy merely because the kit's own prefix is present.
- An unreadable or malformed session file becomes one finding, caught at that file's own
  boundary, rather than aborting the whole project's import; the import continues with the
  next file.
- A lone UTF-16 surrogate escape in stored text (what a client's own JSON encoder emits for a
  cut UTF-16 pair) is replaced with the Unicode replacement character before the write, so the
  words around it stay searchable instead of the write failing outright.
- `import --rebuild` trusts its own fresh pass completely for a session only when every one of
  its known files was actually read this round (a Codex session can span several rollout files
  chained under one id). A session whose own working directory was a linked worktree later
  removed is read and re-derived this same way, not restored: its file is still there and still
  read; the catalog's own recorded belonging attributes it to the project once a live
  resolution of the now-gone directory can no longer decide on its own. The moment a session's
  own file is simply gone — nothing left to read at all — the store's previous copy of that
  session (every message, turn, compaction and checkpoint) survives instead, a stale row of a
  still-readable segment included, until the file is readable again or `recall forget` clears
  it outright. A catalog now separately tracks, per file, whether a session's own working directory was ever
  confirmed to belong to the project, backfilled for a row an earlier version of the kit
  already wrote so an existing installation gains this too, never confused with a session that
  merely touched one of the project's files or one whose read was cut short. A rollout Codex
  compresses (`X.jsonl` to `X.jsonl.zst`) counts as the same file as its plain predecessor,
  carrying that belonging evidence into the compressed file's own row, rather than as a new,
  unrelated one. A session the fresh pass finds has genuinely moved to a different,
  still-existing project keeps none of this. Two `--rebuild` runs of the same project started
  at once take an exclusive lock around dropping and recreating the tables, so the second
  blocks cleanly instead of racing the first's own drop.
- A session started in a parent repository whose first read is cut short by the time budget is
  marked resumable rather than permanently unrelated to a child project it later touches.

## v9.10.0 — 2026-12-09

- The Codex reader gives a message that carries no id, as rollouts of older
  clients do, a stable derived id; before, the first such message stopped the
  project's import.
- Add the checkpoint to the `memory` feature: when a live session's context passes half of its
  client's own compaction point, Claude Code and Codex ask it once, at a turn boundary or (Claude
  Code, opt-in) inside a turn after a tool call, for its own hand-off in the router's fixed
  format; the OpenCode plugin asks through its existing `context` hook, reading the model's real
  configured context limit. The hand-off is extracted from the turn's own answer and recorded,
  never into a tracked file; it is never requested twice for the same crossing. `recall status`
  reports the resolved threshold per client and any request still unanswered; `recall status
  --audit` lists a compaction with no checkpoint since the previous one.
  `MRCALL_KIT_SESSION_MEMORY_CHECKPOINT=off` (its own dedicated variable, never the model
  router's own `MRCALL_KIT_SESSION_MEMORY`) or `MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS`
  override the default per machine. Claude Code's own default window (200,000 tokens) is derived
  read-only from the real automatic compactions this machine's own stores hold; real sessions
  confirm Claude Code complies with the request, including re-arming correctly across two real
  automatic compactions in one session. Codex's own checkpoint request is opt-in and off by
  default (`MRCALL_KIT_SESSION_MEMORY_CODEX_CHECKPOINT=on`): the retained real trials recorded
  zero compliance, a recorded client limitation rather than a missed activation; Codex's own
  import, search and after-compaction delivery are unaffected and confirmed working, including
  on 0.175.0. Claude Code's mid-turn (`PostToolUse`) request is also opt-in and off by default
  (`MRCALL_KIT_SESSION_MEMORY_CLAUDE_POSTTOOLUSE_CHECKPOINT=on`): two real trials found the real
  API refusing the turn outright instead of answering; `recall on claude` registers the hook
  itself only when that same opt-in is already on, so a default installation pays nothing per
  tool call. A non-interactive Claude Code run (`claude -p`/`--print`) gets no checkpoint request
  either, regardless of the threshold, unless
  `MRCALL_KIT_SESSION_MEMORY_CLAUDE_HEADLESS_CHECKPOINT=on` is set, so a headless script's
  printed output no longer changes from the model's ordinary answer to the hand-off block; an
  interactive terminal session is unaffected. OpenCode's own `context` hook, which already waits
  on a `python3` subprocess before every model request, is now bounded at 5 seconds
  (`opencode/plugins/memory.ts`'s own `RUN_TIMEOUT_MS`) so a stuck process cannot hang a turn.
  Claude Code's and OpenCode's hooks are already active on the maintainer's machine, so this is
  not dormant by default once installed. See [`docs/memory.md`](docs/memory.md), "The
  checkpoint".

## v9.9.0 — 2026-12-09

- The import that precedes the startup text has 1.5 seconds instead of 0.3,
  so it completes for all three clients on a long history instead of stopping
  inside the first one.
- `recall session` and `recall open` print a readable time instead of a raw
  number of seconds.
- `recall on`, `off` and `status` find Codex's hooks file under `CODEX_HOME`
  when that variable is set, as the client does.
- `check_dead_links` now reports a link whose target is outside every Git
  repository, or whose repository both ignores it and does not track it —
  existing on disk is no longer enough for either case, so a stray gitignored
  file no longer passes in the one checkout that happens to hold it. An
  ordinary untracked-but-not-ignored target, such as a new brief or plan a
  session links before its first `git add`, keeps passing. The owning
  repository is found by walking upward from the target's own path, so a
  target inside a nested gitignored sub-repo is judged against that
  sub-repo's own ignore rules, in one batched `git check-ignore` call per
  repository; a checked repository with no `.git` at all keeps the original
  existence-only check. `docs/briefs/2026-11-13-supervision-completion-
  failure.md`'s fourteen links into the maintainer's home directory are now
  plain paths instead of Markdown links the gate would otherwise have to
  follow. The target's parent directory is resolved (`..` collapsed,
  symlinks followed) before that upward walk and before `git check-ignore`
  runs, but the target's own final component never is, and a `check-ignore`
  call that itself fails (for example on a pathspec outside the repository)
  is now reported, not read as "nothing ignored" — a relative link that
  climbed out of its own repository through `..` used to walk the wrong
  lexical parent chain and pass silently even though the identical absolute
  link to the same file was already reported. Leaving the final component
  unresolved means a link to a tracked symlink is judged by that symlink
  entry's own tracked status, not by fully following it to wherever it
  happens to resolve on this machine today; a fresh clone gets the same
  tracked symlink entry regardless.
- Codex supervision's `_scan_workers` now lists a worker's rollout under both
  its live `rollout-*.jsonl` name and its compressed, rotated `rollout-*.jsonl.zst`
  one, and reads either through the local `zstd` decompress `shared/memory/
  codex_reader.py` already uses, so a worker first looked for after its
  rollout was compressed is still found and still contributes its usage to the
  task's spend.
- OpenCode scope guard and verification-warnings now load on OpenCode 2
  (confirmed against the installed 2.5.0 client): both plugins export the
  default `{id, setup}` definition the engine requires, instead of the named
  export it refused
  ([known issue](docs/known-issues-and-solutions.md#opencode-2-refuses-a-plugin-that-has-no-default-definition)).
  A native probe found that OpenCode 2 gives a `setup` plugin a point before a
  file mutation through `ctx.tool.hook("execute.before", handler)`, and that
  throwing from it blocks the mutation; the ported scope guard uses it, and
  the same probe found the real `write` and `edit` tools name their target
  `path`, not `filePath` as the bridge previously assumed (confirmed for each
  tool separately). `status` for both features now says plainly, in its own
  printed output, that it reports what the kit registered, not what the
  client loaded, since no check outside the client can tell the two apart.
  `tests/opencode_plugins_native.py` is a new native trial that loads all
  three standalone OpenCode plugins in the installed client and fails on a
  `failed to load plugin` log line, and drives a real denied write through the
  ported scope guard. Verification-warnings loads too but still delivers no
  visible notification there: an isolated probe of the real `ctx` a `setup`
  plugin receives found no `ui`, `tui`, or `client` key at all, and an
  `event` key whose only method is `subscribe`, never `publish` — so this
  plugin kind has no way to raise the client's `tui.toast.show` notice and no
  other channel reaches the interactive session either. The migrate-from-cc
  skill and `/migrate-check` now check the installed OpenCode version before
  reporting Claude Code hooks as handled: on OpenCode 2, a plugin shaped like
  the third-party `opencode-claude-hooks` is refused the same way (reconfirmed
  against 2.5.0; the package itself is not installed locally) and hooks are
  reported as not portable instead.

## v9.8.0 — 2026-12-08

- Add the dormant `memory` feature: a private, per-machine record of every
  session a maintainer runs against a project in Claude Code, Codex and
  OpenCode, searched with one `recall` command across clients. `recall on`
  registers the hooks of Claude Code and the plugin of OpenCode, and Codex's
  hooks only when Codex is named, without touching a foreign registration or a
  client's own trust state; `recall off` reverses it, and uninstall leaves the
  store until `recall forget`. `doc-check.py --startup
  --json` gains a bounded `memory` member when a store exists; a slow or
  failing `recall` becomes an advisory and never fails the gate. See
  [`docs/memory.md`](docs/memory.md).

## v9.7.0 — 2026-11-25

- `doc-end` releases at every passing closure whose `Unreleased` section is not empty;
  a release no longer needs separate authorization. An operator who withholds the
  release in the current task skips it.
- Instructions: agents ask the operator only for what only the operator holds — a
  credential, a payment, or a choice the operator explicitly reserved. The managed
  `AGENTS.md` block, the reviewer and OpenCode roles, the Codex global block and the
  docs use this one rule, so `BLOCKED` now means the same thing. The OpenCode build
  role commits finished work.
- `av`: a bare invocation resumes the session's open work instead of stopping. Only
  what only the CTO holds, or damage that cannot be undone, goes back to the CTO, and
  the stance survives a context compaction. The completion block that Codex loads says
  the same about a request to finish.
- Supervision: Python now observes the sessions and keeps the clock. An assessment is
  dispatched only when an observation calls for judgment. For each target that owns
  an open acceptance item and is not working, it ends with an intervention, a wait,
  a park or a conclusion.
- Supervision: a task carries the operator's limits as cited data, a required spend
  limit measured from the sessions' own token counters, acceptance items with owners
  and an operator session. A limit reached parks an active task; a spend ceiling
  also interrupts the targets' running turns. A parked task is not checked against
  its limits, so its lead meets no ceiling.
- Supervision: every kit message is recorded in one account ledger and rendered in
  labeled parts that quote the operator verbatim. A park for an ask-first action, an
  operator restriction, an operator input or the closure bounds is read a second time
  in a fresh context; a park then waits as one question in the operator session. The
  token reminder is a labeled part of every message to an entrusted session; the
  question for the operator carries none.
- Supervision: state roots created by earlier versions stay readable and stoppable and
  are not migrated; new supervision uses a new state root.
- Supervision: Claude Code sessions are observed like Codex ones, so a Claude binding
  runs completion tasks. The live state comes from the session registry; queue, turns,
  messages and token counters come from the session's own history. The adapter is gated
  on the client's peer protocol instead of one client version. At a spend ceiling a
  Claude lead receives a stop message that ends its turn at the next tool boundary. A
  spend limit as a share of the allowance window is refused where no session reports one.
  `session-read` returns a Claude session's history in bounded pages, and the cron entry
  sets `CLAUDE_CONFIG_DIR` only when the account does.
- Supervision: the targets of an observation task receive nothing at a limit, and the
  configured default spend limit applies to completion tasks only.
- `doc-compat.py` reads instruction and configuration files through symlinks, as the
  clients do, and records each location with a digest of the bytes read there. One `AGENTS.md`
  linked into every client no longer makes a compatibility report refuse.

## v9.6.0 — 2026-10-27

- Add dormant persistent supervision for Codex and Claude Code: minute cron,
  scoped tasks and memory, root-session interventions and read-only harness inspection.
  Installation and removal preserve foreign jobs, task history and operator settings.
- Leave check counts uncapped unless explicitly limited. Health checkpoints do not
  terminate work; preserve failures and reconcile uncertain delivery without duplicates.
  Concurrent late observations cannot overwrite a completed assessment.
- Verify native Claude transport on Linux Claude Code 2.1.296 using a local model
  fixture. Other Claude versions, interactive approval holds and reliable supervisory
  judgment remain unverified; Codex's measured limits remain documented separately.
- Add the shared test-prune skill for Claude, Codex and OpenCode, retaining pruning
  decisions and functional-risk coverage in repository memory.
- Make cached automatic-av command hooks return an empty result immediately,
  without reading stdin, invoking selectors, writing state or reporting errors.

## v9.5.2 — 2026-10-25

- Stop activating automatic av during doc-harness installation. Remove owned
  registrations on selected runtimes, preserve manual av and unrelated hooks,
  and stop installing the automatic-av OpenCode bundle and npm dependencies.

## v9.5.1 — 2026-10-24

- Exempt answers of at most 300 Unicode code points from automatic av and its
  classifier on Codex, Claude Code and OpenCode 2. Preserve manual av and semantic
  selection above the boundary; cancel obsolete pending selection on short drafts.

## v9.5.0 — 2026-10-23

- Automatically select analysis/result reports semantically and apply canonical
  av in the original Codex, Claude Code or OpenCode 2 session. Retire the runtime
  completion self-certificate while preserving repository evidence checks.
- Codex/Claude real-model positive and negative cases pass. OpenCode native
  fixtures pass, but its configured verification provider refuses real selection;
  the operator accepts this limitation for release. Selection costs, native
  trust/reload and visible-draft continuation limits remain documented.
- Add terminal unsuccessful `failed` execution-plan status to validation,
  startup reporting and all documentation workflows.

## v9.4.1 — 2026-10-21

### Fixed

- Completion hooks admit unarmed Stop callbacks before validating the final
  answer, preventing `missing final answer` failures on answerless turns.
  Explicit delivery and checked-exec validation remain strict.

## v9.4.0 — 2026-10-20

- Restrict mandatory Codex completion review to explicit current-turn task
  delivery (`bind --delivery`) or checked exec. Ordinary questions, clarifications
  and status answers no longer trigger review or a second response. Tracking an
  open task does not declare delivery; undeclared work remains instruction-only.

- Register Codex native completion hooks with doc-harness. Declared delivery and checked exec require
  a fresh session/turn/answer-bound model review, refuses repeated omission and
  reports a bounded failure. Explicit harness binding runs the existing gate.
- Add strict exec status from a matching terminal audit; missing or untrusted
  hooks cannot silently count as accepted completion. Preserve foreign hooks and
  native trust ownership. Seven zero-inference real-client cases cover accepted
  and refused paths; semantic truth and operator trust remain separate limits.

## v9.3.1 — 2026-10-18

- Resolve filesystem skills from their declared catalog paths; repository-local
  harness overrides require an individual present entry. An unrelated CS-workflow
  symlink no longer implies a local documentation skill.
- Install read-only `skill-path.py` with every managed-template delivery route.
  Missing or unreadable sources produce a nonzero diagnostic without partial
  content. Nine deterministic CLI/install cases cover fallback, local precedence,
  source refusal, ownership and uninstall; model compliance remains unverified.

## v9.3.0 — 2026-10-18

- Fresh Codex leads and generated kit agents check whether the whole authorized
  assignment is complete before yielding. Useful feasible work continues within
  scope and resource limits; questions, briefs, reviews, pauses and genuine
  authorization or external blockers keep their explicit stopping boundaries.
- The lead instruction is composed into Codex's global kit block; generated
  OpenCode leads and kit workers receive the same bounded decision. Ordinary
  Claude leads remain outside this route. Codex requires installer refresh and
  fresh sessions; source-linked assets reflect checkout changes.
- Installer help describes all nine offered features consistently; its coverage
  check derives feature names from the actual option list rather than a fixed
  whitelist.
- Migration workflow states the dated brief/plan naming explicitly. Regression
  checks match current refusal paths while preserving target-byte and transaction
  nonmutation checks.
- Verification: isolated install/generation checks and nine native Codex CLI cases
  pass, including repair after a failed real check and legitimate stops. These
  samples do not establish a causal improvement rate, long-session reliability,
  interactive behavior, real compaction or native other-runtime adherence.


- Optional verification warnings reuse required command receipts and explicit
  session/task bindings; they report missing or stale evidence without denying
  a tool or blocking a session. Scope guard is accepted with its measured limits;
  mandatory migration prerequisites are superseded by the shipped upgrade UX.

## v9.2.0 — 2026-10-08

- Customized CLAUDE upgrades request concrete preservation/adoption consent
  instead of ending as refused. Explicit hash-bound adoption retains original
  instruction bytes/mode in the transaction and rejects stale authorization.

- Documentation upgrades no longer require native compatibility reports or an
  escape flag. Supplied reports remain strictly validated; ordinary upgrades
  record compatibility as not evaluated. The workflow resolves routine local
  documentation defects within upgrade scope. Staging references application
  and child-repository trees instead of copying their contents.

- Verification: seven focused CLI scenarios passed on the installed helper
  and release checkout, including exact rollback and consent boundaries. Native
  client compatibility and broad regression suites are explicitly deferred.

## v9.1.0 — 2026-10-07

- Migration supports explicit operator deferral through `--allow-unverified`,
  retaining ownership checks, staged mechanical validation and exact rollback.
  Codex 0.160.1 and OpenCode 1.18.34 version identities are accepted; fresh
  native compatibility verification remains pending.
- Added the bounded OpenCode compatibility collector/report CLI and explicit
  stop instructions for downstream agents encountering missing prerequisites.
- Release accepts explicit `--skip-tests` for operator-authorized test deferral;
  other release checks remain enforced. This release defers regression and
  native testing at the operator's request.

- The kit repository now mechanically enforces the protocol/release
  invariant: the gate refuses `main` — and every branch of the checkout the
  installed `doc-check.py` resolves into — when `HARNESS_VERSION` differs
  from the newest release tag's major, downgrading to an advisory while a
  release is in flight (a `## vN.x.y` changelog section with no tag yet).
  `doc-end` Phase 5 gains the matching lifecycle: a fast-forward-only merge
  entry for protocol releases, a retry exit for a retained untagged version
  section, and a major-release recovery that keeps the section as the
  pending-release marker.
- The `plan` (architect) and `reviewer` role prompts now treat truncation as
  evidence loss: read artifacts whole, scan tool results for truncation
  markers (`truncat`, `[:int]`, `[... N more lines]`, capped-output notices)
  and fetch the remainder, and use partial content only with the operator's
  explicit approval. Regenerated the Claude Code, Codex, and OpenCode agents.

## v9.0.0 — 2026-10-06

- Harness v9 consolidates repository delivery instructions into one managed
  AGENTS.md block. Explicit migration preserves project content, verifies
  compatibility evidence, recognizes exact legacy templates, and supports
  rollback; customized CLAUDE files stop migration.
- Ordinary requests now select documentation entry and closure by task scope.
  Compact startup output preserves findings without loading unrelated histories;
  read-only and artifact-only requests stay limited.
- Completion checks bind real commands and review references to task/worktree
  content, reject stale evidence, recover pending obligations, and finalize only
  reviewed baseline/status metadata. Task locks prevent concurrent lost updates.
  These checks do not force a host to invoke them or authenticate model judgment.
- Installed workflows, generated roles, and copy/symlink ownership checks use
  the v9 contract. Release requires explicit task authorization. Runtime support,
  measured startup costs, and bypasses are recorded separately from source tests.

## v8.2.0 — 2026-10-01

- `shared/scripts/release.sh`: the one way to cut a release. It runs every
  precondition (version shape and major, tag absence, changelog section,
  clean tracked tree, `main` at the remote, gate, shell and Python suites),
  reports each as `PASS` or `FAIL`, and only then tags, pushes and publishes.
  `--dry-run` prints the commands instead of running them.
- `tests/test_codex_roles_install.sh` passes `all` to `ai-help.sh`, so it
  asserts the Codex rows from whichever runtime runs the suite.
- `doc-end` Phase 5: the session that ends the work cuts the release when the
  profile names a `release` command and `Unreleased` is not empty. The gate
  accepts the optional `release` profile key.

## v8.1.0 — 2026-09-29

Commit de232a0. Formerly tagged `v0.2.0`.

## Added

- Native Codex custom `reviewer`, `verify`, `execute`, and `plan` agents, generated from the shared role definitions and installed as loadable TOML profiles.
- A Codex global instruction block that routes reviewed delivery through those agents in repositories using the documentation harness.
- The shipped six-rule `sc` re-read checklist in every generated Claude Code, OpenCode, and Codex agent profile. Existing report formats and reviewer verdict placement remain authoritative.

## Improved

- Codex installation protects operator-owned profiles and edits across `skip`, `backup`, repeat install, and uninstall flows.
- `/ai-help` lists installed Codex agents; `/ai-budget` explains that Codex agents inherit the session model.
- Model resolution excludes Codex's inherited-model profiles from Claude Code and OpenCode budget selection.
- Documentation and delivery checks reflect the measured runtime behavior.

## Verification

The shell and Python test suites, generator check, documentation gate, and real Codex/OpenCode agent probes passed. Claude Code agent runtime behavior remains unverified because the client hit its weekly HTTP 429 usage limit; its generated and installed instructions were checked.


## v8.0.0 — 2026-09-28

Commit 657d506. Formerly tagged `v0.1.0`.

First tagged release of MrCall AI-Kit, a reusable configuration for Claude Code, Codex, and OpenCode.

## Included

- Documentation workflows (`doc-create`, `doc-start`, `doc-end`) with a mechanical repository gate and reviewed delivery roles.
- Shared agent roles with budget-based model selection, plus Claude Code routing and OpenCode orchestration.
- An opt-in re-read feature: `/sc` on Claude Code and OpenCode, `$sc` on Codex. Claude Code uses a Stop hook for eligible answers. OpenCode and Codex ask the answering model to apply the installed checklist in the current turn.
- Installer, uninstaller, help, tutorial, and documentation-check repairs for the shipped workflows.

## Verification and limits

The release commit passed 15 shell test scripts, 47 repository Python tests, 87 shared-script Python tests, the generated-agent check, and the documentation gate. OpenCode and Codex re-read entry points were exercised in isolated real clients; the operator also reported that `$sc` works in their installed Codex session. Claude Code's existing Stop hook passed its local checks, but this port did not receive a repeat live Claude Code test.

OpenCode and Codex have no pre-delivery interception or always-on re-read mode. Claude Code skips the re-read pass for answers shorter than 500 characters by default. See `docs/reread-guard.md` for the runtime evidence and boundaries.
