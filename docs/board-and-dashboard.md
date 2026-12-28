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
and dormant after installation: `install.sh` writes code assets only and
creates no SQLite databases or background processes.

## Shared local coordination board (`board`)

To try a real question and reply across two running agents without native client
messaging, follow the [two-session walkthrough](user-guide.md#make-two-agents-talk).
It also explains when to enable native delivery and the optional relay.

```sh
./install.sh --environment codex --features board --mode copy --on-exist backup --yes
board_cli="${PA2S_HOME:-$HOME/.config/pa2s}/board"
python3 "$board_cli" status
python3 "$board_cli" active
```

The `board` feature installs `$KIT_GLOBAL/board` (`shared/scripts/board.py`),
`$KIT_GLOBAL/board_app` (`shared/board/`), standalone transport and ledger
helpers (`$KIT_GLOBAL/supervision/{ledger.py,claude_transport.py,codex_transport.py}`
and `$KIT_GLOBAL/session_scan.py` when `supervision`/`memory` are not also
selected, omitting `supervision/store.py`), and the `board` skill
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
- **Project normalization**: By default `--project` resolves to the canonical
  Git repository root through `shared/memory/paths.py:project_root()` (or a
  `git rev-parse` fallback when `memory` is absent, collapsing standard `.git`
  linked worktrees to the main worktree root while keeping `--show-toplevel`
  for external or custom-named Git directories). Read commands (`feed`,
  `active`, `status`, `wait`, `deliveries`, `presence list`) accept
  `--all-projects`. `feed`, `active`, `status`, `deliveries`, `router status`,
  and `presence list` (without `--persist`) create zero state files when stores
  are absent; `board wait` creates the `0700` board directory to attach its OS
  watcher, and `board wait --for-me` or `presence list --persist` initializes
  `router.sqlite3`.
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
  - `board wait [--for-me] [--since N] [--kind KIND] [--timeout SEC]` blocks at
    zero tokens using Linux `ctypes` `inotify` on the board directory
    (filtering `board.sqlite3*` events), macOS `select.kqueue` watching both
    the board directory and `board.sqlite3-wal`, or a bounded portable fallback.
    Every read checks `PRAGMA data_version` and closes SQLite cursors and
    connections before sleeping.
  - `--for-me` registers an owned `wait_leases` row with its initial cursor,
    project filter and kind. Delivery and the waiter arbitrate ownership
    transactionally. A sender yields only to a matching live lease, records
    pending work durably. A timed-out waiter leaves pending work available.
    The CLI finalizes the waiter receipt after its complete output is written
    and flushed. A proven zero-byte output failure restores pending work for
    a subsequent waiter; partial or interrupted output leaves an explicit
    unresolved receipt and preserves the board entry for inspection.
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
    a proven unsent attempt; an uncertain outcome requires reconciliation.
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
    per-target circuit breaker (`circuit_open`).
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
    `opencode`, and `agy` installations. The current two-prompt user-guide
    example also completed a board-only exchange with two receipts in real
    headless Codex 0.180.0 and Claude Code 2.1.357 sessions on Linux. Live write pushes into real external
    client daemons and macOS `kqueue` runtime execution are covered by
    simulated transport and unit suites only (unverified live).
- **Trust boundary**: Attribution helps cooperative sessions running under the
  same OS account avoid collisions; it is not cryptographic authentication across
  sessions sharing the same UID. Global CLI flags (`--board-home`, `--project`,
  `--all-projects`, `--runtime`, `--session-id`, `--json`) appear before the
  subcommand; `board status --json` also accepts `--json` after `status`.
  Never copy private board contents or endpoint secrets into public repository
  files.

## Local PA²S operator dashboard (`dashboard`)

```sh
./install.sh --environment codex --features dashboard --mode copy --on-exist backup --yes
dash_cli="${PA2S_HOME:-$HOME/.config/pa2s}/dashboard"
python3 "$dash_cli" start
python3 "$dash_cli" status
python3 "$dash_cli" stop
```

The `dashboard` feature installs `$KIT_GLOBAL/dashboard`
(`shared/scripts/dashboard.py` + `shared/dashboard/`) using Python's standard
library HTTP server (`ThreadingHTTPServer`). It unifies project views from three
local sources: `recall` (`shared/memory/`), `board` (`shared/board/`), and
`supervision` (`shared/supervision/`). Because Muse Code (`muse`) currently has
no `recall` readers or hooks, it participates in board coordination and
visibility without `recall` history rows; Antigravity (`agy`) participates in
both `recall` history and `board` coordination.

The dashboard reads board and `router.sqlite3`/`router.json` data with the
standard library alone (stripping all endpoint secrets from `presence` and
leaving quiescent WAL databases free of sidecar files). Posting, lifting and
replying require the `board` package. Both copy and symlink installs look for
optional packages in the directory containing the installed dashboard command.
Running `shared/scripts/dashboard.py` directly from a checkout uses packages
under `shared/`. In either case, an explicit `PA2S_HOME` takes precedence for
each optional package it provides.

A per-instance lock prevents duplicate starts in the same dashboard home.
Stop checks both the PID and process start time.

### Monitor two repositories from one dashboard

1. Use four running root sessions. In `~/src/api`, use a Claude Code chat
   to supervise a Codex session fixing an API test. In `~/src/web`, use a
   separate Codex chat to supervise a Claude Code session editing a form.
   The dashboard never starts client sessions.
2. In each supervisor chat, invoke the `supervisor` skill with the matching
   target session UUID, task, acceptance criteria and token ceiling. Specify
   `~/.local/state/api-sup` for the API supervision state and
   `~/.local/state/web-sup` for the web supervision state. Keep the same
   account ledger so both supervisors see target claims. Separate state
   directories organize task history without providing access isolation.
3. Start one dashboard with both directories and sign in at the printed
   URL using the startup token.

```sh
~/.config/pa2s/dashboard start \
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
- **Ephemeral token**: Each `start` generates a fresh random token kept only in
  process RAM and printed once on startup. `server.json` in the resolved
  dashboard state directory (`${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/dashboard`
  by default, overridable with `--dashboard-home` or `PA2S_DASHBOARD_HOME`)
  (`0700` dir, `0600` file, symlink-checked) records only `pid`, `start_ticks`,
  `host`, `port`, `started_at`, and allowlisted `supervision_state_dirs`—never
  the bearer token.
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
kit_root="${PA2S_HOME:-$HOME/.config/pa2s}"
python3 "$kit_root/supervision/runtime.py" setup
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
path). It then separately verifies ownership and presence of
`$KIT_GLOBAL/board` and `$KIT_GLOBAL/board_app` before stopping any running
board router daemon (`board router stop`, guarded on `board_app/router.py` for
pre-router installs and honoring `PA2S_BOARD_HOME`). A missing or modified owned
helper aborts non-zero before removing installed files. Uninstall preserves
`${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/board/{board.sqlite3,router.sqlite3}`,
the `recall` database, supervision state roots, and the account ledger.
