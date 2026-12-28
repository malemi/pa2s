"""Python observes the sessions: what it reads is stored, and what changed raises triggers."""
import hashlib
import json
import os
import time

try:
    from .store import (CURRENT_CONTRACTS, OPEN_EXECUTIONS, StateCommittedError, StoreError, TRACKER_FIELDS, session_state,
                        merge_usage_counters, normalize_tracker, qualifying_reading, same_usage_counters, valid_allowance,
                        valid_usage, _sane_number)
    from . import authority
except ImportError:
    from store import (CURRENT_CONTRACTS, OPEN_EXECUTIONS, StateCommittedError, StoreError, TRACKER_FIELDS, session_state,
                       merge_usage_counters, normalize_tracker, qualifying_reading, same_usage_counters, valid_allowance,
                       valid_usage, _sane_number)
    import authority


CLAUDE_ENVELOPE = '<cross-session-message from-name="pa2s-supervisor">'
LEGACY_CLAUDE_ENVELOPE = '<cross-session-message from-name="ai-kit-supervisor">'
THRESHOLDS = (0.5, 1.0)


def classify(message, known, epoch):
    """Origin of a user message and the rule that decided it. Provenance for well-behaved runs, not authentication."""
    body = message['text'].lstrip()
    if message.get('client_id') in known:
        return 'kit', 'ledger'
    if body.startswith(authority.MARKERS) or body.startswith((CLAUDE_ENVELOPE, LEGACY_CLAUDE_ENVELOPE)):
        return 'kit', 'envelope'
    if message.get('inter_agent'):
        return 'inter-agent', 'runtime'
    if message.get('at') is None or message['at'] < epoch:
        return 'unknown', 'epoch'
    return 'operator', 'default'


def reference(session_id, message_id):
    return 'op-' + hashlib.sha256((session_id + ':' + message_id).encode()).hexdigest()[:10]


def _failure_message(error):
    """The fact that this observation failed, as a non-empty string: the exception's own message, or its
    type name when the exception (TimeoutError(), for instance) carries no message of its own."""
    return str(error) or type(error).__name__


def log(store, session_id, kind, data, now):
    store.conn.execute('INSERT INTO observations(at,session_id,kind,data) VALUES(?,?,?,?)', (now, session_id, kind, json.dumps(data, allow_nan=False)))


def store_messages(store, session_id, messages, now, runtime=None):
    """Record user messages not yet stored, each with its origin; return the new ones."""
    ledger = store.ledger()
    known = ledger.known([message['client_id'] for message in messages if message.get('client_id')])
    epoch = ledger.epoch()
    fresh = []
    prefix = f'{runtime}:' if (runtime and runtime != 'codex') else ''
    for message in messages:
        stored_id = prefix + message['id']
        if store.conn.execute('SELECT 1 FROM messages WHERE session_id=? AND id=?', (session_id, stored_id)).fetchone():
            continue
        if prefix:
            legacy = store.conn.execute(
                'SELECT turn_id, client_id, text FROM messages WHERE session_id=? AND id=?',
                (session_id, message['id']),
            ).fetchone()
            if legacy is not None and legacy['text'] == message['text']:
                turn_match = legacy['turn_id'] is None or message.get('turn_id') is None or legacy['turn_id'] == message.get('turn_id')
                client_match = legacy['client_id'] is None or message.get('client_id') is None or legacy['client_id'] == message.get('client_id')
                if turn_match and client_match:
                    continue
        origin, rule = classify(message, known, epoch)
        ref = reference(session_id, stored_id) if origin == 'operator' else None
        store.conn.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)',
                           (session_id, stored_id, message.get('turn_id'), message.get('client_id'), message.get('at'), origin, ref, message['text'], now))
        log(store, session_id, 'message', {'id': message['id'], 'stored_id': stored_id, 'origin': origin, 'rule': rule, 'ref': ref}, now)
        fresh.append({'id': message['id'], 'stored_id': stored_id, 'origin': origin, 'rule': rule, 'ref': ref, 'at': message.get('at'), 'turn_id': message.get('turn_id')})
    return fresh


