#!/usr/bin/env python3
"""Discover, inspect and update the installed PA²S tools."""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from collections import Counter

sys.dont_write_bytecode = True
HOME = Path.home()
KIT = HOME / '.config/pa2s'
RUNTIME_KIT = Path(os.environ.get('PA2S_HOME') or os.environ.get('MRCALL_KIT_HOME') or KIT)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from install_inventory import CLIENTS, Refusal, groups, observe, read_manifest, unchanged

BOOTSTRAP = 'https://github.com/malemi/pa2s/releases/latest/download/get.sh'
MAINTENANCE = {
    'dashboard': ('dashboard', 'dashboard', 'Manage the dashboard (start, stop, restart, status)', ('dashboard_app',)),
    'board': ('board', 'board', 'Manage the board and its optional router', ('board_app',)),
    'recall': ('recall', 'memory', 'Inspect and manage local session memory', ('memory',)),
    'env-migrate': ('env-migrate.py', None, 'Inspect and migrate legacy environment names', ()),
    'ai-budget': ('ai-budget.py', 'doc-harness', 'Inspect and refresh agent budgets', ()),
    'supervision': ('supervision/cli.py', 'supervision', 'Inspect and manage persistent supervision', ()),
    'supervision-runtime': ('supervision/runtime.py', 'supervision', 'Prepare and run the supervision runtime', ()),
}

FEATURE_RECOVERY = ('Check the configured runtime root and restore the recorded feature using the mode '
                    'and recovery instructions in Installation.')
READY, DISABLED, ABSENT, ATTENTION, UNKNOWN = 'ready', 'disabled', 'absent', 'attention required', 'unknown'
ISSUE_REASONS = {
    'receipt-unverified': 'Installation receipt is malformed, modified, foreign, or conflicts with the manifest.',
    'no-assets': 'No installed assets are recorded.',
    'dashboard-selection-unknown': 'Dashboard client selection predates installation provenance.',
    'previous-partial-install': 'An earlier installation retained unverified assets.',
    'asset-changed': 'Recorded installed assets are missing or changed.',
    'source-broken': 'Installed symlinks point to missing source assets.',
    'source-unavailable': 'A recorded source checkout is unavailable.',
    'mode-unknown': 'One installation mode could not be established.',
    'inventory-unreadable': 'Installation ownership records could not be read.',
}


def public_launcher():
    entry = shutil.which('pa2s')
    if not entry or Path(entry).resolve() != (KIT / 'pa2s').resolve():
        return False
    try:
        return (KIT / 'pa2s').read_bytes() == Path(__file__).read_bytes()
    except OSError:
        return False


def public_command(*args):
    if public_launcher():
        return shlex.join(['pa2s', *args])
    options = ['--preserve-installed', *args[1:]] if args[0] == 'update' else ['--maintenance', *args]
    return f'curl -fsSL {BOOTSTRAP} | sh -s -- ' + shlex.join(options)


def fact(state, detail, next_action=None, **data):
    return {'state': state, 'detail': detail, **data, **({'next_action': next_action} if next_action else {})}


def provider(name):
    if str(RUNTIME_KIT) not in sys.path:
        sys.path.insert(0, str(RUNTIME_KIT))
    return importlib.import_module(name)


def file_observation(path):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            return UNKNOWN
        with path.open('rb') as handle:
            return READY if handle.read(16) == b'SQLite format 3\x00' else UNKNOWN
    except FileNotFoundError:
        return ABSENT
    except OSError:
        return UNKNOWN


def public_version(inventory):
    value = inventory['version']
    return value if re.fullmatch(r'unknown|mixed|v[0-9]+\.[0-9]+\.[0-9]+|[0-9a-f]{40,64}( \(dirty\))?', value) else 'unknown'


def pending_dashboard_fence():
    path = KIT / '.dashboard-launcher-update'
    return path.exists() or path.is_symlink()


