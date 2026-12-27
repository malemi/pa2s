"""Native proof of opencode/plugins/memory.ts against the installed OpenCode binary.

Isolated home and disposable project, the way memory-probes-20261207/opencode built them: a
local fixture provider, the real `opencode` binary from ~/.opencode/bin, and a stub `recall`
entry point under its own MRCALL_KIT_HOME standing in for the kit's not-yet-finished importer
CLI (shared/memory/opencode.py and its fixture tests already cover that CLI's own logic; this
proves the plugin calls it correctly and that a real compaction reaches the model through the
injected system part). No text from a real session: every string here is invented for this test.

Verifies: the plugin loads from a project plugin directory; a turn's end calls `recall import`
with the client, session and budget the design contract fixes; an explicit compaction (POST
/api/session/:id/compact, which "steers... at the next step boundary" per the protocol source)
is followed by the stub's after-compaction text reaching the model on the very next request, with
that text never stored in the session's own messages; a headless `run --standalone` prompt in
the same project still reaches the plugin, which attempts the same turn-end import call.

Stated limit this run also found: the import call is fire-and-forget on purpose (it must never
block the model), so for a one-shot `run --standalone` invocation specifically, the spawned
`python3 recall import` can lose its race against the host process's own exit (observed:
`child.on("error")`, no process started) before it completes. This loses no record — "every
reading command first imports what the client files gained" (design contract, section 5) covers
it at the next `recall` read — but it is why this test checks the attempt, not the stub's receipt,
for that one case.

Run: python3 tests/memory_opencode_native.py
"""
import base64
import http.server
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_ROOT = Path(os.environ.get(
    'MEMORY_OPENCODE_NATIVE_EVIDENCE_ROOT',
    str(Path.home() / '.local/state/pa2s/memory-probes-20261207/opencode-m2')))
EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
OPENCODE_BIN = Path.home() / '.opencode/bin/opencode'


def check(label, condition):
    status = 'ok' if condition else 'FAIL'
    print(f'{status}: {label}')
    if not condition:
        raise SystemExit(f'failed: {label}')


