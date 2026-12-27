"""Native load trial for every mrcall-ai-kit OpenCode plugin that install.sh drops directly into
a client's plugin directory (memory.ts + its memory-delivery.js dependency, scope-guard.ts,
verification-warnings.ts): isolated home, disposable project, local fixture provider that records
every request. No model spend.

Closes the harness-backlog entry "two of the kit's OpenCode plugins do not load in OpenCode 2":
before 2026-12-09 only the memory plugin had a native load trial
(tests/memory_opencode_native.py); scope-guard.ts and verification-warnings.ts were ported to the
default-definition shape 2.0.32 requires
(docs/known-issues-and-solutions.md#opencode-2-refuses-a-plugin-that-has-no-default-definition)
without one.

Verifies: the three files load from the project plugin directory with no `failed to load plugin`
log line for any of them; and the ported scope guard actually denies a real `write` tool call
aimed at a scoped `.md` file reached through the engine's own `tool.execute.before` point
(native probe 2026-12-09 established that point exists and that throwing from it blocks the
mutation — see docs/scope-guard.md), while an unscoped file still lands on disk.

Run: python3 tests/opencode_plugins_native.py
"""
import base64
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_ROOT = Path(os.environ.get(
    'OPENCODE_PLUGINS_NATIVE_EVIDENCE_ROOT',
    str(Path.home() / '.local/state/pa2s/opencode-plugins-native-20261209')))
EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
OPENCODE_BIN = Path.home() / '.opencode/bin/opencode'
# memory.ts imports memory-delivery.js by relative path; install.sh keeps the two side by side in
# their own directory and only symlinks memory.ts into the live plugin directory
# (shared/memory/register.py, mutate_opencode) so memory-delivery.js is never itself a loose file
# the engine's plugin-directory scan would try to load as a plugin in its own right. This trial
# follows the same layout, not a flat copy of every file.
STANDALONE_PLUGINS = ['memory.ts', 'scope-guard.ts', 'verification-warnings.ts']


def check(label, condition):
    status = 'ok' if condition else 'FAIL'
    print(f'{status}: {label}')
    if not condition:
        raise SystemExit(f'failed: {label}')


