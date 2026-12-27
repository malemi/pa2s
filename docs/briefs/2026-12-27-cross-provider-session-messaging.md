# Cross-provider reactive zero-token inter-session messaging

## Intent

Sessions across Claude Code, Codex, OpenCode and Antigravity CLI (`agy`) can
currently leave passive entries on the local PA²S coordination board
(`board.sqlite3`), while persistent supervision supports only Claude Code and
Codex on a minute cron with a third judge model. This work upgrades the opt-in
`board` feature into a reactive, zero-token peer-to-peer messaging layer across
all four active runtimes (keeping Muse Code pull-compatible) so peer sessions
can wake idle targets at the prompt or await replies without polling loops,
extra judge turns, or manual operator relay.

## Scope

- **Backward-compatible storage split**: keep `board.sqlite3` at
  `PRAGMA user_version = 1` with append-only triggers so existing read-only
  supervision veto checks (`shared/supervision/control.py`) and dashboard reads
  (`shared/dashboard/data.py`) remain unbroken. Store immutable peer addressing
  and causal hop fields (`to_runtime`, `to_session`, `hop_count`, `max_hops`,
  `thread_root_id`, `spend_limit`, `deliver`) inside `entries.metadata_json`.
  Store mutable delivery cursors, session presence endpoints, active wait
  leases, delivery receipts, rate-limit windows and circuit breakers in a
  sibling owner-only `0600` WAL database (`router.sqlite3`) so receipt writes
  never touch `board.sqlite3-wal` or re-trigger the watcher.
- **Board threading and reply rules**: broaden `board reply <ref_id>` to accept
  `question`, `message`, `handoff` and `reply` entries while continuing to
  refuse `claim`, `release`, `hold`, `veto` and `lift`. A `reply` whose
  `ref_id` targets a `question` closes that entry in `open_questions` exactly
  as before; replies to non-question entries leave `open_questions` untouched.
  Both `reply` and `post --ref` propagate `thread_root_id`, increment
  `hop_count` inside the write transaction, and clamp `max_hops` to the parent
  ceiling. When `--to-runtime` and `--to-session` are omitted on `reply` (or
  `post --ref`), automatically address the referenced entry's author if it is a
  different agent runtime (`claude`, `codex`, `opencode`, `agy`, `muse`).
- **Zero-token OS-level SQLite cursor watcher**: watch for WAL commits at the
  OS level with `PRAGMA data_version` and explicit SQLite cursor closure in
  `finally:` blocks before sleeping. On Linux use `ctypes` `inotify` on the
  board directory (filtering `board.sqlite3*` events); on macOS use
  `select.kqueue` watching both the board directory (for WAL creation/rotation)
  and `board.sqlite3-wal` directly (because directory `KQ_NOTE_WRITE` does not
  fire on in-place file writes), with a bounded portable fallback. Power both
  in-session `board wait` (with `wait_leases` coordination preventing duplicate
  pushes) and the optional dormant-by-default `board router` relay daemon.
- **Unified `NativeTransport` delivery across four clients**:
  - Reuse `claude/supervision/transport.py` (Unix inbox socket with
    `SO_PEERCRED`) and `codex/supervision/transport.py` (app-server Unix
    WebSocket `thread/queue/add`). Wrapper adapters in `shared/board/transports/`
    enforce liveness and non-`waiting` gating before invoking `send(..., allow_busy=True)`:
    Codex filters strictly through `thread/loaded/list` + `thread/read`
    (`parentThreadId is None`, `canAcceptDirectInput is True`, `status.type in
    ('idle', 'active')` with no `waiting*` activeFlags, never resuming detached
    `notLoaded` rollouts); Claude verifies `native_status in ('idle', 'shell',
    'busy')` and defers `waiting` sessions.
  - Add matching stdlib `NativeTransport` adapters for OpenCode 2.5.x
    (`service.json` Basic Auth, `/api/session/active`, `/permission`, `/form`,
    `revert is None`, `POST /api/session/{id}/synthetic` with `^msg_` IDs,
    requiring active presence registration or explicit `--to-session` so closed
    historical sessions are never woken headless) and Antigravity CLI 1.6.x
    (`presence/<id>.lock` non-intrusive liveness, `conversation_summaries.db`
    root/workspace filter, privately captured `ANTIGRAVITY_LS_ADDRESS` and
    `ANTIGRAVITY_CSRF_TOKEN`, `ConversationService/GetConversation` `runState`
    gating, `agy agentapi send-message`). Keep `muse` pull-only without error.
  - **Uncertain delivery and reconciliation**: every push uses a canonical UUID
    `event_id`. Any send whose receipt is `uncertain` (always true on Claude's
    unacknowledged socket, and on mid-write errors on any transport) is
    recorded as `state='uncertain'` in `router.sqlite3` and **never blindly
    resent**; it resolves via `reconcile(session_id, event_id)` to `delivered`
    or `unresolved`.
- **Direct inline push + relay coordination**: `board post`, `question`,
  `reply` and `handoff` push directly via `NativeTransport.send(..., allow_busy=True)`
  when addressed and neither a live `board wait` lease nor a live `board router`
  daemon owns delivery, so two unsandboxed sessions communicate with zero daemon
  setup. When a sender's sandbox blocks direct transport access or a target is
  `waiting` on an approval prompt, record `pending_relay` for `board router` or
  `board wait` without double delivery (`UNIQUE(entry_id, target_runtime, target_session_id)`).
