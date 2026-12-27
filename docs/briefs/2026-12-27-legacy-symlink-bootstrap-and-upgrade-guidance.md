# Upgrade a legacy symlink installation through the copy bootstrap

## Intent

The published one-command update selects copy mode. An existing installation
from before the installed-path rename can still be symlink-based and point to
an older checkout. The update must migrate it to a self-contained copy
installation without requiring that checkout to be updated separately.
Session entry points also need an actionable update command when installed
kit assets or command versions prevent a session workflow from running.

## Scope and constraints

- The copy-mode installed-path migration uses the current release inventory
  for verified kit-owned assets, including retained client and feature
  destinations omitted from the update selection. Preserve the existing
  checkout, current data, activation, registration ownership, prior backup
  associations and custom roots. Install new dependencies with the retained
  caller's effective mode. The normal persistent-checkout symlink-mode
  upgrade remains supported. Internal registration and adapter symlinks keep
  their meaning and target the new kit root; no compatibility alias remains
  at an old root.
- Reuse the migration transaction, ownership and current inventory checks.
  Refuse unowned conflicts, preserve unrelated and modified assets, retain
  exact rollback/recovery and read-only dry-run behavior. Verify both
  normal installer and downloaded bootstrap entry points, not just Python
  functions. Target Bash 3.2 and Python 3.9 compatibility.
- For a session command's missing or incompatible kit installation, give the
  supported public update command
  `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
  and explain the required restart where applicable. When the repository's
  documentation protocol needs a migration, preserve the existing explicit
  project-upgrade/refusal semantics and give appropriate update guidance.
  Generic workflow failures retain their specific diagnostic. No automatic
  download or project migration is initiated from a session error.

## Acceptance

1. Install the former release in symlink mode with active memory and retained
   features, then invoke the current downloaded archive with copy mode and a
   subset of features. Dry-run is read-only. The actual update completes after
   temporary-source cleanup, preserves the database records, ownership,
   previous backup and checkout bytes, installs current retained assets and
   their new dependencies as copies, retains internal plugin registration
   links, and leaves no legacy roots. Installed commands, repeat update and
   uninstall/backup restoration work. Existing prior-release copy and
   persistent-checkout symlink upgrade acceptance still passes.
2. Interrupted conversion rolls back to owned symlinks and the exact prior
   manifest; retry completes. Foreign or altered destinations are protected.
3. Actual missing/incompatible kit entry points expose the public update
   command with their original failure status and useful migration
   diagnostics across the supported shared session workflows.
4. Linux and macOS release CI, the release command, and the published
   bootstrap verification pass. Use isolated synthetic data and no paid
   model requests.
