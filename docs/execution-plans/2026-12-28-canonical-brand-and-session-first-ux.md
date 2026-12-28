---
status: completed
---

# Canonical branding and session-first UX execution

[Approved brief](../briefs/2026-12-28-canonical-brand-and-session-first-ux.md).

## M1 — Inventory and implementation

The lead owns integration, durable references, closure and release. Three
parallel, disjoint work areas follow the reviewed brief.

1. **Runtime protocols and harness**: canonicalize message/envelope constants,
   handoff delimiters, injected memory tags, managed delivery block markers,
   role templates and generated assets, active helper text, and runtime
   environment overrides. Change all producers and consumers together; exact
   historical checkpoint pairs, prior message provenance and exact old v9
   blocks must still read or migrate. Add explicit canonical/legacy regression
   cases and verify generated role/skill parity. Own shared/board, supervision,
   memory readers/checkpoint/slices/origin, session_scan, managed templates,
   doc-check/doc-migrate, role assets, client skill/command bodies and the
   directly affected unit tests, excluding registration/install files in area 2.
2. **Installation and owned identifiers**: own install.sh, get.sh, uninstall.sh,
   path-migrate/env-migrate, activation/registration helpers (including
   memory/register.py), agent-roster, cron/locks and related plugin identifiers,
   client hook registration, installer tests and any affected service setup.
   Coordinate exact canonical names and old recognition with area 1. Extend
   existing ownership-safe migration to handle the already-renamed config root
   carrying old plugin/group identifiers; preserve state, foreign registrations
   and prior uninstall ownership. Cover copy and symlink modes, fresh and
   upgrade paths, refusal on conflicts and no duplicate active hooks. Keep
   migration metadata and exact historical match strings where required.
   Enforce mutual exclusion with predecessor cron writers: acquire the old
   and canonical lock addresses in a fixed order (or retain the old address
   solely as a transitional compatibility guard), and verify that a predecessor
   process holding the lock makes a current mutation refuse. Preserve the
   installed protected root service and its unit binding; a user-level
   installer must not modify root-owned state or silently relocate it.
3. **User journey**: own docs/index.html, README.md, docs/user-guide.md,
   shared/skills/pa2s-tutorial/SKILL.md, and site assets only as needed. Put
   copyable, natural-language session requests first for tutorial, handoff,
   recall, documented role/harness use, board exchange, dashboard and
   supervision. Retain the single normal-terminal install step, optional
   feature choices and native delivery prerequisites when relevant. Move raw
   helper invocations to advanced disclosure or existing reference links.
   The two-agent walkthrough has two prompts, timed waiting, explicit board-only
   delivery and a returned answer; the agent resolves identifiers and cursors.
   Review actual installed commands and run rendered desktop/mobile checks.

Review integrated M1 before closure or deployment. The lead checks the entire
tracked current tree with case-insensitive spelling variants including filenames,
installed artifacts and user-facing help. Each remaining old occurrence outside
historical records must be classified as legacy input/migration, exact ownership
recognition, legal attribution, or regression evidence. No active emitter or
current user-facing first-use instruction may retain it. Preserve immutable
historical evidence, existing copyright attribution and unrelated work.

## M2 — Integration verification and publication

- Exercise real installed CLI paths for new and existing identifiers, old/new
  checkpoint reading, message classification, board question/reply, managed
  block migration and current-root upgrade/uninstall. Use isolated roots so
  the maintainer's state is safe. Run repository suites appropriate to the
  changed boundaries, then GitHub Linux/macOS checks on the release commit.
- Verify advertised prompts against actual skill instructions and installed
  commands, including the two-session exchange; distinguish a native model
  round trip from a CLI-driven test. Inspect rendered site and navigation on
  desktop/mobile, test copies and install selection, and verify deployment at
  the public site URL.
- Reconcile current references (especially operating instructions, memory,
  supervision, board, verification and harness contracts). Update changelog and
  active context with measured results. Run doc-end, mechanical completion,
  doc-critic and fresh independent final review before baseline and release.

## Rollback and constraints

