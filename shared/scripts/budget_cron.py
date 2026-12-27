from contextlib import contextmanager, nullcontext
import datetime
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys

try:
    from cron_lock import mutation_lock, rename_environment_token
except ModuleNotFoundError as error:
    if error.name != 'cron_lock':
        raise
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'supervision'))
    from cron_lock import mutation_lock, rename_environment_token


LOCK = '.ai-budget.lock'
PENDING = '.ai-budget-pending.json'


class CronError(RuntimeError):
    pass


class BudgetBusy(CronError):
    pass


def open_lock(kit):
    kit = Path(kit)
    kit.mkdir(parents=True, exist_ok=True)
    path = kit / LOCK
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise CronError(f'Cannot open budget lock {path}: {error}') from error
    try:
        verify_lock_identity(kit, fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def budget_lock(kit):
    fd = open_lock(kit)
    try:
        verify_lock(kit, fd)
        yield fd
    finally:
        os.close(fd)


def verify_lock_identity(kit, fd):
    path = Path(kit) / LOCK
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or not os.path.samestat(info, path.lstat())):
        raise CronError(f'Invalid budget lock: {path}')


def verify_lock(kit, fd):
    try:
        verify_lock_identity(kit, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        verify_lock_identity(kit, fd)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN):
            raise BudgetBusy('Another budget refresh, switch or kit update is in progress') from None
        raise CronError(f'Cannot verify budget lock {Path(kit) / LOCK}: {error}') from error


def read_crontab():
    try:
        result = subprocess.run(['crontab', '-l'], capture_output=True,
                                timeout=10, env={**os.environ, 'LC_ALL': 'C'})
    except FileNotFoundError:
        return None
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CronError(f'Cannot read crontab: {error}') from error
    if result.returncode == 0:
        return result.stdout.decode('utf-8', 'surrogateescape')
    if result.returncode == 1 and b'no crontab for' in result.stderr.lower():
        return ''
    raise CronError('Cannot read crontab: ' + result.stderr.decode(errors='replace').strip())


def owned_minute(line, kit):
    fields = line.rstrip('\r\n').split(maxsplit=5)
    if len(fields) != 6 or fields[1:5] != ['*'] * 4:
        raise CronError('Unrecognized owned ai-budget cron command; preserved crontab')
    try:
        minute = int(fields[0])
        tokens = shlex.split(fields[5].replace('\\%', '%'))
    except ValueError as error:
        raise CronError('Unrecognized owned ai-budget cron command; preserved crontab') from error
    tail = [str(kit / 'ai-budget.py'), 'refresh', '--if-stale', '>/dev/null', '2>&1']
    if (not 0 <= minute <= 59 or len(tokens) != 11 or tokens[:2] != ['/usr/bin/env', '-i']
            or tokens[2] != f'HOME={Path.home()}' or not tokens[3].startswith('PATH=')
            or tokens[4] not in (f'PA2S_HOME={kit}', f'MRCALL_KIT_HOME={kit}') or not Path(tokens[5]).is_absolute()
            or tokens[6:] != tail):
        raise CronError('Unrecognized owned ai-budget cron command; preserved crontab')
    return minute


def markers(kit):
    key = hashlib.sha256(os.fsencode(kit)).hexdigest()[:16]
    prefix = f'# pa2s:ai-budget:{key}:'
    return prefix + 'start', prefix + 'end'


def locate(existing, kit):
    start_marker, end_marker = markers(kit)
    lines = existing.splitlines(keepends=True)
    blocks = [index for index, line in enumerate(lines) if line.rstrip('\r\n') == start_marker]
    ends = [index for index, line in enumerate(lines) if line.rstrip('\r\n') == end_marker]
    if not blocks and not ends:
        return existing, '', '', None
    if len(blocks) != 1 or len(ends) != 1 or ends[0] != blocks[0] + 2:
        raise CronError('Malformed or duplicate ai-budget cron block; preserved crontab')
    start = blocks[0]
    minute = owned_minute(lines[start + 1], kit)
    return ''.join(lines[:start]), ''.join(lines[start:start + 3]), ''.join(lines[start + 3:]), minute


