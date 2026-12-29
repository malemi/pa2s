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

Retain current per-client marker definitions, verified receipt and actual
installed client-specific skill evidence, with existing malformed or modified
receipt refusal. Use the historical ordered selection writes to prove the clients
selected for legacy global dashboard installs, including when a later valid
receipt covers only some of the installed features or clients. The presence of
a receipt alone cannot erase earlier dashboard proof.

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

- For a v9.26.0–v9.28.0 subset, use the `doc-harness` selected-client markers
  together with the corresponding expected kit-root client-specific assets,
  shared rows and closing boundary. These layouts write Claude agent files
  under `agents/claude/<budget>/`, Codex `codex-agent-roster.py` and
  `codex-AGENTS.block.md`, OpenCode agent files under
  `agents/opencode/<budget>/`, and Antigravity `agy-agent-roster.py` and
  `agy-AGENTS.block.md`. Establish the expected rows from the actual layout
  and budget. For every omitted client, establish absence both from that
  batch and from assets already present that the skip path could have hidden.
  Use the ordered ownership history and actual kit-root assets, including
  earlier ownership, backups, retirements and later recorded additions, to
  establish that distinction. Later writes cannot themselves prove earlier
  presence. If the available evidence cannot rule out a skipped hidden
  client, leave the subset unproven.
- For `board` or `memory` alone, a universal selected-client marker and
  shared/closing rows are insufficient to exclude skipped existing assets.
  Require comparably strong and demonstrated absence evidence for those
  subsets or classify them as unproven. In particular a Claude
  `board,dashboard` install and a Claude/Antigravity `board,dashboard`
  install with an existing Antigravity board skill and `--on-exist skip`
  can have identical ordered writes. Neither manifest shape alone proves
  the subset. A dashboard-only or `shortcuts,dashboard` batch likewise
  cannot bound a subset from the markers present. An all-client selection
  can be established by positive markers for every supported client in a
  complete batch, because there is no further supported client to hide.
- Check the exact expected shared rows and closing marker against actual
  installer ordering. Partial writes consistent with `--on-exist skip`,
  retained brand refresh or path migration cannot establish a complete
  selection. Do not partition consecutive invocations on the same recorded
  source solely by path or timestamp.
- The v9.16.0–v9.25.1 dashboard layouts lack the reviewed closing marker. Require
  other demonstrated complete boundary evidence before inferring their selection;
  otherwise classify their dashboard write as unknown. Do not borrow the closing
  marker of a later invocation. A later board or memory install without dashboard
  does not add dashboard clients.
- Union all positively proven historical dashboard batches with the verified
  receipt's clients and the positively verified installed client-specific
  dashboard skills. An unknown older dashboard write still leaves a choice
  unresolved with a partial receipt, unless the union positively establishes
  every currently supported dashboard client. Existing global file ownership
  and client presence alone do not add a client.
- Preserving `update` invokes the installer separately for each exact client
  group. Each successful invocation can publish a receipt before a later
  group's failure. An explicit partial installer invocation can also publish
  a receipt over a legacy installation. At each observation and receipt
  publication preserve the full proven dashboard set through the union or
  equivalent durable evidence. The first successful group must not shrink
  the desired set, including on interruption and the next invocation. Keep
  ordinary receipt ownership and atomic publication checks, and verify
  convergence to the exact original selection after a failed group is retried.
  Record unknown earlier evidence as unresolved until the applicable explicit
  recovery establishes the selection. A preview never creates a receipt or
  activates a service.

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

- Full and uneven selections, proven `doc-harness` subset and all-client proof, separate
  additive dashboard batches, later non-dashboard install from the same source,
  unknown earlier write followed by proof of all current clients and by proof of
  only a subset. Hidden Antigravity shortcuts, dashboard-only, retained refresh,
  path migration, skipped selected writes and no-boundary tags must never yield a
  guessed selection. Exercise the kit-root client-specific proof and all-client
  alternatives. Run both actual predecessor Claude `board,dashboard` and
  Claude/Antigravity `board,dashboard --on-exist skip` with an existing
  Antigravity board skill. Compare ordered writes and verify refusal when
  the evidence cannot distinguish the selections. Include expected shared,
  client-specific kit-root row and closing marker omissions and prior hidden
  assets. The full actual four-client case remains a positive control.
- Perform an actual explicit partial v9.29.0 installation without dashboard
  over a provable legacy dashboard subset. Verify the resulting owned receipt
  does not hide the earlier proven choices. Cover an unknown earlier dashboard
  write followed by a partial receipt, with refusal and specific diagnostic
  unless every supported client is positively proven. Include receipt and
  manifest consistency checks through the normal observation and update paths.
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
- Uneven nonrectangular selections created by actual predecessor selected
  installer runs. Use `doc-harness,dashboard` for the first provable dashboard
  subset and another `doc-harness` plus dashboard group with different selected
  features for the additive client(s). Establish the actual kit-root rows and
  the absence of earlier hidden assets at each batch boundary. Include both
  active and dormant registrations, and the relevant older nested copy and
  symlink-to-copy history across these fixtures.

Use the actual release-shaped bootstrap and installer, and verify installed
source identities, per-client selections, selected dashboard skill scope, hook
activation and registration state, user and foreign files, existing backups and
absence of unexpected new feature, client, retirement or service. Read the actual
installed receipt and release provenance, run installed `pa2s status` (including
machine-readable facts), then run the ordinary preserving preview again. Verify
current effective ownership and no residual first-upgrade ambiguity or false
source-backed classification. On the uneven fixture, inject a failure at the
actual second-group installer boundary after the first group commits and
publishes its receipt. Capture the ordinary update failure, inspect that receipt,
run the preserving preview and verify its original full proven selection. Remove
the injected fault and retry the real update. Confirm the same nonrectangular
selection and final state, including all earlier dashboard clients. Check exact
eligible archive bytes and the real commands used. Actual fixture state may be
changed by the requested isolated update only; no live update. The pre-publication
candidate probe does not establish publication.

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
