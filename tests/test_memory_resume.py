"""M4 ("First deliverable: continuity into a new session"), shipped ahead of the automatic
continuity text: `/pa2s-save`/`$pa2s-save` writes a checkpoint on request; `recall resume [NAME]` (and
the matching `/pa2s-resume`/`$pa2s-resume`) finds another session's own hand-off with no session id.
This file covers the session-naming reader path, `store`'s own name/resume accessors, the
`recall resume` CLI, and `register.py`'s read-only Codex hook-trust reading.

Fixtures below are invented (text, identifiers, paths); none come from a real session.
"""
from contextlib import chdir, redirect_stdout
import functools
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'shared'))

from memory import checkpoint, claude_reader, importer, paths, register, store  # noqa: E402
sys.path.insert(0, str(ROOT / 'shared/scripts'))
import session_recall  # noqa: E402

CLI = ROOT / 'shared/scripts/session_recall.py'


def _block(goal='fixture goal', constraints='fixture constraint', decided='fixture decision',
          rejected='fixture rejection', state='fixture state', next_='fixture next', ask='fixture ask'):
    return (
        '===PA2S-CHECKPOINT-BEGIN===\n## Hand-off\n'
        f'- Goal: {goal}\n- Constraints: {constraints}\n- Decided: {decided}\n'
        f'- Rejected: {rejected}\n- State: {state}\n- Next: {next_}\n- Ask: {ask}\n'
        '===PA2S-CHECKPOINT-END==='
    )


class ClaudeSessionRunningTests(unittest.TestCase):
    """`claude_reader.session_running` reads the client's own per-process
    `$CLAUDE_CONFIG_DIR/sessions/<pid>.json` file."""

    def test_a_session_runs_only_while_its_own_process_lives(self):
        start = claude_reader._proc_start_ticks(os.getpid())
        self.assertIsNotNone(start, 'this process must have a readable /proc/<pid>/stat')
        ended = subprocess.Popen(['true'])
        ended.wait()
        rows = (
            ('live, same start time', {'pid': os.getpid(), 'procStart': start}, True),
            # The kernel gave the pid of an earlier process to this one.
            ('live, pid reused', {'pid': os.getpid(), 'procStart': start + 1}, False),
            ('live, no start time recorded', {'pid': os.getpid()}, True),
            ('dead', {'pid': ended.pid}, False),
        )
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / 'sessions').mkdir()
            for name, record, _running in rows:
                (Path(home) / 'sessions' / f'{name}.json').write_text(json.dumps(dict(record, sessionId=name)))
            for name, _record, running in rows:
                with self.subTest(name):
                    self.assertIs(claude_reader.session_running(name, env={'CLAUDE_CONFIG_DIR': home}), running)

    def test_another_users_live_process_is_alive(self):
        # `PermissionError` is an `OSError`: a handler for the broader one, listed first, would
        # report a live pid of another user as dead.
        with mock.patch('os.kill', side_effect=PermissionError('fixture: owned by another user')):
            self.assertTrue(claude_reader._pid_alive(1))