def installation_recovery(inventory):
    if pending_dashboard_fence():
        return ('A dashboard launcher transition needs recovery. Preview its ownership and then apply the preserving update.',
                [public_command('update', '--dry-run'), public_command('update')])
    conflict = ''
    if set(inventory['issue_codes']) & {'receipt-unverified', 'asset-changed', 'previous-partial-install', 'inventory-unreadable'}:
        receipt = f'Installation receipt: {KIT / "installation.json"}. ' if 'receipt-unverified' in inventory['issue_codes'] else ''
        conflict = (receipt + 'Move the conflicting asset to a safe new location outside the PA²S installation directories, '
                    'or save a separate copy and restore the exact recorded asset at its original path. Keep existing backups. '
                    f'Inspect the installation with {public_command("status")}. ')
    if inventory['selection_known'] and inventory['mode'] == 'copy':
        return (conflict + 'Inspect incomplete ownership with the preview below; resolve the reported assets before updating.',
                [public_command('update', '--dry-run')])
    selections = groups({**inventory, 'selection_known': True}) if inventory['pairs'] else []
    unknown_dashboard = 'dashboard-selection-unknown' in inventory['issue_codes']
    if unknown_dashboard:
        selections.append(('CHOOSE_CLIENTS', 'dashboard'))
    if not selections or (not inventory['selection_known'] and not unknown_dashboard):
        selections.append(('CHOOSE_CLIENTS', 'CHOOSE_FEATURES'))
    if inventory['mode'] != 'copy' and inventory.get('source_backed'):
        if inventory['mode'] != 'symlink':
            selections = [('CHOOSE_CLIENTS', 'CHOOSE_FEATURES')]
        action = ('Restore the original source checkout and resolve broken or modified assets. From the restored checkout, '
                  'confirm the source-backed selections and replace any CHOOSE placeholders before reinstalling in symlink mode.')
        commands = [shlex.join(['./install.sh', '--environment', clients, '--features', features,
                               '--mode', 'symlink', '--on-exist', 'backup', '--yes']) for clients, features in selections]
    else:
        action = (conflict + 'Resolve installation ownership and confirm all retained selections before running the relevant '
                  'commands below. Replace every CHOOSE placeholder; run no command with guessed selections.')
        commands = [f'curl -fsSL {BOOTSTRAP} | sh -s -- ' + shlex.join(['--clients', clients, '--features', features, '--yes', '--dry-run'])
                    for clients, features in selections]
        if unknown_dashboard:
            action += (' Confirm the intended dashboard clients in the dashboard-only command, preview, then repeat it without --dry-run. '
                       f'Retry the preserving preview after the explicit recovery: {public_command("update", "--dry-run")}.')
        elif conflict:
            action += f' Retry the preserving preview after resolving the conflict: {public_command("update", "--dry-run")}. '
    return action, commands


def installation_status(inventory):
    pending = pending_dashboard_fence()
    if pending:
        state = ATTENTION
    elif not (KIT / 'installed.tsv').exists() and not inventory['features']:
        state = ABSENT
    elif inventory['issues']:
        state = ATTENTION if inventory['features'] else UNKNOWN
    elif inventory['selection_known']:
        state = READY
    else:
        state = UNKNOWN
    detail = ('Dashboard launcher transition needs recovery' if pending else
              'Installed selections recorded' if state == READY else
              'Installation ownership or selections need inspection' if state == ATTENTION else
              'No recorded installation' if state == ABSENT else 'Installation could not be established')
    recovery, commands = (None, []) if state == READY else installation_recovery(inventory)
    reasons = [{'kind': code, 'detail': ISSUE_REASONS[code], 'count': count}
               for code, count in Counter(inventory['issue_codes']).items()]
    if pending:
        reasons.append({'kind': 'dashboard-launcher-recovery-pending', 'detail': 'Dashboard launcher transition needs recovery.', 'count': 1})
    result = fact(state, detail, recovery,
                  version=public_version(inventory), mode=inventory['mode'], clients=inventory['clients'],
                  features=inventory['features'], selection_known=inventory['selection_known'] and not pending,
                  issue_count=len(inventory['issues']) + int(pending), issues=reasons, recovery_commands=commands, pairs={
                      client: sorted(set(inventory['pairs'].get(client, [])) |
                                     ({'dashboard'} if client in inventory['dashboard_clients'] else set()))
                      for client in inventory['clients']})
    if inventory['source']:
        result['source'] = {key: inventory['source'][key] for key in ('revision', 'dirty')}
    return result


