#!/usr/bin/env python3
"""Migrate the kit's environment names in a shell or selected shell profiles."""

import argparse
import importlib
from contextlib import nullcontext
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


NAMES = {
    'MRCALL_KIT_' + suffix: 'PA2S_' + suffix
    for suffix in ('HOME', 'DIR', 'MEMORY_HOME', 'BOARD_HOME', 'DASHBOARD_HOME',
                   'MEMORY_SLICE_TIMEOUT', 'OPENCODE_RUN_TIMEOUT_MS', 'SESSION_MEMORY',
                   'SESSION_MEMORY_THRESHOLD_TOKENS', 'SESSION_MEMORY_AGY_HEADLESS_CHECKPOINT')
}
NAMES.update({
    'MRCALL_' + suffix: 'PA2S_' + suffix
    for suffix in ('SUPERVISION_LEDGER', 'SUPERVISION_RUNTIME', 'SUPERVISION_REVIEW_COMMAND',
                   'SCOPE_GUARD_CORE', 'VERIFICATION_WARNINGS_STATE', 'MEMORY_DEBUG',
                   'DOC_HARNESS_TEMPLATE', 'DOC_COMPAT_TIMEOUT', 'AUTO_AV_SELECTOR')
})
NAMES['MRCALL_AI_KIT_OPENROUTER_API'] = 'PA2S_OPENROUTER_API'
IDENTIFIER = re.compile(rb'[A-Za-z_][A-Za-z_0-9]*')
KNOWN = {name.encode() for name in (*NAMES, *NAMES.values())}
DECLARATIONS = {b'export', b'unset', b'readonly', b'local', b'typeset', b'declare', b'read', b'printenv'}
RESERVED = {b'if', b'elif', b'else', b'then', b'while', b'until', b'do', b'time'}


def arithmetic_identifiers(source, opening):
    """Recognize names in a balanced arithmetic expression, including bare references."""
    found = []
    depth = 2
    pos = opening + 2
    quote = None
    complex_expression = False
    while pos < len(source):
        char = source[pos:pos + 1]
        if quote is not None:
            if char == quote:
                quote = None
            elif char == b'\\' and quote != b"'":
                pos += 1
        elif char in (b"'", b'"', b'`'):
            complex_expression = True
            quote = char
        elif char == b'\\':
            complex_expression = True
            pos += 1
        elif source[pos:pos + 2] == b'$(':
            complex_expression = True
        elif char == b'(':
            depth += 1
        elif char == b')':
            depth -= 1
            if depth == 0:
                if complex_expression:
                    if any(token[0].decode() in NAMES for token in IDENTIFIER.finditer(source, opening + 2, pos)):
                        raise ValueError('complex arithmetic using a kit variable; review this profile manually')
                    return pos + 1, []
                return pos + 1, found
        elif (match := IDENTIFIER.match(source, pos)):
            if match[0] in KNOWN:
                if source[pos - 1:pos] == b'#' and source[pos - 2:pos - 1].isdigit():
                    raise ValueError('ambiguous arithmetic literal; review this profile manually')
                found.append((match.start(), match.end(), match[0]))
            pos = match.end()
            continue
        pos += 1
    raise ValueError('unterminated arithmetic expression; review this profile manually')


def substitution_end(source, pos, backticks):
    """Skip a quoted command substitution; don't rewrite its nested shell code."""
    start = pos + (1 if backticks else 2)
    current = start
    depth = 1
    quote = None
    while current < len(source):
        char = source[current:current + 1]
        if char == b'\\' and quote != b"'":
            current += 2
            continue
        if backticks and char == b'`':
            depth = 0
        elif quote is not None:
            if char == quote:
                quote = None
        elif char in (b"'", b'"'):
            quote = char
        elif not backticks:
            if char == b'(':
                depth += 1
            elif char == b')':
                depth -= 1
        if depth == 0:
            if any(token[0].decode() in NAMES for token in IDENTIFIER.finditer(source, start, current)):
                raise ValueError('kit variable in a quoted command substitution; review this profile manually')
            return current + 1
        current += 1
    raise ValueError('unterminated command substitution; review this profile manually')


