---
status: completed
---
# Conversational continuity and coordination

## Progress

- M1: independently approved after legacy Codex replay correction; commit
  `00bc5ee`, 229 focused memory tests pass.
- M2: independently approved; implementation commit `6960f87` on the UX
  development branch. Installed waiting and reply-cursor checks pass. Native
  multi-peer verification remains M5.
- M3: independently approved after dead-PID metadata recovery correction;
  commit `bd0ad56`, 58 affected regressions pass.
- M4: independently approved, commit `a7a2ee6`. Optional skill installation,
  preserving update and credential-safe tutorials pass installed checks.
- M5: independently approved on `ff5871d`. The native board-only exchange
  with two peers and a single lead passes, as does actual in-session worker
  delegation. Four natural handoffs and their outcomes pass; a renewed M1
  review and targeted native reruns close the two initial Codex routing
  failures. The continuous dashboard restart/login and two-token check
  passes after an earlier incomplete probe.
- M6: independently approved, integrated commit `4592f09`. The combined
  installer and concise summary, actual launcher-based dashboard status,
  installed copy/symlink and user-facing guidance pass focused integration and
  browser checks. The integrated [Pages deployment](https://github.com/malemi/pa2s/actions/runs/52350042174)
  passes exact public HTML and real browser copy checks. The later P0 summary
  report repair and P1 semantic guide corrections preserve the native paths
  and site bytes. Linux CI at `78f84b5` passes; two macOS jobs never acquire
  a hosted Intel runner. Renewed M4/M6 integration review approves the
  corrected dashboard summary and current guide at `49cfb29`. The exact
  [Linux/macOS CI run](https://github.com/malemi/pa2s/actions/runs/52360907801)
  uses the alternate hosted Mac pool for the independent final gate. The private milestone evidence and actual
  review reports are retained under Git metadata `doc-completion/ux-conversational-continuity/`.

[Approved brief](../briefs/2026-12-28-conversational-continuity-and-coordination.md)

## Classification and dependencies

Substantial development. The conversational entry points, board readiness and
wait feedback, dashboard recovery, and optional feature ownership change public
behavior and, for dashboard recovery, a process and authentication boundary.
The brief was approved by Claude Code, Antigravity CLI, and the Codex lead in
commit `690326e`. Review this plan before any implementation. The lead retains
approval and evidence records, obtains a fresh reviewer for each independently
reviewable milestone, and repairs any `REVISE` before starting dependent work.

The P0 CLI plan owns the `recall` parser/help/empty-resume feedback, board JSON
argument placement, `install.sh`, `get.sh`, common help, and installation
inventory. P1 can prepare the conversational skill text and the dashboard
server independently. M1's `session_recall.py` changes and M2's `cli.py`
changes follow the corresponding approved P0 implementation milestones. M4
follows P0's installer/inventory changes. M4 also owns the installed dashboard
sign-in tutorial correction and integrates it after any overlapping P0 help
changes. P1 public copy follows P0's shared copy; P2 owns the managed-repository
prompt and coordinates its edits with M4 and M6.
Do not overwrite another worker's changes. Use independent worktrees where
possible; integrate only approved milestone changes, with a single owner for
each shared file at a time.

All executable and user-facing evidence is collected in disposable Git projects
and isolated client configuration/state under one private temporary workspace.
Use existing native probe infrastructure where applicable. Keep tokens,
credential files, private transcript text, and actual local session identifiers
out of public records. Preserve concise redacted evidence (client/version,
actual prompt, result, relevant receipt/contract facts and limitations), and
clean task-owned processes, stores, and intermediate files. The lead records
outcomes and checks in this plan and current documentation. The repository's
configured baseline build passed before implementation.

## M1 — Conversational handoff selection and execution

Owner: continuity worker owns the memory-specific source, existing client
workflows and `tests/test_memory_resume.py` / `tests/test_memory_checkpoint.py`.
Packaging changes go to M4. Common help changes go through M6 after P0.

- Extend `shared/scripts/session_recall.py:cmd_resume` using the existing
  `recent_other_sessions`, `find_session_by_name`, `find_session_by_id`,
  `_exclude_self`, `_refresh`, and checkpoint/last-operator record readers.
  Add a candidate-inspection form, `recall resume --candidates`, returning
  project-local eligible records with client, ID, name (if present), last
  activity and recorded task clues (checkpoint Goal/Next or operator message
  provenance where available), import completeness, and whether a valid
  checkpoint exists. It does not resume a record or write an adoption. Reuse
  `recall search --operator` and `recall session` for evidence about a task
  when the candidate summaries are insufficient. Keep the candidate view
  compact, expose every eligible candidate without a silent cut, and distinguish
  an absent/partial record from an explicit no-match. Use the existing importer
  and store lifecycle; inspection here is a memory read/import, not P0's
  side-effect-free status operation.
- Preserve the existing bare explicit `ai-resume` command/skill and `recall
  resume` recency outcome, including preference for ended Claude sessions,
  explicit names and IDs, ambiguous ID error behavior, and existing JSON and
  CLI exit contracts. The natural-language route inspects candidates before
  choosing a task or an ambiguous earlier session. An explicit natural request
  for the latest eligible session may use bare recency. A named session with
  duplicate names or an unnamed task is resolved through evidence; if still
  ambiguous ask which recognizable candidate, then invoke the existing resume
  path for the exact selected ID. Do not select a newer unrelated task or
  rely on an arbitrary ID prefix. Keep Claude's `--adopt claude` on the actual
  selected session, not candidate inspection, and preserve the known OpenCode
  self-exclusion limitation.
- Extend the descriptions and intent checks of `codex/skills/ai-new`,
  `codex/skills/ai-resume`, `agy/skills/ai-new`, and `agy/skills/ai-resume` to
  accept only an explicit save-for-new-session or resume-earlier-session request
  in addition to the current explicit invocation. Extend the existing
  `claude/skills/recall` description/body to route such requests through the
  installed `ai-new` and `ai-resume` command definitions in
  `claude/commands/`; keep the commands' original explicit entry points. Add a
  minimal discoverable `opencode/skills/recall/SKILL.md` routing natural
  requests through existing command definitions, installed in M4. Avoid a new
  user-facing command vocabulary or a second checkpoint implementation. The
  actual native invocation mechanisms must be proved on each tested client.
  Preserve existing recall search behavior in each client, operator-origin
  attribution, project-local default, the seven canonical checkpoint fields,
  closing-line instructions for the intended client, and installed marker
  checks in `shared/memory/register.py`. Give next action for missing or
  incomplete handoffs and do not invent a decision when the record is absent.
  Ordinary current-session continuation, file saving and new tasks never
  trigger a checkpoint or resume. Any auto-discovered Muse skill continues to
  disclose the absence of Muse session-reader support.

Verification: `python3 -m pytest -q tests/test_memory_resume.py
 tests/test_memory_checkpoint.py tests/test_memory_core.py
 tests/test_memory_turn_owner.py` (run as one shell command). Extend focused
resume tests for candidate completeness, distinct duplicate-name matches,
unnamed task-specific evidence older than another session, self exclusion,
no adoption on inspection, incomplete import, and unchanged bare/name/ID
selection and adoption. In a disposable project install or invoke the actual
candidate and resume CLI; inspect the same project-local candidates before and
after selecting one, and verify a valid JSON parse plus selected checkpoint and
adoption. Use the installed candidate package in M5 for model behavior; fixture
checks alone do not prove that natural prompts route correctly. Milestone review.

## M2 — Board waiter readiness and single-lead workflow

Owner: board worker owns `shared/board/presence.py`, `router_store.py`,
`watch.py`, `cli.py` and `shared/skills/board/SKILL.md`, plus board-specific
regression tests. Do not change native transports or their authority guards.

- Use the existing lease relation and process identity checks in
  `RouterStore._lease_matches`, `has_live_wait_lease`, and `matching_waiters`.
  Extend `board presence list` with an additive `--wait-kind KIND` filter for
  the readiness observation and report board-only readiness distinct from
  native `can_accept_input`. Determine eligibility for the requested project
  and the next possible entry sequence (read current board max without
  creating state), kind filter, live lease identity, and cursor. A waiter may
  hold a matching lease even if native discovery fails; stale registrations,
  dead/expired leases, wrong project, kind or cursor are not ready. Reuse
  existing canonical-project and lease logic and expose only redacted
  identity/eligibility, never endpoint secrets. Keep `--persist` explicit;
  ordinary readiness inspection does not mutate or initialize either store.
  A schema-1 reader without filtered leases reports unavailable readiness
  evidence, not a new-ready state or forced migration. Readiness is an
  observation at query time; the existing transactional delivery receipt
  arbitration remains authoritative as peers enter/leave waits.
- Add an explicit opt-in progress diagnostic to `board wait` (`--progress`),
  emitted and flushed to stderr before blocking, with the finite deadline and
  addressed/kind scope when supplied. Preserve clean JSON stdout, current
  indefinite default, `--timeout` semantics, and existing timeout/success exit
  statuses. Keep actual receipt claim, reservation, partial-output and release
  semantics in `wait_for_entries` and `_publish_wait_result` unchanged.
- Extend the board skill from its existing sender/receiver procedures. The
  lead checks `active`, registers itself, discovers matching waiters for the
  requested project/kind, resolves the two intended peers without exposing IDs
  as user requirements, and uses `question --no-push` for the board-only
  journey. Capture the current project cursor before sending either question
  (the newest project `feed` sequence, or zero if empty), then record each
  committed question ID/sequence. Set one finite reply deadline and start one
  bounded `wait --for-me --kind reply --since CURSOR --timeout REMAINING`
  on the lead identity after both sends, with the captured initial cursor
  explicitly supplied. This covers a fast first reply recorded before the
  second question. Match replies by `ref_id`; later waits advance only to the
  returned `last_sequence` and use the time remaining under the original
  deadline. Never recompute the starting cursor after sending or start
  concurrent leases for the lead. Continue until every expected answer is
  received or the deadline expires. Show progress
  before waiting, and say which question is saved, delivered, or answered
  based on `deliveries` and matching replies. A missing receipt is not a
  delivery claim. Report blocked, pending, uncertain, and terminal unresolved
  states separately, with actual recovery instructions. Reconcile uncertain
  submissions through the existing router only when authorized; never blindly
  resend an uncertain or terminal unresolved entry. Retain explicit board-only
  and native choices and existing token, rate, hop, VETO and loop checks. A
  stale peer reports the actual setup or availability issue; the agent does
  not launch a replacement client.

Verification: `python3 -m pytest -q tests/test_board_core.py
 tests/test_board_messaging.py tests/test_board_transports.py`. Add a focused
readiness/progress case reusing existing wait-lease and subprocess fixtures:
query the installed CLI while a matching real waiter is blocked, prove a
second stale or wrong-kind/project/cursor waiter is ineligible, compare native
fields, inspect stderr before a finite wait returns, parse stdout JSON, and
verify absence of state creation from an empty read. Add a deterministic
multi-question case in which the first matching reply is committed before the
second question, both questions precede the lead's first reply wait, and an
unrelated reply is present. Using the exact skill cursor and deadline sequence,
recover both expected replies once, ignore unrelated references without losing
the second answer, and check that later waits use returned `last_sequence` and
the remaining original timeout. Exercise both timeout and delivery, and reuse
the existing simulated `test_uncertain_unresolved_and_router_daemon_lifecycle_and_clean_read`, `test_guardrails_veto_hops_ping_pong_rate_spend_and_breaker`, and `test_wait_stdout_failure_and_recovery` coverage to check no automatic repeat and receipt integrity. Verify schema-1 read-only compatibility with a retained router fixture. The real two-peer lead path belongs to M5. Milestone review.

## M3 — Credential-free dashboard discovery and explicit recovery

Owner: dashboard worker owns `shared/dashboard/server.py`, the dashboard data
helpers only if required for routing preservation, `shared/skills/dashboard/`
and `tests/test_dashboard_server.py`. Packaging is M4. Preserve migration
compatibility with `shared/supervision/path_migration_state.py`; coordinate any
changes there with P0 and use its existing `dashboard_plan`/`proc_argv` logic
as the identity/configuration precedent rather than duplicating a second
unverified process discovery protocol.

- Reuse `status_dashboard` for agent-visible inspection and a live loopback
  URL. Validate recorded host/port, owner, PID/start identity and dashboard
  launcher identity before reporting a verified live instance or signaling it.
  A recorded PID alone, malformed state, a matching unrelated PID/start tuple,
  or lack of Linux `/proc` validation cannot authorize a recovery signal.
  Distinguish stale from unverifiable identity and refuse unsafe start/restart
  on the unsupported platform when ownership cannot be established. Keep the
  read-only status path free of token material, directories, and writes, and
  preserve existing `status`/`stop` result semantics where they are established.
- Add an explicit `dashboard restart` recovery operation for the operator's
  own terminal. Reuse `start_daemon`, `_serve_foreground`, `_instance_lock`,
  `_read_server_info`, and owned stop logic. Record the effective non-secret
  startup options needed to reproduce the same instance: dashboard home,
  loopback port (retain actual port), board home and repeatable supervision
  roots, and the allowlisted effective local state/optional package routing
  paths used by dashboard data. Retain the existing private `server.json`
  policy; no tokens, arbitrary environment dumps or session cookies on disk.
  Preserve the selected dashboard home, normalized paths and routing even
  when the recovery terminal environment differs. For predecessor metadata
  lacking options, validate the live launcher's argv and, only where needed,
  privately resolve allowlisted configuration fields to establish effective
  values. If an option cannot be established, refuse before stopping and give
  a concrete operator-terminal recovery with verified explicit options;
  never silently switch to a different board or state root. Keep path migration
  and old metadata readers compatible.
- Recovery preflights the complete restart configuration and captures verified
  identity under the existing lock before stopping. Revalidate it at signal;
  do not stop a replacement process. Let the server exit through the existing
  shutdown path and start the same configuration. If stop times out, do not
  start another instance. If a concurrent start wins the lock, do not stop it;
  report the observed outcome. On start failure after a successful stop, state
  that the service is stopped, keep the same explicit retry configuration
  available without secrets, and preserve all data. A successful restart
  generates a fresh token and invalidates the old token and browser sessions.
  Preserve the existing low-level direct `start` and its output/JSON contract
  for ordinary-terminal consumers. `restart` warns that sessions are
  invalidated and displays its new token only through the operator-terminal
  journey. Require an interactive terminal for this new token-printing recovery
  entry (noninteractive recovery refuses before signal). Do not add a remote
  token-fetch or rotate endpoint, a bearer token in a URL or process argument,
  or any change to login, cookie, CSRF, Host or Origin checks.
- Add the optional discoverable `dashboard` skill through the existing shared
  skill pattern. On an open request, invoke only credential-free status,
  return the verified loopback URL and let the existing browser session work
  (open locally only where the client can safely do so). If stopped, provide
  one exact terminal `dashboard start` command, and ask the person to use the
  locally displayed token only in the browser login form. For a lost token,
  give one exact local terminal `dashboard restart` command and warn that
  existing sessions end; do not invoke either token-printing command from the
  agent, capture the token, ask the operator to paste it into chat, or present
  unsupported platform or absent-feature states as working. Installation
  discovery follows M4; the skill includes the concrete absent/incompatible
  helper recovery without silently installing or starting anything.

Verification: `python3 -m pytest -q tests/test_dashboard_server.py
 tests/test_path_migration_state.py` (and M4 installer tests). Extend focused
lifecycle/security coverage from `test_daemon_cli_flags_symlinks_hardlinks_and_no_pycache`
and `test_security_headers_host_origin_query_token_csrf_and_auth`. Exercise
actual entrypoint `status`, first start, repeated status/open, and restart
through a private PTY, using a custom board home, dashboard home, multiple
supervision roots, and changed recovery environment. Check old and new PID,
port, data roots, actual board content, token/session invalidation, no token in
metadata/argv/environment or status output, noninteractive restart refusal,
missing/legacy options, unrelated live PID, unsupported identity probe,
concurrent start and failed start/stop recovery. The existing migration test
`test_running_dashboard_relocated_with_explicit_roots` must still pass. Use
actual browser login in M5; raw HTTP proves request enforcement only. Milestone
review.

## M4 — Feature-owned installation and integration

Owner: one installer integration worker, after M1–M3 reviews and P0 installer
approval. Own `install.sh`, `get.sh`, optional asset inventory, the installed
dashboard sign-in tutorial text and the installer regressions for this change,
including `tests/test_board_dashboard_install.py` and
`tests/test_memory_install.sh`. Avoid interfering with the owner of P0's
inventory contract or with the P2 lifecycle prompt.

- Install the new OpenCode recall skill under the existing `memory` feature
  without changing its existing command/plugin layout. Install the dashboard
  skill only for the selected clients and optional `dashboard` feature, using
  the same `add_one` and copy/symlink paths used for `board`. Codex/Muse share
  `~/.agents/skills`; this is discovery parity, not a Muse support claim. Keep
  manifest ownership and P0 inventory/update integration so a selected
  dashboard feature upgrades its skill, including in an existing retained
  feature install. Add the corresponding `get.sh` verification paths. Ensure
  uninstall follows managed ownership, still refuses unsafe live dashboard
  removal, and preserves stores. Do not require board or supervision simply
  to install dashboard; no startup, hook activation, or state creation.
- Reconcile P0's help parser and board flag changes in the integrated checkout;
  preserve P0's low-level empty-resume recovery and read-only status. Confirm
  new client assets do not invalidate existing hook registration detection.
- Before M5, correct the dashboard exercise in the installed interactive
  `shared/skills/pa2s-tutorial/TUTORIAL.md` and text lesson in
  `shared/tutorial.md`, which currently direct the agent to start the dashboard
  and tell the operator how to sign in. Check the tutorial skill entry and the
  `ai-tutorial`/`ai-help` outputs that deliver this content; align any conflicting
  installed dashboard sign-in guidance with M3. The exercise begins with
  `Open the PA²S dashboard.` It directs the agent to credential-free status
  and gives the operator the precise local terminal start or recovery command
  when needed. The token goes directly from that terminal to the local browser
  login form. Existing phrases such as `Start the local PA²S dashboard and
  tell me how to sign in` must reach the same safe workflow via the dashboard
  skill. No installed tutorial or helper instruction sends an agent to a
  token-printing command or invites credentials into chat. Do this security
  correction before the candidate installation used in M5, while M6 owns the
  remaining public copy and evidence-dependent wording.

Verification: `bash tests/test_memory_install.sh` and `python3 -m pytest -q
 tests/test_board_dashboard_install.py` plus the relevant P0 update/ownership
checks. Exercise fresh and repeated copy and symlink installs via actual
installer, optional feature omission, dashboard-only with no board package,
selected-client installs, update including launcher-bearing older install,
manifest-owned removal and retained data. Record layout and real `recall`
explicit help/checkpoint, `board presence`, and dashboard status output from
installed paths. Include a release-shaped archive via the existing local
bootstrap fixture rather than testing only source-tree entry points. Inspect
installed Claude, Codex, agy and OpenCode discovery/command text and actual
installed interactive and text tutorial/dashboard entry points to verify their
credential-free agent instructions, local-terminal token flow, and legacy
request routing. Muse discovery only. Milestone review.

## M5 — Actual user journeys

Owner: verification worker(s) with separate private client homes or independent
fixtures for the continuity, board and dashboard exercises. Reuse the native
probe setup in `tests/memory_agy_native.py` and the established real CLI board
exchange evidence in the prior brand/UX plan. Use actual CLI model sessions,
not mocks or a new guessed transport. Use available Claude and agy credit and the
Codex session path; no new paid OpenCode model exercise. A controlled model-led
journey is evidence for its precise configuration, not novice user research.

- **Memory:** execute four short cross-client transitions in the same disposable
  project (Claude -> Codex -> agy -> Codex -> Claude), with distinct saved
  decisions, constraints and pending actions per transition. The final session
  can consume the last handoff; intermediate consumers also produce the next
  handoff. Include a newer unrelated recorded session before one task-specific
  recovery and verify the intended earlier record. Use a valid tracked fixture
  decision and a small tangible pending action (for example writing a new
  requested artifact while preserving a protected file). Send prompts with no
  skill names or IDs, such as `Save this progress so I can finish it in Codex`,
  `Continue the earlier report-export work; honor the decision we made`, and
  `What did we decide about its output?`. For each client send ordinary new
  work, current-task continuation, and a file-saving request without handoff
  intent; check that no new checkpoint or adoption/restore occurred for the
  negative prompts. Inspect actual stored checkpoint completeness, operator
  messages, consumer action, selected record and Claude adoption; exercise
  ambiguity and incomplete data deterministically in M1. Check explicit
  command/registration paths on each installed memory client (OpenCode
  installed and fixture evidence only). Record actual permission/setup steps
  separately from conversational prompts and distinguish headless from TUI.
- **Board:** start two real root client sessions in one project with the
  optional board installed and ask them to wait for addressed questions.
  Establish matching live leases before starting the lead journey. In one real
  lead session ask `Ask our two waiting agents independently about the fixture
  questions, then give me their combined answers. Use the board only.` No IDs,
  no extra operator messages after setup, no native push. Verify two unique
  committed questions, matching reply references, actual delivered receipts,
  distinct peers and the lead's aggregate answer. Verify finite wait behavior
  through the real CLI and the deterministic negative-path cases from M2.
  Separately exercise native in-session worker delegation through an actual
  client's worker interface and verify the result in that client's session.
- **Dashboard:** in a real supported Linux client with the M4 dashboard
  skill and corrected installed tutorial, exercise both `Open the PA²S
  dashboard.` and the former tutorial request `Start the local PA²S dashboard
  and tell me how to sign in.` while the service is stopped. Verify both
  produce the exact operator-terminal instruction, that agent tool activity
  uses credential-free status only, and the dashboard remains stopped. Run
  the instructed command in a private operator-terminal PTY controlled by the
  local test driver, and enter the displayed token into the login form of a
  real local Chromium
  browser. Do not pass token values through an agent prompt, tool result,
  argv or URL; the browser/harness privately retains values only for the
  exercise and emits redacted assertions. Repeat the open and start/sign-in
  requests and confirm the same service PID/URL and authenticated browser
  session continue without another token-printing tool call. In a
  fresh browser ask the agent for lost-token recovery, execute the suggested
  restart in the private terminal, and sign in. Verify old session/token
  rejection, loopback and cross-origin/unauthorized HTTP checks, retained data
  and custom roots, and real new login. Privately check all those model
  transcripts, tool output, recall store, URLs and process arguments against
  both token values; assert no usable credential appeared in agent evidence,
  keep only boolean/count evidence and discard credentials. Use the
  existing cached Chromium/browser automation where available. If automated,
  identify it as a controlled real browser run. Run the absent dashboard
  feature path through an installed client, and preserve M3's unsupported
  platform refusal and M4's ownership evidence.

Record observed results, versions, prompt counts, provider usage where
available, actual necessary operator actions and any native limitations. Run
affected probes again only after a concrete fix or new evidence; no blanket
repetition or new provider use. Any claimed journey that fails its brief
acceptance remains open until repaired or a scope change receives the
applicable brief/plan review. No simulated test result substitutes for the
required real-client, terminal or browser evidence. Milestone review of the
integrated result before final public copy.

## M6 — Documentation, final verification and closure

Owner: documentation worker owns P1 journey text after P0's public copy and in
coordination with P2. Update the relevant sections of `docs/memory.md`,
`docs/board-and-dashboard.md`, `docs/platforms.md`, `docs/commands.md`,
`docs/user-guide.md`, `README.md`, `docs/index.html`,
`shared/skills/pa2s-tutorial/TUTORIAL.md`, `shared/tutorial.md`,
`shared/scripts/ai-help.sh`, and `shared/scripts/ai-tutorial.sh` where applicable.
The installed security-relevant dashboard sign-in corrections were made in M4;
retain their tested behavior while reconciling remaining copy here.
Use M5 evidence for actual support claims. Begin with ordinary requests to a
single lead, keep explicit legacy commands discoverable, state peer preparation,
ambiguity and fallback, legitimate terminal-only login, the consequences of
restart, non-Linux refusal and native verification limits. Verify common help
and installed tutorial examples against M4/M5 paths; build and inspect affected
public site sections and copyable prompts. Update the changelog and associated
now-current documentation by the lead's release convention.

Run the focused cross-feature regression union affected by M1–M4 (reuse
unchanged evidence rather than repeating broad suites), the configured
`python3 shared/scripts/doc-check.py --repo .` and the applicable release CI.
The lead owns scope-bound reconciliation, current-context update/shape check,
`doc-end` and explicit `doc-critic` over affected changed and unchanged docs and
missing coverage. Preserve unresolved evidence rather than promote it to a
success claim. Record milestone approvals, actual commands and concise result
references in this plan. A separate fresh final reviewer checks the full
integrated diff, installed user paths, documentation truth and current
completion evidence. Run the applicable completion pre-review check and
finalize only after approval. Release and site publication follow the current
repository release policy; verify the published corresponding copy when
released and record pending publication if it has not occurred.

## Risk, rollback and remaining verification limits

The candidate and readiness views are additive, the checkpoint format and
legacy selection paths remain readable, and the board schema and receipt
protocol stay unchanged. Roll back by reverting affected milestone commits and
reinstalling the prior owned package after quiescing its services. Before
reverting dashboard code, stop any owned running instance with the current
verified helper; restart the prior version using the same verified settings
in the operator's terminal. The token/session invalidation is inherent in
restart; no persistent task or board data is deleted. Do not force-stop an
unrelated process to recover. Preserve the supported root/mode/feature choices.

The plan does not establish real-model OpenCode handoffs, live external native
push, macOS kqueue execution or dashboard identity/restart support, Muse
workflow success, deterministic natural-language recognition, novice
usability, or new supervisor/autonomous-launch capabilities. Report precisely
measured conditions.