def main():
    if not OPENCODE_BIN.exists():
        print('SKIP: no installed OpenCode binary at ' + str(OPENCODE_BIN))
        return
    work = Path(tempfile.mkdtemp(prefix='opencode_plugins_native-', dir=EVIDENCE_ROOT))
    proj = work / 'proj'
    proj.mkdir()

    plugin_dir = proj / '.opencode' / 'plugins'
    plugin_dir.mkdir(parents=True)
    memory_side_dir = work / 'kit' / 'memory-opencode'
    memory_side_dir.mkdir(parents=True)
    shutil.copyfile(ROOT / 'opencode/plugins/memory.ts', memory_side_dir / 'memory.ts')
    shutil.copyfile(ROOT / 'opencode/plugins/memory-delivery.js', memory_side_dir / 'memory-delivery.js')
    (plugin_dir / 'memory.ts').symlink_to(memory_side_dir / 'memory.ts')
    for name in ['scope-guard.ts', 'verification-warnings.ts']:
        shutil.copyfile(ROOT / 'opencode/plugins' / name, plugin_dir / name)

    scoped_md = proj / 'SCOPED.md'
    scoped_md.write_text(
        '<!-- doc-scope:start -->\nScope: a disposable fixture document for this native trial.\n'
        '<!-- doc-scope:end -->\nbody\n')
    unscoped_txt = proj / 'UNSCOPED.txt'

    kit_home = work / 'kit'
    kit_home.mkdir(exist_ok=True)
    (kit_home / 'recall').write_text('#!/usr/bin/env python3\nprint("")\n')
    (kit_home / 'recall').chmod(0o755)

    debug_log = work / 'plugin-debug.log'
    requests_log = work / 'requests.jsonl'

    class Provider(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[]}')

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            with open(requests_log, 'a') as f:
                f.write(json.dumps(data) + '\n')
            messages = data.get('messages', [])
            has_tool_result = any(m.get('role') == 'tool' for m in messages)
            if not has_tool_result:
                tool_calls = [
                    {"index": 0, "id": "call_scoped", "type": "function",
                     "function": {"name": "write", "arguments": json.dumps(
                         {"path": "SCOPED.md", "content": "<!-- doc-scope:start -->\nScope: changed.\n<!-- doc-scope:end -->\nbody\n"})}},
                    {"index": 1, "id": "call_unscoped", "type": "function",
                     "function": {"name": "write", "arguments": json.dumps({"path": "UNSCOPED.txt", "content": "hello\n"})}},
                ]
                finish, delta = "tool_calls", {"role": "assistant", "tool_calls": tool_calls}
            else:
                finish, delta = "stop", {"role": "assistant", "content": "ACK"}
            usage = {'prompt_tokens': 13000, 'completion_tokens': 5, 'total_tokens': 13005}
            if data.get('stream'):
                chunks = [
                    {'id': 'fx', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fixture',
                     'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]},
                    {'id': 'fx', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fixture',
                     'choices': [{'index': 0, 'delta': {}, 'finish_reason': finish}], 'usage': usage},
                ]
                body = ''.join('data: ' + json.dumps(c) + '\n\n' for c in chunks).encode() + b'data: [DONE]\n\n'
                ctype = 'text/event-stream'
            else:
                message = {'role': 'assistant', **{k: v for k, v in delta.items() if k != 'role'}}
                body = json.dumps({'id': 'fx', 'object': 'chat.completion', 'created': 1, 'model': 'fixture',
                                    'choices': [{'index': 0, 'message': message, 'finish_reason': finish}],
                                    'usage': usage}).encode()
                ctype = 'application/json'
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    provider = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    threading.Thread(target=provider.serve_forever, daemon=True).start()

    config = work / 'config' / 'opencode'
    config.mkdir(parents=True)
    (config / 'opencode.json').write_text(json.dumps({
        '$schema': 'https://opencode.ai/config.json', 'model': 'fixture/fixture', 'small_model': 'fixture/fixture',
        'permission': {'*': 'allow'},
        'provider': {'fixture': {'npm': '@ai-sdk/openai-compatible',
                                  'options': {'baseURL': f'http://127.0.0.1:{provider.server_port}/v1', 'apiKey': 'fixture'},
                                  'models': {'fixture': {'name': 'fixture', 'limit': {'context': 40000, 'output': 1000}}}}},
    }))

    env = dict(os.environ, HOME=str(work), XDG_CONFIG_HOME=str(work / 'config'), XDG_DATA_HOME=str(work / 'data'),
               XDG_CACHE_HOME=str(work / 'cache'), XDG_STATE_HOME=str(work / 'state'), MRCALL_KIT_HOME=str(kit_home),
               OPENCODE_DISABLE_MODELS_FETCH='true', OPENCODE_SERVER_PASSWORD='fixture', MRCALL_MEMORY_DEBUG=str(debug_log),
               MRCALL_SCOPE_GUARD_CORE=str(ROOT / 'shared/scripts/scope_guard.py'),
               SCOPE_GUARD_STATE=str(work / 'scope-guard-state'), PWD=str(proj))
    for key in list(env):
        if key.endswith('_API_KEY') or key.endswith('_TOKEN'):
            env.pop(key)

    sock = socket.socket(); sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]; sock.close()
    log = open(work / 'native.log', 'w')
    proc = subprocess.Popen([str(OPENCODE_BIN), 'serve', '--hostname', '127.0.0.1', '--port', str(port), '--print-logs'],
                             cwd=proj, env=env, stdout=log, stderr=log)

    def api(path, data=None):
        req = urllib.request.Request(f'http://127.0.0.1:{port}/api/' + path,
                                      data=None if data is None else json.dumps(data).encode(),
                                      headers={'Content-Type': 'application/json',
                                               'Authorization': 'Basic ' + base64.b64encode(b'opencode:fixture').decode()})
        return json.load(urllib.request.urlopen(req, timeout=20))

    def native_log_text():
        return (work / 'native.log').read_text()

    def wait_for(predicate, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.2)
        return False

    try:
        for _ in range(50):
            try:
                session = api('session', {'location': {'directory': str(proj)}})
                break
            except Exception:
                if proc.poll() is not None:
                    raise RuntimeError('native server exited: ' + str(log.name))
                time.sleep(0.1)
        else:
            raise RuntimeError('native server did not become ready')
        sid = session['data']['id']

        # Plugin activation is tied to the session's first real turn, not to session creation:
        # the engine does not bind and load a project's plugins merely because a session object
        # now exists for it (observed while building this trial — a prompt must be sent before
        # any "loading plugin" line appears, confirmed by bisecting against the already-working
        # tests/memory_opencode_native.py, which sends its first prompt before checking that its
        # own plugin loaded).
        api('session/' + sid + '/prompt', {'text': 'write both files'})

        def all_plugins_attempted():
            text = native_log_text()
            return all(str(plugin_dir / name) in text for name in STANDALONE_PLUGINS)

        check('every standalone plugin file is at least attempted by the engine',
              wait_for(all_plugins_attempted, 20))
        check('no plugin among them fails to load (`failed to load plugin`)',
              'failed to load plugin' not in native_log_text())

        wait_for(lambda: unscoped_txt.exists(), 15)
        time.sleep(1.0)

        check('the scoped document is unchanged (the first attempt was denied)',
              scoped_md.read_text().startswith('<!-- doc-scope:start -->\nScope: a disposable fixture document'))
        check('the unscoped write still landed on disk', unscoped_txt.exists() and unscoped_txt.read_text() == 'hello\n')

        print('All OpenCode plugin native load checks passed.')
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        provider.shutdown()
        log.close()
        print('Evidence: ' + str(work))


if __name__ == '__main__':
    main()
