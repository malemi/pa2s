"""Zero-token OS-level SQLite WAL cursor watcher (Linux inotify / macOS kqueue) and `board wait`."""
from __future__ import annotations

import ctypes
import ctypes.util
import errno
import fcntl
import os
from pathlib import Path
import select
import selectors
import sqlite3
import struct
import sys
import time
from urllib.parse import quote

from .router_store import NOT_SUBMITTED_STATES, RouterStore
from .store import BoardError, BoardStore, default_board_home

# Linux inotify constants
_IN_MODIFY = 0x00000002
_IN_MOVED_TO = 0x00000080
_IN_CREATE = 0x00000100
# A commit or a checkpoint writes to one of these files. Every read of the board, this watcher's own
# included, makes SQLite rewrite board.sqlite3-shm and close board.sqlite3-wal as a writable file. Taking
# either for a change would make each read cause the next one.
_IN_MASK = _IN_MODIFY | _IN_MOVED_TO | _IN_CREATE
_CHANGED_BY_A_WRITE = (b'board.sqlite3', b'board.sqlite3-wal')
_INOTIFY_EVENT_HDR = struct.Struct('iIII')
# SQLite writes a commit to board.sqlite3-wal and syncs the disk before readers can see it. A read in
# between misses it, so the watcher looks again after each of these pauses, at its start and after a write.
_LOOK_AGAIN_SECONDS = (0.02, 0.1, 0.5, 2.0)
# On a slow or busy disk another process can keep the board locked for seconds. A wait that gives up then
# takes its session out of the team.
_LOCK_TIMEOUT = 30


def _init_linux_inotify(watch_dir):
    if sys.platform != 'linux':
        return None
    libc_name = ctypes.util.find_library('c')
    if not libc_name:
        return None
    try:
        libc = ctypes.CDLL(libc_name, use_errno=True)
        init1 = libc.inotify_init1
        init1.argtypes = [ctypes.c_int]
        init1.restype = ctypes.c_int
        add_watch = libc.inotify_add_watch
        add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        add_watch.restype = ctypes.c_int
    except (OSError, AttributeError):
        return None
    flags = getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_CLOEXEC', 0)
    fd = init1(flags)
    if fd < 0:
        return None
    wd = add_watch(fd, os.fsencode(watch_dir), _IN_MASK)
    if wd < 0:
        os.close(fd)
        return None
    return fd