def rename_environment(existing, kit):
    """Convert the kit's verified existing cron assignment without rescheduling."""
    prefix, block, suffix, _ = locate(existing, Path(kit).absolute())
    if not block:
        return existing
    lines = block.splitlines(keepends=True)
    lines[1] = rename_environment_token(
        lines[1], 'MRCALL_KIT_HOME', 'PA2S_HOME', error_type=CronError)
    return prefix + ''.join(lines) + suffix


def command(kit, minute):
    home = Path.home()
    path = os.pathsep.join(dict.fromkeys(os.environ.get('PATH', os.defpath).split(os.pathsep)))
    script = kit / 'ai-budget.py'
    interpreter = Path(sys.executable).absolute()
    if not script.is_file() or script.is_symlink() or not interpreter.is_file():
        raise CronError('Automatic refresh requires a copy installation and an available Python interpreter')
    if any(c in str(home) + path + str(kit) + str(interpreter) for c in '\r\n'):
        raise CronError('Cron paths and environment must not contain newlines')
    args = ['/usr/bin/env', '-i', f'HOME={home}', f'PATH={path}', f'PA2S_HOME={kit}',
            str(interpreter), str(script), 'refresh', '--if-stale']
    return f'{minute} * * * * ' + shlex.join(args).replace('%', '\\%') + ' >/dev/null 2>&1'


def auto_status(kit):
    kit = Path(kit).absolute()
    existing = read_crontab()
    if existing is None:
        return False
    return bool(locate(existing, kit)[1])


def set_auto(kit, enabled, *, dry_run=False):
    kit = Path(kit).absolute()
    if not enabled and not dry_run and not auto_status(kit):
        return False
    with nullcontext() if dry_run else mutation_lock(error_type=CronError):
        existing = read_crontab()
        if existing is None:
            if enabled:
                raise CronError('crontab unavailable; run ai-budget refresh by hand')
            return False
        prefix, block, suffix, minute = locate(existing, kit)
        if enabled:
            if minute is None:
                minute = (datetime.datetime.now().minute + 2) % 60
                if prefix and not prefix.endswith('\n'):
                    prefix += '\n'
            start_marker, end_marker = markers(kit)
            rendered = prefix + start_marker + '\n' + command(kit, minute) + '\n' + end_marker + '\n' + suffix
        else:
            rendered = prefix + suffix
        if rendered == existing:
            return False
        if not dry_run:
            try:
                result = subprocess.run(['crontab', '-'], input=rendered.encode('utf-8', 'surrogateescape'), capture_output=True, timeout=10)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise CronError(f'Cannot install crontab: {error}') from error
            if result.returncode:
                raise CronError('Cannot install crontab: ' + result.stderr.decode(errors='replace').strip())
        return True


def cleanup_state(kit, dry_run):
    changed = set_auto(kit, False, dry_run=dry_run)
    if changed:
        print('  would remove hourly budget refresh' if dry_run else '  removed hourly budget refresh')
    for name in ('models.json', 'ai-budget.log'):
        path = kit / name
        if not os.path.lexists(path):
            continue
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            print(f'  KEPT foreign budget data {path}')
            continue
        if not dry_run:
            path.unlink()
        print(f'  {"would remove" if dry_run else "removed"} {path}')


def main(argv):
    action, kit_arg, *args = argv
    kit = Path(kit_arg).absolute()
    if action == 'prepare-lock':
        os.close(open_lock(kit))
    elif action == 'verify-lock':
        verify_lock(kit, int(args[0]))
        if os.path.lexists(kit / PENDING):
            raise CronError('Budget refresh recovery is pending; run ai-budget.py refresh --if-stale before changing the installation')
    elif action == 'cleanup':
        cleanup_state(kit, dry_run=args == ['--dry-run'])
    else:
        raise CronError('Unknown budget installation operation')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (CronError, OSError) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1)
