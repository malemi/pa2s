# Repair the verified code-review findings

## Intent

The independent review of commit `4b41415` (released as v9.27.0) reproduced
ten defects. Repair them through the ordinary entry points and preserve
existing installations and data. Deliver a patch release.

## Acceptance

1. Historical passive board entries without an explicit automatic-delivery
   marker stay passive when a router starts or restarts.
2. An automatic runtime-only entry has one durable selected target. A changed
   presence or restarted router cannot deliver it to a second session.
3. A live waiter owns only entries matching its project, cursor, kind and
   address. Registration and scanning cannot silently discard an eligible
   entry, and an unconsumed entry remains durably available for delivery.
4. An interrupted native submission leaves a recorded identifier and an
   explicitly recoverable outcome. Reconcile uncertain attempts and retry
   only proven unsent work. Never silently strand a claim or duplicate an
   uncertain submission.
5. The target/project sliding-window guard counts actual submission attempts,
   including retries, and reserves capacity atomically across competing senders.
6. HTTP transports never forward endpoint credentials through a redirect to
   another destination. Refuse redirects with a controlled diagnostic.
7. Stale OpenCode presence does not make an inactive historical session
   eligible for automatic runtime-only routing; explicit session targeting
   retains its documented behavior.
8. The environment migration handles indexed Bash array arithmetic references
   or refuses ambiguous profiles before any file is written. Ordinary prior
   migration cases continue to work.
9. Reinstalling a previously backed-up destination that is now absent retains
   its valid previous backup association through uninstall/restore.
10. A release interrupted after the exact intended tag is pushed can be
    retried safely to create or finish the GitHub Release and required assets.
    Existing unrelated tags, commits, or conflicting assets remain protected.

## Constraints

Reuse the existing board/router stores, ownership rules, native delivery
provenance and installation manifest. Maintain compatibility with databases
and archives produced by v9.26.0/v9.27.0; migration and recovery are bounded and
preserve board history, pending records, backups and foreign settings.
Preserve existing passive/explicit-target behavior, veto/hop/spend limits,
no-push semantics and append-only board schema. Do not send real native or
paid model requests during verification. Use isolated reproducible fixtures
for each confirmed regression and retain precise evidence. No unrelated
refactoring or feature expansion. Review each milestone, run exact-commit
Linux/macOS CI, publish a patch and verify the installed kit. Avoid repeating
the full CI suite locally per the operator's release preference.