def memory_status(inventory, project_root, project_state):
    selected = {c for c in CLIENTS if 'memory' in inventory['pairs'].get(c, [])}
    if not selected:
        return fact(ABSENT if inventory['selection_known'] or not (KIT / 'installed.tsv').exists() else UNKNOWN,
                    'Memory feature not recorded', 'Install the optional memory feature to use recall.')
    try:
        register = provider('memory.register')
        paths = provider('memory.paths')
        slices = provider('memory.slices')
        activation = register.state()
        recorded = register.read_activated_clients()
        flag = register.flag_path().exists()
    except (ImportError, OSError, RuntimeError, ValueError, TypeError):
        return fact(UNKNOWN, 'Memory registration could not be read', 'Inspect the client hook settings or reinstall the memory feature.')
    clients = {}
    for client in CLIENTS:
        if client not in selected:
            continue
        actual = activation[client]
        if not actual['installed']:
            clients[client] = fact(ATTENTION, 'Recorded memory assets are unavailable', FEATURE_RECOVERY)
        elif not actual['enabled']:
            partial = bool(actual.get('registered_events')) or recorded.get(client, False)
            clients[client] = fact(ATTENTION if partial else DISABLED,
                                   'Registration incomplete or stale' if partial else 'Hooks are dormant',
                                   f'Ask your agent to run recall on {client}.' if partial else
                                   f'To enable automatic memory, ask your agent to run recall on {client}.')
        elif not flag:
            clients[client] = fact(ATTENTION, 'Hooks registered but activation flag absent',
                                   f'Ask your agent to run recall on {client}.')
        elif client == 'codex':
            try:
                trust = register.codex_trust(strict=True)
            except TypeError:
                clients[client] = fact(UNKNOWN, 'Installed trust provider cannot establish the record reliably',
                                       'Open Codex and review /hooks.', trust='unknown')
                continue
            except (OSError, RuntimeError, ValueError):
                trust = {'unreadable': True, 'entries': {}}
            entries = trust['entries']
            if trust['unreadable']:
                clients[client] = fact(UNKNOWN, 'Codex trust record unreadable', 'Open Codex and review /hooks.', trust='unknown')
            elif trust['missing'] or trust['disabled'] or any(
                    not isinstance(row['trusted_hash'], str) or not row['trusted_hash'] for row in entries.values()):
                clients[client] = fact(ATTENTION, 'Codex hook trust or enablement requires attention',
                                       'Open Codex and review /hooks.', trust='missing or disabled')
            else:
                clients[client] = fact(UNKNOWN, 'Trust recorded; current definition match unverified',
                                       'Review /hooks in Codex to confirm the current definitions.', trust='present, unverified')
        else:
            clients[client] = fact(READY, 'Automatic memory registration present')
    state = next((candidate for candidate in (ATTENTION, UNKNOWN, READY, DISABLED)
                  if any(row['state'] == candidate for row in clients.values())), UNKNOWN)
    store = paths.store_root()
    try:
        failures = slices.recent_hook_failures()
    except (OSError, ValueError):
        failures = None
    if failures:
        state = ATTENTION
    elif failures is None and state == READY:
        state = UNKNOWN
    # Do not open the catalog or project databases, even read-only: SQLite can create sidecars.
    project_store = (file_observation(paths.project_db_path(project_root, ensure=False))
                     if project_root is not None else 'not applicable' if project_state == 'not applicable' else UNKNOWN)
    catalog = file_observation(paths.catalog_db_path(ensure=False))
    next_action = (f'For detailed hook failures and recording history, run {public_command("recall", "status")}; it may import sessions.'
                   if failures is None or failures or catalog != ABSENT else None)
    return fact(state, 'Local registration and store presence', next_action, clients=clients,
                recent_hook_failures=failures, project_store=project_store, catalog=catalog,
                recording_history=UNKNOWN if store.exists() else ABSENT)


