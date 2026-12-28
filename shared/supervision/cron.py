from contextlib import contextmanager, nullcontext
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

try:
    from .store import StateCommittedError, StoreError, normalize_binding_input
    from .cron_lock import BUSY, mutation_lock as _mutation_lock, rename_environment_token
except ImportError:
    from store import StateCommittedError, StoreError, normalize_binding_input
    from cron_lock import BUSY, mutation_lock as _mutation_lock, rename_environment_token


@contextmanager
def mutation_lock(held=None):
    with _mutation_lock(held, error_type=StoreError) as lock:
        yield lock


def _with_ledger_problems(error, ledger_problems):
    """error itself when there is nothing to add, or a StoreError wrapping it whose own message includes
    every accumulated ledger problem. Several exception types (subprocess.TimeoutExpired, OSError) build
    __str__ from attributes other than .args, so mutating .args would leave str(error) -- what the CLI (and
    any other caller) actually prints -- unchanged; wrapping instead always carries them, whatever error's
    type. A caller distinguishes the two cases: `wrapped = _with_ledger_problems(error, ledger_problems)`,
    `raise` (bare) when `wrapped is error`, else `raise wrapped from error`."""
    if not ledger_problems:
        return error
    return StoreError(f'{error}; ledger problems: ' + '; '.join(ledger_problems))


CRON_PREFIX = '# pa2s:supervision:'
LEGACY_CRON_PREFIX = '# mrcall-ai-kit:supervision:'


def marker_prefix(marker):
    return next((prefix for prefix in (CRON_PREFIX, LEGACY_CRON_PREFIX) if marker.startswith(prefix)), None)


def default_cli_path():
    module_cli = Path(__file__).with_name('cli.py').absolute()
    invoked = Path(sys.argv[0]).absolute()
    if invoked.is_file() and invoked.resolve() == module_cli.resolve():
        return invoked
    return module_cli


def cli_aliases(cli_path):
    """The installed command and verified predecessor symlink sources."""
    cli = Path(cli_path).absolute()
    aliases = {str(cli)}
    if cli.is_symlink():
        aliases.add(str(cli.resolve()))
    manifest = cli.parent.parent / 'installed.tsv'
    if (manifest.is_file() and not manifest.is_symlink()
            and manifest.stat().st_uid == os.getuid() and manifest.stat().st_nlink == 1):
        for line in manifest.read_text().splitlines():
            fields = line.split('\t')
            if len(fields) >= 4 and fields[1] == 'symlink' and fields[2] == str(cli):
                source = Path(fields[3])
                if source.is_absolute() and source.name == 'cli.py':
                    aliases.add(str(source))
    return aliases


