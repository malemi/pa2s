"""Fix-specific tests for three supervision hardening rules, kept apart from the general cross-runtime
suite: a transaction's outer cleanup guard against a second, asynchronous interruption, and the two
bounds that guard explicitly does not cover (ledger.py, store.py); a ledger/state path that refuses a
symlink at its own leaf rather than opening its destination (ledger.py, store.py); and a convergence
review's intervention sent at most once, and bound to the task generation its own first transaction
validated, even when recording its delivery fails after a successful send (review.py).
"""
import contextlib
import gc
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
SUPERVISION_DIR = ROOT / 'shared/supervision'
if str(SUPERVISION_DIR) not in sys.path:
    sys.path.insert(0, str(SUPERVISION_DIR))
if str(ROOT / 'tests') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tests'))

import ledger as ledger_module  # noqa: E402
import review  # noqa: E402
import observe  # noqa: E402
import store as store_module  # noqa: E402
from store import Store, StoreError  # noqa: E402
from supervision_fixture import World  # noqa: E402

TARGET_FILES = {store_module.__file__, ledger_module.__file__}

ZERO_USAGE = {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}

_module_tmp = None
_module_saved_xdg = None


def setUpModule():
    """A second, module-wide guard around the per-test isolation every _IsolatedEnv.setUp() already does:
    Store()/Ledger() without an explicit ledger_path fall back to XDG_STATE_HOME (or ~/.local/state), so
    this module never resolves that default against the real account ledger even for code that runs
    before a test's own setUp, or a construction this file's own tests do not isolate by hand."""
    global _module_tmp, _module_saved_xdg
    _module_tmp = tempfile.TemporaryDirectory()
    _module_saved_xdg = os.environ.get('XDG_STATE_HOME')
    os.environ['XDG_STATE_HOME'] = str(Path(_module_tmp.name) / '.local/state')


def tearDownModule():
    global _module_tmp, _module_saved_xdg
    if _module_saved_xdg is None:
        os.environ.pop('XDG_STATE_HOME', None)
    else:
        os.environ['XDG_STATE_HOME'] = _module_saved_xdg
    if _module_tmp is not None:
        _module_tmp.cleanup()
    _module_tmp = None


def _boom(inner, injected):
    """A stand-in for a transaction's own suspended generator: resuming it (send/__next__, exactly what
    contextlib's own __exit__ does to end a `with` block normally) raises injected instead of ever
    reaching inner -- simulating an asynchronous exception delivered inside the context-manager
    machinery itself, before the real generator is resumed. throw/close still reach inner, since those
    are how the real generator's own cleanup is later triggered once the injected exception is released."""
    class Boom:
        def send(self, value):
            raise injected

        def __next__(self):
            raise injected

        def throw(self, *args, **kwargs):
            return inner.throw(*args, **kwargs)

        def close(self):
            return inner.close()
    return Boom()


