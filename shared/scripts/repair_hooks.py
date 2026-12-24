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

KIT = Path.home() / '.config/mrcall-ai-kit'
WARNINGS = 'verification-warnings/'
CLIENTS = {
    'claude': ('.claude/settings.json', [WARNINGS + 'claude/verification-warnings.py', 'router-hook.py', 'reread-hook.py']),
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


def repair(client, dry_run):
    name, scripts = CLIENTS[client]
    path = (Path.home() / name).resolve()  # a settings file that is a link stays one
    if not path.is_file():
        return
    settings = json.loads(path.read_text(encoding='utf-8'))
    ours = {str(KIT / script): script for script in scripts}
    found = [(ours[script_of(hook)], hook) for groups in settings.get('hooks', {}).values() for group in groups
             for hook in group.get('hooks', []) if script_of(hook) in ours]
    # An older register.py, which `--on-exist skip` leaves in place, could no longer switch the corrected form off.
    manager = KIT / WARNINGS / 'register.py'
    if manager.is_file() and manager.read_bytes() != Path(__file__).with_name('verification_warnings_register.py').read_bytes():
        if any(script.startswith(WARNINGS) for script, _ in found):
            print(f'  warn     {client}: the verification-warnings hook can still stop the client when its script is missing; '
                  'install that feature again with --on-exist backup', file=sys.stderr)
        found = [(script, hook) for script, hook in found if not script.startswith(WARNINGS)]
    if not found:
        return
    for _, hook in found:
        hook['command'] += '; exit 0'
        hook.setdefault('timeout', 10)
    if not dry_run:
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix='.mrcall-hooks-')
        try:
            with os.fdopen(handle, 'w', encoding='utf-8') as stream:
                stream.write(json.dumps(settings, indent=2, ensure_ascii=False) + '\n')
            shutil.copymode(path, temporary)
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
    print(f'  {"[dry]   " if dry_run else "hooks   "} {client}: a missing script can no longer stop the client: '
          + ', '.join(sorted({script for script, _ in found})))
    if client == 'codex':
        print('           Codex runs a changed hook only once you trust it again in /hooks.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('client', choices=CLIENTS)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        repair(args.client, args.dry_run)
    except (OSError, ValueError, AttributeError, TypeError) as error:
        sys.exit(f'  warn     {args.client}: its registered hooks could not be read or corrected: {error}')