def check_array_subscript(source, opening, *, compound_entry=False):
    """Subscripts can evaluate bare names or use literal associative keys."""
    pos = opening + 1
    depth = 1
    quote = None
    while pos < len(source):
        char = source[pos:pos + 1]
        if char == b'\\' and quote != b"'":
            pos += 2
            continue
        if quote != b"'" and (char == b'`' or source[pos:pos + 2] == b'$('):
            pos = substitution_end(source, pos, char == b'`')
            continue
        if quote is not None:
            if char == quote:
                quote = None
        elif char in (b"'", b'"', b'`'):
            quote = char
        elif char == b'[':
            depth += 1
        elif char == b']':
            depth -= 1
            if depth == 0:
                break
        pos += 1
    if compound_entry and source[pos + 1:pos + 2] != b'=' and source[pos + 1:pos + 3] != b'+=':
        return []
    # Bash determines the meaning of this syntax at runtime. Do not rename
    # only a declaration while leaving an index that still reads its old name.
    tokens = []
    for token in IDENTIFIER.finditer(source, opening + 1, pos):
        if token[0].decode() in NAMES:
            raise ValueError('kit variable in array subscript; review this profile manually')
        if token[0] in KNOWN:
            tokens.append((token.start(), token.end(), token[0]))
    return tokens