class Cron:
    def __init__(self, state_dir, cli_path=None, interpreter=None, runner=None, env=None):
        self.state_dir = str(Path(state_dir).absolute())
        self.cli_path = str(Path(cli_path or default_cli_path()).absolute())
        self.interpreter = str(Path(interpreter or sys.executable).absolute())
        self.runner = runner or subprocess.run
        self.env = env
        self.key = hashlib.sha256(self.state_dir.encode()).hexdigest()[:16]
        self.start = CRON_PREFIX + self.key + ':start'
        self.legacy_start = LEGACY_CRON_PREFIX + self.key + ':start'
        self.end = CRON_PREFIX + self.key + ':end'
        self.legacy_end = LEGACY_CRON_PREFIX + self.key + ':end'

    def command(self, codex_path=None, claude_path=None, claude_config_dir=None, xdg_state_home=None, board_home=None):
        env_map = os.environ if self.env is None else self.env
        home = str(Path(env_map.get('HOME') or str(Path.home())).absolute())
        codex_home = str(Path(env_map.get('CODEX_HOME', Path(home) / '.codex')).absolute())
        path = os.defpath
        if codex_path is None:
            discovered = shutil.which('codex', path=env_map.get('PATH'))
            if discovered is not None:
                codex_path = str(Path(discovered).absolute())
        xdg_val = xdg_state_home if xdg_state_home is not None else env_map.get('XDG_STATE_HOME')
        board_val = board_home if board_home is not None else (
            env_map.get('PA2S_BOARD_HOME') or env_map.get('MRCALL_KIT_BOARD_HOME'))
        xdg_str = str(Path(xdg_val).expanduser().absolute()) if xdg_val else ''
        board_str = str(Path(board_val).expanduser().absolute()) if board_val else ''
        if any(c in home + codex_home + path + self.cli_path + self.state_dir + self.interpreter + (codex_path or '') + xdg_str + board_str for c in '\n\r'):
            raise StoreError('cron environment and paths must not contain newlines')
        if not Path(self.interpreter).is_file() or not Path(self.cli_path).is_file():
            raise StoreError('cron requires existing absolute interpreter and CLI')
        args = ['/usr/bin/env', '-i', 'HOME=' + home, 'CODEX_HOME=' + codex_home, 'PATH=' + path]
        if xdg_str:
            args.append('XDG_STATE_HOME=' + xdg_str)
        if board_str:
            args.append('PA2S_BOARD_HOME=' + board_str)
        args.extend([self.interpreter, self.cli_path, '--state-dir', self.state_dir])
        if codex_path:
            if not Path(codex_path).is_absolute():
                raise StoreError('codex-path must be absolute')
            args += ['--codex-path', codex_path]
        if claude_path:
            # The variable is passed on only when the account sets it: setting it, even to the default directory, makes the
            # client look for its own configuration file inside that directory instead of in the home directory.
            env_map = os.environ if self.env is None else self.env
            config = claude_config_dir or env_map.get('CLAUDE_CONFIG_DIR')
            config = str(Path(config).absolute()) if config else ''
            if not Path(claude_path).is_absolute() or any(c in claude_path + config for c in '\n\r'):
                raise StoreError('Claude executable/config must be absolute paths without newlines')
            if config:
                env_end = args.index(self.interpreter)
                args.insert(env_end, 'CLAUDE_CONFIG_DIR=' + config)
            args += ['--claude-path', claude_path]
        args += ['tick']
        return '* * * * * ' + shlex.join(args).replace('%', '\\%') + ' >/dev/null 2>&1'

    def render(self, existing, enabled, codex_path=None, claude_path=None):
        lines = existing.splitlines(keepends=True)
        kept = []
        inside = None
        found = False
        previous = []
        for line in lines:
            marker = line.rstrip('\r\n')
            if marker in (self.start, self.legacy_start):
                if inside or found:
                    raise StoreError('duplicate or nested owned cron block')
                inside = self.end if marker == self.start else self.legacy_end
                found = True
            elif marker in (self.end, self.legacy_end):
                if inside != marker:
                    raise StoreError('malformed owned cron block')
                inside = None
            elif not inside:
                kept.append(line)
            else:
                previous.append(line.rstrip('\r\n'))
        if inside:
            raise StoreError('unterminated owned cron block')
        result = ''.join(kept)
        if enabled:
            config = None
            xdg_prev = None
            board_prev = None
            if previous:
                if len(previous) != 1 or _owned_state(previous[0], self.cli_path, self.key) != self.state_dir:
                    raise StoreError('unrecognized owned cron command; preserve and diagnose')
                tokens = shlex.split(previous[0][len('* * * * * '):].replace('\\%', '%'))
                if codex_path is None and '--codex-path' in tokens:
                    codex_path = tokens[tokens.index('--codex-path') + 1]
                if claude_path is None and '--claude-path' in tokens:
                    claude_path = tokens[tokens.index('--claude-path') + 1]
                    config = next((x.split('=', 1)[1] for x in tokens if x.startswith('CLAUDE_CONFIG_DIR=')), None)
                xdg_prev = next((x.split('=', 1)[1] for x in tokens if x.startswith('XDG_STATE_HOME=')), None)
                board_prev = next((x.split('=', 1)[1] for x in tokens
                                   if x.startswith(('PA2S_BOARD_HOME=', 'MRCALL_KIT_BOARD_HOME='))), None)
            if result and not result.endswith('\n'):
                result += '\n'
            env_map = os.environ if self.env is None else self.env
            result += (
                self.start + '\n'
                + self.command(
                    codex_path,
                    claude_path,
                    config,
                    xdg_state_home=env_map.get('XDG_STATE_HOME') or xdg_prev,
                    board_home=env_map.get('PA2S_BOARD_HOME') or env_map.get('MRCALL_KIT_BOARD_HOME') or board_prev,
                )
                + '\n' + self.end + '\n'
            )
        return result

    def _read(self):
        env_map = os.environ if self.env is None else self.env
        read = self.runner(['crontab', '-l'], text=True, capture_output=True, timeout=10, env={**env_map, 'LC_ALL': 'C'})
        if read.returncode and not (read.returncode == 1 and 'no crontab for' in read.stderr.lower()):
            raise StoreError('cannot read crontab: ' + read.stderr.strip())
        return read.stdout if read.returncode == 0 else ''

    def apply(self, enabled, dry_run=False, codex_path=None, claude_path=None, *, _lock=None):
        with nullcontext() if dry_run else mutation_lock(_lock):
            return self._apply(enabled, dry_run, codex_path, claude_path)

    def _apply(self, enabled, dry_run, codex_path, claude_path):
        existing = self._read()
        rendered = self.render(existing, enabled, codex_path, claude_path)
        if not dry_run and rendered != existing:
            result = self.runner(['crontab', '-'], input=rendered, text=True, capture_output=True, timeout=10)
            if result.returncode:
                raise StoreError('cannot install crontab: ' + result.stderr.strip())
        return {'enabled': enabled, 'changed': rendered != existing, 'dry_run': dry_run, 'crontab': rendered, 'previous': existing}

    def _block_parts(self, content):
        self.render(content, False)
        lines = content.splitlines(keepends=True)
        start = None
        for index, line in enumerate(lines):
            if line.rstrip('\r\n') in (self.start, self.legacy_start):
                start = index
            elif line.rstrip('\r\n') in (self.end, self.legacy_end):
                return ''.join(lines[:start]), ''.join(lines[start:index + 1]), ''.join(lines[index + 1:])
        return content, '', ''

    def restore(self, previous, installed, *, _lock=None):
        with mutation_lock(_lock):
            return self._restore(previous, installed)

    def _restore(self, previous, installed):
        current = self._read()
        prefix, block, suffix = self._block_parts(current)
        _, old_block, _ = self._block_parts(previous)
        if current == installed:
            restored = previous
        elif block == old_block:
            return {'restored': True, 'crontab': current}
        elif block != self._block_parts(installed)[1]:
            raise StoreError('supervision cron block changed during launch; preserved current crontab')
        else:
            if current.startswith(installed):
                prefix, suffix = previous, current[len(installed):]
            else:
                prefix += old_block
            if suffix and prefix and not prefix.endswith('\n'):
                prefix += '\n'
            restored = prefix + suffix
        result = self.runner(['crontab', '-'], input=restored, text=True, capture_output=True, timeout=10)
        if result.returncode:
            raise StoreError('cannot restore crontab: ' + result.stderr.strip())
        return {'restored': True, 'crontab': restored}


