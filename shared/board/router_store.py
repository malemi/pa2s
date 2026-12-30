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

ROUTER_SCHEMA_VERSION = 2
RECLAIMABLE_STATES = ('pending_relay', 'deferred_waiting', 'rate_limited', 'circuit_open')
# In these states nothing was handed to the session, so its own wait still returns the entry. Only the
# reclaimable ones are pushed again.
NOT_SUBMITTED_STATES = (*RECLAIMABLE_STATES, 'pull_only', 'failed', 'blocked_veto', 'blocked_max_hops',
                        'blocked_ping_pong', 'blocked_spend_limit')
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
    def __init__(self, board_home=None, read_only=False, env=None, *, lock_timeout=None):
        self.root = Path(board_home or default_board_home(env)).expanduser().absolute()
        self.path = self.root / 'router.sqlite3'
        if lock_timeout is None:
            lock_timeout = 1 if read_only else 10
        self.read_only = bool(read_only)
        self.conn = None
        self.version = ROUTER_SCHEMA_VERSION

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
                    f'file:{quote(str(self.path))}?{mode}', uri=True, timeout=lock_timeout, isolation_level=None
                )
                self.conn.row_factory = sqlite3.Row
                version = self.conn.execute('PRAGMA user_version').fetchone()[0]
                if version not in (1, ROUTER_SCHEMA_VERSION):
                    raise BoardError(
                        f'unsupported router schema version {version}; expected 1 or {ROUTER_SCHEMA_VERSION}'
                    )
                self.version = version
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
            self.conn = sqlite3.connect(self.path, timeout=lock_timeout, isolation_level=None)
            self.conn.row_factory = sqlite3.Row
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
            # Another process can delete a sidecar at any moment. One lstat call decides.
            self._private(Path(str(self.path) + suffix), missing_ok=True)

    @staticmethod
    def _private(path, directory=False, *, missing_ok=False):
        try:
            info = path.lstat()
        except OSError as error:
            if missing_ok and isinstance(error, FileNotFoundError):
                return
            raise BoardError(f'unreadable router path {path}: {error}') from None
        wanted = stat.S_ISDIR if directory else stat.S_ISREG
        if not wanted(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise BoardError(f'unsafe ownership, type or permissions: {path}')
        if missing_ok and not info.st_nlink:
            return  # another process deleted it during the lstat call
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
            'kind TEXT, '
            'lease_id TEXT, '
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
            'claim_pid INTEGER, '
            'claim_start_ticks TEXT, '
            'submission_id TEXT, '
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
        RouterStore._submission_schema(conn)

    @staticmethod
    def _submission_schema(conn):
        conn.execute(
            'CREATE TABLE submission_attempts ('
            'attempt_id TEXT PRIMARY KEY, '
            'project_root TEXT NOT NULL, target_runtime TEXT NOT NULL, '
            'target_session_id TEXT NOT NULL, submitted_at REAL NOT NULL)'
        )
        conn.execute(
            'CREATE INDEX submission_target_time ON submission_attempts'
            '(target_runtime, target_session_id, submitted_at)'
        )
        conn.execute(
            'CREATE INDEX submission_project_time ON submission_attempts(project_root, submitted_at)'
        )
        # A v1 process carrying an already-open connection must not start any
        # new native submission after the upgrade, even if it missed the
        # schema-version check performed by a fresh RouterStore.
        for operation in ('INSERT', 'UPDATE'):
            conn.execute(
                f'CREATE TRIGGER deliveries_claim_owner_{operation.lower()} '
                f'BEFORE {operation} ON deliveries '
                "WHEN NEW.state='claimed' AND "
                '(NEW.claim_pid IS NULL OR NEW.claim_start_ticks IS NULL) '
                "BEGIN SELECT RAISE(ABORT, 'delivery claim requires a process identity'); END"
            )

    def _schema(self):
        version = self.conn.execute('PRAGMA user_version').fetchone()[0]
        if version > ROUTER_SCHEMA_VERSION:
            raise BoardError(f'newer router schema {version}; supported {ROUTER_SCHEMA_VERSION}')
        if version == ROUTER_SCHEMA_VERSION:
            return
        if version == 1:
            self._migrate_v1()
            return
        tables = self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if tables:
            raise BoardError('unversioned populated router database refused')
        self._apply_schema_statements(self.conn)

    def _migrate_v1(self):
        # Long-lived v1 routers and waiters must stop before upgrading the
        # shared store since loaded code cannot honour the new arbitration.
        info_path = self.root / 'router.json'
        if info_path.exists() or info_path.is_symlink():
            self._private(info_path)
            try:
                info = json.loads(info_path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as error:
                raise BoardError(f'unreadable router.json: {error}') from None
            if not isinstance(info, dict):
                raise BoardError('invalid router.json; stop the old board router before upgrading')
            if is_same_process(info.get('pid'), info.get('start_id')):
                raise BoardError('stop the running board router before upgrading router schema')
        for row in self.conn.execute('SELECT * FROM wait_leases').fetchall():
            if self._lease_live(row):
                raise BoardError('stop running board wait commands before upgrading router schema')

        self.conn.execute('ALTER TABLE wait_leases ADD COLUMN kind TEXT')
        self.conn.execute('ALTER TABLE wait_leases ADD COLUMN lease_id TEXT')
        self.conn.execute('ALTER TABLE deliveries ADD COLUMN claim_pid INTEGER')
        self.conn.execute('ALTER TABLE deliveries ADD COLUMN claim_start_ticks TEXT')
        self.conn.execute('ALTER TABLE deliveries ADD COLUMN submission_id TEXT')
        # Old claims cannot prove whether native submission occurred. Keep
        # their receipts and never blindly retry them. Existing known event
        # identifiers remain available for reconciliation.
        self.conn.execute(
            "UPDATE deliveries SET state=CASE WHEN native_msg_id IS NULL THEN 'unresolved' ELSE 'uncertain' END, "
            "last_error='legacy claim has no proven submission outcome' WHERE state='claimed'"
        )
        self.conn.execute(
            "UPDATE deliveries SET state='unresolved', last_error='legacy uncertainty has no submission identifier' "
            "WHERE state='uncertain' AND native_msg_id IS NULL"
        )
        for row in self.conn.execute(
            "SELECT delivery_id, native_msg_id FROM deliveries WHERE state='uncertain'"
        ).fetchall():
            event_id = row['native_msg_id']
            if event_id.startswith('msg_'):
                try:
                    event_id = str(uuid.UUID(event_id[4:]))
                except ValueError:
                    pass
            self.conn.execute('UPDATE deliveries SET submission_id=? WHERE delivery_id=?',
                              (event_id, row['delivery_id']))
        self._submission_schema(self.conn)
        # v1 did not record individual attempt times. Seed a conservative
        # count from each known/latest receipt, coalescing shared native IDs.
        self.conn.execute(
            "INSERT INTO submission_attempts "
            "SELECT 'legacy:' || MIN(delivery_id), project_root, target_runtime, target_session_id, MAX(updated_at) "
            "FROM deliveries WHERE via IN ('inline','router') "
            "AND state IN ('delivered','uncertain','unresolved','failed','pending_relay','circuit_open') "
            "AND COALESCE(last_error,'') NOT IN ('deferred_to_wait_lease','queued_for_router') "
            "GROUP BY project_root, target_runtime, target_session_id, COALESCE(native_msg_id,delivery_id)"
        )
        self.conn.execute(f'PRAGMA user_version={ROUTER_SCHEMA_VERSION}')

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

    def first_seen(self, runtime, session_id):
        """When this session first used the board. One without a registration leaves a note, which names no project."""
        now = time.time()
        with self._transaction():
            self.conn.execute(
                'INSERT OR IGNORE INTO presence(runtime, session_id, project_root, endpoint_json, '
                "capabilities_json, registered_at, last_seen_at, state) VALUES(?,?,'','{}','{}',?,?,'unregistered')",
                (runtime, session_id, now, now),
            )
            return self.conn.execute(
                'SELECT registered_at FROM presence WHERE runtime=? AND session_id=?', (runtime, session_id),
            ).fetchone()[0]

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
        clauses, params = ["project_root<>''"], []  # Without a project it is a note of first_seen().
        if project_root is not None:
            clauses.append('project_root=?')
            params.append(project_root)
        if runtime is not None:
            clauses.append('runtime=?')
            params.append(runtime)
        rows = self.conn.execute(
            f"SELECT * FROM presence WHERE {' AND '.join(clauses)} ORDER BY last_seen_at DESC",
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

    def remove_presence(self, runtime, session_id, *, last_seen_at=None):
        query = 'DELETE FROM presence WHERE runtime=? AND session_id=?'
        params = (runtime, session_id)
        if last_seen_at is not None:
            query += ' AND last_seen_at=?'
            params += (last_seen_at,)
        with self._transaction():
            cur = self.conn.execute(query, params)
            return cur.rowcount

    # ---- Wait Leases ----

    def register_wait_lease(self, runtime, session_id, project_root, since_seq, ttl_seconds=3600.0,
                            pid=None, start_id=None, *, kind=None):
        if runtime not in RUNTIMES:
            raise BoardError(f'runtime must be one of {RUNTIMES}; got {runtime!r}')
        session_id = validate_session_id(session_id, 'session_id')
        waiter_pid = os.getpid() if pid is None else int(pid)
        waiter_start = proc_start_id(waiter_pid) if start_id is None else start_id
        if not waiter_start:
            raise BoardError('cannot establish board waiter process identity')
        lease_id = str(uuid.uuid4())
        expires_at = time.time() + float(ttl_seconds)
        with self._transaction():
            previous = self.conn.execute(
                'SELECT * FROM wait_leases WHERE runtime=? AND session_id=?',
                (runtime, session_id),
            ).fetchone()
            if previous is not None and self._lease_live(previous):
                raise BoardError(f'this session already has a board wait running (process {previous["waiter_pid"]}); '
                                 'use that one instead of starting another')
            self.conn.execute(
                'INSERT OR REPLACE INTO wait_leases('
                'runtime, session_id, waiter_pid, waiter_start_ticks, project_root, since_seq, expires_at, kind, lease_id'
                ') VALUES(?,?,?,?,?,?,?,?,?)',
                (runtime, session_id, waiter_pid, waiter_start, project_root, int(since_seq), expires_at,
                 kind, lease_id),
            )
        return {'runtime': runtime, 'session_id': session_id, 'pid': waiter_pid,
                'start_id': waiter_start, 'lease_id': lease_id}

    def advance_wait_lease(self, runtime, session_id, lease_id, since_seq, ttl_seconds=3600.0):
        with self._transaction():
            cur = self.conn.execute(
                'UPDATE wait_leases SET since_seq=MAX(since_seq,?), expires_at=? '
                'WHERE runtime=? AND session_id=? AND lease_id=? AND waiter_pid=?',
                (int(since_seq), time.time() + float(ttl_seconds), runtime, session_id, lease_id, os.getpid()),
            )
            if not cur.rowcount:
                raise BoardError('board wait lease is no longer owned')

    def release_wait_lease(self, runtime, session_id, pid=None, *, lease_id=None):
        waiter_pid = os.getpid() if pid is None else int(pid)
        with self._transaction():
            where = 'runtime=? AND session_id=? AND waiter_pid=?'
            params = [runtime, session_id, waiter_pid]
            if lease_id is not None:
                where += ' AND lease_id=?'
                params.append(lease_id)
            self.conn.execute(
                f'DELETE FROM wait_leases WHERE {where}', params,
            )

    @staticmethod
    def _lease_live(row):
        if row['expires_at'] <= time.time():
            return False
        if not isinstance(row['waiter_pid'], int) or row['waiter_pid'] <= 0:
            return False
        if row['waiter_start_ticks']:
            return is_same_process(row['waiter_pid'], row['waiter_start_ticks'])
        try:
            os.kill(row['waiter_pid'], 0)
        except OSError:
            return False
        return True

    def prune_stale_wait_leases(self):
        removed = 0
        with self._transaction():
            rows = self.conn.execute('SELECT runtime, session_id, waiter_pid, waiter_start_ticks, expires_at FROM wait_leases').fetchall()
            for row in rows:
                if not self._lease_live(row):
                    self.conn.execute(
                        'DELETE FROM wait_leases WHERE runtime=? AND session_id=?',
                        (row['runtime'], row['session_id']),
                    )
                    removed += 1
        return removed

    def _wait_lease(self, runtime, session_id):
        if self.conn is None:
            return None
        return self.conn.execute(
            'SELECT * FROM wait_leases WHERE runtime=? AND session_id=?',
            (runtime, session_id),
        ).fetchone()

    def _lease_matches(self, row, project_root, sequence=None, kind=None):
        if row is None or not self._lease_live(row):
            return False
        if project_root is not None and row['project_root'] not in (None, project_root):
            return False
        if sequence is not None:
            if self.version == 1 or not row['lease_id']:
                return False
            if int(sequence) <= row['since_seq'] or row['kind'] not in (None, kind):
                return False
        return True

    def has_live_wait_lease(self, runtime, session_id, project_root=None, *, sequence=None, kind=None):
        return self._lease_matches(self._wait_lease(runtime, session_id), project_root, sequence, kind)

    def matching_waiters(self, project_root, sequence, kind, *, runtime=None, session_id=None):
        if self.version == 1:
            return []
        return [
            (item['runtime'], item['session_id'])
            for item in self.matching_waiter_details(project_root, sequence, kind,
                                                    runtime=runtime, session_id=session_id)
        ]

    def matching_waiter_details(self, project_root, sequence, kind, *, runtime=None, session_id=None):
        """Project-scoped, redacted lease identities; sequence=None checks liveness only."""
        if self.conn is None or (self.version == 1 and sequence is not None):
            return []
        rows = self.conn.execute('SELECT * FROM wait_leases').fetchall()
        return [
            {'runtime': row['runtime'], 'session_id': row['session_id'],
             'project_root': row['project_root']} for row in rows
            if (runtime is None or row['runtime'] == runtime)
            and (session_id is None or row['session_id'] == session_id)
            and self._lease_matches(row, project_root, sequence, kind)
        ]

    def has_unexpired_wait(self, project_root):
        """True if a wait on this project has not expired, whether or not its process is visible from here."""
        return self.conn is not None and self.conn.execute(
            'SELECT 1 FROM wait_leases WHERE expires_at>? AND (? IS NULL OR project_root IS NULL OR project_root=?)',
            (time.time(), project_root, project_root),
        ).fetchone() is not None

    # ---- Deliveries ----

    def claim_delivery(self, entry_id, sequence, project_root, from_runtime, from_session_id,
                       target_runtime, target_session_id, *, via='inline', state='claimed',
                       coalesced_entries=None, single_target=True):
        """Claim an entry once (manual passive retrieval may claim separately for each actor)."""
        with self._transaction():
            rows = self._entry_receipts(entry_id)
            if rows and (single_target or any(
                (row['target_runtime'], row['target_session_id']) == (target_runtime, target_session_id)
                for row in rows
            )):
                return None
            return self._insert_delivery(entry_id, sequence, project_root, from_runtime, from_session_id,
                                         target_runtime, target_session_id, via=via, state=state,
                                         coalesced_entries=coalesced_entries)

    def _entry_receipts(self, entry_id):
        return self.conn.execute(
            'SELECT * FROM deliveries WHERE entry_id=?', (entry_id,)
        ).fetchall()

    def entry_deliveries(self, entry_id):
        return [self._delivery_row(row) for row in self._entry_receipts(entry_id)] if self.conn is not None else []

    @staticmethod
    def _claim_owner():
        pid = os.getpid()
        start = proc_start_id(pid)
        if not start:
            raise BoardError('cannot establish board delivery owner process identity')
        return pid, start

    def _insert_delivery(self, entry_id, sequence, project_root, from_runtime, from_session_id,
                         target_runtime, target_session_id, *, via, state,
                         coalesced_entries=None, last_error=None):
        delivery_id = str(uuid.uuid4())
        now = time.time()
        coalesced_json = json.dumps(list(coalesced_entries or [entry_id]))
        pid, start = self._claim_owner() if state == 'claimed' else (None, None)
        self.conn.execute(
            'INSERT INTO deliveries('
            'delivery_id, entry_id, sequence, project_root, from_runtime, from_session_id, '
            'target_runtime, target_session_id, state, via, attempts, native_msg_id, '
            'coalesced_entries_json, last_error, next_retry_at, created_at, updated_at, claim_pid, claim_start_ticks'
            ') VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (
                delivery_id, entry_id, int(sequence), project_root, from_runtime, from_session_id,
                target_runtime, target_session_id, state, via, 1, None,
                coalesced_json, last_error, None, now, now, pid, start,
            ),
        )
        return self._delivery_row(self.conn.execute(
            'SELECT * FROM deliveries WHERE delivery_id=?', (delivery_id,)
        ).fetchone())

    def claim_for_push(self, entry, target_runtime, target_session_id, *, via,
                       existing_delivery_id=None, queue_router=False):
        """Arbitrate native submission, matching wait lease, and sticky target under one writer lock."""
        with self._transaction():
            rows = self._entry_receipts(entry['id'])
            if len(rows) > 1:
                return None, None
            previous = rows[0] if rows else None
            if previous is not None:
                if (previous['target_runtime'], previous['target_session_id']) != (target_runtime, target_session_id):
                    return None, None
                if previous['state'] not in RECLAIMABLE_STATES:
                    return None, None
                if existing_delivery_id != previous['delivery_id']:
                    return None, None
                if previous['next_retry_at'] is not None and previous['next_retry_at'] > time.time():
                    return None, None
            elif existing_delivery_id is not None:
                return None, None

            wait = self._lease_matches(
                self._wait_lease(target_runtime, target_session_id),
                entry['project_root'], entry['sequence'], entry['kind'],
            )
            queue = 'wait' if wait else ('router' if queue_router else None)
            if queue:
                reason = 'deferred_to_wait_lease' if wait else 'queued_for_router'
                if previous is not None:
                    return self._delivery_row(previous), queue
                row = self._insert_delivery(
                    entry['id'], entry['sequence'], entry['project_root'], entry['runtime'], entry['session_id'],
                    target_runtime, target_session_id, via=via, state='pending_relay', last_error=reason,
                )
                return row, queue
            if previous is None:
                return self._insert_delivery(
                    entry['id'], entry['sequence'], entry['project_root'], entry['runtime'], entry['session_id'],
                    target_runtime, target_session_id, via=via, state='claimed',
                ), None
            pid, start = self._claim_owner()
            self.conn.execute(
                "UPDATE deliveries SET state='claimed', via=?, attempts=attempts+1, native_msg_id=NULL, "
                'submission_id=NULL, claim_pid=?, claim_start_ticks=?, updated_at=? WHERE delivery_id=?',
                (via, pid, start, time.time(), previous['delivery_id']),
            )
            return self._delivery_row(self.conn.execute(
                'SELECT * FROM deliveries WHERE delivery_id=?', (previous['delivery_id'],)
            ).fetchone()), None

    def claim_wait(self, entry, runtime, session_id, lease_id):
        """Claim an eligible receipt for a waiter before exposing its contents."""
        meta = entry.get('metadata') or {}
        if ((entry['runtime'], entry['session_id']) == (runtime, session_id)
                or not (meta.get('to_runtime') or meta.get('to_session'))
                or meta.get('to_runtime') not in (None, runtime)
                or meta.get('to_session') not in (None, session_id)):
            return False
        with self._transaction():
            lease = self._wait_lease(runtime, session_id)
            if not self._lease_matches(lease, entry['project_root'], entry['sequence'], entry['kind']):
                return False
            if lease['lease_id'] != lease_id or lease['waiter_pid'] != os.getpid():
                return False
            rows = self._entry_receipts(entry['id'])
            own = [row for row in rows
                   if (row['target_runtime'], row['target_session_id']) == (runtime, session_id)]
            automatic = meta.get('deliver') == 'auto'
            # A terminal wildcard receipt records an unresolved address,
            # never a chosen native destination. Preserve its identity when
            # an eligible waiter manually resolves and consumes the entry.
            unresolved = (
                rows[0] if len(rows) == 1
                and rows[0]['state'] in ('pull_only', 'unreachable', 'ambiguous_target')
                and '*' in (rows[0]['target_runtime'], rows[0]['target_session_id'])
                and rows[0]['target_runtime'] in ('*', runtime)
                and rows[0]['target_session_id'] in ('*', session_id)
                else None
            )
            if automatic:
                if len(rows) != len(own) and unresolved is None:
                    return False
                if (not rows or unresolved is not None) and not (meta.get('to_runtime') and meta.get('to_session')):
                    waiters = self.matching_waiters(
                        entry['project_root'], entry['sequence'], entry['kind'],
                        runtime=meta.get('to_runtime'), session_id=meta.get('to_session'),
                    )
                    waiters = [actor for actor in waiters if actor != (entry['runtime'], entry['session_id'])]
                    if len(waiters) != 1:
                        return False
            if unresolved is not None:
                own = [unresolved]
            if not own:
                return self._insert_delivery(
                    entry['id'], entry['sequence'], entry['project_root'], entry['runtime'], entry['session_id'],
                    runtime, session_id, via='wait', state='claimed',
                )
            if len(own) != 1 or (unresolved is None and own[0]['state'] not in NOT_SUBMITTED_STATES):
                return False
            pid, start = self._claim_owner()
            self.conn.execute(
                "UPDATE deliveries SET state='claimed', via='wait', updated_at=?, last_error=NULL, "
                'next_retry_at=NULL, claim_pid=?, claim_start_ticks=?, native_msg_id=NULL, '
                'submission_id=NULL, coalesced_entries_json=?, target_runtime=?, target_session_id=? WHERE delivery_id=?',
                (time.time(), pid, start, json.dumps([entry['id']]), runtime, session_id, own[0]['delivery_id']),
            )
            return self._delivery_row(self.conn.execute(
                'SELECT * FROM deliveries WHERE delivery_id=?', (own[0]['delivery_id'],)
            ).fetchone())

    def consume_wait(self, entry, runtime, session_id, lease_id):
        """Consume an eligible receipt directly for in-process callers."""
        with self.delivery_claim_scope() as claimed:
            row = self.claim_wait(entry, runtime, session_id, lease_id)
            if not row:
                return False
            claimed.append(row)
            self.finish_wait_claims([row['delivery_id']], 'delivered')
            return True

    def _wait_claim_update(self, delivery_ids, assignments, values):
        pid, start = self._claim_owner()
        placeholders = ','.join('?' for _ in delivery_ids)
        with self._transaction():
            cur = self.conn.execute(
                f"UPDATE deliveries SET {assignments} WHERE state='claimed' AND via='wait' "
                f'AND claim_pid=? AND claim_start_ticks=? AND delivery_id IN ({placeholders})',
                (*values, pid, start, *delivery_ids),
            )
            if cur.rowcount != len(delivery_ids):
                raise BoardError('wait output no longer owns every delivery claim')

    def reserve_wait_output(self, delivery_ids):
        """Persist the identity of a potentially visible output before writing it."""
        self._wait_claim_update(delivery_ids, 'submission_id=?, updated_at=?',
                                (str(uuid.uuid4()), time.time()))

    def finish_wait_claims(self, delivery_ids, state, *, error=None):
        """Finalize all receipts in an output together, retaining any ambiguous output identity."""
        self._wait_claim_update(
            delivery_ids,
            "state=?, updated_at=?, last_error=?, claim_pid=NULL, claim_start_ticks=NULL, "
            "submission_id=CASE WHEN ?='unresolved' THEN submission_id ELSE NULL END",
            (state, time.time(), error, state),
        )

    def update_delivery(self, delivery_id, *, state=None, via=None, native_msg_id=_UNSET,
                        last_error=_UNSET, next_retry_at=_UNSET, increment_attempts=False,
                        coalesced_entries=None, expected_states=None):
        now = time.time()
        sets = ['updated_at=?']
        params = [now]
        if state is not None:
            sets.append('state=?')
            params.append(state)
            if state != 'claimed':
                sets.extend(('claim_pid=NULL', 'claim_start_ticks=NULL'))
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

    def recent_push_counts(self, project_root, target_runtime, target_session_id, window_seconds=60.0):
        if self.conn is None:
            return 0, 0
        since = time.time() - float(window_seconds)
        # A previous attempt for the same delivery counts against the window.
        if self.version == 1:  # Existing v1 read-only stores remain inspectable.
            counts_sql = (
                'SELECT COUNT(DISTINCT COALESCE(native_msg_id,delivery_id)) FROM deliveries '
                "WHERE via IN ('inline','router') AND state IN ('delivered','uncertain','claimed') "
                'AND updated_at>=? AND '
            )
        else:
            counts_sql = 'SELECT COUNT(*) FROM submission_attempts WHERE submitted_at>=? AND '
        target_cnt = self.conn.execute(
            counts_sql + 'target_runtime=? AND target_session_id=?',
            (since, target_runtime, target_session_id),
        ).fetchone()[0]
        project_cnt = self.conn.execute(counts_sql + 'project_root=?', (since, project_root)).fetchone()[0]
        return int(target_cnt), int(project_cnt)

    def reserve_submission(self, delivery_ids, event_id, project_root, target_runtime, target_session_id,
                           *, target_limit, project_limit, window_seconds):
        """Atomically reserve one native attempt and persist its reconciliation UUID before send."""
        ids = tuple(dict.fromkeys(delivery_ids))
        if not ids:
            raise BoardError('submission requires at least one delivery claim')
        pid, start = self._claim_owner()
        placeholders = ','.join('?' for _ in ids)
        with self._transaction():
            rows = self.conn.execute(
                f'SELECT * FROM deliveries WHERE delivery_id IN ({placeholders})', ids
            ).fetchall()
            if len(rows) != len(ids) or any(
                row['state'] != 'claimed' or row['claim_pid'] != pid
                or row['claim_start_ticks'] != start or row['submission_id'] is not None
                or (row['project_root'], row['target_runtime'], row['target_session_id'])
                != (project_root, target_runtime, target_session_id)
                for row in rows
            ):
                raise BoardError('native submission does not own every delivery claim')
            target_count, project_count = self.recent_push_counts(
                project_root, target_runtime, target_session_id, window_seconds=window_seconds
            )
            if target_count >= target_limit or project_count >= project_limit:
                return False, target_count, project_count
            now = time.time()
            self.conn.execute(
                'INSERT INTO submission_attempts VALUES(?,?,?,?,?)',
                (event_id, project_root, target_runtime, target_session_id, now),
            )
            self.conn.execute(
                f'UPDATE deliveries SET submission_id=?, updated_at=?, coalesced_entries_json=? '
                f'WHERE delivery_id IN ({placeholders})',
                (event_id, now, json.dumps([row['entry_id'] for row in sorted(rows, key=lambda row: row['sequence'])]), *ids),
            )
            return True, target_count, project_count

    @staticmethod
    def _claim_owner_live(row):
        pid = row['claim_pid']
        expected = row['claim_start_ticks']
        if not pid or not expected:
            return False
        actual = proc_start_id(pid)
        if actual is not None:
            return actual == expected
        # A zombie has exited even though kill(pid, 0) continues to succeed
        # until its parent reaps it. Treat only a proven zombie as dead here.
        if sys.platform == 'linux':
            try:
                raw = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8', errors='replace')
                if raw[raw.rfind(')') + 1:].split()[0] in ('Z', 'X'):
                    return False
            except (OSError, IndexError):
                pass
        # A transient inability to identify a live process is not proof that
        # its claim is abandoned. Wait for death or a different start identity.
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass
        return True

    @contextlib.contextmanager
    def delivery_claim_scope(self):
        """Track this invocation's claims and release any unfinished claims when it raises."""
        claimed = []
        try:
            yield claimed
        except BaseException:
            self.recover_abandoned_claims(owned_delivery_ids=[row['delivery_id'] for row in claimed])
            raise

    def recover_abandoned_claims(self, *, owned_delivery_ids=None):
        """Make interrupted work explicit without stealing live ownership or resending unknown outcomes."""
        recovered = []
        query = "SELECT * FROM deliveries WHERE state='claimed'"
        params = ()
        if owned_delivery_ids is not None:
            if not owned_delivery_ids:
                return recovered
            placeholders = ','.join('?' for _ in owned_delivery_ids)
            query += f' AND delivery_id IN ({placeholders}) AND claim_pid=? AND claim_start_ticks=?'
            params = (*owned_delivery_ids, *self._claim_owner())
        with self._transaction():
            rows = self.conn.execute(query, params).fetchall()
            for row in rows:
                if owned_delivery_ids is None and self._claim_owner_live(row):
                    continue
                reason = 'delivery invocation interrupted' if owned_delivery_ids is not None else 'delivery owner exited'
                if row['submission_id'] and row['via'] == 'wait':
                    state = 'unresolved'
                    error = f'{reason} during wait output; output may have been visible'
                elif row['submission_id']:
                    state = 'uncertain'
                    error = f'{reason} after reserving submission; reconcile before retry'
                elif row['claim_pid'] and row['claim_start_ticks']:
                    state = 'pending_relay'
                    error = f'{reason} before submission reservation'
                else:
                    state = 'unresolved'
                    error = 'delivery claim lacks a proven owner or submission outcome'
                self.conn.execute(
                    'UPDATE deliveries SET state=?, last_error=?, next_retry_at=NULL, updated_at=?, '
                    'claim_pid=NULL, claim_start_ticks=NULL WHERE delivery_id=?',
                    (state, error, time.time(), row['delivery_id']),
                )
                recovered.append(self._delivery_row(self.conn.execute(
                    'SELECT * FROM deliveries WHERE delivery_id=?', (row['delivery_id'],)
                ).fetchone()))
        return recovered

    def list_due_retries(self, now=None, limit=100):
        if self.conn is None:
            return []
        ts = time.time() if now is None else float(now)
        rows = self.conn.execute(
            "SELECT d.* FROM deliveries AS d WHERE state IN ('pending_relay', 'deferred_waiting', 'rate_limited', 'circuit_open') "
            "AND (next_retry_at IS NULL OR next_retry_at <= ?) "
            "AND NOT EXISTS (SELECT 1 FROM deliveries AS other WHERE other.entry_id=d.entry_id "
            "AND other.delivery_id!=d.delivery_id) ORDER BY sequence ASC LIMIT ?",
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
