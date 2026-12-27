---
status: completed
---
# Cross-provider reactive zero-token inter-session messaging

[Brief](../briefs/2026-12-27-cross-provider-session-messaging.md)

## Milestones

### M1 — Backward-compatible storage split, launcher, OS cursor watcher and `board wait`

- **Ownership**: `shared/scripts/board.py`, `shared/board/store.py`,
  `shared/board/__init__.py`, `shared/board/router_store.py`,
  `shared/board/watch.py`, `shared/board/cli.py` (M1 CLI surface for `wait` and
  write metadata flags), and `tests/test_board_messaging.py`.
- **Changes**:
  - Update `shared/scripts/board.py` to mirror `shared/scripts/dashboard.py`:
    resolve the logical launcher path with `Path(os.path.abspath(__file__))`
    (never `Path(__file__).resolve()`, preserving symlink-mode isolation),
    compute `_INSTALL_ROOT` and `_ENTRY_PATH`, and bind them onto the loaded
    `board_app` package and `cli`/`router` modules.
  - Keep `BOARD_SCHEMA_VERSION = 1` (`PRAGMA user_version = 1`) and existing
    append-only triggers on `board.sqlite3`. Prefer nonempty `PA2S_BOARD_HOME`
    over `MRCALL_KIT_BOARD_HOME` (and nonempty `PA2S_HOME` over
    `MRCALL_KIT_HOME`).
  - Extend `detect_actor()` to auto-detect `agy` from
    `ANTIGRAVITY_ROOT_CONVERSATION_ID` (preferred) or
    `ANTIGRAVITY_CONVERSATION_ID`, and `opencode` from
    `PA2S_OPENCODE_SESSION_ID` / `OPENCODE_SESSION_ID`, while refusing
    conflicting client env vars across distinct runtimes.
  - Broaden `BoardStore.reply()` to accept `question`, `message`, `handoff`,
    and `reply` (continuing to refuse `claim`, `release`, `hold`, `veto`,
    `lift`). Preserve `_derive_state()` so `open_questions` closes only when a
    `reply` targets a `question`.
  - Extend `post()`, `question()`, `reply()`, and `handoff()` to record
    `to_runtime`, `to_session`, `thread_root_id`, `hop_count`, `max_hops`
    (`1..16`, default `4`, clamped to parent ceiling on `ref_id`), optional
    `spend_limit`, and `deliver` (`auto` or `none`) in `entries.metadata_json`
    inside `BEGIN IMMEDIATE`. Auto-address `reply` and `post --ref` to
    `(parent.runtime, parent.session_id)` whenever the parent is an agent
    runtime (`claude`, `codex`, `opencode`, `agy`, `muse`) and
    `(parent.runtime, parent.session_id) != (runtime, session_id)` and no
    explicit target override is passed.
  - Add `shared/board/router_store.py` (`router.sqlite3`, `0700` dir, `0600`
    file, `O_NOFOLLOW`, `st_nlink == 1`, WAL, `ROUTER_SCHEMA_VERSION = 1`;
    `read_only=True` uses `?mode=ro` or `?mode=ro&immutable=1` when `-wal` is
    absent and creates no files when absent) with tables `router_cursor`,
    `presence`, `wait_leases`, `deliveries`
    (`UNIQUE(entry_id, target_runtime, target_session_id)`), and
    `circuit_breakers`. Implement cross-OS `_proc_start_id(pid)` (`linux:<ticks>`
    from `/proc/<pid>/stat` field 19 when available, falling back to
    `ps:<lstart>` via `ps -p <pid> -o stat=,lstart=` on macOS/BSD, rejecting
    zombies). Redact endpoint secrets (`csrf_token`, `password`, `token`) in
    all public projection queries (`has_endpoint: bool`).
  - Add `shared/board/watch.py` (`BoardCursorWatcher`): Linux `ctypes`
    `inotify` on `board_home` filtering `board.sqlite3*`, macOS `select.kqueue`
    watching both `board_home` (for WAL creation/rotation) and
    `board.sqlite3-wal` directly, plus bounded fallback. Verify WAL changes via
    `PRAGMA data_version` and always close SQLite cursors and read-only
    connections in `finally:` blocks before sleeping. Implement `board wait`
    with atomic `wait_leases` registration (before initial cursor re-read) and
    cleanup in `finally:`.