def activate(store, transport, data, cron=None, dry_run=False, codex_path=None, claude_path=None, *, _lock=None):
    with nullcontext() if dry_run else mutation_lock(_lock) as lock:
        return _activate(store, transport, data, cron, dry_run, codex_path, claude_path, lock)


def _activate(store, transport, data, cron, dry_run, codex_path, claude_path, lock):
    store.current()
    norm = normalize_binding_input(data)
    if store.schema_version < 3 and norm['cross_runtime']:
        raise StoreError('this state root uses schema 2 and supports single-runtime bindings only: use a new state root (--state-dir) for cross-runtime bindings')
    for participant in norm['participants']:
        runtime = participant['runtime']
        session = participant['session_id']
        tr = transport(runtime) if callable(transport) else transport
        metadata = tr.metadata(session)
        if metadata.get('id') != session or metadata.get('canAcceptDirectInput') is not True or metadata.get('parentThreadId'):
            raise StoreError('activation requires exact root sessions accepting direct input: ' + session)
    cron = cron or Cron(store.root)
    env_map = os.environ if getattr(cron, 'env', None) is None else cron.env
    paths = {'codex_path': codex_path}
    if 'claude' in norm['runtimes'] or claude_path is not None:
        executable = claude_path or shutil.which('claude', path=env_map.get('PATH'))
        if executable is None:
            raise StoreError('Claude executable unavailable for cron')
        paths['claude_path'] = str(Path(executable).absolute())
    preview = cron.apply(True, dry_run=True, **paths)
    if dry_run:
        return preview
    ledger_problems = []
    try:
        try:
            binding = store.bind(data)
        except StateCommittedError as bind_committed:
            # The bind committed; the ledger's own bookkeeping around it is the only part that failed, so
            # the binding is live and activation goes on with the record the commit actually produced.
            # bind_committed.result is that record, read inside the same transaction before the ledger
            # failure -- not a second, fallible read that could itself fail and leave activation with
            # neither a result nor a way to recover one from a state that is, in fact, already committed.
            # The problem is kept, not dropped: it surfaces on a successful return and is folded into any
            # later exception's own message, whatever that exception's type, so it is never lost on the way out.
            binding = bind_committed.result
            ledger_problems.append(f'bind: {bind_committed}')
        # Decided from bind()'s own report of what it did inside its own write lock, not from a status
        # read taken before it ran: a concurrent activation that wins the race between that earlier read
        # and this call's own bind() must never be detached by the loser's own cron failure, and this
        # call must roll back only an activation it just performed itself.
        activated_here = bool(binding.get('reactivated'))
        try:
            installed = cron.apply(True, _lock=lock, **paths)
        except Exception as cron_error:
            if activated_here:
                try:
                    store.detach({'id': binding['id'], 'reason': 'cron activation failed'},
                                 rollback_generation=binding['generation'])
                except StateCommittedError as detach_committed:
                    # The rollback itself committed; keep that problem too, instead of losing it.
                    ledger_problems.append(f'detach: {detach_committed}')
            raise cron_error
    except Exception as error:
        wrapped = _with_ledger_problems(error, ledger_problems)
        if wrapped is error:
            raise
        raise wrapped from error
    result = {'binding': binding, 'cron': installed}
    if ledger_problems:
        result['ledger_problems'] = ledger_problems
    return result


