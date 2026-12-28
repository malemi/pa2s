---
status: active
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
