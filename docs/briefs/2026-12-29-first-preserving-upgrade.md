# First preserving upgrade from a legacy copy installation

## Intent

A person upgrading an existing PA²S copy installation in the current layout
can start with one preserving bootstrap command, without reconstructing the
installer flags they used over many previous releases. When the installation manifest establishes
the retained choices, the preview and update must work with those choices.
If the evidence genuinely leaves a choice unresolved, the command explains
which choice or asset requires attention.

The first real maintainer upgrade from v9.28.0 to v9.29.0 exposes a gap in the
[human-first maintenance](2026-12-28-human-first-cli.md) contract. The published
`get.sh --preserve-installed --dry-run` exits 1 with a generic inconclusive
selection diagnostic. There is no installation receipt because the legacy
release predates it. The ordered ownership manifest establishes four client
installations and their supported feature pairs. Historical complete installer
batches associate the global dashboard with the selected clients, but inventory
currently requires a receipt or a client-specific dashboard skill. Separately,
six older Codex skill-file symlink records remain in the manifest after later
verified owned copy directories supersede them. They are reported as changed
and falsely imply a source-backed component even though the current containers
match their recorded digests. The read-only target comparison identifies 219
planned assets, with no genuine modified or foreign conflicts and only those
six nested records omitted. Both are recoverable legacy evidence cases. The
actual published bootstrap with explicit `--clients all --features all --yes
--dry-run` succeeds for this full installation, previews the four supported
client selections and four new dashboard skills, and preserves active memory
hooks without writing. Its explicit selection is evidence for this case only.

After repairing the legacy inventory, the real candidate preserving preview
establishes those selections but exits 1 because the installed dashboard is
running. The updater treats its read-only preview as a mutation preflight and
enforces service quiescence even though it replaces no installed code. A
person must be able to inspect the proposed update while their installed
services are running, and see what they need to stop or pause before applying it.

## Scope

- Reuse the read-only installation inventory and preserving bootstrap/update
  contract. Infer retained client/feature pairs and global-feature selections
  from verifiable historical manifest evidence when the receipt is absent.
  Establish dashboard clients only from identifiable complete historical
  installer selection batches. Prove the complete selected client set using a
  selected feature that writes a marker for every supported selected client in
  that release (such as `doc-harness`, `memory` or `board` in a four-client
  layout), or positive markers for every supported client. Optional features
  with client-specific omissions cannot bound a selected subset. For example,
  a legacy `shortcuts,dashboard` install can omit an Antigravity marker even
  when Antigravity is selected. Respect the earlier three-client layouts.
  Exclude following retained-brand refresh rows, path-migration rows and
  `--on-exist skip` partial writes from positive client-selection proof.
  Recognize a proven boundary (such as the selected-assets closing row before retained
  refresh in the relevant v9.26.0 and later installer layouts). Earlier
  dashboard releases without that boundary require other verifiable batch
  evidence or remain unproven. Consecutive runs from the same checkout path,
  mere client presence, and timestamps alone do not prove a batch.
  Preserve uneven additive selections by combining clients from all proven
  dashboard selection batches. An unprovable dashboard write leaves selection
  ambiguous unless every currently supported client is already positively
  proven. An old global dashboard file or detected executable cannot establish
  the choice.
- Recognize earlier nested asset records superseded by a later verified owned
  directory replacement. Preserve relevant later descendant records, genuine
  ownership conflicts, historic backups and explicit retirements. Superseded
  history must not cause false missing/modified or omitted-asset refusals, nor
  a request to retire files inside a still-selected owned directory. Use the
  same effective ownership for mode, `source_backed`, release provenance,
  receipt publication, omitted-asset checks and status, covering both old
  symlink-to-copy and copy-child records. Do not erase historical records or
  retire/overwrite current user content to pass the update. A missing or
  unverified parent cannot excuse a genuine conflict.
- Keep the existing safe preserving update, dry-run, receipt publication,
  fallback command and machine-readable inventory paths. Report specific
  evidence gaps, affected ownership conflicts and needed explicit selections
  when inference remains inconclusive. The normal first-upgrade documentation
  presents the preserving preview and update for the current-root copy layout
  before the explicit recovery path. An installation still in the predecessor
  configuration root or with a pending path-migration journal receives a
  specific diagnostic and the existing explicit migration/bootstrap procedure.
