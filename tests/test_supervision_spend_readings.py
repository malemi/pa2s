"""Table-driven proof for the one defect family across observe.py and store.py's spend/baseline/
allowance/usage code: a number this observation did not actually obtain, or that is not a number, used
as if it were a current reading. Low-level, direct Store/observe calls (as in test_supervision_cross_runtime.py),
not the CLI: these matrices exercise the exact mechanics the rules describe.
"""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
SUPERVISION_DIR = ROOT / 'shared/supervision'
DASH_DIR = ROOT / 'shared/dashboard'
for _p in (SUPERVISION_DIR, DASH_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# Every Store() this module creates also gets an explicit ledger_path of its own, inside the test's
# own temporary directory; this is a second, independent guard against a forgotten argument ever
# reaching the real ~/.local/state ledger -- valid under both pytest and plain `unittest`.
_XDG_GUARD_DIR = None
_XDG_GUARD_PREVIOUS = None


def setUpModule():
    global _XDG_GUARD_DIR, _XDG_GUARD_PREVIOUS
    _XDG_GUARD_DIR = tempfile.TemporaryDirectory(prefix='mrcall-ai-kit-test-xdg-')
    _XDG_GUARD_PREVIOUS = os.environ.get('XDG_STATE_HOME')
    os.environ['XDG_STATE_HOME'] = _XDG_GUARD_DIR.name


def tearDownModule():
    global _XDG_GUARD_DIR, _XDG_GUARD_PREVIOUS
    if _XDG_GUARD_PREVIOUS is None:
        os.environ.pop('XDG_STATE_HOME', None)
    else:
        os.environ['XDG_STATE_HOME'] = _XDG_GUARD_PREVIOUS
    _XDG_GUARD_DIR.cleanup()
    _XDG_GUARD_DIR = None

import observe  # noqa: E402
from store import Store, StoreError, valid_usage  # noqa: E402
import data as dash_data  # noqa: E402

WORKER = 'worker-1'
FIELDS = ('total', 'input', 'cached_input', 'output')
BAD = (('string', 'oops'), ('none', None), ('bool', True), ('nan', float('nan')), ('huge', 1e30), ('negative', -5))


def usage_of(total):
    return {'total': total, 'input': total, 'cached_input': 0, 'output': 0}


ZERO_USAGE = usage_of(0)


def _task_with_target(case, name):
    """A completion task with two targets: tgt (added, removed and re-added across a test) and other
    (a stable co-target, always present, that never moves off its zero baseline)."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    store = Store(Path(tmp.name) / name, ledger_path=Path(tmp.name) / 'ledger.sqlite3')
    case.addCleanup(store.close)
    sup, tgt, other = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup},
               'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': other}]})
    mandate = store.record_dashboard_mandate_message(name)
    for sid in (sup, other):
        store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
            sid, 'codex', json.dumps({'status': 'idle', 'usage': ZERO_USAGE, 'unknown': [], 'workers': {}}), None, time.time(), None,
        ))
    store.create_task({
        'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt, other],
        'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
        'instruction': 'Work', 'scope': 'Repo',
        'acceptance': [{'text': 'Done tgt', 'owner': tgt}, {'text': 'Done other', 'owner': other}],
        'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 5000, 'ceiling': 10000, 'cites': [mandate['ref']]}},
    }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE, other: ZERO_USAGE})
    return store, sup, tgt, other


def _task_with_ceiling(case, name, target, ceiling):
    """A single-target completion task with its own, explicit tokens spend target/ceiling: for a test
    that needs the task to actually reach its ceiling and park, not the fixed 5000/10000 of
    _task_with_target()."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    store = Store(Path(tmp.name) / name, ledger_path=Path(tmp.name) / 'ledger.sqlite3')
    case.addCleanup(store.close)
    sup, tgt = str(uuid.uuid4()), str(uuid.uuid4())
    store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
    mandate = store.record_dashboard_mandate_message(name)
    store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
        sup, 'codex', json.dumps({'status': 'idle', 'usage': ZERO_USAGE, 'unknown': [], 'workers': {}}), None, time.time(), None,
    ))
    store.create_task({
        'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
        'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
        'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
        'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': target, 'ceiling': ceiling, 'cites': [mandate['ref']]}},
    }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
    return store, sup, tgt


def _remove_tgt(store, tgt, other):
    task = store.task('t1')
    return store.update_task({'id': 't1', 'revision': task['revision'],
                              'changes': {'target_ids': [other], 'acceptance': [{'text': 'Done other', 'owner': other}]}})


def _readd_tgt(store, tgt, other, baseline=None):
    task = store.task('t1')
    kwargs = {'baseline': baseline} if baseline is not None else {}
    return store.update_task({'id': 't1', 'revision': task['revision'],
                              'changes': {'target_ids': [tgt, other], 'acceptance': [{'text': 'Done tgt', 'owner': tgt}, {'text': 'Done other', 'owner': other}]}},
                             **kwargs)


def _lifecycle_survives(case, store, tgt, other):
    """status, spend(), pause, resume and removing tgt all complete without raising; returns the
    spend() computed before those mutations, for the caller's own assertions."""
    task = store.task('t1')
    case.assertIn(task['status'], ('active', 'blocked'))
    spend = store.spend(task)
    task = store.task('t1')
    store.task_state({'id': 't1', 'revision': task['revision'], 'action': 'pause', 'reason': 'matrix', 'remaining': []})
    task = store.task('t1')
    store.task_state({'id': 't1', 'revision': task['revision'], 'action': 'resume', 'reason': 'matrix', 'evidence': [], 'remaining': []})
    _remove_tgt(store, tgt, other)
    return spend


