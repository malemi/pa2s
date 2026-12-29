import contextlib
import errno
import http.client
import io
import importlib.util
import json
import os
from pathlib import Path
import pty
import select
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import venv
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
DASH_DIR = ROOT / 'shared/dashboard'
BOARD_DIR = ROOT / 'shared/board'
SUP_DIR = ROOT / 'shared/supervision'

for p in (DASH_DIR,):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import data as dash_data  # noqa: E402
import server as dash_server  # noqa: E402
import ui as dash_ui  # noqa: E402

_board_spec = importlib.util.spec_from_file_location('dash_test_board_store', BOARD_DIR / 'store.py')
_board_mod = importlib.util.module_from_spec(_board_spec)
_board_spec.loader.exec_module(_board_mod)

SUP_SID = '11111111-1111-4111-8111-111111111111'
TGT_SID = '22222222-2222-4222-8222-222222222222'
NON_ROOT_SID = '33333333-3333-4333-8333-333333333333'

VALID_HANDOFF = (
    '## Hand-off\n'
    '- Goal: Ship verified M3 dashboard.\n'
    '- Constraints: Localhost only and strict mode=ro GETs.\n'
    '- Decided: Stdlib ThreadingHTTPServer with HttpOnly SameSite=Strict cookie.\n'
    '- Rejected: Storing tokens on disk or using innerHTML.\n'
    '- State: M3 regression fixes verified.\n'
    '- Next: Proceed to M4 installer and live trials.\n'
    '- Ask: none\n'
)
INVALID_HANDOFF = (
    '## Hand-off\n'
    '- Goal: ...\n'
    '- Constraints: TBD\n'
    '- Decided: -\n'
    '- Rejected: ...\n'
    '- State: \n'
    '- Next: ...\n'
    '- Ask: ...\n'
)


class FakeTransport:
    def __init__(self, runtime, sessions):
        self.runtime = runtime
        self.sessions = sessions
        self.timeout = 10

    def metadata(self, session_id):
        if session_id not in self.sessions:
            raise RuntimeError(f'{self.runtime}: missing {session_id}')
        return self.sessions[session_id]['meta']

    def observe(self, session_id, cursor=None, workers_since=None):
        return dict(self.sessions[session_id]['obs'])


