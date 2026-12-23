# Automatic dashboard refresh

## Intent and scope

Operators should see changes from other sessions while they work in the local
dashboard. Extend `refreshOverview` in `shared/dashboard/ui.py` to poll the
existing overview endpoint after login or session restoration. Keep the API
and authentication model unchanged.

## Assumptions and constraints

About five seconds between updates is sufficient in an active tab. Slow
requests and browser throttling may extend that interval. Allow only one
overview request at a time across polling, manual Refresh and action updates.
Stop polling on logout or loss of authentication. Ignore late responses from
a previous session.

## Acceptance

In a real browser connected to the local dashboard, change the board from
another client and observe the change without clicking Refresh. Verify that
the chosen project, form drafts and focused reply text for still-open board
questions or supervision parks survive refreshes. Check that manual Refresh
still works, a delayed response causes no overlapping requests, and Logout
returns to the login screen with no further polling.
