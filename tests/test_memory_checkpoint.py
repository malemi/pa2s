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


class ExtractCheckpointTests(unittest.TestCase):
    def test_no_delimiters_returns_none(self):
        self.assertEqual(checkpoint.extract_checkpoint('just an ordinary answer'), (None, None))

    def test_well_formed_block_has_no_missing_fields(self):
        text = (
            'Here is my answer.\n\n===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: fixture goal\n- Constraints: fixture constraint\n- Decided: fixture decision\n'
            '- Rejected: fixture rejection\n- State: fixture state\n- Next: fixture next\n'
            '- Ask: fixture ask\n===MRCALL-CHECKPOINT-END===\n\nback to the answer.'
        )
        body, missing = checkpoint.extract_checkpoint(text)
        self.assertIn('fixture goal', body)
        self.assertEqual(missing, [])

    def test_missing_fields_are_named_not_discarded(self):
        text = '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: fixture goal\n===MRCALL-CHECKPOINT-END==='
        body, missing = checkpoint.extract_checkpoint(text)
        self.assertIsNotNone(body)
        self.assertIn('Constraints', missing)
        self.assertIn('Ask', missing)
        self.assertNotIn('Goal', missing)

    def test_open_without_close_is_not_a_block(self):
        text = '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: fixture'
        self.assertEqual(checkpoint.extract_checkpoint(text), (None, None))

    def test_non_string_input(self):
        self.assertEqual(checkpoint.extract_checkpoint(None), (None, None))


def _block(goal='fixture goal', constraints='fixture constraint', decided='fixture decision',
          rejected='fixture rejection', state='fixture state', next_='fixture next', ask='fixture ask'):
    return (
        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
        f'- Goal: {goal}\n- Constraints: {constraints}\n- Decided: {decided}\n'
        f'- Rejected: {rejected}\n- State: {state}\n- Next: {next_}\n- Ask: {ask}\n'
        '===MRCALL-CHECKPOINT-END==='
    )