class CmdResumeCLITests(unittest.TestCase):
    """`recall resume [NAME]`, end to end through the real CLI entry point."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fixture-resume').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'),
                        PA2S_HOME=str(base / 'kit-home'),
                        PA2S_MEMORY_HOME=str(base / 'memory-store'),
                        XDG_DATA_HOME=str(base / 'data'), XDG_CONFIG_HOME=str(base / 'config'),
                        XDG_STATE_HOME=str(base / 'state'))
        # The session that runs the tests is not the asking session.
        for name in ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ANTIGRAVITY_CONVERSATION_ID',
                     'ANTIGRAVITY_ROOT_CONVERSATION_ID'):
            self.env.pop(name, None)

    def session_path(self, session_id):
        return self.claude_home / f'projects/-fixture-resume/{session_id}.jsonl'

    def write_session(self, session_id, records):
        with open(self.session_path(session_id), 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def _rename(self, session_id, title):
        with open(self.session_path(session_id), 'a') as handle:
            handle.write(json.dumps({'type': 'custom-title', 'customTitle': title, 'sessionId': session_id}) + '\n')

    def run_cli(self, *args, exits=0, **variables):
        out = subprocess.run([sys.executable, str(CLI), *args], cwd=str(self.repo),
                             text=True, capture_output=True, env=dict(self.env, **variables))
        self.assertEqual(out.returncode, exits, out.stderr)
        return out

    def resumed(self, *args, **variables):
        return json.loads(self.run_cli('--json', 'resume', *args, **variables).stdout)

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

    def _other_project(self):
        other = self.repo.parent / 'other repo'
        subprocess.run(['git', 'init', '-q', str(other)], check=True)
        return other

    def test_installed_resume_routes_exact_codex_id_before_importing_the_wrong_project(self):
        other = self._other_project()
        Path(self.env['HOME']).mkdir()
        self.env['PA2S_HOME'] = str(Path(self.env['HOME']) / '.config/pa2s')
        subprocess.run([ROOT / 'install.sh', '--environment', 'codex,claude', '--features', 'memory',
                        '--mode', 'copy', '--on-exist', 'backup', '--yes'], env=self.env, check=True)
        cli = [Path(self.env['PA2S_HOME']) / 'pa2s', 'recall']
        sid = '00000000-0000-4000-8000-000000000001'
        rollout = self._codex_rollout(sid)
        self._append_codex_message(rollout, 3, 'assistant', 'Use ai-resume', 'final_answer')
        subprocess.run([*cli, 'import'], cwd=self.repo, env=self.env, check=True)
        asking = 'fixture-asking'
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=asking)
        text = subprocess.check_output([*cli, 'resume', '--adopt', 'claude', sid], cwd=other, env=env, text=True)
        self.assertIn(str(self.repo), text)
        self.assertIn('commentary next', text)
        self.assertEqual(self.adoption(asking)['project_root'], str(self.repo))
        self.assertIn('commentary next', self.after_compaction_text(asking))
        self._append_codex_message(rollout, 4, 'user', 'Further work')
        self._append_codex_message(rollout, 5, 'assistant', _block(next_='updated next'), 'final_answer')
        data = json.loads(subprocess.check_output([*cli, 'resume', sid, '--json'], cwd=other, env=env))
        self.assertEqual((data['project_root'], data['client'], data['session_id']), (str(self.repo), 'codex', sid))
        self.assertIn('updated next', data['checkpoint']['text'])
        self.assertFalse(paths.project_db_path(other, self.env, ensure=False).exists())

    def test_only_complete_ids_cross_projects(self):
        sid = '00000000-0000-4000-8000-000000000002'
        self._session_with_checkpoint(sid, '2026-01-01', _block())
        self._rename(sid, 'fixture-name')
        self.run_cli('import')
        self.repo = self._other_project()
        for args in ((), (sid[:8],), ('fixture-name',), ('--project', '.', sid)):
            with self.subTest(args=args):
                self.assertFalse(self.resumed(*args)['found'])
        self.assertEqual(self.resumed('--candidates')['candidates'], [])
        self.assertFalse(self.resumed(sid, CLAUDE_CODE_SESSION_ID=sid)['found'])

    def test_catalog_hint_resolves_an_unindexed_project_from_outside_git(self):
        sid = '00000000-0000-4000-8000-000000000007'
        self._session_with_checkpoint(sid, '2026-01-01', _block())
        root = str(self.repo)
        self.repo = self._other_project()
        self.run_cli('import')
        self.assertFalse(paths.project_db_path(root, self.env, ensure=False).exists())
        self.repo = self.repo.parent / 'outside'
        self.repo.mkdir()
        data = self.resumed(sid, GIT_CEILING_DIRECTORIES=str(self.repo.parent))
        self.assertEqual((data['session_id'], data['project_root']), (sid, root))
        self.assertIn('fixture goal', data['checkpoint']['text'])

    def test_unrelated_unreadable_store_preserves_local_name_and_prefix_lookup(self):
        other = self._other_project()
        self.run_cli('import', '--project', str(other))
        paths.project_db_path(other, self.env).write_bytes(b'unreadable database')
        sid = '00000000-0000-4000-8000-000000000008'
        self._session_with_checkpoint(sid, '2026-01-01', _block())
        self._rename(sid, 'fixture-name')
        for token in ('fixture-name', sid[:8]):
            with self.subTest(token=token):
                self.assertEqual(self.resumed(token)['session_id'], sid)

    def test_duplicate_owners_require_a_project_before_adoption(self):
        sid = '00000000-0000-4000-8000-000000000003'
        other = self._other_project()
        rollout = self._codex_rollout(sid)
        with rollout.open('a') as handle:
            handle.write(json.dumps({
                'type': 'event_msg', 'timestamp': '2026-01-01T00:00:03Z',
                'payload': {'type': 'item_completed', 'item': {
                    'type': 'FileChange', 'changes': {str(other / 'new.py'): {'type': 'add'}}}},
            }) + '\n')
        self._append_codex_message(rollout, 4, 'assistant', _block(), 'final_answer')
        self.run_cli('import', '--project', str(other))
        self.assertEqual(self.resumed('--project', str(other), sid)['session_id'], sid)
        self.assertFalse(paths.project_db_path(self.repo, self.env, ensure=False).exists())
        asking = {'CLAUDE_CODE_SESSION_ID': 'fixture-asking'}
        for indexed in (False, True):
            with self.subTest(indexed=indexed):
                if indexed:
                    self.assertIn('fixture goal', self.resumed('--project', '.', sid)['checkpoint']['text'])
                result = self.run_cli('resume', '--adopt', 'claude', sid, exits=1, **asking)
                for item in (str(other), str(self.repo), '--project'):
                    self.assertIn(item, result.stderr)
                self.assertNotIn('fixture goal', result.stdout + result.stderr)
                self.assertIsNone(self.adoption('fixture-asking'))

    def test_first_resume_rechecks_other_projects_after_discovering_a_new_client(self):
        sid = '00000000-0000-4000-8000-000000000009'
        self._session_with_checkpoint(sid, '2026-01-01', _block(next_='claude next'))
        self.run_cli('import')
        original = self.repo
        self.repo = self._other_project()
        self._append_codex_message(self._codex_rollout(sid), 3, 'assistant', 'Use ai-resume', 'final_answer')
        result = self.run_cli('resume', '--adopt', 'claude', sid, exits=1, CLAUDE_CODE_SESSION_ID='fixture-asking')
        for item in (str(original), str(self.repo), 'claude', 'codex', '--project'):
            self.assertIn(item, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertNotIn('fixture goal', result.stderr)
        self.assertIsNone(self.adoption('fixture-asking'))

    def test_two_clients_with_the_same_id_require_a_client_even_in_one_project(self):
        sid = '00000000-0000-4000-8000-000000000004'
        self._session_with_checkpoint(sid, '2026-01-01', _block(next_='claude next'))
        self._append_codex_message(self._codex_rollout(sid), 3, 'assistant', 'Use ai-resume', 'final_answer')
        result = self.run_cli('resume', '--json', sid, exits=1)
        for item in ('--client', 'claude', 'codex'):
            self.assertIn(item, result.stderr)
        self.assertNotIn('fixture goal', result.stderr + result.stdout)
        selected = self.resumed('--project', '.', '--client', 'codex', sid)
        self.assertIn('commentary next', selected['checkpoint']['text'])

    def test_linked_worktree_has_one_owner_and_reports_incomplete_session(self):
        linked = self.repo.parent / 'linked'
        subprocess.run(['git', '-C', self.repo, '-c', 'user.name=fixture', '-c', 'user.email=test@example.com',
                        'commit', '-qm', 'fixture', '--allow-empty'], check=True)
        subprocess.run(['git', '-C', self.repo, 'worktree', 'add', '-q', '--detach', linked], check=True)
        sid = '00000000-0000-4000-8000-000000000005'
        with mock.patch.object(self, 'repo', linked):
            self._session_with_checkpoint(sid, '2026-01-01', _block())
            self.run_cli('import')
        self.session_path(sid).unlink()
        with store.open_project_db(self.repo, self.env) as db:
            store.mark_import_incomplete(db, 'claude', sid, 1)
        root = str(self.repo)
        self.repo = self._other_project()
        data = self.resumed(sid)
        self.assertEqual(data['project_root'], root)
        self.assertTrue(data['import_incomplete'])

    def test_stale_catalog_project_does_not_disclose_a_handoff(self):
        sid = '00000000-0000-4000-8000-000000000006'
        self._session_with_checkpoint(sid, '2026-01-01', _block())
        self.run_cli('import')
        other = self._other_project()
        self.repo.rename(self.repo.with_name('moved'))
        self.repo = other
        result = self.run_cli('resume', sid, exits=1)
        self.assertIn('--project', result.stderr)
        self.assertNotIn('fixture goal', result.stdout + result.stderr)

    def test_codex_commentary_survives_incremental_import_and_final_has_precedence(self):
        for suffix, final, expected in (
            ('001', 'Start a new session and use ai-resume', 'commentary next'),
            ('002', _block(next_='final next'), 'final next'),
        ):
            with self.subTest(suffix=suffix):
                sid = f'00000000-0000-4000-8000-000000000{suffix}'
                rollout = self._codex_rollout(sid)
                first = self.run_cli('resume', sid, '--json')
                self.assertIsNone(json.loads(first.stdout)['checkpoint'])
                self._append_codex_message(rollout, 3, 'assistant', final, 'final_answer')
                resumed = self.run_cli('resume', sid, '--json')
                data = json.loads(resumed.stdout)
                self.assertIn(f'- Next: {expected}', data['checkpoint']['text'])
                self.assertEqual(data['closing']['answer'], final)

    def test_codex_commentary_checkpoint_can_close_on_the_next_user_message(self):
        sid = '00000000-0000-4000-8000-000000000001'
        rollout = self._codex_rollout(sid)
        self._append_codex_message(rollout, 3, 'user', 'Next prompt')
        resumed = self.run_cli('resume', sid, '--json')
        self.assertIn('- Next: commentary next', json.loads(resumed.stdout)['checkpoint']['text'])

    def _legacy_codex_store(self):
        """Two Codex sessions as an older reader left them: no checkpoint version, and a hand-off
        stored incomplete. Returns their ids, the asking session's first."""
        asking, wanted = (f'00000000-0000-4000-8000-00000000000{n}' for n in (1, 2))
        for sid in (asking, wanted):
            rollout = self._codex_rollout(sid)
            self._append_codex_message(rollout, 3, 'assistant', 'Use ai-resume', 'final_answer')
        self.run_cli('import')
        with store.open_project_db(str(self.repo), self.env) as db:
            db.execute("UPDATE checkpoints SET text='Incomplete legacy projection' WHERE client='codex'")
        with store.open_catalog_db(self.env) as catalog:
            catalog.execute("UPDATE files SET cursor=json_remove(cursor, '$.checkpoint_version') WHERE client='codex'")
        return asking, wanted

    def _resume_codex_within(self, budget, asking):
        """The same command in this process, where the test can set the time that reading a
        legacy rollout again may take (2 seconds for a user)."""
        out = io.StringIO()
        limited = functools.partial(importer.refresh_codex_checkpoints, budget=budget)
        with mock.patch.dict(os.environ, dict(self.env, CODEX_THREAD_ID=asking), clear=True), \
                mock.patch.object(importer, 'refresh_codex_checkpoints', limited), \
                chdir(self.repo), redirect_stdout(out):
            session_recall.recall_main(['resume', '--json'])
        return json.loads(out.getvalue())

    def test_codex_resume_reimports_only_its_selected_legacy_rollout(self):
        asking, wanted = self._legacy_codex_store()
        data = self._resume_codex_within(600, asking)
        self.assertEqual((data['session_id'], data['import_incomplete']), (wanted, False))
        self.assertIn('- Next: commentary next', data['checkpoint']['text'])
        with store.open_project_db(str(self.repo), self.env) as db:
            self.assertIsNone(checkpoint.latest_valid_checkpoint(db, 'codex', asking)[2])
            self.assertIsNotNone(checkpoint.latest_valid_checkpoint(db, 'codex', wanted)[2])

    def test_codex_resume_says_when_time_ran_out_before_the_legacy_rollout_was_read(self):
        asking, wanted = self._legacy_codex_store()
        data = self._resume_codex_within(0, asking)
        self.assertEqual((data['session_id'], data['import_incomplete']), (wanted, True))
        self.assertIsNone(data['checkpoint'])

    def test_codex_candidates_recover_legacy_goal_and_next_without_selecting_or_adopting(self):
        asking, wanted = self._legacy_codex_store()
        variables = {'CODEX_THREAD_ID': asking, 'CLAUDE_CODE_SESSION_ID': 'fixture-inspecting'}
        data = self.resumed('--candidates', **variables)
        self.assertFalse(data['import_incomplete'])
        self.assertEqual(len(data['candidates']), 1)
        candidate = data['candidates'][0]
        self.assertEqual((candidate['session_id'], candidate['has_checkpoint'], candidate['goal'], candidate['next']),
                         (wanted, True, 'fixture goal', 'commentary next'))
        self.assertFalse(candidate['import_incomplete'])
        with store.open_project_db(self.repo, self.env) as db:
            self.assertIsNone(checkpoint.latest_valid_checkpoint(db, 'codex', asking)[2])
            self.assertIsNotNone(checkpoint.latest_valid_checkpoint(db, 'codex', wanted)[2])
        self.assertIsNone(self.adoption('fixture-inspecting'))

    def test_codex_candidates_share_one_replay_deadline(self):
        asking, wanted = self._legacy_codex_store()
        reader = importer._reader('codex')
        out = io.StringIO()
        with mock.patch.dict(os.environ, dict(self.env, CLAUDE_CODE_SESSION_ID='fixture-inspecting'), clear=True), \
                mock.patch.object(session_recall, '_refresh', return_value={'timed_out': False}), \
                mock.patch.object(reader, 'read_session', wraps=reader.read_session) as read_session, \
                chdir(self.repo), redirect_stdout(out):
            session_recall.recall_main(['resume', '--candidates', '--json'])
        data = json.loads(out.getvalue())
        self.assertFalse(data['import_incomplete'])
        self.assertEqual({row['session_id'] for row in data['candidates']}, {asking, wanted})
        self.assertTrue(all(row['has_checkpoint'] for row in data['candidates']))
        self.assertEqual(read_session.call_count, 2)
        first, second = [call.kwargs['deadline'] for call in read_session.call_args_list]
        self.assertEqual(first, second)
        self.assertIsNone(self.adoption('fixture-inspecting'))

    def test_codex_candidates_report_pending_legacy_replay_when_budget_is_exhausted(self):
        older, wanted = self._legacy_codex_store()
        modern = '00000000-0000-4000-8000-000000000003'
        self._append_codex_message(self._codex_rollout(modern), 3, 'assistant', 'Use ai-resume', 'final_answer')
        self.run_cli('import')
        out = io.StringIO()
        with mock.patch.dict(os.environ, dict(self.env, CLAUDE_CODE_SESSION_ID='fixture-inspecting'), clear=True), \
                mock.patch.object(session_recall, 'CANDIDATE_CHECKPOINT_REPLAY_BUDGET', 0), \
                chdir(self.repo), redirect_stdout(out):
            session_recall.recall_main(['resume', '--candidates', '--json'])
        data = json.loads(out.getvalue())
        self.assertTrue(data['import_incomplete'])
        candidates = {row['session_id']: row for row in data['candidates']}
        self.assertEqual(set(candidates), {older, wanted, modern})
        for session_id in (older, wanted):
            candidate = candidates[session_id]
            self.assertTrue(candidate['import_incomplete'])
            self.assertFalse(candidate['has_checkpoint'])
            self.assertIsNone(candidate['goal'])
            self.assertIsNone(candidate['next'])
        self.assertFalse(candidates[modern]['import_incomplete'])
        self.assertTrue(candidates[modern]['has_checkpoint'])
        self.assertIsNone(self.adoption('fixture-inspecting'))

    def test_codex_candidates_distinguish_missing_legacy_rollout_from_absent_checkpoint(self):
        asking, wanted = self._legacy_codex_store()
        with store.open_catalog_db(self.env) as catalog:
            record = store.files_for_session(catalog, self.repo, 'codex', wanted)[0]
        Path(record['path']).unlink()
        data = self.resumed('--candidates', CODEX_THREAD_ID=asking, CLAUDE_CODE_SESSION_ID='fixture-inspecting')
        self.assertTrue(data['import_incomplete'])
        self.assertEqual(len(data['candidates']), 1)
        candidate = data['candidates'][0]
        self.assertEqual(candidate['session_id'], wanted)
        self.assertTrue(candidate['import_incomplete'])
        self.assertFalse(candidate['has_checkpoint'])
        self.assertIsNone(self.adoption('fixture-inspecting'))

    def test_no_other_session_explains_handoff_recovery_without_changing_json(self):
        output = self.run_cli('resume').stdout
        self.assertIn('No other session of this project exists yet.', output)
        self.assertIn('Save a handoff', output)
        self.assertIn('/pa2s-save ($pa2s-save in Codex)', output)
        self.assertEqual(self.resumed(), {
            'found': False, 'message': 'No other session of this project exists yet.',
            'import_incomplete': False,
        })

    def test_the_word_resume_can_be_searched(self):
        # The collision rule every subcommand name follows (docs/memory.md, "Commands").
        self.assertIn('0 match', self.run_cli('search', 'resume').stdout)

    def _seven_sessions(self):
        self._session_with_checkpoint('fxr-pick', '2026-01-10', _block(next_='FXRESUME-PICK-NEXT'))
        self._rename('fxr-pick', 'FX-FIRST-NAME')
        self._rename('fxr-pick', 'FX-LATER-NAME')
        self._session_with_checkpoint('fxr-named', '2026-01-09', _block(next_='FXRESUME-NAMED-NEXT'))
        self._rename('fxr-named', 'FX-OTHER-NAME')
        self._session_with_checkpoint('fxr-huge', '2026-01-08', _block(next_='FXRESUME-HUGE-NEXT-' + 'x' * 3000))
        for day in (7, 6, 5, 4):
            self._session_with_checkpoint(f'fxr-extra-{day}', f'2026-01-0{day}', _block())

    def test_bare_resume_prints_the_newest_session_and_one_line_for_each_other(self):
        self._seven_sessions()
        chosen, _, others = self.run_cli('resume').stdout.partition('Other recent sessions')
        self.assertIn('claude/fxr-pick (FX-LATER-NAME)', chosen)
        for text in ('FXRESUME-PICK-NEXT', 'FXRESUME-AFTER-fxr-pick', 'FXRESUME-ANSWER-fxr-pick'):
            self.assertIn(text, chosen)
        self.assertRegex(others, 'claude, FX-OTHER-NAME, .*Next: FXRESUME-NAMED-NEXT')

    def test_bare_resume_as_json_bounds_the_other_sessions(self):
        self._seven_sessions()
        data = self.resumed()
        self.assertEqual((data['found'], data['client'], data['session_id'], data['name']),
                         (True, 'claude', 'fxr-pick', 'FX-LATER-NAME'))
        self.assertIn('FXRESUME-PICK-NEXT', data['checkpoint']['text'])
        self.assertEqual([row['text'] for row in data['messages_after']],
                         ['FXRESUME-AFTER-fxr-pick after the checkpoint'])
        self.assertIn('FXRESUME-AFTER-fxr-pick', data['closing']['operator']['text'])
        self.assertEqual([(row['session_id'], row['name']) for row in data['others']],
                         [('fxr-named', 'FX-OTHER-NAME'), ('fxr-huge', None), ('fxr-extra-7', None),
                          ('fxr-extra-6', None)])
        named, huge = data['others'][:2]
        self.assertEqual(named['next'], 'FXRESUME-NAMED-NEXT')
        self.assertLessEqual(len(huge['next'].encode('utf-8')), 200)
        self.assertRegex(huge['next'], '^FXRESUME-HUGE-NEXT-x+…\\[cut\\]$')

    def test_candidates_list_all_distinct_sessions_and_older_task_clues_without_adoption(self):
        self._seven_sessions()
        self._rename('fxr-extra-7', 'FX-OTHER-NAME')
        self._session_with_checkpoint('fxr-old-task', '2026-01-01', _block(goal='Export reports safely', next_='Add CSV output'))
        self._session_with_no_checkpoint('fxr-plain', '2026-01-02', trailing_text='Keep the blue setting')
        self._session_with_checkpoint('fxr-asking', '2026-01-11', _block(goal='Current task'))
        other_repo = self.repo.parent / 'other-project'
        other_repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(other_repo)], check=True)
        self._session_with_no_checkpoint('fxr-other-project', '2026-01-12')
        foreign_path = self.session_path('fxr-other-project')
        foreign_path.write_text(foreign_path.read_text().replace(str(self.repo), str(other_repo)))
        asking = {'CLAUDE_CODE_SESSION_ID': 'fxr-asking'}
        listed = self.resumed('--candidates', **asking)
        candidates = listed['candidates']
        self.assertEqual(len(candidates), 9)
        self.assertEqual(candidates[0]['session_id'], 'fxr-pick')
        self.assertEqual(candidates[-1]['session_id'], 'fxr-old-task')
        self.assertFalse(any(row['session_id'] in ('fxr-asking', 'fxr-other-project') for row in candidates))
        self.assertFalse(listed['import_incomplete'])
        self.assertEqual({row['session_id'] for row in candidates if row['name'] == 'FX-OTHER-NAME'},
                         {'fxr-named', 'fxr-extra-7'})
        by_id = {row['session_id']: row for row in candidates}
        oldest = by_id['fxr-old-task']
        self.assertEqual((oldest['name'], oldest['goal'], oldest['next'], oldest['has_checkpoint']),
                         (None, 'Export reports safely', 'Add CSV output', True))
        plain = by_id['fxr-plain']
        self.assertFalse(plain['has_checkpoint'])
        self.assertIsNone(plain['goal'])
        self.assertIn('Keep the blue setting', plain['last_operator']['text'])
        self.assertTrue(plain['last_operator']['reference'].startswith('op-'))
        self.assertTrue(by_id['fxr-huge']['next'].endswith('…[cut]'))
        self.assertIsNone(self.adoption('fxr-asking'))
        human = self.run_cli('resume', '--candidates', **asking).stdout
        self.assertIn('9 recorded other session(s)', human)
        self.assertIn('Export reports safely', human)
        self.assertIn('No valid checkpoint recorded.', human)
        self.assertNotIn('FXRESUME-ANSWER-fxr-old-task', human)
        selected = self.resumed('--adopt', 'claude', oldest['session_id'], **asking)
        self.assertTrue(selected['adopted'])
        self.assertIn('Add CSV output', selected['checkpoint']['text'])
        adoption = self.adoption('fxr-asking')
        self.assertEqual(adoption['from_session_id'], oldest['session_id'])
        self.assertEqual(self.resumed('--candidates', **asking), listed)
        self.assertEqual(self.adoption('fxr-asking'), adoption)
        for extra in (('--adopt', 'claude'), ('fxr-old-task',), ('--all-projects',)):
            self.run_cli('resume', '--candidates', *extra, exits=2, **asking)
        self.assertEqual(self.adoption('fxr-asking'), adoption)

    def test_candidates_distinguish_incomplete_records_and_empty_discovery(self):
        self._session_with_no_checkpoint('fxr-partial', '2026-01-01')
        self.run_cli('import')
        with store.open_project_db(self.repo, self.env) as db:
            store.mark_import_incomplete(db, 'claude', 'fxr-partial', 1)
        with mock.patch.dict(os.environ, self.env, clear=True), chdir(self.repo), \
                mock.patch.object(session_recall, '_refresh', return_value={
                    'timed_out': True, 'claude': {'files_unreadable': 2}}):
            recorded = io.StringIO()
            with redirect_stdout(recorded):
                session_recall.recall_main(['resume', '--candidates', '--json'])
            data = json.loads(recorded.getvalue())
            self.assertTrue(data['import_incomplete'])
            self.assertTrue(data['candidates'][0]['import_incomplete'])
            self.assertEqual(data['unreadable_files'], 2)
            with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'fxr-partial'}):
                empty = io.StringIO()
                with redirect_stdout(empty):
                    session_recall.recall_main(['resume', '--candidates', '--json'])
            self.assertEqual(json.loads(empty.getvalue()), {
                'candidates': [], 'import_incomplete': True, 'unreadable_files': 2,
            })

    def test_the_asking_session_is_excluded_by_its_clients_own_variable(self):
        self._session_with_checkpoint('fxr-older', '2026-01-01', _block())
        self._session_with_checkpoint('fxr-newer', '2026-01-02', _block())
        conn = store.open_project_db(self.repo, self.env)
        try:
            at = 1767398400.0  # 2026-01-03, the newest of the three
            store.upsert_session(conn, 'agy', 'agy-asking', str(self.repo), 'cli', 'fixture-model', at, at)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.resumed()['session_id'], 'agy-asking')
        data = self.resumed(ANTIGRAVITY_CONVERSATION_ID='agy-asking', CLAUDE_CODE_SESSION_ID='fxr-newer')
        self.assertEqual((data['session_id'], data['others']), ('fxr-older', []))

    def test_a_session_without_a_valid_checkpoint_is_chosen_when_it_is_the_newest(self):
        # The operator worked without ever running /ai-new, then cleared: an older session's
        # stale hand-off must not take its place, nor may a quoted, unfilled template.
        self._session_with_checkpoint('fxr-stale', '2026-01-01', _block(next_='FXRESUME-STALE-NEXT'))
        self._session_with_checkpoint('fxr-quoted', '2026-01-08', _block(*['...'] * 7))
        self._session_with_no_checkpoint('fxr-fresh', '2026-01-09')
        for asking, chosen, message in (('fxr-none', 'fxr-fresh', 'FXRESUME-PLAIN-fxr-fresh'),
                                        ('fxr-fresh', 'fxr-quoted', 'FXRESUME-AFTER-fxr-quoted')):
            with self.subTest(chosen):
                out = self.run_cli('resume', CLAUDE_CODE_SESSION_ID=asking).stdout
                primary, _, footer = out.partition('Other recent sessions')
                self.assertIn(f'claude/{chosen}\n', primary)
                self.assertIn('No valid checkpoint recorded', primary)
                self.assertIn(message, primary)
                self.assertNotIn('FXRESUME-STALE-NEXT', primary)
                self.assertIn('FXRESUME-STALE-NEXT', footer)

    def test_a_running_session_is_chosen_only_when_every_other_one_is_running(self):
        self._session_with_checkpoint('fxr-stopped', '2026-01-01', _block())
        self._session_with_checkpoint('fxr-running', '2026-01-09', _block())
        (self.claude_home / 'sessions').mkdir()
        (self.claude_home / 'sessions' / 'proc.json').write_text(
            json.dumps({'pid': os.getpid(), 'sessionId': 'fxr-running'}), encoding='utf-8')
        self.assertEqual(self.resumed()['session_id'], 'fxr-stopped')
        self.assertEqual(self.resumed(CLAUDE_CODE_SESSION_ID='fxr-stopped')['session_id'], 'fxr-running')

    def test_a_session_is_found_by_name_or_by_the_start_of_its_id(self):
        self._session_with_checkpoint('fxr-first-0001', '2026-01-01', _block())
        self._rename('fxr-first-0001', 'my plan')
        self._session_with_checkpoint('fxr-other-0001', '2026-01-02', _block())
        self._rename('fxr-other-0001', 'FIXTURE-LONG-NAME-NOT-AN-ID')
        self._session_with_checkpoint('fxr-other-0002', '2026-01-03', _block())
        for words, chosen in ((('my', 'plan'), 'fxr-first-0001'),
                              (('FIXTURE-LONG-NAME-NOT-AN-ID',), 'fxr-other-0001'),
                              (('fxr-firs',), 'fxr-first-0001')):
            with self.subTest(words):
                self.assertEqual(self.resumed(*words)['session_id'], chosen)
        # Seven characters are too few for an id, so they are read as a name nobody has.
        out = self.run_cli('resume', 'fxr-fir')
        self.assertIn("No other session of this project is named 'fxr-fir'.", out.stdout)
        self.assertIn('Check the session name or ID, or run `recall resume`', out.stdout)
        self.assertEqual(self.resumed('fxr-fir')['message'], "No other session of this project is named 'fxr-fir'.")
        ambiguous = self.run_cli('resume', 'fxr-other', exits=1)
        self.assertIn('fxr-other-0001', ambiguous.stderr)
        self.assertIn('fxr-other-0002', ambiguous.stderr)

    def test_an_exact_id_match_wins_over_a_longer_ids_prefix_collision(self):
        # A token that is itself one session's whole id, and also a leading prefix of a
        # DIFFERENT, longer session id, must resolve to the exact match -- never the
        # ambiguous-prefix refusal a plain prefix search would raise for two candidates.
        self._session_with_checkpoint('fxr-exact-0001', '2026-01-01', _block(next_='FXRESUME-EXACT-NEXT'))
        self._session_with_checkpoint('fxr-exact-0001-longer', '2026-01-02', _block(next_='FXRESUME-LONGER-NEXT'))
        self.assertEqual(self.resumed('fxr-exact-0001')['session_id'], 'fxr-exact-0001')

    def test_a_name_survives_a_rebuild(self):
        self._session_with_checkpoint('fxr-named', '2026-01-01', _block())
        self._rename('fxr-named', 'FIXTURE-REBUILD-NAME')
        for rebuild in (False, True):
            importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=rebuild)
            conn = store.open_project_db(self.repo, self.env)
            try:
                row = store.find_session_by_name(conn, 'FIXTURE-REBUILD-NAME')
            finally:
                conn.close()
            self.assertEqual(row and row['session_id'], 'fxr-named', f'rebuild={rebuild}')

    def test_resume_by_name_after_clear_copied_the_title_to_the_asking_session(self):
        # Milestone review 1, finding 2's own reproduction: after /clear, Claude Code copies the
        # cleared session's own custom-title into the NEW session's file (native probes,
        # "Operator-given name" caveat) -- the asking session then carries the SAME name and
        # the newest last_at. The query must still find the OLDER session with that name, not
        # report that no session has it just because the newest match is excluded.
        self._session_with_checkpoint('fxr-old-named', '2026-01-01', _block(next_='FXRESUME-OLD-NAMED-NEXT'))
        self._rename('fxr-old-named', 'FX-COPIED-NAME')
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
        out = self.run_cli('resume', 'FX-COPIED-NAME', CLAUDE_CODE_SESSION_ID='fxr-new-asking')
        self.assertIn('fxr-old-named', out.stdout)
        self.assertIn('FXRESUME-OLD-NAMED-NEXT', out.stdout)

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
        return self.run_cli('slice', 'after-compaction', '--client', 'claude', '--session', session_id,
                            CLAUDE_CODE_SESSION_ID='fxa-not-asking').stdout

    def test_adopt_records_that_the_asking_session_works_from_the_one_found(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block(constraints='FXADOPT-RULE keep it'))
        asking = {'CLAUDE_CODE_SESSION_ID': 'fxa-asking'}
        plain = self.run_cli('resume', 'fxa-source', **asking).stdout
        self.assertIn('FXADOPT-RULE', plain)
        self.assertNotIn('adopted', self.resumed('fxa-source', **asking))
        self.assertIsNone(self.adoption('fxa-asking'), 'nothing is recorded without the flag')
        adopted = self.run_cli('resume', '--adopt', 'claude', 'fxa-source', **asking).stdout
        # The flag adds one closing line and nothing else.
        self.assertEqual(adopted, plain + '\n(Recorded: this session (claude/fxa-asking) works from '
                                          'claude/fxa-source.)\n')
        row = self.adoption('fxa-asking')
        self.assertEqual((row['from_client'], row['from_session_id']), ('claude', 'fxa-source'))
        self.assertEqual(row['project_root'], str(paths.project_worktree_info(self.repo)[0]))
        # What the record is for: the asking session's text after a compaction carries that
        # hand-off, named with the session it comes from.
        text = self.after_compaction_text('fxa-asking')
        self.assertIn('Hand-off this session works from (written by claude/fxa-source; '
                      '`recall resume fxa-source` prints it whole):', text)
        self.assertIn('FXADOPT-RULE keep it', text)

    def test_the_latest_adoption_wins_and_lasts_until_the_project_is_forgotten(self):
        self._session_with_checkpoint('fxa-first', '2026-01-01', _block(constraints='FXADOPT-FIRST'))
        self._session_with_checkpoint('fxa-second', '2026-01-02', _block(constraints='FXADOPT-SECOND'))
        self.resumed('--adopt', 'claude', 'fxa-first', CLAUDE_CODE_SESSION_ID='fxa-asking')
        self.assertEqual(self.adoption('fxa-asking')['from_session_id'], 'fxa-first')
        # With no name, the session recorded is the one that recency found.
        data = self.resumed('--adopt', 'claude', CLAUDE_CODE_SESSION_ID='fxa-asking')
        self.assertIs(data['adopted'], True)
        self.assertIn('claude/fxa-second', data['adoption_note'])
        latest = self.adoption('fxa-asking')
        self.assertEqual(latest['from_session_id'], 'fxa-second')
        self.run_cli('import', '--rebuild')
        self.assertEqual(self.adoption('fxa-asking'), latest)
        text = self.after_compaction_text('fxa-asking')
        self.assertIn('FXADOPT-SECOND', text)
        self.assertNotIn('FXADOPT-FIRST', text)
        self.run_cli('forget', '--yes')
        self.assertIsNone(self.adoption('fxa-asking'))

    def test_adopt_reads_only_claude_codes_own_session_variable(self):
        # A shell can hold another client's variable, which does not name the asking session.
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block(constraints='FXADOPT-RULE'))
        out = self.run_cli('resume', '--adopt', 'claude', 'fxa-source', CODEX_THREAD_ID='fxa-codex-thread').stdout
        self.assertIn('FXADOPT-RULE', out)  # the resume itself is unaffected
        self.assertEqual(out.splitlines()[-1],
                         '(No adoption recorded: CLAUDE_CODE_SESSION_ID is not set, so the asking session '
                         'is not known.)')
        catalog = store.open_catalog_db(self.env)
        try:
            self.assertEqual(catalog.execute('SELECT COUNT(*) FROM adoptions').fetchone()[0], 0)
        finally:
            catalog.close()
        refused = self.run_cli('resume', '--adopt', 'codex', exits=2, CLAUDE_CODE_SESSION_ID='fxa-asking')
        self.assertIn('--adopt', refused.stderr)

    def test_a_session_cannot_adopt_itself(self):
        self._session_with_checkpoint('fxa-source', '2026-01-01', _block())
        plain = self.run_cli('resume', 'fxa-source', CLAUDE_CODE_SESSION_ID='fxa-source')
        self.assertIn('No other session', plain.stdout)
        out = self.run_cli('resume', '--adopt', 'claude', 'fxa-source', CLAUDE_CODE_SESSION_ID='fxa-source')
        self.assertIn('No other session', out.stdout)
        self.assertEqual(out.stdout.rstrip().splitlines()[-1], '(No adoption recorded: no session was found.)')
        self.assertIsNone(self.adoption('fxa-source'))
        as_json = self.run_cli('--json', 'resume', '--adopt', 'claude', 'fxa-source', CLAUDE_CODE_SESSION_ID='fxa-source')
        payload = json.loads(as_json.stdout)
        self.assertEqual((payload['found'], payload['adopted']), (False, False))


