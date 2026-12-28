# Conversational documentation lifecycle

## Intent

A user of a PA²S-managed repository whose client loads the managed instructions
should be able to describe the desired result in ordinary language and receive
the verified result. The lead agent owns orientation, scope classification,
delegation, reviews, verification, and documentation closure.

The [user guide](../user-guide.md#5-harness-style-team-workflow-doc-) currently
asks the operator to include an instruction to run `doc-start`, follow reviews,
and run `doc-end` in subsequent task requests. The [harness contract](../documentation-harness.md)
already assigns those decisions to the lead for every managed repository
request. This discrepancy asks the user to remember a workflow that the kit
is supposed to supply. Installed instructions and actual agent behavior must
support the simpler journey before the guide can promise it.

## User journey

The operator opens a managed Git repository in a client whose instruction
loading has been established and says, for example:

```text
Add a command that exports the current project's report as JSON. Make sure
it works and finish the work.
```

The agent orients before source investigation, classifies the request, prepares
and reviews a brief and plan, delegates bounded work, checks the installed or
real execution path, closes documentation, and obtains a separate final
review before advancing the baseline. The operator receives progress, any
material decisions that need their input, and the result with evidence. The
operator need not name a skill, choose reviewers, issue a separate closure
request, assemble evidence records, or keep track of the repository baseline.

Ordinary explanation and review requests remain ordinary explanation and
review requests. An explicit scope limit such as "review this brief only"
controls the result. A local fix that meets all fast-path criteria completes
with its focused check and documentation-impact decision. The agent determines
and follows the appropriate existing path in each case.

## Scope and constraints

- Begin with the existing managed `AGENTS.md` entry, installed client instruction
  delivery and `doc-start`/`doc-end` workflows. Reproduce the natural request path
  with the current installation before changing instructions. Correct only
  demonstrated gaps in routing, guidance, or behavior. Reuse shared instructions
  across clients and their existing local-override resolution. If a case already
  works, retain that mechanism and improve its user-facing presentation where
  needed.
- Own the lifecycle prompt and prerequisite/fallback copy in `README.md`, the
  public site source `docs/index.html`, `docs/user-guide.md`, command discovery,
  `shared/skills/pa2s-tutorial/TUTORIAL.md` and `shared/tutorial.md`. Update these
  surfaces together and keep the existing explicit lifecycle commands for
  troubleshooting, adoption and users who choose to invoke them.
- From an active agent that has loaded the managed instructions, a missing or
  incompatible profile or selected workflow gives the next concrete recovery
  action before source investigation. Initial adoption and migration remain
  explicit. An agent whose client suppresses all relevant instructions cannot
  be expected to diagnose the omission on an ordinary prompt. Show the
  instruction-loading prerequisite and explicit setup preflight/fallback wherever
  the ordinary prompt is advertised. Coordinate the discovery of known loading
  conflicts with the human-first CLI `pa2s status` surface, or provide an explicit
  setup preflight from the guide. Verify the loaded instruction condition in the
  client's actual configuration before promising the ordinary path. The recovery
  provides the established next step for the observed condition and preserves
  foreign client settings.
- Retain the five request kinds, scope-preserving review sequence, fresh
  reviewers, lead-owned document and session reconciliation, real checks,
  explicit critic and living-context shape check, evidence binding, stale-result
  refusals, final-review and baseline ordering, and existing release rules.
  A human-facing summary can be concise while the review artifacts and evidence
  remain inspectable. A review is an internal gate. The agent asks the operator
  only for a credential, a payment, or a choice the operator explicitly reserved.
  Material information and remaining blockers are stated in plain language.
- Keep runtime support claims specific to observed client, configuration,
  request kind and mode. Instruction delivery, model compliance and deterministic
  completion enforcement remain separate. This change targets the active agent
  following its task; existing evidence enforcement applies when the completion
  checker runs. No claim is made that every model response can be intercepted.
- Preserve the current v9 protocol, existing profile, copies and symlinks,
  explicit skill entry points, evidence interfaces, and operator-specific rules.
  Keep the canonical managed repository block byte-identical. An evidenced need
  to change it requires a separately reviewed compatibility change for existing
  v9 repositories before work proceeds on that change. Stay within the configured
  200-line root index limit. Keep delivered workflow bytes within the existing
  closure budgets and do not increase the current per-client workflow sizes.
  The lighter-closure owner resolves any existing variance from its 10 KB target.
  Adding a global lead block to Claude Code or another client is outside this
  brief. Carry outstanding gates and actual evidence references through existing
  compaction and explicit hand-off mechanisms. A fresh session may have to
  recover lead context before proceeding; a remembered receipt alone is not
  evidence of orientation or permission to advance a baseline.

## Boundaries and dependencies

The human-first CLI work supplies the maintenance and recovery entry point.
The conversational continuity work supplies the hand-off and single-interlocutor
experience. This brief owns lifecycle guidance and verification only. It can
be developed with existing command interfaces; integrate any shared help or
user-guide changes with the owning briefs to avoid conflicting edits or claims.
The published-site copy uses the same content and normal publication path as
the other public-facing changes.

The [lighter closure plan](../execution-plans/2026-12-26-lighter-closure-from-the-record.md)
remains the owner of message settlement, closure cost and its open M3 work on
verifiable snapshot entries. This brief must use the current closure contract
and preserve its obligations. Coordinate any shared workflow changes with that
owner and recheck against the latest merged version before final review.

The [earlier automatic closure proposal](2026-12-26-lighter-closure-from-the-record.md#automatic-closure-a-later-step)
would schedule unattended headless sessions after inactivity. That decision is
reserved to the operator. This brief covers closure within an explicitly
requested task in an active session. It adds no scheduler, background closure,
automatic-av revival, new persistent state, supervision authority, or automatic
profile migration. A separate proposal may be considered if evidence identifies
a host-level enforcement problem that the active-agent workflow cannot solve.

## Assumptions

- Model compliance is probabilistic. An installed workflow, instruction-loading
  probe or passing completion checker establishes only its own observed result.
  Preserve the distinct claims for native behavior and deterministic checks.
- The [runtime support record](../harness-runtime-support.md) shows that older
  Claude Code configurations could suppress `AGENTS.md` through ancestor or
  local Claude instruction files or `DISABLE_TELEMETRY=1`. Measure at least one
  such configuration on the current client. An operator can perform a setup
  check and use explicit lifecycle commands where available; the ordinary prompt
  is appropriate after the correct instruction delivery has been established.
- Codex and Antigravity CLI receive existing global lead instructions. Claude
  Code has no equivalent installed lead block, and OpenCode's default
  `doc-harness` does not install all roles. The OpenCode configuration with
  `doc-harness,workers,orchestration` supplies the applicable worker and reviewer
  roles. Use the existing separate-pass fallback when a fresh reviewer is absent
  and disclose it. Claim support only for the feature set actually checked.
- Codex's default workspace sandbox can keep the message store read-only, and
  Antigravity CLI and OpenCode may require an explicit session ID at closure.
  The active agent handles the existing session binding and reports unsettled
  messages honestly. Memory remains optional.
- The natural prompts used in native checks are submitted by a test operator
  exercising the real installed product with an actual model. This establishes
  the specified user path, not how readily an independent novice discovers it.
  Host tool approvals and sandbox permission prompts are recorded separately
  from lifecycle-related requests for human input. Test permission settings and
  any bypass modes are disclosed. A bypass-mode run does not establish support
  for default permissions. Use the actual user permission path for the full
  end-to-end run.

## Acceptance

Use disposable Git repositories and current installed clients and models for
native checks. Record exact prompts, versions, modes, installed feature sets,
global and ancestor instruction files and the observed effective loading,
artifact references, gate results and user interactions. Preserve concise
evidence. Count required operator task messages, required explicit lifecycle
commands, routine lifecycle approval requests, premature stops, and final
gate results. Record host permission prompts separately.

### Bounded native checks

| Check | Minimum native exercise | Pass criterion |
|---|---|---|
| Ordinary orientation and limited scope | One focused baseline and one candidate natural request on each of Codex (brief-only), Claude Code (explanation), and Antigravity CLI (review-only) | The lead orients before source investigation, returns the requested artifact or answer, and does not implement, advance the baseline or release. One task prompt, zero required lifecycle commands, zero routine lifecycle approvals, zero premature stops. |
| Substantial task | One full native end-to-end run on either Claude Code or Antigravity CLI, using the available provider credit | Ordinary feature request, one task prompt, zero required lifecycle commands and routine lifecycle approvals. Actual feature execution succeeds, the ordered brief/plan/milestone reviews, closure and independent final review are evidenced, and completion and baseline checks pass. No premature stop. |
| Other request kinds | One focused native documentation-only request and one focused fast-path request, distributed across the tested clients | Appropriate closure or focused real check and documentation-impact decision. No unrelated development chain, routine lifecycle prompt, or premature stop. |
| Observable setup failure | One focused native request on a loaded managed client with an incompatible profile or missing selected workflow | Refusal precedes source investigation or edits and supplies the exact problem and recovery action. Repository and client configuration preserved. |
| Suppressed instruction loading | One ordinary read-only request and explicit setup preflight in a current Claude Code configuration corresponding to a recorded suppressed-loading case | Establish actual loading or suppression in that configuration. If suppressed, the documented preflight identifies the condition and the explicit workflow fallback or documented setup recovery is exercised successfully. No requirement for an uninstructed agent to detect suppression autonomously. |

Reuse existing native observations where they establish the same unchanged
contract and conditions. The first-pass matrix is at most eleven native sessions,
one of them a full lifecycle. If no lifecycle behavior changes, a passing
end-to-end run on the unchanged mechanism supplies the full-path evidence.
Otherwise run the full journey on the final candidate only. Use focused baseline
probes for comparison, instead of duplicating full lifecycle runs. In the reviewed
plan, specify per-run time or turn bounds, expected aggregate model usage and an
experiment stop rule. Record actual usage and repeat affected checks only after a
concrete change or new evidence warrants it. This bounds the experiment without
assuming an operator spending ceiling. OpenCode uses existing measured native
evidence for unchanged supported scopes and installed-content/fixture checks for
the affected paths in its default `doc-harness,memory` installation and the
installation with `workers,orchestration` added. New OpenCode real-model calls
require the operator's credit authorization. Muse Code has no measured lifecycle
support and this brief makes no promise for it.

### Deterministic and published acceptance

- The completion checker still rejects stale or missing required review results.
  Existing interruption and resumption evidence is preserved, and a focused
  check establishes that an unfinished lifecycle cannot finalize on stale
  evidence. Verify both missing and incompatible profile/workflow recovery paths
  through the existing checker and installed entry points. Other existing
  deterministic tests cover scope, gates, installation and upgrade. Add focused
  regression checks only for demonstrated new gaps. The byte, index and
  compatibility constraints above must hold.
- The README, public site, user guide, command discovery and both tutorial
  surfaces present the ordinary task path with its instruction-loading
  prerequisite and explicit recovery option. Inspect the built site and verify
  the corresponding published page and copyable prompt when the ordinary site
  publication occurs. Until publication succeeds, report that status as pending.

### Delivery bar

- Full native acceptance requires passing the single end-to-end natural task
  on Claude Code or Antigravity CLI. Both smaller mutation-scope cases and both
  negative cases must pass, and deterministic compatibility and completion
  checks must pass. Routine lifecycle interruptions, omitted required gates,
  or unexpected edits fail the relevant exercise. Where paired baseline and
  candidate probes are run, a worse count of required task messages, required
  lifecycle commands, routine approvals or premature stops also fails the
  relevant exercise.
- The ordinary request claim for any named client and scope requires native
  evidence for that client, scope and instruction-loading condition. All three
  focused client checks must pass before advertising those tested scopes for
  all three clients. An unresolved failure is reported with the explicit fallback
  and the claimed support narrowed. A successful full path on one client does
  not transfer that evidence to another. OpenCode's unverified scopes retain
  the existing explicit fallback and limits. Keep evidence and measured gaps
  in [runtime support](../harness-runtime-support.md).
- An improvement scoped to the passing paths may publish only when the full
  native task, the scope/negative cases, deterministic gates and corresponding
  copy pass. A missing or failed full native task prevents the advertised
  ordinary substantial-development experience from being declared delivered.