def _ro_spend(store, task):
    """The dashboard's own standalone reader (shared/dashboard/data.py's _ro_task_spend()), driven
    against the exact same, already-committed stored state Store.spend() itself just read -- a second,
    read-only connection to the same sqlite file, never the Store's own."""
    conn = sqlite3.connect(f'file:{store.path}?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        binding = store.binding(task['supervisor_id'])
        return dash_data._ro_task_spend(conn, store.schema_version, task['id'], task, binding)
    finally:
        conn.close()


def _assert_spend_parity(case, store, task, msg=''):
    """Both spend readers agree on value, lower_bound and unknown for this task's current stored
    state; returns Store.spend()'s own result for the caller's further assertions."""
    spend = store.spend(task)
    ro = _ro_spend(store, task)
    case.assertEqual(spend['value'], ro['value'], msg or 'value parity')
    case.assertEqual(spend['lower_bound'], ro['lower_bound'], msg or 'lower_bound parity')
    case.assertEqual(sorted(spend['unknown']), sorted(ro['unknown']), msg or 'unknown parity')
    return spend


class MatrixTransport:
    """A controllable transport: observe() raises (with or without a message) or returns a session and
    worker reading shaped by the cell under test."""

    def __init__(self):
        self.outcome = 'succeeds'
        self.worker_entry = 'read'
        self.session_total = 10
        self.worker_total = 10

    def observe(self, session_id, cursor=None, workers_since=None):
        if self.outcome == 'raises_message':
            raise RuntimeError('native read refused')
        if self.outcome == 'raises_empty':
            raise TimeoutError()
        seen = {'status': 'idle', 'usage': usage_of(self.session_total), 'unknown': []}
        we = self.worker_entry
        if we == 'read':
            workers, unk = [{'id': WORKER, 'usage': usage_of(self.worker_total), 'created_at': 1.0, 'fresh': True}], []
        elif we == 'fresh_false':
            workers, unk = [{'id': WORKER, 'usage': usage_of(self.worker_total), 'created_at': 1.0, 'fresh': False}], []
        elif we == 'absent':
            workers, unk = [], []
        elif we == 'invalid_usage':
            workers, unk = [{'id': WORKER, 'usage': 'not-a-usage', 'created_at': 1.0, 'fresh': True}], []
        elif we == 'read_while_unknown':
            workers, unk = [{'id': WORKER, 'usage': usage_of(self.worker_total), 'created_at': 1.0, 'fresh': True}], ['workers']
        elif we == 'absent_while_unknown':
            workers, unk = [], ['workers']
        else:
            raise AssertionError(we)
        seen['workers'] = workers
        seen['unknown'] = unk
        return seen


SESSION_OUTCOMES = ('succeeds', 'raises_message', 'raises_empty')
WORKER_ENTRIES = ('read', 'fresh_false', 'absent', 'invalid_usage', 'read_while_unknown', 'absent_while_unknown')
FRESH_ENTRIES = ('read', 'read_while_unknown')
UNKNOWN_FLAGGED_ENTRIES = ('read_while_unknown', 'absent_while_unknown')


class FreshnessMatrixTests(unittest.TestCase):
    """R1 (failure is a non-empty fact) x R2/R3 (per-record, per-observation worker freshness), proven
    across session outcome x worker entry x participation phase."""

    def test_steady_participation(self):
        for outcome in SESSION_OUTCOMES:
            for worker_entry in WORKER_ENTRIES:
                with self.subTest(outcome=outcome, worker_entry=worker_entry):
                    store, sup, tgt, other = _task_with_target(self, f'steady-{outcome}-{worker_entry}')
                    tr = MatrixTransport()
                    tr.outcome, tr.worker_entry = outcome, worker_entry
                    tr.session_total, tr.worker_total = 10, 10
                    obs1 = observe.observe_session(store, tr, tgt, 'codex', time.time())
                    observe.worker_baselines(store, store.task('t1'), {tgt: obs1})
                    tr.session_total, tr.worker_total = 25, 25
                    obs2 = observe.observe_session(store, tr, tgt, 'codex', time.time())
                    observe.worker_baselines(store, store.task('t1'), {tgt: obs2})
                    if outcome != 'succeeds':
                        self.assertTrue(obs1['failed'] and isinstance(obs1['failed'], str), 'R1: failure is a non-empty fact even for an exception with no message')
                        self.assertTrue(obs2['failed'] and isinstance(obs2['failed'], str))
                        spend = store.spend(store.task('t1'))
                        self.assertIn(tgt, spend['unknown'], 'an observation that never succeeded reports its session unknown')
                        continue
                    snap = store.session(tgt, runtime='codex')
                    record = snap['workers'].get(WORKER)
                    spend = store.spend(store.task('t1'))
                    if worker_entry == 'read':
                        self.assertFalse(record['inherited'], 'a worker the transport read this scan is fresh')
                        self.assertEqual(record['usage']['total'], 25)
                        self.assertNotIn(WORKER, spend['unknown'])
                        self.assertEqual(spend['by_session'].get(WORKER), 15, 'the confirmed increase between two fresh readings is in the lower bound')
                    elif worker_entry == 'read_while_unknown':
                        self.assertFalse(record['inherited'], 'read while the scan itself is flagged unknown is still a fresh reading')
                        self.assertEqual(record['usage']['total'], 25)
                        self.assertIn(WORKER, spend['unknown'], "R3: spend() still reports the session's workers unknown while the flag is set")
                        self.assertEqual(spend['by_session'].get(WORKER), 15, 'R3: a confirmed increase is never dropped, even while reported unknown')
                    elif worker_entry in ('absent', 'absent_while_unknown'):
                        self.assertIsNone(record, 'a worker never once returned has no record to inherit at all')
                        self.assertNotIn(WORKER, spend['by_session'])
                    else:
                        self.assertTrue(record['inherited'], 'a worker not freshly read this scan is inherited, never trusted as current')
                        self.assertIn(WORKER, spend['unknown'], 'without any fresh reading the worker has no baseline and reads unknown')
                    if worker_entry in UNKNOWN_FLAGGED_ENTRIES:
                        self.assertIn('workers', snap['unknown'], "the scan's own unknown flag is reported regardless of a readable entry inside it")
                    _lifecycle_survives(self, store, tgt, other)

    def test_reentry_after_exclusion(self):
        for outcome in SESSION_OUTCOMES:
            for worker_entry in WORKER_ENTRIES:
                with self.subTest(outcome=outcome, worker_entry=worker_entry):
                    store, sup, tgt, other = _task_with_target(self, f'reentry-{outcome}-{worker_entry}')
                    tr = MatrixTransport()
                    tr.outcome, tr.worker_entry = 'succeeds', 'read'
                    tr.session_total, tr.worker_total = 10, 10
                    obs1 = observe.observe_session(store, tr, tgt, 'codex', time.time())
                    observe.worker_baselines(store, store.task('t1'), {tgt: obs1})
                    # tgt excluded: both it and its worker spend tokens while out of the task.
                    _remove_tgt(store, tgt, other)
                    tr.session_total, tr.worker_total = 60, 90
                    observe.observe_session(store, tr, tgt, 'codex', time.time())
                    # tgt re-enters; this cell's own outcome/worker_entry governs the first read after.
                    _readd_tgt(store, tgt, other)
                    tr.outcome, tr.worker_entry = outcome, worker_entry
                    obs2 = observe.observe_session(store, tr, tgt, 'codex', time.time())
                    observe.worker_baselines(store, store.task('t1'), {tgt: obs2})
                    spend = store.spend(store.task('t1'))
                    if outcome != 'succeeds':
                        self.assertTrue(obs2['failed'] and isinstance(obs2['failed'], str))
                        self.assertIn(tgt, spend['unknown'])
                        continue
                    # 10: the legitimately retired pre-removal spend of tgt (0 -> 10) only. The 50 and 80
                    # spent on tgt and its worker while excluded (10->60, 10->90) are never in this delta,
                    # whatever this cell's own worker_entry reports about the first post-re-entry reading.
                    self.assertEqual(spend['lower_bound'], 10, 'nothing spent while tgt or its worker was excluded is ever charged on re-entry')
                    self.assertEqual(spend['by_session'].get(WORKER, 0), 0, 'the worker carries no excluded spend either')
                    if worker_entry == 'read':
                        self.assertNotIn(WORKER, spend['unknown'], 'a fresh post-re-entry reading establishes a baseline at once')
                    elif worker_entry == 'read_while_unknown':
                        self.assertIn(WORKER, spend['unknown'], "R3: still reported unknown while the scan's own flag is set, even though the reading was fresh")
                    else:
                        self.assertIn(WORKER, spend['unknown'], 'without a fresh post-re-entry reading the worker has no baseline yet')
                    if worker_entry in UNKNOWN_FLAGGED_ENTRIES:
                        self.assertIn('workers', store.session(tgt, runtime='codex')['unknown'])


def _corrupted(field, value):
    out = usage_of(50)
    out[field] = value
    return out


class CurrencyTests(unittest.TestCase):
    def setUp(self):
        self.store, _, self.tgt, self.other = _task_with_target(self, 'currency')
        task = self.store.task('t1')
        limit = dict(task['limits']['spend'], unit='currency', target=.8, ceiling=1,
                     prices={'input': 10, 'cached_input': 1, 'output': 20})
        self.store.update_task({'id': 't1', 'revision': task['revision'], 'changes': {'limits': {'spend': limit}}})
        self.start = dict(total=1000, input=900, cached_input=500, output=100, at=99)
        self.store.conn.execute('UPDATE baselines SET usage=? WHERE session_id=?', (json.dumps(self.start), self.tgt))

    def read(self, session, worker=None, nested=None):
        class Transport:
            def observe(self, session_id, **kwargs):
                if nested:
                    nested()
                workers = [{'id': WORKER, 'usage': worker, 'created_at': 1.0}] if worker else []
                return {'status': 'idle', 'usage': session, 'workers': workers}
        observe.observe_session(self.store, Transport(), self.tgt, 'codex', time.time())

    def check(self, bound, *unknown):
        task = self.store.task('t1')
        spend = _assert_spend_parity(self, self.store, task)
        self.assertEqual(spend['lower_bound'], bound)
        self.assertCountEqual(spend['unknown'], unknown)
        self.assertEqual(spend['value'], None if unknown else bound)
        self.assertEqual(bool(self.store.limits_reached(task)), bound >= 1)

    def test_partial_input_and_recovery(self):
        self.read(self.start)
        self.check(0)
        self.read(dict(self.start, total=111000, input=110900))
        self.check(1.1)
        self.read(dict(self.start, total=311000, input=None, cached_input=200500))
        self.check(1.3, self.tgt)
        self.read(dict(self.start, total=311000, input=310900, cached_input=200500))
        self.check(1.3)
        self.read(dict(self.start, total=1311000, input=1310900, cached_input=None))
        self.check(2.3, self.tgt)
        self.read(dict(self.start, total=1311000, input=1310900, cached_input=1200500))
        self.check(2.3)

    def test_overlapping_partial_workers_and_retirement(self):
        self.read(self.start, self.start)
        self.read(self.start, dict(self.start, total=111000, input=110900))
        self.check(1.1)
        cached = dict(self.start, total=311000, input=None, cached_input=200500)
        unclassified = dict(self.start, total=501000, input=500900, cached_input=None)
        self.read(unclassified, cached, nested=lambda: self.read(cached, unclassified))
        self.check(.50 + 1.49, self.tgt, WORKER)
        _remove_tgt(self.store, self.tgt, self.other)
        self.check(.50 + 1.49, self.tgt, WORKER)

    def test_delayed_partial_cannot_turn_estimate_into_exact_spend(self):
        self.read(self.start, self.start)
        partial = dict(self.start, total=201000, input=200900, cached_input=None)
        self.read(partial, partial, nested=lambda: self.read(self.start, self.start))
        self.check(.4, self.tgt, WORKER)

    def test_delayed_total_alone_remains_unknown(self):
        self.read(self.start, self.start)
        partial = dict(self.start, total=201000, input=None, output=None)
        self.read(partial, partial, nested=lambda: self.read(self.start, self.start))
        self.check(0, self.tgt, WORKER)
        _remove_tgt(self.store, self.tgt, self.other)
        self.check(0, self.tgt, WORKER)
        self.assertEqual(self.store.spend(self.store.task('t1'))['last_read_tokens'], 400000)

    def test_delayed_input_pair_without_total_remains_unknown(self):
        self.read(self.start, self.start)
        partial = dict(self.start, total=None, input=200900, cached_input=150500)
        self.read(partial, partial, nested=lambda: self.read(self.start, self.start))
        self.check(1.3, self.tgt, WORKER)
        _remove_tgt(self.store, self.tgt, self.other)
        self.check(1.3, self.tgt, WORKER)

    def test_delayed_partial_requires_progress_to_change_readability(self):
        self.read(self.start, self.start)
        partial = dict(self.start, total=None, output=50100)
        self.read(partial, partial, nested=lambda: self.read(self.start, self.start))
        self.check(2, self.tgt, WORKER)
        complete = dict(self.start, total=51000, output=50100)
        self.read(partial, partial, nested=lambda: self.read(complete, complete))
        self.check(2)
        self.read(complete, dict(partial, output=100100), nested=lambda: self.read(complete, complete))
        self.check(3, WORKER)

    def test_delayed_native_usage_compares_only_counters(self):
        self.read(self.start, self.start)
        earlier = dict(self.start, at=100, total=51000, output=50100)
        complete = dict(self.start, at=101, total=61000, output=60100)
        for delayed in (earlier, dict(earlier, total=None), dict(complete, at=100)):
            self.read(delayed, delayed, nested=lambda: self.read(complete, complete))
            self.check(2.4)
            snapshot = self.store.session(self.tgt, runtime='codex')
            self.assertEqual(snapshot['usage'], complete)
            self.assertEqual(snapshot['workers'][WORKER]['usage'], complete)
        _remove_tgt(self.store, self.tgt, self.other)
        self.check(2.4)

    def test_delayed_native_usage_advances_counters_without_replacing_metadata(self):
        self.read(self.start, self.start)
        higher = dict(self.start, at=100, total=61000, output=60100)
        latest = dict(self.start, at=101, total=51000, output=50100)
        self.read(higher, higher, nested=lambda: self.read(latest, latest))
        self.check(2.4)
        snapshot = self.store.session(self.tgt, runtime='codex')
        self.assertEqual(snapshot['usage'], dict(higher, at=101))
        self.assertEqual(snapshot['workers'][WORKER]['usage'], dict(higher, at=101))

    def test_invalid_start_and_legacy_retirement(self):
        self.read(self.start, dict(self.start, cached_input=None))
        self.check(0, WORKER)
        self.read(self.start, dict(self.start, input=500900, total=501000))
        self.check(0)
        self.read(self.start, dict(self.start, input=600900, cached_input=None, total=601000))
        self.check(.1, WORKER)
        task = self.store.task('t1')
        task['retired_spend'] = dict(input=200000, cached_input=100000, total=200000, output=0)
        self.assertEqual(_assert_spend_parity(self, self.store, task)['lower_bound'], 1.2)


class UsageMatrixTests(unittest.TestCase):
    """R4: a usage is valid only when its four counters are each a sane, non-negative number. Proven at
    every place a usage dict enters or leaves this subsystem."""

    def test_transport_session_usage(self):
        for field in FIELDS:
            for name, value in BAD:
                with self.subTest(field=field, bad=name):
                    store, sup, tgt, other = _task_with_target(self, f'u-sess-{field}-{name}')
                    bad_usage = _corrupted(field, value)

                    class T:
                        def observe(self, session_id, cursor=None, workers_since=None):
                            return {'status': 'idle', 'usage': bad_usage, 'unknown': [], 'workers': []}

                    obs = observe.observe_session(store, T(), tgt, 'codex', time.time())
                    self.assertFalse(obs.get('failed'))
                    snap = store.session(tgt, runtime='codex')
                    self.assertIn('usage', snap['unknown'], 'an invalid incoming usage is reported unknown, not stored as a trusted reading')
                    # The reading as a whole never becomes valid (it is never a baseline), but each of
                    # its OTHER, individually sane counters still advanced the last known usage -- this
                    # is what distinguishes "not stored" from "merged counter by counter".
                    self.assertFalse(valid_usage(snap.get('usage')), 'an invalid incoming usage never becomes a valid reading, whatever got merged')
                    for key in FIELDS:
                        if key != field:
                            self.assertEqual(snap['usage'][key], bad_usage[key],
                                             'a sane, non-negative counter of the reading advances the last known usage even when another is not valid')
                    spend = _lifecycle_survives(self, store, tgt, other)
                    self.assertIn(tgt, spend['unknown'])

    def test_transport_worker_usage(self):
        for field in FIELDS:
            for name, value in BAD:
                with self.subTest(field=field, bad=name):
                    store, sup, tgt, other = _task_with_target(self, f'u-work-{field}-{name}')
                    bad_usage = _corrupted(field, value)

                    class T:
                        def observe(self, session_id, cursor=None, workers_since=None):
                            return {'status': 'idle', 'usage': usage_of(10), 'unknown': [],
                                    'workers': [{'id': WORKER, 'usage': bad_usage, 'created_at': 1.0, 'fresh': True}]}

                    obs = observe.observe_session(store, T(), tgt, 'codex', time.time())
                    self.assertFalse(obs.get('failed'))
                    snap = store.session(tgt, runtime='codex')
                    record = snap['workers'][WORKER]
                    self.assertTrue(record['inherited'], 'an invalid worker usage never makes that entry fresh')
                    self.assertTrue(record.get('unreadable'), 'a worker reading the transport returned but did not accept is marked unreadable')
                    self.assertFalse(valid_usage(record.get('usage')), 'an invalid worker usage never becomes a valid reading, whatever got merged')
                    for key in FIELDS:
                        if key != field:
                            self.assertEqual(record['usage'][key], bad_usage[key],
                                             'a sane, non-negative counter of a worker reading advances its last known usage too')
                    observe.worker_baselines(store, store.task('t1'), {tgt: obs})
                    spend = _lifecycle_survives(self, store, tgt, other)
                    self.assertIn(WORKER, spend['unknown'])

    def test_caller_supplied_baseline(self):
        for field in FIELDS:
            for name, value in BAD:
                with self.subTest(field=field, bad=name):
                    store, sup, tgt, other = _task_with_target(self, f'u-base-{field}-{name}')
                    bad_usage = _corrupted(field, value)
                    _remove_tgt(store, tgt, other)
                    tr = MatrixTransport()
                    tr.session_total, tr.worker_total = 42, 42
                    observe.observe_session(store, tr, tgt, 'codex', time.time())
                    # A re-entry baseline this invalid counts as absent and is never inserted; update_task
                    # must not raise, and must fall back to the fresh, valid reading instead.
                    _readd_tgt(store, tgt, other, baseline={tgt: bad_usage})
                    row = store.conn.execute('SELECT usage FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()
                    if row is not None:
                        self.assertNotEqual(json.loads(row['usage']), bad_usage, 'the invalid caller baseline must never be the one stored')
                    spend = _lifecycle_survives(self, store, tgt, other)
                    self.assertNotIn('TypeError', str(spend))

    def test_stored_baseline_row(self):
        for field in FIELDS:
            for name, value in BAD:
                with self.subTest(field=field, bad=name):
                    store, sup, tgt, other = _task_with_target(self, f'u-storedbase-{field}-{name}')
                    bad_usage = _corrupted(field, value)
                    # Simulate a baseline row an earlier release wrote from malformed counters.
                    store.conn.execute('UPDATE baselines SET usage=? WHERE task_id=? AND session_id=?', (json.dumps(bad_usage), 't1', tgt))
                    spend = _lifecycle_survives(self, store, tgt, other)
                    self.assertIn(tgt, spend['unknown'], 'spend() reports a malformed stored baseline unknown, never raises on it')

    def test_stored_snapshot_usage(self):
        for field in FIELDS:
            for name, value in BAD:
                with self.subTest(field=field, bad=name):
                    store, sup, tgt, other = _task_with_target(self, f'u-storedsnap-{field}-{name}')
                    bad_usage = _corrupted(field, value)
                    row = store.conn.execute('SELECT snapshot FROM sessions WHERE session_id=? AND runtime=?', (tgt, 'codex')).fetchone()
                    snap = json.loads(row['snapshot']) if row else {'status': 'idle', 'unknown': [], 'workers': {}}
                    snap['usage'] = bad_usage
                    store.conn.execute('INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)',
                                      (tgt, 'codex', json.dumps(snap), None, time.time(), None))
                    # Reading it back (status) must not raise either; it is simply what was stored (a NaN
                    # compares unequal to itself, so compare via its own JSON round-trip instead).
                    self.assertEqual(json.dumps(store.session(tgt, runtime='codex')['usage'], sort_keys=True), json.dumps(bad_usage, sort_keys=True))
                    spend = _lifecycle_survives(self, store, tgt, other)
                    self.assertIn(tgt, spend['unknown'], 'a malformed stored snapshot usage is reported unknown, never raises on it')

    def test_worker_negative_counter_still_advances_total_matching_the_real_release_lower_bound(self):
        store, sup, tgt = _task_with_ceiling(self, 'w4-negative-counter', 2500, 5000)

        class T1:
            def observe(self, session_id, cursor=None, workers_since=None):
                return {'status': 'idle', 'usage': ZERO_USAGE, 'unknown': [],
                        'workers': [{'id': WORKER, 'usage': usage_of(15), 'created_at': 1.0, 'fresh': True}]}

        obs1 = observe.observe_session(store, T1(), tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: obs1})

        class T2:
            def observe(self, session_id, cursor=None, workers_since=None):
                return {'status': 'idle', 'usage': ZERO_USAGE, 'unknown': [],
                        'workers': [{'id': WORKER, 'usage': {'total': 6000, 'input': 6000, 'cached_input': -1, 'output': 0},
                                     'created_at': 1.0, 'fresh': True}]}

        observe.observe_session(store, T2(), tgt, 'codex', time.time())
        snap = store.session(tgt, runtime='codex')
        record = snap['workers'][WORKER]
        self.assertTrue(record['unreadable'], 'a worker reading with one invalid counter is never accepted as a whole')
        self.assertEqual(record['usage']['total'], 6000, 'the one sane, non-negative counter still advances the last known usage')
        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertIn(WORKER, spend['unknown'])
        self.assertEqual(spend['lower_bound'], 5985)
        reached = store.limits_reached(task)
        self.assertTrue(any(r['limit'] == 'spend' for r in reached))


class AllowanceMatrixTests(unittest.TestCase):
    """R5: an allowance reading's and a stored tracker's timestamps and counters, sanitized before any
    arithmetic touches them."""

    def _task(self, name, first_used_percent, first_at, ceiling=90):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / name, ledger_path=Path(tmp.name) / 'ledger.sqlite3')
        self.addCleanup(store.close)
        sup, tgt = str(uuid.uuid4()), str(uuid.uuid4())
        store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
        mandate = store.record_dashboard_mandate_message(name)
        self._set(store, sup, first_used_percent, first_at)
        self._set(store, tgt, first_used_percent, first_at)
        store.create_task({
            'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
            'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'allowance_percent', 'target': ceiling / 2, 'ceiling': ceiling, 'cites': [mandate['ref']]}},
        }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        return store, sup, tgt

    @staticmethod
    def _set(store, sid, used_percent, at, resets_at=9999999999):
        allowance = {'used_percent': used_percent, 'resets_at': resets_at}
        if at is not None:
            allowance['at'] = at
        store.conn.execute('INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)', (
            sid, 'codex', json.dumps({'status': 'idle', 'usage': ZERO_USAGE, 'allowance': allowance, 'unknown': [], 'workers': {}}),
            None, time.time(), None,
        ))

    def test_reading_timestamp_matrix(self):
        for tracker_at in (None, 100):
            for reading_at in (None, 50, 100, 150):
                with self.subTest(tracker_at=tracker_at, reading_at=reading_at):
                    store, sup, tgt = self._task(f'alw-{tracker_at}-{reading_at}', 10, tracker_at)
                    self._set(store, sup, 30, reading_at)
                    self._set(store, tgt, 30, reading_at)
                    observe.track_allowance(store, store.task('t1'), time.time())
                    tracker = store.counters('t1')['state']['allowance']
                    measured = tracker['last'] - tracker['base']
                    if tracker_at == 100 and reading_at == 50:
                        self.assertEqual(measured, 0, 'a reading strictly older than the tracked at is rejected; the tracker keeps its value')
                    else:
                        self.assertEqual(measured, 20, 'the used percent moved from 10 to 30: measured 20')

    def test_stored_tracker_timestamp_corruption(self):
        for field in ('resets_at', 'at'):
            with self.subTest(field=field):
                store, sup, tgt = self._task(f'alw-tscorrupt-{field}', 10, 100)
                tracker = dict(store.counters('t1')['state']['allowance'])
                tracker[field] = 'not-a-timestamp'
                store._state('t1', allowance=tracker)
                self._set(store, sup, 30, 150)
                self._set(store, tgt, 30, 150)
                observe.track_allowance(store, store.task('t1'), time.time())
                after = store.counters('t1')['state']['allowance']
                self.assertEqual(after['last'] - after['base'], 20, 'the corrupted timestamp never blocks a later valid measurement')
                self.assertNotEqual(after[field], 'not-a-timestamp', 'the corrupted field is rewritten, not carried forward forever')

    def test_stored_tracker_counter_corruption(self):
        for field in ('base', 'last', 'carried'):
            for name, value in (('string', 'oops'), ('nan', float('nan')), ('huge', 1e30)):
                with self.subTest(field=field, bad=name):
                    store, sup, tgt = self._task(f'alw-corrupt-{field}-{name}', 10, 100)
                    tracker = dict(store.counters('t1')['state']['allowance'])
                    tracker[field] = value
                    store._state('t1', allowance=tracker)
                    spend = store.spend(store.task('t1'))
                    self.assertIsNone(spend['value'], 'an unrecoverable tracker reports no value')
                    self.assertIn('allowance', spend['unknown'])
                    # A later observation must not raise either.
                    observe.track_allowance(store, store.task('t1'), time.time())

    def test_invalid_percentage_keeps_reached_lower_bound(self):
        for bad in (-1, 101):
            with self.subTest(bad=bad):
                store, sup, tgt = self._task('bad-percent', 10, 100, ceiling=10)
                task = store.task('t1')
                for at, percentage in ((101, 25), (102, bad)):
                    self._set(store, tgt, percentage, at)
                    observe.track_allowance(store, task, time.time())
                    spend = _assert_spend_parity(self, store, task)
                    self.assertEqual(spend['lower_bound'], 15)
                    self.assertTrue(store.limits_reached(task))
                self.assertIsNone(spend['value'])
                self.assertIn(tgt, spend['unknown'])

    def test_reset_adoption_carries_two_points_across_rollover(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'w6-reset-adoption', ledger_path=Path(tmp.name) / 'ledger.sqlite3')
        self.addCleanup(store.close)
        sup, tgt = str(uuid.uuid4()), str(uuid.uuid4())
        store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
        mandate = store.record_dashboard_mandate_message('w6-reset-adoption')
        self._set(store, sup, 10, 100, resets_at=None)
        self._set(store, tgt, 10, 100, resets_at=None)
        store.create_task({
            'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
            'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10, 'cites': [mandate['ref']]}},
        }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        observe.track_allowance(store, store.task('t1'), time.time())

        # 'at' (the reading's own acquisition time, 200) is distinct from resets_at (400, the window's
        # own reset time): the two must never be confused with one another.
        self._set(store, sup, 12, 200, resets_at=400)
        self._set(store, tgt, 12, 200, resets_at=400)
        observe.track_allowance(store, store.task('t1'), time.time())

        self._set(store, sup, 11, 300, resets_at=800)
        self._set(store, tgt, 11, 300, resets_at=800)
        observe.track_allowance(store, store.task('t1'), time.time())

        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['lower_bound'], 13)
        reached = store.limits_reached(task)
        self.assertTrue(any(r['limit'] == 'spend' for r in reached))


class NamedRegressionTests(unittest.TestCase):
    """Each test states the v9.16.0-era behaviour this rule set restores, against the exact defect the
    review found on this tree before the fix."""

    def test_an_untimestamped_reading_still_measures_20_points_not_0(self):
        """v9.16.0 measured 20 points for a tracker at at=100 with 10%, then a reading of 30% with no
        'at' at all; the pre-fix HEAD on this tree measured 0 because it treated the missing timestamp
        as older than the tracked one."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'regression-untimestamped', ledger_path=Path(tmp.name) / 'ledger.sqlite3')
        self.addCleanup(store.close)
        sup, tgt = str(uuid.uuid4()), str(uuid.uuid4())
        store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
        mandate = store.record_dashboard_mandate_message('regression untimestamped')
        for sid in (sup, tgt):
            store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                sid, 'codex', json.dumps({'status': 'idle', 'usage': ZERO_USAGE,
                                          'allowance': {'used_percent': 10, 'resets_at': 9999999999, 'at': 100}, 'unknown': [], 'workers': {}}),
                None, time.time(), None,
            ))
        store.create_task({
            'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
            'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'allowance_percent', 'target': 50, 'ceiling': 90, 'cites': [mandate['ref']]}},
        }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        for sid in (sup, tgt):
            store.conn.execute('UPDATE sessions SET snapshot=? WHERE session_id=? AND runtime=?', (
                json.dumps({'status': 'idle', 'usage': ZERO_USAGE, 'allowance': {'used_percent': 30, 'resets_at': 9999999999}, 'unknown': [], 'workers': {}}),
                sid, 'codex',
            ))
        observe.track_allowance(store, store.task('t1'), time.time())
        tracker = store.counters('t1')['state']['allowance']
        self.assertEqual(tracker['last'] - tracker['base'], 20, 'a missing timestamp must never reject a changed reading')

    def test_removing_a_target_with_a_malformed_stored_baseline_succeeds(self):
        """v9.16.0 had no validity concept at all, so removing a target whose stored baseline held a
        malformed field (a string total, for instance) succeeded and the task resumed with one claim; the
        pre-fix HEAD on this tree raised a TypeError from the raw subtraction and refused the removal."""
        store, sup, tgt, other = _task_with_target(self, 'regression-malformed-baseline')
        # tgt needs a valid *current* reading of its own, so the removal's retirement arithmetic is
        # actually exercised against the malformed baseline below, not short-circuited by having no
        # current usage at all.
        store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
            tgt, 'codex', json.dumps({'status': 'idle', 'usage': usage_of(10), 'unknown': [], 'workers': {}}), None, time.time(), None,
        ))
        store.conn.execute('UPDATE baselines SET usage=? WHERE task_id=? AND session_id=?',
                           (json.dumps(usage_of('not-a-number')), 't1', tgt))
        result = _remove_tgt(store, tgt, other)
        self.assertNotIn(tgt, result['target_ids'])
        task = store.task('t1')
        self.assertIn(task['status'], ('active', 'blocked'), 'the task resumes with one claim after the removal, not stuck refusing it')
        spend = store.spend(task)
        self.assertIn(tgt, spend['unknown'], 'the retired, malformed baseline is reported unknown, never silently dropped')


class WindowStartMatrixTests(unittest.TestCase):
    """W1: a reading may become a participant's baseline only when it was acquired at or after the
    window start of its current participation -- proven for worker_baselines() (a passively observed
    reading applied after the window moved) and for update_task()'s stored-snapshot fallback (a
    session's own, and a worker's), and for W2 (a session reading reported unknown only because it was
    never flagged by the scanner itself, during a re-entry)."""

    def test_worker_baselines_rejects_a_session_reading_acquired_before_the_window_start(self):
        """Review reproduction: a scheduler tick observes; the CLI then removes and re-adds the
        target; the tick then applies its earlier observation. Required: that stale application is
        never taken as the baseline, so the 40 tokens spent while tgt was excluded (10 -> 50) are
        never charged -- only the 5 points confirmed after the window actually started."""
        store, sup, tgt, other = _task_with_target(self, 'w1-worker-baselines-session-stale')
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        stale_obs = observe.observe_session(store, tr, tgt, 'codex', time.time())
        _remove_tgt(store, tgt, other)
        _readd_tgt(store, tgt, other)
        # The tick's own, now-stale observation is applied after the window moved.
        observe.worker_baselines(store, store.task('t1'), {tgt: stale_obs})
        row = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()
        self.assertIsNone(row, 'a reading acquired before the window start is never its baseline, however late it is applied')
        tr.session_total = 50
        fresh_obs = observe.observe_session(store, tr, tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: fresh_obs})
        tr.session_total = 55
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['by_session'].get(tgt), 15, '10 retired at removal (0 -> 10) plus the 5 confirmed after the window start; the 40 tokens spent while excluded (10 -> 50) are never charged')

    def test_worker_baselines_rejects_a_worker_reading_acquired_before_the_window_start(self):
        """Same reproduction as above, for a worker: the 40 tokens its own stale reading would have
        charged (10 -> 50) are never charged."""
        store, sup, tgt, other = _task_with_target(self, 'w1-worker-baselines-worker-stale')
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'read'
        tr.session_total, tr.worker_total = 10, 10
        stale_obs = observe.observe_session(store, tr, tgt, 'codex', time.time())
        _remove_tgt(store, tgt, other)
        _readd_tgt(store, tgt, other)
        observe.worker_baselines(store, store.task('t1'), {tgt: stale_obs})
        row = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', ('t1', WORKER)).fetchone()
        self.assertIsNone(row, 'a worker reading acquired before the window start is never its baseline, however late it is applied')
        tr.session_total, tr.worker_total = 10, 50
        fresh_obs = observe.observe_session(store, tr, tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: fresh_obs})
        tr.session_total, tr.worker_total = 10, 55
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['by_session'].get(WORKER), 5, 'the 40 tokens spent on the worker while excluded are never charged on re-entry')

    def test_update_task_stored_snapshot_fallback_rejects_a_session_reading_acquired_before_the_window_start(self):
        """update_task()'s own stored-snapshot fallback, for the session itself: an excluded-period
        observation is never the re-entry baseline."""
        store, sup, tgt, other = _task_with_target(self, 'w1-update-session-stale-snapshot')
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        _remove_tgt(store, tgt, other)
        tr.session_total = 60
        observe.observe_session(store, tr, tgt, 'codex', time.time())  # excluded-period reading, stored
        _readd_tgt(store, tgt, other)  # no baseline supplied: update_task() falls to the stored snapshot
        row = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()
        self.assertIsNone(row, 'a stored snapshot observed before the window start is never used as the re-entry baseline')
        tr.session_total = 65
        fresh = observe.observe_session(store, tr, tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: fresh})
        tr.session_total = 70
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['by_session'].get(tgt), 15, '10 retired at removal (0 -> 10) plus the 5 confirmed after the window start; nothing spent while tgt was excluded (10 -> 60) is ever charged on re-entry')

    def test_update_task_stored_snapshot_fallback_rejects_a_worker_reading_acquired_before_the_window_start(self):
        """Review reproduction: the caller supplies only the returning parent's own baseline; its
        worker's stored, excluded-period reading must never become the worker's baseline, so the 40
        tokens spent on it while excluded (10 -> 90) are never charged."""
        store, sup, tgt, other = _task_with_target(self, 'w1-update-worker-stale-snapshot')
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'read'
        tr.session_total, tr.worker_total = 10, 10
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        _remove_tgt(store, tgt, other)
        tr.session_total, tr.worker_total = 60, 90
        observe.observe_session(store, tr, tgt, 'codex', time.time())  # excluded-period reading, worker fresh at 90
        _readd_tgt(store, tgt, other, baseline={tgt: usage_of(60)})  # only the parent's own baseline supplied
        row = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', ('t1', WORKER)).fetchone()
        self.assertIsNone(row, "the worker's stored reading, observed before the window start, is never used as its re-entry baseline")
        tr.session_total, tr.worker_total = 65, 95
        fresh = observe.observe_session(store, tr, tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: fresh})
        tr.session_total, tr.worker_total = 70, 100
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['by_session'].get(WORKER), 5, 'the 40 tokens spent on the worker while tgt was excluded are never charged on re-entry')

    def test_session_usage_unavailable_without_an_unknown_flag_during_reentry_is_never_a_fresh_baseline(self):
        """W2 reproduction: usage=None (or another unreadable shape) without the scanner's own unknown
        flag, read during a re-entry, must still read unknown and never become the re-entry baseline:
        the 40 tokens spent while tgt was excluded (10 -> 50) are never charged."""
        for bad_usage in (None, False, 'not-a-usage'):
            with self.subTest(bad_usage=bad_usage):
                store, sup, tgt, other = _task_with_target(self, f'w2-reentry-{bad_usage}')
                tr = MatrixTransport()
                tr.outcome, tr.worker_entry = 'succeeds', 'absent'
                tr.session_total = 10
                observe.observe_session(store, tr, tgt, 'codex', time.time())
                _remove_tgt(store, tgt, other)
                tr.session_total = 50
                observe.observe_session(store, tr, tgt, 'codex', time.time())
                _readd_tgt(store, tgt, other)

                class T:
                    def observe(self, session_id, cursor=None, workers_since=None):
                        return {'status': 'idle', 'usage': bad_usage, 'unknown': [], 'workers': []}

                obs = observe.observe_session(store, T(), tgt, 'codex', time.time())
                self.assertFalse(obs.get('failed'))
                snap = store.session(tgt, runtime='codex')
                self.assertIn('usage', snap['unknown'], 'no session usage at all is an unreadable usage even when the scanner itself never flagged it')
                observe.worker_baselines(store, store.task('t1'), {tgt: obs})
                row = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()
                self.assertIsNone(row, 'a reading reported unknown, however it got there, never becomes the re-entry baseline')
                tr.session_total = 55
                fresh = observe.observe_session(store, tr, tgt, 'codex', time.time())
                observe.worker_baselines(store, store.task('t1'), {tgt: fresh})
                tr.session_total = 60
                observe.observe_session(store, tr, tgt, 'codex', time.time())
                task = store.task('t1')
                spend = _assert_spend_parity(self, store, task)
                self.assertEqual(spend['by_session'].get(tgt), 15, '10 retired at removal (0 -> 10) plus the 5 confirmed after the window start; nothing spent while tgt was excluded is ever charged on re-entry')


class InsertionReadingTests(unittest.TestCase):
    """Corrections B/C to W1: a reading the caller acquired specifically for a target insertion is the
    window's starting reading when it is tagged with the exact revision this update is itself
    updating from; a later, newer stored observation never replaces or disqualifies it; a revision
    conflict (something else changed the task first) rejects the whole update, charging nothing."""

    def test_insertion_reading_survives_a_second_observation_and_a_scheduler_claim(self):
        """Reviewer reproduction: between the acquisition of the insertion reading and the task
        update, a second observation lands (counters 10 then 25) AND the scheduler claims an
        assessment -- the path that moves the task's own updated_at (shared/supervision/scheduler.py's
        _claim(), `UPDATE tasks SET updated_at=?`) without ever touching its revision. Required: the
        supplied reading (10) is the starting reading, the later counter (25) counts in the window,
        and both spend readers return 15."""
        store, sup, tgt, other = _task_with_target(self, 'insertion-survives')
        _remove_tgt(store, tgt, other)
        task = store.task('t1')
        revision = task['revision']
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        acquired_at = time.time()
        observe.observe_session(store, tr, tgt, 'codex', acquired_at)
        supplied = {tgt: {'usage': usage_of(10), 'at': acquired_at, 'revision': revision}}

        # A second observation lands before the update: tgt's own counter moves to 25.
        tr.session_total = 25
        observe.observe_session(store, tr, tgt, 'codex', time.time())

        # The scheduler claims an assessment in between: it moves updated_at, never the revision.
        with store.transaction():
            store.conn.execute('UPDATE tasks SET updated_at=? WHERE id=?', (time.time(), 't1'))
        task = store.task('t1')
        self.assertEqual(task['revision'], revision, "the scheduler's own claim never touches the revision")

        store.update_task({'id': 't1', 'revision': revision,
                           'changes': {'target_ids': [tgt, other], 'acceptance': [{'text': 'Done tgt', 'owner': tgt}, {'text': 'Done other', 'owner': other}]}},
                          baseline=supplied)
        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['by_session'].get(tgt), 15, 'the supplied reading (10) is the starting reading; the later counter (25) counts in the window')

    def test_insertion_reading_conflict_revision_changed_update_rejected_nothing_charged(self):
        """The task's revision genuinely changed between the reading's acquisition and the update
        (something else updated the task for real): the update is rejected with a clear error and
        nothing is charged."""
        store, sup, tgt, other = _task_with_target(self, 'insertion-conflict')
        _remove_tgt(store, tgt, other)
        task = store.task('t1')
        revision = task['revision']
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        acquired_at = time.time()
        observe.observe_session(store, tr, tgt, 'codex', acquired_at)
        supplied = {tgt: {'usage': usage_of(10), 'at': acquired_at, 'revision': revision}}

        store.update_task({'id': 't1', 'revision': revision, 'changes': {'scope': 'Repo (relabeled)'}})

        with self.assertRaisesRegex(StoreError, 'revision conflict'):
            store.update_task({'id': 't1', 'revision': revision,
                               'changes': {'target_ids': [tgt, other], 'acceptance': [{'text': 'Done tgt', 'owner': tgt}, {'text': 'Done other', 'owner': other}]}},
                              baseline=supplied)
        task = store.task('t1')
        self.assertNotIn(tgt, task['target_ids'], 'the rejected update never applies')
        row = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()
        self.assertIsNone(row, 'nothing is charged when the update itself is rejected')

    def test_insertion_reading_tagged_with_a_mismatched_revision_is_not_the_starting_reading(self):
        """A reading acquired for an earlier, now-superseded revision is not for this insertion, even
        when the update it is finally supplied to succeeds under the task's current revision."""
        store, sup, tgt, other = _task_with_target(self, 'insertion-mismatched-revision')
        _remove_tgt(store, tgt, other)
        task = store.task('t1')
        stale_revision = task['revision']
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        acquired_at = time.time()
        observe.observe_session(store, tr, tgt, 'codex', acquired_at)
        stale_supplied = {tgt: {'usage': usage_of(10), 'at': acquired_at, 'revision': stale_revision}}

        # Something else changes the task for real, bumping the revision before the actual re-entry.
        store.update_task({'id': 't1', 'revision': stale_revision, 'changes': {'scope': 'Repo (relabeled)'}})
        task = store.task('t1')
        current_revision = task['revision']
        self.assertNotEqual(current_revision, stale_revision)

        tr.session_total = 25
        observe.observe_session(store, tr, tgt, 'codex', time.time())

        store.update_task({'id': 't1', 'revision': current_revision,
                           'changes': {'target_ids': [tgt, other], 'acceptance': [{'text': 'Done tgt', 'owner': tgt}, {'text': 'Done other', 'owner': other}]}},
                          baseline=stale_supplied)
        row = store.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()
        self.assertIsNone(row, 'a reading tagged with a stale revision is never the starting reading; the stored snapshot predates the window too')
        tr.session_total = 30
        fresh = observe.observe_session(store, tr, tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: fresh})
        row = store.conn.execute('SELECT usage FROM baselines WHERE task_id=? AND session_id=?', ('t1', tgt)).fetchone()
        self.assertEqual(json.loads(row['usage'])['total'], 30, 'the eventual baseline comes from a genuinely fresh reading, never the stale-revision one')

    def test_insertion_reading_for_an_already_participating_session_tagged_with_a_mismatched_revision_is_rejected(self):
        """Isolates the revision check itself from the window-start check: sup's own window has been
        open since the task's creation (ancient `since`), so a recent reading tagged with a revision
        this task was never actually at would pass a timing-only check. A bogus usage (999) in the
        mismatched-revision entry must never win over the real, independently stored reading (10):
        if it did, the fallback path would never even run, and 999 would be the baseline instead."""
        store, sup, tgt, other = _task_with_target(self, 'insertion-existing-mismatched-revision')
        store.conn.execute('DELETE FROM baselines WHERE task_id=? AND session_id=?', ('t1', sup))
        task = store.task('t1')
        revision = task['revision']
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        acquired_at = time.time()
        observe.observe_session(store, tr, sup, 'codex', acquired_at)
        wrong_revision = revision + 1000
        supplied = {sup: {'usage': usage_of(999), 'at': acquired_at, 'revision': wrong_revision}}
        store.update_task({'id': 't1', 'revision': revision, 'changes': {'scope': 'Repo (relabeled)'}}, baseline=supplied)
        row = store.conn.execute('SELECT usage FROM baselines WHERE task_id=? AND session_id=?', ('t1', sup)).fetchone()
        self.assertIsNotNone(row, 'the genuinely stored, independently observed reading still becomes the baseline')
        self.assertEqual(json.loads(row['usage'])['total'], 10,
                         'the bogus reading tagged with a revision this task was never at never wins over the real stored one')


