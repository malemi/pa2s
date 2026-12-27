"""Antigravity CLI (agy 1.6.x) stdlib NativeTransport using presence locks, ConversationService and agentapi."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from ..store import canonical_project
from . import LOOPBACK_OPENER, TransportError, is_sandbox_error

_SAFE_SESSION_ID_RE = re.compile(r'^[A-Za-z0-9._-]+$')


def _validate_agy_session_id(session_id):
    if (
        not isinstance(session_id, str)
        or not session_id
        or len(session_id) > 128
        or session_id in ('.', '..')
        or not _SAFE_SESSION_ID_RE.match(session_id)
    ):
        raise TransportError('invalid Antigravity conversation ID')
    return session_id


def _agy_home(env=None):
    env = os.environ if env is None else env
    base = Path(env['HOME']).expanduser() if env.get('HOME') else Path.home()
    return (base / '.gemini' / 'antigravity-cli').absolute()


def _assert_loopback_address(ls_address):
    if not isinstance(ls_address, str) or ':' not in ls_address:
        raise TransportError('invalid Antigravity LS address')
    parsed = urllib.parse.urlsplit('http://' + ls_address.strip())
    if parsed.hostname not in ('127.0.0.1', 'localhost') or not parsed.port:
        raise TransportError('Antigravity LS address must be local loopback host:port')
    return f'{parsed.hostname}:{parsed.port}'


def is_presence_locked(conversation_id, *, env=None):
    """Non-intrusive check whether agy holds a presence lock for conversation_id."""
    try:
        conversation_id = _validate_agy_session_id(conversation_id)
    except TransportError:
        return False
    pres_dir = _agy_home(env) / 'presence'
    lock_path = pres_dir / f'{conversation_id}.lock'
    if lock_path.parent != pres_dir:
        return False
    for part in [lock_path, *lock_path.parents]:
        if part.is_symlink():
            return False
    if not lock_path.is_file():
        return False
    try:
        st = lock_path.lstat()
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        return False
    proc_locks = Path('/proc/locks')
    if sys.platform == 'linux' and proc_locks.is_file():
        try:
            major = os.major(st.st_dev)
            minor = os.minor(st.st_dev)
            needle = f'{major:02x}:{minor:02x}:{st.st_ino}'
            needle_alt = f'{major:x}:{minor:x}:{st.st_ino}'
            for line in proc_locks.read_text(encoding='utf-8', errors='replace').splitlines():
                parts = line.split()
                if len(parts) >= 6 and parts[5] in (needle, needle_alt):
                    return True
            return False
        except OSError:
            pass
    # Portable fallback on non-Linux: non-blocking read probe, releasing immediately if acquired.
    try:
        fd = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    finally:
        os.close(fd)


def _load_summaries_meta(env=None):
    """Safely read root/child and workspace metadata from conversation_summaries.db without sidecars."""
    db_path = _agy_home(env) / 'conversation_summaries.db'
    if db_path.is_symlink() or not db_path.is_file():
        return {}
    with tempfile.TemporaryDirectory(prefix='pa2s-agy-sum-') as tmpdir:
        copy_path = Path(tmpdir) / 'summaries.db'
        try:
            shutil.copy2(db_path, copy_path)
            for suffix in ('-wal', '-shm'):
                src_sc = Path(str(db_path) + suffix)
                if src_sc.is_file() and not src_sc.is_symlink():
                    shutil.copy2(src_sc, Path(str(copy_path) + suffix))
        except OSError:
            return {}
        conn = None
        try:
            conn = sqlite3.connect(str(copy_path), timeout=2.0)
            conn.row_factory = sqlite3.Row
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            meta = {}
            if 'conversation_summaries' in tables:
                cols = {r[1] for r in conn.execute('PRAGMA table_info(conversation_summaries)').fetchall()}
                if 'conversation_id' in cols:
                    sel = [c for c in ('conversation_id', 'parent_conversation_id', 'nesting_depth', 'workspace_uris') if c in cols]
                    for row in conn.execute(f"SELECT {', '.join(sel)} FROM conversation_summaries").fetchall():
                        cid = row['conversation_id']
                        parent = row['parent_conversation_id'] if 'parent_conversation_id' in cols else None
                        depth = row['nesting_depth'] if 'nesting_depth' in cols else 0
                        uris_raw = row['workspace_uris'] if 'workspace_uris' in cols else None
                        workspaces = []
                        if isinstance(uris_raw, str) and uris_raw.strip():
                            try:
                                parsed = json.loads(uris_raw)
                                if isinstance(parsed, list):
                                    workspaces = [str(u) for u in parsed]
                            except ValueError:
                                workspaces = [uris_raw]
                        meta[cid] = {
                            'is_child': bool(parent) or (isinstance(depth, int) and depth > 0),
                            'workspaces': workspaces,
                        }
            if 'conversation_parents' in tables:
                pcols = {r[1] for r in conn.execute('PRAGMA table_info(conversation_parents)').fetchall()}
                if {'conversation_id', 'parent_conversation_id'}.issubset(pcols):
                    for row in conn.execute('SELECT conversation_id, parent_conversation_id FROM conversation_parents').fetchall():
                        if row['parent_conversation_id']:
                            entry = meta.setdefault(row['conversation_id'], {'is_child': True, 'workspaces': []})
                            entry['is_child'] = True
            return meta
        except sqlite3.Error:
            return {}
        finally:
            if conn is not None:
                conn.close()


def _workspace_projects(workspaces):
    projects = []
    for uri in workspaces or []:
        path = uri[len('file://'):] if uri.startswith('file://') else uri
        path = urllib.parse.unquote(path)
        if path:
            try:
                projects.append(canonical_project(path))
            except Exception:
                projects.append(path)
    return projects


class AgyBoardTransport:
    runtime = 'agy'

    def __init__(self, *, agy_path='agy', timeout=10, env=None, router_store=None):
        self.env = os.environ if env is None else env
        self.agy_path = agy_path
        self.timeout = float(timeout)
        self.router_store = router_store

    def _endpoint_for(self, session_id, endpoint=None):
        if isinstance(endpoint, dict) and endpoint:
            return endpoint
        if self.router_store is not None:
            rec = self.router_store.get_presence_private('agy', session_id)
            if rec and isinstance(rec.get('endpoint'), dict) and rec['endpoint']:
                return rec['endpoint']
        return None

    def _get_conversation(self, session_id, endpoint):
        addr = _assert_loopback_address(endpoint.get('ls_address'))
        csrf = endpoint.get('csrf_token')
        if not isinstance(csrf, str) or not csrf:
            raise TransportError('Antigravity LS endpoint missing CSRF token')
        body = json.dumps({'conversationId': session_id}).encode('utf-8')
        req = urllib.request.Request(
            f'http://{addr}/product.v1.ConversationService/GetConversation',
            data=body,
            headers={
                'Content-Type': 'application/json',
                'Connect-Protocol-Version': '1',
                'x-antigravity-csrf-token': csrf,
            },
            method='POST',
        )
        try:
            with LOOPBACK_OPENER.open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            detail = ' (redirect refused)' if 300 <= exc.code < 400 else ''
            raise TransportError(f'Antigravity ConversationService HTTP {exc.code}{detail}') from None
        except Exception as exc:
            raise TransportError(
                f'Antigravity ConversationService error: {type(exc).__name__}',
                sandbox_blocked=is_sandbox_error(exc),
            ) from None

    @staticmethod
    def _map_run_state(run_state):
        if run_state == 'RUN_STATE_IDLE':
            return 'idle'
        if run_state == 'RUN_STATE_RUNNING':
            return 'active'
        if run_state == 'RUN_STATE_CANCELLING':
            return 'waiting'
        return 'unreachable'

    def discover(self, project_root=None):
        pdir = _agy_home(self.env) / 'presence'
        if not pdir.is_dir() or pdir.is_symlink():
            return []
        summaries = _load_summaries_meta(self.env)
        registered = {}
        if self.router_store is not None:
            try:
                for row in self.router_store.list_presence(project_root=project_root, runtime='agy'):
                    registered[row['session_id']] = row
            except Exception:
                pass
        found = []
        for lock_file in sorted(pdir.glob('*.lock')):
            cid = lock_file.name[:-len('.lock')]
            if not is_presence_locked(cid, env=self.env):
                continue
            smeta = summaries.get(cid)
            if smeta and smeta.get('is_child'):
                continue
            reg = registered.get(cid)
            projects = _workspace_projects(smeta.get('workspaces') if smeta else [])
            proj = reg['project_root'] if reg else (projects[0] if projects else None)
            if project_root is not None and proj != project_root and project_root not in projects:
                continue
            ep = self._endpoint_for(cid)
            status = 'endpoint_unregistered'
            can_accept = False
            if ep and ep.get('ls_address') and ep.get('csrf_token'):
                try:
                    conv = self._get_conversation(cid, ep)
                    state_obj = conv.get('state') if isinstance(conv, dict) else None
                    if not state_obj and isinstance(conv.get('conversation'), dict):
                        state_obj = conv['conversation'].get('state')
                    status = self._map_run_state((state_obj or {}).get('runState'))
                    can_accept = status in ('idle', 'active')
                except TransportError:
                    status = 'unreachable'
            found.append({
                'runtime': 'agy',
                'session_id': cid,
                'cwd': reg.get('cwd') if reg else None,
                'project_root': proj,
                'status': status,
                'can_accept_input': can_accept,
            })
        return found

    def inspect(self, session_id, endpoint=None):
        if not is_presence_locked(session_id, env=self.env):
            return {
                'runtime': 'agy',
                'session_id': session_id,
                'status': 'unreachable',
                'can_accept_input': False,
            }
        summaries = _load_summaries_meta(self.env)
        if summaries.get(session_id, {}).get('is_child'):
            return {
                'runtime': 'agy',
                'session_id': session_id,
                'status': 'unreachable',
                'can_accept_input': False,
            }
        ep = self._endpoint_for(session_id, endpoint=endpoint)
        if not ep or not ep.get('ls_address') or not ep.get('csrf_token'):
            return {
                'runtime': 'agy',
                'session_id': session_id,
                'status': 'endpoint_unregistered',
                'can_accept_input': False,
            }
        try:
            conv = self._get_conversation(session_id, ep)
        except TransportError as exc:
            if exc.sandbox_blocked:
                raise
            return {
                'runtime': 'agy',
                'session_id': session_id,
                'status': 'unreachable',
                'can_accept_input': False,
                'error': str(exc),
            }
        state_obj = conv.get('state') if isinstance(conv, dict) else None
        if not state_obj and isinstance(conv.get('conversation'), dict):
            state_obj = conv['conversation'].get('state')
        mapped = self._map_run_state((state_obj or {}).get('runState'))
        return {
            'runtime': 'agy',
            'session_id': session_id,
            'status': mapped,
            'can_accept_input': mapped in ('idle', 'active'),
        }

    def send(self, session_id, event_id, text, allow_busy=True, endpoint=None):
        ep = self._endpoint_for(session_id, endpoint=endpoint)
        info = self.inspect(session_id, endpoint=ep)
        if info['status'] == 'waiting':
            raise TransportError(f'Antigravity session {session_id} is cancelling/waiting', deferred='waiting')
        if info['status'] not in ('idle', 'active') or not info.get('can_accept_input'):
            raise TransportError(f'Antigravity session {session_id} is {info["status"]}')
        if not allow_busy and info['status'] != 'idle':
            raise TransportError(f'Antigravity session {session_id} is busy')
        addr = _assert_loopback_address(ep.get('ls_address'))
        csrf = ep.get('csrf_token')
        exe = self.agy_path if os.path.isabs(self.agy_path) else shutil.which(self.agy_path, path=self.env.get('PATH'))
        if not exe:
            raise TransportError('agy executable unavailable')
        child_env = dict(self.env)
        child_env['ANTIGRAVITY_LS_ADDRESS'] = addr
        child_env['ANTIGRAVITY_CSRF_TOKEN'] = csrf
        try:
            res = subprocess.run(
                [exe, 'agentapi', 'send-message', '--title=PA2S board message', session_id, text],
                # Do not let decoding incidental output hide the child's actual
                # return code after a possible native submission.
                capture_output=True, timeout=self.timeout, env=child_env,
            )
        except subprocess.TimeoutExpired:
            raise TransportError('agy agentapi send-message timed out', uncertain=True) from None
        except Exception as exc:
            raise TransportError(
                f'agy agentapi send-message failed: {type(exc).__name__}',
                sandbox_blocked=is_sandbox_error(exc),
            ) from None
        if res.returncode != 0:
            err_line = (res.stderr or res.stdout or b'').decode('utf-8', errors='replace').strip().splitlines()[:1]
            detail = err_line[0] if err_line else f'exit {res.returncode}'
            # Redact CSRF token if any downstream output echoed it.
            detail = detail.replace(csrf, '[REDACTED]')
            # A nonzero process exit does not prove that the native service
            # rejected the submission before accepting the message.
            raise TransportError(f'agy agentapi send-message failed: {detail}', uncertain=True)
        return {'status': 'delivered', 'event_id': str(event_id), 'native_msg_id': str(event_id)}

    def _transcript_path(self, session_id):
        cid = _validate_agy_session_id(session_id)
        brain_dir = _agy_home(self.env) / 'brain'
        session_dir = brain_dir / cid
        if session_dir.parent != brain_dir:
            raise TransportError('invalid Antigravity conversation ID')
        return session_dir / '.system_generated' / 'logs' / 'transcript_full.jsonl'

    def reconcile(self, session_id, event_id):
        path = self._transcript_path(session_id)
        for part in [path, *path.parents]:
            if part.is_symlink():
                return {'status': 'absent', 'event_id': str(event_id), 'absence_is_not_permission_to_resend': True}
        if not path.is_file():
            return {'status': 'absent', 'event_id': str(event_id), 'absence_is_not_permission_to_resend': True}
        try:
            with path.open('r', encoding='utf-8', errors='replace') as handle:
                for line in handle:
                    line = line.strip()
                    if not line or str(event_id) not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if rec.get('type') == 'SYSTEM_MESSAGE' and str(event_id) in str(rec.get('content', '')):
                        return {'status': 'delivered', 'location': 'history', 'event_id': str(event_id)}
        except OSError as exc:
            raise TransportError(f'cannot read agy transcript: {exc}', uncertain=True) from None
        return {'status': 'absent', 'event_id': str(event_id), 'absence_is_not_permission_to_resend': True}

    def read_usage(self, session_id):
        try:
            path = self._transcript_path(session_id)
        except TransportError:
            return None
        for part in [path, *path.parents]:
            if part.is_symlink():
                return None
        if not path.is_file():
            return None
        total = 0
        saw = False
        try:
            with path.open('r', encoding='utf-8', errors='replace') as handle:
                for line in handle:
                    if 'PLANNER_RESPONSE' not in line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if rec.get('type') != 'PLANNER_RESPONSE':
                        continue
                    for key in ('input_tokens', 'cache_read_tokens', 'output_tokens'):
                        val = rec.get(key)
                        if isinstance(val, int) and val >= 0:
                            total += val
                            saw = True
        except OSError:
            return None
        return total if saw else None
