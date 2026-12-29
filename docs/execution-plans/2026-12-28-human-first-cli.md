---
status: completed
---

# Human-first discovery, maintenance and health

## Progress

- M1: independently approved; implementation commit `26dcbf2` on the UX
  development branch. The installed helper probes passed and the memory
  worker reports 186 focused tests passed. Recheck installed integration
  after M2.
- M2: independently approved after retirement and interrupted-receipt repair;
  implementation commit `64b636b`. The exact final installed inventory suite
  passes eight cases.
- M3: independently approved after issue/recovery and mode-aware correction;
  implementation commit `f15be9c`. Installed launcher cases, local HTTP update,
  published-predecessor bootstrap and symlink procedure pass in isolated
  fixtures.
- M4: independently approved, commit `581b79f`. The default Codex bootstrap
  transcript falls from 137 to 17 lines in the isolated comparison; optional
  activation and summary selection checks pass. The local browser controls
  and installed presentation pass.
- M5: the final installed update and first-upgrade/symlink fixtures pass;
  a real supported default tutorial on `581b79f` completes lessons 0–5 hands-on
  and presents the absent optional board in lesson 6. The later P1/P2 tutorial
  changes have separate native and installed-path evidence; the complete revised
  tutorial was not repeated as one native journey. The actual published page matches
  tested bytes. The [CI run for `baac511`](https://github.com/malemi/pa2s/actions/runs/52345552220)
  passes all macOS steps and Linux shell tests, with three Linux Python summary
  text assertion failures (1193 passed, 28 skipped). No installer state or
  ownership assertion fails. The M5 reviewer returns `REVISE`.
- Renewed M4: independently approved, commit `af43c7b`. The informative
  automatic-av retirement and dormant supervision statements are restored
  without changing prior test assertions. Both affected Python test files pass
  (9 passed, 2 root-only skips); the integrated default bootstrap is 18 lines,
  verbose 133, active 22, and all-dormant 34. Installed launcher and inventory
  bytes, help, status and version checks pass. The [corrected CI at `78f84b5`](https://github.com/malemi/pa2s/actions/runs/52351731089)
  passes Linux (23 shell tests, 1212 Python tests, 737 subtests). Two macOS
  jobs are canceled before any step because GitHub cannot allocate the Intel
  runner; this leaves M5 unapproved.
- Renewed M4: independently approved, commit `49cfb29`. The report now shows
  enrolled dashboard clients and shared components accurately; three focused
  tests pass. The actual uneven copy update retains 21 target-owned asset paths,
  selections, activation, foreign data and local data; default/all-dormant counts
  remain 18/34. The original published-predecessor bootstrap and symlink
  procedure were exercised at `baac511`; subsequent preserving copy updates
  use the integrated launcher-bearing fixtures. The macOS workflow selects
  the alternate ARM64 hosted pool (`b6e5d9d`) with every Apple toolchain check
  and test step intact.
- M5: independently approved at `49cfb29`. The exact [final CI](https://github.com/malemi/pa2s/actions/runs/52360907801)
  passes Linux (23 shell tests, 1212 Python tests, 28 skipped, 737 subtests)
  and every macOS step (14/14, macOS 15.8.3, Apple Bash 3.2.57 and Python 3.9.6).
  The launcher works through the fallback path and the durable PATH alias,
  including offline status and uninstall. The public HTML remains byte-identical
  to the real browser checks. The same reviewer renews the exact integrated
  M1–M3 artifact approvals after the independently approved P1 changes. The
  original and renewed artifacts, actual result references and raw reports are
  retained under Git metadata `doc-completion/ux-human-first-cli/`.

- Release CI remains open at `3f9e12c`. The exact [release run](https://github.com/malemi/pa2s/actions/runs/52368587604)
  passes Linux, but both macOS ARM64 attempts end before allocation, with no
  runner or test steps. The subsequent bounded public-runner probe at 20:10 UTC
  on 2026-12-28 finds earlier `macos-26` job completions and earlier
  `macos-15` allocations, with no fresh `macos-15` acquisition or completion
  after the second failure. This does not establish a general outage or current
  availability of another pool. The completed development gates remain valid at
  `49cfb29`; prior macOS success does not satisfy the exact release commit gate.
  The release-only CI recovery amendment below is independently approved at
  `c932087`. The workflow implementation at `42ad2f9` is independently approved:
  Actionlint, 14 shell blocks and 15 event/input scheduling cases pass. The
  workflow recovery preserves every test step and enables an explicit standard
  macOS pool choice for same-commit allocation recovery. Actual release CI and
  archive checks remain required.

- Release verification completes at the published [v9.29.0
  tag](https://github.com/malemi/pa2s/releases/tag/v9.29.0), commit `1b3ad4e`, on
  2026-12-29. Both exact [CI
  jobs](https://github.com/malemi/pa2s/actions/runs/52413278528) pass. Linux passes
  23 shell tests and 1229 Python tests, with 28 skips and 748 passing subtests. All 14
  macOS steps pass on Intel macOS 15.8.3, Apple Bash 3.2.57 and Python 3.9.6. The
  first local release run reports one board test failure due to pre-existing
  ignored Python bytecode, which the worker attributes to its earlier probe.
  Removing only that cache and rerunning the unchanged
  focused test succeeds. The normal full local retry passes 23 shell tests and
  1229 Python tests with 28 skips, with no tracked product changes. Publication
  and asset verification exit 0.
- The independent release probe downloads the actual attached `get.sh` and
  `uninstall.sh`, verifies their published SHA-256 digests and installs the
  official v9.29.0 archive in an isolated Codex copy home (doc-harness, memory,
  board and supervision). All 34 selected installed byte identities and the
  recorded release identity match the tag. Eight offline commands preserve all
  154 inspected home paths and create no service stores. The first offline
  sandbox lacks a usable `/dev/null`. A private device setup restores Git
  discovery and the offline checks run against the same install. Actual attached
  uninstall removes all 82 manifest-owned assets and preserves local foreign
  files, configuration and cron. No native model call, service activation or
  maintainer installation update is part of this verification.

Approved [brief](../briefs/2026-12-28-human-first-cli.md), commit `690326e`.
Claude Code, Antigravity CLI and the Codex lead approved the revised brief.
This is substantial work: it changes installed command contracts and persistent
installation provenance. The lead obtains one fresh plan-review verdict before
implementation, commits the approved plan separately, and records the actual
milestone reviews before dependent work.

## Milestones and ownership

| Milestone | Reviewable result | Dependency | Owner |
|---|---|---|---|
| M1 | Existing helper help, feedback and exit contracts | Plan approved | Memory CLI worker; discovery/budget/board CLI worker, disjoint files |
| M2 | Durable launcher installation, ownership and installation inventory/provenance | Plan approved | Installer worker |
| M3 | User-facing status, version and safe update | M2 approved; M1 approved for integration | Maintenance CLI worker |
| M4 | Concise installation, discovery/tutorial and maintenance presentation | M1–M3 approved | Installer output worker, then presentation worker |
| M5 | Installed user journeys, documentation closure and final review | M4 approved | Verification workers and lead |

M1 and M2 can run concurrently in the same isolated implementation worktree
with distinct file ownership. Use current `main` and its clean baseline. The
pre-change `python3 shared/scripts/doc-check.py --repo .` returned exit 0. No
worker edits another worker's files or commits unrelated changes. M2 owns
shared installer code until its review, M4 owns the subsequent output changes.
P1 continuity and coordination can investigate or implement independent skills
in parallel after its own approved plan, but must wait for P0 review of shared
recall/board CLI contracts before modifying those files and for P0 integration
of installer, help and public presentation before changing shared sections.
P2 lifecycle may probe the current installation independently. Serialize the
three briefs' edits to shared guides, tutorials, README and public site by
journey and retain each brief's separate acceptance. The lead controls these
handoffs and the integrated release.

Use a single task scratch directory beneath the accessible scratch volume for
disposable homes, Git repositories, releases and temporary logs, with separate
worker subdirectories. Keep real client credentials in their authorized native
configuration, never in the evidence or source tree. No production data copies.
Keep exact return codes, concise redacted actual command output, client versions,
which brief acceptance criteria were proved, and any remaining gaps. Clean up
disposable state and temporary artifacts on completion.

## M1 — Correct the existing commands

**Memory CLI worker** owns `shared/scripts/session_recall.py` and focused memory
CLI tests. `recall_main` dispatches implicit search by inserting `search`
before the first unrecognized subcommand token. Recognize top-level `-h`,
`--help` and bare `help` before this fallback; do not shadow explicit search,
legacy corpus mode (the separate `legacy_main` path), hook delivery,
`--project`, `--all-projects` or `--json` on either side of a subcommand, or
`--adopt` for Claude Code. Keep argument defaults, return codes, and existing
JSON schemas. Add action descriptions/examples to the existing argparse
subparsers. Route help without loading mutable store state, imports of session
records or bytecode writes. Implement the brief's empty-resume recovery in
`cmd_resume`, preserving the native selection rules and the JSON result. Change
only the final human rendering of the facts collected by `cmd_status` so counts,
findings, activation, recent failures, checkpoints and remediation are legible;
preserve refresh, store initialization, outside-Git failure and JSON in full.
Do not change P1's conversational selection or registration paths.

**Discovery/budget/board CLI worker** owns `shared/scripts/ai-help.sh`,
`shared/scripts/ai-tutorial.sh`, `shared/scripts/ai-budget.py`,
`shared/board/cli.py` and focused tests of their current interfaces. Reuse the
existing installed inventory, tutorial proof checks and runtime detection. Add
pure help before inventory, tutorial reading, or budget mutations; distinguish
in-client commands from terminal scripts and correct current runtime examples.
Unknown tutorial sections fail with an actionable diagnostic and nonzero exit;
valid but uninstalled sections report how to proceed without claiming availability.
Preserve the budget `--report` caller convention, actual failure status of
terminal use, and existing budget actions. Add board `status --json` support
without overriding `board --json status`'s parsed value, changing board
transport, wait defaults or emitting informational text to JSON stdout. Use
argparse suppressed defaults for shared flags where appropriate. P1 owns the
later waiter readiness and progress additions.

**Checks:** Run a fresh isolated copy install of the changed helpers, then invoke
actual installed `recall -h`, `recall --help`, `recall help`, `recall search help`,
`recall search --help`, representative other subcommand help and invalid calls,
`recall resume` with an empty project, `recall status` with and without `--json`
in an existing and a fresh project, and the same outside Git; assert no store or
import on help and the existing status initialization/import on ordinary status.
Use `tests/test_memory_core.py`, `tests/test_memory_resume.py` and
`tests/test_session_recall_cli.py` for affected contracts. Run installed
`ai-help.sh -h/--help`, `ai-tutorial.sh -h/--help`, an unknown section, the
valid inventory and tutorial paths under Claude, Codex, agy and OpenCode runtime
indicators, both budget help forms and a bad budget, both board JSON placements
and an invalid invocation. Verify output and exit codes, clean JSON stdout and
no side effects or private content in the help paths. Run
`bash tests/test_ai_budget.sh`, `bash tests/test_tutorial_covers_features.sh`
and `python3 -m pytest -q tests/test_board_core.py` plus the focused new
regressions. Obtain M1 integration review of both worker diffs and installed
checks before dependent CLI changes.

## M2 — Installation inventory and launcher ownership

Installer worker owns `install.sh`, `get.sh`, `uninstall.sh`, the minimum new
installed launcher and inventory helper (proposed source names
`shared/scripts/pa2s.py` and `shared/scripts/install-inventory.py`), narrowly
required shared ownership helpers and the corresponding installation tests.
Keep `~/.config/pa2s` canonical. Install the maintained executable even in
optional-feature-only installations through existing `add_one`,
`installation_mode`, `record_install`, `unchanged_installed_item` and the
manifest's dest/source/backup/digest rules; do not make a new selectable
feature. Retain the current `Nothing to install` guard for meaningless client /
feature configurations. The source launcher and installed entry work in both
copy and symlink modes, regardless of the PATH alias.

Use existing `installed.tsv` last-row semantics, the digest algorithm shared
by the installer, uninstaller and `path-migrate.py` (`read_manifest`, `unchanged`,
`item_digest`), and the existing installer `--path-inventory` route to derive
ownership. Extract/reuse a small shared read-only manifest/provenance function
instead of divergent interpretations of the same ledger. The migration helper's
canonical path and retirement handling remain valid. Inventory is derived from
actual installed kit artifacts and effective resolved feature/client choices,
not CLI detection, and not a raw copy of the user's requested flags. Distinguish
absent artifacts, changed or foreign assets, valid retained backups, retired
records, malformed or ambiguous records and the existing intentional copy-mode
exceptions in symlink installs. Represent actual effective client/feature pairs
as well as global features. Reinstalls with different client/feature subsets
must retain prior choices and preserve the fact that a feature was installed for
only a subset of clients. Avoid broadening a nonrectangular installation into
the union of clients times the union of features. Use shared installer metadata
and its existing routing/feature dependency logic to classify legacy records;
infer only where the owned destinations and sources distinguish the selection.
Stale, damaged or conflicting metadata cannot override current manifest evidence.
Legacy installations with insufficient evidence report unknown and explain the
explicit preserving bootstrap selection needed. No import or activation is
part of inference.

Record the actual release/source identity of a successful copy install. Use the
release-pinned bootstrap's `DEFAULT_REF` and resolved `PA2S_REF`/archive identity
and the install's observed source provenance, rather than `HARNESS_VERSION` or
a guessed current tag. Never stamp release identity onto arbitrary custom archives,
`--ref main`, local trees or user-supplied overrides whose exact version is not
established. Allow unknown/mixed on older or partial installs. The source-backed
mode inspects the actual linked source checkout, its Git revision and dirty state
without refreshing the Git index. Persist only the minimum additional provenance
needed to associate release identity and effective selections with owned
artifacts. Keep receipt publication atomic, bound to verified installation
results/manifest ownership, with no writes for help, preview or status. Do not
claim uniform version if an interrupted or partial install changes the relevant
manifest/content. Account for legitimate owned manifest updates (such as
`ai-budget`) without falsely upgrading the release identity. Reconcile or remove
only kit-owned metadata during uninstall, preserving user files and state.

Install a PATH entry only at a safe durable user-owned executable directory
(for example `$HOME/.local/bin` already on PATH); check real directory ownership,
writeability and symlink parents; avoid transient virtualenv/toolchain paths and
relative PATH entries. Use a manifest-owned link to the canonical executable
with its recorded link target in both modes. Keep a foreign executable at the
destination or earlier on PATH untouched even under `--on-exist backup`.
Backup/overwrite applies to existing ordinary kit assets as documented, never to
a foreign `pa2s` alias. Use a no-clobber creation and recheck ownership at install
and uninstall; if the directory does not qualify or a foreign command shadows
it, report success of the canonical installation with the precise explicit
launcher path and safe shell/PATH preparation. No shell profile edits or hidden
fallback writes. `--path-inventory` remains deterministic and usable for migration
without requiring a writable PATH location.

For the subsequent update command, prepare the supported bootstrap path to apply
exact retained selections without activating dormant memory or other hooks.
Keep `get.sh` backward-compatible when installing a release with a historical
installer. An exact selection which is not a single rectangular client/feature
set must be handled through grouped installer selections using the same
bootstrap/archive and existing dependency checks; preflight all effective
selections, retain shared assets, and record actual results. Refuse an ambiguous
or unsupported older target before modifying state, with explicit recovery.
During an owned update preserve/refuse modified or foreign planned destinations
rather than silently replacing them; maintain ordinary bootstrap backup behavior
for an explicit normal install. Recheck ownership just before replacement. Reuse
existing quiescence checks and existing writer/budget locks. Publish new version
only after all target assets and registrations are verified; if a race or
failure leaves partial work, report it and leave enough truthful inventory,
manifest and backups for a safe retry. Preserve supported `--ref`, `--dry-run`
and `--yes`, and do not activate any dormant feature merely to update it.

**Checks:** Add focused installation/inventory tests extending
`tests/test_get_install.sh`, `tests/test_bash32_scripts.sh`, and existing
manifest/upgrade fixtures (including `tests/test_kit_path_migration_integration.py`
and `tests/test_board_dashboard_install.py`). Verify launcher ownership through
fresh copy and symlink installs, repeats, and uninstall, including dangling and
foreign links, earlier PATH shadow, no durable/writable destination, transient
PATHs, explicit maintained fallback and supported runtime root overrides. Test
feature-only installs, subset and overlapping nonrectangular selections, legacy
inferable and ambiguous inventories, normal backup semantics, previous modified
or missing kit assets, changed manifests/interrupted provenance and uninstall
preserving foreign files. Check provenance on a release-shaped archive, local
source, dirty or untagged symlink checkout and controlled partial update. Preview
must leave configuration unchanged. Run `bash tests/test_help_is_complete.sh`,
`bash tests/test_get_install.sh`, relevant mode/activation install tests and
`python3 -m pytest -q tests/test_kit_path_migration.py tests/test_kit_path_migration_integration.py tests/test_board_dashboard_install.py`.
Review the actual installed PATH alias and the inventory/provenance contract
before the caller in M3 relies on it.

## M3 — Maintenance command

Maintenance CLI worker owns the M2 launcher's command dispatch and status/update
implementation, with narrowly scoped read-only fact-provider changes where
needed. Reuse the M2 inventory contract. Do not change the installer ownership
or selection semantics without returning M2 to review. The previous installer
worker handles any needed installer correction under the reviewed contract.

`pa2s`, `pa2s help`, `-h` and `--help` report the three common tasks and the
in-client tutorial prompt, with discoverable `status` and `update` help.
`--version` is the same local observation as status. Neither needs a network,
Git project, installed optional feature, or writes. Use the maintained launcher
location for fallback and the installed help and tutorial references, not a
second list of low-level commands. Invalid usage exits nonzero with correction.

Build one status result used by human and `--json` rendering. Use effective
inventory and ownership, `memory/register.py:state()` and `codex_trust()` for
read-only activation facts (trust-record presence is not definition-hash
verification; unreadable is unknown), and the existing read-only hook health
and store path/identity helpers where safe (`paths.project_db_path(...,
ensure=False)`, `startup_health`). Legacy `recall status` is explicitly not the
provider because it refreshes and opens writable databases. Board/router and
dashboard availability may reuse `status_router` and `status_dashboard`; avoid
starting services or `RouterStore` construction. On managed Git projects reuse
`doc-check.py`'s profile/mechanical check and `startup_facts` for baseline, dirty
counts and open-plan counts; do not invoke the memory startup slice or print
raw violations, session contents, filenames or private paths. Distinguish
unmanaged/uninitialized Git, incompatible or missing profile, and outside-Git
not-applicable. Use `GIT_OPTIONAL_LOCKS=0`, disable bytecode output, and do not
open/migrate SQLite stores or create WAL/SHM sidecars for a status reading; if
an existing read-only helper cannot guarantee this on both absent and existing
state, report the reading unknown or use safe file/header-level evidence rather
than an unsafe open. Use the same rule for supported custom runtime roots.
Limit unactionable detail to diagnostics; summaries and JSON expose safe facts
and relevant concrete next actions without raw session records or secrets.
Use the statuses ready, disabled, absent, attention required and unknown
consistently, including active memory trust needing `/hooks`. No network call,
state initialization, chmod, hook registration, task activation or service start.

`pa2s update` consumes the installed inventory and uses the supported bootstrap
with exact selections and the owned-update preflight established in M2. Fetch
bootstrap into a temporary file before executing it; propagate failed download
or child status, clean temporary files, and preserve the documented
`PA2S_REPO`, `PA2S_REF`, local-source/archive testing overrides and supported
`--ref`, `--yes`, `--dry-run` without treating a custom ref as verified release
identity. For symlink installs it reports the source checkout and the concrete
safe manual checkout update/reinstall command with exact current selections, plus
quiescence and restart instructions; it never runs Git mutation on that checkout.
If inventory or ownership is uncertain, it refuses the unsafe action, gives the
explicit bootstrap remedy and leaves the installation untouched. An update of
an active client refreshes owned registrations under existing rules but never
opts a previously dormant client in. Retain old `get.sh` as first upgrade path.

**Checks:** Execute the installed canonical and PATH commands outside Git and in
fresh unmanaged and managed repos, offline/no network, with missing/dormant/active
features and the Codex trust record absent, disabled, present but unverified,
and unreadable. Include unavailable source and stale/conflicting metadata,
partial ownership and legacy readonly queries. Compare files plus path sets,
permissions, inode/link identity, content hashes and relevant mtimes of isolated
configuration, runtime state and Git index before/after status, version and help;
include a pre-existing store and WAL/SHM case as well as an empty state root.
Demonstrate JSON parses with only the result and diagnostic stream separate.
Exercise actionable recovery from an actual reported state. Add focused launcher
contract regressions alongside existing install/status tests. Use existing
memory, board, dashboard and checker regression suites for any provider changed.

Run an earlier launcher-bearing candidate installation and a distinct target
release-shaped archive through the real bootstrap download/extract and install
entry path (local HTTP archive and bootstrap fixture exercising actual scripts,
using existing source/archive injection where appropriate). Verify full retained
owned content and effective selection including a non-default optional feature,
subset of clients, nonrectangular pair case, dormant and active registrations,
recorded backups and data. A modified/foreign destination or unsupported target
must produce the checked refusal/partial state. Test `--ref`, `--dry-run`,
`--yes`, offline failure and no mutation of a symlink source, then follow printed
symlink procedure in a disposable checkout. Separately install current published
predecessor v9.28.0 without a launcher, exercise the inferable and ambiguous
pre-metadata fixture with the candidate launcher, and upgrade the real legacy
installation through the candidate bootstrap preserving choices. Record local
release-shaped evidence separately from published release tests. Obtain M3
review before the user-facing install and documentation output depends on it.

## M4 — Concise installation and discovery presentation

First, installer output worker owns `install.sh`, `get.sh` and output assertions,
reusing M2's resolved installation facts and M3's status formatting where
appropriate. Keep interactivity prompts and progress meaningful, direct installer
and bootstrap successful output concise. The `Plan`, `Installing`, `Done`,
bootstrap `Verification` and `Next Steps` sections currently duplicate per-file
success, restart and activation hints; report one closing block for the actual
selection and activation after the bootstrap's post-install hook registration,
without per-file noise or raw helper dumps. Keep failures, real backup/conflict
summaries, informative waits and detailed output on demand (`--verbose`, and
complete previews where appropriate). Don't discard stderr or swallow a failing
helper's exit code. Preserve historical bootstrap targets that lack new flags
through capability detection. Do not claim active memory based on the flag
alone; use actual registration and trust state, and when showing optional
activation list exact inactive clients (bare `recall on` excludes Codex). Give
restart, Codex `/hooks` where needed, and the installed tutorial prompt/path
according to actual feature support. Dry-run has a clear no-write result, any
verbose output remains accessible without requiring an installed command.
Existing test assertions that intentionally inspect per-file output should invoke
verbose mode and still assert equivalent behavior. Keep the complete manifest
for ownership rather than inventing a second log.

Then, presentation worker owns the setup/discovery/maintenance sections of
`README.md`, `docs/user-guide.md`, `docs/commands.md`, `docs/platforms.md`,
`docs/memory.md`, `docs/pa2s.md`, `docs/index.html`, `shared/tutorial.md`,
`shared/skills/pa2s-tutorial/TUTORIAL.md` and the relevant `CHANGELOG.md` entry.
Inspect corresponding installed help wrappers and include accurate explicit
legacy commands/first upgrade, optional feature, copy/symlink, activation/trust,
PATH conflict, unknown status, update refusal and uninstall instructions. Remove
obsolete contradictory advice where the new entry point covers the task. Reuse
the existing interactive PA²S tutorial; do not change the P1 handoff/coordination
or P2 lifecycle prompt beyond necessary compatible references. Keep client
platform and evidence limits explicit. Lead coordinates shared doc files and
site content with P1/P2 before publication.

**Checks:** Bootstrap a fresh isolated home using default Codex selection,
then optional features and selected Claude/Codex/agy/OpenCode where available,
with dormant and active memory. Capture ordinary and verbose transcripts by
phase; compare the former to the 130-line audited fresh installation and assert
no per-file plan or success lines, raw helper dumps or duplicate closing advice.
Verify actual values, footer, error path, explicit client-specific activation and
`/hooks`, tutorial discovery and fallback. Run `bash tests/test_get_install.sh`,
`bash tests/test_help_is_complete.sh`, `bash tests/test_tutorial_covers_features.sh`,
`bash tests/test_memory_install.sh` and applicable new tests; ensure actual old
archive behavior remains compatible. Open the public HTML in a real browser
at desktop and mobile widths, exercise the updated copyable commands. Published-site verification follows the
normal release/publication gate in M5. Verify
changed docs links and installed examples. Review integrated M4 before final
journeys and documentation closure.

## M5 — Real-user acceptance, closure and release

Verification workers exercise the six numbered brief acceptance criteria through
the final installed bootstrap, canonical and PATH launchers, actual clients and
browser. Reuse exact M1–M4 evidence where final integration does not invalidate
it; run affected checks again after fixes. Use isolated Linux homes and projects,
and extend the existing macOS job (`.github/workflows/tests.yml`, Apple bash 3.2
and Python 3.9) to exercise fallback and manifest distinction when a durable PATH
directory is unavailable, real installed `pa2s --version`, `help`, offline
`status --json`, and uninstall of the alias/launcher. Verify current CI passes;
label macOS remote-run evidence as such. Run one real native tutorial journey
from the installer/help using available credited Claude Code, Codex or agy in a
disposable project. On the other two clients, use focused real-model discovery
and installed help invocations to prove client-correct instructions; maintain
OpenCode's installed-content paths at current support, with no new paid calls
assumed. Model-led trials are not novice-human usability trials. Record exact
prompts/actions and actual output, paths, versions/modes and prerequisites, with
secrets removed. For a published release, use its real attached `get.sh` and
verify the installed bytes and source identity, or explicitly leave publication
pending if unavailable. Separate published evidence from local release-shaped
acceptance. The tested first upgrade into the new launcher uses bootstrap;
subsequent update uses an earlier launcher-bearing installation and distinct ref.

The lead reconciles affected durable docs (including unchanged relevant
installation/memory/board/platform contracts and missing coverage), the
active-context snapshot, and current session messages through `doc-end`. Preserve
history in its archive and update plan results and status with actual review and
evidence references. Use the existing completion task's evidence sequence and
scope snapshots, `doc-check.py --completion check` before independent final
review, with separate final-review result before `--completion finalize`.
Retain immutable approved brief and plan sources; a material scope change needs
its own fresh review. Run the mechanical gate and explicitly invoke
`doc-critic` for affected docs plus active-context shape, repair STALE,
and preserve UNVERIFIABLE facts. Record milestones and integrated user-path
checks in the task's evidence. Obtain a separate fresh reviewer final verdict
on the full integration and real-world evidence before advancing the baseline.
Use the configured release on `main` only after the closure gate succeeds, with
release CI and site checks. If P1/P2 are concurrently integrated, coordinate one
release after all relevant independent gates, never release a partial update as
complete. Do not commit unrelated untracked reports or data.

### Release CI allocation recovery amendment

Publication remains open while development stays completed. After a fresh
review approves this amendment, one implementation worker owns only
`.github/workflows/tests.yml`. Reuse the two existing jobs and add an explicit
`workflow_dispatch` with a standard hosted macOS runner choice and a
`macos_only` boolean (default false). Use `macos-15-intel` as the automatic
push/pull-request runner and manual default: its Apple toolchain passed at
`baac511`, while the current `macos-15` ARM64 release attempts failed to acquire.
The permitted runner choices are `macos-15-intel`, `macos-15`, `macos-26`, and
`macos-26-intel`, the [standard free public-repository labels](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
listed on 2026-12-28. The prior public `macos-26` completion gives a reason to
try that label, not a guarantee of allocation or portable-toolchain support.
Use only standard free hosted runners.

Pushes to `main` and pull requests always schedule both jobs. Manual dispatch
also schedules both by default; only the explicit macOS-only recovery omits
Linux when an actual successful Linux job for the same candidate already
exists. Preserve job IDs and names, event-specific exact commit checkout, full
Git history, permissions, timeouts, Linux commands and conditions, and every
macOS step, its system-only PATH and Apple Bash 3.2 and Python 3.9 preflight.
An acquired image with a different system toolchain fails preflight and cannot
qualify. Change only scheduling and runner choice, with no product, test-command
or assertion change. Check the exact workflow diff and syntax before integration
review, including the automatic full and default manual paths and the explicit
macOS-only condition.

After the workflow integration review, the lead reconciles and rebinds the
release-preparation documentation completion evidence before freezing the exact
candidate on `main`. Verify the automatic run for that SHA schedules both jobs.
Use `gh workflow run tests.yml --ref main -f macos_runner=LABEL -f macos_only=true`
for an additional macOS allocation when needed and confirm the dispatched run's
`headSha` is exactly the frozen release SHA. Linux and macOS must both actually
execute and pass on that same SHA, including the same workflow and test commands.
They may pass in separate runs. A skipped Linux job in a macOS-only dispatch or
a canceled/unallocated macOS job supplies no success evidence. If one pool fails
to allocate or its preflight fails, try another supported label on the same SHA;
inspect actual test failures as defects. Cancel duplicate attempts only after
corresponding successful coverage is established. Record run/job IDs, exact
head SHA, requested label, actual runner allocation, system preflight, all job
and step conclusions and test counts. Retain the prior failures. Keep exact
post-freeze CI evidence in the existing task evidence and do not alter the frozen
commit to record its own test results. Re-run both jobs on a changed candidate.
No tag is created until both jobs pass on the frozen commit and the release
preparation gate is valid for it. If no eligible pool completes, publication
remains pending; the prior development and portable-toolchain evidence remains
bounded to what actually ran.

## Failure, rollback and remaining limits

Ordinary install/update changes only kit-managed assets and explicit installer
registrations. Before a risky update, the existing writer quiescence preflight
must pass. Existing manifest backup records and owner checks are the recovery
mechanism. If an update fails after partial execution, do not erase the manifest
or old provenance to make it appear complete: report actual mixed/unknown state,
repair the concrete failure and retry the supported bootstrap with the same
selection. Roll back to a known prior release using the explicit preserving
bootstrap selection, retaining local user data, registration state and backups;
use symlink checkout procedure on a disposable/owned checkout. Verify rollback and
safe retry on isolated fixtures, not a live maintainer installation. No production
store migration or new persistent service belongs to this work. Do not claim a
uniform release version for incomplete, locally modified or ambiguous provenance.
Asset copy/migration compatibility, optional-feature absence, and structured
interfaces must pass the targeted and configured suite checks. The plan does not
establish full interactive usability for every client, automatic handoff,
coordination or lifecycle behavior, nor trust-definition hash verification,
which remain separately scoped or unverified. Any model-led or macOS evidence
limit remains visible in docs and final verdict.
