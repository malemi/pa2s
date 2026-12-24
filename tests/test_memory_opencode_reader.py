"""Deterministic tests for shared/memory/opencode.py against a built fixture database.

No text from a real session appears here or in the fixture: every path, command and message
below is invented for this test. Run: python3 tests/test_memory_opencode_reader.py
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'shared'))
from memory import opencode as oc  # noqa: E402


SCHEMA = """
CREATE TABLE session_v2(
    id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, directory TEXT, title TEXT,
    version TEXT, agent TEXT, model TEXT, time_created INTEGER, time_updated INTEGER,
    time_viewed INTEGER);
CREATE TABLE session_message(
    id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER, time_created INTEGER, data TEXT);
CREATE TABLE session(
    id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, directory TEXT, title TEXT,
    version TEXT, model TEXT, time_created INTEGER, time_updated INTEGER);
CREATE TABLE message(id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT);
CREATE TABLE part(id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, time_created INTEGER, data TEXT);
"""

PROJECT = '/fixture/project'


def _db_env(db_dir):
    return {'XDG_DATA_HOME': str(db_dir / 'data'), 'XDG_STATE_HOME': str(db_dir / 'state'),
            'XDG_CONFIG_HOME': str(db_dir / 'config'), 'HOME': str(db_dir)}


def build_fixture(env):
    data_dir = Path(env['XDG_DATA_HOME']) / 'opencode'
    data_dir.mkdir(parents=True)
    db_path = data_dir / 'opencode.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(SCHEMA)

    def insert_v2(session_id, parent_id, directory, model, time_viewed=None, agent='build', version='2.0.32'):
        conn.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                      (session_id, 'proj', parent_id, directory, 'fixture title', version, agent,
                       json.dumps({'id': model, 'providerID': 'fixture'}), 1000, 2000, time_viewed))

    def insert_msg(session_id, mtype, seq, at, data):
        mid = f'msg_{session_id}_{seq}'
        conn.execute('INSERT INTO session_message VALUES(?,?,?,?,?,?)',
                      (mid, session_id, mtype, seq, at, json.dumps(data)))
        return mid

    # Session A: TUI-viewed, with a plain typed message, a command-expansion message, a
    # compaction, and a child "task" tool call whose own session has a bash command.
    insert_v2('ses_A', None, PROJECT, 'fixture-model', time_viewed=5000)
    insert_msg('ses_A', 'user', 0, 1000, {'text': 'FIXTURE-TYPED-ONE please help'})
    insert_msg('ses_A', 'assistant', 1, 1100, {'content': [{'type': 'text', 'text': 'FIXTURE-ANSWER-ONE'}]})
    insert_msg('ses_A', 'user', 2, 1200, {'text': 'EXPANDED-FIXTURE for WIDGET, go.'})
    insert_msg('ses_A', 'assistant', 3, 1300, {'content': [
        {'type': 'text', 'text': 'FIXTURE-ANSWER-TWO'},
        {'type': 'tool', 'name': 'edit', 'state': {'status': 'completed', 'input': {'filePath': '/fixture/project/a.py'}}},
        {'type': 'tool', 'name': 'task', 'state': {'status': 'completed', 'input': {'task_id': 'ses_child'},
                                                    'metadata': {'sessionId': 'ses_child'}}},
    ], 'tokens': {'input': 100, 'output': 20, 'reasoning': 5, 'cache': {'read': 10, 'write': 0}},
       'model': {'providerID': 'fixture', 'id': 'fixture-model'}})
    insert_msg('ses_A', 'compaction', 4, 1400, {'reason': 'auto'})
    insert_msg('ses_A', 'user', 5, 1500, {'text': 'FIXTURE-TYPED-TWO after compaction'})

    insert_v2('ses_child', 'ses_A', PROJECT, 'fixture-model')
    insert_msg('ses_child', 'user', 0, 1210, {'text': 'You are a subagent spawned by another session.\nFIXTURE-SUBTASK'})
    insert_msg('ses_child', 'assistant', 1, 1220, {'content': [
        {'type': 'text', 'text': 'FIXTURE-SUBTASK-DONE'},
        {'type': 'tool', 'name': 'bash', 'state': {'status': 'completed', 'input': {'command': 'echo fixture-child'}}},
    ]})

    # Session B: never viewed (headless-shaped), single message, no match to any template.
    insert_v2('ses_B', None, PROJECT, 'fixture-model', time_viewed=None)
    insert_msg('ses_B', 'user', 0, 2000, {'text': '"FIXTURE-RUN-PROMPT one two"'})
    insert_msg('ses_B', 'assistant', 1, 2100, {'content': [{'type': 'text', 'text': 'FIXTURE-RUN-ANSWER'}]})

    # Session D: started in a subdirectory of the project; its command still lives at the
    # project root, not beside this session's own working directory.
    insert_v2('ses_D', None, PROJECT + '/sub', 'fixture-model', time_viewed=6000)
    insert_msg('ses_D', 'user', 0, 3000, {'text': 'EXPANDED-FIXTURE for GADGET, go.'})
    insert_msg('ses_D', 'assistant', 1, 3100, {'content': [{'type': 'text', 'text': 'FIXTURE-ANSWER-SUB'}]})

    # Session E: lives in session_v2 (not the legacy tables) but under a release-1.x version
    # string, with time_viewed still NULL -- the real shape found on this machine (task item 1):
    # every session_v2 row it has, release 1.17.18, carries time_viewed NULL regardless of
    # whether the TUI displayed it, because that tracking postdates the release line.
    insert_v2('ses_E', None, PROJECT, 'fixture-model', time_viewed=None, version='1.17.18')
    insert_msg('ses_E', 'user', 0, 4000, {'text': 'FIXTURE-RELEASE-ONE typed in the old TUI'})
    insert_msg('ses_E', 'assistant', 1, 4100, {'content': [{'type': 'text', 'text': 'FIXTURE-ANSWER-RELEASE-ONE'}]})

    # Session C: legacy-only (v1 shape), never migrated to session_v2 at all.
    conn.execute('INSERT INTO session VALUES(?,?,?,?,?,?,?,?,?)',
                  ('ses_C', 'proj', None, PROJECT, 'fixture title', '1.18.1',
                   json.dumps({'id': 'fixture-legacy-model', 'providerID': 'fixture'}), 500, 600))
    conn.execute('INSERT INTO message VALUES(?,?,?,?)',
                 ('m_C_0', 'ses_C', 500, json.dumps({'role': 'user', 'time': 500})))
    conn.execute('INSERT INTO part VALUES(?,?,?,?,?)',
                 ('p_C_0', 'm_C_0', 'ses_C', 500, json.dumps({'type': 'text', 'text': 'FIXTURE-LEGACY-PROMPT'})))
    conn.execute('INSERT INTO message VALUES(?,?,?,?)',
                 ('m_C_1', 'ses_C', 600, json.dumps({'role': 'assistant', 'time': 600})))
    conn.execute('INSERT INTO part VALUES(?,?,?,?,?)',
                 ('p_C_1', 'm_C_1', 'ses_C', 600, json.dumps({'type': 'text', 'text': 'FIXTURE-LEGACY-ANSWER'})))
    conn.execute('INSERT INTO part VALUES(?,?,?,?,?)',
                 ('p_C_2', 'm_C_1', 'ses_C', 600, json.dumps({'type': 'patch', 'files': ['/fixture/project/legacy.py'], 'hash': 'h'})))

    conn.commit()
    conn.close()

    # A session that is also mirrored in the legacy tables (real-world shape): must not double-count.
    conn = sqlite3.connect(str(db_path))
    conn.execute('INSERT INTO session VALUES(?,?,?,?,?,?,?,?,?)',
                 ('ses_A', 'proj', None, PROJECT, 'fixture title', '1.18.1',
                  json.dumps({'id': 'fixture-model', 'providerID': 'fixture'}), 1000, 2000))
    conn.execute('INSERT INTO message VALUES(?,?,?,?)',
                 ('m_A_mirror', 'ses_A', 1000, json.dumps({'role': 'user', 'time': 1000})))
    conn.execute('INSERT INTO part VALUES(?,?,?,?,?)',
                 ('p_A_mirror', 'm_A_mirror', 'ses_A', 1000, json.dumps({'type': 'text', 'text': 'FIXTURE-TYPED-ONE please help'})))
    conn.commit()
    conn.close()

    return db_path


def build_command_template(env):
    command_dir = Path(PROJECT) / '.opencode' / 'commands'
    command_dir.mkdir(parents=True, exist_ok=True)
    (command_dir / 'fixturecmd.md').write_text('---\ndescription: fixture\n---\nEXPANDED-FIXTURE for $ARGUMENTS, go.\n')


def check(label, condition):
    status = 'ok' if condition else 'FAIL'
    print(f'{status}: {label}')
    if not condition:
        raise SystemExit(f'failed: {label}')


def main():
    """Run the checks, and leave the process environment as it was: the suite runs this in-process."""
    saved = dict(os.environ)
    try:
        run_checks()
    finally:
        os.environ.clear()
        os.environ.update(saved)


def run_checks():
    global PROJECT
    with tempfile.TemporaryDirectory(prefix='mrcall_memory_opencode_') as tmp:
        root = Path(tmp)
        env = _db_env(root)
        for key, value in env.items():
            os.environ[key] = value
        PROJECT = str(root / 'project')
        Path(PROJECT).mkdir(parents=True)
        (Path(PROJECT) / 'sub').mkdir()
        subprocess.run(['git', 'init', '-q', PROJECT], check=True)
        subprocess.run(['git', '-C', PROJECT, '-c', 'user.email=x@y', '-c', 'user.name=x',
                        'commit', '-q', '--allow-empty', '-m', 'fixture'], check=True)
        build_command_template(env)
        db_path = build_fixture(env)

        files = list(oc.discover_session_files(env))
        ids = {f.session_id for f in files}
        check('discovers the root sessions and the legacy-only one, not the child',
              ids == {'ses_A', 'ses_B', 'ses_C', 'ses_D', 'ses_E'})

        entry_a = next(f for f in oc.discover_session_files(env) if f.session_id == 'ses_A')
        result = oc.read_session(entry_a, None, env)
        texts = [m.text for m in result.messages]
        check('session A yields exactly its own 3 user messages, not the legacy mirror too',
              texts.count('FIXTURE-TYPED-ONE please help') == 1 and len(result.messages) == 3)
        marks = {m.text: m.client_marked_origin for m in result.messages}
        check('plain typed message carries no client mark', marks['FIXTURE-TYPED-ONE please help'] is None)
        check('command-expansion message is marked injected',
              marks['EXPANDED-FIXTURE for WIDGET, go.'] == 'injected')
        check('post-compaction message is ordinary (not itself marked)',
              marks['FIXTURE-TYPED-TWO after compaction'] is None)
        check('one compaction recorded', len(result.compactions) == 1 and result.compactions[0].trigger == 'auto')
        check('compaction size is the preceding assistant message\'s own token fields, not absent',
              result.compactions[0].pre_tokens == 135 and result.compactions[0].model == 'fixture/fixture-model')
        check('three turns recorded (closed at each later user message)', len(result.turns) == 3)
        cwd, model, front_end = oc.session_meta(result.cursor)
        check('front_end is tui for a viewed session', front_end == 'tui')
        check('model label combines provider and id', model == 'fixture/fixture-model')

        entry_b = next(f for f in oc.discover_session_files(env) if f.session_id == 'ses_B')
        result_b = oc.read_session(entry_b, None, env)
        _cwd, _model, front_end_b = oc.session_meta(result_b.cursor)
        check('front_end is None for a never-viewed session', front_end_b is None)
        check('a run-shaped quoted prompt carries no client mark (plugin/DB cannot tell it apart; stated limit)',
              result_b.messages[0].client_marked_origin is None)

        entry_d = next(f for f in oc.discover_session_files(env) if f.session_id == 'ses_D')
        result_d = oc.read_session(entry_d, None, env)
        check('a project command still expanded in a session started in a subdirectory is recognised',
              result_d.messages[0].client_marked_origin == 'injected')

        # Incremental re-read: nothing new should be returned on a second call with the advanced cursor.
        again = oc.read_session(entry_a, result.cursor, env)
        check('incremental re-read with the advanced cursor returns no repeated messages',
              len(again.messages) == 0 and len(again.compactions) == 0)
        check('incremental re-read still returns all turns (idempotent upsert on the store side)',
              len(again.turns) == len(result.turns))

        entry_c = next(f for f in oc.discover_session_files(env) if f.session_id == 'ses_C')
        result_c = oc.read_session(entry_c, None, env)
        check('legacy-only session yields its one user message', [m.text for m in result_c.messages] == ['FIXTURE-LEGACY-PROMPT'])
        check('legacy-only session final answer assembled from its text part', result_c.turns[0].final_answer == 'FIXTURE-LEGACY-ANSWER')
        _cwd_c, _model_c, front_end_c = oc.session_meta(result_c.cursor)
        check('front_end is tui for a legacy (v1) session, never conflated with "never viewed"',
              front_end_c == 'tui')

        entry_e = next(f for f in oc.discover_session_files(env) if f.session_id == 'ses_E')
        result_e = oc.read_session(entry_e, None, env)
        _cwd_e, _model_e, front_end_e = oc.session_meta(result_e.cursor)
        check('front_end is tui for a session_v2 row from release 1.x, time_viewed NULL regardless',
              front_end_e == 'tui')

        activity = oc.turn_activity(str(db_path), 'ses_A', env)
        turn_with_edit = next(v for v in activity.values() if v['files'] or v['commands'])
        check('edit tool call recorded as a file change', '/fixture/project/a.py' in turn_with_edit['files'])
        check("subagent's own bash command folded into the spawning turn",
              'echo fixture-child' in turn_with_edit['commands'])

        activity_c = oc.turn_activity(str(db_path), 'ses_C', env)
        check('legacy patch part recorded as a file change',
              any('/fixture/project/legacy.py' in v['files'] for v in activity_c.values()))

        history_dir = Path(env['XDG_STATE_HOME']) / 'opencode'
        history_dir.mkdir(parents=True, exist_ok=True)
        (history_dir / 'prompt-history.jsonl').write_text(
            json.dumps({'text': 'FIXTURE-TYPED-ONE please help', 'mode': 'build'}) + '\n'
            + json.dumps({'input': '/fixturecmd WIDGET', 'mode': 'build', 'parts': []}) + '\n')
        entries = list(oc.read_prompt_history(env))
        check('prompt history yields both v2-shape and v1-shape entries', len(entries) == 2)
        check('prompt history entries carry no session or time for OpenCode',
              all(e.session_id is None and e.at is None for e in entries))

        missing_env = dict(env, XDG_DATA_HOME=str(root / 'nothing-here'))
        check('discover_session_files is silent when there is no database at all',
              list(oc.discover_session_files(missing_env)) == [])
        empty_history_env = dict(env, XDG_STATE_HOME=str(root / 'nothing-here'))
        check('read_prompt_history is silent when there is no history file at all',
              list(oc.read_prompt_history(empty_history_env)) == [])

        # Task item 7 (review B2): an upstream format drift that renames or drops `session_v2`
        # entirely must become one finding, never an uncaught `sqlite3.OperationalError` that
        # would abort the whole shared per-client import loop in `importer.import_project`, not
        # only OpenCode's own share of it.
        drift_base = Path(env['XDG_DATA_HOME']) / 'opencode-drift'
        drift_dir = drift_base / 'opencode'
        drift_dir.mkdir(parents=True)
        drift_db = drift_dir / 'opencode.db'
        drift_conn = sqlite3.connect(str(drift_db))
        drift_conn.execute('CREATE TABLE session_v2_renamed(id TEXT PRIMARY KEY, directory TEXT, '
                           'parent_id TEXT, time_created INTEGER)')
        drift_conn.commit()
        drift_conn.close()
        drift_env = dict(env, XDG_DATA_HOME=str(drift_base))
        drift_entries = list(oc.discover_session_files(drift_env))
        check('a renamed session_v2 table yields exactly one finding entry, never an exception',
              len(drift_entries) == 1 and drift_entries[0].unreadable is not None)

    print('All OpenCode memory reader checks passed.')


def test_opencode_reader_checks():
    """The checks above as one test of the suite; a failed check raises."""
    main()


def test_opencode_delivery_state_machine():
    """The plugin's delivery logic has its own checks in JavaScript; run them where node exists."""
    import shutil
    import unittest
    node = shutil.which('node')
    if node is None:
        raise unittest.SkipTest('node is not installed')
    script = Path(__file__).resolve().with_name('test_memory_opencode_delivery.mjs')
    subprocess.run([node, str(script)], check=True, timeout=120, stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    main()
