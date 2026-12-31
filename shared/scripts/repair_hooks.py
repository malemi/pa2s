#!/usr/bin/env python3
"""Correct the hooks that an earlier kit registered in a form that can stop the client.

Python exits with status 2 when its script is missing, and Claude Code and Codex take status 2 as
an order to block. The installer runs this on every update. To the kit's own commands, where they
stand, it adds `; exit 0`, and a time limit if they have none. It changes nothing else.
"""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile

KIT = Path.home() / '.config/pa2s'
WARNINGS = 'verification-warnings/'
CLIENTS = {
    'claude': ('.claude/settings.json', [WARNINGS + 'claude/verification-warnings.py', 'reread-hook.py']),
    'codex': ('.codex/hooks.json', [WARNINGS + 'codex/verification-warnings.py']),
}


def script_of(hook):
    """The script that this hook runs, when the command is only that and so passes its exit status on."""
    try:
        words = shlex.split(hook.get('command') or '')
    except ValueError:
        return None
    if len(words) != 2 or not words[0].endswith('python3'):
        return None
    return os.path.expandvars(os.path.expanduser(words[1]))


def older_hooks(client):
    """The settings file, its content, and each hook in it that can stop the client, after the script that it runs."""
    name, scripts = CLIENTS[client]
    path = (Path.home() / name).resolve()  # a settings file that is a link stays one
    settings = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    ours = {str(KIT / script): script for script in scripts}
    return path, settings, [(ours[script_of(hook)], hook) for groups in settings.get('hooks', {}).values() for group in groups
                            for hook in group.get('hooks', []) if script_of(hook) in ours]


def save_settings(path, settings, dry_run, before):
    if not dry_run:
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix='.pa2s-hooks-')
        try:
            with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                stream.write(json.dumps(settings, indent=2, ensure_ascii=False) + '\n')
            shutil.copymode(path, temporary)
            if path.read_bytes() != before:
                raise ValueError(f"{path} changed while editing hooks. Retry the installer.")
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


def remove_router_hooks(settings, kit):
    hooks = settings.get('hooks', {})
    groups = hooks.get('UserPromptSubmit', [])
    if not isinstance(groups, list):
        raise ValueError('Expected a list of Claude UserPromptSubmit hooks')

    def owned(hook):
        if hook.get('type') != 'command':
            return False
        command = hook.get('command', '').removesuffix('; exit 0')
        return command.startswith('python3 ') and script_of({'command': command}) == str(kit / 'router-hook.py')

    changed = False
    for group in groups[:]:
        items = group.get('hooks', [])
        kept = [hook for hook in items if not owned(hook)]
        if len(kept) != len(items):
            changed = True
            if kept:
                group['hooks'] = kept
            else:
                groups.remove(group)
    if changed and not groups:
        del hooks['UserPromptSubmit']
    return changed


def router_flag(kit):
    path = kit / 'router.on'
    if path.is_symlink() or path.exists():
        info = path.lstat()
        if path.is_symlink() or not path.is_file() or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_size:
            raise ValueError(f'Unexpected router flag at {path}. Preserve it elsewhere and retry.')
        return path
    return None


def retire_router(kit, dry_run):
    from install_inventory import exists, read_manifest, unchanged
    script = kit / 'router-hook.py'
    row = read_manifest(kit / 'installed.tsv').get(script)
    if not row or row[1] == 'retired':
        return
    if exists(script) and not unchanged(script, row):
        raise ValueError(f'Modified or foreign {script}. Preserve it elsewhere and retry.')
    flag = router_flag(kit)
    paths = {Path.home() / '.claude/settings.json'}
    if os.environ.get('CLAUDE_CONFIG_DIR'):
        paths.add(Path(os.environ['CLAUDE_CONFIG_DIR']).expanduser() / 'settings.json')
    changes = {}
    for path in paths:
        if not exists(path):
            continue
        path = path.resolve(strict=True)
        info = path.stat()
        if not path.is_file() or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError(f'Cannot safely edit {path}. Resolve ownership and retry.')
        before = path.read_bytes()
        settings = json.loads(before)
        if remove_router_hooks(settings, kit):
            changes[path] = settings, before
    for path, (settings, before) in changes.items():
        save_settings(path, settings, dry_run, before)
        print(f'  {"would remove" if dry_run else "removed"} Claude model router hook from {path}')
    if flag:
        if not dry_run and router_flag(kit):
            flag.unlink()
        print(f'  {"would remove" if dry_run else "removed"} {flag}')


def repair(client, dry_run, on_exist):
    path, settings, found = older_hooks(client)
    # An older register.py, which `--on-exist skip` leaves in place, could no longer switch the corrected form off.
    # With another choice the installer has replaced it by now; a dry run only says that it would.
    manager = KIT / WARNINGS / 'register.py'
    replaced = dry_run and on_exist != 'skip'
    if not replaced and manager.is_file() and manager.read_bytes() != Path(__file__).with_name('verification_warnings_register.py').read_bytes():
        if any(script.startswith(WARNINGS) for script, _ in found):
            print(f'  warn     {client}: the verification-warnings hook can still stop the client when its script is missing; '
                  'run the update again with --on-exist backup', file=sys.stderr)
        found = [(script, hook) for script, hook in found if not script.startswith(WARNINGS)]
    if not found:
        return
    before = path.read_bytes()
    for _, hook in found:
        hook['command'] += '; exit 0'
        hook.setdefault('timeout', 10)
    save_settings(path, settings, dry_run, before)
    print(f'  {"[dry]   " if dry_run else "hooks   "} {client}: a missing script can no longer stop the client: '
          + ', '.join(sorted({script for script, _ in found})))
    if client == 'codex':
        print('           Codex runs a changed hook only once you trust it again in /hooks.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('client', choices=CLIENTS)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--on-exist', help='what the installer does with a file that is already there')
    parser.add_argument('--has-older-warnings', action='store_true',
                        help='change nothing; exit with 0 when an older verification-warnings hook is registered')
    parser.add_argument('--retire-router', action='store_true')
    parser.add_argument('--kit', type=Path, default=KIT)
    args = parser.parse_args()
    try:
        if args.retire_router:
            retire_router(args.kit, args.dry_run)
            sys.exit(0)
        if args.has_older_warnings:
            sys.exit(0 if any(script.startswith(WARNINGS) for script, _ in older_hooks(args.client)[2]) else 1)
        repair(args.client, args.dry_run, args.on_exist)
    except (OSError, ValueError, AttributeError, TypeError, RuntimeError) as error:
        sys.exit(f'  warn     {args.client}: its registered hooks could not be read or corrected: {error}')
