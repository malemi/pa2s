---
name: pa2s-dashboard
description: Help the operator open the local PA²S dashboard, check its running state, sign in from their own terminal, or recover a lost login token. Use only credential-free status from the coding session.
---

# Local PA²S dashboard

When the operator asks to open the PA²S dashboard, check its state from your
shell with the installed command:

```sh
dashboard_cli="${PA2S_HOME:-$HOME/.config/pa2s}/dashboard"
python3 "$dashboard_cli" --json status
```

If status reports `startup_supported: false`, explain that this platform can
inspect or clean a dead record but dashboard startup and login recovery require
Linux `/proc`. Stop there for an open request.

If the status confirms a running dashboard, give the verified loopback URL to
the operator. Open the URL locally if the client can safely do that. Existing
browser sessions remain signed in. If the dashboard is stopped, give the
operator exactly this command to run in their own ordinary terminal (outside
the coding session):

```sh
pa2s dashboard start
```

The terminal prints the local URL and a private ephemeral login token. The
operator enters the token directly into the browser's login form. You may
check status afterward, which never returns the token. If the operator has
lost the login token for an existing dashboard, give them this command to run
in their own ordinary terminal:

```sh
pa2s dashboard restart
```

Restart ends existing browser sessions, invalidates the old token and issues
a fresh token in the operator's terminal. The operator signs in through the
browser login form. It preserves the same verified dashboard configuration
and local PA²S data. If a custom dashboard home was selected, include the
exact `--dashboard-home` option in both terminal commands. For a first start
with an explicitly requested board home, port or supervision roots, include
the corresponding options. Restart uses the verified existing configuration.
If the maintenance launcher is unavailable in the operator’s terminal, offer the
published bootstrap maintenance command instead:

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --maintenance dashboard start
```

Use `restart` in place of `start` for token recovery.

Never run either token-printing command from the coding session, ask the
operator to paste a token into chat, read or print a token, or append one to a
URL or argument. Status failures are not evidence that the dashboard is safe
to start or restart. Tell the operator what the diagnostic says and the
explicit recovery it supplies.

The dashboard requires Linux process identity verification and is an optional
installation feature. Safe shutdown and recovery also require Linux pidfd
support. If the helper is missing or incompatible, explain the
problem and give the operator the published installer command, selecting
`dashboard` (and retaining desired features and client selection):

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh
```

Restart the coding client after updating, then retry. Do not execute the
updater from this failure path.
