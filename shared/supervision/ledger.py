import contextlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
import urllib.parse
import uuid


KINDS = ('wake', 'intervention', 'question', 'notice', 'review', 'interrupt', 'goal', 'backfill', 'board')


class LedgerError(ValueError):
    pass


class RollbackFailed(RuntimeError):
    """A transaction's own error-path ROLLBACK failed. Distinct from every domain exception (StoreError,
    LedgerError and their subclasses) on purpose: a caller that reads a caught exception's type to decide
    what went wrong (for example, Store.transaction() reads a LedgerError as an ownership conflict) must
    never mistake this recovery failure for one of those, and fall through to handling meant for a clean
    rollback that never happened."""


def close_if_in_transaction(conn):
    """The outer guard around a transaction's own cleanup: close conn when it is still inside a
    transaction after that cleanup ran or was interrupted before completing it, dropping whatever lock
    it still held.

    Contract: one asynchronous exception delivered at any line of the transaction code leaves no
    transaction open -- the inner cleanup rolls back (or closes conn when the rollback itself fails),
    then this guard closes conn if it is still inside a transaction afterward. Two cases are bounded, not
    excluded, because Python has no construct atomic against an asynchronous exception:
    (a) one delivered inside the context-manager machinery itself, after the `with` body ends and before
    the transaction's own generator is resumed (for example inside contextlib's own __exit__), leaves the
    generator suspended and the transaction open until the interrupted call's exception is released; once
    released, the interpreter closes the suspended generator and its own cleanup then rolls back.
    (b) a second asynchronous exception delivered inside this guard itself, between the check below and
    close(), leaves the transaction open until the process exits.

    conn already closed by the inner cleanup's own fallback raises checking .in_transaction, which this
    reads as nothing left to do, not as a fault of its own."""
    try:
        still_open = conn.in_transaction
    except sqlite3.ProgrammingError:
        return
    if still_open:
        conn.close()


def _note(error, text):
    """Attach text to error. An exception can hold notes since Python 3.11; before that, print it."""
    if hasattr(error, 'add_note'):
        error.add_note(text)
    else:
        print(f'supervision ledger: {text}', file=sys.stderr)


def rollback_or_close(conn, error):
    """Roll back conn's open transaction after error. Call only when conn.in_transaction is true -- a
    transaction that is already gone must not be rolled back again.

    When error is an ordinary Exception: if the rollback itself fails, neither failure is hidden and no
    lock is left held: close conn instead -- a closed SQLite connection drops its transaction and any
    lock it holds, which matters for the shared ledger's write lock in a long-lived process -- then raise
    RollbackFailed, chained from error, naming both the original error and the rollback failure. If
    closing also fails, that failure is folded into the same message too. conn is unusable afterwards
    (closed, or left as sqlite leaves a connection whose own close() raised) and says so on its next use.

    When error is asynchronous (a BaseException that is not an Exception -- KeyboardInterrupt, SystemExit,
    GeneratorExit), cleanup still runs the same way -- roll back, close conn too when the rollback fails --
    but nothing replaces error: it is the one that propagates, with each failure met along the way named
    on it as a note rather than folded into a different raised object.

    Returns normally, doing nothing further, when the rollback succeeds."""
    try:
        conn.execute('ROLLBACK')
    except BaseException as rollback_error:
        # BaseException, not Exception: an interrupt (KeyboardInterrupt, SystemExit) landing inside the
        # ROLLBACK itself is not caught by "except Exception" and would otherwise propagate straight past
        # the close() below, leaving this connection's lock held. Closing always runs first regardless of
        # what kind of failure the rollback hit.
        try:
            conn.close()
        except Exception as close_error:
            if not isinstance(error, Exception):
                # error is asynchronous: nothing replaces it, whatever else failed on the way out.
                _note(error, f'rollback also failed: {rollback_error}')
                _note(error, f'closing the connection failed too: {close_error}')
                raise error
            message = f'{error}; rollback also failed: {rollback_error}; closing the connection failed too: {close_error}'
            raise RollbackFailed(message) from error
        if not isinstance(error, Exception):
            # Same rule, rollback-only failure: error still propagates as itself, not as RollbackFailed.
            _note(error, f'rollback also failed: {rollback_error}')
            raise error
        if isinstance(rollback_error, Exception):
            raise RollbackFailed(f'{error}; rollback also failed: {rollback_error}') from error
        raise


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise LedgerError(f'{name} must be a nonempty string')
    return value