def deactivate(store, cron=None, dry_run=False):
    with nullcontext() if dry_run else mutation_lock() as lock:
        return _deactivate(store, cron, dry_run, lock)


def _deactivate(store, cron, dry_run, lock):
    cron = cron or Cron(store.root)
    if dry_run:
        return cron.apply(False, dry_run=True)
    ledger_problems = []
    try:
        for binding in store.status()['bindings']:
            if binding['status'] == 'active':
                try:
                    store.detach({'id': binding['id'], 'reason': 'supervision deactivated'})
                except StateCommittedError as committed:
                    # The detach committed; count this binding as detached and keep going, but do not drop
                    # the ledger's own problem around it.
                    ledger_problems.append(f'{store.root}:{binding["id"]}: {committed}')
        result = cron.apply(False, _lock=lock)
    except Exception as error:
        # Whatever raised here -- a non-committed detach failure or any exception from cron.apply, not only
        # the crontab refusal it may itself raise -- carries the accumulated ledger problems in its own
        # message, never losing them.
        wrapped = _with_ledger_problems(error, ledger_problems)
        if wrapped is error:
            raise
        raise wrapped from error
    if ledger_problems:
        result['ledger_problems'] = ledger_problems
    return result


def _owned_state(command, cli_path, key, *, aliases=None):
    if not command.startswith('* * * * * '):
        return None
    try:
        tokens = shlex.split(command[len('* * * * * '):].replace('\\%', '%'))
    except ValueError:
        return None
    if tokens[:2] != ['/usr/bin/env', '-i'] or tokens[-3:] != ['tick', '>/dev/null', '2>&1']:
        return None
    i = 2
    environment = {}
    while i < len(tokens) and '=' in tokens[i] and not tokens[i].startswith('/'):
        name, value = tokens[i].split('=', 1)
        if name == 'MRCALL_KIT_BOARD_HOME':
            name = 'PA2S_BOARD_HOME'
        if name not in ('HOME', 'CODEX_HOME', 'PATH', 'CLAUDE_CONFIG_DIR', 'XDG_STATE_HOME', 'PA2S_BOARD_HOME') or name in environment:
            return None
        environment[name] = value
        i += 1
    if not {'HOME', 'CODEX_HOME', 'PATH'}.issubset(environment):
        return None
    allowed_cli = cli_aliases(cli_path) if aliases is None else aliases
    if len(tokens) < i + 7 or not Path(tokens[i]).is_absolute() or tokens[i + 1] not in allowed_cli or tokens[i + 2] != '--state-dir':
        return None
    state = tokens[i + 3]
    flags = tokens[i + 4:-3]
    seen = set()
    if len(flags) % 2:
        return None
    for flag, value in zip(flags[::2], flags[1::2]):
        if flag not in ('--codex-path', '--claude-path') or flag in seen or not Path(value).is_absolute():
            return None
        seen.add(flag)
    if not Path(state).is_absolute() or hashlib.sha256(state.encode()).hexdigest()[:16] != key:
        return None
    return state


