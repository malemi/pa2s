"""Read-only data aggregation and authenticated mutation helpers for PA²S dashboard."""
from contextlib import closing
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote


_INSTALL_ROOT = None
_READ_ERRORS = (sqlite3.Error, ValueError, LookupError, TypeError, AttributeError, OSError, RuntimeError, OverflowError)


class DashboardError(ValueError):
    """Client-safe validation or state error mapped to HTTP 400/404/409."""


CLIENT_COVERAGE_NOTE = {
    'supported_recall_readers': ['claude', 'codex', 'opencode', 'agy'],
    'missing_recall_readers': ['muse'],
    'note': 'muse currently lacks a recall session reader; coordinate Muse Code sessions via the shared board CLI.',
}

TRUST_BOUNDARY_NOTE = (
    'Local same-UID trust boundary: the ephemeral token and 0600 state files protect against remote, '
    'cross-site, and unauthenticated browser-tab access; processes running under the same Linux UID share OS privileges.'
)

_USAGE_KEYS = ('total', 'input', 'cached_input', 'output')
_HANDOFF_FIELDS = ('Goal', 'Constraints', 'Decided', 'Rejected', 'State', 'Next', 'Ask')
_PLACEHOLDER_NORMS = {'', '...', '…', '.', '-', '–', '—', 'tbd'}
_TEMPLATE_NORMS = {
    'Goal': 'what we are trying to accomplish or verify',
    'Constraints': 'hard requirements, operator limits, things we must not touch',
    'Decided': 'settled choices so far',
    'Rejected': 'alternatives considered and dropped, briefly why',
    'State': 'what is done, in progress, or blocked right now (with exact paths or test state)',
    'Next': 'immediate next concrete step',
    'Ask': 'open questions requiring the operator (or "none")',
}


def _abs_no_follow(raw_path):
    """Normalize a path cleanly without dereferencing symlinks."""
    return Path(os.path.abspath(os.path.expanduser(str(raw_path))))


def assert_no_symlinks(path):
    """Reject if path or any of its existing ancestors is a symlink."""
    p = _abs_no_follow(path)
    for part in [p, *p.parents]:
        if part.is_symlink():
            raise DashboardError(f'symlink path refused: {part}')
    return p


def _kit_state_base(env=None):
    env = os.environ if env is None else env
    xdg = env.get('XDG_STATE_HOME')
    base = _abs_no_follow(xdg) if xdg else _abs_no_follow(Path.home() / '.local/state')
    return base / 'pa2s'


def default_dashboard_home(env=None):
    env = os.environ if env is None else env
    explicit = env.get('PA2S_DASHBOARD_HOME') or env.get('MRCALL_KIT_DASHBOARD_HOME')
    if explicit:
        return _abs_no_follow(explicit)
    return _kit_state_base(env) / 'dashboard'


def default_memory_home(env=None):
    env = os.environ if env is None else env
    explicit = env.get('PA2S_MEMORY_HOME') or env.get('MRCALL_KIT_MEMORY_HOME')
    if explicit:
        return _abs_no_follow(explicit)
    return _kit_state_base(env) / 'memory'


def default_board_home(env=None):
    env = os.environ if env is None else env
    explicit = (env.get('PA2S_BOARD_HOME') or '').strip() or (env.get('MRCALL_KIT_BOARD_HOME') or '').strip()
    if explicit:
        return _abs_no_follow(explicit)
    return _kit_state_base(env) / 'board'


def _load_package(pkg_name, pkg_dir, submodules):
    """Load sibling modules as a single Python package so relative imports share class identities."""
    init_file = pkg_dir / '__init__.py'
    if pkg_name not in sys.modules:
        if init_file.is_file():
            spec = importlib.util.spec_from_file_location(pkg_name, init_file, submodule_search_locations=[str(pkg_dir)])
            pkg = importlib.util.module_from_spec(spec)
            sys.modules[pkg_name] = pkg
            spec.loader.exec_module(pkg)
        else:
            import types
            pkg = types.ModuleType(pkg_name)
            pkg.__path__ = [str(pkg_dir)]
            pkg.__package__ = pkg_name
            sys.modules[pkg_name] = pkg
    mods = {}
    for sub in submodules:
        mod_file = pkg_dir / f'{sub}.py'
        if not mod_file.is_file():
            continue
        full_name = f'{pkg_name}.{sub}'
        if full_name in sys.modules:
            mods[sub] = sys.modules[full_name]
            continue
        spec = importlib.util.spec_from_file_location(full_name, mod_file)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[full_name] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception:
            sys.modules.pop(full_name, None)
            raise
        mods[sub] = mod
    return mods


def _kit_roots(env=None):
    env = os.environ if env is None else env
    root = _abs_no_follow(_INSTALL_ROOT) if _INSTALL_ROOT is not None else _abs_no_follow(__file__).parents[1]
    kit_home = (env.get('PA2S_HOME') or '').strip() or (env.get('MRCALL_KIT_HOME') or '').strip()
    if kit_home:
        return list(dict.fromkeys([_abs_no_follow(kit_home), root]))
    return [root]


def _load_board_store(env=None):
    for root in _kit_roots(env):
        for sub in ('board_app', 'board'):
            d = root / sub
            if (d / 'store.py').is_file():
                return _load_package('pa2s_board_pkg', d, ('store',))['store']
    return None


def _load_memory_pkg(env=None):
    for root in _kit_roots(env):
        d = root / 'memory'
        if (d / 'checkpoint.py').is_file():
            return _load_package('pa2s_mem_pkg', d, ('paths', 'checkpoint'))
    return {}


def _load_supervision_package(env=None):
    for root in _kit_roots(env):
        d = root / 'supervision'
        if (d / 'store.py').is_file():
            mods = _load_package(
                'pa2s_sup_pkg',
                d,
                ('ledger', 'authority', 'store', 'observe', 'control', 'scheduler', 'cron', 'cli', 'runtime'),
            )
            mods['_dir'] = d
            return mods
    raise DashboardError('supervision package unavailable')


def _canonical_project(project, env=None):
    if project is None:
        return None
    if not isinstance(project, str):
        raise DashboardError(f'project must be a string, got {type(project).__name__}')
    if not project.strip():
        raise DashboardError('project must be a nonempty string')
    mod = _load_board_store(env)
    if mod is not None and hasattr(mod, 'canonical_project'):
        return mod.canonical_project(project)
    resolved = Path(project).expanduser().resolve()
    if not resolved.exists():
        return str(resolved)
    try:
        top = subprocess.run(['git', '-C', str(resolved), 'rev-parse', '--show-toplevel'], capture_output=True, text=True, timeout=10)
        if top.returncode != 0:
            return str(resolved)
        toplevel = str(Path(top.stdout.strip()).resolve())
        dirs = subprocess.run(
            ['git', '-C', str(resolved), 'rev-parse', '--path-format=absolute', '--absolute-git-dir', '--git-common-dir'],
            capture_output=True, text=True, timeout=10,
        )
        lines = dirs.stdout.splitlines() if dirs.returncode == 0 else []
        if len(lines) == 2:
            git_dir, common_dir = Path(lines[0]), Path(lines[1])
            if git_dir != common_dir and common_dir.name == '.git':
                return str(common_dir.parent.resolve())
        return toplevel
    except (OSError, subprocess.SubprocessError):
        return str(resolved)


def _is_valid_handoff(body, mem_mods=None):
    if not isinstance(body, str) or not body.strip():
        return False
    cp_mod = (mem_mods or {}).get('checkpoint')
    if cp_mod is not None and hasattr(cp_mod, 'is_valid_checkpoint'):
        return bool(cp_mod.is_valid_checkpoint(body))
    lines = body.splitlines()
    for field in _HANDOFF_FIELDS:
        prefix = f'- {field}:'
        matched = None
        for idx, line in enumerate(lines):
            stripped = line.lstrip()
            if stripped.startswith(prefix):
                val = stripped[len(prefix):].strip()
                cont = []
                for nxt in lines[idx + 1:]:
                    if nxt.startswith('  ') or nxt.startswith('\t'):
                        cont.append(nxt.strip())
                    else:
                        break
                matched = ' '.join(x for x in [val, *cont] if x).strip()
                break
        if matched is None:
            return False
        norm = re.sub(r'\s+', ' ', matched.strip().lower())
        if norm in _PLACEHOLDER_NORMS or norm == _TEMPLATE_NORMS.get(field):
            return False
    return True


