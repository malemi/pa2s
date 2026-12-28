"""Read and relocate the owned persistent state of an installed kit upgrade."""
from __future__ import annotations

import contextlib
import datetime
import errno
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import time
import uuid

from cron import Cron, mutation_lock, _owned_state, cli_aliases
import goal_acceptance
import runtime


def mapped(value, moves):
    if not isinstance(value, str) or not Path(value).is_absolute():
        return value
    path = Path(value)
    for old, new in moves:
        old, new = Path(old), Path(new)
        if path == old or old in path.parents:
            return str(new / path.relative_to(old))
    return value


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def owned_file(path):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise ValueError(f'unsafe state file: {path}')
    return info


def archived_path(home, path, moves):
    data_base = Path(os.environ.get('XDG_DATA_HOME') or str(home / '.local/share')) / 'mrcall-ai-kit'
    for old, _ in moves:
        root = Path(old)
        relative = Path(path).relative_to(root) if Path(path).is_relative_to(root) else None
        if relative is not None and relative.parts:
            return root == data_base or relative.parts[0] in ('reviews', 'archives', 'evidence', 'backups')
    return False


def archive_digest(fd):
    result = hashlib.sha256()
    offset = 0
    while True:
        data = os.pread(fd, 1024 * 1024, offset)
        if not data:
            return result.hexdigest()
        result.update(data)
        offset += len(data)