def _raw_http(port, method, path, *, host=None, headers=None, body=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    hdrs = {}
    if headers:
        hdrs.update(headers)
    if body is not None and not isinstance(body, (bytes, bytearray)):
        body = body.encode('utf-8')
    conn.putrequest(method, path, skip_host=True)
    conn.putheader('Host', host if host is not None else f'127.0.0.1:{port}')
    if body is not None:
        hdrs.setdefault('Content-Length', str(len(body)))
    for k, v in hdrs.items():
        conn.putheader(k, v)
    conn.endheaders()
    if body is not None:
        conn.send(body)
    resp = conn.getresponse()
    raw = resp.read().decode('utf-8')
    resp_headers = resp.getheaders()
    status = resp.status
    conn.close()
    return status, resp_headers, raw


class DashboardSecurityAndServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.xdg_state = self.home / '.local/state'
        self._old_env = os.environ.copy()
        os.environ['HOME'] = str(self.home)
        os.environ['XDG_STATE_HOME'] = str(self.xdg_state)
        for key in ('PA2S_BOARD_HOME', 'PA2S_MEMORY_HOME', 'PA2S_DASHBOARD_HOME', 'PA2S_SUPERVISION_LEDGER',
                    'MRCALL_KIT_BOARD_HOME', 'MRCALL_KIT_MEMORY_HOME', 'MRCALL_KIT_DASHBOARD_HOME', 'MRCALL_SUPERVISION_LEDGER'):
            os.environ.pop(key, None)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self._old_env)

    def _start_threaded_server(self, *, board_home=None, supervision_state_dirs=None, transport_for=None):
        srv = dash_server.create_server(
            port=0,
            auth_token='test-secret-token-256bit-value',
            board_home=board_home,
            supervision_state_dirs=supervision_state_dirs,
            transport_for=transport_for,
            env=os.environ.copy(),
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def _run_ui(self, script):
        node_bin = shutil.which('node')
        self.assertIsNotNone(node_bin)
        driver = """
const assert = require('node:assert/strict');
const timers = new Map();
let timerId = 0;
global.setTimeout = (fn, delay) => {
  timers.set(++timerId, {fn, delay});
  return timerId;
};
global.clearTimeout = id => timers.delete(id);
const settle = () => new Promise(resolve => setImmediate(resolve));

function makeNode(tag) {
  return {
    tag, children: [], value: '', textContent: '', listeners: {},
    classList: {toggle(name, on) { this[name] = on; }, add(){}, remove(){}},
    get firstChild() { return this.children[0]; },
    appendChild(c) { this.children.push(c); },
    contains(c) { return this === c || this.children.some(child => child.contains(c)); },
    removeChild(c) {
      if (c.contains(document.activeElement)) document.activeElement = null;
      this.children.splice(this.children.indexOf(c), 1);
    },
    addEventListener(event, fn) { this.listeners[event] = fn; },
    focus() {
      document.activeElement = this;
      if (document.focusin) document.focusin({target: this});
    },
    setSelectionRange(start, end, direction) {
      this.selectionStart = start;
      this.selectionEnd = end;
      this.selectionDirection = direction;
    }
  };
}
const ids = {};
global.document = {
  addEventListener(event, fn) { this[event] = fn; },
  getElementById: id => ids[id] || (ids[id] = makeNode('div')),
  createElement: makeNode
};
function collectText(n) { return n.textContent + ' ' + n.children.map(collectText).join(' '); }
"""
        driver += 'const appJs = ' + json.dumps(dash_ui.APP_JS) + ';\n'
        driver += '(async () => {\n' + script + '\n})().catch(err => {console.error(err); process.exitCode = 1;});'
        result = subprocess.run([node_bin, '-'], input=driver, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def _render_overview(self, ov):
        return self._run_ui('const ov = ' + json.dumps(ov) + ';\n' + """
global.fetch = async url => ({ok: true, json: async () => url === '/api/session'
  ? {ok: true, authenticated: true, csrf_token: 't'} : {ok: true, result: ov}});
eval(appJs);
await settle();
console.log(JSON.stringify({recall: collectText(ids['recall-list']),
  supervision: collectText(ids['supervision-list']), errors: collectText(ids['project-errors-list'])}));
""")

    def test_ui_refresh_serializes_requests_and_preserves_open_replies(self):
        self._run_ui("""
const reads = [];
function response(data, status = 200) {
  return {ok: status === 200, status, json: async () => ({ok: status === 200, ...data})};
}
global.fetch = async url => {
  if (url === '/api/overview') return new Promise(resolve => reads.push(resolve));
  return response({authenticated: true, csrf_token: 't'});
};
function poll() {
  assert.equal(timers.size, 1);
  const [[id, timer]] = timers;
  assert.equal(timer.delay, 5000);
  timers.delete(id);
  timer.fn();
}
async function finish(note, status = 200, sections = {}) {
  assert.equal(reads.length, 1);
  assert.equal(timers.size, 0);
  reads.shift()(response({result: {
    client_coverage: {note}, recall: {projects: []},
    board: {exists: true, open_questions: questions.map(id => ({id, body: id}))},
    supervision: {roots: roots.map(state_dir => ({state_dir, open_parks: [
      {id: 'p', state_dir, task_id: 'task', status: 'parked'}
    ]}))},
    ...sections
  }}, status));
  await settle();
}
function inputs(n) {
  return n.tag === 'input' ? [n] : n.children.flatMap(inputs);
}
const board = () => inputs(ids['board-feed']);
const parks = () => inputs(ids['supervision-list']);
const questions = ['one'];
const roots = ['/a'];
eval(appJs);
await settle();
await finish('restored');
assert.equal(ids['coverage-note'].textContent, 'restored');
poll();
document.getElementById('board-project').value = '/repo';
document.getElementById('board-body').value = 'post';
document.getElementById('launch-mandate').value = 'mandate';
board()[0].value = 'answer';
parks()[0].value = 'resume';
board()[0].focus();
board()[0].setSelectionRange(1, 4, 'backward');
questions.unshift('two');
roots.unshift('/b');
await finish('updated');
assert.equal(ids['coverage-note'].textContent, 'updated');
assert.equal(ids['board-project'].value, '/repo');
assert.equal(ids['board-body'].value, 'post');
assert.equal(ids['launch-mandate'].value, 'mandate');
assert.deepEqual(board().map(n => n.value), ['', 'answer']);
assert.deepEqual(parks().map(n => n.value), ['', 'resume']);
assert.equal(document.activeElement, board()[1]);
assert.equal(board()[1].selectionStart, 1);
assert.equal(board()[1].selectionEnd, 4);
poll();
await finish('unavailable', 200, {board: {error: 'busy'}, supervision: {error: 'busy'}});
assert.match(collectText(ids['board-feed']), /Board unavailable/);
assert.match(collectText(ids['supervision-list']), /Supervision unavailable/);
poll();
await finish('recovered');
assert.equal(board()[1].value, 'answer');
assert.equal(document.activeElement, board()[1]);
assert.equal(board()[1].selectionDirection, 'backward');
assert.equal(parks()[1].value, 'resume');
parks()[1].focus();
const partial = {supervision: {roots: [{state_dir: '/a', error: 'busy'}, {state_dir: '/b'}]}};
parks()[0].value = 'closed';
poll();
await finish('one unavailable', 200, partial);
assert.match(collectText(ids['supervision-list']), /Root unavailable/);
poll();
await finish('still unavailable', 200, partial);
poll();
await finish('root recovered');
assert.deepEqual(parks().map(n => n.value), ['', 'resume']);
assert.equal(document.activeElement, parks()[1]);
poll();
await finish('root unavailable again', 200, partial);
ids['board-body'].focus();
poll();
await finish('editing elsewhere');
assert.equal(document.activeElement, ids['board-body']);
assert.equal(parks()[1].value, 'resume');
parks()[1].focus();
ids['refresh-btn'].listeners.click();
await finish('manual');
assert.equal(document.activeElement, parks()[1]);

poll();
ids['refresh-btn'].listeners.click();
ids['board-post-form'].listeners.submit({preventDefault(){}});
await settle();
assert.equal(ids['board-body'].value, '');
await finish('before post');
await finish('after post');
assert.equal(ids['coverage-note'].textContent, 'after post');
poll();
await finish('failed', 503);
poll();
await finish('expired', 401);
assert.equal(ids['login-panel'].classList.hidden, false);
assert.equal(timers.size, 0);

async function login() {
  document.getElementById('token-input').value = 'token';
  ids['login-form'].listeners.submit({preventDefault(){}});
  await settle();
}
await login();
await finish('new session');
assert.deepEqual(board().map(n => n.value), ['', '']);
poll();
await ids['logout-btn'].listeners.click();
assert.equal(ids['login-panel'].classList.hidden, false);
await login();
await finish('stale');
assert.notEqual(ids['coverage-note'].textContent, 'stale');
await finish('current');
assert.equal(ids['coverage-note'].textContent, 'current');
assert.equal(timers.size, 1);
await ids['logout-btn'].listeners.click();
assert.equal(timers.size, 0);
assert.equal(reads.length, 0);
console.log(true);
""")

    def test_ui_has_strict_dom_apis_and_no_inline_scripts(self):
        lower_js = dash_ui.APP_JS.lower()
        for forbidden in ('innerhtml', 'outerhtml', 'insertadjacenthtml', 'document.write', 'eval(', 'new function'):
            self.assertNotIn(forbidden, lower_js)
        self.assertEqual(dash_ui.INDEX_HTML.lower().count('<script'), 1)
        self.assertIn('<script src="/app.js" defer></script>', dash_ui.INDEX_HTML)
        self.assertNotIn('innerhtml', dash_ui.INDEX_HTML.lower())
        self.assertIn('preview-btn', dash_ui.INDEX_HTML)
        self.assertIn('active_claims', dash_ui.APP_JS)

    def test_get_routes_and_status_are_strictly_read_only_on_empty_state(self):
        srv = self._start_threaded_server()
        port = srv.actual_port
        self.assertEqual(srv.server_address[0], '127.0.0.1')
        self.assertFalse((self.xdg_state / 'pa2s').exists())

        st = dash_server.status_dashboard(env=os.environ)
        self.assertFalse(st['running'])
        self.assertFalse((self.xdg_state / 'pa2s').exists())

        headers = {'Authorization': f'Bearer {srv.state.auth_token}'}
        for path in ('/', '/app.js', '/api/session', '/api/overview', '/api/recall', '/api/board', '/api/supervision'):
            status, _, body = _raw_http(port, 'GET', path, headers=headers)
            self.assertEqual(status, 200, (path, body))
        self.assertFalse((self.xdg_state / 'pa2s').exists())

    def test_security_headers_host_origin_query_token_csrf_and_auth(self):
        srv = self._start_threaded_server()
        port = srv.actual_port
        token = srv.state.auth_token

        # 400 on ?token= / ?TOKEN= / ?access_token= / ?auth_token= even before auth
        for bad_path in ('/?token=abc', '/api/overview?TOKEN=' + token, '/api/session?access_token=1', '/api/board?auth_token=1'):
            st, hdrs, body = _raw_http(port, 'GET', bad_path)
            self.assertEqual(st, 400, body)
            hdict = {k.lower(): v for k, v in hdrs}
            self.assertIn("script-src 'self'", hdict['content-security-policy'])
            self.assertEqual(hdict['x-content-type-options'], 'nosniff')
            self.assertEqual(hdict['referrer-policy'], 'no-referrer')
            self.assertEqual(hdict['cache-control'], 'no-store')

        # 403 on non-loopback or mismatched Host header
        for bad_host in ('evil.example:8080', f'0.0.0.0:{port}', f'127.0.0.1:{port + 1}', '127.0.0.1'):
            st, _, _ = _raw_http(port, 'GET', '/api/session', host=bad_host)
            self.assertEqual(st, 403, bad_host)

        # localhost:<port> host allowed
        st, _, _ = _raw_http(port, 'GET', '/api/session', host=f'localhost:{port}')
        self.assertEqual(st, 200)

        # 401 on unauthenticated protected endpoints & wrong Bearer (even with malformed JSON POST body!)
        st, _, _ = _raw_http(port, 'GET', '/api/overview')
        self.assertEqual(st, 401)
        st, _, _ = _raw_http(port, 'POST', '/api/board/post', headers={'Content-Type': 'application/json'}, body='{not valid json')
        self.assertEqual(st, 401)
        st, _, _ = _raw_http(port, 'GET', '/api/overview', headers={'Authorization': 'Bearer wrong'})
        self.assertEqual(st, 401)

        # 403 on cross-site Origin or Sec-Fetch-Site on POST
        st, _, _ = _raw_http(
            port, 'POST', '/login',
            headers={'Content-Type': 'application/json', 'Origin': 'http://evil.com'},
            body=json.dumps({'token': token}),
        )
        self.assertEqual(st, 403)
        st, _, _ = _raw_http(
            port, 'POST', '/login',
            headers={'Content-Type': 'application/json', 'Sec-Fetch-Site': 'cross-site'},
            body=json.dumps({'token': token}),
        )
        self.assertEqual(st, 403)

        # 401 on bad token at /login
        st, _, _ = _raw_http(
            port, 'POST', '/login',
            headers={'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{port}', 'Sec-Fetch-Site': 'same-origin'},
            body=json.dumps({'token': 'wrong'}),
        )
        self.assertEqual(st, 401)

        # Valid login -> pa2s_dash HttpOnly; SameSite=Strict; Path=/ cookie + csrf_token
        st, hdrs, body = _raw_http(
            port, 'POST', '/login',
            headers={'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{port}', 'Sec-Fetch-Site': 'same-origin'},
            body=json.dumps({'token': token}),
        )
        self.assertEqual(st, 200, body)
        csrf = json.loads(body)['csrf_token']
        set_cookies = [v for k, v in hdrs if k.lower() == 'set-cookie']
        self.assertEqual(len(set_cookies), 1)
        self.assertTrue(set_cookies[0].startswith('pa2s_dash='))
        self.assertIn('HttpOnly', set_cookies[0])
        self.assertIn('SameSite=Strict', set_cookies[0])
        self.assertIn('Path=/', set_cookies[0])
        cookie_pair = set_cookies[0].split(';', 1)[0]

        # Authenticated GET with cookie
        st, _, body = _raw_http(port, 'GET', '/api/overview', headers={'Cookie': cookie_pair})
        self.assertEqual(st, 200, body)
        ov = json.loads(body)['result']
        self.assertIn('agy', ov['client_coverage']['supported_recall_readers'])
        self.assertEqual(ov['client_coverage']['missing_recall_readers'], ['muse'])
        self.assertIn('muse currently lacks a recall session reader', ov['client_coverage']['note'])
        self.assertIn('same-UID', ov['trust_boundary'])

        # Cookie POST without or wrong X-PA2S-CSRF -> 403
        st, _, _ = _raw_http(
            port, 'POST', '/api/board/post',
            headers={'Cookie': cookie_pair, 'Content-Type': 'application/json'},
            body=json.dumps({'project_root': self.tmp.name, 'kind': 'message', 'body': 'missing csrf'}),
        )
        self.assertEqual(st, 403)
        st, _, _ = _raw_http(
            port, 'POST', '/api/board/post',
            headers={'Cookie': cookie_pair, 'X-PA2S-CSRF': 'wrong', 'Content-Type': 'application/json'},
            body=json.dumps({'project_root': self.tmp.name, 'kind': 'message', 'body': 'wrong csrf'}),
        )
        self.assertEqual(st, 403)

        # Logout clears cookie session -> 401 afterwards
        st, _, _ = _raw_http(
            port, 'POST', '/logout',
            headers={'Cookie': cookie_pair, 'X-PA2S-CSRF': csrf, 'Content-Type': 'application/json'},
            body='{}',
        )
        self.assertEqual(st, 200)
        st, _, _ = _raw_http(port, 'GET', '/api/overview', headers={'Cookie': cookie_pair})
        self.assertEqual(st, 401)

    def test_daemon_cli_flags_symlinks_hardlinks_and_no_pycache(self):
        for cache_dir in (ROOT / 'shared/dashboard/__pycache__', ROOT / 'shared/scripts/__pycache__'):
            if cache_dir.exists():
                shutil.rmtree(cache_dir)

        entry = ROOT / 'shared/scripts/dashboard.py'
        env = os.environ.copy()
        env.pop('PYTHONDONTWRITEBYTECODE', None)
        dash_home = self.xdg_state / 'pa2s/dashboard'
        board_home = Path(self.tmp.name) / 'custom-board'

        # Non-127.0.0.1 --host strictly refused cleanly
        bad_host_run = subprocess.run(
            [str(entry), 'start', '--host', '0.0.0.0', '--dashboard-home', str(dash_home), '--json'],
            capture_output=True, text=True, env=env, timeout=10,
        )
        self.assertEqual(bad_host_run.returncode, 1)
        self.assertIn('127.0.0.1', bad_host_run.stdout)

        # Symlink --dashboard-home strictly refused
        real_target = Path(self.tmp.name) / 'real-dash'
        real_target.mkdir(mode=0o700)
        sym_dash = Path(self.tmp.name) / 'sym-dash'
        sym_dash.symlink_to(real_target)
        sym_status = subprocess.run(
            [str(entry), 'status', '--dashboard-home', str(sym_dash), '--json'],
            capture_output=True, text=True, env=env, timeout=10,
        )
        self.assertEqual(sym_status.returncode, 1)
        self.assertIn('symlink', sym_status.stdout.lower())

        # Symlink PA2S_BOARD_HOME refused without dereferencing
        sym_board = Path(self.tmp.name) / 'sym-board'
        sym_board.symlink_to(real_target)
        with self.assertRaisesRegex(dash_data.DashboardError, 'symlink'):
            dash_data.read_board(board_home=sym_board, env=env)

        # Subcommand-ordered flags --host 127.0.0.1 --port 0 --board-home --daemonize --json work and emit zero __pycache__
        start_run = subprocess.run(
            [str(entry), 'start', '--host', '127.0.0.1', '--port', '0', '--dashboard-home', str(dash_home),
             '--board-home', str(board_home), '--daemonize', '--json'],
            capture_output=True, text=True, env=env, timeout=15,
        )
        self.assertEqual(start_run.returncode, 0, start_run.stdout + start_run.stderr)
        info = json.loads(start_run.stdout)
        pid, port, token = info['pid'], info['port'], info['token']
        self.addCleanup(lambda: subprocess.run([str(entry), '--dashboard-home', str(dash_home), 'stop'], env=env))

        self.assertFalse((ROOT / 'shared/dashboard/__pycache__').exists())
        self.assertFalse((ROOT / 'shared/scripts/__pycache__').exists())

        srv_json = dash_home / 'server.json'
        self.assertEqual(stat.S_IMODE(dash_home.lstat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(srv_json.lstat().st_mode), 0o600)
        self.assertNotIn(token, srv_json.read_text())
        self.assertNotIn(token, Path(f'/proc/{pid}/cmdline').read_bytes().decode('utf-8', errors='replace'))
        self.assertNotIn(token, Path(f'/proc/{pid}/environ').read_bytes().decode('utf-8', errors='replace'))

        # Posting via server uses forwarded --board-home
        st, _, bresp = _raw_http(
            port, 'POST', '/api/board/post',
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
            body=json.dumps({'project_root': self.tmp.name, 'kind': 'message', 'body': 'forwarded board home works'}),
        )
        self.assertEqual(st, 200, bresp)
        self.assertTrue((board_home / 'board.sqlite3').is_file())

        # Hardlinked server.json (nlink > 1) rejected on status
        hl = dash_home / 'hardlink.json'
        os.link(srv_json, hl)
        hl_status = subprocess.run([str(entry), '--dashboard-home', str(dash_home), '--json', 'status'], capture_output=True, text=True, env=env)
        self.assertEqual(hl_status.returncode, 1)
        self.assertIn('links', hl_status.stdout.lower())
        hl.unlink()

        stop_run = subprocess.run([str(entry), '--dashboard-home', str(dash_home), '--json', 'stop'], capture_output=True, text=True, env=env)
        self.assertEqual(stop_run.returncode, 0, stop_run.stdout + stop_run.stderr)
        self.assertTrue(json.loads(stop_run.stdout)['stopped'])
        self.assertFalse(srv_json.exists())

        # Stale server.json with wrong start_ticks cleaned safely
        srv_json.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        srv_json.write_text(json.dumps({'pid': os.getpid(), 'start_ticks': 999999999, 'host': '127.0.0.1', 'port': 12345}))
        srv_json.chmod(0o600)
        stale_stop = subprocess.run([str(entry), '--dashboard-home', str(dash_home), '--json', 'stop'], capture_output=True, text=True, env=env)
        self.assertEqual(stale_stop.returncode, 0)
        self.assertTrue(json.loads(stale_stop.stdout)['stale_cleaned'])
        self.assertFalse(srv_json.exists())

    def _dashboard_terminal(self, args, env):
        """Use a real private PTY; never echo a token into test output."""
        master, slave = pty.openpty()
        try:
            proc = subprocess.Popen(args, stdin=slave, stdout=slave, stderr=slave, env=env)
        finally:
            os.close(slave)
        try:
            chunks = []
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if not select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
                    break
                try:
                    data = os.read(master, 8192)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not data:
                    break
                chunks.append(data)
            return proc.wait(timeout=2), b''.join(chunks).decode()
        finally:
            os.close(master)
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'dashboard identity verification uses Linux /proc')
    def test_terminal_restart_preserves_routing_and_invalidates_credentials(self):
        entry = ROOT / 'shared/scripts/dashboard.py'
        dashboard_home = Path(self.tmp.name) / 'custom-dashboard'
        board_home = Path(self.tmp.name) / 'custom-board'
        roots = [self.home / 'sup-one', self.home / 'sup-two']
        for root in roots:
            root.mkdir()
            with sqlite3.connect(root / 'state.sqlite3'):
                pass
        env = dict(os.environ, PA2S_MEMORY_HOME=str(self.home / 'custom-memory'),
                   PA2S_SUPERVISION_LEDGER=str(self.home / 'custom-ledger/ledger.sqlite3'),
                   PA2S_SUPERVISION_RUNTIME=str(self.home / 'custom-runtime'),
                   PA2S_HOME=str(ROOT / 'shared'),
                   PA2S_BOARD_HOME=str(self.home / 'env-board'),
                   CODEX_HOME=str(self.home / 'codex-config'), CLAUDE_CONFIG_DIR=str(self.home / 'claude-config'),
                   P1_M3_SENTINEL='synthetic-unrelated-environment')
        changed_env = dict(env, HOME=str(self.home / 'different-home'), XDG_STATE_HOME=str(self.home / 'other-state'),
                           PA2S_MEMORY_HOME=str(self.home / 'other-memory'), PA2S_HOME=str(self.home / 'other-kit'),
                           PA2S_BOARD_HOME=str(self.home / 'other-board'), PA2S_SUPERVISION_LEDGER=str(self.home / 'other-ledger'),
                           PA2S_SUPERVISION_RUNTIME=str(self.home / 'other-runtime'),
                           CODEX_HOME=str(self.home / 'other-codex'), CLAUDE_CONFIG_DIR=str(self.home / 'other-claude'),
                           PATH=str(self.home / 'other-bin') + os.pathsep + env['PATH'])
        cli = [str(entry), '--dashboard-home', str(dashboard_home)]
        self.addCleanup(lambda: subprocess.run(cli + ['stop'], env=changed_env, capture_output=True, timeout=10))
        def status():
            result = subprocess.run(cli + ['--json', 'status'], env=changed_env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0)
            return json.loads(result.stdout), result.stdout
        def terminal_token(command, environment):
            code, output = self._dashboard_terminal(command, environment)
            self.assertEqual(code, 0, 'dashboard terminal command failed')
            token_lines = [line for line in output.splitlines() if line.startswith('Ephemeral token ')]
            self.assertEqual(len(token_lines), 1)
            return token_lines[0].split(': ', 1)[1]
        start = cli + ['start', '--board-home', str(board_home)]
        for root in roots:
            start += ['--supervision-state-dir', str(root)]
        token = terminal_token(start, env)
        original, output = status()
        self.assertTrue(original['running'])
        self.assertTrue(token not in output)
        port, old_pid = original['port'], original['pid']
        info_path = dashboard_home / 'server.json'
        initial = json.loads(info_path.read_text())
        original_routing = initial['startup_options']['routing']
        self.assertNotIn(env['P1_M3_SENTINEL'], info_path.read_text())
        wrong_port = dict(initial, port=port + 1 if port < 65535 else port - 1)
        info_path.write_text(json.dumps(wrong_port))
        forged = subprocess.run(cli + ['status'], env=changed_env, capture_output=True, timeout=10)
        self.assertEqual(forged.returncode, 1)
        self.assertIn(b'loopback listener', forged.stderr)
        info_path.write_text(json.dumps(initial))
        self.assertEqual(initial['supervision_state_dirs'], [str(root) for root in roots])
        self.assertEqual(initial['startup_options']['board_home'], str(board_home))
        auth = {'Authorization': f'Bearer {token}'}
        result, _, _ = _raw_http(port, 'POST', '/api/board/post', headers=auth,
                                 body=json.dumps({'project_root': self.tmp.name, 'kind': 'message', 'body': 'restart marker'}))
        self.assertEqual(result, 200)
        result, headers, _ = _raw_http(port, 'POST', '/login', body=json.dumps({'token': token}))
        self.assertEqual(result, 200)
        cookie = next(value.split(';', 1)[0] for name, value in headers if name == 'Set-Cookie')
        repeated, _ = status()
        self.assertEqual(repeated['pid'], old_pid)
        self.assertEqual(_raw_http(port, 'GET', '/api/overview', headers={'Cookie': cookie})[0], 200)
        refused = subprocess.run(cli + ['restart'], env=changed_env, capture_output=True, timeout=10)
        self.assertEqual(refused.returncode, 1)
        self.assertIn(b'interactive terminal', refused.stderr)
        self.assertEqual(status()[0]['pid'], old_pid)

        # A partial new record is not silently interpreted as an old record.
        broken = json.loads(info_path.read_text())
        del broken['startup_options']['routing']['PA2S_MEMORY_HOME']
        info_path.write_text(json.dumps(broken))
        code, refused_output = self._dashboard_terminal(cli + ['restart'], changed_env)
        self.assertEqual(code, 1)
        self.assertTrue('Dashboard was not stopped' in refused_output)
        self.assertEqual(status()[0]['pid'], old_pid)
        info_path.write_text(json.dumps(initial))

        new_token = terminal_token(cli + ['restart'], changed_env)
        restarted, output = status()
        self.assertEqual(restarted['port'], port)
        self.assertNotEqual(restarted['pid'], old_pid)
        self.assertTrue(new_token != token)
        self.assertEqual(_raw_http(port, 'GET', '/api/overview', headers=auth)[0], 401)
        self.assertEqual(_raw_http(port, 'GET', '/api/overview', headers={'Cookie': cookie})[0], 401)
        self.assertEqual(_raw_http(port, 'POST', '/login', body=json.dumps({'token': token}))[0], 401)
        new_auth = {'Authorization': f'Bearer {new_token}'}
        result, _, raw = _raw_http(port, 'GET', '/api/overview', headers=new_auth)
        self.assertEqual(result, 200)
        overview = json.loads(raw)['result']
        self.assertTrue('restart marker' in raw)
        self.assertEqual(overview['recall']['memory_home'], env['PA2S_MEMORY_HOME'])
        self.assertEqual({root['state_dir'] for root in overview['supervision']['roots']}, {str(root) for root in roots})
        self.assertTrue((board_home / 'board.sqlite3').exists())
        self.assertFalse(Path(changed_env['PA2S_BOARD_HOME']).exists())
        current = json.loads(info_path.read_text())
        self.assertEqual(current['startup_options']['routing'], original_routing)
        self.assertEqual(current['supervision_state_dirs'], [str(root) for root in roots])
        for payload in (info_path.read_bytes(), output.encode(), Path(f"/proc/{restarted['pid']}/cmdline").read_bytes(),
                        Path(f"/proc/{restarted['pid']}/environ").read_bytes()):
            self.assertTrue(token.encode() not in payload and new_token.encode() not in payload)

        # Predecessor metadata uses the verified launcher's argv and private
        # allowlisted environment rather than the recovery terminal's paths.
        del current['startup_options']
        info_path.write_text(json.dumps(current))
        fake_output = io.StringIO()
        fake_output.isatty = lambda: True
        with mock.patch.object(dash_server, '_ENTRY_PATH', str(entry)), mock.patch.object(sys.stdin, 'isatty', return_value=True), contextlib.redirect_stdout(fake_output), mock.patch.object(dash_server, '_process_environment', side_effect=dash_data.DashboardError('cannot read startup routing')):
            with self.assertRaisesRegex(dash_data.DashboardError, 'Dashboard was not stopped'):
                dash_server.restart_dashboard(dash_home=dashboard_home)
        self.assertEqual(status()[0]['pid'], restarted['pid'])
        legacy_token = terminal_token(cli + ['restart'], changed_env)
        recovered, _ = status()
        self.assertNotEqual(recovered['pid'], restarted['pid'])
        self.assertEqual(recovered['port'], port)
        self.assertTrue(legacy_token != new_token)
        self.assertEqual(json.loads(info_path.read_text())['startup_options']['routing'], original_routing)
        self.assertEqual(_raw_http(port, 'GET', '/api/overview', headers=new_auth)[0], 401)
        self.assertEqual(_raw_http(port, 'GET', '/api/board', headers={'Authorization': f'Bearer {legacy_token}'})[0], 200)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'dashboard identity verification uses Linux /proc')
    def test_unrelated_current_pid_and_unsupported_identity_are_refused(self):
        dashboard_home = self.home / 'wrong-process'
        dashboard_home.mkdir(mode=0o700)
        info_path = dashboard_home / 'server.json'
        entry = ROOT / 'shared/scripts/dashboard.py'
        cmd = [str(entry), '--dashboard-home', str(dashboard_home)]
        with subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']) as foreign:
            self.addCleanup(lambda: foreign.terminate() if foreign.poll() is None else None)
            try:
                info = {'pid': foreign.pid, 'start_ticks': dash_server._proc_start_ticks(foreign.pid),
                        'host': '127.0.0.1', 'port': 12345}
                info_path.write_text(json.dumps(info))
                info_path.chmod(0o600)
                for operation in ('status', 'stop', 'start'):
                    result = subprocess.run(cmd + [operation], capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(b'launcher identity', result.stderr)
                code, output = self._dashboard_terminal(cmd + ['restart'], os.environ.copy())
                self.assertEqual(code, 1)
                self.assertTrue('launcher identity' in output)
                self.assertIsNone(foreign.poll())
                self.assertEqual(json.loads(info_path.read_text()), info)
                with mock.patch.object(dash_server.sys, 'platform', 'darwin'):
                    for action in (dash_server.status_dashboard, dash_server.stop_dashboard):
                        with self.assertRaisesRegex(dash_data.DashboardError, 'Linux /proc'):
                            action(dash_home=dashboard_home)
                    self.assertEqual(json.loads(info_path.read_text()), info)
            finally:
                foreign.terminate()

    def test_no_proc_dead_legacy_pid_is_stale_but_live_or_unprobeable_pid_is_refused(self):
        dashboard_home = self.home / 'legacy-dashboard'
        dashboard_home.mkdir(mode=0o700)
        info_path = dashboard_home / 'server.json'
        reaped = subprocess.Popen([sys.executable, '-c', 'pass'])
        reaped.wait(timeout=10)
        fake_output = io.StringIO()
        fake_output.isatty = lambda: True
        with mock.patch.object(dash_server.sys, 'platform', 'darwin'), mock.patch.object(sys.stdin, 'isatty', return_value=True), contextlib.redirect_stdout(fake_output):
            for ticks in (1234, None):
                # Older off-Linux foreground launchers wrote null start ticks.
                info = {'pid': reaped.pid, 'start_ticks': ticks, 'host': '127.0.0.1', 'port': 12345}
                info_path.write_text(json.dumps(info))
                info_path.chmod(0o600)
                with mock.patch.object(dash_server.os, 'kill', wraps=os.kill) as probe:
                    status = dash_server.status_dashboard(dash_home=dashboard_home)
                    self.assertFalse(status['running'])
                    self.assertTrue(status['stale'])
                    self.assertFalse(status['startup_supported'])
                    self.assertEqual(status['pid'], reaped.pid)
                    self.assertEqual(json.loads(info_path.read_text()), info)
                    for action in (dash_server.start_daemon, dash_server.restart_dashboard):
                        with self.assertRaisesRegex(dash_data.DashboardError, 'Linux /proc'):
                            action(dash_home=dashboard_home)
                        self.assertEqual(json.loads(info_path.read_text()), info)
                    result = dash_server.stop_dashboard(dash_home=dashboard_home)
                    self.assertTrue(result['stale_cleaned'])
                    self.assertFalse(info_path.exists())
                    self.assertFalse(dash_server.status_dashboard(dash_home=dashboard_home)['startup_supported'])
                    self.assertEqual(probe.call_args_list, [mock.call(reaped.pid, 0), mock.call(reaped.pid, 0)])

            # A live or inaccessible PID is not evidence that the file is stale.
            info = {'pid': os.getpid(), 'start_ticks': None, 'host': '127.0.0.1', 'port': 12345}
            info_path.write_text(json.dumps(info))
            info_path.chmod(0o600)
            with mock.patch.object(dash_server.os, 'kill', wraps=os.kill) as probe:
                for action in (dash_server.status_dashboard, dash_server.stop_dashboard):
                    with self.assertRaisesRegex(dash_data.DashboardError, 'Linux /proc'):
                        action(dash_home=dashboard_home)
                    self.assertEqual(json.loads(info_path.read_text()), info)
                self.assertEqual(probe.call_args_list, [mock.call(info['pid'], 0), mock.call(info['pid'], 0)])
            with mock.patch.object(dash_server.os, 'kill', side_effect=PermissionError) as probe:
                for action in (dash_server.status_dashboard, dash_server.stop_dashboard):
                    with self.assertRaisesRegex(dash_data.DashboardError, 'PID probe failed'):
                        action(dash_home=dashboard_home)
                    self.assertEqual(json.loads(info_path.read_text()), info)
                self.assertEqual(probe.call_args_list, [mock.call(info['pid'], 0), mock.call(info['pid'], 0)])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'dashboard identity verification uses Linux /proc')
    def test_restart_failure_keeps_configuration_and_never_stops_concurrent_winner(self):
        entry = ROOT / 'shared/scripts/dashboard.py'
        dashboard_home = self.home / 'recovery-dashboard'
        board_home = self.home / 'recovery-board'
        root = self.home / 'recovery-supervision'
        cli = [str(entry), '--dashboard-home', str(dashboard_home)]
        start = cli + ['start', '--board-home', str(board_home), '--supervision-state-dir', str(root), '--json']
        def launch():
            res = subprocess.run(start, capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0)
            value = json.loads(res.stdout)
            return value['pid'], value['port']
        pid, port = launch()
        self.addCleanup(lambda: subprocess.run(cli + ['stop'], capture_output=True, timeout=10))
        fake_output = io.StringIO()
        fake_output.isatty = lambda: True
        with mock.patch.object(dash_server, '_ENTRY_PATH', str(entry)), mock.patch.object(sys.stdin, 'isatty', return_value=True), contextlib.redirect_stdout(fake_output):
            with mock.patch.object(dash_server, '_signal_owned_server'), mock.patch.object(dash_server, 'start_daemon') as start_after_timeout:
                with self.assertRaisesRegex(dash_data.DashboardError, 'no replacement was started'):
                    dash_server.restart_dashboard(dash_home=dashboard_home, timeout=0.01)
                start_after_timeout.assert_not_called()
                self.assertEqual(dash_server.status_dashboard(dash_home=dashboard_home)['pid'], pid)
            with mock.patch.object(dash_server, 'start_daemon', side_effect=dash_data.DashboardError('injected start failure')):
                with self.assertRaises(dash_data.DashboardError) as failure:
                    dash_server.restart_dashboard(dash_home=dashboard_home)
                error = str(failure.exception)
                self.assertIn('dashboard stopped but restart failed', error)
                self.assertIn('--maintenance dashboard start', error)
                self.assertNotIn(str(entry), error)
                for value in (str(dashboard_home), str(board_home), str(root), str(port)):
                    self.assertIn(value, error)
                self.assertFalse(dash_server.status_dashboard(dash_home=dashboard_home)['running'])
            launch()
            winner = []
            def concurrent_start(**options):
                winner.append(launch()[0])
                raise dash_data.DashboardError('another process won the start lock')
            with mock.patch.object(dash_server, 'start_daemon', side_effect=concurrent_start):
                with self.assertRaisesRegex(dash_data.DashboardError, 'left running'):
                    dash_server.restart_dashboard(dash_home=dashboard_home)
                self.assertEqual(dash_server.status_dashboard(dash_home=dashboard_home)['pid'], winner[0])

    def test_recall_checkpoint_validity_worktree_filter_and_currency_worker_spend(self):
        # Create real git repo + linked worktree to test project canonicalization across recall, board, supervision
        main_repo = Path(self.tmp.name) / 'repo-main'
        wt_repo = Path(self.tmp.name) / 'repo-wt'
        main_repo.mkdir()
        subprocess.run(['git', '-C', str(main_repo), 'init'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'config', 'user.email', 'test@example.com'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'config', 'user.name', 'Test'], check=True, capture_output=True)
        (main_repo / 'README.md').write_text('hi\n')
        subprocess.run(['git', '-C', str(main_repo), 'add', 'README.md'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'commit', '-m', 'init'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(main_repo), 'worktree', 'add', '-b', 'wt-branch', str(wt_repo)], check=True, capture_output=True)

        # Populate recall with BOTH an older valid checkpoint (t=10) and a newer invalid/placeholder checkpoint (t=20)
        mem_proj_dir = self.xdg_state / 'pa2s/memory/projects'
        mem_proj_dir.mkdir(parents=True, exist_ok=True)
        mem_db_path = mem_proj_dir / 'proj-abc.sqlite'
        with sqlite3.connect(mem_db_path) as mconn:
            mconn.executescript(
                f"""
                CREATE TABLE sessions(client TEXT NOT NULL, session_id TEXT NOT NULL, working_dir TEXT, front_end TEXT, model TEXT, first_at REAL, last_at REAL, name TEXT, PRIMARY KEY(client, session_id));
                CREATE TABLE checkpoints(client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, text TEXT, state TEXT, turn_id TEXT NOT NULL, UNIQUE(client, session_id, turn_id));
                INSERT INTO sessions VALUES('claude', '{SUP_SID}', '{main_repo}', 'cli', 'opus', 10.0, 20.0, 'lead-session');
                """
            )
            mconn.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)", ('claude', SUP_SID, 10.0, VALID_HANDOFF, 'received', 't1'))
            mconn.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)", ('claude', SUP_SID, 20.0, INVALID_HANDOFF, 'received', 't2'))
        with sqlite3.connect(self.xdg_state / 'pa2s/memory/catalog.sqlite') as cconn:
            cconn.executescript(f"CREATE TABLE projects(root TEXT PRIMARY KEY, db_path TEXT NOT NULL, activated_at REAL); INSERT INTO projects VALUES('{main_repo}', '{mem_db_path}', 10.0);")

        # Verify shared StoreError identity inside _load_supervision_package
        mods = dash_data._load_supervision_package(os.environ)
        self.assertIs(mods['store'].StoreError, mods['cron'].StoreError)
        self.assertIs(mods['store'].StoreError, mods['observe'].StoreError)
        self.assertIs(mods['store'].StoreError, mods['scheduler'].StoreError)

        # Fake transports & launcher tests
        zero_obs = {
            'status': 'idle', 'flags': [], 'can_accept_input': True, 'queue': [],
            'turns': [], 'messages': [], 'usage': {'total': 100, 'input': 80, 'cached_input': 0, 'output': 20},
            'workers': [], 'cursor': {'n': 1}, 'unknown': [],
        }
        tr_claude = FakeTransport('claude', {
            SUP_SID: {'meta': {'id': SUP_SID, 'canAcceptDirectInput': True, 'parentThreadId': None}, 'obs': zero_obs},
            NON_ROOT_SID: {'meta': {'id': NON_ROOT_SID, 'canAcceptDirectInput': True, 'parentThreadId': SUP_SID}, 'obs': zero_obs},
        })
        tr_codex = FakeTransport('codex', {
            TGT_SID: {'meta': {'id': TGT_SID, 'canAcceptDirectInput': True, 'parentThreadId': None}, 'obs': zero_obs},
        })
        sup_dir = self.xdg_state / 'pa2s/custom-sup'
        srv = self._start_threaded_server(
            supervision_state_dirs=[str(sup_dir)],
            transport_for=lambda rt: {'claude': tr_claude, 'codex': tr_codex}[rt],
        )
        port = srv.actual_port
        headers = {'Authorization': f'Bearer {srv.state.auth_token}', 'Content-Type': 'application/json'}

        # Project validation may inspect these fixture repositories with Git. All client
        # processes, shell commands and other executables must still be rejected.
        original_popen = subprocess.Popen
        common_dir = str((main_repo / '.git').resolve())
        discovery_commands = {
            ('git', '-C', str(repo.resolve()), *command)
            for repo in (main_repo, wt_repo)
            for command in (
                ('rev-parse', '--show-toplevel'),
                ('rev-parse', '--path-format=absolute', '--absolute-git-dir'),
                ('rev-parse', '--path-format=absolute', '--git-common-dir'),
            )
        }
        discovery_commands.add(('git', '--git-dir', common_dir, 'config', '--get', 'core.worktree'))
        observed_git = []

        def git_discovery_only(args, *popen_args, **kwargs):
            command = tuple(args) if isinstance(args, (tuple, list)) else (args,)
            if command not in discovery_commands or kwargs.get('shell') or kwargs.get('executable') is not None:
                raise AssertionError(f'forbidden process in dashboard test: {command}')
            observed_git.append(command)
            return original_popen(args, *popen_args, **kwargs)

        # Verify non-root refusal, preview, cron rollback, live launch, park-reply, board post/reply/lift, and unreadable DB resilience.
        with mock.patch('subprocess.Popen', side_effect=git_discovery_only):
            for command in (['codex', '--version'], ['claude', '--version'], ['sh', '-c', 'true'],
                            ['git', '-C', str(wt_repo), 'commit', '--allow-empty'], ['git', '-C', '/tmp', 'rev-parse', '--show-toplevel']):
                with self.assertRaisesRegex(AssertionError, 'forbidden process'):
                    subprocess.Popen(command)
            st, _, bad_resp = _raw_http(port, 'POST', '/api/supervision/launch', headers=headers, body=json.dumps({
                'state_dir': str(sup_dir),
                'mandate_text': 'Finish feature X within 50000 tokens.',
                'binding': {'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': NON_ROOT_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                'task': {'id': 't-bad', 'mode': 'completion', 'target_ids': [TGT_SID], 'instruction': 'Finish', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}], 'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000}}},
            }))
            self.assertEqual(st, 400, bad_resp)

            # Preview (dry_run) succeeds and creates ZERO supervision state files
            st, _, prev_resp = _raw_http(port, 'POST', '/api/supervision/preview', headers=headers, body=json.dumps({
                'state_dir': str(sup_dir),
                'mandate_text': 'Finish feature X within 50000 tokens.',
                'binding': {'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                'task': {'id': 't-live', 'mode': 'completion', 'target_ids': [TGT_SID], 'instruction': 'Finish feature X.', 'scope': 'Repo', 'board_project': str(wt_repo), 'acceptance': [{'text': 'Done', 'owner': TGT_SID}], 'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000}}},
            }))
            self.assertEqual(st, 200, prev_resp)
            prev_res = json.loads(prev_resp)['result']
            self.assertTrue(prev_res['dry_run'])
            self.assertIn('THE SUPERVISOR', prev_res['authority'])
            self.assertFalse((sup_dir / 'state.sqlite3').exists())

            # Failed cron activation refuses cleanly with 400 and leaves NO partial binding/mandate or state DB
            with mock.patch('shutil.which', return_value=None):
                st, _, cron_err = _raw_http(port, 'POST', '/api/supervision/launch', headers=headers, body=json.dumps({
                    'state_dir': str(sup_dir),
                    'activate_cron': True,
                    'mandate_text': 'Finish feature X within 50000 tokens.',
                    'binding': {'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                    'task': {'id': 't-live', 'mode': 'completion', 'target_ids': [TGT_SID], 'instruction': 'Finish feature X.', 'scope': 'Repo', 'board_project': str(wt_repo), 'acceptance': [{'text': 'Done', 'owner': TGT_SID}], 'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000}}},
                }))
            self.assertEqual(st, 400, cron_err)
            self.assertIn('Claude executable unavailable', cron_err)
            self.assertFalse((sup_dir / 'state.sqlite3').exists())

            # Launch live cross-runtime supervision
            st, _, ok_resp = _raw_http(port, 'POST', '/api/supervision/launch', headers=headers, body=json.dumps({
                'state_dir': str(sup_dir),
                'mandate_text': 'Finish feature X within 50000 tokens.',
                'binding': {'id': 'b1', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                'task': {'id': 't-live', 'mode': 'completion', 'target_ids': [TGT_SID], 'instruction': 'Finish feature X.', 'scope': 'Repo', 'board_project': str(wt_repo), 'acceptance': [{'text': 'Done', 'owner': TGT_SID}], 'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000}}},
            }))
            self.assertEqual(st, 200, ok_resp)

        required_discovery = {
            ('git', '-C', str(wt_repo.resolve()), 'rev-parse', '--show-toplevel'),
            ('git', '-C', str(wt_repo.resolve()), 'rev-parse', '--path-format=absolute', '--absolute-git-dir'),
            ('git', '-C', str(wt_repo.resolve()), 'rev-parse', '--path-format=absolute', '--git-common-dir'),
            ('git', '--git-dir', common_dir, 'config', '--get', 'core.worktree'),
        }
        self.assertTrue(required_discovery.issubset(observed_git), observed_git)

        # Park the task and verify GET /api/overview + park-reply + board question/veto/reply/lift
        sup_store = mods['store'].Store(sup_dir)
        try:
            task = sup_store.task('t-live')
            with sup_store.transaction():
                park_id = sup_store._park_insert(task, {
                    'reason': 'operator-input',
                    'request': {'questions': [{'matter': 'Proceed?', 'options': ['Yes', 'Stop'], 'recommendation': 'Yes'}], 'completed': 'Paused', 'cites': []},
                }, None, 'supervisor')
                sup_store.conn.execute("UPDATE parks SET status='parked',question_id=? WHERE id=?", ('dashboard:' + park_id, park_id))
        finally:
            sup_store.close()

        # Verify read_recall skips INVALID_HANDOFF (t=20) and returns VALID_HANDOFF (t=10), AND ?project=<wt_repo> matches across recall/board/supervision!
        st, _, qresp = _raw_http(port, 'POST', '/api/board/post', headers=headers, body=json.dumps({'project_root': str(wt_repo), 'kind': 'question', 'body': 'Need choice'}))
        self.assertEqual(st, 200, qresp)
        qid = json.loads(qresp)['result']['id']
        st, _, vresp = _raw_http(port, 'POST', '/api/board/post', headers=headers, body=json.dumps({'project_root': str(wt_repo), 'kind': 'veto', 'scope_key': 'deploy', 'body': 'Hold deploy'}))
        self.assertEqual(st, 200, vresp)
        vid = json.loads(vresp)['result']['id']

        st, _, hresp = _raw_http(port, 'POST', '/api/board/post', headers=headers, body=json.dumps({
            'project_root': str(wt_repo), 'kind': 'handoff', 'scope_key': 'auth',
            'ref_id': 'op-handoff-1', 'target_runtime': 'codex', 'body': 'Handoff to Codex reviewer',
        }))
        self.assertEqual(st, 200, hresp)
        hres = json.loads(hresp)['result']
        self.assertEqual(hres['kind'], 'handoff')
        self.assertEqual(hres['ref_id'], 'op-handoff-1')
        self.assertEqual(hres['attribution_source'], 'dashboard')

        st, _, ov_wt_raw = _raw_http(port, 'GET', f'/api/overview?project={wt_repo}', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
        self.assertEqual(st, 200, ov_wt_raw)
        ov_wt = json.loads(ov_wt_raw)['result']
        self.assertEqual(len(ov_wt['recall']['projects']), 1)
        self.assertEqual(ov_wt['recall']['projects'][0]['sessions'][0]['latest_handoff']['text'], VALID_HANDOFF)
        self.assertEqual(len(ov_wt['board']['open_questions']), 1)
        self.assertEqual(len(ov_wt['board']['active_vetoes']), 1)
        self.assertEqual(len(ov_wt['supervision']['open_parks']), 1)

        board_total_before = ov_wt['board']['total_entries']
        st, _, preply = _raw_http(port, 'POST', '/api/supervision/park-reply', headers=headers, body=json.dumps({
            'state_dir': str(sup_dir), 'task_id': 't-live', 'park_id': park_id, 'body': 'Yes, continue now.',
        }))
        self.assertEqual(st, 200, preply)
        self.assertEqual(json.loads(preply)['result']['status'], 'active')

        st, _, _ = _raw_http(port, 'POST', '/api/board/reply', headers=headers, body=json.dumps({'ref_id': qid, 'body': 'Use staging'}))
        self.assertEqual(st, 200)
        st, _, _ = _raw_http(port, 'POST', '/api/board/lift', headers=headers, body=json.dumps({'ref_id': vid, 'reason': 'Tests green'}))
        self.assertEqual(st, 200)

        st, _, ov2_raw = _raw_http(port, 'GET', f'/api/overview?project={wt_repo}', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
        ov2 = json.loads(ov2_raw)['result']
        self.assertEqual(ov2['board']['total_entries'], board_total_before + 2)
        self.assertEqual(len(ov2['board']['active_vetoes']), 0)
        self.assertEqual(len(ov2['board']['open_questions']), 0)
        self.assertEqual(len(ov2['supervision']['open_parks']), 0)

        # Verify _ro_task_spend matches Store.spend() for workers + currency pricing
        cur_sup_sid = '44444444-4444-4444-8444-444444444444'
        cur_tgt_sid = '55555555-5555-4555-8555-555555555555'
        cur_dir = Path(self.tmp.name) / 'cur-sup'
        cur_store = mods['store'].Store(cur_dir)
        try:
            cur_store.bind({'id': 'cx', 'runtime': 'codex', 'session_id': cur_sup_sid, 'target_ids': [cur_tgt_sid]})
            op = cur_store.record_dashboard_mandate_message('Budget 10 dollars.')
            w_id = 'worker-1'
            cur_task = cur_store.create_task({
                'id': 'cur-1', 'supervisor_id': 'cx', 'mode': 'completion', 'target_ids': [cur_tgt_sid],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Compute cur', 'scope': 'Repo',
                'acceptance': [{'text': 'Done', 'owner': cur_tgt_sid}],
                'statements': [op['ref']],
                'limits': {'spend': {'unit': 'currency', 'target': 5.0, 'ceiling': 10.0, 'cites': [op['ref']],
                                     'prices': {'input': 2.0, 'cached_input': 0.5, 'output': 6.0}}},
            }, baseline={
                cur_sup_sid: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0},
                cur_tgt_sid: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0},
                w_id: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0},
            })
            with cur_store.transaction():
                cur_store.conn.execute('INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)', (
                    cur_sup_sid, 'codex', json.dumps({'usage': {'total': 1000000, 'input': 800000, 'cached_input': 200000, 'output': 200000}, 'unknown': []}), None, 10.0, None
                ))
                cur_store.conn.execute('INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)', (
                    cur_tgt_sid, 'codex', json.dumps({'usage': {'total': 500000, 'input': 400000, 'cached_input': 0, 'output': 100000},
                                                      'workers': {w_id: {'usage': {'total': 500000, 'input': 500000, 'cached_input': 0, 'output': 0}}},
                                                      'unknown': []}), None, 10.0, None
                ))
            expected_spend = cur_store.spend(cur_task)
        finally:
            cur_store.close()
        ro_sup = dash_data._read_supervision_root(cur_dir)
        ro_spend = ro_sup['tasks'][0]['spend']
        self.assertEqual(ro_spend['unit'], 'currency')
        self.assertAlmostEqual(ro_spend['lower_bound'], expected_spend['lower_bound'], places=6)
        self.assertEqual(ro_spend['tokens'], expected_spend['tokens'])

        # Unreadable/corrupt catalog or supervision DB degrades gracefully without crashing GET
        bad_sup = Path(self.tmp.name) / 'bad-sup'
        bad_sup.mkdir(mode=0o700)
        (bad_sup / 'state.sqlite3').write_text('not sqlite')
        bad_res = dash_data._read_supervision_root(bad_sup)
        self.assertIn('error', bad_res)

    def test_v9161_hardening_ro_wal_standalone_preview_launch_lock_and_ui(self):
        # 1. Closed WAL recall + board DBs (with # in path) produce zero -wal/-shm side files on GET
        special_board = Path(self.tmp.name) / 'board#ro?test'
        with _board_mod.BoardStore(special_board) as bstore:
            bstore.veto(str(self.tmp.name), 'codex', TGT_SID, 'Check WAL ro')
        for s in ('-wal', '-shm'):
            self.assertFalse((special_board / f'board.sqlite3{s}').exists())

        mem_proj_dir = self.xdg_state / 'pa2s/memory/projects'
        mem_proj_dir.mkdir(parents=True, exist_ok=True)
        wal_mem_db = mem_proj_dir / 'wal-proj.sqlite'
        with sqlite3.connect(wal_mem_db) as mconn:
            mconn.execute('PRAGMA journal_mode=WAL')
            mconn.executescript(
                f"CREATE TABLE sessions(client TEXT, session_id TEXT, working_dir TEXT, front_end TEXT, model TEXT, first_at REAL, last_at REAL, name TEXT); "
                f"INSERT INTO sessions VALUES('claude', '{SUP_SID}', '/tmp/p', 'cli', 'opus', 1.0, 2.0, 's');"
            )
            mconn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        for s in ('-wal', '-shm'):
            Path(str(wal_mem_db) + s).unlink(missing_ok=True)

        # Also test standalone dashboard (no board_app) still serves overview HTTP 200
        srv = self._start_threaded_server(board_home=special_board)
        port = srv.actual_port
        headers = {'Authorization': f'Bearer {srv.state.auth_token}', 'Content-Type': 'application/json'}
        with mock.patch.object(dash_data, '_load_board_store', return_value=None):
            st, _, ov_raw = _raw_http(port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
            self.assertEqual(st, 200, ov_raw)
            ov = json.loads(ov_raw)['result']
            self.assertEqual(len(ov['board']['active_vetoes']), 1)
        for s in ('-wal', '-shm'):
            self.assertFalse((special_board / f'board.sqlite3{s}').exists())
            self.assertFalse(Path(str(wal_mem_db) + s).exists())

        # Corrupt board DB degrades overview cleanly (still HTTP 200 with board.error)
        bad_board = Path(self.tmp.name) / 'bad-board'
        bad_board.mkdir(mode=0o700)
        (bad_board / 'board.sqlite3').write_text('not-sqlite')
        (bad_board / 'board.sqlite3').chmod(0o600)
        srv_bad = self._start_threaded_server(board_home=bad_board)
        st, _, bad_ov_raw = _raw_http(srv_bad.actual_port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv_bad.state.auth_token}'})
        self.assertEqual(st, 200, bad_ov_raw)
        self.assertIn('error', json.loads(bad_ov_raw)['result']['board'])

        # 2. Non-ASCII auth token returns clean 401 (no TypeError / RemoteDisconnected)
        st, _, na_login = _raw_http(port, 'POST', '/login', headers={'Content-Type': 'application/json'}, body=json.dumps({'token': 'tok-é-α'}))
        self.assertEqual(st, 401, na_login)
        st, _, na_bearer = _raw_http(port, 'GET', '/api/overview', headers={'Authorization': 'Bearer tok-é'})
        self.assertEqual(st, 401, na_bearer)

        # 3. POST /api/board/post with kind='veto' and scope_key=None defaults to 'project'
        st, _, vpost = _raw_http(port, 'POST', '/api/board/post', headers=headers, body=json.dumps({
            'project_root': str(self.tmp.name), 'kind': 'veto', 'scope_key': None, 'body': 'Default scope veto',
        }))
        self.assertEqual(st, 200, vpost)
        self.assertEqual(json.loads(vpost)['result']['scope_key'], 'project')

        # 4. Preview creates ZERO ledger/supervision files, rejects interval_seconds=0, and launch returns persisted mandate ref
        zero_obs = {
            'status': 'idle', 'flags': [], 'can_accept_input': True, 'queue': [],
            'turns': [], 'messages': [], 'usage': {'total': 50, 'input': 40, 'cached_input': 0, 'output': 10},
            'workers': [], 'cursor': {'n': 1}, 'unknown': [],
        }
        tr_claude = FakeTransport('claude', {SUP_SID: {'meta': {'id': SUP_SID, 'canAcceptDirectInput': True, 'parentThreadId': None}, 'obs': zero_obs}})
        tr_codex = FakeTransport('codex', {TGT_SID: {'meta': {'id': TGT_SID, 'canAcceptDirectInput': True, 'parentThreadId': None}, 'obs': zero_obs}})
        sup_dir = self.xdg_state / 'pa2s/sup-clean'
        srv2 = self._start_threaded_server(
            board_home=special_board,
            supervision_state_dirs=[str(sup_dir)],
            transport_for=lambda rt: {'claude': tr_claude, 'codex': tr_codex}[rt],
        )
        h2 = {'Authorization': f'Bearer {srv2.state.auth_token}', 'Content-Type': 'application/json'}
        base_req = {
            'state_dir': str(sup_dir),
            'mandate_text': 'Ship cleanly within 50000 tokens.',
            'binding': {'id': 'b-clean', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
            'task': {'id': 't-clean', 'mode': 'completion', 'target_ids': [TGT_SID], 'instruction': 'Ship', 'scope': 'Repo',
                     'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                     'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000}}},
        }
        st, _, p_ok = _raw_http(srv2.actual_port, 'POST', '/api/supervision/preview', headers=h2, body=json.dumps(base_req))
        self.assertEqual(st, 200, p_ok)
        self.assertFalse((self.xdg_state / 'pa2s/ledger/ledger.sqlite3').exists())
        self.assertFalse((sup_dir / 'state.sqlite3').exists())

        # interval_seconds=0 rejected in preview
        bad_iv = json.loads(json.dumps(base_req))
        bad_iv['task']['interval_seconds'] = 0
        st, _, p_bad_iv = _raw_http(srv2.actual_port, 'POST', '/api/supervision/preview', headers=h2, body=json.dumps(bad_iv))
        self.assertEqual(st, 400, p_bad_iv)

        # activate_cron: "false" string rejected with 400; codex_path in HTTP body rejected with 400
        bad_bool = dict(base_req, activate_cron='false')
        st, _, p_str_false = _raw_http(srv2.actual_port, 'POST', '/api/supervision/launch', headers=h2, body=json.dumps(bad_bool))
        self.assertEqual(st, 400, p_str_false)
        bad_path = dict(base_req, codex_path='/tmp/evil')
        st, _, p_evil_path = _raw_http(srv2.actual_port, 'POST', '/api/supervision/launch', headers=h2, body=json.dumps(bad_path))
        self.assertEqual(st, 400, p_evil_path)

        # Real launch returns persisted mandate['ref'] inside authority text
        st, _, l_ok = _raw_http(srv2.actual_port, 'POST', '/api/supervision/launch', headers=h2, body=json.dumps(base_req))
        self.assertEqual(st, 200, l_ok)
        l_res = json.loads(l_ok)['result']
        self.assertIn(l_res['mandate']['ref'], l_res['authority'])

        self.assertIn("park.status === 'parked'", dash_ui.APP_JS)
        self.assertIn('launch-binding-id', dash_ui.INDEX_HTML)

        # 6. stop_dashboard never unlinks a replaced server.json
        dash_home = Path(self.tmp.name) / 'dash-race'
        dash_home.mkdir(mode=0o700)
        srv_json = dash_home / 'server.json'
        srv_json.write_text(json.dumps({'pid': 99999999, 'start_ticks': 1, 'host': '127.0.0.1', 'port': 12345}))
        srv_json.chmod(0o600)
        res_stop = dash_server.stop_dashboard(dash_home=dash_home)
        self.assertTrue(res_stop['stale_cleaned'])
        self.assertFalse(srv_json.exists())

        # 7. Fail closed: a globally importable `websockets` is never accepted for a codex probe when
        # supervision's own private runtime environment is absent (no fallback to the ambient interpreter).
        sup_missing_ws = Path(self.tmp.name) / 'sup-missing-ws'
        sup_missing_ws.mkdir(mode=0o700)
        fake_global_sp = Path(self.tmp.name) / 'fake-global-site-packages'
        (fake_global_sp / 'websockets' / 'sync').mkdir(parents=True)
        (fake_global_sp / 'websockets' / '__init__.py').write_text('')
        (fake_global_sp / 'websockets' / 'sync' / '__init__.py').write_text('')
        (fake_global_sp / 'websockets' / 'sync' / 'client.py').write_text('def unix_connect(*a, **k): pass\n')
        stale_ws_modules = [m for m in list(sys.modules) if m == 'websockets' or m.startswith('websockets.')]
        for k in stale_ws_modules:
            sys.modules.pop(k, None)
        try:
            with mock.patch('sys.path', [str(fake_global_sp), *sys.path]):
                self.assertIsNotNone(importlib.util.find_spec('websockets.sync.client'), 'fake global websockets must be importable for this test to prove anything')
                with self.assertRaisesRegex(dash_data.DashboardError, 'websockets==16.1 missing'):
                    dash_data.launch_supervision(
                        {
                            'state_dir': str(sup_missing_ws),
                            'binding': base_req['binding'],
                            'task': base_req['task'],
                            'mandate_text': 'Ship cleanly within 50000 tokens.',
                            'dry_run': True,
                        },
                        env={'XDG_STATE_HOME': str(self.xdg_state)},
                    )
        finally:
            for k in [m for m in list(sys.modules) if m == 'websockets' or m.startswith('websockets.')]:
                if str(fake_global_sp) in (getattr(sys.modules[k], '__file__', None) or ''):
                    sys.modules.pop(k, None)

    def test_v9161_review_remediation_dashboard(self):
        # Covers Findings 1, 3, 7, 9, 10, and 11 from gpt-6.3-astra review
        class _FakeTr:
            def __init__(self, rt, usages):
                self.rt = rt
                self.usages = dict(usages)

            def metadata(self, sid):
                return {'id': sid, 'parentThreadId': None, 'canAcceptDirectInput': True}

            def observe(self, sid, cursor=None, **kw):
                return {
                    'status': 'idle', 'flags': [], 'can_accept_input': True, 'queue': [], 'turns': [],
                    'usage': self.usages.get(sid, {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}),
                    'messages': [], 'unknown': [], 'workers': [], 'cursor': cursor or {},
                }

        TGT2 = '44444444-4444-4444-8444-444444444444'
        sup_dir = Path(self.tmp.name) / 'sup-remed'
        sup_dir.mkdir(mode=0o700)
        custom_board = Path(self.tmp.name) / 'custom-board-home'
        custom_board.mkdir(mode=0o700)
        with _board_mod.BoardStore(custom_board) as bstore:
            bstore.post(str(ROOT), 'claude', SUP_SID, 'note', 'Custom board note')

        tr_cc = _FakeTr('claude', {SUP_SID: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}})
        tr_cx = _FakeTr('codex', {
            TGT_SID: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0},
            TGT2: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0},
        })
        # The launches below install the cron of a Claude Code supervisor, which needs a `claude` on the
        # server's PATH: the test's own, because the machine may have none.
        bin_dir = Path(self.tmp.name) / 'bin'
        bin_dir.mkdir()
        claude_bin = bin_dir / 'claude'
        claude_bin.write_text('#!/bin/sh\necho "the test must not run its claude" >&2\nexit 1\n')
        claude_bin.chmod(0o755)
        os.environ['PATH'] = str(bin_dir) + os.pathsep + os.environ['PATH']
        srv = self._start_threaded_server(
            supervision_state_dirs=[str(sup_dir)],
            board_home=custom_board,
            transport_for=lambda rt: {'claude': tr_cc, 'codex': tr_cx}[rt],
        )
        hdrs = {'Authorization': f'Bearer {srv.state.auth_token}', 'Content-Type': 'application/json'}
        binding = {
            'id': 'b-remed',
            'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
            'targets': [{'runtime': 'codex', 'session_id': TGT_SID}, {'runtime': 'codex', 'session_id': TGT2}],
        }
        task_req = {
            'id': 't-pre',
            'mode': 'completion',
            'target_ids': [TGT_SID],
            'instruction': 'Preexisting active task',
            'scope': 'Repo',
            'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
            'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000}},
        }
        st, _, res_pre = _raw_http(srv.actual_port, 'POST', '/api/supervision/launch', headers=hdrs, body=json.dumps({
            'state_dir': str(sup_dir), 'mandate_text': 'Finish t-pre in 50000.', 'binding': binding, 'task': task_req, 'activate_cron': False,
        }))
        self.assertEqual(st, 200, res_pre)

        # Finding 7: mismatched task.supervisor_id or out-of-binding target_ids rejected before session probes
        bad_tr_calls = []
        with mock.patch.object(tr_cx, 'metadata', side_effect=lambda sid: (bad_tr_calls.append(sid), tr_cx.metadata(sid))[1]):
            st, _, bad_sup = _raw_http(srv.actual_port, 'POST', '/api/supervision/preview', headers=hdrs, body=json.dumps({
                'state_dir': str(sup_dir), 'mandate_text': 'Bad sup',
                'binding': binding, 'task': dict(task_req, id='t-bad', supervisor_id='other-binding'),
            }))
            self.assertEqual(st, 400, bad_sup)
            self.assertEqual(bad_tr_calls, [])

        # Finding 1: failed cron launch on existing active binding keeps t-pre active & claimed, and retries cleanly with same task.id
        fake_crontab = Path(self.tmp.name) / 'fake-crontab.txt'
        fake_crontab.write_text('')
        cron_fail = {'fail': True}

        def cron_runner(cmd, **kw):
            if '-l' in cmd:
                return subprocess.CompletedProcess(cmd, 0, fake_crontab.read_text(), '')
            if cron_fail['fail']:
                return subprocess.CompletedProcess(cmd, 1, '', 'denied')
            fake_crontab.write_text(kw.get('input', ''))
            return subprocess.CompletedProcess(cmd, 0, '', '')

        mods = dash_data._load_supervision_package(srv.state.env)
        sup_cron_mod = mods['cron']
        sup_store_mod = mods['store']
        sup_cli_mod = mods['cli']
        t2_req = {
            'id': 't-retry', 'mode': 'completion', 'target_ids': [TGT2],
            'instruction': 'Retry task', 'scope': 'Repo',
            'acceptance': [{'text': 'Done 2', 'owner': TGT2}],
            'limits': {'spend': {'unit': 'tokens', 'target': 40000, 'ceiling': 50000}},
        }
        with self.assertRaisesRegex(dash_data.DashboardError, 'cannot install crontab'):
            dash_data.launch_supervision(
                {'state_dir': str(sup_dir), 'mandate_text': 'Finish t-retry.', 'binding': binding, 'task': t2_req, 'activate_cron': True},
                allowed_roots=[str(sup_dir)],
                transport_for=srv.state.transport_for,
                env=srv.state.env,
                board_home=custom_board,
                cron_factory=lambda s, interp: sup_cron_mod.Cron(s, cli_path=str(SUP_DIR / 'cli.py'), interpreter=interp, runner=cron_runner, env=dict(srv.state.env, PA2S_BOARD_HOME=str(custom_board))),
            )
        st_chk = sup_store_mod.Store(sup_dir)
        try:
            self.assertEqual(st_chk.task('t-pre')['status'], 'active')
            self.assertEqual(st_chk.ledger().holder(TGT_SID)['task_id'], 't-pre')
        finally:
            st_chk.close()

        # Retry exact same t-retry with cron succeeding -> succeeds AND propagates PA2S_BOARD_HOME (Finding 9)
        cron_fail['fail'] = False
        orig_cron_cls = sup_cron_mod.Cron
        with mock.patch.object(mods['runtime'], 'python_interpreter', return_value=sys.executable):
            with mock.patch.object(sup_cron_mod, 'Cron', side_effect=lambda *a, **kw: orig_cron_cls(*a, runner=cron_runner, **{k: v for k, v in kw.items() if k != 'runner'})):
                st_ok, _, l_retry = _raw_http(srv.actual_port, 'POST', '/api/supervision/launch', headers=hdrs, body=json.dumps({
                    'state_dir': str(sup_dir), 'mandate_text': 'Finish t-retry.', 'binding': binding, 'task': t2_req,
                    'activate_cron': True, 'cron_dry_run': True,
                }))
        self.assertEqual(st_ok, 200, l_retry)
        crontab_text = json.loads(l_retry)['result']['cron']['crontab']
        self.assertIn(f'PA2S_BOARD_HOME={custom_board}', crontab_text)
        self.assertIn(f'--claude-path {claude_bin}', crontab_text)

        # Finding 3: read-only _ro_task_spend includes retired_spend after replacing target TGT_SID -> idle target
        st_upd = sup_store_mod.Store(sup_dir)
        try:
            st_upd.task_state({'id': 't-retry', 'revision': 1, 'action': 'cancel', 'reason': 'free TGT2'})
            tr_cx.usages[TGT_SID] = {'total': 49999, 'input': 49999, 'cached_input': 0, 'output': 0}
            mods['observe'].observe_session(st_upd, tr_cx, TGT_SID, 'codex', 9999999999.0)
            sup_cli_mod.update_task_cli(st_upd, lambda b: tr_cx, {
                'id': 't-pre', 'revision': st_upd.task('t-pre')['revision'],
                'changes': {'target_ids': [TGT2], 'acceptance': [{'text': 'Done 2', 'owner': TGT2}]},
            })
            tr_cx.usages[TGT2] = {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0}
            mods['observe'].observe_session(st_upd, tr_cx, TGT2, 'codex', 9999999999.0)
        finally:
            st_upd.close()
        st, _, ov_raw = _raw_http(srv.actual_port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
        self.assertEqual(st, 200, ov_raw)
        ov_tasks = {t['id']: t for r in json.loads(ov_raw)['result']['supervision']['roots'] for t in r['tasks']}
        self.assertEqual(ov_tasks['t-pre']['spend']['lower_bound'], 50009)

        # Finding 10: pre-imported legacy global websockets in sys.modules is evicted when private venv provides websockets.sync.client
        fake_sp = Path(self.tmp.name) / 'fake-venv-sp'
        (fake_sp / 'websockets' / 'sync').mkdir(parents=True)
        (fake_sp / 'websockets' / '__init__.py').write_text('')
        (fake_sp / 'websockets' / 'sync' / '__init__.py').write_text('')
        (fake_sp / 'websockets' / 'sync' / 'client.py').write_text('def unix_connect(*a, **k): pass\n')
        sup_dir_ws = Path(self.tmp.name) / 'sup-ws-venv'
        sup_dir_ws.mkdir(mode=0o700)
        fake_global = types.ModuleType('websockets')
        fake_global.__file__ = '/nonexistent/old/websockets/__init__.py'
        with mock.patch('sys.path', list(sys.path)), mock.patch.dict(sys.modules, {'websockets': fake_global}):
            with mock.patch.object(mods['runtime'], 'site_packages_dir', return_value=str(fake_sp)):
                with mock.patch.object(mods['scheduler'], 'native_transport', return_value=tr_cx):
                    out_ws = dash_data.launch_supervision(
                        {
                            'state_dir': str(sup_dir_ws),
                            'mandate_text': 'Test venv precedence.',
                            'binding': {'id': 'b-ws', 'supervisor': {'runtime': 'codex', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                            'task': {'id': 't-ws', 'mode': 'observation', 'target_ids': [TGT_SID], 'instruction': 'Obs', 'scope': 'Repo', 'acceptance': [{'text': 'Ok'}]},
                            'dry_run': True,
                        },
                        env=srv.state.env,
                    )
                    self.assertTrue(out_ws['dry_run'])
                    self.assertIn(str(fake_sp), sys.modules['websockets'].__file__)
        for k in [m for m in list(sys.modules) if m == 'websockets' or m.startswith('websockets.')]:
            if str(fake_sp) in (getattr(sys.modules[k], '__file__', None) or ''):
                sys.modules.pop(k, None)

        # Finding 11a: overview() degrades per-section across recall, board, and supervision on HTTP GET /api/overview
        bad_mem = Path(self.tmp.name) / 'sym-mem'
        bad_mem.symlink_to('/tmp')
        with mock.patch.dict(srv.state.env, {'PA2S_MEMORY_HOME': str(bad_mem)}):
            st, _, deg_raw = _raw_http(srv.actual_port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
        self.assertEqual(st, 200, deg_raw)
        deg = json.loads(deg_raw)['result']
        self.assertIn('error', deg['recall'])
        self.assertEqual(deg['board']['total_entries'], 1)
        self.assertEqual(len(deg['supervision']['roots']), 1)

        bad_board_dir = Path(self.tmp.name) / 'bad-board-dir'
        bad_board_dir.mkdir(mode=0o700)
        (bad_board_dir / 'board.sqlite3').symlink_to('/tmp/nonexistent-board.sqlite3')
        srv_bad_board = self._start_threaded_server(supervision_state_dirs=[str(sup_dir)], board_home=bad_board_dir, transport_for=srv.state.transport_for)
        st, _, deg_b_raw = _raw_http(srv_bad_board.actual_port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv_bad_board.state.auth_token}'})
        self.assertEqual(st, 200, deg_b_raw)
        self.assertIn('error', json.loads(deg_b_raw)['result']['board'])

        with mock.patch.object(dash_data, 'read_supervision', side_effect=dash_data.DashboardError('sup unavailable')):
            st, _, deg_s_raw = _raw_http(srv.actual_port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
        self.assertEqual(st, 200, deg_s_raw)
        self.assertEqual(json.loads(deg_s_raw)['result']['supervision']['error'], 'sup unavailable')

        # Finding 11b: real node execution of APP_JS renders request.item, request.cites, completed, questions, positions, and section errors
        fake_overview = {
            'client_coverage': {'note': 'coverage'},
            'trust_boundary': 'loopback',
            'recall': {'projects': [], 'error': 'Recall symlink refused'},
            'board': {'exists': False, 'active_claims': [], 'active_holds': [], 'active_vetoes': [], 'open_questions': [], 'recent_entries': []},
            'supervision': {
                'roots': [{
                    'state_dir': str(sup_dir),
                    'schema_version': 3,
                    'tasks': [],
                    'open_parks': [{
                        'id': 'p1', 'state_dir': str(sup_dir), 'task_id': 't1', 'status': 'parked', 'reason': 'ask-first',
                        'request': {
                            'completed': 'Blocked waiting for choice',
                            'item': 'make a payment',
                            'cites': ['op-abc123'],
                            'questions': [{'matter': 'Proceed with charge?', 'options': ['Yes', 'Defer', 'No'], 'recommendation': 'Defer'}],
                        },
                        'positions': ['challenge note 1'],
                    }],
                }],
            },
        }
        rendered = self._render_overview(fake_overview)
        self.assertIn('Recall unavailable: Recall symlink refused', rendered['recall'])
        for expected in ('Blocked waiting for choice', 'Ask-first item: make a payment', 'Cites: op-abc123', 'Proceed with charge?', 'Recommendation: Defer', 'challenge note 1'):
            self.assertIn(expected, rendered['supervision'])

    def test_v9161_m4_prevalidation_rollback_json_and_allowance(self):
        sup_mod = dash_data._load_supervision_package()
        SupStore = sup_mod['store'].Store
        sup_dir = self.xdg_state / 'pa2s/supervision'
        # 2. Late post-cron failure on preexisting binding (was_active=True, cron_changed=True) rolls back cron cleanly
        pre_store = SupStore(sup_dir)
        try:
            pre_store.bind({'id': 'b-pre', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
        finally:
            pre_store.close()

        class FakeCron:
            def __init__(self, state_dir, interp):
                self.applied = []
                self.installed = False

            def read(self):
                return ''

            def block(self):
                return '# pa2s'

            def apply(self, enable, dry_run=False, **kwargs):
                self.applied.append((enable, bool(dry_run)))
                if not dry_run:
                    self.installed = bool(enable)
                return {'changed': True, 'crontab': '# pa2s' if enable else ''}

        fake_cron_instances = []

        def make_fake_cron(*args, **kwargs):
            fc = FakeCron(*args, **kwargs)
            fake_cron_instances.append(fc)
            return fc

        t_ok = FakeTransport('claude', {
            SUP_SID: {'meta': {'id': SUP_SID, 'status': 'idle', 'canAcceptDirectInput': True}, 'obs': {'usage': {'total': 100, 'input': 100, 'cached_input': 0, 'output': 0}, 'allowance': {'used_percent': 10, 'resets_at': 9999999999, 'at': 10.0}}},
            TGT_SID: {'meta': {'id': TGT_SID, 'status': 'idle', 'canAcceptDirectInput': True}, 'obs': {'usage': {'total': 200, 'input': 200, 'cached_input': 0, 'output': 0}, 'allowance': {'used_percent': 20, 'resets_at': 9999999999, 'at': 10.0}}},
        })
        real_record = SupStore.record_dashboard_mandate_message

        def fail_real_store(store_self, body):
            if Path(store_self.root) == sup_dir:
                raise RuntimeError('late failure')
            return real_record(store_self, body)

        with mock.patch.object(SupStore, 'record_dashboard_mandate_message', autospec=True, side_effect=fail_real_store):
            with self.assertRaisesRegex(RuntimeError, 'late failure'):
                dash_data.launch_supervision({
                    'state_dir': str(sup_dir),
                    'binding': {'id': 'b-pre', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                    'task': {
                        'id': 't-late', 'mode': 'completion', 'target_ids': [TGT_SID],
                        'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                        'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000}},
                    },
                    'mandate_text': '1000 tokens',
                    'activate_cron': True,
                    'codex_path': '/bin/true',
                    'claude_path': '/bin/true',
                }, transport_for=lambda rt: t_ok, cron_factory=make_fake_cron, env=os.environ)
        self.assertEqual(len(fake_cron_instances), 1)
        self.assertEqual(fake_cron_instances[0].applied[-2:], [(True, False), (False, False)])

        # 3. Read-only allowance_percent spend with missing allowance returns value=None + unknown + lower_bound
        alw_dir = Path(self.tmp.name) / 'alw-ro-sup'
        alw_store = SupStore(alw_dir)
        try:
            alw_store.bind({'id': 'b-alw', 'supervisor': {'runtime': 'codex', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            m_alw = alw_store.record_dashboard_mandate_message('10 allowance percent')
            init_sup = json.dumps({'usage': {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0}, 'allowance': {'used_percent': 10, 'resets_at': 9999999999, 'at': 10.0}, 'unknown': []})
            with alw_store.transaction():
                alw_store.conn.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)", (SUP_SID, 'codex', init_sup, None, 10.0, None))
                alw_store.conn.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)", (TGT_SID, 'codex', init_sup, None, 10.0, None))
            alw_task = alw_store.create_task({
                'id': 't-ro-alw', 'supervisor_id': 'b-alw', 'mode': 'observation', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Obs', 'scope': 'Repo', 'acceptance': [{'text': 'Obs'}],
                'statements': [m_alw['ref']],
                'limits': {'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10, 'cites': [m_alw['ref']]}},
            }, baseline={
                SUP_SID: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0},
                TGT_SID: {'total': 0, 'input': 0, 'cached_input': 0, 'output': 0},
            })
            with alw_store.transaction():
                alw_store._state(alw_task['id'], allowance={'base': 10, 'last': 12.5, 'resets_at': 9999999999, 'carried': 0, 'readable': True})
                alw_store.conn.execute(
                    "INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)",
                    (TGT_SID, 'codex', json.dumps({'usage': {'total': 50, 'input': 50, 'cached_input': 0, 'output': 0}, 'unknown': []}), None, 20.0, 20.0),
                )
        finally:
            alw_store.close()
        ro_alw = dash_data._read_supervision_root(alw_dir)
        ro_alw_spend = ro_alw['tasks'][0]['spend']
        self.assertIsNone(ro_alw_spend['value'])
        self.assertIn(TGT_SID, ro_alw_spend['unknown'])
        self.assertEqual(ro_alw_spend['lower_bound'], 2.5)

        # 4. Corrupt tasks.payload JSON degrades supervision root while keeping overview HTTP 200 and recall/board healthy + APP_JS Root unavailable
        bad_json_sup = Path(self.tmp.name) / 'corrupt-json-sup'
        bad_store = SupStore(bad_json_sup)
        try:
            bad_store.bind({'id': 'b-bad', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
            m_bad = bad_store.record_dashboard_mandate_message('1000 tokens')
            bad_store.create_task({
                'id': 't-bad', 'supervisor_id': 'b-bad', 'mode': 'observation', 'target_ids': [TGT_SID],
                'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                'instruction': 'Obs', 'scope': 'Repo', 'acceptance': [{'text': 'Obs'}],
                'statements': [m_bad['ref']],
            })
            with bad_store.transaction():
                bad_store.conn.execute("UPDATE tasks SET payload='{broken-json' WHERE id='t-bad'")
        finally:
            bad_store.close()

        board_dir = Path(self.tmp.name) / 'healthy-board'
        with _board_mod.BoardStore(board_dir) as bstore:
            bstore.veto(str(self.tmp.name), 'codex', TGT_SID, 'Board stays healthy')

        srv = self._start_threaded_server(board_home=board_dir, supervision_state_dirs=[bad_json_sup])
        st, _, ov_raw = _raw_http(srv.actual_port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
        self.assertEqual(st, 200, ov_raw)
        ov = json.loads(ov_raw)['result']
        self.assertEqual(len(ov['board']['active_vetoes']), 1)
        bad_roots = [r for r in ov['supervision']['roots'] if Path(r['state_dir']).resolve() == bad_json_sup.resolve()]
        self.assertEqual(len(bad_roots), 1)
        self.assertIn('error', bad_roots[0])

        self.assertIn('Root unavailable:', self._render_overview(ov)['supervision'])

    def test_v9161_m4_p1_remediation(self):
        sup_mod = dash_data._load_supervision_package()
        SupStore = sup_mod['store'].Store
        sup_dir = self.xdg_state / 'pa2s/supervision'

        # 2. P1 Finding 5: Cron modifying pre-existing crontab restores exact previous crontab on late failure; failing restore surfaces DashboardError
        prior_crontab = '# keep unrelated line\n0 * * * * /bin/echo keep\n# mrcall-ai-kit:supervision:old:start\n* * * * * /bin/old\n# mrcall-ai-kit:supervision:old:end\n'

        class RestorableFakeCron:
            def __init__(self, state_dir, interp):
                self.crontab = prior_crontab
                self.restored_with = None
                self.fail_restore = False

            def apply(self, enable, dry_run=False, **kwargs):
                new_cron = prior_crontab + '# updated\n'
                if not dry_run:
                    self.crontab = new_cron
                return {'enabled': enable, 'changed': True, 'dry_run': dry_run, 'crontab': new_cron, 'previous': prior_crontab}

            def restore(self, previous, installed, **kwargs):
                if self.fail_restore:
                    raise sup_mod['store'].StoreError('crontab write failed')
                self.restored_with = previous
                self.crontab = previous
                return {'restored': True, 'crontab': previous}

        cron_holder = []

        def make_restorable(*args, **kwargs):
            fc = RestorableFakeCron(*args, **kwargs)
            cron_holder.append(fc)
            return fc

        t_ok = FakeTransport('claude', {
            SUP_SID: {'meta': {'id': SUP_SID, 'status': 'idle', 'canAcceptDirectInput': True}, 'obs': {'usage': {'total': 100, 'input': 100, 'cached_input': 0, 'output': 0}}},
            TGT_SID: {'meta': {'id': TGT_SID, 'status': 'idle', 'canAcceptDirectInput': True}, 'obs': {'usage': {'total': 200, 'input': 200, 'cached_input': 0, 'output': 0}}},
        })
        real_record = SupStore.record_dashboard_mandate_message

        sup_dir_fail = Path(self.tmp.name) / 'sup-restore-fail'

        def fail_target_store(store_self, body):
            if Path(store_self.root) in (sup_dir, sup_dir_fail):
                raise RuntimeError('late mandate failure')
            return real_record(store_self, body)

        with mock.patch.object(SupStore, 'record_dashboard_mandate_message', autospec=True, side_effect=fail_target_store):
            with self.assertRaisesRegex(RuntimeError, 'late mandate failure'):
                dash_data.launch_supervision({
                    'state_dir': str(sup_dir),
                    'binding': {'id': 'b-restore', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                    'task': {
                        'id': 't-restore', 'mode': 'completion', 'target_ids': [TGT_SID],
                        'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                        'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000}},
                    },
                    'mandate_text': '1000 tokens',
                    'activate_cron': True,
                    'codex_path': '/bin/true',
                    'claude_path': '/bin/true',
                }, transport_for=lambda rt: t_ok, cron_factory=make_restorable, env=os.environ)
        self.assertEqual(cron_holder[0].restored_with, prior_crontab)
        self.assertEqual(cron_holder[0].crontab, prior_crontab)

        def make_failing_restore(*args, **kwargs):
            fc = RestorableFakeCron(*args, **kwargs)
            fc.fail_restore = True
            return fc

        with mock.patch.object(SupStore, 'record_dashboard_mandate_message', autospec=True, side_effect=fail_target_store):
            with self.assertRaisesRegex(dash_data.DashboardError, 'rollback failed'):
                dash_data.launch_supervision({
                    'state_dir': str(sup_dir_fail),
                    'binding': {'id': 'b-restore2', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]},
                    'task': {
                        'id': 't-restore2', 'mode': 'completion', 'target_ids': [TGT_SID],
                        'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                        'limits': {'spend': {'unit': 'tokens', 'target': 500, 'ceiling': 1000}},
                    },
                    'mandate_text': '1000 tokens',
                    'activate_cron': True,
                    'codex_path': '/bin/true',
                    'claude_path': '/bin/true',
                }, transport_for=lambda rt: t_ok, cron_factory=make_failing_restore, env=os.environ)

        # 3. P1 Finding 6: Non-dict JSON payloads (null, [], {"limits": "bad"}) degrade gracefully on GET /api/overview
        nondict_roots = []
        for idx, raw_payload in enumerate(('null', '[]', '{"limits":"bad"}')):
            nd_dir = Path(self.tmp.name) / f'nd-sup-{idx}'
            nd_store = SupStore(nd_dir)
            try:
                nd_store.bind({'id': f'b-nd-{idx}', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID}, 'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
                m_nd = nd_store.record_dashboard_mandate_message('1000 tokens')
                nd_store.create_task({
                    'id': f't-nd-{idx}', 'supervisor_id': f'b-nd-{idx}', 'mode': 'observation', 'target_ids': [TGT_SID],
                    'operator_channel': {'kind': 'dashboard'}, 'operator_session_id': 'dashboard',
                    'instruction': 'Obs', 'scope': 'Repo', 'acceptance': [{'text': 'Obs'}], 'statements': [m_nd['ref']],
                })
                with nd_store.transaction():
                    nd_store.conn.execute('UPDATE tasks SET payload=? WHERE id=?', (raw_payload, f't-nd-{idx}'))
            finally:
                nd_store.close()
            nondict_roots.append(nd_dir)

        srv = self._start_threaded_server(supervision_state_dirs=nondict_roots)
        st, _, ov_raw = _raw_http(srv.actual_port, 'GET', '/api/overview', headers={'Authorization': f'Bearer {srv.state.auth_token}'})
        self.assertEqual(st, 200, ov_raw)
        ov = json.loads(ov_raw)['result']
        for nd_dir in nondict_roots:
            matched = [r for r in ov['supervision']['roots'] if Path(r['state_dir']).resolve() == nd_dir.resolve()]
            self.assertEqual(len(matched), 1)
            self.assertIn('error', matched[0])

        # 4. APP_JS renders Spend: unknown (lower bound >= ...) when value is null
        ov_ui = {
            'client_coverage': {'note': 'coverage note'},
            'trust_boundary': 'trust note',
            'recall': {'projects': []},
            'board': {'exists': False, 'active_vetoes': [], 'active_claims': [], 'entries': []},
            'supervision': {
                'roots': [{
                    'state_dir': '/tmp/sup-ui',
                    'schema_version': 3,
                    'tasks': [{
                        'id': 't-unk', 'status': 'active', 'runtimes': ['codex'], 'instruction': 'Check unknown spend',
                        'spend': {'unit': 'allowance_percent', 'value': None, 'lower_bound': 3.5, 'ceiling': 10, 'unknown': ['allowance']},
                    }],
                    'open_parks': [],
                }],
                'open_parks': [],
            },
        }
        self.assertIn('Spend: unknown (lower bound >= 3.5) / 10 allowance_percent [allowance]',
                      self._render_overview(ov_ui)['supervision'])

    def test_v9161_overview_and_sections_tolerate_malformed_stored_fields(self):
        # Defect 1 (corrected): a malformed board_project/harness.repo must be VISIBLE - a named error entry
        # the API consumer can see (overview()['project_errors'], naming state_dir and task_id) - not silently
        # dropped from the aggregate, while the task itself and every other section still render.
        #
        # Also checks the other stored JSON fields read on the same overview/section path for the same class
        # of escape (a wrongly typed value raising out of the endpoint instead of degrading): payload.limits,
        # payload.target_ids, payload.acceptance, payload.operator_channel, park.request, counters.state (via
        # an allowance_percent spend limit, the only path that reads it), and a sessions.snapshot row.
        sup_mod = dash_data._load_supervision_package()
        SupStore = sup_mod['store'].Store

        def base_payload(**overrides):
            payload = {
                'mode': 'observation', 'instruction': 'Obs', 'scope': 'Repo', 'target_ids': [TGT_SID],
                'acceptance': [{'text': 'Obs'}], 'operator_channel': {'kind': 'dashboard'},
                'operator_session_id': 'dashboard',
            }
            payload.update(overrides)
            return payload

        def make_root(label, payload, *, park_request=None, counters_state='{}', session_snapshot=None):
            d = Path(self.tmp.name) / f'sup-field-{label}'
            store = SupStore(d)
            try:
                task_id = f't-{label}'
                store.bind({'id': f'b-{label}', 'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
                            'targets': [{'runtime': 'codex', 'session_id': TGT_SID}]})
                with store.transaction():
                    store.conn.execute(
                        'INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (task_id, f'b-{label}', 'active', 1, 1, 0.0, 600, json.dumps(payload), 0.0, 0.0),
                    )
                    store.conn.execute('INSERT INTO counters VALUES(?,?,?,?,?,?,?)', (task_id, 0, 0, 0, 0, 0, counters_state))
                    if park_request is not None:
                        store.conn.execute(
                            'INSERT INTO parks VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (f'p-{label}', task_id, None, 'operator-input', park_request, 'parked', '[]', None, 0.0, None),
                        )
                    if session_snapshot is not None:
                        store.conn.execute(
                            'INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?,?)',
                            (TGT_SID, 'codex', session_snapshot, None, 0.0, None),
                        )
            finally:
                store.close()
            return d

        cases = {}
        for label, bad_value in (('bp-list', ['a', 'b']), ('bp-dict', {'x': 1}), ('bp-int', 7), ('bp-empty', []), ('bp-invalid-path', '~pa2s-missing-user/home')):
            cases[label] = (make_root(label, base_payload(board_project=bad_value)), 'project_error')
        cases['limits'] = (make_root('limits', base_payload(limits='not-an-object')), 'root_error')
        cases['target-ids'] = (make_root('target-ids', base_payload(target_ids=42)), 'root_error')
        cases['acceptance'] = (make_root('acceptance', base_payload(acceptance='not-a-list')), 'healthy')
        cases['op-channel'] = (make_root('op-channel', base_payload(operator_channel=['not', 'an', 'object'])), 'healthy')
        cases['park-request'] = (make_root('park-request', base_payload(), park_request='{broken-json'), 'root_error')
        for label, request in (
            ('questions', {'questions': 7}),
            ('question-null', {'questions': [None]}),
            ('options', {'questions': [{'options': 'bad'}]}),
            ('cites', {'cites': 'bad'}),
        ):
            cases[label] = (make_root(label, base_payload(), park_request=json.dumps(request)), 'root_error')
        cases['allowance-counters-state'] = (
            make_root(
                'allowance-counters-state',
                base_payload(limits={'spend': {'unit': 'allowance_percent', 'target': 5, 'ceiling': 10}}),
                counters_state=json.dumps({'allowance': 'not-an-object'}),
            ),
            'unknown_allowance',
        )
        cases['session-snapshot'] = (
            make_root('session-snapshot', base_payload(), session_snapshot=json.dumps(['not', 'a', 'dict'])),
            'root_error',
        )

        healthy_board = Path(self.tmp.name) / 'healthy-board-fields'
        with _board_mod.BoardStore(healthy_board) as bstore:
            bstore.veto(str(self.tmp.name), 'codex', TGT_SID, 'Board stays healthy during malformed fields')

        srv = self._start_threaded_server(board_home=healthy_board, supervision_state_dirs=[d for d, _ in cases.values()])
        headers = {'Authorization': f'Bearer {srv.state.auth_token}'}

        st, _, ov_raw = _raw_http(srv.actual_port, 'GET', '/api/overview', headers=headers)
        self.assertEqual(st, 200, ov_raw)
        ov = json.loads(ov_raw)['result']
        self.assertEqual(len(ov['board']['active_vetoes']), 1)

        for label, (d, expected) in cases.items():
            with self.subTest(label=label):
                matched = [r for r in ov['supervision']['roots'] if Path(r['state_dir']).resolve() == d.resolve()]
                self.assertEqual(len(matched), 1, label)
                root = matched[0]
                if expected == 'root_error':
                    self.assertIn('error', root, label)
                else:
                    self.assertNotIn('error', root, label)
                    self.assertEqual({t['id'] for t in root['tasks']}, {f't-{label}'}, label)
                    if expected == 'unknown_allowance':
                        spend = root['tasks'][0]['spend']
                        self.assertIsNone(spend['value'])
                        self.assertIsNone(spend['lower_bound'])
                        self.assertCountEqual(spend['unknown'], [SUP_SID, TGT_SID])

        project_errors_by_task = {e['task_id']: e for e in ov['project_errors']}
        for label, (d, expected) in cases.items():
            if expected != 'project_error':
                continue
            self.assertIn(f't-{label}', project_errors_by_task, label)
            entry = project_errors_by_task[f't-{label}']
            self.assertEqual(Path(entry['state_dir']).resolve(), d.resolve(), label)
            self.assertTrue(entry['error'], label)

        # GET /api/supervision?project=... (a per-section read endpoint): the project filter forces
        # canonicalization of the bad board_project, degrading only those roots, never the request.
        st, _, sup_raw = _raw_http(srv.actual_port, 'GET', f'/api/supervision?project={self.tmp.name}', headers=headers)
        self.assertEqual(st, 200, sup_raw)
        sup_result = json.loads(sup_raw)['result']
        for label in ('bp-list', 'bp-dict', 'bp-int'):
            d, _ = cases[label]
            matched = [r for r in sup_result['roots'] if Path(r['state_dir']).resolve() == d.resolve()]
            self.assertEqual(len(matched), 1, label)
            self.assertIn('error', matched[0], label)

    def test_v9161_acceptance_caller_id_rejected_before_any_probe(self):
        # Defect 2: a caller-supplied acceptance id on a brand-new task is a shape the store always rejects
        # (a new task has no ids to reuse yet). The store's own preview_task validation must catch this
        # before any transport probe, in both the preview (dry_run=True) and the launch (dry_run=False) path.
        sup_dir = Path(self.tmp.name) / 'sup-acceptance-id'
        called = []

        class NoProbeTransport:
            timeout = 10

            def metadata(self, sid):
                called.append(('metadata', sid))
                raise AssertionError('metadata must not be probed on a task the store rejects on shape')

            def observe(self, sid, cursor=None, workers_since=None):
                called.append(('observe', sid))
                raise AssertionError('observe must not be probed on a task the store rejects on shape')

        binding = {
            'id': 'b-acceptance-id',
            'supervisor': {'runtime': 'claude', 'session_id': SUP_SID},
            'targets': [{'runtime': 'codex', 'session_id': TGT_SID}],
        }
        task_with_caller_id = {
            'id': 't-acceptance-id', 'mode': 'completion', 'target_ids': [TGT_SID],
            'instruction': 'Work', 'scope': 'Repo',
            'acceptance': [{'id': 'A1', 'text': 'Done', 'owner': TGT_SID}],
            'limits': {'spend': {'unit': 'tokens', 'target': 100, 'ceiling': 200}},
        }

        for dry_run in (True, False):
            with self.assertRaisesRegex(dash_data.DashboardError, 'acceptance id'):
                dash_data.launch_supervision(
                    {
                        'state_dir': str(sup_dir),
                        'binding': binding,
                        'task': task_with_caller_id,
                        'mandate_text': '1000 tokens',
                        'dry_run': dry_run,
                    },
                    transport_for=lambda rt: NoProbeTransport(),
                    env=os.environ,
                )
            self.assertEqual(called, [])
            self.assertFalse((sup_dir / 'state.sqlite3').exists())
        valid = dict(task_with_caller_id, acceptance=[{'text': 'Done', 'owner': TGT_SID}])
        for invalid in (
            {'target_ids': []},
            {'acceptance': [{}]},
            {'acceptance': [None]},
            {'acceptance': [{'text': 'Done', 'owner': '99999999-9999-4999-8999-999999999999'}]},
            {'actor': ''},
            {'next_run_at': -1},
            {'interval_seconds': 2**64},
            {'statements': 1},
            {'target_ids': [TGT_SID, TGT_SID]},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(dash_data.DashboardError) as rejected:
                    dash_data.launch_supervision(
                        dict(state_dir=str(sup_dir), binding=binding, task=valid | invalid, mandate_text='1000 tokens'),
                        transport_for=lambda rt: NoProbeTransport(),
                    )
                if invalid.get('target_ids') == []:
                    self.assertIn('target', str(rejected.exception))
                self.assertEqual(called, [])
                self.assertFalse((sup_dir / 'state.sqlite3').exists())

    def test_runtime_ignores_stale_site_packages_outside_private_environment(self):
        mods = dash_data._load_supervision_package()
        runtime = self.home / 'runtime'
        mods['runtime'].validate(runtime, creating=True)
        venv.EnvBuilder(with_pip=False).create(runtime)
        site = runtime / f'lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages'
        external = self.home / 'external'
        for directory in (site, external):
            pkg = directory / 'websockets'
            (pkg / 'sync').mkdir(parents=True)
            (pkg / '__init__.py').touch()
            (pkg / 'sync/__init__.py').touch()
            (pkg / 'sync/client.py').write_text('def unix_connect(): pass\n')
            metadata = directory / 'websockets-16.1.dist-info'
            metadata.mkdir()
            (metadata / 'METADATA').write_text('Name: websockets\nVersion: 16.1\n')
        stale = runtime / 'lib/python3.0/site-packages'
        stale.parent.mkdir()
        stale.symlink_to(external, target_is_directory=True)
        with mock.patch('sys.path', [str(external), *sys.path]), mock.patch.dict(sys.modules):
            dash_data._prepare_codex_probe(mods['runtime'], runtime, mods)
            self.assertTrue(Path(sys.modules['websockets'].__file__).is_relative_to(site))
        site.rename(runtime / 'saved-site')
        site.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(dash_data.DashboardError, 'runtime.py.*setup'):
            dash_data._prepare_codex_probe(mods['runtime'], runtime, mods)

    def test_preview_and_launch_refuse_unmeasurable_or_unserializable_tasks_before_probes(self):
        root = self.home / 'sup'
        transport = mock.Mock()
        transport.metadata.side_effect = lambda sid: {'id': sid, 'canAcceptDirectInput': True}
        transport.observe.return_value = {'usage': {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0}}
        srv = self._start_threaded_server(supervision_state_dirs=[root], transport_for=lambda rt: transport)
        binding = {'id': 'binding', 'runtime': 'claude', 'session_id': SUP_SID, 'target_ids': [TGT_SID]}
        task = {'id': 'task', 'mode': 'completion', 'target_ids': [TGT_SID],
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'limits': {'spend': {'unit': 'tokens', 'target': 1, 'ceiling': 2}}}
        for action in ('preview', 'launch'):
            for invalid in (
                {'limits': {'spend': {'unit': 'allowance_percent', 'target': 1, 'ceiling': 2}}},
                {'harness': {'repo': str(ROOT), 'git_dir': str(ROOT / '.git'), 'task_id': 'task', 'custom': float('inf')}},
                {'actor': '\ud800'},
                {'operator_session_id': ['x']},
            ):
                with self.subTest(action=action, invalid=invalid):
                    transport.reset_mock()
                    payload = dict(state_dir=str(root), binding=binding, task=task | invalid, mandate_text='Work')
                    status, _, response = _raw_http(
                        srv.actual_port, 'POST', '/api/supervision/' + action,
                        headers={'Authorization': f'Bearer {srv.state.auth_token}'},
                        body=json.dumps(payload).replace('Infinity', '1e999'),
                    )
                    self.assertEqual(status, 400, response)
                    transport.metadata.assert_not_called()
                    transport.observe.assert_not_called()
                    self.assertFalse(root.exists())

    def test_overlapping_launch_is_refused_before_it_can_share_a_binding(self):
        mods = dash_data._load_supervision_package()
        root = self.home / 'sup'
        transport = FakeTransport('claude', {
            sid: {'meta': {'id': sid, 'canAcceptDirectInput': True},
                  'obs': {'usage': {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0}}}
            for sid in (SUP_SID, TGT_SID)
        })
        srv = self._start_threaded_server(supervision_state_dirs=[root], transport_for=lambda rt: transport)
        binding = {'id': 'binding', 'runtime': 'claude', 'session_id': SUP_SID, 'target_ids': [TGT_SID]}
        task = {'id': 'task', 'mode': 'completion', 'target_ids': [TGT_SID],
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'limits': {'spend': {'unit': 'tokens', 'target': 1, 'ceiling': 2}}}
        payload = dict(state_dir=str(root), binding=binding, task=task, mandate_text='Work')

        def launch():
            return _raw_http(srv.actual_port, 'POST', '/api/supervision/launch',
                             headers={'Authorization': f'Bearer {srv.state.auth_token}'}, body=json.dumps(payload))

        baseline = mods['observe'].baseline
        nested = []

        def overlap(store, *args, **kwargs):
            if store.root == root and not nested:
                nested.append(None)
                nested[0] = launch()
            return baseline(store, *args, **kwargs)

        with mock.patch.object(mods['observe'], 'baseline', overlap):
            status, _, response = launch()
        self.assertEqual(status, 200, response)
        self.assertEqual(nested[0][0], 400)
        self.assertIn('another dashboard launch', nested[0][2])
        store = mods['store'].Store(root)
        try:
            self.assertEqual(store.binding('binding')['status'], 'active')
            self.assertEqual(store.task('task')['status'], 'active')
            self.assertEqual(store.ledger().holder(TGT_SID)['task_id'], 'task')
        finally:
            store.close()

        store = mods['store'].Store(root)
        try:
            store.detach({'id': 'binding', 'reason': 'prepare CLI race'})
        finally:
            store.close()
        task['id'] = 'contested'
        cron = mock.Mock()
        cron.apply.return_value = {'changed': True, 'previous': 'keep'}

        def cli_wins(store, *args, **kwargs):
            if store.root == root and not nested:
                nested.append(True)
                other = mods['store'].Store(root)
                try:
                    ref = other.record_dashboard_mandate_message('Work')['ref']
                    spec = dash_data._prepare_task_spec(task, 'binding', ref)
                    mods['cli'].create_task(other, lambda b: transport, spec)
                finally:
                    other.close()
            return baseline(store, *args, **kwargs)

        nested.clear()
        with mock.patch.object(mods['observe'], 'baseline', cli_wins):
            with self.assertRaisesRegex(dash_data.DashboardError, 'binding retained'):
                dash_data.launch_supervision(dict(payload, activate_cron=True, claude_path='/bin/true'),
                                             transport_for=lambda rt: transport, cron_factory=lambda *_: cron)
        cron.restore.assert_not_called()
        store = mods['store'].Store(root)
        try:
            self.assertEqual(store.binding('binding')['status'], 'active')
            self.assertEqual(store.task('contested')['status'], 'active')
            self.assertEqual(store.ledger().holder(TGT_SID)['task_id'], 'contested')
        finally:
            store.close()

    def test_launch_serializes_cli_cron_changes_through_rollback(self):
        mods = dash_data._load_supervision_package()
        root = self.home / 'launch'
        other = mods['store'].Store(self.home / 'cli')
        self.addCleanup(other.close)
        binding = {'id': 'binding', 'runtime': 'codex', 'session_id': SUP_SID, 'target_ids': [TGT_SID]}
        task = {'id': 'task', 'mode': 'completion', 'target_ids': [TGT_SID],
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'limits': {'spend': {'unit': 'tokens', 'target': 1, 'ceiling': 2}}}
        transport = FakeTransport('codex', {
            sid: {'meta': {'id': sid, 'canAcceptDirectInput': True},
                  'obs': {'usage': {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0}}}
            for sid in (SUP_SID, TGT_SID)
        })
        original = '0 * * * * /bin/true\n'
        content = original

        attempts = []
        competing = dict(binding, id='other', session_id=NON_ROOT_SID, target_ids=[])

        def compete(store, candidate, phase):
            with self.assertRaisesRegex(mods['store'].StoreError, 'in progress'):
                mods['cron'].activate(store, transport, competing, cron=candidate)
            attempts.append(phase)

        def runner(args, **kwargs):
            nonlocal content
            if args == ['crontab', '-']:
                if kwargs['input'] == original:
                    compete(other, other_cron, 'rollback write')
                content = kwargs['input']
            return subprocess.CompletedProcess(args, 0, content, '')

        cron = mods['cron'].Cron(root, runner=runner)
        other_cron = mods['cron'].Cron(other.root, runner=runner)
        baseline = mods['observe'].baseline
        transport.sessions[NON_ROOT_SID] = {'meta': {'id': NON_ROOT_SID, 'canAcceptDirectInput': True}}

        def overlap(store, *args, **kwargs):
            if store.root != root:
                return baseline(store, *args, **kwargs)
            self.assertEqual(cron.render(content, True), content)
            compete(store, cron, 'same root')
            compete(other, other_cron, 'other root')
            return {}

        with mock.patch.object(mods['observe'], 'baseline', overlap):
            with self.assertRaisesRegex(dash_data.DashboardError, 'token counter'):
                dash_data.launch_supervision(
                    dict(state_dir=str(root), binding=binding, task=task, mandate_text='Work', activate_cron=True),
                    transport_for=lambda rt: transport, cron_factory=lambda *_: cron,
                )
        self.assertEqual(attempts, ['same root', 'other root', 'rollback write'])
        self.assertEqual(content, original)
        self.assertEqual(other.status()['bindings'], [])
        mods['cron'].activate(other, transport, competing, cron=other_cron)
        self.assertEqual(content, other_cron.render(original, True))
        self.assertEqual(other.binding('other')['status'], 'active')

    def test_launch_distinguishes_ledger_cleanup_from_creation_failure(self):
        mods = dash_data._load_supervision_package()
        Store = mods['store'].Store
        Ledger = mods['ledger'].Ledger
        binding = {'id': 'binding', 'runtime': 'codex', 'session_id': SUP_SID, 'target_ids': [TGT_SID]}
        task = {'id': 'task', 'mode': 'completion', 'target_ids': [TGT_SID],
                'instruction': 'Work', 'scope': 'Repo', 'acceptance': [{'text': 'Done', 'owner': TGT_SID}],
                'limits': {'spend': {'unit': 'tokens', 'target': 100, 'ceiling': 200}}}
        transport = FakeTransport('codex', {
            sid: {'meta': {'id': sid, 'canAcceptDirectInput': True},
                  'obs': {'usage': {'total': 10, 'input': 10, 'cached_input': 0, 'output': 0}}}
            for sid in (SUP_SID, TGT_SID)
        })
        for existing in (False, True):
            for fault in ('creation', 'cleanup', 'render', 'both'):
                with self.subTest(existing=existing, fault=fault):
                    root = self.home / f'{existing}-{fault}'
                    ledger = root.parent / (root.name + '-ledger') / 'ledger.sqlite3'
                    env = dict(os.environ, PA2S_SUPERVISION_LEDGER=str(ledger))
                    if existing:
                        store = Store(root, ledger_path=ledger)
                        try:
                            store.bind(binding)
                            store.ledger()
                        finally:
                            store.close()
                    cron = mock.Mock()
                    cron.apply.return_value = {'changed': True, 'previous': 'keep'}
                    request = dict(binding=binding, task=task, state_dir=str(root), activate_cron=True,
                                   mandate_text='200 tokens', codex_path='/bin/true')
                    options = dict(transport_for=lambda rt: transport, cron_factory=lambda *_: cron, env=env)
                    preview = dash_data.launch_supervision(dict(request, dry_run=True), **options)
                    self.assertTrue(preview['dry_run'])
                    cron.apply.assert_not_called()
                    if existing:
                        store = Store(root)
                        try:
                            self.assertEqual(store.meta('ledger_path'), str(ledger))
                            self.assertIsNone(store.ledger().holder(TGT_SID))
                            self.assertEqual(store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 0)
                        finally:
                            store.close()
                    else:
                        self.assertFalse(ledger.exists())
                        self.assertFalse(root.exists())
                    method = '_confirm_claims_still_held' if fault == 'creation' else '_delete_stale_claims'
                    original = getattr(Ledger, method)
                    shown = mods['cli'].shown

                    def inject(instance, state_root, claims):
                        if state_root == str(root) and fault != 'render':
                            raise sqlite3.OperationalError('ledger fault')
                        return original(instance, state_root, claims)

                    def render(store, task):
                        if store.root == root and fault in ('render', 'both'):
                            raise RuntimeError('render fault')
                        return shown(store, task)

                    with mock.patch.object(Ledger, method, inject), mock.patch.object(mods['cli'], 'shown', render):
                        if fault == 'creation':
                            with self.assertRaisesRegex(dash_data.DashboardError, 'ledger fault'):
                                dash_data.launch_supervision(request, **options)
                            cron.restore.assert_called_once_with('keep', None, _lock=mock.ANY)
                        else:
                            result = dash_data.launch_supervision(request, **options)
                            self.assertTrue(result['committed'])
                            self.assertEqual(result['task']['id'], 'task')
                            if fault != 'render':
                                self.assertIn('ledger fault', result['ledger_problems'][0])
                            if fault != 'cleanup':
                                self.assertEqual(result['authority_error'], 'render fault')
                            cron.restore.assert_not_called()
                    store = Store(root)
                    try:
                        self.assertEqual(store.binding('binding')['status'],
                                         'detached' if fault == 'creation' and not existing else 'active')
                        if fault == 'creation':
                            self.assertEqual(store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 0)
                        else:
                            self.assertEqual(store.task('task')['status'], 'active')
                            self.assertEqual(store.ledger().holder(TGT_SID)['task_id'], 'task')
                            with self.assertRaisesRegex(dash_data.DashboardError, 'one completion task per target'):
                                dash_data.launch_supervision(dict(request, dry_run=True, task=dict(task, id='other')), **options)
                    finally:
                        store.close()

    def test_v9161_ui_renders_project_errors_list(self):
        # M4 Finding 8: overview()['project_errors'] must be visible in the UI (via textContent only,
        # never innerHTML), and the container renders nothing - not even a placeholder - when the list
        # is empty or absent.
        base_ov = {
            'client_coverage': {'note': 'coverage note'},
            'trust_boundary': 'trust note',
            'recall': {'projects': []},
            'board': {'exists': False, 'active_claims': [], 'active_holds': [], 'active_vetoes': [], 'open_questions': [], 'recent_entries': []},
            'supervision': {'roots': [], 'open_parks': []},
        }

        with_errors = dict(base_ov, project_errors=[
            {'state_dir': '/tmp/sup-badproj', 'task_id': 't-badproj', 'error': 'project must be a string, got list'},
        ])
        out = self._render_overview(with_errors)['errors']
        self.assertIn('/tmp/sup-badproj', out)
        self.assertIn('t-badproj', out)
        self.assertIn('project must be a string, got list', out)

        self.assertEqual(self._render_overview(dict(base_ov, project_errors=[]))['errors'].strip(), '')
        self.assertEqual(self._render_overview(base_ov)['errors'].strip(), '')

    def test_board_router_ro_projection_secret_redaction_pa2s_precedence_and_zero_sidecars(self):
        # 1. PA2S_BOARD_HOME and PA2S_HOME take precedence over legacy MRCALL_KIT_* vars
        env_prec = {
            'PA2S_BOARD_HOME': str(Path(self.tmp.name) / 'pa2s-b'),
            'MRCALL_KIT_BOARD_HOME': str(Path(self.tmp.name) / 'legacy-b'),
            'PA2S_HOME': str(Path(self.tmp.name) / 'pa2s-kit'),
            'MRCALL_KIT_HOME': str(Path(self.tmp.name) / 'legacy-kit'),
        }
        self.assertEqual(str(dash_data.default_board_home(env_prec)), str(Path(self.tmp.name) / 'pa2s-b'))
        self.assertEqual(str(dash_data._kit_roots(env_prec)[0]), str(Path(self.tmp.name) / 'pa2s-kit'))

        # 2. Populate board.sqlite3 + router.sqlite3 with private endpoint secrets and a delivery row
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from shared.board.router_store import RouterStore

        bhome = Path(self.tmp.name) / 'router-ro-board'
        csrf_secret = 'agy-csrf-never-leak-dashboard'
        oc_secret = 'opencode-pw-never-leak-dashboard'
        with _board_mod.BoardStore(bhome) as bstore:
            ent = bstore.question(str(self.tmp.name), 'codex', TGT_SID, 'Check dashboard router read',
                                  target_runtime='agy', target_session_id='agy-1')
        with RouterStore(bhome) as rstore:
            rstore.set_cursor(ent['sequence'])
            rstore.upsert_presence(
                'agy', 'agy-1', str(self.tmp.name),
                endpoint={'kind': 'agy_ls', 'ls_address': '127.0.0.1:43210', 'csrf_token': csrf_secret},
                spend_baseline={'unit': 'tokens', 'tokens': 123, 'at': 1.0},
            )
            rstore.upsert_presence(
                'opencode', 'oc-1', str(self.tmp.name),
                endpoint={'kind': 'opencode_http', 'url': 'http://127.0.0.1:4096', 'password': oc_secret},
            )
            rstore.claim_delivery(
                ent['id'], ent['sequence'], str(self.tmp.name),
                'codex', TGT_SID, 'agy', 'agy-1', via='inline', state='delivered',
            )
            rstore.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')

        # Ensure both DBs are quiescent (zero -wal/-shm sidecars)
        for db_name in ('board.sqlite3', 'router.sqlite3'):
            for suffix in ('-wal', '-shm'):
                (bhome / f'{db_name}{suffix}').unlink(missing_ok=True)

        srv = self._start_threaded_server(board_home=bhome)
        port = srv.actual_port
        auth = {'Authorization': f'Bearer {srv.state.auth_token}'}
        for path in ('/api/board', '/api/overview'):
            st, _, raw = _raw_http(port, 'GET', path, headers=auth)
            self.assertEqual(st, 200, raw)
            self.assertNotIn(csrf_secret, raw)
            self.assertNotIn(oc_secret, raw)
            payload = json.loads(raw)['result']
            board_obj = payload['board'] if path == '/api/overview' else payload
            self.assertTrue(board_obj['router_exists'])
            self.assertEqual(board_obj['router_cursor'], ent['sequence'])
            self.assertEqual(board_obj['router']['running'], False)
            self.assertEqual(len(board_obj['presence']), 2)
            agy_pres = next(p for p in board_obj['presence'] if p['runtime'] == 'agy')
            self.assertTrue(agy_pres['has_endpoint'])
            self.assertEqual(agy_pres['endpoint_kind'], 'agy_ls')
            self.assertTrue(agy_pres['has_spend_baseline'])
            self.assertEqual(len(board_obj['recent_deliveries']), 1)
            self.assertEqual(board_obj['recent_deliveries'][0]['state'], 'delivered')

        # Zero WAL/SHM sidecars created on quiescent DBs
        for db_name in ('board.sqlite3', 'router.sqlite3'):
            for suffix in ('-wal', '-shm'):
                self.assertFalse((bhome / f'{db_name}{suffix}').exists(), f'sidecar created for {db_name}{suffix}')


if __name__ == '__main__':
    unittest.main()
