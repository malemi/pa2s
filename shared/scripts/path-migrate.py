#!/usr/bin/env python3
"""Relocate a previous installation's default roots and owned registrations."""
from __future__ import annotations

import argparse
import base64
import contextlib
import ctypes
import datetime
import fcntl
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

SOURCE = Path(__file__).resolve().parents[2]
HOME = Path.home()
OLD_CONFIG = HOME / '.config/mrcall-ai-kit'
NEW_CONFIG = HOME / '.config/pa2s'
JOURNAL_DIR = OLD_CONFIG.parent / '.pa2s-migration'
LOCK = OLD_CONFIG.parent / '.pa2s-migration.lock'
LEGACY_NAME = 'mrcall-ai-kit'
NEW_NAME = 'pa2s'

# Install dependencies before their importers, including the shared cron helper
# which was first shipped with v9.25.0 and gained name migration later.
SUPERVISION_CRON_DEPENDENCIES = ('supervision/cron_lock.py',)
SUPERVISION_RETAINED_GROUP = ('supervision/store.py', *SUPERVISION_CRON_DEPENDENCIES,
                              'supervision/control.py', 'supervision/cron.py', 'supervision/cli.py')

# Exact published Codex lead blocks under the predecessor marker. Hash the
# managed bytes through the end marker (excluding the final newline), as the
# roster does. Keep the fingerprints in the archive itself: a downloaded
# installer has no Git history, and a symlinked template may already expose
# the new block while its global AGENTS.md still contains the old one.
CODEX_PREDECESSOR_BLOCK_DIGESTS = frozenset({
    '73d010c17c8fa319a3f3ae8c89ffb58d65c4862b37dd72c9ff10c95ae10c7d71',  # v9.0.0–v9.2.0
    '4170b269d494d9b37b738c096a50baeac828e791f4712d5f40031de9a5aa109a',  # v9.3.0
    'c99f7fdbdf57f68ab0a6b8f4ac66dbbae82b81bad5f5343092697eea68c3888b',  # v9.3.1–v9.6.0
    'de897d8df31bf6a6a77d1ae5c5bbae87a617b4da2e608a66f998be3446dca50c',  # v9.7.0–v9.27.1
})


class Refusal(RuntimeError):
    pass


def exists(path: Path) -> bool:
    return os.path.lexists(path)


def owned_path(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    if info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode):
        raise Refusal(f'foreign or symlinked path: {path}')
    if directory and not stat.S_ISDIR(info.st_mode):
        raise Refusal(f'expected a directory: {path}')
    return info


def safe_parent(path: Path) -> None:
    for component in (path.parent, *path.parent.parents):
        if component.is_symlink():
            raise Refusal(f'symlinked parent: {component}')


def real_owned_file(path: Path) -> Path:
    target = path.resolve(strict=True)
    info = owned_path(target)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Refusal(f'expected a regular file: {target}')
    return target


def root_pairs() -> list[tuple[Path, Path]]:
    paths = [(OLD_CONFIG, NEW_CONFIG)]
    for var, default in [('XDG_STATE_HOME', HOME / '.local/state'), ('XDG_DATA_HOME', HOME / '.local/share')]:
        base = Path(os.environ.get(var) or default).expanduser().absolute()
        paths.append((base / LEGACY_NAME, base / NEW_NAME))
    return paths


def move_map(path: Path, moves: list[tuple[Path, Path]]) -> Path:
    for before, after in moves:
        if path.is_relative_to(before):
            return after / path.relative_to(before)
    return path


def map_text(value: str, moves: list[tuple[Path, Path]]) -> str:
    if value and Path(value).is_absolute():
        mapped = move_map(Path(value), moves)
        if mapped != Path(value):
            return str(mapped)
    return value


def sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def identity(path: Path) -> list[int] | None:
    if not exists(path):
        return None
    info = path.lstat()
    return [info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)]


def atomic_rename(src: Path, dst: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith('linux') and hasattr(libc, 'renameat2'):
        result = libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1)
    elif sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        result = libc.renamex_np(os.fsencode(src), os.fsencode(dst), 4)
    else:
        raise Refusal('atomic no-clobber rename is unavailable on this system')
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(dst))
    sync_dir(src.parent)
    if dst.parent != src.parent:
        sync_dir(dst.parent)