Use existing manifest/digest and transactional migration protections. Do not
rewrite or invalidate stored transcript history. Preserve historical parser
inputs and migration fixtures. Refuse ambiguous ownership, keep the old paths
readable until successful migration, and retain prior rollback facilities.
Quiesce incompatible old router/wait processes, hook writers and goal service
before activation of changed emitters, or demonstrate coexistence through an
explicit compatibility check; restart coding clients after refreshing their
loaded hooks and plugins. Preserve in-flight inputs and warn/refuse where
quiescence is required; do not activate a stale writer over migrated state.
Source changes are reversible via Git; exercise recovery in isolated homes.
No external service changes except ordinary authorized release/site publication.

## M1 implementation evidence

- The runtime worker changed emitted notices, checkpoint and memory envelopes,
  managed blocks and active workflow text, and retains exact predecessor inputs.
  Generated-agent check reports 46 synchronized profiles; source mechanical
  check passes. The initial focused suite returned 572 passes plus one stale
  registration assertion, corrected in the integration. Subsequent targeted
  canonical-env checks covered 41 checkpoint/resume cases, 47 board, messaging,
  supervision and upgrade cases, 7 explicit compatibility cases, 121
  documentation checker/migration/evidence cases, and 50 residual test and
  hook-guard cases. These are overlapping targeted runs, not an aggregate count.
- The site, README, user guide, and tutorial show the same two board prompts.
  Chromium at 1440, 390 and 320 pixels reported no horizontal overflow or JS
  errors. All six install presets, direct feature links, four client selector
  states, 12 clipboard targets, disclosures and reference filters passed.
  Installed dashboard startup, local HTTP 200 and shutdown passed in isolation.
- A native installed copy run of the exact two site prompts on Codex 0.180.0
  and Claude Code 2.1.357 (headless sessions) registered the real Codex identity,
  asked a question from Claude, located the correct retry test, and returned
  its answer to Claude. Both commands exited zero and two addressed entries
  were recorded as `delivered` via `wait`, with `deliver=none` and one attempt.
  No router or native push was used. The interactive TUI remains unexercised.
- Independent residual audit found no old names in current site, README,
  active skill text or current filenames. It identified remaining ordinary
  test-isolation/default issues, repaired with the targeted 50-case run.
  Remaining predecessor literals support old input recognition, upgrade and
  uninstall ownership, historical evidence, or preserved legal attribution.
- Installation verification covers fresh and historical archives, old-root
  copy and symlink migration (3 prior/archive cases), and current-root
  v9.27.1 copy and symlink upgrades selecting only default features. Both
  retained board/supervision, unselected active plugin and hook registrations,
  foreign collision refusal, modified retained asset preservation, legacy cron
  path and marker migration, canonical envelope emission, old/new provenance,
  data preservation and safe uninstall passed. The symlink case exposed a cron
  invocation identity defect; installed-path identity and exact manifest-backed
  source aliases now let both modes remove their own cron entries. The old lock
  address remains a compatibility guard. The protected service is untouched.
  Runtime setup migrates the ownership marker without rebuilding a working venv.
- 69 focused cron/path-state/env cases and 37 earlier runtime/cron/env cases
  passed. The get/memory/agy/scope/budget/Codex role shell suites passed; live
  board router and dashboard were refused safely prior to a writer upgrade.
- Closure, release and public site verification remain pending.

The first integration review returned REVISE after reproducing two mixed-version
failures and a stale tutorial claim. The repair recognizes the four distinct
published predecessor Codex blocks by exact embedded fingerprints even in a
no-Git download; the test upgrades an in-place symlink source from an independent
archive, preserves surrounding bytes, and retains edited blocks with a diagnostic.
Automatic-av registry mutation takes both lock files in a fixed order even when
the predecessor file is initially absent. The independent subprocess regression
proves neither lock can be taken concurrently, and both are reacquirable after
release. The targeted archive case and all 44 auto-av helper/retired/installed
cases pass. The tutorial now records the measured native board prompt exchange.

