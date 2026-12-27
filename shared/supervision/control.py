import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import time
from urllib.parse import quote
import uuid

try:
    from .store import CURRENT_CONTRACTS, LEGACY, StoreError, identity, number, text
    from . import authority, observe
except ImportError:
    from store import CURRENT_CONTRACTS, LEGACY, StoreError, identity, number, text
    import authority
    import observe


def _resolve_transport(transport, runtime):
    return transport(runtime) if callable(transport) else transport


def _canonical_project_fallback(project_path):
    resolved = Path(project_path).expanduser().resolve()
    if not resolved.exists():
        return str(resolved)
    try:
        top = subprocess.run(['git', '-C', str(resolved), 'rev-parse', '--show-toplevel'], capture_output=True, text=True, timeout=10)
        if top.returncode != 0:
            return str(resolved)
        toplevel = str(Path(top.stdout.strip()).resolve())
        dirs = subprocess.run(
            ['git', '-C', str(resolved), 'rev-parse', '--path-format=absolute', '--absolute-git-dir', '--git-common-dir'],
            capture_output=True, text=True, timeout=10,
        )
        lines = dirs.stdout.splitlines() if dirs.returncode == 0 else []
        if len(lines) == 2:
            git_dir, common_dir = Path(lines[0]), Path(lines[1])
            if git_dir != common_dir and common_dir.name == '.git':
                return str(common_dir.parent.resolve())
        return toplevel
    except (OSError, subprocess.SubprocessError):
        return str(resolved)


def _load_board_store_module():
    candidates = []
    kit_home = os.environ.get('PA2S_HOME') or os.environ.get('MRCALL_KIT_HOME')
    if kit_home:
        candidates.append(Path(kit_home) / 'board_app/store.py')
    here = Path(__file__).resolve()
    candidates.append(here.parents[1] / 'board/store.py')
    candidates.append(here.parents[1] / 'board_app/store.py')
    for candidate in candidates:
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location('mrcall_board_store', candidate)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module
    return None