- **Verification**:
  `pytest tests/test_board_messaging.py tests/test_board_core.py tests/test_supervision_control.py tests/test_supervision_cross_runtime.py`
  confirming `user_version == 1`, `open_questions` compatibility, `PA2S_*`
  precedence, secret redaction, `<200ms` Linux `inotify` wakeup, zero open
  cursors during wait, and `wait_leases` handoff; followed by a fresh milestone
  `reviewer` gate.

### M2 — Unified four-client `NativeTransport` family, inline push, `board router` and guards

- **Dependencies**: M1 approved.
- **Ownership**: `shared/supervision/authority.py`, `shared/memory/origin.py`,
  `shared/board/envelope.py`,
  `shared/board/transports/{__init__,claude,codex,opencode,agy}.py`,
  `shared/board/presence.py`, `shared/board/router.py`, `shared/board/cli.py`,
  `shared/skills/board/SKILL.md`, and `tests/test_board_transports.py`.
- **Changes**:
  - Add `'AI_KIT_BOARD_MESSAGE '` to `shared/supervision/authority.py::MARKERS`
    and `shared/memory/origin.py::SUPERVISION_MARKERS`.
  - Add standalone `shared/board/envelope.py` (defining `TOKEN_REMINDER`
    directly without importing `supervision/authority.py` or `store.py`)
    rendering single or burst-coalesced peer entries with
    `AI_KIT_BOARD_MESSAGE {...}` header, non-operator provenance, strict
    autonomy without operator stop clauses, and a no-courtesy-ACK rule.
  - Add `shared/board/transports/`:
    - `claude.py`: loads and delegates to `$KIT_GLOBAL/supervision/claude_transport.py`
      (or checkout `claude/supervision/transport.py`), adding
      `discover(project_root)` and gating `native_status in ('idle', 'shell',
      'busy')` (deferring `waiting`).
    - `codex.py`: validates supervision's private `websockets==16.1` venv
      (`$MRCALL_SUPERVISION_RUNTIME` or `${XDG_STATE_HOME:-~/.local/state}/pa2s/supervision/runtime`)
      directly in stdlib (`0700` dir, no symlinks, `.ai-kit-owned` marker,
      subprocess `-I` purelib check) without importing `supervision/runtime.py`
      or `supervision/store.py`; loads `$KIT_GLOBAL/supervision/codex_transport.py`
      (or checkout `codex/supervision/transport.py`); gates strictly via
      `thread/loaded/list` + `thread/read` (`parentThreadId is None`,
      `canAcceptDirectInput is True`, `status.type in ('idle', 'active')`, no
      `waiting*` activeFlags; never resumes `notLoaded`).
    - `opencode.py`: stdlib `urllib.request` `NativeTransport` using
      `${XDG_STATE_HOME:-~/.local/state}/opencode/service.json` (`0600`, PID
      checked, loopback URL only, `Basic opencode:<password>`), gating via
      `/api/session/{id}`, `/api/session/active`, `/permission`, `/form`,
      `revert is None`, and active presence or explicit `--to-session`; pushes
      via `POST /api/session/{id}/synthetic` (`id='msg_' + uuid.hex`,
      `delivery='queue'`, `resume=True`) and reconciles via `/inbox` and
      `/message/{id}`.
    - `agy.py`: stdlib `NativeTransport` checking
      `~/.gemini/antigravity-cli/presence/<id>.lock` non-intrusively
      (`/proc/locks` `(st_dev, st_ino)` on Linux, read-probe fallback) +
      `conversation_summaries.db` root/workspace filter, reading
      `ConversationService/GetConversation` `runState` via privately captured
      `(ls_address, csrf_token)` from `router.sqlite3`, pushing via
      `agy agentapi send-message` (secrets in child `env` only), and
      reconciling/summing `PLANNER_RESPONSE` token usage from
      `transcript_full.jsonl`.
    - `muse` remains pull-only (`state='pull_only'`).
  - Add `shared/board/presence.py` (opportunistic caller upsert creating zero
    files during read commands on a clean home; `agy` captures LS address and
    CSRF token privately) and `shared/board/router.py`:
    - Direct inline push on `board post`/`question`/`reply`/`handoff` when
      addressed and neither a live `wait_leases` waiter nor a live `board router`
      daemon owns delivery; `PermissionError`/`EACCES`/`EPERM` or `waiting`
      target records `pending_relay` without losing the message.
    - Guardrails before every send: active `veto` refusal (`blocked_veto`),
      `hop_count > max_hops` (`blocked_max_hops`), 3-round-trip/6-message
      `120s` ping-pong breaker (`blocked_ping_pong`), sliding-window rate cap
      (`6/60s` target, `20/60s` project), busy-target/250ms burst coalescing,
      fail-closed token ceiling (`blocked_spend_limit`), per-target 3-failure
      circuit breaker, and `Ledger.record(..., kind='board')` before send.
    - `uncertain` deliveries are never blindly resent; reconciled via
      `reconcile()` to `delivered` or `unresolved`.
    - Dormant `board router start|status|stop|run-once` daemon spawning
      `_ENTRY_PATH` and reusing `.router.lock`, cross-OS `_proc_start_id`,
      `router.json` (`0600`), and readiness-pipe lifecycle.
