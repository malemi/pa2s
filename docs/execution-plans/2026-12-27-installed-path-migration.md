---
status: completed
---
# Move PA²S's installed directories to the product name

[Brief](../briefs/2026-12-27-installed-path-migration.md)

Start isolated R1 source work after the role-model M1 final review and installed
acceptance pass. The live path migration, release and integration follow the
M1 release; publish and install this change before implementing role-model M2. This changes persistent data and the
public install contract, so it requires reviewed milestones and a release.

## Milestones and ownership

| Milestone | Result | Dependency |
|---|---|---|
| R1 | Fresh installs, commands, docs and explicit repository upgrade use the new paths | M1 verified and installed |
| R2 | A previous install upgrades without losing data, registrations or ownership | R1 approved |
| R3 | Prior-release upgrade exercised end to end, published and installed; canonical repositories updated | R2 approved |

Use a separate worktree rooted at the reviewed M1 release commit (before its tag is published). R1 defaults, R2 migration
helper and R2 persistent-state migration are bounded assignments. Integration
owner is the lead. Workers retain exact test outputs and hand back actionable
failures; the lead owns documentation reconciliation and release. No model calls
are required. Use one task scratch directory beneath the available scratch
volume; no production DB copies, no manual source backups.

## R1 — New installation paths and repository upgrade

Owner: defaults and repository-workflow worker. Change only current paths, not
stable identities. `MRCALL_KIT_*`, plugin filenames, protocol markers, the
per-user cron lock address and checkpoint delimiters retain their identities.
The [environment-name follow-up](2026-12-27-pa2s-environment-names.md) makes
`PA2S_*` canonical while retaining the legacy override aliases.
Protected, separately provisioned `/var/lib/mrcall-ai-kit-goals` and temporary
coordination/evidence names outside the three roots are outside this migration.

- Change the shared kit config root in `install.sh`, `uninstall.sh`, `get.sh`,
  and defaults in runtime code and shipped commands. State defaults in
  `shared/memory/paths.py`, `shared/board/store.py`, `shared/dashboard/data.py`,
  `shared/supervision/{store,ledger,control}.py` use `pa2s` under the same XDG
  base. Config default consumers include `shared/memory/register.py`,
  `shared/scripts/{ai-budget,ai-help,ai-tutorial,auto_av,doc-check,doc-evidence,repair_hooks,scope_guard,scope_guard_register,verification_warnings,verification_warnings_register}`,
  client hook scripts, OpenCode plugins and `shared/supervision/authority.py`.
  Preserve existing explicit runtime root override semantics, including Codex
  configuration discovery. Standalone scripts cannot depend on an unavailable
  installed package. Use `git grep -n mrcall-ai-kit` over tracked live sources,
  classify each remaining occurrence by meaning. Change root references, not
  identifier substrings. Leave historical templates/checksums in
  `shared/templates/legacy/` and historical briefs, logs and archives intact.
- `get.sh` supports selecting historical archives. Provide a small read-only
  installer capability to report its layout root (`--print-kit-home`), or an
  equivalent explicit layout capability. Before running a previous installer,
  recognize the old default root; after a new installation use the new root for
  verification and memory activation. Refuse an explicit old-layout downgrade
  of an already migrated installation with a diagnostic. Check the older-ref
  agy-hook guard against the actual installed root. Before migration, probe
  active memory under the old root so an upgrade does not offer reactivation of
  already-active clients. After migration, use the new root.
- Update the canonical source `shared/templates/AGENTS.block.md`, root managed
  `AGENTS.md`, workflows/skills and role source templates. Regenerate composed
  agents/global blocks using `shared/scripts/build-agents.py`; never edit
  generated outputs as a substitute for their source. Update current durable
  docs, web command reference `docs/index.html`, README/tutorial, and the still
  open role-model M2 plan. Historical path citations stay historical.
