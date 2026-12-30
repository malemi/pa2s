---
status: completed
---
# Cross-project resume and PA²S v10

[Brief](../briefs/2026-12-30-cross-project-resume.md). Two independent
milestones share a final integration gate. Each receives fresh review.

## M1 — Resume

Memory worker extends cmd_resume and store queries. Before broad refresh,
resolve explicit IDs by exact equality against recorded projects and catalog
hints. Check canonical Git roots and actual membership, collapse linked
worktrees, exclude self and reject ambiguous project/client pairs before
content or adoption. Explicit --project is authoritative. Give actionable
recovery for unavailable or uncertain evidence. Report the selected root
in text and JSON. Preserve ordinary handoff refresh and Claude adoption.
Lead owns the four client workflows, pins task-selected IDs locally and
directs orientation and subsequent work to the selected root or gives reopen
instructions. A test worker covers CLI regressions.

Verify the installed CLI from a cold wrong repository with an existing Codex
handoff, unique and duplicate owners, same-ID clients, stale/partial catalog,
self, linked worktrees, explicit scope, local names/prefixes/recency/candidates
and Claude adoption. Exercise an installed client's continuation in the target
only. Document discovery and host limits.

## M2 — Release compatibility

Release worker maps product majors 9 and 10 to protocol 9 in the checker,
release command and version-selection workflow. Reject unknown combinations.
Test legacy tags, pending and tagged v10, incompatible profiles and release
dry-run. Document upgrade recovery for old installed checkers on the kit's
own main checkout once the v10 tag is visible. Downstream v9 profiles
require no migration.

## Delivery

Lead reconciles public help, contracts and changelog, obtains milestone
approvals and closes documentation with independent critic and final review.
Verify exact release commit Linux/macOS jobs before publishing v10.0.0.
Verify assets and a preserving upgrade. Revert owned changes before
publication if needed. After publication use a corrective release.

## Verification

A Linux trial uses two disposable Git repositories with different proof
files, an isolated copy install and a synthetic Codex handoff indexed in
the first project. Before the fix the installed command in the second
project returns `found: false`. Headless Claude Code 2.1.357 with access
to both projects invokes the installed `/ai-resume ID` from the second,
identifies the first, reads its AGENTS.md and returns its random proof
value. This verifies read-only continuation with granted directory access.
Other clients' cross-project agent behavior remains unmeasured.
A repeat trial with the post-refresh ownership check also returns the
target proof. Claude reports a host refusal for shell parameter expansion
and uses the default installed helper in that run. Custom-home recovery
under that host restriction is unverified.

An isolated release dry run uses the real checker, a throwaway remote and
simulated GitHub. Both the pending v10 release and a simulated v10 tag
accept protocol v9. The release suite checks incompatible combinations.