The M1 gate approved commit `39b1336` after those repairs. The maintainer's
normal full-feature copy installation completed with exit zero. The dashboard
was stopped during upgrade and restarted on its existing loopback port (HTTP
200), the board router remained stopped, and `runtime.py setup` renamed the
existing ownership marker without reinstalling its dependency. Installed
help has zero old-brand matches, both global managed blocks are canonical,
the canonical OpenCode memory plugin exists and its predecessor link is gone,
and installed `recall resume` recovered a predecessor-format checkpoint.
The local Claude setting and two equivalent checker permission paths migrated
without changing other values; shell/cron migration preview reported no names
left to migrate. Installed startup returned a clean mechanical gate.

## M2 release verification and repair

The first release candidate `272af98` deployed the public site successfully
([Pages run](https://github.com/malemi/pa2s/actions/runs/52292753691)); HTTPS
returned 200 and the live HTML matched the reviewed file byte-for-byte, with
both prompts and their copy controls present and zero predecessor brand names.
Its [CI run](https://github.com/malemi/pa2s/actions/runs/52292756558) passed
macOS and all 23 Linux shell tests, but Linux Python returned 1 failure, 1,177
passes, 28 skips and 690 passing subtests. The concurrent board project-rate
reservation test returned `failed` instead of `rate_limited` in one thread.
An independent local repetition reproduced `FileNotFoundError` for a transient
SQLite rollback journal removed between the ledger's existence test and
`lstat`. The ledger must inspect optional leaves with one `lstat`, allow a
vanished optional journal, and preserve all checks of an existing leaf and
mandatory opened database. This repair belongs to M2's verified release path;
repeat the exact concurrent test and verify absence-race and unsafe-leaf cases
before a new candidate and its CI. Release remains pending.

The M2 repair performs a single metadata read for each optional ledger leaf
and catches only `FileNotFoundError`. Main database validation after open and
all existing unsafe-leaf refusals remain mandatory. A deterministic test
removes an existing journal immediately before `lstat`; the prior code raises
`FileNotFoundError` and repaired code writes the ledger record. Existing and
new safety assertions passed, including dangling symlink, nonregular file,
permissions, hardlink, other lstat errors and missing mandatory post-open
main file. Ten focused ledger/board tests and ten independent repetitions
of the exact failing project-rate concurrency test passed, plus a diagnostic
retest. Failure assertions retain the actual delivery error. The second release
candidate awaits independent review and CI.

Independent M2 review approved `9336d6f`, including three independently executed
regressions. The normal board/supervision copy refresh completed on the
maintainer installation; the installed ledger bytes match the reviewed source,
and the restarted dashboard at its previous loopback port returns HTTP 200.

## M2 final results

- Fresh final development review approved the ledger repair and installed
  runtime verification. Corrective release candidate `3411cea` passed the
  [full CI](https://github.com/malemi/pa2s/actions/runs/52298283232): Linux 23
  shell tests, 1,181 Python tests, 702 subtests, 28 skips; macOS all steps passed.
- The [corrective Pages deployment](https://github.com/malemi/pa2s/actions/runs/52298281030)
  succeeded; live HTTPS returned 200 and the page's SHA-256 remained
  `36cf1ea5767eb3e04864ef016ad42fc67e405a824d840d181c13191ddd923484`, identical
  to the reviewed page and exact candidate.
- [PA²S v9.28.0](https://github.com/malemi/pa2s/releases/tag/v9.28.0) is published
  at `3411cea404ec66be77d18b1b8fb1c1667c3299dd`, with `get.sh` and `uninstall.sh`
  verified by `release.sh --publication-status`. Local duplicate release tests
  were deferred after the exact GitHub Linux/macOS jobs passed. The maintainer
  installation includes the checked ledger repair; dashboard HTTP 200 on the
  previous port, board relay stopped, protected service untouched.
- The final case-insensitive audit has zero active predecessor product names in
  the current public pages, active skills or help. Remaining literals in the
  tracked tree support exact predecessor input/ownership and migration, regression
  and historical fixtures, dated historical records, and original copyright
  attribution. Existing hand-offs are readable.
