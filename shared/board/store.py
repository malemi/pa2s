"""Owner-only append-only SQLite store for the PA²S shared local board."""
from __future__ import annotations

import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import time
from urllib.parse import quote
import uuid

BOARD_SCHEMA_VERSION = 1
RUNTIMES = ('claude', 'codex', 'opencode', 'agy', 'muse', 'dashboard', 'operator')
AGENT_RUNTIMES = ('claude', 'codex', 'opencode', 'agy', 'muse')
KINDS = ('message', 'claim', 'release', 'handoff', 'hold', 'veto', 'lift', 'question', 'reply')
REPLYABLE_KINDS = ('question', 'message', 'handoff', 'reply')
ATTRIBUTION_SOURCES = ('env', 'self-declared', 'dashboard')
DELIVERY_MODES = ('auto', 'none')
DEFAULT_MAX_HOPS = 4
MAX_HOPS_LIMIT = 16


class BoardError(ValueError):
    pass


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise BoardError(f'{name} must be a nonempty string')
    return value.strip()


def validate_session_id(value, name='session_id'):
    """Accept 1-128 printable characters with no whitespace or control characters."""
    if not isinstance(value, str) or not value or len(value) > 128:
        raise BoardError(f'{name} must be 1 to 128 characters')
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or not ch.isprintable() for ch in value):
        raise BoardError(f'{name} must contain printable non-whitespace characters only')
    return value


def _validate_max_hops(value):
    if value is None:
        return DEFAULT_MAX_HOPS
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_HOPS_LIMIT:
        raise BoardError(f'max_hops must be an integer in 1..{MAX_HOPS_LIMIT}')
    return value


