---
status: active
---

# First preserving upgrade from a legacy copy installation

## Approved scope and evidence

The [brief](../briefs/2026-12-29-first-preserving-upgrade.md) at `8da19f3`
is approved by Claude Code (review session
`5d6e36b7-7650-4323-b99d-58ee3ab341ff`), Antigravity CLI (review session
`86af1760-b55c-4537-82dc-a9b4d6ccbe90`) and the lead. Retain the exact
reviews and obtain a fresh plan approval before implementing source changes.

The published v9.29.0 preserving bootstrap exits 1 on an existing current-root
copy installation without a receipt. The explicit all-client, all-feature
preview succeeds and establishes the expected selections for this installation.
The worker finds complete historical dashboard selection batches and six older
nested skill records superseded by verified copy directory replacements. The
read-only comparison finds 219 planned assets and no genuine modified or foreign
conflicts or required retirements. The isolated genuine v9.28.0 full installation
with equivalent nested history reproduces the preserving refusal against the
attached v9.29.0 bootstrap. Keep the published release and original diagnosis
intact. Live verification remains read-only throughout this task.

## Milestones and ownership

| Milestone | Deliverable | Owner and dependency |
|---|---|---|
| M1 | Effective ownership, historical selection proof, actionable refusals and focused regressions | Implementation worker after fresh plan approval |
| M2 | Actual preserving previews and installed upgrade journeys, durable maintenance contract | Independent verification and documentation workers after M1 integration approval |
| M3 | Documentation closure, fresh final approval and exact release verification | Lead and release verification worker after M2 integration approval |

Use a clean worktree for source changes and the existing task scratch for fixtures
and private evidence. The implementation worker owns the decided code and tests.
Retain exact review and verification artifacts, remove disposable homes and
archives once no longer needed, and stage only owned paths. The current published
v9.29.0 tag and its completion evidence remain historical facts.

## M1 — Repair inventory evidence and the preserving route

Reuse `shared/scripts/install_inventory.py`, its ordered manifest parser,
`unchanged`, `observe`, `publish`, `groups` and the existing preserving `update`
preflight and rechecks. Own that module, focused tests and only the necessary
caller/diagnostic changes in `get.sh`, `shared/scripts/pa2s.py` or the existing
installer entry point. Keep the public installer selection and machine-readable
contracts, supported symlink and explicitly selected routes, and existing
migration, backup and receipt mechanisms.

### Effective ownership

Keep the ordered raw manifest and its existing last-row ownership lookup, including
historical provenance used to verify an existing receipt. Derive a common effective
active-asset view for inventory and preserving operations. An older nested record
can be superseded only by a later owned whole-directory replacement whose current
recorded identity is verified using the ordinary ownership/digest rules. In
particular, a later matching copy directory can cover an obsolete file symlink
or copy record within it. A directory-looking record or link target alone cannot
prove replacement of its contents. Preserve effective descendants written after
the enclosing replacement, real retirements, distinct paths, and genuine conflicts.
A user-modified, missing, foreign or unverifiable parent cannot hide an older
conflict. Do not remove historical rows or backups. Preserve the existing direct
manifest ownership semantics for callers that require historical records.

Use the effective view everywhere the current active installation matters:
`observe` assets and mode, `source_backed`, release provenance, status, receipt
publication and its carried prior evidence, update target comparison, omitted
assets and explicit retirement validation. An obsolete nested row is not a request
to retire a child of a still-selected owned directory. Do not convert an unverified
receipt into proof of ownership or infer release provenance from filenames.
Recompute and verify relevant effective ownership and preserve the existing raw
manifest, receipt and target rechecks at the update's mutation boundary. A change
in ownership or selection during planning must still refuse safely.

### Legacy dashboard selection

Retain current per-client marker definitions, authoritative receipt and actual
installed client-specific skill evidence, with existing malformed or modified
receipt refusal. When the receipt is absent, use the historical ordered selection
writes to prove the clients selected for a global dashboard install.

The worker derives a bounded proof from the actual tagged installer layouts,
including genuine v9.28.0 and the v9.26.0 introduction of the selected-assets
closing `env-migrate.py` row before retained-brand refresh. The known older
three-client and later four-client layouts must use their own supported client
and feature mapping. Establish the exact ordered shared rows, selected-client
marker writes, dashboard entry/app writes and verified closing boundary required
by each supported layout. Reuse existing manifest/source and marker information
and keep the proof data narrowly scoped. A released archive must be able to
verify the recorded structure without Git history, fetching an old executable
or trusting a path to a prior checkout.

