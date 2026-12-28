"""Deterministic suite: the delimited checkpoint block `ai-new` writes, its extraction, and the
validity rule that tells a real hand-off from a quoted, unfilled template.

docs/briefs/2026-12-17-retire-automatic-checkpoint.md retired the milestone M3 automatic request
that used to ask a session for a hand-off on its own; every fixture below exercises what remains
after that removal -- extraction, validity, and the in-place drop of the request's own retired
`checkpoint_requests` table. Every fixture is invented; none comes from a real session.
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

from memory import checkpoint, store, importer, paths  # noqa: E402

SESSION = 'fixture-session-ckpt'


def _block(goal='fixture goal', constraints='fixture constraint', decided='fixture decision',
          rejected='fixture rejection', state='fixture state', next_='fixture next', ask='fixture ask'):
    return (
        '===PA2S-CHECKPOINT-BEGIN===\n## Hand-off\n'
        f'- Goal: {goal}\n- Constraints: {constraints}\n- Decided: {decided}\n'
        f'- Rejected: {rejected}\n- State: {state}\n- Next: {next_}\n- Ask: {ask}\n'
        '===PA2S-CHECKPOINT-END==='
    )


class CheckpointValidityTests(unittest.TestCase):
    """A block counts as a checkpoint when its fields carry text of their own. One whose fields
    are missing, empty, placeholders or the format's own descriptions is not one: a session that
    quotes the format leaves no checkpoint."""

    def test_only_a_closed_block_is_extracted(self):
        for text in ('just an ordinary answer', '===PA2S-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: fixture', None):
            with self.subTest(text):
                self.assertEqual(checkpoint.extract_checkpoint(text), (None, None))
        self.assertFalse(checkpoint.is_valid_checkpoint(None))
        canonical = _block()
        legacy = canonical.replace('===PA2S-CHECKPOINT-', '===MRCALL-CHECKPOINT-')
        self.assertEqual(checkpoint.extract_checkpoint(legacy), checkpoint.extract_checkpoint(canonical))
        self.assertTrue(checkpoint.has_open_delimiter(legacy))
        mixed = canonical.replace('===PA2S-CHECKPOINT-END===', '===MRCALL-CHECKPOINT-END===')
        self.assertEqual(checkpoint.extract_checkpoint(mixed), (None, None))

    def test_missing_fields_are_named_not_discarded(self):
        body, missing = checkpoint.extract_checkpoint(
            '===PA2S-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: only this one\n===PA2S-CHECKPOINT-END===')
        self.assertIn('only this one', body)
        self.assertEqual(missing, [field for field in checkpoint.HANDOFF_FIELDS if field != 'Goal'])
        self.assertEqual(checkpoint.invalid_fields(body), missing)
        self.assertFalse(checkpoint.is_valid_checkpoint(body))

    def test_a_field_is_valid_only_with_text_of_its_own(self):
        every = list(checkpoint.HANDOFF_FIELDS)
        rows = [
            ('filled in', {}, []),
            # `ai-new` shows the model this template; every line is present and none has content.
            ('the template quoted back', dict(zip(
                ('goal', 'constraints', 'decided', 'rejected', 'state', 'next_', 'ask'), ['...'] * 7)), every),
            # An empty field must not take the next line's text as its own.
            ('empty, in the middle and last', {'rejected': '', 'state': '', 'ask': ''}, ['Rejected', 'State', 'Ask']),
            # Rows stored while the retired automatic request still fired can carry its wording.
            ('the retired description, other case and spaces',
             {'goal': "  (THE operator's   request, in the operator's own words)  "}, ['Goal']),
            ('a real parenthesis', {'state': '(blocked on the API key the operator has to provide)'}, []),
            # A heading whose content is a list of indented lines, in the middle and last.
            ('sub-bullets', {'constraints': '\n  - keep compatibility\n  - never touch the store',
                             'ask': '\n  - confirm the deploy window'}, []),
        ]
        # "Nothing was rejected" and "nothing needs the operator" are answers, not fillers.
        rows += [(value, {'rejected': value, 'ask': value}, []) for value in ('none', 'NONE', 'None.', 'n/a', 'N/A.')]
        for name, fields, invalid in rows:
            with self.subTest(name):
                body, missing = checkpoint.extract_checkpoint(_block(**fields).replace(': \n', ':\n'))
                self.assertEqual(missing, [], 'every line is present')
                self.assertEqual(checkpoint.invalid_fields(body), invalid)
                self.assertEqual(checkpoint.is_valid_checkpoint(body), not invalid)
                if name == 'sub-bullets':
                    values = checkpoint.field_values(body)
                    self.assertEqual(values['Constraints'], '- keep compatibility\n  - never touch the store')
                    self.assertEqual(values['Ask'], '- confirm the deploy window')


class LatestValidCheckpointTests(unittest.TestCase):
    def test_a_newer_placeholder_row_never_hides_an_older_valid_one(self):
        placeholder, missing = checkpoint.extract_checkpoint(_block(*['...'] * 7))
        with tempfile.TemporaryDirectory() as tmp:
            conn = store.open_project_db(tmp, {'PA2S_MEMORY_HOME': str(Path(tmp) / 'memory-store')})
            self.addCleanup(conn.close)
            store.insert_checkpoint(conn, 'claude', 'sess-v1', 'turn-1', 1.0, _block(), 1000, [])
            store.insert_checkpoint(conn, 'claude', 'sess-v1', 'turn-2', 2.0, placeholder, 2000, missing)
            store.insert_checkpoint(conn, 'claude', 'sess-v2', 'turn-1', 1.0, placeholder, 1000, missing)
            self.assertEqual(checkpoint.latest_valid_checkpoint(conn, 'claude', 'sess-v1'), (1.0, 1000, _block()))
            self.assertEqual(checkpoint.latest_valid_checkpoint(conn, 'claude', 'sess-v2'), (None, None, None))


class ImporterExtractsCheckpointTests(unittest.TestCase):
    """End to end through the real importer: a turn's own final answer carrying the delimited
    block is stored as a checkpoint, on a fixture shaped like a real Claude Code session file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fixture-project').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'),
                        PA2S_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fixture-project' / f'{SESSION}.jsonl'

    def user(self, second, content, turn=None):
        record = {'type': 'user', 'uuid': f'user-{second}', 'sessionId': SESSION,
                  'timestamp': f'2026-01-01T00:00:{second:02}Z', 'cwd': str(self.repo),
                  'message': {'role': 'user', 'content': content}}
        if turn is not None:
            record.update({'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                           'turnOrigin': True, 'turnPosition': {'turnIndex': turn}})
        return record

    def assistant(self, second, text, *tools, usage=None):
        return {'type': 'assistant', 'uuid': f'assistant-{second}', 'sessionId': SESSION,
                'timestamp': f'2026-01-01T00:00:{second:02}Z',
                'message': {'role': 'assistant', 'model': 'fixture-model',
                            'stop_reason': 'tool_use' if tools else 'end_turn',
                            'content': [{'type': 'text', 'text': text}, *tools], 'usage': usage or {}}}

    def import_session(self, *records):
        """Imports a session of these records; returns how many checkpoints it added, and the store."""
        self.session_path.write_text(''.join(json.dumps(record) + '\n' for record in records))
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        self.addCleanup(conn.close)
        return stats['claude']['checkpoints_added'], conn

    def test_a_block_in_a_final_answer_is_recorded_once_with_its_context_size(self):
        records = [
            self.user(0, 'FIXTURE-REQUEST plain', turn=0),
            self.assistant(1, 'FIXTURE-PLAIN-ANSWER, nothing delimited here'),
            self.user(2, 'FIXTURE-REQUEST please continue', turn=1),
            self.assistant(3, f'FIXTURE-ANSWER before the block.\n\n{_block()}\n\nFIXTURE continuing after.',
                           usage={'input_tokens': 10, 'cache_creation_input_tokens': 20,
                                  'cache_read_input_tokens': 5, 'output_tokens': 7}),
        ]
        added, conn = self.import_session(*records)
        self.assertEqual(added, 1, 'an answer without a block adds none')
        row = conn.execute("SELECT * FROM checkpoints WHERE client='claude'").fetchone()
        self.assertIn('fixture goal', row['text'])
        self.assertNotIn('FIXTURE', row['text'])
        self.assertEqual(json.loads(row['missing_fields_json']), [])
        self.assertEqual(row['context_tokens'], 35)  # 10 + 20 + 5, never the output tokens.
        self.assertEqual(conn.execute('SELECT last_context_tokens FROM sessions').fetchone()[0], 35)
        # Importing again with nothing new must not duplicate it.
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(conn.execute('SELECT count(*) FROM checkpoints').fetchone()[0], 1)

    def test_ai_new_block_before_a_command_and_a_closing_line_is_recorded(self):
        """`ai-new` prints the block, runs a command for the session id, then writes one closing
        line, so the turn's final answer holds no block; the block must still be recorded."""
        added, conn = self.import_session(
            self.user(0, '/ai-new', turn=0),
            self.assistant(2, _block(), {'type': 'tool_use', 'id': 'tu-1', 'name': 'Bash',
                                         'input': {'command': 'echo "$CLAUDE_CODE_SESSION_ID"'}}),
            self.user(3, [{'type': 'tool_result', 'tool_use_id': 'tu-1', 'content': SESSION}]),
            self.assistant(4, f'Run /clear, then /ai-resume {SESSION}.'),
        )
        self.assertEqual(added, 1)
        self.assertIn('fixture goal', checkpoint.latest_valid_checkpoint(conn, 'claude', SESSION)[2])


class CheckpointRequestsTableRetiredTests(unittest.TestCase):
    """docs/briefs/2026-12-17-retire-automatic-checkpoint.md, M1: the retired automatic
    checkpoint request's own `checkpoint_requests` table is dropped in place, idempotently, on
    every open of an existing store -- never requiring `--rebuild`, never bumping
    `store.LAYOUT_VERSION`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        self.env = {'PA2S_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}

    def _table_exists(self, conn, name):
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

    def test_table_is_dropped_on_open_and_other_rows_are_unchanged(self):
        conn = store.open_project_db(self.root, self.env)
        store.upsert_session(conn, 'claude', 'sess-1', '/tmp/x', 'cli', 'fixture-model', 1.0, 2.0)
        store.insert_checkpoint(conn, 'claude', 'sess-1', 'turn-1', 1.0, _block(), 1000, [])
        conn.commit()
        conn.close()
        # Recreate the table by hand -- the way an OLDER installed copy of this module still
        # would, via its own unchanged `CREATE TABLE IF NOT EXISTS` -- with one row in it.
        conn = store._busy_connect(paths.project_db_path(self.root, self.env))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS checkpoint_requests(
                client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, context_tokens INTEGER,
                threshold INTEGER, window_size INTEGER, source TEXT, answered_at REAL)
        """)
        conn.execute(
            "INSERT INTO checkpoint_requests(client, session_id, at, context_tokens, threshold, "
            "window_size, source, answered_at) VALUES('claude', 'sess-1', 1.0, 100, 50, 100, 'fixture', NULL)")
        conn.commit()
        conn.close()

        conn = store.open_project_db(self.root, self.env)
        self.assertFalse(self._table_exists(conn, 'checkpoint_requests'))
        self.assertEqual(conn.execute("SELECT count(*) AS n FROM sessions").fetchone()['n'], 1)
        self.assertEqual(conn.execute("SELECT count(*) AS n FROM checkpoints").fetchone()['n'], 1)
        conn.close()

    def test_v2_store_migrates_and_still_drops_the_table(self):
        # The v2->v3 migration itself still creates `checkpoint_requests` fresh (store.
        # _migrate_v2_to_v3's own docstring: nothing to preserve for it at v2); this confirms
        # the drop this version added runs right after and leaves no trace of it either way. A
        # minimal, self-contained v2-shaped store (main's own pre-M3 schema), built by hand
        # rather than reusing `test_memory_core.py`'s own fixture, which this file does not
        # import.
        v2_schema = """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions(
                client TEXT NOT NULL, session_id TEXT NOT NULL, working_dir TEXT, front_end TEXT,
                model TEXT, first_at REAL, last_at REAL, PRIMARY KEY(client, session_id));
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
        conn = store._busy_connect(paths.project_db_path(self.root, self.env))
        conn.executescript(v2_schema)
        conn.execute("INSERT INTO sessions(client, session_id, working_dir, front_end, model, first_at, last_at) "
                    "VALUES('claude', 's1', '/tmp/x', 'cli', 'm', 1.0, 2.0)")
        conn.execute('PRAGMA user_version=2')
        conn.commit()
        conn.close()

        conn = store.open_project_db(self.root, self.env)
        self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.LAYOUT_VERSION)
        self.assertFalse(self._table_exists(conn, 'checkpoint_requests'))
        self.assertEqual(conn.execute("SELECT count(*) AS n FROM sessions").fetchone()['n'], 1)
        conn.close()


class StalePostToolUseHookCallTests(unittest.TestCase):
    """docs/briefs/2026-12-17-retire-automatic-checkpoint.md, M1: a `PostToolUse` hook call that
    still arrives from a stale registration an earlier install left behind returns at once, with
    no import -- no `memory.checkpoint` import, no store touched -- so an install that was not
    refreshed pays nothing per tool call."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        subprocess.run(['git', 'init', '-q', self.root], check=True)
        (Path(self.root) / 'docs').mkdir()
        (Path(self.root) / 'docs' / '.doc-profile').write_text('version = 9\n')
        self.env = {'HOME': self.tmp.name, 'PA2S_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}
        sys.path.insert(0, str(ROOT / 'shared/scripts'))
        global session_recall
        import session_recall  # noqa: E402

    def test_posttooluse_returns_before_any_import(self):
        import unittest.mock as mock
        with mock.patch.dict(os.environ, self.env), mock.patch.object(importer, 'import_session') as imported:
            session_recall._do_hook('claude', 'PostToolUse', {'cwd': self.root, 'session_id': 'sess-stale'},
                                    importer, paths, None)
        # A hook logs what goes wrong and never raises, so the call itself is what to look at.
        imported.assert_not_called()
        # No store was ever created by this call.
        self.assertFalse(paths.project_db_path(self.root, self.env, ensure=False).exists())


if __name__ == '__main__':
    unittest.main()