def shell_identifiers(source):
    """Find assignments, declarations and expansions, leaving literal text alone."""
    found = []
    pos = 0
    quote = None
    word_start = command_start = True
    declaration = env_assignments = False
    command = None
    expect_name = skip_word = False
    compound_depth = 0
    heredocs = []
    legacy_names = {name.encode() for name in NAMES}
    while pos < len(source):
        char = source[pos:pos + 1]
        if command in (b'eval', b'let', b'sh-code') and (match := IDENTIFIER.match(source, pos)):
            if match[0] in legacy_names:
                raise ValueError('kit variable in dynamic shell or arithmetic code; review this profile manually')
        if quote == b"'":
            if char == quote:
                quote = None
            pos += 1
            continue
        if char == b'\\':
            if source[pos + 1:pos + 2] != b'\n':
                if quote is None and word_start:
                    command_start = False
                word_start = False
            pos += 2
            continue
        if char == quote:
            quote = None
            pos += 1
            continue
        if source[pos:pos + 3] == b'$((' or (quote is None and source[pos:pos + 2] == b'(('):
            start = pos + 1 if char == b'$' else pos
            pos, tokens = arithmetic_identifiers(source, start)
            found.extend(tokens)
            word_start = command_start = False
            continue
        if char == b'`' or (quote == b'"' and source[pos:pos + 2] == b'$('):
            pos = substitution_end(source, pos, char == b'`')
            word_start = command_start = False
            continue
        if quote is None and char in (b"'", b'"'):
            if word_start:
                if not skip_word and (declaration or expect_name):
                    match = IDENTIFIER.match(source, pos + 1)
                    if match and source[match.end():match.end() + 1] == b'[':
                        found.extend(check_array_subscript(source, match.end()))
                    if match and match[0] in KNOWN and source[match.end():match.end() + 1] in (char, b'='):
                        found.append((match.start(), match.end(), match[0]))
                    elif expect_name and source[pos + 1:pos + 2] in (b'$', b'`'):
                        raise ValueError('dynamic variable-name argument; review this profile manually')
                if not declaration:
                    command_start = False
                expect_name = skip_word = False
            quote = char
            word_start = False
            pos += 1
            continue
        if char == b'$':
            if expect_name and word_start:
                raise ValueError('dynamic variable-name argument; review this profile manually')
            end = pos + 1
            if source[end:end + 1] == b'{':
                end += 1
                if source[end:end + 1] in (b'!', b'#'):
                    end += 1
            match = IDENTIFIER.match(source, end)
            if match:
                if source[pos + 1:pos + 2] == b'{' and source[match.end():match.end() + 1] == b'[':
                    found.extend(check_array_subscript(source, match.end()))
                if match[0] in KNOWN:
                    found.append((match.start(), match.end(), match[0]))
                pos = match.end()
            else:
                pos += 1
            if quote is None and word_start:
                command_start = False
            word_start = False
            continue
        if quote is not None:
            pos += 1
            continue
        if char == b'#' and word_start:
            end = source.find(b'\n', pos)
            pos = len(source) if end < 0 else end
            continue
        if source[pos:pos + 3] == b'<<<':
            word_start = True
            pos += 3
            continue
        if source[pos:pos + 2] == b'<<':
            match = re.match(rb'<<(-?)[ \t]*(?:\'([^\'\n]+)\'|"([^"\n]+)"|([A-Za-z_0-9]+))', source[pos:])
            if not match:
                raise ValueError('unsupported here-document delimiter; review this profile manually')
            heredocs.append((match[2] or match[3] or match[4], bool(match[1]), bool(match[2] or match[3])))
            pos += len(match[0])
            word_start = False
            continue
        if char == b'\n' and heredocs:
            pos += 1
            for delimiter, strip_tabs, literal in heredocs:
                while pos < len(source):
                    end = source.find(b'\n', pos)
                    end = len(source) if end < 0 else end
                    line = source[pos:end]
                    pos = end + 1
                    if (line.lstrip(b'\t') if strip_tabs else line) == delimiter:
                        break
                    if not literal and any(name in line for name in legacy_names):
                        raise ValueError('kit variable in a here-document; review this profile manually')
                else:
                    raise ValueError('unterminated here-document; review this profile manually')
            heredocs.clear()
            word_start = command_start = True
            declaration = env_assignments = expect_name = skip_word = False
            command = None
            continue
        if char in b' \t\r':
            word_start = True
        elif char in b'\n;|&()':
            if char == b'(' and (compound_depth or source[pos - 1:pos] == b'='):
                compound_depth += 1
            elif char == b')' and compound_depth:
                compound_depth -= 1
            word_start = command_start = True
            declaration = env_assignments = expect_name = skip_word = False
            command = None
        elif compound_depth and word_start and char == b'[':
            found.extend(check_array_subscript(source, pos, compound_entry=True))
            word_start = command_start = False
        elif word_start and command_start and char == b'[':
            command = b'[[' if source[pos:pos + 2] == b'[[' else b'['
            pos += len(command)
            word_start = command_start = False
            continue
        elif word_start and char == b'-' and (option := re.match(rb'-[A-Za-z]+(?=\s|$)', source[pos:])):
            if command in (b'[[', b'[', b'test', b'printf') and option[0] == b'-v':
                expect_name = True
            elif command == b'read' and option[0] in (b'-p', b'-u', b'-t', b'-n', b'-N', b'-d', b'-i'):
                skip_word = True
            elif command in (b'sh', b'bash', b'zsh', b'ksh', b'dash') and b'c' in option[0][1:]:
                command = b'sh-code'
            pos += len(option[0])
            word_start = False
            continue
        elif word_start and (match := IDENTIFIER.match(source, pos)):
            name = match[0]
            if source[match.end():match.end() + 1] == b'[':
                found.extend(check_array_subscript(source, match.end()))
            assignment = source[match.end():match.end() + 1] == b'='
            if name in KNOWN:
                if not skip_word and (expect_name or declaration or ((command_start or env_assignments) and assignment)):
                    found.append((match.start(), match.end(), name))
                elif name in legacy_names and command not in (b'echo', b'printf') and not skip_word:
                    raise ValueError('kit variable in ambiguous bare shell syntax; review this profile manually')
            if assignment and (command_start or declaration or env_assignments):
                value = re.match(rb"(?:['\"])?([A-Za-z_][A-Za-z_0-9]*)(?:['\"])?(?=\s|[;|&)]|$)", source[match.end() + 1:])
                if value and value[1] in legacy_names:
                    raise ValueError('kit variable used as an indirect name; review this profile manually')
            if command_start and not assignment:
                declaration = name in DECLARATIONS
                env_assignments = name == b'env'
                command_start = name in RESERVED
                if not command_start:
                    command = name
            elif env_assignments and not assignment:
                env_assignments = False
            expect_name = skip_word = False
            pos = match.end()
            word_start = False
            continue
        else:
            if word_start and char != b'!':
                command_start = False
                expect_name = skip_word = False
            word_start = False
        pos += 1
    if quote is not None or heredocs:
        raise ValueError('unterminated shell quote or here-document; review this profile manually')
    return found


