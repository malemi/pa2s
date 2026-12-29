---
status: active
---
# Maintenance recovery UX execution plan

Approved brief: [maintenance recovery UX](../briefs/2026-12-29-maintenance-recovery-ux.md).

## Milestones

1. Public recovery surface and useful errors. Extend the existing maintenance launcher and bootstrap for documented dashboard and board management, including first upgrades without a launcher. Centralize retry wording, retain service-specific diagnostics and child exit status, remove raw subprocess representations. Identify active board commands using safe process identity, without exposing arguments. Preview and actual refusal both provide the correct public recovery steps. Owners: maintenance launcher/installer diagnostic implementation and public command docs.
2. Managed dashboard transition. Extend the preserving updater to preflight all selected groups before mutation, verify the live dashboard using the existing recovery/identity code, and serialize update and service changes using the established write lock. Stage a private, atomic restart record before stopping a verified owned daemon, with the original routing/port/home and identity, no credentials. Keep child guards against unexpected processes. Dry-run performs no writes. Restore the original running state on success and recoverable failure, using the verified currently installed assets; retain a recovery record and give actionable public commands when restoration is unsafe. Reconcile interrupted records before retry. Preserve configured service roots and stopped state. Verify login/session semantics and restore them when supported; disclose any unavoidable reauthentication with instructions. Unknown/foreign services and active board and supervision writers remain refusal boundaries. Owner: preserving updater and dashboard identity/lifecycle implementation.
3. Integration and documentation. Verify both public entry points against an isolated genuine previous-release copy with a running dashboard. Check dry-run identity and no writes, actual same-port restoration, error/partial recovery, stopped state, unsafe ownership, active board/writer remediation, discoverable help and no transient installer command representations. Extend focused existing regression coverage. Update user-facing maintenance references, README, dashboard contract, active context and changelog. Run documentation closure and a separate final native-path review before publication and live installation.

## Dependencies and rollback

Milestone 1 public commands and milestone 2 service coordination can be implemented with disjoint files where practical; integration review gates precede dependent work. Keep old installed files and service ownership intact on refused preflight. Existing preserving-update partial group receipt semantics remain authoritative; retry verifies current assets and resumes safely. A recovery record preserves the obligation to restore a previously active service across interruptions. Never force termination by PID alone. Final release uses existing verified publication workflow.
