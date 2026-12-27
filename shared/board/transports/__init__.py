"""Unified NativeTransport registry across Claude Code, Codex, OpenCode and Antigravity CLI."""
from __future__ import annotations

import errno
import os
from pathlib import Path
import urllib.error
import urllib.request

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The adapter validates and authenticates a specific loopback endpoint.
        # Even another loopback port belongs to a different trust boundary.
        # Returning None lets urllib raise HTTPError for the original response.
        return None


LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class TransportError(RuntimeError):
    def __init__(self, message, *, uncertain=False, deferred=None, sandbox_blocked=False):
        super().__init__(message)
        self.uncertain = bool(uncertain)
        self.deferred = deferred
        self.sandbox_blocked = bool(sandbox_blocked)


def is_sandbox_error(exc):
    """Identify local sandbox refusals (EACCES/EPERM) walking wrapped __cause__/__context__ chains."""
    visited = set()
    stack = [exc]
    while stack:
        cur = stack.pop()
        if cur is None or id(cur) in visited:
            continue
        visited.add(id(cur))
        if getattr(cur, 'sandbox_blocked', False):
            return True
        if isinstance(cur, PermissionError):
            return True
        if isinstance(cur, OSError) and cur.errno in (errno.EACCES, errno.EPERM):
            return True
        if isinstance(cur, urllib.error.URLError) and isinstance(cur.reason, BaseException):
            stack.append(cur.reason)
        if isinstance(cur, BaseException):
            if cur.__cause__ is not None:
                stack.append(cur.__cause__)
            if cur.__context__ is not None:
                stack.append(cur.__context__)
    return False


def kit_roots(install_root=None, env=None):
    env = os.environ if env is None else env
    roots = []
    explicit = (env.get('PA2S_HOME') or '').strip() or (env.get('MRCALL_KIT_HOME') or '').strip()
    if explicit:
        roots.append(Path(explicit).expanduser().absolute())
    if install_root is not None:
        roots.append(Path(os.path.abspath(str(install_root))))
    here = Path(__file__).resolve()
    # installed: <kit_root>/board_app/transports/__init__.py -> parents[2] == <kit_root>
    # checkout:  <repo>/shared/board/transports/__init__.py  -> parents[3] == <repo>, parents[2] == <repo>/shared
    roots.append(here.parents[2])
    if len(here.parents) > 3:
        roots.append(here.parents[3])
    unique = []
    seen = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def get_transport(runtime, *, install_root=None, env=None, router_store=None, **kwargs):
    if runtime == 'claude':
        from .claude import ClaudeBoardTransport
        return ClaudeBoardTransport(install_root=install_root, env=env, **kwargs)
    if runtime == 'codex':
        from .codex import CodexBoardTransport
        return CodexBoardTransport(install_root=install_root, env=env, **kwargs)
    if runtime == 'opencode':
        from .opencode import OpenCodeBoardTransport
        return OpenCodeBoardTransport(env=env, router_store=router_store, **kwargs)
    if runtime == 'agy':
        from .agy import AgyBoardTransport
        return AgyBoardTransport(env=env, router_store=router_store, **kwargs)
    raise TransportError(f'no reactive transport for runtime {runtime!r}')