class OverlappingRefreshTests(unittest.TestCase):
    def _run(self, during, *, outer_fail=False, inner_fail=False, reenter=False, reverse=False, scheduler=False, partial=False):
        import cli
        store, sup, tgt, other = _task_with_target(self, 'race')
        rival = Store(store.root, ledger_path=store.ledger_path)
        self.addCleanup(rival.close)
        saved = []

        def target_row():
            return dict(store.conn.execute('SELECT * FROM sessions WHERE session_id=?', (tgt,)).fetchone())

        class Transport:
            def __init__(self, total, fail=False, nested=False):
                self.total = total
                self.fail = fail
                self.nested = nested

            def observe(self, session_id, cursor=None, workers_since=None):
                total = self.total if session_id == tgt else 0
                workers = [{'id': WORKER, 'usage': usage_of(total), 'created_at': 1.0}] if session_id == tgt else []
                result = {'status': 'idle', 'usage': usage_of(total), 'cursor': {'position': total}, 'workers': workers}
                if partial and session_id == tgt and (self.nested or self.total == 11000):
                    for usage in (result['usage'], workers[0]['usage']):
                        usage['cached_input' if self.nested else 'total'] = -1
                if self.nested and session_id == during_id:
                    cli.refresh_task(rival, lambda _: Transport(20 if reverse else 11000, inner_fail), 't1')
                    saved.append(target_row())
                if session_id == tgt and self.fail:
                    raise RuntimeError('unreadable')
                return result

        during_id = {'target': tgt, 'other': other, 'supervisor': sup}[during]
        cli.refresh_task(store, lambda _: Transport(10), 't1')
        if reenter:
            _remove_tgt(store, tgt, other)
            self.assertNotIn(WORKER, store.counters('t1')['state'].get('baseline_times', {}))
            _readd_tgt(store, tgt, other)
        outer = Transport(12500 if inner_fail or partial else 11000 if reverse else 20, outer_fail, True)
        if scheduler:
            from scheduler import Scheduler
            Scheduler(store, transport=outer)._observe()
        else:
            cli.refresh_task(store, lambda _: outer, 't1')
        if inner_fail or partial:
            for field in ('stale_since', 'observed_at', 'cursor'):
                self.assertEqual(saved[0][field], target_row()[field])
        elif not reverse:
            self.assertEqual(saved, [target_row()])
        for retire in (False, True):
            if retire:
                _remove_tgt(store, tgt, other)
            task = store.task('t1')
            spend = _assert_spend_parity(self, store, task)
            if inner_fail or partial:
                self.assertIn(tgt, spend['unknown'])
                if inner_fail:
                    self.assertIsNotNone(saved[0]['stale_since'])
                self.assertIn(WORKER, spend['unknown'])
                self.assertEqual(spend['by_session'][tgt], 12500)
                self.assertEqual(spend['by_session'][WORKER], 12490)
                self.assertTrue(store.limits_reached(task))
            else:
                self.assertEqual(spend['by_session'][tgt], 10990 if reenter else 11000)
                self.assertEqual(spend['by_session'][WORKER], 10980 if reenter else 10990)
                self.assertIsNotNone(spend['value'])
                self.assertTrue(store.limits_reached(task))

    def test_refresh_delayed_on_supervisor_cannot_overwrite_later_target(self):
        self._run('supervisor')

    def test_delayed_batch_reads_higher_usage_after_earlier_reentry_baseline(self):
        self._run('supervisor', reenter=True, reverse=True)

    def test_delayed_scheduler_retains_the_earlier_reentry_baseline(self):
        self._run('supervisor', reenter=True, reverse=True, scheduler=True)

    def test_late_partial_readings_advance_valid_session_and_worker_totals(self):
        self._run('target', partial=True)

    def test_slow_session_read_cannot_overwrite_newer_spend(self):
        self._run('target')

    def test_slow_failure_cannot_mark_newer_success_stale(self):
        self._run('target', outer_fail=True)

    def test_slow_success_cannot_clear_newer_failure(self):
        self._run('target', inner_fail=True)

    def test_first_read_after_reentry_establishes_baselines_before_triggers(self):
        self._run('other', reenter=True)

    def test_earlier_in_window_reading_arrives_after_second_one(self):
        self._run('target', reenter=True)


