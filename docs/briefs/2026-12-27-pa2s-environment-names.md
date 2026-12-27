# Use PA²S environment variable names

## Intent

The kit's environment overrides use the product name. Existing configurations
continue to work during the transition, and a user can migrate shell settings
without manually editing each assignment.

## Scope and acceptance

- Canonical names: `PA2S_HOME`, `PA2S_DIR`, `PA2S_MEMORY_HOME`,
  `PA2S_BOARD_HOME`, `PA2S_DASHBOARD_HOME`, `PA2S_MEMORY_SLICE_TIMEOUT`,
  `PA2S_OPENCODE_RUN_TIMEOUT_MS` and `PA2S_SESSION_MEMORY`. The corresponding
  `MRCALL_KIT_*` names remain read-compatible; the canonical value takes
  precedence. Preserve defaults, explicit roots, disable flags and active
  configuration ownership. Retired checkpoint switches remain historical.
- Update current instructions, launchers, registration ownership checks and
  scheduled command builders. Existing owned cron commands remain readable
  and can be safely renamed while preserving schedules and unrelated lines.
  Historical archive bootstraps continue to pin legacy runtime variables when
  needed. Do not change project/client names, markers or protocol version.
- Ship an installed environment migration utility: it moves exported/current
  shell values to the canonical names when sourced/evaluated, and previews or
  atomically replaces exact known variable identifiers in user-selected shell
  configuration files (standard user shell profiles by default). Preserve
  unrelated bytes and modes, detect name conflicts without exposing values,
  make repeat invocation safe, and identify any setup that needs a manual
  decision. Allow old aliases until explicitly migrated. Do not transform
  arbitrary prose, foreign system settings or historical documents.
- Recognize the exact previous v9 managed block with current paths as
  compatible, and support explicit deterministic upgrade from both prior
  recognized blocks. New managed instructions and shipped examples prefer the
  canonical variable with legacy fallback. Existing customized blocks retain
  their protection.
- Verify old-only, new-only and conflicting values at real runtime entry
  points, existing cron/registration parsing, shell migration, explicit file
  migration, old-archive bootstrap, managed block upgrade and normal install.
  No paid model calls. Publish after passing exact-commit Linux/macOS CI;
  avoid duplicating the full CI suite locally when the operator authorizes it.
