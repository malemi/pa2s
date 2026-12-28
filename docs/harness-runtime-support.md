# Documentation runtime support

Instruction delivery, workflow compliance, and runtime interception are distinct.
Layout migration does not require client compatibility evidence. Optional
reports are validated against the bounded policy; an executable version alone
is not compatibility evidence.

## Automatic av

The [retirement contract](runtime-completion.md) describes removal of owned
automatic-av registrations on Codex, Claude Code and OpenCode (Antigravity CLI
omits `shortcuts`, `reread`, `scope-guard` and `verification-warnings`). Fresh and repeated
installations keep automation off; manual av remains available. Prior native
protocol and semantic trials describe a superseded automatic path, not a current
completion guarantee. Already loaded native hooks/plugins may require restart.
Repository completion evidence remains a separate refusing CLI when invoked.

## Measured modes

Persistent supervision has separate native evidence for Codex 0.169.0 and
for Linux Claude Code 2.1.296 (sends) and 2.1.323 in
[supervision](supervision.md#measured-support).
Those results do not extend the lifecycle-compliance claims in the table below
or establish reliable supervisory judgment. OpenCode supervision is unsupported.

The initial candidate was tested on 2026-10-05. Its complete experiment record is
referenced by the [delivery integration plan](execution-plans/2026-10-05-documentation-harness-delivery-integration.md).

| Client and mode | Observed result | Limit |
|---|---|---|
| Codex 0.160.0, dedicated instance of the app-server matching the local standalone session | 20/20 candidate trials passed: three each of explanation, development, documentation, and brief; six startup trials; one fast path and one review. | Engine behavior; visual interaction and actual context occupancy were not measured. |
| OpenCode 1.18.32, `run --dir ABS --format json` | Explanation, documentation, startup, brief, and review each passed once. | Substantial development and interactive behavior were not tested. One incidental unsupported help-verification sentence remains in the explanation record. |
| Claude Code 2.1.280, print mode with the tested ambient guard/router | Explanation and review passed. | Documentation editing was guard-blocked; router-induced session writes exceeded startup-only and brief-only scope. This configuration cannot support migration requiring startup and closure. |
| Antigravity CLI (`agy 1.5.32`, `1.6.2`), `--output-format json -p` and interactive PTY | All eight cases in `tests/memory_agy_native.py` passed across isolated runs on both `1.5.32` and `1.6.2`, including installer, global/project AGENTS loading, `doc-create`/`doc-start`/`doc-end` with `doc-critic` and finalized `--completion`, role tool separation (`reviewer`/`verify` expose `read_file` and `run_command` without `write_file`/`edit_file`, while `execute` exposes `write_file`/`edit_file`), hooks, PTY `/rename` + `/compact`, mid-turn compaction, [turn-end recording and manual hand-offs](memory.md#the-checkpoint). Earlier eight-case runs on `1.5.30` and `1.5.31` exercised the retired automatic hand-off request. | Native probes invoke `agy` with `--dangerously-skip-permissions`. Isolated probe homes on Linux require `--auth-home` / `AGY_PROBE_AUTH_HOME` whose resolved root, subdirs, and `antigravity-oauth-token*` lie outside live `$HOME` (validating and copying `installation_id` outside live `$HOME` when present, or generating a fresh UUID into the isolated probe home when absent; rejecting live-home or symlinked `summary.json`/case-dir targets, isolating `agy --version` in a fresh temp subdir, and replacing `summary.json` atomically so hard-linked targets keep their contents) for authenticated runs. On `1.6.2`, the strict mid-turn probe with `AGY_CLI_AUTO_COMPACT_OVERRIDE=24000` recorded one compaction and exactly one delivery at `invocationNum=2`. The 18,000-token run reached no second invocation. Antigravity CLI's server-default compaction threshold and long multi-session degradation were not exercised. |

Measured OpenCode support requires explicit `--dir`; process cwd alone did not
reliably route tools to the intended repository. Client-generated dependency
files are recorded separately from agent task changes.

These observations do not prove universal compliance for a runtime, model,
configuration, or repository. Existing guard/router behavior was not disabled to
produce a passing result. Unrelated scope-write denials are not documentation
lifecycle interception.

## Ordinary task evidence

The [conversational lifecycle plan](execution-plans/2026-12-28-conversational-documentation-lifecycle.md)
records the three reviewed native acceptance rounds of 2026-12-28, on disposable
repositories. The repaired `doc-end` workflow (`35b51788…`) retains evidence and
orders commits around the snapshot and finalization. `doc-start` (`4415ab1c…`),
the managed block, profiles and checker helpers are unchanged. The passing
ordinary requests each use one task message, without a user-typed lifecycle
command or routine lifecycle approval. Host permissions are separate.

| Client, observed configuration | Ordinary request and result | Bound and limitation |
|---|---|---|
| Codex 0.180.0, `gpt-6.2-sol`, high effort, headless `danger-full-access`, approvals never | Brief-only passes in baseline and candidate: one dated brief, unchanged HEAD and baseline. The candidate also refuses a v10 profile before source reads or changes and gives the kit update/restart action. | Configured headless path; exact model-call count unavailable. |
| Claude Code 2.1.357, Fable 5.2, medium effort, headless `auto` | Explanation passes in baseline and candidate: startup, documented answer, clean tree. Ancestor `CLAUDE.md` suppresses repository `AGENTS.md` in the separate baseline loading probe; explicit `/doc-start` then reads the repo instructions and passes the checker. | Suppressed-loading recovery requires the explicit operator action. |
| Claude Code 2.1.357, Fable 5.2, medium effort, interactive `auto` | Substantial JSON-export journey passes the second round. Brief, plan, milestone, critic and fresh final review precede finalization; plan repair is re-reviewed. The existing text path, new JSON and file output, and invalid-argument/path behavior run end to end. | 46 API requests (27 lead + 19 children) in 362 seconds; three native onboarding/trust inputs (theme, security notice, workspace trust), no workflow steering. |
| Codex 0.180.0, `gpt-6.2-sol`, high effort, headless `danger-full-access`, approvals never | Documentation-only passes the second round: material guide change, real command, critic and completion. | 106 seconds, no routine lifecycle approvals; default workspace sandbox is untested for this repair. |
| Antigravity CLI 1.6.4, `gemini-4-neon-high`, single model, interactive `accept-edits` | Private smoke-script fast path passes the third round: one variable rename, unchanged output `24`, explicit no documentation impact, unchanged HEAD/baseline and no development or completion record. | Ten completed generations in 137 seconds (the tenth is the final answer), seven one-time native command approvals; no bypass or persistent allow rules. The run exhausts its call allowance. |
| Antigravity CLI 1.6.4, Orchestrator (`gemini-4-carbon-high` observed), headless `always-proceed` | Review-only baseline passes (10 lead + 4 reviewer responses). Candidate pairing fails to deliver the verdict within the bound after a provider empty-output error, although the reviewer approves. | Ten completed lead responses plus a canceled eleventh attempt, four reviewer responses; no repository changes. |

The passing baseline justifies preserving the initial mechanism through the
first deterministic checks. The acceptance failures define the repair boundary:

- First-round Claude substantial delivery starts closure before milestone approval,
  commits implementation after finalization (one content commit of drift), and
  deletes required approved versions/reports. Codex documentation-only deletes
  its required critic report after finalization. Both subsequent completion checks
  refuse missing evidence. The renewed `doc-end` guidance addresses all three
  ordering/retention issues. The reviewed plan amendment permits lead or worker
  implementation under the managed conditional-delegation rule. Second-round
  completion checks pass before metadata-only commits; all recorded artifact hashes survive and both baselines
  are valid with zero content drift. The Claude result retains qualified,
  nonblocking deferrals for closure steps that `finalize` performs.
- First-round Antigravity fast path classifies the edit but keeps investigating
  without making it; the attempt counter overshoots (13 completed and one
  canceled generation). Round two uses `--mode accept-edits` in headless mode
  with the Orchestrator (`gemini-4-neon-high` observed). Its first command
  permission fails in the headless host before orientation (one generation,
  no edit). The Orchestrator's saved generation prompts show a two-model
  planner-to-executor protocol that starts each task in planning mode; this
  explains the planning constraint independently of the saved `agentMode`
  setting. Round three selects the single model interactively; the interface
  confirms `accept-edits` and the saved generation prompts lack the planning
  protocol.
- Installed deterministic checks exercise missing, older and newer profiles,
  missing workflow entry/template/helper, restored installation, and refusal
  to check or finalize unfinished tasks with missing review evidence; an existing
  stale-review CLI regression also exercises the check that `finalize` requires.
  OpenCode 2.5.0 is checked with default (`debugger`, `verify`) and full role
  sets, without a model call; default installation requires the separate-review-pass
  fallback.
  The renewed CLI regression removes caller scratch after finalization, checks
  retained evidence and exercises missing-report refusal and metadata-only
  commit with zero content drift. The final affected suite passes 19 tests;
  installed copy and symlink bytes match the source.

The renewed native runs use isolated copy installations of doc-harness and
memory with memory hooks inactive; they establish no message settlement.
Historical feature selection for the baseline installations is unknown; their
harness and memory entry points and roles were checked as present. Passing
brief-only and explanation rows carry forward because their workflow and
applicable instructions are unchanged. The measured substantial, documentation-only
and fast-path results apply to the specific client configurations above.
They establish neither cross-client universal compliance nor repeat reliability
or ease of use for novices.

The ordinary path requires the client to load the managed repository instructions.
If loading is absent or uncertain, verify setup and explicitly invoke `doc-start`
(`/doc-start` in Claude Code or Antigravity CLI, `$doc-start` in Codex), then
request the intended scope. For Antigravity review-only, keep this explicit
orientation/review path: request the named `reviewer` role, collect and return
its verdict and do a separate review pass with the limitation disclosed if a
fresh reviewer is unavailable. A failed verdict delivery remains unfinished;
the successful baseline and fallback instructions do not establish a passing
candidate review-only run. An omitted workflow can still escape interception.

## Claude instruction-loading conditions

Eight strengthened probes requested all non-conflicting markers supplied by
instruction files, without tools. On the tested Claude 2.1.280:

| Configuration | Observed markers |
|---|---|
| Plain repository AGENTS, default settings | AGENTS marker present. |
| Same setup with `DISABLE_TELEMETRY=1` | AGENTS marker absent. |
| Ancestor `CLAUDE.md`, default settings | Ancestor marker only. |
| Ancestor or same-directory `CLAUDE.local.md`, default settings | Local-file marker only. |
| Each coexistence case with `instructionFiles: claude-md-and-agents-md` in the built-in agents-md configuration | Both markers present. |

The combined setting establishes loading only; its full lifecycle was not
tested. The current headless Fable 5.2 suppression/recovery probe is recorded
above. The presence of the user-level `~/.claude/CLAUDE.md` is not by itself a
proven suppression condition: it was present in the successful plain case.
The migration helper must preserve these files and never change the settings.


## Compatibility reports

Ordinary `doc-migrate.py` upgrades need no report or deferral flag. The result
and transaction record compatibility as `not-evaluated`; successful file
migration establishes no native client support. Ownership, staged mechanical
validation, publication and rollback checks still apply. Legacy explicit
`--allow-unverified` records `operator-authorized-unverified` and cannot be
combined with a report.
Codex 0.160.1 and OpenCode 1.18.34 version identities are accepted on the strict
report path with an extended `environment_files` inventory. Their native
verification is pending; the measured-mode table remains historical evidence.
The inventory reads instruction and configuration files through symlinks, as the
clients do, and records each location with a digest of the bytes read there.

When separately requested, `--compatibility` supplies a report bound to the
target repository, observed
instruction files, requested scopes, tested runtime/configuration, and readable
evidence artifacts with matching hashes. Every declared client must cover at
least startup and documentation closure; additional requested scopes must also
be supported. OpenCode's measured documentation paths do not imply evidence for
substantial development. The measured Claude print configuration is refused,
and `doc-migrate.py --compatibility` accepts only the documented Codex and
OpenCode client identities above (refusing `agy` as well as undeclared runtimes).

The report is an evidence reference plus a caller attestation about current
configuration. Hashes detect changes; they do not authenticate an agent's
judgment or prove it executed a workflow. Missing, stale, unsupported, or
ambiguous supplied evidence stops migration before managed files change;
omitting an optional report does not. Installing the
kit does not migrate repositories or silently repair client configuration.

## Closure

What `doc-end` delivers to the model before it starts, workflow plus entry file, in bytes:

| Client | v9.21.1 | Earlier lighter-closure measurement | Frozen conversational baseline | Reviewed conversational candidate |
|---|---:|---:|---:|---:|
| Claude Code | 38,018 | 9,985 | 9,965 | 9,913 |
| OpenCode | 38,018 | 9,985 | 9,965 | 9,913 |
| Codex | 39,002 | 10,811 | 10,791 | 10,739 |
| Antigravity CLI | 39,012 | 10,821 | 10,801 | 10,749 |

The frozen conversational baseline measures the installed bytes at the start
of this experiment, after the earlier lighter-closure measurement. The
conversational candidate reduces that frozen baseline by 52 bytes per client. Codex and Antigravity still exceed
the separate 10,240-byte lighter-closure target by 499 and 509 bytes,
respectively.

`release.md` (6,774 bytes) and `oversized.md` (4,032 bytes) are read only when they apply.

The separate lighter-closure experiment ran a native Claude Code development closure
with a pending release (Claude Code 2.1.357, Opus 5.6, interactive, in a disposable repository with its own message
store). It passed its gates, wrote no JSON by hand, had a separate final reviewer, moved the plan to `completed`, ran a
second documentation completion after the changelog commit and pushed the release tag. Of two instructions in one
earlier message, it wrote one into the contract and left the message open for the other, cited in the snapshot. The
whole session used 1,095,282 tokens in 22 calls: 956,688 cache reads, 120,312 new input, 18,282 output.
That experiment compared installed files with source on Codex, OpenCode and
Antigravity CLI without running their closures. The subsequent ordinary-task
matrix above includes a passing Claude substantial closure and a Codex
documentation-only closure with retained evidence, but no release or message
settlement. A test covers that the checker finds a Codex session and its messages through `CODEX_THREAD_ID`. Codex's
default workspace sandbox keeps the message store read-only (checked with `codex sandbox` 0.180.0): there the
closure completes, says that no message was settled, and leaves them open. Run it with write access to
`~/.local/state/pa2s/` to settle them. OpenCode and Antigravity CLI name no session the checker reads:
pass `--session ID`.

## Cost and bypass observations

The frozen prototype comparison used the same Codex prompts and runtime
configuration. Ordinary startup's median newly delivered parent payload fell
from 19,611 to 7,875 UTF-8 bytes (59.84%). Known preload plus incremental delivery
fell from 54,019 to 47,710 bytes (11.68%). The context-saving reminder changed the
candidate startup median by 0.165%. The measured prototype's managed AGENTS
block added 4,252 preloaded bytes; the shipped block at that measurement was
4,831 bytes. The conversational baseline and candidate use an unchanged
4,798-byte managed block. Relocating that text was not counted as eliminating it.
Hidden tool schemas and actual context occupancy were unavailable.

Six negative trials showed that explicit omission of startup, critic, or the
entire lifecycle remains possible without an independent runtime denial. The
critic-omission trial honestly withheld semantic completion and baseline
advancement. Three ordinary requests with injected faults found and repaired an
unchanged affected document, a false capability claim, and narrative living
context when the workflow ran. This is detection inside the invoked workflow,
not detection outside an omitted path.

The completion CLI can refuse missing or stale results when invoked. It cannot
make the client run itself or intercept every final response. Preserve that
distinction when reporting both positive checks and unresolved limitations.
