import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SUPERVISION_DIR = ROOT / 'shared/supervision'
if str(SUPERVISION_DIR) not in sys.path:
    sys.path.insert(0, str(SUPERVISION_DIR))

import cli as supervision_cli  # noqa: E402
import control as control_module  # noqa: E402
import store as supervision_store  # noqa: E402
from control import intervene, reconcile_intervention, session_read  # noqa: E402
from control import notice as send_notice  # noqa: E402
from cron import Cron, activate, deactivate_owned  # noqa: E402
from scheduler import Scheduler, reconcile_execution, transport_read  # noqa: E402
from store import LEGACY, SCHEMA_VERSION, StateCommittedError, Store, StoreError, valid_allowance  # noqa: E402
import ledger as ledger_module  # noqa: E402
import review  # noqa: E402
import observe  # noqa: E402

_board_spec = importlib.util.spec_from_file_location('test_board_store', ROOT / 'shared/board/store.py')
_board_mod = importlib.util.module_from_spec(_board_spec)
_board_spec.loader.exec_module(_board_mod)
SharedBoardStore = _board_mod.BoardStore

SUP_SID = '11111111-1111-4111-8111-111111111111'
# TGT_SID and OTHER_TGT each end in a letter on purpose: an all-digit UUID is unchanged by .upper(), which
# would make every non-canonical-id test pass for the wrong reason (nothing in the fixture actually changed).
TGT_SID = '22222222-2222-4222-8222-22222222222a'
OP_SID = '33333333-3333-4333-8333-333333333333'
OTHER_SUP = '44444444-4444-4444-8444-444444444444'
OTHER_TGT = '55555555-5555-4555-8555-55555555555b'
EVT_UUID_1 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1'
EVT_UUID_2 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2'
EVT_UUID_3 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3'
EVT_UUID_4 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4'
ZERO_USAGE = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}


class FakeTransport:
    supports_interrupt = True
    interrupt_is_message = False

    def __init__(self, runtime, root_ids, *, supports_interrupt=True, interrupt_is_message=False):
        self.runtime = runtime
        self.root_ids = set(root_ids)
        self.supports_interrupt = supports_interrupt
        self.interrupt_is_message = interrupt_is_message
        self.timeout = 10
        self.calls = []
        self.states = {
            sid: {
                'status': 'idle',
                'flags': [],
                'can_accept_input': True,
                'queue': [],
                'turns': [{'id': 'turn-1', 'status': 'completed', 'completed_at': 100}],
                'messages': [],
                'usage': {'total': 1000, 'input': 700, 'cached_input': 100, 'output': 200},
                'allowance': {'used_percent': 10, 'resets_at': 9999999999, 'at': 100},
                'workers': [],
                'cursor': {'n': 1},
                'unknown': [],
            }
            for sid in root_ids
        }

    def metadata(self, session_id):
        self.calls.append(('metadata', self.runtime, session_id))
        if session_id not in self.root_ids:
            raise RuntimeError(f'{self.runtime}: unknown session {session_id}')
        snap = self.states[session_id]
        return {
            'id': session_id,
            'status': snap['status'],
            'canAcceptDirectInput': snap['can_accept_input'],
            'parentThreadId': None,
        }

    def read(self, session_id, cursor=None, sort_direction='desc'):
        self.calls.append(('read', self.runtime, session_id))
        return {'session_id': session_id, 'messages': self.states[session_id]['messages'], 'cursor': cursor}

    def observe(self, session_id, cursor=None, workers_since=None):
        self.calls.append(('observe', self.runtime, session_id))
        if session_id not in self.root_ids:
            raise RuntimeError(f'{self.runtime}: cannot observe {session_id}')
        return dict(self.states[session_id])

    def send(self, session_id, event_id, message, allow_busy=True):
        self.calls.append(('send', self.runtime, session_id, event_id, message))
        return {'status': 'delivered', 'native_submission_id': 'sub-' + event_id[:6]}

    def reconcile(self, session_id, event_id):
        self.calls.append(('reconcile', self.runtime, session_id, event_id))
        return {'status': 'delivered'}

    def interrupt(self, session_id, turn_id, event_id=None, body=None):
        self.calls.append(('interrupt', self.runtime, session_id, turn_id, event_id))
        return {'status': 'delivered'}