- **Verification**:
  `pytest tests/test_board_messaging.py tests/test_board_transports.py tests/test_board_core.py tests/test_supervision_control.py tests/test_supervision_cross_runtime.py`
  covering all four simulated transports, `muse`, `uncertain` no-resend, all
  guardrails, secret redaction, and `kit` provenance; followed by a fresh
  milestone `reviewer` gate.

### M3 — Dashboard, path migration, standalone install/uninstall, real probes and closure

- **Dependencies**: M2 approved.
- **Ownership**: `shared/dashboard/data.py`,
  `shared/supervision/path_migration_state.py`, `install.sh`, `uninstall.sh`,
  `tests/test_board_dashboard_install.py`, `tests/test_dashboard_server.py`,
  and durable documentation (`docs/board-and-dashboard.md`, `docs/commands.md`,
  `docs/platforms.md`, `docs/user-guide.md`, `docs/active-context.md`,
  `CHANGELOG.md`).
- **Changes**:
  - `shared/dashboard/data.py`: prefer nonempty `PA2S_BOARD_HOME` over
    `MRCALL_KIT_BOARD_HOME` in `default_board_home()` and nonempty `PA2S_HOME`
    over `MRCALL_KIT_HOME` in `_kit_roots()`; add strictly read-only
    `_read_board_router()` (`?mode=ro`, `&immutable=1` when `-wal` absent, zero
    files created if absent, all endpoint secrets stripped) and `router.json`
    liveness surfaced in `read_board()` / `overview()`.
  - `shared/supervision/path_migration_state.py`: track optional
    `state / 'board/router.sqlite3'` (`role='board_router'`, with `row_edits`
    for relocated `presence` `project_root`/`cwd` and `deliveries`
    `project_root`) in `collect_state()` so `quiesce()` and
    `opaque_archive_plan()` handle `router.sqlite3` cleanly, and stop/restart
    any live `board/router.json` daemon across migration (`board_router_plan`
    mirroring `dashboard_plan`).
  - `install.sh`: under `$DO_BOARD`, when `! $DO_SUPERVISION`, install ONLY
    the standalone helpers that do not import `supervision/store.py` (so
    `shared/dashboard/data.py::_load_supervision_package()` never falsely
    detects full supervision): `$KIT_GLOBAL/supervision/ledger.py`,
    `$KIT_GLOBAL/supervision/claude_transport.py`, and
    `$KIT_GLOBAL/supervision/codex_transport.py` (copied via
    `installation_mode`), plus `$KIT_GLOBAL/session_scan.py` when
    `! $DO_MEMORY && ! $DO_SUPERVISION`. Zero duplicate `PLAN_DST` entries
    under `--features board` or `--features all`, and zero daemons started.
  - `uninstall.sh`: preserve `PA2S_BOARD_HOME` precedence over
    `MRCALL_KIT_BOARD_HOME`, verify `owned_item` on `$KIT_GLOBAL/board` and
    `$KIT_GLOBAL/board_app` when recorded in `$MANIFEST`, and guard router
    status/stop on `[[ -f "$BOARD_APP/router.py" ]]` (so pre-router board
    installs uninstall cleanly) before removing board assets while preserving
    `${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/board/`.