- Separate read-only preserving preview from the mutation's existing service
  quiescence checks. The preview can succeed with verified selections and
  assets while the dashboard, board router, board commands or supervision writers
  are active. Report the specific active or unverified services and the existing
  stop, finish or pause actions required before an actual update. Keep the
  strict quiescence and ownership guard before any actual update writes, including
  when the retained selections require multiple installer groups. Reuse the
  existing process identity and service checks, retaining their refusal when
  quiescence cannot be established for mutation. A preview never stops services,
  and success establishes preview validity only.

## Constraints

- Only infer installation intent that the current manifest and known installer
  contracts prove. Legacy version provenance can remain unknown independently
  of established feature choices. A modified, foreign, malformed or conflicting
  receipt or record must retain its established refusal behavior. Preserve
  supported source-backed and explicit installer routes, existing directory
  migration and recovery semantics, mutation quiescence and ownership rechecks, and
  the precise per-client feature mapping. The preserving route remains scoped
  to current-root copy installations.
- No new feature or client, no activation of dormant memory or other services,
  no live state migration outside established installer behavior. Keep foreign
  configuration, installed hooks and their per-client active or dormant state,
  backups, user data and existing registrations. No copying production databases or private manifest
  details into tracked evidence. Dry-run is read-only on the installed home and
  state roots, even if it needs to download a candidate archive.
- Scope the fix to inventory inference, effective ownership, preserving update
  and its diagnostics, with necessary regression tests and durable documentation.
  Reuse the existing worker/review lifecycle and installer paths.

## Acceptance

1. Reproduce the actual refusal using the attached v9.29.0 bootstrap against
   the existing legacy copy installation. Run the fixed candidate's same
   preserving preview against that installation and verify it succeeds with
   the exact retained client/feature groups, including the proven dashboard
   selection while the existing dashboard remains active. Verify the preview
   identifies the applicable stop or pause actions required before applying.
   Check that the manifest, receipt, owned files, activation,
   foreign configuration and runtime state are unchanged by both previews.
   Keep the live upgrade itself outside this read-only verification.
2. Install genuine predecessor bytes in isolated full and uneven copy fixtures.
   Reproduce the ordered historical global-dashboard batch with its accompanying
   selected-client markers, and prior nested Codex skill rows superseded by
   subsequent verified owned directory rows in symlink-to-copy and copy-to-copy
   cases. Prove consistent effective ownership, mode, `source_backed`, release
   provenance and status, with no retirement request for superseded children.
   Cover complete subset and all-client proof, additive dashboard batches,
   a later non-dashboard run from the same source, an earlier unknown write
   with all clients subsequently proven, and an unknown write with only a
   subset proven. Test hidden Antigravity selection in `shortcuts,dashboard`,
   dashboard-only writes, retained-brand and path-migration partial rows,
   skipped writes and earlier dashboard releases with no proven batch boundary.
   Include unverified parent, genuine modified asset and later descendant
   records. Unsupported legacy root and pending journal cases give the
   applicable existing migration instructions. A true ambiguity or ownership
   conflict refuses with a specific actionable reason and leaves the fixture
   unchanged.
3. Execute the complete preserving update from each recoverable predecessor
   fixture using the real release-shaped bootstrap and installer. Verify target
   installed content, exact retained selections including nonrectangular cases,
   activation and registrations for both active and dormant client cases, user
   and foreign state, backups and truthful receipt/release identity with no
   unnecessary retirement. Verify the new installed `pa2s status`, effective
   ownership facts and subsequent preserving preview through their normal entry
   points. Run affected existing installation, migration and inventory checks
   and candidate installed-path verification for development final review.
   Obtain documentation closure and final approval, then require the configured
   full exact-candidate CI and local release test gates before tagging or
   publication. After release, separately verify the actual attached bootstrap
   and official archive, and repeat the public read-only preserving preview.
4. In isolated installations, exercise actual preserving previews and attempted
   updates with the relevant installed dashboard, board router or board command,
   and supervision writer active. A valid preview succeeds and reports specific
   apply preconditions. An attempted apply refuses before any installed or
   state writes while a required service remains active or its quiescence cannot
   be verified. Include an uneven multi-group installation where a later group
   would require quiescence. Verify no service was stopped or otherwise changed
   by either command and preserve strict ownership refusals. Quiesce only the
   isolated fixture services through their ordinary commands, then verify the
   normal actual update succeeds. Do not stop or change live services.

## Assumptions

The historical manifest retains row order and enough owned installer evidence
for some earlier releases. A complete selected-client set and batch boundary
are required for each inferred dashboard selection. Other installations may
lack that evidence and must still request explicit selection unless all
supported dashboard clients are already proven. The existing public bootstrap
can test the legacy installation without modifying it. The worker's actual diagnosis
and isolated fixtures establish which historical shapes can be inferred.