def _retain_delayed_usage(db, session_id, runtime, previous, delayed):
    changed = False

    def advance(record, incoming, unreadable):
        nonlocal changed
        if not isinstance(incoming, dict):
            return
        current = record.get('usage') or {}
        merged = merge_usage_counters(current, incoming)
        if not same_usage_counters(merged, current):
            record['usage'] = current | merged
            if 'uncached_input' not in merged:
                record['usage'].pop('uncached_input', None)
            if unreadable or not same_usage_counters(merged, incoming):
                if record is previous:
                    unknown = record.setdefault('unknown', [])
                    if 'usage' not in unknown:
                        unknown.append('usage')
                else:
                    record.update(inherited=True, unreadable=True)
            changed = True

    advance(previous, delayed.get('usage'), 'usage' in delayed['unknown'])
    for wid, record in delayed['workers'].items():
        if isinstance(record.get('usage'), dict):
            existing = previous.setdefault('workers', {}).setdefault(wid, {
                'created_at': record.get('created_at'), 'inherited': True, 'unreadable': True,
            })
            advance(existing, record['usage'], record['unreadable'] or 'workers' in delayed['unknown'])
    if changed:
        db.execute('UPDATE sessions SET snapshot=? WHERE session_id=? AND runtime=?',
                   (json.dumps(previous, allow_nan=False), session_id, runtime))


