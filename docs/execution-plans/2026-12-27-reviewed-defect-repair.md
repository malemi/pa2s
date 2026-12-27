---
status: completed
---
# Repair the verified code-review findings

[Brief](../briefs/2026-12-27-reviewed-defect-repair.md)

## Workstreams

Independent workstreams share the pinned v9.27.0 review and integrate
before release. Each worker owns its source and regression fixtures; the
lead resolves integration and durable documentation.

### D1 — Board delivery state and concurrency (acceptance 1–5)

Owner: board stores, router, watcher, related CLI and messaging tests.
Use the existing board entries and mutable router store. Keep the append-only
board history and support existing router databases with a transactional,
idempotent schema transition if needed. Old receipts remain interpretable.

- Explicit auto metadata authorizes routing; historical passive entries
  remain readable. Preserve one stable automatic destination per entry across
  inline delivery, discovery changes, router passes and recovery. Derive
  existing resolution from recorded receipts; ambiguous historical receipts
  cannot authorize new sends.
- Coordinate waiter registration, initial cursor, filter eligibility, entry
  claiming and consumption with routing so neither a concurrent sender nor
  an expired/dead lease loses or duplicates an addressed entry. Record
  queued/unconsumed work durably. A mismatched filter may not suppress
  delivery; a timed-out waiter does not erase pending work.
- Persist submission identity and ownership before the potential native
  mutation. Reconcile abandoned/unknown claims safely, without taking work
  from a live process or blindly retrying uncertain submissions. Preserve
  explicit terminal/error evidence. Account for preexisting claimed receipts.
- Reserve per-target and per-project capacity atomically at actual submission
  time, including delayed retries and coalesced attempts; preserve veto,
  hop, ping-pong and spend guards. No bypass under concurrent claimers.
- Test the review's passive v9.26 upgrade, duplicate runtime-only resolution,
  actual CLI waiter failure, interrupted send/restart and delayed receipt
  limits using real isolated SQLite stores and fake/controlled native
  transports. Add bounded races at relevant ownership transitions rather
  than broad additional suites. No native model request.

### D2 — Transport boundary and presence (acceptance 6–7)

Owner: HTTP transport construction, OpenCode/agy adapters and presence
logic, transport fixtures. Refuse redirects at the shared validated HTTP
boundary before credentials are forwarded. Test two actual isolated HTTP
listeners with synthetic Auth/CSRF. Preserve error/deferral receipts.

Use existing session discovery, presence and liveness semantics to exclude
stale historical OpenCode registrations from automatic runtime-only routing,
while explicitly addressed sessions retain their documented behavior.
Pruning and discovery must agree. Coordinate the discovery API with D1;
the worker owns adapters/presence rather than delivery-store changes.
Test with a real isolated presence store and fake native service, including
an old registered session and a current eligible session.

### D3 — Environment, installer and release recovery (acceptance 8–10)

Owner: `env-migrate.py`, `install.sh`, `release.sh`,
`shared/doc-end/release.md` and corresponding targeted tests.

- Repair indexed Bash arrays within the existing shell identifier migration
  rules or safely refuse unresolved constructs in preflight. Reproduce the
  actual Bash -eu profile before/after; keep earlier ordinary and ambiguous
  profile behavior and complete preflight across selected files.
- Retain the verified extant previous manifest backup when an owned
  destination has been deleted and reinstalled under backup policy. Exercise
  actual install/delete/reinstall/uninstall/restore in a disposable home.
- When the intended tag already exists, verify its exact target locally and
  remotely against intended HEAD before recovery. Inspect publication state
  and distinguish missing Release/required assets from network/API error or
  conflicting tag/content. Retry creation or complete missing assets
  idempotently; keep ambiguous outcomes diagnosable and preserve existing
  unrelated tags/releases. Update the release workflow's retry decision so
  an empty Unreleased section does not strand a partially published version.
  Test actual release command with disposable repositories/bare remote and
  controlled gh failures, including failed create, partial assets, retry,
  wrong commit and unrelated existing release. No external publication in
  tests.

## Verified results

- D1/D2: the combined isolated board, transport, dashboard and path
  migration suite passes 29 checks, including old passive entries, sticky
  selection, actual waiter filter/cursor and failed/partial/interrupted
  stdout handoff, v1/v2 receipt preservation and migration, dead/zombie
  owner recovery, and concurrent/delayed rate reservations. The HTTP
  listener fixture proves zero redirected credential requests; actual
  controlled transport subprocess failures, output decoding and presence
  expiry/prune races pass. Native external sends remain unverified.
- D3: the actual Bash indexed and compound-array profile cases refuse
  before any selected file changes, while canonical/ordinary cases work.
  Isolated install/delete/reinstall/uninstall restores both the file and
  directory backups. The actual release command with disposable remote
  and controlled GitHub CLI verifies interrupted creation/upload/edit,
  exact tag and asset checks, successful retries and conflict refusal.
  Read-only publication status also verifies the real v9.27.0 release.

## Integration, verification and rollback

Review each workstream and the combined source before documentation closure.
Run original targeted board/transport, env migration, installer and release
regressions without repeating the full suite before CI. Live board sends
remain unexercised; native read probes may be reused. All prior passive
board and installed copy/symlink behavior must survive. Review schema
upgrade/older receipt handling and existing router restart requirements.

The lead reconciles user guide, board/dashboard, release and active-context
contracts, including verified limits. Final review and exact-commit Linux
and macOS CI precede a v9.27.1 patch. Reinstall the published kit and verify
installed CLI paths, preserved databases/backups/cache and cron. Do not
change unrelated running sessions. If a board router is running, verify its
restart requirement and preserve activation/settings. Before new schema or
release mutations, verify preconditions; on failure retain original DB
history/owned state and exact release identity for recovery. No database dump.