def archive_record(path):
    before = owned_file(path)
    if stat.S_IMODE(before.st_mode) & 0o077:
        raise ValueError(f'archived SQLite group is not owner-private: {path}')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        digest = archive_digest(fd)
        after = os.fstat(fd)
        if (not os.path.samestat(info, before) or stat.S_IMODE(info.st_mode) != stat.S_IMODE(before.st_mode)
                or (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise ValueError(f'archived SQLite bytes changed during inspection: {path}')
        return {'path': str(path), 'identity': [info.st_dev, info.st_ino], 'mode': stat.S_IMODE(info.st_mode),
                'size': info.st_size, 'digest': digest}
    finally:
        os.close(fd)


def opaque_archive_plan(home, moves, live):
    groups = set()
    live = {Path(entry['old']) for entry in live}
    for old, _ in moves:
        for suffix in ('-wal', '-shm', '-journal'):
            for sidecar in Path(old).rglob('*' + suffix):
                database = Path(str(sidecar)[:-len(suffix)])
                if database.resolve() in live:
                    continue
                if not archived_path(home, database, moves):
                    raise ValueError(f'unexplained SQLite sidecar in moved root: {sidecar}')
                groups.add(database)
    result = []
    for database in sorted(groups):
        wal = Path(str(database) + '-wal')
        shm = Path(str(database) + '-shm')
        if not all(os.path.lexists(path) for path in (database, wal, shm)) or os.path.lexists(str(database) + '-journal'):
            raise ValueError(f'archived SQLite WAL group is incomplete or has a rollback journal: {database}')
        if owned_file(wal).st_size != 0:
            raise ValueError(f'opaque archived SQLite WAL is nonempty; preserving evidence prevents checkpoint verification: {wal}')
        files = [archive_record(path) for path in (database, wal, shm)]
        if files[1]['size'] != 0:
            raise ValueError(f'archived SQLite WAL changed during inspection: {wal}')
        if not files[2]['size'] or files[2]['size'] % 32768:
            raise ValueError(f'invalid archived SQLite shared-memory length: {shm}')
        with database.open('rb') as stream:
            header = stream.read(20)
        if not header.startswith(b'SQLite format 3\0') or header[18:20] != b'\x02\x02':
            raise ValueError(f'archived SQLite base does not have a WAL database header: {database}')
        result.append({'database': str(database), 'files': files})
    return result


def archive_open_processes(identities):
    active = set()
    if sys.platform.startswith('linux') and Path('/proc').is_dir():
        for proc in Path('/proc').iterdir():
            if not proc.name.isdecimal() or int(proc.name) == os.getpid():
                continue
            try:
                if proc.stat().st_uid != os.getuid():
                    continue
                for descriptor in (proc / 'fd').iterdir():
                    try:
                        info = descriptor.stat()
                    except (FileNotFoundError, ProcessLookupError, PermissionError):
                        continue
                    if (info.st_dev, info.st_ino) in identities:
                        active.add(proc.name)
                        break
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
    return sorted(active)


_ARCHIVE_LOCKS = {}


def verify_archive_fd(fd, entry):
    info = os.fstat(fd)
    if ([info.st_dev, info.st_ino] != entry['identity'] or stat.S_IMODE(info.st_mode) != entry['mode']
            or info.st_size != entry['size'] or archive_digest(fd) != entry['digest']):
        raise ValueError(f'archived SQLite bytes changed after preflight: {entry["path"]}')


@contextlib.contextmanager
def archive_fence(plan):
    if not plan['opaque_archives']:
        yield
        return
    handles = {}
    with contextlib.ExitStack() as stack:
        for group in plan['opaque_archives']:
            for entry in group['files']:
                fd = os.open(entry['path'], os.O_RDWR | os.O_NOFOLLOW)
                stack.callback(os.close, fd)
                try:
                    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 0, 0, os.SEEK_SET)
                except OSError as error:
                    if error.errno in (errno.EACCES, errno.EAGAIN):
                        raise ValueError(f'archived SQLite group is busy: {entry["path"]}') from None
                    raise
                verify_archive_fd(fd, entry)
                handles[entry['path']] = fd
        active = archive_open_processes({tuple(entry['identity']) for group in plan['opaque_archives'] for entry in group['files']})
        if active:
            raise ValueError('archived SQLite group still has open descriptors: ' + ', '.join(active))
        _ARCHIVE_LOCKS[id(plan)] = handles
        try:
            yield
        finally:
            _ARCHIVE_LOCKS.pop(id(plan), None)


def verify_moved_archives(plan, fenced_config):
    if not plan['opaque_archives']:
        return
    handles = _ARCHIVE_LOCKS.get(id(plan), {})
    for group in plan['opaque_archives']:
        for entry in group['files']:
            original = Path(entry['path'])
            if fenced_config is not None and original.is_relative_to(Path(plan['config'])):
                target = Path(fenced_config) / original.relative_to(Path(plan['config']))
            else:
                target = Path(mapped(str(original), plan['moves']))
            info = owned_file(target)
            fd = handles.get(entry['path'])
            if fd is None or not os.path.samestat(info, os.fstat(fd)):
                raise ValueError(f'archived SQLite group was replaced during relocation: {target}')
            verify_archive_fd(fd, entry)
        original = Path(group['database'])
        if fenced_config is not None and original.is_relative_to(Path(plan['config'])):
            database = Path(fenced_config) / original.relative_to(Path(plan['config']))
        else:
            database = Path(mapped(str(original), plan['moves']))
        # A separate immutable reader leaves WAL/SHM bytes untouched and does
        # not close any descriptor in the process holding the POSIX locks.
        command = [sys.executable, '-B', '-c',
                   'import sqlite3,sys; from pathlib import Path; db=sqlite3.connect(Path(sys.argv[1]).as_uri()+"?mode=ro&immutable=1", uri=True); ok=db.execute("PRAGMA integrity_check").fetchall()==[("ok",)]; db.close(); sys.exit(0 if ok else 1)', str(database)]
        result = subprocess.run(command, capture_output=True, timeout=60)
        if result.returncode:
            raise ValueError(f'archived SQLite integrity check failed: {database}')
    active = archive_open_processes({tuple(entry['identity']) for group in plan['opaque_archives'] for entry in group['files']})
    if active:
        raise ValueError('archived SQLite group still has open descriptors: ' + ', '.join(active))


def goal_socket_identity(path):
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError(f'unsafe local goal socket: {path}')
    return [info.st_dev, info.st_ino]


def goal_socket_plan(roots):
    result = []
    for root in roots:
        path = Path(root) / 'control.sock'
        if not os.path.lexists(path):
            continue
        lock = Path(root) / 'state/service.lock'
        if stat.S_IMODE(owned_file(lock).st_mode) & 0o077:
            raise ValueError(f'goal service lock is not private: {lock}')
        result.append({'path': str(path), 'identity': goal_socket_identity(path)})
    return result


@contextlib.contextmanager
def local_socket_address(path):
    with contextlib.ExitStack() as stack:
        parent = goal_acceptance.directory_fd(path.parent)
        stack.callback(os.close, parent)
        if sys.platform.startswith('linux') and Path('/proc/self/fd').is_dir():
            yield f'/proc/self/fd/{parent}/{path.name}'
        else:
            original = os.open('.', os.O_RDONLY | os.O_DIRECTORY)
            stack.callback(os.close, original)
            stack.callback(os.fchdir, original)
            os.fchdir(parent)
            yield path.name


def verify_goal_sockets(plan):
    expected = {entry['path']: entry['identity'] for entry in plan['goal_sockets']}
    observed = goal_socket_plan(plan['goals'])
    for entry in observed:
        path = Path(entry['path'])
        if expected.get(str(path)) != entry['identity']:
            raise ValueError(f'goal control socket changed after preflight: {path}')
        proc = Path('/proc/net/unix')
        if sys.platform.startswith('linux') and proc.is_file():
            for line in proc.read_text().splitlines()[1:]:
                fields = line.split(maxsplit=7)
                if len(fields) == 8 and fields[7] == str(path):
                    raise ValueError(f'goal control socket still has a live endpoint: {path}')
        with local_socket_address(path) as address, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            try:
                probe.connect(address)
            except OSError as error:
                if error.errno == errno.ENOENT and not os.path.lexists(path):
                    continue
                if error.errno != errno.ECONNREFUSED:
                    raise ValueError(f'cannot establish stale goal control socket: {path}: {error}') from error
            else:
                raise ValueError(f'goal control socket still accepts connections: {path}')
        if goal_socket_identity(path) != entry['identity']:
            raise ValueError(f'goal control socket identity changed during verification: {path}')


@contextlib.contextmanager
def connect(path, readonly=False):
    owned_file(path)
    target = Path(path).absolute().as_uri() + '?mode=' + ('ro' if readonly else 'rw')
    if readonly:
        wal, shm = (Path(str(path) + suffix) for suffix in ('-wal', '-shm'))
        if wal.exists() and not shm.exists() and wal.stat().st_size:
            raise ValueError(f'SQLite WAL has no shared-memory index: {path}')
        if not wal.exists() or not wal.stat().st_size and not shm.exists():
            target += '&immutable=1'
    db = sqlite3.connect(target, uri=True, timeout=1)
    try:
        yield db
    finally:
        db.close()


def columns(db, table):
    return {row[1] for row in db.execute(f'PRAGMA table_info({table})')}


def row_edits(db, table, key, fields, moves, *, where='', args=()):
    available = columns(db, table)
    if key != 'rowid' and key not in available:
        return []
    selected = [field for field in fields if field in available]
    if not selected:
        return []
    result = []
    for identity, *values in db.execute(f'SELECT {key},{",".join(selected)} FROM {table}' + where, args):
        for field, value in zip(selected, values):
            target = mapped(value, moves)
            if target != value:
                result.append({'table': table, 'key': key, 'id': identity, 'field': field,
                               'old': value, 'new': target})
    return result


def check_bundle(acceptance, root, fenced=None, *, verify_bundle=True, executable_fields=()):
    if verify_bundle:
        bundle = Path(acceptance['bundle_path'])
        if bundle.parent != root / 'acceptance':
            raise ValueError(f'goal checker bundle outside owned acceptance directory: {bundle}')
        fd = goal_acceptance.directory_fd(bundle)
        try:
            manifest = goal_acceptance.tree_read(fd)
        finally:
            os.close(fd)
        if manifest != acceptance['checker_manifest'] or goal_acceptance.digest(manifest) != acceptance['bundle_digest']:
            raise ValueError(f'goal checker bundle digest mismatch: {bundle}')
    for field in executable_fields:
        identity = acceptance['executables'][field]
        executable = acceptance[field][0]
        candidate = executable
        if fenced and mapped(executable, fenced) != executable:
            candidate = mapped(identity['path'], fenced)
        actual = goal_acceptance.executable_identity(candidate)
        if fenced:
            actual['path'] = mapped(actual['path'], [(target, source) for source, target in fenced])
        if actual != identity:
            raise ValueError(f'goal executable identity changed: {field}')


def acceptance_edits(db, root, moves):
    result = []
    if not {'id', 'document'}.issubset(columns(db, 'goals')):
        return result
    for identity, original in db.execute('SELECT id,document FROM goals'):
        goal = json.loads(original)
        if goal.get('status') == 'completed':
            continue
        acceptance = goal['acceptance']
        prior = goal['acceptance_digest']
        if goal_acceptance.digest(acceptance) != prior:
            raise ValueError(f'bound goal acceptance digest mismatch: {identity}')
        changed = dict(acceptance)
        for field in ('bundle_path', 'candidate_root', 'checker_root'):
            if field in changed:
                changed[field] = mapped(changed[field], moves)
        for field in ('candidate_argv', 'checker_argv'):
            changed[field] = [mapped(arg, moves) for arg in acceptance[field]]
        if 'env' in changed:
            changed['env'] = {key: mapped(value, moves) for key, value in acceptance['env'].items()}
        changed['executables'] = {key: {**value, 'path': mapped(value['path'], moves)}
                                  for key, value in acceptance['executables'].items()}
        if changed != acceptance:
            bundle_moved = acceptance['bundle_path'] != changed['bundle_path']
            relocated = sorted(key for key in acceptance['executables']
                               if acceptance[key][0] != changed[key][0] or acceptance['executables'][key] != changed['executables'][key])
            check_bundle(acceptance, root, verify_bundle=bundle_moved, executable_fields=relocated)
            current = goal_acceptance.digest(changed)
            goal.update(acceptance=changed, acceptance_digest=current)
            payload = encode({'migration': str(uuid.uuid4()), 'old_digest': prior, 'new_digest': current,
                              'verified_relocated_executables': relocated,
                              'retained_external_executables': sorted(set(acceptance['executables']) - set(relocated))})
            result.append({'table': 'goals', 'key': 'id', 'id': identity, 'field': 'document',
                           'old': original, 'new': encode(goal), 'audit': payload,
                           'bundle_moved': bundle_moved, 'relocated_executables': relocated})
    return result


def file_edit(path, new, moves):
    info = owned_file(path)
    old = path.read_bytes()
    if new == old:
        return None
    return {'path': str(path), 'target': mapped(str(path), moves), 'mode': stat.S_IMODE(info.st_mode),
            'old': old.hex(), 'new': new.hex()}


def goal_config(root, moves):
    path = root / 'config.json'
    data = json.loads(path.read_text())
    original = dict(data)
    if data.get('mode') != 'local' or data.get('root') != str(root) or data.get('version') != 1:
        raise ValueError(f'foreign goal configuration in moved root: {path}')
    for field in ('root', 'ledger_path', 'native_socket', 'codex_path', 'agent_home', 'verifier_home'):
        if field in data:
            data[field] = mapped(data[field], moves)
    data['native_paths'] = [mapped(value, moves) for value in data['native_paths']]
    if data == original:
        return None
    return file_edit(path, (json.dumps(data, indent=2, sort_keys=True) + '\n').encode(), moves)


def runtime_edits(root, moves):
    runtime.validate(root)
    old, new = os.fsencode(root), os.fsencode(mapped(str(root), moves))
    result = []
    files = [root / 'pyvenv.cfg', *sorted((root / 'bin').iterdir())]
    for path in files:
        if path.is_symlink() or not path.is_file():
            continue
        body = path.read_bytes()
        if path.name == 'pyvenv.cfg' or path.name.lower().startswith('activate'):
            body = re.sub(rb'(?<![A-Za-z0-9._/-])' + re.escape(old) + rb'''(?=$|[/\s"')])''', lambda match: new, body)
        elif body.startswith(b'#!' + old + b'/'):
            first, _, rest = body.partition(b'\n')
            body = first.replace(old + b'/', new + b'/', 1) + b'\n' + rest
        elif body.startswith(b"#!/bin/sh\n'''exec'") and old + b'/' in body.split(b'\n', 3)[1]:
            first, wrapper, rest = body.split(b'\n', 2)
            body = first + b'\n' + wrapper.replace(old + b'/', new + b'/', 1) + b'\n' + rest
        else:
            continue
        edit = file_edit(path, body, moves)
        if edit:
            result.append(edit)
    return result


def cron_read():
    if shutil.which('crontab') is None:
        return None
    return Cron('/')._read()


def cron_write(value):
    current = subprocess.run(['crontab', '-'], input=value, text=True, capture_output=True, timeout=10)
    if current.returncode:
        raise ValueError('cannot install crontab: ' + current.stderr.strip())


def cron_refers_to_move(command, moves):
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = []
    for token in tokens:
        candidate = token.split('=', 1)[1] if '=' in token and not token.startswith('/') else token
        if mapped(candidate, moves) != candidate:
            return True
    # Shell fragments may be passed as a quoted argument to sh -c. Check
    # component boundaries here without matching a sibling with the same prefix.
    for old, _ in moves:
        pattern = r'(?<![A-Za-z0-9._/-])' + re.escape(str(old)) + r'''(?=$|[/\s"';:>|&<)])'''
        if re.search(pattern, command):
            return True
    return False


def cron_plan(old, moves, cli, states):
    if old is None:
        return None
    lines = old.splitlines(keepends=True)
    suspended, new = [], []
    aliases = cli_aliases(cli)
    index = 0
    while index < len(lines):
        line = lines[index]
        prefix = next((name for name in ('# pa2s:supervision:', '# mrcall-ai-kit:supervision:') if line.startswith(name)), None)
        if prefix is None:
            if not line.lstrip().startswith('#') and cron_refers_to_move(line, moves):
                raise ValueError('unrecognized cron command refers to relocated kit path')
            suspended.append(line)
            new.append(line)
            index += 1
            continue
        marker = line.rstrip('\r\n')
        if not marker.endswith(':start') or index + 2 >= len(lines):
            raise ValueError('malformed owned cron block')
        key = marker[len(prefix):-len(':start')]
        command = lines[index + 1].rstrip('\r\n')
        if lines[index + 2].rstrip('\r\n') != prefix + key + ':end':
            raise ValueError('malformed owned cron block')
        state = _owned_state(command, str(cli), key, aliases=aliases)
        if state is None:
            if cron_refers_to_move(command, moves):
                raise ValueError('unrecognized owned cron command refers to relocated kit path')
            suspended.extend(lines[index:index + 3]); new.extend(lines[index:index + 3]); index += 3
            continue
        states.add(Path(state))
        tokens = shlex.split(command[len('* * * * * '):].replace('\\%', '%'))
        translated = []
        for token in tokens[:-2]:
            if token in aliases:
                token = mapped(str(cli), moves)
            elif '=' in token and not token.startswith('/'):
                name, value = token.split('=', 1)
                if name == 'MRCALL_KIT_BOARD_HOME':
                    name = 'PA2S_BOARD_HOME'
                token = name + '=' + mapped(value, moves)
            else:
                token = mapped(token, moves)
            translated.append(token)
        target = mapped(state, moves)
        cron = Cron(target, cli_path=mapped(str(cli), moves))
        new.extend([cron.start + '\n', '* * * * * ' + shlex.join(translated).replace('%', '\\%') + ' >/dev/null 2>&1\n', cron.end + '\n'])
        index += 3
    middle, after = ''.join(suspended), ''.join(new)
    return {'old': old, 'middle': middle, 'new': after} if old != middle else None


def systemctl(*args, expected=(0,)):
    result = subprocess.run(['systemctl', '--user', *args], text=True, capture_output=True, timeout=30)
    if result.returncode not in expected:
        raise ValueError(f'systemctl {args[0]} failed: {result.stderr.strip()}')
    return result.stdout.strip()


def unit_files(home):
    directory = Path(os.environ.get('XDG_CONFIG_HOME', str(home / '.config'))) / 'systemd/user'
    return sorted(directory.glob('*.service')) if directory.is_dir() else []


def unit_path(value, home, moves):
    prefix = value[:1] if value.startswith(('-', '+')) and value[1:].startswith(('/', '%h/')) else ''
    path = value[len(prefix):]
    relative = path.startswith('%h/')
    if relative:
        path = str(home / path[3:])
    target = mapped(path, moves)
    if relative and Path(target).is_relative_to(home):
        target = '%h/' + str(Path(target).relative_to(home))
    return prefix + target


def unit_goal_roots(home, moves):
    roots = set()
    for path in unit_files(home):
        if not path.is_file():
            continue
        for line in path.read_text().splitlines():
            if not line.startswith('ExecStart='):
                continue
            tokens = [unit_path(token, home, []) for token in shlex.split(line.partition('=')[2])]
            if '--config' not in tokens:
                continue
            i = tokens.index('--config')
            if i + 1 >= len(tokens):
                continue
            config = Path(tokens[i + 1].replace('%h/', str(home) + '/', 1))
            root = config.parent
            script = str(root / 'code/goal_service.py')
            expanded = [token.replace('%h/', str(home) + '/', 1) for token in tokens]
            if config.name != 'config.json' or script not in expanded or not config.is_file() or not Path(script).is_file():
                continue
            data = json.loads(config.read_text())
            if data.get('mode') == 'local' and data.get('root') == str(root) and goal_config(root, moves):
                roots.add(root)
    return roots


def unit_plan(home, goal_roots, moves):
    units = []
    seen = set()
    for name_path in unit_files(home):
        if not name_path.is_file():
            continue
        path = name_path.resolve()
        if path in seen:
            continue
        body = path.read_text()
        # Only a unit that invokes the provisioned goal code is owned here.
        expanded_body = body.replace('%h/', str(home) + '/')
        roots = [root for root in goal_roots if str(root / 'code/goal_service.py') in expanded_body]
        if not roots:
            continue
        root = roots[0]
        if len(roots) != 1:
            raise ValueError(f'ambiguous local goal unit: {path}')
        lines = body.splitlines(keepends=True)
        transformed = []
        verified = False
        for line in lines:
            name, sep, value = line.partition('=')
            if name == 'ExecStart' and sep:
                tokens = shlex.split(value)
                expanded = [token.replace('%h/', str(home) + '/', 1) for token in tokens]
                if str(root / 'code/goal_service.py') in expanded and str(root / 'config.json') in expanded:
                    verified = True
            if sep and name in ('ExecStart', 'ExecStop', 'ExecReload', 'ReadWritePaths', 'ReadOnlyPaths', 'WorkingDirectory', 'EnvironmentFile'):
                tokens = shlex.split(value)
                mapped_tokens = [unit_path(token, home, moves) for token in tokens]
                if tokens != mapped_tokens:
                    for before, after in zip(tokens, mapped_tokens):
                        if before != after:
                            line = line.replace(before, after, 1)
                    if shlex.split(line.partition('=')[2]) != mapped_tokens:
                        raise ValueError(f'unsupported systemd path quoting in {path}')
            transformed.append(line)
        if not verified:
            raise ValueError(f'cannot verify local goal unit ownership: {path}')
        active = systemctl('is-active', name_path.name, expected=(0, 3, 4))
        if active not in ('active', 'inactive', 'failed'):
            raise ValueError(f'goal unit has ambiguous activation state: {name_path.name}: {active}')
        after = ''.join(transformed).encode()
        edit = file_edit(path, after, moves)
        seen.add(path)
        units.append({'name': name_path.name, 'active': active == 'active', 'path': str(path),
                      'target': mapped(str(path), moves), 'digest': hashlib.sha256(after).hexdigest(), 'file': edit})
    return units


def unit_link_plan(home, units, moves):
    verified = {Path(unit['path']) for unit in units}
    directory = Path(os.environ.get('XDG_CONFIG_HOME', str(home / '.config'))) / 'systemd/user'
    links = []
    aliases = []
    if not directory.is_dir() or not verified:
        return links
    for base, directories, files in os.walk(directory, followlinks=False):
        for name in sorted(directories + files):
            path = Path(base) / name
            if not path.is_symlink():
                continue
            try:
                resolved = path.resolve(strict=False)
            except RuntimeError:
                continue
            if resolved not in verified:
                continue
            before = os.readlink(path)
            absolute = Path(before) if Path(before).is_absolute() else path.parent / before
            absolute = Path(os.path.normpath(absolute))
            target = mapped(str(absolute), moves)
            if target == str(absolute):
                if mapped(str(resolved), moves) != str(resolved):
                    aliases.append((path, absolute))
                continue
            if path.lstat().st_uid != os.getuid():
                raise ValueError(f'foreign systemd unit link: {path}')
            after = target if Path(before).is_absolute() else os.path.relpath(target, path.parent)
            links.append({'path': str(path), 'before': before, 'after': after})
    rebound = {Path(link['path']) for link in links}
    for path, target in aliases:
        visited = {path}
        while target not in rebound and target not in visited and target.is_symlink():
            visited.add(target)
            link = Path(os.readlink(target))
            target = Path(os.path.normpath(link if link.is_absolute() else target.parent / link))
        if target not in rebound:
            raise ValueError(f'goal unit uses an unmapped external symlink alias: {path}')
    return links


def proc_argv(pid):
    return [os.fsdecode(value) for value in Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0') if value]


def dashboard_plan(state_roots, cli, moves):
    result = []
    explicit = os.environ.get('PA2S_DASHBOARD_HOME') or os.environ.get('MRCALL_KIT_DASHBOARD_HOME')
    homes = {state / 'dashboard' for state in state_roots}
    if explicit:
        homes.add(Path(explicit))
    for dashboard in sorted(homes):
        if not (dashboard / 'server.json').exists():
            continue
        # Query the real installed dashboard CLI, with source-free status/stop.
        if not cli.is_file():
            raise ValueError('dashboard state exists but owned entrypoint is absent')
        probe = subprocess.run([sys.executable, '-B', str(cli), '--dashboard-home', str(dashboard), '--json', 'status'], capture_output=True, text=True, timeout=15)
        if probe.returncode:
            raise ValueError('cannot establish dashboard status: ' + probe.stderr.strip())
        data = json.loads(probe.stdout)
        if not data.get('running'):
            if data.get('stale') and not sys.platform.startswith('linux'):
                try:
                    os.kill(data['pid'], 0)
                except ProcessLookupError:
                    pass
                else:
                    raise ValueError('dashboard process identity cannot be verified on this platform')
            continue
        argv = proc_argv(data['pid'])
        if str(cli) not in argv or '--foreground' not in argv or 'start' not in argv:
            raise ValueError('cannot verify dashboard launcher ownership')
        def locate(flag):
            return [argv[i + 1] for i, word in enumerate(argv[:-1]) if word == flag]
        args = {'cli': str(cli), 'home': str(dashboard), 'port': data['port'], 'pid': data['pid'],
                'board': next(iter(locate('--board-home')), None), 'supervision': locate('--supervision-state-dir')}
        result.append({'old': args, 'new': {**args, 'cli': mapped(args['cli'], moves), 'home': mapped(args['home'], moves),
                                          'board': mapped(args['board'], moves), 'supervision': [mapped(v, moves) for v in args['supervision']]}})
    return result


def board_router_plan(state_roots, cli, moves):
    result = []
    explicit = (os.environ.get('PA2S_BOARD_HOME') or '').strip() or (os.environ.get('MRCALL_KIT_BOARD_HOME') or '').strip()
    homes = {state / 'board' for state in state_roots}
    if explicit:
        homes.add(Path(explicit))
    for board_dir in sorted(homes):
        if not (board_dir / 'router.json').exists():
            continue
        if not cli.is_file():
            raise ValueError('board router state exists but owned entrypoint is absent')
        probe = subprocess.run(
            [sys.executable, '-B', str(cli), '--board-home', str(board_dir), '--json', 'router', 'status'],
            capture_output=True, text=True, timeout=15,
        )
        if probe.returncode:
            raise ValueError('cannot establish board router status: ' + (probe.stderr.strip() or probe.stdout.strip()))
        payload = json.loads(probe.stdout)
        data = payload.get('result') if isinstance(payload, dict) and 'result' in payload else payload
        if not isinstance(data, dict) or not data.get('running'):
            if isinstance(data, dict) and data.get('stale') and not sys.platform.startswith('linux'):
                try:
                    os.kill(data['pid'], 0)
                except ProcessLookupError:
                    pass
                else:
                    raise ValueError('board router process identity cannot be verified on this platform')
            continue
        if sys.platform.startswith('linux'):
            argv = proc_argv(data['pid'])
            if str(cli) not in argv or 'router' not in argv or 'start' not in argv or '--foreground' not in argv:
                raise ValueError('cannot verify board router launcher ownership')
        args = {
            'cli': str(cli),
            'home': str(board_dir),
            'pid': data['pid'],
            'max_project_tokens': data.get('max_project_tokens'),
        }
        result.append({
            'old': args,
            'new': {**args, 'cli': mapped(args['cli'], moves), 'home': mapped(args['home'], moves)},
        })
    return result


def collect_state(home, moves, states):
    config = home / '.config/mrcall-ai-kit'
    state_roots = [Path(old) for old, _ in moves if Path(old) != config and
                   any((Path(old) / part).exists() for part in ('memory', 'board', 'supervision', 'ledger', 'goals', 'dashboard'))]
    states = set(states)
    db_roles = {}
    def add(path, role, root=None):
        path = Path(path)
        if not path.exists():
            return
        actual = path.resolve()
        info = owned_file(actual)
        identity = (info.st_dev, info.st_ino)
        if identity in db_roles:
            if db_roles[identity]['role'] != role:
                raise ValueError(f'conflicting database identities: {path}')
            return
        db_roles[identity] = {'old': str(actual), 'new': mapped(str(actual), moves), 'role': role,
                              'root': str(root) if root else None, 'identity': list(identity)}
    files = []
    goal_roots, runtimes = [], []
    for state in state_roots:
        memory = state / 'memory'
        catalog = memory / 'catalog.sqlite'
        add(catalog, 'catalog')
        if catalog.exists():
            with connect(catalog, True) as db:
                for table, fields in (('projects', ('db_path',)), ('pending_retirements', ('old_db_path', 'retired_db_path'))):
                    for field in fields:
                        if field in columns(db, table):
                            for path, in db.execute(f'SELECT {field} FROM {table}'):
                                if isinstance(path, str) and mapped(path, moves) != path:
                                    add(path, 'memory')
        for path in (memory / 'projects').glob('*.sqlite'):
            add(path, 'memory')
        add(state / 'board/board.sqlite3', 'board')
        add(state / 'board/router.sqlite3', 'board_router')
        ledger = state / 'ledger/ledger.sqlite3'
        add(ledger, 'ledger')
        if ledger.exists():
            with connect(ledger, True) as db:
                for table in ('messages', 'claims'):
                    if 'state_root' in columns(db, table):
                        states.update(Path(row[0]) for row in db.execute(f'SELECT DISTINCT state_root FROM {table}') if Path(row[0]).is_absolute())
        states.update(path.parent for path in state.rglob('state.sqlite3') if not archived_path(home, path, moves))
        states.update(child for child in state.iterdir() if child.is_symlink() and not archived_path(home, child, moves) and (child / 'state.sqlite3').is_file())
        goal = state / 'goals'
        if (goal / 'config.json').exists():
            goal_roots.append(goal)
            edit = goal_config(goal, moves)
            if edit: files.append(edit)
            add(goal / 'state/goals.sqlite3', 'goal', goal)
        private_runtime = state / 'supervision/runtime'
        if private_runtime.exists():
            runtimes.append(str(private_runtime))
            files.extend(runtime_edits(private_runtime, moves))
    for goal in sorted(unit_goal_roots(home, moves) - set(goal_roots)):
        goal_roots.append(goal)
        edit = goal_config(goal, moves)
        if edit:
            files.append(edit)
        add(goal / 'state/goals.sqlite3', 'goal', goal)
    for state in sorted(states):
        add(state / 'state.sqlite3', 'supervision')
    databases = list(db_roles.values())
    for entry in databases:
        with connect(entry['old'], True) as db:
            # Immutable SQLite inspection avoids creating WAL sidecars in dry-run.
            # The database header records persistent WAL mode even then.
            with Path(entry['old']).open('rb') as stream:
                header = stream.read(20)
            entry['mode'] = 'wal' if header[18:20] == b'\x02\x02' else db.execute('PRAGMA journal_mode').fetchone()[0]
            role = entry['role']
            rows = []
            if role == 'catalog':
                rows += row_edits(db, 'projects', 'root', ['db_path'], moves)
                rows += row_edits(db, 'pending_retirements', 'old_root', ['old_db_path', 'retired_db_path'], moves)
            elif role == 'ledger':
                rows += row_edits(db, 'messages', 'client_id', ['state_root'], moves)
                rows += row_edits(db, 'claims', 'session_id', ['state_root'], moves)
            elif role == 'supervision':
                rows += row_edits(db, 'meta', 'key', ['value'], moves, where=' WHERE key=?', args=('ledger_path',))
            elif role == 'goal':
                rows += acceptance_edits(db, Path(entry['root']), moves)
            elif role == 'board_router':
                rows += row_edits(db, 'presence', 'rowid', ['project_root', 'cwd'], moves)
                rows += row_edits(db, 'wait_leases', 'rowid', ['project_root'], moves)
                rows += row_edits(db, 'deliveries', 'delivery_id', ['project_root'], moves)
                rows += row_edits(db, 'submission_attempts', 'attempt_id', ['project_root'], moves)
            entry['edits'] = rows
    return {'databases': databases, 'files': files, 'state_roots': [str(path) for path in state_roots],
            'states': sorted({str(Path(entry['old']).parent) for entry in databases if entry['role'] == 'supervision'}),
            'runtimes': runtimes, 'goals': [str(path) for path in goal_roots]}


def preflight(home, moves):
    moves = [(str(old), str(new)) for old, new in moves]
    config = home / '.config/mrcall-ai-kit'
    cron_roots = set()
    cron = cron_plan(cron_read(), moves, config / 'supervision/cli.py', cron_roots)
    persistent = collect_state(home, moves, cron_roots)
    archives = opaque_archive_plan(home, moves, persistent['databases'])
    units = unit_plan(home, [Path(path) for path in persistent['goals']], moves)
    return {**persistent, 'home': str(home), 'moves': moves, 'config': str(config),
            'sources': owned_launcher_sources(config), 'cron_roots': sorted(map(str, cron_roots)),
            'cron': cron, 'dashboards': dashboard_plan([Path(path) for path in persistent['state_roots']], config / 'dashboard', moves),
            'board_routers': board_router_plan([Path(path) for path in persistent['state_roots']], config / 'board', moves),
            'units': units, 'unit_links': unit_link_plan(home, units, moves),
            'goal_sockets': goal_socket_plan(persistent['goals']), 'opaque_archives': archives}


def change_cron(before, after):
    current = cron_read()
    if current == after:
        return
    if current != before:
        raise ValueError('crontab changed during directory migration; preserved current cron')
    cron_write(after)


def dashboard_status(data):
    result = subprocess.run([sys.executable, '-B', data['cli'], '--dashboard-home', data['home'], '--json', 'status'], capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise ValueError('cannot establish dashboard status: ' + result.stderr.strip())
    return json.loads(result.stdout)


def dashboard_control(data, enabled):
    current = dashboard_status(data)
    if bool(current.get('running')) == enabled:
        if enabled:
            argv = proc_argv(current['pid'])
            options = lambda flag: [argv[i + 1] for i, word in enumerate(argv[:-1]) if word == flag]
            if (current.get('port') != data['port'] or data['cli'] not in argv or
                    options('--dashboard-home') != [data['home']] or
                    options('--board-home') != ([data['board']] if data['board'] else []) or
                    options('--supervision-state-dir') != data['supervision']):
                raise ValueError('dashboard launcher changed during migration')
        return
    if not enabled and data.get('pid') is not None and current.get('pid') != data['pid']:
        raise ValueError('dashboard process changed before migration suspension')
    args = [sys.executable, '-B', data['cli'], '--dashboard-home', data['home']]
    if enabled:
        args += ['--port', str(data['port'])]
        if data['board'] is not None:
            args += ['--board-home', data['board']]
        for path in data['supervision']:
            args += ['--supervision-state-dir', path]
        args += ['start']
    else:
        args += ['stop']
    # The dashboard startup command delivers its token normally, outside the journal.
    subprocess.run(args, timeout=20, check=True)


def board_router_status(data):
    result = subprocess.run(
        [sys.executable, '-B', data['cli'], '--board-home', data['home'], '--json', 'router', 'status'],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode:
        raise ValueError('cannot establish board router status: ' + (result.stderr.strip() or result.stdout.strip()))
    payload = json.loads(result.stdout)
    return payload.get('result') if isinstance(payload, dict) and 'result' in payload else payload


def board_router_control(data, enabled):
    current = board_router_status(data)
    if bool(current.get('running')) == enabled:
        if enabled and sys.platform.startswith('linux'):
            argv = proc_argv(current['pid'])
            options = lambda flag: [argv[i + 1] for i, word in enumerate(argv[:-1]) if word == flag]
            if data['cli'] not in argv or options('--board-home') != [data['home']]:
                raise ValueError('board router launcher changed during migration')
        return
    if not enabled and data.get('pid') is not None and current.get('pid') != data['pid']:
        raise ValueError('board router process changed before migration suspension')
    args = [sys.executable, '-B', data['cli'], '--board-home', data['home'], 'router']
    if enabled:
        args.append('start')
        if data.get('max_project_tokens') is not None:
            args += ['--max-project-tokens', str(data['max_project_tokens'])]
    else:
        args.append('stop')
    subprocess.run(args, timeout=20, check=True)


def service_control(name, active, reload=False):
    if reload:
        systemctl('daemon-reload')
    status = systemctl('is-active', name, expected=(0, 3, 4))
    if status not in ('active', 'inactive', 'failed'):
        raise ValueError(f'goal service state is ambiguous: {name}: {status}')
    if (status == 'active') != active:
        systemctl('start' if active else 'stop', name)
        status = systemctl('is-active', name, expected=(0, 3, 4))
        if (status == 'active') != active:
            raise ValueError(f'goal service failed to change state: {name}')


def resume_service(unit):
    target = Path(unit['target'])
    if hashlib.sha256(target.read_bytes()).hexdigest() != unit['digest']:
        raise ValueError(f'goal unit configuration changed before restart: {target}')
    if not unit['active'] and systemctl('is-active', unit['name'], expected=(0, 3, 4)) == 'active':
        raise ValueError(f'previously dormant goal service started during migration: {unit["name"]}')
    service_control(unit['name'], unit['active'], reload=True)


def suspend(plan, journal):
    cron = plan['cron']
    if cron:
        journal.step('state-cron', {'before': cron['old'], 'after': cron['middle']},
                     lambda: change_cron(cron['old'], cron['middle']))
    for dash in plan['dashboards']:
        data = dash['old']
        current = dashboard_status(data)
        if not current.get('running') or current.get('pid') != data['pid']:
            raise ValueError('dashboard process changed after migration preflight')
        journal.step('state-dashboard', {'args': data, 'before': True, 'after': False},
                     lambda: dashboard_control(data, False))
    for br in plan.get('board_routers', []):
        data = br['old']
        current = board_router_status(data)
        if not current.get('running') or current.get('pid') != data['pid']:
            raise ValueError('board router process changed after migration preflight')
        journal.step('state-board-router', {'args': data, 'before': True, 'after': False},
                     lambda: board_router_control(data, False))
    for unit in plan['units']:
        observed = systemctl('is-active', unit['name'], expected=(0, 3, 4))
        if observed not in ('active', 'inactive', 'failed') or (observed == 'active') != unit['active']:
            raise ValueError(f'goal service changed after migration preflight: {unit["name"]}')
        journal.step('state-service', {'name': unit['name'], 'before': unit['active'], 'after': False},
                     lambda: service_control(unit['name'], False))


@contextlib.contextmanager
def tick_fence(plan):
    with contextlib.ExitStack() as stack:
        stack.enter_context(archive_fence(plan))
        seen = set()
        for root in plan['states']:
            path = Path(root).resolve() / 'tick.lock'
            if path in seen:
                continue
            seen.add(path)
            if not path.parent.is_dir():
                continue
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            stack.callback(os.close, fd)
            owned_file(path)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(f'supervision tick is active: {path.parent}') from None
        for root in plan['goals']:
            path = Path(root) / 'state/service.lock'
            if not os.path.lexists(path):
                if os.path.lexists(Path(root) / 'control.sock'):
                    raise ValueError(f'goal service lock is absent for existing socket: {path}')
                continue
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            info = owned_file(path)
            if stat.S_IMODE(info.st_mode) & 0o077 or not os.path.samestat(info, os.fstat(fd)):
                raise ValueError(f'unsafe goal service lock: {path}')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError(f'goal service is still active: {root}') from None
        yield


def owned_launcher_sources(config):
    manifest = config / 'installed.tsv'
    if not manifest.is_file():
        return []
    latest = {}
    for line in manifest.read_text().splitlines():
        fields = line.split('\t')
        if len(fields) >= 4:
            latest[fields[2]] = fields[1], fields[3]
    sources = set()
    for destination, (mode, source) in latest.items():
        path = Path(destination)
        if mode == 'symlink' and path.is_symlink() and os.readlink(path) == source:
            resolved = path.resolve()
            if resolved.exists():
                sources.add(str(resolved))
    return sorted(sources)


def active_processes(plan):
    roots = [Path(old) for old, _ in plan['moves']]
    sources = [Path(value) for value in plan.get('sources', [])]
    if not sys.platform.startswith('linux'):
        result = subprocess.run(['ps', '-axo', 'uid=,pid=,command='], text=True, capture_output=True, check=True)
        active = []
        for line in result.stdout.splitlines():
            uid, pid, command = line.strip().split(None, 2)
            if int(uid) == os.getuid() and int(pid) != os.getpid() and any(str(root) + '/' in command for root in roots + sources):
                active.append(pid)
        return active
    active = []
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal() or int(proc.name) == os.getpid():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            argv = proc_argv(proc.name)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        # Script/launcher arguments pointing at owned move roots may still be
        # draining. A shell cwd alone is not a writer identity.
        for argument in argv[:5]:
            path = Path(argument)
            if path.is_absolute() and (any(root in path.parents for root in roots) or
                                       any(path == source or source in path.parents for source in sources)):
                active.append(proc.name)
                break
    return active


def wait_for_writers(plan):
    deadline = time.monotonic() + 5
    while True:
        pids = active_processes(plan)
        if not pids:
            return
        if time.monotonic() >= deadline:
            raise ValueError('kit processes have not drained: ' + ', '.join(pids))
        time.sleep(0.1)


def current_mode(path):
    with connect(path) as db:
        return db.execute('PRAGMA journal_mode').fetchone()[0]


def change_mode(path, before, after):
    if before not in ('delete', 'wal', 'truncate', 'persist', 'memory', 'off') or after not in ('delete', 'wal', 'truncate', 'persist', 'memory', 'off'):
        raise ValueError(f'unrecognized SQLite journal mode: {before}/{after}')
    with connect(path) as db:
        mode = db.execute('PRAGMA journal_mode').fetchone()[0]
        if mode == after:
            return
        if mode != before:
            raise ValueError(f'journal mode changed during migration: {path}')
        if db.execute('PRAGMA journal_mode=' + after).fetchone()[0] != after:
            raise ValueError(f'cannot restore journal mode on {path}')


def drain(entry):
    path = Path(entry['old'])
    info = owned_file(path)
    if [info.st_dev, info.st_ino] != entry['identity']:
        raise ValueError(f'database identity changed before relocation: {path}')
    with connect(path) as db:
        actual = db.execute('PRAGMA journal_mode').fetchone()[0]
        if actual != entry['mode']:
            raise ValueError(f'journal mode changed before relocation: {path}')
        checkpoint = db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        if checkpoint is None or checkpoint[0] != 0 or checkpoint[1] > 0 and checkpoint[2] < checkpoint[1]:
            raise ValueError(f'SQLite database busy: {path}')
        if db.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
            raise ValueError(f'cannot leave WAL mode: {path}')
        db.execute('BEGIN EXCLUSIVE')
        db.rollback()
    if any(Path(str(path) + suffix).exists() for suffix in ('-wal', '-journal')):
        raise ValueError(f'active SQLite journal remains: {path}')
    shm = Path(str(path) + '-shm')
    if shm.exists():
        owned_file(shm)
        shm.unlink()


def frozen_projection(persistent):
    databases = {}
    for entry in persistent['databases']:
        edits = [{k: v for k, v in edit.items() if k != 'audit'} for edit in entry['edits']]
        databases[entry['old']] = {'identity': entry['identity'], 'new': entry['new'], 'role': entry['role'],
                                   'root': entry['root'], 'edits': sorted(edits, key=encode)}
    return {'databases': databases, 'files': sorted(persistent['files'], key=encode),
            'states': sorted(persistent['states']), 'goals': sorted(persistent['goals']),
            'runtimes': sorted(persistent['runtimes'])}


def verify_frozen_state(plan):
    home = Path(plan['home'])
    observed = collect_state(home, plan['moves'], map(Path, plan['cron_roots']))
    if any(entry['mode'] != 'delete' for entry in observed['databases']) or frozen_projection(observed) != frozen_projection(plan):
        raise ValueError('persistent state changed after preflight; retry the directory migration')
    units = unit_plan(home, [Path(path) for path in observed['goals']], plan['moves'])
    if any(unit['active'] for unit in units):
        raise ValueError('local goal service restarted during migration')
    def projection(items):
        return sorted(({k: v for k, v in item.items() if k != 'active'} for item in items), key=encode)
    if projection(units) != projection(plan['units']) or sorted(unit_link_plan(home, units, plan['moves']), key=encode) != sorted(plan['unit_links'], key=encode):
        raise ValueError('systemd unit configuration changed after preflight; retry the directory migration')


def quiesce(plan, journal):
    wait_for_writers(plan)
    verify_goal_sockets(plan)
    for entry in plan['databases']:
        journal.step('state-mode', {'path': entry['old'], 'before': entry['mode'], 'after': 'delete'},
                     lambda: drain(entry))
    tracked = {Path(item['old']) for item in plan['databases']}
    opaque = {Path(entry['path']) for group in plan['opaque_archives'] for entry in group['files']}
    for root, _ in plan['moves']:
        if not Path(root).exists():
            continue
        for suffix in ('-wal', '-shm', '-journal'):
            for sidecar in Path(root).rglob('*' + suffix):
                database = Path(str(sidecar)[:-len(suffix)]).resolve()
                if database not in tracked and sidecar not in opaque:
                    raise ValueError(f'unexplained SQLite sidecar in moved root: {sidecar}')
    verify_frozen_state(plan)
    verify_goal_sockets(plan)


def apply_rows(path, edits, forward):
    if not edits:
        return
    with connect(path) as db:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN EXCLUSIVE')
        try:
            for edit in edits:
                table, key, field, identity = (edit[k] for k in ('table', 'key', 'field', 'id'))
                # Identifiers come only from the fixed schema mappings above.
                old, new = (edit['old'], edit['new']) if forward else (edit['new'], edit['old'])
                row = db.execute(f'SELECT {field} FROM {table} WHERE {key}=?', (identity,)).fetchone()
                if not row or row[0] not in (old, new):
                    raise ValueError(f'structured state changed during relocation: {path}:{table}.{field}')
                if row[0] == old:
                    db.execute(f'UPDATE {table} SET {field}=? WHERE {key}=?', (new, identity))
                if 'audit' in edit:
                    payload = edit['audit']
                    if forward:
                        if not db.execute("SELECT 1 FROM audit WHERE goal_id=? AND event='path-migration' AND payload=?", (identity, payload)).fetchone():
                            db.execute('INSERT INTO audit(goal_id,timestamp,event,payload) VALUES(?,?,?,?)',
                                       (identity, datetime.datetime.now(datetime.timezone.utc).isoformat(), 'path-migration', payload))
                    else:
                        db.execute("DELETE FROM audit WHERE goal_id=? AND event='path-migration' AND payload=?", (identity, payload))
            if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise ValueError(f'SQLite integrity check failed: {path}')
            db.commit()
        except BaseException:
            db.rollback()
            raise


def update_file(edit, journal):
    path = Path(edit['target'])
    body = path.read_bytes()
    old, new = bytes.fromhex(edit['old']), bytes.fromhex(edit['new'])
    if body == new:
        return
    if body != old:
        raise ValueError(f'state configuration changed during relocation: {path}')
    journal.replace_file(path, new, edit['mode'])


def apply(plan, journal):
    for entry in plan['databases']:
        path = entry['new']
        info = owned_file(path)
        if [info.st_dev, info.st_ino] != entry['identity']:
            raise ValueError(f'database identity changed across relocation: {path}')
        if entry['edits']:
            journal.step('state-rows', {'path': path, 'edits': entry['edits']},
                         lambda: apply_rows(path, entry['edits'], True))
        else:
            with connect(path) as db:
                if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                    raise ValueError(f'SQLite integrity check failed: {path}')
    for edit in plan['files']:
        update_file(edit, journal)
    for unit in plan['units']:
        if unit['file']:
            update_file(unit['file'], journal)
    for link in plan['unit_links']:
        path = Path(link['path'])
        if not path.is_symlink() or os.readlink(path) != link['before']:
            raise ValueError(f'systemd unit link changed during relocation: {path}')
        journal.replace_link(path, link['after'])


def prepare(plan, journal, fenced_config=None):
    verify_moved_archives(plan, fenced_config)
    for path in plan['runtimes']:
        runtime.python_interpreter(Path(mapped(path, plan['moves'])))
    fenced = [(mapped(plan['config'], plan['moves']), str(fenced_config))] if fenced_config is not None else None
    for entry in plan['databases']:
        if entry['role'] == 'goal':
            for edit in entry['edits']:
                goal = json.loads(edit['new'])
                check_bundle(goal['acceptance'], Path(mapped(entry['root'], plan['moves'])), fenced=fenced,
                             verify_bundle=edit['bundle_moved'], executable_fields=edit['relocated_executables'])
    for entry in plan['databases']:
        if entry['mode'] != 'delete':
            journal.step('state-mode', {'path': entry['new'], 'before': 'delete', 'after': entry['mode']},
                         lambda: change_mode(entry['new'], 'delete', entry['mode']))


def finish(plan, journal):
    for link in plan['unit_links']:
        path = Path(link['path'])
        if not path.is_symlink() or os.readlink(path) != link['after']:
            raise ValueError(f'systemd unit link changed before restart: {path}')
    for unit in plan['units']:
        journal.step('state-service', {'name': unit['name'], 'before': False, 'after': unit['active']},
                     lambda: resume_service(unit))
    for dash in plan['dashboards']:
        data = dash['new']
        journal.step('state-dashboard', {'args': data, 'before': False, 'after': True},
                     lambda: dashboard_control(data, True))
    for br in plan.get('board_routers', []):
        data = br['new']
        journal.step('state-board-router', {'args': data, 'before': False, 'after': True},
                     lambda: board_router_control(data, True))
    cron = plan['cron']
    if cron:
        journal.step('state-cron', {'before': cron['middle'], 'after': cron['new']},
                     lambda: change_cron(cron['middle'], cron['new']))


def undo(kind, data):
    if kind == 'state-cron':
        change_cron(data['after'], data['before'])
    elif kind == 'state-service':
        service_control(data['name'], data['before'], reload=True)
    elif kind == 'state-dashboard':
        dashboard_control(data['args'], data['before'])
    elif kind == 'state-board-router':
        board_router_control(data['args'], data['before'])
    elif kind == 'state-mode':
        change_mode(data['path'], data['after'], data['before'])
    elif kind == 'state-rows':
        apply_rows(data['path'], data['edits'], False)
    else:
        raise ValueError(f'unrecognized persistent-state journal operation: {kind}')
