"""Core memory tests: origin rule, importer idempotency/rebuild, and the recall CLI.

Fixtures below are invented (text, identifiers, paths); none come from a real session.
"""
import atexit
import contextlib
import datetime
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'shared'), str(ROOT / 'shared/scripts'), str(ROOT / 'tests')]

from memory import origin, importer, store, match, paths, register, slices, claude_reader, checkpoint, opencode, codex_reader  # noqa: E402
import memory.accounting as accounting  # noqa: E402
from memory.reader import session_file  # noqa: E402
import session_recall  # noqa: E402
import session_scan  # noqa: E402
from test_memory_opencode_reader import SCHEMA  # noqa: E402 (the reader fixture's own real-shaped schema)

CLI = ROOT / 'shared/scripts/session_recall.py'
# `slice startup` and `slice after-compaction` give their own import a second or so of wall-clock
# time, which an overloaded machine can use up before the session file is read. The limit is
# the first argument here, so a test about what the import finds lifts it (UNHURRIED) and the test
# about the limit itself sets it to run out.
LIMITED_CLI = [sys.executable, '-c',
               'import sys; sys.path.insert(0, sys.argv.pop(1)); import session_recall; '
               'session_recall.AFTER_COMPACTION_IMPORT_BUDGET = session_recall.STARTUP_REFRESH_BUDGET = '
               'float(sys.argv.pop(1)); session_recall.main()', str(CLI.parent)]
UNHURRIED = '60'
# Every store here is thrown away: on a RAM disk SQLite's syncs cost nothing.
SCRATCH = '/dev/shm' if os.access('/dev/shm', os.W_OK) else None


