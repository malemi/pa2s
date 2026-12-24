#!/usr/bin/env python3
"""The lead reminder in the real Claude Code client, with a scripted model on loopback.

An isolated home gets the kit from its installer and the reminder from its switch. The scripted model
answers a prompt such as `DO calls 25` with exactly those tool calls, so a run is free and stays local.
"""
import argparse
import fcntl
import gzip
import http.server
import json
import os
from pathlib import Path
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
KEY = 'sk-ant-loopback-' + 'x' * 40
REMINDER = 'Reminder from the PA²S kit'
BROKEN = {'missing': None, 'exiting with status 2': 'raise SystemExit(2)\n', 'hanging': 'import time\ntime.sleep(60)\n'}


def steps(verb, number):
    """The tool calls that a prompt names, one for each reply of the model."""
    if verb == 'worker':  # which works in the background while the session makes 25 calls of its own
        return [('Agent', {'description': 'work', 'subagent_type': 'general-purpose',
                           'prompt': f'WORKER: DO calls {number}'})] + steps('calls', 25)
    command = {'calls': 'echo step', 'output': "head -c 25000 /dev/zero | tr '\\0' x"}[verb]
    return [('Bash', {'command': command, 'description': 'step'})] * number


def texts(message):
    content = message['content']
    return [content] if isinstance(content, str) else [b['text'] for b in content if b.get('type') == 'text']


class Request:
    def __init__(self, body):
        self.messages = body['messages']
        # The client passes a hook's text on in a message of role `system`, so look at every role.
        spoken = ' '.join(text for message in self.messages for text in texts(message))
        self.worker = 'WORKER:' in spoken
        self.reminders = spoken.count(REMINDER)
        self.todo, self.done = None, 0
        for message in self.messages:
            if message['role'] == 'assistant':
                self.done += 1
                continue
            for verb, number in re.findall(r'DO (\w+) (\d+)', ' '.join(texts(message))):
                self.todo, self.done = steps(verb, int(number)), 0
        if not body.get('tools'):
            self.todo = None  # the client's own side requests, such as a title

    def reply(self):
        if self.todo is None:
            return {'type': 'text', 'text': 'ok'}
        if self.done >= len(self.todo):
            return {'type': 'text', 'text': 'DONE'}
        name, arguments = self.todo[self.done]
        return {'type': 'tool_use', 'id': f'toolu_{time.time_ns()}', 'name': name, 'input': arguments}


class Model(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.requests, self.finished = [], 0
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length', '0')))
        body = json.loads(gzip.decompress(raw) if self.headers.get('Content-Encoding') == 'gzip' else raw)
        if 'count_tokens' in self.path:
            return self.answer('application/json', '{"input_tokens": 1000}')
        request = Request(body)
        block = request.reply()
        self.server.requests.append(request)
        stop = 'tool_use' if block['type'] == 'tool_use' else 'end_turn'
        message = {'id': f'msg_{time.time_ns()}', 'type': 'message', 'role': 'assistant', 'model': body['model'],
                   'content': [], 'stop_reason': None, 'stop_sequence': None,
                   'usage': {'input_tokens': 1000, 'output_tokens': 1}}
        if body.get('stream'):
            if stop == 'tool_use':
                empty, delta = {**block, 'input': {}}, {'type': 'input_json_delta', 'partial_json': json.dumps(block['input'])}
            else:
                empty, delta = {'type': 'text', 'text': ''}, {'type': 'text_delta', 'text': block['text']}
            events = [{'type': 'message_start', 'message': message},
                      {'type': 'content_block_start', 'index': 0, 'content_block': empty},
                      {'type': 'content_block_delta', 'index': 0, 'delta': delta},
                      {'type': 'content_block_stop', 'index': 0},
                      {'type': 'message_delta', 'delta': {'stop_reason': stop, 'stop_sequence': None},
                       'usage': {'output_tokens': 10}},
                      {'type': 'message_stop'}]
            self.answer('text/event-stream', ''.join(f'event: {e["type"]}\ndata: {json.dumps(e)}\n\n' for e in events))
        else:
            self.answer('application/json', json.dumps({**message, 'content': [block], 'stop_reason': stop}))
        if block.get('text') == 'DONE' and not request.worker:
            self.server.finished += 1

    def answer(self, kind, text):
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(text.encode())))
        self.end_headers()
        self.wfile.write(text.encode())