def file_state(path: Path) -> dict | None:
    if not exists(path):
        return None
    info = owned_path(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Refusal(f'expected a regular non-hardlinked file: {path}')
    return {'contents': base64.b64encode(path.read_bytes()).decode('ascii'), 'mode': stat.S_IMODE(info.st_mode)}


def write_state(path: Path, value: dict | None) -> None:
    if value is None:
        path.unlink()
        sync_dir(path.parent)
        return
    fd, filename = tempfile.mkstemp(prefix='.pa2s-migrate-', dir=path.parent)
    temporary = Path(filename)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(base64.b64decode(value['contents']))
            os.fchmod(stream.fileno(), value['mode'])
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_dir(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def write_link(path: Path, target: str) -> None:
    temporary = path.with_name('.pa2s-link-' + uuid.uuid4().hex)
    try:
        temporary.symlink_to(target)
        os.replace(temporary, path)
        sync_dir(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def item_digest(root: Path) -> str:
    items = [root]
    if root.is_dir() and not root.is_symlink():
        for base, directories, files in os.walk(root, followlinks=False):
            directories[:] = [name for name in directories if name != '__pycache__']
            items.extend(Path(base) / name for name in directories + files)
    records = []
    for item in sorted(items):
        mode = item.lstat().st_mode
        payload = os.readlink(item) if item.is_symlink() else hashlib.sha256(item.read_bytes()).hexdigest() if item.is_file() else ''
        records.append([str(item.relative_to(root)), stat.S_IFMT(mode), stat.S_IMODE(mode), payload])
    return hashlib.sha256(json.dumps(records, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def fsync_tree(path: Path) -> None:
    if path.is_symlink():
        return
    if path.is_dir():
        for child in path.iterdir():
            fsync_tree(child)
        sync_dir(path)
    elif path.is_file():
        with path.open('rb') as handle:
            os.fsync(handle.fileno())


class Journal:
    def __init__(self, path: Path, state, *, create: bool):
        self.path = path
        self.file = path / 'journal.json'
        self.state = state
        self.forward_index = 0
        if create:
            path.mkdir(mode=0o700)
            sync_dir(path.parent)
            self.document = {'version': 1, 'state': 'applying', 'steps': []}
            self.save()
        else:
            owned_path(path, directory=True)
            self.document = json.loads(self.file.read_text())
            if self.document.get('version') != 1 or self.document.get('state') not in ('applying', 'forward', 'committed'):
                raise Refusal('invalid migration journal')

    def save(self) -> None:
        value = {'contents': base64.b64encode(json.dumps(self.document, ensure_ascii=True, indent=2).encode()).decode(), 'mode': 0o600}
        write_state(self.file, value)

    def step(self, kind: str, data: dict, mutate) -> None:
        entry = {'kind': kind, 'data': data}
        if self.document['state'] == 'forward':
            steps = self.document['forward_steps']
            index = self.forward_index
            self.forward_index += 1
            if index < len(steps):
                recorded = steps[index]
                if recorded['kind'] != kind or recorded['data'] != data:
                    raise Refusal('forward migration steps changed; use the version that started the migration')
                if recorded['completed']:
                    return
                entry = recorded
            else:
                entry['completed'] = False
                steps.append(entry)
                self.save()
        elif self.document['state'] == 'applying':
            self.document['steps'].append(entry)
            self.save()
        else:
            raise Refusal('migration journal is not accepting changes')
        mutate()
        crash = os.environ.get('PA2S_MIGRATION_TEST_CRASH_AFTER')
        if crash and (crash == kind or crash == data.get('src')):
            os._exit(88)
        if self.document['state'] == 'forward':
            entry['completed'] = True
            self.save()

    def begin_forward(self, moves, state_plan, fence: Path | None) -> None:
        config = None if fence is None else {'src': str(fence), 'dst': str(NEW_CONFIG), 'identity': identity(fence)}
        self.document['forward'] = {'moves': [(str(old), str(new)) for old, new in moves], 'state': state_plan, 'config': config}
        self.document['forward_steps'] = []
        self.document['state'] = 'forward'
        self.save()

    def resume_forward(self) -> None:
        self.forward_index = 0
        plan = self.document['forward']
        if config := plan['config']:
            src, dst = Path(config['src']), Path(config['dst'])
            def publish():
                if identity(dst) == config['identity'] and not exists(src):
                    return
                if identity(src) != config['identity'] or exists(dst):
                    raise Refusal(f'forward configuration publication conflicts at {src} or {dst}')
                atomic_rename(src, dst)
            self.step('publish-config', config, publish)
        self.state.finish(plan['state'], self)
        if self.forward_index != len(self.document['forward_steps']):
            raise Refusal('forward migration did not consume every recorded step')
        moves = plan['moves']
        self.commit()
        if any(exists(Path(old)) or not exists(Path(new)) for old, new in moves):
            raise Refusal('a process changed a root after the migration committed; relocated data remains at the new paths')
        print('PA²S installed-path migration committed')

    def rename(self, src: Path, dst: Path) -> None:
        original = identity(src)
        if original is None or exists(dst):
            raise Refusal(f'cannot move {src} to occupied or unavailable {dst}')
        self.step('rename', {'src': str(src), 'dst': str(dst), 'identity': original}, lambda: atomic_rename(src, dst))

    def replace_file(self, path: Path, data: bytes, mode: int | None = None) -> None:
        before = file_state(path)
        value = {'contents': base64.b64encode(data).decode('ascii'), 'mode': mode if mode is not None else before['mode'] if before is not None else 0o600}
        if before == value:
            return
        self.step('file', {'path': str(path), 'before': before, 'after': value}, lambda: write_state(path, value))

    def replace_link(self, path: Path, target: str) -> None:
        before = os.readlink(path)
        if before == target:
            return
        self.step('link', {'path': str(path), 'before': before, 'after': target}, lambda: write_link(path, target))

    def remove_empty_dir(self, path: Path) -> None:
        mode = stat.S_IMODE(owned_path(path, directory=True).st_mode)
        self.step('empty-dir', {'path': str(path), 'mode': mode}, lambda: (path.rmdir(), sync_dir(path.parent)))

    def replace_asset(self, path: Path, source: Path, mode: str, *, create: bool = False) -> None:
        staged = self.path / ('asset-new-' + uuid.uuid4().hex)
        original = self.path / ('asset-old-' + uuid.uuid4().hex)
        if mode == 'symlink':
            staged.symlink_to(source, target_is_directory=source.is_dir())
        elif source.is_dir():
            shutil.copytree(source, staged, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
        else:
            shutil.copy2(source, staged)
        fsync_tree(staged)
        sync_dir(self.path)
        if not create:
            self.rename(path, original)
        self.rename(staged, path)

    def undo(self, kind: str, data: dict) -> None:
        if kind == 'rename':
            src, dst = Path(data['src']), Path(data['dst'])
            original = data['identity']
            if identity(src) == original and identity(dst) is None:
                return
            if identity(src) is None and identity(dst) == original:
                atomic_rename(dst, src)
                return
            raise Refusal(f'rename recovery conflicts at {src} or {dst}')
        if kind == 'file':
            path = Path(data['path'])
            current = file_state(path)
            if current == data['before']:
                return
            if current != data['after']:
                raise Refusal(f'file recovery conflicts at {path}')
            write_state(path, data['before'])
        elif kind == 'link':
            path = Path(data['path'])
            current = os.readlink(path)
            if current == data['before']:
                return
            if current != data['after']:
                raise Refusal(f'link recovery conflicts at {path}')
            write_link(path, data['before'])
        elif kind == 'empty-dir':
            path = Path(data['path'])
            if not exists(path):
                path.mkdir(mode=data['mode'])
                sync_dir(path.parent)
            elif any(path.iterdir()) or stat.S_IMODE(owned_path(path, directory=True).st_mode) != data['mode']:
                raise Refusal(f'directory recovery conflicts at {path}')
        elif kind.startswith('state-'):
            self.state.undo(kind, data)
        else:
            raise Refusal(f'unknown journal operation: {kind}')

    def cleanup(self) -> None:
        for child in self.path.iterdir():
            if child == self.file:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        self.file.unlink()
        sync_dir(self.path)
        self.path.rmdir()
        sync_dir(self.path.parent)

    def rollback(self) -> None:
        if self.document['state'] != 'applying':
            raise Refusal('migration is committed forward; rollback is refused')
        while self.document['steps']:
            step = self.document['steps'][-1]
            self.undo(step['kind'], step['data'])
            self.document['steps'].pop()
            self.save()
        self.cleanup()

    def commit(self) -> None:
        self.document['state'] = 'committed'
        self.save()
        self.cleanup()


@contextlib.contextmanager
def migration_lock():
    safe_parent(LOCK)
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        owned_path(LOCK)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refusal('another PA²S directory migration is in progress') from exc
        yield
    finally:
        os.close(fd)


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def state_module():
    path = SOURCE / 'shared/supervision/path_migration_state.py'
    sys.path.insert(0, str(path.parent))
    return load_module('path_migration_state', path)


def inventory(budget: str) -> dict[Path, Path]:
    env = dict(os.environ, PA2S_INVENTORY_BUDGET=budget, PYTHONDONTWRITEBYTECODE='1')
    output = subprocess.run(['bash', str(SOURCE / 'install.sh'), '--environment', 'all', '--features', 'all', '--mode', 'copy', '--on-exist', 'overwrite', '--yes', '--path-inventory'], env=env, text=True, capture_output=True, check=True).stdout
    entries = {NEW_CONFIG / 'completion-check/completion_check.py': SOURCE / 'shared/scripts/completion_check.py',
               NEW_CONFIG / 'auto-av/opencode-v2': SOURCE / 'opencode/plugins/auto-av-v2'}
    for line in output.splitlines():
        if line.startswith('PA2S-INVENTORY\t'):
            _, source, dest = line.split('\t')
            entries[Path(dest)] = Path(source)
    if not entries:
        raise Refusal('installer inventory was empty')
    return entries


def read_manifest(path: Path) -> tuple[list[list[str]], dict[Path, list[str]]]:
    owned_path(path)
    rows = []
    latest = {}
    for line in path.read_text().splitlines(keepends=True):
        raw = line.rstrip('\n')
        fields = raw.split('\t')
        if len(fields) not in (4, 5, 6) or fields[1] not in ('copy', 'symlink', 'retired') or not Path(fields[2]).is_absolute():
            raise Refusal(f'unsupported install manifest row at {path}:{len(rows)+1}')
        for value in fields[3:5]:
            if value and not Path(value).is_absolute():
                raise Refusal('manifest contains a relative source or backup path')
        rows.append(fields)
        latest[Path(fields[2])] = fields
    return rows, latest


def unchanged(path: Path, entry: list[str]) -> bool:
    if entry[1] == 'symlink':
        return path.is_symlink() and os.readlink(path) == entry[3]
    if entry[1] == 'copy':
        return exists(path) and not path.is_symlink() and len(entry) == 6 and bool(entry[5]) and item_digest(path) == entry[5]
    return False


def brand_token(token):
    """Canonical counterpart of a predecessor identifier in shipped text."""
    token = token.lower()
    for prefix in ('mrcall_ai_kit_', 'mrcall_kit_', 'mrcall_', 'ai_kit_'):
        if token.startswith(prefix):
            return 'pa2s_' + token[len(prefix):]
    for prefix in ('mrcall-ai-kit', 'mrcall-kit', 'mrcall', 'ai-kit', 'aikit'):
        if token.startswith(prefix):
            return 'pa2s' + token[len(prefix):]
    return 'pa2s'


def brand_changes(installed: Path, source: Path) -> bool:
    """Detect actual predecessor-name changes in the corresponding shipped asset."""
    if installed.is_dir() != source.is_dir():
        return False
    if installed.is_dir():
        pairs = ((item, source / item.relative_to(installed)) for item in installed.rglob('*')
                 if item.is_file() and not item.is_symlink() and '__pycache__' not in item.parts)
    else:
        pairs = [(installed, source)]
    for before, after in pairs:
        try:
            old = before.read_text(encoding='utf-8').lower()
            new = after.read_text(encoding='utf-8').lower() if after.is_file() else ''
        except (UnicodeError, OSError):
            continue
        if old == new:
            continue
        tokens = set(re.findall(r'(?:mrcall|ai[-_]?kit)[a-z0-9_-]*', old))
        if any(old.count(token) > new.count(token) or
               new.count(brand_token(token)) > old.count(brand_token(token)) for token in tokens):
            return True
    return False


def retained_brand_inventory(budget: str, *, supervision_selected: bool = False):
    """Refresh installed name changes and their verified required companions.

    Reuse the full installer inventory and manifest ownership rules; unlike a
    layout move, absent and unrelated unselected features remain untouched.
    """
    manifest = NEW_CONFIG / 'installed.tsv'
    if not manifest.is_file():
        return
    _, latest = read_manifest(manifest)
    valid_budget = budget in ('low', 'medium', 'high')
    sources = inventory(budget if valid_budget else 'medium')
    if not valid_budget:
        print(f'  retain budgeted client agents: unknown budget in {NEW_CONFIG / "budget"}', file=sys.stderr)
    containers = {path for path, entry in latest.items() if entry[1] != 'retired' and path.is_dir()}
    retained = {}
    supervision = NEW_CONFIG / 'supervision'
    group = tuple(NEW_CONFIG / name for name in SUPERVISION_RETAINED_GROUP)
    group_brand_change = False
    for path, entry in latest.items():
        source = sources.get(path)
        if entry[1] == 'retired' or source is None or not exists(path) or not source.exists():
            continue
        if not valid_budget and path.parent in (HOME / '.claude/agents', HOME / '.config/opencode/agents'):
            continue
        if any(path != container and path.is_relative_to(container) for container in containers):
            continue
        if path.lstat().st_uid != os.getuid() or (path.is_symlink() and not unchanged(path, entry)):
            print(f'  retain {path}: installed ownership changed; inspect it for predecessor names', file=sys.stderr)
            continue
        if not brand_changes(path, source):
            continue
        if path in group:
            group_brand_change = True
        if not unchanged(path, entry):
            print(f'  retain {path}: locally modified or unverifiable ownership; predecessor names require reconciliation', file=sys.stderr)
            continue
        retained[path] = (source, entry[1])

    # The current control imports the resolver from store, cron imports the
    # environment renamer from cron_lock, and cli must load installed siblings.
    # Detect a partly completed resolver refresh as well as a predecessor rename.
    refresh_group = False
    installed_group = any(path in latest and latest[path][1] != 'retired' for path in group)
    if not supervision_selected and installed_group:
        unavailable = []
        current_bytes = {}
        for path in group:
            entry = latest.get(path)
            source = sources.get(path)
            if (not entry or not path.is_file() or path.lstat().st_uid != os.getuid()
                    or not unchanged(path, entry) or source is None or not source.is_file()):
                unavailable.append(path)
            else:
                current_bytes[path] = path.read_bytes() == source.read_bytes()
        resolver_current = any(current_bytes.get(supervision / name) for name in ('store.py', 'control.py'))
        interrupted = resolver_current and not all(current_bytes.values())
        if group_brand_change or interrupted:
            if unavailable:
                for path in list(retained):
                    if path.is_relative_to(supervision) or retained[path][0] in (
                            SOURCE / 'claude/skills/supervisor', SOURCE / 'codex/skills/supervisor'):
                        del retained[path]
                for path in unavailable:
                    print(f'  retain supervision: required companion {path} is missing, changed, or unverifiable; '
                          'reinstall supervision with --on-exist backup or overwrite after resolving ownership.', file=sys.stderr)
                print('PA2S-RETAINED-SUPERVISION-HELD')
            else:
                retained = {path: (sources[path], latest[path][1]) for path in group} | retained
                refresh_group = True
    for path, (source, mode) in retained.items():
        kind = 'PA2S-RETAINED-SUPERVISION' if refresh_group and path in group else 'PA2S-RETAINED'
        print(f'{kind}\t{source}\t{path}\t{mode}')
    roster = load_module('pa2s_current_roster', SOURCE / 'codex/scripts/agent-roster.py')
    for runtime, target in (('codex', HOME / '.codex/AGENTS.md'), ('agy', HOME / '.gemini/config/AGENTS.md')):
        if not target.is_file():
            continue
        current = target.read_text(encoding='utf-8')
        start, end = roster.markers(f'{runtime}-agents', 'mrcall-ai-kit')
        if start not in current:
            continue
        try:
            roster.validate_all_markers(current)
            block = start + current.split(start, 1)[1].split(end, 1)[0] + end
        except ValueError as error:
            print(f'  retain {target}: {error}', file=sys.stderr)
            continue
        template = NEW_CONFIG / f'{runtime}-AGENTS.block.md'
        roster_path = NEW_CONFIG / f'{runtime}-agent-roster.py'
        known = template in latest and roster_path in latest and unchanged(template, latest[template]) and unchanged(roster_path, latest[roster_path])
        if not known:
            print(f'  retain {target}: prior template or roster ownership cannot be established', file=sys.stderr)
            continue
        if runtime == 'agy':
            digest = NEW_CONFIG / 'agy-AGENTS.block.sha256'
            known = digest in latest and unchanged(digest, latest[digest]) and digest.read_text().strip() == roster.block_digest(block)
        else:
            known = roster.block_digest(block) in CODEX_PREDECESSOR_BLOCK_DIGESTS
        if known:
            print(f'PA2S-RETAINED-BLOCK\t{runtime}')
        else:
            print(f'  retain {target}: predecessor block differs from the verified installed template', file=sys.stderr)


def legacy_reference(text: str, moves) -> bool:
    forms = {str(old) for old, _ in moves}
    for old, _ in moves:
        if old.is_relative_to(HOME):
            relative = old.relative_to(HOME).as_posix()
            forms.update({relative, '~/' + relative, '$HOME/' + relative, '${HOME}/' + relative})
    for variable in ('XDG_STATE_HOME', 'XDG_DATA_HOME'):
        if value := os.environ.get(variable):
            for old, _ in moves:
                base = Path(value).expanduser().absolute()
                if old.is_relative_to(base):
                    relative = old.relative_to(base).as_posix()
                    forms.update({'$' + variable + '/' + relative, '${' + variable + '}/' + relative})
    for form in forms:
        left = r'(?<![\w./~$+])' if form.startswith('$') else r'(?<![\w./~$+-])'
        if re.search(left + re.escape(form) + r"""(?=$|[/\s'"`;,}:!?)]|\x00)""", text):
            return True
    return False


def legacy_code_path(text: str) -> bool:
    return bool(re.search(r"""['"](?:\.config|state|share)['"]\s*/\s*['"]mrcall-ai-kit['"]""", text))


def has_legacy_path(path: Path, moves: list[tuple[Path, Path]]) -> bool:
    if path.is_symlink():
        target = Path(os.readlink(path))
        return move_map(target if target.is_absolute() else (path.parent / target).absolute(), moves) != (target if target.is_absolute() else (path.parent / target).absolute())
    if path.is_dir():
        return any(has_legacy_path(child, moves) for child in path.iterdir() if child.name != '__pycache__')
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        return False
    return legacy_reference(text, moves) or legacy_code_path(text)


def mapped_link(path: Path, moves: list[tuple[Path, Path]], *, resolve_alias: bool = True) -> str | None:
    text = os.readlink(path)
    target = Path(text)
    raw_absolute = target if target.is_absolute() else path.parent / target
    absolute = Path(os.path.normpath(raw_absolute))
    mapped = move_map(absolute, moves)
    if absolute == mapped and resolve_alias:
        try:
            absolute = raw_absolute.resolve(strict=False)
        except (OSError, RuntimeError):
            return None
        mapped = move_map(absolute, moves)
    if absolute == mapped:
        return None
    if target.is_absolute():
        return str(mapped)
    return os.path.relpath(mapped, move_map(path, moves).parent)


def known_alias_links(path: Path, moves):
    current = Path(path.anchor)
    pending = list(path.parts[1:])
    seen = set()
    while pending:
        part = pending.pop(0)
        if part == '..':
            current = current.parent
            continue
        current /= part
        if not current.is_symlink():
            continue
        if current in seen:
            raise Refusal(f'symlink cycle in client configuration: {path}')
        seen.add(current)
        text = os.readlink(current)
        if target := mapped_link(current, moves, resolve_alias=False):
            if current.lstat().st_uid != os.getuid():
                raise Refusal(f'foreign client configuration link points into a moved root: {current}')
            yield current, text, target
        target_path = Path(text)
        if target_path.is_absolute():
            current = Path(target_path.anchor)
            pending = list(target_path.parts[1:]) + pending
        else:
            current = current.parent
            pending = list(target_path.parts) + pending


def link_paths(root: Path):
    for base, directories, files in os.walk(root, followlinks=False):
        directories[:] = [name for name in directories if name != '__pycache__']
        for name in directories + files:
            path = Path(base) / name
            if path.is_symlink():
                yield path


def asset_plan(moves, manifest, sources, requested_mode):
    rows, latest = read_manifest(manifest)
    refresh = []
    verified = {path for path, entry in latest.items() if entry[1] != 'retired' and unchanged(path, entry)}
    inventory_module = load_module('pa2s_inventory', SOURCE / 'shared/scripts/install_inventory.py')
    router = inventory_module.legacy_router_assets(HOME, OLD_CONFIG, latest)
    retire = set()
    additions = {}

    def add(dest, owner):
        opencode = HOME / inventory_module.ROOTS['opencode']
        if dest.parent == opencode / 'skills' and dest.name.startswith('pa2s-'):
            command = opencode / 'commands' / (dest.name + '.md')
            if command in sources:
                add(command, owner)
        path = OLD_CONFIG / dest.relative_to(NEW_CONFIG) if dest.is_relative_to(NEW_CONFIG) else dest
        if path in verified or path in additions:
            return
        safe_parent(path)
        if path in latest or exists(path):
            raise Refusal(f'new entry point has conflicting ownership: {path}')
        source = sources[dest]
        mode = 'copy' if requested_mode == 'copy' else latest[owner][1]
        entry = ['', mode, str(path), str(source), '', '']
        additions[path] = {'path': path, 'dest': dest, 'source': source, 'source_digest': item_digest(source),
                           'entry': entry, 'mode': mode, 'create': True}

    for client in inventory_module.CLIENTS:
        for path, dest in inventory_module.legacy_moves(HOME, NEW_CONFIG, client).items():
            if path not in verified:
                continue
            retire.add(path)
            add(dest, path)
            for name in ('pa2s-help', 'pa2s-status', 'pa2s-settings'):
                add(HOME / inventory_module.ROOTS[client] / 'skills' / name, path)
            add(NEW_CONFIG / 'ai-help.sh', path)
    for path in router:
        if path in latest and latest[path][1] != 'retired':
            if path not in verified:
                raise Refusal(f'locally modified or missing router asset: {path}. Restore the recorded file and retry.')
            retire.add(path)
    if OLD_CONFIG / 'router-hook.py' in retire:
        repair = load_module('pa2s_repair_hooks', SOURCE / 'shared/scripts/repair_hooks.py')
        if flag := repair.router_flag(OLD_CONFIG):
            retire.add(flag)
    refresh.extend(additions.values())
    containers = {path for path in verified if path.is_dir() and not path.is_symlink()}
    for path, entry in latest.items():
        if entry[1] == 'retired' or not exists(path) or path in retire:
            continue
        if any(path != container and path.is_relative_to(container) for container in containers):
            continue
        dest = move_map(path, moves)
        if path.name == 'agy-AGENTS.block.sha256' and path.parent == OLD_CONFIG:
            continue
        source = sources.get(dest)
        if path not in verified:
            if has_legacy_path(path, moves):
                raise Refusal(f'locally modified or foreign installed asset still references a moved path: {path}')
            continue
        if source is None:
            if has_legacy_path(path, moves):
                raise Refusal(f'no current installer source for old-path asset: {path}')
            continue
        mode = 'copy' if requested_mode == 'copy' else entry[1]
        if mode == 'symlink' and os.environ.get('PA2S_BOOTSTRAP_TEMP_SOURCE') == '1':
            original = Path(entry[3])
            if not original.exists() or item_digest(original) != item_digest(source):
                raise Refusal('legacy symlink installation needs an upgrade from a persistent current checkout (install.sh), not a temporary download')
            source = original
        if entry[1] == 'copy' and item_digest(path) == item_digest(source):
            continue
        if mode == 'symlink' and os.readlink(path) == str(source):
            continue
        if path.parent.stat().st_dev != JOURNAL_DIR.parent.stat().st_dev:
            raise Refusal(f'installed asset is on a different filesystem from its migration journal: {path}')
        refresh.append({'path': path, 'dest': dest, 'source': source, 'source_digest': item_digest(source),
                        'entry': entry, 'mode': mode})
    dependencies = {
        'supervision/cron.py': SUPERVISION_CRON_DEPENDENCIES,
        'ai-budget.py': ('budget_cron.py', 'cron_lock.py', 'resolve-models.py',
                         'requirements.json', 'agents.json', 'shipped-models.json'),
    }
    for owner_name, names in dependencies.items():
        owner = OLD_CONFIG / owner_name
        if owner not in verified:
            continue
        owner_entry = latest[owner]
        mode = 'copy' if requested_mode == 'copy' else owner_entry[1]
        for name in names:
            path = OLD_CONFIG / name
            if path in verified:
                continue
            if exists(path) or path in latest:
                raise Refusal(f'new dependency has conflicting installed ownership: {path}')
            dest = move_map(path, moves)
            source = sources.get(dest)
            if source is None or not source.is_file():
                raise Refusal(f'no current installer source for required dependency: {dest}')
            if mode == 'symlink' and os.environ.get('PA2S_BOOTSTRAP_TEMP_SOURCE') == '1':
                owner_source = sources[move_map(owner, moves)]
                original = Path(owner_entry[3]).parent / os.path.relpath(source, owner_source.parent)
                original = original.resolve()
                if not original.is_file() or item_digest(original) != item_digest(source):
                    raise Refusal('legacy symlink installation needs an upgrade from a persistent current checkout (install.sh), not a temporary download')
                source = original
            safe_parent(path)
            if path.parent.stat().st_dev != JOURNAL_DIR.parent.stat().st_dev:
                raise Refusal(f'new dependency is on a different filesystem from its migration journal: {path}')
            entry = ['', mode, str(path), str(source), '', '']
            refresh.append({'path': path, 'dest': dest, 'source': source, 'source_digest': item_digest(source),
                            'entry': entry, 'mode': mode, 'create': True})
    return rows, latest, verified, refresh, sorted(retire)


def configured_hook_paths():
    codex = Path(os.environ.get('CODEX_HOME') or HOME / '.codex').expanduser().absolute()
    claude = Path(os.environ.get('CLAUDE_CONFIG_DIR') or HOME / '.claude').expanduser().absolute()
    return [('claude', HOME / '.claude/settings.json'), ('claude', claude / 'settings.json'),
            ('codex', HOME / '.codex/hooks.json'), ('codex', codex / 'hooks.json'), ('agy', HOME / '.gemini/config/hooks.json')]


def hook_items(value: dict, runtime: str):
    keys = ('pa2s-memory', 'mrcall-memory') if runtime == 'agy' else ('hooks',)
    for key in keys:
        hooks = value.get(key, {})
        if not isinstance(hooks, dict):
            raise Refusal(f'malformed {runtime} hook groups')
        for event, groups in hooks.items():
            if runtime == 'agy' and event == 'enabled':
                continue
            if not isinstance(groups, list):
                if runtime == 'agy':
                    continue
                raise Refusal(f'malformed {runtime} {event} hooks')
            for group in groups:
                if not isinstance(group, dict):
                    raise Refusal(f'malformed {runtime} {event} handler')
                if runtime == 'agy':
                    yield event, group
                else:
                    items = group.get('hooks')
                    if not isinstance(items, list):
                        raise Refusal(f'malformed {runtime} {event} handlers')
                    for item in items:
                        if not isinstance(item, dict):
                            raise Refusal(f'malformed {runtime} {event} handler')
                        yield event, item

def parse_script(command: str, runtime: str, event: str, memory, repair, auto_av) -> tuple[Path, str] | None:
    if memory.is_owned_command(command):
        prefix = command[:command.find('" hook ', 9)+1]
        suffix = f' hook {event} --client {runtime}'
        for ending in (suffix, suffix + '; exit 0'):
            if command == prefix + ending:
                return OLD_CONFIG / 'recall', f'python3 "{NEW_CONFIG / "recall"}"' + ending
        raise Refusal(f'customized {runtime} memory command under the old path')
    if runtime == 'agy':
        return None
    plain = command.removesuffix('; exit 0')
    suffix = command[len(plain):]
    try:
        words = shlex.split(plain)
    except ValueError:
        return None
    if not words:
        return None
    if len(words) == 2 and words[0].endswith('python3'):
        script = repair.script_of({'command': plain})
        allowed = {OLD_CONFIG / 'scope-guard' / runtime / 'scope-guard.py', OLD_CONFIG / 'verification-warnings' / runtime / 'verification-warnings.py'}
        if runtime == 'claude':
            allowed.add(OLD_CONFIG / 'reread-hook.py')
        if script is not None and Path(script) in allowed:
            target = NEW_CONFIG / Path(script).relative_to(OLD_CONFIG)
            executable = shlex.quote(words[0])
            return Path(script), f'{executable} "{target}"{suffix}'
    if runtime == 'claude' and len(words) == 5 and words[:3] == ['python3', '-I', '-S'] and words[4] == '2>/dev/null':
        old = OLD_CONFIG / 'verification-warnings/claude/lead-reminder.py'
        if Path(words[3]) == old:
            return old, f'python3 -I -S "{NEW_CONFIG / old.relative_to(OLD_CONFIG)}" 2>/dev/null' + suffix
    old = OLD_CONFIG / 'auto-av/auto_av.py'
    args = [str(old), 'hook', '--runtime', runtime]
    if auto_av.runs({'command': command}, args):
        return old, shlex.join([words[0], str(NEW_CONFIG / old.relative_to(OLD_CONFIG)), *args[1:]])
    old = OLD_CONFIG / 'completion-check/completion_check.py'
    if len(words) > 1 and words[1] == str(old):
        if runtime == 'codex' and words[2:] == ['hook', '--owner', 'mrcall-completion-v1']:
            return old, shlex.join([words[0], str(NEW_CONFIG / old.relative_to(OLD_CONFIG)), *words[2:]])
    return None


def command_has_legacy_path(command: str, moves) -> bool:
    if legacy_reference(command, moves):
        return True
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return any(legacy_reference(os.path.expandvars(os.path.expanduser(word)), moves) for word in words)


def registration_plan(moves, verified):
    names = ('PA2S_HOME', 'MRCALL_KIT_HOME')
    previous = {name: os.environ.get(name) for name in names}
    try:
        for name in names:
            os.environ[name] = str(OLD_CONFIG)
        return legacy_registrations(moves, verified)
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def legacy_registrations(moves, verified):
    changes = []
    links = []
    plugin_renames = []
    memory = load_module('pa2s_memory_register', SOURCE / 'shared/memory/register.py')
    repair = load_module('pa2s_repair_hooks', SOURCE / 'shared/scripts/repair_hooks.py')
    auto_av = load_module('pa2s_auto_av', SOURCE / 'shared/scripts/auto_av.py')
    resolved_registries = {}
    for runtime, path in dict.fromkeys(configured_hook_paths()):
        if not exists(path):
            continue
        actual = real_owned_file(path)
        links.extend(known_alias_links(path.absolute(), moves))
        if actual in resolved_registries:
            _, value = resolved_registries[actual]
        else:
            before = file_state(actual)
            value = json.loads(base64.b64decode(before['contents']))
            if not isinstance(value, dict):
                raise Refusal(f'expected hook registry object: {actual}')
            resolved_registries[actual] = (before, value)
        if runtime == 'claude' and OLD_CONFIG / 'router-hook.py' in verified:
            repair.remove_router_hooks(value, OLD_CONFIG)
        for event, hook in hook_items(value, runtime):
            command = hook.get('command')
            if not isinstance(command, str):
                continue
            recognized = parse_script(command, runtime, event, memory, repair, auto_av) if hook.get('type') == 'command' else None
            if recognized is None:
                if command_has_legacy_path(command, moves):
                    raise Refusal(f'customized or foreign hook references the old PA²S path: {path} ({event})')
                continue
            old, updated = recognized
            if not old.exists():
                raise Refusal(f'registered hook is missing its old script: {old}')
            if old not in verified and not any(old.is_relative_to(parent) for parent in verified if parent.is_dir() and not parent.is_symlink()):
                raise Refusal(f'registered hook script has no current kit ownership: {old}')
            hook['command'] = updated
    previous_home = os.environ.get('PA2S_HOME')
    os.environ['PA2S_HOME'] = str(NEW_CONFIG)
    try:
        for runtime, path in configured_hook_paths():
            if runtime == 'agy' and exists(path):
                _, agy_value = resolved_registries[real_owned_file(path)]
                memory._migrate_agy_group(agy_value)
    finally:
        if previous_home is None:
            os.environ.pop('PA2S_HOME', None)
        else:
            os.environ['PA2S_HOME'] = previous_home
    for path, (before, value) in resolved_registries.items():
        if value != json.loads(base64.b64decode(before['contents'])):
            changes.append((path, before, json.dumps(value, ensure_ascii=False, indent=2).encode('utf-8') + b'\n'))
    plugin_dir = HOME / '.config/opencode/plugins'
    plugins = {'mrcall-memory.ts': 'memory-opencode/memory.ts', 'mrcall-scope-guard.ts': 'scope-guard/opencode/scope-guard.ts', 'mrcall-verification-warnings.ts': 'verification-warnings/opencode/verification-warnings.ts', 'mrcall-auto-av': 'auto-av/opencode-v2'}
    plugins.update({name.replace('mrcall-', 'pa2s-'): child for name, child in list(plugins.items())})
    for name, child in plugins.items():
        path = plugin_dir / name
        if not exists(path):
            continue
        expected = OLD_CONFIG / child
        if path.is_symlink() and path.resolve(strict=False) == expected.resolve(strict=False):
            if path.lstat().st_uid != os.getuid():
                raise Refusal(f'foreign owner of registered OpenCode plugin: {path}')
            if not expected.exists() or expected not in verified:
                raise Refusal(f'registered OpenCode plugin lacks a verified adapter: {path}')
            links.append((path, os.readlink(path), str(NEW_CONFIG / child)))
            if name.startswith('mrcall-'):
                canonical = path.with_name(name.replace('mrcall-', 'pa2s-', 1))
                if exists(canonical):
                    raise Refusal(f'current OpenCode plugin path is already occupied: {canonical}')
                plugin_renames.append((path, canonical))
        elif has_legacy_path(path, moves):
            raise Refusal(f'foreign or customized OpenCode plugin references a moved path: {path}')
    return changes, links, plugin_renames


def global_plan(verified, moves):
    roster = load_module('pa2s_roster', SOURCE / 'codex/scripts/agent-roster.py')
    changes = []
    links = []
    digest_update = None
    codex = Path(os.environ.get('CODEX_HOME') or HOME / '.codex').expanduser().absolute()
    seen = set()
    for name, target in [('codex', HOME / '.codex/AGENTS.md'), ('codex', codex / 'AGENTS.md'), ('agy', HOME / '.gemini/config/AGENTS.md')]:
        if not exists(target):
            continue
        path = real_owned_file(target)
        links.extend(known_alias_links(target.absolute(), moves))
        if path in seen:
            continue
        seen.add(path)
        before = file_state(path)
        original = base64.b64decode(before['contents']).decode('utf-8')
        roster.validate_all_markers(original)
        start, end = roster.existing_markers(original, f'{name}-agents')
        if start not in original:
            continue
        current = start + original.split(start, 1)[1].split(end, 1)[0] + end
        new = (SOURCE / name / 'AGENTS.block.md').read_bytes().decode('utf-8')
        old_block = OLD_CONFIG / f'{name}-AGENTS.block.md'
        legacy = new.replace('<!-- pa2s:', '<!-- mrcall-ai-kit:').replace('.config/pa2s', '.config/mrcall-ai-kit').rstrip('\n')
        if current == new.rstrip('\n'):
            continue
        established = old_block.exists() and old_block in verified and current == old_block.read_text().rstrip('\n')
        if not established and current != legacy:
            if legacy_reference(current, [(OLD_CONFIG, NEW_CONFIG)]):
                raise Refusal(f'customized global {name} managed block preserved: {target}')
            continue
        if name == 'agy':
            digest_file = OLD_CONFIG / 'agy-AGENTS.block.sha256'
            digest_before = file_state(digest_file)
            if digest_file not in verified or digest_before is None or base64.b64decode(digest_before['contents']).decode().strip() != roster.block_digest(current):
                raise Refusal(f'Antigravity global block digest is missing or modified: {digest_file}')
            digest_update = (digest_file, digest_before, (roster.block_digest(new) + '\n').encode())
        changes.append((path, before, roster.changed(original, new, 'on', f'{name}-agents').encode('utf-8')))
    return changes, digest_update, links


def validate_root_tree(root: Path, candidate: Path | None, expected_sockets=None):
    found = []
    for base, directories, files in os.walk(root, followlinks=False):
        for name in directories + files:
            item = Path(base) / name
            info = item.lstat()
            if (item == candidate and stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()
                    and stat.S_IMODE(info.st_mode) == 0o600):
                if expected_sockets is not None and expected_sockets.get(str(item)) != [info.st_dev, info.st_ino]:
                    raise Refusal(f'goal control socket identity changed after preflight: {item}')
                found.append(item)
            elif info.st_uid != os.getuid() or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise Refusal(f'unsafe object in relocated root: {item}')
    return found


def preflight(state, requested_mode):
    all_moves = root_pairs()
    moves = [(old, new) for old, new in all_moves if exists(old)]
    if not moves:
        return None
    if not exists(OLD_CONFIG) and exists(NEW_CONFIG):
        raise Refusal(f'legacy state or data remains beside an existing PA²S configuration: {NEW_CONFIG}; preserve the competing installation')
    root_ids = {}
    data_merge = None
    goal_sockets = []
    for old, new in moves:
        safe_parent(old)
        owned_path(old, directory=True)
        root_ids[str(old)] = identity(old)
        candidate = old / 'goals/control.sock' if old == all_moves[1][0] else None
        goal_sockets.extend(validate_root_tree(old, candidate))
        if exists(new):
            if (old, new) != all_moves[-1]:
                raise Refusal(f'legacy and destination roots both exist: {old}, {new}')
            owned_path(new, directory=True)
            data_merge = {'old': str(old), 'new': str(new), 'identity': identity(new)}
            for child in old.iterdir():
                if exists(new / child.name):
                    raise Refusal(f'PA²S data directory collision at {new / child.name}')
    for var in ('PA2S_HOME', 'PA2S_MEMORY_HOME', 'PA2S_BOARD_HOME', 'PA2S_DASHBOARD_HOME',
                'MRCALL_KIT_HOME', 'MRCALL_KIT_MEMORY_HOME', 'MRCALL_KIT_BOARD_HOME', 'MRCALL_KIT_DASHBOARD_HOME',
                'PA2S_SUPERVISION_RUNTIME', 'PA2S_SUPERVISION_LEDGER', 'PA2S_VERIFICATION_WARNINGS_STATE', 'PA2S_SCOPE_GUARD_CORE',
                'MRCALL_SUPERVISION_RUNTIME', 'MRCALL_SUPERVISION_LEDGER', 'MRCALL_VERIFICATION_WARNINGS_STATE', 'MRCALL_SCOPE_GUARD_CORE'):
        if value := os.environ.get(var):
            path = Path(value).expanduser().absolute()
            if move_map(path, moves) != path or move_map(path.resolve(strict=False), moves) != path.resolve(strict=False):
                raise Refusal(f'{var} points inside a root being moved; update the explicit override before retrying')
    manifest = OLD_CONFIG / 'installed.tsv'
    manifest_before = file_state(manifest)
    if exists(OLD_CONFIG) and not manifest.is_file():
        raise Refusal(f'legacy configuration has no install manifest: {manifest}')
    rows, latest, verified, refresh, retire = [], {}, set(), [], []
    changes, hook_links, digest_update, plugin_renames = [], [], None, []
    if exists(OLD_CONFIG):
        budget_file = OLD_CONFIG / 'budget'
        budget = budget_file.read_text().strip() if budget_file.is_file() else 'medium'
        sources = inventory(budget)
        rows, latest, verified, refresh, retire = asset_plan(moves, manifest, sources, requested_mode)
        changes, hook_links, plugin_renames = registration_plan(moves, verified)
        globals_, digest_update, global_links = global_plan(verified, moves)
        changes.extend(globals_)
        hook_links.extend(global_links)
    link_edits = list(hook_links)
    for old, _ in moves:
        for path in link_paths(old):
            if path in retire or any(path == asset['path'] or path.is_relative_to(asset['path']) for asset in refresh):
                continue
            if update := mapped_link(path, moves):
                link_edits.append((path, os.readlink(path), update))
    unique_links = {}
    for path, before, target in link_edits:
        previous = unique_links.setdefault(path, (before, target))
        if previous != (before, target):
            raise Refusal(f'conflicting link relocation at {path}')
    link_edits = [(path, before, target) for path, (before, target) in unique_links.items()]
    persistent = state.preflight(HOME, moves)
    recognized_sockets = {Path(entry['path']): entry['identity'] for entry in persistent.get('goal_sockets', [])}
    if any(path not in recognized_sockets or identity(path)[:2] != recognized_sockets[path] for path in goal_sockets):
        raise Refusal('unrecognized goal control socket in relocated state')
    return {'moves': moves, 'root_ids': root_ids, 'data_merge': data_merge, 'rows': rows, 'latest': latest, 'verified': verified, 'manifest_before': manifest_before, 'refresh': refresh, 'retire': retire, 'changes': changes, 'links': link_edits, 'plugin_renames': plugin_renames, 'digest_update': digest_update, 'state': persistent}


def physical(path: Path, moves, fence: Path) -> Path:
    if path.is_relative_to(OLD_CONFIG):
        return fence / path.relative_to(OLD_CONFIG)
    return move_map(path, moves)


def manifest_bytes(plan, journal, fence):
    moves = plan['moves']
    lines = [[*row[:2], *(map_text(value, moves) for value in row[2:5]), *row[5:]] for row in plan['rows']]
    refreshed = set()
    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    for path in plan['retire']:
        if path in plan['latest']:
            entry = plan['latest'][path]
            lines.append([timestamp, 'retired', str(move_map(path, moves)), map_text(entry[3], moves),
                          map_text(entry[4] if len(entry) > 4 else '', moves), ''])
            refreshed.add(path)
    for asset in plan['refresh']:
        path, dest, entry = asset['path'], asset['dest'], asset['entry']
        source = str(asset['source'])
        if asset['mode'] == 'symlink':
            digest = ''
        else:
            digest = item_digest(physical(path, moves, fence))
        lines.append([timestamp, asset['mode'], str(dest), source, map_text(entry[4] if len(entry) > 4 else '', moves), digest])
        refreshed.add(path)
    if plan['digest_update']:
        path, _, _ = plan['digest_update']
        entry = plan['latest'][path]
        lines.append([timestamp, entry[1], str(move_map(path, moves)), map_text(entry[3], moves), map_text(entry[4] if len(entry) > 4 else '', moves), item_digest(physical(path, moves, fence))])
        refreshed.add(path)
    link_paths_updated = {path for path, _, _ in plan['links']}
    for path, entry in plan['latest'].items():
        if entry[1] == 'retired' or path in refreshed or path not in plan['verified']:
            continue
        affected = {link for link in link_paths_updated if link == path or link.is_relative_to(path)}
        if not affected:
            continue
        actual = physical(path, moves, fence)
        if entry[1] == 'symlink' and path in affected and actual.is_symlink():
            lines.append([timestamp, entry[1], str(move_map(path, moves)), os.readlink(actual), map_text(entry[4] if len(entry) > 4 else '', moves), ''])
        elif entry[1] == 'copy' and actual.is_dir() and not actual.is_symlink() and path in plan.get('verified', set()):
            lines.append([timestamp, entry[1], str(move_map(path, moves)), map_text(entry[3], moves), map_text(entry[4] if len(entry) > 4 else '', moves), item_digest(actual)])
    return ''.join('\t'.join(row) + '\n' for row in lines).encode()


def apply_plan(plan, state, journal):
    moves = plan['moves']
    fence = journal.path / 'fenced-config'
    has_config = any(old == OLD_CONFIG for old, _ in moves)
    state.suspend(plan['state'], journal)
    with state.tick_fence(plan['state']):
        if has_config:
            if identity(OLD_CONFIG) != plan['root_ids'][str(OLD_CONFIG)]:
                raise Refusal('legacy configuration identity changed after preflight')
            journal.rename(OLD_CONFIG, fence)
            if file_state(fence / 'installed.tsv') != plan['manifest_before']:
                raise Refusal('install manifest changed after migration preflight')
            for path in plan['verified']:
                actual = fence / path.relative_to(OLD_CONFIG) if path.is_relative_to(OLD_CONFIG) else path
                if not unchanged(actual, plan['latest'][path]):
                    raise Refusal(f'installed asset changed after migration preflight: {path}')
        state.quiesce(plan['state'], journal)
        expected_sockets = {entry['path']: entry['identity'] for entry in plan['state'].get('goal_sockets', [])}
        for old, _ in moves:
            actual = fence if old == OLD_CONFIG else old
            candidate = old / 'goals/control.sock' if old == root_pairs()[1][0] else None
            validate_root_tree(actual, candidate, expected_sockets)
        merge = plan['data_merge']
        for old, new in moves:
            if old == OLD_CONFIG:
                continue
            if identity(old) != plan['root_ids'][str(old)]:
                raise Refusal(f'legacy root identity changed after preflight: {old}')
            if merge is not None and (str(old), str(new)) == (merge['old'], merge['new']):
                def check_data_destination():
                    if identity(new) != merge['identity'] or not exists(new):
                        raise Refusal(f'PA²S data destination changed after preflight: {new}')
                    owned_path(new, directory=True)
                check_data_destination()
                for child in sorted(old.iterdir()):
                    check_data_destination()
                    journal.rename(child, new / child.name)
                journal.remove_empty_dir(old)
            else:
                journal.rename(old, new)
        for path, before, target in plan['links']:
            actual = physical(path, moves, fence)
            if not actual.is_symlink() or os.readlink(actual) != before:
                raise Refusal(f'link changed after migration preflight: {path}')
            journal.replace_link(actual, target)
        for before, after in plan['plugin_renames']:
            journal.rename(before, after)
        state.apply(plan['state'], journal)
        for path in plan['retire']:
            actual = physical(path, moves, fence)
            if path == OLD_CONFIG / 'router.on':
                repair = load_module('pa2s_repair_hooks', SOURCE / 'shared/scripts/repair_hooks.py')
                if not repair.router_flag(fence):
                    raise Refusal(f'router flag changed after preflight: {path}')
            elif not unchanged(actual, plan['latest'][path]):
                raise Refusal(f'installed asset changed after preflight: {path}')
            journal.rename(actual, journal.path / ('asset-old-' + uuid.uuid4().hex))
        for asset in plan['refresh']:
            target = physical(asset['path'], moves, fence)
            create = asset.get('create', False)
            if create:
                safe_parent(target)
                for parent in reversed(target.parents):
                    if not exists(parent):
                        staged = Path(tempfile.mkdtemp(dir=journal.path))
                        journal.rename(staged, parent)
            if create and exists(target):
                raise Refusal(f'new dependency appeared after migration preflight: {asset["path"]}')
            if not create and not unchanged(target, asset['entry']):
                raise Refusal(f'installed asset changed after preflight: {asset["path"]}')
            if item_digest(asset['source']) != asset['source_digest']:
                raise Refusal(f'installer source changed after migration preflight: {asset["source"]}')
            journal.replace_asset(target, asset['source'], asset['mode'], create=create)
        for path, before, data in [*plan['changes'], *([plan['digest_update']] if plan['digest_update'] else [])]:
            actual = physical(path, moves, fence)
            if file_state(actual) != before:
                raise Refusal(f'registration or global block changed after migration preflight: {path}')
            journal.replace_file(actual, data)
        if has_config:
            journal.replace_file(fence / 'installed.tsv', manifest_bytes(plan, journal, fence))
            if exists(OLD_CONFIG) or exists(NEW_CONFIG):
                raise Refusal('a process recreated an installation directory during migration')
        for old, new in moves:
            if old != OLD_CONFIG and (exists(old) or not exists(new)):
                raise Refusal(f'incomplete root relocation: {old} -> {new}')
        state.prepare(plan['state'], journal, fence if has_config else None)
        journal.begin_forward(moves, plan['state'], fence if has_config else None)
    journal.resume_forward()


def describe(plan) -> None:
    if not plan:
        return
    print('PA²S installed-path migration:')
    for old, new in plan['moves']:
        print(f'  move {old} -> {new}')
    for path in plan['retire']:
        print(f'  retire verified legacy entry: {path}')
    created = sum(asset.get('create', False) for asset in plan['refresh'])
    print(f'  refresh {len(plan["refresh"]) - created} verified owned assets; add {created} required dependencies; update {len(plan["changes"])} registration/global files and {len(plan["links"])} links and rename {len(plan["plugin_renames"])} owned plugins')
    converted = sum(asset['mode'] != asset['entry'][1] for asset in plan['refresh'])
    if converted:
        print(f'  convert {converted} source-backed symlink assets to standalone copies')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('inspect', 'apply', 'retained-brand-inventory'))
    parser.add_argument('--mode', choices=('copy', 'symlink'), required=True)
    parser.add_argument('--supervision-selected', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.supervision_selected and args.action != 'retained-brand-inventory':
        parser.error('--supervision-selected applies only to retained inventory')
    try:
        if args.action == 'retained-brand-inventory':
            budget = NEW_CONFIG / 'budget'
            retained_brand_inventory(budget.read_text().strip() if budget.is_file() else 'medium',
                                     supervision_selected=args.supervision_selected)
            return 0
        if not exists(JOURNAL_DIR) and not any(exists(old) for old, _ in root_pairs()):
            return 0
        state = state_module()
        original_overrides = {name: os.environ.get(name) for name in ('PA2S_HOME', 'MRCALL_KIT_HOME')}
        if args.action == 'inspect':
            if exists(JOURNAL_DIR):
                print(f'PA²S migration recovery pending at {JOURNAL_DIR}; a confirmed install will recover and retry')
                return 0
            describe(preflight(state, args.mode))
            return 0
        with migration_lock(), state.mutation_lock():
            if exists(JOURNAL_DIR):
                if not (JOURNAL_DIR / 'journal.json').exists() and not any(JOURNAL_DIR.iterdir()):
                    JOURNAL_DIR.rmdir()
                else:
                    previous = Journal(JOURNAL_DIR, state, create=False)
                    if previous.document['state'] == 'committed':
                        previous.cleanup()
                    elif previous.document['state'] == 'forward':
                        previous.resume_forward()
                        return 0
                    else:
                        previous.rollback()
            for name, value in original_overrides.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            plan = preflight(state, args.mode)
            if not plan:
                return 0
            describe(plan)
            journal = Journal(JOURNAL_DIR, state, create=True)
            try:
                apply_plan(plan, state, journal)
            except BaseException:
                if journal.document['state'] == 'applying':
                    journal.rollback()
                raise
        return 0
    except Exception as error:
        print(f'PA²S directory migration refused: {error}', file=sys.stderr)
        if exists(JOURNAL_DIR):
            print(f'Migration journal retained at {JOURNAL_DIR}; retry after resolving the reported conflict.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
