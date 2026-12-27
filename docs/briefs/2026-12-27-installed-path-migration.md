# Move PA²S's installed directories to the product name

## Intent

A machine installed under the former kit name uses `mrcall-ai-kit` in its
configuration and local state roots. PA²S uses its own name for the default
configuration, state and kit-owned data roots. Updating an existing installation
performs the migration; a fresh installation starts directly at the new paths.

## Scope

- Default `~/.config/pa2s`, `${XDG_STATE_HOME:-$HOME/.local/state}/pa2s`, and
  `${XDG_DATA_HOME:-$HOME/.local/share}/pa2s` where PA²S owns legacy data. Preserve
  explicit custom roots and environment overrides. Use existing legacy identity
  markers when necessary to recognize prior installations.
- Installer, uninstaller, shipped commands, hooks, plugins, scripts and
  instructions for all four install targets, including optional features not
  selected in the update. Keep feature activation, budget, operator settings,
  file ownership and recorded backups intact.
- Relocate existing memory, board, supervision, goal and other kit local state.
  Repair structured operational path references, including the supervision
  account ledger and state roots, and provisioned private runtime paths. Preserve
  historical evidence. Stop or fence kit-owned background writers during the
  move and retain their prior enabled/disabled state.
- Provide a supported way to update existing repository-managed instructions to
  the new paths while retaining project-owned instructions. Update the old-path
  references in the maintainer's canonical repositories and local runtime
  configuration using this version. Existing conflicting work is preserved.

## Constraints

- No compatibility symlink at any old root and no data loss. Existing external
  symlinks within data are preserved, with targets relocated only when they
  actually refer to a relocated path.
- Never overwrite an existing destination object of uncertain ownership. An
  existing non-colliding PA²S data directory is merged by entry. Preflight
  collisions and unsafe links before mutation and provide a clear, retryable
  recovery path upon failure. Dry-run has no side effects.
- Maintain compatibility with supported Bash/Python and Linux/macOS paths. No
  private machine records or machine-specific paths enter the public repository.
- Keep Codex's own hook trust read-only. Changed definitions need the client’s
  normal re-trust flow; users restart open clients to load new instructions.
- M1 is installed first; M2 uses the new roots. No paid model calls are needed.

## Acceptance

1. An isolated upgrade from the previous release, with mixed enabled and dormant
   clients/features, moves all three owned roots, retains database records,
   settings, manifest and backup references, merges disjoint existing data, and
   leaves neither legacy root nor compatibility link behind. New paths work for
   recall, board, budget, documentation, supervision and uninstallation. Foreign
   configurations and hooks survive. Repeat upgrade is idempotent.
2. Collision, interrupted/retried migration, symlink/explicit custom roots and
   dry-run have verified behavior, without dropping or overwriting data. Test
   both copy and symlink installation where supported.
3. Structured ledger/state and goal references continue to address the preserved
   objects; cron/service configuration retains semantics and activation state.
4. On the maintainer's actual machine, verify the migration using ownership
   checks and read-only counts before/after, installed commands, resolved native
   client configurations and unmodified foreign content. Verify canonical
   repository instructions and relevant live hook/script paths are updated; old
   paths remain only in compatibility handling and historical records where they
   describe prior state. No private data is published.
