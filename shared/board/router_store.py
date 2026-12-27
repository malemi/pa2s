"""Owner-only mutable SQLite store for PA²S board presence, wait leases, deliveries and circuit breakers."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import time
from urllib.parse import quote
import uuid

from .store import BoardError, RUNTIMES, default_board_home, validate_session_id

ROUTER_SCHEMA_VERSION = 1
_UNSET = object()
_SECRET_ENDPOINT_KEYS = frozenset({'csrf_token', 'password', 'token', 'peer_token', 'auth', 'secret'})


def proc_start_id(pid):
    """Cross-OS process start identity ('linux:<ticks>' or 'ps:<lstart>'), or None when dead/zombie."""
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
    if res.returncode != 0:
        return None
    line = res.stdout.strip()
    if not line:
        return None
    parts = line.split(None, 1)
    if len(parts) < 2 or parts[0].startswith('Z'):
        return None
    return f'ps:{parts[1].strip()}'


def is_same_process(pid, expected_start_id):
    if not isinstance(pid, int) or pid <= 0 or not isinstance(expected_start_id, str) or not expected_start_id:
        return False
    return proc_start_id(pid) == expected_start_id


def redact_endpoint(endpoint):
    """Return safe public metadata for an endpoint dict, never exposing tokens or passwords."""
    if not isinstance(endpoint, dict) or not endpoint:
        return {'has_endpoint': False}
    has_secret = any(bool(endpoint.get(k)) for k in _SECRET_ENDPOINT_KEYS)
    has_addr = bool(endpoint.get('ls_address') or endpoint.get('url') or endpoint.get('socket_path'))
    out = {'has_endpoint': bool(has_addr or has_secret)}
    if endpoint.get('kind'):
        out['endpoint_kind'] = str(endpoint['kind'])
    return out


class RouterStore:
    def __init__(self, board_home=None, read_only=False, env=None):
        self.root = Path(board_home or default_board_home(env)).expanduser().absolute()
        self.path = self.root / 'router.sqlite3'
        self.read_only = bool(read_only)
        self.conn = None

        for part in [self.root, *self.root.parents]:
            if part.is_symlink():
                raise BoardError(f'symlink board path refused: {part}')

        if self.read_only:
            if self.path.is_symlink():
                raise BoardError(f'symlink router file refused: {self.path}')
            if not self.path.exists():
                return
            self._private(self.root, directory=True)
            self._check_sqlite_files()
            try:
                wal_present = Path(str(self.path) + '-wal').exists()
                mode = 'mode=ro' if wal_present else 'mode=ro&immutable=1'
                self.conn = sqlite3.connect(
                    f'file:{quote(str(self.path))}?{mode}', uri=True, timeout=1, isolation_level=None
                )
                self.conn.row_factory = sqlite3.Row
                self.conn.execute('PRAGMA busy_timeout=1000')
                version = self.conn.execute('PRAGMA user_version').fetchone()[0]
                if version != ROUTER_SCHEMA_VERSION:
                    raise BoardError(
                        f'unsupported router schema version {version}; expected {ROUTER_SCHEMA_VERSION}'
                    )
            except BoardError:
                self.close()
                raise
            except sqlite3.Error as error:
                self.close()
                raise BoardError(f'unreadable router store {self.path}: {error}') from None
            return

        self.root.parent.mkdir(parents=True, exist_ok=True)
        self.root.mkdir(mode=0o700, exist_ok=True)
        self._private(self.root, directory=True)
        lock_path = self.root / '.router-db.lock'
        if lock_path.is_symlink():
            raise BoardError(f'symlink router lock refused: {lock_path}')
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
                raise BoardError(f'symlink router file refused: {self.path}')
            if not self.path.exists():
                self._create_initial_db()
            self._private(self.path)
            self.conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute('PRAGMA busy_timeout=10000')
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
                    if suffix and not candidate.exists() and not candidate.is_symlink():
                        continue
                    raise

    @staticmethod
    def _private(path, directory=False):
        try:
            info = path.lstat()
        except OSError as error:
            raise BoardError(f'unreadable router path {path}: {error}') from None
        wanted = stat.S_ISDIR if directory else stat.S_ISREG
        if not wanted(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise BoardError(f'unsafe ownership, type or permissions: {path}')
        if not directory and info.st_nlink != 1:
            raise BoardError(f'hard-linked router file refused: {path}')

    def _create_initial_db(self):
        tmp_path = self.root / f'.router.init.{os.getpid()}.{uuid.uuid4().hex[:8]}'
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
            'CREATE TABLE router_cursor ('
            'id INTEGER PRIMARY KEY CHECK (id = 1), '
            'last_sequence INTEGER NOT NULL, '
            'updated_at REAL NOT NULL)',
            'CREATE TABLE presence ('
            'runtime TEXT NOT NULL, '
            'session_id TEXT NOT NULL, '
            'project_root TEXT NOT NULL, '
            'cwd TEXT, '
            'pid INTEGER, '
            'start_ticks TEXT, '
            'endpoint_json TEXT NOT NULL, '
            'capabilities_json TEXT NOT NULL, '
            'spend_baseline_json TEXT, '
            'registered_at REAL NOT NULL, '
            'last_seen_at REAL NOT NULL, '
            'state TEXT NOT NULL, '
            'PRIMARY KEY (runtime, session_id))',
            'CREATE INDEX presence_project ON presence(project_root, runtime)',
            'CREATE TABLE wait_leases ('
            'runtime TEXT NOT NULL, '
            'session_id TEXT NOT NULL, '
            'waiter_pid INTEGER NOT NULL, '
            'waiter_start_ticks TEXT, '
            'project_root TEXT, '
            'since_seq INTEGER NOT NULL, '
            'expires_at REAL NOT NULL, '
            'PRIMARY KEY (runtime, session_id))',
            'CREATE TABLE deliveries ('
            'delivery_id TEXT PRIMARY KEY, '
            'entry_id TEXT NOT NULL, '
            'sequence INTEGER NOT NULL, '
            'project_root TEXT NOT NULL, '
            'from_runtime TEXT NOT NULL, '
            'from_session_id TEXT NOT NULL, '
            'target_runtime TEXT NOT NULL, '
            'target_session_id TEXT NOT NULL, '
            'state TEXT NOT NULL, '
            'via TEXT NOT NULL, '
            'attempts INTEGER NOT NULL, '
            'native_msg_id TEXT, '
            'coalesced_entries_json TEXT NOT NULL, '
            'last_error TEXT, '
            'next_retry_at REAL, '
            'created_at REAL NOT NULL, '
            'updated_at REAL NOT NULL, '
            'UNIQUE(entry_id, target_runtime, target_session_id))',
            'CREATE INDEX deliveries_state_retry ON deliveries(state, next_retry_at)',
            'CREATE INDEX deliveries_target_time ON deliveries(target_runtime, target_session_id, created_at)',
            'CREATE INDEX deliveries_project_time ON deliveries(project_root, created_at)',
            'CREATE TABLE circuit_breakers ('
            'target_runtime TEXT NOT NULL, '
            'target_session_id TEXT NOT NULL, '
            'consecutive_failures INTEGER NOT NULL, '
            'open_until REAL, '
            'last_error TEXT, '
            'updated_at REAL NOT NULL, '
            'PRIMARY KEY (target_runtime, target_session_id))',
            f'PRAGMA user_version={ROUTER_SCHEMA_VERSION}',
        ]
        for stmt in statements:
            conn.execute(stmt)

    def _schema(self):
        version = self.conn.execute('PRAGMA user_version').fetchone()[0]
        if version > ROUTER_SCHEMA_VERSION:
            raise BoardError(f'newer router schema {version}; supported {ROUTER_SCHEMA_VERSION}')
        if version == ROUTER_SCHEMA_VERSION:
            return
        tables = self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if tables:
            raise BoardError('unversioned populated router database refused')
        self._apply_schema_statements(self.conn)

    @contextlib.contextmanager
    def _transaction(self):
        if self.read_only:
            raise BoardError('router store opened read-only')
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            yield self.conn
            self.conn.execute('COMMIT')
        except BaseException:
            self.conn.execute('ROLLBACK')
            raise

    # ---- Cursor ----

    def get_cursor(self):
        if self.conn is None:
            return 0
        row = self.conn.execute('SELECT last_sequence FROM router_cursor WHERE id=1').fetchone()
        return int(row['last_sequence']) if row is not None else 0

    def set_cursor(self, sequence):
        now = time.time()
        with self._transaction():
            self.conn.execute(
                'INSERT INTO router_cursor(id, last_sequence, updated_at) VALUES(1, ?, ?) '
                'ON CONFLICT(id) DO UPDATE SET last_sequence=MAX(router_cursor.last_sequence, excluded.last_sequence), '
                'updated_at=excluded.updated_at',
                (int(sequence), now),
            )

    # ---- Presence ----

    def upsert_presence(self, runtime, session_id, project_root, *, cwd=None, pid=None,
                        start_ticks=None, endpoint=None, capabilities=None,
                        spend_baseline=None, state='active'):
        if runtime not in RUNTIMES:
            raise BoardError(f'runtime must be one of {RUNTIMES}; got {runtime!r}')
        session_id = validate_session_id(session_id, 'session_id')
        now = time.time()
        with self._transaction():
            existing = self.conn.execute(
                'SELECT * FROM presence WHERE runtime=? AND session_id=?',
                (runtime, session_id),
            ).fetchone()
            merged_endpoint = json.loads(existing['endpoint_json']) if existing else {}
            if isinstance(endpoint, dict):
                merged_endpoint.update(endpoint)
            merged_caps = json.loads(existing['capabilities_json']) if existing else {}
            if isinstance(capabilities, dict):
                merged_caps.update(capabilities)
            baseline_json = (
                existing['spend_baseline_json']
                if existing and existing['spend_baseline_json'] is not None
                else (json.dumps(spend_baseline, sort_keys=True) if spend_baseline is not None else None)
            )
            registered_at = existing['registered_at'] if existing else now
            self.conn.execute(
                'INSERT OR REPLACE INTO presence('
                'runtime, session_id, project_root, cwd, pid, start_ticks, endpoint_json, '
                'capabilities_json, spend_baseline_json, registered_at, last_seen_at, state'
                ') VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    runtime, session_id, project_root, cwd, pid, start_ticks,
                    json.dumps(merged_endpoint, sort_keys=True),
                    json.dumps(merged_caps, sort_keys=True),
                    baseline_json, registered_at, now, state,
                ),
            )

    def get_presence_private(self, runtime, session_id):
        """Internal transport helper: includes endpoint_json for local delivery only."""
        if self.conn is None:
            return None
        row = self.conn.execute(
            'SELECT * FROM presence WHERE runtime=? AND session_id=?',
            (runtime, session_id),
        ).fetchone()
        if row is None:
            return None
        return {
            'runtime': row['runtime'],
            'session_id': row['session_id'],
            'project_root': row['project_root'],
            'cwd': row['cwd'],
            'pid': row['pid'],
            'start_ticks': row['start_ticks'],
            'endpoint': json.loads(row['endpoint_json'] or '{}'),
            'capabilities': json.loads(row['capabilities_json'] or '{}'),
            'spend_baseline': json.loads(row['spend_baseline_json']) if row['spend_baseline_json'] else None,
            'registered_at': row['registered_at'],
            'last_seen_at': row['last_seen_at'],
            'state': row['state'],
        }

    def list_presence(self, project_root=None, runtime=None):
        """Public redacted projection of registered sessions (never returns secrets)."""
        if self.conn is None:
            return []
        clauses, params = [], []
        if project_root is not None:
            clauses.append('project_root=?')
            params.append(project_root)
        if runtime is not None:
            clauses.append('runtime=?')
            params.append(runtime)
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        rows = self.conn.execute(
            f'SELECT * FROM presence {where} ORDER BY last_seen_at DESC',
            tuple(params),
        ).fetchall()
        out = []
        for row in rows:
            endpoint = json.loads(row['endpoint_json'] or '{}')
            item = {
                'runtime': row['runtime'],
                'session_id': row['session_id'],
                'project_root': row['project_root'],
                'cwd': row['cwd'],
                'pid': row['pid'],
                'capabilities': json.loads(row['capabilities_json'] or '{}'),
                'registered_at': row['registered_at'],
                'last_seen_at': row['last_seen_at'],
                'state': row['state'],
            }
            item.update(redact_endpoint(endpoint))
            out.append(item)
        return out

    def remove_presence(self, runtime, session_id):
        with self._transaction():
            cur = self.conn.execute(
                'DELETE FROM presence WHERE runtime=? AND session_id=?',
                (runtime, session_id),
            )
            return cur.rowcount

    # ---- Wait Leases ----

    def register_wait_lease(self, runtime, session_id, project_root, since_seq, ttl_seconds=3600.0,
                            pid=None, start_id=None):
        if runtime not in RUNTIMES:
            raise BoardError(f'runtime must be one of {RUNTIMES}; got {runtime!r}')
        session_id = validate_session_id(session_id, 'session_id')
        waiter_pid = os.getpid() if pid is None else int(pid)
        waiter_start = proc_start_id(waiter_pid) if start_id is None else start_id
        expires_at = time.time() + float(ttl_seconds)
        with self._transaction():
            self.conn.execute(
                'INSERT OR REPLACE INTO wait_leases('
                'runtime, session_id, waiter_pid, waiter_start_ticks, project_root, since_seq, expires_at'
                ') VALUES(?,?,?,?,?,?,?)',
                (runtime, session_id, waiter_pid, waiter_start, project_root, int(since_seq), expires_at),
            )
        return {'runtime': runtime, 'session_id': session_id, 'pid': waiter_pid, 'start_id': waiter_start}

    def release_wait_lease(self, runtime, session_id, pid=None):
        waiter_pid = os.getpid() if pid is None else int(pid)
        with self._transaction():
            self.conn.execute(
                'DELETE FROM wait_leases WHERE runtime=? AND session_id=? AND waiter_pid=?',
                (runtime, session_id, waiter_pid),
            )

    def prune_stale_wait_leases(self):
        now = time.time()
        removed = 0
        with self._transaction():
            rows = self.conn.execute('SELECT runtime, session_id, waiter_pid, waiter_start_ticks, expires_at FROM wait_leases').fetchall()
            for row in rows:
                dead = row['expires_at'] < now
                if not dead:
                    if row['waiter_start_ticks']:
                        dead = not is_same_process(row['waiter_pid'], row['waiter_start_ticks'])
                    else:
                        try:
                            os.kill(row['waiter_pid'], 0)
                        except OSError:
                            dead = True
                if dead:
                    self.conn.execute(
                        'DELETE FROM wait_leases WHERE runtime=? AND session_id=?',
                        (row['runtime'], row['session_id']),
                    )
                    removed += 1
        return removed

    def has_live_wait_lease(self, runtime, session_id, project_root=None):
        if self.conn is None:
            return False
        now = time.time()
        rows = self.conn.execute(
            'SELECT * FROM wait_leases WHERE runtime=? AND session_id=?',
            (runtime, session_id),
        ).fetchall()
        for row in rows:
            if row['expires_at'] < now:
                continue
            if project_root is not None and row['project_root'] is not None and row['project_root'] != project_root:
                continue
            if row['waiter_start_ticks']:
                if is_same_process(row['waiter_pid'], row['waiter_start_ticks']):
                    return True
            else:
                try:
                    os.kill(row['waiter_pid'], 0)
                    return True
                except OSError:
                    continue
        return False

    # ---- Deliveries ----

    def claim_delivery(self, entry_id, sequence, project_root, from_runtime, from_session_id,
                       target_runtime, target_session_id, *, via='inline', state='claimed',
                       coalesced_entries=None):
        """Atomically claim (entry_id, target_runtime, target_session_id); returns delivery dict or None if already claimed."""
        delivery_id = str(uuid.uuid4())
        now = time.time()
        coalesced_json = json.dumps(list(coalesced_entries or [entry_id]))
        with self._transaction():
            try:
                self.conn.execute(
                    'INSERT INTO deliveries('
                    'delivery_id, entry_id, sequence, project_root, from_runtime, from_session_id, '
                    'target_runtime, target_session_id, state, via, attempts, native_msg_id, '
                    'coalesced_entries_json, last_error, next_retry_at, created_at, updated_at'
                    ') VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        delivery_id, entry_id, int(sequence), project_root, from_runtime, from_session_id,
                        target_runtime, target_session_id, state, via, 1, None,
                        coalesced_json, None, None, now, now,
                    ),
                )
            except sqlite3.IntegrityError:
                return None
            row = self.conn.execute('SELECT * FROM deliveries WHERE delivery_id=?', (delivery_id,)).fetchone()
            return self._delivery_row(row)

    def update_delivery(self, delivery_id, *, state=None, via=None, native_msg_id=_UNSET,
                        last_error=_UNSET, next_retry_at=_UNSET, increment_attempts=False,
                        coalesced_entries=None, expected_states=None):
        now = time.time()
        sets = ['updated_at=?']
        params = [now]
        if state is not None:
            sets.append('state=?')
            params.append(state)
        if via is not None:
            sets.append('via=?')
            params.append(via)
        if native_msg_id is not _UNSET:
            sets.append('native_msg_id=?')
            params.append(native_msg_id)
        if last_error is not _UNSET:
            sets.append('last_error=?')
            params.append(last_error)
        if next_retry_at is not _UNSET:
            sets.append('next_retry_at=?')
            params.append(next_retry_at)
        elif state in ('delivered', 'uncertain', 'unresolved', 'pull_only',
                       'blocked_veto', 'blocked_max_hops', 'blocked_ping_pong',
                       'blocked_spend_limit'):
            sets.append('next_retry_at=?')
            params.append(None)
        if coalesced_entries is not None:
            sets.append('coalesced_entries_json=?')
            params.append(json.dumps(list(coalesced_entries)))
        if increment_attempts:
            sets.append('attempts=attempts+1')
        where = 'delivery_id=?'
        params.append(delivery_id)
        if expected_states:
            exp = list(expected_states)
            ph = ','.join('?' for _ in exp)
            where += f' AND state IN ({ph})'
            params.extend(exp)
        with self._transaction():
            cur = self.conn.execute(f"UPDATE deliveries SET {', '.join(sets)} WHERE {where}", tuple(params))
            if expected_states and cur.rowcount == 0:
                return None
            row = self.conn.execute('SELECT * FROM deliveries WHERE delivery_id=?', (delivery_id,)).fetchone()
            return self._delivery_row(row) if row else None

    def get_delivery_for(self, entry_id, target_runtime, target_session_id):
        if self.conn is None:
            return None
        row = self.conn.execute(
            'SELECT * FROM deliveries WHERE entry_id=? AND target_runtime=? AND target_session_id=?',
            (entry_id, target_runtime, target_session_id),
        ).fetchone()
        return self._delivery_row(row) if row else None

    def list_deliveries(self, project_root=None, entry_id=None, states=None, limit=50):
        if self.conn is None:
            return []
        clauses, params = [], []
        if project_root is not None:
            clauses.append('project_root=?')
            params.append(project_root)
        if entry_id is not None:
            clauses.append('entry_id=?')
            params.append(entry_id)
        if states:
            placeholders = ','.join('?' for _ in states)
            clauses.append(f'state IN ({placeholders})')
            params.extend(states)
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        rows = self.conn.execute(
            f'SELECT * FROM deliveries {where} ORDER BY created_at DESC LIMIT ?',
            (*params, int(limit)),
        ).fetchall()
        return [self._delivery_row(r) for r in rows]

    def recent_push_counts(self, project_root, target_runtime, target_session_id, window_seconds=60.0,
                           exclude_delivery_id=None, exclude_delivery_ids=None):
        if self.conn is None:
            return 0, 0
        since = time.time() - float(window_seconds)
        push_states = ('delivered', 'uncertain', 'queued', 'claimed')
        ph = ','.join('?' for _ in push_states)
        excluded = []
        if exclude_delivery_id is not None:
            excluded.append(exclude_delivery_id)
        if exclude_delivery_ids:
            for item in exclude_delivery_ids:
                if item is not None and item not in excluded:
                    excluded.append(item)
        if excluded:
            excl_ph = ','.join('?' for _ in excluded)
            excl_sql = f' AND delivery_id NOT IN ({excl_ph})'
            excl_args = tuple(excluded)
        else:
            excl_sql = ''
            excl_args = ()
        target_cnt = self.conn.execute(
            f"SELECT COUNT(DISTINCT COALESCE(native_msg_id, delivery_id)) FROM deliveries "
            f"WHERE target_runtime=? AND target_session_id=? "
            f"AND via IN ('inline','router') AND state IN ({ph}) AND created_at>=?{excl_sql}",
            (target_runtime, target_session_id, *push_states, since, *excl_args),
        ).fetchone()[0]
        project_cnt = self.conn.execute(
            f"SELECT COUNT(DISTINCT COALESCE(native_msg_id, delivery_id)) FROM deliveries "
            f"WHERE project_root=? "
            f"AND via IN ('inline','router') AND state IN ({ph}) AND created_at>=?{excl_sql}",
            (project_root, *push_states, since, *excl_args),
        ).fetchone()[0]
        return int(target_cnt), int(project_cnt)

    def list_due_retries(self, now=None, limit=100):
        if self.conn is None:
            return []
        ts = time.time() if now is None else float(now)
        rows = self.conn.execute(
            "SELECT * FROM deliveries WHERE state IN ('pending_relay', 'rate_limited', 'circuit_open') "
            "AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY sequence ASC LIMIT ?",
            (ts, int(limit)),
        ).fetchall()
        return [self._delivery_row(r) for r in rows]

    @staticmethod
    def _delivery_row(row):
        item = dict(row)
        item['coalesced_entries'] = json.loads(item.pop('coalesced_entries_json') or '[]')
        return item

    # ---- Circuit Breakers ----

    def breaker_status(self, target_runtime, target_session_id):
        if self.conn is None:
            return {'open': False, 'consecutive_failures': 0, 'open_until': None, 'last_error': None}
        row = self.conn.execute(
            'SELECT * FROM circuit_breakers WHERE target_runtime=? AND target_session_id=?',
            (target_runtime, target_session_id),
        ).fetchone()
        if row is None:
            return {'open': False, 'consecutive_failures': 0, 'open_until': None, 'last_error': None}
        now = time.time()
        open_until = row['open_until']
        return {
            'open': bool(open_until is not None and open_until > now),
            'consecutive_failures': int(row['consecutive_failures']),
            'open_until': open_until,
            'last_error': row['last_error'],
        }

    def breaker_record_failure(self, target_runtime, target_session_id, error_text, threshold=3):
        now = time.time()
        with self._transaction():
            row = self.conn.execute(
                'SELECT consecutive_failures FROM circuit_breakers WHERE target_runtime=? AND target_session_id=?',
                (target_runtime, target_session_id),
            ).fetchone()
            fails = (int(row['consecutive_failures']) if row else 0) + 1
            open_until = None
            if fails >= threshold:
                backoff_steps = (5.0, 15.0, 60.0)
                idx = min(fails - threshold, len(backoff_steps) - 1)
                open_until = now + backoff_steps[idx]
            self.conn.execute(
                'INSERT OR REPLACE INTO circuit_breakers('
                'target_runtime, target_session_id, consecutive_failures, open_until, last_error, updated_at'
                ') VALUES(?,?,?,?,?,?)',
                (target_runtime, target_session_id, fails, open_until, str(error_text)[:500], now),
            )
            return {'consecutive_failures': fails, 'open_until': open_until}

    def breaker_reset(self, target_runtime, target_session_id):
        with self._transaction():
            self.conn.execute(
                'DELETE FROM circuit_breakers WHERE target_runtime=? AND target_session_id=?',
                (target_runtime, target_session_id),
            )