def observe_session(store, transport, session_id, runtime, now, workers_since=None, *, batch_start=None):
    """Read one session with no model call and store what was read.

    Returns what changed since the previous observation. The first observation of a session is its
    baseline: everything is stored and nothing is reported as a change.
    """
    db = store.conn

    def current():
        return db.execute('SELECT * FROM sessions WHERE session_id=? AND runtime=?', (session_id, runtime)).fetchone()

    initial = current()
    delayed_batch = initial is not None and initial['observed_at'] > now
    if batch_start is not None:
        now += time.monotonic() - batch_start
    if delayed_batch:
        now = max(initial['observed_at'], now)
    cursor = json.loads(initial['cursor']) if initial and initial['cursor'] else None
    failure = None
    try:
        seen = transport.observe(session_id, cursor=cursor, workers_since=workers_since)
    except Exception as error:
        failure = _failure_message(error)
    with store.transaction():
        row = current()
        previous = json.loads(row['snapshot']) if row else {}
        before = session_state(previous | {'stale_since': row['stale_since']}) if row else 'unknown'
        superseded = row is not None and row != initial and row['observed_at'] >= now
        if failure is not None:
            if not superseded:
                if row is None:
                    db.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (session_id, runtime, json.dumps({'unknown': ['status']}), None, now, now))
                else:
                    db.execute('UPDATE sessions SET observed_at=?, stale_since=COALESCE(stale_since,?) WHERE session_id=? AND runtime=?',
                               (now, now, session_id, runtime))
                if row is None or row['stale_since'] is None:
                    log(store, session_id, 'read-failed', {'error': failure}, now)
            return {'session_id': session_id, 'failed': failure, 'state': 'unknown', 'previous_state': before,
                    'ended': [], 'messages': [], 'deliveries': [], 'snapshot': previous}
        unknown = list(seen.get('unknown') or [])
        snapshot = dict(previous)
        snapshot['observed_at'] = now
        snapshot.update(status=seen.get('status'), flags=seen.get('flags') or [], can_accept_input=seen.get('can_accept_input'), unknown=unknown)
        if 'queue' not in unknown:
            snapshot['queue'] = seen.get('queue') or []
        turns = [] if 'turns' in unknown else (seen.get('turns') or [])
        running = [turn for turn in turns if turn['status'] == 'inProgress']
        ended = [turn for turn in turns if turn['status'] != 'inProgress']
        held = previous.get('running_turn')
        if running:
            snapshot['running_turn'] = {'id': running[-1]['id'], 'started_at': running[-1].get('started_at')}
        elif seen.get('status') != 'active' or held and any(turn['id'] == held['id'] for turn in ended):
            snapshot['running_turn'] = None
        if ended:
            snapshot['last_turn'] = {'id': ended[-1]['id'], 'status': ended[-1]['status'], 'completed_at': ended[-1].get('completed_at')}
        usage_seen = seen.get('usage')
        if valid_usage(usage_seen):
            snapshot['usage'] = usage_seen
        else:
            if 'usage' not in unknown:
                unknown.append('usage')
            if isinstance(usage_seen, dict):
                snapshot['usage'] = merge_usage_counters(previous.get('usage'), usage_seen)
        if 'allowance' in unknown or not valid_allowance(seen.get('allowance')):
            if seen.get('allowance') and 'allowance' not in unknown:
                unknown.append('allowance')
            snapshot.pop('allowance', None)
        else:
            snapshot['allowance'] = seen['allowance']
        workers = {wid: dict(wrec, inherited=True, unreadable=True) for wid, wrec in (previous.get('workers') or {}).items()}
        for worker in seen.get('workers') or []:
            wid = worker['id']
            worker_usage = worker.get('usage')
            attempted = bool(worker.get('fresh', bool(worker_usage)))
            fresh = attempted and valid_usage(worker_usage)
            prior = workers.get(wid) or {}
            if fresh:
                usage = worker_usage
            elif attempted and isinstance(worker_usage, dict):
                usage = merge_usage_counters(prior.get('usage'), worker_usage)
            else:
                usage = prior.get('usage')
            workers[wid] = {'usage': usage, 'created_at': worker.get('created_at'), 'inherited': not fresh, 'unreadable': not fresh}
        snapshot['workers'] = workers
        after = session_state(snapshot)
        changed = []
        _capture_baselines(store, session_id, runtime, snapshot)
        if delayed_batch and valid_usage(previous.get('usage')) and valid_usage(usage_seen) and usage_seen['total'] < previous['usage']['total']:
            superseded = True
        if superseded:
            _retain_delayed_usage(db, session_id, runtime, previous, snapshot)
            return {'session_id': session_id, 'state': before, 'previous_state': before,
                    'ended': [], 'messages': [], 'deliveries': [], 'snapshot': snapshot}
        fresh = store_messages(store, session_id, [] if 'messages' in unknown else (seen.get('messages') or []), now, runtime=runtime)
        if row is not None:
            for turn in running:
                if not held or held['id'] != turn['id']:
                    log(store, session_id, 'turn-started', turn, now)
            for turn in ended:
                log(store, session_id, 'turn-ended', turn, now)
        if previous.get('status') != snapshot['status'] or (previous.get('flags') or []) != snapshot['flags']:
            log(store, session_id, 'status', {'status': snapshot['status'], 'flags': snapshot['flags']}, now)
        if 'queue' not in unknown and previous.get('queue') != snapshot['queue']:
            log(store, session_id, 'queue', {'client_ids': [entry.get('client_id') for entry in snapshot['queue']]}, now)
        if (previous.get('usage') or {}).get('total') != (snapshot.get('usage') or {}).get('total'):
            log(store, session_id, 'counter', snapshot.get('usage'), now)
        if (previous.get('allowance') or {}).get('used_percent') != (snapshot.get('allowance') or {}).get('used_percent'):
            log(store, session_id, 'allowance', snapshot.get('allowance'), now)
        db.execute('INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)',
                   (session_id, runtime, json.dumps(snapshot, allow_nan=False), json.dumps(seen.get('cursor')), now, None))
        queued = None if 'queue' in unknown else {entry.get('client_id') for entry in snapshot.get('queue') or []}
        for delivery in db.execute("SELECT * FROM deliveries WHERE session_id=? AND state IN ('queued','uncertain')", (session_id,)).fetchall():
            hit = db.execute('SELECT turn_id,at FROM messages WHERE session_id=? AND client_id=?', (session_id, delivery['client_id'])).fetchone()
            if hit:
                db.execute("UPDATE deliveries SET state='consumed',consumed_at=?,turn_id=? WHERE client_id=?", (hit['at'] or now, hit['turn_id'], delivery['client_id']))
                changed.append(('consumed', dict(delivery)))
            elif queued is None:
                continue
            elif now >= delivery['latest_at'] and (delivery['client_id'] not in queued or after != 'working'):
                # In neither the native queue nor the history, or queued on a target that is not working.
                db.execute("UPDATE deliveries SET state='unresolved' WHERE client_id=?", (delivery['client_id'],))
                changed.append(('unresolved', dict(delivery)))
            elif delivery['state'] == 'uncertain' and delivery['client_id'] in queued:
                db.execute("UPDATE deliveries SET state='queued' WHERE client_id=?", (delivery['client_id'],))
    first = row is None
    return {'session_id': session_id, 'state': after, 'previous_state': before, 'first': first,
            'ended': [] if first else ended, 'messages': [] if first else fresh, 'deliveries': changed, 'snapshot': snapshot}