class AdoptionCatalogTests(unittest.TestCase):
    """The catalog's own record of an adoption: one row per adopting session, read per project,
    and moved with its project when the catalog re-keys one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {'PA2S_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}
        self.catalog = store.open_catalog_db(self.env)
        self.addCleanup(self.catalog.close)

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
        self._previous_env = {name: os.environ.get(name) for name in ('HOME', 'CODEX_HOME', 'PA2S_HOME')}
        os.environ['HOME'] = str(self.fake_home)
        os.environ['CODEX_HOME'] = str(self.fake_codex_home)
        os.environ['PA2S_HOME'] = str(self.fake_kit_home)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for name, value in self._previous_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _write_config_toml(self, body):
        (self.fake_codex_home / 'config.toml').write_text(body, encoding='utf-8')

    def _register_codex(self):
        (self.fake_kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        self.assertEqual(register.main(['on', 'codex']), 0)

    def _todo(self):
        return register.state()['codex']['todo']

    def _entry(self, event, extra=''):
        return f'[hooks.state."{register.codex_hooks_path()}:{event}:0:0"]\ntrusted_hash = "sha256:x"\n{extra}\n'

    def test_status_asks_for_trust_when_the_record_has_nothing_about_the_kits_hooks(self):
        self._register_codex()
        for body in (None, 'not = [valid toml', '[some_other_table]\nkey = "value"\n'):
            with self.subTest(body):
                if body is not None:
                    self._write_config_toml(body)
                self.assertTrue(any('trust the kit' in item and 'Stop' in item for item in self._todo()), self._todo())

    def test_status_reports_trust_present_once_every_registered_event_has_an_entry(self):
        self._register_codex()
        self._write_config_toml(''.join(map(self._entry, ('stop', 'session_end', 'session_start'))))
        self.assertTrue(any('trust present' in item for item in self._todo()), self._todo())
        self.assertFalse(any('trust the kit' in item or 'disabled' in item for item in self._todo()), self._todo())

    def test_status_names_the_disabled_event_and_the_one_never_trusted(self):
        self._register_codex()
        self._write_config_toml(self._entry('stop', 'enabled = false\n') + self._entry('session_start'))
        untrusted = next(item for item in self._todo() if 'trust the kit' in item)
        disabled = next(item for item in self._todo() if 'disabled' in item)
        self.assertIn('SessionEnd', untrusted)
        self.assertNotIn('Stop', untrusted)
        self.assertIn('Stop', disabled)
        self.assertNotIn('SessionStart', disabled)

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


if __name__ == '__main__':
    unittest.main()
