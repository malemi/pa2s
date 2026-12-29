# Maintenance recovery UX

## Intent

A maintainer trying to reinstall the current release encountered an active-dashboard refusal and a Python subprocess representation containing a transient installer path. The message gave no usable command. The existing maintenance workflow forced the maintainer to discover implementation paths and manually sequence service operations.

## Scope and acceptance

- Both `pa2s update` and the official preserving bootstrap handle a verifiably owned running dashboard as part of the update, preserving its configuration and restoring its prior running state when safe. The preview is read-only and explains the actual apply behavior. A refused, interrupted or partially applied update has a clear recovery path and never silently loses the service's running state.
- Maintenance failures identify the actual problem and give a concrete, copyable supported command or a specific operator action and retry command. Ordinary failures expose no temporary installer command repr. Unknown ownership, foreign processes, incompatible live writers and unavailable service state remain safe refusal boundaries; there is no indiscriminate process termination.
- Expose and document public maintenance commands for dashboard operations and other upgrade recovery operations that require operator commands. Discoverability comes from `pa2s help` and the user guide. A first-upgrade user without an installed launcher can still follow the bootstrap's recovery instructions. User-facing instructions do not require knowledge of private configuration-directory scripts.
- Exercise the real public launcher and bootstrap against a genuine installed copy with a running dashboard. Verify preservation, dry-run, successful service restoration, actionable refusal, partial/failure recovery, and installed help/documentation agreement. Use focused tests for demonstrated regressions; avoid repeated suites.

## Constraints and assumptions

The operator wants a human-first update experience and explicit recovery commands. Existing feature selections, memory, ownership, local data, and unrelated processes are preserved. The change is limited to maintenance and its public recovery surface; independent feature APIs continue to work. A separate public release and live install verification are required after reviewed closure.
