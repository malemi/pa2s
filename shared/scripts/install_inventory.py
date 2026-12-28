#!/usr/bin/env python3
"""Read installation ownership and retain verified provenance for safe maintenance."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import datetime
import hashlib
import json
import os
from pathlib import Path
import stat
import shlex
import subprocess
import sys
import tempfile

CLIENTS = ('claude', 'codex', 'opencode', 'agy')
ROOTS = {'claude': '.claude', 'codex': '.agents', 'opencode': '.config/opencode', 'agy': '.gemini/config'}
# A feature's distinctive client entry point is evidence of that installed pair.
# Shared dependencies (for example doc-check.py shipped by supervision) are not.
MARKERS = {
    'claude': {'doc-harness': 'commands/doc-start.md', 'memory': 'commands/ai-new.md',
               'board': 'skills/board', 'dashboard': 'skills/dashboard', 'router': 'commands/router.md', 'reread': 'commands/sc.md',
               'scope-guard': 'commands/scope-guard.md', 'verification-warnings': 'commands/verification-warnings.md',
               'supervision': 'skills/supervisor', 'shortcuts': 'commands/nr.md'},
    'codex': {'doc-harness': 'skills/doc-start', 'memory': 'skills/ai-new', 'board': 'skills/board', 'dashboard': 'skills/dashboard',
              'reread': 'skills/sc', 'scope-guard': 'skills/scope-guard',
              'verification-warnings': 'skills/verification-warnings', 'supervision': 'skills/supervisor',
              'shortcuts': 'skills/nr'},
    'opencode': {'doc-harness': 'commands/doc-start.md', 'memory': 'commands/ai-new.md',
                 'board': 'skills/board', 'dashboard': 'skills/dashboard', 'reread': 'commands/sc.md', 'scope-guard': 'commands/scope-guard.md',
                 'verification-warnings': 'commands/verification-warnings.md', 'shortcuts': 'commands/nr.md',
                 'workers': 'agents/execute.md', 'orchestration': 'commands/orchestrator.md',
                 'migrate': 'commands/migrate-check.md'},
    'agy': {'doc-harness': 'skills/doc-start', 'memory': 'skills/ai-new', 'board': 'skills/board', 'dashboard': 'skills/dashboard'},
}
GLOBAL_MARKERS = {'dashboard': 'dashboard'}
RECEIPT = 'installation.json'


class Refusal(RuntimeError):
    pass


def exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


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


def manifest_rows(path: Path) -> list[list[str]]:
    if not exists(path):
        return []
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
        raise Refusal('install manifest is not a regular owned file')
    data = path.read_text(encoding='utf-8')
    if data and not data.endswith('\n'):
        raise Refusal('install manifest has an incomplete last row')
    rows = []
    for number, line in enumerate(data.splitlines(), 1):
        fields = line.split('\t')
        if (len(fields) not in (4, 5, 6) or fields[1] not in ('copy', 'symlink', 'retired')
                or not Path(fields[2]).is_absolute()
                or any(value and not Path(value).is_absolute() for value in fields[3:5])):
            raise Refusal(f'invalid install manifest row {number}')
        rows.append(fields + [''] * (6 - len(fields)))
    return rows


def read_manifest(path: Path) -> dict[Path, list[str]]:
    return {Path(row[2]): row for row in manifest_rows(path)}


def unchanged(path: Path, entry: list[str]) -> bool:
    if not exists(path) or path.lstat().st_uid != os.getuid():
        return False
    if entry[1] == 'symlink':
        return path.is_symlink() and os.readlink(path) == entry[3]
    if entry[1] == 'copy':
        return not path.is_symlink() and bool(entry[5]) and item_digest(path) == entry[5]
    return False


def receipt_owned(kit: Path) -> bool:
    path = kit / RECEIPT
    if not path.is_file() or path.is_symlink() or path.stat().st_uid != os.getuid():
        return False
    digest = item_digest(path)
    # Receipt publication first records the new digest, then replaces the file.
    # If interrupted, the previous receipt remains verifiably owned via its
    # historical manifest row. Never accept bytes not actually recorded.
    return any(row[1] == 'copy' and row[2] == str(path) and row[5] == digest
               for row in manifest_rows(kit / 'installed.tsv'))


def read_receipt(kit: Path, entries: dict[Path, list[str]]) -> dict:
    path = kit / RECEIPT
    if path not in entries or not receipt_owned(kit):
        return {}
    try:
        result = json.loads(path.read_text(encoding='utf-8'))
        if (isinstance(result, dict) and result.get('schema') == 1 and isinstance(result.get('entries'), dict)
                and isinstance(result.get('dashboard_clients', []), list)
                and all(isinstance(item, dict) and isinstance(item.get('record'), list)
                        for item in result['entries'].values())):
            return result
    except (ValueError, TypeError, OSError):
        pass
    return {}


def declared_pairs(home: Path, entries: dict[Path, list[str]]) -> dict[str, list[str]]:
    return {client: sorted(feature for feature, rel in MARKERS[client].items()
                           if home / ROOTS[client] / rel in entries)
            for client in CLIENTS}


def checkout_root(link: Path) -> Path | None:
    for parent in link.parents:
        if (parent / 'install.sh').is_file() and (parent / '.git').exists():
            return parent
    return None


def source_observation(roots: set[Path]) -> dict:
    if len(roots) != 1:
        return {'revision': None, 'dirty': None, 'checkout': None}
    root = next(iter(roots))
    try:
        def git(*args):
            return subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, check=True,
                                  env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'}).stdout.strip()
        return {'checkout': str(root), 'revision': git('rev-parse', 'HEAD'),
                'dirty': bool(git('status', '--porcelain', '--untracked-files=normal'))}
    except (OSError, subprocess.CalledProcessError):
        return {'checkout': str(root), 'revision': None, 'dirty': None}


def asset_release(path: Path, entry: list[str], receipt: dict, active: dict, kit: Path) -> str | None:
    previous = receipt.get('entries', {}).get(str(path), {})
    release = previous.get('release')
    if previous.get('record') == entry:
        return release
    old = previous.get('record', [])
    if not release or len(old) != 6 or old[1] != entry[1] or old[4] != entry[4] or path.suffix != '.md':
        return None
    # Budget updates append new agent manifest rows. Refresh of a tier keeps
    # its original source, while a copy-mode tier switch records a verified
    # installed rendering as the new live agent's source.
    old_source, new_source = Path(old[3]), Path(entry[3])
    levels = ('low', 'medium', 'high')
    if (path.parent.name == 'agents' or path.parent.name in levels) and (
            old_source.name == new_source.name == path.name and
            old_source.parent.name in levels and new_source.parent.name in levels and
            old_source.parent.parent == new_source.parent.parent and
            old_source.parent.parent.name == 'agents' and unchanged(path, entry)):
        return release
    for runtime in ('claude', 'opencode'):
        runtime_root = kit / 'agents' / runtime
        if (new_source in active and new_source.parent.parent == runtime_root
                and new_source.parent.name in levels and new_source.name == path.name
                and path == kit.parent.parent / ROOTS[runtime] / 'agents' / path.name
                and unchanged(path, entry) and unchanged(new_source, active[new_source])
                and same_content(new_source, path)
                and asset_release(new_source, active[new_source], receipt, active, kit) == release):
            return release
    return None


def observe(home: Path, kit: Path | None = None) -> dict:
    """Return local facts; does not initialize, migrate or import anything."""
    kit = kit or home / '.config/pa2s'
    manifest = kit / 'installed.tsv'
    result = {'mode': 'unknown', 'version': 'unknown', 'release': None, 'clients': [], 'features': [],
              'pairs': {}, 'global_features': [], 'dashboard_clients': [], 'selection_known': False,
              'issues': [], 'issue_codes': [], 'source': None, 'source_backed': (kit / 'pa2s').is_symlink()}

    def issue(code, message):
        result['issue_codes'].append(code)
        result['issues'].append(message)

    try:
        entries = read_manifest(manifest)
        receipt = read_receipt(kit, entries)
        if exists(kit / RECEIPT) and not receipt_owned(kit):
            issue('receipt-unverified', 'Installation receipt is modified or foreign; version cannot be established')
        alias = home / '.local/bin/pa2s'
        ignored = {kit / RECEIPT, alias}
        active = {path: entry for path, entry in entries.items() if entry[1] != 'retired' and path not in ignored}
        result['source_backed'] = result['source_backed'] or any(entry[1] == 'symlink' for entry in active.values())
        if any(not path.is_relative_to(home) for path in active):
            raise Refusal('Manifest contains an unrecognized destination outside the installation home')
        pairs = declared_pairs(home, active)
        globals_ = sorted(feature for feature, rel in GLOBAL_MARKERS.items() if kit / rel in active)
        # Older dashboard releases installed only global assets. Their verified
        # receipt can establish the intended clients even before a skill exists.
        recorded_clients = receipt.get('dashboard_clients', []) if 'dashboard' in globals_ else []
        if any(client not in CLIENTS for client in recorded_clients):
            recorded_clients = []
        dashboard_clients = sorted(client for client in CLIENTS
                                   if client in recorded_clients or 'dashboard' in pairs[client])
        result.update(pairs=pairs, global_features=globals_, dashboard_clients=dashboard_clients,
                      clients=[c for c in CLIENTS if pairs[c] or c in dashboard_clients],
                      features=sorted(set(globals_).union(*(set(f) for f in pairs.values()))))
        if not active:
            issue('no-assets', 'No installed assets are recorded')
            return result
        result['selection_known'] = bool(result['features'])
        if 'dashboard' in globals_ and not dashboard_clients:
            # Older dashboard installs had no client-specific assets. A future
            # target may introduce them, so selection cannot be safely guessed.
            result['selection_known'] = False
            issue('dashboard-selection-unknown', 'Dashboard client selection predates installation provenance; specify it explicitly')
        states, roots, releases = set(), set(), set()
        partial = bool(receipt.get('unverified', []))
        if partial:
            result['selection_known'] = False
            issue('previous-partial-install', 'An earlier install preserved missing or unverified assets; explicit recovery is required')
        for path, entry in active.items():
            if not unchanged(path, entry):
                partial = True
                issue('asset-changed', 'Missing or changed installed asset: ' + str(path.relative_to(home) if path.is_relative_to(home) else path))
                continue
            if entry[1] == 'symlink':
                if not path.exists():
                    partial = True
                    issue('source-broken', 'Broken source-backed installed asset: ' + str(path.relative_to(home)))
                root = checkout_root(Path(entry[3]))
                if root is None:
                    partial = True
                    issue('source-unavailable', 'Source checkout unavailable for a recorded symlink asset')
                else:
                    roots.add(root)
                states.add('symlink')
            else:
                # Explicit copy exceptions are part of source-backed installs.
                forced = (path.is_relative_to(home / '.codex/agents') or
                          path.parent == kit / 'supervision' and (path.name.startswith('goal_') or path.name in ('goal.service', 'codex_transport.py')) or
                          path == kit / 'agy-AGENTS.block.sha256')
                if not forced:
                    states.add('copy')
                if path != kit / 'agy-AGENTS.block.sha256':
                    releases.add(asset_release(path, entry, receipt, active, kit))
        if len(states) == 1 and not (states == {'symlink'} and len(roots) != 1):
            result['mode'] = next(iter(states))
        elif states:
            result['mode'] = 'mixed'
        if result['mode'] == 'symlink':
            result['source'] = source_observation(roots)
            revision = result['source']['revision']
            if revision and not partial:
                result['version'] = revision + (' (dirty)' if result['source']['dirty'] else '')
        elif result['mode'] == 'copy':
            if len(releases) == 1 and None not in releases and not partial:
                result['release'] = result['version'] = next(iter(releases))
            elif len(releases) > 1 or partial:
                result['version'] = 'mixed'
        if result['mode'] not in ('copy', 'symlink'):
            result['selection_known'] = False
            issue('mode-unknown', 'Cannot establish one installation mode')
    except (OSError, ValueError, Refusal) as error:
        result['selection_known'] = False
        issue('inventory-unreadable', str(error))
    return result


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def append_record(kit: Path, mode: str, dest: Path, source: Path, digest: str = '') -> None:
    manifest = kit / 'installed.tsv'
    manifest_rows(manifest)
    before = manifest.read_bytes() if manifest.exists() else b''
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    line = f'{now}\t{mode}\t{dest}\t{source}\t\t{digest}\n'.encode('utf-8')
    fd, name = tempfile.mkstemp(prefix='.installed.', dir=kit)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(before + line)
            if manifest.exists():
                os.fchmod(stream.fileno(), stat.S_IMODE(manifest.stat().st_mode))
            stream.flush()
            os.fsync(stream.fileno())
        if (manifest.read_bytes() if manifest.exists() else b'') != before:
            raise Refusal('Install manifest changed while recording an asset; retry')
        os.replace(tmp, manifest)
        sync_directory(kit)
    finally:
        tmp.unlink(missing_ok=True)


def publish(kit: Path, source: Path, start_line: int, release: str, dashboard_clients: list[str], expected: list[Path]) -> None:
    path = kit / RECEIPT
    manifest = kit / 'installed.tsv'
    entries = read_manifest(manifest)
    if exists(path) and not receipt_owned(kit):
        print('PA²S inventory: preserving unowned installation.json; version unknown.', file=sys.stderr)
        return
    original_digest = item_digest(path) if exists(path) else None
    previous = read_receipt(kit, entries)
    # Only entries actually written during this successful installer run receive
    # its identity. Interrupted or skipped writes cannot certify a release.
    installed_now = {Path(row.split('\t')[2]) for row in manifest.read_text().splitlines()[start_line:]}
    active = {p: e for p, e in entries.items() if e[1] != 'retired' and p != path}
    provenance = {}
    for dest, entry in active.items():
        if dest == Path.home() / '.local/bin/pa2s' or not unchanged(dest, entry):
            continue
        label = (release or None) if dest in installed_now else asset_release(dest, entry, previous, active, kit)
        provenance[str(dest)] = {'record': entry, 'release': label}
    unverified = set(previous.get('unverified', [])) - {str(dest) for dest in expected}
    unverified -= {str(dest) for dest, entry in entries.items() if entry[1] == 'retired'}
    unverified.update(str(dest) for dest in expected if dest not in active or not unchanged(dest, active[dest]))
    document = {'schema': 1, 'entries': provenance, 'unverified': sorted(unverified),
                'dashboard_clients': sorted(set(previous.get('dashboard_clients', [])).union(dashboard_clients))}
    fd, name = tempfile.mkstemp(prefix='.installation.', dir=kit)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(document, stream, indent=2, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        if (item_digest(path) if exists(path) else None) != original_digest:
            raise Refusal('installation provenance changed during installation; preserved')
        append_record(kit, 'copy', path, source, item_digest(tmp))
        if original_digest is not None:
            if not receipt_owned(kit) or item_digest(path) != original_digest:
                raise Refusal('installation provenance changed during publication; preserved')
            os.replace(tmp, path)
        else:
            os.link(tmp, path)
        sync_directory(kit)
    finally:
        tmp.unlink(missing_ok=True)


def alias_destination(home: Path, kit: Path, entries: dict) -> tuple[bool, str | None]:
    """Whether the PATH alias can be created, and why it may be unavailable."""
    canonical = kit / 'pa2s'
    directory = home / '.local/bin'
    alias = directory / 'pa2s'
    path_dirs = [Path(p) for p in os.environ.get('PATH', '').split(os.pathsep) if p.startswith('/')]
    if directory not in path_dirs or not directory.is_dir() or directory.is_symlink():
        return False, 'no suitable durable PATH entry'
    for p in (home / '.local', directory):
        if (p.is_symlink() or p.stat().st_uid != os.getuid() or p.stat().st_mode & stat.S_IWOTH
                or not os.access(p, os.W_OK | os.X_OK)):
            return False, 'unsafe PATH destination'
    for p in path_dirs[:path_dirs.index(directory)]:
        if (p / 'pa2s').is_file() and os.access(p / 'pa2s', os.X_OK):
            return False, 'an earlier PATH command shadows the launcher'
    if exists(alias):
        if alias in entries and entries[alias][1] == 'symlink' and unchanged(alias, entries[alias]) and os.readlink(alias) == str(canonical):
            return False, None
        return False, 'a foreign pa2s command was preserved'
    return True, None


def install_alias(home: Path, kit: Path) -> None:
    canonical = kit / 'pa2s'
    entries = read_manifest(kit / 'installed.tsv')
    fallback = f'Use {canonical} directly; put a user-owned ~/.local/bin on PATH to use pa2s.'
    if canonical not in entries or not unchanged(canonical, entries[canonical]) or not canonical.is_file():
        print(f'PA²S: maintenance launcher unavailable at {canonical}; preserved foreign content. Resolve it and retry the installer.', file=sys.stderr)
        return
    create, reason = alias_destination(home, kit, entries)
    if reason:
        print(f'PA²S: {reason}. {fallback}')
    if not create:
        return
    alias = home / '.local/bin/pa2s'
    try:
        alias.symlink_to(canonical)
    except FileExistsError:
        print(f'PA²S: PATH destination changed; left in place. {fallback}')
        return
    append_record(kit, 'symlink', alias, canonical)


def groups(inventory: dict) -> list[tuple[str, str]]:
    if not inventory['selection_known']:
        raise Refusal('Installed selection is inconclusive; use the explicit bootstrap with retained --clients and --features selections')
    mapping = {}
    for client in CLIENTS:
        features = set(inventory['pairs'][client])
        if client in inventory['dashboard_clients']:
            features.add('dashboard')
        if features:
            mapping.setdefault(','.join(sorted(features)), []).append(client)
    return [(','.join(clients), features) for features, clients in mapping.items()]


def installer_command(source: Path, clients: str, features: str) -> list[str]:
    return ['bash', str(source / 'install.sh'), '--environment', clients, '--features', features,
            '--mode', 'copy', '--on-exist', 'backup', '--yes', '--owned-update']


def planned_paths(command: list[str], kit: Path) -> tuple[dict[Path, Path], set[Path]]:
    budget = kit / 'budget'
    level = budget.read_text().strip() if budget.is_file() else 'medium'
    environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PA2S_INVENTORY_BUDGET': level}
    process = subprocess.run([*command, '--path-inventory'], capture_output=True, text=True, check=True, env=environment)
    results = {}
    retirement = set()
    for row in process.stdout.splitlines():
        if row.startswith('PA2S-INVENTORY\t'):
            _, source, dest = row.split('\t')
            results[Path(dest)] = Path(source)
        elif row.startswith('PA2S-RETIRABLE\t'):
            _, _, dest = row.split('\t')
            retirement.add(Path(dest))
    return results, retirement


def same_content(source: Path, dest: Path) -> bool:
    if source.is_symlink() or dest.is_symlink():
        return source.is_symlink() and dest.is_symlink() and os.readlink(source) == os.readlink(dest)
    if source.is_file() and dest.is_file():
        return source.read_bytes() == dest.read_bytes()
    if source.is_dir() and dest.is_dir():
        left = {p.name: p for p in source.iterdir() if p.name != '__pycache__'}
        right = {p.name: p for p in dest.iterdir() if p.name != '__pycache__'}
        return left.keys() == right.keys() and all(same_content(left[name], right[name]) for name in left)
    return False



def update(source: Path, kit: Path, dry_run: bool, explicit_retire: tuple[Path, ...] = ()) -> None:
    receipt_path = kit / RECEIPT
    if exists(receipt_path) and not receipt_owned(kit):
        raise Refusal(f'Update refused; modified or foreign asset: {receipt_path}. Resolve the occupied path explicitly before retrying.')
    inventory = observe(Path.home(), kit)
    if inventory['mode'] != 'copy':
        raise Refusal('Cannot update via copy bootstrap: installation is not an established copy installation')
    commands = [installer_command(source, clients, features) for clients, features in groups(inventory)]
    if not commands:
        raise Refusal('No installed selections to update')
    entries = read_manifest(kit / 'installed.tsv')
    target = {}
    retirement = set()
    for command in commands:
        install, retired = planned_paths(command, kit)
        target.update(install)
        retirement.update(retired)
    expected = set(target)
    if not expected:
        raise Refusal('target installer yielded no supported selections')
    known_extra = {kit / RECEIPT, Path.home() / '.local/bin/pa2s', kit / 'agy-AGENTS.block.sha256'}
    if retirement & expected:
        raise Refusal('Target installer selected the same asset for install and retirement')
    for path in explicit_retire:
        if (not path.is_absolute() or path != Path(os.path.normpath(path)) or not path.is_relative_to(Path.home()) or path in expected | known_extra
                or path in retirement or path not in entries or entries[path][1] == 'retired'):
            raise Refusal(f'Explicit retirement requires an omitted, currently recorded asset: {path}')
        if any(other != path and other.is_relative_to(path) for other in expected | known_extra | set(entries)):
            raise Refusal(f'Explicit retirement cannot contain another installed asset: {path}')
        if any(path.is_relative_to(other) for other in expected | known_extra):
            raise Refusal(f'Explicit retirement cannot remove part of a selected install asset: {path}')
        retirement.add(path)
        commands[0].extend(('--retire-asset', str(path)))
    # All groups are checked against the current installation before any writes.
    for path in expected | known_extra | retirement:
        if exists(path) and (path not in entries or not unchanged(path, entries[path])):
            if path == Path.home() / '.local/bin/pa2s':
                continue  # alias never displaces a foreign command
            if path == kit / RECEIPT and receipt_owned(kit):
                continue
            raise Refusal(f'Update refused; modified or foreign asset: {path}. Resolve the occupied path explicitly before retrying.')
    omitted = sorted(path for path, entry in entries.items()
                     if entry[1] != 'retired' and path not in expected | known_extra | retirement)
    if omitted:
        paths = '\n'.join(f'  {path}' for path in omitted)
        retire_options = [option for path in (*explicit_retire, *omitted) for option in ('--retire-asset', str(path))]
        launcher = os.environ.get('PA2S_UPDATE_ENTRY')
        if launcher:
            preview = [launcher, 'update']
            if os.environ.get('PA2S_UPDATE_REF'):
                preview.extend(('--ref', os.environ['PA2S_UPDATE_REF']))
            if os.environ.get('PA2S_UPDATE_YES') == '1':
                preview.append('--yes')
            instruction = 'Run this preview:\n  ' + shlex.join([*preview, *retire_options, '--dry-run'])
        else:
            instruction = ('Rerun the original get.sh invocation, keeping its ref and source options. '
                           'Pass these options (after `sh -s --` when piping the bootstrap):\n  ' +
                           shlex.join(['--preserve-installed', *retire_options, '--dry-run']))
        raise Refusal(f'Installed assets omitted from the target:\n{paths}\n'
                      f'{instruction}\nThen repeat without --dry-run to confirm retirement. Unchanged assets are backed up; '
                      'modified or foreign assets must be resolved separately.')
    retired_before = {path: entries.get(path) for path in retirement if exists(path)}
    for command in commands:
        subprocess.run([*command, '--dry-run'], check=True, stdin=subprocess.DEVNULL)
    if dry_run:
        return
    # Keep the existing budget writer lock across all selected groups. The
    # child installers verify the same inherited descriptor before writing.
    lock = nullcontext(None)
    if (kit / 'budget_cron.py').is_file() or 'doc-harness' in inventory['features']:
        from budget_cron import budget_lock
        lock = budget_lock(kit)
    with lock as fd:
        if read_manifest(kit / 'installed.tsv') != entries:
            raise Refusal('Installation changed during update preflight; retry')
        environment = dict(os.environ)
        pass_fds = ()
        if fd is not None:
            environment['PA2S_OWNED_UPDATE_FD'] = str(fd)
            pass_fds = (fd,)
        for command in commands:
            subprocess.run(command, check=True, stdin=subprocess.DEVNULL, env=environment, pass_fds=pass_fds)
        final = observe(Path.home(), kit)
        if groups(final) != groups(inventory):
            raise Refusal('Update selection verification failed; inspect pa2s status before retrying')
        final_entries = read_manifest(kit / 'installed.tsv')
        for path in expected:
            if path not in final_entries or not unchanged(path, final_entries[path]) or not same_content(target[path], path):
                raise Refusal(f'Updated asset verification failed: {path}')
        for path in retirement:
            entry = final_entries.get(path)
            if not entry or entry[1] != 'retired' or exists(path):
                raise Refusal(f'Asset retirement verification failed: {path}')
            if path in retired_before:
                backup = Path(entry[4])
                original = retired_before[path]
                if (not entry[4] or not original or not unchanged(backup, original)):
                    raise Refusal(f'Retired asset backup verification failed: {path}')
        release = os.environ.get('PA2S_INSTALL_RELEASE')
        if release and final['release'] != release:
            raise Refusal('Installed release provenance is incomplete; inspect pa2s status before retrying')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('observe', 'publish', 'alias', 'digest', 'update', 'owns'))
    parser.add_argument('--kit', type=Path, default=Path.home() / '.config/pa2s')
    parser.add_argument('--source', type=Path)
    parser.add_argument('--start-line', type=int, default=0)
    parser.add_argument('--release', default='')
    parser.add_argument('--dashboard-clients', default='')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--expected', nargs='*', type=Path, default=[])
    parser.add_argument('--retire-assets', default='')
    args = parser.parse_args()
    try:
        if args.action == 'observe':
            print(json.dumps(observe(Path.home(), args.kit), sort_keys=True))
        elif args.action == 'digest':
            print(item_digest(args.source))
        elif args.action == 'owns':
            entry = read_manifest(args.kit / 'installed.tsv').get(args.source)
            return 0 if entry and unchanged(args.source, entry) else 1
        elif args.action == 'alias':
            install_alias(Path.home(), args.kit)
        elif args.action == 'publish':
            publish(args.kit, args.source, args.start_line, args.release, args.dashboard_clients.split(',') if args.dashboard_clients else [], args.expected)
        elif args.action == 'update':
            update(args.source, args.kit, args.dry_run, tuple(Path(path) for path in args.retire_assets.splitlines()))
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f'PA²S: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
