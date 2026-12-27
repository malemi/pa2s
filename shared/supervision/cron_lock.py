from contextlib import contextmanager
import errno
import fcntl
import os
import pwd
import socket
import sys

BUSY = 'another dashboard launch or cron change is in progress for this user'


@contextmanager
def _home_directory_lock(held, error_type):
    """mutation_lock() where sockets have no abstract names, as on macOS. The directory is the one the account
    has, whatever HOME says."""
    home = pwd.getpwuid(os.getuid()).pw_dir
    if held is not None:
        if not os.path.samestat(os.fstat(held), os.stat(home)):
            raise error_type('invalid supervision cron lock')
        yield held
        return
    lock = os.open(home, os.O_RDONLY)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise error_type(BUSY) from None
        yield lock
    finally:
        os.close(lock)


@contextmanager
def mutation_lock(held=None, *, error_type=RuntimeError):
    """One holder among this user's processes, whatever environment each runs in. It leaves no file, and the
    system frees it when its holder ends."""
    if not sys.platform.startswith('linux'):
        with _home_directory_lock(held, error_type) as lock:
            yield lock
        return
    address = f'\0mrcall-ai-kit.supervision.cron.{os.getuid()}'.encode()
    if held is not None:
        if held.getsockname() != address:
            raise error_type('invalid supervision cron lock')
        yield held
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as lock:
        try:
            lock.bind(address)
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                raise error_type(BUSY) from None
            raise
        yield lock