class BoardCursorWatcher:
    """Watch board_home for board.sqlite3 / board.sqlite3-wal updates at 0% idle CPU and 0 tokens."""

    def __init__(self, board_home=None, env=None, ensure_dir=True):
        self.root = Path(board_home or default_board_home(env)).expanduser().absolute()
        self.env = env
        self.db_path = self.root / 'board.sqlite3'
        self.wal_path = Path(str(self.db_path) + '-wal')
        for part in [self.root, *self.root.parents]:
            if part.is_symlink():
                raise BoardError(f'symlink board path refused: {part}')
        if ensure_dir:
            self.root.parent.mkdir(parents=True, exist_ok=True)
            self.root.mkdir(mode=0o700, exist_ok=True)
            BoardStore._private(self.root, directory=True)

        self.backend = 'poll'
        self._inotify_fd = None
        self._selector = None
        self._kq = None
        self._kq_dir_fd = None
        self._kq_wal_fd = None
        self._kq_wal_ino = None
        self._last_wal_sig = None
        self._last_data_version = None
        self._look_again = _LOOK_AGAIN_SECONDS

        self._setup_os_watcher()

    def _setup_os_watcher(self):
        if sys.platform == 'linux' and self.root.is_dir():
            fd = _init_linux_inotify(self.root)
            if fd is not None:
                self._inotify_fd = fd
                self._selector = selectors.DefaultSelector()
                self._selector.register(fd, selectors.EVENT_READ)
                self.backend = 'inotify'
                return
        if sys.platform == 'darwin' and hasattr(select, 'kqueue') and self.root.is_dir():
            try:
                self._kq = select.kqueue()
                o_evtonly = getattr(os, 'O_EVTONLY', os.O_RDONLY)
                self._kq_dir_fd = os.open(self.root, o_evtonly | os.O_NOFOLLOW)
                fflags = (
                    select.KQ_NOTE_WRITE
                    | select.KQ_NOTE_EXTEND
                    | select.KQ_NOTE_RENAME
                    | select.KQ_NOTE_ATTRIB
                )
                ev = select.kevent(
                    self._kq_dir_fd,
                    filter=select.KQ_FILTER_VNODE,
                    flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                    fflags=fflags,
                )
                self._kq.control([ev], 0, 0)
                self._attach_kqueue_wal()
                self.backend = 'kqueue'
                return
            except OSError:
                self._close_kqueue()

    def _attach_kqueue_wal(self):
        if self._kq is None:
            return
        try:
            st = self.wal_path.lstat()
        except OSError:
            if self._kq_wal_fd is not None:
                try:
                    os.close(self._kq_wal_fd)
                except OSError:
                    pass
                self._kq_wal_fd = None
                self._kq_wal_ino = None
            return
        ino = (st.st_dev, st.st_ino)
        if self._kq_wal_fd is not None and self._kq_wal_ino == ino:
            return
        if self._kq_wal_fd is not None:
            try:
                os.close(self._kq_wal_fd)
            except OSError:
                pass
            self._kq_wal_fd = None
            self._kq_wal_ino = None
        try:
            o_evtonly = getattr(os, 'O_EVTONLY', os.O_RDONLY)
            fd = os.open(self.wal_path, o_evtonly | os.O_NOFOLLOW)
            fflags = (
                select.KQ_NOTE_WRITE
                | select.KQ_NOTE_EXTEND
                | select.KQ_NOTE_RENAME
                | select.KQ_NOTE_DELETE
            )
            ev = select.kevent(
                fd,
                filter=select.KQ_FILTER_VNODE,
                flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                fflags=fflags,
            )
            self._kq.control([ev], 0, 0)
            self._kq_wal_fd = fd
            self._kq_wal_ino = ino
        except OSError:
            pass

    def _close_kqueue(self):
        for attr in ('_kq_wal_fd', '_kq_dir_fd'):
            fd = getattr(self, attr, None)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)
        if self._kq is not None:
            try:
                self._kq.close()
            except OSError:
                pass
            self._kq = None

    def close(self):
        if self._selector is not None:
            try:
                self._selector.close()
            except OSError:
                pass
            self._selector = None
        if self._inotify_fd is not None:
            try:
                os.close(self._inotify_fd)
            except OSError:
                pass
            self._inotify_fd = None
        self._close_kqueue()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _stat_signature(self):
        sig = []
        for path in (self.db_path, self.wal_path):
            try:
                st = path.lstat()
                sig.append((st.st_ino, st.st_size, st.st_mtime_ns))
            except OSError:
                sig.append(None)
        return tuple(sig)

    def _drain_inotify(self):
        relevant = False
        while True:
            try:
                buf = os.read(self._inotify_fd, 8192)
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    break
                raise
            if not buf:
                break
            offset = 0
            while offset + _INOTIFY_EVENT_HDR.size <= len(buf):
                _wd, _mask, _cookie, length = _INOTIFY_EVENT_HDR.unpack_from(buf, offset)
                offset += _INOTIFY_EVENT_HDR.size
                raw_name = buf[offset:offset + length].rstrip(b'\x00')
                offset += length
                if not raw_name or raw_name in _CHANGED_BY_A_WRITE:
                    relevant = True
        return relevant

    def wait_for_change(self, timeout=None):
        """Block until the board may hold something new or timeout expires. Returns True if notified."""
        if self.backend == 'poll':
            return self._wait_for_write(timeout)
        pause = self._look_again[0] if self._look_again else None
        looking_again = pause is not None and (timeout is None or pause < timeout)
        if self._wait_for_write(pause if looking_again else timeout):
            self._look_again = _LOOK_AGAIN_SECONDS
            return True
        if looking_again:
            self._look_again = self._look_again[1:]
        return looking_again

    def _wait_for_write(self, timeout):
        """Block until the operating system reports a write to the board. Returns True if it did."""
        if self.backend == 'inotify':
            deadline = None if timeout is None else (time.monotonic() + max(0.0, float(timeout)))
            while True:
                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                events = self._selector.select(remaining)
                if not events:
                    return False
                if self._drain_inotify():
                    return True
                if deadline is not None and time.monotonic() >= deadline:
                    return False
        if self.backend == 'kqueue':
            self._attach_kqueue_wal()
            events = self._kq.control(None, 8, timeout)
            self._attach_kqueue_wal()
            return bool(events)
        # Portable bounded fallback when neither inotify nor kqueue is available.
        sleep_for = 0.25 if timeout is None else min(0.25, max(0.0, float(timeout)))
        if sleep_for > 0:
            time.sleep(sleep_for)
        sig = self._stat_signature()
        changed = sig != self._last_wal_sig
        self._last_wal_sig = sig
        return changed

    def _is_init_lock_held(self):
        lock_path = self.root / '.lock'
        if not lock_path.exists() or lock_path.is_symlink():
            return False
        try:
            fd = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return False
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except OSError:
            return False
        finally:
            os.close(fd)

    def _open_store_for_watch(self):
        """Open BoardStore read-only, tolerating brief mid-init / WAL-checkpoint races without weakening fail-closed errors."""
        retry_deadline = time.monotonic() + 0.5
        while True:
            try:
                st = self.db_path.lstat()
            except FileNotFoundError:
                return None
            if st.st_size == 0:
                if time.monotonic() < retry_deadline:
                    time.sleep(0.01)
                    continue
                return None
            try:
                return BoardStore(self.root, read_only=True, env=self.env, lock_timeout=_LOCK_TIMEOUT)
            except BoardError as exc:
                msg = str(exc)
                transient_init = (
                    'unsupported board schema version 0' in msg
                    or 'missing entries table' in msg
                    or 'database is locked' in msg
                    or 'unable to open database file' in msg
                )
                if transient_init and time.monotonic() < retry_deadline and (
                    self._is_init_lock_held() or self.db_path.stat().st_size == 0
                ):
                    time.sleep(0.015)
                    continue
                if 'unsupported board schema version 0' in msg and time.monotonic() < retry_deadline:
                    # Initializer may have just released .lock right before its schema commit became visible.
                    time.sleep(0.015)
                    continue
                raise

    def read_since(self, since_seq, project=None, kind=None, limit=200):
        """Read entries with sequence > since_seq via short-lived read-only cursor (always closed)."""
        self._last_wal_sig = self._stat_signature()
        if not self.db_path.exists():
            return []
        store = self._open_store_for_watch()
        if store is None:
            return []
        try:
            if store.conn is None:
                return []
            dv_cur = store.conn.execute('PRAGMA data_version')
            try:
                row = dv_cur.fetchone()
                self._last_data_version = int(row[0]) if row else None
            finally:
                dv_cur.close()
            clauses = ['sequence>?']
            params = [int(since_seq)]
            if project is not None:
                clauses.append('project_root=?')
                params.append(project)
            if kind is not None:
                clauses.append('kind=?')
                params.append(kind)
            where = 'WHERE ' + ' AND '.join(clauses)
            cur = store.conn.execute(
                f'SELECT * FROM entries {where} ORDER BY sequence ASC LIMIT ?',
                (*params, int(limit)),
            )
            try:
                rows = cur.fetchall()
            finally:
                cur.close()
            return [BoardStore._row_to_dict(r) for r in rows]
        finally:
            store.close()

    def current_max_sequence(self):
        if not self.db_path.exists():
            return 0
        store = self._open_store_for_watch()
        if store is None:
            return 0
        try:
            return store.max_sequence()
        finally:
            store.close()