def session_runtime(binding, task, session_id):
    by_sid = binding.get('participant_runtimes', {})
    if session_id in by_sid:
        return by_sid[session_id]
    op_ch = (task or {}).get('operator_channel') or {}
    if session_id == (task or {}).get('operator_session_id') and op_ch.get('runtime'):
        return op_ch['runtime']
    return binding['runtime']


def task_sessions(store, task):
    binding = store.binding(task['supervisor_id'])
    op_ch = task.get('operator_channel') or {}
    items = [binding['session_id'], *task['target_ids']]
    if op_ch.get('kind') != 'dashboard' and task.get('operator_session_id') != 'dashboard':
        items.append(task['operator_session_id'])
    return binding, list(dict.fromkeys(items))


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def track_allowance(store, task, now):
    """Carry the allowance spend across a window reset: spend is the change in used percent."""
    binding = store.binding(task['supervisor_id'])
    spenders = list(dict.fromkeys([binding['session_id'], *task['target_ids']]))
    tracker = normalize_tracker(store.counters(task['id'])['state'].get('allowance'))
    canonical = lambda t: {key: t[key] for key in TRACKER_FIELDS}
    readings = []
    for s in spenders:
        snapshot = store.session(s, runtime=session_runtime(binding, task, s)) or {}
        if snapshot.get('stale_since') or 'allowance' in snapshot.get('unknown', []) or not valid_allowance(snapshot.get('allowance')):
            if tracker is not None and tracker['readable']:
                store._state(task['id'], allowance=canonical(tracker) | {'readable': False})
            return
        readings.append(snapshot['allowance'])
    if not readings:
        return
    # The choice of the newest reading among spenders is unchanged: a missing 'at' simply never wins a tie.
    newest = max(readings, key=lambda reading: reading.get('at') or 0)
    newest_at = newest.get('at')
    tracker_at = tracker.get('at') if tracker is not None else None
    # Rejected as older only when both timestamps are sane numbers and the reading's is strictly
    # smaller: a missing timestamp on either side must never reject a changed reading.
    if tracker is not None and _sane_number(tracker_at) and _sane_number(newest_at) and newest_at < tracker_at:
        if not tracker['readable']:
            store._state(task['id'], allowance=canonical(tracker) | {'readable': True})
        return
    # The tracker's 'at' only moves forward: it keeps its current value when the accepted reading has none.
    accepted_at = newest_at if _sane_number(newest_at) else tracker_at
    if tracker is None:
        new_tracker = {'base': newest['used_percent'], 'last': newest['used_percent'], 'resets_at': newest.get('resets_at'),
                       'at': accepted_at, 'carried': 0, 'readable': True}
    elif tracker['measurable'] and newest.get('resets_at') and tracker['resets_at'] and newest['resets_at'] > tracker['resets_at'] + 60:
        new_tracker = {'base': 0, 'last': newest['used_percent'], 'resets_at': newest['resets_at'], 'at': accepted_at,
                       'carried': tracker['carried'] + tracker['last'] - tracker['base'], 'readable': True}
    else:
        # A tracker whose base/last/carried are not each a sane number stays unrecoverable here (no
        # arithmetic is attempted on them): only last/at/readable move, until a re-baselining path
        # (a unit switch, or a target list change) creates a fresh tracker. The tracker adopts the
        # first valid reset time it is ever given: once it has none of its own, a later window reset
        # could never otherwise be detected (resets_at would stay absent forever).
        resets_at = tracker['resets_at'] if tracker['resets_at'] is not None else newest.get('resets_at')
        new_tracker = canonical(tracker) | {'last': newest['used_percent'], 'resets_at': resets_at, 'at': accepted_at, 'readable': True}
    store._state(task['id'], allowance=new_tracker)