class ParityTests(unittest.TestCase):
    """The dashboard's own standalone reader (_ro_task_spend()) reports exactly what Store.spend()
    reports for the same stored state: value, lower_bound and unknown agree at every step of the
    usage, freshness and allowance tables."""

    def test_session_and_worker_through_valid_baseline_confirmed_increase_missing_or_invalid_reading_and_retirement(self):
        store, sup, tgt, other = _task_with_target(self, 'parity-lifecycle')
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'read'
        tr.session_total, tr.worker_total = 10, 10
        obs1 = observe.observe_session(store, tr, tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: obs1})
        _assert_spend_parity(self, store, store.task('t1'), 'valid baseline just captured')

        tr.session_total, tr.worker_total = 25, 25
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        _assert_spend_parity(self, store, store.task('t1'), 'confirmed increase')

        class T:
            def observe(self, session_id, cursor=None, workers_since=None):
                return {'status': 'idle', 'usage': None, 'unknown': [],
                        'workers': [{'id': WORKER, 'usage': 'not-a-usage', 'created_at': 1.0, 'fresh': True}]}

        observe.observe_session(store, T(), tgt, 'codex', time.time())
        _assert_spend_parity(self, store, store.task('t1'), 'missing session reading, invalid worker reading')

        result = _remove_tgt(store, tgt, other)
        task = store.task('t1')
        self.assertNotIn(tgt, result['target_ids'])
        _assert_spend_parity(self, store, task, 'retirement')

    def test_creation_with_the_reading_acquired_before_the_insert(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'parity-creation-before-insert', ledger_path=Path(tmp.name) / 'ledger.sqlite3')
        self.addCleanup(store.close)
        sup, tgt = str(uuid.uuid4()), str(uuid.uuid4())
        store.bind({'id': 'r1', 'supervisor': {'runtime': 'codex', 'session_id': sup}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
        mandate = store.record_dashboard_mandate_message('parity-creation')
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        acquired_at = time.time()
        observe.observe_session(store, tr, sup, 'codex', acquired_at)
        observe.observe_session(store, tr, tgt, 'codex', acquired_at)
        baseline = {sup: {'usage': usage_of(10), 'at': acquired_at}, tgt: {'usage': usage_of(10), 'at': acquired_at}}
        store.create_task({
            'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
            'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 100, 'ceiling': 200, 'cites': [mandate['ref']]}},
        }, baseline=baseline)
        task = store.task('t1')
        self.assertEqual(task['target_since'][tgt], acquired_at, "the creation window starts at the launch observation's own acquisition time")
        tr.session_total = 15
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['by_session'].get(tgt), 5)

    def test_update_with_a_supplied_reading_and_a_later_counter_both_readers_agree(self):
        """The insertion scenario (corrections B/C), checked through both spend readers: the supplied
        reading (10) starts the window and a later counter (25) counts in it -- both readers return 15."""
        store, sup, tgt, other = _task_with_target(self, 'parity-update-supplied')
        _remove_tgt(store, tgt, other)
        task = store.task('t1')
        revision = task['revision']
        tr = MatrixTransport()
        tr.outcome, tr.worker_entry = 'succeeds', 'absent'
        tr.session_total = 10
        acquired_at = time.time()
        observe.observe_session(store, tr, tgt, 'codex', acquired_at)
        supplied = {tgt: {'usage': usage_of(10), 'at': acquired_at, 'revision': revision}}
        tr.session_total = 25
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        store.update_task({'id': 't1', 'revision': revision,
                           'changes': {'target_ids': [tgt, other], 'acceptance': [{'text': 'Done tgt', 'owner': tgt}, {'text': 'Done other', 'owner': other}]}},
                          baseline=supplied)
        task = store.task('t1')
        spend = _assert_spend_parity(self, store, task)
        self.assertEqual(spend['by_session'].get(tgt), 15)

    def test_worker_created_after_insertion_reading_counts_from_zero_on_update(self):
        store, sup, tgt, other = _task_with_target(self, 'new-worker')
        _remove_tgt(store, tgt, other)
        at = time.time()
        supplied = {tgt: {'usage': usage_of(10), 'at': at, 'revision': store.task('t1')['revision']}}

        class T:
            def observe(self, session_id, cursor=None, workers_since=None):
                return {'status': 'idle', 'usage': usage_of(12),
                        'workers': [{'id': WORKER, 'usage': usage_of(45), 'created_at': at, 'fresh': True}]}

        observe.observe_session(store, T(), tgt, 'codex', time.time())
        _readd_tgt(store, tgt, other, baseline=supplied)
        spend = _assert_spend_parity(self, store, store.task('t1'))
        self.assertEqual(spend['by_session'][WORKER], 45)

    def test_absent_worker_keeps_confirmed_increase_unknown_through_retirement(self):
        store, sup, tgt, other = _task_with_target(self, 'missing-worker')
        tr = MatrixTransport()
        obs = observe.observe_session(store, tr, tgt, 'codex', time.time())
        observe.worker_baselines(store, store.task('t1'), {tgt: obs})
        tr.worker_total = 25
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        tr.worker_entry = 'absent'
        observe.observe_session(store, tr, tgt, 'codex', time.time())
        for retired in (False, True):
            if retired:
                _remove_tgt(store, tgt, other)
            spend = _assert_spend_parity(self, store, store.task('t1'))
            self.assertIn(WORKER, spend['unknown'])
            self.assertEqual(spend['by_session'][WORKER], 15)

    def test_first_partial_reading_after_baseline_preserves_valid_total(self):
        store, sup, tgt, other = _task_with_target(self, 'partial-total')

        class T:
            def observe(self, session_id, cursor=None, workers_since=None):
                return {'status': 'idle', 'usage': _corrupted('cached_input', -1)}

        observe.observe_session(store, T(), tgt, 'codex', time.time())
        spend = _assert_spend_parity(self, store, store.task('t1'))
        self.assertIn(tgt, spend['unknown'])
        self.assertEqual(spend['by_session'][tgt], 50)

    def test_invalid_stored_allowance_unknown(self):
        fixture = AllowanceMatrixTests()
        self.addCleanup(fixture.doCleanups)
        store, sup, tgt = fixture._task('bad-allowance', 10, 100)
        fixture._set(store, tgt, 'bad', 101)
        self.assertIn(tgt, _assert_spend_parity(self, store, store.task('t1'))['unknown'])

    def test_allowance_table_parity(self):
        for tracker_at in (None, 100):
            for reading_at in (None, 50, 100, 150):
                with self.subTest(tracker_at=tracker_at, reading_at=reading_at):
                    allowance_case = AllowanceMatrixTests()
                    store, sup, tgt = allowance_case._task(f'parity-alw-{tracker_at}-{reading_at}', 10, tracker_at)
                    self.addCleanup(allowance_case.doCleanups)
                    allowance_case._set(store, sup, 30, reading_at)
                    allowance_case._set(store, tgt, 30, reading_at)
                    observe.track_allowance(store, store.task('t1'), time.time())
                    _assert_spend_parity(self, store, store.task('t1'))

    def test_corrupted_allowance_tracker_parity(self):
        for field in ('base', 'last', 'carried'):
            with self.subTest(field=field):
                allowance_case = AllowanceMatrixTests()
                store, sup, tgt = allowance_case._task(f'parity-alw-corrupt-{field}', 10, 100)
                self.addCleanup(allowance_case.doCleanups)
                tracker = dict(store.counters('t1')['state']['allowance'])
                tracker[field] = 'not-a-number'
                store._state('t1', allowance=tracker)
                _assert_spend_parity(self, store, store.task('t1'))

    def test_usage_table_parity(self):
        for field in FIELDS:
            for name, value in BAD:
                with self.subTest(field=field, bad=name):
                    store, sup, tgt, other = _task_with_target(self, f'parity-usage-{field}-{name}')
                    bad_usage = _corrupted(field, value)

                    class T:
                        def observe(self, session_id, cursor=None, workers_since=None):
                            return {'status': 'idle', 'usage': usage_of(10), 'unknown': [],
                                    'workers': [{'id': WORKER, 'usage': bad_usage, 'created_at': 1.0, 'fresh': True}]}

                    observe.observe_session(store, T(), tgt, 'codex', time.time())
                    _assert_spend_parity(self, store, store.task('t1'))

    def test_directly_corrupted_stored_baseline_and_snapshot_parity(self):
        """A value written directly into the database (an earlier release's own malformed counters,
        never passing through observe.py's own merge/validity logic) still agrees between readers."""
        for corrupt_what in ('baseline', 'snapshot'):
            with self.subTest(corrupt_what=corrupt_what):
                store, sup, tgt, other = _task_with_target(self, f'parity-corrupt-{corrupt_what}')
                bad_usage = _corrupted('cached_input', -5)
                if corrupt_what == 'baseline':
                    store.conn.execute('UPDATE baselines SET usage=? WHERE task_id=? AND session_id=?', (json.dumps(bad_usage), 't1', tgt))
                else:
                    store.conn.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?)', (
                        tgt, 'codex', json.dumps({'status': 'idle', 'usage': bad_usage, 'unknown': [], 'workers': {}}), None, time.time(), None,
                    ))
                _assert_spend_parity(self, store, store.task('t1'))


if __name__ == '__main__':
    unittest.main()