def rename_environment(existing, cli_path):
    """Convert only independently verified supervision cron markers, assignments and CLI paths."""
    cli_path = str(Path(cli_path).absolute())
    lines = existing.splitlines(keepends=True)
    seen = set()
    aliases = cli_aliases(cli_path)
    for i, line in enumerate(lines):
        marker = line.rstrip('\r\n')
        prefix = marker_prefix(marker)
        if prefix is None or not marker.endswith(':start') or i + 1 >= len(lines):
            continue
        key = marker[len(prefix):-len(':start')]
        command = lines[i + 1]
        state = _owned_state(command.rstrip('\r\n'), cli_path, key, aliases=aliases)
        if state is None and not any(alias in command for alias in aliases):
            continue
        if (len(key) != 16 or any(c not in '0123456789abcdef' for c in key) or key in seen
                or i + 2 >= len(lines) or lines[i + 2].rstrip('\r\n') != prefix + key + ':end'
                or state is None):
            raise StoreError('unrecognized owned supervision cron block; preserved crontab')
        seen.add(key)
        lines[i + 1] = rename_environment_token(
            command, 'MRCALL_KIT_BOARD_HOME', 'PA2S_BOARD_HOME', error_type=StoreError)
        command_body = lines[i + 1].rstrip('\r\n')
        tokens = shlex.split(command_body[len('* * * * * '):].replace('\\%', '%'))
        cli_index = tokens.index('--state-dir') - 1
        if tokens[cli_index] != cli_path:
            tokens[cli_index] = cli_path
            newline = lines[i + 1][len(command_body):]
            lines[i + 1] = '* * * * * ' + shlex.join(tokens[:-2]).replace('%', '\\%') + ' >/dev/null 2>&1' + newline
        if prefix == LEGACY_CRON_PREFIX:
            lines[i] = CRON_PREFIX + line[len(prefix):]
            lines[i + 2] = CRON_PREFIX + lines[i + 2][len(prefix):]
    return ''.join(lines)


def deactivate_owned(cli_path=None, runner=None, dry_run=False):
    with nullcontext() if dry_run else mutation_lock():
        return _deactivate_owned(cli_path, runner, dry_run)