def entry_matches_recipient(entry, runtime, session_id):
    """Return True if entry is addressed to (runtime, session_id) and not self-authored."""
    if entry.get('runtime') == runtime and entry.get('session_id') == session_id:
        return False
    meta = entry.get('metadata') or {}
    to_rt = meta.get('to_runtime')
    to_sid = meta.get('to_session')
    if not to_rt and not to_sid:
        return False
    if to_rt and to_rt != runtime:
        return False
    if to_sid and to_sid != session_id:
        return False
    return True


def _still_to_come(rstore, entry, runtime, session_id):
    """True for an entry that this session could not take, but may get: a push is attempting it or has just failed."""
    receipt = rstore.get_delivery_for(entry['id'], runtime, session_id)
    return receipt is not None and receipt['state'] in ('claimed', *NOT_SUBMITTED_STATES)


class WaitOutputError(BoardError):
    def __init__(self, message, *, partial):
        super().__init__(message)
        self.partial = partial


def wait_for_entries(board_home=None, *, project=None, since_seq=None, for_me=False,
                     runtime=None, session_id=None, kind=None, timeout=None, env=None,
                     publish=None, progress=None):
    """Wait at zero tokens for matching board entries.

    With since_seq, return every match after that sequence. Without it, for_me returns the oldest
    entry addressed to this session that it has not received, already saved or still to come, so
    repeating the same call walks through them; any other wait returns the next new entries.
    """
    if for_me and (not runtime or not session_id):
        raise BoardError('--for-me requires an identifiable actor (env or --runtime/--session-id)')
    if timeout is not None and (isinstance(timeout, bool) or float(timeout) < 0):
        raise BoardError('--timeout must be a nonnegative number of seconds')

    next_unread = for_me and since_seq is None

    def receipts():
        return RouterStore(watcher.root, env=env, lock_timeout=_LOCK_TIMEOUT)

    with BoardCursorWatcher(board_home=board_home, env=env, ensure_dir=True) as watcher:
        deadline = None if timeout is None else (time.monotonic() + float(timeout))
        lease_id = None
        if since_seq is not None:
            cursor = int(since_seq)
        else:
            # Receipts, not a position, record what this session already has.
            cursor = 0 if next_unread else watcher.current_max_sequence()

        if for_me:
            ttl = max(60.0, float(timeout) + 60.0) if timeout is not None else 3600.0
            with receipts() as rstore:
                rstore.recover_abandoned_claims()
                first_seen = rstore.first_seen(runtime, session_id)
                lease = rstore.register_wait_lease(runtime, session_id, project, cursor,
                                                   ttl_seconds=ttl, kind=kind)
                lease_id = lease['lease_id']

        try:
            if progress is not None:
                progress(None if next_unread else cursor, deadline)
            page_limit = 200
            held = None  # Sequence of the first unread entry that is still to come.
            while True:
                entries = watcher.read_since(cursor, project=project, kind=kind, limit=page_limit)
                if entries:
                    cursor = max(cursor, entries[-1]['sequence'])
                    matched = [e for e in entries if entry_matches_recipient(e, runtime, session_id)] if for_me else entries
                    if for_me:
                        with receipts() as rstore:
                            with rstore.delivery_claim_scope() as claimed:
                                deliverable = []
                                for item in matched:
                                    # A session answers for its whole client only since it first appeared
                                    # here, or when automatic delivery chose it.
                                    if (next_unread and not item['metadata'].get('to_session')
                                            and item['created_at'] < first_seen
                                            and not rstore.get_delivery_for(item['id'], runtime, session_id)):
                                        continue
                                    row = rstore.claim_wait(item, runtime, session_id, lease_id)
                                    if row:
                                        claimed.append(row)
                                        deliverable.append(item)
                                        if next_unread:
                                            break
                                    elif (next_unread and held is None
                                          and _still_to_come(rstore, item, runtime, session_id)):
                                        held = item['sequence']
                                if deliverable:
                                    result = {
                                        'timed_out': False,
                                        'backend': watcher.backend,
                                        'last_sequence': deliverable[-1]['sequence'] if next_unread else cursor,
                                        'entries': deliverable,
                                    }
                                    ids = [row['delivery_id'] for row in claimed]
                                    if publish is not None:
                                        rstore.reserve_wait_output(ids)
                                        try:
                                            publish(result)
                                        except WaitOutputError as error:
                                            state = 'unresolved' if error.partial else 'pending_relay'
                                            rstore.finish_wait_claims(ids, state, error=str(error))
                                            raise
                                    rstore.finish_wait_claims(ids, 'delivered')
                                    return result
                                # Scanned entries not consumed by this waiter
                                # must no longer be deferred to its lease.
                                rstore.advance_wait_lease(runtime, session_id, lease_id,
                                                          cursor if held is None else held - 1, ttl)
                            matched = []
                    if matched:
                        return {
                            'timed_out': False,
                            'backend': watcher.backend,
                            'last_sequence': cursor,
                            'entries': matched,
                        }
                    if len(entries) >= page_limit:
                        continue
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return {
                            'timed_out': True,
                            'backend': watcher.backend,
                            'last_sequence': cursor,
                            'entries': [],
                        }
                    wait_slice = min(remaining, 30.0)
                else:
                    wait_slice = 30.0
                if held is not None:
                    wait_slice = min(wait_slice, 2.0)
                watcher.wait_for_change(timeout=wait_slice)
                if held is not None:
                    # A push that failed hands its entry back to this session: look at it again.
                    cursor, held = held - 1, None
                    with receipts() as rstore:
                        rstore.recover_abandoned_claims()
                if for_me and deadline is None:
                    with receipts() as rstore:
                        rstore.advance_wait_lease(runtime, session_id, lease_id, cursor, ttl)
        finally:
            if lease_id is not None:
                try:
                    with receipts() as rstore:
                        rstore.release_wait_lease(runtime, session_id, lease_id=lease_id)
                except (BoardError, OSError, sqlite3.Error):
                    pass