def _make_schema1_root(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    db_path = root / 'state.sqlite3'
    db = sqlite3.connect(db_path)
    db.executescript(
        f"""
        CREATE TABLE bindings (id TEXT PRIMARY KEY, runtime TEXT NOT NULL, session_id TEXT NOT NULL, target_ids TEXT NOT NULL, status TEXT NOT NULL, generation INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE tasks (id TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL, generation INTEGER NOT NULL, next_run_at REAL NOT NULL, interval_seconds INTEGER, payload TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE executions (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, supervisor_id TEXT NOT NULL, generation INTEGER NOT NULL, binding_generation INTEGER NOT NULL, status TEXT NOT NULL, scheduled_at REAL NOT NULL, started_at REAL, finished_at REAL, lease_until REAL, result TEXT);
        CREATE TABLE outbox (id TEXT PRIMARY KEY, execution_id TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL, client_message_id TEXT NOT NULL UNIQUE, native_submission_id TEXT, attempts INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, entity_id TEXT NOT NULL, details TEXT NOT NULL);
        CREATE TABLE memory (id TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL, task_id TEXT, kind TEXT NOT NULL, content TEXT NOT NULL, source TEXT NOT NULL, evidence TEXT NOT NULL, created_at REAL NOT NULL, supersedes TEXT UNIQUE);
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO meta VALUES('schema_version', '1');
        PRAGMA user_version = 1;
        INSERT INTO bindings VALUES('lead', 'codex', '{SUP_SID}', '["{TGT_SID}"]', 'active', 1, 1.0, 1.0);
        INSERT INTO tasks VALUES('old-task', 'lead', 'active', 1, 1, 1.0, 60, '{{"instruction":"old","scope":"old"}}', 1.0, 1.0);
        """
    )
    db.commit()
    db.close()
    db_path.chmod(0o600)


def _make_schema2_root(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    ledger_path = ledger_module.default_path()
    ledger = ledger_module.Ledger(ledger_path)
    ledger.close()
    db_path = root / 'state.sqlite3'
    db = sqlite3.connect(db_path)
    db.executescript(
        f"""
        CREATE TABLE bindings (id TEXT PRIMARY KEY, runtime TEXT NOT NULL, session_id TEXT NOT NULL UNIQUE, target_ids TEXT NOT NULL, status TEXT NOT NULL, generation INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE tasks (id TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL REFERENCES bindings(id), status TEXT NOT NULL, revision INTEGER NOT NULL, generation INTEGER NOT NULL, next_run_at REAL NOT NULL, interval_seconds INTEGER, payload TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE executions (id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), supervisor_id TEXT NOT NULL REFERENCES bindings(id), generation INTEGER NOT NULL, binding_generation INTEGER NOT NULL, status TEXT NOT NULL, scheduled_at REAL NOT NULL, started_at REAL, finished_at REAL, lease_until REAL, result TEXT, triggers TEXT, closing_set TEXT, working INTEGER, UNIQUE(task_id, scheduled_at, generation));
        CREATE TABLE outbox (id TEXT PRIMARY KEY, execution_id TEXT NOT NULL REFERENCES executions(id), status TEXT NOT NULL, payload TEXT NOT NULL, client_message_id TEXT NOT NULL UNIQUE, native_submission_id TEXT, attempts INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, entity_id TEXT NOT NULL, details TEXT NOT NULL);
        CREATE TABLE memory (id TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL REFERENCES bindings(id), task_id TEXT REFERENCES tasks(id), kind TEXT NOT NULL, content TEXT NOT NULL, source TEXT NOT NULL, evidence TEXT NOT NULL, created_at REAL NOT NULL, supersedes TEXT UNIQUE REFERENCES memory(id));
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE sessions (session_id TEXT PRIMARY KEY, runtime TEXT NOT NULL, snapshot TEXT NOT NULL, cursor TEXT, observed_at REAL NOT NULL, stale_since REAL);
        CREATE TABLE observations (sequence INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, session_id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
        CREATE TABLE messages (session_id TEXT NOT NULL, id TEXT NOT NULL, turn_id TEXT, client_id TEXT, at REAL, origin TEXT NOT NULL, ref TEXT UNIQUE, text TEXT NOT NULL, observed_at REAL NOT NULL, PRIMARY KEY(session_id, id));
        CREATE TABLE deliveries (client_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, kind TEXT NOT NULL, task_id TEXT, execution_id TEXT, state TEXT NOT NULL, text TEXT NOT NULL, sent_at REAL NOT NULL, latest_at REAL NOT NULL, consumed_at REAL, turn_id TEXT, detail TEXT);
        CREATE TABLE items (task_id TEXT NOT NULL REFERENCES tasks(id), id TEXT NOT NULL, owner TEXT, text TEXT NOT NULL, status TEXT NOT NULL, evidence TEXT NOT NULL, closed_at REAL, PRIMARY KEY(task_id, id));
        CREATE TABLE steps (task_id TEXT NOT NULL REFERENCES tasks(id), id TEXT NOT NULL, session_id TEXT NOT NULL, description TEXT NOT NULL, artifact TEXT NOT NULL, estimate_seconds INTEGER NOT NULL, declared_at REAL NOT NULL, declared_execution TEXT NOT NULL, status TEXT NOT NULL, closed_at REAL, flags TEXT NOT NULL, PRIMARY KEY(task_id, id));
        CREATE TABLE closures (task_id TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, execution_id TEXT, at REAL NOT NULL, PRIMARY KEY(task_id, kind, ref));
        CREATE TABLE waits (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, session_id TEXT NOT NULL, execution_id TEXT NOT NULL, condition TEXT NOT NULL, latest_at REAL NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, resolved_at REAL);
        CREATE TABLE parks (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, execution_id TEXT, reason TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL, positions TEXT NOT NULL, question_id TEXT, created_at REAL NOT NULL, effective_at REAL);
        CREATE TABLE triggers (sequence INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL, at REAL NOT NULL, execution_id TEXT);
        CREATE TABLE reviews (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, kind TEXT NOT NULL, park_id TEXT, reason TEXT NOT NULL, status TEXT NOT NULL, pid INTEGER, started_at REAL NOT NULL, finished_at REAL, verdict TEXT, tokens INTEGER);
        CREATE TABLE counters (task_id TEXT PRIMARY KEY, no_closure INTEGER NOT NULL, step_closures INTEGER NOT NULL, step_reviews INTEGER NOT NULL, rejections INTEGER NOT NULL, abandoned INTEGER NOT NULL, state TEXT NOT NULL);
        CREATE TABLE baselines (task_id TEXT NOT NULL, session_id TEXT NOT NULL, usage TEXT NOT NULL, PRIMARY KEY(task_id, session_id));
        INSERT INTO meta VALUES('schema_version', '2');
        INSERT INTO meta VALUES('ledger_path', '{ledger_path}');
        PRAGMA user_version = 2;
        """
    )
    db.commit()
    db.close()
    db_path.chmod(0o600)


def _assert_claims_invariant(testcase, store):
    """Read both databases directly: every active/blocked completion task under an active binding holds a
    ledger claim for each of its targets, and no target is held by two live tasks."""
    rows = store.conn.execute('SELECT id, status, supervisor_id, payload FROM tasks').fetchall()
    seen = {}
    for row in rows:
        if row['status'] not in ('active', 'blocked'):
            continue
        payload = json.loads(row['payload'])
        if payload.get('mode') != 'completion':
            continue
        binding_row = store.conn.execute('SELECT status FROM bindings WHERE id=?', (row['supervisor_id'],)).fetchone()
        if binding_row is None or binding_row['status'] != 'active':
            continue
        for target in payload.get('target_ids') or []:
            # Canonicalize before using target as a key: a payload a test loaded directly (uppercase or
            # hyphen-less) must collide with its canonical form here exactly as the ledger itself would
            # treat them as the one claim, not as two distinct, unrelated targets.
            canonical_target = str(uuid.UUID(target))
            holder = store.ledger().holder(canonical_target)
            testcase.assertIsNotNone(holder, f'task {row["id"]} target {target} has no ledger claim')
            testcase.assertEqual(
                (holder['state_root'], holder['task_id']), (str(store.root), row['id']),
                f'target {target} is claimed by {holder["task_id"]} of {holder["state_root"]}, not {row["id"]} of {store.root}',
            )
            testcase.assertNotIn(canonical_target, seen, f'target {target} is claimed by both {seen.get(canonical_target)} and {row["id"]}')
            seen[canonical_target] = row['id']


class FailOnCall:
    """Wrap a DB-API connection; raise err on the n-th call (1-based) whose SQL satisfies match(sql).
    fired is set true at the moment it actually raises, and count is left at the real total number of
    matching calls once an attempt runs to completion without n ever being reached -- so a caller can
    tell "n was past the real statement count" (count < n, fired stays false) apart from "n was injected
    but the error it raised never reached the caller" (fired true, no exception propagated)."""
    def __init__(self, inner, match, err, n=1):
        self._inner = inner
        self._match = match
        self._err = err
        self._n = n
        self._count = 0
        self.fired = False

    def execute(self, sql, *args, **kwargs):
        if self._match(sql):
            self._count += 1
            if self._count == self._n:
                self.fired = True
                raise self._err
        return self._inner.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _CountCalls:
    """Wrap a DB-API connection; add one to counter (a shared, mutable [int]) on every call, regardless of
    its SQL, before delegating. Used with _WatchCommit on a different connection to find a commit boundary
    by counting, independent of which exception type anything raises."""
    def __init__(self, inner, counter):
        self._inner = inner
        self._counter = counter

    def execute(self, sql, *args, **kwargs):
        self._counter[0] += 1
        return self._inner.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _WatchCommit:
    """Wrap a DB-API connection; the first time a COMMIT on it succeeds, record counter's current value
    (a shared, mutable [int] some other connection's _CountCalls is advancing) into recorded (also a
    shared, mutable [None | int])."""
    def __init__(self, inner, counter, recorded):
        self._inner = inner
        self._counter = counter
        self._recorded = recorded

    def execute(self, sql, *args, **kwargs):
        result = self._inner.execute(sql, *args, **kwargs)
        if sql.strip().upper() == 'COMMIT' and self._recorded[0] is None:
            self._recorded[0] = self._counter[0]
        return result

    def __getattr__(self, name):
        return getattr(self._inner, name)


class FailAfterBeginAndRollback:
    """Wrap a DB-API connection: the first call right after a successful BEGIN IMMEDIATE raises err once,
    putting the attempt into a real mid-transaction failure regardless of how many statements (a revision
    check, say) it issues before opening the transaction; every ROLLBACK unconditionally raises err too, so
    the attempt's own recovery rollback then fails as well."""
    def __init__(self, inner, err):
        self._inner = inner
        self._err = err
        self._began = False
        self._fired = False

    def execute(self, sql, *args, **kwargs):
        upper = sql.strip().upper()
        if upper == 'ROLLBACK':
            raise self._err
        if self._began and not self._fired:
            self._fired = True
            raise self._err
        result = self._inner.execute(sql, *args, **kwargs)
        if upper == 'BEGIN IMMEDIATE':
            self._began = True
        return result

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _is_commit(sql):
    return sql.strip().upper() == 'COMMIT'


def _is_begin(sql):
    return sql.strip().upper() == 'BEGIN IMMEDIATE'


def _starts(prefix):
    return lambda sql: sql.strip().upper().startswith(prefix)


class SupervisionCrossRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.board_home = Path(self.tmp.name) / 'board-state'
        self._old_env = os.environ.copy()
        os.environ['HOME'] = str(self.home)
        os.environ['XDG_STATE_HOME'] = str(self.home / '.local/state')
        os.environ.pop('PA2S_SUPERVISION_LEDGER', None)
        os.environ['PA2S_BOARD_HOME'] = str(self.board_home)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._old_env)

    def _register_message(self, store, session_id=OP_SID, text='Complete item A with tokens limit 500 target 1000 ceiling.'):
        now = 100.0
        msg_id = 'm-' + session_id
        ref = 'op-' + hashlib.sha256((session_id + ':' + msg_id).encode()).hexdigest()[:10]
        with store.transaction():
            store.conn.execute(
                'INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?,?,?,?)',
                (session_id, msg_id, 'turn-0', None, now, 'operator', ref, text, now),
            )
        return ref

    def _task_spec(self, ref, *, task_id='task-1', supervisor_id='lead', target_ids=None, op_sid=OP_SID, op_channel=None, unit='tokens', board_project=None):
        target_ids = [TGT_SID] if target_ids is None else target_ids
        spend = {'unit': unit, 'target': 3000, 'ceiling': 5000, 'cites': [ref]}
        if unit == 'currency':
            spend['prices'] = {'input': 1.0, 'output': 2.0}
        spec = {
            'id': task_id,
            'supervisor_id': supervisor_id,
            'target_ids': target_ids,
            'mode': 'completion',
            'instruction': 'Finish item A cleanly.',
            'scope': 'Only item A.',
            'operator_session_id': op_sid,
            'next_run_at': 0,
            'limits': {'spend': spend},
            'acceptance': [{'text': 'Close item A', 'owner': target_ids[0]}],
            'statements': [ref],
        }
        if op_channel is not None:
            spec['operator_channel'] = op_channel
        if board_project is not None:
            spec['board_project'] = board_project
        return spec

    def test_schema1_legacy_and_schema2_compat_and_refusals(self):
        s1_root = Path(self.tmp.name) / 's1'
        _make_schema1_root(s1_root)
        s1 = Store(s1_root)
        try:
            self.assertTrue(s1.legacy)
            self.assertEqual(s1.schema_version, 1)
            self.assertEqual(s1.status()['schema_version'], 1)
            paused = s1.task_state({'id': 'old-task', 'revision': 1, 'action': 'pause', 'reason': 'stop'})
            self.assertEqual(paused['status'], 'paused')
            with self.assertRaisesRegex(StoreError, 'earlier schema'):
                s1.bind({'id': 'lead2', 'runtime': 'codex', 'session_id': OTHER_SUP, 'target_ids': [OTHER_TGT]})
        finally:
            s1.close()

        s2_root = Path(self.tmp.name) / 's2'
        _make_schema2_root(s2_root)
        s2 = Store(s2_root)
        try:
            self.assertFalse(s2.legacy)
            self.assertEqual(s2.schema_version, 2)
            self.assertEqual(s2.status()['schema_version'], 2)
            b = s2.bind({'id': 'lead', 'runtime': 'codex', 'session_id': SUP_SID, 'target_ids': [TGT_SID]})
            self.assertEqual(b['runtimes'], ['codex'])
            ref = self._register_message(s2, SUP_SID)
            t = s2.create_task(self._task_spec(ref, op_sid=SUP_SID), baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            self.assertEqual(t['contract'], 2)
            t_codex = FakeTransport('codex', {SUP_SID, TGT_SID})
            with s2.transaction():
                s2.trigger(t['id'], 'heartbeat', {})
            Scheduler(s2, transport=t_codex, now=500.0).tick()
            row = s2.conn.execute("SELECT id, generation FROM executions WHERE task_id=?", (t['id'],)).fetchone()
            self.assertIsNotNone(row)
            r_s2 = intervene(s2, t_codex, {
                'execution_id': row['id'], 'generation': row['generation'],
                'event_id': EVT_UUID_1, 'session_id': TGT_SID,
                'instruction': 'Schema-2 continue', 'reason': 'active schema-2 compat',
            })
            self.assertEqual(r_s2['status'], 'delivered')
            n_s2 = send_notice(s2, t_codex, {'task_id': t['id'], 'session_id': TGT_SID, 'text': 'Notice compat'})
            self.assertEqual(n_s2['receipt'], 'queued')
            with self.assertRaisesRegex(StoreError, '--state-dir'):
                s2.bind({'id': 'xr', 'supervisor': {'runtime': 'claude', 'session_id': OTHER_SUP}, 'targets': [{'runtime': 'codex', 'session_id': OTHER_TGT}]})
            with self.assertRaisesRegex(StoreError, '--state-dir'):
                s2.create_task(self._task_spec(ref, task_id='t-dash', op_sid='dashboard', op_channel={'kind': 'dashboard'}))
            with self.assertRaisesRegex(StoreError, '--state-dir'):
                s2.create_task(self._task_spec(ref, task_id='t-board', op_sid=SUP_SID, board_project='/tmp/repo'))
            with self.assertRaisesRegex(StoreError, '--state-dir'):
                s2.create_task(self._task_spec(ref, task_id='t-xr-ch', op_sid=OTHER_SUP, op_channel={'kind': 'session', 'runtime': 'claude', 'session_id': OTHER_SUP}))
            with self.assertRaisesRegex(StoreError, '--state-dir'):
                s2.record_dashboard_mandate_message('blocked on s2')
            with self.assertRaisesRegex(StoreError, '--state-dir'):
                s2.record_dashboard_operator_reply(t['id'], 'p1', 'blocked on s2')
        finally:
            s2.close()

    def test_cross_runtime_both_directions_and_spend_unit_validation(self):
        self.assertEqual(SCHEMA_VERSION, 3)
        pairs = (('claude', 'codex', SUP_SID, TGT_SID), ('codex', 'claude', OTHER_SUP, OTHER_TGT))
        for sup_rt, tgt_rt, sup_id, tgt_id in pairs:
            root = Path(self.tmp.name) / f'xr-{sup_rt}-{tgt_rt}'
            store = Store(root)
            try:
                binding = store.bind({
                    'id': 'lead',
                    'supervisor': {'runtime': sup_rt, 'session_id': sup_id},
                    'targets': [{'runtime': tgt_rt, 'session_id': tgt_id}],
                })
                self.assertEqual(binding['runtime'], sup_rt)
                self.assertEqual(binding['runtimes'], sorted([sup_rt, tgt_rt]))
                self.assertEqual(binding['participant_runtimes'], {sup_id: sup_rt, tgt_id: tgt_rt})

                ref = self._register_message(store, OP_SID)
                for bad_unit in ('allowance_percent', 'currency'):
                    with self.assertRaisesRegex(StoreError, 'mixed-runtime'):
                        store.create_task(self._task_spec(ref, task_id='bad-' + bad_unit, target_ids=[tgt_id], op_sid=OP_SID, unit=bad_unit))

                t_sup = FakeTransport(sup_rt, {sup_id, OP_SID})
                t_tgt = FakeTransport(tgt_rt, {tgt_id})
                transports = {sup_rt: t_sup, tgt_rt: t_tgt}
                task = store.create_task(self._task_spec(ref, target_ids=[tgt_id], op_sid=OP_SID, unit='tokens'), baseline={sup_id: ZERO_USAGE, tgt_id: ZERO_USAGE})
                self.assertEqual(task['contract'], 3)
                with store.transaction():
                    store.trigger(task['id'], 'heartbeat', {})
                sched = Scheduler(store, transport=transports, now=1000.0)
                sched.tick()
                self.assertTrue(any(c[:3] == ('observe', sup_rt, sup_id) for c in t_sup.calls))
                self.assertTrue(any(c[:3] == ('observe', tgt_rt, tgt_id) for c in t_tgt.calls))
                self.assertTrue(any(c[:3] == ('send', sup_rt, sup_id) for c in t_sup.calls))

                row = store.conn.execute("SELECT id, generation FROM executions WHERE task_id=?", (task['id'],)).fetchone()
                res = intervene(store, lambda rt: transports[rt], {
                    'execution_id': row['id'],
                    'generation': row['generation'],
                    'event_id': EVT_UUID_1 if sup_rt == 'claude' else EVT_UUID_4,
                    'session_id': tgt_id,
                    'instruction': 'Run check now',
                    'reason': 'target idle',
                })
                self.assertEqual(res['status'], 'delivered')
                self.assertTrue(any(c[:3] == ('send', tgt_rt, tgt_id) for c in t_tgt.calls))
            finally:
                store.close()

    def test_board_veto_blocks_intervene_until_lift_without_creating_missing_db(self):
        proj = Path(self.tmp.name) / 'proj'
        proj.mkdir()
        store = Store(Path(self.tmp.name) / 's3-veto')
        try:
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            ref = self._register_message(store, SUP_SID)
            task = store.create_task(self._task_spec(ref, op_sid=SUP_SID, board_project=str(proj)), baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            t_claude = FakeTransport('claude', {SUP_SID})
            t_codex = FakeTransport('codex', {TGT_SID})
            transports = {'claude': t_claude, 'codex': t_codex}
            with store.transaction():
                store.trigger(task['id'], 'heartbeat', {})
            Scheduler(store, transport=transports, now=2000.0).tick()
            row = store.conn.execute("SELECT id, generation FROM executions WHERE task_id=?", (task['id'],)).fetchone()

            r1 = intervene(store, lambda rt: transports[rt], {
                'execution_id': row['id'], 'generation': row['generation'],
                'event_id': EVT_UUID_1, 'session_id': TGT_SID,
                'instruction': 'First instruction', 'reason': 'testing',
            })
            self.assertEqual(r1['status'], 'delivered')
            self.assertFalse(self.board_home.exists())

            with SharedBoardStore(self.board_home) as bstore:
                veto = bstore.veto(str(proj), 'opencode', 'oc-1', 'Pause edits until migration done', scope_key='migrations')
            with self.assertRaisesRegex(StoreError, veto['id']):
                intervene(store, lambda rt: transports[rt], {
                    'execution_id': row['id'], 'generation': row['generation'],
                    'event_id': EVT_UUID_2, 'session_id': TGT_SID,
                    'instruction': 'Blocked instruction', 'reason': 'testing',
                })
            self.assertFalse(any(c[0] == 'send' and c[3] == EVT_UUID_2 for c in t_codex.calls))

            with SharedBoardStore(self.board_home) as bstore:
                bstore.lift('operator', 'op-shell', veto['id'], 'Migration complete')
            r2 = intervene(store, lambda rt: transports[rt], {
                'execution_id': row['id'], 'generation': row['generation'],
                'event_id': EVT_UUID_3, 'session_id': TGT_SID,
                'instruction': 'Resumed instruction', 'reason': 'testing',
            })
            self.assertEqual(r2['status'], 'delivered')
        finally:
            store.close()

    def test_validated_board_project_identity_matches_optional_board_contract(self):
        base = Path(self.tmp.name).resolve()
        plain = base / 'plain'
        plain.mkdir()
        for kind in ('empty-directory', 'malformed-pointer'):
            ancestor = base / kind
            ancestor.mkdir()
            if kind == 'empty-directory':
                (ancestor / '.git').mkdir()
            else:
                (ancestor / '.git').write_text('gitdir: nonexistent\n')
            project = ancestor / 'project'
            project.mkdir()
            invalid = subprocess.run(['git', '-C', str(project), 'rev-parse', '--show-toplevel'], capture_output=True)
            self.assertNotEqual(invalid.returncode, 0)

        def git(*args):
            subprocess.run(['git', *map(str, args)], check=True, capture_output=True)

        repo = base / 'repo'
        git('init', '-q', repo)
        git('-C', repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '--allow-empty', '-qm', 'init')
        nested = repo / 'nested'
        nested.mkdir()
        explicit_file = nested / 'file.txt'
        explicit_file.write_text('fixture')
        linked = base / 'linked'
        git('-C', repo, 'worktree', 'add', '-qb', 'linked', linked)
        linked_nested = linked / 'nested'
        linked_nested.mkdir()
        custom = base / 'custom'
        metadata = base / 'metadata'
        git('init', '-q', '--separate-git-dir', metadata, custom)
        git('-C', custom, '-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '--allow-empty', '-qm', 'init')
        custom_linked = base / 'custom-linked'
        git('-C', custom, 'worktree', 'add', '-qb', 'linked', custom_linked)

        cases = [
            (plain, plain, plain), (base / 'absent', base / 'absent', base / 'absent'),
            (base / 'empty-directory/project', base / 'empty-directory/project', base / 'empty-directory/project'),
            (base / 'malformed-pointer/project', base / 'malformed-pointer/project', base / 'malformed-pointer/project'),
            (repo, repo, repo), (nested, repo, repo), (explicit_file, explicit_file, explicit_file),
            (linked, repo, repo), (linked_nested, repo, repo),
            (custom, metadata, custom), (custom_linked, metadata, custom_linked),
        ]
        board = supervision_store._load_board_store_module()
        self.assertIsNotNone(board)
        for supplied, with_memory, standalone in cases:
            with self.subTest(path=supplied):
                self.assertEqual(board.canonical_project(supplied), str(with_memory))
                self.assertEqual(supervision_store.canonical_project_path(supplied), str(with_memory))
                with mock.patch.object(supervision_store, '_load_board_store_module', return_value=board), \
                        mock.patch.object(board, '_load_memory_project_root', return_value=None):
                    self.assertEqual(board.canonical_project(supplied), str(standalone))
                    self.assertEqual(supervision_store.canonical_project_path(supplied), str(standalone))
                with mock.patch.object(supervision_store, '_load_board_store_module', return_value=None):
                    self.assertEqual(supervision_store.canonical_project_path(supplied), str(standalone))
                    self.assertEqual(control_module._canonical_project_fallback(supplied), str(standalone))

    def _assert_malformed_marker_veto(self, marker_kind):
        ancestor = Path(self.tmp.name).resolve() / 'invalid-ancestor'
        ancestor.mkdir()
        if marker_kind == 'empty-directory':
            (ancestor / '.git').mkdir()
        else:
            (ancestor / '.git').write_text('gitdir: nonexistent\n')
        project = ancestor / 'project'
        project.mkdir()
        self.assertNotEqual(subprocess.run(['git', '-C', str(project), 'rev-parse', '--show-toplevel'],
                                           capture_output=True).returncode, 0)
        with_companion = marker_kind == 'empty-directory'
        store = Store(Path(self.tmp.name) / 's3-validated-project')
        try:
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            ref = self._register_message(store, SUP_SID)
            spec = self._task_spec(ref, op_sid=SUP_SID, board_project=str(project))
            module = supervision_store._load_board_store_module() if with_companion else None
            with mock.patch.object(supervision_store, '_load_board_store_module', return_value=module):
                self.assertEqual(store.preview_task(spec)['board_project'], str(project))
                task = store.create_task(spec, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            self.assertEqual(task['board_project'], str(project))
            # Earlier versions could persist the invalid ancestor itself. The original child is
            # lost, so an unrelated update must preserve it and the operator must name the child.
            payload = json.loads(store.conn.execute('SELECT payload FROM tasks WHERE id=?', (task['id'],)).fetchone()[0])
            payload['board_project'] = str(ancestor)
            with store.transaction():
                store.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), task['id']))
            with mock.patch.object(supervision_store, 'canonical_project_path', side_effect=AssertionError('unexpected resolution')):
                task = store.update_task({'id': task['id'], 'revision': task['revision'], 'changes': {'instruction': 'Continue item A.'}})
            self.assertEqual(task['board_project'], str(ancestor))
            with mock.patch.object(supervision_store, '_load_board_store_module', return_value=module):
                task = store.update_task({'id': task['id'], 'revision': task['revision'], 'changes': {'board_project': str(project)}})
            self.assertEqual(task['board_project'], str(project))
            transports = {'claude': FakeTransport('claude', {SUP_SID}), 'codex': FakeTransport('codex', {TGT_SID})}
            with store.transaction():
                store.trigger(task['id'], 'heartbeat', {})
            Scheduler(store, transport=transports, now=2000.0).tick()
            row = store.conn.execute('SELECT id, generation FROM executions WHERE task_id=?', (task['id'],)).fetchone()
            data = {'execution_id': row['id'], 'generation': row['generation'], 'session_id': TGT_SID,
                    'instruction': 'Continue item A.', 'reason': 'project gate test'}
            with mock.patch.object(control_module, '_load_board_store_module', return_value=module):
                self.assertEqual(intervene(store, lambda rt: transports[rt], data | {'event_id': EVT_UUID_1})['status'], 'delivered')
                self.assertFalse(self.board_home.exists())
                with SharedBoardStore(self.board_home) as board:
                    veto = board.veto(str(project), 'opencode', 'oc-1', 'Pause pending migration', scope_key='project')
                with self.assertRaisesRegex(StoreError, veto['id']):
                    intervene(store, lambda rt: transports[rt], data | {'event_id': EVT_UUID_2})
                self.assertFalse(any(c[0] == 'send' and c[3] == EVT_UUID_2 for c in transports['codex'].calls))
                with SharedBoardStore(self.board_home) as board:
                    board.lift('operator', 'op-shell', veto['id'], 'Migration complete')
                self.assertEqual(intervene(store, lambda rt: transports[rt], data | {'event_id': EVT_UUID_3})['status'], 'delivered')
            task = store.update_task({'id': task['id'], 'revision': task['revision'], 'changes': {'board_project': None}})
            self.assertNotIn('board_project', task)
        finally:
            store.close()

    def test_empty_git_directory_does_not_redirect_board_veto(self):
        self._assert_malformed_marker_veto('empty-directory')

    def test_malformed_git_pointer_does_not_redirect_standalone_board_veto(self):
        self._assert_malformed_marker_veto('malformed-pointer')

    def test_dashboard_operator_channel_park_reactivation_and_no_board_mirroring(self):
        store = Store(Path(self.tmp.name) / 's3-dash')
        try:
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'codex', 'session_id': SUP_SID}, 'targets': [{'runtime': 'claude', 'session_id': TGT_SID}]})
            entry = store.record_dashboard_mandate_message('Complete item A cleanly with tokens limit.')
            task = store.create_task(
                self._task_spec(entry['ref'], op_sid='dashboard', op_channel={'kind': 'dashboard'}),
                baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE},
            )
            self.assertEqual(task['operator_channel'], {'kind': 'dashboard'})
            with store.transaction():
                park_id = store._park_insert(task, {
                    'reason': 'operator-input',
                    'request': {'questions': [{'matter': 'Choose path', 'options': ['A', 'B'], 'recommendation': 'A'}],
                                'completed': 'Waiting on choice', 'cites': []},
                }, None, 'supervisor')
                store.conn.execute("UPDATE parks SET status='parked',effective_at=? WHERE id=?", (3000.0, park_id))
            t_codex = FakeTransport('codex', {SUP_SID})
            t_claude = FakeTransport('claude', {TGT_SID})
            Scheduler(store, transport={'codex': t_codex, 'claude': t_claude}, now=3005.0).tick()

            park = dict(store.conn.execute('SELECT * FROM parks WHERE id=?', (park_id,)).fetchone())
            self.assertEqual(park['question_id'], 'dashboard:' + park_id)
            self.assertFalse(any(c[0] == 'send' for c in t_codex.calls + t_claude.calls))
            self.assertFalse(self.board_home.exists())

            with self.assertRaisesRegex(StoreError, 'dashboard'):
                send_notice(store, lambda rt: {'codex': t_codex, 'claude': t_claude}[rt], {
                    'task_id': task['id'], 'session_id': 'dashboard', 'text': 'nope',
                })

            reply = store.record_dashboard_operator_reply(task['id'], park_id, 'Choose option A and continue.')
            self.assertEqual(reply['status'], 'active')
            self.assertTrue(reply['ref'].startswith('op-'))
            self.assertEqual(store.task(task['id'])['status'], 'active')
            triggers = store.pending_triggers(task['id'])
            self.assertTrue(any(tr['kind'] == 'operator-message' and tr.get('source') == 'dashboard' for tr in triggers))
        finally:
            store.close()

    def test_supports_interrupt_false_and_shipped_transports_declare_flag(self):
        for runtime in ('claude', 'codex'):
            mod_path = ROOT / runtime / 'supervision/transport.py'
            spec = importlib.util.spec_from_file_location('check_' + runtime + '_tr', mod_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self.assertIs(getattr(mod.NativeTransport, 'supports_interrupt', None), True)

        store = Store(Path(self.tmp.name) / 's3-no-int')
        try:
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'codex', 'session_id': SUP_SID}, 'targets': [{'runtime': 'claude', 'session_id': TGT_SID}]})
            ref = self._register_message(store, SUP_SID)
            task = store.create_task(self._task_spec(ref, op_sid=SUP_SID, unit='tokens'), baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            t_sup = FakeTransport('codex', {SUP_SID})
            t_tgt = FakeTransport('claude', {TGT_SID}, supports_interrupt=False)
            t_tgt.states[TGT_SID]['status'] = 'active'
            t_tgt.states[TGT_SID]['turns'] = [{'id': 'run-1', 'status': 'inProgress', 'started_at': 100}]
            t_tgt.states[TGT_SID]['usage'] = {'total': 6000, 'input': 4500, 'cached_input': 0, 'output': 1500}
            sched = Scheduler(store, transport={'codex': t_sup, 'claude': t_tgt}, now=4000.0)
            sched.tick()
            audits = [dict(r) for r in store.conn.execute("SELECT details FROM audit WHERE action='turn-interrupt'").fetchall()]
            self.assertEqual(len(audits), 1)
            detail = json.loads(audits[0]['details'])
            self.assertEqual(detail['status'], 'continues')
            self.assertIn('does not support turn interruption', detail['reason'])
            self.assertFalse(any(c[0] == 'interrupt' for c in t_tgt.calls))
        finally:
            store.close()

    def test_dual_runtime_cron_and_review_launch_vs_deliver(self):
        store = Store(Path(self.tmp.name) / 's3-cron')
        try:
            codex_bin = Path(self.tmp.name) / 'codex'
            claude_bin = Path(self.tmp.name) / 'claude'
            for exe in (codex_bin, claude_bin):
                exe.write_text('#!/bin/sh\necho ok\n')
                exe.chmod(0o755)
            transports = {
                'claude': FakeTransport('claude', {SUP_SID}),
                'codex': FakeTransport('codex', {TGT_SID}),
            }
            crontabs = {'text': ''}

            def runner(cmd, input=None, **_kwargs):
                class Res:
                    returncode = 0
                    stdout = crontabs['text'] if cmd == ['crontab', '-l'] else ''
                    stderr = ''
                if cmd == ['crontab', '-']:
                    crontabs['text'] = input
                return Res()

            cron = Cron(store.root, cli_path=str(SUPERVISION_DIR / 'cli.py'), runner=runner)
            res = activate(
                store,
                lambda rt: transports[rt],
                {'id': 'lead', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                cron=cron,
                codex_path=str(codex_bin),
                claude_path=str(claude_bin),
            )
            self.assertIn('--codex-path', res['cron']['crontab'])
            self.assertIn('--claude-path', res['cron']['crontab'])
            out = deactivate_owned(cli_path=str(SUPERVISION_DIR / 'cli.py'), runner=runner)
            self.assertIn(str(store.root), out['state_dirs'])
            self.assertEqual(crontabs['text'], '')

            store.bind({'id': 'lead2', 'supervisor': {'runtime': 'claude', 'session_id': OTHER_SUP}, 'targets': [{'runtime': 'codex', 'session_id': OTHER_TGT}]})
            t_other_sup = FakeTransport('claude', {OTHER_SUP})
            t_other_tgt = FakeTransport('codex', {OTHER_TGT})
            transports_other = {'claude': t_other_sup, 'codex': t_other_tgt}
            ref = self._register_message(store, OTHER_SUP)
            spec = self._task_spec(ref, task_id='rev-task', supervisor_id='lead2', target_ids=[OTHER_TGT], op_sid=OTHER_SUP)
            task = store.create_task(spec, baseline={OTHER_SUP: ZERO_USAGE, OTHER_TGT: ZERO_USAGE})
            rev_script = Path(self.tmp.name) / 'fake_review.py'
            rev_script.write_text(
                "import json, sys\nfrom pathlib import Path\n"
                "d = Path(sys.argv[1])\n"
                f"(d / 'verdict.json').write_text(json.dumps({{'on_shortest_path': False, 'shortest_path': 'run check', 'cut': [], 'touches_operator': False, 'target': '{OTHER_TGT}', 'intervention': 'Focus now', 'question': None}}))\n"
            )
            os.environ['PA2S_SUPERVISION_REVIEW_COMMAND'] = json.dumps([sys.executable, str(rev_script)])
            with store.transaction():
                rev_id = store.review_request(task['id'], 'convergence', 'step-bound')
            entry = dict(store.conn.execute('SELECT * FROM reviews WHERE id=?', (rev_id,)).fetchone())
            binding = store.binding('lead2')
            pid = review.launch(store, entry, task, binding, str(codex_bin), str(claude_bin), 5000.0)
            self.assertIsNotNone(pid)
            saved_override = os.environ.pop('PA2S_SUPERVISION_REVIEW_COMMAND')
            try:
                cmd_built = review.command(binding['runtime'], store.root / 'reviews' / rev_id, 'prompt', str(codex_bin), str(claude_bin))
                self.assertEqual(cmd_built[0], str(claude_bin))
            finally:
                os.environ['PA2S_SUPERVISION_REVIEW_COMMAND'] = saved_override
            updated = dict(store.conn.execute('SELECT * FROM reviews WHERE id=?', (rev_id,)).fetchone())
            verdict = review.collect(store, updated, task, 5001.0)
            review.apply_convergence(store, updated, task, verdict, 5001.0)
            # Populate target observation so review.deliver sees an idle empty-queue target on its runtime
            Scheduler(store, transport=transports_other, now=5001.5)._observe()
            deliv_state = review.deliver(store, lambda rt: transports_other[rt], task, 5002.0)
            self.assertEqual(deliv_state, 'queued')
            self.assertTrue(any(c[:3] == ('send', 'codex', OTHER_TGT) for c in t_other_tgt.calls))
        finally:
            store.close()

    def test_worktree_board_veto_fallback_and_fail_closed_cases(self):
        main_repo = Path(self.tmp.name) / 'repo-main'
        wt_repo = Path(self.tmp.name) / 'repo-wt'
        main_repo.mkdir()
        subprocess.run(['git', '-C', str(main_repo), 'init'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'config', 'user.email', 'test@example.com'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'config', 'user.name', 'Test'], check=True, capture_output=True)
        (main_repo / 'README.md').write_text('hi\n')
        subprocess.run(['git', '-C', str(main_repo), 'add', 'README.md'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'commit', '-m', 'init'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'worktree', 'add', '-b', 'wt-branch', str(wt_repo)], check=True, capture_output=True)

        store = Store(Path(self.tmp.name) / 's3-wt-veto')
        try:
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            ref = self._register_message(store, SUP_SID)
            task = store.create_task(self._task_spec(ref, op_sid=SUP_SID, board_project=str(wt_repo)), baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            t_claude = FakeTransport('claude', {SUP_SID})
            t_codex = FakeTransport('codex', {TGT_SID})
            transports = {'claude': t_claude, 'codex': t_codex}
            with store.transaction():
                store.trigger(task['id'], 'heartbeat', {})
            Scheduler(store, transport=transports, now=6000.0).tick()
            row = store.conn.execute("SELECT id, generation FROM executions WHERE task_id=?", (task['id'],)).fetchone()

            # Veto recorded against main repo blocks intervention for task referencing linked worktree
            with SharedBoardStore(self.board_home) as bstore:
                veto = bstore.veto(str(main_repo), 'codex', 'cx-1', 'Worktree shares main veto', scope_key='all')

            # Both normal board-module path and module-is-None supervision-only fallback catch worktree veto
            with self.assertRaisesRegex(StoreError, veto['id']):
                intervene(store, lambda rt: transports[rt], {
                    'execution_id': row['id'], 'generation': row['generation'],
                    'event_id': EVT_UUID_1, 'session_id': TGT_SID, 'instruction': 'Blocked', 'reason': 'wt veto',
                })
            with mock.patch.object(control_module, '_load_board_store_module', return_value=None):
                with self.assertRaisesRegex(StoreError, veto['id']):
                    intervene(store, lambda rt: transports[rt], {
                        'execution_id': row['id'], 'generation': row['generation'],
                        'event_id': EVT_UUID_2, 'session_id': TGT_SID, 'instruction': 'Blocked fallback', 'reason': 'wt veto',
                    })

            # Lift veto -> both fallback SQL (with clean entries schema!) and normal path succeed
            with SharedBoardStore(self.board_home) as bstore:
                bstore.lift('operator', 'op-shell', veto['id'], 'Lifted')
            with mock.patch.object(control_module, '_load_board_store_module', return_value=None):
                r_ok = intervene(store, lambda rt: transports[rt], {
                    'execution_id': row['id'], 'generation': row['generation'],
                    'event_id': EVT_UUID_2, 'session_id': TGT_SID, 'instruction': 'Clean fallback', 'reason': 'lifted',
                })
                self.assertEqual(r_ok['status'], 'delivered')

            # Corrupt board DB fails closed in both paths
            db_file = self.board_home / 'board.sqlite3'
            db_file.write_text('not a sqlite database')
            with self.assertRaisesRegex(StoreError, 'unreadable'):
                intervene(store, lambda rt: transports[rt], {
                    'execution_id': row['id'], 'generation': row['generation'],
                    'event_id': EVT_UUID_3, 'session_id': TGT_SID, 'instruction': 'Corrupt', 'reason': 'corrupt',
                })
            with mock.patch.object(control_module, '_load_board_store_module', return_value=None):
                with self.assertRaisesRegex(StoreError, 'unreadable'):
                    intervene(store, lambda rt: transports[rt], {
                        'execution_id': row['id'], 'generation': row['generation'],
                        'event_id': EVT_UUID_3, 'session_id': TGT_SID, 'instruction': 'Corrupt fallback', 'reason': 'corrupt',
                    })

            # Dangling symlink fails closed in fallback path
            db_file.unlink()
            db_file.symlink_to(Path(self.tmp.name) / 'nonexistent-target')
            with mock.patch.object(control_module, '_load_board_store_module', return_value=None):
                with self.assertRaisesRegex(StoreError, 'symlink'):
                    intervene(store, lambda rt: transports[rt], {
                        'execution_id': row['id'], 'generation': row['generation'],
                        'event_id': EVT_UUID_4, 'session_id': TGT_SID, 'instruction': 'Symlink', 'reason': 'symlink',
                    })
        finally:
            store.close()

    def test_cli_cross_runtime_edge_cases_and_allowance_all_spenders(self):
        store = Store(Path(self.tmp.name) / 's3-cli-edges')
        try:
            # Invalid target_runtimes keys refused
            with self.assertRaisesRegex(StoreError, 'unknown target session IDs'):
                store.bind({'id': 'bad', 'runtime': 'claude', 'session_id': SUP_SID, 'target_ids': [TGT_SID], 'target_runtimes': {OTHER_TGT: 'codex'}})

            # Target_runtimes dict format works cleanly
            binding = store.bind({
                'id': 'lead',
                'runtime': 'claude',
                'session_id': SUP_SID,
                'target_ids': [TGT_SID],
                'target_runtimes': {TGT_SID: 'codex'},
            })
            self.assertEqual(binding['participant_runtimes'], {SUP_SID: 'claude', TGT_SID: 'codex'})

            # Contradicting participant runtime in operator_channel or operator_runtime refused
            ref = self._register_message(store, SUP_SID)
            with self.assertRaisesRegex(StoreError, 'contradicts'):
                store.create_task(self._task_spec(ref, op_sid=SUP_SID, op_channel={'kind': 'session', 'runtime': 'codex', 'session_id': SUP_SID}),
                                  baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})

            # operator_runtime routes external operator session to codex while supervisor is claude
            t_claude = FakeTransport('claude', {SUP_SID})
            t_codex = FakeTransport('codex', {TGT_SID, OP_SID})
            now = time.time() + 10.0
            t_codex.states[OP_SID]['messages'] = [{'id': 'op-m1', 'turn_id': 't0', 'at': now + 1, 'text': 'Finish item A cleanly.'}]
            transports = {'claude': t_claude, 'codex': t_codex}
            t_for = lambda b: transports[b['runtime']]

            scan = supervision_cli.registry_scan(store, t_for, {'supervisor_id': 'lead', 'operator_session_id': OP_SID, 'operator_runtime': 'codex'})
            self.assertIn(OP_SID, scan['sessions'])
            self.assertTrue(any(c[:3] == ('observe', 'codex', OP_SID) for c in t_codex.calls))
            op_ref = scan['registry'][0]['ref']

            # Null operator_runtime falls back safely; conflicted dashboard operator_session_id rejects BEFORE baseline transport calls
            before_calls = len(t_claude.calls) + len(t_codex.calls)
            with self.assertRaisesRegex(StoreError, 'operator_session_id cannot name a session'):
                supervision_cli.create_task(store, t_for, self._task_spec(op_ref, op_sid=OP_SID, op_channel={'kind': 'dashboard'}))
            self.assertEqual(len(t_claude.calls) + len(t_codex.calls), before_calls)

            proj = Path(self.tmp.name) / 'proj-clr'
            proj.mkdir()
            spec = self._task_spec(op_ref, op_sid=OP_SID, board_project=str(proj))
            spec['operator_runtime'] = 'codex'
            created = supervision_cli.create_task(store, t_for, spec)
            self.assertEqual(created['operator_channel'], {'kind': 'session', 'runtime': 'codex', 'session_id': OP_SID})
            self.assertIn('board_project', created)

            # update_task with board_project=None clears board_project cleanly
            updated = store.update_task({'id': created['id'], 'revision': created['revision'], 'changes': {'board_project': None}})
            self.assertNotIn('board_project', updated)

            # Cross-runtime transport_read, session_read, refresh_task, notice, reconcile_intervention, reconcile_execution
            supervision_cli.refresh_task(store, t_for, created['id'])
            tr_tgt = transport_read(store, lambda rt: transports[rt], {'supervisor_id': 'lead', 'session_id': TGT_SID})
            self.assertEqual(tr_tgt['session_id'], TGT_SID)
            self.assertTrue(any(c[:3] == ('read', 'codex', TGT_SID) for c in t_codex.calls))

            with store.transaction():
                store.trigger(created['id'], 'heartbeat', {})
            Scheduler(store, transport=transports, now=now + 100.0).tick()
            row = store.conn.execute("SELECT id, generation FROM executions WHERE task_id=?", (created['id'],)).fetchone()
            sr = session_read(store, lambda rt: transports[rt], {'execution_id': row['id'], 'generation': row['generation'], 'session_id': TGT_SID})
            self.assertEqual(sr['authorized_root'], TGT_SID)
            send_notice(store, lambda rt: transports[rt], {'task_id': created['id'], 'session_id': OP_SID, 'text': 'Notice to codex operator'})
            self.assertTrue(any(c[:3] == ('send', 'codex', OP_SID) for c in t_codex.calls))

            # Intervention reconcile routes to target runtime (codex)
            rec_int_res = intervene(store, lambda rt: transports[rt], {
                'execution_id': row['id'], 'generation': row['generation'], 'event_id': EVT_UUID_2,
                'session_id': TGT_SID, 'instruction': 'Reconcile target', 'reason': 'testing',
            })
            self.assertEqual(rec_int_res['status'], 'delivered')
            rec_int2 = reconcile_intervention(store, lambda rt: transports[rt], EVT_UUID_2)
            self.assertTrue(rec_int2['replayed'])

            with store.transaction():
                store.conn.execute("UPDATE executions SET status='uncertain' WHERE id=?", (row['id'],))
                store.conn.execute("UPDATE outbox SET status='uncertain' WHERE execution_id=?", (row['id'],))
            rec_exec = reconcile_execution(store, row['id'], transports)
            self.assertEqual(rec_exec['status'], 'delivered')

            # Exercise cli.main() routing with mocked native_transport across all cross-runtime commands
            def _native(_codex_path='codex', runtime='codex', _claude_path='claude', **_kw):
                return transports[runtime]

            cli_dir = str(Path(self.tmp.name) / 's3-cli-main')
            with mock.patch.object(supervision_cli, 'native_transport', side_effect=lambda *a, runtime='codex', **kw: transports[runtime]):
                t_claude.states[SUP_SID]['messages'] = [{'id': 'sup-m1', 'turn_id': 't0', 'at': now + 1, 'text': 'Finish item A cleanly.'}]
                import io
                from contextlib import redirect_stdout

                def run_cli_cmd(argv, payload=None):
                    buf = io.StringIO()
                    with mock.patch.object(sys, 'stdin', io.StringIO('' if payload is None else json.dumps(payload))), redirect_stdout(buf):
                        rc = supervision_cli.main(['--state-dir', cli_dir, *argv])
                    self.assertEqual(rc, 0, buf.getvalue())
                    return json.loads(buf.getvalue())['result']

                run_cli_cmd(['bind'], {'id': 'cli-lead', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                                       'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
                # Close previous task claim or use fresh target for task-create via cli.main
                cli_scan = run_cli_cmd(['registry-scan'], {'supervisor_id': 'cli-lead', 'operator_session_id': OP_SID, 'operator_runtime': 'codex'})
                cli_op_ref = cli_scan['registry'][0]['ref']
                store.task_state({'id': created['id'], 'revision': updated['revision'], 'action': 'cancel', 'reason': 'free target'})
                spec_cli = self._task_spec(cli_op_ref, task_id='cli-t1', supervisor_id='cli-lead', op_sid=OP_SID,
                                          op_channel={'kind': 'session', 'runtime': 'codex', 'session_id': OP_SID})
                dry = run_cli_cmd(['task-create', '--dry-run'], spec_cli)
                self.assertTrue(dry['dry_run'])
                created_cli = run_cli_cmd(['task-create'], spec_cli)
                run_cli_cmd(['observe', '--id', created_cli['id']])
                run_cli_cmd(['transport-read'], {'supervisor_id': 'cli-lead', 'session_id': TGT_SID})
                run_cli_cmd(['notice'], {'task_id': created_cli['id'], 'session_id': OP_SID, 'text': 'CLI notice'})

            # _measurable requires ALL spenders to report allowance on single-runtime codex task
            codex_store = Store(Path(self.tmp.name) / 's3-all-allow')
            try:
                codex_store.bind({'id': 'cx', 'runtime': 'codex', 'session_id': OTHER_SUP, 'target_ids': [OTHER_TGT]})
                cx_t = FakeTransport('codex', {OTHER_SUP, OTHER_TGT})
                cx_t.states[OTHER_TGT]['allowance'] = None
                observe_map = {'codex': cx_t}
                cx_t.states[OTHER_SUP]['messages'] = [{'id': 'm1', 'turn_id': 't0', 'at': time.time() + 10, 'text': 'Allow 10 percent.'}]
                cx_scan = supervision_cli.registry_scan(codex_store, lambda b: observe_map[b['runtime']], {'supervisor_id': 'cx'})
                cx_ref = cx_scan['registry'][0]['ref']
                with self.assertRaisesRegex(StoreError, 'every spending session'):
                    codex_store.create_task({
                        'id': 'allow-1', 'supervisor_id': 'cx', 'target_ids': [OTHER_TGT], 'mode': 'completion',
                        'operator_session_id': OTHER_SUP, 'instruction': 'Finish', 'scope': 'Repo',
                        'acceptance': [{'text': 'Done', 'owner': OTHER_TGT}], 'statements': [cx_ref],
                        'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10, 'cites': [cx_ref]}},
                    }, baseline={OTHER_SUP: ZERO_USAGE, OTHER_TGT: ZERO_USAGE})
            finally:
                codex_store.close()
        finally:
            store.close()

    def test_v9161_hardening_invariants(self):
        import observe as observe_module
        import tempfile as _tf

        now = time.time()
        # 1. review.deliver() respects active board VETO (and unreadable board) and delivers after lift
        veto_root = Path(self.tmp.name) / 's3-review-veto'
        board_dir = Path(self.tmp.name) / 'board-rev'
        repo_dir = Path(self.tmp.name) / 'repo-rev'
        repo_dir.mkdir()
        subprocess.run(['git', 'init', '-q', str(repo_dir)], check=True)
        store = Store(veto_root)
        try:
            t_cc = FakeTransport('claude', {SUP_SID})
            t_cx = FakeTransport('codex', {TGT_SID})
            transports = {'claude': t_cc, 'codex': t_cx}
            store.bind({'id': 'b-rev', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                        'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            op = store.record_dashboard_mandate_message('Finish in 50000 tokens.')
            task = store.create_task({
                'id': 't-rev', 'supervisor_id': 'b-rev', 'mode': 'completion',
                'target_ids': [TGT_SID], 'operator_channel': {'kind': 'dashboard'},
                'operator_session_id': 'dashboard', 'instruction': 'Finish', 'scope': 'Repo',
                'board_project': str(repo_dir),
                'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'statements': [op['ref']],
                'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000, 'cites': [op['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            with SharedBoardStore(board_dir) as bstore:
                veto_entry = bstore.veto(str(repo_dir.resolve()), 'codex', TGT_SID, 'Hold review delivery')
            with store.transaction():
                store._state(task['id'], review_message={'review_id': 'r1', 'target': TGT_SID, 'text': 'Cut extra work.'})
            observe_module.observe_session(store, t_cx, TGT_SID, 'codex', now)
            t_cx.calls.clear()
            with mock.patch.dict(os.environ, {'PA2S_BOARD_HOME': str(board_dir)}):
                self.assertIsNone(review.deliver(store, lambda rt: transports[rt], store.task(task['id']), now=now))
                self.assertEqual(t_cx.calls, [])
                self.assertIsNotNone(store.counters(task['id'])['state'].get('review_message'))
                # Lift veto -> next deliver succeeds
                with SharedBoardStore(board_dir) as bstore:
                    bstore.lift('operator', 'op-1', veto_entry['id'], 'Resolved')
                res_deliv = review.deliver(store, lambda rt: transports[rt], store.task(task['id']), now=now)
                self.assertEqual(res_deliv, 'queued')
                self.assertTrue(any(c[:3] == ('send', 'codex', TGT_SID) for c in t_cx.calls))

            # 2. Observation tasks never schedule or deliver convergence interventions
            obs_task = store.create_task({
                'id': 't-obs', 'supervisor_id': 'b-rev', 'mode': 'observation',
                'target_ids': [TGT_SID], 'operator_channel': {'kind': 'dashboard'},
                'operator_session_id': 'dashboard', 'instruction': 'Observe', 'scope': 'Repo',
                'acceptance': [{'text': 'Observe'}],
                'statements': [op['ref']],
                'limits': {'spend': {'unit': 'tokens', 'target': 100, 'ceiling': 200, 'cites': [op['ref']]}},
            })
            t_cx.states[TGT_SID]['usage'] = {'total': 150, 'input': 100, 'cached_input': 0, 'output': 50}
            observe_module.refresh(store, lambda b: transports[b['runtime']], [SUP_SID, TGT_SID], now + 5)
            self.assertEqual(store.conn.execute("SELECT count(*) FROM reviews WHERE task_id=?", (obs_task['id'],)).fetchone()[0], 0)
            with store.transaction():
                store._state(obs_task['id'], review_message={'review_id': 'r-obs', 'target': TGT_SID, 'text': 'Should not send'})
            self.assertEqual(review.deliver(store, lambda rt: transports[rt], store.task(obs_task['id']), now=now + 6), 'not-delivered')
            self.assertIsNone(store.counters(obs_task['id'])['state'].get('review_message'))

            # 3. _measurable refuses allowance_percent on single-runtime observation tasks missing allowance windows
            store.bind({'id': 'b-obs-cx', 'runtime': 'codex', 'session_id': OTHER_SUP, 'target_ids': [OTHER_TGT]})
            with self.assertRaisesRegex(StoreError, 'allowance window'):
                store.create_task({
                    'id': 't-obs-allow', 'supervisor_id': 'b-obs-cx', 'mode': 'observation',
                    'target_ids': [OTHER_TGT], 'operator_channel': {'kind': 'dashboard'},
                    'operator_session_id': 'dashboard', 'instruction': 'Observe', 'scope': 'Repo',
                    'acceptance': [{'text': 'Observe'}],
                    'statements': [op['ref']],
                    'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10, 'cites': [op['ref']]}},
                })
            store.task_state({'id': task['id'], 'revision': store.task(task['id'])['revision'], 'action': 'cancel', 'reason': 'release target'})
        finally:
            store.close()

        # 4. Cron preserves XDG_STATE_HOME and PA2S_BOARD_HOME, and dry_run refuses schema-2 cross-runtime
        with _tf.TemporaryDirectory() as td:
            cdir = Path(td) / 'cron-state'
            cli_fake = Path(td) / 'cli.py'
            cli_fake.write_text('#!/usr/bin/env python3\n')
            interp_fake = Path(td) / 'python3'
            interp_fake.write_text('#!/bin/sh\n')
            env_custom = {
                'HOME': str(Path(td) / 'h'),
                'XDG_STATE_HOME': str(Path(td) / 'xdg'),
                'PA2S_BOARD_HOME': str(Path(td) / 'board'),
                'PATH': os.environ.get('PATH', os.defpath),
            }
            cron_obj = Cron(cdir, cli_path=str(cli_fake), interpreter=str(interp_fake), env=env_custom)
            cmd = cron_obj.command()
            self.assertIn('XDG_STATE_HOME=', cmd)
            self.assertIn('PA2S_BOARD_HOME=', cmd)
            # Verify _owned_state & deactivate_owned accept those preserved vars
            from cron import _owned_state
            line_cmd = cmd.replace(' >/dev/null 2>&1', '')
            self.assertEqual(_owned_state(cmd, str(cli_fake), cron_obj.key), str(cdir.absolute()))

            s2_dir = Path(td) / 'schema2-dry'
            s2_db = s2_dir / 'state.sqlite3'
            s2_dir.mkdir(mode=0o700)
            with sqlite3.connect(s2_db) as s2c:
                s2c.executescript(
                    """
                    CREATE TABLE bindings (id TEXT PRIMARY KEY, runtime TEXT NOT NULL, session_id TEXT NOT NULL UNIQUE, target_ids TEXT NOT NULL, status TEXT NOT NULL, generation INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
                    CREATE TABLE tasks (id TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL REFERENCES bindings(id), status TEXT NOT NULL, revision INTEGER NOT NULL, generation INTEGER NOT NULL, next_run_at REAL NOT NULL, interval_seconds INTEGER, payload TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
                    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, entity_id TEXT NOT NULL, details TEXT NOT NULL);
                    INSERT INTO meta VALUES('ledger_path', '/tmp/unused.sqlite3');
                    PRAGMA user_version=2;
                    """
                )
            s2_db.chmod(0o600)
            s2_store = Store(s2_dir)
            try:
                with self.assertRaisesRegex(StoreError, 'schema 2'):
                    activate(s2_store, lambda rt: transports[rt], {'id': 'xr', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]}, cron=cron_obj, dry_run=True)
            finally:
                s2_store.close()

        # 5. UUID collision rejected on bind() and isolated in observe.refresh(key_by_runtime=True)
        col_store = Store(Path(self.tmp.name) / 's3-collision')
        try:
            col_store.bind({'id': 'b-cc', 'runtime': 'claude', 'session_id': SUP_SID, 'target_ids': [TGT_SID]})
            op_col = col_store.record_dashboard_mandate_message('Observe')
            col_store.create_task({
                'id': 't-col', 'supervisor_id': 'b-cc', 'mode': 'observation',
                'target_ids': [TGT_SID], 'operator_channel': {'kind': 'dashboard'},
                'operator_session_id': 'dashboard', 'instruction': 'Observe', 'scope': 'Repo',
                'acceptance': [{'text': 'Observe'}], 'statements': [op_col['ref']],
            })
            with self.assertRaisesRegex(StoreError, 'already bound under runtime'):
                col_store.bind({'id': 'b-cx', 'runtime': 'codex', 'session_id': OTHER_SUP, 'target_ids': [TGT_SID]})
            # Even with colliding extra_runtime in refresh(key_by_runtime=True), distinct runtimes stay isolated
            tr_cc = FakeTransport('claude', {SUP_SID, TGT_SID})
            tr_cx = FakeTransport('codex', {TGT_SID})
            tr_cx.states[TGT_SID]['usage'] = {'total': 999, 'input': 900, 'cached_input': 0, 'output': 99}
            tr_cc.states[TGT_SID]['usage'] = {'total': 11, 'input': 10, 'cached_input': 0, 'output': 1}
            seen_rt = observe_module.refresh(
                col_store,
                lambda b: {'claude': tr_cc, 'codex': tr_cx}[b['runtime']],
                [TGT_SID],
                now + 10,
                extra_runtime={TGT_SID: ('codex', tr_cx, now + 10)},
                key_by_runtime=True,
            )
            self.assertEqual(seen_rt[('claude', TGT_SID)]['snapshot']['usage']['total'], 11)
            self.assertEqual(seen_rt[('codex', TGT_SID)]['snapshot']['usage']['total'], 999)
        finally:
            col_store.close()

        # 6. Atomic replace_claims on failed task-update preserves existing claims + task-update baseline capture
        claim_root1 = Store(Path(self.tmp.name) / 's3-claim1')
        claim_root2 = Store(Path(self.tmp.name) / 's3-claim2')
        try:
            claim_root1.bind({'id': 'b1', 'runtime': 'codex', 'session_id': SUP_SID, 'target_ids': [TGT_SID, OTHER_TGT]})
            claim_root2.bind({'id': 'b2', 'runtime': 'codex', 'session_id': OTHER_SUP, 'target_ids': [OP_SID]})
            m1 = claim_root1.record_dashboard_mandate_message('Budget 50000')
            m2 = claim_root2.record_dashboard_mandate_message('Budget 50000')
            claim_root1.create_task({
                'id': 't1', 'supervisor_id': 'b1', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'T1', 'scope': 'Repo', 'acceptance': [{'text': 'A', 'owner': TGT_SID}],
                'statements': [m1['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000, 'cites': [m1['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            claim_root2.create_task({
                'id': 't2', 'supervisor_id': 'b2', 'mode': 'completion', 'target_ids': [OP_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'T2', 'scope': 'Repo', 'acceptance': [{'text': 'B', 'owner': OP_SID}],
                'statements': [m2['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000, 'cites': [m2['ref']]}},
            }, baseline={OTHER_SUP: ZERO_USAGE, OP_SID: ZERO_USAGE})
            # bind claim_root1 with OP_SID too via a separate task? No, test claim_root1 failing to add OP_SID via direct _claim or second root holding OTHER_TGT:
            claim_root2.bind({'id': 'b2b', 'runtime': 'codex', 'session_id': TGT_SID.replace('2', '6'), 'target_ids': [OTHER_TGT]})
            claim_root2.create_task({
                'id': 't2b', 'supervisor_id': 'b2b', 'mode': 'completion', 'target_ids': [OTHER_TGT],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'T2b', 'scope': 'Repo', 'acceptance': [{'text': 'B2', 'owner': OTHER_TGT}],
                'statements': [m2['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000, 'cites': [m2['ref']]}},
            }, baseline={TGT_SID.replace('2', '6'): ZERO_USAGE, OTHER_TGT: ZERO_USAGE})
            t1_now = claim_root1.task('t1')
            with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                claim_root1.update_task({
                    'id': 't1', 'revision': t1_now['revision'],
                    'changes': {'target_ids': [TGT_SID, OTHER_TGT], 'acceptance': [{'text': 'A', 'owner': TGT_SID}, {'text': 'B2', 'owner': OTHER_TGT}]},
                }, baseline={OTHER_TGT: ZERO_USAGE})
            # Existing claim on TGT_SID MUST still belong to claim_root1/t1
            holder = claim_root1.ledger().holder(TGT_SID)
            self.assertIsNotNone(holder)
            self.assertEqual(holder['task_id'], 't1')

            # Cancel t2b so OTHER_TGT is free, update t1 with baseline 1000 -> spend starts at 0 and hits ceiling at 51000
            claim_root2.task_state({'id': 't2b', 'revision': 1, 'action': 'cancel', 'reason': 'free'})
            t1_updated = claim_root1.update_task({
                'id': 't1', 'revision': t1_now['revision'],
                'changes': {'target_ids': [TGT_SID, OTHER_TGT], 'acceptance': [{'text': 'A', 'owner': TGT_SID}, {'text': 'B2', 'owner': OTHER_TGT}]},
            }, baseline={OTHER_TGT: {'total': 1000, 'input': 1000, 'cached_input': 0, 'output': 0}})
            with claim_root1.transaction():
                claim_root1.conn.execute(
                    'INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)',
                    (OTHER_TGT, 'codex', json.dumps({'usage': {'total': 52000, 'input': 52000, 'cached_input': 0, 'output': 0}, 'unknown': []}), None, now, None),
                )
            self.assertEqual(claim_root1.spend(t1_updated)['lower_bound'], 51000)
            self.assertTrue(any(l['limit'] == 'spend' for l in claim_root1.limits_reached(t1_updated, now)))
            claim_root1.task_state({'id': 't1', 'revision': t1_updated['revision'], 'action': 'cancel', 'reason': 'release target'})
        finally:
            claim_root1.close()
            claim_root2.close()

        # 7. Dashboard operator channel refuses challenging/native parks, native spoke does not reactivate dashboard task, and one-shot reactivates
        dash_root = Store(Path(self.tmp.name) / 's3-dash-rules')
        try:
            tr_dash_cc = FakeTransport('claude', {SUP_SID})
            tr_dash_cx = FakeTransport('codex', {TGT_SID})
            dash_map = {'claude': tr_dash_cc, 'codex': tr_dash_cx}
            dash_root.bind({'id': 'bd', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                            'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            md = dash_root.record_dashboard_mandate_message('One shot 50000 tokens.')
            t_one = dash_root.create_task({
                'id': 't-one', 'supervisor_id': 'bd', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'One shot', 'scope': 'Repo', 'interval_seconds': None,
                'acceptance': [{'text': 'Done', 'owner': TGT_SID}], 'statements': [md['ref']],
                'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000, 'cites': [md['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            Scheduler(dash_root, transport=dash_map, now=time.time() + 1).tick()
            with dash_root.transaction():
                chal_park = dash_root._park_insert(
                    dash_root.task('t-one'),
                    {'reason': 'operator-input', 'request': {'questions': [{'matter': 'Choose?', 'options': ['A', 'B'], 'recommendation': 'A'}], 'completed': 'Done', 'cites': []}},
                    None,
                    'supervisor',
                )
            with self.assertRaisesRegex(StoreError, 'challenge review'):
                dash_root.record_dashboard_operator_reply('t-one', chal_park, 'Too early')
            # Native operator message in supervisor session must NOT reactivate dashboard task
            tr_dash_cc.states[SUP_SID]['messages'] = [{'id': 'nat-1', 'turn_id': 't1', 'at': now + 2, 'text': 'Native resume attempt'}]
            observe_module.refresh(dash_root, lambda b: dash_map[b['runtime']], [SUP_SID, TGT_SID], now + 3)
            self.assertEqual(dash_root.task('t-one')['status'], 'blocked')
            # Move park to parked -> reply succeeds -> one-shot task claims a new execution
            with dash_root.transaction():
                dash_root.conn.execute("UPDATE parks SET status='parked' WHERE id=?", (chal_park,))
            dash_root.record_dashboard_operator_reply('t-one', chal_park, 'Option A approved')
            self.assertEqual(dash_root.task('t-one')['status'], 'active')
            # The store stamps real time; tick relative to the real clock so a slow machine cannot put the tick before the reply.
            Scheduler(dash_root, transport=dash_map, now=time.time() + 1).tick()
            self.assertEqual(dash_root.conn.execute("SELECT count(*) FROM executions WHERE task_id='t-one'").fetchone()[0], 2)
        finally:
            dash_root.close()

    def test_v9161_review_remediation_invariants(self):
        import cli as sup_cli
        import cron as cron_mod
        import observe as observe_module

        SUP_A = '77777777-7777-4777-8777-777777777777'
        TGT_A = '88888888-8888-4888-8888-888888888888'
        TGT_B = '99999999-9999-4999-8999-999999999999'
        EXT_SID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
        EXT_SUP = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
        now = time.time()

        # Findings 1–5 + 7 in one isolated store
        root1 = Path(self.tmp.name) / 's3-remed-1'
        board1 = Path(self.tmp.name) / 'board-remed-1'
        repo1 = Path(self.tmp.name) / 'repo-remed-1'
        repo1.mkdir()
        subprocess.run(['git', 'init', '-q', str(repo1)], check=True)
        store = Store(root1)
        try:
            t_cc = FakeTransport('claude', {SUP_A, EXT_SUP})
            t_cx = FakeTransport('codex', {TGT_A, TGT_B, EXT_SID})
            transports = {'claude': t_cc, 'codex': t_cx}
            b_def = {'id': 'b-rem', 'supervisor': {'runtime': 'claude', 'session_id': SUP_A},
                     'targets': [{'runtime': 'codex', 'session_id': TGT_A}, {'runtime': 'codex', 'session_id': TGT_B}]}
            store.bind(b_def)
            op = store.record_dashboard_mandate_message('Complete within 50000 tokens.')
            t_cc.states[SUP_A]['usage'] = dict(ZERO_USAGE)
            t_cx.states[TGT_A]['usage'] = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}
            t_cx.states[TGT_B]['usage'] = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}
            task = store.create_task({
                'id': 't-rem', 'supervisor_id': 'b-rem', 'mode': 'completion',
                'target_ids': [TGT_A], 'operator_channel': {'kind': 'dashboard'},
                'operator_session_id': 'dashboard', 'instruction': 'Remediate', 'scope': 'Repo',
                'board_project': str(repo1),
                'acceptance': [{'text': 'Done', 'owner': TGT_A}],
                'statements': [op['ref']],
                'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000, 'cites': [op['ref']]}},
            }, baseline={SUP_A: ZERO_USAGE, TGT_A: ZERO_USAGE})

            # Finding 1: cron.activate() failure on an already-active binding keeps preexisting binding/task active
            def failing_cron_runner(cmd, **kw):
                if '-l' in cmd:
                    return subprocess.CompletedProcess(cmd, 0, '', '')
                return subprocess.CompletedProcess(cmd, 1, '', 'crontab write failed')

            bad_cron = cron_mod.Cron(root1, runner=failing_cron_runner)
            with self.assertRaisesRegex(StoreError, 'cannot install crontab'):
                cron_mod.activate(store, lambda rt: transports[rt], b_def, cron=bad_cron, claude_path='/bin/sh')
            self.assertEqual(store.binding('b-rem')['status'], 'active')
            self.assertEqual(store.task('t-rem')['status'], 'active')
            self.assertEqual(store.ledger().holder(TGT_A)['task_id'], 't-rem')

            # Finding 2: actor="" error inside update_task leaves existing TGT_A claim untouched
            with self.assertRaisesRegex(StoreError, 'actor'):
                store.update_task({
                    'id': 't-rem', 'revision': store.task('t-rem')['revision'],
                    'actor': '',
                    'changes': {'target_ids': [TGT_B], 'acceptance': [{'text': 'Done B', 'owner': TGT_B}]},
                }, baseline={TGT_B: ZERO_USAGE})
            self.assertEqual(store.ledger().holder(TGT_A)['task_id'], 't-rem')

            # Finding 4 + 3 setup: TGT_A spends 49,999 tokens + pending vetoed review -> replace TGT_A with TGT_B
            with SharedBoardStore(board1) as bstore:
                veto_entry = bstore.veto(str(repo1.resolve()), 'codex', TGT_A, 'Hold A review')
            with store.transaction():
                store._state('t-rem', review_message={'review_id': 'rev-a', 'target': TGT_A, 'text': 'Stale A', 'generation': store.task('t-rem')['generation']})
            with mock.patch.dict(os.environ, {'PA2S_BOARD_HOME': str(board1)}):
                self.assertIsNone(review.deliver(store, lambda rt: transports[rt], store.task('t-rem'), now=now))

            t_cx.states[TGT_A]['usage'] = {'total': 49999, 'input': 49999, 'cached_input': 0, 'output': 0}
            observe_module.observe_session(store, t_cx, TGT_A, 'codex', now + 1)

            # Finding 7: cli.update_task_cli rejects foreign target BEFORE observing EXT_SID
            t_cx.states[EXT_SID]['messages'] = [{'id': 'leak-m1', 'turn_id': 't1', 'at': now + 2, 'text': 'Do not observe me'}]
            with self.assertRaisesRegex(StoreError, 'outside the exact binding'):
                sup_cli.update_task_cli(store, lambda b: transports[b['runtime']], {
                    'id': 't-rem', 'revision': store.task('t-rem')['revision'],
                    'changes': {'target_ids': [EXT_SID], 'acceptance': [{'text': 'Leak', 'owner': EXT_SID}]},
                })
            self.assertEqual(store.conn.execute('SELECT count(*) FROM messages WHERE session_id=?', (EXT_SID,)).fetchone()[0], 0)

            # Valid replacement of TGT_A -> TGT_B retires 49,999 and clears review_message
            updated = sup_cli.update_task_cli(store, lambda b: transports[b['runtime']], {
                'id': 't-rem', 'revision': store.task('t-rem')['revision'],
                'changes': {'target_ids': [TGT_B], 'acceptance': [{'text': 'Done B', 'owner': TGT_B}]},
            })
            self.assertIsNone(store.counters('t-rem')['state'].get('review_message'))

            # Lift veto + inject stale review_message targeting removed TGT_A -> review.deliver refuses
            with SharedBoardStore(board1) as bstore:
                bstore.lift('operator', 'op-1', veto_entry['id'], 'Lifted')
            with store.transaction():
                store._state('t-rem', review_message={'review_id': 'rev-a2', 'target': TGT_A, 'text': 'Should refuse', 'generation': updated['generation']})
            with mock.patch.dict(os.environ, {'PA2S_BOARD_HOME': str(board1)}):
                self.assertEqual(review.deliver(store, lambda rt: transports[rt], store.task('t-rem'), now=now + 3), 'not-delivered')
            self.assertFalse(any(c[:3] == ('send', 'codex', TGT_A) for c in t_cx.calls))

            # Post-removal spending on TGT_A (+5000) is NOT counted, while TGT_B (+10) reaches 50009 >= 50000 ceiling
            t_cx.states[TGT_A]['usage'] = {'total': 54999, 'input': 54999, 'cached_input': 0, 'output': 0}
            t_cx.states[TGT_B]['usage'] = {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0}
            observe_module.observe_session(store, t_cx, TGT_A, 'codex', now + 4)
            observe_module.observe_session(store, t_cx, TGT_B, 'codex', now + 4)
            spend_now = store.spend(store.task('t-rem'))
            self.assertEqual(spend_now['lower_bound'], 50009)
            self.assertTrue(any(l['limit'] == 'spend' for l in store.limits_reached(store.task('t-rem'), now + 4)))

            # Finding 5: CLI task-state resume is refused for dashboard parks (both challenging & parked)
            t_cc.states[SUP_A]['messages'] = [{'id': 'cli-r1', 'turn_id': 't1', 'at': now + 5, 'text': 'Resume via CLI'}]
            observe_module.observe_session(store, t_cc, SUP_A, 'claude', now + 5)
            cli_ref = store.registry(SUP_A)[0]['ref']
            with store.transaction():
                pk_id = store._park_insert(
                    store.task('t-rem'),
                    {'reason': 'operator-input', 'request': {'questions': [{'matter': 'Choose?', 'options': ['A', 'B'], 'recommendation': 'A'}], 'completed': 'Done', 'cites': []}},
                    None,
                    'supervisor',
                )
            with self.assertRaisesRegex(StoreError, 'POST /api/supervision/park-reply'):
                store.task_state({'id': 't-rem', 'revision': store.task('t-rem')['revision'], 'action': 'resume', 'reason': 'cli bypass', 'cites': [cli_ref]})
            with store.transaction():
                store.conn.execute("UPDATE parks SET status='parked' WHERE id=?", (pk_id,))
            with self.assertRaisesRegex(StoreError, 'POST /api/supervision/park-reply'):
                store.task_state({'id': 't-rem', 'revision': store.task('t-rem')['revision'], 'action': 'resume', 'reason': 'cli bypass', 'cites': [cli_ref]})

            store.task_state({'id': 't-rem', 'revision': store.task('t-rem')['revision'], 'action': 'cancel', 'reason': 'cleanup'})
        finally:
            store.close()

        # Finding 6: schema-2 target UUID collision rejected on bind() + runtime-scoped message persistence on colliding UUID
        s2_root = Path(self.tmp.name) / 's2-col-target'
        _make_schema2_root(s2_root)
        s2_store = Store(s2_root)
        try:
            s2_store.bind({'id': 'b-s2-cc', 'runtime': 'claude', 'session_id': SUP_A, 'target_ids': [TGT_A]})
            with self.assertRaisesRegex(StoreError, 'already bound under runtime claude'):
                s2_store.bind({'id': 'b-s2-cx', 'runtime': 'codex', 'session_id': TGT_B, 'target_ids': [TGT_A]})
        finally:
            s2_store.close()

        msg_root = Path(self.tmp.name) / 's3-msg-iso'
        m_store = Store(msg_root)
        try:
            m_cc = FakeTransport('claude', {SUP_A})
            m_cx = FakeTransport('codex', {SUP_A})
            m_cc.states[SUP_A]['messages'] = [{'id': 'same-id', 'turn_id': 't1', 'at': now + 10, 'text': 'From claude'}]
            m_cx.states[SUP_A]['messages'] = [{'id': 'same-id', 'turn_id': 't1', 'at': now + 10, 'text': 'From codex'}]
            m_cc.states[SUP_A]['usage'] = ZERO_USAGE
            m_cx.states[SUP_A]['usage'] = {'total': 77, 'input': 77, 'cached_input': 0, 'output': 0}
            observe_module.refresh(
                m_store,
                lambda b: {'claude': m_cc, 'codex': m_cx}[b['runtime']],
                [SUP_A],
                now + 10,
                extra_runtime={SUP_A: ('claude', m_cc, None)},
                key_by_runtime=True,
            )
            observe_module.refresh(
                m_store,
                lambda b: {'claude': m_cc, 'codex': m_cx}[b['runtime']],
                [SUP_A],
                now + 11,
                extra_runtime={SUP_A: ('codex', m_cx, None)},
                key_by_runtime=True,
            )
            rows = m_store.conn.execute('SELECT id, text FROM messages WHERE session_id=? ORDER BY id', (SUP_A,)).fetchall()
            self.assertEqual([(r['id'], r['text']) for r in rows], [('claude:same-id', 'From claude'), ('same-id', 'From codex')])
            self.assertEqual(m_store.session(SUP_A, runtime='claude')['usage']['total'], 0)
            self.assertEqual(m_store.session(SUP_A, runtime='codex')['usage']['total'], 77)
        finally:
            m_store.close()

        # Finding 8: stale/missing allowance snapshots refused by _measurable()
        allow_root = Path(self.tmp.name) / 's3-allow-stale'
        a_store = Store(allow_root)
        try:
            a_cx = FakeTransport('codex', {SUP_A, TGT_A})
            a_cx.states[SUP_A]['usage'] = ZERO_USAGE
            a_cx.states[TGT_A]['usage'] = ZERO_USAGE
            a_store.bind({'id': 'b-alw', 'runtime': 'codex', 'session_id': SUP_A, 'target_ids': [TGT_A]})
            observe_module.refresh(a_store, lambda b: a_cx, [SUP_A, TGT_A], now + 20, extra_runtime=('codex', a_cx, None))
            # Clear allowance without marking unknown -> stale prior allowance is cleared cleanly and _measurable refuses
            a_cx.states[TGT_A]['allowance'] = None
            observe_module.refresh(a_store, lambda b: a_cx, [SUP_A, TGT_A], now + 21, extra_runtime=('codex', a_cx, None))
            mop = a_store.record_dashboard_mandate_message('10 percent')
            with self.assertRaisesRegex(StoreError, 'allowance window'):
                a_store.create_task({
                    'id': 't-alw1', 'supervisor_id': 'b-alw', 'mode': 'observation', 'target_ids': [TGT_A],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Observe', 'scope': 'Repo', 'acceptance': [{'text': 'Observe'}],
                    'statements': [mop['ref']],
                    'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10, 'cites': [mop['ref']]}},
                })
            # Restore allowance then fail a read (stale_since set) -> _measurable still refuses
            a_cx.states[TGT_A]['allowance'] = {'used_percent': 10, 'resets_at': now + 3600, 'at': now + 22}
            observe_module.refresh(a_store, lambda b: a_cx, [SUP_A, TGT_A], now + 22, extra_runtime=('codex', a_cx, None))
            a_cx.root_ids.remove(TGT_A)
            observe_module.refresh(a_store, lambda b: a_cx, [SUP_A, TGT_A], now + 23, extra_runtime=('codex', a_cx, None))
            with self.assertRaisesRegex(StoreError, 'allowance window'):
                a_store.create_task({
                    'id': 't-alw2', 'supervisor_id': 'b-alw', 'mode': 'observation', 'target_ids': [TGT_A],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Observe', 'scope': 'Repo', 'acceptance': [{'text': 'Observe'}],
                    'statements': [mop['ref']],
                    'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10, 'cites': [mop['ref']]}},
                })
        finally:
            a_store.close()

    def test_v9161_m3_exclusivity_atomicity_reviews_workers_allowance_upgrade(self):
        import observe as observe_module
        import store as store_module

        # 1. Park -> pause -> block/resume exclusivity + paused-dashboard park resume
        ex_dir = Path(self.tmp.name) / 's3-m3-excl'
        ex_store = Store(ex_dir)
        try:
            b1 = ex_store.bind({'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                                'targets': [{'runtime': 'codex', 'session_id': TGT_SID}, {'runtime': 'codex', 'session_id': OTHER_TGT}]})
            ex_store.bind({'id': 'b2', 'supervisor': {'runtime': 'claude', 'session_id': OTHER_SUP},
                           'targets': [{'runtime': 'codex', 'session_id': OTHER_TGT}, {'runtime': 'codex', 'session_id': TGT_SID}]})
            m1 = ex_store.record_dashboard_mandate_message('1000 tokens')
            with mock.patch.object(store_module.time, 'time', return_value=100.0):
                ex_store.create_task({
                    'id': 't1', 'supervisor_id': 'b1', 'mode': 'completion', 'target_ids': [TGT_SID],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                    'statements': [m1['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m1['ref']]}},
                }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
                ex_store.create_task({
                    'id': 't2', 'supervisor_id': 'b2', 'mode': 'completion', 'target_ids': [OTHER_TGT],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Work 2', 'scope': 'Repo', 'acceptance': [{'text': 'Done 2', 'owner': OTHER_TGT}],
                    'statements': [m1['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m1['ref']]}},
                }, baseline={OTHER_SUP: ZERO_USAGE, OTHER_TGT: ZERO_USAGE})
            ex_store.task_state({'id': 't2', 'revision': ex_store.task('t2')['revision'], 'action': 'pause', 'reason': 'hold'})
            # Park t1 -> blocked, then pause t1 -> releases TGT_SID so t2 can claim TGT_SID
            with ex_store.transaction():
                park_id = ex_store.park('t1', 'operator-input', [{'matter': 'Proceed?', 'options': ['Yes', 'No'], 'recommendation': 'Yes'}], 'half')
            self.assertEqual(ex_store.task('t1')['status'], 'blocked')
            ex_store.task_state({'id': 't1', 'revision': ex_store.task('t1')['revision'], 'action': 'pause', 'reason': 'yield'})
            ex_store.update_task({
                'id': 't2', 'revision': ex_store.task('t2')['revision'],
                'changes': {'target_ids': [TGT_SID], 'acceptance': [{'text': 'Done 2', 'owner': TGT_SID}]},
            }, baseline={TGT_SID: ZERO_USAGE})
            ex_store.task_state({'id': 't2', 'revision': ex_store.task('t2')['revision'], 'action': 'resume', 'reason': 'claim'})
            # While t2 holds TGT_SID, resuming or blocking t1 refuses via claim exclusivity
            with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                ex_store.task_state({'id': 't1', 'revision': ex_store.task('t1')['revision'], 'action': 'resume', 'reason': 'conflict'})
            with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                ex_store.task_state({
                    'id': 't1', 'revision': ex_store.task('t1')['revision'], 'action': 'block', 'reason': 'conflict',
                    'remaining': ['Proceed?'],
                    'park': {'reason': 'operator-input', 'completed': 'half', 'cites': [m1['ref']],
                             'questions': [{'matter': 'Proceed?', 'options': ['Yes', 'No'], 'recommendation': 'Yes'}]},
                })
            # Release TGT_SID from t2 (cancel t2 so OTHER_TGT is also free later) -> resuming dashboard t1 with open park enters 'blocked' and reclaims TGT_SID
            ex_store.task_state({'id': 't2', 'revision': ex_store.task('t2')['revision'], 'action': 'cancel', 'reason': 'done'})
            resumed = ex_store.task_state({'id': 't1', 'revision': ex_store.task('t1')['revision'], 'action': 'resume', 'reason': 'reclaim'})
            self.assertEqual(resumed['status'], 'blocked')
            self.assertEqual(ex_store.ledger().holder(TGT_SID)['task_id'], 't1')
            # Challenge park refuses dashboard reply until marked 'parked', then reply unblocks cleanly and keeps claim
            with self.assertRaisesRegex(StoreError, 'challenge review'):
                ex_store.record_dashboard_operator_reply('t1', park_id, 'Yes proceed')
            with ex_store.transaction():
                ex_store.conn.execute("UPDATE parks SET status='parked', effective_at=105.0 WHERE id=?", (park_id,))
            ex_store.record_dashboard_operator_reply('t1', park_id, 'Yes proceed')
            self.assertEqual(ex_store.task('t1')['status'], 'active')
            self.assertEqual(ex_store.ledger().holder(TGT_SID)['task_id'], 't1')

            # 2. Dual-DB atomicity on a failure inside the ledger's batch commit + detach rollback on it
            with mock.patch.object(ledger_module.Ledger, 'commit_claim_sets', side_effect=RuntimeError('boom')):
                with self.assertRaisesRegex(RuntimeError, 'boom'):
                    ex_store.detach({'id': 'b1', 'reason': 'atomic check'})
            self.assertEqual(ex_store.binding('b1')['status'], 'active')
            self.assertEqual(ex_store.task('t1')['status'], 'active')
            self.assertEqual(ex_store.ledger().holder(TGT_SID)['task_id'], 't1')

            with self.assertRaises(sqlite3.IntegrityError):
                with ex_store.transaction() as staged:
                    ex_store._stage_release(staged, ['t1'])
                    ex_store.conn.execute("INSERT INTO tasks(id) VALUES('t1')")
            self.assertEqual(ex_store.ledger().holder(TGT_SID)['task_id'], 't1')

            # 3. Convergence review fence invalidation & removed-target refusal
            with ex_store.transaction():
                rev_id = ex_store.review_request('t1', 'convergence', 'step-bound')
            with mock.patch.object(store_module.time, 'time', return_value=150.0):
                ex_store.update_task({
                    'id': 't1', 'revision': ex_store.task('t1')['revision'],
                    'changes': {'target_ids': [OTHER_TGT], 'acceptance': [{'text': 'Done', 'owner': OTHER_TGT}]},
                }, baseline={OTHER_TGT: ZERO_USAGE})
            rev_after = dict(ex_store.conn.execute('SELECT * FROM reviews WHERE id=?', (rev_id,)).fetchone())
            self.assertEqual(rev_after['status'], 'invalidated')
            inv_res = review.apply_convergence(ex_store, rev_after, ex_store.task('t1'), {
                'on_shortest_path': False, 'shortest_path': 'run check', 'cut': [], 'touches_operator': False,
                'target': OTHER_TGT, 'intervention': 'stale', 'question': None,
            }, 155.0)
            self.assertEqual(inv_res, {'effect': 'none'})
            # Simulate a running review whose verdict redirects a removed target -> returns {'effect': 'none'} without queueing
            with ex_store.transaction():
                rev2_id = ex_store.review_request('t1', 'convergence', 'step-bound-2')
                ex_store.conn.execute("UPDATE reviews SET status='running' WHERE id=?", (rev2_id,))
            r2_row = dict(ex_store.conn.execute('SELECT * FROM reviews WHERE id=?', (rev2_id,)).fetchone())
            rem_res = review.apply_convergence(ex_store, r2_row, ex_store.task('t1'), {
                'on_shortest_path': False, 'shortest_path': 'run check', 'cut': [], 'touches_operator': False,
                'target': TGT_SID, 'intervention': 'hi', 'question': None,
            }, 161.0)
            self.assertEqual(rem_res, {'effect': 'none'})
            self.assertIsNone(ex_store.counters('t1')['state'].get('review_message'))
            # Re-add TGT_SID at t=300 and check target_since window tracking (OTHER_TGT=150, TGT_SID=300)
            with mock.patch.object(store_module.time, 'time', return_value=300.0):
                t1_win = ex_store.update_task({
                    'id': 't1', 'revision': ex_store.task('t1')['revision'],
                    'changes': {'target_ids': [OTHER_TGT, TGT_SID]},
                }, baseline={TGT_SID: ZERO_USAGE})
            self.assertEqual(t1_win['target_since'][OTHER_TGT], 150.0)
            self.assertEqual(t1_win['target_since'][TGT_SID], 300.0)

            class WindowTransport(FakeTransport):
                def __init__(self, runtime, root_ids):
                    super().__init__(runtime, root_ids)
                    self.observed_since = []

                def observe(self, session_id, cursor=None, workers_since=None):
                    self.observed_since.append((session_id, workers_since))
                    return super().observe(session_id, cursor=cursor, workers_since=workers_since)

            t_cx = WindowTransport('codex', {TGT_SID, OTHER_TGT})
            t_cl = WindowTransport('claude', {SUP_SID})
            transports = {'codex': t_cx, 'claude': t_cl}
            Scheduler(ex_store, transport=transports, now=305.0)._observe()
            since_map = {sid: ws for sid, ws in t_cx.observed_since}
            self.assertEqual(since_map[OTHER_TGT], 150.0)
            self.assertEqual(since_map[TGT_SID], 300.0)

            # 5. Same-runtime Codex cli.update_task_cli observes spenders on switch to allowance_percent & missing allowance sets value=None + unknown
            alw_dir = Path(self.tmp.name) / 's3-m3-alw'
            alw_store = Store(alw_dir)
            try:
                sup_alw = '66666666-6666-4666-8666-666666666666'
                tgt_alw = '77777777-7777-4777-8777-777777777777'
                alw_store.bind({'id': 'b-alw', 'supervisor': {'runtime': 'codex', 'session_id': sup_alw},
                                'targets': [{'runtime': 'codex', 'session_id': tgt_alw}]})
                m_alw = alw_store.record_dashboard_mandate_message('15 allowance percent')
                alw_store.create_task({
                    'id': 't-alw', 'supervisor_id': 'b-alw', 'mode': 'observation', 'target_ids': [tgt_alw],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Observe', 'scope': 'Repo', 'acceptance': [{'text': 'Observe'}],
                    'statements': [m_alw['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m_alw['ref']]}},
                }, baseline={sup_alw: ZERO_USAGE, tgt_alw: ZERO_USAGE})
                tr_alw = WindowTransport('codex', {sup_alw, tgt_alw})
                tr_alw.states[sup_alw]['allowance'] = {'used_percent': 10, 'resets_at': 9999999999, 'at': 310.0}
                tr_alw.states[tgt_alw]['allowance'] = {'used_percent': 12, 'resets_at': 9999999999, 'at': 310.0}
                supervision_cli.update_task_cli(
                    alw_store,
                    lambda binding: tr_alw,
                    {'id': 't-alw', 'revision': alw_store.task('t-alw')['revision'],
                     'changes': {'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 15, 'cites': [m_alw['ref']]}}}},
                )
                sp_ok = alw_store.spend(alw_store.task('t-alw'))
                self.assertEqual(sp_ok['unit'], 'allowance_percent')
                self.assertIsNotNone(sp_ok['value'])
                tr_alw.states[tgt_alw].pop('allowance', None)
                observe_module.refresh(alw_store, lambda binding: tr_alw, [sup_alw, tgt_alw], 315.0)
                sp_missing = alw_store.spend(alw_store.task('t-alw'))
                self.assertIsNone(sp_missing['value'])
                self.assertIn(tgt_alw, sp_missing['unknown'])
                self.assertIsInstance(sp_missing['lower_bound'], (int, float))
            finally:
                alw_store.close()

            # 6. Pre-v9.16.1 unprefixed Claude message dedup
            observe_module.store_messages(ex_store, SUP_SID, [
                {'id': 'legacy-m1', 'turn_id': 'turn-legacy-1', 'client_id': 'cid-legacy-1', 'text': 'Legacy instruction body', 'at': 320.0},
            ], 320.0, runtime=None)
            observe_module.store_messages(ex_store, SUP_SID, [
                {'id': 'legacy-m1', 'turn_id': 'turn-legacy-1', 'client_id': 'cid-legacy-1', 'text': 'Legacy instruction body', 'at': 321.0},
            ], 321.0, runtime='claude')
            dup_count = ex_store.conn.execute("SELECT COUNT(*) FROM messages WHERE session_id=? AND client_id='cid-legacy-1'", (SUP_SID,)).fetchone()[0]
            self.assertEqual(dup_count, 1)
        finally:
            ex_store.close()

    def test_v9161_m3_p0_p1_remediation(self):
        import observe as observe_module
        import store as store_module

        # 1. P0 Finding 1: detach -> block refused; reattach pauses stray tasks; apply_challenge reject cannot violate exclusivity
        s_excl = Store(Path(self.tmp.name) / 's3-p0-excl')
        try:
            s_excl.bind({'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            s_excl.bind({'id': 'b2', 'supervisor': {'runtime': 'claude', 'session_id': OTHER_SUP}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            m1 = s_excl.record_dashboard_mandate_message('1000 tokens')
            s_excl.create_task({
                'id': 'tA', 'supervisor_id': 'b1', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work A', 'scope': 'Repo', 'acceptance': [{'text': 'Done A', 'owner': TGT_SID}],
                'statements': [m1['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m1['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            with s_excl.transaction():
                park_a = s_excl.park('tA', 'operator-input', [{'matter': 'Proceed?', 'options': ['Yes', 'No'], 'recommendation': 'Yes'}], 'half')
            s_excl.detach({'id': 'b1', 'reason': 'hold'})
            with self.assertRaisesRegex(StoreError, 'detached'):
                s_excl.task_state({
                    'id': 'tA', 'revision': s_excl.task('tA')['revision'], 'action': 'block', 'reason': 'cannot',
                    'remaining': ['Proceed?'],
                    'park': {'reason': 'operator-input', 'completed': 'half', 'cites': [m1['ref']],
                             'questions': [{'matter': 'Proceed?', 'options': ['Yes', 'No'], 'recommendation': 'Yes'}]},
                })
            # Force a stray blocked row under detached b1 to verify reattach pauses it cleanly
            with s_excl.transaction():
                s_excl.conn.execute("UPDATE tasks SET status='blocked' WHERE id='tA'")
            s_excl.create_task({
                'id': 'tB', 'supervisor_id': 'b2', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work B', 'scope': 'Repo', 'acceptance': [{'text': 'Done B', 'owner': TGT_SID}],
                'statements': [m1['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m1['ref']]}},
            }, baseline={OTHER_SUP: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            s_excl.bind({'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            self.assertEqual(s_excl.task('tA')['status'], 'paused')
            # Challenge reject on park_a refuses reactivation when tA is paused (or when TGT_SID is held by tB)
            with s_excl.transaction():
                rev_id = s_excl.review_request('tA', 'challenge', 'park', park_id=park_a)
            rev_row = dict(s_excl.conn.execute('SELECT * FROM reviews WHERE id=?', (rev_id,)).fetchone())
            outcome = review.apply_challenge(s_excl, rev_row, s_excl.task('tA'), {
                'constraint_is_operators': False, 'answerable': True, 'verdict': 'reject', 'position': 'Try anyway', 'action': 'run',
            }, 120.0)
            self.assertEqual(outcome, 'parked')
            self.assertEqual(s_excl.task('tA')['status'], 'paused')
            self.assertEqual(s_excl.ledger().holder(TGT_SID)['task_id'], 'tB')
            s_excl.task_state({'id': 'tB', 'revision': s_excl.task('tB')['revision'], 'action': 'cancel', 'reason': 'cleanup'})
        finally:
            s_excl.close()

        # 2. P0 Finding 2 / M3a: fault injection at each ledger and state statement and at each commit of the
        # two-phase claim protocol, a process interrupted between the two ledger phases and after the state
        # commit (simulated by abandoning and reopening both databases), and the resulting surplus-claim
        # residue reading as free once its recorded owner no longer holds the target.
        is_commit, is_begin, starts = _is_commit, _is_begin, _starts
        atom_root = Path(self.tmp.name) / 's3-p0-atom'
        s_atom = Store(atom_root)
        try:
            s_atom.bind({'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                         'targets': [{'runtime': 'codex', 'session_id': TGT_SID}, {'runtime': 'codex', 'session_id': OTHER_TGT}]})
            m1 = s_atom.record_dashboard_mandate_message('1000 tokens')
            s_atom.create_task({
                'id': 't-atom', 'supervisor_id': 'b1', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'statements': [m1['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m1['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            ld = s_atom.ledger()

            def widen(expect=None):
                call = lambda: s_atom.update_task({
                    'id': 't-atom', 'revision': s_atom.task('t-atom')['revision'],
                    'changes': {'target_ids': [TGT_SID, OTHER_TGT], 'acceptance': [{'text': 'Done', 'owner': TGT_SID}]},
                }, baseline={OTHER_TGT: ZERO_USAGE})
                if expect is None:
                    return call()
                with self.assertRaises(expect):
                    call()
                return None

            def inject_ledger(match, n, err, action):
                orig = ld.conn
                ld.conn = FailOnCall(orig, match, err, n)
                try:
                    return action()
                finally:
                    ld.conn = orig

            def inject_state(match, n, err, action):
                orig = s_atom.conn
                s_atom.conn = FailOnCall(orig, match, err, n)
                try:
                    return action()
                finally:
                    s_atom.conn = orig

            # 2a0. Failure on phase 1's own BEGIN IMMEDIATE (a cold ledger's very first write lock for this
            # batch): nothing to roll back, nothing committed anywhere.
            inject_ledger(is_begin, 1, RuntimeError('phase1 begin boom'), lambda: widen(RuntimeError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            self.assertIsNone(ld.holder(OTHER_TGT))
            _assert_claims_invariant(self, s_atom)

            # 2a. Failure on phase 1's ownership-check SELECT: refused before any write anywhere.
            inject_ledger(starts('SELECT SESSION_ID, STATE_ROOT, TASK_ID FROM CLAIMS'), 1,
                           sqlite3.OperationalError('phase1 select boom'), lambda: widen(sqlite3.OperationalError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            self.assertIsNone(ld.holder(OTHER_TGT))
            _assert_claims_invariant(self, s_atom)

            # 2b. Failure on phase 1's upsert INSERT: rolls phase 1 back entirely.
            inject_ledger(starts('INSERT INTO CLAIMS'), 1, sqlite3.OperationalError('phase1 insert boom'),
                          lambda: widen(sqlite3.OperationalError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            self.assertIsNone(ld.holder(OTHER_TGT))
            _assert_claims_invariant(self, s_atom)

            # 2c. Failure on phase 1's own commit: same as 2a/2b, nothing committed anywhere.
            inject_ledger(is_commit, 1, RuntimeError('phase1 commit boom'), lambda: widen(RuntimeError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            self.assertIsNone(ld.holder(OTHER_TGT))
            _assert_claims_invariant(self, s_atom)

            # 2d. Process interrupted between the two ledger phases: phase 1 commits (OTHER_TGT upserted to
            # t-atom), then phase 2 never opens because its own BEGIN IMMEDIATE fails. state.sqlite3 rolls
            # back to [TGT_SID], leaving a surplus ledger row; abandon and reopen both databases to confirm
            # the ownership check reads that surplus as free from fresh connections, not the ones that saw it.
            inject_ledger(is_begin, 2, RuntimeError('phase2 begin boom'), lambda: widen(RuntimeError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            s_atom.close()
            fresh = Store(atom_root)
            fresh_ledger = fresh.ledger()
            try:
                surplus = fresh_ledger.holder(OTHER_TGT)
                self.assertIsNotNone(surplus)
                self.assertEqual((surplus['state_root'], surplus['task_id']), (str(fresh.root), 't-atom'))
                self.assertEqual(fresh._claim_alive(surplus['state_root'], surplus['task_id'], OTHER_TGT)[0], 'free')
                self.assertEqual(fresh_ledger.holder(TGT_SID)['task_id'], 't-atom')
                _assert_claims_invariant(self, fresh)
            finally:
                fresh.close()
            s_atom = Store(atom_root)
            ld = s_atom.ledger()

            # A later legitimate claim succeeds despite the stale surplus row, because the ownership check
            # reads it as free, and overwrites it for real.
            widen()
            self.assertEqual(sorted(s_atom.task('t-atom')['target_ids']), sorted([TGT_SID, OTHER_TGT]))
            self.assertEqual(ld.holder(OTHER_TGT)['task_id'], 't-atom')
            _assert_claims_invariant(self, s_atom)

            # 2e. Failure on phase 2's revalidation SELECT: before-commit rollback from inside the second lock.
            def shrink(expect=None):
                call = lambda: s_atom.update_task({
                    'id': 't-atom', 'revision': s_atom.task('t-atom')['revision'],
                    'changes': {'target_ids': [TGT_SID], 'acceptance': [{'text': 'Done', 'owner': TGT_SID}]},
                })
                if expect is None:
                    return call()
                with self.assertRaises(expect):
                    call()
                return None

            inject_ledger(starts('SELECT STATE_ROOT, TASK_ID FROM CLAIMS WHERE SESSION_ID='), 1,
                          sqlite3.OperationalError('phase2 select boom'), lambda: shrink(sqlite3.OperationalError))
            self.assertEqual(sorted(s_atom.task('t-atom')['target_ids']), sorted([TGT_SID, OTHER_TGT]))
            _assert_claims_invariant(self, s_atom)

            # 2f. Failure on state.sqlite3's own commit (inside commit_state, while phase 2 holds its lock):
            # rolls back state.sqlite3 and the open phase-2 ledger transaction; both targets stay held.
            inject_state(is_commit, 1, sqlite3.OperationalError('state commit boom'), lambda: shrink(sqlite3.OperationalError))
            self.assertEqual(sorted(s_atom.task('t-atom')['target_ids']), sorted([TGT_SID, OTHER_TGT]))
            self.assertEqual(ld.holder(OTHER_TGT)['task_id'], 't-atom')
            self.assertEqual(ld.holder(TGT_SID)['task_id'], 't-atom')
            _assert_claims_invariant(self, s_atom)

            def reopen_and_check_narrowed_and_stale_free():
                s_atom.close()
                fresh = Store(atom_root)
                fresh_ledger = fresh.ledger()
                try:
                    self.assertEqual(fresh.task('t-atom')['target_ids'], [TGT_SID])
                    stale = fresh_ledger.holder(OTHER_TGT)
                    self.assertIsNotNone(stale)
                    self.assertEqual(fresh._claim_alive(stale['state_root'], stale['task_id'], OTHER_TGT)[0], 'free')
                    self.assertEqual(fresh_ledger.holder(TGT_SID)['task_id'], 't-atom')
                    _assert_claims_invariant(self, fresh)
                finally:
                    fresh.close()

            # 2f2. Process interrupted after the state commit, at the cleanup SELECT: commit_state()
            # succeeds for real (t-atom narrows to [TGT_SID]), then the SELECT that lists this task's
            # current claims (before computing what is stale) fails -- a caller must see this as
            # StateCommittedError. Abandon and reopen both databases, then restore the widened state for
            # the fault points that follow.
            inject_ledger(starts('SELECT SESSION_ID FROM CLAIMS WHERE STATE_ROOT='), 1, RuntimeError('cleanup select boom'),
                          lambda: shrink(store_module.StateCommittedError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            reopen_and_check_narrowed_and_stale_free()
            s_atom = Store(atom_root)
            ld = s_atom.ledger()
            widen()
            self.assertEqual(sorted(s_atom.task('t-atom')['target_ids']), sorted([TGT_SID, OTHER_TGT]))
            _assert_claims_invariant(self, s_atom)

            # 2f3. Process interrupted after the state commit, at phase 2's own second (final) COMMIT:
            # commit_state() and the cleanup DELETE both succeed for real, then that final COMMIT fails --
            # it rolls back only the open ledger transaction, so the DELETE it contained is undone too and
            # the now-stale OTHER_TGT claim survives exactly as in 2f2, read as free from fresh connections.
            inject_ledger(is_commit, 2, RuntimeError('phase2 final commit boom'), lambda: shrink(store_module.StateCommittedError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            reopen_and_check_narrowed_and_stale_free()
            s_atom = Store(atom_root)
            ld = s_atom.ledger()
            widen()
            self.assertEqual(sorted(s_atom.task('t-atom')['target_ids']), sorted([TGT_SID, OTHER_TGT]))
            _assert_claims_invariant(self, s_atom)

            # 2g. Process interrupted after the state commit: commit_state() succeeds (t-atom narrows to
            # [TGT_SID] for real), then phase 2's own cleanup DELETE fails -- a caller must see this as
            # StateCommittedError, never a plain rollback. Abandon and reopen both databases: the committed
            # narrower target list is intact, and the now-stale OTHER_TGT row reads as free until a later
            # transaction's own cleanup prunes it.
            inject_ledger(starts('DELETE FROM CLAIMS'), 1, RuntimeError('cleanup boom'), lambda: shrink(store_module.StateCommittedError))
            self.assertEqual(s_atom.task('t-atom')['target_ids'], [TGT_SID])
            reopen_and_check_narrowed_and_stale_free()
            s_atom = Store(atom_root)
            ld = s_atom.ledger()

            # A later transaction's own cleanup prunes the stale row: cancelling releases everything.
            s_atom.task_state({'id': 't-atom', 'revision': s_atom.task('t-atom')['revision'], 'action': 'cancel', 'reason': 'done'})
            self.assertIsNone(ld.holder(TGT_SID))
            self.assertIsNone(ld.holder(OTHER_TGT))
            _assert_claims_invariant(self, s_atom)
        finally:
            s_atom.close()

        # 2h. Two state roots claiming one target concurrently, including the interleaving where the second
        # root replaces the first root's reservation before the first root's second phase.
        race_a = Store(Path(self.tmp.name) / 's3-race-a')
        race_b = Store(Path(self.tmp.name) / 's3-race-b')
        try:
            race_a.bind({'id': 'ra', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                        'targets': [{'runtime': 'codex', 'session_id': TGT_SID}, {'runtime': 'codex', 'session_id': OTHER_TGT}]})
            race_b.bind({'id': 'rb', 'supervisor': {'runtime': 'claude', 'session_id': OTHER_SUP}, 'targets': [{'runtime': 'codex', 'session_id': OTHER_TGT}]})
            mr_a = race_a.record_dashboard_mandate_message('race a')
            mr_b = race_b.record_dashboard_mandate_message('race b')
            t_a = race_a.create_task({
                'id': 'race-a-t', 'supervisor_id': 'ra', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Race', 'scope': 'Repo', 'acceptance': [{'text': 'Watch', 'owner': TGT_SID}],
                'statements': [mr_a['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mr_a['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})

            def race_b_steals():
                race_b.create_task({
                    'id': 'race-b-t', 'supervisor_id': 'rb', 'mode': 'completion', 'target_ids': [OTHER_TGT],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Race', 'scope': 'Repo', 'acceptance': [{'text': 'Win', 'owner': OTHER_TGT}],
                    'statements': [mr_b['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mr_b['ref']]}},
                }, baseline={OTHER_SUP: ZERO_USAGE, OTHER_TGT: ZERO_USAGE})

            class RaceOnSecondBegin:
                def __init__(self, inner):
                    self._inner = inner
                    self._count = 0

                def execute(self, sql, *a, **kw):
                    if is_begin(sql):
                        self._count += 1
                        if self._count == 2:
                            race_b_steals()
                    return self._inner.execute(sql, *a, **kw)

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            ld_a = race_a.ledger()
            orig = ld_a.conn
            ld_a.conn = RaceOnSecondBegin(orig)
            try:
                with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                    race_a.update_task({
                        'id': 'race-a-t', 'revision': t_a['revision'],
                        'changes': {'target_ids': [TGT_SID, OTHER_TGT],
                                    'acceptance': [{'text': 'Watch', 'owner': TGT_SID}, {'text': 'Win2', 'owner': OTHER_TGT}]},
                    }, baseline={OTHER_TGT: ZERO_USAGE})
            finally:
                ld_a.conn = orig
            self.assertEqual(race_a.task('race-a-t')['target_ids'], [TGT_SID])
            self.assertEqual(race_a.ledger().holder(OTHER_TGT)['task_id'], 'race-b-t')
            race_a.task_state({'id': 'race-a-t', 'revision': race_a.task('race-a-t')['revision'], 'action': 'cancel', 'reason': 'done'})
            race_b.task_state({'id': 'race-b-t', 'revision': race_b.task('race-b-t')['revision'], 'action': 'cancel', 'reason': 'done'})
        finally:
            race_a.close()
            race_b.close()

        # 2i. Repeated staging for one task keeps only the final set, and two tasks ending with the same
        # target in one transaction are refused before anything commits. Every manual `_stage_claim` call
        # here is paired with the matching state payload update in the same transaction, so the two
        # databases never diverge, and the cross-database invariant is checked after every attempt.
        batch_store = Store(Path(self.tmp.name) / 's3-batch')
        try:
            batch_store.bind({'id': 'bb', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                              'targets': [{'runtime': 'codex', 'session_id': TGT_SID}, {'runtime': 'codex', 'session_id': OTHER_TGT}]})
            mb = batch_store.record_dashboard_mandate_message('batch')
            batch_store.create_task({
                'id': 'batch-1', 'supervisor_id': 'bb', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Batch 1', 'scope': 'Repo', 'acceptance': [{'text': 'Done 1', 'owner': TGT_SID}],
                'statements': [mb['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mb['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            _assert_claims_invariant(self, batch_store)

            def set_targets(task_id, target_ids):
                row = batch_store.conn.execute('SELECT payload FROM tasks WHERE id=?', (task_id,)).fetchone()
                payload = json.loads(row[0])
                payload['target_ids'] = target_ids
                batch_store.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), task_id))

            # Repeated staging for one task keeps only the final set: TGT_SID is released, OTHER_TGT is
            # claimed, and batch-1's own state payload is updated in the same transaction to match.
            with batch_store.transaction() as staged:
                batch_store._stage_claim(staged, 'batch-1', {'mode': 'completion', 'target_ids': [TGT_SID]})
                batch_store._stage_claim(staged, 'batch-1', {'mode': 'completion', 'target_ids': [OTHER_TGT]})
                set_targets('batch-1', [OTHER_TGT])
            self.assertIsNone(batch_store.ledger().holder(TGT_SID))
            self.assertEqual(batch_store.ledger().holder(OTHER_TGT)['task_id'], 'batch-1')
            _assert_claims_invariant(self, batch_store)

            batch_store.create_task({
                'id': 'batch-2', 'supervisor_id': 'bb', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Batch 2', 'scope': 'Repo', 'acceptance': [{'text': 'Done 2', 'owner': TGT_SID}],
                'statements': [mb['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mb['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            _assert_claims_invariant(self, batch_store)

            # Two tasks ending with the same target in one transaction are refused before anything commits;
            # the state updates staged alongside roll back together with the claims.
            with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                with batch_store.transaction() as staged:
                    batch_store._stage_claim(staged, 'batch-1', {'mode': 'completion', 'target_ids': [TGT_SID]})
                    batch_store._stage_claim(staged, 'batch-2', {'mode': 'completion', 'target_ids': [TGT_SID]})
                    set_targets('batch-1', [TGT_SID])
                    set_targets('batch-2', [TGT_SID])
            self.assertEqual(batch_store.ledger().holder(OTHER_TGT)['task_id'], 'batch-1')
            self.assertEqual(batch_store.ledger().holder(TGT_SID)['task_id'], 'batch-2')
            _assert_claims_invariant(self, batch_store)

            # A transaction that demotes one task off a target and acquires it for another is refused too,
            # even though the two tasks do not end with the same target: ownership is read from committed
            # state, so such a transfer takes two separate transactions. batch-2 releases via
            # _stage_release() (the way a real detach/cancel does; _stage_claim() itself now refuses an
            # empty completion target list outright, as a malformed payload, so it cannot be used here to
            # mean "release"), demoted to paused in the same transaction, proving the refusal comes from
            # the committed-state read -- batch-2's own row is still 'active' and still names TGT_SID until
            # this transaction would commit -- not from the release staging itself.
            with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                with batch_store.transaction() as staged:
                    batch_store._stage_release(staged, ['batch-2'])
                    batch_store._stage_claim(staged, 'batch-1', {'mode': 'completion', 'target_ids': [OTHER_TGT, TGT_SID]})
                    batch_store.conn.execute("UPDATE tasks SET status='paused' WHERE id='batch-2'")
                    set_targets('batch-1', [OTHER_TGT, TGT_SID])
            self.assertEqual(batch_store.ledger().holder(TGT_SID)['task_id'], 'batch-2')
            self.assertEqual(batch_store.ledger().holder(OTHER_TGT)['task_id'], 'batch-1')
            _assert_claims_invariant(self, batch_store)

            batch_store.task_state({'id': 'batch-1', 'revision': batch_store.task('batch-1')['revision'], 'action': 'cancel', 'reason': 'done'})
            batch_store.task_state({'id': 'batch-2', 'revision': batch_store.task('batch-2')['revision'], 'action': 'cancel', 'reason': 'done'})
            _assert_claims_invariant(self, batch_store)
        finally:
            batch_store.close()

        # 2j. Malformed and unreadable owners, a confirmed absent owner database, and a permission error on it.
        own_root = Path(self.tmp.name) / 's3-claim-alive'
        own_store = Store(own_root)
        try:
            own_store.bind({'id': 'bo', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            mo = own_store.record_dashboard_mandate_message('owner checks')
            own_store.create_task({
                'id': 'owner-t', 'supervisor_id': 'bo', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Own', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'statements': [mo['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mo['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            status, detail = own_store._claim_alive(str(own_store.root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'held')
            self.assertIsNone(detail)

            # Confirmed absent: no state.sqlite3 at all under that root.
            status, detail = own_store._claim_alive(str(Path(self.tmp.name) / 'no-such-root'), 'owner-t', TGT_SID)
            self.assertEqual(status, 'free')
            self.assertIsNone(detail)

            # ENOTDIR on the owner path: unknown, not free -- confirmed absent needs ENOENT specifically.
            status, detail = own_store._claim_alive('/dev/null', 'owner-t', TGT_SID)
            self.assertEqual(status, 'unknown')
            self.assertIsNotNone(detail)

            # Permission error on the owner database: unknown, not free (skipped as root, which bypasses modes).
            db_path = own_root / 'state.sqlite3'
            if os.geteuid() != 0:
                original_mode = db_path.stat().st_mode
                db_path.chmod(0o000)
                try:
                    status, detail = own_store._claim_alive(str(own_root), 'owner-t', TGT_SID)
                    self.assertEqual(status, 'unknown')
                    self.assertIsNotNone(detail)
                finally:
                    db_path.chmod(stat.S_IMODE(original_mode))

            def set_payload(payload_text):
                raw = sqlite3.connect(db_path)
                try:
                    raw.execute("UPDATE tasks SET payload=? WHERE id='owner-t'", (payload_text,))
                    raw.commit()
                finally:
                    raw.close()

            # Malformed payload: a task row whose payload is not valid JSON is unknown, not free.
            set_payload('not json')
            status, detail = own_store._claim_alive(str(own_root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'unknown')
            self.assertIsNotNone(detail)

            # Missing mode: unknown, not free.
            set_payload(json.dumps({'target_ids': [TGT_SID]}))
            status, detail = own_store._claim_alive(str(own_root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'unknown')
            self.assertIsNotNone(detail)

            # Invalid mode: unknown, not free -- a real completion/observation value is required.
            set_payload(json.dumps({'mode': 'bogus', 'target_ids': [TGT_SID]}))
            status, detail = own_store._claim_alive(str(own_root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'unknown')
            self.assertIsNotNone(detail)

            # A valid observation task is legitimately free, not unknown.
            set_payload(json.dumps({'mode': 'observation', 'target_ids': [TGT_SID]}))
            status, detail = own_store._claim_alive(str(own_root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'free')
            self.assertIsNone(detail)

            # Empty target_ids on a completion task is itself malformed -- the store never creates such a
            # row -- so it is unknown, not free, even without naming a session.
            set_payload(json.dumps({'mode': 'completion', 'target_ids': []}))
            status, detail = own_store._claim_alive(str(own_root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'unknown')
            self.assertIsNotNone(detail)
            status, detail = own_store._claim_alive(str(own_root), 'owner-t')
            self.assertEqual(status, 'unknown')

            # An invalid UUID inside target_ids is unknown, not held or free.
            set_payload(json.dumps({'mode': 'completion', 'target_ids': ['not-a-uuid']}))
            status, detail = own_store._claim_alive(str(own_root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'unknown')
            self.assertIsNotNone(detail)

            # Unreadable database (not a valid SQLite file at all): unknown, not held.
            garbage_root = Path(self.tmp.name) / 's3-garbage-owner'
            garbage_root.mkdir(mode=0o700)
            (garbage_root / 'state.sqlite3').write_bytes(b'not a sqlite database')
            status, detail = own_store._claim_alive(str(garbage_root), 'owner-t', TGT_SID)
            self.assertEqual(status, 'unknown')
            self.assertIsNotNone(detail)
        finally:
            own_store.close()

        # 3. P1 Finding 3: update_task between collect() and apply_convergence() invalidates stale 'done' verdict
        s_rev = Store(Path(self.tmp.name) / 's3-p1-race')
        try:
            s_rev.bind({'id': 'b-rev', 'supervisor': {'runtime': 'claude', 'session_id': OTHER_SUP}, 'targets': [{'runtime': 'codex', 'session_id': OTHER_TGT}]})
            mr = s_rev.record_dashboard_mandate_message('1000 tokens')
            t_r = s_rev.create_task({
                'id': 't-race', 'supervisor_id': 'b-rev', 'mode': 'completion', 'target_ids': [OTHER_TGT],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': OTHER_TGT}],
                'statements': [mr['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mr['ref']]}},
            }, baseline={OTHER_SUP: ZERO_USAGE, OTHER_TGT: ZERO_USAGE})
            with s_rev.transaction():
                r_race = s_rev.review_request('t-race', 'convergence', 'step-bound')
                s_rev.conn.execute("UPDATE reviews SET status='running', started_at=100.0 WHERE id=?", (r_race,))
            rev_dir = s_rev.root / 'reviews' / r_race
            rev_dir.mkdir(parents=True, exist_ok=True)
            verdict_data = {'on_shortest_path': False, 'shortest_path': 'x', 'cut': [], 'touches_operator': False,
                            'target': OTHER_TGT, 'intervention': 'Old gen intervention', 'question': None}
            (rev_dir / 'verdict.json').write_text(json.dumps(verdict_data))
            collected = review.collect(s_rev, dict(s_rev.conn.execute('SELECT * FROM reviews WHERE id=?', (r_race,)).fetchone()), t_r, 110.0)
            self.assertFalse(collected.get('unavailable'))
            # Fence after collect() before apply_convergence()
            t_r2 = s_rev.update_task({'id': 't-race', 'revision': t_r['revision'], 'changes': {'instruction': 'New instruction'}})
            r_done = dict(s_rev.conn.execute('SELECT * FROM reviews WHERE id=?', (r_race,)).fetchone())
            self.assertEqual(r_done['status'], 'invalidated')
            res_race = review.apply_convergence(s_rev, r_done, t_r2, collected, 112.0)
            self.assertEqual(res_race, {'effect': 'none'})
            self.assertIsNone(s_rev.counters('t-race')['state'].get('review_message'))
        finally:
            s_rev.close()

        # 4. P1 Finding 4: unit switch resets spend-* & closure_spend; removing unreadable spender restores readable; readable=False -> unknown=['allowance']
        s_sw = Store(Path(self.tmp.name) / 's3-p1-switch')
        try:
            sup_c = '88888888-8888-4888-8888-888888888888'
            tgt_c1 = '99999999-9999-4999-8999-999999999991'
            tgt_c2 = '99999999-9999-4999-8999-999999999992'
            s_sw.bind({'id': 'b-sw', 'supervisor': {'runtime': 'codex', 'session_id': sup_c},
                       'targets': [{'runtime': 'codex', 'session_id': tgt_c1}, {'runtime': 'codex', 'session_id': tgt_c2}]})
            msw = s_sw.record_dashboard_mandate_message('1000 tokens / 10 percent')
            tr_sw = FakeTransport('codex', {sup_c, tgt_c1, tgt_c2})
            tr_sw.states[sup_c]['allowance'] = {'used_percent': 10, 'resets_at': 9999999999, 'at': 100.0}
            tr_sw.states[tgt_c1]['allowance'] = {'used_percent': 10, 'resets_at': 9999999999, 'at': 100.0}
            tr_sw.states[tgt_c2].pop('allowance', None)
            observe_module.refresh(s_sw, lambda b: tr_sw, [sup_c, tgt_c1, tgt_c2], 100.0)
            t_sw = s_sw.create_task({
                'id': 't-sw', 'supervisor_id': 'b-sw', 'mode': 'completion', 'target_ids': [tgt_c1],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt_c1}],
                'statements': [msw['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 2000, 'cites': [msw['ref']]}},
            }, baseline={sup_c: dict(tr_sw.states[sup_c]['usage']), tgt_c1: ZERO_USAGE})
            tr_sw.states[tgt_c1]['usage'] = {'total': 600, 'input': 600, 'cached_input': 0, 'output': 0}
            sched_sw = Scheduler(s_sw, transport={'codex': tr_sw}, now=110.0)
            sched_sw._observe()
            sched_sw._limits()
            self.assertIn('spend-1.0', s_sw.counters('t-sw')['state'].get('fired', {}))
            # Switch tokens -> allowance_percent: spend-* keys cleared & closure_spend reset to 0
            t_sw = s_sw.update_task({
                'id': 't-sw', 'revision': s_sw.task('t-sw')['revision'],
                'changes': {'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10, 'cites': [msw['ref']]}}},
            })
            st_after = s_sw.counters('t-sw')['state']
            self.assertFalse(any(k.startswith('spend-') for k in (st_after.get('fired') or {})))
            self.assertEqual(st_after.get('closure_spend'), 0)
            # Advance allowance by 6% (>= target 5) -> fresh spend-target convergence review requested
            tr_sw.states[tgt_c1]['allowance'] = {'used_percent': 16, 'resets_at': 9999999999, 'at': 120.0}
            sched_sw2 = Scheduler(s_sw, transport={'codex': tr_sw}, now=120.0)
            sched_sw2._observe()
            sched_sw2._limits()
            self.assertIn('spend-1.0', s_sw.counters('t-sw')['state'].get('fired', {}))
            # Add tgt_c2 with allowance + usage, drop its allowance reading -> readable=False, then remove tgt_c2 -> readable becomes True immediately
            tr_sw.states[tgt_c2]['allowance'] = {'used_percent': 16, 'resets_at': 9999999999, 'at': 122.0}
            for sid in (sup_c, tgt_c1, tgt_c2):
                observe_module.observe_session(s_sw, tr_sw, sid, 'codex', 122.0)
            s_sw.update_task(
                {'id': 't-sw', 'revision': s_sw.task('t-sw')['revision'], 'changes': {'target_ids': [tgt_c1, tgt_c2]}},
                baseline={tgt_c2: ZERO_USAGE},
            )
            tr_sw.states[tgt_c2].pop('allowance', None)
            for sid in (sup_c, tgt_c1, tgt_c2):
                observe_module.observe_session(s_sw, tr_sw, sid, 'codex', 125.0)
            observe_module.track_allowance(s_sw, s_sw.task('t-sw'), 125.0)
            sp_un = s_sw.spend(s_sw.task('t-sw'))
            self.assertIsNone(sp_un['value'])
            self.assertTrue(sp_un['unknown'])
            s_sw.update_task({'id': 't-sw', 'revision': s_sw.task('t-sw')['revision'], 'changes': {'target_ids': [tgt_c1]}})
            sp_clean = s_sw.spend(s_sw.task('t-sw'))
            self.assertIsNotNone(sp_clean['value'])
            # Direct readable=False fallback yields non-empty unknown=['allowance']
            with s_sw.transaction():
                alw_tr = dict(s_sw.counters('t-sw')['state']['allowance'])
                alw_tr['readable'] = False
                s_sw._state('t-sw', allowance=alw_tr)
            sp_rf = s_sw.spend(s_sw.task('t-sw'))
            self.assertIsNone(sp_rf['value'])
            self.assertEqual(sp_rf['unknown'], ['allowance'])
        finally:
            s_sw.close()

    def test_m3_review_p0a_transaction_leaves_connection_clean_on_cold_ledger_or_empty_commit_failure(self):
        is_commit = _is_commit

        # A failed COMMIT when nothing was staged must not leave self.conn mid-transaction.
        store = Store(Path(self.tmp.name) / 's3-p0a-empty')
        try:
            orig = store.conn
            store.conn = FailOnCall(orig, is_commit, RuntimeError('empty commit boom'), 1)
            try:
                with self.assertRaisesRegex(RuntimeError, 'empty commit boom'):
                    with store.transaction():
                        pass
            finally:
                store.conn = orig
            # The connection is immediately usable again: no "cannot start a transaction within a
            # transaction" from a connection the fix left stuck mid-transaction.
            with store.transaction():
                pass
            store.bind({'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                        'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
        finally:
            store.close()

        # A failure while the ledger is opened for the first time inside transaction() (a cold ledger)
        # must also leave self.conn clean.
        store2 = Store(Path(self.tmp.name) / 's3-p0a-cold')
        try:
            store2.bind({'id': 'b2', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                         'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            m = store2.record_dashboard_mandate_message('cold ledger')
            self.assertIsNone(store2._ledger)

            def boom_ledger(path):
                raise RuntimeError('cold ledger boom')

            with mock.patch.object(ledger_module, 'Ledger', boom_ledger):
                with self.assertRaisesRegex(RuntimeError, 'cold ledger boom'):
                    store2.create_task({
                        'id': 't-cold', 'supervisor_id': 'b2', 'mode': 'completion', 'target_ids': [TGT_SID],
                        'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                        'instruction': 'Cold', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                        'statements': [m['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m['ref']]}},
                    }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE})
            self.assertIsNone(store2._ledger)
            # The connection is immediately usable again, and nothing from the failed attempt committed.
            with store2.transaction():
                pass
            self.assertEqual(store2.conn.execute("SELECT count(*) FROM tasks WHERE id='t-cold'").fetchone()[0], 0)
        finally:
            store2.close()

    def test_m3_review_p1c_results_materialized_before_commit_survive_post_commit_read_failure(self):
        class FailAfterCommit:
            """Wrap a DB-API connection; once a COMMIT has gone through, any further statement on it is a
            bug -- the caller should already hold its result and never touch the connection again."""
            def __init__(self, inner):
                self._inner = inner
                self._committed = False

            def execute(self, sql, *args, **kwargs):
                if self._committed:
                    raise AssertionError('a statement ran on self.conn after COMMIT: ' + sql)
                if sql.strip().upper() == 'COMMIT':
                    self._committed = True
                return self._inner.execute(sql, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        def guarded(store, call):
            orig = store.conn
            store.conn = FailAfterCommit(orig)
            try:
                return call()
            finally:
                store.conn = orig

        store = Store(Path(self.tmp.name) / 's3-p1c')
        try:
            binding = guarded(store, lambda: store.bind({
                'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                'targets': [{'runtime': 'codex', 'session_id': TGT_SID}],
            }))
            self.assertEqual(binding['id'], 'b1')
            m = store.record_dashboard_mandate_message('p1c')
            task = guarded(store, lambda: store.create_task({
                'id': 't1', 'supervisor_id': 'b1', 'mode': 'completion', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'statements': [m['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [m['ref']]}},
            }, baseline={SUP_SID: ZERO_USAGE, TGT_SID: ZERO_USAGE}))
            self.assertEqual(task['id'], 't1')
            updated = guarded(store, lambda: store.update_task({
                'id': 't1', 'revision': task['revision'], 'changes': {'instruction': 'Work harder'},
            }))
            self.assertEqual(updated['instruction'], 'Work harder')
            paused = guarded(store, lambda: store.task_state({
                'id': 't1', 'revision': updated['revision'], 'action': 'pause', 'reason': 'p1c check',
            }))
            self.assertEqual(paused['status'], 'paused')
            detached = guarded(store, lambda: store.detach({'id': 'b1', 'reason': 'p1c check'}))
            self.assertEqual(detached['status'], 'detached')
        finally:
            store.close()

    def test_m3_review_p1d_ledger_transaction_skips_rollback_when_already_rolled_back(self):
        ledger_path = Path(self.tmp.name) / 's3-p1d' / 'ledger.sqlite3'
        ld = ledger_module.Ledger(ledger_path)
        try:
            ld.conn.execute(
                "CREATE TRIGGER messages_rollback_on_insert BEFORE INSERT ON messages "
                "BEGIN SELECT RAISE(ROLLBACK, 'triggered rollback'); END"
            )
            # A statement that already rolled the transaction back must not be followed by a second,
            # unguarded ROLLBACK that masks the original error with "cannot rollback - no transaction is
            # active".
            with self.assertRaisesRegex(sqlite3.Error, 'triggered rollback'):
                ld.record('c1', TGT_SID, 'wake', '/state/root-a')
            # The connection is immediately usable again.
            ld.conn.execute('BEGIN IMMEDIATE')
            ld.conn.execute('ROLLBACK')
        finally:
            ld.close()

    def _sweep_lifecycle_statement_failures(self, name, build_store, attempt, expect_committed_result=True, expect_ledger_commit=True):
        """For each connection ('state' and 'ledger') and each N = 1, 2, ..., fail the N-th SQL statement
        (including a ROLLBACK, if one happens to land on N) executed on that connection during one fresh
        attempt of the lifecycle operation, until an unforced attempt (N past the real statement count)
        completes for real. A fresh fixture per N, not a reused one, is what lets every statement index
        actually run: once N lands at or after Store.transaction()'s own commit_state() call, that attempt
        raises StateCommittedError -- the state change committed for real, only the ledger's cleanup and
        final commit after it did not -- and treating that as "the sweep is done" (as an earlier version of
        this helper did) means every later N, including the cleanup DELETE and the ledger's own final
        COMMIT, is never attempted at all, on the one connection that most needs it tested. Reusing the
        same fixture across N would make this moot anyway: a later N's attempt on an already-committed task
        would just collide on its id. After every attempt -- failed, state-committed, or real -- the
        committed-state invariant is checked from both databases, and a trivial transaction on the same
        connections is run to confirm neither is left mid-transaction -- except when N's own fault was the
        connection's ROLLBACK itself, which _sweep_rollback_failure below exercises deterministically,
        since a single-fault-per-attempt sweep only ever lands N one statement before the rollback it
        causes, never on the rollback itself. When expect_committed_result is true (every claim-staging
        Store method except the bare Store.reactivate() used directly, which has no caller of its own to
        carry a result), every StateCommittedError caught here must carry the real committed result,
        materialized inside the same transaction, never None -- proving the fix behind activate() using it
        instead of a fallible re-read holds through the real ledger-triggered path, not only a mock. The
        commit boundary on the ledger connection -- how many of its statements complete before
        Store.transaction()'s own commit_state() commits the state connection -- is found once per
        operation by counting, independent of catching StateCommittedError at all: a fresh attempt that
        raises an ordinary exception at any ledger statement after that boundary, the first one included,
        fails the sweep by name, catching a raise site swapped for a generic one even at the very first
        post-commit statement, which counting only from an already-observed StateCommittedError would
        miss."""
        ledger_commit_boundary = self._ledger_commit_boundary(build_store, attempt) if expect_ledger_commit else None
        for conn_name in ('state', 'ledger'):
            n = 1
            first_state_committed_n = None
            while True:
                store = build_store(f'{conn_name}-{n}')
                try:
                    live = store.conn if conn_name == 'state' else store.ledger().conn
                    wrapper = FailOnCall(live, lambda sql: True, RuntimeError(f'{name}/{conn_name} sweep boom at N={n}'), n)
                    if conn_name == 'state':
                        store.conn = wrapper
                    else:
                        store._ledger.conn = wrapper
                    try:
                        attempt(store)
                        completed = True
                    except StateCommittedError as committed:
                        completed = False
                        if first_state_committed_n is None:
                            first_state_committed_n = n
                        if expect_committed_result:
                            self.assertIsNotNone(committed.result, f'{name}/{conn_name} N={n}: StateCommittedError.result was None')
                    except Exception as caught:
                        completed = False
                        # The boundary found independently by counting, not by having already caught one:
                        # a plain Exception at or past it means a raise site was swapped for a generic one,
                        # whether that happened at the very first post-commit statement or any later one.
                        if conn_name == 'ledger' and ledger_commit_boundary is not None and n > ledger_commit_boundary:
                            self.fail(f'{name}/{conn_name} N={n}: expected StateCommittedError (commit boundary at '
                                     f'N={ledger_commit_boundary}), got {type(caught).__name__}: {caught}')
                    finally:
                        if conn_name == 'state':
                            store.conn = live
                        else:
                            store._ledger.conn = live
                    if completed:
                        # Every call the injector matched was counted whether or not n was ever reached: a
                        # fresh attempt that completes for real must never have had the injected fault
                        # fire (fired stays false -- a fault that fired without its exception ever
                        # reaching attempt() is this exact fault being swallowed somewhere in between) and
                        # must have run exactly n-1 matching statements, the same deterministic count a
                        # smaller N already proved failed, never fewer, which would mean some earlier
                        # statement was skipped rather than actually run.
                        self.assertFalse(wrapper.fired, f'{name}/{conn_name} N={n}: the injected fault fired but no '
                                         f'exception reached attempt() -- it was swallowed somewhere in between')
                        self.assertEqual(wrapper._count, n - 1,
                                         f'{name}/{conn_name}: counted {wrapper._count} statements at completion, expected {n - 1}')
                    else:
                        self.assertTrue(wrapper.fired, f'{name}/{conn_name} N={n}: attempt() raised without the injected fault ever firing')
                    _assert_claims_invariant(self, store)
                    with store.transaction():
                        pass
                    with store.ledger()._transaction():
                        pass
                finally:
                    store.close()
                if completed:
                    break
                n += 1
                self.assertLess(n, 80, f'{name}/{conn_name} sweep did not terminate within 80 statements')
            if conn_name == 'ledger' and expect_ledger_commit:
                # Checked against the independently counted boundary, not merely "was one seen at all":
                # if StateCommittedError were ever replaced by a generic exception at its raise sites, a
                # fresh attempt at every N would still eventually complete with no exception at all once N
                # passes the real statement count, which first_state_committed_n staying None here catches
                # on its own, and a mismatch against the counted boundary catches a swap that still raises
                # StateCommittedError somewhere, just not at every statement the boundary says it must.
                self.assertEqual(first_state_committed_n, ledger_commit_boundary + 1,
                                 f'{name}/ledger: first StateCommittedError at N={first_state_committed_n} does not '
                                 f'match the independently counted commit boundary N={ledger_commit_boundary}')
                # n is now the first N whose fresh attempt raised nothing at all: every statement from
                # first_state_committed_n (commit_state() already ran) through n-1 was actually attempted,
                # which includes the cleanup SELECT and the ledger's own final COMMIT (and, for an operation
                # whose final set drops a target, the cleanup DELETE) -- not just the first of them.
                self.assertGreaterEqual(n - first_state_committed_n, 2,
                                        f'{name}/ledger sweep only reached one post-commit statement '
                                        f'(N={first_state_committed_n}); the cleanup and final commit were not both tried')
            if self._sweep_rollback_failure(name, conn_name, build_store, attempt):
                self._rollback_failure_hits += 1

    def _ledger_commit_boundary(self, build_store, attempt):
        """How many statements on a fresh attempt's ledger connection complete before
        Store.transaction()'s own commit_state() commits the state connection, found by counting calls on
        each connection -- never by catching StateCommittedError, which a swapped raise site could make
        disappear without this probe noticing. A statement at or below this count is pre-commit; every one
        after it, the first included, must turn a later fault into StateCommittedError."""
        store = build_store('boundary-probe')
        try:
            counter = [0]
            recorded = [None]
            live_ledger = store.ledger().conn
            live_state = store.conn
            store._ledger.conn = _CountCalls(live_ledger, counter)
            store.conn = _WatchCommit(live_state, counter, recorded)
            try:
                attempt(store)
            finally:
                store._ledger.conn = live_ledger
                store.conn = live_state
            self.assertIsNotNone(recorded[0], 'commit boundary probe: the state connection never committed')
            return recorded[0]
        finally:
            store.close()

    def _sweep_rollback_failure(self, name, conn_name, build_store, attempt):
        """A failure on the connection's own error-path ROLLBACK, after a real mid-transaction failure that
        the rollback is reacting to: the raised error must be ledger.RollbackFailed and name both
        failures, the other database must still satisfy the committed-state invariant, and -- proven before
        this test does any teardown of its own, with store itself still alive and only the one connection
        rollback_or_close closed -- a second, independent connection must be able to take both the
        ledger's and the state's write lock at once. Closing store first, before that proof, would let this
        test's own teardown free a lock rollback_or_close's close() failed to, passing for the wrong
        reason. Returns whether this (operation, connection) actually reached that path; when it does not
        (nothing for the rollback to react to, because this operation never touches this connection), there
        is nothing to assert here -- that is itself covered by the N-sweep above completing at a small N --
        but the caller still checks that this happens rarely, not for every combination, since that would
        mean the probe itself stopped working."""
        store = build_store(conn_name + '-rollback')
        root = store.root
        boom = RuntimeError(f'{name}/{conn_name} rollback-failure probe boom')
        live = store.conn if conn_name == 'state' else store.ledger().conn
        wrapper = FailAfterBeginAndRollback(live, boom)
        if conn_name == 'state':
            store.conn = wrapper
        else:
            store._ledger.conn = wrapper
        try:
            attempt(store)
        except Exception as caught:
            if not isinstance(caught, ledger_module.RollbackFailed):
                # This connection's own BEGIN IMMEDIATE never actually opens a transaction (every lifecycle
                # operation's attempt does open one on both connections it touches, so this would only ever
                # be true for a connection this particular operation never touches at all): nothing for the
                # rollback to react to, so no rollback was ever attempted.
                store.close()
                return False
            message = str(caught)
            self.assertIn(str(boom), message)
            self.assertIn('rollback also failed', message)
            # store is still alive here, deliberately not closed: a fresh, independent connection must be
            # able to take both write locks at once right now, proving rollback_or_close's own close() of
            # the faulted connection (not this test's eventual teardown) is what freed its lock.
            fresh = Store(root)
            try:
                with fresh.transaction():
                    with fresh.ledger()._transaction():
                        pass
                _assert_claims_invariant(self, fresh)
                with fresh.transaction():
                    pass
                with fresh.ledger()._transaction():
                    pass
            finally:
                fresh.close()
            store.close()
            return True
        # The attempt completed for real without ever reaching a second statement on this connection; there
        # is nothing rollback-specific to assert.
        store.close()
        return False

    def test_m3_review4_commit_that_sqlite_rolls_back_itself_is_an_ordinary_failure(self):
        """The evidence that the state is committed is the COMMIT statement returning, not in_transaction:
        when COMMIT itself fails after SQLite has already rolled the transaction back on its own (as it
        does for some constraint violations at commit time), that must read exactly like a COMMIT that
        failed and left the transaction open for Store.transaction() to roll back -- an ordinary failure,
        never StateCommittedError, with nothing committed and no lock left behind."""
        class RollsBackThenFailsCommit:
            def __init__(self, inner, err):
                self._inner = inner
                self._err = err

            def execute(self, sql, *args, **kwargs):
                if sql.strip().upper() == 'COMMIT':
                    self._inner.execute('ROLLBACK')
                    raise self._err
                return self._inner.execute(sql, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        root = Store(Path(self.tmp.name) / 's3-review4-commit-rolls-back-itself')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                      'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = root.record_dashboard_mandate_message('commit-rolls-back-itself')
            boom = RuntimeError('simulated SQLite constraint violation at COMMIT')
            live = root.conn
            root.conn = RollsBackThenFailsCommit(live, boom)
            try:
                with self.assertRaises(RuntimeError) as caught:
                    root.create_task({
                        'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                        'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                        'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                        'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
                    }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
                self.assertNotIsInstance(caught.exception, StateCommittedError)
                self.assertIs(caught.exception, boom)
            finally:
                root.conn = live
            self.assertIsNone(root.conn.execute("SELECT 1 FROM tasks WHERE id='t1'").fetchone(), 'nothing was committed')
            # Phase 1 of commit_claim_sets() committed the claim in its own, earlier ledger transaction,
            # before ever reaching commit_state(): since the state side never committed, this is exactly
            # the "surplus claim no live task holds" residue the plan's Failure rule names as the only
            # residue any failure leaves -- harmless because the task it names does not exist.
            holder = root.ledger().holder(tgt)
            self.assertEqual(holder['task_id'], 't1')
            status, _ = root._claim_alive(holder['state_root'], holder['task_id'], tgt)
            self.assertEqual(status, 'free')
            _assert_claims_invariant(self, root)
            with root.transaction():
                pass
            with root.ledger()._transaction():
                pass
        finally:
            root.close()

    def test_m3_review4_p0_malformed_stored_task_refuses_a_rival_root_one_live_owner(self):
        """A stored task whose target_ids was rewritten directly (upper case, or without hyphens) is
        malformed, not an alias to resolve: _claim_alive() answers unknown for it, which still refuses a
        second root's acquisition of the canonical id -- the safety property holds through uncertainty,
        not through matching two spellings -- and there is still exactly one live owner (root_a's own,
        original, canonical ledger claim) afterward, not two."""
        def set_target_ids(store, task_id, target_ids):
            row = store.conn.execute('SELECT payload FROM tasks WHERE id=?', (task_id,)).fetchone()
            payload = json.loads(row[0])
            payload['target_ids'] = target_ids
            store.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), task_id))

        for noncanonical_of in (str.upper, lambda s: s.replace('-', '')):
            tgt = str(uuid.uuid4())
            root_a = Store(Path(self.tmp.name) / ('s3-review4-malformed-task-a-' + noncanonical_of(tgt)))
            root_b = Store(Path(self.tmp.name) / ('s3-review4-malformed-task-b-' + noncanonical_of(tgt)))
            try:
                sup_a = str(uuid.uuid4())
                root_a.bind({'id': 'ra', 'supervisor': {'runtime': 'claude', 'session_id': sup_a},
                            'targets': [{'runtime': 'codex', 'session_id': tgt}]})
                ma = root_a.record_dashboard_mandate_message('malformed task a')
                root_a.create_task({
                    'id': 'ta', 'supervisor_id': 'ra', 'mode': 'completion', 'target_ids': [tgt],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Hold', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                    'statements': [ma['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [ma['ref']]}},
                }, baseline={sup_a: ZERO_USAGE, tgt: ZERO_USAGE})
                # root_a's own ledger claim is canonical (written correctly at creation); only the task's
                # own stored payload is rewritten malformed afterward, as old or foreign code might leave it.
                set_target_ids(root_a, 'ta', [noncanonical_of(tgt)])
                self.assertEqual(root_a.ledger().holder(tgt)['task_id'], 'ta')
                # Not resolved as an alias and reported "held": a malformed owner reads as unknown, and the
                # refusal below comes from that uncertainty, not from a canonical-form match.
                status, _ = root_a._claim_alive(str(root_a.root), 'ta', tgt)
                self.assertEqual(status, 'unknown')

                sup_b = str(uuid.uuid4())
                root_b.bind({'id': 'rb', 'supervisor': {'runtime': 'claude', 'session_id': sup_b},
                            'targets': [{'runtime': 'codex', 'session_id': tgt}]})
                mb = root_b.record_dashboard_mandate_message('malformed task b')
                with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                    root_b.create_task({
                        'id': 'tb', 'supervisor_id': 'rb', 'mode': 'completion', 'target_ids': [tgt],
                        'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                        'instruction': 'Steal', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                        'statements': [mb['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mb['ref']]}},
                    }, baseline={sup_b: ZERO_USAGE, tgt: ZERO_USAGE})
                # Exactly one live owner: root_a's original canonical claim, untouched; root_b never got one.
                self.assertEqual(root_a.ledger().holder(tgt)['task_id'], 'ta')
                self.assertEqual(root_a.ledger().holder(tgt)['state_root'], str(root_a.root))
                root_a.conn.execute("UPDATE tasks SET payload=json_set(payload,'$.target_ids',json_array(?)) WHERE id='ta'", (tgt,))
                root_a.task_state({'id': 'ta', 'revision': root_a.task('ta')['revision'], 'action': 'cancel', 'reason': 'done'})
            finally:
                root_a.close()
                root_b.close()

    def test_m3_review4_p0_ledger_refuses_non_canonical_claim_keys_not_aliases(self):
        """commit_claim_sets() and holder() accept only an exactly canonical session id as a claim key and
        refuse, naming the key, rather than canonicalize one that is not: no alias resolution anywhere."""
        root = Store(Path(self.tmp.name) / 's3-review4-ledger-refuses-noncanonical')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                      'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = root.record_dashboard_mandate_message('ledger refuses noncanonical')
            root.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            ledger = root.ledger()
            with self.assertRaisesRegex(ledger_module.LedgerError, 'is not a canonical session id'):
                ledger.holder(tgt.upper())
            with self.assertRaisesRegex(ledger_module.LedgerError, 'is not a canonical session id'):
                ledger.holder(tgt.replace('-', ''))

            def alive_free(*_a, **_kw):
                return 'free', None

            def commit_noop():
                pass

            for noncanonical_of in (str.upper, lambda s: s.replace('-', '')):
                with self.assertRaisesRegex(ledger_module.LedgerError, 'is not a canonical session id'):
                    ledger.commit_claim_sets({'t1': [noncanonical_of(tgt)]}, str(root.root), alive_free, commit_noop)
            self.assertEqual(ledger.holder(tgt)['task_id'], 't1')
        finally:
            root.close()

    def test_m3_review4_p1_cli_create_task_canonicalizes_target_before_observation(self):
        """cli.create_task() canonicalizes target_ids before any observation: observe.baseline() reads
        target_ids back out of data itself and matches each one against binding's own canonical
        participant_runtimes to pick its runtime, so an uppercase target under a cross-runtime binding
        must still be probed under its own (not the supervisor's) runtime."""
        store = Store(Path(self.tmp.name) / 's3-review4-cli-runtime')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'codex', 'session_id': sup},
                       'targets': [{'runtime': 'claude', 'session_id': tgt}]})
            ref = self._register_message(store, sup)
            t_codex = FakeTransport('codex', {sup})
            t_claude = FakeTransport('claude', {tgt})
            transports = {'codex': t_codex, 'claude': t_claude}
            t_for = lambda b: transports[b['runtime']]
            spec = self._task_spec(ref, supervisor_id='lead', target_ids=[tgt.upper()], op_sid=sup)
            created = supervision_cli.create_task(store, t_for, spec)
            self.assertEqual(created['target_ids'], [tgt])
            self.assertTrue(any(c[:3] == ('observe', 'claude', tgt) for c in t_claude.calls),
                            'the target was not probed under its own (Claude) runtime')
            self.assertFalse(any(c[2] == tgt for c in t_codex.calls),
                             "the target was wrongly probed under the supervisor's (Codex) runtime")
        finally:
            store.close()

    def test_m3_review4_p1_task_payload_refuses_duplicated_target_after_canonicalization(self):
        """_task_payload() refuses a target listed twice once canonicalized, even when the two spellings
        differ (case or hyphens), so two inputs that canonicalize to the one target never silently
        collapse into a one-item list the caller did not ask for."""
        root = Store(Path(self.tmp.name) / 's3-review4-duplicated-target')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                      'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = root.record_dashboard_mandate_message('duplicated target')
            with self.assertRaisesRegex(StoreError, 'must not list the same target twice'):
                root.create_task({
                    'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt, tgt.upper()],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                    'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
                }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        finally:
            root.close()

    def test_m3_review4_p1_exception_right_after_begin_leaves_both_write_locks_free(self):
        """Each BEGIN sits inside the handler that rolls it back: a BEGIN IMMEDIATE that succeeds for real
        at the SQLite level but whose own call still raises (the one shape an asynchronous interruption or
        a wrapped connection can produce) must still be rolled back, on both the state connection
        (Store.transaction()) and the ledger connection (Ledger._transaction()), leaving neither write lock
        held -- proven by a second, independent connection taking both locks at once right after, with
        nothing closed by the test in between."""
        class FailAfterRealBegin:
            """Delegate BEGIN IMMEDIATE to the real connection (so the lock is genuinely taken), then raise
            -- as if an exception landed between the statement succeeding and Python ever seeing that."""
            def __init__(self, inner, err):
                self._inner = inner
                self._err = err

            def execute(self, sql, *args, **kwargs):
                result = self._inner.execute(sql, *args, **kwargs)
                if sql.strip().upper() == 'BEGIN IMMEDIATE':
                    raise self._err
                return result

            def __getattr__(self, name):
                return getattr(self._inner, name)

        root = Store(Path(self.tmp.name) / 's3-review4-begin-exception')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                      'targets': [{'runtime': 'codex', 'session_id': tgt}]})

            live = root.conn
            boom = RuntimeError('exception right after state BEGIN IMMEDIATE')
            root.conn = FailAfterRealBegin(live, boom)
            try:
                with self.assertRaises(RuntimeError):
                    with root.transaction():
                        pass
            finally:
                root.conn = live
            fresh = Store(root.root)
            try:
                with fresh.transaction():
                    with fresh.ledger()._transaction():
                        pass
            finally:
                fresh.close()

            live_ledger = root.ledger().conn
            boom2 = RuntimeError('exception right after ledger BEGIN IMMEDIATE')
            root._ledger.conn = FailAfterRealBegin(live_ledger, boom2)
            try:
                with self.assertRaises(RuntimeError):
                    with root.ledger()._transaction():
                        pass
            finally:
                root._ledger.conn = live_ledger
            fresh2 = Store(root.root)
            try:
                with fresh2.transaction():
                    with fresh2.ledger()._transaction():
                        pass
            finally:
                fresh2.close()
        finally:
            root.close()

    def test_m3_review4_p1_removed_claude_target_with_two_workers_preserves_both_identifiers(self):
        """Worker identifiers are opaque and never run through any canonicalization: removing a Claude
        target that has two workers must retire both, distinctly, by their own real identifiers and their
        own real spend -- not collapse them into one key, which an earlier canonicalize-on-load attempt
        at this same fix did (it mapped a worker id that is not a UUID to None, the same key for every
        such worker)."""
        root = Store(Path(self.tmp.name) / 's3-review4-two-workers')
        try:
            sup = str(uuid.uuid4())
            tgt_claude = str(uuid.uuid4())
            tgt_keep = str(uuid.uuid4())
            worker_1 = 'worker-session-alpha'
            worker_2 = 'worker-session-beta'
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup},
                      'targets': [{'runtime': 'claude', 'session_id': tgt_claude}, {'runtime': 'codex', 'session_id': tgt_keep}]})
            mandate = root.record_dashboard_mandate_message('two workers')
            root.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt_claude, tgt_keep],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo',
                'acceptance': [{'text': 'Done', 'owner': tgt_claude}, {'text': 'Also', 'owner': tgt_keep}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt_claude: ZERO_USAGE, tgt_keep: ZERO_USAGE,
                        worker_1: {'total': 3, 'input': 3, 'cached_input': 0, 'output': 0},
                        worker_2: {'total': 7, 'input': 7, 'cached_input': 0, 'output': 0}})
            root.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                tgt_claude, 'claude',
                json.dumps({'status': 'idle', 'usage': {'total': 9, 'input': 9, 'cached_input': 0, 'output': 0},
                           'workers': {worker_1: {'usage': {'total': 11, 'input': 11, 'cached_input': 0, 'output': 0}},
                                       worker_2: {'usage': {'total': 23, 'input': 23, 'cached_input': 0, 'output': 0}}}}),
                None, time.time(), None,
            ))
            task = root.task('t1')
            updated = root.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt_keep], 'acceptance': [{'id': 'A2', 'text': 'Also', 'owner': tgt_keep}]},
            }, baseline={tgt_keep: ZERO_USAGE})

            by_session = updated.get('retired_by_session', {})
            self.assertEqual(by_session.get(tgt_claude), 9)
            self.assertEqual(by_session.get(worker_1), 8, 'worker_1 (11 - baseline 3) preserved by its own identifier')
            self.assertEqual(by_session.get(worker_2), 16, 'worker_2 (23 - baseline 7) preserved by its own identifier, distinct from worker_1')
            self.assertNotIn(None, by_session, 'no worker identifier collapsed into a null key')
            self.assertEqual(len(by_session), 3, 'root target plus both workers, each its own distinct entry')
        finally:
            root.close()

    def test_m3_review5_ledger_full_scan_refuses_rewritten_key_for_a_different_target(self):
        """commit_claim_sets() and holder() check every persisted claim key under their own write lock,
        not only the ones a narrower SQL filter would fetch: a stored claim key rewritten directly (upper
        case, or without hyphens) under a target no one here is even asking about is still caught and
        refused, naming the key, when a second state root commits or looks up a claim for a completely
        different, canonical target."""
        for noncanonical_of in (str.upper, lambda s: s.replace('-', '')):
            tgt_a = str(uuid.uuid4())
            tgt_b = str(uuid.uuid4())
            root_a = Store(Path(self.tmp.name) / ('s3-review5-scan-a-' + noncanonical_of(tgt_a)))
            root_b = Store(Path(self.tmp.name) / ('s3-review5-scan-b-' + noncanonical_of(tgt_a)))
            try:
                sup_a = str(uuid.uuid4())
                root_a.bind({'id': 'ra', 'supervisor': {'runtime': 'claude', 'session_id': sup_a},
                            'targets': [{'runtime': 'codex', 'session_id': tgt_a}]})
                ma = root_a.record_dashboard_mandate_message('scan a')
                root_a.create_task({
                    'id': 'ta', 'supervisor_id': 'ra', 'mode': 'completion', 'target_ids': [tgt_a],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Hold', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt_a}],
                    'statements': [ma['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [ma['ref']]}},
                }, baseline={sup_a: ZERO_USAGE, tgt_a: ZERO_USAGE})
                # Rewrite the persisted claim key directly, under a different target entirely: a lookup
                # keyed by tgt_b's own canonical form would never fetch this row by an exact-match filter.
                root_a.ledger().conn.execute('UPDATE claims SET session_id=? WHERE session_id=?', (noncanonical_of(tgt_a), tgt_a))

                sup_b = str(uuid.uuid4())
                root_b.bind({'id': 'rb', 'supervisor': {'runtime': 'claude', 'session_id': sup_b},
                            'targets': [{'runtime': 'codex', 'session_id': tgt_b}]})
                mb = root_b.record_dashboard_mandate_message('scan b')
                with self.assertRaisesRegex(StoreError, 'is not a canonical session id'):
                    root_b.create_task({
                        'id': 'tb', 'supervisor_id': 'rb', 'mode': 'completion', 'target_ids': [tgt_b],
                        'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                        'instruction': 'Unrelated', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt_b}],
                        'statements': [mb['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mb['ref']]}},
                    }, baseline={sup_b: ZERO_USAGE, tgt_b: ZERO_USAGE})
                self.assertIsNone(root_b.conn.execute("SELECT 1 FROM tasks WHERE id='tb'").fetchone(), 'nothing was committed')
                with self.assertRaisesRegex(ledger_module.LedgerError, 'is not a canonical session id'):
                    root_b.ledger().holder(tgt_b)
            finally:
                # The full scan refuses every later commit on this shared ledger while the malformed row
                # stands, by design (an account-wide structure fails closed on any detected corruption
                # until it is fixed): clean it up before this test's next iteration, or the next Store it
                # opens, rather than let it brick an unrelated later test on the same shared ledger.
                root_a.ledger().conn.execute('DELETE FROM claims WHERE session_id=?', (noncanonical_of(tgt_a),))
                root_a.close()
                root_b.close()

    def test_m3_review5_first_contract_record_reads_as_free(self):
        """A record of the first contract (schema 1, written before 'mode' existed at all) never held a
        claim: _claim_alive() reads it as free, not unknown, so a real task elsewhere can claim a target
        it names without being refused over a record that could never have claimed anything."""
        s1_root = Path(self.tmp.name) / 's1-review5-first-contract'
        _make_schema1_root(s1_root)
        s1 = Store(s1_root)
        try:
            status, detail = s1._claim_alive(str(s1_root), 'old-task', TGT_SID)
            self.assertEqual((status, detail), ('free', None))
        finally:
            s1.close()

    def test_m3_review5_repeated_stored_target_staged_once_and_retired_once(self):
        """A target stored twice, as an earlier release that did not dedupe on write could have left it,
        is one target: _stage_claim() stages it once, and update_task() retires its baseline once when it
        is removed, not once per duplicate -- which would otherwise mark an already-correctly-retired
        target as unknown a second time."""
        tgt = str(uuid.uuid4())
        staged = {}
        dummy = Store(Path(self.tmp.name) / 's3-review5-stage-dummy')
        try:
            dummy._stage_claim(staged, 't1', {'mode': 'completion', 'target_ids': [tgt, tgt]})
            self.assertEqual(staged['t1'], [tgt], 'a repeated stored target is staged once')
        finally:
            dummy.close()

        def set_target_ids(store, task_id, target_ids):
            row = store.conn.execute('SELECT payload FROM tasks WHERE id=?', (task_id,)).fetchone()
            payload = json.loads(row[0])
            payload['target_ids'] = target_ids
            store.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), task_id))

        root = Store(Path(self.tmp.name) / 's3-review5-retire-repeated')
        try:
            sup = str(uuid.uuid4())
            tgt_drop = str(uuid.uuid4())
            tgt_keep = str(uuid.uuid4())
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                      'targets': [{'runtime': 'codex', 'session_id': tgt_drop}, {'runtime': 'codex', 'session_id': tgt_keep}]})
            mandate = root.record_dashboard_mandate_message('retire repeated')
            root.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt_drop, tgt_keep],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo',
                'acceptance': [{'text': 'Done', 'owner': tgt_drop}, {'text': 'Also', 'owner': tgt_keep}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt_drop: ZERO_USAGE, tgt_keep: ZERO_USAGE})
            # Rewrite the stored payload directly with the duplicate, as an earlier release that did not
            # dedupe on write could have left it.
            set_target_ids(root, 't1', [tgt_drop, tgt_drop, tgt_keep])
            root.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                tgt_drop, 'codex',
                json.dumps({'status': 'idle', 'usage': {'total': 50, 'input': 50, 'cached_input': 0, 'output': 0}, 'workers': {}}),
                None, time.time(), None,
            ))
            task = root.task('t1')
            updated = root.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt_keep], 'acceptance': [{'id': 'A2', 'text': 'Also', 'owner': tgt_keep}]},
            }, baseline={tgt_keep: ZERO_USAGE})
            by_session = updated.get('retired_by_session', {})
            self.assertEqual(by_session.get(tgt_drop), 50, 'retired once, from baseline 0 to usage 50')
            self.assertNotIn(tgt_drop, updated.get('retired_unknown', []),
                             'the duplicate must not mark an already-retired target unknown a second time')
            self.assertEqual(
                root.conn.execute('SELECT count(*) FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt_drop)).fetchone()[0], 0,
            )
        finally:
            root.close()

    def test_m3_review5_nested_transaction_refused_on_each_connection(self):
        """A transaction attempted on a connection that already has one open is refused immediately,
        before any rollback handling runs, leaving the caller's own open transaction untouched: true for
        both Store.transaction() and Ledger._transaction()."""
        root = Store(Path(self.tmp.name) / 's3-review5-nested')
        try:
            with root.transaction():
                with self.assertRaisesRegex(StoreError, 'nested transactions are refused'):
                    with root.transaction():
                        pass
                self.assertTrue(root.conn.in_transaction, "the outer state transaction must be untouched")
            ledger = root.ledger()
            with ledger._transaction():
                with self.assertRaisesRegex(ledger_module.LedgerError, 'nested transactions are refused'):
                    with ledger._transaction():
                        pass
                self.assertTrue(ledger.conn.in_transaction, "the outer ledger transaction must be untouched")
        finally:
            root.close()

    def test_m3_review5_cli_create_task_canonicalizes_operator_before_observation(self):
        """cli.create_task() canonicalizes the operator session, not only target_ids, before any
        observation: observe.baseline() reads operator_channel/operator_session_id straight out of data,
        so an uppercase operator session under a cross-runtime binding must still be probed under its own
        (not the supervisor's) runtime and observed under the one identity the task actually stores."""
        store = Store(Path(self.tmp.name) / 's3-review5-cli-operator-runtime')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            op = str(uuid.uuid4())
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'codex', 'session_id': sup},
                       'targets': [{'runtime': 'claude', 'session_id': tgt}, {'runtime': 'claude', 'session_id': op}]})
            ref = self._register_message(store, op)
            t_codex = FakeTransport('codex', {sup})
            t_claude = FakeTransport('claude', {tgt, op})
            transports = {'codex': t_codex, 'claude': t_claude}
            t_for = lambda b: transports[b['runtime']]
            spec = self._task_spec(ref, supervisor_id='lead', target_ids=[tgt], op_sid=op.upper())
            created = supervision_cli.create_task(store, t_for, spec)
            self.assertEqual(created['operator_session_id'], op)
            self.assertTrue(any(c[:3] == ('observe', 'claude', op) for c in t_claude.calls),
                            "the operator was not probed under its own (Claude) runtime, in canonical form")
        finally:
            store.close()

    def test_m3_review5_observe_raise_triggers_reactivation_attaches_committed_result(self):
        """observe.raise_triggers() reactivates a blocked task, inside its own store.transaction(), when
        an operator spoke: a StateCommittedError raised on that same transaction's exit must carry the
        reactivated task as its result, attached from inside the transaction, the way every other caller
        of Store.reactivate() already does, not left None for a caller to re-read fallibly."""
        def build(suffix):
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store = Store(Path(self.tmp.name) / ('s3-review5-triggers-' + suffix))
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('triggers ' + suffix)
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'session', 'runtime': 'claude', 'session_id': sup}, 'operator_session_id': sup,
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            task = store.task('t1')
            store.task_state({'id': 't1', 'revision': task['revision'], 'action': 'block', 'reason': 'setup',
                              'remaining': ['Proceed?'],
                              'park': {'reason': 'operator-input', 'completed': 'half', 'cites': [mandate['ref']],
                                       'questions': [{'matter': 'Proceed?', 'options': ['Yes', 'No'], 'recommendation': 'Yes'}]}})
            return store, sup

        def attempt(store, sup):
            task = store.task('t1')
            seen = {sup: {'messages': [{'origin': 'operator', 'ref': 'op-manual-reactivate', 'id': 'm1'}]}}
            return observe.raise_triggers(store, task, seen, time.time())

        # Discover the first ledger statement whose failure lands after commit_state() already ran, the
        # same way the other sweeps here do, with an ordinary RuntimeError first.
        first_post_commit_n = None
        n = 1
        while first_post_commit_n is None:
            store, sup = build(f'discover-{n}')
            try:
                live = store.ledger().conn
                store._ledger.conn = FailOnCall(live, lambda sql: True, RuntimeError(f'discover boom N={n}'), n)
                try:
                    attempt(store, sup)
                except StateCommittedError:
                    first_post_commit_n = n
                except Exception:
                    pass
                finally:
                    store._ledger.conn = live
            finally:
                store.close()
            n += 1
            self.assertLess(n, 80, 'discovery did not find a post-commit ledger statement')

        store, sup = build('real')
        try:
            live = store.ledger().conn
            store._ledger.conn = FailOnCall(live, lambda sql: True, RuntimeError(f'real boom N={first_post_commit_n}'), first_post_commit_n)
            try:
                with self.assertRaises(StateCommittedError) as caught:
                    attempt(store, sup)
            finally:
                store._ledger.conn = live
            self.assertIsNotNone(caught.exception.result, 'StateCommittedError.result was None')
            self.assertEqual(caught.exception.result['id'], 't1')
            self.assertEqual(caught.exception.result['status'], 'active', 'the reactivated task, not the still-blocked one')
        finally:
            store.close()

    def test_m3_review5_cli_rejects_duplicated_target_before_observation(self):
        """cli.create_task() and cli.update_task_cli() reject a duplicated target before any observation,
        not only once store.create_task()/update_task() re-validates after the fact: no transport call
        for the duplicated target happens at all."""
        store = Store(Path(self.tmp.name) / 's3-review5-cli-duplicate')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'codex', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            ref = self._register_message(store, sup)
            t_codex = FakeTransport('codex', {sup, tgt})
            t_for = lambda b: t_codex
            spec = self._task_spec(ref, supervisor_id='lead', target_ids=[tgt, tgt.upper()], op_sid=sup)
            with self.assertRaisesRegex(StoreError, 'must not list the same target twice'):
                supervision_cli.create_task(store, t_for, spec)
            self.assertFalse(any(c[0] == 'observe' for c in t_codex.calls), 'no observation before the duplicate was rejected')

            task = store.create_task(
                self._task_spec(ref, supervisor_id='lead', target_ids=[tgt], op_sid=sup),
                baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE},
            )
            t_codex.calls.clear()
            with self.assertRaisesRegex(StoreError, 'must not list the same target twice'):
                supervision_cli.update_task_cli(store, t_for, {
                    'id': task['id'], 'revision': task['revision'], 'changes': {'target_ids': [tgt, tgt.upper()]},
                })
            self.assertFalse(any(c[0] == 'observe' for c in t_codex.calls), 'no observation before the duplicate was rejected')
        finally:
            store.close()

    def test_m3_review7_p0_root_identity_canonicalized_and_old_spelling_claims_safe(self):
        """A state root given through a non-existent intermediate directory and .. is canonicalized to
        its real identity, after the symlink checks, so a later removal of that intermediate component
        never makes _claim_alive() read a still-live claim's own database as absent: the canonical form
        of state_root gets an independent try before free is actually returned."""
        base = Path(self.tmp.name) / 's3-review7-p0-root'
        real_root = base / 'persistent'
        noncanonical = base / 'through' / '..' / 'persistent'

        store = Store(noncanonical)
        try:
            self.assertEqual(store.root, real_root.resolve())
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p0 root')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            holder = store.ledger().holder(tgt)
            self.assertEqual(holder['state_root'], str(real_root.resolve()), 'the claim must be recorded under the canonical root identity')

            # A claim recorded under an old, non-canonical spelling (as an earlier release, or a stray
            # write, could have left it) must still read as held, not confirmed absent, when the raw
            # spelling cannot stat() because its own intermediate directory never existed in this form.
            store.ledger().conn.execute('UPDATE claims SET state_root=? WHERE session_id=?', (str(noncanonical), tgt))
            status, detail = store._claim_alive(str(noncanonical), 't1', tgt)
            self.assertEqual((status, detail), ('held', None))
        finally:
            store.close()

    def test_m3_review7_p1_scheduler_retries_completed_challenge_whose_park_still_awaits_application(self):
        """A challenge review that committed as done, whose park was never actually moved out of
        'challenging' (a ledger fault mid-apply_challenge(), for instance, right after the review's own
        verdict committed), is retried on the next tick from its own stored verdict: the park reaches a
        terminal outcome instead of staying challenging forever, ignored by every later tick."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-retry-challenge')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 retry')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            task = store.task('t1')
            store.task_state({'id': 't1', 'revision': task['revision'], 'action': 'block', 'reason': 'x', 'remaining': ['Q'],
                              'park': {'reason': 'operator-input', 'completed': 'half', 'cites': [mandate['ref']],
                                       'questions': [{'matter': 'Q', 'options': ['Y', 'N'], 'recommendation': 'Y'}]}})
            park_id = store.conn.execute("SELECT id FROM parks WHERE task_id='t1' ORDER BY created_at DESC").fetchone()[0]
            with store.transaction():
                store.conn.execute("UPDATE parks SET status='challenging' WHERE id=?", (park_id,))
                rev_id = store.review_request('t1', 'challenge', 'park', park_id=park_id)
            verdict = {'constraint_is_operators': False, 'authorized_action': None, 'answerable': True,
                      'verdict': 'uphold', 'action': None, 'position': 'x'}
            with store.transaction():
                store.conn.execute("UPDATE reviews SET status='done',finished_at=?,verdict=? WHERE id=?", (time.time(), json.dumps(verdict), rev_id))
            self.assertEqual(store.conn.execute('SELECT status FROM parks WHERE id=?', (park_id,)).fetchone()[0], 'challenging')

            sched = Scheduler(store, transport=None, now=time.time())
            sched._reviews()

            park_status = store.conn.execute('SELECT status FROM parks WHERE id=?', (park_id,)).fetchone()[0]
            self.assertNotEqual(park_status, 'challenging', 'a committed-done challenge must still be applied, not left stuck forever')
        finally:
            store.close()

    def test_m3_review8_p1_scheduler_retries_unavailable_challenge_whose_park_still_awaits_application(self):
        """A challenge review that committed as unavailable, whose park was never actually moved out of
        'challenging' (a ledger fault mid-apply_challenge(), for instance, right after collect() committed
        the unavailable status), is retried on the next tick exactly like a committed-done one: the park
        reaches a terminal outcome instead of staying challenging forever, which would otherwise refuse a
        dashboard reply to it indefinitely."""
        store = Store(Path(self.tmp.name) / 's3-review8-p1-retry-unavailable-challenge')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 retry unavailable')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            task = store.task('t1')
            store.task_state({'id': 't1', 'revision': task['revision'], 'action': 'block', 'reason': 'x', 'remaining': ['Q'],
                              'park': {'reason': 'operator-input', 'completed': 'half', 'cites': [mandate['ref']],
                                       'questions': [{'matter': 'Q', 'options': ['Y', 'N'], 'recommendation': 'Y'}]}})
            park_id = store.conn.execute("SELECT id FROM parks WHERE task_id='t1' ORDER BY created_at DESC").fetchone()[0]
            with store.transaction():
                store.conn.execute("UPDATE parks SET status='challenging' WHERE id=?", (park_id,))
                rev_id = store.review_request('t1', 'challenge', 'park', park_id=park_id)
            with store.transaction():
                # collect()'s own shape for an unavailable verdict: status='unavailable', verdict column
                # left NULL (nothing to apply from, by design -- apply_challenge() falls back to
                # {'unavailable': True} when this column is NULL).
                store.conn.execute("UPDATE reviews SET status='unavailable',finished_at=? WHERE id=?", (time.time(), rev_id))
            self.assertEqual(store.conn.execute('SELECT status FROM parks WHERE id=?', (park_id,)).fetchone()[0], 'challenging')

            sched = Scheduler(store, transport=None, now=time.time())
            sched._reviews()

            park_status = store.conn.execute('SELECT status FROM parks WHERE id=?', (park_id,)).fetchone()[0]
            self.assertNotEqual(park_status, 'challenging', 'a committed-unavailable challenge must still be applied, not left stuck forever')
        finally:
            store.close()

    def test_m3_review7_p1_raise_triggers_reloads_task_before_deciding_dashboard_reactivation(self):
        """observe.raise_triggers() reloads task and binding inside its own transaction before deciding
        whether an operator message reactivates a blocked task: a task whose operator channel was
        switched to dashboard after the caller's own (now stale) copy was read must not be reactivated
        by a native message anymore."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-reload')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 reload')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'session', 'runtime': 'claude', 'session_id': sup}, 'operator_session_id': sup,
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            task = store.task('t1')
            store.task_state({'id': 't1', 'revision': task['revision'], 'action': 'block', 'reason': 'x', 'remaining': ['Q'],
                              'park': {'reason': 'operator-input', 'completed': 'half', 'cites': [mandate['ref']],
                                       'questions': [{'matter': 'Q', 'options': ['Y', 'N'], 'recommendation': 'Y'}]}})
            stale_task = store.task('t1')  # The caller's own copy, read before the channel switch below.

            # Switched to dashboard after the caller's own read: reactivation via a native message must
            # now be refused, deciding on what the task is now, not on the stale copy's operator_channel.
            payload = json.loads(store.conn.execute("SELECT payload FROM tasks WHERE id='t1'").fetchone()[0])
            payload['operator_channel'] = {'kind': 'dashboard'}
            payload['operator_session_id'] = 'dashboard'
            store.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), 't1'))

            seen = {sup: {'messages': [{'origin': 'operator', 'ref': 'op-manual-native', 'id': 'm1'}]}}
            result = observe.raise_triggers(store, stale_task, seen, time.time())
            self.assertEqual(result['status'], 'blocked', 'a task now using a dashboard channel must not be reactivated by a native message')
        finally:
            store.close()

    def test_m3_review7_p1_review_launch_does_not_overwrite_an_invalidated_review(self):
        """review.launch() does not overwrite an invalidated review's status with running: a task
        update that invalidated a convergence review while its process was already starting must leave
        that invalidation standing, and the process this launch just started is stopped, not left
        running unobserved by anything."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-launch-race')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 launch race')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            task = store.task('t1')
            with store.transaction():
                rev_id = store.review_request('t1', 'convergence', 'step-overrun:x')
            # Invalidated (as a concurrent task update's _fence() would do) before launch() reaches its
            # own final status update, simulating the race window while its subprocess is starting.
            with store.transaction():
                store.conn.execute("UPDATE reviews SET status='invalidated' WHERE id=?", (rev_id,))
            review_row = dict(store.conn.execute('SELECT * FROM reviews WHERE id=?', (rev_id,)).fetchone())
            binding = store.binding('r1')
            old_env = os.environ.get('PA2S_SUPERVISION_REVIEW_COMMAND')
            os.environ['PA2S_SUPERVISION_REVIEW_COMMAND'] = json.dumps([sys.executable, '-c', 'import time; time.sleep(5)'])
            try:
                pid = review.launch(store, review_row, task, binding, now=time.time())
            finally:
                if old_env is None:
                    os.environ.pop('PA2S_SUPERVISION_REVIEW_COMMAND', None)
                else:
                    os.environ['PA2S_SUPERVISION_REVIEW_COMMAND'] = old_env
            self.assertIsNone(pid, "launch() must report nothing usable once its own review was invalidated out from under it")
            self.assertEqual(store.conn.execute('SELECT status FROM reviews WHERE id=?', (rev_id,)).fetchone()[0], 'invalidated')
        finally:
            store.close()

    def test_m3_review8_p1_review_launch_oserror_does_not_overwrite_invalidated_status(self):
        """review.launch()'s own OSError handler (Popen itself failing to start the process at all) does
        not overwrite an invalidated review's status with 'unavailable': conditional on 'requested', like
        the success path just below it, not an unconditional UPDATE."""
        store = Store(Path(self.tmp.name) / 's3-review8-p1-launch-oserror-race')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 launch oserror race')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            task = store.task('t1')
            with store.transaction():
                rev_id = store.review_request('t1', 'convergence', 'step-overrun:x')
            # Invalidated (as a concurrent task update's _fence() would do) before launch() even tries
            # Popen, simulating the race landing before the OSError itself fires.
            with store.transaction():
                store.conn.execute("UPDATE reviews SET status='invalidated' WHERE id=?", (rev_id,))
            review_row = dict(store.conn.execute('SELECT * FROM reviews WHERE id=?', (rev_id,)).fetchone())
            binding = store.binding('r1')
            old_env = os.environ.get('PA2S_SUPERVISION_REVIEW_COMMAND')
            # A nonexistent executable: Popen() itself raises OSError (FileNotFoundError) before any
            # process starts, reaching launch()'s except OSError branch directly.
            os.environ['PA2S_SUPERVISION_REVIEW_COMMAND'] = json.dumps(['/no/such/review-runner-binary'])
            try:
                pid = review.launch(store, review_row, task, binding, now=time.time())
            finally:
                if old_env is None:
                    os.environ.pop('PA2S_SUPERVISION_REVIEW_COMMAND', None)
                else:
                    os.environ['PA2S_SUPERVISION_REVIEW_COMMAND'] = old_env
            self.assertIsNone(pid)
            self.assertEqual(store.conn.execute('SELECT status FROM reviews WHERE id=?', (rev_id,)).fetchone()[0], 'invalidated',
                             "launch()'s OSError handler must not overwrite an invalidation with 'unavailable'")
        finally:
            store.close()

    def test_m3_review7_p1_review_deliver_revalidates_target_removed_before_dispatch(self):
        """review.deliver() re-validates membership and generation under the state lock right up to
        dispatch, not from checks made before transport selection alone: a target removed from the task
        during that window -- here, truly concurrently, while control.check_board_veto() is running
        inside deliver() itself -- must never receive the pending intervention."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-deliver-race')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
            mandate = store.record_dashboard_mandate_message('p1 deliver race')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                tgt, 'codex', json.dumps({'status': 'idle', 'queue': [], 'unknown': []}), None, time.time(), None,
            ))
            task = store.task('t1')
            with store.transaction():
                store._state('t1', review_message={'review_id': 'rev-x', 'target': tgt, 'text': 'Do it', 'generation': task['generation']})
            task = store.task('t1')

            class RecordingTransport:
                def __init__(self):
                    self.sent = []

                def send(self, session_id, event_id, message, allow_busy=True):
                    self.sent.append(session_id)
                    return {'status': 'delivered'}

            real_veto = review.control.check_board_veto

            def racing_veto(checked_task):
                # Removed from the task while deliver() is already past its own early checks, replaced
                # by tgt2: a true concurrent update, not a stale copy deliver() was merely handed.
                store.update_task({
                    'id': 't1', 'revision': store.task('t1')['revision'],
                    'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Done', 'owner': tgt2}]},
                }, baseline={tgt2: ZERO_USAGE})
                return real_veto(checked_task)

            review.control.check_board_veto = racing_veto
            try:
                transport = RecordingTransport()
                result = review.deliver(store, transport, task, time.time())
            finally:
                review.control.check_board_veto = real_veto
            # The concurrent update's own _fence() already cleared review_message, so this call's own
            # re-read sees it replaced, not merely a stale target match -- "nothing of this one is left
            # to send" -- but the property that matters is the same either way: never sent.
            self.assertIsNone(result)
            self.assertEqual(transport.sent, [], 'the removed target must never receive the intervention')
        finally:
            store.close()

    def test_m3_review8_p1_review_deliver_serializes_dispatch_against_task_updates(self):
        """review.deliver() holds the state lock across the ledger record, the send and the delivery
        record, not only the re-validation before them: a concurrent update_task() -- on an independent
        connection to the same root, attempted while the send is actually in flight -- cannot complete
        until this transaction is over, so it can never land in the old window between validation and
        dispatch and have its target removal miss the message that window used to still let through."""
        store = Store(Path(self.tmp.name) / 's3-review8-p1-deliver-serialized')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
            mandate = store.record_dashboard_mandate_message('p1 deliver serialized')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                tgt, 'codex', json.dumps({'status': 'idle', 'queue': [], 'unknown': []}), None, time.time(), None,
            ))
            task = store.task('t1')
            with store.transaction():
                store._state('t1', review_message={'review_id': 'rev-y', 'target': tgt, 'text': 'Do it', 'generation': task['generation']})
            task = store.task('t1')

            outcome = {}
            # Opened and its own busy_timeout shortened up front, before the racing window: Store.__init__
            # runs its own version-check transaction, which would otherwise itself contend for the lock
            # under the (still 10-second) default and make this test slow without exercising anything new.
            second = Store(store.root)
            second.conn.execute('PRAGMA busy_timeout=200')

            class RacingTransport:
                def send(self, session_id, event_id, message, allow_busy=True):
                    try:
                        other_task = second.task('t1')
                        second.update_task({
                            'id': 't1', 'revision': other_task['revision'],
                            'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Done', 'owner': tgt2}]},
                        }, baseline={tgt2: ZERO_USAGE})
                        outcome['concurrent_update'] = 'succeeded'
                    except sqlite3.OperationalError as error:
                        outcome['concurrent_update'] = str(error)
                    return {'status': 'delivered'}

            try:
                result = review.deliver(store, RacingTransport(), task, time.time())
            finally:
                second.close()
            self.assertIn('locked', outcome.get('concurrent_update', ''),
                          'a concurrent update_task() attempted while send() is in flight must be blocked by '
                          'the state lock deliver() still holds, not free to run and remove the target first')
            self.assertEqual(result, 'queued')
            self.assertEqual(store.task('t1')['target_ids'], [tgt], 'the blocked concurrent update must never have taken effect')
        finally:
            store.close()

    def test_m3_review7_p1_apply_convergence_target_fallback_only_for_json_null(self):
        """apply_convergence()'s fallback to the first open item's owner is for a JSON null target
        only: an empty or whitespace-only string is refused, like a named target no longer the task's
        own, not silently redirected to an arbitrary owner."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-convergence-target')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 convergence target')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            task = store.task('t1')
            with store.transaction():
                rev_id = store.review_request('t1', 'convergence', 'step-overrun:x')
                store._state('t1', review_generations={rev_id: task['generation']})
            review_row = dict(store.conn.execute('SELECT * FROM reviews WHERE id=?', (rev_id,)).fetchone())
            verdict = {'on_shortest_path': False, 'shortest_path': 'x', 'cut': [], 'touches_operator': False,
                      'target': '   ', 'intervention': 'Do something', 'question': None}
            task = store.task('t1')
            outcome = review.apply_convergence(store, review_row, task, verdict, time.time())
            self.assertEqual(outcome, {'effect': 'none'})
            self.assertIsNone(store.counters('t1')['state'].get('review_message'), 'a malformed target must never be redirected to an arbitrary owner')
        finally:
            store.close()

    def test_m3_review7_p1_allowance_used_percent_none_validated_before_admission_and_tracking(self):
        """A scanner can report an allowance object with used_percent=None while still marking it
        present: observe_session() never stores such a reading (treating it as unknown instead), and
        admission refuses an allowance_percent task whenever a spender's reading is like this, rather
        than letting it reach spend()'s or track_allowance()'s own arithmetic on used_percent."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-allowance-admission')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})

            class BadAllowanceTransport:
                timeout = 10

                def observe(self, session_id, cursor=None, workers_since=None):
                    return {'status': 'idle', 'flags': [], 'can_accept_input': True, 'queue': [], 'turns': [],
                            'messages': [], 'usage': {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0},
                            'allowance': {'used_percent': None, 'resets_at': 9999999999, 'at': 100}, 'workers': [], 'unknown': []}

            observe.observe_session(store, BadAllowanceTransport(), sup, 'codex', time.time())
            observe.observe_session(store, BadAllowanceTransport(), tgt, 'codex', time.time())
            snap = store.session(sup, runtime='codex')
            self.assertNotIn('allowance', snap, 'a non-numeric used_percent must never be stored as a real reading')
            self.assertIn('allowance', snap.get('unknown', []), 'and must be reported unknown instead')

            mandate = store.record_dashboard_mandate_message('p1 allowance admission')
            with self.assertRaisesRegex(StoreError, 'allowance window'):
                store.create_task({
                    'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                    'statements': [mandate['ref']],
                    'limits': {'spend': {'unit': 'allowance_percent', 'target': 50, 'ceiling': 90, 'cites': [mandate['ref']]}},
                }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        finally:
            store.close()

    def test_m3_review8_p1_valid_allowance_rejects_bad_resets_at_and_oversized_percent(self):
        """valid_allowance() rejects a string resets_at and an oversized integer used_percent without
        itself raising: a string resets_at raises TypeError in a later comparison (track_allowance()'s
        own resets_at > resets_at + 60), and an oversized int raises OverflowError converting to a float
        (math.isfinite() itself does this for an int too large), either of which would otherwise leave
        spend apparently readable instead of reporting the reading as unknown."""
        self.assertFalse(valid_allowance({'used_percent': 10, 'resets_at': 'tomorrow'}), 'a non-numeric resets_at must be rejected, not raise')
        self.assertFalse(valid_allowance({'used_percent': 10 ** 400}), 'an oversized used_percent must be rejected, not raise OverflowError')
        self.assertFalse(valid_allowance({'used_percent': 10, 'resets_at': 10 ** 400}), 'an oversized resets_at must be rejected, not raise OverflowError')
        self.assertTrue(valid_allowance({'used_percent': 10, 'resets_at': 123456}))
        self.assertTrue(valid_allowance({'used_percent': 10}), 'resets_at is optional and its absence alone must not fail validation')

        store = Store(Path(self.tmp.name) / 's3-review8-p1-allowance-bad-resets-at')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})

            class BadResetsAtTransport:
                def observe(self, session_id, cursor=None, workers_since=None):
                    return {'status': 'idle', 'flags': [], 'can_accept_input': True, 'queue': [], 'turns': [],
                            'messages': [], 'usage': {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0},
                            'allowance': {'used_percent': 10, 'resets_at': 'not-a-timestamp'}, 'workers': [], 'unknown': []}

            observe.observe_session(store, BadResetsAtTransport(), tgt, 'codex', time.time())
            snap = store.session(tgt, runtime='codex')
            self.assertNotIn('allowance', snap, 'a non-numeric resets_at must never be stored as a real reading')
            self.assertIn('allowance', snap.get('unknown', []), 'and must be reported unknown instead, not reach arithmetic downstream')
        finally:
            store.close()

    def test_m3_review7_p1_track_allowance_keeps_newest_reading_after_its_spender_is_removed(self):
        """observe.track_allowance() keeps the newest accepted reading's used_percent even once the
        spender that held it is no longer part of the task: a lower used_percent from an older reading
        on a remaining spender must never drop measured spend back down on the next tick."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-allowance-newest')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
            mandate = store.record_dashboard_mandate_message('p1 allowance newest')
            zero = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}
            for sid, used_percent, at in ((sup, 0, 50), (tgt, 6, 100)):
                store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                    sid, 'codex', json.dumps({'status': 'idle', 'usage': zero,
                                              'allowance': {'used_percent': used_percent, 'resets_at': 9999999999, 'at': at}}),
                    None, time.time(), None,
                ))
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'allowance_percent', 'target': 50, 'ceiling': 90, 'cites': [mandate['ref']]}},
            }, baseline={sup: zero, tgt: zero})
            task = store.task('t1')
            observe.track_allowance(store, task, time.time())
            tracker = store.counters('t1')['state']['allowance']
            self.assertEqual(tracker['last'], 6)

            # tgt (holding the newest reading) is removed, replaced by tgt2, whose own reading is
            # older and lower.
            store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                tgt2, 'codex', json.dumps({'status': 'idle', 'usage': zero,
                                          'allowance': {'used_percent': 0, 'resets_at': 9999999999, 'at': 60}}),
                None, time.time(), None,
            ))
            task = store.task('t1')
            store.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Done', 'owner': tgt2}]},
            }, baseline={tgt2: zero})
            task = store.task('t1')
            observe.track_allowance(store, task, time.time())
            tracker = store.counters('t1')['state']['allowance']
            self.assertEqual(tracker['last'], 6, 'the newest accepted reading must not be dropped by an older one on a remaining spender')
        finally:
            store.close()

    def test_m3_review8_p1_track_allowance_accepts_a_changed_reading_with_indistinguishable_timestamp(self):
        """Only a reading strictly older than what is already tracked is rejected: one with a missing or
        equal timestamp to the tracked reading's own must still be accepted when its used_percent has
        changed, the way this was read before timestamps were tracked at all -- a reading of 10% then 30%
        with indistinguishable timestamps must move spend from 10 to 30, not stay stuck at 10."""
        store = Store(Path(self.tmp.name) / 's3-review8-p1-allowance-indistinguishable-timestamp')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 allowance indistinguishable timestamp')
            zero = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}
            # Both sessions report the same used_percent at each step: with every 'at' missing, which of
            # the two a tie-broken max() happens to pick must never matter to this test's own assertion.
            for sid in (sup, tgt):
                store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                    sid, 'codex', json.dumps({'status': 'idle', 'usage': zero, 'allowance': {'used_percent': 10}}),
                    None, time.time(), None,
                ))
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'allowance_percent', 'target': 50, 'ceiling': 90, 'cites': [mandate['ref']]}},
            }, baseline={sup: zero, tgt: zero})
            task = store.task('t1')
            observe.track_allowance(store, task, time.time())
            tracker = store.counters('t1')['state']['allowance']
            self.assertEqual(tracker['last'], 10)

            # The next reading, used_percent changed to 30 for both, gives neither session a
            # distinguishable timestamp either -- 'at' is absent from both readings, exactly as absent
            # as it was above.
            for sid in (sup, tgt):
                store.conn.execute('UPDATE sessions SET snapshot=? WHERE session_id=? AND runtime=?', (
                    json.dumps({'status': 'idle', 'usage': zero, 'allowance': {'used_percent': 30}}), sid, 'codex',
                ))
            task = store.task('t1')
            observe.track_allowance(store, task, time.time())
            tracker = store.counters('t1')['state']['allowance']
            self.assertEqual(tracker['last'], 30, 'a changed reading must be accepted when timestamps are missing or equal, not rejected as not strictly newer')
        finally:
            store.close()

    def test_m3_review7_p1_cli_create_task_materializes_authority_before_commit(self):
        """cli.create_task() renders the authority from a preview before create_task() commits, not
        after: a registry read failing while rendering must never surface as this call having failed
        when the task it is about was, in fact, just created."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-authority-commit')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'lead', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            ref = self._register_message(store, sup)
            t_codex = FakeTransport('codex', {sup, tgt})
            t_for = lambda b: t_codex
            real_registry_message = store.registry_message

            def failing_after_commit(reference):
                if store.conn.execute("SELECT 1 FROM tasks WHERE id='task-1'").fetchone():
                    raise StoreError('registry unavailable (simulated, after commit)')
                return real_registry_message(reference)

            store.registry_message = failing_after_commit
            spec = self._task_spec(ref, supervisor_id='lead', target_ids=[tgt], op_sid=sup)
            created = supervision_cli.create_task(store, t_for, spec)
            self.assertIn('authority', created)
            self.assertEqual(store.task('task-1')['id'], 'task-1', 'the task must be created even though a post-commit registry read would fail')
        finally:
            store.close()

    def test_m3_review7_p1_cron_activate_does_not_detach_a_concurrently_won_activation(self):
        """cron.activate() decides whether to roll back an activation atomically, from bind()'s own
        report of what it did inside its own write lock, not from a status read taken before bind()
        ran: a losing activation whose own cron.apply() fails must never detach a binding a concurrent
        winner already activated."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-cron-race')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            binding_data = {'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]}

            class OkTransport:
                def metadata(self, session_id):
                    return {'id': session_id, 'canAcceptDirectInput': True, 'parentThreadId': None}

            class FailingCron:
                def __init__(self, *a, **kw):
                    pass

                def apply(self, enable, dry_run=False, **kwargs):
                    if dry_run:
                        return {'changed': False, 'crontab': ''}
                    raise RuntimeError('crontab write failed (simulated, the loser)')

            # The "winner": a real activation already landed before this call even starts.
            store.bind(binding_data)

            with self.assertRaisesRegex(Exception, 'crontab write failed'):
                activate(store, lambda rt: OkTransport(), binding_data, cron=FailingCron(), codex_path='/bin/true')

            binding = store.binding('r1')
            self.assertEqual(binding['status'], 'active', 'a loser whose own cron.apply() failed must not detach a binding it did not itself activate')
        finally:
            store.close()

    def test_m3_review7_p1_update_task_replaces_inherited_baseline_on_reentry(self):
        """A target removed under a v9.16.0-shaped record (whose baseline row was left behind instead
        of deleted, as an earlier release's own bug could) and later re-added gets a fresh baseline
        from its first fresh reading after re-entry, replacing the inherited one: nothing spent while
        it was excluded is ever charged, and spend() reports it unknown in between."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-reentry-inherited')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
            mandate = store.record_dashboard_mandate_message('p1 reentry inherited')
            zero = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}

            def usage_of(total):
                return {'total': total, 'input': total, 'cached_input': 0, 'output': 0}

            def set_usage(sid, total, at=None):
                store.conn.execute('INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)', (
                    sid, 'codex', json.dumps({'status': 'idle', 'usage': usage_of(total), 'unknown': []}),
                    None, at if at is not None else time.time(), None,
                ))

            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: zero, tgt: zero})

            # tgt spends 100 while a real participant, then is removed: retired normally, baseline gone.
            set_usage(tgt, 100)
            task = store.task('t1')
            removed = store.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Done', 'owner': tgt2}]},
            }, baseline={tgt2: zero})
            self.assertEqual(removed.get('retired_by_session', {}).get(tgt), 100)
            self.assertEqual(store.conn.execute('SELECT count(*) FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()[0], 0)

            # v9.16.0-shaped: a baseline row left behind anyway, and tgt spends 50 more while excluded
            # -- 150 total, none of it owed -- entirely before the re-entry below.
            store.conn.execute('INSERT INTO baselines VALUES(?,?,?)', ('t1', tgt, json.dumps(usage_of(100))))
            set_usage(tgt, 150, at=time.time())

            task = store.task('t1')
            store.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt], 'acceptance': [{'text': 'Done', 'owner': tgt}]},
            })
            self.assertEqual(store.conn.execute('SELECT count(*) FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()[0], 0,
                             'the inherited baseline must be replaced, not kept, and no reading from before re-entry is fresh enough yet')
            spend = store.spend(store.task('t1'))
            self.assertIn(tgt, spend['unknown'], 'with no baseline yet, spend() must report tgt unknown, not silently zero or wrong')

            # The first fresh reading after re-entry becomes the baseline (the path that already
            # baselines a newly seen worker, extended to the session itself).
            class FixedTransport:
                def __init__(self, total):
                    self.total = total

                def observe(self, session_id, cursor=None, workers_since=None):
                    return {'status': 'idle', 'usage': usage_of(self.total), 'unknown': []}

            seen_now = time.time() + 10
            result = observe.observe_session(store, FixedTransport(150), tgt, 'codex', seen_now)
            observe.worker_baselines(store, store.task('t1'), {tgt: result})
            self.assertEqual(store.conn.execute('SELECT usage FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()[0],
                             json.dumps(usage_of(150)))
            spend = store.spend(store.task('t1'))
            # 100: the legitimately retired spend from tgt's first window, and nothing more -- the 50
            # spent while excluded (100 to 150) is not in this delta at all, since 150 is now the
            # baseline; the buggy, kept-inherited-baseline shape would show 150 here (100 retired plus
            # 150-100, double-charging the excluded 50).
            self.assertEqual(spend['lower_bound'], 100, 'nothing spent while tgt was excluded must be charged on re-entry')

            # Further spend after re-entry is the only thing counted on top of the legitimate 100.
            observe.observe_session(store, FixedTransport(160), tgt, 'codex', seen_now + 10)
            spend = store.spend(store.task('t1'))
            self.assertEqual(spend['lower_bound'], 110)
        finally:
            store.close()

    def test_m3_review7_p1_update_task_defers_baseline_for_unreadable_workers_until_fresh(self):
        """A target re-added while its workers are unreadable (observe_session() inheriting their
        previous usage) gets no baseline for those workers until a reading that is actually fresh:
        nothing spent while a worker was excluded or unreadable is ever charged."""
        store = Store(Path(self.tmp.name) / 's3-review7-p1-reentry-worker-unreadable')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
            mandate = store.record_dashboard_mandate_message('p1 reentry worker unreadable')
            zero = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}

            def usage_of(total):
                return {'total': total, 'input': total, 'cached_input': 0, 'output': 0}

            worker = 'worker-session-alpha'

            class WorkerTransport:
                def __init__(self, session_total, worker_total):
                    self.session_total = session_total
                    self.worker_total = worker_total

                def observe(self, session_id, cursor=None, workers_since=None):
                    seen = {'status': 'idle', 'usage': usage_of(self.session_total), 'unknown': []}
                    if self.worker_total is not None:
                        seen['workers'] = [{'id': worker, 'usage': usage_of(self.worker_total), 'created_at': 1.0}]
                    else:
                        seen['workers'] = [{'id': worker, 'created_at': 1.0}]
                    return seen

            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: zero, tgt: zero})
            # The worker's first reading, before removal, establishes its own baseline at 20 (the same
            # path a newly seen worker always gets one from).
            first_result = observe.observe_session(store, WorkerTransport(10, 20), tgt, 'codex', time.time())
            observe.worker_baselines(store, store.task('t1'), {tgt: first_result})
            task = store.task('t1')
            store.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Done', 'owner': tgt2}]},
            }, baseline={tgt2: zero})
            self.assertEqual(store.conn.execute('SELECT count(*) FROM baselines WHERE task_id=? AND session_id=?', ('t1', worker)).fetchone()[0], 0)

            # The worker's usage climbs to 70 while excluded; the stored snapshot still carries that
            # reading (inherited, not fresh) once re-entry is attempted immediately after.
            observe.observe_session(store, WorkerTransport(10, 70), tgt, 'codex', time.time())
            task = store.task('t1')
            store.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt], 'acceptance': [{'text': 'Done', 'owner': tgt}]},
            })
            self.assertEqual(store.conn.execute('SELECT count(*) FROM baselines WHERE task_id=? AND session_id=?', ('t1', worker)).fetchone()[0], 0,
                             'a worker whose only reading at re-entry is inherited gets no baseline yet')

            # A read right after re-entry where the worker itself is unreadable (no usage at all,
            # observe_session() inheriting the prior 70): still no baseline; spend() must stay unknown
            # for it, not use the inherited 70.
            unreadable_result = observe.observe_session(store, WorkerTransport(10, None), tgt, 'codex', time.time())
            observe.worker_baselines(store, store.task('t1'), {tgt: unreadable_result})
            self.assertEqual(store.conn.execute('SELECT count(*) FROM baselines WHERE task_id=? AND session_id=?', ('t1', worker)).fetchone()[0], 0)

            # The first genuinely fresh reading, 80, becomes the baseline.
            fresh_result = observe.observe_session(store, WorkerTransport(10, 80), tgt, 'codex', time.time())
            observe.worker_baselines(store, store.task('t1'), {tgt: fresh_result})
            self.assertEqual(store.conn.execute('SELECT usage FROM baselines WHERE task_id=? AND session_id=?', ('t1', worker)).fetchone()[0],
                             json.dumps(usage_of(80)))
            spend = store.spend(store.task('t1'))
            self.assertNotIn(worker, spend['unknown'])
            # 10: the legitimately retired spend from tgt's own first window (its usage, unlike the
            # worker's, never moves off 10 in this fixture, so its own re-entry baseline -- captured by
            # this same worker_baselines() extension, from the unreadable_result read above, once tgt's
            # own reading was fresh -- nets to zero change). The worker's own delta is zero here, since
            # its baseline (80) was just set from this same reading.
            self.assertEqual(spend['lower_bound'], 10, 'nothing spent while the worker was excluded or unreadable must be charged on re-entry')

            # Further spend after the fresh baseline is the only thing counted.
            observe.observe_session(store, WorkerTransport(10, 95), tgt, 'codex', time.time())
            spend = store.spend(store.task('t1'))
            self.assertEqual(spend['lower_bound'], 25)
        finally:
            store.close()

    def test_m3_review8_p1_observe_session_marks_carried_workers_inherited_when_scan_fails(self):
        """A worker scan that fails on a read ('workers' in unknown) must mark every carried-forward
        worker record inherited, even one a strictly earlier, successful scan last marked fresh: the
        session's own observed_at still advances on such a read, so a baseline taken afterward must never
        treat that worker's stale usage as if this read had actually confirmed it."""
        store = Store(Path(self.tmp.name) / 's3-review8-p1-worker-scan-fails')
        try:
            class Transport:
                def __init__(self):
                    self.calls = 0

                def observe(self, session_id, cursor=None, workers_since=None):
                    self.calls += 1
                    base = {'status': 'idle', 'usage': {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0}}
                    if self.calls == 1:
                        return base | {'unknown': [], 'workers': [{'id': 'w1', 'usage': {'total': 20, 'input': 20, 'cached_input': 0, 'output': 0}, 'created_at': 1.0}]}
                    return base | {'unknown': ['workers']}

            tr = Transport()
            sid = str(uuid.uuid4())
            observe.observe_session(store, tr, sid, 'codex', time.time())
            snap = store.session(sid, runtime='codex')
            self.assertFalse(snap['workers']['w1']['inherited'], 'the first, genuinely fresh scan must not be marked inherited')
            observe.observe_session(store, tr, sid, 'codex', time.time())
            snap = store.session(sid, runtime='codex')
            self.assertTrue(snap['workers']['w1']['inherited'],
                            "a worker whose scan failed this read must be marked inherited, not left at the last successful read's flag")
            self.assertEqual(snap['workers']['w1']['usage']['total'], 20, "the carried usage value itself is kept, only the flag changes")
        finally:
            store.close()

    def test_m3_review8_p1_worker_baselines_skips_a_failed_observation_entirely(self):
        """worker_baselines() takes no baseline -- for the session or for any of its workers -- from an
        observation that did not actually succeed: a failed read's own result carries only the previous,
        possibly stale snapshot, which is never something this tick obtained."""
        store = Store(Path(self.tmp.name) / 's3-review8-p1-worker-baselines-failed-obs')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p1 worker baselines failed obs')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            # tgt's baseline removed afterward, as if it had just re-entered and none has been captured yet.
            store.conn.execute('DELETE FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt))
            task = store.task('t1')
            failed_seen = {tgt: {'failed': 'boom, read refused', 'snapshot': {
                'observed_at': time.time() + 1,
                'usage': {'total': 80, 'input': 80, 'cached_input': 0, 'output': 0}, 'unknown': [],
                'workers': {'w1': {'usage': {'total': 40, 'input': 40, 'cached_input': 0, 'output': 0}, 'created_at': 1.0, 'inherited': False}},
            }}}
            observe.worker_baselines(store, task, failed_seen)
            self.assertEqual(store.conn.execute('SELECT count(*) FROM baselines WHERE task_id=? AND session_id IN (?,?)', ('t1', tgt, 'w1')).fetchone()[0], 0,
                             'a failed observation must set no baseline at all, for the session or for its worker, even though its carried snapshot shows usage and an unflagged worker')
        finally:
            store.close()

    def test_m3_review8_p1_rollback_or_close_releases_lock_when_rollback_itself_is_interrupted(self):
        """rollback_or_close() closes the connection -- releasing its lock -- even when the ROLLBACK
        statement itself is interrupted, not only when it fails with an ordinary exception: catching
        only Exception would let a KeyboardInterrupt or SystemExit landing inside ROLLBACK skip the
        close() entirely, since neither is an Exception subclass. The interrupt itself, not a wrapped
        RollbackFailed, is what must propagate -- the same as everywhere else in this module."""
        class FakeConn:
            def __init__(self):
                self.closed = False

            def execute(self, sql, *a, **kw):
                raise KeyboardInterrupt('interrupted during rollback')

            def close(self):
                self.closed = True

        conn = FakeConn()
        with self.assertRaises(KeyboardInterrupt) as caught:
            ledger_module.rollback_or_close(conn, RuntimeError('original mid-transaction failure'))
        self.assertTrue(conn.closed, 'the connection must be closed (releasing its lock) even when the rollback itself is interrupted')
        self.assertEqual(str(caught.exception), 'interrupted during rollback',
                         'the interrupt itself must propagate, not get wrapped into RollbackFailed like an ordinary rollback failure')

        # An ordinary exception on rollback is unaffected: still wrapped into RollbackFailed, as before.
        class FakeConnOrdinary(FakeConn):
            def execute(self, sql, *a, **kw):
                raise RuntimeError('ordinary rollback failure')

        conn2 = FakeConnOrdinary()
        with self.assertRaises(ledger_module.RollbackFailed) as caught2:
            ledger_module.rollback_or_close(conn2, RuntimeError('original mid-transaction failure'))
        self.assertTrue(conn2.closed)
        self.assertIn('ordinary rollback failure', str(caught2.exception))

    def test_rollback_or_close_propagates_an_interrupt_that_cannot_hold_notes(self):
        """Python 3.9 and 3.10 exceptions have no add_note(): the interrupt still propagates as itself,
        and the failed rollback is printed instead of being attached to it."""
        class InterruptWithoutNotes(BaseException):
            @property
            def add_note(self):
                raise AttributeError('add_note')

        class FakeConn:
            def execute(self, sql, *a, **kw):
                raise RuntimeError('ordinary rollback failure')

            def close(self):
                pass

        error = InterruptWithoutNotes()
        printed = io.StringIO()
        with contextlib.redirect_stderr(printed), self.assertRaises(InterruptWithoutNotes) as caught:
            ledger_module.rollback_or_close(FakeConn(), error)
        self.assertIs(caught.exception, error)
        self.assertIn('rollback also failed: ordinary rollback failure', printed.getvalue())

    def test_m3_review8_p1_store_root_normalized_before_symlink_check(self):
        """A state root spelled with an unresolved ".." through a symlinked intermediate directory (as
        "/no-such-component/../bin/probe" reaches /bin on a system where /bin is a symlink to /usr/bin)
        must still be refused: normalizing lexically before the symlink check, not merely making the
        path absolute, so a real symlink a ".." would otherwise route around is never left unchecked for
        .resolve() to follow unverified."""
        base = Path(self.tmp.name) / 's3-review8-p1-symlink-normpath'
        base.mkdir(parents=True)
        real_target = base / 'real-target'
        real_target.mkdir()
        link = base / 'link-like-bin'
        link.symlink_to(real_target)
        unnormalized = base / 'no-such-component' / '..' / 'link-like-bin' / 'probe'
        with self.assertRaisesRegex(StoreError, 'symlink state path refused'):
            Store(unnormalized)
        self.assertFalse((real_target / 'probe').exists(), 'creation must never have landed through the symlink')

    def test_m3_review8_p1_ledger_path_normalized_before_symlink_check(self):
        """The same normalize-then-check-then-resolve order as store.py's own state root, applied to the
        ledger's own path."""
        base = Path(self.tmp.name) / 's3-review8-p1-ledger-symlink-normpath'
        base.mkdir(parents=True)
        real_target = base / 'real-target'
        real_target.mkdir()
        link = base / 'link-like-bin'
        link.symlink_to(real_target)
        unnormalized = base / 'no-such-component' / '..' / 'link-like-bin' / 'ledger.sqlite3'
        with self.assertRaisesRegex(ledger_module.LedgerError, 'symlink ledger path refused'):
            ledger_module.Ledger(unnormalized)
        self.assertFalse((real_target / 'ledger.sqlite3').exists(), 'creation must never have landed through the symlink')

    def test_m3_review6_p0a_ledger_path_persisted_and_refused_on_conflicting_reopen(self):
        """A state root created with an explicit ledger_path persists the ledger actually selected, not
        always the environment default: reopened without the override it reads back and uses that same
        recorded ledger (a second live task in the same root is still refused the first task's target,
        not silently checked against an unrelated, empty default ledger), reopened with the same override
        it is unaffected, and reopened with a different override it is refused outright."""
        root_dir = Path(self.tmp.name) / 's3-review6-p0a'
        explicit_ledger = Path(self.tmp.name) / 's3-review6-p0a-explicit-ledger.sqlite3'
        store = Store(root_dir, ledger_path=explicit_ledger)
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            mandate = store.record_dashboard_mandate_message('p0a')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            self.assertEqual(store.ledger_path, str(explicit_ledger.absolute()))
        finally:
            store.close()

        reopened = Store(root_dir)
        try:
            self.assertEqual(reopened.ledger_path, str(explicit_ledger.absolute()), 'reopen without an override must read back the recorded ledger')
            self.assertEqual(reopened.ledger().holder(tgt)['task_id'], 't1')
            with self.assertRaisesRegex(StoreError, 'one completion task per target'):
                reopened.create_task({
                    'id': 't2', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Steal', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                    'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
                }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        finally:
            reopened.close()

        reopened_same = Store(root_dir, ledger_path=explicit_ledger)
        reopened_same.close()

        different_ledger = Path(self.tmp.name) / 's3-review6-p0a-different-ledger.sqlite3'
        with self.assertRaisesRegex(StoreError, 'conflicts with'):
            Store(root_dir, ledger_path=different_ledger)

    def test_m3_review6_p0b_payload_cannot_shadow_row_columns(self):
        """Store.task() builds the task so the row's own columns always win over a same-named payload
        key, however it got there: a stored payload carrying status, revision, id, supervisor_id,
        generation, next_run_at, interval_seconds, created_at or updated_at must never make the task
        look different from its own row, and update_task() must still stage a claim for an active task
        whose payload carries a bogus status."""
        root = Store(Path(self.tmp.name) / 's3-review6-p0b')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                      'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
            mandate = root.record_dashboard_mandate_message('p0b')
            root.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})

            row = root.conn.execute('SELECT * FROM tasks WHERE id=?', ('t1',)).fetchone()
            clean_payload = json.loads(row['payload'])
            columns = {name: row[name] for name in row.keys() if name != 'payload'}
            for column, real_value in columns.items():
                with self.subTest(column=column):
                    bogus = (real_value + 999) if isinstance(real_value, (int, float)) and not isinstance(real_value, bool) else 'bogus-' + str(real_value)
                    payload = dict(clean_payload, **{column: bogus})
                    root.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), 't1'))
                    task = root.task('t1')
                    self.assertEqual(task[column], real_value, f'payload key {column!r} shadowed the row column')
            root.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(clean_payload), 't1'))

            # The symptom named in the finding: a payload claiming status='paused' must not stop
            # update_task() from staging a claim for a task its own row still says is active. Proven by
            # changing target_ids in the same update, not merely leaving it alone: tgt's claim already
            # existed from creation and would read back unchanged whether or not this update re-staged
            # anything, so only a target actually swapped in this call, newly claimed in the ledger, can
            # show that _stage_claim() really ran rather than being skipped over the shadowed status.
            payload = dict(clean_payload, status='paused')
            root.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), 't1'))
            updated = root.update_task({
                'id': 't1', 'revision': root.task('t1')['revision'],
                'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Done', 'owner': tgt2}]},
            }, baseline={tgt2: ZERO_USAGE})
            self.assertEqual(updated['status'], 'active')
            self.assertIsNone(root.ledger().holder(tgt), 'the dropped target must be released, not merely never visited')
            self.assertEqual(root.ledger().holder(tgt2)['task_id'], 't1', 'the newly added target must be staged, proving _stage_claim() ran')
        finally:
            root.close()

    def test_m3_review6_p1c_async_exceptions_at_every_statement_leave_both_locks_free(self):
        """KeyboardInterrupt or SystemExit injected at any statement of Store.transaction(), on either
        connection, propagates exactly as raised -- never wrapped, never swallowed -- and leaves neither
        write lock held: a trivial transaction on each connection, right after, with nothing closed by
        the test in between, still commits. Only faults after the state commit leave a live task,
        with its matching ledger claim."""
        def build(suffix):
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            store = Store(Path(self.tmp.name) / ('s3-review6-p1c-' + suffix))
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}]})
            store._sweep_ref = store.record_dashboard_mandate_message('p1c ' + suffix)['ref']
            store._sweep_sup, store._sweep_tgt = sup, tgt
            return store

        def attempt(store):
            sup, tgt = store._sweep_sup, store._sweep_tgt
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [store._sweep_ref], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [store._sweep_ref]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})

        boundary = self._ledger_commit_boundary(build, attempt)
        for exc_type in (KeyboardInterrupt, SystemExit):
            for conn_name in ('state', 'ledger'):
                n = 1
                while True:
                    store = build(f'{exc_type.__name__}-{conn_name}-{n}')
                    try:
                        live = store.conn if conn_name == 'state' else store.ledger().conn
                        boom = exc_type(f'{exc_type.__name__} at {conn_name} N={n}')
                        wrapper = FailOnCall(live, lambda sql: True, boom, n)
                        if conn_name == 'state':
                            store.conn = wrapper
                        else:
                            store._ledger.conn = wrapper
                        try:
                            attempt(store)
                            completed = True
                        except exc_type as caught:
                            completed = False
                            self.assertIs(caught, boom, f'{exc_type.__name__}/{conn_name} N={n}: not preserved as-is')
                        finally:
                            if conn_name == 'state':
                                store.conn = live
                            else:
                                store._ledger.conn = live
                        if completed:
                            self.assertFalse(wrapper.fired, f'{exc_type.__name__}/{conn_name} N={n}: the injected '
                                             f'{exc_type.__name__} fired but never reached attempt() -- it was swallowed')
                            self.assertEqual(wrapper._count, n - 1,
                                             f'{exc_type.__name__}/{conn_name}: counted {wrapper._count} statements at completion, expected {n - 1}')
                        else:
                            self.assertTrue(wrapper.fired, f'{exc_type.__name__}/{conn_name} N={n}: attempt() raised without the injected fault ever firing')
                        committed = completed or (conn_name == 'ledger' and n > boundary)
                        row = store.conn.execute("SELECT 1 FROM tasks WHERE id='t1'").fetchone()
                        self.assertEqual(row is not None, committed, f'{exc_type.__name__}/{conn_name} N={n}: unexpected task state')
                        _assert_claims_invariant(self, store)
                        with store.transaction():
                            pass
                        with store.ledger()._transaction():
                            pass
                    finally:
                        store.close()
                    if completed:
                        if conn_name == 'ledger':
                            self.assertGreater(n, boundary + 2, 'the second post-commit statement was never interrupted')
                        break
                    n += 1
                    self.assertLess(n, 80, f'{exc_type.__name__}/{conn_name} sweep did not terminate within 80 statements')

    def test_m3_review7_p1b_python_line_interruption_sweep_leaves_locks_free(self):
        """A KeyboardInterrupt injected at every Python line (via sys.settrace, not only every SQL
        statement) executed in store.py or ledger.py during a target replacement still leaves both write
        locks free: a nested try entered right as a generator frame resumes past its own yield can skip
        straight past the outer frame's own finally when an asynchronous exception lands exactly there,
        a gap no statement-level injection (which always lets the real BEGIN/COMMIT run before raising)
        can ever land inside."""
        import store as store_module_for_trace
        import ledger as ledger_module_for_trace
        target_files = {store_module_for_trace.__file__, ledger_module_for_trace.__file__}

        # Built once; every run opens a copy of those files, in new inodes at the same path, so no run sees
        # what another one left and the operation's own line count stays the same.
        base, saved = Path(self.tmp.name) / 's3-review7', Path(self.tmp.name) / 's3-review7-saved'
        base.mkdir(mode=0o700)

        def build():
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            store = Store(base / 'state', ledger_path=base / 'ledger.sqlite3')
            store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                       'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
            mandate = store.record_dashboard_mandate_message('lines')
            store.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            store.close()
            shutil.copytree(base, saved)
            return tgt2

        def reopen():
            shutil.rmtree(base)
            shutil.copytree(saved, base)
            store = Store(base / 'state')
            # The interrupts are raised inside this process: what a power cut would find on the disk is not
            # in question, so SQLite may skip fsync. The locks and the journal are the same.
            for conn in (store.conn, store.ledger().conn):
                conn.execute('PRAGMA synchronous=OFF')
            return store

        def attempt(store, tgt2):
            task = store.task('t1')
            store.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Also', 'owner': tgt2}]},
            }, baseline={tgt2: ZERO_USAGE})

        tgt2 = build()
        n = max_n = 0
        while n <= max_n:
            store = reopen()
            try:
                count = [0]
                injected = []

                def tracer(frame, event, arg, n=n, count=count, injected=injected):
                    if frame.f_code.co_filename not in target_files:
                        return None
                    if event == 'line':
                        count[0] += 1
                        if count[0] == n:
                            error = KeyboardInterrupt(f'line interrupt at n={n}')
                            injected.append(error)
                            raise error
                    return tracer

                sys.settrace(tracer)
                caught = None
                try:
                    attempt(store, tgt2)
                    completed = True
                except BaseException as error:
                    completed = False
                    caught = error
                finally:
                    sys.settrace(None)
                if n:
                    self.assertEqual(count[0], n, f'only {count[0]} of {max_n} lines reached at n={n}')
                    # The injection actually fired at this index (count reached n at some point): a
                    # mutation that swallows it somewhere -- letting attempt() return as if nothing
                    # happened, or re-raising a different exception of its own -- must not pass as if
                    # this index had nothing to interrupt. Exactly one KeyboardInterrupt is ever raised
                    # per attempt (count only increases, so count[0]==n fires once), and the one that
                    # propagates out of attempt() must be that exact object, not a substitute.
                    self.assertFalse(completed, f'n={n}: the injection reached count={count[0]} (>= n) but '
                                     'attempt() still completed normally -- the raised KeyboardInterrupt must have been swallowed')
                    self.assertEqual(len(injected), 1, f'n={n}: expected exactly one injected interrupt, got {len(injected)}')
                    self.assertIs(caught, injected[0], f'n={n}: a different exception object propagated than '
                                 'the one the tracer actually raised -- it must never be re-wrapped or substituted')
                else:
                    self.assertTrue(completed, f'uninterrupted operation raised {caught!r}')
                # Both databases' own write locks, and whichever of the two rollback paths the caught
                # exception's unwinding actually went through (state's own, or the ledger's), must be
                # free again: either of these would hang on the connection's busy_timeout and then raise
                # "database is locked" if rollback_or_close left either held.
                with store.transaction():
                    pass
                with store.ledger()._transaction():
                    pass
            finally:
                store.close()
            if n == 0:
                max_n = count[0]
                self.assertGreater(max_n, 0)
            n += 1

    def test_m3_review6_p1d_p1e_repeated_stored_target_through_update_removal_and_scheduler(self):
        """A task created by an earlier release with a repeated target (v9.16.0-shaped: one that did not
        dedupe target_ids on write) still accepts an instruction-only update, retires the target once
        when it is removed, and is observed by the scheduler's closing-set and spend-ceiling
        interruption exactly once per target, not once per duplicate."""
        def set_target_ids(store, task_id, target_ids):
            row = store.conn.execute('SELECT payload FROM tasks WHERE id=?', (task_id,)).fetchone()
            payload = json.loads(row[0])
            payload['target_ids'] = target_ids
            store.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (json.dumps(payload), task_id))

        root = Store(Path(self.tmp.name) / 's3-review6-p1de')
        try:
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            other_tgt = str(uuid.uuid4())
            root.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                      'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': other_tgt}]})
            mandate = root.record_dashboard_mandate_message('p1de')
            root.create_task({
                'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
                'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
            }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
            # A v9.16.0-shaped stored record: the same target listed twice, as a release that did not
            # dedupe on write could have left it.
            set_target_ids(root, 't1', [tgt, tgt])

            # Instruction-only update must not reject the inherited duplicate.
            task = root.task('t1')
            self.assertEqual(task['target_ids'], [tgt], 'the read side must already see one distinct target')
            updated = root.update_task({'id': 't1', 'revision': task['revision'], 'changes': {'instruction': 'retry'}})
            self.assertEqual(updated['instruction'], 'retry')
            self.assertEqual(updated['target_ids'], [tgt])

            # Re-corrupt it the same way, then remove the target (replacing it with the binding's other
            # one, since a completion task's target_ids cannot go empty): its baseline is retired once.
            set_target_ids(root, 't1', [tgt, tgt])
            root.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                tgt, 'codex',
                json.dumps({'status': 'idle', 'usage': {'total': 40, 'input': 40, 'cached_input': 0, 'output': 0}, 'workers': {}}),
                None, time.time(), None,
            ))
            task = root.task('t1')
            removed = root.update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [other_tgt], 'acceptance': [{'text': 'Also', 'owner': other_tgt}]},
            }, baseline={other_tgt: ZERO_USAGE})
            self.assertEqual(removed.get('retired_by_session', {}).get(tgt), 40)
        finally:
            root.close()

        # A fresh completion task, corrupted the same way, drives the scheduler's own reads directly.
        root2 = Store(Path(self.tmp.name) / 's3-review6-p1de-sched')
        try:
            sup2 = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            root2.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup2},
                       'targets': [{'runtime': 'codex', 'session_id': tgt2}]})
            mandate2 = root2.record_dashboard_mandate_message('p1de sched')
            root2.create_task({
                'id': 'ts', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt2],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt2}],
                'statements': [mandate2['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate2['ref']]}},
            }, baseline={sup2: ZERO_USAGE, tgt2: ZERO_USAGE})
            set_target_ids(root2, 'ts', [tgt2, tgt2])
            task_s = root2.task('ts')
            sched = Scheduler(root2, transport=None, now=time.time())

            # 'waiting' (status active with a flag) satisfies both: _closing_set() lists a waiting target,
            # and running_turn gives _interrupt() a real turn to stop.
            root2.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                tgt2, 'codex', json.dumps({'status': 'active', 'flags': ['needs-input'], 'queue': [], 'unknown': [],
                                           'running_turn': {'id': 'turn-1', 'started_at': 100}}), None, time.time(), None,
            ))
            with root2.transaction():
                root2.conn.execute("INSERT INTO items VALUES(?,?,?,?,?,?,?)", ('ts', 'A2', tgt2, 'Close it', 'open', '[]', None))
            members, working = sched._closing_set(task_s)
            self.assertEqual(len(members), 1, 'the closing set must list the repeated target once, not once per duplicate')

            t_codex = FakeTransport('codex', {sup2, tgt2})
            sched.transport = {'codex': t_codex}
            sched._interrupt(task_s)
            interrupt_calls = [c for c in t_codex.calls if c[0] == 'interrupt']
            self.assertEqual(len(interrupt_calls), 1, 'the spend-ceiling interruption must fire exactly once, not once per duplicate')
        finally:
            root2.close()

    def test_m3_review2_p1_statement_level_fault_sweep_across_lifecycle_operations(self):
        self._rollback_failure_hits = 0

        def base(suffix, two_targets=False, binding_id='b1'):
            # Fresh, never-reused session ids per (operation, connection): the sweep deliberately leaves a
            # live claim behind at the end of its last, real (uninjected) attempt, and that claim must
            # never collide with a different sweep's targets on the one shared account ledger.
            sup = str(uuid.uuid4())
            tgt = str(uuid.uuid4())
            tgt2 = str(uuid.uuid4())
            store = Store(Path(self.tmp.name) / ('s3-sweep-' + suffix))
            targets = [{'runtime': 'codex', 'session_id': tgt}]
            if two_targets:
                targets.append({'runtime': 'codex', 'session_id': tgt2})
            store.bind({'id': binding_id, 'supervisor': {'runtime': 'claude', 'session_id': sup}, 'targets': targets})
            mandate = store.record_dashboard_mandate_message('sweep ' + suffix)
            store._sweep_ref = mandate['ref']
            store._sweep_sup, store._sweep_tgt, store._sweep_tgt2 = sup, tgt, tgt2
            return store

        def task_spec(store, task_id, binding_id, target_ids):
            return {
                'id': task_id, 'supervisor_id': binding_id, 'mode': 'completion', 'target_ids': list(target_ids),
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Work', 'scope': 'Repo',
                'acceptance': [{'text': 'Done', 'owner': target_ids[0]}],
                'statements': [store._sweep_ref],
                'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [store._sweep_ref]}},
            }

        def park_spec(store):
            return {'reason': 'operator-input', 'completed': 'half', 'cites': [store._sweep_ref],
                    'questions': [{'matter': 'Proceed?', 'options': ['Yes', 'No'], 'recommendation': 'Yes'}]}

        def zero_baseline(*sids):
            return {sid: ZERO_USAGE for sid in sids}

        # create
        def build_create(conn_name):
            return base('create-' + conn_name)

        def attempt_create(store):
            store.create_task(task_spec(store, 'tc', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))

        self._sweep_lifecycle_statement_failures('create', build_create, attempt_create)

        # update, swapping targets
        def build_update(conn_name):
            store = base('update-' + conn_name, two_targets=True)
            store.create_task(task_spec(store, 'tu', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            return store

        def attempt_update(store):
            task = store.task('tu')
            store.update_task({
                'id': 'tu', 'revision': task['revision'],
                'changes': {'target_ids': [store._sweep_tgt2], 'acceptance': [{'text': 'Done', 'owner': store._sweep_tgt2}]},
            }, baseline=zero_baseline(store._sweep_tgt2))

        self._sweep_lifecycle_statement_failures('update', build_update, attempt_update)

        # block
        def build_block(conn_name):
            store = base('block-' + conn_name)
            store.create_task(task_spec(store, 'tbl', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            return store

        def attempt_block(store):
            task = store.task('tbl')
            store.task_state({'id': 'tbl', 'revision': task['revision'], 'action': 'block', 'reason': 'sweep',
                              'remaining': ['Proceed?'], 'park': park_spec(store)})

        self._sweep_lifecycle_statement_failures('block', build_block, attempt_block)

        # resume (from paused)
        def build_resume(conn_name):
            store = base('resume-' + conn_name)
            store.create_task(task_spec(store, 'tr', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            task = store.task('tr')
            store.task_state({'id': 'tr', 'revision': task['revision'], 'action': 'pause', 'reason': 'setup'})
            return store

        def attempt_resume(store):
            task = store.task('tr')
            store.task_state({'id': 'tr', 'revision': task['revision'], 'action': 'resume', 'reason': 'sweep'})

        self._sweep_lifecycle_statement_failures('resume', build_resume, attempt_resume)

        # complete/cancel (cancel, which needs no evidence or closed items)
        def build_cancel(conn_name):
            store = base('cancel-' + conn_name)
            store.create_task(task_spec(store, 'tcl', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            return store

        def attempt_cancel(store):
            task = store.task('tcl')
            store.task_state({'id': 'tcl', 'revision': task['revision'], 'action': 'cancel', 'reason': 'sweep'})

        self._sweep_lifecycle_statement_failures('cancel', build_cancel, attempt_cancel)

        # detach
        def build_detach(conn_name):
            store = base('detach-' + conn_name)
            store.create_task(task_spec(store, 'tdt', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            return store

        def attempt_detach(store):
            store.detach({'id': 'b1', 'reason': 'sweep'})

        self._sweep_lifecycle_statement_failures('detach', build_detach, attempt_detach)

        # reattach
        def build_reattach(conn_name):
            store = base('reattach-' + conn_name)
            store.create_task(task_spec(store, 'tra', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            store.detach({'id': 'b1', 'reason': 'setup'})
            store._sweep_binding_data = {'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': store._sweep_sup},
                                         'targets': [{'runtime': 'codex', 'session_id': store._sweep_tgt}]}
            return store

        def attempt_reattach(store):
            store.bind(store._sweep_binding_data)

        self._sweep_lifecycle_statement_failures('reattach', build_reattach, attempt_reattach, expect_ledger_commit=False)

        # reactivation (Store.reactivate(), as called from inside an existing transaction)
        def build_reactivation(conn_name):
            store = base('reactivation-' + conn_name)
            store.create_task(task_spec(store, 'tre', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            task = store.task('tre')
            store.task_state({'id': 'tre', 'revision': task['revision'], 'action': 'block', 'reason': 'setup',
                              'remaining': ['Proceed?'], 'park': park_spec(store)})
            return store

        def attempt_reactivation(store):
            with store.transaction() as staged:
                store.reactivate('tre', 'sweep-ref', staged)

        self._sweep_lifecycle_statement_failures('reactivation', build_reactivation, attempt_reactivation,
                                                 expect_committed_result=False)

        # dashboard reply
        def build_dashboard_reply(conn_name):
            store = base('dashreply-' + conn_name)
            store.create_task(task_spec(store, 'tdr', 'b1', [store._sweep_tgt]),
                              baseline=zero_baseline(store._sweep_sup, store._sweep_tgt))
            task = store.task('tdr')
            store.task_state({'id': 'tdr', 'revision': task['revision'], 'action': 'block', 'reason': 'setup',
                              'remaining': ['Proceed?'], 'park': park_spec(store)})
            park_row = store.conn.execute("SELECT id FROM parks WHERE task_id='tdr' ORDER BY created_at DESC").fetchone()
            with store.transaction():
                store.conn.execute("UPDATE parks SET status='parked' WHERE id=?", (park_row[0],))
            store._sweep_park_id = park_row[0]
            return store

        def attempt_dashboard_reply(store):
            store.record_dashboard_operator_reply('tdr', store._sweep_park_id, 'reply text')

        self._sweep_lifecycle_statement_failures('dashboard-reply', build_dashboard_reply, attempt_dashboard_reply)

        # Most (operation, connection) combinations above do reach the rollback-failure path; a count this
        # low would mean the probe itself regressed (for example, FailAfterBeginAndRollback no longer
        # tracking BEGIN IMMEDIATE), silently turning every one of those assertions into a no-op skip.
        self.assertGreaterEqual(self._rollback_failure_hits, 10, 'rollback-failure probe barely fired across the sweep')


if __name__ == '__main__':
    unittest.main()