def _session_id(value, name='session_id'):
    """value if it is already an exact canonical (lowercase, hyphenated) session id, else refused. Every
    place a session id becomes a claim key or is compared against one -- staging, the batch's
    de-duplication and two-owner check, the lookup, upsert, re-validation and cleanup inside
    commit_claim_sets, a persisted key read back from the claims table, and holder() -- goes through this.
    No alias resolution: a value that is not already exactly this form names a malformed owner, not a key
    to fix up here, and is refused rather than silently treated as its own distinct claim."""
    text = _text(value, name)
    try:
        canonical = str(uuid.UUID(text))
    except (ValueError, AttributeError, TypeError):
        raise LedgerError(f'{name} {text!r} is not a canonical session id') from None
    if canonical != text:
        raise LedgerError(f'{name} {text!r} is not a canonical session id')
    return text


def default_path():
    env = os.environ.get('PA2S_SUPERVISION_LEDGER') or os.environ.get('MRCALL_SUPERVISION_LEDGER')
    if env:
        return Path(env).absolute()
    base = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state'))
    # Its own private directory: the account's state directory is shared with other kit state and need not be private.
    return (base / 'pa2s/ledger/ledger.sqlite3').absolute()


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_absolute():
            raise LedgerError('ledger path must be absolute; pass an absolute path')
        # Lexically normalized before any symlink check, not the literal spelling given: an un-normalized
        # "/no-such-component/../bin/probe" walks parents that never include /bin itself, so a real,
        # possibly symlinked /bin stays invisible to the loop below. normpath collapses the ".." purely
        # as text, with no filesystem access of its own; resolving afterwards is then safe, since every
        # component just walked is confirmed not a symlink.
        self.path = Path(os.path.normpath(str(self.path)))
        parent = self.path.parent
        for part in [parent, *parent.parents]:
            if part.is_symlink():
                raise LedgerError(f'symlink ledger path refused: {part}')
        # Resolve the already-checked parent only, then re-attach the file name: resolving the leaf
        # itself, as .resolve() on the full path would, follows a symlink there unchecked, opening its
        # destination instead of refusing it -- the file name must still reach the symlink checks and
        # O_NOFOLLOW open below exactly as given.
        parent = parent.resolve()
        self.path = parent / self.path.name
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._private(parent, directory=True)
        for suffix in ('', '-wal', '-shm', '-journal'):
            # SQLite can remove a journal or WAL sidecar while another sender is
            # opening the ledger. Validate an existing leaf in one lstat call.
            self._private(Path(str(self.path) + suffix), missing_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self._private(self.path)
        self.conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA busy_timeout=10000')
        try:
            with self._transaction():
                self._schema()
        except BaseException:
            self.conn.close()
            raise

    @staticmethod
    def _private(path, directory=False, *, missing_ok=False):
        try:
            info = path.lstat()
        except FileNotFoundError:
            if missing_ok:
                return
            raise
        wanted = stat.S_ISDIR if directory else stat.S_ISREG
        if not wanted(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise LedgerError(f'unsafe ownership, type or permissions: {path}')
        if missing_ok and not info.st_nlink:
            return  # another process deleted it during the lstat call
        if not directory and info.st_nlink != 1:
            raise LedgerError(f'hard-linked ledger file refused: {path}')

    def _schema(self):
        self.conn.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.conn.execute('CREATE TABLE IF NOT EXISTS messages (client_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, '
                           'kind TEXT NOT NULL, state_root TEXT NOT NULL, task_id TEXT, at REAL NOT NULL)')
        self.conn.execute('CREATE TABLE IF NOT EXISTS claims (session_id TEXT PRIMARY KEY, state_root TEXT NOT NULL, '
                           'task_id TEXT NOT NULL, at REAL NOT NULL)')
        self.conn.execute('INSERT OR IGNORE INTO meta(key,value) VALUES(?,?)', ('epoch', json.dumps(time.time(), allow_nan=False)))

    @contextlib.contextmanager
    def _transaction(self):
        """Refused immediately, before any rollback handling runs, when this connection is already inside
        a transaction: a caller's own already-open transaction must never be touched by a nested attempt's
        error handling."""
        if self.conn.in_transaction:
            raise LedgerError('a transaction is already open on this connection; nested transactions are refused')
        try:
            try:
                self.conn.execute('BEGIN IMMEDIATE')
                yield self.conn
                self.conn.execute('COMMIT')
            finally:
                # One continuous try/finally over the whole lifetime: an exception striking any other line
                # here is rolled back below or caught by the outer guard -- close_if_in_transaction() states
                # the two cases this cannot cover.
                if self.conn.in_transaction:
                    error = sys.exc_info()[1] or LedgerError('transaction left open without a propagating exception')
                    rollback_or_close(self.conn, error)
        finally:
            # Outer guard: an asynchronous exception landing inside the inner finally above, before its
            # own ROLLBACK runs, can leave this still open even after that finally returns.
            close_if_in_transaction(self.conn)

    def epoch(self):
        row = self.conn.execute("SELECT value FROM meta WHERE key='epoch'").fetchone()
        return json.loads(row['value'])

    def record(self, client_id, session_id, kind, state_root, task_id=None, at=None):
        client_id = _text(client_id, 'client_id')
        session_id = _text(session_id, 'session_id')
        if kind not in KINDS:
            raise LedgerError(f'kind must be one of {KINDS}; got {kind!r}')
        state_root = _text(state_root, 'state_root')
        if task_id is not None:
            _text(task_id, 'task_id')
        at = time.time() if at is None else float(at)
        with self._transaction():
            row = self.conn.execute('SELECT session_id FROM messages WHERE client_id=?', (client_id,)).fetchone()
            if row is not None:
                if row['session_id'] != session_id:
                    raise LedgerError(f'client id {client_id} is already recorded for session {row["session_id"]}; use a distinct client id')
                return
            self.conn.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)', (client_id, session_id, kind, state_root, task_id, at))

    def _check_all_claim_keys(self):
        """Every persisted claim key, not only the rows a caller's own SQL filter happens to match: a
        malformed key under a target no one here is even asking about could otherwise escape every lookup
        keyed by its canonical form entirely, letting two live owners of what is really the same target
        coexist undetected. Raises, naming the key, at the first malformed one found."""
        for row in self.conn.execute('SELECT session_id FROM claims'):
            _session_id(row['session_id'], 'persisted claim key')

    def known(self, client_ids):
        ids = list(client_ids)
        if not ids:
            return set()
        placeholders = ','.join('?' * len(ids))
        rows = self.conn.execute(f'SELECT client_id FROM messages WHERE client_id IN ({placeholders})', ids).fetchall()
        return {row['client_id'] for row in rows}

    def commit_claim_sets(self, claim_sets, state_root, alive, commit_state):
        """Commit one final claim set per task across a whole `Store.transaction()` batch, coordinated with that
        transaction's own state.sqlite3 commit. `claim_sets` maps task_id to its final wanted session id list (an
        empty list releases that task). `alive(state_root, task_id, session_id)` reads a claim's recorded owner's
        own committed state and returns `(status, detail)`: status is 'held', 'free' or 'unknown', and detail
        names the specific cause when status is 'unknown' (None otherwise), carried into any refusal raised
        here so the error names the owner and why it could not be verified. `commit_state()` commits the caller's
        state.sqlite3 transaction; it runs exactly once, while this method's second ledger transaction holds its
        write lock, only after every required claim has been re-confirmed, and never runs again on retry.

        Phase 1 is one committed ledger transaction over the whole batch: it keeps without an ownership check every
        claim already recorded for this exact state root and task, refuses every target recorded for a different
        owner that is held or unknown, and upserts every claim the final sets need, deleting nothing. Phase 2 opens
        a fresh write lock, re-validates that every required claim still names this exact state root and task,
        calls `commit_state()` while that lock is held, and only then deletes each task's own claims its final set
        no longer needs and commits. An error before `commit_state()` succeeds leaves nothing committed here; an
        error after it leaves the ledger's own cleanup and final commit unfinished, which the caller must treat as
        a committed state change with incomplete ledger bookkeeping, not as a failed one.
        """
        state_root = _text(state_root, 'state_root')
        sets = {}
        for task_id, session_ids in claim_sets.items():
            task_id = _text(task_id, 'task_id')
            # Canonicalize before dedup: two spellings of the same UUID must collapse to the one key the
            # rest of this method, and every claims-table row, ever uses.
            sets[task_id] = list(dict.fromkeys(_session_id(sid) for sid in session_ids))
        owner_of = {}
        for task_id, ids in sets.items():
            for sid in ids:
                if sid in owner_of and owner_of[sid] != task_id:
                    raise LedgerError(f'two tasks in one transaction both end with target {sid}: {owner_of[sid]} and {task_id}')
                owner_of[sid] = task_id
        with self._transaction():
            self._check_all_claim_keys()
            existing = {}
            if owner_of:
                placeholders = ','.join('?' * len(owner_of))
                for r in self.conn.execute(f'SELECT session_id, state_root, task_id FROM claims WHERE session_id IN ({placeholders})', tuple(owner_of)):
                    # Already proven canonical by _check_all_claim_keys() above, inside this same lock.
                    existing[r['session_id']] = (r['state_root'], r['task_id'])
            for sid, task_id in owner_of.items():
                owner = existing.get(sid)
                if owner is not None and (owner[0] != state_root or owner[1] != task_id):
                    status, detail = alive(owner[0], owner[1], sid)
                    if status != 'free':
                        why = f'; {detail}' if detail else ''
                        raise LedgerError(
                            f'session {sid} is held by task {owner[1]} of state root {owner[0]} ({status}){why}; release it first'
                        )
            now = time.time()
            for sid, task_id in owner_of.items():
                self.conn.execute(
                    'INSERT INTO claims(session_id, state_root, task_id, at) VALUES(?,?,?,?) '
                    'ON CONFLICT(session_id) DO UPDATE SET state_root=excluded.state_root, task_id=excluded.task_id, at=excluded.at',
                    (sid, state_root, task_id, now),
                )
        try:
            try:
                self.conn.execute('BEGIN IMMEDIATE')
                # Re-checked here too: phase 1 released its own write lock on commit, leaving a window before
                # this one before another writer, however unlikely, could have left a malformed key behind.
                self._check_all_claim_keys()
                # Called rather than inlined here: each is a loop with its own nested condition, and keeping
                # this try's own body to a sequence of plain calls leaves no inline loop/comprehension for an
                # asynchronous exception to land inside, directly in this frame, between this try's own start
                # and its finally below.
                self._confirm_claims_still_held(state_root, owner_of)
                commit_state()
                self._delete_stale_claims(state_root, sets)
                self.conn.execute('COMMIT')
            finally:
                if self.conn.in_transaction:
                    error = sys.exc_info()[1] or LedgerError('transaction left open without a propagating exception')
                    rollback_or_close(self.conn, error)
        finally:
            # Outer guard, same as _transaction()'s own: catches an asynchronous exception striking the
            # inner finally above before its own ROLLBACK runs.
            close_if_in_transaction(self.conn)

    def _confirm_claims_still_held(self, state_root, owner_of):
        for sid, task_id in owner_of.items():
            row = self.conn.execute('SELECT state_root, task_id FROM claims WHERE session_id=?', (sid,)).fetchone()
            if row is None or row['state_root'] != state_root or row['task_id'] != task_id:
                raise LedgerError(f'claim on session {sid} for task {task_id} of state root {state_root} was lost before it could be confirmed')

    def _delete_stale_claims(self, state_root, sets):
        for task_id, ids in sets.items():
            wanted = set(ids)
            rows = self.conn.execute('SELECT session_id FROM claims WHERE state_root=? AND task_id=?', (state_root, task_id)).fetchall()
            stale = [r['session_id'] for r in rows if r['session_id'] not in wanted]
            if stale:
                placeholders = ','.join('?' * len(stale))
                self.conn.execute(
                    f'DELETE FROM claims WHERE state_root=? AND task_id=? AND session_id IN ({placeholders})',
                    (state_root, task_id, *stale),
                )

    def holder(self, session_id):
        session_id = _session_id(session_id)
        self._check_all_claim_keys()
        row = self.conn.execute('SELECT session_id, state_root, task_id, at FROM claims WHERE session_id=?', (session_id,)).fetchone()
        return dict(row) if row is not None else None

    def _read_state_root(self, db_path):
        rows = []
        uri = 'file:' + urllib.parse.quote(str(db_path), safe='/') + '?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            for client_id, created_at, session_id in conn.execute(
                    'SELECT o.client_message_id, o.created_at, b.session_id FROM outbox o '
                    'JOIN executions e ON o.execution_id = e.id JOIN bindings b ON e.supervisor_id = b.id'):
                rows.append((client_id, session_id, created_at))
            for entity_id, at, details in conn.execute(
                    "SELECT entity_id, at, details FROM audit WHERE action='intervention-intent'"):
                session_id = json.loads(details)['session_id']
                rows.append((entity_id, session_id, at))
        finally:
            conn.close()
        return rows

    def _read_goals(self, db_path):
        rows = []
        uri = 'file:' + urllib.parse.quote(str(db_path), safe='/') + '?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            for client_id, document in conn.execute('SELECT id, document FROM outbox'):
                session_id = json.loads(document)['session_id']
                rows.append((client_id, session_id, None))
        finally:
            conn.close()
        return rows

    def _apply_backfill(self, rows, state_root, result):
        if not rows:
            return
        known = self.known([row[0] for row in rows])
        for client_id, session_id, at in rows:
            if client_id in known:
                result['present'] += 1
            else:
                result['inserted'] += 1
            self.record(client_id, session_id, 'backfill', state_root, at=at)

    def backfill(self, state_base):
        state_base = Path(state_base)
        result = {'roots': 0, 'inserted': 0, 'present': 0, 'unreadable': []}
        if state_base.is_dir():
            for child in sorted(p for p in state_base.iterdir() if p.is_dir()):
                db_path = child / 'state.sqlite3'
                if not db_path.exists():
                    continue
                result['roots'] += 1
                try:
                    rows = self._read_state_root(db_path)
                except sqlite3.Error:
                    result['unreadable'].append(str(db_path))
                    continue
                self._apply_backfill(rows, str(child), result)
        goals_path = state_base / 'goals/state/goals.sqlite3'
        if goals_path.exists():
            try:
                rows = self._read_goals(goals_path)
            except sqlite3.Error:
                result['unreadable'].append(str(goals_path))
            else:
                self._apply_backfill(rows, str(state_base / 'goals'), result)
        return result

    def close(self):
        self.conn.close()