def _deactivate_owned(cli_path, runner, dry_run):
    try:
        from .store import Store
    except ImportError:
        from store import Store
    cli_path = str(Path(cli_path or default_cli_path()).absolute())
    runner = runner or subprocess.run
    try:
        read = runner(['crontab', '-l'], text=True, capture_output=True, timeout=10, env={**os.environ, 'LC_ALL': 'C'})
    except FileNotFoundError:
        return {'state_dirs': [], 'changed': False, 'dry_run': dry_run, 'cron_unavailable': True}
    if read.returncode and not (read.returncode == 1 and 'no crontab for' in read.stderr.lower()):
        raise StoreError('cannot read crontab: ' + read.stderr.strip())
    existing = read.stdout if read.returncode == 0 else ''
    lines = existing.splitlines(keepends=True)
    remove = set()
    states = []
    malformed = []
    aliases = cli_aliases(cli_path)
    for i, line in enumerate(lines):
        marker = line.rstrip('\r\n')
        prefix = marker_prefix(marker)
        if prefix is None or not marker.endswith(':start'):
            continue
        key = marker[len(prefix):-len(':start')]
        valid = len(key) == 16 and all(c in '0123456789abcdef' for c in key)
        end = prefix + key + ':end'
        if not valid or i + 2 >= len(lines) or lines[i + 2].rstrip('\r\n') != end:
            malformed.append(i + 1)
            continue
        state = _owned_state(lines[i + 1].rstrip('\r\n'), cli_path, key, aliases=aliases)
        if state is not None:
            states.append(state)
            remove.update((i, i + 1, i + 2))
    for index, line in enumerate(lines):
        if index not in remove and any(alias in line for alias in aliases) and not line.lstrip().startswith('#'):
            raise StoreError('unrecognized cron command references this CLI; preserved all entries; manual reconciliation required at line ' + str(index + 1))
    states = list(dict.fromkeys(states))
    result = {'state_dirs': states, 'changed': bool(remove), 'dry_run': dry_run, 'preserved_malformed_blocks': malformed}
    if dry_run:
        return result
    detached = []
    ledger_problems = []
    try:
        for state in states:
            if not (Path(state) / 'state.sqlite3').is_file():
                raise StoreError('owned cron state is missing; cron preserved; already detached states=' + repr(detached) + ': ' + state)
            try:
                store = Store(state)
            except Exception as error:
                raise StoreError('cannot open owned state; cron preserved; already detached states=' + repr(detached) + ': ' + str(error)) from error
            try:
                for binding in store.status()['bindings']:
                    if binding['status'] == 'active':
                        try:
                            store.detach({'id': binding['id'], 'reason': 'installed supervision CLI deactivated'})
                        except StateCommittedError as committed:
                            # The detach committed; count this binding as detached and keep going, but do
                            # not drop the ledger's own problem around it.
                            ledger_problems.append(f'{state}:{binding["id"]}: {committed}')
                detached.append(state)
            except Exception as error:
                raise StoreError('deactivation failed; cron preserved; already detached states=' + repr(detached) + ': ' + str(error)) from error
            finally:
                store.close()
        if remove:
            rendered = ''.join(line for i, line in enumerate(lines) if i not in remove)
            write = runner(['crontab', '-'], input=rendered, text=True, capture_output=True, timeout=10)
            if write.returncode:
                raise StoreError('bindings detached but owned cron removal failed; retain helpers: ' + write.stderr.strip())
    except Exception as error:
        # Whatever raised here -- a missing later state root, a non-committed detach failure, or any
        # exception from the crontab runner itself (a TimeoutExpired or OSError, not only a refused write)
        # -- carries every ledger problem accumulated so far in its own message, never losing them.
        wrapped = _with_ledger_problems(error, ledger_problems)
        if wrapped is error:
            raise
        raise wrapped from error
    if ledger_problems:
        result['ledger_problems'] = ledger_problems
    return result
