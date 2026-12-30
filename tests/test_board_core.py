"""Deterministic tests for Layer 1 shared local board (store and CLI)."""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shared.board.cli import _build_parser
from shared.board.router_store import RouterStore
from shared.board.store import (
    BoardError,
    BoardStore,
    active_vetoes,
    canonical_project,
    detect_actor,
    validate_session_id,
)

CLI = ROOT / 'shared/scripts/board.py'


class BoardCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='board-core-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / 'home'
        self.home.mkdir()
        self.state_parent = self.home / '.local/state/pa2s'
        self.state_parent.mkdir(parents=True)
        self.state_parent.chmod(0o755)
        self.board_home = self.state_parent / 'board'
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.email', 't@example.com'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.name', 'Test'], check=True)
        (self.repo / 'README.md').write_text('hello\n')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'README.md'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'init'], check=True)
        self.env = {
            **os.environ,
            'HOME': str(self.home),
            'XDG_STATE_HOME': str(self.home / '.local/state'),
            'PA2S_BOARD_HOME': str(self.board_home),
        }
        for key in (
            'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'PYTHONDONTWRITEBYTECODE',
            'ANTIGRAVITY_CONVERSATION_ID', 'ANTIGRAVITY_ROOT_CONVERSATION_ID',
            'PA2S_OPENCODE_SESSION_ID', 'OPENCODE_SESSION_ID',
            'MRCALL_KIT_BOARD_HOME', 'PA2S_HOME', 'MRCALL_KIT_HOME',
        ):
            self.env.pop(key, None)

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

    def test_read_only_creates_nothing_and_permissions_preserve_parent(self):
        with BoardStore(self.board_home, read_only=True) as store:
            self.assertIsNone(store.conn)
            self.assertEqual(store.feed(), [])
            self.assertFalse(store.status()['exists'])
        self.assertFalse(self.board_home.exists())
        self.assertEqual(active_vetoes(self.board_home, str(self.repo)), [])

        with BoardStore(self.board_home, read_only=False) as store:
            store.post(str(self.repo), 'agy', 'agy-sess-1', 'hello', attribution_source='self-declared')

        # board/ is 0700, board.sqlite3 is 0600, shared parent is NEVER chmodded.
        self.assertEqual(stat.S_IMODE(self.board_home.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.board_home / 'board.sqlite3').stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.state_parent.stat().st_mode), 0o755)

    def test_cli_canonical_board_home_precedes_legacy_alias(self):
        canonical = self.state_parent / 'canonical-board'
        args = ['--json', 'status']
        legacy = dict(self.env, MRCALL_KIT_BOARD_HOME=str(self.board_home))
        legacy.pop('PA2S_BOARD_HOME')
        for env, expected in (
            (legacy, self.board_home),
            ({**legacy, 'PA2S_BOARD_HOME': ''}, self.board_home),
            ({**legacy, 'PA2S_BOARD_HOME': str(canonical)}, canonical),
            ({**legacy, 'MRCALL_KIT_BOARD_HOME': '', 'PA2S_BOARD_HOME': str(canonical)}, canonical),
        ):
            status = json.loads(self.run_cli(args, env=env).stdout)['result']
            self.assertEqual(status['path'], str(expected / 'board.sqlite3'))
            self.assertFalse(expected.exists())

    def test_cli_status_json_flag_before_or_after_subcommand(self):
        expected = json.loads(self.run_cli(['--json', 'status']).stdout)
        for args in (['status', '--json'], ['--json', 'status', '--json']):
            result = self.run_cli(args)
            self.assertEqual(json.loads(result.stdout), expected)
            self.assertEqual(result.stderr, '')
        self.assertIn('Store:', self.run_cli(['status']).stdout)
        self.assertFalse(self.board_home.exists())

    def test_cli_without_a_command_shows_the_status_and_who_is_waiting(self):
        bare = self.run_cli([])
        self.assertEqual(bare.stdout, self.run_cli(['status']).stdout)
        self.assertIn('Sessions waiting for a message: none', bare.stdout)
        self.assertEqual(self.run_cli(['--json']).stdout, self.run_cli(['status', '--json']).stdout)
        self.assertFalse(self.board_home.exists())
        with RouterStore(self.board_home) as store:
            store.register_wait_lease('codex', 'peer', str(self.repo.resolve()), 0)
            store.register_wait_lease('agy', 'elsewhere', '/another/project', 0)
        self.assertIn('Sessions waiting for a message: codex:peer\n', self.run_cli([]).stdout)
        self.assertEqual([item['session_id'] for item in json.loads(self.run_cli(['--json']).stdout)['result']['waiting_sessions']],
                         ['peer'])

    @unittest.skipIf(os.geteuid() == 0, 'root can write to every folder')
    def test_cli_status_in_a_sandbox_does_not_call_a_running_wait_ended(self):
        with RouterStore(self.board_home) as store:
            # A client's sandbox hides the processes outside it, so each of them looks as if it had ended.
            store.register_wait_lease('codex', 'peer', str(self.repo.resolve()), 0, start_id='not visible from here')
        self.assertIn('Sessions waiting for a message: none\n', self.run_cli([]).stdout)
        self.board_home.chmod(0o500)
        self.addCleanup(self.board_home.chmod, 0o700)
        status = self.run_cli([]).stdout
        self.assertIn('Sessions waiting for a message: unknown', status)
        self.assertIn('Run this command again outside the sandbox', status)
        result = json.loads(self.run_cli(['--json']).stdout)['result']
        self.assertIsNone(result['waiting_sessions'])
        self.assertIn('outside the sandbox', result['waiting_sessions_unknown'])
        # Nobody waits in this other project, sandbox or not.
        other = self.run_cli(['--project', str(self.tmp)]).stdout
        self.assertIn('Sessions waiting for a message: none\n', other)

    def test_every_subcommand_accepts_json_after_it(self):
        def commands(parser):
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for name, child in action.choices.items():
                        yield name, child
                        yield from commands(child)

        found = dict(commands(_build_parser()))
        self.assertLess({'post', 'question', 'reply', 'wait', 'presence', 'router', 'run-once'}, set(found))
        self.assertEqual([name for name, parser in found.items() if '--json' not in parser._option_string_actions], [])
        env = {**self.env, 'CODEX_THREAD_ID': 'cx-1'}
        for args in (['post', '--no-push', 'Hello', '--json'], ['feed', '--json'], ['wait', '--timeout', '0', '--json']):
            self.assertTrue(json.loads(self.run_cli(args, env=env).stdout)['ok'], args)

    def test_symlink_hardlink_and_unsafe_permissions_refused(self):
        with BoardStore(self.board_home) as store:
            store.post(str(self.repo), 'muse', 'muse-1', 'init', attribution_source='self-declared')

        db = self.board_home / 'board.sqlite3'
        db.chmod(0o644)
        with self.assertRaises(BoardError):
            BoardStore(self.board_home, read_only=True)
        db.chmod(0o600)

        hardlink = self.tmp / 'hardlink.sqlite3'
        os.link(db, hardlink)
        with self.assertRaises(BoardError):
            BoardStore(self.board_home, read_only=False)
        hardlink.unlink()

        symlink_dir = self.tmp / 'sym-board'
        symlink_dir.symlink_to(self.board_home)
        with self.assertRaises(BoardError):
            BoardStore(symlink_dir, read_only=False)

    def test_actor_detection_and_session_id_validation(self):
        self.assertEqual(
            detect_actor(env={'CLAUDE_CODE_SESSION_ID': 'cc-123'}),
            ('claude', 'cc-123', 'env'),
        )
        self.assertEqual(
            detect_actor(env={'CODEX_THREAD_ID': 'cx-456'}),
            ('codex', 'cx-456', 'env'),
        )
        self.assertEqual(
            detect_actor('agy', 'agy-session_1', env={}),
            ('agy', 'agy-session_1', 'self-declared'),
        )
        with self.assertRaises(BoardError):
            detect_actor(env={'CLAUDE_CODE_SESSION_ID': 'a', 'CODEX_THREAD_ID': 'b'})
        with self.assertRaises(BoardError):
            detect_actor('muse', None, env={})
        with self.assertRaises(BoardError):
            validate_session_id('bad id with spaces')
        with self.assertRaises(BoardError):
            validate_session_id('x' * 129)
        with self.assertRaises(BoardError):
            validate_session_id('bad\nid')

    def test_cli_multi_client_claims_markers_questions_and_append_only(self):
        cc_env = {**self.env, 'CLAUDE_CODE_SESSION_ID': 'cc-root-1'}
        cx_env = {**self.env, 'CODEX_THREAD_ID': 'cx-root-1'}

        # Claude posts via env attribution
        r1 = self.run_cli(['--json', 'post', '--scope', 'api', 'Starting API work'], env=cc_env)
        e1 = json.loads(r1.stdout)['result']
        self.assertEqual((e1['runtime'], e1['session_id'], e1['attribution_source']), ('claude', 'cc-root-1', 'env'))

        # Codex claims scope via env attribution
        r2 = self.run_cli(['--json', 'claim', 'shared/auth.py', '--reason', 'Editing auth'], env=cx_env)
        self.assertEqual(json.loads(r2.stdout)['result']['kind'], 'claim')

        # agy self-declared conflict refuses without --force
        bad = self.run_cli(
            ['--json', '--runtime', 'agy', '--session-id', 'agy-tui-9', 'claim', 'shared/auth.py'],
            ok=False,
        )
        self.assertIn('already claimed', json.loads(bad.stdout)['error'])

        # --force without --reason refuses
        bad2 = self.run_cli(
            ['--json', '--runtime', 'agy', '--session-id', 'agy-tui-9', 'claim', 'shared/auth.py', '--force'],
            ok=False,
        )
        self.assertIn('--reason', json.loads(bad2.stdout)['error'])

        # --force with --reason succeeds
        forced = self.run_cli(
            ['--json', '--runtime', 'agy', '--session-id', 'agy-tui-9',
             'claim', 'shared/auth.py', '--force', '--reason', 'Codex handed off'],
        )
        self.assertTrue(json.loads(forced.stdout)['result']['metadata']['forced'])

        # Release by owner
        self.run_cli(['--runtime', 'agy', '--session-id', 'agy-tui-9', 'release', 'shared/auth.py', '--reason', 'Done'])

        # Muse raises HOLD, OpenCode raises VETO, Claude lifts VETO
        h = json.loads(
            self.run_cli(['--json', '--runtime', 'muse', '--session-id', 'muse-1', 'hold', '--scope', 'deploy', 'Wait']).stdout
        )['result']
        v = json.loads(
            self.run_cli(['--json', '--runtime', 'opencode', '--session-id', 'oc-1', 'veto', '--scope', 'auth', 'Broken check']).stdout
        )['result']

        self.assertEqual(len(active_vetoes(self.board_home, str(self.repo))), 1)
        self.run_cli(['--json', 'lift', v['id'], 'Check fixed'], env=cc_env)
        self.assertEqual(len(active_vetoes(self.board_home, str(self.repo))), 0)
        # Double lift fails
        self.run_cli(['--json', 'lift', v['id'], 'Again'], env=cc_env, ok=False)
        # --reason flag form also works on lift
        v2 = json.loads(
            self.run_cli(['--json', '--runtime', 'opencode', '--session-id', 'oc-1', 'veto', 'Second veto']).stdout
        )['result']
        self.run_cli(['--json', 'lift', v2['id'], '--reason', 'Fixed again'], env=cc_env)
        self.assertEqual(len(active_vetoes(self.board_home, str(self.repo))), 0)

        # Handoff & Q&A
        self.run_cli([
            '--runtime', 'agy', '--session-id', 'agy-tui-9',
            'handoff', 'Ready for Codex review', '--to-runtime', 'codex', '--recall-ref', 'op-abcdef1234',
        ])
        q = json.loads(
            self.run_cli(['--json', '--runtime', 'codex', '--session-id', 'cx-root-1', 'question', 'Ship v1?']).stdout
        )['result']
        self.run_cli(['--runtime', 'operator', '--session-id', 'terminal', 'reply', q['id'], 'Yes, ship it'])

        st = json.loads(self.run_cli(['--json', 'status']).stdout)['result']
        self.assertEqual(len(st['active_holds']), 1)
        self.assertEqual(st['active_holds'][0]['id'], h['id'])
        self.assertEqual(len(st['active_vetoes']), 0)
        self.assertEqual(len(st['open_questions']), 0)
        self.assertEqual(len(st['active_claims']), 0)

        # Append-only SQLite triggers block UPDATE and DELETE
        with sqlite3.connect(self.board_home / 'board.sqlite3') as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE entries SET body='tampered'")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute('DELETE FROM entries')

    def test_linked_worktree_and_concurrent_writers(self):
        wt = self.tmp / 'wt'
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-q', '-b', 'wt-branch', str(wt)], check=True)
        self.assertEqual(canonical_project(cwd=wt), str(self.repo.resolve()))

        def post_one(idx):
            return subprocess.run(
                [sys.executable, str(CLI), '--runtime', 'codex', '--session-id', f'cx-{idx}', 'post', f'msg {idx}'],
                cwd=wt if idx % 2 else self.repo,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=15,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(post_one, range(8)))
        for res in results:
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

        feed = json.loads(self.run_cli(['--json', 'feed', '--limit', '20']).stdout)['result']
        self.assertEqual(len(feed), 8)
        self.assertEqual({item['project_root'] for item in feed}, {str(self.repo.resolve())})
        # Ensure zero __pycache__ created inside shared/board when running board.py
        self.assertFalse((ROOT / 'shared/board/__pycache__').exists())

    def test_wal_ro_zero_side_files_uri_escape_recursive_triggers_lock_hardlink_and_global_lift(self):
        # 1. Special URI characters (# ? %) in board_home + zero -wal/-shm creation on closed WAL DB
        special_home = self.tmp / 'board#1?q%20'
        with BoardStore(special_home) as store:
            v = store.veto(str(self.repo.resolve()), 'claude', 'cc-1', 'Wait for check')
            q = store.question(str(self.repo.resolve()), 'codex', 'cx-1', 'Proceed?')
        # After closing the writer, WAL/SHM are checkpointed/removed; reading must not recreate them
        for suffix in ('-wal', '-shm'):
            self.assertFalse((special_home / f'board.sqlite3{suffix}').exists())
        with BoardStore(special_home, read_only=True) as ro_store:
            st = ro_store.status(project=str(self.repo.resolve()))
            self.assertEqual(len(st['active_vetoes']), 1)
            self.assertEqual(st['active_vetoes'][0]['id'], v['id'])
        self.assertEqual(len(active_vetoes(special_home, str(self.repo.resolve()))), 1)
        for suffix in ('-wal', '-shm'):
            self.assertFalse((special_home / f'board.sqlite3{suffix}').exists())

        # 2. PRAGMA recursive_triggers=ON blocks INSERT OR REPLACE on BoardStore write connection
        with BoardStore(special_home) as store:
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'append-only'):
                store.conn.execute(
                    'INSERT OR REPLACE INTO entries(id, project_root, runtime, session_id, '
                    'attribution_source, kind, scope_key, ref_id, body, metadata_json, created_at) '
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (v['id'], str(self.repo.resolve()), 'claude', 'cc-1', 'env', 'message', None, None, 'tampered', '{}', 1.0),
                )

        # 3. Hard-linked .lock file is refused without altering original permissions
        lock_home = self.tmp / 'board-lock-hl'
        lock_home.mkdir(mode=0o700)
        victim = self.tmp / 'victim.txt'
        victim.write_text('keep\n')
        victim.chmod(0o644)
        os.link(victim, lock_home / '.lock')
        with self.assertRaisesRegex(BoardError, 'unsafe ownership, type, permissions or hard-link'):
            BoardStore(lock_home)
        self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o644)

        # 4. Global lift & reply work outside any Git repo, and refuse mismatched --project
        non_git = self.tmp / 'non-git'
        non_git.mkdir()
        other_repo = self.tmp / 'other-repo'
        other_repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(other_repo)], check=True)
        special_env = {**self.env, 'PA2S_BOARD_HOME': str(special_home)}
        # Mismatched --project is refused
        bad_lift = subprocess.run(
            [sys.executable, str(CLI), '--json', '--project', str(other_repo), '--runtime', 'codex', '--session-id', 'cx-1', 'lift', v['id'], 'Wrong project'],
            cwd=non_git, env=special_env, capture_output=True, text=True,
        )
        self.assertNotEqual(bad_lift.returncode, 0)
        # Global lift & reply outside Git repo succeed
        ok_lift = subprocess.run(
            [sys.executable, str(CLI), '--json', '--runtime', 'codex', '--session-id', 'cx-1', 'lift', v['id'], 'Outside repo'],
            cwd=non_git, env=special_env, capture_output=True, text=True,
        )
        self.assertEqual(ok_lift.returncode, 0, ok_lift.stdout + ok_lift.stderr)
        ok_reply = subprocess.run(
            [sys.executable, str(CLI), '--json', '--runtime', 'codex', '--session-id', 'cx-1', 'reply', q['id'], 'Yes outside repo'],
            cwd=non_git, env=special_env, capture_output=True, text=True,
        )
        self.assertEqual(ok_reply.returncode, 0, ok_reply.stdout + ok_reply.stderr)


if __name__ == '__main__':
    unittest.main()
