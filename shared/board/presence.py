"""Session presence registration, discovery and stale pruning across PA²S runtimes."""
from __future__ import annotations

import os
from pathlib import Path
import time

from .router_store import RouterStore, proc_start_id, redact_endpoint
from .store import AGENT_RUNTIMES, KINDS, BoardError, BoardStore, default_board_home
from .transports import TransportError, get_transport
from .transports.agy import _assert_loopback_address
from .transports.opencode import has_fresh_registration

PUSH_RUNTIMES = ('claude', 'codex', 'opencode', 'agy')


def capture_agy_endpoint(env=None):
    """Capture private Antigravity LS address and CSRF token from caller env (never logged)."""
    env = os.environ if env is None else env
    raw_addr = (env.get('ANTIGRAVITY_LS_ADDRESS') or '').strip()
    csrf = (env.get('ANTIGRAVITY_CSRF_TOKEN') or '').strip()
    if not raw_addr or not csrf:
        return {}
    try:
        addr = _assert_loopback_address(raw_addr)
    except TransportError:
        return {}
    return {'kind': 'agy_ls', 'ls_address': addr, 'csrf_token': csrf}


def read_session_usage(runtime, session_id, *, env=None, install_root=None,
                       router_store=None, transport_for=None):
    """Best-effort cumulative token reading for baseline capture; returns int or None."""
    if runtime not in PUSH_RUNTIMES:
        return None
    try:
        transport = (
            transport_for(runtime)
            if callable(transport_for)
            else get_transport(runtime, install_root=install_root, env=env, router_store=router_store)
        )
        usage = transport.read_usage(session_id)
    except Exception:
        return None
    if isinstance(usage, int) and not isinstance(usage, bool) and usage >= 0:
        return int(usage)
    return None


def touch_caller(board_home, runtime, session_id, project_root, *, cwd=None,
                 create_if_missing=False, env=None, install_root=None,
                 transport_for=None, capture_baseline=False, pid=None):
    """Opportunistically upsert caller presence into router.sqlite3.

    When create_if_missing is False (read commands), creates zero files or directories if
    neither board.sqlite3 nor router.sqlite3 exists yet.
    """
    if runtime not in AGENT_RUNTIMES or not session_id or not project_root:
        return None
    env = os.environ if env is None else env
    root = Path(board_home or default_board_home(env)).expanduser().absolute()
    if not create_if_missing:
        if not (root / 'router.sqlite3').exists():
            return None

    endpoint = capture_agy_endpoint(env) if runtime == 'agy' else {}
    capabilities = {'push': runtime in PUSH_RUNTIMES, 'wait': True}
    caller_cwd = cwd or os.getcwd()
    start_id = proc_start_id(pid) if isinstance(pid, int) and pid > 0 else None

    with RouterStore(root, read_only=False, env=env) as rstore:
        existing = rstore.get_presence_private(runtime, session_id)
        baseline = None
        if not existing or existing.get('spend_baseline') is None:
            should_probe = capture_baseline or callable(transport_for) or runtime == 'agy'
            if should_probe:
                tokens = read_session_usage(
                    runtime, session_id, env=env, install_root=install_root,
                    router_store=rstore, transport_for=transport_for,
                )
                if tokens is not None:
                    baseline = {'unit': 'tokens', 'tokens': tokens, 'at': time.time()}
        rstore.upsert_presence(
            runtime,
            session_id,
            project_root,
            cwd=caller_cwd,
            pid=pid,
            start_ticks=start_id,
            endpoint=endpoint if endpoint else None,
            capabilities=capabilities,
            spend_baseline=baseline,
            state='active' if runtime != 'muse' else 'pull_only',
        )
        stored = rstore.get_presence_private(runtime, session_id)
    if stored is None:
        return None
    out = {
        'runtime': stored['runtime'],
        'session_id': stored['session_id'],
        'project_root': stored['project_root'],
        'cwd': stored['cwd'],
        'pid': stored['pid'],
        'capabilities': stored['capabilities'],
        'has_spend_baseline': stored['spend_baseline'] is not None,
        'registered_at': stored['registered_at'],
        'last_seen_at': stored['last_seen_at'],
        'state': stored['state'],
    }
    out.update(redact_endpoint(stored.get('endpoint')))
    return out


