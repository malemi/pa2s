import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile


WARNINGS = 'verification-warnings'
REMINDER = 'lead-reminder'  # Claude Code only


def base():
    return Path.home() / '.config/pa2s/verification-warnings'


def adapter(runtime, notice=WARNINGS):
    return base() / runtime / (notice + ('.ts' if runtime == 'opencode' else '.py'))


def command(runtime, notice=WARNINGS):
    # Python exits with status 2 when the script is missing, and the clients take 2 as an order to block.
    if notice == REMINDER:
        return 'python3 -I -S "' + str(adapter(runtime, notice)) + '" 2>/dev/null; exit 0'
    return 'python3 "' + str(adapter(runtime)) + '"; exit 0'


def definition(runtime, notice=WARNINGS):
    return {'type': 'command', 'command': command(runtime, notice), 'timeout': 1 if notice == REMINDER else 10}


def owned(hook, runtime, notice):
    """Whether the kit registered this hook, also before its command ended in `exit 0`."""
    present = command(runtime, notice)
    return hook.get('type') == 'command' and hook.get('command') in (present, present.removesuffix('; exit 0'))


def config(runtime):
    return Path.home() / ('.claude/settings.json' if runtime == 'claude' else '.codex/hooks.json')


def plugin():
    return Path.home() / '.config/opencode/plugins/pa2s-verification-warnings.ts'


def legacy_plugin():
    return plugin().with_name('mrcall-verification-warnings.ts')


def owned_plugin(path):
    return path.is_symlink() and path.lstat().st_uid == os.getuid() and path.resolve(strict=False) == adapter('opencode').resolve(strict=False)


def read(runtime):
    path = config(runtime)
    value = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(value, dict) or not isinstance(value.get('hooks', {}), dict):
        raise ValueError('malformed hook configuration')
    for groups in value.get('hooks', {}).values():
        if not isinstance(groups, list):
            raise ValueError('malformed hook groups')
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get('hooks'), list) or any(not isinstance(hook, dict) for hook in group['hooks']):
                raise ValueError('malformed hook handlers')
    return value


def events(runtime, notice):
    if notice == REMINDER:
        return ['PostToolBatch', 'UserPromptSubmit']
    return ['PreToolUse', 'SessionEnd'] if runtime == 'claude' else ['PreToolUse']


def enabled(runtime, notice=WARNINGS):
    if runtime == 'opencode':
        return any(owned_plugin(path) for path in (plugin(), legacy_plugin()))
    return any(owned(hook, runtime, notice) for group in read(runtime).get('hooks', {}).get(events(runtime, notice)[0], []) for hook in group['hooks'])


def mutate(runtime, enable, dry, notice=WARNINGS):
    if runtime == 'opencode':
        target = plugin()
        legacy = legacy_plugin()
        owned_active, owned_legacy = owned_plugin(target), owned_plugin(legacy)
        if enable:
            if (target.exists() or target.is_symlink()) and not owned_active:
                raise ValueError('foreign plugin preserved: ' + str(target))
            if not dry:
                if not owned_active:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.symlink_to(adapter(runtime))
                if owned_legacy:
                    legacy.unlink()
        elif not dry:
            for path, is_owned in ((target, owned_active), (legacy, owned_legacy)):
                if is_owned:
                    path.unlink()
        return
    value = read(runtime)
    original = json.dumps(value, sort_keys=True)
    hooks = value.get('hooks', {})
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            remaining = [hook for hook in group['hooks'] if not owned(hook, runtime, notice)]
            if remaining:
                groups.append({**group, 'hooks': remaining})
            elif remaining == group['hooks']:
                groups.append(group)
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if enable:
        for event in events(runtime, notice):
            hooks.setdefault(event, []).append({'hooks': [definition(runtime, notice)]})
    if hooks:
        value['hooks'] = hooks
    else:
        value.pop('hooks', None)
    if not dry and json.dumps(value, sort_keys=True) != original:
        path = config(runtime)
        if path.is_symlink():
            raise ValueError('symlink configuration preserved')
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.verification-warnings-')
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(value, stream, indent=2)
                stream.write('\n')
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)


def clear(runtime, notice=WARNINGS):
    if notice == REMINDER:
        counts = base() / 'state' / REMINDER
        if counts.is_dir():
            shutil.rmtree(counts)
        return
    backend = base() / 'verification_warnings.py'
    spec = importlib.util.spec_from_file_location('verification_warnings', backend)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for binding in module.status():
        if binding.get('runtime') == runtime:
            module.unbind(runtime, binding['session'])


def main():
    parser = argparse.ArgumentParser(description='Manage optional advisory verification hooks.')
    parser.add_argument('runtime', choices=['claude', 'codex', 'opencode'])
    parser.add_argument('action', choices=['on', 'off', 'status', 'unregister'])
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--notice', choices=[WARNINGS, REMINDER], default=WARNINGS,
                        help='which notice on, off and status act on; unregister removes both')
    args = parser.parse_args()
    if args.notice == REMINDER and args.runtime != 'claude':
        parser.error('the lead reminder exists only for claude')
    label = args.notice.replace('-', ' ')
    try:
        installed = adapter(args.runtime, args.notice).is_file()
        if args.action == 'status':
            state = 'registered' if enabled(args.runtime, args.notice) else 'installed, dormant' if installed else 'not installed'
            if args.runtime == 'codex' and state == 'registered':
                state += '; trust unverified (confirm in /hooks)'
            note = 'reports what the kit registered, not what the client loaded'
            print(label + ' for ' + args.runtime + ': ' + state + ' [' + note + ']')
            return 0
        if args.action == 'on' and not installed:
            raise ValueError('adapter not installed')
        both = args.action == 'unregister' and args.runtime == 'claude'
        for notice in [WARNINGS, REMINDER] if both else [args.notice]:
            mutate(args.runtime, args.action == 'on', args.dry_run, notice)
            if args.action != 'on' and not args.dry_run:
                clear(args.runtime, notice)
        print(label + ' for ' + args.runtime + ': ' + ('would ' if args.dry_run else '') + ('registered' if args.action == 'on' else 'disabled'))
        return 0
    except Exception as exc:
        print(str(exc), file=os.sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
