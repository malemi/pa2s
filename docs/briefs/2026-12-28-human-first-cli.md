# Human-first discovery, maintenance and health

## Intent

A person who has installed PA²S can discover what it offers, tell whether it
is ready to use, recover from a setup problem and update it without knowing
its implementation paths. Inside a coding client, the existing interactive
tutorial and natural-language requests remain the primary way to learn and use
the product.

Apply the [Command Line Interface Guidelines](https://clig.dev/) on discovery,
concise output, actionable errors, composability and robustness to the actual
installation journey. PA²S already has commands and workflows for these tasks.
The December 28 UX audit found no `pa2s` command on PATH, a 130-line default
Codex installation, conflicting memory activation instructions, incomplete or
incorrect help, and a memory status command that prints nested Python data. Its
documented store initialization and import behavior means it cannot also serve
as a read-only health query. These are concrete friction points in a new user's
first encounter with the kit.

## Scope

- Provide one discoverable terminal entry point, `pa2s`, for help, status and
  update. A bare invocation and `pa2s help`, `-h` or `--help` lead with the
  common tasks and the in-client tutorial prompt. `pa2s --version` reports the
  same locally observed version as status. Help and version are available
  offline and outside Git. Reuse the installed discovery, installer and
  diagnostic capabilities. Each entry describes its purpose, examples, the
  applicable next step and where to find details. Do not duplicate installer,
  memory, board or model-budget logic.
- Make the ordinary installer output concise and specific to the installed
  clients, features, activation choices and result. Show progress when there
  is a material wait. Move per-file plans and success lines, raw helper data
  and routine diagnostics out of the default output into verbose output or
  accessible logs. Keep meaningful conflicts, failures and backup summaries.
  End with one coherent summary of actual installed clients/features and the
  next actions, without duplicate restart or activation hints. Include Codex's
  native hook trust procedure when applicable and distinguish a required action
  from an optional capability.
- Correct the following measured help and argument-handling defects. Support
  conventional help invocation at the applicable command levels, accurate client-specific
  examples, consistent success/failure exit status and useful error messages.
  - `recall --help` currently shows only search help. `recall -h` and
    `recall --help` list operations, with help for individual subcommands.
    Reserve bare `recall help` for help rather than importing and searching for
    that word; `recall search help` remains the explicit search for the word.
    Keep the remaining implicit search forms and explicit command reference.
  - `ai-help.sh --help` emits the raw inventory with an incorrect Codex command
    hint. `ai-help.sh -h` and `--help` explain the accepted inputs independently
    of inventory output; examples are valid in the selected client.
  - `ai-tutorial.sh --help` reports an unknown section and exits successfully.
    `ai-tutorial.sh -h` and `--help` explain inputs and examples; an invalid
    section exits nonzero with a recovery action.
  - `ai-budget.py -h` and `--help` currently reject the flag. Both display
    the command's supported actions and examples with exit status zero.
  - `board status --json` currently rejects the flag that works in
    `board --json status`. Accept both forms and retain their structured output.
  - An empty low-level `recall resume` result explains how to make a handoff
    available or select another existing one, as applicable. Conversational
    selection and ambiguity handling belong to the continuity brief.
- Format `recall status` output for humans and document its initialization and
  import effects, including how to use it to start recording in a repository
  outside the documentation harness. Preserve those effects, its outside-Git
  behavior and its existing `--json` contract. Direct users who only want to
  inspect state to `pa2s status`.
- Offer a concise, strictly read-only `pa2s status` view of installed version,
  clients and features, relevant activation or trust states and current project health.
  Distinguish ready, disabled, absent, attention required and unknown states
  according to the available evidence. Report the reason and an available
  recovery action for an actionable state. Reuse existing fact providers in
  read-only mode without initialization or import. Provide `--json` for
  automation and detailed diagnostics on demand. A status query works offline,
  before repository setup or memory-store creation, and outside a Git project
  with an explicit project-not-applicable state.
- Record or reliably derive actual installed client and feature inventory and
  release version for copy installations, keeping it correct through installation,
  update and removal. For an older installation without metadata, derive what
  the owned installed assets and records establish; label unreliable or mixed
  values explicitly unknown or mixed with a recovery action. For a symlink
  installation, report the actual source checkout revision and whether it has
  local modifications, or unknown if it cannot be read. Do not equate the
  documentation protocol version with the release version, or a dirty or
  untagged checkout with a particular release. `--version` reports unknown
  explicitly if the version cannot be established.
- Make `pa2s update` invoke the supported release bootstrap for copy
  installations with the full installed inventory. Update every installed
  feature and client to the target release without adding or activating
  choices; include required dependencies under the existing installer
  contract. Infer prior selection reliably from owned records for installations
  predating metadata. If the inventory or mode is inconclusive, refuse the
  update with actionable instructions for an explicit bootstrap selection;
  never guess from detected clients or default features. Preserve `--dry-run`,
  `--yes` and `--ref` where the release bootstrap supports them. If offline,
  explain download failure, preserve the current installation and provide the
  next action. An installation predating the launcher gains it through the
  published bootstrap, with documented instructions to preserve the installed
  clients, features and activation choices on that first upgrade. For symlink
  installations, provide the actual checkout location
  and concrete supported instructions to quiesce affected sessions and writers,
  update that checkout and reinstall in symlink mode with the established
  selection. Do not modify the source checkout from `pa2s update`, including
  a dirty or shared checkout. Surface restart and trust requirements, and
  report partial or refused updates when ownership checks preserve modified
  assets; do not claim a uniform new version when it is unverified.

## Boundaries and presentation ownership

Daily operation stays agent-mediated. The terminal entry point is a small
common interface to existing maintenance capabilities. The user need not
learn a second vocabulary for handoffs, board exchanges or documentation
workflows. This brief owns common help and installer output, the maintenance
commands, general status, and low-level empty-resume recovery. It also owns
the corresponding setup, discovery, maintenance and troubleshooting journeys
in the README, user guide, command reference, tutorial and public site.

The [continuity and coordination brief](2026-12-28-conversational-continuity-and-coordination.md)
owns the conversational handoff and recall, board exchanges and dashboard
opening journeys. The [documentation lifecycle brief](2026-12-28-conversational-documentation-lifecycle.md)
owns the managed-repository task journey. Coordinate the shared tutorial,
README, guide, command reference and public site changes by journey so the
entry points and advertised client support remain consistent.

## Constraints

- Use the existing installation ownership mechanism for the new entry point in
  both copy and symlink modes. Keep the installer root at `~/.config/pa2s`;
  preserve supported runtime root overrides and handle a safe durable per-user
  bin destination (such as `~/.local/bin`). Do not install the launcher in a
  transient virtualenv, toolchain directory or foreign-owned bin directory.
  Leave every foreign `pa2s` executable in place, even when the ordinary
  installer backup policy would allow replacement. If an earlier PATH entry
  shadows the launcher, or no suitable writable durable bin is on PATH,
  report the reason, finish installation and provide the actual maintained
  launcher path under the canonical installer root and a concrete PATH setup
  instruction. Do not silently modify shell startup files. Preserve installed
  features, activation settings, owned and foreign assets, recorded backups
  and local data on update or removal according to the existing ownership
  contract.
- Continue supporting Linux and macOS with declared Bash and Python versions,
  including normal interactive and non-interactive installations. Distinguish
  supported capabilities by client and optional feature. Do not require a new
  dependency or model call for ordinary terminal maintenance.
- `pa2s status`, version and help, including the low-level help flag routes,
  do not create or import session stores, change permissions or configuration,
  activate hooks or start services. Legacy `recall status` is the documented
  import and initialization operation and remains so. An unavailable or unreadable
  state must remain unknown with a diagnostic. In particular, do not claim that
  Codex hooks are trusted without an authoritative trust reading. No secrets,
  private session contents or unnecessary private paths appear in the summary
  or structured status output.
- Preserve existing supported command forms and machine-readable contracts,
  apart from the explicitly reserved `recall help` shorthand. Document its
  replacement explicit search form.
  Human output and progress must not contaminate JSON or other structured
  stdout. Use appropriate exit status and stderr for failure diagnostics. Keep
  useful errors visible in non-interactive runs and report any incomplete setup
  accurately.

## Acceptance

1. A fresh isolated installation using the shipped bootstrap emits no per-file
   plan or success lines, raw helper dumps or duplicate closing hints by
   default, and one coherent closing block stating what was installed, which
   action is required and how to start the tutorial. Detailed diagnostics
   remain accessible on demand, and actual errors remain visible. Check default
   and optional-feature setups, dormant and active memory, and the Codex trust
   case. Record transcript size and required actions against the audited
   130-line Codex setup. A first-time evaluator can follow the transcript and
   find `pa2s` help without an extra command reference.
2. Verify the installed PATH-resolved command in copy and symlink mode and
   after repeated installation. Test a safe durable PATH destination, an
   earlier foreign `pa2s` shadowing that destination, an existing foreign
   executable at the intended destination, and a PATH with no writable durable
   destination (including transient virtualenv or toolchain entries). Foreign
   executables remain untouched, and the last two failure routes and the
   shadowing route yield working explicit fallback instructions. Test offline,
   outside-Git `pa2s --version` and help, supported runtime overrides and
   uninstall. Verify actual installed paths and platform-specific behavior
   on Linux and macOS, using the existing installation CI where needed.
3. Use an earlier candidate or released copy installation that already contains
   the launcher, with a non-default optional feature and a subset of clients.
   Update it with `pa2s update` to a distinct target through the actual release
   bootstrap path. Verify the actual owned installed content of every retained
   feature and client matches that target, with no added client/feature or
   activation. Separately test a legacy pre-metadata installation through a
   controlled fixture invoking the candidate launcher, with reliably inferable
   inventory and with ambiguous inventory that refuses without mutating files.
   The currently published predecessor has no launcher; verify the documented
   first upgrade to the candidate through the bootstrap itself. Distinguish
   local release-shaped verification from any update between published releases.
   Verify preserved data,
   activation, foreign assets and recorded ownership including modified-asset
   conflicts. Check `--dry-run`, `--yes`, `--ref` using the existing bootstrap
   behavior and an offline download failure. In symlink mode, verify update
   produces concrete checkout instructions without changing the source or
   running sessions, then follow the supported procedure in a disposable
   checkout and verify the result.
4. Run each exact audited help or argument route listed in Scope against
   installed commands. The top-level recall help lists its operations without
   importing; `recall help` does the same and `recall search help` still
   searches. Help and tutorial scripts explain their own inputs, budget help
   works with either spelling, and examples match the user's installed client.
   Invalid input returns nonzero with actionable diagnostics. Empty resume
   provides a usable recovery step. Both placements of the board JSON flag
   return equivalent valid JSON. Existing machine clients retain structured
   stdout and invocation semantics. Verify `recall status` output clarity and
   demonstrate that it retains store initialization, import, existing JSON and
   outside-Git behavior.
5. An evaluator can use `pa2s status` alone to distinguish an uninitialized
   project, a ready installation, a deliberately dormant optional feature, a
   missing feature, an actionable setup problem and an unavailable reading.
   Check observed copy release version and installed inventory, predecessor
   installations with established or unknown metadata, and the actual source
   state of symlink installations including local modifications. In isolated
   project and home setups, verify human output, valid JSON, accurate recovery
   (including Codex trust where supported) and truthful offline and outside-Git
   results. Verify that `pa2s status`, version and help leave existing files
   unchanged, perform no memory import and create no memory, board or
   supervision state.
6. On the actual installed Claude Code, Codex and Antigravity CLI, verify that
   the discovery examples are valid and lead to the installed interactive
   tutorial or task-oriented help without a copied path, incorrect client
   syntax or additional undocumented setup. Complete one actual native
   tutorial journey from the installation or help prompt and exercise a
   relevant help action; focused discovery and invocation checks on the other
   clients suffice for this brief. Check the installed OpenCode discovery
   paths according to its declared support, and avoid promises about Muse that
   exceed verification. Record the observed client versions, input, result
   and limitations, and distinguish real interactive experience from automated
   or model-led evaluation. The maintained public presentation reflects the
   verified support.

## Assumptions

- The existing scripts and tutorial remain the starting point. The plan will
  determine which shared reporting and discovery logic they can expose without
  introducing another implementation of the same capabilities.
- PATH enrollment depends on the user's shell environment. Discovery works
  immediately when a suitable durable user-writable directory is already on
  PATH and unshadowed; otherwise the explicit maintained launcher is usable
  and the installer describes the supported shell setup.
- Tooling can demonstrate successful native installed journeys without paying
  for broad model trials. A fresh model-led evaluation can measure discoverability
  and task completion when a human evaluator is unavailable. Human usability
  remains unmeasured until a new human user actually exercises the workflow.
