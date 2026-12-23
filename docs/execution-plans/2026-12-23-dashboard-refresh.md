---
status: completed
---

# Automatic dashboard refresh

## M1 — Refresh the authenticated overview

The [approved brief](../briefs/2026-12-23-dashboard-refresh.md) and existing
overview API are the only dependencies. After plan approval and publication,
the implementation owner extends `refreshOverview` in `shared/dashboard/ui.py`.
Schedule the next read about five seconds after completion. Serialize manual
and post-action refreshes with polling. Start on login or session restoration,
stop on logout or HTTP 401 and discard stale responses. Preserve project and
form values, matching reply drafts and focus by question or park identity.

The implementation owner extends the Node harness in `tests/test_dashboard_server.py`
with controlled timers and delayed responses to check scheduling, session
changes and draft preservation. Run `python3 tests/test_dashboard_server.py`.
A separate worker runs the brief's browser scenario against the updated local
server, recording visible changes, focus, request timing and concurrency
through manual Refresh and Logout.

The lead updates `docs/board-and-dashboard.md` and `CHANGELOG.md`, submits
the integrated changes and both results for milestone review, then completes
documentation checks and separate final review.

## Rollback

Revert the refresh changes to the UI, tests and documentation, restart the
dashboard and reload the page. Stored data and API contracts remain unchanged.
