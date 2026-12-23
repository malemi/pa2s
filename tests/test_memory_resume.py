"""M4 ("First deliverable: continuity into a new session"), shipped ahead of the automatic
continuity text: `/ai-new`/`$ai-new` writes a checkpoint on request; `recall resume [NAME]` (and
the matching `/ai-resume`/`$ai-resume`) finds another session's own hand-off with no session id.
This file covers the session-naming reader path, `store`'s own name/resume accessors, the
`recall resume` CLI, and `register.py`'s read-only Codex hook-trust reading.

Fixtures below are invented (text, identifiers, paths); none come from a real session.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'shared'))

from memory import checkpoint, claude_reader, importer, paths, register, store  # noqa: E402
import session_scan  # noqa: E402

CLI = ROOT / 'shared/scripts/session_recall.py'


def _block(goal='fixture goal', constraints='fixture constraint', decided='fixture decision',
          rejected='fixture rejection', state='fixture state', next_='fixture next', ask='fixture ask'):
    return (
        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
        f'- Goal: {goal}\n- Constraints: {constraints}\n- Decided: {decided}\n'
        f'- Rejected: {rejected}\n- State: {state}\n- Next: {next_}\n- Ask: {ask}\n'
        '===MRCALL-CHECKPOINT-END==='
    )


class ClaudeSessionRunningTests(unittest.TestCase):
    """M4 (`recall resume`, milestone review 1 finding 1's own "prefer a session known to have
    stopped" decision): `claude_reader.session_running` reads the client's own per-process
    `$CLAUDE_CONFIG_DIR/sessions/<pid>.json` file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.claude_home = Path(self.tmp.name) / 'claude-home'
        (self.claude_home / 'sessions').mkdir(parents=True)
        self.env = {'CLAUDE_CONFIG_DIR': str(self.claude_home)}

    def _write_pid_file(self, pid, session_id, name='proc', proc_start=None):
        data = {'pid': pid, 'sessionId': session_id}
        if proc_start is not None:
            data['procStart'] = proc_start
        (self.claude_home / 'sessions' / f'{name}.json').write_text(
            json.dumps(data), encoding='utf-8')

    def test_no_matching_file_is_not_confirmed_running(self):
        self.assertFalse(claude_reader.session_running('no-such-session', env=self.env))

    def test_a_dead_pid_is_not_confirmed_running(self):
        # A pid vanishingly unlikely to exist on this machine right now.
        self._write_pid_file(999999, 'sess-dead')
        self.assertFalse(claude_reader.session_running('sess-dead', env=self.env))

    def test_a_live_pid_is_confirmed_running(self):
        self._write_pid_file(os.getpid(), 'sess-live')
        self.assertTrue(claude_reader.session_running('sess-live', env=self.env))

    def test_an_unreadable_sessions_directory_is_not_confirmed_running(self):
        env = {'CLAUDE_CONFIG_DIR': str(Path(self.tmp.name) / 'no-such-home')}
        self.assertFalse(claude_reader.session_running('anything', env=env))

    def test_a_live_pid_with_the_matching_proc_start_is_confirmed_running(self):
        real_start = claude_reader._proc_start_ticks(os.getpid())
        self.assertIsNotNone(real_start, 'this process must have a readable /proc/<pid>/stat')
        self._write_pid_file(os.getpid(), 'sess-matching-start', proc_start=real_start)
        self.assertTrue(claude_reader.session_running('sess-matching-start', env=self.env))

    def test_a_live_pid_with_a_mismatched_proc_start_is_a_reused_pid_not_this_session(self):
        # Milestone review 2, finding 2: the pid is alive (this very process), but the
        # recorded start time does not match -- the file names an EARLIER process the kernel
        # has since reused this exact pid for, never this session.
        real_start = claude_reader._proc_start_ticks(os.getpid())
        self.assertIsNotNone(real_start)
        self._write_pid_file(os.getpid(), 'sess-reused-pid', proc_start=real_start + 1)
        self.assertFalse(claude_reader.session_running('sess-reused-pid', env=self.env))

    def test_a_missing_proc_start_falls_back_to_liveness_alone(self):
        # No procStart in the file at all (an older per-pid file shape, or one this reader
        # cannot otherwise verify) -- the start-time check must not turn a genuinely live pid
        # into "not confirmed running" just because it cannot compare.
        self._write_pid_file(os.getpid(), 'sess-no-proc-start')
        self.assertTrue(claude_reader.session_running('sess-no-proc-start', env=self.env))


class PidAliveHandlerOrderTests(unittest.TestCase):
    """Milestone review 2, finding 2's second defect: `PermissionError` is a subclass of
    `OSError`, so a handler for the broader `OSError` listed FIRST would silently catch a
    `PermissionError` too, reporting a live pid owned by another user as dead -- the exact
    opposite of `_pid_alive`'s own documented contract."""

    def test_permission_error_is_alive_not_dead(self):
        import unittest.mock as mock
        with mock.patch('os.kill', side_effect=PermissionError('fixture: owned by another user')):
            self.assertTrue(claude_reader._pid_alive(1))

    def test_process_lookup_error_is_dead(self):
        import unittest.mock as mock
        with mock.patch('os.kill', side_effect=ProcessLookupError('fixture: no such pid')):
            self.assertFalse(claude_reader._pid_alive(999999))

    def test_a_real_live_pid_is_alive(self):
        self.assertTrue(claude_reader._pid_alive(os.getpid()))

    def test_a_real_dead_pid_is_not_alive(self):
        self.assertFalse(claude_reader._pid_alive(999999))


class SessionScanCustomTitleTests(unittest.TestCase):
    """`session_scan.scan_claude_session`'s own `custom_title` state, and
    `claude_reader.session_name` reading it back -- the reader side of `recall resume NAME`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fixture-named.jsonl'

    def write(self, records):
        with open(self.path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def test_custom_title_record_is_captured(self):
        self.write([
            {'type': 'custom-title', 'customTitle': 'FIXTURE-RENAMED-SESSION', 'sessionId': 'sx'},
            {'type': 'user', 'uuid': 'u1', 'sessionId': 'sx', 'timestamp': '2026-01-01T00:00:00Z',
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'hello'}},
        ])
        _state, _ended, _messages = session_scan.scan_claude_session(self.path, None, memory=True)
        cursor = session_scan.scan_claude_session(self.path, None, memory=True)[0]
        self.assertEqual(cursor['custom_title'], 'FIXTURE-RENAMED-SESSION')
        self.assertEqual(claude_reader.session_name(cursor), 'FIXTURE-RENAMED-SESSION')

    def test_no_rename_leaves_the_name_none(self):
        self.write([
            {'type': 'user', 'uuid': 'u1', 'sessionId': 'sx', 'timestamp': '2026-01-01T00:00:00Z',
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'hello'}},
        ])
        cursor = session_scan.scan_claude_session(self.path, None, memory=True)[0]
        self.assertIsNone(cursor.get('custom_title'))
        self.assertIsNone(claude_reader.session_name(cursor))

    def test_a_later_rename_wins_over_an_earlier_one(self):
        self.write([
            {'type': 'custom-title', 'customTitle': 'FIRST-NAME', 'sessionId': 'sx'},
            {'type': 'custom-title', 'customTitle': 'SECOND-NAME', 'sessionId': 'sx'},
        ])
        cursor = session_scan.scan_claude_session(self.path, None, memory=True)[0]
        self.assertEqual(cursor['custom_title'], 'SECOND-NAME')

    def test_session_name_on_a_non_dict_cursor_is_none(self):
        self.assertIsNone(claude_reader.session_name(None))
        self.assertIsNone(claude_reader.session_name('not-a-dict'))


class ImporterRecordsSessionNameTests(unittest.TestCase):
    """End to end through the real importer: a renamed Claude Code session's own `custom-title`
    reaches `sessions.name`, and `store.find_session_by_name` finds it back."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fixture-named').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fixture-named/fixture-named-0001.jsonl'

    def write_session(self, records):
        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def test_renamed_session_is_findable_by_name(self):
        cwd = str(self.repo)
        self.write_session([
            {'type': 'custom-title', 'customTitle': 'FIXTURE-PROJECT-PLAN', 'sessionId': 'fixture-named-0001'},
            {'type': 'agent-name', 'agentName': 'FIXTURE-PROJECT-PLAN', 'sessionId': 'fixture-named-0001'},
            {'type': 'user', 'uuid': 'op-named-1', 'sessionId': 'fixture-named-0001',
             'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FIXTURE-NAMED-REQUEST please proceed'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            row = store.find_session_by_name(conn, 'FIXTURE-PROJECT-PLAN')
            self.assertIsNotNone(row)
            self.assertEqual((row['client'], row['session_id']), ('claude', 'fixture-named-0001'))
        finally:
            conn.close()

    def test_an_unknown_name_finds_nothing(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertIsNone(store.find_session_by_name(conn, 'NO-SUCH-FIXTURE-NAME'))
        finally:
            conn.close()

    def test_rename_survives_a_rebuild(self):
        cwd = str(self.repo)
        self.write_session([
            {'type': 'custom-title', 'customTitle': 'FIXTURE-REBUILD-NAME', 'sessionId': 'fixture-named-0001'},
            {'type': 'user', 'uuid': 'op-named-2', 'sessionId': 'fixture-named-0001',
             'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'FIXTURE-REBUILD-REQUEST'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        try:
            row = store.find_session_by_name(conn, 'FIXTURE-REBUILD-NAME')
            self.assertIsNotNone(row)
        finally:
            conn.close()


class RecentOtherSessionsTests(unittest.TestCase):
    """Milestone review 1, finding 1: `store.recent_other_sessions` replaces the earlier
    `sessions_with_checkpoint_rows`, which only ever considered a session holding a checkpoint
    row -- skipping a genuinely more recent session that simply never ran `/ai-new` and
    resuming an older, stale one instead. This one returns every OTHER session, checkpoint or
    not; `cmd_resume` decides what to show once it has picked one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}
        self.conn = store.open_project_db(self.root, self.env)
        self.addCleanup(self.conn.close)

    def test_newest_first_and_exclusion(self):
        store.upsert_session(self.conn, 'claude', 'older', None, None, None, 1.0, 1.0)
        store.upsert_session(self.conn, 'claude', 'newer', None, None, None, 2.0, 2.0)
        store.upsert_session(self.conn, 'codex', 'excluded-me', None, None, None, 3.0, 3.0)
        self.conn.commit()
        result = store.recent_other_sessions(self.conn, {('codex', 'excluded-me')})
        self.assertEqual([(row['client'], row['session_id']) for row in result],
                         [('claude', 'newer'), ('claude', 'older')])

    def test_a_session_with_no_checkpoint_row_is_still_a_candidate(self):
        store.upsert_session(self.conn, 'claude', 'no-checkpoint', None, None, None, 1.0, 1.0)
        self.conn.commit()
        result = store.recent_other_sessions(self.conn, set())
        self.assertEqual([(row['client'], row['session_id']) for row in result],
                         [('claude', 'no-checkpoint')])


class CmdResumeCLITests(unittest.TestCase):
    """`recall resume [NAME]`, end to end through the real CLI entry point -- the second of M4's
    two commands, needing no session id."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fixture-resume').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'),
                        MRCALL_KIT_HOME=str(base / 'kit-home'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'),
                        XDG_DATA_HOME=str(base / 'data'), XDG_CONFIG_HOME=str(base / 'config'),
                        XDG_STATE_HOME=str(base / 'state'))
        self.base = base

    def session_path(self, session_id):
        return self.claude_home / f'projects/-fixture-resume/{session_id}.jsonl'

    def write_session(self, session_id, records):
        with open(self.session_path(session_id), 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(CLI), *args], cwd=str(self.repo),
                              text=True, capture_output=True, env=env or self.env)

    def _session_with_checkpoint(self, session_id, day, checkpoint_body, trailing_text='after the checkpoint'):
        cwd = str(self.repo)
        self.write_session(session_id, [
            {'type': 'user', 'uuid': f'{session_id}-op-1', 'sessionId': session_id,
             'timestamp': f'{day}T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': f'FXRESUME-GOAL-{session_id} start the thing'}},
            {'type': 'assistant', 'uuid': f'{session_id}-asst-1', 'sessionId': session_id,
             'timestamp': f'{day}T00:00:01Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text',
                                      'text': 'Before the block.\n\n' + checkpoint_body + '\n\nafter'}]}},
            {'type': 'user', 'uuid': f'{session_id}-op-2', 'sessionId': session_id,
             'timestamp': f'{day}T00:00:02Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 1},
             'message': {'role': 'user', 'content': f'FXRESUME-AFTER-{session_id} {trailing_text}'}},
            {'type': 'assistant', 'uuid': f'{session_id}-asst-2', 'sessionId': session_id,
             'timestamp': f'{day}T00:00:03Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': f'FXRESUME-ANSWER-{session_id} closing answer'}]}},
        ])

    def _session_with_no_checkpoint(self, session_id, day, trailing_text='no checkpoint here'):
        cwd = str(self.repo)
        self.write_session(session_id, [
            {'type': 'user', 'uuid': f'{session_id}-op-1', 'sessionId': session_id,
             'timestamp': f'{day}T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': f'FXRESUME-PLAIN-{session_id} {trailing_text}'}},
            {'type': 'assistant', 'uuid': f'{session_id}-asst-1', 'sessionId': session_id,
             'timestamp': f'{day}T00:00:01Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': f'FXRESUME-PLAIN-ANSWER-{session_id}'}]}},
        ])

    def _codex_rollout(self, session_id):
        home = Path(self.env['CODEX_HOME'])
        directory = home / 'sessions/2026/01/01'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        path.write_text(json.dumps({
            'type': 'session_meta', 'timestamp': '2026-01-01T00:00:00Z',
            'payload': {'id': session_id, 'cwd': str(self.repo), 'originator': 'codex-tui'},
        }) + '\n')
        with (home / 'history.jsonl').open('a') as history:
            history.write(json.dumps({'session_id': session_id, 'text': '$ai-new'}) + '\n')
        self._append_codex_message(path, 1, 'user', '$ai-new')
        self._append_codex_message(path, 2, 'assistant', _block(next_='commentary next'), 'commentary')
        return path

    def _append_codex_message(self, path, second, role, text, phase=None):
        with path.open('a') as handle:
            handle.write(json.dumps({
                'type': 'response_item', 'timestamp': f'2026-01-01T00:00:{second:02}Z',
                'payload': {'type': 'message', 'role': role, 'phase': phase, 'id': f'item-{second}',
                            'content': [{'type': 'text', 'text': text}]},
            }) + '\n')

    def test_codex_commentary_survives_incremental_import_and_final_has_precedence(self):
        for suffix, final, expected in (
            ('001', 'Start a new session and use ai-resume', 'commentary next'),
            ('002', _block(next_='final next'), 'final next'),
        ):
            with self.subTest(suffix=suffix):
                sid = f'00000000-0000-4000-8000-000000000{suffix}'
                rollout = self._codex_rollout(sid)
                first = self.run_cli('resume', sid, '--json')
                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertIsNone(json.loads(first.stdout)['checkpoint'])
                self._append_codex_message(rollout, 3, 'assistant', final, 'final_answer')
                resumed = self.run_cli('resume', sid, '--json')
                self.assertEqual(resumed.returncode, 0, resumed.stderr)
                data = json.loads(resumed.stdout)
                self.assertIn(f'- Next: {expected}', data['checkpoint']['text'])
                self.assertEqual(data['closing']['answer'], final)

    def test_codex_commentary_checkpoint_can_close_on_the_next_user_message(self):
        sid = '00000000-0000-4000-8000-000000000001'
        rollout = self._codex_rollout(sid)
        self._append_codex_message(rollout, 3, 'user', 'Next prompt')
        resumed = self.run_cli('resume', sid, '--json')
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertIn('- Next: commentary next', json.loads(resumed.stdout)['checkpoint']['text'])

    def test_codex_resume_reimports_only_its_selected_legacy_rollout(self):
        old = '00000000-0000-4000-8000-000000000001'
        wanted = '00000000-0000-4000-8000-000000000002'
        for sid in (old, wanted):
            rollout = self._codex_rollout(sid)
            self._append_codex_message(rollout, 3, 'assistant', 'Use ai-resume', 'final_answer')
        imported = self.run_cli('import')
        self.assertEqual(imported.returncode, 0, imported.stderr)
        with store.open_project_db(str(self.repo), self.env) as db:
            db.execute("UPDATE checkpoints SET text='Incomplete legacy projection' WHERE client='codex'")
        with store.open_catalog_db(self.env) as catalog:
            catalog.execute("UPDATE files SET cursor=json_remove(cursor, '$.checkpoint_version') WHERE client='codex'")
        resumed = self.run_cli('resume', '--json', env=dict(self.env, CODEX_THREAD_ID=old))
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        data = json.loads(resumed.stdout)
        self.assertEqual(data['session_id'], wanted)
        self.assertIn('- Next: commentary next', data['checkpoint']['text'])
        with store.open_project_db(str(self.repo), self.env) as db:
            self.assertIsNone(checkpoint.latest_valid_checkpoint(db, 'codex', old)[2])
            self.assertIsNotNone(checkpoint.latest_valid_checkpoint(db, 'codex', wanted)[2])

    def test_no_other_session_says_so_in_one_line(self):
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('No other session', out.stdout)

    def test_finds_the_most_recent_other_session_with_a_valid_checkpoint(self):
        self._session_with_checkpoint('fxr-older', '2026-01-01', _block(next_='FXRESUME-OLDER-NEXT'))
        self._session_with_checkpoint('fxr-newer', '2026-01-02', _block(next_='FXRESUME-NEWER-NEXT'))
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-newer', out.stdout)
        self.assertIn('FXRESUME-NEWER-NEXT', out.stdout)
        self.assertIn('FXRESUME-AFTER-fxr-newer', out.stdout)
        self.assertIn('FXRESUME-ANSWER-fxr-newer', out.stdout)

    def test_excludes_the_asking_session_by_claude_session_id(self):
        self._session_with_checkpoint('fxr-older', '2026-01-01', _block(next_='FXRESUME-OLDER-NEXT'))
        self._session_with_checkpoint('fxr-newer', '2026-01-02', _block(next_='FXRESUME-NEWER-NEXT'))
        asking_env = dict(self.env, CLAUDE_CODE_SESSION_ID='fxr-newer')
        out = self.run_cli('resume', env=asking_env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-older', out.stdout)
        self.assertIn('FXRESUME-OLDER-NEXT', out.stdout)

    def test_excludes_the_asking_session_by_antigravity_conversation_id(self):
        self._session_with_checkpoint('fxr-older', '2026-01-01', _block(next_='FXRESUME-OLDER-NEXT'))
        conn = store.open_project_db(self.repo, self.env)
        try:
            store.upsert_session(conn, 'agy', 'agy-asking', str(self.repo), 'cli', 'gemini-4-neon', 2000.0, 2001.0)
            conn.execute(
                "INSERT INTO turns(client, session_id, turn_id, started_at, ended_at, final_answer, files_json, commands_json) "
                "VALUES('agy', 'agy-asking', 't0', 2000.0, 2001.0, 'FXAGY-ASKING-ANSWER', '[]', '[]')"
            )
            conn.execute(
                "INSERT INTO checkpoints(client, session_id, at, text, state, turn_id, context_tokens, missing_fields_json) "
                "VALUES('agy', 'agy-asking', 2001.0, ?, 'received', 't0', 1000, '[]')",
                (_block(next_='FXRESUME-AGY-ASKING-NEXT'),),
            )
            conn.commit()
        finally:
            conn.close()
        asking_env = dict(self.env, ANTIGRAVITY_CONVERSATION_ID='agy-asking')
        out = self.run_cli('resume', env=asking_env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-older', out.stdout)
        self.assertNotIn('FXRESUME-AGY-ASKING-NEXT', out.stdout)

    def test_a_placeholder_only_session_is_still_selected_but_shows_no_checkpoint(self):
        # Milestone review 1: a session that quotes the format leaves no CHECKPOINT, never no
        # SESSION -- it is still "the most recent other session" and must be selected, just
        # shown with its own operator messages and closing exchange instead of a hand-off.
        placeholder = ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: ...\n- Constraints: ...\n'
                       '- Decided: ...\n- Rejected: ...\n- State: ...\n- Next: ...\n- Ask: ...\n'
                       '===MRCALL-CHECKPOINT-END===')
        self._session_with_checkpoint('fxr-quoted', '2026-01-01', placeholder)
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-quoted', out.stdout)
        self.assertIn('No valid checkpoint recorded', out.stdout)
        self.assertIn('FXRESUME-AFTER-fxr-quoted', out.stdout)

    def test_a_newer_session_with_no_checkpoint_is_preferred_over_an_older_one_with_a_checkpoint(self):
        # Milestone review 1, finding 1's own reproduction: the operator worked in a session
        # without ever running /ai-new, then cleared. The newer, checkpoint-less session must
        # still be the MAIN one `/ai-resume` continues (the stale hand-off's own `Next` may
        # still appear further down, in the "other recent sessions" footer -- that is the one
        # place it belongs, never as the primary resumed content).
        self._session_with_checkpoint('fxr-stale', '2026-01-01', _block(next_='FXRESUME-STALE-NEXT'))
        self._session_with_no_checkpoint('fxr-fresh', '2026-01-09')
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-fresh', out.stdout)
        self.assertIn('No valid checkpoint recorded', out.stdout)
        self.assertIn('FXRESUME-PLAIN-fxr-fresh', out.stdout)
        primary, _, footer = out.stdout.partition('Other recent sessions')
        self.assertNotIn('FXRESUME-STALE-NEXT', primary)
        self.assertIn('FXRESUME-STALE-NEXT', footer)

    def test_a_still_running_claude_session_is_passed_over_for_a_stopped_one(self):
        # Milestone review 1, finding 1's own decision: "On Claude Code prefer a session known
        # to have stopped ... over one still running". fxr-running is the NEWEST by last_at but
        # its own per-pid file names a live pid; fxr-stopped is older but not confirmed running,
        # and must be the one selected.
        self._session_with_checkpoint('fxr-stopped', '2026-01-01', _block(next_='FXRESUME-STOPPED-NEXT'))
        self._session_with_checkpoint('fxr-running', '2026-01-09', _block(next_='FXRESUME-RUNNING-NEXT'))
        (self.claude_home / 'sessions').mkdir(parents=True, exist_ok=True)
        (self.claude_home / 'sessions' / 'proc.json').write_text(
            json.dumps({'pid': os.getpid(), 'sessionId': 'fxr-running'}), encoding='utf-8')
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-stopped', out.stdout)
        self.assertIn('FXRESUME-STOPPED-NEXT', out.stdout)

    def test_every_other_session_confirmed_running_still_picks_the_newest(self):
        # With nothing left unconfirmed, the newest running session is still picked -- the
        # preference only ever breaks a tie in favour of NOT choosing a running session when a
        # real alternative exists, never a refusal to pick anything at all.
        self._session_with_checkpoint('fxr-only-running', '2026-01-01', _block(next_='FXRESUME-ONLY-NEXT'))
        (self.claude_home / 'sessions').mkdir(parents=True, exist_ok=True)
        (self.claude_home / 'sessions' / 'proc.json').write_text(
            json.dumps({'pid': os.getpid(), 'sessionId': 'fxr-only-running'}), encoding='utf-8')
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-only-running', out.stdout)
        self.assertIn('FXRESUME-ONLY-NEXT', out.stdout)

    def test_resume_by_name(self):
        self._session_with_checkpoint('fxr-named', '2026-01-01', _block(next_='FXRESUME-NAMED-NEXT'))
        with open(self.session_path('fxr-named'), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': 'FIXTURE-CALL-IT-THIS',
                                     'sessionId': 'fxr-named'}) + '\n')
        out = self.run_cli('resume', 'FIXTURE-CALL-IT-THIS', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-named', out.stdout)
        self.assertIn('FXRESUME-NAMED-NEXT', out.stdout)

    def test_resume_by_a_multi_word_name(self):
        self._session_with_checkpoint('fxr-named3', '2026-01-01', _block(next_='FXRESUME-MULTI-NEXT'))
        with open(self.session_path('fxr-named3'), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': 'my plan',
                                     'sessionId': 'fxr-named3'}) + '\n')
        out = self.run_cli('resume', 'my', 'plan', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-named3', out.stdout)
        self.assertIn('FXRESUME-MULTI-NEXT', out.stdout)

    def test_resume_by_exact_session_id(self):
        # Task item 10: `recall resume ID` works with no operator-given name at all.
        self._session_with_checkpoint('fxr-id-exact-0001', '2026-01-01', _block(next_='FXRESUME-EXACTID-NEXT'))
        out = self.run_cli('resume', 'fxr-id-exact-0001', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-id-exact-0001', out.stdout)
        self.assertIn('FXRESUME-EXACTID-NEXT', out.stdout)

    def test_resume_by_an_unambiguous_prefix_of_at_least_8_characters(self):
        self._session_with_checkpoint('fxr-prefix-unique-0001', '2026-01-01',
                                      _block(next_='FXRESUME-PREFIX-NEXT'))
        out = self.run_cli('resume', 'fxr-pref', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-prefix-unique-0001', out.stdout)
        self.assertIn('FXRESUME-PREFIX-NEXT', out.stdout)

    def test_a_prefix_shorter_than_8_characters_is_never_matched_as_an_id(self):
        # A short token is tried as a name instead -- never a prefix match, which would be far
        # too likely to collide by accident.
        self._session_with_checkpoint('fxr-shortid-0001', '2026-01-01', _block())
        out = self.run_cli('resume', 'fxr-sho', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('No other session', out.stdout)

    def test_an_ambiguous_prefix_lists_the_candidates_and_exits_nonzero(self):
        self._session_with_checkpoint('fxr-ambig-aaaa0001', '2026-01-01', _block())
        self._session_with_checkpoint('fxr-ambig-bbbb0002', '2026-01-02', _block())
        out = self.run_cli('resume', 'fxr-ambig', env=self.env)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('fxr-ambig-aaaa0001', out.stderr)
        self.assertIn('fxr-ambig-bbbb0002', out.stderr)

    def test_a_name_longer_than_8_characters_that_matches_no_id_still_works_as_a_name(self):
        self._session_with_checkpoint('fxr-named-fallback', '2026-01-01', _block(next_='FXRESUME-FALLBACK-NEXT'))
        with open(self.session_path('fxr-named-fallback'), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': 'FIXTURE-LONG-NAME-NOT-AN-ID',
                                     'sessionId': 'fxr-named-fallback'}) + '\n')
        out = self.run_cli('resume', 'FIXTURE-LONG-NAME-NOT-AN-ID', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-named-fallback', out.stdout)
        self.assertIn('FXRESUME-FALLBACK-NEXT', out.stdout)

    def test_resume_by_id_excludes_the_asking_session(self):
        self._session_with_checkpoint('fxr-id-self-00001', '2026-01-01', _block())
        asking_env = dict(self.env, CLAUDE_CODE_SESSION_ID='fxr-id-self-00001')
        out = self.run_cli('resume', 'fxr-id-self-00001', env=asking_env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('No other session', out.stdout)

    def test_bare_resume_shows_the_sessions_own_name_with_no_name_argument(self):
        # Milestone review (closure, 2026-12-10): the label and the JSON `name` field used to
        # carry the NAME ARGUMENT only, so a bare `recall resume` with no argument never showed
        # the chosen session's own operator-given name even when it had one.
        self._session_with_checkpoint('fxr-bare-named', '2026-01-01', _block(next_='FXRESUME-BARE-NEXT'))
        with open(self.session_path('fxr-bare-named'), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': 'FIXTURE-BARE-TITLE',
                                     'sessionId': 'fxr-bare-named'}) + '\n')
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-bare-named', out.stdout)
        self.assertIn('FIXTURE-BARE-TITLE', out.stdout)
        out_json = self.run_cli('--json', 'resume', env=self.env)
        self.assertEqual(out_json.returncode, 0, out_json.stderr)
        payload = json.loads(out_json.stdout)
        self.assertEqual(payload['name'], 'FIXTURE-BARE-TITLE')

    def test_resume_by_an_unknown_name_says_so(self):
        self._session_with_checkpoint('fxr-named2', '2026-01-01', _block())
        out = self.run_cli('resume', 'NO-SUCH-NAME', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('No other session', out.stdout)
        self.assertIn('NO-SUCH-NAME', out.stdout)

    def test_resume_by_name_after_clear_copied_the_title_to_the_asking_session(self):
        # Milestone review 1, finding 2's own reproduction: after /clear, Claude Code copies the
        # cleared session's own custom-title into the NEW session's file (native probes,
        # "Operator-given name" caveat) -- the asking session then carries the SAME name and
        # the newest last_at. The query must still find the OLDER session with that name, not
        # report that no session has it just because the newest match is excluded.
        self._session_with_checkpoint('fxr-old-named', '2026-01-01', _block(next_='FXRESUME-OLD-NAMED-NEXT'))
        with open(self.session_path('fxr-old-named'), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': 'FX-COPIED-NAME',
                                     'sessionId': 'fxr-old-named'}) + '\n')
        # The new (asking) session's own file carries only the copied title records and the
        # in-flight /ai-resume prompt -- the post-/clear shape the native probe recorded.
        self.write_session('fxr-new-asking', [
            {'type': 'custom-title', 'customTitle': 'FX-COPIED-NAME', 'sessionId': 'fxr-new-asking'},
            {'type': 'agent-name', 'agentName': 'FX-COPIED-NAME', 'sessionId': 'fxr-new-asking'},
            {'type': 'user', 'uuid': 'fxr-new-asking-op-1', 'sessionId': 'fxr-new-asking',
             'timestamp': '2026-01-02T00:00:00Z', 'cwd': str(self.repo), 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed', 'turnOrigin': True,
             'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': '/ai-resume FX-COPIED-NAME'}},
        ])
        asking_env = dict(self.env, CLAUDE_CODE_SESSION_ID='fxr-new-asking')
        out = self.run_cli('resume', 'FX-COPIED-NAME', env=asking_env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-old-named', out.stdout)
        self.assertIn('FXRESUME-OLD-NAMED-NEXT', out.stdout)

    def test_other_recent_sessions_are_listed_below_the_chosen_one(self):
        # Each line names client, name (if any), last activity and Next (if any) -- never the
        # raw session id, which an unnamed session has no operator-facing handle for at all;
        # these two are named so the fixture can tell them apart in the printed line.
        self._session_with_checkpoint('fxr-pick', '2026-01-05', _block(next_='FXRESUME-PICK-NEXT'))
        self._session_with_checkpoint('fxr-older-a', '2026-01-04', _block(next_='FXRESUME-OLDER-A-NEXT'))
        self._session_with_checkpoint('fxr-older-b', '2026-01-03', _block(next_='FXRESUME-OLDER-B-NEXT'))
        with open(self.session_path('fxr-older-a'), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': 'FX-OLDER-A-NAME',
                                     'sessionId': 'fxr-older-a'}) + '\n')
        with open(self.session_path('fxr-older-b'), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': 'FX-OLDER-B-NAME',
                                     'sessionId': 'fxr-older-b'}) + '\n')
        out = self.run_cli('resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('fxr-pick', out.stdout)
        self.assertIn('Other recent sessions', out.stdout)
        self.assertIn('FX-OLDER-A-NAME', out.stdout)
        self.assertIn('FXRESUME-OLDER-A-NEXT', out.stdout)
        self.assertIn('FX-OLDER-B-NAME', out.stdout)
        self.assertIn('FXRESUME-OLDER-B-NEXT', out.stdout)

    def test_other_recent_sessions_list_is_capped_at_four(self):
        self._session_with_checkpoint('fxr-pick2', '2026-01-10', _block())
        for index in range(6):
            self._session_with_checkpoint(f'fxr-extra-{index}', f'2026-01-0{index + 1}', _block())
        out = self.run_cli('--json', 'resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        payload = json.loads(out.stdout)
        self.assertEqual(len(payload['others']), 4)

    def test_other_recent_sessions_next_field_is_bounded_with_a_visible_cut_mark(self):
        # Milestone review 2 (non-blocking): an unbounded Next field let the whole four-entry
        # list run to kilobytes. Each one is cut to a few hundred bytes, with a visible mark;
        # a real-sized Next field (well under the bound) passes through untouched.
        huge_next = 'FXRESUME-HUGE-NEXT-' + ('x' * 3000)
        self._session_with_checkpoint('fxr-pick3', '2026-01-10', _block(next_='FXRESUME-PICK3-NEXT'))
        self._session_with_checkpoint('fxr-huge', '2026-01-09', _block(next_=huge_next))
        self._session_with_checkpoint('fxr-small', '2026-01-08', _block(next_='FXRESUME-SMALL-NEXT'))
        out = self.run_cli('--json', 'resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        payload = json.loads(out.stdout)
        huge = next(item for item in payload['others'] if item['session_id'] == 'fxr-huge')
        self.assertLessEqual(len(huge['next'].encode('utf-8')), 200)
        self.assertIn('…[cut]', huge['next'])
        self.assertIn('FXRESUME-HUGE-NEXT-', huge['next'])
        small = next(item for item in payload['others'] if item['session_id'] == 'fxr-small')
        self.assertEqual(small['next'], 'FXRESUME-SMALL-NEXT')

    def test_json_output_shape(self):
        self._session_with_checkpoint('fxr-json', '2026-01-01', _block(next_='FXRESUME-JSON-NEXT'))
        out = self.run_cli('--json', 'resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)
        payload = json.loads(out.stdout)
        self.assertTrue(payload['found'])
        self.assertEqual(payload['client'], 'claude')
        self.assertEqual(payload['session_id'], 'fxr-json')
        self.assertIn('FXRESUME-JSON-NEXT', payload['checkpoint']['text'])
        self.assertTrue(payload['messages_after'])
        self.assertIsNotNone(payload['closing']['operator'])

    def test_a_term_that_is_also_the_resume_subcommand_name_is_a_search_not_a_crash(self):
        # The existing collision rule (docs/memory.md, "Commands"): a bare search term equal to
        # a subcommand name is searched with `recall search WORD`, never misread as that
        # subcommand -- `resume` must behave the same way every other subcommand name already does.
        out = self.run_cli('search', 'resume', env=self.env)
        self.assertEqual(out.returncode, 0, out.stderr)


    # -- `--adopt claude`: the asking session works from the session found ----------------------

    def adoption(self, session_id):
        catalog = store.open_catalog_db(self.env)
        try:
            row = catalog.execute(
                'SELECT project_root, from_client, from_session_id, at FROM adoptions '
                "WHERE client='claude' AND session_id=?", (session_id,)).fetchone()
            return dict(row) if row else None
        finally:
            catalog.close()

    def after_compaction_text(self, session_id):
        out = self.run_cli('slice', 'after-compaction', '--client', 'claude', '--session', session_id,
                           env=self.asking('fxa-not-asking'))
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def asking(self, session_id):
        env = dict(self.env)
        for name in ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ANTIGRAVITY_CONVERSATION_ID',
                     'ANTIGRAVITY_ROOT_CONVERSATION_ID'):
            env.pop(name, None)
        if session_id:
            env['CLAUDE_CODE_SESSION_ID'] = session_id
        return env

    def test_adopt_records_that_the_asking_session_works_from_the_one_found(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block(constraints='FXADOPT-RULE keep it'))
        out = self.run_cli('resume', '--adopt', 'claude', 'fxa-source', env=self.asking('fxa-asking'))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('FXADOPT-RULE', out.stdout)
        self.assertEqual(out.stdout.rstrip().splitlines()[-1],
                         '(Recorded: this session (claude/fxa-asking) works from claude/fxa-source.)')
        row = self.adoption('fxa-asking')
        self.assertEqual((row['from_client'], row['from_session_id']), ('claude', 'fxa-source'))
        self.assertEqual(row['project_root'], str(paths.project_worktree_info(self.repo)[0]))
        # What the record is for: the asking session's text after a compaction carries that
        # hand-off, named with the session it comes from.
        text = self.after_compaction_text('fxa-asking')
        self.assertIn('Hand-off this session works from (written by claude/fxa-source; '
                      '`recall resume fxa-source` prints it whole):', text)
        self.assertIn('FXADOPT-RULE keep it', text)

    def test_adopt_with_json_says_whether_it_was_recorded(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block())
        out = self.run_cli('--json', 'resume', '--adopt', 'claude', 'fxa-source', env=self.asking('fxa-asking'))
        self.assertEqual(out.returncode, 0, out.stderr)
        payload = json.loads(out.stdout)
        self.assertIs(payload['adopted'], True)
        self.assertIn('claude/fxa-source', payload['adoption_note'])
        self.assertIsNotNone(self.adoption('fxa-asking'))

    def test_adopt_by_recency_records_the_session_found(self):
        self._session_with_checkpoint('fxa-older', '2026-01-01', _block())
        self._session_with_checkpoint('fxa-newer', '2026-01-02', _block())
        out = self.run_cli('resume', '--adopt', 'claude', env=self.asking('fxa-asking'))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.adoption('fxa-asking')['from_session_id'], 'fxa-newer')

    def test_the_latest_adoption_wins(self):
        self._session_with_checkpoint('fxa-first', '2026-01-01', _block(constraints='FXADOPT-FIRST'))
        self._session_with_checkpoint('fxa-second', '2026-01-02', _block(constraints='FXADOPT-SECOND'))
        for source in ('fxa-first', 'fxa-second'):
            out = self.run_cli('resume', '--adopt', 'claude', source, env=self.asking('fxa-asking'))
            self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.adoption('fxa-asking')['from_session_id'], 'fxa-second')
        text = self.after_compaction_text('fxa-asking')
        self.assertIn('FXADOPT-SECOND', text)
        self.assertNotIn('FXADOPT-FIRST', text)

    def test_adopt_without_the_session_variable_records_nothing_and_says_why(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block(constraints='FXADOPT-RULE'))
        out = self.run_cli('resume', '--adopt', 'claude', 'fxa-source', env=self.asking(None))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('FXADOPT-RULE', out.stdout)  # the resume itself is unaffected
        self.assertEqual(out.stdout.rstrip().splitlines()[-1],
                         '(No adoption recorded: CLAUDE_CODE_SESSION_ID is not set, so the asking session '
                         'is not known.)')
        catalog = store.open_catalog_db(self.env)
        try:
            self.assertEqual(catalog.execute('SELECT COUNT(*) FROM adoptions').fetchone()[0], 0)
        finally:
            catalog.close()

    def test_another_clients_session_variable_is_not_taken_for_the_asking_session(self):
        # A shell can hold another client's variable; `--adopt claude` reads Claude Code's only.
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block())
        env = dict(self.asking(None), CODEX_THREAD_ID='fxa-codex-thread')
        out = self.run_cli('--json', 'resume', '--adopt', 'claude', 'fxa-source', env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIs(json.loads(out.stdout)['adopted'], False)
        self.assertIsNone(self.adoption('fxa-codex-thread'))

    def test_a_session_cannot_adopt_itself(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block())
        out = self.run_cli('resume', '--adopt', 'claude', 'fxa-source', env=self.asking('fxa-source'))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('No other session', out.stdout)
        self.assertEqual(out.stdout.rstrip().splitlines()[-1], '(No adoption recorded: no session was found.)')
        self.assertIsNone(self.adoption('fxa-source'))
        as_json = self.run_cli('--json', 'resume', '--adopt', 'claude', 'fxa-source', env=self.asking('fxa-source'))
        payload = json.loads(as_json.stdout)
        self.assertEqual((payload['found'], payload['adopted']), (False, False))

    def test_without_the_flag_nothing_is_recorded_and_the_output_is_unchanged(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block())
        plain = self.run_cli('resume', 'fxa-source', env=self.asking('fxa-asking'))
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertNotIn('adoption', plain.stdout.lower())
        self.assertNotIn('Recorded', plain.stdout)
        self.assertIsNone(self.adoption('fxa-asking'))
        payload = json.loads(self.run_cli('--json', 'resume', 'fxa-source', env=self.asking('fxa-asking')).stdout)
        self.assertNotIn('adopted', payload)
        self.assertNotIn('adoption_note', payload)
        # The flag adds one closing line and nothing else.
        adopted = self.run_cli('resume', '--adopt', 'claude', 'fxa-source', env=self.asking('fxa-asking'))
        self.assertEqual(adopted.stdout.rstrip().rsplit('\n\n', 1)[0], plain.stdout.rstrip())

    def test_adopt_names_claude_code_only(self):
        out = self.run_cli('resume', '--adopt', 'codex', env=self.asking('fxa-asking'))
        self.assertEqual(out.returncode, 2)
        self.assertIn('--adopt', out.stderr)

    def test_forget_removes_the_adoption(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block())
        self.run_cli('resume', '--adopt', 'claude', 'fxa-source', env=self.asking('fxa-asking'))
        self.assertIsNotNone(self.adoption('fxa-asking'))
        out = self.run_cli('forget', '--yes', env=self.asking(None))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIsNone(self.adoption('fxa-asking'))

    def test_a_rebuild_keeps_the_adoption(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block(constraints='FXADOPT-RULE keep it'))
        self.run_cli('resume', '--adopt', 'claude', 'fxa-source', env=self.asking('fxa-asking'))
        before = self.adoption('fxa-asking')
        out = self.run_cli('import', '--rebuild', env=self.asking(None))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.adoption('fxa-asking'), before)
        self.assertIn('FXADOPT-RULE keep it', self.after_compaction_text('fxa-asking'))