def service_status(inventory, feature):
    if feature == 'dashboard' and pending_dashboard_fence():
        return fact(UNKNOWN, 'Dashboard launcher transition needs recovery',
                    f'Run the preserving preview: {public_command("update", "--dry-run")}')
    if feature not in inventory['features']:
        return fact(ABSENT if inventory['selection_known'] or not (KIT / 'installed.tsv').exists() else UNKNOWN,
                    f'{feature.capitalize()} feature not recorded')
    try:
        path = verified_maintenance_path(feature)
    except (OSError, ValueError, Refusal):
        return fact(ATTENTION, 'Recorded feature entry point or required asset unavailable or changed', FEATURE_RECOVERY)
    status_command = public_command(feature, *(['router'] if feature == 'board' else []), 'status')
    try:
        if feature == 'board':
            result = provider('board_app.router').status_router()
        else:
            # The dashboard's verified process identity is tied to its actual
            # installed launcher. Use its credential-free, read-only CLI.
            probe = subprocess.run([sys.executable, '-B', str(path), '--json', 'status'],
                                   capture_output=True, text=True, timeout=30)
            if probe.returncode:
                raise ValueError('dashboard status failed')
            result = json.loads(probe.stdout)
        if not isinstance(result, dict):
            raise ValueError('invalid service status record')
    except (ImportError, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        return fact(UNKNOWN, 'Service record invalid or unreadable', f'Inspect the service with: {status_command}')
    if result.get('running'):
        runtime = fact(READY, 'Running')
    elif result.get('stale'):
        runtime = fact(ATTENTION, 'Stale service record', f'Inspect the service with: {status_command}')
    elif result.get('startup_supported') is False:
        runtime = fact(DISABLED, 'Stopped (startup requires Linux /proc)')
    else:
        runtime = fact(DISABLED, 'Stopped')
    if feature == 'board':
        store = file_observation(provider('board_app.store').default_board_home() / 'board.sqlite3')
        state = ATTENTION if result.get('stale') else UNKNOWN if store == UNKNOWN else READY
        return fact(state, 'Board available without the optional relay', runtime.get('next_action'), relay=runtime, store=store)
    return runtime


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, timeout=30,
                          env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'LC_ALL': 'C'})


def project_status():
    try:
        result = git('rev-parse', '--show-toplevel')
        if result.returncode:
            if 'not a git repository' in result.stderr:
                return fact('not applicable', 'Outside a Git project'), None
            return fact(UNKNOWN, 'Git project could not be resolved'), None
        root = Path(result.stdout.rstrip('\n')).resolve()
        # Ordinary checkouts and linked worktrees can be resolved without the memory catalog.
        common_result = git('rev-parse', '--path-format=absolute', '--git-common-dir')
        common = Path(common_result.stdout.rstrip('\n')).resolve() if common_result.returncode == 0 else None
        memory_root = common.parent if common and common.name == '.git' else None
        profile_path = root / 'docs/.doc-profile'
        if not profile_path.exists() and not profile_path.is_symlink():
            return fact(ABSENT, 'Git project without PA²S documentation profile',
                        'Ask your agent to set up this Git project with pa2s-init.'), memory_root
        if not profile_path.is_file():
            return fact(ATTENTION, 'Documentation profile is not a readable file',
                        'Ask your agent to inspect the documentation profile.'), memory_root
        checker = RUNTIME_KIT / 'doc-check.py'
        if not checker.is_file():
            return fact(UNKNOWN, 'Documentation checker unavailable', 'Install or update the doc-harness feature.'), memory_root
        spec = importlib.util.spec_from_file_location('pa2s_doc_check', checker)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        profile, errors, _ = module.read_profile(root)
        try:
            version = int(profile.get('harness_version', ''))
        except ValueError:
            version = None
        if errors:
            action = ('Update PA²S and restart the client.' if version and version > module.HARNESS_VERSION else
                      'Ask your agent to inspect the documentation profile and run pa2s-init if migration is supported.')
            return fact(ATTENTION, 'Documentation profile is incompatible or invalid', action,
                        profile_version=version, installed_harness=module.HARNESS_VERSION), memory_root
        facts = module.startup_facts(root, profile)
        gate = subprocess.run([sys.executable, str(checker), '--repo', str(root), '--json'],
                              capture_output=True, text=True, timeout=90)
        mechanical = json.loads(gate.stdout)
        clean = mechanical['mechanical_gate'] == 'clean' and gate.returncode == 0
        baseline = facts['baseline']
        state = UNKNOWN if facts['git_errors'] else (READY if clean and baseline['valid'] else ATTENTION)
        return fact(state, 'Documentation mechanical check ' + ('clean' if clean else 'requires attention'),
                    'Ask your agent to inspect the documentation gate with doc-start.' if state != READY else None,
                    profile_version=version, mechanical_gate='clean' if clean else 'failed',
                    baseline_valid=baseline['valid'], content_drift_commits=baseline['content_drift_commits'],
                    working_tree=facts['working_tree'], open_plan_count=len(facts['open_plans']),
                    open_issue_count=len(facts['open_issues'])), memory_root
    except (OSError, subprocess.SubprocessError, ImportError, RuntimeError, ValueError, TypeError, KeyError):
        return fact(UNKNOWN, 'Project health could not be read', 'Ask your agent to inspect doc-start.'), None