def session_since(task, session_id):
    return (task.get('target_since') or {}).get(session_id, task['created_at'])


def _capture_baselines(store, session_id, runtime, snapshot):
    rows = store.conn.execute(
        "SELECT t.id FROM tasks t JOIN bindings b ON b.id=t.supervisor_id WHERE t.status IN ('active','blocked') AND b.status='active'")
    for row in rows.fetchall():
        task = store.task(row['id'])
        if task.get('contract') not in CURRENT_CONTRACTS:
            continue
        binding = store.binding(task['supervisor_id'])
        if session_id not in task['target_ids'] and session_id != binding['session_id']:
            continue
        if session_runtime(binding, task, session_id) == runtime:
            worker_baselines(store, task, {session_id: {'snapshot': snapshot}}, binding)


def worker_baselines(store, task, seen, binding=None):
    binding = binding or store.binding(task['supervisor_id'])
    task_id = task['id']
    times = store.counters(task_id)['state'].get('baseline_times', {})
    changed = False
    for session_id, obs in seen.items():
        if session_id != binding['session_id'] and session_id not in task['target_ids']:
            continue
        since = session_since(task, session_id)
        snapshot = obs.get('snapshot') or {}
        for worker in (None, *(snapshot.get('workers') or {})):
            usage = qualifying_reading(obs, worker, since)
            if usage is None:
                continue
            ident = session_id if worker is None else worker
            at = snapshot['observed_at']
            exists = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', (task_id, ident)).fetchone()
            if exists and not since <= at < times.get(ident, since):
                continue
            store.conn.execute('INSERT OR REPLACE INTO baselines VALUES(?,?,?)', (task_id, ident, json.dumps(usage)))
            times[ident] = at
            changed = True
    if changed:
        store._state(task_id, baseline_times=times)