def _committed_repository(cache=[]):
    """One repository with one commit, made once per run and copied for each test."""
    if not cache:
        path = tempfile.mkdtemp(dir=SCRATCH)
        atexit.register(shutil.rmtree, path, ignore_errors=True)
        subprocess.run(['git', 'init', '-q', '--template=', path], check=True)
        subprocess.run(['git', '-C', path, 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        cache.append(path)
    return cache[0]


class MemoryCase(unittest.TestCase):
    """A repository, empty client homes and an empty store, all private to the test. The same
    environment is in `self.env` and in `os.environ`, because `register`, `paths.kit_home` and the
    hook entry read the latter."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.make_repo('repo')
        self.claude_home = self.base / 'claude-home'
        self.codex_home = self.base / 'codex-home'
        self.store_root = self.base / 'memory-store'
        self.kit_home = self.base / 'kit'
        for path in (self.claude_home / 'projects/-fx', self.codex_home, self.kit_home, self.base / 'home'):
            path.mkdir(parents=True)
        isolated = {'HOME': 'home', 'CLAUDE_CONFIG_DIR': 'claude-home', 'CODEX_HOME': 'codex-home',
                    'XDG_DATA_HOME': 'data', 'XDG_STATE_HOME': 'state', 'XDG_CONFIG_HOME': 'config',
                    'PA2S_MEMORY_HOME': 'memory-store', 'PA2S_HOME': 'kit'}
        patch = mock.patch.dict(os.environ, {name: str(self.base / value) for name, value in isolated.items()})
        patch.start()
        self.addCleanup(patch.stop)
        self.env = dict(os.environ)

    # -- fixtures

    def make_repo(self, name):
        repo = self.base / name
        shutil.copytree(_committed_repository(), repo, dirs_exist_ok=True)
        return repo

    def add_worktree(self, path):
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-q', '-b', 'wt-branch', str(path)], check=True)
        return path

    def remove_worktree(self, path):
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'remove', '--force', str(path)], check=True)

    def add_profile(self):
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs/.doc-profile').write_text('leaf\n')

    def activate(self, at):
        (self.kit_home / 'memory.on').write_text(at)

    def user(self, uuid, text, at='2026-01-01T00:00:00Z', sid='sid', cwd=None, headless=False, **extra):
        """A Claude Code user record: typed, or headless in its real shape (no `origin` at all)."""
        record = {'type': 'user', 'uuid': uuid, 'sessionId': sid, 'timestamp': at, 'cwd': str(cwd or self.repo),
                  'entrypoint': 'sdk-cli' if headless else 'cli', 'promptSource': 'sdk' if headless else 'typed',
                  'message': {'role': 'user', 'content': text}}
        if not headless:
            record['origin'] = {'kind': 'human'}
        return dict(record, **extra)

    def answer(self, uuid, text, at='2026-01-01T00:00:05Z', sid='sid', edits=None):
        content = [{'type': 'text', 'text': text}]
        if edits:
            content.append({'type': 'tool_use', 'id': 't1', 'name': 'Edit',
                            'input': {'file_path': str(edits), 'old_string': 'a', 'new_string': 'b'}})
        return {'type': 'assistant', 'uuid': uuid, 'sessionId': sid, 'timestamp': at,
                'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn', 'content': content}}

    def compaction(self, at='2026-01-01T00:01:00Z', sid='sid'):
        return {'type': 'system', 'subtype': 'compact_boundary', 'sessionId': sid, 'timestamp': at,
                'compactMetadata': {'trigger': 'auto', 'preTokens': 1000, 'postTokens': 200}}

    def write(self, *records, sid='sid', mode='w'):
        path = self.claude_home / 'projects/-fx' / f'{sid}.jsonl'
        with open(path, mode) as handle:
            handle.writelines(json.dumps(record) + '\n' for record in records)
        return path

    def write_history(self, *entries):
        with open(self.claude_home / 'history.jsonl', 'a') as handle:
            for index, entry in enumerate(entries):
                handle.write(json.dumps({'sessionId': 'sid', 'project': str(self.repo),
                                         'timestamp': 1700000000000 + index * 10000, **entry}) + '\n')

    def write_rollout(self, session_id, *messages, cwd=None, name=None, **meta):
        """A Codex rollout; each message is (id, role, text)."""
        day = self.codex_home / 'sessions/2026/01/01'
        day.mkdir(parents=True, exist_ok=True)
        records = [{'type': 'session_meta', 'timestamp': '2026-01-01T00:00:00Z', 'payload': {
            'id': session_id, 'session_id': session_id, 'cwd': str(cwd or self.repo),
            'source': 'cli', 'originator': 'codex_cli_rs', **meta}}]
        for index, (msg_id, role, text) in enumerate(messages, start=1):
            records.append({'type': 'response_item', 'timestamp': f'2026-01-01T00:00:{index:02d}Z', 'payload': {
                'type': 'message', 'id': msg_id, 'role': role,
                'content': [{'type': 'input_text' if role == 'user' else 'output_text', 'text': text}]}})
        path = day / f'rollout-2026-01-01T00-00-00-{name or session_id}.jsonl'
        path.write_text(''.join(json.dumps(record) + '\n' for record in records))
        return path

    def opencode_db(self, *sessions):
        """An open connection to OpenCode's database; each session is (id, time_viewed)."""
        (self.base / 'data/opencode').mkdir(parents=True)
        (self.base / 'state/opencode').mkdir(parents=True)
        conn = sqlite3.connect(str(self.base / 'data/opencode/opencode.db'))
        self.addCleanup(conn.close)
        conn.executescript(SCHEMA)
        for session_id, viewed in sessions:
            conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                         (session_id, 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 2000, viewed))
        conn.commit()
        return conn

    @staticmethod
    def opencode_row(conn, msg_id, session_id, mtype, seq, at, data):
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                     (msg_id, session_id, mtype, seq, at, json.dumps(data)))
        conn.commit()

    # -- the product

    def imp(self, root=None, client='claude', **options):
        return importer.import_project(root or self.repo, env=self.env, clients=[client], **options)[client]

    def cli(self, *args, **options):
        return subprocess.run([sys.executable, str(CLI), *args],
                              **{'cwd': str(self.repo), 'text': True, 'capture_output': True, 'env': self.env, **options})

    def cli_out(self, *args, **options):
        result = self.cli(*args, **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def limited_cli(self, seconds, *args):
        result = subprocess.run([*LIMITED_CLI, seconds, *args], cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def query(self, sql, *args, root=None):
        """Runs one statement on a project's store and returns its rows as dictionaries."""
        with contextlib.closing(store.open_project_db(root or self.repo, self.env)) as conn:
            rows = [dict(row) for row in conn.execute(sql, args)]
            conn.commit()
        return rows

    def column(self, sql, *args, root=None):
        return [next(iter(row.values())) for row in self.query(sql, *args, root=root)]

    def catalog(self, sql, *args):
        with contextlib.closing(store.open_catalog_db(self.env)) as conn:
            rows = [dict(row) for row in conn.execute(sql, args)]
            conn.commit()
        return rows


class OriginRuleTests(unittest.TestCase):
    def test_envelope_and_markers_are_kit(self):
        for tag in ('pa2s-memory', 'mrcall-kit-memory'):
            origin_, rule = origin.classify(f'<{tag} kind="startup">\nx\n</{tag}>',
                                             1.0, None, None, True, False)
            self.assertEqual((origin_, rule), ('kit', 'envelope-or-marker'))
        for prefix in ('PA2S', 'AI_KIT'):
            origin_, _ = origin.classify(f'{prefix}_SUPERVISION_EVENT abc\nbody', 1.0, None, None, True, False)
            self.assertEqual(origin_, 'kit')


class PasteMatchTests(unittest.TestCase):
    def test_codex_skill_mention_markdown_link_matches_the_bare_rollout_form(self):
        history_entry = '[$fxskill](/home/u/.agents/skills/fxskill/SKILL.md) do the FIXTURE-TASK now'
        rollout_text = '$fxskill do the FIXTURE-TASK now'
        self.assertTrue(match.matches(history_entry, rollout_text))


class ImporterFixtureTests(MemoryCase):
    """Fixtures shaped like real records of each class the plan's verification 4 names,
    with invented identifiers, paths and text."""

    def setUp(self):
        super().setUp()
        self.session_path = self.write(
            self.user('inj-1', 'FIXTURE-ENVIRONMENT-DUMP: tool definitions follow', isMeta=True),
            self.user('op-1', 'FIXTURE-OPERATOR-MESSAGE-GAMMA-7 please check the widget', '2026-01-01T00:01:00Z',
                      turnOrigin=True, turnPosition={'turnIndex': 0}),
            self.answer('asst-1', 'FIXTURE-ANSWER-DELTA-9 checked, all good', '2026-01-01T00:01:05Z'),
            self.user('sdk-1', 'FIXTURE-HEADLESS-PROMPT-ZZ', '2026-01-01T00:04:00Z', headless=True,
                      turnOrigin=True, turnPosition={'turnIndex': 1}))

    def test_origin_classes_and_an_unchanged_file_is_not_read_again(self):
        self.assertEqual(self.imp()['files_scanned'], 1)
        rows = {row['msg_id']: row for row in self.query('SELECT * FROM messages')}
        self.assertEqual({key: row['origin'] for key, row in rows.items()},
                         {'inj-1': 'client', 'op-1': 'operator', 'sdk-1': 'unknown'})
        self.assertIsNotNone(rows['op-1']['reference'])
        self.assertEqual(self.column("SELECT final_answer FROM turns WHERE turn_id='op-1'"),
                         ['FIXTURE-ANSWER-DELTA-9 checked, all good'])
        again = self.imp()
        self.assertEqual((again['files_scanned'], again['files_skipped']), (0, 1))

    def test_import_stats_count_only_records_new_to_the_store(self):
        first = self.imp()
        self.assertGreater(first['messages_added'], 0)
        self.assertGreater(first['turns_added'], 0)
        self.write(self.compaction('2026-01-01T00:05:00Z'),
                   self.user('op-2', 'FIXTURE-OPERATOR-MESSAGE-NEW please check again', '2026-01-01T00:06:00Z',
                             turnOrigin=True, turnPosition={'turnIndex': 2}),
                   self.answer('asst-2', 'FIXTURE-ANSWER-NEW ok', '2026-01-01T00:06:05Z'), mode='a')
        # Two turns: the one still open when the first read ended, and op-2's own, whose answer
        # says it ended. A session's last turn does not wait for another to be stored.
        added = ('messages_added', 'turns_added', 'compactions_added')
        second, third = self.imp(), self.imp()
        self.assertEqual([second[key] for key in added], [1, 2, 1])
        self.assertEqual([third[key] for key in added], [0, 0, 0])


class HistoryOnlySessionTests(MemoryCase):
    """A Claude Code session whose own file is gone, or never held what was typed, known through
    the prompt history that survives it."""

    def test_session_known_only_through_history_is_imported(self):
        self.write_history(
            {'sessionId': 'gone-1', 'display': 'FIXTURE-GONE-ONE please check'},
            {'sessionId': 'gone-1', 'display': 'FIXTURE-GONE-TWO thanks'},
            {'sessionId': 'gone-other', 'project': str(self.make_repo('other')), 'display': 'FIXTURE-ELSEWHERE'})
        stats = self.imp()
        self.assertEqual((stats['sessions_added'], stats['messages_added']), (1, 2))
        self.imp()  # nothing new: no duplicate rows
        rows = self.query('SELECT * FROM messages')
        self.assertEqual(sorted(row['text'] for row in rows), ['FIXTURE-GONE-ONE please check', 'FIXTURE-GONE-TWO thanks'])
        for row in rows:
            self.assertEqual((row['session_id'], row['origin'], row['origin_rule']),
                             ('gone-1', 'operator', 'history-only-session'))
            self.assertIsNotNone(row['reference'])

    def test_repeated_claude_prompts_keep_legacy_keys_after_transcript_removal(self):
        text = 'FIXTURE-REPEAT-UPGRADE check'
        path = self.write(self.user('m0', text), self.user('m1', text, '2026-01-01T00:01:00Z'))
        self.write_history({'display': text}, {'display': text})
        self.imp()
        expected = [('m0', importer._reference('claude', 'sid', f'hist:{text}')),
                    ('m1', importer._reference('claude', 'sid', f'hist:{text}:1'))]
        stored = 'SELECT msg_id, reference FROM messages ORDER BY at, rowid'
        self.assertEqual([tuple(row.values()) for row in self.query(stored)], expected)
        path.unlink()
        self.assertEqual(self.imp()['messages_added'], 0)
        self.assertEqual([tuple(row.values()) for row in self.query(stored)], expected)

    def test_a_builtin_command_the_file_never_held_is_recovered_in_its_own_project_only(self):
        """The client writes a typed prompt to the session file and a built-in command only to its
        prompt history. One typed with arguments is an operator message; a bare one and shell-mode
        input are not. Discovery walks every project's files, so the recovery must check the
        project itself: other repositories' stores used to receive these rows."""
        self.write(self.user('m1', 'FIXTURE-WITHCMD-ONE please remember'))
        self.write_history({'display': 'FIXTURE-WITHCMD-ONE please remember'}, {'display': '/model FIXTURE-opus'},
                           {'display': '/compact'}, {'display': '!ls -la'}, {'display': 'FIXTURE-DRAFT never sent'})
        self.assertEqual(self.imp()['messages_added'], 2)
        self.imp()  # nothing new: no duplicate rows
        rows = {row['text']: row for row in self.query('SELECT * FROM messages')}
        self.assertEqual(self.column('SELECT count(*) FROM messages'), [2])
        self.assertEqual(rows['FIXTURE-WITHCMD-ONE please remember']['msg_id'], 'm1')
        recovered = rows['/model FIXTURE-opus']
        self.assertEqual((recovered['origin'], recovered['origin_rule']), ('operator', 'built-in-command-history-only'))
        self.assertIsNotNone(recovered['reference'])
        other = self.make_repo('other')
        self.assertEqual(self.imp(other)['messages_added'], 0)
        self.assertEqual(self.query('SELECT 1 FROM messages', root=other), [])


class ScopeTests(MemoryCase):
    def test_two_repositories_stay_separate_and_all_projects_sees_both(self):
        other = self.make_repo('repo-b')
        self.write(self.user('a-1', 'FIXTURE-REPO-A-TOKEN', sid='ses-a'), sid='ses-a')
        self.write(self.user('b-1', 'FIXTURE-REPO-B-TOKEN', sid='ses-b', cwd=other), sid='ses-b')
        self.imp()
        self.imp(other)
        self.assertEqual(self.column('SELECT text FROM messages'), ['FIXTURE-REPO-A-TOKEN'])
        out = self.cli_out('--all-projects', 'FIXTURE-REPO')
        self.assertIn('FIXTURE-REPO-A-TOKEN', out)
        self.assertIn('FIXTURE-REPO-B-TOKEN', out)

    def test_a_relative_edit_path_is_resolved_in_the_sessions_directory_not_the_importers(self):
        other = self.make_repo('repo-b')
        self.write(self.user('r1', 'FIXTURE-RELPATH-EDIT edit relative', cwd=other),
                   self.answer('ra1', 'done', edits='relative/f.txt'))
        previous = os.getcwd()
        os.chdir(self.repo)  # the importer runs from a DIFFERENT project than the session's
        try:
            self.imp()
        finally:
            os.chdir(previous)
        self.assertEqual(self.query('SELECT 1 FROM messages'), [])

    def test_project_path_is_resolved_to_its_repositorys_main_worktree(self):
        """`--project` used to take its path literally, so a subdirectory or a linked worktree got
        a separate, empty store. The OpenCode plugin and doc-check both pass it."""
        nested = self.repo / 'nested/deeper'
        nested.mkdir(parents=True)
        for path in (nested, self.add_worktree(self.base / 'linked')):
            self.cli_out('--project', str(path), 'status')
            slugs = [found.name for found in (self.store_root / 'projects').glob('*.sqlite')]
            self.assertEqual(len(slugs), 1, slugs)
            self.assertTrue(slugs[0].startswith('repo-'), slugs)

    def test_a_path_outside_any_repository_is_refused_not_given_its_own_empty_store(self):
        (self.base / 'not-a-repo').mkdir()
        result = self.cli('--project', str(self.base / 'not-a-repo'), 'status')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not inside a Git repository', result.stderr)
        self.assertEqual(list(self.store_root.glob('projects/*.sqlite')), [])


class LedgerConsultationTests(MemoryCase):
    def test_a_message_the_supervision_ledger_knows_is_the_kits_and_the_ledger_is_only_read(self):
        """`ledger.Ledger(path)` opens read-write and takes a write lock to create its schema: too
        much for a hook that needs one SELECT on a live ledger."""
        sys.path.insert(0, str(ROOT / 'shared/supervision'))
        import ledger
        path = self.base / 'ledger.sqlite3'
        account = ledger.Ledger(path)
        account.record('evt-known-1', 'sid', 'notice', str(self.repo))
        account.close()
        before = path.stat()
        body = 'FIXTURE-SUPERVISOR-NOTICE'
        self.write(self.user('peer-1', f'<cross-session-message from-name="x">{body}</cross-session-message>',
                             origin={'kind': 'peer', 'msg_id': 'evt-known-1', 'body': body}))
        with mock.patch.dict(os.environ, PA2S_SUPERVISION_LEDGER=str(path)):
            self.imp()
        self.assertEqual(self.column('SELECT origin FROM messages'), ['kit'])
        after = path.stat()
        self.assertEqual((after.st_mtime_ns, after.st_size), (before.st_mtime_ns, before.st_size))
        self.assertEqual([found.name for found in self.base.glob('ledger.sqlite3*')], ['ledger.sqlite3'])


class RepeatedPromptAndPasteReferenceTests(MemoryCase):
    """Stable references: a repeated prompt, and two pastes with the same surrounding text, each
    keep their own reference — the same before and after the session file is deleted, and
    nothing gets stored twice (verifier reproduction e_refs.py, reran against this fix)."""

    def test_repeated_prompt_and_pastes_keep_distinct_stable_references(self):
        paste = ('Look at this:\n\n<pasted_content id="ab12">\n{} line one\nline two\n'
                 '</pasted_content id="ab12">\n\nwhat do you think')
        records = [self.user('u0', paste.format('FXPASTEBODY'), '2026-11-01T00:00:00Z'),
                   self.user('u1', 'FXCONT continue', '2026-11-01T00:01:00Z'),
                   self.user('u2', 'FXOTHER something else', '2026-11-01T00:02:00Z'),
                   self.user('u3', 'FXCONT continue', '2026-11-01T00:03:00Z'),
                   self.user('u4', paste.format('FXPASTETWO'), '2026-11-01T00:04:00Z')]
        for record in records:
            del record['promptSource']  # only the prompt history says who wrote these
        path = self.write(*records)
        placeholder = 'Look at this:\n[Pasted text #1 +2 lines]\nwhat do you think'
        self.write_history(
            {'display': placeholder, 'pastedContents': {'1': {'id': 1, 'content': 'FXPASTEBODY line one\nline two'}}},
            {'display': 'FXCONT continue'}, {'display': 'FXOTHER something else'}, {'display': 'FXCONT continue'},
            {'display': placeholder, 'pastedContents': {'1': {'id': 1, 'contentHash': 'deadbeef'}}})
        self.imp()
        stored = 'SELECT msg_id, reference, origin, incomplete, text FROM messages'
        before = {row['msg_id']: row for row in self.query(stored)}
        references = {row['reference'] for row in before.values()}
        self.assertEqual({row['origin'] for row in before.values()}, {'operator'})
        self.assertEqual(len(references - {None}), 5, 'five messages, five references')
        self.assertEqual(before['u4']['incomplete'], 0, 'the session file still held this paste in full')

        # A second store that never saw the file: only the prompt history is left.
        path.unlink()
        self.env['PA2S_MEMORY_HOME'] = str(self.base / 'memory-store-2')
        self.imp()
        after = {row['reference']: row for row in self.query(stored)}
        self.assertEqual(set(after), references)
        self.assertEqual({row['origin'] for row in after.values()}, {'operator'})
        lost = after[before['u4']['reference']]
        self.assertEqual(lost['incomplete'], 1, 'the body is lost: the history kept only its hash')
        self.assertIn('[Pasted text #1', lost['text'])


class StartupAndAfterCompactionSliceTests(MemoryCase):
    """UTF-8 byte bounds, the operator-only closing exchange, and "no store, creates nothing"."""

    def setUp(self):
        super().setUp()
        self.activate('1000')

    def _typed(self, index, text):
        return self.user(f'u{index}', text, f'2026-01-01T00:{index // 60:02d}:{index % 60:02d}Z')

    def test_no_store_yet_answers_none_and_creates_nothing(self):
        result = slices.startup_slice(self.repo, self.env)
        self.assertIsNone(result)
        self.assertFalse(Path(self.env['PA2S_MEMORY_HOME']).exists())
        self.assertEqual(slices.after_compaction_slice(self.repo, 'claude', 'nope', self.env), '')
        self.assertFalse(Path(self.env['PA2S_MEMORY_HOME']).exists())

    def test_startup_member_stays_within_the_utf8_bound_with_many_multibyte_open_messages(self):
        self.write(*[self._typed(index, f'FXOPEN{index:02d} ' + 'é€漢' * 40) for index in range(60)])
        self.imp()
        result = slices.startup_slice(self.repo, self.env)
        self.assertLessEqual(result['bytes'], slices.STARTUP_BOUND)
        self.assertEqual(result['bytes'], len(result['text'].encode('utf-8')))
        self.assertGreater(result['remaining_bytes'], 0)

    def test_closing_exchange_is_the_last_operator_message_never_an_injected_one(self):
        self.write(self.user('c1', 'FXCLOSEOP real operator'), self.answer('ca', 'FXCLOSEANSWER'),
                   self.user('c2', 'FXCLOSEINJ skill body injected', '2026-01-01T00:01:00Z', isMeta=True))
        self.imp()
        text = slices.startup_slice(self.repo, self.env)['text']
        self.assertIn('FXCLOSEOP', text)
        self.assertIn('FXCLOSEANSWER', text)
        self.assertNotIn('FXCLOSEINJ', text)
        # The text is labelled as a record, so that the next session does not act on it.
        self.assertIn('record', text.lower())
        self.assertIn('not a request', text.lower())

    def test_the_asking_sessions_own_open_message_and_closing_exchange_are_excluded(self):
        self.write(self.user('o1', 'FXOLDERCLOSE older session closing', sid='solder'),
                   self.answer('oa', 'FXOLDERANSWER', sid='solder'), sid='solder')
        self.write(self.user('n1', 'FXNEWESTOWN the asking session own prompt', '2026-01-02T00:00:00Z', sid='snewest'),
                   sid='snewest')
        self.imp()
        everything = slices.startup_slice(self.repo, self.env)
        self.assertIn('FXNEWESTOWN', everything['text'])
        self.assertEqual(everything['open_total'], 2)
        filtered = slices.startup_slice(self.repo, self.env, exclude={('claude', 'snewest')})
        self.assertIn('FXOLDERCLOSE', filtered['text'])
        self.assertIn('FXOLDERANSWER', filtered['text'])
        self.assertNotIn('FXNEWESTOWN', filtered['text'])
        self.assertEqual(filtered['open_total'], 1)

    def test_after_compaction_bounds_a_single_huge_message_with_a_cut_mark_and_reference(self):
        self.write(self._typed(0, 'FXAFTHUGE ' + 'y' * 12000))
        self.imp()
        text = slices.after_compaction_slice(self.repo, 'claude', 'sid', self.env)
        self.assertLessEqual(len(text.encode('utf-8')), slices.AFTER_COMPACTION_BOUND)
        self.assertIn('FXAFTHUGE', text)
        self.assertIn('op-', text)  # the cut message's own reference stays visible

    def test_after_compaction_bound_holds_with_hundreds_of_short_messages(self):
        # The body is joined by a blank line, two bytes a message: counting it as one let the
        # text pass the bound once enough short messages filled it.
        self.write(*[self._typed(index, f'FXM{index:04d} é') for index in range(1000)])
        self.imp()
        text = slices.after_compaction_slice(self.repo, 'claude', 'sid', self.env)
        self.assertLessEqual(len(text.encode('utf-8')), slices.AFTER_COMPACTION_BOUND)
        # Short failure messages on purpose: the text under test is eight kilobytes long.
        self.assertTrue('FXM0999' in text, 'the newest message is missing')
        self.assertFalse('FXM0000 ' in text, 'the oldest message was kept')
        self.assertTrue('left out' in text and 'recall' in text, 'what was left out is not counted')

    def test_after_compaction_bound_holds_with_a_checkpoint_larger_than_the_bound(self):
        self.write(self._typed(0, 'FXCKPMSG keep the constraint'))
        self.imp()
        self.query("INSERT INTO checkpoints(client, session_id, at, text, turn_id) VALUES('claude', 'sid', 2000.0, ?, 't')",
                   '## Hand-off\n- Goal: g\n- Constraints: c\n- Decided: d\n- Rejected: r\n'
                   '- State: FXCKPHEAD ' + '漢' * 6000 + '\n- Next: n\n- Ask: a')
        text = slices.after_compaction_slice(self.repo, 'claude', 'sid', self.env)
        self.assertLessEqual(len(text.encode('utf-8')), slices.AFTER_COMPACTION_BOUND)
        self.assertTrue('FXCKPMSG' in text, 'the operator message was crowded out')
        self.assertTrue('FXCKPHEAD' in text, 'the checkpoint was dropped instead of cut')


class TypedCommandTests(unittest.TestCase):
    def test_an_envelope_with_arguments_reads_as_what_was_typed(self):
        envelope = ('<command-message>probe</command-message>\n<command-name>/probe</command-name>\n'
                    '<command-args>alpha beta</command-args>')
        self.assertEqual(session_scan.command_as_typed(envelope), ('/probe alpha beta', True))

    def test_a_bare_envelope_has_no_arguments(self):
        envelope = '<command-message>probe</command-message>\n<command-name>/probe</command-name>'
        self.assertEqual(session_scan.command_as_typed(envelope), ('/probe', False))
        empty = envelope + '\n<command-args></command-args>'
        self.assertEqual(session_scan.command_as_typed(empty), ('/probe', False))

    def test_ordinary_text_is_not_a_command(self):
        self.assertIsNone(session_scan.command_as_typed('please run /probe alpha'))


class HookEntryTests(MemoryCase):
    """A hook always exits 0, accepts every command `recall on` registers, and creates a store
    only where the repository carries the harness profile."""

    def run_hook(self, *args, stdin='{}', **options):
        return self.cli('hook', *args, input=stdin, **options)

    def test_every_registered_command_reaches_the_entry_and_only_precompact_prints(self):
        # Through a shell, as a client runs it: the command ends in `; exit 0`, which would hide a
        # refused argument from the exit code, so the hook log is what shows one here.
        self.add_profile()
        register.recall_entry().symlink_to(CLI)
        payload = json.dumps({'session_id': 'sid', 'cwd': str(self.repo), 'source': 'startup',
                              'transcript_path': str(self.base / 'nonexistent.jsonl')})
        for client, events in (('claude', register.events('claude')), ('codex', register.CODEX_EVENTS)):
            for event in events:
                with self.subTest(client=client, event=event):
                    result = subprocess.run(['sh', '-c', register.command(event, client)], cwd=str(self.repo),
                                            input=payload, text=True, capture_output=True, env=self.env)
                    self.assertEqual((result.returncode, result.stderr), (0, ''))
                    prints = client == 'claude' and event == 'PreCompact'
                    self.assertEqual(result.stdout, slices.compaction_instructions() + '\n' if prints else '')
                    self.assertFalse((self.store_root / 'hook.log').exists())
        self.assertEqual({row['client'] for row in self.catalog('SELECT client FROM findings')}, {'claude', 'codex'},
                         'the calls must have reached the import of the session file')

    def test_hook_command_exits_0_even_when_the_entry_point_is_missing(self):
        """An interrupted uninstall leaves the registered command pointing at nothing: `python3`
        fails before any code of the kit runs, and only the command's own `; exit 0` keeps the
        client from being blocked."""
        self.assertFalse(register.recall_entry().exists())
        result = subprocess.run(['sh', '-c', register.command('Stop', 'claude')], cwd=str(self.repo),
                                input='{}', text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_malformed_call_exits_0_prints_nothing_and_is_logged(self):
        # Claude Code and Codex read a nonzero exit as "keep working" and loop on it.
        for args, stdin in ((['Stop'], '{}'), (['--client', 'claude'], '{}'),
                            (['Stop', '--client', 'claude'], 'not json at all {{{')):
            with self.subTest(args=args, stdin=stdin):
                shutil.rmtree(self.store_root, ignore_errors=True)
                result = self.run_hook(*args, stdin=stdin)
                self.assertEqual((result.returncode, result.stdout), (0, ''), result.stderr)
                self.assertEqual(slices.recent_hook_failures(self.env), 1)
        unknown = self.run_hook('NotARealEvent', '--client', 'claude', stdin=json.dumps({'cwd': str(self.repo)}))
        self.assertEqual((unknown.returncode, unknown.stdout), (0, ''), unknown.stderr)

    def test_hook_log_and_store_root_are_owner_only_whatever_the_callers_umask_is(self):
        self.assertEqual(self.run_hook(preexec_fn=lambda: os.umask(0o022)).returncode, 0)
        self.assertEqual(oct(self.store_root.stat().st_mode & 0o777), oct(0o700))
        self.assertEqual(oct((self.store_root / 'hook.log').stat().st_mode & 0o777), oct(0o600))

    def test_only_a_repository_with_the_harness_profile_gets_a_store(self):
        path = self.write(self.user('u1', 'FXPROFILE hello'))
        payload = json.dumps({'session_id': 'sid', 'cwd': str(self.repo), 'transcript_path': str(path)})
        calls = [(['hook', 'Stop', '--client', 'claude'], payload),
                 (['--project', str(self.repo), 'import', '--client', 'opencode', '--session', 'sid'], None)]
        calls += [(['--project', str(self.repo), 'slice', 'after-compaction', '--client', client, '--session', 'sid'], None)
                  for client in ('claude', 'codex', 'opencode')]
        for args, stdin in calls:
            with self.subTest(args=args):
                shutil.rmtree(self.store_root, ignore_errors=True)
                out = self.cli_out(*args, input=stdin).strip()
                self.assertIn(out, ('', "{'opencode': {}}"))
                self.assertFalse(self.store_root.exists())
        self.add_profile()
        for args, stdin in calls[:2]:
            with self.subTest(args=args, profile=True):
                shutil.rmtree(self.store_root, ignore_errors=True)
                self.cli_out(*args, input=stdin)
                self.assertTrue(paths.project_db_path(self.repo, self.env, ensure=False).exists())


class BrokenMemoryPackageHookTests(MemoryCase):
    def test_a_hook_whose_memory_package_cannot_load_exits_0_and_raises_the_health_advisory(self):
        """A partial copy-mode install fails before the hook's own `try` starts. The fallback log
        line imports nothing of the package, and carries the timestamp the advisory counts by."""
        shutil.copy2(CLI, self.kit_home / 'recall')
        shutil.copytree(ROOT / 'shared/memory', self.kit_home / 'memory')
        (self.kit_home / 'memory/importer.py').write_text('this is not valid python (')
        result = subprocess.run([sys.executable, str(self.kit_home / 'recall'), 'hook', 'Stop', '--client', 'claude'],
                                cwd=str(self.repo), input='{}', text=True, capture_output=True, env=self.env)
        self.assertEqual((result.returncode, result.stdout), (0, ''), result.stderr)
        self.assertIn('could not load the memory package', (self.store_root / 'hook.log').read_text())
        warnings = slices.startup_health(self.repo, self.env)
        self.assertTrue(any('1 hook failure' in item and 'recall status' in item for item in warnings), warnings)


class ActivationTests(MemoryCase):
    """The activation time (`memory.on`) and the per-client record of `recall on` and `recall off`."""

    def install_entry(self):
        register.recall_entry().write_text('#!/usr/bin/env python3\n')

    def test_a_message_after_the_real_iso_activation_flag_starts_open(self):
        # Read back as "now", the flag left every message `imported` and none `open`.
        register.write_flag(dry_run=False)
        after = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + 5))
        self.write(self.user('u1', 'FXAFTERACT hello', after))
        self.imp()
        self.assertEqual(self.column('SELECT state FROM messages'), ['open'])

    def test_a_second_write_flag_call_keeps_the_first_activation_time(self):
        # A client activated days later must not turn what came in between into `imported`.
        self.activate('2026-01-01T00:00:00+00:00\n')
        register.write_flag(dry_run=False)
        self.assertEqual((self.kit_home / 'memory.on').read_text(), '2026-01-01T00:00:00+00:00\n')

    def test_dry_run_writes_nothing(self):
        register.write_flag(dry_run=True)
        register.record_activated_clients(['claude'], dry_run=True)
        register.seed_activated_clients(dry_run=True)
        self.assertEqual(list(self.kit_home.iterdir()), [])

    def test_clearing_a_client_records_it_as_explicitly_off_not_absent(self):
        register.record_activated_clients(['claude', 'opencode'], dry_run=False)
        register.clear_activated_clients(['opencode'], dry_run=False)
        recorded = register.read_activated_clients()
        self.assertEqual(recorded, {'claude': True, 'opencode': False})
        self.assertIn('opencode', recorded, 'an explicit off must stay a recorded entry, never revert to absent')

    def test_an_already_present_entry_is_never_overwritten_by_a_seed(self):
        register.clear_activated_clients(['opencode'], dry_run=False)  # explicit False, opencode present
        register.seed_activated_clients()
        self.assertEqual(register.read_activated_clients().get('opencode'), False)

    def test_recall_on_one_client_seeds_the_others_too(self):
        """`main()` calls `seed_activated_clients` before processing its own targets, so a bare
        `recall on claude` leaves codex and opencode with a real, decided entry too -- never
        absent -- from their own current (both unregistered) state."""
        self.install_entry()
        self.assertEqual(register.main(['on', 'claude']), 0)
        recorded = register.read_activated_clients()
        self.assertEqual(recorded, {'claude': True, 'codex': False, 'opencode': False, 'agy': False})

    def test_a_first_seed_never_loses_a_concurrent_recall_on(self):
        """Milestone review 3 (2026-12-09), N3 (the reviewer's own unreproduced race): a
        first-ever seed and an explicit `recall on X` each read, modify and write the whole
        record; without `_locked_activated_clients`, a seed that READ before the explicit call's
        own write but WROTE after it would silently overwrite that write with stale data. Forced
        here by holding `seed_activated_clients`'s own lock open across a real, concurrent
        `record_activated_clients` call running in another thread -- which must BLOCK, not
        interleave -- and checking the explicit write survives either order."""
        self.install_entry()
        register.activated_clients_path().write_text('{}', encoding='utf-8')
        real_read_json = register.read_json
        seed_is_holding_the_lock = threading.Event()
        calls = {'count': 0}

        def delayed_read_json(path):
            value = real_read_json(path)
            if path == register.activated_clients_path():
                calls['count'] += 1
                if calls['count'] == 2:
                    # Call 1 is `seed_activated_clients`'s own OUTER, pre-lock
                    # `read_activated_clients()` check; call 2 is its READ inside the lock it
                    # is now holding -- pausing exactly there, and nowhere earlier, forces the
                    # concurrent `recall on claude` below to attempt its own acquire WHILE the
                    # seed still holds it, which is the race this test exists to rule out.
                    seed_is_holding_the_lock.set()
                    time.sleep(0.3)
            return value

        other_thread_finished = threading.Event()

        def run_explicit_on():
            seed_is_holding_the_lock.wait(timeout=5)
            register.record_activated_clients(['claude'], dry_run=False)
            other_thread_finished.set()

        thread = threading.Thread(target=run_explicit_on)
        thread.start()
        try:
            register.read_json = delayed_read_json
            register.seed_activated_clients()
        finally:
            register.read_json = real_read_json
        thread.join(timeout=5)
        self.assertTrue(other_thread_finished.is_set(), 'the explicit recall on must have run to completion')
        self.assertEqual(register.read_activated_clients().get('claude'), True,
                         'the explicit recall on must survive the concurrent first seed')


class OpenCodeEmptyMessageFindingTests(MemoryCase):
    def test_only_a_moved_text_field_is_a_finding_not_a_blank_one(self):
        """A user record with no `text` key means the format changed. A blank one is ordinary: 4 of
        1061 real records are."""
        conn = self.opencode_db(('ses', 5000))
        conn.row_factory = sqlite3.Row
        for seq, data in enumerate([{'text': 'FIXTURE-REAL-TEXT'}, {'text': '', 'time': 1000}, {'content': 'FIXTURE-MOVED'}]):
            self.opencode_row(conn, f'msg_{seq}', 'ses', 'user', seq, 1000 + seq, data)
        entry = session_file(str(self.base / 'data/opencode/opencode.db'), 'opencode', 'ses', working_dir=str(self.repo))
        result = opencode.read_session(entry, None, handle=conn)
        self.assertEqual([message.text for message in result.messages], ['FIXTURE-REAL-TEXT', '', ''])
        self.assertEqual([finding.kind for finding in result.findings], ['empty-message'])
        self.assertIn('msg_2', result.findings[0].detail)


class AbsoluteUnparsableLineNumberingTests(unittest.TestCase):
    """Milestone review 3 (2026-12-09), finding 2's own first half: an unparsable line's own
    `detail` used to carry a line number relative to the READ that found it, not to the file,
    so the SAME physical bad line got a DIFFERENT `detail` depending on how much of the file
    had already been read -- and two SEPARATE calls that each happen to find their own bad line
    at the same relative position recorded the SAME `detail` string, which `store.
    record_finding`'s own de-duplication then collapsed into one row, undercounting. Verified
    directly against `session_scan.scan_claude_session` and `codex_reader.read_session`, across
    two SEPARATE calls each seeing only its own new lines -- never relying on a multi-line
    pretty-printed record's own internal structure, which would mask this across-call bug."""

    def test_claude_scanner_numbers_a_second_calls_bad_line_from_the_whole_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sess.jsonl'
            path.write_text(
                json.dumps({'type': 'user', 'uuid': 'u1', 'timestamp': '2026-01-01T00:00:00Z',
                           'message': {'role': 'user', 'content': 'first'}}) + '\n'
                + 'not json at all\n'
                + json.dumps({'type': 'user', 'uuid': 'u2', 'timestamp': '2026-01-01T00:01:00Z',
                             'message': {'role': 'user', 'content': 'second'}}) + '\n',
                encoding='utf-8')
            state = session_scan.claude_fresh_state(path, memory=True)
            state, _ended, _messages = session_scan.scan_claude_session(path, state, memory=True)
            first_call_detail = state['_findings'][0]['detail']
            self.assertEqual(first_call_detail, 'line 2')

            with open(path, 'a', encoding='utf-8') as handle:
                handle.write('also not json\n')
                handle.write(json.dumps({'type': 'user', 'uuid': 'u3', 'timestamp': '2026-01-01T00:02:00Z',
                                        'message': {'role': 'user', 'content': 'third'}}) + '\n')
            state, _ended, _messages = session_scan.scan_claude_session(path, state, memory=True)
            second_call_detail = state['_findings'][0]['detail']
            # Absolute: line 4 in the whole file (1 user, 1 bad, 1 user, 1 bad), never "line 1"
            # again (the bug: relative to this second call's own 2 new lines, the bad one sits
            # at the same position within its own read as the first call's did).
            self.assertEqual(second_call_detail, 'line 4')
            self.assertNotEqual(second_call_detail, first_call_detail)

    def test_codex_reader_numbers_a_second_calls_bad_line_from_the_whole_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'rollout-fx.jsonl'
            session_meta = json.dumps({'timestamp': '2026-01-01T00:00:00Z', 'type': 'session_meta',
                                       'payload': {'id': 'sess-fx', 'cwd': '/fx', 'cli_version': '0.175.0'}})
            path.write_text(session_meta + '\n' + 'not json at all\n', encoding='utf-8')
            entry = session_file(str(path), 'codex', 'sess-fx')
            result = codex_reader.read_session(entry, None)
            self.assertEqual(result.findings[0]['detail'], 'line 2')

            with open(path, 'a', encoding='utf-8') as handle:
                handle.write(session_meta + '\n')
                handle.write('also not json\n')
            result = codex_reader.read_session(entry, result.cursor)
            self.assertEqual(result.findings[0]['detail'], 'line 4')


class RegistrationTests(MemoryCase):
    """What `recall on` writes to a client's own settings, and what `recall status` reads back."""

    def test_codex_hooks_are_written_and_read_under_codex_home(self):
        self.assertTrue(register.mutate_json('codex', enable=True, dry_run=False))
        self.assertTrue((self.codex_home / 'hooks.json').exists())
        self.assertEqual(register.registered_events('codex'), set(register.CODEX_EVENTS))
        self.assertEqual(register.state()['codex']['registered_events'], sorted(register.CODEX_EVENTS))

    def test_an_old_form_registration_is_not_enabled_until_it_is_registered_again(self):
        # The owned command with no `; exit 0` and no timeout, as an older version wrote it.
        settings = register.settings_path('claude')
        settings.parent.mkdir(parents=True)
        self.assertEqual(register.active_clients(), [])
        settings.write_text(json.dumps({'hooks': {'Stop': [{'hooks': [
            {'type': 'command', 'command': f'python3 "{register.recall_entry()}" hook Stop --client claude'}]}]}}))
        self.assertIn('Stop', register.registered_events('claude'))
        self.assertNotIn('Stop', register.current_events('claude'))
        status = register.state()['claude']
        self.assertFalse(status['enabled'])
        self.assertTrue(any('older form' in item and 'recall on claude' in item for item in status['todo']), status)

        register.mutate_json('claude', enable=True, dry_run=False)
        self.assertEqual(register.current_events('claude'), set(register.events('claude')))
        status = register.state()['claude']
        self.assertEqual((status['enabled'], status['todo']), (True, []))
        self.assertEqual(register.active_clients(), ['claude'])

    def test_refresh_upgrades_a_stale_command_and_removes_a_retired_event(self):
        """Review round 2, finding 2 (still true after
        docs/briefs/2026-12-17-retire-automatic-checkpoint.md retired `PostToolUse`): `register.py
        on CLIENT` upgrades everything, including removing a group under an event this version no
        longer registers; `refresh_registered_commands` does the SAME two things -- upgrade a
        stale command/timeout under an event still expected, and remove a kit-owned group under
        an event that is not -- without touching a foreign hook on that same retired event."""
        register.mutate_json('claude', enable=True, dry_run=False)
        settings = register.settings_path('claude')
        before_raw = json.loads(settings.read_text())

        # Downgrade Stop's own command, as if it were stale, and seed a leftover kit-owned
        # `PostToolUse` group (as an older install, before the retirement, would have left one)
        # alongside a foreign hook on that same event.
        for group in before_raw['hooks']['Stop']:
            for hook in group.get('hooks', []):
                if register.is_owned_command(hook.get('command')):
                    hook['command'] = f'python3 "{register.recall_entry()}" hook Stop --client claude'
                    hook.pop('timeout', None)
        before_raw['hooks']['PostToolUse'] = [
            {'hooks': [{'type': 'command', 'command': register.command('PostToolUse', 'claude')}]},
            {'hooks': [{'type': 'command', 'command': 'echo not-ours'}]},
        ]
        settings.write_text(json.dumps(before_raw))

        changed = register.refresh_registered_commands('claude', False)
        self.assertTrue(changed)
        after_raw = json.loads(settings.read_text())
        stop_hook = next(h for g in after_raw['hooks']['Stop'] for h in g['hooks']
                         if register.is_owned_command(h.get('command')))
        self.assertEqual(stop_hook['command'], register.command('Stop', 'claude'))
        self.assertEqual(stop_hook['timeout'], register.GENERIC_HOOK_TIMEOUT_SECONDS)
        self.assertEqual(after_raw['hooks']['PostToolUse'],
                         [{'hooks': [{'type': 'command', 'command': 'echo not-ours'}]}],
                         'the retired kit-owned PostToolUse group must be gone, the foreign one untouched')

    def test_recall_on_drops_the_kits_retired_posttooluse_hook_and_keeps_a_foreign_one(self):
        foreign = {'hooks': [{'type': 'command', 'command': 'echo not-ours'}]}
        path = register.settings_path('claude')
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'hooks': {'PostToolUse': [
            {'hooks': [{'type': 'command', 'command': register.command('PostToolUse', 'claude')}]}, foreign]}}))
        register.mutate_json('claude', enable=True, dry_run=False)
        self.assertEqual(json.loads(path.read_text())['hooks']['PostToolUse'], [foreign])
        registered = register.registered_events('claude')
        self.assertLessEqual({'Stop', 'SessionStart', 'PreCompact'}, registered)
        self.assertNotIn('PostToolUse', registered)