def status(inventory):
    project, memory_root = project_status()
    return {'installation': installation_status(inventory), 'memory': memory_status(inventory, memory_root, project['state']),
            'board': service_status(inventory, 'board'), 'dashboard': service_status(inventory, 'dashboard'),
            'project': project}


def print_status(result):
    installation = result['installation']
    print(f"PA²S {installation['version']} ({installation['mode']})")
    print('Clients: ' + (', '.join(installation['clients']) or 'none recorded'))
    print('Features: ' + (', '.join(installation['features']) or 'none recorded'))
    for name in ('installation', 'memory', 'board', 'dashboard', 'project'):
        row = result[name]
        print(f"{name.capitalize()}: {row['state']} — {row['detail']}")
        if name == 'installation':
            for issue in row['issues']:
                print(f"  {issue['detail']} ({issue['count']})")
        if name == 'memory':
            for client, item in row.get('clients', {}).items():
                print(f"  {client}: {item['state']} — {item['detail']}")
                if item.get('next_action'):
                    print('    ' + item['next_action'])
            if 'project_store' in row:
                print(f"  Project store: {row['project_store']}; recent hook failures: {row['recent_hook_failures'] if row['recent_hook_failures'] is not None else 'unknown'}")
        if name == 'board' and row.get('relay'):
            print(f"  Store: {row['store']}; relay: {row['relay']['state']}")
        if name == 'project' and 'working_tree' in row:
            tree = row['working_tree']
            print(f"  Baseline valid: {row['baseline_valid']}; content commits behind: {row['content_drift_commits']}; "
                  f"changes: {tree['staged']} staged, {tree['unstaged']} unstaged, {tree['untracked']} untracked; "
                  f"open plans: {row['open_plan_count']}")
        if row.get('next_action'):
            print('  ' + row['next_action'])
        for command in row.get('recovery_commands', []):
            print('  ' + command)


def symlink_update(inventory, selections, args):
    source = inventory['source'] or {}
    checkout = source.get('checkout')
    if not checkout or not source.get('revision'):
        raise Refusal(f'Source checkout cannot be established. Restore its location first, then inspect: {public_command("status")}')
    if args.retire_asset:
        raise Refusal('--retire-asset is supported only for preserving copy updates.')
    print('Source-backed installation. Close affected coding sessions and stop running kit services before updating.')
    if 'dashboard' in inventory['features']:
        print('  ' + public_command('dashboard', 'stop'))
    if 'board' in inventory['features']:
        print('  ' + public_command('board', 'router', 'stop'))
    for issue in installation_status(inventory)['issues']:
        print(issue['detail'])
    print('Run these commands in your terminal after resolving any local checkout changes:')
    print('  cd ' + shlex.quote(checkout))
    ref = args.ref or os.environ.get('PA2S_REF')
    if ref:
        print('  git fetch origin ' + shlex.quote(ref))
        print('  git switch --detach FETCH_HEAD')
    else:
        print('  git pull --ff-only')
    for clients, features in selections:
        print('  ' + shlex.join(['./install.sh', '--environment', clients, '--features', features,
                                '--mode', 'symlink', '--on-exist', 'backup', '--yes']))
    print('Restart the affected clients and review Codex /hooks if definitions changed.')
    return 0