class AdoptionCatalogTests(unittest.TestCase):
    """The catalog's own record of an adoption: one row per adopting session, read per project,
    and moved with its project when the catalog re-keys one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}
        self.catalog = store.open_catalog_db(self.env)
        self.addCleanup(self.catalog.close)

    def test_a_later_adoption_replaces_the_earlier_one(self):
        store.record_adoption(self.catalog, '/fx/project', 'claude', 'sb', 'claude', 'sa', 10.0)
        store.record_adoption(self.catalog, '/fx/project', 'claude', 'sb', 'codex', 'sc', 20.0)
        row = store.adoption_for(self.catalog, '/fx/project', 'claude', 'sb')
        self.assertEqual((row['from_client'], row['from_session_id'], row['at']), ('codex', 'sc', 20.0))
        self.assertEqual(self.catalog.execute('SELECT COUNT(*) FROM adoptions').fetchone()[0], 1)

    def test_an_adoption_is_read_for_its_own_project_only(self):
        store.record_adoption(self.catalog, '/fx/project', 'claude', 'sb', 'claude', 'sa', 10.0)
        self.assertIsNone(store.adoption_for(self.catalog, '/fx/other', 'claude', 'sb'))
        self.assertIsNone(store.adoption_for(self.catalog, '/fx/project', 'claude', 'someone-else'))

    def test_a_rekeyed_project_takes_its_adoptions_along(self):
        store.record_adoption(self.catalog, '/fx/worktree', 'claude', 'sb', 'claude', 'sa', 10.0)
        store._rekey_catalog_project(self.catalog, '/fx/worktree', '/fx/project')
        self.assertIsNone(store.adoption_for(self.catalog, '/fx/worktree', 'claude', 'sb'))
        self.assertEqual(store.adoption_for(self.catalog, '/fx/project', 'claude', 'sb')['from_session_id'], 'sa')

    def test_forgetting_a_project_removes_its_adoptions_and_no_other(self):
        store.record_adoption(self.catalog, '/fx/project', 'claude', 'sb', 'claude', 'sa', 10.0)
        store.record_adoption(self.catalog, '/fx/other', 'claude', 'sd', 'claude', 'se', 10.0)
        store.forget_project(self.catalog, '/fx/project')
        self.assertIsNone(store.adoption_for(self.catalog, '/fx/project', 'claude', 'sb'))
        self.assertIsNotNone(store.adoption_for(self.catalog, '/fx/other', 'claude', 'sd'))


class CodexHookTrustReadingTests(unittest.TestCase):
    """M4 (task item 4, "Fix while there"): `register.py` now reads Codex's own hook-trust
    state from `~/.codex/config.toml`'s `[hooks.state."<hooks file>:<event>:<group>:<index>"]`,
    read-only, never writing it. Composite key format confirmed against a real `config.toml`/
    `hooks.json` pair (not reproduced here; this fixture builds its own invented pair)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.fake_home = self.base / 'fake-home'
        self.fake_home.mkdir()
        self.fake_codex_home = self.base / 'fake-codex-home'
        self.fake_codex_home.mkdir()
        self.fake_kit_home = self.base / 'fake-kit-home'
        self.fake_kit_home.mkdir()
        self._previous_env = {name: os.environ.get(name) for name in ('HOME', 'CODEX_HOME', 'MRCALL_KIT_HOME')}
        os.environ['HOME'] = str(self.fake_home)
        os.environ['CODEX_HOME'] = str(self.fake_codex_home)
        os.environ['MRCALL_KIT_HOME'] = str(self.fake_kit_home)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for name, value in self._previous_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _write_config_toml(self, body):
        (self.fake_codex_home / 'config.toml').write_text(body, encoding='utf-8')

    def test_no_config_toml_at_all_reports_every_event_missing(self):
        trust = register.codex_trust(('Stop', 'SessionEnd', 'SessionStart'))
        self.assertEqual(sorted(trust['missing']), ['SessionEnd', 'SessionStart', 'Stop'])
        self.assertEqual(trust['disabled'], [])
        self.assertEqual(trust['entries'], {})

    def _register_codex(self):
        (self.fake_kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        self.assertEqual(register.main(['on', 'codex']), 0)

    def test_every_event_trusted_and_enabled_clears_missing(self):
        self._register_codex()
        hooks_path = str(register.codex_hooks_path())
        self._write_config_toml(
            '[hooks.state]\n\n'
            f'[hooks.state."{hooks_path}:stop:0:0"]\n'
            'trusted_hash = "sha256:aaa"\n\n'
            f'[hooks.state."{hooks_path}:session_end:0:0"]\n'
            'trusted_hash = "sha256:bbb"\n\n'
            f'[hooks.state."{hooks_path}:session_start:0:0"]\n'
            'trusted_hash = "sha256:ccc"\n'
        )
        trust = register.codex_trust(('Stop', 'SessionEnd', 'SessionStart'))
        self.assertEqual(trust['missing'], [])
        self.assertEqual(trust['disabled'], [])
        self.assertEqual(trust['entries']['Stop']['trusted_hash'], 'sha256:aaa')
        self.assertTrue(trust['entries']['Stop']['enabled'])

    def test_a_disabled_entry_is_named(self):
        self._register_codex()
        hooks_path = str(register.codex_hooks_path())
        self._write_config_toml(
            f'[hooks.state."{hooks_path}:stop:0:0"]\n'
            'trusted_hash = "sha256:aaa"\n'
            'enabled = false\n'
        )
        trust = register.codex_trust(('Stop',))
        self.assertEqual(trust['disabled'], ['Stop'])
        self.assertFalse(trust['entries']['Stop']['enabled'])

    def test_one_missing_one_present_is_partial(self):
        self._register_codex()
        hooks_path = str(register.codex_hooks_path())
        self._write_config_toml(
            f'[hooks.state."{hooks_path}:stop:0:0"]\n'
            'trusted_hash = "sha256:aaa"\n'
        )
        trust = register.codex_trust(('Stop', 'SessionEnd'))
        self.assertEqual(trust['missing'], ['SessionEnd'])
        self.assertIn('Stop', trust['entries'])

    def test_no_owned_group_at_all_is_missing_even_with_a_matching_config_toml_entry(self):
        # No `recall on codex` ran at all, so `hooks.json` never names the kit's own hook --
        # the `:0:0` entry below belongs to nobody the kit can claim, and must never be read as
        # if it did.
        hooks_path = str(register.codex_hooks_path())
        self._write_config_toml(
            f'[hooks.state."{hooks_path}:stop:0:0"]\n'
            'trusted_hash = "sha256:aaa"\n'
        )
        trust = register.codex_trust(('Stop',))
        self.assertEqual(trust['missing'], ['Stop'])
        self.assertEqual(trust['entries'], {})

    def test_a_foreign_group_registered_before_the_kit_pushes_its_own_index(self):
        """Milestone review 1, finding 3's own reproduction: a foreign hook already registered
        for `Stop` before the kit's own `recall on codex` runs pushes the kit's own group to
        index 1, never 0. Reading a fixed `:0:0` would read the FOREIGN group's own trust entry
        and report it as the kit's; this must read the kit's own, real position instead."""
        hooks_path_obj = register.settings_path('codex')
        hooks_path_obj.parent.mkdir(parents=True, exist_ok=True)
        hooks_path_obj.write_text(json.dumps({
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/usr/bin/true", "timeout": 10}]}]}
        }), encoding='utf-8')
        self._register_codex()
        value = register.read_json(hooks_path_obj)
        stop_groups = value["hooks"]["Stop"]
        self.assertEqual(len(stop_groups), 2, 'the foreign group must still be there, kit appended after')
        self.assertFalse(register.is_owned_group(stop_groups[0]), 'the foreign group stays at index 0')
        self.assertTrue(register.is_owned_group(stop_groups[1]), "the kit's own group lands at index 1")
        hooks_path = str(register.codex_hooks_path())
        self._write_config_toml(
            f'[hooks.state."{hooks_path}:stop:0:0"]\n'
            'trusted_hash = "sha256:foreign"\n'
            'enabled = false\n\n'
            f'[hooks.state."{hooks_path}:stop:1:0"]\n'
            'trusted_hash = "sha256:kit"\n'
        )
        trust = register.codex_trust(('Stop',))
        self.assertEqual(trust['entries']['Stop']['trusted_hash'], 'sha256:kit')
        self.assertTrue(trust['entries']['Stop']['enabled'])
        self.assertEqual(trust['disabled'], [], "the DISABLED entry belongs to the foreign hook, never the kit's")

    def test_unreadable_config_toml_is_silent_not_raised(self):
        (self.fake_codex_home / 'config.toml').write_text('not = [valid toml', encoding='utf-8')
        trust = register.codex_trust(('Stop',))
        self.assertEqual(trust['missing'], ['Stop'])

    def test_foreign_table_with_no_hooks_state_is_silent(self):
        self._write_config_toml('[some_other_table]\nkey = "value"\n')
        trust = register.codex_trust(('Stop',))
        self.assertEqual(trust['missing'], ['Stop'])

    def test_state_reports_trust_present_once_every_registered_event_has_an_entry(self):
        (self.fake_kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        self.assertEqual(register.main(['on', 'codex']), 0)
        hooks_path = str(register.codex_hooks_path())
        body = ''.join(
            f'[hooks.state."{hooks_path}:{snake}:0:0"]\ntrusted_hash = "sha256:x"\n\n'
            for snake in ('stop', 'session_end', 'session_start'))
        self._write_config_toml(body)
        status = register.state()
        self.assertTrue(any('trust present' in item for item in status['codex']['todo']), status['codex']['todo'])
        self.assertFalse(any('trust the kit' in item for item in status['codex']['todo']), status['codex']['todo'])

    def test_state_still_asks_for_trust_when_config_toml_has_no_entries_at_all(self):
        (self.fake_kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        self.assertEqual(register.main(['on', 'codex']), 0)
        status = register.state()
        self.assertTrue(any('trust the kit' in item for item in status['codex']['todo']), status['codex']['todo'])

    def test_state_names_a_disabled_event(self):
        (self.fake_kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        self.assertEqual(register.main(['on', 'codex']), 0)
        hooks_path = str(register.codex_hooks_path())
        body = (
            f'[hooks.state."{hooks_path}:stop:0:0"]\ntrusted_hash = "sha256:x"\nenabled = false\n\n'
            f'[hooks.state."{hooks_path}:session_end:0:0"]\ntrusted_hash = "sha256:x"\n\n'
            f'[hooks.state."{hooks_path}:session_start:0:0"]\ntrusted_hash = "sha256:x"\n'
        )
        self._write_config_toml(body)
        status = register.state()
        self.assertTrue(any('Stop' in item and 'disabled' in item for item in status['codex']['todo']),
                        status['codex']['todo'])


if __name__ == '__main__':
    unittest.main()