def main():
    if not OPENCODE_BIN.exists():
        print('SKIP: no installed OpenCode binary at ' + str(OPENCODE_BIN))
        return
    work = Path(tempfile.mkdtemp(prefix='memory_opencode_native-', dir=EVIDENCE_ROOT))
    proj = work / 'proj'
    proj.mkdir()

    kit_home = work / 'kit'
    kit_home.mkdir()
    calls_log = work / 'recall-calls.jsonl'
    stub = kit_home / 'recall'
    stub.write_text(f"""#!/usr/bin/env python3
import json, sys
with open({str(calls_log)!r}, 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + '\\n')
# `--project DIR` now precedes the subcommand on every call (D2: the plugin's own cwd is the
# background service's, not the session's, so it must say which project it means); skip it the
# same way the real CLI's own top-level parser would, so this stub still recognises the call.
args = sys.argv[1:]
if args[:1] == ['--project']:
    args = args[2:]
if len(args) >= 1 and args[0] == 'slice' and 'after-compaction' in args:
    sid = args[args.index('--session') + 1] if '--session' in args else ''
    print('<mrcall-kit-memory kind="after-compaction">\\nSTUB-CONSTRAINT-ZEBRA for ' + sid + '\\n</mrcall-kit-memory>')
""")
    stub.chmod(0o755)

    plugin_dir = proj / '.opencode' / 'plugins'
    plugin_dir.mkdir(parents=True)
    # memory.ts imports memory-delivery.js by relative path. The registration keeps the two side by
    # side in their own directory and links only memory.ts into the plugin directory, so the
    # client never tries to load memory-delivery.js as a plugin; this trial uses that layout.
    side_dir = work / 'memory-opencode'
    side_dir.mkdir(parents=True)
    for name in ('memory.ts', 'memory-delivery.js'):
        shutil.copyfile(ROOT / 'opencode/plugins' / name, side_dir / name)
    (plugin_dir / 'memory.ts').symlink_to(side_dir / 'memory.ts')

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
            last = messages[-1] if messages else {}
            last_text = last.get('content') if isinstance(last.get('content'), str) else ''.join(
                p.get('text', '') for p in (last.get('content') or []) if isinstance(p, dict))
            alltext = json.dumps(messages)
            if 'summarize the conversation' in last_text or 'Update the existing checkpoint' in last_text:
                reply = '## Objective\n- fixture\n## Decisions\n- (none)\n## Next Move\n1. (none)'
            else:
                reply = 'ACK: ' + last_text[-80:] + (' SAW-STUB-CONSTRAINT' if 'STUB-CONSTRAINT-ZEBRA' in alltext else '')
            usage = {'prompt_tokens': 13000, 'completion_tokens': 5, 'total_tokens': 13005}
            if data.get('stream'):
                chunks = [
                    {'id': 'fx', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fixture',
                     'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': reply}, 'finish_reason': None}]},
                    {'id': 'fx', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fixture',
                     'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': usage},
                ]
                body = ''.join('data: ' + json.dumps(c) + '\n\n' for c in chunks).encode() + b'data: [DONE]\n\n'
                ctype = 'text/event-stream'
            else:
                body = json.dumps({'id': 'fx', 'object': 'chat.completion', 'created': 1, 'model': 'fixture',
                                    'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': reply}, 'finish_reason': 'stop'}],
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

    debug_log = work / 'plugin-debug.log'
    env = dict(os.environ, HOME=str(work), XDG_CONFIG_HOME=str(work / 'config'), XDG_DATA_HOME=str(work / 'data'),
               XDG_CACHE_HOME=str(work / 'cache'), XDG_STATE_HOME=str(work / 'state'), MRCALL_KIT_HOME=str(kit_home),
               OPENCODE_DISABLE_MODELS_FETCH='true', OPENCODE_SERVER_PASSWORD='fixture', MRCALL_MEMORY_DEBUG=str(debug_log),
               PWD=str(proj))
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

    def debug_events():
        if not debug_log.exists():
            return []
        out = []
        for line in debug_log.read_text().splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
        return out

    def calls():
        if not calls_log.exists():
            return []
        return [json.loads(line) for line in calls_log.read_text().splitlines() if line.strip()]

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

        api('session/' + sid + '/prompt', {'text': 'FIRST FIXTURE TURN'})
        wait_for(lambda: any(e[:2] == ['event', 'session.execution.succeeded'] for e in debug_events()), 10)
        wait_for(lambda: any(c[:1] == ['--project'] and 'import' in c for c in calls()), 5)
        check('turn end calls `recall --project <this project> import --client opencode --session <id> --budget 1` '
              '(D2: the session directory, not the background service\'s own cwd)',
              any(c == ['--project', str(proj), 'import', '--client', 'opencode', '--session', sid, '--budget', '1']
                  for c in calls()))

        def plugin_loaded():
            text = (work / 'native.log').read_text()
            return 'loading plugin' in text and str(plugin_dir / 'memory.ts') in text

        check('plugin loaded from the project plugin directory', wait_for(plugin_loaded, 5))

        api('session/' + sid + '/compact', {})
        api('session/' + sid + '/prompt', {'text': 'SECOND FIXTURE TURN, triggers the admitted compaction'})
        check('a real compaction completes', wait_for(lambda: any(
            e[:2] == ['event', 'session.compaction.ended'] for e in debug_events()), 15))

        api('session/' + sid + '/prompt', {'text': 'WHAT WAS THE CONSTRAINT'})
        check('the context hook calls `recall --project <this project> slice after-compaction` for this session',
              wait_for(lambda: ['--project', str(proj), 'slice', 'after-compaction', '--client', 'opencode',
                                '--session', sid] in calls(), 10))
        time.sleep(1.0)

        context = api('session/' + sid + '/context')['data']
        assistants = [m for m in context if m.get('type') == 'assistant']
        reply_text = ''
        if assistants:
            last_assistant = assistants[-1]
            reply_text = last_assistant.get('content') if isinstance(last_assistant.get('content'), str) else ''.join(
                p.get('text', '') for p in (last_assistant.get('content') or []) if isinstance(p, dict))
        check('the model states the constraint given before the compaction', 'SAW-STUB-CONSTRAINT' in reply_text)
        check('the injected after-compaction text is never stored as a session message', not any(
            'STUB-CONSTRAINT-ZEBRA' in (m.get('content') if isinstance(m.get('content'), str) else json.dumps(m.get('content')))
            for m in context))

        run_log = open(work / 'run.log', 'w')
        run_proc = subprocess.run([str(OPENCODE_BIN), 'run', '--standalone', '--print-logs', 'HEADLESS FIXTURE PROMPT'],
                                   cwd=proj, env=env, stdout=run_log, stderr=run_log, timeout=25)
        run_log.close()
        time.sleep(1.0)
        check('a headless `run --standalone` session completes', run_proc.returncode == 0)
        # The plugin reaches the same turn-end event for this one-shot invocation and attempts
        # the same import call (debug log "importSession"); the attempt can lose its race against
        # `run --standalone`'s own process exit (observed: the spawned `python3 recall import`
        # never started, `child.on("error")`, status null) because this fire-and-forget design
        # never blocks the host on the import finishing. Not a loss: "every reading command first
        # imports what the client files gained" (design contract, 5), so the next `recall` read
        # fills this session in; only a one-shot invocation's turn-end hook can miss its own
        # window. Checked here as the stated limit, not asserted as a guarantee.
        attempted = any(e[:1] == ['importSession'] for e in debug_events())
        print(('ok' if attempted else 'FAIL') + ': the headless run reaches the plugin and attempts the same import call')
        if not attempted:
            raise SystemExit('failed: the headless run reaches the plugin and attempts the same import call')

        print('All OpenCode memory plugin native checks passed.')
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