class CommandOutputTests(MemoryCase):
    """What the reading commands print: a citable `op-` reference, a readable time, a clear answer
    when there is nothing."""

    def setUp(self):
        super().setUp()
        self.write(self.user('u1', 'FXCITE hello', '2026-01-02T03:04:05Z'))

    def test_search_cites_a_reference_and_a_readable_time_and_show_prints_the_message(self):
        for args in (['FXCITE'], ['--operator', 'FXCITE']):
            out = self.cli_out(*args)
            self.assertIn('FXCITE hello', out)
            self.assertIn('2026-01-02', out)
            self.assertNotIn('locator', out)
        reference = next(line.split()[0] for line in out.splitlines() if line.startswith('op-'))
        shown = self.cli_out('show', reference)
        self.assertIn('FXCITE hello', shown)
        self.assertNotIn("{'reference'", shown)
        self.assertNotIn("'turn_id':", shown)

    def test_session_shows_a_readable_time_and_says_when_an_id_is_unknown(self):
        out = self.cli_out('session')
        self.assertIn('FXCITE hello', out)
        self.assertIn('2026-01-02', out)
        self.assertNotIn('1767', out)  # the epoch seconds of that day start with 1767
        self.assertIn('No operator messages', self.cli_out('session', 'no-such-session-id'))

    def test_open_lists_what_came_after_activation_and_says_when_there_is_nothing(self):
        self.assertIn('No open operator messages.', self.cli_out('open'))
        shutil.rmtree(self.store_root)
        self.activate('2020-01-01T00:00:00+00:00')
        out = self.cli_out('open')
        self.assertIn('2026-01-02', out)
        self.assertNotIn('1767', out)

    def test_help_routes_do_not_load_memory_or_create_a_store(self):
        installed = self.kit_home / 'recall'
        shutil.copyfile(CLI, installed)
        commands = ('search', 'session', 'resume', 'show', 'open', 'reconcile', 'status',
                    'import', 'accounting', 'forget', 'hook', 'slice', 'on', 'off')
        top_level = [('-h',), ('--help',), ('help',), ('--json', 'help'),
                     (f'--project={self.repo}', '--help')]
        for args in top_level:
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, str(installed), *args], cwd=self.base,
                                        text=True, capture_output=True, env=self.env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, '')
                for command in commands:
                    self.assertIn(command, result.stdout)
                self.assertIn('recall search help', result.stdout)
        for command in commands:
            for flag in ('-h', '--help'):
                with self.subTest(command=command, flag=flag):
                    result = subprocess.run([sys.executable, str(installed), command, flag], cwd=self.base,
                                            text=True, capture_output=True, env=self.env)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, '')
                    self.assertIn(f'usage: recall {command}', result.stdout)
                    self.assertIn('Example: recall', result.stdout)
        self.assertEqual(list(self.kit_home.iterdir()), [installed])
        self.assertFalse(self.store_root.exists())

    def test_explicit_search_help_still_searches_and_multiword_implicit_search_is_retained(self):
        self.write(self.user('u2', 'help me find the prior direction'), mode='a')
        self.assertIn('help me find the prior direction', self.cli_out('search', 'help'))
        self.assertIn('help me find the prior direction', self.cli_out('help', 'direction'))
        self.assertIn('help me find the prior direction', self.cli_out(f'--project={self.repo}', 'search', 'help'))

    def test_usage_errors_are_refused(self):
        self.assertEqual(self.cli().returncode, 2)
        result = self.cli('search', '--context', '-1', 'FXCITE')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--context', result.stderr)


class RecallStatusDeliverableTests(MemoryCase):
    """`recall status` reports each client's own retention of session files (read from its settings,
    never changed), the last import and the hook log."""

    def status(self):
        return json.loads(self.cli_out('--json', 'status'))

    def test_status_reports_retention_last_import_and_hook_log(self):
        self.write(self.user('u1', 'FXSTATUS hello'))
        self.store_root.mkdir()
        (self.store_root / 'hook.log').write_text('claude Stop boom-1\nclaude Stop boom-2\n')
        payload = self.status()
        retention = {client: payload['activation'][client]['retention'] for client in ('claude', 'codex', 'opencode')}
        self.assertEqual([retention[client]['deletes_sessions'] for client in retention], [True, False, False])
        self.assertEqual((retention['claude']['cleanup_period_days'], retention['claude']['default']), (30, True))
        self.assertIsNotNone(payload['last_import_at'])
        self.assertEqual(payload['hook_log']['failure_count'], 2)
        self.assertEqual(payload['hook_log']['recent'], ['claude Stop boom-1', 'claude Stop boom-2'])

    def test_human_status_formats_counts_and_actions_without_raw_dictionaries(self):
        self.write(self.user('u1', 'FXSTATUS hello'))
        (self.kit_home / 'recall').touch()
        self.store_root.mkdir()
        (self.store_root / 'hook.log').write_text('claude Stop boom-1\nclaude Stop boom-2\n')
        output = self.cli_out('status')
        self.assertIn('Messages by client, origin and state:', output)
        self.assertIn('operator / imported: 1', output)
        self.assertIn('Findings: 0', output)
        self.assertIn('Valid checkpoints: none recorded', output)
        self.assertIn('Automatic memory registration:', output)
        self.assertIn('claude: installed; not fully enabled', output)
        self.assertIn('Retention: 30 days (default)', output)
        self.assertIn('recall on claude', output)
        self.assertIn('Hook log: 2 failures recorded', output)
        self.assertIn('claude Stop boom-2', output)
        self.assertIn('Last import: 20', output)
        self.assertNotIn("{'", output)
        self.assertNotIn('FXSTATUS hello', output)
        self.assertEqual(self.status()['counts'], {'claude': {'operator': {'imported': 1}}})

    def test_retention_reads_a_configured_cleanup_period_not_the_default(self):
        (self.base / 'home/.claude').mkdir()
        (self.base / 'home/.claude/settings.json').write_text(json.dumps({'cleanupPeriodDays': 7}))
        retention = self.status()['activation']['claude']['retention']
        self.assertEqual((retention['cleanup_period_days'], retention['default']), (7, False))


class HistoryOnlyProjectResolutionCacheTests(MemoryCase):
    """`_history_only_sessions` asks a reader for a project (a `git` subprocess) once per distinct
    path, not once per session: 1,615 real sessions sharing a few directories took 5.6 s."""

    def run_sessions(self, count, **options):
        root, asked = str(self.repo), []

        def history_project(entry):
            asked.append(entry.project)
            return root if entry.project == root else None

        history = {f'sess-{index}': [(SimpleNamespace(project=root if index % 2 == 0 else '/somewhere/else', at=1700000000.0 + index,
                                                      text=f'FIXTURE-TEXT {index}', incomplete=False), 0, f'norm-{index}')]
                   for index in range(count)}
        catalog, project_db = store.open_catalog_db(self.env), store.open_project_db(self.repo, self.env)
        with contextlib.closing(catalog), contextlib.closing(project_db):
            result = importer._history_only_sessions(SimpleNamespace(history_project=history_project), 'claude',
                                                     project_db, catalog, root, history, set(), **options)
        return result['sessions_added'], asked

    def test_project_resolution_is_memoized_by_project_string(self):
        added, asked = self.run_sessions(20)
        self.assertEqual(added, 10)
        self.assertEqual(sorted(asked), sorted({str(self.repo), '/somewhere/else'}))

    def test_a_past_deadline_stops_the_loop_without_raising(self):
        self.assertEqual(self.run_sessions(4, deadline=time.monotonic() - 1)[0], 0)


class OpenCodeRunPromptOriginTests(MemoryCase):
    """OpenCode origin: a `run` prompt that happens to equal an unsent draft in the text-only
    prompt history is not the operator's — the history has no session to scope the match to, so
    without this gate a `run`/headless session's own message would wrongly borrow a TUI draft's
    coincidental textual match."""

    def test_run_session_message_equal_to_an_unsent_tui_draft_stays_unknown(self):
        conn = self.opencode_db(('run1', None))
        self.opencode_row(conn, 'm1', 'run1', 'user', 0, 1000, {'text': 'FXDRAFTTEXT never sent in the tui'})
        (self.base / 'state/opencode/prompt-history.jsonl').write_text(
            json.dumps({'text': 'FXDRAFTTEXT never sent in the tui'}) + '\n')
        self.imp(client='opencode')
        self.assertEqual(self.column('SELECT origin FROM messages'), ['unknown'])

    def test_rebuild_after_the_live_history_rotates_the_entry_away_keeps_origin_and_reference(self):
        """OpenCode's own prompt history keeps 50 entries. A message matched to one of them keeps
        its origin and reference across a rebuild after that entry is gone: both when the fresh
        pass alone would call it `unknown`, and when the session started after activation, so that
        the fresh pass calls it `operator` under another reference."""
        conn = self.opencode_db(('tui1', 1500))
        self.opencode_row(conn, 'm1', 'tui1', 'user', 0, 1000, {'text': 'FXROTATE-KEEP important text'})
        history = self.base / 'state/opencode/prompt-history.jsonl'
        stored = ('SELECT m.origin, m.origin_rule, m.reference, s.origin AS found_as, s.is_operator, '
                  's.reference AS found_under FROM messages m JOIN search s ON s.locator = ?')
        for activated in (False, True):
            with self.subTest(activated=activated):
                shutil.rmtree(self.store_root, ignore_errors=True)
                if activated:
                    self.activate('0\n')
                history.write_text(json.dumps({'text': 'FXROTATE-KEEP important text'}) + '\n')
                self.imp(client='opencode')
                before = self.query(stored, 'opencode:tui1:msg:m1')
                self.assertEqual(before[0]['origin'], 'operator')
                self.assertIsNotNone(before[0]['reference'])
                history.write_text(''.join(json.dumps({'text': f'FXUNRELATED-{index}'}) + '\n' for index in range(50)))
                self.imp(client='opencode', rebuild=True)
                after = self.query(stored, 'opencode:tui1:msg:m1')
                if activated:  # the rule may be the one the fresh pass used; the identity may not
                    del before[0]['origin_rule'], after[0]['origin_rule']
                self.assertEqual(after, before)

    def test_started_after_activation_uses_the_sessions_true_first_message_not_the_batch(self):
        # The interface's prompt history keeps 50 entries, so a message missing from it is the
        # operator's only in a session that started after activation. m2 is read after
        # activation, in a session that started before it; m3's session started after.
        conn = self.opencode_db(('tui2', 1500), ('tui3', 1500))
        self.opencode_row(conn, 'm1', 'tui2', 'user', 0, 1000, {'text': 'FXSTARTED-FIRST before activation'})
        self.imp(client='opencode')
        self.activate('1.05')  # in seconds, between OpenCode's 1000 and 1100 milliseconds
        self.opencode_row(conn, 'm2', 'tui2', 'user', 1, 1100, {'text': 'FXSTARTED-SECOND after activation'})
        self.opencode_row(conn, 'm3', 'tui3', 'user', 0, 1100, {'text': 'FXSTARTED-NEW after activation'})
        self.imp(client='opencode')
        self.assertEqual(self.column('SELECT origin FROM messages ORDER BY msg_id'), ['unknown', 'unknown', 'operator'])