class CheckpointValidityTests(unittest.TestCase):
    """M4 ("First deliverable"): "a block counts as a checkpoint when its fields carry text of
    their own. A block whose fields are empty, are placeholders, or repeat the format's own
    field descriptions is not one: a session that quotes the format leaves no checkpoint."""

    def test_a_well_filled_block_is_valid(self):
        body, _missing = checkpoint.extract_checkpoint(_block())
        self.assertEqual(checkpoint.invalid_fields(body), [])
        self.assertTrue(checkpoint.is_valid_checkpoint(body))

    def test_missing_field_line_is_invalid(self):
        text = '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: only this one\n===MRCALL-CHECKPOINT-END==='
        body, _missing = checkpoint.extract_checkpoint(text)
        self.assertIn('Ask', checkpoint.invalid_fields(body))
        self.assertFalse(checkpoint.is_valid_checkpoint(body))

    def test_empty_field_value_is_invalid(self):
        body, _missing = checkpoint.extract_checkpoint(_block(ask=''))
        self.assertIn('Ask', checkpoint.invalid_fields(body))
        self.assertFalse(checkpoint.is_valid_checkpoint(body))

    def test_bare_ellipsis_placeholder_is_invalid(self):
        body, _missing = checkpoint.extract_checkpoint(_block(next_='...'))
        self.assertIn('Next', checkpoint.invalid_fields(body))

    def test_none_and_na_are_real_answers_not_placeholders(self):
        # Milestone review 1, finding 5: "nothing was rejected" and "nothing needs the operator"
        # are real answers to Rejected/Ask, in any case and with or without a trailing period --
        # never rejected as a filler.
        for value in ('none', 'None', 'NONE', 'none.', 'None.', 'n/a', 'N/A', 'n/a.'):
            body, _missing = checkpoint.extract_checkpoint(_block(ask=value))
            self.assertEqual(checkpoint.invalid_fields(body), [], value)
            body, _missing = checkpoint.extract_checkpoint(_block(rejected=value))
            self.assertEqual(checkpoint.invalid_fields(body), [], value)

    def test_an_empty_field_does_not_read_the_next_lines_value(self):
        # Milestone review 1, finding 5: the old `:\s*(.*)$` could cross the newline after an
        # EMPTY field's own colon and capture the FOLLOWING field's line as this field's value.
        text = (
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: fixture goal\n- Constraints: fixture constraint\n- Decided: fixture decision\n'
            '- Rejected:\n- State: fixture state\n- Next: fixture next\n- Ask: fixture ask\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        body, missing = checkpoint.extract_checkpoint(text)
        self.assertEqual(missing, [], 'the Rejected line is present, just empty')
        self.assertEqual(checkpoint.field_values(body)['Rejected'], '')
        self.assertIn('Rejected', checkpoint.invalid_fields(body))
        self.assertFalse(checkpoint.is_valid_checkpoint(body))

    def test_a_bare_heading_with_indented_sub_bullets_is_real_content(self):
        # Milestone review 2: a real 4 KB hand-off wrote several fields as a bare `- Field:`
        # heading with the actual content as indented `  - ...` sub-bullets underneath, which
        # the line-crossing fix above wrongly started reading as empty. The value is the
        # heading line's own tail PLUS the indented lines directly below it.
        text = (
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: fixture goal\n'
            '- Constraints:\n'
            '  - keep backward compatibility\n'
            '  - never touch the real store\n'
            '- Decided: fixture decision\n- Rejected: fixture rejection\n- State: fixture state\n'
            '- Next: fixture next\n- Ask: fixture ask\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        body, missing = checkpoint.extract_checkpoint(text)
        self.assertEqual(missing, [])
        value = checkpoint.field_values(body)['Constraints']
        self.assertIn('keep backward compatibility', value)
        self.assertIn('never touch the real store', value)
        self.assertEqual(checkpoint.invalid_fields(body), [])
        self.assertTrue(checkpoint.is_valid_checkpoint(body))

    def test_a_bare_heading_with_no_indented_continuation_is_still_empty(self):
        # The companion guarantee: a field with NO indented continuation at all -- just the bare
        # heading, immediately followed by the next top-level field -- is still correctly empty,
        # never silently satisfied by the nested-bullet allowance above.
        text = (
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: fixture goal\n- Constraints: fixture constraint\n- Decided: fixture decision\n'
            '- Rejected:\n- State:\n- Next: fixture next\n- Ask: fixture ask\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        body, missing = checkpoint.extract_checkpoint(text)
        self.assertEqual(missing, [])
        self.assertEqual(checkpoint.field_values(body)['Rejected'], '')
        self.assertEqual(checkpoint.field_values(body)['State'], '')
        self.assertIn('Rejected', checkpoint.invalid_fields(body))
        self.assertIn('State', checkpoint.invalid_fields(body))

    def test_the_last_fields_indented_continuation_stops_at_the_closing_delimiter(self):
        # Ask is the last field in the template; its own indented continuation must not reach
        # past the body (the closing delimiter is stripped before this ever runs, so the real
        # boundary here is simply the end of the string).
        text = (
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: fixture goal\n- Constraints: fixture constraint\n- Decided: fixture decision\n'
            '- Rejected: fixture rejection\n- State: fixture state\n- Next: fixture next\n'
            '- Ask:\n  - the operator must confirm the deploy window\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        body, missing = checkpoint.extract_checkpoint(text)
        self.assertEqual(missing, [])
        self.assertIn('confirm the deploy window', checkpoint.field_values(body)['Ask'])
        self.assertTrue(checkpoint.is_valid_checkpoint(body))

    def test_quoted_ai_new_template_is_entirely_invalid(self):
        # `claude/commands/ai-new.md` (and its Codex/OpenCode counterparts) show the model the
        # literal template with a bare "..." for every field; quoted back unfilled, every
        # field's own line is PRESENT (so `extract_checkpoint`'s own `missing` is empty) but none
        # carries real content -- the bare-ellipsis case `_GENERIC_PLACEHOLDER_NORM` covers.
        text = _block(goal='...', constraints='...', decided='...', rejected='...',
                      state='...', next_='...', ask='...')
        body, missing = checkpoint.extract_checkpoint(text)
        self.assertEqual(missing, [], 'the template itself names every field, so nothing is MISSING')
        self.assertEqual(set(checkpoint.invalid_fields(body)), set(checkpoint.HANDOFF_FIELDS))
        self.assertFalse(checkpoint.is_valid_checkpoint(body))

    def test_quoted_retired_request_template_is_entirely_invalid(self):
        # Backward compatibility (checkpoint._RETIRED_REQUEST_TEMPLATE_TEXT's own comment): a
        # row stored while the now-retired automatic request still fired could carry ITS verbose
        # per-field wording instead of ai-new's bare "...", and must still read as not a
        # hand-off on every later read (a rebuild, `recall resume`, `recall status`).
        body, _missing = checkpoint.extract_checkpoint(
            _block(goal="(the operator's request, in the operator's own words)"))
        self.assertIn('Goal', checkpoint.invalid_fields(body))

    def test_template_description_repeated_case_and_whitespace_insensitively_is_invalid(self):
        body, _missing = checkpoint.extract_checkpoint(
            _block(goal="  (THE operator's   request, in the operator's own words)  "))
        self.assertIn('Goal', checkpoint.invalid_fields(body))

    def test_none_body_names_every_field_invalid(self):
        self.assertEqual(checkpoint.invalid_fields(None), list(checkpoint.HANDOFF_FIELDS))
        self.assertFalse(checkpoint.is_valid_checkpoint(None))

    def test_a_real_sounding_parenthetical_is_not_mistaken_for_the_template(self):
        # A genuine hand-off can legitimately use parentheses; only an exact match (after
        # whitespace/case normalisation) to THIS field's own template text is a placeholder.
        body, _missing = checkpoint.extract_checkpoint(
            _block(state='(blocked on the API key, which the operator still has to provide)'))
        self.assertEqual(checkpoint.invalid_fields(body), [])


class LatestValidCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}
        self.conn = store.open_project_db(self.root, self.env)
        self.addCleanup(self.conn.close)

    def test_skips_a_newer_placeholder_row_for_an_older_valid_one(self):
        store.insert_checkpoint(self.conn, 'claude', 'sess-v1', 'turn-1', 1.0, _block(), 1000, [])
        placeholder, missing = checkpoint.extract_checkpoint(
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: ...\n- Constraints: ...\n'
            '- Decided: ...\n- Rejected: ...\n- State: ...\n- Next: ...\n- Ask: ...\n'
            '===MRCALL-CHECKPOINT-END===')
        store.insert_checkpoint(self.conn, 'claude', 'sess-v1', 'turn-2', 2.0, placeholder, 2000, missing)
        self.conn.commit()
        at, tokens, text = checkpoint.latest_valid_checkpoint(self.conn, 'claude', 'sess-v1')
        self.assertEqual((at, tokens), (1.0, 1000))
        self.assertIn('fixture goal', text)

    def test_no_valid_row_at_all_returns_none(self):
        placeholder, missing = checkpoint.extract_checkpoint(
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: ...\n===MRCALL-CHECKPOINT-END===')
        store.insert_checkpoint(self.conn, 'claude', 'sess-v2', 'turn-1', 1.0, placeholder, 1000, missing)
        self.conn.commit()
        self.assertEqual(checkpoint.latest_valid_checkpoint(self.conn, 'claude', 'sess-v2'), (None, None, None))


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
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fixture-project').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fixture-project/fixture-session-ckpt.jsonl'

    def write_session(self, records):
        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def test_valid_checkpoint_block_in_final_answer_is_recorded(self):
        cwd = str(self.repo)
        checkpoint_body = (
            'FIXTURE-ANSWER before the block.\n\n===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: fixture goal\n- Constraints: fixture constraint\n- Decided: fixture decision\n'
            '- Rejected: fixture rejection\n- State: fixture state\n- Next: fixture next\n'
            '- Ask: fixture ask\n===MRCALL-CHECKPOINT-END===\n\nFIXTURE continuing after.'
        )
        self.write_session([
            {'type': 'user', 'uuid': 'op-ckpt-1', 'sessionId': 'fixture-session-ckpt',
             'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FIXTURE-REQUEST please continue'}},
            {'type': 'assistant', 'uuid': 'asst-ckpt-1', 'sessionId': 'fixture-session-ckpt',
             'timestamp': '2026-01-01T00:00:05Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': checkpoint_body}],
                         'usage': {'input_tokens': 10, 'cache_creation_input_tokens': 20,
                                   'cache_read_input_tokens': 5, 'output_tokens': 7}}},
        ])
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['checkpoints_added'], 1)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT * FROM checkpoints WHERE client='claude'").fetchone()
        self.assertIn('fixture goal', row['text'])
        self.assertEqual(json.loads(row['missing_fields_json']), [])
        self.assertEqual(row['context_tokens'], 35)  # 10 + 20 + 5, never the output tokens.
        session_row = conn.execute(
            "SELECT last_context_tokens FROM sessions WHERE client='claude'").fetchone()
        self.assertEqual(session_row['last_context_tokens'], 35)
        conn.close()
        # Re-importing with nothing new must not duplicate the one checkpoint already recorded.
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        self.assertEqual(conn.execute("SELECT count(*) AS n FROM checkpoints").fetchone()['n'], 1)
        conn.close()

    def test_ai_new_block_before_a_command_and_a_closing_line_is_recorded(self):
        """`ai-new` prints the block, runs a command for the session id, then writes one closing
        line, so the turn's final answer holds no block; the block must still be recorded."""
        cwd = str(self.repo)
        block = ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                 '- Goal: fixture goal\n- Constraints: fixture constraint\n- Decided: fixture decision\n'
                 '- Rejected: fixture rejection\n- State: fixture state\n- Next: fixture next\n'
                 '- Ask: fixture ask\n===MRCALL-CHECKPOINT-END===')
        sid = 'fixture-session-ckpt'
        self.write_session([
            {'type': 'user', 'uuid': 'op-ainew-1', 'sessionId': sid,
             'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': '/ai-new'}},
            {'type': 'assistant', 'uuid': 'asst-ainew-1', 'sessionId': sid,
             'timestamp': '2026-01-01T00:00:02Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'tool_use',
                         'content': [{'type': 'text', 'text': block},
                                     {'type': 'tool_use', 'id': 'tu-1', 'name': 'Bash',
                                      'input': {'command': 'echo "$CLAUDE_CODE_SESSION_ID"'}}]}},
            {'type': 'user', 'uuid': 'tool-ainew-1', 'sessionId': sid,
             'timestamp': '2026-01-01T00:00:03Z', 'cwd': cwd,
             'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'tu-1',
                                                      'content': sid}]}},
            {'type': 'assistant', 'uuid': 'asst-ainew-2', 'sessionId': sid,
             'timestamp': '2026-01-01T00:00:04Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'Run /clear, then /ai-resume ' + sid + '.'}]}},
        ])
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['checkpoints_added'], 1)
        conn = store.open_project_db(self.repo, self.env)
        try:
            at, _tokens, text = checkpoint.latest_valid_checkpoint(conn, 'claude', sid)
            self.assertIn('fixture goal', text)
        finally:
            conn.close()

    def test_answer_with_no_block_adds_no_checkpoint(self):
        cwd = str(self.repo)
        self.write_session([
            {'type': 'user', 'uuid': 'op-plain-1', 'sessionId': 'fixture-session-ckpt',
             'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FIXTURE-REQUEST plain'}},
            {'type': 'assistant', 'uuid': 'asst-plain-1', 'sessionId': 'fixture-session-ckpt',
             'timestamp': '2026-01-01T00:00:05Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'FIXTURE-PLAIN-ANSWER, nothing delimited here'}]}},
        ])
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['checkpoints_added'], 0)


