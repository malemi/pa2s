"""Deterministic tests for shared/memory/codex_reader.py against invented fixture rollouts.

No text from a real session appears here; every id, path and command below is invented.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'shared'))

from memory import codex_reader, importer, store  # noqa: E402
from memory.reader import ReaderError, session_file  # noqa: E402

SESSION = '01afixturesession0000000000000000a'


def _record(kind, payload, second=0, day='2026-01-01'):
    return {'type': kind, 'timestamp': f'{day}T00:{second // 60:02}:{second % 60:02}Z', 'payload': payload}


def _meta(cwd='/repo', day='2026-01-01', **extra):
    return _record('session_meta', {'id': SESSION, 'session_id': SESSION, 'cwd': str(cwd), 'source': 'vscode',
                                    'originator': 'codex-tui', **extra}, day=day)


def _message(second, role, ident, text, day='2026-01-01', **extra):
    payload = {'type': 'message', 'role': role, 'content': [{'type': 'input_text', 'text': text}], **extra}
    if ident:
        payload['id'] = ident
    return _record('response_item', payload, second, day)


def _file_change(second, **changes):
    return _record('event_msg', {'type': 'item_completed', 'item': {
        'type': 'FileChange', 'changes': {f'/repo/{name}.py': {'type': kind} for name, kind in changes.items()}}},
        second)


class CodexRollouts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CODEX_HOME=str(self.base / 'codex-home'),
                        CLAUDE_CONFIG_DIR=str(self.base / 'claude-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))

    def rollout(self, *records, day='2026-01-01', segment='', mode='w'):
        directory = self.base / 'codex-home/sessions' / day.replace('-', '/')
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f'rollout-{day}T00-00-00-{SESSION}{segment}.jsonl'
        with open(path, mode) as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        return path

    def read(self, path, cursor=None, **options):
        return codex_reader.read_session(session_file(path, 'codex', SESSION), cursor, **options)

    def import_into_store(self):
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        stats = importer.import_project(self.repo, env=self.env, clients=['codex'])
        conn = store.open_project_db(self.repo, self.env)
        self.addCleanup(conn.close)
        return stats['codex'], conn


class CodexSegmentStitchingTests(CodexRollouts):
    """A resumed Codex session can span `rollout-<ts>-<id>.jsonl` and
    `rollout-<ts>-<id>_<segment>.jsonl`, chained through `history_base`; one session, no record
    stored twice, under the first segment's own id."""

    def write_segments(self, first_day, second_day):
        self.rollout(_meta(self.repo, first_day), _message(1, 'user', 'seg1-msg-1', 'FIXTURE first', first_day),
                     _message(2, 'assistant', 'seg1-answer-1', 'FIXTURE-ONE', first_day), day=first_day)
        # Every segment's `id`/`session_id` stays the root's across the whole chain; only
        # `history_base.thread_id` varies.
        self.rollout(_meta(self.repo, second_day, history_base={
                         'thread_id': SESSION, 'end_ordinal_exclusive': 3, 'end_byte_offset': 999}),
                     _message(1, 'user', 'seg2-msg-1', 'FIXTURE second', second_day),
                     _message(2, 'assistant', 'seg2-answer-1', 'FIXTURE-TWO', second_day),
                     day=second_day, segment='_01afixturesegmnt00000000000000000b')

    def test_two_segments_resolve_to_one_session_under_the_first_segment_id(self):
        self.write_segments('2026-01-01', '2026-01-02')
        stats, conn = self.import_into_store()
        self.assertEqual(stats['files_scanned'], 2)
        messages = "SELECT msg_id FROM messages WHERE client='codex' ORDER BY at"
        self.assertEqual([row[0] for row in conn.execute('SELECT session_id FROM sessions')], [SESSION])
        self.assertEqual([row[0] for row in conn.execute(messages)], ['seg1-msg-1', 'seg2-msg-1'])
        # Importing again never stores a record twice.
        importer.import_project(self.repo, env=self.env, clients=['codex'])
        self.assertEqual([row[0] for row in conn.execute(messages)], ['seg1-msg-1', 'seg2-msg-1'])

    def test_segment_discovered_before_its_predecessor_still_resolves_correctly(self):
        self.write_segments('2026-01-01', '2025-12-31')
        entries = list(codex_reader.discover_session_files(self.env))
        self.assertEqual([entry.session_id for entry in entries], [SESSION, SESSION])


