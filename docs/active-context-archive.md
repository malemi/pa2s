## 2026-12-30 — Published progress patch and local installation

[PA²S v9.30.1](https://github.com/malemi/pa2s/releases/tag/v9.30.1) is published at tag commit `e8f324c`. The exact [Linux/macOS CI](https://github.com/malemi/pa2s/actions/runs/52626318307) passes both jobs: 23 shell tests, 1262 Python passes, 28 skips and 778 passing subtests on Linux; all steps pass on macOS. Publication completes with the reviewed release checks and `--skip-tests` to avoid duplicating the exact CI suites.

PA²S emits canonical `PA2S_*` notices, checkpoint and memory envelopes, managed markers, plugin identifiers and environment overrides. Readers preserve predecessor-format hand-offs and message provenance; exact old managed blocks remain migratable. The [upgrade contract](user-guide.md#8-commands-update-troubleshoot--uninstall) includes shell/cron migration, retained assets and registrations, copy/symlink installation and mixed-version writer exclusion. The maintainer’s copy installation is v9.30.1 with all four clients and a running dashboard. Automatic memory registration is present for Claude Code and OpenCode. Codex trust is recorded but the current definitions need review in `/hooks`. Antigravity hooks are dormant.

## 2026-12-29 — Release, local installation and site verification through v9.30.1

PA²S emits canonical `PA2S_*` notices, checkpoint and memory envelopes, managed markers, plugin identifiers and environment overrides. Readers preserve predecessor-format hand-offs and message provenance; exact old managed blocks remain migratable. The [upgrade contract](user-guide.md#8-commands-update-troubleshoot--uninstall) includes shell/cron migration, retained assets and registrations, copy/symlink installation and mixed-version writer exclusion. The maintainer’s copy installation is v9.30.0 with all four clients, active memory for Claude Code, Codex and OpenCode, and dormant Antigravity hooks. The refreshed Codex definitions require normal `/hooks` review.

The [first preserving upgrade repair](execution-plans/2026-12-29-first-preserving-upgrade.md#progress) is published in v9.29.1. The real local preserving upgrade from v9.28.0 completes after the dashboard and a lingering board-reader timer are stopped. Native Codex sessions verify `doc-create`, ordinary documentation-only closure with independent critic approval, and an explicit fresh-session handoff round trip. The local memory advisory includes unfamiliar Claude Code record types; content-loss impact is unverified.

The reviewed human-first UX program is published in v9.29.0. [Maintenance](user-guide.md#8-commands-update-troubleshoot--uninstall) includes the offline read-only `pa2s status`, preserving copy update, and concise installer help. Natural save/resume and recorded-decision discovery have controlled native evidence on Claude Code, Codex and Antigravity CLI ([memory](memory.md#the-checkpoint)); OpenCode has installed/fixture evidence. A native one-lead board exchange with two peers and a native dashboard terminal-recovery and browser-login journey passed in their measured Linux configurations ([board and dashboard](board-and-dashboard.md)). The public [Pages deployment](https://github.com/malemi/pa2s/actions/runs/52350042174) matches tested HTML and live browser controls.

The [supervision project-root repair](execution-plans/2026-12-28-supervision-project-root-validation.md) aligns task project identity with the effective board resolver. Invalid Git ancestors cannot redirect a task, and existing incorrectly stored identities require explicit operator-provided correction. Six installed copy/symlink feature configurations pass the actual controlled-runtime VETO, lift and recovery journey; the original default `/tmp` regression passes with the foreign marker untouched. The renewed retained-update repair at `e84b4af` verifies the supervision resolver and cron dependencies together and preserves the package and cron when a required member cannot be verified. Actual tagged partial updates, the dashboard test boundary, explicit v9.24.0 supervision recovery and an independent retained symlink runtime/dashboard/uninstall journey pass. The renewed development plan and independent final closure are complete at `4c6ca69`. The official v9.29.0 tag archive, installed by the attached bootstrap, provides the verified supervision module bytes and both malformed-marker project identity checks pass offline.

The opt-in [board and dashboard](https://github.com/malemi/pa2s/blob/main/docs/board-and-dashboard.md)
support local coordination and reactive cross-provider peer messaging across
five clients (`claude`, `codex`, `opencode`, `agy` push-capable; `muse`
pull-only). `board.sqlite3` remains schema `v1` append-only while sibling
`router.sqlite3` schema v2 tracks presence, filtered `wait_leases`, receipts,
submission attempts and circuit breakers. Automatic delivery fixes a target
once resolved, requires explicit auto metadata, persists claims before native
submission, and retains an unresolved receipt for ambiguous outcomes.
`board wait` uses Linux `inotify` / macOS `kqueue`, and `board router`
installs dormant with loop, rate, `veto`, and fail-closed token-spend guards.
Stop previous-version board router/wait processes and finish in-flight
pushes before a writer transactionally upgrades v1 router state. The public README,
site and [two-session walkthrough](user-guide.md#make-two-agents-talk)
explain board-only dialogue using two copyable chat prompts. Those exact prompts
completed an exchange with real Codex 0.180.0 and Claude Code 2.1.357 headless
sessions on Linux, with two `delivered` wait receipts. The public site serves the reviewed page, with desktop and mobile browser
checks and exact published-byte verification. The interactive TUI was not separately exercised.
Standalone `--features board` installs ledger and native transport helpers
without `supervision/store.py`, and dashboard `/api/board` projects redacted
router/presence/delivery state strictly read-only. Dashboard supervision
actions require the separate supervision feature. The installed browser flow
through login, preview, launch, logout and uninstall has Chromium coverage
against a simulated Codex server. Kit cron changes and dashboard launches share
a per-user lock. An overlapping mutation returns a busy error.

The [maintenance recovery UX](execution-plans/2026-12-29-maintenance-recovery-ux.md) exposes dashboard, board, recall and maintenance recovery at the public launcher and bootstrap. Isolated genuine v9.29.1 copy trials verify automatic verified-dashboard suspension and restoration, same-port custom routing, actionable refusal, interrupted launcher and receipt recovery, and legacy-start exclusion during code replacement. The actual published preserving update through the installed `pa2s update --yes` on the maintainer’s four-client v9.29.1 copy completes while its dashboard is running; `pa2s status` confirms v9.30.0 ready, the dashboard has a new PID at its original port and home, and its loopback HTTP root returns 200. No manual service stop or start is used. A separate same-version preserving reinstall also completes. The v9.30.1 progress patch reports each client and phase plus ten-second elapsed-time messages. Real preserving bootstrap apply in an isolated copy and the actual published preserving dry-run against the maintainer’s v9.30.0 installation both pass; the live dashboard retains its exact process identity during the preview. The installed v9.30.0 launcher downloads this patch on its next `pa2s update`.

## 2026-12-29 — v9.29.1 state before publication

[PA²S v9.29.0](https://github.com/malemi/pa2s/releases/tag/v9.29.0) is published on 2026-12-29 at tag commit `1b3ad4e`. The exact [Linux/macOS CI](https://github.com/malemi/pa2s/actions/runs/52413278528) passes both jobs. Linux reports 23 shell tests passed, 1229 Python passes, 28 skips and 748 passing subtests. All 14 macOS steps pass. The normal local release gate passes on the same commit, and the actual attached bootstrap and uninstaller match their published digests. An isolated genuine release install validates 34 selected asset identities, eight offline commands and removal of all 82 manifest-owned assets while preserving foreign state ([publication evidence](execution-plans/2026-12-28-human-first-cli.md#progress)). The four development plans and independent closures are complete.

The actual first preserving v9.29.0 bootstrap preview against the maintainer's current-root v9.28.0 copy installation refuses with an inconclusive selection. The [repair](execution-plans/2026-12-29-first-preserving-upgrade.md) recovers verified legacy dashboard selections across reviewed permission variants and superseded child ownership, and separates active-service preview guidance from strict apply quiescence. The renewed exact candidate `d2ffac3` completes the actual live preserving preview with all four retained groups, 219 planned assets, dashboard apply preconditions and no installed writes. The running dashboard keeps its identity; five concurrent memory metadata changes occur while the preview's host mount is read-only. The genuine earlier receipt-bearing `022` isolated upgrade at `d2ffac3` passes, including exact restoration after deliberate receipt deletion; the full `022` at `98b4f0d` and uneven `002` at `1586f11` pass their measured paths. The renewed development plan and independent final closure are complete at `969a3d8`; exact new publication gates remain pending.

- Publish v9.29.1 for the [first preserving upgrade repair](execution-plans/2026-12-29-first-preserving-upgrade.md). Renewed independent development closure passes. Freeze the exact new release candidate, require Linux/macOS CI and full normal local release gates, verify the published official bootstrap/archive through an actual isolated upgrade and repeat the actual public live read-only preview without operator action (op-1e4f4320cd, op-76f5553324, op-c933dcc25b, op-ef2445ee28, op-34475b5ee0, op-f503b88f54, op-b841933d79).

## 2026-12-29 — v9.30.0 maintenance and v9.30.1 progress candidate

[PA²S v9.30.0](https://github.com/malemi/pa2s/releases/tag/v9.30.0) is published at tag commit `16e8af8`. The exact [Linux/macOS CI](https://github.com/malemi/pa2s/actions/runs/52581343694) passes both jobs: 23 shell tests, 1261 Python passes, 28 skips and 778 passing subtests on Linux; all steps pass on macOS. Publication completes with the reviewed normal release checks and `--skip-tests` to avoid duplicating the exact CI suites.

The [maintenance recovery UX](execution-plans/2026-12-29-maintenance-recovery-ux.md) exposes dashboard, board, recall and maintenance recovery at the public launcher and bootstrap. Isolated genuine v9.29.1 copy trials verify automatic verified-dashboard suspension and restoration, same-port custom routing, actionable refusal, interrupted launcher and receipt recovery, and legacy-start exclusion during code replacement. The actual published preserving update through the installed `pa2s update --yes` on the maintainer’s four-client v9.29.1 copy completes while its dashboard is running; `pa2s status` confirms v9.30.0 ready, the dashboard has a new PID at its original port and home, and its loopback HTTP root returns 200. No manual service stop or start is used. A separate same-version preserving reinstall also completes. Progress reporting for each client and phase, including a ten-second elapsed-time message, is verified through a real preserving bootstrap fixture and awaits the patch release.

## 2026-12-29 — v9.29.1 installation and v9.30.0 candidate

[PA²S v9.29.1](https://github.com/malemi/pa2s/releases/tag/v9.29.1) is published on 2026-12-29 at tag commit `1cea62d`. The exact [Linux/macOS CI](https://github.com/malemi/pa2s/actions/runs/52541104971) passes both jobs. Linux reports 23 shell tests passed, 1250 Python passes, 28 skips and 766 passing subtests. All 14 macOS steps pass on Apple Bash 3.2.57 and system Python 3.9.6. At the operator's request to avoid repeated tests, the duplicated local shell and Python suites are deferred using `release.sh --skip-tests` after the exact CI pass. All other normal release checks and publication status pass. Both attached scripts match their expected release digests, and the independent official archive check verifies 577 tracked member identities, including file bytes, symlinks and executable bits. All five development plans for these releases and their independent closures are complete.

PA²S emits canonical `PA2S_*` notices, checkpoint and memory envelopes, managed markers, plugin identifiers and environment overrides. Readers preserve predecessor-format hand-offs and message provenance; exact old managed blocks remain migratable. The [upgrade contract](user-guide.md#8-commands-update-troubleshoot--uninstall) includes shell/cron migration, retained assets and registrations, copy/symlink installation and mixed-version writer exclusion. The maintainer’s copy installation is v9.29.1 with all four clients; its preserved dashboard is running and Codex hooks are trusted in the native `/hooks` interface.

The [maintenance recovery UX](execution-plans/2026-12-29-maintenance-recovery-ux.md) exposes dashboard, board, recall and maintenance recovery at the public launcher and bootstrap. Isolated genuine v9.29.1 copy trials verify automatic verified-dashboard suspension and restoration, same-port custom routing, actionable refusal, interrupted launcher and receipt recovery, and legacy-start exclusion during code replacement. The maintainer installation awaits publication of this change.

## 2026-12-29 — Previous installation and preserving preview

PA²S emits canonical `PA2S_*` notices, checkpoint and memory envelopes, managed markers, plugin identifiers and environment overrides. Readers preserve predecessor-format hand-offs and message provenance; exact old managed blocks remain migratable. The [upgrade contract](user-guide.md#8-commands-update-troubleshoot--uninstall) includes shell/cron migration, retained assets and registrations, copy/symlink installation and mixed-version writer exclusion. The maintainer's full copy installation remains at v9.28.0, unchanged by release verification: installed help contains no old product names, global Codex and Antigravity blocks and OpenCode memory plugin are canonical, an existing predecessor hand-off still resumes, and supervision's existing private runtime has the canonical ownership marker. The old default roots are absent; the earlier directory migration preserved local databases and ownership records and moved 12 downstream repository paths ([results](execution-plans/2026-12-27-installed-path-migration.md#results)). Restart open clients; Codex requires normal hook re-trust when definitions change.

The [first preserving upgrade repair](execution-plans/2026-12-29-first-preserving-upgrade.md#progress) is published in v9.29.1. The actual public latest-release bootstrap preserving dry-run against the maintainer’s v9.28.0 copy installation exits 0 with all four retained groups, 219 planned assets and explicit dashboard apply preconditions. It changes no manifest, owned files, activation, cron, configuration or runtime metadata, and the active dashboard keeps its process identity. The actual official bootstrap upgrades an isolated genuine v9.28.0 installation extracted with normal `022` permissions. All 81 selected installed identities and receipt entries match v9.29.1, installed status reports ready, activation, backups, user and foreign state survive, and first and second previews make no writes. The earlier receipt, permission, and interrupted-update evidence and limits are in the [maintenance guide](user-guide.md#8-commands-update-troubleshoot--uninstall) and the completed repair plan. The live installation has only been previewed.

## 2026-12-29 — v9.29.0 state before publication

[PA²S v9.28.0](https://github.com/malemi/pa2s/releases/tag/v9.28.0) is published with Linux/macOS CI passed. PA²S emits canonical `PA2S_*` notices, checkpoint and memory envelopes, managed markers, plugin identifiers and environment overrides. Readers preserve predecessor-format hand-offs and message provenance; exact old managed blocks remain migratable. The [upgrade contract](user-guide.md#8-commands-update-troubleshoot--uninstall) includes shell/cron migration, retained assets and registrations, copy/symlink installation and mixed-version writer exclusion. The maintainer's full copy installation is refreshed: installed help contains no old product names, global Codex and Antigravity blocks and OpenCode memory plugin are canonical, an existing predecessor hand-off still resumes, and supervision's existing private runtime has the canonical ownership marker. The old default roots are absent; the earlier directory migration preserved local databases and ownership records and moved 12 downstream repository paths ([results](execution-plans/2026-12-27-installed-path-migration.md#results)). Restart open clients; Codex requires normal hook re-trust when definitions change.

The reviewed human-first UX program is integrated on `main` at `49cfb29`. [Maintenance](user-guide.md#8-commands-update-troubleshoot--uninstall) includes the offline read-only `pa2s status`, preserving copy update, and concise installer help. Natural save/resume and recorded-decision discovery have controlled native evidence on Claude Code, Codex and Antigravity CLI ([memory](memory.md#the-checkpoint)); OpenCode has installed/fixture evidence. A native one-lead board exchange with two peers and a native dashboard terminal-recovery and browser-login journey passed in their measured Linux configurations ([board and dashboard](board-and-dashboard.md)). The public [Pages deployment](https://github.com/malemi/pa2s/actions/runs/52350042174) matches tested HTML and live browser controls. The exact [Linux/macOS CI](https://github.com/malemi/pa2s/actions/runs/52360907801) passes both jobs. All three plans have completed their independent closure gates, and the v9.29.0 release notes are prepared.

The [supervision project-root repair](execution-plans/2026-12-28-supervision-project-root-validation.md) aligns task project identity with the effective board resolver. Invalid Git ancestors cannot redirect a task, and existing incorrectly stored identities require explicit operator-provided correction. Six installed copy/symlink feature configurations pass the actual controlled-runtime VETO, lift and recovery journey; the original default `/tmp` regression passes with the foreign marker untouched. The renewed retained-update repair at `e84b4af` verifies the supervision resolver and cron dependencies together and preserves the package and cron when a required member cannot be verified. Actual tagged partial updates, the dashboard test boundary, explicit v9.24.0 supervision recovery and an independent retained symlink runtime/dashboard/uninstall journey pass. The renewed development plan and independent final closure are complete at `4c6ca69`; exact release gates remain pending.

- Publish the coordinated v9.29.0 human-first UX release ([maintenance](execution-plans/2026-12-28-human-first-cli.md), [continuity](execution-plans/2026-12-28-conversational-continuity-and-coordination.md), [lifecycle](execution-plans/2026-12-28-conversational-documentation-lifecycle.md)). Exact integrated UX CI, published-page checks and all four development closures pass, including the renewed supervision compatibility and dashboard-test repair. Freeze the reviewed release candidate, require exact release Linux/macOS CI and full local release gates, then publish and verify the actual attached archive. The reviewed CI allocation recovery permits standard macOS runner choice and a diagnostic macOS-only run after Linux passes on the same release commit (op-8307f7d995).

## 2026-12-28 — Integrated CI awaiting final results

The final gate uses the [Linux/macOS CI](https://github.com/malemi/pa2s/actions/runs/52360907801) with an alternate hosted Mac runner after two allocation failures.

## 2026-12-28 — Dashboard process identity before the continuity program

- `watchdog-cli` and `watchdog.py` find no worker on OpenCode 2, and `dashboard stop` leaves the server running where `/proc` is missing, as on macOS ([backlog](harness-backlog.md)).

## 2026-12-28 — Closure evidence before the conversational lifecycle program

Missing or incompatible kit helper diagnostics in session workflows supply the [published update command](documentation-harness.md#profile-and-version-handshake); a repository protocol upgrade remains explicit. Closing a session with `doc-end` takes about 10 KB of instructions, takes no hand-written JSON, and settles each open operator message of that session: in a document, as nothing durable, or left open with its reference in this file ([contract](documentation-harness.md#reconciliation-evidence-and-baseline)). One development closure with a release ran natively on Claude Code; the other clients are checked by installed content only ([runtime support](harness-runtime-support.md#closure)).

## 2026-12-28 — Handoff state before conversational continuity

Session recording and `recall` ([contract](memory.md)) are active on the maintainer's machine for Claude Code, Codex, and OpenCode (`recall status`), with Codex running hooks once trusted. Hand-offs are written only through `ai-new` ([retirement plan](execution-plans/2026-12-17-retire-automatic-checkpoint.md)), and a new session receives an earlier hand-off only through `ai-resume`. The `Ask` rule for finished-tag mentions in a hand-off remains untried ([results](execution-plans/2026-12-26-hand-offs-for-the-next-agent.md#results)). The [memory plan](execution-plans/2026-12-06-session-recall.md) is closed: whether memory improves results is unmeasured. Hooks use best-effort exit-0 wrappers, and `doc-check.py --startup` surfaces `advisories.memory`. Explicit `ai-new`/`ai-resume` handoffs have native evidence on Claude Code, Codex and Antigravity CLI (OpenCode real-model round trip unverified); `get.sh` / `install.sh` keep `memory` dormant by default ([platform register](platforms.md)).

## 2026-12-27 — Installed path migration state before canonical identifier closure

The canonical environment overrides use `PA2S_*`, with legacy alias fallback and a [migration utility](user-guide.md#8-commands-update-troubleshoot--uninstall) for shell profiles, current shell values and verified kit cron assignments. The exact predecessor v9 managed block with current paths remains compatible. The kit uses the `pa2s` configuration, state and data roots ([upgrade contract](user-guide.md#8-commands-update-troubleshoot--uninstall)). A verified prior-installation upgrade preserves the local databases, ownership and backup records, settings and hook registrations. The old default roots are absent on the maintainer’s machine, and the 12 canonical downstream repositories use the new path ([results](execution-plans/2026-12-27-installed-path-migration.md#results)). The copy bootstrap can also convert verified source-backed legacy symlink assets, including omitted retained features, to standalone copies, as verified by the [archive upgrade test](execution-plans/2026-12-27-legacy-symlink-bootstrap-and-upgrade-guidance.md#verified-results). Existing Codex hooks require the client’s normal re-trust flow for their changed commands.

## 2026-12-26 — Memory and token-reminder plans before their closure

Session recording and `recall` ([contract](memory.md)) are active on the maintainer's machine for Claude Code, Codex, and OpenCode (`recall status`), with Codex running hooks once trusted. The [memory plan](execution-plans/2026-12-06-session-recall.md) has completed M1–M3 (`tests.test_session_recall_native_v2`), not M4–M7, and its automatic checkpoint request is retired: hand-offs are written only through `ai-new` ([retirement plan](execution-plans/2026-12-17-retire-automatic-checkpoint.md)); hooks use best-effort exit-0 wrappers, and `doc-check.py --startup` surfaces `advisories.memory`. Explicit `ai-new`/`ai-resume` handoffs have native evidence on Claude Code, Codex and Antigravity CLI (OpenCode real-model round trip unverified); `get.sh` / `install.sh` keep `memory` dormant by default ([platform register](platforms.md)), and automatic continuity at every start stays open.

- Memory plan: finish M4 auto-continuity text/checks before remaining M4–M7 (M5 waits for operator spend limit).
- Complete native verification for [supervisor token reminder](execution-plans/2026-10-27-supervisor-token-reminder.md); keep downstream profile orientation, migration, verification bindings, and model-resolution refreshes explicit.

## 2026-12-27 — Automatic model refresh pending

- The [model selection plan](execution-plans/2026-12-16-unified-role-model-selection.md) continues with automatic model refresh (op-51fa323b94).

## 2026-12-27 — Installed-directory migration pending

- The [model selection plan](execution-plans/2026-12-16-unified-role-model-selection.md) continues with automatic model refresh; the installed-directory migration precedes that work (op-51fa323b94, op-7904e604cd, op-5e7d7bb72d).

## 2026-12-27 — Superseded role selection limit

- Deterministic runtime interception does not cover whole-lifecycle bypasses, `doc-critic` read boundaries, routed session-memory skips, or `nr` misuse; OpenCode plugin notifications (`2.5.0`) and OpenCode 1 remain unverified, and Claude `execute` at low/medium sits below its coding floor.

## 2026-12-26 — Finished-tag references in a hand-off

They are written for the agent that comes next ([contract](memory.md)); a Codex session resumed one natively and began its first step without a question once two mentions of a finished tag were removed by hand; with them, it moved the branch to the tag. The rule added to `Ask` for that case is untried ([results](execution-plans/2026-12-26-hand-offs-for-the-next-agent.md#results)).

## 2026-12-17 — Supervision and dashboard release preparation

The supervision controller, debugger role, opt-in shared `board`, and opt-in local `dashboard` ([board-and-dashboard](board-and-dashboard.md), [delivery plan](execution-plans/2026-12-16-shared-board-and-dashboard.md), [v9.16.1 hardening plan](execution-plans/2026-12-16-v9161-hardening-and-docs.md)) ship on `main`. Python observes Codex and Claude Code across same-runtime or mixed schema-3 bindings (`target_runtimes`), checks board `veto` markers before `intervene` and convergence interventions (`review.deliver()`), enforces `operator_channel: {"kind": "dashboard"}` via `POST /api/supervision/park-reply`, keeps a trigger clock, preserves `retired_spend`, uses per-target `target_since` worker windows, measures `tokens`-only spend across mixed runtimes, validates tasks/targets before probes, stages SQLite/ledger claims atomically (`staged_replace_claims`/`staged_release_many`) across `block`/`resume`/`detach`, invalidates in-flight convergence reviews on fence changes, requires non-stale `allowance` snapshots (`value: null` + `unknown` when readings vanish), deduplicates pre-`v9.16.1` Claude messages, and logs every kit message (`supervision.md`). Schema 1 (read/stop-only) and Schema 2 (single-runtime) roots keep their existing contracts without forced migration. Opt-in `board` isolates peer SQLite (`0700`/`0600`, `fcntl.flock`, `recursive_triggers=ON`, `mode=ro`/`immutable=1`, canonical repo resolution); opt-in `dashboard` binds `127.0.0.1` (bearer auth, `SameSite=Strict`, `X-PA2S-CSRF`, strict `textContent` CSP, corrupt JSON / store error degradation, isolated temp-ledger preview, pre-probe validation + cron rollback, supervision `websockets==16.1` venv isolation, single-instance flock, `uninstall.sh` shutdown). Deterministic CLI/HTTP/install suites, local replays, passive Codex 0.169.0 reads, a Claude 2.1.323 adapter probe, and non-spawning CLI probes (`claude` 2.1.323, `codex` 0.177.4) pass with no live cron/supervisor active; role contract: [roles README](../shared/roles/README.md#diagnostic-handoff).

- Release `Unreleased` (`CHANGELOG.md`) as `v9.16.1` via `shared/scripts/release.sh` after M3/M5 reviews, `doc-critic`, and final review.

## 2026-12-16 — v9.16.1 snapshot compaction

Historical notes archived verbatim from `docs/active-context.md`:

- A checkpoint is recorded from a real Claude Code session (2026-12-09, `missing_fields_json: []`); OpenCode's own round trip with a real model is still unobserved. Its mid-turn request on Claude Code is off: the API refused both real trials. Its frequency waits for M5.
- The OpenCode memory plugin is verified with a real model in isolated homes only; in the maintainer's installation it imported one headless session whose model call failed.
- The controller repair is merged into `main` without a native trial
  conclusion; its [plan](execution-plans/2026-11-14-supervision-controller-repair.md)
  is failed. Never observed on live sessions: the challenge on a park requested by a convergence review, a spend
  ceiling with its stop, and the conclusion of a task. `turn/interrupt` on a live
  Codex turn is unverified.
- The critic's documentation read boundary in the shipped build has no native
  trial evidence; native evidence covers the M2 prototype and the pre-repair
  integrated-v2 build. The operator waived a further native matrix.
- The tested Claude 2.1.280 print configuration fails startup/documentation
  migration requirements: router-created files exceed limited task scope, and
  documentation edits encounter the scope guard. Instruction loading also
  depends on coexistence settings; do not infer support from the version alone.

## 2026-12-16 — Displaced board, dashboard, and cross-runtime supervision probe notes

Deterministic CLI/HTTP/install suites, isolated XDG
install/board/dashboard/uninstall trials, local supervision replays, passive
Codex 0.169.0 reads, a Claude 2.1.323 adapter probe, and non-spawning CLI probes
(`claude` 2.1.323 and `codex` 0.177.4 `supports_interrupt`, `codex app-server`
`initialize`) pass;

- `agy` and `muse` support shared skills and opt-in `board` (`--runtime`/`--session-id`), without `recall` readers or runtime hooks in the current repository.
- Live mixed-runtime peer turns remain unexercised end-to-end: non-spawning probes check `claude` 2.1.323 and `codex` 0.177.4 `supports_interrupt` and `codex app-server` `initialize`, while `thread/list` in the sandboxed probe and Claude transcript reads without an active root session fail explicitly.

## 2026-12-16 — Shared board, cross-runtime supervision, and dashboard delivery

Prior to closure of [the shared board and dashboard plan](execution-plans/2026-12-16-shared-board-and-dashboard.md):

Python observes Codex and Claude Code sessions, keeps a trigger clock, measures closures
and spend, records every kit message in an account ledger, and refuses results,
sends and parks its records do not support; `supervision.md` states what it
enforces and what a model judges. Deterministic suites through the real CLI, three
local replays of recorded runs, passive native reads of Codex 0.169.0 sessions and
a live probe of the Claude adapter on Claude Code 2.1.323 are verified. The native trial provides no evidence of lower lead spend or independent error detection. No
supervision cron entry or supervisor session remains.

## 2026-12-14 — Displaced agy probe, M1-M3 seal, and Codex trial notes

Antigravity CLI
is verified natively in isolated probe homes (`agy 1.5.30`, `tests/memory_agy_native.py`, requiring
disposable `--auth-home` / `AGY_PROBE_AUTH_HOME` credentials outside live `$HOME`; see
[runtime support](harness-runtime-support.md) for output symlink guards and atomic `summary.json`
replacement against hard links) and is not installed from this worktree over live `$HOME`.

The
[memory plan](execution-plans/2026-12-06-session-recall.md) has completed M1 to M3 (inputs
frozen, baseline sealed: `python3 -m unittest tests.test_session_recall_native_v2`), not M4
to M7.

- Antigravity CLI (`agy 1.5.30`) native verification ran in isolated probe homes on Linux using
  `AGY_CLI_AUTO_COMPACT_OVERRIDE` for lowered compaction probes; `AGY_DEFAULT_WINDOW` (200,000
  tokens) is the kit's fallback for checkpoint thresholds, while Antigravity CLI's server-default
  compaction point and long multi-session degradation remain unobserved.

The retained native trials produced no hand-off through that hook.

## 2026-12-14 — Displaced supervision and bypass verification notes

Deterministic suites through the real CLI, three
local replays of recorded runs, passive native reads of Codex 0.169.0 sessions and
a live probe of the Claude adapter on Claude Code 2.1.323 are verified. The native trial provides no evidence of lower lead spend or independent error detection.

- The critic's documentation read boundary in the shipped build has no native
  trial evidence; native evidence covers the M2 prototype and the pre-repair
  integrated-v2 build. The operator waived a further native matrix.

- Whole-lifecycle bypass remains possible. The deliberate native bypass still
  completed without evidence creation or an independent runtime denial.

## 2026-12-14 — Displaced session-recall trial notes

A checkpoint is recorded from a real Claude Code session (2026-12-09, `missing_fields_json: []`); OpenCode's own round trip with a real model is still unobserved. Its mid-turn request on Claude Code is off: the API refused both real trials. Its frequency waits for M5.

The OpenCode memory plugin is verified with a real model in isolated homes only; in the maintainer's installation it imported one headless session whose model call failed.

## 2026-12-10 — Session hand-off delivery

M4's first deliverable ships its two commands first: `ai-new` writes the session's hand-off now and
`recall resume [NAME]` / `ai-resume` gives a new session the project's most recent other session
with no session identifier; a real round trip passed on Claude Code and Codex, OpenCode's is not
run. The automatic continuity text at every start is not built. The first [recall benchmark](session-recall.md) scores 17/20 with and without its index.

## 2026-12-06 — Migration staging verification

optional; measured native support is in `harness-runtime-support.md`. Migration
staging now preserves relative sibling links and checks references back into the
target against staged postimages. The migration plan retains the CLI and downstream verification evidence.

## 2026-11-25 — Controller trial and migration verification

A native
trial on a Claude Code lead ran from 2026-11-15 until the operator stopped it on
2026-11-22: the supervision recorded decisions and summarized state, but it
neither reduced the lead's spend nor found the lead's errors on its own.

Eleven CLI regressions and an actual authorized
retirement in a downstream repository pass; the original false-link refusal is
retained. No compatibility-policy, client-configuration or completion-binding change
follows.

## 2026-11-15 — Supervision state before the controller repair

Legacy Codex/Claude supervision and the debugger role are installed locally.
Role-discipline instructions require actual applicable kit agents; native offline
assessment fixtures verify choices, not live correction/compliance. Test-blocker
policy requires distinct-risk test selection and replacement of defective designs
when warranted; native compliance with that policy is unverified. Observation-only
scope remains read-only. Existing task instructions are not migrated by installation.
Current contracts and native adapter limits are in `supervision.md` and
[the role contract](../shared/roles/README.md#diagnostic-handoff).

- The [supervisor token plan](execution-plans/2026-10-27-supervisor-token-reminder.md)
  tracks M2: continuous waste assessment through instructions only.
  Instructions are implemented and installed for Codex and Claude; native
  behavioral verification remains pending. Cron and supervision state are
  unchanged. Hooks and runtime changes are outside this step.

## 2026-11-10 — Supervisor state before test-blocker policy

Role-discipline instructions require actual applicable kit agents; native offline
assessment fixtures verify choices, not live correction/compliance. Observation-only
scope remains read-only. Existing task instructions are not migrated by installation.

## 2026-11-06 — Retained supervision delivery observation

A real
PROBLEMI3 turn classified as report-only caused an automatic corrective delivery
to the exact lead.

## 2026-11-01 — Controller work pointer

The local-mode plan tracks implementation, installed verification and activation.

## 2026-10-30 — Mandatory protected deployment superseded

Protected Codex goals add a separate Python controller with root-owned state,
reviewed executable acceptance and distinct agent/verifier OS identities. Isolated
installed CLI/socket checks cover continuation, acceptance, restart and authority
boundaries. Ordinary installation is dormant; no live protected service or session
migration is activated. Current root-capable `mal` sessions are not protected.
Systemd activation and live-model judgment remain unverified. Setup, supported
limits and recovery are in `supervision.md#protected-goals`.


## 2026-10-30 — State snapshot before protected goal delivery

Persistent Codex and Claude supervision is implemented and installed locally
without automatic activation. Check counts are uncapped unless explicitly limited; health checkpoints
do not revoke execution authority. Policy requires waking idle connected leads,
retaining unresolved failures and respecting operator boundaries. Observation-only
scope stays read-only. Native Claude transport is verified on Linux 2.1.296 using
an isolated local model fixture; supervisory judgment remains unverified.
Delivery uncertainty and later confirmation remain separate audit observations.
The contract and measured limits are in `supervision.md`.
TEST-SUPERVISOR2 stays detached and unchanged. The operator creates TEST-SUPERVISOR3;
this lead observes it externally in read-only mode after confirming its identity.
Existing task instructions are not migrated by installation.

Supervisor source instructions check actual use of all applicable installed kit
roles and require evidenced corrections through the lead, followed by result
verification. Twelve native Codex offline assessment fixtures pass; live role
correction/compliance and Claude judgment remain unverified. The role policy
is installed for Codex and Claude; cron and user configuration settings are preserved.

This repository runs harness v9: one managed protocol block in root AGENTS.md,
no repository CLAUDE.md, compact startup checks, deterministic migration
(`doc-migrate.py`), and task-bound completion evidence (`doc-check.py
--completion`). The checker can refuse stale or missing results when invoked.
It cannot force a client to invoke the lifecycle or authenticate an agent's
judgment.

The operator's installed commands, skills and checker run v9.

Kit sources resolve filesystem skills from catalog declarations, with only
required, present local overrides. Nine CLI/install cases cover source selection,
CS symlinks and template delivery; model obedience remains unverified. The
installed helper matches the source and resolves the declared doc-start entry;
complete client instruction refresh remains unverified. Source-linked instruction
assets follow the checkout; installation limits belong in the harness contract.

The meta-repository, Desktop, kernel and support clone now have v9 profiles;
other downstream repositories still declare v8, v3 or no profile. Each target's
profile and current startup output determine its own prerequisite. The ancestor
meta-repository CLAUDE.md is absent; this resolves that recorded shadowing cause
without establishing new native-client compatibility.

Installed doc-create upgrades require no runtime compatibility report or escape
flag. Supplied reports remain strictly validated; ordinary layout migration
records compatibility as not evaluated. Routine local documentation repairs
belong to the authorized upgrade. Installed leaf/meta CLI fixtures cover
upgrade, clean checker, exact rollback, scoped refusals and opaque child data;
native client compatibility remains deferred. Release regression suites pass.
Customized CLAUDE migration offers a concrete preservation proposal and explicit
exact-file adoption consent, with original bytes/mode retained for rollback.
Authorization waits remain pending tasks rather than terminal refusals.

Current client/configuration support boundaries and historical measurements
are documented in `harness-runtime-support.md`.

The `debugger` role is generated for all three clients. Isolated native Codex
acceptance demonstrates actual-data causal diagnosis without fixture edits;
Claude/OpenCode checks cover profiles and installation only. The operator's installation
contains the generated role profiles; existing sessions need discovery refresh. Scope and measured limits are in
[the role contract](../shared/roles/README.md#diagnostic-handoff).

Codex custom roles inherit the session model; Claude and OpenCode roles follow
`/ai-budget`. Generated agents carry the shipped final-answer re-read checklist;
private reasoning is not observable. Installed-client verification and its
limits remain in the corresponding durable contracts.

Mandate-completion instructions are installed for Codex leads and all five
physical role profiles; the operator-owned global instructions are preserved.
Generated kit agents receive the same bounded decision before yielding. Nine
isolated native Codex CLI cases pass with real output/check evidence and
legitimate-stop cases; causal improvement and long-session reliability remain
unestablished. Ordinary Claude leads are outside the new route. Source-linked
Claude/OpenCode instruction assets reflect the same source. Entry points,
restart guidance and measured limits are in `reread-guard.md`.

Release versions are recorded in CHANGELOG.md and matching Git tags. Native
compatibility verification remains explicitly deferred. Mandatory migration
prerequisites are superseded by the shipped upgrade UX; report acquisition is
optional. Release requires separate task authorization. The gate
enforces `HARNESS_VERSION` against the newest release tag's major in the
installed checkout, with a named advisory for an in-flight release.

Scope guard is accepted with its documented measured limits; further native
acceptance trials are waived. Verification warnings read required command
receipts for an explicitly selected task and never block a session. The CLI,
registration roundtrips and real adapter callbacks have focused acceptance
evidence. Installed notification adapters remain dormant on all three clients;
native display and Codex hook trust are unverified.

Automatic av is disabled. Doc-harness installation removes its owned hooks and
OpenCode plugin registration on selected runtimes, without installing that
plugin's dependencies. Manual av remains available. Registration retirement
preserves foreign hooks and history; already loaded native sessions may need
restart. Current ownership and verification limits belong in
`runtime-completion.md`.

## 2026-10-27 — Regression status before release verification

native client compatibility and broad regression suites remain deferred.

## 2026-10-27 — Supervision before release preparation

Persistent Codex and Claude supervision is implemented in the working tree and
unreleased.

## 2026-10-27 — Supervision before optional-cap installation

Persistent Codex supervision is implemented in the working tree and unreleased.
The installed skill and completion policy assign result ownership to the supervisor: wake idle
connected leads, verify progress, preserve operator constraints and actual pauses.
Explicit observation-only scope remains read-only. Instruction delivery and
scenario checks do not establish reliable native completion behavior.
Native transport supports finite 64 MiB responses; verified activation timing
does not certify supervisory judgment. Prior oversized-read, timing and
observation failures remain retained. Live task records require their own
mandate reconciliation; changing skill files does not migrate existing tasks.
The contract and measured limits are in `supervision.md`.

## 2026-10-27 — Supervision before Claude extension

Persistent Codex supervision is implemented in the working tree and unreleased.
Omitted/null check caps are uncapped; explicit finite caps remain binding.
Assessment expiry is a health checkpoint that retains execution authority.
Installed policy assigns result ownership: wake idle connected leads, verify
actual progress, retain failures and respect operator constraints. Reviewer and
worker deadlines must not be invented. Observation-only scope stays read-only.
The CLI and deterministic protocol fixtures establish runtime mechanics; reliable
native supervisory judgment remains unverified. Transport, timing and observation
failures remain retained. Existing task instructions are not migrated by install.
TEST-SUPERVISOR2 stays detached and unchanged. The operator creates the next
session TEST-SUPERVISOR3 from the prepared mandate/configuration prompt; this lead
observes it externally in read-only mode after confirming its native identity. The contract and
measured limits are in `supervision.md`.


## 2026-10-27 — Supervision activation before mandate correction

Persistent Codex supervision is implemented in the working tree and unreleased.
The native transport reads the complete PROBLEMI2 history with a finite 64 MiB
receive ceiling; large-read, reconciliation and over-ceiling tests pass. Its
operator-authorized minute trial is configured for 30 checks of at most 60s,
with a verified 33.30s real cron assessment using the corrected observer. The
first 68.24s cycle and earlier observation gaps remain recorded failures. The stopped target stays stopped. Native control-socket access
is required; long-session supervisory accuracy remains unverified. The contract,
activation path and timeout limits are in `supervision.md`.


## 2026-10-27 — First supervision timing acceptance pending

Persistent Codex supervision is implemented in the working tree and unreleased.
The native transport reads the complete PROBLEMI2 history with a finite 64 MiB
receive ceiling; large-read, reconciliation and over-ceiling tests pass. Its
operator-authorized minute trial is configured for 30 checks of at most 60s.
The first actual cycle exceeded 60s; operational confirmation requires a timely
completed cycle. The stopped target stays stopped. Native control-socket access
is required; long-session supervisory accuracy remains unverified. The contract,
activation path and timeout limits are in `supervision.md`.

## 2026-10-27 — Supervision before large-history activation

Persistent Codex supervision is implemented in the working tree: dormant
installation, minute cron, tasks/memory, bounded native interventions and harness
inspection. CLI/install tests and one native correction fixture pass. Native
control-socket access is required; long-session accuracy remains unverified.
The contract and activation path are in `supervision.md`. No operational
supervision is enabled and this capability has not been released.

## 2026-10-25 — Superseded automatic av

Automatic av replaces the rejected runtime completion certificate in the current
candidate. Answers of at most 300 Unicode code points bypass classification and
automatic av. Free native fixtures cover the 300/301 boundary on all three clients.
Codex/Claude real-model evidence covers the pre-exemption version;
OpenCode native verification authenticates but returns an empty content-filter
refusal. The operator authorizes production release with that limitation and
waives further OpenCode semantic acceptance. Cost, trust/reload, display order and legacy-version limits belong in
`runtime-completion.md`. Historical audit data is retained; cached owned legacy
hook commands return quietly through an inert compatibility path.

## 2026-10-05 — Prototype measurements (archived 2026-10-26)

The prototype passed 20 ordinary/boundary Codex app-server trials. Its startup
median incremental input fell from 19,611 to 7,875 bytes; this is not a measure
of actual context occupancy. Measured client/configuration boundaries belong in
the runtime support table.

## 2026-10-21 — Replaced runtime completion candidate

Codex runtime review is scoped to explicit current-turn `bind --delivery` or
checked exec. Ordinary questions and tracked tasks without delivery require no
review; undeclared work remains instruction-only. Unarmed callbacks tolerate a
missing or non-string final answer; installed CLI probes cover this boundary.
Four retained zero-inference native cases cover conversation and declared-work
refusal. Native trust, semantic truth and subagent coverage remain separate
limits in `runtime-completion.md`.


## 2026-10-21 — Completion callback validation boundary

review; undeclared work remains instruction-only. Four zero-inference native
cases cover quiet exec/TUI conversation and refused declared-work bypass. Strict
receipt and bound-harness validation remain checked. Native trust, semantic
truth and subagent coverage are separate limits in `runtime-completion.md`.

## 2026-10-20 — Blanket completion adapter state superseded

Codex doc-harness includes a native Stop completion adapter with nonce-bound
review receipts and bounded refusal. Seven zero-inference native fixtures cover
trusted execution, repeated bypass, missing trust, changed answers, legitimate
limits and TUI failure. The strict exec wrapper rejects missing/failed audits.
Operator native trust and active-session reload remain pending; this profile is
not established as protected. See `runtime-completion.md` for measured limits.

# Active Context Archive

Pruned session narrative from [`active-context.md`](active-context.md), dated,
newest first, preserved verbatim. Cold storage: never read by `/doc-start`,
queried on demand to answer "when did we do X" without reconstructing it from
`git log -p`.

## 2026-10-13 — Verification advisory delivery

Scope guard is accepted with its documented measured limits; further native
acceptance trials are waived. The remaining agent-layer work is a warning-only
advisory for missing or stale required verification receipts; implementation
and installed verification are pending.

- Deliver the warning-only verification advisory through the reviewed worker
  chain, preserving the existing completion gate and opt-in hook activation.

## 2026-10-13 — Accepted scope guard and superseded migration prerequisites

Release versions are recorded in CHANGELOG.md and matching Git tags. Native
compatibility verification remains explicitly deferred; the migration-prerequisite
plan remains active. Release requires separate task authorization. The gate
enforces `HARNESS_VERSION` against the newest release tag's major in the
installed checkout, with a named advisory for an in-flight release.

- Complete the remaining scope-guard plan with installed-client evidence.

## 2026-10-06 — Superseded release snapshot

Release requires task authorization in addition to the profile command.
v9.0.0 was cut on 2026-10-06 (tag on the pushed release-flow HEAD), and the
kit's gate now enforces the protocol/release invariant: `HARNESS_VERSION`
must equal the newest release tag's major — on `main`, and on every branch
of the installed checkout — with an in-flight release (a `## vN.x.y`
changelog heading, no tag yet) downgraded to a named advisory.

- Cut v9.1.0 when the next release is authorized: Unreleased carries the
  protocol/release invariant enforcement and the plan/reviewer
  anti-truncation rules.


## 2026-10-06 — Superseded downstream migration prerequisites

The installed commands, skills, and checker on this machine are symlinks into
this checkout, so doc-start, doc-end, and the checker run v9 for every
repository here. The installation was refreshed on 2026-10-06 (symlink
mode): `~/.config/mrcall-ai-kit` now carries the v9 migration assets
(`doc-migrate.py`, `doc-evidence.py`, `AGENTS.block.md`, `legacy/`), so the
installed `doc-create` migration path is operable. Every
other repository on this machine carries an older profile (mostly v8; some v3,
v2, or none); its doc gates refuse until it is migrated, and only v6–v8 can
migrate through `doc-create`.

- Claude Code 2.1.280 with default settings does not load this repository's
  AGENTS.md: the ancestor `/home/mal/hb/CLAUDE.md` takes precedence (probe in
  this checkout, 2026-10-05). Claude sessions here load that ancestor's v8
  protocol and the meta-repository AGENTS.md instead of this repository's v9
  block and project rules, until the ancestor file is removed or the
  `agents-md` combined-instruction option is set.

- Migrating `/home/mal/hb` is refused as it stands: its AGENTS.md has 185 lines
  and the 61-line managed block plus its blank separator take it to 247, over
  its `index_max_lines` of 200.

- Migrate downstream repositories one at a time with `doc-create`, starting
  with the `/home/mal/hb` meta-repository (after trimming its AGENTS.md to at
  most 138 lines) so its CLAUDE.md stops shadowing sub-repository AGENTS.md files.


## 2026-10-05 — Replaced v8 operational snapshot

````markdown
---
doc_baseline_commit: e08c5fbb1af71baef41aa2d0379a194fc86f1e72
doc_baseline_date: 2026-10-01
---

# Active Context

<!-- doc-scope:start -->
Scope: Volatile snapshot of current verified state, unresolved work, and immediate next actions; never session history or durable design.
<!-- doc-scope:end -->

Living snapshot of current repository state. Replace stale information instead
of appending session history; Git and completed briefs retain that history.

## State now

Documentation harness v8 makes root `CLAUDE.md` a managed template below 200
lines that imports project-owned `AGENTS.md`. It retains the autonomous
engineering-lead contract and adds two delivery lanes: a strict direct fast path
for local, obvious, reversible work with one focused real check, and independent
brief, plan, milestone, and final review gates for all substantial development.
Repository instructions, orientation, and the thin-index budget remain entirely
in `AGENTS.md`.

Every generated kit agent on Claude Code, OpenCode, and Codex now carries the
six shipped `sc` rules and an instruction to check its final report privately.
Claude roles receive them through `kit-role-rules`; OpenCode roles and leads
carry them inline; Codex roles carry them in `developer_instructions`. Fixed
report headers and reviewer verdict position take precedence over answer-first
wording. The private re-read is not observable. Claude Code's `execute`,
`verify` and `reviewer` agents run as installed and return the kit's report
format.

Claude Code and OpenCode use the kit's resolved role models at the selected
`/ai-budget` level. Their renderings are stored under
`~/.config/mrcall-ai-kit/agents/`; OpenCode also needs an OpenRouter provider.
Codex has four installed custom agents — `execute`, `plan`, `reviewer`, and
`verify` — with physical TOML profiles under `~/.codex/agents/`. They inherit
the session model. The global Codex `AGENTS.md` block instructs leads to use
these agents for reviewed delivery; it does not mechanically enforce reviews.

`/ai-help` reports the installed runtime inventory from the filesystem through
`shared/scripts/ai-help.sh`.

The kit is versioned `MAJOR.MINOR.PATCH` with the major equal to
`HARNESS_VERSION`; tags `v8.0.0` and `v8.1.0` and their GitHub Releases are
live. `CHANGELOG.md` holds the notes per version. The session that ends the
work cuts the release: `doc-end` Phase 5 reads `release =
shared/scripts/release.sh` from `docs/.doc-profile`, chooses the version from
`Unreleased`, commits, pushes and runs the script, which refuses on nine
preconditions and reports each as `PASS`/`FAIL`. `tests/test_release.sh`
proves the refusals and the release path against a bare remote and a `gh`
stub. A Claude Code session in auto mode runs the script through the allow
rule in the repository's `.claude/settings.json`; headless Codex
(`codex exec`, full-access sandbox) and OpenCode (`opencode run`) reach the
remote, hold the `gh` login and run the script's full check set.

## Unresolved

- Scope-guard capability levels beyond Claude Code's main-session `-p` `Edit`,
  including interactive mode, `Write`, resume, subagents, and other runtimes,
  still require real-client verification.
- A routed session can still skip creation of its instructed session-memory
  file; the injected note is not deterministic enforcement.
- Nothing prevents a model from invoking `nr` on its own judgement and thereby
  suspending its own tools and checks, wherever the model-invocable form is
  installed. The guard is the description's run-only-when-asked instruction.
- OpenCode's `orchestrator` agent still has no real-client proof.
- The shell's `ANTHROPIC_API_KEY` takes precedence over the working Claude
  subscription login and leaves non-interactive requests at zero API tokens;
  removing that variable for the process restores normal client execution.
- The Codex global block and custom profiles are instructions, not mechanical
  enforcement that every substantial session performs each review gate.
- On Claude Code, `execute` runs `claude-sonnet-5` at low and medium, marked
  below its coding floor of 73, until a Claude model priced at or under the
  ceiling scores 73 or more.
- Whether a resolved model does its role's job well is not measured, and other
  machines' installs and OpenCode providers are not checked.

## Next

- Refresh the models when prices or scores move: run
  `shared/scripts/resolve-models.py` with `OPENROUTER_API_KEY`, read the diff,
  then `--apply`, `build-agents.py`, the gate, and a commit.

- Remove the stale Claude API-key configuration at its owning shell-config
  source, so non-interactive client runs stop needing the variable cleared for
  the process.
- Complete the remaining scope-guard implementation plan, then run the installed
  clients through the same activation and write flows operators use.
- Record measured capability levels and limitations in
  [`scope-guard.md`](scope-guard.md) without promoting unit-test results to
  runtime proof.
````

## 2026-09-29 — Agent and re-read runtime evidence

The re-read feature's OpenCode `/sc` and Codex `$sc` paths passed isolated
real-client checks. The operator also reports that `$sc` works in the current
Codex client after installation. Both paths are instruction-based; the existing
Claude Code `/sc` uses a Stop hook. The operator waived repeat Claude client QA for this port.
See the [runtime support matrix](reread-guard.md) for proof and limits.

An OpenCode 1.18.32 `build` session delegated to the installed `reviewer` in a
disposable directory, and the child put the correct `No` verdict in its first
report field. A Codex 0.158.0 spawned reviewer also preserved its verdict
field while finding a brief overclaim. Claude Code 2.1.280 returned its weekly
usage limit before the agent ran; its installed skill and agents match the
generated files, with no new runtime-behavior proof for this change.

Codex has four installed custom agents: `execute`, `plan`, `reviewer`, and
`verify`. Their TOML definitions are generated from the shared role text and
copied to `~/.codex/agents/` even in symlink install mode: Codex 0.158.0
rejected symlinked roles, and a fresh CLI session accepted the copied
`reviewer`. A delimited global `~/.codex/AGENTS.md` block tells a lead in a
bootstrapped repository to load `CLAUDE.md` and use the named reviewer. A fresh
CLI session received that block without file reads and returned the reviewer's
`REVISE` verdict in the kit report format. Codex roles inherit the session
model; `/ai-budget` reports that it does not switch them.

The public catalogue carries the same Artificial Analysis scores as the keyed
benchmarks endpoint (190 of 190 agreed on 2026-09-25), so a refresh could run
without a key. The refresh reads the keyed endpoint.

## 2026-09-29 — Details removed from the living snapshot

OpenCode and Claude Code use the same reviewed delivery lifecycle described in
[`documentation-harness.md`](documentation-harness.md).

Standing instructions are pulled, not pushed. The router hook prints only this
session's shared-memory path and the protocol for using that file, and prints
nothing at all when no `docs/` tree is in reach; the contract itself reaches a
session through the managed `CLAUDE.md` and each role agent's `description`.
The `nr` and `av` shortcuts remain on-demand instructions: typed commands on
Claude Code and OpenCode, model-invoked skills on Codex. Their Codex trigger
descriptions are instructions, not enforced dispatch rules.

Static profile and installation tests cover every shipped entry point, and both
delivery lanes are verified through installed artifacts in a real Claude Code
client: a one-word local correction completes in about ten seconds with no
subagent or work trace, while a public CLI change is held at brief approval
before planning, at plan approval before code, then at separate milestone and
final reviews.

The optional scope guard remains under the
[`scope-guard execution plan`](execution-plans/2026-08-26-scope-guard.md).
Claude Code's current `MessageDisplay` event carries indexed `delta` batches;
the adapter now assembles them through `final` before attesting. A real
main-session `Edit` in non-interactive mode verified one denial, a visible nonce
reason, and one successful retry. Other runtime and Claude interaction modes
remain unverified.

## 2026-09-28 — Reviewed delivery, shortcuts, and re-read port

OpenCode's orchestrator, build lead, read-only planner, reviewer, command, and
orchestrator skill carry the same lifecycle. Build and plan may invoke the
reviewer; plan reviews brief text before drafting plan text and never writes or
implements. The `reviewer` role judges all four artifact kinds read-only, on
Claude Code and on OpenCode.
Direct implementation, positive-value delegation, bounded fan-out, and
proportionate verification remain intact.

Two installed shortcuts pull an instruction on demand: `nr` answers one question
with no tool, subagent, work trace or review gate, refusing to guess and
refusing an action request, and `av` restates the engineering-lead stance. Both are typed commands on Claude Code and
OpenCode and model-invoked skills on Codex, which has no operator-typed prompt
directory. Claude Code also offers its typed commands to the model itself, and
OpenCode reads the Codex skills directory, so on a Codex-inclusive install every
runtime can reach them without the operator typing anything. Each description
therefore carries a run-only-when-asked instruction — an instruction, not a
mechanism — and declares `$nr` or `$av` at the head of a message as its trigger,
which on Codex is the only form there is. Both were exercised in all three real
clients, including the refusal paths and the bare no-argument case.

The re-read feature extends Claude Code's existing `/sc` to OpenCode and Codex.
The `2026-09-27-reread-guard-cross-runtime` plan is completed. OpenCode's typed
`/sc` inserts the installed procedure and checklist into its prompt; Codex's
`$sc` skill reads them in-turn. Isolated real-client checks on OpenCode 1.18.32
and Codex CLI 0.157.1 observed checklist use on short and long answers, missing
file errors, and the one-shot command boundaries. Both paths are instruction
based. Claude's existing Stop-hook test passes. Live Claude Code 2.1.280 could
not run `/sc` because the client reported a weekly usage limit. The operator
said the existing command worked before this port and waived a repeat live
check; this trace establishes no new Claude client behavior. Independent
milestone and final integration reviews approved the port.

`/ai-help` reads the filesystem and shows the runtime it is running in, with
`all` for every runtime installed. Its listing comes from
`shared/scripts/ai-help.sh`, installed beside `doc-check.py` in the kit-global
home: Claude Code delimits an injected shell block with backticks, so a script
that formats a model column cannot live inline in the command. Descriptions are
one line: the cost of that command is the model re-emitting them, not the disk.

## 2026-08-25 — the router's pre-live verification record

Superseded by live use on 2026-08-25, when the router drove a full working
session. Kept because it is the record of what had and had not been proved
before that.

`/router`'s `on`/`off`/`status`/`unregister` output was rewritten (commit
`4918e1a`): it had been printing internals (flag file, symlink, settings.json
registration) on every call; it now prints state plus the next command only,
and expands only when something is actually broken (flag set but hook not
registered).

Mechanically verified: 45 `doc-check.py` pytest cases and
`tests/test_router_install.sh` (8 assertions — sandbox install alone, dropped
without Claude Code selected, no duplicate `worker-fable` manifest entry when
combined with doc-harness, uninstall removes exactly the router artifacts, hook
dormancy/injection, the session path held across a cd, an existing session file
adopted rather than duplicated, the start directory recovered from the
transcript path) all pass; the mechanical gate is clean on this repo. **Not yet
verified live** — the router has been switched on for real on this machine
(hook registered in `~/.claude/settings.json`, flag present), but no session has
cleanly exercised actual trivial-vs-delegated routing or the session-memory
write/read/promote cycle end to end.

Every live attempt up to that point had had a more specific override in play:
Plan Mode superseding routing for one task, `doc-end`'s own non-delegable
phases for a consolidation.

## 2026-08-21 — Router feature confirmed committed; status-output UX fix

Earlier `active-context.md` stated the router feature (hook, `/router`
command, session-memory contract, `/ai-help`) was "currently uncommitted in
the working tree," pending a live smoke test before committing. That
sentence became stale: the feature was committed (`19cfc61`) before this
correction was made, without the smoke test having passed — a deliberate
call left open by the prior wording ("or sooner, if the router feature is
committed unverified — that's a call for whoever runs the smoke test to
make explicitly, not a default").

## 2026-08-15 — Harness v3 in force; work-trace rule with four enforcement points (as recorded)

Harness v3 is implemented and committed across Claude Code, Codex, and
OpenCode. The full contract lives in
[`documentation-harness.md`](documentation-harness.md); enforcement of the
living-context shape is three-layered, with the heading half mechanical in
`doc-check.py`. `doc-end` delegates to pinned-model workers (`worker-sonnet`
mechanical, `worker-opus` verification) where the environment provides them;
gathering the session signal and deciding what is current stay non-delegable.
All `doc-*` workflows require an exact `harness_version` match before doing
work.

The work-trace rule is in force (2026-08-14): orchestrated or multi-session
work creates `docs/briefs/YYYY-MM-DD-<slug>.md` +
`docs/execution-plans/YYYY-MM-DD-<slug>.md` before execution, with lifecycle
only in the plan's `status` frontmatter. Four enforcement points: `doc-create`
ships the briefs directory and writes the one-line pointer into the configured
index (the trigger binding — it fires exactly in harness repos); `doc-end`
Phase 3 creates a missing pair in-session and must fill a mandatory *work
trace* output slot; a delegated `doc-critic` reports a `TRACE:` finding
instead of inventing content; `doc-check.py` reports undated trace filenames
as an advisory. The OpenCode orchestrator persists this pair natively (its
private `docs/plans/execution.md` schema is gone) and its question templates
are in English.

The gate emits two advisory families, never affecting the exit code:
`doc_max_lines` (default 400, archive exempt) and undated work-trace
filenames. 36 checker tests pass. The root `README.md` is human-facing (82
lines: value proposition plus two-minute install; protocol internals live
only in the contract). This machine installs the kit in symlink mode, so the
installed commands and checker track the working tree with no reinstall.

## 2026-08-04 — Harness v3: shape enforcement, workers, version handshake (as recorded)

Harness version 3 is implemented across Claude Code, Codex, and OpenCode.
Pruned `active-context.md` narrative now moves to `active-context-archive.md`
(dated, newest first, verbatim, never read by `doc-start`) instead of being
discarded: `doc-end` Phase 3 archives it proactively every session, and
`doc-critic` independently checks the file's shape — the backstop for the exact
failure the plain instruction alone did not prevent (a real downstream repo's
`active-context.md` grew from ~120 to ~1500 lines over two months of sessions
that each said "consolidate"). Whether that check repairs or only reports
follows the delegation boundary: in-session it repairs, delegated it reports a
blocking finding, because sorting current from historical needs the transcript
a subagent does not have. The repair was verified against a real scratch
fixture, byte-for-byte zero information loss.

Since v3 the heading half of that shape is **mechanical**: `doc-check.py`
fails on any `##` section in `active-context.md` outside the canonical three
(code fences excluded; the archive exempt). The two LLM layers above it each
failed in practice — one repo drifted to ~1500 lines over two months of
consolidations, then lost 1436 lines and four durable invariants to a session
that never invoked `doc-end` at all, which no instruction to an agent can
prevent. Replayed against that repo's real pre-trim file, the check reports 27
violations. The durable contract is in
[`documentation-harness.md`](documentation-harness.md); 21 checker tests + the
Codex install layout test pass.

`doc-end` delegates its delegable work to pinned-model workers where the
environment has them: `worker-sonnet` for mechanical execution, `worker-opus`
for independent verification. Claude Code gets them from `claude/agents/`,
installed to `~/.claude/agents/` with `doc-harness`; OpenCode already had
`worker-sonnet` in its own roster. Because each worker declares `model:`, the
tier follows the task rather than the session — verified live in both
directions. Gathering the session signal and deciding what is current are
declared non-delegable: only the session holding the transcript can do either.

All `doc-*` workflows now require an exact `harness_version` match before doing
work. Directional failures distinguish a stale installed kit from repository
docs that need an explicitly authorized migration.

Codex receives native user-level skills under `$HOME/.agents/skills`; install
and uninstall were verified in disposable HOME directories in both copy and
symlink modes.

## 2026-07-25 — OpenRouter Auto Router experiment

The OpenRouter Auto Router experiment is complete. The working OpenCode agent
model ID is `openrouter/openrouter/auto`, and delegation was verified
end-to-end. Retained evidence and superseded hypotheses live in
[`briefs/2026-08-01-test-worker-auto.md`](briefs/2026-08-01-test-worker-auto.md), not in this volatile
snapshot.