class InjectedTextIsNeverTheOperatorsTests(MemoryCase):
    """Verification 4: per client, one record of each injected class (instruction dump, environment
    context, skill body, task notification, cross-session message, supervision envelope) and one
    per envelope kind memory itself writes. None is stored as the operator's."""

    ENVELOPES = {f'env-kind-{kind}': f'<pa2s-memory kind="{kind}">\nFXM-{kind}\n</pa2s-memory>'
                 for kind in origin.ENVELOPE_KINDS}

    def origins(self):
        return {row['msg_id']: row['origin'] for row in self.query('SELECT msg_id, origin FROM messages')}

    def test_claude(self):
        records = []
        for uuid in ('inst-1', 'env-1', 'skill-1'):  # real `isMeta` records carry no `origin`: never a message
            record = self.user(uuid, f'FXM-{uuid} text the client injected', isMeta=True)
            del record['origin'], record['entrypoint'], record['promptSource']
            records.append(record)
        records.append(self.user('task-1', 'FXM-TASK-NOTIFICATION the subagent finished', promptSource='system',
                                 origin={'kind': 'task-notification'}))
        records.append(self.user('peer-1', '<cross-session-message from-name="x">FXM-PEER</cross-session-message>',
                                 origin={'kind': 'peer', 'msg_id': 'evt-unknown-1', 'body': 'FXM-PEER'}))
        records.append(self.user('sup-1', 'PA2S_SUPERVISION_NOTICE {"event_id": "fxm-notice-1"}'))
        records += [self.user(uuid, text) for uuid, text in self.ENVELOPES.items()]
        self.write(*records)
        self.imp()
        self.assertEqual(self.origins(), {'task-1': 'inter-agent', 'peer-1': 'inter-agent', 'sup-1': 'kit',
                                          **dict.fromkeys(self.ENVELOPES, 'kit')})

    def test_codex(self):
        # A subagent's task is marked `user.text` like a typed message: a stated limit, `unknown`.
        kinds = {'instr-1': ('agents_md.instructions', 'client'), 'skill-1': ('skills.selected_skill_instructions', 'client'),
                 'env-1': ('environments.environment_context', 'client'), 'task-1': ('user.text', 'unknown')}
        texts = {msg_id: f'FXM-CODEX-{msg_id}' for msg_id in kinds}
        texts['cross-1'] = 'PA2S_SUPERVISION_MESSAGE {"event_id": "fxm-cross-1"}'
        texts['sup-1'] = 'PA2S_SUPERVISOR_EVENT {"event_id": "fxm-sup-1"}'
        texts.update(self.ENVELOPES)
        # The after-compaction text reaches Codex as a role=developer record, never a message.
        developer = 'env-kind-after-compaction'
        path = self.write_rollout('01afxmatrixcodex00000000000000000a',
                                  *[(msg_id, 'developer' if msg_id == developer else 'user', text) for msg_id, text in texts.items()])
        records = [json.loads(line) for line in path.read_text().splitlines()]
        for record in records[1:]:
            kind = kinds.get(record['payload']['id'], ('user.text',))[0]
            record['payload']['content'][0]['type'] = 'input_text'
            record['payload']['internal_chat_message_metadata_passthrough'] = {'content_item_kinds': [kind]}
        path.write_text(''.join(json.dumps(record) + '\n' for record in records))
        self.imp(client='codex')
        self.assertEqual(self.origins(), {msg_id: kinds.get(msg_id, (None, 'kit'))[1] for msg_id in texts if msg_id != developer})

    def test_opencode(self):
        # Instructions, environment and skills are rows of another type there, never a message.
        conn = self.opencode_db(('ses', None))
        rows = [('system', 'sys-1', 'FXM-OC-DUMP'), ('skill', 'skill-1', 'FXM-OC-SKILL-BODY')]
        rows += [('user', msg_id, text) for msg_id, text in self.ENVELOPES.items()]
        for seq, (mtype, msg_id, text) in enumerate(rows):
            self.opencode_row(conn, msg_id, 'ses', mtype, seq, 1000 + seq, {'text': text})
        self.imp(client='opencode')
        self.assertEqual(self.origins(), dict.fromkeys(self.ENVELOPES, 'kit'))


class HeadlessPromptOriginTests(MemoryCase):
    def test_before_activation_the_prompt_history_tells_typed_from_headless(self):
        typed = self.user('c1', 'FXCLOSE-TYPED this matches the history')
        del typed['promptSource']
        self.write(typed, self.user('c2', 'FXCLOSE-OTHER a headless message in the same session', headless=True))
        self.write_history({'display': 'FXCLOSE-TYPED this matches the history'})
        self.imp()
        self.assertEqual(self.column('SELECT origin FROM messages ORDER BY msg_id'), ['operator', 'unknown'])

    def test_after_activation_a_headless_prompt_or_command_is_unknown_and_never_open(self):
        # Claude Code writes a complete prompt history, so no match means not typed.
        self.activate('2020-01-01T00:00:00+00:00')
        command = ('<command-message>ops</command-message>\n<command-name>/ops</command-name>\n'
                   '<command-args>FXHEADLESSCMD run now</command-args>')
        self.write(self.user('c1', 'FXCLOSE-HEADLESS-AFTER-ACTIVATION', headless=True), self.user('c2', command, headless=True))
        self.imp()
        rows = self.query('SELECT origin, state FROM messages')
        self.assertEqual([row['origin'] for row in rows], ['unknown', 'unknown'])
        self.assertNotIn('open', [row['state'] for row in rows])


class ReconcileStateTests(MemoryCase):
    def setUp(self):
        super().setUp()
        self.write(self.user('r1', 'FXRECONCILE-NOTHING please note this'), self.user('r2', 'FXRECONCILE-TO please file this'))
        self.imp()
        self.first, self.second = self.column('SELECT reference FROM messages ORDER BY msg_id')

    def states(self):
        return [tuple(row.values()) for row in self.query('SELECT state, reconciled_to FROM messages ORDER BY msg_id')]

    def test_nothing_and_to_store_their_own_state(self):
        self.cli_out('reconcile', self.first, '--nothing')
        self.cli_out('reconcile', self.second, '--to', 'docs/example.md')
        self.assertEqual(self.states(), [('nothing-durable', None), ('reconciled', 'docs/example.md')])

    def test_a_refused_call_changes_nothing(self):
        for args, reason in (([], 'exactly one'), (['--to', 'docs/x.md', '--nothing'], 'exactly one'),
                             (['op-doesnotexist0', '--to', 'docs/y.md'], 'not an operator message')):
            with self.subTest(args=args):
                result = self.cli('reconcile', self.first, *args)
                self.assertEqual(result.returncode, 1)
                self.assertIn(reason, result.stderr)
                self.assertEqual(self.states(), [('imported', None), ('imported', None)])


class AccountingClassesTests(MemoryCase):
    def test_four_history_entry_kinds_each_land_in_their_own_class(self):
        """Codex's history keeps a draft cleared before sending, which only the rollout tells from
        a sent prompt."""
        session_id, sent = '01afxaccounting0000000000000000000a', 'FXACCOUNT-SENT this one reaches the session'
        self.write_rollout(session_id, ('m1', 'user', sent), ('a1', 'assistant', 'FXACCOUNT-ANSWER'))
        (self.codex_home / 'history.jsonl').write_text(''.join(
            json.dumps({'session_id': session_id, 'ts': 1700000000 + index * 10, 'text': text}) + '\n'
            for index, text in enumerate(['/compact', '!echo FXACCOUNT-SHELL', 'FXACCOUNT-DRAFT cleared', sent])))
        self.imp(client='codex')
        classes = accounting.history_accounting(self.repo, env=self.env, clients=['codex'])['codex']['classes']
        self.assertEqual((classes['slash_or_shell'], classes['draft'], classes['matched']), (2, 1, 1), classes)


class FirstImportProgressTests(MemoryCase):
    def test_only_an_import_by_hand_with_something_to_read_reports_progress(self):
        path = self.write(self.user('p1', 'FXPROGRESS hello'))
        self.assertIn('recall import: claude', self.cli('import').stderr)
        self.assertEqual(self.cli('import').stderr, '', 'nothing new to read: silent')
        payload = json.dumps({'session_id': 'sid', 'cwd': str(self.repo), 'transcript_path': str(path)})
        # Each finds a new message to import, and says nothing about it.
        for index, (args, stdin) in enumerate(((['hook', 'Stop', '--client', 'claude'], payload),
                                               (['slice', 'startup', '--json'], None)), start=2):
            self.write(self.user(f'p{index}', f'FXPROGRESS {index}'), mode='a')
            result = self.cli(*args, input=stdin)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn(self.column('SELECT count(*) FROM messages')[0], (2, 3))  # the slice may run out of time


class OpenCodeDatabaseReadTests(MemoryCase):
    def test_a_second_message_is_imported_even_though_the_main_file_never_changes(self):
        """OpenCode writes a live session's messages to `opencode.db-wal`: the main file's inode and
        size stay the same for a whole session, so they must not decide that nothing is new."""
        conn = self.opencode_db(('swal', None))
        conn.execute('PRAGMA journal_mode=WAL')
        # The connection stays open, as a live session's does: closing it would fold the
        # write-ahead file into the main one and defeat the condition.
        self.opencode_row(conn, 'm0', 'swal', 'user', 0, 1000, {'text': 'FXWAL-FIRST hello'})
        self.imp(client='opencode')
        path = self.base / 'data/opencode/opencode.db'
        before = path.stat()
        self.opencode_row(conn, 'm1', 'swal', 'user', 1, 2000, {'text': 'FXWAL-SECOND world'})
        self.assertEqual((before.st_ino, before.st_size), (path.stat().st_ino, path.stat().st_size),
                         'the fixture must keep the main file unchanged, or this test proves nothing')
        self.imp(client='opencode')
        self.assertEqual(self.column('SELECT text FROM messages ORDER BY at'), ['FXWAL-FIRST hello', 'FXWAL-SECOND world'])

    def test_a_no_op_reimport_of_ten_sessions_opens_the_database_at_most_once(self):
        # One open per session touched the write-ahead index 221 times on a real no-op import.
        conn = self.opencode_db(*[(f'sfx{index}', 1500) for index in range(10)])
        for index in range(10):
            self.opencode_row(conn, f'm{index}', f'sfx{index}', 'user', 0, 1000, {'text': f'FXONCE-{index} hello'})
        self.imp(client='opencode')
        with mock.patch.object(opencode, '_connect_ro', side_effect=opencode._connect_ro) as opened:
            stats = self.imp(client='opencode')
        self.assertEqual(stats['files_skipped'], 10, 'this must be a genuine no-op re-import')
        self.assertLessEqual(opened.call_count, 1)


class AfterCompactionCommandTests(MemoryCase):
    def test_the_command_imports_the_session_itself_and_records_what_it_delivered(self):
        """A compaction in the middle of a turn comes before any turn-end import, so the command
        reads the session file itself. The recorded delivery is the only evidence of one on a
        client that stores the text nowhere, and `recall status` counts it."""
        self.add_profile()
        self.write(self.user('d1', 'FXCONSTRAINT keep this in mind'), self.compaction())
        out = self.limited_cli(UNHURRIED, 'slice', 'after-compaction', '--client', 'claude', '--session', 'sid')
        self.assertIn('FXCONSTRAINT', out)
        self.assertEqual(self.query('SELECT client, session_id, bytes, compaction_at FROM after_compaction_deliveries'),
                         [{'client': 'claude', 'session_id': 'sid', 'bytes': len(out.rstrip('\n').encode('utf-8')),
                           'compaction_at': self.column('SELECT at FROM compactions')[0]}])
        self.assertEqual(json.loads(self.cli_out('status', '--json'))['after_compaction_deliveries'], {'claude': 1})


class ClaudeWorkerCompactionTests(MemoryCase):
    """A Claude Code hook call whose input carries `agent_id` fires inside a subagent or an
    in-process teammate, with the lead's session id: it gets none of the lead's after-compaction
    text, records no delivery and imports nothing, and its `PreCompact` gets the worker's own
    instructions for the summary."""

    def setUp(self):
        super().setUp()
        self.add_profile()
        self.session_path = self.write(self.user('w-1', 'FXWORK-LEAD the lead was told this', sid='swork'),
                                       self.compaction(sid='swork'), sid='swork')

    def run_hook(self, event, client='claude', **extra):
        payload = {'session_id': 'swork', 'cwd': str(self.repo), 'transcript_path': str(self.session_path)}
        payload.update(extra)
        return self.cli('hook', event, '--client', client, input=json.dumps(payload))

    def deliveries(self):
        return self.column('SELECT count(*) FROM after_compaction_deliveries')[0]

    def went_past_the_gate(self):
        # The first thing a hook call does once it is not a worker's: seed the activation record.
        return (self.kit_home / 'memory-activated-clients.json').exists()

    def test_the_lead_gets_its_text_and_a_delivery_is_recorded(self):
        result = self.run_hook('SessionStart', source='compact')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('FXWORK-LEAD', result.stdout)
        self.assertEqual(self.deliveries(), 1)

    def test_a_worker_gets_nothing_imports_nothing_and_no_delivery_is_recorded(self):
        for event, extra in (('SessionStart', {'source': 'compact'}), ('Stop', {}), ('SessionEnd', {})):
            result = self.run_hook(event, agent_id='agent-1', agent_type='general-purpose', **extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '', event)
        self.assertFalse(self.went_past_the_gate())
        self.assertFalse(self.store_root.exists(), 'a worker call created the store')
        # The lead's own turn end imports the lead's session; a worker's compaction after it
        # still prints nothing and records nothing.
        self.assertEqual(self.run_hook('Stop').returncode, 0)
        again = self.run_hook('SessionStart', source='compact', agent_id='agent-1', agent_type='general-purpose')
        self.assertEqual(again.stdout, '')
        self.assertEqual(self.deliveries(), 0)

    def test_precompact_gives_each_its_own_instructions(self):
        worker = self.run_hook('PreCompact', trigger='auto', agent_id='agent-1', agent_type='general-purpose')
        self.assertEqual(worker.stdout, slices.compaction_instructions(worker=True) + '\n')
        self.assertFalse(self.went_past_the_gate())
        lead = self.run_hook('PreCompact', trigger='auto')
        self.assertEqual(lead.stdout, slices.compaction_instructions() + '\n')
        self.assertNotEqual(lead.stdout, worker.stdout)

    def test_a_session_started_as_an_agent_is_not_a_worker(self):
        # `agent_type` is also present on the main thread of a session started with `--agent`;
        # only `agent_id` marks a call made inside a subagent or teammate. An empty `agent_id`
        # marks nothing either.
        result = self.run_hook('SessionStart', source='compact', agent_type='reviewer', agent_id='')
        self.assertIn('FXWORK-LEAD', result.stdout)
        precompact = self.run_hook('PreCompact', trigger='auto', agent_type='reviewer')
        self.assertEqual(precompact.stdout, slices.compaction_instructions() + '\n')

    def test_the_gate_reads_claude_code_only(self):
        # No other client's hook input is known to carry this field; one that did is not gated.
        result = self.run_hook('SessionStart', client='codex', source='compact', agent_id='x')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.went_past_the_gate())

    def test_the_instructions_fit_the_hook_output_cap_and_name_every_field(self):
        lead, worker = slices.compaction_instructions(), slices.compaction_instructions(worker=True)
        for text in (lead, worker):
            self.assertLess(len(text), 10000)  # Claude Code's cap on a hook's output
            self.assertTrue(origin.is_kit_envelope(text))
            self.assertIn('"Working state"', text)
            self.assertNotIn('restored', text)
            # The summary is not a hand-off: nothing in the request shows the delimiters.
            self.assertNotIn(checkpoint._OPEN_DELIM, text)
            self.assertNotIn(checkpoint._CLOSE_DELIM, text)
            self.assertNotIn('CHECKPOINT', text.upper())
        for field in checkpoint.HANDOFF_FIELDS:
            self.assertIn(f'\n- {field}: ', lead)
        for name in ('Task', 'State', 'Next', 'Report'):
            self.assertIn(f'\n- {name}: ', worker)