- A complete subset requires positive selected-client markers for a feature
  that writes them for every supported selected client in that layout (for
  example `doc-harness`, `memory` or `board` in the four-client layout), together
  with the expected shared and client asset writes and closing boundary. A
  dashboard-only or `shortcuts,dashboard` batch cannot establish a subset merely
  from the markers present; Antigravity can be selected without a shortcuts
  marker. An all-client selection can be established by positive markers for
  every supported client in a complete batch.
- Check the exact expected shared rows and closing marker against actual installer
  ordering. A selected marker can be recorded when other selected existing assets
  are skipped. A partial write that is consistent with `--on-exist skip`, retained
  brand refresh or path migration does not prove a complete selection. Establish
  completeness against the actual recorded layout, including the possibility of
  skipped writes for an otherwise hidden selected client. If the records cannot
  distinguish those cases, leave the subset unproven. Do not partition consecutive
  invocations on the same recorded source solely by path or timestamp.
- The v9.16.0–v9.25.1 dashboard layouts lack the reviewed closing marker. Require
  other demonstrated complete boundary evidence before inferring their selection;
  otherwise classify their dashboard write as unknown. Do not borrow the closing
  marker of a later invocation. A later board or memory install without dashboard
  does not add dashboard clients.
- Union the selections from all positively proven historical dashboard batches.
  An unknown dashboard write still leaves a choice unresolved unless the union
  positively establishes every currently supported dashboard client. Existing
  global file ownership and client presence alone do not add a client. Publish
  the exact resulting pairs only through the ordinary successful update receipt;
  a preview never creates a receipt or activates a service.

### Refusal and recovery

Use the existing inventory issue mechanism and preserving group construction to
name the unresolved selection or actual ownership/receipt conflict and the
applicable explicit selection or recovery command. Preserve existing exit and
machine-readable contracts. A failed preview makes no installed writes.

Check the bootstrap's existing current-root, predecessor-root and path-migration
journal handling. The preserving route remains scoped to current-root copy assets.
For a legacy root or pending journal, give the specific applicable existing
explicit migration/bootstrap instructions. Do not start a new implicit migration
or bypass established recovery verification. Source-backed installs retain the
existing supported route. Genuine conflicts remain subject to the existing
ownership and explicit retirement safeguards.

### Focused verification and M1 review

Use the genuine v9.28.0 predecessor's actual installer and ordered manifest in
isolated owned homes. Reuse the existing install-inventory/CLI fixtures for
controlled variations, preserving the original installer row order. Derive or
exercise each asserted historical layout against actual tagged sources, including
the v9.26.0 boundary and a pre-boundary dashboard release. Record which cases are
real installer outputs and which add controlled legacy or malformed rows.

- Full and uneven selections, complete subset and all-client proof, separate
  additive dashboard batches, later non-dashboard install from the same source,
  unknown earlier write followed by proof of all current clients and by proof of
  only a subset. Hidden Antigravity shortcuts, dashboard-only, retained refresh,
  path migration, skipped selected writes and no-boundary tags must never yield a
  guessed selection. Exercise the positive universal marker and all-client
  alternatives. Include expected shared row and closing marker omissions.
- Superseded symlink-to-copy and copy-child rows, effective later descendant,
  missing/unverified parent, genuine modified/foreign asset, explicit retirement
  and a nested row inside a still-selected directory. Verify existing receipt
  protections, truthful legacy provenance and mode, `source_backed`, receipt
  publication, omitted-asset and status agreement. Preserve raw manifest history.
- Legacy root and pending journal diagnostic, actual ambiguous dashboard subset
  and actual ownership/receipt conflict. Execute the public dry-run/CLI path in
  focused fixtures, check its exit, specific reason and recovery instructions,
  and verify absence of installed writes or activation changes.

Run affected `tests/test_install_inventory.py`, `tests/test_pa2s_cli.py`, the
preserving cases in `tests/test_get_install.sh`, and relevant existing installer
or migration checks if that code changes. Reuse exact test results instead of
running the full release suite in this milestone. Record the original refusal,
fixed output, genuine predecessor/fixture identity, and no-write and regression
checks. Obtain independent M1 integration review before depending on the fix.

