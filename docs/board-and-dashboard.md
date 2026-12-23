# Shared board and local operator dashboard

<!-- doc-scope:start -->
Scope: Durable reference for the opt-in PA²S shared local coordination board (`board`), loopback operator dashboard (`dashboard`), security boundaries, and clean uninstall lifecycle.
<!-- doc-scope:end -->

The `board` and `dashboard` features add local coordination and operator
visibility across coding clients while keeping state on your machine by default
under `${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit/` (each component
also accepts its own override: `MRCALL_KIT_BOARD_HOME` and
`MRCALL_KIT_DASHBOARD_HOME`). Both features are opt-in
(`--features board`, `--features dashboard`) and dormant after installation:
`install.sh` writes code assets only and creates no SQLite databases or
background processes.

## Shared local coordination board (`board`)

```sh
./install.sh --environment codex --features board --mode copy --on-exist backup --yes
board_cli="${MRCALL_KIT_HOME:-$HOME/.config/mrcall-ai-kit}/board"
python3 "$board_cli" status
python3 "$board_cli" active
```

The `board` feature installs `$KIT_GLOBAL/board` (`shared/scripts/board.py`)
and the `board` skill (`shared/skills/board/SKILL.md`), usable from Claude Code,
Codex, OpenCode, Antigravity (`agy`), and Muse Code (`muse`). Every state
mutation opens `${MRCALL_KIT_BOARD_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit/board}/board.sqlite3`
under an owner-only `0700` `board/` directory (file mode `0600`, no symlinks or
hardlinks, SQLite WAL mode with `fcntl.flock` initialization lock, `PRAGMA
recursive_triggers=ON` append-only enforcement, and `busy_timeout=10000`).

- **Project normalization**: By default `--project` defaults to the canonical
  Git repository root resolved through `shared/memory/paths.py:project_root()`
  (or a `git rev-parse` fallback when `memory` is absent, which collapses
  standard `.git` linked worktrees to the main worktree root while keeping
  `--show-toplevel` for external or custom-named Git directories). Read commands
  (`feed`, `active`, `status`) accept `--all-projects`.
- **Entry kinds and workflow**:
  - `post` (`message`), `claim` / `release`: active claims refuse competing
    claims on the same scope key unless `--force --reason` is supplied.
  - `handoff`: records a cross-runtime handoff summary with optional
    `--to-runtime`, `--to-session`, `--recall-ref`, and `--scope`.
  - `hold` / `veto` / `lift`: `hold` is advisory; an unlifted `veto` causes
    `shared/supervision` admission (`control.admit()`) and convergence-review
    interventions (`review.deliver()`) to refuse interventions on
    tasks linked via `board_project` or `harness.repo` (failing closed if the
    board database is symlinked or unreadable). Spend-ceiling safety stops/interrupts
    and one-time notices remain outside the project `veto` gate. `lift` and
    `reply` work globally by entry ID (pass `--project` to enforce a project match).
  - `question` / `reply`: asynchronous peer Q&A on the board, separate from
    supervision park questions.
- **Actor attribution**: Writes record `runtime`, `session_id`, and
  `attribution_source`. Claude Code (`CLAUDE_CODE_SESSION_ID`) and Codex
  (`CODEX_THREAD_ID`) default to `env`; OpenCode, `agy`, `muse`, or headless
  invocations pass `--runtime <claude|codex|opencode|agy|muse|dashboard|operator> --session-id <id>`
  (`self-declared`, 1–128 printable non-whitespace characters).
- **Trust boundary**: Attribution helps cooperative sessions running under the
  same OS account avoid collisions; it is not cryptographic authentication across
  sessions sharing the same UID. Global CLI flags (`--board-home`, `--project`,
  `--all-projects`, `--runtime`, `--session-id`, `--json`) must appear before the
  subcommand. Never copy private board contents into public repository files.

## Local PA²S operator dashboard (`dashboard`)

```sh
./install.sh --environment codex --features dashboard --mode copy --on-exist backup --yes
dash_cli="${MRCALL_KIT_HOME:-$HOME/.config/mrcall-ai-kit}/dashboard"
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

The dashboard reads board data with the standard library alone. Posting,
lifting and replying require the `board` package. Both copy and symlink
installs look for optional packages in the directory containing the
installed dashboard command. Running `shared/scripts/dashboard.py` directly
from a checkout uses packages under `shared/`. In either case, an explicit
`MRCALL_KIT_HOME` takes precedence for each optional package it provides.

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
~/.config/mrcall-ai-kit/dashboard start \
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
  process RAM and printed once on startup. `${MRCALL_KIT_DASHBOARD_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit/dashboard}/server.json`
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
kit_root="${MRCALL_KIT_HOME:-$HOME/.config/mrcall-ai-kit}"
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
environment (`MRCALL_KIT_DASHBOARD_HOME` / `XDG_STATE_HOME`) via
`dashboard stop` (removing stale or stopped `server.json` safely; instances
started with a different explicit `--dashboard-home` remain running until
stopped with that path) before removing installed files.
Uninstall preserves `${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit/board/board.sqlite3`,
the `recall` database, supervision state roots, and the account ledger.
