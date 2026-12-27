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
import traceback
import unittest
import unittest.mock

SHARED_DIR = Path(__file__).resolve().parents[1] / 'shared'
RECALL_CLI = SHARED_DIR / 'scripts' / 'session_recall.py'
sys.path.insert(0, str(SHARED_DIR))
sys.path.insert(0, str(RECALL_CLI.parent))

import session_recall  # noqa: E402
from memory import agy_reader, checkpoint, importer, match, origin, paths, register, slices, store  # noqa: E402
from memory.reader import session_file  # noqa: E402


def _utc(*parts):
    return datetime.datetime(*parts, tzinfo=datetime.timezone.utc)


def _secs(seconds):
    return datetime.timedelta(seconds=seconds)


def _iso(at):
    return at.isoformat().replace('+00:00', 'Z') if isinstance(at, datetime.datetime) else at


def _ms(at):
    return int(at.timestamp() * 1000) if isinstance(at, datetime.datetime) else at


def _step(index, source, kind, at, content, **extra):
    return {'step_index': index, 'source': source, 'type': kind, 'created_at': _iso(at), 'content': content, **extra}


def _prompt(index, at, text=None, raw=None):
    """A prompt as agy records it: the operator's text inside its request envelope."""
    content = raw if raw is not None else f'<USER_REQUEST>\n{text}\n</USER_REQUEST>'
    return _step(index, 'USER_EXPLICIT', 'USER_INPUT', at, content)


def _reply(index, at, text, model='gemini-4-neon', tokens=None, cached=0, writes=None, tool_calls=None):
    extra = {'model': model}
    if tokens is not None:
        extra.update(input_tokens=tokens, cache_read_tokens=cached)
    if writes is not None:
        tool_calls = [{'name': 'write_file', 'args': {'Path': str(writes), 'Content': 'x = 2\n'}}]
    if tool_calls is not None:
        extra['tool_calls'] = tool_calls
    return _step(index, 'MODEL', 'PLANNER_RESPONSE', at, text, **extra)


def _compaction(index, at, text, tokens=0, cached=0):
    return _step(index, 'SYSTEM', 'CHECKPOINT', at, text, input_tokens=tokens, cache_read_tokens=cached)


def _notice(index, at, text):
    return _step(index, 'SYSTEM', 'SYSTEM_MESSAGE', at, text)


def _typed(text, at, workspace, cid=None, **extra):
    """One line of `history.jsonl`: bound to a session when agy wrote its id, loose otherwise."""
    bound = {} if cid is None else {'conversationId': cid}
    return {'display': text, 'timestamp': _ms(at), 'workspace': str(workspace), **bound, **extra}


def _write_jsonl(path, *records):
    path.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding='utf-8')


def _append_jsonl(path, *records):
    with open(path, 'a', encoding='utf-8') as out:
        out.write(''.join(json.dumps(r) + '\n' for r in records))


def _git(cwd, *args):
    where = [] if cwd is None else ['-C', str(cwd)]
    subprocess.run(
        ['git', *where, '-c', 'user.name=Test', '-c', 'user.email=test@example.com', *map(str, args)],
        check=True,
        capture_output=True,
    )