def discover_all(board_home=None, project_root=None, *, runtime=None, env=None,
                 install_root=None, transport_for=None, persist=False, wait_kind=None):
    """Discover live sessions across runtimes and merge with redacted presence records."""
    env = os.environ if env is None else env
    root = Path(board_home or default_board_home(env)).expanduser().absolute()
    if runtime is not None and runtime not in AGENT_RUNTIMES:
        raise BoardError(f'runtime filter must be an agent runtime in {AGENT_RUNTIMES}; got {runtime!r}')
    if wait_kind is not None and wait_kind not in KINDS:
        raise BoardError(f'wait kind must be one of {KINDS}; got {wait_kind!r}')
    if wait_kind is not None and not persist:
        for filename in ('board.sqlite3', 'router.sqlite3'):
            if (root / f'{filename}-wal').exists() and not (root / f'{filename}-shm').exists():
                raise BoardError(f'cannot inspect waiter readiness without creating SQLite sidecars for {filename}; '
                                 'retry after the active writer has recovered or closed')

    runtimes_to_probe = [runtime] if runtime in PUSH_RUNTIMES else ([] if runtime == 'muse' else list(PUSH_RUNTIMES))
    by_key = {}

    with RouterStore(root, read_only=not persist, env=env) as rstore:
        for row in rstore.list_presence(project_root=project_root, runtime=runtime):
            item = dict(row)
            item['live_status'] = 'pull_only' if row['runtime'] == 'muse' else 'registered'
            item['can_accept_input'] = False
            by_key[(row['runtime'], row['session_id'])] = item

        for rt in runtimes_to_probe:
            try:
                transport = (
                    transport_for(rt)
                    if callable(transport_for)
                    else get_transport(rt, install_root=install_root, env=env, router_store=rstore)
                )
                discovered = transport.discover(project_root=project_root)
            except Exception:
                continue
            for entry in discovered or []:
                sid = entry.get('session_id')
                if not sid:
                    continue
                proj = entry.get('project_root') or project_root
                # An idle OpenCode candidate is eligible only because of a recent
                # registration. Listing it must not renew this evidence forever.
                if persist and proj and (rt != 'opencode' or entry.get('status') == 'active'):
                    existing = rstore.get_presence_private(rt, sid)
                    baseline = None
                    if not existing or existing.get('spend_baseline') is None:
                        tokens = read_session_usage(
                            rt, sid, env=env, install_root=install_root,
                            router_store=rstore, transport_for=transport_for,
                        )
                        if tokens is not None:
                            baseline = {'unit': 'tokens', 'tokens': tokens, 'at': time.time()}
                    rstore.upsert_presence(
                        rt,
                        sid,
                        proj,
                        cwd=entry.get('cwd'),
                        capabilities={'push': True, 'wait': True},
                        spend_baseline=baseline,
                        state=entry.get('status') or 'active',
                    )
                key = (rt, sid)
                merged = dict(by_key.get(key) or {})
                merged.update({
                    'runtime': rt,
                    'session_id': sid,
                    'project_root': proj,
                    'cwd': entry.get('cwd') or merged.get('cwd'),
                    'live_status': entry.get('status') or 'unreachable',
                    'can_accept_input': bool(entry.get('can_accept_input')),
                })
                if 'has_endpoint' not in merged:
                    merged['has_endpoint'] = rt != 'agy' or merged.get('can_accept_input', False)
                by_key[key] = merged

        if wait_kind is not None:
            ready = {}
            if rstore.version == 1:
                leases = rstore.matching_waiter_details(project_root, None, None, runtime=runtime)
            else:
                with BoardStore(root, read_only=True, env=env) as bstore:
                    sequence = bstore.max_sequence() + 1
                leases = rstore.matching_waiter_details(project_root, sequence, wait_kind, runtime=runtime)
            for lease in leases:
                key = (lease['runtime'], lease['session_id'])
                ready[key] = lease['project_root']
                if key not in by_key:
                    by_key[key] = {
                        'runtime': lease['runtime'], 'session_id': lease['session_id'],
                        'project_root': lease['project_root'] or project_root,
                        'live_status': 'waiting', 'can_accept_input': False, 'has_endpoint': False,
                    }
            for key, item in by_key.items():
                item['board_wait_ready'] = None if rstore.version == 1 else key in ready
                if key in ready:
                    item['board_wait_project'] = ready[key]

    return sorted(by_key.values(), key=lambda x: (x['runtime'], x['session_id']))


def prune_stale(board_home=None, *, env=None, install_root=None, transport_for=None):
    """Remove dead/unreachable presence rows and expired wait leases from router.sqlite3."""
    env = os.environ if env is None else env
    root = Path(board_home or default_board_home(env)).expanduser().absolute()
    if not (root / 'router.sqlite3').exists():
        return {'removed_presence': [], 'removed_leases': 0}

    removed_presence = []
    with RouterStore(root, read_only=False, env=env) as rstore:
        rows = rstore.list_presence()
        for row in rows:
            rt = row['runtime']
            sid = row['session_id']
            if rt == 'muse':
                pid = row.get('pid')
                if isinstance(pid, int) and pid > 0 and proc_start_id(pid) is None:
                    rstore.remove_presence(rt, sid)
                    removed_presence.append({'runtime': rt, 'session_id': sid, 'reason': 'dead_pid'})
                continue
            if rt not in PUSH_RUNTIMES:
                continue
            try:
                transport = (
                    transport_for(rt)
                    if callable(transport_for)
                    else get_transport(rt, install_root=install_root, env=env, router_store=rstore)
                )
                info = transport.inspect(sid)
                status = (info or {}).get('status')
            except Exception:
                info = {}
                status = 'unreachable'
            reason = status if status in ('unreachable', 'notLoaded') else None
            if (rt == 'opencode' and (info or {}).get('native_active') is False
                    and not has_fresh_registration(row)):
                reason = 'expired_registration'
            if reason and rstore.remove_presence(rt, sid, last_seen_at=row['last_seen_at']):
                removed_presence.append({'runtime': rt, 'session_id': sid, 'reason': reason})
        removed_leases = rstore.prune_stale_wait_leases()
    return {'removed_presence': removed_presence, 'removed_leases': removed_leases}