class CodexReadTests(CodexRollouts):
    def test_message_without_an_id_gets_the_same_derived_id_on_every_read(self):
        """A rollout of an older client carries no id on a message."""
        path = self.rollout(_meta(), _message(1, 'user', None, 'FIXTURE-NOID first'),
                            _message(2, 'user', None, 'FIXTURE-NOID second'))
        first, second = ([m.id for m in self.read(path).messages] for _ in range(2))
        self.assertEqual(len(set(first)), 2)
        self.assertTrue(all(isinstance(i, str) and i for i in first))
        self.assertEqual(first, second)

    def test_nested_content_item_kinds_marks_an_instruction_dump_as_injected(self):
        """The client's own mark of an injected class lives in
        `internal_chat_message_metadata_passthrough`, not directly on `payload`."""
        kinds = lambda *names: {'internal_chat_message_metadata_passthrough': {'content_item_kinds': list(names)}}  # noqa: E731
        path = self.rollout(_meta(), _message(1, 'user', 'dump', 'FIXTURE-AGENTSMD-DUMP', **kinds(
                                'agents_md.instructions', 'environments.environment_context')),
                            _message(2, 'user', 'typed', 'FIXTURE-TYPED hello', **kinds('user.text')))
        marks = {message.id: message.client_marked_origin for message in self.read(path).messages}
        self.assertEqual(marks, {'dump': 'injected', 'typed': None})

    def test_each_compaction_keeps_its_own_model_and_the_size_of_the_request_before_it(self):
        """The size is the input tokens of the last request, from `token_count`, never the
        thread's cumulative usage; the model is the one in force then, never the session's last."""
        def model(second, name):
            return _record('event_msg', {'type': 'thread_settings_applied', 'thread_settings': {'model': name}}, second)

        def tokens(second, count):
            return _record('event_msg', {'type': 'token_count', 'info': {
                'last_token_usage': {'input_tokens': count}, 'model_context_window': 258400}}, second)

        path = self.rollout(
            _meta(), model(0, 'model-one'), _message(1, 'user', 'cm-1', 'FIXTURE-ONE'), tokens(2, 220000),
            _record('token_usage_record', {'thread_token_usage': {'total_tokens': 999999999}}, 2),
            _record('compacted', {'message': ''}, 3), tokens(4, 4000),
            model(5, 'model-two'), _message(6, 'user', 'cm-2', 'FIXTURE-TWO'), tokens(7, 230000),
            _record('compacted', {'message': ''}, 8), tokens(9, 5000))
        # One read may report a compaction twice, the second time with its size afterwards; the
        # store keeps the last, as this does.
        final = {c.at: (c.model, c.pre_tokens, c.post_tokens, c.window) for c in self.read(path).compactions}
        self.assertEqual([final[at] for at in sorted(final)],
                         [('model-one', 220000, 4000, 258400), ('model-two', 230000, 5000, 258400)])

    def test_second_call_sees_only_new_messages_and_keeps_the_open_turns_files(self):
        """The reader resumes an uncompressed rollout from its own byte offset, without losing or
        repeating anything the full read would have found. A turn's changed files come from the
        structured `FileChange` item, not from shell-command text."""
        path = self.rollout(_meta(self.repo), _message(1, 'user', 'inc-msg-1', 'FIXTURE-ONE edit the widget'),
                            _file_change(2, one='update', one_test='add'))
        first = self.read(path)
        self.assertEqual([m.id for m in first.messages], ['inc-msg-1'])
        self.assertEqual(sorted(first.turns[0].files), ['/repo/one.py', '/repo/one_test.py'])

        # The live file grows: another change in the turn that is still open, then a new turn.
        self.rollout(_file_change(3, two='add'), _message(4, 'assistant', 'inc-answer-1', 'FIXTURE-ANSWER'),
                     _message(5, 'user', 'inc-msg-2', 'FIXTURE-TWO'), mode='a')
        second = self.read(path, first.cursor)
        self.assertEqual([m.id for m in second.messages], ['inc-msg-2'])
        turn = next(t for t in second.turns if t.id == 'inc-msg-1')
        files = ['/repo/one.py', '/repo/one_test.py', '/repo/two.py']
        self.assertEqual(sorted(turn.files), files)
        self.assertEqual(turn.final_answer, 'FIXTURE-ANSWER')

        _stats, conn = self.import_into_store()
        self.assertEqual(conn.execute('SELECT count(*) FROM messages').fetchone()[0], 2)
        stored = conn.execute("SELECT files_json FROM turns WHERE turn_id='inc-msg-1'").fetchone()[0]
        self.assertEqual(sorted(json.loads(stored)), files)

    def test_unreadable_rollout_raises_readererror_not_a_crash(self):
        path = self.rollout(_meta())
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        with self.assertRaises(ReaderError):
            self.read(path)

    def test_only_an_unfamiliar_record_type_is_a_finding(self):
        path = self.rollout(_meta(), *(_record(kind, {}) for kind in (
            'turn_context', 'world_state', 'inter_agent_communication_metadata', 'token_usage_record',
            'brand_new_record_kind')))
        self.assertEqual([(f['kind'], f['detail']) for f in self.read(path).findings],
                         [('unfamiliar-record-type', 'type brand_new_record_kind')])


