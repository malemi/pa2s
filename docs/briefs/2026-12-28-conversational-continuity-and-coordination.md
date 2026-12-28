# Conversational continuity and coordination

## Intent

A person should be able to work through one coding session, recover past work
when context runs out, and ask that session to coordinate other agents. The
person describes the desired result. The lead handles session discovery,
delegation, delivery and recovery, then reports what happened and any action
the person must take.

The [Command Line Interface Guidelines](https://clig.dev/) emphasize
discoverability, feedback at each step and recovery from failures. Apply these
to the conversation itself as well as to the commands agents invoke.

## Scope

### Continue work and find decisions

- Extend the existing `ai-new`, `ai-resume` and `recall` workflows so that an
  explicit natural-language request to save a handoff, continue a prior session
  or recover a past decision is a usable entry point. Keep the existing explicit
  slash/skill commands discoverable, including requests to target a named or
  identified session. Install the minimal agent-visible instructions needed on
  clients that currently expose only explicit commands. An explicit request to
  preserve progress for a fresh context or another client is handoff intent;
  a request to recover a different or earlier session is resume intent. A
  request to continue the current task or save the current file is ordinary
  work and must not invoke either workflow.
- After saving a handoff, confirm which work was saved and give the next action
  for the intended client. The person opens a fresh context using the client's
  own interface. A fresh agent resolves the earlier session automatically when
  the intent identifies it and continues from its recorded handoff or the
  available operator requests. Preserve its constraints and pending work.
- Present genuinely ambiguous candidates by their human-recognizable names,
  clients, times or task descriptions. Ask the person to choose only when the
  intended session cannot be determined, including duplicate names and unnamed
  sessions. An explicit request for the latest eligible session uses the
  existing recency rules. A task-specific request must match that task even when
  a newer unrelated session exists. If several plausible earlier sessions match
  an otherwise unspecified request, ask which to continue instead of silently
  selecting one. Session IDs remain available for explicit targeting and
  diagnostics.
- If a handoff, source session or recalled decision is missing or incompletely
  imported, describe the actual state and how to recover, with the next action
  appropriate to the evidence available. Preserve source attribution and
  distinguish a recorded decision from an inference.

### Delegate and coordinate through one conversation

- Use existing client worker roles for in-session delegation and the existing
  board skill for cross-client collaboration. A lead can resolve eligible
  registered peer sessions in the project, address requests, record the
  relevant cursor, wait for the corresponding replies and present their
  results. If a necessary peer is unavailable, state the specific prerequisite
  or choice the person must resolve. No session IDs or board entry IDs are
  needed in the ordinary conversation. Extend existing discovery additively to
  distinguish a live matching board-only waiter from an inactive registration;
  native readiness remains governed by the existing transport checks. The
  readiness view is read-only and respects project and wait filters.
- Make asynchronous feedback intelligible. A committed request is saved. A
  delivered receipt establishes delivery. A matching answer establishes a
  reply. The lead reports pending, delivered, blocked, uncertain and unresolved
  outcomes according to actual board evidence. Agent-mediated waits use an
  explicit finite timeout and give progress feedback before blocking. Any new
  CLI progress output goes to the diagnostic stream and preserves clean
  `--json` stdout and the existing interfaces used by low-level callers,
  including their wait defaults and exit semantics. Give a clear recovery
  action on timeout or ambiguous delivery.
- Maintain existing explicit board-only and automatic-delivery choices, honor
  the operator's token ceiling and existing hop, rate and veto guards. Use the
  existing reconciliation process for `uncertain` submissions. Terminal
  `unresolved` receipts require inspection and stay terminal. A subsequent send
  requires evidence that the earlier send did not occur; recovery never blindly
  repeats it. Use the existing router only when needed and authorized by the
  requested work.

### Open the local dashboard

- The dashboard currently installs a CLI and server module. Add the minimum
  client-visible workflow for Claude Code, Codex, Antigravity CLI and OpenCode
  through the existing shared skill installation patterns, owned by the
  optional dashboard feature. Preserve shared discovery for Muse Code where
  applicable without expanding verified support. The new entry point
  participates in the existing install, update and uninstall ownership rules.
  A request to open the dashboard discovers a live instance without exposing
  credentials and returns or opens its local URL. If a browser opener is
  unavailable, supply the local URL and relevant login action.
- First sign-in uses the ordinary terminal of the person running the local
  browser. If no dashboard is running, the agent gives one precise terminal
  start command. The person runs it directly; the dashboard starts, displays
  the URL and fresh ephemeral token in that terminal, and the person enters
  the token in the browser's login form. The installed agent workflow never
  invokes a token-printing command or requests the token from the person. It
  can use a credential-free status view to confirm that the service is running.
- A repeated open by a signed-in operator keeps the live instance and browser
  session usable. If the person no longer has the sign-in token, the agent
  provides the precise local terminal recovery action. Recovery explicitly
  restarts the verified owned instance to issue a fresh token and invalidates
  its old browser sessions; the person signs in through the same terminal and
  browser flow. Make the restart consequence apparent before the person
  performs it. Preserve all board, memory and supervision state. Retain the
  existing ownership and process identity checks, loopback browser trust
  boundary and ephemeral token handling. No usable bearer token enters agent
  output, tool results, transcripts, the `recall` store, URLs or process
  arguments during either agent-mediated sign-in journey.
- Report unsupported platforms and missing optional features with a specific
  installation or recovery path. Preserve the dashboard's ability to read
  retained state independently of optional actions made available by board or
  supervision installation.

## Boundaries and dependencies

- This extends the shared skills, existing `recall`, board and dashboard
  capabilities and their documentation. The P0 human-first CLI work owns the
  common help, maintenance entry point, general status, installer output and
  low-level empty-resume feedback. This brief owns conversational selection,
  board and dashboard workflow-specific choices, feedback and recovery. P2
  owns the managed documentation lifecycle and its public task prompt. Each
  owns the corresponding sections of the tutorial, user guide, command
  reference and help. Coordinate changes to shared artifacts and integrate
  shared entry points against the approved P0 and P2 contracts.
- Handoffs stay explicitly requested. Preserve the seven checkpoint fields,
  stored handoffs, operator-request provenance and the project's existing
  selection and import rules. Natural-language recognition must require an
  unambiguous recovery/save intent; ordinary new work does not automatically
  restore another session. Keep project-local scope by default and use the
  existing cross-project search only when requested. A supported client with
  incomplete records must explain that limitation. Preserve the Claude Code
  and OpenCode command packaging, Codex and Antigravity CLI skill packaging,
  existing registration detection and installed explicit invocation paths.
  Claude Code resumes retain `--adopt claude` so compaction restores the
  resumed work as before.
- `board` and `dashboard` remain opt-in, with no background process or store
  initialized simply by an installation or inspection. Preserve board-only
  and native delivery semantics, same-account trust boundaries,
  router recovery and machine interfaces. The lead can coordinate available
  workers using the client's own worker tool or existing peers. A separate
  autonomous client launcher, persistent supervisory redesign, and automatic
  context rotation are outside this work.
- Honor the documented runtime limits. Muse has no memory reader and is
  board-pull-only. Dashboard support is documented on Linux. Native live push,
  macOS board wakeups and real-model OpenCode handoffs have outstanding
  verification limits. An affected unsupported or unverified path must surface
  its real limits and available recovery; never present a simulated result as a
  live outcome. Keep secrets and private transcripts in the local state and
  out of public artifacts.

## Assumptions

- The operator starts peer root sessions and prepares them to receive work before
  the single-lead journey. Peer availability and native submission permission
  depend on the client and sandbox; a sandbox refusal or unavailable transport
  is an explicit result, with the supported board-only or ordinary terminal
  path available when its prerequisites are met. The client's shell tool can
  hold a finite wait without model work while blocked.
- Session names may be absent, duplicated or changed. The intent resolves using
  the actual available records, with a human choice where their meaning is
  ambiguous. A missing or unreadable record limits the possible recovery.
- The dashboard browser, ordinary terminal and running dashboard belong to the
  same machine and local account. The installed agent workflow does not open a
  remote browser or expose the loopback service remotely. Linux process identity
  is required for owned-instance recovery; an unsupported platform cannot use a
  restart to bypass identity verification.
- Installed real-model trials assess whether the clients follow the workflow.
  Deterministic CLI and state-transition checks assess the safeguards and
  failure recovery. A controlled trial with prepared peers is evidence for that
  journey, while a novice human test remains a separate usability observation.

## Acceptance

The following are installed user journeys on disposable Git projects and
isolated account state. Record client versions, exact user requests, observable
results and any necessary human action. Exercise the real supported paths with
agents, terminal and browser as appropriate. Use focused regression checks for
parser, receipt, provenance and access-control edge cases rather than relying
on model behavior alone.

1. In real Claude Code, Codex and Antigravity CLI sessions, cover both the
   handoff producer and resume consumer role for each client with short
   cross-client trials between Claude Code and Codex and between Antigravity
   CLI and Codex in each direction. Create a documented decision, task
   constraint and pending action. Ask to save work for the other client in
   plain language. Obtain a valid stored handoff and a correct next action for
   that client. Open its fresh session in the same project and ask to continue
   the work in ordinary words. Include a task-specific resume request with a
   newer unrelated session present. The agent selects the intended earlier
   session and performs or reports the pending action under the original
   constraint, with no copied IDs and no re-explanation. Ask what was decided
   and verify its recall answer against the saved decision. On each real client,
   exercise ordinary new work, current-task continuation, and a request to
   save current work that has no handoff intent. Verify that none writes a
   handoff or restores another session. Cover ambiguity including duplicate
   names and unnamed sessions, and missing or incomplete history through
   focused checks. Inspect the Claude Code adoption record. Check the existing
   explicit command and registration paths on all installed memory-supported
   clients, including OpenCode's declared real-model limitation.
2. With the optional board installed and two eligible peer sessions already
   running and prepared to receive messages, ask a single real lead session to
   distribute two bounded independent questions and return both answers. The
   operator interacts only with the lead after the request. The lead finds
   ready target sessions without operator-supplied IDs, records each question
   once, receives the matching answers, distinguishes saved from delivered and
   answered, and reports a useful combined result. Verify actual stored
   questions, matching reply references and delivery receipts using a real
   board-only exchange. Record the setup actions for the two peers separately.
   Through deterministic CLI and transport checks, exercise a stale or
   unavailable peer, a wait for another project or kind, bounded wait timeout,
   blocked or ambiguous target, reconcilable uncertain submission and terminal
   unresolved receipt. Verify visible progress and machine-readable output
   without an unauthorized resend. Native-push claims require their own live
   checks. Exercise in-session worker delegation through an actual client's
   worker interface independently of the cross-client board path where
   supported.
3. On Linux, request the optional installed dashboard through the agent. Follow
   the precise first-start terminal instruction, then sign in through the real
   browser using the locally displayed token. Request it again and reach the
   same live instance and authenticated browser session without a second token
   or process. In a fresh browser without the original token, follow the
   explicit local terminal recovery action and sign in successfully. Verify the
   owner process was restarted, the old token and browser sessions are invalid,
   and the new token is displayed only in the ordinary terminal flow. Privately
   check both live journeys for usable bearer tokens in agent transcripts, tool
   output, the `recall` store, URLs and process arguments. Retain no token values
   as evidence. Verify that unauthorized and cross-origin requests still fail,
   the service stays on loopback, and repeated recovery cannot stop an unrelated
   process or lose existing board, memory or supervision data. Check missing
   optional features, installed skill ownership throughout update/uninstall,
   and non-Linux process identity refusal with no unsafe stop or success claim.
4. Update the installed workflow help, tutorial/user guide and public examples
   affected by these changes. Ordinary usage begins with the requested action
   in the coding conversation, offers precise setup only where required and
   retains explicit commands for troubleshooting and automation. Verify each
   advertised journey through the installed entry point, including optional
   feature absence, and reconcile the docs through the managed lifecycle.
