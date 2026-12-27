"""Deterministic M1 tests for board v1 routing metadata, router_store, OS cursor watcher and `board wait`."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shared.board.router_store import (
    ROUTER_SCHEMA_VERSION,
    RouterStore,
    is_same_process,
    proc_start_id,
    redact_endpoint,
)
from shared.board.store import (
    BOARD_SCHEMA_VERSION,
    BoardError,
    BoardStore,
    active_vetoes,
    default_board_home,
    default_kit_home,
    detect_actor,
)
from shared.board.watch import BoardCursorWatcher, wait_for_entries
from shared.dashboard import data as dash_data

CLI = ROOT / 'shared/scripts/board.py'


def _clean_env(base_env, **overrides):
    env = dict(base_env)
    for key in (
        'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID',
        'ANTIGRAVITY_CONVERSATION_ID', 'ANTIGRAVITY_ROOT_CONVERSATION_ID',
        'ANTIGRAVITY_LS_ADDRESS', 'ANTIGRAVITY_CSRF_TOKEN',
        'PA2S_OPENCODE_SESSION_ID', 'OPENCODE_SESSION_ID',
        'PA2S_BOARD_HOME', 'MRCALL_KIT_BOARD_HOME',
        'PA2S_HOME', 'MRCALL_KIT_HOME',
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
        self.assertFalse((ROOT / 'shared/board/__pycache__').exists())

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


if __name__ == '__main__':
    unittest.main()
