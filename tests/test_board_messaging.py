"""Deterministic M1 tests for board v1 routing metadata, router_store, OS cursor watcher and `board wait`."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shared.board.cli import _build_parser
from shared.board.router_store import (
    ROUTER_SCHEMA_VERSION,
    RouterStore,
    is_same_process,
    proc_start_id,
    redact_endpoint,
)
from shared.board.router import deliver_batch, deliver_entry_inline, run_router_once
from shared.board.store import (
    BOARD_SCHEMA_VERSION,
    BoardError,
    BoardStore,
    active_vetoes,
    default_board_home,
    default_kit_home,
    detect_actor,
)
from shared.board.transports import TransportError
from shared.board.watch import BoardCursorWatcher, wait_for_entries
from shared.board import watch
from shared.dashboard import data as dash_data

CLI = ROOT / 'shared/scripts/board.py'

def _released_module(tag, path):
    source = subprocess.check_output(['git', 'show', f'{tag}:{path}'], cwd=ROOT, text=True)
    module = types.ModuleType('shared.board._released_fixture')
    module.__file__ = str(ROOT / path)
    exec(compile(source, module.__file__, 'exec'), module.__dict__)
    return module


class _ControlledTransport:
    def __init__(self, target='receiver'):
        self.target = target
        self.sent = []
        self.reconciled = []

    def discover(self, project_root=None):
        return [{'session_id': self.target, 'status': 'idle', 'can_accept_input': True}]

    def send(self, session_id, event_id, text, allow_busy=True):
        self.sent.append((session_id, event_id, text))
        return {'status': 'delivered', 'native_msg_id': event_id}

    def reconcile(self, session_id, event_id):
        self.reconciled.append((session_id, event_id))
        return {'status': 'delivered', 'event_id': event_id, 'native_msg_id': event_id}


def _clean_env(base_env, **overrides):
    env = dict(base_env)
    for key in (
        'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID',
        'ANTIGRAVITY_CONVERSATION_ID', 'ANTIGRAVITY_ROOT_CONVERSATION_ID',
        'ANTIGRAVITY_LS_ADDRESS', 'ANTIGRAVITY_CSRF_TOKEN',
        'PA2S_OPENCODE_SESSION_ID', 'OPENCODE_SESSION_ID',
        'PA2S_BOARD_HOME', 'PA2S_BOARD_HOME',
        'PA2S_HOME', 'PA2S_HOME',
        'PYTHONDONTWRITEBYTECODE',
    ):
        env.pop(key, None)
    env.update(overrides)
    return env


class BoardMessagingM1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='board-m1-'))
        self.home = self.tmp / 'home'
        self.home.mkdir()
        self.board_home = self.home / '.local/state/pa2s/board'
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.name', 'Test'], check=True)
        (self.repo / 'README.md').write_text('hello\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'README.md'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'init'], check=True)
        self.env = _clean_env(
            os.environ,
            HOME=str(self.home),
            XDG_STATE_HOME=str(self.home / '.local/state'),
            PA2S_BOARD_HOME=str(self.board_home),
        )

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, argv, cwd=None, env=None, ok=True):
        run = subprocess.run(
            [sys.executable, str(CLI), *argv],
            cwd=cwd or self.repo,
            env=env or self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(run.returncode, 0 if ok else 1, run.stdout + run.stderr)
        return run

    def test_env_precedence_pa2s_over_legacy(self):
        p_new = self.tmp / 'new-board'
        p_old = self.tmp / 'old-board'
        self.assertEqual(default_board_home({'PA2S_BOARD_HOME': str(p_new), 'MRCALL_KIT_BOARD_HOME': str(p_old)}), p_new.absolute())
        self.assertEqual(default_board_home({'PA2S_BOARD_HOME': '', 'MRCALL_KIT_BOARD_HOME': str(p_old)}), p_old.absolute())
        self.assertEqual(default_board_home({'MRCALL_KIT_BOARD_HOME': str(p_old)}), p_old.absolute())

        k_new = self.tmp / 'new-kit'
        k_old = self.tmp / 'old-kit'
        self.assertEqual(default_kit_home({'PA2S_HOME': str(k_new), 'MRCALL_KIT_HOME': str(k_old)}), k_new.absolute())
        self.assertEqual(default_kit_home({'PA2S_HOME': '   ', 'MRCALL_KIT_HOME': str(k_old)}), k_old.absolute())

    def test_detect_actor_agy_opencode_and_conflicts(self):
        self.assertEqual(
            detect_actor(env={'ANTIGRAVITY_CONVERSATION_ID': 'sub-1', 'ANTIGRAVITY_ROOT_CONVERSATION_ID': 'root-1'}),
            ('agy', 'root-1', 'env'),
        )
        self.assertEqual(
            detect_actor(env={'ANTIGRAVITY_CONVERSATION_ID': 'conv-2'}),
            ('agy', 'conv-2', 'env'),
        )
        self.assertEqual(
            detect_actor(env={'PA2S_OPENCODE_SESSION_ID': 'ses_1', 'OPENCODE_SESSION_ID': 'ses_old'}),
            ('opencode', 'ses_1', 'env'),
        )
        self.assertEqual(
            detect_actor(env={'OPENCODE_SESSION_ID': 'ses_2'}),
            ('opencode', 'ses_2', 'env'),
        )
        with self.assertRaises(BoardError):
            detect_actor(env={'ANTIGRAVITY_CONVERSATION_ID': 'agy-1', 'CODEX_THREAD_ID': 'cx-1'})
        with self.assertRaises(BoardError):
            detect_actor(env={'CLAUDE_CODE_SESSION_ID': 'cc-1', 'OPENCODE_SESSION_ID': 'ses_1'})

    def test_schema_v1_preserved_and_reply_threading_preserves_open_questions(self):
        proj = str(self.repo.resolve())
        with BoardStore(self.board_home, read_only=False) as store:
            ver = store.conn.execute('PRAGMA user_version').fetchone()[0]
            self.assertEqual(ver, BOARD_SCHEMA_VERSION)
            self.assertEqual(ver, 1)

            # Open question remains open while replies go to a separate message thread.
            q = store.question(proj, 'codex', 'cx-1', 'Keep API v1?', target_runtime='claude', max_hops=3, max_tokens=50000)
            self.assertEqual(q['metadata']['hop_count'], 0)
            self.assertEqual(q['metadata']['max_hops'], 3)
            self.assertEqual(q['metadata']['spend_limit'], {'unit': 'tokens', 'max': 50000})
            self.assertEqual(q['metadata']['deliver'], 'auto')

            # Message addressed to same-runtime distinct session
            m1 = store.post(proj, 'claude', 'cc-1', 'Review diff', target_runtime='claude', target_session_id='cc-2', max_hops=5)
            # Reply from cc-2 auto-addresses cc-1 (distinct session_id on same runtime)
            r1 = store.reply('claude', 'cc-2', m1['id'], 'Looks good with one fix', max_hops=10)
            self.assertEqual(r1['metadata']['to_runtime'], 'claude')
            self.assertEqual(r1['metadata']['to_session'], 'cc-1')
            self.assertEqual(r1['metadata']['thread_root_id'], m1['id'])
            self.assertEqual(r1['metadata']['hop_count'], 1)
            # Clamped to parent ceiling (5, not 10)
            self.assertEqual(r1['metadata']['max_hops'], 5)

            # Nested reply to reply increments hop_count to 2 and keeps thread_root_id
            r2 = store.reply('claude', 'cc-1', r1['id'], 'Fixed', max_tokens=20000)
            self.assertEqual(r2['metadata']['hop_count'], 2)
            self.assertEqual(r2['metadata']['thread_root_id'], m1['id'])
            self.assertEqual(r2['metadata']['to_runtime'], 'claude')
            self.assertEqual(r2['metadata']['to_session'], 'cc-2')
            self.assertEqual(r2['metadata']['spend_limit'], {'unit': 'tokens', 'max': 20000})

            # Reply to handoff also works
            ho = store.handoff(proj, 'agy', 'agy-1', 'Handed off', target_runtime='codex', target_session_id='cx-1')
            r_ho = store.reply('codex', 'cx-1', ho['id'], 'Picked up')
            self.assertEqual(r_ho['metadata']['to_runtime'], 'agy')
            self.assertEqual(r_ho['metadata']['to_session'], 'agy-1')
            self.assertEqual(r_ho['metadata']['hop_count'], 1)

            # Reply to veto/hold/claim still refused
            v = store.veto(proj, 'codex', 'cx-1', 'Stop')
            with self.assertRaises(BoardError):
                store.reply('claude', 'cc-1', v['id'], 'Trying to reply to veto')
            c = store.claim(proj, 'codex', 'cx-1', 'src/a.py')
            with self.assertRaises(BoardError):
                store.reply('claude', 'cc-1', c['id'], 'Trying to reply to claim')

            # open_questions still has ONLY q (unaffected by replies to m1/r1/ho)
            st = store.status(project=proj)
            self.assertEqual([item['id'] for item in st['open_questions']], [q['id']])

            # Reply to q closes open_questions and preserves/clamps spend_limit
            rq = store.reply('claude', 'cc-1', q['id'], 'Yes keep it', max_tokens=90000)
            self.assertEqual(rq['metadata']['to_runtime'], 'codex')
            self.assertEqual(rq['metadata']['to_session'], 'cx-1')
            self.assertEqual(rq['metadata']['spend_limit'], {'unit': 'tokens', 'max': 50000})
            self.assertEqual(store.status(project=proj)['open_questions'], [])

        # Existing veto reader and dashboard read_board work on user_version=1 with zero WAL sidecars
        for suffix in ('-wal', '-shm'):
            self.assertFalse((self.board_home / f'board.sqlite3{suffix}').exists())
        self.assertEqual(len(active_vetoes(self.board_home, proj)), 1)
        dash_board = dash_data.read_board(board_home=self.board_home, project=proj)
        self.assertEqual(dash_board['open_questions'], [])
        self.assertEqual(len(dash_board['active_vetoes']), 1)
        for suffix in ('-wal', '-shm'):
            self.assertFalse((self.board_home / f'board.sqlite3{suffix}').exists())

    def test_router_store_permissions_redaction_claims_and_leases(self):
        # Read-only on absent router.sqlite3 creates nothing
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertIsNone(rs.conn)
            self.assertEqual(rs.get_cursor(), 0)
            self.assertEqual(rs.list_presence(), [])
        self.assertFalse(self.board_home.exists())

        secret_csrf = 'super-secret-csrf-token-999'
        secret_pw = 'opencode-secret-password-888'
        with RouterStore(self.board_home, read_only=False) as rs:
            ver = rs.conn.execute('PRAGMA user_version').fetchone()[0]
            self.assertEqual(ver, ROUTER_SCHEMA_VERSION)
            rs.upsert_presence(
                'agy', 'agy-root-1', str(self.repo.resolve()),
                cwd=str(self.repo), pid=os.getpid(), start_ticks=proc_start_id(os.getpid()),
                endpoint={'kind': 'agy_ls', 'ls_address': '127.0.0.1:41234', 'csrf_token': secret_csrf},
            )
            rs.upsert_presence(
                'opencode', 'ses_abc', str(self.repo.resolve()),
                endpoint={'kind': 'opencode_http', 'url': 'http://127.0.0.1:49374', 'password': secret_pw},
            )
            # Public projection strips all secret values
            public = rs.list_presence()
            dumped = json.dumps(public)
            self.assertNotIn(secret_csrf, dumped)
            self.assertNotIn(secret_pw, dumped)
            self.assertTrue(all(item['has_endpoint'] for item in public))
            # Private lookup retains secrets for local transport
            priv = rs.get_presence_private('agy', 'agy-root-1')
            self.assertEqual(priv['endpoint']['csrf_token'], secret_csrf)

            # Atomic UNIQUE delivery claim
            d1 = rs.claim_delivery('bd-111111111111', 1, str(self.repo.resolve()), 'claude', 'cc-1', 'codex', 'cx-1')
            self.assertIsNotNone(d1)
            d2 = rs.claim_delivery('bd-111111111111', 1, str(self.repo.resolve()), 'claude', 'cc-1', 'codex', 'cx-1')
            self.assertIsNone(d2)

            # Live wait lease verified via proc_start_id
            sid = proc_start_id(os.getpid())
            self.assertIsNotNone(sid)
            self.assertTrue(is_same_process(os.getpid(), sid))
            self.assertFalse(is_same_process(os.getpid(), sid + '-wrong'))
            rs.register_wait_lease('agy', 'agy-root-1', str(self.repo.resolve()), 0)
            self.assertTrue(rs.has_live_wait_lease('agy', 'agy-root-1', str(self.repo.resolve())))
            rs.release_wait_lease('agy', 'agy-root-1')
            self.assertFalse(rs.has_live_wait_lease('agy', 'agy-root-1', str(self.repo.resolve())))

        self.assertEqual(stat.S_IMODE(self.board_home.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.board_home / 'router.sqlite3').stat().st_mode), 0o600)

        # Unsafe permissions refused
        (self.board_home / 'router.sqlite3').chmod(0o644)
        with self.assertRaises(BoardError):
            RouterStore(self.board_home, read_only=True)
        (self.board_home / 'router.sqlite3').chmod(0o600)

    def test_os_inotify_wait_wakeup_latency_and_lease_handoff(self):
        proj = str(self.repo.resolve())
        # Initialize DB with one unrelated post
        with BoardStore(self.board_home, read_only=False) as store:
            init = store.post(proj, 'claude', 'cc-1', 'init broadcast')
        self.assertEqual(init['sequence'], 1)

        # Launch real CLI `board wait --for-me` subprocess for agy:agy-wait-1
        agy_env = {**self.env, 'ANTIGRAVITY_ROOT_CONVERSATION_ID': 'agy-wait-1'}
        waiter = subprocess.Popen(
            [sys.executable, str(CLI), '--json', 'wait', '--for-me', '--since', '1', '--timeout', '5'],
            cwd=self.repo,
            env=agy_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            # Wait until lease is registered in router.sqlite3
            lease_seen = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if (self.board_home / 'router.sqlite3').exists():
                    with RouterStore(self.board_home, read_only=True) as rs:
                        if rs.has_live_wait_lease('agy', 'agy-wait-1', proj):
                            lease_seen = True
                            break
                time.sleep(0.02)
            self.assertTrue(lease_seen, 'wait lease was not registered in router.sqlite3')

            # Post addressed entry from Codex and measure wakeup latency
            t0 = time.monotonic()
            cx_env = {**self.env, 'CODEX_THREAD_ID': 'cx-sender-1'}
            posted = json.loads(
                self.run_cli(
                    ['--json', 'post', '--to-runtime', 'agy', '--to-session', 'agy-wait-1', 'Ping over inotify'],
                    env=cx_env,
                ).stdout
            )['result']
            out, err = waiter.communicate(timeout=3.0)
            elapsed = time.monotonic() - t0
        finally:
            if waiter.poll() is None:
                waiter.kill()
                waiter.wait(timeout=2)

        self.assertEqual(waiter.returncode, 0, out + err)
        payload = json.loads(out)['result']
        self.assertFalse(payload['timed_out'])
        if sys.platform == 'linux':
            self.assertEqual(payload['backend'], 'inotify')
            self.assertLess(elapsed, 0.5, f'inotify wakeup took {elapsed:.3f}s')
        self.assertEqual([e['id'] for e in payload['entries']], [posted['id']])

        # Delivery recorded as via='wait', state='delivered', and lease cleaned up
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertFalse(rs.has_live_wait_lease('agy', 'agy-wait-1', proj))
            deliv = rs.get_delivery_for(posted['id'], 'agy', 'agy-wait-1')
            self.assertIsNotNone(deliv)
            self.assertEqual(deliv['via'], 'wait')
            self.assertEqual(deliv['state'], 'delivered')

    def test_launcher_symlink_preserves_logical_entry_and_install_root(self):
        source_cache = ROOT / 'shared/board/__pycache__'
        before = {path.name: path.stat().st_mtime_ns for path in source_cache.glob('*.pyc')}
        fake_kit = self.tmp / 'fake-kit'
        fake_kit.mkdir()
        (fake_kit / 'board').symlink_to(CLI)
        (fake_kit / 'board_app').symlink_to(ROOT / 'shared/board')
        code = (
            'import importlib.machinery, importlib.util; '
            f'path = {str(fake_kit / "board")!r}; '
            'loader = importlib.machinery.SourceFileLoader("b_entry", path); '
            'spec = importlib.util.spec_from_loader("b_entry", loader); '
            'mod = importlib.util.module_from_spec(spec); loader.exec_module(mod); '
            'cli = mod._load_board_pkg(); '
            'print(cli._ENTRY_PATH); print(cli._INSTALL_ROOT)'
        )
        res = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, check=True)
        lines = res.stdout.strip().splitlines()
        self.assertEqual(lines[0], str(fake_kit / 'board'))
        self.assertEqual(lines[1], str(fake_kit))
        self.assertEqual({path.name: path.stat().st_mtime_ns for path in source_cache.glob('*.pyc')}, before)

    def test_fresh_board_wait_before_first_post_survives_init_race(self):
        proj = str(self.repo.resolve())
        self.assertFalse(self.board_home.exists())
        agy_env = {**self.env, 'ANTIGRAVITY_ROOT_CONVERSATION_ID': 'agy-fresh-1'}
        cx_env = {**self.env, 'CODEX_THREAD_ID': 'cx-fresh-1'}

        # Repeat across multiple fresh board homes to exercise the exact O_CREAT -> _schema() race.
        for idx in range(5):
            fresh_home = self.tmp / f'fresh-board-{idx}'
            w_env = {**agy_env, 'PA2S_BOARD_HOME': str(fresh_home)}
            s_env = {**cx_env, 'PA2S_BOARD_HOME': str(fresh_home)}
            waiter = subprocess.Popen(
                [sys.executable, str(CLI), '--json', 'wait', '--for-me', '--since', '0', '--timeout', '5'],
                cwd=self.repo,
                env=w_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if (fresh_home / 'router.sqlite3').exists():
                        with RouterStore(fresh_home, read_only=True) as rs:
                            if rs.has_live_wait_lease('agy', 'agy-fresh-1', proj):
                                break
                    time.sleep(0.01)
                posted = json.loads(
                    self.run_cli(
                        ['--json', 'post', '--to-runtime', 'agy', '--to-session', 'agy-fresh-1', f'first-{idx}'],
                        env=s_env,
                    ).stdout
                )['result']
                out, err = waiter.communicate(timeout=3.0)
            finally:
                if waiter.poll() is None:
                    waiter.kill()
                    waiter.wait(timeout=2)
            self.assertEqual(waiter.returncode, 0, out + err)
            res = json.loads(out)['result']
            self.assertFalse(res['timed_out'])
            self.assertEqual([e['id'] for e in res['entries']], [posted['id']])

        # Fail-closed rejection still applies to genuinely wrong-version populated databases.
        bad_home = self.tmp / 'bad-schema-board'
        bad_home.mkdir(mode=0o700)
        bad_db = bad_home / 'board.sqlite3'
        with sqlite3.connect(bad_db) as conn:
            conn.execute('CREATE TABLE entries (x INT)')
            conn.execute('PRAGMA user_version=99')
        bad_db.chmod(0o600)
        with BoardCursorWatcher(bad_home, env=self.env) as watcher:
            with self.assertRaises(BoardError):
                watcher.read_since(0)

    def test_wait_drains_multiple_pages_of_non_matching_entries_without_stalling(self):
        proj = str(self.repo.resolve())
        with BoardStore(self.board_home, read_only=False) as store:
            with store._transaction():
                for i in range(405):
                    store._insert(proj, 'codex', 'cx-bulk', 'env', 'message', f'noise {i}', metadata={'deliver': 'none'})
                target = store._insert(
                    proj, 'codex', 'cx-bulk', 'env', 'message', 'target message',
                    metadata={'to_runtime': 'agy', 'to_session': 'agy-target', 'deliver': 'auto', 'hop_count': 0, 'max_hops': 4},
                )
        res = wait_for_entries(
            self.board_home,
            project=proj,
            since_seq=0,
            for_me=True,
            runtime='agy',
            session_id='agy-target',
            timeout=0.3,
            env=self.env,
        )
        self.assertFalse(res['timed_out'])
        self.assertEqual(res['last_sequence'], target['sequence'])
        self.assertEqual([e['id'] for e in res['entries']], [target['id']])

    def test_legacy_passive_history_and_runtime_only_sticky_resolution(self):
        proj = str(self.repo.resolve())
        old = _released_module('v9.26.0', 'shared/board/store.py')
        with old.BoardStore(self.board_home, read_only=False) as store:
            passive = store.handoff(proj, 'claude', 'sender', 'Historical handoff',
                                    target_runtime='codex', target_session_id='receiver')
        self.assertNotIn('deliver', passive['metadata'])
        transport = _ControlledTransport('first')
        with BoardStore(self.board_home, read_only=False) as store:
            entry = store.post(proj, 'claude', 'sender', 'Automatic entry', target_runtime='codex')
        result = deliver_entry_inline(self.board_home, entry, env=self.env, transport_for=lambda _: transport)
        self.assertEqual(result['state'], 'delivered')
        self.assertEqual(transport.sent[0][0], 'first')
        # A restarted router discovering a different root cannot retarget.
        transport.target = 'second'
        run_router_once(self.board_home, env=self.env, transport_for=lambda _: transport)
        self.assertEqual(len(transport.sent), 1)
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual(rs.entry_deliveries(passive['id']), [])
            self.assertEqual([r['target_session_id'] for r in rs.entry_deliveries(entry['id'])], ['first'])
        with BoardStore(self.board_home, read_only=True) as store:
            self.assertEqual(store.entry_by_id(passive['id'])['body'], 'Historical handoff')

        # Competing discovery results are arbitrated by the same durable receipt.
        with BoardStore(self.board_home, read_only=False) as store:
            competing = store.post(proj, 'claude', 'sender', 'Racing resolution', target_runtime='codex')
        gate = threading.Barrier(2)
        errors = []
        transports = [_ControlledTransport('race-one'), _ControlledTransport('race-two')]

        def race(transport):
            discover = transport.discover

            def synchronized(project_root=None):
                gate.wait(5)
                return discover(project_root)

            transport.discover = synchronized
            try:
                deliver_entry_inline(self.board_home, competing, env=self.env, transport_for=lambda _: transport)
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=race, args=(transport,)) for transport in transports]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sum(len(transport.sent) for transport in transports), 1)
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual(len(rs.entry_deliveries(competing['id'])), 1)

    def test_wait_filter_and_default_cursor_arbitration(self):
        proj = str(self.repo.resolve())
        target = 'fixture-codex-waiter'
        # This is the review's real CLI mismatch. A missing isolated runtime
        # prevents any native service call, even on a developer machine.
        env = dict(self.env, CODEX_HOME=str(self.home / 'codex'),
                   PA2S_SUPERVISION_RUNTIME=str(self.home / 'no-runtime'))
        waiter = subprocess.Popen(
            [sys.executable, str(CLI), '--runtime', 'codex', '--session-id', target,
             '--json', 'wait', '--for-me', '--since', '0', '--kind', 'question', '--timeout', '1.5', '--progress'],
            cwd=self.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with RouterStore(self.board_home, read_only=True) as rs:
                    if rs.has_live_wait_lease('codex', target, proj):
                        break
                time.sleep(0.01)
            else:
                self.fail('question waiter did not register its lease')
            post = json.loads(self.run_cli(
                ['--runtime', 'operator', '--session-id', 'operator-fixture', '--json', 'post',
                 '--to-runtime', 'codex', '--to-session', target, 'Not a question'],
                env=env,
            ).stdout)['result']
            out, err = waiter.communicate(timeout=5)
        finally:
            if waiter.poll() is None:
                waiter.kill()
                waiter.wait()
        self.assertEqual(waiter.returncode, 0, out + err)
        self.assertTrue(json.loads(out)['result']['timed_out'])
        self.assertIn('Waiting for board entries after #0', err)
        self.assertNotEqual(post['delivery']['state'], 'queued_for_waiter')
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertIsNotNone(rs.get_delivery_for(post['id'], 'codex', target))

        # Force the exact interleaving: the sender commits between lease
        # registration and the waiter's first scan of the board.
        registered = RouterStore.register_wait_lease
        transport = _ControlledTransport(target)
        queued = []

        def insert_after_registration(rs, *args, **kwargs):
            lease = registered(rs, *args, **kwargs)
            with BoardStore(self.board_home, read_only=False) as store:
                entry = store.question(proj, 'claude', 'sender', 'Question at registration',
                                       target_runtime='codex', target_session_id=target)
            result = deliver_entry_inline(self.board_home, entry, env=self.env, transport_for=lambda _: transport)
            self.assertEqual(result['state'], 'queued_for_waiter')
            self.assertEqual(rs.get_delivery_for(entry['id'], 'codex', target)['state'], 'pending_relay')
            queued.append(entry)
            return lease

        with patch.object(RouterStore, 'register_wait_lease', insert_after_registration):
            result = wait_for_entries(self.board_home, project=proj, for_me=True,
                                      runtime='codex', session_id=target, kind='question',
                                      timeout=0.5, env=self.env)
        self.assertFalse(result['timed_out'])
        self.assertEqual([e['id'] for e in result['entries']], [queued[0]['id']])
        self.assertEqual(transport.sent, [])
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual(rs.get_delivery_for(queued[0]['id'], 'codex', target)['state'], 'delivered')

        # A leased message that was never consumed remains retryable after
        # the lease disappears, even when no router was running at post time.
        with RouterStore(self.board_home, read_only=False) as rs:
            rs.register_wait_lease('codex', 'departed-waiter', proj, 0, kind='message')
        with BoardStore(self.board_home, read_only=False) as store:
            pending = store.post(proj, 'claude', 'sender', 'Pending for vanished waiter',
                                 target_runtime='codex', target_session_id='departed-waiter')
        inline = deliver_entry_inline(self.board_home, pending, env=self.env, transport_for=lambda _: transport)
        self.assertEqual(inline['state'], 'queued_for_waiter')
        with RouterStore(self.board_home, read_only=False) as rs:
            self.assertEqual(rs.get_delivery_for(pending['id'], 'codex', 'departed-waiter')['state'], 'pending_relay')
            rs.release_wait_lease('codex', 'departed-waiter')
        run_router_once(self.board_home, env=self.env, transport_for=lambda _: transport)
        self.assertEqual(sum('Pending for vanished waiter' in text for _, _, text in transport.sent), 1)

        # A runtime-only message can target an eligible all-project waiter
        # without requiring a native discovery result or presence registration.
        with RouterStore(self.board_home, read_only=False) as rs:
            lease = rs.register_wait_lease('opencode', 'all-projects', None, 0)
        with BoardStore(self.board_home, read_only=False) as store:
            eligible = store.post(proj, 'claude', 'sender', 'All-project waiting target',
                                  target_runtime='opencode')
        transport = _ControlledTransport()
        transport.discover = lambda project_root=None: []
        queued = deliver_entry_inline(self.board_home, eligible, env=self.env, transport_for=lambda _: transport)
        self.assertEqual(queued['state'], 'queued_for_waiter')
        self.assertEqual(queued['target_session_id'], 'all-projects')
        with RouterStore(self.board_home, read_only=False) as rs:
            self.assertTrue(rs.consume_wait(eligible, 'opencode', 'all-projects', lease['lease_id']))
            self.assertEqual(rs.entry_deliveries(eligible['id'])[0]['state'], 'delivered')
            rs.release_wait_lease('opencode', 'all-projects', lease_id=lease['lease_id'])
        self.assertEqual(transport.sent, [])

        # A pull-only runtime wildcard is not a selected native recipient.
        with BoardStore(self.board_home, read_only=False) as store:
            pull = store.post(proj, 'claude', 'sender', 'Pull only', target_runtime='muse')
        initial = deliver_entry_inline(self.board_home, pull, env=self.env, transport_for=lambda _: transport)
        self.assertEqual(initial['state'], 'pull_only')
        result = wait_for_entries(self.board_home, project=proj, since_seq=pull['sequence'] - 1, for_me=True,
                                  runtime='muse', session_id='pull-reader', timeout=0.5, env=self.env)
        self.assertEqual([entry['id'] for entry in result['entries']], [pull['id']])
        with RouterStore(self.board_home, read_only=True) as rs:
            receipt = rs.entry_deliveries(pull['id'])[0]
            self.assertEqual(receipt['delivery_id'], initial['delivery_id'])
            self.assertEqual(receipt['target_session_id'], 'pull-reader')
        self.assertEqual(transport.sent, [])

    def test_wait_readiness_and_progress_are_filtered_and_nonmutating(self):
        proj = str(self.repo.resolve())
        env = dict(self.env, CODEX_HOME=str(self.home / 'codex'),
                   PA2S_SUPERVISION_RUNTIME=str(self.home / 'no-runtime'))
        readiness = ['--json', 'presence', 'list', '--runtime-filter', 'codex', '--wait-kind', 'question']
        self.assertEqual(json.loads(self.run_cli(readiness, env=env).stdout)['result'], [])
        self.assertFalse(self.board_home.exists())

        with BoardStore(self.board_home) as store:
            previous = store.post(proj + '-other', 'operator', 'fixture', 'Prior entry')
        with RouterStore(self.board_home) as rs:
            for name in ('stale', 'wrong-kind', 'wrong-project', 'future-cursor', 'expired', 'dead-pid'):
                rs.upsert_presence('codex', name, proj)
            rs.register_wait_lease('codex', 'wrong-kind', proj, 0, kind='reply')
            rs.register_wait_lease('codex', 'wrong-project', proj + '-other', 0, kind='question')
            rs.register_wait_lease('codex', 'future-cursor', proj, previous['sequence'] + 1, kind='question')
            rs.register_wait_lease('codex', 'expired', proj, 0, ttl_seconds=-1, kind='question')
            rs.register_wait_lease('codex', 'dead-pid', proj, 0, start_id='not-this-process', kind='question')
            rs.register_wait_lease('codex', 'global-waiter', None, previous['sequence'], kind='question')

        waiter = subprocess.Popen(
            [sys.executable, str(CLI), '--runtime', 'codex', '--session-id', 'ready', '--json',
             'wait', '--for-me', '--kind', 'question', '--timeout', '12', '--progress'],
            cwd=self.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            progress = waiter.stderr.readline()
            self.assertIn('Waiting for the oldest entry this session has not received', progress)
            self.assertIn('kind=question, recipient=codex:ready, deadline in ', progress)
            self.assertIsNone(waiter.poll())
            with RouterStore(self.board_home, read_only=True) as rs:
                before_presence = rs.list_presence()
                before_leases = [tuple(row) for row in rs.conn.execute('SELECT * FROM wait_leases').fetchall()]
            plain = json.loads(self.run_cli(readiness[:-2], env=env).stdout)['result']
            observed = json.loads(self.run_cli(readiness, env=env).stdout)['result']
            by_name = {item['session_id']: item for item in observed}
            self.assertEqual({name for name, item in by_name.items() if item['board_wait_ready']},
                             {'ready', 'global-waiter'})
            self.assertEqual(by_name['ready']['board_wait_project'], proj)
            self.assertIsNone(by_name['global-waiter']['board_wait_project'])
            for item in plain:
                self.assertEqual({key: by_name[item['session_id']][key] for key in item}, item)
            self.assertFalse(by_name['ready']['can_accept_input'])
            self.assertNotIn('waiter_pid', by_name['global-waiter'])
            text = self.run_cli(readiness[1:], env=env).stdout
            self.assertIn('board-wait=yes', text)
            self.assertIn('board-wait=no', text)
            with RouterStore(self.board_home, read_only=True) as rs:
                self.assertEqual(rs.list_presence(), before_presence)
                self.assertEqual([tuple(row) for row in rs.conn.execute('SELECT * FROM wait_leases').fetchall()],
                                 before_leases)
            question = json.loads(self.run_cli(
                ['--runtime', 'operator', '--session-id', 'lead', '--json', 'question', '--to-runtime',
                 'codex', '--to-session', 'ready', '--no-push', 'Ready question'], env=env).stdout)['result']
            out, err = waiter.communicate(timeout=5)
            self.assertEqual(waiter.returncode, 0, err)
            result = json.loads(out)['result']
            self.assertFalse(result['timed_out'])
            self.assertEqual([item['id'] for item in result['entries']], [question['id']])
            with RouterStore(self.board_home, read_only=True) as rs:
                self.assertEqual(rs.get_delivery_for(question['id'], 'codex', 'ready')['state'], 'delivered')
        finally:
            if waiter.poll() is None:
                waiter.kill()
                waiter.wait()

    def test_unchanging_wait_returns_each_unread_message_once_oldest_first(self):
        proj = str(self.repo.resolve())
        peer = ['--runtime', 'codex', '--session-id', 'peer']

        def wait():
            return self.run_cli([*peer, 'wait', '--for-me', '--timeout', '0']).stdout

        with BoardStore(self.board_home) as store:
            old = store.post(proj, 'claude', 'lead', 'Goodbye to every session', target_runtime='codex', deliver='none')
            early = store.question(proj, 'claude', 'lead', 'Asked before the session appeared', target_runtime='codex',
                                   target_session_id='peer', deliver='none')
        # A new session gets what was sent to it, never what was sent to its whole client before it appeared.
        self.assertIn(early['id'], wait())
        self.assertIn('run the same command again', wait())

        # Messages that arrive between two waits come back one at a time, oldest first, once.
        with BoardStore(self.board_home) as store:
            store.post(proj, 'claude', 'lead', 'Not for this session', target_runtime='codex',
                       target_session_id='another', deliver='none')
            exact = store.question(proj, 'claude', 'lead', 'First', target_runtime='codex',
                                   target_session_id='peer', deliver='none')
            whole_client = store.post(proj, 'claude', 'lead', 'Second', target_runtime='codex', deliver='none')
        outputs = [wait(), wait(), wait()]
        self.assertIn(exact['id'], outputs[0])
        self.assertNotIn(whole_client['id'], outputs[0])
        self.assertIn(whole_client['id'], outputs[1])
        self.assertIn('run the same command again', outputs[2])

        # An explicit position still returns every match after it that this session has not received.
        explicit = json.loads(self.run_cli([*peer, '--json', 'wait', '--for-me', '--since', '0', '--timeout', '0']).stdout)
        self.assertEqual([entry['id'] for entry in explicit['result']['entries']], [old['id']])

    def test_idle_wait_sleeps_until_the_board_is_written_and_misses_nothing(self):
        proj = str(self.repo.resolve())

        def ask(store, body):
            return store.question(proj, 'claude', 'lead', body, target_runtime='codex', target_session_id='peer',
                                  deliver='none')

        def wait(timeout):
            return [entry['body'] for entry in wait_for_entries(
                self.board_home, project=proj, for_me=True, runtime='codex', session_id='peer', timeout=timeout,
                env=self.env)['entries']]

        # A session that reads while another one writes leaves the -wal file behind. From then on every
        # read makes SQLite touch its side files, and a wait that takes that for a change never sleeps.
        with BoardStore(self.board_home) as store:
            ask(store, 'One')
            reader = BoardStore(self.board_home, read_only=True)
            reader.max_sequence()
        reader.close()
        self.assertTrue((self.board_home / 'board.sqlite3-wal').exists())
        self.assertEqual(wait(0), ['One'])
        reads, unseen = [], []
        read_since = watch.BoardCursorWatcher.read_since

        def counted(*args, **kwargs):
            entries = read_since(*args, **kwargs)
            reads.append(entries)
            if entries and entries[-1]['body'] == 'Two' and not unseen:
                # The operating system reports a write before SQLite shows the commit to readers.
                unseen.append(entries)
                return []
            return entries

        with patch.object(watch.BoardCursorWatcher, 'read_since', counted):
            self.assertEqual(wait(1), [])
            self.assertLess(len(reads), 10)

            returned = threading.Event()

            def write():
                with BoardStore(self.board_home) as store:
                    ask(store, 'Two')
                    # Closing writes to the board once more and would wake the wait by itself.
                    returned.wait(6)

            writer = threading.Timer(0.3, write)
            writer.start()
            started = time.monotonic()
            self.assertEqual(wait(20), ['Two'])
            elapsed = time.monotonic() - started
            returned.set()
            writer.join()
        self.assertTrue(unseen)
        self.assertLess(elapsed, 5)

    def test_wait_outlasts_a_board_that_a_slow_disk_keeps_locked(self):
        proj = str(self.repo.resolve())
        with BoardStore(self.board_home) as store:
            store.post(proj, 'claude', 'lead', 'Here')
        waiter = subprocess.Popen(
            [sys.executable, str(CLI), '--runtime', 'codex', '--session-id', 'peer', 'wait', '--for-me', '--timeout', '20'],
            cwd=self.repo, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            deadline, waiting = time.monotonic() + 10, []
            while not waiting and time.monotonic() < deadline:
                time.sleep(0.05)
                with RouterStore(self.board_home, read_only=True) as rs:
                    waiting = rs.matching_waiter_details(proj, None, None)
            self.assertTrue(waiting, 'the wait did not start')
            # The last writer to close keeps every reader out until the disk has synced its checkpoint.
            with BoardStore(self.board_home) as store:
                store.conn.execute('PRAGMA locking_mode=EXCLUSIVE')
                asked = store.question(proj, 'claude', 'lead', 'Still there?', target_runtime='codex',
                                       target_session_id='peer', deliver='none')
                time.sleep(2.5)
            output, _ = waiter.communicate(timeout=10)
            self.assertEqual(waiter.returncode, 0, output)
            self.assertIn(asked['id'], output)
        finally:
            if waiter.poll() is None:
                waiter.kill()
                waiter.communicate()

    def test_caller_without_a_registration_first_appears_once(self):
        lead = ['--runtime', 'claude', '--session-id', 'lead']
        for caller, client in ((['--all-projects', '--runtime', 'codex', '--session-id', 'peer'], 'codex'),
                               (['--runtime', 'operator', '--session-id', 'me'], 'operator')):
            with self.subTest(client=client):
                def wait():
                    return self.run_cli([*caller, 'wait', '--for-me', '--timeout', '0']).stdout

                self.run_cli([*lead, 'post', '--to-runtime', client, '--no-push', f'Before {client} came'])
                self.assertIn('no message for this session yet', wait())
                self.run_cli([*lead, 'post', '--to-runtime', client, '--no-push', f'Between two waits of {client}'])
                self.assertIn(f'Between two waits of {client}', wait())
                self.assertIn('no message for this session yet', wait())
        # The note about the first appearance belongs to no project and is no registration.
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual([row['session_id'] for row in rs.list_presence()], ['lead'])
        self.assertEqual([row['session_id'] for row in dash_data.read_board(board_home=self.board_home)['presence']], ['lead'])

    def test_unchanging_wait_returns_messages_that_no_push_delivered(self):
        proj = str(self.repo.resolve())
        transport = _ControlledTransport('peer')

        def refuse(*_args, **_kwargs):
            raise TransportError('the client is closed')

        transport.send = refuse

        def ask(runtime, session, body):
            with BoardStore(self.board_home) as store:
                return store.question(proj, 'claude', 'lead', body, target_runtime=runtime, target_session_id=session)

        def wait(runtime, session, timeout=0):
            result = wait_for_entries(self.board_home, project=proj, for_me=True, runtime=runtime,
                                      session_id=session, timeout=timeout, env=self.env)
            return [entry['id'] for entry in result['entries']]

        # Pushed between two waits, and refused by the client.
        self.assertEqual(wait('codex', 'peer'), [])
        refused = ask('codex', 'peer', 'Refused push')
        self.assertEqual(deliver_entry_inline(self.board_home, refused, env=self.env,
                                              transport_for=lambda _: transport)['state'], 'pending_relay')
        self.assertEqual(wait('codex', 'peer'), [refused['id']])
        self.assertEqual(wait('codex', 'peer'), [])

        # Still being pushed when the wait starts: the same wait returns it once the push has failed.
        pending = ask('codex', 'peer', 'Push in progress')
        with RouterStore(self.board_home) as rs:
            receipt, _queue = rs.claim_for_push(pending, 'codex', 'peer', via='inline')
        looked, answers = threading.Event(), []
        still_to_come = watch._still_to_come

        def observed(*args):
            found = still_to_come(*args)
            if found:
                looked.set()
            return found

        with patch.object(watch, '_still_to_come', observed):
            waiter = threading.Thread(target=lambda: answers.append(wait('codex', 'peer', timeout=10)))
            waiter.start()
            self.assertTrue(looked.wait(5), 'the wait did not see the push in progress')
            with RouterStore(self.board_home) as rs:
                rs.update_delivery(receipt['delivery_id'], state='pending_relay', last_error='the client is closed')
            waiter.join(9)
        self.assertEqual(answers, [[pending['id']]])

        # The push fails right after the wait was refused the message, before it looks at the receipt.
        racing = ask('codex', 'peer', 'Failed in between')
        with RouterStore(self.board_home) as rs:
            receipt, _queue = rs.claim_for_push(racing, 'codex', 'peer', via='inline')
        claim_wait, failed = RouterStore.claim_wait, []

        def refused_then_failed(store, entry, *args):
            row = claim_wait(store, entry, *args)
            if not row and entry['id'] == racing['id'] and not failed:
                with RouterStore(self.board_home) as rs:
                    failed.append(rs.update_delivery(receipt['delivery_id'], state='pending_relay',
                                                     last_error='the client is closed'))
            return row

        with patch.object(RouterStore, 'claim_wait', refused_then_failed):
            self.assertEqual(wait('codex', 'peer', timeout=8), [racing['id']])
        self.assertTrue(failed)

        # Muse Code is never pushed to: its exact session fetches the message with a wait.
        pulled = ask('muse', 'reader', 'Fetch me')
        self.assertEqual(deliver_entry_inline(self.board_home, pulled, env=self.env,
                                              transport_for=lambda _: transport)['state'], 'pull_only')
        self.assertEqual(wait('muse', 'reader'), [pulled['id']])
        self.assertEqual(wait('muse', 'reader'), [])

    def test_unchanging_wait_returns_messages_whose_push_a_guard_refused(self):
        proj = str(self.repo.resolve())
        transport = _ControlledTransport('peer')

        def deliver(entry):
            return deliver_entry_inline(self.board_home, entry, env=self.env, transport_for=lambda _: transport)

        def wait(session='peer'):
            result = wait_for_entries(self.board_home, project=proj, for_me=True, runtime='codex',
                                      session_id=session, timeout=0, env=self.env)
            return [entry['id'] for entry in result['entries']]

        self.assertEqual(wait(), [])
        with BoardStore(self.board_home) as store:
            veto = store.veto(proj, 'claude', 'lead', 'The schema is frozen')
            asked = store.question(proj, 'claude', 'lead', 'Sent under a VETO', target_runtime='codex',
                                   target_session_id='peer')
            self.assertEqual(deliver(asked)['state'], 'blocked_veto')
            self.assertEqual(wait(), [asked['id']])
            store.lift('claude', 'lead', veto['id'], 'Decided')
            # The fifth reply of a thread is one hop too many for a push. Its session still gets it.
            last = asked
            for number in range(1, 6):
                author = ('codex', 'peer') if number % 2 else ('claude', 'lead')
                last = store.reply(*author, last['id'], f'Reply {number}', deliver='none' if number < 5 else None)
        self.assertEqual(deliver(last)['state'], 'blocked_max_hops')
        result = wait_for_entries(self.board_home, project=proj, for_me=True, runtime='claude', session_id='lead',
                                  timeout=0, env=self.env, since_seq=last['sequence'] - 1)
        self.assertEqual([entry['id'] for entry in result['entries']], [last['id']])
        self.assertEqual(transport.sent, [])

        # Every state in which nothing was handed over leaves the message to the wait. In the others the
        # session has it or may have it.
        outcomes = {}
        for state in ('pending_relay', 'deferred_waiting', 'rate_limited', 'circuit_open', 'pull_only', 'failed',
                      'blocked_veto', 'blocked_max_hops', 'blocked_ping_pong', 'blocked_spend_limit',
                      'uncertain', 'unresolved', 'delivered'):
            with BoardStore(self.board_home) as store:
                entry = store.question(proj, 'claude', 'lead', state, target_runtime='codex', target_session_id=state)
            with RouterStore(self.board_home) as rs:
                rs.claim_delivery(entry['id'], entry['sequence'], proj, 'claude', 'lead', 'codex', state, state=state)
            outcomes[state] = wait(state) == [entry['id']]
        self.assertEqual([state for state, returned in outcomes.items() if not returned],
                         ['uncertain', 'unresolved', 'delivered'])

    def test_unchanging_wait_returns_what_automatic_delivery_assigned_to_a_new_session(self):
        proj = str(self.repo.resolve())
        transport = _ControlledTransport('peer')

        def refuse(*_args, **_kwargs):
            raise TransportError('the client is closed')

        def wait(session):
            result = wait_for_entries(self.board_home, project=proj, for_me=True, runtime='codex',
                                      session_id=session, timeout=0, env=self.env)
            return [entry['id'] for entry in result['entries']]

        transport.send = refuse
        with BoardStore(self.board_home) as store:
            assigned = store.question(proj, 'claude', 'lead', 'To whichever Codex is open', target_runtime='codex')
            store.question(proj, 'claude', 'lead', 'Old and assigned to nobody', target_runtime='codex', deliver='none')
        receipt = deliver_entry_inline(self.board_home, assigned, env=self.env, transport_for=lambda _: transport)
        self.assertEqual((receipt['state'], receipt['target_session_id']), ('pending_relay', 'peer'))
        # Only this session can take it now, although it first uses the board after the message was sent.
        self.assertEqual(wait('someone-else'), [])
        self.assertEqual(wait('peer'), [assigned['id']])
        self.assertEqual(wait('peer'), [])

    def test_skill_commands_work_as_written_and_keep_one_approval(self):
        text = (ROOT / 'shared/skills/board/SKILL.md').read_text(encoding='utf-8')
        blocks = re.findall(r'^( *)```sh\n(.*?)^\1```', text, re.S | re.M)
        commands = [line.strip() for _indent, block in blocks for line in block.splitlines() if line.strip()]
        program = '/ABSOLUTE/PATH/board'
        # A client can remember one approval for every command that starts with the approved words.
        # A path to expand, a pipe or a substitution makes it ask its user again. With `python3` in
        # front, Claude Code offers to allow every Python command instead of the board alone.
        self.assertEqual(commands[0], program)
        self.assertIn(f'`["{program}"]`', text)
        # The agent, its user and Codex's automatic review decide on these texts. Each one has to say
        # where the messages are and who gets to read them.
        opening = text[text.index('# Board'):text.index('## Run the command')]
        reason = re.search(r'`justification` set to `([^`]+)`', text).group(1)
        for told in (opening, reason):
            self.assertIn('a file on this computer', told)
            self.assertRegex(told, r'other (coding )?sessions .*read .*each client sends what it reads to its (own )?model provider')
        for command in commands:
            self.assertTrue(f'{command} '.startswith(f'{program} '), command)
            self.assertNotRegex(command, r'[~$`"|&;<>\\]')
            _build_parser().parse_args(shlex.split(command)[1:])

        def written(start, **replaced):
            command = next(c for c in commands if c.startswith(f'{program} {start}'))
            for old, new in {program: str(CLI), **replaced}.items():
                command = command.replace(old, new)
            return command

        def run(session, command):
            done = subprocess.run(command, shell=True, cwd=self.repo, env={**self.env, **session},
                                  capture_output=True, text=True, timeout=15)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return done.stdout

        lead, peer = {'CLAUDE_CODE_SESSION_ID': 'lead'}, {'CODEX_THREAD_ID': 'peer'}
        peer_wait, lead_wait = [c for c in commands if ' wait ' in c]
        waiting = [subprocess.Popen(shlex.split(peer_wait.replace(program, str(CLI))), cwd=self.repo,
                                    env={**self.env, **peer}, stdout=subprocess.PIPE, text=True)]
        try:
            status = ''
            deadline = time.monotonic() + 5
            while 'codex:peer' not in status and time.monotonic() < deadline:
                status = run(lead, commands[0].replace(program, str(CLI)))
            self.assertIn('Sessions waiting for a message: codex:peer', status)
            asked = run(lead, written('question', SESSION_ID='peer')).split()[1]
            self.assertEqual(waiting[0].communicate(timeout=5)[0].split()[1], asked)
            run(peer, written('reply', **{'bd-0123456789ab': asked}))
            self.assertIn(f'-> {asked} ', run(lead, lead_wait.replace(program, str(CLI))))
            waiting.append(subprocess.Popen(waiting[0].args, cwd=self.repo, env={**self.env, **peer},
                                            stdout=subprocess.PIPE, text=True))
            run(lead, written('post', SESSION_ID='peer'))
            self.assertIn('The work is over.', waiting[1].communicate(timeout=5)[0])
        finally:
            for process in waiting:
                if process.poll() is None:
                    process.kill()
                    process.wait()

    def test_lead_reply_cursor_handles_early_and_unrelated_answers(self):
        proj = str(self.repo.resolve())
        env = dict(self.env, CODEX_HOME=str(self.home / 'codex'),
                   PA2S_SUPERVISION_RUNTIME=str(self.home / 'no-runtime'))
        with BoardStore(self.board_home) as store:
            unrelated = store.question(proj, 'codex', 'lead', 'Older question', target_runtime='claude',
                                       target_session_id='unrelated', deliver='none')
        feed = json.loads(self.run_cli(['--json', 'feed', '--limit', '1'], env=env).stdout)['result']
        cursor = feed[0]['sequence']
        with BoardStore(self.board_home) as store:
            first = store.question(proj, 'codex', 'lead', 'First', target_runtime='claude',
                                   target_session_id='peer-one', deliver='none')
            early = store.reply('claude', 'peer-one', first['id'], 'First answer', deliver='none')
            noise = store.reply('claude', 'unrelated', unrelated['id'], 'Older answer', deliver='none')
            second = store.question(proj, 'codex', 'lead', 'Second', target_runtime='agy',
                                    target_session_id='peer-two', deliver='none')
        self.assertLess(early['sequence'], second['sequence'])
        expected = {first['id'], second['id']}
        answers = {}
        deadline = time.monotonic() + 8

        def wait_reply(since):
            remaining = deadline - time.monotonic()
            self.assertGreater(remaining, 0)
            run = self.run_cli(['--runtime', 'codex', '--session-id', 'lead', '--json', 'wait', '--for-me',
                                '--kind', 'reply', '--since', str(since), '--timeout', str(remaining), '--progress'],
                               env=env)
            self.assertIn(f'after #{since}', run.stderr)
            result = json.loads(run.stdout)['result']
            self.assertFalse(result['timed_out'])
            for entry in result['entries']:
                if entry['ref_id'] in expected:
                    self.assertNotIn(entry['ref_id'], answers)
                    answers[entry['ref_id']] = entry['id']
            return result

        initial = wait_reply(cursor)
        self.assertEqual([entry['id'] for entry in initial['entries']], [early['id'], noise['id']])
        self.assertEqual(answers, {first['id']: early['id']})
        with BoardStore(self.board_home) as store:
            later = store.reply('agy', 'peer-two', second['id'], 'Second answer', deliver='none')
        final = wait_reply(initial['last_sequence'])
        self.assertEqual([item['id'] for item in final['entries']], [later['id']])
        self.assertEqual(answers, {first['id']: early['id'], second['id']: later['id']})
        with RouterStore(self.board_home, read_only=True) as rs:
            for answer in (early, noise, later):
                self.assertEqual(rs.get_delivery_for(answer['id'], 'codex', 'lead')['state'], 'delivered')

    def test_wait_stdout_failure_and_recovery(self):
        proj = str(self.repo.resolve())
        target = 'stdout-fixture'
        env = dict(self.env, CODEX_HOME=str(self.home / 'codex'),
                   PA2S_SUPERVISION_RUNTIME=str(self.home / 'no-runtime'))
        args = ['--runtime', 'codex', '--session-id', target, '--json',
                'wait', '--for-me', '--since', '0', '--timeout', '0.5']
        command = [sys.executable, str(CLI), *args]
        with BoardStore(self.board_home, read_only=False) as store:
            entry = store.post(proj, 'claude', 'sender', 'Retry zero-byte output',
                               target_runtime='codex', target_session_id=target)
            passive = store.post(proj, 'claude', 'sender', 'Manual-only retry',
                                 target_runtime='codex', target_session_id=target, deliver='none')
        # /dev/full reproduces the reported Linux failure. A closed pipe
        # supplies the same zero-byte write failure on macOS.
        if Path('/dev/full').exists():
            sink = os.open('/dev/full', os.O_WRONLY)
        else:
            reader, sink = os.pipe()
            os.close(reader)
        try:
            failed = subprocess.run(command, cwd=self.repo, env=env, stdout=sink,
                                    stderr=subprocess.PIPE, text=True, timeout=5)
        finally:
            os.close(sink)
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertIn('before writing any bytes', failed.stderr)
        with RouterStore(self.board_home, read_only=True) as rs:
            for item in (entry, passive):
                receipt = rs.entry_deliveries(item['id'])[0]
                self.assertEqual(receipt['state'], 'pending_relay')
                self.assertIsNone(receipt['claim_pid'])
                self.assertIsNone(receipt['submission_id'])
        # The next ordinary invocation, rather than a special recovery API,
        # successfully returns both messages and commits their receipts.
        result = json.loads(self.run_cli(args, env=env).stdout)['result']
        self.assertEqual([item['id'] for item in result['entries']], [entry['id'], passive['id']])
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertTrue(all(rs.entry_deliveries(item['id'])[0]['state'] == 'delivered'
                                for item in (entry, passive)))
        # Close a real pipe after observing bytes of an oversized result.
        with BoardStore(self.board_home, read_only=False) as store:
            partial = store.post(proj, 'claude', 'sender', 'p' * (1024 * 1024),
                                 target_runtime='codex', target_session_id=target)
        proc = subprocess.Popen(command, cwd=self.repo, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        try:
            self.assertTrue(proc.stdout.read(1))
            proc.stdout.close()
            self.assertEqual(proc.wait(timeout=5), 1)
            self.assertIn(b'partial wait output', proc.stderr.read())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        with RouterStore(self.board_home, read_only=True) as rs:
            receipt = rs.entry_deliveries(partial['id'])[0]
            self.assertEqual(receipt['state'], 'unresolved')
            self.assertTrue(receipt['submission_id'])
        transport = _ControlledTransport(target)
        run_router_once(self.board_home, env=env, transport_for=lambda _: transport)
        self.assertEqual(transport.sent, [])
        self.assertTrue(json.loads(self.run_cli(args, env=env).stdout)['result']['timed_out'])
        with BoardStore(self.board_home, read_only=True) as store:
            self.assertEqual(store.entry_by_id(partial['id'])['body'], partial['body'])

        # Kill a waiter during actual output, without giving its Python
        # exception handler a chance to release ownership.
        with BoardStore(self.board_home, read_only=False) as store:
            interrupted = store.post(proj, 'claude', 'sender', 'i' * (1024 * 1024),
                                     target_runtime='codex', target_session_id=target)
        proc = subprocess.Popen(command, cwd=self.repo, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        try:
            self.assertTrue(proc.stdout.read(1))
            with RouterStore(self.board_home, read_only=True) as rs:
                claimed = rs.entry_deliveries(interrupted['id'])[0]
                self.assertEqual(claimed['state'], 'claimed')
                self.assertTrue(claimed['submission_id'])
            proc.kill()
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        # With no router daemon, a new wait recovers the abandoned output
        # claim and refuses to repeat an already potentially visible result.
        self.assertTrue(json.loads(self.run_cli(args, env=env).stdout)['result']['timed_out'])
        with RouterStore(self.board_home, read_only=True) as rs:
            recovered = rs.entry_deliveries(interrupted['id'])[0]
            self.assertEqual(recovered['state'], 'unresolved')
            self.assertEqual(recovered['submission_id'], claimed['submission_id'])
        run_router_once(self.board_home, env=env, transport_for=lambda _: transport)
        self.assertEqual(transport.sent, [])

    @unittest.skipUnless(sys.platform == 'linux', 'requires Linux unreaped process identity')
    def test_zombie_submission_owner_recovered_before_reap(self):
        proj = str(self.repo.resolve())
        with BoardStore(self.board_home, read_only=False) as store:
            entry = store.post(proj, 'claude', 'sender', 'Zombie claim',
                               target_runtime='codex', target_session_id='zombie-root')
        code = '''
import os, sys
from shared.board.store import BoardStore
from shared.board.router_store import RouterStore
home, entry_id = sys.argv[1:]
with BoardStore(home, read_only=True) as store:
    entry = store.entry_by_id(entry_id)
with RouterStore(home) as rs:
    rs.claim_for_push(entry, 'codex', 'zombie-root', via='inline')
os._exit(73)
'''
        proc = subprocess.Popen([sys.executable, '-B', '-c', code, str(self.board_home), entry['id']],
                                cwd=ROOT, env=self.env)
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                raw = Path(f'/proc/{proc.pid}/stat').read_text()
                if raw[raw.rfind(')') + 1:].split()[0] == 'Z':
                    break
                time.sleep(0.01)
            else:
                self.fail('child did not exit and become a zombie')
            os.kill(proc.pid, 0)
            self.assertIsNone(proc_start_id(proc.pid))
            transport = _ControlledTransport('zombie-root')
            summary = run_router_once(self.board_home, env=self.env, transport_for=lambda _: transport)
            self.assertEqual([row['state'] for row in summary['recovered']], ['pending_relay'])
            self.assertEqual(len(transport.sent), 1)
        finally:
            try:
                self.assertEqual(proc.wait(timeout=5), 73)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise

    def test_dead_submission_owner_recovery_and_live_claim_protection(self):
        proj = str(self.repo.resolve())
        with BoardStore(self.board_home, read_only=False) as store:
            before = store.post(proj, 'claude', 'sender', 'Proven unsent',
                                target_runtime='codex', target_session_id='first')
            during = store.post(proj, 'claude', 'sender', 'Possible native submission',
                                target_runtime='codex', target_session_id='second')
        # Real child process exits inside send after its database reservation.
        code = '''
import os, sys
from shared.board.store import BoardStore
from shared.board.router_store import RouterStore
from shared.board.router import deliver_entry_inline
home, before_id, during_id = sys.argv[1:]
with BoardStore(home, read_only=True) as store:
    before = store.entry_by_id(before_id)
    during = store.entry_by_id(during_id)
with RouterStore(home) as rs:
    rs.claim_for_push(before, 'codex', 'first', via='inline')
class Interrupted:
    def send(self, *args, **kwargs):
        os._exit(73)
deliver_entry_inline(home, during, transport_for=lambda _: Interrupted())
'''
        run = subprocess.run([sys.executable, '-B', '-c', code, str(self.board_home), before['id'], during['id']],
                             cwd=ROOT, env=self.env, timeout=10)
        self.assertEqual(run.returncode, 73)
        with RouterStore(self.board_home, read_only=True) as rs:
            row_before = rs.get_delivery_for(before['id'], 'codex', 'first')
            row_during = rs.get_delivery_for(during['id'], 'codex', 'second')
            self.assertEqual(row_before['state'], 'claimed')
            self.assertIsNone(row_before['submission_id'])
            self.assertEqual(row_during['state'], 'claimed')
            self.assertTrue(row_during['submission_id'])
        # A living claim must not be stolen by another router pass.
        with BoardStore(self.board_home, read_only=False) as store:
            live = store.post(proj, 'claude', 'sender', 'Living claim',
                              target_runtime='codex', target_session_id='third')
        with RouterStore(self.board_home, read_only=False) as rs:
            rs.claim_for_push(live, 'codex', 'third', via='inline')
        transport = _ControlledTransport()
        summary = run_router_once(self.board_home, env=self.env, transport_for=lambda _: transport)
        self.assertEqual({row['state'] for row in summary['recovered']}, {'pending_relay', 'uncertain'})
        self.assertEqual(transport.reconciled, [('second', row_during['submission_id'])])
        self.assertEqual([sid for sid, _, _ in transport.sent], ['first'])
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual(rs.get_delivery_for(before['id'], 'codex', 'first')['state'], 'delivered')
            self.assertEqual(rs.get_delivery_for(during['id'], 'codex', 'second')['state'], 'delivered')
            self.assertEqual(rs.get_delivery_for(live['id'], 'codex', 'third')['state'], 'claimed')
        # A daemon can survive a batch exception. Its own proven-unsent
        # claim must become retryable without waiting for daemon death.
        with BoardStore(self.board_home, read_only=False) as store:
            interrupted = store.post(proj, 'claude', 'sender', 'Interrupted invocation',
                                     target_runtime='codex', target_session_id='fourth')
        with patch('shared.board.router._evaluate_guardrails', side_effect=RuntimeError('test interruption')):
            with self.assertRaisesRegex(RuntimeError, 'test interruption'):
                deliver_entry_inline(self.board_home, interrupted, env=self.env, transport_for=lambda _: transport)
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual(rs.entry_deliveries(interrupted['id'])[0]['state'], 'pending_relay')
            self.assertEqual(rs.entry_deliveries(live['id'])[0]['state'], 'claimed')
        run_router_once(self.board_home, env=self.env, transport_for=lambda _: transport)
        self.assertEqual([sid for sid, _, _ in transport.sent], ['first', 'fourth'])

    def test_every_store_check_skips_only_a_sidecar_that_another_process_deleted(self):
        """A file that is deleted during lstat has zero links. That is no hard link, but a required file must exist."""
        from shared.supervision import control
        from shared.supervision.ledger import Ledger
        from shared.supervision.store import Store
        lstat = Path.lstat

        def deleted(leaf, *args, **kwargs):
            info = tuple(lstat(leaf, *args, **kwargs))
            return os.stat_result(info[:3] + (0,) + info[4:])

        sidecar, linked = self.repo / 'x.sqlite3-shm', self.repo / 'linked'
        for check in (BoardStore._private, RouterStore._private, Ledger._private, Store._private,
                      control._private_board_path, dash_data._check_private_file):
            with self.subTest(check=f'{check.__module__}.{check.__qualname__}'):
                check(sidecar, missing_ok=True)
                with self.assertRaises((OSError, RuntimeError, ValueError)):
                    check(sidecar)
                sidecar.touch(mode=0o600)
                with patch.object(Path, 'lstat', deleted):
                    check(sidecar, missing_ok=True)
                    with self.assertRaises((OSError, RuntimeError, ValueError)):
                        check(sidecar)
                os.link(sidecar, linked)
                with self.assertRaisesRegex(Exception, 'hard-linked'):
                    check(sidecar, missing_ok=True)
                linked.unlink()
                sidecar.chmod(0o644)
                with patch.object(Path, 'lstat', deleted), self.assertRaisesRegex(Exception, 'permissions'):
                    check(sidecar, missing_ok=True)
                sidecar.unlink()

    def test_open_survives_a_sidecar_deleted_during_the_check(self):
        lstat = Path.lstat

        def deleted(leaf, *args, **kwargs):
            info = lstat(leaf, *args, **kwargs)
            if leaf.name.endswith('-shm'):
                return os.stat_result(tuple(info)[:3] + (0,) + tuple(info)[4:])
            return info

        for store in (BoardStore, RouterStore):
            with self.subTest(store=store.__name__), store(self.board_home, read_only=False) as first:
                self.assertTrue(Path(f'{first.path}-shm').exists())
                with patch.object(Path, 'lstat', deleted), store(self.board_home, read_only=False):
                    pass

    def test_attempt_rate_reservation_counts_delayed_retries_and_concurrent_senders(self):
        proj = str(self.repo.resolve())
        transport = _ControlledTransport()
        with BoardStore(self.board_home, read_only=False) as store:
            delayed = [
                store.post(proj, 'claude', 'sender', f'Delayed {i}',
                           target_runtime='codex', target_session_id='delayed-target')
                for i in range(7)
            ]
            racing = [
                store.post(proj, 'claude', 'sender', f'Race {i}',
                           target_runtime='codex', target_session_id='race-target')
                for i in range(7)
            ]
        with RouterStore(self.board_home, read_only=False) as rs:
            rows = [
                rs.claim_delivery(e['id'], e['sequence'], proj, 'claude', 'sender',
                                  'codex', 'delayed-target', state='pending_relay')
                for e in delayed
            ]
            rs.conn.execute('UPDATE deliveries SET created_at=?', (time.time() - 120,))
            for entry, row in zip(delayed[:6], rows[:6]):
                result = deliver_batch(self.board_home, rs, [entry], 'codex', 'delayed-target',
                                       existing_delivery_ids={entry['id']: row['delivery_id']},
                                       env=self.env, transport_for=lambda _: transport)
                self.assertEqual(result['state'], 'delivered')
            result = deliver_batch(self.board_home, rs, [delayed[6]], 'codex', 'delayed-target',
                                   existing_delivery_ids={delayed[6]['id']: rows[6]['delivery_id']},
                                   env=self.env, transport_for=lambda _: transport)
            self.assertEqual(result['state'], 'rate_limited')
            self.assertEqual(rs.recent_push_counts(proj, 'codex', 'delayed-target'), (6, 6))
        self.assertEqual(len(transport.sent), 6)

        barrier = threading.Barrier(len(racing))
        results, errors = [], []

        def send(entry):
            try:
                barrier.wait(5)
                result = deliver_entry_inline(
                    self.board_home, entry, env=self.env, transport_for=lambda _: transport,
                )
                results.append((result['state'], result.get('last_error')))
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=send, args=(entry,)) for entry in racing]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(state for state, _ in results), ['delivered'] * 6 + ['rate_limited'], results)
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual(rs.recent_push_counts(proj, 'codex', 'race-target'), (6, 12))

        with BoardStore(self.board_home, read_only=False) as store:
            project_race = [
                store.post(proj, 'claude', 'sender', f'Project race {i}',
                           target_runtime='codex', target_session_id=f'project-target-{i}')
                for i in range(9)
            ]
        barrier = threading.Barrier(len(project_race))
        results.clear()
        threads = [threading.Thread(target=send, args=(entry,)) for entry in project_race]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(state for state, _ in results), ['delivered'] * 8 + ['rate_limited'], results)
        with RouterStore(self.board_home, read_only=True) as rs:
            self.assertEqual(rs.recent_push_counts(proj, 'codex', 'race-target'), (6, 20))

    def test_v1_router_upgrade_preserves_receipts_and_refuses_old_writer(self):
        proj = str(self.repo.resolve())
        old = _released_module('v9.27.0', 'shared/board/router_store.py')
        with old.RouterStore(self.board_home) as previous:
            claim = previous.claim_delivery('old-claim', 1, proj, 'claude', 'a', 'codex', 'b')
            delivered = previous.claim_delivery('old-delivered', 2, proj, 'claude', 'a', 'codex', 'b')
            previous.update_delivery(delivered['delivery_id'], state='delivered')
            for target in ('b', 'c'):
                previous.claim_delivery('old-ambiguous', 3, proj, 'claude', 'a', 'codex', target,
                                        state='pending_relay')
            previous.register_wait_lease('codex', 'old-waiter', proj, 0)
            previous.register_wait_lease('codex', 'old-lease-only', proj, 0)
            previous.upsert_presence('codex', 'old-waiter', proj)
            with RouterStore(self.board_home, read_only=True) as reader:
                self.assertEqual(reader.version, 1)
                self.assertEqual(reader.get_delivery_for('old-claim', 'codex', 'b')['state'], 'claimed')
            env = dict(self.env, CODEX_HOME=str(self.home / 'codex'),
                       PA2S_SUPERVISION_RUNTIME=str(self.home / 'no-runtime'))
            items = json.loads(self.run_cli(
                ['--json', 'presence', 'list', '--runtime-filter', 'codex', '--wait-kind', 'question'],
                env=env).stdout)['result']
            self.assertIsNone(next(item for item in items if item['session_id'] == 'old-waiter')['board_wait_ready'])
            self.assertIsNone(next(item for item in items if item['session_id'] == 'old-lease-only')['board_wait_ready'])
            self.assertEqual(previous.conn.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertTrue(dash_data.read_board(board_home=self.board_home, project=proj)['router_exists'])
            with self.assertRaisesRegex(BoardError, 'stop running board wait'):
                RouterStore(self.board_home)
            previous.release_wait_lease('codex', 'old-waiter')
            previous.release_wait_lease('codex', 'old-lease-only')
            with RouterStore(self.board_home) as updated:
                self.assertEqual(updated.conn.execute('PRAGMA user_version').fetchone()[0], 2)
                self.assertEqual(updated.get_delivery_for('old-claim', 'codex', 'b')['delivery_id'], claim['delivery_id'])
                self.assertEqual(updated.get_delivery_for('old-claim', 'codex', 'b')['state'], 'unresolved')
                self.assertEqual(updated.get_delivery_for('old-delivered', 'codex', 'b')['state'], 'delivered')
                self.assertEqual(len(updated.entry_deliveries('old-ambiguous')), 2)
                self.assertEqual(updated.list_due_retries(), [])
                self.assertIsNone(updated.claim_delivery('old-delivered', 2, proj, 'claude', 'a', 'codex', 'c'))
                # The old process's connection can still see the DB, but its
                # old unowned claim SQL cannot reserve a new native send.
                self.assertIsNone(previous.claim_delivery('old-process', 4, proj, 'claude', 'a', 'codex', 'b'))
            with RouterStore(self.board_home) as reopened:
                self.assertEqual(len(reopened.list_deliveries()), 4)
            with self.assertRaisesRegex(old.BoardError, 'newer router schema'):
                old.RouterStore(self.board_home)


if __name__ == '__main__':
    unittest.main()