def raise_triggers(store, task, seen, now):
    """Turn what this observation read into triggers for one task. Nothing is raised while nothing changed."""
    db = store.conn
    task_id = task['id']
    binding, sessions = task_sessions(store, task)
    try:
        with store.transaction() as staged:
            # Reloaded under the state lock, not the caller's own (possibly now stale) copies: a task
            # whose operator channel was changed to dashboard, or whose binding was detached, since the
            # caller read them must be decided on what they are now, not on what they were.
            task = store.task(task_id)
            binding = store.binding(task['supervisor_id'])
            spoke = None
            for session_id in sessions:
                for message in (seen.get(session_id) or {}).get('messages', []):
                    if message['origin'] == 'operator':
                        spoke = message['ref']
                        store.trigger(task_id, 'operator-message', {'session_id': session_id, 'ref': message['ref']})
                    elif message['origin'] == 'unknown':
                        store.trigger(task_id, 'unknown-message', {'session_id': session_id, 'message_id': message['id']})
            op_ch = task.get('operator_channel') or {}
            is_dashboard = op_ch.get('kind') == 'dashboard' or task.get('operator_session_id') == 'dashboard'
            if spoke and not is_dashboard:
                store.operator_spoke(task_id)
                if task['status'] == 'blocked' and binding['status'] == 'active':
                    store.reactivate(task_id, spoke, staged=staged)
                    task = store.task(task_id)
            if task['status'] != 'active':
                return task
            open_items = db.execute("SELECT count(*) FROM items WHERE task_id=? AND status='open'", (task_id,)).fetchone()[0]
            for target in task['target_ids']:
                result = seen.get(target)
                if not result or result.get('failed'):
                    continue
                for turn in result['ended']:
                    if open_items or task['mode'] == 'observation':
                        store.trigger(task_id, 'turn-ended', {'session_id': target, 'turn_id': turn['id'], 'status': turn['status']})
                if result['state'] != result['previous_state'] and not result.get('first'):
                    if result['state'] == 'waiting':
                        store.trigger(task_id, 'target-waiting', {'session_id': target, 'flags': result['snapshot'].get('flags')})
                    elif result['state'] == 'unreachable':
                        store.trigger(task_id, 'target-unreachable', {'session_id': target, 'status': result['snapshot'].get('status')})
                for kind, delivery in result['deliveries']:
                    if kind == 'unresolved' and delivery['task_id'] == task_id and delivery['kind'] != 'wake':
                        store.trigger(task_id, 'delivery-unresolved', {'session_id': target, 'client_id': delivery['client_id']})
            for step in db.execute("SELECT * FROM steps WHERE task_id=? AND status='open'", (task_id,)).fetchall():
                flags = json.loads(step['flags'])
                elapsed = now - step['declared_at']
                if elapsed >= step['estimate_seconds'] and not flags.get('overrun'):
                    flags['overrun'] = now
                    store.trigger(task_id, 'step-overrun', {'step': step['id'], 'session_id': step['session_id'],
                                                            'estimate_seconds': step['estimate_seconds'], 'elapsed_seconds': int(elapsed)})
                if task['mode'] == 'completion' and elapsed >= 2 * step['estimate_seconds'] and not flags.get('review'):
                    flags['review'] = now
                    store.review_request(task_id, 'convergence', 'step-overrun:' + step['id'])
                db.execute('UPDATE steps SET flags=? WHERE task_id=? AND id=?', (json.dumps(flags), task_id, step['id']))
            for wait in db.execute("SELECT * FROM waits WHERE task_id=? AND status='pending'", (task_id,)).fetchall():
                condition = json.loads(wait['condition'])
                met = (condition['kind'] == 'time' and now >= condition['at'] or condition['kind'] == 'file' and os.path.exists(condition['path'])
                       or condition['kind'] == 'process' and not alive(condition['pid']))
                if met or now >= wait['latest_at']:
                    db.execute('UPDATE waits SET status=?,resolved_at=? WHERE id=?', ('met' if met else 'expired', now, wait['id']))
                    store.trigger(task_id, 'wait-met' if met else 'wait-expired', {'wait': wait['id'], 'session_id': wait['session_id']})
                    if not met:
                        db.execute('UPDATE counters SET no_closure=no_closure+1 WHERE task_id=?', (task_id,))
            track_allowance(store, task, now)
            spend = store.spend(task)
            state = store.counters(task_id)['state']
            fired = dict(state.get('fired') or {})
            closures = db.execute("SELECT count(*) FROM closures WHERE task_id=? AND kind='item'", (task_id,)).fetchone()[0]
            if state.get('closures_seen') != closures:
                # An acceptance item closed: the measures taken since the last closure start again.
                fired.pop('spend-since-closure', None)
                fired.pop('time-since-closure', None)
                store._state(task_id, closures_seen=closures, closure_spend=spend['lower_bound'] or 0)
                state = store.counters(task_id)['state']
            readable = not spend['unknown']
            if state.get('spend_readable', True) and not readable:
                store.trigger(task_id, 'spend-unknown', {'sessions': spend['unknown']})
            limit = task['limits'].get('spend')
            measure = spend['lower_bound']
            if limit and measure is not None:
                for fraction in THRESHOLDS:
                    if measure >= fraction * limit['target'] and not fired.get(f'spend-{fraction}'):
                        fired[f'spend-{fraction}'] = now
                        store.trigger(task_id, 'spend-threshold', {'fraction': fraction, 'value': measure, 'unit': spend['unit'], 'at_least': bool(spend['unknown'])})
                        if task['mode'] == 'completion' and fraction == 1.0:
                            store.review_request(task_id, 'convergence', 'spend-target')
                if task['mode'] == 'completion' and measure - (state.get('closure_spend') or 0) >= 0.5 * limit['target'] and not fired.get('spend-since-closure'):
                    fired['spend-since-closure'] = now
                    store.review_request(task_id, 'convergence', f'spend-since-closure:{closures}')
            deadline = task['limits'].get('deadline_at')
            if task['mode'] == 'completion' and deadline and not fired.get('time-since-closure'):
                last = db.execute("SELECT max(at) FROM closures WHERE task_id=? AND kind='item'", (task_id,)).fetchone()[0] or task['created_at']
                if now - last >= 0.5 * (deadline['value'] - task['created_at']):
                    fired['time-since-closure'] = now
                    store.review_request(task_id, 'convergence', f'time-since-closure:{closures}')
            store._state(task_id, spend_readable=readable, fired=fired)
            if not store.pending_triggers(task_id):
                quiet = not db.execute("SELECT 1 FROM waits WHERE task_id=? AND status='pending'", (task_id,)).fetchone() and not db.execute(
                    "SELECT 1 FROM deliveries WHERE task_id=? AND state IN ('queued','uncertain')", (task_id,)).fetchone() and not db.execute(
                    f"SELECT 1 FROM executions WHERE task_id=? AND status IN ({','.join('?' * len(OPEN_EXECUTIONS))})", (task_id, *OPEN_EXECUTIONS)).fetchone()
                last = db.execute('SELECT max(COALESCE(finished_at,scheduled_at)) FROM executions WHERE task_id=?', (task_id,)).fetchone()[0] or task['created_at']
                if quiet and now - last >= task['limits']['heartbeat_seconds']:
                    store.trigger(task_id, 'heartbeat', {})
    except StateCommittedError as committed:
        # The operator-triggered reactivation above commits inside this same transaction: attach the task
        # as it stands once reactivated, already read back during the commit, not a fallible re-read now.
        committed.result = task
        raise
    return task


