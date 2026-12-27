"""OpenCode 2.5.x stdlib HTTP NativeTransport using ~/.local/state/opencode/service.json."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from ..router_store import proc_start_id
from ..store import canonical_project
from . import LOOPBACK_OPENER, TransportError, is_sandbox_error


REGISTRATION_TTL_SECONDS = 300


def has_fresh_registration(row, *, now=None):
    """Without native activity, only a recent active registration is eligible."""
    seen = row.get('last_seen_at')
    if row.get('state') != 'active' or not isinstance(seen, (float, int)):
        return False
    age = (time.time() if now is None else now) - seen
    return 0 <= age < REGISTRATION_TTL_SECONDS


def _service_json_path(env=None):
    env = os.environ if env is None else env
    xdg = (env.get('XDG_STATE_HOME') or '').strip()
    base = Path(xdg).expanduser().absolute() if xdg else (Path.home() / '.local/state').absolute()
    return base / 'opencode' / 'service.json'


def _assert_loopback_url(url):
    parsed = urllib.parse.urlsplit(str(url))
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost') or not parsed.port:
        raise TransportError('OpenCode service URL must be local loopback http://127.0.0.1:<port>')
    return f'{parsed.scheme}://{parsed.hostname}:{parsed.port}'


def _read_service_info(env=None):
    path = _service_json_path(env)
    try:
        for part in [path, *path.parents]:
            if part.is_symlink():
                raise TransportError(f'symlink OpenCode service path refused: {part}')
        if not path.is_file():
            raise TransportError('OpenCode background service.json not found')
        info = path.lstat()
    except TransportError:
        raise
    except OSError as exc:
        raise TransportError(
            f'unreadable OpenCode service.json: {type(exc).__name__}',
            sandbox_blocked=is_sandbox_error(exc),
        ) from None
    if (
        not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
        or (stat.S_IMODE(info.st_mode) & 0o077) or info.st_nlink != 1
    ):
        raise TransportError(f'unsafe OpenCode service.json ownership or permissions: {path}')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise TransportError(
            f'unreadable OpenCode service.json: {type(exc).__name__}',
            sandbox_blocked=is_sandbox_error(exc),
        ) from None
    if not isinstance(data, dict):
        raise TransportError('invalid OpenCode service.json payload')
    pid = data.get('pid')
    if pid is not None and proc_start_id(pid) is None:
        raise TransportError('OpenCode background service PID is not running')
    url = _assert_loopback_url(data.get('url'))
    password = data.get('password')
    if not isinstance(password, str) or not password:
        raise TransportError('OpenCode service.json missing password')
    return {'url': url, 'password': password, 'pid': pid, 'version': data.get('version')}


class OpenCodeBoardTransport:
    runtime = 'opencode'

    def __init__(self, *, timeout=10, env=None, router_store=None):
        self.env = os.environ if env is None else env
        self.timeout = float(timeout)
        self.router_store = router_store

    def _request(self, method, path, body=None, *, mutation=False):
        svc = _read_service_info(self.env)
        token = base64.b64encode(f"opencode:{svc['password']}".encode('utf-8')).decode('ascii')
        headers = {'Authorization': f'Basic {token}', 'Accept': 'application/json'}
        data = None
        if body is not None:
            data = json.dumps(body, allow_nan=False).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(svc['url'] + path, data=data, headers=headers, method=method)
        try:
            with LOOPBACK_OPENER.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            # Never include Authorization or password text in errors.
            detail = ' (redirect refused)' if 300 <= exc.code < 400 else ''
            # The service has received the request. An HTTP error does not
            # prove that a synthetic submission was never accepted.
            raise TransportError(
                f'OpenCode HTTP {exc.code} on {method} {path}{detail}',
                uncertain=bool(mutation),
            ) from None
        except Exception as exc:
            sb = is_sandbox_error(exc)
            raise TransportError(
                f'OpenCode transport error on {method} {path}: {type(exc).__name__}',
                uncertain=bool(mutation and not sb),
                sandbox_blocked=sb,
            ) from None

    @staticmethod
    def _unwrap(payload):
        if isinstance(payload, dict) and 'data' in payload:
            return payload['data']
        return payload

    def _active_ids(self):
        raw = self._unwrap(self._request('GET', '/api/session/active'))
        if isinstance(raw, dict):
            return set(raw.keys())
        if isinstance(raw, list):
            return {x.get('id') for x in raw if isinstance(x, dict) and isinstance(x.get('id'), str)}
        return set()

    @staticmethod
    def _session_dir(info):
        loc = info.get('location')
        if isinstance(loc, dict) and loc.get('directory'):
            return loc['directory']
        return info.get('directory')

    def discover(self, project_root=None, registered_ids=None):
        try:
            active = self._active_ids()
            raw_list = self._unwrap(self._request('GET', '/api/session?parentID=null&archived=false'))
        except TransportError as exc:
            if exc.sandbox_blocked:
                raise
            return []
        if not isinstance(raw_list, list):
            return []
        reg = set(registered_ids or ())
        if self.router_store is not None:
            try:
                now = time.time()
                for row in self.router_store.list_presence(project_root=project_root, runtime='opencode'):
                    if has_fresh_registration(row, now=now):
                        reg.add(row['session_id'])
            except Exception:
                pass
        eligible = active | reg
        found = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            sid = item.get('id')
            if not isinstance(sid, str) or sid not in eligible:
                continue
            if item.get('parentID') is not None or item.get('revert') is not None:
                continue
            if isinstance(item.get('time'), dict) and item['time'].get('archived'):
                continue
            cwd = self._session_dir(item)
            proj = canonical_project(cwd) if cwd else None
            if project_root is not None and proj != project_root:
                continue
            status = 'active' if sid in active else 'idle'
            found.append({
                'runtime': 'opencode',
                'session_id': sid,
                'cwd': cwd,
                'project_root': proj,
                'status': status,
                'can_accept_input': True,
            })
        return found

    def inspect(self, session_id):
        try:
            info = self._unwrap(self._request('GET', f'/api/session/{urllib.parse.quote(session_id, safe="")}'))
        except TransportError as exc:
            if exc.sandbox_blocked:
                raise
            return {
                'runtime': 'opencode',
                'session_id': session_id,
                'status': 'unreachable',
                'can_accept_input': False,
                'error': str(exc),
            }
        if not isinstance(info, dict) or info.get('id') != session_id:
            return {'runtime': 'opencode', 'session_id': session_id, 'status': 'unreachable', 'can_accept_input': False}
        if info.get('parentID') is not None or info.get('revert') is not None:
            return {'runtime': 'opencode', 'session_id': session_id, 'status': 'unreachable', 'can_accept_input': False}
        if isinstance(info.get('time'), dict) and info['time'].get('archived'):
            return {'runtime': 'opencode', 'session_id': session_id, 'status': 'unreachable', 'can_accept_input': False}
        try:
            active = self._active_ids()
            perms = self._unwrap(self._request('GET', f'/api/session/{urllib.parse.quote(session_id, safe="")}/permission'))
            forms = self._unwrap(self._request('GET', f'/api/session/{urllib.parse.quote(session_id, safe="")}/form'))
        except TransportError as exc:
            if exc.sandbox_blocked:
                raise
            return {'runtime': 'opencode', 'session_id': session_id, 'status': 'unreachable', 'can_accept_input': False}
        waiting = bool(perms) or bool(forms)
        status = 'waiting' if waiting else ('active' if session_id in active else 'idle')
        cwd = self._session_dir(info)
        return {
            'runtime': 'opencode',
            'session_id': session_id,
            'cwd': cwd,
            'project_root': canonical_project(cwd) if cwd else None,
            'status': status,
            'native_active': session_id in active,
            'can_accept_input': status in ('idle', 'active'),
            'tokens': info.get('tokens'),
        }

    @staticmethod
    def _native_id(event_id):
        return 'msg_' + uuid.UUID(str(event_id)).hex

    def send(self, session_id, event_id, text, allow_busy=True):
        info = self.inspect(session_id)
        if info['status'] == 'waiting':
            raise TransportError(f'OpenCode session {session_id} is waiting on permission/form', deferred='waiting')
        if info['status'] not in ('idle', 'active') or not info.get('can_accept_input'):
            raise TransportError(f'OpenCode session {session_id} is unreachable')
        if not allow_busy and info['status'] != 'idle':
            raise TransportError(f'OpenCode session {session_id} is busy')
        native_id = self._native_id(event_id)
        payload = {
            'id': native_id,
            'text': text,
            'description': 'PA2S peer board message',
            'delivery': 'queue',
            'resume': True,
        }
        self._request(
            'POST',
            f'/api/session/{urllib.parse.quote(session_id, safe="")}/synthetic',
            body=payload,
            mutation=True,
        )
        return {'status': 'delivered', 'event_id': str(event_id), 'native_msg_id': native_id}

    def reconcile(self, session_id, event_id):
        native_id = self._native_id(event_id)
        quoted = urllib.parse.quote(session_id, safe='')
        inbox = self._unwrap(self._request('GET', f'/api/session/{quoted}/inbox'))
        if isinstance(inbox, list):
            for item in inbox:
                if isinstance(item, dict) and item.get('id') == native_id:
                    return {'status': 'delivered', 'location': 'queue', 'event_id': str(event_id), 'native_msg_id': native_id}
        try:
            msg = self._unwrap(self._request('GET', f'/api/session/{quoted}/message/{urllib.parse.quote(native_id, safe="")}'))
            if isinstance(msg, dict) and msg.get('id') == native_id:
                return {'status': 'delivered', 'location': 'history', 'event_id': str(event_id), 'native_msg_id': native_id}
        except TransportError as exc:
            if 'HTTP 404' not in str(exc):
                raise
        return {'status': 'absent', 'event_id': str(event_id), 'absence_is_not_permission_to_resend': True}

    def read_usage(self, session_id):
        info = self.inspect(session_id)
        tokens = info.get('tokens')
        if isinstance(tokens, int) and tokens >= 0:
            return int(tokens)
        if isinstance(tokens, dict):
            if isinstance(tokens.get('total'), int) and tokens['total'] >= 0:
                return int(tokens['total'])
            total = 0
            saw = False
            for key in ('input', 'output', 'reasoning'):
                val = tokens.get(key)
                if isinstance(val, int) and val >= 0:
                    total += val
                    saw = True
            cache = tokens.get('cache')
            if isinstance(cache, dict):
                for key in ('read', 'write'):
                    val = cache.get(key)
                    if isinstance(val, int) and val >= 0:
                        total += val
                        saw = True
            if saw:
                return total
        return None
