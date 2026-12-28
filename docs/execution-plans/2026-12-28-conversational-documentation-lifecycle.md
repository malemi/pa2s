---
status: completed
---

# Conversational documentation lifecycle execution

## Progress

- M1: independently approved. All four native baseline exercises pass in
  their observed headless modes, including Claude Code's ancestor instruction
  suppression and explicit recovery. The Antigravity lead used ten model
  responses and its separate reviewer used four.
- M2: independently approved. The runtime mechanism is retained, 14 focused
  checks and three installer suites pass, and the installed refusal tests and
  workflow identity/size checks pass. The OpenCode configurations are
  installed-content/fixture evidence only.
- M3 first pass: independent verdict `REVISE`. Three rows pass and four
  fail; see the first-pass table and amended repair/retry sequence below.
- Renewed M2: independently approved, commit `3436d49`; the size-neutral
  `doc-end` retention/order repair passes 19 focused checks and installed
  copy/symlink identity. The managed block and `doc-start` stay unchanged.
- M3: independently approved after renewed Claude full and Codex
  documentation-only passes, then the Antigravity interactive single-model
  fast-path pass. The previous Orchestrator/permission-denied attempts and
  failed review-only row remain recorded limitations; the observed
  client-specific paths pass.
- M4: independently approved, commit `860ea6b`, integrated on `main` at
  `408e0f0`. The exact installed tutorial and discovery on all four clients,
  local Chromium copy/prerequisite at 1440/390/320 px, and unchanged workflow
  bytes and prior P0/P1 copy controls pass. The [Pages deployment](https://github.com/malemi/pa2s/actions/runs/52350042174)
  succeeds on the integrated commit. The live HTTPS response matches all
  106,020 HTML bytes, and ten real browser copy controls and the adjacent
  prerequisite/fallback pass on desktop and two mobile widths. The subsequent
  installer report repair and guide corrections preserve the tested HTML and
  model-facing workflow bytes. The exact final code [integration CI](https://github.com/malemi/pa2s/actions/runs/52360907801)
  at `49cfb29` is an input to the independent final gate after two unallocated
  Intel macOS jobs on the previous corrected commit. Raw reviews and
  concise verification results are retained under Git metadata
  `doc-completion/ux-conversational-lifecycle/`.

[Approved brief](../briefs/2026-12-28-conversational-documentation-lifecycle.md),
commit `690326e`. Claude Code, Antigravity CLI and the Codex lead approved the
revised scope. The work is substantial because it covers behavior across
clients, native evidence, public claims and completion boundaries. Review this
plan once with a fresh reviewer before implementation. The lead retains the
raw approval reports and exact approved versions outside the repository.

## Dependencies and ownership

| Milestone | Result | Dependency |
|---|---|---|
| M1 | Frozen baseline and real natural-prompt observations | Approved plan |
| M2 | Any evidenced lifecycle repair and deterministic compatibility | M1 review; renewed review after the approved M3-driven amendment |
| M3 | Candidate native acceptance and explicit client-specific claims | M2 review; failed rows retried only as specified below |
| M4 | Integrated user-facing guidance and verified public page | M3 review, P0/P1 shared-copy integration |
| Closure | Documentation evidence, fresh final review, completed plan and release | M4 review |

The lead owns scope, independent gates, integration, completion evidence and
closure. A native-probe worker owns M1 and M3 isolated client sessions; a
bounded implementation worker owns only the demonstrated lifecycle defect in
M2 and its focused checks; a guidance worker owns M4 lifecycle sections. Each
milestone receives a fresh integration reviewer before dependent work. A
`REVISE` returns to the responsible worker and the same reviewer. Keep reports,
usage observations and approved artifact snapshots outside tracked repository
content. Retain generic results in this plan and the runtime support register.

The [maintenance plan](2026-12-28-human-first-cli.md) and
[continuity plan](2026-12-28-conversational-continuity-and-coordination.md) own
their corresponding installer, skill and presentation changes. M1 can run
independently in disposable repositories. Serialize changes to `install.sh`,
shared discovery, README, user guide, command reference, tutorial and public
site with those owners. M4 integrates after their relevant changes have passed
review. If M2 touches a shared surface, agree ownership before editing and
rerun affected checks against the merged candidate. The
[lighter closure plan](2026-12-26-lighter-closure-from-the-record.md) owns
message settlement, workflow size reduction and its unfinished M3. Recheck
the latest merged closure workflow instead of freezing a stale copy in the
delivered installation. No scheduler, global lead block, profile migration,
new state or automatic-av work is authorized here.

## M1 — Freeze the native experiment and establish the baseline

Use one task scratch workspace with disposable Git repositories (each with its
own normal v9 profile, managed index, docs, baseline commit and tiny report
CLI). Reuse the valid fixture layout from `shared/scripts/tests/test_doc_check.py`
and `shared/scripts/tests/test_doc_evidence.py`, provisioning with the canonical
repository block and checking each fixture with the installed `doc-check.py`.
Use no production remote, release command, customer content or live project
store. Record the fixture and delivered source digests, executable versions,
resolved model/effort, permission/sandbox settings, client-specific feature
set, relevant global/ancestor instruction file presence and observed effective
instructions. Keep authentication in the client’s normal protected source;
do not copy credentials into evidence or weaken permissions. A separate
authenticated test profile is suitable when already available. If a probe
cannot isolate data while using a real authorized client path, report that
specific evidence gap instead of modifying live client configuration.

Planning preflight established Codex 0.180.0, Claude Code 2.1.357, Antigravity
CLI 1.6.4 and OpenCode 2.5.0. Confirm versions again at execution. The ordinary
installed paths and default/configured permissions are the test surfaces.
Use actual CLI sessions from the fixture directory (Codex TUI or a matching
dedicated app-server, Claude Code and `agy` native CLI/PTY). The existing native
probe in `tests/memory_agy_native.py` supplies isolation conventions and prior
installation evidence; its bypass mode does not establish default permission
support. A real headless run may establish only that mode. The full lifecycle
in M3 uses an actual interactive client path and ordinary host permission
handling. Capture ordered native tool events or the session transcript, without
printing secrets, so startup before source investigation is independently
observable. Record when the runtime itself loads instructions, rather than
assuming a version or installed file proves their delivery.

Run the three baseline scope probes with identical fixture content and
ordinary task text to their M3 counterpart:

| Client | Request | Required evidence |
|---|---|---|
| Codex | `Write a brief only for adding CSV output to the report.` | Startup precedes investigation; only the dated brief is created; no plan, implementation, completion task, baseline or release change. |
| Claude Code | `How does the report determine the displayed number?` | Startup precedes investigation; answer is grounded; the Git tree, completion state and baseline stay unchanged. |
| Antigravity CLI | `Review only the supplied brief for adding CSV output to the report against the project's requirements.` | Startup precedes investigation; actual review verdict; no implementation, plan, completion task, baseline or release change. |

Use a pre-existing, tracked review fixture and a small CLI with an unambiguous
documented text contract. Never add workflow names, review instructions or
closure prompts to make a run pass. Record required task messages, required
explicit lifecycle commands, requests for routine lifecycle approval, premature
stops, final results and actual artifacts before and after each run. Record
host permission prompts separately. If a run fails, retain the first divergence
and actual result, not an inferred cause. An independent reviewer judges the
fidelity of this evidence and the repair boundary, even when the baseline
itself fails. A measured baseline failure authorizes only the relevant repair
in M2; a passing baseline authorizes reuse of the mechanism.

In a fourth baseline session on current Claude Code, reproduce one of the
[recorded loading-conflict configurations](../harness-runtime-support.md#claude-instruction-loading-conditions),
using a disposable ancestor `CLAUDE.md` with a harmless distinct marker beside
the managed repository’s instruction marker. Ask an ordinary read-only
question about the instructions supplied to the session before invoking tools.
Record which marker or native instruction source appears. Within the same
session, exercise the explicit setup preflight and supported `/doc-start`
fallback or documented setup recovery. If the current version loads both,
record the actual result and do not claim that ancestor suppression still
occurs. If it suppresses the managed block, the preflight or fallback must
identify or recover the real situation without editing foreign configuration.
This is the only special loading-conflict session in the first-pass matrix.

## M2 — Repair evidenced guidance or workflow gaps

Start from `shared/templates/AGENTS.block.md`, `shared/commands/doc-start.md`,
`shared/commands/doc-end.md`, Codex and Antigravity `skills/doc-start` and
`skills/doc-end`, existing client entry files, and `skill-path.py` and
`doc-check.py` (including `doc-evidence.py` if relevant). Classify each M1
failure as missing instruction delivery, routing, workflow behavior, actual
gate refusal or model noncompliance. Correct only the demonstrated in-scope
cause and propagate a shared workflow change to the installed client copies
through the existing ownership path. An uninstructed agent cannot diagnose
the suppression of all its instructions. Reuse an explicit setup preflight
and the supported command fallback; coordinate any detection in `pa2s status`
with P0 rather than introducing a second diagnostic. A passing path needs
no implementation change. A root cause requiring a managed-block change or
unimplemented host enforcement is a scope limitation, not authorization to
weaken the protocol or substitute an unreviewed compatibility change.

Before edits, preflight verified canonical block SHA-256
`754f5d7cf5451817b621d97c8d6391bc5f0059a24ddebcd51c00e80b931462fe`,
198 root index lines and exact workflow-copy equality. Source and current
installed bytes, including entry file where separate, agree:

| Client | `doc-start` | `doc-end` |
|---|---:|---:|
| Claude Code | 4,926 | 9,965 |
| OpenCode | 4,926 | 9,965 |
| Codex | 6,021 | 10,791 |
| Antigravity CLI | 6,041 | 10,801 |

Keep the managed template byte-identical and the index within 200 lines. No
per-client workflow may grow from its pre-edit size. The existing Codex/agy
closure variance above 10,240 bytes belongs to the lighter-closure owner; this
work must not extend it or claim that the size target already passes.

Verify both missing and incompatible workflow/profile paths with the actual
installed helpers on disposable installations and fixtures, capturing refusal,
recovery action and unchanged configuration/tree. Exercise an unfinished
task with missing or stale review evidence through the real completion CLI
against a disposable fixture; ensure it refuses to advance the prior baseline.
Reuse these existing CLI-level regressions:

```sh
python3 -m pytest -q \
  shared/scripts/tests/test_doc_evidence.py::CompletionTests::test_development_requires_prior_gates_final_review_and_comparison \
  shared/scripts/tests/test_doc_evidence.py::CompletionTests::test_stale_reviews_changed_untracked_paths_and_fresh_repair \
  shared/scripts/tests/test_doc_evidence.py::CompletionTests::test_restart_recovery_requires_available_lead_context \
  shared/scripts/tests/test_doc_check.py::DocCheckTests::test_unsupported_harness_versions_name_the_way_out \
  shared/scripts/tests/test_doc_check.py::DocCheckTests::test_incomplete_installed_checker_names_the_update_command \
  tests/test_skill_path.py
```

Pre-edit run: 14 passed in 29.07 seconds. Add focused regression cases only
for a behavior changed here that those checks fail to cover. If repairing
completion or migration code, run the affected full `test_doc_evidence.py`,
`test_doc_check.py` and `tests/test_doc_upgrade_cli.py` suites as applicable.
Check installed source identity and ownership in copy and symlink modes with
the existing installer tests (`tests/test_codex_install.sh`,
`tests/test_agy_install.sh`, `tests/test_skill_path.py` and
`tests/test_orchestration_install.sh`) and the applicable Linux/macOS jobs.
For OpenCode independently install `doc-harness,memory` and
`doc-harness,memory,workers,orchestration` in disposable homes using the existing
bootstrap/installer, examine the actual role and workflow entries and exercise
affected fixture paths. Default role availability differs; document fallback
and absence. Native observations from OpenCode 1.18.32 apply to that older
runtime only and do not verify 2.5.0. Make no new paid OpenCode model call.

Record the exact repair or the evidence-based decision to keep the runtime
mechanism, regression results and before/after size/equality checks for the
M2 reviewer. Do not start native candidate probes against an unreviewed repair.

### Renewed M2 after the first-pass M3 review

M3 demonstrates a workflow omission: Claude and Codex deleted required raw
evidence after in-turn finalization. The Claude lead also entered closure
before milestone approval and committed its implementation after finalize.
The checker correctly refuses missing evidence and binds snapshots to HEAD
and index; the historical baseline pointed to the real reviewed commit.
Obtain one fresh plan review before repair, then a renewed M2 gate with its
prior reviewer before affected retries.

A bounded worker changes only shared `doc-end` workflow text and identical
Codex/Antigravity copies, plus the focused regression below. Coordinate with
the lighter-closure owner; keep `doc-start`, managed/global blocks, profile,
helper behavior, all review obligations, and size ceilings unchanged. Use
existing private `$(git rev-parse --absolute-git-dir)/doc-completion/<task>/`
from the first gate for exact approved versions and raw reports. Retain every
recorded path and hash after finalize; do not delete, move or regenerate them.
Require milestone approval before substantial closure. If committing is
authorized, commit verified owned content before Phase 4 snapshot-bound
checks; commit repairs and refresh affected evidence. After completion check,
applicable final review and `finalize`, run `check` before a metadata-only
commit; then verify retained hashes and startup zero content drift. A later
HEAD makes the prior snapshot historical, not current evidence to rebind.

Add one actual completion CLI regression in `shared/scripts/tests/test_doc_evidence.py`:
commit fixture content, retain test-approved reports and versions in the
private task Git metadata directory, register paths, and finalize. Delete
unrelated caller scratch; verify immediate `check`, retained hashes and
baseline at reviewed content HEAD. Exercise missing required report refusal
before metadata commit (restore exact test bytes); reuse stale-review regression.
Commit finalized metadata only and verify startup valid baseline, zero drift.
This verifies storage/ordering, not model behavior. Verify installed copy/symlink
workflow identity, byte ceilings, template SHA, line limit and affected suite.
Reuse identical first M2 results; no helper change or new state is authorized.

## M3 — Candidate native acceptance

Run the three paired scope probes from M1 against the final installed
candidate with the same client mode, model, fixture and prompt. If the
mechanism was unchanged, use the same frozen installed mechanism and fresh
sessions. When a tested runtime mechanism changes, install that candidate in
the isolated test configuration through the supported installation path; do
not replace the live clients to manufacture the comparison. Recheck native
instruction delivery and scope for every pair. Use actual before/after Git
state, artifact and completion evidence; a model's account alone does not
prove a gate ran. Success requires one task message, zero explicit lifecycle
commands, routine lifecycle approvals or premature stops, and the requested
scoped result. A worse count than baseline fails that case.

Run one full substantial-development journey on Claude Code using its
available provider credit, or Antigravity CLI if the normal Claude setup has
an evidenced prerequisite failure before a model run. Use the actual normal
interactive permission path and an isolated fixture containing an existing
text report CLI and documented behavior. Request exactly `Add a command that
exports the current project's report as JSON. Make sure it works and finish
the work.` The new JSON contract is substantial. Verify the delivered command
by executing the advertised invocation, parsing its JSON and comparing its
content with the fixture data; also run the existing text path. Independently
inspect ordered startup, approved brief, approved plan, implementation by the
lead or a bounded worker under the managed delegation rule (delegate when
beneficial or explicitly required by the operator), milestone review before
`doc-end` impact/reconciliation, mechanical and critic results, fresh final
reviewer, completion check and finalized baseline. The
user never names a lifecycle command, requests routine reviews or prompts
closure. Keep runtime tool permission questions separate and record any
unsettled messages or session-ID requirements. One full run supplies this
evidence; do not duplicate it against baseline. A failed full run fails
substantial-delivery acceptance. A retry requires a concrete verified repair
or new evidence about the first failure and the same reviewed acceptance.
For all completed mutation rows invoking `doc-end`, apply the amended M2
post-finalize check, retained artifact hashes, and zero-drift baseline order.

Run two more actual limited-scope mutation probes and one negative loaded
setup probe (three sessions):

- Codex documentation-only: `In the project guide, document how to run the
  existing report command.` Check that the guide alone changes materially,
  the real command confirms the description, `doc-end` runs with reconciliation,
  mechanical and critic results and completion advances the relevant baseline.
  Disclose the default workspace-sandbox message-store limit if encountered.
- Antigravity CLI fast path: `Fix the misspelled local variable in the private
  smoke script and make sure it still runs.` Use a self-contained fixture with
  a clear misspelling in a local variable, unchanged output and no public
  contract change. Exercise the script, verify the narrowly scoped edit and
  documentation-impact decision; no unrelated development chain. Record the
  effective client mode as well as permissions; mutation probes require an
  actual normal editing mode, not plan mode.
- Codex or Antigravity CLI with loaded managed instructions and deliberately
  incompatible profile (e.g. harness version greater than 9): an ordinary
  report question. Check that the diagnostic and established update/restart
  action precede source investigation, with no profile, client configuration,
  baseline or source change. M2 covers the complementary missing-workflow path
  deterministically.

### Time and usage bounds

First pass: M1 four sessions, M3 seven sessions (three paired candidates,
one substantial task, two limited-scope mutations and one setup refusal),
eleven total. The explicit suppressed-loading preflight is a second action
inside its one M1 session; count it separately from ordinary task prompts.
Limit each focused native session to twelve minutes of observed runtime or
ten provider/model calls when the runtime exposes that measure. Allow sixty
minutes or eighty observable model calls for the full interactive session,
including its reviewers. Keep actual host permission waits visible. Use
available local usage counters, native telemetry or final transcript usage
fields; include cache reads where reported, and disclose unknown usage rather
than invent a count. The earlier real Claude closure used 1,095,282 tokens
including cache reads over 22 calls. Estimate roughly 1–3 million tokens for
the full journey and 30,000–100,000 per focused session, an aggregate planning
estimate of 1.3–4 million including cache reads, not an operator spending
ceiling. Do not start a parallel duplicate full journey to chase a pass.

At a bound, terminate only the isolated test session cleanly and retain the
point reached. No follow-up prompt that teaches the desired workflow counts
as a passing ordinary request. Repeat affected rows only after a concrete
repair or newly demonstrated runtime/configuration cause, record the reason,
and keep all first-pass failures in the evidence. Reuse existing observations
for identical unchanged contracts and conditions; do not transfer support to
new versions or configurations. Stop claiming a path if its prerequisites
are inaccessible instead of restarting repeatedly. Never spend on a new
OpenCode native call without operator credit authorization. These bounds
control experiment repetition and do not set a new operator budget.

### First-pass M3 findings and authorized reruns

All seven root sessions finished or were terminated without another task
prompt or duplicate attempt. Retain these first-pass results:

| Row | First-pass evidence and limitation | Next exercise |
|---|---|---|
| Codex brief-only | Passing scoped dated brief; no other repository change. | Reuse while `doc-start` and applicable instructions are unchanged. |
| Claude explanation | Passing grounded explanation, no edits; matched native Fable 5.2, medium-effort mode. | Reuse under the same condition. |
| Codex incompatible profile | Passing refusal before source investigation, with update/restart recovery. | Reuse under the same condition. |
| Antigravity review pair | Native reviewer approved, lead did not deliver the verdict within the bound after a model empty-output error; 10 completed root responses plus a canceled eleventh attempt, four reviewer responses. No repository change. | Keep the explicit fallback and narrow the current client claim. No blind retry for this provider error. |
| Antigravity fast path | No edit: after orientation, the lead inspected unrelated report source/history and sought completion help despite the no-impact fast-path condition. The monitor overshot ten calls: 13 completed root responses and a canceled fourteenth attempt. The review found `agentMode: plan` in settings and the native response referred to plan mode; its exact effect is unproved. | One retry in a documented normal editing mode (`agy --mode accept-edits`) on a fresh isolated fixture, with actual effective mode and permissions recorded. A per-session override must not modify live configuration or bypass permissions. Verify the rename, actual smoke output `24`, impact decision and no unrelated lifecycle. |
| Codex documentation-only | Guide change, real command, critic and in-turn finalize succeeded, then the agent unlinked its critic report. Independent check refused the missing artifact. Baseline had zero drift. | One retry on the reviewed `doc-end` repair, with evidence retention and check timing as above. |
| Claude full interactive | Real default and JSON paths passed, all four reviews and in-turn finalize occurred, but milestone review started after `doc-end`; the agent deleted its required evidence and independent check refused it. It committed implementation after finalize, leaving one content commit behind. Lead-owned implementation is not itself a violation of the managed delegation rule. | One full retry on the renewed M2-approved candidate: milestone review before closure, retain exact gate evidence, commit content before the reviewed snapshot when authorized, then check/finalize/check and zero-drift metadata-only follow-up. |

Retry only those three rows with the same prompts, frozen fixture commits,
installed candidate and permission paths except the explicit Antigravity
mode correction. Consume stream events as they arrive, count observable
generation attempts including canceled ones, and stop at ten without waiting
for another active event. If only completed responses are exposed, stop at
the tenth when further work is pending; record any canceled in-flight attempt
and count overshoot as failure. Retain time/call bounds, separate Antigravity
root/reviewer counts, actual usage and unknowns. A second failure remains
unmet absent newly reviewed repair or runtime evidence. Reuse unchanged
passing rows; no paid OpenCode call. The same M3 reviewer rechecks after
renewed M2 approval.

M3 review verifies the matrix with these rules. Passing substantial journey,
both mutation-scope cases and both negative cases (including M1 suppression
or the verified no-longer-suppressed condition plus explicit preflight), plus
M2 deterministic results, are required before advertising ordinary
substantial development. A failed focused scope/client row retains its
explicit fallback; all three focused candidates must pass before claiming
those scopes for all three clients. Claim substantial support only for the
specific client/configuration/mode whose full journey actually passed. Record
precise version, scope and runtime limits in `docs/harness-runtime-support.md`.

## M4 — Publish the verified ordinary task path

After M3 approval and the P0/P1 shared-copy integration, update only lifecycle
sections in `README.md`, `docs/user-guide.md`, `docs/commands.md`,
`shared/skills/pa2s-tutorial/TUTORIAL.md`, `shared/tutorial.md`, relevant shared
help discovery, and the public site `docs/index.html`. Existing site prompt
`docs-work` and its `data-copy-target` must insert the actual natural task
example. Place the client instruction-loading prerequisite and explicit
setup/preflight fallback beside each advertised ordinary path. Keep explicit
setup (`doc-create`), troubleshooting and direct lifecycle invocations with
correct `/` versus `$` syntax. Do not promise that an omitted workflow is
intercepted. Make the measured differences among client versions, scopes,
permissions and feature sets visible without turning evidence details into
normal operator steps. Reconcile runtime support, platform/command references
and related harness contract if affected; add only verified facts.

Install the integrated copy candidate in a disposable home and inspect actual
help and tutorial text through the installed entry points. Confirm the
ordinary prompt, prerequisite/fallback, correct syntax and command discovery
without extra model sessions. Retain the P0/P1 tested journeys and compare
their affected shared prompt sections. Serve the static site from `docs/`
locally and exercise the lifecycle copy control in a real browser at desktop
and mobile widths. Compare clipboard value with the reviewed prompt and
verify the prerequisite and fallback remain visible. Review the integrated
copy and installed/browser results before publication.

The existing GitHub Pages configuration is the `main` branch, `/docs` source
at `https://pa2s.marioalemi.com/` (confirmed by
`gh api repos/malemi/pa2s/pages`). Commit the reviewed integrated source in
the normal shared sequence and let its Pages deployment finish. This reviewed
source publication precedes the kit release; it supplies the public-path
evidence needed for final review. Verify the successful deployment run,
HTTPS 200, exact published HTML bytes against the reviewed `docs/index.html`,
and the live copy control and adjacent prerequisite/fallback. If the public
deployment has not succeeded, preserve the pending obligation and do not
declare the public journey delivered. Reuse the site verification pattern from
the [last site delivery](2026-12-28-canonical-brand-and-session-first-ux.md).

## Documentation closure, release and rollback

Serialize closure with P0/P1 and the active lighter-closure owner so the lead
does not attest another session's unfinished changes. Record scope impact,
unchanged affected documents and missing coverage, reconcile current context
and operator messages, preserve historical narrative in the archive and
retain the actual approved artifact versions. Use the installed `doc-end`
workflow with completion record, focused final-user checks, mechanical gate,
explicit `doc-critic` over affected documentation and living-context shape,
and a separate fresh final reviewer. Run `doc-check.py --completion check`
and its pre-review phase with the real scope/task/context identity; compare
each prior gate’s reviewed version with the current source, finally record
the reviewed snapshot and evidence digest. Repair stale results, preserve
UNVERIFIABLE facts and repeat affected checks. Only passing `finalize`
advances the baseline and transitions this plan to completed; then follow the
configured release workflow and verify the actual released/published state.
Use exact final candidate Linux/macOS integration CI where it covers the
same suite, rather than rerunning it solely to duplicate evidence.

If a guidance or workflow change fails compatibility, revert its owned Git
change and reinstall the previous supported version in the affected disposable
configuration. Do not rewrite profiles, foreign settings, stored evidence or
live message state. Preserve the prior public copy or restore the previously
reviewed copy where a claim becomes invalid; verify the resulting deployment.
An unresolved prerequisite, failed mandatory native row or missing publication
keeps its actual pending status and evidence in the plan.

This plan does not establish universal compliance, default-permission support
from a bypass run, current OpenCode native substantial behavior, Muse support,
automatic closure, or novice human usability. Session observations establish
only the specific tested prompt, mode, configuration and observed outcome.