def _open_ro(path):
    """Strictly open an existing non-symlink SQLite database using mode=ro URI without creating WAL/SHM files."""
    p = assert_no_symlinks(path)
    if not p.is_file():
        return None
    wal_present = Path(str(p) + '-wal').exists()
    mode = 'mode=ro' if wal_present else 'mode=ro&immutable=1'
    conn = sqlite3.connect(f'file:{quote(str(p))}?{mode}', uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    return conn


def _table_columns(conn, table):
    rows = conn.execute(f'PRAGMA table_info({table})').fetchall()
    return {row['name'] for row in rows}


def _existing_tables(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def read_recall(project=None, env=None):
    """Strictly read-only view of recall project stores and latest valid Hand-off blocks."""
    mem_root = assert_no_symlinks(default_memory_home(env))
    projects_dir = mem_root / 'projects'
    catalog_path = mem_root / 'catalog.sqlite'
    mem_mods = _load_memory_pkg(env)
    target_proj = _canonical_project(project, env=env) if project else None
    root_map = {}

    if catalog_path.exists() or catalog_path.is_symlink():
        try:
            conn = _open_ro(catalog_path)
            if conn is not None:
                try:
                    if 'projects' in _existing_tables(conn):
                        for row in conn.execute('SELECT root, db_path, activated_at FROM projects').fetchall():
                            root_map[str(_abs_no_follow(row['db_path']))] = {
                                'root': row['root'],
                                'activated_at': row['activated_at'],
                            }
                finally:
                    conn.close()
        except (sqlite3.Error, DashboardError):
            pass

    projects = []
    if projects_dir.is_dir() and not projects_dir.is_symlink():
        for db_file in sorted(projects_dir.glob('*.sqlite')):
            if db_file.is_symlink():
                continue
            conn = None
            try:
                conn = _open_ro(db_file)
                if conn is None:
                    continue
                tables = _existing_tables(conn)
                if 'sessions' not in tables:
                    continue
                scols = _table_columns(conn, 'sessions')
                sel_cols = [c for c in ('client', 'session_id', 'working_dir', 'front_end', 'model', 'first_at', 'last_at', 'name') if c in scols]
                sessions_rows = conn.execute(f"SELECT {', '.join(sel_cols)} FROM sessions ORDER BY last_at DESC").fetchall()

                latest_handoffs = {}
                if 'checkpoints' in tables:
                    ccols = _table_columns(conn, 'checkpoints')
                    hcols = [c for c in ('client', 'session_id', 'at', 'text', 'state', 'turn_id') if c in ccols]
                    for crow in conn.execute(f"SELECT {', '.join(hcols)} FROM checkpoints WHERE text IS NOT NULL ORDER BY at DESC").fetchall():
                        key = (crow['client'], crow['session_id'])
                        if key in latest_handoffs:
                            continue
                        if _is_valid_handoff(crow['text'], mem_mods):
                            latest_handoffs[key] = dict(crow)

                cat = root_map.get(str(_abs_no_follow(db_file)), {})
                proj_root = cat.get('root')
                if not proj_root:
                    for srow in sessions_rows:
                        if srow['working_dir']:
                            proj_root = srow['working_dir']
                            break
                proj_root = proj_root or db_file.stem
                _nonempty_str(proj_root, 'project root')
                if target_proj and _canonical_project(proj_root, env=env) != target_proj:
                    continue

                sessions = []
                for srow in sessions_rows:
                    item = dict(srow)
                    item['latest_handoff'] = latest_handoffs.get((item['client'], item['session_id']))
                    sessions.append(item)
                projects.append({
                    'project_root': proj_root,
                    'db_path': str(db_file),
                    'activated_at': cat.get('activated_at'),
                    'session_count': len(sessions),
                    'sessions': sessions[:50],
                })
            except _READ_ERRORS as error:
                projects.append({
                    'project_root': db_file.stem,
                    'db_path': str(db_file),
                    'error': str(error),
                    'session_count': 0,
                    'sessions': [],
                })
            finally:
                if conn is not None:
                    conn.close()

    return {
        'memory_home': str(mem_root),
        'exists': mem_root.exists(),
        'projects': projects,
        'client_coverage': CLIENT_COVERAGE_NOTE,
    }


def _check_private_file(path, directory=False, *, missing_ok=False):
    try:
        info = path.lstat()
    except OSError as error:
        if missing_ok and isinstance(error, FileNotFoundError):
            return
        raise DashboardError(f'unreadable path {path}: {error}') from None
    wanted = stat.S_ISDIR if directory else stat.S_ISREG
    if not wanted(info.st_mode) or info.st_uid != os.getuid() or (stat.S_IMODE(info.st_mode) & 0o077):
        raise DashboardError(f'unsafe ownership, type or permissions: {path}')
    if missing_ok and not info.st_nlink:
        return  # another process deleted it during the lstat call
    if not directory and info.st_nlink != 1:
        raise DashboardError(f'hard-linked file refused: {path}')


_SECRET_ENDPOINT_KEYS = frozenset({'csrf_token', 'password', 'token', 'peer_token', 'auth', 'secret'})


def _router_proc_start_id(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return None
    stat_path = Path(f'/proc/{pid}/stat')
    if stat_path.is_file():
        try:
            raw = stat_path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return None
        idx = raw.rfind(')')
        if idx == -1:
            return None
        rest = raw[idx + 1:].strip().split()
        if len(rest) <= 19 or rest[0] == 'Z':
            return None
        try:
            return f'linux:{int(rest[19])}'
        except ValueError:
            return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass
    except OSError:
        return None
    try:
        res = subprocess.run(
            ['ps', '-p', str(pid), '-o', 'stat=,lstart='],
            capture_output=True, text=True, timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    parts = res.stdout.strip().split(None, 1)
    if len(parts) < 2 or parts[0].startswith('Z'):
        return None
    return f'ps:{parts[1].strip()}'


def _redact_router_endpoint(raw_json):
    try:
        endpoint = json.loads(raw_json or '{}')
    except ValueError:
        return {'has_endpoint': False}
    if not isinstance(endpoint, dict) or not endpoint:
        return {'has_endpoint': False}
    has_secret = any(bool(endpoint.get(k)) for k in _SECRET_ENDPOINT_KEYS)
    has_addr = bool(endpoint.get('ls_address') or endpoint.get('url') or endpoint.get('socket_path'))
    out = {'has_endpoint': bool(has_addr or has_secret)}
    if endpoint.get('kind'):
        out['endpoint_kind'] = str(endpoint['kind'])
    return out


def _read_board_router(base, project=None, delivery_limit=50):
    """Strictly read-only snapshot of router.json and router.sqlite3 (zero files created; secrets redacted)."""
    router_status = {'running': False, 'stale': False}
    info_path = base / 'router.json'
    if info_path.is_symlink():
        raise DashboardError(f'symlink router.json refused: {info_path}')
    if info_path.is_file():
        _check_private_file(base, directory=True)
        _check_private_file(info_path)
        try:
            info = json.loads(info_path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            raise DashboardError(f'unreadable router.json: {error}') from None
        if isinstance(info, dict):
            pid = info.get('pid')
            start_id = info.get('start_id')
            live = bool(isinstance(start_id, str) and start_id and _router_proc_start_id(pid) == start_id)
            router_status = {
                'running': live,
                'stale': not live,
                'pid': pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
                'started_at': info.get('started_at') if live else None,
                'max_project_tokens': info.get('max_project_tokens') if live else None,
                'backend': info.get('backend') if live else None,
            }

    router_db = base / 'router.sqlite3'
    if router_db.is_symlink():
        raise DashboardError(f'symlink router database refused: {router_db}')
    if not router_db.exists():
        return {
            'router': router_status,
            'router_exists': False,
            'router_cursor': 0,
            'presence': [],
            'recent_deliveries': [],
        }

    _check_private_file(base, directory=True)
    for suffix in ('', '-wal', '-shm', '-journal'):
        _check_private_file(Path(str(router_db) + suffix), missing_ok=True)

    conn = None
    try:
        conn = _open_ro(router_db)
        if conn is None:
            raise DashboardError(f'unreadable router store: {router_db}')
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version not in (1, 2):
            raise DashboardError(f'unsupported router schema version {version}; expected 1 or 2')
        tables = _existing_tables(conn)
        cursor_seq = 0
        if 'router_cursor' in tables:
            crow = conn.execute('SELECT last_sequence FROM router_cursor WHERE id=1').fetchone()
            if crow is not None:
                cursor_seq = int(crow['last_sequence'])

        presence = []
        if 'presence' in tables:
            # A row without a project only notes when an unregistered caller first waited.
            p_sql = "SELECT * FROM presence WHERE project_root<>''"
            p_params = ()
            if project is not None:
                p_sql += ' AND project_root=?'
                p_params = (project,)
            p_sql += ' ORDER BY last_seen_at DESC'
            for row in conn.execute(p_sql, p_params).fetchall():
                item = {
                    'runtime': row['runtime'],
                    'session_id': row['session_id'],
                    'project_root': row['project_root'],
                    'cwd': row['cwd'],
                    'pid': row['pid'],
                    'capabilities': json.loads(row['capabilities_json'] or '{}'),
                    'has_spend_baseline': bool(row['spend_baseline_json']),
                    'registered_at': row['registered_at'],
                    'last_seen_at': row['last_seen_at'],
                    'state': row['state'],
                }
                item.update(_redact_router_endpoint(row['endpoint_json']))
                presence.append(item)

        deliveries = []
        if 'deliveries' in tables:
            d_sql = 'SELECT * FROM deliveries'
            d_params = ()
            if project is not None:
                d_sql += ' WHERE project_root=?'
                d_params = (project,)
            d_sql += ' ORDER BY created_at DESC LIMIT ?'
            for row in conn.execute(d_sql, (*d_params, int(delivery_limit))).fetchall():
                item = dict(row)
                item['coalesced_entries'] = json.loads(item.pop('coalesced_entries_json') or '[]')
                deliveries.append(item)

        return {
            'router': router_status,
            'router_exists': True,
            'router_cursor': cursor_seq,
            'presence': presence,
            'recent_deliveries': deliveries,
        }
    except _READ_ERRORS as error:
        raise DashboardError(f'unreadable router store {router_db}: {error}') from None
    finally:
        if conn is not None:
            conn.close()


def _board_row_to_dict(row):
    item = dict(row)
    item['metadata'] = json.loads(item.pop('metadata_json') or '{}')
    return item


def read_board(board_home=None, project=None, recent_limit=30, env=None):
    """Strictly read-only snapshot of the shared local board (works even without board_app)."""
    base = assert_no_symlinks(default_board_home(env) if board_home is None else board_home)
    db_path = base / 'board.sqlite3'
    if db_path.is_symlink():
        raise DashboardError(f'symlink board database refused: {db_path}')
    target_proj = _canonical_project(project, env=env) if project else None
    router_data = _read_board_router(base, project=target_proj)
    if not db_path.exists():
        return {
            'path': str(db_path),
            'board_home': str(base),
            'exists': False,
            'project': target_proj,
            'projects': [],
            'total_entries': 0,
            'active_claims': [],
            'active_holds': [],
            'active_vetoes': [],
            'open_questions': [],
            'all_questions': [],
            'recent_entries': [],
            **router_data,
        }
    _check_private_file(base, directory=True)
    for suffix in ('', '-wal', '-shm', '-journal'):
        _check_private_file(Path(str(db_path) + suffix), missing_ok=True)
    conn = None
    try:
        conn = _open_ro(db_path)
        if conn is None:
            raise DashboardError(f'unreadable board store: {db_path}')
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version != 1:
            raise DashboardError(f'unsupported board schema version {version}; expected 1')
        if 'entries' not in _existing_tables(conn):
            raise DashboardError('corrupt board store: missing entries table')
        query = 'SELECT * FROM entries'
        params = ()
        if target_proj is not None:
            query += ' WHERE project_root=?'
            params = (target_proj,)
        rows = conn.execute(query + ' ORDER BY sequence ASC', params).fetchall()
        claims, holds, vetoes, questions, replies, projects = {}, {}, {}, {}, {}, {}
        for row in rows:
            item = _board_row_to_dict(row)
            proj = item['project_root']
            _nonempty_str(proj, 'project root')
            projects[proj] = max(projects.get(proj, 0.0), item['created_at'])
            kind = item['kind']
            if kind == 'claim':
                claims[(proj, item['scope_key'])] = item
            elif kind == 'release':
                claims.pop((proj, item['scope_key']), None)
            elif kind == 'hold':
                holds[item['id']] = item
            elif kind == 'veto':
                vetoes[item['id']] = item
            elif kind == 'lift':
                holds.pop(item['ref_id'], None)
                vetoes.pop(item['ref_id'], None)
            elif kind == 'question':
                questions[item['id']] = item
                replies[item['id']] = []
            elif kind == 'reply':
                if item['ref_id'] in replies:
                    replies[item['ref_id']].append(item)
        open_questions = [q | {'replies': replies[q['id']]} for q in questions.values() if not replies[q['id']]]
        all_questions = [q | {'replies': replies[q['id']]} for q in questions.values()]
        ordered_projects = [p for p, _ in sorted(projects.items(), key=lambda pair: (-pair[1], pair[0]))]
        recent_rows = conn.execute(
            query + ' ORDER BY sequence DESC LIMIT ?',
            (*params, recent_limit),
        ).fetchall()
        return {
            'path': str(db_path),
            'board_home': str(base),
            'exists': True,
            'project': target_proj,
            'projects': ordered_projects,
            'total_entries': len(rows),
            'active_claims': list(claims.values()),
            'active_holds': list(holds.values()),
            'active_vetoes': list(vetoes.values()),
            'open_questions': open_questions,
            'all_questions': all_questions,
            'recent_entries': [_board_row_to_dict(r) for r in recent_rows],
            **router_data,
        }
    except _READ_ERRORS as error:
        raise DashboardError(f'unreadable board store {db_path}: {error}') from None
    finally:
        if conn is not None:
            conn.close()


def discover_supervision_roots(extra_dirs=None, env=None):
    """Discover existing supervision state roots without creating any file or directory."""
    env = os.environ if env is None else env
    candidates = []
    for item in extra_dirs or []:
        if item:
            candidates.append(_abs_no_follow(item))

    state_base = _kit_state_base(env)
    candidates.append(state_base / 'supervision')
    if state_base.is_dir() and not state_base.is_symlink():
        for child in sorted(state_base.iterdir()):
            if not child.is_symlink() and child.is_dir() and (child / 'state.sqlite3').is_file():
                candidates.append(child)

    ledger_env = (env.get('PA2S_SUPERVISION_LEDGER') or env.get('MRCALL_SUPERVISION_LEDGER'))
    ledger_path = _abs_no_follow(ledger_env) if ledger_env else state_base / 'ledger/ledger.sqlite3'
    if ledger_path.is_file() and not ledger_path.is_symlink():
        try:
            conn = _open_ro(ledger_path)
            if conn is not None:
                try:
                    tables = _existing_tables(conn)
                    queries = []
                    if 'claims' in tables:
                        queries.append('SELECT DISTINCT state_root FROM claims')
                    if 'messages' in tables:
                        queries.append('SELECT DISTINCT state_root FROM messages')
                    if queries:
                        for row in conn.execute(' UNION '.join(queries)).fetchall():
                            if row[0]:
                                candidates.append(_abs_no_follow(row[0]))
                finally:
                    conn.close()
        except (sqlite3.Error, DashboardError):
            pass

    roots = []
    seen = set()
    explicit_set = {str(_abs_no_follow(x)) for x in (extra_dirs or []) if x}
    for path in candidates:
        if path.is_symlink():
            continue
        norm = str(_abs_no_follow(path))
        if norm in seen:
            continue
        seen.add(norm)
        if (Path(norm) / 'state.sqlite3').is_file() or norm in explicit_set:
            roots.append(Path(norm))
    return roots


def _ro_sane_number(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and -1e15 < value < 1e15
    except OverflowError:
        return False


def _ro_valid_usage(usage):
    if not isinstance(usage, dict):
        return False
    return all(_ro_sane_number(usage.get(key)) and usage[key] >= 0 for key in _USAGE_KEYS)


def _uncached(usage):
    if 'uncached_input' in usage:
        return usage['uncached_input']
    if all(_ro_sane_number(usage.get(k)) and usage[k] >= 0 for k in ('input', 'cached_input')):
        return max(0, usage['input'] - usage['cached_input'])
    return 0


def _ro_usage_delta(usage, base):
    if not _ro_valid_usage(base) or not isinstance(usage, dict):
        return None
    delta = {key: max(0, usage[key] - base[key]) if _ro_sane_number(usage.get(key)) and usage[key] >= 0 else 0
             for key in _USAGE_KEYS}
    delta['uncached_input'] = max(0, _uncached(usage) - _uncached(base))
    delta['input'] = max(delta['input'], delta['uncached_input'] + delta['cached_input'])
    return delta


def _spend_totals(retired):
    total = {key: (retired or {}).get(key, 0) for key in _USAGE_KEYS}
    total['uncached_input'] = (retired or {}).get('uncached_input', max(0, total['input'] - total['cached_input']))
    return total


def _currency_bound(total, prices):
    unclassified = max(0, total['input'] - total['uncached_input'] - total['cached_input'])
    return (total['uncached_input'] * prices['input'] + total['cached_input'] * prices['cached_input']
            + unclassified * min(prices['input'], prices['cached_input']) + total['output'] * prices['output']) / 1_000_000


def _ro_valid_allowance(reading):
    return (isinstance(reading, dict) and _ro_sane_number(reading.get('used_percent')) and 0 <= reading['used_percent'] <= 100
            and all(reading.get(key) is None or _ro_sane_number(reading[key]) for key in ('at', 'resets_at')))


def _ro_task_spend(conn, schema_version, task_id, payload, binding):
    limits_obj = payload.get('limits')
    if limits_obj is not None and not isinstance(limits_obj, dict):
        raise ValueError('task limits must be a JSON object')
    limit = (limits_obj or {}).get('spend')
    if limit is not None and not isinstance(limit, dict):
        raise ValueError('task limits.spend must be a JSON object')
    limit = limit or {}
    unit = limit.get('unit') or 'tokens'
    if schema_version < 2:
        return {'unit': unit, 'value': None, 'lower_bound': None, 'ceiling': limit.get('ceiling'), 'target': limit.get('target'), 'unknown': []}

    raw_rs = payload.get('retired_spend')
    if raw_rs is not None and not isinstance(raw_rs, dict):
        raise ValueError('retired_spend must be a JSON object')
    raw_rbs = payload.get('retired_by_session')
    if raw_rbs is not None and not isinstance(raw_rbs, dict):
        raise ValueError('retired_by_session must be a JSON object')
    raw_ru = payload.get('retired_unknown')
    if raw_ru is not None and not isinstance(raw_ru, list):
        raise ValueError('retired_unknown must be a list')
    total = _spend_totals(raw_rs)
    by_session = dict(raw_rbs or {})
    unknown = list(raw_ru or [])
    bases = {row['session_id']: json.loads(row['usage']) for row in conn.execute('SELECT session_id, usage FROM baselines WHERE task_id=?', (task_id,)).fetchall()}

    def add(ident, usage, unreadable):
        base = bases.get(ident)
        delta = _ro_usage_delta(usage, base)
        if (unreadable or delta is None or not _ro_valid_usage(usage)) and ident not in unknown:
            unknown.append(ident)
        if delta is None:
            return
        by_session[ident] = by_session.get(ident, 0) + delta['total']
        for key in delta:
            total[key] += delta[key]

    by_sid = binding.get('participant_runtimes', {})
    for sid in dict.fromkeys([binding['session_id'], *(payload.get('target_ids') or [])]):
        rt = by_sid.get(sid, binding['runtime'])
        srow = conn.execute('SELECT snapshot, stale_since FROM sessions WHERE session_id=? AND runtime=?', (sid, rt)).fetchone()
        if srow is None and schema_version < 3:
            srow = conn.execute('SELECT snapshot, stale_since FROM sessions WHERE session_id=?', (sid,)).fetchone()
        snap = json.loads(srow['snapshot']) if srow else {}
        unreadable = not srow or bool(srow['stale_since']) or 'usage' in snap.get('unknown', [])
        add(sid, snap.get('usage'), unreadable)
        for worker, record in (snap.get('workers') or {}).items():
            add(worker, (record or {}).get('usage'),
                unreadable or 'workers' in snap.get('unknown', []) or bool((record or {}).get('unreadable')))

    if unit == 'allowance_percent':
        for sid in dict.fromkeys([binding['session_id'], *(payload.get('target_ids') or [])]):
            rt = by_sid.get(sid, binding['runtime'])
            srow = conn.execute('SELECT snapshot, stale_since FROM sessions WHERE session_id=? AND runtime=?', (sid, rt)).fetchone()
            if srow is None and schema_version < 3:
                srow = conn.execute('SELECT snapshot, stale_since FROM sessions WHERE session_id=?', (sid,)).fetchone()
            snap = json.loads(srow['snapshot']) if srow else {}
            if (not srow or srow['stale_since'] or 'allowance' in snap.get('unknown', []) or not _ro_valid_allowance(snap.get('allowance'))) and sid not in unknown:
                unknown.append(sid)
        row = conn.execute('SELECT state FROM counters WHERE task_id=?', (task_id,)).fetchone()
        raw_cstate = json.loads(row['state']) if row and row['state'] else None
        tracker = raw_cstate.get('allowance') if isinstance(raw_cstate, dict) else None
        # A tracker whose base/last/carried are not each a sane number (one a buggy release wrote)
        # is unmeasurable, mirroring store.py's normalize_tracker()/spend(): reported unknown, never
        # subtracted or allowed to raise.
        measurable = isinstance(tracker, dict) and all(_ro_sane_number(tracker.get(key)) for key in ('base', 'last', 'carried'))
        if (not measurable or not tracker.get('readable', True)) and not unknown:
            unknown.append('allowance')
        bound = None if not measurable else tracker['carried'] + tracker['last'] - tracker['base']
        value = None if (not tracker or unknown or not measurable or not tracker.get('readable', True)) else bound
    else:
        bound = _currency_bound(total, limit['prices']) if unit == 'currency' else total['total']
        value = None if unknown else bound
    return {
        'unit': unit,
        'value': value,
        'lower_bound': bound,
        'tokens': None if unknown else total['total'],
        'ceiling': limit.get('ceiling'),
        'target': limit.get('target'),
        'unknown': unknown,
        'by_session': by_session,
    }


def _validate_park(park):
    request = park['request']
    if not isinstance(request, dict) or not isinstance(park['positions'], list):
        raise DashboardError('park request must be an object and positions must be a list')
    questions = request.get('questions', [])
    if not isinstance(questions, list) or not all(isinstance(q, dict) for q in questions):
        raise DashboardError('park questions must be a list of objects')

    def validate_fields(item, list_field, text_fields):
        values = item.get(list_field, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise DashboardError(f'park {list_field} must be a list of strings')
        for field in text_fields:
            if item.get(field) is not None and not isinstance(item[field], str):
                raise DashboardError(f'park {field} must be a string')

    validate_fields(request, 'cites', ('completed', 'item'))
    for question in questions:
        validate_fields(question, 'options', ('matter', 'recommendation'))


def _read_supervision_root(root_path, project=None, env=None):
    db_path = Path(root_path) / 'state.sqlite3'
    if not db_path.exists() and not db_path.is_symlink():
        return None
    target_proj = _canonical_project(project, env=env) if project else None
    conn = None
    try:
        conn = _open_ro(db_path)
        if conn is None:
            return None
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        tables = _existing_tables(conn)
        bindings = {}
        for row in conn.execute('SELECT * FROM bindings ORDER BY id').fetchall():
            b = dict(row)
            b['target_ids'] = json.loads(b['target_ids'])
            if version >= 3 and 'binding_participants' in tables:
                prows = conn.execute(
                    "SELECT session_id, runtime, role FROM binding_participants WHERE binding_id=? ORDER BY CASE WHEN role='supervisor' THEN 0 ELSE 1 END, rowid",
                    (b['id'],),
                ).fetchall()
                participants = [dict(r) for r in prows]
            else:
                participants = (
                    [{'session_id': b['session_id'], 'runtime': b['runtime'], 'role': 'supervisor'}]
                    + [{'session_id': tid, 'runtime': b['runtime'], 'role': 'target'} for tid in b['target_ids']]
                )
            b['participants'] = participants
            b['participant_runtimes'] = {p['session_id']: p['runtime'] for p in participants}
            b['runtimes'] = sorted({p['runtime'] for p in participants})
            bindings[b['id']] = b

        tasks = []
        open_parks = []
        for trow in conn.execute('SELECT * FROM tasks ORDER BY updated_at DESC, id').fetchall():
            payload = json.loads(trow['payload'])
            if not isinstance(payload, dict):
                raise ValueError('task payload must be a JSON object')
            harness_obj = payload.get('harness')
            if harness_obj is not None and not isinstance(harness_obj, dict):
                raise ValueError('task harness must be a JSON object')
            proj = payload.get('board_project')
            if proj is None:
                proj = (harness_obj or {}).get('repo')
            if target_proj and (proj is None or _canonical_project(proj, env=env) != target_proj):
                continue
            binding = bindings.get(trow['supervisor_id'], {'session_id': '', 'runtime': 'codex', 'participant_runtimes': {}})
            spend = _ro_task_spend(conn, version, trow['id'], payload, binding)
            items_counts = {'open': 0, 'closed': 0, 'dropped': 0}
            if 'items' in tables:
                for ic in conn.execute('SELECT status, count(*) AS cnt FROM items WHERE task_id=? GROUP BY status', (trow['id'],)).fetchall():
                    if ic['status'] in items_counts:
                        items_counts[ic['status']] = ic['cnt']
            task_parks = []
            if 'parks' in tables:
                for prow in conn.execute('SELECT * FROM parks WHERE task_id=? ORDER BY created_at DESC', (trow['id'],)).fetchall():
                    p = dict(prow)
                    p['request'] = json.loads(p['request'])
                    p['positions'] = json.loads(p['positions'])
                    _validate_park(p)
                    p['state_dir'] = str(root_path)
                    task_parks.append(p)
                    if p['status'] in ('challenging', 'parked'):
                        open_parks.append(p)
            tasks.append({
                'id': trow['id'],
                'supervisor_id': trow['supervisor_id'],
                'status': trow['status'],
                'revision': trow['revision'],
                'generation': trow['generation'],
                'mode': payload.get('mode'),
                'instruction': payload.get('instruction'),
                'scope': payload.get('scope'),
                'contract': payload.get('contract'),
                'operator_session_id': payload.get('operator_session_id'),
                'operator_channel': payload.get('operator_channel'),
                'board_project': payload.get('board_project'),
                'harness': payload.get('harness'),
                'target_ids': payload.get('target_ids', []),
                'runtimes': binding.get('runtimes', []),
                'spend': spend,
                'items_counts': items_counts,
                'parks': task_parks,
                'updated_at': trow['updated_at'],
            })
        tick = conn.execute("SELECT at, details FROM audit WHERE action='tick' AND actor='scheduler' ORDER BY sequence DESC LIMIT 1").fetchone() if 'audit' in tables else None
        result = {
            'state_dir': str(root_path),
            'schema_version': version,
            'legacy': version < 2,
            'last_tick': None if tick is None else tick['at'],
            'bindings': list(bindings.values()),
            'tasks': tasks,
            'open_parks': open_parks,
        }
        json.dumps(result, allow_nan=False)
        return result
    except _READ_ERRORS as error:
        return {'state_dir': str(root_path), 'error': str(error), 'bindings': [], 'tasks': [], 'open_parks': []}
    finally:
        if conn is not None:
            conn.close()


def read_supervision(extra_dirs=None, project=None, env=None):
    """Strictly read-only summary across all discovered supervision state roots."""
    roots = []
    open_parks = []
    for root in discover_supervision_roots(extra_dirs=extra_dirs, env=env):
        item = _read_supervision_root(root, project=project, env=env)
        if item is not None:
            roots.append(item)
            open_parks.extend(item.get('open_parks', []))
    return {'roots': roots, 'open_parks': open_parks}


def overview(supervision_state_dirs=None, board_home=None, project=None, env=None):
    """Combined read-only PA²S overview across recall, board, and supervision."""
    try:
        recall = read_recall(project=project, env=env)
        json.dumps(recall, allow_nan=False)
    except _READ_ERRORS as error:
        recall = {'memory_home': str(default_memory_home(env)), 'project': project, 'projects': [], 'error': str(error)}
    try:
        board = read_board(board_home=board_home, project=project, env=env)
        json.dumps(board, allow_nan=False)
    except _READ_ERRORS as error:
        base = default_board_home(env) if board_home is None else _abs_no_follow(board_home)
        board = {
            'path': str(base / 'board.sqlite3'),
            'board_home': str(base),
            'exists': (base / 'board.sqlite3').exists(),
            'project': project,
            'projects': [],
            'total_entries': 0,
            'active_claims': [],
            'active_holds': [],
            'active_vetoes': [],
            'open_questions': [],
            'all_questions': [],
            'recent_entries': [],
            'router': {'running': False, 'stale': False},
            'router_exists': False,
            'router_cursor': 0,
            'presence': [],
            'recent_deliveries': [],
            'error': str(error),
        }
    try:
        supervision = read_supervision(extra_dirs=supervision_state_dirs, project=project, env=env)
    except _READ_ERRORS as error:
        supervision = {'roots': [], 'open_parks': [], 'error': str(error)}
    project_set = set()
    project_errors = []
    for p in recall['projects']:
        project_set.add(p['project_root'])
    for p in board.get('projects', []):
        project_set.add(p)
    for r in supervision['roots']:
        for t in r.get('tasks', []):
            proj = t.get('board_project')
            if proj is None:
                proj = (t.get('harness') or {}).get('repo')
            if proj is None:
                continue
            try:
                canon = _canonical_project(proj, env=env)
            except (DashboardError, ValueError, TypeError, OSError, RuntimeError) as error:
                project_errors.append({'state_dir': r.get('state_dir'), 'task_id': t.get('id'), 'error': str(error)})
                continue
            if canon:
                project_set.add(canon)
    return {
        'recall': recall,
        'board': board,
        'supervision': supervision,
        'projects': sorted(project_set),
        'project_errors': project_errors,
        'client_coverage': CLIENT_COVERAGE_NOTE,
        'trust_boundary': TRUST_BOUNDARY_NOTE,
        'read_only': True,
    }


def _nonempty_str(value, name):
    if not isinstance(value, str) or not value.strip():
        raise DashboardError(f'{name} must be a nonempty string')
    return value.strip()


def _board_base(board_home, env):
    return assert_no_symlinks(default_board_home(env) if board_home is None else board_home)


def board_post(payload, board_home=None, env=None):
    mod = _load_board_store(env)
    if mod is None:
        raise DashboardError('board module unavailable')
    kind = _nonempty_str(payload.get('kind', 'message'), 'kind')
    project_root = mod.canonical_project(_nonempty_str(payload.get('project_root'), 'project_root'))
    body = _nonempty_str(payload.get('body'), 'body')
    scope_key = payload.get('scope_key')
    base = _board_base(board_home, env)
    try:
        with mod.BoardStore(board_home=base, env=env) as store:
            if kind == 'claim':
                return store.claim(project_root, 'dashboard', 'dashboard', _nonempty_str(scope_key, 'scope_key'), body, attribution_source='dashboard')
            if kind == 'release':
                return store.release(project_root, 'dashboard', 'dashboard', scope_key, body, attribution_source='dashboard')
            if kind == 'handoff':
                return store.handoff(
                    project_root, 'dashboard', 'dashboard', body,
                    target_runtime=payload.get('target_runtime'),
                    target_session_id=payload.get('target_session_id'),
                    recall_ref=payload.get('recall_ref') or payload.get('ref_id'),
                    scope_key=scope_key,
                    attribution_source='dashboard',
                )
            if kind == 'hold':
                return store.hold(project_root, 'dashboard', 'dashboard', body, scope_key=scope_key or 'project', attribution_source='dashboard')
            if kind == 'veto':
                return store.veto(project_root, 'dashboard', 'dashboard', body, scope_key=scope_key or 'project', attribution_source='dashboard')
            if kind == 'question':
                return store.question(project_root, 'dashboard', 'dashboard', body, scope_key=scope_key, attribution_source='dashboard')
            if kind == 'message':
                return store.post(project_root, 'dashboard', 'dashboard', body, scope_key=scope_key, ref_id=payload.get('ref_id'), attribution_source='dashboard')
            raise DashboardError(f'unsupported board post kind: {kind}')
    except mod.BoardError as error:
        raise DashboardError(str(error)) from None


def board_lift(payload, board_home=None, env=None):
    mod = _load_board_store(env)
    if mod is None:
        raise DashboardError('board module unavailable')
    ref_id = _nonempty_str(payload.get('ref_id'), 'ref_id')
    reason = _nonempty_str(payload.get('reason'), 'reason')
    base = _board_base(board_home, env)
    try:
        with mod.BoardStore(board_home=base, env=env) as store:
            return store.lift('dashboard', 'dashboard', ref_id, reason, attribution_source='dashboard')
    except mod.BoardError as error:
        raise DashboardError(str(error)) from None


def board_reply(payload, board_home=None, env=None):
    mod = _load_board_store(env)
    if mod is None:
        raise DashboardError('board module unavailable')
    ref_id = _nonempty_str(payload.get('ref_id'), 'ref_id')
    body = _nonempty_str(payload.get('body'), 'body')
    base = _board_base(board_home, env)
    try:
        with mod.BoardStore(board_home=base, env=env) as store:
            return store.reply('dashboard', 'dashboard', ref_id, body, attribution_source='dashboard')
    except mod.BoardError as error:
        raise DashboardError(str(error)) from None


def supervision_park_reply(payload, allowed_roots=None, env=None):
    mods = _load_supervision_package(env)
    store_mod = mods['store']
    state_dir = _nonempty_str(payload.get('state_dir'), 'state_dir')
    task_id = _nonempty_str(payload.get('task_id'), 'task_id')
    park_id = _nonempty_str(payload.get('park_id'), 'park_id')
    body = _nonempty_str(payload.get('body'), 'body')
    norm = assert_no_symlinks(state_dir)
    if allowed_roots is not None:
        allowed_set = {str(_abs_no_follow(r)) for r in allowed_roots}
        if str(norm) not in allowed_set:
            raise DashboardError(f'unknown or unauthorized supervision state_dir: {state_dir}')
    if not (norm / 'state.sqlite3').is_file():
        raise DashboardError(f'supervision root is not initialized: {state_dir}')
    store = store_mod.Store(norm)
    try:
        return store.record_dashboard_operator_reply(task_id, park_id, body)
    except store_mod.StoreError as error:
        raise DashboardError(str(error)) from None
    finally:
        store.close()


def _prepare_task_spec(task_data, binding_id, ref):
    spec = dict(task_data)
    if 'supervisor_id' in spec and spec['supervisor_id'] != binding_id:
        raise DashboardError(f'task.supervisor_id ({spec["supervisor_id"]!r}) does not match binding.id ({binding_id!r})')
    spec['supervisor_id'] = binding_id
    if 'operator_channel' not in spec:
        spec['operator_channel'] = {'kind': 'dashboard'}
        spec.setdefault('operator_session_id', 'dashboard')
    elif isinstance(spec.get('operator_channel'), dict) and spec['operator_channel'].get('kind') == 'dashboard' and 'operator_session_id' not in spec:
        spec['operator_session_id'] = 'dashboard'
    if 'statements' not in spec:
        spec['statements'] = [ref]
    elif not isinstance(spec['statements'], list):
        raise DashboardError('task.statements must be a list')
    elif ref not in spec['statements']:
        spec['statements'] = [ref, *spec['statements']]
    limits = dict(spec.get('limits') or {})
    spend = dict(limits.get('spend') or {})
    if spend and 'cites' not in spend:
        spend['cites'] = [ref]
        limits['spend'] = spend
        spec['limits'] = limits
    return spec


def _backup_sqlite_ro(src_path, dst_path):
    ro_conn = _open_ro(src_path)
    if ro_conn is None:
        return False
    dst_conn = None
    try:
        dst_conn = sqlite3.connect(dst_path)
        ro_conn.backup(dst_conn)
        os.chmod(dst_path, 0o600)
        return True
    finally:
        if dst_conn is not None:
            dst_conn.close()
        ro_conn.close()


def _prepare_codex_probe(runtime_mod, runtime_root, mods):
    sp = runtime_mod.site_packages_dir(runtime_root) if (runtime_mod and hasattr(runtime_mod, 'site_packages_dir')) else None
    setup_hint = f'run python3 "{mods["_dir"] / "runtime.py"}" setup'
    if not sp or not all((Path(sp) / name).resolve().is_relative_to(Path(sp).resolve()) and (Path(sp) / name).is_file()
                         for name in ('websockets/__init__.py', 'websockets/sync/__init__.py', 'websockets/sync/client.py')):
        # Fail closed: a codex probe only ever imports websockets from supervision's own prepared private
        # environment. When that environment is absent, refuse here instead of falling through to whatever
        # websockets the ambient interpreter can import globally.
        raise DashboardError(f'supervision runtime is not prepared (websockets==16.1 missing); {setup_hint}')
    sp_real = str(Path(sp).resolve())
    if sp in sys.path:
        sys.path.remove(sp)
    sys.path.insert(0, sp)
    for mod_name in [k for k in list(sys.modules) if k == 'websockets' or k.startswith('websockets.')]:
        mod_obj = sys.modules.get(mod_name)
        mod_file = getattr(mod_obj, '__file__', None)
        if not mod_file or not str(Path(mod_file).resolve()).startswith(sp_real + os.sep):
            sys.modules.pop(mod_name, None)
    importlib.invalidate_caches()
    has_ws = False
    try:
        has_ws = importlib.util.find_spec('websockets.sync.client') is not None
    except ModuleNotFoundError:
        has_ws = False
    if not has_ws:
        raise DashboardError(f'supervision runtime is not prepared (websockets==16.1 missing); {setup_hint}')


def launch_supervision(payload, allowed_roots=None, transport_for=None, env=None, cron_factory=None, board_home=None):
    """Launch or dry-run preview cross-runtime supervision over live root sessions (never spawns clients)."""
    mods = _load_supervision_package(env)
    store_mod = mods['store']
    observe_mod = mods['observe']
    sched_mod = mods['scheduler']
    cron_mod = mods['cron']
    cli_mod = mods['cli']
    runtime_mod = mods.get('runtime')
    env_map = dict(os.environ if env is None else env)
    if board_home is not None:
        env_map['PA2S_BOARD_HOME'] = str(assert_no_symlinks(board_home))

    raw_state = _nonempty_str(payload.get('state_dir'), 'state_dir')
    target_state = assert_no_symlinks(raw_state)
    if allowed_roots is not None:
        allowed_set = {str(_abs_no_follow(r)) for r in allowed_roots}
        if str(target_state) not in allowed_set:
            raise DashboardError(f'unauthorized supervision state_dir: {raw_state}')

    binding_data = payload.get('binding')
    task_data = payload.get('task')
    mandate_text = _nonempty_str(payload.get('mandate_text'), 'mandate_text')
    raw_dry_run = payload.get('dry_run', False)
    if not isinstance(raw_dry_run, bool):
        raise DashboardError('dry_run must be a JSON boolean (true or false)')
    dry_run = raw_dry_run
    raw_activate_cron = payload.get('activate_cron', False)
    if not isinstance(raw_activate_cron, bool):
        raise DashboardError('activate_cron must be a JSON boolean (true or false)')
    activate_cron = raw_activate_cron
    raw_cron_dry_run = payload.get('cron_dry_run', False)
    if not isinstance(raw_cron_dry_run, bool):
        raise DashboardError('cron_dry_run must be a JSON boolean (true or false)')
    if not isinstance(binding_data, dict) or not isinstance(task_data, dict):
        raise DashboardError('binding and task must be JSON objects')

    try:
        json.dumps(payload, allow_nan=False, ensure_ascii=False).encode('utf-8')
        norm = store_mod.normalize_binding_input(binding_data)
    except (store_mod.StoreError, TypeError, ValueError, RecursionError) as error:
        raise DashboardError(str(error)) from None

    _nonempty_str(task_data.get('id'), 'task.id')
    raw_mode = task_data.get('mode')
    if raw_mode not in ('completion', 'observation'):
        raise DashboardError('task.mode must be completion or observation')
    raw_tids = task_data.get('target_ids')
    if not isinstance(raw_tids, list) or not all(isinstance(x, str) and x.strip() for x in raw_tids):
        raise DashboardError('task.target_ids must be a list of session IDs')
    if raw_mode == 'completion' and not raw_tids:
        raise DashboardError('task.target_ids must not be empty for completion tasks')
    if 'supervisor_id' in task_data and task_data['supervisor_id'] != norm['id']:
        raise DashboardError(f'task.supervisor_id ({task_data["supervisor_id"]!r}) does not match binding.id ({norm["id"]!r})')
    _nonempty_str(task_data.get('instruction'), 'task.instruction')
    _nonempty_str(task_data.get('scope'), 'task.scope')
    raw_acc = task_data.get('acceptance')
    if not isinstance(raw_acc, list) or not raw_acc:
        raise DashboardError('task.acceptance must be a non-empty list')
    for idx, acc_item in enumerate(raw_acc):
        if isinstance(acc_item, str):
            if not acc_item.strip():
                raise DashboardError(f'task.acceptance[{idx}] must not be empty')
            if raw_mode == 'completion':
                raise DashboardError('each acceptance item of a completion task names its owner among the targets')
        elif isinstance(acc_item, dict):
            if set(acc_item) - {'id', 'text', 'owner'}:
                raise DashboardError('each acceptance item is an object with text, owner and optionally id')
            if not isinstance(acc_item.get('text'), str) or not acc_item['text'].strip():
                raise DashboardError(f'task.acceptance[{idx}].text must be a non-empty string')
            owner = acc_item.get('owner')
            if owner is not None:
                if not isinstance(owner, str) or not owner.strip():
                    raise DashboardError('each acceptance item is owned by one of the task targets')
            elif raw_mode == 'completion':
                raise DashboardError('each acceptance item of a completion task names its owner among the targets')
        else:
            raise DashboardError('each acceptance item must be a string or object with text and owner')
    raw_limits = task_data.get('limits')
    if raw_limits is not None:
        if not isinstance(raw_limits, dict):
            raise DashboardError('task.limits must be a JSON object')
        raw_spend = raw_limits.get('spend')
        if raw_spend is not None and not isinstance(raw_spend, dict):
            raise DashboardError('task.limits.spend must be a JSON object')
    raw_interval = task_data.get('interval_seconds', 600)
    if raw_interval is not None and (isinstance(raw_interval, bool) or not isinstance(raw_interval, int) or not 1 <= raw_interval <= 2**63 - 1):
        raise DashboardError('task.interval_seconds must be a positive integer or null')

    runtime_root = (env_map.get('PA2S_SUPERVISION_RUNTIME') or env_map.get('MRCALL_SUPERVISION_RUNTIME')) or str(_kit_state_base(env_map) / 'supervision/runtime')
    codex_ready = False

    def tr_fn(runtime):
        nonlocal codex_ready
        if transport_for is not None:
            return transport_for(runtime)
        if runtime == 'codex' and not codex_ready:
            _prepare_codex_probe(runtime_mod, runtime_root, mods)
            codex_ready = True
        return sched_mod.native_transport(runtime=runtime)

    existing_db = target_state / 'state.sqlite3'
    if existing_db.is_symlink():
        raise DashboardError(f'symlink database refused: {existing_db}')
    real_ledger_hint = None
    if existing_db.is_file():
        ro_conn = _open_ro(existing_db)
        try:
            version = ro_conn.execute('PRAGMA user_version').fetchone()[0]
            if version < 3:
                raise DashboardError(
                    'this state root uses schema 2 (or 1) and does not support cross-runtime or dashboard launch: '
                    'use a new state root (--state-dir)'
                )
            tid = task_data.get('id')
            if isinstance(tid, str) and ro_conn.execute('SELECT 1 FROM tasks WHERE id=?', (tid,)).fetchone():
                raise DashboardError(f'task {tid} already exists')
            if 'meta' in _existing_tables(ro_conn):
                mrow = ro_conn.execute("SELECT value FROM meta WHERE key='ledger_path'").fetchone()
                if mrow and mrow[0]:
                    real_ledger_hint = Path(mrow[0])
        finally:
            ro_conn.close()

    # Validate full creation, spend baseline, ledger claims, and authority rendering inside an isolated temp copy first.
    # The store's own shape validation (preview_task: acceptance, limits, harness, board_project, operator_channel -
    # including the rule that a brand-new task never accepts a caller-supplied acceptance id) runs BEFORE the
    # non-spawning liveness probe below, so no input the store rejects on shape ever reaches a probe.
    with tempfile.TemporaryDirectory(prefix='pa2s-launch-preview-') as tmpdir:
        stage_dir = Path(tmpdir) / 'stage'
        stage_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        stage_ledger = Path(tmpdir) / 'ledger.sqlite3'
        if existing_db.is_file():
            stage_db = stage_dir / 'state.sqlite3'
            if not _backup_sqlite_ro(existing_db, stage_db):
                raise DashboardError('state disappeared during preview')
            with closing(sqlite3.connect(stage_db)) as copy, copy:
                copy.execute("UPDATE meta SET value=? WHERE key='ledger_path'", (str(stage_ledger),))
        ledger_source = real_ledger_hint
        if ledger_source is None:
            ledger_env = (env_map.get('PA2S_SUPERVISION_LEDGER') or env_map.get('MRCALL_SUPERVISION_LEDGER'))
            ledger_source = _abs_no_follow(ledger_env) if ledger_env else (_kit_state_base(env) / 'ledger/ledger.sqlite3')
        if ledger_source is not None and ledger_source.exists() and not ledger_source.is_symlink():
            _backup_sqlite_ro(ledger_source, stage_ledger)
        stage_store = store_mod.Store(stage_dir, ledger_path=stage_ledger)
        try:
            stage_binding = stage_store.bind(binding_data)
            stage_mandate = stage_store.record_dashboard_mandate_message(mandate_text)
            stage_spec = _prepare_task_spec(task_data, stage_binding['id'], stage_mandate['ref'])
            store_mod.text(stage_spec.get('actor', 'operator'), 'actor')
            if 'next_run_at' in stage_spec:
                store_mod.timestamp(stage_spec['next_run_at'])
            validated = stage_store.preview_task(stage_spec)
            spend = validated['limits'].get('spend')
            if spend and spend['unit'] == 'allowance_percent':
                participants = stage_store._participating_runtimes(stage_binding, validated['target_ids'])
                if participants != ['codex']:
                    raise DashboardError('allowance_percent requires all spending sessions to use Codex')
            if transport_for is None and ('codex' in norm['runtimes'] or validated['operator_channel'].get('runtime') == 'codex'):
                _prepare_codex_probe(runtime_mod, runtime_root, mods)
                codex_ready = True

            # Non-spawning liveness check on each existing root session, only after shape validation passed
            for participant in norm['participants']:
                rt = participant['runtime']
                sid = participant['session_id']
                try:
                    meta = tr_fn(rt).metadata(sid)
                except Exception as error:
                    raise DashboardError(f'live root session unavailable ({rt}:{sid}): {error}') from None
                if meta.get('id') != sid or meta.get('parentThreadId') or meta.get('canAcceptDirectInput') is not True:
                    raise DashboardError(f'participant is not a live root session accepting direct input: {rt}:{sid}')

            stage_baseline = observe_mod.baseline(stage_store, lambda b: tr_fn(b['runtime']), stage_binding, validated, time.time())
            stage_task = stage_store.create_task(stage_spec, baseline=stage_baseline)
            preview_authority = cli_mod.shown(stage_store, stage_task)
            if dry_run:
                return {
                    'dry_run': True,
                    'binding': stage_binding,
                    'task': stage_task,
                    'authority': preview_authority,
                    'operator_channel': stage_task.get('operator_channel'),
                }
        except (store_mod.StoreError, sqlite3.Error, TypeError, ValueError, OverflowError, RuntimeError, OSError) as error:
            raise DashboardError(str(error)) from None
        finally:
            stage_store.close()

    # Validate cron activation preconditions cleanly BEFORE committing binding/task to real DB
    if activate_cron and 'claude' in norm['runtimes'] and not (payload.get('claude_path') or shutil.which('claude', path=env_map.get('PATH'))):
        raise DashboardError('Claude executable unavailable for cron')

    interpreter = sys.executable
    if activate_cron and cron_factory is None:
        if runtime_mod is not None and hasattr(runtime_mod, 'python_interpreter'):
            try:
                interpreter = runtime_mod.python_interpreter(runtime_root)
            except store_mod.StoreError as error:
                if 'codex' in norm['runtimes']:
                    raise DashboardError(str(error)) from None
                interpreter = sys.executable
        elif 'codex' in norm['runtimes']:
            raise DashboardError('supervision runtime helper unavailable')

    cron_obj = cron_factory(target_state, interpreter) if cron_factory else cron_mod.Cron(
        target_state, cli_path=str(mods['_dir'] / 'cli.py'), interpreter=interpreter, env=env_map
    )

    if activate_cron:
        try:
            cron_obj.apply(True, dry_run=True, codex_path=payload.get('codex_path'), claude_path=payload.get('claude_path'))
        except store_mod.StoreError as error:
            raise DashboardError(str(error)) from None

    ledger_override = (env_map.get('PA2S_SUPERVISION_LEDGER') or env_map.get('MRCALL_SUPERVISION_LEDGER')) if not existing_db.is_file() else None
    try:
        with cron_mod.mutation_lock() as lock, closing(store_mod.Store(target_state, ledger_path=ledger_override)) as store:
            return _launch_task(store, mods, binding_data, task_data, validated, mandate_text, payload, tr_fn, cron_obj, lock)
    except (store_mod.StoreError, sqlite3.Error) as error:
        raise DashboardError(str(error)) from None


def _launch_task(store, mods, binding_data, task_data, validated, mandate_text, payload, tr_fn, cron_obj, lock):
    store_mod = mods['store']
    observe_mod = mods['observe']
    cli_mod = mods['cli']
    cron_mod = mods['cron']
    activate_cron = payload.get('activate_cron', False)
    raw_cron_dry_run = payload.get('cron_dry_run', False)
    ledger_problems = []
    cron_res = None
    cron_changed = False
    prev_crontab = None
    if activate_cron:
        try:
            cron_res = cron_mod.activate(
                store,
                tr_fn,
                binding_data,
                cron=cron_obj,
                _lock=lock,
                dry_run=raw_cron_dry_run,
                codex_path=payload.get('codex_path'),
                claude_path=payload.get('claude_path'),
            )
        except Exception as error:
            if isinstance(error, store_mod.StoreError):
                raise DashboardError(str(error)) from None
            raise DashboardError('cron activation failed: ' + str(error)) from None
        cron_meta = cron_res.get('cron') or {}
        cron_changed = bool(not raw_cron_dry_run and cron_meta.get('changed'))
        prev_crontab = cron_meta.get('previous')
        ledger_problems.extend(cron_res.get('ledger_problems', []))
    if activate_cron and not raw_cron_dry_run:
        binding = cron_res['binding']
    else:
        try:
            binding = store.bind(binding_data)
        except store_mod.StateCommittedError as committed:
            binding = committed.result
            ledger_problems.append(f'bind: {committed}')
    try:
        baseline = observe_mod.baseline(store, lambda b: tr_fn(b['runtime']), binding, validated, time.time())
        if validated['mode'] == 'completion':
            unread = [s for s in [binding['session_id'], *validated['target_ids']] if not baseline.get(s)]
            if unread:
                raise store_mod.StoreError(
                    'the token counter of ' + ', '.join(unread) + ' could not be read, so the spend limit could not be measured: creation refused'
                )
        store._measurable(validated, binding)
        mandate = store.record_dashboard_mandate_message(mandate_text)
        task_spec = _prepare_task_spec(task_data, binding['id'], mandate['ref'])
        try:
            task = store.create_task(task_spec, baseline=baseline)
        except store_mod.StateCommittedError as committed:
            task = committed.result
            ledger_problems.append(f'task creation: {committed}')
    except Exception as orig_error:
        rb_errors = []
        if binding['reactivated']:
            try:
                detached = store.detach({'id': binding['id'], 'reason': 'supervision launch rollback'},
                                        rollback_generation=binding['generation'])
                if detached['status'] == 'active':
                    cron_changed = False
                    rb_errors.append('binding retained because another operation uses it')
            except Exception as rb_err:
                rb_errors.append('binding detach rollback: ' + str(rb_err))
        if cron_changed:
            try:
                if prev_crontab is not None and hasattr(cron_obj, 'restore'):
                    cron_obj.restore(prev_crontab, cron_meta.get('crontab'), _lock=lock)
                else:
                    cron_obj.apply(False, _lock=lock)
            except Exception as rb_err:
                rb_errors.append('cron rollback: ' + str(rb_err))
        if rb_errors or ledger_problems:
            details = [str(orig_error), *ledger_problems]
            if rb_errors:
                details.append('rollback failed: ' + '; '.join(rb_errors))
            raise DashboardError('; '.join(details)) from orig_error
        raise
    result = {'committed': True, 'binding': binding, 'mandate': mandate, 'task': task, 'cron': cron_res}
    if ledger_problems:
        result['ledger_problems'] = ledger_problems
    try:
        result['authority'] = cli_mod.shown(store, task)
    except Exception as error:
        result.update(authority=None, authority_error=str(error))
    return result