def refresh(store, transport_for, session_ids, now, extra_runtime=None, key_by_runtime=False):
    """Observe sessions and raise the triggers of every active or parked task they belong to."""
    db = store.conn
    batch_start = time.monotonic()
    seen_rt = {}
    seen = {}
    wanted = set(session_ids)
    tasks = [store.task(row[0]) for row in db.execute(
        "SELECT t.id FROM tasks t JOIN bindings b ON b.id=t.supervisor_id WHERE t.status IN ('active','blocked') AND b.status='active' ORDER BY t.id")]
    involved = []
    workers_since_map = {}
    for task in tasks:
        if task.get('contract') not in CURRENT_CONTRACTS:
            continue
        binding, sessions = task_sessions(store, task)
        if not wanted.intersection(sessions):
            continue
        involved.append((task, binding, sessions))
        for session_id in sessions:
            if session_id in wanted and (session_id == binding['session_id'] or session_id in task['target_ids']):
                rt = session_runtime(binding, task, session_id)
                since = session_since(task, session_id)
                prev = workers_since_map.get((rt, session_id))
                workers_since_map[(rt, session_id)] = since if prev is None else min(prev, since)
    for task, binding, sessions in involved:
        for session_id in sessions:
            if session_id in wanted:
                rt = session_runtime(binding, task, session_id)
                if (rt, session_id) in seen_rt:
                    continue
                try:
                    transport = transport_for(dict(binding, runtime=rt))
                except Exception:
                    continue
                if hasattr(transport, 'timeout'):
                    transport.timeout = min(30, task['limits']['transport_timeout_seconds'])
                obs = observe_session(store, transport, session_id, rt, now, batch_start=batch_start, workers_since=workers_since_map.get((rt, session_id)))
                seen_rt[(rt, session_id)] = obs
                seen[session_id] = obs
    if extra_runtime is not None:
        if isinstance(extra_runtime, dict):
            for session_id in wanted:
                entry = extra_runtime.get(session_id)
                if entry is None:
                    continue
                runtime, transport, since = entry
                if (runtime, session_id) in seen_rt:
                    continue
                if hasattr(transport, 'timeout'):
                    transport.timeout = min(transport.timeout, 30)
                obs = observe_session(store, transport, session_id, runtime, now, batch_start=batch_start, workers_since=since)
                seen_rt[(runtime, session_id)] = obs
                seen[session_id] = obs
        else:
            runtime, transport, since = extra_runtime
            for session_id in wanted:
                if (runtime, session_id) in seen_rt:
                    continue
                if hasattr(transport, 'timeout'):
                    transport.timeout = min(transport.timeout, 30)
                obs = observe_session(store, transport, session_id, runtime, now, batch_start=batch_start, workers_since=since)
                seen_rt[(runtime, session_id)] = obs
                seen[session_id] = obs
    for task, binding, sessions in involved:
        task_seen = {sid: seen_rt[(session_runtime(binding, task, sid), sid)]
                     for sid in sessions if (session_runtime(binding, task, sid), sid) in seen_rt}
        raise_triggers(store, task, task_seen, now)
    return seen_rt if key_by_runtime else seen