- Extend `shared/scripts/doc-migrate.py`'s existing transactional `proposed()`
  to promote an exact v9 old-path canonical delivery block to the new canonical
  block. Recognize the byte-exact old template (only the known default-path
  substitution), use `doc-check.py:managed_block_span`, preserve all project
  bytes outside it, refuse malformed/customized/otherwise stale ownership,
  retain inspect/dry-run/apply/rollback behavior and the same v9 profile. User
  command is `python3 ~/.config/pa2s/doc-migrate.py dry-run --repo PATH`, then
  `apply --repo PATH --transaction PRIVATE_DIR`. Update the docs with this
  explicit recovery for repositories not reached by the user's local rollout.
- Adjust active tests/CI assertions and fixture paths for the new default, while
  retaining old-format cases as explicit legacy fixtures. Document that clients
  must restart to load new instructions. Codex re-trust remains client-owned.

Gate R1: `python3 shared/scripts/build-agents.py --check`,
`bash tests/test_get_install.sh`, `bash tests/test_ai_budget.sh`,
`bash tests/test_budget_install.sh`, `bash tests/test_memory_install.sh`,
`python3 -m pytest tests/test_doc_upgrade_cli.py shared/scripts/tests/test_doc_migrate.py`,
`python3 shared/scripts/doc-check.py --repo .`. Use the source checker with its
canonical source template when the installed old template differs. Fresh copy
and symlink fixture install/uninstall checks must show only new default roots;
old-archive bootstrap and recognized old managed-block upgrade run through the
actual commands. No legacy live install occurs in R1.

## R2 — Transactional installed upgrade