class CheckpointRequestsTableRetiredTests(unittest.TestCase):
    """docs/briefs/2026-12-17-retire-automatic-checkpoint.md, M1: the retired automatic
    checkpoint request's own `checkpoint_requests` table is dropped in place, idempotently, on
    every open of an existing store -- never requiring `--rebuild`, never bumping
    `store.LAYOUT_VERSION`, and never breaking `insert_checkpoint` once the table is gone."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}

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

    def test_drop_is_idempotent_across_repeated_opens(self):
        conn = store.open_project_db(self.root, self.env)
        conn.commit()
        conn.close()
        for _ in range(3):
            conn = store.open_project_db(self.root, self.env)
            self.assertFalse(self._table_exists(conn, 'checkpoint_requests'))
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

    def test_insert_checkpoint_works_with_the_table_absent(self):
        conn = store.open_project_db(self.root, self.env)
        self.assertFalse(self._table_exists(conn, 'checkpoint_requests'))
        inserted = store.insert_checkpoint(conn, 'claude', 'sess-2', 'turn-1', 1.0, _block(), 500, [])
        conn.commit()
        conn.close()
        self.assertTrue(inserted)
        conn = store.open_project_db(self.root, self.env)
        row = conn.execute("SELECT text FROM checkpoints WHERE session_id='sess-2'").fetchone()
        conn.close()
        self.assertIn('fixture goal', row['text'])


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
        subprocess.run(['git', '-C', self.root, 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        (Path(self.root) / 'docs').mkdir()
        (Path(self.root) / 'docs' / '.doc-profile').write_text('version = 9\n')
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}
        sys.path.insert(0, str(ROOT / 'shared/scripts'))
        global session_recall
        import session_recall  # noqa: E402

    def test_posttooluse_returns_before_any_import(self):
        import unittest.mock as mock
        with mock.patch.object(importer, 'import_session',
                               side_effect=AssertionError('PostToolUse must not import')):
            session_recall._do_hook('claude', 'PostToolUse', {'cwd': self.root, 'session_id': 'sess-stale'},
                                    importer, paths, None)
        # No store was ever created by this call.
        self.assertFalse(paths.project_db_path(self.root, self.env, ensure=False).exists())


class ScanDelimiterSyncTests(unittest.TestCase):
    def test_session_scan_open_delimiter_matches_checkpoint(self):
        import session_scan
        self.assertEqual(session_scan.CHECKPOINT_OPEN_DELIM, checkpoint._OPEN_DELIM)


if __name__ == '__main__':
    unittest.main()
