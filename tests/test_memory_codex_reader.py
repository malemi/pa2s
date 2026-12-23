"""Deterministic tests for shared/memory/codex_reader.py: multi-segment session stitching (gap
C) and structured file-change attribution (gap D), against invented fixture rollouts.

No text from a real session appears here; every id, path and command below is invented.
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

from memory import codex_reader, importer, store  # noqa: E402


def _record(kind, payload, at='2026-01-01T00:00:0{}Z'):
    return {'type': kind, 'timestamp': at, 'payload': payload}


class CodexSegmentStitchingTests(unittest.TestCase):
    """Gap C: a resumed Codex session can span `rollout-<ts>-<id>.jsonl` and
    `rollout-<ts>-<id>_<segment>.jsonl`, chained through `history_base`; one session, no record
    stored twice, under the first segment's own id."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.codex_home = base / 'codex-home'
        self.day_dir = self.codex_home / 'sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CODEX_HOME=str(self.codex_home),
                        CLAUDE_CONFIG_DIR=str(base / 'claude-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))

    def write_rollout(self, name, records):
        path = self.day_dir / name
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        return path

    def first_segment_records(self, root_id, cwd):
        return [
            _record('session_meta', {'id': root_id, 'session_id': root_id, 'cwd': cwd,
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            _record('response_item', {'type': 'message', 'role': 'user', 'id': 'seg1-msg-1',
                                       'content': [{'type': 'input_text', 'text': 'FIXTURE-SEGMENT-ONE first question'}],
                                       'content_item_kinds': ['user.text']}, at='2026-01-01T00:00:01Z'),
            _record('response_item', {'type': 'message', 'role': 'assistant', 'id': 'seg1-answer-1',
                                       'content': [{'type': 'output_text', 'text': 'FIXTURE-SEGMENT-ONE-ANSWER'}]},
                   at='2026-01-01T00:00:02Z'),
        ]

    def second_segment_records(self, root_id, segment_id, cwd):
        # Real evidence (not the probe's own wording): every segment's `id`/`session_id` stays
        # the *root*'s, constant across the whole chain; only `history_base.thread_id` (naming
        # the segment immediately before this one, irrelevant to session identity) varies.
        return [
            _record('session_meta', {'id': root_id, 'session_id': root_id, 'cwd': cwd,
                                      'source': 'vscode', 'originator': 'codex-tui',
                                      'history_base': {'thread_id': root_id, 'end_ordinal_exclusive': 3,
                                                       'end_byte_offset': 999}}, at='2026-01-02T00:00:00Z'),
            _record('response_item', {'type': 'message', 'role': 'user', 'id': 'seg2-msg-1',
                                       'content': [{'type': 'input_text', 'text': 'FIXTURE-SEGMENT-TWO second question'}],
                                       'content_item_kinds': ['user.text']}, at='2026-01-02T00:00:01Z'),
            _record('response_item', {'type': 'message', 'role': 'assistant', 'id': 'seg2-answer-1',
                                       'content': [{'type': 'output_text', 'text': 'FIXTURE-SEGMENT-TWO-ANSWER'}]},
                   at='2026-01-02T00:00:02Z'),
        ]

    def test_two_segments_resolve_to_one_session_under_the_first_segment_id(self):
        root_id, segment_id = '01afixtureroot0000000000000000000a', '01afixturesegmnt00000000000000000b'
        cwd = str(self.repo)
        self.write_rollout(f'rollout-2026-01-01T00-00-00-{root_id}.jsonl', self.first_segment_records(root_id, cwd))
        self.write_rollout(f'rollout-2026-01-02T00-00-00-{root_id}_{segment_id}.jsonl',
                          self.second_segment_records(root_id, segment_id, cwd))

        entries = list(codex_reader.discover_session_files(self.env))
        self.assertEqual(len(entries), 2)
        self.assertEqual({entry.session_id for entry in entries}, {root_id})

        stats = importer.import_project(self.repo, env=self.env, clients=['codex'])
        self.assertEqual(stats['codex']['files_scanned'], 2)
        conn = store.open_project_db(self.repo, self.env)
        rows = conn.execute("SELECT msg_id, text FROM messages WHERE client='codex' ORDER BY at").fetchall()
        sessions = conn.execute("SELECT session_id FROM sessions WHERE client='codex'").fetchall()
        conn.close()
        self.assertEqual([row['session_id'] for row in sessions], [root_id])
        self.assertEqual([row['msg_id'] for row in rows], ['seg1-msg-1', 'seg2-msg-1'])

        # Re-importing, in any order of file discovery, never stores a record twice.
        importer.import_project(self.repo, env=self.env, clients=['codex'])
        conn = store.open_project_db(self.repo, self.env)
        count = conn.execute("SELECT count(*) AS n FROM messages WHERE client='codex'").fetchone()['n']
        conn.close()
        self.assertEqual(count, 2)

    def test_segment_discovered_before_its_predecessor_still_resolves_correctly(self):
        # The day-directory sort visits the segment's own later date first only if the
        # predecessor is in a *later*-sorting directory; exercise the reverse-order case
        # directly by writing the segment into an earlier day directory than its predecessor.
        root_id, segment_id = '01afixturerootB000000000000000000a', '01afixturesegmntB00000000000000000b'
        cwd = str(self.repo)
        early_dir = self.codex_home / 'sessions/2025/12/31'
        early_dir.mkdir(parents=True)
        with open(early_dir / f'rollout-2025-12-31T00-00-00-{root_id}_{segment_id}.jsonl', 'w') as handle:
            for record in self.second_segment_records(root_id, segment_id, cwd):
                handle.write(json.dumps(record) + '\n')
        self.write_rollout(f'rollout-2026-01-01T00-00-00-{root_id}.jsonl', self.first_segment_records(root_id, cwd))

        entries = list(codex_reader.discover_session_files(self.env))
        self.assertEqual({entry.session_id for entry in entries}, {root_id})


class CodexFileChangeTests(unittest.TestCase):
    """Gap D: a Codex turn's changed files come from the structured `FileChange` item a
    `item_completed` event carries, not from shell-command text."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        self.day_dir = base / 'codex-home/sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)

    def test_filechange_item_names_the_turn_files(self):
        session_id = '01afixturefilechange0000000000000a'
        cwd = str(self.repo)
        records = [
            _record('session_meta', {'id': session_id, 'session_id': session_id, 'cwd': cwd,
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            _record('response_item', {'type': 'message', 'role': 'user', 'id': 'fc-msg-1',
                                       'content': [{'type': 'input_text', 'text': 'FIXTURE-EDIT please fix the widget'}],
                                       'content_item_kinds': ['user.text']}, at='2026-01-01T00:00:01Z'),
            _record('event_msg', {'type': 'item_completed', 'item': {
                'id': 'item-1', 'type': 'FileChange', 'status': 'completed', 'stdout': '', 'stderr': '',
                'changes': {'/repo/widget.py': {'type': 'update', 'content': 'diff'},
                           '/repo/widget_test.py': {'type': 'add', 'content': 'diff2'}}}},
                   at='2026-01-01T00:00:02Z'),
            _record('response_item', {'type': 'message', 'role': 'assistant', 'id': 'fc-answer-1',
                                       'content': [{'type': 'output_text', 'text': 'FIXTURE-EDIT-DONE'}]},
                   at='2026-01-01T00:00:03Z'),
        ]
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        from memory.reader import session_file
        entry = session_file(path, 'codex', session_id)
        result = codex_reader.read_session(entry, None)
        self.assertEqual(len(result.turns), 1)
        turn = result.turns[0]
        self.assertEqual(sorted(turn.files), ['/repo/widget.py', '/repo/widget_test.py'])


class CodexMessageWithoutIdTests(CodexFileChangeTests):
    """A rollout of an older client carries no id on a message; the reader derives a stable one."""

    test_filechange_item_names_the_turn_files = None

    def test_message_without_an_id_gets_the_same_derived_id_on_every_read(self):
        session_id = '01afixturenoid000000000000000000a'
        records = [
            _record('session_meta', {'id': session_id, 'session_id': session_id, 'cwd': str(self.repo),
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            _record('response_item', {'type': 'message', 'role': 'user',
                                       'content': [{'type': 'input_text', 'text': 'FIXTURE-NOID first'}]},
                   at='2026-01-01T00:00:01Z'),
            _record('response_item', {'type': 'message', 'role': 'user',
                                       'content': [{'type': 'input_text', 'text': 'FIXTURE-NOID second'}]},
                   at='2026-01-01T00:00:02Z'),
        ]
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        from memory.reader import session_file
        first = [m.id for m in codex_reader.read_session(session_file(path, 'codex', session_id), None).messages]
        second = [m.id for m in codex_reader.read_session(session_file(path, 'codex', session_id), None).messages]
        self.assertEqual(len(first), 2)
        self.assertTrue(all(isinstance(i, str) and i for i in first))
        self.assertNotEqual(first[0], first[1])
        self.assertEqual(first, second)


class CodexContentItemKindsTests(unittest.TestCase):
    """D10 (native): the client's own mark of an injected class lives at
    `payload.internal_chat_message_metadata_passthrough.content_item_kinds`, not directly on
    `payload` — reading the wrong place left an AGENTS.md dump stored as `unknown`, never
    `client`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.day_dir = base / 'codex-home/sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)

    def test_nested_content_item_kinds_marks_an_instruction_dump_as_injected(self):
        session_id = '01afixturecontentkinds00000000000a'
        records = [
            _record('session_meta', {'id': session_id, 'session_id': session_id, 'cwd': '/repo',
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'ck-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FIXTURE-AGENTSMD-DUMP instructions follow'}],
                'internal_chat_message_metadata_passthrough': {
                    'content_item_kinds': ['agents_md.instructions', 'environments.environment_context']}}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:02Z', 'payload': {
                'type': 'message', 'id': 'ck-msg-2', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FIXTURE-TYPED-TWO hello'}],
                'internal_chat_message_metadata_passthrough': {'content_item_kinds': ['user.text']}}},
        ]
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        from memory.reader import session_file
        entry = session_file(path, 'codex', session_id)
        result = codex_reader.read_session(entry, None)
        marks = {message.id: message.client_marked_origin for message in result.messages}
        self.assertEqual(marks['ck-msg-1'], 'injected')
        self.assertIsNone(marks['ck-msg-2'])


