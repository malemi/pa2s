"""Codex board transport wrapper reusing codex/supervision/transport.py::NativeTransport."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import sys

from ..store import canonical_project
from . import TransportError, is_sandbox_error, kit_roots

_MODULE_CACHE = {}


def _private_runtime_root(env=None):
    env = os.environ if env is None else env
    explicit = (env.get('PA2S_SUPERVISION_RUNTIME') or env.get('MRCALL_SUPERVISION_RUNTIME') or '').strip()
    if explicit:
        return Path(explicit).expanduser().absolute()
    xdg = (env.get('XDG_STATE_HOME') or '').strip()
    base = Path(xdg).expanduser().absolute() if xdg else (Path.home() / '.local/state').absolute()
    return base / 'pa2s' / 'supervision' / 'runtime'


def _validated_websockets_site(root):
    """Validate supervision's owned websockets==16.1 venv in stdlib without importing supervision/store.py."""
    for part in [root, *root.parents]:
        if part.is_symlink():
            return None
    if not root.is_dir():
        return None
    try:
        info = root.lstat()
    except OSError:
        return None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or (stat.S_IMODE(info.st_mode) & 0o077):
        return None
    marker = root / '.pa2s-owned'
    if not marker.exists() and not marker.is_symlink():
        marker = root / '.ai-kit-owned'  # predecessor runtime ownership
    try:
        minfo = marker.lstat()
        if (
            not stat.S_ISREG(minfo.st_mode) or minfo.st_uid != os.getuid()
            or (stat.S_IMODE(minfo.st_mode) & 0o077) or minfo.st_nlink != 1
            or marker.read_text(encoding='utf-8') != 'supervision-runtime-v1\n'
        ):
            return None
    except OSError:
        return None
    python = root / 'bin' / 'python'
    if not python.is_file():
        return None
    try:
        res = subprocess.run(
            [
                str(python), '-I', '-c',
                "import importlib.metadata, sys, sysconfig; from pathlib import Path; "
                "site = Path(sysconfig.get_path('purelib')).resolve(); "
                "assert site.is_relative_to(Path(sys.argv[1]).resolve()); "
                "assert all((site / n).is_file() and (site / n).resolve().is_relative_to(site) "
                "for n in ('websockets/__init__.py', 'websockets/sync/__init__.py', 'websockets/sync/client.py')); "
                "from websockets.sync.client import unix_connect; "
                "assert importlib.metadata.version('websockets') == '16.1'; "
                "print(site)",
                str(root),
            ],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    site = Path(res.stdout.strip())
    if not site.is_absolute() or not site.is_dir():
        return None
    return str(site)


def _ensure_websockets(env=None):
    try:
        if importlib.util.find_spec('websockets.sync.client') is not None:
            return
    except ModuleNotFoundError:
        pass
    site = _validated_websockets_site(_private_runtime_root(env))
    if not site:
        raise TransportError(
            'Codex transport requires websockets==16.1; run supervision/runtime.py setup to prepare its private venv'
        )
    if site not in sys.path:
        sys.path.insert(0, site)
    importlib.invalidate_caches()


def _load_codex_transport_module(install_root=None, env=None):
    candidates = []
    for root in kit_roots(install_root=install_root, env=env):
        candidates.append(root / 'supervision' / 'codex_transport.py')
        candidates.append(root / 'codex' / 'supervision' / 'transport.py')
    for candidate in candidates:
        if candidate.is_file():
            key = str(candidate)
            if key in _MODULE_CACHE:
                return _MODULE_CACHE[key]
            spec = importlib.util.spec_from_file_location('pa2s_board_codex_native', candidate)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _MODULE_CACHE[key] = mod
                return mod
    raise TransportError('Codex native transport module not found')


class CodexBoardTransport:
    runtime = 'codex'

    def __init__(self, *, codex_path='codex', timeout=10, socket_path=None,
                 install_root=None, env=None, native=None):
        self.env = os.environ if env is None else env
        self.install_root = install_root
        self.timeout = float(timeout)
        self.codex_path = codex_path
        self.socket_path = socket_path
        self._native = native

    def _get_native(self):
        if self._native is not None:
            return self._native
        _ensure_websockets(self.env)
        mod = _load_codex_transport_module(self.install_root, self.env)
        self._native = mod.NativeTransport(
            codex_path=self.codex_path, timeout=self.timeout, socket_path=self.socket_path
        )
        return self._native

    @staticmethod
    def _loaded_ids(native, ws, deadline):
        rpc = lambda method, params: native._rpc(ws, deadline, method, params)
        ids = []
        for page in native._pages(rpc, 'thread/loaded/list', {'limit': 100}):
            for item in page:
                if isinstance(item, str):
                    ids.append(item)
                elif isinstance(item, dict) and isinstance(item.get('id'), str):
                    ids.append(item['id'])
        return ids

    @staticmethod
    def _map_status(status_obj):
        if not isinstance(status_obj, dict):
            return 'unreachable'
        st_type = status_obj.get('type')
        flags = list(status_obj.get('activeFlags') or [])
        if any(isinstance(f, str) and f.startswith('waiting') for f in flags):
            return 'waiting'
        if st_type == 'idle':
            return 'idle'
        if st_type == 'active':
            return 'active'
        return 'unreachable'

    def discover(self, project_root=None):
        try:
            native = self._get_native()
            ws, deadline = native._session()
        except Exception as exc:
            if is_sandbox_error(exc):
                raise TransportError(str(exc), sandbox_blocked=True) from None
            return []
        found = []
        try:
            for tid in self._loaded_ids(native, ws, deadline):
                try:
                    meta = native._metadata(ws, deadline, tid)
                except Exception:
                    continue
                if meta.get('parentThreadId') is not None or meta.get('canAcceptDirectInput') is not True:
                    continue
                mapped = self._map_status(meta.get('status'))
                if mapped == 'unreachable':
                    continue
                cwd = meta.get('cwd')
                proj = canonical_project(cwd) if cwd else None
                if project_root is not None and proj != project_root:
                    continue
                found.append({
                    'runtime': 'codex',
                    'session_id': tid,
                    'cwd': cwd,
                    'project_root': proj,
                    'status': mapped,
                    'can_accept_input': True,
                })
        finally:
            ws.close()
        return found

    def inspect(self, session_id):
        native = self._get_native()
        try:
            ws, deadline = native._session()
        except Exception as exc:
            if is_sandbox_error(exc):
                raise TransportError(str(exc), sandbox_blocked=True) from None
            return {
                'runtime': 'codex',
                'session_id': session_id,
                'status': 'unreachable',
                'can_accept_input': False,
                'error': str(exc),
            }
        try:
            loaded = set(self._loaded_ids(native, ws, deadline))
            if session_id not in loaded:
                return {
                    'runtime': 'codex',
                    'session_id': session_id,
                    'status': 'notLoaded',
                    'can_accept_input': False,
                }
            meta = native._metadata(ws, deadline, session_id)
        except Exception as exc:
            return {
                'runtime': 'codex',
                'session_id': session_id,
                'status': 'unreachable',
                'can_accept_input': False,
                'error': str(exc),
            }
        finally:
            ws.close()
        if meta.get('parentThreadId') is not None or meta.get('canAcceptDirectInput') is not True:
            return {
                'runtime': 'codex',
                'session_id': session_id,
                'status': 'unreachable',
                'can_accept_input': False,
            }
        mapped = self._map_status(meta.get('status'))
        cwd = meta.get('cwd')
        return {
            'runtime': 'codex',
            'session_id': session_id,
            'cwd': cwd,
            'project_root': canonical_project(cwd) if cwd else None,
            'status': mapped,
            'can_accept_input': mapped in ('idle', 'active'),
        }

    def send(self, session_id, event_id, text, allow_busy=True):
        info = self.inspect(session_id)
        if info['status'] == 'waiting':
            raise TransportError(f'Codex session {session_id} is waiting for approval/input', deferred='waiting')
        if info['status'] not in ('idle', 'active') or not info.get('can_accept_input'):
            raise TransportError(f'Codex session {session_id} is {info["status"]} (not loaded or not direct-input)')
        native = self._get_native()
        try:
            res = native.send(session_id, event_id, text, allow_busy=allow_busy)
        except Exception as exc:
            raise TransportError(
                str(exc),
                # A malformed acknowledgement or connection cleanup can fail
                # after queue/add. Preserve explicit native DeliveryError
                # classification; otherwise the submission is unknown.
                uncertain=bool(getattr(exc, 'uncertain', True)),
                sandbox_blocked=is_sandbox_error(exc),
            ) from None
        return {
            'status': res.get('status', 'delivered'),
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
