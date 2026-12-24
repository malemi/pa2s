"""Core memory tests: origin rule, importer idempotency/rebuild, and the recall CLI.

Fixtures below are invented (text, identifiers, paths); none come from a real session.
"""
import datetime
import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'shared'))

from memory import origin, importer, store, match, paths, register, slices, claude_reader, checkpoint, opencode, codex_reader  # noqa: E402
from memory.reader import session_file  # noqa: E402
import session_scan  # noqa: E402

CLI = ROOT / 'shared/scripts/session_recall.py'
# `slice after-compaction` gives its own import one second of wall-clock time, which an overloaded
# machine can use up before the session file is read. Tests about what that import finds, not how
# fast, run the command with the limit lifted.
UNHURRIED_CLI = [sys.executable, '-c',
                 'import sys; sys.path.insert(0, sys.argv.pop(1)); import session_recall; '
                 'session_recall.AFTER_COMPACTION_IMPORT_BUDGET = 60; session_recall.main()', str(CLI.parent)]


class OriginRuleTests(unittest.TestCase):
    def test_envelope_and_markers_are_kit(self):
        origin_, rule = origin.classify('<mrcall-kit-memory kind="startup">\nx\n</mrcall-kit-memory>',
                                         1.0, None, None, True, False)
        self.assertEqual((origin_, rule), ('kit', 'envelope-or-marker'))
        origin_, _ = origin.classify('AI_KIT_SUPERVISION_EVENT abc\nbody', 1.0, None, None, True, False)
        self.assertEqual(origin_, 'kit')

    def test_client_marks_keep_their_origin(self):
        self.assertEqual(origin.classify('x', 1.0, 'inter_agent', None, True, False)[0], 'inter-agent')
        self.assertEqual(origin.classify('x', 1.0, 'injected', None, True, False)[0], 'client')

    def test_typed_mark_or_prompt_match_is_operator(self):
        self.assertEqual(origin.classify('x', 1.0, 'typed', None, True, False)[0], 'operator')
        self.assertEqual(origin.classify('x', 1.0, None, True, True, False)[0], 'operator')

    def test_complete_history_no_match_is_unknown_even_after_activation(self):
        # Verification 4: a headless prompt (no client mark, no prompt-history entry) is
        # `unknown` on a client with a complete history, regardless of activation.
        self.assertEqual(origin.classify('x', 1.0, None, False, True, True)[0], 'unknown')

    def test_no_complete_history_falls_back_on_activation_time(self):
        self.assertEqual(origin.classify('x', 1.0, None, False, False, True)[0], 'operator')
        self.assertEqual(origin.classify('x', 1.0, None, False, False, False)[0], 'unknown')


class PasteMatchTests(unittest.TestCase):
    def test_placeholder_and_expanded_paste_match(self):
        # The real closing tag carries the same `id="..."` as the opening one (probe evidence,
        # memory-probes-20261207/claude/paste.out), not a bare `</pasted_content>`.
        prompt = 'See this:\n[Pasted text #2 +3 lines]\nthanks'
        message = 'See this:\n\n\n<pasted_content id="abc">\nsome pasted body\nmore\n</pasted_content id="abc">\n\nthanks'
        self.assertTrue(match.matches(prompt, message))

    def test_unrelated_text_does_not_match(self):
        self.assertFalse(match.matches('hello there', 'completely different text'))

    def test_codex_skill_mention_markdown_link_matches_the_bare_rollout_form(self):
        history_entry = '[$fxskill](/home/u/.agents/skills/fxskill/SKILL.md) do the FIXTURE-TASK now'
        rollout_text = '$fxskill do the FIXTURE-TASK now'
        self.assertTrue(match.matches(history_entry, rollout_text))


class ImporterFixtureTests(unittest.TestCase):
    """Fixtures shaped like real records of each class the plan's verification 4 names,
    with invented identifiers, paths and text."""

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
        self.session_path = self.claude_home / 'projects/-fixture-project/fixture-session-0001.jsonl'

    def write_session(self, records):
        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def base_records(self):
        cwd = str(self.repo)
        return [
            # (class: instruction/environment dump) isMeta record, origin.kind human but marked isMeta.
            {'type': 'user', 'uuid': 'inj-1', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': cwd, 'isMeta': True, 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'FIXTURE-ENVIRONMENT-DUMP: tool definitions follow'}},
            # (class: a genuinely typed operator message)
            {'type': 'user', 'uuid': 'op-1', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:01:00Z',
             'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FIXTURE-OPERATOR-MESSAGE-GAMMA-7 please check the widget'}},
            {'type': 'assistant', 'uuid': 'asst-1', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:01:05Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'FIXTURE-ANSWER-DELTA-9 checked, all good'}]}},
            # (class: cross-session message, inter-agent)
            {'type': 'user', 'uuid': 'peer-1', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:02:00Z',
             'cwd': cwd, 'origin': {'kind': 'peer', 'msg_id': 'evt-fixture-1', 'body': 'FIXTURE-PEER-TEXT'},
             'turnOrigin': True, 'turnPosition': {'turnIndex': 1},
             'message': {'role': 'user', 'content': '<cross-session-message from-name="x">FIXTURE-PEER-TEXT</cross-session-message>'}},
            # (class: the kit's own checkpoint-request envelope)
            {'type': 'user', 'uuid': 'kit-1', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:03:00Z',
             'cwd': cwd, 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 2},
             'message': {'role': 'user', 'content': '<mrcall-kit-memory kind="checkpoint-request">\nreport your hand-off\n</mrcall-kit-memory>'}},
            # (class: headless/sdk prompt -> unknown)
            {'type': 'user', 'uuid': 'sdk-1', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:04:00Z',
             'cwd': cwd, 'entrypoint': 'sdk-cli', 'promptSource': 'sdk',  # real shape: no 'origin' key at all
             'turnOrigin': True, 'turnPosition': {'turnIndex': 3},
             'message': {'role': 'user', 'content': 'FIXTURE-HEADLESS-PROMPT-ZZ'}},
        ]

    def test_origin_classes_and_search_and_open(self):
        self.write_session(self.base_records())
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['files_scanned'], 1)
        conn = store.open_project_db(self.repo, self.env)
        rows = {row['msg_id']: dict(row) for row in conn.execute('SELECT * FROM messages')}
        self.assertEqual(rows['inj-1']['origin'], 'client')
        self.assertEqual(rows['op-1']['origin'], 'operator')
        self.assertIsNotNone(rows['op-1']['reference'])
        self.assertEqual(rows['peer-1']['origin'], 'inter-agent')
        self.assertEqual(rows['kit-1']['origin'], 'kit')
        self.assertEqual(rows['sdk-1']['origin'], 'unknown')
        self.assertEqual(conn.execute(
            "SELECT final_answer FROM turns WHERE turn_id='op-1'").fetchone()['final_answer'],
            'FIXTURE-ANSWER-DELTA-9 checked, all good')
        conn.close()

        # Re-importing with nothing new opens no session file.
        stats2 = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats2['claude']['files_scanned'], 0)
        self.assertEqual(stats2['claude']['files_skipped'], 1)

    def test_import_stats_count_only_records_new_to_the_store(self):
        # Gap F: a re-scan of a file that grew must report only what actually arrived, not the
        # whole file's content again (Codex's reader re-reads a changed file in full; a message,
        # turn or compaction already in the store must not inflate the second run's counters).
        self.write_session(self.base_records())
        stats1 = importer.import_project(self.repo, env=self.env, clients=['claude'])
        messages_after_first = stats1['claude']['messages_added']
        turns_after_first = stats1['claude']['turns_added']
        self.assertGreater(messages_after_first, 0)
        self.assertGreater(turns_after_first, 0)

        cwd = str(self.repo)
        with open(self.session_path, 'a') as handle:
            handle.write(json.dumps({
                'type': 'system', 'subtype': 'compact_boundary', 'sessionId': 'fixture-session-0001',
                'timestamp': '2026-01-01T00:05:00Z',
                'compactMetadata': {'trigger': 'auto', 'preTokens': 1000, 'postTokens': 200},
            }) + '\n')
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'op-2', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:06:00Z',
                'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'turnOrigin': True, 'turnPosition': {'turnIndex': 4},
                'message': {'role': 'user', 'content': 'FIXTURE-OPERATOR-MESSAGE-NEW please check again'},
            }) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'asst-2', 'sessionId': 'fixture-session-0001', 'timestamp': '2026-01-01T00:06:05Z',
                'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                            'content': [{'type': 'text', 'text': 'FIXTURE-ANSWER-NEW ok'}]},
            }) + '\n')
        stats2 = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats2['claude']['messages_added'], 1)
        # M3: this call closes TWO genuinely new turns, never a duplicate -- the fixture's own
        # trailing turn from the first call (sdk-1, index 3, still open when that call ended) is
        # closed here as before, by op-2 starting; op-2's OWN turn is now ALSO flushed within
        # this same call, because this read reaches real completion evidence for it (asst-2's
        # `stop_reason: end_turn`) before stopping -- `session_scan.py`'s own EOF-flush, gated to
        # `memory=True`, added so the session's actual LAST turn is never left unstored until
        # some future turn happens to follow it (the case the M3 checkpoint request depends on:
        # the turn a `Stop` hook fires right after). Gap F's own property -- "report only what
        # actually arrived" -- still holds: both are new, neither is counted twice.
        self.assertEqual(stats2['claude']['turns_added'], 2)
        self.assertEqual(stats2['claude']['compactions_added'], 1)

        # A third import, nothing new since the second, adds nothing at all.
        stats3 = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats3['claude']['messages_added'], 0)
        self.assertEqual(stats3['claude']['turns_added'], 0)
        self.assertEqual(stats3['claude']['compactions_added'], 0)

    def test_rebuild_after_removing_the_store_matches_digests(self):
        self.write_session(self.base_records())
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        db_path = Path(self.env['MRCALL_KIT_MEMORY_HOME'])
        first = sorted(db_path.rglob('*.sqlite'))
        import shutil
        shutil.rmtree(db_path)
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        second_conn = store.open_project_db(self.repo, self.env)
        rows_after = [dict(row) for row in second_conn.execute(
            'SELECT client, session_id, msg_id, origin, reference FROM messages ORDER BY msg_id')]
        second_conn.close()
        self.assertTrue(len(rows_after) >= 5)
        self.assertEqual(next(r for r in rows_after if r['msg_id'] == 'op-1')['origin'], 'operator')

    def run_cli(self, *args, env):
        result = subprocess.run([sys.executable, str(CLI), *args], cwd=str(self.repo),
                                text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_cli_search_session_and_empty_open(self):
        self.write_session(self.base_records())
        out = self.run_cli('GAMMA-7', env=self.env)
        self.assertIn('FIXTURE-OPERATOR-MESSAGE-GAMMA-7', out)
        out = self.run_cli('session', env=self.env)
        self.assertIn('FIXTURE-OPERATOR-MESSAGE-GAMMA-7', out)
        out = self.run_cli('open', env=self.env)
        self.assertIn('No open operator messages.', out)


class HistoryOnlySessionTests(unittest.TestCase):
    """Gap A: a Claude Code session whose own file is gone, known only through the prompt
    history that survives it; reference stability across the file-exists/file-gone transition;
    a paste placeholder whose body the history lost, marked incomplete."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.other_repo = base / 'other'
        self.other_repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.other_repo)], check=True)
        subprocess.run(['git', '-C', str(self.other_repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))

    def write_history(self, entries):
        path = self.claude_home / 'history.jsonl'
        with open(path, 'a') as handle:
            for entry in entries:
                handle.write(json.dumps(entry) + '\n')

    def test_session_known_only_through_history_is_imported(self):
        self.write_history([
            {'sessionId': 'gone-1', 'project': str(self.repo), 'display': 'FIXTURE-GONE-ONE please check',
             'timestamp': 1700000000000},
            {'sessionId': 'gone-1', 'project': str(self.repo), 'display': 'FIXTURE-GONE-TWO thanks',
             'timestamp': 1700000010000},
            # Belongs to a different project: must not appear in this project's store.
            {'sessionId': 'gone-other-project', 'project': str(self.other_repo), 'display': 'FIXTURE-ELSEWHERE',
             'timestamp': 1700000020000},
        ])
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['sessions_added'], 1)
        self.assertEqual(stats['claude']['messages_added'], 2)
        conn = store.open_project_db(self.repo, self.env)
        rows = {row['text']: dict(row) for row in conn.execute(
            "SELECT * FROM messages WHERE client='claude' AND session_id='gone-1'")}
        self.assertEqual(len(rows), 2)
        for row in rows.values():
            self.assertEqual(row['origin'], 'operator')
            self.assertEqual(row['origin_rule'], 'history-only-session')
            self.assertIsNotNone(row['reference'])
        elsewhere = conn.execute("SELECT 1 FROM messages WHERE session_id='gone-other-project'").fetchone()
        self.assertIsNone(elsewhere)
        conn.close()

        # Re-importing with nothing new creates no duplicate rows.
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        count = conn.execute(
            "SELECT count(*) AS n FROM messages WHERE client='claude' AND session_id='gone-1'").fetchone()['n']
        conn.close()
        self.assertEqual(count, 2)

    def test_reference_survives_the_session_file_disappearing(self):
        # First: the session file exists and a prompt-history entry matches it. Store the
        # reference the file-backed path computes.
        session_path = self.claude_home / 'projects/-fixture-one/vanishing-0001.jsonl'
        session_path.parent.mkdir(parents=True)
        cwd = str(self.repo)
        with open(session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'file-msg-1', 'sessionId': 'vanishing-0001',
                'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FIXTURE-WILL-VANISH please remember this'},
            }) + '\n')
        self.write_history([
            {'sessionId': 'vanishing-0001', 'project': cwd, 'display': 'FIXTURE-WILL-VANISH please remember this',
             'timestamp': 1700000000000},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        before = conn.execute(
            "SELECT reference FROM messages WHERE client='claude' AND session_id='vanishing-0001'").fetchone()['reference']
        conn.close()
        self.assertIsNotNone(before)

        # Now: the session file is gone, only the prompt history survives it, and a second,
        # independent store is built from scratch (it never saw the file at all).
        env2 = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(Path(self.tmp.name) / 'memory-store-2'))
        importer.import_project(self.repo, env=env2, clients=['claude'])
        conn2 = store.open_project_db(self.repo, env2)
        after = conn2.execute(
            "SELECT reference, origin, origin_rule FROM messages WHERE client='claude' AND session_id='vanishing-0001'").fetchone()
        conn2.close()
        self.assertEqual(after['origin'], 'operator')
        self.assertEqual(after['reference'], before)

    def test_repeated_claude_prompts_keep_legacy_keys_after_transcript_removal(self):
        session_path = self.claude_home / 'projects/-fixture-one/repeat-legacy-0001.jsonl'
        session_path.parent.mkdir(parents=True, exist_ok=True)
        cwd = str(self.repo)
        with open(session_path, 'w') as handle:
            for idx in range(2):
                handle.write(json.dumps({
                    'type': 'user', 'uuid': f'file-msg-{idx}', 'sessionId': 'repeat-legacy-0001',
                    'timestamp': f'2026-01-01T00:0{idx}:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'message': {'role': 'user', 'content': 'FIXTURE-REPEAT-UPGRADE check'},
                }) + '\n')
        self.write_history([
            {'sessionId': 'repeat-legacy-0001', 'project': cwd, 'display': 'FIXTURE-REPEAT-UPGRADE check',
             'timestamp': 1700000000000},
            {'sessionId': 'repeat-legacy-0001', 'project': cwd, 'display': 'FIXTURE-REPEAT-UPGRADE check',
             'timestamp': 1700000060000},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        refs = [
            r['reference'] for r in conn.execute(
                "SELECT reference FROM messages WHERE client='claude' AND session_id='repeat-legacy-0001' ORDER BY at, rowid"
            ).fetchall()
        ]
        conn.close()
        self.assertEqual(refs, [
            importer._reference('claude', 'repeat-legacy-0001', 'hist:FIXTURE-REPEAT-UPGRADE check'),
            importer._reference('claude', 'repeat-legacy-0001', 'hist:FIXTURE-REPEAT-UPGRADE check:1'),
        ])
        session_path.unlink()
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['messages_added'], 0)
        conn = store.open_project_db(self.repo, self.env)
        count = conn.execute(
            "SELECT count(*) AS n FROM messages WHERE client='claude' AND session_id='repeat-legacy-0001'"
        ).fetchone()['n']
        conn.close()
        self.assertEqual(count, 2)

    def test_lost_paste_body_is_kept_with_the_placeholder_and_marked_incomplete(self):
        self.write_history([
            {'sessionId': 'gone-paste', 'project': str(self.repo),
             'display': 'See this:\n[Pasted text #1 +3 lines]\nthanks', 'timestamp': 1700000000000,
             'pastedContents': {'1': {'id': 1, 'type': 'text', 'content': None}}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT * FROM messages WHERE client='claude' AND session_id='gone-paste'").fetchone()
        conn.close()
        self.assertIn('[Pasted text #1', row['text'])
        self.assertEqual(row['incomplete'], 1)

    def test_a_session_whose_file_still_exists_is_not_touched_by_history_synthesis(self):
        # A discovered session file, even one with a single message, must suppress the
        # history-only path for its own session id ("nothing is stored twice when both sources
        # exist").
        session_path = self.claude_home / 'projects/-fixture-two/present-0001.jsonl'
        session_path.parent.mkdir(parents=True)
        cwd = str(self.repo)
        with open(session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'present-msg-1', 'sessionId': 'present-0001',
                'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FIXTURE-PRESENT one'},
            }) + '\n')
        self.write_history([
            {'sessionId': 'present-0001', 'project': cwd, 'display': 'FIXTURE-PRESENT one', 'timestamp': 1700000000000},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        rows = conn.execute(
            "SELECT msg_id FROM messages WHERE client='claude' AND session_id='present-0001'").fetchall()
        conn.close()
        self.assertEqual([row['msg_id'] for row in rows], ['present-msg-1'])

    def test_session_once_stored_from_its_file_is_not_duplicated_once_the_file_is_gone(self):
        # The realistic transition this gap targets: the file existed, was imported, and has
        # since disappeared (Claude Code's 30-day retention) — on the SAME store, nothing is
        # stored twice for the message the file-backed import already recorded.
        session_path = self.claude_home / 'projects/-fixture-three/fading-0001.jsonl'
        session_path.parent.mkdir(parents=True)
        cwd = str(self.repo)
        with open(session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'fading-msg-1', 'sessionId': 'fading-0001',
                'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FIXTURE-FADING please remember'},
            }) + '\n')
        self.write_history([
            {'sessionId': 'fading-0001', 'project': cwd, 'display': 'FIXTURE-FADING please remember',
             'timestamp': 1700000000000},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        session_path.unlink()
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        rows = conn.execute(
            "SELECT msg_id FROM messages WHERE client='claude' AND session_id='fading-0001'").fetchall()
        conn.close()
        self.assertEqual([row['msg_id'] for row in rows], ['fading-msg-1'])

    def test_builtin_command_with_args_missing_from_an_existing_file_is_recovered(self):
        """Task item 2: a built-in client command typed with arguments (a model switch here) is
        an operator message "in both kinds of session, built-in client commands included" --
        even one whose own session file exists, when the client wrote that command to no record
        of the file at all (the client's own, documented behaviour: a typed prompt gets a
        record, a built-in command does not). A bare command/shell-mode entry of the very same
        session still stays out, exactly as it already did for a history-only one."""
        session_path = self.claude_home / 'projects/-fixture-four/withcmd-0001.jsonl'
        session_path.parent.mkdir(parents=True)
        cwd = str(self.repo)
        with open(session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'withcmd-msg-1', 'sessionId': 'withcmd-0001',
                'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FIXTURE-WITHCMD-ONE please remember'},
            }) + '\n')
        self.write_history([
            {'sessionId': 'withcmd-0001', 'project': cwd, 'display': 'FIXTURE-WITHCMD-ONE please remember',
             'timestamp': 1700000000000},
            # Never written to the session file at all -- the gap this item fixes.
            {'sessionId': 'withcmd-0001', 'project': cwd, 'display': '/model FIXTURE-WITHCMD-opus',
             'timestamp': 1700000010000},
            # Bare and shell-mode input of the very same session still never become a message.
            {'sessionId': 'withcmd-0001', 'project': cwd, 'display': '/compact', 'timestamp': 1700000020000},
            {'sessionId': 'withcmd-0001', 'project': cwd, 'display': '!ls -la', 'timestamp': 1700000030000},
        ])
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['messages_added'], 2)
        conn = store.open_project_db(self.repo, self.env)
        rows = {row['text']: dict(row) for row in conn.execute(
            "SELECT * FROM messages WHERE client='claude' AND session_id='withcmd-0001'")}
        self.assertEqual(set(rows), {'FIXTURE-WITHCMD-ONE please remember', '/model FIXTURE-WITHCMD-opus'})
        recovered = rows['/model FIXTURE-WITHCMD-opus']
        self.assertEqual(recovered['origin'], 'operator')
        self.assertEqual(recovered['origin_rule'], 'built-in-command-history-only')
        self.assertIsNotNone(recovered['reference'])
        conn.close()

        # Re-importing with nothing new creates no duplicate rows.
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        count = conn.execute(
            "SELECT count(*) AS n FROM messages WHERE client='claude' AND session_id='withcmd-0001'").fetchone()['n']
        conn.close()
        self.assertEqual(count, 2)

    def test_builtin_command_of_one_repositorys_session_does_not_leak_into_another(self):
        """Item 1 (round 4): the file-backed recovery path above skipped the project check
        entirely -- `discovered_ids` names every session this client's files hold ANYWHERE on
        the machine (discovery walks every project directory, not just the one being imported),
        so a built-in command typed in `self.repo`'s own session reached `self.other_repo`'s
        store too, every time `self.other_repo` was imported, regardless of its own root. Real
        data on this machine showed 14 of 19, and 23, such rows in two otherwise-unrelated
        stores."""
        session_path = self.claude_home / 'projects/-fixture-leak/leak-0001.jsonl'
        session_path.parent.mkdir(parents=True)
        cwd = str(self.repo)
        with open(session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'leak-msg-1', 'sessionId': 'leak-0001',
                'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FIXTURE-LEAK-TYPED please remember'},
            }) + '\n')
        self.write_history([
            {'sessionId': 'leak-0001', 'project': cwd, 'display': 'FIXTURE-LEAK-TYPED please remember',
             'timestamp': 1700000000000},
            # Never written to the session file at all -- the same gap the recovery test above
            # exercises, but now checked against the OTHER repository's own store.
            {'sessionId': 'leak-0001', 'project': cwd, 'display': '/model FIXTURE-LEAK-opus',
             'timestamp': 1700000010000},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        own_rows = conn.execute(
            "SELECT text FROM messages WHERE client='claude' AND session_id='leak-0001'").fetchall()
        conn.close()
        self.assertEqual({row['text'] for row in own_rows},
                         {'FIXTURE-LEAK-TYPED please remember', '/model FIXTURE-LEAK-opus'})

        stats = importer.import_project(self.other_repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['messages_added'], 0, 'the other repository must gain nothing at all')
        conn = store.open_project_db(self.other_repo, self.env)
        leaked = conn.execute("SELECT 1 FROM messages WHERE session_id='leak-0001'").fetchone()
        conn.close()
        self.assertIsNone(leaked, "the other repository's store must not hold this session's built-in command")


class ScopeTests(unittest.TestCase):
    """Gap I: `--all-projects`, and project scope across two repositories, a linked worktree and
    a session started in a parent directory."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))

    def make_repo(self, name):
        repo = self.base / name
        repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        return repo

    def write_session(self, project_dir_name, session_id, records):
        directory = self.claude_home / 'projects' / project_dir_name
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f'{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        return path

    def typed_message(self, session_id, cwd, uuid, text, at='2026-01-01T00:00:00Z'):
        return {'type': 'user', 'uuid': uuid, 'sessionId': session_id, 'timestamp': at, 'cwd': cwd,
                'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                'message': {'role': 'user', 'content': text}}

    def test_two_repositories_stay_separate_and_all_projects_sees_both(self):
        repo_a = self.make_repo('repo-a')
        repo_b = self.make_repo('repo-b')
        self.write_session('repo-a-dir', 'ses-a', [self.typed_message('ses-a', str(repo_a), 'a-1', 'FIXTURE-REPO-A-TOKEN')])
        self.write_session('repo-b-dir', 'ses-b', [self.typed_message('ses-b', str(repo_b), 'b-1', 'FIXTURE-REPO-B-TOKEN')])

        importer.import_project(repo_a, env=self.env, clients=['claude'])
        importer.import_project(repo_b, env=self.env, clients=['claude'])

        conn_a = store.open_project_db(repo_a, self.env)
        self.assertIsNone(conn_a.execute("SELECT 1 FROM messages WHERE text LIKE '%REPO-B%'").fetchone())
        self.assertIsNotNone(conn_a.execute("SELECT 1 FROM messages WHERE text LIKE '%REPO-A%'").fetchone())
        conn_a.close()

        env_all = dict(self.env)
        result = subprocess.run([sys.executable, str(CLI), '--all-projects', 'FIXTURE-REPO'],
                                cwd=str(repo_a), text=True, capture_output=True, env=env_all)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('FIXTURE-REPO-A-TOKEN', result.stdout)
        self.assertIn('FIXTURE-REPO-B-TOKEN', result.stdout)

    def test_linked_worktree_belongs_to_the_main_worktree(self):
        main = self.make_repo('main-repo')
        worktree = self.base / 'main-repo-wt'
        subprocess.run(['git', '-C', str(main), 'worktree', 'add', '-q', '-b', 'wt-branch', str(worktree)], check=True)
        self.write_session('worktree-dir', 'ses-wt', [
            self.typed_message('ses-wt', str(worktree), 'wt-1', 'FIXTURE-WORKTREE-TOKEN')])

        stats = importer.import_project(main, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['messages_added'], 1)
        conn = store.open_project_db(main, self.env)
        row = conn.execute("SELECT 1 FROM messages WHERE text LIKE '%WORKTREE-TOKEN%'").fetchone()
        conn.close()
        self.assertIsNotNone(row)

    def test_session_started_in_a_parent_directory_still_reaches_the_child_it_touched(self):
        repo = self.make_repo('child-repo')
        parent = self.base  # not a Git repository itself: a meta-repository-shaped container
        session_id = 'ses-parent'
        touched_file = str(repo / 'touched.py')
        records = [
            self.typed_message(session_id, str(parent), 'parent-1', 'FIXTURE-PARENT-DIR-TURN edit the child'),
            {'type': 'assistant', 'uuid': 'parent-answer-1', 'sessionId': session_id, 'timestamp': '2026-01-01T00:00:05Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'FIXTURE-DONE'},
                                     {'type': 'tool_use', 'name': 'Edit', 'input': {'file_path': touched_file}}]}},
            # Closes the first turn (only a later turn starting does that): irrelevant content.
            {'type': 'user', 'uuid': 'parent-2', 'sessionId': session_id, 'timestamp': '2026-01-01T00:00:06Z',
             'cwd': str(parent), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 1},
             'message': {'role': 'user', 'content': 'FIXTURE-PARENT-DIR-FOLLOWUP unrelated'}},
        ]
        self.write_session('parent-dir', session_id, records)

        stats = importer.import_project(repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['messages_added'], 1)
        conn = store.open_project_db(repo, self.env)
        row = conn.execute("SELECT 1 FROM messages WHERE text LIKE '%PARENT-DIR-TURN%'").fetchone()
        turn = conn.execute("SELECT files_json FROM turns").fetchone()
        conn.close()
        self.assertIsNotNone(row)
        self.assertIn(touched_file, turn['files_json'])


class ResolveProjectTakesPathToItsRepositoryRootTests(unittest.TestCase):
    """Task item 3 (review A5): `recall --project PATH ...` must resolve PATH the same way the
    no-argument path already does -- to the repository's own root -- never PATH taken literally,
    which gave a linked worktree or a subdirectory its own, separate, empty store. The OpenCode
    plugin and `doc-check.py --startup` both always pass `--project`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.env = dict(os.environ, HOME=str(self.base / 'home'),
                        CLAUDE_CONFIG_DIR=str(self.base / 'home/.claude'),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'store'))
        (self.base / 'home/.claude/projects').mkdir(parents=True)
        self.main = self.base / 'main-repo'
        self.main.mkdir()
        subprocess.run(['git', '-C', str(self.main), 'init', '-q'], check=True)
        subprocess.run(['git', '-C', str(self.main), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, env=self.env)

    def test_project_naming_a_linked_worktree_resolves_to_the_main_project(self):
        worktree = self.base / 'main-repo-wt'
        subprocess.run(['git', '-C', str(self.main), 'worktree', 'add', '-q', '-b', 'wt-branch', str(worktree)],
                        check=True)
        result = self.run_cli('--project', str(worktree), 'status')
        self.assertEqual(result.returncode, 0, result.stderr)

        store_dir = self.base / 'store' / 'projects'
        slugs = [p.name for p in store_dir.glob('*.sqlite')]
        self.assertEqual(len(slugs), 1, f'expected exactly one store, got {slugs}')
        self.assertTrue(slugs[0].startswith('main-repo-') and not slugs[0].startswith('main-repo-wt-'),
                         f'store must be keyed to the main repository, not the worktree: {slugs}')

    def test_project_naming_a_subdirectory_resolves_to_the_repository_root(self):
        subdir = self.main / 'nested' / 'deeper'
        subdir.mkdir(parents=True)
        result = self.run_cli('--project', str(subdir), 'status')
        self.assertEqual(result.returncode, 0, result.stderr)

        store_dir = self.base / 'store' / 'projects'
        slugs = [p.name for p in store_dir.glob('*.sqlite')]
        self.assertEqual(len(slugs), 1, f'expected exactly one store, got {slugs}')
        self.assertTrue(slugs[0].startswith('main-repo-'), f'store must be keyed to the repository root: {slugs}')

    def test_project_naming_a_non_project_path_is_refused_not_given_its_own_empty_store(self):
        outside = self.base / 'not-a-repo'
        outside.mkdir()
        result = self.run_cli('--project', str(outside), 'status')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not inside a Git repository', result.stderr)

        store_dir = self.base / 'store' / 'projects'
        self.assertFalse(store_dir.exists() and any(store_dir.glob('*.sqlite')),
                          'a non-project path must never get its own store')


class LedgerConsultationTests(unittest.TestCase):
    """Gap E: a message that looks like a peer/inter-agent one by the client's own mark, but
    carries a `client_id` the supervision ledger already knows, is `kit`, not `inter-agent`
    (design contract origin rule 1)."""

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
        self.session_path = self.claude_home / 'projects/-fixture-project/fixture-session-0002.jsonl'
        self.ledger_path = base / 'ledger.sqlite3'
        self._previous_ledger_env = os.environ.get('MRCALL_SUPERVISION_LEDGER')
        os.environ['MRCALL_SUPERVISION_LEDGER'] = str(self.ledger_path)
        self.addCleanup(self._restore_ledger_env)

    def _restore_ledger_env(self):
        if self._previous_ledger_env is None:
            os.environ.pop('MRCALL_SUPERVISION_LEDGER', None)
        else:
            os.environ['MRCALL_SUPERVISION_LEDGER'] = self._previous_ledger_env

    def record_known_in_ledger(self, client_id, session_id):
        sys.path.insert(0, str(ROOT / 'shared/supervision'))
        import ledger as ledger_module  # noqa
        account = ledger_module.Ledger(self.ledger_path)
        account.record(client_id, session_id, 'notice', str(self.repo))
        account.close()

    def write_session(self, records):
        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def test_peer_shaped_message_known_to_the_ledger_is_kit(self):
        cwd = str(self.repo)
        self.record_known_in_ledger('evt-fixture-known-1', 'fixture-session-0002')
        self.write_session([
            {'type': 'user', 'uuid': 'peer-known-1', 'sessionId': 'fixture-session-0002', 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': cwd, 'origin': {'kind': 'peer', 'msg_id': 'evt-fixture-known-1', 'body': 'FIXTURE-SUPERVISOR-NOTICE'},
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': '<cross-session-message from-name="x">FIXTURE-SUPERVISOR-NOTICE</cross-session-message>'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT origin FROM messages WHERE msg_id='peer-known-1'").fetchone()
        conn.close()
        self.assertEqual(row['origin'], 'kit')

    def test_peer_shaped_message_unknown_to_the_ledger_stays_inter_agent(self):
        cwd = str(self.repo)
        self.write_session([
            {'type': 'user', 'uuid': 'peer-unknown-1', 'sessionId': 'fixture-session-0002', 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': cwd, 'origin': {'kind': 'peer', 'msg_id': 'evt-fixture-unknown-1', 'body': 'FIXTURE-PEER-NOTICE'},
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': '<cross-session-message from-name="x">FIXTURE-PEER-NOTICE</cross-session-message>'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT origin FROM messages WHERE msg_id='peer-unknown-1'").fetchone()
        conn.close()
        self.assertEqual(row['origin'], 'inter-agent')

    def test_ledger_consultation_never_writes_to_the_ledger_file(self):
        """Task B7: `importer._ledger_known` must open supervision's ledger read-only --
        `ledger.Ledger(path)` opens read-write and runs its own schema-creation statements
        inside a `BEGIN IMMEDIATE` write transaction, a write lock on a live ledger taken from
        inside a hook's own budget, for a call that only ever needs one `SELECT`."""
        cwd = str(self.repo)
        self.record_known_in_ledger('evt-fixture-nowrite-1', 'fixture-session-0002')
        before_mtime = self.ledger_path.stat().st_mtime_ns
        before_size = self.ledger_path.stat().st_size
        self.write_session([
            {'type': 'user', 'uuid': 'peer-nowrite-1', 'sessionId': 'fixture-session-0002', 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': cwd, 'origin': {'kind': 'peer', 'msg_id': 'evt-fixture-nowrite-1', 'body': 'FIXTURE-SUPERVISOR-NOWRITE'},
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': '<cross-session-message from-name="x">FIXTURE-SUPERVISOR-NOWRITE</cross-session-message>'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(self.ledger_path.stat().st_mtime_ns, before_mtime, 'the ledger file itself must stay untouched')
        self.assertEqual(self.ledger_path.stat().st_size, before_size)
        self.assertFalse(Path(str(self.ledger_path) + '-wal').exists(), 'a read-only open never leaves a WAL file')
        self.assertFalse(Path(str(self.ledger_path) + '-journal').exists())
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT origin FROM messages WHERE msg_id='peer-nowrite-1'").fetchone()
        conn.close()
        self.assertEqual(row['origin'], 'kit')


class RepeatedPromptAndPasteReferenceTests(unittest.TestCase):
    """Stable references: a repeated prompt, and two pastes with the same surrounding text, each
    keep their own reference — the same before and after the session file is deleted, and
    nothing gets stored twice (verifier reproduction e_refs.py, reran against this fix)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fx').mkdir(parents=True)
        self.store = base / 'memory-store'
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.store))
        self.session_path = self.claude_home / 'projects/-fx/sid.jsonl'

    def _records(self, cwd):
        paste_sess = ('Look at this:\n\n<pasted_content id="ab12">\nFXPASTEBODY line one\nline two\n'
                      '</pasted_content id="ab12">\n\nwhat do you think')
        def cl_user(uid, text, at, idx):
            return {'type': 'user', 'uuid': uid, 'sessionId': 'sid', 'timestamp': at, 'cwd': cwd,
                    'entrypoint': 'cli', 'origin': {'kind': 'human'},
                    'turnOrigin': True, 'turnPosition': {'turnIndex': idx},
                    'message': {'role': 'user', 'content': text}}
        return [
            cl_user('u1', 'FXCONT continue', '2026-11-01T00:01:00Z', 1),
            cl_user('u2', 'FXOTHER something else', '2026-11-01T00:02:00Z', 2),
            cl_user('u3', 'FXCONT continue', '2026-11-01T00:03:00Z', 3),
            cl_user('u4', paste_sess.replace('FXPASTEBODY', 'FXPASTETWO'), '2026-11-01T00:04:00Z', 4),
        ], paste_sess

    def test_repeated_prompt_and_pastes_keep_distinct_stable_references(self):
        cwd = str(self.repo)
        records, paste_sess = self._records(cwd)
        first = {'type': 'user', 'uuid': 'u0', 'sessionId': 'sid', 'timestamp': '2026-11-01T00:00:00Z', 'cwd': cwd,
                'origin': {'kind': 'human'},  # no promptSource: "first prompt of a session" (as observed)
                'message': {'role': 'user', 'content': paste_sess}}
        with open(self.session_path, 'w') as handle:
            for record in [first] + records:
                handle.write(json.dumps(record) + '\n')
        paste_hist = 'Look at this:\n[Pasted text #1 +2 lines]\nwhat do you think'
        history_path = self.claude_home / 'history.jsonl'
        with open(history_path, 'w') as handle:
            for entry in [
                {'display': paste_hist, 'pastedContents': {'1': {'id': 1, 'content': 'FXPASTEBODY line one\nline two'}},
                 'timestamp': 1700000000000, 'project': cwd, 'sessionId': 'sid'},
                {'display': 'FXCONT continue', 'pastedContents': {}, 'timestamp': 1700000010000, 'project': cwd, 'sessionId': 'sid'},
                {'display': 'FXOTHER something else', 'pastedContents': {}, 'timestamp': 1700000020000, 'project': cwd, 'sessionId': 'sid'},
                {'display': 'FXCONT continue', 'pastedContents': {}, 'timestamp': 1700000030000, 'project': cwd, 'sessionId': 'sid'},
                {'display': paste_hist, 'pastedContents': {'1': {'id': 1, 'contentHash': 'deadbeef'}},
                 'timestamp': 1700000040000, 'project': cwd, 'sessionId': 'sid'},
            ]:
                handle.write(json.dumps(entry) + '\n')

        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        before = {row['msg_id']: row['reference'] for row in conn.execute(
            "SELECT msg_id, reference FROM messages WHERE client='claude' AND session_id='sid'")}
        # Task item 8: the history's own placeholder for this second paste keeps only a cache
        # hash (`contentHash`, never `content`), but the session file this import just read
        # still carries the paste expanded in full -- the message must not be marked incomplete
        # on the strength of the history's own, unrelated bookkeeping (the defect this fixes).
        incomplete_before = dict(conn.execute(
            "SELECT msg_id, incomplete FROM messages WHERE client='claude' AND session_id='sid'").fetchall())
        conn.close()
        self.assertEqual(len(set(before.values())), 5, before)  # five distinct messages, five distinct references
        self.assertEqual(before['u1'] == before['u3'], False)  # the repeated "FXCONT continue" keeps two refs
        self.assertEqual(before['u0'] == before['u4'], False)  # the two pastes keep two refs
        self.assertEqual(incomplete_before['u4'], 0,
                         "a paste's own session file still held it in full; never incomplete")

        self.session_path.unlink()
        env2 = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(Path(self.tmp.name) / 'memory-store-2'))
        importer.import_project(self.repo, env=env2, clients=['claude'])
        conn2 = store.open_project_db(self.repo, env2)
        after = {row['msg_id']: row['reference'] for row in conn2.execute(
            "SELECT msg_id, reference FROM messages WHERE client='claude' AND session_id='sid'")}
        incomplete_after = dict(conn2.execute(
            "SELECT reference, incomplete FROM messages WHERE client='claude' AND session_id='sid'").fetchall())
        conn2.close()
        self.assertEqual(len(after), 5)
        self.assertEqual(sorted(before.values()), sorted(after.values()),
                         'every reference the file-backed import gave survives the file disappearing')
        # Now genuinely lost: this store never saw the file at all, only the history's own
        # hash-only placeholder for this same paste.
        self.assertEqual(incomplete_after[before['u4']], 1,
                         'the body really is lost once no store has ever read the file')


class RelativeEditPathScopeTests(unittest.TestCase):
    """A relative path a client's edit tool records is resolved against the session's own
    working directory, never against the importer's own current directory."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))

    def make_repo(self, name):
        repo = self.base / name
        repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        return repo

    def test_relative_edit_path_does_not_leak_into_whichever_project_the_importer_runs_from(self):
        repo_a = self.make_repo('repo-a')  # the importer will run with this as cwd
        repo_b = self.make_repo('repo-b')  # the session whose relative edit must stay scoped to B
        directory = self.claude_home / 'projects/-rel'
        directory.mkdir(parents=True)
        session_id = 'srel'
        records = [
            {'type': 'user', 'uuid': 'r1', 'sessionId': session_id, 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': str(repo_b), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FIXTURE-RELPATH-EDIT edit relative'}},
            {'type': 'assistant', 'uuid': 'ra1', 'sessionId': session_id, 'timestamp': '2026-01-01T00:00:05Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'done'},
                                     {'type': 'tool_use', 'name': 'Edit', 'input': {'file_path': 'relative/f.txt'}}]}},
        ]
        with open(directory / f'{session_id}.jsonl', 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        previous_cwd = os.getcwd()
        os.chdir(repo_a)  # the importer's own process cwd happens to be a DIFFERENT project
        try:
            importer.import_project(repo_a, env=self.env, clients=['claude'])
        finally:
            os.chdir(previous_cwd)
        conn_a = store.open_project_db(repo_a, self.env)
        leaked = conn_a.execute("SELECT 1 FROM messages WHERE text LIKE '%RELPATH-EDIT%'").fetchone()
        conn_a.close()
        self.assertIsNone(leaked, "repo B's relative-path edit must never appear in repo A's store")


class StartupAndAfterCompactionSliceTests(unittest.TestCase):
    """UTF-8 byte bounds, the operator-only closing exchange, and "no store, creates nothing"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fx').mkdir(parents=True)
        self.store_root = self.base / 'memory-store'
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.store_root),
                        MRCALL_KIT_HOME=str(self.base / 'kit'))
        (self.base / 'kit').mkdir()
        (self.base / 'kit' / 'memory.on').write_text('1000')
        # `paths.kit_home()` (and so `paths.is_active()`/`_activation_time()`, which
        # `importer.import_project` calls in-process, not through a subprocess) always reads the
        # real `os.environ`, never the `env` dict passed around here: set it for real, restored
        # after the test.
        self._previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(self.base / 'kit')
        self.addCleanup(self._restore_kit_home)

    def _restore_kit_home(self):
        if self._previous_kit_home is None:
            os.environ.pop('MRCALL_KIT_HOME', None)
        else:
            os.environ['MRCALL_KIT_HOME'] = self._previous_kit_home

    def write_session(self, session_id, records):
        path = self.claude_home / 'projects/-fx' / f'{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        return path

    def test_no_store_yet_answers_none_and_creates_nothing(self):
        result = slices.startup_slice(self.repo, self.env)
        self.assertIsNone(result)
        self.assertFalse(Path(self.env['MRCALL_KIT_MEMORY_HOME']).exists())
        self.assertEqual(slices.after_compaction_slice(self.repo, 'claude', 'nope', self.env), '')
        self.assertFalse(Path(self.env['MRCALL_KIT_MEMORY_HOME']).exists())

    def test_startup_member_stays_within_the_utf8_bound_with_many_multibyte_open_messages(self):
        cwd = str(self.repo)
        records = []
        for index in range(60):
            records.append({'type': 'user', 'uuid': f'u{index}', 'sessionId': 'sbnd', 'timestamp': f'2026-01-01T00:{index:02d}:00Z',
                            'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                            'turnOrigin': True, 'turnPosition': {'turnIndex': index},
                            'message': {'role': 'user', 'content': f'FXOPEN{index:02d} ' + ('é€漢' * 40)}})
        self.write_session('sbnd', records)
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        result = slices.startup_slice(self.repo, self.env)
        self.assertIsNotNone(result)
        self.assertLessEqual(result['bytes'], slices.STARTUP_BOUND)
        self.assertEqual(result['bytes'], len(result['text'].encode('utf-8')))
        self.assertGreater(result['remaining_bytes'], 0)

    def test_closing_exchange_is_the_last_operator_message_never_an_injected_one(self):
        cwd = str(self.repo)
        records = [
            {'type': 'user', 'uuid': 'c1', 'sessionId': 'scl', 'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FXCLOSEOP real operator'}},
            {'type': 'assistant', 'uuid': 'ca', 'sessionId': 'scl', 'timestamp': '2026-01-01T00:00:05Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'FXCLOSEANSWER'}]}},
            {'type': 'user', 'uuid': 'c2', 'sessionId': 'scl', 'timestamp': '2026-01-01T00:01:00Z', 'cwd': cwd,
             'isMeta': True, 'origin': {'kind': 'human'},
             'turnOrigin': True, 'turnPosition': {'turnIndex': 1},
             'message': {'role': 'user', 'content': 'FXCLOSEINJ skill body injected'}},
        ]
        self.write_session('scl', records)
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        result = slices.startup_slice(self.repo, self.env)
        self.assertIn('FXCLOSEOP', result['text'])
        self.assertIn('FXCLOSEANSWER', result['text'])
        self.assertNotIn('FXCLOSEINJ', result['text'])

    def test_a_label_names_the_text_as_a_record_not_an_instruction(self):
        cwd = str(self.repo)
        self.write_session('slbl', [
            {'type': 'user', 'uuid': 'l1', 'sessionId': 'slbl', 'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FXLABEL still open item'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        result = slices.startup_slice(self.repo, self.env)
        self.assertIn('record', result['text'].lower())
        self.assertIn('not a request', result['text'].lower())

    def test_the_asking_sessions_own_open_message_is_excluded(self):
        # Task item 5 (review A7): the asking session must never see its own still-open message
        # read back to it as another session's record.
        cwd = str(self.repo)
        self.write_session('sself', [
            {'type': 'user', 'uuid': 's1', 'sessionId': 'sself', 'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FXSELFOPEN own current prompt'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        unfiltered = slices.startup_slice(self.repo, self.env)
        self.assertIn('FXSELFOPEN', unfiltered['text'])
        filtered = slices.startup_slice(self.repo, self.env, exclude={('claude', 'sself')})
        self.assertIsNone(filtered['text'])
        self.assertEqual(filtered['open_total'], 0)

    def test_the_asking_sessions_own_closing_exchange_is_excluded(self):
        cwd = str(self.repo)
        self.write_session('solder', [
            {'type': 'user', 'uuid': 'o1', 'sessionId': 'solder', 'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FXOLDERCLOSE older session closing'}},
            {'type': 'assistant', 'uuid': 'oa', 'sessionId': 'solder', 'timestamp': '2026-01-01T00:00:05Z',
             'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'FXOLDERANSWER'}]}},
        ])
        self.write_session('snewest', [
            {'type': 'user', 'uuid': 'n1', 'sessionId': 'snewest', 'timestamp': '2026-01-02T00:00:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FXNEWESTOWN the asking session own prompt'}},
        ])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        filtered = slices.startup_slice(self.repo, self.env, exclude={('claude', 'snewest')})
        self.assertIn('FXOLDERCLOSE', filtered['text'])
        self.assertIn('FXOLDERANSWER', filtered['text'])
        self.assertNotIn('FXNEWESTOWN', filtered['text'])

    def test_after_compaction_bounds_a_single_huge_message_with_a_cut_mark_and_reference(self):
        cwd = str(self.repo)
        records = [{'type': 'user', 'uuid': 'h1', 'sessionId': 'sah', 'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd,
                    'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'FXAFTHUGE ' + ('y' * 12000)}}]
        self.write_session('sah', records)
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        text = slices.after_compaction_slice(self.repo, 'claude', 'sah', self.env)
        self.assertLessEqual(len(text.encode('utf-8')), slices.AFTER_COMPACTION_BOUND)
        self.assertIn('FXAFTHUGE', text)
        self.assertIn('op-', text)  # the cut message's own reference stays visible


    def _typed(self, session_id, index, text):
        return {'type': 'user', 'uuid': f'{session_id}-{index}', 'sessionId': session_id,
                'timestamp': f'2026-01-01T{index // 3600:02d}:{index // 60 % 60:02d}:{index % 60:02d}Z',
                'cwd': str(self.repo), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'turnOrigin': True, 'turnPosition': {'turnIndex': index},
                'message': {'role': 'user', 'content': text}}

    def test_after_compaction_bound_holds_with_thousands_of_short_messages(self):
        # The body is joined by a blank line, two bytes a message: counting it as one let the
        # text reach ten thousand bytes with 2,500 short messages.
        self.write_session('smany', [self._typed('smany', index, f'FXM{index:04d} é') for index in range(2500)])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        text = slices.after_compaction_slice(self.repo, 'claude', 'smany', self.env)
        self.assertLessEqual(len(text.encode('utf-8')), slices.AFTER_COMPACTION_BOUND)
        # Short failure messages on purpose: the text under test is eight kilobytes long.
        self.assertTrue('FXM2499' in text, 'the newest message is missing')
        self.assertFalse('FXM0000 ' in text, 'the oldest message was kept')
        self.assertTrue('left out' in text and 'recall' in text, 'what was left out is not counted')

    def test_after_compaction_bound_holds_with_a_checkpoint_larger_than_the_bound(self):
        self.write_session('sckp', [self._typed('sckp', 0, 'FXCKPMSG keep the constraint')])
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            # M3: `turn_id` is NOT NULL (the dedup key `importer.py`'s own checkpoint extraction
            # always supplies); this fixture only cares about `after_compaction_slice`'s own
            # bound, not about which turn produced the checkpoint, so any value satisfies it.
            # M4: the row's own `text` must pass the shared validity rule
            # (`checkpoint.is_valid_checkpoint`) to be picked up at all -- every field filled,
            # with the huge payload in one of them, rather than bare oversized text with no
            # fields (which the validity rule now correctly treats as no checkpoint at all).
            huge_checkpoint = ('## Hand-off\n- Goal: g\n- Constraints: c\n- Decided: d\n- Rejected: r\n'
                               '- State: FXCKPHEAD ' + ('漢' * 6000) + '\n- Next: n\n- Ask: a')
            conn.execute('INSERT INTO checkpoints(client, session_id, at, text, state, turn_id) VALUES(?,?,?,?,?,?)',
                         ('claude', 'sckp', 2000.0, huge_checkpoint, None, 'fixture-turn'))
            conn.commit()
        finally:
            conn.close()
        text = slices.after_compaction_slice(self.repo, 'claude', 'sckp', self.env)
        self.assertLessEqual(len(text.encode('utf-8')), slices.AFTER_COMPACTION_BOUND)
        self.assertTrue('FXCKPMSG' in text, 'the operator message was crowded out')
        self.assertTrue('FXCKPHEAD' in text, 'the checkpoint was dropped instead of cut')


class TypedCommandTests(unittest.TestCase):
    """A command typed with arguments reads as typed; a bare one is no message."""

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


class HookEntryTests(unittest.TestCase):
    """D1 (a hook always exits 0, and every command `recall on` registers is one the entry
    accepts) and D8 (a hook creates a store only where the repository carries the harness
    profile, elsewhere only "by hand"/`recall import`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.base / 'claude-home-unused'),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'),
                        MRCALL_KIT_HOME=str(self.base / 'kit'))

    def run_hook(self, args, stdin_payload):
        return subprocess.run([sys.executable, str(CLI), 'hook', *args], cwd=str(self.repo),
                              input=json.dumps(stdin_payload), text=True, capture_output=True, env=self.env)

    def test_every_registered_hook_command_is_accepted_and_exits_0(self):
        # Run exactly as a client's own generic "command" hook does -- through a real shell,
        # never argv split by hand and re-run directly against the interpreter -- since review
        # A1's own fix (register.command's trailing `; exit 0`) depends on the registered string
        # being interpreted as a shell command, which this test must exercise for real rather
        # than assume.
        for runtime, events in (('claude', register.events('claude')), ('codex', register.CODEX_EVENTS)):
            for event in events:
                command = register.command(event, runtime)
                self.assertIn(f'hook {event} --client {runtime}', command)
                payload = {'session_id': 'sid-reg', 'cwd': str(self.repo), 'source': 'compact',
                          'transcript_path': str(self.base / 'nonexistent.jsonl')}
                result = subprocess.run(['sh', '-c', command], cwd=str(self.repo),
                                        input=json.dumps(payload), text=True, capture_output=True, env=self.env)
                self.assertEqual(result.returncode, 0, f'{runtime} {event}: {result.stderr}')

    def test_hook_command_exits_0_even_when_the_entry_point_is_missing(self):
        """Review A1a/A1b: `recall_entry()` can point at nothing at all -- an interrupted
        uninstall, or a symlinked kit home moved to a commit that predates this feature -- and
        `python3` itself then fails before a single line of `session_recall.py` ever runs, which
        no amount of defensive code INSIDE that file could ever catch. The registered command's
        own `; exit 0` is what still has to make the client see a clean, non-blocking exit.

        `register.recall_entry()` is resolved here under THIS test's own isolated
        `MRCALL_KIT_HOME` (never the real, installed one on this machine) by patching the
        process's own `os.environ` for the one call that needs it, restored immediately after --
        the file this test deletes must only ever be the throwaway one it creates for itself."""
        previous = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = self.env['MRCALL_KIT_HOME']
        try:
            entry = register.recall_entry()
            command = register.command('Stop', 'claude')
        finally:
            if previous is None:
                os.environ.pop('MRCALL_KIT_HOME', None)
            else:
                os.environ['MRCALL_KIT_HOME'] = previous
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text('not a real recall entry point\n')
        entry.unlink()  # exactly what an interrupted uninstall or a bare `rm` leaves behind
        result = subprocess.run(['sh', '-c', command], cwd=str(self.repo),
                                input=json.dumps({'session_id': 's', 'cwd': str(self.repo)}),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_healthy_precompact_hook_still_delivers_its_constraint_through_the_new_command(self):
        """Review A1, the other half of the same fix: appending `; exit 0` to the registered
        command must never swallow a HEALTHY hook's own output. `PreCompact`'s own fixed,
        unconditional instructions for the summary (`slices.compaction_instructions`, printed by
        `_do_hook` for `client == "claude"`) are load-bearing the same way the retired automatic
        checkpoint request's `Stop` block used to be
        (docs/briefs/2026-12-17-retire-automatic-checkpoint.md retired that one), so this drives
        the exact registered command string through a real shell and checks both the exit code
        and the stdout text.

        The root `conftest.py` (milestone review 4's canary fix) repoints the real process's own
        `MRCALL_KIT_HOME` at a private, empty temporary directory before any test module loads,
        so `register.recall_entry()` -- read here with no override, exactly as a real hook
        invocation would -- no longer happens to resolve to this machine's real, installed
        `recall` the way it incidentally did before that fix. For "healthy" to mean anything, an
        actual entry point now has to exist at that resolved path, under THIS test's own isolated
        `MRCALL_KIT_HOME`, patched in only for the one call that needs it (same pattern as
        `test_hook_command_exits_0_even_when_the_entry_point_is_missing` above, which deletes the
        file this one must instead create)."""
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs' / '.doc-profile').write_text('leaf\n')
        previous = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = self.env['MRCALL_KIT_HOME']
        try:
            entry = register.recall_entry()
            command = register.command('PreCompact', 'claude')
        finally:
            if previous is None:
                os.environ.pop('MRCALL_KIT_HOME', None)
            else:
                os.environ['MRCALL_KIT_HOME'] = previous
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.symlink_to(CLI)
        result = subprocess.run(['sh', '-c', command], cwd=str(self.repo),
                                input=json.dumps({'session_id': 'due-sess', 'cwd': str(self.repo),
                                                  'transcript_path': str(self.base / 'nonexistent.jsonl')}),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('kind="after-compaction"', result.stdout)
        self.assertEqual(result.stdout, slices.compaction_instructions() + '\n')

    def test_hook_entry_exits_0_on_a_missing_client(self):
        # The exact bug: the command string `recall on` used to register (before D1's fix) left
        # `--client` off, which the strict `hook` subcommand's `required=True` turned into exit 2
        # — read by Claude Code/Codex as "keep working" and looped (native evidence).
        result = self.run_hook(['Stop'], {'session_id': 'sid', 'cwd': str(self.repo)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')

    def test_hook_log_and_store_root_are_owner_only_whatever_the_callers_umask_is(self):
        """Non-blocking finding of the milestone review: the `hook` subcommand returns before
        `recall_main`'s own `os.umask(0o077)` ever runs, so `_hook_log`'s bare `mkdir`/`open`
        used to create the store root and `hook.log` under whatever mode a permissive caller
        umask left -- 0775/0664 observed."""
        result = subprocess.run(
            [sys.executable, str(CLI), 'hook'], cwd=str(self.repo), input=json.dumps({'session_id': 'sid'}),
            text=True, capture_output=True, env=self.env, preexec_fn=lambda: os.umask(0o022))
        self.assertEqual(result.returncode, 0, result.stderr)
        store_root = Path(self.env['MRCALL_KIT_MEMORY_HOME'])
        hook_log = store_root / 'hook.log'
        self.assertTrue(hook_log.exists())
        self.assertEqual(oct(store_root.stat().st_mode & 0o777), oct(0o700))
        self.assertEqual(oct(hook_log.stat().st_mode & 0o777), oct(0o600))

    def test_hook_entry_exits_0_on_an_unreadable_stdin_payload(self):
        result = subprocess.run([sys.executable, str(CLI), 'hook', 'Stop', '--client', 'claude'],
                                cwd=str(self.repo), input='not json at all {{{', text=True,
                                capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_hook_entry_exits_0_on_a_bad_event_name(self):
        result = self.run_hook(['NotARealEvent', '--client', 'claude'], {'session_id': 'sid', 'cwd': str(self.repo)})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_hook_creates_no_store_outside_a_harness_repository(self):
        result = self.run_hook(['Stop', '--client', 'claude'],
                               {'session_id': 'sid', 'cwd': str(self.repo), 'transcript_path': str(self.base / 'none.jsonl')})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(Path(self.env['MRCALL_KIT_MEMORY_HOME']).exists(),
                         'docs/.doc-profile is absent and no store existed yet: the hook must create none')

    def test_hook_creates_a_store_when_the_repository_carries_the_harness_profile(self):
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs' / '.doc-profile').write_text('leaf\n')
        claude_home = self.base / 'claude-home'
        (claude_home / 'projects/-fx').mkdir(parents=True)
        session_path = claude_home / 'projects/-fx' / 'sid.jsonl'
        with open(session_path, 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'u1', 'sessionId': 'sid', 'timestamp': '2026-01-01T00:00:00Z',
                                     'cwd': str(self.repo), 'message': {'role': 'user', 'content': 'FXPROFILE hello'}}) + '\n')
        env = dict(self.env, CLAUDE_CONFIG_DIR=str(claude_home))
        result = subprocess.run([sys.executable, str(CLI), 'hook', 'Stop', '--client', 'claude'], cwd=str(self.repo),
                                input=json.dumps({'session_id': 'sid', 'cwd': str(self.repo), 'transcript_path': str(session_path)}),
                                text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(paths.project_db_path(self.repo, env, ensure=False).exists())

    def test_opencode_plugin_import_creates_no_store_outside_a_harness_repository(self):
        """Task B4: `recall import --client opencode --session ID`, the exact form the OpenCode
        plugin calls at turn end, lacked the harness-profile/existing-store gate the Claude/Codex
        hook entry already has -- it created a store in any Git repository at all."""
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), 'import',
                                 '--client', 'opencode', '--session', 'sid-oc'],
                                cwd=str(self.repo), capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(Path(self.env['MRCALL_KIT_MEMORY_HOME']).exists(),
                         'docs/.doc-profile is absent and no store existed yet: the plugin import must create none')

    def test_opencode_plugin_after_compaction_slice_creates_no_store_outside_a_harness_repository(self):
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), 'slice',
                                 'after-compaction', '--client', 'opencode', '--session', 'sid-oc'],
                                cwd=str(self.repo), capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '\n')
        self.assertFalse(Path(self.env['MRCALL_KIT_MEMORY_HOME']).exists(),
                         'docs/.doc-profile is absent and no store existed yet: the plugin slice call must create none')

    def test_opencode_plugin_import_still_creates_a_store_when_the_repository_carries_the_profile(self):
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs' / '.doc-profile').write_text('leaf\n')
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), 'import',
                                 '--client', 'opencode', '--session', 'sid-oc'],
                                cwd=str(self.repo), capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(paths.project_db_path(self.repo, self.env, ensure=False).exists())

    def test_claude_slice_after_compaction_creates_no_store_outside_a_harness_repository(self):
        """Item 3 (round 4): `recall slice after-compaction --client claude ...`, called directly
        rather than through the hook, used to self-import regardless of the harness-profile gate
        -- the documented "Claude/Codex self-import exception" never actually applied to this CLI
        form at all, since the real hook (`_do_hook`) never reaches it."""
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), 'slice',
                                 'after-compaction', '--client', 'claude', '--session', 'sid-claude'],
                                cwd=str(self.repo), capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '\n')
        self.assertFalse(Path(self.env['MRCALL_KIT_MEMORY_HOME']).exists(),
                         'docs/.doc-profile is absent and no store existed yet: the claude CLI form must create none')

    def test_codex_slice_after_compaction_creates_no_store_outside_a_harness_repository(self):
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), 'slice',
                                 'after-compaction', '--client', 'codex', '--session', 'sid-codex'],
                                cwd=str(self.repo), capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '\n')
        self.assertFalse(Path(self.env['MRCALL_KIT_MEMORY_HOME']).exists(),
                         'docs/.doc-profile is absent and no store existed yet: the codex CLI form must create none')


class BrokenMemoryPackageHookTests(unittest.TestCase):
    """Task A8/review: `_load_memory()` used to run unconditionally, before the hook entry's own
    try blocks even start, so a broken or incompatible installed copy of the `memory` package
    (a syntax error from a partial copy-mode install, or an older checkout missing a module this
    version imports) made the hook process raise straight out of `recall_main` -- never logged,
    and dependent purely on the registered command's own `; exit 0` to avoid blocking a turn.
    `recall_main` now loads the package inside its own try for the hook path specifically, and
    logs the failure through a standalone fallback that imports nothing from the package that
    just failed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.kit = self.base / 'kit'
        self.kit.mkdir()
        shutil.copy2(CLI, self.kit / 'recall')
        shutil.copytree(ROOT / 'shared/memory', self.kit / 'memory')
        # Corrupt the copy, not the real source tree: a syntax error, the sharpest way to make
        # `import memory.importer` fail regardless of which name is imported first.
        (self.kit / 'memory' / 'importer.py').write_text('this is not valid python (')
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.store = self.base / 'memory-store'
        self.env = dict(os.environ, HOME=str(self.base / 'home'), MRCALL_KIT_HOME=str(self.kit), MRCALL_KIT_MEMORY_HOME=str(self.store),
                        CLAUDE_CONFIG_DIR=str(self.base / 'claude-home-unused'),
                        CODEX_HOME=str(self.base / 'codex-home-unused'))

    def test_a_hook_call_exits_0_and_logs_when_the_memory_package_cannot_load(self):
        result = subprocess.run(
            [sys.executable, str(self.kit / 'recall'), 'hook', 'Stop', '--client', 'claude'],
            cwd=str(self.repo), input=json.dumps({'session_id': 's', 'cwd': str(self.repo)}),
            text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')
        log_path = self.store / 'hook.log'
        self.assertTrue(log_path.exists(), 'the fallback must still log the failure')
        self.assertIn('could not load the memory package', log_path.read_text())

    def test_the_logged_failure_is_counted_recent_and_raises_the_health_advisory(self):
        """doc-critic (session close, 2026-12-10), finding 3a: `_emergency_hook_log` used to
        write a line with no ISO-8601 timestamp, so `slices.recent_hook_failures` -- which skips
        any line whose first token does not parse as one -- never counted it, and a broken or
        incompatible installed `memory` package warned nobody no matter how many hooks it
        failed. Stamping the line the same way `_hook_log` stamps every other one is what lets
        the startup health advisory see it."""
        result = subprocess.run(
            [sys.executable, str(self.kit / 'recall'), 'hook', 'Stop', '--client', 'claude'],
            cwd=str(self.repo), input=json.dumps({'session_id': 's', 'cwd': str(self.repo)}),
            text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(slices.recent_hook_failures(self.env), 1)
        warnings = slices.startup_health(self.repo, self.env)
        self.assertTrue(any('hook failure' in item and 'recall status' in item for item in warnings),
                        warnings)


class ActivationTimeTests(unittest.TestCase):
    """D4: the activation flag is written as ISO-8601 text (`register.write_flag`) and must be
    read back as that same time, not silently fall back to "now" (which made every message
    `imported`, never `open`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fx').mkdir(parents=True)
        (self.base / 'kit').mkdir()
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'),
                        MRCALL_KIT_HOME=str(self.base / 'kit'))
        # See StartupAndAfterCompactionSliceTests.setUp: `register.write_flag`/`paths.kit_home`
        # always read the real `os.environ`.
        self._previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(self.base / 'kit')
        self.addCleanup(self._restore_kit_home)

    def _restore_kit_home(self):
        if self._previous_kit_home is None:
            os.environ.pop('MRCALL_KIT_HOME', None)
        else:
            os.environ['MRCALL_KIT_HOME'] = self._previous_kit_home

    def test_a_message_after_the_real_iso_activation_flag_starts_open(self):
        register.write_flag(dry_run=False)  # the real function under test: writes ISO-8601 text
        flag_text = (self.base / 'kit' / 'memory.on').read_text()
        self.assertIn('T', flag_text)  # confirms this is really ISO text, not a bare float
        after = time.time() + 5
        with open(self.claude_home / 'projects/-fx/sid.jsonl', 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'u1', 'sessionId': 'sid', 'timestamp':
                                     time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(after)), 'cwd': str(self.repo),
                                     'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                                     'message': {'role': 'user', 'content': 'FXAFTERACT hello'}}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT state FROM messages WHERE msg_id='u1'").fetchone()
        conn.close()
        self.assertEqual(row['state'], 'open')

    def test_a_second_write_flag_call_keeps_the_first_activation_time(self):
        """Task B3: a staged activation (Claude Code and OpenCode now, Codex `recall on` days
        later) depends on the flag keeping its FIRST client's own time -- `recall on` used to
        rewrite `memory.on` to "now" on every call, which would turn every message imported in
        the gap between the two calls, and every not-yet-imported message of any client, into
        `imported` rather than `open`."""
        register.write_flag(dry_run=False)
        first_text = (self.base / 'kit' / 'memory.on').read_text()
        time.sleep(0.05)
        register.write_flag(dry_run=False)
        second_text = (self.base / 'kit' / 'memory.on').read_text()
        self.assertEqual(first_text, second_text, 'a later recall on must not move the activation time forward')

    def test_write_flag_is_a_no_op_under_dry_run_even_when_absent(self):
        register.write_flag(dry_run=True)
        self.assertFalse((self.base / 'kit' / 'memory.on').exists())


class ActivatedClientsRecordTests(unittest.TestCase):
    """Milestone review 1 (2026-12-09), findings 2/3: `register.record_activated_clients`/
    `clear_activated_clients`/`read_activated_clients`, the per-client record `recall on CLIENT`/
    `recall off CLIENT` now writes, read back directly rather than through `slices.py`'s own
    consumer of it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'kit').mkdir()
        self._previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(self.base / 'kit')
        self.addCleanup(self._restore_kit_home)

    def _restore_kit_home(self):
        if self._previous_kit_home is None:
            os.environ.pop('MRCALL_KIT_HOME', None)
        else:
            os.environ['MRCALL_KIT_HOME'] = self._previous_kit_home

    def test_absent_file_answers_no_entries_at_all(self):
        self.assertEqual(register.read_activated_clients(), {})

    def test_recording_one_client_leaves_the_others_unanswered(self):
        register.record_activated_clients(['claude'], dry_run=False)
        self.assertEqual(register.read_activated_clients(), {'claude': True})

    def test_clearing_a_client_records_it_as_explicitly_off_not_absent(self):
        register.record_activated_clients(['claude', 'opencode'], dry_run=False)
        register.clear_activated_clients(['opencode'], dry_run=False)
        recorded = register.read_activated_clients()
        self.assertEqual(recorded, {'claude': True, 'opencode': False})
        self.assertIn('opencode', recorded, 'an explicit off must stay a recorded entry, never revert to absent')

    def test_dry_run_writes_nothing(self):
        register.record_activated_clients(['claude'], dry_run=True)
        self.assertFalse(register.activated_clients_path().exists())

    def test_recording_the_same_client_twice_is_idempotent(self):
        register.record_activated_clients(['codex'], dry_run=False)
        mtime_first = register.activated_clients_path().stat().st_mtime_ns
        register.record_activated_clients(['codex'], dry_run=False)
        mtime_second = register.activated_clients_path().stat().st_mtime_ns
        self.assertEqual(mtime_first, mtime_second, 'recording an already-True client must not rewrite the file')


class SeedActivatedClientsTests(unittest.TestCase):
    """Milestone review 2 (2026-12-09), finding 1's own repair: `register.seed_activated_clients`
    fills in, for each client ABSENT from the per-client record, that client's own CURRENT
    registration -- never a project's store, which is not evidence of activation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.kit_home = self.base / 'kit'
        self.kit_home.mkdir()
        self.fake_home = self.base / 'fake-home'
        self.fake_home.mkdir()
        self.fake_codex_home = self.base / 'fake-codex-home'
        self.fake_codex_home.mkdir()
        self._previous_env = {name: os.environ.get(name) for name in ('HOME', 'MRCALL_KIT_HOME', 'CODEX_HOME')}
        os.environ['HOME'] = str(self.fake_home)
        os.environ['MRCALL_KIT_HOME'] = str(self.kit_home)
        os.environ['CODEX_HOME'] = str(self.fake_codex_home)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for name, value in self._previous_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_an_unregistered_client_seeds_false(self):
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        register.seed_activated_clients()
        self.assertEqual(
            register.read_activated_clients(),
            {'claude': False, 'codex': False, 'opencode': False, 'agy': False},
        )

    def test_a_currently_registered_client_seeds_true(self):
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        self.assertEqual(register.main(['on', 'claude']), 0)
        register.clear_activated_clients(['claude'], dry_run=False)
        # `clear_activated_clients` only ever writes `False` explicitly (round 1's own design:
        # an explicit off is recorded, never erased) -- remove the whole record to reach the
        # genuinely-absent state seeding is meant to fill, with claude's own hooks still real.
        register.activated_clients_path().unlink()
        register.seed_activated_clients()
        self.assertEqual(register.read_activated_clients().get('claude'), True)

    def test_an_already_present_entry_is_never_overwritten_by_a_seed(self):
        register.clear_activated_clients(['opencode'], dry_run=False)  # explicit False, opencode present
        register.seed_activated_clients()
        self.assertEqual(register.read_activated_clients().get('opencode'), False)

    def test_dry_run_seeds_nothing(self):
        register.seed_activated_clients(dry_run=True)
        self.assertFalse(register.activated_clients_path().exists())

    def test_recall_on_one_client_seeds_the_others_too(self):
        """`main()` calls `seed_activated_clients` before processing its own targets, so a bare
        `recall on claude` leaves codex and opencode with a real, decided entry too -- never
        absent -- from their own current (both unregistered) state."""
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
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
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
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


_OPENCODE_SCHEMA = """
CREATE TABLE session_v2(
    id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, directory TEXT, title TEXT,
    version TEXT, agent TEXT, model TEXT, time_created INTEGER, time_updated INTEGER,
    time_viewed INTEGER);
CREATE TABLE session_message(
    id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER, time_created INTEGER, data TEXT);
"""


class OpenCodeEmptyMessageFindingTests(unittest.TestCase):
    """Milestone review 2 (2026-12-09), finding 2b: OpenCode's own reader stored an empty
    message with no finding at all when a user record's own `text` field moved; `read_session`
    now reports an `empty-message` finding for exactly that shape."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / 'opencode.db'
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.executescript(_OPENCODE_SCHEMA)
        self.conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                          ('ses_moved', 'proj', None, '/fixture/project', 'title', '2.5.0', 'build',
                           json.dumps({'id': 'fixture-model', 'providerID': 'fixture'}), 1000, 2000, 5000))

    def _insert(self, seq, mtype, at, data):
        self.conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                          (f'msg_{seq}', 'ses_moved', mtype, seq, at, json.dumps(data)))
        self.conn.commit()

    def test_a_moved_text_field_is_reported_as_a_finding(self):
        # The real shape a field rename/relocation takes: no 'text' key at all, where the
        # reader has always expected one directly on the record.
        self._insert(0, 'user', 1000, {'content': 'FIXTURE-MOVED-FIELD, not text'})
        entry = session_file(str(self.db_path), 'opencode', 'ses_moved', working_dir='/fixture/project')
        result = opencode.read_session(entry, None, handle=self.conn)
        self.assertEqual(len(result.messages), 1)
        self.assertEqual(result.messages[0].text, '')
        self.assertEqual(len(result.findings), 1, result.findings)
        self.assertEqual(result.findings[0].kind, 'empty-message')

    def test_a_genuinely_typed_message_reports_no_finding(self):
        self._insert(0, 'user', 1000, {'text': 'FIXTURE-REAL-TEXT, read correctly'})
        entry = session_file(str(self.db_path), 'opencode', 'ses_moved', working_dir='/fixture/project')
        result = opencode.read_session(entry, None, handle=self.conn)
        self.assertEqual(len(result.messages), 1)
        self.assertEqual(result.messages[0].text, 'FIXTURE-REAL-TEXT, read correctly')
        self.assertEqual(result.findings, [])

    def test_a_present_but_genuinely_blank_text_field_reports_no_finding(self):
        """Milestone review 3 (2026-12-09), finding 3: real data on the maintainer's own
        machine -- 4 of 1061 real v2 user records, months old -- have `{"text": "", "time":
        ...}`: the key is there, just blank, never a format change. Only the key's own absence
        (or a non-string value) means a field moved."""
        self._insert(0, 'user', 1000, {'text': '', 'time': 1000})
        entry = session_file(str(self.db_path), 'opencode', 'ses_moved', working_dir='/fixture/project')
        result = opencode.read_session(entry, None, handle=self.conn)
        self.assertEqual(len(result.messages), 1)
        self.assertEqual(result.messages[0].text, '')
        self.assertEqual(result.findings, [])

    def test_the_health_check_counts_an_empty_message_finding_unconditionally(self):
        base = Path(self.tmp.name) / 'repo-and-store'
        repo = base / 'repo'
        repo.mkdir(parents=True)
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        env = dict(os.environ, MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        catalog = store.open_catalog_db(env)
        try:
            store.record_finding(catalog, 'opencode', str(self.db_path), 'empty-message',
                                 'session ses_moved message msg_0', time.time())
            catalog.commit()
        finally:
            catalog.close()
        self.assertEqual(slices._recent_lost_findings(env), 1)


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


class RegisterCodexHomeTests(unittest.TestCase):
    """Milestone review of the M2 Codex addendum (2026-12-09): `register.settings_path("codex")`
    read `$HOME/.codex/hooks.json` unconditionally, so `recall status` reported Codex
    unregistered -- registered_events [] -- on any machine or test harness that sets CODEX_HOME,
    even right after `recall on codex` had written the hooks there. `codex_home()` now resolves
    the same way the real client and shared/memory/paths.py's own codex_home() do."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'kit').mkdir()
        self.codex_home = self.base / 'codex-home-isolated'
        self.codex_home.mkdir()
        # register.py's home()/kit_dir()/codex_home() all read the real os.environ directly, never
        # an `env=` dict passed to a subprocess (same reason ActivationTimeTests restores it).
        self._previous = {name: os.environ.get(name) for name in ('MRCALL_KIT_HOME', 'CODEX_HOME')}
        os.environ['MRCALL_KIT_HOME'] = str(self.base / 'kit')
        os.environ['CODEX_HOME'] = str(self.codex_home)
        self.addCleanup(self._restore)

    def _restore(self):
        for name, value in self._previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_settings_path_follows_codex_home_not_the_real_dollar_home_dot_codex(self):
        self.assertEqual(register.settings_path('codex'), self.codex_home / 'hooks.json')

    def test_mutate_json_writes_under_codex_home_and_state_then_reports_it_registered(self):
        changed = register.mutate_json('codex', enable=True, dry_run=False)
        self.assertTrue(changed)
        self.assertTrue((self.codex_home / 'hooks.json').exists())
        found = register.registered_events('codex')
        self.assertEqual(found, set(register.CODEX_EVENTS))
        self.assertEqual(register.state()['codex']['registered_events'], sorted(register.CODEX_EVENTS))


class StaleRegistrationTests(unittest.TestCase):
    """Review finding 2: a machine already registered under an OLDER command form (missing the
    A1 fix's trailing `; exit 0`, or an older timeout) must not be reported healthy.
    `registered_events` alone cannot tell an old form from the current one -- both share the
    same owned prefix (`is_owned_command`) -- so `state()`'s own `enabled`/`todo` need a second,
    content-level check (`current_events`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'home').mkdir()
        (self.base / 'kit').mkdir()
        self._previous = {name: os.environ.get(name) for name in ('HOME', 'MRCALL_KIT_HOME')}
        os.environ['HOME'] = str(self.base / 'home')
        os.environ['MRCALL_KIT_HOME'] = str(self.base / 'kit')
        self.addCleanup(self._restore)

    def _restore(self):
        for name, value in self._previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _write_old_form(self):
        """Mimics a registration made before the A1 fix: the owned command with no `; exit 0`
        suffix, and no `timeout` key at all (the shape every event but `SessionEnd` had)."""
        settings = register.settings_path('claude')
        settings.parent.mkdir(parents=True, exist_ok=True)
        old_command = f'python3 "{register.recall_entry()}" hook Stop --client claude'
        settings.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": old_command}]}]}}))

    def test_an_old_form_registration_is_not_reported_enabled(self):
        self._write_old_form()
        self.assertIn('Stop', register.registered_events('claude'))
        self.assertNotIn('Stop', register.current_events('claude'))
        status = register.state()
        self.assertFalse(status['claude']['enabled'])
        self.assertTrue(any('older form' in item and 'recall on claude' in item
                            for item in status['claude']['todo']), status['claude']['todo'])

    def test_a_current_form_registration_is_reported_enabled(self):
        register.mutate_json('claude', enable=True, dry_run=False)
        status = register.state()
        self.assertEqual(register.current_events('claude'), set(register.events('claude')))
        self.assertTrue(status['claude']['enabled'])
        self.assertEqual(status['claude']['todo'], [])

    def test_re_registering_over_an_old_form_upgrades_it_in_place(self):
        self._write_old_form()
        before = register.registered_events('claude')
        self.assertNotIn('Stop', register.current_events('claude'))
        register.mutate_json('claude', enable=True, dry_run=False)
        after = register.current_events('claude')
        self.assertEqual(after, set(register.events('claude')))
        self.assertTrue(register.state()['claude']['enabled'])

    def test_active_clients_names_claude_once_registered(self):
        self.assertEqual(register.active_clients(), [])
        register.mutate_json('claude', enable=True, dry_run=False)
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


class SearchOutputTests(unittest.TestCase):
    """D6: a search hit prints a citable `op-` reference (not a locator) and a readable time
    (not raw epoch seconds)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fx').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        with open(self.claude_home / 'projects/-fx/sid.jsonl', 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'u1', 'sessionId': 'sid', 'timestamp': '2026-01-02T03:04:05Z',
                                     'cwd': str(self.repo), 'entrypoint': 'cli', 'origin': {'kind': 'human'},
                                     'promptSource': 'typed', 'message': {'role': 'user', 'content': 'FXSEARCHCITE hello'}}) + '\n')

    def test_search_output_shows_the_reference_and_a_readable_time(self):
        result = subprocess.run([sys.executable, str(CLI), 'FXSEARCHCITE'], cwd=str(self.repo),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('op-', result.stdout)
        self.assertIn('2026-01-02', result.stdout)
        self.assertNotIn('locator', result.stdout)

    def test_session_output_shows_a_readable_time(self):
        # Same D6 fix as search, but `cmd_session` kept printing the raw epoch float
        # (native M2 Codex addendum, 2026-12-09: `recall session` on a real Codex rollout).
        result = subprocess.run([sys.executable, str(CLI), 'session'], cwd=str(self.repo),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('2026-01-02', result.stdout)
        self.assertNotIn('1767', result.stdout)  # the epoch seconds for 2026-01-02 start with 1767

    def test_open_output_shows_a_readable_time(self):
        # `cmd_open` only lists state='open' messages, which needs activation before the fixture's
        # own timestamp -- isolate MRCALL_KIT_HOME so the real machine's own flag never decides it.
        kit_home = self.repo.parent / 'kit-open'
        kit_home.mkdir()
        (kit_home / 'memory.on').write_text('2020-01-01T00:00:00+00:00')
        env = dict(self.env, MRCALL_KIT_HOME=str(kit_home))
        result = subprocess.run([sys.executable, str(CLI), 'open'], cwd=str(self.repo),
                                text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('2026-01-02', result.stdout)
        self.assertNotIn('1767', result.stdout)


class CommandOutputTests(unittest.TestCase):
    """Task item 9 (review B4): `recall show` must not print a Python `dict`'s own `repr()`;
    bare `recall` must exit 2 (usage error), not 1; `recall session <unknown id>` must say so
    rather than print nothing; `--context -1` must be refused."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxb4').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        with open(self.claude_home / 'projects/-fxb4/sid.jsonl', 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'u1', 'sessionId': 'sid',
                                     'timestamp': '2026-01-02T03:04:05Z', 'cwd': str(self.repo),
                                     'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                                     'message': {'role': 'user', 'content': 'FXB4SHOW hello'}}) + '\n')

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), *args], cwd=str(self.repo),
                              text=True, capture_output=True, env=self.env)

    def test_show_does_not_print_a_python_dict_repr(self):
        search = self.run_cli('FXB4SHOW')
        ref = next(line.split()[0] for line in search.stdout.splitlines() if line.startswith('op-'))
        result = self.run_cli('show', ref)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("{'reference'", result.stdout)
        self.assertNotIn("'turn_id':", result.stdout)
        self.assertIn('FXB4SHOW hello', result.stdout)

    def test_bare_recall_exits_2_not_1(self):
        result = subprocess.run([sys.executable, str(CLI)], cwd=str(self.repo),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_session_with_an_unknown_id_says_so(self):
        result = self.run_cli('session', 'no-such-session-id')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('No operator messages', result.stdout)

    def test_negative_context_is_refused(self):
        result = self.run_cli('search', '--context', '-1', 'FXB4SHOW')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--context', result.stderr)


class RecallStatusDeliverableTests(unittest.TestCase):
    """Task B6: `recall status` is a plan M2 deliverable and must report each client's own
    retention of session files (read from its settings, never changed), the time of the last
    import, and the hook log (failure count and the most recent ones) -- before this fix none
    of the three appeared in its JSON at all, so a hook failing on every turn was invisible.

    `register.settings_path("claude")` reads `$HOME/.claude/settings.json` -- not
    `CLAUDE_CONFIG_DIR`, which only relocates where session/history files are read from -- so
    `HOME` itself is overridden here to a private fixture directory, never this machine's own
    real settings file, for a deterministic result regardless of what the operator has set.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxstatus').mkdir(parents=True)
        self.fake_home = base / 'fake-home'
        (self.fake_home / '.claude').mkdir(parents=True)
        self.kit_home = base / 'kit'
        self.kit_home.mkdir()
        self.env = dict(os.environ, HOME=str(self.fake_home), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'),
                        MRCALL_KIT_HOME=str(self.kit_home))
        with open(self.claude_home / 'projects/-fxstatus/sstatus.jsonl', 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'u1', 'sessionId': 'sstatus', 'timestamp': '2026-01-01T00:00:00Z',
                                     'cwd': str(self.repo), 'entrypoint': 'cli', 'origin': {'kind': 'human'},
                                     'promptSource': 'typed', 'message': {'role': 'user', 'content': 'FXSTATUS hello'}}) + '\n')

    def test_status_reports_retention_last_import_and_hook_log(self):
        store_root = Path(self.env['MRCALL_KIT_MEMORY_HOME'])
        store_root.mkdir(parents=True)
        (store_root / 'hook.log').write_text('claude Stop boom-1\nclaude Stop boom-2\n')
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), '--json', 'status'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        claude_retention = payload['activation']['claude']['retention']
        self.assertTrue(claude_retention['deletes_sessions'])
        self.assertEqual(claude_retention['cleanup_period_days'], 30)
        self.assertTrue(claude_retention['default'])
        self.assertFalse(payload['activation']['codex']['retention']['deletes_sessions'])
        self.assertFalse(payload['activation']['opencode']['retention']['deletes_sessions'])
        self.assertIsNotNone(payload['last_import_at'])
        self.assertEqual(payload['hook_log']['failure_count'], 2)
        self.assertEqual(payload['hook_log']['recent'], ['claude Stop boom-1', 'claude Stop boom-2'])

    def test_retention_reads_a_configured_cleanup_period_not_the_default(self):
        (self.fake_home / '.claude' / 'settings.json').write_text(json.dumps({'cleanupPeriodDays': 7}))
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), '--json', 'status'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        retention = json.loads(result.stdout)['activation']['claude']['retention']
        self.assertEqual(retention['cleanup_period_days'], 7)
        self.assertFalse(retention['default'])


class HistoryOnlyProjectResolutionCacheTests(unittest.TestCase):
    """`_history_only_sessions` calls a reader's own `history_project` (a `git` subprocess) once
    per distinct `entry.project` string, not once per history-only session: measured on this
    machine's real Claude prompt history, 1,615 sessions sharing a handful of working
    directories took 5.6s unmemoized, blowing straight through the startup budget."""

    class _StubEntry:
        def __init__(self, project, at):
            self.project = project
            self.at = at
            self.text = f'FIXTURE-TEXT {project} {at}'
            self.incomplete = False

    class _StubReader:
        def __init__(self, resolver):
            self.calls = []
            self._resolver = resolver

        def history_project(self, entry):
            self.calls.append(entry.project)
            return self._resolver(entry.project)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.env = dict(os.environ, MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))

    def test_project_resolution_is_memoized_by_project_string(self):
        root = str(self.repo)
        reader = self._StubReader(lambda project: root if project == root else None)
        history_by_session = {}
        for index in range(300):  # many sessions, only two distinct project strings
            project = root if index % 2 == 0 else '/somewhere/else'
            history_by_session[f'sess-{index}'] = [(self._StubEntry(project, 1700000000.0 + index), 0, f'norm-{index}')]
        catalog = store.open_catalog_db(self.env)
        project_db = store.open_project_db(self.repo, self.env)
        try:
            result = importer._history_only_sessions(reader, 'claude', project_db, catalog, root,
                                                      history_by_session, set())
        finally:
            project_db.close()
            catalog.close()
        self.assertEqual(result['sessions_added'], 150)  # only the ones matching `root`
        self.assertEqual(len(set(reader.calls)), 2, 'history_project was called once per distinct project string')
        self.assertLess(len(reader.calls), 300, 'history_project must not be called once per session')

    def test_a_past_deadline_stops_the_loop_without_raising(self):
        root = str(self.repo)
        reader = self._StubReader(lambda project: root)
        history_by_session = {f'sess-{i}': [(self._StubEntry(root, 1700000000.0 + i), 0, f'norm-{i}')] for i in range(5)}
        catalog = store.open_catalog_db(self.env)
        project_db = store.open_project_db(self.repo, self.env)
        try:
            result = importer._history_only_sessions(reader, 'claude', project_db, catalog, root,
                                                      history_by_session, set(), deadline=time.monotonic() - 1)
        finally:
            project_db.close()
            catalog.close()
        self.assertEqual(result['sessions_added'], 0)


class OpenCodeRunPromptOriginTests(unittest.TestCase):
    """OpenCode origin: a `run` prompt that happens to equal an unsent draft in the text-only
    prompt history is not the operator's — the history has no session to scope the match to, so
    without this gate a `run`/headless session's own message would wrongly borrow a TUI draft's
    coincidental textual match."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.data_home = self.base / 'data'
        self.state_home = self.base / 'state'
        (self.data_home / 'opencode').mkdir(parents=True)
        (self.state_home / 'opencode').mkdir(parents=True)
        self.env = dict(os.environ, XDG_DATA_HOME=str(self.data_home), XDG_STATE_HOME=str(self.state_home),
                        XDG_CONFIG_HOME=str(self.base / 'config'), HOME=str(self.base),
                        CLAUDE_CONFIG_DIR=str(self.base / 'claude-home-unused'),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))

    def test_run_session_message_equal_to_an_unsent_tui_draft_stays_unknown(self):
        import sqlite3
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_memory_opencode_reader import SCHEMA  # noqa: E402 (the fixture's own real-shaped schema)
        db_path = self.data_home / 'opencode' / 'opencode.db'
        conn = sqlite3.connect(str(db_path))
        conn.executescript(SCHEMA)
        conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    ('run1', 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 2000, None))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m1', 'run1', 'user', 0, 1000, json.dumps({'text': 'FXDRAFTTEXT never sent in the tui'})))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m2', 'run1', 'assistant', 1, 1100, json.dumps({'content': [{'type': 'text', 'text': 'ok'}]})))
        conn.commit()
        conn.close()
        (self.state_home / 'opencode' / 'prompt-history.jsonl').write_text(
            json.dumps({'text': 'FXDRAFTTEXT never sent in the tui'}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['opencode'])
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT origin FROM messages WHERE client='opencode' AND msg_id='m1'").fetchone()
        conn.close()
        self.assertEqual(row['origin'], 'unknown')

    def test_rebuild_after_the_live_history_rotates_the_entry_away_keeps_origin_and_reference(self):
        """Non-blocking finding of the milestone review: OpenCode's own prompt history keeps at
        most 50 entries. A message matched to one of them (hence `operator`, with a stable,
        history-derived reference) must keep BOTH across a `--rebuild` run after the client's
        own history has since rotated that entry away -- re-deriving from the client files alone
        at that point, with no durable record of the entry left anywhere, would otherwise
        reclassify the message as `unknown` and lose its reference outright. No activation flag
        is written at all, so rule 5's post-activation fallback cannot coincidentally relabel it
        `operator` again under a different reference and mask the regression this pins.
        """
        import sqlite3
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_memory_opencode_reader import SCHEMA  # noqa: E402 (the fixture's own real-shaped schema)
        db_path = self.data_home / 'opencode' / 'opencode.db'
        conn = sqlite3.connect(str(db_path))
        conn.executescript(SCHEMA)
        conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    ('tui1', 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 2000, 1500))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m1', 'tui1', 'user', 0, 1000, json.dumps({'text': 'FXROTATE-KEEP important text'})))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m2', 'tui1', 'assistant', 1, 1100, json.dumps({'content': [{'type': 'text', 'text': 'ok'}]})))
        conn.commit()
        conn.close()
        history_path = self.state_home / 'opencode' / 'prompt-history.jsonl'
        history_path.write_text(json.dumps({'text': 'FXROTATE-KEEP important text'}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['opencode'])
        conn = store.open_project_db(self.repo, self.env)
        before = conn.execute(
            "SELECT origin, origin_rule, reference FROM messages WHERE client='opencode' AND msg_id='m1'").fetchone()
        conn.close()
        self.assertEqual(before['origin'], 'operator')
        self.assertIsNotNone(before['reference'])

        # The live history rotates: 50 newer, unrelated entries crowd the matched one out.
        with open(history_path, 'w') as handle:
            for index in range(50):
                handle.write(json.dumps({'text': f'FXROTATE-UNRELATED-{index:02d}'}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['opencode'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        after = conn.execute(
            "SELECT origin, origin_rule, reference FROM messages WHERE client='opencode' AND msg_id='m1'").fetchone()
        search_row = conn.execute(
            "SELECT origin, is_operator, reference FROM search WHERE locator=?", (f'opencode:tui1:msg:m1',)).fetchone()
        conn.close()
        self.assertEqual(after['origin'], 'operator')
        self.assertEqual(after['reference'], before['reference'])
        self.assertEqual(after['origin_rule'], before['origin_rule'])
        self.assertEqual(search_row['origin'], 'operator')
        self.assertEqual(search_row['is_operator'], 1)
        self.assertEqual(search_row['reference'], before['reference'])

    def test_started_after_activation_uses_the_sessions_true_first_message_not_the_batch(self):
        """Non-blocking finding of the milestone review: OpenCode rule 5's "the session started
        after activation" must mean the SESSION's own true first message, not whatever this one
        incremental call's own batch happens to carry. A session already imported once, before
        activation, whose SECOND message is only read in a later call (after activation) must
        still be grandfathered in as `unknown` by that session's own, genuinely-earlier start --
        never flipped to `operator` just because this read happened to land after activation."""
        import sqlite3
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_memory_opencode_reader import SCHEMA  # noqa: E402
        db_path = self.data_home / 'opencode' / 'opencode.db'
        conn = sqlite3.connect(str(db_path))
        conn.executescript(SCHEMA)
        conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    ('run2', 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 1000, None))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m1', 'run2', 'user', 0, 1000, json.dumps({'text': 'FXSTARTED-FIRST before activation'})))
        conn.commit()
        conn.close()

        kit_home = self.base / 'kit'
        kit_home.mkdir()
        previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(kit_home)  # paths.is_active()/_activation_time() read the real environ
        self.addCleanup(lambda: (os.environ.pop('MRCALL_KIT_HOME', None) if previous_kit_home is None
                                 else os.environ.__setitem__('MRCALL_KIT_HOME', previous_kit_home)))
        env = dict(self.env, MRCALL_KIT_HOME=str(kit_home))

        # First call: imports the session's own first message, well before activation.
        importer.import_project(self.repo, env=env, clients=['opencode'])

        # Activation happens in between, at a time between the two messages.
        (kit_home / 'memory.on').write_text('1050')

        # The session's SECOND message is only read in this later, incremental call.
        conn = sqlite3.connect(str(db_path))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m2', 'run2', 'user', 1, 1100, json.dumps({'text': 'FXSTARTED-SECOND after activation'})))
        conn.commit()
        conn.close()
        importer.import_project(self.repo, env=env, clients=['opencode'])

        conn = store.open_project_db(self.repo, env)
        row = conn.execute("SELECT origin FROM messages WHERE client='opencode' AND msg_id='m2'").fetchone()
        conn.close()
        self.assertEqual(row['origin'], 'unknown',
                         'the session started before activation, even though m2 itself was read after it')


class BareOperatorQueryTests(unittest.TestCase):
    """D5: `recall --operator TERM...`, the plan's own verification-1 form, must not exit 2."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fx').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        with open(self.claude_home / 'projects/-fx/sid.jsonl', 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'u1', 'sessionId': 'sid', 'timestamp': '2026-01-02T03:04:05Z',
                                     'cwd': str(self.repo), 'entrypoint': 'cli', 'origin': {'kind': 'human'},
                                     'promptSource': 'typed', 'message': {'role': 'user', 'content': 'FXBAREOP hello'}}) + '\n')

    def test_bare_operator_flag_before_the_query_is_accepted(self):
        result = subprocess.run([sys.executable, str(CLI), '--operator', 'FXBAREOP'], cwd=str(self.repo),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('FXBAREOP', result.stdout)


class VerificationFourFixtureMatrixClaudeTests(unittest.TestCase):
    """Verification 4's fixture matrix for Claude Code: one fixture per injected class the plan
    names (instruction dump, environment context, skill body, task notification, cross-session
    message, supervision envelope) and one per envelope kind memory itself writes. None is
    stored as the operator's."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxmatrix').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxmatrix/smatrix.jsonl'

    def test_no_injected_class_or_envelope_kind_is_ever_stored_as_operator(self):
        cwd = str(self.repo)
        records = []
        counter = [0]

        def human(uid, text, meta=False, origin_kind='human', msg_id=None, body=None, no_origin=False,
                  prompt_source='typed'):
            counter[0] += 1
            record = {'type': 'user', 'uuid': uid, 'sessionId': 'smatrix',
                      'timestamp': f'2026-02-01T00:{counter[0]:02d}:00Z', 'cwd': cwd}
            if not no_origin:
                record['origin'] = {'kind': origin_kind}
                if msg_id:
                    record['origin']['msg_id'] = msg_id
                if body:
                    record['origin']['body'] = body
            if meta:
                record['isMeta'] = True
            else:
                record['entrypoint'] = 'cli'
                record['promptSource'] = prompt_source
                record['turnOrigin'] = True
                record['turnPosition'] = {'turnIndex': counter[0]}
            record['message'] = {'role': 'user', 'content': text}
            return record

        # 1-3: the classes Claude marks `isMeta` (probe evidence, memory-probes-20261207/claude/
        # NOTES.txt: "Skill bodies are isMeta"; an instruction/environment dump shares the mark).
        # A real `isMeta` record carries no `origin` field at all (task item 10, fixed as part of
        # this task: the fixture used to put `origin.kind: "human"` on these, a shape no real
        # injected record has).
        records.append(human('inst-1', 'FXM-INSTRUCTION-DUMP tool definitions follow', meta=True, no_origin=True))
        records.append(human('env-1', 'FXM-ENVIRONMENT-CONTEXT working-directory variables follow', meta=True,
                              no_origin=True))
        records.append(human('skill-1', 'FXM-SKILL-BODY skill instructions follow', meta=True, no_origin=True))
        # 4: a task notification. Its own origin kind is the literal one the client writes,
        # `"task-notification"` (confirmed against this machine's own real session files, task
        # item 10 -- the fixture used to write a placeholder `"task"`), with `promptSource:
        # "system"` alongside it, as real data pairs the two; `_message`'s own rule (any kind
        # other than "human" is inter-agent) is unaffected by the literal string.
        records.append(human('task-1', 'FXM-TASK-NOTIFICATION the subagent finished',
                              origin_kind='task-notification', prompt_source='system'))
        # 5: a cross-session message -- a peer message; the client wraps it in its own words, and
        # the registry keeps the sender's own unwrapped body (session_scan.py's `_message`),
        # unknown to the supervision ledger here (no ledger file exists in this fixture).
        records.append(human('peer-1', '<cross-session-message from-name="x">FXM-PEER-BODY</cross-session-message>',
                              origin_kind='peer', msg_id='evt-fxm-unknown-1', body='FXM-PEER-BODY'))
        # 6: a raw supervision marker, delivered as if typed (shared/supervision/scheduler.py and
        # control.py write a notice this way, with no wrapping tag at all).
        records.append(human('sup-1', 'AI_KIT_SUPERVISION_NOTICE {"event_id": "fxm-notice-1"}'))
        # 7-11: the five envelope kinds memory itself writes (origin.ENVELOPE_KINDS), delivered as
        # if typed -- the checkpoint request and the closure-run launch prompt really are; the
        # rest are fixtured the same conservative way since rule 1 depends only on the text, never
        # on how the record reached the session.
        for kind in origin.ENVELOPE_KINDS:
            records.append(human(f'env-kind-{kind}',
                                 f'<mrcall-kit-memory kind="{kind}">\nFXM-{kind}\n</mrcall-kit-memory>'))

        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        rows = {row['msg_id']: dict(row) for row in conn.execute(
            "SELECT msg_id, origin FROM messages WHERE client='claude' AND session_id='smatrix'")}
        conn.close()

        for msg_id, row in rows.items():
            self.assertNotEqual(row['origin'], 'operator', f"{msg_id} must never be stored as the operator's")

        # A real `isMeta` record carries no `origin` field at all (confirmed against this
        # machine's own session files, task item 10); `session_scan.py`'s own gate on a "user"
        # record (`origin.get('kind') and not toolUseResult`) never builds a message from one at
        # all, so each stays entirely absent from the store rather than present under 'client' --
        # a pre-existing, stated limit this fixture correction leaves unchanged ("outcome
        # unaffected"), not something item 10 asks this task to repair.
        self.assertNotIn('inst-1', rows)
        self.assertNotIn('env-1', rows)
        self.assertNotIn('skill-1', rows)
        self.assertEqual(rows['task-1']['origin'], 'inter-agent')
        self.assertEqual(rows['peer-1']['origin'], 'inter-agent')
        self.assertEqual(rows['sup-1']['origin'], 'kit')
        for kind in origin.ENVELOPE_KINDS:
            self.assertEqual(rows[f'env-kind-{kind}']['origin'], 'kit', kind)


class VerificationFourFixtureMatrixCodexTests(unittest.TestCase):
    """Verification 4's fixture matrix for Codex. None is stored as the operator's; the task
    notification class is a stated Codex limit (design contract 7a, docs/memory.md "Measured
    support": a subagent's task is marked `user.text`, indistinguishable from a typed message by
    kind alone) that still never promotes to `operator` -- it falls to rule 4's `unknown`."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.codex_home = base / 'codex-home'
        self.day_dir = self.codex_home / 'sessions/2026/02/01'
        self.day_dir.mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CODEX_HOME=str(self.codex_home),
                        CLAUDE_CONFIG_DIR=str(base / 'claude-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))

    def _user(self, msg_id, text, kinds, at):
        return {'type': 'response_item', 'timestamp': at, 'payload': {
            'type': 'message', 'id': msg_id, 'role': 'user',
            'content': [{'type': 'input_text', 'text': text}],
            'internal_chat_message_metadata_passthrough': {'content_item_kinds': kinds}}}

    def test_no_injected_class_or_envelope_kind_is_ever_stored_as_operator(self):
        session_id = '01afxmatrixcodex00000000000000000a'
        cwd = str(self.repo)
        at = lambda n: f'2026-02-01T00:{n:02d}:00Z'  # noqa: E731
        records = [{'type': 'session_meta', 'timestamp': at(0),
                    'payload': {'id': session_id, 'session_id': session_id, 'cwd': cwd,
                               'source': 'vscode', 'originator': 'codex-tui'}}]
        # 1-3: injected classes the client's own `content_item_kinds` marks (design contract 7a:
        # agents_md.instructions, environments.environment_context, skills.selected_skill_
        # instructions).
        records.append(self._user('instr-1', 'FXM-CODEX-INSTRUCTION-DUMP', ['agents_md.instructions'], at(1)))
        records.append(self._user('env-1', 'FXM-CODEX-ENVIRONMENT-CONTEXT', ['environments.environment_context'], at(2)))
        records.append(self._user('skill-1', 'FXM-CODEX-SKILL-BODY', ['skills.selected_skill_instructions'], at(3)))
        # 4: a subagent's task notification -- the probe found this indistinguishable from a typed
        # message by kind/provenance alone (stated limit); it falls through to rule 4 (complete
        # history, no prompt-history match here) as `unknown`, never `operator`.
        records.append(self._user('task-1', 'FXM-CODEX-TASK-NOTIFICATION', ['user.text'], at(4)))
        # 5/6: supervision delivers both a cross-session reply and a scheduler event as a plain
        # marker-prefixed prompt on Codex (shared/supervision/scheduler.py, control.py), marked
        # `user.text` the same as a typed message -- caught by rule 1's own text check, never the
        # client mark.
        records.append(self._user('cross-1', 'AI_KIT_SUPERVISION_MESSAGE {"event_id": "fxm-cross-1"}',
                                   ['user.text'], at(5)))
        records.append(self._user('sup-1', 'AI_KIT_SUPERVISOR_EVENT {"event_id": "fxm-sup-1"}',
                                   ['user.text'], at(6)))
        # 7: the after-compaction text reaches Codex as a role=developer record (probe evidence,
        # memory-probes-20261207/codex/FINDINGS.txt Q3), which codex_reader.py's own read_session
        # never turns into a Message at all (it only builds one for role "user"/"assistant") --
        # the strongest possible "never the operator's".
        records.append({'type': 'response_item', 'timestamp': at(7), 'payload': {
            'type': 'message', 'id': 'aftercompact-1', 'role': 'developer',
            'content': [{'type': 'input_text',
                        'text': '<mrcall-kit-memory kind="after-compaction">\nFXM-after-compaction\n</mrcall-kit-memory>'}]}})
        # 8-11: the other four envelope kinds, delivered as a literal user prompt (the checkpoint
        # request and the closure-run launch prompt really are on Codex; the rest fixtured the
        # same conservative way).
        remaining_kinds = [kind for kind in origin.ENVELOPE_KINDS if kind != 'after-compaction']
        for offset, kind in enumerate(remaining_kinds, start=8):
            records.append(self._user(f'env-kind-{kind}',
                                      f'<mrcall-kit-memory kind="{kind}">\nFXM-{kind}\n</mrcall-kit-memory>',
                                      ['user.text'], at(offset)))

        path = self.day_dir / f'rollout-2026-02-01T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

        importer.import_project(self.repo, env=self.env, clients=['codex'])
        conn = store.open_project_db(self.repo, self.env)
        rows = {row['msg_id']: dict(row) for row in conn.execute(
            "SELECT msg_id, origin FROM messages WHERE client='codex' AND session_id=?", (session_id,))}
        conn.close()

        for msg_id, row in rows.items():
            self.assertNotEqual(row['origin'], 'operator', f"{msg_id} must never be stored as the operator's")
        self.assertNotIn('aftercompact-1', rows, 'a role=developer record is never stored as a message at all')

        self.assertEqual(rows['instr-1']['origin'], 'client')
        self.assertEqual(rows['env-1']['origin'], 'client')
        self.assertEqual(rows['skill-1']['origin'], 'client')
        self.assertEqual(rows['task-1']['origin'], 'unknown')
        self.assertEqual(rows['cross-1']['origin'], 'kit')
        self.assertEqual(rows['sup-1']['origin'], 'kit')
        for kind in remaining_kinds:
            self.assertEqual(rows[f'env-kind-{kind}']['origin'], 'kit', kind)


class VerificationFourFixtureMatrixOpenCodeTests(unittest.TestCase):
    """Verification 4's fixture matrix for OpenCode: a `system`/`skill`-typed row is never even
    turned into a Message at all (shared/memory/opencode.py's `read_session` only ever builds one
    from a `user`-typed row), so three of the plan's six injected classes (instruction dump,
    environment context, skill body) cannot threaten origin there in the first place. The other
    three (task notification, cross-session message, supervision envelope) have no shape to
    fixture at all on this client: no supervision transport reads an OpenCode session
    (docs/memory.md, "Origin"), and a subagent's own task lives only in its own, non-root
    session, which `discover_session_files` never yields -- stated limits, not invented shapes.
    The five envelope kinds memory itself writes are fixtured as literal `user`-typed rows; none
    is stored as the operator's."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.data_home = self.base / 'data'
        self.state_home = self.base / 'state'
        (self.data_home / 'opencode').mkdir(parents=True)
        (self.state_home / 'opencode').mkdir(parents=True)
        self.env = dict(os.environ, XDG_DATA_HOME=str(self.data_home), XDG_STATE_HOME=str(self.state_home),
                        XDG_CONFIG_HOME=str(self.base / 'config'), HOME=str(self.base),
                        CLAUDE_CONFIG_DIR=str(self.base / 'claude-home-unused'),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))

    def test_non_user_rows_make_no_message_and_envelope_kinds_are_never_operator(self):
        import sqlite3
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_memory_opencode_reader import SCHEMA  # noqa: E402 (the fixture's own real-shaped schema)
        db_path = self.data_home / 'opencode' / 'opencode.db'
        conn = sqlite3.connect(str(db_path))
        conn.executescript(SCHEMA)
        conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    ('smatrix', 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 9000, None))
        seq = [0]

        def insert_row(mtype, at, data):
            conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                        (f'm{seq[0]}', 'smatrix', mtype, seq[0], at, json.dumps(data)))
            seq[0] += 1

        # 1-3: instruction dump / environment context / skill body all land as `system`/`skill`
        # rows, never `user` -- a stated difference from Claude/Codex, not a guess.
        insert_row('system', 1000, {'text': 'FXM-OC-ENVIRONMENT-OR-INSTRUCTION-DUMP'})
        insert_row('skill', 1100, {'text': 'FXM-OC-SKILL-BODY'})
        for kind in origin.ENVELOPE_KINDS:
            insert_row('user', 2000, {'text': f'<mrcall-kit-memory kind="{kind}">\nFXM-{kind}\n</mrcall-kit-memory>'})
        conn.commit()
        conn.close()

        importer.import_project(self.repo, env=self.env, clients=['opencode'])
        conn = store.open_project_db(self.repo, self.env)
        rows = {row['msg_id']: dict(row) for row in conn.execute(
            "SELECT msg_id, origin FROM messages WHERE client='opencode' AND session_id='smatrix'")}
        conn.close()

        self.assertEqual(len(rows), len(origin.ENVELOPE_KINDS),
                         'only the five envelope-kind messages are stored; the system/skill rows made none')
        for msg_id, data in rows.items():
            self.assertNotEqual(data['origin'], 'operator', f"{msg_id} must never be stored as the operator's")
            self.assertEqual(data['origin'], 'kit')


class VerificationFourClosingSentencesTests(unittest.TestCase):
    """The three sentences that close verification 4, each pinned as its own test against a real
    session-file + prompt-history fixture, not just `origin.classify` called in isolation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fxclose').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))

    def _write_session(self, session_id, records):
        path = self.claude_home / 'projects/-fxclose' / f'{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        return path

    def test_pre_activation_session_with_prompt_history_yields_typed_operator_and_other_unknown(self):
        # No activation flag exists at all in this env: the session predates activation
        # entirely. Claude's own prompt history is still a "complete history" front end, so rule
        # 4 (never rule 5's activation-time fallback) decides the message that does not match it.
        cwd = str(self.repo)
        session_id = 'sclose1'
        self._write_session(session_id, [
            {'type': 'user', 'uuid': 'c1-typed', 'sessionId': session_id, 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'FXCLOSE-TYPED this matches the history'}},
            {'type': 'user', 'uuid': 'c2-other', 'sessionId': session_id, 'timestamp': '2026-01-01T00:01:00Z',
             'cwd': cwd, 'entrypoint': 'sdk-cli', 'promptSource': 'sdk',  # real shape: no 'origin' key at all
             'message': {'role': 'user', 'content': 'FXCLOSE-OTHER a headless message in the same session'}},
        ])
        history_path = self.claude_home / 'history.jsonl'
        with open(history_path, 'w') as handle:
            handle.write(json.dumps({'sessionId': session_id, 'project': cwd,
                                     'display': 'FXCLOSE-TYPED this matches the history',
                                     'timestamp': 1700000000000}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        rows = {row['msg_id']: row['origin'] for row in conn.execute(
            "SELECT msg_id, origin FROM messages WHERE client='claude' AND session_id=?", (session_id,))}
        conn.close()
        self.assertEqual(rows['c1-typed'], 'operator')
        self.assertEqual(rows['c2-other'], 'unknown')

    def test_pasted_prompt_stored_by_the_client_as_a_placeholder_is_the_operators(self):
        cwd = str(self.repo)
        session_id = 'sclose2'
        paste_message = ('Look at this:\n\n<pasted_content id="pc1">\nFXCLOSE-PASTE-BODY line one\n'
                         '</pasted_content id="pc1">\n\nwhat do you think')
        self._write_session(session_id, [
            {'type': 'user', 'uuid': 'c3-paste', 'sessionId': session_id, 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': cwd, 'origin': {'kind': 'human'},  # first prompt of a session: no promptSource (as observed)
             'message': {'role': 'user', 'content': paste_message}},
        ])
        history_path = self.claude_home / 'history.jsonl'
        with open(history_path, 'w') as handle:
            handle.write(json.dumps({
                'sessionId': session_id, 'project': cwd,
                'display': 'Look at this:\n[Pasted text #1 +1 lines]\nwhat do you think',
                'pastedContents': {'1': {'id': 1, 'content': 'FXCLOSE-PASTE-BODY line one'}},
                'timestamp': 1700000000000}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute(
            "SELECT origin FROM messages WHERE client='claude' AND session_id=? AND msg_id='c3-paste'",
            (session_id,)).fetchone()
        conn.close()
        self.assertEqual(row['origin'], 'operator')

    def test_headless_prompt_after_activation_is_unknown(self):
        # Claude is a "complete history" client (rule 4 always applies to its unmatched
        # messages), so a headless prompt stays `unknown` even once the session started well
        # after activation -- rule 5's activation-time fallback is for OpenCode alone.
        kit_home = self.base / 'kit'
        kit_home.mkdir()
        (kit_home / 'memory.on').write_text('2020-01-01T00:00:00+00:00')
        env = dict(self.env, MRCALL_KIT_HOME=str(kit_home))
        previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(kit_home)  # paths.is_active()/_activation_time() read the real environ
        self.addCleanup(lambda: (os.environ.pop('MRCALL_KIT_HOME', None) if previous_kit_home is None
                                 else os.environ.__setitem__('MRCALL_KIT_HOME', previous_kit_home)))
        cwd = str(self.repo)
        session_id = 'sclose3'
        self._write_session(session_id, [
            {'type': 'user', 'uuid': 'c4-headless', 'sessionId': session_id, 'timestamp': '2026-06-01T00:00:00Z',
             'cwd': cwd, 'entrypoint': 'sdk-cli', 'promptSource': 'sdk',  # real shape: no 'origin' key at all
             'message': {'role': 'user', 'content': 'FXCLOSE-HEADLESS-AFTER-ACTIVATION'}},
        ])
        importer.import_project(self.repo, env=env, clients=['claude'])
        conn = store.open_project_db(self.repo, env)
        row = conn.execute(
            "SELECT origin FROM messages WHERE client='claude' AND session_id=? AND msg_id='c4-headless'",
            (session_id,)).fetchone()
        conn.close()
        self.assertEqual(row['origin'], 'unknown')


    def test_headless_command_with_arguments_is_unknown(self):
        # A scheduled or scripted run can pass a command with arguments as its prompt. It is
        # not typed, so it must not be stored as the operator's, nor ever become open.
        kit_home = self.base / 'kit-headless-command'
        kit_home.mkdir()
        (kit_home / 'memory.on').write_text('2020-01-01T00:00:00+00:00')
        env = dict(self.env, MRCALL_KIT_HOME=str(kit_home))
        previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(kit_home)
        self.addCleanup(lambda: (os.environ.pop('MRCALL_KIT_HOME', None) if previous_kit_home is None
                                 else os.environ.__setitem__('MRCALL_KIT_HOME', previous_kit_home)))
        session_id = 'sclose4'
        envelope = ('<command-message>ops</command-message>\n<command-name>/ops</command-name>\n'
                    '<command-args>FXHEADLESSCMD run now</command-args>')
        self._write_session(session_id, [
            {'type': 'user', 'uuid': 'c5-headless-command', 'sessionId': session_id,
             'timestamp': '2026-06-01T00:00:00Z', 'cwd': str(self.repo), 'entrypoint': 'sdk-cli',
             'promptSource': 'sdk',  # real shape of a headless record: no 'origin' key
             'message': {'role': 'user', 'content': envelope}},
        ])
        importer.import_project(self.repo, env=env, clients=['claude'])
        conn = store.open_project_db(self.repo, env)
        rows = conn.execute("SELECT origin, state FROM messages WHERE client='claude' AND session_id=?",
                            (session_id,)).fetchall()
        conn.close()
        self.assertEqual([row['origin'] for row in rows], ['unknown'])
        self.assertNotEqual(rows[0]['state'], 'open')


class ReconcileStateTests(unittest.TestCase):
    """Item 3 (repair-pass gap): `recall reconcile REF --nothing` must store the state
    `nothing-durable`, never the `reconciled` state `--to PATH` uses -- the two had collapsed
    into one hardcoded state regardless of `--nothing` (defect found and fixed as part of this
    task: `cmd_reconcile` in shared/scripts/session_recall.py)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fx').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))

    def _write_two_operator_messages(self):
        cwd = str(self.repo)
        records = [
            {'type': 'user', 'uuid': 'r1', 'sessionId': 'srec', 'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
             'message': {'role': 'user', 'content': 'FXRECONCILE-NOTHING please note this'}},
            {'type': 'user', 'uuid': 'r2', 'sessionId': 'srec', 'timestamp': '2026-01-01T00:01:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'turnOrigin': True, 'turnPosition': {'turnIndex': 1},
             'message': {'role': 'user', 'content': 'FXRECONCILE-TO please file this'}},
        ]
        path = self.claude_home / 'projects/-fx/srec.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        refs = {row['msg_id']: row['reference'] for row in conn.execute(
            "SELECT msg_id, reference FROM messages WHERE client='claude' AND session_id='srec'")}
        conn.close()
        return refs

    def test_nothing_flag_stores_nothing_durable_with_no_destination(self):
        refs = self._write_two_operator_messages()
        result = subprocess.run([sys.executable, str(CLI), 'reconcile', refs['r1'], '--nothing'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT state, reconciled_to FROM messages WHERE reference=?", (refs['r1'],)).fetchone()
        conn.close()
        self.assertEqual(row['state'], 'nothing-durable')
        self.assertIsNone(row['reconciled_to'])

    def test_to_flag_stores_reconciled_with_its_destination(self):
        refs = self._write_two_operator_messages()
        result = subprocess.run([sys.executable, str(CLI), 'reconcile', refs['r2'], '--to', 'docs/example.md'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT state, reconciled_to FROM messages WHERE reference=?", (refs['r2'],)).fetchone()
        conn.close()
        self.assertEqual(row['state'], 'reconciled')
        self.assertEqual(row['reconciled_to'], 'docs/example.md')

    def test_neither_flag_is_refused(self):
        refs = self._write_two_operator_messages()
        result = subprocess.run([sys.executable, str(CLI), 'reconcile', refs['r1']],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertIn('exactly one', result.stderr)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT state FROM messages WHERE reference=?", (refs['r1'],)).fetchone()
        conn.close()
        self.assertEqual(row['state'], 'imported', 'a refused call must change nothing at all')

    def test_both_flags_together_are_refused(self):
        refs = self._write_two_operator_messages()
        result = subprocess.run([sys.executable, str(CLI), 'reconcile', refs['r1'], '--to', 'docs/x.md', '--nothing'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertIn('exactly one', result.stderr)

    def test_a_refused_reference_in_a_multi_ref_call_changes_nothing(self):
        refs = self._write_two_operator_messages()
        result = subprocess.run([sys.executable, str(CLI), 'reconcile', refs['r1'], 'op-doesnotexist0', '--to', 'docs/y.md'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 1)
        self.assertIn('not an operator message', result.stderr)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute("SELECT state, reconciled_to FROM messages WHERE reference=?", (refs['r1'],)).fetchone()
        conn.close()
        self.assertEqual(row['state'], 'imported', 'the valid reference before the refused one must stay untouched')
        self.assertIsNone(row['reconciled_to'])


class AccountingClassesTests(unittest.TestCase):
    """Item 3: `recall accounting` (`memory.accounting.history_accounting`) puts a bare command,
    shell-mode input, an unsent draft and a sent prompt each in their own class -- on Codex,
    whose history keeps a draft the client's own UI cleared before sending, indistinguishable
    from a sent prompt except by checking whether its text actually reached the rollout."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.codex_home = base / 'codex-home'
        self.day_dir = self.codex_home / 'sessions/2026/02/02'
        self.day_dir.mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CODEX_HOME=str(self.codex_home),
                        CLAUDE_CONFIG_DIR=str(base / 'claude-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))

    def test_four_history_entry_kinds_each_land_in_their_own_class(self):
        session_id = '01afxaccounting0000000000000000000a'
        cwd = str(self.repo)
        records = [
            {'type': 'session_meta', 'timestamp': '2026-02-02T00:00:00Z',
             'payload': {'id': session_id, 'session_id': session_id, 'cwd': cwd,
                        'source': 'vscode', 'originator': 'codex-tui'}},
            {'type': 'response_item', 'timestamp': '2026-02-02T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'acc-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FXACCOUNT-SENT this one reaches the session'}]}},
            {'type': 'response_item', 'timestamp': '2026-02-02T00:00:02Z', 'payload': {
                'type': 'message', 'id': 'acc-answer-1', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': 'FXACCOUNT-ANSWER'}]}},
        ]
        path = self.day_dir / f'rollout-2026-02-02T00-00-00-{session_id}.jsonl'
        with open(path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')
        history_path = self.codex_home / 'history.jsonl'
        with open(history_path, 'w') as handle:
            for entry in [
                {'session_id': session_id, 'ts': 1700000000, 'text': '/compact'},
                {'session_id': session_id, 'ts': 1700000010, 'text': '!echo FXACCOUNT-SHELL'},
                {'session_id': session_id, 'ts': 1700000020, 'text': 'FXACCOUNT-DRAFT cleared before sending'},
                {'session_id': session_id, 'ts': 1700000030, 'text': 'FXACCOUNT-SENT this one reaches the session'},
            ]:
                handle.write(json.dumps(entry) + '\n')

        importer.import_project(self.repo, env=self.env, clients=['codex'])
        import memory.accounting as accounting  # noqa: E402
        result = accounting.history_accounting(self.repo, env=self.env, clients=['codex'])
        classes = result['codex']['classes']
        self.assertEqual(classes['slash_or_shell'], 2, classes)  # the bare command and the shell-mode input
        self.assertEqual(classes['draft'], 1, classes)           # the unsent draft
        self.assertEqual(classes['matched'], 1, classes)         # the sent prompt


class FirstImportProgressTests(unittest.TestCase):
    """Item 2: the first, untimed `recall import` of a client's history reports progress on
    standard error, quiet when there is nothing new to do, and never through a hook or the
    startup text (whose own `_refresh` calls always pass a budget, never `None`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxprogress').mkdir(parents=True)
        # Milestone review 3 (2026-12-09), finding 1: this class's own `import`/`hook` subprocess
        # calls below reach `register.seed_activated_clients`, which resolves the kit home from
        # `MRCALL_KIT_HOME` alone, never this dict's other keys -- isolated here too, or the
        # write lands in the real kit home.
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'),
                        MRCALL_KIT_HOME=str(base / 'kit'))
        self.cwd = str(self.repo)
        self.session_path = self.claude_home / 'projects/-fxprogress/sprog.jsonl'
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'p1', 'sessionId': 'sprog',
                                     'timestamp': '2026-01-01T00:00:00Z', 'cwd': self.cwd, 'entrypoint': 'cli',
                                     'origin': {'kind': 'human'}, 'promptSource': 'typed',
                                     'message': {'role': 'user', 'content': 'FXPROGRESS hello'}}) + '\n')

    def test_a_bare_import_reports_progress_and_a_no_op_rerun_stays_silent(self):
        first = subprocess.run([sys.executable, str(CLI), 'import'], cwd=str(self.repo),
                               text=True, capture_output=True, env=self.env)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn('recall import: claude', first.stderr)

        second = subprocess.run([sys.executable, str(CLI), 'import'], cwd=str(self.repo),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stderr, '', 'a no-op re-import has nothing new to scan and must stay silent')

    def test_a_hook_entry_never_prints_progress(self):
        subprocess.run([sys.executable, str(CLI), 'import'], cwd=str(self.repo), text=True,
                       capture_output=True, env=self.env, check=True)
        result = subprocess.run([sys.executable, str(CLI), 'hook', 'Stop', '--client', 'claude'],
                                cwd=str(self.repo),
                                input=json.dumps({'session_id': 'sprog', 'cwd': str(self.repo),
                                                  'transcript_path': str(self.session_path)}),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('recall import:', result.stderr)

    def test_slice_startup_never_prints_progress_either(self):
        subprocess.run([sys.executable, str(CLI), 'import'], cwd=str(self.repo), text=True,
                       capture_output=True, env=self.env, check=True)
        result = subprocess.run([sys.executable, str(CLI), 'slice', 'startup', '--json'], cwd=str(self.repo),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('recall import:', result.stderr)


class OpenCodeChangeDetectionWalTests(unittest.TestCase):
    """D11 (native, round 2): OpenCode writes a live session's own gain into its own
    `opencode.db-wal` file; the main `opencode.db` file's own inode and size can stay unchanged
    for a whole session (observed: 4,096 bytes throughout one). A fixture database kept open in
    write-ahead mode reproduces exactly that: its main file's own stat is identical before and
    after a second message is added, and the second message must still be imported, never
    skipped by stale inode/size-based change detection."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.data_home = self.base / 'data'
        self.state_home = self.base / 'state'
        (self.data_home / 'opencode').mkdir(parents=True)
        (self.state_home / 'opencode').mkdir(parents=True)
        self.env = dict(os.environ, XDG_DATA_HOME=str(self.data_home), XDG_STATE_HOME=str(self.state_home),
                        XDG_CONFIG_HOME=str(self.base / 'config'), HOME=str(self.base),
                        CLAUDE_CONFIG_DIR=str(self.base / 'claude-home-unused'),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))
        self.db_path = self.data_home / 'opencode' / 'opencode.db'

    def test_a_second_message_is_imported_even_though_the_main_file_never_changes(self):
        import sqlite3
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_memory_opencode_reader import SCHEMA  # noqa: E402 (the fixture's own real-shaped schema)
        conn = sqlite3.connect(str(self.db_path))
        conn.execute('PRAGMA journal_mode=WAL')
        conn.executescript(SCHEMA)
        conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    ('swal', 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 1000, None))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m0', 'swal', 'user', 0, 1000, json.dumps({'text': 'FXWAL-FIRST hello'})))
        conn.commit()
        # Kept open for the rest of this test (`addCleanup` closes it only once every assertion
        # below is done): a real OpenCode session keeps its own database connection open the
        # whole time, and SQLite's own checkpoint-on-last-close would otherwise fold the `-wal`
        # file back into the main one and defeat the very condition this test reproduces.
        self.addCleanup(conn.close)

        importer.import_project(self.repo, env=self.env, clients=['opencode'])
        conn_check = store.open_project_db(self.repo, self.env)
        count_after_first = conn_check.execute(
            "SELECT count(*) AS n FROM messages WHERE client='opencode'").fetchone()['n']
        conn_check.close()
        self.assertEqual(count_after_first, 1)

        stat_before = self.db_path.stat()
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m1', 'swal', 'user', 1, 2000, json.dumps({'text': 'FXWAL-SECOND world'})))
        conn.commit()
        stat_after = self.db_path.stat()
        self.assertEqual((stat_before.st_ino, stat_before.st_size), (stat_after.st_ino, stat_after.st_size),
                         'the fixture must reproduce the main file staying unchanged, or this test proves nothing')

        importer.import_project(self.repo, env=self.env, clients=['opencode'])
        conn_check = store.open_project_db(self.repo, self.env)
        texts = [row['text'] for row in conn_check.execute(
            "SELECT text FROM messages WHERE client='opencode' ORDER BY at")]
        conn_check.close()
        self.assertIn('FXWAL-SECOND world', texts,
                      'the second message must not be skipped by stale inode/size change detection')


class OpenCodeOnceConnectionPerImportTests(unittest.TestCase):
    """Task item 9: the OpenCode reader opens its one shared database once per import run, not
    once per session -- the defect this fixes touched the WAL's own `-shm` file 221 times on a
    no-op import of this many real sessions; here, ten fixture sessions must cost at most one
    `sqlite3.connect`-level open for the whole run, including a no-op re-import."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        data_home = base / 'data'
        (data_home / 'opencode').mkdir(parents=True)
        self.env = dict(os.environ, XDG_DATA_HOME=str(data_home), XDG_STATE_HOME=str(base / 'state'),
                        XDG_CONFIG_HOME=str(base / 'config'), HOME=str(base),
                        CLAUDE_CONFIG_DIR=str(base / 'claude-home-unused'),
                        CODEX_HOME=str(base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.db_path = data_home / 'opencode' / 'opencode.db'
        import sqlite3
        sys.path.insert(0, str(ROOT / 'tests'))
        from test_memory_opencode_reader import SCHEMA  # noqa: E402
        conn = sqlite3.connect(str(self.db_path))
        conn.executescript(SCHEMA)
        for i in range(10):
            conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (f'sfx{i}', 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 1000, 1500))
            conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                        (f'm{i}', f'sfx{i}', 'user', 0, 1000, json.dumps({'text': f'FXONCE-{i} hello'})))
        conn.commit()
        conn.close()

    def test_a_no_op_reimport_of_ten_sessions_opens_the_database_at_most_once(self):
        import memory.opencode as opencode_module
        importer.import_project(self.repo, env=self.env, clients=['opencode'])  # first import, populates the store

        calls = []
        real_connect_ro = opencode_module._connect_ro

        def counting_connect_ro(path):
            calls.append(path)
            return real_connect_ro(path)

        opencode_module._connect_ro = counting_connect_ro
        try:
            stats = importer.import_project(self.repo, env=self.env, clients=['opencode'])
        finally:
            opencode_module._connect_ro = real_connect_ro
        self.assertEqual(stats['opencode']['files_skipped'], 10, 'this must be a genuine no-op re-import')
        self.assertLessEqual(len(calls), 1,
                             f'expected at most one connection for the whole no-op import of 10 sessions, got {len(calls)}')


class AfterCompactionSliceSelfImportsTests(unittest.TestCase):
    """D12 (native, round 2): `recall slice after-compaction` must import the session's own
    latest turn before answering, not only read whatever the store already happens to hold --
    the exact gap a mid-turn automatic compaction hits, whose own triggering message has not
    necessarily been through any turn-end import yet."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        # Item 3 (round 4): this CLI form's own self-import is now gated exactly like the plugin's
        # own after-compaction call -- it must refuse without an existing store or this profile.
        # What this class actually pins (D12: self-import freshness, not store creation on a bare
        # repository) still needs one or the other, so the fixture carries the profile.
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs' / '.doc-profile').write_text('leaf\n')
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxd12').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxd12/sd12.jsonl'

    def test_a_never_imported_message_still_appears_in_the_after_compaction_text(self):
        cwd = str(self.repo)
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({'type': 'user', 'uuid': 'd12-1', 'sessionId': 'sd12',
                                     'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                                     'origin': {'kind': 'human'}, 'promptSource': 'typed',
                                     'message': {'role': 'user', 'content': 'FXD12-MIDTURN the compacting turn'}}) + '\n')
        # No prior `recall import` and no store at all: this call alone must create the store and
        # import this session before computing the text, exactly as a first mid-turn compaction
        # would find it.
        result = subprocess.run([*UNHURRIED_CLI, 'slice', 'after-compaction',
                                 '--client', 'claude', '--session', 'sd12'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('FXD12-MIDTURN', result.stdout)


class AfterCompactionDeliveryRecordTests(unittest.TestCase):
    """D13 (native, round 2): each after-compaction delivery is recorded with its time, byte
    count and the compaction it answers where known, and `recall status` shows the count --
    the only evidence, on a client like OpenCode that stores the text nowhere, that it was ever
    delivered at all."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        # Item 3 (round 4): see AfterCompactionSliceSelfImportsTests.setUp -- this CLI form's own
        # self-import needs an existing store or the harness profile now, for every client.
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs' / '.doc-profile').write_text('leaf\n')
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxd13').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxd13/sd13.jsonl'

    def _write_session_with_compaction(self):
        cwd = str(self.repo)
        records = [
            {'type': 'user', 'uuid': 'd13-1', 'sessionId': 'sd13', 'timestamp': '2026-01-01T00:00:00Z', 'cwd': cwd,
             'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'FXD13-CONSTRAINT keep this in mind'}},
            {'type': 'system', 'subtype': 'compact_boundary', 'sessionId': 'sd13', 'timestamp': '2026-01-01T00:01:00Z',
             'compactMetadata': {'trigger': 'auto', 'preTokens': 1000, 'postTokens': 200}},
        ]
        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def test_a_delivery_is_recorded_with_bytes_and_the_compaction_it_answers(self):
        self._write_session_with_compaction()
        result = subprocess.run([*UNHURRIED_CLI, 'slice', 'after-compaction',
                                 '--client', 'claude', '--session', 'sd13'],
                                cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('FXD13-CONSTRAINT', result.stdout)

        conn = store.open_project_db(self.repo, self.env)
        rows = conn.execute(
            "SELECT client, session_id, bytes, compaction_at FROM after_compaction_deliveries").fetchall()
        compaction_row = conn.execute(
            "SELECT at FROM compactions WHERE client='claude' AND session_id='sd13'").fetchone()
        conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['client'], 'claude')
        self.assertEqual(rows[0]['session_id'], 'sd13')
        self.assertGreater(rows[0]['bytes'], 0)
        self.assertEqual(rows[0]['bytes'], len(result.stdout.rstrip('\n').encode('utf-8')))
        self.assertIsNotNone(compaction_row)
        self.assertEqual(rows[0]['compaction_at'], compaction_row['at'])

    def test_status_shows_the_delivery_count(self):
        self._write_session_with_compaction()
        subprocess.run([*UNHURRIED_CLI, 'slice', 'after-compaction',
                       '--client', 'claude', '--session', 'sd13'],
                      cwd=str(self.repo), text=True, capture_output=True, env=self.env, check=True)
        result = subprocess.run([sys.executable, str(CLI), 'status', '--json'], cwd=str(self.repo),
                                text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        status = json.loads(result.stdout)
        self.assertEqual(status['after_compaction_deliveries'].get('claude'), 1)


class ClaudeWorkerCompactionTests(unittest.TestCase):
    """A Claude Code hook call whose input carries `agent_id` fires inside a subagent or an
    in-process teammate, with the lead's session id: it gets none of the lead's after-compaction
    text, records no delivery and imports nothing, and its `PreCompact` gets the worker's own
    instructions for the summary."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        (self.repo / 'docs').mkdir()
        (self.repo / 'docs' / '.doc-profile').write_text('leaf\n')
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxwork').mkdir(parents=True)
        self.store_root = base / 'memory-store'
        self.kit_home = base / 'kit'
        self.kit_home.mkdir()
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.store_root),
                        MRCALL_KIT_HOME=str(self.kit_home))
        self.session_path = self.claude_home / 'projects/-fxwork/swork.jsonl'
        records = [
            {'type': 'user', 'uuid': 'w-1', 'sessionId': 'swork', 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': str(self.repo), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'FXWORK-LEAD the lead was told this'}},
            {'type': 'system', 'subtype': 'compact_boundary', 'sessionId': 'swork', 'timestamp': '2026-01-01T00:01:00Z',
             'compactMetadata': {'trigger': 'auto', 'preTokens': 1000, 'postTokens': 200}},
        ]
        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def run_hook(self, event, client='claude', **extra):
        payload = {'session_id': 'swork', 'cwd': str(self.repo), 'transcript_path': str(self.session_path)}
        payload.update(extra)
        return subprocess.run([sys.executable, str(CLI), 'hook', event, '--client', client], cwd=str(self.repo),
                              input=json.dumps(payload), text=True, capture_output=True, env=self.env)

    def deliveries(self):
        conn = store.open_project_db(self.repo, self.env)
        try:
            return conn.execute('SELECT COUNT(*) FROM after_compaction_deliveries').fetchone()[0]
        finally:
            conn.close()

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


class AfterCompactionCarriesTheWorkTests(unittest.TestCase):
    """What the after-compaction text carries on Claude Code beyond a session's own operator
    messages and hand-off: the hand-off a resumed session works from, and the prompts of a
    session that has no operator message. Every other client's text stays what it was."""

    BOUND = slices.AFTER_COMPACTION_BOUND
    ADOPTED = 'Hand-off this session works from (written by claude/sa; `recall resume sa` prints it whole):'
    PROMPTS = "Prompts this session was given (their origin is not established as the operator's):"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fxcarry').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'),
                        MRCALL_KIT_HOME=str(self.base / 'kit'))
        (self.base / 'kit').mkdir()
        (self.base / 'kit' / 'memory.on').write_text('1000')
        self._previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(self.base / 'kit')
        self.addCleanup(self._restore_kit_home)

    def _restore_kit_home(self):
        if self._previous_kit_home is None:
            os.environ.pop('MRCALL_KIT_HOME', None)
        else:
            os.environ['MRCALL_KIT_HOME'] = self._previous_kit_home

    def _record(self, session_id, index, text, typed=True):
        record = {'type': 'user', 'uuid': f'{session_id}-{index}', 'sessionId': session_id,
                  'timestamp': f'2026-01-01T00:{index // 60:02d}:{index % 60:02d}Z', 'cwd': str(self.repo),
                  'turnOrigin': True, 'turnPosition': {'turnIndex': index},
                  'message': {'role': 'user', 'content': text}}
        if typed:
            record.update({'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed'})
        else:
            record.update({'entrypoint': 'sdk-cli', 'promptSource': 'sdk'})  # a headless prompt: no 'origin' key
        return record

    def write_session(self, session_id, texts, typed=True):
        path = self.claude_home / 'projects/-fxcarry' / f'{session_id}.jsonl'
        with open(path, 'w') as handle:
            for index, text in enumerate(texts):
                handle.write(json.dumps(self._record(session_id, index, text, typed)) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])

    def handoff(self, session_id, at, marker, filler='', client='claude'):
        body = (f'## Hand-off\n- Goal: g\n- Constraints: {marker}-HEAD {filler}\n- Decided: d\n- Rejected: r\n'
                f'- State: s\n- Next: n\n- Ask: {marker}-TAIL')
        self.assertTrue(checkpoint.is_valid_checkpoint(body))
        conn = store.open_project_db(self.repo, self.env)
        try:
            conn.execute('INSERT INTO checkpoints(client, session_id, at, text, state, turn_id) VALUES(?,?,?,?,?,?)',
                         (client, session_id, at, body, None, f'turn-{at}'))
            conn.commit()
        finally:
            conn.close()

    def adopt(self, session_id, from_session_id, at, project_root=None, from_client='claude'):
        catalog = store.open_catalog_db(self.env)
        try:
            store.record_adoption(catalog, project_root or self.repo, 'claude', session_id,
                                  from_client, from_session_id, at)
        finally:
            catalog.close()

    def text(self, session_id, client='claude'):
        text = slices.after_compaction_slice(self.repo, client, session_id, self.env)
        self.assertLessEqual(len(text.encode('utf-8')), self.BOUND)
        return text

    def insert_message(self, client, session_id, text, origin_name):
        conn = store.open_project_db(self.repo, self.env)
        try:
            conn.execute(
                'INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, origin_rule) '
                'VALUES(?,?,?,?,?,?,?,?)', (client, session_id, 'm1', 't1', 1800000000.0, text, origin_name, 'fixture'))
            conn.commit()
        finally:
            conn.close()

    # -- the text that must not change ------------------------------------------------------

    def test_operator_messages_and_an_own_handoff_read_exactly_as_before(self):
        self.write_session('sown', ['FXOWN first', 'FXOWN second'])
        self.handoff('sown', 1800000000.0, 'FXOWNCK')
        self.assertEqual(
            self.text('sown'),
            '<mrcall-kit-memory kind="after-compaction">\nFXOWN first\n\nFXOWN second\n\nLatest checkpoint:\n'
            '## Hand-off\n- Goal: g\n- Constraints: FXOWNCK-HEAD \n- Decided: d\n- Rejected: r\n- State: s\n'
            '- Next: n\n- Ask: FXOWNCK-TAIL\n</mrcall-kit-memory>')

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

    # -- the adopted hand-off ---------------------------------------------------------------

    def test_a_resumed_session_gets_back_the_handoff_it_works_from(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK')
        self.write_session('sb', ['/ai-resume sa'])
        self.adopt('sb', 'sa', 1800000100.0)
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
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK')
        self.write_session('sb', ['/ai-resume sa'])
        self.adopt('sb', 'sa', 1800000100.0)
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
        self.adopt('sb', 'sa', 1800000100.0, project_root=str(self.base / 'elsewhere'))
        self.assertNotIn('FXACK', self.text('sb'))

    def test_a_catalog_that_cannot_be_read_leaves_the_text_without_the_adoption_and_says_so(self):
        from unittest import mock
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK')
        self.write_session('sb', ['/ai-resume sa'])
        self.adopt('sb', 'sa', 1800000100.0)
        plain = '<mrcall-kit-memory kind="after-compaction">\n/ai-resume sa\n</mrcall-kit-memory>'
        problems = []
        with mock.patch.object(store, 'adoption_for', side_effect=sqlite3.OperationalError('fixture: locked')):
            text = slices.after_compaction_slice(self.repo, 'claude', 'sb', self.env, problems=problems)
        self.assertEqual(text, plain)
        self.assertEqual(len(problems), 1)
        self.assertIn('fixture: locked', problems[0])

    def test_messages_keep_at_least_half_of_the_room_beside_a_large_adopted_handoff(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK', filler='h' * 12000)
        self.write_session('sb', [f'FXMSG{index} ' + 'm' * 1100 for index in range(6)])
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('FXACK-HEAD', text)
        self.assertNotIn('FXACK-TAIL', text)
        self.assertIn(slices._CUT_MARK, text)
        kept = [index for index in range(6) if f'FXMSG{index} ' + 'm' * 1100 in text]
        self.assertEqual(kept, [3, 4, 5], 'the three newest messages fit in half of the room')
        self.assertIn('left out', text)

    def test_a_short_message_leaves_the_rest_of_the_room_to_the_adopted_handoff(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK', filler='h' * 6500)
        self.write_session('sb', ['/ai-resume sa'])
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('FXACK-TAIL', text, 'the hand-off was cut although the messages left it the room')
        self.assertGreater(len(text.encode('utf-8')), self.BOUND // 2)

    def test_the_bound_holds_with_oversized_messages_and_an_oversized_adopted_handoff(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK', filler='漢' * 6000)
        self.write_session('sb', ['FXHUGE ' + 'é' * 9000, 'FXLAST ' + '€' * 4000])
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('FXACK-HEAD', text)
        self.assertIn('FXLAST', text)

    # -- a session with no operator message --------------------------------------------------

    def test_a_session_given_its_task_by_a_script_gets_the_prompt_back_under_the_origin_line(self):
        self.write_session('shead', ['FXTASK do the thing, reference HERON'], typed=False)
        self.assertEqual(
            self.text('shead'),
            '<mrcall-kit-memory kind="after-compaction">\n' + self.PROMPTS
            + '\n\nFXTASK do the thing, reference HERON\n</mrcall-kit-memory>')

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

    def test_one_operator_message_keeps_the_prompts_of_unknown_origin_out(self):
        path = self.claude_home / 'projects/-fxcarry' / 'smixed.jsonl'
        with open(path, 'w') as handle:
            handle.write(json.dumps(self._record('smixed', 0, 'FXSCRIPTED from a script', typed=False)) + '\n')
            handle.write(json.dumps(self._record('smixed', 1, 'FXTYPED by the operator')) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(self.text('smixed'),
                         '<mrcall-kit-memory kind="after-compaction">\nFXTYPED by the operator\n</mrcall-kit-memory>')

    def test_a_resumed_headless_session_gets_the_handoff_and_its_prompts(self):
        self.write_session('sa', ['FXA told the rule'])
        self.handoff('sa', 1800000000.0, 'FXACK')
        self.write_session('sb', ['/ai-resume sa'], typed=False)
        self.adopt('sb', 'sa', 1800000100.0)
        text = self.text('sb')
        self.assertIn('FXACK-HEAD', text)
        self.assertIn(self.PROMPTS + '\n\n/ai-resume sa', text)

    def test_a_session_with_nothing_at_all_still_gets_no_text(self):
        self.write_session('sseed', ['FXSEED creates the store'])
        self.assertEqual(self.text('no-such-session'), '')


class HookBudgetOnALargeFirstReadTests(unittest.TestCase):
    """Task item 7: a hook's own one-second budget must hold on the first, largest read of a
    session too. `time.monotonic()` already past `deadline` before the first line even forces
    the reader to stop at line 200 of a 500-record fixture; a second, unbounded call then
    finishes it with nothing lost or duplicated, and `recall status`/the after-compaction text
    both show the gap in between."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxd7').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxd7/sd7.jsonl'
        cwd = str(self.repo)
        records = []
        for i in range(250):
            records.append({'type': 'user', 'uuid': f'd7-u{i}', 'sessionId': 'sd7',
                            'timestamp': f'2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z', 'cwd': cwd,
                            'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                            'message': {'role': 'user', 'content': f'FXD7-MSG-{i:03d} body'}})
            records.append({'type': 'assistant', 'uuid': f'd7-a{i}', 'sessionId': 'sd7',
                            'timestamp': f'2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z',
                            'message': {'role': 'assistant', 'model': 'fixture-model',
                                        'content': [{'type': 'text', 'text': f'FXD7-ANSWER-{i:03d}'}]}})
        with open(self.session_path, 'w') as handle:
            for record in records:
                handle.write(json.dumps(record) + '\n')

    def test_an_already_expired_deadline_stops_at_a_line_boundary_and_resumes(self):
        from memory.reader import session_file
        entry = session_file(self.session_path, 'claude', 'sd7')
        expired = time.monotonic() - 1
        first = claude_reader.read_session(entry, None, deadline=expired)
        self.assertTrue(first.incomplete)
        self.assertLess(len(first.messages), 500, 'an already-expired deadline must stop short of the whole file')
        self.assertGreater(len(first.messages), 0, 'at least the first checked-every-200-lines batch must land')
        second = claude_reader.read_session(entry, first.cursor, deadline=None)
        self.assertFalse(second.incomplete)
        self.assertEqual(len(first.messages) + len(second.messages), 250,
                         'resuming from the returned cursor must account for every user message exactly once')
        first_texts = {m.text for m in first.messages}
        second_texts = {m.text for m in second.messages}
        self.assertEqual(first_texts & second_texts, set(), 'nothing may be read twice across the two calls')

    def test_import_project_marks_the_catalog_partial_and_status_incomplete_then_clears_it(self):
        deadline_env = dict(self.env)
        from memory import importer as importer_module
        real_import_entry = importer_module._import_entry

        def forced_short_budget(*args, **kwargs):
            kwargs['deadline'] = time.monotonic() - 1
            return real_import_entry(*args, **kwargs)

        importer_module._import_entry = forced_short_budget
        try:
            importer.import_project(self.repo, env=self.env, clients=['claude'])
        finally:
            importer_module._import_entry = real_import_entry
        conn = store.open_project_db(self.repo, self.env)
        partial_count = conn.execute("SELECT count(*) FROM messages WHERE client='claude'").fetchone()[0]
        self.assertLess(partial_count, 250, 'the forced-short first import must not have read everything')
        self.assertTrue(store.import_incomplete(conn, 'claude', 'sd7'))
        conn.close()
        catalog = store.open_catalog_db(self.env)
        row = catalog.execute(
            "SELECT status FROM files WHERE client='claude' AND session_id='sd7'").fetchone()
        catalog.close()
        self.assertEqual(row['status'], 'partial', 'a partial read must never be marked complete')

        # `slices.after_compaction_slice` re-imports what it can within its own small budget
        # before answering (by design: it is always as fresh as the budget allows), which would
        # finish this tiny fixture's file outright and clear the very marker just set -- calling
        # it directly, bypassing that re-import, isolates what this item actually pins: the text
        # itself states incompleteness when the marker says so.
        text = slices.after_compaction_slice(self.repo, 'claude', 'sd7', self.env)
        self.assertIn('incomplete', text)

        # An ordinary, unbounded import then finishes the file and clears the marker.
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        full_count = conn.execute("SELECT count(*) FROM messages WHERE client='claude'").fetchone()[0]
        self.assertEqual(full_count, 250)
        self.assertFalse(store.import_incomplete(conn, 'claude', 'sd7'))
        conn.close()


class ForgetThenImportTests(unittest.TestCase):
    """Task item 3: `recall forget --yes` followed by `recall import` must give the same store a
    first import would -- the defect this fixes left the store-root catalog's own rows for this
    project in place, so every client file stayed marked seen and the freshly empty database
    stayed empty until `--rebuild` forced a re-derive."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxforget').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxforget/sforget.jsonl'
        cwd = str(self.repo)
        with open(self.session_path, 'w') as handle:
            for record in [
                {'type': 'user', 'uuid': 'fg-1', 'sessionId': 'sforget', 'timestamp': '2026-01-01T00:00:00Z',
                 'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                 'message': {'role': 'user', 'content': 'FXFORGET-ONE first message'}},
                {'type': 'assistant', 'uuid': 'fg-a1', 'sessionId': 'sforget', 'timestamp': '2026-01-01T00:00:01Z',
                 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'FXFORGET-ANSWER'}]}},
            ]:
                handle.write(json.dumps(record) + '\n')

    def _digest(self):
        conn = store.open_project_db(self.repo, self.env)
        rows = sorted(dict(row) for row in conn.execute(
            "SELECT client, session_id, msg_id, text, origin FROM messages ORDER BY client, session_id, msg_id"))
        conn.close()
        return rows

    def test_forget_then_import_matches_a_first_import(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        first_digest = self._digest()
        self.assertTrue(first_digest)

        result = subprocess.run([sys.executable, str(CLI), 'forget', '--yes'],
                               cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(paths.project_db_path(self.repo, self.env, ensure=False).exists())

        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertEqual(stats['claude']['files_skipped'], 0,
                         'a forgotten project must be re-scanned from scratch, not skipped as unchanged')
        self.assertEqual(stats['claude']['messages_added'], 1)
        second_digest = self._digest()
        self.assertEqual(first_digest, second_digest)

    def test_forget_removes_the_databases_own_side_files_too(self):
        """Non-blocking finding of the milestone review: `recall forget` deleted the database
        but left a `-wal`/`-shm` (write-ahead mode, store.PROJECT_SCHEMA) or a `-journal` from an
        interrupted write beside it."""
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        db_path = paths.project_db_path(self.repo, self.env, ensure=False)
        side_files = [Path(str(db_path) + suffix) for suffix in ('-wal', '-shm', '-journal')]
        for side_file in side_files:
            side_file.write_text('leftover')
        result = subprocess.run([sys.executable, str(CLI), 'forget', '--yes'],
                               cwd=str(self.repo), text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(db_path.exists())
        for side_file in side_files:
            self.assertFalse(side_file.exists(), f'{side_file} must be removed along with the database')


class LayoutVersionMigrationTests(unittest.TestCase):
    """Task item 4: a store built under an earlier layout version is recognised and either
    migrated (`--rebuild`, keeping whatever reconciliation state it can still read) or refused
    with one line naming `recall import --rebuild` -- never a raw database error."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxlayout').mkdir(parents=True)
        # Milestone review 3 (2026-12-09), finding 1: this class's own `import` subprocess calls
        # below reach `register.seed_activated_clients`, which resolves the kit home from
        # `MRCALL_KIT_HOME` alone -- isolated here too, or the write lands in the real kit home.
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'),
                        MRCALL_KIT_HOME=str(base / 'kit'))
        self.session_path = self.claude_home / 'projects/-fxlayout/slayout.jsonl'
        cwd = str(self.repo)
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'lay-1', 'sessionId': 'slayout', 'timestamp': '2026-01-01T00:00:00Z',
                'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXLAYOUT-ONE keep this reconciled'}}) + '\n')

    def _downgrade_layout(self):
        """Simulates a store built by an older commit: the `search` table predates its own
        `reference` column, and the database carries no layout version at all (0, SQLite's own
        default) -- the exact shape the verifier's real store hit."""
        conn = store.open_project_db(self.repo, self.env)
        reference = conn.execute("SELECT reference FROM messages WHERE msg_id='lay-1'").fetchone()[0]
        conn.execute("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md' WHERE reference=?",
                    (reference,))
        conn.execute('DROP TABLE search')
        conn.execute("CREATE VIRTUAL TABLE search USING fts5(text, locator UNINDEXED, client UNINDEXED, "
                    "session_id UNINDEXED, at UNINDEXED, origin UNINDEXED, is_operator UNINDEXED)")
        conn.execute('PRAGMA user_version=0')
        conn.commit()
        conn.close()
        return reference

    def test_plain_commands_refuse_with_one_line_never_a_database_error(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        self._downgrade_layout()
        # Every reading command first calls `_refresh` (a bounded top-up import) and then opens
        # the very same project database itself to run its actual query; before task item 7's
        # repair, a refused `_refresh` logged its own line and swallowed the exception, so the
        # second, unguarded open raised the identical `LayoutMismatch` again and the top-level
        # handler printed it a second time (round 3's own N4 finding: "reading commands print
        # the refusal twice"). One stderr line, not two, for every one of these commands.
        for args in (['import'], ['search', 'FXLAYOUT'], ['session'], ['open'], ['status']):
            result = subprocess.run([sys.executable, str(CLI), *args], cwd=str(self.repo),
                                   text=True, capture_output=True, env=self.env)
            self.assertEqual(result.returncode, 1, args)
            self.assertIn('recall import --rebuild', result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            self.assertEqual(len(result.stderr.strip().splitlines()), 1, (args, result.stderr))

    def test_slice_startup_refuses_instead_of_a_silent_null(self):
        """Task item 3: `recall slice startup` must never answer a plain `null` for a store it
        could not even open -- that reads identically to "no store for this repository" and
        `doc-check.py --startup` (DocCheckMemoryStartupTests) only turns a *nonzero exit* into
        its `memory` advisory, so a swallowed-to-null refusal here would surface nowhere at all.
        """
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        self._downgrade_layout()
        result = subprocess.run([sys.executable, str(CLI), '--project', str(self.repo), '--json',
                                 'slice', 'startup'], cwd=str(self.repo), text=True,
                                capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertIn('recall import --rebuild', result.stderr)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1, result.stderr)

    def test_rebuild_migrates_and_keeps_the_reconciliation_state(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        reference = self._downgrade_layout()
        result = subprocess.run([sys.executable, str(CLI), 'import', '--rebuild'], cwd=str(self.repo),
                               text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute('SELECT state, reconciled_to FROM messages WHERE reference=?', (reference,)).fetchone()
        conn.close()
        self.assertEqual((row['state'], row['reconciled_to']), ('reconciled', 'docs/x.md'))
        search_result = subprocess.run([sys.executable, str(CLI), 'search', 'FXLAYOUT'], cwd=str(self.repo),
                                      text=True, capture_output=True, env=self.env)
        self.assertEqual(search_result.returncode, 0, search_result.stderr)
        self.assertIn('FXLAYOUT-ONE', search_result.stdout)


class KilledImportLeavesNothingOrphanedTests(unittest.TestCase):
    """Task B2: `store._busy_connect` opens the project database in autocommit mode
    (`isolation_level=None`); without an explicit transaction around a session's own increment,
    `insert_message`'s two separate writes (the `messages` row, then its own `search` row) each
    committed on their own, so a process killed between the two left that message permanently
    unsearchable -- a later import's own `message_exists` check already sees the row and never
    retries it. `_import_entry` now wraps the whole increment in one `BEGIN`/`COMMIT`; this pins
    it by making the SEARCH insert itself raise partway through a multi-message session and
    checking that NONE of that session's rows survived, then that a clean re-import recovers
    every one of them with nothing missing, duplicated, or permanently orphaned.

    Task A2 (the general per-file exception safety net) changed what the OUTER call sees: the
    raised exception no longer propagates out of `import_project` itself -- it is caught at the
    file boundary, the half-built transaction is rolled back exactly as before, and this one
    file is recorded as a finding instead of aborting every file after it. The atomicity
    property this test was written to pin (nothing partial survives a failure partway through)
    is unchanged and still checked below; only the outer `assertRaises` is gone."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxkill').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxkill/skill.jsonl'
        cwd = str(self.repo)
        with open(self.session_path, 'w') as handle:
            for index in range(5):
                handle.write(json.dumps({
                    'type': 'user', 'uuid': f'fk-{index}', 'sessionId': 'skill', 'timestamp': f'2026-01-01T00:0{index}:00Z',
                    'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'message': {'role': 'user', 'content': f'FXKILL-{index:02d} message'}}) + '\n')

    def test_a_failure_partway_through_leaves_nothing_of_the_session_written_at_all(self):
        real_insert_message = store.insert_message
        calls = {'n': 0}

        def flaky_insert_message(*args, **kwargs):
            calls['n'] += 1
            if calls['n'] == 3:
                raise RuntimeError('simulated kill partway through this session\'s own increment')
            return real_insert_message(*args, **kwargs)

        store.insert_message = flaky_insert_message
        try:
            # Task A2: the file-boundary safety net catches this instead of letting it propagate
            # -- the import as a whole finishes normally, with this one file recorded as a
            # finding, never raising out of `import_project`.
            importer.import_project(self.repo, env=self.env, clients=['claude'])
        finally:
            store.insert_message = real_insert_message
        catalog = store.open_catalog_db(self.env)
        try:
            findings = catalog.execute(
                "SELECT kind, detail FROM findings WHERE client='claude' AND path=?",
                (str(self.session_path),)).fetchall()
        finally:
            catalog.close()
        self.assertTrue(any('simulated kill' in (row[1] or '') for row in findings), findings)
        conn = store.open_project_db(self.repo, self.env)
        try:
            message_count = conn.execute("SELECT count(*) FROM messages WHERE session_id='skill'").fetchone()[0]
            search_count = conn.execute("SELECT count(*) FROM search WHERE session_id='skill'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(message_count, 0, 'a failed increment must leave no partial message row behind')
        self.assertEqual(search_count, 0, 'a failed increment must leave no orphaned search row behind')

        # A clean re-import recovers every message, each with its own search row -- nothing
        # left out, nothing inserted twice, by the catalog's own unchanged-file skip check
        # mistaking the aborted attempt for a completed one.
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            message_count = conn.execute("SELECT count(*) FROM messages WHERE session_id='skill'").fetchone()[0]
            search_count = conn.execute("SELECT count(*) FROM search WHERE session_id='skill'").fetchone()[0]
            orphans = conn.execute(
                "SELECT count(*) FROM messages m WHERE NOT EXISTS "
                "(SELECT 1 FROM search s WHERE s.locator = 'claude:skill:msg:' || m.msg_id)").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(message_count, 5)
        self.assertEqual(search_count, 5)
        self.assertEqual(orphans, 0)


class RebuildOnACurrentLayoutStoreTests(unittest.TestCase):
    """Task B2: `recall import --rebuild` must re-derive every record, not only on a store from
    an earlier layout version. Before this fix, `open_project_db` only dropped and recreated the
    project tables when the store's own `PRAGMA user_version` did not already match
    `LAYOUT_VERSION`; on an up-to-date store, `--rebuild` only bypassed the per-file catalog skip
    (every file was read again), but `_import_entry`'s own `message_exists` check still found
    every message already in the untouched table and silently skipped every single insert, so
    nothing was actually re-derived at all -- the exact case this milestone's own origin-rule
    repairs (the sixth commit) depend on `--rebuild` for."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxrebuild').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxrebuild/srebuild.jsonl'
        cwd = str(self.repo)
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'rb-1', 'sessionId': 'srebuild', 'timestamp': '2026-01-01T00:00:00Z',
                'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXREBUILD-ONE keep this reconciled'}}) + '\n')

    def test_rebuild_on_an_up_to_date_store_still_re_derives_and_keeps_reconciliation(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        reference = conn.execute("SELECT reference FROM messages WHERE msg_id='rb-1'").fetchone()[0]
        conn.execute("UPDATE messages SET state='reconciled', reconciled_to='docs/y.md' WHERE reference=?",
                    (reference,))
        conn.commit()
        conn.close()

        # Corrupt the row in a way only a genuine re-derive (not a no-op skip) would repair:
        # a wrong `origin_rule`, as if an earlier version of the origin rule had mis-classified it.
        conn = store.open_project_db(self.repo, self.env)
        conn.execute("UPDATE messages SET origin_rule='stale-rule-from-an-older-bug' WHERE reference=?",
                    (reference,))
        conn.commit()
        conn.close()

        stats = importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=True)
        self.assertGreater(stats['claude']['messages_added'], 0, '--rebuild must actually re-derive, not skip')
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute(
            "SELECT state, reconciled_to, origin_rule FROM messages WHERE reference=?", (reference,)).fetchone()
        conn.close()
        self.assertEqual((row['state'], row['reconciled_to']), ('reconciled', 'docs/y.md'))
        self.assertNotEqual(row['origin_rule'], 'stale-rule-from-an-older-bug',
                            '--rebuild must re-derive the origin rule, not keep the stale one from before')


class RegisterPostToolUseRetiredTests(unittest.TestCase):
    """docs/briefs/2026-12-17-retire-automatic-checkpoint.md: Claude never registers
    `PostToolUse` any more -- it was the retired milestone M3 automatic checkpoint request's
    only use -- and `recall on claude` removes a kit-owned `PostToolUse` group an earlier
    install left registered, without touching a foreign hook on that same event."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'home').mkdir()
        self._previous = {name: os.environ.get(name) for name in ('HOME',)}
        os.environ['HOME'] = str(self.base / 'home')
        self.addCleanup(self._restore)

    def _restore(self):
        for name, value in self._previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_install_never_registers_posttooluse(self):
        self.assertNotIn('PostToolUse', register.events('claude'))
        changed = register.mutate_json('claude', enable=True, dry_run=False)
        self.assertTrue(changed)
        self.assertNotIn('PostToolUse', register.registered_events('claude'))

    def test_recall_on_removes_a_kit_owned_posttooluse_left_by_an_earlier_install(self):
        path = register.settings_path('claude')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'hooks': {'PostToolUse': [
            {'hooks': [{'type': 'command', 'command': register.command('PostToolUse', 'claude')}]},
            {'hooks': [{'type': 'command', 'command': 'echo not-ours'}]},
        ]}}))
        register.mutate_json('claude', enable=True, dry_run=False)
        value = json.loads(path.read_text())
        self.assertEqual(value['hooks']['PostToolUse'],
                         [{'hooks': [{'type': 'command', 'command': 'echo not-ours'}]}])

    def test_stop_sessionstart_precompact_stay_registered(self):
        register.mutate_json('claude', enable=True, dry_run=False)
        registered = register.registered_events('claude')
        self.assertIn('Stop', registered)
        self.assertIn('SessionStart', registered)
        self.assertIn('PreCompact', registered)


# Shared by LayoutMigrationV2ToV3Tests and ConcurrentMigrationTests (milestone review of M3,
# round 3): a module-level helper, never a base class either test inherits, so the second test
# class does not also re-run the first one's own test methods under its own name.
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


class LayoutMigrationV2ToV3Tests(unittest.TestCase):
    """Milestone review of M3, finding B2: a store at layout version 2 (the shape every real
    project store on this machine was still at when M3 bumped `LAYOUT_VERSION` to 3) must open
    under the new code with no `LayoutMismatch` and no data loss, with no `--rebuild` required.
    Builds a genuine v2-shaped store by hand (main's own pre-M3 `PROJECT_SCHEMA`), never reusing
    the current module's schema, so this test actually exercises the migration path rather than
    starting from the already-current shape."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}

    def _build_v2_store(self):
        _build_v2_store(self.root, self.env)

    def test_v2_store_opens_without_rebuild_and_keeps_every_row(self):
        self._build_v2_store()
        before = store._busy_connect(paths.project_db_path(self.root, self.env))
        counts_before = {t: before.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
                         for t in ('sessions', 'turns', 'messages', 'compactions', 'checkpoints',
                                   'after_compaction_deliveries')}
        before.close()

        conn = store.open_project_db(self.root, self.env)  # must NOT raise LayoutMismatch
        self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.LAYOUT_VERSION)
        counts_after = {t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in counts_before}
        self.assertEqual(counts_before, counts_after, 'the migration must not drop or duplicate any row')

        checkpoint_row = conn.execute("SELECT turn_id, context_tokens FROM checkpoints WHERE session_id='s1'").fetchone()
        self.assertTrue(checkpoint_row['turn_id'], 'a migrated checkpoint must get a non-empty synthetic turn_id')
        self.assertIsNone(checkpoint_row['context_tokens'])
        self.assertFalse(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoint_requests'").fetchone(),
            'checkpoint_requests did not exist at v2, and the retired table must not exist after '
            'migration either (docs/briefs/2026-12-17-retire-automatic-checkpoint.md)')
        session_row = conn.execute("SELECT last_context_tokens, last_context_window FROM sessions WHERE session_id='s1'").fetchone()
        self.assertIsNone(session_row['last_context_tokens'])
        self.assertIsNone(session_row['last_context_window'])
        conn.close()

    def test_a_second_v2_checkpoint_row_gets_a_distinct_synthetic_turn_id(self):
        self._build_v2_store()
        conn = store._busy_connect(paths.project_db_path(self.root, self.env))
        conn.execute("INSERT INTO checkpoints(client, session_id, at, text, state) "
                    "VALUES('claude', 's1', 6.0, 'a second old-shape checkpoint', 'received')")
        conn.commit()
        conn.close()

        conn = store.open_project_db(self.root, self.env)
        turn_ids = [row['turn_id'] for row in conn.execute("SELECT turn_id FROM checkpoints WHERE session_id='s1'")]
        conn.close()
        self.assertEqual(len(turn_ids), 2)
        self.assertEqual(len(set(turn_ids)), 2, 'two migrated checkpoints must not collide on the same turn_id')

    def test_explicit_rebuild_on_a_v2_store_still_works(self):
        self._build_v2_store()
        conn = store.open_project_db(self.root, self.env, rebuild=True)
        self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.LAYOUT_VERSION)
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


class SessionsNameColumnIsAdditiveAtTheSameLayoutVersionTests(unittest.TestCase):
    """Milestone review 1, finding 4: a version BUMP for `sessions.name` made an installed OLDER
    copy of this module refuse every store this version had touched (`LayoutMismatch`, with no
    real incompatibility -- the older code never selects the column by name at all), breaking
    the plan's own rollback claim ("the stored names are additive"). `sessions.name` is instead
    added in place at the SAME layout version (3), under the same `BEGIN IMMEDIATE` lock
    technique `LayoutMigrationV2ToV3Tests` already pins for the v2->v3 step."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}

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

    def test_explicit_rebuild_on_a_pre_name_store_still_works(self):
        _build_pre_name_store(self.root, self.env)
        conn = store.open_project_db(self.root, self.env, rebuild=True)
        self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.LAYOUT_VERSION)
        session_cols = {row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
        self.assertIn('name', session_cols)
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


class ConcurrentMigrationTests(unittest.TestCase):
    """Milestone review of M3, round 3, non-blocking note 1: several processes opening the SAME
    real version-2 store at once used to race the migration's own write-lock upgrade -- a plain
    `BEGIN` takes no lock until the first write, so more than one process could pass the
    `version == 2` check and then race to upgrade together -- and fail with `OperationalError:
    database is locked` even with the 10s `busy_timeout` already in place (the reviewer's own
    reproduction: 18 of 30 concurrent first opens of 10 real stores failed this way).
    `BEGIN IMMEDIATE` fixes it by taking the write lock up front, so a second process blocks
    cleanly on it instead. This drives several REAL, separate `python3` processes (never only
    threads of this one interpreter, which would not reproduce SQLite's real file-level locking)
    against one v2 store at once, and requires every open to succeed with the data intact --
    reuses the module-level `_build_v2_store`/`V2_SCHEMA` above (never a copy, never inheriting
    `LayoutMigrationV2ToV3Tests` as a base class, which would re-run its own tests a second time
    under this class's name too)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = str(Path(self.tmp.name) / 'repo')
        Path(self.root).mkdir()
        self.env = {'MRCALL_KIT_MEMORY_HOME': str(Path(self.tmp.name) / 'memory-store')}

    WORKER_TEMPLATE = (
        "import json, pathlib, sys\n"
        "sys.path.insert(0, {shared!r})\n"
        "from memory import store\n"
        "store.paths.project_db_path = lambda root, env=None, ensure=True: pathlib.Path({db_path!r})\n"
        "try:\n"
        "    conn = store.open_project_db({root!r}, {{}})\n"
        "    version = conn.execute('PRAGMA user_version').fetchone()[0]\n"
        "    messages = conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0]\n"
        "    turn_id = conn.execute(\"SELECT turn_id FROM checkpoints WHERE session_id='s1'\").fetchone()[0]\n"
        "    conn.close()\n"
        "    print(json.dumps({{'ok': True, 'version': version, 'messages': messages, 'turn_id': turn_id}}))\n"
        "except Exception as exc:\n"
        "    print(json.dumps({{'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)}}))\n"
    )

    def test_several_real_processes_opening_one_v2_store_at_once_all_succeed(self):
        _build_v2_store(self.root, self.env)
        db_path = paths.project_db_path(self.root, self.env)
        worker_path = Path(self.tmp.name) / 'worker.py'
        worker_path.write_text(self.WORKER_TEMPLATE.format(
            shared=str(ROOT / 'shared'), db_path=str(db_path), root=self.root))

        procs = [subprocess.Popen(['python3', str(worker_path)], stdout=subprocess.PIPE, text=True)
                for _ in range(5)]
        results = [json.loads(p.communicate(timeout=30)[0]) for p in procs]

        failures = [r for r in results if not r['ok']]
        self.assertEqual(failures, [], f'every concurrent first open must succeed; got {failures}')
        self.assertTrue(all(r['version'] == store.LAYOUT_VERSION for r in results),
                        f'every open must see the migrated version 3: {results}')
        self.assertTrue(all(r['messages'] == 1 for r in results),
                        f'the one real message must survive the migration intact: {results}')
        self.assertEqual(len({r['turn_id'] for r in results}), 1,
                         'every process must see the SAME synthetic turn_id, not a fresh one each time')


class SurrogateEscapeTests(unittest.TestCase):
    """Task A2 (review e7): a lone UTF-16 surrogate escape (`\\ud83d`, what a client's own JSON
    encoder emits for a cut UTF-16 pair) in a real assistant message used to make
    `sqlite3`'s own TEXT bind raise `UnicodeEncodeError: ... surrogates not allowed` the moment
    this text reached `insert_message`/`upsert_turn`, aborting the whole project's import and
    leaving every file discovered after the bad one unread. `store._sanitize_text` replaces the
    one bad character with U+FFFD before the bind; the file-boundary safety net in
    `importer._import_entry` is the backstop for anything this sanitizer still misses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxsurrogate').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        cwd = str(self.repo)

        def write(name, records):
            with open(self.claude_home / 'projects/-fxsurrogate' / f'{name}.jsonl', 'w') as handle:
                for record in records:
                    handle.write(json.dumps(record) + '\n')

        def user(uid, sid, ts, text):
            return {'type': 'user', 'uuid': uid, 'sessionId': sid, 'timestamp': ts, 'cwd': cwd,
                   'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                   'message': {'role': 'user', 'content': text}}

        def asst(uid, sid, ts, text):
            return {'type': 'assistant', 'uuid': uid, 'sessionId': sid, 'timestamp': ts,
                   'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn',
                               'content': [{'type': 'text', 'text': text}]}}

        write('s1', [user('u1', 's1', '2026-02-01T00:00:00Z', 'FXSURROGATE-GOOD-ONE first'),
                     asst('a1', 's1', '2026-02-01T00:00:05Z', 'ok')])
        write('s2', [user('v1', 's2', '2026-02-01T01:00:00Z', 'FXSURROGATE-GOOD-TWO second'),
                     asst('b1', 's2', '2026-02-01T01:00:05Z', 'before \ud83d after'),
                     user('v2', 's2', '2026-02-01T01:01:00Z', 'FXSURROGATE-GOOD-THREE third')])
        write('s3', [user('w1', 's3', '2026-02-01T02:00:00Z', 'FXSURROGATE-GOOD-FOUR fourth')])

    def test_import_survives_a_lone_surrogate_and_keeps_text_searchable_around_it(self):
        stats = importer.import_project(self.repo, env=self.env, clients=['claude'])
        self.assertFalse(stats.get('timed_out'))
        conn = store.open_project_db(self.repo, self.env)
        try:
            # The three good messages around the bad one, and the bad session's own two user
            # messages, all made it in -- the per-file safety net never had to discard anything
            # here, since the sanitizer fixed the text before the write.
            for needle in ('FXSURROGATE', 'GOOD'):
                hits = conn.execute('SELECT 1 FROM search WHERE search MATCH ?', (needle,)).fetchall()
                self.assertEqual(len(hits), 4, f'{needle} must still be found in all four messages')
            # The surrogate itself is replaced, never raised on retrieval, and the words on
            # either side of it are untouched and still searchable. The assistant's own reply
            # is a turn's `final_answer`, not a `messages` row; `turn_id` is the preceding
            # user message's own uuid ('v1'), not the assistant record's own ('b1').
            stored = conn.execute(
                "SELECT final_answer FROM turns WHERE client='claude' AND session_id='s2' AND turn_id='v1'").fetchone()
            self.assertIsNotNone(stored)
            self.assertEqual(stored['final_answer'], 'before � after')
            self.assertNotIn('\ud83d', stored['final_answer'])
            for needle in ('before', 'after'):
                hits = conn.execute('SELECT 1 FROM search WHERE search MATCH ?', (needle,)).fetchall()
                self.assertTrue(hits, f'{needle} must still be searchable around the replaced character')
        finally:
            conn.close()
        # recall status/search go through the exact same store; neither must ever raise again
        # on this project once the bad text is in (A2's own "search and status exit 1" symptom).
        conn = store.open_project_db(self.repo, self.env)
        try:
            conn.execute("SELECT text FROM search WHERE search MATCH ?", ('before',)).fetchall()
        finally:
            conn.close()


class HistoricalBelongingSurvivesARemovedWorktreeTests(unittest.TestCase):
    """Task A3 (review e10): a session whose own working directory was a linked worktree later
    removed (`git worktree remove`) must not go from stored to absent on `--rebuild`. The live
    resolution (`paths.project_root`) cannot even run `git -C <gone path>` any more and returns
    `None`; `_belongs` now distinguishes that ("could not decide") from a confirmed non-match, so
    `_import_entry` can fall back to this project's own catalog history instead of silently
    dropping a session the worktree's removal did not actually change the content of."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.worktree = self.repo / '.claude' / 'worktrees' / 'w1'
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-q', str(self.worktree)], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxwt').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        with open(self.claude_home / 'projects/-fxwt/swt.jsonl', 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'wt-1', 'sessionId': 'swt', 'timestamp': '2026-02-01T00:00:00Z',
                'cwd': str(self.worktree), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXWT-SESSION decision'}}) + '\n')

    def test_rebuild_after_the_worktree_is_removed_keeps_the_session_stored(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        before = conn.execute("SELECT count(*) FROM messages WHERE session_id='swt'").fetchone()[0]
        conn.close()
        self.assertEqual(before, 1, 'the session must be stored while the worktree still exists')

        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'remove', '--force', str(self.worktree)], check=True)
        importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        after = conn.execute("SELECT count(*) FROM messages WHERE session_id='swt'").fetchone()[0]
        conn.close()
        self.assertEqual(after, 1, 'a rebuild must not drop a session merely because its own '
                                   'worktree directory is gone -- the record is the only copy left')


class HistoricalBelongingFallbackDoesNotMisattributeTests(unittest.TestCase):
    """Milestone review finding 1: the e10 fallback above must rest on evidence that the
    session's OWN working directory resolved to this project at an earlier import -- never on
    `status`, which is written 'complete' just as readily for a session that only touched one
    of this project's files from an unrelated directory (review f1), and, since task A4, written
    'partial' for a session that does not belong at all whenever its read is cut short (review
    f2). Both reproductions are the review's own `rev/f1.py`/`rev/f2.py`, inlined here."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.outside = self.base / 'not-a-repo'
        self.outside.mkdir()
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fxattr').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))
        # The reader takes a session's own id from its FILE's name when the cursor carries none
        # of its own -- the filename must equal each test's own `sessionId` field exactly.
        self.session_path = self.claude_home / 'projects/-fxattr/sx.jsonl'

    def test_f1_a_touch_only_complete_status_does_not_grant_later_unrelated_turns(self):
        """A session outside any repository (own_belongs can never resolve True for it) whose
        FIRST turn edits a project file -- real belonging via `_touches`, not via its own
        directory -- must not let a LATER, unrelated turn of the same session in just because
        the catalog row the first turn earned reads 'complete'."""
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u1', 'sessionId': 'sx', 'timestamp': '2026-02-01T00:00:00Z',
                'cwd': str(self.outside), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXATTR-ONE edits the project'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a1', 'sessionId': 'sx', 'timestamp': '2026-02-01T00:00:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn', 'content': [
                    {'type': 'text', 'text': 'edited'},
                    {'type': 'tool_use', 'id': 't1', 'name': 'Edit',
                     'input': {'file_path': str(self.repo / 'f'), 'old_string': 'a', 'new_string': 'b'}}]}}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        texts = [row[0] for row in conn.execute('SELECT text FROM messages ORDER BY at')]
        conn.close()
        self.assertEqual(texts, ['FXATTR-ONE edits the project'])

        with open(self.session_path, 'a') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u2', 'sessionId': 'sx', 'timestamp': '2026-02-01T00:10:00Z',
                'cwd': str(self.outside), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXATTR-TWO private unrelated work'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a2', 'sessionId': 'sx', 'timestamp': '2026-02-01T00:10:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn',
                           'content': [{'type': 'text', 'text': 'unrelated answer'}]}}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        texts = [row[0] for row in conn.execute('SELECT text FROM messages ORDER BY at')]
        conn.close()
        self.assertEqual(texts, ['FXATTR-ONE edits the project'],
                         'the unrelated second turn must never be attributed to this project')

        importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        texts = [row[0] for row in conn.execute('SELECT text FROM messages ORDER BY at')]
        conn.close()
        self.assertEqual(texts, ['FXATTR-ONE edits the project'],
                         'a rebuild must not resurrect the unrelated turn either')

    def test_f2_a_cut_short_partial_status_does_not_grant_an_unrelated_session(self):
        """A session outside any repository that never touches the project at all, whose first
        read is cut short (task A4's own 'partial' status), must not be treated as belonging
        here later just because 'partial' is in the same fallback-eligible set 'complete' is."""
        session_path = self.claude_home / 'projects/-fxattr/sy.jsonl'
        with open(session_path, 'w') as handle:
            for index in range(150):
                handle.write(json.dumps({
                    'type': 'user', 'uuid': f'u{index}', 'sessionId': 'sy',
                    'timestamp': f'2026-02-01T00:{index // 60:02d}:{index % 60:02d}Z', 'cwd': str(self.outside),
                    'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'message': {'role': 'user', 'content': f'FXATTR-UNRELATED-{index:03d}'}}) + '\n')
                handle.write(json.dumps({
                    'type': 'assistant', 'uuid': f'a{index}', 'sessionId': 'sy',
                    'timestamp': f'2026-02-01T00:{index // 60:02d}:{index % 60:02d}Z',
                    'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn',
                               'content': [{'type': 'text', 'text': 'ok'}]}}) + '\n')

        from memory import importer as importer_module
        real_import_entry = importer_module._import_entry

        def forced_expired_deadline(*args, **kwargs):
            kwargs['deadline'] = time.monotonic() - 1
            return real_import_entry(*args, **kwargs)

        importer_module._import_entry = forced_expired_deadline
        try:
            importer.import_project(self.repo, env=self.env, clients=['claude'])
        finally:
            importer_module._import_entry = real_import_entry
        catalog = store.open_catalog_db(self.env)
        try:
            row = catalog.execute(
                "SELECT status, own_belongs FROM files WHERE client='claude' AND session_id='sy'").fetchone()
        finally:
            catalog.close()
        self.assertEqual(row['status'], 'partial')
        self.assertNotEqual(row['own_belongs'], 1,
                            "a cut-short read of an unrelated session must never record own_belongs=1")

        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        count = conn.execute("SELECT count(*) FROM messages WHERE session_id='sy'").fetchone()[0]
        conn.close()
        self.assertEqual(count, 0, 'the unrelated session must never land in this project store')


class OwnBelongsBackfillForExistingCatalogRowsTests(unittest.TestCase):
    """Milestone review 2, finding 3 (review's own `rev/f6.py`): a catalog row written before
    `files.own_belongs` existed is migrated in with that column NULL. The unchanged-file skip
    check in `_import_entry_body` never rewrites a finished session's own row, so that NULL
    would stay forever -- and the e10 worktree fallback this whole column exists for would
    never fire for ANY session recorded before this fix landed, on any machine that already has
    a catalog, this one included. The backfill must use the row's own stored `working_dir`
    while the skip check is about to pass it by, with no file read at all."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.worktree = self.repo / '.claude' / 'worktrees' / 'w1'
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-q', str(self.worktree)], check=True)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fxbackfill').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))
        with open(self.claude_home / 'projects/-fxbackfill/swb.jsonl', 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'wb-1', 'sessionId': 'swb', 'timestamp': '2026-02-01T00:00:00Z',
                'cwd': str(self.worktree), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'WB-OLD-CATALOG decision'}}) + '\n')

    def test_an_unchanged_row_with_own_belongs_null_is_backfilled_and_then_protects_a_rebuild(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        catalog = store.open_catalog_db(self.env)
        try:
            catalog.execute("UPDATE files SET own_belongs=NULL WHERE session_id='swb'")
            catalog.commit()
            row = catalog.execute(
                "SELECT status, own_belongs FROM files WHERE session_id='swb'").fetchone()
        finally:
            catalog.close()
        self.assertEqual((row['status'], row['own_belongs']), ('complete', None),
                         'setup must reproduce a catalog row exactly as the old code before the column existed left it')

        # An ordinary import of the SAME, unchanged file: the skip check fires (same
        # inode/size), which is precisely the one chance this fix gives the backfill.
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        catalog = store.open_catalog_db(self.env)
        try:
            row = catalog.execute(
                "SELECT status, own_belongs FROM files WHERE session_id='swb'").fetchone()
        finally:
            catalog.close()
        self.assertEqual((row['status'], row['own_belongs']), ('complete', 1),
                         'the skip check must backfill own_belongs from the stored working_dir, with no file read')

        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'remove', '--force', str(self.worktree)], check=True)
        importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        count = conn.execute("SELECT count(*) FROM messages WHERE session_id='swb'").fetchone()[0]
        conn.close()
        self.assertEqual(count, 1, 'the backfilled own_belongs must protect this session from a rebuild '
                                   'after its worktree is removed, exactly like one recorded by the new code already does')


class RebuildDoesNotRestoreAMovedSessionTests(unittest.TestCase):
    """Milestone review 2, finding 4 (review's own `rev/f7.py`): `apply_preserved_store_only_
    records` used to restore a turn/compaction/checkpoint whenever the fresh pass simply did
    not reproduce its own identity -- which is also true of a session the fresh pass READ and
    correctly decided no longer belongs here (a subdirectory that became its own git
    repository). A rebuild must never resurrect that session's old turn into the project it
    just, correctly, decided the session left."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.sub = self.repo / 'sub'
        self.sub.mkdir()
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fxmoved').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))
        with open(self.claude_home / 'projects/-fxmoved/sm.jsonl', 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'm1', 'sessionId': 'sm', 'timestamp': '2026-02-01T00:00:00Z',
                'cwd': str(self.sub), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'MOVED-PROMPT'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'ma1', 'sessionId': 'sm', 'timestamp': '2026-02-01T00:00:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn',
                           'content': [{'type': 'text', 'text': 'MOVED-ANSWER private to sub'}]}}) + '\n')

    def test_a_session_whose_subdirectory_becomes_its_own_repo_is_not_restored_by_a_rebuild(self):
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        before_sessions = conn.execute('SELECT count(*) FROM sessions').fetchone()[0]
        before_answers = [r[0] for r in conn.execute('SELECT final_answer FROM turns')]
        conn.close()
        self.assertEqual(before_sessions, 1)
        self.assertEqual(before_answers, ['MOVED-ANSWER private to sub'])

        subprocess.run(['git', 'init', '-q', str(self.sub)], check=True)
        subprocess.run(['git', '-C', str(self.sub), '-c', 'user.email=a@b', '-c', 'user.name=x',
                        'commit', '-q', '--allow-empty', '-m', 'i'], check=True)
        importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        after_sessions = conn.execute('SELECT count(*) FROM sessions').fetchone()[0]
        after_answers = [r[0] for r in conn.execute('SELECT final_answer FROM turns')]
        after_messages = conn.execute('SELECT count(*) FROM messages').fetchone()[0]
        conn.close()
        self.assertEqual(after_sessions, 0, "the moved session's own row must not be restored either")
        self.assertEqual(after_answers, [],
                         'a rebuild must never resurrect the old turn of a session that genuinely moved to its own project')
        self.assertEqual(after_messages, 0)


class TouchOnlySessionSurvivesRebuildAfterItsFileIsGoneTests(unittest.TestCase):
    """Milestone review 3, finding 1 (review's own `rev/f9.py`): a regression in the fix just
    above. `own_belongs=0` alone is also the normal, PERMANENT reading for a session run from a
    parent or meta-repository that only ever belongs to a child project by touching one of its
    files (`belongs = bool(effective_own_belongs or turns)`) -- the round-2 fix treated that the same as
    a genuine move, so once such a session's own file was deleted a rebuild dropped its turn
    along with it. The two are told apart by `status`: a touch-only session reads
    `status='complete'` (via the touch) even with `own_belongs=0`; a session that genuinely
    moved reads `status='unrelated'` (own_belongs False AND no touch at all), exactly the case
    `RebuildDoesNotRestoreAMovedSessionTests` above covers. Only the latter may ever be dropped."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.parent = base / 'parent'
        self.parent.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.parent)], check=True)
        subprocess.run(['git', '-C', str(self.parent), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.child = self.parent / 'child'
        self.child.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.child)], check=True)
        subprocess.run(['git', '-C', str(self.child), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxtouchonly').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxtouchonly/smeta.jsonl'
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u1', 'sessionId': 'smeta', 'timestamp': '2026-02-01T00:00:00Z',
                'cwd': str(self.parent), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXTOUCH-PROMPT edit the child'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a1', 'sessionId': 'smeta', 'timestamp': '2026-02-01T00:00:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn', 'content': [
                    {'type': 'text', 'text': 'FXTOUCH-ANSWER edited child file'},
                    {'type': 'tool_use', 'id': 't1', 'name': 'Edit',
                     'input': {'file_path': str(self.child / 'f.txt'), 'old_string': 'a', 'new_string': 'b'}}]}}) + '\n')

    def _import(self, rebuild=False):
        return importer.import_project(self.child, env=self.env, clients=['claude'], rebuild=rebuild)

    def test_a_touch_only_sessions_turn_answer_survives_a_rebuild_after_its_file_is_gone(self):
        self._import()
        conn = store.open_project_db(self.child, self.env)
        before_answers = [r[0] for r in conn.execute('SELECT final_answer FROM turns')]
        conn.close()
        self.assertEqual(before_answers, ['FXTOUCH-ANSWER edited child file'])

        catalog = store.open_catalog_db(self.env)
        row = catalog.execute(
            "SELECT status, own_belongs FROM files WHERE session_id='smeta' AND project_root=?",
            (str(self.child),)).fetchone()
        catalog.close()
        self.assertEqual((row['status'], row['own_belongs']), ('complete', 0),
                         'a touch-only session reads own_belongs=0 but status=complete, never unrelated')

        self.session_path.unlink()  # the client deletes the session file (Claude: 30-day retention)
        self._import(rebuild=True)
        conn = store.open_project_db(self.child, self.env)
        after_answers = [r[0] for r in conn.execute('SELECT final_answer FROM turns')]
        conn.close()
        self.assertEqual(after_answers, ['FXTOUCH-ANSWER edited child file'],
                         "a touch-only session's own turn answer must survive a rebuild once its file is gone")


class TouchOnlySessionsReconciledMessageSurvivesRebuildAfterItsFileIsGoneTests(unittest.TestCase):
    """Milestone review 4, finding 1 (review's own `rev/f12.py`): a regression the touch-only fix
    above (milestone review 3, finding 1) still left standing. `apply_preserved_reconciliation`
    only ever UPDATEs a `messages` row the fresh pass (or the history-only path) already
    reproduced, by identity or by a still-resolving reference -- never INSERTs one for a message
    neither reproduces at all, which is exactly what happens to a touch-only session's own
    message once its file is gone (its history-only entries resolve to the OTHER project, never
    this one). The message row, its reference, its reconciliation and its search row must survive
    a rebuild exactly like its turn already does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.parent = base / 'parent'
        self.parent.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.parent)], check=True)
        subprocess.run(['git', '-C', str(self.parent), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.child = self.parent / 'child'
        self.child.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.child)], check=True)
        subprocess.run(['git', '-C', str(self.child), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxreconmeta').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxreconmeta/smeta2.jsonl'
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u1', 'sessionId': 'smeta2', 'timestamp': '2026-02-01T00:00:00Z',
                'cwd': str(self.parent), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXRECONMETA-DECISION keep X in the child'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a1', 'sessionId': 'smeta2', 'timestamp': '2026-02-01T00:00:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn', 'content': [
                    {'type': 'text', 'text': 'done'},
                    {'type': 'tool_use', 'id': 't1', 'name': 'Edit',
                     'input': {'file_path': str(self.child / 'f.txt'), 'old_string': 'a', 'new_string': 'b'}}]}}) + '\n')

    def _import(self, rebuild=False):
        return importer.import_project(self.child, env=self.env, clients=['claude'], rebuild=rebuild)

    def test_a_touch_only_sessions_reconciled_message_survives_a_rebuild_after_its_file_is_gone(self):
        self._import()
        conn = store.open_project_db(self.child, self.env)
        reference = conn.execute("SELECT reference FROM messages WHERE msg_id='u1'").fetchone()[0]
        self.assertIsNotNone(reference, 'the operator message must have a stable reference before reconciliation')
        conn.execute("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md' WHERE reference=?",
                    (reference,))
        conn.commit()
        conn.close()

        self.session_path.unlink()  # the client deletes the session file (Claude: 30-day retention)
        self._import(rebuild=True)
        conn = store.open_project_db(self.child, self.env)
        row = conn.execute(
            "SELECT text, state, reconciled_to FROM messages WHERE reference=?", (reference,)).fetchone()
        conn.close()
        self.assertIsNotNone(row, "the message row itself must survive the rebuild, not only its turn")
        self.assertIn('FXRECONMETA-DECISION', row['text'])
        self.assertEqual((row['state'], row['reconciled_to']), ('reconciled', 'docs/x.md'))
        hits = self._search('FXRECONMETA')
        self.assertGreater(hits, 0, 'the restored message must still be searchable')

    def _search(self, term):
        conn = store.open_project_db(self.child, self.env)
        try:
            return len(conn.execute('SELECT 1 FROM search WHERE search MATCH ?', (term,)).fetchall())
        finally:
            conn.close()


class RebuildTrustsTheFreshPassForASessionItJustReadTests(unittest.TestCase):
    """Milestone review 5, finding 1 (review's own `rev/f13.py`): the broad `messages` restore
    (milestone review 4, finding 1) applied to every session `_session_moved_away` did not
    exclude, including one whose file THIS rebuild's own fresh pass just read -- so a stale row
    an older reader wrote under a retired id scheme, or a record a reader fix now correctly
    excludes, never went away: a `--rebuild` kept restoring both forever, short of `recall
    forget`, contradicting its own contract ("drops and re-derives every record") and the same
    rule `turns`/`compactions`/`checkpoints` have honoured since round 2. `_import_entry_body`
    forces `previous = None` during a rebuild (`rebuild=True` always re-reads the whole file,
    never the unchanged-inode/size skip), so a session whose file still exists is always "read"
    by that round's own fresh pass, and the preserved row must never compete with it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxstale').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxstale/s1.jsonl'
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u1', 'sessionId': 's1', 'timestamp': '2026-02-01T00:00:00Z',
                'cwd': str(self.repo), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXSTALE-TYPED with history'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a1', 'sessionId': 's1', 'timestamp': '2026-02-01T00:00:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn',
                           'content': [{'type': 'text', 'text': 'ok'}]}}) + '\n')
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u2', 'sessionId': 's1', 'timestamp': '2026-02-01T00:01:00Z',
                'cwd': str(self.repo), 'entrypoint': 'sdk-cli', 'promptSource': 'sdk',  # real shape: no 'origin' key at all
                'message': {'role': 'user', 'content': 'FXSTALE-HEADLESS no history'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a2', 'sessionId': 's1', 'timestamp': '2026-02-01T00:01:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn',
                           'content': [{'type': 'text', 'text': 'ok2'}]}}) + '\n')
        with open(self.claude_home / 'history.jsonl', 'w') as handle:
            handle.write(json.dumps(
                {'display': 'FXSTALE-TYPED with history', 'timestamp': 1769904000000,
                 'sessionId': 's1', 'project': str(self.repo)}) + '\n')

    def _import(self, rebuild=False):
        return importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=rebuild)

    def test_a_rebuild_drops_a_stale_id_duplicate_and_a_wrongly_extracted_row_for_a_session_it_just_read(self):
        self._import()
        conn = store.open_project_db(self.repo, self.env)
        before = {r[0] for r in conn.execute('SELECT msg_id FROM messages')}
        conn.close()
        self.assertEqual(before, {'u1', 'u2'})

        # Simulate an older reader's own shape, written before a later fix: (a) a retired
        # message-id scheme for the SAME two records; (b) a record the current reader correctly
        # no longer extracts as a message at all. The session file itself is untouched and still
        # exists throughout.
        conn = store.open_project_db(self.repo, self.env)
        conn.execute("UPDATE messages SET msg_id='old-'||msg_id")
        conn.execute("UPDATE search SET locator=replace(locator, ':msg:', ':msg:old-') WHERE locator LIKE '%:msg:%'")
        conn.execute(
            "INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, origin_rule, "
            "reference, state, reconciled_to, incomplete) VALUES('claude','s1','bogus-1',NULL,"
            "1769904030,'NOT-A-MESSAGE','unknown','x',NULL,NULL,NULL,0)")
        conn.execute(
            "INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) "
            "VALUES('NOT-A-MESSAGE','claude:s1:msg:bogus-1','claude','s1',1769904030,'unknown',0,NULL)")
        conn.commit()
        conn.close()

        for attempt in range(3):
            self._import(rebuild=True)
            conn = store.open_project_db(self.repo, self.env)
            ids = {r[0] for r in conn.execute('SELECT msg_id FROM messages')}
            search_count = conn.execute("SELECT count(*) FROM search WHERE locator LIKE '%:msg:%'").fetchone()[0]
            conn.close()
            self.assertEqual(ids, {'u1', 'u2'},
                             f"rebuild {attempt + 1}: a session the fresh pass just read must be trusted "
                             "completely, dropping a stale id-scheme duplicate and a wrongly-extracted row, "
                             "not keep restoring them forever")
            self.assertEqual(search_count, 2, f"rebuild {attempt + 1}: the search table must match")


class RebuildDoesNotDropAMissingSegmentOfAMultiFileSessionTests(unittest.TestCase):
    """Milestone review 6, finding 1 (review's own `rev/f14.py`): a regression in the round-5
    fix above. A Codex session can span several rollout files under one session id (a resumed
    thread, chained by the client's own `history_base`). The round-5 gate decided "read this
    rebuild" per SESSION, trusting the fresh pass completely the moment ANY one segment's file
    was found -- so when one segment's file went missing while the other was still read, the
    gone segment's own question and answer were dropped, the same A3 loss round 5 was fixed
    against. The gate must require EVERY known file of the session to have been read before
    trusting the fresh pass completely; otherwise the preserved snapshot restores only the
    segment the fresh pass could no longer reach, while the segment still read keeps getting
    re-derived fresh every time, same as a single-file session always has."""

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
        root_id, segment_id = '01afxsegrebuild000000000000000000a', '01afxsegrebuild0000000000000001b'
        cwd = str(self.repo)
        first = [
            {'type': 'session_meta', 'timestamp': '2026-01-01T00:00:00Z', 'payload': {
                'id': root_id, 'session_id': root_id, 'cwd': cwd,
                'source': 'cli', 'originator': 'codex_cli_rs'}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'seg1-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FXSEG-ONE question'}]}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:02Z', 'payload': {
                'type': 'message', 'id': 'seg1-answer-1', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': 'FXSEG-ONE-ANSWER only copy'}]}},
        ]
        second = [
            {'type': 'session_meta', 'timestamp': '2026-01-02T00:00:00Z', 'payload': {
                'id': root_id, 'session_id': root_id, 'cwd': cwd,
                'source': 'cli', 'originator': 'codex_cli_rs',
                'history_base': {'thread_id': root_id, 'end_ordinal_exclusive': 3, 'end_byte_offset': 999}}},
            {'type': 'response_item', 'timestamp': '2026-01-02T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'seg2-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FXSEG-TWO question'}]}},
            {'type': 'response_item', 'timestamp': '2026-01-02T00:00:02Z', 'payload': {
                'type': 'message', 'id': 'seg2-answer-1', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': 'FXSEG-TWO-ANSWER'}]}},
        ]
        self.segment_one_path = self.day_dir / f'rollout-2026-01-01T00-00-00-{root_id}.jsonl'
        self.segment_one_path.write_text('\n'.join(json.dumps(r) for r in first) + '\n')
        segment_two_path = self.day_dir / f'rollout-2026-01-02T00-00-00-{root_id}_{segment_id}.jsonl'
        segment_two_path.write_text('\n'.join(json.dumps(r) for r in second) + '\n')

    def _import(self, rebuild=False):
        return importer.import_project(self.repo, env=self.env, clients=['codex'], rebuild=rebuild)

    def test_a_rebuild_keeps_a_missing_segments_question_and_answer_while_the_other_segment_stays_fresh(self):
        self._import()
        conn = store.open_project_db(self.repo, self.env)
        before_msgs = [r[0] for r in conn.execute('SELECT text FROM messages ORDER BY at')]
        before_answers = [r[0] for r in conn.execute('SELECT final_answer FROM turns ORDER BY started_at')]
        conn.close()
        self.assertEqual(before_msgs, ['FXSEG-ONE question', 'FXSEG-TWO question'])
        self.assertEqual(before_answers, ['FXSEG-ONE-ANSWER only copy', 'FXSEG-TWO-ANSWER'])

        self.segment_one_path.unlink()  # the client archives/deletes only the first segment's own file
        self._import(rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        after_msgs = [r[0] for r in conn.execute('SELECT text FROM messages ORDER BY at')]
        after_answers = [r[0] for r in conn.execute('SELECT final_answer FROM turns ORDER BY started_at')]
        conn.close()
        self.assertEqual(after_msgs, ['FXSEG-ONE question', 'FXSEG-TWO question'],
                         "a rebuild must keep the missing segment's own question even though the other "
                         "segment's file still exists and is still read")
        self.assertEqual(after_answers, ['FXSEG-ONE-ANSWER only copy', 'FXSEG-TWO-ANSWER'],
                         "a rebuild must keep the missing segment's own answer even though the other "
                         "segment's file still exists and is still read")


class RebuildDropsStaleRowsOfASessionCodexLaterCompressedTests(unittest.TestCase):
    """Milestone review 7, finding 1 (review's own `rev/f15.py compressed`): Codex compresses a
    rollout in place, renaming `X.jsonl` to `X.jsonl.zst` -- the same session, read normally by
    `codex_reader.py`'s own `.zst` branch. The catalog keys a row by its own exact path string,
    though, so the old `X.jsonl` row is never found again once the file answers only to the new
    name, and nothing besides `recall forget` ever deletes a catalog row for a vanished path.
    Without `store.retire_compressed_predecessor`, `_session_fully_read_this_rebuild` would count
    that frozen old row as a known file never read this round, forever, reopening the stale-row
    problem (review round 6, finding 1) for every session Codex ever compresses."""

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
        session_id = '01afxcompressrebuild00000000000000a'
        cwd = str(self.repo)
        records = [
            {'type': 'session_meta', 'timestamp': '2026-01-01T00:00:00Z', 'payload': {
                'id': session_id, 'session_id': session_id, 'cwd': cwd,
                'source': 'cli', 'originator': 'codex_cli_rs'}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'seg1-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FXCOMPRESS question'}]}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:02Z', 'payload': {
                'type': 'message', 'id': 'seg1-answer-1', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': 'FXCOMPRESS-ANSWER'}]}},
        ]
        self.raw_path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        self.raw_path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')

    def _import(self, rebuild=False):
        return importer.import_project(self.repo, env=self.env, clients=['codex'], rebuild=rebuild)

    def test_a_rebuild_drops_a_stale_duplicate_once_the_rollout_is_compressed(self):
        self._import()
        conn = store.open_project_db(self.repo, self.env)
        # Simulate an older reader's own shape, written before a later fix: a retired message-id
        # scheme for the same record. The session file itself is untouched so far.
        conn.execute("UPDATE messages SET msg_id='old-'||msg_id WHERE text='FXCOMPRESS question'")
        conn.commit()
        conn.close()

        subprocess.run(['zstd', '-q', '--rm', str(self.raw_path)], check=True)
        for attempt in range(2):
            self._import(rebuild=True)
            conn = store.open_project_db(self.repo, self.env)
            ids = {r[0] for r in conn.execute('SELECT msg_id FROM messages')}
            conn.close()
            self.assertEqual(ids, {'seg1-msg-1'},
                             f"rebuild {attempt + 1}: a compressed rollout's own session must still be "
                             "trusted completely once its .zst file is read, dropping the stale id-scheme "
                             "duplicate the old, uncompressed catalog row used to keep restoring forever")


class RebuildKeepsAWorktreeSessionOnceItsRolloutIsLaterCompressedTests(unittest.TestCase):
    """Milestone review 8, finding 1 (review's own `rev/f16.py`): a Codex session run in a linked
    worktree is removed (task A3/e10 -- the live resolution can no longer decide at all, so the
    e10 fallback trusts the catalog's own earlier, confident `own_belongs=1` finding instead), and
    only LATER is its rollout compressed (`X.jsonl` -> `X.jsonl.zst`), the ordinary order since a
    worktree is usually short-lived and a rollout is compressed long afterwards. Before this fix,
    `store.retire_compressed_predecessor` threw away the predecessor's `own_belongs=1` with a plain
    `DELETE`, the only recorded evidence of the e10 fallback this exact file ever had, since by the
    time the `.zst` successor is first read its own live resolution can no longer decide either
    (the worktree is still gone) -- so the fallback found nothing to trust, and a `--rebuild`
    dropped the session outright, exactly the review-6 stale/dropped-session defect review 7 had
    already fixed for every other compressed session."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.worktree = self.repo / '.claude' / 'worktrees' / 'w1'
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-q', str(self.worktree)], check=True)
        self.codex_home = base / 'codex-home'
        self.day_dir = self.codex_home / 'sessions/2026/01/01'
        self.day_dir.mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CODEX_HOME=str(self.codex_home),
                        CLAUDE_CONFIG_DIR=str(base / 'claude-home-unused'),
                        MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        session_id = '01afxworktreezst0000000000000000000a'
        records = [
            {'type': 'session_meta', 'timestamp': '2026-01-01T00:00:00Z', 'payload': {
                'id': session_id, 'session_id': session_id, 'cwd': str(self.worktree),
                'source': 'cli', 'originator': 'codex_cli_rs'}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:01Z', 'payload': {
                'type': 'message', 'id': 'wt-msg-1', 'role': 'user',
                'content': [{'type': 'input_text', 'text': 'FXWTZST question'}]}},
            {'type': 'response_item', 'timestamp': '2026-01-01T00:00:02Z', 'payload': {
                'type': 'message', 'id': 'wt-answer-1', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': 'FXWTZST-ANSWER only copy'}]}},
        ]
        self.raw_path = self.day_dir / f'rollout-2026-01-01T00-00-00-{session_id}.jsonl'
        self.raw_path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
        self.session_id = session_id

    def _import(self, rebuild=False):
        return importer.import_project(self.repo, env=self.env, clients=['codex'], rebuild=rebuild)

    def _message_ids(self):
        conn = store.open_project_db(self.repo, self.env)
        ids = {r[0] for r in conn.execute(
            'SELECT msg_id FROM messages WHERE session_id=?', (self.session_id,))}
        conn.close()
        return ids

    def test_a_rebuild_keeps_the_session_once_its_worktree_is_gone_and_its_rollout_compressed(self):
        self._import()
        self.assertEqual(self._message_ids(), {'wt-msg-1'},
                         'the session must be stored while the worktree still exists')

        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'remove', '--force', str(self.worktree)],
                       check=True)
        subprocess.run(['zstd', '-q', '--rm', str(self.raw_path)], check=True)
        for attempt in range(2):
            self._import(rebuild=True)
            self.assertEqual(self._message_ids(), {'wt-msg-1'},
                             f"rebuild {attempt + 1}: the predecessor's own_belongs=1 must be carried "
                             "into the compressed successor's row before the predecessor is retired, "
                             "so the e10 fallback still finds it and the session is not dropped")

    def test_both_files_present_at_once_does_not_drop_the_session_either(self):
        self._import()
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'remove', '--force', str(self.worktree)],
                       check=True)
        subprocess.run(['zstd', '-q', '-k', str(self.raw_path)], check=True)
        for attempt in range(2):
            self._import(rebuild=True)
            self.assertEqual(self._message_ids(), {'wt-msg-1'},
                             f"rebuild {attempt + 1}: the same carryover must hold even while the "
                             "plain rollout is still present alongside its .zst successor")


class StableReferenceAcrossRebuildTests(unittest.TestCase):
    """Task A3 (review e8, e9): the stable-reference promise ("docs/memory.md": an operator
    message's reference "survives ... a `--rebuild` of the store") must hold even when the
    message's own identity triple, or the fresh pass's own match status, changes shape across
    the rebuild."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fxref').mkdir(parents=True)
        self.kit_home = self.base / 'kit'
        self.kit_home.mkdir()
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'),
                        MRCALL_KIT_HOME=str(self.kit_home))
        # `paths.kit_home()`/`is_active()`/`_activation_time()` always read the real `os.environ`
        # (see StartupAndAfterCompactionSliceTests.setUp), never the `env` dict a caller passes
        # to `importer.import_project` -- unlike every other client-home path this class's own
        # `self.env` isolates. Both tests below call the importer in-process (never through a
        # subprocess, which would get its own replaced environment for free), so the real
        # process environment needs the same isolation here too.
        self._previous_kit_home = os.environ.get('MRCALL_KIT_HOME')
        os.environ['MRCALL_KIT_HOME'] = str(self.kit_home)
        self.addCleanup(self._restore_kit_home)
        # Epoch 0, not a 2020 ISO timestamp: both fixtures below use tiny epoch-second
        # timestamps (1000/1100, or early-2026 dates well before any real "now"), and rule 5
        # ("session started after activation") needs them seen as AFTER activation.
        (self.kit_home / 'memory.on').write_text('0\n')

    def _restore_kit_home(self):
        if self._previous_kit_home is None:
            os.environ.pop('MRCALL_KIT_HOME', None)
        else:
            os.environ['MRCALL_KIT_HOME'] = self._previous_kit_home

    def test_a_reconciled_messages_reference_survives_its_session_files_deletion(self):
        """e8: once reconciled, a message whose session file later disappears must come back
        from a rebuild still reconciled, under its own stable reference -- recovered through
        the history-only path under a brand-new msg_id, never the original one."""
        cwd = str(self.repo)
        session_path = self.claude_home / 'projects/-fxref/sref.jsonl'
        with open(session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u1', 'sessionId': 'sref', 'timestamp': '2026-01-01T00:00:00Z',
                'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXREF-REBUILD decide X'}}) + '\n')
        with open(self.claude_home / 'history.jsonl', 'w') as handle:
            handle.write(json.dumps(
                {'display': 'FXREF-REBUILD decide X', 'timestamp': 1767225600000,
                 'sessionId': 'sref', 'project': str(self.repo)}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.repo, self.env)
        reference = conn.execute("SELECT reference FROM messages WHERE msg_id='u1'").fetchone()[0]
        conn.execute("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md' WHERE reference=?",
                    (reference,))
        conn.commit()
        conn.close()

        session_path.unlink()  # the client deletes the session file (Claude: 30-day retention)
        importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute(
            "SELECT msg_id, state, reconciled_to FROM messages WHERE reference=?", (reference,)).fetchone()
        conn.close()
        self.assertIsNotNone(row, 'the reference must still resolve to a row after the rebuild')
        self.assertNotEqual(row['msg_id'], 'u1', 'the history-only path recreates it under a new msg_id')
        self.assertEqual((row['state'], row['reconciled_to']), ('reconciled', 'docs/x.md'))

    def test_a_messages_reference_is_unaffected_by_a_later_prompt_history_rotation(self):
        """e9: an OpenCode message classified `operator` by a prompt-history match must keep
        the SAME reference after a rebuild in which that history entry has since rotated out of
        the client's own fixed 50-entry window, even though the fresh pass is still `operator`
        (now via the no-complete-history fallback rule, not a match)."""
        from memory import opencode as opencode_reader
        import sqlite3
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'test_opencode_schema', str(ROOT / 'tests/test_memory_opencode_reader.py'))
        schema_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(schema_module)
        data_dir = self.base / 'xdg-data' / 'opencode'
        data_dir.mkdir(parents=True)
        state_dir = self.base / 'xdg-state' / 'opencode'
        state_dir.mkdir(parents=True)
        self.env['XDG_DATA_HOME'] = str(self.base / 'xdg-data')
        self.env['XDG_STATE_HOME'] = str(self.base / 'xdg-state')
        conn = sqlite3.connect(str(data_dir / 'opencode.db'))
        conn.executescript(schema_module.SCHEMA)
        conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    ('tui1', 'p', None, str(self.repo), 't', '2.0.32', 'build', None, 1000, 2000, 1500))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m1', 'tui1', 'user', 0, 1000, json.dumps({'text': 'FXROTATE-KEEP important text'})))
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                    ('m2', 'tui1', 'assistant', 1, 1100, json.dumps({'content': [{'type': 'text', 'text': 'ok'}]})))
        conn.commit()
        conn.close()
        (state_dir / 'prompt-history.jsonl').write_text(json.dumps({'text': 'FXROTATE-KEEP important text'}) + '\n')

        importer.import_project(self.repo, env=self.env, clients=['opencode'])
        conn = store.open_project_db(self.repo, self.env)
        before = conn.execute(
            "SELECT origin, reference FROM messages WHERE msg_id='m1'").fetchone()
        conn.close()
        self.assertEqual(before['origin'], 'operator')
        self.assertIsNotNone(before['reference'])

        with open(state_dir / 'prompt-history.jsonl', 'w') as handle:
            for index in range(50):
                handle.write(json.dumps({'text': f'FXROTATE-UNRELATED-{index:02d}'}) + '\n')
        importer.import_project(self.repo, env=self.env, clients=['opencode'], rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        after = conn.execute(
            "SELECT origin, reference FROM messages WHERE msg_id='m1'").fetchone()
        conn.close()
        self.assertEqual(after['origin'], 'operator', 'rule 5 still grants operator with no match')
        self.assertEqual(after['reference'], before['reference'],
                         'the reference must survive a rebuild even though the match status flipped')


class ParentRepositoryIncompleteReadIsNotPermanentlyUnrelatedTests(unittest.TestCase):
    """Task A4 (review): `importer.py`'s own status-precedence bug put `unrelated` ahead of
    `partial`, so a session started in a parent (meta-)repository whose first read is cut by a
    time budget before it ever finds a turn that touches a child project was marked `unrelated`
    -- and, once the file stops growing, permanently skipped by the unchanged-inode/size
    shortcut, even though that same shortcut already treats 'partial' as "resume me"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.parent = base / 'parent'
        self.parent.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.parent)], check=True)
        subprocess.run(['git', '-C', str(self.parent), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.child = self.parent / 'child'
        self.child.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.child)], check=True)
        subprocess.run(['git', '-C', str(self.child), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = base / 'claude-home'
        (self.claude_home / 'projects/-fxparent').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxparent/sparent.jsonl'
        # `session_scan.scan_claude_session` only ever checks its own deadline every 200 lines
        # (`index % 200 == 0`), never on the first few lines of a small file -- so, exactly like
        # `HookBudgetOnALargeFirstReadTests` above, the fixture needs real padding past that mark
        # before the turn that actually touches `self.child`, or an already-expired deadline
        # would never have a chance to cut the read short at all.
        with open(self.session_path, 'w') as handle:
            for i in range(150):
                handle.write(json.dumps({
                    'type': 'user', 'uuid': f'p-u{i}', 'sessionId': 'sparent',
                    'timestamp': f'2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z', 'cwd': str(self.parent),
                    'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'message': {'role': 'user', 'content': f'FXPARENT-FILLER-{i:03d}'}}) + '\n')
                handle.write(json.dumps({
                    'type': 'assistant', 'uuid': f'p-a{i}', 'sessionId': 'sparent',
                    'timestamp': f'2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z',
                    'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn',
                               'content': [{'type': 'text', 'text': 'ok'}]}}) + '\n')
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'p1', 'sessionId': 'sparent', 'timestamp': '2026-01-01T01:00:00Z',
                'cwd': str(self.parent), 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'started in the parent'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'p2', 'sessionId': 'sparent', 'timestamp': '2026-01-01T01:00:05Z',
                'message': {'role': 'assistant', 'model': 'm', 'stop_reason': 'end_turn', 'content': [
                    {'type': 'text', 'text': 'editing a child file'},
                    {'type': 'tool_use', 'id': 't1', 'name': 'Edit',
                     'input': {'file_path': str(self.child / 'f.txt'), 'old_string': 'a', 'new_string': 'b'}}]}}) + '\n')

    def test_an_incomplete_first_read_that_misses_the_touching_turn_is_resumed_not_unrelated(self):
        # Force the READER's own deadline to one already in the past, the same technique
        # `HookBudgetOnALargeFirstReadTests` uses, so `import_project`'s own outer budget (left
        # `None`/untimed here) never short-circuits before `_import_entry` is even called: this
        # call genuinely reaches the reader, which then stops at the first 200-line checkpoint,
        # well before the padding ends and the turn touching `self.child` is ever read. `belongs`
        # is therefore False and `result.incomplete` is True in the SAME call -- exactly the
        # precedence case importer.py:464 used to get backwards.
        from memory import importer as importer_module
        real_import_entry = importer_module._import_entry

        def forced_expired_deadline(*args, **kwargs):
            kwargs['deadline'] = time.monotonic() - 1
            return real_import_entry(*args, **kwargs)

        importer_module._import_entry = forced_expired_deadline
        try:
            importer.import_project(self.child, env=self.env, clients=['claude'])
        finally:
            importer_module._import_entry = real_import_entry
        conn = store.open_project_db(self.child, self.env)
        try:
            count_first = conn.execute("SELECT count(*) FROM messages WHERE session_id='sparent'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count_first, 0, 'the forced-short first read must not have reached the touching turn')
        catalog = store.open_catalog_db(self.env)
        try:
            row = catalog.execute(
                "SELECT status FROM files WHERE client='claude' AND path=? AND project_root=?",
                (str(self.session_path), str(self.child))).fetchone()
        finally:
            catalog.close()
        self.assertIsNotNone(row, 'an incomplete read must still leave its own catalog row behind')
        self.assertEqual(row['status'], 'partial',
                         "an incomplete read that has not yet found a touching turn must stay "
                         "'partial', never 'unrelated', or the next import skips it for good")

        # A full, untimed import must still find the turn and record the message under the
        # child project, regardless of what the forced-short call above left behind -- the whole
        # point of 'partial' over 'unrelated' is that the unchanged-inode/size shortcut resumes
        # it instead of skipping it for good.
        importer.import_project(self.child, env=self.env, clients=['claude'])
        conn = store.open_project_db(self.child, self.env)
        try:
            count = conn.execute("SELECT count(*) FROM messages WHERE session_id='sparent'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1, "the parent-started session's own message must reach the child project")


class StoreOnlyRecordsSurviveRebuildTests(unittest.TestCase):
    """Milestone review finding 3: `docs/memory.md` claims a rebuild never discards what no
    client file can reproduce; before this fix that was false for everything a rebuild's own
    `DROP TABLE` touches besides `messages` -- a turn's own final answer, files and commands, a
    compaction's own sizes, a checkpoint's own hand-off text, and, worse, an after-compaction
    delivery, which the importer never writes in the first place (only `session_recall.py`'s own
    hook entries do), so EVERY rebuild emptied it regardless of whether the session file existed
    at all. `store.apply_preserved_store_only_records` restores each, verbatim, whenever the
    fresh pass could not reproduce it (review's own `rev/f5.py`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.claude_home = self.base / 'claude-home'
        (self.claude_home / 'projects/-fxstoreonly').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.base / 'home'), CLAUDE_CONFIG_DIR=str(self.claude_home),
                        CODEX_HOME=str(self.base / 'codex-home-unused'), MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'))
        self.session_path = self.claude_home / 'projects/-fxstoreonly/sgone.jsonl'
        cwd = str(self.repo)
        checkpoint_body = (
            'FXGONE-ANSWER before the block.\n\n===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: fixture goal\n- Constraints: fixture constraint\n- Decided: fixture decision\n'
            '- Rejected: fixture rejection\n- State: fixture state\n- Next: fixture next\n'
            '- Ask: fixture ask\n===MRCALL-CHECKPOINT-END===\n\nFXGONE continuing after.'
        )
        with open(self.session_path, 'w') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u1', 'sessionId': 'sgone', 'timestamp': '2026-01-01T00:00:00Z',
                'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'FXGONE-FILE decide X'}}) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a1', 'sessionId': 'sgone', 'timestamp': '2026-01-01T00:00:05Z',
                'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn', 'content': [
                    {'type': 'text', 'text': checkpoint_body},
                    {'type': 'tool_use', 'id': 't1', 'name': 'Edit',
                     'input': {'file_path': str(self.repo / 'f'), 'old_string': 'a', 'new_string': 'b'}}],
                           'usage': {'input_tokens': 10, 'cache_creation_input_tokens': 0,
                                     'cache_read_input_tokens': 0, 'output_tokens': 5}}}) + '\n')
            handle.write(json.dumps({
                'type': 'system', 'subtype': 'compact_boundary', 'sessionId': 'sgone',
                'timestamp': '2026-01-01T00:01:00Z',
                'compactMetadata': {'trigger': 'auto', 'preTokens': 1000, 'postTokens': 200}}) + '\n')

    def _import(self, rebuild=False):
        return importer.import_project(self.repo, env=self.env, clients=['claude'], rebuild=rebuild)

    def test_a_turns_final_answer_files_and_commands_survive(self):
        self._import()
        self.session_path.unlink()
        self._import(rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute(
            "SELECT final_answer, files_json, commands_json FROM turns WHERE session_id='sgone'").fetchone()
        conn.close()
        self.assertIsNotNone(row, "the turn itself must survive the rebuild")
        self.assertIn('FXGONE-ANSWER', row['final_answer'])
        self.assertIn(str(self.repo / 'f'), row['files_json'])
        hits = self._search('FXGONE')
        self.assertGreater(hits, 0, 'the restored final answer must still be searchable')

    def test_a_compactions_own_sizes_survive(self):
        self._import()
        self.session_path.unlink()
        self._import(rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute(
            "SELECT pre_tokens, post_tokens, trigger_kind FROM compactions WHERE session_id='sgone'").fetchone()
        conn.close()
        self.assertIsNotNone(row, "the compaction itself must survive the rebuild")
        self.assertEqual((row['pre_tokens'], row['post_tokens'], row['trigger_kind']), (1000, 200, 'auto'))

    def test_a_checkpoints_own_hand_off_text_survives(self):
        self._import()
        conn = store.open_project_db(self.repo, self.env)
        before = conn.execute(
            "SELECT text, context_tokens FROM checkpoints WHERE session_id='sgone'").fetchone()
        conn.close()
        self.assertIsNotNone(before, "the checkpoint must be recorded by the first import")
        self.session_path.unlink()
        self._import(rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        after = conn.execute(
            "SELECT text, context_tokens FROM checkpoints WHERE session_id='sgone'").fetchone()
        conn.close()
        self.assertIsNotNone(after, "the checkpoint must survive the rebuild")
        self.assertEqual(dict(after), dict(before))

    def test_an_after_compaction_delivery_survives_even_though_the_importer_never_writes_it(self):
        self._import()
        conn = store.open_project_db(self.repo, self.env)
        store.insert_after_compaction_delivery(conn, 'claude', 'sgone', 12345.0, 512, compaction_at=60.0)
        conn.commit()
        conn.close()
        self.session_path.unlink()
        self._import(rebuild=True)
        conn = store.open_project_db(self.repo, self.env)
        row = conn.execute(
            "SELECT bytes, compaction_at FROM after_compaction_deliveries WHERE session_id='sgone'").fetchone()
        conn.close()
        self.assertIsNotNone(row, "the delivery record must survive the rebuild")
        self.assertEqual((row['bytes'], row['compaction_at']), (512, 60.0))

    def _search(self, term):
        conn = store.open_project_db(self.repo, self.env)
        try:
            return len(conn.execute('SELECT 1 FROM search WHERE search MATCH ?', (term,)).fetchall())
        finally:
            conn.close()


class StartupHealthTests(unittest.TestCase):
    """`memory.slices`' own health advisory for doc-check's startup orientation (health
    advisory task, 2026-12-09): recent hook failures, lost-recording findings, and a client's
    own registration gone missing after the kit's own activation. Every condition is silent by
    default; each test below turns exactly one on and checks the others stay quiet."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        self.store_root = self.base / 'memory-store'
        self.env = dict(os.environ, HOME=str(self.base / 'fake-home'), MRCALL_KIT_MEMORY_HOME=str(self.store_root),
                        CODEX_HOME=str(self.base / 'codex-home-unused'))
        # `register.state()` always reads the real os.environ, never an `env=` dict passed
        # around in-process (same reason every other register-focused test in this file
        # restores it): isolate every variable it consults so this class never reads this
        # machine's own real client configuration.
        self._previous_env = {name: os.environ.get(name) for name in ('HOME', 'MRCALL_KIT_HOME', 'CODEX_HOME')}
        self.kit_home = self.base / 'kit'
        self.kit_home.mkdir()
        self.fake_home = self.base / 'fake-home'
        self.fake_home.mkdir()
        self.fake_codex_home = self.base / 'fake-codex-home'
        self.fake_codex_home.mkdir()
        os.environ['HOME'] = str(self.fake_home)
        os.environ['MRCALL_KIT_HOME'] = str(self.kit_home)
        os.environ['CODEX_HOME'] = str(self.fake_codex_home)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for name, value in self._previous_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def write_hook_log(self, lines):
        self.store_root.mkdir(parents=True, exist_ok=True)
        text = ''.join(line + '\n' for line in lines)
        (self.store_root / 'hook.log').write_text(text, encoding='utf-8')

    def mark_installed(self, *clients):
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        if 'opencode' in clients:
            adapter = self.kit_home / 'memory-opencode' / 'memory.ts'
            adapter.parent.mkdir(parents=True, exist_ok=True)
            adapter.write_text('// fixture adapter\n', encoding='utf-8')

    # --- recent_hook_failures --------------------------------------------------------------

    def test_no_hook_log_is_silent_and_creates_nothing(self):
        self.assertEqual(slices.recent_hook_failures(self.env), 0)
        self.assertFalse(self.store_root.exists())

    def test_a_fresh_failure_counts_an_old_one_does_not(self):
        now = time.time()
        old = datetime.datetime.fromtimestamp(now - 48 * 3600, tz=datetime.timezone.utc).isoformat(timespec='seconds')
        fresh = datetime.datetime.fromtimestamp(now - 60, tz=datetime.timezone.utc).isoformat(timespec='seconds')
        self.write_hook_log([f'{old} claude Stop old-failure', f'{fresh} codex Stop fresh-failure'])
        self.assertEqual(slices.recent_hook_failures(self.env, now=now), 1)

    def test_a_pre_existing_line_with_no_timestamp_is_never_counted_but_stays_readable(self):
        self.write_hook_log(['claude Stop legacy-failure-with-no-timestamp'])
        self.assertEqual(slices.recent_hook_failures(self.env), 0)
        self.assertIn('legacy-failure-with-no-timestamp',
                     (self.store_root / 'hook.log').read_text(encoding='utf-8'))

    def test_startup_health_names_recall_status_for_a_recent_failure(self):
        now = time.time()
        fresh = datetime.datetime.fromtimestamp(now - 60, tz=datetime.timezone.utc).isoformat(timespec='seconds')
        self.write_hook_log([f'{fresh} claude Stop fresh-failure'])
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('recall status', warnings[0])
        self.assertIn('1 hook failure', warnings[0])

    def test_an_unreadable_hook_log_raises_not_a_silent_zero(self):
        """Milestone review 1 (2026-12-09), finding 4: only `FileNotFoundError` may answer `0`;
        any other read failure (here, mode 000 -- unreadable even by its own owner) must
        propagate, never be swallowed as if nothing had failed."""
        self.write_hook_log(['placeholder'])
        log_path = self.store_root / 'hook.log'
        log_path.chmod(0o000)
        self.addCleanup(log_path.chmod, 0o600)
        with self.assertRaises(OSError):
            slices.recent_hook_failures(self.env)

    def test_an_unreadable_hook_log_becomes_one_advisory_line(self):
        self.write_hook_log(['placeholder'])
        log_path = self.store_root / 'hook.log'
        log_path.chmod(0o000)
        self.addCleanup(log_path.chmod, 0o600)
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('recall status', warnings[0])

    def test_a_failing_condition_never_discards_a_warning_another_condition_already_found(self):
        """Non-blocking note of milestone review 1 (2026-12-09): a shared catch-all used to drop
        every already-collected warning the moment any ONE condition raised. Here the hook-log
        check is broken (unreadable) while a real finding is also present; both must be
        reported, not just the one that happened to raise."""
        self.write_hook_log(['placeholder'])
        log_path = self.store_root / 'hook.log'
        log_path.chmod(0o000)
        self.addCleanup(log_path.chmod, 0o600)
        self._seed_finding('unfamiliar-record-type', 'type made-up-fixture-kind', age_seconds=60)
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 2, warnings)
        self.assertTrue(any('could not be fully read' in w for w in warnings), warnings)
        self.assertTrue(any('recall status' in w for w in warnings), warnings)

    # --- findings ----------------------------------------------------------------------------

    def test_no_catalog_is_silent_and_creates_nothing(self):
        self.assertEqual(slices._recent_lost_findings(self.env), 0)
        self.assertFalse(Path(paths.catalog_db_path(self.env, ensure=False)).exists())

    def _seed_finding(self, kind, detail, age_seconds, path='/fx/session.jsonl', client='claude'):
        catalog = store.open_catalog_db(self.env)
        try:
            store.record_finding(catalog, client, path, kind, detail, time.time() - age_seconds)
            catalog.commit()
        finally:
            catalog.close()

    def test_a_recent_unfamiliar_record_type_counts(self):
        self._seed_finding('unfamiliar-record-type', 'type made-up-fixture-kind', age_seconds=60)
        self.assertEqual(slices._recent_lost_findings(self.env), 1)

    def test_an_old_unfamiliar_record_type_outside_the_window_does_not_count(self):
        self._seed_finding('unfamiliar-record-type', 'type made-up-fixture-kind',
                           age_seconds=slices.FINDING_RECENT_SECONDS + 3600)
        self.assertEqual(slices._recent_lost_findings(self.env), 0)

    def test_vanished_before_read_is_benign_and_never_counts(self):
        self._seed_finding('unreadable', 'vanished before read', age_seconds=60)
        self.assertEqual(slices._recent_lost_findings(self.env), 0)

    def test_a_genuinely_unreadable_file_counts(self):
        self._seed_finding('unreadable', 'Permission denied', age_seconds=60)
        self.assertEqual(slices._recent_lost_findings(self.env), 1)

    def _seed_file_state(self, client, path, project_root, session_id, status='complete', working_dir=None):
        catalog = store.open_catalog_db(self.env)
        try:
            store.put_file_state(catalog, client, path, project_root, 'session', session_id,
                                 1, 1, None, status, time.time(), working_dir)
            catalog.commit()
        finally:
            catalog.close()

    def test_scattered_unparsable_lines_among_many_messages_never_counts(self):
        """Milestone review 1 (2026-12-09), finding 1, and every later round's own re-run of
        it: the real, accepted case -- a session file the readers mostly read fine (so
        `working_dir` resolved and the scan reached `'complete'`), with a FEW SCATTERED bad
        lines (never two adjacent, the real machine's own shape) among many good messages."""
        path = str(self.base / 'fx-mostly-fine.jsonl')
        for line in (3, 41, 88):
            self._seed_finding('unparsable-line', f'line {line}', age_seconds=60, path=path)
        self._seed_file_state('claude', path, str(self.repo), 'sess-fine', working_dir=str(self.repo))
        conn = store.open_project_db(self.repo, self.env)
        try:
            for index in range(10):
                store.insert_message(conn, 'claude', 'sess-fine', f'm{index}', None, float(index),
                                     f'FXFINE message {index}', 'operator', 'typed-prompt',
                                     f'op-fxfine{index:03d}', 'open')
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(slices._recent_lost_findings(self.env), 0)

    def test_scattered_unparsable_lines_tied_with_its_own_message_count_still_stays_silent(self):
        """Real evidence on the maintainer's own machine (2026-12-09): three of the 13 flagged
        files are tiny sessions where the bad-line count ties the message count (1-for-1 twice,
        3-for-3 once) -- an earlier, now-replaced ratio rule had to special-case this; adjacency
        never needs to, since none of these real files ever has two ADJACENT bad lines either."""
        path = str(self.base / 'fx-tied-count.jsonl')
        for line in (10, 50, 90):
            self._seed_finding('unparsable-line', f'line {line}', age_seconds=60, path=path)
        self._seed_file_state('claude', path, str(self.repo), 'sess-tied', working_dir=str(self.repo))
        conn = store.open_project_db(self.repo, self.env)
        try:
            for index in range(3):
                store.insert_message(conn, 'claude', 'sess-tied', f'm{index}', None, float(index),
                                     f'FXTIED message {index}', 'operator', 'typed-prompt',
                                     f'op-fxtied{index:03d}', 'open')
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(slices._recent_lost_findings(self.env), 0)

    def test_two_adjacent_unparsable_lines_count_even_outnumbered_by_many_messages(self):
        """Milestone review 3 (2026-12-09), finding 2: a whole-file ratio cannot see a format
        change LATE in a long session -- the messages before it always outnumber whatever came
        after, however severe the loss. Adjacency does not have this problem: two bad lines
        right after each other count regardless of how many good messages came first (here,
        1000 of them -- the reviewer's own reproduction had 60 before its own 20 lost turns)."""
        path = str(self.base / 'fx-format-changed-late.jsonl')
        for line in (5001, 5002):
            self._seed_finding('unparsable-line', f'line {line}', age_seconds=60, path=path)
        self._seed_file_state('claude', path, str(self.repo), 'sess-late-change', working_dir=str(self.repo))
        conn = store.open_project_db(self.repo, self.env)
        try:
            for index in range(1000):
                store.insert_message(conn, 'claude', 'sess-late-change', f'm{index}', None, float(index),
                                     f'FXLATE message {index}', 'operator', 'typed-prompt',
                                     f'op-fxlate{index:04d}', 'open')
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(slices._recent_lost_findings(self.env), 1)

    def test_many_unparsable_lines_in_a_file_with_zero_messages_counts_once(self):
        """The real, closed gap: a file the reader could extract NOTHING from at all (the
        pretty-printed-JSON case the review reproduced, and reproduced again below through the
        real importer) counts once, however many bad lines it has, never once per line. Real
        evidence: a wholly garbled file never resolves `working_dir` and is scanned as
        `'unrelated'` BY CONSTRUCTION (the belonging test itself depends on content the
        corruption destroyed) -- that exact shape, not a `'complete'` one, is what this check
        must still catch."""
        path = str(self.base / 'fx-all-garbled.jsonl')
        for line in (3, 5, 9, 12):
            self._seed_finding('unparsable-line', f'line {line}', age_seconds=60, path=path)
        self._seed_file_state('claude', path, str(self.repo), 'sess-garbled', status='unrelated', working_dir=None)
        self.assertEqual(slices._recent_lost_findings(self.env), 1)

    def test_unparsable_line_with_no_resolvable_file_state_stays_silent(self):
        """No `files` row at all to resolve a project/session from (an import killed between the
        finding and the file-state write): stay silent rather than guess."""
        self._seed_finding('unparsable-line', 'line 1', age_seconds=60, path='/fx/orphan.jsonl')
        self.assertEqual(slices._recent_lost_findings(self.env), 0)

    def test_unparsable_line_where_every_known_scan_was_unrelated_stays_silent(self):
        """Real evidence on the maintainer's own machine (2026-12-09, `_file_produced_no_
        messages`'s own comment): a session whose own working directory the reader DID resolve,
        to a DIFFERENT project, was scanned as `'unrelated'` here, with no `'complete'` row for
        its real home project yet -- concluding "no messages anywhere" from the unrelated row
        alone would have been a false positive, not a corrupt file."""
        path = str(self.base / 'fx-belongs-elsewhere.jsonl')
        elsewhere = str(self.base / 'some-other-project')
        self._seed_finding('unparsable-line', 'line 1', age_seconds=60, path=path)
        self._seed_file_state('claude', path, str(self.repo), 'sess-elsewhere',
                              status='unrelated', working_dir=elsewhere)
        self.assertEqual(slices._recent_lost_findings(self.env), 0)

    def test_unparsable_line_where_the_only_scan_is_still_partial_stays_silent(self):
        """A budget-bounded read that has not reached the end of the file yet might still find a
        good message further in; only a `'complete'` scan confirms the file truly yielded
        nothing."""
        path = str(self.base / 'fx-still-partial.jsonl')
        self._seed_finding('unparsable-line', 'line 1', age_seconds=60, path=path)
        self._seed_file_state('claude', path, str(self.repo), 'sess-partial',
                              status='partial', working_dir=str(self.repo))
        self.assertEqual(slices._recent_lost_findings(self.env), 0)

    def test_unparsable_line_real_pretty_printed_claude_session_produces_the_advisory(self):
        """End to end through the real reader/importer (the exact mechanism `recall import`
        itself calls): a Claude session file written with one JSON object per MULTIPLE lines,
        pretty-printed, instead of one compact object per line -- the real framing change the
        review reproduced. It stores no message and the advisory names it."""
        claude_home = self.base / 'claude-home-pp'
        (claude_home / 'projects/-fxpp').mkdir(parents=True)
        cwd = str(self.repo)
        records = [
            {'type': 'user', 'uuid': 'u1', 'sessionId': 'sess-pp', 'timestamp': '2026-01-01T00:00:00Z',
             'cwd': cwd, 'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
             'message': {'role': 'user', 'content': 'FXPRETTYPRINTED hello'}},
            {'type': 'assistant', 'uuid': 'a1', 'sessionId': 'sess-pp', 'timestamp': '2026-01-01T00:01:00Z',
             'message': {'role': 'assistant', 'model': 'claude-fixture', 'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'hi'}]}},
        ]
        text = '\n'.join(json.dumps(record, indent=2) for record in records) + '\n'
        session_path = claude_home / 'projects/-fxpp/sess-pp.jsonl'
        session_path.write_text(text, encoding='utf-8')
        env = dict(self.env, CLAUDE_CONFIG_DIR=str(claude_home))
        importer.import_project(self.repo, env=env, clients=['claude'])
        conn = store.open_project_db(self.repo, env)
        try:
            no_messages = conn.execute(
                "SELECT count(*) FROM messages WHERE client='claude' AND session_id='sess-pp'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(no_messages, 0, 'the pretty-printed fixture must store no message at all')
        self.assertGreater(slices._recent_lost_findings(env), 0)
        warnings = slices.startup_health(self.repo, env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('could not be fully read', warnings[0])
        self.assertIn('recall status', warnings[0])

    @staticmethod
    def _claude_turn_records(index, session_id, cwd, pretty):
        user = {'type': 'user', 'uuid': f'u{index}', 'sessionId': session_id,
                'timestamp': f'2026-01-01T00:{index:02d}:00Z', 'cwd': cwd, 'entrypoint': 'cli',
                'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': f'FXTURN{index} question'}}
        assistant = {'type': 'assistant', 'uuid': f'a{index}', 'sessionId': session_id,
                    'timestamp': f'2026-01-01T00:{index:02d}:30Z',
                    'message': {'role': 'assistant', 'model': 'claude-fixture', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': f'FXTURN{index} answer'}]}}
        if not pretty:
            return json.dumps(user) + '\n' + json.dumps(assistant) + '\n'
        return json.dumps(user, indent=2) + '\n' + json.dumps(assistant, indent=2) + '\n'

    def test_the_verdict_does_not_depend_on_whether_the_file_was_imported_one_turn_at_a_time(self):
        """Milestone review 3 (2026-12-09), finding 2's own first half: each unparsable line
        used to be numbered relative to the READ that found it, not to the file, so a file a
        hook imports one turn at a time recorded far fewer distinct bad lines than the same
        content read in one bulk import -- the reviewer's own reproduction: 31 vs 639. Fixed by
        carrying the file's own true, absolute line number across calls
        (`shared/session_scan.py`'s own `line_count`). Reproduced here at a smaller scale: the
        SAME content, once imported turn by turn (as a real `Stop` hook does) and once in one
        bulk read, must reach the SAME verdict."""
        cwd = str(self.repo)
        good_turns = 12
        lost_turns = 4
        turn_texts = (
            [self._claude_turn_records(index, 'sess-incr', cwd, pretty=False) for index in range(good_turns)]
            + [self._claude_turn_records(index, 'sess-incr', cwd, pretty=True)
               for index in range(good_turns, good_turns + lost_turns)]
        )
        full_text = ''.join(turn_texts)

        # Incremental: one `importer.import_session` call per already-written TURN, exactly as
        # a real `Stop` hook fires once per turn against a still-growing file (never per raw
        # line -- a call that saw only one new line would always treat it as the file's own
        # in-progress last line and never raise a finding for it at all, regardless of this
        # fix, which is not the shape a real hook ever reads in).
        incremental_home = self.base / 'claude-home-incremental'
        (incremental_home / 'projects/-fxincr').mkdir(parents=True)
        incremental_path = incremental_home / 'projects/-fxincr/sess-incr.jsonl'
        incremental_env = dict(self.env, CLAUDE_CONFIG_DIR=str(incremental_home))
        written = ''
        for turn_text in turn_texts:
            written += turn_text
            incremental_path.write_text(written, encoding='utf-8')
            importer.import_session(self.repo, 'claude', 'sess-incr', env=incremental_env)
        incremental_count = slices._recent_lost_findings(incremental_env)

        # Bulk: the whole file written once, imported once.
        bulk_home = self.base / 'claude-home-bulk'
        (bulk_home / 'projects/-fxbulk').mkdir(parents=True)
        bulk_path = bulk_home / 'projects/-fxbulk/sess-bulk.jsonl'
        bulk_path.write_text(full_text.replace('sess-incr', 'sess-bulk'), encoding='utf-8')
        bulk_env = dict(self.env, CLAUDE_CONFIG_DIR=str(bulk_home), MRCALL_KIT_MEMORY_HOME=str(self.base / 'bulk-store'))
        importer.import_session(self.repo, 'claude', 'sess-bulk', env=bulk_env)
        bulk_count = slices._recent_lost_findings(bulk_env)

        self.assertGreater(incremental_count, 0, 'the incremental import must warn too, not just the bulk one')
        self.assertEqual(incremental_count, bulk_count,
                         'the same content must reach the same verdict regardless of import granularity')

    def test_a_flagged_files_complete_row_in_an_older_layout_project_never_migrates_or_raises(self):
        """Milestone review 2 (2026-12-09), N3 (unreproduced by the reviewer, checked and fixed
        here): a startup read of THIS repository must never open, migrate or fail on a
        DIFFERENT project's own store, just because the catalog's `files` table says it also
        scanned a flagged file as `'complete'` there. Built with a real version-2 store
        (`_build_v2_store`, the same fixture `LayoutMigrationV2ToV3Tests` uses) standing in for
        that other project."""
        other_root = str(self.base / 'other-project')
        _build_v2_store(other_root, self.env)
        other_db_path = paths.project_db_path(other_root, self.env, ensure=False)
        version_before = sqlite3.connect(str(other_db_path)).execute('PRAGMA user_version').fetchone()[0]
        self.assertEqual(version_before, 2)
        path = str(self.base / 'fx-flagged-in-another-project.jsonl')
        self._seed_finding('unparsable-line', 'line 1', age_seconds=60, path=path)
        self._seed_file_state('claude', path, other_root, 'sess-other-project',
                              status='complete', working_dir=other_root)
        # Must not raise `store.LayoutMismatch`, and must not count this file (nothing confirmed
        # from a layout this read-only lookup declines rather than migrates).
        self.assertEqual(slices._recent_lost_findings(self.env), 0)
        version_after = sqlite3.connect(str(other_db_path)).execute('PRAGMA user_version').fetchone()[0]
        self.assertEqual(version_after, 2, "the other project's own store must never be migrated by this check")

    # --- registration loss --------------------------------------------------------------------

    def test_silent_with_no_activation_at_all(self):
        self.mark_installed('claude', 'opencode')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_claude_never_activated_at_all_is_silent(self):
        """Never named by `recall on`/`recall off`, and never seen in this project's own store:
        the ordinary state of a client nobody has touched yet must never read as a loss."""
        self.mark_installed('claude')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_claude_partially_registered_then_wiped_warns(self):
        self.mark_installed('claude')
        self.assertEqual(register.main(['on', 'claude']), 0)
        # Simulate a client update dropping one of the kit's own event groups by hand, leaving a
        # non-empty but now-incomplete registration -- the one shape `recall on` itself never
        # produces.
        settings_path = register.settings_path('claude')
        value = json.loads(settings_path.read_text(encoding='utf-8'))
        value['hooks'].pop('PreCompact', None)
        settings_path.write_text(json.dumps(value), encoding='utf-8')
        losses = slices._registration_losses(self.repo, self.env)
        self.assertEqual(losses, [('claude', 'hook')])
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('claude hook registration is missing', warnings[0])
        self.assertIn('recall status', warnings[0])

    def test_claude_old_form_registration_warns_the_same_as_missing(self):
        """doc-critic (session close, 2026-12-10), finding 3c: `_registration_losses` reads
        `register.state()`'s own `enabled` flag, which `state()` already sets `False` for a
        STALE registration (the owned command present but in an older form, command or timeout
        no longer matching what this version would write -- `register.py`'s own precedent,
        `tests/test_memory_core.py`'s `test_an_old_form_registration_is_not_reported_enabled`),
        not only for one genuinely missing or partial. `docs/memory.md` used to describe this
        condition as firing only when the registration is "not fully present"; an old-form one
        IS fully present, just stale, and fires the exact same sentence."""
        self.mark_installed('claude')
        self.assertEqual(register.main(['on', 'claude']), 0)
        settings_path = register.settings_path('claude')
        value = json.loads(settings_path.read_text(encoding='utf-8'))
        old_command = f'python3 "{register.recall_entry()}" hook Stop --client claude'
        value['hooks']['Stop'][0]['hooks'][0]['command'] = old_command
        value['hooks']['Stop'][0]['hooks'][0].pop('timeout', None)
        settings_path.write_text(json.dumps(value), encoding='utf-8')
        losses = slices._registration_losses(self.repo, self.env)
        self.assertEqual(losses, [('claude', 'hook')])
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('claude hook registration is missing', warnings[0])
        self.assertIn('recall status', warnings[0])

    def test_claude_total_loss_settings_rewritten_without_hooks_warns(self):
        """Milestone review 1 (2026-12-09), finding 2: the most likely loss is TOTAL, not
        partial -- `settings.json` rewritten with no `hooks` key at all."""
        self.mark_installed('claude')
        self.assertEqual(register.main(['on', 'claude']), 0)
        settings_path = register.settings_path('claude')
        value = json.loads(settings_path.read_text(encoding='utf-8'))
        value.pop('hooks', None)
        settings_path.write_text(json.dumps(value), encoding='utf-8')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [('claude', 'hook')])

    def test_claude_total_loss_settings_file_deleted_warns(self):
        self.mark_installed('claude')
        self.assertEqual(register.main(['on', 'claude']), 0)
        register.settings_path('claude').unlink()
        self.assertEqual(slices._registration_losses(self.repo, self.env), [('claude', 'hook')])

    def test_codex_never_named_activated_is_silent(self):
        self.mark_installed('codex')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_codex_partially_registered_then_wiped_warns(self):
        self.mark_installed('codex')
        self.assertEqual(register.main(['on', 'codex']), 0)
        hooks_path = register.settings_path('codex')
        value = json.loads(hooks_path.read_text(encoding='utf-8'))
        value['hooks'].pop('SessionStart', None)
        hooks_path.write_text(json.dumps(value), encoding='utf-8')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [('codex', 'hook')])

    def test_codex_hooks_file_deleted_after_activation_warns(self):
        """Milestone review 1 (2026-12-09), finding 2: Codex's own `hooks.json` deleted
        entirely, even though the activation was explicit and the sessions behind it were real."""
        self.mark_installed('codex')
        self.assertEqual(register.main(['on', 'codex']), 0)
        register.settings_path('codex').unlink()
        self.assertEqual(slices._registration_losses(self.repo, self.env), [('codex', 'hook')])

    def test_opencode_never_seen_in_this_project_is_silent(self):
        self.mark_installed('opencode')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_opencode_with_store_rows_but_no_record_entry_stays_silent(self):
        """Milestone review 2 (2026-12-09), finding 1's own repair: a client ABSENT from the
        per-client record is never reported, however this project's own store looks -- a store
        holding a session is not evidence a hook was ever registered (every import fills it
        from every client regardless). This is the exact shape the first version of this check
        got wrong, inverted: no warning here is now the correct answer, not a missed one."""
        self.mark_installed('opencode')
        conn = store.open_project_db(self.repo, self.env)
        try:
            store.upsert_session(conn, 'opencode', 'sess-fx', None, None, None, 1.0, 1.0)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(register.read_activated_clients(), {})
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_recall_off_opencode_with_claude_and_codex_still_on_stays_silent_forever(self):
        """Milestone review 1 (2026-12-09), finding 3: deliberately turning OpenCode off, with
        Claude and Codex explicitly left on, must never warn -- not on the next startup, and not
        on one after that either (the exact bug: the global activation flag alone cannot tell
        "still on" from "deliberately turned off", `register.write_flag`'s own single
        timestamp)."""
        self.mark_installed('claude', 'codex', 'opencode')
        self.assertEqual(register.main(['on', 'claude']), 0)
        self.assertEqual(register.main(['on', 'codex']), 0)
        self.assertEqual(register.main(['on', 'opencode']), 0)
        conn = store.open_project_db(self.repo, self.env)
        try:
            store.upsert_session(conn, 'opencode', 'sess-fx', None, None, None, 1.0, 1.0)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(register.main(['off', 'opencode']), 0)
        self.assertEqual(slices._registration_losses(self.repo, self.env), [],
                         'turning opencode off deliberately must never be read as a loss')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [],
                         'a second startup afterward must stay silent too, not just the first')

    def test_a_never_activated_codex_with_imported_sessions_stays_silent(self):
        """Milestone review 2 (2026-12-09), finding 1, reproduced exactly: an operator who uses
        Codex without ever running `recall on codex` -- its own hooks genuinely never
        registered -- gets real Codex sessions imported into the store all the same (every
        import reads every client's own files regardless of activation). Before the repair this
        warned "the kit was activated" on every startup; it must now stay silent, because
        Codex has no entry in the per-client record at all."""
        self.mark_installed('claude', 'codex')
        self.assertEqual(register.main(['on', 'claude']), 0)
        conn = store.open_project_db(self.repo, self.env)
        try:
            store.upsert_session(conn, 'claude', 'sess-legacy-claude', None, None, None, 1.0, 1.0)
            store.upsert_session(conn, 'codex', 'sess-legacy-codex', None, None, None, 1.0, 1.0)
            conn.commit()
        finally:
            conn.close()
        # `recall on claude` already seeds every other client too (`register.
        # seed_activated_clients`, called before `main()` processes its own targets): Codex,
        # currently unregistered, seeds `False` -- recorded, not absent, and still silent.
        recorded = register.read_activated_clients()
        self.assertEqual(recorded.get('codex'), False, recorded)
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_a_pre_seeding_legacy_install_stays_silent_about_an_unrecorded_client(self):
        """Before ANY write-capable path has run at all (the per-client record file does not
        exist yet), a client is simply absent -- and, per finding 1's own decision, that must
        stay silent too, store evidence or not, until something seeds it."""
        self.mark_installed('claude')
        register.write_flag(dry_run=False)  # the OLD, whole-kit flag alone -- no per-client entry
        self.assertEqual(register.read_activated_clients(), {})
        conn = store.open_project_db(self.repo, self.env)
        try:
            store.upsert_session(conn, 'claude', 'sess-legacy', None, None, None, 1.0, 1.0)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(slices._registration_losses(self.repo, self.env), [])

    def test_seeding_closes_the_gap_once_a_write_capable_path_runs(self):
        """The other half of finding 1's decision: the gap above closes the moment a
        write-capable path runs. Here, seeding (as `recall import`/a hook entry would trigger)
        seeds Claude `True` (it is genuinely, currently registered) from its CURRENT
        registration, never the store; a later total loss then correctly warns."""
        self.mark_installed('claude')
        self.assertEqual(register.main(['on', 'claude']), 0)
        register.clear_activated_clients(['claude'], dry_run=False)
        # Back to "absent" is not possible by design (an explicit off is recorded, not erased);
        # simulate the pre-seeding state directly by removing the whole record file instead, the
        # same shape `test_a_pre_seeding_legacy_install_stays_silent_about_an_unrecorded_client`
        # starts from, but with claude's own hooks genuinely still registered this time.
        register.activated_clients_path().unlink()
        self.assertEqual(register.read_activated_clients(), {})
        register.seed_activated_clients()
        self.assertEqual(register.read_activated_clients().get('claude'), True)
        settings_path = register.settings_path('claude')
        value = json.loads(settings_path.read_text(encoding='utf-8'))
        value.pop('hooks', None)
        settings_path.write_text(json.dumps(value), encoding='utf-8')
        self.assertEqual(slices._registration_losses(self.repo, self.env), [('claude', 'hook')])

    # --- the whole thing together ---------------------------------------------------------

    def test_silent_by_default(self):
        self.mark_installed('claude', 'opencode')
        self.assertEqual(slices.startup_health(self.repo, self.env), [])

    def test_an_internal_error_becomes_one_advisory_line_never_an_exception(self):
        self.store_root.mkdir(parents=True)
        catalog_path = paths.catalog_db_path(self.env, ensure=False)
        catalog_path.write_bytes(b'not a sqlite database at all')
        warnings = slices.startup_health(self.repo, self.env)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('recall status', warnings[0])

    def test_startup_slice_carries_health_even_with_no_store_for_this_project(self):
        now = time.time()
        fresh = datetime.datetime.fromtimestamp(now - 60, tz=datetime.timezone.utc).isoformat(timespec='seconds')
        self.write_hook_log([f'{fresh} claude Stop fresh-failure'])
        result = slices.startup_slice(self.repo, self.env)
        self.assertIsNotNone(result)
        self.assertEqual(list(result.keys()), ['health'])
        self.assertEqual(len(result['health']), 1)
        self.assertFalse(paths.project_db_path(self.repo, self.env, ensure=False).exists(),
                         'health must never create a store for this project')

    def test_startup_slice_carries_health_even_when_the_startup_text_itself_is_empty(self):
        # A store exists but is otherwise empty (no open messages, no closing exchange): `text`
        # stays `None`, and health must still ride along on the same dict.
        store.open_project_db(self.repo, self.env).close()
        now = time.time()
        fresh = datetime.datetime.fromtimestamp(now - 60, tz=datetime.timezone.utc).isoformat(timespec='seconds')
        self.write_hook_log([f'{fresh} claude Stop fresh-failure'])
        result = slices.startup_slice(self.repo, self.env)
        self.assertIsNotNone(result)
        self.assertIsNone(result['text'])
        self.assertEqual(len(result['health']), 1)


class LegacyWorktreeStoreConsolidationCollisionTests(unittest.TestCase):
    """Upgrading split legacy per-worktree stores preserves distinct colliding `op-` refs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / 'repo'
        self.worktree = self.base / 'wt-linked'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '-q', '-b', 'wt-branch', str(self.worktree)], check=True)
        self.env = dict(
            os.environ,
            HOME=str(self.base / 'home'),
            CLAUDE_CONFIG_DIR=str(self.base / 'claude-home-unused'),
            CODEX_HOME=str(self.base / 'codex-home-unused'),
            MRCALL_KIT_MEMORY_HOME=str(self.base / 'memory-store'),
            MRCALL_KIT_HOME=str(self.base / 'kit'),
        )

    def _seed_two_stores(self, shared_ref='op-deadbeef01', other_repo=None):
        import types
        repo_root = (other_repo or self.repo).resolve()
        wt_root = self.worktree.resolve()
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-main', str(repo_root), 'cli', 'sonnet', 100.0, 100.0)
            store.upsert_turn(
                main_db, 'claude', 'sess-main',
                types.SimpleNamespace(id='turn-main', started_at=100.0, ended_at=101.0,
                                      final_answer='Main answer', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'claude', 'sess-main', 'msg-main-1', 'turn-main', 100.0,
                'MAIN-COLLISION-PROMPT stay open', 'operator', 'explicit-prompt', shared_ref, 'open',
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-wt', str(wt_root), 'cli', 'sonnet', 200.0, 200.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-wt',
                types.SimpleNamespace(id='turn-wt', started_at=200.0, ended_at=201.0,
                                      final_answer='Worktree answer', files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-wt', 'msg-wt-1', 'turn-wt', 200.0,
                'WT-COLLISION-PROMPT nothing durable', 'operator', 'explicit-prompt', shared_ref, 'nothing-durable',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()
        return paths.project_db_path(wt_root, self.env, ensure=False)

    def test_global_search_finds_legacy_worktree_before_any_local_search(self):
        other = self.base / 'a-first'
        subprocess.run(['git', 'init', '-q', str(other)], check=True)
        legacy = self._seed_two_stores(other_repo=other)
        canonical = paths.project_db_path(self.repo, self.env, ensure=False)
        self.assertFalse(canonical.exists())
        self.assertTrue(legacy.exists())

        result = subprocess.run(
            [sys.executable, str(CLI), 'search', '--all-projects', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(other), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        hits = json.loads(result.stdout)
        self.assertEqual([(hit['project'], hit['reference']) for hit in hits],
                         [(str(self.repo.resolve()), 'op-deadbeef01')])
        self.assertTrue(canonical.exists())
        self.assertFalse(legacy.exists())

    def test_recall_show_preserves_both_messages_states_and_syncs_search(self):
        shared_ref = 'op-deadbeef01'
        wt_db_path = self._seed_two_stores(shared_ref)
        self.assertTrue(wt_db_path.exists())

        show_main = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_main.returncode, 0, show_main.stderr)
        main_row = json.loads(show_main.stdout)
        self.assertEqual(main_row['msg_id'], 'msg-main-1')
        self.assertEqual(main_row['state'], 'open')
        self.assertEqual(main_row['reference'], shared_ref)

        self.assertFalse(wt_db_path.exists(), 'legacy worktree store should retire after preserving both rows')

        search_main = subprocess.run(
            [sys.executable, str(CLI), 'search', 'MAIN-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_main.returncode, 0, search_main.stderr)
        main_hits = json.loads(search_main.stdout)
        self.assertEqual(len(main_hits), 1)
        self.assertEqual(main_hits[0]['reference'], shared_ref)

        search_wt = subprocess.run(
            [sys.executable, str(CLI), 'search', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_wt.returncode, 0, search_wt.stderr)
        wt_hits = json.loads(search_wt.stdout)
        self.assertEqual(len(wt_hits), 1)
        disambiguated_ref = wt_hits[0]['reference']
        self.assertTrue(disambiguated_ref.startswith('op-'))
        self.assertNotEqual(disambiguated_ref, shared_ref)

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', disambiguated_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt-1')
        self.assertEqual(wt_row['state'], 'nothing-durable')
        self.assertIn('WT-COLLISION-PROMPT', wt_row['text'])

    def test_rollback_preserves_legacy_db_on_failure(self):
        wt_db_path = self._seed_two_stores('op-deadbeef02')
        target_conn = store.open_project_db(self.repo.resolve(), self.env)
        try:
            target_conn.execute(
                "CREATE TRIGGER fail_messages_insert BEFORE INSERT ON messages "
                "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
            )
            target_conn.commit()
        finally:
            target_conn.close()

        with self.assertRaises(sqlite3.DatabaseError):
            store.consolidate_legacy_stores(
                str(self.repo.resolve()), [str(self.worktree.resolve())], env=self.env
            )

        self.assertTrue(wt_db_path.exists(), 'legacy store must stay intact if consolidation fails')
        wt_check = store.open_project_db(self.worktree.resolve(), self.env)
        try:
            row = wt_check.execute(
                "SELECT state, reference FROM messages WHERE msg_id='msg-wt-1'"
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row['state'], 'nothing-durable')
            self.assertEqual(row['reference'], 'op-deadbeef02')
        finally:
            wt_check.close()

    def test_retry_repairs_stale_search_reference_from_interrupted_prior_run(self):
        shared_ref = 'op-deadbeef01'
        wt_db_path = self._seed_two_stores(shared_ref)
        main_db = store.open_project_db(self.repo.resolve(), self.env)
        try:
            # Simulate an interrupted older consolidation run that wrote the colliding search ref
            # before msg-wt-1 was inserted under its disambiguated reference.
            main_db.execute(
                'INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
                'VALUES(?,?,?,?,?,?,?,?)',
                ('WT-COLLISION-PROMPT nothing durable', 'claude:sess-wt:msg:msg-wt-1', 'claude', 'sess-wt',
                 200.0, 'operator', 1, shared_ref),
            )
            main_db.commit()
        finally:
            main_db.close()

        show_main = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_main.returncode, 0, show_main.stderr)
        self.assertFalse(wt_db_path.exists())

        search_wt = subprocess.run(
            [sys.executable, str(CLI), 'search', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_wt.returncode, 0, search_wt.stderr)
        wt_hits = json.loads(search_wt.stdout)
        self.assertEqual(len(wt_hits), 1)
        disambiguated_ref = wt_hits[0]['reference']
        self.assertNotEqual(disambiguated_ref, shared_ref)

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', disambiguated_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt-1')
        self.assertEqual(wt_row['state'], 'nothing-durable')

    def test_retry_after_catalog_failure_syncs_agy_bound_matches_before_retiring(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-deadbeef03'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            store.upsert_session(main_db, 'agy', 'sess-agy-main', str(repo_root), 'cli', 'gemini', 100.0, 100.0)
            store.upsert_turn(
                main_db, 'agy', 'sess-agy-main',
                types.SimpleNamespace(id='turn-agy-main', started_at=100.0, ended_at=101.0,
                                      final_answer='Main agy answer', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'agy', 'sess-agy-main', 'msg-agy-main', 'turn-agy-main', 100.0,
                'AGY-MAIN-COLLISION stay open', 'operator', 'explicit-prompt', shared_ref, 'open',
            )
            main_db.commit()

            store.upsert_session(wt_db, 'agy', 'sess-agy-wt', str(wt_root), 'cli', 'gemini', 200.0, 200.0)
            store.upsert_turn(
                wt_db, 'agy', 'sess-agy-wt',
                types.SimpleNamespace(id='turn-agy-wt', started_at=200.0, ended_at=201.0,
                                      final_answer='WT agy answer', files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'agy', 'sess-agy-wt', 'msg-agy-wt', 'turn-agy-wt', 200.0,
                'AGY-WT-COLLISION nothing durable', 'operator', 'explicit-prompt', shared_ref, 'nothing-durable',
            )
            wt_db.commit()

            store.record_agy_bound_match(cat_db, str(wt_root), 'sess-agy-wt', 'msg-agy-wt', shared_ref)
            cat_db.execute(
                "CREATE TRIGGER fail_agy_bound_update BEFORE UPDATE ON agy_bound_matches "
                "BEGIN SELECT RAISE(ABORT, 'simulated catalog failure'); END"
            )
            cat_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        wt_db_path = paths.project_db_path(wt_root, self.env, ensure=False)
        with self.assertRaises(sqlite3.DatabaseError):
            store.consolidate_legacy_stores(str(repo_root), [str(wt_root)], env=self.env)
        self.assertTrue(wt_db_path.exists(), 'legacy store must stay intact after catalog failure')

        cat_fix = store.open_catalog_db(self.env)
        try:
            cat_fix.execute('DROP TRIGGER fail_agy_bound_update')
            cat_fix.commit()
        finally:
            cat_fix.close()

        store.consolidate_legacy_stores(str(repo_root), [str(wt_root)], env=self.env)
        self.assertFalse(wt_db_path.exists(), 'retry should retire legacy store after catalog sync')

        main_check = store.open_project_db(repo_root, self.env)
        cat_check = store.open_catalog_db(self.env)
        try:
            msg_row = main_check.execute(
                "SELECT reference, state FROM messages WHERE client='agy' AND msg_id='msg-agy-wt'"
            ).fetchone()
            search_row = main_check.execute(
                "SELECT reference FROM search WHERE locator='agy:sess-agy-wt:msg:msg-agy-wt'"
            ).fetchone()
            bound_row = cat_check.execute(
                "SELECT project_root, reference FROM agy_bound_matches WHERE session_id='sess-agy-wt' AND msg_id='msg-agy-wt'"
            ).fetchone()
            self.assertIsNotNone(msg_row)
            self.assertNotEqual(msg_row['reference'], shared_ref)
            self.assertEqual(msg_row['state'], 'nothing-durable')
            self.assertEqual(search_row['reference'], msg_row['reference'])
            self.assertEqual(bound_row['project_root'], str(repo_root))
            self.assertEqual(bound_row['reference'], msg_row['reference'])
        finally:
            cat_check.close()
            main_check.close()

    def test_same_identity_unknown_in_main_promotes_to_disambiguated_operator_on_collision(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-deadbeef01'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-main', str(repo_root), 'cli', 'sonnet', 100.0, 100.0)
            store.upsert_turn(
                main_db, 'claude', 'sess-main',
                types.SimpleNamespace(id='turn-main', started_at=100.0, ended_at=101.0,
                                      final_answer='Main answer', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'claude', 'sess-main', 'msg-main-1', 'turn-main', 100.0,
                'MAIN-COLLISION-PROMPT stay open', 'operator', 'explicit-prompt', shared_ref, 'open',
            )
            store.upsert_session(main_db, 'claude', 'sess-wt', str(wt_root), 'cli', 'sonnet', 200.0, 200.0)
            store.upsert_turn(
                main_db, 'claude', 'sess-wt',
                types.SimpleNamespace(id='turn-wt', started_at=200.0, ended_at=201.0,
                                      final_answer='Worktree answer', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'claude', 'sess-wt', 'msg-wt-1', 'turn-wt', 200.0,
                'WT-COLLISION-PROMPT nothing durable', 'unknown', 'unclassified', None, None,
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-wt', str(wt_root), 'cli', 'sonnet', 200.0, 200.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-wt',
                types.SimpleNamespace(id='turn-wt', started_at=200.0, ended_at=201.0,
                                      final_answer='Worktree answer', files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-wt', 'msg-wt-1', 'turn-wt', 200.0,
                'WT-COLLISION-PROMPT nothing durable', 'operator', 'explicit-prompt', shared_ref, 'nothing-durable',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        wt_db_path = paths.project_db_path(wt_root, self.env, ensure=False)
        show_main = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_main.returncode, 0, show_main.stderr)
        main_row = json.loads(show_main.stdout)
        self.assertEqual(main_row['msg_id'], 'msg-main-1')
        self.assertEqual(main_row['state'], 'open')
        self.assertFalse(wt_db_path.exists())

        search_wt = subprocess.run(
            [sys.executable, str(CLI), 'search', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_wt.returncode, 0, search_wt.stderr)
        wt_hits = json.loads(search_wt.stdout)
        self.assertEqual(len(wt_hits), 1)
        disambiguated_ref = wt_hits[0]['reference']
        self.assertEqual(wt_hits[0]['origin'], 'operator')
        self.assertTrue(disambiguated_ref.startswith('op-'))
        self.assertNotEqual(disambiguated_ref, shared_ref)

        main_check = store.open_project_db(repo_root, self.env)
        try:
            s_row = main_check.execute(
                "SELECT origin, is_operator, reference FROM search WHERE locator='claude:sess-wt:msg:msg-wt-1'"
            ).fetchone()
            self.assertEqual(s_row['origin'], 'operator')
            self.assertEqual(s_row['is_operator'], 1)
            self.assertEqual(s_row['reference'], disambiguated_ref)
        finally:
            main_check.close()

        search_op = subprocess.run(
            [sys.executable, str(CLI), 'search', '--operator', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_op.returncode, 0, search_op.stderr)
        op_hits = json.loads(search_op.stdout)
        self.assertEqual(len(op_hits), 1)
        self.assertEqual(op_hits[0]['reference'], disambiguated_ref)

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', disambiguated_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt-1')
        self.assertEqual(wt_row['origin'], 'operator')
        self.assertEqual(wt_row['state'], 'nothing-durable')

    def test_interrupted_rebuild_legacy_store_preserves_messages_and_states(self):
        shared_ref = 'op-c94b469a7e'
        wt_root = self.worktree.resolve()
        wt_db_path = self._seed_two_stores(shared_ref)
        # Interrupt a rebuild right after preserving recovery rows and recreating empty live tables.
        store.open_project_db(wt_root, self.env, rebuild=True).close()

        search_op = subprocess.run(
            [sys.executable, str(CLI), 'search', '--operator', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_op.returncode, 0, search_op.stderr)
        self.assertFalse(wt_db_path.exists())
        op_hits = json.loads(search_op.stdout)
        self.assertEqual(len(op_hits), 1)
        disambiguated_ref = op_hits[0]['reference']
        self.assertTrue(disambiguated_ref.startswith('op-'))
        self.assertNotEqual(disambiguated_ref, shared_ref)

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', disambiguated_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt-1')
        self.assertEqual(wt_row['state'], 'nothing-durable')

        show_main = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_main.returncode, 0, show_main.stderr)
        main_row = json.loads(show_main.stdout)
        self.assertEqual(main_row['msg_id'], 'msg-main-1')
        self.assertEqual(main_row['state'], 'open')

        search_turn = subprocess.run(
            [sys.executable, str(CLI), 'search', 'Worktree answer', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_turn.returncode, 0, search_turn.stderr)
        self.assertEqual(len(json.loads(search_turn.stdout)), 1)

    def test_missing_legacy_search_row_is_recreated_on_consolidation(self):
        shared_ref = 'op-deadbeef04'
        wt_root = self.worktree.resolve()
        wt_db_path = self._seed_two_stores(shared_ref)
        wt_db = store.open_project_db(wt_root, self.env)
        try:
            wt_db.execute("DELETE FROM search WHERE locator='claude:sess-wt:msg:msg-wt-1'")
            wt_db.commit()
        finally:
            wt_db.close()

        show_main = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_main.returncode, 0, show_main.stderr)
        self.assertFalse(wt_db_path.exists())

        search_wt = subprocess.run(
            [sys.executable, str(CLI), 'search', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_wt.returncode, 0, search_wt.stderr)
        wt_hits = json.loads(search_wt.stdout)
        self.assertEqual(len(wt_hits), 1)
        disambiguated_ref = wt_hits[0]['reference']
        self.assertNotEqual(disambiguated_ref, shared_ref)

        search_op = subprocess.run(
            [sys.executable, str(CLI), 'search', '--operator', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_op.returncode, 0, search_op.stderr)
        op_hits = json.loads(search_op.stdout)
        self.assertEqual(len(op_hits), 1)
        self.assertEqual(op_hits[0]['reference'], disambiguated_ref)

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', disambiguated_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt-1')
        self.assertEqual(wt_row['state'], 'nothing-durable')

    def test_interrupted_rebuild_in_main_store_preserves_both_messages_and_states(self):
        shared_ref = 'op-c94b469a7e'
        repo_root = self.repo.resolve()
        wt_db_path = self._seed_two_stores(shared_ref)
        # Interrupt a rebuild inside the MAIN store right after recovery tables are written.
        store.open_project_db(repo_root, self.env, rebuild=True).close()

        search_op = subprocess.run(
            [sys.executable, str(CLI), 'search', '--operator', 'COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_op.returncode, 0, search_op.stderr)
        self.assertFalse(wt_db_path.exists())
        op_hits = json.loads(search_op.stdout)
        self.assertEqual(len(op_hits), 2)
        refs_by_text = {hit['text']: hit['reference'] for hit in op_hits}
        main_ref = refs_by_text['MAIN-COLLISION-PROMPT stay open']
        wt_ref = refs_by_text['WT-COLLISION-PROMPT nothing durable']
        self.assertEqual(main_ref, shared_ref)
        self.assertNotEqual(wt_ref, shared_ref)
        self.assertTrue(wt_ref.startswith('op-'))

        show_main = subprocess.run(
            [sys.executable, str(CLI), 'show', main_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_main.returncode, 0, show_main.stderr)
        main_row = json.loads(show_main.stdout)
        self.assertEqual(main_row['msg_id'], 'msg-main-1')
        self.assertEqual(main_row['state'], 'open')

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', wt_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt-1')
        self.assertEqual(wt_row['state'], 'nothing-durable')

    def test_completed_worktree_turn_fills_incomplete_main_turn_across_rebuild(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-sharedturn1'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-shared', str(repo_root), 'cli', 'sonnet', 100.0, 100.0)
            store.upsert_turn(
                main_db, 'claude', 'sess-shared',
                types.SimpleNamespace(id='turn-shared', started_at=100.0, ended_at=None,
                                      final_answer=None, files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'claude', 'sess-shared', 'msg-shared-1', 'turn-shared', 100.0,
                'SHARED-TURN-PROMPT answer check', 'operator', 'explicit-prompt', shared_ref, 'open',
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-shared', str(wt_root), 'cli', 'sonnet', 100.0, 105.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-shared',
                types.SimpleNamespace(id='turn-shared', started_at=100.0, ended_at=105.0,
                                      final_answer='Worktree answer preserved', files=['a.py'], commands=['pytest']),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-shared', 'msg-shared-2', 'turn-shared', 101.0,
                'WT-TURN-EXTRA', 'operator', 'explicit-prompt', 'op-wtturn2', 'open',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        wt_db_path = paths.project_db_path(wt_root, self.env, ensure=False)
        show_before = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_before.returncode, 0, show_before.stderr)
        self.assertFalse(wt_db_path.exists())
        row_before = json.loads(show_before.stdout)
        self.assertEqual(row_before['turn']['final_answer'], 'Worktree answer preserved')
        self.assertEqual(row_before['turn']['ended_at'], 105.0)

        search_before = subprocess.run(
            [sys.executable, str(CLI), 'search', 'Worktree answer preserved', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_before.returncode, 0, search_before.stderr)
        self.assertEqual(len(json.loads(search_before.stdout)), 1)

        rebuild = subprocess.run(
            [sys.executable, str(CLI), 'import', '--rebuild'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(rebuild.returncode, 0, rebuild.stderr)

        show_after = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_after.returncode, 0, show_after.stderr)
        self.assertEqual(json.loads(show_after.stdout)['turn']['final_answer'], 'Worktree answer preserved')

        search_after = subprocess.run(
            [sys.executable, str(CLI), 'search', 'Worktree answer preserved', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_after.returncode, 0, search_after.stderr)
        self.assertEqual(len(json.loads(search_after.stdout)), 1)

    def test_catalog_retirement_failure_rolls_back_both_dbs_and_retry_succeeds(self):
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-deadbeef05'
        wt_db_path = self._seed_two_stores(shared_ref)

        cat_db = store.open_catalog_db(self.env)
        try:
            cat_db.execute(
                'INSERT INTO files(client, path, session_id, project_root, kind, inode, size, cursor, status, last_scanned_at) '
                'VALUES(?,?,?,?,?,?,?,?,?,?)',
                ('claude', '/tmp/wt-hist.jsonl', 'sess-wt', str(wt_root), 'session', 1, 10, '10', 'complete', 200.0),
            )
            cat_db.execute(
                "CREATE TRIGGER fail_project_delete BEFORE DELETE ON projects "
                "BEGIN SELECT RAISE(ABORT, 'simulated retirement failure'); END"
            )
            cat_db.commit()
        finally:
            cat_db.close()

        failed_show = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertNotEqual(failed_show.returncode, 0)
        self.assertTrue(wt_db_path.exists())

        main_check = store.open_project_db(repo_root, self.env)
        cat_check = store.open_catalog_db(self.env)
        try:
            self.assertIsNone(
                main_check.execute("SELECT 1 FROM messages WHERE msg_id='msg-wt-1'").fetchone()
            )
            file_row = cat_check.execute(
                "SELECT project_root FROM files WHERE path='/tmp/wt-hist.jsonl'"
            ).fetchone()
            self.assertEqual(file_row['project_root'], str(wt_root))
            self.assertIsNotNone(
                cat_check.execute('SELECT 1 FROM projects WHERE root=?', (str(wt_root),)).fetchone()
            )
            cat_check.execute('DROP TRIGGER fail_project_delete')
            cat_check.commit()
        finally:
            cat_check.close()
            main_check.close()

        retry_show = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(retry_show.returncode, 0, retry_show.stderr)
        self.assertFalse(wt_db_path.exists())

        main_after = store.open_project_db(repo_root, self.env)
        cat_after = store.open_catalog_db(self.env)
        try:
            wt_msg = main_after.execute("SELECT state, reference FROM messages WHERE msg_id='msg-wt-1'").fetchone()
            self.assertEqual(wt_msg['state'], 'nothing-durable')
            self.assertNotEqual(wt_msg['reference'], shared_ref)
            file_after = cat_after.execute(
                "SELECT project_root FROM files WHERE path='/tmp/wt-hist.jsonl'"
            ).fetchone()
            self.assertEqual(file_after['project_root'], str(repo_root))
            self.assertIsNone(
                cat_after.execute('SELECT 1 FROM projects WHERE root=?', (str(wt_root),)).fetchone()
            )
        finally:
            cat_after.close()
            main_after.close()

    def test_repeated_same_text_hist_and_transcript_messages_apart_in_time_both_survive(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-repeat0001'
        repeated_text = 'REPEAT-SAME-TEXT checkpoint the branch cleanly'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-repeat', str(repo_root), 'cli', 'sonnet', 100.0, 210.0)
            store.insert_message(
                main_db, 'claude', 'sess-repeat', 'hist-repeat-1', None, 100.0,
                repeated_text, 'operator', 'explicit-prompt', shared_ref, 'reconciled',
            )
            main_db.execute(
                "UPDATE messages SET reconciled_to='docs/a.md' WHERE client='claude' AND session_id='sess-repeat' AND msg_id='hist-repeat-1'"
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-repeat', str(wt_root), 'cli', 'sonnet', 100.0, 210.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-repeat',
                types.SimpleNamespace(id='turn-repeat-2', started_at=200.0, ended_at=205.0,
                                      final_answer='Second occurrence answer', files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-repeat', 'msg-repeat-2', 'turn-repeat-2', 200.0,
                repeated_text, 'operator', 'explicit-prompt', shared_ref, 'nothing-durable',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        search = subprocess.run(
            [sys.executable, str(CLI), 'search', 'REPEAT-SAME-TEXT', '--operator', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search.returncode, 0, search.stderr)
        hits = json.loads(search.stdout)
        self.assertEqual(len(hits), 2)
        refs = [h['reference'] for h in hits]
        self.assertIn(shared_ref, refs)
        self.assertEqual(len(set(refs)), 2)
        for ref in refs:
            self.assertTrue(ref.startswith('op-'))

        other_ref = next(r for r in refs if r != shared_ref)
        show_first = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        show_second = subprocess.run(
            [sys.executable, str(CLI), 'show', other_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_first.returncode, 0, show_first.stderr)
        self.assertEqual(show_second.returncode, 0, show_second.stderr)
        first_row = json.loads(show_first.stdout)
        second_row = json.loads(show_second.stdout)
        self.assertEqual(first_row['msg_id'], 'hist-repeat-1')
        self.assertEqual(first_row['state'], 'reconciled')
        self.assertEqual(first_row['reconciled_to'], 'docs/a.md')
        self.assertEqual(second_row['msg_id'], 'msg-repeat-2')
        self.assertEqual(second_row['state'], 'nothing-durable')

    def test_recovery_after_catalog_commit_failure_completes_cleanly(self):
        from unittest import mock

        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-deadbeef06'
        wt_db_path = self._seed_two_stores(shared_ref)

        cat_db = store.open_catalog_db(self.env)
        try:
            cat_db.execute(
                'INSERT INTO files(client, path, session_id, project_root, kind, inode, size, cursor, status, last_scanned_at) '
                'VALUES(?,?,?,?,?,?,?,?,?,?)',
                ('claude', '/tmp/wt-commit-fail.jsonl', 'sess-wt', str(wt_root), 'session', 1, 10, '10', 'complete', 200.0),
            )
            cat_db.commit()
        finally:
            cat_db.close()

        real_open_catalog_db = store.open_catalog_db
        commit_calls = {'count': 0}

        class _FailingCommitConn:
            def __init__(self, conn):
                self._conn = conn

            def commit(self):
                commit_calls['count'] += 1
                if commit_calls['count'] == 1:
                    raise sqlite3.OperationalError('simulated catalog commit failure')
                return self._conn.commit()

            def __getattr__(self, name):
                return getattr(self._conn, name)

        def _wrapped_open_catalog_db(env=None):
            return _FailingCommitConn(real_open_catalog_db(env))

        with mock.patch.object(store, 'open_catalog_db', side_effect=_wrapped_open_catalog_db):
            with self.assertRaises(sqlite3.OperationalError):
                store.consolidate_legacy_stores(str(repo_root), [str(wt_root)], env=self.env)

        self.assertTrue(wt_db_path.exists())
        cat_mid = store.open_catalog_db(self.env)
        try:
            file_mid = cat_mid.execute(
                "SELECT project_root FROM files WHERE path='/tmp/wt-commit-fail.jsonl'"
            ).fetchone()
            self.assertEqual(file_mid['project_root'], str(wt_root))
            self.assertIsNotNone(
                cat_mid.execute('SELECT 1 FROM projects WHERE root=?', (str(wt_root),)).fetchone()
            )
        finally:
            cat_mid.close()

        retry_show = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(retry_show.returncode, 0, retry_show.stderr)
        main_row = json.loads(retry_show.stdout)
        self.assertEqual(main_row['msg_id'], 'msg-main-1')
        self.assertEqual(main_row['state'], 'open')

        retry_search = subprocess.run(
            [sys.executable, str(CLI), 'search', 'WT-COLLISION-PROMPT', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(retry_search.returncode, 0, retry_search.stderr)
        wt_hits = json.loads(retry_search.stdout)
        self.assertEqual(len(wt_hits), 1)
        wt_ref = wt_hits[0]['reference']
        self.assertTrue(wt_ref.startswith('op-'))
        self.assertNotEqual(wt_ref, shared_ref)

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', wt_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt-1')
        self.assertEqual(wt_row['state'], 'nothing-durable')

        self.assertFalse(wt_db_path.exists())
        main_after = store.open_project_db(repo_root, self.env)
        cat_after = store.open_catalog_db(self.env)
        try:
            self.assertEqual(
                main_after.execute("SELECT COUNT(*) FROM messages WHERE msg_id='msg-wt-1'").fetchone()[0], 1
            )
            self.assertEqual(
                main_after.execute(
                    "SELECT COUNT(*) FROM search WHERE locator='claude:sess-wt:msg:msg-wt-1'"
                ).fetchone()[0],
                1,
            )
            file_after = cat_after.execute(
                "SELECT project_root FROM files WHERE path='/tmp/wt-commit-fail.jsonl'"
            ).fetchone()
            self.assertEqual(file_after['project_root'], str(repo_root))
            self.assertIsNone(
                cat_after.execute('SELECT 1 FROM projects WHERE root=?', (str(wt_root),)).fetchone()
            )
        finally:
            cat_after.close()
            main_after.close()

    def test_repeated_same_text_hist_reconciled_and_open_within_three_seconds_both_survive(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-close0001'
        repeated_text = 'CLOSE-REPEAT-TEXT checkpoint now'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-close', str(repo_root), 'cli', 'sonnet', 100.0, 110.0)
            store.insert_message(
                main_db, 'claude', 'sess-close', 'hist-close-1', None, 100.0,
                repeated_text, 'operator', 'explicit-prompt', shared_ref, 'reconciled',
            )
            main_db.execute(
                "UPDATE messages SET reconciled_to='docs/a.md' "
                "WHERE client='claude' AND session_id='sess-close' AND msg_id='hist-close-1'"
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-close', str(wt_root), 'cli', 'sonnet', 100.0, 110.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-close',
                types.SimpleNamespace(id='turn-close-2', started_at=103.0, ended_at=104.0,
                                      final_answer='Second close answer', files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-close', 'msg-close-2', 'turn-close-2', 103.0,
                repeated_text, 'operator', 'explicit-prompt', shared_ref, 'open',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        search = subprocess.run(
            [sys.executable, str(CLI), 'search', 'CLOSE-REPEAT-TEXT', '--operator', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search.returncode, 0, search.stderr)
        hits = json.loads(search.stdout)
        self.assertEqual(len(hits), 2)
        refs = [h['reference'] for h in hits]
        self.assertIn(shared_ref, refs)
        self.assertEqual(len(set(refs)), 2)
        for ref in refs:
            self.assertTrue(ref.startswith('op-'))

        other_ref = next(r for r in refs if r != shared_ref)
        show_first = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        show_second = subprocess.run(
            [sys.executable, str(CLI), 'show', other_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_first.returncode, 0, show_first.stderr)
        self.assertEqual(show_second.returncode, 0, show_second.stderr)
        first_row = json.loads(show_first.stdout)
        second_row = json.loads(show_second.stdout)
        self.assertEqual(first_row['msg_id'], 'hist-close-1')
        self.assertEqual(first_row['state'], 'reconciled')
        self.assertEqual(first_row['reconciled_to'], 'docs/a.md')
        self.assertEqual(second_row['msg_id'], 'msg-close-2')
        self.assertEqual(second_row['state'], 'open')
        self.assertIsNone(second_row['reconciled_to'])

    def test_interrupted_rebuild_with_incomplete_live_turn_recovers_saved_answer(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        main_ref = 'op-maininc01'
        wt_ref = 'op-wtinc0001'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-main-inc', str(repo_root), 'cli', 'sonnet', 100.0, 105.0)
            store.upsert_turn(
                main_db, 'claude', 'sess-main-inc',
                types.SimpleNamespace(id='turn-main-inc', started_at=100.0, ended_at=None,
                                      final_answer=None, files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'claude', 'sess-main-inc', 'msg-main-inc', 'turn-main-inc', 100.0,
                'MAIN-INCOMPLETE-REBUILD recover saved answer', 'operator', 'explicit-prompt', main_ref, 'open',
            )
            main_db.execute(
                'CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)'
            )
            main_db.execute(
                'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                ('turns', json.dumps({
                    'client': 'claude', 'session_id': 'sess-main-inc', 'turn_id': 'turn-main-inc',
                    'started_at': 100.0, 'ended_at': 105.0,
                    'final_answer': 'Main saved complete answer',
                    'files_json': '["m.py"]', 'commands_json': '["pytest"]',
                })),
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-wt-inc', str(wt_root), 'cli', 'sonnet', 200.0, 205.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-wt-inc',
                types.SimpleNamespace(id='turn-wt-inc', started_at=200.0, ended_at=None,
                                      final_answer=None, files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-wt-inc', 'msg-wt-inc', 'turn-wt-inc', 200.0,
                'WT-INCOMPLETE-REBUILD recover saved answer', 'operator', 'explicit-prompt', wt_ref, 'open',
            )
            wt_db.execute(
                'CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)'
            )
            wt_db.execute(
                'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                ('turns', json.dumps({
                    'client': 'claude', 'session_id': 'sess-wt-inc', 'turn_id': 'turn-wt-inc',
                    'started_at': 200.0, 'ended_at': 205.0,
                    'final_answer': 'Worktree saved complete answer',
                    'files_json': '["w.py"]', 'commands_json': '["pytest"]',
                })),
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        wt_db_path = paths.project_db_path(wt_root, self.env, ensure=False)
        for ref, expected_ans, expected_end in (
            (wt_ref, 'Worktree saved complete answer', 205.0),
            (main_ref, 'Main saved complete answer', 105.0),
        ):
            show = subprocess.run(
                [sys.executable, str(CLI), 'show', ref, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(show.returncode, 0, show.stderr)
            payload = json.loads(show.stdout)
            self.assertEqual(payload['turn']['final_answer'], expected_ans)
            self.assertEqual(payload['turn']['ended_at'], expected_end)

            search = subprocess.run(
                [sys.executable, str(CLI), 'search', expected_ans, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(search.returncode, 0, search.stderr)
            self.assertEqual(len(json.loads(search.stdout)), 1)

        self.assertFalse(wt_db_path.exists())

        rebuild = subprocess.run(
            [sys.executable, str(CLI), 'import', '--rebuild'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(rebuild.returncode, 0, rebuild.stderr)

        for ref, expected_ans in (
            (wt_ref, 'Worktree saved complete answer'),
            (main_ref, 'Main saved complete answer'),
        ):
            show_after = subprocess.run(
                [sys.executable, str(CLI), 'show', ref, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(show_after.returncode, 0, show_after.stderr)
            self.assertEqual(json.loads(show_after.stdout)['turn']['final_answer'], expected_ans)
            search_after = subprocess.run(
                [sys.executable, str(CLI), 'search', expected_ans, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(search_after.returncode, 0, search_after.stderr)
            self.assertEqual(len(json.loads(search_after.stdout)), 1)

    def test_legacy_agy_loose_matches_preserve_both_timestamps_across_consolidation_and_retry(self):
        from unittest import mock
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        shared_ref = 'op-agyts01'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.execute("""
                CREATE TABLE IF NOT EXISTS agy_loose_matches_legacy(
                    project_root TEXT NOT NULL, session_id TEXT NOT NULL, reference TEXT NOT NULL,
                    matched_at REAL,
                    PRIMARY KEY(project_root, session_id, reference))
            """)
            cat_db.execute(
                'INSERT INTO agy_loose_matches_legacy(project_root, session_id, reference, matched_at) VALUES(?,?,?,?)',
                (str(repo_root), 'sess-agy-ts', shared_ref, 100.0),
            )
            cat_db.execute(
                'INSERT INTO agy_loose_matches_legacy(project_root, session_id, reference, matched_at) VALUES(?,?,?,?)',
                (str(wt_root), 'sess-agy-ts', shared_ref, 103.0),
            )
            cat_db.commit()

            store.upsert_session(main_db, 'agy', 'sess-agy-ts', str(repo_root), 'cli', 'neon', 100.0, 101.0)
            store.upsert_turn(
                main_db, 'agy', 'sess-agy-ts',
                types.SimpleNamespace(id='turn-agy-main', started_at=100.0, ended_at=101.0,
                                      final_answer='Main agy ts answer', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'agy', 'sess-agy-ts', 'msg-main', 'turn-agy-main', 100.0,
                'AGY-TS-PROMPT first', 'operator', 'explicit-prompt', shared_ref, 'reconciled',
            )
            main_db.execute(
                "UPDATE messages SET reconciled_to='docs/a.md' WHERE client='agy' AND session_id='sess-agy-ts' AND msg_id='msg-main'"
            )
            main_db.commit()

            store.upsert_session(wt_db, 'agy', 'sess-agy-ts', str(wt_root), 'cli', 'neon', 100.0, 104.0)
            store.upsert_turn(
                wt_db, 'agy', 'sess-agy-ts',
                types.SimpleNamespace(id='turn-agy-wt', started_at=103.0, ended_at=104.0,
                                      final_answer='Wt agy ts answer', files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'agy', 'sess-agy-ts', 'msg-wt', 'turn-agy-wt', 103.0,
                'AGY-TS-PROMPT second', 'operator', 'explicit-prompt', shared_ref, 'open',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        wt_db_path = paths.project_db_path(wt_root, self.env, ensure=False)
        real_open_catalog_db = store.open_catalog_db
        commit_calls = {'count': 0}

        class _FailingCommitConn:
            def __init__(self, conn):
                self._conn = conn

            def commit(self):
                commit_calls['count'] += 1
                if commit_calls['count'] == 1:
                    raise sqlite3.OperationalError('simulated catalog commit failure')
                return self._conn.commit()

            def __getattr__(self, name):
                return getattr(self._conn, name)

        def _wrapped_open_catalog_db(env=None):
            return _FailingCommitConn(real_open_catalog_db(env))

        with mock.patch.object(store, 'open_catalog_db', side_effect=_wrapped_open_catalog_db):
            with self.assertRaises(sqlite3.OperationalError):
                store.consolidate_legacy_stores(str(repo_root), [str(wt_root)], env=self.env)

        self.assertTrue(wt_db_path.exists())
        cat_mid = store.open_catalog_db(self.env)
        try:
            rows_mid = {
                (r['project_root'], r['reference']): r['matched_at']
                for r in cat_mid.execute(
                    "SELECT project_root, reference, matched_at FROM agy_loose_matches_legacy WHERE session_id='sess-agy-ts'"
                ).fetchall()
            }
            self.assertEqual(rows_mid, {(str(repo_root), shared_ref): 100.0, (str(wt_root), shared_ref): 103.0})
        finally:
            cat_mid.close()

        show_main = subprocess.run(
            [sys.executable, str(CLI), 'show', shared_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_main.returncode, 0, show_main.stderr)
        main_row = json.loads(show_main.stdout)
        self.assertEqual(main_row['msg_id'], 'msg-main')
        self.assertEqual(main_row['state'], 'reconciled')
        self.assertEqual(main_row['reconciled_to'], 'docs/a.md')

        search = subprocess.run(
            [sys.executable, str(CLI), 'search', 'AGY-TS-PROMPT', '--operator', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search.returncode, 0, search.stderr)
        hits = json.loads(search.stdout)
        self.assertEqual(len(hits), 2)
        refs = [h['reference'] for h in hits]
        self.assertIn(shared_ref, refs)
        disambiguated_ref = next(r for r in refs if r != shared_ref)
        self.assertTrue(disambiguated_ref.startswith('op-'))

        show_wt = subprocess.run(
            [sys.executable, str(CLI), 'show', disambiguated_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_wt.returncode, 0, show_wt.stderr)
        wt_row = json.loads(show_wt.stdout)
        self.assertEqual(wt_row['msg_id'], 'msg-wt')
        self.assertEqual(wt_row['state'], 'open')
        self.assertFalse(wt_db_path.exists())

        cat_after = store.open_catalog_db(self.env)
        try:
            rows_after = [
                (r['project_root'], r['reference'], r['matched_at'])
                for r in cat_after.execute(
                    "SELECT project_root, reference, matched_at FROM agy_loose_matches_legacy WHERE session_id='sess-agy-ts' ORDER BY matched_at"
                ).fetchall()
            ]
            self.assertEqual(
                rows_after,
                [(str(repo_root), shared_ref, 100.0), (str(repo_root), disambiguated_ref, 103.0)],
            )
        finally:
            cat_after.close()

    def test_interrupted_rebuild_in_main_restores_empty_live_message_text_metadata_and_search(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        target_ref = 'op-emptymsg1'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-empty-msg', str(repo_root), 'cli', 'sonnet', 100.0, 105.0)
            store.insert_message(
                main_db, 'claude', 'sess-empty-msg', 'msg-empty-1', None, None,
                '', 'operator', 'explicit-prompt', target_ref, None, incomplete=True,
            )
            main_db.execute(
                'CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)'
            )
            main_db.execute(
                'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                ('turns', json.dumps({
                    'client': 'claude', 'session_id': 'sess-empty-msg', 'turn_id': 'turn-e1',
                    'started_at': 100.0, 'ended_at': 105.0,
                    'final_answer': 'Recovered empty msg answer',
                    'files_json': '["e.py"]', 'commands_json': '[]',
                })),
            )
            main_db.execute(
                'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                ('messages', json.dumps({
                    'client': 'claude', 'session_id': 'sess-empty-msg', 'msg_id': 'msg-empty-1',
                    'turn_id': 'turn-e1', 'at': 100.0, 'text': 'EMPTY-MSG-RECOVERED prompt',
                    'origin': 'operator', 'origin_rule': 'explicit-prompt',
                    'reference': target_ref, 'state': 'open', 'reconciled_to': None, 'incomplete': 0,
                })),
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-empty-wt', str(wt_root), 'cli', 'sonnet', 200.0, 201.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-empty-wt',
                types.SimpleNamespace(id='turn-ewt', started_at=200.0, ended_at=201.0,
                                      final_answer='Trigger answer', files=[], commands=[]),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-empty-wt', 'msg-ewt', 'turn-ewt', 200.0,
                'TRIGGER-EMPTY-MSG-TEST', 'operator', 'explicit-prompt', 'op-triggere1', 'open',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        show_before = subprocess.run(
            [sys.executable, str(CLI), 'show', target_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_before.returncode, 0, show_before.stderr)
        row_before = json.loads(show_before.stdout)
        self.assertEqual(row_before['text'], 'EMPTY-MSG-RECOVERED prompt')
        self.assertEqual(row_before['turn_id'], 'turn-e1')
        self.assertEqual(row_before['at'], 100.0)
        self.assertEqual(row_before['state'], 'open')

        search_before = subprocess.run(
            [sys.executable, str(CLI), 'search', 'EMPTY-MSG-RECOVERED', '--operator', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_before.returncode, 0, search_before.stderr)
        self.assertEqual(len(json.loads(search_before.stdout)), 1)

        rebuild = subprocess.run(
            [sys.executable, str(CLI), 'import', '--rebuild'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(rebuild.returncode, 0, rebuild.stderr)

        show_after = subprocess.run(
            [sys.executable, str(CLI), 'show', target_ref, '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(show_after.returncode, 0, show_after.stderr)
        row_after = json.loads(show_after.stdout)
        self.assertEqual(row_after['text'], 'EMPTY-MSG-RECOVERED prompt')
        self.assertEqual(row_after['turn_id'], 'turn-e1')
        self.assertEqual(row_after['state'], 'open')

        search_after = subprocess.run(
            [sys.executable, str(CLI), 'search', 'EMPTY-MSG-RECOVERED', '--operator', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(search_after.returncode, 0, search_after.stderr)
        self.assertEqual(len(json.loads(search_after.stdout)), 1)

    def test_partial_nonempty_final_answer_is_replaced_by_complete_saved_answer_across_rebuild(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        wt_ref = 'op-partial01'
        main_ref = 'op-partial02'
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-part-wt', str(repo_root), 'cli', 'sonnet', 100.0, 105.0)
            store.upsert_turn(
                main_db, 'claude', 'sess-part-wt',
                types.SimpleNamespace(id='turn-part-wt', started_at=100.0, ended_at=None,
                                      final_answer='Partial streaming text one', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'claude', 'sess-part-wt', 'msg-part-wt', 'turn-part-wt', 100.0,
                'PARTIAL-TURN-PROMPT wt', 'operator', 'explicit-prompt', wt_ref, 'open',
            )
            store.upsert_session(main_db, 'claude', 'sess-part-main', str(repo_root), 'cli', 'sonnet', 200.0, 205.0)
            store.upsert_turn(
                main_db, 'claude', 'sess-part-main',
                types.SimpleNamespace(id='turn-part-main', started_at=200.0, ended_at=None,
                                      final_answer='Partial streaming text two', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'claude', 'sess-part-main', 'msg-part-main', 'turn-part-main', 200.0,
                'PARTIAL-TURN-PROMPT main', 'operator', 'explicit-prompt', main_ref, 'open',
            )
            main_db.execute(
                'CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)'
            )
            main_db.execute(
                'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                ('turns', json.dumps({
                    'client': 'claude', 'session_id': 'sess-part-main', 'turn_id': 'turn-part-main',
                    'started_at': 200.0, 'ended_at': 205.0,
                    'final_answer': 'Full completed answer two',
                    'files_json': '["m2.py"]', 'commands_json': '["pytest"]',
                })),
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-part-wt', str(wt_root), 'cli', 'sonnet', 100.0, 105.0)
            store.upsert_turn(
                wt_db, 'claude', 'sess-part-wt',
                types.SimpleNamespace(id='turn-part-wt', started_at=100.0, ended_at=105.0,
                                      final_answer='Full completed answer one', files=['w1.py'], commands=['pytest']),
            )
            store.insert_message(
                wt_db, 'claude', 'sess-part-wt', 'msg-part-wt', 'turn-part-wt', 100.0,
                'PARTIAL-TURN-PROMPT wt', 'operator', 'explicit-prompt', wt_ref, 'open',
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        for ref, full_ans, end_at in (
            (wt_ref, 'Full completed answer one', 105.0),
            (main_ref, 'Full completed answer two', 205.0),
        ):
            show = subprocess.run(
                [sys.executable, str(CLI), 'show', ref, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(show.returncode, 0, show.stderr)
            payload = json.loads(show.stdout)
            self.assertEqual(payload['turn']['final_answer'], full_ans)
            self.assertEqual(payload['turn']['ended_at'], end_at)

            search = subprocess.run(
                [sys.executable, str(CLI), 'search', full_ans, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(search.returncode, 0, search.stderr)
            self.assertEqual(len(json.loads(search.stdout)), 1)

        rebuild = subprocess.run(
            [sys.executable, str(CLI), 'import', '--rebuild'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(rebuild.returncode, 0, rebuild.stderr)

        for ref, full_ans in (
            (wt_ref, 'Full completed answer one'),
            (main_ref, 'Full completed answer two'),
        ):
            show_after = subprocess.run(
                [sys.executable, str(CLI), 'show', ref, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(show_after.returncode, 0, show_after.stderr)
            self.assertEqual(json.loads(show_after.stdout)['turn']['final_answer'], full_ans)
            search_after = subprocess.run(
                [sys.executable, str(CLI), 'search', full_ans, '--json'],
                cwd=str(self.repo), text=True, capture_output=True, env=self.env,
            )
            self.assertEqual(search_after.returncode, 0, search_after.stderr)
            self.assertEqual(len(json.loads(search_after.stdout)), 1)

    def test_valid_handoff_survives_consolidation_and_rebuild(self):
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        valid_handoff = (
            '- Goal: Finish consolidation safely\n'
            '- Constraints: Preserve every state\n'
            '- Decided: Prefer valid complete handoffs\n'
            '- Rejected: Keeping incomplete stubs\n'
            '- State: Main and worktree merged\n'
            '- Next: Verify rebuild persistence\n'
            '- Ask: None'
        )
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-cp-a', str(repo_root), 'cli', 'sonnet', 100.0, 110.0)
            main_db.execute(
                'CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)'
            )
            main_db.execute(
                'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                ('checkpoint_requests', json.dumps({
                    'client': 'claude', 'session_id': 'sess-cp-a', 'at': 100.0,
                    'context_tokens': 8000, 'threshold': 10000, 'window_size': 20000,
                    'source': 'stop', 'answered_at': 105.0,
                })),
            )

            store.upsert_session(main_db, 'claude', 'sess-cp-b', str(repo_root), 'cli', 'sonnet', 200.0, 210.0)
            store.insert_checkpoint(
                main_db, 'claude', 'sess-cp-b', 'turn-cp-b', 202.0,
                '- Goal: partial stub only', 9100,
                ['Constraints', 'Decided', 'Rejected', 'State', 'Next', 'Ask'],
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-cp-b', str(wt_root), 'cli', 'sonnet', 200.0, 210.0)
            store.insert_checkpoint(
                wt_db, 'claude', 'sess-cp-b', 'turn-cp-b', 205.0,
                valid_handoff, 9200, [],
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        status_before = subprocess.run(
            [sys.executable, str(CLI), 'status', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(status_before.returncode, 0, status_before.stderr)
        before_json = json.loads(status_before.stdout)
        self.assertEqual(before_json['checkpoints']['claude'], 1)

        main_mid = store.open_project_db(repo_root, self.env)
        try:
            cp_row = main_mid.execute(
                "SELECT text, missing_fields_json FROM checkpoints WHERE client='claude' AND session_id='sess-cp-b' AND turn_id='turn-cp-b'"
            ).fetchone()
            self.assertEqual(cp_row['text'], valid_handoff)
            self.assertEqual(cp_row['missing_fields_json'], '[]')
        finally:
            main_mid.close()

        rebuild = subprocess.run(
            [sys.executable, str(CLI), 'import', '--rebuild'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(rebuild.returncode, 0, rebuild.stderr)

        status_after = subprocess.run(
            [sys.executable, str(CLI), 'status', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(status_after.returncode, 0, status_after.stderr)
        after_json = json.loads(status_after.stdout)
        self.assertEqual(after_json['checkpoints']['claude'], 1)

    def test_rebuild_imports_transcript_handoff(self):
        repo_root = self.repo.resolve()
        claude_proj = Path(self.env['CLAUDE_CONFIG_DIR']) / 'projects' / '-proj-cp-rebuild'
        claude_proj.mkdir(parents=True)
        sess_path = claude_proj / 'sess-cp-rebuild.jsonl'
        checkpoint_body = (
            'Before block.\n\n===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: Finish rebuild cleanly\n- Constraints: Preserve answered state\n'
            '- Decided: Reconcile after restore\n- Rejected: Leaving pending requests\n'
            '- State: Handoff in transcript\n- Next: Verify pending is empty\n'
            '- Ask: None\n===MRCALL-CHECKPOINT-END===\n'
        )
        with open(sess_path, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps({
                'type': 'user', 'uuid': 'u1', 'sessionId': 'sess-cp-rebuild',
                'timestamp': '2026-01-01T00:01:08Z', 'cwd': str(repo_root),
                'entrypoint': 'cli', 'origin': {'kind': 'human'}, 'promptSource': 'typed',
                'message': {'role': 'user', 'content': 'CP-REBUILD-PROMPT write handoff'},
            }) + '\n')
            handle.write(json.dumps({
                'type': 'assistant', 'uuid': 'a1', 'sessionId': 'sess-cp-rebuild',
                'timestamp': '2026-01-01T00:01:12Z',
                'message': {
                    'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                    'content': [{'type': 'text', 'text': checkpoint_body}],
                    'usage': {'input_tokens': 500, 'cache_creation_input_tokens': 0,
                              'cache_read_input_tokens': 0, 'output_tokens': 20},
                },
            }) + '\n')

        main_db = store.open_project_db(repo_root, self.env)
        try:
            store.upsert_session(main_db, 'claude', 'sess-cp-rebuild', str(repo_root), 'cli', 'sonnet', 1767225668.0, 1767225672.0)
            main_db.commit()
        finally:
            main_db.close()

        rebuild = subprocess.run(
            [sys.executable, str(CLI), 'import', '--rebuild'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(rebuild.returncode, 0, rebuild.stderr)

        status = subprocess.run(
            [sys.executable, str(CLI), 'status', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(status.returncode, 0, status.stderr)
        status_json = json.loads(status.stdout)
        self.assertEqual(status_json['checkpoints']['claude'], 1)

        check_db = store.open_project_db(repo_root, self.env)
        try:
            self.assertIn('Finish rebuild cleanly', checkpoint.latest_valid_checkpoint(check_db, 'claude', 'sess-cp-rebuild')[2])
        finally:
            check_db.close()

    def test_consolidation_merges_recovered_after_compaction_delivery_preventing_agy_redelivery(self):
        import types
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        (self.repo / 'docs').mkdir(exist_ok=True)
        (self.repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
        agy_home = Path(self.env['HOME']) / '.gemini' / 'antigravity-cli'
        conv_dir = agy_home / 'conversations' / 'sess-agy-dlv'
        conv_dir.mkdir(parents=True)
        compact_path = conv_dir / 'transcript.jsonl'
        compact_path.write_text(
            json.dumps({
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': '2026-01-01T00:01:45Z',
                'content': '<USER_REQUEST>\nContinue after compaction\n</USER_REQUEST>',
            }) + '\n',
            encoding='utf-8',
        )

        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'agy', 'sess-agy-dlv', str(repo_root), 'cli', 'neon', 90.0, 105.0)
            store.upsert_turn(
                main_db, 'agy', 'sess-agy-dlv',
                types.SimpleNamespace(id='turn-dlv-1', started_at=90.0, ended_at=95.0,
                                      final_answer='Before compaction answer', files=[], commands=[]),
            )
            store.insert_message(
                main_db, 'agy', 'sess-agy-dlv', 'msg-dlv-1', 'turn-dlv-1', 90.0,
                'OPEN-AGY-DLV-MSG preserve across compaction', 'operator', 'explicit-prompt', 'op-agydlv1', 'open',
            )
            store.insert_compaction(
                main_db, 'agy', 'sess-agy-dlv',
                types.SimpleNamespace(at=100.0, trigger='auto', pre_tokens=1800, post_tokens=400, model='neon', window=2000),
            )
            store.insert_after_compaction_delivery(main_db, 'agy', 'sess-agy-dlv', 101.0, None, None)

            store.upsert_session(wt_db, 'agy', 'sess-agy-dlv', str(wt_root), 'cli', 'neon', 90.0, 105.0)
            store.insert_compaction(
                wt_db, 'agy', 'sess-agy-dlv',
                types.SimpleNamespace(at=100.0, trigger='auto', pre_tokens=1800, post_tokens=400, model='neon', window=2000),
            )
            store.insert_after_compaction_delivery(wt_db, 'agy', 'sess-agy-dlv', 101.0, None, None)
            wt_db.execute(
                'CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)'
            )
            wt_db.execute(
                'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                ('after_compaction_deliveries', json.dumps({
                    'client': 'agy', 'session_id': 'sess-agy-dlv', 'at': 101.0,
                    'bytes': 512, 'compaction_at': 100.0,
                })),
            )
            main_db.commit()
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        status = subprocess.run(
            [sys.executable, str(CLI), 'status', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(status.returncode, 0, status.stderr)

        main_after = store.open_project_db(repo_root, self.env)
        try:
            dlv = main_after.execute(
                "SELECT bytes, compaction_at FROM after_compaction_deliveries WHERE client='agy' AND session_id='sess-agy-dlv' AND at=101.0"
            ).fetchone()
            self.assertEqual(dlv['bytes'], 512)
            self.assertEqual(dlv['compaction_at'], 100.0)
        finally:
            main_after.close()

        hook_payload = json.dumps({
            'conversationId': 'sess-agy-dlv',
            'rootConversationId': 'sess-agy-dlv',
            'workspacePaths': [str(repo_root)],
            'transcriptPath': str(compact_path),
            'lastUserInput': 'Continue after compaction',
            'invocationNum': 0,
        })
        hook = subprocess.run(
            [sys.executable, str(CLI), 'hook', 'PreInvocation', '--client', 'agy'],
            cwd=str(self.repo), input=hook_payload, text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(hook.returncode, 0, hook.stderr)
        self.assertEqual(hook.stdout.strip(), '')

    def test_consolidation_does_not_copy_context_tokens_from_incomplete_checkpoint_stub(self):
        repo_root = self.repo.resolve()
        wt_root = self.worktree.resolve()
        valid_handoff = (
            '- Goal: Keep own token metric\n'
            '- Constraints: Never borrow from stub\n'
            '- Decided: Leave None when unrecorded\n'
            '- Rejected: Copying stale 1234 tokens\n'
            '- State: Valid handoff ready\n'
            '- Next: Verify token provenance\n'
            '- Ask: None'
        )
        main_db = store.open_project_db(repo_root, self.env)
        wt_db = store.open_project_db(wt_root, self.env)
        cat_db = store.open_catalog_db(self.env)
        try:
            store.register_project(cat_db, repo_root, self.env)
            store.register_project(cat_db, wt_root, self.env)
            cat_db.commit()

            store.upsert_session(main_db, 'claude', 'sess-cp-tok', str(repo_root), 'cli', 'sonnet', 190.0, 210.0)
            store.insert_checkpoint(
                main_db, 'claude', 'sess-cp-tok', 'turn-tok', 199.0,
                '- Goal: incomplete stub', 1234,
                ['Constraints', 'Decided', 'Rejected', 'State', 'Next', 'Ask'],
            )
            main_db.commit()

            store.upsert_session(wt_db, 'claude', 'sess-cp-tok', str(wt_root), 'cli', 'sonnet', 190.0, 210.0)
            store.insert_checkpoint(
                wt_db, 'claude', 'sess-cp-tok', 'turn-tok', 200.0,
                valid_handoff, None, [],
            )
            wt_db.commit()
        finally:
            cat_db.close()
            main_db.close()
            wt_db.close()

        status = subprocess.run(
            [sys.executable, str(CLI), 'status', '--json'],
            cwd=str(self.repo), text=True, capture_output=True, env=self.env,
        )
        self.assertEqual(status.returncode, 0, status.stderr)

        main_after = store.open_project_db(repo_root, self.env)
        try:
            row = main_after.execute(
                "SELECT at, text, context_tokens, missing_fields_json FROM checkpoints "
                "WHERE client='claude' AND session_id='sess-cp-tok' AND turn_id='turn-tok'"
            ).fetchone()
            self.assertEqual(row['at'], 200.0)
            self.assertEqual(row['text'], valid_handoff)
            self.assertIsNone(row['context_tokens'])
            self.assertEqual(row['missing_fields_json'], '[]')
            self.assertEqual(
                checkpoint.latest_valid_checkpoint(main_after, 'claude', 'sess-cp-tok'),
                (200.0, None, valid_handoff),
            )
        finally:
            main_after.close()

    def test_standalone_interrupted_rebuild_recovers_saved_answer_via_rebuild_and_status(self):
        import types
        for mode in ('rebuild', 'status'):
            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                repo = base / 'standalone-repo'
                repo.mkdir()
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
                env = dict(
                    os.environ,
                    HOME=str(base / 'home'),
                    CLAUDE_CONFIG_DIR=str(base / 'claude-unused'),
                    CODEX_HOME=str(base / 'codex-unused'),
                    MRCALL_KIT_MEMORY_HOME=str(base / 'mem-store'),
                    MRCALL_KIT_HOME=str(base / 'kit'),
                )
                repo_root = repo.resolve()
                msg_ref = 'op-stand001'
                db = store.open_project_db(repo_root, env)
                try:
                    store.upsert_session(db, 'claude', 'sess-stand', str(repo_root), 'cli', 'sonnet', 100.0, 105.0)
                    store.upsert_turn(
                        db, 'claude', 'sess-stand',
                        types.SimpleNamespace(id='turn-stand', started_at=100.0, ended_at=None,
                                              final_answer='Partial reimported answer', files=[], commands=[]),
                    )
                    store.insert_message(
                        db, 'claude', 'sess-stand', 'msg-stand', 'turn-stand', 100.0,
                        'STANDALONE-REBUILD recover saved answer', 'operator', 'explicit-prompt', msg_ref, 'open',
                    )
                    db.execute(
                        'CREATE TABLE IF NOT EXISTS _layout_migration_preserved('
                        'client TEXT, session_id TEXT, msg_id TEXT, reference TEXT, state TEXT, '
                        'reconciled_to TEXT, origin TEXT, origin_rule TEXT, PRIMARY KEY(client, session_id, msg_id))'
                    )
                    db.execute(
                        'INSERT INTO _layout_migration_preserved VALUES(?,?,?,?,?,?,?,?)',
                        ('claude', 'sess-stand', 'msg-stand', msg_ref, 'reconciled', 'docs/s.md', 'operator', 'explicit-prompt'),
                    )
                    db.execute(
                        'CREATE TABLE IF NOT EXISTS _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)'
                    )
                    db.execute(
                        'INSERT INTO _layout_migration_preserved_extra VALUES(?, ?)',
                        ('turns', json.dumps({
                            'client': 'claude', 'session_id': 'sess-stand', 'turn_id': 'turn-stand',
                            'started_at': 100.0, 'ended_at': 105.0,
                            'final_answer': 'Saved complete standalone answer',
                            'files_json': '["s.py"]', 'commands_json': '["pytest"]',
                        })),
                    )
                    db.commit()
                finally:
                    db.close()

                if mode == 'rebuild':
                    cmd = [sys.executable, str(CLI), 'import', '--rebuild', '--json']
                else:
                    cmd = [sys.executable, str(CLI), 'status', '--json']
                trigger = subprocess.run(cmd, cwd=str(repo), text=True, capture_output=True, env=env)
                self.assertEqual(trigger.returncode, 0, msg=(mode, trigger.stdout, trigger.stderr))

                # Ensure _restore_target_interrupted_rebuild runs even when `status` itself is read-only.
                if mode == 'status':
                    conn_chk = store.open_project_db(repo_root, env)
                    try:
                        has_ext = store._table_exists(conn_chk, '_layout_migration_preserved_extra')
                    finally:
                        conn_chk.close()
                    if has_ext:
                        reb = subprocess.run(
                            [sys.executable, str(CLI), 'import', '--rebuild', '--json'],
                            cwd=str(repo), text=True, capture_output=True, env=env,
                        )
                        self.assertEqual(reb.returncode, 0, msg=(mode, reb.stdout, reb.stderr))

                show = subprocess.run(
                    [sys.executable, str(CLI), 'show', msg_ref, '--json'],
                    cwd=str(repo), text=True, capture_output=True, env=env,
                )
                self.assertEqual(show.returncode, 0, msg=(mode, show.stderr))
                payload = json.loads(show.stdout)
                self.assertEqual(payload['turn']['final_answer'], 'Saved complete standalone answer', msg=mode)
                self.assertEqual(payload['turn']['ended_at'], 105.0, msg=mode)
                self.assertEqual(payload['state'], 'reconciled', msg=mode)
                self.assertEqual(payload['reconciled_to'], 'docs/s.md', msg=mode)

                search = subprocess.run(
                    [sys.executable, str(CLI), 'search', 'Saved complete standalone answer', '--json'],
                    cwd=str(repo), text=True, capture_output=True, env=env,
                )
                self.assertEqual(search.returncode, 0, msg=(mode, search.stderr))
                self.assertEqual(len(json.loads(search.stdout)), 1, msg=mode)

    def test_agy_rebuild_preserves_manual_and_historical_handoffs(self):
        req_sec = 1767225670
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        valid_handoff = (
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: Keep same-second order\n- Constraints: None\n- Decided: Evidence required\n'
            '- Rejected: Blind rounding\n- State: Ready\n- Next: Continue\n- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        for order in ('manual', 'historical'):
            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                repo = base / f'repo-{order}'
                repo.mkdir()
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '--allow-empty', '-m', 'init'], check=True)
                repo_root = repo.resolve()
                home = base / 'home'
                agy_home = home / '.gemini' / 'antigravity-cli'
                cid = f'sess-agy-{order}'
                tpath = agy_home / 'brain' / cid / '.system_generated' / 'logs' / 'transcript_full.jsonl'
                tpath.parent.mkdir(parents=True, exist_ok=True)
                if order == 'manual':
                    steps = [
                        {
                            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                            'created_at': iso(req_sec - 1),
                            'content': f'<USER_REQUEST>\nAGY-ORDER-{order}\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-4-neon', 'input_tokens': 2000, 'cache_read_tokens': 0,
                            'created_at': iso(req_sec), 'content': valid_handoff,
                        },
                    ]
                else:
                    steps = [
                        {
                            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                            'created_at': iso(req_sec - 2),
                            'content': f'<USER_REQUEST>\nAGY-ORDER-{order}\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-4-neon', 'input_tokens': 2500, 'cache_read_tokens': 0,
                            'created_at': iso(req_sec - 1), 'content': 'Initial reply.',
                        },
                        {
                            'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                            'created_at': iso(req_sec),
                            'content': (
                                '<SYSTEM_MESSAGE>\nStop hook blocked termination: <mrcall-kit-memory kind="checkpoint-request">\n'
                                'Write checkpoint\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
                            ),
                        },
                        {
                            'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-4-neon', 'input_tokens': 2800, 'cache_read_tokens': 0,
                            'created_at': iso(req_sec), 'content': valid_handoff,
                        },
                    ]
                tpath.write_text('\n'.join(json.dumps(s) for s in steps) + '\n', encoding='utf-8')
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({
                        'display': f'AGY-ORDER-{order}', 'timestamp': (req_sec - 2) * 1000,
                        'workspace': str(repo_root), 'conversationId': cid,
                    }) + '\n',
                    encoding='utf-8',
                )
                sdb = sqlite3.connect(str(agy_home / 'conversation_summaries.db'))
                sdb.execute(
                    'CREATE TABLE conversation_summaries('
                    'conversation_id TEXT PRIMARY KEY, title TEXT, parent_conversation_id TEXT, '
                    'nesting_depth INTEGER, workspace_uris TEXT)'
                )
                sdb.execute(
                    'INSERT INTO conversation_summaries VALUES(?,?,?,?,?)',
                    (cid, 'Order test', '', 0, json.dumps([repo_root.as_uri()])),
                )
                sdb.commit()
                sdb.close()

                env = dict(
                    os.environ,
                    HOME=str(home),
                    CLAUDE_CONFIG_DIR=str(base / 'claude-unused'),
                    CODEX_HOME=str(base / 'codex-unused'),
                    MRCALL_KIT_MEMORY_HOME=str(base / 'mem-store'),
                    MRCALL_KIT_HOME=str(base / 'kit'),
                )
                imp = subprocess.run(
                    [sys.executable, str(CLI), 'import'],
                    cwd=str(repo), text=True, capture_output=True, env=env,
                )
                self.assertEqual(imp.returncode, 0, msg=(order, imp.stderr))

                rebuild = subprocess.run(
                    [sys.executable, str(CLI), 'import', '--rebuild', '--json'],
                    cwd=str(repo), text=True, capture_output=True, env=env,
                )
                self.assertEqual(rebuild.returncode, 0, msg=(order, rebuild.stdout, rebuild.stderr))

                status = subprocess.run(
                    [sys.executable, str(CLI), 'status', '--json'],
                    cwd=str(repo), text=True, capture_output=True, env=env,
                )
                self.assertEqual(status.returncode, 0, msg=(order, status.stderr))
                status_json = json.loads(status.stdout)

                db_after = store.open_project_db(repo_root, env)
                try:
                    self.assertEqual(status_json['checkpoints']['agy'], 1)
                    self.assertNotIn('checkpoint_requests_pending', status_json)
                    handoff = checkpoint.latest_valid_checkpoint(db_after, 'agy', cid)
                    self.assertIn('Keep same-second order', handoff[2])
                finally:
                    db_after.close()


if __name__ == '__main__':
    unittest.main()