class CodexExecCommandExtractionTests(unittest.TestCase):
    def commands(self, text):
        return codex_reader._commands_in({'name': 'exec', 'input': text})

    def test_every_quoted_command_is_found_and_unescaped(self):
        for text, commands in (
            ('tools.exec_command({cmd:"echo hello world", timeout: 5})', ['echo hello world']),
            ("tools.exec_command({cmd:'echo \\'quoted\\' text'})", ["echo 'quoted' text"]),
            ('tools.exec_command({cmd:"one"}); tools.exec_command({cmd:"two"})', ['one', 'two']),
        ):
            with self.subTest(text):
                self.assertEqual(self.commands(text), commands)

    def test_a_quote_that_never_closes_finds_nothing_without_backtracking(self):
        """A regex here once took 26 of the 28 seconds of a real read: an escape could be matched
        in two ways, so each one doubled the work when the closing quote was missing. The scan is
        linear. The limit is processor time, which other work on the machine does not use up."""
        start = time.process_time()
        self.assertEqual(self.commands("tools.exec_command({cmd:'" + '\\n' * 24), [])
        self.assertLess(time.process_time() - start, 0.5)


class CodexCompressedRolloutResumptionTests(CodexRollouts):
    """A compressed `.jsonl.zst` rollout cannot be resumed by byte offset, but call after call
    must still make progress: `zst_line_index` lets a later call skip what an earlier one read."""

    def test_an_already_expired_deadline_stops_short_then_a_third_call_finishes_it(self):
        """An already-expired deadline stops at the first every-200-lines check (line 200 of 401)
        whatever the machine's speed, and a second one cannot get past the same check."""
        raw = self.rollout(_meta(), *(_message(i, 'user', f'zb-u{i}', f'FXZB-MSG-{i:04d}') for i in range(400)))
        subprocess.run(['zstd', '-q', '--rm', str(raw)], check=True)
        path = Path(f'{raw}.zst')
        first = self.read(path, deadline=time.monotonic() - 1)
        self.assertTrue(first.incomplete)
        self.assertTrue(0 < len(first.messages) < 400, len(first.messages))
        second = self.read(path, first.cursor, deadline=time.monotonic() - 1)
        self.assertTrue(second.incomplete)
        self.assertEqual(second.cursor['zst_line_index'], first.cursor['zst_line_index'])
        third = self.read(path, second.cursor, deadline=None)
        self.assertFalse(third.incomplete)
        self.assertEqual([m.id for m in first.messages + third.messages], [f'zb-u{i}' for i in range(400)],
                         'every message is read exactly once across the calls')
        fourth = self.read(path, third.cursor, deadline=None)
        self.assertEqual((fourth.incomplete, fourth.messages), (False, []))


if __name__ == '__main__':
    unittest.main()