The [copy conversion follow-up](2026-12-27-legacy-symlink-bootstrap-and-upgrade-guidance.md#m1--transactional-copy-conversion)
supersedes the original mode-preserving rule when copy mode is requested: verified
source-backed legacy symlink assets and their new dependencies use copy mode.

Two independent owners share a path-map interface. Installer/registry owner
implements `shared/scripts/path-migrate.py` (coordinator, file/manifest and
registration changes) and integrates `install.sh`, `get.sh`, `uninstall.sh`.
Persistent-state owner implements the migration-specific structured DB,
supervision/goal writers, user-service and private runtime operations beneath
`shared/supervision/` and the dashboard lifecycle handling. Both call one
coordinator-owned move map from absolute old root to new root. Map only exact
root or component descendant, never a substring; resolve symlink targets
separately, without following arbitrary symlink trees. Each owner supplies
focused tests. No worker starts modifying the real installation.

### Installer, manifest and client registrations

- Before building the normal install plan, detect the legacy default config
  root and owned default state/data roots at their XDG bases. Validate ownership,
  modes, root and parent links, supported manifest shape, file types and collision
  conditions by `lstat`. Keep explicit custom roots outside the move unchanged;
  flag a custom override into a moved tree before mutation when it would leave
  the override dangling. Treat a competing new config/state root or an unknown
  collision as a refusal. A pre-existing data root can merge disjoint entries
  without overwriting either side; retain its existing unrelated files. No old
  compatibility directory or link. Legacy root absence is an ordinary no-op.
- Reuse the installer plan arrays, `unchanged_installed_item`, `item_digest`,
  `recorded_by_kit`, `install_item` and M1's backup preservation. The budget,
  manifest, retired handling and helper checks currently read before confirmation:
  use the old-root view while planning an upgrade, present new destination paths
  in the preview, and rebind/rebuild the normal plan after the move. No writes
  before confirmation or in `--dry-run`, including Python bytecode and lock/journal
  creation. Do not select all features or all clients as a side effect of moving
  their previous files. Reuse an inventory of current installer plan destinations
  to match prior manifest-owned assets, including those omitted this run; refresh
  these exact destinations with new-source counterparts while retaining their
  individual previous mode and backup reference. This migration refresh of owned
  old-path assets applies even to normal `--on-exist skip`; ordinary selected
  feature choices and activation policy still apply. A vanished checkout source
  in an older copy manifest is not needed to identify a known destination. If
  ownership/known source cannot be established and the asset would become broken,
  diagnose the exact conflict before mutation; preserve unrelated or modified
  assets. Never write into a checkout through an installation symlink.
- Relocate `installed.tsv` structurally, preserving line order and historical
  timestamps; update destination, source and backup path fields only where mapped,
  retaining retired records and existing backups (including `.bak` generations).
  Keep hash records for unchanged relative trees. Recompute/append ownership
  records only after matching the old item digest or owned symlink target before
  changing it, using the existing identical digest contract (relative names,
  modes, link targets, file digests, no `__pycache__`). Do not claim a foreign
  item merely because it was relocated. Repoint owned client and internal links
  that target moved paths. Preserve existing outside-tree symlink targets and
  link type/mode, including evidence links containing the old spelling elsewhere.
- Rebind installed registrations independently of current client selection to
  their new absolute script/adapter paths. Read structured configurations for
  Claude, Codex (actual `CODEX_HOME`), agy (`mrcall-memory` flat group), and
  OpenCode plugin dir. Reuse `shared/memory/register.py` ownership/path matching
  and hook-spec logic, `scope_guard_register.py`,
  `verification_warnings_register.py`, `repair_hooks.py`, router/reread and
  auto-av ownership checks; plan transforms against the old root and apply to
  exact owned hook entries in their original positions. Do not cycle `off/on`:
  those commands clear flags, guard state or bindings and can reorder groups.
  Preserve event enablement, timeouts, matchers, group siblings, foreign content,
  `memory.on`, activation record timestamps, router/re-read flags and guard
  state. Handle old/retired hook versions under existing retirement policy.
  Repoint only verified owned OpenCode adapter symlinks. `config.toml` trust
  stays read-only. Recognize and upgrade established Codex/agy global managed
  blocks (existing `agent-roster.py:changed`, agy digest ownership), preserving
  other prose, exact marker layout, and any shared/symlinked settings target.
  Preserve historical config backups. All enabled entrypoints target installed
  new assets; a missing/foreign adapter or customized old-path entry is a
  preflight conflict, not a silent warning counted as success.
- Coordinate all moves with a same-user migration lock outside affected roots and
  the supervision cron mutation lock where needed. Use atomic local renames in
  the same parent; disjoint data-root merge uses checked per-entry moves. Record
  a private, fsynced transaction outside moved roots before mutation, containing
  only affected file/registration preimages, planned renames with identity, and
  inverse structured row edits. Never dump a database or copy an entire home or
  state tree. Apply only if current preimage matches; on ordinary failure undo
  completed changes in reverse, retaining recoverable journal on rollback error.
  On interruption, re-run the installer: a durable journal can match each
  intended old/new identity or pre/postimage and resume or roll back safely without
  overwriting later edits. Validate the whole migration before removing the
  journal. A migration commit leaves all previous assets usable before normal
  selected-feature installation proceeds, so an unrelated installer failure can
  be retried without another move or lost ownership.

### Persistent-state and running writers

- Under existing `shared/supervision/cron.py:mutation_lock` read user crontab and
  validate owned blocks with `_owned_state` against the old CLI and state-root
  hash. Temporarily remove their commands while retaining the exact original
  text and binding state; take per-state `tick.lock` after any in-flight tick
  exits. Do not use `deactivate_owned` because it detaches active bindings.
  Restore the same owned blocks with mapped CLI/interpreter/state/board-root
  arguments, original environment and flags, and hashes of the new state roots.
  Foreign lines stay byte-identical. Missing `crontab` is harmless; ambiguous
  active old-path cron commands require resolution before mutation.
- Quiesce verified owned dashboard or goal service processes and wait for any
  active DB work. Reuse `dashboard.server:status_dashboard/stop_dashboard` and
  its PID/start-time identity; if active, retain nonsecret launch arguments
  (including explicit board and supervision roots), restart on the mapped
  configuration after migration and deliver the new ephemeral token only via
  its normal local startup path, not the journal. Inspect actual user-owned
  systemd unit `ExecStart`/`ReadWritePaths` (and relevant path fields) for the
  provisioned local `goal_service.py`, stop/wait without changing enabled state,
  atomically remap an identified unit and reload/restart only if previously
  active. A dormant/disabled service remains dormant/disabled; no sudo or
  changes to separately provisioned protected services. No blind killing by
  process name. If writer ownership or quiescence cannot be proven, refuse
  before moving state. Before draining SQLite, fence every registered old
  entrypoint: suspend owned background launchers/cron and move the old config
  root by atomic rename to a journaled private sibling (no compatibility link).
  Keep new entrypoints unavailable until the relocated data and registrations
  are ready. Verify the old absolute launcher paths are absent; already loaded
  hooks/plugins may attempt those paths but cannot launch the old programs.
  Drain any in-flight kit CLI/hook children identified by owned script paths,
  including resolved symlink targets; wait boundedly or refuse on an ambiguous
  or still-running writer. Verify no old root is recreated. Open clients require
  restart; direct concurrent invocation of source-checkout or custom writers
  that bypasses these launchers must quiesce before retry.
- Drain each existing SQLite DB class before moving its enclosing directory:
  memory catalog, memory project/retired DBs, board, supervision state including
  explicit referenced roots, account ledger, and goal DB. Identify files from
  their owned layout and structured references, not guesses about prose. Use
  the procedure already proven for memory project retirement in
  `shared/memory/store.py:_quarantine_replaced_project_store_locked`:
  bounded `PRAGMA wal_checkpoint(TRUNCATE)` must be complete and nonbusy,
  `PRAGMA journal_mode=DELETE` must actually return `delete` (SQLite must
  leave WAL mode), then prove exclusive access with `BEGIN EXCLUSIVE` and
  release it. Journal the prior journal mode; close all connections before
  rename, reject active `-wal`/`-journal` or unexplained `-shm` sidecars instead
  of blindly deleting them. As in memory retirement, an isolated stale `-shm`
  may be removed only after exclusive mode/drain has succeeded. Rollback restores
  the original mode and fenced configuration; success restores prior mode at
  the new path before writers resume. Busy reader/writer, lock or sidecar errors
  are retryable refusals with no lost rows or prematurely moved state. Check
  unexplained active DB sidecars encountered inside the move and refuse rather
  than renaming them blindly. Dry-run only inspects; these checks that can
  checkpoint or change journal mode run only after confirmation and the fence.
  Owned historical SQLite evidence under the reviews tree with a zero-length
  WAL and its paired SHM may move as an opaque, byte-preserved group after
  immutable integrity verification and exclusive nonblocking POSIX locking
  across the database and sidecars. Keep the locks through relocation and the
  forward boundary. Unknown archive sidecars and nonempty opaque WAL files
  are refused rather than altering historical evidence. State roots discovered
  through live ledger references still use the live drain procedure.
- Relocate memory's project databases and board data unchanged. Memory's
  `catalog.sqlite` stores absolute paths in `projects.db_path` (used by
  `shared/dashboard/data.py:read_recall` and by memory store enumeration) and
  `pending_retirements.old_db_path` / `pending_retirements.retired_db_path`
  (consumed by `shared/memory/store.py:_recover_pending_retirements_locked`).
  Inspect table/column presence in the existing schema, journal and remap those
  three columns transactionally by component prefix, preserving external paths,
  primary keys, project identities, activation/common-dir metadata, and all
  pending retirement rows and counts. Do not recover or remove a pending row
  while performing the relocation itself. Verify attribution through the actual
  dashboard/recall read paths, and subsequent normal recovery of an interrupted
  retirement under the new paths. Discover supervision DBs
  from owned state directories, ledger `messages.state_root` and
  `claims.state_root`, and recognized cron state roots. Deduplicate by actual
  file identity. For present safe owned DBs inspect schema read-only first;
  preserve older schemas lacking the relevant table. In explicit SQLite
  transactions map `meta.value` for key `ledger_path` in `state.sqlite3`, and
  `messages.state_root`/`claims.state_root` in `ledger.sqlite3`. This includes
  verified external state roots when they point to the moved default ledger;
  external unrelated values and missing external historical roots stay unchanged.
  A mapped claim keeps the same task and session identifiers; no pause/resume
  or ledger reconstruction. Preserve record counts and run SQLite integrity
  checks. Use journaled row changes for cross-DB interruption rather than
  pretending separate WAL DBs form one atomic transaction. Historical evidence
  payloads remain historical; map additional structured runtime pointers only
  when the source consumes them as paths.
- For a verified local provisioned goal root, map `config.json` fields `root`,
  `ledger_path` (when present) and actually moved structured native path/sockets
  as appropriate. Do not add a new ledger contract to a legacy provisioned goal
  runtime that did not have it. Map live `goals.document.acceptance.bundle_path`
  and other explicitly typed absolute acceptance paths under the moved tree;
  verify the relocated checker bundle bytes and the pinned identities of
  executables whose paths actually move. Preserve external executable bindings
  and hashes exactly, even if they already drifted; native goal acceptance still
  verifies those hashes before any run. Recompute `acceptance_digest` exactly as
  `goal_acceptance.digest` only where the bound paths change; verify the prior
  digest first. Record the former and new path digest relationship and preserved
  bindings in a goal audit event, never rewrite historical receipts,
  previous acceptance evidence or run output. Preserve goal status, generation,
  counters, attempts and outbox. Completed goal proofs stay intact. Ensure no
  running checker/child before the move, and that subsequent acceptance can
  open the same bundle at the new location without changing its pinned contents.
  The exact verified local goal `control.sock` may move as a stale owned socket
  inode after the service lock and endpoint quiescence check; other special files
  are refused. The goal service removes its own stale endpoint on startup.
- For `shared/supervision/runtime.py`'s owned runtime (`.ai-kit-owned` marker)
  relocate the virtual environment and correct generated absolute entrypoint
  shebangs/activation config and relevant internal links, not dependency package
  code. Preserve dependencies; `runtime.ready`/`python_interpreter` verifies the
  moved environment imports its actual `websockets==16.1`. Do not regenerate or
  download on an ordinary move. Explicit external runtime stays at its path.

Gate R2: a regression file `tests/test_kit_path_migration.py` drives the installer
in temporary HOME/XDG directories with legacy manifest rows and actual installed
copy/symlink artifacts. Cover legacy upgrade over all previously installed
features while selecting a strict subset, active/dormant mixed hooks and real
backup restoration, re-run idempotence, disjoint share merge, colliding paths,
custom XDG/feature roots, dangling foreign links, modified assets, dry-run and
interruption after a move before journal step publication. Use memory, state, ledger and goal
fixtures with actual schemas, preserved catalog attribution, a pending-retirement
row whose normal recovery works after relocation, and an unchanged historical
receipt. Hold a real writer transaction in a separate process and, separately,
a real WAL reader snapshot with later committed frames. Exercise the busy
refusal for each applicable DB class, including catalog/board readers, verify
no row loss, rename or lingering fence after refusal, release the connections,
and retry the same upgrade successfully. A fixture launches the old absolute
entrypoint while fenced and verifies it cannot recreate the old root. Use fake `crontab`
and service manager for deterministic failure/retry, and private runtime checks.
Run `python3 -m pytest tests/test_kit_path_migration.py tests/test_supervision_cron.py tests/test_supervision_install.py tests/test_supervision_local_goals.py tests/test_board_dashboard_install.py tests/test_hook_guards.py tests/test_verification_warnings_delivery.py`;
`bash tests/test_get_install.sh`, `bash tests/test_memory_install.sh`,
`bash tests/test_agy_install.sh`, `bash tests/test_scope_guard_install.sh`,
`bash tests/test_router_install.sh`, and `bash tests/test_reread_install.sh`.
CI/release runs remaining shell/Python tests once under the normal release gate.

## R3 — Real upgrade, release, downstream rollout

Owner: lead, with a verify worker for the live checks and scoped execute workers
for independent downstream repositories. Use the actual M1 published archive
(locally available tag or release archive, not test-generated old sources) in
an isolated home and seed state there. Upgrade using the new `get.sh` with
`PA2S_SOURCE_DIR` or the new release bootstrap, selecting fewer features/clients
than the previous install. Verify old-root absence, preserved state, mode and
foreign settings, actual `recall status`, `board status`, `ai-budget.py`,
`doc-check.py --repo` on a disposable v9 repo, native client agent/registration
resolution without model calls, moved supervision `runtime.py run status` and
`uninstall.sh --dry-run` then `--yes --restore-backups` in that home. Repeat copy
and link-mode tests, verify the release bootstrap and a repeat update.

On the maintainer's machine, use prior read-only inventory and take only fresh
minimal counts/hashes at the actual transition. Run dry-run first; resolve
conflicts through ownership and safe source evidence. Preserve selected feature
set (all current installed clients, no unsolicited dashboard activation),
activation and budget. Upgrade from the reviewed checkout; confirm new path CLI
behavior, database integrity and unchanged row counts, ledger/goal links,
private runtime health, hooks and plugin targets, prior disabled service state,
file ownership and backups, and absence of old roots. Restart only kit-owned
background services when previously running. Codex's own trust reminder and
restart of open client sessions are operator-visible. Do not publish private
paths, project identities or data.

Update canonical known repositories through the new transactional managed-block
upgrade after the new template is available. Discover roots from the recorded
local repository inventory and Git common directories; inspect tracked live
references and actual `.git`/core.hooksPath, IDE or client configuration, and
user global instructions containing old root paths. Preserve project-owned
instructions, existing unrelated edits, branch state and external paths. Apply
ordinary repository-specific edits for explicit live hooks/scripts or settings,
with each repository's orientation and verification contract; commit only owned
changes by explicit path and use its intended upstream branch. Avoid rewriting
historical or private evidence and unmerged linked-worktree branches;
report actual linked worktrees that need their branch brought up to date.
Verify respective new installed doc-check and focused hook commands as applicable,
and absence of active old defaults in the intended canonical revisions/configs.

Complete documentation closure and a separate final review before baseline and
release; reinstall the published version to prove repeated upgrade. Record
verified counts and actual outcomes in the plan without private details. Continue
M2 only after this gate passes. Keep historical paths in historical receipts and
logs interpretable by the documented root mapping; no alias on disk. A failure
before migration commit uses the transaction's exact reverse operations; after
commit repair forward/retry, never reinstall an old layout over new state.

## Results

- R1: the source gate and generation check pass; all 31 documentation migration
  tests, the bootstrap suite, budget switching/install and memory install
  suites pass. Fresh installs use the new roots. An exact older v9 managed
  block updates with the profile and project-owned bytes preserved.
- R2: the coordinator tests pass (16), the state tests pass (28 plus six
  focused historical SQLite cases), and 47 existing Python checks plus four
  shell suites pass. Actual M1 archive copy and symlink upgrades preserve
  installed ownership, mixed hook activation, memory, board, explicit custom
  roots, and backup restoration across repeat upgrade and uninstall.
- R3: the first maintainer upgrade safely refuses an unclassified archival
  SQLite sidecar; independent rollback verification finds zero unexpected
  differences. The corrected upgrade exits 0. An independent before/after
  comparison confirms all 32 live database identities, table counts and
  integrity checks, 3,769 structured row edits, and the six
  archived SQLite files with byte-identical hashes and inodes. The existing
  goal audit gains one entry; its external executable bindings keep their
  original hashes. Share entries, manifest backups, hook registrations,
  activation flags and disabled goal service are retained. The three old roots
  are absent and the new roots are physical directories. Installed recall,
  board, budget, supervision status, documentation gate and OpenCode reviewer
  resolution run successfully. Codex re-trust and client restart remain the
  client’s ordinary user-controlled reload step.
- The 12 canonical downstream repositories have updated managed instructions
  and active path references, and pass their installed documentation gates. Ten
  updates are pushed to their tracked branches; two remain committed locally
  because one has no upstream and the other already contains an unpublished
  change. The affected native pre-commit hook and three targeted capability
  tests pass. Among 216 physical linked worktrees, 124 retain the former
  managed default (90 clean and 34 dirty). No same-user process has its current
  directory inside those worktrees. Their branch state is preserved; updating
  their branches or running the explicit repository migration remains necessary
  before use.

## Limits

The upgrade establishes safe local file/state and registration migration. It
cannot force an already-started editor/client to reload its in-memory hooks or
trust definitions, and does not establish a model's behavior in a new session.
It does not move custom protected goal installations outside the user's default
roots, arbitrary project data, or foreign files. Old evidence content remains
byte-identical except specifically authorized structured live path updates.
