# docs/

<!-- doc-scope:start -->
Scope: Routing index for transversal documentation; repository inventory and ownership remain in the configured root index.
<!-- doc-scope:end -->

Index of transversal docs for this repo. The repo overview, roles, and
ownership live only in the index file — see [`../AGENTS.md`](../AGENTS.md).
Do not duplicate that inventory here.

## Volatile

- [`active-context.md`](active-context.md) — last done / in progress / next
  as a current snapshot, never a session log.
- [`active-context-archive.md`](active-context-archive.md) — pruned session
  narrative, dated, newest first; cold storage, never read at session start.
- [`execution-plans/`](execution-plans/) — machine-readable multi-step plans.
- [`briefs/`](briefs/) — dated what/why records of workstreams, each paired
  with an execution plan (`YYYY-MM-DD-<slug>.md`).

## Test audits

- [Session memory, documentation gate and the slowest tests](test-audits/2026-12-24-memory-gate-and-slow-tests.md) — the decision on each of 926 tests, what changed in the twelve slowest others, and the files that no audit has covered.
- [Board, dashboard and supervision](https://github.com/malemi/pa2s/blob/main/docs/test-audits/2026-12-23-v9161-test-prune.md) — v9.16.1 regression coverage and consolidation decisions.
- [Supervision](test-audits/2026-10-27-supervision-test-pruning.md) — the 62 supervision tests of October 2026: each kept, consolidated or removed, and why.

## Durable

- [PA²S](pa2s.md) — visual tour: several coding tools as one team, then the memory, handoffs, project documents and board that keep it together.
- [`user-guide.md`](user-guide.md) — complete user guide from installation and client switching to roles, commands, and uninstall.
- [`commands.md`](commands.md) — complete reference of every PA²S command, skill, role, and opt-in workflow across clients.
- [`platforms.md`](platforms.md) — supported coding clients, installer targets, shared skill discovery, and verified limits.

- [`session-recall.md`](session-recall.md) — native recall experiment, its scoring and private replay, and the second protocol the memory measurement runs under on Claude Code and Codex.
- [`memory.md`](memory.md) — the `recall` command, the per-project session
  store, activation, startup integration and measured per-client support.
- [`supervision.md`](supervision.md) — persistent Codex/Claude supervision, activation,
  task/memory ownership, harness integration and measured native limits.
- [`board-and-dashboard.md`](board-and-dashboard.md) — opt-in cross-client local
  coordination board and loopback `127.0.0.1` PA²S operator dashboard.
- [`principles.md`](principles.md) — what is allowed to exist, in code and in
  docs: the uncertainty-reduction rule and the log exemption.
- [`documentation-harness.md`](documentation-harness.md) — contract, gates,
  plan states, baseline semantics, and living-document rules.
- [`harness-runtime-support.md`](harness-runtime-support.md) — measured client modes,
  instruction-loading conditions, startup cost, and remaining bypasses.
- [`scope-guard.md`](scope-guard.md) — scope declaration format, runtime guard
  behavior, capability levels, and known bypasses.
- [`runtime-completion.md`](runtime-completion.md) — automatic-av retirement, ownership,
  manual av preservation and native reload limits.
- [`reread-guard.md`](reread-guard.md) — per-runtime re-read behavior and
  installed-client verification status.
- [`verification-warnings.md`](verification-warnings.md) — advisory execution
  receipts, explicit session binding and independently switchable notifications;
  and the lead reminder, which sends the operator's session to documents and workers.
- [`model-router.md`](model-router.md) — the opt-in model router: session
  memory, rotation and hand-off, and the worker-report budget.
- [`known-issues-and-solutions.md`](known-issues-and-solutions.md) — recurring
  verified problems and their fixes.
- [`harness-backlog.md`](harness-backlog.md) — unresolved harness work only.
- [`quality-grades.md`](quality-grades.md) — recorded quality assessments.

Other durable docs are added only when the knowledge exists; the harness does
not fabricate architecture, conventions, or system rules as placeholders.