def baseline(store, transport, binding, data, now):
    """Observe a new task's sessions once: its spend baseline, and its registry of operator messages.

    Readings carry the session probe time and the revision that requested them."""
    targets = [target for target in data.get('target_ids', []) if isinstance(target, str)]
    spenders = list(dict.fromkeys([binding['session_id'], *targets]))
    op_ch = data.get('operator_channel') or {}
    op_sid = None if op_ch.get('kind') == 'dashboard' or data.get('operator_session_id') == 'dashboard' else op_ch.get('session_id', data.get('operator_session_id'))
    sessions = spenders + [s for s in [op_sid] if isinstance(s, str) and s not in spenders]
    transport_fn = transport if callable(transport) else (lambda _binding: transport)
    by_sid = binding.get('participant_runtimes', {})
    op_rt = op_ch.get('runtime') or data.get('operator_runtime')
    revision = data.get('revision')
    extra_map = {}
    for s in sessions:
        rt = by_sid.get(s, op_rt if s == op_sid and op_rt else binding['runtime'])
        tr = transport_fn(dict(binding, runtime=rt))
        extra_map[s] = (rt, tr, now)
    seen_rt = refresh(store, transport_fn, sessions, now, extra_runtime=extra_map, key_by_runtime=True)
    usage = {}
    for session_id in spenders:
        rt = by_sid.get(session_id, binding['runtime'])
        obs = seen_rt.get((rt, session_id)) or {}
        snapshot = obs.get('snapshot') or {}
        acquired_at = snapshot.get('observed_at')
        reading = qualifying_reading(obs, None, now)
        if reading is not None:
            usage[session_id] = {'usage': reading, 'at': acquired_at, 'revision': revision}
        for worker in (snapshot.get('workers') or {}).keys():
            wreading = qualifying_reading(obs, worker, acquired_at if acquired_at is not None else now)
            if wreading is not None:
                usage[worker] = {'usage': wreading, 'at': acquired_at, 'revision': revision}
    return usage


def scan_history(store, transport, session_id, history_turns, now, runtime=None):
    """Read further back than the stored cursor, to bring an older operator message into the registry."""
    seen = transport.observe(session_id, cursor=None, history_turns=history_turns)
    if 'messages' in (seen.get('unknown') or []):
        raise StoreError('the history of ' + session_id + ' could not be read; nothing was added to the registry')
    with store.transaction():
        return store_messages(store, session_id, seen.get('messages') or [], now, runtime=runtime)
