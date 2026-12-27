---
status: completed
---
# Use PA²S environment variable names

[Brief](../briefs/2026-12-27-pa2s-environment-names.md)

## Implementation

Three disjoint owners work in parallel after review. Keep the eight active
mappings listed in the brief, with a nonempty canonical value preferred to
the legacy alias. An empty value follows the existing unset/default behavior
of that entry point. Keep old-only test coverage, adding new and conflict
cases where the same path proves both names.

- **M1 — Runtime and scheduled commands.** Update Python and OpenCode plugin
  override reads using direct fallback at each existing read boundary, and
  write canonical names to new child environments. Handle the memory skill
  ownership signatures and path-migration temporary HOME override and
  preflight guard for both names. Update budget and supervision cron builders
  to write canonical names and accept old verified commands, reject ambiguous
  assignments, and afford a rename of only validated owned command variable
  tokens preserving the exact schedule, interpreter, arguments and foreign
  lines under the existing lock. Retain the old layout and marker identities.
  Owner: runtime modules, plugins, cron modules and their targeted tests,
  excluding doc-check/doc-migrate and installer shell files.
- **M2 — Installed migration utility and bootstrap.** Ship
  `env-migrate.py` via the ordinary manifest, including with default features.
  Default file scope is existing standard user shell profiles; accept explicit
  shell file paths. Preview by default, `--apply` writes checked user-owned
  regular files atomically, retaining modes/unrelated bytes, and refuses
  preflight if a canonical name and its legacy counterpart occur across the
  selected files. Substitute exact known identifiers only, without executing
  profile scripts or displaying values. `--shell` emits sourceable shell code
  to copy values from legacy to canonical, refusing conflicting values
  without printing them. Keep the HOME alias for custom roots until old
  repo managed blocks are upgraded: default file migration leaves legacy
  HOME definitions/references for that case (report the action), and an
  explicit `--include-home` permits renaming after project migration.
  Shell migration copies custom HOME to PA2S_HOME and retains its legacy
  alias unless `--include-home` is requested. An optional `--cron` migrates
  verified kit-owned schedule assignments using M1's existing lock/validators.
  Bootstrap older archives using both pinned HOME names in child calls so
  either generation works; normal current scripts and uninstall use the
  canonical name with legacy fallback when reading. Owner: shell installers,
  utility and its test and installed delivery. Test shell values including
  custom HOME, cross-file conflicts, exact bytes/modes, repetition and
  archive/normal bootstrap.
- **M3 — Managed instructions and documentation tooling.** Replace active
  shell workflow examples with nested PA2S_HOME/legacy fallback; mirror native
  workflow copies and regenerate only existing generated assets if needed.
  Update doc checker/evidence/compat/migration related environment reads.
  Change the canonical managed block and root AGENTS to use fallback
  expression; recognize its byte-exact previous current-path block
  (SHA-256 `6fea65231f0e861b04c3d66264b8b5d55cc26322d7eb3e86aae55dae1a675a60`)
  as compatible during transition and explicitly migratable; keep exact
  pre-rename block migration and customized-block refusal. Do not blanket
  accept stale/custom blocks. Update current docs/examples, retain historical
  ones. Owner: managed tooling, shipped instructions and targeted tooling
  tests; lead handles durable docs/changelog.
  
## Verified results

- The runtime owner passed nine focused compatibility, state and cron tests,
  plus actual OpenCode process, router disable and budget status checks. New
  and legacy cron formats are recognized, ambiguous blocks refuse and the
  migration preserves schedules and unrelated lines.
- The utility owner passed actual shell/profile/cron and installer tests,
  including the v9.23.0 archived bootstrap, owned profile links, and
  before/after Bash execution of arithmetic, existence tests, read and printf
  variable names. Conflicting or ambiguous dynamic references refuse before
  writes. The installed utility preserves previous custom HOME compatibility.
- The managed-tooling owner passed 12 focused CLI cases, including exact
  earlier/current-path v9 block upgrades and rollback, compatibility checking,
  customized-block refusal and canonical precedence. Combined integration
  review is approved.

## Integration and release

- Focused real checks cover new/legacy/conflicting runtime overrides,
  cron owned lines, script file/current-shell migration and an actual
  previous/current managed block upgrade. Review the three milestones
  together before final closure. Install current copy release, verify
  migration script and actual status commands; use it for the maintainer's
  owned schedule/profile settings if safe. Existing repository blocks remain
  compatible until explicitly upgraded; document the custom HOME sequence.
- Run documentation closure and final independent review. Exact-commit
  Linux/macOS CI is the release acceptance check. The operator permits
  avoiding duplicate local suite execution following successful CI in this
  session. Publication and official bootstrap verification follow.
- Rollback uses legacy read compatibility and original installed file
  ownership. An explicit local profile application is reversible by restoring
  the known identifier names; conflicts are refused in advance.