def update(inventory, args):
    pending = pending_dashboard_fence()
    if not pending:
        if inventory is None:
            inventory = observe(HOME, KIT)
        try:
            selections = groups(inventory)
        except Refusal:
            report = installation_status(inventory)
            raise Refusal('\n'.join(['Installed selection is inconclusive.',
                                    *(item['detail'] for item in report['issues']), report['next_action'],
                                    *report['recovery_commands']])) from None
        if not selections or inventory['mode'] not in ('copy', 'symlink'):
            action, recovery = installation_recovery(inventory)
            raise Refusal('\n'.join([action, *recovery]))
    ref = args.ref if args.ref is not None else os.environ.get('PA2S_REF') or None
    if ref is not None and (not ref or ref.startswith('-')):
        raise Refusal('Provide a nonempty Git ref, for example --ref main.')
    if any('\n' in path or '\r' in path or not path for path in args.retire_asset):
        raise Refusal('--retire-asset requires a nonempty path without line breaks.')
    if not pending and inventory['mode'] == 'symlink':
        return symlink_update(inventory, selections, args)
    command = ['sh']
    with tempfile.TemporaryDirectory(prefix='pa2s-update-') as directory:
        bootstrap = Path(directory) / 'get.sh'
        source = os.environ.get('PA2S_SOURCE_DIR')
        if source:
            shutil.copyfile(Path(source) / 'get.sh', bootstrap)
        else:
            repo = os.environ.get('PA2S_REPO', 'malemi/pa2s')
            if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
                raise Refusal('PA2S_REPO must be a GitHub owner/repository.')
            url = f'https://github.com/{repo}/releases/latest/download/get.sh'
            if shutil.which('curl'):
                download = ['curl', '-fsSL', '--connect-timeout', '10', '--max-time', '120', '-o', str(bootstrap), url]
            elif shutil.which('wget'):
                download = ['wget', '-q', '--timeout=30', '-O', str(bootstrap), url]
            else:
                raise Refusal('Install curl or wget to download updates.')
            print('Downloading PA²S update bootstrap...', file=sys.stderr, flush=True)
            result = subprocess.run(download, timeout=150)
            if result.returncode or not bootstrap.is_file() or not bootstrap.stat().st_size:
                print('pa2s: download failed; the installed kit has not been changed. Retry when online.', file=sys.stderr)
                return result.returncode if result.returncode > 0 else 1
        command.extend([str(bootstrap), '--preserve-installed'])
        if args.ref is not None:
            command.extend(['--ref', args.ref])
        if args.yes:
            command.append('--yes')
        if args.dry_run:
            command.append('--dry-run')
        for path in args.retire_asset:
            command.extend(['--retire-asset', path])
        launcher = 'pa2s' if public_launcher() else ''
        environment = {**os.environ, 'PA2S_UPDATE_ENTRY': launcher, 'PA2S_UPDATE_REF': ref or '',
                       'PA2S_UPDATE_YES': '1' if args.yes else '0',
                       'PA2S_PUBLIC_MAINTENANCE': '1' if launcher else '0'}
        result = subprocess.run(command, env=environment)
        return result.returncode if result.returncode >= 0 else 128 - result.returncode