def _validate_max_tokens(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise BoardError('max_tokens must be a positive integer')
    return value


def default_kit_home(env=None):
    env = os.environ if env is None else env
    explicit = (env.get('PA2S_HOME') or '').strip() or (env.get('MRCALL_KIT_HOME') or '').strip()
    if explicit:
        return Path(explicit).expanduser().absolute()
    return (Path.home() / '.config/pa2s').absolute()


def default_board_home(env=None):
    env = os.environ if env is None else env
    explicit = (env.get('PA2S_BOARD_HOME') or '').strip() or (env.get('MRCALL_KIT_BOARD_HOME') or '').strip()
    if explicit:
        return Path(explicit).expanduser().absolute()
    base = Path(env.get('XDG_STATE_HOME') or str(Path.home() / '.local/state')).expanduser()
    return (base / 'pa2s' / 'board').absolute()


def _load_memory_project_root():
    # A symlink installation must discover its installed optional features,
    # rather than the memory package that happens to exist in the source checkout.
    here = Path(__file__).absolute()
    candidates = [
        here.parents[1] / 'memory' / 'paths.py',
        here.parents[2] / 'shared' / 'memory' / 'paths.py',
    ]
    for candidate in candidates:
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location('board_memory_paths', candidate)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                fn = getattr(module, 'project_root', None)
                if callable(fn):
                    return fn
    return None


def project_root(start=None):
    """Canonical project root matching shared/memory/paths.py (linked worktree -> main worktree)."""
    memory_fn = _load_memory_project_root()
    if memory_fn is not None:
        return memory_fn(start)
    start_path = Path.cwd() if start is None else Path(start)
    try:
        output = subprocess.run(
            ['git', '-C', str(start_path), 'rev-parse', '--show-toplevel'],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if output.returncode != 0:
        return None
    toplevel = str(Path(output.stdout.strip()).resolve())
    try:
        dirs = subprocess.run(
            ['git', '-C', str(start_path), 'rev-parse', '--path-format=absolute',
             '--absolute-git-dir', '--git-common-dir'],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return toplevel
    lines = dirs.stdout.splitlines() if dirs.returncode == 0 else []
    if len(lines) == 2:
        git_dir, common_dir = Path(lines[0]), Path(lines[1])
        if git_dir != common_dir and common_dir.name == '.git':
            return str(common_dir.parent.resolve())
    return toplevel


def canonical_project(path=None, cwd=None):
    """Resolve canonical Git project root, requiring a Git repo when path is omitted."""
    if path is None:
        root = project_root(cwd)
        if root is None:
            raise BoardError('not inside a Git repository; pass --project PATH or --all-projects')
        return root
    resolved = Path(path).expanduser().resolve()
    root = project_root(resolved) if resolved.exists() else None
    return root if root is not None else str(resolved)


def detect_actor(runtime=None, session_id=None, env=None):
    """Return (runtime, session_id, attribution_source) from client env or explicit args."""
    env = os.environ if env is None else env
    if runtime is None and session_id is None:
        detected = []
        cc_id = (env.get('CLAUDE_CODE_SESSION_ID') or '').strip()
        if cc_id:
            detected.append(('claude', cc_id, 'CLAUDE_CODE_SESSION_ID'))
        codex_id = (env.get('CODEX_THREAD_ID') or '').strip()
        if codex_id:
            detected.append(('codex', codex_id, 'CODEX_THREAD_ID'))
        agy_root = (env.get('ANTIGRAVITY_ROOT_CONVERSATION_ID') or '').strip()
        agy_conv = (env.get('ANTIGRAVITY_CONVERSATION_ID') or '').strip()
        if agy_root:
            detected.append(('agy', agy_root, 'ANTIGRAVITY_ROOT_CONVERSATION_ID'))
        elif agy_conv:
            detected.append(('agy', agy_conv, 'ANTIGRAVITY_CONVERSATION_ID'))
        oc_id = (env.get('PA2S_OPENCODE_SESSION_ID') or '').strip() or (env.get('OPENCODE_SESSION_ID') or '').strip()
        if oc_id:
            var_name = 'PA2S_OPENCODE_SESSION_ID' if (env.get('PA2S_OPENCODE_SESSION_ID') or '').strip() else 'OPENCODE_SESSION_ID'
            detected.append(('opencode', oc_id, var_name))

        if len(detected) > 1:
            vars_list = ' and '.join(item[2] for item in detected)
            raise BoardError(
                f'ambiguous environment: both {vars_list} are set; '
                'pass --runtime and --session-id'
            )
        if len(detected) == 1:
            rt, sid, var_name = detected[0]
            return rt, validate_session_id(sid, var_name), 'env'
        raise BoardError(
            'actor runtime and session_id required: pass --runtime and --session-id '
            '(none of CLAUDE_CODE_SESSION_ID, CODEX_THREAD_ID, ANTIGRAVITY_CONVERSATION_ID, '
            'or OPENCODE_SESSION_ID is set)'
        )
    if runtime is None or session_id is None:
        raise BoardError('both --runtime and --session-id must be provided together')
    if runtime not in RUNTIMES:
        raise BoardError(f'runtime must be one of {RUNTIMES}; got {runtime!r}')
    return runtime, validate_session_id(session_id, 'session_id'), 'self-declared'


def _validate_actor(runtime, session_id, attribution_source):
    if runtime not in RUNTIMES:
        raise BoardError(f'runtime must be one of {RUNTIMES}; got {runtime!r}')
    session_id = validate_session_id(session_id, 'session_id')
    if attribution_source not in ATTRIBUTION_SOURCES:
        raise BoardError(f'attribution_source must be one of {ATTRIBUTION_SOURCES}; got {attribution_source!r}')
    return runtime, session_id, attribution_source


def _validate_target(target_runtime, target_session_id):
    if target_runtime is not None and target_runtime not in RUNTIMES:
        raise BoardError(f'target_runtime must be one of {RUNTIMES}; got {target_runtime!r}')
    if target_session_id is not None:
        target_session_id = validate_session_id(target_session_id, 'target_session_id')
    return target_runtime, target_session_id


def _validate_deliver(deliver):
    if deliver is not None and deliver not in DELIVERY_MODES:
        raise BoardError(f'deliver must be one of {DELIVERY_MODES}; got {deliver!r}')
    return deliver


class BoardStore:
    def __init__(self, board_home=None, read_only=False, env=None, *, lock_timeout=None):
        self.root = Path(board_home or default_board_home(env)).expanduser().absolute()
        self.path = self.root / 'board.sqlite3'
        if lock_timeout is None:
            lock_timeout = 1 if read_only else 10
        self.read_only = bool(read_only)
        self.conn = None

        for part in [self.root, *self.root.parents]:
            if part.is_symlink():
                raise BoardError(f'symlink board path refused: {part}')

        if self.read_only:
            if self.path.is_symlink():
                raise BoardError(f'symlink board file refused: {self.path}')
            if not self.path.exists():
                return
            self._private(self.root, directory=True)
            self._check_sqlite_files()
            try:
                wal_present = Path(str(self.path) + '-wal').exists()
                mode = 'mode=ro' if wal_present else 'mode=ro&immutable=1'
                self.conn = sqlite3.connect(
                    f'file:{quote(str(self.path))}?{mode}', uri=True, timeout=lock_timeout, isolation_level=None
                )
                self.conn.row_factory = sqlite3.Row
                version = self.conn.execute('PRAGMA user_version').fetchone()[0]
                if version != BOARD_SCHEMA_VERSION:
                    raise BoardError(
                        f'unsupported board schema version {version}; expected {BOARD_SCHEMA_VERSION}'
                    )
                has_entries = self.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='entries'"
                ).fetchone()
                if not has_entries:
                    raise BoardError('corrupt board store: missing entries table')
            except BoardError:
                self.close()
                raise
            except sqlite3.Error as error:
                self.close()
                raise BoardError(f'unreadable board store {self.path}: {error}') from None
            return

        # Never chmod the shared parent directory (e.g. ~/.local/state/pa2s/).
        self.root.parent.mkdir(parents=True, exist_ok=True)
        self.root.mkdir(mode=0o700, exist_ok=True)
        self._private(self.root, directory=True)
        lock_path = self.root / '.lock'
        if lock_path.is_symlink():
            raise BoardError(f'symlink board lock refused: {lock_path}')
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            lock_info = os.fstat(lock_fd)
            if (
                not stat.S_ISREG(lock_info.st_mode)
                or lock_info.st_uid != os.getuid()
                or stat.S_IMODE(lock_info.st_mode) & 0o077
                or lock_info.st_nlink != 1
            ):
                raise BoardError(f'unsafe ownership, type, permissions or hard-link: {lock_path}')
            os.fchmod(lock_fd, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            self._check_sqlite_files()
            if self.path.is_symlink():
                raise BoardError(f'symlink board file refused: {self.path}')
            if not self.path.exists():
                self._create_initial_db()
            self._private(self.path)
            self.conn = sqlite3.connect(self.path, timeout=lock_timeout, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute('PRAGMA recursive_triggers=ON')
            try:
                self.conn.execute('PRAGMA journal_mode=WAL')
                with self._transaction():
                    self._schema()
            except BaseException:
                self.close()
                raise
        finally:
            os.close(lock_fd)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def _check_sqlite_files(self):
        for suffix in ('', '-wal', '-shm', '-journal'):
            candidate = Path(str(self.path) + suffix)
            if candidate.exists() or candidate.is_symlink():
                try:
                    self._private(candidate)
                except BoardError:
                    # A WAL/SHM sidecar can disappear mid-checkpoint on concurrent writer close.
                    if suffix and not candidate.exists() and not candidate.is_symlink():
                        continue
                    raise

    @staticmethod
    def _private(path, directory=False):
        try:
            info = path.lstat()
        except OSError as error:
            raise BoardError(f'unreadable board path {path}: {error}') from None
        wanted = stat.S_ISDIR if directory else stat.S_ISREG
        if not wanted(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise BoardError(f'unsafe ownership, type or permissions: {path}')
        if not directory and info.st_nlink != 1:
            raise BoardError(f'hard-linked board file refused: {path}')

    def _create_initial_db(self):
        tmp_path = self.root / f'.board.init.{os.getpid()}.{uuid.uuid4().hex[:8]}'
        fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        conn = None
        try:
            conn = sqlite3.connect(tmp_path, timeout=10, isolation_level=None)
            conn.execute('PRAGMA journal_mode=DELETE')
            conn.execute('BEGIN IMMEDIATE')
            try:
                self._apply_schema_statements(conn)
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise
            conn.close()
            conn = None
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.path)
        except BaseException:
            if conn is not None:
                conn.close()
            for suffix in ('', '-wal', '-shm', '-journal'):
                try:
                    Path(str(tmp_path) + suffix).unlink()
                except OSError:
                    pass
            raise

    @staticmethod
    def _apply_schema_statements(conn):
        statements = [
            'CREATE TABLE entries ('
            'sequence INTEGER PRIMARY KEY AUTOINCREMENT, '
            'id TEXT NOT NULL UNIQUE, '
            'project_root TEXT NOT NULL, '
            'runtime TEXT NOT NULL, '
            'session_id TEXT NOT NULL, '
            'attribution_source TEXT NOT NULL, '
            'kind TEXT NOT NULL, '
            'scope_key TEXT, '
            'ref_id TEXT, '
            'body TEXT NOT NULL, '
            'metadata_json TEXT NOT NULL, '
            'created_at REAL NOT NULL)',
            'CREATE INDEX entries_project_seq ON entries(project_root, sequence)',
            'CREATE INDEX entries_ref ON entries(ref_id)',
            'CREATE INDEX entries_scope ON entries(project_root, scope_key, sequence)',
            "CREATE TRIGGER entries_no_update BEFORE UPDATE ON entries BEGIN SELECT RAISE(ABORT, 'append-only table'); END",
            "CREATE TRIGGER entries_no_delete BEFORE DELETE ON entries BEGIN SELECT RAISE(ABORT, 'append-only table'); END",
            f'PRAGMA user_version={BOARD_SCHEMA_VERSION}',
        ]
        for statement in statements:
            conn.execute(statement)

    def _schema(self):
        version = self.conn.execute('PRAGMA user_version').fetchone()[0]
        if version > BOARD_SCHEMA_VERSION:
            raise BoardError(f'newer board schema {version}; supported {BOARD_SCHEMA_VERSION}')
        if version == BOARD_SCHEMA_VERSION:
            return
        tables = self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if tables:
            raise BoardError('unversioned populated board database refused')
        self._apply_schema_statements(self.conn)

    @contextlib.contextmanager
    def _transaction(self):
        if self.read_only:
            raise BoardError('board store opened read-only')
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            yield self.conn
            self.conn.execute('COMMIT')
        except BaseException:
            self.conn.execute('ROLLBACK')
            raise

    @staticmethod
    def _row_to_dict(row):
        item = dict(row)
        item['metadata'] = json.loads(item.pop('metadata_json') or '{}')
        return item

    def _insert(self, project_root, runtime, session_id, attribution_source, kind, body,
                scope_key=None, ref_id=None, metadata=None):
        project_root = _text(project_root, 'project_root')
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        if kind not in KINDS:
            raise BoardError(f'kind must be one of {KINDS}; got {kind!r}')
        body = _text(body, 'body')
        if scope_key is not None:
            scope_key = _text(scope_key, 'scope_key')
        if ref_id is not None:
            ref_id = _text(ref_id, 'ref_id')
        meta_json = json.dumps(metadata or {}, sort_keys=True, allow_nan=False)
        entry_id = 'bd-' + uuid.uuid4().hex[:12]
        now = time.time()
        self.conn.execute(
            'INSERT INTO entries(id, project_root, runtime, session_id, attribution_source, kind, '
            'scope_key, ref_id, body, metadata_json, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            (entry_id, project_root, runtime, session_id, attribution_source, kind,
             scope_key, ref_id, body, meta_json, now),
        )
        row = self.conn.execute('SELECT * FROM entries WHERE id=?', (entry_id,)).fetchone()
        return self._row_to_dict(row)

    def _routing_metadata(self, runtime, session_id, *, parent=None, target_runtime=None,
                          target_session_id=None, max_hops=None, max_tokens=None,
                          deliver=None, extra=None):
        target_runtime, target_session_id = _validate_target(target_runtime, target_session_id)
        deliver = _validate_deliver(deliver)
        requested_hops = _validate_max_hops(max_hops) if max_hops is not None else None
        validated_tokens = _validate_max_tokens(max_tokens)

        meta = dict(extra or {})
        if parent is not None:
            parent_meta = json.loads(parent['metadata_json'] or '{}')
            thread_root = parent_meta.get('thread_root_id') or parent['id']
            parent_hop = parent_meta.get('hop_count', 0)
            if isinstance(parent_hop, bool) or not isinstance(parent_hop, int) or parent_hop < 0:
                parent_hop = 0
            hop_count = parent_hop + 1
            parent_max = parent_meta.get('max_hops')
            if isinstance(parent_max, bool) or not isinstance(parent_max, int) or parent_max < 1:
                parent_max = DEFAULT_MAX_HOPS
            effective_max_hops = min(requested_hops, parent_max) if requested_hops is not None else parent_max
            meta['thread_root_id'] = thread_root
            meta['hop_count'] = hop_count
            meta['max_hops'] = effective_max_hops

            if target_runtime is None and target_session_id is None:
                if (
                    parent['runtime'] in AGENT_RUNTIMES
                    and (parent['runtime'], parent['session_id']) != (runtime, session_id)
                ):
                    target_runtime = parent['runtime']
                    target_session_id = parent['session_id']

            parent_spend = parent_meta.get('spend_limit')
            if validated_tokens is not None:
                if (
                    isinstance(parent_spend, dict)
                    and parent_spend.get('unit') == 'tokens'
                    and isinstance(parent_spend.get('max'), int)
                    and parent_spend['max'] > 0
                ):
                    meta['spend_limit'] = {'unit': 'tokens', 'max': min(validated_tokens, parent_spend['max'])}
                else:
                    meta['spend_limit'] = {'unit': 'tokens', 'max': validated_tokens}
            elif isinstance(parent_spend, dict):
                meta['spend_limit'] = dict(parent_spend)
        else:
            meta['hop_count'] = 0
            meta['max_hops'] = requested_hops if requested_hops is not None else DEFAULT_MAX_HOPS
            if validated_tokens is not None:
                meta['spend_limit'] = {'unit': 'tokens', 'max': validated_tokens}

        if target_runtime is not None:
            meta['to_runtime'] = target_runtime
        if target_session_id is not None:
            meta['to_session'] = target_session_id

        addressed = bool(meta.get('to_runtime') or meta.get('to_session'))
        if deliver is not None:
            meta['deliver'] = deliver
        else:
            meta['deliver'] = 'auto' if addressed else 'none'
        return meta

    def _derive_state(self, project_root=None):
        if self.conn is None:
            return {
                'claims': [], 'holds': [], 'vetoes': [],
                'open_questions': [], 'all_questions': [], 'total': 0, 'projects': [],
            }
        query = 'SELECT * FROM entries'
        params = ()
        if project_root is not None:
            query += ' WHERE project_root=?'
            params = (project_root,)
        query += ' ORDER BY sequence ASC'
        rows = self.conn.execute(query, params).fetchall()
        claims = {}
        holds = {}
        vetoes = {}
        questions = {}
        replies = {}
        projects = {}
        for row in rows:
            item = self._row_to_dict(row)
            proj = item['project_root']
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
        ordered_projects = [p for p, _ in sorted(projects.items(), key=lambda pair: (-pair[1], pair[0]))]
        return {
            'claims': list(claims.values()),
            'holds': list(holds.values()),
            'vetoes': list(vetoes.values()),
            'open_questions': open_questions,
            'all_questions': [q | {'replies': replies[q['id']]} for q in questions.values()],
            'total': len(rows),
            'projects': ordered_projects,
        }

    def post(self, project_root, runtime, session_id, body, scope_key=None, ref_id=None,
             attribution_source='self-declared', metadata=None, target_runtime=None,
             target_session_id=None, max_hops=None, max_tokens=None, deliver=None):
        project_root = _text(project_root, 'project_root')
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        clean_ref = _text(ref_id, 'ref_id') if ref_id is not None else None
        with self._transaction():
            parent = None
            if clean_ref is not None:
                parent = self.conn.execute('SELECT * FROM entries WHERE id=?', (clean_ref,)).fetchone()
            meta = self._routing_metadata(
                runtime, session_id, parent=parent, target_runtime=target_runtime,
                target_session_id=target_session_id, max_hops=max_hops, max_tokens=max_tokens,
                deliver=deliver, extra=metadata,
            )
            return self._insert(project_root, runtime, session_id, attribution_source, 'message', body,
                                scope_key=scope_key, ref_id=clean_ref, metadata=meta)

    def claim(self, project_root, runtime, session_id, scope_key, reason='', force=False,
              attribution_source='self-declared'):
        project_root = _text(project_root, 'project_root')
        scope_key = _text(scope_key, 'scope_key')
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        with self._transaction():
            last = self.conn.execute(
                "SELECT * FROM entries WHERE project_root=? AND scope_key=? AND kind IN ('claim','release') "
                'ORDER BY sequence DESC LIMIT 1',
                (project_root, scope_key),
            ).fetchone()
            forced = False
            if last is not None and last['kind'] == 'claim':
                same_owner = last['runtime'] == runtime and last['session_id'] == session_id
                if not same_owner:
                    if not force:
                        raise BoardError(
                            f"scope {scope_key!r} is already claimed by {last['runtime']}:{last['session_id']}; "
                            'use --force --reason to override'
                        )
                    if not isinstance(reason, str) or not reason.strip():
                        raise BoardError('conflicting claim --force requires a non-empty --reason')
                    forced = True
            body = reason.strip() if isinstance(reason, str) and reason.strip() else f'Claimed {scope_key}'
            return self._insert(
                project_root, runtime, session_id, attribution_source, 'claim', body,
                scope_key=scope_key, ref_id=last['id'] if forced else None,
                metadata={'forced': forced} if forced else {},
            )

    def release(self, project_root, runtime, session_id, scope_key, reason='', force=False,
                attribution_source='self-declared'):
        project_root = _text(project_root, 'project_root')
        scope_key = _text(scope_key, 'scope_key')
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        with self._transaction():
            last = self.conn.execute(
                "SELECT * FROM entries WHERE project_root=? AND scope_key=? AND kind IN ('claim','release') "
                'ORDER BY sequence DESC LIMIT 1',
                (project_root, scope_key),
            ).fetchone()
            if last is None or last['kind'] != 'claim':
                raise BoardError(f'no active claim for scope {scope_key!r} in {project_root}')
            same_owner = last['runtime'] == runtime and last['session_id'] == session_id
            forced = False
            if not same_owner:
                if not force:
                    raise BoardError(
                        f"scope {scope_key!r} is claimed by {last['runtime']}:{last['session_id']}; "
                        'use --force --reason to release'
                    )
                if not isinstance(reason, str) or not reason.strip():
                    raise BoardError('force-releasing another session claim requires a non-empty --reason')
                forced = True
            body = reason.strip() if isinstance(reason, str) and reason.strip() else f'Released {scope_key}'
            return self._insert(
                project_root, runtime, session_id, attribution_source, 'release', body,
                scope_key=scope_key, ref_id=last['id'],
                metadata={'forced': forced} if forced else {},
            )

    def handoff(self, project_root, runtime, session_id, body, target_runtime=None, target_session_id=None,
                recall_ref=None, scope_key=None, attribution_source='self-declared',
                max_hops=None, max_tokens=None, deliver=None):
        project_root = _text(project_root, 'project_root')
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        extra = {}
        if recall_ref is not None:
            extra['recall_ref'] = _text(recall_ref, 'recall_ref')
        meta = self._routing_metadata(
            runtime, session_id, parent=None, target_runtime=target_runtime,
            target_session_id=target_session_id, max_hops=max_hops, max_tokens=max_tokens,
            deliver=deliver, extra=extra,
        )
        with self._transaction():
            return self._insert(
                project_root, runtime, session_id, attribution_source, 'handoff', body,
                scope_key=scope_key, ref_id=extra.get('recall_ref'), metadata=meta,
            )

    def hold(self, project_root, runtime, session_id, reason, scope_key='project',
             attribution_source='self-declared'):
        with self._transaction():
            return self._insert(
                project_root, runtime, session_id, attribution_source, 'hold',
                _text(reason, 'reason'), scope_key=_text(scope_key, 'scope_key'),
            )

    def veto(self, project_root, runtime, session_id, reason, scope_key='project',
             attribution_source='self-declared'):
        with self._transaction():
            return self._insert(
                project_root, runtime, session_id, attribution_source, 'veto',
                _text(reason, 'reason'), scope_key=_text(scope_key, 'scope_key'),
            )

    def lift(self, runtime, session_id, ref_id, reason, attribution_source='self-declared', project_root=None):
        ref_id = _text(ref_id, 'ref_id')
        reason = _text(reason, 'reason')
        expected_project = _text(project_root, 'project_root') if project_root is not None else None
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        with self._transaction():
            target = self.conn.execute('SELECT * FROM entries WHERE id=?', (ref_id,)).fetchone()
            if target is None or target['kind'] not in ('hold', 'veto'):
                raise BoardError(f'{ref_id} is not an existing hold or veto marker')
            if expected_project is not None and target['project_root'] != expected_project:
                raise BoardError(f'{ref_id} belongs to project {target["project_root"]}, not {expected_project}')
            lifted = self.conn.execute(
                "SELECT id FROM entries WHERE kind='lift' AND ref_id=?", (ref_id,)
            ).fetchone()
            if lifted is not None:
                raise BoardError(f'{ref_id} is already lifted ({lifted["id"]})')
            return self._insert(
                target['project_root'], runtime, session_id, attribution_source, 'lift', reason,
                scope_key=target['scope_key'], ref_id=ref_id,
                metadata={'lifted_kind': target['kind']},
            )

    def question(self, project_root, runtime, session_id, body, scope_key=None,
                 attribution_source='self-declared', target_runtime=None, target_session_id=None,
                 max_hops=None, max_tokens=None, deliver=None):
        project_root = _text(project_root, 'project_root')
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        meta = self._routing_metadata(
            runtime, session_id, parent=None, target_runtime=target_runtime,
            target_session_id=target_session_id, max_hops=max_hops, max_tokens=max_tokens,
            deliver=deliver,
        )
        with self._transaction():
            return self._insert(
                project_root, runtime, session_id, attribution_source, 'question', body,
                scope_key=scope_key, metadata=meta,
            )

    def reply(self, runtime, session_id, ref_id, body, attribution_source='self-declared', project_root=None,
              target_runtime=None, target_session_id=None, max_hops=None, max_tokens=None, deliver=None):
        ref_id = _text(ref_id, 'ref_id')
        body = _text(body, 'body')
        expected_project = _text(project_root, 'project_root') if project_root is not None else None
        runtime, session_id, attribution_source = _validate_actor(runtime, session_id, attribution_source)
        with self._transaction():
            target = self.conn.execute('SELECT * FROM entries WHERE id=?', (ref_id,)).fetchone()
            if target is None or target['kind'] not in REPLYABLE_KINDS:
                raise BoardError(f'{ref_id} is not a replyable board entry (expected one of {REPLYABLE_KINDS})')
            if expected_project is not None and target['project_root'] != expected_project:
                raise BoardError(f'{ref_id} belongs to project {target["project_root"]}, not {expected_project}')
            meta = self._routing_metadata(
                runtime, session_id, parent=target, target_runtime=target_runtime,
                target_session_id=target_session_id, max_hops=max_hops, max_tokens=max_tokens,
                deliver=deliver,
            )
            return self._insert(
                target['project_root'], runtime, session_id, attribution_source, 'reply', body,
                scope_key=target['scope_key'], ref_id=ref_id, metadata=meta,
            )

    def max_sequence(self):
        if self.conn is None:
            return 0
        row = self.conn.execute('SELECT COALESCE(MAX(sequence), 0) FROM entries').fetchone()
        return int(row[0]) if row else 0

    def entry_by_id(self, entry_id):
        if self.conn is None:
            return None
        row = self.conn.execute('SELECT * FROM entries WHERE id=?', (entry_id,)).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def thread_entries(self, thread_root_id, limit=100):
        if self.conn is None:
            return []
        rows = self.conn.execute(
            'SELECT * FROM entries WHERE id=? OR ref_id=? ORDER BY sequence ASC LIMIT ?',
            (thread_root_id, thread_root_id, limit),
        ).fetchall()
        # Also include deeper descendants sharing metadata_json.thread_root_id.
        all_rows = self.conn.execute(
            'SELECT * FROM entries WHERE id=? OR metadata_json LIKE ? ORDER BY sequence ASC LIMIT ?',
            (thread_root_id, f'%"thread_root_id": "{thread_root_id}"%', limit),
        ).fetchall()
        by_seq = {}
        for row in (*rows, *all_rows):
            item = self._row_to_dict(row)
            if item['id'] == thread_root_id or item['metadata'].get('thread_root_id') == thread_root_id:
                by_seq[item['sequence']] = item
        return [by_seq[seq] for seq in sorted(by_seq)][:limit]

    def feed(self, project=None, kind=None, since_seq=0, limit=50):
        if kind is not None and kind not in KINDS:
            raise BoardError(f'kind must be one of {KINDS}; got {kind!r}')
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise BoardError('limit must be an integer in 1..1000')
        if not isinstance(since_seq, int) or isinstance(since_seq, bool) or since_seq < 0:
            raise BoardError('since_seq must be a nonnegative integer')
        if self.conn is None:
            return []
        clauses, params = [], []
        if project is not None:
            clauses.append('project_root=?')
            params.append(project)
        if kind is not None:
            clauses.append('kind=?')
            params.append(kind)
        if since_seq > 0:
            clauses.append('sequence>?')
            params.append(since_seq)
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        order = 'ASC' if since_seq > 0 else 'DESC'
        rows = self.conn.execute(
            f'SELECT * FROM entries {where} ORDER BY sequence {order} LIMIT ?',
            (*params, limit),
        ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def active_vetoes(self, project=None):
        return self._derive_state(project)['vetoes']

    def status(self, project=None, recent_limit=20):
        state = self._derive_state(project)
        return {
            'path': str(self.path),
            'board_home': str(self.root),
            'exists': self.conn is not None,
            'project': project,
            'projects': state['projects'],
            'total_entries': state['total'],
            'active_claims': state['claims'],
            'active_holds': state['holds'],
            'active_vetoes': state['vetoes'],
            'open_questions': state['open_questions'],
            'all_questions': state['all_questions'],
            'recent_entries': self.feed(project=project, limit=recent_limit),
        }


def active_vetoes(board_home=None, project_root=None, env=None):
    """Strictly read-only helper for supervision control.admit().

    Returns [] when board.sqlite3 does not exist; fails closed by raising
    BoardError if the board database exists and is corrupt/unreadable/unsafe.
    """
    try:
        with BoardStore(board_home=board_home, read_only=True, env=env) as store:
            return store.active_vetoes(project=project_root)
    except BoardError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError) as error:
        raise BoardError(f'unreadable or corrupt board store: {error}') from None