class _IsolatedEnv(unittest.TestCase):
    """Base: a private HOME/XDG_STATE_HOME per test, like the cross-runtime suite's own setUp."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._old_env = os.environ.copy()
        os.environ['HOME'] = str(self.home)
        os.environ['XDG_STATE_HOME'] = str(self.home / '.local/state')
        os.environ.pop('MRCALL_SUPERVISION_LEDGER', None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._old_env)


# ---- Fix 2: a symlink at the ledger's or the state root's own leaf is refused, not resolved ----

class LeafSymlinkRefusedTests(_IsolatedEnv):
    def _private_file(self, path):
        path.write_text('private payload')
        path.chmod(0o600)

    def test_ledger_file_name_symlink_to_private_file_refused(self):
        base = Path(self.tmp.name) / 'ledger-leaf'
        base.mkdir(mode=0o700)
        private_target = base / 'private.sqlite3'
        self._private_file(private_target)
        link = base / 'ledger.sqlite3'
        link.symlink_to(private_target)
        with self.assertRaisesRegex(ledger_module.LedgerError, 'unsafe ownership, type or permissions: ' + re.escape(str(link))):
            ledger_module.Ledger(link)
        self.assertEqual(private_target.read_text(), 'private payload', 'the symlink destination must never have been opened')

    def test_ledger_companion_name_symlink_to_private_file_refused(self):
        for suffix in ('-wal', '-shm', '-journal'):
            with self.subTest(suffix=suffix):
                base = Path(self.tmp.name) / ('ledger-companion' + suffix)
                base.mkdir(mode=0o700)
                private_target = base / ('private' + suffix)
                self._private_file(private_target)
                real_ledger = base / 'ledger.sqlite3'
                made = ledger_module.Ledger(real_ledger)
                made.close()
                companion = Path(str(real_ledger) + suffix)
                companion.symlink_to(private_target)
                with self.assertRaisesRegex(ledger_module.LedgerError, 'unsafe ownership, type or permissions: ' + re.escape(str(companion))):
                    ledger_module.Ledger(real_ledger)
                self.assertEqual(private_target.read_text(), 'private payload')

    def test_state_root_leaf_symlink_to_private_directory_refused(self):
        base = Path(self.tmp.name) / 'state-root-leaf'
        base.mkdir(mode=0o700)
        private_dir = base / 'private-root'
        private_dir.mkdir(mode=0o700)
        link = base / 'state'
        link.symlink_to(private_dir)
        with self.assertRaisesRegex(StoreError, 'symlink state path refused: ' + re.escape(str(link))):
            Store(link)
        self.assertFalse((private_dir / 'state.sqlite3').exists(), 'creation must never have landed through the symlink')

    def test_state_sqlite3_leaf_symlink_to_private_file_refused(self):
        base = Path(self.tmp.name) / 'state-db-leaf'
        base.mkdir(mode=0o700, parents=True)
        private_target = base / 'private.sqlite3'
        self._private_file(private_target)
        store_root = base / 'root'
        store_root.mkdir(mode=0o700)
        link = store_root / 'state.sqlite3'
        link.symlink_to(private_target)
        with self.assertRaisesRegex(StoreError, 'unsafe ownership, type or permissions: ' + re.escape(str(link))):
            Store(store_root)
        self.assertEqual(private_target.read_text(), 'private payload', 'the symlink destination must never have been opened')

    def test_state_sqlite3_companion_symlink_to_private_file_refused(self):
        for suffix in ('-wal', '-shm', '-journal'):
            with self.subTest(suffix=suffix):
                base = Path(self.tmp.name) / ('state-companion' + suffix)
                base.mkdir(mode=0o700, parents=True)
                private_target = base / ('private' + suffix)
                self._private_file(private_target)
                store_root = base / 'root'
                made = Store(store_root)
                made.close()
                companion = Path(str(made.path) + suffix)
                companion.symlink_to(private_target)
                with self.assertRaisesRegex(StoreError, 'unsafe ownership, type or permissions: ' + re.escape(str(companion))):
                    Store(store_root)
                self.assertEqual(private_target.read_text(), 'private payload')


# ---- Fix 3: a review intervention is sent at most once ----

class _FailOnSql:
    """Wrap a DB-API connection; raise err on the n-th call whose SQL starts with prefix, passing every
    other statement -- including every other call matching a different prefix -- straight through."""
    def __init__(self, inner, prefix, err, n=1):
        self._inner = inner
        self._prefix = prefix
        self._err = err
        self._n = n
        self._count = 0

    def execute(self, sql, *args, **kwargs):
        if sql.startswith(self._prefix):
            self._count += 1
            if self._count == self._n:
                raise self._err
        return self._inner.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class ReviewDeliverTwoPhaseTests(_IsolatedEnv):
    def _pending_task(self, targets=1):
        world = World(self, targets=targets)
        task = world.create()
        with world.store.transaction():
            world.store._state(task['id'], review_message={
                'review_id': 'rev-1', 'target': world.target, 'text': 'Cut the extra work.', 'generation': task['generation'],
            })
        return world, world.store.task(task['id'])

    def test_review_deliver_delivery_record_failure_after_a_successful_send_does_not_send_again(self):
        world, task = self._pending_task()
        real_conn = world.store.conn
        world.store.conn = _FailOnSql(real_conn, 'INSERT OR REPLACE INTO deliveries', RuntimeError('simulated delivery row update failure'), n=2)
        try:
            with self.assertRaises(RuntimeError):
                review.deliver(world.store, world.fake, task, time.time())
        finally:
            world.store.conn = real_conn
        self.assertEqual(len(world.fake.sent), 1, 'exactly one send for the failing call')
        event_id = world.fake.sent[0][1]
        self.assertEqual(world.store.delivery(event_id)['state'], 'uncertain', 'the failed update must have rolled back to the row phase 1 committed')

        # Two further ticks: the pending message is already gone for good, so neither sends again.
        for _ in range(2):
            self.assertIsNone(review.deliver(world.store, world.fake, task, time.time()))
        self.assertEqual(len(world.fake.sent), 1, 'no retry may ever send a second time')
        self.assertEqual(world.store.delivery(event_id)['state'], 'uncertain')

        # An observation whose history contains the message settles it as consumed.
        world.fake[world.target].consume()
        observe.observe_session(world.store, world.fake, world.target, 'codex', time.time())
        self.assertEqual(world.store.delivery(event_id)['state'], 'consumed')

    def test_review_deliver_target_removed_between_the_two_transactions_ends_not_delivered(self):
        world, task = self._pending_task(targets=2)
        other_target = world.targets[1]
        calls = {'n': 0}
        original_transaction = world.store.transaction

        @contextlib.contextmanager
        def racing_transaction():
            calls['n'] += 1
            if calls['n'] == 2:
                second = Store(world.store.root, ledger_path=world.store.ledger_path)
                try:
                    current = second.task(task['id'])
                    second.update_task({
                        'id': task['id'], 'revision': current['revision'],
                        'changes': {'target_ids': [other_target], 'acceptance': [{'text': 'Done', 'owner': other_target}]},
                    }, baseline={other_target: ZERO_USAGE})
                finally:
                    second.close()
            with original_transaction() as staged:
                yield staged

        world.store.transaction = racing_transaction
        try:
            result = review.deliver(world.store, world.fake, task, time.time())
        finally:
            world.store.transaction = original_transaction
        self.assertEqual(result, 'not-delivered')
        self.assertEqual(world.fake.sent, [], 'the removed target must never receive the intervention')
        rows = world.store.conn.execute('SELECT * FROM deliveries WHERE task_id=?', (task['id'],)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['state'], 'not-delivered')
        refusal = world.store.conn.execute(
            "SELECT details FROM audit WHERE action='review-message-refused' AND entity_id=?", ('rev-1',)
        ).fetchall()
        self.assertTrue(refusal, 'the refusal must be audited')

    def _pending_task_without_generation(self, targets=1):
        """A pending review message exactly as a release before v9.16.0 added the field would have
        written it -- no 'generation' key at all, not merely one set to None."""
        world = World(self, targets=targets)
        task = world.create()
        with world.store.transaction():
            world.store._state(task['id'], review_message={
                'review_id': 'rev-1', 'target': world.target, 'text': 'Cut the extra work.',
            })
        return world, world.store.task(task['id'])

    def test_review_deliver_generation_changed_between_the_two_transactions_without_its_own_field_ends_not_delivered(self):
        world, task = self._pending_task_without_generation()
        calls = {'n': 0}
        original_transaction = world.store.transaction

        @contextlib.contextmanager
        def racing_transaction():
            calls['n'] += 1
            if calls['n'] == 2:
                second = Store(world.store.root, ledger_path=world.store.ledger_path)
                try:
                    current = second.task(task['id'])
                    second.update_task({'id': task['id'], 'revision': current['revision'], 'changes': {'instruction': 'Changed instruction'}})
                finally:
                    second.close()
            with original_transaction() as staged:
                yield staged

        world.store.transaction = racing_transaction
        try:
            result = review.deliver(world.store, world.fake, task, time.time())
        finally:
            world.store.transaction = original_transaction
        self.assertEqual(result, 'not-delivered')
        self.assertEqual(world.fake.sent, [], 'a pending message with no generation of its own must still be bound to the one its first transaction validated')
        rows = world.store.conn.execute('SELECT * FROM deliveries WHERE task_id=?', (task['id'],)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['state'], 'not-delivered')
        refusal = world.store.conn.execute(
            "SELECT details FROM audit WHERE action='review-message-refused' AND entity_id=?", ('rev-1',)
        ).fetchall()
        self.assertTrue(refusal, 'the refusal must be audited')

    def test_review_deliver_process_stops_between_the_two_transactions_leaves_it_unresolved(self):
        world, task = self._pending_task()
        calls = {'n': 0}
        original_transaction = world.store.transaction

        @contextlib.contextmanager
        def crashing_transaction():
            calls['n'] += 1
            if calls['n'] == 2:
                raise RuntimeError('simulated process stop between the two transactions')
            with original_transaction() as staged:
                yield staged

        world.store.transaction = crashing_transaction
        try:
            with self.assertRaises(RuntimeError):
                review.deliver(world.store, world.fake, task, time.time())
        finally:
            world.store.transaction = original_transaction
        self.assertEqual(world.fake.sent, [], 'nothing was ever sent')

        # No send on a later tick either: the pending message is already gone for good.
        self.assertIsNone(review.deliver(world.store, world.fake, task, time.time()))
        self.assertEqual(world.fake.sent, [])

        row = world.store.conn.execute('SELECT * FROM deliveries WHERE task_id=?', (task['id'],)).fetchone()
        self.assertEqual(row['state'], 'uncertain')
        observe.observe_session(world.store, world.fake, world.target, 'codex', row['latest_at'] + 1)
        self.assertEqual(world.store.delivery(row['client_id'])['state'], 'unresolved')


# ---- Fix 1: one asynchronous interruption never leaves a database locked ----

class _FailRollback:
    """Wrap a DB-API connection; make every ROLLBACK statement fail with an ordinary exception, passing
    every other statement through -- forces rollback_or_close()'s own close() fallback for real."""
    def __init__(self, inner):
        self._inner = inner

    def execute(self, sql, *args, **kwargs):
        if sql.strip().upper() == 'ROLLBACK':
            raise RuntimeError('simulated ROLLBACK failure')
        return self._inner.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class TransactionCleanupSweepTests(_IsolatedEnv):
    """One asynchronous KeyboardInterrupt, injected at every Python line of store.py and ledger.py in
    turn, must never leave a transaction open: it is rolled back, or the connection holding it is
    closed. Each scenario below exercises a different shape of the cleanup path; together they cover
    the lines of Store.transaction(), Ledger._transaction(), Ledger.commit_claim_sets() and
    rollback_or_close() -- normal commit, an ordinary mid-body exception, the ownership-conflict
    refusal inside commit_claim_sets(), and a ROLLBACK statement that itself fails.
    """

    def setUp(self):
        super().setUp()
        self.base = Path(self.tmp.name) / 'sweep'
        self.base.mkdir(mode=0o700)

    def _probe(self, db_path):
        """A fresh, independent connection -- not the Store/Ledger object the sweep just interrupted --
        proves the file's own write lock is free, whatever became of that object."""
        probe = sqlite3.connect(str(db_path), timeout=2)
        try:
            probe.execute('BEGIN IMMEDIATE')
            probe.execute('COMMIT')
        finally:
            probe.close()

    def _claims_consistent(self, roots):
        """The same claim invariant the rest of the suite checks after its own sweeps: every
        active/blocked completion task's targets each hold exactly the live ledger claim naming that
        task and state root, read fresh so a possibly-closed Store/Ledger object never hides this."""
        for root_path, ledger_path in roots:
            fresh = Store(root_path, ledger_path=ledger_path)
            try:
                for row in fresh.conn.execute('SELECT id, status, supervisor_id, payload FROM tasks').fetchall():
                    if row['status'] not in ('active', 'blocked'):
                        continue
                    payload = json.loads(row['payload'])
                    if payload.get('mode') != 'completion':
                        continue
                    binding_row = fresh.conn.execute('SELECT status FROM bindings WHERE id=?', (row['supervisor_id'],)).fetchone()
                    if binding_row is None or binding_row['status'] != 'active':
                        continue
                    for target in payload.get('target_ids') or []:
                        canonical_target = str(uuid.UUID(target))
                        holder = fresh.ledger().holder(canonical_target)
                        self.assertIsNotNone(holder, f'{row["id"]} target {target} has no ledger claim')
                        self.assertEqual((holder['state_root'], holder['task_id']), (str(fresh.root), row['id']))
            finally:
                fresh.close()

    def _without_flushes(self, conn):
        """Every interrupt here is raised inside this process, so what a power cut would find on the disk
        is not in question: SQLite takes the same locks and writes the same journal, and only skips fsync."""
        conn.execute('PRAGMA synchronous=OFF')

    def _sweep(self, build, reopen, attempt, probe_paths, claim_roots, close_ctx, natural_exceptions=()):
        """build() -> ctx creates the scenario once, under self.base. Every run starts from a copy of those
        files, in new inodes at the same path, which reopen(ctx) opens: no run sees what another one left.

        attempt(ctx) runs the scenario's operation with no exception handling of its
        own, so every call, interrupted or not, propagates whatever it actually raises -- classified
        below, never swallowed inside attempt() itself (swallowing there could just as well hide an
        injected interrupt that a later failure happens to wrap, as scenario 4 showed empirically).

        Run zero measures the uninterrupted path. Each subsequent run must reach its injection
        point and propagate the interrupt by identity even when rollback fails."""
        built = build()
        close_ctx(built)
        saved = Path(self.tmp.name) / 'saved'
        shutil.copytree(self.base, saved)
        n = max_n = 0
        while n <= max_n:
            shutil.rmtree(self.base)
            shutil.copytree(saved, self.base)
            ctx = reopen(built)
            try:
                count = [0]
                injected = []

                def tracer(frame, event, arg, n=n, count=count, injected=injected):
                    if frame.f_code.co_filename not in TARGET_FILES:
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
                    attempt(ctx)
                except BaseException as error:
                    caught = error
                finally:
                    sys.settrace(None)
                if n:
                    self.assertEqual(count[0], n, f'only {count[0]} of {max_n} lines reached at n={n}')
                    self.assertIsNotNone(caught, f'n={n}: injection reached (count={count[0]}) but attempt() still completed normally')
                    self.assertEqual(len(injected), 1, f'n={n}: expected exactly one injected interrupt')
                    self.assertIs(caught, injected[0], f'n={n}: {caught!r} is not the injected interrupt itself')
                else:
                    self.assertTrue(caught is None or isinstance(caught, natural_exceptions),
                                     f'uninterrupted operation raised {caught!r}')
                for db_path in probe_paths(ctx):
                    self._probe(db_path)
                self._claims_consistent(claim_roots(ctx))
            finally:
                close_ctx(ctx)
            if n == 0:
                max_n = count[0]
                self.assertGreater(max_n, 0)
            n += 1

    # -- single-root scenarios --

    def _build_single(self):
        sup, tgt, tgt2 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        ledger_path = self.base / 'ledger.sqlite3'
        store = Store(self.base / 'state', ledger_path=ledger_path)
        store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                    'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
        mandate = store.record_dashboard_mandate_message('sweep')
        store.create_task({
            'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
            'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
        }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})
        return {'store': store, 'tgt': tgt, 'tgt2': tgt2, 'ledger_path': ledger_path}

    def _reopen_single(self, built):
        store = Store(built['store'].root, ledger_path=built['ledger_path'])
        for conn in (store.conn, store.ledger().conn):
            self._without_flushes(conn)
        return dict(built, store=store)

    def _single_probe_paths(self, ctx):
        return [ctx['store'].path, ctx['ledger_path']]

    def _single_claim_roots(self, ctx):
        return [(ctx['store'].root, ctx['ledger_path'])]

    def _close_single(self, ctx):
        ctx['store'].close()

    def test_m3_hardening_sweep_body_succeeds(self):
        """Scenario 1: the body commits normally -- a target replacement that stages a claim and lets
        commit_claim_sets() run both of its own phases to completion."""
        def attempt(ctx):
            task = ctx['store'].task('t1')
            ctx['store'].update_task({
                'id': 't1', 'revision': task['revision'],
                'changes': {'target_ids': [ctx['tgt2']], 'acceptance': [{'text': 'Also', 'owner': ctx['tgt2']}]},
            }, baseline={ctx['tgt2']: ZERO_USAGE})

        self._sweep(self._build_single, self._reopen_single, attempt, self._single_probe_paths, self._single_claim_roots, self._close_single)

    def test_m3_hardening_sweep_ordinary_exception_in_body(self):
        """Scenario 2: a revision conflict raises a plain StoreError from inside the body, well before
        any claim is staged -- the plainest rollback, store.py's own cleanup only."""
        def attempt(ctx):
            task = ctx['store'].task('t1')
            ctx['store'].update_task({
                'id': 't1', 'revision': task['revision'] + 999,
                'changes': {'target_ids': [ctx['tgt2']], 'acceptance': [{'text': 'Also', 'owner': ctx['tgt2']}]},
            }, baseline={ctx['tgt2']: ZERO_USAGE})

        self._sweep(self._build_single, self._reopen_single, attempt, self._single_probe_paths, self._single_claim_roots, self._close_single,
                    natural_exceptions=(StoreError,))

    # -- cross-root conflict scenarios --

    def _build_conflict(self):
        ledger_path = self.base / 'ledger.sqlite3'
        sup_a, tgt = str(uuid.uuid4()), str(uuid.uuid4())
        root_a = Store(self.base / 'a', ledger_path=ledger_path)
        root_a.bind({'id': 'ra', 'supervisor': {'runtime': 'claude', 'session_id': sup_a}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
        mandate_a = root_a.record_dashboard_mandate_message('conflict a')
        root_a.create_task({
            'id': 'ta', 'supervisor_id': 'ra', 'mode': 'completion', 'target_ids': [tgt],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Hold', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
            'statements': [mandate_a['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate_a['ref']]}},
        }, baseline={sup_a: ZERO_USAGE, tgt: ZERO_USAGE})

        sup_b = str(uuid.uuid4())
        root_b = Store(self.base / 'b', ledger_path=ledger_path)
        root_b.bind({'id': 'rb', 'supervisor': {'runtime': 'claude', 'session_id': sup_b}, 'targets': [{'runtime': 'codex', 'session_id': tgt}]})
        mandate_b = root_b.record_dashboard_mandate_message('conflict b')
        return {'root_a': root_a, 'root_b': root_b, 'tgt': tgt, 'mandate_b': mandate_b, 'sup_b': sup_b, 'ledger_path': ledger_path}

    def _reopen_conflict(self, built, force_rollback_failure=False):
        root_a, root_b = (Store(built[name].root, ledger_path=built['ledger_path']) for name in ('root_a', 'root_b'))
        self._without_flushes(root_b.conn)
        if force_rollback_failure:
            root_b.conn = _FailRollback(root_b.conn)
            root_b.ledger().conn = _FailRollback(root_b.ledger().conn)
        return dict(built, root_a=root_a, root_b=root_b)

    def _conflict_attempt(self, ctx):
        ctx['root_b'].create_task({
            'id': 'tb', 'supervisor_id': 'rb', 'mode': 'completion', 'target_ids': [ctx['tgt']],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Steal', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': ctx['tgt']}],
            'statements': [ctx['mandate_b']['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [ctx['mandate_b']['ref']]}},
        }, baseline={ctx['sup_b']: ZERO_USAGE, ctx['tgt']: ZERO_USAGE})

    def _conflict_probe_paths(self, ctx):
        return [ctx['root_a'].path, ctx['root_b'].path, ctx['ledger_path']]

    def _conflict_claim_roots(self, ctx):
        return [(ctx['root_a'].root, ctx['ledger_path']), (ctx['root_b'].root, ctx['ledger_path'])]

    def _close_conflict(self, ctx):
        ctx['root_a'].close()
        ctx['root_b'].close()

    def test_m3_hardening_sweep_staged_claim_conflicts_with_a_rival_roots_live_task(self):
        """Scenario 3: the conflict-recovery path -- root_b's claim on tgt is refused inside
        commit_claim_sets() because root_a's own active task still holds it, raising a LedgerError that
        ledger.py's own _transaction() rolls back before store.py's does the same for its own side."""
        self._sweep(self._build_conflict, self._reopen_conflict, self._conflict_attempt, self._conflict_probe_paths, self._conflict_claim_roots, self._close_conflict,
                    natural_exceptions=(StoreError,))

    def test_m3_hardening_sweep_rollback_statement_itself_fails(self):
        """Scenario 4: the same conflict as scenario 3, but every ROLLBACK on both connections is made
        to fail for real, forcing rollback_or_close()'s own close() fallback on both store.py's and
        ledger.py's cleanup -- exactly the "failing rollback" branch the contract names.

        An asynchronous exception always propagates as itself, whether it struck before
        rollback_or_close ever ran (the body's own conflict detection) or at/after the ROLLBACK attempt
        itself: the identity check in _sweep applies at every index, with no exception here. The
        natural, uninterrupted run still ends in RollbackFailed -- the always-failing ROLLBACK turns the
        conflict's own ordinary LedgerError into one even with no injection at all.
        """
        def reopen(built):
            return self._reopen_conflict(built, force_rollback_failure=True)

        self._sweep(self._build_conflict, reopen, self._conflict_attempt, self._conflict_probe_paths, self._conflict_claim_roots, self._close_conflict,
                    natural_exceptions=(ledger_module.RollbackFailed,))

    def test_interrupt_after_state_commit_with_failing_ledger_rollback_propagates_itself(self):
        """The review's own reproduction for fix 1: once commit_state() has already run inside
        commit_claim_sets()'s second phase -- the state change itself committed -- an asynchronous
        exception striking a later ledger statement (here _delete_stale_claims()'s own DELETE), with
        that ledger connection's own ROLLBACK then failing too, must still propagate as the exact
        interrupt object: never StateCommittedError (which would misreport a plain ledger bookkeeping
        failure as one tied to this interrupt) and never RollbackFailed (which would discard it)."""
        ctx = self._build_single()
        store = ctx['store']
        ledger_obj = store.ledger()
        injected = KeyboardInterrupt('post-commit interrupt')
        real_ledger_conn = ledger_obj.conn
        ledger_obj.conn = _FailRollback(_FailOnSql(real_ledger_conn, 'DELETE FROM claims', injected, n=1))
        try:
            with self.assertRaises(KeyboardInterrupt) as caught:
                store.update_task({
                    'id': 't1', 'revision': store.task('t1')['revision'],
                    'changes': {'target_ids': [ctx['tgt2']], 'acceptance': [{'text': 'Also', 'owner': ctx['tgt2']}]},
                }, baseline={ctx['tgt2']: ZERO_USAGE})
            self.assertIs(caught.exception, injected, 'the injected interrupt itself must propagate, not a wrapped StateCommittedError or RollbackFailed')
            # commit_state() already ran before the later ledger statement was interrupted: the state
            # change itself is committed even though the ledger's own bookkeeping is left incomplete.
            self.assertEqual(store.task('t1')['target_ids'], [ctx['tgt2']])
            # Both connections' own locks are released despite that incomplete ledger bookkeeping --
            # the documented, accepted outcome of this method, never a held lock.
            self._probe(ctx['store'].path)
            self._probe(ctx['ledger_path'])
        finally:
            ledger_obj.conn = real_ledger_conn
            self._close_single(ctx)


# ---- Fix 1, bound (a): an exception inside the context-manager machinery before the generator resumes ----

class ContextManagerExitBeforeResumeTests(_IsolatedEnv):
    """close_if_in_transaction()'s own stated bound (a): an asynchronous exception delivered inside the
    context-manager machinery itself -- after the `with` body ends and before the transaction's own
    generator is resumed -- leaves the generator suspended and the transaction open until that
    exception is released; once released, the interpreter closes the suspended generator and its own
    cleanup then rolls back. Each test below drives a transaction's context manager by hand (`__enter__`
    then `__exit__`, the same two calls a `with` statement makes) and, in place of contextlib's own
    `next(self.gen)` resuming call, substitutes _boom() so the call raises the injected exception
    directly instead of ever reaching the real generator -- exactly what happens when an interrupt
    strikes inside contextlib's own machinery before that call reaches it."""

    def test_ledger_transaction_bound_a_releases_once_the_exception_is_released(self):
        ledger_path = Path(self.tmp.name) / 'ledger-bound-a.sqlite3'
        ledger = ledger_module.Ledger(ledger_path)
        cm = ledger._transaction()
        cm.__enter__()
        injected = KeyboardInterrupt('inside contextlib before resume')
        cm.gen = _boom(cm.gen, injected)
        with self.assertRaises(KeyboardInterrupt) as caught:
            cm.__exit__(None, None, None)
        self.assertIs(caught.exception, injected, 'the asynchronous exception itself must propagate')
        # Release it: nothing left holds the suspended generator once its only remaining references --
        # cm and the now-traceback-free exception -- are gone, so the interpreter finalizes it, sending
        # GeneratorExit at the suspended yield and running its own rollback cleanup.
        del caught, cm, injected
        gc.collect()
        probe = sqlite3.connect(str(ledger_path), timeout=2)
        try:
            probe.execute('BEGIN IMMEDIATE')
            probe.execute('COMMIT')
        finally:
            probe.close()
        ledger.close()

    def test_store_transaction_bound_a_releases_once_the_exception_is_released(self):
        sup, tgt, tgt2 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        ledger_path = Path(self.tmp.name) / 'ledger-store-bound-a.sqlite3'
        store = Store(Path(self.tmp.name) / 'state-store-bound-a', ledger_path=ledger_path)
        store.bind({'id': 'r1', 'supervisor': {'runtime': 'claude', 'session_id': sup},
                    'targets': [{'runtime': 'codex', 'session_id': tgt}, {'runtime': 'codex', 'session_id': tgt2}]})
        mandate = store.record_dashboard_mandate_message('bound a')
        store.create_task({
            'id': 't1', 'supervisor_id': 'r1', 'mode': 'completion', 'target_ids': [tgt],
            'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
            'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': tgt}],
            'statements': [mandate['ref']], 'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000, 'cites': [mandate['ref']]}},
        }, baseline={sup: ZERO_USAGE, tgt: ZERO_USAGE})

        real_transaction = store.transaction
        injected = KeyboardInterrupt('inside contextlib before resume')

        def intercepting():
            inner_cm = real_transaction()

            class Intercepting:
                def __enter__(self_):
                    return inner_cm.__enter__()

                def __exit__(self_, exc_type, exc_value, tb):
                    if exc_type is not None:
                        return inner_cm.__exit__(exc_type, exc_value, tb)
                    # The normal-exit path only: substitute _boom() for the real generator exactly where
                    # contextlib's own __exit__ is about to resume it with next(self.gen).
                    inner_cm.gen = _boom(inner_cm.gen, injected)
                    return inner_cm.__exit__(None, None, None)
            return Intercepting()

        store.transaction = intercepting
        try:
            with self.assertRaises(KeyboardInterrupt) as caught:
                store.update_task({
                    'id': 't1', 'revision': store.task('t1')['revision'],
                    'changes': {'target_ids': [tgt2], 'acceptance': [{'text': 'Also', 'owner': tgt2}]},
                }, baseline={tgt2: ZERO_USAGE})
        finally:
            store.transaction = real_transaction
        self.assertIs(caught.exception, injected, 'the asynchronous exception itself must propagate')
        del caught, injected
        gc.collect()
        for db_path in (store.path, ledger_path):
            probe = sqlite3.connect(str(db_path), timeout=2)
            try:
                probe.execute('BEGIN IMMEDIATE')
                probe.execute('COMMIT')
            finally:
                probe.close()
        # The claim invariant: the interrupted update never committed, so the task's own stored row and
        # the ledger's claim for it must both still show the original target, read fresh.
        fresh = Store(store.root, ledger_path=ledger_path)
        try:
            self.assertEqual(fresh.task('t1')['target_ids'], [tgt], 'the interrupted update must never have committed')
            holder = fresh.ledger().holder(tgt)
            self.assertIsNotNone(holder, 'the original claim must still be the one on record')
            self.assertEqual((holder['state_root'], holder['task_id']), (str(fresh.root), 't1'))
        finally:
            fresh.close()
        store.close()
