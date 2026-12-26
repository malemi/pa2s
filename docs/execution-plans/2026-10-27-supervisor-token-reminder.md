---
status: superseded
---
# Supervisor token reminder

Closed on 2026-12-26 as superseded. M1 works: every supervisor message of two real supervisions carried the reminder. The rules of M2 ship in `shared/supervision/POLICY.md` and both supervisor skills. The [controller repair](2026-11-14-supervision-controller-repair.md) replaced the rest of M2: assessments run on triggers, not at every scheduled check, and the code refuses a message behind an unread one or on a heartbeat alone. That a supervisor recognizes waste is not proven, and the proof is not pursued because of its cost ([limit](../supervision.md#what-a-model-judges)). The text below is the plan as it stood; its unticked boxes stay unmet.

Brief: ../briefs/2026-10-27-supervisor-token-reminder.md
Evidence: `/tmp/supervisor-token-reminder-20261027/`, retained.

## Current scope — reopened 2026-10-28

M1 and its delivery remain completed with retained evidence. M2 source changes
are implemented; native behavioral verification remains pending.
The operator authorizes M2 implementation and subsequent local installation.
Session activation remains outside this step.

## M2 — Continuous waste assessment without hooks

Lead owns a focused update to both supervisor skill entries and shared policy.
At every scheduled assessment, inspect the lead, workers and supervisor itself
for redundant checks or reads, overlapping delegation, unchanged failed retries
and optional work delaying acceptance. This responsibility starts with the
mandate, independently of operator cost alarms.

Use observed changes and valid evidence. Direct a concrete correction through
the root lead when waste is established; verify its effect at the next check.
Preserve useful long operations and required reviews. Changed inputs can justify
repeating a check. Preserve authorized work and operator boundaries while
eliminating avoidable token consumption.

Keep the requested five-minute cadence. Healthy checks need no target message;
the existing reminder accompanies useful contacts. Reconcile pending instructions
before further contact and avoid routine reminders behind unread messages. This
is a skill requirement, not enforced native queue deduplication. Keep current
memory concise, supersede obsolete summaries, preserve unresolved failures and
audit history, and report unavailable consumption as unknown.

Acceptance:
- [x] Both skill entries and policy consistently require continuous assessment.
- [ ] Without an operator alarm, a redundant check is redirected toward the
  remaining acceptance using still-valid evidence.
- [ ] A justified repeat after changed inputs and useful long work proceed.
- [ ] An idle unfinished lead receives a concrete next action that reuses valid
  evidence and advances the remaining acceptance.
- [ ] An unread intervention or unchanged healthy state produces no additional
  routine reminder or courtesy exchange.

Review the revised brief and plan before implementation. Reuse existing evidence
and assess representative transcripts against these cases. Static checks prove
instruction consistency only. Native behavioral trials require an explicit
bounded spending allowance; until observed, model compliance remains unverified
and M2 must not be declared verified complete. Rollback restores only M2 edits.

Excluded: hooks, AG2 adoption, runtime interception, observers, automatic token
counters, scheduler/transport changes, queue repair, model changes,
reactivation, messages to operational sessions, commits and releases. Known
reconciliation and stale-message limitations remain separate follow-up work.

M2 source evidence: `/tmp/supervisor-m2-20261028/` and
`/tmp/mrcall-ai-kit/supervisor-token-reminder/m2_implement.log`. Both skill
validators pass. Synthetic transcript review assesses instruction consistency;
it does not establish native compliance or measured savings. Remaining behavior
checkboxes stay open. Local installation for Codex and Claude is verified:
both skill entries and shared policy exactly match reviewed source bytes. Cron
and persisted supervision state are unchanged; no operational session was
contacted. Evidence: `/tmp/supervisor-m2-install-20261028/verification.json` and
both installer logs in that directory. Existing sessions have not been verified
to reload the new instructions.

## M1 — Shared send rule and instructions

Lead owns the small shared control change, both skill entries, shared policy and
command reference, supervision contract and two existing CLI scenarios. Before
editing, retain original bytes including unrelated README/context WIP.

Append a compact constant reminder only on a new intervention send. Preserve the
operator's instruction and existing intent identity comparisons. Record the actual
outgoing text in an append-only intervention-message audit entry; include this
entry in intervention-status history. Replayed/uncertain legacy events reconcile
without sending or rewriting their original instruction. No changes to scheduler,
limits, transport framing, permissions or model selection.

Both skills and policy require an explicit token-conservation reminder on every
contact, including direct/native contacts outside the CLI, and propagation through
the lead to workers. The reminder asks for concise requests/reports, evidence reuse,
no repeated checks or unnecessary delegation, and respect for operator spending
limits. Explain deterministic CLI insertion separately from unverified obedience.

Extend existing actual Codex and Claude CLI scenarios to inspect the delivered
instruction/reminder and retained audit, including a second distinct contact and
same-event replay without duplication. Reuse existing pause/stale/uncertainty
checks. Run focused control/Claude CLI cases; no new scalar-validator matrices,
full-suite repetition or paid model trials. Validate both skill entry files.
Review this integrated milestone before local installation.

## Delivery and closure

Install supervision locally for both clients using existing backup ownership rules,
without activating or messaging operational sessions. Verify delivered bytes and
rerun the same focused CLI paths against the installed CLI. Keep logs and temp files.
Apply doc-end to the changed contracts and unchanged current context, then obtain a
separate fresh final review and checker finalization. Preserve prior WIP and exact
before bytes for scoped rollback. No commit, release, arbitrary spending cap or
worker termination deadline. Native model compliance remains unverified.
