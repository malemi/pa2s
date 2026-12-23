"""Tests for Antigravity CLI (`agy`) memory reader, importer, hooks, and slice integration."""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'shared'))

from memory import agy_reader, checkpoint, importer, match, origin, paths, register, slices, store  # noqa: E402
from memory.reader import session_file  # noqa: E402


def _init_summaries_db(agy_home: Path, rows, parents=()):
    db = agy_home / 'conversation_summaries.db'
    conn = sqlite3.connect(str(db))
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversation_summaries (
            conversation_id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            parent_conversation_id TEXT NOT NULL DEFAULT '',
            nesting_depth INTEGER NOT NULL DEFAULT 0,
            workspace_uris TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS conversation_parents (
            conversation_id TEXT PRIMARY KEY,
            parent_id TEXT NOT NULL
        );
    """)
    for row in rows:
        conn.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) '
            'VALUES(?,?,?,?,?)',
            row,
        )
    for cid, pid in parents:
        conn.execute('INSERT INTO conversation_parents(conversation_id, parent_id) VALUES(?,?)', (cid, pid))
    conn.commit()
    conn.close()


def _write_transcript(agy_home: Path, cid: str, steps: list[dict]) -> Path:
    path = agy_home / 'brain' / cid / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(s) + '\n' for s in steps), encoding='utf-8')
    return path


class AgyReaderAndIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / 'home'
        self.home.mkdir()
        self.kit_home = self.home / '.config' / 'mrcall-ai-kit'
        self.kit_home.mkdir(parents=True)
        self.agy_home = self.home / '.gemini' / 'antigravity-cli'
        self.agy_home.mkdir(parents=True)
        self.mem_home = self.base / 'mem-store'
        self.repo = self.base / 'repo'
        (self.repo / 'docs').mkdir(parents=True)
        (self.repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(self.repo), 'init', '-q'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.email', 'test@example.com'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.name', 'Test'], check=True)
        (self.repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(self.repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-q', '-m', 'init'], check=True)

        self.env = {
            'HOME': str(self.home),
            'MRCALL_KIT_HOME': str(self.kit_home),
            'MRCALL_KIT_MEMORY_HOME': str(self.mem_home),
            'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
        }
        isolated_keys = {
            'ANTIGRAVITY_CONVERSATION_ID', 'ANTIGRAVITY_ROOT_CONVERSATION_ID',
            'AGY_CLI_AUTO_COMPACT_OVERRIDE', 'MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS',
            'MRCALL_KIT_SESSION_MEMORY_AGY_HEADLESS_CHECKPOINT',
        }
        self._old_env = {k: os.environ.get(k) for k in set(self.env) | isolated_keys}
        for k in isolated_keys:
            os.environ.pop(k, None)
        for k, v in self.env.items():
            os.environ[k] = v
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_paths_follow_home_in_env(self):
        self.assertEqual(paths.agy_home(self.env), (self.home / '.gemini' / 'antigravity-cli').absolute())
        self.assertEqual(paths.agy_config_dir(self.env), (self.home / '.gemini' / 'config').absolute())

    def test_discover_excludes_subagents_and_refuses_symlinks(self):
        root_id = 'root-1111'
        sub1_id = 'sub-parent-col'
        sub2_id = 'sub-depth-col'
        sub3_id = 'sub-table-only'
        bad_id = 'bad-symlink'

        _init_summaries_db(
            self.agy_home,
            rows=[
                (root_id, 'Auto Generated Title', '', 0, json.dumps([f'file://{self.repo}'])),
                (sub1_id, 'Sub 1', root_id, 0, json.dumps([f'file://{self.repo}'])),
                (sub2_id, 'Sub 2', '', 1, json.dumps([f'file://{self.repo}'])),
                (sub3_id, 'Sub 3', '', 0, json.dumps([f'file://{self.repo}'])),
            ],
            parents=[(sub3_id, root_id)],
        )
        _write_transcript(self.agy_home, root_id, [])
        _write_transcript(self.agy_home, sub1_id, [])
        _write_transcript(self.agy_home, sub2_id, [])
        _write_transcript(self.agy_home, sub3_id, [])

        sym_logs = self.agy_home / 'brain' / bad_id / '.system_generated' / 'logs'
        sym_logs.mkdir(parents=True)
        real_target = self.base / 'external.jsonl'
        real_target.write_text('{}\n', encoding='utf-8')
        (sym_logs / 'transcript_full.jsonl').symlink_to(real_target)

        found = {f.session_id: f for f in agy_reader.discover_session_files(self.env)}
        self.assertIn(root_id, found)
        self.assertNotIn(sub1_id, found)
        self.assertNotIn(sub2_id, found)
        self.assertNotIn(sub3_id, found)
        self.assertEqual(found[root_id].working_dir, str(self.repo))
        self.assertIsNone(found[root_id].unreadable)
        self.assertEqual(found[bad_id].unreadable, 'ownership/type refused')

    def test_read_session_turns_tools_compaction_continuation_and_cursor_deadline(self):
        cid = 'sess-parse-01'
        steps = [
            {
                'step_index': 0,
                'source': 'USER_EXPLICIT',
                'type': 'USER_INPUT',
                'created_at': '2026-12-11T10:00:00Z',
                'content': '<USER_REQUEST>\nUpdate helper and check tests\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nclock\n</ADDITIONAL_METADATA>',
            },
            {
                'step_index': 1,
                'source': 'SYSTEM_SDK',
                'type': 'SYSTEM_MESSAGE',
                'created_at': '2026-12-11T10:00:01Z',
                'content': 'PreInvocation SDK note must be skipped',
            },
            {
                'step_index': 2,
                'source': 'MODEL',
                'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon-high',
                'input_tokens': 3000,
                'cache_read_tokens': 2000,
                'created_at': '2026-12-11T10:00:02Z',
                'tool_calls': [
                    {'name': 'read_file', 'args': {'Path': str(self.repo / 'README.md')}},
                    {'name': 'edit_file', 'args': {'Path': str(self.repo / 'app.py')}},
                    {'name': 'run_command', 'args': {'CommandLine': 'pytest -q'}},
                ],
                'content': 'Updated app.py and verified tests.',
            },
            {
                'step_index': 3,
                'source': 'SYSTEM',
                'type': 'CHECKPOINT',
                'input_tokens': 1200,
                'cache_read_tokens': 800,
                'created_at': '2026-12-11T10:00:05Z',
                'content': '# Resuming from a compaction\nSummary here.',
            },
            {
                'step_index': 4,
                'source': 'SYSTEM',
                'type': 'SYSTEM_MESSAGE',
                'created_at': '2026-12-11T10:00:06Z',
                'content': '<mrcall-kit-memory kind="checkpoint-request">\nContinue\n</mrcall-kit-memory>',
            },
            {
                'step_index': 5,
                'source': 'MODEL',
                'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon-high',
                'input_tokens': 1500,
                'cache_read_tokens': 1000,
                'created_at': '2026-12-11T10:00:07Z',
                'content': '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: a\n- Constraints: b\n- Decided: c\n- Rejected: d\n- State: e\n- Next: f\n- Ask: None\n===MRCALL-CHECKPOINT-END===',
            },
        ]
        tpath = _write_transcript(self.agy_home, cid, steps)
        # Interactive history + auto-title in sqlite (auto-title must NOT become session_name)
        _init_summaries_db(
            self.agy_home,
            rows=[(cid, 'Auto Title Ignore Me', '', 0, json.dumps([f'file://{self.repo}']))],
        )
        (self.agy_home / 'history.jsonl').write_text(
            json.dumps({'display': 'Update helper and check tests', 'timestamp': 1796983200000, 'workspace': str(self.repo)}) + '\n'
            + json.dumps({'display': 'Update helper and check tests', 'timestamp': 1796983200100, 'workspace': str(self.repo), 'conversationId': cid}) + '\n',
            encoding='utf-8',
        )
        entry = session_file(tpath, 'agy', cid)

        # Past deadline stops cleanly before scanning any record
        cut = agy_reader.read_session(entry, None, deadline=0.0)
        self.assertTrue(cut.incomplete)
        self.assertEqual(cut.messages, [])

        # Resume from incomplete cursor reads everything once
        full = agy_reader.read_session(entry, cut.cursor)
        self.assertFalse(full.incomplete)
        self.assertEqual([m.text for m in full.messages], [
            'Update helper and check tests',
            '<mrcall-kit-memory kind="checkpoint-request">\nContinue\n</mrcall-kit-memory>',
        ])
        self.assertEqual(len(full.turns), 2)
        self.assertEqual(full.turns[0].final_answer, 'Updated app.py and verified tests.')
        self.assertEqual(full.turns[0].files, [str(self.repo / 'app.py')])
        self.assertEqual(full.turns[0].commands, ['pytest -q'])
        self.assertIn('===MRCALL-CHECKPOINT-BEGIN===', full.turns[1].final_answer)
        self.assertEqual(len(full.compactions), 1)
        self.assertEqual(full.compactions[0].pre_tokens, 5000)
        self.assertEqual(full.compactions[0].post_tokens, 2000)
        self.assertEqual(agy_reader.session_meta(full.cursor), (str(self.repo), 'gemini-4-neon-high', 'cli'))
        self.assertIsNone(agy_reader.session_name(full.cursor))

        # Now operator runs /rename -> signature (both ints!) changes, and session_name returns it
        sig_before = agy_reader.session_signature(entry, self.env)
        self.assertIsInstance(sig_before[0], int)
        self.assertIsInstance(sig_before[1], int)
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': '/rename Agy Custom Sprint',
                'timestamp': 1796983210000,
                'workspace': str(self.repo),
                'conversationId': cid,
                'type': 'slash_command',
            }) + '\n')
        sig_after = agy_reader.session_signature(entry, self.env)
        self.assertNotEqual(sig_before, sig_after)
        renamed = agy_reader.read_session(entry, full.cursor)
        self.assertEqual(agy_reader.session_name(renamed.cursor), 'Agy Custom Sprint')

        # Prompt history deduped first double-write while keeping slash_command /rename
        prompts = list(agy_reader.read_prompt_history(self.env))
        self.assertEqual(len(prompts), 2)
        self.assertEqual(prompts[0].text, 'Update helper and check tests')
        self.assertEqual(prompts[0].session_id, cid)
        self.assertEqual(agy_reader.history_project(prompts[0]), str(self.repo))

    def test_pre_hook_activation_import_stores_messages_and_ignores_auto_title(self):
        cid = 'sess-prehook-import'
        _init_summaries_db(
            self.agy_home,
            rows=[(cid, 'Auto Title', '', 0, json.dumps([f'file://{self.repo}']))],
        )
        _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0,
                'source': 'USER_EXPLICIT',
                'type': 'USER_INPUT',
                'created_at': '2026-12-11T11:00:00Z',
                'content': '<USER_REQUEST>\nRemember architectural decision A42\n</USER_REQUEST>',
            },
            {
                'step_index': 1,
                'source': 'MODEL',
                'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon',
                'input_tokens': 100,
                'cache_read_tokens': 0,
                'created_at': '2026-12-11T11:00:02Z',
                'content': 'Noted A42.',
            },
        ])
        (self.agy_home / 'history.jsonl').write_text(
            json.dumps({'display': 'Remember architectural decision A42', 'timestamp': 1796986800000, 'workspace': str(self.repo)}) + '\n'
            + json.dumps({'display': 'Remember architectural decision A42', 'timestamp': 1796986800050, 'workspace': str(self.repo), 'conversationId': cid}) + '\n',
            encoding='utf-8',
        )
        self.assertFalse(register.any_registered())
        importer.import_project(self.repo, env=self.env, clients=['agy'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            msgs = conn.execute("SELECT text, origin FROM messages WHERE client='agy' AND session_id=?", (cid,)).fetchall()
            self.assertEqual([(r['text'], r['origin']) for r in msgs], [('Remember architectural decision A42', 'operator')])
            sess = conn.execute("SELECT name, front_end FROM sessions WHERE client='agy' AND session_id=?", (cid,)).fetchone()
            self.assertIsNone(sess['name'])
            self.assertEqual(sess['front_end'], 'cli')
        finally:
            conn.close()

    def _run_hook(self, event: str, payload: dict) -> str:
        buf = io.StringIO()
        session_recall_path = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        import importlib.util
        spec = importlib.util.spec_from_file_location('session_recall_mod', session_recall_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with contextlib.redirect_stdout(buf):
            mod._do_hook('agy', event, payload, importer, paths, slices)
        return buf.getvalue()

    def test_hooks_preinvocation_one_shot_subagent_and_silent_stop_import(self):
        cid = 'sess-hooks-agy'
        sub_cid = 'sub-hooks-agy'
        compact_path = self.agy_home / 'brain' / cid / '.system_generated' / 'logs' / 'transcript.jsonl'
        full_path = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0,
                'source': 'USER_EXPLICIT',
                'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:00:00Z',
                'content': '<USER_REQUEST>\nInteractive message to preserve after compaction\n</USER_REQUEST>',
            },
            {
                'step_index': 1,
                'source': 'MODEL',
                'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon',
                'input_tokens': 5000,
                'cache_read_tokens': 1000,
                'created_at': '2026-12-11T12:00:02Z',
                'content': 'Original reply before checkpoint',
            },
            {
                'step_index': 2,
                'source': 'SYSTEM',
                'type': 'CHECKPOINT',
                'input_tokens': 900,
                'cache_read_tokens': 100,
                'created_at': '2026-12-11T12:00:04Z',
                'content': '# Resuming from a compaction\nSummary',
            },
        ])
        compact_path.write_text('{"truncated":true}\n', encoding='utf-8')
        _init_summaries_db(self.agy_home, rows=[(cid, '', '', 0, json.dumps([f'file://{self.repo}']))])
        (self.agy_home / 'history.jsonl').write_text(
            json.dumps({'display': 'Interactive message to preserve after compaction', 'timestamp': 1796990400000, 'workspace': str(self.repo), 'conversationId': cid}) + '\n',
            encoding='utf-8',
        )

        # Subagent hook call must be ignored completely (creates no session row for sub_cid)
        sub_out = self._run_hook('PreInvocation', {
            'conversationId': sub_cid,
            'rootConversationId': cid,
            'workspacePaths': [str(self.repo)],
            'transcriptPath': str(self.agy_home / 'brain' / sub_cid / '.system_generated' / 'logs' / 'transcript.jsonl'),
        })
        self.assertEqual(sub_out.strip(), '')

        # New interactive prompt after compaction: PreInvocation(0) delivers after-compaction once and opens claim
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Continue after compaction',
                'timestamp': 1796990406000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n')
        with open(full_path, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 3,
                'source': 'USER_EXPLICIT',
                'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:00:06Z',
                'content': '<USER_REQUEST>\nContinue after compaction\n</USER_REQUEST>',
            }) + '\n')
        # First PreInvocation delivers after-compaction once via injectSteps, mapping compact transcriptPath -> transcript_full
        payload = {
            'conversationId': cid,
            'rootConversationId': cid,
            'workspacePaths': [str(self.repo)],
            'transcriptPath': str(compact_path),
            'lastUserInput': 'Continue after compaction',
        }
        out1 = self._run_hook('PreInvocation', dict(payload, invocationNum=0))
        data1 = json.loads(out1)
        injected = data1['injectSteps'][0]['systemMessage']['systemMessage']
        self.assertIn('<mrcall-kit-memory kind="after-compaction">', injected)
        self.assertIn('Interactive message to preserve after compaction', injected)

        # Second PreInvocation for the same compaction is a no-op
        out2 = self._run_hook('PreInvocation', dict(payload, invocationNum=1))
        self.assertEqual(out2.strip(), '')

        os.environ['MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS'] = '500'
        os.environ['MRCALL_KIT_SESSION_MEMORY_AGY_HEADLESS_CHECKPOINT'] = 'on'
        with open(full_path, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 4,
                'source': 'MODEL',
                'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon',
                'input_tokens': 2500,
                'cache_read_tokens': 500,
                'created_at': '2026-12-11T12:00:10Z',
                'content': 'Done work.',
            }) + '\n')
        self.assertEqual(self._run_hook('Stop', dict(payload, continuationActive=False)).strip(), '')
        stop2 = self._run_hook('Stop', dict(payload, continuationActive=True))
        self.assertEqual(stop2.strip(), '')

        hcid = 'sess-headless-agy'
        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) '
            'VALUES(?,?,?,?,?)',
            (hcid, '', '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()
        _write_transcript(self.agy_home, hcid, [{
            'step_index': 0,
            'source': 'USER_EXPLICIT',
            'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:05:00Z',
            'content': '<USER_REQUEST>\nHeadless prompt\n</USER_REQUEST>',
        }, {
            'step_index': 1,
            'source': 'MODEL',
            'type': 'PLANNER_RESPONSE',
            'model': 'gemini-4-neon',
            'input_tokens': 2000,
            'cache_read_tokens': 0,
            'created_at': '2026-12-11T12:05:01Z',
            'content': 'Headless answer',
        }])
        h_payload = {'conversationId': hcid, 'rootConversationId': hcid, 'cwd': str(self.repo)}
        self.assertEqual(self._run_hook('Stop', h_payload).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            for session, answer in ((cid, 'Done work.'), (hcid, 'Headless answer')):
                row = conn.execute(
                    "SELECT final_answer FROM turns WHERE client='agy' AND session_id=? ORDER BY started_at DESC LIMIT 1",
                    (session,),
                ).fetchone()
                self.assertEqual(row['final_answer'], answer)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM checkpoints').fetchone()[0], 0)
        finally:
            conn.close()

        # ANTIGRAVITY_CONVERSATION_ID exclusion works in slices.startup_slice / session_recall cmd_slice startup
        session_recall_path = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        res = subprocess.run(
            [sys.executable, str(session_recall_path), 'slice', 'startup', '--project', str(self.repo)],
            env=dict(self.env, ANTIGRAVITY_CONVERSATION_ID=cid),
            capture_output=True,
            text=True,
            check=True,
        )
        startup_data = json.loads(res.stdout)
        self.assertIsNotNone(startup_data)
        self.assertNotIn(cid, startup_data.get('text') or '')

    def test_wal_mode_metadata_readonly_dir_without_sidecars_preserves_roots_and_workspaces(self):
        cid_root = 'sess-wal-root'
        cid_child = 'sess-wal-child'
        _init_summaries_db(
            self.agy_home,
            [
                (cid_root, 'Root', '', 0, json.dumps([f'file://{self.repo}'])),
                (cid_child, 'Child', cid_root, 1, json.dumps([f'file://{self.repo}'])),
            ],
        )
        db_path = self.agy_home / 'conversation_summaries.db'
        conn = sqlite3.connect(str(db_path))
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        conn.close()
        for suffix in ('-wal', '-shm'):
            sidecar = Path(str(db_path) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        _write_transcript(self.agy_home, cid_root, [{
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:00:00Z', 'content': '<USER_REQUEST>\nRoot prompt\n</USER_REQUEST>',
        }])
        _write_transcript(self.agy_home, cid_child, [{
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:00:01Z', 'content': '<USER_REQUEST>\nChild prompt\n</USER_REQUEST>',
        }])
        self.agy_home.chmod(0o555)
        self.addCleanup(self.agy_home.chmod, 0o755)

        entries = list(agy_reader.discover_session_files(self.env))
        self.assertEqual([e.session_id for e in entries], [cid_root])
        self.assertIsNone(entries[0].unreadable)
        self.assertEqual(entries[0].working_dir, str(self.repo))
        self.assertFalse(Path(str(db_path) + '-wal').exists())
        self.assertFalse(Path(str(db_path) + '-shm').exists())

    def test_corrupt_metadata_db_yields_unreadable_without_exposing_child_transcripts(self):
        cid_root = 'sess-meta-root'
        cid_child = 'sess-meta-child'
        (self.agy_home / 'conversation_summaries.db').write_bytes(b'not a sqlite database')
        root_t = _write_transcript(self.agy_home, cid_root, [{
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:00:00Z', 'content': '<USER_REQUEST>\nRoot\n</USER_REQUEST>',
        }])
        _write_transcript(self.agy_home, cid_child, [{
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:00:01Z', 'content': '<USER_REQUEST>\nChild\n</USER_REQUEST>',
        }])

        entries = list(agy_reader.discover_session_files(self.env))
        self.assertEqual(len(entries), 1)
        self.assertIsNone(entries[0].session_id)
        self.assertIsNotNone(entries[0].unreadable)
        with self.assertRaises(agy_reader.ReaderError):
            agy_reader.read_session(session_file(root_t, 'agy', cid_root), {})

    def test_ai_new_multi_response_turn_preserves_checkpoint_across_tool_call(self):
        cid = 'sess-ai-new-multi'
        _init_summaries_db(self.agy_home, [(cid, 'Hand-off', '', 0, json.dumps([f'file://{self.repo}']))])
        hist = self.agy_home / 'history.jsonl'
        hist.write_text(
            json.dumps({
                'display': '/ai-new',
                'timestamp': 1796990400000,
                'workspace': str(self.repo),
                'conversationId': cid,
                'type': 'slash_command',
            }) + '\n',
            encoding='utf-8',
        )
        checkpoint_block = (
            '===MRCALL-CHECKPOINT-BEGIN===\n'
            '## Hand-off\n'
            '- Goal: Fix reader metadata handling.\n'
            '- Constraints: Keep WAL DB read-only.\n'
            '- Decided: Use immutable=1 when -wal is absent.\n'
            '- Rejected: Swallowing sqlite3 errors.\n'
            '- State: Patch ready.\n'
            '- Next: Run unit tests.\n'
            '- Ask: None.\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:00:00Z',
                'content': '<USER_REQUEST>\n/ai-new\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 200,
                'created_at': '2026-12-11T12:00:02Z',
                'content': checkpoint_block,
                'tool_calls': [{'name': 'run_command', 'arguments': {'CommandLine': 'echo $ANTIGRAVITY_CONVERSATION_ID'}}],
            },
            {
                'step_index': 2, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1250, 'cache_read_tokens': 200,
                'created_at': '2026-12-11T12:00:04Z',
                'content': f'Run `/new`, then `/ai-resume {cid}`.',
            },
        ])

        importer.import_session(self.repo, 'agy', cid, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            _at, _tok, cp_text = checkpoint.latest_valid_checkpoint(conn, 'agy', cid)
            row = conn.execute(
                'SELECT missing_fields_json FROM checkpoints WHERE client=? AND session_id=? ORDER BY at DESC LIMIT 1',
                ('agy', cid),
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(cp_text)
        self.assertIn('Fix reader metadata handling.', cp_text)
        self.assertEqual(row['missing_fields_json'], '[]')

    def test_concurrent_preinvocation_claims_after_compaction_once(self):
        cid = 'sess-concurrent-pre'
        _init_summaries_db(self.agy_home, [(cid, 'Compacted', '', 0, json.dumps([f'file://{self.repo}']))])
        hist = self.agy_home / 'history.jsonl'
        hist.write_text(
            json.dumps({
                'display': 'Keep this exact requirement across compaction',
                'timestamp': 1796990400000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n',
            encoding='utf-8',
        )
        _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:00:00Z',
                'content': '<USER_REQUEST>\nKeep this exact requirement across compaction\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'SYSTEM', 'type': 'CHECKPOINT',
                'input_tokens': 800, 'cache_read_tokens': 0,
                'created_at': '2026-12-11T12:00:05Z',
            },
        ])
        importer.import_session(self.repo, 'agy', cid, env=self.env)

        barrier = threading.Barrier(4)
        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=5.0)
                results.append(slices.claim_after_compaction_delivery(self.repo, 'agy', cid, env=self.env))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)
        self.assertEqual(errors, [])
        non_empty = [r for r in results if r]
        self.assertEqual(len(non_empty), 1)
        self.assertIn('Keep this exact requirement across compaction', non_empty[0])

        conn = store.open_project_db(self.repo, self.env)
        try:
            count = conn.execute(
                'SELECT COUNT(*) FROM after_compaction_deliveries WHERE client=? AND session_id=?',
                ('agy', cid),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)

    def test_register_installed_and_bare_on_ignore_unrelated_claude_skill_in_agy_layout(self):
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        (self.kit_home / 'installed.tsv').write_text('copy\tagy-recall\t/tmp/unused\n', encoding='utf-8')
        agy_skill = self.home / '.gemini' / 'config' / 'skills' / 'recall' / 'SKILL.md'
        agy_skill.parent.mkdir(parents=True, exist_ok=True)
        agy_skill.write_text('Run `python3 "${MRCALL_KIT_HOME:-$HOME/.config/mrcall-ai-kit}/recall" resume`.\n', encoding='utf-8')
        unrelated_claude = self.home / '.claude' / 'skills' / 'recall' / 'SKILL.md'
        unrelated_claude.parent.mkdir(parents=True, exist_ok=True)
        unrelated_claude.write_text('# Unrelated personal recall notes\n', encoding='utf-8')

        self.assertTrue(register.installed('agy'))
        self.assertFalse(register.installed('claude'))
        self.assertFalse(register.installed('codex'))
        st = register.state()
        self.assertFalse(st['claude']['installed'])
        self.assertTrue(st['agy']['installed'])
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rc = register.main(['on', 'claude'])
        self.assertEqual(rc, 1)
        self.assertFalse((self.home / '.claude' / 'settings.json').exists())

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc_bare = register.main(['on'])
        self.assertEqual(rc_bare, 0)
        self.assertFalse((self.home / '.claude' / 'settings.json').exists())
        self.assertTrue((self.home / '.gemini' / 'config' / 'hooks.json').exists())

    def test_explicit_recall_on_agy_and_state_require_agy_files_even_without_layout(self):
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        self.assertFalse(register.installed('agy'))
        self.assertFalse(register.state()['agy']['installed'])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = register.main(['on', 'agy', '--dry-run'])
        self.assertEqual(rc, 1)
        self.assertIn('not installed', err.getvalue())

    def test_agy_dedicated_mrcall_memory_group_preserves_foreign_hooks_group_with_enabled_false(self):
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        agy_skill = self.home / '.gemini' / 'config' / 'skills' / 'recall' / 'SKILL.md'
        agy_skill.parent.mkdir(parents=True, exist_ok=True)
        agy_skill.write_text('Run `python3 "${MRCALL_KIT_HOME:-$HOME/.config/mrcall-ai-kit}/recall" resume`.\n', encoding='utf-8')
        hooks_path = self.home / '.gemini' / 'config' / 'hooks.json'
        hooks_path.parent.mkdir(parents=True, exist_ok=True)
        foreign = {
            'foreign': 'keep',
            'hooks': {
                'enabled': False,
                'PreToolUse': [{'matcher': 'run_command', 'hooks': [{'type': 'command', 'command': 'true'}]}],
            },
        }
        hooks_path.write_text(json.dumps(foreign, indent=2) + '\n', encoding='utf-8')
        before = hooks_path.read_text(encoding='utf-8')

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(register.main(['on', 'agy']), 0)
        after_on = json.loads(hooks_path.read_text(encoding='utf-8'))
        self.assertEqual(after_on['hooks'], foreign['hooks'])
        self.assertIn('mrcall-memory', after_on)
        self.assertEqual(register.registered_events('agy'), {'PreInvocation', 'Stop'})
        self.assertEqual(register.current_events('agy'), {'PreInvocation', 'Stop'})

        # Stale command refresh updates `mrcall-memory` and keeps foreign `hooks` untouched
        after_on['mrcall-memory']['Stop'][0]['timeout'] = 5
        hooks_path.write_text(json.dumps(after_on, indent=2) + '\n', encoding='utf-8')
        self.assertTrue(register.refresh_registered_commands('agy', dry_run=False))
        self.assertEqual(register.current_events('agy'), {'PreInvocation', 'Stop'})

        # Native `enabled: false` on `mrcall-memory` makes status enabled=False; explicit `recall on agy` re-enables it
        after_on = json.loads(hooks_path.read_text(encoding='utf-8'))
        after_on['mrcall-memory']['enabled'] = False
        hooks_path.write_text(json.dumps(after_on, indent=2) + '\n', encoding='utf-8')
        self.assertFalse(register.json_enabled('agy'))
        st_disabled = register.state()['agy']
        self.assertFalse(st_disabled['enabled'])
        self.assertTrue(any('enabled = false' in item for item in st_disabled['todo']))

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(register.main(['on', 'agy']), 0)
        re_enabled = json.loads(hooks_path.read_text(encoding='utf-8'))
        self.assertNotIn('enabled', re_enabled['mrcall-memory'])
        self.assertEqual(re_enabled['hooks'], foreign['hooks'])
        self.assertTrue(register.state()['agy']['enabled'])

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(register.main(['off', 'agy']), 0)
        self.assertEqual(hooks_path.read_text(encoding='utf-8'), before)

    def test_is_owned_command_resolves_symlinked_kit_dir_without_cross_kit_collision(self):
        real_kit = self.home / '.config' / 'mrcall-ai-kit'
        real_kit.mkdir(parents=True, exist_ok=True)
        (real_kit / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        alt_kit = self.home / 'alt-kit-link'
        alt_kit.symlink_to(real_kit)

        agy_skills = self.home / '.gemini' / 'config' / 'skills' / 'recall'
        agy_skills.mkdir(parents=True, exist_ok=True)
        (agy_skills / 'SKILL.md').write_text('MRCALL_KIT_HOME recall\n', encoding='utf-8')

        hooks_path = register.agy_hooks_path()
        hooks_path.parent.mkdir(parents=True, exist_ok=True)
        foreign = {'hooks': {'Stop': [{'name': 'foreign', 'type': 'command', 'command': 'echo foreign'}]}}
        hooks_path.write_text(json.dumps(foreign, indent=2) + '\n', encoding='utf-8')
        before = hooks_path.read_text(encoding='utf-8')

        # Case 1: enabled with MRCALL_KIT_HOME=alt_kit -> disabled with MRCALL_KIT_HOME unset
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(alt_kit)}):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(register.main(['on', 'agy']), 0)
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home)}):
            os.environ.pop('MRCALL_KIT_HOME', None)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(register.main(['off', 'agy']), 0)
        self.assertEqual(hooks_path.read_text(encoding='utf-8'), before)

        # Case 2: enabled without MRCALL_KIT_HOME -> disabled with MRCALL_KIT_HOME=alt_kit
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home)}):
            os.environ.pop('MRCALL_KIT_HOME', None)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(register.main(['on', 'agy']), 0)
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(alt_kit)}):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(register.main(['off', 'agy']), 0)
        self.assertEqual(hooks_path.read_text(encoding='utf-8'), before)

        # Case 3: symlink-to-repo layout with symlinked MRCALL_KIT_HOME
        repo_recall = self.home / 'repo-checkout' / 'session_recall.py'
        repo_recall.parent.mkdir(parents=True, exist_ok=True)
        repo_recall.write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        sym_kit = self.home / 'sym-mode-kit'
        sym_kit.mkdir(parents=True, exist_ok=True)
        (sym_kit / 'recall').symlink_to(repo_recall)
        sym_kit_alias = self.home / 'sym-mode-alias'
        sym_kit_alias.symlink_to(sym_kit)
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(sym_kit_alias)}):
            sym_cmd = register.command('Stop', 'agy')
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(sym_kit)}):
            self.assertTrue(register.is_owned_command(sym_cmd))

        # Case 4: direct file symlink alt_file_dir/recall -> real_kit/recall (copy mode) matches
        alt_file_dir = self.home / 'alt-file-kit'
        alt_file_dir.mkdir(parents=True, exist_ok=True)
        (alt_file_dir / 'recall').symlink_to(real_kit / 'recall')
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home)}):
            os.environ.pop('MRCALL_KIT_HOME', None)
            self.assertTrue(register.is_owned_command(f'python3 "{alt_file_dir / "recall"}" hook Stop --client agy; exit 0'))

        # Case 4b: --mode symlink file-level alias (same name and renamed alias) -> recall off removes both
        sym_alias_dir = self.home / 'sym-file-alias'
        sym_alias_dir.mkdir(parents=True, exist_ok=True)
        sym_file_alias = sym_alias_dir / 'recall'
        sym_named_alias = sym_alias_dir / 'recall-alias'
        sym_file_alias.symlink_to(sym_kit / 'recall')
        sym_named_alias.symlink_to(sym_kit / 'recall')
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(sym_kit)}):
            alias_cmd = f'python3 "{sym_file_alias}" hook Stop --client agy; exit 0'
            named_alias_cmd = f'python3 "{sym_named_alias}" hook Stop --client agy; exit 0'
            self.assertTrue(register.is_owned_command(alias_cmd))
            self.assertTrue(register.is_owned_command(named_alias_cmd))
            direct_cmd = register.command('Stop', 'agy')
            hooks_path.write_text(json.dumps({
                'hooks': {'Stop': [{'name': 'foreign', 'type': 'command', 'command': 'echo foreign'}]},
                'mrcall-memory': {
                    'Stop': [
                        {'name': 'mrcall-memory', 'type': 'command', 'command': direct_cmd, 'timeout': 15},
                        {'name': 'mrcall-memory', 'type': 'command', 'command': alias_cmd, 'timeout': 15},
                        {'name': 'mrcall-memory', 'type': 'command', 'command': named_alias_cmd, 'timeout': 15},
                    ],
                },
            }, indent=2) + '\n', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(register.main(['off', 'agy']), 0)
            self.assertEqual(hooks_path.read_text(encoding='utf-8'), before)

        # Case 4c: --mode symlink with component/../recall symlinked component subdir & relative symlink alias
        (sym_kit / 'sub').mkdir(parents=True, exist_ok=True)
        comp_link = sym_alias_dir / 'component'
        comp_link.symlink_to(sym_kit / 'sub')
        dotdot_cmd = f'python3 "{comp_link / ".." / "recall"}" hook Stop --client agy; exit 0'
        rel_comp_alias = sym_alias_dir / 'rel-comp-alias'
        rel_comp_alias.symlink_to('component/../recall')
        rel_comp_cmd = f'python3 "{rel_comp_alias}" hook Stop --client agy; exit 0'
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(sym_kit)}):
            self.assertTrue(register.is_owned_command(dotdot_cmd))
            self.assertTrue(register.is_owned_command(rel_comp_cmd))
            direct_cmd = register.command('Stop', 'agy')
            hooks_path.write_text(json.dumps({
                'hooks': {'Stop': [{'name': 'foreign', 'type': 'command', 'command': 'echo foreign'}]},
                'mrcall-memory': {
                    'Stop': [
                        {'name': 'mrcall-memory', 'type': 'command', 'command': direct_cmd, 'timeout': 15},
                        {'name': 'mrcall-memory', 'type': 'command', 'command': dotdot_cmd, 'timeout': 15},
                        {'name': 'mrcall-memory', 'type': 'command', 'command': rel_comp_cmd, 'timeout': 15},
                    ],
                },
            }, indent=2) + '\n', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(register.main(['off', 'agy']), 0)
            self.assertEqual(hooks_path.read_text(encoding='utf-8'), before)

        # Case 5: two independent --mode symlink kit dirs pointing at the same repo checkout must NOT collide
        kit_a = self.home / 'kit-a'
        kit_b = self.home / 'kit-b'
        kit_a.mkdir(parents=True, exist_ok=True)
        kit_b.mkdir(parents=True, exist_ok=True)
        (kit_a / 'recall').symlink_to(repo_recall)
        (kit_b / 'recall').symlink_to(repo_recall)
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(kit_b)}):
            cmd_b = register.command('Stop', 'agy')
        with unittest.mock.patch.dict(os.environ, {'HOME': str(self.home), 'MRCALL_KIT_HOME': str(kit_a)}):
            self.assertFalse(register.is_owned_command(cmd_b))

    def test_recall_import_session_targets_requested_root_session_only_and_rejects_missing_or_subagent(self):
        cid_target = 'sess-target-only'
        cid_other = 'sess-unrelated-present'
        cid_sub = 'sess-child-only'
        _init_summaries_db(
            self.agy_home,
            [
                (cid_target, 'Target', '', 0, json.dumps([f'file://{self.repo}'])),
                (cid_other, 'Other', '', 0, json.dumps([f'file://{self.repo}'])),
                (cid_sub, 'Sub', cid_target, 1, json.dumps([f'file://{self.repo}'])),
            ],
        )
        _write_transcript(self.agy_home, cid_target, [{
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:00:00Z', 'content': '<USER_REQUEST>\nTarget prompt\n</USER_REQUEST>',
        }])
        _write_transcript(self.agy_home, cid_other, [{
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:01:00Z', 'content': '<USER_REQUEST>\nOther prompt\n</USER_REQUEST>',
        }])
        _write_transcript(self.agy_home, cid_sub, [{
            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
            'created_at': '2026-12-11T12:02:00Z', 'content': '<USER_REQUEST>\nSubagent prompt\n</USER_REQUEST>',
        }])
        session_recall_path = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'

        # 1. Missing session ID with unrelated transcript present: imports nothing
        res_missing = subprocess.run(
            [sys.executable, str(session_recall_path), '--json', 'import', '--client', 'agy', '--session', 'nonexistent-agy-id'],
            cwd=str(self.repo),
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        missing_stats = json.loads(res_missing.stdout)
        self.assertEqual(missing_stats, {'agy': {'files_unreadable': 1}})
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 0)
        finally:
            conn.close()

        # 2. Subagent session ID is refused without importing unrelated transcripts
        res_sub = subprocess.run(
            [sys.executable, str(session_recall_path), 'import', '--client', 'agy', '--session', cid_sub],
            cwd=str(self.repo),
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(res_sub.returncode, 0)
        self.assertIn('subagent', res_sub.stderr)

        # 3. Matching root session ID imports ONLY `cid_target` (not `cid_other`)
        res_hit = subprocess.run(
            [sys.executable, str(session_recall_path), '--json', 'import', '--client', 'agy', '--session', cid_target],
            cwd=str(self.repo),
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        hit_stats = json.loads(res_hit.stdout)
        self.assertEqual(hit_stats['agy'].get('files_scanned'), 1)
        conn = store.open_project_db(self.repo, self.env)
        try:
            sids = [r[0] for r in conn.execute("SELECT session_id FROM sessions WHERE client='agy'").fetchall()]
            msgs = [r[0] for r in conn.execute("SELECT text FROM messages WHERE client='agy'").fetchall()]
        finally:
            conn.close()
        self.assertEqual(sids, [cid_target])
        self.assertEqual(msgs, ['Target prompt'])

    def test_mixed_print_and_interactive_resume_preserves_origins(self):
        cid = 'sess-tui-then-print'
        _init_summaries_db(self.agy_home, [(cid, 'Interactive then print', '', 0, json.dumps([f'file://{self.repo}']))])
        hist = self.agy_home / 'history.jsonl'
        hist.write_text(
            json.dumps({
                'display': 'Interactive initial prompt',
                'timestamp': 1796990400000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n',
            encoding='utf-8',
        )
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:00:00Z',
                'content': '<USER_REQUEST>\nInteractive initial prompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 400, 'cache_read_tokens': 0,
                'created_at': '2026-12-11T12:00:02Z',
                'content': 'Interactive answer.',
            },
        ])
        importer.import_session(self.repo, 'agy', cid, path=str(tpath), env=self.env)

        # Resume in `--print` mode (`agy --print --resume ID`) appends USER_INPUT + PLANNER_RESPONSE
        # without adding to `history.jsonl` (first with a distinct prompt, then even repeating the earlier prompt).
        with open(tpath, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:01:00Z',
                'content': '<USER_REQUEST>\nHeadless resumed prompt\n</USER_REQUEST>',
            }) + '\n')
            f.write(json.dumps({
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2000, 'cache_read_tokens': 0,
                'created_at': '2026-12-11T12:01:02Z',
                'content': 'Print-mode answer.',
            }) + '\n')

        payload_print = {
            'conversationId': cid,
            'rootConversationId': cid,
            'cwd': str(self.repo),
            'transcriptPath': str(tpath),
            'lastUserInput': 'Headless resumed prompt',
            'continuationActive': False,
        }
        self.assertEqual(self._run_hook('Stop', payload_print).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid), 'sdk-cli')
        finally:
            conn.close()

        # Repeating an earlier interactive prompt text via `--print --resume` keeps Stop silent.
        with open(tpath, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:02:00Z',
                'content': '<USER_REQUEST>\nInteractive initial prompt\n</USER_REQUEST>',
            }) + '\n')
            f.write(json.dumps({
                'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2100, 'cache_read_tokens': 0,
                'created_at': '2026-12-11T12:02:02Z',
                'content': 'Repeated print answer.',
            }) + '\n')
        payload_repeat = dict(payload_print, lastUserInput='Interactive initial prompt')
        self.assertEqual(self._run_hook('Stop', payload_repeat).strip(), '')

        # Resuming the same session later in interactive TUI writes `history.jsonl` — EVEN repeating
        # the exact same prompt text — and restores interactive attribution.
        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Interactive initial prompt',
                'timestamp': 1796990580000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n')
        with open(tpath, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 6, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': '2026-12-11T12:03:00Z',
                'content': '<USER_REQUEST>\nInteractive initial prompt\n</USER_REQUEST>',
            }) + '\n')
            f.write(json.dumps({
                'step_index': 7, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2200, 'cache_read_tokens': 0,
                'created_at': '2026-12-11T12:03:02Z',
                'content': 'Interactive answer 2.',
            }) + '\n')
        payload_tui = dict(payload_print, lastUserInput='Interactive initial prompt')
        self.assertEqual(self._run_hook('Stop', payload_tui).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid), 'cli')
            inc_origins = [
                r[0]
                for r in conn.execute(
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                    (cid,),
                ).fetchall()
            ]
        finally:
            conn.close()
        self.assertEqual(inc_origins, ['operator', 'unknown', 'unknown', 'operator'])

        # Fresh / `--rebuild` import of the same mixed TUI -> `--print` -> `--print` -> TUI transcript
        # into a clean store yields identical origins and front_end.
        importer.import_project(self.repo, rebuild=True, env=self.env, clients=['agy'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid), 'cli')
            reb_origins = [
                r[0]
                for r in conn.execute(
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                    (cid,),
                ).fetchall()
            ]
        finally:
            conn.close()
        self.assertEqual(reb_origins, ['operator', 'unknown', 'unknown', 'operator'])

        # Overlapping 0s / 5s / 6s identical-prompt TUI -> `--print` -> TUI regression:
        # Align the interactive prompts at 0s and 6s on incremental and rebuild imports.
        cid_overlap = 'sess-overlap-056'
        base_epoch = 1796991000
        def _ts_iso(sec):
            return datetime.datetime.fromtimestamp(sec, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
            (cid_overlap, 'Overlap 056', '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()

        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Same overlapping prompt',
                'timestamp': base_epoch * 1000,
                'workspace': str(self.repo),
                'conversationId': cid_overlap,
            }) + '\n')
        tpath_ov = _write_transcript(self.agy_home, cid_overlap, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(base_epoch),
                'content': '<USER_REQUEST>\nSame overlapping prompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                'created_at': _ts_iso(base_epoch + 1),
                'content': 'Turn 0 reply.',
            },
        ])
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_overlap, 'rootConversationId': cid_overlap, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_ov), 'lastUserInput': 'Same overlapping prompt', 'continuationActive': False,
        }).strip(), '')

        # Turn 1 (`--print` at base + 5s)
        with open(tpath_ov, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(base_epoch + 5),
                'content': '<USER_REQUEST>\nSame overlapping prompt\n</USER_REQUEST>',
            }) + '\n')
            f.write(json.dumps({
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2000, 'cache_read_tokens': 0,
                'created_at': _ts_iso(base_epoch + 5),
                'content': 'Print reply at +5s.',
            }) + '\n')
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_overlap, 'rootConversationId': cid_overlap, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_ov), 'lastUserInput': 'Same overlapping prompt', 'continuationActive': False,
        }).strip(), '')

        # Turn 2 (interactive TUI at base + 6s)
        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Same overlapping prompt',
                'timestamp': (base_epoch + 6) * 1000,
                'workspace': str(self.repo),
                'conversationId': cid_overlap,
            }) + '\n')
        with open(tpath_ov, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(base_epoch + 6),
                'content': '<USER_REQUEST>\nSame overlapping prompt\n</USER_REQUEST>',
            }) + '\n')
            f.write(json.dumps({
                'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2100, 'cache_read_tokens': 0,
                'created_at': _ts_iso(base_epoch + 6),
                'content': 'TUI reply at +6s.',
            }) + '\n')
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_overlap, 'rootConversationId': cid_overlap, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_ov), 'lastUserInput': 'Same overlapping prompt', 'continuationActive': False,
        }).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_overlap), 'cli')
            ov_inc = [r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_overlap,)).fetchall()]
        finally:
            conn.close()
        self.assertEqual(ov_inc, ['operator', 'unknown', 'operator'])

        # Fresh / `--rebuild` import into an empty store yields identical origins and front_end
        importer.import_project(self.repo, rebuild=True, env=self.env, clients=['agy'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_overlap), 'cli')
            ov_reb = [r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_overlap,)).fetchall()]
        finally:
            conn.close()
        self.assertEqual(ov_reb, ['operator', 'unknown', 'operator'])

        # Fractional TUI history timestamp (0.800s) vs TUI at 0s and `--print` at 1s, plus last-ms TUI (0.999s)
        cid_frac = 'sess-frac-080-1'
        f_epoch = 1796991200
        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
            (cid_frac, 'Fractional 0.8s', '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()
        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Same frac prompt',
                'timestamp': f_epoch * 1000 + 800,
                'workspace': str(self.repo),
                'conversationId': cid_frac,
            }) + '\n')
        tpath_frac = _write_transcript(self.agy_home, cid_frac, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(f_epoch),
                'content': '<USER_REQUEST>\nSame frac prompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                'created_at': _ts_iso(f_epoch),
                'content': 'Frac TUI reply.',
            },
        ])
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_frac, 'rootConversationId': cid_frac, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_frac), 'lastUserInput': 'Same frac prompt', 'continuationActive': False,
        }).strip(), '')
        with open(tpath_frac, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(f_epoch + 1),
                'content': '<USER_REQUEST>\nSame frac prompt\n</USER_REQUEST>',
            }) + '\n')
            f.write(json.dumps({
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2000, 'cache_read_tokens': 0,
                'created_at': _ts_iso(f_epoch + 1),
                'content': 'Frac print reply.',
            }) + '\n')
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_frac, 'rootConversationId': cid_frac, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_frac), 'lastUserInput': 'Same frac prompt', 'continuationActive': False,
        }).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_frac), 'sdk-cli')
            frac_inc = [r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_frac,)).fetchall()]
        finally:
            conn.close()
        self.assertEqual(frac_inc, ['operator', 'unknown'])

        importer.import_project(self.repo, rebuild=True, env=self.env, clients=['agy'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_frac), 'sdk-cli')
            frac_reb = [r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_frac,)).fetchall()]
        finally:
            conn.close()
        self.assertEqual(frac_reb, ['operator', 'unknown'])

        # Last-millisecond TUI prompt (0.999s in history.jsonl vs second 0 in transcript) still matches the transcript.
        cid_999 = 'sess-last-ms-999'
        ms_epoch = 1796991400
        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
            (cid_999, 'Last ms 999', '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()
        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Last millisecond prompt',
                'timestamp': ms_epoch * 1000 + 999,
                'workspace': str(self.repo),
                'conversationId': cid_999,
            }) + '\n')
        tpath_999 = _write_transcript(self.agy_home, cid_999, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(ms_epoch),
                'content': '<USER_REQUEST>\nLast millisecond prompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2000, 'cache_read_tokens': 0,
                'created_at': _ts_iso(ms_epoch),
                'content': 'Last ms answer.',
            },
        ])
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_999, 'rootConversationId': cid_999, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_999), 'lastUserInput': 'Last millisecond prompt', 'continuationActive': False,
        }).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_999), 'cli')
            self.assertEqual([r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=?", (cid_999,)).fetchall()], ['operator'])
        finally:
            conn.close()

        # Equal-second TUI + `--print` with identical text, AND 0.999s history followed by
        # both TUI + `--print` in the next second: BOTH orderings (TUI->print and print->TUI) preserve
        # uncertainty on fresh imports (`['unknown', 'unknown']`, `sdk-cli`) and keep Stop silent.
        for cid_eq, hist_ms, tr_sec in (
            ('sess-equal-sec-same', 1796991600 * 1000, 1796991600),
            ('sess-999ms-next-sec', 1796991800 * 1000 + 999, 1796991801),
        ):
            h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
            h_db.execute(
                'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                (cid_eq, cid_eq, '', 0, json.dumps([f'file://{self.repo}'])),
            )
            h_db.commit()
            h_db.close()
            with open(hist, 'a', encoding='utf-8') as f:
                f.write(json.dumps({
                    'display': 'Equal timestamp prompt',
                    'timestamp': hist_ms,
                    'workspace': str(self.repo),
                    'conversationId': cid_eq,
                }) + '\n')
            tpath_eq = _write_transcript(self.agy_home, cid_eq, [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': _ts_iso(tr_sec),
                    'content': '<USER_REQUEST>\nEqual timestamp prompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                    'created_at': _ts_iso(tr_sec),
                    'content': 'Equal TUI answer.',
                },
            ])
            self.assertEqual(self._run_hook('Stop', {
                'conversationId': cid_eq, 'rootConversationId': cid_eq, 'cwd': str(self.repo),
                'transcriptPath': str(tpath_eq), 'lastUserInput': 'Equal timestamp prompt', 'continuationActive': False,
            }).strip(), '')
            with open(tpath_eq, 'a', encoding='utf-8') as f:
                f.write(json.dumps({
                    'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': _ts_iso(tr_sec),
                    'content': '<USER_REQUEST>\nEqual timestamp prompt\n</USER_REQUEST>',
                }) + '\n')
                f.write(json.dumps({
                    'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 2000, 'cache_read_tokens': 0,
                    'created_at': _ts_iso(tr_sec),
                    'content': 'Equal print answer.',
                }) + '\n')
            self.assertEqual(self._run_hook('Stop', {
                'conversationId': cid_eq, 'rootConversationId': cid_eq, 'cwd': str(self.repo),
                'transcriptPath': str(tpath_eq), 'lastUserInput': 'Equal timestamp prompt', 'continuationActive': False,
            }).strip(), '')
            conn = store.open_project_db(self.repo, self.env)
            try:
                self.assertEqual(store.session_front_end(conn, 'agy', cid_eq), 'sdk-cli')
                eq_inc = [r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_eq,)).fetchall()]
            finally:
                conn.close()
            self.assertEqual(eq_inc, ['operator', 'unknown'])

            fresh_env = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(self.base / f'mem-fresh-{cid_eq}'))
            importer.import_project(self.repo, env=fresh_env, clients=['agy'])
            conn = store.open_project_db(self.repo, fresh_env)
            try:
                self.assertEqual(store.session_front_end(conn, 'agy', cid_eq), 'sdk-cli')
                eq_reb = [r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_eq,)).fetchall()]
            finally:
                conn.close()
            self.assertEqual(eq_reb, ['unknown', 'unknown'])

        # Opposite ordering (`--print` first, TUI second) in the exact same second:
        # incremental identifies `--print` ('unknown') then TUI ('operator');
        # fresh read preserves uncertainty (`['unknown', 'unknown']`, `sdk-cli`, Stop suppressed).
        cid_pfirst = 'sess-equal-sec-print-first'
        pf_sec = 1796991900
        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
            (cid_pfirst, cid_pfirst, '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()
        tpath_pf = _write_transcript(self.agy_home, cid_pfirst, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(pf_sec),
                'content': '<USER_REQUEST>\nPrint first prompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                'created_at': _ts_iso(pf_sec),
                'content': 'Print first reply.',
            },
        ])
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_pfirst, 'rootConversationId': cid_pfirst, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_pf), 'lastUserInput': 'Print first prompt', 'continuationActive': False,
        }).strip(), '')
        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Print first prompt',
                'timestamp': pf_sec * 1000,
                'workspace': str(self.repo),
                'conversationId': cid_pfirst,
            }) + '\n')
        with open(tpath_pf, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(pf_sec),
                'content': '<USER_REQUEST>\nPrint first prompt\n</USER_REQUEST>',
            }) + '\n')
            f.write(json.dumps({
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2000, 'cache_read_tokens': 0,
                'created_at': _ts_iso(pf_sec),
                'content': 'TUI second reply.',
            }) + '\n')
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_pfirst, 'rootConversationId': cid_pfirst, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_pf), 'lastUserInput': 'Print first prompt', 'continuationActive': False,
        }).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_pfirst), 'cli')
            self.assertEqual([r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_pfirst,)).fetchall()], ['unknown', 'operator'])
        finally:
            conn.close()

        fresh_pf_env = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(self.base / f'mem-fresh-{cid_pfirst}'))
        importer.import_project(self.repo, env=fresh_pf_env, clients=['agy'])
        conn = store.open_project_db(self.repo, fresh_pf_env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_pfirst), 'sdk-cli')
            self.assertEqual([r[0] for r in conn.execute("SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_pfirst,)).fetchall()], ['unknown', 'unknown'])
        finally:
            conn.close()

        # Repeated `--print` prompt when transcript import fails/is unreadable or incomplete must keep Stop silent
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_999,
            'rootConversationId': cid_999,
            'cwd': str(self.repo),
            'transcriptPath': str(self.base / 'missing-transcript.jsonl'),
            'lastUserInput': 'Last millisecond prompt',
            'continuationActive': False,
        }).strip(), '')

        # An unambiguous later turn (`t2@60s`) still aligns even after an ambiguous earlier equal-second pair.
        self.assertEqual(
            match.align_history_messages(
                [('t0', 'p', 0), ('t1', 'p', 0), ('t2', 'p', 60)],
                [('h0', 'p', 0), ('h1', 'p', 60)],
            ),
            {'t2': 'h1'},
        )

        # Malformed USER_INPUT + readable PLANNER_RESPONSE on a repeated `--print` prompt
        # (`files_scanned: 1`, `messages_added: 0`) keeps Stop silent.
        cid_mal = 'sess-malformed-print-repeat'
        mal_epoch = 1796992000
        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
            (cid_mal, cid_mal, '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()
        with open(hist, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Repeated malformed print prompt',
                'timestamp': mal_epoch * 1000,
                'workspace': str(self.repo),
                'conversationId': cid_mal,
            }) + '\n')
        tpath_mal = _write_transcript(self.agy_home, cid_mal, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': _ts_iso(mal_epoch),
                'content': '<USER_REQUEST>\nRepeated malformed print prompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                'created_at': _ts_iso(mal_epoch + 1),
                'content': 'Interactive turn answer.',
            },
        ])
        self.assertEqual(self._run_hook('Stop', {
            'conversationId': cid_mal, 'rootConversationId': cid_mal, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_mal), 'lastUserInput': 'Repeated malformed print prompt',
            'continuationActive': False,
        }).strip(), '')
        with open(tpath_mal, 'a', encoding='utf-8') as f:
            f.write('{malformed-user-input-json\n')
            f.write(json.dumps({
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2500, 'cache_read_tokens': 0,
                'created_at': _ts_iso(mal_epoch + 30),
                'content': 'Print reply after malformed USER_INPUT.',
            }) + '\n')
        mal_stop = self._run_hook('Stop', {
            'conversationId': cid_mal, 'rootConversationId': cid_mal, 'cwd': str(self.repo),
            'transcriptPath': str(tpath_mal), 'lastUserInput': 'Repeated malformed print prompt',
            'continuationActive': False,
        })
        self.assertEqual(mal_stop.strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_mal), 'sdk-cli')
        finally:
            conn.close()

    def test_preinvocation_zero_before_summaries_db_populates_workspace(self):
        _init_summaries_db(self.agy_home, [])

        # 1. Interactive TUI PreInvocation(0): summaries.db lacks row yet, history.jsonl has workspace.
        cid_tui = 'sess-preinv0-empty-summaries-tui'
        base_epoch = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Interactive prompt before summaries row',
                'timestamp': base_epoch * 1000,
                'workspace': str(self.repo),
                'conversationId': cid_tui,
            }) + '\n')
        tpath_tui = _write_transcript(self.agy_home, cid_tui, [{
            'step_index': 0,
            'source': 'USER_EXPLICIT',
            'type': 'USER_INPUT',
            'created_at': iso(base_epoch),
            'content': '<USER_REQUEST>\nInteractive prompt before summaries row\n</USER_REQUEST>',
        }])
        payload_tui = {
            'conversationId': cid_tui,
            'rootConversationId': cid_tui,
            'cwd': str(self.repo),
            'transcriptPath': str(tpath_tui),
            'lastUserInput': 'Interactive prompt before summaries row',
        }
        self.assertEqual(self._run_hook('PreInvocation', dict(payload_tui, invocationNum=0)).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            rows = conn.execute(
                "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=?",
                (cid_tui,),
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([(r[0], r[1]) for r in rows], [('msg-0', 'operator')])

        with open(tpath_tui, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 1,
                'source': 'MODEL',
                'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon',
                'input_tokens': 2500,
                'cache_read_tokens': 0,
                'created_at': iso(base_epoch + 5),
                'content': 'Interactive answer after late summaries row.',
            }) + '\n')
        self.assertEqual(self._run_hook('Stop', dict(payload_tui, continuationActive=False)).strip(), '')

        # 2. Headless `-p` PreInvocation(0): summaries.db lacks row yet and history.jsonl absent;
        # hook cwd fallback stores msg-0 as 'unknown' instead of dropping it, and Stop stays silent.
        cid_hl = 'sess-preinv0-empty-summaries-headless'
        tpath_hl = _write_transcript(self.agy_home, cid_hl, [{
            'step_index': 0,
            'source': 'USER_EXPLICIT',
            'type': 'USER_INPUT',
            'created_at': iso(base_epoch + 60),
            'content': '<USER_REQUEST>\nHeadless prompt before summaries row\n</USER_REQUEST>',
        }])
        payload_hl = {
            'conversationId': cid_hl,
            'rootConversationId': cid_hl,
            'workspacePaths': [f'file://{self.repo}'],
            'transcriptPath': str(tpath_hl),
            'lastUserInput': 'Headless prompt before summaries row',
        }
        self.assertEqual(self._run_hook('PreInvocation', dict(payload_hl, invocationNum=0)).strip(), '')
        with open(tpath_hl, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 1,
                'source': 'MODEL',
                'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon',
                'input_tokens': 2500,
                'cache_read_tokens': 0,
                'created_at': iso(base_epoch + 65),
                'content': 'Headless answer.',
            }) + '\n')
        self.assertEqual(self._run_hook('Stop', dict(payload_hl, continuationActive=False)).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            hl_rows = conn.execute(
                "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=?",
                (cid_hl,),
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([(r[0], r[1]) for r in hl_rows], [('msg-0', 'unknown')])

        # 3. Corrupt conversation_summaries.db still raises ReaderError even when entry.working_dir is set.
        (self.agy_home / 'conversation_summaries.db').write_bytes(b'corrupt db')
        with self.assertRaises(agy_reader.ReaderError):
            agy_reader.read_session(session_file(tpath_tui, 'agy', cid_tui, working_dir=str(self.repo)), {})

    def test_historical_wrapped_system_continuation_origin_and_handoff(self):
        cid = 'sess-system-origin-and-subsec'
        req_sec = int(time.time()) + 10
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [(cid, 'System msg test', '', 0, json.dumps([f'file://{self.repo}']))])
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'Interactive prompt before Stop continue',
                'timestamp': (req_sec - 2) * 1000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n')
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(req_sec - 2),
                'content': '<USER_REQUEST>\nInteractive prompt before Stop continue\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2500, 'cache_read_tokens': 0,
                'created_at': iso(req_sec - 1),
                'content': 'Original concise reply.',
            },
            {
                'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(req_sec),
                'content': (
                    'The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n'
                    '<SYSTEM_MESSAGE>\nStop hook blocked termination: <mrcall-kit-memory kind="checkpoint-request">\n'
                    'Write checkpoint\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
                ),
            },
            {
                'step_index': 3, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(req_sec),
                'content': '<SYSTEM_MESSAGE>\nPlain system notice without kit envelope.\n</SYSTEM_MESSAGE>',
            },
            {
                'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 2800, 'cache_read_tokens': 0,
                'created_at': iso(req_sec),
                'content': (
                    '===MRCALL-CHECKPOINT-BEGIN===\n'
                    '## Hand-off\n'
                    '- Goal: Test\n- Constraints: None\n- Decided: OK\n'
                    '- Rejected: None\n- State: Done\n- Next: None\n- Ask: None\n'
                    '===MRCALL-CHECKPOINT-END==='
                ),
            },
        ])
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            origins = [
                (r['msg_id'], r['origin'], r['text'])
                for r in conn.execute(
                    "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                    (cid,),
                ).fetchall()
            ]
            self.assertIn('Goal: Test', checkpoint.latest_valid_checkpoint(conn, 'agy', cid)[2])
        finally:
            conn.close()
        self.assertEqual([(m[0], m[1]) for m in origins], [('msg-0', 'operator'), ('msg-2', 'kit'), ('msg-3', 'client')])
        self.assertEqual(
            origins[1][2],
            '<mrcall-kit-memory kind="checkpoint-request">\nWrite checkpoint\n</mrcall-kit-memory>',
        )
        self.assertIn('Plain system notice without kit envelope.', origins[2][2])

    def test_msg0_recovered_after_pre_workspace_import_race(self):
        cid = 'sess-pre-workspace-race'
        ts0 = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [])
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0),
                'content': '<USER_REQUEST>\nFirst prompt before workspace metadata arrives\n</USER_REQUEST>',
            },
        ])
        # 1. Early `recall` import runs before summaries.db/history.jsonl has any workspace for cid.
        first_stats = importer.import_project(self.repo, env=self.env, rebuild=False)
        self.assertEqual(first_stats.get('messages_added', 0), 0)

        # 2. Workspace metadata arrives via history.jsonl / working_dir before any new transcript lines;
        # `msg-0` must still be recovered rather than skipped as `unrelated`.
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'First prompt before workspace metadata arrives',
                'timestamp': ts0 * 1000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n')
        second_stats = importer.import_session(
            self.repo, 'agy', cid, path=tpath, env=self.env, working_dir=str(self.repo),
        )
        self.assertEqual(second_stats['agy']['messages_added'], 1)

        # 3. Planner reply lands later; re-import records the turn without dropping or duplicating msg-0.
        with open(tpath, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 500, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 1), 'content': 'Answer after first prompt.',
            }) + '\n')
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env, working_dir=self.repo)
        conn = store.open_project_db(self.repo, self.env)
        try:
            rows = conn.execute(
                "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid,),
            ).fetchall()
            turns = conn.execute(
                "SELECT turn_id, final_answer FROM turns WHERE client='agy' AND session_id=?",
                (cid,),
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([(r['msg_id'], r['origin'], r['text']) for r in rows],
                         [('msg-0', 'operator', 'First prompt before workspace metadata arrives')])
        self.assertEqual([(t['turn_id'], t['final_answer']) for t in turns],
                         [('turn-0', 'Answer after first prompt.')])

    def test_foreign_system_notice_quoting_kit_marker_stays_client_verbatim(self):
        cid = 'sess-foreign-quoting-kit'
        ts0 = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [(cid, 'Foreign notice test', '', 0, json.dumps([f'file://{self.repo}']))])
        quoted_notice = (
            'The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n'
            '<SYSTEM_MESSAGE>\n'
            '[Notice] Documentation mentions <mrcall-kit-memory kind="startup">example</mrcall-kit-memory> for tests.\n'
            '</SYSTEM_MESSAGE>'
        )
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0),
                'content': '<USER_REQUEST>\nTrigger system notices\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(ts0),
                'content': quoted_notice,
            },
        ])
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            row = conn.execute(
                "SELECT origin, text FROM messages WHERE client='agy' AND session_id=? AND msg_id='msg-1'",
                (cid,),
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(row['origin'], 'client')
        self.assertEqual(row['text'], quoted_notice)

    def test_msg0_recovered_after_deadline_partial_pre_workspace_import(self):
        cid = 'sess-deadline-partial-pre-workspace'
        ts0 = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [])
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0),
                'content': '<USER_REQUEST>\nFirst prompt cut by deadline before workspace arrives\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 1), 'content': 'Trailing answer.',
            },
        ])
        # 1. Real deadline cut immediately after line 0 (msg-0) before workspace metadata arrives.
        orig_read_session = agy_reader.read_session
        observed = []

        def spy_read_session(*args, **kwargs):
            res = orig_read_session(*args, **kwargs)
            observed.append(res)
            return res

        state = {'in_read': False, 'read_checks': 0}

        def spy_read_session(*args, **kwargs):
            state['in_read'] = True
            try:
                res = orig_read_session(*args, **kwargs)
                observed.append(res)
                return res
            finally:
                state['in_read'] = False

        def fake_monotonic():
            if not state['in_read']:
                return 100.0
            state['read_checks'] += 1
            return 100.0 if state['read_checks'] == 1 else 102.0

        with unittest.mock.patch('time.monotonic', side_effect=fake_monotonic), \
             unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read_session):
            first_stats = importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        self.assertEqual(first_stats.get('messages_added', 0), 0)
        self.assertEqual(len(observed), 1)
        self.assertTrue(observed[0].incomplete, 'First scan did not stop early after msg-0')
        self.assertGreater(observed[0].cursor['offset'], 0)
        self.assertLess(observed[0].cursor['offset'], Path(tpath).stat().st_size)
        cat = store.open_catalog_db(self.env)
        try:
            cached = store.get_file_state(cat, 'agy', tpath, cid, self.repo)
        finally:
            cat.close()
        self.assertIsNotNone(cached)
        self.assertEqual(cached['status'], 'partial')
        self.assertIsNone(cached['own_belongs'])
        self.assertFalse(cached['working_dir'])

        # Also simulate an existing pre-fix catalog row (partial cursor past line 0, no working_dir/own_belongs)
        # and prove it still recovers msg-0 once workspace metadata arrives.
        cat = store.open_catalog_db(self.env)
        try:
            st_info = os.stat(tpath)
            store.put_file_state(
                cat, 'agy', tpath, self.repo, 'session', cid,
                st_info.st_ino, st_info.st_size, observed[0].cursor, 'partial', ts0, None, own_belongs=None,
            )
            cat.commit()
        finally:
            cat.close()

        # Workspace arrives later via summaries.db + history.jsonl; next import must recover msg-0 once.
        _init_summaries_db(self.agy_home, [(cid, 'Recovered after partial', '', 0, json.dumps([f'file://{self.repo}']))])
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': 'First prompt cut by deadline before workspace arrives',
                'timestamp': ts0 * 1000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n')
        importer.import_project(self.repo, env=self.env, budget_seconds=5.0, rebuild=False)
        conn = store.open_project_db(self.repo, self.env)
        try:
            rows = conn.execute(
                "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid,),
            ).fetchall()
            turns = conn.execute(
                "SELECT turn_id, final_answer FROM turns WHERE client='agy' AND session_id=?",
                (cid,),
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual([(r['msg_id'], r['origin'], r['text']) for r in rows],
                         [('msg-0', 'operator', 'First prompt cut by deadline before workspace arrives')])
        self.assertEqual([(t['turn_id'], t['final_answer']) for t in turns], [('turn-0', 'Trailing answer.')])

    def test_touch_only_bounded_partial_import_without_working_dir_advances_forward(self):
        cid = 'sess-touch-only-partial-forward'
        ts0 = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [])
        touched = str(Path(self.repo) / 'touched.py')
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0),
                'content': '<USER_REQUEST>\nTouch repo file in turn 0\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 1),
                'content': 'Turn 0 done.',
                'tool_calls': [{'name': 'write_file', 'args': {'Path': touched, 'Content': 'x=1\n'}}],
            },
            {
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0 + 2),
                'content': '<USER_REQUEST>\nFollow up turn 1\n</USER_REQUEST>',
            },
            {
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 3),
                'content': 'Turn 1 done.',
                'tool_calls': [{'name': 'write_file', 'args': {'Path': touched, 'Content': 'x=2\n'}}],
            },
        ])
        state = {'in_read': False, 'checks': 0}
        seen_cursors = []
        orig_read = agy_reader.read_session

        def spy_read(ent, cur, *args, **kwargs):
            seen_cursors.append(dict(cur or {}))
            state['in_read'] = True
            state['checks'] = 0
            try:
                return orig_read(ent, cur, *args, **kwargs)
            finally:
                state['in_read'] = False

        def fake_monotonic():
            if not state['in_read']:
                return 100.0
            state['checks'] += 1
            # Allow 2 lines (one 2-line turn) per scan, then cut before the next turn.
            return 100.0 if state['checks'] <= 2 else 102.0

        with unittest.mock.patch('time.monotonic', side_effect=fake_monotonic), \
             unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read):
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        cat = store.open_catalog_db(self.env)
        try:
            row1 = store.get_file_state(cat, 'agy', tpath, cid, self.repo)
        finally:
            cat.close()
        self.assertIsNotNone(row1)
        self.assertEqual(row1['status'], 'partial')
        offset1 = json.loads(row1['cursor'])['offset']
        self.assertGreater(offset1, 0)

        # Second bounded scan under the SAME forced deadline (still no working_dir) must start at
        # saved offset1 and advance to complete turn-1 instead of looping at offset 0.
        with unittest.mock.patch('time.monotonic', side_effect=fake_monotonic), \
             unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read):
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        self.assertEqual(len(seen_cursors), 2)
        self.assertEqual(seen_cursors[1].get('offset'), offset1)
        cat = store.open_catalog_db(self.env)
        try:
            row2 = store.get_file_state(cat, 'agy', tpath, cid, self.repo)
        finally:
            cat.close()
        offset2 = json.loads(row2['cursor'])['offset']
        self.assertGreater(offset2, offset1)
        conn = store.open_project_db(self.repo, self.env)
        try:
            turns = [r['turn_id'] for r in conn.execute(
                "SELECT turn_id FROM turns WHERE client='agy' AND session_id=? ORDER BY turn_id",
                (cid,),
            ).fetchall()]
        finally:
            conn.close()
        self.assertEqual(turns, ['turn-0', 'turn-1'])

    def test_msg0_recovered_after_later_turn_touch_partial_when_workspace_arrives(self):
        cid = 'sess-touch-partial-then-workspace'
        ts0 = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [])
        touched = str(Path(self.repo) / 'later_touched.py')
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0),
                'content': '<USER_REQUEST>\nEarlier prompt msg-0 with no touch\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 100, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 1), 'content': 'Turn 0 reply.',
            },
            {
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0 + 2),
                'content': '<USER_REQUEST>\nTouch turn msg-2\n</USER_REQUEST>',
            },
            {
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 3), 'content': 'Turn 1 edited file.',
                'tool_calls': [{'name': 'write_file', 'args': {'Path': touched, 'Content': 'x=1\n'}}],
            },
            {
                'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0 + 4),
                'content': '<USER_REQUEST>\nFinal turn msg-4\n</USER_REQUEST>',
            },
            {
                'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 5), 'content': 'Turn 2 reply.',
            },
        ])
        state = {'in_read': False, 'checks': 0}
        orig_read = agy_reader.read_session

        def spy_read(*args, **kwargs):
            state['in_read'] = True
            state['checks'] = 0
            try:
                return orig_read(*args, **kwargs)
            finally:
                state['in_read'] = False

        def fake_monotonic():
            if not state['in_read']:
                return 100.0
            state['checks'] += 1
            return 100.0 if state['checks'] <= 4 else 102.0

        # Scan 1 (no workspace metadata yet): stopped partial after turn-1; only msg-2 indexed via touch.
        with unittest.mock.patch('time.monotonic', side_effect=fake_monotonic), \
             unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read):
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        conn = store.open_project_db(self.repo, self.env)
        try:
            before_ids = [r['msg_id'] for r in conn.execute(
                "SELECT msg_id FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid,),
            ).fetchall()]
        finally:
            conn.close()
        self.assertEqual(before_ids, ['msg-2'])

        # Workspace metadata arrives; Scan 2 recovers msg-0 alongside msg-2 and msg-4 with no duplicates.
        _init_summaries_db(self.agy_home, [(cid, 'Touch then ws', '', 0, json.dumps([f'file://{self.repo}']))])
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            for idx, txt in enumerate(('Earlier prompt msg-0 with no touch', 'Touch turn msg-2', 'Final turn msg-4')):
                f.write(json.dumps({
                    'display': txt, 'timestamp': (ts0 + idx * 2) * 1000,
                    'workspace': str(self.repo), 'conversationId': cid,
                }) + '\n')
        importer.import_project(self.repo, env=self.env, budget_seconds=5.0, rebuild=False)
        conn = store.open_project_db(self.repo, self.env)
        try:
            after_rows = [(r['msg_id'], r['origin']) for r in conn.execute(
                "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid,),
            ).fetchall()]
        finally:
            conn.close()
        self.assertEqual(after_rows, [('msg-0', 'operator'), ('msg-2', 'unknown'), ('msg-4', 'operator')])

    def test_foreign_notice_opening_with_quoted_kit_envelope_and_replay_with_literal_closing_tag(self):
        cid = 'sess-foreign-opening-quote'
        ts0 = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [(cid, 'Opening quote test', '', 0, json.dumps([f'file://{self.repo}']))])
        op_prompt = 'Please handle literal closing tag </mrcall-kit-memory> inside operator text.'
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'display': op_prompt,
                'timestamp': ts0 * 1000,
                'workspace': str(self.repo),
                'conversationId': cid,
            }) + '\n')
        opening_quote_notice = (
            '<mrcall-kit-memory kind="startup">quoted snapshot</mrcall-kit-memory>\n\n'
            'This foreign system notice explains the quoted envelope and ends with </mrcall-kit-memory>'
        )
        sup_quote_notice = 'AI_KIT_SUPERVISOR_EVENT quoted supervisory status inside client system notice'
        stop_kit_msg = (
            '<SYSTEM_MESSAGE>\nStop hook blocked termination: '
            '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
        )
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0),
                'content': f'<USER_REQUEST>\n{op_prompt}\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(ts0),
                'content': opening_quote_notice,
            },
            {
                'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(ts0 + 1),
                'content': sup_quote_notice,
            },
            {
                'step_index': 3, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(ts0 + 2),
                'content': stop_kit_msg,
            },
        ])
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            rows = {
                r['msg_id']: (r['origin'], r['text'])
                for r in conn.execute(
                    "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=?",
                    (cid,),
                ).fetchall()
            }
        finally:
            conn.close()
        self.assertEqual(rows['msg-1'], ('client', opening_quote_notice))
        self.assertEqual(rows['msg-2'], ('client', sup_quote_notice))
        self.assertEqual(
            rows['msg-3'],
            ('kit', '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off\n</mrcall-kit-memory>'),
        )

        # Verbatim search: `SYSTEM_MESSAGE` never enters stored/indexed foreign notices,
        # while the actual quoted notice text remains searchable as `client`.
        session_recall_path = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        sysmsg_search = subprocess.run(
            [sys.executable, str(session_recall_path), 'search', 'SYSTEM_MESSAGE', '--project', str(self.repo), '--json'],
            env=self.env, text=True, capture_output=True, check=True,
        )
        self.assertEqual(json.loads(sysmsg_search.stdout), [])
        quoted_search = subprocess.run(
            [sys.executable, str(session_recall_path), 'search', 'quoted', '--project', str(self.repo), '--json'],
            env=self.env, text=True, capture_output=True, check=True,
        )
        quoted_hits = json.loads(quoted_search.stdout)
        self.assertEqual(len(quoted_hits), 2)
        self.assertTrue(all(hit.get('origin') == 'client' for hit in quoted_hits), quoted_hits)

        # Shared origin.classify precedence stays Rule 1 ahead of client_marked_origin=='injected'.
        self.assertEqual(
            origin.classify('<mrcall-kit-memory kind="startup">x</mrcall-kit-memory>', ts0, 'injected', None, True, False),
            ('kit', 'envelope-or-marker'),
        )
        self.assertEqual(
            origin.classify('AI_KIT_SUPERVISOR_EVENT tick', ts0, 'injected', None, True, False),
            ('kit', 'envelope-or-marker'),
        )
        self.assertEqual(
            origin.classify('plain ledger text', ts0, 'injected', None, True, False, known_to_ledger=True),
            ('kit', 'envelope-or-marker'),
        )

        replay = slices.after_compaction_slice(self.repo, 'agy', cid, env=self.env)
        self.assertIn('</mrcall-kit-memory>', replay)
        replay_origin, _ = origin.classify(replay, ts0 + 3, None, None, True, False)
        self.assertEqual(replay_origin, 'kit')

        # Unknown Stop-prefix kind and Stop-prefix envelope followed by foreign prose + closing tag
        # must NOT unwrap or classify as unknown/kit: both remain verbatim `client`.
        cid2 = 'sess-foreign-stop-spoof'
        _init_summaries_db(self.agy_home, [(cid2, 'Spoof stop wrapper', '', 0, json.dumps([f'file://{self.repo}']))])
        unknown_kind_stop = (
            '<SYSTEM_MESSAGE>\nStop hook blocked termination: '
            '<mrcall-kit-memory kind="unknown">foreign</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
        )
        trailing_stop_notice = (
            '<SYSTEM_MESSAGE>\nStop hook blocked termination: '
            '<mrcall-kit-memory kind="checkpoint-request">quoted</mrcall-kit-memory>\n'
            'Foreign trailing text </mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
        )
        tpath2 = _write_transcript(self.agy_home, cid2, [
            {'step_index': 0, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': iso(ts0 + 4), 'content': unknown_kind_stop},
            {'step_index': 1, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': iso(ts0 + 5), 'content': trailing_stop_notice},
        ])
        importer.import_session(self.repo, 'agy', cid2, path=tpath2, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            rows2 = {
                r['msg_id']: (r['origin'], r['text'])
                for r in conn.execute(
                    "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=?",
                    (cid2,),
                ).fetchall()
            }
        finally:
            conn.close()
        self.assertEqual(rows2['msg-0'], ('client', unknown_kind_stop))
        self.assertEqual(rows2['msg-1'], ('client', trailing_stop_notice))

    def test_incremental_same_turn_valid_handoff_replaces_invalid(self):
        cid = 'sess-incremental-handoff-correction'
        req_sec = int(time.time()) + 10
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [(cid, 'Handoff correction', '', 0, json.dumps([f'file://{self.repo}']))])
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(req_sec - 2),
                'content': '<USER_REQUEST>\nPrompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0,
                'created_at': iso(req_sec - 1),
                'content': 'Initial reply.',
            },
            {
                'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(req_sec),
                'content': (
                    '<SYSTEM_MESSAGE>\nStop hook blocked termination: '
                    '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
                ),
            },
            {
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1250, 'cache_read_tokens': 0,
                'created_at': iso(req_sec),
                'content': (
                    '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                    '- Constraints: Only this\n===MRCALL-CHECKPOINT-END==='
                ),
            },
        ])
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertIsNone(checkpoint.latest_valid_checkpoint(conn, 'agy', cid)[2])
        finally:
            conn.close()
        with open(tpath, 'a', encoding='utf-8') as f:
            f.write(json.dumps({
                'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1300, 'cache_read_tokens': 0,
                'created_at': iso(req_sec),
                'content': (
                    '===MRCALL-CHECKPOINT-BEGIN===\n'
                    '## Hand-off\n'
                    '- Goal: Corrected\n- Constraints: None\n- Decided: OK\n'
                    '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                    '===MRCALL-CHECKPOINT-END==='
                ),
            }) + '\n')
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            cp = conn.execute(
                "SELECT turn_id, text, context_tokens, missing_fields_json FROM checkpoints WHERE client='agy' AND session_id=?",
                (cid,),
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(cp)
        self.assertEqual(cp['turn_id'], 'turn-1')
        self.assertEqual(json.loads(cp['missing_fields_json']), [])
        self.assertIn('Corrected', cp['text'])
        self.assertEqual(cp['context_tokens'], 1300)

        # Batch layout 2: when a later 1800-token ordinary turn lands in the SAME scan as the corrected
        # 1300-token hand-off, the checkpoint must still store 1300 (its own occupancy).
        cid_batch = 'sess-batch-handoff-plus-later-turn'
        _init_summaries_db(
            self.agy_home,
            [(cid_batch, 'Batch occupancy', '', 0, json.dumps([f'file://{self.repo}']))],
        )
        tpath_b = _write_transcript(self.agy_home, cid_batch, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(req_sec - 2), 'content': '<USER_REQUEST>\nPrompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0,
                'created_at': iso(req_sec - 1), 'content': 'Initial reply.',
            },
            {
                'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(req_sec),
                'content': '<SYSTEM_MESSAGE>\nStop hook blocked termination: <mrcall-kit-memory kind="checkpoint-request">\nWrite\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>',
            },
            {
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1250, 'cache_read_tokens': 0,
                'created_at': iso(req_sec),
                'content': '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Constraints: Partial\n===MRCALL-CHECKPOINT-END===',
            },
            {
                'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1300, 'cache_read_tokens': 0,
                'created_at': iso(req_sec),
                'content': (
                    '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                    '- Goal: Batch\n- Constraints: None\n- Decided: OK\n'
                    '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                    '===MRCALL-CHECKPOINT-END==='
                ),
            },
            {
                'step_index': 5, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(req_sec + 1), 'content': '<USER_REQUEST>\nNext ordinary turn\n</USER_REQUEST>',
            },
            {
                'step_index': 6, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1800, 'cache_read_tokens': 0,
                'created_at': iso(req_sec + 2), 'content': 'Ordinary reply at 1800 tokens.',
            },
        ])
        importer.import_session(self.repo, 'agy', cid_batch, path=tpath_b, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            cp_b = conn.execute(
                "SELECT context_tokens, missing_fields_json FROM checkpoints WHERE client='agy' AND session_id=?",
                (cid_batch,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(json.loads(cp_b['missing_fields_json']), [])
        self.assertEqual(cp_b['context_tokens'], 1300)

        # Batch layout 3: same-turn follow-up prose headed "## Hand-off status" at 1800 tokens
        # leaves the extracted 1300-token checkpoint block intact and keeps 1300 as its occupancy.
        cid_same_turn = 'sess-same-turn-handoff-status-heading'
        _init_summaries_db(self.agy_home, [(cid_same_turn, 'Same-turn heading', '', 0, json.dumps([f'file://{self.repo}']))])
        tpath_c = _write_transcript(self.agy_home, cid_same_turn, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(req_sec - 2), 'content': '<USER_REQUEST>\nPrompt\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0,
                'created_at': iso(req_sec - 1), 'content': 'Initial reply.',
            },
            {
                'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
                'created_at': iso(req_sec),
                'content': '<SYSTEM_MESSAGE>\nStop hook blocked termination: <mrcall-kit-memory kind="checkpoint-request">\nWrite\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>',
            },
            {
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1300, 'cache_read_tokens': 0,
                'created_at': iso(req_sec),
                'content': (
                    '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                    '- Goal: Keep 1300\n- Constraints: None\n- Decided: OK\n'
                    '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                    '===MRCALL-CHECKPOINT-END==='
                ),
            },
            {
                'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 1800, 'cache_read_tokens': 0,
                'created_at': iso(req_sec),
                'content': '## Hand-off status\nContinuing original work at 1800 tokens.',
            },
        ])
        importer.import_session(self.repo, 'agy', cid_same_turn, path=tpath_c, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            cp_c = conn.execute(
                "SELECT context_tokens, text, missing_fields_json FROM checkpoints WHERE client='agy' AND session_id=?",
                (cid_same_turn,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(json.loads(cp_c['missing_fields_json']), [])
        self.assertIn('Keep 1300', cp_c['text'])
        self.assertEqual(cp_c['context_tokens'], 1300)

    def test_pre_edit_partial_progress_and_mid_scan_workspace_arrival(self):
        # 1. Pre-edit equal-budget progress: first project edit sits in turn-1 beyond Scan 1's 2-line budget.
        cid = 'sess-pre-edit-equal-budget'
        ts0 = int(time.time()) + 5
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        _init_summaries_db(self.agy_home, [])
        touched = str(Path(self.repo) / 'delayed_touch.py')
        tpath = _write_transcript(self.agy_home, cid, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0), 'content': '<USER_REQUEST>\nNon-touch msg-0\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 100, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 1), 'content': 'Turn 0 reply.',
            },
            {
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0 + 2), 'content': '<USER_REQUEST>\nDelayed touch msg-2\n</USER_REQUEST>',
            },
            {
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 3), 'content': 'Turn 1 touch.',
                'tool_calls': [{'name': 'write_file', 'args': {'Path': touched, 'Content': 'x=1\n'}}],
            },
        ])
        state = {'in_read': False, 'checks': 0}
        seen_offsets = []
        orig_read = agy_reader.read_session

        def spy_read(ent, cur, *args, **kwargs):
            seen_offsets.append(cur.get('offset') if isinstance(cur, dict) else None)
            state['in_read'] = True
            state['checks'] = 0
            try:
                return orig_read(ent, cur, *args, **kwargs)
            finally:
                state['in_read'] = False

        def fake_monotonic():
            if not state['in_read']:
                return 100.0
            state['checks'] += 1
            return 100.0 if state['checks'] <= 2 else 102.0

        for _ in range(2):
            with unittest.mock.patch('time.monotonic', side_effect=fake_monotonic), \
                 unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read):
                importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        self.assertIsNone(seen_offsets[0])
        self.assertIsNotNone(seen_offsets[1])
        self.assertGreater(seen_offsets[1], 0)
        conn = store.open_project_db(self.repo, self.env)
        try:
            turns = [r['turn_id'] for r in conn.execute(
                "SELECT turn_id FROM turns WHERE client='agy' AND session_id=? ORDER BY turn_id",
                (cid,),
            ).fetchall()]
        finally:
            conn.close()
        self.assertEqual(turns, ['turn-1'])

        # 2. Metadata becomes visible between session_workspace_known and read_session: msg-0 must still be recovered.
        cid_race = 'sess-mid-scan-ws-race'
        tpath_r = _write_transcript(self.agy_home, cid_race, [
            {
                'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0), 'content': '<USER_REQUEST>\nRace msg-0\n</USER_REQUEST>',
            },
            {
                'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 100, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 1), 'content': 'Turn 0 reply.',
            },
            {
                'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                'created_at': iso(ts0 + 2), 'content': '<USER_REQUEST>\nRace msg-2 touch\n</USER_REQUEST>',
            },
            {
                'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                'created_at': iso(ts0 + 3), 'content': 'Turn 1 touch.',
                'tool_calls': [{'name': 'write_file', 'args': {'Path': touched, 'Content': 'x=2\n'}}],
            },
        ])
        cat = store.open_catalog_db(self.env)
        try:
            st_info = os.stat(tpath_r)
            turn0_offset = len(Path(tpath_r).read_text(encoding='utf-8').splitlines(keepends=True)[0].encode('utf-8')) + \
                           len(Path(tpath_r).read_text(encoding='utf-8').splitlines(keepends=True)[1].encode('utf-8'))
            store.put_file_state(
                cat, 'agy', tpath_r, self.repo, 'session', cid_race,
                st_info.st_ino, st_info.st_size, {'offset': turn0_offset, 'turn_idx': 1}, 'partial', ts0,
                None, own_belongs=None,
            )
            cat.commit()
        finally:
            cat.close()
        orig_ws_known = agy_reader.session_workspace_known

        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps({'display': 'Race msg-0', 'timestamp': ts0 * 1000,
                                'conversationId': cid_race}) + '\n')
            f.write(json.dumps({'display': 'Race msg-2 touch', 'timestamp': (ts0 + 2) * 1000,
                                'conversationId': cid_race}) + '\n')

        def ws_arrives_after_check(ent, *args, **kwargs):
            # Simulate summaries.db metadata committing just after pre-read workspace check returns False.
            _init_summaries_db(self.agy_home, [(cid_race, 'Race ws', '', 0, json.dumps([f'file://{self.repo}']))])
            return False

        with unittest.mock.patch.object(agy_reader, 'session_workspace_known', side_effect=ws_arrives_after_check):
            importer.import_session(self.repo, 'agy', cid_race, path=tpath_r, env=self.env)
        del orig_ws_known
        conn = store.open_project_db(self.repo, self.env)
        try:
            race_ids = [(r['msg_id'], r['origin']) for r in conn.execute(
                "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid_race,),
            ).fetchall()]
        finally:
            conn.close()
        self.assertEqual(race_ids, [('msg-0', 'operator'), ('msg-2', 'operator')])

    def test_checkpoint_absent_metrics_and_same_turn_compaction_parity(self):
        req_sec = int(time.time()) + 20
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

        # 1. Hand-off without usage metrics must stay None rather than borrowing 1800 from later prose.
        cid_nom = 'sess-handoff-no-metrics'
        _init_summaries_db(self.agy_home, [(cid_nom, 'No metrics', '', 0, json.dumps([f'file://{self.repo}']))])
        tpath_nom = _write_transcript(self.agy_home, cid_nom, [
            {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
             'created_at': iso(req_sec - 2), 'content': '<USER_REQUEST>\nPrompt\n</USER_REQUEST>'},
            {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
             'created_at': iso(req_sec),
             'content': ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                         '- Goal: Metricless\n- Constraints: None\n- Decided: OK\n'
                         '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                         '===MRCALL-CHECKPOINT-END===')},
            {'step_index': 2, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
             'input_tokens': 1800, 'cache_read_tokens': 0, 'created_at': iso(req_sec + 1),
             'content': 'Later prose at 1800 tokens.'},
        ])
        importer.import_session(self.repo, 'agy', cid_nom, path=tpath_nom, env=self.env)

        # 2. Valid 1300-token block replaced by metricless valid block resets context_tokens to None.
        cid_rep = 'sess-handoff-replaced-by-metricless'
        _init_summaries_db(self.agy_home, [(cid_rep, 'Replaced metricless', '', 0, json.dumps([f'file://{self.repo}']))])
        tpath_rep = _write_transcript(self.agy_home, cid_rep, [
            {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
             'created_at': iso(req_sec - 2), 'content': '<USER_REQUEST>\nPrompt\n</USER_REQUEST>'},
            {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
             'input_tokens': 1300, 'cache_read_tokens': 0, 'created_at': iso(req_sec),
             'content': ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                         '- Goal: First\n- Constraints: None\n- Decided: OK\n'
                         '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                         '===MRCALL-CHECKPOINT-END===')},
            {'step_index': 2, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
             'created_at': iso(req_sec + 1),
             'content': ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                         '- Goal: Replacement\n- Constraints: None\n- Decided: OK\n'
                         '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                         '===MRCALL-CHECKPOINT-END===')},
        ])
        importer.import_session(self.repo, 'agy', cid_rep, path=tpath_rep, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            tok_nom = conn.execute(
                "SELECT context_tokens FROM checkpoints WHERE client='agy' AND session_id=?", (cid_nom,),
            ).fetchone()['context_tokens']
            row_rep = conn.execute(
                "SELECT context_tokens, text FROM checkpoints WHERE client='agy' AND session_id=?", (cid_rep,),
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(tok_nom)
        self.assertIsNone(row_rep['context_tokens'])
        self.assertIn('Replacement', row_rep['text'])

        # 3. Same-turn compaction: 1-import vs 2-import layouts must yield identical timestamp ordering.
        def build_steps():
            return [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                 'created_at': iso(req_sec - 5), 'content': '<USER_REQUEST>\nCompact mid-turn\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'input_tokens': 1300, 'cache_read_tokens': 0, 'created_at': iso(req_sec),
                 'content': ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                             '- Goal: Mid\n- Constraints: None\n- Decided: OK\n'
                             '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                             '===MRCALL-CHECKPOINT-END===')},
                {'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT',
                 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': iso(req_sec + 2), 'content': ''},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'input_tokens': 900, 'cache_read_tokens': 0, 'created_at': iso(req_sec + 4),
                 'content': 'Continuing after compaction at 900 tokens.'},
            ]

        cid_one = 'sess-same-turn-compact-one'
        cid_two = 'sess-same-turn-compact-two'
        _init_summaries_db(self.agy_home, [
            (cid_one, 'One scan', '', 0, json.dumps([f'file://{self.repo}'])),
            (cid_two, 'Two scans', '', 0, json.dumps([f'file://{self.repo}'])),
        ])
        tpath_one = _write_transcript(self.agy_home, cid_one, build_steps())
        tpath_two = _write_transcript(self.agy_home, cid_two, build_steps()[:2])
        importer.import_session(self.repo, 'agy', cid_one, path=tpath_one, env=self.env)
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)
        with open(tpath_two, 'a', encoding='utf-8') as f:
            for st in build_steps()[2:]:
                f.write(json.dumps(st) + '\n')
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            for session in (cid_one, cid_two):
                rows = conn.execute(
                    "SELECT at FROM compactions WHERE client='agy' AND session_id=?", (session,),
                ).fetchall()
                self.assertEqual([row['at'] for row in rows], [req_sec + 2])
        finally:
            conn.close()

    def test_bounded_split_open_turn_preserves_prompt_without_workspace(self):
        _init_summaries_db(self.agy_home, [])
        ts0 = int(time.time()) + 30
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        touched = str(self.repo / 'open_turn_touch.py')

        def make_steps():
            return [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': iso(ts0), 'content': '<USER_REQUEST>\nPreserve open turn prompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 120, 'cache_read_tokens': 0,
                    'created_at': iso(ts0 + 2), 'content': 'Updated touched file.',
                    'tool_calls': [{'name': 'write_file', 'args': {'Path': touched, 'Content': 'x = 1\n'}}],
                },
            ]

        cid_single = 'sess-open-split-single'
        _write_transcript(self.agy_home, cid_single, make_steps())
        importer.import_project(self.repo, env=self.env, budget_seconds=5.0, rebuild=False)

        cid_split = 'sess-open-split-two'
        _write_transcript(self.agy_home, cid_split, make_steps())
        state = {'in_read': False, 'checks': 0}
        seen_offsets = []
        orig_read = agy_reader.read_session

        def spy_read(ent, cur, *args, **kwargs):
            seen_offsets.append(cur.get('offset') if isinstance(cur, dict) else None)
            state['in_read'] = True
            state['checks'] = 0
            try:
                return orig_read(ent, cur, *args, **kwargs)
            finally:
                state['in_read'] = False

        def fake_monotonic():
            if not state['in_read']:
                return 100.0
            state['checks'] += 1
            return 100.0 if state['checks'] <= 1 else 102.0

        with unittest.mock.patch('time.monotonic', side_effect=fake_monotonic), \
             unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read):
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        importer.import_project(self.repo, env=self.env, budget_seconds=5.0, rebuild=False)

        self.assertIsNone(seen_offsets[0])
        self.assertIsNotNone(seen_offsets[1])
        self.assertGreater(seen_offsets[1], 0)

        conn = store.open_project_db(self.repo, self.env)
        try:
            def fetch_rows(cid):
                turns = [r['turn_id'] for r in conn.execute(
                    "SELECT turn_id FROM turns WHERE client='agy' AND session_id=? ORDER BY turn_id",
                    (cid,),
                ).fetchall()]
                msgs = [(r['msg_id'], r['turn_id'], r['text']) for r in conn.execute(
                    "SELECT msg_id, turn_id, text FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                    (cid,),
                ).fetchall()]
                return turns, msgs

            single_rows = fetch_rows(cid_single)
            split_rows = fetch_rows(cid_split)
        finally:
            conn.close()
        self.assertEqual(single_rows, (['turn-0'], [('msg-0', 'turn-0', 'Preserve open turn prompt')]))
        self.assertEqual(split_rows, single_rows)

    def test_incremental_metricless_checkpoint_replacement_clears_tokens(self):
        req_sec = int(time.time()) + 40
        iso = lambda ts: datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

        def build_steps():
            return [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                 'created_at': iso(req_sec - 5), 'content': '<USER_REQUEST>\nReplace block\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'input_tokens': 1300, 'cache_read_tokens': 0, 'created_at': iso(req_sec),
                 'content': ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                             '- Goal: Initial 1300\n- Constraints: None\n- Decided: OK\n'
                             '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                             '===MRCALL-CHECKPOINT-END===')},
                {'step_index': 2, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'created_at': iso(req_sec + 1),
                 'content': ('===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                             '- Goal: Replacement Metricless\n- Constraints: None\n- Decided: OK\n'
                             '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                             '===MRCALL-CHECKPOINT-END===')},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'input_tokens': 1700, 'cache_read_tokens': 0, 'created_at': iso(req_sec + 2),
                 'content': 'Follow-up answer at 1700 tokens.'},
            ]

        cid_one = 'sess-metricless-rep-one'
        cid_two = 'sess-metricless-rep-two'
        _init_summaries_db(self.agy_home, [
            (cid_one, 'One scan rep', '', 0, json.dumps([f'file://{self.repo}'])),
            (cid_two, 'Two scans rep', '', 0, json.dumps([f'file://{self.repo}'])),
        ])
        tpath_one = _write_transcript(self.agy_home, cid_one, build_steps())
        tpath_two = _write_transcript(self.agy_home, cid_two, build_steps()[:2])
        importer.import_session(self.repo, 'agy', cid_one, path=tpath_one, env=self.env)
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)
        with open(tpath_two, 'a', encoding='utf-8') as f:
            for st in build_steps()[2:]:
                f.write(json.dumps(st) + '\n')
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            row_one = conn.execute(
                "SELECT context_tokens, text FROM checkpoints WHERE client='agy' AND session_id=?", (cid_one,),
            ).fetchone()
            row_two = conn.execute(
                "SELECT context_tokens, text FROM checkpoints WHERE client='agy' AND session_id=?", (cid_two,),
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(row_one['context_tokens'])
        self.assertIsNone(row_two['context_tokens'])
        self.assertIn('Replacement Metricless', row_one['text'])
        self.assertIn('Replacement Metricless', row_two['text'])

        # A (1300) -> B -> A (no metrics) split after first A must update timestamp, and clear tokens.
        def build_aba_steps():
            block_a = (
                '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                '- Goal: Same A\n- Constraints: None\n- Decided: OK\n'
                '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                '===MRCALL-CHECKPOINT-END==='
            )
            block_b = (
                '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                '- Goal: Intermediate B\n- Constraints: None\n- Decided: OK\n'
                '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                '===MRCALL-CHECKPOINT-END==='
            )
            return [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                 'created_at': iso(req_sec - 5), 'content': '<USER_REQUEST>\nA-B-A\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'input_tokens': 1300, 'cache_read_tokens': 0, 'created_at': iso(req_sec),
                 'content': block_a},
                {'step_index': 2, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'input_tokens': 1400, 'cache_read_tokens': 0, 'created_at': iso(req_sec + 1),
                 'content': block_b},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon',
                 'created_at': iso(req_sec + 2), 'content': block_a},
            ]

        cid_aba_one = 'sess-aba-one'
        cid_aba_two = 'sess-aba-two'
        _init_summaries_db(self.agy_home, [
            (cid_aba_one, 'ABA one', '', 0, json.dumps([f'file://{self.repo}'])),
            (cid_aba_two, 'ABA two', '', 0, json.dumps([f'file://{self.repo}'])),
        ])
        t_aba_one = _write_transcript(self.agy_home, cid_aba_one, build_aba_steps())
        t_aba_two = _write_transcript(self.agy_home, cid_aba_two, build_aba_steps()[:2])
        importer.import_session(self.repo, 'agy', cid_aba_one, path=t_aba_one, env=self.env)
        importer.import_session(self.repo, 'agy', cid_aba_two, path=t_aba_two, env=self.env)
        with open(t_aba_two, 'a', encoding='utf-8') as f:
            for st in build_aba_steps()[2:]:
                f.write(json.dumps(st) + '\n')
        importer.import_session(self.repo, 'agy', cid_aba_two, path=t_aba_two, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            aba_one_row = conn.execute(
                "SELECT at, context_tokens FROM checkpoints WHERE client='agy' AND session_id=?", (cid_aba_one,),
            ).fetchone()
            aba_two_row = conn.execute(
                "SELECT at, context_tokens FROM checkpoints WHERE client='agy' AND session_id=?", (cid_aba_two,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual((aba_one_row['at'], aba_one_row['context_tokens']), (float(req_sec + 2), None))
        self.assertEqual(
            (aba_two_row['at'], aba_two_row['context_tokens']),
            (aba_one_row['at'], aba_one_row['context_tokens']),
        )


class TestAgyNativeIsolation(unittest.TestCase):
    @staticmethod
    def _load_native_module():
        import importlib.util
        mod_path = Path(__file__).resolve().parent / 'memory_agy_native.py'
        spec = importlib.util.spec_from_file_location('memory_agy_native', mod_path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module

    def test_resolve_auth_home_rejects_missing_and_live_home_paths(self):
        native = self._load_native_module()
        live_home = native._real_user_home()
        clean_env = {k: v for k, v in os.environ.items() if k != 'AGY_PROBE_AUTH_HOME'}
        with unittest.mock.patch.dict(os.environ, clean_env, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'Missing disposable Antigravity auth home'):
                native._resolve_auth_home(None)
            with self.assertRaisesRegex(RuntimeError, 'Refusing auth home inside live user home'):
                native._resolve_auth_home(str(live_home))
            with self.assertRaisesRegex(RuntimeError, 'Refusing auth home inside live user home'):
                native._resolve_auth_home(str(live_home / '.gemini' / 'antigravity-cli'))

    def test_prepare_probe_home_and_env_never_touch_live_home(self):
        native = self._load_native_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            locked_home = root / 'locked_live_home'
            locked_home.mkdir()
            os.chmod(locked_home, 0o000)
            auth_home = root / 'disposable_auth_home'
            auth_state = auth_home / '.gemini' / 'antigravity-cli'
            auth_state.mkdir(parents=True)
            (auth_state / 'antigravity-oauth-token-unified').write_text('disposable-oauth-payload', encoding='utf-8')
            (auth_state / 'antigravity-oauth-token-unified-session').write_text('', encoding='utf-8')
            probe_home = root / 'probe_home'
            ws = root / 'probe_ws'
            ws.mkdir()
            try:
                fake_env = {
                    'HOME': str(locked_home),
                    'AGY_PROBE_AUTH_HOME': str(auth_home),
                    'ANTIGRAVITY_CONVERSATION_ID': 'live-cid',
                    'MRCALL_KIT_HOME': '/live/kit',
                    'GIT_CONFIG_GLOBAL': '/live/gitconfig',
                }
                with unittest.mock.patch.dict(os.environ, fake_env, clear=True), \
                     unittest.mock.patch.object(Path, 'home', side_effect=AssertionError('Path.home must not be called')):
                    resolved = native._resolve_auth_home(None)
                    self.assertEqual(resolved, auth_home.resolve())
                    agy_state = native._prepare_probe_home(probe_home, [ws], resolved)
                    iso_env = native._isolated_env(probe_home)
                self.assertEqual(
                    (agy_state / 'antigravity-oauth-token-unified').read_text(encoding='utf-8'),
                    'disposable-oauth-payload',
                )
                self.assertTrue((agy_state / 'antigravity-oauth-token-unified-session').is_file())
                self.assertTrue((agy_state / 'installation_id').read_text(encoding='utf-8').strip())
                self.assertEqual(iso_env['HOME'], str(probe_home))
                self.assertNotIn('AGY_PROBE_AUTH_HOME', iso_env)
                self.assertNotIn('ANTIGRAVITY_CONVERSATION_ID', iso_env)
                self.assertEqual(iso_env['MRCALL_KIT_HOME'], str(probe_home / '.config' / 'mrcall-ai-kit'))
            finally:
                os.chmod(locked_home, 0o700)

    def test_rejects_symlinked_live_home_credentials_and_live_out_dir(self):
        native = self._load_native_module()
        live_home = native._real_user_home()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Symlinked credential directory (.gemini/antigravity-cli -> live home)
            sym_dir_auth = root / 'sym_dir_auth'
            (sym_dir_auth / '.gemini').mkdir(parents=True)
            (sym_dir_auth / '.gemini' / 'antigravity-cli').symlink_to(live_home / '.gemini' / 'antigravity-cli')
            with self.assertRaisesRegex(RuntimeError, 'Refusing auth directory inside live user home'):
                native._resolve_auth_home(str(sym_dir_auth))

            # 2. Symlinked credential token file pointing into live home
            sym_tok_auth = root / 'sym_tok_auth'
            tok_dir = sym_tok_auth / '.gemini' / 'antigravity-cli'
            tok_dir.mkdir(parents=True)
            (tok_dir / 'antigravity-oauth-token-unified').symlink_to(live_home / '.gemini' / 'antigravity-cli' / 'token')
            with self.assertRaisesRegex(RuntimeError, 'Refusing credential file inside live user home'):
                native._resolve_auth_home(str(sym_tok_auth))

            # 3. Symlinked installation_id pointing into live home
            sym_id_auth = root / 'sym_id_auth'
            id_dir = sym_id_auth / '.gemini' / 'antigravity-cli'
            id_dir.mkdir(parents=True)
            (id_dir / 'antigravity-oauth-token-unified').write_text('ok', encoding='utf-8')
            (id_dir / 'installation_id').symlink_to(live_home / '.gemini' / 'antigravity-cli' / 'installation_id')
            with self.assertRaisesRegex(RuntimeError, 'Refusing installation_id inside live user home'):
                native._resolve_auth_home(str(sym_id_auth))

            # Valid disposable auth for --out-dir failure tests
            good_auth = root / 'good_auth'
            (good_auth / '.gemini' / 'antigravity-cli').mkdir(parents=True)
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text('ok', encoding='utf-8')

            # 4. Direct live-home --out-dir rejected before creation
            with self.assertRaisesRegex(RuntimeError, 'Refusing output dir inside live user home'):
                native.main(['--out-dir', str(live_home / '.cache' / 'should_not_exist'), '--auth-home', str(good_auth)])

            # 5. Symlinked --out-dir pointing into live home rejected before creation
            sym_out = root / 'sym_out_link'
            sym_out.symlink_to(live_home)
            with self.assertRaisesRegex(RuntimeError, 'Refusing output dir inside live user home'):
                native.main(['--out-dir', str(sym_out / 'sub_probe'), '--auth-home', str(good_auth)])

            # 6. Disposable --out-dir is NOT created when --auth-home validation fails
            missing_out = root / 'uncreated_probe_out'
            clean_env = {k: v for k, v in os.environ.items() if k != 'AGY_PROBE_AUTH_HOME'}
            with unittest.mock.patch.dict(os.environ, clean_env, clear=True):
                with self.assertRaisesRegex(RuntimeError, 'Missing disposable Antigravity auth home'):
                    native.main(['--out-dir', str(missing_out)])
            self.assertFalse(missing_out.exists())

    def test_rejects_nested_output_symlinks_and_isolates_version_home(self):
        native = self._load_native_module()
        live_home = native._real_user_home()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_auth = root / 'good_auth'
            (good_auth / '.gemini' / 'antigravity-cli').mkdir(parents=True)
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text('ok', encoding='utf-8')

            # 1. Pre-existing symlinked summary.json pointing into live home fails before subprocess or case dir creation
            out1 = root / 'out_sym_summary'
            out1.mkdir()
            (out1 / 'summary.json').symlink_to(live_home / 'leak_summary.json')
            with unittest.mock.patch.object(native.subprocess, 'run') as mock_run:
                with self.assertRaisesRegex(RuntimeError, 'Refusing symlinked summary file'):
                    native.main(['--out-dir', str(out1), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall'])
                mock_run.assert_not_called()
            self.assertFalse((out1 / 'install_activate_uninstall').exists())

            # 2. Pre-existing symlinked case directory pointing into live home fails before subprocess
            out2 = root / 'out_sym_case'
            out2.mkdir()
            (out2 / 'install_activate_uninstall').symlink_to(live_home / 'leak_case')
            with unittest.mock.patch.object(native.subprocess, 'run') as mock_run:
                with self.assertRaisesRegex(RuntimeError, 'Refusing symlinked case dir'):
                    native.main(['--out-dir', str(out2), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall'])
                mock_run.assert_not_called()

            # 3. Pre-existing symlinked _version_home is ignored; agy --version uses a fresh subdir inside out_dir
            out3 = root / 'out_sym_version'
            out3.mkdir()
            (out3 / '_version_home').symlink_to(live_home / 'leak_version')
            recorded_envs: list[dict[str, str]] = []

            def fake_subproc_run(cmd, **kwargs):
                recorded_envs.append(dict(kwargs.get('env') or {}))
                return subprocess.CompletedProcess(cmd, 0, stdout='1.5.30\n', stderr='')

            with unittest.mock.patch.object(native.subprocess, 'run', side_effect=fake_subproc_run), \
                 unittest.mock.patch.dict(native.CASE_FNS, {'install_activate_uninstall': lambda _o, _a: {'mode': 'ok'}}):
                rc = native.main(['--out-dir', str(out3), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall'])
            self.assertEqual(rc, 0)
            self.assertEqual(len(recorded_envs), 1)
            ver_home_used = Path(recorded_envs[0]['HOME'])
            self.assertTrue(ver_home_used.is_relative_to(out3.resolve()))
            self.assertEqual(ver_home_used.parent, out3.resolve())
            self.assertNotEqual(ver_home_used.name, '_version_home')
            self.assertFalse(ver_home_used.is_relative_to(live_home))
            self.assertTrue((out3 / 'summary.json').is_file())
            self.assertFalse((out3 / 'summary.json').is_symlink())

    def test_atomic_summary_write_protects_hard_linked_file(self):
        native = self._load_native_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_auth = root / 'good_auth'
            (good_auth / '.gemini' / 'antigravity-cli').mkdir(parents=True)
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text('ok', encoding='utf-8')
            linked_target = root / 'original_target.json'
            linked_target.write_text('DO_NOT_OVERWRITE', encoding='utf-8')
            out = root / 'out_hardlink'
            out.mkdir()
            summary = out / 'summary.json'
            os.link(linked_target, summary)
            self.assertEqual(summary.stat().st_nlink, 2)

            def fake_subproc_run(cmd, **_kwargs):
                return subprocess.CompletedProcess(cmd, 0, stdout='1.5.30\n', stderr='')

            with unittest.mock.patch.object(native.subprocess, 'run', side_effect=fake_subproc_run), \
                 unittest.mock.patch.dict(native.CASE_FNS, {'install_activate_uninstall': lambda _o, _a: {'mode': 'ok'}}):
                rc = native.main(['--out-dir', str(out), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall'])
            self.assertEqual(rc, 0)
            self.assertEqual(linked_target.read_text(encoding='utf-8'), 'DO_NOT_OVERWRITE')
            self.assertNotEqual(summary.stat().st_ino, linked_target.stat().st_ino)
            self.assertEqual(summary.stat().st_nlink, 1)
            self.assertEqual(json.loads(summary.read_text(encoding='utf-8'))['agy_version'], '1.5.30')

    def test_isolated_env_strips_shell_and_python_startup_vars(self):
        native = self._load_native_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / 'bash_env_ran.txt'
            bash_env_script = root / 'hostile_bash_env.sh'
            bash_env_script.write_text(f'echo LEAKED > "{marker}"\n', encoding='utf-8')
            probe_home = root / 'probe_home'
            probe_home.mkdir()
            polluted = {
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                'BASH_ENV': str(bash_env_script),
                'ENV': str(bash_env_script),
                'CDPATH': '/tmp',
                'GLOBIGNORE': '*',
                'ZDOTDIR': str(root),
                'PROMPT_COMMAND': 'echo pwn',
                'PYTHONSTARTUP': str(bash_env_script),
                'PYTHONPATH': str(root),
                'PYTHONUSERBASE': str(root),
                'PYTHONHOME': str(root),
                'BASH_FUNC_probe%%': '() { echo pwn; }',
                'CODEX_HOME': '/live/.codex',
                'CLAUDE_FOO': '1',
                'OPENCODE_BAR': '1',
            }
            with unittest.mock.patch.dict(os.environ, polluted, clear=True):
                iso = native._isolated_env(probe_home)
            for banned in (
                'BASH_ENV', 'ENV', 'CDPATH', 'GLOBIGNORE', 'ZDOTDIR', 'PROMPT_COMMAND',
                'PYTHONSTARTUP', 'PYTHONPATH', 'PYTHONUSERBASE', 'PYTHONHOME',
                'BASH_FUNC_probe%%', 'CLAUDE_FOO', 'OPENCODE_BAR',
            ):
                self.assertNotIn(banned, iso)
            self.assertEqual(iso['CODEX_HOME'], str(probe_home / '.codex'))
            subprocess.run(['bash', '-c', 'true'], env=iso, check=True)
            self.assertFalse(marker.exists())

    def test_redirects_tmpdir_to_probe_home_and_resolves_symlink_parent(self):
        native = self._load_native_module()
        live_home = native._real_user_home()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            probe_home = root / 'probe_home'
            probe_home.mkdir()
            live_tmp = str(live_home / '.blocked_tmp_dir')
            env_with_live_tmp = {
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                'TMPDIR': live_tmp,
                'TEMP': live_tmp,
                'TMP': live_tmp,
            }
            with unittest.mock.patch.dict(os.environ, env_with_live_tmp, clear=True):
                iso = native._isolated_env(probe_home)
            expected_tmp = str(probe_home / '.tmp')
            self.assertEqual(iso['TMPDIR'], expected_tmp)
            self.assertEqual(iso['TEMP'], expected_tmp)
            self.assertEqual(iso['TMP'], expected_tmp)
            self.assertEqual(iso['XDG_CACHE_HOME'], str(probe_home / '.cache'))
            self.assertTrue((probe_home / '.tmp').is_dir())
            installer = native.REPO_ROOT / 'install.sh'
            dry = subprocess.run(
                [str(installer), '--environment', 'agy', '--features', 'doc-harness',
                 '--mode', 'copy', '--on-exist', 'overwrite', '--yes', '--dry-run'],
                env=iso, capture_output=True, text=True, check=True,
            )
            self.assertIn('install', dry.stdout.lower())

            # Symlink followed by `..` resolves target's parent (POSIX), not lexical link's parent
            real_parent = root / 'real_parent'
            real_child = real_parent / 'real_child'
            real_child.mkdir(parents=True)
            sym_safe = root / 'link_dir'
            sym_safe.symlink_to(real_child)
            self.assertEqual(native._ensure_outside_live_home(sym_safe / '..', 'test path'), real_parent.resolve())

            sym_live = root / 'link_live'
            sym_live.symlink_to(live_home / '.gemini')
            with self.assertRaisesRegex(RuntimeError, 'inside live user home|inaccessible path'):
                native._ensure_outside_live_home(sym_live / '..', 'test path')

    def test_rejects_inaccessible_traversal_before_auth_and_allows_new_nested_out_dir(self):
        native = self._load_native_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            locked = root / 'locked_nohome'
            locked.mkdir()
            reg_file = root / 'regular_file.log'
            reg_file.write_text('log\n', encoding='utf-8')
            sym_dot = root / 'sym_to_reg_dot'
            sym_dot.symlink_to(str(reg_file) + '/.')
            sym_slash = root / 'sym_to_reg_slash'
            sym_slash.symlink_to(str(reg_file) + '/')
            sym_tok_auth = root / 'sym_tok_dot_auth'
            (sym_tok_auth / '.gemini' / 'antigravity-cli').mkdir(parents=True)
            (sym_tok_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').symlink_to(str(reg_file) + '/.')
            sym_tok_slash_auth = root / 'sym_tok_slash_auth'
            (sym_tok_slash_auth / '.gemini' / 'antigravity-cli').mkdir(parents=True)
            (sym_tok_slash_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').symlink_to(str(reg_file) + '/')

            os.chmod(locked, 0o000)
            clean_env = {k: v for k, v in os.environ.items() if k != 'AGY_PROBE_AUTH_HOME'}
            try:
                with unittest.mock.patch.dict(os.environ, clean_env, clear=True):
                    for bad_resolver_arg in (
                        str(locked / 'unknown' / '..' / '..'),
                        str(locked) + '/..',
                        str(locked) + '/.',
                        str(reg_file) + '/..',
                        str(reg_file) + '/.',
                        str(reg_file) + '/',
                        str(sym_dot),
                        str(sym_slash),
                    ):
                        with self.assertRaisesRegex(RuntimeError, 'inaccessible path'):
                            native._resolve_out_dir(bad_resolver_arg)
                        with self.assertRaisesRegex(RuntimeError, 'inaccessible path'):
                            native._resolve_auth_home(bad_resolver_arg)
                        with self.assertRaisesRegex(RuntimeError, 'inaccessible path'):
                            native.main(['--out-dir', bad_resolver_arg, '--case', 'install_activate_uninstall'])
                    for bad_sym_tok_auth in (str(sym_tok_auth), str(sym_tok_slash_auth)):
                        with self.assertRaisesRegex(RuntimeError, 'inaccessible path'):
                            native._resolve_auth_home(bad_sym_tok_auth)
                    for bad_direct_out in (str(locked), str(reg_file)):
                        with self.assertRaisesRegex(RuntimeError, 'inaccessible path'):
                            native.main(['--out-dir', bad_direct_out, '--case', 'install_activate_uninstall'])
            finally:
                os.chmod(locked, 0o700)

            good_auth = root / 'good_auth'
            (good_auth / '.gemini' / 'antigravity-cli').mkdir(parents=True)
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text('ok', encoding='utf-8')
            nested_out = root / 'new_parent' / 'nested_out'

            def fake_subproc_run(cmd, **_kwargs):
                return subprocess.CompletedProcess(cmd, 0, stdout='1.5.30\n', stderr='')

            with unittest.mock.patch.object(native.subprocess, 'run', side_effect=fake_subproc_run), \
                 unittest.mock.patch.dict(native.CASE_FNS, {'install_activate_uninstall': lambda _o, _a: {'mode': 'ok'}}):
                rc = native.main(['--out-dir', str(nested_out), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall'])
            self.assertEqual(rc, 0)
            self.assertTrue((nested_out / 'summary.json').is_file())


class TestAgyMixedHistoryAlignment(unittest.TestCase):
    """Regression coverage for interleaving session-bound and loose history entries in `_align_agy_prompts`."""

    @staticmethod
    def _cli_env(home, kit_home, mem_home):
        env = {
            'HOME': str(home),
            'MRCALL_KIT_HOME': str(kit_home),
            'MRCALL_KIT_MEMORY_HOME': str(mem_home),
            'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
        }
        for var in ('TMPDIR', 'SQLITE_TMPDIR'):
            val = os.environ.get(var)
            if val:
                env[var] = val
        return env

    def _run_case(self, hist_rows, steps, cid='cid-mixed-1'):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'Mixed', '', 0, json.dumps([repo.as_uri()]))])
            rendered_rows = [
                {**r, 'workspace': str(repo)} if r.get('workspace') == '{repo}' else r
                for r in hist_rows
            ]
            (agy_home / 'history.jsonl').write_text(
                ''.join(json.dumps(r) + '\n' for r in rendered_rows), encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, steps)
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                importer.import_session(repo, 'agy', cid, path=tpath, working_dir=str(repo), env=env)
                conn = store.open_project_db(repo, env)
                try:
                    return conn.execute(
                        "SELECT msg_id, origin, reference FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                        (cid,),
                    ).fetchall()
                finally:
                    conn.close()

    def test_interleaved_loose_and_session_identical_prompts_align_both(self):
        t0 = datetime.datetime(2026, 12, 11, 12, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=20)
        cid = 'cid-mixed-1'
        hist = [
            {'display': 'Repeat check', 'timestamp': int(t0.timestamp() * 1000), 'workspace': '{repo}'},
            {'display': 'Repeat check', 'timestamp': int(t1.timestamp() * 1000), 'workspace': '{repo}', 'conversationId': cid},
        ]
        steps = [
            {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepeat check\n</USER_REQUEST>'},
            {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 100, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'r0'},
            {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepeat check\n</USER_REQUEST>'},
            {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'r1'},
        ]
        rows = self._run_case(hist, steps, cid=cid)
        self.assertEqual([r['origin'] for r in rows], ['operator', 'operator'])
        self.assertNotEqual(rows[0]['reference'], rows[1]['reference'])

        # Importing only the second message must match the in-tolerance t1 entry, never t0.
        second_only = self._run_case(hist, steps[2:], cid=cid)
        self.assertEqual(len(second_only), 1)
        self.assertEqual(second_only[0]['origin'], 'operator')
        self.assertEqual(second_only[0]['reference'], rows[1]['reference'])

        # Reversed history pool order (session first at t0, loose second at t1) must also classify both.
        rev_hist = [
            {'display': 'Repeat check', 'timestamp': int(t0.timestamp() * 1000), 'workspace': '{repo}', 'conversationId': cid},
            {'display': 'Repeat check', 'timestamp': int(t1.timestamp() * 1000), 'workspace': '{repo}'},
        ]
        rev_rows = self._run_case(rev_hist, steps, cid=cid)
        self.assertEqual([r['origin'] for r in rev_rows], ['operator', 'operator'])
        self.assertNotEqual(rev_rows[0]['reference'], rev_rows[1]['reference'])

    def test_loose_ping_does_not_collide_with_session_loose_colon_ping(self):
        t0 = datetime.datetime(2026, 12, 11, 13, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=20)
        cid = 'cid-prefix-1'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'PrefixCheck', '', 0, json.dumps([repo.as_uri()]))])
            hist_1 = [{'display': 'ping', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo)}]
            steps_1 = [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nping\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 100, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'pong'},
            ]
            (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_1), encoding='utf-8')
            tpath = _write_transcript(agy_home, cid, steps_1)
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                importer.import_session(repo, 'agy', cid, path=tpath, working_dir=str(repo), env=env)
                hist_2 = hist_1 + [{'display': 'loose:ping', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}]
                steps_2 = steps_1 + [
                    {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nloose:ping\n</USER_REQUEST>'},
                    {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'pong2'},
                ]
                (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_2), encoding='utf-8')
                _write_transcript(agy_home, cid, steps_2)
                importer.import_session(repo, 'agy', cid, path=tpath, working_dir=str(repo), env=env)
                conn = store.open_project_db(repo, env)
                try:
                    inc_rows = [
                        (r['msg_id'], r['origin'], r['reference'])
                        for r in conn.execute(
                            "SELECT msg_id, origin, reference FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                            (cid,),
                        ).fetchall()
                    ]
                finally:
                    conn.close()
                importer.import_project(repo, env=env, clients=('agy',), rebuild=True)
                conn = store.open_project_db(repo, env)
                try:
                    reb_rows = [
                        (r['msg_id'], r['origin'], r['reference'])
                        for r in conn.execute(
                            "SELECT msg_id, origin, reference FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                            (cid,),
                        ).fetchall()
                    ]
                finally:
                    conn.close()
            self.assertEqual([r[1] for r in inc_rows], ['operator', 'operator'])
            self.assertNotEqual(inc_rows[0][2], inc_rows[1][2])
            self.assertEqual(inc_rows[0][2], importer._reference('agy', cid, 'loose:hist:ping'))
            self.assertEqual(inc_rows[1][2], importer._reference('agy', cid, 'hist:loose:ping'))
            self.assertEqual(inc_rows, reb_rows)

    def test_history_only_root_recovered_and_subagent_and_corrupt_db_excluded(self):
        t0 = datetime.datetime(2026, 12, 11, 14, 0, 0, tzinfo=datetime.timezone.utc)
        root_cid = 'cid-hist-root'
        child_cid = 'cid-hist-child'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            sub = repo / 'pkg'
            sub.mkdir(parents=True)
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (sub / 'mod.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'pkg/mod.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(
                agy_home,
                [
                    (root_cid, 'RootHistory', '', 0, json.dumps([repo.as_uri()])),
                    (child_cid, 'ChildHistory', root_cid, 1, json.dumps([repo.as_uri()])),
                ],
                parents=[(child_cid, root_cid)],
            )
            hist_rows = [
                {'display': 'UniqueRootHistoryPromptAlpha', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(sub), 'conversationId': root_cid},
                {'display': 'UniqueChildHistoryPromptBeta', 'timestamp': int((t0 + datetime.timedelta(seconds=5)).timestamp() * 1000), 'workspace': str(repo), 'conversationId': child_cid},
            ]
            (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_rows), encoding='utf-8')
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                importer.import_project(repo, env=env, clients=('agy',))
                conn = store.open_project_db(repo, env)
                try:
                    sessions = {r['session_id'] for r in conn.execute("SELECT session_id FROM sessions WHERE client='agy'").fetchall()}
                    msgs = [
                        (r['session_id'], r['origin'], r['text'])
                        for r in conn.execute("SELECT session_id, origin, text FROM messages WHERE client='agy'").fetchall()
                    ]
                finally:
                    conn.close()
                self.assertEqual(sessions, {root_cid})
                self.assertEqual(msgs, [(root_cid, 'operator', 'UniqueRootHistoryPromptAlpha')])

                # Corrupt summaries DB must fail closed on a fresh store rather than leak subagent entries.
                (agy_home / 'conversation_summaries.db').write_bytes(b'corrupt db')
                env_corrupt = dict(env, MRCALL_KIT_MEMORY_HOME=str(base / 'mem-store-corrupt'))
                with unittest.mock.patch.dict(os.environ, env_corrupt, clear=False):
                    importer.import_project(repo, env=env_corrupt, clients=('agy',))
                    conn = store.open_project_db(repo, env_corrupt)
                    try:
                        corrupt_rows = conn.execute("SELECT session_id FROM messages WHERE client='agy'").fetchall()
                    finally:
                        conn.close()
                self.assertEqual(corrupt_rows, [])

                # Missing summaries DB must also fail closed on a fresh store rather than leak subagent entries.
                (agy_home / 'conversation_summaries.db').unlink()
                env_missing = dict(env, MRCALL_KIT_MEMORY_HOME=str(base / 'mem-store-missing'))
                with unittest.mock.patch.dict(os.environ, env_missing, clear=False):
                    importer.import_project(repo, env=env_missing, clients=('agy',))
                    conn = store.open_project_db(repo, env_missing)
                    try:
                        missing_rows = conn.execute("SELECT session_id FROM messages WHERE client='agy'").fetchall()
                    finally:
                        conn.close()
                self.assertEqual(missing_rows, [])

    def test_repeated_prompt_does_not_collide_with_colon_suffix_prompt(self):
        t0 = datetime.datetime(2026, 12, 11, 15, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=20)
        t2 = t1 + datetime.timedelta(seconds=20)
        cid = 'cid-occ-1'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'OccCollision', '', 0, json.dumps([repo.as_uri()]))])
            hist_1 = [{'display': 'RepeatProbe', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}]
            steps_1 = [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepeatProbe\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 100, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'a0'},
            ]
            hist_2 = hist_1 + [{'display': 'RepeatProbe', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}]
            steps_2 = steps_1 + [
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepeatProbe\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'a1'},
            ]
            hist_3 = hist_2 + [{'display': 'RepeatProbe:1', 'timestamp': int(t2.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}]
            steps_3 = steps_2 + [
                {'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t2.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepeatProbe:1\n</USER_REQUEST>'},
                {'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0, 'created_at': (t2 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'a2'},
            ]
            tpath = _write_transcript(agy_home, cid, steps_1)
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_1), encoding='utf-8')
                importer.import_session(repo, 'agy', cid, path=tpath, working_dir=str(repo), env=env)
                (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_2), encoding='utf-8')
                _write_transcript(agy_home, cid, steps_2)
                importer.import_session(repo, 'agy', cid, path=tpath, working_dir=str(repo), env=env)
                (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_3), encoding='utf-8')
                _write_transcript(agy_home, cid, steps_3)
                importer.import_session(repo, 'agy', cid, path=tpath, working_dir=str(repo), env=env)
                conn = store.open_project_db(repo, env)
                try:
                    inc_rows = [
                        (r['msg_id'], r['origin'], r['reference'], r['text'])
                        for r in conn.execute(
                            "SELECT msg_id, origin, reference, text FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                            (cid,),
                        ).fetchall()
                    ]
                finally:
                    conn.close()
                importer.import_project(repo, env=env, clients=('agy',), rebuild=True)
                conn = store.open_project_db(repo, env)
                try:
                    reb_rows = [
                        (r['msg_id'], r['origin'], r['reference'], r['text'])
                        for r in conn.execute(
                            "SELECT msg_id, origin, reference, text FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                            (cid,),
                        ).fetchall()
                    ]
                finally:
                    conn.close()
            self.assertEqual([r[1] for r in inc_rows], ['operator', 'operator', 'operator'])
            self.assertEqual(len({r[2] for r in inc_rows}), 3)
            self.assertEqual(inc_rows[1][2], importer._reference('agy', cid, 'occ:1:hist:RepeatProbe'))
            self.assertEqual(inc_rows[2][2], importer._reference('agy', cid, 'hist:RepeatProbe:1'))
            self.assertEqual(inc_rows, reb_rows)

    def test_missing_summaries_db_fails_closed_for_transcripts_and_empty_brain_is_clean(self):
        t0 = datetime.datetime(2026, 12, 11, 16, 0, 0, tzinfo=datetime.timezone.utc)
        child_cid = 'cid-child-no-db'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            (agy_home / 'brain').mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                # Empty brain/ with missing summaries DB must produce zero findings.
                self.assertEqual(list(agy_reader.discover_session_files(env=env)), [])

                # Child transcript with both matching history and planned write_file to repo must fail closed when DB is missing.
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({'display': 'ChildSecretPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo), 'conversationId': child_cid}) + '\n',
                    encoding='utf-8',
                )
                _write_transcript(agy_home, child_cid, [
                    {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nChildSecretPrompt\n</USER_REQUEST>'},
                    {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'done', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(repo / 'app.py'), 'Content': 'x=2'}}]},
                ])
                importer.import_project(repo, env=env, clients=('agy',))
                conn = store.open_project_db(repo, env)
                try:
                    self.assertEqual(conn.execute("SELECT session_id FROM messages WHERE client='agy'").fetchall(), [])
                finally:
                    conn.close()
                with self.assertRaises(agy_reader.ReaderError):
                    agy_reader.resolve_session_file(child_cid, env=env)
                cat = store.open_catalog_db(env)
                try:
                    findings = cat.execute("SELECT kind FROM findings WHERE client='agy'").fetchall()
                    self.assertTrue(any(f['kind'] == 'unreadable' for f in findings))
                finally:
                    cat.close()

    def test_history_only_multi_workspace_splits_by_entry_project(self):
        t0 = datetime.datetime(2026, 12, 11, 17, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=30)
        cid = 'cid-multi-ws-hist'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            subs = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                sub = repo / f'sub_{name}'
                sub.mkdir(parents=True)
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (sub / 'f.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', f'sub_{name}/f.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo
                subs[name] = sub

            _init_summaries_db(agy_home, [(cid, 'MultiWorkspace', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'UniquePromptInRepoAlpha', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'UniquePromptInRepoBeta', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(subs['repo_b']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                importer.import_project(repos['repo_a'], env=env, clients=('agy',))
                importer.import_project(repos['repo_b'], env=env, clients=('agy',))
                conn_a = store.open_project_db(repos['repo_a'], env)
                conn_b = store.open_project_db(repos['repo_b'], env)
                try:
                    texts_a = [r['text'] for r in conn_a.execute("SELECT text FROM messages WHERE client='agy'").fetchall()]
                    texts_b = [r['text'] for r in conn_b.execute("SELECT text FROM messages WHERE client='agy'").fetchall()]
                finally:
                    conn_a.close()
                    conn_b.close()
            self.assertEqual(texts_a, ['UniquePromptInRepoAlpha'])
            self.assertEqual(texts_b, ['UniquePromptInRepoBeta'])

    def test_transcript_backed_multi_workspace_splits_by_entry_project(self):
        t0 = datetime.datetime(2026, 12, 11, 17, 30, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=30)
        cid = 'cid-multi-ws-transcript'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            subs = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                sub = repo / f'sub_{name}'
                sub.mkdir(parents=True)
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (sub / 'f.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', f'sub_{name}/f.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo
                subs[name] = sub

            _init_summaries_db(agy_home, [(cid, 'MultiWorkspaceTranscript', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'TranscriptPrompt Alpha', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'TranscriptPrompt Beta', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(subs['repo_b']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nTranscriptPrompt Alpha\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'alpha reply'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nTranscriptPrompt Beta\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 80, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'beta reply'},
            ])
            recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            out_a = subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--operator', '--json', 'TranscriptPrompt'],
                env=env, capture_output=True, text=True, check=True,
            )
            out_b = subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'TranscriptPrompt'],
                env=env, capture_output=True, text=True, check=True,
            )
            hits_a = [h['text'] for h in json.loads(out_a.stdout)]
            hits_b = [h['text'] for h in json.loads(out_b.stdout)]
            self.assertEqual(hits_a, ['TranscriptPrompt Alpha'])
            self.assertEqual(hits_b, ['TranscriptPrompt Beta'])

    def test_cli_direct_import_missing_summaries_db_no_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            (agy_home / 'brain').mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            res = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--project', str(repo), '--json', '--client', 'agy', '--session', 'missing-session'],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stderr.strip(), '')
            self.assertEqual(json.loads(res.stdout), {'agy': {'files_unreadable': 1}})
            cat = store.open_catalog_db(env)
            try:
                findings = cat.execute("SELECT kind FROM findings WHERE client='agy'").fetchall()
                self.assertEqual([f['kind'] for f in findings], ['unreadable'])
            finally:
                cat.close()

            # Subagent session with summaries DB present must also emit a single-line error, never a traceback.
            _init_summaries_db(agy_home, [('root-1', 'R', '', 0, json.dumps([repo.as_uri()])), ('child-1', 'C', 'root-1', 1, json.dumps([repo.as_uri()]))], parents=[('child-1', 'root-1')])
            res_sub = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--project', str(repo), '--json', '--client', 'agy', '--session', 'child-1'],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res_sub.returncode, 1)
            self.assertEqual(len(res_sub.stderr.strip().splitlines()), 1)
            self.assertNotIn('Traceback', res_sub.stderr)

    def test_loose_to_session_history_transition_after_transcript_removal_no_duplicate(self):
        t0 = datetime.datetime(2026, 12, 11, 18, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=2)
        cid = 'cid-loose-to-bound'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'Transition', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'LooseThenBoundPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo)}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nLooseThenBoundPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'done'},
            ])
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
            ref = importer._reference('agy', cid, 'loose:hist:LooseThenBoundPrompt')
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                importer.import_project(repo, env=env, clients=('agy',))
                show_init = json.loads(
                    subprocess.run(
                        [sys.executable, str(recall_cli), 'show', '--project', str(repo), '--json', ref],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout
                )
                self.assertEqual(show_init['origin'], 'operator')
                self.assertEqual(show_init['reference'], ref)
                self.assertEqual(show_init['turn']['final_answer'], 'done')

                # Client appends duplicate session-bound history entry (loose entry is now deduped by _scan_history_records), then transcript is removed.
                with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
                    f.write(json.dumps({'display': 'LooseThenBoundPrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n')
                tpath.unlink()

                importer.import_project(repo, env=env, clients=('agy',))
                show_inc = json.loads(
                    subprocess.run(
                        [sys.executable, str(recall_cli), 'show', '--project', str(repo), '--json', ref],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout
                )
                self.assertEqual(show_inc['at'], show_init['at'])
                self.assertEqual(show_inc['turn_id'], show_init['turn_id'])
                self.assertEqual(show_inc['turn']['final_answer'], 'done')

                importer.import_project(repo, env=env, clients=('agy',), rebuild=True)
                conn = store.open_project_db(repo, env)
                try:
                    after_reb = [(r['origin'], r['reference']) for r in conn.execute("SELECT origin, reference FROM messages WHERE client='agy' AND session_id=?", (cid,)).fetchall()]
                finally:
                    conn.close()
                self.assertEqual(after_reb, [('operator', ref)])
                show_reb = json.loads(
                    subprocess.run(
                        [sys.executable, str(recall_cli), 'show', '--project', str(repo), '--json', ref],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout
                )
                self.assertEqual(show_reb['at'], show_init['at'])
                self.assertEqual(show_reb['turn_id'], show_init['turn_id'])
                self.assertEqual(show_reb['turn']['final_answer'], 'done')

    def test_incremental_second_workspace_answer_and_checkpoint_and_resume(self):
        t0 = datetime.datetime(2026, 12, 11, 19, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=30)
        t2 = t1 + datetime.timedelta(seconds=10)
        cid = 'cid-inc-multi-ws'
        checkpoint_body = (
            '## Hand-off\n'
            '- Goal: Finish RepoBetaState work.\n'
            '- Constraints: Keep RepoBetaState isolated.\n'
            '- Decided: Route checkpoints per turn workspace.\n'
            '- Rejected: Session-wide checkpoint placement.\n'
            '- State: Second turn answered in repo_b.\n'
            '- Next: Verify resume returns this checkpoint in repo_b only.\n'
            '- Ask: None\n'
        )
        checkpoint_msg = '===MRCALL-CHECKPOINT-BEGIN===\n' + checkpoint_body + '===MRCALL-CHECKPOINT-END==='
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            subs = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                sub = repo / f'sub_{name}'
                sub.mkdir(parents=True)
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (sub / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', f'sub_{name}/app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo
                subs[name] = sub

            _init_summaries_db(agy_home, [(cid, 'IncMultiWs', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'AlphaStartPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'BetaSecondPrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(subs['repo_b']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            steps_part1 = [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nAlphaStartPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'AlphaFirstAnswer'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBetaSecondPrompt\n</USER_REQUEST>'},
            ]
            steps_part2 = steps_part1 + [
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 120, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=2)).isoformat().replace('+00:00', 'Z'), 'content': 'SecondProbeAnswer'},
                {'step_index': 4, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': t2.isoformat().replace('+00:00', 'Z'), 'content': '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'},
                {'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 140, 'cache_read_tokens': 0, 'created_at': (t2 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': checkpoint_msg},
            ]
            _write_transcript(agy_home, cid, steps_part1)
            recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            # First incremental search: repo_b has BetaSecondPrompt stored before answer arrives.
            b1 = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'BetaSecondPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(b1), 1)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)

            # Answer and Stop-continuation checkpoint arrive incrementally.
            _write_transcript(agy_home, cid, steps_part2)
            ans_b = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'SecondProbeAnswer'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            ans_a = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'SecondProbeAnswer'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual([h['text'] for h in ans_b], ['SecondProbeAnswer'])
            self.assertEqual(ans_a, [])

            res_b = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_b']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            res_a = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_a']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertIsNotNone(res_b['checkpoint'])
            self.assertIn('RepoBetaState', res_b['checkpoint']['text'])
            self.assertIsNone(res_a['checkpoint'])

    def test_repeated_distinct_history_prompts_when_only_later_was_in_transcript(self):
        t0 = datetime.datetime(2026, 12, 11, 20, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=60)
        cid = 'cid-repeat-earlier-missing'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'RepeatEarlierMissing', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'RepeatedProbePrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'RepeatedProbePrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepeatedProbePrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'done'},
            ])
            recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **({k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)}),
            }
            pre = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'RepeatedProbePrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(pre), 1)

            tpath.unlink()
            inc = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'RepeatedProbePrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
            reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'RepeatedProbePrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(sorted(r['at'] for r in inc), [t0.timestamp(), t1.timestamp()])
            self.assertEqual(sorted(r['at'] for r in reb), [t0.timestamp(), t1.timestamp()])

    def test_bound_prompt_preserves_turn_and_answer_after_transcript_removal_and_rebuild(self):
        t0 = datetime.datetime(2026, 12, 11, 20, 15, 0, tzinfo=datetime.timezone.utc)
        cid = 'cid-bound-rebuild-turn'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'BoundRebuild', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'BoundRebuildPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBoundRebuildPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'BoundAnswer'},
            ])
            recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
            env = self._cli_env(home, kit_home, mem_home)

            hits = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'BoundRebuildPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(hits), 1)
            ref = hits[0]['reference']
            init_show = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'show', '--project', str(repo), '--json', ref],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(init_show['turn_id'], 'turn-0')
            self.assertEqual(init_show['turn']['final_answer'], 'BoundAnswer')

            conn = store.open_project_db(repo, env)
            try:
                conn.execute("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md' WHERE reference=?", (ref,))
                conn.commit()
            finally:
                conn.close()

            tpath.unlink()
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo)], env=env, check=True, capture_output=True)
            inc_show = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'show', '--project', str(repo), '--json', ref],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(inc_show['turn_id'], 'turn-0')
            self.assertEqual(inc_show['turn']['final_answer'], 'BoundAnswer')
            self.assertEqual((inc_show['state'], inc_show['reconciled_to']), ('reconciled', 'docs/x.md'))

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
            reb_show = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'show', '--project', str(repo), '--json', ref],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(reb_show['turn_id'], 'turn-0')
            self.assertEqual(reb_show['turn']['final_answer'], 'BoundAnswer')
            self.assertEqual((reb_show['state'], reb_show['reconciled_to']), ('reconciled', 'docs/x.md'))

    def test_identical_prompts_two_seconds_apart_preserve_both_timestamps(self):
        t0 = datetime.datetime(2026, 12, 11, 20, 30, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=2)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        for mode in ('loose_then_bound_later', 'both_bound_initially'):
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repo = base / 'repo'
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

                cid = f'cid-2s-{mode}'
                _init_summaries_db(agy_home, [(cid, 'CloseRepeat', '', 0, json.dumps([repo.as_uri()]))])
                second_entry = {'display': 'CloseRepeatPrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(repo)}
                if mode == 'both_bound_initially':
                    second_entry['conversationId'] = cid
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({'display': 'CloseRepeatPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                    + json.dumps(second_entry) + '\n',
                    encoding='utf-8',
                )
                tpath = _write_transcript(agy_home, cid, [
                    {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nCloseRepeatPrompt\n</USER_REQUEST>'},
                    {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'done'},
                ])
                env = self._cli_env(home, kit_home, mem_home)

                pre = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'CloseRepeatPrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(pre), 1)
                self.assertEqual(pre[0]['at'], t1.timestamp())

                if mode == 'loose_then_bound_later':
                    with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
                        f.write(json.dumps({'display': 'CloseRepeatPrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n')
                tpath.unlink()

                inc = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'CloseRepeatPrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(sorted(r['at'] for r in inc), [t0.timestamp(), t1.timestamp()], msg=mode)

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
                reb = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'CloseRepeatPrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(sorted(r['at'] for r in reb), [t0.timestamp(), t1.timestamp()], msg=mode)

    def test_stop_continuation_checkpoint_not_hijacked_by_future_other_workspace_prompt(self):
        t0 = datetime.datetime(2026, 12, 11, 20, 45, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=30)
        t2 = t1 + datetime.timedelta(seconds=10)
        t3 = t2 + datetime.timedelta(seconds=4)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        checkpoint_msg = (
            '===MRCALL-CHECKPOINT-BEGIN===\n'
            '## Hand-off\n'
            '- Goal: Keep RepoBetaStopIsolation isolated.\n'
            '- Constraints: Do not attribute to future repo_a prompt.\n'
            '- Decided: Attribute Stop continuation from preceding turn/history.\n'
            '- Rejected: Forward +5s history lookahead.\n'
            '- State: Continuation written in repo_b.\n'
            '- Next: Verify resume in repo_b only.\n'
            '- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        for mode in ('single_pass', 'incremental'):
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                subs = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    sub = repo / f'sub_{name}'
                    sub.mkdir(parents=True)
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (sub / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', f'sub_{name}/app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo
                    subs[name] = sub

                cid = f'cid-stop-future-{mode}'
                _init_summaries_db(agy_home, [(cid, 'StopFuturePrompt', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                hist_part1 = [
                    {'display': 'AlphaStartPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid},
                    {'display': 'BetaStopPrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(subs['repo_b']), 'conversationId': cid},
                ]
                hist_part2 = hist_part1 + [
                    {'display': 'AlphaFuturePrompt', 'timestamp': int(t3.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid},
                ]
                steps_part1 = [
                    {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nAlphaStartPrompt\n</USER_REQUEST>'},
                    {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'AlphaFirstAnswer'},
                    {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBetaStopPrompt\n</USER_REQUEST>'},
                    {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 120, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=2)).isoformat().replace('+00:00', 'Z'), 'content': 'BetaAnswer'},
                ]
                steps_part2 = steps_part1 + [
                    {'step_index': 4, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': t2.isoformat().replace('+00:00', 'Z'), 'content': '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'},
                    {'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 140, 'cache_read_tokens': 0, 'created_at': (t2 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': checkpoint_msg},
                    {'step_index': 6, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t3.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nAlphaFuturePrompt\n</USER_REQUEST>'},
                    {'step_index': 7, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 160, 'cache_read_tokens': 0, 'created_at': (t3 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'AlphaFutureAnswer'},
                ]
                env = self._cli_env(home, kit_home, mem_home)
                if mode == 'incremental':
                    (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_part1), encoding='utf-8')
                    _write_transcript(agy_home, cid, steps_part1)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)

                (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_part2), encoding='utf-8')
                _write_transcript(agy_home, cid, steps_part2)

                res_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_a']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                res_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_b']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertIsNone(res_a['checkpoint'], msg=mode)
                self.assertIsNotNone(res_b['checkpoint'], msg=mode)
                self.assertIn('RepoBetaStopIsolation', res_b['checkpoint']['text'])

    def test_cli_direct_import_missing_or_symlink_transcript_records_unreadable_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(
                agy_home,
                [
                    ('cid-missing-tr', 'Missing', '', 0, json.dumps([repo.as_uri()])),
                    ('cid-symlink-tr', 'Symlink', '', 0, json.dumps([repo.as_uri()])),
                ],
            )
            outside = base / 'outside.jsonl'
            outside.write_text('{}\n', encoding='utf-8')
            sym_logs = agy_home / 'brain' / 'cid-symlink-tr' / '.system_generated' / 'logs'
            sym_logs.mkdir(parents=True)
            os.symlink(str(outside), str(sym_logs / 'transcript_full.jsonl'))

            recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
            env = self._cli_env(home, kit_home, mem_home)

            for cid in ('cid-missing-tr', 'cid-symlink-tr'):
                res = subprocess.run(
                    [sys.executable, str(recall_cli), 'import', '--project', str(repo), '--json', '--client', 'agy', '--session', cid],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(res.stderr.strip(), '')
                self.assertEqual(json.loads(res.stdout), {'agy': {'files_unreadable': 1}})

            cat = store.open_catalog_db(env)
            try:
                rows = cat.execute("SELECT path, kind FROM findings WHERE client='agy'").fetchall()
                self.assertEqual(len(rows), 2)
                self.assertTrue(all(r['kind'] == 'unreadable' for r in rows))
                self.assertTrue(any('cid-missing-tr' in r['path'] for r in rows))
                self.assertTrue(any('cid-symlink-tr' in r['path'] for r in rows))
            finally:
                cat.close()

    def test_stop_continuation_incremental_same_second_subsecond_history_and_loose_history(self):
        t0 = datetime.datetime(2026, 12, 11, 21, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=30)
        t3 = t1 + datetime.timedelta(seconds=4)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        checkpoint_msg = (
            '===MRCALL-CHECKPOINT-BEGIN===\n'
            '## Hand-off\n'
            '- Goal: Keep RepoBetaCarried isolated.\n'
            '- Constraints: Preserve preceding workspace across incremental reads.\n'
            '- Decided: Persist last_explicit_projects in cursor.\n'
            '- Rejected: Recomputing from older bound history.\n'
            '- State: Stop continuation arrived incrementally.\n'
            '- Next: Verify resume in repo_b only.\n'
            '- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        for scenario in ('same_second_500ms', 'loose_history_incremental'):
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                subs = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    sub = repo / f'sub_{name}'
                    sub.mkdir(parents=True)
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (sub / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', f'sub_{name}/app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo
                    subs[name] = sub

                cid = f'cid-inc-carry-{scenario}'
                if scenario == 'loose_history_incremental':
                    _init_summaries_db(agy_home, [(cid, 'CarryExplicit', '', 0, json.dumps([repos['repo_b'].as_uri()]))])
                    hist_part1 = [
                        {'display': 'BetaCarriedPrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(subs['repo_b'])},
                    ]
                    steps_part1 = [
                        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBetaCarriedPrompt\n</USER_REQUEST>'},
                        {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 120, 'cache_read_tokens': 0, 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': 'BetaAnswer'},
                    ]
                else:
                    _init_summaries_db(agy_home, [(cid, 'CarryExplicit', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                    hist_part1 = [
                        {'display': 'AlphaStartPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid},
                        {'display': 'BetaCarriedPrompt', 'timestamp': int(t1.timestamp() * 1000) + 500, 'workspace': str(subs['repo_b']), 'conversationId': cid},
                    ]
                    steps_part1 = [
                        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nAlphaStartPrompt\n</USER_REQUEST>'},
                        {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'AlphaFirstAnswer'},
                        {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBetaCarriedPrompt\n</USER_REQUEST>'},
                        {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 120, 'cache_read_tokens': 0, 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': 'BetaAnswer'},
                    ]
                stop_at = t1 if scenario == 'same_second_500ms' else (t1 + datetime.timedelta(seconds=2))
                steps_part2 = steps_part1 + [
                    {'step_index': 4, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': stop_at.isoformat().replace('+00:00', 'Z'), 'content': '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'},
                    {'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 140, 'cache_read_tokens': 0, 'created_at': stop_at.isoformat().replace('+00:00', 'Z'), 'content': checkpoint_msg},
                ]
                hist_part2 = list(hist_part1)
                if scenario == 'loose_history_incremental':
                    hist_part2.append({'display': 'AlphaFuturePrompt', 'timestamp': int(t3.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid})
                    steps_part2 += [
                        {'step_index': 6, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t3.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nAlphaFuturePrompt\n</USER_REQUEST>'},
                        {'step_index': 7, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 160, 'cache_read_tokens': 0, 'created_at': (t3 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'AlphaFutureAnswer'},
                    ]

                env = self._cli_env(home, kit_home, mem_home)
                (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_part1), encoding='utf-8')
                _write_transcript(agy_home, cid, steps_part1)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)

                (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist_part2), encoding='utf-8')
                _write_transcript(agy_home, cid, steps_part2)

                res_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_a']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                res_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_b']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertIsNone(res_a['checkpoint'], msg=scenario)
                self.assertIsNotNone(res_b['checkpoint'], msg=scenario)
                self.assertIn('RepoBetaCarried', res_b['checkpoint']['text'])

    def test_history_recovery_max_cardinality_matching_offsets_0_6_vs_4_9(self):
        t0 = datetime.datetime(2026, 12, 11, 21, 30, 0, tzinfo=datetime.timezone.utc)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cases = (
            ('offsets_0_6_vs_4_9', (0.0, 6.0), (4.0, 9.0)),
            ('offsets_05_65_vs_6_9', (0.5, 6.5), (6.0, 9.0)),
        )
        for label, hist_offsets, tr_offsets in cases:
            h_ats = [t0 + datetime.timedelta(seconds=s) for s in hist_offsets]
            tr_ats = [t0 + datetime.timedelta(seconds=s) for s in tr_offsets]
            self.assertEqual(
                match.match_timestamps([t.timestamp() for t in tr_ats], [t.timestamp() for t in h_ats]),
                [(0, 0), (1, 1)],
                msg=label,
            )
            cid = f'cid-bipartite-{label}'
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repo = base / 'repo'
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

                _init_summaries_db(agy_home, [(cid, f'Bipartite-{label}', '', 0, json.dumps([repo.as_uri()]))])
                (agy_home / 'history.jsonl').write_text(
                    ''.join(
                        json.dumps({'display': 'OffsetRepeatPrompt', 'timestamp': int(dt.timestamp() * 1000), 'workspace': str(repo)}) + '\n'
                        for dt in h_ats
                    ),
                    encoding='utf-8',
                )
                tpath = _write_transcript(agy_home, cid, [
                    {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': tr_ats[0].isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nOffsetRepeatPrompt\n</USER_REQUEST>'},
                    {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (tr_ats[0] + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'r0'},
                    {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': tr_ats[1].isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nOffsetRepeatPrompt\n</USER_REQUEST>'},
                    {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 80, 'cache_read_tokens': 0, 'created_at': (tr_ats[1] + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'r1'},
                ])
                env = self._cli_env(home, kit_home, mem_home)
                pre = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'OffsetRepeatPrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                pre_sorted = sorted((r['at'], r['reference']) for r in pre)
                self.assertEqual([item[0] for item in pre_sorted], [t.timestamp() for t in tr_ats], msg=label)
                orig_refs = [item[1] for item in pre_sorted]
                self.assertEqual(len(set(orig_refs)), 2, msg=label)

                (agy_home / 'history.jsonl').write_text(
                    ''.join(
                        json.dumps({'display': 'OffsetRepeatPrompt', 'timestamp': int(dt.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                        for dt in h_ats
                    ),
                    encoding='utf-8',
                )
                tpath.unlink()

                mem_copy = base / 'mem-store-rebuild'
                shutil.copytree(mem_home, mem_copy)

                inc = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'OffsetRepeatPrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                inc_sorted = sorted((r['at'], r['reference']) for r in inc)
                self.assertEqual([item[0] for item in inc_sorted], [t.timestamp() for t in tr_ats], msg=label)
                self.assertEqual([item[1] for item in inc_sorted], orig_refs, msg=label)

                env_reb = dict(env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env_reb, check=True, capture_output=True)
                reb = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'OffsetRepeatPrompt'],
                    env=env_reb, capture_output=True, text=True, check=True,
                ).stdout)
                reb_sorted = sorted((r['at'], r['reference']) for r in reb)
                self.assertEqual([item[0] for item in reb_sorted], [t.timestamp() for t in tr_ats], msg=label)
                self.assertEqual([item[1] for item in reb_sorted], orig_refs, msg=label)

    def test_stop_continuation_touch_only_and_intermediate_unmatched_turn_parity(self):
        t0 = datetime.datetime(2026, 12, 11, 22, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=20)
        t2 = t1 + datetime.timedelta(seconds=20)
        t3 = t2 + datetime.timedelta(seconds=10)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        checkpoint_msg = (
            '===MRCALL-CHECKPOINT-BEGIN===\n'
            '## Hand-off\n'
            '- Goal: Parity between single-pass and incremental Stop attribution.\n'
            '- Constraints: Do not invent workspace from file-touch or unmatched turns.\n'
            '- Decided: Keep stored_turn_ids passive.\n'
            '- Rejected: Defaulting stored_turn_ids to current root.\n'
            '- State: Checkpoint recorded.\n'
            '- Next: Verify resume parity.\n'
            '- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        for scenario in ('touch_only_turn', 'intermediate_unmatched_turn', 'intermediate_unmatched_after_loose_b'):
            for mode in ('single_pass', 'incremental'):
                with tempfile.TemporaryDirectory() as tmp:
                    base = Path(tmp)
                    home = base / 'home'
                    home.mkdir()
                    kit_home = home / '.config' / 'mrcall-ai-kit'
                    kit_home.mkdir(parents=True)
                    agy_home = home / '.gemini' / 'antigravity-cli'
                    agy_home.mkdir(parents=True)
                    mem_home = base / 'mem-store'
                    repos = {}
                    subs = {}
                    for name in ('repo_a', 'repo_b'):
                        repo = base / name
                        sub = repo / f'sub_{name}'
                        sub.mkdir(parents=True)
                        (repo / 'docs').mkdir(parents=True)
                        (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                        subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                        (sub / 'app.py').write_text('x = 1\n', encoding='utf-8')
                        subprocess.run(['git', '-C', str(repo), 'add', f'sub_{name}/app.py', 'docs/.doc-profile'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                        repos[name] = repo
                        subs[name] = sub

                    cid = f'cid-{scenario}-{mode}'
                    _init_summaries_db(agy_home, [(cid, f'{scenario}-{mode}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                    if scenario == 'touch_only_turn':
                        hist = [
                            {'display': 'AlphaTouchPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid},
                        ]
                        steps_part1 = [
                            {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nAlphaTouchPrompt\n</USER_REQUEST>'},
                            {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'touched repo_b', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(subs['repo_b'] / 'app.py'), 'Content': 'x = 2\n'}}]},
                        ]
                        steps_part2 = steps_part1 + [
                            {'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'},
                            {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 120, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': checkpoint_msg},
                        ]
                        expected_owner = 'repo_a'
                    else:
                        hist = [
                            {'display': 'AlphaOpenPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(subs['repo_a']), 'conversationId': cid},
                            {'display': 'BetaMatchedPrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(subs['repo_b']), 'conversationId': cid},
                        ]
                        if scenario == 'intermediate_unmatched_after_loose_b':
                            hist.append({'display': 'BetaLooseFollowup', 'timestamp': int((t1 + datetime.timedelta(seconds=5)).timestamp() * 1000), 'workspace': str(subs['repo_b'])})
                        steps_part1 = [
                            {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nAlphaOpenPrompt\n</USER_REQUEST>'},
                            {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 40, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'a0'},
                            {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBetaMatchedPrompt\n</USER_REQUEST>'},
                            {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 60, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'b1'},
                        ]
                        if scenario == 'intermediate_unmatched_after_loose_b':
                            steps_part1 += [
                                {'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': (t1 + datetime.timedelta(seconds=5)).isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBetaLooseFollowup\n</USER_REQUEST>'},
                                {'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 70, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=6)).isoformat().replace('+00:00', 'Z'), 'content': 'b2'},
                                {'step_index': 6, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t2.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nUnmatchedMiddlePrompt\n</USER_REQUEST>'},
                                {'step_index': 7, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 80, 'cache_read_tokens': 0, 'created_at': (t2 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'u2'},
                            ]
                            stop_s0, stop_s1 = 8, 9
                        else:
                            steps_part1 += [
                                {'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t2.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nUnmatchedMiddlePrompt\n</USER_REQUEST>'},
                                {'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 80, 'cache_read_tokens': 0, 'created_at': (t2 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'u2'},
                            ]
                            stop_s0, stop_s1 = 6, 7
                        steps_part2 = steps_part1 + [
                            {'step_index': stop_s0, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'created_at': t3.isoformat().replace('+00:00', 'Z'), 'content': '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'},
                            {'step_index': stop_s1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 120, 'cache_read_tokens': 0, 'created_at': (t3 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': checkpoint_msg},
                        ]
                        expected_owner = 'repo_b'

                    env = self._cli_env(home, kit_home, mem_home)
                    (agy_home / 'history.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in hist), encoding='utf-8')
                    if mode == 'incremental':
                        _write_transcript(agy_home, cid, steps_part1)
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

                    _write_transcript(agy_home, cid, steps_part2)
                    res_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_a']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    res_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'resume', '--project', str(repos['repo_b']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    other = 'repo_b' if expected_owner == 'repo_a' else 'repo_a'
                    by_name = {'repo_a': res_a, 'repo_b': res_b}
                    self.assertIsNotNone(by_name[expected_owner]['checkpoint'], msg=(scenario, mode))
                    self.assertIsNone(by_name[other]['checkpoint'], msg=(scenario, mode))

    def test_history_recovery_preserves_original_10s_and_recovers_12s_repeat_from_4s_loose(self):
        t0 = datetime.datetime(2026, 12, 11, 22, 30, 0, tzinfo=datetime.timezone.utc)
        h_first = t0 + datetime.timedelta(seconds=4)
        tr_first = t0 + datetime.timedelta(seconds=10)
        h_second = t0 + datetime.timedelta(seconds=12)
        cid = 'cid-loose-4s-tr-10s-rep-12s'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'Loose4sTr10sRep12s', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'Repeat4s10s12s', 'timestamp': int(h_first.timestamp() * 1000), 'workspace': str(repo)}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': tr_first.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepeat4s10s12s\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (tr_first + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'first-reply'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            pre = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'Repeat4s10s12s'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual([r['at'] for r in pre], [tr_first.timestamp()])
            orig_ref = pre[0]['reference']

            # Client writes bound copy of +4s prompt plus distinct repeat at +12s, and transcript is deleted.
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'Repeat4s10s12s', 'timestamp': int(h_first.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'Repeat4s10s12s', 'timestamp': int(h_second.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath.unlink()

            mem_copy = base / 'mem-store-rebuild'
            shutil.copytree(mem_home, mem_copy)

            inc = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'Repeat4s10s12s'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            inc_sorted = sorted((r['at'], r['reference']) for r in inc)
            self.assertEqual([item[0] for item in inc_sorted], [tr_first.timestamp(), h_second.timestamp()])
            self.assertEqual(inc_sorted[0][1], orig_ref)
            self.assertNotEqual(inc_sorted[1][1], orig_ref)

            env_reb = dict(env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env_reb, check=True, capture_output=True)
            reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'Repeat4s10s12s'],
                env=env_reb, capture_output=True, text=True, check=True,
            ).stdout)
            reb_sorted = sorted((r['at'], r['reference']) for r in reb)
            self.assertEqual([item[0] for item in reb_sorted], [tr_first.timestamp(), h_second.timestamp()])
            self.assertEqual(reb_sorted[0][1], orig_ref)
            self.assertEqual(reb_sorted[1][1], inc_sorted[1][1])

    def test_unbound_history_does_not_move_or_promote_headless_turn_in_other_repo(self):
        t0 = datetime.datetime(2026, 12, 11, 23, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=5)
        cid_int = 'cid-interactive-repo-a'
        cid_head = 'cid-headless-repo-b'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(
                agy_home,
                [
                    (cid_int, 'InteractiveA', '', 0, json.dumps([repos['repo_a'].as_uri()])),
                    (cid_head, 'HeadlessB', '', 0, json.dumps([repos['repo_b'].as_uri()])),
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SharedHeadlessNeedle', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repos['repo_a'])}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid_int, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nSharedHeadlessNeedle\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'InteractiveAnswerRepoAlpha'},
            ])
            _write_transcript(agy_home, cid_head, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nSharedHeadlessNeedle\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 60, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'HeadlessAnswerRepoBeta'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            def _assert_isolation(check_env):
                hits_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'SharedHeadlessNeedle'],
                    env=check_env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual([(h['session_id'], h['origin']) for h in hits_a], [(cid_int, 'operator')])
                ans_in_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'HeadlessAnswerRepoBeta'],
                    env=check_env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(ans_in_a, [])

                hits_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'SharedHeadlessNeedle'],
                    env=check_env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid_head, 'unknown')])
                self.assertEqual(
                    json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'SharedHeadlessNeedle'],
                        env=check_env, capture_output=True, text=True, check=True,
                    ).stdout),
                    [],
                )

            _assert_isolation(env)
            # Append the bound copy in repo_a; headless repo_b turn must remain unknown in repo_b across incremental and rebuild.
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
                f.write(json.dumps({'display': 'SharedHeadlessNeedle', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repos['repo_a']), 'conversationId': cid_int}) + '\n')
            _assert_isolation(env)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
            _assert_isolation(env)

    def test_late_bound_copy_does_not_duplicate_slash_command_while_transcript_exists(self):
        t0 = datetime.datetime(2026, 12, 11, 23, 15, 0, tzinfo=datetime.timezone.utc)
        h_first = t0 + datetime.timedelta(seconds=4)
        tr_first = t0 + datetime.timedelta(seconds=10)
        h_second = t0 + datetime.timedelta(seconds=12)
        cid = 'cid-slash-live-transcript'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'SlashLiveTranscript', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': '/skill ReviewNeedle', 'timestamp': int(h_first.timestamp() * 1000), 'workspace': str(repo)}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': tr_first.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\n/skill ReviewNeedle\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (tr_first + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'done'},
            ])
            env = self._cli_env(home, kit_home, mem_home)
            pre = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'ReviewNeedle'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual([r['at'] for r in pre], [tr_first.timestamp()])
            orig_ref = pre[0]['reference']

            # Append bound copy at +4s and distinct repeat at +12s while transcript stays on disk.
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': '/skill ReviewNeedle', 'timestamp': int(h_first.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                + json.dumps({'display': '/skill ReviewNeedle', 'timestamp': int(h_second.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            mem_copy = base / 'mem-store-rebuild'
            shutil.copytree(mem_home, mem_copy)

            inc = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'ReviewNeedle'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            inc_sorted = sorted((r['at'], r['reference']) for r in inc)
            self.assertEqual([item[0] for item in inc_sorted], [tr_first.timestamp(), h_second.timestamp()])
            self.assertEqual(inc_sorted[0][1], orig_ref)

            env_reb = dict(env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env_reb, check=True, capture_output=True)
            reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'ReviewNeedle'],
                env=env_reb, capture_output=True, text=True, check=True,
            ).stdout)
            reb_sorted = sorted((r['at'], r['reference']) for r in reb)
            self.assertEqual([item[0] for item in reb_sorted], [tr_first.timestamp(), h_second.timestamp()])
            self.assertEqual(reb_sorted[0][1], orig_ref)
            self.assertEqual(reb_sorted[1][1], inc_sorted[1][1])

    def test_loose_to_bound_dedup_survives_65th_loose_occurrence_from_other_project(self):
        t0 = datetime.datetime(2026, 12, 11, 23, 30, 0, tzinfo=datetime.timezone.utc)
        t64 = t0 + datetime.timedelta(seconds=64)
        cid = 'cid-occ-64-loose'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_other', 'repo_this'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(agy_home, [(cid, 'Occ64Loose', '', 0, json.dumps([repos['repo_this'].as_uri()]))])
            hist_lines = [
                json.dumps({'display': 'Occ64NeedlePrompt', 'timestamp': int((t0 + datetime.timedelta(seconds=k)).timestamp() * 1000), 'workspace': str(repos['repo_other'])})
                for k in range(64)
            ]
            hist_lines.append(json.dumps({'display': 'Occ64NeedlePrompt', 'timestamp': int(t64.timestamp() * 1000), 'workspace': str(repos['repo_this'])}))
            (agy_home / 'history.jsonl').write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t64.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nOcc64NeedlePrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t64 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'done'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            pre = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_this']), '--operator', '--json', 'Occ64NeedlePrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(pre), 1)
            orig_ref = pre[0]['reference']

            # Bind the 65th occurrence to cid and delete the transcript.
            hist_lines[-1] = json.dumps({'display': 'Occ64NeedlePrompt', 'timestamp': int(t64.timestamp() * 1000), 'workspace': str(repos['repo_this']), 'conversationId': cid})
            (agy_home / 'history.jsonl').write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')
            tpath.unlink()

            mem_copy = base / 'mem-store-rebuild'
            shutil.copytree(mem_home, mem_copy)

            inc = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_this']), '--operator', '--json', 'Occ64NeedlePrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual([(r['at'], r['reference']) for r in inc], [(t64.timestamp(), orig_ref)])

            env_reb = dict(env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_this']), '--rebuild'], env=env_reb, check=True, capture_output=True)
            reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_this']), '--operator', '--json', 'Occ64NeedlePrompt'],
                env=env_reb, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual([(r['at'], r['reference']) for r in reb], [(t64.timestamp(), orig_ref)])

    def test_previously_interactive_session_resumed_headlessly_does_not_cross_repos_via_unbound_history(self):
        t0 = datetime.datetime(2026, 12, 11, 23, 45, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=20)
        cid_b = 'cid-interactive-then-headless-b'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(agy_home, [(cid_b, 'InteractiveThenHeadlessB', '', 0, json.dumps([repos['repo_b'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'RepoBInitPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repos['repo_b']), 'conversationId': cid_b}) + '\n'
                + json.dumps({'display': 'SharedResumePrompt', 'timestamp': int(t1.timestamp() * 1000), 'workspace': str(repos['repo_a'])}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid_b, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nRepoBInitPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'InteractiveBReply'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nSharedResumePrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 80, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'HeadlessBOnlyAnswer'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            def _assert_state():
                self.assertEqual(
                    json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'SharedResumePrompt'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout),
                    [],
                )
                self.assertEqual(
                    json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'HeadlessBOnlyAnswer'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout),
                    [],
                )
                hits_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'SharedResumePrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid_b, 'unknown')])
                self.assertEqual(
                    json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'SharedResumePrompt'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout),
                    [],
                )

            _assert_state()
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
            _assert_state()

    def test_late_command_binding_with_existing_rename_preserves_repeats_and_rebuild(self):
        t0 = datetime.datetime(2026, 12, 11, 23, 55, 0, tzinfo=datetime.timezone.utc)
        h_first = t0 + datetime.timedelta(seconds=4)
        tr_first = t0 + datetime.timedelta(seconds=10)
        h_rename = t0 + datetime.timedelta(seconds=6)
        cid_base = 'cid-rename-skill-order'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        for label, repeat_offset in (('repeat_12s', 12), ('repeat_8s', 8)):
            h_repeat = t0 + datetime.timedelta(seconds=repeat_offset)
            expected_times = sorted([tr_first.timestamp(), h_repeat.timestamp()])
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repo = base / 'repo'
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

                cid = f'{cid_base}-{label}'
                _init_summaries_db(agy_home, [(cid, 'RenameSkillOrder', '', 0, json.dumps([repo.as_uri()]))])
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({'display': '/rename InitialTitle', 'timestamp': int(h_rename.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid, 'type': 'slash_command'}) + '\n'
                    + json.dumps({'display': '/skill ReviewNeedle', 'timestamp': int(h_first.timestamp() * 1000), 'workspace': str(repo)}) + '\n',
                    encoding='utf-8',
                )
                _write_transcript(agy_home, cid, [
                    {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': tr_first.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\n/skill ReviewNeedle\n</USER_REQUEST>'},
                    {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (tr_first + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'done'},
                ])
                env = self._cli_env(home, kit_home, mem_home)

                pre_skill = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'ReviewNeedle'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual([r['at'] for r in pre_skill], [tr_first.timestamp()], msg=label)
                orig_skill_ref = pre_skill[0]['reference']
                pre_rename = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'InitialTitle'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(pre_rename), 1, msg=label)
                orig_rename_ref = pre_rename[0]['reference']

                # Bind the +4s /skill entry and add a distinct repeat (+12s or +8s) before /rename or after.
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({'display': '/rename InitialTitle', 'timestamp': int(h_rename.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid, 'type': 'slash_command'}) + '\n'
                    + json.dumps({'display': '/skill ReviewNeedle', 'timestamp': int(h_first.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                    + json.dumps({'display': '/skill ReviewNeedle', 'timestamp': int(h_repeat.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n',
                    encoding='utf-8',
                )
                mem_copy = base / 'mem-store-rebuild'
                shutil.copytree(mem_home, mem_copy)

                inc_skill = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'ReviewNeedle'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                inc_sorted = sorted((r['at'], r['reference']) for r in inc_skill)
                self.assertEqual([item[0] for item in inc_sorted], expected_times, msg=label)
                inc_by_at = dict(inc_sorted)
                self.assertEqual(inc_by_at[tr_first.timestamp()], orig_skill_ref, msg=label)
                self.assertNotEqual(inc_by_at[h_repeat.timestamp()], orig_skill_ref, msg=label)

                env_reb = dict(env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env_reb, check=True, capture_output=True)
                reb_skill = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'ReviewNeedle'],
                    env=env_reb, capture_output=True, text=True, check=True,
                ).stdout)
                reb_sorted = sorted((r['at'], r['reference']) for r in reb_skill)
                self.assertEqual([item[0] for item in reb_sorted], expected_times, msg=label)
                reb_by_at = dict(reb_sorted)
                self.assertEqual(reb_by_at[tr_first.timestamp()], orig_skill_ref, msg=label)
                self.assertEqual(reb_by_at[h_repeat.timestamp()], inc_by_at[h_repeat.timestamp()], msg=label)

                reb_rename = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'InitialTitle'],
                    env=env_reb, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual([r['reference'] for r in reb_rename], [orig_rename_ref], msg=label)

    def test_headless_turn_after_workspace_switch_stays_in_new_repo_across_rebuild(self):
        t0 = datetime.datetime(2026, 12, 12, 0, 10, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=20)
        cid = 'cid-switch-then-headless'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(agy_home, [(cid, 'SwitchThenHeadless', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'BoundSwitchBPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            steps = [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nBoundSwitchBPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'BoundSwitchBReply'},
            ]
            tpath = _write_transcript(agy_home, cid, steps)
            env = self._cli_env(home, kit_home, mem_home)

            # Initial import in both repos establishes cursor state in A and B after turn-0 in B.
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            # Append a headless turn (no history entry, no file writes) while active workspace is repo_b.
            with open(tpath, 'a', encoding='utf-8') as f:
                f.write(json.dumps({'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nHeadlessAfterSwitchPrompt\n</USER_REQUEST>'}) + '\n')
                f.write(json.dumps({'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 90, 'cache_read_tokens': 0, 'created_at': (t1 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'HeadlessAfterSwitchAnswer'}) + '\n')

            hook_payload = json.dumps({
                'conversationId': cid,
                'workspacePaths': [repos['repo_b'].as_uri()],
                'transcriptPath': str(tpath),
            })
            subprocess.run(
                [sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'],
                input=hook_payload, env=env, text=True, check=True, capture_output=True,
            )

            def _assert_headless_routing():
                hits_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'HeadlessAfterSwitchPrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid, 'unknown')])
                ans_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'HeadlessAfterSwitchAnswer'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(ans_b), 1)
                self.assertEqual(
                    json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'HeadlessAfterSwitchPrompt'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout),
                    [],
                )
                self.assertEqual(
                    json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'HeadlessAfterSwitchAnswer'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout),
                    [],
                )

            _assert_headless_routing()
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
            _assert_headless_routing()

    def test_compaction_in_switched_workspace_records_and_delivers_once_in_new_repo(self):
        t0 = datetime.datetime(2026, 12, 12, 0, 20, 0, tzinfo=datetime.timezone.utc)
        t_comp = t0 + datetime.timedelta(seconds=10)
        cid = 'cid-switch-compaction-b'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(agy_home, [(cid, 'SwitchCompactionB', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SwitchedWorkspacePromptB', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nSwitchedWorkspacePromptB\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=2)).isoformat().replace('+00:00', 'Z'), 'content': 'Turn reply in B.'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            with open(tpath, 'a', encoding='utf-8') as f:
                f.write(json.dumps({
                    'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT',
                    'input_tokens': 300, 'cache_read_tokens': 0,
                    'created_at': t_comp.isoformat().replace('+00:00', 'Z'), 'content': '',
                }) + '\n')

            pre_payload = json.dumps({
                'conversationId': cid,
                'workspacePaths': [repos['repo_b'].as_uri()],
                'transcriptPath': str(tpath),
            })
            hook_first = subprocess.run(
                [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                input=pre_payload, env=env, text=True, capture_output=True, check=True,
            )
            injected = json.loads(hook_first.stdout)
            sys_msg = injected['injectSteps'][0]['systemMessage']['systemMessage']
            self.assertIn('<mrcall-kit-memory kind="after-compaction">', sys_msg)
            self.assertIn('SwitchedWorkspacePromptB', sys_msg)

            hook_second = subprocess.run(
                [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                input=pre_payload, env=env, text=True, capture_output=True, check=True,
            )
            self.assertEqual(hook_second.stdout.strip(), '')

            status_a = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            status_b = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(status_a['compactions']), 0)
            self.assertEqual(len(status_b['compactions']), 1)
            self.assertEqual(status_b['after_compaction_deliveries'].get('agy'), 1)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
            status_a_reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            status_b_reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(status_a_reb['compactions']), 0)
            self.assertEqual(len(status_b_reb['compactions']), 1)

    def test_late_binding_duplicate_skill_preserves_refs_and_no_duplicates_after_rebuild(self):
        t0 = datetime.datetime(2026, 12, 12, 0, 30, 0, tzinfo=datetime.timezone.utc)
        t30 = t0 + datetime.timedelta(seconds=30)
        cid = 'cid-late-bind-dup-skill'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'DupSkillLateBind', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': '/skill DupNeedle arg', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo)}) + '\n'
                + json.dumps({'display': '/skill DupNeedle arg', 'timestamp': int(t30.timestamp() * 1000), 'workspace': str(repo)}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\n/skill DupNeedle arg\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'first'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t30.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\n/skill DupNeedle arg\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 60, 'cache_read_tokens': 0, 'created_at': (t30 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'second'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            pre = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'DupNeedle'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            pre_sorted = sorted((r['at'], r['reference']) for r in pre)
            self.assertEqual([at for at, _ref in pre_sorted], [t0.timestamp(), t30.timestamp()])
            ref_0, ref_1 = pre_sorted[0][1], pre_sorted[1][1]
            self.assertNotEqual(ref_0, ref_1)

            # Bind +0s entry while +30s remains unbound, then rebuild and re-search.
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': '/skill DupNeedle arg', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                + json.dumps({'display': '/skill DupNeedle arg', 'timestamp': int(t30.timestamp() * 1000), 'workspace': str(repo)}) + '\n',
                encoding='utf-8',
            )
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
            post = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'DupNeedle'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            post_sorted = sorted((r['at'], r['reference']) for r in post)
            self.assertEqual(post_sorted, [(t0.timestamp(), ref_0), (t30.timestamp(), ref_1)])

    def test_catalog_upgrade_from_reference_keyed_agy_loose_matches_preserves_matches(self):
        t0 = datetime.datetime(2026, 12, 12, 0, 40, 0, tzinfo=datetime.timezone.utc)
        t10 = t0 + datetime.timedelta(seconds=10)
        t11 = t0 + datetime.timedelta(seconds=11)
        cid = 'cid-legacy-catalog-upgrade'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'LegacyCatalogUpgrade', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': '/skill UpgradeNeedle arg', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo)}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t10.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\n/skill UpgradeNeedle arg\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 50, 'cache_read_tokens': 0, 'created_at': t10.isoformat().replace('+00:00', 'Z'), 'content': 'done'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            initial = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'UpgradeNeedle'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual([r['at'] for r in initial], [t10.timestamp()])
            orig_ref = initial[0]['reference']

            # Downgrade catalog.db agy_loose_matches to the legacy reference-keyed schema.
            cat_path = paths.catalog_db_path(env)
            cat_conn = sqlite3.connect(str(cat_path))
            try:
                cat_conn.execute('DROP TABLE agy_loose_matches')
                cat_conn.execute("""
                    CREATE TABLE agy_loose_matches(
                        project_root TEXT NOT NULL, session_id TEXT NOT NULL, reference TEXT NOT NULL,
                        matched_at REAL,
                        PRIMARY KEY(project_root, session_id, reference))
                """)
                cat_conn.execute(
                    'INSERT INTO agy_loose_matches(project_root, session_id, reference, matched_at) VALUES(?,?,?,?)',
                    (str(repo), cid, orig_ref, t0.timestamp()),
                )
                cat_conn.commit()
            finally:
                cat_conn.close()

            # Late-bind +0s and append a second /skill command at +11s, then search -> upgrade catalog cleanly.
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': '/skill UpgradeNeedle arg', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n'
                + json.dumps({'display': '/skill UpgradeNeedle arg', 'timestamp': int(t11.timestamp() * 1000), 'workspace': str(repo), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            replayed = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'UpgradeNeedle'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(sorted(r['at'] for r in replayed), [t10.timestamp(), t11.timestamp()])
            ref_by_at = {r['at']: r['reference'] for r in replayed}
            self.assertEqual(ref_by_at[t10.timestamp()], orig_ref)

            cat_check = sqlite3.connect(str(cat_path))
            try:
                cols = {row[1] for row in cat_check.execute('PRAGMA table_info(agy_loose_matches)')}
                self.assertIn('msg_id', cols)
                self.assertNotIn('reference', cols)
                migrated_rows = cat_check.execute(
                    'SELECT msg_id, matched_at FROM agy_loose_matches WHERE project_root=? AND session_id=?',
                    (str(repo), cid),
                ).fetchall()
                self.assertEqual(migrated_rows, [('msg-0', t0.timestamp())])
            finally:
                cat_check.close()

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
            rebuilt = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'UpgradeNeedle'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(sorted((r['at'], r['reference']) for r in rebuilt), [(t10.timestamp(), orig_ref), (t11.timestamp(), ref_by_at[t11.timestamp()])])

    def test_same_second_compaction_stays_in_owning_workspace_across_rebuild(self):
        same_sec = datetime.datetime(2026, 12, 12, 0, 50, 0, tzinfo=datetime.timezone.utc)
        same_iso = same_sec.isoformat().replace('+00:00', 'Z')
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        for variant, include_a_hist in (('bound_turn_a', True), ('headless_turn_a', False)):
            cid = f'cid-same-sec-compaction-{variant}'
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo

                _init_summaries_db(agy_home, [(cid, f'SameSecond-{variant}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                hist_lines = []
                if include_a_hist:
                    hist_lines.append(json.dumps({
                        'display': 'TurnAPromptSameSec',
                        'timestamp': int(same_sec.timestamp() * 1000),
                        'workspace': str(repos['repo_a']),
                        'conversationId': cid,
                    }))
                (agy_home / 'history.jsonl').write_text(
                    ('\n'.join(hist_lines) + '\n') if hist_lines else '',
                    encoding='utf-8',
                )
                reply_a = (
                    'TurnAReplySameSec'
                    if include_a_hist
                    else (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: SameSecHeadlessA\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    )
                )
                tpath = _write_transcript(agy_home, cid, [
                    {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nTurnAPromptSameSec\n</USER_REQUEST>'},
                    {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1100, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': reply_a},
                    {'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': ''},
                ])
                env = self._cli_env(home, kit_home, mem_home)

                hook_payload = json.dumps({
                    'conversationId': cid,
                    'workspacePaths': [repos['repo_a'].as_uri()],
                    'transcriptPath': str(tpath),
                })
                pre_a = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=hook_payload,
                    env=env, text=True, capture_output=True, check=True,
                )
                injected = json.loads(pre_a.stdout)
                self.assertIn(
                    '<mrcall-kit-memory kind="after-compaction">',
                    injected['injectSteps'][0]['systemMessage']['systemMessage'],
                    msg=variant,
                )

                # Append a later Turn B sharing the exact same second-resolution timestamp.
                with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                    hf.write(json.dumps({
                        'display': 'TurnBPromptSameSec',
                        'timestamp': int(same_sec.timestamp() * 1000),
                        'workspace': str(repos['repo_b']),
                        'conversationId': cid,
                    }) + '\n')
                with open(tpath, 'a', encoding='utf-8') as tf:
                    tf.write(json.dumps({'step_index': 3, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nTurnBPromptSameSec\n</USER_REQUEST>'}) + '\n')
                    tf.write(json.dumps({'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 400, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'TurnBReplySameSec'}) + '\n')

                for phase in ('incremental', 'rebuild'):
                    if phase == 'rebuild':
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                    st_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    st_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(len(st_a['compactions']), 1, msg=f'{variant}/{phase}')
                    self.assertEqual(len(st_b['compactions']), 0, msg=f'{variant}/{phase}')

    def test_same_second_ambiguous_bound_prompt_keeps_headless_a_compaction_and_checkpoint_across_rebuild(self):
        same_sec = datetime.datetime(2026, 12, 12, 1, 0, 0, tzinfo=datetime.timezone.utc)
        same_iso = same_sec.isoformat().replace('+00:00', 'Z')
        cid = 'cid-same-sec-ambig-bound'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(agy_home, [(cid, 'AmbigSameSec', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text('', encoding='utf-8')
            reply_a = (
                '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                '- Goal: CheckpointOnlyForA\n- Constraints: None\n- Decided: OK\n'
                '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                '===MRCALL-CHECKPOINT-END==='
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nSharedSameSecPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1100, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': reply_a},
                {'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': ''},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            st_a_init = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            st_b_init = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(st_a_init['compactions']), 1)
            self.assertEqual(len(st_b_init['compactions']), 0)

            # Append identical prompt in B bound to repo_b in the exact same recorded second.
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({
                    'display': 'SharedSameSecPrompt',
                    'timestamp': int(same_sec.timestamp() * 1000),
                    'workspace': str(repos['repo_b']),
                    'conversationId': cid,
                }) + '\n')
            with open(tpath, 'a', encoding='utf-8') as tf:
                tf.write(json.dumps({'step_index': 3, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nSharedSameSecPrompt\n</USER_REQUEST>'}) + '\n')
                tf.write(json.dumps({'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 400, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'ReplyInB'}) + '\n')

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)

            st_a_reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            st_b_reb = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(st_a_reb['compactions']), 1)
            self.assertEqual(len(st_b_reb['compactions']), 0)

            hook_b = subprocess.run(
                [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                input=json.dumps({
                    'conversationId': cid,
                    'workspacePaths': [repos['repo_b'].as_uri()],
                    'transcriptPath': str(tpath),
                }),
                env=env, text=True, capture_output=True, check=True,
            )
            self.assertEqual(hook_b.stdout.strip(), '')
            self.assertNotIn('CheckpointOnlyForA', hook_b.stdout)

    def test_same_second_unbound_b_history_does_not_match_headless_a_turn_or_compaction(self):
        same_sec = datetime.datetime(2026, 12, 12, 1, 10, 0, tzinfo=datetime.timezone.utc)
        same_iso = same_sec.isoformat().replace('+00:00', 'Z')
        cid = 'cid-same-sec-unbound-b'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(agy_home, [(cid, 'SameSecUnboundB', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'BoundBPrompt', 'timestamp': int(same_sec.timestamp() * 1000), 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'HeadlessAUnboundCollision', 'timestamp': int(same_sec.timestamp() * 1000), 'workspace': str(repos['repo_b'])}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nHeadlessAUnboundCollision\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1000, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'HeadlessAReply'},
                {'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': ''},
                {'step_index': 3, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nBoundBPrompt\n</USER_REQUEST>'},
                {'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 400, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'BoundBReply'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            for phase in ('incremental', 'rebuild'):
                if phase == 'rebuild':
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                hits_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'HeadlessAUnboundCollision'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                hits_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'HeadlessAUnboundCollision'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual([(h['session_id'], h['origin']) for h in hits_a], [(cid, 'unknown')], msg=phase)
                self.assertEqual(hits_b, [], msg=phase)

                st_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                st_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(st_a['compactions']), 1, msg=phase)
                self.assertEqual(len(st_b['compactions']), 0, msg=phase)

    def test_turnless_newer_bound_history_entry_switches_subsequent_headless_turn_and_compaction(self):
        t0 = datetime.datetime(2026, 12, 12, 1, 20, 0, tzinfo=datetime.timezone.utc)
        t1 = t0 + datetime.timedelta(seconds=10)
        t2 = t0 + datetime.timedelta(seconds=20)
        cid = 'cid-turnless-history-switch'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            _init_summaries_db(agy_home, [(cid, 'TurnlessSwitch', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'TurnAInitialPrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nTurnAInitialPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 500, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'ReplyInA'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            # Record a turnless session-bound switch to repo_b, followed by a headless turn + compaction.
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({
                    'display': '/model gemini-4-neon',
                    'timestamp': int(t1.timestamp() * 1000),
                    'workspace': str(repos['repo_b']),
                    'conversationId': cid,
                    'type': 'slash_command',
                }) + '\n')
            with open(tpath, 'a', encoding='utf-8') as tf:
                tf.write(json.dumps({'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t2.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nHeadlessAfterTurnlessSwitch\n</USER_REQUEST>'}) + '\n')
                tf.write(json.dumps({'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 900, 'cache_read_tokens': 0, 'created_at': (t2 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'ReplyAfterSwitch'}) + '\n')
                tf.write(json.dumps({'step_index': 4, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': (t2 + datetime.timedelta(seconds=2)).isoformat().replace('+00:00', 'Z'), 'content': ''}) + '\n')

            for phase in ('incremental', 'rebuild'):
                if phase == 'rebuild':
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                hits_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'HeadlessAfterTurnlessSwitch'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                hits_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'HeadlessAfterTurnlessSwitch'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(hits_a, [], msg=phase)
                self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid, 'unknown')], msg=phase)

                st_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                st_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(st_a['compactions']), 0, msg=phase)
                self.assertEqual(len(st_b['compactions']), 1, msg=phase)

    def test_same_second_mixed_loose_a_and_bound_b_isolates_turn_checkpoint_and_compaction(self):
        same_sec = datetime.datetime(2026, 12, 12, 1, 30, 0, tzinfo=datetime.timezone.utc)
        same_iso = same_sec.isoformat().replace('+00:00', 'Z')
        t_loose_a = int(same_sec.timestamp() * 1000) + 100
        t_bound_b = int(same_sec.timestamp() * 1000) + 800
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        reply_b = (
            'ReplyInB\n\n'
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: CheckpointOnlyForB\n- Constraints: None\n- Decided: OK\n'
            '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        for mode in ('fresh', 'incremental'):
            cid = f'cid-mixed-same-sec-{mode}'
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo

                _init_summaries_db(agy_home, [(cid, f'MixedSameSec-{mode}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                env = self._cli_env(home, kit_home, mem_home)

                if mode == 'incremental':
                    (agy_home / 'history.jsonl').write_text(
                        json.dumps({'display': 'MixedSameSecPrompt', 'timestamp': t_loose_a, 'workspace': str(repos['repo_a'])}) + '\n',
                        encoding='utf-8',
                    )
                    tpath = _write_transcript(agy_home, cid, [
                        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nMixedSameSecPrompt\n</USER_REQUEST>'},
                        {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'ReplyInA'},
                    ])
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
                    with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                        hf.write(json.dumps({'display': 'MixedSameSecPrompt', 'timestamp': t_bound_b, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n')
                    with open(tpath, 'a', encoding='utf-8') as tf:
                        tf.write(json.dumps({'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nMixedSameSecPrompt\n</USER_REQUEST>'}) + '\n')
                        tf.write(json.dumps({'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': reply_b}) + '\n')
                        tf.write(json.dumps({'step_index': 4, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': ''}) + '\n')
                else:
                    (agy_home / 'history.jsonl').write_text(
                        json.dumps({'display': 'MixedSameSecPrompt', 'timestamp': t_loose_a, 'workspace': str(repos['repo_a'])}) + '\n'
                        + json.dumps({'display': 'MixedSameSecPrompt', 'timestamp': t_bound_b, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n',
                        encoding='utf-8',
                    )
                    tpath = _write_transcript(agy_home, cid, [
                        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nMixedSameSecPrompt\n</USER_REQUEST>'},
                        {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'ReplyInA'},
                        {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nMixedSameSecPrompt\n</USER_REQUEST>'},
                        {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': reply_b},
                        {'step_index': 4, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': ''},
                    ])

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

                def _assert_isolation(check_deliveries=False):
                    ans_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'ReplyInB'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    ans_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyInB'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(ans_a, [], msg=mode)
                    self.assertEqual(len(ans_b), 1, msg=mode)

                    st_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    st_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(len(st_a['compactions']), 0, msg=mode)
                    self.assertEqual(len(st_b['compactions']), 1, msg=mode)
                    self.assertEqual(st_a['checkpoints'].get('agy', 0), 0, msg=mode)
                    self.assertEqual(st_b['checkpoints'].get('agy', 0), 1, msg=mode)
                    if check_deliveries:
                        self.assertEqual(st_a['after_compaction_deliveries'].get('agy', 0), 0, msg=mode)
                        self.assertEqual(st_b['after_compaction_deliveries'].get('agy', 0), 1, msg=mode)

                _assert_isolation()

                hook_a = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_a'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                self.assertEqual(hook_a.stdout.strip(), '', msg=mode)

                hook_b1 = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                inj_b = json.loads(hook_b1.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
                self.assertIn('<mrcall-kit-memory kind="after-compaction">', inj_b, msg=mode)
                self.assertIn('CheckpointOnlyForB', inj_b, msg=mode)

                hook_b2 = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                self.assertEqual(hook_b2.stdout.strip(), '', msg=mode)
                _assert_isolation(check_deliveries=True)

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                _assert_isolation(check_deliveries=True)

    def test_same_second_mixed_bound_b_first_and_loose_a_second_isolates_turn_checkpoint_and_compaction(self):
        same_sec = datetime.datetime(2026, 12, 12, 1, 40, 0, tzinfo=datetime.timezone.utc)
        same_iso = same_sec.isoformat().replace('+00:00', 'Z')
        t_bound_b = int(same_sec.timestamp() * 1000) + 100
        t_loose_a = int(same_sec.timestamp() * 1000) + 800
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        reply_b = (
            'ReplyFirstInB\n\n'
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: CheckpointFirstForB\n- Constraints: None\n- Decided: OK\n'
            '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        for mode in ('fresh', 'incremental'):
            cid = f'cid-rev-mixed-same-sec-{mode}'
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo

                _init_summaries_db(agy_home, [(cid, f'RevMixed-{mode}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                env = self._cli_env(home, kit_home, mem_home)

                if mode == 'incremental':
                    (agy_home / 'history.jsonl').write_text(
                        json.dumps({'display': 'RevMixedSameSecPrompt', 'timestamp': t_bound_b, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n',
                        encoding='utf-8',
                    )
                    tpath = _write_transcript(agy_home, cid, [
                        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nRevMixedSameSecPrompt\n</USER_REQUEST>'},
                        {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': reply_b},
                        {'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': ''},
                    ])
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
                    with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                        hf.write(json.dumps({'display': 'RevMixedSameSecPrompt', 'timestamp': t_loose_a, 'workspace': str(repos['repo_a'])}) + '\n')
                    with open(tpath, 'a', encoding='utf-8') as tf:
                        tf.write(json.dumps({'step_index': 3, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nRevMixedSameSecPrompt\n</USER_REQUEST>'}) + '\n')
                        tf.write(json.dumps({'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'ReplySecond'}) + '\n')
                else:
                    (agy_home / 'history.jsonl').write_text(
                        json.dumps({'display': 'RevMixedSameSecPrompt', 'timestamp': t_bound_b, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n'
                        + json.dumps({'display': 'RevMixedSameSecPrompt', 'timestamp': t_loose_a, 'workspace': str(repos['repo_a'])}) + '\n',
                        encoding='utf-8',
                    )
                    tpath = _write_transcript(agy_home, cid, [
                        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nRevMixedSameSecPrompt\n</USER_REQUEST>'},
                        {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': reply_b},
                        {'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': ''},
                        {'step_index': 3, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': same_iso, 'content': '<USER_REQUEST>\nRevMixedSameSecPrompt\n</USER_REQUEST>'},
                        {'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': 'ReplySecond'},
                    ])

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

                def _assert_b_isolation(check_deliveries=False):
                    ans_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'ReplyFirstInB'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    ans_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyFirstInB'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(ans_a, [], msg=mode)
                    self.assertEqual(len(ans_b), 1, msg=mode)

                    st_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    st_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(len(st_a['compactions']), 0, msg=mode)
                    self.assertEqual(len(st_b['compactions']), 1, msg=mode)
                    self.assertEqual(st_a['checkpoints'].get('agy', 0), 0, msg=mode)
                    self.assertEqual(st_b['checkpoints'].get('agy', 0), 1, msg=mode)
                    if check_deliveries:
                        self.assertEqual(st_a['after_compaction_deliveries'].get('agy', 0), 0, msg=mode)
                        self.assertEqual(st_b['after_compaction_deliveries'].get('agy', 0), 1, msg=mode)

                _assert_b_isolation()

                hook_a = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_a'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                self.assertEqual(hook_a.stdout.strip(), '', msg=mode)

                hook_b1 = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                inj_b = json.loads(hook_b1.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
                self.assertIn('<mrcall-kit-memory kind="after-compaction">', inj_b, msg=mode)
                self.assertIn('CheckpointFirstForB', inj_b, msg=mode)

                hook_b2 = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                self.assertEqual(hook_b2.stdout.strip(), '', msg=mode)
                _assert_b_isolation(check_deliveries=True)

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                _assert_b_isolation(check_deliveries=True)

    def test_unbound_history_outside_git_does_not_match_git_repo_prompt(self):
        t0 = datetime.datetime(2026, 12, 12, 1, 50, 0, tzinfo=datetime.timezone.utc)
        cid = 'cid-unbound-outside-git'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            outside_dir = base / 'outside_non_git'
            outside_dir.mkdir()
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'OutsideNonGitLoose', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'OutsideLoosePrompt', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(outside_dir)}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nOutsideLoosePrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'), 'content': 'reply'},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            for phase in ('import', 'rebuild'):
                cmd = [sys.executable, str(recall_cli), 'import', '--project', str(repo)]
                if phase == 'rebuild':
                    cmd.append('--rebuild')
                subprocess.run(cmd, env=env, check=True, capture_output=True)
                op_hits = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'OutsideLoosePrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                all_hits = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--json', 'OutsideLoosePrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(op_hits, [], msg=phase)
                self.assertEqual([(h['session_id'], h['origin']) for h in all_hits], [(cid, 'unknown')], msg=phase)

    def test_cross_repo_file_write_turn_attributes_checkpoint_and_compaction_to_both_repos(self):
        t0 = datetime.datetime(2026, 12, 12, 2, 0, 0, tzinfo=datetime.timezone.utc)
        cid = 'cid-cross-repo-write-compaction'
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            touched_b = str(repos['repo_b'] / 'touched.py')
            _init_summaries_db(agy_home, [(cid, 'CrossRepoWriteCompaction', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'WriteIntoRepoB', 'timestamp': int(t0.timestamp() * 1000), 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0.isoformat().replace('+00:00', 'Z'), 'content': '<USER_REQUEST>\nWriteIntoRepoB\n</USER_REQUEST>'},
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0,
                    'created_at': (t0 + datetime.timedelta(seconds=1)).isoformat().replace('+00:00', 'Z'),
                    'content': (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: CrossRepoTouchCheckpoint\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    'tool_calls': [{'name': 'write_file', 'args': {'Path': touched_b, 'Content': 'y = 2\n'}}],
                },
                {'step_index': 2, 'source': 'SYSTEM', 'type': 'CHECKPOINT', 'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': (t0 + datetime.timedelta(seconds=2)).isoformat().replace('+00:00', 'Z'), 'content': ''},
            ])
            env = self._cli_env(home, kit_home, mem_home)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            hook_b1 = subprocess.run(
                [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                env=env, text=True, capture_output=True, check=True,
            )
            inj_b = json.loads(hook_b1.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
            self.assertIn('CrossRepoTouchCheckpoint', inj_b)

            hook_b2 = subprocess.run(
                [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                env=env, text=True, capture_output=True, check=True,
            )
            self.assertEqual(hook_b2.stdout.strip(), '')

            for phase in ('fresh', 'rebuild'):
                if phase == 'rebuild':
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                for repo_key in ('repo_a', 'repo_b'):
                    st = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos[repo_key]), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(len(st['compactions']), 1, msg=f'{phase}/{repo_key}')
                    self.assertEqual(st['checkpoints'].get('agy', 0), 1, msg=f'{phase}/{repo_key}')

    def test_three_prompt_same_second_cycle_recovery_keeps_turn_in_bound_project(self):
        same_sec = datetime.datetime(2026, 12, 12, 2, 15, 0, tzinfo=datetime.timezone.utc)
        same_iso = same_sec.isoformat().replace('+00:00', 'Z')
        t_h0 = int(same_sec.timestamp() * 1000) + 100
        t_h1 = int(same_sec.timestamp() * 1000) + 400
        t_h2 = int(same_sec.timestamp() * 1000) + 800
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        reply_b = (
            'ReplyThreeCycleB\n\n'
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: CheckpointThreeCycleB\n- Constraints: None\n- Decided: OK\n'
            '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        variants = (
            ('bound_b_first', 0),
            ('bound_b_middle', 1),
        )
        for vname, b_turn_idx in variants:
            for mode in ('fresh', 'incremental'):
                cid = f'cid-three-cycle-{vname}-{mode}'
                with tempfile.TemporaryDirectory() as tmp:
                    base = Path(tmp)
                    home = base / 'home'
                    home.mkdir()
                    kit_home = home / '.config' / 'mrcall-ai-kit'
                    kit_home.mkdir(parents=True)
                    agy_home = home / '.gemini' / 'antigravity-cli'
                    agy_home.mkdir(parents=True)
                    mem_home = base / 'mem-store'
                    repos = {}
                    for name in ('repo_a', 'repo_b'):
                        repo = base / name
                        (repo / 'docs').mkdir(parents=True)
                        (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                        subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                        (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                        subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                        repos[name] = repo

                    _init_summaries_db(agy_home, [(cid, f'ThreeCycle-{vname}-{mode}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                    env = self._cli_env(home, kit_home, mem_home)

                    hist_entries = [
                        (t_h0, str(repos['repo_b']) if b_turn_idx == 0 else str(repos['repo_a']), b_turn_idx == 0),
                        (t_h1, str(repos['repo_b']) if b_turn_idx == 1 else str(repos['repo_a']), b_turn_idx == 1),
                        (t_h2, str(repos['repo_a']), False),
                    ]
                    hist_lines = [
                        json.dumps({
                            'display': 'ThreeSameSecPrompt',
                            'timestamp': ts,
                            'workspace': ws,
                            **({'conversationId': cid} if bound else {}),
                        })
                        for ts, ws, bound in hist_entries
                    ]
                    steps = []
                    step_idx = 0
                    turn_step_ranges = []
                    for t_i in range(3):
                        start_pos = len(steps)
                        steps.append({
                            'step_index': step_idx, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                            'created_at': same_iso, 'content': '<USER_REQUEST>\nThreeSameSecPrompt\n</USER_REQUEST>',
                        })
                        step_idx += 1
                        steps.append({
                            'step_index': step_idx, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-4-neon', 'input_tokens': 1200 if t_i == b_turn_idx else 300,
                            'cache_read_tokens': 0, 'created_at': same_iso,
                            'content': reply_b if t_i == b_turn_idx else f'ReplyOtherTurn{t_i}',
                        })
                        step_idx += 1
                        if t_i == b_turn_idx:
                            steps.append({
                                'step_index': step_idx, 'source': 'SYSTEM', 'type': 'CHECKPOINT',
                                'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': '',
                            })
                            step_idx += 1
                        turn_step_ranges.append((start_pos, len(steps)))

                    if mode == 'incremental':
                        split_h = 1
                        split_s = turn_step_ranges[0][1]
                        (agy_home / 'history.jsonl').write_text(hist_lines[0] + '\n', encoding='utf-8')
                        tpath = _write_transcript(agy_home, cid, steps[:split_s])
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
                        with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                            for hl in hist_lines[split_h:]:
                                hf.write(hl + '\n')
                        with open(tpath, 'a', encoding='utf-8') as tf:
                            for st in steps[split_s:]:
                                tf.write(json.dumps(st) + '\n')
                    else:
                        (agy_home / 'history.jsonl').write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')
                        tpath = _write_transcript(agy_home, cid, steps)

                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

                    def _assert_b_owns_turn0(check_deliveries=False):
                        label = f'{vname}/{mode}'
                        ans_a = json.loads(subprocess.run(
                            [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'ReplyThreeCycleB'],
                            env=env, capture_output=True, text=True, check=True,
                        ).stdout)
                        ans_b = json.loads(subprocess.run(
                            [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyThreeCycleB'],
                            env=env, capture_output=True, text=True, check=True,
                        ).stdout)
                        self.assertEqual(ans_a, [], msg=label)
                        self.assertEqual(len(ans_b), 1, msg=label)

                        st_a = json.loads(subprocess.run(
                            [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                            env=env, capture_output=True, text=True, check=True,
                        ).stdout)
                        st_b = json.loads(subprocess.run(
                            [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                            env=env, capture_output=True, text=True, check=True,
                        ).stdout)
                        self.assertEqual(len(st_a['compactions']), 0, msg=label)
                        self.assertEqual(len(st_b['compactions']), 1, msg=label)
                        self.assertEqual(st_a['checkpoints'].get('agy', 0), 0, msg=label)
                        self.assertEqual(st_b['checkpoints'].get('agy', 0), 1, msg=label)
                        if check_deliveries:
                            self.assertEqual(st_a['after_compaction_deliveries'].get('agy', 0), 0, msg=label)
                            self.assertEqual(st_b['after_compaction_deliveries'].get('agy', 0), 1, msg=label)

                    _assert_b_owns_turn0()

                    hook_a = subprocess.run(
                        [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                        input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_a'].as_uri()], 'transcriptPath': str(tpath)}),
                        env=env, text=True, capture_output=True, check=True,
                    )
                    self.assertEqual(hook_a.stdout.strip(), '', msg=f'{vname}/{mode}')

                    hook_b1 = subprocess.run(
                        [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                        input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                        env=env, text=True, capture_output=True, check=True,
                    )
                    inj_b = json.loads(hook_b1.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
                    self.assertIn('CheckpointThreeCycleB', inj_b, msg=f'{vname}/{mode}')

                    hook_b2 = subprocess.run(
                        [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                        input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                        env=env, text=True, capture_output=True, check=True,
                    )
                    self.assertEqual(hook_b2.stdout.strip(), '', msg=f'{vname}/{mode}')
                    _assert_b_owns_turn0(check_deliveries=True)

                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                    _assert_b_owns_turn0(check_deliveries=True)

    def test_five_prompt_same_second_rebuild_preserves_b_ref_exclusivity_and_turn4_unknown(self):
        same_sec = datetime.datetime(2026, 6, 4, 10, 0, 0, tzinfo=datetime.timezone.utc)
        same_iso = '2026-06-04T10:00:00Z'
        base_ms = int(same_sec.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        for order in (('repo_a', 'repo_b'), ('repo_b', 'repo_a')):
            cid = f'cid-five-rebuild-{order[0]}-{order[1]}'
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo

                _init_summaries_db(agy_home, [(cid, f'FiveRebuild-{order[0]}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                env = self._cli_env(home, kit_home, mem_home)

                hist_lines = [
                    json.dumps({'display': 'FivePrompt Norm', 'timestamp': base_ms + 100, 'workspace': str(repos['repo_a'])}),
                    json.dumps({'display': 'FivePrompt Norm', 'timestamp': base_ms + 200, 'workspace': str(repos['repo_b']), 'conversationId': cid}),
                    json.dumps({'display': 'FivePrompt Norm', 'timestamp': base_ms + 300, 'workspace': str(repos['repo_a'])}),
                    json.dumps({'display': 'FivePrompt  Norm', 'timestamp': base_ms + 400, 'workspace': str(repos['repo_a']), 'conversationId': cid}),
                    json.dumps({'display': 'FivePrompt Norm', 'timestamp': base_ms + 500, 'workspace': str(repos['repo_a'])}),
                    json.dumps({'display': 'FivePrompt Norm', 'timestamp': base_ms + 600, 'workspace': str(repos['repo_b'])}),
                ]
                (agy_home / 'history.jsonl').write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')

                steps = []
                for t_i in range(5):
                    prompt_text = 'FivePrompt  Norm' if t_i == 3 else 'FivePrompt Norm'
                    steps.append({
                        'step_index': len(steps), 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': same_iso, 'content': f'<USER_REQUEST>\n{prompt_text}\n</USER_REQUEST>',
                    })
                    steps.append({
                        'step_index': len(steps), 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                        'created_at': same_iso, 'content': f'ReplyFiveTurn{t_i}',
                    })
                _write_transcript(agy_home, cid, steps)

                for proj_name in order:
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos[proj_name])], env=env, check=True, capture_output=True)

                ans_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'FivePrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(ans_b), 1, msg=str(order))
                b_ref = ans_b[0]['reference']
                self.assertTrue(b_ref.startswith('op-'), msg=str(ans_b))
                self.assertEqual(ans_b[0]['locator'], f'agy:{cid}:msg:msg-2', msg=str(ans_b))

                def _assert_five_state(tag):
                    show_b = subprocess.run(
                        [sys.executable, str(recall_cli), 'show', b_ref, '--project', str(repos['repo_b'])],
                        env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(show_b.returncode, 0, msg=f'{order}/{tag}: {show_b.stderr}')
                    self.assertIn('ReplyFiveTurn1', show_b.stdout, msg=f'{order}/{tag}')
                    self.assertNotIn('ReplyFiveTurn4', show_b.stdout, msg=f'{order}/{tag}')

                    show_a = subprocess.run(
                        [sys.executable, str(recall_cli), 'show', b_ref, '--project', str(repos['repo_a'])],
                        env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(show_a.returncode, 1, msg=f'{order}/{tag}: {show_a.stdout}')

                    ops_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--operator', '--json', 'FivePrompt'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual({item['locator'] for item in ops_a}, {f'agy:{cid}:msg:msg-0', f'agy:{cid}:msg:msg-6'}, msg=f'{order}/{tag}')
                    self.assertNotIn(b_ref, {item['reference'] for item in ops_a}, msg=f'{order}/{tag}')

                    st_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(st_a['counts']['agy'], {'operator': {'imported': 2}, 'unknown': {'n/a': 1}}, msg=f'{order}/{tag}')

                _assert_five_state('fresh')

                for rb_idx in (1, 2):
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                    _assert_five_state(f'rebuild-{rb_idx}')

    def test_rebuild_with_saved_loose_anchor_does_not_bind_later_b_entry_into_a_owned_turn(self):
        same_sec = datetime.datetime(2026, 6, 4, 11, 0, 0, tzinfo=datetime.timezone.utc)
        same_iso = '2026-06-04T11:00:00Z'
        base_ms = int(same_sec.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        reply_ckpt = (
            'ReplyLateBoundB\n\n'
            '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
            '- Goal: CheckpointLateBoundB\n- Constraints: None\n- Decided: OK\n'
            '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
            '===MRCALL-CHECKPOINT-END==='
        )
        for vname, b_offset_ms in (('b_after', 400), ('b_before', 50)):
            cid = f'cid-saved-loose-{vname}'
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo

                _init_summaries_db(agy_home, [(cid, f'SavedLoose-{vname}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                env = self._cli_env(home, kit_home, mem_home)

                hist_a = json.dumps({'display': 'TwoSamePrompts', 'timestamp': base_ms + 100, 'workspace': str(repos['repo_a'])})
                (agy_home / 'history.jsonl').write_text(hist_a + '\n', encoding='utf-8')
                steps = [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': same_iso, 'content': '<USER_REQUEST>\nTwoSamePrompts\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                        'created_at': same_iso, 'content': 'ReplyTurnZeroA',
                    },
                    {
                        'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': same_iso, 'content': '<USER_REQUEST>\nTwoSamePrompts\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-4-neon', 'input_tokens': 1200, 'cache_read_tokens': 0,
                        'created_at': same_iso, 'content': reply_ckpt,
                    },
                    {
                        'step_index': 4, 'source': 'SYSTEM', 'type': 'CHECKPOINT',
                        'input_tokens': 250, 'cache_read_tokens': 0, 'created_at': same_iso, 'content': '',
                    },
                ]
                tpath = _write_transcript(agy_home, cid, steps)

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

                with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                    hf.write(json.dumps({'display': 'TwoSamePrompts', 'timestamp': base_ms + b_offset_ms, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n')

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)

                ans_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'ReplyLateBoundB'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                ans_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyLateBoundB'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(ans_a, [], msg=vname)
                self.assertEqual(len(ans_b), 1, msg=vname)

                st_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_a']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                st_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'status', '--project', str(repos['repo_b']), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(st_a['compactions']), 0, msg=vname)
                self.assertEqual(len(st_b['compactions']), 1, msg=vname)
                self.assertEqual(st_a['checkpoints'].get('agy', 0), 0, msg=vname)
                self.assertEqual(st_b['checkpoints'].get('agy', 0), 1, msg=vname)

                hook_a = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_a'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                self.assertEqual(hook_a.stdout.strip(), '', msg=vname)

                hook_b = subprocess.run(
                    [sys.executable, str(recall_cli), 'hook', 'PreInvocation', '--client', 'agy'],
                    input=json.dumps({'conversationId': cid, 'workspacePaths': [repos['repo_b'].as_uri()], 'transcriptPath': str(tpath)}),
                    env=env, text=True, capture_output=True, check=True,
                )
                inj_b = json.loads(hook_b.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
                self.assertIn('CheckpointLateBoundB', inj_b, msg=vname)

    def test_rebuild_preserves_reference_identity_and_reconciliation_state_across_repos(self):
        same_sec = datetime.datetime(2026, 6, 4, 12, 0, 0, tzinfo=datetime.timezone.utc)
        same_iso = '2026-06-04T12:00:00Z'
        base_ms = int(same_sec.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        for mark_in in ('repo_b', 'repo_a'):
            for order in (('repo_a', 'repo_b'), ('repo_b', 'repo_a')):
                cid = f'cid-cross-reconcile-{mark_in}-{order[0]}-{order[1]}'
                tag = f'{mark_in}/{order[0]}->{order[1]}'
                with tempfile.TemporaryDirectory() as tmp:
                    base = Path(tmp)
                    home = base / 'home'
                    home.mkdir()
                    kit_home = home / '.config' / 'mrcall-ai-kit'
                    kit_home.mkdir(parents=True)
                    agy_home = home / '.gemini' / 'antigravity-cli'
                    agy_home.mkdir(parents=True)
                    mem_home = base / 'mem-store'
                    repos = {}
                    for name in ('repo_a', 'repo_b'):
                        repo = base / name
                        (repo / 'docs').mkdir(parents=True)
                        (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                        subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                        (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                        subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                        subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                        repos[name] = repo

                    _init_summaries_db(agy_home, [(cid, f'CrossReconcile-{tag}', '', 0, json.dumps([repos['repo_b'].as_uri()]))])
                    env = self._cli_env(home, kit_home, mem_home)

                    hist_path = agy_home / 'history.jsonl'
                    hist_path.write_text(
                        json.dumps({'display': 'CrossStoreReconcile', 'timestamp': base_ms + 400, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n',
                        encoding='utf-8',
                    )
                    initial_steps = [
                        {
                            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                            'created_at': same_iso, 'content': '<USER_REQUEST>\nCrossStoreReconcile\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                            'created_at': same_iso, 'content': 'ReplyCrossTurn0',
                            'tool_calls': [{'name': 'write_file', 'args': {'Path': str(repos['repo_a'] / 'app.py'), 'Content': 'x = 2\n'}}],
                        },
                    ]
                    tpath = _write_transcript(agy_home, cid, initial_steps)

                    for proj_name in order:
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos[proj_name])], env=env, check=True, capture_output=True)

                    ops_init_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'CrossStoreReconcile'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(len(ops_init_b), 1, msg=tag)
                    orig_ref = ops_init_b[0]['reference']

                    for check_proj in ('repo_a', 'repo_b'):
                        show_init = subprocess.run(
                            [sys.executable, str(recall_cli), 'show', orig_ref, '--project', str(repos[check_proj]), '--json'],
                            env=env, capture_output=True, text=True,
                        )
                        self.assertEqual(show_init.returncode, 0, msg=f'{tag}/init/{check_proj}: {show_init.stderr}')
                        data_init = json.loads(show_init.stdout)
                        self.assertEqual(data_init['turn_id'], 'turn-0', msg=f'{tag}/init/{check_proj}')
                        self.assertEqual(data_init['turn']['final_answer'], 'ReplyCrossTurn0', msg=f'{tag}/init/{check_proj}')

                    subprocess.run(
                        [sys.executable, str(recall_cli), 'reconcile', orig_ref, '--nothing', '--project', str(repos[mark_in])],
                        env=env, check=True, capture_output=True,
                    )

                    with open(hist_path, 'a', encoding='utf-8') as hf:
                        hf.write(json.dumps({'display': 'CrossStoreReconcile', 'timestamp': base_ms + 50, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n')
                    later_steps = [
                        {
                            'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                            'created_at': same_iso, 'content': '<USER_REQUEST>\nCrossStoreReconcile\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-4-neon', 'input_tokens': 300, 'cache_read_tokens': 0,
                            'created_at': same_iso, 'content': 'ReplyCrossTurn1',
                        },
                    ]
                    with open(tpath, 'a', encoding='utf-8') as tf:
                        for st in later_steps:
                            tf.write(json.dumps(st) + '\n')

                    for rb_idx in (1, 2):
                        for proj_name in order:
                            subprocess.run(
                                [sys.executable, str(recall_cli), 'import', '--project', str(repos[proj_name]), '--rebuild'],
                                env=env, check=True, capture_output=True,
                            )
                        rb_tag = f'{tag}/rebuild-{rb_idx}'

                        show_orig_a = subprocess.run(
                            [sys.executable, str(recall_cli), 'show', orig_ref, '--project', str(repos['repo_a']), '--json'],
                            env=env, capture_output=True, text=True,
                        )
                        self.assertEqual(show_orig_a.returncode, 0, msg=f'{rb_tag}: {show_orig_a.stderr}')
                        data_a = json.loads(show_orig_a.stdout)
                        self.assertEqual(data_a['turn_id'], 'turn-0', msg=rb_tag)
                        self.assertEqual(data_a['msg_id'], 'msg-0', msg=rb_tag)
                        self.assertEqual(data_a['turn']['final_answer'], 'ReplyCrossTurn0', msg=rb_tag)
                        self.assertEqual(
                            data_a['state'],
                            'nothing-durable' if mark_in == 'repo_a' else 'imported',
                            msg=rb_tag,
                        )

                        show_orig_b = subprocess.run(
                            [sys.executable, str(recall_cli), 'show', orig_ref, '--project', str(repos['repo_b']), '--json'],
                            env=env, capture_output=True, text=True,
                        )
                        self.assertEqual(show_orig_b.returncode, 0, msg=f'{rb_tag}: {show_orig_b.stderr}')
                        data_b = json.loads(show_orig_b.stdout)
                        self.assertEqual(data_b['turn_id'], 'turn-0', msg=rb_tag)
                        self.assertEqual(data_b['msg_id'], 'msg-0', msg=rb_tag)
                        self.assertEqual(data_b['turn']['final_answer'], 'ReplyCrossTurn0', msg=rb_tag)
                        self.assertEqual(
                            data_b['state'],
                            'nothing-durable' if mark_in == 'repo_b' else 'imported',
                            msg=rb_tag,
                        )

                        ops_a = json.loads(subprocess.run(
                            [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--operator', '--json', 'CrossStoreReconcile'],
                            env=env, capture_output=True, text=True, check=True,
                        ).stdout)
                        self.assertEqual({item['locator'] for item in ops_a}, {f'agy:{cid}:msg:msg-0', f'agy:{cid}:msg:msg-2'}, msg=rb_tag)
                        by_loc_a = {item['locator']: item['reference'] for item in ops_a}
                        self.assertEqual(by_loc_a[f'agy:{cid}:msg:msg-0'], orig_ref, msg=rb_tag)
                        ref_turn1 = by_loc_a[f'agy:{cid}:msg:msg-2']
                        self.assertNotEqual(ref_turn1, orig_ref, msg=rb_tag)

                        show_turn1_a = subprocess.run(
                            [sys.executable, str(recall_cli), 'show', ref_turn1, '--project', str(repos['repo_a']), '--json'],
                            env=env, capture_output=True, text=True,
                        )
                        self.assertEqual(show_turn1_a.returncode, 0, msg=f'{rb_tag}: {show_turn1_a.stderr}')
                        data_t1_a = json.loads(show_turn1_a.stdout)
                        self.assertEqual(data_t1_a['turn_id'], 'turn-1', msg=rb_tag)
                        self.assertEqual(data_t1_a['msg_id'], 'msg-2', msg=rb_tag)
                        self.assertEqual(data_t1_a['turn']['final_answer'], 'ReplyCrossTurn1', msg=rb_tag)
                        self.assertEqual(data_t1_a['state'], 'imported', msg=rb_tag)

                        show_turn1_b = subprocess.run(
                            [sys.executable, str(recall_cli), 'show', ref_turn1, '--project', str(repos['repo_b']), '--json'],
                            env=env, capture_output=True, text=True,
                        )
                        self.assertEqual(show_turn1_b.returncode, 1, msg=f'{rb_tag}: {show_turn1_b.stdout}')

                        ops_b = json.loads(subprocess.run(
                            [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'CrossStoreReconcile'],
                            env=env, capture_output=True, text=True, check=True,
                        ).stdout)
                        self.assertEqual(len(ops_b), 1, msg=rb_tag)
                        self.assertEqual(ops_b[0]['locator'], f'agy:{cid}:msg:msg-0', msg=rb_tag)
                        self.assertEqual(ops_b[0]['reference'], orig_ref, msg=rb_tag)

    def test_history_only_reconciliation_survives_transcript_arrival_and_rebuilds(self):
        t0 = datetime.datetime(2026, 6, 4, 13, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T13:00:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-hist-to-transcript-reconcile'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            (repo / 'docs').mkdir(parents=True)
            (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

            _init_summaries_db(agy_home, [(cid, 'HistToTranscriptReconcile', '', 0, json.dumps([repo.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'HistToTranscriptPrompt', 'timestamp': t0_ms, 'workspace': str(repo), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo)], env=env, check=True, capture_output=True)
            ops = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo), '--operator', '--json', 'HistToTranscriptPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(ops), 1)
            orig_ref = ops[0]['reference']
            self.assertTrue(ops[0]['locator'].startswith(f'agy:{cid}:msg:hist-'), msg=str(ops[0]))

            subprocess.run([sys.executable, str(recall_cli), 'reconcile', orig_ref, '--nothing', '--project', str(repo)], env=env, check=True, capture_output=True)
            pre = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'show', orig_ref, '--project', str(repo), '--json'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(pre['state'], 'nothing-durable')

            _write_transcript(agy_home, cid, [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t0_iso, 'content': '<USER_REQUEST>\nHistToTranscriptPrompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t0_iso, 'content': 'ReplyHistArrived',
                },
            ])

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
                post = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'show', orig_ref, '--project', str(repo), '--json'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(post['msg_id'], 'msg-0', msg=f'rebuild-{rb_idx}')
                self.assertEqual(post['turn_id'], 'turn-0', msg=f'rebuild-{rb_idx}')
                self.assertEqual(post['turn']['final_answer'], 'ReplyHistArrived', msg=f'rebuild-{rb_idx}')
                self.assertEqual(post['state'], 'nothing-durable', msg=f'rebuild-{rb_idx}')

    def test_incremental_import_reserves_issued_bound_ref_from_other_repo_across_rebuild(self):
        t0 = datetime.datetime(2026, 6, 4, 14, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T14:00:00Z'
        t1_iso = '2026-06-04T14:00:02Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        for order in (('repo_a', 'repo_b'), ('repo_b', 'repo_a')):
            cid = f'cid-inc-reserve-{order[0]}-{order[1]}'
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                home = base / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                agy_home = home / '.gemini' / 'antigravity-cli'
                agy_home.mkdir(parents=True)
                mem_home = base / 'mem-store'
                repos = {}
                for name in ('repo_a', 'repo_b'):
                    repo = base / name
                    (repo / 'docs').mkdir(parents=True)
                    (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                    (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                    subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                    repos[name] = repo

                _init_summaries_db(agy_home, [(cid, f'IncReserve-{order[0]}', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
                env = self._cli_env(home, kit_home, mem_home)

                hist_path = agy_home / 'history.jsonl'
                hist_path.write_text(
                    json.dumps({'display': 'IncReservePrompt', 'timestamp': t0_ms + 100, 'workspace': str(repos['repo_a'])}) + '\n',
                    encoding='utf-8',
                )
                steps = [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': t0_iso, 'content': '<USER_REQUEST>\nIncReservePrompt\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                        'created_at': t0_iso, 'content': 'ReplyIncPin0',
                    },
                ]
                tpath = _write_transcript(agy_home, cid, steps)

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)

                with open(hist_path, 'a', encoding='utf-8') as hf:
                    hf.write(json.dumps({'display': 'IncReservePrompt', 'timestamp': t0_ms + 400, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n')

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
                ops_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'IncReservePrompt'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(ops_b), 1, msg=str(order))
                self.assertEqual(ops_b[0]['locator'], f'agy:{cid}:msg:msg-0', msg=str(order))
                b_ref = ops_b[0]['reference']

                later = [
                    {
                        'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': t1_iso, 'content': '<USER_REQUEST>\nIncReservePrompt\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                        'created_at': t1_iso, 'content': 'ReplyIncPin1',
                    },
                ]
                with open(tpath, 'a', encoding='utf-8') as tf:
                    for st in later:
                        tf.write(json.dumps(st) + '\n')

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

                def _assert_reserved(phase):
                    show_a = subprocess.run(
                        [sys.executable, str(recall_cli), 'show', b_ref, '--project', str(repos['repo_a']), '--json'],
                        env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(show_a.returncode, 1, msg=f'{order}/{phase}: {show_a.stdout}')

                    show_b = subprocess.run(
                        [sys.executable, str(recall_cli), 'show', b_ref, '--project', str(repos['repo_b']), '--json'],
                        env=env, capture_output=True, text=True,
                    )
                    self.assertEqual(show_b.returncode, 0, msg=f'{order}/{phase}: {show_b.stderr}')
                    data_b = json.loads(show_b.stdout)
                    self.assertEqual(data_b['msg_id'], 'msg-0', msg=f'{order}/{phase}')
                    self.assertEqual(data_b['turn_id'], 'turn-0', msg=f'{order}/{phase}')
                    self.assertEqual(data_b['turn']['final_answer'], 'ReplyIncPin0', msg=f'{order}/{phase}')

                    ops_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--operator', '--json', 'IncReservePrompt'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertNotIn(b_ref, {item['reference'] for item in ops_a}, msg=f'{order}/{phase}')

                    ans_a = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'ReplyIncPin1'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    ans_b = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyIncPin1'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(ans_a, [], msg=f'{order}/{phase}')
                    self.assertEqual(len(ans_b), 1, msg=f'{order}/{phase}')

                _assert_reserved('incremental')

                for rb_idx in (1, 2):
                    for proj_name in order:
                        subprocess.run(
                            [sys.executable, str(recall_cli), 'import', '--project', str(repos[proj_name]), '--rebuild'],
                            env=env, check=True, capture_output=True,
                        )
                    _assert_reserved(f'rebuild-{rb_idx}')

    def test_rebuild_preserves_reconciled_turn_after_linked_worktree_removed(self):
        t0 = datetime.datetime(2026, 6, 4, 15, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T15:00:00Z'
        t1_iso = '2026-06-04T15:00:10Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-removed-worktree-reconcile'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            wt_a = base / 'wt_a'
            subprocess.run(['git', '-C', str(repos['repo_a']), 'worktree', 'add', '-q', '-b', 'feat-wt', str(wt_a)], check=True)

            _init_summaries_db(agy_home, [(cid, 'RemovedWorktreeSwitch', '', 0, json.dumps([repos['repo_b'].as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)

            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'StartInRepoB', 'timestamp': t0_ms, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'SwitchToWorktreeA', 'timestamp': t1_ms, 'workspace': str(wt_a), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t0_iso, 'content': '<USER_REQUEST>\nStartInRepoB\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t0_iso, 'content': 'ReplyRepoB',
                },
                {
                    'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t1_iso, 'content': '<USER_REQUEST>\nSwitchToWorktreeA\n</USER_REQUEST>',
                },
                {
                    'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t1_iso, 'content': 'ReplyWorktreeA',
                },
            ])

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            ops_a = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--operator', '--json', 'SwitchToWorktreeA'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(ops_a), 1)
            self.assertEqual(ops_a[0]['locator'], f'agy:{cid}:msg:msg-2')
            op_ref = ops_a[0]['reference']

            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run(['git', '-C', str(repos['repo_a']), 'worktree', 'remove', '--force', str(wt_a)], check=True)
            self.assertFalse(wt_a.exists())

            def _assert_worktree_turn(phase):
                show_a = subprocess.run(
                    [sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repos['repo_a']), '--json'],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(show_a.returncode, 0, msg=f'{phase}: {show_a.stderr}')
                data_a = json.loads(show_a.stdout)
                self.assertEqual(data_a['msg_id'], 'msg-2', msg=phase)
                self.assertEqual(data_a['turn_id'], 'turn-1', msg=phase)
                self.assertEqual(data_a['turn']['final_answer'], 'ReplyWorktreeA', msg=phase)
                self.assertEqual(data_a['state'], 'nothing-durable', msg=phase)

                show_b = subprocess.run(
                    [sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repos['repo_b']), '--json'],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(show_b.returncode, 1, msg=f'{phase}: {show_b.stdout}')

            _assert_worktree_turn('before-rebuild')

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                _assert_worktree_turn(f'rebuild-{rb_idx}')

            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'add', '-q', '-b', 'feat-wt-b', str(wt_a)], check=True)
            cid_reuse = 'cid-reuse-b'
            _init_summaries_db(agy_home, [
                (cid_reuse, 'ReusePathRepoB', '', 0, json.dumps([wt_a.as_uri()])),
            ])
            t2_ms = t1_ms + 20000
            t2_iso = '2026-06-04T15:00:30Z'
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': 'DisplayReuseB', 'timestamp': t2_ms, 'workspace': str(wt_a), 'conversationId': cid_reuse}) + '\n')
            _write_transcript(agy_home, cid_reuse, [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t2_iso, 'content': '<USER_REQUEST>\nDisplayReuseB\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t2_iso, 'content': 'ReplyReuseWorktreeB',
                },
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            def _assert_reuse_b(phase):
                reuse_b = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyReuseWorktreeB'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                reuse_a = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--json', 'ReplyReuseWorktreeB'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(reuse_b), 1, msg=phase)
                self.assertEqual(reuse_a, [], msg=phase)

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                _assert_worktree_turn(f'reuse-live-{rb_idx}')
                _assert_reuse_b(f'reuse-live-{rb_idx}')

            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'remove', '--force', str(wt_a)], check=True)
            self.assertFalse(wt_a.exists())

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                _assert_worktree_turn(f'reuse-removed-{rb_idx}')
                _assert_reuse_b(f'reuse-removed-{rb_idx}')

    def test_nested_git_repository_switch_keeps_inner_turn_in_inner_repo(self):
        t0 = datetime.datetime(2026, 6, 4, 16, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T16:00:00Z'
        t1_iso = '2026-06-04T16:00:10Z'
        t2_iso = '2026-06-04T16:00:20Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        t2_ms = t0_ms + 20000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            outer = base / 'outer'
            (outer / 'docs').mkdir(parents=True)
            (outer / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.name', 'Test'], check=True)
            (outer / 'outer.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'add', 'outer.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(outer), 'commit', '-q', '-m', 'init outer'], check=True)

            inner = outer / 'inner'
            (inner / 'docs').mkdir(parents=True)
            (inner / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(inner), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(inner), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(inner), 'config', 'user.name', 'Test'], check=True)
            (inner / 'inner.py').write_text('y = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(inner), 'add', 'inner.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(inner), 'commit', '-q', '-m', 'init inner'], check=True)

            cid_tr = 'cid-nested-transcript'
            cid_hist = 'cid-nested-histonly'
            _init_summaries_db(agy_home, [
                (cid_tr, 'NestedTranscript', '', 0, json.dumps([outer.as_uri()])),
                (cid_hist, 'NestedHistOnly', '', 0, json.dumps([outer.as_uri()])),
            ])
            env = self._cli_env(home, kit_home, mem_home)

            hist_path = agy_home / 'history.jsonl'
            hist_path.write_text(
                json.dumps({'display': 'OuterStartPrompt', 'timestamp': t0_ms, 'workspace': str(outer), 'conversationId': cid_tr}) + '\n'
                + json.dumps({'display': 'DisplayInnerTurn', 'timestamp': t1_ms, 'workspace': str(inner), 'conversationId': cid_tr}) + '\n'
                + json.dumps({'display': 'DisplayOuterHistOnly', 'timestamp': t0_ms, 'workspace': str(outer), 'conversationId': cid_hist}) + '\n'
                + json.dumps({'display': 'DisplayInnerHistOnly', 'timestamp': t1_ms, 'workspace': str(inner), 'conversationId': cid_hist}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid_tr, [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t0_iso, 'content': '<USER_REQUEST>\nOuterStartPrompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t0_iso, 'content': 'ReplyOuterTurn',
                },
                {
                    'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t1_iso, 'content': '<USER_REQUEST>\nDisplayInnerTurn\n</USER_REQUEST>',
                },
                {
                    'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t1_iso, 'content': 'ReplyNestedInner',
                },
            ])

            def _assert_nested(phase, expect_followup=False):
                in_tr = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(inner), '--json', 'ReplyNestedInner'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                out_tr = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplyNestedInner'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(in_tr), 1, msg=phase)
                self.assertEqual(out_tr, [], msg=phase)

                in_hist = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(inner), '--operator', '--json', 'DisplayInnerHistOnly'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                out_hist = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'DisplayInnerHistOnly'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(in_hist), 1, msg=phase)
                self.assertEqual(out_hist, [], msg=phase)

                if expect_followup:
                    in_fu = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(inner), '--json', 'ReplyInnerFollowUp'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    out_fu = json.loads(subprocess.run(
                        [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplyInnerFollowUp'],
                        env=env, capture_output=True, text=True, check=True,
                    ).stdout)
                    self.assertEqual(len(in_fu), 1, msg=phase)
                    self.assertEqual(out_fu, [], msg=phase)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer)], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(inner)], env=env, check=True, capture_output=True)
            _assert_nested('fresh')

            with open(hist_path, 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': 'DisplayInnerFollowUp', 'timestamp': t2_ms, 'workspace': str(inner), 'conversationId': cid_tr}) + '\n')
            with open(tpath, 'a', encoding='utf-8') as tf:
                for st in [
                    {
                        'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': t2_iso, 'content': '<USER_REQUEST>\nDisplayInnerFollowUp\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                        'created_at': t2_iso, 'content': 'ReplyInnerFollowUp',
                    },
                ]:
                    tf.write(json.dumps(st) + '\n')

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer)], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(inner)], env=env, check=True, capture_output=True)
            _assert_nested('incremental', expect_followup=True)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer), '--rebuild'], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(inner), '--rebuild'], env=env, check=True, capture_output=True)
            _assert_nested('rebuild', expect_followup=True)

    def test_git_init_in_subdir_moves_turn_to_new_repo_on_rebuild(self):
        t0 = datetime.datetime(2026, 6, 4, 17, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T17:00:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-subdir-git-init'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            outer = base / 'outer'
            (outer / 'docs').mkdir(parents=True)
            (outer / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.name', 'Test'], check=True)
            (outer / 'outer.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'add', 'outer.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(outer), 'commit', '-q', '-m', 'init outer'], check=True)

            sub = outer / 'sub'
            sub.mkdir()
            _init_summaries_db(agy_home, [(cid, 'SubdirGitInit', '', 0, json.dumps([sub.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)

            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SubdirMovePrompt', 'timestamp': t0_ms, 'workspace': str(sub), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t0_iso, 'content': '<USER_REQUEST>\nSubdirMovePrompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t0_iso, 'content': 'ReplySubdirMove',
                },
            ])

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer)], env=env, check=True, capture_output=True)
            pre_out = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplySubdirMove'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(pre_out), 1)

            (sub / 'docs').mkdir(parents=True)
            (sub / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(sub), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(sub), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(sub), 'config', 'user.name', 'Test'], check=True)
            (sub / 'sub.py').write_text('z = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(sub), 'add', 'sub.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(sub), 'commit', '-q', '-m', 'init sub'], check=True)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer), '--rebuild'], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(sub), '--rebuild'], env=env, check=True, capture_output=True)

            post_out = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplySubdirMove'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            post_sub = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(sub), '--json', 'ReplySubdirMove'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(post_out, [])
            self.assertEqual(len(post_sub), 1)

    def test_git_init_in_subdir_after_transcript_deleted_moves_without_duplication(self):
        t0 = datetime.datetime(2026, 6, 4, 18, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T18:00:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-subdir-vanish-git-init'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            outer = base / 'outer'
            (outer / 'docs').mkdir(parents=True)
            (outer / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.name', 'Test'], check=True)
            (outer / 'outer.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'add', 'outer.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(outer), 'commit', '-q', '-m', 'init outer'], check=True)

            sub = outer / 'sub'
            sub.mkdir()
            _init_summaries_db(agy_home, [(cid, 'SubdirVanishGitInit', '', 0, json.dumps([sub.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)

            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SubdirVanishPrompt', 'timestamp': t0_ms, 'workspace': str(sub), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': t0_iso, 'content': '<USER_REQUEST>\nSubdirVanishPrompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0,
                    'created_at': t0_iso, 'content': 'ReplySubdirVanish',
                },
            ])

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer)], env=env, check=True, capture_output=True)
            ops_outer = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'SubdirVanishPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(ops_outer), 1)
            op_ref = ops_outer[0]['reference']

            Path(tpath).unlink()

            (sub / 'docs').mkdir(parents=True)
            (sub / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(sub), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(sub), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(sub), 'config', 'user.name', 'Test'], check=True)
            (sub / 'sub.py').write_text('z = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(sub), 'add', 'sub.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(sub), 'commit', '-q', '-m', 'init sub'], check=True)

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(sub), '--rebuild'], env=env, check=True, capture_output=True)

                show_outer = subprocess.run(
                    [sys.executable, str(recall_cli), 'show', op_ref, '--project', str(outer), '--json'],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(show_outer.returncode, 1, msg=f'rebuild-{rb_idx}: {show_outer.stdout}')
                search_outer = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplySubdirVanish'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(search_outer, [], msg=f'rebuild-{rb_idx}')

                show_sub = subprocess.run(
                    [sys.executable, str(recall_cli), 'show', op_ref, '--project', str(sub), '--json'],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(show_sub.returncode, 0, msg=f'rebuild-{rb_idx}: {show_sub.stderr}')
                sub_data = json.loads(show_sub.stdout)
                self.assertEqual(sub_data['origin'], 'operator', msg=f'rebuild-{rb_idx}')
                self.assertEqual(sub_data['text'], 'SubdirVanishPrompt', msg=f'rebuild-{rb_idx}')

    def test_rebuild_preserves_reconciled_turn_when_nested_repo_reuses_worktree_path(self):
        t0 = datetime.datetime(2026, 6, 4, 19, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T19:00:00Z'
        t1_iso = '2026-06-04T19:00:10Z'
        t2_iso = '2026-06-04T19:00:30Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        t2_ms = t0_ms + 30000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-nested-reuse-worktree'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            repo_a = base / 'repo_a'
            (repo_a / 'docs').mkdir(parents=True)
            (repo_a / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo_a), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo_a), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo_a), 'config', 'user.name', 'Test'], check=True)
            (repo_a / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo_a), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo_a), 'commit', '-q', '-m', 'init a'], check=True)

            repo_b = repo_a / 'nested_b'
            (repo_b / 'docs').mkdir(parents=True)
            (repo_b / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo_b), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(repo_b), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(repo_b), 'config', 'user.name', 'Test'], check=True)
            (repo_b / 'nested.py').write_text('y = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo_b), 'add', 'nested.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(repo_b), 'commit', '-q', '-m', 'init nested b'], check=True)

            wt_a = base / 'wt_a'
            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'add', '-q', '-b', 'feat-a', str(wt_a)], check=True)
            _init_summaries_db(agy_home, [(cid, 'NestedReuseWorktree', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)

            hist_path = agy_home / 'history.jsonl'
            hist_path.write_text(
                json.dumps({'display': 'StartInRepoA', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'SwitchToWtAForNestedTest', 'timestamp': t1_ms, 'workspace': str(wt_a), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nStartInRepoA\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyNestedA0'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nSwitchToWtAForNestedTest\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyWorktreeNestedA'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a)], env=env, check=True, capture_output=True)
            ops_a = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo_a), '--operator', '--json', 'SwitchToWtAForNestedTest'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(ops_a), 1)
            op_ref = ops_a[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', str(repo_a)], env=env, check=True, capture_output=True)

            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'remove', '--force', str(wt_a)], check=True)
            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'add', '-q', '-b', 'feat-nested-b', str(wt_a)], check=True)
            cid_reuse = 'cid-nested-b-reuse'
            _init_summaries_db(agy_home, [(cid_reuse, 'NestedBReuse', '', 0, json.dumps([wt_a.as_uri()]))])
            with open(hist_path, 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': 'DisplayNestedB', 'timestamp': t2_ms, 'workspace': str(wt_a), 'conversationId': cid_reuse}) + '\n')
            _write_transcript(agy_home, cid_reuse, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t2_iso, 'content': '<USER_REQUEST>\nDisplayNestedB\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t2_iso, 'content': 'ReplyNestedReuseB'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_b)], env=env, check=True, capture_output=True)

            def _assert_state(phase):
                show_a = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_a), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_a.returncode, 0, msg=f'{phase}: {show_a.stderr}')
                data_a = json.loads(show_a.stdout)
                self.assertEqual(data_a['msg_id'], 'msg-2', msg=phase)
                self.assertEqual(data_a['turn_id'], 'turn-1', msg=phase)
                self.assertEqual(data_a['turn']['final_answer'], 'ReplyWorktreeNestedA', msg=phase)
                self.assertEqual(data_a['state'], 'nothing-durable', msg=phase)
                show_b = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_b), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_b.returncode, 1, msg=f'{phase}: {show_b.stdout}')
                search_b = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--json', 'ReplyNestedReuseB'], env=env, capture_output=True, text=True, check=True).stdout)
                search_a = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_a), '--json', 'ReplyNestedReuseB'], env=env, capture_output=True, text=True, check=True).stdout)
                self.assertEqual(len(search_b), 1, msg=phase)
                self.assertEqual(search_a, [], msg=phase)

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_b), '--rebuild'], env=env, check=True, capture_output=True)
                _assert_state(f'live-{rb_idx}')

            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'remove', '--force', str(wt_a)], check=True)
            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_b), '--rebuild'], env=env, check=True, capture_output=True)
                _assert_state(f'removed-{rb_idx}')

    def test_catalog_upgrade_from_pre_is_worktree_preserves_reused_worktree_turn(self):
        t0 = datetime.datetime(2026, 6, 4, 20, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T20:00:00Z'
        t1_iso = '2026-06-04T20:00:10Z'
        t2_iso = '2026-06-04T20:00:30Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        t2_ms = t0_ms + 30000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-upgrade-pre-is-worktree'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            wt_a = base / 'wt_a'
            subprocess.run(['git', '-C', str(repos['repo_a']), 'worktree', 'add', '-q', '-b', 'feat-upg', str(wt_a)], check=True)
            _init_summaries_db(agy_home, [(cid, 'UpgradeWorktree', '', 0, json.dumps([repos['repo_b'].as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)

            hist_path = agy_home / 'history.jsonl'
            hist_path.write_text(
                json.dumps({'display': 'StartInB', 'timestamp': t0_ms, 'workspace': str(repos['repo_b']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'WorktreeAUpgPrompt', 'timestamp': t1_ms, 'workspace': str(wt_a), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nStartInB\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyUpgB'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nWorktreeAUpgPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyUpgWorktreeA'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
            ops_a = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_a']), '--operator', '--json', 'WorktreeAUpgPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(ops_a), 1)
            op_ref = ops_a[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)

            # Downgrade `known_workspaces` in catalog.sqlite to the exact pre-`is_worktree` schema (f148c99).
            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                old_rows = cat_conn.execute('SELECT session_id, workspace_path, project_root FROM known_workspaces').fetchall()
                cat_conn.execute('DROP TABLE known_workspaces')
                cat_conn.execute(
                    'CREATE TABLE known_workspaces('
                    'session_id TEXT NOT NULL, workspace_path TEXT NOT NULL, project_root TEXT NOT NULL, '
                    'PRIMARY KEY(session_id, workspace_path))'
                )
                cat_conn.executemany(
                    'INSERT INTO known_workspaces(session_id, workspace_path, project_root) VALUES(?,?,?)',
                    old_rows,
                )
                cat_conn.commit()
            finally:
                cat_conn.close()

            # Replace wt_a with repo_b's linked worktree before upgrading the catalog.
            subprocess.run(['git', '-C', str(repos['repo_a']), 'worktree', 'remove', '--force', str(wt_a)], check=True)
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'add', '-q', '-b', 'feat-upg-b', str(wt_a)], check=True)
            cid_reuse = 'cid-upg-reuse-b'
            _init_summaries_db(agy_home, [(cid_reuse, 'UpgradeReuseB', '', 0, json.dumps([wt_a.as_uri()]))])
            with open(hist_path, 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': 'DisplayUpgReuseB', 'timestamp': t2_ms, 'workspace': str(wt_a), 'conversationId': cid_reuse}) + '\n')
            _write_transcript(agy_home, cid_reuse, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t2_iso, 'content': '<USER_REQUEST>\nDisplayUpgReuseB\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t2_iso, 'content': 'ReplyUpgReuseB'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a']), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
                show_a = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repos['repo_a']), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_a.returncode, 0, msg=f'rebuild-{rb_idx}: {show_a.stderr}')
                data_a = json.loads(show_a.stdout)
                self.assertEqual(data_a['msg_id'], 'msg-2', msg=f'rebuild-{rb_idx}')
                self.assertEqual(data_a['turn_id'], 'turn-1', msg=f'rebuild-{rb_idx}')
                self.assertEqual(data_a['turn']['final_answer'], 'ReplyUpgWorktreeA', msg=f'rebuild-{rb_idx}')
                self.assertEqual(data_a['state'], 'nothing-durable', msg=f'rebuild-{rb_idx}')
                show_b = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repos['repo_b']), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_b.returncode, 1, msg=f'rebuild-{rb_idx}: {show_b.stdout}')

    def test_partial_move_with_unresolved_workspace_preserves_unresolved_turn_on_rebuild(self):
        t0 = datetime.datetime(2026, 6, 4, 21, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T21:00:00Z'
        t1_iso = '2026-06-04T21:00:10Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-partial-move-unresolved'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            outer = base / 'outer'
            (outer / 'docs').mkdir(parents=True)
            (outer / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.name', 'Test'], check=True)
            (outer / 'outer.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'add', 'outer.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(outer), 'commit', '-q', '-m', 'init outer'], check=True)

            sub = outer / 'sub'
            sub.mkdir()
            wt_2 = base / 'wt_2'
            subprocess.run(['git', '-C', str(outer), 'worktree', 'add', '-q', '-b', 'feat-two', str(wt_2)], check=True)

            _init_summaries_db(agy_home, [(cid, 'PartialMoveUnresolved', '', 0, json.dumps([sub.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)

            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SubMovedPrompt', 'timestamp': t0_ms, 'workspace': str(sub), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'UnresolvedPrompt', 'timestamp': t1_ms, 'workspace': str(wt_2), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nSubMovedPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplySubMoved'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nUnresolvedPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyUnresolved'},
            ])

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer)], env=env, check=True, capture_output=True)
            ops_moved = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'SubMovedPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            ops_unres = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'UnresolvedPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(ops_moved), 1)
            self.assertEqual(len(ops_unres), 1)
            op_moved = ops_moved[0]['reference']
            op_unresolved = ops_unres[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_unresolved, '--nothing', '--project', str(outer)], env=env, check=True, capture_output=True)

            Path(tpath).unlink()
            (sub / 'docs').mkdir(parents=True)
            (sub / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(sub), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(sub), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(sub), 'config', 'user.name', 'Test'], check=True)
            (sub / 'sub.py').write_text('z = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(sub), 'add', 'sub.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(sub), 'commit', '-q', '-m', 'init sub'], check=True)

            subprocess.run(['git', '-C', str(outer), 'worktree', 'remove', '--force', str(wt_2)], check=True)
            wt_2.mkdir()

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(sub), '--rebuild'], env=env, check=True, capture_output=True)

                show_moved_outer = subprocess.run([sys.executable, str(recall_cli), 'show', op_moved, '--project', str(outer), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_moved_outer.returncode, 1, msg=f'rebuild-{rb_idx}: {show_moved_outer.stdout}')
                search_moved_outer = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplySubMoved'], env=env, capture_output=True, text=True, check=True).stdout)
                self.assertEqual(search_moved_outer, [], msg=f'rebuild-{rb_idx}')

                show_moved_sub = subprocess.run([sys.executable, str(recall_cli), 'show', op_moved, '--project', str(sub), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_moved_sub.returncode, 0, msg=f'rebuild-{rb_idx}: {show_moved_sub.stderr}')
                moved_sub_data = json.loads(show_moved_sub.stdout)
                self.assertEqual(moved_sub_data['origin'], 'operator', msg=f'rebuild-{rb_idx}')
                self.assertEqual(moved_sub_data['text'], 'SubMovedPrompt', msg=f'rebuild-{rb_idx}')

                show_unres_outer = subprocess.run([sys.executable, str(recall_cli), 'show', op_unresolved, '--project', str(outer), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_unres_outer.returncode, 0, msg=f'rebuild-{rb_idx}: {show_unres_outer.stderr}')
                unres_data = json.loads(show_unres_outer.stdout)
                self.assertEqual(unres_data['msg_id'], 'msg-2', msg=f'rebuild-{rb_idx}')
                self.assertEqual(unres_data['turn_id'], 'turn-1', msg=f'rebuild-{rb_idx}')
                self.assertEqual(unres_data['turn']['final_answer'], 'ReplyUnresolved', msg=f'rebuild-{rb_idx}')
                self.assertEqual(unres_data['state'], 'nothing-durable', msg=f'rebuild-{rb_idx}')

                show_unres_sub = subprocess.run([sys.executable, str(recall_cli), 'show', op_unresolved, '--project', str(sub), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_unres_sub.returncode, 1, msg=f'rebuild-{rb_idx}: {show_unres_sub.stdout}')

    def test_folding_nested_repo_into_parent_moves_turn_to_parent_on_rebuild(self):
        t0 = datetime.datetime(2026, 6, 4, 22, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T22:00:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-fold-nested-parent'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            outer = base / 'outer'
            (outer / 'docs').mkdir(parents=True)
            (outer / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(outer), 'config', 'user.name', 'Test'], check=True)
            (outer / 'outer.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(outer), 'add', 'outer.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(outer), 'commit', '-q', '-m', 'init outer'], check=True)

            inner = outer / 'inner'
            (inner / 'docs').mkdir(parents=True)
            (inner / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(inner), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(inner), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(inner), 'config', 'user.name', 'Test'], check=True)
            (inner / 'inner.py').write_text('y = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(inner), 'add', 'inner.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(inner), 'commit', '-q', '-m', 'init inner'], check=True)

            _init_summaries_db(agy_home, [(cid, 'FoldIntoParent', '', 0, json.dumps([inner.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'FoldIntoParentPrompt', 'timestamp': t0_ms, 'workspace': str(inner), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nFoldIntoParentPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyFoldInner'},
            ])

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(inner)], env=env, check=True, capture_output=True)
            ops_inner = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(inner), '--operator', '--json', 'FoldIntoParentPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)
            self.assertEqual(len(ops_inner), 1)
            op_ref = ops_inner[0]['reference']
            self.assertEqual(subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(outer), '--json'], env=env, capture_output=True, text=True).returncode, 1)

            shutil.rmtree(inner / '.git')
            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(outer), '--rebuild'], env=env, check=True, capture_output=True)
                show_outer = subprocess.run(
                    [sys.executable, str(recall_cli), 'show', op_ref, '--project', str(outer), '--json'],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(show_outer.returncode, 0, msg=f'rebuild-{rb_idx}: {show_outer.stderr}')
                data = json.loads(show_outer.stdout)
                self.assertEqual(data['text'], 'FoldIntoParentPrompt', msg=f'rebuild-{rb_idx}')
                self.assertEqual(data['turn']['final_answer'], 'ReplyFoldInner', msg=f'rebuild-{rb_idx}')

    def test_catalog_upgrade_from_pre_is_worktree_preserves_inside_checkout_worktree_turn(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:00:00Z'
        t1_iso = '2026-06-04T23:00:10Z'
        t2_iso = '2026-06-04T23:00:30Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        t2_ms = t0_ms + 30000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'

        def _make_repo(path):
            (path / 'docs').mkdir(parents=True)
            (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
            (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

        # (a) Pre-is_worktree catalog + worktree inside repo_a replaced by a standalone git repo.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo_a = base / 'repo_a'
            _make_repo(repo_a)
            wt_inside = repo_a / 'wt_inside'
            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'add', '-q', '-b', 'feat-inside-standalone', str(wt_inside)], check=True)
            cid = 'cid-inside-standalone'
            _init_summaries_db(agy_home, [(cid, 'InsideStandalone', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'StartInsideA', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'InsideWtPrompt', 'timestamp': t1_ms, 'workspace': str(wt_inside), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nStartInsideA\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyBaseA'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nInsideWtPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyInsideStandalone'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a)], env=env, check=True, capture_output=True)
            op_ref = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo_a), '--operator', '--json', 'InsideWtPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', str(repo_a)], env=env, check=True, capture_output=True)

            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                old_rows = cat_conn.execute('SELECT session_id, workspace_path, project_root FROM known_workspaces').fetchall()
                cat_conn.execute('DROP TABLE known_workspaces')
                cat_conn.execute('CREATE TABLE known_workspaces(session_id TEXT NOT NULL, workspace_path TEXT NOT NULL, project_root TEXT NOT NULL, PRIMARY KEY(session_id, workspace_path))')
                cat_conn.executemany('INSERT INTO known_workspaces(session_id, workspace_path, project_root) VALUES(?,?,?)', old_rows)
                cat_conn.commit()
            finally:
                cat_conn.close()

            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'remove', '--force', str(wt_inside)], check=True)
            _make_repo(wt_inside)

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_inside), '--rebuild'], env=env, check=True, capture_output=True)
                show_a = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_a), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_a.returncode, 0, msg=f'standalone-rebuild-{rb_idx}: {show_a.stderr}')
                data_a = json.loads(show_a.stdout)
                self.assertEqual(data_a['turn']['final_answer'], 'ReplyInsideStandalone', msg=f'standalone-rebuild-{rb_idx}')
                self.assertEqual(data_a['state'], 'nothing-durable', msg=f'standalone-rebuild-{rb_idx}')
                self.assertEqual(subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(wt_inside), '--json'], env=env, capture_output=True, text=True).returncode, 1)

        # (b) Pre-is_worktree catalog + worktree inside repo_a replaced by repo_b's linked worktree.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo_a = base / 'repo_a'
            repo_b = base / 'repo_b'
            _make_repo(repo_a)
            _make_repo(repo_b)
            wt_inside_b = repo_a / 'wt_inside_b'
            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'add', '-q', '-b', 'feat-inside-linked', str(wt_inside_b)], check=True)
            cid = 'cid-inside-linked'
            _init_summaries_db(agy_home, [(cid, 'InsideLinked', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            hist_path = agy_home / 'history.jsonl'
            hist_path.write_text(
                json.dumps({'display': 'StartInsideLinkedA', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'InsideLinkedPrompt', 'timestamp': t1_ms, 'workspace': str(wt_inside_b), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nStartInsideLinkedA\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyBaseLinkedA'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nInsideLinkedPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyInsideLinked'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a)], env=env, check=True, capture_output=True)
            op_ref = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo_a), '--operator', '--json', 'InsideLinkedPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', str(repo_a)], env=env, check=True, capture_output=True)

            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                old_rows = cat_conn.execute('SELECT session_id, workspace_path, project_root FROM known_workspaces').fetchall()
                cat_conn.execute('DROP TABLE known_workspaces')
                cat_conn.execute('CREATE TABLE known_workspaces(session_id TEXT NOT NULL, workspace_path TEXT NOT NULL, project_root TEXT NOT NULL, PRIMARY KEY(session_id, workspace_path))')
                cat_conn.executemany('INSERT INTO known_workspaces(session_id, workspace_path, project_root) VALUES(?,?,?)', old_rows)
                cat_conn.commit()
            finally:
                cat_conn.close()

            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'remove', '--force', str(wt_inside_b)], check=True)
            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'add', '-q', '-b', 'feat-inside-b-reuse', str(wt_inside_b)], check=True)
            cid_reuse = 'cid-inside-reuse-b'
            _init_summaries_db(agy_home, [(cid_reuse, 'InsideReuseB', '', 0, json.dumps([wt_inside_b.as_uri()]))])
            with open(hist_path, 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': 'DisplayReuseInsideB', 'timestamp': t2_ms, 'workspace': str(wt_inside_b), 'conversationId': cid_reuse}) + '\n')
            _write_transcript(agy_home, cid_reuse, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t2_iso, 'content': '<USER_REQUEST>\nDisplayReuseInsideB\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t2_iso, 'content': 'ReplyReuseInsideB'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_b)], env=env, check=True, capture_output=True)

            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_b), '--rebuild'], env=env, check=True, capture_output=True)
                show_a = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_a), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_a.returncode, 0, msg=f'linked-rebuild-{rb_idx}: {show_a.stderr}')
                data_a = json.loads(show_a.stdout)
                self.assertEqual(data_a['turn']['final_answer'], 'ReplyInsideLinked', msg=f'linked-rebuild-{rb_idx}')
                self.assertEqual(data_a['state'], 'nothing-durable', msg=f'linked-rebuild-{rb_idx}')
                self.assertEqual(subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_b), '--json'], env=env, capture_output=True, text=True).returncode, 1)
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--json', 'ReplyReuseInsideB'], env=env, capture_output=True, text=True, check=True).stdout)), 1)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_a), '--json', 'ReplyReuseInsideB'], env=env, capture_output=True, text=True, check=True).stdout), [])

    def test_write_file_into_linked_worktree_touches_owning_repo(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 30, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:30:00Z'
        t1_iso = '2026-06-04T23:30:10Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-touch-linked-wt'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            wt_b = base / 'wt_b'
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'add', '-q', '-b', 'feat-b', str(wt_b)], check=True)
            main_edit = repos['repo_b'] / 'main_edit.py'
            wt_edit = wt_b / 'wt_edit.py'
            main_edit.write_text('m = 1\n', encoding='utf-8')
            wt_edit.write_text('w = 1\n', encoding='utf-8')

            _init_summaries_db(agy_home, [(cid, 'TouchLinkedWorktree', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'TouchMainPrompt', 'timestamp': t0_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'TouchWtPrompt', 'timestamp': t1_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nTouchMainPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyTouchMainB', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(main_edit), 'Content': 'm = 1\n'}}]},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nTouchWtPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyTouchWtB', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(wt_edit), 'Content': 'w = 1\n'}}]},
            ])

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_a'])], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            def _assert_touches(phase):
                for proj in (repos['repo_a'], repos['repo_b'], wt_b):
                    for term in ('ReplyTouchMainB', 'ReplyTouchWtB'):
                        hits = json.loads(subprocess.run(
                            [sys.executable, str(recall_cli), 'search', '--project', str(proj), '--json', term],
                            env=env, capture_output=True, text=True, check=True,
                        ).stdout)
                        self.assertEqual(len(hits), 1, msg=f'{phase}:{proj.name}:{term}')

            _assert_touches('fresh')
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
            _assert_touches('rebuild')

    def test_stale_unregistered_worktree_reused_as_new_repo_does_not_leak_touches_to_former_repo(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 40, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:40:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-stale-unregistered-wt'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_a = base / 'repo_a'
            repo_b = base / 'repo_b'
            _make_repo(repo_a)
            _make_repo(repo_b)
            wt_b = base / 'wt_b'
            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'add', '-q', '-b', 'feat-stale-b', str(wt_b)], check=True)
            shutil.rmtree(wt_b)
            _make_repo(wt_b)

            c_edit = wt_b / 'c_edit.py'
            c_edit.write_text('c = 1\n', encoding='utf-8')
            _init_summaries_db(agy_home, [(cid, 'StaleUnregWt', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'TouchRepoC', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nTouchRepoC\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyStaleWtC', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(c_edit), 'Content': 'c = 1\n'}}]},
            ])

            for proj in (repo_a, wt_b, repo_b):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj), '--rebuild'], env=env, check=True, capture_output=True)

            self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_a), '--json', 'ReplyStaleWtC'], env=env, capture_output=True, text=True, check=True).stdout)), 1)
            self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(wt_b), '--json', 'ReplyStaleWtC'], env=env, capture_output=True, text=True, check=True).stdout)), 1)
            self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--json', 'ReplyStaleWtC'], env=env, capture_output=True, text=True, check=True).stdout), [])

    def test_catalog_upgrade_while_removed_worktree_is_ordinary_dir_preserves_reconciled_turn(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 45, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:45:00Z'
        t1_iso = '2026-06-04T23:45:10Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-upg-ordinary-dir'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_a = base / 'repo_a'
            _make_repo(repo_a)
            wt_inside = repo_a / 'wt_inside'
            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'add', '-q', '-b', 'feat-ord', str(wt_inside)], check=True)
            _init_summaries_db(agy_home, [(cid, 'OrdDirUpg', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'OrdStartA', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'OrdWtPrompt', 'timestamp': t1_ms, 'workspace': str(wt_inside), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nOrdStartA\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyOrdStart'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nOrdWtPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyOrdWtInside'},
            ])
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a)], env=env, check=True, capture_output=True)
            op_ref = json.loads(subprocess.run(
                [sys.executable, str(recall_cli), 'search', '--project', str(repo_a), '--operator', '--json', 'OrdWtPrompt'],
                env=env, capture_output=True, text=True, check=True,
            ).stdout)[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', str(repo_a)], env=env, check=True, capture_output=True)

            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                old_rows = cat_conn.execute('SELECT session_id, workspace_path, project_root FROM known_workspaces').fetchall()
                cat_conn.execute('DROP TABLE known_workspaces')
                cat_conn.execute('CREATE TABLE known_workspaces(session_id TEXT NOT NULL, workspace_path TEXT NOT NULL, project_root TEXT NOT NULL, PRIMARY KEY(session_id, workspace_path))')
                cat_conn.executemany('INSERT INTO known_workspaces(session_id, workspace_path, project_root) VALUES(?,?,?)', old_rows)
                cat_conn.commit()
            finally:
                cat_conn.close()

            subprocess.run(['git', '-C', str(repo_a), 'worktree', 'remove', '--force', str(wt_inside)], check=True)
            wt_inside.mkdir()
            # Trigger catalog migration while wt_inside is an ordinary directory inside repo_a.
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a)], env=env, check=True, capture_output=True)

            _make_repo(wt_inside)
            for rb_idx in (1, 2):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a), '--rebuild'], env=env, check=True, capture_output=True)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_inside), '--rebuild'], env=env, check=True, capture_output=True)
                show_a = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_a), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_a.returncode, 0, msg=f'ord-rebuild-{rb_idx}: {show_a.stderr}')
                data_a = json.loads(show_a.stdout)
                self.assertEqual(data_a['turn']['final_answer'], 'ReplyOrdWtInside', msg=f'ord-rebuild-{rb_idx}')
                self.assertEqual(data_a['state'], 'nothing-durable', msg=f'ord-rebuild-{rb_idx}')
                self.assertEqual(subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(wt_inside), '--json'], env=env, capture_output=True, text=True).returncode, 1)

    def test_write_file_into_linked_worktree_with_trailing_space_and_newline_touches_owning_repo(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 50, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:50:00Z'
        t1_iso = '2026-06-04T23:50:10Z'
        t0_ms = int(t0.timestamp() * 1000)
        t1_ms = t0_ms + 10000
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-special-wt-paths'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            wt_space = base / 'wt_space '
            wt_nl = base / 'wt_nl\nline'
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'add', '-q', '-b', 'feat-space', str(wt_space)], check=True)
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'add', '-q', '-b', 'feat-nl', str(wt_nl)], check=True)
            space_edit = wt_space / 'space_edit.py'
            nl_edit = wt_nl / 'nl_edit.py'
            space_edit.write_text('s = 1\n', encoding='utf-8')
            nl_edit.write_text('n = 1\n', encoding='utf-8')

            _init_summaries_db(agy_home, [(cid, 'SpecialWtPaths', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SpaceWtPrompt', 'timestamp': t0_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'NlWtPrompt', 'timestamp': t1_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nSpaceWtPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplySpaceWt', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(space_edit), 'Content': 's = 1\n'}}]},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nNlWtPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyNlWt', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(nl_edit), 'Content': 'n = 1\n'}}]},
            ])

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)
            for term in ('ReplySpaceWt', 'ReplyNlWt'):
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', term], env=env, capture_output=True, text=True, check=True).stdout)), 1)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
            for term in ('ReplySpaceWt', 'ReplyNlWt'):
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', term], env=env, capture_output=True, text=True, check=True).stdout)), 1)

    def test_write_file_into_nested_repo_does_not_attribute_turn_to_parent_repo(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 55, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:55:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-nested-touch-exclusion'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_x = base / 'repo_x'
            outer = base / 'outer'
            nested = outer / 'nested'
            _make_repo(repo_x)
            _make_repo(outer)
            _make_repo(nested)

            nested_edit = nested / 'nested_edit.py'
            nested_edit.write_text('n = 1\n', encoding='utf-8')
            _init_summaries_db(agy_home, [(cid, 'TouchNestedOnly', '', 0, json.dumps([repo_x.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'TouchNestedPrompt', 'timestamp': t0_ms, 'workspace': str(repo_x), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nTouchNestedPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyOnlyNested', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(nested_edit), 'Content': 'n = 1\n'}}]},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                for proj in (repo_x, nested, outer):
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)] + flag, env=env, check=True, capture_output=True)
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_x), '--json', 'ReplyOnlyNested'], env=env, capture_output=True, text=True, check=True).stdout)), 1, msg=phase)
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(nested), '--json', 'ReplyOnlyNested'], env=env, capture_output=True, text=True, check=True).stdout)), 1, msg=phase)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplyOnlyNested'], env=env, capture_output=True, text=True, check=True).stdout), [], msg=phase)

    def test_agy_workspace_trailing_space_does_not_route_to_unrelated_repo(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 56, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:56:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-trailing-space-workspace'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_plain = base / 'worktree'
            repo_space = base / 'worktree '
            _make_repo(repo_plain)
            _make_repo(repo_space)

            _init_summaries_db(agy_home, [(cid, 'TrailingSpaceWs', '', 0, json.dumps([str(repo_space)]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'TrailingSpacePrompt', 'timestamp': t0_ms, 'workspace': str(repo_space), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nTrailingSpacePrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyTrailingSpaceOnly'},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                for proj in (repo_plain, repo_space):
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)] + flag, env=env, check=True, capture_output=True)
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_space), '--json', 'ReplyTrailingSpaceOnly'], env=env, capture_output=True, text=True, check=True).stdout)), 1, msg=phase)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_plain), '--json', 'ReplyTrailingSpaceOnly'], env=env, capture_output=True, text=True, check=True).stdout), [], msg=phase)

    def test_rebuild_preserves_reconciled_touched_worktree_turn_after_transcript_and_worktree_removed(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 57, 0, tzinfo=datetime.timezone.utc)
        t1 = datetime.datetime(2026, 6, 4, 23, 57, 5, tzinfo=datetime.timezone.utc)
        t0_iso, t1_iso = '2026-06-04T23:57:00Z', '2026-06-04T23:57:05Z'
        t0_ms, t1_ms = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-deleted-touched-wt-rebuild'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            wt_b = base / 'wt_b'
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'add', '-q', '-b', 'feat-b', str(wt_b)], check=True)
            (wt_b / 'sub').mkdir()
            edited = wt_b / 'sub' / 'edited.py'
            edited.write_text('b = 1\n', encoding='utf-8')

            _init_summaries_db(agy_home, [(cid, 'DeletedWtTouchRebuild', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'PromptInRepoA', 'timestamp': t0_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n'
                + json.dumps({'display': 'PromptTouchWtB', 'timestamp': t1_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nPromptInRepoA\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyRepoAOnly'},
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nPromptTouchWtB\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyTouchedWtB', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(edited), 'Content': 'b = 1\n'}}]},
            ])

            for proj in (repos['repo_a'], repos['repo_b']):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)], env=env, check=True, capture_output=True)
            self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyTouchedWtB'], env=env, capture_output=True, text=True, check=True).stdout)), 1)

            shutil.rmtree(agy_home / 'brain' / cid)
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'remove', '--force', str(wt_b)], check=True)
            self.assertFalse(wt_b.exists())

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b']), '--rebuild'], env=env, check=True, capture_output=True)
            self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--json', 'ReplyTouchedWtB'], env=env, capture_output=True, text=True, check=True).stdout)), 1)

    def test_separate_git_dir_main_and_linked_worktree_share_one_store(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 58, 0, tzinfo=datetime.timezone.utc)
        t1 = datetime.datetime(2026, 6, 4, 23, 58, 5, tzinfo=datetime.timezone.utc)
        t0_iso, t1_iso = '2026-06-04T23:58:00Z', '2026-06-04T23:58:05Z'
        t0_ms, t1_ms = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid_main = 'cid-sep-git-main'
        cid_wt = 'cid-sep-git-wt'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            sep_git = base / 'sep_git'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_git), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-sep', str(wt_sep)], check=True)

            self.assertEqual(paths.project_root(main_sep), str(sep_git.resolve()))
            self.assertEqual(paths.project_root(wt_sep), str(sep_git.resolve()))

            _init_summaries_db(agy_home, [
                (cid_main, 'SepMain', '', 0, json.dumps([main_sep.as_uri()])),
                (cid_wt, 'SepWt', '', 0, json.dumps([wt_sep.as_uri()])),
            ])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SepMainPrompt', 'timestamp': t0_ms, 'workspace': str(main_sep), 'conversationId': cid_main}) + '\n'
                + json.dumps({'display': 'SepWtPrompt', 'timestamp': t1_ms, 'workspace': str(wt_sep), 'conversationId': cid_wt}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid_main, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nSepMainPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplySepMain'},
            ])
            _write_transcript(agy_home, cid_wt, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nSepWtPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplySepWt'},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_sep)] + flag, env=env, check=True, capture_output=True)
                for query_proj in (main_sep, wt_sep):
                    for term in ('ReplySepMain', 'ReplySepWt'):
                        self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(query_proj), '--json', term], env=env, capture_output=True, text=True, check=True).stdout)), 1, msg=(phase, query_proj, term))

    def test_repo_with_carriage_return_in_name_receives_touched_turns(self):
        t0 = datetime.datetime(2026, 6, 4, 23, 59, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-04T23:59:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-cr-repo-touch'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_other = base / 'repo_other'
            repo_cr = base / 'repo\rcr'
            _make_repo(repo_other)
            _make_repo(repo_cr)

            cr_edit = repo_cr / 'cr_edit.py'
            cr_edit.write_text('cr = 1\n', encoding='utf-8')
            _init_summaries_db(agy_home, [(cid, 'CrRepoTouch', '', 0, json.dumps([repo_other.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'CrRepoPrompt', 'timestamp': t0_ms, 'workspace': str(repo_other), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nCrRepoPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyCrRepo', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(cr_edit), 'Content': 'cr = 1\n'}}]},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_cr)] + flag, env=env, check=True, capture_output=True)
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_cr), '--json', 'ReplyCrRepo'], env=env, capture_output=True, text=True, check=True).stdout)), 1, msg=phase)

    def test_separate_git_dir_named_dot_git_main_and_worktree_share_one_store(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 0, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-05T00:00:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-sep-dot-git-shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            meta = base / 'metadata'
            meta.mkdir()
            sep_dot_git = meta / '.git'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dot_git), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-sep-dot', str(wt_sep)], check=True)

            self.assertEqual(paths.project_root(main_sep), str(meta.resolve()))
            self.assertEqual(paths.project_root(wt_sep), str(meta.resolve()))

            _init_summaries_db(agy_home, [(cid, 'SepDotGitOp', '', 0, json.dumps([wt_sep.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'SepDotGitOpPrompt', 'timestamp': t0_ms, 'workspace': str(wt_sep), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nSepDotGitOpPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplySepDotGit'},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_sep)] + flag, env=env, check=True, capture_output=True)
                hits_main = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(main_sep), '--operator', '--json', 'SepDotGitOpPrompt'], env=env, capture_output=True, text=True, check=True).stdout)
                hits_wt = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(wt_sep), '--operator', '--json', 'SepDotGitOpPrompt'], env=env, capture_output=True, text=True, check=True).stdout)
                self.assertEqual(len(hits_main), 1, msg=phase)
                self.assertEqual(len(hits_wt), 1, msg=phase)
                self.assertEqual(hits_main[0]['reference'], hits_wt[0]['reference'], msg=phase)

    def test_hook_stop_creates_store_on_first_event_for_separate_git_dir_checkouts(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 1, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-05T00:01:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)

            # Case 1: profiled --separate-git-dir (both plain name and metadata/.git)
            for idx, dot_git_name in enumerate((False, True)):
                sub = base / f'case_{idx}'
                sub.mkdir()
                if dot_git_name:
                    meta = sub / 'metadata'
                    meta.mkdir()
                    sep_dir = meta / '.git'
                else:
                    sep_dir = sub / 'sep_git'
                main_sep = sub / 'main_sep'
                wt_sep = sub / 'wt_sep'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
                (main_sep / 'docs').mkdir(parents=True)
                (main_sep / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-hook', str(wt_sep)], check=True)

                for label, checkout in (('main', main_sep), ('wt', wt_sep)):
                    cid = f'cid-hook-sep-{idx}-{label}'
                    mem_home = sub / f'mem_{label}'
                    env = self._cli_env(home, kit_home, mem_home)
                    _init_summaries_db(agy_home, [(cid, f'HookSep_{idx}_{label}', '', 0, json.dumps([checkout.as_uri()]))])
                    with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                        hf.write(json.dumps({'display': f'HookPrompt_{idx}_{label}', 'timestamp': t0_ms, 'workspace': str(checkout), 'conversationId': cid}) + '\n')
                    tpath = _write_transcript(agy_home, cid, [
                        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': f'<USER_REQUEST>\nHookPrompt_{idx}_{label}\n</USER_REQUEST>'},
                        {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': f'HookReply_{idx}_{label}'},
                    ])
                    db_path = paths.project_db_path(paths.project_root(checkout), env=env, ensure=False)
                    self.assertFalse(db_path.exists())
                    payload = json.dumps({'conversationId': cid, 'workspacePaths': [checkout.as_uri()], 'transcriptPath': str(tpath)})
                    subprocess.run([sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'], input=payload, env=env, text=True, check=True, capture_output=True)
                    self.assertTrue(db_path.exists(), msg=(dot_git_name, label))

            # Case 2: unprofiled --separate-git-dir checkout must NOT create a store on first hook
            unprof_sep = base / 'unprof_sep_git'
            unprof_main = base / 'unprof_main'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(unprof_sep), str(unprof_main)], check=True)
            subprocess.run(['git', '-C', str(unprof_main), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(unprof_main), 'config', 'user.name', 'Test'], check=True)
            (unprof_main / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(unprof_main), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(unprof_main), 'commit', '-q', '-m', 'init'], check=True)
            cid_u = 'cid-hook-unprofiled-sep'
            mem_u = base / 'mem_unprofiled'
            env_u = self._cli_env(home, kit_home, mem_u)
            tpath_u = _write_transcript(agy_home, cid_u, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nUnprofSepPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'UnprofSepReply'},
            ])
            db_u = paths.project_db_path(paths.project_root(unprof_main), env=env_u, ensure=False)
            payload_u = json.dumps({'conversationId': cid_u, 'workspacePaths': [unprof_main.as_uri()], 'transcriptPath': str(tpath_u)})
            subprocess.run([sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'], input=payload_u, env=env_u, text=True, check=True, capture_output=True)
            self.assertFalse(db_u.exists())

    def test_rebuild_preserves_reconciled_nested_worktree_turn_and_respects_reuse(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 2, 0, tzinfo=datetime.timezone.utc)
        t1 = datetime.datetime(2026, 6, 5, 0, 2, 10, tzinfo=datetime.timezone.utc)
        t0_iso, t1_iso = '2026-06-05T00:02:00Z', '2026-06-05T00:02:10Z'
        t0_ms, t1_ms = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-nested-wt-in-outer'
        cid_reused = 'cid-nested-wt-reused-c'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_a = base / 'repo_a'
            repo_b = base / 'repo_b'
            outer = base / 'outer'
            _make_repo(repo_a)
            _make_repo(repo_b)
            _make_repo(outer)

            wt_b = outer / 'wt_b'
            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'add', '-q', '-b', 'feat-nested-b', str(wt_b)], check=True)
            (wt_b / 'sub').mkdir()
            edited = wt_b / 'sub' / 'edited.py'
            edited.write_text('b = 1\n', encoding='utf-8')

            _init_summaries_db(agy_home, [(cid, 'NestedWtTouch', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'NestedWtTouchPrompt', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nNestedWtTouchPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyNestedWtB', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(edited), 'Content': 'b = 1\n'}}]},
            ])

            for proj in (repo_a, repo_b, outer):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)], env=env, check=True, capture_output=True)
            ops_b = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--operator', '--json', 'NestedWtTouchPrompt'], env=env, capture_output=True, text=True, check=True).stdout)
            self.assertEqual(len(ops_b), 1)
            op_ref = ops_b[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', str(repo_b)], env=env, check=True, capture_output=True)

            shutil.rmtree(agy_home / 'brain' / cid)
            for proj in (repo_b, outer):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj), '--rebuild'], env=env, check=True, capture_output=True)
            show_1 = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_b), '--json'], env=env, capture_output=True, text=True, check=True)
            data_1 = json.loads(show_1.stdout)
            self.assertEqual(data_1['turn']['final_answer'], 'ReplyNestedWtB')
            self.assertEqual(data_1['state'], 'nothing-durable')

            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'remove', '--force', str(wt_b)], check=True)
            self.assertFalse(wt_b.exists())
            for proj in (repo_b, outer):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj), '--rebuild'], env=env, check=True, capture_output=True)
            show_2 = subprocess.run([sys.executable, str(recall_cli), 'show', op_ref, '--project', str(repo_b), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_2.returncode, 0, msg=show_2.stderr)
            data_2 = json.loads(show_2.stdout)
            self.assertEqual(data_2['reference'], op_ref)
            self.assertEqual(data_2['turn']['final_answer'], 'ReplyNestedWtB')
            self.assertEqual(data_2['state'], 'nothing-durable')
            self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(outer), '--json', 'ReplyNestedWtB'], env=env, capture_output=True, text=True, check=True).stdout), [])

            # Reuse outer/wt_b as standalone live repo C: new turn must attribute to repo C, not repo B
            _make_repo(wt_b)
            reused = wt_b / 'reused.py'
            reused.write_text('c = 1\n', encoding='utf-8')
            _init_summaries_db(agy_home, [(cid_reused, 'ReusedRepoC', '', 0, json.dumps([repo_a.as_uri()]))])
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': 'ReusedRepoCPrompt', 'timestamp': t1_ms, 'workspace': str(repo_a), 'conversationId': cid_reused}) + '\n')
            _write_transcript(agy_home, cid_reused, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nReusedRepoCPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyReusedAsRepoC', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(reused), 'Content': 'c = 1\n'}}]},
            ])
            for proj in (wt_b, repo_b):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj), '--rebuild'], env=env, check=True, capture_output=True)
            self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(wt_b), '--json', 'ReplyReusedAsRepoC'], env=env, capture_output=True, text=True, check=True).stdout)), 1)
            self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--json', 'ReplyReusedAsRepoC'], env=env, capture_output=True, text=True, check=True).stdout), [])

    def test_upgrade_from_legacy_separate_git_dir_store_preserves_reconciled_record_from_both_checkouts(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for idx, dot_git_name in enumerate((False, True)):
                sub = base / f'upg_{idx}'
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_sess = home / '.claude' / 'projects' / f'-legacy-sep-{idx}' / f'legacy-sess-{idx}.jsonl'
                claude_sess.parent.mkdir(parents=True)
                mem_home = sub / 'mem-store'

                if dot_git_name:
                    meta = sub / 'metadata'
                    meta.mkdir()
                    sep_dir = meta / '.git'
                else:
                    sep_dir = sub / 'git-data'
                main_sep = sub / 'main_sep'
                wt_sep = sub / 'wt_sep'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
                (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', f'feat-{idx}', str(wt_sep)], check=True)

                main_resolved = str(main_sep.resolve())
                claude_sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'op-{idx}', 'sessionId': f'legacy-sess-{idx}',
                        'timestamp': '2026-06-05T00:05:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'LegacySepOperatorPrompt_{idx}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'asst-{idx}', 'sessionId': f'legacy-sess-{idx}',
                        'timestamp': '2026-06-05T00:05:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'LegacySepAnswer_{idx}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)

                # Simulate base 6beae76 creating a store keyed by main_sep and reconciling the Claude record
                seed_script = (
                    'import sys\n'
                    f'sys.path.insert(0, {str(shared_dir)!r})\n'
                    'from memory import importer, paths\n'
                    f'legacy_root = {main_resolved!r}\n'
                    'paths.project_root = lambda start=None, env=None: legacy_root\n'
                    'paths.canonical_project_root = lambda root, env=None: str(root)\n'
                    'paths.project_root_info = lambda start=None, env=None: (legacy_root, False)\n'
                    'paths.project_worktree_info = lambda start=None, env=None: (legacy_root, False, legacy_root)\n'
                    'paths.project_alias_roots = lambda *a, **kw: []\n'
                    'importer.import_project(legacy_root)\n'
                )
                subprocess.run([sys.executable, '-c', seed_script], env=env, check=True, capture_output=True)
                ops = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--project', main_resolved, '--operator', '--json', f'LegacySepOperatorPrompt_{idx}'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(ops), 1)
                op_ref = ops[0]['reference']
                subprocess.run(
                    [sys.executable, str(recall_cli), 'reconcile', op_ref, '--nothing', '--project', main_resolved],
                    env=env, check=True, capture_output=True,
                )
                claude_sess.unlink()

                for phase in ('pre-rebuild', 'rebuild-main', 'rebuild-wt'):
                    if phase == 'rebuild-main':
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_sep), '--rebuild'], env=env, check=True, capture_output=True)
                    elif phase == 'rebuild-wt':
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_sep), '--rebuild'], env=env, check=True, capture_output=True)
                    for label, checkout in (('main', main_sep), ('wt', wt_sep)):
                        show = subprocess.run(
                            [sys.executable, str(recall_cli), 'show', op_ref, '--project', str(checkout), '--json'],
                            env=env, capture_output=True, text=True,
                        )
                        self.assertEqual(show.returncode, 0, msg=(dot_git_name, phase, label, show.stderr))
                        data = json.loads(show.stdout)
                        self.assertEqual(data['reference'], op_ref, msg=(dot_git_name, phase, label))
                        self.assertEqual(data['turn']['final_answer'], f'LegacySepAnswer_{idx}', msg=(dot_git_name, phase, label))
                        self.assertEqual(data['state'], 'nothing-durable', msg=(dot_git_name, phase, label))
                    self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1, msg=(dot_git_name, phase))

    def test_hook_stop_from_linked_worktree_creates_store_when_profile_only_on_main_branch(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 6, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-05T00:06:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)

            for idx, (dot_git_name, use_core_wt) in enumerate(((False, False), (True, True))):
                sub = base / f'main_profile_{idx}'
                sub.mkdir()
                if dot_git_name:
                    meta = sub / 'metadata'
                    meta.mkdir()
                    sep_dir = meta / '.git'
                else:
                    sep_dir = sub / 'git-data'
                main_sep = sub / 'main_sep'
                wt_sep = sub / 'wt_sep'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
                if use_core_wt:
                    subprocess.run(['git', '--git-dir', str(sep_dir), 'config', 'core.worktree', str(main_sep.resolve())], check=True)
                (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init-without-profile'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', f'feat-wt-{idx}', str(wt_sep)], check=True)

                # Commit docs/.doc-profile ONLY on main after creating wt_sep
                (main_sep / 'docs').mkdir(parents=True)
                (main_sep / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'add-profile-on-main'], check=True)
                self.assertFalse((wt_sep / 'docs' / '.doc-profile').exists())

                cid = f'cid-hook-wt-main-prof-{idx}'
                mem_home = sub / 'mem_wt'
                env = self._cli_env(home, kit_home, mem_home)
                _init_summaries_db(agy_home, [(cid, f'HookMainProf_{idx}', '', 0, json.dumps([wt_sep.as_uri()]))])
                with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                    hf.write(json.dumps({'display': f'HookMainProfPrompt_{idx}', 'timestamp': t0_ms, 'workspace': str(wt_sep), 'conversationId': cid}) + '\n')
                tpath = _write_transcript(agy_home, cid, [
                    {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': f'<USER_REQUEST>\nHookMainProfPrompt_{idx}\n</USER_REQUEST>'},
                    {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': f'HookMainProfReply_{idx}'},
                ])
                db_path = paths.project_db_path(paths.project_root(wt_sep), env=env, ensure=False)
                self.assertFalse(db_path.exists())
                payload = json.dumps({'conversationId': cid, 'workspacePaths': [wt_sep.as_uri()], 'transcriptPath': str(tpath)})
                subprocess.run([sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'], input=payload, env=env, text=True, check=True, capture_output=True)
                self.assertTrue(db_path.exists(), msg=(dot_git_name, 'linked wt hook must create store'))

            # Ordinary main/.git repo with zero tracked files on disk while docs/.doc-profile remains in main's index must stay gated
            ord_main = base / 'ord_empty_disk_main'
            ord_wt = base / 'ord_empty_disk_wt'
            (ord_main / 'docs').mkdir(parents=True)
            (ord_main / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(ord_main), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(ord_main), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(ord_main), 'config', 'user.name', 'Test'], check=True)
            subprocess.run(['git', '-C', str(ord_main), 'add', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(ord_main), 'commit', '-q', '-m', 'init-only-profile'], check=True)
            subprocess.run(['git', '-C', str(ord_main), 'worktree', 'add', '-q', '-b', 'feat-ord-empty', str(ord_wt)], check=True)
            shutil.rmtree(ord_main / 'docs')
            shutil.rmtree(ord_wt / 'docs')
            self.assertFalse((ord_main / 'docs' / '.doc-profile').exists())
            self.assertFalse((ord_wt / 'docs' / '.doc-profile').exists())

            cid_ord = 'cid-ord-empty-disk-index-only'
            mem_ord = base / 'mem_ord_empty'
            env_ord = self._cli_env(home, kit_home, mem_ord)
            _init_summaries_db(agy_home, [(cid_ord, 'OrdEmptyDisk', '', 0, json.dumps([ord_wt.as_uri()]))])
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': 'OrdEmptyPrompt', 'timestamp': t0_ms, 'workspace': str(ord_wt), 'conversationId': cid_ord}) + '\n')
            tpath_ord = _write_transcript(agy_home, cid_ord, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nOrdEmptyPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'OrdEmptyReply'},
            ])
            db_ord = paths.project_db_path(paths.project_root(ord_wt), env=env_ord, ensure=False)
            payload_ord = json.dumps({'conversationId': cid_ord, 'workspacePaths': [ord_wt.as_uri()], 'transcriptPath': str(tpath_ord)})
            subprocess.run([sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'], input=payload_ord, env=env_ord, text=True, check=True, capture_output=True)
            self.assertFalse(db_ord.exists())

    def test_new_turn_after_nested_worktree_removal_attributes_to_enclosing_repo(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 7, 0, tzinfo=datetime.timezone.utc)
        t1 = datetime.datetime(2026, 6, 5, 0, 7, 10, tzinfo=datetime.timezone.utc)
        t0_iso, t1_iso = '2026-06-05T00:07:00Z', '2026-06-05T00:07:10Z'
        t0_ms, t1_ms = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-new-turn-after-nested-wt-removed'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_a = base / 'repo_a'
            repo_b = base / 'repo_b'
            outer = base / 'outer'
            _make_repo(repo_a)
            _make_repo(repo_b)
            _make_repo(outer)

            wt_b = outer / 'wt_b'
            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'add', '-q', '-b', 'feat-nested-new', str(wt_b)], check=True)
            edited = wt_b / 'existing.py'
            edited.write_text('b = 1\n', encoding='utf-8')

            _init_summaries_db(agy_home, [(cid, 'NewTurnAfterNestedRm', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            hist_line_0 = json.dumps({'display': 'BeforeNestedRmPrompt', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
            (agy_home / 'history.jsonl').write_text(hist_line_0, encoding='utf-8')
            step_0_1 = [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nBeforeNestedRmPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyBeforeNestedRm', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(edited), 'Content': 'b = 1\n'}}]},
            ]
            _write_transcript(agy_home, cid, step_0_1)

            for proj in (repo_a, repo_b, outer):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)], env=env, check=True, capture_output=True)
            ops_b0 = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--operator', '--json', 'BeforeNestedRmPrompt'], env=env, capture_output=True, text=True, check=True).stdout)
            self.assertEqual(len(ops_b0), 1)
            ref_b0 = ops_b0[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_b0, '--nothing', '--project', str(repo_b)], env=env, check=True, capture_output=True)

            # Remove outer/wt_b, then append a NEW turn in the SAME session touching now-absent outer/wt_b/planned.py
            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'remove', '--force', str(wt_b)], check=True)
            self.assertFalse(wt_b.exists())
            planned = wt_b / 'planned.py'
            hist_line_1 = json.dumps({'display': 'PlannedAfterNestedRmPrompt', 'timestamp': t1_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
            (agy_home / 'history.jsonl').write_text(hist_line_0 + hist_line_1, encoding='utf-8')
            _write_transcript(agy_home, cid, step_0_1 + [
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nPlannedAfterNestedRmPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyPlannedAfterNestedRm', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(planned), 'Content': 'o = 1\n'}}]},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                for proj in (outer, repo_b):
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)] + flag, env=env, check=True, capture_output=True)
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'PlannedAfterNestedRmPrompt'], env=env, capture_output=True, text=True, check=True).stdout)), 1, msg=phase)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'BeforeNestedRmPrompt'], env=env, capture_output=True, text=True, check=True).stdout), [], msg=phase)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--operator', '--json', 'PlannedAfterNestedRmPrompt'], env=env, capture_output=True, text=True, check=True).stdout), [], msg=phase)
                show_b0 = json.loads(subprocess.run([sys.executable, str(recall_cli), 'show', ref_b0, '--project', str(repo_b), '--json'], env=env, capture_output=True, text=True, check=True).stdout)
                self.assertEqual(show_b0['turn']['final_answer'], 'ReplyBeforeNestedRm', msg=phase)
                self.assertEqual(show_b0['state'], 'nothing-durable', msg=phase)

    def test_upgrade_from_dual_legacy_separate_git_dir_stores_preserves_both_records(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for idx, dot_git_name in enumerate((False, True)):
                sub = base / f'dual_{idx}'
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-dual-sep-{idx}'
                claude_dir.mkdir(parents=True)
                sess_main = claude_dir / f'sess-main-{idx}.jsonl'
                sess_wt = claude_dir / f'sess-wt-{idx}.jsonl'
                mem_home = sub / 'mem-store'

                if dot_git_name:
                    meta = sub / 'metadata'
                    meta.mkdir()
                    sep_dir = meta / '.git'
                else:
                    sep_dir = sub / 'git-data'
                main_sep = sub / 'main_sep'
                wt_sep = sub / 'wt_sep'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
                (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', f'feat-dual-{idx}', str(wt_sep)], check=True)

                main_resolved = str(main_sep.resolve())
                wt_resolved = str(wt_sep.resolve())
                legacy_wt_root = str(meta.resolve()) if dot_git_name else wt_resolved

                sess_main.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'mop-{idx}', 'sessionId': f'dual-main-{idx}',
                        'timestamp': '2026-06-05T00:08:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'DualMainPrompt_{idx}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'masst-{idx}', 'sessionId': f'dual-main-{idx}',
                        'timestamp': '2026-06-05T00:08:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'DualMainAnswer_{idx}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                sess_wt.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'wop-{idx}', 'sessionId': f'dual-wt-{idx}',
                        'timestamp': '2026-06-05T00:08:10Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'DualWtPrompt_{idx}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'wasst-{idx}', 'sessionId': f'dual-wt-{idx}',
                        'timestamp': '2026-06-05T00:08:15Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'DualWtAnswer_{idx}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)

                # Simulate base 6beae76 creating TWO separate legacy stores (main_sep and wt_sep/metadata)
                seed_dual = (
                    'import sys, json\n'
                    f'sys.path.insert(0, {str(shared_dir)!r})\n'
                    'from memory import importer, paths, store\n'
                    f'main_r = {main_resolved!r}\n'
                    f'wt_r = {wt_resolved!r}\n'
                    f'wt_db_r = {legacy_wt_root!r}\n'
                    'def _legacy_info(start=None):\n'
                    '    s = str(start or "")\n'
                    '    if wt_r in s:\n'
                    '        return (wt_db_r, False, wt_r)\n'
                    '    return (main_r, False, main_r)\n'
                    'paths.project_root = lambda start=None, env=None: _legacy_info(start)[0]\n'
                    'paths.canonical_project_root = lambda root, env=None: str(root)\n'
                    'paths.project_root_info = lambda start=None, env=None: (_legacy_info(start)[0], False)\n'
                    'paths.project_worktree_info = lambda start=None, env=None: _legacy_info(start)\n'
                    'paths.project_alias_roots = lambda *a, **kw: []\n'
                    'importer.import_project(main_r)\n'
                    'importer.import_project(wt_db_r)\n'
                    'out = {}\n'
                    'for label, r, q in [("main", main_r, f"DualMainPrompt_{' + str(idx) + '}"), ("wt", wt_db_r, f"DualWtPrompt_{' + str(idx) + '}")]:\n'
                    '    c = store.open_project_db(r)\n'
                    '    row = c.execute("SELECT reference FROM messages WHERE text=?", (q,)).fetchone()\n'
                    '    out[label] = row[0]\n'
                    '    c.execute("UPDATE messages SET state=\'nothing-durable\' WHERE reference=?", (row[0],))\n'
                    '    c.commit()\n'
                    '    c.close()\n'
                    'print(json.dumps(out))\n'
                )
                refs = json.loads(subprocess.run([sys.executable, '-c', seed_dual], env=env, check=True, capture_output=True, text=True).stdout)
                self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 2)
                sess_main.unlink()
                sess_wt.unlink()

                expected = [
                    ('main', refs['main'], f'DualMainAnswer_{idx}'),
                    ('wt', refs['wt'], f'DualWtAnswer_{idx}'),
                ]
                for phase in ('pre-rebuild', 'rebuild-main', 'rebuild-wt'):
                    if phase == 'rebuild-main':
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_sep), '--rebuild'], env=env, check=True, capture_output=True)
                    elif phase == 'rebuild-wt':
                        subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_sep), '--rebuild'], env=env, check=True, capture_output=True)
                    for checkout_name, checkout in (('main', main_sep), ('wt', wt_sep)):
                        for rec_name, ref, ans in expected:
                            show = subprocess.run(
                                [sys.executable, str(recall_cli), 'show', ref, '--project', str(checkout), '--json'],
                                env=env, capture_output=True, text=True,
                            )
                            self.assertEqual(show.returncode, 0, msg=(dot_git_name, phase, checkout_name, rec_name, show.stderr))
                            data = json.loads(show.stdout)
                            self.assertEqual(data['reference'], ref, msg=(dot_git_name, phase, checkout_name, rec_name))
                            self.assertEqual(data['turn']['final_answer'], ans, msg=(dot_git_name, phase, checkout_name, rec_name))
                            self.assertEqual(data['state'], 'nothing-durable', msg=(dot_git_name, phase, checkout_name, rec_name))
                    if phase != 'pre-rebuild':
                        self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1, msg=(dot_git_name, phase))

    def test_new_turn_after_standalone_worktree_removal_does_not_attribute_to_former_repo(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 9, 0, tzinfo=datetime.timezone.utc)
        t1 = datetime.datetime(2026, 6, 5, 0, 9, 10, tzinfo=datetime.timezone.utc)
        t0_iso, t1_iso = '2026-06-05T00:09:00Z', '2026-06-05T00:09:10Z'
        t0_ms, t1_ms = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-standalone-wt-removed-new-turn'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            repos = {}
            for name in ('repo_a', 'repo_b'):
                repo = base / name
                (repo / 'docs').mkdir(parents=True)
                (repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
                repos[name] = repo

            wt_b = base / 'standalone_wt_b'
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'add', '-q', '-b', 'feat-std-b', str(wt_b)], check=True)
            edited = wt_b / 'existing.py'
            edited.write_text('b = 1\n', encoding='utf-8')

            _init_summaries_db(agy_home, [(cid, 'StandaloneWtRmNew', '', 0, json.dumps([repos['repo_a'].as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            hist_line_0 = json.dumps({'display': 'BeforeStandaloneRmPrompt', 'timestamp': t0_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n'
            (agy_home / 'history.jsonl').write_text(hist_line_0, encoding='utf-8')
            step_0_1 = [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nBeforeStandaloneRmPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyBeforeStandaloneRm', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(edited), 'Content': 'b = 1\n'}}]},
            ]
            _write_transcript(agy_home, cid, step_0_1)

            for proj in (repos['repo_a'], repos['repo_b']):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)], env=env, check=True, capture_output=True)
            ops_b0 = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'BeforeStandaloneRmPrompt'], env=env, capture_output=True, text=True, check=True).stdout)
            self.assertEqual(len(ops_b0), 1)
            ref_b0 = ops_b0[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_b0, '--nothing', '--project', str(repos['repo_b'])], env=env, check=True, capture_output=True)

            # Remove standalone wt_b, then add a NEW turn in the SAME session targeting now-absent wt_b/planned.py
            subprocess.run(['git', '-C', str(repos['repo_b']), 'worktree', 'remove', '--force', str(wt_b)], check=True)
            self.assertFalse(wt_b.exists())
            planned = wt_b / 'planned.py'
            hist_line_1 = json.dumps({'display': 'PlannedAfterStandaloneRmPrompt', 'timestamp': t1_ms, 'workspace': str(repos['repo_a']), 'conversationId': cid}) + '\n'
            (agy_home / 'history.jsonl').write_text(hist_line_0 + hist_line_1, encoding='utf-8')
            _write_transcript(agy_home, cid, step_0_1 + [
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nPlannedAfterStandaloneRmPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyPlannedAfterStandaloneRm', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(planned), 'Content': 'o = 1\n'}}]},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repos['repo_b'])] + flag, env=env, check=True, capture_output=True)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repos['repo_b']), '--operator', '--json', 'PlannedAfterStandaloneRmPrompt'], env=env, capture_output=True, text=True, check=True).stdout), [], msg=phase)
                show_b0 = json.loads(subprocess.run([sys.executable, str(recall_cli), 'show', ref_b0, '--project', str(repos['repo_b']), '--json'], env=env, capture_output=True, text=True, check=True).stdout)
                self.assertEqual(show_b0['turn']['final_answer'], 'ReplyBeforeStandaloneRm', msg=phase)
                self.assertEqual(show_b0['state'], 'nothing-durable', msg=phase)

    def test_global_search_consolidates_dual_legacy_stores_without_duplicates_or_wt_keying(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for idx, dot_git_name in enumerate((False, True)):
                sub = base / f'gsearch_{idx}'
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-gsearch-{idx}'
                claude_dir.mkdir(parents=True)
                sess_main = claude_dir / f'gs-main-{idx}.jsonl'
                sess_wt = claude_dir / f'gs-wt-{idx}.jsonl'
                mem_home = sub / 'mem-store'

                if dot_git_name:
                    meta = sub / 'metadata'
                    meta.mkdir()
                    sep_dir = meta / '.git'
                else:
                    sep_dir = sub / 'git-data'
                # Name linked worktree aa_wt_sep so it sorts alphabetically before main_sep/metadata
                main_sep = sub / 'main_sep'
                wt_sep = sub / 'aa_wt_sep'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
                (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', f'feat-gs-{idx}', str(wt_sep)], check=True)

                main_resolved = str(main_sep.resolve())
                wt_resolved = str(wt_sep.resolve())
                legacy_wt_root = str(meta.resolve()) if dot_git_name else wt_resolved

                sess_main.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'gmop-{idx}', 'sessionId': f'gs-main-{idx}',
                        'timestamp': '2026-06-05T00:10:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'AliasMarker_{idx} MainOpPrompt'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'gmasst-{idx}', 'sessionId': f'gs-main-{idx}',
                        'timestamp': '2026-06-05T00:10:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'GsMainAnswer_{idx}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                sess_wt.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'gwop-{idx}', 'sessionId': f'gs-wt-{idx}',
                        'timestamp': '2026-06-05T00:10:10Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'AliasMarker_{idx} WtOpPrompt'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'gwasst-{idx}', 'sessionId': f'gs-wt-{idx}',
                        'timestamp': '2026-06-05T00:10:15Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'GsWtAnswer_{idx}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                seed_dual = (
                    'import sys, json\n'
                    f'sys.path.insert(0, {str(shared_dir)!r})\n'
                    'from memory import importer, paths, store\n'
                    f'main_r = {main_resolved!r}\n'
                    f'wt_r = {wt_resolved!r}\n'
                    f'wt_db_r = {legacy_wt_root!r}\n'
                    'def _legacy_info(start=None):\n'
                    '    s = str(start or "")\n'
                    '    if wt_r in s:\n'
                    '        return (wt_db_r, False, wt_r)\n'
                    '    return (main_r, False, main_r)\n'
                    'paths.project_root = lambda start=None, env=None: _legacy_info(start)[0]\n'
                    'paths.canonical_project_root = lambda root, env=None: str(root)\n'
                    'paths.project_root_info = lambda start=None, env=None: (_legacy_info(start)[0], False)\n'
                    'paths.project_worktree_info = lambda start=None, env=None: _legacy_info(start)\n'
                    'paths.project_alias_roots = lambda *a, **kw: []\n'
                    'importer.import_project(main_r)\n'
                    'importer.import_project(wt_db_r)\n'
                    'out = {}\n'
                    f'for label, r, q in [("main", main_r, "AliasMarker_{idx} MainOpPrompt"), ("wt", wt_db_r, "AliasMarker_{idx} WtOpPrompt")]:\n'
                    '    c = store.open_project_db(r)\n'
                    '    row = c.execute("SELECT reference FROM messages WHERE text=?", (q,)).fetchone()\n'
                    '    out[label] = row[0]\n'
                    '    c.execute("UPDATE messages SET state=\'nothing-durable\' WHERE reference=?", (row[0],))\n'
                    '    c.commit()\n'
                    '    c.close()\n'
                    'print(json.dumps(out))\n'
                )
                refs = json.loads(subprocess.run([sys.executable, '-c', seed_dual], env=env, check=True, capture_output=True, text=True).stdout)
                self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 2)
                sess_main.unlink()
                sess_wt.unlink()

                # First command after upgrade: global search --all-projects
                hits = json.loads(subprocess.run(
                    [sys.executable, str(recall_cli), 'search', '--all-projects', '--operator', '--json', f'AliasMarker_{idx}'],
                    env=env, capture_output=True, text=True, check=True,
                ).stdout)
                self.assertEqual(len(hits), 2, msg=(dot_git_name, hits))
                self.assertEqual({h['reference'] for h in hits}, {refs['main'], refs['wt']}, msg=dot_git_name)
                self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1, msg=dot_git_name)

                cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
                try:
                    proj_roots = [r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()]
                finally:
                    cat_conn.close()
                self.assertEqual(len(proj_roots), 1, msg=dot_git_name)
                self.assertNotEqual(proj_roots[0], wt_resolved, msg=(dot_git_name, proj_roots))

                for checkout in (main_sep, wt_sep):
                    for ref, ans in ((refs['main'], f'GsMainAnswer_{idx}'), (refs['wt'], f'GsWtAnswer_{idx}')):
                        show = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(checkout), '--json'], env=env, capture_output=True, text=True)
                        self.assertEqual(show.returncode, 0, msg=(dot_git_name, checkout, show.stderr))
                        data = json.loads(show.stdout)
                        self.assertEqual(data['turn']['final_answer'], ans)
                        self.assertEqual(data['state'], 'nothing-durable')

    def test_upgrade_from_pre_known_worktree_turns_after_nested_wt_removed_hides_historical_turn_from_outer(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 11, 0, tzinfo=datetime.timezone.utc)
        t1 = datetime.datetime(2026, 6, 5, 0, 11, 10, tzinfo=datetime.timezone.utc)
        t0_iso, t1_iso = '2026-06-05T00:11:00Z', '2026-06-05T00:11:10Z'
        t0_ms, t1_ms = int(t0.timestamp() * 1000), int(t1.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-pre-kwt-turns-nested-wt'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            def _make_repo(path):
                (path / 'docs').mkdir(parents=True)
                (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'init', '-q'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(path), 'config', 'user.name', 'Test'], check=True)
                (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(path), 'add', 'app.py', 'docs/.doc-profile'], check=True)
                subprocess.run(['git', '-C', str(path), 'commit', '-q', '-m', 'init'], check=True)

            repo_a = base / 'repo_a'
            repo_b = base / 'repo_b'
            outer = base / 'outer'
            _make_repo(repo_a)
            _make_repo(repo_b)
            _make_repo(outer)

            wt_b = outer / 'wt_b'
            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'add', '-q', '-b', 'feat-pre-kwt', str(wt_b)], check=True)
            edited = wt_b / 'existing.py'
            edited.write_text('b = 1\n', encoding='utf-8')

            _init_summaries_db(agy_home, [(cid, 'PreKwtTurnsNested', '', 0, json.dumps([repo_a.as_uri()]))])
            env = self._cli_env(home, kit_home, mem_home)
            hist_line_0 = json.dumps({'display': 'PreKwtHistoricalPrompt', 'timestamp': t0_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
            (agy_home / 'history.jsonl').write_text(hist_line_0, encoding='utf-8')
            step_0_1 = [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nPreKwtHistoricalPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'ReplyPreKwtHistorical', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(edited), 'Content': 'b = 1\n'}}]},
            ]
            _write_transcript(agy_home, cid, step_0_1)

            for proj in (repo_a, repo_b):
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)], env=env, check=True, capture_output=True)
            ops_b0 = json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--operator', '--json', 'PreKwtHistoricalPrompt'], env=env, capture_output=True, text=True, check=True).stdout)
            self.assertEqual(len(ops_b0), 1)
            ref_b0 = ops_b0[0]['reference']
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_b0, '--nothing', '--project', str(repo_b)], env=env, check=True, capture_output=True)

            # Simulate legacy catalog from before known_worktree_turns existed
            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                cat_conn.execute('DROP TABLE IF EXISTS known_worktree_turns')
                cat_conn.commit()
            finally:
                cat_conn.close()

            subprocess.run(['git', '-C', str(repo_b), 'worktree', 'remove', '--force', str(wt_b)], check=True)
            self.assertFalse(wt_b.exists())
            planned = wt_b / 'planned_new.py'
            hist_line_1 = json.dumps({'display': 'PreKwtNewTurnPrompt', 'timestamp': t1_ms, 'workspace': str(repo_a), 'conversationId': cid}) + '\n'
            (agy_home / 'history.jsonl').write_text(hist_line_0 + hist_line_1, encoding='utf-8')
            _write_transcript(agy_home, cid, step_0_1 + [
                {'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nPreKwtNewTurnPrompt\n</USER_REQUEST>'},
                {'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'ReplyPreKwtNewTurn', 'tool_calls': [{'name': 'write_file', 'args': {'Path': str(planned), 'Content': 'o = 1\n'}}]},
            ])

            for phase in ('fresh', 'rebuild'):
                flag = ['--rebuild'] if phase == 'rebuild' else []
                for proj in (outer, repo_b):
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(proj)] + flag, env=env, check=True, capture_output=True)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'PreKwtHistoricalPrompt'], env=env, capture_output=True, text=True, check=True).stdout), [], msg=phase)
                self.assertEqual(len(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(outer), '--operator', '--json', 'PreKwtNewTurnPrompt'], env=env, capture_output=True, text=True, check=True).stdout)), 1, msg=phase)
                self.assertEqual(json.loads(subprocess.run([sys.executable, str(recall_cli), 'search', '--project', str(repo_b), '--operator', '--json', 'PreKwtNewTurnPrompt'], env=env, capture_output=True, text=True, check=True).stdout), [], msg=phase)
                show_b0 = json.loads(subprocess.run([sys.executable, str(recall_cli), 'show', ref_b0, '--project', str(repo_b), '--json'], env=env, capture_output=True, text=True, check=True).stdout)
                self.assertEqual(show_b0['turn']['final_answer'], 'ReplyPreKwtHistorical', msg=phase)
                self.assertEqual(show_b0['state'], 'nothing-durable', msg=phase)

    def test_upgrade_consolidates_unpruned_removed_separate_git_dir_worktree_store(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-removed-wt-sep'
            claude_dir.mkdir(parents=True)
            sess_main = claude_dir / 'rm-wt-main.jsonl'
            sess_wt = claude_dir / 'rm-wt-wt.jsonl'
            mem_home = base / 'mem-store'

            sep_dir = base / 'git-data'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-rm-wt', str(wt_sep)], check=True)

            main_resolved = str(main_sep.resolve())
            wt_resolved = str(wt_sep.resolve())
            sess_main.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'rmm-1', 'sessionId': 'rm-wt-main',
                    'timestamp': '2026-06-05T00:12:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'RemovedWtSepMainPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'rmm-2', 'sessionId': 'rm-wt-main',
                    'timestamp': '2026-06-05T00:12:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'RemovedWtSepMainAns'}]},
                }) + '\n',
                encoding='utf-8',
            )
            sess_wt.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'rmw-1', 'sessionId': 'rm-wt-wt',
                    'timestamp': '2026-06-05T00:12:10Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'RemovedWtSepWtPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'rmw-2', 'sessionId': 'rm-wt-wt',
                    'timestamp': '2026-06-05T00:12:15Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'RemovedWtSepWtAns'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            seed_dual = (
                'import sys, json\n'
                f'sys.path.insert(0, {str(shared_dir)!r})\n'
                'from memory import importer, paths, store\n'
                f'main_r = {main_resolved!r}\n'
                f'wt_r = {wt_resolved!r}\n'
                'def _legacy_info(start=None):\n'
                '    s = str(start or "")\n'
                '    if wt_r in s:\n'
                '        return (wt_r, False, wt_r)\n'
                '    return (main_r, False, main_r)\n'
                'paths.project_root = lambda start=None, env=None: _legacy_info(start)[0]\n'
                'paths.canonical_project_root = lambda root, env=None: str(root)\n'
                'paths.project_root_info = lambda start=None, env=None: (_legacy_info(start)[0], False)\n'
                'paths.project_worktree_info = lambda start=None, env=None: _legacy_info(start)\n'
                'paths.project_alias_roots = lambda *a, **kw: []\n'
                'importer.import_project(main_r)\n'
                'importer.import_project(wt_r)\n'
                'out = {}\n'
                'for label, r, q in [("main", main_r, "RemovedWtSepMainPrompt"), ("wt", wt_r, "RemovedWtSepWtPrompt")]:\n'
                '    c = store.open_project_db(r)\n'
                '    row = c.execute("SELECT reference FROM messages WHERE text=?", (q,)).fetchone()\n'
                '    out[label] = row[0]\n'
                '    c.execute("UPDATE messages SET state=\'nothing-durable\' WHERE reference=?", (row[0],))\n'
                '    c.commit()\n'
                '    c.close()\n'
                'print(json.dumps(out))\n'
            )
            refs = json.loads(subprocess.run([sys.executable, '-c', seed_dual], env=env, check=True, capture_output=True, text=True).stdout)
            sess_main.unlink()
            sess_wt.unlink()
            # Remove unpruned worktree directory directly before upgrade commands
            shutil.rmtree(wt_sep)
            self.assertFalse(wt_sep.exists())

            for phase in ('pre-rebuild', 'rebuild'):
                if phase == 'rebuild':
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_sep), '--rebuild'], env=env, check=True, capture_output=True)
                for ref, ans in ((refs['main'], 'RemovedWtSepMainAns'), (refs['wt'], 'RemovedWtSepWtAns')):
                    show = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_sep), '--json'], env=env, capture_output=True, text=True)
                    self.assertEqual(show.returncode, 0, msg=(phase, show.stderr))
                    data = json.loads(show.stdout)
                    self.assertEqual(data['turn']['final_answer'], ans, msg=phase)
                    self.assertEqual(data['state'], 'nothing-durable', msg=phase)
            self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1)

    def test_hook_stop_from_ordinary_worktree_ignores_deleted_profile_in_head(self):
        t0 = datetime.datetime(2026, 6, 5, 0, 13, 0, tzinfo=datetime.timezone.utc)
        t0_iso = '2026-06-05T00:13:00Z'
        t0_ms = int(t0.timestamp() * 1000)
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        cid = 'cid-ordinary-wt-deleted-profile'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'

            main_repo = base / 'main_ord'
            (main_repo / 'docs').mkdir(parents=True)
            (main_repo / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_repo), 'init', '-q'], check=True)
            subprocess.run(['git', '-C', str(main_repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_repo), 'config', 'user.name', 'Test'], check=True)
            subprocess.run(['git', '-C', str(main_repo), 'add', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(main_repo), 'commit', '-q', '-m', 'init-with-profile'], check=True)

            wt_ord = base / 'wt_ord'
            subprocess.run(['git', '-C', str(main_repo), 'worktree', 'add', '-q', '-b', 'feat-ord', str(wt_ord)], check=True)

            # Remove docs/.doc-profile from both working trees and main index without committing (HEAD still has it)
            subprocess.run(['git', '-C', str(main_repo), 'rm', '-q', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(wt_ord), 'rm', '-q', 'docs/.doc-profile'], check=True)
            self.assertFalse((main_repo / 'docs' / '.doc-profile').exists())
            self.assertFalse((wt_ord / 'docs' / '.doc-profile').exists())

            env = self._cli_env(home, kit_home, mem_home)
            _init_summaries_db(agy_home, [(cid, 'OrdDeletedProf', '', 0, json.dumps([wt_ord.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'OrdDeletedProfPrompt', 'timestamp': t0_ms, 'workspace': str(wt_ord), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nOrdDeletedProfPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'OrdDeletedProfReply'},
            ])
            db_path = paths.project_db_path(paths.project_root(wt_ord), env=env, ensure=False)
            payload = json.dumps({'conversationId': cid, 'workspacePaths': [wt_ord.as_uri()], 'transcriptPath': str(tpath)})
            subprocess.run([sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'], input=payload, env=env, text=True, check=True, capture_output=True)
            self.assertFalse(db_path.exists())

    def test_upgrade_sole_legacy_linked_worktree_store_migrates_before_prune_and_reuse(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for scenario in ('unpruned_then_prune', 'import_then_remove_and_reuse'):
                sub = base / scenario
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-sole-wt-{scenario}'
                claude_dir.mkdir(parents=True)
                sess = claude_dir / f'sole-{scenario}.jsonl'
                mem_home = sub / 'mem-store'

                sep_dir = sub / 'git-data'
                main_sep = sub / 'main_sep'
                wt_sep = sub / 'wt_sep'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
                (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', f'feat-{scenario}', str(wt_sep)], check=True)

                wt_resolved = str(wt_sep.resolve())
                sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'su-{scenario}', 'sessionId': f'sole-{scenario}',
                        'timestamp': '2026-06-05T00:14:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'SoleLegacyWtPrompt_{scenario}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'sa-{scenario}', 'sessionId': f'sole-{scenario}',
                        'timestamp': '2026-06-05T00:14:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'SoleLegacyWtAnswer_{scenario}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                seed_sole = (
                    'import sys, json\n'
                    f'sys.path.insert(0, {str(shared_dir)!r})\n'
                    'from memory import importer, paths, store\n'
                    f'wt_r = {wt_resolved!r}\n'
                    'paths.project_root = lambda start=None, env=None: wt_r\n'
                    'paths.canonical_project_root = lambda root, env=None: wt_r\n'
                    'paths.project_root_info = lambda start=None, env=None: (wt_r, False)\n'
                    'paths.project_worktree_info = lambda start=None, env=None: (wt_r, False, wt_r)\n'
                    'paths.project_alias_roots = lambda *a, **kw: []\n'
                    'importer.import_project(wt_r)\n'
                    'c = store.open_project_db(wt_r)\n'
                    f'ref = c.execute("SELECT reference FROM messages WHERE text=?", ("SoleLegacyWtPrompt_{scenario}",)).fetchone()[0]\n'
                    'c.execute("UPDATE messages SET state=\'nothing-durable\' WHERE reference=?", (ref,))\n'
                    'c.commit()\n'
                    'c.close()\n'
                    'print(ref)\n'
                )
                ref = subprocess.run([sys.executable, '-c', seed_sole], env=env, check=True, capture_output=True, text=True).stdout.strip()
                self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1)
                sess.unlink()

                if scenario == 'unpruned_then_prune':
                    shutil.rmtree(wt_sep)
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_sep)], env=env, check=True, capture_output=True)
                    subprocess.run(['git', '-C', str(main_sep), 'worktree', 'prune', '--expire=now'], check=True)
                else:
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_sep)], env=env, check=True, capture_output=True)
                    subprocess.run(['git', '-C', str(main_sep), 'worktree', 'remove', '--force', str(wt_sep)], check=True)
                    wt_sep.mkdir()
                    subprocess.run(['git', '-C', str(wt_sep), 'init', '-q'], check=True)
                    reuse_show = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(wt_sep), '--json'], env=env, capture_output=True, text=True)
                    self.assertEqual(reuse_show.returncode, 1, msg=reuse_show.stdout)

                self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1)
                cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
                try:
                    roots_left = [r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()]
                finally:
                    cat_conn.close()
                self.assertEqual(roots_left, [str(sep_dir.resolve())], msg=scenario)
                show_main = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_sep), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_main.returncode, 0, msg=(scenario, show_main.stderr))
                data = json.loads(show_main.stdout)
                self.assertEqual(data['reference'], ref)
                self.assertEqual(data['turn']['final_answer'], f'SoleLegacyWtAnswer_{scenario}')
                self.assertEqual(data['state'], 'nothing-durable')

    def test_show_first_after_upgrade_migrates_sole_legacy_wt_and_isolates_reused_path(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def _seed_legacy(sub, tag, unlink_sess=True):
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-{tag}'
                claude_dir.mkdir(parents=True)
                sess = claude_dir / f'{tag}.jsonl'
                mem_home = sub / 'mem-store'
                sep_dir = sub / 'git-data'
                main_sep = sub / 'main_sep'
                wt_sep = sub / 'wt_sep'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
                (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', f'feat-{tag}', str(wt_sep)], check=True)
                wt_resolved = str(wt_sep.resolve())
                sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-{tag}', 'sessionId': tag,
                        'timestamp': '2026-06-05T00:15:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'LegacyReusedPrompt_{tag}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-{tag}', 'sessionId': tag,
                        'timestamp': '2026-06-05T00:15:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'LegacyReusedAnswer_{tag}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                seed_code = (
                    'import sys\n'
                    f'sys.path.insert(0, {str(shared_dir)!r})\n'
                    'from memory import importer, paths, store\n'
                    f'wt_r = {wt_resolved!r}\n'
                    'paths.project_root = lambda start=None, env=None: wt_r\n'
                    'paths.canonical_project_root = lambda root, env=None: wt_r\n'
                    'paths.project_root_info = lambda start=None, env=None: (wt_r, False)\n'
                    'paths.project_worktree_info = lambda start=None, env=None: (wt_r, False, wt_r)\n'
                    'paths.project_alias_roots = lambda *a, **kw: []\n'
                    'importer.import_project(wt_r)\n'
                    'c = store.open_project_db(wt_r)\n'
                    f'ref = c.execute("SELECT reference FROM messages WHERE text=?", ("LegacyReusedPrompt_{tag}",)).fetchone()[0]\n'
                    f'c.execute("UPDATE messages SET state=\'reconciled\', reconciled_to=\'docs/{tag}.md\' WHERE reference=?", (ref,))\n'
                    'c.commit()\n'
                    'c.close()\n'
                    'cat = store.open_catalog_db()\n'
                    'cat.execute("UPDATE projects SET common_dir=NULL WHERE root=?", (wt_r,))\n'
                    'cat.commit()\n'
                    'cat.close()\n'
                    'print(ref)\n'
                )
                ref = subprocess.run([sys.executable, '-c', seed_code], env=env, check=True, capture_output=True, text=True).stdout.strip()
                if unlink_sess:
                    sess.unlink()
                return env, mem_home, sep_dir, main_sep, wt_sep, ref

            # Part A: `recall show` as the very first post-upgrade command migrates the sole legacy store.
            sub_a = base / 'show_first'
            sub_a.mkdir()
            env_a, mem_a, sep_a, main_a, wt_a, ref_a = _seed_legacy(sub_a, 'show_first', unlink_sess=True)
            first_show = subprocess.run([sys.executable, str(recall_cli), 'show', ref_a, '--project', str(main_a), '--json'], env=env_a, capture_output=True, text=True)
            self.assertEqual(first_show.returncode, 0, msg=first_show.stderr)
            first_data = json.loads(first_show.stdout)
            self.assertEqual(first_data['state'], 'reconciled')
            self.assertEqual(first_data['reconciled_to'], 'docs/show_first.md')

            subprocess.run(['git', '-C', str(main_a), 'worktree', 'remove', '--force', str(wt_a)], check=True)
            wt_a.mkdir()
            time.sleep(0.02)
            subprocess.run(['git', '-C', str(wt_a), 'init', '-q'], check=True)

            main_after = subprocess.run([sys.executable, str(recall_cli), 'show', ref_a, '--project', str(main_a), '--json'], env=env_a, capture_output=True, text=True)
            self.assertEqual(main_after.returncode, 0, msg=main_after.stderr)
            self.assertEqual(json.loads(main_after.stdout)['state'], 'reconciled')
            wt_after = subprocess.run([sys.executable, str(recall_cli), 'show', ref_a, '--project', str(wt_a), '--json'], env=env_a, capture_output=True, text=True)
            self.assertEqual(wt_after.returncode, 1, msg=wt_after.stdout)

            # Part B: removing the worktree BEFORE upgrade and later reusing the path stays isolated.
            sub_b = base / 'remove_before_upgrade'
            sub_b.mkdir()
            env_b, mem_b, _sep_b, main_b, wt_b, ref_b = _seed_legacy(sub_b, 'remove_before', unlink_sess=False)
            subprocess.run(['git', '-C', str(main_b), 'worktree', 'remove', '--force', str(wt_b)], check=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_b)], env=env_b, check=True, capture_output=True)
            wt_b.mkdir()
            time.sleep(0.02)
            subprocess.run(['git', '-C', str(wt_b), 'init', '-q'], check=True)

            new_wt_show = subprocess.run([sys.executable, str(recall_cli), 'show', ref_b, '--project', str(wt_b), '--json'], env=env_b, capture_output=True, text=True)
            self.assertEqual(new_wt_show.returncode, 1, msg=new_wt_show.stdout)
            all_proj_show = subprocess.run([sys.executable, str(recall_cli), 'show', ref_b, '--all-projects', '--json'], env=env_b, capture_output=True, text=True)
            self.assertEqual(all_proj_show.returncode, 0, msg=all_proj_show.stderr)
            self.assertEqual(json.loads(all_proj_show.stdout)['state'], 'reconciled')

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_b)], env=env_b, check=True, capture_output=True)
            new_wt_show_after_imp = subprocess.run([sys.executable, str(recall_cli), 'show', ref_b, '--project', str(wt_b), '--json'], env=env_b, capture_output=True, text=True)
            self.assertEqual(new_wt_show_after_imp.returncode, 1, msg=new_wt_show_after_imp.stdout)
            all_proj_after_imp = subprocess.run([sys.executable, str(recall_cli), 'show', ref_b, '--all-projects', '--json'], env=env_b, capture_output=True, text=True)
            self.assertEqual(all_proj_after_imp.returncode, 0, msg=all_proj_after_imp.stderr)
            self.assertEqual(json.loads(all_proj_after_imp.stdout)['reconciled_to'], 'docs/remove_before.md')

    def test_hook_stop_from_main_only_separate_git_dir_ignores_index_only_profile(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        t0_ms = int(datetime.datetime(2026, 6, 5, 0, 16, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        t0_iso = '2026-06-05T00:16:00Z'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)

            sep_dir = base / 'git-data'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'docs').mkdir()
            (main_sep / 'docs' / '.doc-profile').write_text('profile\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'docs/.doc-profile'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'add profile'], check=True)
            (main_sep / 'docs' / '.doc-profile').unlink()

            cid = 'main-sep-index-only'
            _init_summaries_db(agy_home, [(cid, 'MainSepIdxOnly', '', 0, json.dumps([main_sep.as_uri()]))])
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': 'MainSepIdxPrompt', 'timestamp': t0_ms, 'workspace': str(main_sep), 'conversationId': cid}) + '\n',
                encoding='utf-8',
            )
            tpath = _write_transcript(agy_home, cid, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t0_iso, 'content': '<USER_REQUEST>\nMainSepIdxPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t0_iso, 'content': 'MainSepIdxReply'},
            ])
            env = self._cli_env(home, kit_home, mem_home)
            payload_main = json.dumps({'conversationId': cid, 'workspacePaths': [main_sep.as_uri()], 'transcriptPath': str(tpath)})
            subprocess.run([sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'], input=payload_main, env=env, text=True, check=True, capture_output=True)
            self.assertEqual(list((mem_home / 'projects').glob('*.sqlite')) if (mem_home / 'projects').exists() else [], [])

            # Now add a linked worktree without docs/.doc-profile on disk: index fallback still works there.
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-idx', str(wt_sep)], check=True)
            if (wt_sep / 'docs' / '.doc-profile').exists():
                (wt_sep / 'docs' / '.doc-profile').unlink()
            cid_wt = 'wt-sep-index-only'
            _init_summaries_db(agy_home, [
                (cid_wt, 'WtSepIdxOnly', '', 0, json.dumps([wt_sep.as_uri()])),
            ])
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
                f.write(json.dumps({'display': 'WtSepIdxPrompt', 'timestamp': t0_ms + 1000, 'workspace': str(wt_sep), 'conversationId': cid_wt}) + '\n')
            t1_iso = '2026-06-05T00:16:01Z'
            tpath_wt = _write_transcript(agy_home, cid_wt, [
                {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'created_at': t1_iso, 'content': '<USER_REQUEST>\nWtSepIdxPrompt\n</USER_REQUEST>'},
                {'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'model': 'gemini-4-neon', 'input_tokens': 200, 'cache_read_tokens': 0, 'created_at': t1_iso, 'content': 'WtSepIdxReply'},
            ])
            payload_wt = json.dumps({'conversationId': cid_wt, 'workspacePaths': [wt_sep.as_uri()], 'transcriptPath': str(tpath_wt)})
            subprocess.run([sys.executable, str(recall_cli), 'hook', 'Stop', '--client', 'agy'], input=payload_wt, env=env, text=True, check=True, capture_output=True)
            db_path = paths.project_db_path(str(sep_dir.resolve()), env=env, ensure=False)
            self.assertTrue(db_path.exists())
            conn = sqlite3.connect(str(db_path))
            try:
                rows = [r[0] for r in conn.execute("SELECT text FROM messages WHERE origin='operator'").fetchall()]
            finally:
                conn.close()
            self.assertIn('WtSepIdxPrompt', rows)

    def test_reused_removed_worktree_as_unrelated_repo_linked_worktree_stays_isolated(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-reused-unrelated'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / 'reused-unrelated.jsonl'
            mem_home = base / 'mem-store'

            other_repo = base / 'other_repo'
            subprocess.run(['git', 'init', '-q', str(other_repo)], check=True)
            subprocess.run(['git', '-C', str(other_repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(other_repo), 'config', 'user.name', 'Test'], check=True)
            (other_repo / 'other.py').write_text('o = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(other_repo), 'add', 'other.py'], check=True)
            subprocess.run(['git', '-C', str(other_repo), 'commit', '-q', '-m', 'other-init'], check=True)

            sep_dir = base / 'git-data'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-orig', str(wt_sep)], check=True)

            wt_resolved = str(wt_sep.resolve())
            sess.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-xrepo', 'sessionId': 'reused-unrelated',
                    'timestamp': '2026-06-05T00:17:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'CrossRepoPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-xrepo', 'sessionId': 'reused-unrelated',
                    'timestamp': '2026-06-05T00:17:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'CrossRepoAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            seed_code = (
                'import sys\n'
                f'sys.path.insert(0, {str(shared_dir)!r})\n'
                'from memory import importer, paths, store\n'
                f'wt_r = {wt_resolved!r}\n'
                'paths.project_root = lambda start=None, env=None: wt_r\n'
                'paths.canonical_project_root = lambda root, env=None: wt_r\n'
                'paths.project_root_info = lambda start=None, env=None: (wt_r, False)\n'
                'paths.project_worktree_info = lambda start=None, env=None: (wt_r, False, wt_r)\n'
                'paths.project_alias_roots = lambda *a, **kw: []\n'
                'importer.import_project(wt_r)\n'
                'c = store.open_project_db(wt_r)\n'
                'ref = c.execute("SELECT reference FROM messages WHERE text=?", ("CrossRepoPrompt",)).fetchone()[0]\n'
                'c.execute("UPDATE messages SET state=\'reconciled\', reconciled_to=\'docs/xrepo.md\' WHERE reference=?", (ref,))\n'
                'c.commit()\n'
                'c.close()\n'
                'cat = store.open_catalog_db()\n'
                'cat.execute("UPDATE projects SET common_dir=NULL, common_dir_ino=NULL WHERE root=?", (wt_r,))\n'
                'cat.commit()\n'
                'cat.close()\n'
                'print(ref)\n'
            )
            ref = subprocess.run([sys.executable, '-c', seed_code], env=env, check=True, capture_output=True, text=True).stdout.strip()
            sess.unlink()

            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'remove', '--force', str(wt_sep)], check=True)
            time.sleep(0.02)
            subprocess.run(['git', '-C', str(other_repo), 'worktree', 'add', '-q', '-b', 'feat-other', str(wt_sep)], check=True)

            show_other = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(other_repo), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_other.returncode, 1, msg=show_other.stdout)
            show_wt = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(wt_sep), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_wt.returncode, 1, msg=show_wt.stdout)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(other_repo)], env=env, check=True, capture_output=True)
            show_other_after = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(other_repo), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_other_after.returncode, 1, msg=show_other_after.stdout)

            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                roots = {r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()}
            finally:
                cat_conn.close()
            self.assertIn(wt_resolved, roots)
            self.assertIn(str(other_repo.resolve()), roots)

            show_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--all-projects', '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_all.returncode, 0, msg=show_all.stderr)
            self.assertEqual(json.loads(show_all.stdout)['state'], 'reconciled')

    def test_editing_git_description_preserves_active_project_store(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for mode in ('current_meta', 'legacy_null_meta'):
                sub = base / mode
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-desc-{mode}'
                claude_dir.mkdir(parents=True)
                sess = claude_dir / f'desc-{mode}.jsonl'
                mem_home = sub / 'mem-store'

                repo = sub / 'repo'
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('d = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

                repo_resolved = str(repo.resolve())
                sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-desc-{mode}', 'sessionId': f'desc-{mode}',
                        'timestamp': '2026-06-05T00:18:00Z', 'cwd': repo_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'DescPrompt_{mode}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-desc-{mode}', 'sessionId': f'desc-{mode}',
                        'timestamp': '2026-06-05T00:18:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'DescAnswer_{mode}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo)], env=env, check=True, capture_output=True)
                db_path = paths.project_db_path(repo_resolved, env=env, ensure=False)
                conn = sqlite3.connect(str(db_path))
                try:
                    ref = conn.execute('SELECT reference FROM messages WHERE text=?', (f'DescPrompt_{mode}',)).fetchone()[0]
                finally:
                    conn.close()
                subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref, '--to', f'docs/{mode}.md', '--project', str(repo)], env=env, check=True, capture_output=True)
                sess.unlink()
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
                if mode == 'legacy_null_meta':
                    cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
                    try:
                        cat_conn.execute('UPDATE projects SET common_dir=NULL, common_dir_ino=NULL WHERE root=?', (repo_resolved,))
                        cat_conn.commit()
                    finally:
                        cat_conn.close()

                time.sleep(0.02)
                desc_path = repo / '.git' / 'description'
                desc_path.write_text('In-place edited repo description\n', encoding='utf-8')
                tmp_desc = repo / '.git' / 'description.tmp'
                tmp_desc.write_text('Atomically replaced repo description\n', encoding='utf-8')
                os.replace(tmp_desc, desc_path)

                show_1 = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(repo), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_1.returncode, 0, msg=(mode, show_1.stderr))
                self.assertEqual(json.loads(show_1.stdout)['state'], 'reconciled', msg=mode)

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
                show_2 = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(repo), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_2.returncode, 0, msg=(mode, show_2.stderr))
                data_2 = json.loads(show_2.stdout)
                self.assertEqual(data_2['state'], 'reconciled', msg=mode)
                self.assertEqual(data_2['reconciled_to'], f'docs/{mode}.md', msg=mode)

                cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
                try:
                    roots = [r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()]
                finally:
                    cat_conn.close()
                self.assertEqual(roots, [repo_resolved], msg=mode)

    def test_busy_wal_store_retirement_preserves_committed_reconciliation(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-busy-wal'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / 'busy-wal.jsonl'
            mem_home = base / 'mem-store'

            sep_dir = base / 'git-data'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'app.py').write_text('w = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-wal', str(wt_sep)], check=True)

            wt_resolved = str(wt_sep.resolve())
            sess.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-wal', 'sessionId': 'busy-wal',
                    'timestamp': '2026-06-05T00:19:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'BusyWalPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-wal', 'sessionId': 'busy-wal',
                    'timestamp': '2026-06-05T00:19:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'BusyWalAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            seed_code = (
                'import sys\n'
                f'sys.path.insert(0, {str(shared_dir)!r})\n'
                'from memory import importer, paths, store\n'
                f'wt_r = {wt_resolved!r}\n'
                'paths.project_root = lambda start=None, env=None: wt_r\n'
                'paths.canonical_project_root = lambda root, env=None: wt_r\n'
                'paths.project_root_info = lambda start=None, env=None: (wt_r, False)\n'
                'paths.project_worktree_info = lambda start=None, env=None: (wt_r, False, wt_r)\n'
                'paths.project_alias_roots = lambda *a, **kw: []\n'
                'importer.import_project(wt_r)\n'
                'c = store.open_project_db(wt_r)\n'
                'ref = c.execute("SELECT reference FROM messages WHERE text=?", ("BusyWalPrompt",)).fetchone()[0]\n'
                'c.execute("UPDATE messages SET state=\'imported\', reconciled_to=NULL WHERE reference=?", (ref,))\n'
                'c.commit()\n'
                'c.execute("PRAGMA wal_checkpoint(TRUNCATE)")\n'
                'c.close()\n'
                'cat = store.open_catalog_db()\n'
                'cat.execute("UPDATE projects SET common_dir=NULL, common_dir_ino=NULL WHERE root=?", (wt_r,))\n'
                'cat.commit()\n'
                'cat.close()\n'
                'print(ref)\n'
            )
            ref = subprocess.run([sys.executable, '-c', seed_code], env=env, check=True, capture_output=True, text=True).stdout.strip()
            sess.unlink()

            db_path = paths.project_db_path(wt_resolved, env=env, ensure=False)
            reader = sqlite3.connect(str(db_path), isolation_level=None)
            try:
                reader.execute('BEGIN')
                self.assertEqual(reader.execute('SELECT state FROM messages WHERE reference=?', (ref,)).fetchone()[0], 'imported')

                writer = sqlite3.connect(str(db_path))
                try:
                    writer.execute("UPDATE messages SET state='reconciled', reconciled_to='docs/wal.md' WHERE reference=?", (ref,))
                    writer.commit()
                finally:
                    writer.close()

                subprocess.run(['git', '-C', str(main_sep), 'worktree', 'remove', '--force', str(wt_sep)], check=True)
                wt_sep.mkdir()
                time.sleep(0.02)
                subprocess.run(['git', '-C', str(wt_sep), 'init', '-q'], check=True)

                busy_imp = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_sep)], env=env, capture_output=True, text=True)
                self.assertEqual(busy_imp.returncode, 1, msg=busy_imp.stdout)
                self.assertTrue(Path(str(db_path) + '-wal').exists())

                all_busy = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--all-projects', '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(all_busy.returncode, 0, msg=all_busy.stderr)
                busy_data = json.loads(all_busy.stdout)
                self.assertEqual(busy_data['state'], 'reconciled')
                self.assertEqual(busy_data['reconciled_to'], 'docs/wal.md')
            finally:
                reader.close()

            done_imp = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_sep)], env=env, capture_output=True, text=True)
            self.assertEqual(done_imp.returncode, 0, msg=done_imp.stderr)

            show_new_wt = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(wt_sep), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_new_wt.returncode, 1, msg=show_new_wt.stdout)

            all_done = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--all-projects', '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(all_done.returncode, 0, msg=all_done.stderr)
            done_data = json.loads(all_done.stdout)
            self.assertEqual(done_data['state'], 'reconciled')
            self.assertEqual(done_data['reconciled_to'], 'docs/wal.md')

    def test_moved_preexisting_unrelated_worktree_into_legacy_path_stays_isolated(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-moved-wt-isolated'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / 'moved-wt-isolated.jsonl'
            mem_home = base / 'mem-store'

            other_repo = base / 'other_repo'
            other_wt = base / 'other_wt'
            subprocess.run(['git', 'init', '-q', str(other_repo)], check=True)
            subprocess.run(['git', '-C', str(other_repo), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(other_repo), 'config', 'user.name', 'Test'], check=True)
            (other_repo / 'other.py').write_text('o = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(other_repo), 'add', 'other.py'], check=True)
            subprocess.run(['git', '-C', str(other_repo), 'commit', '-q', '-m', 'other-init'], check=True)
            subprocess.run(['git', '-C', str(other_repo), 'worktree', 'add', '-q', '-b', 'feat-other-pre', str(other_wt)], check=True)

            sep_dir = base / 'git-data'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'app.py').write_text('a = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-orig', str(wt_sep)], check=True)

            wt_resolved = str(wt_sep.resolve())
            sess.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-move-iso', 'sessionId': 'moved-wt-isolated',
                    'timestamp': '2026-06-05T00:20:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'MovedWtLegacyPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-move-iso', 'sessionId': 'moved-wt-isolated',
                    'timestamp': '2026-06-05T00:20:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'MovedWtLegacyAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            seed_code = (
                'import sys\n'
                f'sys.path.insert(0, {str(shared_dir)!r})\n'
                'from memory import importer, paths, store\n'
                f'wt_r = {wt_resolved!r}\n'
                'paths.project_root = lambda start=None, env=None: wt_r\n'
                'paths.canonical_project_root = lambda root, env=None: wt_r\n'
                'paths.project_root_info = lambda start=None, env=None: (wt_r, False)\n'
                'paths.project_worktree_info = lambda start=None, env=None: (wt_r, False, wt_r)\n'
                'paths.project_alias_roots = lambda *a, **kw: []\n'
                'importer.import_project(wt_r)\n'
                'c = store.open_project_db(wt_r)\n'
                'ref = c.execute("SELECT reference FROM messages WHERE text=?", ("MovedWtLegacyPrompt",)).fetchone()[0]\n'
                'c.execute("UPDATE messages SET state=\'reconciled\', reconciled_to=\'docs/moved.md\' WHERE reference=?", (ref,))\n'
                'c.commit()\n'
                'c.close()\n'
                'cat = store.open_catalog_db()\n'
                'cat.execute("UPDATE projects SET common_dir=NULL, common_dir_ino=NULL WHERE root=?", (wt_r,))\n'
                'cat.commit()\n'
                'cat.close()\n'
                'print(ref)\n'
            )
            ref = subprocess.run([sys.executable, '-c', seed_code], env=env, check=True, capture_output=True, text=True).stdout.strip()
            sess.unlink()

            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'remove', '--force', str(wt_sep)], check=True)
            time.sleep(0.02)
            subprocess.run(['git', '-C', str(other_repo), 'worktree', 'move', str(other_wt), str(wt_sep)], check=True)

            show_other = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(other_repo), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_other.returncode, 1, msg=show_other.stdout)
            show_wt = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(wt_sep), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_wt.returncode, 1, msg=show_wt.stdout)

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(other_repo)], env=env, check=True, capture_output=True)
            show_other_after = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(other_repo), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_other_after.returncode, 1, msg=show_other_after.stdout)

            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                roots = {r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()}
            finally:
                cat_conn.close()
            self.assertIn(wt_resolved, roots)
            self.assertIn(str(other_repo.resolve()), roots)

            show_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--all-projects', '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_all.returncode, 0, msg=show_all.stderr)
            all_data = json.loads(show_all.stdout)
            self.assertEqual(all_data['state'], 'reconciled')
            self.assertEqual(all_data['reconciled_to'], 'docs/moved.md')

    def test_reusing_separate_git_dir_path_with_absent_old_checkout_stays_isolated(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for key_mode in ('keyed_to_git_data', 'keyed_to_main_checkout'):
                sub = base / key_mode
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-reuse-sep-{key_mode}'
                claude_dir.mkdir(parents=True)
                sess = claude_dir / f'reuse-{key_mode}.jsonl'
                mem_home = sub / 'mem-store'

                sep_dir = sub / 'git-data'
                main_old = sub / 'main_old'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_old)], check=True)
                subprocess.run(['git', '-C', str(main_old), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_old), 'config', 'user.name', 'Test'], check=True)
                (main_old / 'app.py').write_text('r = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_old), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_old), 'commit', '-q', '-m', 'init'], check=True)

                main_old_resolved = str(main_old.resolve())
                sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-rsep-{key_mode}', 'sessionId': f'reuse-{key_mode}',
                        'timestamp': '2026-06-05T00:21:00Z', 'cwd': main_old_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'ReuseSepGitPrompt_{key_mode}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-rsep-{key_mode}', 'sessionId': f'reuse-{key_mode}',
                        'timestamp': '2026-06-05T00:21:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'ReuseSepGitAnswer_{key_mode}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                if key_mode == 'keyed_to_git_data':
                    subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_old)], env=env, check=True, capture_output=True)
                    db_path = paths.project_db_path(str(sep_dir.resolve()), env=env, ensure=False)
                    conn = sqlite3.connect(str(db_path))
                    try:
                        ref = conn.execute('SELECT reference FROM messages WHERE text=?', (f'ReuseSepGitPrompt_{key_mode}',)).fetchone()[0]
                    finally:
                        conn.close()
                    subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref, '--to', f'docs/{key_mode}.md', '--project', str(main_old)], env=env, check=True, capture_output=True)
                else:
                    seed_main = (
                        'import sys\n'
                        f'sys.path.insert(0, {str(shared_dir)!r})\n'
                        'from memory import importer, paths, store\n'
                        f'm_r = {main_old_resolved!r}\n'
                        'paths.project_root = lambda start=None, env=None: m_r\n'
                        'paths.canonical_project_root = lambda root, env=None: m_r\n'
                        'paths.project_root_info = lambda start=None, env=None: (m_r, False)\n'
                        'paths.project_worktree_info = lambda start=None, env=None: (m_r, False, m_r)\n'
                        'paths.project_alias_roots = lambda *a, **kw: []\n'
                        'importer.import_project(m_r)\n'
                        'c = store.open_project_db(m_r)\n'
                        f'ref = c.execute("SELECT reference FROM messages WHERE text=?", ("ReuseSepGitPrompt_{key_mode}",)).fetchone()[0]\n'
                        f'c.execute("UPDATE messages SET state=\'reconciled\', reconciled_to=\'docs/{key_mode}.md\' WHERE reference=?", (ref,))\n'
                        'c.commit()\n'
                        'c.close()\n'
                        'print(ref)\n'
                    )
                    ref = subprocess.run([sys.executable, '-c', seed_main], env=env, check=True, capture_output=True, text=True).stdout.strip()
                sess.unlink()

                shutil.rmtree(main_old)
                shutil.rmtree(sep_dir)
                main_new = sub / 'main_new'
                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_new)], check=True)

                show_before = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_new), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_before.returncode, 1, msg=(key_mode, show_before.stdout))

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_new)], env=env, check=True, capture_output=True)
                show_after = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_new), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_after.returncode, 1, msg=(key_mode, show_after.stdout))

                show_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--all-projects', '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_all.returncode, 0, msg=(key_mode, show_all.stderr))
                all_data = json.loads(show_all.stdout)
                self.assertEqual(all_data['state'], 'reconciled', msg=key_mode)
                self.assertEqual(all_data['reconciled_to'], f'docs/{key_mode}.md', msg=key_mode)

    def test_busy_catalog_during_store_retirement_is_recoverable_on_retry(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        shared_dir = Path(__file__).resolve().parents[1] / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-busy-cat'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / 'busy-cat.jsonl'
            mem_home = base / 'mem-store'

            sep_dir = base / 'git-data'
            main_sep = base / 'main_sep'
            wt_sep = base / 'wt_sep'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep_dir), str(main_sep)], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'config', 'user.name', 'Test'], check=True)
            (main_sep / 'app.py').write_text('c = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_sep), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'commit', '-q', '-m', 'init'], check=True)
            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'add', '-q', '-b', 'feat-cat', str(wt_sep)], check=True)

            wt_resolved = str(wt_sep.resolve())
            sess.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-bcat', 'sessionId': 'busy-cat',
                    'timestamp': '2026-06-05T00:22:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'BusyCatalogPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-bcat', 'sessionId': 'busy-cat',
                    'timestamp': '2026-06-05T00:22:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'BusyCatalogAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            seed_code = (
                'import sys\n'
                f'sys.path.insert(0, {str(shared_dir)!r})\n'
                'from memory import importer, paths, store\n'
                f'wt_r = {wt_resolved!r}\n'
                'paths.project_root = lambda start=None, env=None: wt_r\n'
                'paths.canonical_project_root = lambda root, env=None: wt_r\n'
                'paths.project_root_info = lambda start=None, env=None: (wt_r, False)\n'
                'paths.project_worktree_info = lambda start=None, env=None: (wt_r, False, wt_r)\n'
                'paths.project_alias_roots = lambda *a, **kw: []\n'
                'importer.import_project(wt_r)\n'
                'c = store.open_project_db(wt_r)\n'
                'ref = c.execute("SELECT reference FROM messages WHERE text=?", ("BusyCatalogPrompt",)).fetchone()[0]\n'
                'c.execute("UPDATE messages SET state=\'reconciled\', reconciled_to=\'docs/bcat.md\' WHERE reference=?", (ref,))\n'
                'c.commit()\n'
                'c.close()\n'
                'cat = store.open_catalog_db()\n'
                'cat.execute("UPDATE projects SET common_dir=NULL, common_dir_ino=NULL WHERE root=?", (wt_r,))\n'
                'cat.commit()\n'
                'cat.close()\n'
                'print(ref)\n'
            )
            ref = subprocess.run([sys.executable, '-c', seed_code], env=env, check=True, capture_output=True, text=True).stdout.strip()
            sess.unlink()

            subprocess.run(['git', '-C', str(main_sep), 'worktree', 'remove', '--force', str(wt_sep)], check=True)
            wt_sep.mkdir()
            time.sleep(0.02)
            subprocess.run(['git', '-C', str(wt_sep), 'init', '-q'], check=True)

            old_db_path = paths.project_db_path(wt_resolved, env=env, ensure=False)
            blocker = sqlite3.connect(str(mem_home / 'catalog.sqlite'), isolation_level=None)
            try:
                blocker.execute('BEGIN IMMEDIATE')
                blocker.execute("INSERT INTO findings(client, detail) VALUES('test', 'lock')")
                locked_imp = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_sep)], env=env, capture_output=True, text=True)
                self.assertEqual(locked_imp.returncode, 1, msg=locked_imp.stdout)
                self.assertTrue(old_db_path.exists())
            finally:
                blocker.execute('ROLLBACK')
                blocker.close()

            retry_imp = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt_sep)], env=env, capture_output=True, text=True)
            self.assertEqual(retry_imp.returncode, 0, msg=retry_imp.stderr)

            show_new = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(wt_sep), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_new.returncode, 1, msg=show_new.stdout)

            all_done = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--all-projects', '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(all_done.returncode, 0, msg=all_done.stderr)
            done_data = json.loads(all_done.stdout)
            self.assertEqual(done_data['state'], 'reconciled')
            self.assertEqual(done_data['reconciled_to'], 'docs/bcat.md')

    def test_moving_git_dir_with_separate_git_dir_preserves_project_store(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for mode in ('current_meta', 'legacy_null_meta'):
                sub = base / mode
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-mvgit-{mode}'
                claude_dir.mkdir(parents=True)
                sess = claude_dir / f'mvgit-{mode}.jsonl'
                mem_home = sub / 'mem-store'

                repo = sub / 'repo'
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
                (repo / 'app.py').write_text('m = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(repo), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)

                repo_resolved = str(repo.resolve())
                sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-mv-{mode}', 'sessionId': f'mvgit-{mode}',
                        'timestamp': '2026-06-05T00:23:00Z', 'cwd': repo_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'MoveGitDirPrompt_{mode}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-mv-{mode}', 'sessionId': f'mvgit-{mode}',
                        'timestamp': '2026-06-05T00:23:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'MoveGitDirAnswer_{mode}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo)], env=env, check=True, capture_output=True)
                db_path = paths.project_db_path(repo_resolved, env=env, ensure=False)
                conn = sqlite3.connect(str(db_path))
                try:
                    ref = conn.execute('SELECT reference FROM messages WHERE text=?', (f'MoveGitDirPrompt_{mode}',)).fetchone()[0]
                finally:
                    conn.close()
                subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref, '--to', f'docs/{mode}.md', '--project', str(repo)], env=env, check=True, capture_output=True)
                sess.unlink()
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
                if mode == 'legacy_null_meta':
                    cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
                    try:
                        cat_conn.execute('UPDATE projects SET common_dir=NULL, common_dir_ino=NULL WHERE root=?', (repo_resolved,))
                        cat_conn.commit()
                    finally:
                        cat_conn.close()

                moved_git = sub / 'moved_git'
                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(moved_git), str(repo)], check=True)

                show_1 = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(repo), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_1.returncode, 0, msg=(mode, show_1.stderr))
                self.assertEqual(json.loads(show_1.stdout)['state'], 'reconciled', msg=mode)

                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo), '--rebuild'], env=env, check=True, capture_output=True)
                show_2 = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(repo), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_2.returncode, 0, msg=(mode, show_2.stderr))
                data_2 = json.loads(show_2.stdout)
                self.assertEqual(data_2['state'], 'reconciled', msg=mode)
                self.assertEqual(data_2['reconciled_to'], f'docs/{mode}.md', msg=mode)

                cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
                try:
                    roots = [r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()]
                finally:
                    cat_conn.close()
                self.assertEqual(roots, [repo_resolved], msg=mode)
                self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1, msg=mode)

    def test_moving_already_separate_git_dir_preserves_store(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-sep-move-twice'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / 'sep-move-twice.jsonl'
            mem_home = base / 'mem-store'

            sep1 = base / 'sep1'
            sep2 = base / 'sep2'
            main_dir = base / 'main_dir'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep1), str(main_dir)], check=True)
            subprocess.run(['git', '-C', str(main_dir), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_dir), 'config', 'user.name', 'Test'], check=True)
            (main_dir / 'app.py').write_text('s = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_dir), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_dir), 'commit', '-q', '-m', 'init'], check=True)

            sep1_resolved = str(sep1.resolve())
            main_resolved = str(main_dir.resolve())
            old_ino = sep1.stat().st_ino
            sess.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-sepmv', 'sessionId': 'sep-move-twice',
                    'timestamp': '2026-06-05T00:24:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'SepMoveTwicePrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-sepmv', 'sessionId': 'sep-move-twice',
                    'timestamp': '2026-06-05T00:24:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'SepMoveTwiceAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_dir)], env=env, check=True, capture_output=True)
            db1 = paths.project_db_path(sep1_resolved, env=env, ensure=False)
            self.assertTrue(db1.exists())
            conn = sqlite3.connect(str(db1))
            try:
                ref = conn.execute('SELECT reference FROM messages WHERE text=?', ('SepMoveTwicePrompt',)).fetchone()[0]
            finally:
                conn.close()
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref, '--to', 'docs/sep_twice.md', '--project', str(main_dir)], env=env, check=True, capture_output=True)
            sess.unlink()

            time.sleep(0.02)
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep2), str(main_dir)], check=True)
            self.assertFalse(sep1.exists())
            self.assertEqual(sep2.stat().st_ino, old_ino)
            sep2_resolved = str(sep2.resolve())

            show_before = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_dir), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_before.returncode, 0, msg=show_before.stderr)
            self.assertEqual(json.loads(show_before.stdout)['state'], 'reconciled')

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_dir), '--rebuild'], env=env, check=True, capture_output=True)
            show_after = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_dir), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_after.returncode, 0, msg=show_after.stderr)
            after_data = json.loads(show_after.stdout)
            self.assertEqual(after_data['state'], 'reconciled')
            self.assertEqual(after_data['reconciled_to'], 'docs/sep_twice.md')

            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                roots = [r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()]
            finally:
                cat_conn.close()
            self.assertEqual(roots, [sep2_resolved])
            self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1)

    def test_concurrent_imports_do_not_retire_replacement_live_store(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        scripts_dir = recall_cli.parent
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-conc-retire'
            claude_dir.mkdir(parents=True)
            sess_a = claude_dir / 'conc-a.jsonl'
            sess_b = claude_dir / 'conc-b.jsonl'
            mem_home = base / 'mem-store'

            wt = base / 'wt'
            subprocess.run(['git', 'init', '-q', str(wt)], check=True)
            subprocess.run(['git', '-C', str(wt), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(wt), 'config', 'user.name', 'Test'], check=True)
            (wt / 'a.py').write_text('a = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(wt), 'add', 'a.py'], check=True)
            subprocess.run(['git', '-C', str(wt), 'commit', '-q', '-m', 'init-a'], check=True)

            wt_resolved = str(wt.resolve())
            sess_a.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-ca', 'sessionId': 'conc-a',
                    'timestamp': '2026-06-05T00:25:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'ConcurrentOldPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-ca', 'sessionId': 'conc-a',
                    'timestamp': '2026-06-05T00:25:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'ConcurrentOldAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt)], env=env, check=True, capture_output=True)
            db_path = paths.project_db_path(wt_resolved, env=env, ensure=False)
            conn = sqlite3.connect(str(db_path))
            try:
                ref_a = conn.execute('SELECT reference FROM messages WHERE text=?', ('ConcurrentOldPrompt',)).fetchone()[0]
            finally:
                conn.close()
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_a, '--to', 'docs/old.md', '--project', str(wt)], env=env, check=True, capture_output=True)
            sess_a.unlink()

            shutil.rmtree(wt)
            time.sleep(0.02)
            subprocess.run(['git', 'init', '-q', str(wt)], check=True)
            subprocess.run(['git', '-C', str(wt), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(wt), 'config', 'user.name', 'Test'], check=True)
            (wt / 'b.py').write_text('b = 2\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(wt), 'add', 'b.py'], check=True)
            subprocess.run(['git', '-C', str(wt), 'commit', '-q', '-m', 'init-b'], check=True)

            sess_b.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-cb', 'sessionId': 'conc-b',
                    'timestamp': '2026-06-05T00:26:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'ConcurrentNewPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-cb', 'sessionId': 'conc-b',
                    'timestamp': '2026-06-05T00:26:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'ConcurrentNewAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )

            paused_marker = base / 'paused.marker'
            release_marker = base / 'release.marker'
            p1_code = (
                'import contextlib, sys, time\n'
                'from pathlib import Path\n'
                f'sys.path.insert(0, {str(scripts_dir)!r})\n'
                'import session_recall\n'
                'session_recall._load_memory()\n'
                'from memory import store\n'
                'orig_lock = store._project_locks\n'
                '@contextlib.contextmanager\n'
                'def wrapped_lock(roots, env=None):\n'
                f'    Path({str(paused_marker)!r}).write_text("paused", encoding="utf-8")\n'
                f'    while not Path({str(release_marker)!r}).exists():\n'
                '        time.sleep(0.02)\n'
                '    with orig_lock(roots, env=env):\n'
                '        yield\n'
                'store._project_locks = wrapped_lock\n'
                f'session_recall.recall_main(["import", "--project", {str(wt)!r}])\n'
            )
            p1 = subprocess.Popen([sys.executable, '-c', p1_code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.time() + 10.0
                while not paused_marker.exists():
                    if p1.poll() is not None:
                        out, err = p1.communicate()
                        self.fail(f'p1 exited early rc={p1.returncode} out={out} err={err}')
                    if time.time() > deadline:
                        p1.kill()
                        self.fail('p1 did not reach retire lock pause point in time')
                    time.sleep(0.02)

                p2 = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt)], env=env, capture_output=True, text=True)
                self.assertEqual(p2.returncode, 0, msg=p2.stderr)
                conn_b = sqlite3.connect(str(db_path))
                try:
                    ref_b = conn_b.execute('SELECT reference FROM messages WHERE text=?', ('ConcurrentNewPrompt',)).fetchone()[0]
                finally:
                    conn_b.close()
                subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_b, '--to', 'docs/new.md', '--project', str(wt)], env=env, check=True, capture_output=True)
                sess_b.unlink()
            finally:
                release_marker.write_text('go', encoding='utf-8')
            p1_out, p1_err = p1.communicate(timeout=15)
            self.assertEqual(p1.returncode, 0, msg=(p1_out, p1_err))

            show_b = subprocess.run([sys.executable, str(recall_cli), 'show', ref_b, '--project', str(wt), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_b.returncode, 0, msg=(show_b.stdout, show_b.stderr))
            b_data = json.loads(show_b.stdout)
            self.assertEqual(b_data['state'], 'reconciled')
            self.assertEqual(b_data['reconciled_to'], 'docs/new.md')

            show_a_proj = subprocess.run([sys.executable, str(recall_cli), 'show', ref_a, '--project', str(wt), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_a_proj.returncode, 1, msg=show_a_proj.stdout)

            show_a_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref_a, '--all-projects', '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_a_all.returncode, 0, msg=show_a_all.stderr)
            self.assertEqual(json.loads(show_a_all.stdout)['reconciled_to'], 'docs/old.md')

    def test_interrupted_retirement_after_file_move_recovers_on_retry(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        scripts_dir = recall_cli.parent
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for mode in ('via_import', 'via_show_all_projects'):
                sub = base / mode
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-crash-{mode}'
                claude_dir.mkdir(parents=True)
                sess = claude_dir / f'crash-{mode}.jsonl'
                mem_home = sub / 'mem-store'

                wt = sub / 'wt'
                subprocess.run(['git', 'init', '-q', str(wt)], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.name', 'Test'], check=True)
                (wt / 'a.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(wt), 'add', 'a.py'], check=True)
                subprocess.run(['git', '-C', str(wt), 'commit', '-q', '-m', 'init-a'], check=True)

                wt_resolved = str(wt.resolve())
                sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-cr-{mode}', 'sessionId': f'crash-{mode}',
                        'timestamp': '2026-06-05T00:27:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'CrashRetirePrompt_{mode}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-cr-{mode}', 'sessionId': f'crash-{mode}',
                        'timestamp': '2026-06-05T00:27:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'CrashRetireAnswer_{mode}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt)], env=env, check=True, capture_output=True)
                old_db = paths.project_db_path(wt_resolved, env=env, ensure=False)
                conn = sqlite3.connect(str(old_db))
                try:
                    ref = conn.execute('SELECT reference FROM messages WHERE text=?', (f'CrashRetirePrompt_{mode}',)).fetchone()[0]
                finally:
                    conn.close()
                subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref, '--to', f'docs/{mode}.md', '--project', str(wt)], env=env, check=True, capture_output=True)
                sess.unlink()

                shutil.rmtree(wt)
                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', str(wt)], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.name', 'Test'], check=True)
                (wt / 'b.py').write_text('y = 2\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(wt), 'add', 'b.py'], check=True)
                subprocess.run(['git', '-C', str(wt), 'commit', '-q', '-m', 'init-b'], check=True)

                kill_code = (
                    'import os, signal, sys\n'
                    'from pathlib import Path\n'
                    f'sys.path.insert(0, {str(scripts_dir)!r})\n'
                    'import session_recall\n'
                    'session_recall._load_memory()\n'
                    'from memory import store\n'
                    'orig_replace = store.os.replace\n'
                    'def crash_after_move(src, dst):\n'
                    '    orig_replace(src, dst)\n'
                    f'    if Path(src) == Path({str(old_db)!r}):\n'
                    '        os.kill(os.getpid(), signal.SIGKILL)\n'
                    'store.os.replace = crash_after_move\n'
                    f'session_recall.recall_main(["import", "--project", {str(wt)!r}])\n'
                )
                killed = subprocess.run([sys.executable, '-c', kill_code], env=env, capture_output=True, text=True)
                self.assertEqual(killed.returncode, -signal.SIGKILL, msg=(mode, killed.stdout, killed.stderr))
                self.assertFalse(old_db.exists(), msg=mode)

                if mode == 'via_import':
                    retry = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt)], env=env, capture_output=True, text=True)
                    self.assertEqual(retry.returncode, 0, msg=(mode, retry.stderr))

                show_new = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(wt), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_new.returncode, 1, msg=(mode, show_new.stdout))

                show_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--all-projects', '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_all.returncode, 0, msg=(mode, show_all.stderr))
                data = json.loads(show_all.stdout)
                self.assertEqual(data['state'], 'reconciled', msg=mode)
                self.assertEqual(data['reconciled_to'], f'docs/{mode}.md', msg=mode)

    def test_concurrent_retirement_and_replacement_import_preserves_replacement_catalog(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        scripts_dir = recall_cli.parent
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for mode in ('with_completion', 'with_sigkill_after_move'):
                sub = base / mode
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-crepl-{mode}'
                claude_dir.mkdir(parents=True)
                sess_a = claude_dir / f'crepl-a-{mode}.jsonl'
                sess_b = claude_dir / f'crepl-b-{mode}.jsonl'
                mem_home = sub / 'mem-store'

                wt = sub / 'wt'
                subprocess.run(['git', 'init', '-q', str(wt)], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.name', 'Test'], check=True)
                (wt / 'a.py').write_text('a = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(wt), 'add', 'a.py'], check=True)
                subprocess.run(['git', '-C', str(wt), 'commit', '-q', '-m', 'init-a'], check=True)

                wt_resolved = str(wt.resolve())
                sess_a.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-cra-{mode}', 'sessionId': f'crepl-a-{mode}',
                        'timestamp': '2026-06-05T00:28:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'ReplOldPrompt_{mode}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-cra-{mode}', 'sessionId': f'crepl-a-{mode}',
                        'timestamp': '2026-06-05T00:28:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'ReplOldAnswer_{mode}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(wt)], env=env, check=True, capture_output=True)
                old_db = paths.project_db_path(wt_resolved, env=env, ensure=False)
                conn_a = sqlite3.connect(str(old_db))
                try:
                    ref_a = conn_a.execute('SELECT reference FROM messages WHERE text=?', (f'ReplOldPrompt_{mode}',)).fetchone()[0]
                finally:
                    conn_a.close()
                subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_a, '--to', f'docs/repl_{mode}.md', '--project', str(wt)], env=env, check=True, capture_output=True)
                sess_a.unlink()

                shutil.rmtree(wt)
                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', str(wt)], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(wt), 'config', 'user.name', 'Test'], check=True)
                (wt / 'b.py').write_text('b = 2\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(wt), 'add', 'b.py'], check=True)
                subprocess.run(['git', '-C', str(wt), 'commit', '-q', '-m', 'init-b'], check=True)

                sess_b.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-crb-{mode}', 'sessionId': f'crepl-b-{mode}',
                        'timestamp': '2026-06-05T00:29:00Z', 'cwd': wt_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'ReplNewPrompt_{mode}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-crb-{mode}', 'sessionId': f'crepl-b-{mode}',
                        'timestamp': '2026-06-05T00:29:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'ReplNewAnswer_{mode}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )

                moved_marker = sub / 'moved.marker'
                p2_started_marker = sub / 'p2_started.marker'
                kill_flag = mode == 'with_sigkill_after_move'
                p1_code = (
                    'import os, signal, sys, time\n'
                    'from pathlib import Path\n'
                    f'sys.path.insert(0, {str(scripts_dir)!r})\n'
                    'import session_recall\n'
                    'session_recall._load_memory()\n'
                    'from memory import store\n'
                    'orig_replace = store.os.replace\n'
                    'def hooked_replace(src, dst):\n'
                    '    orig_replace(src, dst)\n'
                    f'    if Path(src) == Path({str(old_db)!r}):\n'
                    f'        Path({str(moved_marker)!r}).write_text("moved", encoding="utf-8")\n'
                    f'        while not Path({str(p2_started_marker)!r}).exists():\n'
                    '            time.sleep(0.02)\n'
                    '        time.sleep(0.2)\n'
                    f'        if {kill_flag!r}:\n'
                    '            os.kill(os.getpid(), signal.SIGKILL)\n'
                    'store.os.replace = hooked_replace\n'
                    f'session_recall.recall_main(["import", "--project", {str(wt)!r}])\n'
                )
                p1 = subprocess.Popen([sys.executable, '-c', p1_code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                p2 = None
                try:
                    deadline = time.time() + 10.0
                    while not moved_marker.exists():
                        if p1.poll() is not None:
                            out, err = p1.communicate()
                            self.fail(f'{mode}: p1 exited early rc={p1.returncode} out={out} err={err}')
                        if time.time() > deadline:
                            p1.kill()
                            self.fail(f'{mode}: p1 did not reach move pause point')
                        time.sleep(0.02)
                    p2 = subprocess.Popen([sys.executable, str(recall_cli), 'import', '--project', str(wt)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    p2_started_marker.write_text('started', encoding='utf-8')
                    p2_out, p2_err = p2.communicate(timeout=15)
                    self.assertEqual(p2.returncode, 0, msg=(mode, p2_out, p2_err))
                finally:
                    if not p2_started_marker.exists():
                        p2_started_marker.write_text('started', encoding='utf-8')
                    p1_out, p1_err = p1.communicate(timeout=15)
                expected_p1_rc = -signal.SIGKILL if kill_flag else 0
                self.assertEqual(p1.returncode, expected_p1_rc, msg=(mode, p1_out, p1_err))

                conn_b = sqlite3.connect(str(old_db))
                try:
                    ref_b = conn_b.execute('SELECT reference FROM messages WHERE text=?', (f'ReplNewPrompt_{mode}',)).fetchone()[0]
                finally:
                    conn_b.close()

                cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
                try:
                    cursor_roots = [
                        r[0]
                        for r in cat_conn.execute(
                            'SELECT project_root FROM files WHERE client=? AND session_id=?',
                            ('claude', f'crepl-b-{mode}'),
                        ).fetchall()
                    ]
                finally:
                    cat_conn.close()
                self.assertEqual(cursor_roots, [wt_resolved], msg=mode)

                show_b_proj = subprocess.run([sys.executable, str(recall_cli), 'show', ref_b, '--project', str(wt), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_b_proj.returncode, 0, msg=(mode, show_b_proj.stderr))
                show_b_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref_b, '--all-projects', '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_b_all.returncode, 0, msg=(mode, show_b_all.stderr))
                show_a_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref_a, '--all-projects', '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_a_all.returncode, 0, msg=(mode, show_a_all.stderr))
                self.assertEqual(json.loads(show_a_all.stdout)['reconciled_to'], f'docs/repl_{mode}.md', msg=mode)

    def test_moving_separate_git_dir_and_recreating_old_path_empty_preserves_store(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-sep-recreate'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / 'sep-recreate.jsonl'
            mem_home = base / 'mem-store'

            sep1 = base / 'sep1'
            sep2 = base / 'sep2'
            main_dir = base / 'main_dir'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep1), str(main_dir)], check=True)
            subprocess.run(['git', '-C', str(main_dir), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_dir), 'config', 'user.name', 'Test'], check=True)
            (main_dir / 'app.py').write_text('r = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_dir), 'add', 'app.py'], check=True)
            subprocess.run(['git', '-C', str(main_dir), 'commit', '-q', '-m', 'init'], check=True)

            sep1_resolved = str(sep1.resolve())
            main_resolved = str(main_dir.resolve())
            old_ino = sep1.stat().st_ino
            sess.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-seprec', 'sessionId': 'sep-recreate',
                    'timestamp': '2026-06-05T00:30:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'SepRecreateOldPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-seprec', 'sessionId': 'sep-recreate',
                    'timestamp': '2026-06-05T00:30:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'SepRecreateOldAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_dir)], env=env, check=True, capture_output=True)
            db1 = paths.project_db_path(sep1_resolved, env=env, ensure=False)
            conn = sqlite3.connect(str(db1))
            try:
                ref = conn.execute('SELECT reference FROM messages WHERE text=?', ('SepRecreateOldPrompt',)).fetchone()[0]
            finally:
                conn.close()
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref, '--to', 'docs/recreate_old.md', '--project', str(main_dir)], env=env, check=True, capture_output=True)
            sess.unlink()

            time.sleep(0.02)
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep2), str(main_dir)], check=True)
            sep1.mkdir()
            self.assertEqual(sep2.stat().st_ino, old_ino)
            self.assertNotEqual(sep1.stat().st_ino, old_ino)
            sep2_resolved = str(sep2.resolve())

            show_1 = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_dir), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_1.returncode, 0, msg=show_1.stderr)
            self.assertEqual(json.loads(show_1.stdout)['state'], 'reconciled')

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_dir), '--rebuild'], env=env, check=True, capture_output=True)
            show_2 = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(main_dir), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_2.returncode, 0, msg=show_2.stderr)
            data_2 = json.loads(show_2.stdout)
            self.assertEqual(data_2['state'], 'reconciled')
            self.assertEqual(data_2['reconciled_to'], 'docs/recreate_old.md')

            cat_conn = sqlite3.connect(str(mem_home / 'catalog.sqlite'))
            try:
                roots = [r[0] for r in cat_conn.execute('SELECT root FROM projects').fetchall()]
            finally:
                cat_conn.close()
            self.assertEqual(roots, [sep2_resolved])
            self.assertEqual(len(list((mem_home / 'projects').glob('*.sqlite'))), 1)

    def test_agy_reader_handles_uri_special_chars_in_home_without_sidecar_files(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            t0_ms = int(datetime.datetime(2026, 6, 5, 0, 31, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)
            for idx, dirname in enumerate(('home#hash', 'home?query', 'home%20pct')):
                sub = base / dirname
                home = sub / 'user'
                agy_home = home / '.gemini' / 'antigravity-cli'
                kit_home = home / '.config' / 'mrcall-ai-kit'
                mem_home = base / f'mem-{idx}'
                agy_home.mkdir(parents=True)
                kit_home.mkdir(parents=True)

                repo = base / f'repo-{idx}'
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                repo_resolved = str(repo.resolve())
                sid = f'uri-sess-{idx}'
                prompt_text = f'UriSpecialPrompt_{idx}'
                _init_summaries_db(agy_home, [(sid, 'uri test', '', 0, json.dumps([Path(repo_resolved).as_uri()]))])
                _write_transcript(
                    agy_home,
                    sid,
                    [
                        {
                            'step_index': 0,
                            'source': 'USER_EXPLICIT',
                            'type': 'USER_INPUT',
                            'created_at': '2026-06-05T00:31:00Z',
                            'content': f'<USER_REQUEST>\n{prompt_text}\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 1,
                            'source': 'MODEL',
                            'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-test',
                            'created_at': '2026-06-05T00:31:05Z',
                            'content': f'UriSpecialAnswer_{idx}',
                        },
                    ],
                )
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({'display': prompt_text, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': sid}) + '\n',
                    encoding='utf-8',
                )
                before_names = sorted(p.name for p in agy_home.iterdir())
                env = self._cli_env(home, kit_home, mem_home)

                imp = subprocess.run(
                    [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', sid, '--project', str(repo), '--json'],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(imp.returncode, 0, msg=(dirname, imp.stdout, imp.stderr))
                stats = json.loads(imp.stdout)['agy']
                self.assertEqual(stats.get('files_unreadable', 0), 0, msg=(dirname, stats))
                self.assertEqual(stats.get('files_scanned', 0), 1, msg=(dirname, stats))
                self.assertEqual(sorted(p.name for p in agy_home.iterdir()), before_names, msg=dirname)
                self.assertEqual([p.name for p in base.iterdir() if p.is_file()], [], msg=dirname)
                self.assertEqual([p.name for p in sub.iterdir() if p.is_file()], [], msg=dirname)

                db_path = paths.project_db_path(repo_resolved, env=env, ensure=False)
                conn = sqlite3.connect(str(db_path))
                try:
                    ref = conn.execute('SELECT reference FROM messages WHERE text=?', (prompt_text,)).fetchone()[0]
                finally:
                    conn.close()
                show = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(repo), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show.returncode, 0, msg=(dirname, show.stderr))
                self.assertEqual(json.loads(show.stdout)['text'], prompt_text, msg=dirname)

    def test_unrelated_rebuild_busy_lock_does_not_block_other_project_startup(self):
        repo_root = Path(__file__).resolve().parents[1]
        recall_cli = repo_root / 'shared' / 'scripts' / 'session_recall.py'
        doc_check_cli = repo_root / 'shared' / 'scripts' / 'doc-check.py'
        shared_dir = repo_root / 'shared'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            (kit_home / 'recall').symlink_to(recall_cli)
            (kit_home / 'memory').symlink_to(shared_dir / 'memory')
            mem_home = base / 'mem-store'

            claude_a = home / '.claude' / 'projects' / '-proj-a'
            claude_b = home / '.claude' / 'projects' / '-proj-b'
            claude_a.mkdir(parents=True)
            claude_b.mkdir(parents=True)

            repo_a = base / 'repo_a'
            repo_b = base / 'repo_b'
            for repo in (repo_a, repo_b):
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
            (repo_a / 'a.py').write_text('a = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo_a), 'add', 'a.py'], check=True)
            subprocess.run(['git', '-C', str(repo_a), 'commit', '-q', '-m', 'init-a'], check=True)

            managed_block = (repo_root / 'shared' / 'templates' / 'AGENTS.block.md').read_text(encoding='utf-8').strip()
            (repo_b / 'README.md').write_text('# Repo B\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(repo_b), 'add', 'README.md'], check=True)
            subprocess.run(['git', '-C', str(repo_b), 'commit', '-q', '-m', 'seed-b'], check=True)
            base_b_sha = subprocess.check_output(['git', '-C', str(repo_b), 'rev-parse', 'HEAD'], text=True).strip()
            (repo_b / 'AGENTS.md').write_text(
                f'{managed_block}\n\n<!-- doc-scope:start -->\nScope: Repo B index.\n<!-- doc-scope:end -->\n\n# Repo B\n',
                encoding='utf-8',
            )
            (repo_b / 'docs').mkdir()
            (repo_b / 'docs' / '.doc-profile').write_text(
                'harness_version = 9\nschema_version = 1\nmode = leaf\nindex_file = AGENTS.md\n',
                encoding='utf-8',
            )
            (repo_b / 'docs' / 'README.md').write_text(
                '<!-- doc-scope:start -->\nScope: Docs index.\n<!-- doc-scope:end -->\n\n# Docs\n\n- [Active Context](active-context.md)\n',
                encoding='utf-8',
            )
            (repo_b / 'docs' / 'active-context.md').write_text(
                f'---\ndoc_baseline_commit: {base_b_sha}\ndoc_baseline_date: 2026-12-15\n---\n'
                '<!-- doc-scope:start -->\nScope: Living state.\n<!-- doc-scope:end -->\n\n'
                '# Active Context\n\n## State now\nActive.\n\n## Unresolved\nNone.\n\n## Next\nNone.\n',
                encoding='utf-8',
            )
            subprocess.run(['git', '-C', str(repo_b), 'add', 'AGENTS.md', 'docs/.doc-profile', 'docs/README.md', 'docs/active-context.md'], check=True)
            subprocess.run(['git', '-C', str(repo_b), 'commit', '-q', '-m', 'init-b'], check=True)

            (claude_a / 'sa.jsonl').write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-ra', 'sessionId': 'sa',
                    'timestamp': '2026-06-05T00:32:00Z', 'cwd': str(repo_a.resolve()), 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'RepoABlockedPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-ra', 'sessionId': 'sa',
                    'timestamp': '2026-06-05T00:32:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'RepoAAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            (claude_b / 'sb.jsonl').write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-rb', 'sessionId': 'sb',
                    'timestamp': '2026-06-05T00:33:00Z', 'cwd': str(repo_b.resolve()), 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'RepoBVisibleStartupPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-rb', 'sessionId': 'sb',
                    'timestamp': '2026-06-05T00:33:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'RepoBAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_a)], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(repo_b)], env=env, check=True, capture_output=True)

            db_a = paths.project_db_path(str(repo_a.resolve()), env=env, ensure=False)
            blocker = sqlite3.connect(str(db_a), isolation_level=None)
            rebuild_proc = None
            try:
                blocker.execute('BEGIN IMMEDIATE')
                blocker.execute("UPDATE messages SET state='imported' WHERE text='RepoABlockedPrompt'")
                rebuild_proc = subprocess.Popen(
                    [sys.executable, str(recall_cli), 'import', '--project', str(repo_a), '--rebuild'],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                time.sleep(0.35)
                self.assertIsNone(rebuild_proc.poll())

                t0 = time.monotonic()
                startup = subprocess.run(
                    [sys.executable, str(doc_check_cli), '--repo', str(repo_b), '--startup', '--json'],
                    env=env, capture_output=True, text=True,
                )
                elapsed = time.monotonic() - t0
                self.assertEqual(startup.returncode, 0, msg=(startup.stdout, startup.stderr))
                self.assertLess(elapsed, 2.5, msg=f'startup took too long while repo A blocked: {elapsed:.2f}s')
                payload = json.loads(startup.stdout)
                self.assertEqual(payload.get('mechanical_gate'), 'clean', msg=payload)
                self.assertIn('memory', payload, msg=payload)
                self.assertIn('RepoBVisibleStartupPrompt', payload['memory'].get('text', ''), msg=payload)
                mem_adv = payload.get('advisories', {}).get('memory', [])
                self.assertFalse(any('did not finish within' in a for a in mem_adv), msg=payload)
            finally:
                blocker.execute('ROLLBACK')
                blocker.close()
                if rebuild_proc is not None:
                    rb_out, rb_err = rebuild_proc.communicate(timeout=15)
                    self.assertEqual(rebuild_proc.returncode, 0, msg=(rb_out, rb_err))

    def test_moving_separate_git_dir_and_importing_replacement_first_preserves_original_memory(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for order in ('replacement_first', 'original_first'):
                sub = base / order
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-order-{order}'
                claude_dir.mkdir(parents=True)
                sess_orig = claude_dir / f'orig-{order}.jsonl'
                sess_repl = claude_dir / f'repl-{order}.jsonl'
                mem_home = sub / 'mem-store'

                sep1 = sub / 'sep1'
                sep2 = sub / 'sep2'
                main_orig = sub / 'main_orig'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep1), str(main_orig)], check=True)
                subprocess.run(['git', '-C', str(main_orig), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_orig), 'config', 'user.name', 'Test'], check=True)
                (main_orig / 'orig.py').write_text('o = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_orig), 'add', 'orig.py'], check=True)
                subprocess.run(['git', '-C', str(main_orig), 'commit', '-q', '-m', 'init-orig'], check=True)

                main_resolved = str(main_orig.resolve())
                sep1_resolved = str(sep1.resolve())
                old_ino = sep1.stat().st_ino
                sess_orig.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-ord-{order}', 'sessionId': f'orig-{order}',
                        'timestamp': '2026-06-05T00:34:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'OrderOrigPrompt_{order}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-ord-{order}', 'sessionId': f'orig-{order}',
                        'timestamp': '2026-06-05T00:34:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'OrderOrigAnswer_{order}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_orig)], env=env, check=True, capture_output=True)
                db1 = paths.project_db_path(sep1_resolved, env=env, ensure=False)
                conn1 = sqlite3.connect(str(db1))
                try:
                    ref_orig = conn1.execute('SELECT reference FROM messages WHERE text=?', (f'OrderOrigPrompt_{order}',)).fetchone()[0]
                finally:
                    conn1.close()
                subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_orig, '--to', f'docs/order_{order}.md', '--project', str(main_orig)], env=env, check=True, capture_output=True)
                sess_orig.unlink()

                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep2), str(main_orig)], check=True)
                self.assertEqual(sep2.stat().st_ino, old_ino)

                sep1.mkdir()
                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', str(sep1)], check=True)
                subprocess.run(['git', '-C', str(sep1), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(sep1), 'config', 'user.name', 'Test'], check=True)
                (sep1 / 'repl.py').write_text('r = 2\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(sep1), 'add', 'repl.py'], check=True)
                subprocess.run(['git', '-C', str(sep1), 'commit', '-q', '-m', 'init-repl'], check=True)
                sess_repl.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-rpl-{order}', 'sessionId': f'repl-{order}',
                        'timestamp': '2026-06-05T00:35:00Z', 'cwd': sep1_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'OrderReplPrompt_{order}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-rpl-{order}', 'sessionId': f'repl-{order}',
                        'timestamp': '2026-06-05T00:35:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'OrderReplAnswer_{order}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )

                if order == 'replacement_first':
                    imp_repl = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(sep1)], env=env, capture_output=True, text=True)
                    self.assertEqual(imp_repl.returncode, 0, msg=(order, imp_repl.stderr))

                show_repl = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(sep1), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_repl.returncode, 1, msg=(order, show_repl.stdout))

                show_orig_1 = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(main_orig), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_orig_1.returncode, 0, msg=(order, show_orig_1.stderr))
                self.assertEqual(json.loads(show_orig_1.stdout)['state'], 'reconciled', msg=order)

                imp_orig = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_orig), '--rebuild'], env=env, capture_output=True, text=True)
                self.assertEqual(imp_orig.returncode, 0, msg=(order, imp_orig.stderr))

                if order == 'original_first':
                    imp_repl_2 = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(sep1)], env=env, capture_output=True, text=True)
                    self.assertEqual(imp_repl_2.returncode, 0, msg=(order, imp_repl_2.stderr))

                show_orig_2 = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(main_orig), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_orig_2.returncode, 0, msg=(order, show_orig_2.stderr))
                data_orig = json.loads(show_orig_2.stdout)
                self.assertEqual(data_orig['state'], 'reconciled', msg=order)
                self.assertEqual(data_orig['reconciled_to'], f'docs/order_{order}.md', msg=order)

                show_repl_after = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(sep1), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_repl_after.returncode, 1, msg=(order, show_repl_after.stdout))

    def test_agy_reader_reads_wal_without_shm_without_modifying_client_dir(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            t0_ms = int(datetime.datetime(2026, 6, 5, 0, 36, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)
            for mode in ('writable_dir', 'readonly_dir'):
                sub = base / mode
                home = sub / 'home'
                agy_home = home / '.gemini' / 'antigravity-cli'
                kit_home = home / '.config' / 'mrcall-ai-kit'
                mem_home = sub / 'mem-store'
                agy_home.mkdir(parents=True)
                kit_home.mkdir(parents=True)

                repo = sub / 'repo'
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                repo_resolved = str(repo.resolve())
                sid = f'wal-only-{mode}'
                prompt_text = f'WalOnlyPrompt_{mode}'

                db_path = agy_home / 'conversation_summaries.db'
                wal_conn = sqlite3.connect(str(db_path), isolation_level=None)
                try:
                    wal_conn.execute('PRAGMA journal_mode=WAL')
                    wal_conn.execute("""
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """)
                    wal_conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                    # Insert inside a second transaction while holding a snapshot lock so the row lives in -wal only.
                    wal_conn.execute('PRAGMA wal_autocheckpoint=0')
                    wal_conn.execute(
                        'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                        (sid, 'wal test', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                    )
                finally:
                    wal_conn.close()
                wal_file = Path(str(db_path) + '-wal')
                shm_file = Path(str(db_path) + '-shm')
                shm_file.unlink(missing_ok=True)
                if not wal_file.exists():
                    # Keep a valid uncheckpointed WAL by holding an open reader on main DB while inserting.
                    reader = sqlite3.connect(str(db_path))
                    try:
                        reader.execute('BEGIN')
                        reader.execute('SELECT COUNT(*) FROM conversation_summaries').fetchone()
                        writer = sqlite3.connect(str(db_path))
                        try:
                            writer.execute('DELETE FROM conversation_summaries WHERE conversation_id=?', (sid,))
                            writer.execute(
                                'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                                (sid, 'wal test', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                            )
                            writer.commit()
                        finally:
                            writer.close()
                        self.assertTrue(wal_file.exists(), msg=mode)
                        # Copy live -wal bytes aside, close both cleanly, then restore -wal without -shm.
                        wal_bytes = wal_file.read_bytes()
                    finally:
                        reader.close()
                    wal_file.write_bytes(wal_bytes)
                    shm_file.unlink(missing_ok=True)

                self.assertTrue(wal_file.exists(), msg=mode)
                self.assertFalse(shm_file.exists(), msg=mode)

                _write_transcript(
                    agy_home,
                    sid,
                    [
                        {
                            'step_index': 0,
                            'source': 'USER_EXPLICIT',
                            'type': 'USER_INPUT',
                            'created_at': '2026-06-05T00:36:00Z',
                            'content': f'<USER_REQUEST>\n{prompt_text}\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 1,
                            'source': 'MODEL',
                            'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-test',
                            'created_at': '2026-06-05T00:36:05Z',
                            'content': f'WalOnlyAnswer_{mode}',
                        },
                    ],
                )
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({'display': prompt_text, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': sid}) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                before_names = sorted(p.name for p in agy_home.iterdir())
                try:
                    if mode == 'readonly_dir':
                        agy_home.chmod(0o555)
                    imp = subprocess.run(
                        [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', sid, '--project', str(repo), '--json'],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(imp.returncode, 0, msg=(mode, imp.stdout, imp.stderr))
                    stats = json.loads(imp.stdout)['agy']
                    self.assertEqual(stats.get('files_unreadable', 0), 0, msg=(mode, stats))
                    self.assertEqual(stats.get('files_scanned', 0), 1, msg=(mode, stats))
                    self.assertFalse(shm_file.exists(), msg=mode)
                    self.assertEqual(sorted(p.name for p in agy_home.iterdir()), before_names, msg=mode)
                finally:
                    agy_home.chmod(0o755)

                db_proj = paths.project_db_path(repo_resolved, env=env, ensure=False)
                conn_proj = sqlite3.connect(str(db_proj))
                try:
                    ref = conn_proj.execute('SELECT reference FROM messages WHERE text=?', (prompt_text,)).fetchone()[0]
                finally:
                    conn_proj.close()
                show = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(repo), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show.returncode, 0, msg=(mode, show.stderr))
                self.assertEqual(json.loads(show.stdout)['text'], prompt_text, msg=mode)

    def test_restoring_moved_separate_git_dir_to_original_path_recovers_memory_and_isolates_replacement(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'mrcall-ai-kit'
            kit_home.mkdir(parents=True)
            claude_dir = home / '.claude' / 'projects' / '-restore-sep'
            claude_dir.mkdir(parents=True)
            sess_orig = claude_dir / 'orig-restore.jsonl'
            sess_repl = claude_dir / 'repl-restore.jsonl'
            mem_home = base / 'mem-store'

            sep1 = base / 'sep1'
            sep2 = base / 'sep2'
            main_orig = base / 'main_orig'
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep1), str(main_orig)], check=True)
            subprocess.run(['git', '-C', str(main_orig), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(main_orig), 'config', 'user.name', 'Test'], check=True)
            (main_orig / 'orig.py').write_text('o = 1\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(main_orig), 'add', 'orig.py'], check=True)
            subprocess.run(['git', '-C', str(main_orig), 'commit', '-q', '-m', 'init-orig'], check=True)

            main_resolved = str(main_orig.resolve())
            sep1_resolved = str(sep1.resolve())
            old_ino = sep1.stat().st_ino
            sess_orig.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-rst-o', 'sessionId': 'orig-restore',
                    'timestamp': '2026-06-05T00:37:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'RestoreSepOrigPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-rst-o', 'sessionId': 'orig-restore',
                    'timestamp': '2026-06-05T00:37:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'RestoreSepOrigAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            env = self._cli_env(home, kit_home, mem_home)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_orig)], env=env, check=True, capture_output=True)
            db1 = paths.project_db_path(sep1_resolved, env=env, ensure=False)
            conn1 = sqlite3.connect(str(db1))
            try:
                ref_orig = conn1.execute('SELECT reference FROM messages WHERE text=?', ('RestoreSepOrigPrompt',)).fetchone()[0]
            finally:
                conn1.close()
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_orig, '--to', 'docs/restored.md', '--project', str(main_orig)], env=env, check=True, capture_output=True)
            sess_orig.unlink()

            # Move sep1 -> sep2, then reuse sep1 for a replacement repo and import/reconcile it.
            time.sleep(0.02)
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep2), str(main_orig)], check=True)
            self.assertEqual(sep2.stat().st_ino, old_ino)

            sep1.mkdir()
            time.sleep(0.02)
            subprocess.run(['git', 'init', '-q', str(sep1)], check=True)
            subprocess.run(['git', '-C', str(sep1), 'config', 'user.email', 'test@example.com'], check=True)
            subprocess.run(['git', '-C', str(sep1), 'config', 'user.name', 'Test'], check=True)
            (sep1 / 'repl.py').write_text('r = 2\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(sep1), 'add', 'repl.py'], check=True)
            subprocess.run(['git', '-C', str(sep1), 'commit', '-q', '-m', 'init-repl'], check=True)
            sess_repl.write_text(
                json.dumps({
                    'type': 'user', 'uuid': 'u-rst-r', 'sessionId': 'repl-restore',
                    'timestamp': '2026-06-05T00:38:00Z', 'cwd': sep1_resolved, 'entrypoint': 'cli',
                    'origin': {'kind': 'human'}, 'promptSource': 'typed',
                    'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                    'message': {'role': 'user', 'content': 'RestoreSepReplPrompt'},
                }) + '\n' + json.dumps({
                    'type': 'assistant', 'uuid': 'a-rst-r', 'sessionId': 'repl-restore',
                    'timestamp': '2026-06-05T00:38:05Z',
                    'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                'content': [{'type': 'text', 'text': 'RestoreSepReplAnswer'}]},
                }) + '\n',
                encoding='utf-8',
            )
            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(sep1)], env=env, check=True, capture_output=True)
            conn_repl = sqlite3.connect(str(db1))
            try:
                ref_repl = conn_repl.execute('SELECT reference FROM messages WHERE text=?', ('RestoreSepReplPrompt',)).fetchone()[0]
            finally:
                conn_repl.close()
            subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_repl, '--to', 'docs/repl.md', '--project', str(sep1)], env=env, check=True, capture_output=True)
            sess_repl.unlink()

            # Remove replacement at sep1 and restore sep2 BACK to sep1 (preserving old_ino).
            shutil.rmtree(sep1)
            time.sleep(0.02)
            subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep1), str(main_orig)], check=True)
            self.assertEqual(sep1.stat().st_ino, old_ino)

            show_orig_1 = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(main_orig), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_orig_1.returncode, 0, msg=show_orig_1.stderr)
            self.assertEqual(json.loads(show_orig_1.stdout)['reconciled_to'], 'docs/restored.md')

            subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_orig), '--rebuild'], env=env, check=True, capture_output=True)
            show_orig_2 = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(main_orig), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_orig_2.returncode, 0, msg=show_orig_2.stderr)
            self.assertEqual(json.loads(show_orig_2.stdout)['reconciled_to'], 'docs/restored.md')

            show_repl_scoped = subprocess.run([sys.executable, str(recall_cli), 'show', ref_repl, '--project', str(main_orig), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_repl_scoped.returncode, 1, msg=show_repl_scoped.stdout)

            show_repl_all = subprocess.run([sys.executable, str(recall_cli), 'show', ref_repl, '--all-projects', '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show_repl_all.returncode, 0, msg=show_repl_all.stderr)
            self.assertEqual(json.loads(show_repl_all.stdout)['reconciled_to'], 'docs/repl.md')

    def test_interrupted_replacement_retirement_recovers_on_first_moved_project_access(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        scripts_dir = recall_cli.parent
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for first_cmd in ('show_first', 'import_rebuild_first'):
                sub = base / first_cmd
                sub.mkdir()
                home = sub / 'home'
                home.mkdir()
                kit_home = home / '.config' / 'mrcall-ai-kit'
                kit_home.mkdir(parents=True)
                claude_dir = home / '.claude' / 'projects' / f'-intr-moved-{first_cmd}'
                claude_dir.mkdir(parents=True)
                sess = claude_dir / f'intr-moved-{first_cmd}.jsonl'
                mem_home = sub / 'mem-store'

                sep1 = sub / 'sep1'
                sep2 = sub / 'sep2'
                main_orig = sub / 'main_orig'
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep1), str(main_orig)], check=True)
                subprocess.run(['git', '-C', str(main_orig), 'config', 'user.email', 'test@example.com'], check=True)
                subprocess.run(['git', '-C', str(main_orig), 'config', 'user.name', 'Test'], check=True)
                (main_orig / 'app.py').write_text('x = 1\n', encoding='utf-8')
                subprocess.run(['git', '-C', str(main_orig), 'add', 'app.py'], check=True)
                subprocess.run(['git', '-C', str(main_orig), 'commit', '-q', '-m', 'init'], check=True)

                main_resolved = str(main_orig.resolve())
                sep1_resolved = str(sep1.resolve())
                sess.write_text(
                    json.dumps({
                        'type': 'user', 'uuid': f'u-imv-{first_cmd}', 'sessionId': f'intr-moved-{first_cmd}',
                        'timestamp': '2026-06-05T00:39:00Z', 'cwd': main_resolved, 'entrypoint': 'cli',
                        'origin': {'kind': 'human'}, 'promptSource': 'typed',
                        'turnOrigin': True, 'turnPosition': {'turnIndex': 0},
                        'message': {'role': 'user', 'content': f'InterruptedMovedPrompt_{first_cmd}'},
                    }) + '\n' + json.dumps({
                        'type': 'assistant', 'uuid': f'a-imv-{first_cmd}', 'sessionId': f'intr-moved-{first_cmd}',
                        'timestamp': '2026-06-05T00:39:05Z',
                        'message': {'role': 'assistant', 'model': 'fixture-model', 'stop_reason': 'end_turn',
                                    'content': [{'type': 'text', 'text': f'InterruptedMovedAnswer_{first_cmd}'}]},
                    }) + '\n',
                    encoding='utf-8',
                )
                env = self._cli_env(home, kit_home, mem_home)
                subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_orig)], env=env, check=True, capture_output=True)
                old_db = paths.project_db_path(sep1_resolved, env=env, ensure=False)
                conn1 = sqlite3.connect(str(old_db))
                try:
                    ref_orig = conn1.execute('SELECT reference FROM messages WHERE text=?', (f'InterruptedMovedPrompt_{first_cmd}',)).fetchone()[0]
                finally:
                    conn1.close()
                subprocess.run([sys.executable, str(recall_cli), 'reconcile', ref_orig, '--to', f'docs/imv_{first_cmd}.md', '--project', str(main_orig)], env=env, check=True, capture_output=True)
                sess.unlink()

                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', '--separate-git-dir', str(sep2), str(main_orig)], check=True)
                sep1.mkdir()
                time.sleep(0.02)
                subprocess.run(['git', 'init', '-q', str(sep1)], check=True)

                kill_code = (
                    'import os, signal, sys\n'
                    'from pathlib import Path\n'
                    f'sys.path.insert(0, {str(scripts_dir)!r})\n'
                    'import session_recall\n'
                    'session_recall._load_memory()\n'
                    'from memory import store\n'
                    'orig_replace = store.os.replace\n'
                    'def crash_after_rename(src, dst):\n'
                    '    orig_replace(src, dst)\n'
                    f'    if Path(src) == Path({str(old_db)!r}):\n'
                    '        os.kill(os.getpid(), signal.SIGKILL)\n'
                    'store.os.replace = crash_after_rename\n'
                    f'session_recall.recall_main(["import", "--project", {str(sep1)!r}])\n'
                )
                killed = subprocess.run([sys.executable, '-c', kill_code], env=env, capture_output=True, text=True)
                self.assertEqual(killed.returncode, -signal.SIGKILL, msg=(first_cmd, killed.stdout, killed.stderr))
                self.assertFalse(old_db.exists(), msg=first_cmd)

                if first_cmd == 'show_first':
                    show_1 = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(main_orig), '--json'], env=env, capture_output=True, text=True)
                    self.assertEqual(show_1.returncode, 0, msg=(first_cmd, show_1.stderr))
                    self.assertEqual(json.loads(show_1.stdout)['reconciled_to'], f'docs/imv_{first_cmd}.md', msg=first_cmd)

                rb = subprocess.run([sys.executable, str(recall_cli), 'import', '--project', str(main_orig), '--rebuild'], env=env, capture_output=True, text=True)
                self.assertEqual(rb.returncode, 0, msg=(first_cmd, rb.stderr))

                show_2 = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(main_orig), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_2.returncode, 0, msg=(first_cmd, show_2.stderr))
                self.assertEqual(json.loads(show_2.stdout)['reconciled_to'], f'docs/imv_{first_cmd}.md', msg=first_cmd)

                show_repl = subprocess.run([sys.executable, str(recall_cli), 'show', ref_orig, '--project', str(sep1), '--json'], env=env, capture_output=True, text=True)
                self.assertEqual(show_repl.returncode, 1, msg=(first_cmd, show_repl.stdout))

    def test_agy_reader_leaves_wal_and_existing_zero_byte_shm_byte_for_byte_unchanged(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_resolved = str(repo.resolve())
            sid = 'wal-zero-shm'
            prompt_text = 'WalZeroShmPrompt'
            t0_ms = int(datetime.datetime(2026, 6, 5, 0, 40, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            db_path = agy_home / 'conversation_summaries.db'
            wal_conn = sqlite3.connect(str(db_path), isolation_level=None)
            try:
                wal_conn.execute('PRAGMA journal_mode=WAL')
                wal_conn.execute("""
                    CREATE TABLE conversation_summaries (
                        conversation_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL DEFAULT '',
                        parent_conversation_id TEXT NOT NULL DEFAULT '',
                        nesting_depth INTEGER NOT NULL DEFAULT 0,
                        workspace_uris TEXT NOT NULL DEFAULT '[]'
                    )
                """)
                wal_conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            finally:
                wal_conn.close()

            wal_file = Path(str(db_path) + '-wal')
            shm_file = Path(str(db_path) + '-shm')
            reader = sqlite3.connect(str(db_path))
            try:
                reader.execute('BEGIN')
                reader.execute('SELECT COUNT(*) FROM conversation_summaries').fetchone()
                writer = sqlite3.connect(str(db_path))
                try:
                    writer.execute(
                        'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                        (sid, 'wal zero shm', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                    )
                    writer.commit()
                finally:
                    writer.close()
                self.assertTrue(wal_file.exists())
                wal_bytes = wal_file.read_bytes()
            finally:
                reader.close()
            wal_file.write_bytes(wal_bytes)
            shm_file.write_bytes(b'')
            self.assertEqual(shm_file.stat().st_size, 0)

            _write_transcript(
                agy_home,
                sid,
                [
                    {
                        'step_index': 0,
                        'source': 'USER_EXPLICIT',
                        'type': 'USER_INPUT',
                        'created_at': '2026-06-05T00:40:00Z',
                        'content': f'<USER_REQUEST>\n{prompt_text}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1,
                        'source': 'MODEL',
                        'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test',
                        'created_at': '2026-06-05T00:40:05Z',
                        'content': 'WalZeroShmAnswer',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': prompt_text, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': sid}) + '\n',
                encoding='utf-8',
            )

            tracked = (db_path, wal_file, shm_file)
            before_hashes = {p.name: (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()) for p in tracked}

            env = self._cli_env(home, kit_home, mem_home)
            imp = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', sid, '--project', str(repo), '--json'],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(imp.returncode, 0, msg=(imp.stdout, imp.stderr))
            stats = json.loads(imp.stdout)['agy']
            self.assertEqual(stats.get('files_unreadable', 0), 0, msg=stats)
            self.assertEqual(stats.get('files_scanned', 0), 1, msg=stats)

            after_hashes = {p.name: (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()) for p in tracked}
            self.assertEqual(after_hashes, before_hashes)
            self.assertEqual(shm_file.stat().st_size, 0)

            db_proj = paths.project_db_path(repo_resolved, env=env, ensure=False)
            conn_proj = sqlite3.connect(str(db_proj))
            try:
                ref = conn_proj.execute('SELECT reference FROM messages WHERE text=?', (prompt_text,)).fetchone()[0]
            finally:
                conn_proj.close()
            show = subprocess.run([sys.executable, str(recall_cli), 'show', ref, '--project', str(repo), '--json'], env=env, capture_output=True, text=True)
            self.assertEqual(show.returncode, 0, msg=show.stderr)
            self.assertEqual(json.loads(show.stdout)['text'], prompt_text)

    def test_agy_reader_snapshot_rejects_child_session_across_checkpoint_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_resolved = str(repo.resolve())
            parent_sid = 'snap-parent'
            child_sid = 'snap-child'
            parent_prompt = 'ParentSnapPrompt'
            child_prompt = 'ChildLeakPrompt'
            t0_ms = int(datetime.datetime(2026, 6, 5, 1, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            db_path = agy_home / 'conversation_summaries.db'
            wal_file = Path(str(db_path) + '-wal')
            shm_file = Path(str(db_path) + '-shm')

            def _seed_uncheckpointed_wal():
                db_path.unlink(missing_ok=True)
                wal_file.unlink(missing_ok=True)
                shm_file.unlink(missing_ok=True)
                wal_conn = sqlite3.connect(str(db_path), isolation_level=None)
                try:
                    wal_conn.execute('PRAGMA journal_mode=WAL')
                    wal_conn.execute("""
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """)
                    wal_conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                finally:
                    wal_conn.close()
                reader = sqlite3.connect(str(db_path))
                try:
                    reader.execute('BEGIN')
                    reader.execute('SELECT COUNT(*) FROM conversation_summaries').fetchone()
                    writer = sqlite3.connect(str(db_path))
                    try:
                        writer.execute(
                            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                            (parent_sid, 'parent', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                        )
                        writer.commit()
                    finally:
                        writer.close()
                    wal_bytes = wal_file.read_bytes()
                finally:
                    reader.close()
                wal_file.write_bytes(wal_bytes)
                shm_file.write_bytes(b'')

            _seed_uncheckpointed_wal()
            self.assertTrue(wal_file.exists())

            _write_transcript(
                agy_home,
                parent_sid,
                [
                    {
                        'step_index': 0,
                        'source': 'USER_EXPLICIT',
                        'type': 'USER_INPUT',
                        'created_at': '2026-06-05T01:00:00Z',
                        'content': f'<USER_REQUEST>\n{parent_prompt}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1,
                        'source': 'MODEL',
                        'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test',
                        'created_at': '2026-06-05T01:00:05Z',
                        'content': 'ParentAnswer',
                    },
                ],
            )
            _write_transcript(
                agy_home,
                child_sid,
                [
                    {
                        'step_index': 0,
                        'source': 'USER_EXPLICIT',
                        'type': 'USER_INPUT',
                        'created_at': '2026-06-05T01:01:00Z',
                        'content': f'<USER_REQUEST>\n{child_prompt}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1,
                        'source': 'MODEL',
                        'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test',
                        'created_at': '2026-06-05T01:01:05Z',
                        'content': 'ChildAnswer',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': parent_prompt, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': parent_sid}) + '\n',
                encoding='utf-8',
            )

            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            real_copyfile = shutil.copyfile
            checkpoint_triggers = {'count': 0}

            def _checkpoint_and_restart_wal(marker_id):
                live = sqlite3.connect(str(db_path), isolation_level=None)
                try:
                    live.execute(
                        'INSERT OR REPLACE INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                        (child_sid, 'child', parent_sid, 1, json.dumps([Path(repo_resolved).as_uri()])),
                    )
                    live.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                    pin_reader = sqlite3.connect(str(db_path))
                    try:
                        pin_reader.execute('BEGIN')
                        pin_reader.execute('SELECT COUNT(*) FROM conversation_summaries').fetchone()
                        live.execute(
                            'INSERT OR REPLACE INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                            (f'noise-{marker_id}', 'noise', parent_sid, 1, '[]'),
                        )
                        new_wal_bytes = wal_file.read_bytes()
                    finally:
                        pin_reader.close()
                finally:
                    live.close()
                wal_file.write_bytes(new_wal_bytes)
                shm_file.write_bytes(b'')

            # Sub-case A: one torn WAL checkpoint+restart between copying .db and -wal retries cleanly
            def copy_once_torn(src, dst, *args, **kwargs):
                res = real_copyfile(src, dst, *args, **kwargs)
                if Path(src) == db_path and checkpoint_triggers['count'] == 0:
                    checkpoint_triggers['count'] += 1
                    _checkpoint_and_restart_wal('once')
                return res

            with unittest.mock.patch.object(agy_reader.shutil, 'copyfile', side_effect=copy_once_torn):
                stats = importer.import_project(repo_resolved, env=env)
            self.assertEqual(checkpoint_triggers['count'], 1)
            agy_stats = stats['agy']
            self.assertEqual(agy_stats.get('files_unreadable', 0), 0, msg=agy_stats)

            conn_proj = store.open_project_db(repo_resolved, env=env)
            try:
                texts = {row[0] for row in conn_proj.execute('SELECT text FROM messages').fetchall()}
            finally:
                conn_proj.close()
            self.assertIn(parent_prompt, texts)
            self.assertNotIn(child_prompt, texts)

            # Sub-case B: persistent instability across every snapshot attempt fails closed
            _seed_uncheckpointed_wal()
            self.assertTrue(wal_file.exists())
            mem_home_b = base / 'mem-store-b'
            env_b = self._cli_env(home, kit_home, mem_home_b)
            env_b.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })

            persistent_count = {'count': 0}

            def copy_always_torn(src, dst, *args, **kwargs):
                res = real_copyfile(src, dst, *args, **kwargs)
                if Path(src) == db_path:
                    persistent_count['count'] += 1
                    _checkpoint_and_restart_wal(f"always-{persistent_count['count']}")
                return res

            with unittest.mock.patch.object(agy_reader.shutil, 'copyfile', side_effect=copy_always_torn):
                stats_b = importer.import_project(repo_resolved, env=env_b)
            self.assertGreaterEqual(persistent_count['count'], agy_reader._SNAPSHOT_ATTEMPTS)
            self.assertEqual(persistent_count['count'] % agy_reader._SNAPSHOT_ATTEMPTS, 0)
            agy_stats_b = stats_b['agy']
            self.assertGreaterEqual(agy_stats_b.get('files_unreadable', 0), 1, msg=agy_stats_b)
            db_b = paths.project_db_path(repo_resolved, env=env_b, ensure=False)
            if db_b.exists():
                conn_b = sqlite3.connect(str(db_b))
                try:
                    texts_b = {row[0] for row in conn_b.execute('SELECT text FROM messages').fetchall()}
                finally:
                    conn_b.close()
                self.assertNotIn(child_prompt, texts_b)

    def test_unrelated_interrupted_retirement_with_held_lock_does_not_block_scoped_show_or_reconcile(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)

            proj_a = base / 'proj_a'
            proj_b = base / 'proj_b'
            for repo in (proj_a, proj_b):
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            proj_a_res = str(proj_a.resolve())
            proj_b_res = str(proj_b.resolve())
            t0_ms = int(datetime.datetime(2026, 6, 5, 1, 10, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            _init_summaries_db(
                agy_home,
                [
                    ('sa-scope', 'A', '', 0, json.dumps([Path(proj_a_res).as_uri()])),
                    ('sb-scope', 'B', '', 0, json.dumps([Path(proj_b_res).as_uri()])),
                ],
            )
            prompt_a = 'ScopedShowReconcilePromptA'
            prompt_b = 'InterruptedRetirePromptB'
            _write_transcript(
                agy_home,
                'sa-scope',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T01:10:00Z',
                        'content': f'<USER_REQUEST>\n{prompt_a}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T01:10:05Z', 'content': 'AnswerA',
                    },
                ],
            )
            _write_transcript(
                agy_home,
                'sb-scope',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T01:11:00Z',
                        'content': f'<USER_REQUEST>\n{prompt_b}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T01:11:05Z', 'content': 'AnswerB',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                '\n'.join([
                    json.dumps({'display': prompt_a, 'timestamp': t0_ms, 'workspace': proj_a_res, 'conversationId': 'sa-scope'}),
                    json.dumps({'display': prompt_b, 'timestamp': t0_ms + 60000, 'workspace': proj_b_res, 'conversationId': 'sb-scope'}),
                ]) + '\n',
                encoding='utf-8',
            )

            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            subprocess.run([sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', 'sa-scope', '--project', str(proj_a)], env=env, check=True, capture_output=True)
            subprocess.run([sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', 'sb-scope', '--project', str(proj_b)], env=env, check=True, capture_output=True)

            db_a = paths.project_db_path(proj_a_res, env=env, ensure=False)
            conn_a = sqlite3.connect(str(db_a))
            try:
                ref_a = conn_a.execute('SELECT reference FROM messages WHERE text=?', (prompt_a,)).fetchone()[0]
            finally:
                conn_a.close()

            db_b = paths.project_db_path(proj_b_res, env=env, ensure=False)
            retired_b = f'retired:{proj_b_res}:2026-06-05T01:12:00Z'
            retired_b_db = paths.project_db_path(retired_b, env=env, ensure=False)
            cat = store.open_catalog_db(env)
            try:
                cat.execute(
                    'INSERT OR REPLACE INTO pending_retirements(old_root, retired_root, old_db_path, retired_db_path, activated_at, common_dir, common_dir_ino) VALUES(?,?,?,?,?,?,?)',
                    (proj_b_res, retired_b, str(db_b), str(retired_b_db), 100.0, str(Path(proj_b_res) / '.git'), Path(proj_b_res, '.git').stat().st_ino),
                )
                cat.commit()
            finally:
                cat.close()

            projects_dir = paths.store_root(env) / 'projects'
            lock_b = projects_dir / f'.{paths.project_slug(proj_b_res)}.lock'
            ready_file = base / 'lock_b.ready'
            locker = subprocess.Popen(
                [
                    sys.executable, '-c',
                    'import fcntl, pathlib, signal, sys, time\n'
                    'lp, rf = sys.argv[1], pathlib.Path(sys.argv[2])\n'
                    'f = open(lp, "a+b")\n'
                    'fcntl.flock(f.fileno(), fcntl.LOCK_EX)\n'
                    'rf.write_text("locked")\n'
                    'signal.pause()\n',
                    str(lock_b), str(ready_file),
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.monotonic() + 5.0
                while not ready_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready_file.exists(), msg='blocker did not acquire proj_b lock in time')

                t0 = time.monotonic()
                show_res = subprocess.run(
                    [sys.executable, str(recall_cli), 'show', ref_a, '--project', str(proj_a), '--json'],
                    env=env, capture_output=True, text=True, timeout=5,
                )
                show_elapsed = time.monotonic() - t0
                self.assertEqual(show_res.returncode, 0, msg=(show_res.stdout, show_res.stderr))
                self.assertLess(show_elapsed, 2.0, msg=f'show blocked on proj_b lock: {show_elapsed:.2f}s')
                self.assertEqual(json.loads(show_res.stdout)['text'], prompt_a)

                t1 = time.monotonic()
                rec_res = subprocess.run(
                    [sys.executable, str(recall_cli), 'reconcile', ref_a, '--to', 'docs/a.md', '--project', str(proj_a)],
                    env=env, capture_output=True, text=True, timeout=5,
                )
                rec_elapsed = time.monotonic() - t1
                self.assertEqual(rec_res.returncode, 0, msg=(rec_res.stdout, rec_res.stderr))
                self.assertLess(rec_elapsed, 2.0, msg=f'reconcile blocked on proj_b lock: {rec_elapsed:.2f}s')

                conn_a2 = sqlite3.connect(str(db_a))
                try:
                    row = conn_a2.execute('SELECT state, reconciled_to FROM messages WHERE reference=?', (ref_a,)).fetchone()
                finally:
                    conn_a2.close()
                self.assertEqual(row, ('reconciled', 'docs/a.md'))

                cat2 = store.open_catalog_db(env)
                try:
                    still_pending = cat2.execute('SELECT COUNT(*) FROM pending_retirements WHERE old_root=?', (proj_b_res,)).fetchone()[0]
                finally:
                    cat2.close()
                self.assertEqual(still_pending, 1)
            finally:
                locker.terminate()
                try:
                    locker.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    locker.kill()
                    locker.wait()

    def test_agy_reader_cli_refuses_child_when_wal_created_after_initial_absent_check(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_resolved = str(repo.resolve())
            parent_sid = 'absent-wal-parent'
            child_sid = 'absent-wal-child'
            child_prompt = 'ChildWalCreatedAfterAbsentCheck'
            t0_ms = int(datetime.datetime(2026, 6, 5, 2, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            db_path = agy_home / 'conversation_summaries.db'
            wal_file = Path(str(db_path) + '-wal')
            shm_file = Path(str(db_path) + '-shm')

            def _reset_wal_absent_db():
                db_path.unlink(missing_ok=True)
                wal_file.unlink(missing_ok=True)
                shm_file.unlink(missing_ok=True)
                conn = sqlite3.connect(str(db_path), isolation_level=None)
                try:
                    conn.execute('PRAGMA journal_mode=WAL')
                    conn.execute("""
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """)
                    conn.execute(
                        'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                        (parent_sid, 'parent', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                    )
                    conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                finally:
                    conn.close()
                self.assertFalse(wal_file.exists())
                self.assertFalse(shm_file.exists())

            _reset_wal_absent_db()
            _write_transcript(
                agy_home,
                parent_sid,
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T02:00:00Z',
                        'content': '<USER_REQUEST>\nParentPrompt\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T02:00:05Z', 'content': 'ParentAnswer',
                    },
                ],
            )
            _write_transcript(
                agy_home,
                child_sid,
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T02:01:00Z',
                        'content': f'<USER_REQUEST>\n{child_prompt}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T02:01:05Z', 'content': 'ChildAnswer',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': child_prompt, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': child_sid}) + '\n',
                encoding='utf-8',
            )

            counter_file = base / 'hook_counter.txt'
            (hook_dir / 'sitecustomize.py').write_text(
                'import json, os, pathlib, shutil, sqlite3\n'
                'db_path = pathlib.Path(os.environ["HOOK_DB_PATH"])\n'
                'wal_path = pathlib.Path(str(db_path) + "-wal")\n'
                'counter_path = pathlib.Path(os.environ["HOOK_COUNTER"])\n'
                'mode = os.environ["HOOK_MODE"]\n'
                'orig_copy = shutil.copyfile\n'
                'def _write_wal_child(tag):\n'
                '    pin = sqlite3.connect(str(db_path))\n'
                '    try:\n'
                '        pin.execute("BEGIN")\n'
                '        pin.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()\n'
                '        w = sqlite3.connect(str(db_path))\n'
                '        try:\n'
                '            w.execute(\n'
                '                "INSERT OR REPLACE INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)",\n'
                '                (os.environ["HOOK_CHILD_SID"], "child-" + tag, os.environ["HOOK_PARENT_SID"], 1, json.dumps([pathlib.Path(os.environ["HOOK_REPO"]).as_uri()])),\n'
                '            )\n'
                '            w.commit()\n'
                '        finally:\n'
                '            w.close()\n'
                '        wal_bytes = wal_path.read_bytes()\n'
                '    finally:\n'
                '        pin.close()\n'
                '    wal_path.write_bytes(wal_bytes)\n'
                'def patched_copy(src, dst, *args, **kwargs):\n'
                '    res = orig_copy(src, dst, *args, **kwargs)\n'
                '    if pathlib.Path(src) == db_path:\n'
                '        n = int(counter_path.read_text()) if counter_path.exists() else 0\n'
                '        if mode == "once" and n == 0:\n'
                '            assert not wal_path.exists(), "expected -wal initially absent"\n'
                '            counter_path.write_text("1")\n'
                '            _write_wal_child("once")\n'
                '        elif mode == "always":\n'
                '            counter_path.write_text(str(n + 1))\n'
                '            _write_wal_child(str(n + 1))\n'
                '    return res\n'
                'shutil.copyfile = patched_copy\n',
                encoding='utf-8',
            )

            # Sub-case A: WAL is initially absent and created right after snapshot copies .db
            env_a = self._cli_env(home, kit_home, mem_home)
            env_a.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_DB_PATH': str(db_path),
                'HOOK_COUNTER': str(counter_file),
                'HOOK_MODE': 'once',
                'HOOK_CHILD_SID': child_sid,
                'HOOK_PARENT_SID': parent_sid,
                'HOOK_REPO': repo_resolved,
            })
            res_a = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', child_sid, '--project', str(repo), '--json'],
                env=env_a, capture_output=True, text=True,
            )
            self.assertEqual(res_a.returncode, 1, msg=(res_a.stdout, res_a.stderr))
            self.assertIn('is a subagent session', (res_a.stdout + res_a.stderr))
            self.assertEqual(counter_file.read_text(), '1')
            db_a = paths.project_db_path(repo_resolved, env=env_a, ensure=False)
            if db_a.exists():
                conn_a = sqlite3.connect(str(db_a))
                try:
                    self.assertEqual(conn_a.execute('SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,)).fetchone()[0], 0)
                finally:
                    conn_a.close()

            # Sub-case B: persistent WAL creation/mutation on every attempt fails closed
            _reset_wal_absent_db()
            counter_file.unlink(missing_ok=True)
            mem_home_b = base / 'mem-store-b'
            env_b = self._cli_env(home, kit_home, mem_home_b)
            env_b.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_DB_PATH': str(db_path),
                'HOOK_COUNTER': str(counter_file),
                'HOOK_MODE': 'always',
                'HOOK_CHILD_SID': child_sid,
                'HOOK_PARENT_SID': parent_sid,
                'HOOK_REPO': repo_resolved,
            })
            res_b = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', child_sid, '--project', str(repo), '--json'],
                env=env_b, capture_output=True, text=True,
            )
            self.assertEqual(res_b.returncode, 0, msg=(res_b.stdout, res_b.stderr))
            stats_b = json.loads(res_b.stdout)['agy']
            self.assertGreaterEqual(stats_b.get('files_unreadable', 0), 1, msg=stats_b)
            self.assertEqual(stats_b.get('operator_messages_added', 0), 0, msg=stats_b)
            self.assertGreaterEqual(int(counter_file.read_text()), agy_reader._SNAPSHOT_ATTEMPTS)
            db_b = paths.project_db_path(repo_resolved, env=env_b, ensure=False)
            if db_b.exists():
                conn_b = sqlite3.connect(str(db_b))
                try:
                    self.assertEqual(conn_b.execute('SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,)).fetchone()[0], 0)
                finally:
                    conn_b.close()

    def test_agy_reader_cli_refuses_child_published_after_second_wal_check(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_resolved = str(repo.resolve())
            parent_sid = 'pub-after-wal-parent'
            child_sid = 'pub-after-wal-child'
            child_prompt = 'ChildPublishedAfterSecondWalCheck'
            t0_ms = int(datetime.datetime(2026, 6, 5, 2, 15, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            db_path = agy_home / 'conversation_summaries.db'
            wal_file = Path(str(db_path) + '-wal')
            shm_file = Path(str(db_path) + '-shm')

            def _seed_wal_present_no_child():
                db_path.unlink(missing_ok=True)
                wal_file.unlink(missing_ok=True)
                shm_file.unlink(missing_ok=True)
                c = sqlite3.connect(str(db_path), isolation_level=None)
                try:
                    c.execute('PRAGMA journal_mode=WAL')
                    c.execute("""
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """)
                    c.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                finally:
                    c.close()
                pin = sqlite3.connect(str(db_path))
                try:
                    pin.execute('BEGIN')
                    pin.execute('SELECT COUNT(*) FROM conversation_summaries').fetchone()
                    w = sqlite3.connect(str(db_path))
                    try:
                        w.execute(
                            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                            (parent_sid, 'parent', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                        )
                        w.commit()
                    finally:
                        w.close()
                    wal_bytes = wal_file.read_bytes()
                finally:
                    pin.close()
                wal_file.write_bytes(wal_bytes)
                shm_file.unlink(missing_ok=True)

            _seed_wal_present_no_child()
            _write_transcript(
                agy_home,
                parent_sid,
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T02:15:00Z',
                        'content': '<USER_REQUEST>\nParentPrompt\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T02:15:05Z', 'content': 'ParentAnswer',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': child_prompt, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': child_sid}) + '\n',
                encoding='utf-8',
            )
            child_tpath = agy_home / 'brain' / child_sid / '.system_generated' / 'logs' / 'transcript_full.jsonl'
            self.assertFalse(child_tpath.exists())

            shared_dir = str(Path(__file__).resolve().parents[1] / 'shared')
            counter_file = base / 'wal_check_counter.txt'
            (hook_dir / 'sitecustomize.py').write_text(
                'import json, os, pathlib, sqlite3, sys\n'
                'shared_dir = os.environ["HOOK_SHARED_DIR"]\n'
                'if shared_dir not in sys.path:\n'
                '    sys.path.insert(0, shared_dir)\n'
                'from memory import agy_reader\n'
                'db_path = pathlib.Path(os.environ["HOOK_DB_PATH"])\n'
                'wal_path = pathlib.Path(str(db_path) + "-wal")\n'
                'child_tpath = pathlib.Path(os.environ["HOOK_CHILD_TPATH"])\n'
                'counter_path = pathlib.Path(os.environ["HOOK_COUNTER"])\n'
                'orig_opt = agy_reader._read_optional_owned_regular_sha256\n'
                'patched_pins = []\n'
                'def patched_opt(path, label):\n'
                '    res = orig_opt(path, label)\n'
                '    if pathlib.Path(path) == wal_path:\n'
                '        n = (int(counter_path.read_text()) if counter_path.exists() else 0) + 1\n'
                '        counter_path.write_text(str(n))\n'
                '        if n == 2:\n'
                '            pin = sqlite3.connect(str(db_path))\n'
                '            patched_pins.append(pin)\n'
                '            pin.execute("BEGIN")\n'
                '            pin.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()\n'
                '            w = sqlite3.connect(str(db_path))\n'
                '            try:\n'
                '                w.execute(\n'
                '                    "INSERT OR REPLACE INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)",\n'
                '                    (os.environ["HOOK_CHILD_SID"], "child", os.environ["HOOK_PARENT_SID"], 1, json.dumps([pathlib.Path(os.environ["HOOK_REPO"]).as_uri()])),\n'
                '                )\n'
                '                w.commit()\n'
                '            finally:\n'
                '                w.close()\n'
                '            child_tpath.parent.mkdir(parents=True, exist_ok=True)\n'
                '            child_tpath.write_text(\n'
                '                json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2026-06-05T02:16:00Z", "content": f"<USER_REQUEST>\\n{os.environ[\'HOOK_CHILD_PROMPT\']}\\n</USER_REQUEST>"}) + "\\n"\n'
                '                + json.dumps({"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "model": "gemini-test", "created_at": "2026-06-05T02:16:05Z", "content": "ChildAnswer"}) + "\\n",\n'
                '                encoding="utf-8",\n'
                '            )\n'
                '    return res\n'
                'agy_reader._read_optional_owned_regular_sha256 = patched_opt\n',
                encoding='utf-8',
            )

            # Case 1: transcript absent at resolve_session_file stat, published right after second WAL check
            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_SHARED_DIR': shared_dir,
                'HOOK_DB_PATH': str(db_path),
                'HOOK_CHILD_TPATH': str(child_tpath),
                'HOOK_COUNTER': str(counter_file),
                'HOOK_CHILD_SID': child_sid,
                'HOOK_PARENT_SID': parent_sid,
                'HOOK_REPO': repo_resolved,
                'HOOK_CHILD_PROMPT': child_prompt,
            })
            res1 = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', child_sid, '--project', str(repo), '--json'],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res1.returncode, 0, msg=(res1.stdout, res1.stderr))
            self.assertGreaterEqual(int(counter_file.read_text()), 2)
            stats1 = json.loads(res1.stdout)['agy']
            self.assertEqual(stats1.get('operator_messages_added', 0), 0, msg=stats1)
            self.assertEqual(stats1.get('files_unreadable', 0), 1, msg=stats1)
            self.assertTrue(child_tpath.exists())
            db_proj = paths.project_db_path(repo_resolved, env=env, ensure=False)
            if db_proj.exists():
                conn_p = sqlite3.connect(str(db_proj))
                try:
                    self.assertEqual(conn_p.execute('SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,)).fetchone()[0], 0)
                finally:
                    conn_p.close()

            # Follow-up run now that both metadata & transcript exist refuses child outright
            res1_follow = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', child_sid, '--project', str(repo), '--json'],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res1_follow.returncode, 1, msg=(res1_follow.stdout, res1_follow.stderr))
            self.assertIn('is a subagent session', (res1_follow.stdout + res1_follow.stderr))

            # Case 2: child transcript ALREADY exists when resolve_session_file starts, metadata commits right after resolve_session_file's second WAL check (read_session catches it)
            _seed_wal_present_no_child()
            counter_file.unlink(missing_ok=True)
            mem_home2 = base / 'mem-store-2'
            env2 = self._cli_env(home, kit_home, mem_home2)
            env2.update(env)
            env2['MRCALL_KIT_MEMORY_HOME'] = str(mem_home2)
            res2 = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', child_sid, '--project', str(repo), '--json'],
                env=env2, capture_output=True, text=True,
            )
            self.assertEqual(res2.returncode, 0, msg=(res2.stdout, res2.stderr))
            stats2 = json.loads(res2.stdout)['agy']
            self.assertEqual(stats2.get('operator_messages_added', 0), 0, msg=stats2)
            self.assertEqual(stats2.get('files_unreadable', 0), 1, msg=stats2)
            db_proj2 = paths.project_db_path(repo_resolved, env=env2, ensure=False)
            if db_proj2.exists():
                conn_p2 = sqlite3.connect(str(db_proj2))
                try:
                    self.assertEqual(conn_p2.execute('SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,)).fetchone()[0], 0)
                finally:
                    conn_p2.close()

    def test_agy_reader_cli_records_unreadable_finding_when_no_writable_tmpdir(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            ro_tmp = base / 'unwritable-tmp'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)
            ro_tmp.mkdir(parents=True)
            ro_tmp.chmod(0o500)
            try:
                repo = base / 'repo'
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                repo_resolved = str(repo.resolve())
                root_sid = 'no-tmpdir-root'
                root_prompt = 'StableNoWalPromptTmpdirTest'
                t0_ms = int(datetime.datetime(2026, 6, 5, 2, 30, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

                _init_summaries_db(
                    agy_home,
                    [(root_sid, 'stable root', '', 0, json.dumps([Path(repo_resolved).as_uri()]))],
                )
                db_path = agy_home / 'conversation_summaries.db'
                self.assertFalse(Path(str(db_path) + '-wal').exists())
                _write_transcript(
                    agy_home,
                    root_sid,
                    [
                        {
                            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                            'created_at': '2026-06-05T02:30:00Z',
                            'content': f'<USER_REQUEST>\n{root_prompt}\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-test', 'created_at': '2026-06-05T02:30:05Z', 'content': 'RootAnswer',
                        },
                    ],
                )
                (agy_home / 'history.jsonl').write_text(
                    json.dumps({'display': root_prompt, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': root_sid}) + '\n',
                    encoding='utf-8',
                )

                (hook_dir / 'sitecustomize.py').write_text(
                    'import os, tempfile\n'
                    'ro = os.environ["HOOK_RO_TMP"]\n'
                    'tempfile.tempdir = None\n'
                    'tempfile._candidate_tempdir_list = lambda: [ro]\n',
                    encoding='utf-8',
                )

                env_hook = self._cli_env(home, kit_home, mem_home)
                env_hook.update({
                    'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                    'CODEX_HOME': str(home / '.codex'),
                    'XDG_DATA_HOME': str(home / '.local' / 'share'),
                    'PYTHONPATH': str(hook_dir),
                    'HOOK_RO_TMP': str(ro_tmp),
                })

                # Session import records files_unreadable=1 and a catalog finding without aborting
                res_sess = subprocess.run(
                    [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', root_sid, '--project', str(repo), '--json'],
                    env=env_hook, capture_output=True, text=True,
                )
                self.assertEqual(res_sess.returncode, 0, msg=(res_sess.stdout, res_sess.stderr))
                stats_sess = json.loads(res_sess.stdout)['agy']
                self.assertEqual(stats_sess.get('files_unreadable', 0), 1, msg=stats_sess)
                self.assertEqual(stats_sess.get('operator_messages_added', 0), 0, msg=stats_sess)
                cat = store.open_catalog_db(env_hook)
                try:
                    findings = cat.execute("SELECT client, path, kind, detail FROM findings WHERE client='agy'").fetchall()
                finally:
                    cat.close()
                self.assertGreaterEqual(len(findings), 1, msg=findings)
                self.assertTrue(any(f[2] == 'unreadable' and 'conversation_summaries.db' in f[1] and 'temporary directory' in f[3].lower() for f in findings), msg=findings)

                # Project import on a fresh store also records files_unreadable=1 and finding
                mem_home_proj = base / 'mem-store-proj'
                env_proj = self._cli_env(home, kit_home, mem_home_proj)
                env_proj.update({
                    'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                    'CODEX_HOME': str(home / '.codex'),
                    'XDG_DATA_HOME': str(home / '.local' / 'share'),
                    'PYTHONPATH': str(hook_dir),
                    'HOOK_RO_TMP': str(ro_tmp),
                })
                res_proj = subprocess.run(
                    [sys.executable, str(recall_cli), 'import', '--project', str(repo), '--json'],
                    env=env_proj, capture_output=True, text=True,
                )
                self.assertEqual(res_proj.returncode, 0, msg=(res_proj.stdout, res_proj.stderr))
                stats_proj = json.loads(res_proj.stdout)['agy']
                self.assertEqual(stats_proj.get('files_unreadable', 0), 1, msg=stats_proj)
                cat_proj = store.open_catalog_db(env_proj)
                try:
                    findings_proj = cat_proj.execute("SELECT client, path, kind, detail FROM findings WHERE client='agy'").fetchall()
                finally:
                    cat_proj.close()
                self.assertTrue(any(f[2] == 'unreadable' and 'conversation_summaries.db' in f[1] and 'temporary directory' in f[3].lower() for f in findings_proj), msg=findings_proj)

                # Once TMPDIR is writable again, import succeeds cleanly
                env_clean = self._cli_env(home, kit_home, mem_home)
                env_clean.update({
                    'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                    'CODEX_HOME': str(home / '.codex'),
                    'XDG_DATA_HOME': str(home / '.local' / 'share'),
                })
                res_ok = subprocess.run(
                    [sys.executable, str(recall_cli), 'import', '--client', 'agy', '--session', root_sid, '--project', str(repo), '--json'],
                    env=env_clean, capture_output=True, text=True,
                )
                self.assertEqual(res_ok.returncode, 0, msg=(res_ok.stdout, res_ok.stderr))
                stats_ok = json.loads(res_ok.stdout)['agy']
                self.assertEqual(stats_ok.get('files_unreadable', 0), 0, msg=stats_ok)
                self.assertEqual(stats_ok.get('operator_messages_added', 0), 1, msg=stats_ok)
            finally:
                ro_tmp.chmod(0o755)

    def test_agy_reader_cli_history_recovery_fails_closed_when_summaries_db_vanishes(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_resolved = str(repo.resolve())
            parent_sid = 'vanish-parent'
            child_sid = 'vanish-child'
            parent_prompt = 'VanishParentPrompt'
            child_prompt = 'VanishChildMustNeverEnterHistory'
            t0_ms = int(datetime.datetime(2026, 6, 5, 3, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            _init_summaries_db(
                agy_home,
                [
                    (parent_sid, 'parent', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                    (child_sid, 'child', parent_sid, 1, json.dumps([Path(repo_resolved).as_uri()])),
                ],
            )
            _write_transcript(
                agy_home,
                parent_sid,
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T03:00:00Z',
                        'content': f'<USER_REQUEST>\n{parent_prompt}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T03:00:05Z', 'content': 'ParentAnswer',
                    },
                ],
            )
            _write_transcript(
                agy_home,
                child_sid,
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T03:01:00Z',
                        'content': f'<USER_REQUEST>\n{child_prompt}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T03:01:05Z', 'content': 'ChildAnswer',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                '\n'.join([
                    json.dumps({'display': parent_prompt, 'timestamp': t0_ms, 'workspace': repo_resolved, 'conversationId': parent_sid}),
                    json.dumps({'display': child_prompt, 'timestamp': t0_ms + 60000, 'workspace': repo_resolved, 'conversationId': child_sid}),
                ]) + '\n',
                encoding='utf-8',
            )

            db_path = agy_home / 'conversation_summaries.db'
            db_bak = base / 'conversation_summaries.db.bak'
            shared_dir = str(Path(__file__).resolve().parents[1] / 'shared')
            trigger_flag = base / 'vanished.flag'
            (hook_dir / 'sitecustomize.py').write_text(
                'import os, pathlib, sys, traceback\n'
                'shared_dir = os.environ["HOOK_SHARED_DIR"]\n'
                'if shared_dir not in sys.path:\n'
                '    sys.path.insert(0, shared_dir)\n'
                'from memory import agy_reader\n'
                'db_path = pathlib.Path(os.environ["HOOK_DB_PATH"])\n'
                'db_bak = pathlib.Path(os.environ["HOOK_DB_BAK"])\n'
                'flag = pathlib.Path(os.environ["HOOK_FLAG"])\n'
                'orig_connect = agy_reader._connect_summaries_ro\n'
                'def patched_connect(path):\n'
                '    if not flag.exists() and any(f.name == "excluded_sessions" for f in traceback.extract_stack()):\n'
                '        flag.write_text("1")\n'
                '        if db_path.exists():\n'
                '            db_path.replace(db_bak)\n'
                '    return orig_connect(path)\n'
                'agy_reader._connect_summaries_ro = patched_connect\n',
                encoding='utf-8',
            )

            env_hook = self._cli_env(home, kit_home, mem_home)
            env_hook.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_SHARED_DIR': shared_dir,
                'HOOK_DB_PATH': str(db_path),
                'HOOK_DB_BAK': str(db_bak),
                'HOOK_FLAG': str(trigger_flag),
            })
            res1 = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--project', str(repo), '--json'],
                env=env_hook, capture_output=True, text=True,
            )
            self.assertEqual(res1.returncode, 0, msg=(res1.stdout, res1.stderr))
            self.assertTrue(trigger_flag.exists())
            stats1 = json.loads(res1.stdout)['agy']
            self.assertEqual(stats1.get('history_only', {}).get('messages_added', 0), 0, msg=stats1)
            self.assertEqual(stats1.get('operator_messages_added', 0), 1, msg=stats1)

            # Restore summaries DB and re-run without hook: child still has zero rows
            if db_bak.exists():
                db_bak.replace(db_path)
            env_clean = self._cli_env(home, kit_home, mem_home)
            env_clean.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            res2 = subprocess.run(
                [sys.executable, str(recall_cli), 'import', '--project', str(repo), '--json'],
                env=env_clean, capture_output=True, text=True,
            )
            self.assertEqual(res2.returncode, 0, msg=(res2.stdout, res2.stderr))

            db_proj = paths.project_db_path(repo_resolved, env=env_clean, ensure=False)
            conn_p = sqlite3.connect(str(db_proj))
            try:
                rows = conn_p.execute('SELECT session_id, text, origin FROM messages').fetchall()
            finally:
                conn_p.close()
            self.assertEqual([(r[0], r[1]) for r in rows], [(parent_sid, parent_prompt)])

    def test_agy_reader_cli_startup_makes_progress_with_delayed_lstat_while_excluding_child(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_resolved = str(repo.resolve())
            t0_ms = int(datetime.datetime(2026, 6, 5, 3, 20, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            rows = [('00-child', 'child', '01-root', 1, json.dumps([Path(repo_resolved).as_uri()]))]
            hist_lines = [
                json.dumps({
                    'display': 'StartupDelayedChildPrompt',
                    'timestamp': t0_ms,
                    'workspace': repo_resolved,
                    'conversationId': '00-child',
                })
            ]
            _write_transcript(
                agy_home,
                '00-child',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T03:20:00Z',
                        'content': '<USER_REQUEST>\nStartupDelayedChildPrompt\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T03:20:05Z', 'content': 'ChildAnswer',
                    },
                ],
            )
            for i in range(1, 11):
                sid = f'{i:02d}-root'
                prompt = f'StartupDelayedRootPrompt-{i:02d}'
                rows.append((sid, f'root-{i:02d}', '', 0, json.dumps([Path(repo_resolved).as_uri()])))
                ts = datetime.datetime(2026, 6, 5, 3, 20 + i, 0, tzinfo=datetime.timezone.utc)
                hist_lines.append(
                    json.dumps({
                        'display': prompt,
                        'timestamp': int(ts.timestamp() * 1000),
                        'workspace': repo_resolved,
                        'conversationId': sid,
                    })
                )
                _write_transcript(
                    agy_home,
                    sid,
                    [
                        {
                            'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                            'created_at': ts.strftime('%Y-%m-%dT%H:%M:%SZ'),
                            'content': f'<USER_REQUEST>\n{prompt}\n</USER_REQUEST>',
                        },
                        {
                            'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                            'model': 'gemini-test',
                            'created_at': (ts + datetime.timedelta(seconds=5)).strftime('%Y-%m-%dT%H:%M:%SZ'),
                            'content': f'RootAnswer-{i:02d}',
                        },
                    ],
                )
            _init_summaries_db(agy_home, rows)
            (agy_home / 'history.jsonl').write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')

            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            # Initialize empty registered project store so `recall slice startup` performs bounded top-up
            cat, pdb = store.prepare_project_store(repo_resolved, env=env)
            pdb.close()
            cat.close()

            (hook_dir / 'sitecustomize.py').write_text(
                'import pathlib, time\n'
                'orig_lstat = pathlib.Path.lstat\n'
                'def slow_lstat(self, *args, **kwargs):\n'
                '    if self.name == "transcript_full.jsonl":\n'
                '        time.sleep(0.22)\n'
                '    return orig_lstat(self, *args, **kwargs)\n'
                'pathlib.Path.lstat = slow_lstat\n',
                encoding='utf-8',
            )

            env_slow = dict(env)
            env_slow['PYTHONPATH'] = str(hook_dir)
            db_proj = paths.project_db_path(repo_resolved, env=env, ensure=False)

            counts = []
            expected_roots = {f'{i:02d}-root' for i in range(1, 11)}
            sids = []
            for _step in range(7):
                run = subprocess.run(
                    [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                    env=env_slow, capture_output=True, text=True,
                )
                self.assertEqual(run.returncode, 0, msg=(run.stdout, run.stderr))
                payload = json.loads(run.stdout)
                conn_step = sqlite3.connect(str(db_proj))
                try:
                    sids = [r[0] for r in conn_step.execute('SELECT session_id FROM messages ORDER BY session_id').fetchall()]
                finally:
                    conn_step.close()
                self.assertNotIn('00-child', sids)
                counts.append(len(sids))
                if not counts[:-1]:
                    self.assertTrue(payload.get('import_incomplete'), msg=payload)
                if len(sids) == 10:
                    break

            self.assertGreater(counts[0], 0, msg=('first bounded startup call must make progress', counts))
            self.assertLess(counts[0], 10, msg=('expected bounded first call under 220ms delay', counts))
            if len(counts) >= 2:
                self.assertGreater(counts[1], counts[0], msg=('expected forward progress on second call', counts))
            self.assertEqual(len(sids), 10, msg=('expected all 10 roots imported across bounded startup calls', counts, sids))
            self.assertEqual(set(sids), expected_roots)
            self.assertFalse((agy_home / 'agy-discovery-cursor.json').exists())
            self.assertFalse(list(agy_home.glob('*cursor*')))
            self.assertTrue(list(mem_home.glob('.agy-discovery-cursor-*.json')))

    def test_agy_reader_cli_alternating_projects_startup_progress_with_delayed_lstat(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)

            repo_a = base / 'repo_a'
            repo_b = base / 'repo_b'
            for repo in (repo_a, repo_b):
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_a_res = str(repo_a.resolve())
            repo_b_res = str(repo_b.resolve())

            sid_b = '01-sess-b'
            sid_a = '02-sess-a'
            prompt_b = 'AlternatingPromptRepoB'
            prompt_a = 'AlternatingPromptRepoA'
            t0_ms = int(datetime.datetime(2026, 6, 5, 4, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            _init_summaries_db(
                agy_home,
                [
                    (sid_b, 'repo b session', '', 0, json.dumps([Path(repo_b_res).as_uri()])),
                    (sid_a, 'repo a session', '', 0, json.dumps([Path(repo_a_res).as_uri()])),
                ],
            )
            _write_transcript(
                agy_home,
                sid_b,
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:00:00Z',
                        'content': f'<USER_REQUEST>\n{prompt_b}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:00:05Z', 'content': 'AnswerB',
                    },
                ],
            )
            _write_transcript(
                agy_home,
                sid_a,
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:01:00Z',
                        'content': f'<USER_REQUEST>\n{prompt_a}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:01:05Z', 'content': 'AnswerA',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                '\n'.join([
                    json.dumps({'display': prompt_b, 'timestamp': t0_ms, 'workspace': repo_b_res, 'conversationId': sid_b}),
                    json.dumps({'display': prompt_a, 'timestamp': t0_ms + 60000, 'workspace': repo_a_res, 'conversationId': sid_a}),
                ]) + '\n',
                encoding='utf-8',
            )

            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            for root_res in (repo_a_res, repo_b_res):
                cat, pdb = store.prepare_project_store(root_res, env=env)
                pdb.close()
                cat.close()

            (hook_dir / 'sitecustomize.py').write_text(
                'import pathlib, time, traceback\n'
                'orig_lstat = pathlib.Path.lstat\n'
                'def slow_lstat(self, *args, **kwargs):\n'
                '    if self.name == "transcript_full.jsonl" and any(f.name == "discover_session_files" for f in traceback.extract_stack()):\n'
                '        time.sleep(0.82)\n'
                '    return orig_lstat(self, *args, **kwargs)\n'
                'pathlib.Path.lstat = slow_lstat\n',
                encoding='utf-8',
            )
            env_slow = dict(env)
            env_slow['PYTHONPATH'] = str(hook_dir)

            db_a = paths.project_db_path(repo_a_res, env=env, ensure=False)
            db_b = paths.project_db_path(repo_b_res, env=env, ensure=False)
            texts_a, texts_b = set(), set()
            for step in range(6):
                target_repo = repo_a if step % 2 == 0 else repo_b
                res = subprocess.run(
                    [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(target_repo)],
                    env=env_slow, capture_output=True, text=True,
                )
                self.assertEqual(res.returncode, 0, msg=(step, res.stdout, res.stderr))
                ca = sqlite3.connect(str(db_a))
                cb = sqlite3.connect(str(db_b))
                try:
                    texts_a = {r[0] for r in ca.execute('SELECT text FROM messages').fetchall()}
                    texts_b = {r[0] for r in cb.execute('SELECT text FROM messages').fetchall()}
                finally:
                    ca.close()
                    cb.close()
                if prompt_a in texts_a and prompt_b in texts_b:
                    break

            self.assertEqual(texts_a, {prompt_a})
            self.assertEqual(texts_b, {prompt_b})
            self.assertFalse(list(agy_home.glob('*cursor*')))

    def test_agy_reader_cli_missing_transcripts_and_partial_retry_under_bounded_startup(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            # Part A: two directories missing transcript_full.jsonl with 820ms discovery lstat delay must not starve valid third session
            home_a = base / 'home_a'
            agy_a = home_a / '.gemini' / 'antigravity-cli'
            kit_a = home_a / '.config' / 'mrcall-ai-kit'
            mem_a = base / 'mem_a'
            hook_a = base / 'hook_a'
            agy_a.mkdir(parents=True)
            kit_a.mkdir(parents=True)
            hook_a.mkdir(parents=True)
            repo_a = base / 'repo_a'
            subprocess.run(['git', 'init', '-q', str(repo_a)], check=True)
            repo_a_res = str(repo_a.resolve())
            t0_ms = int(datetime.datetime(2026, 6, 5, 4, 15, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            _init_summaries_db(
                agy_a,
                [
                    ('00-child', 'child', '03-valid', 1, json.dumps([Path(repo_a_res).as_uri()])),
                    ('03-valid', 'valid', '', 0, json.dumps([Path(repo_a_res).as_uri()])),
                ],
            )
            for empty_sid in ('01-empty', '02-empty'):
                (agy_a / 'brain' / empty_sid / '.system_generated' / 'logs').mkdir(parents=True)
            _write_transcript(
                agy_a,
                '00-child',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:15:00Z',
                        'content': '<USER_REQUEST>\nChildMissingTranscriptCase\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:15:05Z', 'content': 'ChildAnswer',
                    },
                ],
            )
            valid_prompt = 'ValidAfterMissingTranscripts'
            _write_transcript(
                agy_a,
                '03-valid',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:16:00Z',
                        'content': f'<USER_REQUEST>\n{valid_prompt}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:16:05Z', 'content': 'ValidAnswer',
                    },
                ],
            )
            (agy_a / 'history.jsonl').write_text(
                '\n'.join([
                    json.dumps({'display': 'ChildMissingTranscriptCase', 'timestamp': t0_ms, 'workspace': repo_a_res, 'conversationId': '00-child'}),
                    json.dumps({'display': valid_prompt, 'timestamp': t0_ms + 60000, 'workspace': repo_a_res, 'conversationId': '03-valid'}),
                ]) + '\n',
                encoding='utf-8',
            )
            env_a = self._cli_env(home_a, kit_a, mem_a)
            env_a.update({
                'CLAUDE_CONFIG_DIR': str(home_a / '.claude'),
                'CODEX_HOME': str(home_a / '.codex'),
                'XDG_DATA_HOME': str(home_a / '.local' / 'share'),
            })
            cat_a, pdb_a = store.prepare_project_store(repo_a_res, env=env_a)
            pdb_a.close()
            cat_a.close()
            (hook_a / 'sitecustomize.py').write_text(
                'import pathlib, time, traceback\n'
                'orig_lstat = pathlib.Path.lstat\n'
                'def slow_lstat(self, *args, **kwargs):\n'
                '    if self.name == "transcript_full.jsonl" and any(f.name == "discover_session_files" for f in traceback.extract_stack()):\n'
                '        time.sleep(0.82)\n'
                '    return orig_lstat(self, *args, **kwargs)\n'
                'pathlib.Path.lstat = slow_lstat\n',
                encoding='utf-8',
            )
            env_a_slow = dict(env_a, PYTHONPATH=str(hook_a))
            db_a = paths.project_db_path(repo_a_res, env=env_a, ensure=False)
            seen_a = set()
            for step in range(4):
                res = subprocess.run(
                    [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo_a)],
                    env=env_a_slow, capture_output=True, text=True,
                )
                self.assertEqual(res.returncode, 0, msg=(step, res.stdout, res.stderr))
                ca = sqlite3.connect(str(db_a))
                try:
                    seen_a = {r[0] for r in ca.execute('SELECT text FROM messages').fetchall()}
                finally:
                    ca.close()
                if valid_prompt in seen_a:
                    break
            self.assertEqual(seen_a, {valid_prompt})

            # Part B: a partial mid-file import retains retry across bounded startup calls without getting skipped by the cursor
            home_b = base / 'home_b'
            agy_b = home_b / '.gemini' / 'antigravity-cli'
            kit_b = home_b / '.config' / 'mrcall-ai-kit'
            mem_b = base / 'mem_b'
            hook_b = base / 'hook_b'
            agy_b.mkdir(parents=True)
            kit_b.mkdir(parents=True)
            hook_b.mkdir(parents=True)
            repo_b = base / 'repo_b'
            subprocess.run(['git', 'init', '-q', str(repo_b)], check=True)
            repo_b_res = str(repo_b.resolve())
            (agy_b / 'brain' / '01-empty' / '.system_generated' / 'logs').mkdir(parents=True)
            _init_summaries_db(
                agy_b,
                [
                    ('02-partial', 'partial', '', 0, json.dumps([Path(repo_b_res).as_uri()])),
                    ('03-after', 'after', '', 0, json.dumps([Path(repo_b_res).as_uri()])),
                ],
            )
            partial_steps = []
            partial_hist = []
            for k in range(6):
                pt = f'PartialPrompt-{k}'
                ts_k = datetime.datetime(2026, 6, 5, 4, 20, k * 10, tzinfo=datetime.timezone.utc)
                partial_steps.append({
                    'step_index': k * 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': ts_k.strftime('%Y-%m-%dT%H:%M:%SZ'),
                    'content': f'<USER_REQUEST>\n{pt}\n</USER_REQUEST>',
                })
                partial_steps.append({
                    'step_index': k * 2 + 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-test',
                    'created_at': (ts_k + datetime.timedelta(seconds=3)).strftime('%Y-%m-%dT%H:%M:%SZ'),
                    'content': f'PartialAns-{k}',
                })
                partial_hist.append(json.dumps({
                    'display': pt, 'timestamp': int(ts_k.timestamp() * 1000),
                    'workspace': repo_b_res, 'conversationId': '02-partial',
                }))
            _write_transcript(agy_b, '02-partial', partial_steps)
            _write_transcript(
                agy_b,
                '03-after',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:22:00Z',
                        'content': '<USER_REQUEST>\nAfterPartialPrompt\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:22:05Z', 'content': 'AfterAns',
                    },
                ],
            )
            partial_hist.append(json.dumps({
                'display': 'AfterPartialPrompt',
                'timestamp': int(datetime.datetime(2026, 6, 5, 4, 22, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000),
                'workspace': repo_b_res,
                'conversationId': '03-after',
            }))
            (agy_b / 'history.jsonl').write_text('\n'.join(partial_hist) + '\n', encoding='utf-8')
            env_b = self._cli_env(home_b, kit_b, mem_b)
            env_b.update({
                'CLAUDE_CONFIG_DIR': str(home_b / '.claude'),
                'CODEX_HOME': str(home_b / '.codex'),
                'XDG_DATA_HOME': str(home_b / '.local' / 'share'),
            })
            cat_b, pdb_b = store.prepare_project_store(repo_b_res, env=env_b)
            pdb_b.close()
            cat_b.close()
            shared_dir = str(Path(__file__).resolve().parents[1] / 'shared')
            # Force first read_session call of 02-partial to return incomplete=True after scanning 2 turns
            partial_flag = base / 'partial_once.flag'
            (hook_b / 'sitecustomize.py').write_text(
                'import os, pathlib, sys\n'
                'sd = os.environ["HOOK_SHARED_DIR"]\n'
                'if sd not in sys.path:\n'
                '    sys.path.insert(0, sd)\n'
                'from memory import agy_reader\n'
                'flag = pathlib.Path(os.environ["HOOK_FLAG"])\n'
                'orig_read = agy_reader.read_session\n'
                'def cut_once_read(entry, cursor, deadline=None, handle=None):\n'
                '    if entry.session_id == "02-partial" and not flag.exists():\n'
                '        flag.write_text("1")\n'
                '        res = orig_read(entry, cursor, deadline=deadline, handle=handle)\n'
                '        # Re-read only first 4 records by patching time/deadline or slicing cursor:\n'
                '        return agy_reader.ScanResult(\n'
                '            res.cursor if len(res.messages) <= 2 else {**res.cursor, "offset": 0, "line_number": 0, "turn_idx": 0, "open_turn": None, "consumed_hist": []},\n'
                '            res.messages[:2], res.turns[:2], res.compactions, res.findings, True,\n'
                '        )\n'
                '    return orig_read(entry, cursor, deadline=deadline, handle=handle)\n'
                'agy_reader.read_session = cut_once_read\n',
                encoding='utf-8',
            )
            env_b_hook = dict(env_b, PYTHONPATH=str(hook_b), HOOK_SHARED_DIR=shared_dir, HOOK_FLAG=str(partial_flag))
            db_b = paths.project_db_path(repo_b_res, env=env_b, ensure=False)

            r1 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo_b)],
                env=env_b_hook, capture_output=True, text=True,
            )
            self.assertEqual(r1.returncode, 0, msg=(r1.stdout, r1.stderr))
            self.assertTrue(json.loads(r1.stdout).get('import_incomplete'), msg=r1.stdout)
            cb1 = sqlite3.connect(str(db_b))
            try:
                texts1 = {r[0] for r in cb1.execute('SELECT text FROM messages').fetchall()}
            finally:
                cb1.close()
            self.assertEqual(texts1, {'PartialPrompt-0', 'PartialPrompt-1'})

            r2 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo_b)],
                env=env_b_hook, capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, msg=(r2.stdout, r2.stderr))
            self.assertFalse(json.loads(r2.stdout).get('import_incomplete'), msg=r2.stdout)
            cb2 = sqlite3.connect(str(db_b))
            try:
                texts2 = {r[0] for r in cb2.execute('SELECT text FROM messages').fetchall()}
            finally:
                cb2.close()
            self.assertEqual(texts2, {f'PartialPrompt-{k}' for k in range(6)} | {'AfterPartialPrompt'})

    def test_agy_reader_cli_unattributed_partial_eof_unblocks_startup_and_recovers_later_metadata(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_res = str(repo.resolve())
            t0_ms = int(datetime.datetime(2026, 6, 5, 4, 35, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            _init_summaries_db(
                agy_home,
                [
                    ('01-unattr', 'unattr', '', 0, '[]'),
                    ('02-valid', 'valid', '', 0, json.dumps([Path(repo_res).as_uri()])),
                ],
            )
            unattr_p0 = 'UnattrEarlyPrompt'
            unattr_p1 = 'UnattrLatePrompt'
            valid_p = 'ValidAfterUnattrPartial'
            _write_transcript(
                agy_home,
                '01-unattr',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:35:00Z',
                        'content': f'<USER_REQUEST>\n{unattr_p0}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:35:05Z', 'content': 'UnattrAns0',
                    },
                    {
                        'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:35:10Z',
                        'content': f'<USER_REQUEST>\n{unattr_p1}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:35:15Z', 'content': 'UnattrAns1',
                    },
                ],
            )
            _write_transcript(
                agy_home,
                '02-valid',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:36:00Z',
                        'content': f'<USER_REQUEST>\n{valid_p}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:36:05Z', 'content': 'ValidAns',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': valid_p, 'timestamp': t0_ms + 60000, 'workspace': repo_res, 'conversationId': '02-valid'}) + '\n',
                encoding='utf-8',
            )

            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            cat_init, pdb_init = store.prepare_project_store(repo_res, env=env)
            pdb_init.close()
            cat_init.close()

            shared_dir = str(Path(__file__).resolve().parents[1] / 'shared')
            flag = base / 'cut_unattr_once.flag'
            (hook_dir / 'sitecustomize.py').write_text(
                'import os, pathlib, sys\n'
                'sd = os.environ["HOOK_SHARED_DIR"]\n'
                'if sd not in sys.path:\n'
                '    sys.path.insert(0, sd)\n'
                'from memory import agy_reader\n'
                'flag = pathlib.Path(os.environ["HOOK_FLAG"])\n'
                'orig_read = agy_reader.read_session\n'
                'def cut_once(entry, cursor, deadline=None, handle=None):\n'
                '    if entry.session_id == "01-unattr" and not flag.exists():\n'
                '        flag.write_text("1")\n'
                '        res = orig_read(entry, cursor, deadline=deadline, handle=handle)\n'
                '        return agy_reader.ScanResult(\n'
                '            {**res.cursor, "offset": 0, "line_number": 0, "turn_idx": 0, "open_turn": None, "consumed_hist": []},\n'
                '            res.messages[:1], res.turns[:1], res.compactions, res.findings, True,\n'
                '        )\n'
                '    return orig_read(entry, cursor, deadline=deadline, handle=handle)\n'
                'agy_reader.read_session = cut_once\n',
                encoding='utf-8',
            )
            env_cut = dict(env, PYTHONPATH=str(hook_dir), HOOK_SHARED_DIR=shared_dir, HOOK_FLAG=str(flag))

            # Call 1: forced partial cutoff on unattributed 01-unattr leaves status='partial' in catalog
            r1 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env_cut, capture_output=True, text=True,
            )
            self.assertEqual(r1.returncode, 0, msg=(r1.stdout, r1.stderr))
            self.assertTrue(json.loads(r1.stdout).get('import_incomplete'), msg=r1.stdout)
            cat1 = store.open_catalog_db(env)
            try:
                st1 = cat1.execute("SELECT status FROM files WHERE client='agy' AND session_id='01-unattr'").fetchone()
            finally:
                cat1.close()
            self.assertEqual(st1[0], 'partial')

            # Call 2: unmodified startup reaches EOF on 01-unattr, caches EOF 'unrelated' state, and imports 02-valid cleanly
            r2 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, msg=(r2.stdout, r2.stderr))
            self.assertFalse(json.loads(r2.stdout).get('import_incomplete'), msg=r2.stdout)
            cat2 = store.open_catalog_db(env)
            try:
                st2 = cat2.execute("SELECT status, cursor FROM files WHERE client='agy' AND session_id='01-unattr'").fetchone()
            finally:
                cat2.close()
            self.assertIsNotNone(st2)
            self.assertEqual(st2[0], 'unrelated')
            self.assertGreater(json.loads(st2[1]).get('offset', 0), 0)
            db_proj = paths.project_db_path(repo_res, env=env, ensure=False)
            conn2 = sqlite3.connect(str(db_proj))
            try:
                texts2 = {r[0] for r in conn2.execute('SELECT text FROM messages').fetchall()}
            finally:
                conn2.close()
            self.assertEqual(texts2, {valid_p})

            # Publish workspace metadata for 01-unattr later and verify unmodified startup recovers both early & late turns
            meta_conn = sqlite3.connect(str(agy_home / 'conversation_summaries.db'))
            try:
                meta_conn.execute(
                    'UPDATE conversation_summaries SET workspace_uris=? WHERE conversation_id=?',
                    (json.dumps([Path(repo_res).as_uri()]), '01-unattr'),
                )
                meta_conn.commit()
            finally:
                meta_conn.close()
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': unattr_p0, 'timestamp': t0_ms, 'workspace': repo_res, 'conversationId': '01-unattr'}) + '\n')
                hf.write(json.dumps({'display': unattr_p1, 'timestamp': t0_ms + 10000, 'workspace': repo_res, 'conversationId': '01-unattr'}) + '\n')

            r3 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r3.returncode, 0, msg=(r3.stdout, r3.stderr))
            self.assertFalse(json.loads(r3.stdout).get('import_incomplete'), msg=r3.stdout)
            conn3 = sqlite3.connect(str(db_proj))
            try:
                texts3 = {r[0] for r in conn3.execute('SELECT text FROM messages').fetchall()}
            finally:
                conn3.close()
            self.assertEqual(texts3, {valid_p, unattr_p0, unattr_p1})

    def test_agy_reader_cli_partial_touch_then_unrelated_eof_clears_after_compaction_marker(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            hook_dir = base / 'sitehook'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)
            hook_dir.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_res = str(repo.resolve())
            t0_ms = int(datetime.datetime(2026, 6, 5, 4, 40, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)

            _init_summaries_db(
                agy_home,
                [
                    ('01-touch', 'touch', '', 0, '[]'),
                    ('02-later', 'later', '', 0, json.dumps([Path(repo_res).as_uri()])),
                ],
            )
            touch_p0 = 'TouchEarlyPrompt'
            tail_p1 = 'TailNoTouchPrompt'
            later_p = 'ValidAfterTouchPartial'
            ckpt_body = (
                '===MRCALL-CHECKPOINT-BEGIN===\n'
                '## Hand-off\n'
                '- Goal: Verify partial touch\n'
                '- Constraints: Keep store isolated\n'
                '- Decided: Check tail EOF cleanup\n'
                '- Rejected: Leaving stale warning\n'
                '- State: Touched\n'
                '- Next: Done\n'
                '- Ask: None\n'
                '===MRCALL-CHECKPOINT-END==='
            )
            steps_part1 = [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': '2026-06-05T04:40:00Z',
                    'content': f'<USER_REQUEST>\n{touch_p0}\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-test', 'created_at': '2026-06-05T04:40:05Z',
                    'tool_calls': [{'name': 'edit_file', 'args': {'Path': str(Path(repo_res) / 'touched.txt')}}],
                    'content': ckpt_body,
                },
                {
                    'step_index': 2, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': '2026-06-05T04:40:10Z',
                    'content': '<USER_REQUEST>\nMidUnrelatedPrompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 3, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-test', 'created_at': '2026-06-05T04:40:15Z',
                    'content': 'MidUnrelatedAns',
                },
            ]
            tpath_touch = _write_transcript(agy_home, '01-touch', steps_part1)
            _write_transcript(
                agy_home,
                '02-later',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:41:00Z',
                        'content': f'<USER_REQUEST>\n{later_p}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:41:05Z', 'content': 'LaterAns',
                    },
                ],
            )
            (agy_home / 'history.jsonl').write_text(
                json.dumps({'display': later_p, 'timestamp': t0_ms + 60000, 'workspace': repo_res, 'conversationId': '02-later'}) + '\n',
                encoding='utf-8',
            )

            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            cat_init, pdb_init = store.prepare_project_store(repo_res, env=env)
            pdb_init.close()
            cat_init.close()

            shared_dir = str(Path(__file__).resolve().parents[1] / 'shared')
            flag = base / 'cut_touch_once.flag'
            (hook_dir / 'sitecustomize.py').write_text(
                'import os, pathlib, sys\n'
                'sd = os.environ["HOOK_SHARED_DIR"]\n'
                'if sd not in sys.path:\n'
                '    sys.path.insert(0, sd)\n'
                'from memory import agy_reader\n'
                'flag = pathlib.Path(os.environ["HOOK_FLAG"])\n'
                'orig_read = agy_reader.read_session\n'
                'def cut_once(entry, cursor, deadline=None, handle=None):\n'
                '    res = orig_read(entry, cursor, deadline=deadline, handle=handle)\n'
                '    if entry.session_id == "01-touch" and not flag.exists():\n'
                '        flag.write_text("1")\n'
                '        return agy_reader.ScanResult(\n'
                '            res.cursor, res.messages, res.turns, res.compactions, res.findings, True,\n'
                '        )\n'
                '    return res\n'
                'agy_reader.read_session = cut_once\n',
                encoding='utf-8',
            )
            env_cut = dict(env, PYTHONPATH=str(hook_dir), HOOK_SHARED_DIR=shared_dir, HOOK_FLAG=str(flag))

            # Call 1: partial scan records checkpoint + sets incomplete_imports & catalog partial
            r1 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env_cut, capture_output=True, text=True,
            )
            self.assertEqual(r1.returncode, 0, msg=(r1.stdout, r1.stderr))
            self.assertTrue(json.loads(r1.stdout).get('import_incomplete'), msg=r1.stdout)
            cat1 = store.open_catalog_db(env)
            try:
                st1 = cat1.execute("SELECT status FROM files WHERE client='agy' AND session_id='01-touch'").fetchone()
            finally:
                cat1.close()
            self.assertEqual(st1[0], 'partial')
            db_proj = paths.project_db_path(repo_res, env=env, ensure=False)
            pdb1 = sqlite3.connect(str(db_proj))
            try:
                self.assertTrue(store.import_incomplete(pdb1, 'agy', '01-touch'))
            finally:
                pdb1.close()
            ac1 = slices.after_compaction_slice(repo_res, 'agy', '01-touch', env=env)
            self.assertIn('Verify partial touch', ac1)
            self.assertIn('the import behind this text is incomplete', ac1)

            # Append unrelated tail turn while 01-touch stays unattributed, then run unmodified startup
            with open(tpath_touch, 'a', encoding='utf-8') as tf:
                for step in [
                    {
                        'step_index': 4, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:40:20Z',
                        'content': f'<USER_REQUEST>\n{tail_p1}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 5, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:40:25Z', 'content': 'TailNoTouchAns',
                    },
                ]:
                    tf.write(json.dumps(step) + '\n')

            r2 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, msg=(r2.stdout, r2.stderr))
            self.assertFalse(json.loads(r2.stdout).get('import_incomplete'), msg=r2.stdout)
            cat2 = store.open_catalog_db(env)
            try:
                st2 = cat2.execute("SELECT status, cursor FROM files WHERE client='agy' AND session_id='01-touch'").fetchone()
            finally:
                cat2.close()
            self.assertIsNotNone(st2)
            self.assertEqual(st2[0], 'unrelated')
            self.assertGreater(json.loads(st2[1]).get('offset', 0), 0)
            pdb2 = sqlite3.connect(str(db_proj))
            try:
                self.assertFalse(store.import_incomplete(pdb2, 'agy', '01-touch'))
                texts2 = {r[0] for r in pdb2.execute('SELECT text FROM messages').fetchall()}
            finally:
                pdb2.close()
            self.assertEqual(texts2, {touch_p0, later_p})

            # Call 3: leave unchanged 01-touch in place, add newer attributed 03-newer, and verify next startup skips 01-touch
            # without byte-0 rescan or restoring incomplete_imports, importing 03-newer cleanly.
            newer_p = 'NewerAfterTouchEof'
            _write_transcript(
                agy_home,
                '03-newer',
                [
                    {
                        'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                        'created_at': '2026-06-05T04:42:00Z',
                        'content': f'<USER_REQUEST>\n{newer_p}\n</USER_REQUEST>',
                    },
                    {
                        'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                        'model': 'gemini-test', 'created_at': '2026-06-05T04:42:05Z', 'content': 'NewerAns',
                    },
                ],
            )
            mc_newer = sqlite3.connect(str(agy_home / 'conversation_summaries.db'))
            try:
                mc_newer.execute(
                    'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                    ('03-newer', 'newer', '', 0, json.dumps([Path(repo_res).as_uri()])),
                )
                mc_newer.commit()
            finally:
                mc_newer.close()
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': newer_p, 'timestamp': t0_ms + 120000, 'workspace': repo_res, 'conversationId': '03-newer'}) + '\n')

            guard_dir = base / 'siteguard_byte0'
            guard_dir.mkdir(parents=True)
            (guard_dir / 'sitecustomize.py').write_text(
                'import os, sys\n'
                'sd = os.environ["HOOK_SHARED_DIR"]\n'
                'if sd not in sys.path:\n'
                '    sys.path.insert(0, sd)\n'
                'from memory import agy_reader\n'
                'orig_read = agy_reader.read_session\n'
                'def fail_on_byte0_rescan(entry, cursor, deadline=None, handle=None):\n'
                '    if entry.session_id == "01-touch" and (not cursor or not cursor.get("offset", 0)):\n'
                '        return agy_reader.ScanResult(cursor or {}, [], [], [], [], True)\n'
                '    return orig_read(entry, cursor, deadline=deadline, handle=handle)\n'
                'agy_reader.read_session = fail_on_byte0_rescan\n',
                encoding='utf-8',
            )
            env_guard = dict(env, PYTHONPATH=str(guard_dir), HOOK_SHARED_DIR=shared_dir)
            r3 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env_guard, capture_output=True, text=True,
            )
            self.assertEqual(r3.returncode, 0, msg=(r3.stdout, r3.stderr))
            self.assertFalse(json.loads(r3.stdout).get('import_incomplete'), msg=r3.stdout)
            pdb3 = sqlite3.connect(str(db_proj))
            try:
                self.assertFalse(store.import_incomplete(pdb3, 'agy', '01-touch'))
                texts3 = {r[0] for r in pdb3.execute('SELECT text FROM messages').fetchall()}
            finally:
                pdb3.close()
            self.assertEqual(texts3, {touch_p0, later_p, newer_p})

            ac_inplace = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'after-compaction', '--client', 'agy', '--session', '01-touch', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(ac_inplace.returncode, 0, msg=(ac_inplace.stdout, ac_inplace.stderr))
            self.assertIn('Verify partial touch', ac_inplace.stdout)
            self.assertNotIn('the import behind this text is incomplete', ac_inplace.stdout)

            # Expire transcript; after-compaction slice must still show checkpoint without false partial warning
            saved_touch_bytes = tpath_touch.read_bytes()
            tpath_touch.unlink()
            ac2 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'after-compaction', '--client', 'agy', '--session', '01-touch', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(ac2.returncode, 0, msg=(ac2.stdout, ac2.stderr))
            self.assertIn('Verify partial touch', ac2.stdout)
            self.assertNotIn('the import behind this text is incomplete', ac2.stdout)

            # Restore transcript + publish workspace metadata later: unmodified startup recovers all 01-touch prompts from byte 0
            tpath_touch.parent.mkdir(parents=True, exist_ok=True)
            tpath_touch.write_bytes(saved_touch_bytes)
            mc_pub = sqlite3.connect(str(agy_home / 'conversation_summaries.db'))
            try:
                mc_pub.execute(
                    'UPDATE conversation_summaries SET workspace_uris=? WHERE conversation_id=?',
                    (json.dumps([Path(repo_res).as_uri()]), '01-touch'),
                )
                mc_pub.commit()
            finally:
                mc_pub.close()
            with open(agy_home / 'history.jsonl', 'a', encoding='utf-8') as hf:
                hf.write(json.dumps({'display': touch_p0, 'timestamp': t0_ms, 'workspace': repo_res, 'conversationId': '01-touch'}) + '\n')
                hf.write(json.dumps({'display': 'MidUnrelatedPrompt', 'timestamp': t0_ms + 10000, 'workspace': repo_res, 'conversationId': '01-touch'}) + '\n')
                hf.write(json.dumps({'display': tail_p1, 'timestamp': t0_ms + 20000, 'workspace': repo_res, 'conversationId': '01-touch'}) + '\n')
            r4 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r4.returncode, 0, msg=(r4.stdout, r4.stderr))
            self.assertFalse(json.loads(r4.stdout).get('import_incomplete'), msg=r4.stdout)
            pdb4 = sqlite3.connect(str(db_proj))
            try:
                self.assertFalse(store.import_incomplete(pdb4, 'agy', '01-touch'))
                texts4 = {r[0] for r in pdb4.execute('SELECT text FROM messages').fetchall()}
            finally:
                pdb4.close()
            self.assertEqual(texts4, {touch_p0, 'MidUnrelatedPrompt', tail_p1, later_p, newer_p})

    def test_agy_reader_cli_replaced_same_size_unattributed_transcript_recovers_touch_turn(self):
        recall_cli = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            home = base / 'home'
            agy_home = home / '.gemini' / 'antigravity-cli'
            kit_home = home / '.config' / 'mrcall-ai-kit'
            mem_home = base / 'mem-store'
            agy_home.mkdir(parents=True)
            kit_home.mkdir(parents=True)

            repo = base / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            repo_res = str(repo.resolve())
            _init_summaries_db(agy_home, [('01-repl', 'repl', '', 0, '[]')])

            repl_steps = [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': '2026-06-05T04:45:00Z',
                    'content': '<USER_REQUEST>\nTouches project!\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-test', 'created_at': '2026-06-05T04:45:05Z',
                    'tool_calls': [{'name': 'edit_file', 'args': {'Path': str(Path(repo_res) / 'touched.txt')}}],
                    'content': 'Done.',
                },
            ]
            repl_bytes = (''.join(json.dumps(s) + '\n' for s in repl_steps)).encode('utf-8')

            orig_base = [
                {
                    'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
                    'created_at': '2026-06-05T04:45:00Z',
                    'content': '<USER_REQUEST>\nUnrelated initial prompt\n</USER_REQUEST>',
                },
                {
                    'step_index': 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                    'model': 'gemini-test', 'created_at': '2026-06-05T04:45:05Z',
                    'content': '',
                },
            ]
            orig_unpadded = (''.join(json.dumps(s) + '\n' for s in orig_base)).encode('utf-8')
            pad_len = len(repl_bytes) - len(orig_unpadded)
            self.assertGreater(pad_len, 0)
            orig_base[1]['content'] = 'x' * pad_len
            orig_bytes = (''.join(json.dumps(s) + '\n' for s in orig_base)).encode('utf-8')
            self.assertEqual(len(orig_bytes), len(repl_bytes))

            tpath = agy_home / 'brain' / '01-repl' / '.system_generated' / 'logs' / 'transcript_full.jsonl'
            tpath.parent.mkdir(parents=True, exist_ok=True)
            tpath.write_bytes(orig_bytes)
            orig_inode = tpath.stat().st_ino
            orig_size = tpath.stat().st_size

            env = self._cli_env(home, kit_home, mem_home)
            env.update({
                'CLAUDE_CONFIG_DIR': str(home / '.claude'),
                'CODEX_HOME': str(home / '.codex'),
                'XDG_DATA_HOME': str(home / '.local' / 'share'),
            })
            cat_init, pdb_init = store.prepare_project_store(repo_res, env=env)
            pdb_init.close()
            cat_init.close()

            # Call 1: initial unattributed non-touching scan reaches EOF
            r1 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r1.returncode, 0, msg=(r1.stdout, r1.stderr))
            self.assertFalse(json.loads(r1.stdout).get('import_incomplete'), msg=r1.stdout)
            cat1 = store.open_catalog_db(env)
            try:
                row1 = cat1.execute(
                    "SELECT status, inode, cursor FROM files WHERE client='agy' AND session_id='01-repl'"
                ).fetchone()
            finally:
                cat1.close()
            self.assertEqual(row1[0], 'unrelated')
            self.assertEqual(row1[1], orig_inode)
            self.assertEqual(json.loads(row1[2]).get('offset'), orig_size)
            db_proj = paths.project_db_path(repo_res, env=env, ensure=False)
            pdb1 = sqlite3.connect(str(db_proj))
            try:
                self.assertEqual(pdb1.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 0)
            finally:
                pdb1.close()

            # Replace transcript at the same path with a new inode and exact same size
            tmp_path = tpath.with_name('transcript_full.jsonl.new')
            tmp_path.write_bytes(repl_bytes)
            os.replace(tmp_path, tpath)
            new_inode = tpath.stat().st_ino
            self.assertNotEqual(new_inode, orig_inode)
            self.assertEqual(tpath.stat().st_size, orig_size)

            # Call 2: unmodified startup without workspace metadata invalidates old cursor and imports touch turn
            r2 = subprocess.run(
                [sys.executable, str(recall_cli), 'slice', 'startup', '--project', str(repo)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, msg=(r2.stdout, r2.stderr))
            self.assertFalse(json.loads(r2.stdout).get('import_incomplete'), msg=r2.stdout)
            pdb2 = sqlite3.connect(str(db_proj))
            try:
                texts2 = {r[0] for r in pdb2.execute('SELECT text FROM messages').fetchall()}
            finally:
                pdb2.close()
            self.assertEqual(texts2, {'Touches project!'})
            cat2 = store.open_catalog_db(env)
            try:
                row2 = cat2.execute(
                    "SELECT status, inode FROM files WHERE client='agy' AND session_id='01-repl'"
                ).fetchone()
            finally:
                cat2.close()
            self.assertEqual(row2[0], 'complete')
            self.assertEqual(row2[1], new_inode)


if __name__ == '__main__':
    unittest.main()
