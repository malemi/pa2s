from contextlib import contextmanager
import errno
import fcntl
import io
import os
import pwd
import shlex
import socket
import sys

BUSY = 'another dashboard launch or cron change is in progress for this user'


def rename_environment_token(command, legacy, canonical, *, error_type=RuntimeError):
    """Rename one assignment in a command already validated by its owner.

    Keep the raw spelling of every argument, including shell quoting and cron's
    percent escaping. A matching string inside another assignment's value is
    not an environment token.
    """
    stream = io.StringIO(command)
    lexer = shlex.shlex(stream, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    previous = 0
    for token in lexer:
        end = stream.tell()
        if token.startswith(legacy + '='):
            raw = command[previous:end]
            start = len(raw) - len(raw.lstrip())
            if raw[start:start + 1] in ("'", '"'):
                start += 1
            if not raw.startswith(legacy + '=', start):
                raise error_type('unrecognized quoted legacy cron assignment; preserved crontab')
            offset = previous + start
            return command[:offset] + canonical + command[offset + len(legacy):]
        previous = end
    return command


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
    # Predecessor processes can still mutate the same crontab. Keep their socket
    # address as the compatibility lock until all supported writers share a new one.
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