class CodexCompactionSizeTests(unittest.TestCase):
    """D7/check 9: a compaction's size is the input tokens of the last request before it, from
    the `token_count` event's own `info`, with the model window in force — never the thread's
    cumulative `token_usage_record`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.day_dir = base / 'codex-home/sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)

    def _token_count(self, at, input_tokens, window=258400):
        return {'type': 'event_msg', 'timestamp': at, 'payload': {
            'type': 'token_count',
            'info': {'last_token_usage': {'input_tokens': input_tokens}, 'model_context_window': window}}}

    def test_compaction_size_comes_from_token_count_not_cumulative_usage(self):
        session_id = '01afixturecompactsize000000000000a'
        records = [
            _record('session_meta', {'id': session_id, 'session_id': session_id, 'cwd': '/repo',
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'cs-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FIXTURE-CS-ONE'}]}},
            self._token_count('2026-01-01T00:00:02Z', 220000),
            # A huge, unrelated cumulative counter: must never leak into pre_tokens.
            {'type': 'token_usage_record', 'timestamp': '2026-01-01T00:00:02Z',
             'payload': {'thread_token_usage': {'total_tokens': 999999999}}},
            _record('compacted', {'message': ''}, at='2026-01-01T00:00:03Z'),
            self._token_count('2026-01-01T00:00:04Z', 4000),
        ]
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        from memory.reader import session_file
        entry = session_file(path, 'codex', session_id)
        result = codex_reader.read_session(entry, None)
        # The reader may report the one logical compaction as two list entries within a single
        # call (the first sighting with its post size still unknown, a second once a later
        # `token_count` fills it in) — `store.insert_compaction`'s own upsert is what collapses
        # these to one row (CodexIncrementalReadTests covers that collapsing through the real
        # importer); here, the LAST entry for this `at` carries the final, correct values.
        same_at = [c for c in result.compactions if c.at == result.compactions[-1].at]
        compaction = same_at[-1]
        self.assertEqual(compaction.pre_tokens, 220000)
        self.assertEqual(compaction.post_tokens, 4000)
        self.assertEqual(compaction.window, 258400)


class CodexCompactionModelTests(unittest.TestCase):
    """Task item 6: a compaction carries the model *in force at that compaction*, never the
    session's own last model -- a `thread_settings_applied` record after an earlier compaction
    switched models must not retroactively relabel that earlier one (the verifier's real-data
    repro: "12 of 77 Codex rows carry the session's last model, not the model in force")."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.day_dir = base / 'codex-home/sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)

    def _token_count(self, at, input_tokens, window=258400):
        return {'type': 'event_msg', 'timestamp': at, 'payload': {
            'type': 'token_count',
            'info': {'last_token_usage': {'input_tokens': input_tokens}, 'model_context_window': window}}}

    def test_two_compactions_under_two_models_each_keep_their_own(self):
        session_id = '01afixturecompactmodel00000000000a'
        records = [
            _record('session_meta', {'id': session_id, 'session_id': session_id, 'cwd': '/repo',
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            {'type': 'event_msg', 'timestamp': '2026-01-01T00:00:00Z', 'payload': {
                'type': 'thread_settings_applied', 'thread_settings': {'model': 'fixture-model-one'}}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'cm-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FIXTURE-CM-ONE'}]}},
            self._token_count('2026-01-01T00:00:02Z', 220000),
            _record('compacted', {'message': ''}, at='2026-01-01T00:00:03Z'),
            self._token_count('2026-01-01T00:00:04Z', 4000),
            # The session switches models before its second compaction: only this later one may
            # carry the new model.
            {'type': 'event_msg', 'timestamp': '2026-01-01T00:00:05Z', 'payload': {
                'type': 'thread_settings_applied', 'thread_settings': {'model': 'fixture-model-two'}}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:06Z', 'payload': {
                'type': 'message', 'id': 'cm-msg-2', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FIXTURE-CM-TWO'}]}},
            self._token_count('2026-01-01T00:00:07Z', 230000),
            _record('compacted', {'message': ''}, at='2026-01-01T00:00:08Z'),
            self._token_count('2026-01-01T00:00:09Z', 5000),
        ]
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        from memory.reader import session_file
        entry = session_file(path, 'codex', session_id)
        result = codex_reader.read_session(entry, None)
        by_at = {}
        for compaction in result.compactions:
            by_at[compaction.at] = compaction.model  # last entry per `at` carries the final model
        models = sorted(set(by_at.values()))
        self.assertEqual(models, ['fixture-model-one', 'fixture-model-two'])
        first_at = min(c.at for c in result.compactions if c.pre_tokens == 220000)
        second_at = min(c.at for c in result.compactions if c.pre_tokens == 230000)
        self.assertEqual(by_at[first_at], 'fixture-model-one')
        self.assertEqual(by_at[second_at], 'fixture-model-two')


