---
status: completed
---
# Upgrade a legacy symlink installation through the copy bootstrap

[Brief](../briefs/2026-12-27-legacy-symlink-bootstrap-and-upgrade-guidance.md)

## Diagnosis

The archived v9.25.0 bootstrap invokes the installer with `--mode copy` but
the installed-path migration uses the prior manifest's `symlink` mode and
requires the former checkout's bytes to equal the new release. The same
assumption is applied to new dependencies. An isolated real archive replay
from v9.23.0 reproduces the reported refusal with the old manifest unchanged.
The current integration suite uses a persistent source override for the
copy case, which does not exercise this branch.

## Milestones

Two independent owners can implement M1 and M2 in parallel after the plan
gate. The lead integrates and reviews both before closure and release.

### M1 — Transactional copy conversion

- Pass the selected installer mode to both `path-migrate.py inspect` and
  `apply`. Its existing preflight and journal remain the authorities for
  discovery, ownership and recovery.
- With copy requested, a verified source-backed prior symlink destination
  found in current installer inventory is refreshed as a physical copy,
  including retained omitted features. Retain the old manifest entry for
  current-target checks and use the effective new mode separately to stage
  the new asset and append its copy digest and unchanged backup reference.
  Skip equality optimizations only when the effective mode already matches.
  Reuse the effective owner mode for new required dependencies. Do not copy
  through the prior symlink into its checkout. Explicit persistent symlink
  mode retains the established mode/ownership logic and temporary-source
  protection. Unknown assets, foreign paths and registration/internal links
  retain existing ownership and relocation checks.
- Extend the existing prior-release integration fixture with a legacy symlink
  installation and an actual current tar archive passed to `get.sh`, without
  the source-directory override. Exercise a partial update (retained features
  omitted), old checkout content/identity unchanged, absent temporary source,
  copy manifest hashes/backup references, retained dependency copies and
  plugin links, data/foreign configuration preservation, dry-run, actual
  commands after archive cleanup, repeat and uninstall/restoration. Keep the
  existing two integration cases. Extend transactional regression to check
  actual interrupted conversion rollback and retry without foreign overwrite.
- Include the archived bootstrap conversion in platform CI. Use an existing
  ordinary-shell fixture or macOS step with the system Bash/Python and
  synthetic old source; retain the full prior-release upgrade on Linux.

### M2 — Actionable installation failure diagnostics

- Include the exact public update command in existing failures for missing or
  incompatible installed kit helpers and newer documentation profiles.
  Update canonical `shared/commands/doc-{start,end,create}.md`, matching
  Codex and Antigravity workflow copies, and the missing-script guidance in
  `ai-help`, `ai-tutorial`, `ai-budget`. Include equivalent guidance in existing
  session handoff/recall helper setup failures when applicable.
- For actual CLI failures, update `doc-check.py` newer-profile and absent
  canonical-template diagnostics, `doc-migrate.py` newer (distinct from
  unsupported older) profile and missing-helper diagnostics, and
  `skill-path.py` unavailable declared installed skill and `doc-evidence.py`
  incompatible installed memory helper diagnostics. Preserve existing exit
  codes, specific cause, and structured decisions. Use feature-selection
  guidance for missing optional features. Repository-profile v6–v8 still
  needs explicit `doc-create`; unsupported older formats keep their refusal.
  Do not initiate downloads or rewrite repository-managed instructions.
- Exercise actual checker and migration CLIs with a newer profile and missing
  helper, plus the relevant installed skill-path and memory CLI cases. Verify
  shared/native workflow copies and real installed delivery. Do not add a
  duplicate recovery path to unrelated business/validation errors.

### Verified results

- The migration transaction suite passes all 20 tests. Three real previous-
  release integrations pass, including the downloaded archive converting an
  old symlink installation with omitted features. Tests cover prior checkout
  identity/content, old symlink rollback and retry, ownership digests,
  backup restoration, archive cleanup, state and registration preservation,
  retained commands and repeated update/uninstall. The macOS CI job exercises
  the archive conversion with its system Bash and Python; publication requires
  that job to pass.
- The focused installed command regressions verify newer-profile and
  missing/incompatible helper failures, missing declared skill guidance,
  older profile decisions, and memory startup/finalization failure handling.
  All 32 installed workflow and skill files carry the exact update command
  and match their sources. A mixed-version rollback restores the original
  tree while inspect refuses an incompatible checker, with the update command
  and original transaction semantics.
- Both milestone integration reviews are approved. The operator's specific
  Mac checkout has not been inspected; the matching isolated archive
  reproduction verifies the failure mechanism and repair.

### Integration, documentation and rollback

- Update the user guide's upgrade contract, relevant command/harness docs,
  active-context and changelog. Do not change the canonical managed AGENTS
  block, which has an exact-byte protocol contract with downstream repositories.
- Separately review both working milestones and the combined final-user
  acceptance. Use `doc-end`, mechanical and documentation critic checks,
  final review, exact-commit Linux/macOS CI, release the patch and verify
  the published bootstrap. No paid calls.
- Before a journal commits, recover using the existing rollback/retry.
  Reinstalling a previously copied kit does not require the prior checkout.
  The original checkout stays available for continued development. An explicit
  local symlink-mode install remains available after the update.
