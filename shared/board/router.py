"""Reactive peer delivery engine, loop/spend guardrails, and dormant `board router` daemon."""
from __future__ import annotations

import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import select
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import uuid

from .envelope import render_peer_envelope
from .presence import PUSH_RUNTIMES
from .router_store import RECLAIMABLE_STATES, RouterStore, is_same_process, proc_start_id
from .store import AGENT_RUNTIMES, BoardError, BoardStore, default_board_home
from .transports import TransportError, get_transport, is_sandbox_error, kit_roots
from .watch import BoardCursorWatcher

_INSTALL_ROOT = None
_ENTRY_PATH = None

TARGET_RATE_LIMIT = 6
PROJECT_RATE_LIMIT = 20
RATE_WINDOW_SECONDS = 60.0
PING_PONG_MAX_MESSAGES = 6
PING_PONG_WINDOW_SECONDS = 120.0
BURST_COALESCE_WINDOW_SECONDS = 0.25
BREAKER_THRESHOLD = 3
DEFAULT_UNRESOLVED_GRACE_SECONDS = 30.0

_LEDGER_MODULE_CACHE = {}


def _resolve_install_root(install_root=None):
    if install_root is not None:
        return Path(os.path.abspath(str(install_root)))
    if _INSTALL_ROOT is not None:
        return Path(os.path.abspath(str(_INSTALL_ROOT)))
    pkg = sys.modules.get('board_app')
    if pkg is not None and getattr(pkg, '_INSTALL_ROOT', None) is not None:
        return Path(os.path.abspath(str(pkg._INSTALL_ROOT)))
    return None


def _resolve_entry_path(entry_path=None):
    if entry_path is not None:
        return str(entry_path)
    if _ENTRY_PATH is not None:
        return str(_ENTRY_PATH)
    pkg = sys.modules.get('board_app')
    if pkg is not None and getattr(pkg, '_ENTRY_PATH', None) is not None:
        return str(pkg._ENTRY_PATH)
    cli_mod = sys.modules.get('board_app.cli')
    if cli_mod is not None and getattr(cli_mod, '_ENTRY_PATH', None) is not None:
        return str(cli_mod._ENTRY_PATH)
    return str(Path(__file__).resolve().parents[1] / 'scripts' / 'board.py')


def _load_ledger_module(install_root=None, env=None):
    for root in kit_roots(install_root=_resolve_install_root(install_root), env=env):
        for candidate in (root / 'supervision' / 'ledger.py', root / 'shared' / 'supervision' / 'ledger.py'):
            if candidate.is_file():
                key = str(candidate)
                if key in _LEDGER_MODULE_CACHE:
                    return _LEDGER_MODULE_CACHE[key]
                spec = importlib.util.spec_from_file_location('pa2s_board_ledger', candidate)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    _LEDGER_MODULE_CACHE[key] = mod
                    return mod
    raise BoardError('supervision ledger module not found; cannot record board provenance')


def _ledger_path(env=None):
    env = os.environ if env is None else env
    explicit = ((env.get('PA2S_SUPERVISION_LEDGER') or env.get('MRCALL_SUPERVISION_LEDGER')) or '').strip()
    if explicit:
        return Path(explicit).expanduser().absolute()
    xdg = (env.get('XDG_STATE_HOME') or '').strip()
    base = Path(xdg).expanduser().absolute() if xdg else (Path.home() / '.local/state').absolute()
    return (base / 'pa2s' / 'ledger' / 'ledger.sqlite3').absolute()


def record_board_ledger(event_id, target_session_id, board_home, entry_id, *, install_root=None, env=None):
    """Record a peer push in the shared supervision ledger with kind='board' before send."""
    mod = _load_ledger_module(install_root=install_root, env=env)
    path = _ledger_path(env=env)
    ledger = mod.Ledger(path)
    try:
        ledger.record(str(event_id), str(target_session_id), 'board', str(board_home), str(entry_id))
    finally:
        ledger.close()


# ---- Router daemon info & locking ----

def _assert_no_symlinks(path):
    p = Path(path).expanduser().absolute()
    for part in [p, *p.parents]:
        if part.is_symlink():
            raise BoardError(f'symlink board path refused: {part}')
    return p


def _ensure_private_dir(path):
    p = _assert_no_symlinks(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.mkdir(mode=0o700, exist_ok=True)
    info = p.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise BoardError(f'unsafe board directory ownership or type: {p}')
    os.chmod(p, 0o700)
    return p


@contextlib.contextmanager
def _router_lock(board_home):
    home = _ensure_private_dir(board_home)
    lock_path = home / '.router.lock'
    if lock_path.is_symlink():
        raise BoardError(f'symlink router lock refused: {lock_path}')
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or (stat.S_IMODE(info.st_mode) & 0o077)
            or info.st_nlink != 1
        ):
            raise BoardError(f'unsafe router lock ownership, type, permissions or links: {lock_path}')
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield home
    finally:
        os.close(fd)