class CodexIncrementalReadTests(unittest.TestCase):
    """The reader resumes an uncompressed, already-seen rollout from its own byte offset,
    parsing only what was appended since the last call (the hook's one-second budget on a large,
    live rollout depends on this), without losing or duplicating anything the full-file read
    would have found."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        self.day_dir = base / 'codex-home/sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)
        self.path = self.day_dir / 'rollout-2026-01-01T00-00-00-01aincrementalfixture00000000a.jsonl'
        self.session_id = '01aincrementalfixture00000000a'

    def _write(self, records, mode='w'):
        with open(self.path, mode) as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def test_second_call_sees_only_new_messages_and_keeps_the_open_turns_files(self):
        from memory.reader import session_file
        cwd = str(self.repo)
        self._write([
            _record('session_meta', {'id': self.session_id, 'session_id': self.session_id, 'cwd': cwd,
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'inc-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FIXTURE-INC-ONE edit the widget'}]}},
            {'type': 'event_msg', 'timestamp': '2026-01-01T00:00:02Z', 'payload': {'type': 'item_completed', 'item': {
                'type': 'FileChange', 'changes': {'/repo/one.py': {'type': 'update'}}}}},
        ])
        entry = session_file(self.path, 'codex', self.session_id)
        first = codex_reader.read_session(entry, None)
        self.assertEqual([m.id for m in first.messages], ['inc-msg-1'])
        self.assertEqual(sorted(first.turns[0].files), ['/repo/one.py'])

        # Grow the live file: a second FileChange on the SAME still-open turn, then a new turn.
        self._write([
            {'type': 'event_msg', 'timestamp': '2026-01-01T00:00:03Z', 'payload': {'type': 'item_completed', 'item': {
                'type': 'FileChange', 'changes': {'/repo/two.py': {'type': 'add'}}}}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:04Z', 'payload': {
                'type': 'message', 'id': 'inc-answer-1', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': 'FIXTURE-INC-ANSWER'}]}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:05Z', 'payload': {
                'type': 'message', 'id': 'inc-msg-2', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FIXTURE-INC-TWO'}]}},
        ], mode='a')
        second = codex_reader.read_session(entry, first.cursor)
        # Only the new message is reported this call (the first one is already stored).
        self.assertEqual([m.id for m in second.messages], ['inc-msg-2'])
        # The turn that was still open across both calls carries BOTH files, not only the new one.
        first_turn = next(t for t in second.turns if t.id == 'inc-msg-1')
        self.assertEqual(sorted(first_turn.files), ['/repo/one.py', '/repo/two.py'])
        self.assertEqual(first_turn.final_answer, 'FIXTURE-INC-ANSWER')

        # Importing both calls through the real importer stores each message/turn exactly once.
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        env = dict(os.environ, HOME=str(Path(self.tmp.name) / 'home'), CODEX_HOME=str(self.day_dir.parents[3]),
                  CLAUDE_CONFIG_DIR=str(Path(self.tmp.name) / 'claude-home-unused'),
                  MRCALL_KIT_MEMORY_HOME=str(Path(self.tmp.name) / 'memory-store'))
        importer.import_project(self.repo, env=env, clients=['codex'])
        conn = store.open_project_db(self.repo, env)
        count = conn.execute("SELECT count(*) AS n FROM messages WHERE client='codex'").fetchone()['n']
        turn_files = conn.execute(
            "SELECT files_json FROM turns WHERE turn_id='inc-msg-1'").fetchone()['files_json']
        conn.close()
        self.assertEqual(count, 2)
        self.assertIn('two.py', turn_files)
        self.assertIn('one.py', turn_files)


class CodexUnreadableAndUnfamiliarTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.day_dir = base / 'codex-home/sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)

    def test_unreadable_rollout_raises_readererror_not_a_crash(self):
        from memory.reader import ReaderError, session_file
        session_id = '01afixtureunreadable0000000000000a'
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        path.write_text(json.dumps(_record('session_meta', {'id': session_id}, '2026-01-01T00:00:00Z')) + '\n')
        os.chmod(path, 0)
        try:
            entry = session_file(path, 'codex', session_id)
            with self.assertRaises(ReaderError):
                codex_reader.read_session(entry, None)
        finally:
            os.chmod(path, 0o600)

    def test_unfamiliar_record_type_is_a_finding_not_skipped_silently(self):
        from memory.reader import session_file
        session_id = '01afixtureunfamiliar00000000000000a'
        records = [
            _record('session_meta', {'id': session_id, 'session_id': session_id, 'cwd': '/repo',
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            _record('brand_new_record_kind', {'x': 1}, at='2026-01-01T00:00:01Z'),
        ]
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        entry = session_file(path, 'codex', session_id)
        result = codex_reader.read_session(entry, None)
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(result.findings[0]['kind'], 'unfamiliar-record-type')

    def test_recognised_but_unacted_on_kinds_never_become_findings(self):
        from memory.reader import session_file
        session_id = '01afixtureknownkinds0000000000000a'
        records = [
            _record('session_meta', {'id': session_id, 'session_id': session_id, 'cwd': '/repo',
                                      'source': 'vscode', 'originator': 'codex-tui'}, at='2026-01-01T00:00:00Z'),
            _record('turn_context', {}, at='2026-01-01T00:00:01Z'),
            _record('world_state', {}, at='2026-01-01T00:00:02Z'),
            _record('inter_agent_communication_metadata', {}, at='2026-01-01T00:00:03Z'),
            {'type': 'token_usage_record', 'timestamp': '2026-01-01T00:00:04Z',
             'payload': {'thread_token_usage': {'total_tokens': 1}}},
        ]
        path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        entry = session_file(path, 'codex', session_id)
        result = codex_reader.read_session(entry, None)
        self.assertEqual(result.findings, [])


class CodexExecCommandExtractionTests(unittest.TestCase):
    """Task item 1's own real-data finding: `_commands_in`'s old `EXEC_CMD` regex,
    `cmd\\s*:\\s*(["'])((?:\\\\.|(?!\\1).)*)\\1`, is a textbook catastrophic-backtracking shape
    (a backreference-guarded negative lookahead competing with an escaped-pair branch at every
    position); one real, non-adversarial `exec` call's `input` (5,440 characters, many quote
    characters, no deliberate attack) cost it 26.2 of a real 28.6-second unbounded read on this
    machine. `_quoted_value_at`'s linear scan replaces it with the same semantics and no
    backtracking at all."""

    def test_extracts_the_quoted_command_exactly_as_the_old_regex_did(self):
        payload = {'name': 'exec', 'input': 'tools.exec_command({cmd:"echo hello world", timeout: 5})'}
        self.assertEqual(codex_reader._commands_in(payload), ['echo hello world'])

    def test_single_quoted_and_escaped_content_round_trips(self):
        payload = {'name': 'exec', 'input': "tools.exec_command({cmd:'echo \\'quoted\\' text'})"}
        self.assertEqual(codex_reader._commands_in(payload), ["echo 'quoted' text"])

    def test_multiple_exec_calls_in_one_input_are_all_found(self):
        payload = {'name': 'exec', 'input': 'tools.exec_command({cmd:"one"}); tools.exec_command({cmd:"two"})'}
        self.assertEqual(codex_reader._commands_in(payload), ['one', 'two'])

    def test_an_unterminated_quote_finds_nothing_never_raises(self):
        payload = {'name': 'exec', 'input': 'tools.exec_command({cmd:"never closes'}
        self.assertEqual(codex_reader._commands_in(payload), [])

    def test_many_quote_characters_inside_the_command_stays_fast(self):
        """The exact shape of the real record that cost the old regex 26.2 seconds: one `cmd:`
        mention, then a single-quote-delimited value containing well over a hundred more single
        quotes before its own closing one -- the old implementation's own worst case. Bounded at
        2 seconds (orders of magnitude above what this actually takes, nowhere near the old
        regex's real-world 26 seconds) so a regression trips this test rather than hanging the
        whole suite."""
        import time
        inner = "it's a 'quoted' value with many 'embedded' quote 'characters' repeated " * 40
        text = "tools.exec_command({cmd:'" + inner.replace("'", "\\'") + "'})"
        start = time.monotonic()
        result = codex_reader._commands_in({'name': 'exec', 'input': text})
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 2.0, f'took {elapsed:.3f}s: the catastrophic-backtracking regression is back')
        self.assertEqual(len(result), 1)
        self.assertIn("it's a 'quoted' value", result[0])


class CodexCompressedRolloutResumptionTests(unittest.TestCase):
    """Task item 1: a compressed `.jsonl.zst` rollout cannot be resumed by byte offset (no seek
    table into compressed data), but it must still make real forward progress call after call
    within a hook's one-second budget instead of re-decompressing and re-parsing from line 1
    every time and never advancing (round 3's own N6 finding: "stuck at 229 of 1,692
    messages"). `zst_line_index` is what lets a later call skip straight past everything an
    earlier one already turned into a `Message`/`Turn`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.day_dir = base / 'codex-home/sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)
        self.session_id = '01afixturezstbudget000000000000000a'
        records = [_record('session_meta', {'id': self.session_id, 'session_id': self.session_id,
                                            'cwd': '/repo', 'source': 'vscode', 'originator': 'codex-tui'},
                           at='2026-01-01T00:00:00Z')]
        for i in range(400):
            records.append({'type': 'response_item', 'timestamp': f'2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z',
                            'payload': {'type': 'message', 'role': 'user', 'id': f'zb-u{i}',
                                        'content': [{'type': 'input_text', 'text': f'FXZB-MSG-{i:04d}'}],
                                        'content_item_kinds': ['user.text']}})
        raw_path = self.day_dir / f'rollout-2026-01-01T00-00-00-{self.session_id}.jsonl'
        with open(raw_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        subprocess.run(['zstd', '-q', '--rm', str(raw_path)], check=True)
        self.path = Path(str(raw_path) + '.zst')

    def test_an_already_expired_deadline_stops_short_then_a_third_call_finishes_it(self):
        """Same two-step convention as the Claude reader's own
        `HookBudgetOnALargeFirstReadTests.test_an_already_expired_deadline_stops_at_a_line_
        boundary_and_resumes`: an already-expired deadline deterministically stops at the first
        every-200-lines checkpoint (line 200 of 401) regardless of this machine's speed. What
        that pins here, specific to a compressed rollout, is the THIRD call: with the deadline
        already past again, the second call cannot get past the very same checkpoint either (its
        own deadline check fires before it can even tell whether line 200 is one to skip or one
        to parse) -- not a bug, the same fixed boundary a real, forward-looking `now + budget`
        deadline does not hit, as the real-data numbers in the task's own report show. A plain,
        unbounded third call is what actually finishes it, and must add every remaining message
        with nothing lost or duplicated against the first call's own partial result.
        """
        import time
        from memory.reader import session_file
        entry = session_file(self.path, 'codex', self.session_id)
        first = codex_reader.read_session(entry, None, deadline=time.monotonic() - 1)
        self.assertTrue(first.incomplete)
        self.assertGreater(len(first.messages), 0)
        self.assertLess(len(first.messages), 400, 'an already-expired deadline must stop short of the whole file')
        second = codex_reader.read_session(entry, first.cursor, deadline=time.monotonic() - 1)
        self.assertTrue(second.incomplete)
        self.assertEqual(second.cursor['zst_line_index'], first.cursor['zst_line_index'],
                         'the same already-past deadline cannot get past the very same fixed checkpoint twice')
        third = codex_reader.read_session(entry, second.cursor, deadline=None)
        self.assertFalse(third.incomplete)
        first_ids = {message.id for message in first.messages}
        third_ids = {message.id for message in third.messages}
        self.assertEqual(first_ids & third_ids, set(), 'nothing may be read twice across the calls')
        self.assertEqual(len(first_ids) + len(third_ids), 400,
                         'every user message must be accounted for exactly once across the two reads')

    def test_a_fully_read_compressed_rollout_reports_complete_and_adds_nothing_twice(self):
        from memory.reader import session_file
        entry = session_file(self.path, 'codex', self.session_id)
        first = codex_reader.read_session(entry, None, deadline=None)
        self.assertFalse(first.incomplete)
        self.assertEqual(len(first.messages), 400)
        second = codex_reader.read_session(entry, first.cursor, deadline=None)
        self.assertFalse(second.incomplete)
        self.assertEqual(second.messages, [])


if __name__ == '__main__':
    unittest.main()