- **Verification**:
  - Syntax & portability: `bash -n install.sh uninstall.sh`, Python 3.9 syntax
    checks, and `bash tests/test_bash32_scripts.sh`.
  - Automated regression suites:
    `pytest tests/test_board_messaging.py tests/test_board_transports.py tests/test_board_core.py tests/test_board_dashboard_install.py tests/test_dashboard_server.py tests/test_supervision_control.py tests/test_supervision_cross_runtime.py tests/test_kit_path_migration*.py`
    (explicitly testing standalone `--features board` separately from
    `--features board,dashboard`, verifying `supervision/store.py` is absent
    under standalone `board`, `PA2S_*` precedence, secret redaction, and live
    router shutdown during `uninstall.sh`).
  - Isolated temporary-`HOME` real-path checks: standalone `--features board`
    and combined `--features board,dashboard` copy installs, real CLI
    `board wait` + `board post` wakeup over Linux `inotify`, live
    `board router start/status/stop`, dashboard `/api/board` read-only
    inspection without secret leaks or WAL sidecars, and clean `./uninstall.sh`
    router shutdown.
  - Non-destructive read-only discovery probes against installed local client
    binaries where present, recording exact verified vs simulated-only limits.
  - Full `doc-end` closure (`doc-check.py`, `doc-critic`, separate final
    `reviewer` gate, and `--completion finalize`).

## Rollback

- `board.sqlite3` stays `user_version = 1`; reverting commits or running
  `./uninstall.sh` removes installed router/transport assets while leaving
  `board.sqlite3` readable by prior kit releases and preserving both
  `board.sqlite3` and `router.sqlite3` on disk.
- Removing `router.sqlite3` and `router.json` resets mutable router state
  without affecting durable entries in `board.sqlite3`.

## Verified results

- **Commits**: plan (`141e198`), M1 (`29c7d36`, fresh reviewer `APPROVED`),
  M2 (`e7b2ef2`, fresh reviewer `APPROVED` after repairing 6 round-1 findings),
  M3 (`929c8a2`, fresh reviewer `APPROVED`).
- **Automated suites**: Python 3.9 `ast.parse(..., feature_version=(3, 9))`
  passed across 22 files; `bash -n install.sh uninstall.sh` passed; pytest
  passed **135/135** across `tests/test_board_messaging.py`,
  `tests/test_board_transports.py`, `tests/test_board_core.py`,
  `tests/test_board_dashboard_install.py`, `tests/test_dashboard_server.py`,
  `tests/test_supervision_control.py`, `tests/test_supervision_cross_runtime.py`,
  `tests/test_kit_path_migration.py`, and
  `tests/test_kit_path_migration_integration.py`.
- **Isolated real-CLI verification (Linux)**: temporary-`HOME` standalone
  `--features board` copy install verified `supervision/store.py` absent and
  standalone ledger/transport helpers present; real CLI `board wait --for-me`
  woke in `195.3ms` over Linux `inotify` (`delivery=queued_for_waiter`); live
  `board router start/status`, `dashboard /api/board` read-only projection with
  CSRF redaction, and `./uninstall.sh --yes` stopping the live router while
  preserving `board.sqlite3` and `router.sqlite3` all succeeded.
- **Read-only local client discovery probes**: non-destructive discovery against
  installed binaries reported `claude` (4 idle), `codex` (8 idle), `opencode`
  (0 active), and `agy` (2 `endpoint_unregistered` via `presence/*.lock`).
- **Simulated-only / unverified live**: live write pushes into running external
  Claude/Codex/OpenCode/`agy` client daemons, macOS `kqueue` runtime execution,
  macOS Bash 3.2 runtime execution (`tests/test_bash32_scripts.sh` skipped on
  Linux Bash 5.2), and execution on a live Python 3.9 interpreter remain
  simulated/AST-checked only.