def profiles(paths):
    if paths:
        selected = [Path(path).expanduser().absolute() for path in paths]
    else:
        home = Path.home()
        zdot = Path(os.environ.get('ZDOTDIR') or home).expanduser().absolute()
        defaults = [home / name for name in ('.profile', '.bash_profile', '.bash_login', '.bashrc')]
        defaults += [zdot / name for name in ('.zshenv', '.zprofile', '.zshrc', '.zlogin')]
        selected = [path for path in defaults if os.path.lexists(path)]
    resolved = []
    for path in selected:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) and info.st_uid != os.getuid():
            if paths:
                raise ValueError(f'{path}: foreign profile symlink')
            print(f'Skipped foreign profile symlink {path}; pass its real target explicitly to review it.')
            continue
        try:
            resolved.append(path.resolve(strict=True))
        except FileNotFoundError:
            if paths or not path.is_symlink():
                raise
            print(f'Skipped dangling profile symlink {path}; repair the link or pass its real target.')
    return list(dict.fromkeys(resolved))


def inspect_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise ValueError(f'{path}: use a regular, user-owned, non-hardlinked profile')
    source = path.read_bytes()
    if not any(name in source for name in KNOWN):
        return info, source, []
    try:
        return info, source, shell_identifiers(source)
    except ValueError as error:
        raise ValueError(f'{path}: {error}') from error


def unchanged(path, info, before):
    current = path.lstat()
    return (stat.S_ISREG(current.st_mode) and current.st_uid == info.st_uid and
            current.st_nlink == 1 and os.path.samestat(info, current) and
            current.st_mode == info.st_mode and path.read_bytes() == before)