def read_router_info(board_home, env=None):
    """Read router.json strictly read-only without creating files or directories."""
    home = _assert_no_symlinks(board_home or default_board_home(env))
    if home.exists():
        hstat = home.lstat()
        if not stat.S_ISDIR(hstat.st_mode) or hstat.st_uid != os.getuid() or (stat.S_IMODE(hstat.st_mode) & 0o077):
            raise BoardError(f'unsafe board directory ownership or permissions: {home}')
    info_path = home / 'router.json'
    if info_path.is_symlink():
        raise BoardError(f'symlink router.json refused: {info_path}')
    if not info_path.is_file():
        return None
    try:
        st = info_path.lstat()
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_nlink != 1
            or st.st_uid != os.getuid()
            or (stat.S_IMODE(st.st_mode) & 0o077)
        ):
            raise BoardError(f'unsafe router.json ownership, links or permissions: {info_path}')
        return json.loads(info_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise BoardError(f'unreadable router.json: {exc}') from None


def _write_router_info(board_home, payload):
    home = _ensure_private_dir(board_home)
    info_path = home / 'router.json'
    tmp_path = home / f'.router.json.{os.getpid()}.tmp'
    if info_path.is_symlink() or tmp_path.is_symlink():
        raise BoardError('symlink router.json refused')
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, info_path)
        os.chmod(info_path, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def is_router_live(info):
    if not isinstance(info, dict):
        return False
    return is_same_process(info.get('pid'), info.get('start_id'))


def router_is_running(board_home=None, env=None):
    try:
        info = read_router_info(board_home, env=env)
    except BoardError:
        return False
    return is_router_live(info)


# ---- Guardrails & Target Resolution ----

def _get_transport(runtime, *, install_root=None, env=None, router_store=None, transport_for=None):
    if callable(transport_for):
        return transport_for(runtime)
    return get_transport(runtime, install_root=_resolve_install_root(install_root), env=env, router_store=router_store)


def resolve_target(entry, board_home, rstore, *, install_root=None, env=None, transport_for=None):
    """Resolve an addressed board entry to a target (runtime, session_id) or terminal reason."""
    meta = entry.get('metadata') or {}
    if meta.get('deliver') != 'auto':
        return {'action': 'skip', 'reason': 'passive_entry'}
    to_rt = meta.get('to_runtime')
    to_sid = meta.get('to_session')
    if not to_rt and not to_sid:
        return {'action': 'skip', 'reason': 'unaddressed'}
    if to_rt == entry['runtime'] and to_sid == entry['session_id']:
        return {'action': 'skip', 'reason': 'self_addressed'}
    if to_rt in ('dashboard', 'operator'):
        return {'action': 'skip', 'reason': 'non_agent_target'}
    receipts = rstore.entry_deliveries(entry['id'])
    if len(receipts) > 1:
        return {'action': 'skip', 'reason': 'conflicting_historical_receipts'}
    if receipts:
        receipt = receipts[0]
        if (receipt['state'] in RECLAIMABLE_STATES
                and (receipt['next_retry_at'] is None or receipt['next_retry_at'] <= time.time())):
            return {
                'action': 'deliver',
                'target_runtime': receipt['target_runtime'],
                'target_session_id': receipt['target_session_id'],
                'delivery_id': receipt['delivery_id'],
            }
        return {'action': 'skip', 'reason': 'existing_receipt'}
    if to_rt == 'muse':
        return {'action': 'pull_only', 'target_runtime': 'muse', 'target_session_id': to_sid or '*'}

    if to_rt and to_sid:
        return {'action': 'deliver', 'target_runtime': to_rt, 'target_session_id': to_sid}

    if to_sid and not to_rt:
        matches = {
            row['runtime'] for row in rstore.list_presence(project_root=entry['project_root'])
            if row['session_id'] == to_sid and (row['runtime'], row['session_id']) != (entry['runtime'], entry['session_id'])
        }
        matches.update(
            rt for rt, sid in rstore.matching_waiters(entry['project_root'], entry['sequence'], entry['kind'],
                                                    session_id=to_sid)
            if (rt, sid) != (entry['runtime'], entry['session_id'])
        )
        if len(matches) == 1:
            rt = next(iter(matches))
            if rt == 'muse':
                return {'action': 'pull_only', 'target_runtime': 'muse', 'target_session_id': to_sid}
            return {'action': 'deliver', 'target_runtime': rt, 'target_session_id': to_sid}
        if len(matches) > 1:
            return {'action': 'terminal', 'state': 'ambiguous_target', 'target_runtime': '*', 'target_session_id': to_sid,
                    'error': f'multiple runtimes match session_id {to_sid}'}
        return {'action': 'terminal', 'state': 'unreachable', 'target_runtime': '*', 'target_session_id': to_sid,
                'error': f'no registered runtime found for session_id {to_sid}'}

    # to_rt set without to_sid: require a unique live root session on entry['project_root'].
    # A matching lease is direct evidence of a live waiter, independent of
    # whether touch_caller registered native presence (e.g. --all-projects).
    candidates = [
        sid for rt, sid in rstore.matching_waiters(
            entry['project_root'], entry['sequence'], entry['kind'], runtime=to_rt,
        ) if (rt, sid) != (entry['runtime'], entry['session_id'])
    ]
    if to_rt in PUSH_RUNTIMES:
        try:
            transport = _get_transport(
                to_rt, install_root=install_root, env=env, router_store=rstore, transport_for=transport_for
            )
            discovered = transport.discover(project_root=entry['project_root']) or []
        except Exception as exc:
            if is_sandbox_error(exc) and not candidates:
                return {
                    'action': 'defer_sandbox',
                    'target_runtime': to_rt,
                    'target_session_id': '*',
                    'error': f'sandbox_blocked during discovery: {exc}',
                }
            discovered = []
        for item in discovered:
            sid = item.get('session_id')
            if not sid:
                continue
            if (to_rt, sid) == (entry['runtime'], entry['session_id']):
                continue
            if item.get('status') in ('unreachable', 'notLoaded'):
                continue
            candidates.append(sid)
    candidates = list(dict.fromkeys(candidates))
    if len(candidates) == 1:
        return {'action': 'deliver', 'target_runtime': to_rt, 'target_session_id': candidates[0]}
    if len(candidates) > 1:
        return {
            'action': 'terminal',
            'state': 'ambiguous_target',
            'target_runtime': to_rt,
            'target_session_id': '*',
            'error': f'multiple live {to_rt} sessions on project; pass --to-session',
        }
    return {
        'action': 'terminal',
        'state': 'unreachable',
        'target_runtime': to_rt,
        'target_session_id': '*',
        'error': f'no live {to_rt} session found on project',
    }


def _check_ping_pong(bstore, entry, target_rt, target_sid):
    """Return True if entry triggers 3-round-trip (6 alternating messages within 120s) ping-pong breaker."""
    meta = entry.get('metadata') or {}
    thread_root = meta.get('thread_root_id') or entry['id']
    thread = bstore.thread_entries(thread_root, limit=200)
    if not thread:
        return False
    pair = {(entry['runtime'], entry['session_id']), (target_rt, target_sid)}
    cutoff = float(entry['created_at']) - PING_PONG_WINDOW_SECONDS
    relevant = [
        item for item in thread
        if item['sequence'] <= entry['sequence']
        and float(item['created_at']) >= cutoff
        and (item['runtime'], item['session_id']) in pair
    ]
    if not relevant:
        return False
    # Count longest trailing strictly-alternating run ending at this entry.
    run = 1
    prev_actor = (relevant[-1]['runtime'], relevant[-1]['session_id'])
    for item in reversed(relevant[:-1]):
        actor = (item['runtime'], item['session_id'])
        if actor != prev_actor:
            run += 1
            prev_actor = actor
        else:
            break
    return run >= PING_PONG_MAX_MESSAGES


def _entry_spend_limit(entry):
    sl = (entry.get('metadata') or {}).get('spend_limit')
    if isinstance(sl, dict) and sl.get('unit') == 'tokens':
        mx = sl.get('max')
        if isinstance(mx, int) and not isinstance(mx, bool) and mx > 0:
            return mx
    return None


def _check_spend_limit(rstore, target_rt, target_sid, transport, limit_tokens, usage_cache):
    """Fail-closed spend limit check for a target session. Returns error string or None."""
    if limit_tokens is None:
        return None
    if 'base' not in usage_cache:
        pres = rstore.get_presence_private(target_rt, target_sid)
        baseline = (pres or {}).get('spend_baseline')
        base_tokens = baseline.get('tokens') if isinstance(baseline, dict) else None
        usage_cache['base'] = (
            base_tokens
            if isinstance(base_tokens, int) and not isinstance(base_tokens, bool) and base_tokens >= 0
            else None
        )
    if usage_cache['base'] is None:
        return 'spend limit configured but target spend_baseline is unavailable (fail-closed)'
    if 'live' not in usage_cache:
        try:
            live = transport.read_usage(target_sid)
        except Exception:
            live = None
        usage_cache['live'] = (
            live
            if isinstance(live, int) and not isinstance(live, bool) and live >= 0
            else None
        )
    if usage_cache['live'] is None:
        return 'spend limit configured but target live token counter is unreadable (fail-closed)'
    delta = usage_cache['live'] - usage_cache['base']
    if delta >= limit_tokens:
        return f'target token spend delta {delta} reached limit {limit_tokens}'
    return None


def _evaluate_guardrails(board_home, rstore, entries, target_rt, target_sid, transport, *,
                         max_project_tokens=None, env=None):
    """Evaluate per-entry and batch-level safety guards without cross-entry poisoning.

    Returns (per_entry_blocks, batch_block):
      - per_entry_blocks: dict mapping entry_id -> (state, error_msg, retry_at)
      - batch_block: (state, error_msg, retry_at) or None for remaining eligible entries.
    """
    primary = entries[-1]
    project_root = primary['project_root']
    per_entry_blocks = {}

    # 1. Active VETO check (fail closed if board.sqlite3 is unreadable) + per-entry hop & ping-pong checks.
    try:
        with BoardStore(board_home, read_only=True, env=env) as bstore:
            if bstore.conn is None:
                return {}, ('blocked_veto', 'board store missing during veto check', None)
            if bstore.active_vetoes(project=project_root):
                return {}, ('blocked_veto', f'active VETO on project {project_root}', None)
            for item in entries:
                imeta = item.get('metadata') or {}
                hop = int(imeta.get('hop_count', 0))
                max_hops = int(imeta.get('max_hops', 4))
                if hop > max_hops:
                    per_entry_blocks[item['id']] = (
                        'blocked_max_hops',
                        f'entry {item["id"]} hop_count {hop} exceeds max_hops {max_hops}',
                        None,
                    )
                    continue
                if _check_ping_pong(bstore, item, target_rt, target_sid):
                    per_entry_blocks[item['id']] = (
                        'blocked_ping_pong',
                        f'ping-pong circuit tripped ({PING_PONG_MAX_MESSAGES} alternating messages within '
                        f'{int(PING_PONG_WINDOW_SECONDS)}s)',
                        None,
                    )
    except (BoardError, sqlite3.Error, OSError) as exc:
        return {}, ('blocked_veto', f'board unreadable for veto/thread check: {exc}', None)

    # 2. Per-entry and router-level spend limits (evaluated individually so budgeted entries never poison unbudgeted ones).
    usage_cache = {}
    router_limit = (
        max_project_tokens
        if isinstance(max_project_tokens, int) and not isinstance(max_project_tokens, bool) and max_project_tokens > 0
        else None
    )
    for item in entries:
        if item['id'] in per_entry_blocks:
            continue
        ent_limit = _entry_spend_limit(item)
        eff = min(x for x in (ent_limit, router_limit) if x is not None) if (ent_limit is not None or router_limit is not None) else None
        spend_err = _check_spend_limit(rstore, target_rt, target_sid, transport, eff, usage_cache)
        if spend_err is not None:
            per_entry_blocks[item['id']] = ('blocked_spend_limit', spend_err, None)

    if len(per_entry_blocks) == len(entries):
        return per_entry_blocks, None

    # 3. Per-target circuit breaker.
    brk = rstore.breaker_status(target_rt, target_sid)
    if brk['open']:
        return per_entry_blocks, (
            'circuit_open',
            f'circuit breaker open after {brk["consecutive_failures"]} failures: {brk["last_error"]}',
            brk['open_until'],
        )

    return per_entry_blocks, None


def deliver_batch(board_home, rstore, entries, target_rt, target_sid, *, via='router',
                  existing_delivery_ids=None, max_project_tokens=None,
                  install_root=None, env=None, transport_for=None, queue_router=False):
    """Deliver one or more coalesced entries to (target_rt, target_sid) with exact-once claiming."""
    if not entries:
        return None
    with rstore.delivery_claim_scope() as claimed_rows:
        reused = dict(existing_delivery_ids or {})
        last_queued = None

        for item in entries:
            if (item.get('metadata') or {}).get('deliver') != 'auto':
                continue
            row, queue = rstore.claim_for_push(
                item, target_rt, target_sid, via=via,
                existing_delivery_id=reused.get(item['id']), queue_router=queue_router,
            )
            if queue:
                last_queued = dict(row, state='queued_for_waiter' if queue == 'wait' else 'queued_for_router', via=queue)
            elif row is not None:
                claimed_rows.append(row)

        if not claimed_rows:
            return last_queued or {'status': 'already_claimed', 'target_runtime': target_rt, 'target_session_id': target_sid}

        claimed_by_entry = {r['entry_id']: r for r in claimed_rows}
        active_entries = [e for e in entries if e['id'] in claimed_by_entry]

        def _finish_rows(rows_to_update, state, *, native_msg_id=None, last_error=None, next_retry_at=None, batch_ids=None):
            final = None
            c_ids = batch_ids if batch_ids is not None else [r['entry_id'] for r in rows_to_update]
            for row in rows_to_update:
                final = rstore.update_delivery(
                    row['delivery_id'],
                    state=state,
                    via=via,
                    native_msg_id=native_msg_id,
                    last_error=last_error,
                    next_retry_at=next_retry_at,
                    coalesced_entries=c_ids,
                    expected_states=('claimed',),
                )
            return final

        try:
            transport = _get_transport(
                target_rt, install_root=install_root, env=env, router_store=rstore, transport_for=transport_for
            )
        except Exception as exc:
            brk = rstore.breaker_record_failure(target_rt, target_sid, str(exc), threshold=BREAKER_THRESHOLD)
            state = 'circuit_open' if brk['open_until'] else 'pending_relay'
            return _finish_rows(claimed_rows, state, last_error=str(exc), next_retry_at=brk['open_until'] or (time.time() + 5.0))

        per_entry_blocks, batch_block = _evaluate_guardrails(
            board_home, rstore, active_entries, target_rt, target_sid, transport,
            max_project_tokens=max_project_tokens,
            env=env,
        )

        last_blocked = None
        for eid, (b_state, b_err, b_retry) in per_entry_blocks.items():
            row = claimed_by_entry[eid]
            last_blocked = rstore.update_delivery(
                row['delivery_id'],
                state=b_state,
                via=via,
                last_error=b_err,
                next_retry_at=b_retry,
                coalesced_entries=[eid],
                expected_states=('claimed',),
            )

        surviving_entries = [e for e in active_entries if e['id'] not in per_entry_blocks]
        surviving_rows = [claimed_by_entry[e['id']] for e in surviving_entries]
        if not surviving_entries:
            return last_blocked

        if batch_block is not None:
            b_state, b_err, b_retry = batch_block
            return _finish_rows(surviving_rows, b_state, last_error=b_err, next_retry_at=b_retry)

        primary_entry = surviving_entries[-1]
        event_id = str(uuid.uuid4())
        envelope = render_peer_envelope(surviving_entries, event_id, primary_entry['project_root'])

        def rate_limited(target_count, project_count):
            scope, count, limit = (
                ('target', target_count, TARGET_RATE_LIMIT) if target_count >= TARGET_RATE_LIMIT
                else ('project', project_count, PROJECT_RATE_LIMIT)
            )
            return _finish_rows(
                surviving_rows, 'rate_limited',
                last_error=f'{scope} rate limit reached ({count}/{limit} in {int(RATE_WINDOW_SECONDS)}s)',
                next_retry_at=time.time() + 10.0,
            )

        # Avoid recording ledger events for already-blocked work. The definitive
        # capacity check is still a shared atomic reservation immediately before
        # transport invocation, even if the ledger write took time.
        target_count, project_count = rstore.recent_push_counts(
            primary_entry['project_root'], target_rt, target_sid, window_seconds=RATE_WINDOW_SECONDS
        )
        if target_count >= TARGET_RATE_LIMIT or project_count >= PROJECT_RATE_LIMIT:
            return rate_limited(target_count, project_count)

        try:
            record_board_ledger(
                event_id, target_sid, board_home, primary_entry['id'],
                install_root=install_root, env=env,
            )
        except Exception as exc:
            return _finish_rows(surviving_rows, 'failed', last_error=f'ledger error: {exc}')

        # Reserve one actual attempt for this coalesced batch, shared across every
        # sender. The same transaction persists the UUID for crash reconciliation.
        reserved, target_count, project_count = rstore.reserve_submission(
            [row['delivery_id'] for row in surviving_rows], event_id,
            primary_entry['project_root'], target_rt, target_sid,
            target_limit=TARGET_RATE_LIMIT, project_limit=PROJECT_RATE_LIMIT,
            window_seconds=RATE_WINDOW_SECONDS,
        )
        if not reserved:
            return rate_limited(target_count, project_count)

        try:
            res = transport.send(target_sid, event_id, envelope, allow_busy=True)
        except TransportError as exc:
            if exc.uncertain:
                return _finish_rows(surviving_rows, 'uncertain', native_msg_id=event_id, last_error=str(exc))
            if exc.deferred == 'waiting':
                return _finish_rows(surviving_rows, 'pending_relay', last_error=f'waiting: {exc}', next_retry_at=time.time() + 5.0)
            if exc.sandbox_blocked:
                return _finish_rows(surviving_rows, 'pending_relay', last_error=f'sandbox_blocked: {exc}', next_retry_at=time.time() + 2.0)
            brk = rstore.breaker_record_failure(target_rt, target_sid, str(exc), threshold=BREAKER_THRESHOLD)
            state = 'circuit_open' if brk['open_until'] else 'pending_relay'
            return _finish_rows(surviving_rows, state, last_error=str(exc), next_retry_at=brk['open_until'] or (time.time() + 5.0))
        except Exception as exc:
            # Unlike a transport's explicit known-unsent refusal, an unexpected
            # exception after invoking send is an unknown submission outcome.
            if not is_sandbox_error(exc):
                rstore.breaker_record_failure(target_rt, target_sid, str(exc), threshold=BREAKER_THRESHOLD)
            return _finish_rows(surviving_rows, 'uncertain', native_msg_id=event_id, last_error=str(exc))
        except BaseException:
            _finish_rows(surviving_rows, 'uncertain', native_msg_id=event_id,
                         last_error='interrupted during submission; reconcile before retry')
            raise

        status = (res or {}).get('status') or 'uncertain'
        native_id = (res or {}).get('native_msg_id') or event_id
        if status == 'delivered':
            rstore.breaker_reset(target_rt, target_sid)
            return _finish_rows(surviving_rows, 'delivered', native_msg_id=native_id, last_error=None)
        return _finish_rows(
            surviving_rows,
            'uncertain',
            native_msg_id=native_id,
            last_error='unacknowledged delivery; reconcile before concluding',
        )


def deliver_entry_inline(board_home, entry, *, ensure_router=False, max_project_tokens=None,
                         install_root=None, env=None, transport_for=None, entry_path=None):
    """Best-effort inline peer delivery triggered by board write commands.

    Yields to active wait leases or a running board router daemon before probing transports;
    never fails the committed board entry if the target is offline, waiting, or blocked by a sandbox.
    """
    meta = entry.get('metadata') or {}
    if meta.get('deliver') != 'auto' or (not meta.get('to_runtime') and not meta.get('to_session')):
        return None
    root = Path(board_home or default_board_home(env)).expanduser().absolute()
    if ensure_router and not router_is_running(root, env=env):
        try:
            start_router(
                root, max_project_tokens=max_project_tokens,
                entry_path=entry_path, env=env,
            )
        except Exception as exc:
            if not is_sandbox_error(exc):
                pass

    to_rt = meta.get('to_runtime')
    to_sid = meta.get('to_session')
    if to_rt == entry['runtime'] and to_sid == entry['session_id']:
        return None
    if to_rt in ('dashboard', 'operator'):
        return None

    # Leave undiscovered targets to the daemon without probing inaccessible
    # native transports. Known explicit targets are queued durably below.
    if to_rt != 'muse' and not (to_rt and to_sid) and router_is_running(root, env=env):
        return {
            'state': 'queued_for_router',
            'via': 'router',
            'target_runtime': to_rt,
            'target_session_id': to_sid,
        }

    with RouterStore(root, read_only=False, env=env) as rstore:
        resolved = resolve_target(
            entry, root, rstore,
            install_root=install_root, env=env, transport_for=transport_for,
        )
        action = resolved['action']
        if action == 'skip':
            return None
        if action == 'pull_only':
            row = rstore.claim_delivery(
                entry['id'], entry['sequence'], entry['project_root'],
                entry['runtime'], entry['session_id'],
                resolved['target_runtime'], resolved['target_session_id'],
                via='inline', state='pull_only',
            )
            return row or {'state': 'pull_only', 'target_runtime': resolved['target_runtime']}
        if action == 'defer_sandbox':
            return {
                'state': 'pending_relay',
                'via': 'inline',
                'target_runtime': resolved['target_runtime'],
                'target_session_id': resolved['target_session_id'],
                'last_error': resolved.get('error'),
            }
        if action == 'terminal':
            row = rstore.claim_delivery(
                entry['id'], entry['sequence'], entry['project_root'],
                entry['runtime'], entry['session_id'],
                resolved['target_runtime'], resolved['target_session_id'],
                via='inline', state=resolved['state'],
            )
            if row:
                row = rstore.update_delivery(row['delivery_id'], last_error=resolved.get('error'))
            return row

        target_rt = resolved['target_runtime']
        target_sid = resolved['target_session_id']
        reused = {entry['id']: resolved['delivery_id']} if resolved.get('delivery_id') else None
        return deliver_batch(
            root, rstore, [entry], target_rt, target_sid,
            via='inline',
            existing_delivery_ids=reused,
            max_project_tokens=max_project_tokens,
            install_root=install_root,
            env=env,
            transport_for=transport_for,
            queue_router=router_is_running(root, env=env),
        )


def reconcile_uncertain(board_home, rstore, *, unresolved_grace_seconds=DEFAULT_UNRESOLVED_GRACE_SECONDS,
                        install_root=None, env=None, transport_for=None):
    """Reconcile uncertain deliveries via NativeTransport.reconcile(); never blindly resend."""
    results = []
    uncertain_rows = rstore.list_deliveries(states=['uncertain'], limit=100)
    now = time.time()
    cache = {}
    for row in uncertain_rows:
        target_rt = row['target_runtime']
        target_sid = row['target_session_id']
        event_id = row.get('submission_id') or row.get('native_msg_id')
        if not event_id or target_rt not in PUSH_RUNTIMES:
            continue
        cache_key = (target_rt, target_sid, event_id)
        if cache_key not in cache:
            try:
                transport = _get_transport(
                    target_rt, install_root=install_root, env=env, router_store=rstore, transport_for=transport_for
                )
                cache[cache_key] = transport.reconcile(target_sid, event_id)
            except Exception:
                cache[cache_key] = None
        rec = cache[cache_key]
        if rec is None:
            continue
        status = (rec or {}).get('status')
        if status == 'delivered':
            updated = rstore.update_delivery(
                row['delivery_id'], state='delivered', last_error=None, expected_states=('uncertain',),
                native_msg_id=rec.get('native_msg_id') or rec.get('native_submission_id') or row.get('native_msg_id') or event_id,
            )
            if updated is not None:
                results.append(updated)
        elif status == 'absent' and (now - float(row['updated_at'])) >= float(unresolved_grace_seconds):
            updated = rstore.update_delivery(
                row['delivery_id'],
                state='unresolved',
                last_error='absent on reconcile; never blindly resent',
                expected_states=('uncertain',),
            )
            if updated is not None:
                results.append(updated)
    return results


def run_router_once(board_home=None, *, max_project_tokens=None,
                    unresolved_grace_seconds=DEFAULT_UNRESOLVED_GRACE_SECONDS,
                    install_root=None, env=None, transport_for=None):
    """Single deterministic router pass: reconcile uncertain, process new entries (coalesced), and retry due."""
    root = Path(board_home or default_board_home(env)).expanduser().absolute()
    summary = {'processed_entries': 0, 'deliveries': [], 'reconciled': [], 'recovered': [], 'last_sequence': 0}

    with RouterStore(root, read_only=False, env=env) as rstore:
        summary['recovered'] = rstore.recover_abandoned_claims()
        summary['reconciled'] = reconcile_uncertain(
            root, rstore,
            unresolved_grace_seconds=unresolved_grace_seconds,
            install_root=install_root, env=env, transport_for=transport_for,
        )

        cursor = rstore.get_cursor()
        new_entries = []
        if (root / 'board.sqlite3').exists():
            with BoardStore(root, read_only=True, env=env) as bstore:
                if bstore.conn is not None:
                    while True:
                        cur = bstore.conn.execute(
                            'SELECT * FROM entries WHERE sequence>? ORDER BY sequence ASC LIMIT 200',
                            (int(cursor),),
                        )
                        try:
                            rows = cur.fetchall()
                        finally:
                            cur.close()
                        if not rows:
                            break
                        page = [BoardStore._row_to_dict(r) for r in rows]
                        new_entries.extend(page)
                        cursor = max(cursor, page[-1]['sequence'])
                        if len(page) < 200:
                            break
        summary['last_sequence'] = cursor
        summary['processed_entries'] = len(new_entries)

        # Group new addressed entries per (project_root, target_runtime, target_session_id) for coalescing.
        grouped = {}
        group_reuse = {}
        group_order = []
        safe_cursor = rstore.get_cursor()
        sandbox_halted = False
        for entry in new_entries:
            resolved = resolve_target(
                entry, root, rstore,
                install_root=install_root, env=env, transport_for=transport_for,
            )
            action = resolved['action']
            if action == 'skip':
                if not sandbox_halted:
                    safe_cursor = max(safe_cursor, entry['sequence'])
                continue
            if action == 'pull_only':
                row = rstore.claim_delivery(
                    entry['id'], entry['sequence'], entry['project_root'],
                    entry['runtime'], entry['session_id'],
                    resolved['target_runtime'], resolved['target_session_id'],
                    via='router', state='pull_only',
                )
                if row:
                    summary['deliveries'].append(row)
                if not sandbox_halted:
                    safe_cursor = max(safe_cursor, entry['sequence'])
                continue
            if action == 'defer_sandbox':
                sandbox_halted = True
                continue
            if action == 'terminal':
                row = rstore.claim_delivery(
                    entry['id'], entry['sequence'], entry['project_root'],
                    entry['runtime'], entry['session_id'],
                    resolved['target_runtime'], resolved['target_session_id'],
                    via='router', state=resolved['state'],
                )
                if row:
                    row = rstore.update_delivery(row['delivery_id'], last_error=resolved.get('error'))
                    summary['deliveries'].append(row)
                if not sandbox_halted:
                    safe_cursor = max(safe_cursor, entry['sequence'])
                continue
            target_rt = resolved['target_runtime']
            target_sid = resolved['target_session_id']
            key = (entry['project_root'], target_rt, target_sid)
            if key not in grouped:
                grouped[key] = []
                group_reuse[key] = {}
                group_order.append(key)
            grouped[key].append(entry)
            if resolved.get('delivery_id'):
                group_reuse[key][entry['id']] = resolved['delivery_id']
            if not sandbox_halted:
                safe_cursor = max(safe_cursor, entry['sequence'])

        for key in group_order:
            _proj, target_rt, target_sid = key
            res = deliver_batch(
                root, rstore, grouped[key], target_rt, target_sid,
                via='router',
                existing_delivery_ids=group_reuse[key],
                max_project_tokens=max_project_tokens,
                install_root=install_root,
                env=env,
                transport_for=transport_for,
            )
            if res:
                summary['deliveries'].append(res)

        # Advance cursor only AFTER every fetched entry has been claimed or recorded.
        if safe_cursor > rstore.get_cursor():
            rstore.set_cursor(safe_cursor)
        summary['last_sequence'] = safe_cursor

        # Process due retries (coalesced per target).
        due = rstore.list_due_retries(now=time.time(), limit=100)
        if due and (root / 'board.sqlite3').exists():
            retry_groups = {}
            retry_ids = {}
            with BoardStore(root, read_only=True, env=env) as bstore:
                for drow in due:
                    ent = bstore.entry_by_id(drow['entry_id'])
                    if ent is None or (ent.get('metadata') or {}).get('deliver') != 'auto':
                        if ent is not None and drow['via'] == 'wait':
                            # A failed zero-byte manual read remains available
                            # for a future waiter without authorizing a push.
                            continue
                        rstore.update_delivery(
                            drow['delivery_id'], state='unresolved',
                            last_error='entry missing or passive; automatic submission refused',
                            expected_states=RECLAIMABLE_STATES,
                        )
                        continue
                    if rstore.has_live_wait_lease(
                        drow['target_runtime'], drow['target_session_id'], project_root=drow['project_root'],
                        sequence=ent['sequence'], kind=ent['kind'],
                    ):
                        continue
                    key = (drow['project_root'], drow['target_runtime'], drow['target_session_id'])
                    retry_groups.setdefault(key, []).append(ent)
                    retry_ids.setdefault(key, {})[ent['id']] = drow['delivery_id']
            for (proj, target_rt, target_sid), ents in retry_groups.items():
                ents.sort(key=lambda e: e['sequence'])
                res = deliver_batch(
                    root, rstore, ents, target_rt, target_sid,
                    via='router',
                    existing_delivery_ids=retry_ids[(proj, target_rt, target_sid)],
                    max_project_tokens=max_project_tokens,
                    install_root=install_root,
                    env=env,
                    transport_for=transport_for,
                )
                if res:
                    summary['deliveries'].append(res)

    return summary


# ---- Daemon Lifecycle ----

def status_router(board_home=None, *, env=None):
    home = _assert_no_symlinks(board_home or default_board_home(env))
    info = read_router_info(home, env=env)
    if info is None:
        return {
            'running': False,
            'stale': False,
            'board_home': str(home),
            'router_json': str(home / 'router.json'),
        }
    if is_router_live(info):
        return {
            'running': True,
            'stale': False,
            'pid': info['pid'],
            'started_at': info.get('started_at'),
            'max_project_tokens': info.get('max_project_tokens'),
            'board_home': str(home),
            'router_json': str(home / 'router.json'),
        }
    return {
        'running': False,
        'stale': True,
        'pid': info.get('pid'),
        'board_home': str(home),
        'router_json': str(home / 'router.json'),
    }


def stop_router(board_home=None, *, timeout=5.0, env=None):
    home = _assert_no_symlinks(board_home or default_board_home(env))
    if not home.exists() and not (home / 'router.json').exists():
        return {'stopped': False, 'already_stopped': True, 'stale_cleaned': False}
    with _router_lock(home):
        info = read_router_info(home, env=env)
        info_path = home / 'router.json'
        if info is None:
            return {'stopped': False, 'already_stopped': True, 'stale_cleaned': False}
        if not is_router_live(info):
            info_path.unlink(missing_ok=True)
            return {'stopped': False, 'already_stopped': True, 'stale_cleaned': True}
        pid = info['pid']
        expected_start = info.get('start_id')
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            current = read_router_info(home, env=env)
            if current and current.get('pid') == pid and current.get('start_id') == expected_start:
                info_path.unlink(missing_ok=True)
            return {'stopped': True, 'pid': pid, 'already_stopped': False}

    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        if not is_router_live(info):
            with _router_lock(home):
                current = read_router_info(home, env=env)
                if current and current.get('pid') == pid and current.get('start_id') == expected_start:
                    info_path.unlink(missing_ok=True)
            return {'stopped': True, 'pid': pid, 'already_stopped': False}
        time.sleep(0.05)
    raise BoardError(f'board router process {pid} did not exit within {timeout}s')


def _serve_router_foreground(board_home=None, *, max_project_tokens=None, ready_fd=None,
                             install_root=None, env=None, transport_for=None):
    home = _ensure_private_dir(board_home or default_board_home(env))
    pid = os.getpid()
    start_id = proc_start_id(pid)
    watcher = None
    try:
        with _router_lock(home):
            existing = read_router_info(home, env=env)
            if is_router_live(existing):
                raise BoardError(f'board router is already running (pid {existing["pid"]})')
            if existing is not None:
                (home / 'router.json').unlink(missing_ok=True)
            watcher = BoardCursorWatcher(board_home=home, env=env, ensure_dir=True)
            # Ensure router.sqlite3 exists before signaling readiness.
            with RouterStore(home, read_only=False, env=env):
                pass
            info = {
                'pid': pid,
                'start_id': start_id,
                'started_at': time.time(),
                'max_project_tokens': max_project_tokens,
                'backend': watcher.backend,
            }
            _write_router_info(home, info)
    except Exception as exc:
        if watcher is not None:
            watcher.close()
        if ready_fd is not None:
            try:
                with os.fdopen(ready_fd, 'w', encoding='utf-8') as pipe:
                    pipe.write(json.dumps({'ok': False, 'error': str(exc)}) + '\n')
                    pipe.flush()
            except OSError:
                pass
            return 1
        raise

    ready_payload = {
        'ok': True,
        'pid': pid,
        'board_home': str(home),
        'backend': watcher.backend,
        'max_project_tokens': max_project_tokens,
    }
    if ready_fd is not None:
        with os.fdopen(ready_fd, 'w', encoding='utf-8') as pipe:
            pipe.write(json.dumps(ready_payload) + '\n')
            pipe.flush()

    class _RouterStop(BaseException):
        pass

    stop_flag = {'stop': False, 'in_wait': False}

    def _on_signal(_signum, _frame):
        stop_flag['stop'] = True
        if stop_flag['in_wait']:
            raise _RouterStop()

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    try:
        while not stop_flag['stop']:
            try:
                run_router_once(
                    home,
                    max_project_tokens=max_project_tokens,
                    install_root=install_root,
                    env=env,
                    transport_for=transport_for,
                )
            except Exception:
                pass
            if stop_flag['stop']:
                break
            wait_timeout = 5.0
            try:
                stop_flag['in_wait'] = True
                changed = watcher.wait_for_change(timeout=wait_timeout)
                if changed and not stop_flag['stop']:
                    # 250ms burst coalescing window before draining newly arrived entries.
                    burst_deadline = time.monotonic() + BURST_COALESCE_WINDOW_SECONDS
                    while not stop_flag['stop']:
                        rem = burst_deadline - time.monotonic()
                        if rem <= 0:
                            break
                        watcher.wait_for_change(timeout=rem)
            except _RouterStop:
                break
            except OSError:
                if not stop_flag['stop']:
                    time.sleep(0.25)
            finally:
                stop_flag['in_wait'] = False
    finally:
        watcher.close()
        try:
            with _router_lock(home):
                current = read_router_info(home, env=env)
                if current and current.get('pid') == pid and current.get('start_id') == start_id:
                    (home / 'router.json').unlink(missing_ok=True)
        except Exception:
            pass
    return 0


def start_router(board_home=None, *, max_project_tokens=None, foreground=False,
                 ready_fd=None, entry_path=None, install_root=None, env=None, transport_for=None):
    if max_project_tokens is not None:
        if isinstance(max_project_tokens, bool) or not isinstance(max_project_tokens, int) or max_project_tokens <= 0:
            raise BoardError('--max-project-tokens must be a positive integer')
    home = _assert_no_symlinks(board_home or default_board_home(env))
    if foreground:
        code = _serve_router_foreground(
            home,
            max_project_tokens=max_project_tokens,
            ready_fd=ready_fd,
            install_root=install_root,
            env=env,
            transport_for=transport_for,
        )
        return {'ok': code == 0, 'exit_code': code}

    existing = read_router_info(home, env=env)
    if is_router_live(existing):
        raise BoardError(f'board router is already running (pid {existing["pid"]})')

    r_fd, w_fd = os.pipe()
    entry = _resolve_entry_path(entry_path)
    argv = [sys.executable, '-B', entry, '--board-home', str(home), 'router', 'start', '--foreground', '--ready-fd', str(w_fd)]
    if max_project_tokens is not None:
        argv += ['--max-project-tokens', str(max_project_tokens)]

    child_env = dict(os.environ if env is None else env)
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            pass_fds=(w_fd,),
            env=child_env,
        )
    except Exception:
        os.close(r_fd)
        os.close(w_fd)
        raise
    os.close(w_fd)

    ready_line = ''
    try:
        readable, _, _ = select.select([r_fd], [], [], 10.0)
        if readable:
            chunks = []
            while True:
                data = os.read(r_fd, 4096)
                if not data:
                    break
                chunks.append(data)
                if b'\n' in data:
                    break
            raw = b''.join(chunks).decode('utf-8', errors='replace')
            ready_line = raw.splitlines()[0] if raw.splitlines() else ''
    finally:
        os.close(r_fd)

    if not ready_line:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
        raise BoardError('board router failed to start: no readiness handshake')

    info = json.loads(ready_line)
    if not info.get('ok'):
        raise BoardError(info.get('error') or 'board router failed to start')
    return info