def verified_maintenance_path(name):
    relative, _, _, dependencies = MAINTENANCE[name]
    path = RUNTIME_KIT / relative
    entries = read_manifest(RUNTIME_KIT / 'installed.tsv')
    for required in (path, *(RUNTIME_KIT / value for value in dependencies)):
        entry = entries.get(required)
        if not entry or not unchanged(required, entry):
            raise Refusal('The installed command or a required asset is missing or changed.')
    if not path.is_file():
        raise Refusal('The installed command is unavailable.')
    return path


def maintenance_command(argv):
    name, *arguments = argv
    _, feature, _, _ = MAINTENANCE[name]
    try:
        path = verified_maintenance_path(name)
    except (OSError, ValueError, Refusal) as error:
        print(f'pa2s {name}: {error}', file=sys.stderr)
        print(f'Inspect installation ownership and follow the reported recovery:\n  {public_command("status")}', file=sys.stderr)
        if feature:
            inventory = observe(HOME, KIT)
            if feature not in inventory['features']:
                print(f'To add the optional {feature} feature, preview the selected clients first:', file=sys.stderr)
                if inventory['source_backed']:
                    checkout = (inventory['source'] or {}).get('checkout')
                    if not checkout or not inventory['clients']:
                        print('Restore the original source checkout and confirm the installed clients before adding this feature.', file=sys.stderr)
                        return 1
                    print('  cd ' + shlex.quote(checkout), file=sys.stderr)
                    print('  ' + shlex.join(['./install.sh', '--environment', ','.join(inventory['clients']),
                                             '--features', feature, '--mode', 'symlink', '--on-exist', 'backup',
                                             '--yes', '--dry-run']), file=sys.stderr)
                else:
                    print(f'  curl -fsSL {BOOTSTRAP} | sh -s -- --features {shlex.quote(feature)} --dry-run', file=sys.stderr)
                print('If the selected clients are correct, repeat without --dry-run.', file=sys.stderr)
            elif inventory['mode'] == 'copy':
                print('An installed feature requires attention. Preview the preserving update:', file=sys.stderr)
                print('  ' + public_command('update', '--dry-run'), file=sys.stderr)
        return 1
    os.execv(sys.executable, [sys.executable, '-B', str(path), *(arguments or ([] if name == 'ai-budget' else ['--help']))])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in MAINTENANCE:
        return maintenance_command(argv)
    parser = argparse.ArgumentParser(prog='pa2s', description=__doc__,
                                     epilog='Ask your agent "I want to do a pa2s tutorial". Type $pa2s- in Codex or /pa2s- in other clients.')
    parser.add_argument('--version', action='store_true', help='Show the locally established installed version')
    commands = parser.add_subparsers(dest='command')
    commands.add_parser('help', help='Discover available maintenance commands')
    for name, (_, _, description, _) in MAINTENANCE.items():
        commands.add_parser(name, help=description + f'; see pa2s {name} --help')
    status_parser = commands.add_parser('status', help='Inspect installation and project health without changes')
    status_parser.add_argument('--json', action='store_true', help='Emit structured status')
    update_parser = commands.add_parser('update', help='Update verified installed selections')
    update_parser.add_argument('--ref', help='Select a Git ref instead of the default release')
    update_parser.add_argument('--yes', '-y', action='store_true', help='Non-interactive update')
    update_parser.add_argument('--dry-run', action='store_true', help='Preview changes without installing')
    update_parser.add_argument('--retire-asset', action='append', default=[], metavar='PATH',
                               help='Explicitly retire an omitted owned asset; repeat for additional paths')
    args = parser.parse_args(argv)
    if not args.version and args.command in (None, 'help'):
        parser.print_help()
        return 0
    os.environ['GIT_OPTIONAL_LOCKS'] = '0'
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    inventory = None if args.command == 'update' and not args.version and pending_dashboard_fence() else observe(HOME, KIT)
    if args.version:
        print(public_version(inventory))
        return 0
    if args.command == 'status':
        result = status(inventory)
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            print_status(result)
        return 0
    try:
        return update(inventory, args)
    except Refusal as error:
        print(f'pa2s: update could not proceed. {error}', file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError):
        print(f'pa2s: update could not proceed. Check network and installation permissions, then run:\n  {public_command("update", "--dry-run")}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