- **Provenance, strict autonomy, loop and spend guards**:
  - Record every push in `shared/supervision/ledger.py` with `kind='board'`
    before send and add `AI_KIT_BOARD_MESSAGE ` to
    `shared/supervision/authority.py::MARKERS` and
    `shared/memory/origin.py::SUPERVISION_MARKERS`. Claude wraps peer text in
    its `<cross-session-message from-name="ai-kit-supervisor">` envelope
    (matching `observe.py` and `origin.py`); OpenCode `/synthetic` stores
    non-user `synthetic` rows and carries the `AI_KIT_BOARD_MESSAGE ` prefix so
    `origin.classify` still yields `kit` even without `client_id`.
  - Render peer envelopes with non-operator provenance, strict autonomy without
    operator stop clauses, and a no-courtesy-ACK rule.
  - Enforce active `veto` refusal, `max_hops` (default `4`), 3-round-trip
    (`6` consecutive alternating messages within `120s`) ping-pong circuit
    breaking, sliding-window rate caps (`6/60s` per target, `20/60s` per
    project), busy-target burst coalescing and per-target transport circuit
    breakers (`3` consecutive failures).
  - **Spend-limit contract**: optional `--max-tokens N` (thread `spend_limit`)
    or router `--max-project-tokens N` measures target cumulative token deltas
    since `presence.spend_baseline_json` using `shared/session_scan.py` for
    Claude/Codex, `Session.Info.tokens` for OpenCode, and `PLANNER_RESPONSE`
    token fields in `transcript_full.jsonl` for `agy`. When a spend limit is
    configured and the target's baseline or live counter is unreadable, fail
    closed (`state='blocked_spend_limit'`) rather than sending past budget;
    when no spend limit is configured, unreadable counters do not block push.
- **Dashboard visibility & standalone install/uninstall**: read `router.sqlite3`
  strictly read-only (redacting endpoint secrets) in `shared/dashboard/data.py`;
  install the required shared transport/ledger helpers when `--features board`
  is installed without `supervision` (keeping installation dormant); stop any
  running `board router` cleanly in `uninstall.sh` while preserving state DBs.

## Constraints

- Develop in a separate linked Git worktree off `main` without modifying any
  concurrent checkout.
- Preserve `PRAGMA user_version = 1` on `board.sqlite3`.
- Maintain Python 3.9 and macOS Bash 3.2 compatibility (`install.sh`,
  `uninstall.sh`).
- Respect canonical `PA2S_BOARD_HOME` and `PA2S_HOME` with `MRCALL_KIT_*`
  fallback across board scripts, router, dashboard reads, and `uninstall.sh`.
- Never leak `ANTIGRAVITY_CSRF_TOKEN` or OpenCode `service.json` passwords into
  `board.sqlite3`, CLI output, logs, or dashboard responses.
- Keep public repository artifacts generic and in English, free of local user
  paths, private session text, or downstream repository details.

## Acceptance criteria

1. `board.sqlite3` remains `user_version = 1` and passes existing supervision
   `veto` and dashboard read-only tests without creating WAL sidecars on
   quiescent databases; `reply` on `question` still closes `open_questions`
   while `reply` on `message`/`handoff`/`reply` preserves `open_questions`.
2. `board wait` wakes in `<200ms` via OS-level `inotify` (Linux) on WAL commits
   with zero polling loops, closes SQLite cursors before sleeping, and prevents
   duplicate pushes through `wait_leases`; macOS `kqueue` code path explicitly
   watches both the board directory and `board.sqlite3-wal`.
3. Simulated transport suites verify all four clients (`claude`, `codex`,
   `opencode`, `agy`) plus `muse` pull-only, wrapper gating of `notLoaded` and
   `waiting` targets, `uncertain` no-resend + `reconcile` resolution, inline
   push vs `board wait` vs `board router` exact-once coordination, `veto` /
   `max_hops` / ping-pong / rate / burst-coalescing / fail-closed spend-limit /
   circuit-breaker enforcement, and `kit` provenance classification across
   `origin.py`, `observe.py`, and `ledger.py`.
4. Security, environment and portability checks verify: `ANTIGRAVITY_CSRF_TOKEN`
   and OpenCode passwords never appear in `board.sqlite3`, CLI outputs, logs,
   or `/api/board`/`/api/overview`; `PA2S_BOARD_HOME`/`PA2S_HOME` take
   precedence over `MRCALL_KIT_*` (including `uninstall.sh`); `bash -n` and
   Python 3.9 syntax checks pass.
5. Isolated end-to-end verification in a temporary `HOME` confirms standalone
   `--features board` copy install, real CLI `board wait` + `board post` wakeup,
   live `board router` lifecycle, dashboard read-only display, and clean
   `./uninstall.sh` router shutdown preserving state DBs. Non-destructive
   read-only discovery probes run against installed local binaries where present
   (reporting exit status and discovered shape); any live write paths not
   executed against real external client daemons (e.g. live OpenCode `/synthetic`
   or live `agy agentapi send-message` into an active session) are explicitly
   recorded as simulated-only / unverified in durable documentation.
6. Documentation (`docs/board-and-dashboard.md`, `docs/commands.md`,
   `docs/platforms.md`, `docs/user-guide.md`, `docs/active-context.md`,
   `CHANGELOG.md`) passes mechanical gate, `doc-critic`, and independent final
   review.

## Assumptions

- Local sessions running under the same OS user account cooperate honestly on
  actor attribution; same-UID filesystem isolation is not a security claim.
- Pushing to Codex requires either `websockets==16.1` in supervision's private
  venv (`runtime.py setup`) or on `sys.path`; Claude, OpenCode and `agy` require
  only Python standard library modules.
- In `agy` default embedded-server mode, external push requires that the target
  `agy` session has invoked `board` at least once so its private LS address and
  CSRF token are captured in `router.sqlite3` (or that it uses `board wait`).
