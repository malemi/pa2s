"""Antigravity CLI (`agy`) transcript and prompt-history reader (reader interface in reader.py)."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import urllib.parse
import weakref

from . import checkpoint as _checkpoint, match, origin as _origin, paths
from .reader import Compaction, Message, PromptEntry, ReaderError, ScanResult, Turn, finding, session_file


CLIENT = 'agy'
# Interactive TUI runs write prompt history (`history.jsonl`); headless `-p` runs write none.
# Like Claude Code, that makes `agy` a complete-history client under origin rule 4 so unmatched
# non-TUI messages become `unknown` rather than promoted by rule 5's post-activation fallback.
COMPLETE_HISTORY = True

_USER_REQUEST_RE = re.compile(r'<USER_REQUEST>\r?\n?(.*?)\r?\n?</USER_REQUEST>', re.DOTALL)
_METADATA_RE = re.compile(r'<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>', re.DOTALL)
_RENAME_RE = re.compile(r'^/rename\s+(.+)$', re.DOTALL)
# Match each tag to its own closing tag: a mixed-brand partial envelope is not a kit message.
_KIT_ENVELOPE_SUB = '(' + '|'.join(
    rf'<{tag} kind="(?:' + '|'.join(_origin.ENVELOPE_KINDS)
    + rf')">(?:(?!</{tag}>).)*</{tag}>'
    for tag in ('pa2s-memory', 'mrcall-kit-memory')
) + ')'
_STOP_KIT_ENVELOPE_RE = re.compile(
    r'^(?:The following is a <SYSTEM_MESSAGE>[^\n]*\n+\s*'
    r'<SYSTEM_MESSAGE>\s*'
    r'Stop hook blocked termination:\s*'
    + _KIT_ENVELOPE_SUB
    + r'\s*</SYSTEM_MESSAGE>'
    + r'|<SYSTEM_MESSAGE>\s*'
    r'Stop hook blocked termination:\s*'
    + _KIT_ENVELOPE_SUB
    + r'\s*</SYSTEM_MESSAGE>'
    + r'|Stop hook blocked termination:\s*'
    + _KIT_ENVELOPE_SUB
    + r'|'
    + _KIT_ENVELOPE_SUB
    + r')\s*$',
    re.DOTALL,
)
_KNOWN_STEP_TYPES = {'USER_INPUT', 'PLANNER_RESPONSE', 'SYSTEM_MESSAGE', 'CHECKPOINT', 'GENERIC'}
_FILE_WRITE_TOOLS = {
    'write_file',
    'edit_file',
    'write_to_file',
    'replace_file_content',
    'multi_replace_file_content',
}


def _parse_timestamp(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num / 1000.0 if abs(num) > 1e11 else num
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            num = float(text)
            return num / 1000.0 if abs(num) > 1e11 else num
        except ValueError:
            pass
        try:
            iso = text[:-1] + '+00:00' if text.endswith('Z') else text
            return datetime.datetime.fromisoformat(iso).timestamp()
        except ValueError:
            return None
    return None


def _unwrap_stop_kit_envelope(text):
    """Extract the memory envelope when the entire SYSTEM_MESSAGE wraps only a kit envelope."""
    match_obj = _STOP_KIT_ENVELOPE_RE.match(text)
    if not match_obj:
        return None
    for group in match_obj.groups():
        if group is not None:
            return group
    return None


def _uri_to_path(uri):
    if not isinstance(uri, str) or not uri.strip():
        return None
    if uri.lstrip().startswith('file://'):
        parsed = urllib.parse.urlparse(uri.strip())
        return urllib.parse.unquote(parsed.path) or None
    return uri


def _agy_home_from_transcript(path):
    """Return `<agy_home>` when `path` sits at `<agy_home>/brain/<uuid>/.system_generated/logs/transcript_full.jsonl`."""
    resolved = Path(path)
    if (
        len(resolved.parts) >= 5
        and resolved.parent.name == 'logs'
        and resolved.parents[1].name == '.system_generated'
        and resolved.parents[3].name == 'brain'
    ):
        return resolved.parents[4]
    return None


def _is_owned_regular(path):
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()


class _TempSnapshotConnection:
    """Proxy a read-only SQLite connection backed by a temporary snapshot copy and clean it up on close."""

    def __init__(self, conn, tmpdir):
        self._conn = conn
        self._tmpdir = tmpdir
        self._finalizer = weakref.finalize(self, tmpdir.cleanup)

    def execute(self, *args, **kwargs):
        return self._conn.execute(*args, **kwargs)

    def close(self):
        try:
            self._conn.close()
        finally:
            self._finalizer()

    def __getattr__(self, name):
        return getattr(self._conn, name)


_SNAPSHOT_ATTEMPTS = 5


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _read_owned_regular_sha256(path, label):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise
    except OSError as error:
        raise ReaderError(f'agy {label} unreadable: {error}') from error
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ReaderError(f'agy {label} ownership/type refused: {path}')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(str(path), flags)
    except FileNotFoundError:
        raise
    except OSError as error:
        raise ReaderError(f'agy {label} unreadable: {error}') from error
    try:
        finfo = os.fstat(fd)
        if not stat.S_ISREG(finfo.st_mode) or finfo.st_uid != os.getuid():
            raise ReaderError(f'agy {label} ownership/type refused: {path}')
    except Exception:
        os.close(fd)
        raise
    h = hashlib.sha256()
    with os.fdopen(fd, 'rb') as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return (finfo.st_ino, finfo.st_size, h.hexdigest())


def _read_optional_owned_regular_sha256(path, label):
    if path.is_symlink():
        raise ReaderError(f'agy {label} ownership/type refused: {path}')
    try:
        return _read_owned_regular_sha256(path, label)
    except FileNotFoundError:
        return None


def _connect_summaries_snapshot(db_path, wal_path):
    journal_path = Path(str(db_path) + '-journal')
    tmpdir = None
    try:
        tmpdir = tempfile.TemporaryDirectory(prefix='agy-summaries-')
        tmp_dir = Path(tmpdir.name)
        tmp_db = tmp_dir / 'conversation_summaries.db'
        tmp_wal = tmp_dir / 'conversation_summaries.db-wal'
        tmp_journal = tmp_dir / 'conversation_summaries.db-journal'
        for _ in range(_SNAPSHOT_ATTEMPTS):
            tmp_db.unlink(missing_ok=True)
            tmp_wal.unlink(missing_ok=True)
            tmp_journal.unlink(missing_ok=True)
            wal_before = _read_optional_owned_regular_sha256(wal_path, 'conversation_summaries.db-wal')
            journal_before = _read_optional_owned_regular_sha256(journal_path, 'conversation_summaries.db-journal')
            db_before = _read_owned_regular_sha256(db_path, 'conversation_summaries.db')
            try:
                shutil.copyfile(db_path, tmp_db)
                if wal_before is not None:
                    shutil.copyfile(wal_path, tmp_wal)
                if journal_before is not None:
                    shutil.copyfile(journal_path, tmp_journal)
                wal_after = _read_optional_owned_regular_sha256(wal_path, 'conversation_summaries.db-wal')
                journal_after = _read_optional_owned_regular_sha256(journal_path, 'conversation_summaries.db-journal')
                db_after = _read_owned_regular_sha256(db_path, 'conversation_summaries.db')
            except FileNotFoundError:
                continue
            if (
                db_before == db_after
                and wal_before == wal_after
                and journal_before == journal_after
                and _file_sha256(tmp_db) == db_after[2]
                and (wal_after is None or _file_sha256(tmp_wal) == wal_after[2])
                and (journal_after is None or _file_sha256(tmp_journal) == journal_after[2])
            ):
                conn = sqlite3.connect(str(tmp_db), timeout=10.0)
                conn.execute('PRAGMA busy_timeout=10000')
                conn.execute('SELECT 1').fetchone()
                return _TempSnapshotConnection(conn, tmpdir)
        raise ReaderError('agy conversation_summaries.db changed during snapshot copy')
    except ReaderError:
        if tmpdir is not None:
            tmpdir.cleanup()
        raise
    except (OSError, sqlite3.Error) as error:
        if tmpdir is not None:
            tmpdir.cleanup()
        raise ReaderError('agy conversation_summaries.db unreadable: ' + str(error)) from error


def _connect_summaries_ro(db_path):
    """Open `conversation_summaries.db` read-only via a verified snapshot without touching source sidecars."""
    try:
        info = db_path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ReaderError('agy conversation_summaries.db unreadable: ' + str(error)) from error
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ReaderError('agy conversation_summaries.db ownership/type refused: ' + str(db_path))
    return _connect_summaries_snapshot(db_path, Path(str(db_path) + '-wal'))


def _load_summaries_meta(agy_home, require_db=False):
    """Return `(subagent_ids, workspaces_by_id)` from `conversation_summaries.db` read-only."""
    subagents = set()
    workspaces = {}
    if agy_home is None:
        if require_db:
            raise ReaderError('agy conversation_summaries.db missing: agy_home unset')
        return subagents, workspaces
    db_path = Path(agy_home) / 'conversation_summaries.db'
    conn = _connect_summaries_ro(db_path)
    if conn is None:
        if require_db:
            raise ReaderError('agy conversation_summaries.db missing: ' + str(db_path))
        return subagents, workspaces
    try:
        try:
            for row in conn.execute(
                'SELECT conversation_id, parent_conversation_id, nesting_depth, workspace_uris '
                'FROM conversation_summaries'
            ):
                cid, parent_cid, depth, raw_uris = row
                if not cid:
                    continue
                if (parent_cid or '') != '' or (depth or 0) > 0:
                    subagents.add(cid)
                if isinstance(raw_uris, str) and raw_uris.strip():
                    try:
                        uris = json.loads(raw_uris)
                    except ValueError:
                        uris = []
                    if isinstance(uris, list):
                        for item in uris:
                            local = _uri_to_path(item)
                            if local:
                                workspaces[cid] = local
                                break
            has_parents_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_parents'"
            ).fetchone()
            if has_parents_table:
                for (cid,) in conn.execute('SELECT conversation_id FROM conversation_parents'):
                    if cid:
                        subagents.add(cid)
        except sqlite3.Error as error:
            raise ReaderError('agy conversation_summaries.db query failed: ' + str(error)) from error
    finally:
        conn.close()
    return subagents, workspaces


def _extract_user_request(content):
    if not isinstance(content, str):
        return ''
    match = _USER_REQUEST_RE.search(content)
    if match:
        return match.group(1)
    cleaned = _METADATA_RE.sub('', content).strip()
    return cleaned


def _extract_tool_effects(tool_calls, files, commands):
    if not isinstance(tool_calls, list):
        return
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        name = call.get('name')
        args = call.get('args')
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = None
        if not isinstance(args, dict):
            continue
        if name == 'run_command':
            cmd = args.get('CommandLine') or args.get('command')
            if isinstance(cmd, str) and cmd:
                if len(cmd) >= 2 and cmd[0] == '"' and cmd[-1] == '"':
                    try:
                        unquoted = json.loads(cmd)
                        if isinstance(unquoted, str):
                            cmd = unquoted
                    except ValueError:
                        pass
                if cmd not in commands:
                    commands.append(cmd)
        elif name in _FILE_WRITE_TOOLS:
            target = (
                args.get('Path')
                or args.get('TargetFile')
                or args.get('path')
                or args.get('file_path')
            )
            if isinstance(target, str) and target:
                if len(target) >= 2 and target[0] == '"' and target[-1] == '"':
                    try:
                        unquoted = json.loads(target)
                        if isinstance(unquoted, str):
                            target = unquoted
                    except ValueError:
                        pass
                if target not in files:
                    files.append(target)


def _scan_history_records(history_path, deadline=None):
    """Read `history.jsonl`, returning deduplicated entries `(rec, at, workspace)` and renames."""
    renames = {}
    if history_path is None or not history_path.exists():
        return [], renames
    try:
        if not _is_owned_regular(history_path):
            return [], renames
        raw_lines = history_path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return [], renames

    parsed = []
    for line in raw_lines:
        if deadline is not None and time.monotonic() > deadline:
            break
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        display = rec.get('display')
        if not isinstance(display, str):
            continue
        cid = rec.get('conversationId') or None
        workspace = _uri_to_path(rec.get('workspace') or rec.get('project'))
        at = _parse_timestamp(rec.get('timestamp'))
        if rec.get('type') == 'slash_command' and cid:
            rename_match = _RENAME_RE.match(display.strip())
            if rename_match:
                title = rename_match.group(1).strip()
                if title:
                    renames[cid] = title
        parsed.append((rec, display, cid, at, workspace))

    # Native `agy` writes the first prompt of an interactive conversation twice into
    # `history.jsonl`: first without `conversationId`, then immediately with `conversationId`.
    deduped = []
    n = len(parsed)
    for idx, (rec, display, cid, at, workspace) in enumerate(parsed):
        if cid is None:
            is_dup = False
            for j in range(idx + 1, min(n, idx + 8)):
                _nrec, ndisp, ncid, nat, nws = parsed[j]
                if ncid and ndisp == display and nws == workspace:
                    if at is None or nat is None or abs(nat - at) <= 5.0:
                        is_dup = True
                        break
            if is_dup:
                continue
        deduped.append((rec, display, cid, at, workspace))
    return deduped, renames


_DISCOVERY_CURSOR_PREFIX = '.agy-discovery-cursor-'


def _discovery_cursor_path(env, agy_home, project_root=None):
    scope_key = hashlib.sha256(f'{agy_home}\x00{project_root or ""}'.encode('utf-8')).hexdigest()[:16]
    return paths.store_root(env) / f'{_DISCOVERY_CURSOR_PREFIX}{scope_key}.json'


def _load_discovery_cursor(env, agy_home, project_root=None):
    cursor_path = _discovery_cursor_path(env, agy_home, project_root=project_root)
    try:
        info = cursor_path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        return None
    try:
        data = json.loads(cursor_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    val = data.get('last_cid')
    return val if isinstance(val, str) and val else None


def _save_discovery_cursor(env, agy_home, last_cid, project_root=None):
    store_root = paths.store_root(env)
    try:
        sr_info = store_root.lstat()
    except OSError:
        return
    if not stat.S_ISDIR(sr_info.st_mode):
        return
    cursor_path = _discovery_cursor_path(env, agy_home, project_root=project_root)
    if cursor_path.is_symlink():
        return
    if last_cid is None:
        try:
            cursor_path.unlink(missing_ok=True)
        except OSError:
            pass
        return
    tmp_path = store_root / f'.{cursor_path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp'
    try:
        tmp_path.write_text(json.dumps({'last_cid': last_cid}), encoding='utf-8')
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, cursor_path)
    except OSError:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def load_discovery_cursor(env=None, project_root=None):
    resolved_env = os.environ if env is None else env
    return _load_discovery_cursor(resolved_env, paths.agy_home(resolved_env), project_root=project_root)


def save_discovery_cursor(env=None, last_cid=None, project_root=None):
    resolved_env = os.environ if env is None else env
    return _save_discovery_cursor(resolved_env, paths.agy_home(resolved_env), last_cid, project_root=project_root)


def discover_session_files(env=None, deadline=None, handle=None, resume_after=None, cursor_state=None):
    env = os.environ if env is None else env
    agy_home = paths.agy_home(env)
    state = cursor_state if isinstance(cursor_state, dict) else None
    if state is not None:
        state['completed'] = False
    brain = agy_home / 'brain'
    if not brain.is_dir():
        if state is not None:
            state['completed'] = True
        return
    session_dirs = [d for d in sorted(brain.iterdir()) if d.is_dir() and not d.is_symlink()]
    if not session_dirs:
        if state is not None:
            state['completed'] = True
        return
    try:
        subagents, workspaces = _load_summaries_meta(agy_home, require_db=True)
    except ReaderError as error:
        yield session_file(agy_home / 'conversation_summaries.db', CLIENT, None, unreadable=str(error))
        if state is not None:
            state['completed'] = True
        return
    ordered_dirs = session_dirs
    if isinstance(resume_after, str) and resume_after:
        start_idx = next((i for i, d in enumerate(session_dirs) if d.name > resume_after), 0)
        ordered_dirs = session_dirs[start_idx:] + session_dirs[:start_idx]
    for session_dir in ordered_dirs:
        if deadline is not None and time.monotonic() > deadline:
            return
        if not session_dir.is_dir() or session_dir.is_symlink():
            continue
        cid = session_dir.name
        if cid in subagents:
            if state is not None:
                state['last_cid'] = cid
            continue
        path = session_dir / '.system_generated' / 'logs' / 'transcript_full.jsonl'
        try:
            info = path.lstat()
        except FileNotFoundError:
            if state is not None:
                state['last_cid'] = cid
            continue
        except OSError as error:
            yield session_file(path, CLIENT, cid, working_dir=workspaces.get(cid), front_end=None, unreadable=str(error))
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            yield session_file(
                path,
                CLIENT,
                cid,
                working_dir=workspaces.get(cid),
                front_end=None,
                unreadable='ownership/type refused',
            )
            continue
        yield session_file(path, CLIENT, cid, working_dir=workspaces.get(cid), front_end=None)
    if state is not None:
        state['completed'] = True


def transcript_path_for(session_id, env=None, raw_path=None):
    """Return the canonical `transcript_full.jsonl` path for `session_id` (mapping compact
    `.../transcript.jsonl` hook paths to sibling `transcript_full.jsonl` when available)."""
    if raw_path:
        candidate = Path(raw_path)
        if candidate.name == 'transcript.jsonl':
            sibling = candidate.with_name('transcript_full.jsonl')
            if sibling.exists() or not candidate.exists():
                return str(sibling)
        return str(candidate)
    if session_id:
        return str(paths.agy_home(env) / 'brain' / session_id / '.system_generated' / 'logs' / 'transcript_full.jsonl')
    return None


def resolve_session_file(session_id, env=None):
    """Resolve and validate a single root `agy` session by `session_id` without scanning `brain/`."""
    if (
        not isinstance(session_id, str)
        or not session_id
        or session_id in ('.', '..')
        or '/' in session_id
        or '\\' in session_id
        or '\x00' in session_id
    ):
        raise ValueError(f'invalid agy session id: {session_id!r}')
    env = os.environ if env is None else env
    agy_home = paths.agy_home(env)
    path = Path(transcript_path_for(session_id, env=env))
    missing = False
    stat_error = None
    info = None
    try:
        info = path.lstat()
    except FileNotFoundError:
        missing = True
    except OSError as error:
        stat_error = str(error)
    subagents, workspaces = _load_summaries_meta(agy_home, require_db=True)
    if session_id in subagents:
        raise ValueError(f'agy session {session_id!r} is a subagent session, not a root session')
    if missing:
        return None
    if stat_error is not None:
        return session_file(
            path,
            CLIENT,
            session_id,
            working_dir=workspaces.get(session_id),
            front_end=None,
            unreadable=stat_error,
        )
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        return session_file(
            path,
            CLIENT,
            session_id,
            working_dir=workspaces.get(session_id),
            front_end=None,
            unreadable='ownership/type refused',
        )
    return session_file(
        path,
        CLIENT,
        session_id,
        working_dir=workspaces.get(session_id),
        front_end=None,
    )


def session_signature(entry, env=None, handle=None):
    """Combine `transcript_full.jsonl` and `history.jsonl` stat metadata into an integer pair so
    SQLite `files.size` stays strictly integer while post-turn `/rename` updates trigger refresh."""
    try:
        tinfo = os.stat(entry.path)
    except OSError:
        return None
    agy_home = _agy_home_from_transcript(entry.path) or paths.agy_home(env)
    hist_path = agy_home / 'history.jsonl'
    try:
        hinfo = os.stat(hist_path)
        hist_sig = f'{hinfo.st_mtime_ns}:{hinfo.st_size}'
    except OSError:
        hist_sig = ''
    digest = hashlib.blake2b(f'{tinfo.st_size}:{hist_sig}'.encode('utf-8'), digest_size=7).digest()
    int_sig = int.from_bytes(digest, 'big')
    return tinfo.st_ino, int_sig


def _session_has_history(history_records, session_id):
    return any(cid == session_id for _rec, _disp, cid, _at, _ws in history_records)


def session_workspace_known(entry, deadline=None):
    """Return True if workspace metadata is currently available for `entry`."""
    if getattr(entry, 'working_dir', None):
        return True
    agy_home = _agy_home_from_transcript(entry.path)
    if agy_home is None:
        return False
    try:
        subagents, workspaces = _load_summaries_meta(agy_home, require_db=True)
    except ReaderError:
        return False
    if entry.session_id in subagents:
        return False
    if workspaces.get(entry.session_id):
        return True
    hist_records, _renames = _scan_history_records(agy_home / 'history.jsonl', deadline=deadline)
    return any(cid == entry.session_id and ws for _rec, _disp, cid, _at, ws in hist_records)


def read_session(entry, cursor, deadline=None, handle=None):
    path = Path(entry.path)
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ReaderError('agy transcript ownership/type refused: ' + str(path))
    except OSError as error:
        raise ReaderError('agy transcript unreadable: ' + str(path) + ': ' + str(error)) from error

    size = info.st_size
    prev = dict(cursor) if isinstance(cursor, dict) else {}
    offset = int(prev.get('offset') or 0)
    if offset < 0 or offset > size:
        prev = {}
        offset = 0

    line_number = int(prev.get('line_number') or 0)
    turn_idx = int(prev.get('turn_idx') or 0)
    open_turn = dict(prev['open_turn']) if isinstance(prev.get('open_turn'), dict) else None
    if open_turn is not None:
        open_turn['files'] = list(open_turn.get('files') or [])
        open_turn['commands'] = list(open_turn.get('commands') or [])
        open_turn['messages'] = [
            list(row) for row in (open_turn.get('messages') or [])
            if isinstance(row, (list, tuple)) and len(row) == len(Message._fields)
        ]
    model = prev.get('model') or entry.model
    working_dir = prev.get('working_dir')
    front_end = prev.get('front_end') or entry.front_end or 'cli'
    last_context_tokens = prev.get('last_context_tokens')
    last_context_window = prev.get('last_context_window')
    name = prev.get('name')
    consumed_hist = set(prev.get('consumed_hist') or ())
    last_turn_interactive = prev.get('last_turn_interactive')
    turn_had_finding = bool(prev.get('turn_had_finding', False))

    agy_home = _agy_home_from_transcript(path)
    if agy_home is not None:
        subagents, workspaces = _load_summaries_meta(agy_home, require_db=True)
        if entry.session_id in subagents:
            raise ReaderError(f'agy session {entry.session_id!r} is a subagent session, not a root session')
        if not working_dir:
            working_dir = workspaces.get(entry.session_id)
    _hist_records = []
    if agy_home is not None:
        _hist_records, renames = _scan_history_records(agy_home / 'history.jsonl', deadline=deadline)
        if entry.session_id in renames:
            name = renames[entry.session_id]
        if not working_dir:
            for _rec, _disp, cid, _at, ws in _hist_records:
                if cid == entry.session_id and ws:
                    working_dir = ws
                    break
    if not working_dir:
        working_dir = entry.working_dir

    messages = [Message(*row) for row in open_turn['messages']] if open_turn is not None else []
    new_user_msgs = []
    ended_turns = []
    compactions = []
    compaction_turn_ids = []
    findings_list = []
    incomplete = False

    def _flush_turn():
        nonlocal open_turn
        if open_turn is not None:
            ended_turns.append(
                Turn(
                    open_turn['id'],
                    open_turn.get('started_at'),
                    open_turn.get('ended_at'),
                    open_turn.get('final_answer'),
                    list(open_turn.get('files') or []),
                    list(open_turn.get('commands') or []),
                    None,
                    False,
                    open_turn.get('checkpoint_at'),
                    open_turn.get('checkpoint_tokens'),
                )
            )
            open_turn = None

    def _ensure_turn(at):
        nonlocal open_turn, turn_idx
        if open_turn is None:
            open_turn = {
                'id': f'turn-{turn_idx}',
                'started_at': at,
                'ended_at': at,
                'final_answer': None,
                'files': [],
                'commands': [],
                'messages': [],
            }
            turn_idx += 1
        return open_turn

    try:
        with open(path, 'rb') as stream:
            stream.seek(offset)
            while True:
                if deadline is not None and time.monotonic() > deadline:
                    incomplete = True
                    break
                raw_line = stream.readline()
                if not raw_line:
                    break
                if not raw_line.endswith(b'\n'):
                    # Live append in progress without trailing newline: stop cleanly before it.
                    break
                offset = stream.tell()
                line_number += 1
                stripped = raw_line.decode('utf-8', 'replace').strip()
                if not stripped:
                    continue
                try:
                    rec = json.loads(stripped)
                except ValueError:
                    findings_list.append(finding(path, 'unparsable-line', f'line {line_number}'))
                    turn_had_finding = True
                    last_turn_interactive = False
                    continue
                if not isinstance(rec, dict):
                    findings_list.append(finding(path, 'unparsable-line', f'line {line_number}'))
                    turn_had_finding = True
                    last_turn_interactive = False
                    continue

                step_type = rec.get('type')
                if step_type not in _KNOWN_STEP_TYPES:
                    findings_list.append(
                        finding(path, 'unfamiliar-record-type', str(step_type or f'line {line_number}'))
                    )
                    turn_had_finding = True
                    last_turn_interactive = False
                    continue

                at = _parse_timestamp(rec.get('created_at'))
                step_id = rec.get('step_index')
                msg_suffix = str(step_id) if step_id is not None else f'line-{line_number}'

                if step_type == 'USER_INPUT':
                    _flush_turn()
                    turn = _ensure_turn(at)
                    turn_had_finding = False
                    text = _extract_user_request(rec.get('content'))
                    norm = match.normalize(text)
                    new_user_msgs.append((len(new_user_msgs), norm, at))
                    msg = Message(
                        f'msg-{msg_suffix}',
                        turn['id'],
                        at,
                        text,
                        None,
                        rec.get('source'),
                        None,
                    )
                    messages.append(msg)
                    turn['messages'].append(list(msg))
                elif step_type == 'SYSTEM_MESSAGE':
                    source = rec.get('source')
                    if source == 'SYSTEM_SDK':
                        continue
                    if source == 'SYSTEM':
                        _flush_turn()
                        turn = _ensure_turn(at)
                        text = rec.get('content')
                        if isinstance(text, str):
                            unwrapped = _unwrap_stop_kit_envelope(text)
                            msg_text = unwrapped if unwrapped is not None else text
                            marked = None if unwrapped is not None else 'injected'
                            msg = Message(
                                f'msg-{msg_suffix}',
                                turn['id'],
                                at,
                                msg_text,
                                marked,
                                source,
                                None,
                            )
                            messages.append(msg)
                            turn['messages'].append(list(msg))
                elif step_type == 'PLANNER_RESPONSE':
                    turn = _ensure_turn(at)
                    if rec.get('model'):
                        model = rec['model']
                    in_tok = rec.get('input_tokens')
                    cache_tok = rec.get('cache_read_tokens')
                    resp_tokens = None
                    if in_tok is not None or cache_tok is not None:
                        try:
                            resp_tokens = int(in_tok or 0) + int(cache_tok or 0)
                            last_context_tokens = resp_tokens
                        except (TypeError, ValueError):
                            resp_tokens = None
                    if at is not None:
                        turn['ended_at'] = at
                        if turn['started_at'] is None:
                            turn['started_at'] = at
                    content = rec.get('content')
                    if isinstance(content, str) and content != '':
                        prev_answer = turn.get('final_answer')
                        prev_body, _ = _checkpoint.extract_checkpoint(prev_answer)
                        content_body, _ = _checkpoint.extract_checkpoint(content)
                        if content_body is not None and (
                            prev_body is None
                            or not _checkpoint.is_valid_checkpoint(prev_body)
                            or _checkpoint.is_valid_checkpoint(content_body)
                        ):
                            turn['final_answer'] = content
                            if content_body != prev_body:
                                turn['checkpoint_at'] = at
                                turn['checkpoint_tokens'] = resp_tokens
                        elif prev_body is not None:
                            turn['final_answer'] = prev_answer + '\n\n' + content
                        else:
                            turn['final_answer'] = content
                    _extract_tool_effects(rec.get('tool_calls'), turn['files'], turn['commands'])
                elif step_type == 'CHECKPOINT':
                    source = rec.get('source')
                    if source in (None, 'SYSTEM'):
                        in_tok = rec.get('input_tokens')
                        cache_tok = rec.get('cache_read_tokens')
                        post_tokens = None
                        if in_tok is not None or cache_tok is not None:
                            try:
                                post_tokens = int(in_tok or 0) + int(cache_tok or 0)
                            except (TypeError, ValueError):
                                post_tokens = None
                        pre_tokens = last_context_tokens
                        if post_tokens is not None:
                            last_context_tokens = post_tokens
                        compactions.append(
                            Compaction(
                                at,
                                'manual-or-auto',
                                pre_tokens,
                                post_tokens,
                                model,
                                last_context_window,
                            )
                        )
                        compaction_turn_ids.append(open_turn['id'] if open_turn is not None else None)
    except OSError as error:
        raise ReaderError('agy transcript unreadable: ' + str(path) + ': ' + str(error)) from error

    turns = list(ended_turns)
    if open_turn is not None:
        # Emit the currently open turn (without closing it in `cursor`) so Turn fields
        # and manual hand-offs are stored immediately without missing later appends.
        turns.append(
            Turn(
                open_turn['id'],
                open_turn.get('started_at'),
                open_turn.get('ended_at'),
                open_turn.get('final_answer'),
                list(open_turn.get('files') or []),
                list(open_turn.get('commands') or []),
                None,
                False,
                open_turn.get('checkpoint_at'),
                open_turn.get('checkpoint_tokens'),
            )
        )

    if agy_home is not None:
        if new_user_msgs:
            hist_items = [
                (h_idx, match.normalize(disp), hat)
                for h_idx, (_rec, disp, cid, hat, _ws) in enumerate(_hist_records)
                if h_idx not in consumed_hist and cid == entry.session_id
            ]
            aligned = match.align_history_messages(new_user_msgs, hist_items)
            consumed_hist.update(aligned.values())
            if not turn_had_finding:
                last_turn_interactive = (len(new_user_msgs) - 1) in aligned
        if turn_had_finding:
            last_turn_interactive = False
        if last_turn_interactive is not None:
            front_end = 'cli' if last_turn_interactive else 'sdk-cli'
        else:
            front_end = 'cli' if _session_has_history(_hist_records, entry.session_id) else 'sdk-cli'

    new_cursor = {
        'session_id': entry.session_id,
        'offset': offset,
        'line_number': line_number,
        'turn_idx': turn_idx,
        'open_turn': open_turn,
        'model': model,
        'working_dir': working_dir,
        'front_end': front_end,
        'last_context_tokens': last_context_tokens,
        'last_context_window': last_context_window,
        'name': name,
        'consumed_hist': sorted(consumed_hist),
        'last_turn_interactive': last_turn_interactive,
        'turn_had_finding': turn_had_finding,
        'compaction_turn_ids': compaction_turn_ids,
    }
    return ScanResult(new_cursor, messages, turns, compactions, findings_list, incomplete)


def session_meta(cursor):
    if not isinstance(cursor, dict):
        return None, None, 'cli'
    return cursor.get('working_dir'), cursor.get('model'), cursor.get('front_end') or 'cli'


def session_name(cursor):
    if not isinstance(cursor, dict):
        return None
    return cursor.get('name')


def read_prompt_history(env=None, deadline=None):
    env = os.environ if env is None else env
    hist_path = paths.agy_home(env) / 'history.jsonl'
    records, _renames = _scan_history_records(hist_path, deadline=deadline)
    for rec, display, cid, at, workspace in records:
        yield PromptEntry(
            CLIENT,
            cid,
            at,
            display,
            rec.get('type') == 'draft',
            False,
            workspace,
            False,
        )


def history_project(entry):
    project = getattr(entry, 'project', None)
    if not project:
        return None
    return paths.project_root(project)


def excluded_sessions(env=None):
    """Child subagent conversation IDs excluded from both discovery and history-only recovery.

    Returns `None` when `conversation_summaries.db` is absent or raises `ReaderError` when
    unreadable so history-only recovery fails closed rather than importing potential child
    subagents without registry metadata.
    """
    env = os.environ if env is None else env
    agy_home = paths.agy_home(env)
    if agy_home is None:
        return None
    try:
        subagents, _workspaces = _load_summaries_meta(agy_home, require_db=True)
    except ReaderError as error:
        if 'missing:' in str(error):
            return None
        raise
    return subagents
