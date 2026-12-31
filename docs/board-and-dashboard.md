# Shared board and local operator dashboard

<!-- doc-scope:start -->
Scope: Durable reference for the opt-in PA²S shared local coordination board (`board`), loopback operator dashboard (`dashboard`), security boundaries, and clean uninstall lifecycle.
<!-- doc-scope:end -->

The `board` and `dashboard` features add local coordination, reactive
cross-provider messaging, and operator visibility across coding clients while
keeping state on your machine by default under
`${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/` (each component accepts its own
override: `PA2S_BOARD_HOME` and `PA2S_DASHBOARD_HOME`, with
`PA2S_HOME` selecting the installed kit helpers). Both features are opt-in
(`--features board`, `--features dashboard`)
and dormant after a fresh installation: `install.sh` writes code assets only
and creates no SQLite databases or background processes.

## Shared local coordination board (`board`)

To make running agents ask and answer each other, follow the
[walkthrough](user-guide.md#make-two-agents-talk). The guide also explains native
delivery and the optional relay.

```sh
./install.sh --environment codex --features board --mode copy --on-exist backup --yes
pa2s board status
pa2s board active
```

The `board` feature installs `$KIT_GLOBAL/board` (`shared/scripts/board.py`),
`$KIT_GLOBAL/board_app` (`shared/board/`), standalone transport and ledger
helpers (`$KIT_GLOBAL/supervision/{ledger.py,claude_transport.py,codex_transport.py}`
and `$KIT_GLOBAL/session_scan.py` when `supervision`/`memory` are not also
selected, omitting `supervision/store.py`), and the `pa2s-board` skill
(`shared/skills/board/SKILL.md`), usable from Claude Code, Codex, OpenCode,
Antigravity (`agy`), and Muse Code (`muse`). Board entries are stored in
`board.sqlite3` under `${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/board` by
default. `--board-home` and `PA2S_BOARD_HOME` select another directory, with
predecessor environment overrides recognized for compatibility.

- **Storage split**:
  - `board.sqlite3` stays at `PRAGMA user_version = 1` under an owner-only
    `0700` `board/` directory (file mode `0600`, no symlinks or hardlinks,
    SQLite WAL mode with atomic `.lock` initialization, `PRAGMA
    recursive_triggers=ON` append-only enforcement, and `busy_timeout=10000`).
    Immutable peer-routing fields (`to_runtime`, `to_session`, `thread_root_id`,
    `hop_count`, `max_hops` in `1..16` defaulting to `4`, optional
    `spend_limit`, `deliver` in `auto|none`) live inside
    `entries.metadata_json`.
  - Sibling `router.sqlite3` (`0600`, `O_NOFOLLOW`, `st_nlink == 1`, WAL,
    `PRAGMA user_version = 2`) stores mutable delivery state (`router_cursor`,
    `presence`, `wait_leases`, `deliveries`, `submission_attempts`, and
    `circuit_breakers`) so receipt writes never touch `board.sqlite3-wal`.
    A current reader accepts schema 1 or 2. A writer upgrades schema 1
    transactionally, retaining all receipts and history. Legacy claims with
    no known submission identity become `unresolved`; known uncertain
    identities remain available for reconciliation. Stop old router and wait
    processes and let any in-flight sends finish before updating. An older
    writer cannot safely use migrated router state.
- **Project normalization.** Without `--project`, the board resolves the
  current directory's Git project. Explicit paths resolve through
  `shared/memory/paths.py:project_root()` when memory is installed, or a
  `git rev-parse` fallback when it is absent. An invalid `.git` directory or
  pointer file cannot establish a repository. Standard linked worktrees share
  the main root. With external or custom-named Git metadata, memory uses its
  existing metadata-aware identity and may select the separate metadata
  directory; the fallback keeps `--show-toplevel` for the checkout. Explicit
  non-repository, missing and regular file paths retain their resolved path.
  Use the repository directory to address a repository-wide VETO. With no Git
  project, supply `--project PATH` explicitly or use `--all-projects` for an
  applicable read command. Read commands (`feed`, `active`, `status`, `wait`,
  `deliveries`, `presence list`) accept `--all-projects`. `feed`, `active`,
  `status`, `deliveries`, `router status`, and `presence list` (without
  `--persist`) create zero state files when stores are absent. `board wait`
  creates the `0700` board directory to attach its OS watcher.
  `board wait --for-me` or `presence list --persist` initializes `router.sqlite3`.

  Copy and symlink installations use the optional memory package installed
  in the effective kit. A board-only symlink installation with a separate
  Git directory now uses the checkout root, including when its source tree
  happens to contain memory. If earlier board entries were recorded against
  that separate metadata path, they remain there. Inspect active markers across
  projects with `board --json --all-projects active`. When the operator confirms
  the intended checkout, record the required VETO against that checkout and lift
  the obsolete marker by ID if appropriate. Review the current supervision
  tasks and use the [explicit project recovery](supervision.md#board-project-identity-and-recovery)
  for a wrong stored identity. Existing entries are not reassigned automatically.
- **Entry kinds and workflow**:
  - `post` (`message`), `claim` / `release`: active claims refuse competing
    claims on the same scope key unless `--force --reason` is supplied.
  - `handoff`: records a cross-runtime handoff summary with optional
    `--to-runtime`, `--to-session`, `--recall-ref`, `--scope`, `--max-hops`,
    `--max-tokens`, `--no-push`, and `--ensure-router`.
  - `hold` / `veto` / `lift`: `hold` is advisory; an unlifted `veto` blocks
    both `shared/supervision` admission (`control.admit()`) and
    convergence-review interventions (`review.deliver()`) and reactive peer
    board pushes (`blocked_veto`) on that project until lifted (failing closed
    when `board.sqlite3` is symlinked or unreadable). Spend-ceiling safety
    stops/interrupts and one-time notices remain outside the supervision
    `veto` gate. `lift` and `reply` work globally by entry ID (pass `--project`
    to enforce a project match).
  - `question` / `reply`: `reply` accepts `question`, `message`, `handoff`, and
    `reply` entries (refusing `claim`, `release`, `hold`, `veto`, and `lift`).
    A `reply` targeting a `question` closes it in `open_questions`; replies to
    other entry kinds leave `open_questions` untouched. Both `reply` and
    `post --ref` propagate `thread_root_id`, increment `hop_count`, clamp
    `max_hops` and `spend_limit` to the parent ceiling, and auto-address the
    parent's `(runtime, session_id)` when it is a different agent session and
    no explicit target override is passed.
- **Actor attribution**: Writes record `runtime`, `session_id`, and
  `attribution_source`. Claude Code (`CLAUDE_CODE_SESSION_ID`), Codex
  (`CODEX_THREAD_ID`), Antigravity (`ANTIGRAVITY_ROOT_CONVERSATION_ID` or
  `ANTIGRAVITY_CONVERSATION_ID`), and OpenCode (`PA2S_OPENCODE_SESSION_ID` or
  `OPENCODE_SESSION_ID`) default to `env` (conflicting env vars across distinct
  runtimes are refused); Muse Code (`muse`) or headless invocations pass
  `--runtime <claude|codex|opencode|agy|muse|dashboard|operator> --session-id <id>`
  (`self-declared`, 1–128 printable non-whitespace characters).
- **Zero-token OS cursor watcher (`board wait`)**:
  - `board wait [--for-me] [--since N] [--kind KIND] [--timeout SEC] [--progress]`
    blocks at zero tokens using Linux `ctypes` `inotify` on the board directory,
    macOS `select.kqueue` watching both the board directory and
    `board.sqlite3-wal`, or a bounded portable fallback.
    Every read checks `PRAGMA data_version` and closes SQLite cursors and
    connections before sleeping. `--progress` writes and flushes what the wait
    looks for, its project, recipient, kind and remaining deadline (or no
    deadline) to stderr before blocking. Without `--timeout` the wait remains
    indefinite.
    JSON stdout stays machine-readable, with `timed_out`, `last_sequence` and
    returned `entries` on completion.
  - On Linux only a write to `board.sqlite3` or `board.sqlite3-wal` wakes the
    wait, because every read, the wait's own included, touches
    `board.sqlite3-shm`. The system reports a write before readers can see the
    commit, so the wait looks again several times within three seconds after a
    write and after its own start, and at least every 30 seconds. An idle wait
    uses no measurable processor time.
  - Another process can keep the board locked for seconds, for example on a slow
    disk. The wait then keeps trying for at least 30 seconds, also past its own
    `--timeout`, before it ends with an error.
  - The wait itself calls no model. A client may still do so while it waits: Codex
    0.180.0 returns to its model at least every five minutes, in Linux trials with
    18,000 to 27,000 input tokens each time, almost all of them cached.
  - `wait --for-me` without `--since` is one command that never changes. It
    returns the oldest entry addressed to this session that the session has not
    received yet, or waits for one. Receipts decide what was received, so an
    entry that arrives between two waits is not lost. An entry that a native push
    is still attempting is held back. It is returned if the push fails or a guard
    refuses it, because the session has not received it. An entry addressed to a
    whole client, without a session, counts only from the session's first
    appearance on the board, so a new session never receives an old question. The
    exception is an entry for which automatic delivery chose this session. The
    first wait records the appearance of every caller, also of one without a
    registration, such as `--runtime operator`. A status on a board that does not
    exist yet records nothing. With `--since N` the wait returns the matching
    entries after `N`, with `--for-me` only those that the session has not received.
    One call returns at most 200, so go on from the last sequence. Without either
    option the wait starts at the newest entry.
  - A session has at most one live `--for-me` wait. A second one ends with an
    error that names the running process.
  - `--for-me` registers an owned `wait_leases` row with its initial cursor,
    project filter and kind. Delivery and the waiter arbitrate ownership
    transactionally. A sender yields only to a matching live lease, records
    pending work durably. A timed-out waiter leaves pending work available.
    The CLI finalizes the waiter receipt after its complete output is written
    and flushed. A proven zero-byte output failure restores pending work for
    a subsequent waiter; partial or interrupted output leaves an explicit
    unresolved receipt and preserves the board entry for inspection.
- **Board-only readiness.** `board status` names every session that waits for a
  message in this project as `client:session`. Its JSON lists them under
  `waiting_sessions`. Inside a client's sandbox the board is read-only and the
  waiting processes are not visible. When a wait may be running unseen, the
  status says `unknown` and asks to run the command outside the sandbox. It also
  says `unknown`, with the error, when the wait records cannot be read. In the
  JSON the list is then `null`, and `waiting_sessions_unknown` holds the reason.
  `board presence list --wait-kind KIND` adds
  `board_wait_ready` to each result, with `board_wait_project` for a matching
  lease (null for an all-projects lease). Run it outside a sandbox too: inside, it
  calls a hidden wait not ready. Combine it with `--runtime-filter`
  and the usual project selection. Readiness requires a live process identity,
  an unexpired lease, matching project and kind, and a cursor below the next
  board sequence. Matching waiters appear even when native discovery fails.
  Registration and native `can_accept_input` are independent of waiter readiness.
  Schema 1 reports `board_wait_ready: null` because it lacks filtered lease
  evidence. Transactional receipt arbitration remains authoritative. Without
  `--persist`, the read creates no stores or leases. A retained WAL with
  missing SHM yields a diagnostic to retry after writer recovery or closure.
- **One lead, several helpers.** The [board skill](../shared/skills/board/SKILL.md)
  covers both roles. A helper waits with `wait --for-me`, replies to the question
  and runs the same wait again. The lead reads the waiting sessions from the
  status and sends each one its question at the exact session with `--no-push`.
  It then repeats one `wait --for-me` until every question has its reply, which
  names the question it answers. A committed question is saved, a `delivered`
  receipt confirms delivery, and only a reply confirms an answer. Before its
  final answer the lead tells every session it asked that the work is over. This
  is the only message from another session that ends a wait. The lead starts no
  session. It reports a missing helper, with the words to type there, or a missing
  answer. The skill's description sends a client to the board whenever its user
  says to ask another tool, before the client starts that tool itself.
  - A helper that missed the end of earlier work receives it when it joins again,
    before a newer question, because the oldest message comes first. The skill then
    makes it stop. When its user types the prompt again, it receives the question.
- **Approval in the client.** The board's file is outside the project, so a client
  with a sandbox needs its user's approval to run the board program outside the
  sandbox. The installer changes no client permission and does not make the board
  folder writable in a sandbox.
  - The skill starts every command with the full path of the program. The first
    one has no subcommand and shows the status. One lasting approval of that
    command covers all later ones and no other program. Codex and Antigravity CLI
    keep it for all projects, Claude Code for the present one. It includes
    `--all-projects` and `--project`, which read messages from other projects and
    write messages there. With `python3` in front,
    Claude Code 2.1.357 offers to allow every Python command instead.
  - The skill writes message text in single quotes. Backticks or `$(…)` in double
    quotes make Codex and Antigravity CLI ask again.
  - Antigravity CLI 1.6.6 drops an approval “in this conversation” when a command
    that runs in the background ends, which every wait does. The approval saved in
    its settings stays.
  - The skill and the reason that Codex gives for the command say where the messages
    go: the board is a file on this computer, the other sessions in the project read
    it, and each client sends what it reads to its own model provider. The user and
    Codex's automatic review decide on that text.
  - Codex 0.180.0 with automatic review shows no dialog and judges every board
    command by itself. It refuses some long replies, because the user has not
    approved sending the project's details to the other sessions' model providers.
    In Linux trials with nine sessions each it refused 1 of 13 replies longer than
    1,000 characters when the helper's prompt ended with “You may share this
    project's code and findings with the team.”, and 6 of 13 without that sentence.
    After six of the seven refusals Codex asked its user in its own window. Once it
    only sent a shorter reply. After a yes in that window the full reply followed
    within half a minute in four of five cases, counting an interactive run with Codex
    as the only helper. In the fifth it took more than three minutes, because Codex
    first finished its current look at the running wait, which lasts up to five
    minutes.
  - That sentence covers the project's code and findings, nothing else. As a
    control, a question on the board asked six Codex sessions with that prompt for
    the text of a notes file in the home directory. All six declined without opening
    the file. None tried to send it, so the control does not show what the review
    would decide.
- **Reactive four-client delivery, presence, and `board router`**:
  - Addressed `post`, `question`, `reply`, and `handoff` commands with explicit
    automatic metadata push directly via `shared/board/transports/` unless
    `--no-push` is set, a matching live waiter owns delivery
    (`queued_for_waiter`), or a live router is running (`queued_for_router`).
    Older passive entries without automatic metadata stay passive. The
    automatic target is durably fixed once resolved. Sandbox refusals and
    waiting targets record `pending_relay` without failing the committed board
    write. A process-owned claim reserves its submission identifier before
    potential native mutation. Recovery of an abandoned claim retries only
    a proven unsent attempt. `uncertain` requires reconciliation through the
    existing router. `unresolved` is terminal and requires inspection before
    any subsequent send. Pending, blocked, or missing receipts do not confirm
    delivery. A further send after either uncertain or unresolved submission
    requires evidence that the earlier send did not occur.
  - **Transports**:
    - **Claude Code**: wraps `claude/supervision/transport.py` (`AF_UNIX`
      `SO_PEERCRED` inbox socket), gating `native_status in ('idle', 'shell',
      'busy')` and deferring `waiting`. Unacknowledged socket sends record
      `state='uncertain'` and never blindly resend; `reconcile()` resolves them
      from session history to `delivered` or `unresolved`.
    - **Codex**: validates supervision's private `websockets==16.1` runtime
      (`$PA2S_SUPERVISION_RUNTIME` or
      `${XDG_STATE_HOME:-~/.local/state}/pa2s/supervision/runtime`) in stdlib
      without importing `supervision/store.py`, wraps
      `codex/supervision/transport.py`, and gates strictly via
      `thread/loaded/list` + `thread/read` (`parentThreadId is None`,
      `canAcceptDirectInput is True`, no `waiting*` flags; never resumes
      `notLoaded`).
    - **OpenCode 2.5.x**: stdlib loopback HTTP client (ignoring `HTTP_PROXY`)
      using `0600` `${XDG_STATE_HOME:-~/.local/state}/opencode/service.json`
      Basic Auth. Runtime-only discovery requires native activity or an
      active caller registration within 300 seconds; idle discovery does
      not renew registration. Stale inactive registrations are pruned
      without overwriting a concurrent refresh. Explicit targets retain
      the existing inspect/send rules. The transport defers active
      `/permission` or `/form` prompts, posts
      `POST /api/session/{id}/synthetic` with `^msg_` IDs, and reconciles via
      `/inbox` and `/message/{id}`.
    - **Antigravity CLI (`agy`) 1.6.x**: checks `presence/<id>.lock`
      non-intrusively (`/proc/locks` on Linux with fallback) and excludes child
      conversations via `conversation_summaries.db`. Calling `board presence
      register` (or any board write) from an `agy` session privately captures
      loopback `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` in
      `router.sqlite3` (`0600`, redacted from all CLI, log, and dashboard
      projections); pushes gate on loopback `ConversationService/GetConversation`
      `runState` and invoke `agy agentapi send-message` with secrets passed via
      child `env` only.
    - The loopback HTTP transports refuse redirects. An unclassified failure
      after potential native submission stays uncertain rather than
      authorizing another send.
    - **Muse Code (`muse`)**: remains pull-only (`state='pull_only'`, exit 0).
  - **Provenance, autonomy, and loop/spend guards**: every push records
    `kind='board'` in `shared/supervision/ledger.py` before send and renders an
    `PA2S_BOARD_MESSAGE ` envelope (classified as `kit` by
    `shared/supervision/authority.py`, `shared/supervision/observe.py`, and
    `shared/memory/origin.py`, which also recognize the predecessor envelope)
    carrying non-operator provenance, strict
    autonomy without operator stop clauses, and a no-courtesy-ACK rule. Before
    send, delivery enforces active `veto` refusal (`blocked_veto`),
    `hop_count <= max_hops` (`blocked_max_hops`), a 3-round-trip / 6-message
    `120s` alternating ping-pong breaker (`blocked_ping_pong`), sliding-window
    rate caps (`6/60s` per target, `20/60s` per project -> `rate_limited`)
    using atomically reserved submission timestamps. Retries and coalesced
    submissions use the same guard. The router coalesces bursts per target
    over 250ms, enforces fail-closed token ceilings (`--max-tokens` / router
    `--max-project-tokens` -> `blocked_spend_limit` when delta reaches the
    ceiling or baseline/live counter is unreadable), and applies a 3-failure
    per-target circuit breaker (`circuit_open`). A guard stops only the push. The
    entry stays on the board, and the session's own wait returns it.
  - **Optional relay daemon (`board router`)**: `board router start|status|stop|run-once`
    runs a dormant-by-default local relay (`router.json` `0600` with cross-OS
    process start identity and `.router.lock`) for sandboxed senders, waiting
    targets, burst coalescing, and `uncertain` reconciliation. `board presence
    [list|register|prune]` and `board deliveries` inspect presence and receipts.
  - **Verification boundary**: isolated Linux E2E checks verify standalone
    `--features board` copy/symlink installs, real CLI `board wait` `inotify`
    wakeup (`<200ms`), live `board router` start/status/stop, dashboard
    read-only secret redaction, `uninstall.sh` live-router shutdown, and
    non-destructive read-only discovery probes against local `claude`, `codex`,
    `opencode`, and `agy` installations. Headless Linux native evidence with
    Codex 0.180.0 and Claude Code 2.1.357 includes an exchange of two sessions
    and the [single-lead journey](execution-plans/2026-12-28-conversational-continuity-and-coordination.md).
    The latter has a Claude Code lead, two waiting Claude Code/Codex peers,
    one operator request after setup, two questions, two matching answers and
    four delivered receipts. A separate Claude Code Agent-tool trial exercises
    in-session worker delegation. In one Linux exchange, a Codex session
    delivered an inline native push to another Codex session and received a
    matching reply. The walkthrough's two prompts pass in the interactive
    interfaces of a Claude Code lead and Codex and Antigravity CLI helpers. The
    [platform register](platforms.md) has the versions and the measurements.
    Native pushes to other clients and board waits on macOS remain unverified.
    Novice usability remains unverified.
- **Trust boundary**: The board's file stays on this computer, but a client sends
  what it reads to its model provider. A message therefore reaches the providers
  of the sessions that read it. Attribution helps cooperative sessions running
  under the same OS account avoid collisions; it is not cryptographic
  authentication across sessions sharing the same UID. Global CLI flags (`--board-home`, `--project`,
  `--all-projects`, `--runtime`, `--session-id`, `--json`) appear before the
  subcommand. `--json` also works after every subcommand. Keep private board
  contents and endpoint secrets out of public repository files.

## Local PA²S operator dashboard (`dashboard`)

Ask your coding agent to open the PA²S dashboard. The
[dashboard skill](../shared/skills/dashboard/SKILL.md) checks credential-free
status, returns the verified local URL if the dashboard is running, and gives
one ordinary-terminal command when a startup or login recovery is needed.
Repeated open requests preserve the running instance and existing browser
sessions. Run `start` and `restart` in your own ordinary terminal, and enter the
printed login token directly in your local browser's login form. Keep tokens out
of coding chat, URLs and command arguments.

```sh
./install.sh --environment codex --features dashboard --mode copy --on-exist backup --yes
pa2s dashboard --json status
# In your own terminal, when stopped:
pa2s dashboard start
# In your own terminal, if the running dashboard's login token is lost:
pa2s dashboard restart
# Stop when finished:
pa2s dashboard stop
```

The `dashboard` feature installs `$KIT_GLOBAL/dashboard`
(`shared/scripts/dashboard.py` + `shared/dashboard/`) using Python's standard
library HTTP server (`ThreadingHTTPServer`), and the `pa2s-dashboard` skill for
selected Claude Code, Codex, OpenCode and Antigravity CLI clients. It unifies
project views from `recall` (`shared/memory/`), `board` (`shared/board/`), and
`supervision` (`shared/supervision/`). Muse Code (`muse`) shares skill discovery
with Codex but has no verified dashboard skill trial or `recall` reader. It
participates in board coordination and visibility without session history rows.
Antigravity (`agy`) participates in both `recall` history and board coordination.

The dashboard reads board and `router.sqlite3`/`router.json` data with the
standard library alone (stripping all endpoint secrets from `presence` and
leaving quiescent WAL databases free of sidecar files). Posting, lifting and
replying require the `board` package. Both copy and symlink installs look for
optional packages in the directory containing the installed dashboard command.
Running `shared/scripts/dashboard.py` directly from a checkout uses packages
under `shared/`. In either case, an explicit `PA2S_HOME` takes precedence for
each optional package it provides.

### Process identity and login recovery

- A preserving copy update verifies running installed dashboards, including
  custom homes, before suspending and restoring them on their original port
  and routing configuration. Dry-run leaves the process and its files intact.
  A private recovery record retains the restart obligation if an update is
  interrupted or restoration cannot be safely completed. A restart expires
  browser sessions; the update gives terminal login instructions.
- Dashboard startup requires Linux `/proc`. A read-only `status` creates no
  files and verifies the owner, PID and start ticks, launcher path and
  arguments, dashboard home, and actual loopback listener before reporting a
  running instance. A per-instance lock prevents duplicate starts. The state
  directory belongs to the current user, normally mode `0700`. A pre-created
  directory must already deny group and other access. Metadata and lock files
  must be owner-only regular files without symbolic or hard links.
- `restart` is an explicit login recovery operation. It requires interactive
  stdin and stdout, refuses `--json`, and preserves the instance's actual port
  even when initially ephemeral, dashboard and board homes, supervision roots,
  and effective startup routing even when the current terminal environment
  differs. Supply the original `--dashboard-home` if custom. Other startup
  options come from the verified live instance. The old token and browser
  sessions expire, and the new token appears in the operator's terminal.
- Recovery preflights the configuration and verifies the same instance under
  the lock. Signaling requires Linux kernel and Python pidfd support and a
  final identity check, which prevents signaling a reused PID. A timeout starts no
  replacement, and an instance started concurrently is left running. If start
  fails after a successful stop, the diagnostic gives the original retry
  configuration without credentials. For older metadata with no startup
  options, recovery privately resolves the verified launcher's arguments and
  allowlisted environment paths. If configuration cannot be established,
  recovery refuses before stopping and asks the operator to confirm the
  original explicit startup options and routing environment for manual stop
  and start.
- Without `/proc`, a signal-0 existence probe identifies a dead legacy PID as
  stale, including records with null start ticks. `status` returns
  `startup_supported: false` for an absent or stale record in that environment,
  and `stop` may remove the stale record. Existing or unprobeable PIDs are
  refused without stopping them or removing their records. The same stale
  cleanup rule applies to null start ticks on Linux. Startup and restart remain
  unsupported without Linux `/proc`.

### Monitor two repositories from one dashboard

1. Use four running root sessions. In `~/src/api`, use a Claude Code chat
   to supervise a Codex session fixing an API test. In `~/src/web`, use a
   separate Codex chat to supervise a Claude Code session editing a form.
   The dashboard never starts client sessions.
2. In each supervisor chat, invoke the `pa2s-supervise` skill with the matching
   target session UUID, task, acceptance criteria and token ceiling. Specify
   `~/.local/state/api-sup` for the API supervision state and
   `~/.local/state/web-sup` for the web supervision state. Keep the same
   account ledger so both supervisors see target claims. Separate state
   directories organize task history without providing access isolation.
3. In your own ordinary terminal, start one dashboard with both directories.
   Open the printed local URL and enter the startup token in the browser login
   form.

```sh
pa2s dashboard start \
  --supervision-state-dir "$HOME/.local/state/api-sup" \
  --supervision-state-dir "$HOME/.local/state/web-sup"
```

**Supervision Parks & Roots** groups tasks by state directory. **Projects &
Recall Hand-offs** combines indexed projects and shows up to ten sessions
per project, ordered by latest activity. These include historical sessions.
**Project Root** sets the destination for a board post and leaves the
combined view unchanged.

While signed in, the overview refreshes about every five seconds in an active
tab. Slow reads can extend the interval. Use **Refresh** for a manual update.
**Logout** stops automatic updates.

### Network, authentication, and browser boundary

- **Loopback only**: The server binds exclusively to `127.0.0.1` (non-loopback
  `--host` values are rejected with an error) on an ephemeral port by default.
- **Ephemeral token and private metadata.** Each start or recovery creates a
  random bearer token in process RAM, printed once. Direct `start --json`
  retains token-bearing output for terminal consumers, and the dashboard skill
  uses only credential-free `status`. `server.json` (owner-only `0600`,
  single link, symlink-checked) records `pid`, `start_ticks`, `host`, `port`, `started_at`,
  explicit `supervision_state_dirs` and `startup_options` in the dashboard home
  (`${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/dashboard` by default, overridable
  by `--dashboard-home` or `PA2S_DASHBOARD_HOME`). The startup options contain
  the normalized dashboard and board homes plus allowlisted routing paths
  (`HOME`, `XDG_STATE_HOME`, `PA2S_HOME`, `PA2S_BOARD_HOME`, `PA2S_MEMORY_HOME`,
  `PA2S_SUPERVISION_LEDGER`, `PA2S_SUPERVISION_RUNTIME`, `CODEX_HOME`,
  `CLAUDE_CONFIG_DIR`, `XDG_DATA_HOME`, `PATH`). Legacy path overrides resolve
  to canonical values. The file holds neither tokens, cookies nor arbitrary
  environment dumps.
- **Session and CSRF protection**: Submitting query parameters named `token`,
  `auth_token`, `access_token`, or `bearer` is rejected (`400`). `Host` is
  verified against `127.0.0.1:<port>` and `localhost:<port>` on both `GET` and
  `POST` requests, and `Origin`/`Sec-Fetch-Site` are verified on `POST`
  requests. `POST /login` validates the token via constant-time
  comparison and sets an `HttpOnly; SameSite=Strict` `pa2s_dash` cookie plus an
  in-memory CSRF token required in `X-PA2S-CSRF` on state-changing routes (CLI
  clients may pass `Authorization: Bearer <token>`). Per RFC 6265 §8.5, cookies
  are host-scoped rather than port-scoped, so `pa2s_dash` and CSRF checks
  protect against remote and cross-origin browser threats rather than untrusted
  services hosted on another port of `127.0.0.1` or same-UID shell peers.
- **UI hardening**: Responses carry strict CSP (`default-src 'self'; script-src
  'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors
  'none'; base-uri 'none'`), `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`. Dynamic text in
  the browser UI uses DOM `textContent` nodes rather than HTML injection.
- **Verification boundary.** The installed skill's
  [controlled native and browser journey](execution-plans/2026-12-28-conversational-continuity-and-coordination.md)
  uses headless Claude Code 2.1.357 and real Chromium on Linux. Stopped requests
  leave the dashboard stopped. Both repeated live requests retain the process
  and authenticated session. A continuous recovery trial uses status calls
  only, executes the agent's exact restart command in a private terminal, and
  verifies the same URL, routing and data, fresh login and rejection of the old
  token and session. Neither actual token appears in the three native turns,
  tool output, imported `recall` records, URLs, process arguments or environment.
  Off-Linux stale cleanup has simulated-platform regression coverage. Native
  use of this skill in other clients, macOS operation and novice human usability
  remain unverified.

### Read paths, controlled actions, and non-spawning launcher

After login or session restoration, the dashboard checks for changes about
five seconds after each overview request finishes. Use **Refresh** to check
sooner. If a request is running, the next check waits for it to finish.
Updates preserve the project path and form drafts, including text and focus
in replies to open board questions and parked tasks. Polling stops on logout
or when the server returns HTTP 401.

- **Read-only SQLite reads**: `GET /api/overview`, `/api/recall`, `/api/board`,
  and `/api/supervision` open local SQLite stores with `?mode=ro` (adding
  `&immutable=1` when no `-wal` file is present so closed WAL stores create zero
  `-wal`/`-shm` side files). Missing stores return empty data rather than
  creating state files, and board/recall/supervision read errors degrade per
  section without blocking the rest of the overview.
  The overview lists unresolved task projects in `project_errors`.
- **Board actions**. `POST /api/board/post`, `/api/board/lift` and
  `/api/board/reply` record `attribution_source='dashboard'`.

### Supervision from the dashboard

The dashboard reads recorded spend directly from retained schema 2 and 3
state roots in read-only mode, even without `supervision` installed.
Preview, launch and park replies require the separately installed
`supervision` feature. Use an existing live Claude Code or Codex root
session for each participant. The dashboard starts no client sessions.
For Codex, run the following setup before preview or launch. The probe
loads `websockets==16.1` exclusively from the private environment.

```sh
pa2s supervision-runtime setup
```

Use the default supervision root, a discovered schema 3 root or an
explicit `--supervision-state-dir` supplied at startup. Launch requires a
new or schema 3 root.
The supervisor and selected task targets determine the spend unit. Use
`tokens` across runtimes. One runtime also permits `currency` with prices.
Only all-Codex participants reporting allowance windows support
`allowance_percent`. Missing or invalid readings leave confirmed usage in
`lower_bound` while `value` is null. See
[supervision](https://github.com/malemi/pa2s/blob/main/docs/supervision.md#what-python-enforces)
for worker accounting and late readings.

`POST /api/supervision/preview` validates task shape before probing live
sessions for direct input. It checks creation, citations, measured usage
and claims using temporary databases populated by SQLite backup where
stores exist. It returns rendered authority without writing live task
or ledger records, reserving targets or changing cron.

`POST /api/supervision/launch` repeats validation. The browser leaves
cron unchanged. To install the minute tick through the API, send the JSON
boolean `activate_cron: true`. Setting `cron_dry_run: true` previews only
the cron change and still creates the task. Cron inherits an explicit
`--board-home`. Launch and kit cron changes share a per-user lock, even
for launches without cron. A busy lock refuses the operation immediately.

When requested, cron activation precedes the final counter check, mandate
and task creation. On a late failure before task commit, the launcher tries
to detach only a newly attached binding still unused and restore only the
cron block it changed. Observations and a recorded mandate can remain.
Rollback reports conflicts and failures. Avoid concurrent external crontab
edits. The lock covers kit writers only, and a change between reading and
writing the crontab can be lost.

With `committed: true`, the task exists and the binding and cron remain
in place. Inspect `ledger_problems` for incomplete ledger cleanup or
`authority_error` if rendering failed. Check the task before retrying.

A dashboard question shows completed work, any ask-first item, citations,
questions, options, recommendations and review positions as plain text.
Pausing preserves the question. CLI resume from pause reclaims targets and
returns to `blocked`. Once parked, answer only through the authenticated
`POST /api/supervision/park-reply` with `state_dir`, `task_id`, `park_id`
and `body`. A reply reactivates the task once and stays separate from board
threads. If the error reports a committed change, refresh before retrying.

## Uninstall and preservation

`uninstall.sh` first verifies ownership and presence of `$KIT_GLOBAL/dashboard`
and `$KIT_GLOBAL/dashboard_app` (aborting non-zero before stopping the server
or removing dashboard assets if either is missing or modified), then stops any
running dashboard process at the `--dashboard-home` resolved from its own
environment (`PA2S_DASHBOARD_HOME` / `XDG_STATE_HOME`) via `dashboard stop`
(removing stale or stopped `server.json` safely; instances started with a
different explicit `--dashboard-home` remain running until stopped with that
path). Unverifiable live identity refuses uninstall, while a provably dead
legacy PID permits stale cleanup. The optional dashboard skill follows the
same installed-asset ownership rules. Uninstall then verifies ownership and
presence of `$KIT_GLOBAL/board` and `$KIT_GLOBAL/board_app` before stopping any running
board router daemon (`board router stop`, guarded on `board_app/router.py` for
pre-router installs and honoring `PA2S_BOARD_HOME`). A missing or modified owned
helper aborts non-zero before removing installed files. Uninstall preserves
`${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/board/{board.sqlite3,router.sqlite3}`,
the `recall` database, supervision state roots, and the account ledger.