class Session:
    """An interactive client on a terminal of its own."""

    def __init__(self, argv, env, workspace, model):
        self.model, self.screen = model, b''
        self.pid, self.terminal = pty.fork()
        if self.pid == 0:
            os.chdir(workspace)
            os.execvpe(argv[0], argv, env)
        fcntl.ioctl(self.terminal, termios.TIOCSWINSZ, struct.pack('HHHH', 50, 160, 0, 0))
        threading.Thread(target=self.read, daemon=True).start()
        self.wait(lambda: '❯'.encode() in self.screen, 60)
        time.sleep(1)
        if b'auto' in self.screen and b'default' in self.screen and b'permission' in self.screen:
            os.write(self.terminal, b'\x1b')  # an offer that some versions make once in a new home
            time.sleep(1)

    def read(self):
        while True:
            try:
                self.screen += os.read(self.terminal, 65536)
            except OSError:
                return

    def wait(self, condition, seconds):
        limit = time.time() + seconds
        while not condition():
            if time.time() > limit:
                raise SystemExit('FAILED: no progress; end of the screen:\n' + self.screen[-3000:].decode(errors='replace'))
            time.sleep(.05)

    def turn(self, prompt, ends=1):
        """Send one operator message; return the reminders in the session so far and the turn's seconds.

        A worker's report wakes the session, which then ends once more.
        """
        finished, start = self.model.finished, time.time()
        os.write(self.terminal, prompt.encode())
        time.sleep(.6)
        os.write(self.terminal, b'\r')
        self.wait(lambda: self.model.finished >= finished + ends, 120)
        seconds = time.time() - start
        time.sleep(1)
        return [r for r in self.model.requests if r.todo and not r.worker][-1].reminders, seconds

    def __enter__(self):
        return self

    def __exit__(self, *error):
        os.kill(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)


def prepare(temp, model):
    """An isolated home, configured so that the client starts without a dialog, with the reminder switched on."""
    home, workspace = temp / 'home', temp / 'workspace'
    config = home / '.claude'
    config.mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', str(workspace)], check=True)
    (config / 'settings.json').write_text(json.dumps({
        'permissions': {'defaultMode': 'bypassPermissions'}, 'skipDangerousModePermissionPrompt': True}))
    (config / '.claude.json').write_text(json.dumps({
        'hasCompletedOnboarding': True, 'theme': 'dark', 'bypassPermissionsModeAccepted': True,
        'customApiKeyResponses': {'approved': [KEY[-20:]], 'rejected': []},
        'projects': {str(workspace): {'hasTrustDialogAccepted': True, 'hasCompletedProjectOnboarding': True}}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE', 'ANTHROPIC', 'MRCALL'))}
    env.update(HOME=str(home), CLAUDE_CONFIG_DIR=str(config), TERM='xterm-256color', DISABLE_AUTOUPDATER='1',
               CLAUDE_CODE_TMPDIR=str(temp), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', ANTHROPIC_API_KEY=KEY,
               ANTHROPIC_BASE_URL=f'http://127.0.0.1:{model.server_port}')
    kit = home / '.config/mrcall-ai-kit/verification-warnings'
    for argv in (['bash', ROOT / 'install.sh', '--environment', 'claude', '--features', 'verification-warnings',
                  '--mode', 'copy', '--on-exist', 'overwrite', '--yes'],
                 [sys.executable, kit / 'register.py', 'claude', 'on', '--notice', 'lead-reminder']):
        subprocess.run([str(a) for a in argv], env=env, check=True, stdout=subprocess.DEVNULL)
    return env, workspace, kit / 'claude/lead-reminder.py'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', default=shutil.which('claude'), help='the Claude Code program to run')
    client = parser.parse_args().client
    failed = []

    def check(name, holds):
        print(('ok      ' if holds else 'FAILED  ') + name, flush=True)
        if not holds:
            failed.append(name)

    print(subprocess.run([client, '--version'], capture_output=True, text=True, check=True).stdout.strip())
    with tempfile.TemporaryDirectory(prefix='lead-reminder-', ignore_cleanup_errors=True) as temp:
        model = Model()
        env, workspace, script = prepare(Path(temp), model)
        with Session([client], env, workspace, model) as session:
            reminders, _ = session.turn('DO calls 25')
            first = next((r.done for r in model.requests if r.reminders), None)
            check('25 calls bring one reminder, with the result of call 20', (reminders, first) == (1, 20))
            check('the next message starts again: 75,000 characters bring one', session.turn('DO output 3')[0] == 2)
            check('a session that starts a worker and makes 25 calls gets none', session.turn('DO worker 120')[0] == 2)
            before = len(model.requests)
            reminders, _ = session.turn('DO calls 3', ends=2)
            late = [r for r in model.requests[before:] if r.worker]
            check(f'{len(late)} calls of that worker after the next message bring none to it or to the session',
                  len(late) > 20 and reminders == 2 and not any(r.reminders for r in late))
            for name, content in BROKEN.items():
                script.unlink(missing_ok=True)
                if content:
                    script.write_text(content)
                reminders, seconds = session.turn('DO calls 25')
                check(f'with the hook {name}, a turn of 25 calls ends in {seconds:.0f} s', reminders == 2)
        script.unlink()
        shutil.copy(ROOT / 'claude/scripts/lead-reminder-hook.py', script)
        before = len(model.requests)
        run = subprocess.run([client, '-p', 'DO calls 25'], env=env, cwd=workspace, capture_output=True, text=True, timeout=120)
        headless = [r for r in model.requests[before:] if r.todo]
        check('a headless run makes 25 calls and gets none',
              run.stdout.strip() == 'DONE' and len(headless) == 26 and not any(r.reminders for r in headless))
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