def replace_file(path, info, before, after):
    if not unchanged(path, info, before):
        raise ValueError(f'{path}: changed since preview; retry')
    fd, temporary = tempfile.mkstemp(prefix='.pa2s-env-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(after)
            stream.flush()
            if os.fstat(stream.fileno()).st_gid != info.st_gid:
                os.fchown(stream.fileno(), -1, info.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
            os.fsync(stream.fileno())
        if not unchanged(path, info, before):
            raise ValueError(f'{path}: changed since preview; retry')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def plan_files(paths, include_home):
    entries = [(path, *inspect_file(path)) for path in dict.fromkeys(paths)]
    names = {name.decode() for _, _, _, tokens in entries for _, _, name in tokens}
    conflicts = [old + ' / ' + new for old, new in NAMES.items() if old in names and new in names]
    if conflicts:
        raise ValueError('Both names occur in selected profiles; reconcile before migrating: ' + ', '.join(conflicts))
    mappings = {old.encode(): new.encode() for old, new in NAMES.items()
                if include_home or old != 'MRCALL_KIT_HOME'}
    planned = []
    for path, info, source, tokens in entries:
        updated = source
        renamed = set()
        for start, end, name in reversed(tokens):
            if name in mappings:
                updated = updated[:start] + mappings[name] + updated[end:]
                renamed.add(name.decode())
        if renamed:
            planned.append((path, info, source, updated, sorted(renamed)))
    return planned, not include_home and 'MRCALL_KIT_HOME' in names


def shell_code(include_home):
    conflicts = [f'[ -n "${{{old}:-}}" ] && [ -n "${{{new}:-}}" ] && [ "${old}" != "${new}" ]'
                 for old, new in NAMES.items()]
    for index, (old, new) in enumerate(NAMES.items()):
        print(('if ' if index == 0 else 'elif ') + conflicts[index] + '; then')
        print(f"  printf '%s\\n' 'Conflicting {old} / {new}; resolve before migrating.' >&2")
        print('  false')
    print('else')
    for old, new in NAMES.items():
        print(f'  if [ "${{{old}+set}}" = set ]; then')
        print(f'    if [ -z "${{{new}:-}}" ]; then export {new}="${old}"; fi')
        if old == 'MRCALL_KIT_HOME' and not include_home:
            print('    if [ -n "${PA2S_HOME:-}" ] && [ "$PA2S_HOME" != "$HOME/.config/pa2s" ]; then')
            print('      export MRCALL_KIT_HOME="$PA2S_HOME"')
            print("      printf '%s\\n' 'Custom HOME alias retained; migrate repository blocks before using --include-home.' >&2")
            print('    else unset MRCALL_KIT_HOME; fi')
        else:
            print(f'    unset {old}')
        print('  fi')
    print('  true\nfi')


def cron_command(args, **kwargs):
    return subprocess.run(['crontab', *args], capture_output=True, timeout=10,
                          env={**os.environ, 'LC_ALL': 'C'}, **kwargs)


def read_crontab():
    try:
        result = cron_command(['-l'])
    except FileNotFoundError:
        return None
    if result.returncode == 0:
        return result.stdout.decode('utf-8', 'surrogateescape')
    if result.returncode == 1 and b'no crontab for' in result.stderr.lower():
        return None
    raise RuntimeError(f'Cannot read crontab (exit {result.returncode})')


def cron_helpers(kit, *, preserve_supervision=False):
    budget = kit / 'budget_cron.py'
    supervision = kit / 'supervision' / 'cron.py'
    if budget.is_file():
        sys.path.insert(0, str(kit))
        module = importlib.import_module('budget_cron')
        if not callable(getattr(module, 'rename_environment', None)):
            raise RuntimeError('Update the installed doc-harness before renaming budget cron settings')
        yield module, kit
    if supervision.is_file() and not preserve_supervision:
        sys.path.insert(0, str(supervision.parent))
        module = importlib.import_module('cron')
        if not callable(getattr(module, 'rename_environment', None)):
            raise RuntimeError('Update the installed supervision feature before renaming supervision cron settings')
        yield module, str(supervision.with_name('cli.py'))


def rename_cron(content, helpers):
    if content is not None:
        for helper, owner in helpers:
            content = helper.rename_environment(content, owner)
    return content


def migrate(args):
    planned, held_home = ([], False) if args.cron_only else plan_files(profiles(args.files), args.include_home)
    kit = Path(os.environ.get('PA2S_HOME') or os.environ.get('MRCALL_KIT_HOME') or Path.home() / '.config/pa2s').expanduser().absolute()
    helpers = list(cron_helpers(kit, preserve_supervision=args.preserve_supervision_cron)) if args.cron else []
    if args.cron and not helpers:
        print('No supported kit cron helpers installed.')
    if args.cron_only and args.apply:
        preview = read_crontab() if helpers else None
        if rename_cron(preview, helpers) == preview:
            print('No cron names to migrate.')
            return 0
    if helpers:
        lock = importlib.import_module('cron_lock').mutation_lock() if args.apply else nullcontext()
    else:
        lock = nullcontext()
    with lock:
        before = read_crontab() if helpers else None
        after = rename_cron(before, helpers)
        for path, info, source, _, _ in planned:
            if not unchanged(path, info, source):
                raise ValueError(f'{path}: changed since preview; retry')
        if held_home:
            print('Legacy HOME retained in profiles; migrate old repository blocks before --include-home.')
        for path, info, source, updated, names in planned:
            if args.apply:
                replace_file(path, info, source, updated)
            print(f'{"Migrated" if args.apply else "Would migrate"} {path}: ' + ', '.join(names))
        if after != before:
            if args.apply:
                if read_crontab() != before:
                    raise RuntimeError('Crontab changed since preview; retry')
                result = cron_command(['-'], input=after.encode('utf-8', 'surrogateescape'))
                if result.returncode:
                    raise RuntimeError(f'Cannot write crontab (exit {result.returncode})')
            print(f'{"Migrated" if args.apply else "Would migrate"} kit-owned cron environment names.')
        if not planned and after == before:
            print('No environment names to migrate.')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='*', help='shell profile paths (default: existing Bash and Zsh startup profiles)')
    parser.add_argument('--apply', action='store_true', help='apply the previewed changes')
    parser.add_argument('--shell', action='store_true', help='print shell code for eval or source')
    parser.add_argument('--cron', action='store_true', help='also rename verified kit-owned cron assignments')
    parser.add_argument('--cron-only', action='store_true', help='rename verified kit-owned cron assignments without editing shell profiles')
    parser.add_argument('--preserve-supervision-cron', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--include-home', action='store_true', help='retire the old HOME alias after updating repository blocks')
    args = parser.parse_args()
    if args.preserve_supervision_cron and not args.cron_only:
        parser.error('--preserve-supervision-cron applies only to installer cron migration')
    if args.cron_only:
        if args.files or args.include_home:
            parser.error('--cron-only does not read or edit shell profiles')
        args.cron = True
    if args.shell:
        if args.files or args.apply or args.cron:
            parser.error('--shell is separate from profile and cron migration')
        shell_code(args.include_home)
        return 0
    try:
        return migrate(args)
    except (OSError, ValueError, ImportError, RuntimeError, subprocess.SubprocessError) as error:
        print(f'PA²S environment migration refused: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