class AfterCompactionCarriesTheWorkTests(MemoryCase):
    """What the after-compaction text carries on Claude Code beyond a session's own operator
    messages and hand-off: the hand-off a resumed session works from, and the prompts of a
    session that has no operator message. Every other client's text stays what it was."""

    BOUND = slices.AFTER_COMPACTION_BOUND
    ADOPTED = 'Hand-off this session works from (written by claude/sa; `recall resume sa` prints it whole):'
    PROMPTS = "Prompts this session was given (their origin is not established as the operator's):"

    def setUp(self):
        super().setUp()
        self.activate('1000')

    def _record(self, session_id, index, text, typed=True):
        return self.user(f'{session_id}-{index}', text, f'2026-01-01T00:{index // 60:02d}:{index % 60:02d}Z',
                         session_id, headless=not typed)

    def write_session(self, session_id, texts, typed=True):
        self.write(*[self._record(session_id, index, text, typed) for index, text in enumerate(texts)], sid=session_id)
        self.imp()

    def handoff(self, session_id, at, marker, filler='', client='claude'):
        body = (f'## Hand-off\n- Goal: g\n- Constraints: {marker}-HEAD {filler}\n- Decided: d\n- Rejected: r\n'
                f'- State: s\n- Next: n\n- Ask: {marker}-TAIL')
        self.assertTrue(checkpoint.is_valid_checkpoint(body))
        self.query('INSERT INTO checkpoints(client, session_id, at, text, turn_id) VALUES(?,?,?,?,?)',
                   client, session_id, at, body, f'turn-{at}')

    def adopt(self, session_id, from_session_id, at, project_root=None):
        with contextlib.closing(store.open_catalog_db(self.env)) as catalog:
            store.record_adoption(catalog, project_root or self.repo, 'claude', session_id, 'claude', from_session_id, at)

    def resumed(self, filler='', prompts=('/ai-resume sa',), typed=True):
        """Session `sb` works from the hand-off `sa` left before `sb` adopted it."""
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK', filler)
        self.write_session('sb', prompts, typed)
        self.adopt('sb', 'sa', 1800000100.0)

    def text(self, session_id, client='claude'):
        text = slices.after_compaction_slice(self.repo, client, session_id, self.env)
        self.assertLessEqual(len(text.encode('utf-8')), self.BOUND)
        return text

    def insert_message(self, client, session_id, text, origin_name):
        self.query('INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, origin_rule) '
                   'VALUES(?,?,?,?,?,?,?,?)', client, session_id, 'm1', 't1', 1800000000.0, text, origin_name, 'fixture')

    def test_operator_messages_and_an_own_handoff_read_exactly_as_before(self):
        self.write_session('sown', ['FXOWN first', 'FXOWN second'])
        self.handoff('sown', 1800000000.0, 'FXOWNCK')
        self.assertEqual(
            self.text('sown'),
            '<pa2s-memory kind="after-compaction">\nFXOWN first\n\nFXOWN second\n\nLatest checkpoint:\n'
            '## Hand-off\n- Goal: g\n- Constraints: FXOWNCK-HEAD \n- Decided: d\n- Rejected: r\n- State: s\n'
            '- Next: n\n- Ask: FXOWNCK-TAIL\n</pa2s-memory>')

    def test_an_own_handoff_larger_than_half_the_bound_is_still_fitted_before_the_messages(self):
        self.write_session('sbig', [f'FXBIG{index} ' + 'm' * 900 for index in range(6)])
        self.handoff('sbig', 1800000000.0, 'FXBIGCK', filler='h' * 5500)
        text = self.text('sbig')
        self.assertIn('FXBIGCK-TAIL', text, 'the own hand-off was cut although it fits')
        self.assertIn('FXBIG5', text)
        self.assertNotIn('FXBIG0 ', text)

    def test_another_clients_session_with_only_prompts_of_unknown_origin_still_gets_nothing(self):
        self.write_session('sseed', ['FXSEED creates the store'])
        for client in ('codex', 'opencode', 'agy'):
            self.insert_message(client, f'{client}-only-unknown', 'FXOTHER a prompt from a script', 'unknown')
            self.assertEqual(self.text(f'{client}-only-unknown', client=client), '', client)

    def test_an_adoption_is_read_for_claude_code_only(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK')
        self.insert_message('codex', 'sb', 'FXCODEX typed', 'operator')
        self.adopt('sb', 'sa', 1800000100.0)  # the row names client claude; a Codex session never reads it
        self.assertNotIn('FXACK', self.text('sb', client='codex'))

    def test_a_resumed_session_gets_back_the_handoff_it_works_from(self):
        self.resumed()
        text = self.text('sb')
        self.assertIn(self.ADOPTED + '\n## Hand-off', text)
        self.assertIn('FXACK-HEAD', text)
        self.assertIn('FXACK-TAIL', text)
        self.assertIn('/ai-resume sa', text)
        self.assertNotIn('Latest checkpoint:', text)
        self.assertLess(text.index(self.ADOPTED), text.index('/ai-resume sa'))

    def test_the_adopted_handoff_is_the_one_that_existed_when_it_was_adopted(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXTHEN')
        self.handoff('sa', 1800000200.0, 'FXLATER')
        self.write_session('sb', ['/ai-resume sa'])
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('FXTHEN-HEAD', text)
        self.assertNotIn('FXLATER', text)

    def test_a_later_handoff_of_its_own_takes_the_place_of_the_adopted_one(self):
        self.resumed()
        self.handoff('sb', 1800000200.0, 'FXBOWN')
        text = self.text('sb')
        self.assertIn('Latest checkpoint:\n## Hand-off', text)
        self.assertIn('FXBOWN-HEAD', text)
        self.assertNotIn('FXACK', text)

    def test_an_own_handoff_older_than_the_adoption_gives_way_to_the_adopted_one(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000050.0, 'FXACK')
        self.write_session('sb', ['/ai-resume sa'])
        self.handoff('sb', 1800000000.0, 'FXBOLD')
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('FXACK-HEAD', text)
        self.assertNotIn('FXBOLD', text)

    def test_an_adopted_session_without_a_valid_handoff_is_named_with_the_command(self):
        self.write_session('sa', ['FXA never wrote a hand-off'])
        self.write_session('sb', ['/ai-resume sa'])
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('This session works from claude/sa, which left no valid hand-off; '
                      '`recall resume sa` prints what it holds.', text)
        self.assertIn('/ai-resume sa', text)

    def test_an_adopted_session_without_a_handoff_leaves_the_sessions_own_handoff_in_place(self):
        self.write_session('sa', ['FXA never wrote a hand-off'])
        self.write_session('sb', ['/ai-resume sa'])
        self.handoff('sb', 1800000000.0, 'FXBOWN')
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('This session works from claude/sa, which left no valid hand-off', text)
        self.assertIn('Latest checkpoint:\n## Hand-off', text)
        self.assertLess(text.index('/ai-resume sa'), text.index('FXBOWN-HEAD'))

    def test_an_adoption_recorded_for_another_project_is_not_read(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK')
        self.write_session('sb', ['/ai-resume sa'])
        self.adopt('sb', 'sa', 1800000100.0, project_root=self.base / 'elsewhere')
        self.assertNotIn('FXACK', self.text('sb'))

    def test_a_catalog_that_cannot_be_read_leaves_the_text_without_the_adoption_and_says_so(self):
        self.resumed()
        plain = '<pa2s-memory kind="after-compaction">\n/ai-resume sa\n</pa2s-memory>'
        problems = []
        with mock.patch.object(store, 'adoption_for', side_effect=sqlite3.OperationalError('fixture: locked')):
            text = slices.after_compaction_slice(self.repo, 'claude', 'sb', self.env, problems=problems)
        self.assertEqual(text, plain)
        self.assertEqual(len(problems), 1)
        self.assertIn('fixture: locked', problems[0])

    def test_messages_keep_at_least_half_of_the_room_beside_a_large_adopted_handoff(self):
        self.resumed('h' * 12000, prompts=[f'FXMSG{index} ' + 'm' * 1100 for index in range(6)])
        text = self.text('sb')
        self.assertIn('FXACK-HEAD', text)
        self.assertNotIn('FXACK-TAIL', text)
        self.assertIn(slices._CUT_MARK, text)
        kept = [index for index in range(6) if f'FXMSG{index} ' + 'm' * 1100 in text]
        self.assertEqual(kept, [3, 4, 5], 'the three newest messages fit in half of the room')
        self.assertIn('left out', text)

    def test_a_short_message_leaves_the_rest_of_the_room_to_the_adopted_handoff(self):
        self.resumed('h' * 6500)
        text = self.text('sb')
        self.assertIn('FXACK-TAIL', text, 'the hand-off was cut although the messages left it the room')
        self.assertGreater(len(text.encode('utf-8')), self.BOUND // 2)

    def test_the_bound_holds_with_oversized_messages_and_an_oversized_adopted_handoff(self):
        self.resumed('漢' * 6000, prompts=['FXHUGE ' + 'é' * 9000, 'FXLAST ' + '€' * 4000])
        text = self.text('sb')
        self.assertIn('FXACK-HEAD', text)
        self.assertIn('FXLAST', text)

    def test_a_session_given_its_task_by_a_script_gets_the_prompt_back_under_the_origin_line(self):
        self.write_session('shead', ['FXTASK do the thing, reference HERON'], typed=False)
        self.assertEqual(
            self.text('shead'),
            '<pa2s-memory kind="after-compaction">\n' + self.PROMPTS
            + '\n\nFXTASK do the thing, reference HERON\n</pa2s-memory>')

    def test_several_prompts_keep_the_newest_whole_and_count_what_is_left_out(self):
        self.write_session('speer', ['FXROUND1 ' + 'a' * 10000, 'FXROUND2 ' + 'b' * 5900, 'FXROUND3 ' + 'c' * 2800],
                           typed=False)
        text = self.text('speer')
        self.assertIn(self.PROMPTS, text)
        self.assertIn('FXROUND3 ' + 'c' * 2800, text)
        self.assertIn('FXROUND2', text)
        self.assertNotIn('FXROUND1', text)
        self.assertIn('1 earlier prompt(s)', text)
        self.assertIn(slices._CUT_MARK, text)
        self.assertNotIn('[op-', text)

    def test_a_resumed_headless_session_gets_the_handoff_and_its_prompts(self):
        self.resumed(typed=False)
        text = self.text('sb')
        self.assertIn('FXACK-HEAD', text)
        self.assertIn(self.PROMPTS + '\n\n/ai-resume sa', text)

    def test_one_operator_message_keeps_the_prompts_of_unknown_origin_out(self):
        self.write(self._record('smixed', 0, 'FXSCRIPTED from a script', typed=False),
                   self._record('smixed', 1, 'FXTYPED by the operator'), sid='smixed')
        self.imp()
        self.assertEqual(self.text('smixed'),
                         '<pa2s-memory kind="after-compaction">\nFXTYPED by the operator\n</pa2s-memory>')
        self.assertEqual(self.text('a-session-with-nothing'), '')


class ImportTimeLimitTests(MemoryCase):
    """A hook's import has one second, the after-compaction command's too, the startup text's a
    second and a half. Each test sets its limit to run out, whatever the machine's speed."""

    def setUp(self):
        super().setUp()
        # The Claude Code reader looks at the clock every 200 lines; this session has 500.
        self.session_path = self.write(*[
            record for index in range(250) for at in [f'2026-01-01T00:{index // 60:02d}:{index % 60:02d}Z']
            for record in (self.user(f'u{index}', f'FXLIMIT-{index:03d} body', at), self.answer(f'a{index}', 'ok', at))])

    def count(self):
        return self.column('SELECT count(*) FROM messages')[0]

    def test_an_expired_deadline_stops_at_a_line_boundary_and_resumes(self):
        entry = session_file(self.session_path, 'claude', 'sid')
        first = claude_reader.read_session(entry, None, deadline=time.monotonic() - 1)
        self.assertTrue(first.incomplete)
        self.assertTrue(0 < len(first.messages) < 250, len(first.messages))
        second = claude_reader.read_session(entry, first.cursor, deadline=None)
        self.assertFalse(second.incomplete)
        self.assertEqual([message.text for message in first.messages + second.messages],
                         [f'FXLIMIT-{index:03d} body' for index in range(250)])

    def test_a_hook_out_of_time_says_its_text_is_incomplete_and_the_next_one_finishes(self):
        self.add_profile()
        session_recall._load_memory()

        def hook(budget):
            limited = SimpleNamespace(import_session=lambda *args, **options: importer.import_session(*args, budget=budget, **options))
            payload = {'session_id': 'sid', 'cwd': str(self.repo), 'source': 'compact', 'transcript_path': str(self.session_path)}
            with contextlib.redirect_stdout(io.StringIO()) as out:
                session_recall._do_hook('claude', 'SessionStart', payload, limited, paths, slices)
            return out.getvalue(), self.catalog("SELECT status FROM files WHERE session_id='sid'")[0]['status']

        text, status = hook(0)
        self.assertIn('incomplete', text)
        self.assertEqual(status, 'partial')
        self.assertTrue(0 < self.count() < 250)
        text, status = hook(600)
        self.assertNotIn('incomplete', text)
        self.assertEqual(status, 'complete')
        self.assertEqual(self.count(), 250)

    def test_the_slices_out_of_time_answer_from_what_the_store_holds(self):
        startup = ('slice', 'startup', '--json')
        compacted = ('slice', 'after-compaction', '--client', 'claude', '--session', 'sid')
        self.imp()
        self.write(self.user('new', 'FXLIMIT-NEW typed since', '2026-01-01T01:00:00Z'), mode='a')
        self.assertTrue(json.loads(self.limited_cli('0', *startup))['import_incomplete'])
        text = self.limited_cli('0', *compacted)
        self.assertIn('FXLIMIT-249', text)
        self.assertNotIn('FXLIMIT-NEW', text)
        self.assertFalse(json.loads(self.limited_cli(UNHURRIED, *startup))['import_incomplete'])
        self.assertIn('FXLIMIT-NEW', self.limited_cli(UNHURRIED, *compacted))


class ForgetThenImportTests(MemoryCase):
    def test_forget_leaves_no_file_behind_and_the_next_import_is_a_first_import(self):
        """The store-root catalog's rows for the project used to stay, so every client file counted
        as seen and the new database stayed empty."""
        self.write(self.user('fg-1', 'FXFORGET-ONE first message'), self.answer('fg-a1', 'FXFORGET-ANSWER'))
        self.imp()
        stored = 'SELECT client, session_id, msg_id, text, origin, reference FROM messages'
        first = self.query(stored)
        database = paths.project_db_path(self.repo, self.env, ensure=False)
        for suffix in ('-wal', '-shm', '-journal'):
            Path(f'{database}{suffix}').write_text('leftover')
        self.cli_out('forget', '--yes')
        self.assertEqual(list(database.parent.glob(database.name + '*')), [])
        stats = self.imp()
        self.assertEqual((stats['files_skipped'], stats['messages_added']), (0, 1))
        self.assertEqual(self.query(stored), first)


class LayoutVersionMigrationTests(MemoryCase):
    """Task item 4: a store built under an earlier layout version is recognised and either
    migrated (`--rebuild`, keeping whatever reconciliation state it can still read) or refused
    with one line naming `recall import --rebuild` -- never a raw database error."""

    def setUp(self):
        super().setUp()
        self.write(self.user('lay-1', 'FXLAYOUT-ONE keep this reconciled'))
        self.imp()
        self.reference = self.column('SELECT reference FROM messages')[0]
        self.query("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md', origin_rule='a-rule-since-repaired'")

    def _downgrade_layout(self):
        """The shape a real old store had: `search` without its `reference` column, no version."""
        with contextlib.closing(store.open_project_db(self.repo, self.env)) as conn:
            conn.executescript(
                'DROP TABLE search; CREATE VIRTUAL TABLE search USING fts5(text, locator UNINDEXED, client UNINDEXED, '
                'session_id UNINDEXED, at UNINDEXED, origin UNINDEXED, is_operator UNINDEXED); PRAGMA user_version=0;')

    def test_plain_commands_refuse_with_one_line_never_a_database_error(self):
        # `slice startup` too: a `null` there reads as "no store", and doc-check reports only a
        # nonzero exit. One line, not two: each command opens the store twice.
        self._downgrade_layout()
        for args in (['import'], ['search', 'FXLAYOUT'], ['session'], ['open'], ['status'], ['--json', 'slice', 'startup']):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual((result.returncode, result.stdout), (1, ''))
                self.assertIn('recall import --rebuild', result.stderr)
                self.assertEqual(len(result.stderr.strip().splitlines()), 1, result.stderr)

    def test_rebuild_derives_every_record_again_and_keeps_the_reconciliation_state(self):
        # On a current store too, where a rebuild once read every file and inserted nothing.
        for old_layout in (False, True):
            with self.subTest(old_layout=old_layout):
                if old_layout:
                    self._downgrade_layout()
                self.cli_out('import', '--rebuild')
                row, = self.query('SELECT reference, state, reconciled_to, origin_rule FROM messages')
                self.assertEqual((row['reference'], row['state'], row['reconciled_to']),
                                 (self.reference, 'reconciled', 'docs/x.md'))
                self.assertNotEqual(row['origin_rule'], 'a-rule-since-repaired')
                self.assertIn('FXLAYOUT-ONE', self.cli_out('search', 'FXLAYOUT'))


class FailedImportLeavesNothingHalfWrittenTests(MemoryCase):
    def test_a_failure_partway_through_leaves_nothing_of_the_session_written_at_all(self):
        """A message and its search row are two writes. A process killed between them left a message
        no later import would make searchable, so a session's increment is one transaction."""
        path = self.write(*[self.user(f'fk-{index}', f'FXKILL-{index} message') for index in range(5)])
        real, calls = store.insert_message, []

        def flaky(*args, **options):
            calls.append(1)
            if len(calls) == 3:
                raise RuntimeError('simulated kill')
            return real(*args, **options)

        counts = 'SELECT (SELECT count(*) FROM messages) AS messages, (SELECT count(*) FROM search) AS found'
        with mock.patch.object(store, 'insert_message', flaky):
            self.imp()  # the failure is recorded for its file and stops no other
        findings = self.catalog('SELECT detail FROM findings WHERE path=?', str(path))
        self.assertTrue(any('simulated kill' in row['detail'] for row in findings), findings)
        self.assertEqual(self.query(counts), [{'messages': 0, 'found': 0}])
        self.imp()
        self.assertEqual(self.query(counts), [{'messages': 5, 'found': 5}])
        self.assertEqual(self.column("SELECT count(*) FROM messages m JOIN search s ON s.locator = 'claude:sid:msg:' || m.msg_id"), [5])


# The layout of every real store before version 3, written out: a fixture built from the current
# schema would not exercise the migration.
V2_SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS sessions(
    client TEXT NOT NULL, session_id TEXT NOT NULL, working_dir TEXT, front_end TEXT, model TEXT,
    first_at REAL, last_at REAL, PRIMARY KEY(client, session_id));
CREATE TABLE IF NOT EXISTS turns(
    client TEXT NOT NULL, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
    started_at REAL, ended_at REAL, final_answer TEXT, files_json TEXT, commands_json TEXT,
    PRIMARY KEY(client, session_id, turn_id));
CREATE TABLE IF NOT EXISTS messages(
    client TEXT NOT NULL, session_id TEXT NOT NULL, msg_id TEXT NOT NULL, turn_id TEXT,
    at REAL, text TEXT NOT NULL, origin TEXT NOT NULL, origin_rule TEXT NOT NULL,
    reference TEXT, state TEXT, reconciled_to TEXT, incomplete INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(client, session_id, msg_id));
CREATE UNIQUE INDEX IF NOT EXISTS messages_reference_idx ON messages(reference) WHERE reference IS NOT NULL;
CREATE TABLE IF NOT EXISTS compactions(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, trigger_kind TEXT,
    pre_tokens INTEGER, post_tokens INTEGER, model TEXT, window_size INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS compactions_idx ON compactions(client, session_id, at);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    text, locator UNINDEXED, client UNINDEXED, session_id UNINDEXED, at UNINDEXED,
    origin UNINDEXED, is_operator UNINDEXED, reference UNINDEXED);
CREATE TABLE IF NOT EXISTS checkpoints(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, text TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS after_compaction_deliveries(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, bytes INTEGER, compaction_at REAL);
CREATE TABLE IF NOT EXISTS incomplete_imports(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, PRIMARY KEY(client, session_id));
"""


def _build_v2_store(root, env):
    path = paths.project_db_path(root, env)
    conn = store._busy_connect(path)
    conn.executescript(V2_SCHEMA)
    conn.execute('INSERT INTO sessions(client, session_id, working_dir, front_end, model, first_at, last_at) '
                "VALUES('claude', 's1', '/tmp/x', 'interactive', 'm', 1.0, 2.0)")
    conn.execute("INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, origin_rule) "
                "VALUES('claude', 's1', 'm1', 't1', 1.0, 'hello', 'operator', 'typed')")
    conn.execute("INSERT INTO turns(client, session_id, turn_id, started_at, ended_at, final_answer, "
                "files_json, commands_json) VALUES('claude', 's1', 't1', 1.0, 2.0, 'answer', '[]', '[]')")
    conn.execute("INSERT INTO compactions(client, session_id, at, trigger_kind, pre_tokens, post_tokens) "
                "VALUES('claude', 's1', 3.0, 'auto', 500000, 100000)")
    conn.execute("INSERT INTO checkpoints(client, session_id, at, text, state) "
                "VALUES('claude', 's1', 4.0, 'old-shape checkpoint text', 'received')")
    conn.execute("INSERT INTO after_compaction_deliveries(client, session_id, at, bytes, compaction_at) "
                "VALUES('claude', 's1', 5.0, 123, 3.0)")
    conn.execute('PRAGMA user_version=2')
    conn.commit()
    conn.close()


def _build_pre_name_store(root, env):
    """A store shaped exactly like every real project store on this machine before M4's
    `sessions.name`: the CURRENT `PROJECT_SCHEMA` minus that one column, still at layout
    version 3 (milestone review 1, finding 4: `sessions.name` is additive at the SAME layout
    version, never a bump -- this builds the pre-column shape by hand, never by reusing the
    current schema, so the tests below actually exercise `_ensure_sessions_name_column` rather
    than starting from the already-current shape)."""
    path = paths.project_db_path(root, env)
    conn = store._busy_connect(path)
    pre_name_schema = store.PROJECT_SCHEMA.replace(
        'first_at REAL, last_at REAL, last_context_tokens INTEGER, last_context_window INTEGER,\n'
        '    name TEXT,\n    PRIMARY KEY(client, session_id));',
        'first_at REAL, last_at REAL, last_context_tokens INTEGER, last_context_window INTEGER,\n'
        '    PRIMARY KEY(client, session_id));')
    assert 'name TEXT' not in pre_name_schema, 'the fixture schema must not already carry sessions.name'
    conn.executescript(pre_name_schema)
    conn.execute('INSERT INTO sessions(client, session_id, working_dir, front_end, model, first_at, last_at) '
                "VALUES('claude', 's1', '/tmp/x', 'interactive', 'm', 1.0, 2.0)")
    conn.execute("INSERT INTO checkpoints(client, session_id, at, text, state, turn_id, context_tokens, "
                "missing_fields_json) VALUES('claude', 's1', 4.0, 'v3-shape checkpoint text', 'received', "
                "'t1', 1000, '[]')")
    conn.execute('PRAGMA user_version=3')
    conn.commit()
    conn.close()


class LayoutMigrationV2ToV3Tests(MemoryCase):
    def test_v2_store_opens_without_rebuild_and_keeps_every_row(self):
        _build_v2_store(self.repo, self.env)
        with contextlib.closing(store._busy_connect(paths.project_db_path(self.repo, self.env))) as conn:
            conn.execute("INSERT INTO checkpoints(client, session_id, at, text, state) "
                         "VALUES('claude', 's1', 6.0, 'a second old-shape checkpoint', 'received')")
            conn.commit()
            tables = ('sessions', 'turns', 'messages', 'compactions', 'checkpoints', 'after_compaction_deliveries')
            before = {table: conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in tables}
        self.assertEqual({table: self.column(f'SELECT count(*) FROM {table}')[0] for table in tables}, before)
        self.assertEqual(self.column('PRAGMA user_version'), [store.LAYOUT_VERSION])
        checkpoints = self.query('SELECT turn_id, context_tokens FROM checkpoints')
        self.assertTrue(all(row['turn_id'] for row in checkpoints), checkpoints)
        self.assertEqual(len({row['turn_id'] for row in checkpoints}), 2, 'each migrated checkpoint needs its own turn id')
        self.assertEqual({row['context_tokens'] for row in checkpoints}, {None})
        self.assertEqual(self.query('SELECT last_context_tokens, last_context_window FROM sessions'),
                         [{'last_context_tokens': None, 'last_context_window': None}])
        self.assertEqual(self.query("SELECT 1 FROM sqlite_master WHERE name='checkpoint_requests'"), [])

    def test_explicit_rebuild_of_an_older_store_gives_the_current_layout(self):
        for build in (_build_v2_store, _build_pre_name_store):
            with self.subTest(build=build.__name__):
                shutil.rmtree(self.store_root, ignore_errors=True)
                build(self.repo, self.env)
                store.open_project_db(self.repo, self.env, rebuild=True).close()
                self.assertEqual(self.column('PRAGMA user_version'), [store.LAYOUT_VERSION])
                self.assertIn('name', [row['name'] for row in self.query('PRAGMA table_info(sessions)')])


class SessionsNameColumnIsAdditiveAtTheSameLayoutVersionTests(MemoryCase):
    """Milestone review 1, finding 4: a version BUMP for `sessions.name` made an installed OLDER
    copy of this module refuse every store this version had touched (`LayoutMismatch`, with no
    real incompatibility -- the older code never selects the column by name at all), breaking
    the plan's own rollback claim ("the stored names are additive"). `sessions.name` is instead
    added in place at the SAME layout version (3), under the same `BEGIN IMMEDIATE` lock
    technique `LayoutMigrationV2ToV3Tests` already pins for the v2->v3 step."""

    def setUp(self):
        super().setUp()
        self.root = str(self.repo)

    def test_the_column_is_added_in_place_with_no_version_change(self):
        _build_pre_name_store(self.root, self.env)
        before = store._busy_connect(paths.project_db_path(self.root, self.env))
        session_cols_before = {row[1] for row in before.execute('PRAGMA table_info(sessions)')}
        self.assertNotIn('name', session_cols_before)
        before.close()

        conn = store.open_project_db(self.root, self.env)  # must NOT raise LayoutMismatch
        self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 3,
                         'adding the column must never bump the layout version')
        self.assertEqual(store.LAYOUT_VERSION, 3)
        session_cols_after = {row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
        self.assertIn('name', session_cols_after)
        session_row = conn.execute("SELECT working_dir, name FROM sessions WHERE session_id='s1'").fetchone()
        self.assertEqual(session_row['working_dir'], '/tmp/x')
        self.assertIsNone(session_row['name'], 'an existing row gets NULL, never a guessed name')
        checkpoint_row = conn.execute(
            "SELECT text FROM checkpoints WHERE session_id='s1'").fetchone()
        self.assertEqual(checkpoint_row['text'], 'v3-shape checkpoint text')
        conn.close()

    def test_an_older_readers_fixed_column_statements_still_work_against_the_gained_column(self):
        """Milestone review 1, finding 4, "to close": "test that an older reader opens a store
        carrying the column." Simulates the OLDER `upsert_session` -- its own fixed, nine-column
        `INSERT`/`ON CONFLICT` statement, naming no `name` column at all -- run directly against
        a store this version has already added the column to; it must succeed exactly as it did
        before the column existed, because SQLite never requires a statement to name every
        column, and `ON CONFLICT ... DO UPDATE` here touches only the columns it names."""
        _build_pre_name_store(self.root, self.env)
        conn = store.open_project_db(self.root, self.env)
        self.assertIn('name', {row[1] for row in conn.execute('PRAGMA table_info(sessions)')})
        old_upsert_session_sql = """
            INSERT INTO sessions(client, session_id, working_dir, front_end, model, first_at, last_at,
                                 last_context_tokens, last_context_window)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(client, session_id) DO UPDATE SET
                working_dir=COALESCE(excluded.working_dir, working_dir),
                front_end=COALESCE(excluded.front_end, front_end),
                model=COALESCE(excluded.model, model),
                first_at=MIN(COALESCE(first_at, excluded.first_at), COALESCE(excluded.first_at, first_at)),
                last_at=MAX(COALESCE(last_at, excluded.last_at), COALESCE(excluded.last_at, last_at)),
                last_context_tokens=COALESCE(excluded.last_context_tokens, last_context_tokens),
                last_context_window=COALESCE(excluded.last_context_window, last_context_window)
        """
        conn.execute(old_upsert_session_sql, ('claude', 's2', '/tmp/y', 'interactive', 'm', 9.0, 9.0, None, None))
        conn.commit()
        row = conn.execute("SELECT working_dir, name FROM sessions WHERE session_id='s2'").fetchone()
        self.assertEqual(row['working_dir'], '/tmp/y')
        self.assertIsNone(row['name'])
        # Re-running the SAME old statement for the already-touched 's1' row (an "older reader"
        # re-reading a session the current code already named) must leave the name untouched,
        # never clear it back to NULL -- the old statement's own ON CONFLICT never mentions
        # `name` at all, so SQLite leaves that column exactly as it was.
        conn.execute("UPDATE sessions SET name='FIXTURE-OLDER-READER-KEPT-THIS' WHERE session_id='s1'")
        conn.commit()
        conn.execute(old_upsert_session_sql, ('claude', 's1', '/tmp/x', 'interactive', 'm', 1.0, 3.0, None, None))
        conn.commit()
        row = conn.execute("SELECT name FROM sessions WHERE session_id='s1'").fetchone()
        self.assertEqual(row['name'], 'FIXTURE-OLDER-READER-KEPT-THIS')
        conn.close()


class ConcurrentMigrationTests(MemoryCase):
    """Several processes opening one version-2 store at once used to pass the version check together
    and fail on the write lock (18 of 30 real first opens). Separate processes, because threads of
    one do not reproduce SQLite's file locking."""

    WORKER = ('import json, sys\nsys.path.insert(0, sys.argv[1])\nfrom memory import store\n'
              'print("ready", flush=True)\nconn = store.open_project_db(sys.argv[2])\n'
              'print(json.dumps([conn.execute(sql).fetchone()[0] for sql in ("PRAGMA user_version", '
              '"SELECT count(*) FROM messages", "SELECT turn_id FROM checkpoints")]))\n')

    def test_several_real_processes_opening_one_v2_store_at_once_all_succeed(self):
        _build_v2_store(self.repo, self.env)
        # The write lock is held, and the store changed, while they all open it: a worker that had
        # begun by reading would then hold a stale view and fail, whatever order they run in.
        writer = store._busy_connect(paths.project_db_path(self.repo, self.env))
        self.addCleanup(writer.close)
        writer.execute('BEGIN IMMEDIATE')
        writer.execute('UPDATE sessions SET last_at=last_at')
        workers = [subprocess.Popen([sys.executable, '-c', self.WORKER, str(ROOT / 'shared'), str(self.repo)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env) for _ in range(5)]
        self.assertEqual([worker.stdout.readline() for worker in workers], ['ready\n'] * 5)
        time.sleep(0.5)
        writer.commit()
        results = [worker.communicate() for worker in workers]
        self.assertEqual([worker.returncode for worker in workers], [0] * 5, results)
        seen = {tuple(json.loads(out)) for out, _ in results}
        self.assertEqual(len(seen), 1, f'every process must see the same synthetic turn id: {seen}')
        self.assertEqual(seen.pop()[:2], (store.LAYOUT_VERSION, 1))


class SurrogateEscapeTests(MemoryCase):
    def test_import_survives_a_lone_surrogate_and_keeps_text_searchable_around_it(self):
        """A cut UTF-16 pair in a real answer made SQLite refuse the text, which ended the whole
        project's import and left every later file unread."""
        self.write(self.user('u1', 'FXSURROGATE one', sid='s1'), sid='s1')
        self.write(self.user('v1', 'FXSURROGATE two', sid='s2'), self.answer('b1', 'before \ud83d after', sid='s2'),
                   self.user('v2', 'FXSURROGATE three', '2026-01-01T00:01:00Z', sid='s2'), sid='s2')
        self.write(self.user('w1', 'FXSURROGATE four', sid='s3'), sid='s3')
        self.imp()
        self.assertEqual(self.column("SELECT count(*) FROM search WHERE search MATCH 'FXSURROGATE'"), [4])
        self.assertEqual(self.column("SELECT final_answer FROM turns WHERE turn_id='v1'"), ['before \ufffd after'])
        for word in ('before', 'after'):
            self.assertEqual(self.column('SELECT count(*) FROM search WHERE search MATCH ?', word), [1])


class BelongingTests(MemoryCase):
    """Which project a session belongs to: its own directory's, or one whose files a turn touches.
    When the directory is gone, only the catalog's record of an earlier answer can decide."""

    def expired(self, root=None):
        """An import whose reader stops at its first look at the clock, 200 lines in."""
        real = importer._import_entry
        with mock.patch.object(importer, '_import_entry',
                               lambda *args, **options: real(*args, **{**options, 'deadline': time.monotonic() - 1})):
            self.imp(root)

    def file_state(self):
        return tuple(self.catalog('SELECT status, own_belongs FROM files')[0].values())

    def padding(self, cwd):
        return [record for index in range(150) for at in [f'2026-01-01T00:{index // 60:02d}:{index % 60:02d}Z']
                for record in (self.user(f'p{index}', f'FXFILLER-{index}', at, cwd=cwd), self.answer(f'a{index}', 'ok', at))]

    def test_a_touched_file_brings_in_its_own_turn_and_no_later_one(self):
        # 'complete' in the catalog says the file was read, not that the session belongs here.
        outside = self.base / 'not-a-repo'
        outside.mkdir()
        self.write(self.user('u1', 'FXATTR-ONE edits the project', cwd=outside), self.answer('a1', 'edited', edits=self.repo / 'f'))
        self.imp()
        self.write(self.user('u2', 'FXATTR-TWO private unrelated work', '2026-01-01T00:10:00Z', cwd=outside),
                   self.answer('a2', 'unrelated answer', '2026-01-01T00:10:05Z'), mode='a')
        for rebuild in (False, True):
            self.imp(rebuild=rebuild)
            self.assertEqual(self.column('SELECT text FROM messages'), ['FXATTR-ONE edits the project'])

    def test_a_cut_short_read_of_an_unrelated_session_never_makes_it_belong(self):
        outside = self.base / 'not-a-repo'
        outside.mkdir()
        self.write(*self.padding(outside))
        self.expired()
        status, own_belongs = self.file_state()
        self.assertEqual(status, 'partial')
        self.assertNotEqual(own_belongs, 1)
        self.imp()
        self.assertEqual(self.query('SELECT 1 FROM messages'), [])

    def test_a_cut_short_read_that_has_not_reached_the_touching_turn_is_resumed(self):
        # 'unrelated' instead of 'partial' would make every later import skip the unchanged file.
        child = self.make_repo('repo/child')
        self.write(*self.padding(self.repo), self.user('p-last', 'started in the parent', '2026-01-01T01:00:00Z'),
                   self.answer('a-last', 'editing a child file', '2026-01-01T01:00:05Z', edits=child / 'f.txt'))
        self.expired(child)
        self.assertEqual(self.query('SELECT 1 FROM messages', root=child), [])
        self.assertEqual(self.file_state()[0], 'partial')
        self.imp(child)
        self.assertEqual(self.column('SELECT text FROM messages', root=child), ['started in the parent'])

    def test_a_session_of_a_removed_worktree_survives_a_rebuild(self):
        worktree = self.add_worktree(self.repo / '.claude/worktrees/w1')
        self.write(self.user('wt-1', 'FXWT-SESSION decision', cwd=worktree))
        self.imp()
        self.assertEqual(self.file_state(), ('complete', 1))
        # A row from before the column existed: the import that skips the unchanged file fills it.
        self.catalog('UPDATE files SET own_belongs=NULL')
        self.imp()
        self.assertEqual(self.file_state(), ('complete', 1))
        self.remove_worktree(worktree)
        self.imp(rebuild=True)
        self.assertEqual(self.column('SELECT text FROM messages'), ['FXWT-SESSION decision'])

    def test_a_session_whose_subdirectory_becomes_its_own_repo_is_not_restored_by_a_rebuild(self):
        (self.repo / 'sub').mkdir()
        self.write(self.user('m1', 'MOVED-PROMPT', cwd=self.repo / 'sub'), self.answer('ma1', 'MOVED-ANSWER private to sub'))
        self.imp()
        self.assertEqual(self.column('SELECT final_answer FROM turns'), ['MOVED-ANSWER private to sub'])
        self.make_repo('repo/sub')
        self.imp(rebuild=True)
        for table in ('sessions', 'turns', 'messages'):
            self.assertEqual(self.query(f'SELECT 1 FROM {table}'), [], table)

    def test_a_touch_only_session_survives_a_rebuild_after_its_file_is_gone(self):
        # Its own directory never resolves here, as a moved session's does not: what tells them
        # apart is that this one was read as 'complete', never 'unrelated'.
        child = self.make_repo('repo/child')
        path = self.write(self.user('u1', 'FXTOUCH-DECISION keep X in the child'),
                          self.answer('a1', 'FXTOUCH-ANSWER edited child file', edits=child / 'f.txt'))
        self.imp(child)
        self.assertEqual(self.file_state(), ('complete', 0))
        self.query("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md'", root=child)
        stored = ('SELECT m.reference, m.text, m.state, m.reconciled_to, t.final_answer FROM messages m JOIN turns t '
                  'JOIN search s ON s.reference = m.reference')
        before = self.query(stored, root=child)
        self.assertEqual((before[0]['state'], before[0]['final_answer']), ('reconciled', 'FXTOUCH-ANSWER edited child file'))
        path.unlink()
        self.imp(child, rebuild=True)
        self.assertEqual(self.query(stored, root=child), before)


class RebuildTests(MemoryCase):
    """A rebuild derives again every record a client file still holds, and keeps what only the
    store holds."""

    def test_a_session_the_rebuild_just_read_loses_what_an_older_reader_wrote(self):
        self.write(self.user('u1', 'FXSTALE-TYPED with history'), self.answer('a1', 'ok'),
                   self.user('u2', 'FXSTALE-HEADLESS no history', '2026-01-01T00:01:00Z', headless=True))
        self.write_history({'display': 'FXSTALE-TYPED with history'})
        self.imp()
        # An older reader's message ids, and a record the current one no longer takes for a message.
        self.query("UPDATE messages SET msg_id='old-'||msg_id")
        self.query("UPDATE search SET locator=replace(locator, ':msg:', ':msg:old-')")
        self.query("INSERT INTO messages(client, session_id, msg_id, at, text, origin, origin_rule) "
                   "VALUES('claude', 'sid', 'bogus-1', 1.0, 'NOT-A-MESSAGE', 'unknown', 'x')")
        self.query("INSERT INTO search(text, locator, client, session_id, at, origin, is_operator) "
                   "VALUES('NOT-A-MESSAGE', 'claude:sid:msg:bogus-1', 'claude', 'sid', 1.0, 'unknown', 0)")
        for _ in range(2):
            self.imp(rebuild=True)
            self.assertEqual(self.column('SELECT msg_id FROM messages ORDER BY msg_id'), ['u1', 'u2'])
            self.assertEqual(self.column("SELECT locator FROM search WHERE locator LIKE '%:msg:%' ORDER BY locator"),
                             ['claude:sid:msg:u1', 'claude:sid:msg:u2'])

    def test_a_missing_segments_question_and_answer_stay_while_the_other_segment_is_read_again(self):
        # A resumed Codex thread is several rollout files under one session id.
        session_id = '01afxsegrebuild000000000000000000a'
        first = self.write_rollout(session_id, ('m1', 'user', 'FXSEG-ONE question'), ('a1', 'assistant', 'FXSEG-ONE-ANSWER'))
        self.write_rollout(session_id, ('m2', 'user', 'FXSEG-TWO question'), ('a2', 'assistant', 'FXSEG-TWO-ANSWER'),
                           name=f'{session_id}_01afxsegrebuild0000000000000001b',
                           history_base={'thread_id': session_id, 'end_ordinal_exclusive': 3, 'end_byte_offset': 999})
        self.imp(client='codex')
        first.unlink()
        for _ in range(2):
            self.assertEqual(self.column('SELECT text FROM messages ORDER BY text'), ['FXSEG-ONE question', 'FXSEG-TWO question'])
            self.assertEqual(self.column('SELECT final_answer FROM turns ORDER BY final_answer'), ['FXSEG-ONE-ANSWER', 'FXSEG-TWO-ANSWER'])
            self.imp(client='codex', rebuild=True)

    def test_a_rollout_compressed_in_place_is_still_the_same_file(self):
        # `X.jsonl` becomes `X.jsonl.zst`. The catalog row of the old name must not count as a
        # file this rebuild could not read, which would keep restoring the stale row.
        path = self.write_rollout('01afxcompressrebuild00000000000000a', ('m1', 'user', 'FXCOMPRESS question'))
        self.imp(client='codex')
        self.query("UPDATE messages SET msg_id='old-'||msg_id")
        subprocess.run(['zstd', '-q', '--rm', str(path)], check=True)
        for _ in range(2):
            self.imp(client='codex', rebuild=True)
            self.assertEqual(self.column('SELECT msg_id FROM messages'), ['m1'])

    def test_a_removed_worktrees_session_stays_once_its_rollout_is_compressed(self):
        # The old name's row holds the only evidence that the session belongs here, so it passes
        # to the new name's row, whether or not the plain file is still beside it.
        for option in ('--rm', '-k'):
            with self.subTest(zstd=option):
                shutil.rmtree(self.store_root, ignore_errors=True)
                shutil.rmtree(self.codex_home)
                subprocess.run(['git', '-C', str(self.repo), 'branch', '-q', '-D', 'wt-branch'], capture_output=True)
                worktree = self.add_worktree(self.repo / '.claude/worktrees/w1')
                path = self.write_rollout('01afxworktreezst0000000000000000000a', ('m1', 'user', 'FXWTZST question'), cwd=worktree)
                self.imp(client='codex')
                self.assertEqual(self.column('SELECT msg_id FROM messages'), ['m1'])
                self.remove_worktree(worktree)
                subprocess.run(['zstd', '-q', option, str(path)], check=True)
                for _ in range(2):
                    self.imp(client='codex', rebuild=True)
                    self.assertEqual(self.column('SELECT msg_id FROM messages'), ['m1'])

    def test_a_reconciled_messages_reference_survives_its_session_files_deletion(self):
        path = self.write(self.user('u1', 'FXREF-REBUILD decide X'))
        self.write_history({'display': 'FXREF-REBUILD decide X'})
        self.imp()
        self.query("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md'")
        reference, = self.column('SELECT reference FROM messages')
        path.unlink()
        self.imp(rebuild=True)
        row, = self.query('SELECT msg_id, reference, state, reconciled_to FROM messages')
        self.assertNotEqual(row.pop('msg_id'), 'u1', 'the prompt history gives it back under another id')
        self.assertEqual(row, {'reference': reference, 'state': 'reconciled', 'reconciled_to': 'docs/x.md'})

    def test_what_only_the_store_holds_survives_once_the_file_is_gone(self):
        """A turn, a compaction, a hand-off and an after-compaction delivery, which no import ever
        writes. The first rebuild still reads the file and must not duplicate any of them."""
        answer = self.answer('a1', 'FXGONE-ANSWER before the block.\n\n===PA2S-CHECKPOINT-BEGIN===\n## Hand-off\n'
                             '- Goal: goal\n- Constraints: constraint\n- Decided: decision\n- Rejected: rejection\n'
                             '- State: state\n- Next: next\n- Ask: ask\n===PA2S-CHECKPOINT-END===\n', edits=self.repo / 'f')
        answer['message']['usage'] = {'input_tokens': 10, 'cache_creation_input_tokens': 0,
                                      'cache_read_input_tokens': 0, 'output_tokens': 5}
        path = self.write(self.user('u1', 'FXGONE-FILE decide X'), answer, self.compaction())
        self.imp()
        self.query("INSERT INTO after_compaction_deliveries VALUES('claude', 'sid', 12345.0, 512, 60.0)")
        records = {'turn': 'SELECT final_answer, files_json, commands_json FROM turns',
                   'compaction': 'SELECT pre_tokens, post_tokens, trigger_kind FROM compactions',
                   'hand-off': 'SELECT text, context_tokens FROM checkpoints',
                   'delivery': 'SELECT at, bytes, compaction_at FROM after_compaction_deliveries',
                   'search': "SELECT locator FROM search WHERE search MATCH 'FXGONE' ORDER BY locator"}
        before = {name: self.query(sql) for name, sql in records.items()}
        self.assertEqual({name: len(rows) for name, rows in before.items()},
                         {'turn': 1, 'compaction': 1, 'hand-off': 1, 'delivery': 1, 'search': 2})
        self.assertIn(str(self.repo / 'f'), before['turn'][0]['files_json'])
        for file_is in ('there', 'gone'):
            if file_is == 'gone':
                path.unlink()
            self.imp(rebuild=True)
            for name, sql in records.items():
                with self.subTest(record=name, file=file_is):
                    self.assertEqual(self.query(sql), before[name])


class StartupHealthTests(MemoryCase):
    """The health advisory of doc-check's startup orientation: recent hook failures, findings that
    say something was not recorded, and a client registration gone after its activation. Silent
    unless one of them holds."""

    def write_hook_log(self, *lines):
        self.store_root.mkdir(exist_ok=True)
        (self.store_root / 'hook.log').write_text(''.join(line + '\n' for line in lines))

    def stamp(self, age_seconds):
        return datetime.datetime.fromtimestamp(time.time() - age_seconds, datetime.timezone.utc).isoformat(timespec='seconds')

    def mark_installed(self):
        register.recall_entry().write_text('#!/usr/bin/env python3\n')
        (self.kit_home / 'memory-opencode').mkdir()
        (self.kit_home / 'memory-opencode/memory.ts').write_text('// fixture adapter\n')

    def finding(self, kind, detail, path='/fx/session.jsonl', age_seconds=60):
        with contextlib.closing(store.open_catalog_db(self.env)) as catalog:
            store.record_finding(catalog, 'claude', path, kind, detail, time.time() - age_seconds)
            catalog.commit()

    def bad_lines(self, session_id, *lines, status='complete', working_dir=None, root=None, messages=0):
        """A scanned session file with unparsable lines at these numbers, and this many messages."""
        path = str(self.base / f'{session_id}.jsonl')
        for line in lines:
            self.finding('unparsable-line', f'line {line}', path)
        with contextlib.closing(store.open_catalog_db(self.env)) as catalog:
            store.put_file_state(catalog, 'claude', path, str(root or self.repo), 'session', session_id,
                                 1, 1, None, status, time.time(), working_dir)
            catalog.commit()
        with contextlib.closing(store.open_project_db(self.repo, self.env)) as conn:
            for index in range(messages):
                store.insert_message(conn, 'claude', session_id, f'm{index}', None, float(index), f'FXFINE {index}',
                                     'operator', 'typed-prompt', f'op-{session_id}{index}', 'open')
            conn.commit()

    def lost(self):
        return slices._recent_lost_findings(self.env)

    def test_silent_and_creates_nothing_by_default(self):
        self.mark_installed()  # installed and never activated is not a loss
        self.assertEqual(slices.startup_health(self.repo, self.env), [])
        self.assertFalse(self.store_root.exists())

    def test_only_a_recent_hook_failure_counts(self):
        self.write_hook_log(f'{self.stamp(48 * 3600)} claude Stop old', f'{self.stamp(60)} codex Stop fresh',
                            'claude Stop a line from before the log had timestamps')
        self.assertEqual(slices.recent_hook_failures(self.env), 1)

    def test_an_unreadable_hook_log_is_reported_beside_what_another_check_found(self):
        self.write_hook_log('placeholder')
        (self.store_root / 'hook.log').chmod(0o000)
        self.finding('unfamiliar-record-type', 'type made-up-fixture-kind')
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 2, warnings)
        self.assertEqual(sum('could not be fully read' in item for item in warnings), 1, warnings)
        self.assertTrue(all('recall status' in item for item in warnings), warnings)

    def test_which_findings_say_that_something_was_lost(self):
        self.finding('unfamiliar-record-type', 'type old', age_seconds=slices.FINDING_RECENT_SECONDS + 3600)
        self.finding('unreadable', 'vanished before read')
        self.finding('unparsable-line', 'line 1', path='/fx/never-scanned.jsonl')
        self.assertEqual(self.lost(), 0)
        for count, (kind, detail) in enumerate((('unfamiliar-record-type', 'type new'), ('unreadable', 'Permission denied'),
                                                ('empty-message', 'session s message m')), start=1):
            self.finding(kind, detail)
            self.assertEqual(self.lost(), count, kind)

    def test_scattered_unparsable_lines_stay_silent_even_as_many_as_the_messages(self):
        # Real files have a few, never two adjacent; in small ones they equal the messages.
        self.bad_lines('tied', 10, 50, 90, working_dir=str(self.repo), messages=3)
        self.assertEqual(self.lost(), 0)

    def test_two_adjacent_unparsable_lines_count_even_outnumbered_by_many_messages(self):
        # A format that changes late in a long session: no share of the whole file shows it.
        self.bad_lines('late', 5001, 5002, working_dir=str(self.repo), messages=60)
        self.assertEqual(self.lost(), 1)

    def test_a_file_that_gave_no_message_counts_once_and_only_when_that_is_certain(self):
        self.bad_lines('elsewhere', 1, status='unrelated', working_dir=str(self.base / 'other-project'))
        self.assertEqual(self.lost(), 0, 'another project may hold its messages')
        self.bad_lines('partial', 1, status='partial', working_dir=str(self.repo))
        self.assertEqual(self.lost(), 0, 'the rest of the file is still to be read')
        self.bad_lines('garbled', 3, 5, 9, 12, status='unrelated')  # nothing readable, not even its directory
        self.assertEqual(self.lost(), 1)

    def turns(self, indexes, pretty):
        return [''.join(json.dumps(record, indent=2 if pretty else None) + '\n' for record in (
            self.user(f'u{index}', f'FXTURN{index} question', f'2026-01-01T00:{index:02d}:00Z'),
            self.answer(f'a{index}', f'FXTURN{index} answer', f'2026-01-01T00:{index:02d}:30Z'))) for index in indexes]

    def test_a_pretty_printed_session_stores_no_message_and_raises_the_advisory(self):
        self.write().write_text(self.turns([0], pretty=True)[0])
        self.imp()
        self.assertEqual(self.query('SELECT 1 FROM messages'), [])
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('could not be fully read', warnings[0])

    def test_the_verdict_does_not_depend_on_whether_the_file_was_imported_one_turn_at_a_time(self):
        """Bad lines numbered from the start of each read, not of the file, made a session imported
        turn by turn show 31 of the 639 a single read showed. The import's own time limit is
        lifted: without it a slow machine leaves the single read unfinished."""
        turns = self.turns(range(12), pretty=False) + self.turns(range(12, 16), pretty=True)
        path, findings = self.write(), {}
        for name, steps in (('by turn', range(1, len(turns) + 1)), ('at once', [len(turns)])):
            shutil.rmtree(self.store_root, ignore_errors=True)
            for step in steps:
                path.write_text(''.join(turns[:step]))
                importer.import_session(self.repo, 'claude', 'sid', env=self.env, budget=600)
            findings[name] = self.lost()
        self.assertEqual(findings, {'by turn': 1, 'at once': 1})

    def test_another_projects_older_store_is_never_opened_for_migration(self):
        other = self.make_repo('other-project')
        _build_v2_store(other, self.env)
        self.bad_lines('flagged', 1, root=other, working_dir=str(other))
        self.assertEqual(self.lost(), 0)
        with contextlib.closing(sqlite3.connect(paths.project_db_path(other, self.env, ensure=False))) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 2)

    def test_an_activated_registration_that_is_partial_old_or_gone_is_a_loss(self):
        self.mark_installed()

        def edit(change):
            def apply(path):
                value = json.loads(path.read_text())
                change(value)
                path.write_text(json.dumps(value))
            return apply

        def old_form(value):
            hook = value['hooks']['Stop'][0]['hooks'][0]
            hook['command'] = f'python3 "{register.recall_entry()}" hook Stop --client claude'
            del hook['timeout']

        no_session_start = edit(lambda value: value['hooks'].pop('SessionStart'))
        for client, name, damage in (('claude', 'partial', no_session_start), ('claude', 'old form', edit(old_form)),
                                     ('claude', 'no hooks', edit(lambda value: value.pop('hooks'))), ('claude', 'deleted', Path.unlink),
                                     ('codex', 'partial', no_session_start), ('codex', 'deleted', Path.unlink)):
            with self.subTest(client=client, damage=name):
                self.assertEqual(register.main(['on', client]), 0)
                self.assertEqual(slices._registration_losses(self.repo, self.env), [])
                damage(register.settings_path(client))
                warnings = slices.startup_health(self.repo, self.env)
                self.assertEqual(len(warnings), 1, warnings)
                self.assertIn(f'{client} hook registration is missing', warnings[0])
                self.assertIn('recall status', warnings[0])
                self.assertEqual(register.main(['on', client]), 0)

    def store_sessions(self, *clients):
        with contextlib.closing(store.open_project_db(self.repo, self.env)) as conn:
            for client in clients:
                store.upsert_session(conn, client, f'sess-{client}', None, None, None, 1.0, 1.0)
            conn.commit()

    def test_a_client_with_no_record_stays_silent_whatever_the_store_holds(self):
        # Every import reads every client's files, so a stored session is no evidence of a hook.
        self.mark_installed()
        register.write_flag(dry_run=False)  # the older, whole-kit flag alone
        self.store_sessions('claude', 'opencode')
        self.assertEqual(register.read_activated_clients(), {})
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_a_client_never_activated_or_turned_off_stays_silent(self):
        self.mark_installed()
        for action, client in (('on', 'claude'), ('on', 'opencode'), ('off', 'opencode')):
            self.assertEqual(register.main([action, client]), 0)
        self.store_sessions('claude', 'codex', 'opencode')
        recorded = register.read_activated_clients()
        self.assertEqual((recorded['claude'], recorded['codex'], recorded['opencode']), (True, False, False))
        for _ in range(2):  # the next startup, and the one after
            self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_seeding_records_a_registered_client_whose_later_loss_then_warns(self):
        self.mark_installed()
        self.assertEqual(register.main(['on', 'claude']), 0)
        register.activated_clients_path().unlink()  # an install from before the record existed
        register.seed_activated_clients()
        self.assertEqual(register.read_activated_clients()['claude'], True)
        register.settings_path('claude').unlink()
        self.assertEqual(slices._registration_losses(self.repo, self.env), [('claude', 'hook')])

    def test_an_internal_error_becomes_one_advisory_line_never_an_exception(self):
        self.store_root.mkdir()
        paths.catalog_db_path(self.env, ensure=False).write_bytes(b'not a sqlite database at all')
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('recall status', warnings[0])

    def test_startup_slice_carries_health_without_a_store_and_with_an_empty_one(self):
        self.write_hook_log(f'{self.stamp(60)} claude Stop fresh-failure')
        result = slices.startup_slice(self.repo, self.env)
        self.assertEqual(list(result), ['health'])
        self.assertEqual(len(result['health']), 1)
        self.assertIn('1 hook failure', result['health'][0])
        self.assertIn('recall status', result['health'][0])
        self.assertFalse(paths.project_db_path(self.repo, self.env, ensure=False).exists())
        store.open_project_db(self.repo, self.env).close()
        result = slices.startup_slice(self.repo, self.env)
        self.assertIsNone(result['text'])
        self.assertEqual(len(result['health']), 1)


class LegacyWorktreeStoreConsolidationTests(MemoryCase):
    """A linked worktree used to have a store of its own. The first command in its repository
    moves that store's records into the main worktree's, where two different messages may carry the
    same `op-` reference, and retires it."""

    SHARED = 'op-shared0001'
    # A message with its turn and its search row: a second search row would make it two rows here.
    MESSAGE = ('SELECT m.*, t.final_answer, t.ended_at, s.reference AS found_under, s.origin AS found_as, s.is_operator '
               'FROM messages m LEFT JOIN turns t USING(client, session_id, turn_id) LEFT JOIN search s '
               "ON s.locator = m.client || ':' || m.session_id || ':msg:' || m.msg_id WHERE m.msg_id=?")

    def setUp(self):
        super().setUp()
        self.worktree = self.add_worktree(self.base / 'wt-linked')
        self.legacy = paths.project_db_path(self.worktree, self.env, ensure=False)
        self.start_both_stores()

    def start_both_stores(self):
        shutil.rmtree(self.store_root, ignore_errors=True)
        with contextlib.closing(store.open_catalog_db(self.env)) as catalog:
            for root in (self.repo, self.worktree):
                store.register_project(catalog, root, self.env)
                store.open_project_db(root, self.env).close()
            catalog.commit()

    def put(self, root, msg_id, at=100.0, text=None, reference=SHARED, state='open', client='claude', session=None,
            origin_name='operator', answer='an answer', ended_at=None, reconciled_to=None):
        """One message, with its turn unless `answer` is False, in the store of `root`."""
        session = session or f'ses-{msg_id}'
        with contextlib.closing(store.open_project_db(root, self.env)) as conn:
            store.upsert_session(conn, client, session, str(root), 'cli', 'sonnet', at, at)
            if answer is not False:
                store.upsert_turn(conn, client, session, SimpleNamespace(
                    id=f'turn-{msg_id}', started_at=at, ended_at=ended_at, final_answer=answer, files=[], commands=[]))
            store.insert_message(conn, client, session, msg_id, None if answer is False else f'turn-{msg_id}', at,
                                 text or f'PROMPT of {msg_id}', origin_name, 'explicit-prompt', reference, state)
            conn.execute('UPDATE messages SET reconciled_to=? WHERE msg_id=?', (reconciled_to, msg_id))
            conn.commit()

    def leave_recovery_row(self, root, table, **row):
        """What a rebuild interrupted halfway leaves in the store: a record it has yet to restore."""
        self.query('CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)', root=root)
        self.query('INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)', table, json.dumps(row), root=root)

    def saved_turn(self, root, msg_id, answer, ended_at):
        self.leave_recovery_row(root, 'turns', client='claude', session_id=f'ses-{msg_id}', turn_id=f'turn-{msg_id}',
                                started_at=100.0, ended_at=ended_at, final_answer=answer, files_json='["a.py"]', commands_json='[]')

    def put_colliding_messages(self, client='claude', main=None):
        self.put(main or self.repo, 'in-main', text='MAIN-PROMPT stay open', client=client)
        self.put(self.worktree, 'in-wt', 200.0, 'WT-PROMPT nothing durable', state='nothing-durable', client=client)

    def message(self, msg_id):
        row, = self.query(self.MESSAGE, msg_id)
        return row

    def show(self, reference):
        return json.loads(self.cli_out('show', reference, '--json'))

    def search(self, *args):
        return json.loads(self.cli_out('search', *args, '--json'))

    def consolidate(self):
        store.consolidate_legacy_stores(str(self.repo), [str(self.worktree)], env=self.env)

    def assert_both_messages_kept(self):
        """Each message under its own reference, found under it, in the main worktree's store."""
        self.assertFalse(self.legacy.exists(), 'the old store retires once its rows are kept')
        main, moved = self.message('in-main'), self.message('in-wt')
        self.assertEqual((main['reference'], main['state']), (self.SHARED, 'open'))
        self.assertTrue(moved['reference'].startswith('op-'))
        self.assertNotEqual(moved['reference'], self.SHARED)
        self.assertEqual((moved['state'], moved['origin']), ('nothing-durable', 'operator'))
        for row in (main, moved):
            self.assertEqual((row['found_under'], row['found_as'], row['is_operator']), (row['reference'], 'operator', 1))
        return moved

    def test_global_search_finds_a_worktree_store_before_any_local_search(self):
        other = self.make_repo('a-first')
        self.put_colliding_messages(main=other)
        with contextlib.closing(store.open_catalog_db(self.env)) as catalog:
            store.register_project(catalog, other, self.env)
            catalog.execute('DELETE FROM projects WHERE root=?', (str(self.repo),))
            catalog.commit()
        canonical = paths.project_db_path(self.repo, self.env, ensure=False)
        canonical.unlink()
        out = self.cli_out('search', '--all-projects', 'WT-PROMPT', '--json', cwd=str(other))
        self.assertEqual([(hit['project'], hit['reference']) for hit in json.loads(out)], [(str(self.repo), self.SHARED)])
        self.assertTrue(canonical.exists())
        self.assertFalse(self.legacy.exists())

    def test_the_commands_show_and_find_both_messages_that_share_a_reference(self):
        self.put_colliding_messages()
        shown = self.show(self.SHARED)
        self.assertEqual((shown['msg_id'], shown['state'], shown['reference']), ('in-main', 'open', self.SHARED))
        self.assert_both_messages_kept()
        self.assertEqual([hit['reference'] for hit in self.search('MAIN-PROMPT')], [self.SHARED])
        found, = self.search('--operator', 'WT-PROMPT')
        shown = self.show(found['reference'])
        self.assertEqual((shown['msg_id'], shown['state']), ('in-wt', 'nothing-durable'))

    # A failure at each of the three writes that end a consolidation, then a second attempt.

    def put_tracked_messages(self):
        self.put_colliding_messages()
        self.catalog('INSERT INTO files(client, path, session_id, project_root, kind, inode, size, cursor, status, last_scanned_at) '
                     "VALUES('claude', '/fx/wt.jsonl', 'ses-in-wt', ?, 'session', 1, 10, '10', 'complete', 200.0)", str(self.worktree))

    def tracked(self):
        return (self.catalog('SELECT project_root FROM files')[0]['project_root'],
                bool(self.catalog('SELECT 1 FROM projects WHERE root=?', str(self.worktree))))

    def assert_worktree_store_intact(self):
        self.assertTrue(self.legacy.exists())
        self.assertEqual(self.query("SELECT state, reference FROM messages WHERE msg_id='in-wt'", root=self.worktree),
                         [{'state': 'nothing-durable', 'reference': self.SHARED}])
        self.assertEqual(self.tracked(), (str(self.worktree), True))

    def assert_second_attempt_completes(self):
        self.assertEqual(self.show(self.SHARED)['msg_id'], 'in-main')
        self.assert_both_messages_kept()
        self.assertEqual(self.tracked(), (str(self.repo), False))

    def test_a_failed_copy_leaves_the_worktree_store_intact(self):
        self.put_tracked_messages()
        self.query("CREATE TRIGGER fail BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'simulated'); END")
        with self.assertRaises(sqlite3.DatabaseError):
            self.consolidate()
        self.assert_worktree_store_intact()
        self.query('DROP TRIGGER fail')
        self.assert_second_attempt_completes()

    def test_a_failed_retirement_rolls_back_both_databases(self):
        self.put_tracked_messages()
        self.catalog("CREATE TRIGGER fail BEFORE DELETE ON projects BEGIN SELECT RAISE(ABORT, 'simulated'); END")
        self.assertNotEqual(self.cli('show', self.SHARED).returncode, 0)
        self.assert_worktree_store_intact()
        self.assertEqual(self.query(self.MESSAGE, 'in-wt'), [])
        self.catalog('DROP TRIGGER fail')
        self.assert_second_attempt_completes()

    @contextlib.contextmanager
    def failing_catalog_commit(self):
        """The first commit of the catalog fails, after the target store's own has gone through."""
        real, commits = store.open_catalog_db, []

        class Catalog:
            def __init__(self, conn):
                self._conn = conn

            def commit(self):
                commits.append(1)
                if len(commits) == 1:
                    raise sqlite3.OperationalError('simulated catalog commit failure')
                return self._conn.commit()

            def __getattr__(self, name):
                return getattr(self._conn, name)

        with mock.patch.object(store, 'open_catalog_db', side_effect=lambda env=None: Catalog(real(env))):
            with self.assertRaises(sqlite3.OperationalError):
                yield

    def test_a_failed_catalog_commit_is_completed_by_the_next_command(self):
        self.put_tracked_messages()
        with self.failing_catalog_commit():
            self.consolidate()
        self.assert_worktree_store_intact()
        self.assert_second_attempt_completes()

    def test_an_agy_match_follows_its_message_to_the_new_reference_even_after_a_failure(self):
        self.put_colliding_messages(client='agy')
        with contextlib.closing(store.open_catalog_db(self.env)) as catalog:
            store.record_agy_bound_match(catalog, str(self.worktree), 'ses-in-wt', 'in-wt', self.SHARED)
            catalog.execute("CREATE TRIGGER fail BEFORE UPDATE ON agy_bound_matches BEGIN SELECT RAISE(ABORT, 'simulated'); END")
            catalog.commit()
        with self.assertRaises(sqlite3.DatabaseError):
            self.consolidate()
        self.assertTrue(self.legacy.exists())
        self.catalog('DROP TRIGGER fail')
        self.consolidate()
        moved = self.assert_both_messages_kept()
        self.assertEqual(self.catalog('SELECT project_root, reference FROM agy_bound_matches'),
                         [{'project_root': str(self.repo), 'reference': moved['reference']}])

    def test_agy_match_times_of_two_messages_stay_apart_even_after_a_failure(self):
        session = 'ses-agy'
        self.put(self.repo, 'in-main', client='agy', session=session, state='reconciled', reconciled_to='docs/a.md')
        self.put(self.worktree, 'in-wt', 103.0, client='agy', session=session)
        self.catalog('CREATE TABLE IF NOT EXISTS agy_loose_matches_legacy(project_root TEXT NOT NULL, session_id TEXT NOT NULL, '
                     'reference TEXT NOT NULL, matched_at REAL, PRIMARY KEY(project_root, session_id, reference))')
        for root, at in ((self.repo, 100.0), (self.worktree, 103.0)):
            self.catalog('INSERT INTO agy_loose_matches_legacy VALUES(?,?,?,?)', str(root), session, self.SHARED, at)

        def matches():
            return [tuple(row.values()) for row in self.catalog(
                'SELECT project_root, reference, matched_at FROM agy_loose_matches_legacy ORDER BY matched_at')]

        with self.failing_catalog_commit():
            self.consolidate()
        self.assertTrue(self.legacy.exists())
        self.assertEqual(matches(), [(str(self.repo), self.SHARED, 100.0), (str(self.worktree), self.SHARED, 103.0)])
        shown = self.show(self.SHARED)
        self.assertEqual((shown['msg_id'], shown['state'], shown['reconciled_to']), ('in-main', 'reconciled', 'docs/a.md'))
        self.assertFalse(self.legacy.exists())
        moved = self.message('in-wt')
        self.assertNotEqual(moved['reference'], self.SHARED)
        self.assertEqual(moved['state'], 'open')
        self.assertEqual(matches(), [(str(self.repo), self.SHARED, 100.0), (str(self.repo), moved['reference'], 103.0)])

    def test_a_search_row_left_under_the_shared_reference_is_repaired(self):
        self.put_colliding_messages()  # an interrupted older version wrote the search row first
        self.query('INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
                   "VALUES('WT-PROMPT nothing durable', 'claude:ses-in-wt:msg:in-wt', 'claude', 'ses-in-wt', 200.0, 'operator', 1, ?)",
                   self.SHARED)
        self.show(self.SHARED)
        self.assert_both_messages_kept()

    def test_a_missing_search_row_is_written_again(self):
        self.put_colliding_messages()
        self.query("DELETE FROM search WHERE locator='claude:ses-in-wt:msg:in-wt'", root=self.worktree)
        self.show(self.SHARED)
        self.assert_both_messages_kept()
        self.assertEqual(len(self.search('WT-PROMPT')), 1)

    def test_a_message_the_main_store_held_as_unknown_becomes_the_operators(self):
        self.put_colliding_messages()
        self.put(self.repo, 'in-wt', 200.0, 'WT-PROMPT nothing durable', reference=None, state=None, origin_name='unknown')
        self.show(self.SHARED)
        self.assert_both_messages_kept()

    def test_a_rebuild_interrupted_in_either_store_loses_no_message_state_or_answer(self):
        for interrupted in ('worktree', 'repo'):
            with self.subTest(interrupted=interrupted):
                self.start_both_stores()
                self.put_colliding_messages()
                # It stops right after saving its recovery rows and emptying the live tables.
                store.open_project_db(getattr(self, interrupted), self.env, rebuild=True).close()
                self.assertEqual(len(self.search('--operator', 'PROMPT')), 2)
                self.assert_both_messages_kept()
                self.assertEqual(len(self.search('an answer')), 2)

    def test_the_complete_answer_replaces_a_missing_or_partial_one_wherever_it_was_saved(self):
        # (live answer, the store holding the live turn, where the complete one is)
        cases = {'a': (None, self.repo, 'worktree store'), 'b': ('Partial text', self.repo, 'worktree store'),
                 'c': (None, self.repo, 'recovery rows'), 'd': ('Partial text', self.repo, 'recovery rows'),
                 'e': (None, self.worktree, 'recovery rows')}
        for index, (name, (live, root, saved_in)) in enumerate(cases.items()):
            self.put(root, name, reference=f'op-answer000{index}', answer=live)
            if saved_in == 'recovery rows':
                self.saved_turn(root, name, f'COMPLETE{name} answer', 105.0)
            else:
                self.put(self.worktree, name, reference=f'op-answer000{index}', answer=f'COMPLETE{name} answer', ended_at=105.0)
        self.show('op-answer0000')
        self.assertFalse(self.legacy.exists())
        for step in ('consolidation', 'rebuild'):
            if step == 'rebuild':
                self.cli_out('import', '--rebuild')
            for name in cases:
                with self.subTest(case=cases[name], after=step):
                    row = self.message(name)
                    self.assertEqual((row['final_answer'], row['ended_at']), (f'COMPLETE{name} answer', 105.0))
                    self.assertEqual(self.column('SELECT count(*) FROM search WHERE search MATCH ?', f'COMPLETE{name}'), [1])

    def test_the_same_text_typed_twice_stays_two_messages(self):
        # The first occurrence is known from the prompt history alone, so it has no turn.
        for name, gap in (('apart', 100.0), ('close', 3.0)):
            options = {'text': f'REPEATED {name}', 'reference': f'op-{name}00001', 'session': f'ses-{name}'}
            self.put(self.repo, f'{name}-1', state='reconciled', reconciled_to='docs/a.md', answer=False, **options)
            self.put(self.worktree, f'{name}-2', 100.0 + gap, **options)
        self.assertEqual(len(self.search('REPEATED', '--operator')), 4)
        for name in ('apart', 'close'):
            first, second = self.message(f'{name}-1'), self.message(f'{name}-2')
            self.assertEqual((first['reference'], first['state'], first['reconciled_to']), (f'op-{name}00001', 'reconciled', 'docs/a.md'))
            self.assertEqual((second['state'], second['reconciled_to']), ('open', None))
            self.assertTrue(second['reference'].startswith('op-'))
            self.assertNotEqual(second['reference'], first['reference'])

    def test_an_empty_live_message_gets_its_saved_text_turn_and_state_back(self):
        with contextlib.closing(store.open_project_db(self.repo, self.env)) as conn:
            store.upsert_session(conn, 'claude', 'ses-empty', str(self.repo), 'cli', 'sonnet', 100.0, 105.0)
            store.insert_message(conn, 'claude', 'ses-empty', 'empty', None, None, '', 'operator', 'explicit-prompt',
                                 self.SHARED, None, incomplete=True)
            conn.commit()
        self.saved_turn(self.repo, 'empty', 'saved answer', 105.0)
        self.leave_recovery_row(self.repo, 'messages', client='claude', session_id='ses-empty', msg_id='empty', turn_id='turn-empty',
                                at=100.0, text='RECOVERED prompt', origin='operator', origin_rule='explicit-prompt',
                                reference=self.SHARED, state='open', reconciled_to=None, incomplete=0)
        self.put(self.worktree, 'in-wt', 200.0, reference='op-other00001')
        self.show(self.SHARED)
        for step in ('consolidation', 'rebuild'):
            with self.subTest(after=step):
                if step == 'rebuild':
                    self.cli_out('import', '--rebuild')
                row = self.message('empty')
                self.assertEqual((row['text'], row['turn_id'], row['at'], row['state']), ('RECOVERED prompt', 'turn-empty', 100.0, 'open'))
                self.assertEqual(self.column("SELECT count(*) FROM search WHERE search MATCH 'RECOVERED' AND is_operator=1"), [1])

    HANDOFF = '- Goal: g\n- Constraints: c\n- Decided: d\n- Rejected: r\n- State: s\n- Next: n\n- Ask: None'

    def test_a_valid_handoff_replaces_an_incomplete_one_and_takes_nothing_from_it(self):
        # (session, tokens the incomplete one recorded, tokens the valid one recorded)
        for session, stub_tokens, tokens in (('measured', 9100, 9200), ('unmeasured', 1234, None)):
            for root, text, count, missing in ((self.repo, '- Goal: a stub', stub_tokens, ['State', 'Next']),
                                               (self.worktree, self.HANDOFF, tokens, [])):
                with contextlib.closing(store.open_project_db(root, self.env)) as conn:
                    store.upsert_session(conn, 'claude', session, str(root), 'cli', 'sonnet', 200.0, 210.0)
                    store.insert_checkpoint(conn, 'claude', session, f'turn-{session}', 205.0 if root == self.worktree else 202.0,
                                            text, count, missing)
                    conn.commit()
        # A recovery row of a table retired since is passed over.
        self.leave_recovery_row(self.repo, 'checkpoint_requests', client='claude', session_id='measured', at=100.0,
                                context_tokens=8000, threshold=10000, window_size=20000, source='stop', answered_at=105.0)
        for step in ('consolidation', 'rebuild'):
            with self.subTest(after=step):
                if step == 'rebuild':
                    self.cli_out('import', '--rebuild')
                self.assertEqual(json.loads(self.cli_out('status', '--json'))['checkpoints']['claude'], 2)
                self.assertEqual(self.query('SELECT session_id, at, text, context_tokens, missing_fields_json FROM checkpoints ORDER BY session_id'),
                                 [{'session_id': session, 'at': 205.0, 'text': self.HANDOFF, 'context_tokens': tokens, 'missing_fields_json': '[]'}
                                  for session, tokens in (('measured', 9200), ('unmeasured', None))])

    def test_a_recovered_delivery_record_keeps_agy_from_getting_the_text_twice(self):
        self.add_profile()
        session = 'ses-agy'
        transcript = self.base / 'home/.gemini/antigravity-cli/conversations' / session / 'transcript.jsonl'
        transcript.parent.mkdir(parents=True)
        transcript.write_text(json.dumps({
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': '2026-01-01T00:01:45Z',
            'content': '<USER_REQUEST>\nContinue after compaction\n</USER_REQUEST>'}) + '\n')
        self.put(self.repo, 'dlv', 90.0, client='agy', session=session, ended_at=95.0)
        for root in (self.repo, self.worktree):
            with contextlib.closing(store.open_project_db(root, self.env)) as conn:
                store.upsert_session(conn, 'agy', session, str(root), 'cli', 'neon', 90.0, 105.0)
                store.insert_compaction(conn, 'agy', session, SimpleNamespace(
                    at=100.0, trigger='auto', pre_tokens=1800, post_tokens=400, model='neon', window=2000))
                store.insert_after_compaction_delivery(conn, 'agy', session, 101.0, None, None)
                conn.commit()
        self.leave_recovery_row(self.worktree, 'after_compaction_deliveries', client='agy', session_id=session, at=101.0,
                                bytes=512, compaction_at=100.0)
        self.cli_out('status')
        self.assertEqual(self.query('SELECT at, bytes, compaction_at FROM after_compaction_deliveries'),
                         [{'at': 101.0, 'bytes': 512, 'compaction_at': 100.0}])
        out = self.cli_out('hook', 'PreInvocation', '--client', 'agy', input=json.dumps({
            'conversationId': session, 'rootConversationId': session, 'workspacePaths': [str(self.repo)],
            'transcriptPath': str(transcript), 'lastUserInput': 'Continue after compaction', 'invocationNum': 0}))
        self.assertEqual(out.strip(), '')


class HandoffAndAnswerRebuildTests(MemoryCase):
    def test_the_next_rebuild_finishes_an_interrupted_one_with_or_without_a_status_first(self):
        for commands in ([['import', '--rebuild']], [['status'], ['import', '--rebuild']]):
            with self.subTest(commands=commands):
                shutil.rmtree(self.store_root, ignore_errors=True)
                with contextlib.closing(store.open_project_db(self.repo, self.env)) as conn:
                    store.upsert_session(conn, 'claude', 'sid', str(self.repo), 'cli', 'sonnet', 100.0, 105.0)
                    store.upsert_turn(conn, 'claude', 'sid', SimpleNamespace(
                        id='turn', started_at=100.0, ended_at=None, final_answer='Partial answer', files=[], commands=[]))
                    store.insert_message(conn, 'claude', 'sid', 'm', 'turn', 100.0, 'a prompt', 'operator', 'explicit-prompt', 'op-stand001', 'open')
                    conn.executescript(
                        'CREATE TABLE _layout_migration_preserved(client TEXT, session_id TEXT, msg_id TEXT, reference TEXT, state TEXT, '
                        'reconciled_to TEXT, origin TEXT, origin_rule TEXT, PRIMARY KEY(client, session_id, msg_id));'
                        'CREATE TABLE _layout_migration_preserved_extra(table_name TEXT, row_json TEXT);'
                        "INSERT INTO _layout_migration_preserved VALUES('claude', 'sid', 'm', 'op-stand001', 'reconciled', 'docs/s.md', "
                        "'operator', 'explicit-prompt');")
                    conn.execute("INSERT INTO _layout_migration_preserved_extra VALUES('turns', ?)", (json.dumps({
                        'client': 'claude', 'session_id': 'sid', 'turn_id': 'turn', 'started_at': 100.0, 'ended_at': 105.0,
                        'final_answer': 'COMPLETE saved answer', 'files_json': '[]', 'commands_json': '[]'}),))
                    conn.commit()
                for command in commands:
                    self.cli_out(*command)
                shown = json.loads(self.cli_out('show', 'op-stand001', '--json'))
                self.assertEqual((shown['turn']['final_answer'], shown['turn']['ended_at']), ('COMPLETE saved answer', 105.0))
                self.assertEqual((shown['state'], shown['reconciled_to']), ('reconciled', 'docs/s.md'))
                self.assertEqual(self.column("SELECT count(*) FROM search WHERE search MATCH 'COMPLETE'"), [1])

    def test_an_agy_handoff_survives_a_rebuild_whether_written_by_hand_or_asked_for(self):
        """`recall` once asked for a hand-off at the end of a turn; that request is still in old
        transcripts, in the same second as the answer."""
        agy = self.base / 'home/.gemini/antigravity-cli'
        user = {'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': '2026-01-01T00:01:08Z',
                'content': '<USER_REQUEST>\nAGY-ORDER\n</USER_REQUEST>'}
        handoff = {'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 2000,
                   'cache_read_tokens': 0, 'created_at': '2026-01-01T00:01:10Z',
                   'content': '===PA2S-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: Keep same-second order\n- Constraints: None\n'
                              '- Decided: d\n- Rejected: r\n- State: s\n- Next: n\n- Ask: None\n===PA2S-CHECKPOINT-END==='}
        asked = [dict(handoff, content='Initial reply.', created_at='2026-01-01T00:01:09Z'),
                 {'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': '2026-01-01T00:01:10Z',
                  'content': '<SYSTEM_MESSAGE>\nStop hook blocked termination: <pa2s-memory kind="checkpoint-request">\n'
                             'Write checkpoint\n</pa2s-memory>\n</SYSTEM_MESSAGE>'}]
        sessions = {'by-hand': [user, handoff], 'asked-for': [user, *asked, handoff]}
        agy.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(str(agy / 'conversation_summaries.db'))) as conn:
            conn.execute('CREATE TABLE conversation_summaries(conversation_id TEXT PRIMARY KEY, title TEXT, '
                         'parent_conversation_id TEXT, nesting_depth INTEGER, workspace_uris TEXT)')
            for session, steps in sessions.items():
                path = agy / 'brain' / session / '.system_generated/logs/transcript_full.jsonl'
                path.parent.mkdir(parents=True)
                path.write_text(''.join(json.dumps(dict(step, step_index=index)) + '\n' for index, step in enumerate(steps)))
                conn.execute('INSERT INTO conversation_summaries VALUES(?,?,?,?,?)',
                             (session, 't', '', 0, json.dumps([self.repo.as_uri()])))
            conn.commit()
        (agy / 'history.jsonl').write_text(''.join(json.dumps({
            'display': 'AGY-ORDER', 'timestamp': 1767225668000, 'workspace': str(self.repo), 'conversationId': session}) + '\n'
            for session in sessions))
        self.imp(client='agy')
        self.imp(client='agy', rebuild=True)
        status = json.loads(self.cli_out('status', '--json'))
        self.assertEqual(status['checkpoints']['agy'], 2)
        self.assertNotIn('checkpoint_requests_pending', status)
        with contextlib.closing(store.open_project_db(self.repo, self.env)) as conn:
            for session in sessions:
                self.assertIn('Keep same-second order', checkpoint.latest_valid_checkpoint(conn, 'agy', session)[2])


if __name__ == '__main__':
    unittest.main()
