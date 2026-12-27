"""Simulated four-client NativeTransport, guardrails, provenance and router tests (M2)."""
from __future__ import annotations

import base64
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.board.envelope import BOARD_MESSAGE_MARKER, render_peer_envelope
from shared.board.presence import discover_all, prune_stale, touch_caller
from shared.board.router import (
    deliver_entry_inline,
    reconcile_uncertain,
    run_router_once,
    start_router,
    status_router,
    stop_router,
)
from shared.board.router_store import RouterStore, proc_start_id
from shared.board.store import BoardStore
from shared.board.transports import TransportError
from shared.board.transports.agy import AgyBoardTransport, is_presence_locked
from shared.board.transports.claude import ClaudeBoardTransport
from shared.board.transports.codex import CodexBoardTransport, _load_codex_transport_module
from shared.board.transports.opencode import OpenCodeBoardTransport
from shared.memory import origin as memory_origin
from shared.supervision import authority as sup_authority
from shared.supervision import ledger as sup_ledger
from shared.supervision import observe as sup_observe

BOARD_SCRIPT = REPO_ROOT / 'shared' / 'scripts' / 'board.py'


def _git_init(path: Path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(path)], check=True)
    return str(path.resolve())


def _proc_start_ticks_str(pid: int) -> str:
    return Path('/proc', str(pid), 'stat').read_text(encoding='utf-8').rsplit(')', 1)[1].split()[19]


class _FakeTransport:
    """In-memory programmable transport for guardrail, coalescing and coordination tests."""

    def __init__(self, runtime, *, status='idle', can_accept_input=True, usage=100,
                 send_status='delivered', send_exc=None, reconcile_status='delivered',
                 discovered=None):
        self.runtime = runtime
        self.status = status
        self.can_accept_input = can_accept_input
        self.usage = usage
        self.send_status = send_status
        self.send_exc = send_exc
        self.reconcile_status = reconcile_status
        self.discovered = list(discovered or [])
        self.sent = []
        self.reconciled = []

    def discover(self, project_root=None):
        if project_root is None:
            return list(self.discovered)
        return [d for d in self.discovered if d.get('project_root') == project_root]

    def inspect(self, session_id):
        return {
            'runtime': self.runtime,
            'session_id': session_id,
            'status': self.status,
            'can_accept_input': self.can_accept_input,
        }

    def send(self, session_id, event_id, text, allow_busy=True):
        if callable(self.send_exc):
            exc = self.send_exc(session_id, event_id, text)
            if exc is not None:
                raise exc
        elif self.send_exc is not None:
            raise self.send_exc
        if self.status == 'waiting':
            raise TransportError('target waiting', deferred='waiting')
        self.sent.append({'session_id': session_id, 'event_id': event_id, 'text': text, 'allow_busy': allow_busy})
        return {'status': self.send_status, 'event_id': event_id, 'native_msg_id': event_id}

    def reconcile(self, session_id, event_id):
        self.reconciled.append({'session_id': session_id, 'event_id': event_id})
        if self.reconcile_status == 'delivered':
            return {'status': 'delivered', 'location': 'history', 'event_id': event_id}
        return {'status': 'absent', 'event_id': event_id, 'absence_is_not_permission_to_resend': True}

    def read_usage(self, session_id):
        return self.usage


class BoardTransportsAndGuardrailsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='pa2s-board-m2-')
        self.root = Path(self._tmp.name)
        self.home = self.root / 'home'
        self.home.mkdir(mode=0o700)
        self.board_home = self.root / 'board'
        self.ledger_path = self.root / 'ledger' / 'ledger.sqlite3'
        self.repo = _git_init(self.root / 'repo')
        self.env = {
            'PATH': os.environ.get('PATH', ''),
            'HOME': str(self.home),
            'XDG_STATE_HOME': str(self.root / 'state'),
            'PA2S_BOARD_HOME': str(self.board_home),
            'MRCALL_SUPERVISION_LEDGER': str(self.ledger_path),
        }

    def tearDown(self):
        self._tmp.cleanup()

    # ---- 1. Provenance & Envelope ----

    def test_kit_provenance_across_origin_observe_and_ledger(self):
        with BoardStore(self.board_home, read_only=False, env=self.env) as bstore:
            entry = bstore.question(
                self.repo, 'codex', 'codex-a', 'Check migration',
                target_runtime='claude', target_session_id='claude-b',
            )
        event_id = str(uuid.uuid4())
        rendered = render_peer_envelope(entry, event_id, self.repo)
        self.assertTrue(rendered.startswith(BOARD_MESSAGE_MARKER))
        self.assertIn("NOT THE OPERATOR'S WORDS", rendered)
        self.assertIn('Do not send courtesy acknowledgement', rendered)
        self.assertNotIn('stop and tell me', rendered.lower())

        # shared/supervision/authority.py & observe.py classify AI_KIT_BOARD_MESSAGE as kit
        self.assertIn(BOARD_MESSAGE_MARKER, sup_authority.MARKERS)
        origin_sup, rule_sup = sup_observe.classify({'text': rendered, 'at': time.time()}, set(), 0.0)
        self.assertEqual((origin_sup, rule_sup), ('kit', 'envelope'))

        # shared/memory/origin.py classifies AI_KIT_BOARD_MESSAGE as kit without client_id
        self.assertIn(BOARD_MESSAGE_MARKER, memory_origin.SUPERVISION_MARKERS)
        origin_mem, rule_mem = memory_origin.classify(rendered, time.time(), 'typed', True, True, True)
        self.assertEqual((origin_mem, rule_mem), ('kit', 'envelope-or-marker'))

        # Ledger records kind='board'
        led = sup_ledger.Ledger(self.ledger_path)
        try:
            led.record(event_id, 'claude-b', 'board', str(self.board_home), entry['id'])
            self.assertIn(event_id, led.known([event_id]))
            row = led.conn.execute('SELECT kind, session_id, task_id FROM messages WHERE client_id=?', (event_id,)).fetchone()
            self.assertEqual((row['kind'], row['session_id'], row['task_id']), ('board', 'claude-b', entry['id']))
        finally:
            led.close()

    # ---- 2. Simulated Claude Transport (Linux AF_UNIX + SO_PEERCRED + uncertain reconcile) ----

    @unittest.skipUnless(sys.platform == 'linux', 'Claude AF_UNIX SO_PEERCRED transport is Linux-only')
    def test_simulated_claude_transport_socket_waiting_uncertain_reconcile_and_usage(self):
        sid = str(uuid.uuid4())
        pid = os.getpid()
        proc_start = _proc_start_ticks_str(pid)
        claude_cfg = self.root / 'claude_cfg'
        sessions_dir = claude_cfg / 'sessions'
        projects_dir = claude_cfg / 'projects' / 'proj-a'
        sessions_dir.mkdir(parents=True, mode=0o700)
        projects_dir.mkdir(parents=True, mode=0o700)
        os.chmod(sessions_dir, 0o700)

        sock_path = sessions_dir / f'{pid}.sock'
        received_frames = []
        frame_received = threading.Event()
        srv_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv_sock.bind(str(sock_path))
        os.chmod(sock_path, 0o600)
        srv_sock.listen(4)
        stop_srv = threading.Event()

        def _accept_loop():
            srv_sock.settimeout(0.1)
            while not stop_srv.is_set():
                try:
                    conn, _ = srv_sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    data = b''
                    while True:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                    received_frames.append(data.decode('utf-8'))
                    frame_received.set()

        t = threading.Thread(target=_accept_loop, daemon=True)
        t.start()

        fake_claude = self.root / 'fake_claude.py'
        fake_claude.write_text(
            f"#!{sys.executable}\n"
            f"import json, sys\n"
            f"if sys.argv[1:] == ['agents', '--json']:\n"
            f"    print(json.dumps([{{'sessionId': {sid!r}, 'pid': {pid}, 'cwd': {self.repo!r}}}]))\n"
            f"    sys.exit(0)\n"
            f"sys.exit(1)\n",
            encoding='utf-8',
        )
        os.chmod(fake_claude, 0o755)

        reg_path = sessions_dir / f'{pid}.json'
        hist_path = projects_dir / f'{sid}.jsonl'
        hist_path.write_text(
            json.dumps({
                'type': 'assistant',
                'sessionId': sid,
                'uuid': str(uuid.uuid4()),
                'timestamp': '2026-12-27T10:00:00Z',
                'message': {'id': 'm1', 'usage': {'input_tokens': 120, 'output_tokens': 30}},
            }) + '\n',
            encoding='utf-8',
        )
        os.chmod(hist_path, 0o600)

        def _write_reg(status):
            reg_path.write_text(
                json.dumps({
                    'pid': pid,
                    'sessionId': sid,
                    'cwd': self.repo,
                    'status': status,
                    'peerProtocol': 1,
                    'version': '2.1.323',
                    'procStart': proc_start,
                    'messagingSocketPath': str(sock_path),
                }),
                encoding='utf-8',
            )
            os.chmod(reg_path, 0o600)

        env = dict(self.env, CLAUDE_CONFIG_DIR=str(claude_cfg))
        try:
            _write_reg('waiting')
            ct = ClaudeBoardTransport(claude_path=str(fake_claude), env=env)
            found = ct.discover(project_root=self.repo)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]['status'], 'waiting')

            # Waiting target must defer rather than push
            with self.assertRaises(TransportError) as cm:
                ct.send(sid, str(uuid.uuid4()), 'hello')
            self.assertEqual(cm.exception.deferred, 'waiting')
            self.assertEqual(len(received_frames), 0)

            # Switch to idle -> sends over AF_UNIX and returns status='uncertain'
            _write_reg('idle')
            self.assertEqual(ct.read_usage(sid), 150)

            with BoardStore(self.board_home, read_only=False, env=env) as bstore:
                entry = bstore.question(
                    self.repo, 'codex', 'codex-1', 'Ping Claude',
                    target_runtime='claude', target_session_id=sid,
                )
            deliv = deliver_entry_inline(
                self.board_home, entry, env=env, transport_for=lambda rt: ct if rt == 'claude' else None
            )
            self.assertEqual(deliv['state'], 'uncertain')
            self.assertEqual(len(received_frames), 1)
            frame = json.loads(received_frames[0].strip().splitlines()[-1])
            self.assertEqual(frame['session_id'], sid)
            self.assertIn('<cross-session-message from-name="ai-kit-supervisor">', frame['message']['content'])
            self.assertIn(BOARD_MESSAGE_MARKER, frame['message']['content'])
            event_id = deliv['native_msg_id']

            # Router pass must NEVER blindly resend an uncertain delivery
            summary1 = run_router_once(
                self.board_home, env=env, unresolved_grace_seconds=3600,
                transport_for=lambda rt: ct if rt == 'claude' else None,
            )
            self.assertEqual(len(received_frames), 1)
            self.assertEqual(summary1['reconciled'], [])

            # Append matching peer record to Claude JSONL -> reconcile resolves to delivered
            with hist_path.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps({
                    'type': 'user',
                    'sessionId': sid,
                    'uuid': str(uuid.uuid4()),
                    'origin': {'kind': 'peer', 'msg_id': event_id},
                    'message': {'role': 'user', 'content': frame['message']['content']},
                }) + '\n')

            summary2 = run_router_once(
                self.board_home, env=env, unresolved_grace_seconds=3600,
                transport_for=lambda rt: ct if rt == 'claude' else None,
            )
            self.assertEqual(len(summary2['reconciled']), 1)
            self.assertEqual(summary2['reconciled'][0]['state'], 'delivered')
            self.assertEqual(len(received_frames), 1)

            # The real native method recognizes invalid text before any write.
            with self.assertRaises(TransportError) as preflight:
                ct.send(sid, str(uuid.uuid4()), '')
            self.assertFalse(preflight.exception.uncertain)
            self.assertEqual(len(received_frames), 1)

            # An unclassified failure after the actual simulated socket write
            # is ambiguous. It must not be reclassified as safe to resend.
            native = ct._get_native()
            send_frame = native.send
            event = str(uuid.uuid4())
            frame_received.clear()

            def send_then_fail(*args, **kwargs):
                send_frame(*args, **kwargs)
                raise RuntimeError('fixture failure after socket submission')

            native.send = send_then_fail
            with self.assertRaises(TransportError) as ambiguous:
                ct.send(sid, event, 'ambiguous submission')
            self.assertTrue(ambiguous.exception.uncertain)
            self.assertTrue(frame_received.wait(timeout=2))
            self.assertEqual(len(received_frames), 2)
            self.assertEqual(json.loads(received_frames[-1].strip().splitlines()[-1])['msg_id'], event)
        finally:
            stop_srv.set()
            srv_sock.close()
            t.join(timeout=2)

    # ---- 3. Simulated Codex Transport (strict loaded/waiting/subagent gating) ----

    def test_simulated_codex_transport_gating_send_reconcile_and_usage(self):
        live_sid = str(uuid.uuid4())
        waiting_sid = str(uuid.uuid4())
        child_sid = str(uuid.uuid4())
        unloaded_sid = str(uuid.uuid4())

        class _FakeWS:
            def close(self):
                pass

        class _FakeCodexNative:
            def __init__(self):
                self.loaded = [live_sid, waiting_sid, child_sid]
                self.threads = {
                    live_sid: {
                        'id': live_sid, 'cwd': '', 'parentThreadId': None,
                        'canAcceptDirectInput': True, 'status': {'type': 'idle', 'activeFlags': []},
                    },
                    waiting_sid: {
                        'id': waiting_sid, 'cwd': '', 'parentThreadId': None,
                        'canAcceptDirectInput': True, 'status': {'type': 'active', 'activeFlags': ['waitingOnApproval']},
                    },
                    child_sid: {
                        'id': child_sid, 'cwd': '', 'parentThreadId': live_sid,
                        'canAcceptDirectInput': False, 'status': {'type': 'idle', 'activeFlags': []},
                    },
                    unloaded_sid: {
                        'id': unloaded_sid, 'cwd': '', 'parentThreadId': None,
                        'canAcceptDirectInput': True, 'status': {'type': 'notLoaded', 'activeFlags': []},
                    },
                }
                self.sent = []
                self.resumed = []

            def _session(self):
                return _FakeWS(), time.monotonic() + 10.0

            def _rpc(self, _ws, _deadline, method, params):
                if method == 'thread/loaded/list':
                    return {'data': list(self.loaded), 'nextCursor': None}
                if method == 'thread/resume':
                    self.resumed.append(params)
                raise AssertionError(f'unexpected rpc {method}')

            def _pages(self, rpc, method, params):
                yield rpc(method, params)['data']

            def _metadata(self, _ws, _deadline, tid):
                return self.threads[tid]

            def send(self, tid, event_id, text, allow_busy=False):
                self.sent.append((tid, event_id, text, allow_busy))
                return {'status': 'delivered', 'event_id': event_id, 'native_submission_id': 'sub-' + event_id[:8]}

            def reconcile(self, tid, event_id):
                if any(item[0] == tid and item[1] == event_id for item in self.sent):
                    return {'status': 'delivered', 'location': 'queue', 'event_id': event_id}
                return {'status': 'absent', 'event_id': event_id, 'absence_is_not_permission_to_resend': True}

            def observe(self, tid):
                return {'usage': {'total': 4200}}

        fake_native = _FakeCodexNative()
        for info in fake_native.threads.values():
            info['cwd'] = self.repo
        codex_t = CodexBoardTransport(env=self.env, native=fake_native)

        # discover excludes subagents and unloaded threads
        discovered = codex_t.discover(project_root=self.repo)
        by_id = {d['session_id']: d for d in discovered}
        self.assertEqual(set(by_id), {live_sid, waiting_sid})
        self.assertEqual(by_id[live_sid]['status'], 'idle')
        self.assertEqual(by_id[waiting_sid]['status'], 'waiting')

        # notLoaded is refused without calling thread/resume
        with self.assertRaises(TransportError) as cm_unloaded:
            codex_t.send(unloaded_sid, str(uuid.uuid4()), 'wake?')
        self.assertIn('notLoaded', str(cm_unloaded.exception))
        self.assertEqual(fake_native.resumed, [])

        # waitingOnApproval defers cleanly
        with self.assertRaises(TransportError) as cm_wait:
            codex_t.send(waiting_sid, str(uuid.uuid4()), 'hello')
        self.assertEqual(cm_wait.exception.deferred, 'waiting')

        # idle root thread delivers cleanly and reconciles
        eid = str(uuid.uuid4())
        res = codex_t.send(live_sid, eid, 'hello codex')
        self.assertEqual(res['status'], 'delivered')
        self.assertEqual(codex_t.reconcile(live_sid, eid)['status'], 'delivered')
        self.assertEqual(codex_t.read_usage(live_sid), 4200)

    def test_codex_malformed_submission_acknowledgement_is_uncertain(self):
        module = _load_codex_transport_module(env=self.env)
        native = module.NativeTransport()
        sid = str(uuid.uuid4())
        submitted = []
        outcome = {'reject': False}

        class _WS:
            def close(self):
                pass

        native._session = lambda: (_WS(), time.monotonic() + 10)

        def rpc(_ws, _deadline, method, params, mutation=False):
            if method == 'thread/loaded/list':
                return {'data': [sid], 'nextCursor': None}
            if method == 'thread/read':
                return {'thread': {'id': sid, 'cwd': self.repo, 'parentThreadId': None,
                                   'canAcceptDirectInput': True, 'status': {'type': 'idle'}}}
            if method == 'thread/queue/add':
                self.assertTrue(mutation)
                if outcome['reject']:
                    raise module.DeliveryError('fixture explicit native rejection', uncertain=False)
                # The native send receives a malformed result after submission.
                submitted.append(params['clientUserMessageId'])
                return None
            raise AssertionError(f'unexpected RPC {method}')

        native._rpc = rpc
        transport = CodexBoardTransport(env=self.env, native=native)
        event = str(uuid.uuid4())
        with self.assertRaises(TransportError) as ambiguous:
            transport.send(sid, event, 'message')
        self.assertTrue(ambiguous.exception.uncertain)
        self.assertEqual(submitted, [event])

        # Explicit native rejection and preflight validation retain the
        # original known-unsent classification.
        outcome['reject'] = True
        with self.assertRaises(TransportError) as rejected:
            transport.send(sid, str(uuid.uuid4()), 'rejected')
        self.assertFalse(rejected.exception.uncertain)
        with self.assertRaises(TransportError) as preflight:
            transport.send(sid, str(uuid.uuid4()), '')
        self.assertFalse(preflight.exception.uncertain)
        self.assertEqual(submitted, [event])

    # ---- 4. Simulated OpenCode 2.5.x Transport (service.json Basic Auth, ^msg_ regex, gating) ----

    def test_simulated_opencode_transport_auth_active_gating_synthetic_and_reconcile(self):
        secret_pw = 'oc-super-secret-password-999'
        expected_auth = 'Basic ' + base64.b64encode(f'opencode:{secret_pw}'.encode()).decode('ascii')
        active_sid = 'ses_live_1'
        waiting_sid = 'ses_wait_1'
        historical_sid = 'ses_old_closed'
        state_box = {
            'active': {active_sid: {'startedAt': 1}, waiting_sid: {'startedAt': 2}},
            'sessions': {
                active_sid: {'id': active_sid, 'parentID': None, 'revert': None,
                             'location': {'directory': self.repo}, 'tokens': {'input': 300, 'output': 200}},
                waiting_sid: {'id': waiting_sid, 'parentID': None, 'revert': None,
                              'location': {'directory': self.repo}, 'tokens': {'total': 900}},
                historical_sid: {'id': historical_sid, 'parentID': None, 'revert': None,
                                 'location': {'directory': self.repo}, 'tokens': {'total': 100}},
            },
            'permissions': {waiting_sid: [{'id': 'perm-1'}]},
            'forms': {},
            'inbox': {active_sid: []},
            'messages': {},
            'posted': [],
        }

        class _OC(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def _auth(self):
                if self.headers.get('Authorization') != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return False
                return True

            def _send(self, code, payload):
                raw = json.dumps(payload).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if not self._auth():
                    return
                if self.path == '/api/session/active':
                    return self._send(200, {'data': state_box['active']})
                if self.path.startswith('/api/session?'):
                    return self._send(200, {'data': list(state_box['sessions'].values())})
                m = re.match(r'^/api/session/([^/]+)$', self.path)
                if m:
                    s = state_box['sessions'].get(m.group(1))
                    return self._send(200, {'data': s}) if s else self._send(404, {'error': 'missing'})
                m = re.match(r'^/api/session/([^/]+)/permission$', self.path)
                if m:
                    return self._send(200, {'data': state_box['permissions'].get(m.group(1), [])})
                m = re.match(r'^/api/session/([^/]+)/form$', self.path)
                if m:
                    return self._send(200, {'data': state_box['forms'].get(m.group(1), [])})
                m = re.match(r'^/api/session/([^/]+)/inbox$', self.path)
                if m:
                    return self._send(200, {'data': state_box['inbox'].get(m.group(1), [])})
                m = re.match(r'^/api/session/([^/]+)/message/([^/]+)$', self.path)
                if m:
                    msg = state_box['messages'].get((m.group(1), m.group(2)))
                    return self._send(200, {'data': msg}) if msg else self._send(404, {'error': 'missing'})
                self._send(404, {'error': 'unknown'})

            def do_POST(self):
                if not self._auth():
                    return
                m = re.match(r'^/api/session/([^/]+)/synthetic$', self.path)
                if not m:
                    return self._send(404, {'error': 'unknown'})
                length = int(self.headers.get('Content-Length', '0'))
                body = json.loads(self.rfile.read(length).decode('utf-8'))
                if not re.match(r'^msg_[0-9a-f]+$', body.get('id', '')):
                    return self._send(400, {'error': 'id must match ^msg_'})
                sid = m.group(1)
                state_box['posted'].append((sid, body))
                state_box['inbox'].setdefault(sid, []).append({'id': body['id'], 'text': body['text']})
                return self._send(200, {'data': {'ok': True, 'id': body['id']}})

        srv = ThreadingHTTPServer(('127.0.0.1', 0), _OC)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            oc_dir = Path(self.env['XDG_STATE_HOME']) / 'opencode'
            oc_dir.mkdir(parents=True, mode=0o700)
            svc_path = oc_dir / 'service.json'
            svc_path.write_text(
                json.dumps({'url': f'http://127.0.0.1:{port}', 'password': secret_pw, 'pid': os.getpid()}),
                encoding='utf-8',
            )
            os.chmod(svc_path, 0o600)

            octr = OpenCodeBoardTransport(env=self.env)
            # A historical session without a fresh active registration is not discovered.
            disc = octr.discover(project_root=self.repo)
            self.assertEqual({d['session_id'] for d in disc}, {active_sid, waiting_sid})

            # Waiting permission defers cleanly
            with self.assertRaises(TransportError) as cm_wait:
                octr.send(waiting_sid, str(uuid.uuid4()), 'hello')
            self.assertEqual(cm_wait.exception.deferred, 'waiting')

            # Active session delivers with ^msg_ ID and reconciles via /inbox and /message/{id}
            eid = str(uuid.uuid4())
            res = octr.send(active_sid, eid, BOARD_MESSAGE_MARKER + '{"test":1}')
            self.assertEqual(res['status'], 'delivered')
            self.assertTrue(res['native_msg_id'].startswith('msg_'))
            self.assertEqual(octr.reconcile(active_sid, eid)['location'], 'queue')

            # Move from inbox to history -> reconcile finds in history
            state_box['inbox'][active_sid] = []
            state_box['messages'][(active_sid, res['native_msg_id'])] = {'id': res['native_msg_id']}
            self.assertEqual(octr.reconcile(active_sid, eid)['location'], 'history')
            self.assertEqual(octr.read_usage(active_sid), 500)
            # Password never leaked into any result string
            self.assertNotIn(secret_pw, json.dumps(res))

            # Stale presence is not evidence that an historical root is live.
            # A stale registration for a natively active session remains eligible.
            state_box['active'] = {active_sid: {'startedAt': 1}}
            with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
                for sid in (active_sid, historical_sid):
                    rstore.upsert_presence('opencode', sid, self.repo)
                with rstore._transaction():
                    rstore.conn.execute('UPDATE presence SET last_seen_at=1')
                registered_transport = OpenCodeBoardTransport(env=self.env, router_store=rstore)
                self.assertEqual(
                    [d['session_id'] for d in registered_transport.discover(project_root=self.repo)],
                    [active_sid],
                )

            def board(*args):
                proc = subprocess.run(
                    [sys.executable, '-B', str(BOARD_SCRIPT), '--project', self.repo,
                     '--runtime', 'operator', '--session-id', 'operator-1', '--json', *args],
                    capture_output=True, text=True, env=self.env, check=True,
                )
                return json.loads(proc.stdout)['result']

            # Actual runtime-only routing must choose the live session, then prune
            # removes the stale historical registration without removing the active one.
            delivery = board('post', '--to-runtime', 'opencode', 'Runtime-only message')
            self.assertEqual(delivery['delivery']['state'], 'delivered')
            self.assertEqual(state_box['posted'][-1][0], active_sid)
            removed = board('presence', 'prune')['removed_presence']
            self.assertEqual(removed, [{
                'runtime': 'opencode', 'session_id': historical_sid, 'reason': 'expired_registration',
            }])
            # Explicit targeting still works for an inactive, unarchived root.
            explicit = board('post', '--to-runtime', 'opencode', '--to-session', historical_sid,
                             'Explicit session message')
            self.assertEqual(explicit['delivery']['state'], 'delivered')
            self.assertEqual(state_box['posted'][-1][0], historical_sid)

            # Listing with --persist must not renew an idle registration that
            # was admitted solely because of its recent last_seen_at.
            state_box['active'] = {}
            with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
                seen = time.time() - 30
                with rstore._transaction():
                    rstore.conn.execute(
                        'UPDATE presence SET last_seen_at=? WHERE runtime=? AND session_id=?',
                        (seen, 'opencode', active_sid),
                    )
            listed = board('presence', 'list', '--runtime-filter', 'opencode', '--persist')
            self.assertEqual([x['session_id'] for x in listed if x['can_accept_input']], [active_sid])
            with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
                row = rstore.get_presence_private('opencode', active_sid)
                self.assertEqual(row['last_seen_at'], seen)
                self.assertEqual(row['state'], 'active')
                with rstore._transaction():
                    rstore.conn.execute(
                        'UPDATE presence SET last_seen_at=1 WHERE runtime=? AND session_id=?',
                        ('opencode', active_sid),
                    )
            listed = board('presence', 'list', '--runtime-filter', 'opencode', '--persist')
            self.assertFalse(any(x['can_accept_input'] for x in listed))
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

    def test_prune_does_not_remove_registration_refreshed_during_probe(self):
        sid = 'ses_concurrent_register'
        with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
            rstore.upsert_presence('opencode', sid, self.repo)
            with rstore._transaction():
                rstore.conn.execute('UPDATE presence SET last_seen_at=1')

        def inspect(session_id):
            # A real caller can register while the HTTP inspection is in flight.
            touch_caller(self.board_home, 'opencode', session_id, self.repo,
                         create_if_missing=True, env=self.env)
            return {'status': 'idle', 'native_active': False}

        transport = _FakeTransport('opencode')
        transport.inspect = inspect
        pruned = prune_stale(self.board_home, env=self.env, transport_for=lambda rt: transport)
        self.assertEqual(pruned['removed_presence'], [])
        with RouterStore(self.board_home, read_only=True, env=self.env) as rstore:
            self.assertGreater(rstore.get_presence_private('opencode', sid)['last_seen_at'], 1)

    def test_http_transports_refuse_redirects_before_forwarding_credentials(self):
        received = []
        pw = 'synthetic-opencode-secret'
        csrf = 'synthetic-agy-secret'
        expected_auth = 'Basic ' + base64.b64encode(f'opencode:{pw}'.encode()).decode('ascii')

        class _Destination(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                received.append(self.requestline)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{}')

            do_POST = do_GET

        sink = ThreadingHTTPServer(('127.0.0.1', 0), _Destination)
        location = f'http://127.0.0.1:{sink.server_address[1]}/different-endpoint'
        redirects = {'code': 302}
        original_requests = []

        class _Redirect(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                original_requests.append(self.headers.get('Authorization') == expected_auth
                                         or self.headers.get('x-antigravity-csrf-token') == csrf)
                self.send_response(redirects['code'])
                self.send_header('Location', location)
                self.end_headers()

            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                self.do_GET()

        source = ThreadingHTTPServer(('127.0.0.1', 0), _Redirect)
        threads = [threading.Thread(target=server.serve_forever, daemon=True)
                   for server in (source, sink)]
        for thread in threads:
            thread.start()
        try:
            oc_dir = Path(self.env['XDG_STATE_HOME']) / 'opencode'
            oc_dir.mkdir(parents=True, mode=0o700)
            svc_path = oc_dir / 'service.json'
            svc_path.write_text(json.dumps({
                'url': f'http://127.0.0.1:{source.server_address[1]}',
                'password': pw, 'pid': os.getpid(),
            }), encoding='utf-8')
            os.chmod(svc_path, 0o600)
            octr = OpenCodeBoardTransport(env=self.env)
            agyt = AgyBoardTransport(env=self.env)
            ep = {'ls_address': f'127.0.0.1:{source.server_address[1]}', 'csrf_token': csrf}

            for code in (301, 302, 303, 307, 308):
                redirects['code'] = code
                with self.subTest(code=code):
                    with self.assertRaises(TransportError) as oc_read:
                        octr._active_ids()
                    self.assertFalse(oc_read.exception.uncertain)
                    with self.assertRaises(TransportError) as oc_write:
                        octr._request('POST', '/api/session/test/synthetic', body={}, mutation=True)
                    self.assertTrue(oc_write.exception.uncertain)
                    with self.assertRaises(TransportError) as agy_read:
                        agyt._get_conversation('test', ep)
                    for error in (oc_read.exception, oc_write.exception, agy_read.exception):
                        self.assertIn('redirect refused', str(error))
                        self.assertNotIn(pw, str(error))
                        self.assertNotIn(expected_auth, str(error))
                        self.assertNotIn(csrf, str(error))
            self.assertEqual(original_requests, [True] * 15)
            self.assertEqual(received, [])
        finally:
            for server in (source, sink):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=2)

    # ---- 5. Simulated Antigravity CLI (agy 1.6.x) Transport ----

    def test_simulated_agy_transport_locks_summaries_connect_agentapi_redaction_and_usage(self):
        root_cid = str(uuid.uuid4())
        child_cid = str(uuid.uuid4())
        csrf_secret = 'agy-csrf-top-secret-xyz'
        agy_home = self.home / '.gemini' / 'antigravity-cli'
        pres_dir = agy_home / 'presence'
        pres_dir.mkdir(parents=True, mode=0o700)

        # Populate conversation_summaries.db (root + child)
        sum_db = agy_home / 'conversation_summaries.db'
        conn = sqlite3.connect(sum_db)
        conn.execute(
            'CREATE TABLE conversation_summaries ('
            'conversation_id TEXT PRIMARY KEY, parent_conversation_id TEXT, '
            'nesting_depth INTEGER, workspace_uris TEXT)'
        )
        conn.execute(
            'INSERT INTO conversation_summaries VALUES(?, NULL, 0, ?)',
            (root_cid, json.dumps([f'file://{self.repo}'])),
        )
        conn.execute(
            'INSERT INTO conversation_summaries VALUES(?, ?, 1, ?)',
            (child_cid, root_cid, json.dumps([f'file://{self.repo}'])),
        )
        conn.commit()
        conn.close()

        # Hold real OS flock on root_cid.lock and child_cid.lock
        root_lock_f = (pres_dir / f'{root_cid}.lock').open('w')
        child_lock_f = (pres_dir / f'{child_cid}.lock').open('w')
        fcntl.flock(root_lock_f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(child_lock_f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

        run_state_box = {'runState': 'RUN_STATE_IDLE'}

        class _LS(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                if self.headers.get('x-antigravity-csrf-token') != csrf_secret:
                    self.send_response(403)
                    self.end_headers()
                    return
                raw = json.dumps({'state': {'runState': run_state_box['runState']}}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = ThreadingHTTPServer(('127.0.0.1', 0), _LS)
        ls_addr = f'127.0.0.1:{srv.server_address[1]}'
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        # Fake agy CLI capturing env & argv and simulating error echo redaction
        capture_file = self.root / 'agy_capture.json'
        fake_agy = self.root / 'fake_agy.py'
        fake_agy.write_text(
            f"#!{sys.executable}\n"
            f"import json, os, sys\n"
            f"with open({str(capture_file)!r}, 'w', encoding='utf-8') as fh:\n"
            f"    json.dump({{'argv': sys.argv[1:], 'ls': os.environ.get('ANTIGRAVITY_LS_ADDRESS'), "
            f"'csrf': os.environ.get('ANTIGRAVITY_CSRF_TOKEN')}}, fh)\n"
            f"if os.environ.get('FAIL_ECHO_SECRET') == '1':\n"
            f"    sys.stderr.buffer.write(bytes([255]) + b'boom token=' + os.environ.get('ANTIGRAVITY_CSRF_TOKEN', '').encode() + b'\\n')\n"
            f"    sys.exit(2)\n"
            f"if os.environ.get('INVALID_STDOUT') == '1':\n"
            f"    sys.stdout.buffer.write(bytes([255]))\n"
            f"sys.exit(0)\n",
            encoding='utf-8',
        )
        os.chmod(fake_agy, 0o755)

        # Transcript with PLANNER_RESPONSE token usage
        log_dir = agy_home / 'brain' / root_cid / '.system_generated' / 'logs'
        log_dir.mkdir(parents=True)
        transcript = log_dir / 'transcript_full.jsonl'
        transcript.write_text(
            json.dumps({'type': 'PLANNER_RESPONSE', 'input_tokens': 1000, 'cache_read_tokens': 250, 'output_tokens': 150}) + '\n',
            encoding='utf-8',
        )

        try:
            self.assertTrue(is_presence_locked(root_cid, env=self.env))
            # Capture private LS endpoint via touch_caller
            agy_env = dict(self.env, ANTIGRAVITY_LS_ADDRESS=ls_addr, ANTIGRAVITY_CSRF_TOKEN=csrf_secret)
            reg = touch_caller(self.board_home, 'agy', root_cid, self.repo, create_if_missing=True, env=agy_env)
            self.assertTrue(reg['has_endpoint'])
            self.assertNotIn(csrf_secret, json.dumps(reg))

            with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
                # Public presence list never exposes csrf_secret
                self.assertNotIn(csrf_secret, json.dumps(rstore.list_presence()))

                agyt = AgyBoardTransport(agy_path=str(fake_agy), env=self.env, router_store=rstore)
                disc = agyt.discover(project_root=self.repo)
                # Child conversation excluded; root discovered as idle
                self.assertEqual([d['session_id'] for d in disc], [root_cid])
                self.assertEqual(disc[0]['status'], 'idle')

                # Cancelling state defers as waiting
                run_state_box['runState'] = 'RUN_STATE_CANCELLING'
                with self.assertRaises(TransportError) as cm_w:
                    agyt.send(root_cid, str(uuid.uuid4()), 'hello agy')
                self.assertEqual(cm_w.exception.deferred, 'waiting')

                # Idle sends via agentapi passing secrets via child env only (never argv)
                run_state_box['runState'] = 'RUN_STATE_IDLE'
                eid = str(uuid.uuid4())
                res = agyt.send(root_cid, eid, f'{BOARD_MESSAGE_MARKER}{{"event_id":"{eid}"}}\nHi')
                self.assertEqual(res['status'], 'delivered')
                captured = json.loads(capture_file.read_text(encoding='utf-8'))
                self.assertEqual(captured['ls'], ls_addr)
                self.assertEqual(captured['csrf'], csrf_secret)
                self.assertNotIn(csrf_secret, ' '.join(captured['argv']))

                # The child has accepted the message and exits successfully
                # even if its incidental stdout is not valid UTF-8.
                agyt_invalid_output = AgyBoardTransport(
                    agy_path=str(fake_agy), env=dict(self.env, INVALID_STDOUT='1'), router_store=rstore
                )
                res_invalid_output = agyt_invalid_output.send(
                    root_cid, str(uuid.uuid4()), 'accepted before malformed stdout'
                )
                self.assertEqual(res_invalid_output['status'], 'delivered')
                captured = json.loads(capture_file.read_text(encoding='utf-8'))
                self.assertEqual(captured['argv'][-1], 'accepted before malformed stdout')

                # Error redacts CSRF token if echoed by downstream CLI
                agyt_err = AgyBoardTransport(
                    agy_path=str(fake_agy), env=dict(self.env, FAIL_ECHO_SECRET='1'), router_store=rstore
                )
                with self.assertRaises(TransportError) as cm_err:
                    agyt_err.send(root_cid, str(uuid.uuid4()), 'accepted before process error')
                self.assertTrue(cm_err.exception.uncertain)
                captured = json.loads(capture_file.read_text(encoding='utf-8'))
                self.assertEqual(captured['argv'][-1], 'accepted before process error')
                self.assertNotIn(csrf_secret, str(cm_err.exception))
                self.assertIn('[REDACTED]', str(cm_err.exception))

                # A missing executable never starts a child and remains known-unsent.
                agyt_missing = AgyBoardTransport(
                    agy_path=str(self.root / 'missing-agy'), env=self.env, router_store=rstore
                )
                with self.assertRaises(TransportError) as cm_missing:
                    agyt_missing.send(root_cid, str(uuid.uuid4()), 'not spawned')
                self.assertFalse(cm_missing.exception.uncertain)
                self.assertEqual(json.loads(capture_file.read_text(encoding='utf-8')), captured)

                # Reconcile finds SYSTEM_MESSAGE in transcript_full.jsonl and read_usage sums PLANNER_RESPONSE
                self.assertEqual(agyt.reconcile(root_cid, eid)['status'], 'absent')
                with transcript.open('a', encoding='utf-8') as fh:
                    fh.write(json.dumps({'type': 'SYSTEM_MESSAGE', 'content': f'msg {eid}'}) + '\n')
                self.assertEqual(agyt.reconcile(root_cid, eid)['status'], 'delivered')
                self.assertEqual(agyt.read_usage(root_cid), 1400)
        finally:
            root_lock_f.close()
            child_lock_f.close()
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

    # ---- 6. Muse pull-only & Exact-Once Coordination (inline vs wait vs router) & Burst Coalescing ----

    def test_muse_pull_only_coordination_and_burst_coalescing(self):
        fake_codex = _FakeTransport('codex', discovered=[{
            'runtime': 'codex', 'session_id': 'codex-target', 'project_root': self.repo,
            'status': 'idle', 'can_accept_input': True,
        }])
        tf = lambda rt: fake_codex if rt == 'codex' else None

        with BoardStore(self.board_home, read_only=False, env=self.env) as bstore:
            # 1) muse stays pull_only without error
            e_muse = bstore.post(self.repo, 'claude', 'cl-1', 'FYI muse', target_runtime='muse', target_session_id='m-1')
            deliv_m = deliver_entry_inline(self.board_home, e_muse, env=self.env, transport_for=tf)
            self.assertEqual(deliv_m['state'], 'pull_only')

            # 2) Active wait_lease yields queued_for_waiter (no duplicate inline push)
            with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
                rstore.register_wait_lease('codex', 'codex-target', self.repo, 0, ttl_seconds=120)
            e_wait = bstore.question(
                self.repo, 'claude', 'cl-1', 'Waiter owns this',
                target_runtime='codex', target_session_id='codex-target',
            )
            deliv_w = deliver_entry_inline(self.board_home, e_wait, env=self.env, transport_for=tf)
            self.assertEqual(deliv_w['state'], 'queued_for_waiter')
            self.assertEqual(len(fake_codex.sent), 0)

            # Release wait lease -> inline push succeeds once
            with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
                rstore.release_wait_lease('codex', 'codex-target')
            e_inline = bstore.question(
                self.repo, 'claude', 'cl-1', 'Direct inline push',
                target_runtime='codex', target_session_id='codex-target',
            )
            deliv_in = deliver_entry_inline(self.board_home, e_inline, env=self.env, transport_for=tf)
            self.assertEqual(deliv_in['state'], 'delivered')
            self.assertEqual(len(fake_codex.sent), 1)

            # Running router_once does NOT double-deliver e_inline, and coalesces 2 new burst entries into 1 push
            e_b1 = bstore.post(
                self.repo, 'claude', 'cl-1', 'Burst part 1',
                target_runtime='codex', target_session_id='codex-target',
            )
            e_b2 = bstore.post(
                self.repo, 'claude', 'cl-1', 'Burst part 2',
                target_runtime='codex', target_session_id='codex-target',
            )

        summary = run_router_once(self.board_home, env=self.env, transport_for=tf)
        # e_wait (now lease released) + e_b1 + e_b2 coalesced into ONE send call!
        self.assertEqual(len(fake_codex.sent), 2)
        coalesced_text = fake_codex.sent[1]['text']
        self.assertIn('Burst part 1', coalesced_text)
        self.assertIn('Burst part 2', coalesced_text)
        self.assertLess(coalesced_text.index('Burst part 1'), coalesced_text.index('Burst part 2'))
        self.assertNotIn('Direct inline push', coalesced_text)
        self.assertEqual(summary['last_sequence'], e_b2['sequence'])

    # ---- 7. Guardrails: veto, max_hops, ping-pong, rate limits, fail-closed spend limit, circuit breaker ----

    def test_guardrails_veto_hops_ping_pong_rate_spend_and_breaker(self):
        fake_t = _FakeTransport('codex', usage=1000)
        tf = lambda rt: fake_t

        with BoardStore(self.board_home, read_only=False, env=self.env) as bstore:
            # 1) Active VETO blocks delivery
            v = bstore.veto(self.repo, 'claude', 'cl-1', 'Hold all pushes')
            e_v = bstore.post(self.repo, 'claude', 'cl-1', 'Blocked by veto', target_runtime='codex', target_session_id='cx-1')
            r_v = deliver_entry_inline(self.board_home, e_v, env=self.env, transport_for=tf)
            self.assertEqual(r_v['state'], 'blocked_veto')
            self.assertEqual(len(fake_t.sent), 0)
            bstore.lift('claude', 'cl-1', v['id'], 'Resolved')

            # 2) max_hops exceeded blocks delivery
            e0 = bstore.question(
                self.repo, 'claude', 'cl-1', 'Hop 0',
                target_runtime='codex', target_session_id='cx-1', max_hops=1,
            )
            e1 = bstore.reply('codex', 'cx-1', e0['id'], 'Hop 1')
            e2 = bstore.reply('claude', 'cl-1', e1['id'], 'Hop 2 exceeds max_hops=1')
            r_hop = deliver_entry_inline(self.board_home, e2, env=self.env, transport_for=tf)
            self.assertEqual(r_hop['state'], 'blocked_max_hops')
            self.assertEqual(len(fake_t.sent), 0)

            # 3) 3-round-trip / 6-message ping-pong within 120s blocks 6th message even with max_hops=10
            p1 = bstore.question(
                self.repo, 'claude', 'cl-1', 'P1',
                target_runtime='codex', target_session_id='cx-pp', max_hops=10,
            )
            p2 = bstore.reply('codex', 'cx-pp', p1['id'], 'P2')
            p3 = bstore.reply('claude', 'cl-1', p2['id'], 'P3')
            p4 = bstore.reply('codex', 'cx-pp', p3['id'], 'P4')
            p5 = bstore.reply('claude', 'cl-1', p4['id'], 'P5')
            p6 = bstore.reply('codex', 'cx-pp', p5['id'], 'P6 triggers breaker')
            r_pp = deliver_entry_inline(self.board_home, p6, env=self.env, transport_for=tf)
            self.assertEqual(r_pp['state'], 'blocked_ping_pong')
            self.assertEqual(len(fake_t.sent), 0)

            # 4) Fail-closed spend_limit: missing baseline blocks; unreadable counter blocks; delta >= max blocks; under max allows
            e_sp1 = bstore.question(
                self.repo, 'claude', 'cl-1', 'Missing baseline',
                target_runtime='codex', target_session_id='cx-sp', max_tokens=500,
            )
            r_sp1 = deliver_entry_inline(self.board_home, e_sp1, env=self.env, transport_for=tf)
            self.assertEqual(r_sp1['state'], 'blocked_spend_limit')

            # Register baseline=1000, set unreadable usage=None -> fail closed
            touch_caller(self.board_home, 'codex', 'cx-sp', self.repo, create_if_missing=True, env=self.env, transport_for=tf)
            fake_t.usage = None
            e_sp2 = bstore.question(
                self.repo, 'claude', 'cl-1', 'Unreadable counter',
                target_runtime='codex', target_session_id='cx-sp', max_tokens=500,
            )
            r_sp2 = deliver_entry_inline(self.board_home, e_sp2, env=self.env, transport_for=tf)
            self.assertEqual(r_sp2['state'], 'blocked_spend_limit')

            # Without spend_limit, unreadable counter does NOT block push!
            e_nosp = bstore.question(
                self.repo, 'claude', 'cl-1', 'No spend limit',
                target_runtime='codex', target_session_id='cx-sp',
            )
            r_nosp = deliver_entry_inline(self.board_home, e_nosp, env=self.env, transport_for=tf)
            self.assertEqual(r_nosp['state'], 'delivered')

            # Readable counter below limit -> delivered; at/above limit -> blocked_spend_limit
            fake_t.usage = 1300  # delta = 300 < 500
            e_sp3 = bstore.question(
                self.repo, 'claude', 'cl-1', 'Under budget',
                target_runtime='codex', target_session_id='cx-sp', max_tokens=500,
            )
            r_sp3 = deliver_entry_inline(self.board_home, e_sp3, env=self.env, transport_for=tf)
            self.assertEqual(r_sp3['state'], 'delivered')

            fake_t.usage = 1500  # delta = 500 >= 500
            e_sp4 = bstore.question(
                self.repo, 'claude', 'cl-1', 'Over budget',
                target_runtime='codex', target_session_id='cx-sp', max_tokens=500,
            )
            r_sp4 = deliver_entry_inline(self.board_home, e_sp4, env=self.env, transport_for=tf)
            self.assertEqual(r_sp4['state'], 'blocked_spend_limit')

            # 5) Sliding-window target rate limit (6/60s)
            for i in range(6):
                er = bstore.post(self.repo, 'claude', 'cl-1', f'Rate {i}', target_runtime='codex', target_session_id='cx-rate')
                rr = deliver_entry_inline(self.board_home, er, env=self.env, transport_for=tf)
                self.assertEqual(rr['state'], 'delivered')
            er7 = bstore.post(self.repo, 'claude', 'cl-1', 'Rate 7th', target_runtime='codex', target_session_id='cx-rate')
            rr7 = deliver_entry_inline(self.board_home, er7, env=self.env, transport_for=tf)
            self.assertEqual(rr7['state'], 'rate_limited')

            # 5b) Sliding-window project rate limit (20/60s across distinct targets)
            repo2 = _git_init(self.root / 'repo_proj_rate')
            for i in range(20):
                ep = bstore.post(repo2, 'claude', 'cl-1', f'ProjRate {i}', target_runtime='codex', target_session_id=f'cx-p-{i // 5}')
                rp = deliver_entry_inline(self.board_home, ep, env=self.env, transport_for=tf)
                self.assertEqual(rp['state'], 'delivered')
            ep21 = bstore.post(repo2, 'claude', 'cl-1', 'ProjRate 21st', target_runtime='codex', target_session_id='cx-p-fresh')
            rp21 = deliver_entry_inline(self.board_home, ep21, env=self.env, transport_for=tf)
            self.assertEqual(rp21['state'], 'rate_limited')

            # 6) 3-failure circuit breaker opens and blocks 4th without calling transport.send()
            calls = {'n': 0}

            def _fail(_sid, _eid, _txt):
                calls['n'] += 1
                return TransportError('socket refused')

            bad_t = _FakeTransport('codex', send_exc=_fail)
            for i in range(3):
                eb = bstore.post(self.repo, 'claude', 'cl-1', f'Fail {i}', target_runtime='codex', target_session_id='cx-brk')
                rb = deliver_entry_inline(self.board_home, eb, env=self.env, transport_for=lambda _rt: bad_t)
                self.assertEqual(rb['state'], 'circuit_open' if i == 2 else 'pending_relay')
            self.assertEqual(calls['n'], 3)

            eb4 = bstore.post(self.repo, 'claude', 'cl-1', 'Fail 4 blocked by open breaker', target_runtime='codex', target_session_id='cx-brk')
            rb4 = deliver_entry_inline(self.board_home, eb4, env=self.env, transport_for=lambda _rt: bad_t)
            self.assertEqual(rb4['state'], 'circuit_open')
            self.assertEqual(calls['n'], 3)  # send was NOT called while circuit open

            # 7) Sandbox error records pending_relay without tripping breaker
            sb_t = _FakeTransport('codex', send_exc=TransportError('EACCES', sandbox_blocked=True))
            esb = bstore.post(self.repo, 'claude', 'cl-1', 'Sandboxed', target_runtime='codex', target_session_id='cx-sb')
            rsb = deliver_entry_inline(self.board_home, esb, env=self.env, transport_for=lambda _rt: sb_t)
            self.assertEqual(rsb['state'], 'pending_relay')
            with RouterStore(self.board_home, read_only=True, env=self.env) as rstore:
                self.assertEqual(rstore.breaker_status('codex', 'cx-sb')['consecutive_failures'], 0)

    # ---- 8. Uncertain delivery unresolved after grace period + Router CLI lifecycle ----

    def test_uncertain_unresolved_and_router_daemon_lifecycle_and_clean_read(self):
        # Clean home: status / presence list / deliveries / router status create ZERO files
        for subcmd in (['router', 'status'], ['deliveries'], ['presence', 'list']):
            proc = subprocess.run(
                [sys.executable, '-B', str(BOARD_SCRIPT), '--project', self.repo, '--json', *subcmd],
                capture_output=True, text=True, env=self.env, check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertTrue(payload['ok'])
        self.assertFalse(self.board_home.exists())

        # Router stop when already stopped exits 0 cleanly
        stop_idle = subprocess.run(
            [sys.executable, '-B', str(BOARD_SCRIPT), '--json', 'router', 'stop'],
            capture_output=True, text=True, env=self.env, check=True,
        )
        self.assertTrue(json.loads(stop_idle.stdout)['result']['already_stopped'])

        # Start real router daemon via CLI, verify status, verify stop exits cleanly
        started = start_router(self.board_home, entry_path=str(BOARD_SCRIPT), env=self.env)
        try:
            self.assertTrue(started['ok'])
            st = status_router(self.board_home, env=self.env)
            self.assertTrue(st['running'])
            self.assertEqual(st['pid'], started['pid'])
            rjson = self.board_home / 'router.json'
            self.assertEqual(stat.S_IMODE(rjson.lstat().st_mode), 0o600)
        finally:
            stopped = stop_router(self.board_home, env=self.env)
            self.assertTrue(stopped['stopped'])
        self.assertFalse(status_router(self.board_home, env=self.env)['running'])

        # Uncertain delivery absent after grace window resolves to 'unresolved' (never resent)
        abs_t = _FakeTransport('claude', send_status='uncertain', reconcile_status='absent')
        with BoardStore(self.board_home, read_only=False, env=self.env) as bstore:
            eu = bstore.question(self.repo, 'codex', 'cx-1', 'Lost frame', target_runtime='claude', target_session_id='cl-lost')
        du = deliver_entry_inline(self.board_home, eu, env=self.env, transport_for=lambda _rt: abs_t)
        self.assertEqual(du['state'], 'uncertain')
        self.assertEqual(len(abs_t.sent), 1)
        with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
            rec = reconcile_uncertain(self.board_home, rstore, unresolved_grace_seconds=0.0, env=self.env, transport_for=lambda _rt: abs_t)
            self.assertEqual(len(rec), 1)
            self.assertEqual(rec[0]['state'], 'unresolved')
        self.assertEqual(len(abs_t.sent), 1)

    # ---- 9. M2 Review Regression Tests (all 6 findings) ----

    def test_m2_review_regressions_reclaim_poisoning_sandbox_proxy_traversal_and_last_error(self):
        from shared.board.router import deliver_batch
        from shared.board.transports import is_sandbox_error
        from shared.board.watch import wait_for_entries

        # 1) Retry reclaim guard: cannot overwrite 'delivered' or 'uncertain' row and never double-sends
        fake_t = _FakeTransport('codex', usage=100)
        tf = lambda _rt: fake_t
        with BoardStore(self.board_home, read_only=False, env=self.env) as bstore:
            e1 = bstore.question(self.repo, 'claude', 'cl-1', 'Once only', target_runtime='codex', target_session_id='cx-once')
        d1 = deliver_entry_inline(self.board_home, e1, env=self.env, transport_for=tf)
        self.assertEqual(d1['state'], 'delivered')
        self.assertEqual(len(fake_t.sent), 1)
        with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
            res_reclaim = deliver_batch(
                self.board_home, rstore, [e1], 'codex', 'cx-once',
                existing_delivery_ids={e1['id']: d1['delivery_id']},
                env=self.env, transport_for=tf,
            )
            self.assertEqual(res_reclaim['status'], 'already_claimed')
        self.assertEqual(len(fake_t.sent), 1)

        # wait_for_entries(..., for_me=True) skips already-delivered entries
        w_res = wait_for_entries(
            self.board_home, project=self.repo, since_seq=0, for_me=True,
            runtime='codex', session_id='cx-once', timeout=0.05, env=self.env,
        )
        self.assertTrue(w_res['timed_out'])
        self.assertEqual(w_res['entries'], [])

        # 2) Router preserves wait-leased entries as pending_relay (delivers after lease drops) + clears stale last_error
        with BoardStore(self.board_home, read_only=False, env=self.env) as bstore:
            with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
                rstore.register_wait_lease('codex', 'cx-waitdrop', self.repo, 0, ttl_seconds=60)
            e_wd = bstore.post(self.repo, 'claude', 'cl-1', 'Waiter drops', target_runtime='codex', target_session_id='cx-waitdrop')
        run_router_once(self.board_home, env=self.env, transport_for=tf)
        with RouterStore(self.board_home, read_only=False, env=self.env) as rstore:
            row_wd = rstore.get_delivery_for(e_wd['id'], 'codex', 'cx-waitdrop')
            self.assertEqual(row_wd['state'], 'pending_relay')
            self.assertIn('deferred_to_wait_lease', row_wd['last_error'])
            rstore.release_wait_lease('codex', 'cx-waitdrop')
            rstore.update_delivery(row_wd['delivery_id'], next_retry_at=0.0)
        run_router_once(self.board_home, env=self.env, transport_for=tf)
        with RouterStore(self.board_home, read_only=True, env=self.env) as rstore:
            row_wd2 = rstore.get_delivery_for(e_wd['id'], 'codex', 'cx-waitdrop')
            self.assertEqual(row_wd2['state'], 'delivered')
            self.assertIsNone(row_wd2['last_error'])  # Finding 6: stale last_error cleared!

        # 3) Cross-entry guardrail isolation: budgeted over-limit entry does NOT poison unbudgeted entry in same batch
        with BoardStore(self.board_home, read_only=False, env=self.env) as bstore:
            e_good = bstore.post(self.repo, 'claude', 'cl-1', 'Unbudgeted valid', target_runtime='codex', target_session_id='cx-mix')
            e_bad_budget = bstore.post(
                self.repo, 'claude', 'cl-1', 'Budgeted no baseline',
                target_runtime='codex', target_session_id='cx-mix', max_tokens=100,
            )
        run_router_once(self.board_home, env=self.env, transport_for=tf)
        with RouterStore(self.board_home, read_only=True, env=self.env) as rstore:
            self.assertEqual(rstore.get_delivery_for(e_good['id'], 'codex', 'cx-mix')['state'], 'delivered')
            self.assertEqual(rstore.get_delivery_for(e_bad_budget['id'], 'codex', 'cx-mix')['state'], 'blocked_spend_limit')

        # 4) is_sandbox_error walks __cause__ on wrapped DeliveryError
        class _WrappedDeliveryError(RuntimeError):
            pass
        try:
            try:
                raise PermissionError(13, 'EACCES')
            except PermissionError as inner:
                raise _WrappedDeliveryError('wrapped socket failure') from inner
        except _WrappedDeliveryError as outer:
            self.assertTrue(is_sandbox_error(outer))

        # 5) agy path traversal refused in is_presence_locked, reconcile, read_usage
        agyt = AgyBoardTransport(env=self.env)
        self.assertFalse(is_presence_locked('../../etc/passwd', env=self.env))
        with self.assertRaises(TransportError):
            agyt.reconcile('../../etc/passwd', str(uuid.uuid4()))
        self.assertIsNone(agyt.read_usage('../../etc/passwd'))

        # 5b) Loopback opener ignores HTTP_PROXY so secrets never leave localhost
        old_proxy = os.environ.get('HTTP_PROXY')
        os.environ['HTTP_PROXY'] = 'http://127.0.0.1:1'
        try:
            class _Echo(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    return
                def do_GET(self):
                    raw = json.dumps({'data': {}}).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
            psrv = ThreadingHTTPServer(('127.0.0.1', 0), _Echo)
            pt = threading.Thread(target=psrv.serve_forever, daemon=True)
            pt.start()
            try:
                oc_dir = Path(self.env['XDG_STATE_HOME']) / 'opencode'
                oc_dir.mkdir(parents=True, exist_ok=True)
                sp = oc_dir / 'service.json'
                sp.write_text(json.dumps({'url': f'http://127.0.0.1:{psrv.server_address[1]}', 'password': 'pw', 'pid': os.getpid()}))
                os.chmod(sp, 0o600)
                octr = OpenCodeBoardTransport(env=self.env)
                self.assertEqual(octr._active_ids(), set())
            finally:
                psrv.shutdown()
                psrv.server_close()
                pt.join(timeout=2)
        finally:
            if old_proxy is None:
                os.environ.pop('HTTP_PROXY', None)
            else:
                os.environ['HTTP_PROXY'] = old_proxy


if __name__ == '__main__':
    unittest.main()