## M2 — Actual user paths and maintenance documentation

Independent verification worker uses the M1-approved candidate in a release-shaped
archive and invokes the actual `get.sh --preserve-installed --dry-run` path against
the existing current-root copy installation. The public v9.29.0 refusal and its
explicit-selection preview are the already-recorded before results. Verify the
candidate preview through the ordinary bootstrap dispatch, using the existing
local candidate archive test mechanism. Record exact retained groups and planned
assets, dashboard clients, existing active/dormant choices, and absence of false
retirement or an unrelated selection. Compare the manifest, receipt, relevant
owned file hashes/links/modes, hooks, foreign configuration and runtime-state
metadata before and after the read-only preview. Retain only minimal derived
proof and isolate any unrelated concurrent runtime activity from preview effects.
Do not apply the update or alter the installed home, services or private data.

Run actual preserving preview and complete apply in two isolated genuine predecessor
copy installations, reusing M1 fixtures when exact evidence and bytes allow:

- Full supported client/feature pairs with provable dashboard history and
  superseded nested skill records.
- Uneven nonrectangular selections created by multiple selected installer runs,
  including additive dashboard clients and both active and dormant registrations.
  Include the relevant older nested copy and symlink-to-copy history across
  these fixtures.

Use the actual release-shaped bootstrap and installer, and verify installed
source identities, per-client selections, selected dashboard skill scope, hook
activation and registration state, user and foreign files, existing backups and
absence of unexpected new feature, client, retirement or service. Read the actual
installed receipt and release provenance, run installed `pa2s status` (including
machine-readable facts), then run the ordinary preserving preview again. Verify
current effective ownership and no residual first-upgrade ambiguity or false
source-backed classification. Check exact eligible archive bytes and the real
commands used. Actual fixture state may be changed by the requested isolated
update only; no live update. The pre-publication candidate probe does not establish
publication.

Documentation worker updates the affected maintenance passages of
`docs/user-guide.md` and the corresponding public overview/command/help/tutorial
references where needed. Present the current-root copy preserving preview and
update first, the actual explicit recovery for unresolved choices or conflicts,
and the supported legacy-root/journal and source-backed routes. Explain the
historical evidence boundary without implying that all earlier installations
are inferable. Distinguish active/dormant preservation. Add a new `Unreleased`
fix entry in `CHANGELOG.md`; the already published v9.29.0 is immutable.
Verify actual installed tutorial/help if changed, current links and mechanical
checks. Obtain independent M2 integration review of installed evidence and docs.

## M3 — Scoped closure and publication

The lead reconciles affected durable docs and living context through `doc-end`,
records M1/M2 results and exact review references, and obtains `doc-critic`, the
mechanical and task completion checks and one separate fresh final reviewer
covering the actual candidate user path. Finalize only after approval. Keep the
prior release and UX completion artifacts intact. Use focused development results
for this final review, with the full release gates still pending.

Freeze the exact next release candidate on `main` and bind release-preparation
evidence to it. Require actual full configured Linux and macOS CI on the same
exact candidate (the reviewed [runner allocation recovery](2026-12-28-human-first-cli.md#release-ci-allocation-recovery-amendment)
is available), and the normal full local `shared/scripts/release.sh` gates before
tagging. Preserve the Apple Bash 3.2 and Python 3.9 preflight, and rerun required
gates if product bytes change. No tag or publication before both CI platforms and
the local release gates pass. Keep exact run, job and local gate results. Then
verify the actual published attached bootstrap and official release archive in
an isolated home, including source identity and installed preserving path. Repeat
the actual public bootstrap read-only preserving preview against the existing
legacy installation with the same no-write checks. Record actual publication and
verification separately from candidate evidence. The live upgrade remains outside
this task.

## Failure and rollback

The existing read-only preview, explicit installer selection, ownership checks,
receipt publication and migration recovery paths remain the safety boundaries.
When complete selection or active ownership cannot be proven, refuse with the
specific applicable issue and recovery. Regression or unverifiable installed
behavior reopens its milestone before integration. No deleting manifest history,
removing foreign state, inferring service activation, bypassing retirement checks,
changing the published tag or applying a live upgrade to establish passing proof.
Keep prior failed evidence and resolve the demonstrated root cause before release.