def _repo(path, files=('app.py',), profile=False, commit=True):
    path.mkdir(parents=True, exist_ok=True)
    _git(path, 'init', '-q')
    if profile:
        (path / 'docs').mkdir(exist_ok=True)
        (path / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
    if commit:
        for name in files:
            (path / name).write_text('x = 1\n', encoding='utf-8')
        _git(path, 'add', '.')
        _git(path, 'commit', '-q', '-m', 'init')


def _separate_repo(git_dir, path):
    """A repository whose git directory lives elsewhere (`git init --separate-git-dir`)."""
    _git(None, 'init', '-q', '--separate-git-dir', git_dir, path)
    (path / 'app.py').write_text('x = 1\n', encoding='utf-8')
    _git(path, 'add', 'app.py')
    _git(path, 'commit', '-q', '-m', 'init')


def _write_claude_session(path, session_id, at, cwd, prompt, answer):
    _write_jsonl(
        path,
        {
            'type': 'user',
            'uuid': f'u-{session_id}',
            'sessionId': session_id,
            'timestamp': at,
            'cwd': str(cwd),
            'entrypoint': 'cli',
            'origin': {'kind': 'human'},
            'promptSource': 'typed',
            'turnOrigin': True,
            'turnPosition': {'turnIndex': 0},
            'message': {'role': 'user', 'content': prompt},
        },
        {
            'type': 'assistant',
            'uuid': f'a-{session_id}',
            'sessionId': session_id,
            'timestamp': at,
            'message': {
                'role': 'assistant',
                'model': 'fixture-model',
                'stop_reason': 'end_turn',
                'content': [{'type': 'text', 'text': answer}],
            },
        },
    )


def _reference_of(db_path, text):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute('SELECT reference FROM messages WHERE text=?', (text,)).fetchone()[0]
    finally:
        conn.close()


def _read(conn, sql, args=()):
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _freeze_time_limits(case):
    """Stop the clock that import limits read, so that a slow machine cannot run one out.

    A test about a limit moves `case.now` itself."""
    case.now = 1000.0
    clock = unittest.mock.patch('time.monotonic', side_effect=lambda: case.now)
    clock.start()
    case.addCleanup(clock.stop)


# The same command in its own process, with the limit of the startup refresh lifted.
UNHURRIED_CLI = [
    sys.executable,
    '-c',
    'import sys; sys.path.insert(0, sys.argv.pop(1)); import session_recall; '
    'session_recall.STARTUP_REFRESH_BUDGET = session_recall.AFTER_COMPACTION_IMPORT_BUDGET = 60; '
    'session_recall.main()',
    str(RECALL_CLI.parent),
]


def _recall(env, *args, check=False, cwd=None, stdin=''):
    """Run the `recall` command line with exactly the environment `env`, inside this process.

    Starting an interpreter costs more than the command. An environment with `PYTHONPATH` changes
    what a new interpreter loads, so it gets one."""
    argv = [str(a) for a in args]
    if 'PYTHONPATH' in env:
        done = subprocess.run([*UNHURRIED_CLI, *argv], env=env, cwd=cwd, input=stdin, text=True, capture_output=True)
        code, out, err = done.returncode, done.stdout, done.stderr
    else:
        code, out, err = _recall_here(env, argv, cwd, stdin)
    if check and code:
        raise AssertionError(f'recall {argv} exited {code}: {out}{err}')
    return subprocess.CompletedProcess(argv, code, out, err)


def _recall_here(env, argv, cwd, stdin):
    out, err = io.StringIO(), io.StringIO()
    code, old_umask, old_cwd = 0, os.umask(0o077), os.getcwd()
    try:
        os.chdir(cwd or old_cwd)
        with (
            unittest.mock.patch.dict(os.environ, env, clear=True),
            unittest.mock.patch.object(sys, 'argv', [str(RECALL_CLI), *argv]),
            unittest.mock.patch.object(sys, 'stdin', io.StringIO(stdin)),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            try:
                session_recall.main()
            except SystemExit as stop:
                code = stop.code if isinstance(stop.code, int) else int(stop.code is not None)
    finally:
        os.umask(old_umask)
        os.chdir(old_cwd)
    return code, out.getvalue(), err.getvalue()


def _recall_json(env, *args, cwd=None):
    return json.loads(_recall(env, *args, '--json', check=True, cwd=cwd).stdout)


def _payload(cid, workspace, transcript):
    return json.dumps(
        {'conversationId': cid, 'workspacePaths': [workspace.as_uri()], 'transcriptPath': str(transcript)}
    )


def _hook(env, event, payload):
    return _recall(env, 'hook', event, '--client', 'agy', stdin=payload, check=True)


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


def _hand_off(goal):
    return (
        f'===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: {goal}\n- Constraints: None\n- Decided: OK\n'
        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n===MRCALL-CHECKPOINT-END==='
    )


class AgyReaderAndIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / 'home'
        self.home.mkdir()
        self.kit_home = self.home / '.config' / 'pa2s'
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
            'ANTIGRAVITY_CONVERSATION_ID',
            'ANTIGRAVITY_ROOT_CONVERSATION_ID',
            'AGY_CLI_AUTO_COMPACT_OVERRIDE',
            'MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS',
            'MRCALL_KIT_SESSION_MEMORY_AGY_HEADLESS_CHECKPOINT',
        }
        self._old_env = {k: os.environ.get(k) for k in set(self.env) | isolated_keys}
        for k in isolated_keys:
            os.environ.pop(k, None)
        for k, v in self.env.items():
            os.environ[k] = v
        self.addCleanup(self._restore_env)
        _freeze_time_limits(self)

    def _restore_env(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_paths_follow_home_in_env(self):
        self.assertEqual(paths.agy_home(self.env), (self.home / '.gemini' / 'antigravity-cli').absolute())
        self.assertEqual(paths.agy_config_dir(self.env), (self.home / '.gemini' / 'config').absolute())
        self.assertEqual(paths.store_root(self.env), self.mem_home)
        canonical = self.base / 'canonical-memory'
        self.assertEqual(paths.store_root({**self.env, 'PA2S_MEMORY_HOME': str(canonical)}), canonical)
        with unittest.mock.patch.dict(os.environ, {'PA2S_HOME': str(self.base / 'canonical-kit')}):
            self.assertEqual(paths.kit_home(), self.base / 'canonical-kit')
            self.assertEqual(register.kit_dir(), self.base / 'canonical-kit')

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
            _prompt(
                0,
                '2026-12-11T10:00:00Z',
                raw='<USER_REQUEST>\nUpdate helper and check tests\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nclock\n</ADDITIONAL_METADATA>',
            ),
            {
                'step_index': 1,
                'source': 'SYSTEM_SDK',
                'type': 'SYSTEM_MESSAGE',
                'created_at': '2026-12-11T10:00:01Z',
                'content': 'PreInvocation SDK note must be skipped',
            },
            _reply(
                2,
                '2026-12-11T10:00:02Z',
                'Updated app.py and verified tests.',
                model='gemini-4-neon-high',
                tokens=3000,
                cached=2000,
                tool_calls=[
                    {'name': 'read_file', 'args': {'Path': str(self.repo / 'README.md')}},
                    {'name': 'edit_file', 'args': {'Path': str(self.repo / 'app.py')}},
                    {'name': 'run_command', 'args': {'CommandLine': 'pytest -q'}},
                ],
            ),
            _compaction(
                3, '2026-12-11T10:00:05Z', '# Resuming from a compaction\nSummary here.', tokens=1200, cached=800
            ),
            _notice(
                4,
                '2026-12-11T10:00:06Z',
                '<mrcall-kit-memory kind="checkpoint-request">\nContinue\n</mrcall-kit-memory>',
            ),
            _reply(
                5,
                '2026-12-11T10:00:07Z',
                '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: a\n- Constraints: b\n- Decided: c\n- Rejected: d\n- State: e\n- Next: f\n- Ask: None\n===MRCALL-CHECKPOINT-END===',
                model='gemini-4-neon-high',
                tokens=1500,
                cached=1000,
            ),
        ]
        tpath = _write_transcript(self.agy_home, cid, steps)
        # Interactive history + auto-title in sqlite (auto-title must NOT become session_name)
        _init_summaries_db(
            self.agy_home, rows=[(cid, 'Auto Title Ignore Me', '', 0, json.dumps([f'file://{self.repo}']))]
        )
        _write_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('Update helper and check tests', 1796983200000, self.repo),
            _typed('Update helper and check tests', 1796983200100, self.repo, cid),
        )
        entry = session_file(tpath, 'agy', cid)

        # Past deadline stops cleanly before scanning any record
        cut = agy_reader.read_session(entry, None, deadline=0.0)
        self.assertTrue(cut.incomplete)
        self.assertEqual(cut.messages, [])

        # Resume from incomplete cursor reads everything once
        full = agy_reader.read_session(entry, cut.cursor)
        self.assertFalse(full.incomplete)
        self.assertEqual(
            [m.text for m in full.messages],
            [
                'Update helper and check tests',
                '<mrcall-kit-memory kind="checkpoint-request">\nContinue\n</mrcall-kit-memory>',
            ],
        )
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
        _append_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('/rename Agy Custom Sprint', 1796983210000, self.repo, cid, type='slash_command'),
        )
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
        _init_summaries_db(self.agy_home, rows=[(cid, 'Auto Title', '', 0, json.dumps([f'file://{self.repo}']))])
        _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, '2026-12-11T11:00:00Z', 'Remember architectural decision A42'),
                _reply(1, '2026-12-11T11:00:02Z', 'Noted A42.', model='gemini-4-neon', tokens=100),
            ],
        )
        _write_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('Remember architectural decision A42', 1796986800000, self.repo),
            _typed('Remember architectural decision A42', 1796986800050, self.repo, cid),
        )
        self.assertFalse(register.any_registered())
        importer.import_project(self.repo, env=self.env, clients=['agy'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            msgs = conn.execute(
                "SELECT text, origin FROM messages WHERE client='agy' AND session_id=?", (cid,)
            ).fetchall()
            self.assertEqual(
                [(r['text'], r['origin']) for r in msgs], [('Remember architectural decision A42', 'operator')]
            )
            sess = conn.execute(
                "SELECT name, front_end FROM sessions WHERE client='agy' AND session_id=?", (cid,)
            ).fetchone()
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
        full_path = _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, '2026-12-11T12:00:00Z', 'Interactive message to preserve after compaction'),
                _reply(
                    1,
                    '2026-12-11T12:00:02Z',
                    'Original reply before checkpoint',
                    model='gemini-4-neon',
                    tokens=5000,
                    cached=1000,
                ),
                _compaction(2, '2026-12-11T12:00:04Z', '# Resuming from a compaction\nSummary', tokens=900, cached=100),
            ],
        )
        compact_path.write_text('{"truncated":true}\n', encoding='utf-8')
        _init_summaries_db(self.agy_home, rows=[(cid, '', '', 0, json.dumps([f'file://{self.repo}']))])
        _write_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('Interactive message to preserve after compaction', 1796990400000, self.repo, cid),
        )

        # Subagent hook call must be ignored completely (creates no session row for sub_cid)
        sub_out = self._run_hook(
            'PreInvocation',
            {
                'conversationId': sub_cid,
                'rootConversationId': cid,
                'workspacePaths': [str(self.repo)],
                'transcriptPath': str(
                    self.agy_home / 'brain' / sub_cid / '.system_generated' / 'logs' / 'transcript.jsonl'
                ),
            },
        )
        self.assertEqual(sub_out.strip(), '')

        # New interactive prompt after compaction: PreInvocation(0) delivers after-compaction once and opens claim
        _append_jsonl(
            self.agy_home / 'history.jsonl', _typed('Continue after compaction', 1796990406000, self.repo, cid)
        )
        _append_jsonl(full_path, _prompt(3, '2026-12-11T12:00:06Z', 'Continue after compaction'))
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
        _append_jsonl(
            full_path, _reply(4, '2026-12-11T12:00:10Z', 'Done work.', model='gemini-4-neon', tokens=2500, cached=500)
        )
        self.assertEqual(self._run_hook('Stop', dict(payload, continuationActive=False)).strip(), '')
        stop2 = self._run_hook('Stop', dict(payload, continuationActive=True))
        self.assertEqual(stop2.strip(), '')

        hcid = 'sess-headless-agy'
        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            (
                'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) '
                'VALUES(?,?,?,?,?)'
            ),
            (hcid, '', '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()
        _write_transcript(
            self.agy_home,
            hcid,
            [
                _prompt(0, '2026-12-11T12:05:00Z', 'Headless prompt'),
                _reply(1, '2026-12-11T12:05:01Z', 'Headless answer', model='gemini-4-neon', tokens=2000),
            ],
        )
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
        _write_transcript(self.agy_home, cid_root, [_prompt(0, '2026-12-11T12:00:00Z', 'Root prompt')])
        _write_transcript(self.agy_home, cid_child, [_prompt(0, '2026-12-11T12:00:01Z', 'Child prompt')])
        self.agy_home.chmod(365)
        self.addCleanup(self.agy_home.chmod, 493)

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
        root_t = _write_transcript(self.agy_home, cid_root, [_prompt(0, '2026-12-11T12:00:00Z', 'Root')])
        _write_transcript(self.agy_home, cid_child, [_prompt(0, '2026-12-11T12:00:01Z', 'Child')])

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
        _write_jsonl(hist, _typed('/ai-new', 1796990400000, self.repo, cid, type='slash_command'))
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
        _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, '2026-12-11T12:00:00Z', '/ai-new'),
                _reply(
                    1,
                    '2026-12-11T12:00:02Z',
                    checkpoint_block,
                    model='gemini-4-neon',
                    tokens=1200,
                    cached=200,
                    tool_calls=[
                        {'name': 'run_command', 'arguments': {'CommandLine': 'echo $ANTIGRAVITY_CONVERSATION_ID'}}
                    ],
                ),
                _reply(
                    2,
                    '2026-12-11T12:00:04Z',
                    f'Run `/new`, then `/ai-resume {cid}`.',
                    model='gemini-4-neon',
                    tokens=1250,
                    cached=200,
                ),
            ],
        )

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
        _write_jsonl(hist, _typed('Keep this exact requirement across compaction', 1796990400000, self.repo, cid))
        _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, '2026-12-11T12:00:00Z', 'Keep this exact requirement across compaction'),
                {
                    'step_index': 1,
                    'source': 'SYSTEM',
                    'type': 'CHECKPOINT',
                    'input_tokens': 800,
                    'cache_read_tokens': 0,
                    'created_at': '2026-12-11T12:00:05Z',
                },
            ],
        )
        importer.import_session(self.repo, 'agy', cid, env=self.env)

        barrier = threading.Barrier(4)
        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=60)
                results.append(slices.claim_after_compaction_delivery(self.repo, 'agy', cid, env=self.env))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(errors, [])
        non_empty = [r for r in results if r]
        self.assertEqual(len(non_empty), 1)
        self.assertIn('Keep this exact requirement across compaction', non_empty[0])

        count = _read(
            store.open_project_db(self.repo, self.env),
            'SELECT COUNT(*) FROM after_compaction_deliveries WHERE client=? AND session_id=?',
            ('agy', cid),
        )[0][0]
        self.assertEqual(count, 1)

    def test_register_installed_and_bare_on_ignore_unrelated_claude_skill_in_agy_layout(self):
        (self.kit_home / 'recall').write_text('#!/usr/bin/env python3\n', encoding='utf-8')
        (self.kit_home / 'installed.tsv').write_text('copy\tagy-recall\t/tmp/unused\n', encoding='utf-8')
        agy_skill = self.home / '.gemini' / 'config' / 'skills' / 'recall' / 'SKILL.md'
        agy_skill.parent.mkdir(parents=True, exist_ok=True)
        agy_skill.write_text(
            'Run `python3 "${MRCALL_KIT_HOME:-$HOME/.config/pa2s}/recall" resume`.\n', encoding='utf-8'
        )
        unrelated_claude = self.home / '.claude' / 'skills' / 'recall' / 'SKILL.md'
        unrelated_claude.parent.mkdir(parents=True, exist_ok=True)
        unrelated_claude.write_text('# Unrelated personal recall notes\n', encoding='utf-8')

        self.assertTrue(register.installed('agy'))
        self.assertFalse(register.installed('claude'))
        self.assertFalse(register.installed('codex'))
        agy_skill.write_text(
            'Run `python3 "${PA2S_HOME:-$HOME/.config/pa2s}/recall" resume`.\n', encoding='utf-8'
        )
        self.assertTrue(register.installed('agy'))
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
        agy_skill.write_text(
            'Run `python3 "${MRCALL_KIT_HOME:-$HOME/.config/pa2s}/recall" resume`.\n', encoding='utf-8'
        )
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
        self.assertTrue(any(('enabled = false' in item for item in st_disabled['todo'])))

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
        real_kit = self.home / '.config' / 'pa2s'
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
            self.assertTrue(
                register.is_owned_command(f'python3 "{alt_file_dir / "recall"}" hook Stop --client agy; exit 0')
            )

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
            hooks_path.write_text(
                json.dumps(
                    {
                        'hooks': {'Stop': [{'name': 'foreign', 'type': 'command', 'command': 'echo foreign'}]},
                        'mrcall-memory': {
                            'Stop': [
                                {'name': 'mrcall-memory', 'type': 'command', 'command': direct_cmd, 'timeout': 15},
                                {'name': 'mrcall-memory', 'type': 'command', 'command': alias_cmd, 'timeout': 15},
                                {'name': 'mrcall-memory', 'type': 'command', 'command': named_alias_cmd, 'timeout': 15},
                            ]
                        },
                    },
                    indent=2,
                )
                + '\n',
                encoding='utf-8',
            )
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
            hooks_path.write_text(
                json.dumps(
                    {
                        'hooks': {'Stop': [{'name': 'foreign', 'type': 'command', 'command': 'echo foreign'}]},
                        'mrcall-memory': {
                            'Stop': [
                                {'name': 'mrcall-memory', 'type': 'command', 'command': direct_cmd, 'timeout': 15},
                                {'name': 'mrcall-memory', 'type': 'command', 'command': dotdot_cmd, 'timeout': 15},
                                {'name': 'mrcall-memory', 'type': 'command', 'command': rel_comp_cmd, 'timeout': 15},
                            ]
                        },
                    },
                    indent=2,
                )
                + '\n',
                encoding='utf-8',
            )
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
        _write_transcript(self.agy_home, cid_target, [_prompt(0, '2026-12-11T12:00:00Z', 'Target prompt')])
        _write_transcript(self.agy_home, cid_other, [_prompt(0, '2026-12-11T12:01:00Z', 'Other prompt')])
        _write_transcript(self.agy_home, cid_sub, [_prompt(0, '2026-12-11T12:02:00Z', 'Subagent prompt')])
        session_recall_path = Path(__file__).resolve().parents[1] / 'shared' / 'scripts' / 'session_recall.py'

        # 1. Missing session ID with unrelated transcript present: imports nothing
        res_missing = subprocess.run(
            [
                sys.executable,
                str(session_recall_path),
                '--json',
                'import',
                '--client',
                'agy',
                '--session',
                'nonexistent-agy-id',
            ],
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
        _write_jsonl(hist, _typed('Interactive initial prompt', 1796990400000, self.repo, cid))
        tpath = _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, '2026-12-11T12:00:00Z', 'Interactive initial prompt'),
                _reply(1, '2026-12-11T12:00:02Z', 'Interactive answer.', model='gemini-4-neon', tokens=400),
            ],
        )
        importer.import_session(self.repo, 'agy', cid, path=str(tpath), env=self.env)

        # Resume in `--print` mode (`agy --print --resume ID`) appends USER_INPUT + PLANNER_RESPONSE
        # without adding to `history.jsonl` (first with a distinct prompt, then even repeating the earlier prompt).
        _append_jsonl(
            tpath,
            _prompt(2, '2026-12-11T12:01:00Z', 'Headless resumed prompt'),
            _reply(3, '2026-12-11T12:01:02Z', 'Print-mode answer.', model='gemini-4-neon', tokens=2000),
        )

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
        _append_jsonl(
            tpath,
            _prompt(4, '2026-12-11T12:02:00Z', 'Interactive initial prompt'),
            _reply(5, '2026-12-11T12:02:02Z', 'Repeated print answer.', model='gemini-4-neon', tokens=2100),
        )
        payload_repeat = dict(payload_print, lastUserInput='Interactive initial prompt')
        self.assertEqual(self._run_hook('Stop', payload_repeat).strip(), '')

        # Resuming the same session later in interactive TUI writes `history.jsonl` — EVEN repeating
        # the exact same prompt text — and restores interactive attribution.
        _append_jsonl(hist, _typed('Interactive initial prompt', 1796990580000, self.repo, cid))
        _append_jsonl(
            tpath,
            _prompt(6, '2026-12-11T12:03:00Z', 'Interactive initial prompt'),
            _reply(7, '2026-12-11T12:03:02Z', 'Interactive answer 2.', model='gemini-4-neon', tokens=2200),
        )
        payload_tui = dict(payload_print, lastUserInput='Interactive initial prompt')
        self.assertEqual(self._run_hook('Stop', payload_tui).strip(), '')
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid), 'cli')
            inc_origins = [
                r[0]
                for r in conn.execute(
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid,)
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
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid,)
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
            return _iso(datetime.datetime.fromtimestamp(sec, datetime.timezone.utc))

        h_db = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        h_db.execute(
            'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
            (cid_overlap, 'Overlap 056', '', 0, json.dumps([f'file://{self.repo}'])),
        )
        h_db.commit()
        h_db.close()

        _append_jsonl(hist, _typed('Same overlapping prompt', base_epoch * 1000, self.repo, cid_overlap))
        tpath_ov = _write_transcript(
            self.agy_home,
            cid_overlap,
            [
                _prompt(0, _ts_iso(base_epoch), 'Same overlapping prompt'),
                _reply(1, _ts_iso(base_epoch + 1), 'Turn 0 reply.', model='gemini-4-neon', tokens=300),
            ],
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_overlap,
                    'rootConversationId': cid_overlap,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_ov),
                    'lastUserInput': 'Same overlapping prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )

        # Turn 1 (`--print` at base + 5s)
        _append_jsonl(
            tpath_ov,
            _prompt(2, _ts_iso(base_epoch + 5), 'Same overlapping prompt'),
            _reply(3, _ts_iso(base_epoch + 5), 'Print reply at +5s.', model='gemini-4-neon', tokens=2000),
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_overlap,
                    'rootConversationId': cid_overlap,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_ov),
                    'lastUserInput': 'Same overlapping prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )

        # Turn 2 (interactive TUI at base + 6s)
        _append_jsonl(hist, _typed('Same overlapping prompt', (base_epoch + 6) * 1000, self.repo, cid_overlap))
        _append_jsonl(
            tpath_ov,
            _prompt(4, _ts_iso(base_epoch + 6), 'Same overlapping prompt'),
            _reply(5, _ts_iso(base_epoch + 6), 'TUI reply at +6s.', model='gemini-4-neon', tokens=2100),
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_overlap,
                    'rootConversationId': cid_overlap,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_ov),
                    'lastUserInput': 'Same overlapping prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_overlap), 'cli')
            ov_inc = [
                r[0]
                for r in conn.execute(
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_overlap,)
                ).fetchall()
            ]
        finally:
            conn.close()
        self.assertEqual(ov_inc, ['operator', 'unknown', 'operator'])

        # Fresh / `--rebuild` import into an empty store yields identical origins and front_end
        importer.import_project(self.repo, rebuild=True, env=self.env, clients=['agy'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_overlap), 'cli')
            ov_reb = [
                r[0]
                for r in conn.execute(
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_overlap,)
                ).fetchall()
            ]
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
        _append_jsonl(hist, _typed('Same frac prompt', f_epoch * 1000 + 800, self.repo, cid_frac))
        tpath_frac = _write_transcript(
            self.agy_home,
            cid_frac,
            [
                _prompt(0, _ts_iso(f_epoch), 'Same frac prompt'),
                _reply(1, _ts_iso(f_epoch), 'Frac TUI reply.', model='gemini-4-neon', tokens=300),
            ],
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_frac,
                    'rootConversationId': cid_frac,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_frac),
                    'lastUserInput': 'Same frac prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )
        _append_jsonl(
            tpath_frac,
            _prompt(2, _ts_iso(f_epoch + 1), 'Same frac prompt'),
            _reply(3, _ts_iso(f_epoch + 1), 'Frac print reply.', model='gemini-4-neon', tokens=2000),
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_frac,
                    'rootConversationId': cid_frac,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_frac),
                    'lastUserInput': 'Same frac prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_frac), 'sdk-cli')
            frac_inc = [
                r[0]
                for r in conn.execute(
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_frac,)
                ).fetchall()
            ]
        finally:
            conn.close()
        self.assertEqual(frac_inc, ['operator', 'unknown'])

        importer.import_project(self.repo, rebuild=True, env=self.env, clients=['agy'])
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_frac), 'sdk-cli')
            frac_reb = [
                r[0]
                for r in conn.execute(
                    "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_frac,)
                ).fetchall()
            ]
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
        _append_jsonl(hist, _typed('Last millisecond prompt', ms_epoch * 1000 + 999, self.repo, cid_999))
        tpath_999 = _write_transcript(
            self.agy_home,
            cid_999,
            [
                _prompt(0, _ts_iso(ms_epoch), 'Last millisecond prompt'),
                _reply(1, _ts_iso(ms_epoch), 'Last ms answer.', model='gemini-4-neon', tokens=2000),
            ],
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_999,
                    'rootConversationId': cid_999,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_999),
                    'lastUserInput': 'Last millisecond prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_999), 'cli')
            self.assertEqual(
                [
                    r[0]
                    for r in conn.execute(
                        "SELECT origin FROM messages WHERE client='agy' AND session_id=?", (cid_999,)
                    ).fetchall()
                ],
                ['operator'],
            )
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
            _append_jsonl(hist, _typed('Equal timestamp prompt', hist_ms, self.repo, cid_eq))
            tpath_eq = _write_transcript(
                self.agy_home,
                cid_eq,
                [
                    _prompt(0, _ts_iso(tr_sec), 'Equal timestamp prompt'),
                    _reply(1, _ts_iso(tr_sec), 'Equal TUI answer.', model='gemini-4-neon', tokens=300),
                ],
            )
            self.assertEqual(
                self._run_hook(
                    'Stop',
                    {
                        'conversationId': cid_eq,
                        'rootConversationId': cid_eq,
                        'cwd': str(self.repo),
                        'transcriptPath': str(tpath_eq),
                        'lastUserInput': 'Equal timestamp prompt',
                        'continuationActive': False,
                    },
                ).strip(),
                '',
            )
            _append_jsonl(
                tpath_eq,
                _prompt(2, _ts_iso(tr_sec), 'Equal timestamp prompt'),
                _reply(3, _ts_iso(tr_sec), 'Equal print answer.', model='gemini-4-neon', tokens=2000),
            )
            self.assertEqual(
                self._run_hook(
                    'Stop',
                    {
                        'conversationId': cid_eq,
                        'rootConversationId': cid_eq,
                        'cwd': str(self.repo),
                        'transcriptPath': str(tpath_eq),
                        'lastUserInput': 'Equal timestamp prompt',
                        'continuationActive': False,
                    },
                ).strip(),
                '',
            )
            conn = store.open_project_db(self.repo, self.env)
            try:
                self.assertEqual(store.session_front_end(conn, 'agy', cid_eq), 'sdk-cli')
                eq_inc = [
                    r[0]
                    for r in conn.execute(
                        "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_eq,)
                    ).fetchall()
                ]
            finally:
                conn.close()
            self.assertEqual(eq_inc, ['operator', 'unknown'])

            fresh_env = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(self.base / f'mem-fresh-{cid_eq}'))
            importer.import_project(self.repo, env=fresh_env, clients=['agy'])
            conn = store.open_project_db(self.repo, fresh_env)
            try:
                self.assertEqual(store.session_front_end(conn, 'agy', cid_eq), 'sdk-cli')
                eq_reb = [
                    r[0]
                    for r in conn.execute(
                        "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid", (cid_eq,)
                    ).fetchall()
                ]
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
        tpath_pf = _write_transcript(
            self.agy_home,
            cid_pfirst,
            [
                _prompt(0, _ts_iso(pf_sec), 'Print first prompt'),
                _reply(1, _ts_iso(pf_sec), 'Print first reply.', model='gemini-4-neon', tokens=300),
            ],
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_pfirst,
                    'rootConversationId': cid_pfirst,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_pf),
                    'lastUserInput': 'Print first prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )
        _append_jsonl(hist, _typed('Print first prompt', pf_sec * 1000, self.repo, cid_pfirst))
        _append_jsonl(
            tpath_pf,
            _prompt(2, _ts_iso(pf_sec), 'Print first prompt'),
            _reply(3, _ts_iso(pf_sec), 'TUI second reply.', model='gemini-4-neon', tokens=2000),
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_pfirst,
                    'rootConversationId': cid_pfirst,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_pf),
                    'lastUserInput': 'Print first prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_pfirst), 'cli')
            self.assertEqual(
                [
                    r[0]
                    for r in conn.execute(
                        "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                        (cid_pfirst,),
                    ).fetchall()
                ],
                ['unknown', 'operator'],
            )
        finally:
            conn.close()

        fresh_pf_env = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(self.base / f'mem-fresh-{cid_pfirst}'))
        importer.import_project(self.repo, env=fresh_pf_env, clients=['agy'])
        conn = store.open_project_db(self.repo, fresh_pf_env)
        try:
            self.assertEqual(store.session_front_end(conn, 'agy', cid_pfirst), 'sdk-cli')
            self.assertEqual(
                [
                    r[0]
                    for r in conn.execute(
                        "SELECT origin FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                        (cid_pfirst,),
                    ).fetchall()
                ],
                ['unknown', 'unknown'],
            )
        finally:
            conn.close()

        # Repeated `--print` prompt when transcript import fails/is unreadable or incomplete must keep Stop silent
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_999,
                    'rootConversationId': cid_999,
                    'cwd': str(self.repo),
                    'transcriptPath': str(self.base / 'missing-transcript.jsonl'),
                    'lastUserInput': 'Last millisecond prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )

        # An unambiguous later turn (`t2@60s`) still aligns even after an ambiguous earlier equal-second pair.
        self.assertEqual(
            match.align_history_messages(
                [('t0', 'p', 0), ('t1', 'p', 0), ('t2', 'p', 60)], [('h0', 'p', 0), ('h1', 'p', 60)]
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
        _append_jsonl(hist, _typed('Repeated malformed print prompt', mal_epoch * 1000, self.repo, cid_mal))
        tpath_mal = _write_transcript(
            self.agy_home,
            cid_mal,
            [
                _prompt(0, _ts_iso(mal_epoch), 'Repeated malformed print prompt'),
                _reply(1, _ts_iso(mal_epoch + 1), 'Interactive turn answer.', model='gemini-4-neon', tokens=300),
            ],
        )
        self.assertEqual(
            self._run_hook(
                'Stop',
                {
                    'conversationId': cid_mal,
                    'rootConversationId': cid_mal,
                    'cwd': str(self.repo),
                    'transcriptPath': str(tpath_mal),
                    'lastUserInput': 'Repeated malformed print prompt',
                    'continuationActive': False,
                },
            ).strip(),
            '',
        )
        with open(tpath_mal, 'a', encoding='utf-8') as f:
            f.write('{malformed-user-input-json\n')
            f.write(
                json.dumps(
                    _reply(
                        3,
                        _ts_iso(mal_epoch + 30),
                        'Print reply after malformed USER_INPUT.',
                        model='gemini-4-neon',
                        tokens=2500,
                    )
                )
                + '\n'
            )
        mal_stop = self._run_hook(
            'Stop',
            {
                'conversationId': cid_mal,
                'rootConversationId': cid_mal,
                'cwd': str(self.repo),
                'transcriptPath': str(tpath_mal),
                'lastUserInput': 'Repeated malformed print prompt',
                'continuationActive': False,
            },
        )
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
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _append_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('Interactive prompt before summaries row', base_epoch * 1000, self.repo, cid_tui),
        )
        tpath_tui = _write_transcript(
            self.agy_home, cid_tui, [_prompt(0, iso(base_epoch), 'Interactive prompt before summaries row')]
        )
        payload_tui = {
            'conversationId': cid_tui,
            'rootConversationId': cid_tui,
            'cwd': str(self.repo),
            'transcriptPath': str(tpath_tui),
            'lastUserInput': 'Interactive prompt before summaries row',
        }
        self.assertEqual(self._run_hook('PreInvocation', dict(payload_tui, invocationNum=0)).strip(), '')
        rows = _read(
            store.open_project_db(self.repo, self.env),
            "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=?",
            (cid_tui,),
        )
        self.assertEqual([(r[0], r[1]) for r in rows], [('msg-0', 'operator')])

        _append_jsonl(tpath_tui, _reply(1, iso(base_epoch + 5), 'Interactive answer after late summaries row.'))
        self.assertEqual(self._run_hook('Stop', dict(payload_tui, continuationActive=False)).strip(), '')

        # 2. Headless `-p` PreInvocation(0): summaries.db lacks row yet and history.jsonl absent;
        # hook cwd fallback stores msg-0 as 'unknown' instead of dropping it, and Stop stays silent.
        cid_hl = 'sess-preinv0-empty-summaries-headless'
        tpath_hl = _write_transcript(
            self.agy_home, cid_hl, [_prompt(0, iso(base_epoch + 60), 'Headless prompt before summaries row')]
        )
        payload_hl = {
            'conversationId': cid_hl,
            'rootConversationId': cid_hl,
            'workspacePaths': [f'file://{self.repo}'],
            'transcriptPath': str(tpath_hl),
            'lastUserInput': 'Headless prompt before summaries row',
        }
        self.assertEqual(self._run_hook('PreInvocation', dict(payload_hl, invocationNum=0)).strip(), '')
        _append_jsonl(tpath_hl, _reply(1, iso(base_epoch + 65), 'Headless answer.'))
        self.assertEqual(self._run_hook('Stop', dict(payload_hl, continuationActive=False)).strip(), '')
        hl_rows = _read(
            store.open_project_db(self.repo, self.env),
            "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=?",
            (cid_hl,),
        )
        self.assertEqual([(r[0], r[1]) for r in hl_rows], [('msg-0', 'unknown')])

        # 3. Corrupt conversation_summaries.db still raises ReaderError even when entry.working_dir is set.
        (self.agy_home / 'conversation_summaries.db').write_bytes(b'corrupt db')
        with self.assertRaises(agy_reader.ReaderError):
            agy_reader.read_session(session_file(tpath_tui, 'agy', cid_tui, working_dir=str(self.repo)), {})

    def test_historical_wrapped_system_continuation_origin_and_handoff(self):
        cid = 'sess-system-origin-and-subsec'
        req_sec = int(time.time()) + 10
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [(cid, 'System msg test', '', 0, json.dumps([f'file://{self.repo}']))])
        _append_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('Interactive prompt before Stop continue', (req_sec - 2) * 1000, self.repo, cid),
        )
        tpath = _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, iso(req_sec - 2), 'Interactive prompt before Stop continue'),
                _reply(1, iso(req_sec - 1), 'Original concise reply.', model='gemini-4-neon', tokens=2500),
                _notice(
                    2,
                    iso(req_sec),
                    (
                        'The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n'
                        '<SYSTEM_MESSAGE>\nStop hook blocked termination: <mrcall-kit-memory kind="checkpoint-request">\n'
                        'Write checkpoint\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
                    ),
                ),
                _notice(
                    3, iso(req_sec), '<SYSTEM_MESSAGE>\nPlain system notice without kit envelope.\n</SYSTEM_MESSAGE>'
                ),
                _reply(
                    4,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n'
                        '## Hand-off\n'
                        '- Goal: Test\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Done\n- Next: None\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                    tokens=2800,
                ),
            ],
        )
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
        self.assertEqual(
            [(m[0], m[1]) for m in origins], [('msg-0', 'operator'), ('msg-2', 'kit'), ('msg-3', 'client')]
        )
        self.assertEqual(
            origins[1][2], '<mrcall-kit-memory kind="checkpoint-request">\nWrite checkpoint\n</mrcall-kit-memory>'
        )
        self.assertIn('Plain system notice without kit envelope.', origins[2][2])

    def test_msg0_recovered_after_pre_workspace_import_race(self):
        cid = 'sess-pre-workspace-race'
        ts0 = int(time.time()) + 5
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [])
        tpath = _write_transcript(
            self.agy_home, cid, [_prompt(0, iso(ts0), 'First prompt before workspace metadata arrives')]
        )
        # 1. Early `recall` import runs before summaries.db/history.jsonl has any workspace for cid.
        first_stats = importer.import_project(self.repo, env=self.env, rebuild=False)
        self.assertEqual(first_stats.get('messages_added', 0), 0)

        # 2. Workspace metadata arrives via history.jsonl / working_dir before any new transcript lines;
        # `msg-0` must still be recovered rather than skipped as `unrelated`.
        _append_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('First prompt before workspace metadata arrives', ts0 * 1000, self.repo, cid),
        )
        second_stats = importer.import_session(
            self.repo, 'agy', cid, path=tpath, env=self.env, working_dir=str(self.repo)
        )
        self.assertEqual(second_stats['agy']['messages_added'], 1)

        # 3. Planner reply lands later; re-import records the turn without dropping or duplicating msg-0.
        _append_jsonl(tpath, _reply(1, iso(ts0 + 1), 'Answer after first prompt.'))
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env, working_dir=self.repo)
        conn = store.open_project_db(self.repo, self.env)
        try:
            rows = conn.execute(
                "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id", (cid,)
            ).fetchall()
            turns = conn.execute(
                "SELECT turn_id, final_answer FROM turns WHERE client='agy' AND session_id=?", (cid,)
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(
            [(r['msg_id'], r['origin'], r['text']) for r in rows],
            [('msg-0', 'operator', 'First prompt before workspace metadata arrives')],
        )
        self.assertEqual([(t['turn_id'], t['final_answer']) for t in turns], [('turn-0', 'Answer after first prompt.')])

    def test_foreign_system_notice_quoting_kit_marker_stays_client_verbatim(self):
        cid = 'sess-foreign-quoting-kit'
        ts0 = int(time.time()) + 5
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [(cid, 'Foreign notice test', '', 0, json.dumps([f'file://{self.repo}']))])
        quoted_notice = (
            'The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n'
            '<SYSTEM_MESSAGE>\n'
            '[Notice] Documentation mentions <mrcall-kit-memory kind="startup">example</mrcall-kit-memory> for tests.\n'
            '</SYSTEM_MESSAGE>'
        )
        tpath = _write_transcript(
            self.agy_home, cid, [_prompt(0, iso(ts0), 'Trigger system notices'), _notice(1, iso(ts0), quoted_notice)]
        )
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        row = _read(
            store.open_project_db(self.repo, self.env),
            "SELECT origin, text FROM messages WHERE client='agy' AND session_id=? AND msg_id='msg-1'",
            (cid,),
        )[0]
        self.assertIsNotNone(row)
        self.assertEqual(row['origin'], 'client')
        self.assertEqual(row['text'], quoted_notice)

    def test_msg0_recovered_after_deadline_partial_pre_workspace_import(self):
        cid = 'sess-deadline-partial-pre-workspace'
        ts0 = int(time.time()) + 5
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [])
        tpath = _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, iso(ts0), 'First prompt cut by deadline before workspace arrives'),
                _reply(1, iso(ts0 + 1), 'Trailing answer.'),
            ],
        )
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

        with (
            unittest.mock.patch('time.monotonic', side_effect=fake_monotonic),
            unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read_session),
        ):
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
                cat,
                'agy',
                tpath,
                self.repo,
                'session',
                cid,
                st_info.st_ino,
                st_info.st_size,
                observed[0].cursor,
                'partial',
                ts0,
                None,
                own_belongs=None,
            )
            cat.commit()
        finally:
            cat.close()

        # Workspace arrives later via summaries.db + history.jsonl; next import must recover msg-0 once.
        _init_summaries_db(
            self.agy_home, [(cid, 'Recovered after partial', '', 0, json.dumps([f'file://{self.repo}']))]
        )
        _append_jsonl(
            self.agy_home / 'history.jsonl',
            _typed('First prompt cut by deadline before workspace arrives', ts0 * 1000, self.repo, cid),
        )
        importer.import_project(self.repo, env=self.env, budget_seconds=5.0, rebuild=False)
        conn = store.open_project_db(self.repo, self.env)
        try:
            rows = conn.execute(
                "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id", (cid,)
            ).fetchall()
            turns = conn.execute(
                "SELECT turn_id, final_answer FROM turns WHERE client='agy' AND session_id=?", (cid,)
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(
            [(r['msg_id'], r['origin'], r['text']) for r in rows],
            [('msg-0', 'operator', 'First prompt cut by deadline before workspace arrives')],
        )
        self.assertEqual([(t['turn_id'], t['final_answer']) for t in turns], [('turn-0', 'Trailing answer.')])

    def test_touch_only_bounded_partial_import_without_working_dir_advances_forward(self):
        cid = 'sess-touch-only-partial-forward'
        ts0 = int(time.time()) + 5
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [])
        touched = str(Path(self.repo) / 'touched.py')
        tpath = _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, iso(ts0), 'Touch repo file in turn 0'),
                _reply(1, iso(ts0 + 1), 'Turn 0 done.', writes=touched),
                _prompt(2, iso(ts0 + 2), 'Follow up turn 1'),
                _reply(3, iso(ts0 + 3), 'Turn 1 done.', writes=touched),
            ],
        )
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

        with (
            unittest.mock.patch('time.monotonic', side_effect=fake_monotonic),
            unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read),
        ):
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
        with (
            unittest.mock.patch('time.monotonic', side_effect=fake_monotonic),
            unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read),
        ):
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
        turns = [
            r['turn_id']
            for r in _read(
                store.open_project_db(self.repo, self.env),
                "SELECT turn_id FROM turns WHERE client='agy' AND session_id=? ORDER BY turn_id",
                (cid,),
            )
        ]
        self.assertEqual(turns, ['turn-0', 'turn-1'])

    def test_msg0_recovered_after_later_turn_touch_partial_when_workspace_arrives(self):
        cid = 'sess-touch-partial-then-workspace'
        ts0 = int(time.time()) + 5
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [])
        touched = str(Path(self.repo) / 'later_touched.py')
        _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, iso(ts0), 'Earlier prompt msg-0 with no touch'),
                _reply(1, iso(ts0 + 1), 'Turn 0 reply.'),
                _prompt(2, iso(ts0 + 2), 'Touch turn msg-2'),
                _reply(3, iso(ts0 + 3), 'Turn 1 edited file.', writes=touched),
                _prompt(4, iso(ts0 + 4), 'Final turn msg-4'),
                _reply(5, iso(ts0 + 5), 'Turn 2 reply.'),
            ],
        )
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
        with (
            unittest.mock.patch('time.monotonic', side_effect=fake_monotonic),
            unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read),
        ):
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        before_ids = [
            r['msg_id']
            for r in _read(
                store.open_project_db(self.repo, self.env),
                "SELECT msg_id FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid,),
            )
        ]
        self.assertEqual(before_ids, ['msg-2'])

        # Workspace metadata arrives; Scan 2 recovers msg-0 alongside msg-2 and msg-4 with no duplicates.
        _init_summaries_db(self.agy_home, [(cid, 'Touch then ws', '', 0, json.dumps([f'file://{self.repo}']))])
        with open(self.agy_home / 'history.jsonl', 'a', encoding='utf-8') as f:
            for idx, txt in enumerate(('Earlier prompt msg-0 with no touch', 'Touch turn msg-2', 'Final turn msg-4')):
                f.write(json.dumps(_typed(txt, (ts0 + idx * 2) * 1000, self.repo, cid)) + '\n')
        importer.import_project(self.repo, env=self.env, budget_seconds=5.0, rebuild=False)
        after_rows = [
            (r['msg_id'], r['origin'])
            for r in _read(
                store.open_project_db(self.repo, self.env),
                "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid,),
            )
        ]
        self.assertEqual(after_rows, [('msg-0', 'operator'), ('msg-2', 'unknown'), ('msg-4', 'operator')])

    def test_foreign_notice_opening_with_quoted_kit_envelope_and_replay_with_literal_closing_tag(self):
        cid = 'sess-foreign-opening-quote'
        ts0 = int(time.time()) + 5
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [(cid, 'Opening quote test', '', 0, json.dumps([f'file://{self.repo}']))])
        op_prompt = 'Please handle literal closing tag </mrcall-kit-memory> inside operator text.'
        _append_jsonl(self.agy_home / 'history.jsonl', _typed(op_prompt, ts0 * 1000, self.repo, cid))
        opening_quote_notice = (
            '<mrcall-kit-memory kind="startup">quoted snapshot</mrcall-kit-memory>\n\n'
            'This foreign system notice explains the quoted envelope and ends with </mrcall-kit-memory>'
        )
        sup_quote_notice = 'AI_KIT_SUPERVISOR_EVENT quoted supervisory status inside client system notice'
        stop_kit_msg = (
            '<SYSTEM_MESSAGE>\nStop hook blocked termination: '
            '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
        )
        tpath = _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, iso(ts0), op_prompt),
                _notice(1, iso(ts0), opening_quote_notice),
                _notice(2, iso(ts0 + 1), sup_quote_notice),
                _notice(3, iso(ts0 + 2), stop_kit_msg),
            ],
        )
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        rows = {
            r['msg_id']: (r['origin'], r['text'])
            for r in _read(
                store.open_project_db(self.repo, self.env),
                "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=?",
                (cid,),
            )
        }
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
            [
                sys.executable,
                str(session_recall_path),
                'search',
                'SYSTEM_MESSAGE',
                '--project',
                str(self.repo),
                '--json',
            ],
            env=self.env,
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(json.loads(sysmsg_search.stdout), [])
        quoted_search = subprocess.run(
            [sys.executable, str(session_recall_path), 'search', 'quoted', '--project', str(self.repo), '--json'],
            env=self.env,
            text=True,
            capture_output=True,
            check=True,
        )
        quoted_hits = json.loads(quoted_search.stdout)
        self.assertEqual(len(quoted_hits), 2)
        self.assertTrue(all((hit.get('origin') == 'client' for hit in quoted_hits)), quoted_hits)

        # Shared origin.classify precedence stays Rule 1 ahead of client_marked_origin=='injected'.
        self.assertEqual(
            origin.classify(
                '<mrcall-kit-memory kind="startup">x</mrcall-kit-memory>', ts0, 'injected', None, True, False
            ),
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
        tpath2 = _write_transcript(
            self.agy_home,
            cid2,
            [_notice(0, iso(ts0 + 4), unknown_kind_stop), _notice(1, iso(ts0 + 5), trailing_stop_notice)],
        )
        importer.import_session(self.repo, 'agy', cid2, path=tpath2, env=self.env)
        rows2 = {
            r['msg_id']: (r['origin'], r['text'])
            for r in _read(
                store.open_project_db(self.repo, self.env),
                "SELECT msg_id, origin, text FROM messages WHERE client='agy' AND session_id=?",
                (cid2,),
            )
        }
        self.assertEqual(rows2['msg-0'], ('client', unknown_kind_stop))
        self.assertEqual(rows2['msg-1'], ('client', trailing_stop_notice))

    def test_incremental_same_turn_valid_handoff_replaces_invalid(self):
        cid = 'sess-incremental-handoff-correction'
        req_sec = int(time.time()) + 10
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [(cid, 'Handoff correction', '', 0, json.dumps([f'file://{self.repo}']))])
        tpath = _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, iso(req_sec - 2), 'Prompt'),
                _reply(1, iso(req_sec - 1), 'Initial reply.', model='gemini-4-neon', tokens=1200),
                _notice(
                    2,
                    iso(req_sec),
                    (
                        '<SYSTEM_MESSAGE>\nStop hook blocked termination: '
                        '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>'
                    ),
                ),
                _reply(
                    3,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Constraints: Only this\n===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                    tokens=1250,
                ),
            ],
        )
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        conn = store.open_project_db(self.repo, self.env)
        try:
            self.assertIsNone(checkpoint.latest_valid_checkpoint(conn, 'agy', cid)[2])
        finally:
            conn.close()
        _append_jsonl(
            tpath,
            _reply(
                4,
                iso(req_sec),
                (
                    '===MRCALL-CHECKPOINT-BEGIN===\n'
                    '## Hand-off\n'
                    '- Goal: Corrected\n- Constraints: None\n- Decided: OK\n'
                    '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                    '===MRCALL-CHECKPOINT-END==='
                ),
                model='gemini-4-neon',
                tokens=1300,
            ),
        )
        importer.import_session(self.repo, 'agy', cid, path=tpath, env=self.env)
        cp = _read(
            store.open_project_db(self.repo, self.env),
            "SELECT turn_id, text, context_tokens, missing_fields_json FROM checkpoints WHERE client='agy' AND session_id=?",
            (cid,),
        )[0]
        self.assertIsNotNone(cp)
        self.assertEqual(cp['turn_id'], 'turn-1')
        self.assertEqual(json.loads(cp['missing_fields_json']), [])
        self.assertIn('Corrected', cp['text'])
        self.assertEqual(cp['context_tokens'], 1300)

        # Batch layout 2: when a later 1800-token ordinary turn lands in the SAME scan as the corrected
        # 1300-token hand-off, the checkpoint must still store 1300 (its own occupancy).
        cid_batch = 'sess-batch-handoff-plus-later-turn'
        _init_summaries_db(self.agy_home, [(cid_batch, 'Batch occupancy', '', 0, json.dumps([f'file://{self.repo}']))])
        tpath_b = _write_transcript(
            self.agy_home,
            cid_batch,
            [
                _prompt(0, iso(req_sec - 2), 'Prompt'),
                _reply(1, iso(req_sec - 1), 'Initial reply.', model='gemini-4-neon', tokens=1200),
                _notice(
                    2,
                    iso(req_sec),
                    '<SYSTEM_MESSAGE>\nStop hook blocked termination: <mrcall-kit-memory kind="checkpoint-request">\nWrite\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>',
                ),
                _reply(
                    3,
                    iso(req_sec),
                    '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Constraints: Partial\n===MRCALL-CHECKPOINT-END===',
                    model='gemini-4-neon',
                    tokens=1250,
                ),
                _reply(
                    4,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: Batch\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                    tokens=1300,
                ),
                _prompt(5, iso(req_sec + 1), 'Next ordinary turn'),
                _reply(6, iso(req_sec + 2), 'Ordinary reply at 1800 tokens.', model='gemini-4-neon', tokens=1800),
            ],
        )
        importer.import_session(self.repo, 'agy', cid_batch, path=tpath_b, env=self.env)
        cp_b = _read(
            store.open_project_db(self.repo, self.env),
            "SELECT context_tokens, missing_fields_json FROM checkpoints WHERE client='agy' AND session_id=?",
            (cid_batch,),
        )[0]
        self.assertEqual(json.loads(cp_b['missing_fields_json']), [])
        self.assertEqual(cp_b['context_tokens'], 1300)

        # Batch layout 3: same-turn follow-up prose headed "## Hand-off status" at 1800 tokens
        # leaves the extracted 1300-token checkpoint block intact and keeps 1300 as its occupancy.
        cid_same_turn = 'sess-same-turn-handoff-status-heading'
        _init_summaries_db(
            self.agy_home, [(cid_same_turn, 'Same-turn heading', '', 0, json.dumps([f'file://{self.repo}']))]
        )
        tpath_c = _write_transcript(
            self.agy_home,
            cid_same_turn,
            [
                _prompt(0, iso(req_sec - 2), 'Prompt'),
                _reply(1, iso(req_sec - 1), 'Initial reply.', model='gemini-4-neon', tokens=1200),
                _notice(
                    2,
                    iso(req_sec),
                    '<SYSTEM_MESSAGE>\nStop hook blocked termination: <mrcall-kit-memory kind="checkpoint-request">\nWrite\n</mrcall-kit-memory>\n</SYSTEM_MESSAGE>',
                ),
                _reply(
                    3,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: Keep 1300\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                    tokens=1300,
                ),
                _reply(
                    4,
                    iso(req_sec),
                    '## Hand-off status\nContinuing original work at 1800 tokens.',
                    model='gemini-4-neon',
                    tokens=1800,
                ),
            ],
        )
        importer.import_session(self.repo, 'agy', cid_same_turn, path=tpath_c, env=self.env)
        cp_c = _read(
            store.open_project_db(self.repo, self.env),
            "SELECT context_tokens, text, missing_fields_json FROM checkpoints WHERE client='agy' AND session_id=?",
            (cid_same_turn,),
        )[0]
        self.assertEqual(json.loads(cp_c['missing_fields_json']), [])
        self.assertIn('Keep 1300', cp_c['text'])
        self.assertEqual(cp_c['context_tokens'], 1300)

    def test_pre_edit_partial_progress_and_mid_scan_workspace_arrival(self):
        """SENT__160__"""
        cid = 'sess-pre-edit-equal-budget'
        ts0 = int(time.time()) + 5
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        _init_summaries_db(self.agy_home, [])
        touched = str(Path(self.repo) / 'delayed_touch.py')
        _write_transcript(
            self.agy_home,
            cid,
            [
                _prompt(0, iso(ts0), 'Non-touch msg-0'),
                _reply(1, iso(ts0 + 1), 'Turn 0 reply.'),
                _prompt(2, iso(ts0 + 2), 'Delayed touch msg-2'),
                _reply(3, iso(ts0 + 3), 'Turn 1 touch.', writes=touched),
            ],
        )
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
            with (
                unittest.mock.patch('time.monotonic', side_effect=fake_monotonic),
                unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read),
            ):
                importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        self.assertIsNone(seen_offsets[0])
        self.assertIsNotNone(seen_offsets[1])
        self.assertGreater(seen_offsets[1], 0)
        turns = [
            r['turn_id']
            for r in _read(
                store.open_project_db(self.repo, self.env),
                "SELECT turn_id FROM turns WHERE client='agy' AND session_id=? ORDER BY turn_id",
                (cid,),
            )
        ]
        self.assertEqual(turns, ['turn-1'])

        # 2. Metadata becomes visible between session_workspace_known and read_session: msg-0 must still be recovered.
        cid_race = 'sess-mid-scan-ws-race'
        tpath_r = _write_transcript(
            self.agy_home,
            cid_race,
            [
                _prompt(0, iso(ts0), 'Race msg-0'),
                _reply(1, iso(ts0 + 1), 'Turn 0 reply.'),
                _prompt(2, iso(ts0 + 2), 'Race msg-2 touch'),
                _reply(3, iso(ts0 + 3), 'Turn 1 touch.', writes=touched),
            ],
        )
        cat = store.open_catalog_db(self.env)
        try:
            st_info = os.stat(tpath_r)
            turn0_offset = len(
                Path(tpath_r).read_text(encoding='utf-8').splitlines(keepends=True)[0].encode('utf-8')
            ) + len(Path(tpath_r).read_text(encoding='utf-8').splitlines(keepends=True)[1].encode('utf-8'))
            store.put_file_state(
                cat,
                'agy',
                tpath_r,
                self.repo,
                'session',
                cid_race,
                st_info.st_ino,
                st_info.st_size,
                {'offset': turn0_offset, 'turn_idx': 1},
                'partial',
                ts0,
                None,
                own_belongs=None,
            )
            cat.commit()
        finally:
            cat.close()
        orig_ws_known = agy_reader.session_workspace_known

        _append_jsonl(
            self.agy_home / 'history.jsonl',
            {'display': 'Race msg-0', 'timestamp': ts0 * 1000, 'conversationId': cid_race},
            {'display': 'Race msg-2 touch', 'timestamp': (ts0 + 2) * 1000, 'conversationId': cid_race},
        )

        def ws_arrives_after_check(ent, *args, **kwargs):
            """SENT__159__"""
            _init_summaries_db(self.agy_home, [(cid_race, 'Race ws', '', 0, json.dumps([f'file://{self.repo}']))])
            return False

        with unittest.mock.patch.object(agy_reader, 'session_workspace_known', side_effect=ws_arrives_after_check):
            importer.import_session(self.repo, 'agy', cid_race, path=tpath_r, env=self.env)
        del orig_ws_known
        race_ids = [
            (r['msg_id'], r['origin'])
            for r in _read(
                store.open_project_db(self.repo, self.env),
                "SELECT msg_id, origin FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                (cid_race,),
            )
        ]
        self.assertEqual(race_ids, [('msg-0', 'operator'), ('msg-2', 'operator')])

    def test_checkpoint_absent_metrics_and_same_turn_compaction_parity(self):
        req_sec = int(time.time()) + 20
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))

        # 1. Hand-off without usage metrics must stay None rather than borrowing 1800 from later prose.
        cid_nom = 'sess-handoff-no-metrics'
        _init_summaries_db(self.agy_home, [(cid_nom, 'No metrics', '', 0, json.dumps([f'file://{self.repo}']))])
        tpath_nom = _write_transcript(
            self.agy_home,
            cid_nom,
            [
                _prompt(0, iso(req_sec - 2), 'Prompt'),
                _reply(
                    1,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: Metricless\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                ),
                _reply(2, iso(req_sec + 1), 'Later prose at 1800 tokens.', model='gemini-4-neon', tokens=1800),
            ],
        )
        importer.import_session(self.repo, 'agy', cid_nom, path=tpath_nom, env=self.env)

        # 2. Valid 1300-token block replaced by metricless valid block resets context_tokens to None.
        cid_rep = 'sess-handoff-replaced-by-metricless'
        _init_summaries_db(
            self.agy_home, [(cid_rep, 'Replaced metricless', '', 0, json.dumps([f'file://{self.repo}']))]
        )
        tpath_rep = _write_transcript(
            self.agy_home,
            cid_rep,
            [
                _prompt(0, iso(req_sec - 2), 'Prompt'),
                _reply(
                    1,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: First\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                    tokens=1300,
                ),
                _reply(
                    2,
                    iso(req_sec + 1),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: Replacement\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                ),
            ],
        )
        importer.import_session(self.repo, 'agy', cid_rep, path=tpath_rep, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            tok_nom = conn.execute(
                "SELECT context_tokens FROM checkpoints WHERE client='agy' AND session_id=?", (cid_nom,)
            ).fetchone()['context_tokens']
            row_rep = conn.execute(
                "SELECT context_tokens, text FROM checkpoints WHERE client='agy' AND session_id=?", (cid_rep,)
            ).fetchone()
        finally:
            conn.close()
        self.assertIsNone(tok_nom)
        self.assertIsNone(row_rep['context_tokens'])
        self.assertIn('Replacement', row_rep['text'])

        # 3. Same-turn compaction: 1-import vs 2-import layouts must yield identical timestamp ordering.

        def build_steps():
            return [
                _prompt(0, iso(req_sec - 5), 'Compact mid-turn'),
                _reply(
                    1,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: Mid\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                    tokens=1300,
                ),
                _compaction(2, iso(req_sec + 2), '', tokens=200),
                _reply(
                    3, iso(req_sec + 4), 'Continuing after compaction at 900 tokens.', model='gemini-4-neon', tokens=900
                ),
            ]

        cid_one = 'sess-same-turn-compact-one'
        cid_two = 'sess-same-turn-compact-two'
        _init_summaries_db(
            self.agy_home,
            [
                (cid_one, 'One scan', '', 0, json.dumps([f'file://{self.repo}'])),
                (cid_two, 'Two scans', '', 0, json.dumps([f'file://{self.repo}'])),
            ],
        )
        tpath_one = _write_transcript(self.agy_home, cid_one, build_steps())
        tpath_two = _write_transcript(self.agy_home, cid_two, build_steps()[:2])
        importer.import_session(self.repo, 'agy', cid_one, path=tpath_one, env=self.env)
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)
        _append_jsonl(tpath_two, *build_steps()[2:])
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            for session in (cid_one, cid_two):
                rows = conn.execute(
                    "SELECT at FROM compactions WHERE client='agy' AND session_id=?", (session,)
                ).fetchall()
                self.assertEqual([row['at'] for row in rows], [req_sec + 2])
        finally:
            conn.close()

    def test_bounded_split_open_turn_preserves_prompt_without_workspace(self):
        _init_summaries_db(self.agy_home, [])
        ts0 = int(time.time()) + 30
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))
        touched = str(self.repo / 'open_turn_touch.py')

        def make_steps():
            return [
                _prompt(0, iso(ts0), 'Preserve open turn prompt'),
                _reply(1, iso(ts0 + 2), 'Updated touched file.', writes=touched),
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

        with (
            unittest.mock.patch('time.monotonic', side_effect=fake_monotonic),
            unittest.mock.patch.object(agy_reader, 'read_session', side_effect=spy_read),
        ):
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
            importer.import_project(self.repo, env=self.env, budget_seconds=1.0, rebuild=False)
        importer.import_project(self.repo, env=self.env, budget_seconds=5.0, rebuild=False)

        self.assertIsNone(seen_offsets[0])
        self.assertIsNotNone(seen_offsets[1])
        self.assertGreater(seen_offsets[1], 0)

        conn = store.open_project_db(self.repo, self.env)
        try:

            def fetch_rows(cid):
                turns = [
                    r['turn_id']
                    for r in conn.execute(
                        "SELECT turn_id FROM turns WHERE client='agy' AND session_id=? ORDER BY turn_id", (cid,)
                    ).fetchall()
                ]
                msgs = [
                    (r['msg_id'], r['turn_id'], r['text'])
                    for r in conn.execute(
                        "SELECT msg_id, turn_id, text FROM messages WHERE client='agy' AND session_id=? ORDER BY msg_id",
                        (cid,),
                    ).fetchall()
                ]
                return (turns, msgs)

            single_rows = fetch_rows(cid_single)
            split_rows = fetch_rows(cid_split)
        finally:
            conn.close()
        self.assertEqual(single_rows, (['turn-0'], [('msg-0', 'turn-0', 'Preserve open turn prompt')]))
        self.assertEqual(split_rows, single_rows)

    def test_incremental_metricless_checkpoint_replacement_clears_tokens(self):
        req_sec = int(time.time()) + 40
        iso = lambda ts: _iso(datetime.datetime.fromtimestamp(ts, datetime.timezone.utc))

        def build_steps():
            return [
                _prompt(0, iso(req_sec - 5), 'Replace block'),
                _reply(
                    1,
                    iso(req_sec),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: Initial 1300\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                    tokens=1300,
                ),
                _reply(
                    2,
                    iso(req_sec + 1),
                    (
                        '===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n'
                        '- Goal: Replacement Metricless\n- Constraints: None\n- Decided: OK\n'
                        '- Rejected: None\n- State: Ready\n- Next: Continue\n- Ask: None\n'
                        '===MRCALL-CHECKPOINT-END==='
                    ),
                    model='gemini-4-neon',
                ),
                _reply(3, iso(req_sec + 2), 'Follow-up answer at 1700 tokens.', model='gemini-4-neon', tokens=1700),
            ]

        cid_one = 'sess-metricless-rep-one'
        cid_two = 'sess-metricless-rep-two'
        _init_summaries_db(
            self.agy_home,
            [
                (cid_one, 'One scan rep', '', 0, json.dumps([f'file://{self.repo}'])),
                (cid_two, 'Two scans rep', '', 0, json.dumps([f'file://{self.repo}'])),
            ],
        )
        tpath_one = _write_transcript(self.agy_home, cid_one, build_steps())
        tpath_two = _write_transcript(self.agy_home, cid_two, build_steps()[:2])
        importer.import_session(self.repo, 'agy', cid_one, path=tpath_one, env=self.env)
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)
        _append_jsonl(tpath_two, *build_steps()[2:])
        importer.import_session(self.repo, 'agy', cid_two, path=tpath_two, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            row_one = conn.execute(
                "SELECT context_tokens, text FROM checkpoints WHERE client='agy' AND session_id=?", (cid_one,)
            ).fetchone()
            row_two = conn.execute(
                "SELECT context_tokens, text FROM checkpoints WHERE client='agy' AND session_id=?", (cid_two,)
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
                _prompt(0, iso(req_sec - 5), 'A-B-A'),
                _reply(1, iso(req_sec), block_a, model='gemini-4-neon', tokens=1300),
                _reply(2, iso(req_sec + 1), block_b, model='gemini-4-neon', tokens=1400),
                _reply(3, iso(req_sec + 2), block_a, model='gemini-4-neon'),
            ]

        cid_aba_one = 'sess-aba-one'
        cid_aba_two = 'sess-aba-two'
        _init_summaries_db(
            self.agy_home,
            [
                (cid_aba_one, 'ABA one', '', 0, json.dumps([f'file://{self.repo}'])),
                (cid_aba_two, 'ABA two', '', 0, json.dumps([f'file://{self.repo}'])),
            ],
        )
        t_aba_one = _write_transcript(self.agy_home, cid_aba_one, build_aba_steps())
        t_aba_two = _write_transcript(self.agy_home, cid_aba_two, build_aba_steps()[:2])
        importer.import_session(self.repo, 'agy', cid_aba_one, path=t_aba_one, env=self.env)
        importer.import_session(self.repo, 'agy', cid_aba_two, path=t_aba_two, env=self.env)
        _append_jsonl(t_aba_two, *build_aba_steps()[2:])
        importer.import_session(self.repo, 'agy', cid_aba_two, path=t_aba_two, env=self.env)

        conn = store.open_project_db(self.repo, self.env)
        try:
            aba_one_row = conn.execute(
                "SELECT at, context_tokens FROM checkpoints WHERE client='agy' AND session_id=?", (cid_aba_one,)
            ).fetchone()
            aba_two_row = conn.execute(
                "SELECT at, context_tokens FROM checkpoints WHERE client='agy' AND session_id=?", (cid_aba_two,)
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual((aba_one_row['at'], aba_one_row['context_tokens']), (float(req_sec + 2), None))
        self.assertEqual(
            (aba_two_row['at'], aba_two_row['context_tokens']), (aba_one_row['at'], aba_one_row['context_tokens'])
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
                with (
                    unittest.mock.patch.dict(os.environ, fake_env, clear=True),
                    unittest.mock.patch.object(
                        Path, 'home', side_effect=AssertionError('Path.home must not be called')
                    ),
                ):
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
                self.assertEqual(iso_env['MRCALL_KIT_HOME'], str(probe_home / '.config' / 'pa2s'))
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
            (tok_dir / 'antigravity-oauth-token-unified').symlink_to(
                live_home / '.gemini' / 'antigravity-cli' / 'token'
            )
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
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text(
                'ok', encoding='utf-8'
            )

            # 4. Direct live-home --out-dir rejected before creation
            with self.assertRaisesRegex(RuntimeError, 'Refusing output dir inside live user home'):
                native.main(
                    ['--out-dir', str(live_home / '.cache' / 'should_not_exist'), '--auth-home', str(good_auth)]
                )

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
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text(
                'ok', encoding='utf-8'
            )

            # 1. Pre-existing symlinked summary.json pointing into live home fails before subprocess or case dir creation
            out1 = root / 'out_sym_summary'
            out1.mkdir()
            (out1 / 'summary.json').symlink_to(live_home / 'leak_summary.json')
            with unittest.mock.patch.object(native.subprocess, 'run') as mock_run:
                with self.assertRaisesRegex(RuntimeError, 'Refusing symlinked summary file'):
                    native.main(
                        ['--out-dir', str(out1), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall']
                    )
                mock_run.assert_not_called()
            self.assertFalse((out1 / 'install_activate_uninstall').exists())

            # 2. Pre-existing symlinked case directory pointing into live home fails before subprocess
            out2 = root / 'out_sym_case'
            out2.mkdir()
            (out2 / 'install_activate_uninstall').symlink_to(live_home / 'leak_case')
            with unittest.mock.patch.object(native.subprocess, 'run') as mock_run:
                with self.assertRaisesRegex(RuntimeError, 'Refusing symlinked case dir'):
                    native.main(
                        ['--out-dir', str(out2), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall']
                    )
                mock_run.assert_not_called()

            # 3. Pre-existing symlinked _version_home is ignored; agy --version uses a fresh subdir inside out_dir
            out3 = root / 'out_sym_version'
            out3.mkdir()
            (out3 / '_version_home').symlink_to(live_home / 'leak_version')
            recorded_envs: list[dict[str, str]] = []

            def fake_subproc_run(cmd, **kwargs):
                recorded_envs.append(dict(kwargs.get('env') or {}))
                return subprocess.CompletedProcess(cmd, 0, stdout='1.5.30\n', stderr='')

            with (
                unittest.mock.patch.object(native.subprocess, 'run', side_effect=fake_subproc_run),
                unittest.mock.patch.dict(
                    native.CASE_FNS, {'install_activate_uninstall': lambda _o, _a: {'mode': 'ok'}}
                ),
            ):
                rc = native.main(
                    ['--out-dir', str(out3), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall']
                )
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
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text(
                'ok', encoding='utf-8'
            )
            linked_target = root / 'original_target.json'
            linked_target.write_text('DO_NOT_OVERWRITE', encoding='utf-8')
            out = root / 'out_hardlink'
            out.mkdir()
            summary = out / 'summary.json'
            os.link(linked_target, summary)
            self.assertEqual(summary.stat().st_nlink, 2)

            def fake_subproc_run(cmd, **_kwargs):
                return subprocess.CompletedProcess(cmd, 0, stdout='1.5.30\n', stderr='')

            with (
                unittest.mock.patch.object(native.subprocess, 'run', side_effect=fake_subproc_run),
                unittest.mock.patch.dict(
                    native.CASE_FNS, {'install_activate_uninstall': lambda _o, _a: {'mode': 'ok'}}
                ),
            ):
                rc = native.main(
                    ['--out-dir', str(out), '--auth-home', str(good_auth), '--case', 'install_activate_uninstall']
                )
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
                'BASH_ENV',
                'ENV',
                'CDPATH',
                'GLOBIGNORE',
                'ZDOTDIR',
                'PROMPT_COMMAND',
                'PYTHONSTARTUP',
                'PYTHONPATH',
                'PYTHONUSERBASE',
                'PYTHONHOME',
                'BASH_FUNC_probe%%',
                'CLAUDE_FOO',
                'OPENCODE_BAR',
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
                [
                    str(installer),
                    '--environment',
                    'agy',
                    '--features',
                    'doc-harness',
                    '--mode',
                    'copy',
                    '--on-exist',
                    'overwrite',
                    '--yes',
                    '--dry-run',
                ],
                env=iso,
                capture_output=True,
                text=True,
                check=True,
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
            (sym_tok_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').symlink_to(
                str(reg_file) + '/.'
            )
            sym_tok_slash_auth = root / 'sym_tok_slash_auth'
            (sym_tok_slash_auth / '.gemini' / 'antigravity-cli').mkdir(parents=True)
            (sym_tok_slash_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').symlink_to(
                str(reg_file) + '/'
            )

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
            (good_auth / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token-unified').write_text(
                'ok', encoding='utf-8'
            )
            nested_out = root / 'new_parent' / 'nested_out'

            def fake_subproc_run(cmd, **_kwargs):
                return subprocess.CompletedProcess(cmd, 0, stdout='1.5.30\n', stderr='')

            with (
                unittest.mock.patch.object(native.subprocess, 'run', side_effect=fake_subproc_run),
                unittest.mock.patch.dict(
                    native.CASE_FNS, {'install_activate_uninstall': lambda _o, _a: {'mode': 'ok'}}
                ),
            ):
                rc = native.main(
                    [
                        '--out-dir',
                        str(nested_out),
                        '--auth-home',
                        str(good_auth),
                        '--case',
                        'install_activate_uninstall',
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertTrue((nested_out / 'summary.json').is_file())


class TestAgyMixedHistoryAlignment(unittest.TestCase):
    """Regression coverage for interleaving session-bound and loose history entries in `_align_agy_prompts`."""

    def setUp(self):
        _freeze_time_limits(self)
        self._fresh_home()

    def _fresh_home(self):
        """An empty home, memory store and environment. A case that needs its own calls this again."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / 'home'
        self.kit_home = self.home / '.config' / 'pa2s'
        self.agy_home = self.home / '.gemini' / 'antigravity-cli'
        self.history = self.agy_home / 'history.jsonl'
        self.mem_home = self.base / 'mem-store'
        self.kit_home.mkdir(parents=True)
        self.agy_home.mkdir(parents=True)
        self.env = self._cli_env(self.home, self.kit_home, self.mem_home)

    def _two_repos(self):
        repos = {name: self.base / name for name in ('repo_a', 'repo_b')}
        for repo in repos.values():
            _repo(repo, profile=True)
        return repos

    @staticmethod
    def _subdirectory(repo):
        sub = repo / f'sub_{repo.name}'
        sub.mkdir()
        (sub / 'app.py').write_text('x = 1\n', encoding='utf-8')
        return sub

    def _session(self, cid, workspace):
        """agy's own record of a root session opened in `workspace`."""
        _init_summaries_db(self.agy_home, [(cid, cid, '', 0, json.dumps([workspace.as_uri()]))])

    def _transcript(self, cid, steps):
        return _write_transcript(self.agy_home, cid, steps)

    def _import(self, *projects, rebuild=False):
        for project in projects:
            _recall(self.env, 'import', '--project', project, *(['--rebuild'] if rebuild else []), check=True)

    def _search(self, project, text, operator=False):
        return _recall_json(self.env, 'search', '--project', project, *(['--operator'] if operator else []), text)

    def _show(self, project, ref):
        return _recall_json(self.env, 'show', ref, '--project', project)

    def _show_anywhere(self, ref):
        return _recall_json(self.env, 'show', ref, '--all-projects')

    def _assert_unknown(self, project, ref):
        self.assertEqual(_recall(self.env, 'show', ref, '--project', project, '--json').returncode, 1)

    def _reconcile(self, project, ref, to=None):
        outcome = ['--nothing'] if to is None else ['--to', to]
        _recall(self.env, 'reconcile', ref, *outcome, '--project', project, check=True)

    def _status(self, project):
        return _recall_json(self.env, 'status', '--project', project)

    def _store_count(self):
        return len(list((self.mem_home / 'projects').glob('*.sqlite')))

    @contextlib.contextmanager
    def _catalog(self):
        conn = sqlite3.connect(str(self.mem_home / 'catalog.sqlite'))
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _project_roots(self):
        with self._catalog() as conn:
            return [row[0] for row in conn.execute('SELECT root FROM projects')]

    def _forget_git_dir_of(self, root):
        """The catalog row as releases before the git directory was recorded wrote it."""
        with self._catalog() as conn:
            conn.execute('UPDATE projects SET common_dir=NULL, common_dir_ino=NULL WHERE root=?', (str(root),))

    def _pre_invocation(self, cid, workspace, transcript):
        """What agy injects before its next model call: the after-compaction text, once."""
        out = _hook(self.env, 'PreInvocation', _payload(cid, workspace, transcript)).stdout.strip()
        return json.loads(out)['injectSteps'][0]['systemMessage']['systemMessage'] if out else ''

    def _claude_session(self, name, cwd, prompt, answer):
        path = self.home / '.claude' / 'projects' / '-project' / f'{name}.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_claude_session(path, name, '2026-06-05T00:08:00Z', cwd.resolve(), prompt, answer)
        return path

    def _reconciled_claude_turn(self, repo, root):
        """A turn that now exists only in the store of `root`, reconciled to `docs/kept.md`."""
        session = self._claude_session('kept', repo, 'KeptPrompt', 'KeptAnswer')
        self._import(repo)
        ref = _reference_of(paths.project_db_path(root, env=self.env, ensure=False), 'KeptPrompt')
        self._reconcile(repo, ref, to='docs/kept.md')
        session.unlink()
        return ref

    def _seed_old_stores(self, roots, reconciled_to=None, git_dir_known=True):
        """Stores as releases that kept one per checkout wrote them, with every message reconciled.

        `roots` maps a checkout to the project root such a release used for it."""
        roots = {str(checkout.resolve()): str(root.resolve()) for checkout, root in roots.items()}

        def old_info(start=None, env=None):
            checkout = next((c for c in roots if str(start or '').startswith(c)), next(iter(roots)))
            return roots[checkout], False, checkout

        refs = {}
        with (
            unittest.mock.patch.dict(os.environ, self.env, clear=True),
            unittest.mock.patch.multiple(
                paths,
                project_root=lambda start=None, env=None: old_info(start)[0],
                canonical_project_root=lambda root, env=None: str(root),
                project_root_info=lambda start=None, env=None: old_info(start)[:2],
                project_worktree_info=old_info,
                project_alias_roots=lambda *args, **kwargs: [],
            ),
        ):
            for root in roots.values():
                importer.import_project(root)
            for root in roots.values():
                conn = store.open_project_db(root)
                state = 'reconciled' if reconciled_to else 'nothing-durable'
                conn.execute('UPDATE messages SET state=?, reconciled_to=?', (state, reconciled_to))
                refs.update((row[0], row[1]) for row in conn.execute('SELECT text, reference FROM messages'))
                conn.commit()
                conn.close()
        if not git_dir_known:
            for root in roots.values():
                self._forget_git_dir_of(root)
        return refs

    def _wait_for(self, marker, process):
        """Wait until another process says so through a file. The minute only ends a run that hangs."""
        give_up = time.time() + 60
        while not marker.exists():
            if process.poll() is not None or time.time() > give_up:
                process.kill()
                self.fail(f'no {marker.name} from the other process: {process.communicate()}')
            time.sleep(0.02)

    @contextlib.contextmanager
    def _each_transcript_check_takes(self, seconds):
        """Discovery spends `seconds` of its budget on every transcript it looks at."""
        lstat = Path.lstat

        def slow_lstat(path, *args, **kwargs):
            if path.name == 'transcript_full.jsonl' and any(
                frame.name == 'discover_session_files' for frame in traceback.extract_stack()
            ):
                self.now += seconds
            return lstat(path, *args, **kwargs)

        with unittest.mock.patch.object(Path, 'lstat', slow_lstat):
            yield

    @staticmethod
    def _impatient_store():
        """A busy database refuses at once instead of after the ten seconds a user waits."""
        connect = store._busy_connect

        def impatient(path):
            conn = connect(path)
            conn.execute('PRAGMA busy_timeout=50')
            return conn

        return unittest.mock.patch.object(store, '_busy_connect', impatient)

    def _forget_which_workspaces_were_worktrees(self):
        """`known_workspaces` as releases before its `is_worktree` column wrote it."""
        with self._catalog() as conn:
            rows = conn.execute('SELECT session_id, workspace_path, project_root FROM known_workspaces').fetchall()
            conn.execute('DROP TABLE known_workspaces')
            conn.execute(
                'CREATE TABLE known_workspaces(session_id TEXT NOT NULL, workspace_path TEXT NOT NULL, '
                'project_root TEXT NOT NULL, PRIMARY KEY(session_id, workspace_path))'
            )
            conn.executemany('INSERT INTO known_workspaces VALUES(?,?,?)', rows)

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
            kit_home = home / '.config' / 'pa2s'
            kit_home.mkdir(parents=True)
            agy_home = home / '.gemini' / 'antigravity-cli'
            agy_home.mkdir(parents=True)
            mem_home = base / 'mem-store'
            repo = base / 'repo'
            _repo(repo, profile=True)

            _init_summaries_db(agy_home, [(cid, 'Mixed', '', 0, json.dumps([repo.as_uri()]))])
            rendered_rows = [{**r, 'workspace': str(repo)} if r.get('workspace') == '{repo}' else r for r in hist_rows]
            _write_jsonl(agy_home / 'history.jsonl', *rendered_rows)
            tpath = _write_transcript(agy_home, cid, steps)
            env = {
                'HOME': str(home),
                'MRCALL_KIT_HOME': str(kit_home),
                'MRCALL_KIT_MEMORY_HOME': str(mem_home),
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                **{k: os.environ[k] for k in ('TMPDIR', 'SQLITE_TMPDIR') if os.environ.get(k)},
            }
            with unittest.mock.patch.dict(os.environ, env, clear=False):
                importer.import_session(repo, 'agy', cid, path=tpath, working_dir=str(repo), env=env)
                return _read(
                    store.open_project_db(repo, env),
                    "SELECT msg_id, origin, reference FROM messages WHERE client='agy' AND session_id=? ORDER BY at, rowid",
                    (cid,),
                )

    def test_interleaved_loose_and_session_identical_prompts_align_both(self):
        t0 = _utc(2026, 12, 11, 12, 0, 0)
        t1 = t0 + _secs(20)
        cid = 'cid-mixed-1'
        hist = [_typed('Repeat check', t0, '{repo}'), _typed('Repeat check', t1, '{repo}', cid)]
        steps = [
            _prompt(0, t0, 'Repeat check'),
            _reply(1, t0 + _secs(1), 'r0'),
            _prompt(2, t1, 'Repeat check'),
            _reply(3, t1 + _secs(1), 'r1'),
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
        rev_hist = [_typed('Repeat check', t0, '{repo}', cid), _typed('Repeat check', t1, '{repo}')]
        rev_rows = self._run_case(rev_hist, steps, cid=cid)
        self.assertEqual([r['origin'] for r in rev_rows], ['operator', 'operator'])
        self.assertNotEqual(rev_rows[0]['reference'], rev_rows[1]['reference'])

    def test_references_of_loose_repeated_and_lookalike_prompts_never_collide(self):
        # A loose entry, a repeat and a prompt whose text spells either prefix each have their own key.
        cid = 'cid-keys'
        prompts = [('ping', None), ('loose:ping', cid), ('Again', cid), ('Again', cid), ('Again:1', cid)]
        keys = ['loose:hist:ping', 'hist:loose:ping', 'hist:Again', 'occ:1:hist:Again', 'hist:Again:1']
        repo = self.base / 'repo'
        _repo(repo, profile=True)
        self._session(cid, repo)
        transcript = self._transcript(cid, [])
        start = _utc(2026, 12, 11, 13, 0, 0)

        def stored():
            hits = self._search(repo, 'ping', operator=True) + self._search(repo, 'Again', operator=True)
            return [(hit['text'], hit['reference']) for hit in sorted(hits, key=lambda hit: hit['at'])]

        for index, (text, bound_to) in enumerate(prompts):
            at = start + _secs(20 * index)
            _append_jsonl(self.history, _typed(text, at, repo, bound_to))
            _append_jsonl(transcript, _prompt(2 * index, at, text), _reply(2 * index + 1, at + _secs(1), 'done'))
            self._import(repo)
        expected = [(text, importer._reference('agy', cid, key)) for (text, _), key in zip(prompts, keys)]
        self.assertEqual(stored(), expected)
        self._import(repo, rebuild=True)
        self.assertEqual(stored(), expected)

    def test_history_only_root_recovered_and_subagent_and_corrupt_db_excluded(self):
        t0 = _utc(2026, 12, 11, 14, 0, 0)
        root_cid = 'cid-hist-root'
        child_cid = 'cid-hist-child'
        repo = self.base / 'repo'
        sub = repo / 'pkg'
        sub.mkdir(parents=True)
        _repo(repo, commit=False, profile=True)
        (sub / 'mod.py').write_text('x = 1\n', encoding='utf-8')
        _git(repo, 'add', 'pkg/mod.py', 'docs/.doc-profile')
        _git(repo, 'commit', '-q', '-m', 'init')

        _init_summaries_db(
            self.agy_home,
            [
                (root_cid, 'RootHistory', '', 0, json.dumps([repo.as_uri()])),
                (child_cid, 'ChildHistory', root_cid, 1, json.dumps([repo.as_uri()])),
            ],
            parents=[(child_cid, root_cid)],
        )
        hist_rows = [
            _typed('UniqueRootHistoryPromptAlpha', t0, sub, root_cid),
            _typed('UniqueChildHistoryPromptBeta', t0 + _secs(5), repo, child_cid),
        ]
        _write_jsonl(self.history, *hist_rows)
        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            importer.import_project(repo, env=self.env, clients=('agy',))
            conn = store.open_project_db(repo, self.env)
            try:
                sessions = {
                    r['session_id']
                    for r in conn.execute("SELECT session_id FROM sessions WHERE client='agy'").fetchall()
                }
                msgs = [
                    (r['session_id'], r['origin'], r['text'])
                    for r in conn.execute("SELECT session_id, origin, text FROM messages WHERE client='agy'").fetchall()
                ]
            finally:
                conn.close()
            self.assertEqual(sessions, {root_cid})
            self.assertEqual(msgs, [(root_cid, 'operator', 'UniqueRootHistoryPromptAlpha')])

            # Corrupt summaries DB must fail closed on a fresh store rather than leak subagent entries.
            (self.agy_home / 'conversation_summaries.db').write_bytes(b'corrupt db')
            env_corrupt = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(self.base / 'mem-store-corrupt'))
            with unittest.mock.patch.dict(os.environ, env_corrupt, clear=False):
                importer.import_project(repo, env=env_corrupt, clients=('agy',))
                corrupt_rows = _read(
                    store.open_project_db(repo, env_corrupt), "SELECT session_id FROM messages WHERE client='agy'"
                )
            self.assertEqual(corrupt_rows, [])

    def test_missing_summaries_db_fails_closed_for_transcripts_and_empty_brain_is_clean(self):
        t0 = _utc(2026, 12, 11, 16, 0, 0)
        child_cid = 'cid-child-no-db'
        (self.agy_home / 'brain').mkdir(parents=True)
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            # Empty brain/ with missing summaries DB must produce zero findings.
            self.assertEqual(list(agy_reader.discover_session_files(env=self.env)), [])

            # Child transcript with both matching history and planned write_file to repo must fail closed when DB is missing.
            _write_jsonl(self.history, _typed('ChildSecretPrompt', t0, repo, child_cid))
            self._transcript(
                child_cid,
                [_prompt(0, t0, 'ChildSecretPrompt'), _reply(1, t0 + _secs(1), 'done', writes=repo / 'app.py')],
            )
            importer.import_project(repo, env=self.env, clients=('agy',))
            self.assertEqual(
                _read(store.open_project_db(repo, self.env), "SELECT session_id FROM messages WHERE client='agy'"), []
            )
            with self.assertRaises(agy_reader.ReaderError):
                agy_reader.resolve_session_file(child_cid, env=self.env)
            cat = store.open_catalog_db(self.env)
            try:
                findings = cat.execute("SELECT kind FROM findings WHERE client='agy'").fetchall()
                self.assertTrue(any((f['kind'] == 'unreadable' for f in findings)))
            finally:
                cat.close()

    def test_history_only_multi_workspace_splits_by_entry_project(self):
        t0 = _utc(2026, 12, 11, 17, 0, 0)
        t1 = t0 + _secs(30)
        cid = 'cid-multi-ws-hist'
        repos = self._two_repos()
        subs = {name: self._subdirectory(repo) for name, repo in repos.items()}

        self._session(cid, repos['repo_a'])
        _write_jsonl(
            self.history,
            _typed('UniquePromptInRepoAlpha', t0, subs['repo_a'], cid),
            _typed('UniquePromptInRepoBeta', t1, subs['repo_b'], cid),
        )
        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            importer.import_project(repos['repo_a'], env=self.env, clients=('agy',))
            importer.import_project(repos['repo_b'], env=self.env, clients=('agy',))
            conn_a = store.open_project_db(repos['repo_a'], self.env)
            conn_b = store.open_project_db(repos['repo_b'], self.env)
            try:
                texts_a = [r['text'] for r in conn_a.execute("SELECT text FROM messages WHERE client='agy'").fetchall()]
                texts_b = [r['text'] for r in conn_b.execute("SELECT text FROM messages WHERE client='agy'").fetchall()]
            finally:
                conn_a.close()
                conn_b.close()
        self.assertEqual(texts_a, ['UniquePromptInRepoAlpha'])
        self.assertEqual(texts_b, ['UniquePromptInRepoBeta'])

    def test_cli_direct_import_missing_summaries_db_no_traceback(self):
        (self.agy_home / 'brain').mkdir(parents=True)
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        res = _recall(
            self.env,
            'import',
            '--project',
            repo,
            '--json',
            '--client',
            'agy',
            '--session',
            'missing-session',
            check=True,
        )
        self.assertEqual(res.stderr.strip(), '')
        self.assertEqual(json.loads(res.stdout), {'agy': {'files_unreadable': 1}})
        cat = store.open_catalog_db(self.env)
        try:
            findings = cat.execute("SELECT kind FROM findings WHERE client='agy'").fetchall()
            self.assertEqual([f['kind'] for f in findings], ['unreadable'])
        finally:
            cat.close()

        # Subagent session with summaries DB present must also emit a single-line error, never a traceback.
        _init_summaries_db(
            self.agy_home,
            [
                ('root-1', 'R', '', 0, json.dumps([repo.as_uri()])),
                ('child-1', 'C', 'root-1', 1, json.dumps([repo.as_uri()])),
            ],
            parents=[('child-1', 'root-1')],
        )
        res_sub = _recall(self.env, 'import', '--project', repo, '--json', '--client', 'agy', '--session', 'child-1')
        self.assertEqual(res_sub.returncode, 1)
        self.assertEqual(len(res_sub.stderr.strip().splitlines()), 1)
        self.assertNotIn('Traceback', res_sub.stderr)

    def test_incremental_second_workspace_answer_and_checkpoint_and_resume(self):
        t0 = _utc(2026, 12, 11, 19, 0, 0)
        t1 = t0 + _secs(30)
        t2 = t1 + _secs(10)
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
        repos = self._two_repos()
        subs = {name: self._subdirectory(repo) for name, repo in repos.items()}

        self._session(cid, repos['repo_a'])
        _write_jsonl(
            self.history,
            _typed('AlphaStartPrompt', t0, subs['repo_a'], cid),
            _typed('BetaSecondPrompt', t1, subs['repo_b'], cid),
        )
        steps_part1 = [
            _prompt(0, t0, 'AlphaStartPrompt'),
            _reply(1, t0 + _secs(1), 'AlphaFirstAnswer', tokens=50),
            _prompt(2, t1, 'BetaSecondPrompt'),
        ]
        steps_part2 = steps_part1 + [
            _reply(3, t1 + _secs(2), 'SecondProbeAnswer', tokens=120),
            _notice(4, t2, '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'),
            _reply(5, t2 + _secs(1), checkpoint_msg, tokens=140),
        ]
        self._transcript(cid, steps_part1)
        # First incremental search: repo_b has BetaSecondPrompt stored before answer arrives.
        b1 = self._search(repos['repo_b'], 'BetaSecondPrompt')
        self.assertEqual(len(b1), 1)
        self._import(repos['repo_a'])

        # Answer and Stop-continuation checkpoint arrive incrementally.
        self._transcript(cid, steps_part2)
        ans_b = self._search(repos['repo_b'], 'SecondProbeAnswer')
        ans_a = self._search(repos['repo_a'], 'SecondProbeAnswer')
        self.assertEqual([h['text'] for h in ans_b], ['SecondProbeAnswer'])
        self.assertEqual(ans_a, [])
        self.assertEqual(self._search(repos['repo_a'], 'BetaSecondPrompt'), [])
        self.assertEqual(self._search(repos['repo_b'], 'AlphaStartPrompt'), [])

        res_b = _recall_json(self.env, 'resume', '--project', repos['repo_b'], '--json')
        res_a = _recall_json(self.env, 'resume', '--project', repos['repo_a'], '--json')
        self.assertIsNotNone(res_b['checkpoint'])
        self.assertIn('RepoBetaState', res_b['checkpoint']['text'])
        self.assertIsNone(res_a['checkpoint'])

    def test_bound_prompt_preserves_turn_and_answer_after_transcript_removal_and_rebuild(self):
        t0 = _utc(2026, 12, 11, 20, 15, 0)
        cid = 'cid-bound-rebuild-turn'
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        self._session(cid, repo)
        _write_jsonl(self.history, _typed('BoundRebuildPrompt', t0, repo, cid))
        tpath = self._transcript(cid, [_prompt(0, t0, 'BoundRebuildPrompt'), _reply(1, t0 + _secs(1), 'BoundAnswer')])

        hits = self._search(repo, 'BoundRebuildPrompt', operator=True)
        self.assertEqual(len(hits), 1)
        ref = hits[0]['reference']
        init_show = self._show(repo, ref)
        self.assertEqual(init_show['turn_id'], 'turn-0')
        self.assertEqual(init_show['turn']['final_answer'], 'BoundAnswer')

        conn = store.open_project_db(repo, self.env)
        try:
            conn.execute("UPDATE messages SET state='reconciled', reconciled_to='docs/x.md' WHERE reference=?", (ref,))
            conn.commit()
        finally:
            conn.close()

        tpath.unlink()
        self._import(repo)
        inc_show = self._show(repo, ref)
        self.assertEqual(inc_show['turn_id'], 'turn-0')
        self.assertEqual(inc_show['turn']['final_answer'], 'BoundAnswer')
        self.assertEqual((inc_show['state'], inc_show['reconciled_to']), ('reconciled', 'docs/x.md'))

        self._import(repo, rebuild=True)
        reb_show = self._show(repo, ref)
        self.assertEqual(reb_show['turn_id'], 'turn-0')
        self.assertEqual(reb_show['turn']['final_answer'], 'BoundAnswer')
        self.assertEqual((reb_show['state'], reb_show['reconciled_to']), ('reconciled', 'docs/x.md'))

    def test_identical_prompts_two_seconds_apart_preserve_both_timestamps(self):
        t0 = _utc(2026, 12, 11, 20, 30, 0)
        t1 = t0 + _secs(2)
        for mode in ('loose_then_bound_later', 'both_bound_initially'):
            self._fresh_home()
            repo = self.base / 'repo'
            _repo(repo, profile=True)

            cid = f'cid-2s-{mode}'
            self._session(cid, repo)
            second_entry = _typed('CloseRepeatPrompt', t1, repo)
            if mode == 'both_bound_initially':
                second_entry['conversationId'] = cid
            _write_jsonl(self.history, _typed('CloseRepeatPrompt', t0, repo, cid), second_entry)
            tpath = self._transcript(cid, [_prompt(0, t1, 'CloseRepeatPrompt'), _reply(1, t1 + _secs(1), 'done')])

            pre = self._search(repo, 'CloseRepeatPrompt', operator=True)
            self.assertEqual(len(pre), 1)
            self.assertEqual(pre[0]['at'], t1.timestamp())

            if mode == 'loose_then_bound_later':
                _append_jsonl(self.history, _typed('CloseRepeatPrompt', t1, repo, cid))
            tpath.unlink()

            inc = self._search(repo, 'CloseRepeatPrompt', operator=True)
            self.assertEqual(sorted((r['at'] for r in inc)), [t0.timestamp(), t1.timestamp()], msg=mode)

            self._import(repo, rebuild=True)
            reb = self._search(repo, 'CloseRepeatPrompt', operator=True)
            self.assertEqual(sorted((r['at'] for r in reb)), [t0.timestamp(), t1.timestamp()], msg=mode)

    def test_stop_continuation_checkpoint_not_hijacked_by_future_other_workspace_prompt(self):
        t0 = _utc(2026, 12, 11, 20, 45, 0)
        t1 = t0 + _secs(30)
        t2 = t1 + _secs(10)
        t3 = t2 + _secs(4)
        checkpoint_msg = _hand_off('Keep RepoBetaStopIsolation isolated.')
        for mode in ('single_pass', 'incremental'):
            self._fresh_home()
            repos = self._two_repos()
            subs = {name: self._subdirectory(repo) for name, repo in repos.items()}

            cid = f'cid-stop-future-{mode}'
            self._session(cid, repos['repo_a'])
            hist_part1 = [
                _typed('AlphaStartPrompt', t0, subs['repo_a'], cid),
                _typed('BetaStopPrompt', t1, subs['repo_b'], cid),
            ]
            hist_part2 = hist_part1 + [_typed('AlphaFuturePrompt', t3, subs['repo_a'], cid)]
            steps_part1 = [
                _prompt(0, t0, 'AlphaStartPrompt'),
                _reply(1, t0 + _secs(1), 'AlphaFirstAnswer', tokens=50),
                _prompt(2, t1, 'BetaStopPrompt'),
                _reply(3, t1 + _secs(2), 'BetaAnswer', tokens=120),
            ]
            steps_part2 = steps_part1 + [
                _notice(4, t2, '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'),
                _reply(5, t2 + _secs(1), checkpoint_msg, tokens=140),
                _prompt(6, t3, 'AlphaFuturePrompt'),
                _reply(7, t3 + _secs(1), 'AlphaFutureAnswer', tokens=160),
            ]
            if mode == 'incremental':
                _write_jsonl(self.history, *hist_part1)
                self._transcript(cid, steps_part1)
                self._import(repos['repo_b'], repos['repo_a'])

            _write_jsonl(self.history, *hist_part2)
            self._transcript(cid, steps_part2)

            res_a = _recall_json(self.env, 'resume', '--project', repos['repo_a'], '--json')
            res_b = _recall_json(self.env, 'resume', '--project', repos['repo_b'], '--json')
            self.assertIsNone(res_a['checkpoint'], msg=mode)
            self.assertIsNotNone(res_b['checkpoint'], msg=mode)
            self.assertIn('RepoBetaStopIsolation', res_b['checkpoint']['text'])

    def test_cli_direct_import_missing_or_symlink_transcript_records_unreadable_finding(self):
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        _init_summaries_db(
            self.agy_home,
            [
                ('cid-missing-tr', 'Missing', '', 0, json.dumps([repo.as_uri()])),
                ('cid-symlink-tr', 'Symlink', '', 0, json.dumps([repo.as_uri()])),
            ],
        )
        outside = self.base / 'outside.jsonl'
        outside.write_text('{}\n', encoding='utf-8')
        sym_logs = self.agy_home / 'brain' / 'cid-symlink-tr' / '.system_generated' / 'logs'
        sym_logs.mkdir(parents=True)
        os.symlink(str(outside), str(sym_logs / 'transcript_full.jsonl'))

        for cid in ('cid-missing-tr', 'cid-symlink-tr'):
            res = _recall(
                self.env, 'import', '--project', repo, '--json', '--client', 'agy', '--session', cid, check=True
            )
            self.assertEqual(res.stderr.strip(), '')
            self.assertEqual(json.loads(res.stdout), {'agy': {'files_unreadable': 1}})

        cat = store.open_catalog_db(self.env)
        try:
            rows = cat.execute("SELECT path, kind FROM findings WHERE client='agy'").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all((r['kind'] == 'unreadable' for r in rows)))
            self.assertTrue(any(('cid-missing-tr' in r['path'] for r in rows)))
            self.assertTrue(any(('cid-symlink-tr' in r['path'] for r in rows)))
        finally:
            cat.close()

    def test_stop_continuation_incremental_same_second_subsecond_history_and_loose_history(self):
        t0 = _utc(2026, 12, 11, 21, 0, 0)
        t1 = t0 + _secs(30)
        t3 = t1 + _secs(4)
        checkpoint_msg = _hand_off('Keep RepoBetaCarried isolated.')
        for scenario in ('same_second_500ms', 'loose_history_incremental'):
            self._fresh_home()
            repos = self._two_repos()
            subs = {name: self._subdirectory(repo) for name, repo in repos.items()}

            cid = f'cid-inc-carry-{scenario}'
            if scenario == 'loose_history_incremental':
                self._session(cid, repos['repo_b'])
                hist_part1 = [_typed('BetaCarriedPrompt', t1, subs['repo_b'])]
                steps_part1 = [_prompt(0, t1, 'BetaCarriedPrompt'), _reply(1, t1, 'BetaAnswer', tokens=120)]
            else:
                self._session(cid, repos['repo_a'])
                hist_part1 = [
                    _typed('AlphaStartPrompt', t0, subs['repo_a'], cid),
                    _typed('BetaCarriedPrompt', _ms(t1) + 500, subs['repo_b'], cid),
                ]
                steps_part1 = [
                    _prompt(0, t0, 'AlphaStartPrompt'),
                    _reply(1, t0 + _secs(1), 'AlphaFirstAnswer', tokens=50),
                    _prompt(2, t1, 'BetaCarriedPrompt'),
                    _reply(3, t1, 'BetaAnswer', tokens=120),
                ]
            stop_at = t1 if scenario == 'same_second_500ms' else t1 + _secs(2)
            steps_part2 = steps_part1 + [
                _notice(
                    4, stop_at, '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>'
                ),
                _reply(5, stop_at, checkpoint_msg, tokens=140),
            ]
            hist_part2 = list(hist_part1)
            if scenario == 'loose_history_incremental':
                hist_part2.append(_typed('AlphaFuturePrompt', t3, subs['repo_a'], cid))
                steps_part2 += [
                    _prompt(6, t3, 'AlphaFuturePrompt'),
                    _reply(7, t3 + _secs(1), 'AlphaFutureAnswer', tokens=160),
                ]

            _write_jsonl(self.history, *hist_part1)
            self._transcript(cid, steps_part1)
            self._import(repos['repo_b'], repos['repo_a'])

            _write_jsonl(self.history, *hist_part2)
            self._transcript(cid, steps_part2)

            res_a = _recall_json(self.env, 'resume', '--project', repos['repo_a'], '--json')
            res_b = _recall_json(self.env, 'resume', '--project', repos['repo_b'], '--json')
            self.assertIsNone(res_a['checkpoint'], msg=scenario)
            self.assertIsNotNone(res_b['checkpoint'], msg=scenario)
            self.assertIn('RepoBetaCarried', res_b['checkpoint']['text'])

    def test_history_recovery_max_cardinality_matching_offsets_0_6_vs_4_9(self):
        t0 = _utc(2026, 12, 11, 21, 30, 0)
        cases = (('offsets_0_6_vs_4_9', (0.0, 6.0), (4.0, 9.0)), ('offsets_05_65_vs_6_9', (0.5, 6.5), (6.0, 9.0)))
        for label, hist_offsets, tr_offsets in cases:
            h_ats = [t0 + _secs(s) for s in hist_offsets]
            tr_ats = [t0 + _secs(s) for s in tr_offsets]
            self.assertEqual(
                match.match_timestamps([t.timestamp() for t in tr_ats], [t.timestamp() for t in h_ats]),
                [(0, 0), (1, 1)],
                msg=label,
            )
            cid = f'cid-bipartite-{label}'
            self._fresh_home()
            repo = self.base / 'repo'
            _repo(repo, profile=True)

            self._session(cid, repo)
            (self.history).write_text(
                ''.join((json.dumps(_typed('OffsetRepeatPrompt', dt, repo)) + '\n' for dt in h_ats)), encoding='utf-8'
            )
            tpath = self._transcript(
                cid,
                [
                    _prompt(0, tr_ats[0], 'OffsetRepeatPrompt'),
                    _reply(1, tr_ats[0] + _secs(1), 'r0'),
                    _prompt(2, tr_ats[1], 'OffsetRepeatPrompt'),
                    _reply(3, tr_ats[1] + _secs(1), 'r1'),
                ],
            )
            pre = self._search(repo, 'OffsetRepeatPrompt', operator=True)
            pre_sorted = sorted(((r['at'], r['reference']) for r in pre))
            self.assertEqual([item[0] for item in pre_sorted], [t.timestamp() for t in tr_ats], msg=label)
            orig_refs = [item[1] for item in pre_sorted]
            self.assertEqual(len(set(orig_refs)), 2, msg=label)

            (self.history).write_text(
                ''.join((json.dumps(_typed('OffsetRepeatPrompt', dt, repo, cid)) + '\n' for dt in h_ats)),
                encoding='utf-8',
            )
            tpath.unlink()

            mem_copy = self.base / 'mem-store-rebuild'
            shutil.copytree(self.mem_home, mem_copy)

            inc = self._search(repo, 'OffsetRepeatPrompt', operator=True)
            inc_sorted = sorted(((r['at'], r['reference']) for r in inc))
            self.assertEqual([item[0] for item in inc_sorted], [t.timestamp() for t in tr_ats], msg=label)
            self.assertEqual([item[1] for item in inc_sorted], orig_refs, msg=label)

            env_reb = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
            _recall(env_reb, 'import', '--project', repo, '--rebuild', check=True)
            reb = _recall_json(env_reb, 'search', '--project', repo, '--operator', '--json', 'OffsetRepeatPrompt')
            reb_sorted = sorted(((r['at'], r['reference']) for r in reb))
            self.assertEqual([item[0] for item in reb_sorted], [t.timestamp() for t in tr_ats], msg=label)
            self.assertEqual([item[1] for item in reb_sorted], orig_refs, msg=label)

    def test_stop_continuation_touch_only_and_intermediate_unmatched_turn_parity(self):
        t0 = _utc(2026, 12, 11, 22, 0, 0)
        t1 = t0 + _secs(20)
        t2 = t1 + _secs(20)
        t3 = t2 + _secs(10)
        checkpoint_msg = _hand_off('Parity between single-pass and incremental Stop attribution.')
        for scenario in ('touch_only_turn', 'intermediate_unmatched_turn', 'intermediate_unmatched_after_loose_b'):
            for mode in ('single_pass', 'incremental'):
                self._fresh_home()
                repos = self._two_repos()
                subs = {name: self._subdirectory(repo) for name, repo in repos.items()}

                cid = f'cid-{scenario}-{mode}'
                self._session(cid, repos['repo_a'])
                if scenario == 'touch_only_turn':
                    hist = [_typed('AlphaTouchPrompt', t0, subs['repo_a'], cid)]
                    steps_part1 = [
                        _prompt(0, t0, 'AlphaTouchPrompt'),
                        _reply(1, t0 + _secs(1), 'touched repo_b', tokens=50, writes=subs['repo_b'] / 'app.py'),
                    ]
                    steps_part2 = steps_part1 + [
                        _notice(
                            2,
                            t1,
                            '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>',
                        ),
                        _reply(3, t1 + _secs(1), checkpoint_msg, tokens=120),
                    ]
                    expected_owner = 'repo_a'
                else:
                    hist = [
                        _typed('AlphaOpenPrompt', t0, subs['repo_a'], cid),
                        _typed('BetaMatchedPrompt', t1, subs['repo_b'], cid),
                    ]
                    if scenario == 'intermediate_unmatched_after_loose_b':
                        hist.append(_typed('BetaLooseFollowup', t1 + _secs(5), subs['repo_b']))
                    steps_part1 = [
                        _prompt(0, t0, 'AlphaOpenPrompt'),
                        _reply(1, t0 + _secs(1), 'a0', tokens=40),
                        _prompt(2, t1, 'BetaMatchedPrompt'),
                        _reply(3, t1 + _secs(1), 'b1', tokens=60),
                    ]
                    if scenario == 'intermediate_unmatched_after_loose_b':
                        steps_part1 += [
                            _prompt(4, t1 + _secs(5), 'BetaLooseFollowup'),
                            _reply(5, t1 + _secs(6), 'b2', tokens=70),
                            _prompt(6, t2, 'UnmatchedMiddlePrompt'),
                            _reply(7, t2 + _secs(1), 'u2', tokens=80),
                        ]
                        stop_s0, stop_s1 = (8, 9)
                    else:
                        steps_part1 += [
                            _prompt(4, t2, 'UnmatchedMiddlePrompt'),
                            _reply(5, t2 + _secs(1), 'u2', tokens=80),
                        ]
                        stop_s0, stop_s1 = (6, 7)
                    steps_part2 = steps_part1 + [
                        _notice(
                            stop_s0,
                            t3,
                            '<mrcall-kit-memory kind="checkpoint-request">\nWrite hand-off.\n</mrcall-kit-memory>',
                        ),
                        _reply(stop_s1, t3 + _secs(1), checkpoint_msg, tokens=120),
                    ]
                    expected_owner = 'repo_b'

                _write_jsonl(self.history, *hist)
                if mode == 'incremental':
                    self._transcript(cid, steps_part1)
                    self._import(repos['repo_a'], repos['repo_b'])

                self._transcript(cid, steps_part2)
                res_a = _recall_json(self.env, 'resume', '--project', repos['repo_a'], '--json')
                res_b = _recall_json(self.env, 'resume', '--project', repos['repo_b'], '--json')
                other = 'repo_b' if expected_owner == 'repo_a' else 'repo_a'
                by_name = {'repo_a': res_a, 'repo_b': res_b}
                self.assertIsNotNone(by_name[expected_owner]['checkpoint'], msg=(scenario, mode))
                self.assertIsNone(by_name[other]['checkpoint'], msg=(scenario, mode))

    def test_history_recovery_preserves_original_10s_and_recovers_12s_repeat_from_4s_loose(self):
        t0 = _utc(2026, 12, 11, 22, 30, 0)
        h_first = t0 + _secs(4)
        tr_first = t0 + _secs(10)
        h_second = t0 + _secs(12)
        cid = 'cid-loose-4s-tr-10s-rep-12s'
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        self._session(cid, repo)
        _write_jsonl(self.history, _typed('Repeat4s10s12s', h_first, repo))
        tpath = self._transcript(
            cid, [_prompt(0, tr_first, 'Repeat4s10s12s'), _reply(1, tr_first + _secs(1), 'first-reply')]
        )

        pre = self._search(repo, 'Repeat4s10s12s', operator=True)
        self.assertEqual([r['at'] for r in pre], [tr_first.timestamp()])
        orig_ref = pre[0]['reference']

        # Client writes bound copy of +4s prompt plus distinct repeat at +12s, and transcript is deleted.
        _write_jsonl(
            self.history, _typed('Repeat4s10s12s', h_first, repo, cid), _typed('Repeat4s10s12s', h_second, repo, cid)
        )
        tpath.unlink()

        mem_copy = self.base / 'mem-store-rebuild'
        shutil.copytree(self.mem_home, mem_copy)

        inc = self._search(repo, 'Repeat4s10s12s', operator=True)
        inc_sorted = sorted(((r['at'], r['reference']) for r in inc))
        self.assertEqual([item[0] for item in inc_sorted], [tr_first.timestamp(), h_second.timestamp()])
        self.assertEqual(inc_sorted[0][1], orig_ref)
        self.assertNotEqual(inc_sorted[1][1], orig_ref)

        env_reb = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
        _recall(env_reb, 'import', '--project', repo, '--rebuild', check=True)
        reb = _recall_json(env_reb, 'search', '--project', repo, '--operator', '--json', 'Repeat4s10s12s')
        reb_sorted = sorted(((r['at'], r['reference']) for r in reb))
        self.assertEqual([item[0] for item in reb_sorted], [tr_first.timestamp(), h_second.timestamp()])
        self.assertEqual(reb_sorted[0][1], orig_ref)
        self.assertEqual(reb_sorted[1][1], inc_sorted[1][1])
        for env in (self.env, env_reb):
            kept = _recall_json(env, 'show', orig_ref, '--project', repo)
            self.assertEqual((kept['turn_id'], kept['turn']['final_answer']), ('turn-0', 'first-reply'))

    def test_unbound_history_does_not_move_or_promote_headless_turn_in_other_repo(self):
        t0 = _utc(2026, 12, 11, 23, 0, 0)
        t1 = t0 + _secs(5)
        cid_int = 'cid-interactive-repo-a'
        cid_head = 'cid-headless-repo-b'
        repos = self._two_repos()

        _init_summaries_db(
            self.agy_home,
            [
                (cid_int, 'InteractiveA', '', 0, json.dumps([repos['repo_a'].as_uri()])),
                (cid_head, 'HeadlessB', '', 0, json.dumps([repos['repo_b'].as_uri()])),
            ],
        )
        _write_jsonl(self.history, _typed('SharedHeadlessNeedle', t0, repos['repo_a']))
        self._transcript(
            cid_int, [_prompt(0, t0, 'SharedHeadlessNeedle'), _reply(1, t0 + _secs(1), 'InteractiveAnswerRepoAlpha')]
        )
        self._transcript(
            cid_head, [_prompt(0, t1, 'SharedHeadlessNeedle'), _reply(1, t1 + _secs(1), 'HeadlessAnswerRepoBeta')]
        )

        def _assert_isolation(check_env):
            hits_a = _recall_json(check_env, 'search', '--project', repos['repo_a'], '--json', 'SharedHeadlessNeedle')
            self.assertEqual([(h['session_id'], h['origin']) for h in hits_a], [(cid_int, 'operator')])
            ans_in_a = _recall_json(
                check_env, 'search', '--project', repos['repo_a'], '--json', 'HeadlessAnswerRepoBeta'
            )
            self.assertEqual(ans_in_a, [])

            hits_b = _recall_json(check_env, 'search', '--project', repos['repo_b'], '--json', 'SharedHeadlessNeedle')
            self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid_head, 'unknown')])
            self.assertEqual(
                _recall_json(
                    check_env, 'search', '--project', repos['repo_b'], '--operator', '--json', 'SharedHeadlessNeedle'
                ),
                [],
            )

        _assert_isolation(self.env)
        # Append the bound copy in repo_a; headless repo_b turn must remain unknown in repo_b across incremental and rebuild.
        _append_jsonl(self.history, _typed('SharedHeadlessNeedle', t0, repos['repo_a'], cid_int))
        _assert_isolation(self.env)

        self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
        _assert_isolation(self.env)

    def test_loose_to_bound_dedup_survives_65th_loose_occurrence_from_other_project(self):
        t0 = _utc(2026, 12, 11, 23, 30, 0)
        t64 = t0 + _secs(64)
        cid = 'cid-occ-64-loose'
        repos = {}
        for name in ('repo_other', 'repo_this'):
            repo = self.base / name
            _repo(repo, profile=True)
            repos[name] = repo

        self._session(cid, repos['repo_this'])
        hist_lines = [json.dumps(_typed('Occ64NeedlePrompt', t0 + _secs(k), repos['repo_other'])) for k in range(64)]
        hist_lines.append(json.dumps(_typed('Occ64NeedlePrompt', t64, repos['repo_this'])))
        (self.history).write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')
        tpath = self._transcript(cid, [_prompt(0, t64, 'Occ64NeedlePrompt'), _reply(1, t64 + _secs(1), 'done')])

        pre = self._search(repos['repo_this'], 'Occ64NeedlePrompt', operator=True)
        self.assertEqual(len(pre), 1)
        orig_ref = pre[0]['reference']

        # Bind the 65th occurrence to cid and delete the transcript.
        hist_lines[-1] = json.dumps(_typed('Occ64NeedlePrompt', t64, repos['repo_this'], cid))
        (self.history).write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')
        tpath.unlink()

        mem_copy = self.base / 'mem-store-rebuild'
        shutil.copytree(self.mem_home, mem_copy)

        inc = self._search(repos['repo_this'], 'Occ64NeedlePrompt', operator=True)
        self.assertEqual([(r['at'], r['reference']) for r in inc], [(t64.timestamp(), orig_ref)])

        env_reb = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
        _recall(env_reb, 'import', '--project', repos['repo_this'], '--rebuild', check=True)
        reb = _recall_json(
            env_reb, 'search', '--project', repos['repo_this'], '--operator', '--json', 'Occ64NeedlePrompt'
        )
        self.assertEqual([(r['at'], r['reference']) for r in reb], [(t64.timestamp(), orig_ref)])

    def test_previously_interactive_session_resumed_headlessly_does_not_cross_repos_via_unbound_history(self):
        t0 = _utc(2026, 12, 11, 23, 45, 0)
        t1 = t0 + _secs(20)
        cid_b = 'cid-interactive-then-headless-b'
        repos = self._two_repos()

        self._session(cid_b, repos['repo_b'])
        _write_jsonl(
            self.history,
            _typed('RepoBInitPrompt', t0, repos['repo_b'], cid_b),
            _typed('SharedResumePrompt', t1, repos['repo_a']),
        )
        self._transcript(
            cid_b,
            [
                _prompt(0, t0, 'RepoBInitPrompt'),
                _reply(1, t0 + _secs(1), 'InteractiveBReply'),
                _prompt(2, t1, 'SharedResumePrompt'),
                _reply(3, t1 + _secs(1), 'HeadlessBOnlyAnswer'),
            ],
        )

        def _assert_state():
            self.assertEqual(self._search(repos['repo_a'], 'SharedResumePrompt'), [])
            self.assertEqual(self._search(repos['repo_a'], 'HeadlessBOnlyAnswer'), [])
            hits_b = self._search(repos['repo_b'], 'SharedResumePrompt')
            self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid_b, 'unknown')])
            self.assertEqual(self._search(repos['repo_b'], 'SharedResumePrompt', operator=True), [])

        _assert_state()
        self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
        _assert_state()

    def test_late_command_binding_with_existing_rename_preserves_repeats_and_rebuild(self):
        t0 = _utc(2026, 12, 11, 23, 55, 0)
        h_first = t0 + _secs(4)
        tr_first = t0 + _secs(10)
        h_rename = t0 + _secs(6)
        cid_base = 'cid-rename-skill-order'
        for label, repeat_offset in (('repeat_12s', 12), ('repeat_8s', 8)):
            h_repeat = t0 + _secs(repeat_offset)
            expected_times = sorted([tr_first.timestamp(), h_repeat.timestamp()])
            self._fresh_home()
            repo = self.base / 'repo'
            _repo(repo, profile=True)

            cid = f'{cid_base}-{label}'
            self._session(cid, repo)
            _write_jsonl(
                self.history,
                _typed('/rename InitialTitle', h_rename, repo, cid, type='slash_command'),
                _typed('/skill ReviewNeedle', h_first, repo),
            )
            self._transcript(cid, [_prompt(0, tr_first, '/skill ReviewNeedle'), _reply(1, tr_first + _secs(1), 'done')])

            pre_skill = self._search(repo, 'ReviewNeedle', operator=True)
            self.assertEqual([r['at'] for r in pre_skill], [tr_first.timestamp()], msg=label)
            orig_skill_ref = pre_skill[0]['reference']
            pre_rename = self._search(repo, 'InitialTitle', operator=True)
            self.assertEqual(len(pre_rename), 1, msg=label)
            orig_rename_ref = pre_rename[0]['reference']

            # Bind the +4s /skill entry and add a distinct repeat (+12s or +8s) before /rename or after.
            _write_jsonl(
                self.history,
                _typed('/rename InitialTitle', h_rename, repo, cid, type='slash_command'),
                _typed('/skill ReviewNeedle', h_first, repo, cid),
                _typed('/skill ReviewNeedle', h_repeat, repo, cid),
            )
            mem_copy = self.base / 'mem-store-rebuild'
            shutil.copytree(self.mem_home, mem_copy)

            inc_skill = self._search(repo, 'ReviewNeedle', operator=True)
            inc_sorted = sorted(((r['at'], r['reference']) for r in inc_skill))
            self.assertEqual([item[0] for item in inc_sorted], expected_times, msg=label)
            inc_by_at = dict(inc_sorted)
            self.assertEqual(inc_by_at[tr_first.timestamp()], orig_skill_ref, msg=label)
            self.assertNotEqual(inc_by_at[h_repeat.timestamp()], orig_skill_ref, msg=label)

            env_reb = dict(self.env, MRCALL_KIT_MEMORY_HOME=str(mem_copy))
            _recall(env_reb, 'import', '--project', repo, '--rebuild', check=True)
            reb_skill = _recall_json(env_reb, 'search', '--project', repo, '--operator', '--json', 'ReviewNeedle')
            reb_sorted = sorted(((r['at'], r['reference']) for r in reb_skill))
            self.assertEqual([item[0] for item in reb_sorted], expected_times, msg=label)
            reb_by_at = dict(reb_sorted)
            self.assertEqual(reb_by_at[tr_first.timestamp()], orig_skill_ref, msg=label)
            self.assertEqual(reb_by_at[h_repeat.timestamp()], inc_by_at[h_repeat.timestamp()], msg=label)

            reb_rename = _recall_json(env_reb, 'search', '--project', repo, '--operator', '--json', 'InitialTitle')
            self.assertEqual([r['reference'] for r in reb_rename], [orig_rename_ref], msg=label)

    def test_headless_turn_after_workspace_switch_stays_in_new_repo_across_rebuild(self):
        t0 = _utc(2026, 12, 12, 0, 10, 0)
        t1 = t0 + _secs(20)
        cid = 'cid-switch-then-headless'
        repos = self._two_repos()

        self._session(cid, repos['repo_a'])
        _write_jsonl(self.history, _typed('BoundSwitchBPrompt', t0, repos['repo_b'], cid))
        steps = [_prompt(0, t0, 'BoundSwitchBPrompt'), _reply(1, t0 + _secs(1), 'BoundSwitchBReply')]
        tpath = self._transcript(cid, steps)

        # Initial import in both repos establishes cursor state in A and B after turn-0 in B.
        self._import(repos['repo_a'], repos['repo_b'])

        # Append a headless turn (no history entry, no file writes) while active workspace is repo_b.
        _append_jsonl(
            tpath, _prompt(2, t1, 'HeadlessAfterSwitchPrompt'), _reply(3, t1 + _secs(1), 'HeadlessAfterSwitchAnswer')
        )

        hook_payload = _payload(cid, repos['repo_b'], tpath)
        _hook(self.env, 'Stop', hook_payload)

        def _assert_headless_routing():
            hits_b = self._search(repos['repo_b'], 'HeadlessAfterSwitchPrompt')
            self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid, 'unknown')])
            ans_b = self._search(repos['repo_b'], 'HeadlessAfterSwitchAnswer')
            self.assertEqual(len(ans_b), 1)
            self.assertEqual(self._search(repos['repo_a'], 'HeadlessAfterSwitchPrompt'), [])
            self.assertEqual(self._search(repos['repo_a'], 'HeadlessAfterSwitchAnswer'), [])

        _assert_headless_routing()
        self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
        _assert_headless_routing()

    def test_compaction_in_switched_workspace_records_and_delivers_once_in_new_repo(self):
        t0 = _utc(2026, 12, 12, 0, 20, 0)
        t_comp = t0 + _secs(10)
        cid = 'cid-switch-compaction-b'
        repos = self._two_repos()

        self._session(cid, repos['repo_a'])
        _write_jsonl(self.history, _typed('SwitchedWorkspacePromptB', t0, repos['repo_b'], cid))
        tpath = self._transcript(
            cid, [_prompt(0, t0, 'SwitchedWorkspacePromptB'), _reply(1, t0 + _secs(2), 'Turn reply in B.', tokens=1200)]
        )

        self._import(repos['repo_a'], repos['repo_b'])

        _append_jsonl(tpath, _compaction(2, t_comp, '', tokens=300))

        pre_payload = _payload(cid, repos['repo_b'], tpath)
        hook_first = _hook(self.env, 'PreInvocation', pre_payload)
        injected = json.loads(hook_first.stdout)
        sys_msg = injected['injectSteps'][0]['systemMessage']['systemMessage']
        self.assertIn('<mrcall-kit-memory kind="after-compaction">', sys_msg)
        self.assertIn('SwitchedWorkspacePromptB', sys_msg)

        hook_second = _hook(self.env, 'PreInvocation', pre_payload)
        self.assertEqual(hook_second.stdout.strip(), '')

        status_a = self._status(repos['repo_a'])
        status_b = self._status(repos['repo_b'])
        self.assertEqual(len(status_a['compactions']), 0)
        self.assertEqual(len(status_b['compactions']), 1)
        self.assertEqual(status_b['after_compaction_deliveries'].get('agy'), 1)

        self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
        status_a_reb = self._status(repos['repo_a'])
        status_b_reb = self._status(repos['repo_b'])
        self.assertEqual(len(status_a_reb['compactions']), 0)
        self.assertEqual(len(status_b_reb['compactions']), 1)

    def test_late_binding_duplicate_skill_preserves_refs_and_no_duplicates_after_rebuild(self):
        t0 = _utc(2026, 12, 12, 0, 30, 0)
        t30 = t0 + _secs(30)
        cid = 'cid-late-bind-dup-skill'
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        self._session(cid, repo)
        _write_jsonl(self.history, _typed('/skill DupNeedle arg', t0, repo), _typed('/skill DupNeedle arg', t30, repo))
        self._transcript(
            cid,
            [
                _prompt(0, t0, '/skill DupNeedle arg'),
                _reply(1, t0 + _secs(1), 'first'),
                _prompt(2, t30, '/skill DupNeedle arg'),
                _reply(3, t30 + _secs(1), 'second'),
            ],
        )

        pre = self._search(repo, 'DupNeedle', operator=True)
        pre_sorted = sorted(((r['at'], r['reference']) for r in pre))
        self.assertEqual([at for at, _ref in pre_sorted], [t0.timestamp(), t30.timestamp()])
        ref_0, ref_1 = (pre_sorted[0][1], pre_sorted[1][1])
        self.assertNotEqual(ref_0, ref_1)

        # Bind +0s entry while +30s remains unbound, then rebuild and re-search.
        _write_jsonl(
            self.history, _typed('/skill DupNeedle arg', t0, repo, cid), _typed('/skill DupNeedle arg', t30, repo)
        )
        self._import(repo, rebuild=True)
        post = self._search(repo, 'DupNeedle', operator=True)
        post_sorted = sorted(((r['at'], r['reference']) for r in post))
        self.assertEqual(post_sorted, [(t0.timestamp(), ref_0), (t30.timestamp(), ref_1)])

    def test_catalog_upgrade_from_reference_keyed_agy_loose_matches_preserves_matches(self):
        t0 = _utc(2026, 12, 12, 0, 40, 0)
        t10 = t0 + _secs(10)
        t11 = t0 + _secs(11)
        cid = 'cid-legacy-catalog-upgrade'
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        self._session(cid, repo)
        _write_jsonl(self.history, _typed('/skill UpgradeNeedle arg', t0, repo))
        self._transcript(cid, [_prompt(0, t10, '/skill UpgradeNeedle arg'), _reply(1, t10, 'done')])

        initial = self._search(repo, 'UpgradeNeedle', operator=True)
        self.assertEqual([r['at'] for r in initial], [t10.timestamp()])
        orig_ref = initial[0]['reference']

        # Downgrade catalog.db agy_loose_matches to the legacy reference-keyed schema.
        cat_path = paths.catalog_db_path(self.env)
        cat_conn = sqlite3.connect(str(cat_path))
        try:
            cat_conn.execute('DROP TABLE agy_loose_matches')
            cat_conn.execute(
                (
                    """
                    CREATE TABLE agy_loose_matches(
                        project_root TEXT NOT NULL, session_id TEXT NOT NULL, reference TEXT NOT NULL,
                        matched_at REAL,
                        PRIMARY KEY(project_root, session_id, reference))
                """
                )
            )
            cat_conn.execute(
                'INSERT INTO agy_loose_matches(project_root, session_id, reference, matched_at) VALUES(?,?,?,?)',
                (str(repo), cid, orig_ref, t0.timestamp()),
            )
            cat_conn.commit()
        finally:
            cat_conn.close()

        # Late-bind +0s and append a second /skill command at +11s, then search -> upgrade catalog cleanly.
        _write_jsonl(
            self.history,
            _typed('/skill UpgradeNeedle arg', t0, repo, cid),
            _typed('/skill UpgradeNeedle arg', t11, repo, cid),
        )
        replayed = self._search(repo, 'UpgradeNeedle', operator=True)
        self.assertEqual(sorted((r['at'] for r in replayed)), [t10.timestamp(), t11.timestamp()])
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

        self._import(repo, rebuild=True)
        rebuilt = self._search(repo, 'UpgradeNeedle', operator=True)
        self.assertEqual(
            sorted(((r['at'], r['reference']) for r in rebuilt)),
            [(t10.timestamp(), orig_ref), (t11.timestamp(), ref_by_at[t11.timestamp()])],
        )

    def test_hook_that_runs_out_of_time_delivers_on_the_next_call(self):
        at = _utc(2026, 12, 12, 3, 0, 0)
        cid = 'cid-hook-limit'
        repo = self.base / 'repo'
        _repo(repo, profile=True)
        self._session(cid, repo)
        _write_jsonl(self.history, _typed('PromptBeforeCompaction', at, repo, cid))
        transcript = self._transcript(
            cid, [_prompt(0, at, 'PromptBeforeCompaction'), _reply(1, at, 'Done', tokens=1200), _compaction(2, at, '')]
        )

        def each_look_at_the_clock_takes_a_second():
            self.now += 1.0
            return self.now

        with unittest.mock.patch('time.monotonic', side_effect=each_look_at_the_clock_takes_a_second):
            self.assertEqual(self._pre_invocation(cid, repo, transcript), '')
        self.assertEqual(self._status(repo)['after_compaction_deliveries'].get('agy', 0), 0)
        self.assertIn('PromptBeforeCompaction', self._pre_invocation(cid, repo, transcript))

    def test_same_second_compaction_stays_in_owning_workspace_across_rebuild(self):
        same_sec = _utc(2026, 12, 12, 0, 50, 0)
        same_iso = _iso(same_sec)
        for variant, include_a_hist in (('bound_turn_a', True), ('headless_turn_a', False)):
            cid = f'cid-same-sec-compaction-{variant}'
            self._fresh_home()
            repos = self._two_repos()

            self._session(cid, repos['repo_a'])
            hist_lines = []
            if include_a_hist:
                hist_lines.append(json.dumps(_typed('TurnAPromptSameSec', same_sec, repos['repo_a'], cid)))
            (self.history).write_text('\n'.join(hist_lines) + '\n' if hist_lines else '', encoding='utf-8')
            reply_a = 'TurnAReplySameSec' if include_a_hist else (_hand_off('SameSecHeadlessA'))
            tpath = self._transcript(
                cid,
                [
                    _prompt(0, same_iso, 'TurnAPromptSameSec'),
                    _reply(1, same_iso, reply_a, tokens=1100),
                    _compaction(2, same_iso, '', tokens=250),
                ],
            )

            hook_payload = _payload(cid, repos['repo_a'], tpath)
            pre_a = _hook(self.env, 'PreInvocation', hook_payload)
            injected = json.loads(pre_a.stdout)
            self.assertIn(
                '<mrcall-kit-memory kind="after-compaction">',
                injected['injectSteps'][0]['systemMessage']['systemMessage'],
                msg=variant,
            )

            # Append a later Turn B sharing the exact same second-resolution timestamp.
            _append_jsonl(self.history, _typed('TurnBPromptSameSec', same_sec, repos['repo_b'], cid))
            _append_jsonl(
                tpath, _prompt(3, same_iso, 'TurnBPromptSameSec'), _reply(4, same_iso, 'TurnBReplySameSec', tokens=400)
            )

            for phase in ('incremental', 'rebuild'):
                if phase == 'rebuild':
                    self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
                st_a = self._status(repos['repo_a'])
                st_b = self._status(repos['repo_b'])
                self.assertEqual(len(st_a['compactions']), 1, msg=f'{variant}/{phase}')
                self.assertEqual(len(st_b['compactions']), 0, msg=f'{variant}/{phase}')

    def test_same_second_ambiguous_bound_prompt_keeps_headless_a_compaction_and_checkpoint_across_rebuild(self):
        same_sec = _utc(2026, 12, 12, 1, 0, 0)
        same_iso = _iso(same_sec)
        cid = 'cid-same-sec-ambig-bound'
        repos = self._two_repos()

        self._session(cid, repos['repo_a'])
        (self.history).write_text('', encoding='utf-8')
        reply_a = _hand_off('CheckpointOnlyForA')
        tpath = self._transcript(
            cid,
            [
                _prompt(0, same_iso, 'SharedSameSecPrompt'),
                _reply(1, same_iso, reply_a, tokens=1100),
                _compaction(2, same_iso, '', tokens=250),
            ],
        )

        st_a_init = self._status(repos['repo_a'])
        st_b_init = self._status(repos['repo_b'])
        self.assertEqual(len(st_a_init['compactions']), 1)
        self.assertEqual(len(st_b_init['compactions']), 0)

        # Append identical prompt in B bound to repo_b in the exact same recorded second.
        _append_jsonl(self.history, _typed('SharedSameSecPrompt', same_sec, repos['repo_b'], cid))
        _append_jsonl(tpath, _prompt(3, same_iso, 'SharedSameSecPrompt'), _reply(4, same_iso, 'ReplyInB', tokens=400))

        self._import(repos['repo_a'], repos['repo_b'], rebuild=True)

        st_a_reb = self._status(repos['repo_a'])
        st_b_reb = self._status(repos['repo_b'])
        self.assertEqual(len(st_a_reb['compactions']), 1)
        self.assertEqual(len(st_b_reb['compactions']), 0)

        hook_b = _hook(self.env, 'PreInvocation', _payload(cid, repos['repo_b'], tpath))
        self.assertEqual(hook_b.stdout.strip(), '')
        self.assertNotIn('CheckpointOnlyForA', hook_b.stdout)

    def test_same_second_unbound_b_history_does_not_match_headless_a_turn_or_compaction(self):
        same_sec = _utc(2026, 12, 12, 1, 10, 0)
        same_iso = _iso(same_sec)
        cid = 'cid-same-sec-unbound-b'
        repos = self._two_repos()

        self._session(cid, repos['repo_a'])
        _write_jsonl(
            self.history,
            _typed('BoundBPrompt', same_sec, repos['repo_b'], cid),
            _typed('HeadlessAUnboundCollision', same_sec, repos['repo_b']),
        )
        self._transcript(
            cid,
            [
                _prompt(0, same_iso, 'HeadlessAUnboundCollision'),
                _reply(1, same_iso, 'HeadlessAReply', tokens=1000),
                _compaction(2, same_iso, '', tokens=250),
                _prompt(3, same_iso, 'BoundBPrompt'),
                _reply(4, same_iso, 'BoundBReply', tokens=400),
            ],
        )

        for phase in ('incremental', 'rebuild'):
            if phase == 'rebuild':
                self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
            hits_a = self._search(repos['repo_a'], 'HeadlessAUnboundCollision')
            hits_b = self._search(repos['repo_b'], 'HeadlessAUnboundCollision')
            self.assertEqual([(h['session_id'], h['origin']) for h in hits_a], [(cid, 'unknown')], msg=phase)
            self.assertEqual(hits_b, [], msg=phase)

            st_a = self._status(repos['repo_a'])
            st_b = self._status(repos['repo_b'])
            self.assertEqual(len(st_a['compactions']), 1, msg=phase)
            self.assertEqual(len(st_b['compactions']), 0, msg=phase)

    def test_turnless_newer_bound_history_entry_switches_subsequent_headless_turn_and_compaction(self):
        t0 = _utc(2026, 12, 12, 1, 20, 0)
        t1 = t0 + _secs(10)
        t2 = t0 + _secs(20)
        cid = 'cid-turnless-history-switch'
        repos = self._two_repos()

        self._session(cid, repos['repo_a'])
        _write_jsonl(self.history, _typed('TurnAInitialPrompt', t0, repos['repo_a'], cid))
        tpath = self._transcript(
            cid, [_prompt(0, t0, 'TurnAInitialPrompt'), _reply(1, t0 + _secs(1), 'ReplyInA', tokens=500)]
        )

        self._import(repos['repo_a'], repos['repo_b'])

        # Record a turnless session-bound switch to repo_b, followed by a headless turn + compaction.
        _append_jsonl(self.history, _typed('/model gemini-4-neon', t1, repos['repo_b'], cid, type='slash_command'))
        _append_jsonl(
            tpath,
            _prompt(2, t2, 'HeadlessAfterTurnlessSwitch'),
            _reply(3, t2 + _secs(1), 'ReplyAfterSwitch', tokens=900),
            _compaction(4, t2 + _secs(2), '', tokens=200),
        )

        for phase in ('incremental', 'rebuild'):
            if phase == 'rebuild':
                self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
            hits_a = self._search(repos['repo_a'], 'HeadlessAfterTurnlessSwitch')
            hits_b = self._search(repos['repo_b'], 'HeadlessAfterTurnlessSwitch')
            self.assertEqual(hits_a, [], msg=phase)
            self.assertEqual([(h['session_id'], h['origin']) for h in hits_b], [(cid, 'unknown')], msg=phase)

            st_a = self._status(repos['repo_a'])
            st_b = self._status(repos['repo_b'])
            self.assertEqual(len(st_a['compactions']), 0, msg=phase)
            self.assertEqual(len(st_b['compactions']), 1, msg=phase)

    def test_unbound_history_outside_git_does_not_match_git_repo_prompt(self):
        t0 = _utc(2026, 12, 12, 1, 50, 0)
        cid = 'cid-unbound-outside-git'
        outside_dir = self.base / 'outside_non_git'
        outside_dir.mkdir()
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        self._session(cid, repo)
        _write_jsonl(self.history, _typed('OutsideLoosePrompt', t0, outside_dir))
        self._transcript(cid, [_prompt(0, t0, 'OutsideLoosePrompt'), _reply(1, t0 + _secs(1), 'reply')])

        for phase in ('import', 'rebuild'):
            rebuild = ['--rebuild'] if phase == 'rebuild' else []
            _recall(self.env, 'import', '--project', repo, *rebuild, check=True)
            op_hits = self._search(repo, 'OutsideLoosePrompt', operator=True)
            all_hits = self._search(repo, 'OutsideLoosePrompt')
            self.assertEqual(op_hits, [], msg=phase)
            self.assertEqual([(h['session_id'], h['origin']) for h in all_hits], [(cid, 'unknown')], msg=phase)

    def test_cross_repo_file_write_turn_attributes_checkpoint_and_compaction_to_both_repos(self):
        t0 = _utc(2026, 12, 12, 2, 0, 0)
        cid = 'cid-cross-repo-write-compaction'
        repos = self._two_repos()

        touched_b = str(repos['repo_b'] / 'touched.py')
        self._session(cid, repos['repo_a'])
        _write_jsonl(self.history, _typed('WriteIntoRepoB', t0, repos['repo_a'], cid))
        tpath = self._transcript(
            cid,
            [
                _prompt(0, t0, 'WriteIntoRepoB'),
                _reply(
                    1,
                    t0 + _secs(1),
                    (_hand_off('CrossRepoTouchCheckpoint')),
                    tokens=1200,
                    writes=touched_b,
                ),
                _compaction(2, t0 + _secs(2), '', tokens=250),
            ],
        )

        self._import(repos['repo_a'], repos['repo_b'])

        hook_b1 = _hook(self.env, 'PreInvocation', _payload(cid, repos['repo_b'], tpath))
        inj_b = json.loads(hook_b1.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
        self.assertIn('CrossRepoTouchCheckpoint', inj_b)

        hook_b2 = _hook(self.env, 'PreInvocation', _payload(cid, repos['repo_b'], tpath))
        self.assertEqual(hook_b2.stdout.strip(), '')

        for phase in ('fresh', 'rebuild'):
            if phase == 'rebuild':
                self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
            for repo_key in ('repo_a', 'repo_b'):
                st = self._status(repos[repo_key])
                self.assertEqual(len(st['compactions']), 1, msg=f'{phase}/{repo_key}')
                self.assertEqual(st['checkpoints'].get('agy', 0), 1, msg=f'{phase}/{repo_key}')

    def test_same_second_prompts_keep_turn_checkpoint_and_compaction_in_the_bound_repo(self):
        same_sec = _utc(2026, 12, 12, 2, 15, 0)
        text = 'ThreeSameSecPrompt'
        reply_b = f'ReplyThreeCycleB\n\n{_hand_off("CheckpointThreeCycleB")}'
        for bound_turn in range(3):
            for mode in ('fresh', 'incremental'):
                with self.subTest(bound_turn=bound_turn, mode=mode):
                    self._fresh_home()
                    repos = self._two_repos()
                    repo_a, repo_b = repos.values()
                    cid = 'cid-three-cycle'
                    self._session(cid, repo_a)
                    history, turns = [], []
                    for turn in range(3):
                        bound = turn == bound_turn
                        at_ms = _ms(same_sec) + 100 + 300 * turn
                        history.append(_typed(text, at_ms, repo_b, cid) if bound else _typed(text, at_ms, repo_a))
                        step = 3 * turn
                        turns.append([_prompt(step, same_sec, text)])
                        if bound:
                            turns[-1].append(_reply(step + 1, same_sec, reply_b, tokens=1200))
                            turns[-1].append(_compaction(step + 2, same_sec, '', tokens=250))
                        else:
                            turns[-1].append(_reply(step + 1, same_sec, f'ReplyOther{turn}', tokens=300))
                    transcript = self._transcript(cid, turns[0])
                    _write_jsonl(self.history, history[0])
                    if mode == 'incremental':
                        self._import(repo_a, repo_b)
                    _append_jsonl(self.history, *history[1:])
                    _append_jsonl(transcript, *turns[1], *turns[2])
                    self._import(repo_a, repo_b)

                    def assert_only_in_b(deliveries):
                        self.assertEqual(self._search(repo_a, 'ReplyThreeCycleB'), [])
                        self.assertEqual(len(self._search(repo_b, 'ReplyThreeCycleB')), 1)
                        for repo, count, delivered in ((repo_a, 0, 0), (repo_b, 1, deliveries)):
                            status = self._status(repo)
                            self.assertEqual(len(status['compactions']), count)
                            self.assertEqual(status['checkpoints'].get('agy', 0), count)
                            self.assertEqual(status['after_compaction_deliveries'].get('agy', 0), delivered)

                    assert_only_in_b(deliveries=0)
                    self.assertEqual(self._pre_invocation(cid, repo_a, transcript), '')
                    self.assertIn('CheckpointThreeCycleB', self._pre_invocation(cid, repo_b, transcript))
                    self.assertEqual(self._pre_invocation(cid, repo_b, transcript), '')
                    assert_only_in_b(deliveries=1)
                    self._import(repo_a, repo_b, rebuild=True)
                    assert_only_in_b(deliveries=1)

    def test_five_prompt_same_second_rebuild_preserves_b_ref_exclusivity_and_turn4_unknown(self):
        same_sec = _utc(2026, 6, 4, 10, 0, 0)
        same_iso = '2026-06-04T10:00:00Z'
        base_ms = _ms(same_sec)
        for order in (('repo_a', 'repo_b'), ('repo_b', 'repo_a')):
            cid = f'cid-five-rebuild-{order[0]}-{order[1]}'
            self._fresh_home()
            repos = self._two_repos()

            self._session(cid, repos['repo_a'])

            hist_lines = [
                json.dumps(_typed('FivePrompt Norm', base_ms + 100, repos['repo_a'])),
                json.dumps(_typed('FivePrompt Norm', base_ms + 200, repos['repo_b'], cid)),
                json.dumps(_typed('FivePrompt Norm', base_ms + 300, repos['repo_a'])),
                json.dumps(_typed('FivePrompt  Norm', base_ms + 400, repos['repo_a'], cid)),
                json.dumps(_typed('FivePrompt Norm', base_ms + 500, repos['repo_a'])),
                json.dumps(_typed('FivePrompt Norm', base_ms + 600, repos['repo_b'])),
            ]
            (self.history).write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')

            steps = []
            for t_i in range(5):
                prompt_text = 'FivePrompt  Norm' if t_i == 3 else 'FivePrompt Norm'
                steps.append(_prompt(len(steps), same_iso, prompt_text))
                steps.append(_reply(len(steps), same_iso, f'ReplyFiveTurn{t_i}'))
            self._transcript(cid, steps)

            for proj_name in order:
                self._import(repos[proj_name])

            ans_b = self._search(repos['repo_b'], 'FivePrompt', operator=True)
            self.assertEqual(len(ans_b), 1, msg=str(order))
            b_ref = ans_b[0]['reference']
            self.assertTrue(b_ref.startswith('op-'), msg=str(ans_b))
            self.assertEqual(ans_b[0]['locator'], f'agy:{cid}:msg:msg-2', msg=str(ans_b))

            def _assert_five_state(tag):
                show_b = _recall(self.env, 'show', b_ref, '--project', repos['repo_b'], check=True)
                self.assertIn('ReplyFiveTurn1', show_b.stdout, msg=f'{order}/{tag}')
                self.assertNotIn('ReplyFiveTurn4', show_b.stdout, msg=f'{order}/{tag}')

                self.assertEqual(_recall(self.env, 'show', b_ref, '--project', repos['repo_a']).returncode, 1)

                ops_a = self._search(repos['repo_a'], 'FivePrompt', operator=True)
                self.assertEqual(
                    {item['locator'] for item in ops_a},
                    {f'agy:{cid}:msg:msg-0', f'agy:{cid}:msg:msg-6'},
                    msg=f'{order}/{tag}',
                )
                self.assertNotIn(b_ref, {item['reference'] for item in ops_a}, msg=f'{order}/{tag}')

                st_a = self._status(repos['repo_a'])
                self.assertEqual(
                    st_a['counts']['agy'], {'operator': {'imported': 2}, 'unknown': {'n/a': 1}}, msg=f'{order}/{tag}'
                )

            _assert_five_state('fresh')

            for rb_idx in (1, 2):
                self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
                _assert_five_state(f'rebuild-{rb_idx}')

    def test_rebuild_with_saved_loose_anchor_does_not_bind_later_b_entry_into_a_owned_turn(self):
        same_sec = _utc(2026, 6, 4, 11, 0, 0)
        same_iso = '2026-06-04T11:00:00Z'
        base_ms = _ms(same_sec)
        reply_ckpt = 'ReplyLateBoundB\n\n' + _hand_off('CheckpointLateBoundB')
        for vname, b_offset_ms in (('b_after', 400), ('b_before', 50)):
            cid = f'cid-saved-loose-{vname}'
            self._fresh_home()
            repos = self._two_repos()

            self._session(cid, repos['repo_a'])

            hist_a = json.dumps(_typed('TwoSamePrompts', base_ms + 100, repos['repo_a']))
            (self.history).write_text(hist_a + '\n', encoding='utf-8')
            steps = [
                _prompt(0, same_iso, 'TwoSamePrompts'),
                _reply(1, same_iso, 'ReplyTurnZeroA', tokens=300),
                _prompt(2, same_iso, 'TwoSamePrompts'),
                _reply(3, same_iso, reply_ckpt, tokens=1200),
                _compaction(4, same_iso, '', tokens=250),
            ]
            tpath = self._transcript(cid, steps)

            self._import(repos['repo_a'], repos['repo_b'])

            _append_jsonl(self.history, _typed('TwoSamePrompts', base_ms + b_offset_ms, repos['repo_b'], cid))

            self._import(repos['repo_a'], repos['repo_b'], rebuild=True)

            ans_a = self._search(repos['repo_a'], 'ReplyLateBoundB')
            ans_b = self._search(repos['repo_b'], 'ReplyLateBoundB')
            self.assertEqual(ans_a, [], msg=vname)
            self.assertEqual(len(ans_b), 1, msg=vname)

            st_a = self._status(repos['repo_a'])
            st_b = self._status(repos['repo_b'])
            self.assertEqual(len(st_a['compactions']), 0, msg=vname)
            self.assertEqual(len(st_b['compactions']), 1, msg=vname)
            self.assertEqual(st_a['checkpoints'].get('agy', 0), 0, msg=vname)
            self.assertEqual(st_b['checkpoints'].get('agy', 0), 1, msg=vname)

            hook_a = _hook(self.env, 'PreInvocation', _payload(cid, repos['repo_a'], tpath))
            self.assertEqual(hook_a.stdout.strip(), '', msg=vname)

            hook_b = _hook(self.env, 'PreInvocation', _payload(cid, repos['repo_b'], tpath))
            inj_b = json.loads(hook_b.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
            self.assertIn('CheckpointLateBoundB', inj_b, msg=vname)

    def test_rebuild_preserves_reference_identity_and_reconciliation_state_across_repos(self):
        same_sec = _utc(2026, 6, 4, 12, 0, 0)
        same_iso = '2026-06-04T12:00:00Z'
        base_ms = _ms(same_sec)
        for mark_in in ('repo_b', 'repo_a'):
            for order in (('repo_a', 'repo_b'), ('repo_b', 'repo_a')):
                cid = f'cid-cross-reconcile-{mark_in}-{order[0]}-{order[1]}'
                tag = f'{mark_in}/{order[0]}->{order[1]}'
                self._fresh_home()
                repos = self._two_repos()

                self._session(cid, repos['repo_b'])

                _write_jsonl(self.history, _typed('CrossStoreReconcile', base_ms + 400, repos['repo_b'], cid))
                initial_steps = [
                    _prompt(0, same_iso, 'CrossStoreReconcile'),
                    _reply(1, same_iso, 'ReplyCrossTurn0', writes=repos['repo_a'] / 'app.py'),
                ]
                tpath = self._transcript(cid, initial_steps)

                for proj_name in order:
                    self._import(repos[proj_name])

                ops_init_b = self._search(repos['repo_b'], 'CrossStoreReconcile', operator=True)
                self.assertEqual(len(ops_init_b), 1, msg=tag)
                orig_ref = ops_init_b[0]['reference']

                for check_proj in ('repo_a', 'repo_b'):
                    data_init = self._show(repos[check_proj], orig_ref)
                    self.assertEqual(data_init['turn_id'], 'turn-0', msg=f'{tag}/init/{check_proj}')
                    self.assertEqual(
                        data_init['turn']['final_answer'], 'ReplyCrossTurn0', msg=f'{tag}/init/{check_proj}'
                    )

                self._reconcile(repos[mark_in], orig_ref)

                _append_jsonl(self.history, _typed('CrossStoreReconcile', base_ms + 50, repos['repo_a'], cid))
                later_steps = [_prompt(2, same_iso, 'CrossStoreReconcile'), _reply(3, same_iso, 'ReplyCrossTurn1')]
                _append_jsonl(tpath, *later_steps)

                for rb_idx in (1, 2):
                    for proj_name in order:
                        self._import(repos[proj_name], rebuild=True)
                    rb_tag = f'{tag}/rebuild-{rb_idx}'

                    data_a = self._show(repos['repo_a'], orig_ref)
                    self.assertEqual(data_a['turn_id'], 'turn-0', msg=rb_tag)
                    self.assertEqual(data_a['msg_id'], 'msg-0', msg=rb_tag)
                    self.assertEqual(data_a['turn']['final_answer'], 'ReplyCrossTurn0', msg=rb_tag)
                    self.assertEqual(
                        data_a['state'], 'nothing-durable' if mark_in == 'repo_a' else 'imported', msg=rb_tag
                    )

                    data_b = self._show(repos['repo_b'], orig_ref)
                    self.assertEqual(data_b['turn_id'], 'turn-0', msg=rb_tag)
                    self.assertEqual(data_b['msg_id'], 'msg-0', msg=rb_tag)
                    self.assertEqual(data_b['turn']['final_answer'], 'ReplyCrossTurn0', msg=rb_tag)
                    self.assertEqual(
                        data_b['state'], 'nothing-durable' if mark_in == 'repo_b' else 'imported', msg=rb_tag
                    )

                    ops_a = self._search(repos['repo_a'], 'CrossStoreReconcile', operator=True)
                    self.assertEqual(
                        {item['locator'] for item in ops_a},
                        {f'agy:{cid}:msg:msg-0', f'agy:{cid}:msg:msg-2'},
                        msg=rb_tag,
                    )
                    by_loc_a = {item['locator']: item['reference'] for item in ops_a}
                    self.assertEqual(by_loc_a[f'agy:{cid}:msg:msg-0'], orig_ref, msg=rb_tag)
                    ref_turn1 = by_loc_a[f'agy:{cid}:msg:msg-2']
                    self.assertNotEqual(ref_turn1, orig_ref, msg=rb_tag)

                    data_t1_a = self._show(repos['repo_a'], ref_turn1)
                    self.assertEqual(data_t1_a['turn_id'], 'turn-1', msg=rb_tag)
                    self.assertEqual(data_t1_a['msg_id'], 'msg-2', msg=rb_tag)
                    self.assertEqual(data_t1_a['turn']['final_answer'], 'ReplyCrossTurn1', msg=rb_tag)
                    self.assertEqual(data_t1_a['state'], 'imported', msg=rb_tag)

                    self._assert_unknown(repos['repo_b'], ref_turn1)

                    ops_b = self._search(repos['repo_b'], 'CrossStoreReconcile', operator=True)
                    self.assertEqual(len(ops_b), 1, msg=rb_tag)
                    self.assertEqual(ops_b[0]['locator'], f'agy:{cid}:msg:msg-0', msg=rb_tag)
                    self.assertEqual(ops_b[0]['reference'], orig_ref, msg=rb_tag)

    def test_history_only_reconciliation_survives_transcript_arrival_and_rebuilds(self):
        t0 = _utc(2026, 6, 4, 13, 0, 0)
        t0_iso = '2026-06-04T13:00:00Z'
        t0_ms = _ms(t0)
        cid = 'cid-hist-to-transcript-reconcile'
        repo = self.base / 'repo'
        _repo(repo, profile=True)

        self._session(cid, repo)
        _write_jsonl(self.history, _typed('HistToTranscriptPrompt', t0_ms, repo, cid))

        self._import(repo)
        ops = self._search(repo, 'HistToTranscriptPrompt', operator=True)
        self.assertEqual(len(ops), 1)
        orig_ref = ops[0]['reference']
        self.assertTrue(ops[0]['locator'].startswith(f'agy:{cid}:msg:hist-'), msg=str(ops[0]))

        self._reconcile(repo, orig_ref)
        pre = self._show(repo, orig_ref)
        self.assertEqual(pre['state'], 'nothing-durable')

        self._transcript(cid, [_prompt(0, t0_iso, 'HistToTranscriptPrompt'), _reply(1, t0_iso, 'ReplyHistArrived')])

        for rb_idx in (1, 2):
            self._import(repo, rebuild=True)
            post = self._show(repo, orig_ref)
            self.assertEqual(post['msg_id'], 'msg-0', msg=f'rebuild-{rb_idx}')
            self.assertEqual(post['turn_id'], 'turn-0', msg=f'rebuild-{rb_idx}')
            self.assertEqual(post['turn']['final_answer'], 'ReplyHistArrived', msg=f'rebuild-{rb_idx}')
            self.assertEqual(post['state'], 'nothing-durable', msg=f'rebuild-{rb_idx}')

    def test_incremental_import_reserves_issued_bound_ref_from_other_repo_across_rebuild(self):
        t0 = _utc(2026, 6, 4, 14, 0, 0)
        t0_iso = '2026-06-04T14:00:00Z'
        t1_iso = '2026-06-04T14:00:02Z'
        t0_ms = _ms(t0)
        for order in (('repo_a', 'repo_b'), ('repo_b', 'repo_a')):
            cid = f'cid-inc-reserve-{order[0]}-{order[1]}'
            self._fresh_home()
            repos = self._two_repos()

            self._session(cid, repos['repo_a'])

            _write_jsonl(self.history, _typed('IncReservePrompt', t0_ms + 100, repos['repo_a']))
            steps = [_prompt(0, t0_iso, 'IncReservePrompt'), _reply(1, t0_iso, 'ReplyIncPin0')]
            tpath = self._transcript(cid, steps)

            self._import(repos['repo_a'])

            _append_jsonl(self.history, _typed('IncReservePrompt', t0_ms + 400, repos['repo_b'], cid))

            self._import(repos['repo_b'])
            ops_b = self._search(repos['repo_b'], 'IncReservePrompt', operator=True)
            self.assertEqual(len(ops_b), 1, msg=str(order))
            self.assertEqual(ops_b[0]['locator'], f'agy:{cid}:msg:msg-0', msg=str(order))
            b_ref = ops_b[0]['reference']

            later = [_prompt(2, t1_iso, 'IncReservePrompt'), _reply(3, t1_iso, 'ReplyIncPin1')]
            _append_jsonl(tpath, *later)

            self._import(repos['repo_a'], repos['repo_b'])

            def _assert_reserved(phase):
                self._assert_unknown(repos['repo_a'], b_ref)

                data_b = self._show(repos['repo_b'], b_ref)
                self.assertEqual(data_b['msg_id'], 'msg-0', msg=f'{order}/{phase}')
                self.assertEqual(data_b['turn_id'], 'turn-0', msg=f'{order}/{phase}')
                self.assertEqual(data_b['turn']['final_answer'], 'ReplyIncPin0', msg=f'{order}/{phase}')

                ops_a = self._search(repos['repo_a'], 'IncReservePrompt', operator=True)
                self.assertNotIn(b_ref, {item['reference'] for item in ops_a}, msg=f'{order}/{phase}')

                ans_a = self._search(repos['repo_a'], 'ReplyIncPin1')
                ans_b = self._search(repos['repo_b'], 'ReplyIncPin1')
                self.assertEqual(ans_a, [], msg=f'{order}/{phase}')
                self.assertEqual(len(ans_b), 1, msg=f'{order}/{phase}')

            _assert_reserved('incremental')

            for rb_idx in (1, 2):
                for proj_name in order:
                    self._import(repos[proj_name], rebuild=True)
                _assert_reserved(f'rebuild-{rb_idx}')

    def test_rebuild_preserves_reconciled_turn_after_linked_worktree_removed(self):
        t0 = _utc(2026, 6, 4, 15, 0, 0)
        t0_iso = '2026-06-04T15:00:00Z'
        t1_iso = '2026-06-04T15:00:10Z'
        t0_ms = _ms(t0)
        t1_ms = t0_ms + 10000
        cid = 'cid-removed-worktree-reconcile'
        repos = self._two_repos()

        wt_a = self.base / 'wt_a'
        _git(repos['repo_a'], 'worktree', 'add', '-q', '-b', 'feat-wt', wt_a)

        self._session(cid, repos['repo_b'])

        _write_jsonl(
            self.history,
            _typed('StartInRepoB', t0_ms, repos['repo_b'], cid),
            _typed('SwitchToWorktreeA', t1_ms, wt_a, cid),
        )
        self._transcript(
            cid,
            [
                _prompt(0, t0_iso, 'StartInRepoB'),
                _reply(1, t0_iso, 'ReplyRepoB'),
                _prompt(2, t1_iso, 'SwitchToWorktreeA'),
                _reply(3, t1_iso, 'ReplyWorktreeA'),
            ],
        )

        self._import(repos['repo_a'], repos['repo_b'])

        ops_a = self._search(repos['repo_a'], 'SwitchToWorktreeA', operator=True)
        self.assertEqual(len(ops_a), 1)
        self.assertEqual(ops_a[0]['locator'], f'agy:{cid}:msg:msg-2')
        op_ref = ops_a[0]['reference']

        self._reconcile(repos['repo_a'], op_ref)
        _git(repos['repo_a'], 'worktree', 'remove', '--force', wt_a)

        def _assert_worktree_turn(phase):
            data_a = self._show(repos['repo_a'], op_ref)
            self.assertEqual(data_a['msg_id'], 'msg-2', msg=phase)
            self.assertEqual(data_a['turn_id'], 'turn-1', msg=phase)
            self.assertEqual(data_a['turn']['final_answer'], 'ReplyWorktreeA', msg=phase)
            self.assertEqual(data_a['state'], 'nothing-durable', msg=phase)

            self._assert_unknown(repos['repo_b'], op_ref)

        _assert_worktree_turn('before-rebuild')

        for rb_idx in (1, 2):
            self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
            _assert_worktree_turn(f'rebuild-{rb_idx}')

        _git(repos['repo_b'], 'worktree', 'add', '-q', '-b', 'feat-wt-b', wt_a)
        cid_reuse = 'cid-reuse-b'
        self._session(cid_reuse, wt_a)
        t2_ms = t1_ms + 20000
        t2_iso = '2026-06-04T15:00:30Z'
        _append_jsonl(self.history, _typed('DisplayReuseB', t2_ms, wt_a, cid_reuse))
        self._transcript(cid_reuse, [_prompt(0, t2_iso, 'DisplayReuseB'), _reply(1, t2_iso, 'ReplyReuseWorktreeB')])
        self._import(repos['repo_b'])

        def _assert_reuse_b(phase):
            reuse_b = self._search(repos['repo_b'], 'ReplyReuseWorktreeB')
            reuse_a = self._search(repos['repo_a'], 'ReplyReuseWorktreeB')
            self.assertEqual(len(reuse_b), 1, msg=phase)
            self.assertEqual(reuse_a, [], msg=phase)

        for rb_idx in (1, 2):
            self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
            _assert_worktree_turn(f'reuse-live-{rb_idx}')
            _assert_reuse_b(f'reuse-live-{rb_idx}')

        _git(repos['repo_b'], 'worktree', 'remove', '--force', wt_a)

        for rb_idx in (1, 2):
            self._import(repos['repo_a'], repos['repo_b'], rebuild=True)
            _assert_worktree_turn(f'reuse-removed-{rb_idx}')
            _assert_reuse_b(f'reuse-removed-{rb_idx}')

    def test_nested_git_repository_switch_keeps_inner_turn_in_inner_repo(self):
        t0 = _utc(2026, 6, 4, 16, 0, 0)
        t0_iso = '2026-06-04T16:00:00Z'
        t1_iso = '2026-06-04T16:00:10Z'
        t2_iso = '2026-06-04T16:00:20Z'
        t0_ms = _ms(t0)
        t1_ms = t0_ms + 10000
        t2_ms = t0_ms + 20000

        outer = self.base / 'outer'
        _repo(outer, ['outer.py'], profile=True)

        inner = outer / 'inner'
        _repo(inner, ['inner.py'], profile=True)

        cid_tr = 'cid-nested-transcript'
        cid_hist = 'cid-nested-histonly'
        _init_summaries_db(
            self.agy_home,
            [
                (cid_tr, 'NestedTranscript', '', 0, json.dumps([outer.as_uri()])),
                (cid_hist, 'NestedHistOnly', '', 0, json.dumps([outer.as_uri()])),
            ],
        )

        _write_jsonl(
            self.history,
            _typed('OuterStartPrompt', t0_ms, outer, cid_tr),
            _typed('DisplayInnerTurn', t1_ms, inner, cid_tr),
            _typed('DisplayOuterHistOnly', t0_ms, outer, cid_hist),
            _typed('DisplayInnerHistOnly', t1_ms, inner, cid_hist),
        )
        tpath = self._transcript(
            cid_tr,
            [
                _prompt(0, t0_iso, 'OuterStartPrompt'),
                _reply(1, t0_iso, 'ReplyOuterTurn'),
                _prompt(2, t1_iso, 'DisplayInnerTurn'),
                _reply(3, t1_iso, 'ReplyNestedInner'),
            ],
        )

        def _assert_nested(phase, expect_followup=False):
            in_tr = self._search(inner, 'ReplyNestedInner')
            out_tr = self._search(outer, 'ReplyNestedInner')
            self.assertEqual(len(in_tr), 1, msg=phase)
            self.assertEqual(out_tr, [], msg=phase)

            in_hist = self._search(inner, 'DisplayInnerHistOnly', operator=True)
            out_hist = self._search(outer, 'DisplayInnerHistOnly', operator=True)
            self.assertEqual(len(in_hist), 1, msg=phase)
            self.assertEqual(out_hist, [], msg=phase)

            if expect_followup:
                in_fu = self._search(inner, 'ReplyInnerFollowUp')
                out_fu = self._search(outer, 'ReplyInnerFollowUp')
                self.assertEqual(len(in_fu), 1, msg=phase)
                self.assertEqual(out_fu, [], msg=phase)

        self._import(outer, inner)
        _assert_nested('fresh')

        _append_jsonl(self.history, _typed('DisplayInnerFollowUp', t2_ms, inner, cid_tr))
        _append_jsonl(tpath, *[_prompt(4, t2_iso, 'DisplayInnerFollowUp'), _reply(5, t2_iso, 'ReplyInnerFollowUp')])

        self._import(outer, inner)
        _assert_nested('incremental', expect_followup=True)

        self._import(outer, inner, rebuild=True)
        _assert_nested('rebuild', expect_followup=True)

    def test_git_init_in_subdir_moves_turn_to_new_repo_on_rebuild(self):
        t0 = _utc(2026, 6, 4, 17, 0, 0)
        t0_iso = '2026-06-04T17:00:00Z'
        t0_ms = _ms(t0)
        cid = 'cid-subdir-git-init'

        outer = self.base / 'outer'
        _repo(outer, ['outer.py'], profile=True)

        sub = outer / 'sub'
        sub.mkdir()
        self._session(cid, sub)

        _write_jsonl(self.history, _typed('SubdirMovePrompt', t0_ms, sub, cid))
        self._transcript(cid, [_prompt(0, t0_iso, 'SubdirMovePrompt'), _reply(1, t0_iso, 'ReplySubdirMove')])

        self._import(outer)
        pre_out = self._search(outer, 'ReplySubdirMove')
        self.assertEqual(len(pre_out), 1)

        _repo(sub, ['sub.py'], profile=True)

        self._import(outer, sub, rebuild=True)

        post_out = self._search(outer, 'ReplySubdirMove')
        post_sub = self._search(sub, 'ReplySubdirMove')
        self.assertEqual(post_out, [])
        self.assertEqual(len(post_sub), 1)

    def test_rebuild_preserves_reconciled_turn_when_nested_repo_reuses_worktree_path(self):
        t0 = _utc(2026, 6, 4, 19, 0, 0)
        t0_iso = '2026-06-04T19:00:00Z'
        t1_iso = '2026-06-04T19:00:10Z'
        t2_iso = '2026-06-04T19:00:30Z'
        t0_ms = _ms(t0)
        t1_ms = t0_ms + 10000
        t2_ms = t0_ms + 30000
        cid = 'cid-nested-reuse-worktree'

        repo_a = self.base / 'repo_a'
        _repo(repo_a, profile=True)

        repo_b = repo_a / 'nested_b'
        _repo(repo_b, ['nested.py'], profile=True)

        wt_a = self.base / 'wt_a'
        _git(repo_a, 'worktree', 'add', '-q', '-b', 'feat-a', wt_a)
        self._session(cid, repo_a)

        _write_jsonl(
            self.history,
            _typed('StartInRepoA', t0_ms, repo_a, cid),
            _typed('SwitchToWtAForNestedTest', t1_ms, wt_a, cid),
        )
        self._transcript(
            cid,
            [
                _prompt(0, t0_iso, 'StartInRepoA'),
                _reply(1, t0_iso, 'ReplyNestedA0'),
                _prompt(2, t1_iso, 'SwitchToWtAForNestedTest'),
                _reply(3, t1_iso, 'ReplyWorktreeNestedA'),
            ],
        )
        self._import(repo_a)
        ops_a = self._search(repo_a, 'SwitchToWtAForNestedTest', operator=True)
        self.assertEqual(len(ops_a), 1)
        op_ref = ops_a[0]['reference']
        self._reconcile(repo_a, op_ref)

        _git(repo_a, 'worktree', 'remove', '--force', wt_a)
        _git(repo_b, 'worktree', 'add', '-q', '-b', 'feat-nested-b', wt_a)
        cid_reuse = 'cid-nested-b-reuse'
        self._session(cid_reuse, wt_a)
        _append_jsonl(self.history, _typed('DisplayNestedB', t2_ms, wt_a, cid_reuse))
        self._transcript(cid_reuse, [_prompt(0, t2_iso, 'DisplayNestedB'), _reply(1, t2_iso, 'ReplyNestedReuseB')])
        self._import(repo_b)

        def _assert_state(phase):
            data_a = self._show(repo_a, op_ref)
            self.assertEqual(data_a['msg_id'], 'msg-2', msg=phase)
            self.assertEqual(data_a['turn_id'], 'turn-1', msg=phase)
            self.assertEqual(data_a['turn']['final_answer'], 'ReplyWorktreeNestedA', msg=phase)
            self.assertEqual(data_a['state'], 'nothing-durable', msg=phase)
            self._assert_unknown(repo_b, op_ref)
            search_b = self._search(repo_b, 'ReplyNestedReuseB')
            search_a = self._search(repo_a, 'ReplyNestedReuseB')
            self.assertEqual(len(search_b), 1, msg=phase)
            self.assertEqual(search_a, [], msg=phase)

        for rb_idx in (1, 2):
            self._import(repo_a, repo_b, rebuild=True)
            _assert_state(f'live-{rb_idx}')

        _git(repo_b, 'worktree', 'remove', '--force', wt_a)
        for rb_idx in (1, 2):
            self._import(repo_a, repo_b, rebuild=True)
            _assert_state(f'removed-{rb_idx}')

    def test_catalog_upgrade_keeps_a_removed_worktrees_turn_whatever_takes_its_path(self):
        # A catalog from before `is_worktree` cannot tell that the path was a worktree of `repo_a`.
        t0 = _utc(2026, 6, 4, 20, 0, 0)
        for place, successor in (
            ('beside', 'worktree of repo_b'),
            ('inside', 'worktree of repo_b'),
            ('inside', 'repository'),
            ('inside', 'directory, then repository'),
        ):
            with self.subTest(place=place, successor=successor):
                self._fresh_home()
                repos = self._two_repos()
                repo_a, repo_b = repos.values()
                worktree = (self.base if place == 'beside' else repo_a) / 'wt'
                _git(repo_a, 'worktree', 'add', '-q', '-b', 'feat', worktree)
                cid = 'cid-upgrade'
                self._session(cid, repo_a)
                _write_jsonl(
                    self.history,
                    _typed('StartInMain', t0, repo_a, cid),
                    _typed('InWorktree', t0 + _secs(10), worktree, cid),
                )
                self._transcript(
                    cid,
                    [
                        _prompt(0, t0, 'StartInMain'),
                        _reply(1, t0, 'ReplyMain'),
                        _prompt(2, t0 + _secs(10), 'InWorktree'),
                        _reply(3, t0 + _secs(10), 'ReplyWorktree'),
                    ],
                )
                self._import(repo_a)
                ref = self._search(repo_a, 'InWorktree', operator=True)[0]['reference']
                self._reconcile(repo_a, ref)
                self._forget_which_workspaces_were_worktrees()
                _git(repo_a, 'worktree', 'remove', '--force', worktree)
                other = worktree
                if successor == 'worktree of repo_b':
                    _git(repo_b, 'worktree', 'add', '-q', '-b', 'feat-b', worktree)
                    other = repo_b
                elif successor == 'repository':
                    _repo(worktree, profile=True)
                else:
                    worktree.mkdir()
                    self._import(repo_a)
                    _repo(worktree, profile=True)
                self._session('cid-successor', worktree)
                _append_jsonl(self.history, _typed('AfterReuse', t0 + _secs(30), worktree, 'cid-successor'))
                self._transcript(
                    'cid-successor',
                    [
                        _prompt(0, t0 + _secs(30), 'AfterReuse'),
                        _reply(1, t0 + _secs(30), 'ReplyAfterReuse'),
                    ],
                )
                for _ in range(2):
                    self._import(repo_a, other, rebuild=True)
                    kept = self._show(repo_a, ref)
                    self.assertEqual((kept['msg_id'], kept['turn_id']), ('msg-2', 'turn-1'))
                    self.assertEqual(kept['turn']['final_answer'], 'ReplyWorktree')
                    self.assertEqual(kept['state'], 'nothing-durable')
                    self._assert_unknown(other, ref)
                    self.assertEqual(len(self._search(other, 'ReplyAfterReuse')), 1)
                    self.assertEqual(self._search(repo_a, 'ReplyAfterReuse'), [])

    def test_partial_move_with_unresolved_workspace_preserves_unresolved_turn_on_rebuild(self):
        t0 = _utc(2026, 6, 4, 21, 0, 0)
        t0_iso = '2026-06-04T21:00:00Z'
        t1_iso = '2026-06-04T21:00:10Z'
        t0_ms = _ms(t0)
        t1_ms = t0_ms + 10000
        cid = 'cid-partial-move-unresolved'
        whole = 'cid-whole-move'

        outer = self.base / 'outer'
        _repo(outer, ['outer.py'], profile=True)

        sub = outer / 'sub'
        sub.mkdir()
        wt_2 = self.base / 'wt_2'
        _git(outer, 'worktree', 'add', '-q', '-b', 'feat-two', wt_2)

        self._session(cid, sub)
        self._session(whole, sub)

        _write_jsonl(
            self.history, _typed('SubMovedPrompt', t0_ms, sub, cid), _typed('UnresolvedPrompt', t1_ms, wt_2, cid),
            _typed('WholeMovedPrompt', t1_ms + 10000, sub, whole),
        )
        whole_at = '2026-06-04T21:00:20Z'
        whole_path = self._transcript(
            whole, [_prompt(0, whole_at, 'WholeMovedPrompt'), _reply(1, whole_at, _hand_off('MovedWithItsSession'))]
        )
        tpath = self._transcript(
            cid,
            [
                _prompt(0, t0_iso, 'SubMovedPrompt'),
                _reply(1, t0_iso, 'ReplySubMoved'),
                _prompt(2, t1_iso, 'UnresolvedPrompt'),
                _reply(3, t1_iso, 'ReplyUnresolved'),
            ],
        )

        self._import(outer)
        ops_moved = self._search(outer, 'SubMovedPrompt', operator=True)
        ops_unres = self._search(outer, 'UnresolvedPrompt', operator=True)
        self.assertEqual(len(ops_moved), 1)
        self.assertEqual(len(ops_unres), 1)
        op_moved = ops_moved[0]['reference']
        op_unresolved = ops_unres[0]['reference']
        self._reconcile(outer, op_unresolved)

        op_whole = self._search(outer, 'WholeMovedPrompt', operator=True)[0]['reference']
        self.assertEqual(self._status(outer)['checkpoints']['agy'], 1)

        Path(tpath).unlink()
        whole_path.unlink()
        _repo(sub, ['sub.py'], profile=True)

        _git(outer, 'worktree', 'remove', '--force', wt_2)
        wt_2.mkdir()

        for rb_idx in (1, 2):
            self._import(outer, sub, rebuild=True)

            self._assert_unknown(outer, op_moved)
            search_moved_outer = self._search(outer, 'ReplySubMoved')
            self.assertEqual(search_moved_outer, [], msg=f'rebuild-{rb_idx}')

            moved_sub_data = self._show(sub, op_moved)
            self.assertEqual(moved_sub_data['origin'], 'operator', msg=f'rebuild-{rb_idx}')
            self.assertEqual(moved_sub_data['text'], 'SubMovedPrompt', msg=f'rebuild-{rb_idx}')

            unres_data = self._show(outer, op_unresolved)
            self.assertEqual(unres_data['msg_id'], 'msg-2', msg=f'rebuild-{rb_idx}')
            self.assertEqual(unres_data['turn_id'], 'turn-1', msg=f'rebuild-{rb_idx}')
            self.assertEqual(unres_data['turn']['final_answer'], 'ReplyUnresolved', msg=f'rebuild-{rb_idx}')
            self.assertEqual(unres_data['state'], 'nothing-durable', msg=f'rebuild-{rb_idx}')

            self._assert_unknown(sub, op_unresolved)

            # The session whose only prompt moved leaves nothing behind, its hand-off included.
            self._assert_unknown(outer, op_whole)
            self.assertEqual(self._show(sub, op_whole)['text'], 'WholeMovedPrompt', msg=f'rebuild-{rb_idx}')
            self.assertEqual(self._status(outer)['checkpoints'].get('agy', 0), 0, msg=f'rebuild-{rb_idx}')

    def test_folding_nested_repo_into_parent_moves_turn_to_parent_on_rebuild(self):
        t0 = _utc(2026, 6, 4, 22, 0, 0)
        t0_iso = '2026-06-04T22:00:00Z'
        t0_ms = _ms(t0)
        cid = 'cid-fold-nested-parent'

        outer = self.base / 'outer'
        _repo(outer, ['outer.py'], profile=True)

        inner = outer / 'inner'
        _repo(inner, ['inner.py'], profile=True)

        self._session(cid, inner)
        _write_jsonl(self.history, _typed('FoldIntoParentPrompt', t0_ms, inner, cid))
        self._transcript(cid, [_prompt(0, t0_iso, 'FoldIntoParentPrompt'), _reply(1, t0_iso, 'ReplyFoldInner')])

        self._import(inner)
        ops_inner = self._search(inner, 'FoldIntoParentPrompt', operator=True)
        self.assertEqual(len(ops_inner), 1)
        op_ref = ops_inner[0]['reference']
        self._assert_unknown(outer, op_ref)

        shutil.rmtree(inner / '.git')
        for rb_idx in (1, 2):
            self._import(outer, rebuild=True)
            data = self._show(outer, op_ref)
            self.assertEqual(data['text'], 'FoldIntoParentPrompt', msg=f'rebuild-{rb_idx}')
            self.assertEqual(data['turn']['final_answer'], 'ReplyFoldInner', msg=f'rebuild-{rb_idx}')

    def test_write_into_any_worktree_of_a_repo_touches_that_repo(self):
        # git prints these paths raw, so a name may end in a space or hold a line break.
        cid = 'cid-touch-worktrees'
        repo_a, repo_b = self.base / 'repo_a', self.base / 'repo\rb'
        _repo(repo_a, profile=True)
        _repo(repo_b, profile=True)
        checkouts = [repo_b, self.base / 'wt_plain', self.base / 'wt_space ', self.base / 'wt_nl\nline']
        for index, worktree in enumerate(checkouts[1:]):
            _git(repo_b, 'worktree', 'add', '-q', '-b', f'feat-{index}', worktree)
        self._session(cid, repo_a)
        steps = []
        for index, checkout in enumerate(checkouts):
            at = _utc(2026, 6, 4, 23, 30, 10 * index)
            _append_jsonl(self.history, _typed(f'Touch{index}', at, repo_a, cid))
            steps += [
                _prompt(2 * index, at, f'Touch{index}'),
                _reply(2 * index + 1, at, f'ReplyTouch{index}', writes=checkout / 'app.py'),
            ]
        self._transcript(cid, steps)
        self._import(repo_a, repo_b)
        for rebuilt in (False, True):
            if rebuilt:
                self._import(repo_b, rebuild=True)
            for project in (repo_a, repo_b, checkouts[1]):
                for index, checkout in enumerate(checkouts):
                    with self.subTest(rebuilt=rebuilt, project=project.name, written_in=checkout.name):
                        self.assertEqual(len(self._search(project, f'ReplyTouch{index}')), 1)

    def test_stale_unregistered_worktree_reused_as_new_repo_does_not_leak_touches_to_former_repo(self):
        t0 = _utc(2026, 6, 4, 23, 40, 0)
        t0_iso = '2026-06-04T23:40:00Z'
        t0_ms = _ms(t0)
        cid = 'cid-stale-unregistered-wt'

        repo_a = self.base / 'repo_a'
        repo_b = self.base / 'repo_b'
        _repo(repo_a, profile=True)
        _repo(repo_b, profile=True)
        wt_b = self.base / 'wt_b'
        _git(repo_b, 'worktree', 'add', '-q', '-b', 'feat-stale-b', wt_b)
        shutil.rmtree(wt_b)
        _repo(wt_b, profile=True)

        c_edit = wt_b / 'c_edit.py'
        c_edit.write_text('c = 1\n', encoding='utf-8')
        self._session(cid, repo_a)
        _write_jsonl(self.history, _typed('TouchRepoC', t0_ms, repo_a, cid))
        self._transcript(cid, [_prompt(0, t0_iso, 'TouchRepoC'), _reply(1, t0_iso, 'ReplyStaleWtC', writes=c_edit)])

        for proj in (repo_a, wt_b, repo_b):
            self._import(proj, rebuild=True)

        self.assertEqual(len(self._search(repo_a, 'ReplyStaleWtC')), 1)
        self.assertEqual(len(self._search(wt_b, 'ReplyStaleWtC')), 1)
        self.assertEqual(self._search(repo_b, 'ReplyStaleWtC'), [])

    def test_write_file_into_nested_repo_does_not_attribute_turn_to_parent_repo(self):
        t0 = _utc(2026, 6, 4, 23, 55, 0)
        t0_iso = '2026-06-04T23:55:00Z'
        t0_ms = _ms(t0)
        cid = 'cid-nested-touch-exclusion'

        repo_x = self.base / 'repo_x'
        outer = self.base / 'outer'
        nested = outer / 'nested'
        _repo(repo_x, profile=True)
        _repo(outer, profile=True)
        _repo(nested, profile=True)

        nested_edit = nested / 'nested_edit.py'
        nested_edit.write_text('n = 1\n', encoding='utf-8')
        self._session(cid, repo_x)
        _write_jsonl(self.history, _typed('TouchNestedPrompt', t0_ms, repo_x, cid))
        self._transcript(
            cid, [_prompt(0, t0_iso, 'TouchNestedPrompt'), _reply(1, t0_iso, 'ReplyOnlyNested', writes=nested_edit)]
        )

        for phase in ('fresh', 'rebuild'):
            flag = ['--rebuild'] if phase == 'rebuild' else []
            for proj in (repo_x, nested, outer):
                _recall(self.env, 'import', '--project', proj, *flag, check=True)
            self.assertEqual(len(self._search(repo_x, 'ReplyOnlyNested')), 1, msg=phase)
            self.assertEqual(len(self._search(nested, 'ReplyOnlyNested')), 1, msg=phase)
            self.assertEqual(self._search(outer, 'ReplyOnlyNested'), [], msg=phase)

    def test_agy_workspace_trailing_space_does_not_route_to_unrelated_repo(self):
        t0 = _utc(2026, 6, 4, 23, 56, 0)
        t0_iso = '2026-06-04T23:56:00Z'
        t0_ms = _ms(t0)
        cid = 'cid-trailing-space-workspace'

        repo_plain = self.base / 'worktree'
        repo_space = self.base / 'worktree '
        _repo(repo_plain, profile=True)
        _repo(repo_space, profile=True)

        _init_summaries_db(self.agy_home, [(cid, 'TrailingSpaceWs', '', 0, json.dumps([str(repo_space)]))])
        _write_jsonl(self.history, _typed('TrailingSpacePrompt', t0_ms, repo_space, cid))
        self._transcript(cid, [_prompt(0, t0_iso, 'TrailingSpacePrompt'), _reply(1, t0_iso, 'ReplyTrailingSpaceOnly')])

        for phase in ('fresh', 'rebuild'):
            flag = ['--rebuild'] if phase == 'rebuild' else []
            for proj in (repo_plain, repo_space):
                _recall(self.env, 'import', '--project', proj, *flag, check=True)
            self.assertEqual(len(self._search(repo_space, 'ReplyTrailingSpaceOnly')), 1, msg=phase)
            self.assertEqual(self._search(repo_plain, 'ReplyTrailingSpaceOnly'), [], msg=phase)

    def test_rebuild_preserves_reconciled_touched_worktree_turn_after_transcript_and_worktree_removed(self):
        t0 = _utc(2026, 6, 4, 23, 57, 0)
        t1 = _utc(2026, 6, 4, 23, 57, 5)
        t0_iso, t1_iso = ('2026-06-04T23:57:00Z', '2026-06-04T23:57:05Z')
        t0_ms, t1_ms = (_ms(t0), _ms(t1))
        cid = 'cid-deleted-touched-wt-rebuild'

        repos = self._two_repos()

        wt_b = self.base / 'wt_b'
        _git(repos['repo_b'], 'worktree', 'add', '-q', '-b', 'feat-b', wt_b)
        (wt_b / 'sub').mkdir()
        edited = wt_b / 'sub' / 'edited.py'
        edited.write_text('b = 1\n', encoding='utf-8')

        self._session(cid, repos['repo_a'])
        _write_jsonl(
            self.history,
            _typed('PromptInRepoA', t0_ms, repos['repo_a'], cid),
            _typed('PromptTouchWtB', t1_ms, repos['repo_a'], cid),
        )
        self._transcript(
            cid,
            [
                _prompt(0, t0_iso, 'PromptInRepoA'),
                _reply(1, t0_iso, 'ReplyRepoAOnly'),
                _prompt(2, t1_iso, 'PromptTouchWtB'),
                _reply(3, t1_iso, 'ReplyTouchedWtB', writes=edited),
            ],
        )

        for proj in (repos['repo_a'], repos['repo_b']):
            self._import(proj)
        self.assertEqual(len(self._search(repos['repo_b'], 'ReplyTouchedWtB')), 1)

        shutil.rmtree(self.agy_home / 'brain' / cid)
        _git(repos['repo_b'], 'worktree', 'remove', '--force', wt_b)

        self._import(repos['repo_b'], rebuild=True)
        self.assertEqual(len(self._search(repos['repo_b'], 'ReplyTouchedWtB')), 1)

    def test_separate_git_dir_main_and_linked_worktree_share_one_store(self):
        t0 = _utc(2026, 6, 4, 23, 58, 0)
        for git_dir_name in ('sep_git', 'metadata/.git'):
            with self.subTest(git_dir=git_dir_name):
                self._fresh_home()
                git_dir = self.base / git_dir_name
                git_dir.parent.mkdir(exist_ok=True)
                checkouts = {'main': self.base / 'main_sep', 'wt': self.base / 'wt_sep'}
                _separate_repo(git_dir, checkouts['main'])
                _git(checkouts['main'], 'worktree', 'add', '-q', '-b', 'feat', checkouts['wt'])
                root = git_dir.parent if git_dir.name == '.git' else git_dir
                for index, (name, checkout) in enumerate(checkouts.items()):
                    self.assertEqual(paths.project_root(checkout), str(root.resolve()))
                    at = t0 + _secs(5 * index)
                    self._session(f'cid-{name}', checkout)
                    _append_jsonl(self.history, _typed(f'Prompt {name}', at, checkout, f'cid-{name}'))
                    self._transcript(f'cid-{name}', [_prompt(0, at, f'Prompt {name}'), _reply(1, at, f'Reply {name}')])
                for rebuild in (False, True):
                    self._import(checkouts['main'], rebuild=rebuild)
                    for name in checkouts:
                        found = [
                            self._search(checkout, f'Prompt {name}', operator=True) for checkout in checkouts.values()
                        ]
                        self.assertEqual([len(hits) for hits in found], [1, 1])
                        self.assertEqual(found[0][0]['reference'], found[1][0]['reference'])
                        self.assertEqual(len(self._search(checkouts['wt'], f'Reply {name}')), 1)

    def test_hook_stop_creates_store_on_first_event_for_separate_git_dir_checkouts(self):
        t0 = _utc(2026, 6, 5, 0, 1, 0)
        t0_iso = '2026-06-05T00:01:00Z'
        t0_ms = _ms(t0)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'pa2s'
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
                _git(None, 'init', '-q', '--separate-git-dir', sep_dir, main_sep)
                (main_sep / 'docs').mkdir(parents=True)
                (main_sep / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                _git(main_sep, 'add', 'docs/.doc-profile')
                _git(main_sep, 'commit', '-q', '-m', 'init')
                _git(main_sep, 'worktree', 'add', '-q', '-b', 'feat-hook', wt_sep)

                for label, checkout in (('main', main_sep), ('wt', wt_sep)):
                    cid = f'cid-hook-sep-{idx}-{label}'
                    mem_home = sub / f'mem_{label}'
                    env = self._cli_env(home, kit_home, mem_home)
                    _init_summaries_db(
                        agy_home, [(cid, f'HookSep_{idx}_{label}', '', 0, json.dumps([checkout.as_uri()]))]
                    )
                    _append_jsonl(agy_home / 'history.jsonl', _typed(f'HookPrompt_{idx}_{label}', t0_ms, checkout, cid))
                    tpath = _write_transcript(
                        agy_home,
                        cid,
                        [
                            _prompt(0, t0_iso, f'HookPrompt_{idx}_{label}'),
                            _reply(1, t0_iso, f'HookReply_{idx}_{label}'),
                        ],
                    )
                    db_path = paths.project_db_path(paths.project_root(checkout), env=env, ensure=False)
                    self.assertFalse(db_path.exists())
                    payload = _payload(cid, checkout, tpath)
                    _hook(env, 'Stop', payload)
                    self.assertTrue(db_path.exists(), msg=(dot_git_name, label))

            # Case 2: unprofiled --separate-git-dir checkout must NOT create a store on first hook
            unprof_sep = base / 'unprof_sep_git'
            unprof_main = base / 'unprof_main'
            _separate_repo(unprof_sep, unprof_main)
            cid_u = 'cid-hook-unprofiled-sep'
            mem_u = base / 'mem_unprofiled'
            env_u = self._cli_env(home, kit_home, mem_u)
            tpath_u = _write_transcript(
                agy_home, cid_u, [_prompt(0, t0_iso, 'UnprofSepPrompt'), _reply(1, t0_iso, 'UnprofSepReply')]
            )
            db_u = paths.project_db_path(paths.project_root(unprof_main), env=env_u, ensure=False)
            payload_u = _payload(cid_u, unprof_main, tpath_u)
            _hook(env_u, 'Stop', payload_u)
            self.assertFalse(db_u.exists())

    def test_rebuild_preserves_reconciled_nested_worktree_turn_and_respects_reuse(self):
        t0 = _utc(2026, 6, 5, 0, 2, 0)
        t1 = _utc(2026, 6, 5, 0, 2, 10)
        t0_iso, t1_iso = ('2026-06-05T00:02:00Z', '2026-06-05T00:02:10Z')
        t0_ms, t1_ms = (_ms(t0), _ms(t1))
        cid = 'cid-nested-wt-in-outer'
        cid_reused = 'cid-nested-wt-reused-c'

        repo_a = self.base / 'repo_a'
        repo_b = self.base / 'repo_b'
        outer = self.base / 'outer'
        _repo(repo_a, profile=True)
        _repo(repo_b, profile=True)
        _repo(outer, profile=True)

        wt_b = outer / 'wt_b'
        _git(repo_b, 'worktree', 'add', '-q', '-b', 'feat-nested-b', wt_b)
        (wt_b / 'sub').mkdir()
        edited = wt_b / 'sub' / 'edited.py'
        edited.write_text('b = 1\n', encoding='utf-8')

        self._session(cid, repo_a)
        _write_jsonl(self.history, _typed('NestedWtTouchPrompt', t0_ms, repo_a, cid))
        self._transcript(
            cid, [_prompt(0, t0_iso, 'NestedWtTouchPrompt'), _reply(1, t0_iso, 'ReplyNestedWtB', writes=edited)]
        )

        for proj in (repo_a, repo_b, outer):
            self._import(proj)
        ops_b = self._search(repo_b, 'NestedWtTouchPrompt', operator=True)
        self.assertEqual(len(ops_b), 1)
        op_ref = ops_b[0]['reference']
        self._reconcile(repo_b, op_ref)

        shutil.rmtree(self.agy_home / 'brain' / cid)
        for proj in (repo_b, outer):
            self._import(proj, rebuild=True)
        data_1 = self._show(repo_b, op_ref)
        self.assertEqual(data_1['turn']['final_answer'], 'ReplyNestedWtB')
        self.assertEqual(data_1['state'], 'nothing-durable')

        _git(repo_b, 'worktree', 'remove', '--force', wt_b)
        for proj in (repo_b, outer):
            self._import(proj, rebuild=True)
        data_2 = self._show(repo_b, op_ref)
        self.assertEqual(data_2['reference'], op_ref)
        self.assertEqual(data_2['turn']['final_answer'], 'ReplyNestedWtB')
        self.assertEqual(data_2['state'], 'nothing-durable')
        self.assertEqual(self._search(outer, 'ReplyNestedWtB'), [])

        # Reuse outer/wt_b as standalone live repo C: new turn must attribute to repo C, not repo B
        _repo(wt_b, profile=True)
        reused = wt_b / 'reused.py'
        reused.write_text('c = 1\n', encoding='utf-8')
        self._session(cid_reused, repo_a)
        _append_jsonl(self.history, _typed('ReusedRepoCPrompt', t1_ms, repo_a, cid_reused))
        self._transcript(
            cid_reused,
            [_prompt(0, t1_iso, 'ReusedRepoCPrompt'), _reply(1, t1_iso, 'ReplyReusedAsRepoC', writes=reused)],
        )
        for proj in (wt_b, repo_b):
            self._import(proj, rebuild=True)
        self.assertEqual(len(self._search(wt_b, 'ReplyReusedAsRepoC')), 1)
        self.assertEqual(self._search(repo_b, 'ReplyReusedAsRepoC'), [])

    def test_upgrade_from_legacy_separate_git_dir_store_preserves_reconciled_record_from_both_checkouts(self):
        for idx, dot_git_name in enumerate((False, True)):
            self._fresh_home()
            claude_sess = self.home / '.claude' / 'projects' / f'-legacy-sep-{idx}' / f'legacy-sess-{idx}.jsonl'
            claude_sess.parent.mkdir(parents=True)

            if dot_git_name:
                meta = self.base / 'metadata'
                meta.mkdir()
                sep_dir = meta / '.git'
            else:
                sep_dir = self.base / 'git-data'
            main_sep = self.base / 'main_sep'
            wt_sep = self.base / 'wt_sep'
            _separate_repo(sep_dir, main_sep)
            _git(main_sep, 'worktree', 'add', '-q', '-b', f'feat-{idx}', wt_sep)

            main_resolved = str(main_sep.resolve())
            _write_claude_session(
                claude_sess,
                f'legacy-sess-{idx}',
                '2026-06-05T00:05:00Z',
                main_resolved,
                f'LegacySepOperatorPrompt_{idx}',
                f'LegacySepAnswer_{idx}',
            )

            # Simulate base 6beae76 creating a store keyed by main_sep and reconciling the Claude record
            self._seed_old_stores({main_sep: main_sep})
            ops = self._search(main_resolved, f'LegacySepOperatorPrompt_{idx}', operator=True)
            self.assertEqual(len(ops), 1)
            op_ref = ops[0]['reference']
            self._reconcile(main_resolved, op_ref)
            claude_sess.unlink()

            for phase in ('pre-rebuild', 'rebuild-main', 'rebuild-wt'):
                if phase == 'rebuild-main':
                    self._import(main_sep, rebuild=True)
                elif phase == 'rebuild-wt':
                    self._import(wt_sep, rebuild=True)
                for label, checkout in (('main', main_sep), ('wt', wt_sep)):
                    data = self._show(checkout, op_ref)
                    self.assertEqual(data['reference'], op_ref, msg=(dot_git_name, phase, label))
                    self.assertEqual(
                        data['turn']['final_answer'], f'LegacySepAnswer_{idx}', msg=(dot_git_name, phase, label)
                    )
                    self.assertEqual(data['state'], 'nothing-durable', msg=(dot_git_name, phase, label))
                self.assertEqual(self._store_count(), 1, msg=(dot_git_name, phase))

    def test_hook_stop_from_linked_worktree_creates_store_when_profile_only_on_main_branch(self):
        t0 = _utc(2026, 6, 5, 0, 6, 0)
        t0_iso = '2026-06-05T00:06:00Z'
        t0_ms = _ms(t0)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / 'home'
            home.mkdir()
            kit_home = home / '.config' / 'pa2s'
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
                _git(None, 'init', '-q', '--separate-git-dir', sep_dir, main_sep)
                if use_core_wt:
                    subprocess.run(
                        ['git', '--git-dir', str(sep_dir), 'config', 'core.worktree', str(main_sep.resolve())],
                        check=True,
                    )
                (main_sep / 'app.py').write_text('x = 1\n', encoding='utf-8')
                _git(main_sep, 'add', 'app.py')
                _git(main_sep, 'commit', '-q', '-m', 'init-without-profile')
                _git(main_sep, 'worktree', 'add', '-q', '-b', f'feat-wt-{idx}', wt_sep)

                # Commit docs/.doc-profile ONLY on main after creating wt_sep
                (main_sep / 'docs').mkdir(parents=True)
                (main_sep / 'docs' / '.doc-profile').write_text('version = 9\nmode = leaf\n', encoding='utf-8')
                _git(main_sep, 'add', 'docs/.doc-profile')
                _git(main_sep, 'commit', '-q', '-m', 'add-profile-on-main')
                self.assertFalse((wt_sep / 'docs' / '.doc-profile').exists())

                cid = f'cid-hook-wt-main-prof-{idx}'
                mem_home = sub / 'mem_wt'
                env = self._cli_env(home, kit_home, mem_home)
                _init_summaries_db(agy_home, [(cid, f'HookMainProf_{idx}', '', 0, json.dumps([wt_sep.as_uri()]))])
                _append_jsonl(agy_home / 'history.jsonl', _typed(f'HookMainProfPrompt_{idx}', t0_ms, wt_sep, cid))
                tpath = _write_transcript(
                    agy_home,
                    cid,
                    [_prompt(0, t0_iso, f'HookMainProfPrompt_{idx}'), _reply(1, t0_iso, f'HookMainProfReply_{idx}')],
                )
                db_path = paths.project_db_path(paths.project_root(wt_sep), env=env, ensure=False)
                self.assertFalse(db_path.exists())
                payload = _payload(cid, wt_sep, tpath)
                _hook(env, 'Stop', payload)
                self.assertTrue(db_path.exists(), msg=(dot_git_name, 'linked wt hook must create store'))

            # Ordinary main/.git repo with zero tracked files on disk while docs/.doc-profile remains in main's index must stay gated
            ord_main = base / 'ord_empty_disk_main'
            ord_wt = base / 'ord_empty_disk_wt'
            _repo(ord_main, [], profile=True)
            _git(ord_main, 'worktree', 'add', '-q', '-b', 'feat-ord-empty', ord_wt)
            shutil.rmtree(ord_main / 'docs')
            shutil.rmtree(ord_wt / 'docs')
            self.assertFalse((ord_main / 'docs' / '.doc-profile').exists())
            self.assertFalse((ord_wt / 'docs' / '.doc-profile').exists())

            cid_ord = 'cid-ord-empty-disk-index-only'
            mem_ord = base / 'mem_ord_empty'
            env_ord = self._cli_env(home, kit_home, mem_ord)
            _init_summaries_db(agy_home, [(cid_ord, 'OrdEmptyDisk', '', 0, json.dumps([ord_wt.as_uri()]))])
            _append_jsonl(agy_home / 'history.jsonl', _typed('OrdEmptyPrompt', t0_ms, ord_wt, cid_ord))
            tpath_ord = _write_transcript(
                agy_home, cid_ord, [_prompt(0, t0_iso, 'OrdEmptyPrompt'), _reply(1, t0_iso, 'OrdEmptyReply')]
            )
            db_ord = paths.project_db_path(paths.project_root(ord_wt), env=env_ord, ensure=False)
            payload_ord = _payload(cid_ord, ord_wt, tpath_ord)
            _hook(env_ord, 'Stop', payload_ord)
            self.assertFalse(db_ord.exists())

    def test_new_turn_after_nested_worktree_removal_attributes_to_enclosing_repo(self):
        t0 = _utc(2026, 6, 5, 0, 7, 0)
        t1 = t0 + _secs(10)
        cid = 'cid-nested-removed'
        for catalog in ('current', 'before known_worktree_turns'):
            with self.subTest(catalog=catalog):
                self._fresh_home()
                repo_a, repo_b = self._two_repos().values()
                outer = self.base / 'outer'
                _repo(outer, profile=True)
                worktree = outer / 'wt_b'
                _git(repo_b, 'worktree', 'add', '-q', '-b', 'feat', worktree)
                self._session(cid, repo_a)
                _write_jsonl(self.history, _typed('BeforeRemoval', t0, repo_a, cid))
                transcript = self._transcript(
                    cid, [_prompt(0, t0, 'BeforeRemoval'), _reply(1, t0, 'ReplyBefore', writes=worktree / 'app.py')]
                )
                self._import(repo_a, repo_b)
                ref = self._search(repo_b, 'BeforeRemoval', operator=True)[0]['reference']
                self._reconcile(repo_b, ref)
                if catalog == 'current':
                    self._import(outer)
                else:
                    with self._catalog() as conn:
                        conn.execute('DROP TABLE known_worktree_turns')
                _git(repo_b, 'worktree', 'remove', '--force', worktree)
                _append_jsonl(self.history, _typed('AfterRemoval', t1, repo_a, cid))
                _append_jsonl(
                    transcript, _prompt(2, t1, 'AfterRemoval'), _reply(3, t1, 'ReplyAfter', writes=worktree / 'new.py')
                )
                for rebuild in (False, True):
                    self._import(outer, repo_b, rebuild=rebuild)
                    self.assertEqual(len(self._search(outer, 'AfterRemoval', operator=True)), 1)
                    self.assertEqual(self._search(outer, 'BeforeRemoval', operator=True), [])
                    self.assertEqual(self._search(repo_b, 'AfterRemoval', operator=True), [])
                    kept = self._show(repo_b, ref)
                    self.assertEqual((kept['turn']['final_answer'], kept['state']), ('ReplyBefore', 'nothing-durable'))

    def test_upgrade_joins_the_two_old_stores_of_a_separate_git_dir(self):
        for git_dir_name in ('git-data', 'metadata/.git'):
            for first_use in ('show', 'search --all-projects'):
                with self.subTest(git_dir=git_dir_name, first_use=first_use):
                    self._fresh_home()
                    git_dir = self.base / git_dir_name
                    git_dir.parent.mkdir(exist_ok=True)
                    # `aa_` sorts before `main_sep`, so the order of the roots cannot pick the right key.
                    main, worktree = self.base / 'main_sep', self.base / 'aa_wt_sep'
                    _separate_repo(git_dir, main)
                    _git(main, 'worktree', 'add', '-q', '-b', 'feat', worktree)
                    sessions = [
                        self._claude_session('old-main', main, 'AliasMarker main', 'Answer main'),
                        self._claude_session('old-wt', worktree, 'AliasMarker wt', 'Answer wt'),
                    ]
                    old_worktree_root = git_dir.parent if git_dir.name == '.git' else worktree
                    refs = self._seed_old_stores({main: main, worktree: old_worktree_root})
                    self.assertEqual(self._store_count(), 2)
                    for session in sessions:
                        session.unlink()
                    if first_use != 'show':
                        hits = _recall_json(self.env, 'search', '--all-projects', '--operator', 'AliasMarker')
                        self.assertEqual(sorted(hit['reference'] for hit in hits), sorted(refs.values()))
                        self.assertEqual(self._store_count(), 1)
                        roots = self._project_roots()
                        self.assertEqual(len(roots), 1)
                        self.assertNotEqual(roots[0], str(worktree.resolve()))
                    for rebuild_from in (None, main, worktree):
                        if rebuild_from:
                            self._import(rebuild_from, rebuild=True)
                            self.assertEqual(self._store_count(), 1)
                        for checkout in (main, worktree):
                            for name in ('main', 'wt'):
                                kept = self._show(checkout, refs[f'AliasMarker {name}'])
                                self.assertEqual(kept['turn']['final_answer'], f'Answer {name}')
                                self.assertEqual(kept['state'], 'nothing-durable')

    def test_new_turn_after_standalone_worktree_removal_does_not_attribute_to_former_repo(self):
        t0 = _utc(2026, 6, 5, 0, 9, 0)
        t1 = _utc(2026, 6, 5, 0, 9, 10)
        t0_iso, t1_iso = ('2026-06-05T00:09:00Z', '2026-06-05T00:09:10Z')
        t0_ms, t1_ms = (_ms(t0), _ms(t1))
        cid = 'cid-standalone-wt-removed-new-turn'

        repos = self._two_repos()

        wt_b = self.base / 'standalone_wt_b'
        _git(repos['repo_b'], 'worktree', 'add', '-q', '-b', 'feat-std-b', wt_b)
        edited = wt_b / 'existing.py'
        edited.write_text('b = 1\n', encoding='utf-8')

        self._session(cid, repos['repo_a'])
        hist_line_0 = json.dumps(_typed('BeforeStandaloneRmPrompt', t0_ms, repos['repo_a'], cid)) + '\n'
        (self.history).write_text(hist_line_0, encoding='utf-8')
        step_0_1 = [
            _prompt(0, t0_iso, 'BeforeStandaloneRmPrompt'),
            _reply(1, t0_iso, 'ReplyBeforeStandaloneRm', writes=edited),
        ]
        self._transcript(cid, step_0_1)

        for proj in (repos['repo_a'], repos['repo_b']):
            self._import(proj)
        ops_b0 = self._search(repos['repo_b'], 'BeforeStandaloneRmPrompt', operator=True)
        self.assertEqual(len(ops_b0), 1)
        ref_b0 = ops_b0[0]['reference']
        self._reconcile(repos['repo_b'], ref_b0)

        # Remove standalone wt_b, then add a NEW turn in the SAME session targeting now-absent wt_b/planned.py
        _git(repos['repo_b'], 'worktree', 'remove', '--force', wt_b)
        planned = wt_b / 'planned.py'
        hist_line_1 = json.dumps(_typed('PlannedAfterStandaloneRmPrompt', t1_ms, repos['repo_a'], cid)) + '\n'
        (self.history).write_text(hist_line_0 + hist_line_1, encoding='utf-8')
        self._transcript(
            cid,
            step_0_1
            + [
                _prompt(2, t1_iso, 'PlannedAfterStandaloneRmPrompt'),
                _reply(3, t1_iso, 'ReplyPlannedAfterStandaloneRm', writes=planned),
            ],
        )

        for phase in ('fresh', 'rebuild'):
            flag = ['--rebuild'] if phase == 'rebuild' else []
            _recall(self.env, 'import', '--project', repos['repo_b'], *flag, check=True)
            self.assertEqual(
                self._search(repos['repo_b'], 'PlannedAfterStandaloneRmPrompt', operator=True), [], msg=phase
            )
            show_b0 = self._show(repos['repo_b'], ref_b0)
            self.assertEqual(show_b0['turn']['final_answer'], 'ReplyBeforeStandaloneRm', msg=phase)
            self.assertEqual(show_b0['state'], 'nothing-durable', msg=phase)

    def test_upgrade_consolidates_unpruned_removed_separate_git_dir_worktree_store(self):
        claude_dir = self.home / '.claude' / 'projects' / '-removed-wt-sep'
        claude_dir.mkdir(parents=True)
        sess_main = claude_dir / 'rm-wt-main.jsonl'
        sess_wt = claude_dir / 'rm-wt-wt.jsonl'

        sep_dir = self.base / 'git-data'
        main_sep = self.base / 'main_sep'
        wt_sep = self.base / 'wt_sep'
        _separate_repo(sep_dir, main_sep)
        _git(main_sep, 'worktree', 'add', '-q', '-b', 'feat-rm-wt', wt_sep)

        main_resolved = str(main_sep.resolve())
        wt_resolved = str(wt_sep.resolve())
        _write_claude_session(
            sess_main,
            'rm-wt-main',
            '2026-06-05T00:12:00Z',
            main_resolved,
            'RemovedWtSepMainPrompt',
            'RemovedWtSepMainAns',
        )
        _write_claude_session(
            sess_wt, 'rm-wt-wt', '2026-06-05T00:12:10Z', wt_resolved, 'RemovedWtSepWtPrompt', 'RemovedWtSepWtAns'
        )
        seeded = self._seed_old_stores({main_sep: main_sep, wt_sep: wt_sep})
        refs = {'main': seeded['RemovedWtSepMainPrompt'], 'wt': seeded['RemovedWtSepWtPrompt']}
        sess_main.unlink()
        sess_wt.unlink()
        # Remove unpruned worktree directory directly before upgrade commands
        shutil.rmtree(wt_sep)

        for phase in ('pre-rebuild', 'rebuild'):
            if phase == 'rebuild':
                self._import(main_sep, rebuild=True)
            for ref, ans in ((refs['main'], 'RemovedWtSepMainAns'), (refs['wt'], 'RemovedWtSepWtAns')):
                data = self._show(main_sep, ref)
                self.assertEqual(data['turn']['final_answer'], ans, msg=phase)
                self.assertEqual(data['state'], 'nothing-durable', msg=phase)
        self.assertEqual(self._store_count(), 1)

    def test_hook_stop_from_ordinary_worktree_ignores_deleted_profile_in_head(self):
        t0 = _utc(2026, 6, 5, 0, 13, 0)
        t0_iso = '2026-06-05T00:13:00Z'
        t0_ms = _ms(t0)
        cid = 'cid-ordinary-wt-deleted-profile'

        main_repo = self.base / 'main_ord'
        _repo(main_repo, [], profile=True)

        wt_ord = self.base / 'wt_ord'
        _git(main_repo, 'worktree', 'add', '-q', '-b', 'feat-ord', wt_ord)

        # Remove docs/.doc-profile from both working trees and main index without committing (HEAD still has it)
        _git(main_repo, 'rm', '-q', 'docs/.doc-profile')
        _git(wt_ord, 'rm', '-q', 'docs/.doc-profile')
        self.assertFalse((main_repo / 'docs' / '.doc-profile').exists())
        self.assertFalse((wt_ord / 'docs' / '.doc-profile').exists())

        self._session(cid, wt_ord)
        _write_jsonl(self.history, _typed('OrdDeletedProfPrompt', t0_ms, wt_ord, cid))
        tpath = self._transcript(
            cid, [_prompt(0, t0_iso, 'OrdDeletedProfPrompt'), _reply(1, t0_iso, 'OrdDeletedProfReply')]
        )
        db_path = paths.project_db_path(paths.project_root(wt_ord), env=self.env, ensure=False)
        payload = _payload(cid, wt_ord, tpath)
        _hook(self.env, 'Stop', payload)
        self.assertFalse(db_path.exists())

    def test_upgrade_sole_legacy_linked_worktree_store_migrates_before_prune_and_reuse(self):
        for scenario in ('unpruned_then_prune', 'import_then_remove_and_reuse'):
            self._fresh_home()
            claude_dir = self.home / '.claude' / 'projects' / f'-sole-wt-{scenario}'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / f'sole-{scenario}.jsonl'

            sep_dir = self.base / 'git-data'
            main_sep = self.base / 'main_sep'
            wt_sep = self.base / 'wt_sep'
            _separate_repo(sep_dir, main_sep)
            _git(main_sep, 'worktree', 'add', '-q', '-b', f'feat-{scenario}', wt_sep)

            wt_resolved = str(wt_sep.resolve())
            _write_claude_session(
                sess,
                f'sole-{scenario}',
                '2026-06-05T00:14:00Z',
                wt_resolved,
                f'SoleLegacyWtPrompt_{scenario}',
                f'SoleLegacyWtAnswer_{scenario}',
            )
            ref = self._seed_old_stores({wt_sep: wt_sep})[f'SoleLegacyWtPrompt_{scenario}']
            self.assertEqual(self._store_count(), 1)
            sess.unlink()

            if scenario == 'unpruned_then_prune':
                shutil.rmtree(wt_sep)
                self._import(main_sep)
                _git(main_sep, 'worktree', 'prune', '--expire=now')
            else:
                self._import(main_sep)
                _git(main_sep, 'worktree', 'remove', '--force', wt_sep)
                _repo(wt_sep, commit=False)
                self._assert_unknown(wt_sep, ref)

            self.assertEqual(self._store_count(), 1)
            roots_left = [
                r[0] for r in _read(sqlite3.connect(str(self.mem_home / 'catalog.sqlite')), 'SELECT root FROM projects')
            ]
            self.assertEqual(roots_left, [str(sep_dir.resolve())], msg=scenario)
            data = self._show(main_sep, ref)
            self.assertEqual(data['reference'], ref)
            self.assertEqual(data['turn']['final_answer'], f'SoleLegacyWtAnswer_{scenario}')
            self.assertEqual(data['state'], 'nothing-durable')

    def test_first_use_after_upgrade_isolates_a_reused_worktree_path(self):
        for first_use in ('show, then the path is reused', 'the path is reused, then show'):
            with self.subTest(first_use=first_use):
                self._fresh_home()
                main, worktree = self.base / 'main_sep', self.base / 'wt_sep'
                _separate_repo(self.base / 'git-data', main)
                _git(main, 'worktree', 'add', '-q', '-b', 'feat', worktree)
                session = self._claude_session('old', worktree, 'LegacyPrompt', 'LegacyAnswer')
                refs = self._seed_old_stores({worktree: worktree}, 'docs/old.md', git_dir_known=False)
                ref = refs['LegacyPrompt']
                if first_use.startswith('show'):
                    session.unlink()
                    self.assertEqual(self._show(main, ref)['reconciled_to'], 'docs/old.md')
                _git(main, 'worktree', 'remove', '--force', worktree)
                if not first_use.startswith('show'):
                    self._import(main)
                worktree.mkdir()
                time.sleep(0.02)
                _git(worktree, 'init', '-q')
                self._assert_unknown(worktree, ref)
                if first_use.startswith('show'):
                    self.assertEqual(self._show(main, ref)['state'], 'reconciled')
                else:
                    self.assertEqual(self._show_anywhere(ref)['state'], 'reconciled')
                    self._import(worktree)
                    self._assert_unknown(worktree, ref)
                    self.assertEqual(self._show_anywhere(ref)['reconciled_to'], 'docs/old.md')

    def test_hook_stop_from_main_only_separate_git_dir_ignores_index_only_profile(self):
        t0_ms = _ms(_utc(2026, 6, 5, 0, 16, 0))
        t0_iso = '2026-06-05T00:16:00Z'

        sep_dir = self.base / 'git-data'
        main_sep = self.base / 'main_sep'
        wt_sep = self.base / 'wt_sep'
        _git(None, 'init', '-q', '--separate-git-dir', sep_dir, main_sep)
        (main_sep / 'docs').mkdir()
        (main_sep / 'docs' / '.doc-profile').write_text('profile\n', encoding='utf-8')
        _git(main_sep, 'add', 'docs/.doc-profile')
        _git(main_sep, 'commit', '-q', '-m', 'add profile')
        (main_sep / 'docs' / '.doc-profile').unlink()

        cid = 'main-sep-index-only'
        self._session(cid, main_sep)
        _write_jsonl(self.history, _typed('MainSepIdxPrompt', t0_ms, main_sep, cid))
        tpath = self._transcript(cid, [_prompt(0, t0_iso, 'MainSepIdxPrompt'), _reply(1, t0_iso, 'MainSepIdxReply')])
        payload_main = _payload(cid, main_sep, tpath)
        _hook(self.env, 'Stop', payload_main)
        self.assertEqual(
            list((self.mem_home / 'projects').glob('*.sqlite')) if (self.mem_home / 'projects').exists() else [], []
        )

        # Now add a linked worktree without docs/.doc-profile on disk: index fallback still works there.
        _git(main_sep, 'worktree', 'add', '-q', '-b', 'feat-idx', wt_sep)
        if (wt_sep / 'docs' / '.doc-profile').exists():
            (wt_sep / 'docs' / '.doc-profile').unlink()
        cid_wt = 'wt-sep-index-only'
        self._session(cid_wt, wt_sep)
        _append_jsonl(self.history, _typed('WtSepIdxPrompt', t0_ms + 1000, wt_sep, cid_wt))
        t1_iso = '2026-06-05T00:16:01Z'
        tpath_wt = self._transcript(cid_wt, [_prompt(0, t1_iso, 'WtSepIdxPrompt'), _reply(1, t1_iso, 'WtSepIdxReply')])
        payload_wt = _payload(cid_wt, wt_sep, tpath_wt)
        _hook(self.env, 'Stop', payload_wt)
        db_path = paths.project_db_path(str(sep_dir.resolve()), env=self.env, ensure=False)
        self.assertTrue(db_path.exists())
        rows = [r[0] for r in _read(sqlite3.connect(str(db_path)), "SELECT text FROM messages WHERE origin='operator'")]
        self.assertIn('WtSepIdxPrompt', rows)

    def test_worktree_of_another_repo_at_a_legacy_path_stays_isolated(self):
        for arrival in ('added there', 'moved there from before'):
            with self.subTest(arrival=arrival):
                self._fresh_home()
                other, other_worktree = self.base / 'other_repo', self.base / 'other_wt'
                _repo(other)
                if arrival != 'added there':
                    _git(other, 'worktree', 'add', '-q', '-b', 'feat-other', other_worktree)
                main, worktree = self.base / 'main_sep', self.base / 'wt_sep'
                _separate_repo(self.base / 'git-data', main)
                _git(main, 'worktree', 'add', '-q', '-b', 'feat', worktree)
                session = self._claude_session('old', worktree, 'LegacyPrompt', 'LegacyAnswer')
                refs = self._seed_old_stores({worktree: worktree}, 'docs/old.md', git_dir_known=False)
                ref = refs['LegacyPrompt']
                session.unlink()
                _git(main, 'worktree', 'remove', '--force', worktree)
                time.sleep(0.02)
                if arrival == 'added there':
                    _git(other, 'worktree', 'add', '-q', '-b', 'feat-other', worktree)
                else:
                    _git(other, 'worktree', 'move', other_worktree, worktree)
                self._assert_unknown(other, ref)
                self._assert_unknown(worktree, ref)
                self._import(other)
                self._assert_unknown(other, ref)
                self.assertLessEqual({str(worktree.resolve()), str(other.resolve())}, set(self._project_roots()))
                self.assertEqual(self._show_anywhere(ref)['reconciled_to'], 'docs/old.md')

    def test_changing_or_moving_the_git_dir_preserves_the_projects_store(self):
        def edit_description(repo):
            replacement = repo / '.git' / 'description.tmp'
            replacement.write_text('Atomically replaced repo description\n', encoding='utf-8')
            os.replace(replacement, repo / '.git' / 'description')

        def move_out(repo):
            _git(None, 'init', '-q', '--separate-git-dir', self.base / 'moved_git', repo)

        for change in (edit_description, move_out):
            for git_dir_known in (True, False):
                with self.subTest(change=change.__name__, git_dir_known=git_dir_known):
                    self._fresh_home()
                    repo = self.base / 'repo'
                    _repo(repo)
                    ref = self._reconciled_claude_turn(repo, paths.project_root(repo))
                    self._import(repo, rebuild=True)
                    if not git_dir_known:
                        self._forget_git_dir_of(repo)
                    time.sleep(0.02)
                    change(repo)
                    self.assertEqual(self._show(repo, ref)['state'], 'reconciled')
                    self._import(repo, rebuild=True)
                    self.assertEqual(self._show(repo, ref)['reconciled_to'], 'docs/kept.md')
                    self.assertEqual(self._project_roots(), [str(repo)])
                    self.assertEqual(self._store_count(), 1)

    def test_busy_wal_store_retirement_preserves_committed_reconciliation(self):
        claude_dir = self.home / '.claude' / 'projects' / '-busy-wal'
        claude_dir.mkdir(parents=True)
        sess = claude_dir / 'busy-wal.jsonl'

        sep_dir = self.base / 'git-data'
        main_sep = self.base / 'main_sep'
        wt_sep = self.base / 'wt_sep'
        _separate_repo(sep_dir, main_sep)
        _git(main_sep, 'worktree', 'add', '-q', '-b', 'feat-wal', wt_sep)

        wt_resolved = str(wt_sep.resolve())
        _write_claude_session(sess, 'busy-wal', '2026-06-05T00:19:00Z', wt_resolved, 'BusyWalPrompt', 'BusyWalAnswer')
        ref = self._seed_old_stores({wt_sep: wt_sep}, git_dir_known=False)['BusyWalPrompt']
        sess.unlink()

        db_path = paths.project_db_path(wt_resolved, env=self.env, ensure=False)
        reader = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            reader.execute('BEGIN')
            self.assertEqual(
                reader.execute('SELECT state FROM messages WHERE reference=?', (ref,)).fetchone()[0], 'nothing-durable'
            )

            writer = sqlite3.connect(str(db_path))
            try:
                writer.execute(
                    "UPDATE messages SET state='reconciled', reconciled_to='docs/wal.md' WHERE reference=?", (ref,)
                )
                writer.commit()
            finally:
                writer.close()

            _git(main_sep, 'worktree', 'remove', '--force', wt_sep)
            wt_sep.mkdir()
            time.sleep(0.02)
            _git(wt_sep, 'init', '-q')

            with self._impatient_store():
                self.assertEqual(_recall(self.env, 'import', '--project', wt_sep).returncode, 1)
            self.assertTrue(Path(str(db_path) + '-wal').exists())

            busy_data = self._show_anywhere(ref)
            self.assertEqual(busy_data['state'], 'reconciled')
            self.assertEqual(busy_data['reconciled_to'], 'docs/wal.md')
        finally:
            reader.close()

        self._import(wt_sep)

        self._assert_unknown(wt_sep, ref)

        done_data = self._show_anywhere(ref)
        self.assertEqual(done_data['state'], 'reconciled')
        self.assertEqual(done_data['reconciled_to'], 'docs/wal.md')

    def test_reusing_separate_git_dir_path_with_absent_old_checkout_stays_isolated(self):
        for key_mode in ('keyed_to_git_data', 'keyed_to_main_checkout'):
            self._fresh_home()
            claude_dir = self.home / '.claude' / 'projects' / f'-reuse-sep-{key_mode}'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / f'reuse-{key_mode}.jsonl'

            sep_dir = self.base / 'git-data'
            main_old = self.base / 'main_old'
            _separate_repo(sep_dir, main_old)

            main_old_resolved = str(main_old.resolve())
            _write_claude_session(
                sess,
                f'reuse-{key_mode}',
                '2026-06-05T00:21:00Z',
                main_old_resolved,
                f'ReuseSepGitPrompt_{key_mode}',
                f'ReuseSepGitAnswer_{key_mode}',
            )
            if key_mode == 'keyed_to_git_data':
                self._import(main_old)
                db_path = paths.project_db_path(str(sep_dir.resolve()), env=self.env, ensure=False)
                ref = _read(
                    sqlite3.connect(str(db_path)),
                    'SELECT reference FROM messages WHERE text=?',
                    (f'ReuseSepGitPrompt_{key_mode}',),
                )[0][0]
                self._reconcile(main_old, ref, to=f'docs/{key_mode}.md')
            else:
                seeded = self._seed_old_stores({main_old: main_old}, f'docs/{key_mode}.md')
                ref = seeded[f'ReuseSepGitPrompt_{key_mode}']
            sess.unlink()

            shutil.rmtree(main_old)
            shutil.rmtree(sep_dir)
            main_new = self.base / 'main_new'
            time.sleep(0.02)
            _git(None, 'init', '-q', '--separate-git-dir', sep_dir, main_new)

            self._assert_unknown(main_new, ref)

            self._import(main_new)
            self._assert_unknown(main_new, ref)

            all_data = self._show_anywhere(ref)
            self.assertEqual(all_data['state'], 'reconciled', msg=key_mode)
            self.assertEqual(all_data['reconciled_to'], f'docs/{key_mode}.md', msg=key_mode)

    def test_busy_catalog_during_store_retirement_is_recoverable_on_retry(self):
        claude_dir = self.home / '.claude' / 'projects' / '-busy-cat'
        claude_dir.mkdir(parents=True)
        sess = claude_dir / 'busy-cat.jsonl'

        sep_dir = self.base / 'git-data'
        main_sep = self.base / 'main_sep'
        wt_sep = self.base / 'wt_sep'
        _separate_repo(sep_dir, main_sep)
        _git(main_sep, 'worktree', 'add', '-q', '-b', 'feat-cat', wt_sep)

        wt_resolved = str(wt_sep.resolve())
        _write_claude_session(
            sess, 'busy-cat', '2026-06-05T00:22:00Z', wt_resolved, 'BusyCatalogPrompt', 'BusyCatalogAnswer'
        )
        ref = self._seed_old_stores({wt_sep: wt_sep}, 'docs/bcat.md', git_dir_known=False)['BusyCatalogPrompt']
        sess.unlink()

        _git(main_sep, 'worktree', 'remove', '--force', wt_sep)
        wt_sep.mkdir()
        time.sleep(0.02)
        _git(wt_sep, 'init', '-q')

        old_db_path = paths.project_db_path(wt_resolved, env=self.env, ensure=False)
        blocker = sqlite3.connect(str(self.mem_home / 'catalog.sqlite'), isolation_level=None)
        try:
            blocker.execute('BEGIN IMMEDIATE')
            blocker.execute("INSERT INTO findings(client, detail) VALUES('test', 'lock')")
            with self._impatient_store():
                self.assertEqual(_recall(self.env, 'import', '--project', wt_sep).returncode, 1)
            self.assertTrue(old_db_path.exists())
        finally:
            blocker.execute('ROLLBACK')
            blocker.close()

        self._import(wt_sep)

        self._assert_unknown(wt_sep, ref)

        done_data = self._show_anywhere(ref)
        self.assertEqual(done_data['state'], 'reconciled')
        self.assertEqual(done_data['reconciled_to'], 'docs/bcat.md')

    def test_moving_a_separate_git_dir_preserves_its_store(self):
        for old_path_recreated in (False, True):
            with self.subTest(old_path_recreated=old_path_recreated):
                self._fresh_home()
                old, new, main = self.base / 'sep1', self.base / 'sep2', self.base / 'main_dir'
                _separate_repo(old, main)
                inode = old.stat().st_ino
                ref = self._reconciled_claude_turn(main, str(old))
                time.sleep(0.02)
                _git(None, 'init', '-q', '--separate-git-dir', new, main)
                self.assertEqual(new.stat().st_ino, inode)
                if old_path_recreated:
                    old.mkdir()
                self.assertEqual(self._show(main, ref)['state'], 'reconciled')
                self._import(main, rebuild=True)
                self.assertEqual(self._show(main, ref)['reconciled_to'], 'docs/kept.md')
                self.assertEqual(self._project_roots(), [str(new)])
                self.assertEqual(self._store_count(), 1)

    def test_concurrent_imports_do_not_retire_replacement_live_store(self):
        scripts_dir = RECALL_CLI.parent
        claude_dir = self.home / '.claude' / 'projects' / '-conc-retire'
        claude_dir.mkdir(parents=True)
        sess_a = claude_dir / 'conc-a.jsonl'
        sess_b = claude_dir / 'conc-b.jsonl'

        wt = self.base / 'wt'
        _repo(wt, ['a.py'])

        wt_resolved = str(wt.resolve())
        _write_claude_session(
            sess_a, 'conc-a', '2026-06-05T00:25:00Z', wt_resolved, 'ConcurrentOldPrompt', 'ConcurrentOldAnswer'
        )
        self._import(wt)
        db_path = paths.project_db_path(wt_resolved, env=self.env, ensure=False)
        ref_a = _read(
            sqlite3.connect(str(db_path)), 'SELECT reference FROM messages WHERE text=?', ('ConcurrentOldPrompt',)
        )[0][0]
        self._reconcile(wt, ref_a, to='docs/old.md')
        sess_a.unlink()

        shutil.rmtree(wt)
        time.sleep(0.02)
        _repo(wt, ['b.py'])

        _write_claude_session(
            sess_b, 'conc-b', '2026-06-05T00:26:00Z', wt_resolved, 'ConcurrentNewPrompt', 'ConcurrentNewAnswer'
        )

        paused_marker = self.base / 'paused.marker'
        release_marker = self.base / 'release.marker'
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
        p1 = subprocess.Popen(
            [sys.executable, '-c', p1_code], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        try:
            self._wait_for(paused_marker, p1)

            self._import(wt)
            ref_b = _read(
                sqlite3.connect(str(db_path)), 'SELECT reference FROM messages WHERE text=?', ('ConcurrentNewPrompt',)
            )[0][0]
            self._reconcile(wt, ref_b, to='docs/new.md')
            sess_b.unlink()
        finally:
            release_marker.write_text('go', encoding='utf-8')
        p1_out, p1_err = p1.communicate(timeout=60)
        self.assertEqual(p1.returncode, 0, msg=(p1_out, p1_err))

        b_data = self._show(wt, ref_b)
        self.assertEqual(b_data['state'], 'reconciled')
        self.assertEqual(b_data['reconciled_to'], 'docs/new.md')

        self._assert_unknown(wt, ref_a)

        show_a_all = self._show_anywhere(ref_a)
        self.assertEqual(show_a_all['reconciled_to'], 'docs/old.md')

    def test_interrupted_retirement_after_file_move_recovers_on_retry(self):
        scripts_dir = RECALL_CLI.parent
        for mode in ('via_import', 'via_show_all_projects'):
            self._fresh_home()
            claude_dir = self.home / '.claude' / 'projects' / f'-crash-{mode}'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / f'crash-{mode}.jsonl'

            wt = self.base / 'wt'
            _repo(wt, ['a.py'])

            wt_resolved = str(wt.resolve())
            _write_claude_session(
                sess,
                f'crash-{mode}',
                '2026-06-05T00:27:00Z',
                wt_resolved,
                f'CrashRetirePrompt_{mode}',
                f'CrashRetireAnswer_{mode}',
            )
            self._import(wt)
            old_db = paths.project_db_path(wt_resolved, env=self.env, ensure=False)
            ref = _read(
                sqlite3.connect(str(old_db)),
                'SELECT reference FROM messages WHERE text=?',
                (f'CrashRetirePrompt_{mode}',),
            )[0][0]
            self._reconcile(wt, ref, to=f'docs/{mode}.md')
            sess.unlink()

            shutil.rmtree(wt)
            time.sleep(0.02)
            _repo(wt, ['b.py'])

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
            killed = subprocess.run([sys.executable, '-c', kill_code], env=self.env, capture_output=True, text=True)
            self.assertEqual(killed.returncode, -signal.SIGKILL)
            self.assertFalse(old_db.exists(), msg=mode)

            if mode == 'via_import':
                self._import(wt)

            self._assert_unknown(wt, ref)

            data = self._show_anywhere(ref)
            self.assertEqual(data['state'], 'reconciled', msg=mode)
            self.assertEqual(data['reconciled_to'], f'docs/{mode}.md', msg=mode)

    def test_concurrent_retirement_and_replacement_import_preserves_replacement_catalog(self):
        scripts_dir = RECALL_CLI.parent
        for mode in ('with_completion', 'with_sigkill_after_move'):
            self._fresh_home()
            claude_dir = self.home / '.claude' / 'projects' / f'-crepl-{mode}'
            claude_dir.mkdir(parents=True)
            sess_a = claude_dir / f'crepl-a-{mode}.jsonl'
            sess_b = claude_dir / f'crepl-b-{mode}.jsonl'

            wt = self.base / 'wt'
            _repo(wt, ['a.py'])

            wt_resolved = str(wt.resolve())
            _write_claude_session(
                sess_a,
                f'crepl-a-{mode}',
                '2026-06-05T00:28:00Z',
                wt_resolved,
                f'ReplOldPrompt_{mode}',
                f'ReplOldAnswer_{mode}',
            )
            self._import(wt)
            old_db = paths.project_db_path(wt_resolved, env=self.env, ensure=False)
            ref_a = _read(
                sqlite3.connect(str(old_db)), 'SELECT reference FROM messages WHERE text=?', (f'ReplOldPrompt_{mode}',)
            )[0][0]
            self._reconcile(wt, ref_a, to=f'docs/repl_{mode}.md')
            sess_a.unlink()

            shutil.rmtree(wt)
            time.sleep(0.02)
            _repo(wt, ['b.py'])

            _write_claude_session(
                sess_b,
                f'crepl-b-{mode}',
                '2026-06-05T00:29:00Z',
                wt_resolved,
                f'ReplNewPrompt_{mode}',
                f'ReplNewAnswer_{mode}',
            )

            moved_marker = self.base / 'moved.marker'
            p2_started_marker = self.base / 'p2_started.marker'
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
            p1 = subprocess.Popen(
                [sys.executable, '-c', p1_code], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )
            p2 = None
            try:
                self._wait_for(moved_marker, p1)
                p2 = subprocess.Popen(
                    [sys.executable, str(RECALL_CLI), 'import', '--project', str(wt)],
                    env=self.env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                p2_started_marker.write_text('started', encoding='utf-8')
                p2_out, p2_err = p2.communicate(timeout=60)
                self.assertEqual(p2.returncode, 0, msg=(mode, p2_out, p2_err))
            finally:
                if not p2_started_marker.exists():
                    p2_started_marker.write_text('started', encoding='utf-8')
                p1_out, p1_err = p1.communicate(timeout=60)
            expected_p1_rc = -signal.SIGKILL if kill_flag else 0
            self.assertEqual(p1.returncode, expected_p1_rc, msg=(mode, p1_out, p1_err))

            ref_b = _read(
                sqlite3.connect(str(old_db)), 'SELECT reference FROM messages WHERE text=?', (f'ReplNewPrompt_{mode}',)
            )[0][0]

            cursor_roots = [
                r[0]
                for r in _read(
                    sqlite3.connect(str(self.mem_home / 'catalog.sqlite')),
                    'SELECT project_root FROM files WHERE client=? AND session_id=?',
                    ('claude', f'crepl-b-{mode}'),
                )
            ]
            self.assertEqual(cursor_roots, [wt_resolved], msg=mode)

            _recall(self.env, 'show', ref_b, '--project', wt, '--json', check=True)
            _recall(self.env, 'show', ref_b, '--all-projects', '--json', check=True)
            show_a_all = self._show_anywhere(ref_a)
            self.assertEqual(show_a_all['reconciled_to'], f'docs/repl_{mode}.md', msg=mode)

    def test_agy_reader_handles_uri_special_chars_in_home_without_sidecar_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            t0_ms = _ms(_utc(2026, 6, 5, 0, 31, 0))
            for idx, dirname in enumerate(('home#hash', 'home?query', 'home%20pct')):
                sub = base / dirname
                home = sub / 'user'
                agy_home = home / '.gemini' / 'antigravity-cli'
                kit_home = home / '.config' / 'pa2s'
                mem_home = base / f'mem-{idx}'
                agy_home.mkdir(parents=True)
                kit_home.mkdir(parents=True)

                repo = base / f'repo-{idx}'
                _repo(repo, commit=False)
                repo_resolved = str(repo.resolve())
                sid = f'uri-sess-{idx}'
                prompt_text = f'UriSpecialPrompt_{idx}'
                _init_summaries_db(agy_home, [(sid, 'uri test', '', 0, json.dumps([Path(repo_resolved).as_uri()]))])
                _write_transcript(
                    agy_home,
                    sid,
                    [
                        _prompt(0, '2026-06-05T00:31:00Z', prompt_text),
                        _reply(1, '2026-06-05T00:31:05Z', f'UriSpecialAnswer_{idx}'),
                    ],
                )
                _write_jsonl(agy_home / 'history.jsonl', _typed(prompt_text, t0_ms, repo_resolved, sid))
                before_names = sorted((p.name for p in agy_home.iterdir()))
                env = self._cli_env(home, kit_home, mem_home)

                imp = _recall(
                    env, 'import', '--client', 'agy', '--session', sid, '--project', repo, '--json', check=True
                )
                stats = json.loads(imp.stdout)['agy']
                self.assertEqual(stats.get('files_unreadable', 0), 0, msg=(dirname, stats))
                self.assertEqual(stats.get('files_scanned', 0), 1, msg=(dirname, stats))
                self.assertEqual(sorted((p.name for p in agy_home.iterdir())), before_names, msg=dirname)
                self.assertEqual([p.name for p in base.iterdir() if p.is_file()], [], msg=dirname)
                self.assertEqual([p.name for p in sub.iterdir() if p.is_file()], [], msg=dirname)

                db_path = paths.project_db_path(repo_resolved, env=env, ensure=False)
                ref = _read(
                    sqlite3.connect(str(db_path)), 'SELECT reference FROM messages WHERE text=?', (prompt_text,)
                )[0][0]
                show = _recall(env, 'show', ref, '--project', repo, '--json', check=True)
                self.assertEqual(json.loads(show.stdout)['text'], prompt_text, msg=dirname)

    def test_unrelated_rebuild_busy_lock_does_not_block_other_project_startup(self):
        repo_root = Path(__file__).resolve().parents[1]
        RECALL_CLI = repo_root / 'shared' / 'scripts' / 'session_recall.py'
        doc_check_cli = repo_root / 'shared' / 'scripts' / 'doc-check.py'
        SHARED_DIR = repo_root / 'shared'
        (self.kit_home / 'recall').symlink_to(RECALL_CLI)
        (self.kit_home / 'memory').symlink_to(SHARED_DIR / 'memory')

        claude_a = self.home / '.claude' / 'projects' / '-proj-a'
        claude_b = self.home / '.claude' / 'projects' / '-proj-b'
        claude_a.mkdir(parents=True)
        claude_b.mkdir(parents=True)

        repo_a = self.base / 'repo_a'
        repo_b = self.base / 'repo_b'
        for repo in (repo_a, repo_b):
            _repo(repo, commit=False)
        (repo_a / 'a.py').write_text('a = 1\n', encoding='utf-8')
        _git(repo_a, 'add', 'a.py')
        _git(repo_a, 'commit', '-q', '-m', 'init-a')

        managed_block = (repo_root / 'shared' / 'templates' / 'AGENTS.block.md').read_text(encoding='utf-8').strip()
        (repo_b / 'README.md').write_text('# Repo B\n', encoding='utf-8')
        _git(repo_b, 'add', 'README.md')
        _git(repo_b, 'commit', '-q', '-m', 'seed-b')
        base_b_sha = subprocess.check_output(['git', '-C', str(repo_b), 'rev-parse', 'HEAD'], text=True).strip()
        (repo_b / 'AGENTS.md').write_text(
            f'{managed_block}\n\n<!-- doc-scope:start -->\nScope: Repo B index.\n<!-- doc-scope:end -->\n\n# Repo B\n',
            encoding='utf-8',
        )
        (repo_b / 'docs').mkdir()
        (repo_b / 'docs' / '.doc-profile').write_text(
            'harness_version = 9\nschema_version = 1\nmode = leaf\nindex_file = AGENTS.md\n', encoding='utf-8'
        )
        (repo_b / 'docs' / 'README.md').write_text(
            '<!-- doc-scope:start -->\nScope: Docs index.\n<!-- doc-scope:end -->\n\n# Docs\n\n- [Active Context](active-context.md)\n',
            encoding='utf-8',
        )
        (repo_b / 'docs' / 'active-context.md').write_text(
            (
                f'---\ndoc_baseline_commit: {base_b_sha}\ndoc_baseline_date: 2026-12-15\n---\n'
                '<!-- doc-scope:start -->\nScope: Living state.\n<!-- doc-scope:end -->\n\n'
                '# Active Context\n\n## State now\nActive.\n\n## Unresolved\nNone.\n\n## Next\nNone.\n'
            ),
            encoding='utf-8',
        )
        _git(repo_b, 'add', 'AGENTS.md', 'docs/.doc-profile', 'docs/README.md', 'docs/active-context.md')
        _git(repo_b, 'commit', '-q', '-m', 'init-b')

        _write_jsonl(
            claude_a / 'sa.jsonl',
            {
                'type': 'user',
                'uuid': 'u-ra',
                'sessionId': 'sa',
                'timestamp': '2026-06-05T00:32:00Z',
                'cwd': str(repo_a.resolve()),
                'entrypoint': 'cli',
                'origin': {'kind': 'human'},
                'promptSource': 'typed',
                'turnOrigin': True,
                'turnPosition': {'turnIndex': 0},
                'message': {'role': 'user', 'content': 'RepoABlockedPrompt'},
            },
            {
                'type': 'assistant',
                'uuid': 'a-ra',
                'sessionId': 'sa',
                'timestamp': '2026-06-05T00:32:05Z',
                'message': {
                    'role': 'assistant',
                    'model': 'fixture-model',
                    'stop_reason': 'end_turn',
                    'content': [{'type': 'text', 'text': 'RepoAAnswer'}],
                },
            },
        )
        _write_jsonl(
            claude_b / 'sb.jsonl',
            {
                'type': 'user',
                'uuid': 'u-rb',
                'sessionId': 'sb',
                'timestamp': '2026-06-05T00:33:00Z',
                'cwd': str(repo_b.resolve()),
                'entrypoint': 'cli',
                'origin': {'kind': 'human'},
                'promptSource': 'typed',
                'turnOrigin': True,
                'turnPosition': {'turnIndex': 0},
                'message': {'role': 'user', 'content': 'RepoBVisibleStartupPrompt'},
            },
            {
                'type': 'assistant',
                'uuid': 'a-rb',
                'sessionId': 'sb',
                'timestamp': '2026-06-05T00:33:05Z',
                'message': {
                    'role': 'assistant',
                    'model': 'fixture-model',
                    'stop_reason': 'end_turn',
                    'content': [{'type': 'text', 'text': 'RepoBAnswer'}],
                },
            },
        )
        self._import(repo_a, repo_b)

        db_a = paths.project_db_path(str(repo_a.resolve()), env=self.env, ensure=False)
        blocker = sqlite3.connect(str(db_a), isolation_level=None)
        rebuild_proc = None
        try:
            blocker.execute('BEGIN IMMEDIATE')
            blocker.execute("UPDATE messages SET state='imported' WHERE text='RepoABlockedPrompt'")
            held = self.base / 'held.marker'
            rebuild_code = (
                'import contextlib, sys\n'
                'from pathlib import Path\n'
                f'sys.path.insert(0, {str(RECALL_CLI.parent)!r})\n'
                'import session_recall\n'
                'session_recall._load_memory()\n'
                'from memory import store\n'
                'locks, connect = store._project_locks, store._busy_connect\n'
                '@contextlib.contextmanager\n'
                'def announced(*args, **kwargs):\n'
                '    with locks(*args, **kwargs):\n'
                f'        Path({str(held)!r}).touch()\n'
                '        yield\n'
                'def patient(path):\n'
                '    conn = connect(path)\n'
                '    conn.execute("PRAGMA busy_timeout=300000")\n'
                '    return conn\n'
                'store._project_locks, store._busy_connect = announced, patient\n'
                f'session_recall.recall_main(["import", "--project", {str(repo_a)!r}, "--rebuild"])\n'
            )
            rebuild_proc = subprocess.Popen(
                [sys.executable, '-c', rebuild_code],
                env=self.env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self._wait_for(held, rebuild_proc)

            startup = subprocess.run(
                [sys.executable, str(doc_check_cli), '--repo', str(repo_b), '--startup', '--json'],
                env={**self.env, 'MRCALL_KIT_MEMORY_SLICE_TIMEOUT': '60'},
                capture_output=True,
                text=True,
            )
            self.assertEqual(startup.returncode, 0)
            payload = json.loads(startup.stdout)
            self.assertEqual(payload.get('mechanical_gate'), 'clean', msg=payload)
            self.assertIn('memory', payload, msg=payload)
            self.assertIn('RepoBVisibleStartupPrompt', payload['memory'].get('text', ''), msg=payload)
            mem_adv = payload.get('advisories', {}).get('memory', [])
            self.assertFalse(any(('did not finish within' in a for a in mem_adv)), msg=payload)
        finally:
            blocker.execute('ROLLBACK')
            blocker.close()
            if rebuild_proc is not None:
                rb_out, rb_err = rebuild_proc.communicate(timeout=60)
                self.assertEqual(rebuild_proc.returncode, 0, msg=(rb_out, rb_err))

    def test_moving_separate_git_dir_and_importing_replacement_first_preserves_original_memory(self):
        for order in ('replacement_first', 'original_first'):
            self._fresh_home()
            claude_dir = self.home / '.claude' / 'projects' / f'-order-{order}'
            claude_dir.mkdir(parents=True)
            sess_orig = claude_dir / f'orig-{order}.jsonl'
            sess_repl = claude_dir / f'repl-{order}.jsonl'

            sep1 = self.base / 'sep1'
            sep2 = self.base / 'sep2'
            main_orig = self.base / 'main_orig'
            _separate_repo(sep1, main_orig)

            main_resolved = str(main_orig.resolve())
            sep1_resolved = str(sep1.resolve())
            old_ino = sep1.stat().st_ino
            _write_claude_session(
                sess_orig,
                f'orig-{order}',
                '2026-06-05T00:34:00Z',
                main_resolved,
                f'OrderOrigPrompt_{order}',
                f'OrderOrigAnswer_{order}',
            )
            self._import(main_orig)
            db1 = paths.project_db_path(sep1_resolved, env=self.env, ensure=False)
            ref_orig = _read(
                sqlite3.connect(str(db1)), 'SELECT reference FROM messages WHERE text=?', (f'OrderOrigPrompt_{order}',)
            )[0][0]
            self._reconcile(main_orig, ref_orig, to=f'docs/order_{order}.md')
            sess_orig.unlink()

            time.sleep(0.02)
            _git(None, 'init', '-q', '--separate-git-dir', sep2, main_orig)
            self.assertEqual(sep2.stat().st_ino, old_ino)

            sep1.mkdir()
            time.sleep(0.02)
            _repo(sep1, ['repl.py'])
            _write_claude_session(
                sess_repl,
                f'repl-{order}',
                '2026-06-05T00:35:00Z',
                sep1_resolved,
                f'OrderReplPrompt_{order}',
                f'OrderReplAnswer_{order}',
            )

            if order == 'replacement_first':
                self._import(sep1)

            self._assert_unknown(sep1, ref_orig)

            show_orig_1 = self._show(main_orig, ref_orig)
            self.assertEqual(show_orig_1['state'], 'reconciled', msg=order)

            self._import(main_orig, rebuild=True)

            if order == 'original_first':
                self._import(sep1)

            data_orig = self._show(main_orig, ref_orig)
            self.assertEqual(data_orig['state'], 'reconciled', msg=order)
            self.assertEqual(data_orig['reconciled_to'], f'docs/order_{order}.md', msg=order)

            self._assert_unknown(sep1, ref_orig)

    def test_agy_reader_reads_wal_without_shm_without_modifying_client_dir(self):
        t0_ms = _ms(_utc(2026, 6, 5, 0, 36, 0))
        for mode in ('writable_dir', 'readonly_dir'):
            self._fresh_home()

            repo = self.base / 'repo'
            _repo(repo, commit=False)
            repo_resolved = str(repo.resolve())
            sid = f'wal-only-{mode}'
            prompt_text = f'WalOnlyPrompt_{mode}'

            db_path = self.agy_home / 'conversation_summaries.db'
            wal_conn = sqlite3.connect(str(db_path), isolation_level=None)
            try:
                wal_conn.execute('PRAGMA journal_mode=WAL')
                wal_conn.execute(
                    (
                        """
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """
                    )
                )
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

            self._transcript(
                sid,
                [
                    _prompt(0, '2026-06-05T00:36:00Z', prompt_text),
                    _reply(1, '2026-06-05T00:36:05Z', f'WalOnlyAnswer_{mode}'),
                ],
            )
            _write_jsonl(self.history, _typed(prompt_text, t0_ms, repo_resolved, sid))
            before_names = sorted((p.name for p in self.agy_home.iterdir()))
            try:
                if mode == 'readonly_dir':
                    self.agy_home.chmod(365)
                imp = _recall(
                    self.env, 'import', '--client', 'agy', '--session', sid, '--project', repo, '--json', check=True
                )
                stats = json.loads(imp.stdout)['agy']
                self.assertEqual(stats.get('files_unreadable', 0), 0, msg=(mode, stats))
                self.assertEqual(stats.get('files_scanned', 0), 1, msg=(mode, stats))
                self.assertFalse(shm_file.exists(), msg=mode)
                self.assertEqual(sorted((p.name for p in self.agy_home.iterdir())), before_names, msg=mode)
            finally:
                self.agy_home.chmod(493)

            db_proj = paths.project_db_path(repo_resolved, env=self.env, ensure=False)
            ref = _read(sqlite3.connect(str(db_proj)), 'SELECT reference FROM messages WHERE text=?', (prompt_text,))[
                0
            ][0]
            show = self._show(repo, ref)
            self.assertEqual(show['text'], prompt_text, msg=mode)

    def test_restoring_moved_separate_git_dir_to_original_path_recovers_memory_and_isolates_replacement(self):
        claude_dir = self.home / '.claude' / 'projects' / '-restore-sep'
        claude_dir.mkdir(parents=True)
        sess_orig = claude_dir / 'orig-restore.jsonl'
        sess_repl = claude_dir / 'repl-restore.jsonl'

        sep1 = self.base / 'sep1'
        sep2 = self.base / 'sep2'
        main_orig = self.base / 'main_orig'
        _separate_repo(sep1, main_orig)

        main_resolved = str(main_orig.resolve())
        sep1_resolved = str(sep1.resolve())
        old_ino = sep1.stat().st_ino
        _write_claude_session(
            sess_orig,
            'orig-restore',
            '2026-06-05T00:37:00Z',
            main_resolved,
            'RestoreSepOrigPrompt',
            'RestoreSepOrigAnswer',
        )
        self._import(main_orig)
        db1 = paths.project_db_path(sep1_resolved, env=self.env, ensure=False)
        ref_orig = _read(
            sqlite3.connect(str(db1)), 'SELECT reference FROM messages WHERE text=?', ('RestoreSepOrigPrompt',)
        )[0][0]
        self._reconcile(main_orig, ref_orig, to='docs/restored.md')
        sess_orig.unlink()

        # Move sep1 -> sep2, then reuse sep1 for a replacement repo and import/reconcile it.
        time.sleep(0.02)
        _git(None, 'init', '-q', '--separate-git-dir', sep2, main_orig)
        self.assertEqual(sep2.stat().st_ino, old_ino)

        sep1.mkdir()
        time.sleep(0.02)
        _repo(sep1, ['repl.py'])
        _write_claude_session(
            sess_repl,
            'repl-restore',
            '2026-06-05T00:38:00Z',
            sep1_resolved,
            'RestoreSepReplPrompt',
            'RestoreSepReplAnswer',
        )
        self._import(sep1)
        ref_repl = _read(
            sqlite3.connect(str(db1)), 'SELECT reference FROM messages WHERE text=?', ('RestoreSepReplPrompt',)
        )[0][0]
        self._reconcile(sep1, ref_repl, to='docs/repl.md')
        sess_repl.unlink()

        # Remove replacement at sep1 and restore sep2 BACK to sep1 (preserving old_ino).
        shutil.rmtree(sep1)
        time.sleep(0.02)
        _git(None, 'init', '-q', '--separate-git-dir', sep1, main_orig)
        self.assertEqual(sep1.stat().st_ino, old_ino)

        show_orig_1 = self._show(main_orig, ref_orig)
        self.assertEqual(show_orig_1['reconciled_to'], 'docs/restored.md')

        self._import(main_orig, rebuild=True)
        show_orig_2 = self._show(main_orig, ref_orig)
        self.assertEqual(show_orig_2['reconciled_to'], 'docs/restored.md')

        self._assert_unknown(main_orig, ref_repl)

        show_repl_all = self._show_anywhere(ref_repl)
        self.assertEqual(show_repl_all['reconciled_to'], 'docs/repl.md')

    def test_interrupted_replacement_retirement_recovers_on_first_moved_project_access(self):
        scripts_dir = RECALL_CLI.parent
        for first_cmd in ('show_first', 'import_rebuild_first'):
            self._fresh_home()
            claude_dir = self.home / '.claude' / 'projects' / f'-intr-moved-{first_cmd}'
            claude_dir.mkdir(parents=True)
            sess = claude_dir / f'intr-moved-{first_cmd}.jsonl'

            sep1 = self.base / 'sep1'
            sep2 = self.base / 'sep2'
            main_orig = self.base / 'main_orig'
            _separate_repo(sep1, main_orig)

            main_resolved = str(main_orig.resolve())
            sep1_resolved = str(sep1.resolve())
            _write_claude_session(
                sess,
                f'intr-moved-{first_cmd}',
                '2026-06-05T00:39:00Z',
                main_resolved,
                f'InterruptedMovedPrompt_{first_cmd}',
                f'InterruptedMovedAnswer_{first_cmd}',
            )
            self._import(main_orig)
            old_db = paths.project_db_path(sep1_resolved, env=self.env, ensure=False)
            ref_orig = _read(
                sqlite3.connect(str(old_db)),
                'SELECT reference FROM messages WHERE text=?',
                (f'InterruptedMovedPrompt_{first_cmd}',),
            )[0][0]
            self._reconcile(main_orig, ref_orig, to=f'docs/imv_{first_cmd}.md')
            sess.unlink()

            time.sleep(0.02)
            _git(None, 'init', '-q', '--separate-git-dir', sep2, main_orig)
            sep1.mkdir()
            time.sleep(0.02)
            _repo(sep1, commit=False)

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
            killed = subprocess.run([sys.executable, '-c', kill_code], env=self.env, capture_output=True, text=True)
            self.assertEqual(killed.returncode, -signal.SIGKILL)
            self.assertFalse(old_db.exists(), msg=first_cmd)

            if first_cmd == 'show_first':
                show_1 = self._show(main_orig, ref_orig)
                self.assertEqual(show_1['reconciled_to'], f'docs/imv_{first_cmd}.md', msg=first_cmd)

            self._import(main_orig, rebuild=True)

            show_2 = self._show(main_orig, ref_orig)
            self.assertEqual(show_2['reconciled_to'], f'docs/imv_{first_cmd}.md', msg=first_cmd)

            self._assert_unknown(sep1, ref_orig)

    def test_agy_reader_leaves_wal_and_existing_zero_byte_shm_byte_for_byte_unchanged(self):
        """SENT__785__"""
        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_resolved = str(repo.resolve())
        sid = 'wal-zero-shm'
        prompt_text = 'WalZeroShmPrompt'
        t0_ms = _ms(_utc(2026, 6, 5, 0, 40, 0))

        db_path = self.agy_home / 'conversation_summaries.db'
        wal_conn = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            wal_conn.execute('PRAGMA journal_mode=WAL')
            wal_conn.execute(
                (
                    """
                    CREATE TABLE conversation_summaries (
                        conversation_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL DEFAULT '',
                        parent_conversation_id TEXT NOT NULL DEFAULT '',
                        nesting_depth INTEGER NOT NULL DEFAULT 0,
                        workspace_uris TEXT NOT NULL DEFAULT '[]'
                    )
                """
                )
            )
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

        self._transcript(
            sid,
            [_prompt(0, '2026-06-05T00:40:00Z', prompt_text), _reply(1, '2026-06-05T00:40:05Z', 'WalZeroShmAnswer')],
        )
        _write_jsonl(self.history, _typed(prompt_text, t0_ms, repo_resolved, sid))

        tracked = (db_path, wal_file, shm_file)
        before_hashes = {p.name: (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()) for p in tracked}

        imp = _recall(self.env, 'import', '--client', 'agy', '--session', sid, '--project', repo, '--json', check=True)
        stats = json.loads(imp.stdout)['agy']
        self.assertEqual(stats.get('files_unreadable', 0), 0, msg=stats)
        self.assertEqual(stats.get('files_scanned', 0), 1, msg=stats)

        after_hashes = {p.name: (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest()) for p in tracked}
        self.assertEqual(after_hashes, before_hashes)
        self.assertEqual(shm_file.stat().st_size, 0)

        db_proj = paths.project_db_path(repo_resolved, env=self.env, ensure=False)
        ref = _read(sqlite3.connect(str(db_proj)), 'SELECT reference FROM messages WHERE text=?', (prompt_text,))[0][0]
        show = self._show(repo, ref)
        self.assertEqual(show['text'], prompt_text)

    def test_agy_reader_snapshot_rejects_child_session_across_checkpoint_and_restart(self):
        """SENT__793__"""
        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_resolved = str(repo.resolve())
        parent_sid = 'snap-parent'
        child_sid = 'snap-child'
        parent_prompt = 'ParentSnapPrompt'
        child_prompt = 'ChildLeakPrompt'
        t0_ms = _ms(_utc(2026, 6, 5, 1, 0, 0))

        db_path = self.agy_home / 'conversation_summaries.db'
        wal_file = Path(str(db_path) + '-wal')
        shm_file = Path(str(db_path) + '-shm')

        def _seed_uncheckpointed_wal():
            db_path.unlink(missing_ok=True)
            wal_file.unlink(missing_ok=True)
            shm_file.unlink(missing_ok=True)
            wal_conn = sqlite3.connect(str(db_path), isolation_level=None)
            try:
                wal_conn.execute('PRAGMA journal_mode=WAL')
                wal_conn.execute(
                    (
                        """
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """
                    )
                )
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

        self._transcript(
            parent_sid,
            [_prompt(0, '2026-06-05T01:00:00Z', parent_prompt), _reply(1, '2026-06-05T01:00:05Z', 'ParentAnswer')],
        )
        self._transcript(
            child_sid,
            [_prompt(0, '2026-06-05T01:01:00Z', child_prompt), _reply(1, '2026-06-05T01:01:05Z', 'ChildAnswer')],
        )
        _write_jsonl(self.history, _typed(parent_prompt, t0_ms, repo_resolved, parent_sid))

        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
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
            stats = importer.import_project(repo_resolved, env=self.env)
        self.assertEqual(checkpoint_triggers['count'], 1)
        agy_stats = stats['agy']
        self.assertEqual(agy_stats.get('files_unreadable', 0), 0, msg=agy_stats)

        texts = {
            row[0] for row in _read(store.open_project_db(repo_resolved, env=self.env), 'SELECT text FROM messages')
        }
        self.assertIn(parent_prompt, texts)
        self.assertNotIn(child_prompt, texts)

        # Sub-case B: persistent instability across every snapshot attempt fails closed
        _seed_uncheckpointed_wal()
        self.assertTrue(wal_file.exists())
        mem_home_b = self.base / 'mem-store-b'
        env_b = self._cli_env(self.home, self.kit_home, mem_home_b)
        env_b.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )

        persistent_count = {'count': 0}

        def copy_always_torn(src, dst, *args, **kwargs):
            res = real_copyfile(src, dst, *args, **kwargs)
            if Path(src) == db_path:
                persistent_count['count'] += 1
                _checkpoint_and_restart_wal(f'always-{persistent_count["count"]}')
            return res

        with unittest.mock.patch.object(agy_reader.shutil, 'copyfile', side_effect=copy_always_torn):
            stats_b = importer.import_project(repo_resolved, env=env_b)
        self.assertGreaterEqual(persistent_count['count'], agy_reader._SNAPSHOT_ATTEMPTS)
        self.assertEqual(persistent_count['count'] % agy_reader._SNAPSHOT_ATTEMPTS, 0)
        agy_stats_b = stats_b['agy']
        self.assertGreaterEqual(agy_stats_b.get('files_unreadable', 0), 1, msg=agy_stats_b)
        db_b = paths.project_db_path(repo_resolved, env=env_b, ensure=False)
        if db_b.exists():
            texts_b = {row[0] for row in _read(sqlite3.connect(str(db_b)), 'SELECT text FROM messages')}
            self.assertNotIn(child_prompt, texts_b)

    def test_unrelated_interrupted_retirement_with_held_lock_does_not_block_scoped_show_or_reconcile(self):
        """SENT__813__"""
        proj_a = self.base / 'proj_a'
        proj_b = self.base / 'proj_b'
        for repo in (proj_a, proj_b):
            _repo(repo, commit=False)
        proj_a_res = str(proj_a.resolve())
        proj_b_res = str(proj_b.resolve())
        t0_ms = _ms(_utc(2026, 6, 5, 1, 10, 0))

        _init_summaries_db(
            self.agy_home,
            [
                ('sa-scope', 'A', '', 0, json.dumps([Path(proj_a_res).as_uri()])),
                ('sb-scope', 'B', '', 0, json.dumps([Path(proj_b_res).as_uri()])),
            ],
        )
        prompt_a = 'ScopedShowReconcilePromptA'
        prompt_b = 'InterruptedRetirePromptB'
        self._transcript(
            'sa-scope', [_prompt(0, '2026-06-05T01:10:00Z', prompt_a), _reply(1, '2026-06-05T01:10:05Z', 'AnswerA')]
        )
        self._transcript(
            'sb-scope', [_prompt(0, '2026-06-05T01:11:00Z', prompt_b), _reply(1, '2026-06-05T01:11:05Z', 'AnswerB')]
        )
        (self.history).write_text(
            '\n'.join(
                [
                    json.dumps(_typed(prompt_a, t0_ms, proj_a_res, 'sa-scope')),
                    json.dumps(_typed(prompt_b, t0_ms + 60000, proj_b_res, 'sb-scope')),
                ]
            )
            + '\n',
            encoding='utf-8',
        )

        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
        _recall(self.env, 'import', '--client', 'agy', '--session', 'sa-scope', '--project', proj_a, check=True)
        _recall(self.env, 'import', '--client', 'agy', '--session', 'sb-scope', '--project', proj_b, check=True)

        db_a = paths.project_db_path(proj_a_res, env=self.env, ensure=False)
        ref_a = _read(sqlite3.connect(str(db_a)), 'SELECT reference FROM messages WHERE text=?', (prompt_a,))[0][0]

        db_b = paths.project_db_path(proj_b_res, env=self.env, ensure=False)
        retired_b = f'retired:{proj_b_res}:2026-06-05T01:12:00Z'
        retired_b_db = paths.project_db_path(retired_b, env=self.env, ensure=False)
        cat = store.open_catalog_db(self.env)
        try:
            cat.execute(
                'INSERT OR REPLACE INTO pending_retirements(old_root, retired_root, old_db_path, retired_db_path, activated_at, common_dir, common_dir_ino) VALUES(?,?,?,?,?,?,?)',
                (
                    proj_b_res,
                    retired_b,
                    str(db_b),
                    str(retired_b_db),
                    100.0,
                    str(Path(proj_b_res) / '.git'),
                    Path(proj_b_res, '.git').stat().st_ino,
                ),
            )
            cat.commit()
        finally:
            cat.close()

        projects_dir = paths.store_root(self.env) / 'projects'
        lock_b = projects_dir / f'.{paths.project_slug(proj_b_res)}.lock'
        ready_file = self.base / 'lock_b.ready'
        locker = subprocess.Popen(
            [
                sys.executable,
                '-c',
                (
                    'import fcntl, pathlib, signal, sys, time\n'
                    'lp, rf = sys.argv[1], pathlib.Path(sys.argv[2])\n'
                    'f = open(lp, "a+b")\n'
                    'fcntl.flock(f.fileno(), fcntl.LOCK_EX)\n'
                    'rf.write_text("locked")\n'
                    'signal.pause()\n'
                ),
                str(lock_b),
                str(ready_file),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            self._wait_for(ready_file, locker)

            show_res = subprocess.run(
                [sys.executable, str(RECALL_CLI), 'show', ref_a, '--project', str(proj_a), '--json'],
                env=self.env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(show_res.returncode, 0)
            self.assertEqual(json.loads(show_res.stdout)['text'], prompt_a)

            rec_res = subprocess.run(
                [sys.executable, str(RECALL_CLI), 'reconcile', ref_a, '--to', 'docs/a.md', '--project', str(proj_a)],
                env=self.env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(rec_res.returncode, 0)

            row = _read(
                sqlite3.connect(str(db_a)), 'SELECT state, reconciled_to FROM messages WHERE reference=?', (ref_a,)
            )[0]
            self.assertEqual(row, ('reconciled', 'docs/a.md'))

            still_pending = _read(
                store.open_catalog_db(self.env),
                'SELECT COUNT(*) FROM pending_retirements WHERE old_root=?',
                (proj_b_res,),
            )[0][0]
            self.assertEqual(still_pending, 1)
        finally:
            locker.terminate()
            try:
                locker.wait(timeout=3)
            except subprocess.TimeoutExpired:
                locker.kill()
                locker.wait()

    def test_agy_reader_cli_refuses_child_when_wal_created_after_initial_absent_check(self):
        hook_dir = self.base / 'sitehook'
        hook_dir.mkdir(parents=True)

        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_resolved = str(repo.resolve())
        parent_sid = 'absent-wal-parent'
        child_sid = 'absent-wal-child'
        child_prompt = 'ChildWalCreatedAfterAbsentCheck'
        t0_ms = _ms(_utc(2026, 6, 5, 2, 0, 0))

        db_path = self.agy_home / 'conversation_summaries.db'
        wal_file = Path(str(db_path) + '-wal')
        shm_file = Path(str(db_path) + '-shm')

        def _reset_wal_absent_db():
            db_path.unlink(missing_ok=True)
            wal_file.unlink(missing_ok=True)
            shm_file.unlink(missing_ok=True)
            conn = sqlite3.connect(str(db_path), isolation_level=None)
            try:
                conn.execute('PRAGMA journal_mode=WAL')
                conn.execute(
                    (
                        """
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """
                    )
                )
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
        self._transcript(
            parent_sid,
            [_prompt(0, '2026-06-05T02:00:00Z', 'ParentPrompt'), _reply(1, '2026-06-05T02:00:05Z', 'ParentAnswer')],
        )
        self._transcript(
            child_sid,
            [_prompt(0, '2026-06-05T02:01:00Z', child_prompt), _reply(1, '2026-06-05T02:01:05Z', 'ChildAnswer')],
        )
        _write_jsonl(self.history, _typed(child_prompt, t0_ms, repo_resolved, child_sid))

        counter_file = self.base / 'hook_counter.txt'
        (hook_dir / 'sitecustomize.py').write_text(
            (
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
                'shutil.copyfile = patched_copy\n'
            ),
            encoding='utf-8',
        )

        # Sub-case A: WAL is initially absent and created right after snapshot copies .db
        env_a = self._cli_env(self.home, self.kit_home, self.mem_home)
        env_a.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_DB_PATH': str(db_path),
                'HOOK_COUNTER': str(counter_file),
                'HOOK_MODE': 'once',
                'HOOK_CHILD_SID': child_sid,
                'HOOK_PARENT_SID': parent_sid,
                'HOOK_REPO': repo_resolved,
            }
        )
        res_a = _recall(env_a, 'import', '--client', 'agy', '--session', child_sid, '--project', repo, '--json')
        self.assertEqual(res_a.returncode, 1)
        self.assertIn('is a subagent session', res_a.stdout + res_a.stderr)
        self.assertEqual(counter_file.read_text(), '1')
        db_a = paths.project_db_path(repo_resolved, env=env_a, ensure=False)
        if db_a.exists():
            self.assertEqual(
                _read(sqlite3.connect(str(db_a)), 'SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,))[0][0],
                0,
            )

        # Sub-case B: persistent WAL creation/mutation on every attempt fails closed
        _reset_wal_absent_db()
        counter_file.unlink(missing_ok=True)
        mem_home_b = self.base / 'mem-store-b'
        env_b = self._cli_env(self.home, self.kit_home, mem_home_b)
        env_b.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_DB_PATH': str(db_path),
                'HOOK_COUNTER': str(counter_file),
                'HOOK_MODE': 'always',
                'HOOK_CHILD_SID': child_sid,
                'HOOK_PARENT_SID': parent_sid,
                'HOOK_REPO': repo_resolved,
            }
        )
        res_b = _recall(
            env_b, 'import', '--client', 'agy', '--session', child_sid, '--project', repo, '--json', check=True
        )
        stats_b = json.loads(res_b.stdout)['agy']
        self.assertGreaterEqual(stats_b.get('files_unreadable', 0), 1, msg=stats_b)
        self.assertEqual(stats_b.get('operator_messages_added', 0), 0, msg=stats_b)
        self.assertGreaterEqual(int(counter_file.read_text()), agy_reader._SNAPSHOT_ATTEMPTS)
        db_b = paths.project_db_path(repo_resolved, env=env_b, ensure=False)
        if db_b.exists():
            self.assertEqual(
                _read(sqlite3.connect(str(db_b)), 'SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,))[0][0],
                0,
            )

    def test_agy_reader_cli_refuses_child_published_after_second_wal_check(self):
        hook_dir = self.base / 'sitehook'
        hook_dir.mkdir(parents=True)

        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_resolved = str(repo.resolve())
        parent_sid = 'pub-after-wal-parent'
        child_sid = 'pub-after-wal-child'
        child_prompt = 'ChildPublishedAfterSecondWalCheck'
        t0_ms = _ms(_utc(2026, 6, 5, 2, 15, 0))

        db_path = self.agy_home / 'conversation_summaries.db'
        wal_file = Path(str(db_path) + '-wal')
        shm_file = Path(str(db_path) + '-shm')

        def _seed_wal_present_no_child():
            db_path.unlink(missing_ok=True)
            wal_file.unlink(missing_ok=True)
            shm_file.unlink(missing_ok=True)
            c = sqlite3.connect(str(db_path), isolation_level=None)
            try:
                c.execute('PRAGMA journal_mode=WAL')
                c.execute(
                    (
                        """
                        CREATE TABLE conversation_summaries (
                            conversation_id TEXT PRIMARY KEY,
                            title TEXT NOT NULL DEFAULT '',
                            parent_conversation_id TEXT NOT NULL DEFAULT '',
                            nesting_depth INTEGER NOT NULL DEFAULT 0,
                            workspace_uris TEXT NOT NULL DEFAULT '[]'
                        )
                    """
                    )
                )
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
        self._transcript(
            parent_sid,
            [_prompt(0, '2026-06-05T02:15:00Z', 'ParentPrompt'), _reply(1, '2026-06-05T02:15:05Z', 'ParentAnswer')],
        )
        _write_jsonl(self.history, _typed(child_prompt, t0_ms, repo_resolved, child_sid))
        child_tpath = self.agy_home / 'brain' / child_sid / '.system_generated' / 'logs' / 'transcript_full.jsonl'
        self.assertFalse(child_tpath.exists())

        SHARED_DIR = str(Path(__file__).resolve().parents[1] / 'shared')
        counter_file = self.base / 'wal_check_counter.txt'
        (hook_dir / 'sitecustomize.py').write_text(
            (
                'import json, os, pathlib, sqlite3, sys\n'
                'SHARED_DIR = os.environ["HOOK_SHARED_DIR"]\n'
                'if SHARED_DIR not in sys.path:\n'
                '    sys.path.insert(0, SHARED_DIR)\n'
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
                'agy_reader._read_optional_owned_regular_sha256 = patched_opt\n'
            ),
            encoding='utf-8',
        )

        # Case 1: transcript absent at resolve_session_file stat, published right after second WAL check
        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_SHARED_DIR': SHARED_DIR,
                'HOOK_DB_PATH': str(db_path),
                'HOOK_CHILD_TPATH': str(child_tpath),
                'HOOK_COUNTER': str(counter_file),
                'HOOK_CHILD_SID': child_sid,
                'HOOK_PARENT_SID': parent_sid,
                'HOOK_REPO': repo_resolved,
                'HOOK_CHILD_PROMPT': child_prompt,
            }
        )
        res1 = _recall(
            self.env, 'import', '--client', 'agy', '--session', child_sid, '--project', repo, '--json', check=True
        )
        self.assertGreaterEqual(int(counter_file.read_text()), 2)
        stats1 = json.loads(res1.stdout)['agy']
        self.assertEqual(stats1.get('operator_messages_added', 0), 0, msg=stats1)
        self.assertEqual(stats1.get('files_unreadable', 0), 1, msg=stats1)
        self.assertTrue(child_tpath.exists())
        db_proj = paths.project_db_path(repo_resolved, env=self.env, ensure=False)
        if db_proj.exists():
            self.assertEqual(
                _read(sqlite3.connect(str(db_proj)), 'SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,))[0][
                    0
                ],
                0,
            )

        # Follow-up run now that both metadata & transcript exist refuses child outright
        res1_follow = _recall(
            self.env, 'import', '--client', 'agy', '--session', child_sid, '--project', repo, '--json'
        )
        self.assertEqual(res1_follow.returncode, 1)
        self.assertIn('is a subagent session', res1_follow.stdout + res1_follow.stderr)

        # Case 2: child transcript ALREADY exists when resolve_session_file starts, metadata commits right after resolve_session_file's second WAL check (read_session catches it)
        _seed_wal_present_no_child()
        counter_file.unlink(missing_ok=True)
        mem_home2 = self.base / 'mem-store-2'
        env2 = self._cli_env(self.home, self.kit_home, mem_home2)
        env2.update(self.env)
        env2['MRCALL_KIT_MEMORY_HOME'] = str(mem_home2)
        res2 = _recall(
            env2, 'import', '--client', 'agy', '--session', child_sid, '--project', repo, '--json', check=True
        )
        stats2 = json.loads(res2.stdout)['agy']
        self.assertEqual(stats2.get('operator_messages_added', 0), 0, msg=stats2)
        self.assertEqual(stats2.get('files_unreadable', 0), 1, msg=stats2)
        db_proj2 = paths.project_db_path(repo_resolved, env=env2, ensure=False)
        if db_proj2.exists():
            self.assertEqual(
                _read(sqlite3.connect(str(db_proj2)), 'SELECT COUNT(*) FROM messages WHERE text=?', (child_prompt,))[0][
                    0
                ],
                0,
            )

    def test_agy_reader_cli_records_unreadable_finding_when_no_writable_tmpdir(self):
        hook_dir = self.base / 'sitehook'
        ro_tmp = self.base / 'unwritable-tmp'
        hook_dir.mkdir(parents=True)
        ro_tmp.mkdir(parents=True)
        ro_tmp.chmod(320)
        try:
            repo = self.base / 'repo'
            _repo(repo, commit=False)
            repo_resolved = str(repo.resolve())
            root_sid = 'no-tmpdir-root'
            root_prompt = 'StableNoWalPromptTmpdirTest'
            t0_ms = _ms(_utc(2026, 6, 5, 2, 30, 0))

            self._session(root_sid, Path(repo_resolved))
            db_path = self.agy_home / 'conversation_summaries.db'
            self.assertFalse(Path(str(db_path) + '-wal').exists())
            self._transcript(
                root_sid,
                [_prompt(0, '2026-06-05T02:30:00Z', root_prompt), _reply(1, '2026-06-05T02:30:05Z', 'RootAnswer')],
            )
            _write_jsonl(self.history, _typed(root_prompt, t0_ms, repo_resolved, root_sid))

            (hook_dir / 'sitecustomize.py').write_text(
                (
                    'import os, tempfile\n'
                    'ro = os.environ["HOOK_RO_TMP"]\n'
                    'tempfile.tempdir = None\n'
                    'tempfile._candidate_tempdir_list = lambda: [ro]\n'
                ),
                encoding='utf-8',
            )

            env_hook = self._cli_env(self.home, self.kit_home, self.mem_home)
            env_hook.update(
                {
                    'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                    'CODEX_HOME': str(self.home / '.codex'),
                    'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
                    'PYTHONPATH': str(hook_dir),
                    'HOOK_RO_TMP': str(ro_tmp),
                }
            )

            # Session import records files_unreadable=1 and a catalog finding without aborting
            res_sess = _recall(
                env_hook, 'import', '--client', 'agy', '--session', root_sid, '--project', repo, '--json', check=True
            )
            stats_sess = json.loads(res_sess.stdout)['agy']
            self.assertEqual(stats_sess.get('files_unreadable', 0), 1, msg=stats_sess)
            self.assertEqual(stats_sess.get('operator_messages_added', 0), 0, msg=stats_sess)
            findings = _read(
                store.open_catalog_db(env_hook), "SELECT client, path, kind, detail FROM findings WHERE client='agy'"
            )
            self.assertGreaterEqual(len(findings), 1, msg=findings)
            self.assertTrue(
                any(
                    (
                        f[2] == 'unreadable'
                        and 'conversation_summaries.db' in f[1]
                        and ('temporary directory' in f[3].lower())
                        for f in findings
                    )
                ),
                msg=findings,
            )

            # Project import on a fresh store also records files_unreadable=1 and finding
            mem_home_proj = self.base / 'mem-store-proj'
            env_proj = self._cli_env(self.home, self.kit_home, mem_home_proj)
            env_proj.update(
                {
                    'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                    'CODEX_HOME': str(self.home / '.codex'),
                    'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
                    'PYTHONPATH': str(hook_dir),
                    'HOOK_RO_TMP': str(ro_tmp),
                }
            )
            res_proj = _recall(env_proj, 'import', '--project', repo, '--json', check=True)
            stats_proj = json.loads(res_proj.stdout)['agy']
            self.assertEqual(stats_proj.get('files_unreadable', 0), 1, msg=stats_proj)
            findings_proj = _read(
                store.open_catalog_db(env_proj), "SELECT client, path, kind, detail FROM findings WHERE client='agy'"
            )
            self.assertTrue(
                any(
                    (
                        f[2] == 'unreadable'
                        and 'conversation_summaries.db' in f[1]
                        and ('temporary directory' in f[3].lower())
                        for f in findings_proj
                    )
                ),
                msg=findings_proj,
            )

            # Once TMPDIR is writable again, import succeeds cleanly
            env_clean = self._cli_env(self.home, self.kit_home, self.mem_home)
            env_clean.update(
                {
                    'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                    'CODEX_HOME': str(self.home / '.codex'),
                    'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
                }
            )
            res_ok = _recall(
                env_clean, 'import', '--client', 'agy', '--session', root_sid, '--project', repo, '--json', check=True
            )
            stats_ok = json.loads(res_ok.stdout)['agy']
            self.assertEqual(stats_ok.get('files_unreadable', 0), 0, msg=stats_ok)
            self.assertEqual(stats_ok.get('operator_messages_added', 0), 1, msg=stats_ok)
        finally:
            ro_tmp.chmod(493)

    def test_agy_reader_cli_history_recovery_fails_closed_when_summaries_db_vanishes(self):
        hook_dir = self.base / 'sitehook'
        hook_dir.mkdir(parents=True)

        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_resolved = str(repo.resolve())
        parent_sid = 'vanish-parent'
        child_sid = 'vanish-child'
        parent_prompt = 'VanishParentPrompt'
        child_prompt = 'VanishChildMustNeverEnterHistory'
        t0_ms = _ms(_utc(2026, 6, 5, 3, 0, 0))

        _init_summaries_db(
            self.agy_home,
            [
                (parent_sid, 'parent', '', 0, json.dumps([Path(repo_resolved).as_uri()])),
                (child_sid, 'child', parent_sid, 1, json.dumps([Path(repo_resolved).as_uri()])),
            ],
        )
        self._transcript(
            parent_sid,
            [_prompt(0, '2026-06-05T03:00:00Z', parent_prompt), _reply(1, '2026-06-05T03:00:05Z', 'ParentAnswer')],
        )
        self._transcript(
            child_sid,
            [_prompt(0, '2026-06-05T03:01:00Z', child_prompt), _reply(1, '2026-06-05T03:01:05Z', 'ChildAnswer')],
        )
        (self.history).write_text(
            '\n'.join(
                [
                    json.dumps(_typed(parent_prompt, t0_ms, repo_resolved, parent_sid)),
                    json.dumps(_typed(child_prompt, t0_ms + 60000, repo_resolved, child_sid)),
                ]
            )
            + '\n',
            encoding='utf-8',
        )

        db_path = self.agy_home / 'conversation_summaries.db'
        db_bak = self.base / 'conversation_summaries.db.bak'
        SHARED_DIR = str(Path(__file__).resolve().parents[1] / 'shared')
        trigger_flag = self.base / 'vanished.flag'
        (hook_dir / 'sitecustomize.py').write_text(
            (
                'import os, pathlib, sys, traceback\n'
                'SHARED_DIR = os.environ["HOOK_SHARED_DIR"]\n'
                'if SHARED_DIR not in sys.path:\n'
                '    sys.path.insert(0, SHARED_DIR)\n'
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
                'agy_reader._connect_summaries_ro = patched_connect\n'
            ),
            encoding='utf-8',
        )

        env_hook = self._cli_env(self.home, self.kit_home, self.mem_home)
        env_hook.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
                'PYTHONPATH': str(hook_dir),
                'HOOK_SHARED_DIR': SHARED_DIR,
                'HOOK_DB_PATH': str(db_path),
                'HOOK_DB_BAK': str(db_bak),
                'HOOK_FLAG': str(trigger_flag),
            }
        )
        res1 = _recall(env_hook, 'import', '--project', repo, '--json', check=True)
        self.assertTrue(trigger_flag.exists())
        stats1 = json.loads(res1.stdout)['agy']
        self.assertEqual(stats1.get('history_only', {}).get('messages_added', 0), 0, msg=stats1)
        self.assertEqual(stats1.get('operator_messages_added', 0), 1, msg=stats1)

        # Restore summaries DB and re-run without hook: child still has zero rows
        if db_bak.exists():
            db_bak.replace(db_path)
        env_clean = self._cli_env(self.home, self.kit_home, self.mem_home)
        env_clean.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
        _recall(env_clean, 'import', '--project', repo, '--json', check=True)

        db_proj = paths.project_db_path(repo_resolved, env=env_clean, ensure=False)
        rows = _read(sqlite3.connect(str(db_proj)), 'SELECT session_id, text, origin FROM messages')
        self.assertEqual([(r[0], r[1]) for r in rows], [(parent_sid, parent_prompt)])

    def test_agy_reader_cli_startup_makes_progress_with_delayed_lstat_while_excluding_child(self):
        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_resolved = str(repo.resolve())
        t0_ms = _ms(_utc(2026, 6, 5, 3, 20, 0))

        rows = [('00-child', 'child', '01-root', 1, json.dumps([Path(repo_resolved).as_uri()]))]
        hist_lines = [json.dumps(_typed('StartupDelayedChildPrompt', t0_ms, repo_resolved, '00-child'))]
        self._transcript(
            '00-child',
            [
                _prompt(0, '2026-06-05T03:20:00Z', 'StartupDelayedChildPrompt'),
                _reply(1, '2026-06-05T03:20:05Z', 'ChildAnswer'),
            ],
        )
        for i in range(1, 11):
            sid = f'{i:02d}-root'
            prompt = f'StartupDelayedRootPrompt-{i:02d}'
            rows.append((sid, f'root-{i:02d}', '', 0, json.dumps([Path(repo_resolved).as_uri()])))
            ts = _utc(2026, 6, 5, 3, 20 + i, 0)
            hist_lines.append(json.dumps(_typed(prompt, ts, repo_resolved, sid)))
            self._transcript(sid, [_prompt(0, ts, prompt), _reply(1, ts + _secs(5), f'RootAnswer-{i:02d}')])
        _init_summaries_db(self.agy_home, rows)
        (self.history).write_text('\n'.join(hist_lines) + '\n', encoding='utf-8')

        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
        # Initialize empty registered project store so `recall slice startup` performs bounded top-up
        cat, pdb = store.prepare_project_store(repo_resolved, env=self.env)
        pdb.close()
        cat.close()

        db_proj = paths.project_db_path(repo_resolved, env=self.env, ensure=False)

        counts = []
        expected_roots = {f'{i:02d}-root' for i in range(1, 11)}
        sids = []
        for _step in range(7):
            with self._each_transcript_check_takes(0.22):
                payload = _recall_json(self.env, 'slice', 'startup', '--project', repo)
            sids = [
                r[0]
                for r in _read(sqlite3.connect(str(db_proj)), 'SELECT session_id FROM messages ORDER BY session_id')
            ]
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
        self.assertEqual(
            len(sids), 10, msg=('expected all 10 roots imported across bounded startup calls', counts, sids)
        )
        self.assertEqual(set(sids), expected_roots)
        self.assertFalse((self.agy_home / 'agy-discovery-cursor.json').exists())
        self.assertFalse(list(self.agy_home.glob('*cursor*')))
        self.assertTrue(list(self.mem_home.glob('.agy-discovery-cursor-*.json')))

    def test_agy_reader_cli_alternating_projects_startup_progress_with_delayed_lstat(self):
        repo_a = self.base / 'repo_a'
        repo_b = self.base / 'repo_b'
        for repo in (repo_a, repo_b):
            _repo(repo, commit=False)
        repo_a_res = str(repo_a.resolve())
        repo_b_res = str(repo_b.resolve())

        sid_b = '01-sess-b'
        sid_a = '02-sess-a'
        prompt_b = 'AlternatingPromptRepoB'
        prompt_a = 'AlternatingPromptRepoA'
        t0_ms = _ms(_utc(2026, 6, 5, 4, 0, 0))

        _init_summaries_db(
            self.agy_home,
            [
                (sid_b, 'repo b session', '', 0, json.dumps([Path(repo_b_res).as_uri()])),
                (sid_a, 'repo a session', '', 0, json.dumps([Path(repo_a_res).as_uri()])),
            ],
        )
        self._transcript(
            sid_b, [_prompt(0, '2026-06-05T04:00:00Z', prompt_b), _reply(1, '2026-06-05T04:00:05Z', 'AnswerB')]
        )
        self._transcript(
            sid_a, [_prompt(0, '2026-06-05T04:01:00Z', prompt_a), _reply(1, '2026-06-05T04:01:05Z', 'AnswerA')]
        )
        (self.history).write_text(
            '\n'.join(
                [
                    json.dumps(_typed(prompt_b, t0_ms, repo_b_res, sid_b)),
                    json.dumps(_typed(prompt_a, t0_ms + 60000, repo_a_res, sid_a)),
                ]
            )
            + '\n',
            encoding='utf-8',
        )

        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
        for root_res in (repo_a_res, repo_b_res):
            cat, pdb = store.prepare_project_store(root_res, env=self.env)
            pdb.close()
            cat.close()

        db_a = paths.project_db_path(repo_a_res, env=self.env, ensure=False)
        db_b = paths.project_db_path(repo_b_res, env=self.env, ensure=False)
        texts_a, texts_b = (set(), set())
        for step in range(6):
            target_repo = repo_a if step % 2 == 0 else repo_b
            with self._each_transcript_check_takes(0.82):
                _recall(self.env, 'slice', 'startup', '--project', target_repo, check=True)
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
        self.assertFalse(list(self.agy_home.glob('*cursor*')))

    def test_agy_reader_cli_missing_transcripts_and_partial_retry_under_bounded_startup(self):
        """SENT__870__"""
        # Part A: two directories missing transcript_full.jsonl with 820ms discovery lstat delay must not starve valid third session
        home_a = self.base / 'home_a'
        agy_a = home_a / '.gemini' / 'antigravity-cli'
        kit_a = home_a / '.config' / 'pa2s'
        mem_a = self.base / 'mem_a'
        agy_a.mkdir(parents=True)
        kit_a.mkdir(parents=True)
        repo_a = self.base / 'repo_a'
        _repo(repo_a, commit=False)
        repo_a_res = str(repo_a.resolve())
        t0_ms = _ms(_utc(2026, 6, 5, 4, 15, 0))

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
                _prompt(0, '2026-06-05T04:15:00Z', 'ChildMissingTranscriptCase'),
                _reply(1, '2026-06-05T04:15:05Z', 'ChildAnswer'),
            ],
        )
        valid_prompt = 'ValidAfterMissingTranscripts'
        _write_transcript(
            agy_a,
            '03-valid',
            [_prompt(0, '2026-06-05T04:16:00Z', valid_prompt), _reply(1, '2026-06-05T04:16:05Z', 'ValidAnswer')],
        )
        (agy_a / 'history.jsonl').write_text(
            '\n'.join(
                [
                    json.dumps(_typed('ChildMissingTranscriptCase', t0_ms, repo_a_res, '00-child')),
                    json.dumps(_typed(valid_prompt, t0_ms + 60000, repo_a_res, '03-valid')),
                ]
            )
            + '\n',
            encoding='utf-8',
        )
        env_a = self._cli_env(home_a, kit_a, mem_a)
        env_a.update(
            {
                'CLAUDE_CONFIG_DIR': str(home_a / '.claude'),
                'CODEX_HOME': str(home_a / '.codex'),
                'XDG_DATA_HOME': str(home_a / '.local' / 'share'),
            }
        )
        cat_a, pdb_a = store.prepare_project_store(repo_a_res, env=env_a)
        pdb_a.close()
        cat_a.close()
        db_a = paths.project_db_path(repo_a_res, env=env_a, ensure=False)
        seen_a = set()
        for step in range(4):
            with self._each_transcript_check_takes(0.82):
                _recall(env_a, 'slice', 'startup', '--project', repo_a, check=True)
            seen_a = {r[0] for r in _read(sqlite3.connect(str(db_a)), 'SELECT text FROM messages')}
            if valid_prompt in seen_a:
                break
        self.assertEqual(seen_a, {valid_prompt})

        # Part B: a partial mid-file import retains retry across bounded startup calls without getting skipped by the cursor
        home_b = self.base / 'home_b'
        agy_b = home_b / '.gemini' / 'antigravity-cli'
        kit_b = home_b / '.config' / 'pa2s'
        mem_b = self.base / 'mem_b'
        hook_b = self.base / 'hook_b'
        agy_b.mkdir(parents=True)
        kit_b.mkdir(parents=True)
        hook_b.mkdir(parents=True)
        repo_b = self.base / 'repo_b'
        _repo(repo_b, commit=False)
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
            ts_k = _utc(2026, 6, 5, 4, 20, k * 10)
            partial_steps.append(_prompt(k * 2, ts_k, pt))
            partial_steps.append(_reply(k * 2 + 1, ts_k + _secs(3), f'PartialAns-{k}'))
            partial_hist.append(json.dumps(_typed(pt, ts_k, repo_b_res, '02-partial')))
        _write_transcript(agy_b, '02-partial', partial_steps)
        _write_transcript(
            agy_b,
            '03-after',
            [_prompt(0, '2026-06-05T04:22:00Z', 'AfterPartialPrompt'), _reply(1, '2026-06-05T04:22:05Z', 'AfterAns')],
        )
        partial_hist.append(
            json.dumps(_typed('AfterPartialPrompt', _utc(2026, 6, 5, 4, 22, 0), repo_b_res, '03-after'))
        )
        (agy_b / 'history.jsonl').write_text('\n'.join(partial_hist) + '\n', encoding='utf-8')
        env_b = self._cli_env(home_b, kit_b, mem_b)
        env_b.update(
            {
                'CLAUDE_CONFIG_DIR': str(home_b / '.claude'),
                'CODEX_HOME': str(home_b / '.codex'),
                'XDG_DATA_HOME': str(home_b / '.local' / 'share'),
            }
        )
        cat_b, pdb_b = store.prepare_project_store(repo_b_res, env=env_b)
        pdb_b.close()
        cat_b.close()
        SHARED_DIR = str(Path(__file__).resolve().parents[1] / 'shared')
        # Force first read_session call of 02-partial to return incomplete=True after scanning 2 turns
        partial_flag = self.base / 'partial_once.flag'
        (hook_b / 'sitecustomize.py').write_text(
            (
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
                'agy_reader.read_session = cut_once_read\n'
            ),
            encoding='utf-8',
        )
        env_b_hook = dict(env_b, PYTHONPATH=str(hook_b), HOOK_SHARED_DIR=SHARED_DIR, HOOK_FLAG=str(partial_flag))
        db_b = paths.project_db_path(repo_b_res, env=env_b, ensure=False)

        r1 = _recall(env_b_hook, 'slice', 'startup', '--project', repo_b, check=True)
        self.assertTrue(json.loads(r1.stdout).get('import_incomplete'))
        texts1 = {r[0] for r in _read(sqlite3.connect(str(db_b)), 'SELECT text FROM messages')}
        self.assertEqual(texts1, {'PartialPrompt-0', 'PartialPrompt-1'})

        r2 = _recall(env_b_hook, 'slice', 'startup', '--project', repo_b, check=True)
        self.assertFalse(json.loads(r2.stdout).get('import_incomplete'))
        texts2 = {r[0] for r in _read(sqlite3.connect(str(db_b)), 'SELECT text FROM messages')}
        self.assertEqual(texts2, {f'PartialPrompt-{k}' for k in range(6)} | {'AfterPartialPrompt'})

    def test_agy_reader_cli_unattributed_partial_eof_unblocks_startup_and_recovers_later_metadata(self):
        hook_dir = self.base / 'sitehook'
        hook_dir.mkdir(parents=True)

        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_res = str(repo.resolve())
        t0_ms = _ms(_utc(2026, 6, 5, 4, 35, 0))

        _init_summaries_db(
            self.agy_home,
            [('01-unattr', 'unattr', '', 0, '[]'), ('02-valid', 'valid', '', 0, json.dumps([Path(repo_res).as_uri()]))],
        )
        unattr_p0 = 'UnattrEarlyPrompt'
        unattr_p1 = 'UnattrLatePrompt'
        valid_p = 'ValidAfterUnattrPartial'
        self._transcript(
            '01-unattr',
            [
                _prompt(0, '2026-06-05T04:35:00Z', unattr_p0),
                _reply(1, '2026-06-05T04:35:05Z', 'UnattrAns0'),
                _prompt(2, '2026-06-05T04:35:10Z', unattr_p1),
                _reply(3, '2026-06-05T04:35:15Z', 'UnattrAns1'),
            ],
        )
        self._transcript(
            '02-valid', [_prompt(0, '2026-06-05T04:36:00Z', valid_p), _reply(1, '2026-06-05T04:36:05Z', 'ValidAns')]
        )
        _write_jsonl(self.history, _typed(valid_p, t0_ms + 60000, repo_res, '02-valid'))

        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
        cat_init, pdb_init = store.prepare_project_store(repo_res, env=self.env)
        pdb_init.close()
        cat_init.close()

        SHARED_DIR = str(Path(__file__).resolve().parents[1] / 'shared')
        flag = self.base / 'cut_unattr_once.flag'
        (hook_dir / 'sitecustomize.py').write_text(
            (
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
                'agy_reader.read_session = cut_once\n'
            ),
            encoding='utf-8',
        )
        env_cut = dict(self.env, PYTHONPATH=str(hook_dir), HOOK_SHARED_DIR=SHARED_DIR, HOOK_FLAG=str(flag))

        # Call 1: forced partial cutoff on unattributed 01-unattr leaves status='partial' in catalog
        r1 = _recall(env_cut, 'slice', 'startup', '--project', repo, check=True)
        self.assertTrue(json.loads(r1.stdout).get('import_incomplete'))
        st1 = _read(
            store.open_catalog_db(self.env), "SELECT status FROM files WHERE client='agy' AND session_id='01-unattr'"
        )[0]
        self.assertEqual(st1[0], 'partial')

        # Call 2: unmodified startup reaches EOF on 01-unattr, caches EOF 'unrelated' state, and imports 02-valid cleanly
        r2 = _recall(self.env, 'slice', 'startup', '--project', repo, check=True)
        self.assertFalse(json.loads(r2.stdout).get('import_incomplete'))
        st2 = _read(
            store.open_catalog_db(self.env),
            "SELECT status, cursor FROM files WHERE client='agy' AND session_id='01-unattr'",
        )[0]
        self.assertIsNotNone(st2)
        self.assertEqual(st2[0], 'unrelated')
        self.assertGreater(json.loads(st2[1]).get('offset', 0), 0)
        db_proj = paths.project_db_path(repo_res, env=self.env, ensure=False)
        texts2 = {r[0] for r in _read(sqlite3.connect(str(db_proj)), 'SELECT text FROM messages')}
        self.assertEqual(texts2, {valid_p})

        # Publish workspace metadata for 01-unattr later and verify unmodified startup recovers both early & late turns
        meta_conn = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        try:
            meta_conn.execute(
                'UPDATE conversation_summaries SET workspace_uris=? WHERE conversation_id=?',
                (json.dumps([Path(repo_res).as_uri()]), '01-unattr'),
            )
            meta_conn.commit()
        finally:
            meta_conn.close()
        _append_jsonl(
            self.history,
            _typed(unattr_p0, t0_ms, repo_res, '01-unattr'),
            _typed(unattr_p1, t0_ms + 10000, repo_res, '01-unattr'),
        )

        r3 = _recall(self.env, 'slice', 'startup', '--project', repo, check=True)
        self.assertFalse(json.loads(r3.stdout).get('import_incomplete'))
        texts3 = {r[0] for r in _read(sqlite3.connect(str(db_proj)), 'SELECT text FROM messages')}
        self.assertEqual(texts3, {valid_p, unattr_p0, unattr_p1})

    def test_agy_reader_cli_partial_touch_then_unrelated_eof_clears_after_compaction_marker(self):
        hook_dir = self.base / 'sitehook'
        hook_dir.mkdir(parents=True)

        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_res = str(repo.resolve())
        t0_ms = _ms(_utc(2026, 6, 5, 4, 40, 0))

        _init_summaries_db(
            self.agy_home,
            [('01-touch', 'touch', '', 0, '[]'), ('02-later', 'later', '', 0, json.dumps([Path(repo_res).as_uri()]))],
        )
        touch_p0 = 'TouchEarlyPrompt'
        tail_p1 = 'TailNoTouchPrompt'
        later_p = 'ValidAfterTouchPartial'
        ckpt_body = _hand_off('Verify partial touch')
        steps_part1 = [
            _prompt(0, '2026-06-05T04:40:00Z', touch_p0),
            _reply(1, '2026-06-05T04:40:05Z', ckpt_body, writes=Path(repo_res) / 'touched.txt'),
            _prompt(2, '2026-06-05T04:40:10Z', 'MidUnrelatedPrompt'),
            _reply(3, '2026-06-05T04:40:15Z', 'MidUnrelatedAns'),
        ]
        tpath_touch = self._transcript('01-touch', steps_part1)
        self._transcript(
            '02-later', [_prompt(0, '2026-06-05T04:41:00Z', later_p), _reply(1, '2026-06-05T04:41:05Z', 'LaterAns')]
        )
        _write_jsonl(self.history, _typed(later_p, t0_ms + 60000, repo_res, '02-later'))

        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
        cat_init, pdb_init = store.prepare_project_store(repo_res, env=self.env)
        pdb_init.close()
        cat_init.close()

        SHARED_DIR = str(Path(__file__).resolve().parents[1] / 'shared')
        flag = self.base / 'cut_touch_once.flag'
        (hook_dir / 'sitecustomize.py').write_text(
            (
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
                'agy_reader.read_session = cut_once\n'
            ),
            encoding='utf-8',
        )
        env_cut = dict(self.env, PYTHONPATH=str(hook_dir), HOOK_SHARED_DIR=SHARED_DIR, HOOK_FLAG=str(flag))

        # Call 1: partial scan records checkpoint + sets incomplete_imports & catalog partial
        r1 = _recall(env_cut, 'slice', 'startup', '--project', repo, check=True)
        self.assertTrue(json.loads(r1.stdout).get('import_incomplete'))
        st1 = _read(
            store.open_catalog_db(self.env), "SELECT status FROM files WHERE client='agy' AND session_id='01-touch'"
        )[0]
        self.assertEqual(st1[0], 'partial')
        db_proj = paths.project_db_path(repo_res, env=self.env, ensure=False)
        pdb1 = sqlite3.connect(str(db_proj))
        try:
            self.assertTrue(store.import_incomplete(pdb1, 'agy', '01-touch'))
        finally:
            pdb1.close()
        ac1 = slices.after_compaction_slice(repo_res, 'agy', '01-touch', env=self.env)
        self.assertIn('Verify partial touch', ac1)
        self.assertIn('the import behind this text is incomplete', ac1)

        # Append unrelated tail turn while 01-touch stays unattributed, then run unmodified startup
        _append_jsonl(
            tpath_touch,
            *[_prompt(4, '2026-06-05T04:40:20Z', tail_p1), _reply(5, '2026-06-05T04:40:25Z', 'TailNoTouchAns')],
        )

        r2 = _recall(self.env, 'slice', 'startup', '--project', repo, check=True)
        self.assertFalse(json.loads(r2.stdout).get('import_incomplete'))
        st2 = _read(
            store.open_catalog_db(self.env),
            "SELECT status, cursor FROM files WHERE client='agy' AND session_id='01-touch'",
        )[0]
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
        self._transcript(
            '03-newer', [_prompt(0, '2026-06-05T04:42:00Z', newer_p), _reply(1, '2026-06-05T04:42:05Z', 'NewerAns')]
        )
        mc_newer = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        try:
            mc_newer.execute(
                'INSERT INTO conversation_summaries(conversation_id, title, parent_conversation_id, nesting_depth, workspace_uris) VALUES(?,?,?,?,?)',
                ('03-newer', 'newer', '', 0, json.dumps([Path(repo_res).as_uri()])),
            )
            mc_newer.commit()
        finally:
            mc_newer.close()
        _append_jsonl(self.history, _typed(newer_p, t0_ms + 120000, repo_res, '03-newer'))

        guard_dir = self.base / 'siteguard_byte0'
        guard_dir.mkdir(parents=True)
        (guard_dir / 'sitecustomize.py').write_text(
            (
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
                'agy_reader.read_session = fail_on_byte0_rescan\n'
            ),
            encoding='utf-8',
        )
        env_guard = dict(self.env, PYTHONPATH=str(guard_dir), HOOK_SHARED_DIR=SHARED_DIR)
        r3 = _recall(env_guard, 'slice', 'startup', '--project', repo, check=True)
        self.assertFalse(json.loads(r3.stdout).get('import_incomplete'))
        pdb3 = sqlite3.connect(str(db_proj))
        try:
            self.assertFalse(store.import_incomplete(pdb3, 'agy', '01-touch'))
            texts3 = {r[0] for r in pdb3.execute('SELECT text FROM messages').fetchall()}
        finally:
            pdb3.close()
        self.assertEqual(texts3, {touch_p0, later_p, newer_p})

        ac_inplace = _recall(
            self.env,
            'slice',
            'after-compaction',
            '--client',
            'agy',
            '--session',
            '01-touch',
            '--project',
            repo,
            check=True,
        )
        self.assertIn('Verify partial touch', ac_inplace.stdout)
        self.assertNotIn('the import behind this text is incomplete', ac_inplace.stdout)

        # Expire transcript; after-compaction slice must still show checkpoint without false partial warning
        saved_touch_bytes = tpath_touch.read_bytes()
        tpath_touch.unlink()
        ac2 = _recall(
            self.env,
            'slice',
            'after-compaction',
            '--client',
            'agy',
            '--session',
            '01-touch',
            '--project',
            repo,
            check=True,
        )
        self.assertIn('Verify partial touch', ac2.stdout)
        self.assertNotIn('the import behind this text is incomplete', ac2.stdout)

        # Restore transcript + publish workspace metadata later: unmodified startup recovers all 01-touch prompts from byte 0
        tpath_touch.parent.mkdir(parents=True, exist_ok=True)
        tpath_touch.write_bytes(saved_touch_bytes)
        mc_pub = sqlite3.connect(str(self.agy_home / 'conversation_summaries.db'))
        try:
            mc_pub.execute(
                'UPDATE conversation_summaries SET workspace_uris=? WHERE conversation_id=?',
                (json.dumps([Path(repo_res).as_uri()]), '01-touch'),
            )
            mc_pub.commit()
        finally:
            mc_pub.close()
        _append_jsonl(
            self.history,
            _typed(touch_p0, t0_ms, repo_res, '01-touch'),
            _typed('MidUnrelatedPrompt', t0_ms + 10000, repo_res, '01-touch'),
            _typed(tail_p1, t0_ms + 20000, repo_res, '01-touch'),
        )
        r4 = _recall(self.env, 'slice', 'startup', '--project', repo, check=True)
        self.assertFalse(json.loads(r4.stdout).get('import_incomplete'))
        pdb4 = sqlite3.connect(str(db_proj))
        try:
            self.assertFalse(store.import_incomplete(pdb4, 'agy', '01-touch'))
            texts4 = {r[0] for r in pdb4.execute('SELECT text FROM messages').fetchall()}
        finally:
            pdb4.close()
        self.assertEqual(texts4, {touch_p0, 'MidUnrelatedPrompt', tail_p1, later_p, newer_p})

    def test_agy_reader_cli_replaced_same_size_unattributed_transcript_recovers_touch_turn(self):
        """SENT__907__"""
        repo = self.base / 'repo'
        _repo(repo, commit=False)
        repo_res = str(repo.resolve())
        _init_summaries_db(self.agy_home, [('01-repl', 'repl', '', 0, '[]')])

        repl_steps = [
            _prompt(0, '2026-06-05T04:45:00Z', 'Touches project!'),
            _reply(1, '2026-06-05T04:45:05Z', 'Done.', writes=Path(repo_res) / 'touched.txt'),
        ]
        repl_bytes = ''.join((json.dumps(s) + '\n' for s in repl_steps)).encode('utf-8')

        orig_base = [
            _prompt(0, '2026-06-05T04:45:00Z', 'Unrelated initial prompt'),
            _reply(1, '2026-06-05T04:45:05Z', ''),
        ]
        orig_unpadded = ''.join((json.dumps(s) + '\n' for s in orig_base)).encode('utf-8')
        pad_len = len(repl_bytes) - len(orig_unpadded)
        self.assertGreater(pad_len, 0)
        orig_base[1]['content'] = 'x' * pad_len
        orig_bytes = ''.join((json.dumps(s) + '\n' for s in orig_base)).encode('utf-8')
        self.assertEqual(len(orig_bytes), len(repl_bytes))

        tpath = self.agy_home / 'brain' / '01-repl' / '.system_generated' / 'logs' / 'transcript_full.jsonl'
        tpath.parent.mkdir(parents=True, exist_ok=True)
        tpath.write_bytes(orig_bytes)
        orig_inode = tpath.stat().st_ino
        orig_size = tpath.stat().st_size

        self.env.update(
            {
                'CLAUDE_CONFIG_DIR': str(self.home / '.claude'),
                'CODEX_HOME': str(self.home / '.codex'),
                'XDG_DATA_HOME': str(self.home / '.local' / 'share'),
            }
        )
        cat_init, pdb_init = store.prepare_project_store(repo_res, env=self.env)
        pdb_init.close()
        cat_init.close()

        # Call 1: initial unattributed non-touching scan reaches EOF
        r1 = _recall(self.env, 'slice', 'startup', '--project', repo, check=True)
        self.assertFalse(json.loads(r1.stdout).get('import_incomplete'))
        row1 = _read(
            store.open_catalog_db(self.env),
            "SELECT status, inode, cursor FROM files WHERE client='agy' AND session_id='01-repl'",
        )[0]
        self.assertEqual(row1[0], 'unrelated')
        self.assertEqual(row1[1], orig_inode)
        self.assertEqual(json.loads(row1[2]).get('offset'), orig_size)
        db_proj = paths.project_db_path(repo_res, env=self.env, ensure=False)
        self.assertEqual(_read(sqlite3.connect(str(db_proj)), 'SELECT COUNT(*) FROM messages')[0][0], 0)

        # Replace transcript at the same path with a new inode and exact same size
        tmp_path = tpath.with_name('transcript_full.jsonl.new')
        tmp_path.write_bytes(repl_bytes)
        os.replace(tmp_path, tpath)
        new_inode = tpath.stat().st_ino
        self.assertNotEqual(new_inode, orig_inode)
        self.assertEqual(tpath.stat().st_size, orig_size)

        # Call 2: unmodified startup without workspace metadata invalidates old cursor and imports touch turn
        r2 = _recall(self.env, 'slice', 'startup', '--project', repo, check=True)
        self.assertFalse(json.loads(r2.stdout).get('import_incomplete'))
        texts2 = {r[0] for r in _read(sqlite3.connect(str(db_proj)), 'SELECT text FROM messages')}
        self.assertEqual(texts2, {'Touches project!'})
        row2 = _read(
            store.open_catalog_db(self.env),
            "SELECT status, inode FROM files WHERE client='agy' AND session_id='01-repl'",
        )[0]
        self.assertEqual(row2[0], 'complete')
        self.assertEqual(row2[1], new_inode)


if __name__ == '__main__':
    unittest.main()
