"""Table-driven proof for the one defect family across observe.py and store.py's spend/baseline/
allowance/usage code: a number this observation did not actually obtain, or that is not a number, used
as if it were a current reading. Low-level, direct Store/observe calls (as in test_supervision_cross_runtime.py),
not the CLI: these matrices exercise the exact mechanics the rules describe.
"""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
SUPERVISION_DIR = ROOT / 'shared/supervision'
if str(SUPERVISION_DIR) not in sys.path:
    sys.path.insert(0, str(SUPERVISION_DIR))

import observe  # noqa: E402
from store import Store  # noqa: E402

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
    store = Store(Path(tmp.name) / name)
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
                    self.assertIn('usage', snap['unknown'], 'an invalid incoming usage is reported unknown, not stored')
                    self.assertNotEqual(snap.get('usage'), bad_usage)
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
                    self.assertTrue(snap['workers'][WORKER]['inherited'], 'an invalid worker usage never makes that entry fresh')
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


class AllowanceMatrixTests(unittest.TestCase):
    """R5: an allowance reading's and a stored tracker's timestamps and counters, sanitized before any
    arithmetic touches them."""

    def _task(self, name, first_used_percent, first_at):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / name)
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
            'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'allowance_percent', 'target': 50, 'ceiling': 90, 'cites': [mandate['ref']]}},
        }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        return store, sup, tgt

    @staticmethod
    def _set(store, sid, used_percent, at):
        allowance = {'used_percent': used_percent, 'resets_at': 9999999999}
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


class NamedRegressionTests(unittest.TestCase):
    """Each test states the v9.16.0-era behaviour this rule set restores, against the exact defect the
    review found on this tree before the fix."""

    def test_an_untimestamped_reading_still_measures_20_points_not_0(self):
        """v9.16.0 measured 20 points for a tracker at at=100 with 10%, then a reading of 30% with no
        'at' at all; the pre-fix HEAD on this tree measured 0 because it treated the missing timestamp
        as older than the tracked one."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'regression-untimestamped')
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


if __name__ == '__main__':
    unittest.main()