def _private_board_path(path, directory=False):
    try:
        info = path.lstat()
    except OSError as error:
        raise StoreError(f'unreadable board path {path}: {error}') from None
    wanted = stat.S_ISDIR if directory else stat.S_ISREG
    if not wanted(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise StoreError(f'unsafe board ownership, type or permissions: {path}')
    if not directory and info.st_nlink != 1:
        raise StoreError(f'hard-linked board file refused: {path}')


def _board_active_vetoes(project_path):
    """Read-only gate for supervision interventions: return active board vetoes or fail closed on unreadable board."""
    explicit_home = os.environ.get('PA2S_BOARD_HOME') or os.environ.get('MRCALL_KIT_BOARD_HOME')
    if explicit_home:
        base = Path(explicit_home).expanduser().absolute()
    else:
        xdg = os.environ.get('XDG_STATE_HOME')
        state_base = Path(xdg).expanduser().absolute() if xdg else (Path.home() / '.local/state').absolute()
        base = state_base / 'pa2s/board'
    db_path = base / 'board.sqlite3'
    module = _load_board_store_module()
    if module is None:
        for part in [base, *base.parents]:
            if part.is_symlink():
                raise StoreError('board store symlink refused during veto check, so nothing was sent')
        if db_path.is_symlink():
            raise StoreError('board store symlink refused during veto check, so nothing was sent')
        if not db_path.exists():
            return []
        _private_board_path(base, directory=True)
        for suffix in ('', '-wal', '-shm', '-journal'):
            candidate = Path(str(db_path) + suffix)
            if candidate.exists() or candidate.is_symlink():
                _private_board_path(candidate)
        canonical = _canonical_project_fallback(project_path)
        conn = None
        try:
            wal_present = Path(str(db_path) + '-wal').exists()
            mode = 'mode=ro' if wal_present else 'mode=ro&immutable=1'
            conn = sqlite3.connect(f'file:{quote(str(db_path))}?{mode}', uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            if version != 1:
                raise StoreError(f'unsupported board schema {version}')
            rows = conn.execute(
                "SELECT e.id, e.body FROM entries e WHERE e.kind='veto' AND e.project_root=? "
                "AND NOT EXISTS (SELECT 1 FROM entries l WHERE l.kind='lift' AND l.ref_id=e.id) ORDER BY e.sequence",
                (canonical,),
            ).fetchall()
            return [dict(r) for r in rows]
        except StoreError:
            raise
        except Exception as error:
            raise StoreError('board store unreadable during veto check, so nothing was sent: ' + str(error)) from None
        finally:
            if conn is not None:
                conn.close()
    try:
        canonical = module.canonical_project(project_path)
        return module.active_vetoes(board_home=base, project_root=canonical)
    except (module.BoardError, sqlite3.Error, OSError) as error:
        raise StoreError('board store unreadable during veto check, so nothing was sent: ' + str(error)) from None


def check_board_veto(task):
    """Fail closed if task links a project whose shared local board holds an active VETO or is unreadable."""
    board_project = task.get('board_project') or (task.get('harness') or {}).get('repo')
    if board_project:
        vetoes = _board_active_vetoes(board_project)
        if vetoes:
            ids = ', '.join(v['id'] for v in vetoes)
            raise StoreError(f'shared board holds active veto ({ids}) on project {board_project}, so nothing was sent until lifted')


def current_execution(store, data):
    execution_id = text(data.get('execution_id'), 'execution_id')
    generation = number(data.get('generation'), 'generation')
    row = store.conn.execute('SELECT * FROM executions WHERE id=?', (execution_id,)).fetchone()
    if row is None:
        raise StoreError('unknown execution')
    task = store.task(row['task_id'])
    binding = store.binding(row['supervisor_id'])
    if (binding['status'] != 'active' or task['status'] != 'active' or
            row['generation'] != generation or task['generation'] != generation or
            row['binding_generation'] != binding['generation'] or
            row['status'] not in ('running', 'delivered', 'unhealthy')):
        raise StoreError('stale or inactive execution authority')
    return row, task, binding


def session_read(store, transport, data):
    target = identity(data.get('session_id'), 'session_id')
    direction = data.get('sort_direction', 'desc')
    if direction not in ('asc', 'desc'):
        raise StoreError('sort_direction must be asc or desc')
    with store.transaction():
        _, task, binding = current_execution(store, data)
        deadline = time.monotonic() + min(30, task['limits']['transport_timeout_seconds'])
        by_sid = binding.get('participant_runtimes', {})
        if target in by_sid:
            runtimes_to_try = [by_sid[target]]
        else:
            runtimes_to_try = list(dict.fromkeys([by_sid.get(tid, binding['runtime']) for tid in task['target_ids']] or [binding['runtime']]))
        last_error = None
        for rt in runtimes_to_try:
            rt_transport = _resolve_transport(transport, rt)
            selected = target
            seen = set()
            matched = True
            while selected not in task['target_ids']:
                if selected in seen:
                    raise StoreError('native parent ancestry contains a cycle')
                seen.add(selected)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise StoreError('native parent ancestry deadline exceeded; membership unverified')
                if hasattr(rt_transport, 'timeout'):
                    rt_transport.timeout = remaining
                try:
                    metadata = rt_transport.metadata(selected)
                except Exception as error:
                    last_error = error
                    matched = False
                    break
                if metadata.get('id') != selected:
                    if len(runtimes_to_try) > 1:
                        matched = False
                        break
                    raise StoreError('native ancestry identity mismatch')
                selected = metadata.get('parentThreadId')
                if not selected:
                    matched = False
                    break
                selected = identity(selected, 'parentThreadId')
            if not matched:
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StoreError('session read deadline exceeded')
            if hasattr(rt_transport, 'timeout'):
                rt_transport.timeout = remaining
            result = rt_transport.read(target, cursor=data.get('cursor'), sort_direction=direction)
            return {'authorized_root': selected, **result}
        if last_error and len(runtimes_to_try) == 1:
            raise last_error
        raise StoreError('session is outside the task target ancestry')


def intervention_result(store, event_id):
    row = store.conn.execute("SELECT details FROM audit WHERE action='intervention-result' AND entity_id=? ORDER BY sequence DESC LIMIT 1", (event_id,)).fetchone()
    return json.loads(row['details']) if row else None


def intervention_status(store, event_id):
    event_id = identity(event_id, 'event_id')
    rows = store.conn.execute("SELECT sequence,at,action,details FROM audit WHERE entity_id=? AND action IN ('intervention-intent','intervention-message','intervention-result') ORDER BY sequence", (event_id,)).fetchall()
    if not rows:
        raise StoreError('unknown intervention event')
    history = [dict(row) | {'details': json.loads(row['details'])} for row in rows]
    result = intervention_result(store, event_id) or {'status': 'uncertain', 'reconciled': False, 'action_completed': False}
    delivery = None if store.legacy else store.delivery(event_id)
    if delivery:
        # The receipt Python keeps: queued until the message is found in the target's history, then consumed.
        result = result | {'receipt': {key: delivery[key] for key in ('state', 'sent_at', 'latest_at', 'consumed_at', 'turn_id')}}
    return {'event_id': event_id, 'intent': history[0]['details'], 'result': result, 'history': history, 'read_only': True}


def admit(store, transport, row, task, binding, target):
    """Whether a new message may go to this target now, judged from a fresh observation of it."""
    if task['mode'] == 'observation':
        raise StoreError('an observation task reads and reports: intervene is refused')
    check_board_veto(task)
    rt = binding.get('participant_runtimes', {}).get(target, binding['runtime'])
    seen = observe.refresh(
        store,
        lambda b: _resolve_transport(transport, b.get('runtime', rt)),
        [target],
        time.time(),
        key_by_runtime=True,
    )
    fresh = seen.get((rt, target)) or seen.get(target) or {}
    snapshot = fresh.get('snapshot') or {}
    if fresh.get('failed') or 'queue' in snapshot.get('unknown', []) or snapshot.get('queue') is None:
        raise StoreError('the native queue of the target could not be read, so nothing was sent: retry when the session is readable')
    if snapshot['queue']:
        raise StoreError("the target's native queue already holds a message, so nothing was sent: wait until it is consumed (status shows "
                         'each delivery) before sending another')
    if fresh['state'] in ('waiting', 'unreachable', 'unknown'):
        raise StoreError(f"the target is {fresh['state']}, so a message cannot reach it now and nothing was sent: close the assessment "
                         'for it with a wait, a park or a conclusion')
    triggers = json.loads(row['triggers'] or '[]')
    if fresh['state'] == 'working' and triggers and all(trigger['kind'] == 'heartbeat' for trigger in triggers):
        raise StoreError('long active work receives no message because time passed: this assessment was raised by the heartbeat alone '
                         'and the target is working, so nothing was sent')


def intervene(store, transport, data, reconcile_again=False):
    event_id = identity(data.get('event_id'), 'event_id')
    target = identity(data.get('session_id'), 'session_id')
    instruction = text(data.get('instruction'), 'instruction')
    reason = text(data.get('reason'), 'reason')
    intent = {'execution_id': data.get('execution_id'), 'generation': data.get('generation'),
              'session_id': target, 'instruction': instruction, 'reason': reason}
    with store.transaction():
        row, task, binding = current_execution(store, data)
        if target not in task['target_ids'] or target not in binding['target_ids']:
            raise StoreError('intervention target is outside exact task targets; workers are read-only')
        prior = store.conn.execute("SELECT details FROM audit WHERE action='intervention-intent' AND entity_id=?", (event_id,)).fetchone()
        if prior and json.loads(prior['details']) != intent:
            raise StoreError('event identity already belongs to a different intervention')
    current = task.get('contract') in CURRENT_CONTRACTS
    target_rt = binding.get('participant_runtimes', {}).get(target, binding['runtime'])
    target_transport = _resolve_transport(transport, target_rt)
    message = instruction
    if not current and not prior:
        # A root of the earlier schema has no ledger and no queue rule: nothing new is sent from it.
        raise StoreError(LEGACY)
    if current and not prior:
        # Refusals come before the intent is recorded: a refused send leaves nothing to reconcile.
        admit(store, transport, row, task, binding, target)
        message = authority.render(task, 'THE SUPERVISOR', instruction, store.registry_message, store.spend(task),
                                   'AI_KIT_SUPERVISION_MESSAGE ' + json.dumps({'event_id': event_id, 'task_id': task['id']}))
        try:
            store.ledger().record(event_id, target, 'intervention', str(store.root), task['id'])
        except Exception as error:
            raise StoreError('the account ledger could not record the message, so it was not sent: ' + str(error)) from None
    with store.transaction():
        _, task, _ = current_execution(store, data)
        if not prior and not store.conn.execute("SELECT 1 FROM audit WHERE action='intervention-intent' AND entity_id=?", (event_id,)).fetchone():
            store.audit('intervention-intent', event_id, intent, 'supervisor')
        result = intervention_result(store, event_id)
        if result and (result['status'] != 'uncertain' or (result.get('reconciled') and not reconcile_again)):
            return result | {'replayed': True}
        if hasattr(target_transport, 'timeout'):
            target_transport.timeout = min(30, task['limits']['transport_timeout_seconds'])
        reconcile = bool(prior or result)
        try:
            if reconcile:
                delivery = target_transport.reconcile(target, event_id)
                status = 'delivered' if delivery.get('status') == 'delivered' else 'uncertain'
            else:
                store.audit('intervention-message', event_id, {'text': message}, 'supervisor')
                delivery = target_transport.send(target, event_id, message, allow_busy=True)
                status = delivery.get('status', 'uncertain')
                if status not in ('delivered', 'not-delivered'):
                    status = 'uncertain'
        except Exception as error:
            delivery = {'error': str(error)}
            status = 'uncertain' if reconcile or getattr(error, 'uncertain', True) else 'not-delivered'
        result = {'event_id': event_id, 'session_id': target, 'status': status,
                  'delivery': delivery, 'reconciled': reconcile,
                  'action_completed': False, 'task_state_changed': False}
        store.audit('intervention-result', event_id, result, 'supervisor')
        if current:
            state = {'delivered': 'queued', 'not-delivered': 'not-delivered'}.get(status, 'uncertain')
            if not reconcile:
                store.delivery_add(event_id, target, 'intervention', task['id'], data['execution_id'], message, state,
                                   task['limits']['delivery_latest_seconds'], delivery)
            elif status == 'delivered':
                store.conn.execute("UPDATE deliveries SET state='queued' WHERE client_id=? AND state='uncertain'", (event_id,))
            result['receipt'] = (store.delivery(event_id) or {}).get('state')
        return result


def reconcile_intervention(store, transport, event_id):
    receipt = intervention_status(store, event_id)
    return intervene(store, transport, receipt['intent'] | {'event_id': event_id}, reconcile_again=True)


def notice(store, transport, data):
    """One rendered notice to a session of the binding. It replaces every contact outside the CLI, the end notice included."""
    store.current()
    task = store.task(text(data.get('task_id'), 'task_id'))
    if task.get('contract') not in CURRENT_CONTRACTS:
        raise StoreError('notice needs a task of this state root')
    binding = store.binding(task['supervisor_id'])
    if data.get('session_id') == 'dashboard':
        raise StoreError('a dashboard operator channel does not receive native notices')
    target = identity(data.get('session_id'), 'session_id')
    if (task.get('operator_channel') or {}).get('kind') == 'dashboard' and target not in [binding['session_id'], *binding['target_ids']]:
        raise StoreError('a dashboard operator channel does not receive native notices')
    allowed = [binding['session_id'], *binding['target_ids']]
    if (task.get('operator_channel') or {}).get('kind') != 'dashboard':
        allowed.append(task['operator_session_id'])
    if binding['status'] != 'active' or target not in allowed:
        raise StoreError('a notice goes to a session of the active binding or to the operator session of its task')
    op_ch = task.get('operator_channel') or {}
    target_rt = binding.get('participant_runtimes', {}).get(target, op_ch.get('runtime') if target == task.get('operator_session_id') and op_ch.get('runtime') else binding['runtime'])
    target_transport = _resolve_transport(transport, target_rt)
    body = text(data.get('text'), 'text')
    event_id = identity(data.get('event_id', str(uuid.uuid4())), 'event_id')
    existing = store.delivery(event_id)
    if existing:
        return {'event_id': event_id, 'session_id': existing['session_id'], 'receipt': existing['state'], 'replayed': True}
    if task['mode'] == 'observation' and target in task['target_ids']:
        raise StoreError('an observation task reads and reports: its targets receive nothing, a notice included')
    if store.conn.execute("SELECT 1 FROM deliveries WHERE task_id=? AND session_id=? AND kind='notice' AND state!='not-delivered'", (task['id'], target)).fetchone():
        raise StoreError('this session already received the notice of this task; a notice is sent once and is not a way to instruct a session')
    message = authority.render(task, 'THE SUPERVISOR', body, store.registry_message, store.spend(task),
                               'AI_KIT_SUPERVISION_NOTICE ' + json.dumps({'event_id': event_id, 'task_id': task['id']}))
    try:
        store.ledger().record(event_id, target, 'notice', str(store.root), task['id'])
    except Exception as error:
        raise StoreError('the account ledger could not record the notice, so it was not sent: ' + str(error)) from None
    if hasattr(target_transport, 'timeout'):
        target_transport.timeout = min(30, task['limits']['transport_timeout_seconds'])
    try:
        delivery = target_transport.send(target, event_id, message, allow_busy=True)
        state = {'delivered': 'queued', 'not-delivered': 'not-delivered'}.get(delivery.get('status'), 'uncertain')
    except Exception as error:
        delivery = {'error': str(error)}
        state = 'uncertain' if getattr(error, 'uncertain', True) else 'not-delivered'
    with store.transaction():
        store.delivery_add(event_id, target, 'notice', task['id'], None, message, state, task['limits']['delivery_latest_seconds'], delivery)
        store.audit('notice', event_id, {'task_id': task['id'], 'session_id': target, 'text': message, 'state': state}, data.get('actor', 'supervisor'))
    return {'event_id': event_id, 'session_id': target, 'receipt': state, 'delivery': delivery, 'action_completed': False}
