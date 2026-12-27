"""Claude Code board transport wrapper reusing claude/supervision/transport.py::NativeTransport."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from ..store import canonical_project
from . import TransportError, is_sandbox_error, kit_roots

_MODULE_CACHE = {}


def _load_claude_transport_module(install_root=None, env=None):
    candidates = []
    for root in kit_roots(install_root=install_root, env=env):
        candidates.append(root / 'supervision' / 'claude_transport.py')
        candidates.append(root / 'claude' / 'supervision' / 'transport.py')
    for candidate in candidates:
        if candidate.is_file():
            key = str(candidate)
            if key in _MODULE_CACHE:
                return _MODULE_CACHE[key]
            spec = importlib.util.spec_from_file_location('pa2s_board_claude_native', candidate)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _MODULE_CACHE[key] = mod
                return mod
    raise TransportError('Claude native transport module not found')


class ClaudeBoardTransport:
    runtime = 'claude'

    def __init__(self, *, claude_path='claude', timeout=10, install_root=None, env=None, native=None):
        self.env = os.environ if env is None else env
        self.install_root = install_root
        self.timeout = float(timeout)
        self.claude_path = claude_path
        self._native = native

    def _get_native(self):
        if self._native is not None:
            return self._native
        mod = _load_claude_transport_module(self.install_root, self.env)
        native = mod.NativeTransport(claude_path=self.claude_path, timeout=self.timeout)
        config_dir = self.env.get('CLAUDE_CONFIG_DIR')
        if config_dir:
            native.config_dir = Path(config_dir).expanduser().absolute()
        self._native = native
        return native

    @staticmethod
    def _map_status(native_status):
        if native_status in ('idle', 'shell'):
            return 'idle'
        if native_status == 'busy':
            return 'active'
        if native_status == 'waiting':
            return 'waiting'
        return 'unreachable'

    def discover(self, project_root=None):
        if sys.platform != 'linux' and self._native is None:
            return []
        try:
            native = self._get_native()
        except TransportError:
            return []
        exe = native.claude_path or shutil.which(self.claude_path, path=self.env.get('PATH'))
        if not exe:
            return []
        try:
            res = subprocess.run(
                [exe, 'agents', '--json'],
                capture_output=True, text=True, timeout=min(self.timeout, 10.0), env=dict(self.env),
            )
            if res.returncode != 0 or not res.stdout.strip():
                return []
            agents = json.loads(res.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            if is_sandbox_error(exc):
                raise TransportError(str(exc), sandbox_blocked=True) from None
            return []
        if not isinstance(agents, list):
            return []

        found = []
        seen = set()
        for entry in agents:
            if not isinstance(entry, dict):
                continue
            sid = entry.get('sessionId')
            if not isinstance(sid, str) or not sid or sid in seen:
                continue
            seen.add(sid)
            try:
                meta = native.metadata(sid)
            except Exception:
                continue
            cwd = meta.get('cwd') or entry.get('cwd')
            proj = canonical_project(cwd) if cwd else None
            if project_root is not None and proj != project_root:
                continue
            native_st = meta.get('native_status')
            found.append({
                'runtime': 'claude',
                'session_id': sid,
                'cwd': cwd,
                'project_root': proj,
                'status': self._map_status(native_st),
                'native_status': native_st,
                'can_accept_input': bool(meta.get('canAcceptDirectInput')),
            })
        return found

    def inspect(self, session_id):
        native = self._get_native()
        try:
            meta = native.metadata(session_id)
        except Exception as exc:
            if is_sandbox_error(exc):
                raise TransportError(str(exc), sandbox_blocked=True) from None
            return {
                'runtime': 'claude',
                'session_id': session_id,
                'status': 'unreachable',
                'native_status': None,
                'can_accept_input': False,
                'error': str(exc),
            }
        native_st = meta.get('native_status')
        cwd = meta.get('cwd')
        return {
            'runtime': 'claude',
            'session_id': session_id,
            'cwd': cwd,
            'project_root': canonical_project(cwd) if cwd else None,
            'status': self._map_status(native_st),
            'native_status': native_st,
            'can_accept_input': bool(meta.get('canAcceptDirectInput')),
        }

    def send(self, session_id, event_id, text, allow_busy=True):
        info = self.inspect(session_id)
        if info['status'] == 'waiting':
            raise TransportError(f'Claude session {session_id} is waiting for user approval/input', deferred='waiting')
        if info['status'] not in ('idle', 'active') or not info.get('can_accept_input'):
            raise TransportError(f'Claude session {session_id} is unreachable ({info.get("native_status")})')
        native = self._get_native()
        try:
            res = native.send(session_id, event_id, text, allow_busy=allow_busy, priority='next')
        except Exception as exc:
            raise TransportError(
                str(exc),
                # Native DeliveryError distinguishes proved preflight failures.
                # An unclassified exception after entering native.send cannot
                # prove that the recipient never received the frame.
                uncertain=bool(getattr(exc, 'uncertain', True)),
                sandbox_blocked=is_sandbox_error(exc),
            ) from None
        return {
            'status': res.get('status', 'uncertain'),
            'event_id': event_id,
            'native_msg_id': res.get('native_submission_id') or event_id,
        }

    def reconcile(self, session_id, event_id):
        native = self._get_native()
        try:
            return native.reconcile(session_id, event_id)
        except Exception as exc:
            raise TransportError(str(exc), uncertain=True) from None

    def read_usage(self, session_id):
        native = self._get_native()
        try:
            obs = native.observe(session_id)
        except Exception:
            return None
        usage = obs.get('usage')
        if isinstance(usage, dict) and isinstance(usage.get('total'), int) and usage['total'] >= 0:
            return int(usage['total'])
        return None
