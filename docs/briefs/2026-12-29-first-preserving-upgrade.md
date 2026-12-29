# First preserving upgrade from a legacy copy installation

## Intent

A person upgrading an existing PA²S copy installation can start with one
preserving bootstrap command, without reconstructing the installer flags they
used over many previous releases. When the installation manifest establishes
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
six older Codex skill-file records remain in the manifest after verified owned
whole skill directories supersede them. They are reported as changed even though
the current containers match their recorded digests. Both are recoverable
legacy evidence cases, distinct from a genuinely ambiguous installation. The
actual published bootstrap with explicit `--clients all --features all --yes
--dry-run` succeeds for this full installation, previews the four supported
client selections and four new dashboard skills, and preserves active memory
hooks without writing. Its explicit selection is evidence for this case only.

## Scope

- Reuse the read-only installation inventory and preserving bootstrap/update
  contract. Infer retained client/feature pairs and global-feature selections
  from verifiable historical manifest evidence when the receipt is absent.
  Establish the dashboard client selection only from a reliably identifiable
  historical installer batch and its actual recorded selected-client assets.
  Preserve uneven, additive selections, including dashboard installed for a
  subset of clients. Mere presence of other clients, an old global dashboard
  file, a detected executable or timestamp proximity cannot establish the choice.
- Recognize earlier nested asset records superseded by a later verified owned
  directory replacement. Preserve relevant later descendant records, genuine
  ownership conflicts, historic backups and explicit retirements. Superseded
  history must not cause false missing/modified or omitted-asset refusals, nor
  a request to retire files inside a still-selected owned directory. Do not
  erase historical records or retire/overwrite current user content to pass
  the update. A missing or unverified parent cannot excuse a genuine conflict.
- Keep the existing safe preserving update, dry-run, receipt publication,
  fallback command and machine-readable inventory paths. Report specific
  evidence gaps, affected ownership conflicts and needed explicit selections
  when inference remains inconclusive. The normal first-upgrade documentation
  presents the preserving preview and update before the explicit recovery path.

## Constraints

- Only infer installation intent that the current manifest and known installer
  contracts prove. Legacy version provenance can remain unknown independently
  of established feature choices. A modified, foreign, malformed or conflicting
  receipt or record must retain its established refusal behavior. Preserve
  supported source-backed and explicit installer routes, existing quiescence
  and ownership rechecks, and the precise per-client feature mapping.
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
   selection. Check that the manifest, receipt, owned files, activation,
   foreign configuration and runtime state are unchanged by both previews.
   Keep the live upgrade itself outside this read-only verification.
2. Install genuine predecessor bytes in isolated full and uneven copy fixtures.
   Reproduce the ordered historical global-dashboard batch with its accompanying
   selected-client markers, and prior nested Codex skill rows superseded by
   subsequent verified owned directory rows. Prove the corrected preview
   derives the expected groups and does not request retirement of superseded
   children. Include unprovable/conflicting dashboard selection, unverified
   parent, genuine modified asset, and later descendant record cases. A true
   ambiguity or ownership conflict refuses with a specific actionable reason
   and leaves the fixture unchanged.
3. Execute the complete preserving update from each recoverable predecessor
   fixture using the real release-shaped bootstrap and installer. Verify target
   installed content, exact retained selections including nonrectangular cases,
   activation and registrations for both active and dormant client cases, user
   and foreign state, backups and truthful receipt/release identity with no unnecessary retirement. Verify the new
   installed `pa2s status` and subsequent preserving preview through their
   normal entry points. Run affected existing installation, migration and
   inventory checks, then the actual release and attached-bootstrap gates for
   the final candidate.

## Assumptions

The historical manifest retains row order and enough owned installer evidence
for some earlier releases. Other installations may lack that evidence and
must still request explicit selection. The existing public bootstrap can test
the legacy installation without modifying it. The worker's actual diagnosis
and isolated fixtures establish which historical shapes can be inferred.
