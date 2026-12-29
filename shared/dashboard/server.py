"""Local-only stdlib HTTP server and lifecycle manager for PA²S operator dashboard."""
import argparse
import contextlib
import fcntl
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import io
import json
import os
import pwd
from pathlib import Path
import secrets
import shlex
import shutil
import select
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

try:
    from . import data as dash_data
    from . import ui as dash_ui
except ImportError:
    import data as dash_data
    import ui as dash_ui


MAX_BODY_BYTES = 1024 * 1024  # 1 MiB cap for local POST payloads
COOKIE_NAME = 'pa2s_dash'
SENSITIVE_QUERY_KEYS = {'token', 'auth_token', 'access_token', 'bearer'}
SECURITY_HEADERS = {
    'Content-Security-Policy': (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    ),
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Cache-Control': 'no-store',
}


_ENTRY_PATH = None

# Only local routing paths used by dashboard data and its optional packages.
# The process environment may contain credentials, so never serialize it.
_ROUTING_ALIASES = {
    'PA2S_HOME': 'MRCALL_KIT_HOME',
    'PA2S_MEMORY_HOME': 'MRCALL_KIT_MEMORY_HOME',
    'PA2S_BOARD_HOME': 'MRCALL_KIT_BOARD_HOME',
    'PA2S_SUPERVISION_LEDGER': 'MRCALL_SUPERVISION_LEDGER',
    'PA2S_SUPERVISION_RUNTIME': 'MRCALL_SUPERVISION_RUNTIME',
}
_ROUTING_KEYS = frozenset((*_ROUTING_ALIASES, 'HOME', 'XDG_STATE_HOME',
                           'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'XDG_DATA_HOME', 'PATH'))
_PROC_ENV_KEYS = _ROUTING_KEYS | set(_ROUTING_ALIASES.values()) | {
    'PA2S_DASHBOARD_HOME', 'MRCALL_KIT_DASHBOARD_HOME',
}


def _safe_token_eq(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return hmac.compare_digest(a.encode('utf-8'), b.encode('utf-8'))


@contextlib.contextmanager
def _instance_lock(dash_home):
    home = _ensure_private_dir(dash_home)
    lock_path = home / '.server.lock'
    if lock_path.is_symlink():
        raise dash_data.DashboardError(f'symlink server lock refused: {lock_path}')
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or (stat.S_IMODE(info.st_mode) & 0o077)
            or info.st_nlink != 1
        ):
            raise dash_data.DashboardError(f'unsafe dashboard lock ownership, type, permissions or links: {lock_path}')
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield home
    finally:
        os.close(fd)


@contextlib.contextmanager
def _startup_update_lock():
    entry = Path(_ENTRY_PATH or __file__)
    if entry.name != 'dashboard':
        yield
        return
    lock_path = entry.parent / '.ai-budget.lock'
    inherited = os.environ.get('PA2S_DASHBOARD_RESTORE_FD')
    fd = int(inherited) if inherited is not None and inherited.isdecimal() else os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or not os.path.samestat(info, lock_path.lstat())):
            raise dash_data.DashboardError('cannot verify the dashboard update lock')
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if inherited is not None else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise dash_data.DashboardError('PA²S update is in progress; wait for it to finish, then run pa2s dashboard start') from None
        yield
    finally:
        os.close(fd)


def _proc_identity_available():
    return sys.platform.startswith('linux') and Path('/proc/self/stat').is_file()


def _proc_start_ticks(pid):
    """Return process starttime ticks from /proc/<pid>/stat when alive and non-zombie, else None."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if not _proc_identity_available():
        raise dash_data.DashboardError('dashboard process identity cannot be verified without Linux /proc')
    stat_path = Path(f'/proc/{pid}/stat')
    try:
        raw = stat_path.read_text(encoding='utf-8', errors='replace')
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError:
        raise dash_data.DashboardError('dashboard process identity cannot be verified') from None
    idx = raw.rfind(')')
    if idx == -1:
        raise dash_data.DashboardError('unreadable dashboard process identity')
    rest = raw[idx + 1:].strip().split()
    if len(rest) <= 19:
        raise dash_data.DashboardError('unreadable dashboard process identity')
    if rest[0] == 'Z':
        return None
    try:
        return int(rest[19])
    except ValueError:
        raise dash_data.DashboardError('unreadable dashboard process identity') from None


def _ensure_private_dir(path):
    p = dash_data.assert_no_symlinks(path)
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = p.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or (stat.S_IMODE(info.st_mode) & 0o077)):
        raise dash_data.DashboardError(f'unsafe directory ownership, type or permissions: {p}')
    return p


def _read_server_info(dash_home):
    """Read server.json strictly without creating directories or following symlinks."""
    home = dash_data.assert_no_symlinks(dash_home)
    if home.exists():
        hstat = home.lstat()
        if not stat.S_ISDIR(hstat.st_mode) or hstat.st_uid != os.getuid() or (stat.S_IMODE(hstat.st_mode) & 0o077):
            raise dash_data.DashboardError(f'unsafe dashboard directory ownership or permissions: {home}')
    info_path = home / 'server.json'
    if info_path.is_symlink():
        raise dash_data.DashboardError(f'symlink server.json refused: {info_path}')
    if not info_path.exists():
        return None
    try:
        st = info_path.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
                or st.st_uid != os.getuid() or (stat.S_IMODE(st.st_mode) & 0o077)):
            raise dash_data.DashboardError(f'unsafe server.json ownership, links or permissions: {info_path}')
        payload = json.loads(info_path.read_text(encoding='utf-8'))
        _validate_server_info(payload)
        return payload
    except (OSError, ValueError) as error:
        raise dash_data.DashboardError(f'unreadable server.json: {error}') from None


def _write_server_info(dash_home, payload):
    home = _ensure_private_dir(dash_home)
    info_path = home / 'server.json'
    tmp_path = home / f'.server.json.{os.getpid()}.tmp'
    if info_path.is_symlink() or tmp_path.is_symlink():
        raise dash_data.DashboardError('symlink server.json refused')
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, info_path)
        os.chmod(info_path, 0o600)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _validate_server_info(info):
    if (not isinstance(info, dict)
            or type(info.get('pid')) is not int or info['pid'] <= 0
            or 'start_ticks' not in info
            or (info['start_ticks'] is not None
                and (type(info['start_ticks']) is not int or info['start_ticks'] <= 0))
            or info.get('host') != '127.0.0.1'
            or type(info.get('port')) is not int or not 1 <= info['port'] <= 65535):
        raise dash_data.DashboardError('malformed dashboard process identity in server.json')


def _absolute_path(raw, *, cwd, user_home):
    raw = str(raw)
    if raw == '~' or raw.startswith('~/'):
        raw = str(user_home) + raw[1:]
    elif raw.startswith('~'):
        raw = os.path.expanduser(raw)
        if raw.startswith('~'):
            raise dash_data.DashboardError('cannot resolve dashboard startup path')
    return str(Path(os.path.abspath(Path(cwd) / raw)))


def _routing_environment(env, cwd):
    account_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    user_home = _absolute_path(env.get('HOME') or account_home, cwd=cwd, user_home=account_home)
    path = lambda raw: _absolute_path(raw, cwd=cwd, user_home=user_home)
    state = path(env.get('XDG_STATE_HOME') or Path(user_home) / '.local/state')
    base = Path(state) / 'pa2s'
    defaults = {
        'PA2S_HOME': None,
        'PA2S_MEMORY_HOME': base / 'memory',
        'PA2S_BOARD_HOME': base / 'board',
        'PA2S_SUPERVISION_LEDGER': base / 'ledger/ledger.sqlite3',
        'PA2S_SUPERVISION_RUNTIME': base / 'supervision/runtime',
    }
    routing = {'HOME': user_home, 'XDG_STATE_HOME': state}
    for key, alias in _ROUTING_ALIASES.items():
        value = env.get(key) or env.get(alias) or defaults[key]
        if key in ('PA2S_HOME', 'PA2S_BOARD_HOME'):
            value = (env.get(key) or '').strip() or (env.get(alias) or '').strip() or defaults[key]
        routing[key] = path(value) if value is not None else None
    for key in ('CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'XDG_DATA_HOME'):
        routing[key] = path(env[key]) if env.get(key) else None
    routing['PATH'] = os.pathsep.join(path(part or '.') for part in env.get('PATH', os.defpath).split(os.pathsep))
    return routing


def _process_environment(pid):
    try:
        values = Path(f'/proc/{pid}/environ').read_bytes().split(b'\0')
    except OSError:
        raise dash_data.DashboardError('cannot read the verified dashboard startup routing; recovery refused') from None
    env = {}
    for value in values:
        key, sep, raw = value.partition(b'=')
        name = os.fsdecode(key)
        if sep and name in _PROC_ENV_KEYS:
            env[name] = os.fsdecode(raw)
    return env


def _process_launcher(info, home):
    """Verify the same owned dashboard launcher and its startup arguments via /proc."""
    pid = info['pid']
    proc = Path(f'/proc/{pid}')
    try:
        if proc.stat().st_uid != os.getuid():
            raise dash_data.DashboardError('dashboard process belongs to another user')
        cwd = proc.joinpath('cwd').readlink()
        argv = [os.fsdecode(value) for value in proc.joinpath('cmdline').read_bytes().split(b'\0') if value]
        interpreter = proc.joinpath('exe').readlink().name
    except OSError:
        raise dash_data.DashboardError('cannot verify dashboard launcher identity') from None
    entry = Path(_ENTRY_PATH or os.path.abspath(__file__))
    index = 1
    while index < len(argv) and argv[index] in ('-B', '-u', '-E', '-I', '-s', '-S'):
        index += 1
    if (len(argv) <= index or not interpreter.startswith('python')
            or Path(os.path.abspath(cwd / argv[index])) != entry):
        raise dash_data.DashboardError('cannot verify dashboard launcher identity; process was not signaled')
    try:
        # Do not expose malformed foreign argv in status errors.
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            args = _build_parser().parse_args(argv[index + 1:])
    except SystemExit:
        raise dash_data.DashboardError('cannot verify dashboard launcher arguments') from None
    if (args.command != 'start' or not args.foreground or getattr(args, 'host', '127.0.0.1') != info['host']
            or getattr(args, 'port', 0) not in (0, info['port'])):
        raise dash_data.DashboardError('cannot verify dashboard launcher arguments')
    dash_home = getattr(args, 'dashboard_home', None)
    if dash_home is None or dash_home.startswith('~'):
        env = _process_environment(pid)
        routing = _routing_environment(env, cwd)
        user_home = routing['HOME']
        dash_home = (dash_home or env.get('PA2S_DASHBOARD_HOME') or env.get('MRCALL_KIT_DASHBOARD_HOME')
                     or Path(routing['XDG_STATE_HOME']) / 'pa2s/dashboard')
    else:
        user_home = Path.home()
    if Path(_absolute_path(dash_home, cwd=cwd, user_home=user_home)) != home:
        raise dash_data.DashboardError('dashboard launcher state directory does not match server.json')
    return args, cwd


class DashboardUpgradeBlocked(dash_data.DashboardError):
    pass


def _python_script_index(argv):
    index = 1
    unsupported = False
    while index < len(argv):
        option = argv[index]
        if option in ('-B', '-u', '-E', '-I', '-s', '-S'):
            index += 1
        elif option in ('-W', '-X', '--check-hash-based-pycs'):
            unsupported = True
            index += 2
        elif option == '--':
            unsupported = True
            index += 1
            break
        elif option == '-' or option.startswith(('-c', '-m')):
            return None, False
        elif option.startswith('-'):
            unsupported = True
            index += 1
        else:
            break
    return (index, unsupported) if index < len(argv) else (None, False)


def _matches_dashboard_launcher(cwd, argument, entry):
    candidate = Path(os.path.abspath(cwd / argument))
    if candidate == entry:
        return True
    try:
        return candidate.resolve() == entry.resolve()
    except (OSError, RuntimeError):
        return False


def _unsupported_dashboard_launcher(pid):
    return DashboardUpgradeBlocked(
        f'Dashboard process {pid} uses launcher arguments or a launcher alias that cannot be verified. '
        'Finish or interrupt the original dashboard command in its terminal, then retry the update.'
    )


def upgrade_snapshot(entry, env=None):
    global _ENTRY_PATH
    previous_entry = _ENTRY_PATH
    _ENTRY_PATH = str(Path(entry).absolute())
    try:
        homes = {dash_data.default_dashboard_home(env), dash_data._kit_state_base(env) / 'dashboard'}
        processes = {}
        errors = 'cannot establish dashboard launcher identity for upgrade'
        if _proc_identity_available():
            for proc in Path('/proc').iterdir():
                if not proc.name.isdecimal():
                    continue
                matches = False
                try:
                    if proc.stat().st_uid != os.getuid():
                        continue
                    argv = [os.fsdecode(value) for value in (proc / 'cmdline').read_bytes().split(b'\0') if value]
                    if not argv or not (proc / 'exe').readlink().name.startswith('python'):
                        continue
                    index, unsupported = _python_script_index(argv)
                    if index is None:
                        continue
                    cwd = (proc / 'cwd').readlink()
                    installed = Path(_ENTRY_PATH)
                    if unsupported:
                        if any(_matches_dashboard_launcher(cwd, value, installed) for value in argv[index:]):
                            raise _unsupported_dashboard_launcher(proc.name)
                        continue
                    candidate = Path(os.path.abspath(cwd / argv[index]))
                    if candidate != installed:
                        if _matches_dashboard_launcher(cwd, argv[index], installed):
                            raise _unsupported_dashboard_launcher(proc.name)
                        continue
                    matches = True
                    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                        args = _build_parser().parse_args(argv[index + 1:])
                    if args.command not in ('start', 'restart'):
                        continue
                    if args.command != 'start' or not args.foreground:
                        raise dash_data.DashboardError('dashboard startup or restart is in progress; wait for it to finish')
                    process_env = _process_environment(int(proc.name))
                    routing = _routing_environment(process_env, cwd)
                    raw_home = (getattr(args, 'dashboard_home', None) or process_env.get('PA2S_DASHBOARD_HOME')
                                or process_env.get('MRCALL_KIT_DASHBOARD_HOME')
                                or Path(routing['XDG_STATE_HOME']) / 'pa2s/dashboard')
                    home = dash_data.assert_no_symlinks(_absolute_path(raw_home, cwd=cwd, user_home=routing['HOME']))
                    ticks = _proc_start_ticks(int(proc.name))
                    if ticks is not None:
                        homes.add(home)
                        processes[int(proc.name)] = home, ticks
                except (FileNotFoundError, ProcessLookupError):
                    continue
                except PermissionError:
                    if matches:
                        raise dash_data.DashboardError(errors) from None
                except SystemExit:
                    raise dash_data.DashboardError(errors) from None
        result = []
        for home in sorted(homes):
            info = _read_server_info(home)
            if _is_live_server(info, home):
                options = _recovery_options(info, home)
                result.append({'home': home, 'info': info, 'options': options})
                processes.pop(info['pid'], None)
        if any(_proc_start_ticks(pid) == ticks for pid, (_, ticks) in processes.items()):
            raise dash_data.DashboardError('dashboard process has no verified state record; wait for its startup or shutdown')
        return result
    finally:
        _ENTRY_PATH = previous_entry


def _verify_listener(info):
    # The listener is IPv4 loopback by contract. Verify the recorded actual
    # port even when the launcher requested an ephemeral port (argv port 0).
    proc = Path(f"/proc/{info['pid']}")
    try:
        inodes = set()
        for fd in proc.joinpath('fd').iterdir():
            try:
                target = str(fd.readlink())
            except FileNotFoundError:
                continue
            if target.startswith('socket:[') and target.endswith(']'):
                inodes.add(target[8:-1])
        expected = f"0100007F:{info['port']:04X}"
        for line in proc.joinpath('net/tcp').read_text(encoding='ascii').splitlines()[1:]:
            fields = line.split()
            if len(fields) > 9 and fields[1] == expected and fields[3] == '0A' and fields[9] in inodes:
                return
    except OSError:
        pass
    raise dash_data.DashboardError('cannot verify the recorded dashboard loopback listener')


def _is_live_server(info, home):
    if info is None:
        return False
    _validate_server_info(info)
    if not _proc_identity_available() or info['start_ticks'] is None:
        # A dead PID is stale even when /proc is unavailable. Some older
        # dashboard versions recorded null start ticks on those platforms.
        # Signal 0 can prove absence, but cannot prove a live process's identity.
        try:
            os.kill(info['pid'], 0)
        except ProcessLookupError:
            return False
        except (OSError, OverflowError):
            raise dash_data.DashboardError('dashboard process identity cannot be verified; PID probe failed') from None
        if not _proc_identity_available():
            raise dash_data.DashboardError('dashboard process identity cannot be verified without Linux /proc')
        raise dash_data.DashboardError('dashboard process start identity missing; process was not signaled')
    if _proc_start_ticks(info['pid']) != info['start_ticks']:
        return False
    _process_launcher(info, home)
    _verify_listener(info)
    if _proc_start_ticks(info['pid']) != info['start_ticks']:
        raise dash_data.DashboardError('dashboard process changed during identity verification')
    return True


def _same_process(info):
    return _proc_start_ticks(info['pid']) == info['start_ticks']


def _recovery_options(info, home):
    args, cwd = _process_launcher(info, home)
    if 'startup_options' not in info:
        # Older metadata has no routing fields. Resolve only the allowlisted
        # variables from the verified live launcher, never print its environment.
        routing = _routing_environment(_process_environment(info['pid']), cwd)
        recorded = None
    else:
        recorded = info['startup_options']
        if not isinstance(recorded, dict) or set(recorded) != {'dashboard_home', 'board_home', 'routing'}:
            raise dash_data.DashboardError('invalid recorded dashboard startup options; recovery refused')
        routing = recorded['routing']
        if (not isinstance(routing, dict) or set(routing) != _ROUTING_KEYS
                or any(value is not None and (not isinstance(value, str) or '\0' in value) for value in routing.values())
                or any(not routing[key] for key in ('HOME', 'XDG_STATE_HOME', 'PA2S_BOARD_HOME', 'PA2S_MEMORY_HOME',
                                                    'PA2S_SUPERVISION_LEDGER', 'PA2S_SUPERVISION_RUNTIME'))
                or recorded['dashboard_home'] != str(home)):
            raise dash_data.DashboardError('invalid recorded dashboard routing; recovery refused')
    user_home = routing['HOME']
    board_arg = getattr(args, 'board_home', None)
    board = (_absolute_path(board_arg, cwd=cwd, user_home=user_home)
             if board_arg is not None else routing['PA2S_BOARD_HOME'])
    roots = [_absolute_path(root, cwd=cwd, user_home=user_home)
             for root in getattr(args, 'supervision_state_dir', [])]
    if recorded is not None and recorded['board_home'] != board:
        raise dash_data.DashboardError('recorded board home differs from dashboard launcher; recovery refused')
    if not isinstance(routing['PATH'], str) or any(not Path(part).is_absolute() for part in routing['PATH'].split(os.pathsep)):
        raise dash_data.DashboardError('invalid dashboard executable search path; recovery refused')
    if roots != info.get('supervision_state_dirs', []):
        raise dash_data.DashboardError('cannot establish dashboard supervision roots; recovery refused')
    for value in [board, *roots, *(value for key, value in routing.items() if key != 'PATH' and value is not None)]:
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise dash_data.DashboardError('invalid dashboard startup path; recovery refused')
    board = str(dash_data.assert_no_symlinks(board))
    roots = [str(dash_data.assert_no_symlinks(root)) for root in roots]
    return {'dash_home': home, 'host': info['host'], 'port': info['port'],
            'board_home': board, 'supervision_state_dirs': roots, 'routing': routing}


def _recovery_environment(routing):
    env = dict(os.environ)
    for key in _ROUTING_KEYS | set(_ROUTING_ALIASES.values()):
        env.pop(key, None)
    env.update({key: value for key, value in routing.items() if value is not None})
    return env


def _signal_owned_server(info, home):
    # Hold a kernel reference to the original process across the final identity
    # check, so a reused PID cannot receive the shutdown signal.
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise dash_data.DashboardError('safe dashboard shutdown requires Linux pidfd support')
    try:
        fd = os.pidfd_open(info['pid'])
    except ProcessLookupError:
        return
    except OSError:
        raise dash_data.DashboardError('cannot obtain a Linux pidfd for safe dashboard shutdown; process was not signaled') from None
    try:
        current = _read_server_info(home)
        if current != info:
            raise dash_data.DashboardError('dashboard record changed before signaling; recovery refused')
        if not _is_live_server(info, home):
            return
        signal.pidfd_send_signal(fd, signal.SIGTERM)
    except ProcessLookupError:
        pass
    finally:
        os.close(fd)


class DashboardState:
    def __init__(self, *, auth_token, port, board_home=None, supervision_state_dirs=None, transport_for=None, env=None):
        self.auth_token = auth_token
        self.port = port
        self.board_home = board_home
        self.supervision_state_dirs = list(supervision_state_dirs or [])
        self.transport_for = transport_for
        self.env = env
        self.sessions = {}
        self.lock = threading.Lock()

    def create_session(self):
        sid = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[sid] = csrf
        return sid, csrf

    def get_csrf(self, sid):
        if not sid:
            return None
        with self.lock:
            return self.sessions.get(sid)

    def delete_session(self, sid):
        if not sid:
            return
        with self.lock:
            self.sessions.pop(sid, None)


class DashboardHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, state):
        host, _ = server_address
        if host != '127.0.0.1':
            raise dash_data.DashboardError(f'dashboard binds 127.0.0.1 only, refused {host!r}')
        self.state = state
        super().__init__(server_address, DashboardHandler)
        self.actual_port = self.server_address[1]
        self.state.port = self.actual_port


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = 'PA2S-Dashboard/1.0'
    sys_version = ''

    def log_message(self, format, *args):
        return

    @property
    def state(self):
        return self.server.state

    def _allowed_hosts(self):
        port = self.server.actual_port
        return {f'127.0.0.1:{port}', f'localhost:{port}'}

    def _allowed_origins(self):
        port = self.server.actual_port
        return {f'http://127.0.0.1:{port}', f'http://localhost:{port}'}

    def _send_security_headers(self):
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)

    def _send_json(self, code, payload, extra_headers=None):
        raw = json.dumps(payload, allow_nan=False).encode('utf-8')
        self.send_response(code)
        self._send_security_headers()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, code, content_type, body_text):
        raw = body_text.encode('utf-8')
        self.send_response(code)
        self._send_security_headers()
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _check_preflight(self, is_post=False):
        hosts = self.headers.get_all('Host') or []
        if len(hosts) != 1 or hosts[0].strip().lower() not in self._allowed_hosts():
            self._send_json(403, {'ok': False, 'error': 'invalid Host header; local loopback host required'})
            return None
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query, keep_blank_values=True)
        if any(k.lower() in SENSITIVE_QUERY_KEYS for k in query):
            self._send_json(400, {'ok': False, 'error': 'tokens in URL query strings are refused'})
            return None
        if is_post:
            origins = self.headers.get_all('Origin') or []
            if len(origins) > 1:
                self._send_json(403, {'ok': False, 'error': 'multiple Origin headers refused'})
                return None
            if len(origins) == 1 and origins[0].strip().lower() not in self._allowed_origins():
                self._send_json(403, {'ok': False, 'error': 'cross-origin POST refused'})
                return None
            sec_sites = self.headers.get_all('Sec-Fetch-Site') or []
            if any(val.strip().lower() not in ('same-origin', 'none') for val in sec_sites):
                self._send_json(403, {'ok': False, 'error': 'cross-site Sec-Fetch-Site refused'})
                return None
        return parsed, query

    def _cookie_sid(self):
        raw = self.headers.get('Cookie')
        if not raw:
            return None
        jar = cookies.SimpleCookie()
        try:
            jar.load(raw)
        except cookies.CookieError:
            return None
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else None

    def _authenticate(self, require_csrf=False):
        auth = self.headers.get('Authorization', '')
        if auth.startswith('Bearer '):
            supplied = auth[len('Bearer '):].strip()
            if _safe_token_eq(supplied, self.state.auth_token):
                return 'bearer', None
            self._send_json(401, {'ok': False, 'error': 'invalid bearer token'})
            return None
        sid = self._cookie_sid()
        expected_csrf = self.state.get_csrf(sid)
        if not expected_csrf:
            self._send_json(401, {'ok': False, 'error': 'authentication required'})
            return None
        if require_csrf:
            supplied_csrf = self.headers.get('X-PA2S-CSRF', '').strip()
            if not supplied_csrf or not _safe_token_eq(supplied_csrf, expected_csrf):
                self._send_json(403, {'ok': False, 'error': 'missing or invalid X-PA2S-CSRF header'})
                return None
        return 'cookie', sid

    def _read_json_body(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise dash_data.DashboardError('invalid Content-Length header') from None
        if length < 0 or length > MAX_BODY_BYTES:
            raise dash_data.DashboardError('request body too large')
        raw = self.rfile.read(length) if length else b'{}'
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise dash_data.DashboardError('body must be valid UTF-8 JSON') from None
        if not isinstance(data, dict):
            raise dash_data.DashboardError('JSON body must be an object')
        return data

    def do_GET(self):
        pre = self._check_preflight(is_post=False)
        if pre is None:
            return
        parsed, query = pre
        path = parsed.path

        if path == '/':
            return self._send_bytes(200, 'text/html; charset=utf-8', dash_ui.INDEX_HTML)
        if path == '/app.js':
            return self._send_bytes(200, 'application/javascript; charset=utf-8', dash_ui.APP_JS)
        if path == '/api/session':
            sid = self._cookie_sid()
            csrf = self.state.get_csrf(sid)
            if csrf:
                return self._send_json(200, {'ok': True, 'authenticated': True, 'csrf_token': csrf})
            return self._send_json(200, {'ok': True, 'authenticated': False})

        if path.startswith('/api/'):
            if self._authenticate(require_csrf=False) is None:
                return
            project = (query.get('project') or [None])[0]
            try:
                if path == '/api/overview':
                    result = dash_data.overview(
                        supervision_state_dirs=self.state.supervision_state_dirs,
                        board_home=self.state.board_home,
                        project=project,
                        env=self.state.env,
                    )
                elif path == '/api/recall':
                    result = dash_data.read_recall(project=project, env=self.state.env)
                elif path == '/api/board':
                    result = dash_data.read_board(board_home=self.state.board_home, project=project, env=self.state.env)
                elif path == '/api/supervision':
                    result = dash_data.read_supervision(
                        extra_dirs=self.state.supervision_state_dirs,
                        project=project,
                        env=self.state.env,
                    )
                else:
                    return self._send_json(404, {'ok': False, 'error': f'unknown endpoint: {path}'})
                return self._send_json(200, {'ok': True, 'result': result})
            except (ValueError, sqlite3.Error, OSError, RuntimeError, OverflowError, TypeError) as error:
                return self._send_json(400, {'ok': False, 'error': str(error)})
        return self._send_json(404, {'ok': False, 'error': f'not found: {path}'})

    def do_POST(self):
        pre = self._check_preflight(is_post=True)
        if pre is None:
            return
        parsed, _ = pre
        path = parsed.path

        if path == '/login':
            try:
                body = self._read_json_body()
            except dash_data.DashboardError as error:
                return self._send_json(400, {'ok': False, 'error': str(error)})
            token = body.get('token')
            if not isinstance(token, str) or not _safe_token_eq(token.strip(), self.state.auth_token):
                return self._send_json(401, {'ok': False, 'error': 'invalid token'})
            sid, csrf = self.state.create_session()
            cookie_val = f'{COOKIE_NAME}={sid}; HttpOnly; SameSite=Strict; Path=/'
            return self._send_json(200, {'ok': True, 'csrf_token': csrf}, extra_headers=[('Set-Cookie', cookie_val)])

        if path == '/logout':
            auth = self._authenticate(require_csrf=True)
            if auth is None:
                return
            _, sid = auth
            self.state.delete_session(sid)
            return self._send_json(
                200,
                {'ok': True},
                extra_headers=[('Set-Cookie', f'{COOKIE_NAME}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')],
            )

        if path.startswith('/api/'):
            if self._authenticate(require_csrf=True) is None:
                return
            try:
                body = self._read_json_body()
            except dash_data.DashboardError as error:
                return self._send_json(400, {'ok': False, 'error': str(error)})
            allowed = [str(r) for r in dash_data.discover_supervision_roots(
                extra_dirs=self.state.supervision_state_dirs,
                env=self.state.env,
            )]
            try:
                if path == '/api/board/post':
                    res = dash_data.board_post(body, board_home=self.state.board_home, env=self.state.env)
                elif path == '/api/board/lift':
                    res = dash_data.board_lift(body, board_home=self.state.board_home, env=self.state.env)
                elif path == '/api/board/reply':
                    res = dash_data.board_reply(body, board_home=self.state.board_home, env=self.state.env)
                elif path == '/api/supervision/park-reply':
                    res = dash_data.supervision_park_reply(body, allowed_roots=allowed, env=self.state.env)
                elif path in ('/api/supervision/launch', '/api/supervision/preview'):
                    if 'codex_path' in body or 'claude_path' in body:
                        return self._send_json(400, {'ok': False, 'error': 'executable paths cannot be overridden via HTTP'})
                    req = dict(body)
                    if path == '/api/supervision/preview':
                        req['dry_run'] = True
                    explicit = [str(dash_data._abs_no_follow(d)) for d in self.state.supervision_state_dirs]
                    default_sup = str(dash_data._kit_state_base(self.state.env) / 'supervision')
                    launch_allowed = sorted(set(allowed + explicit + [default_sup]))
                    res = dash_data.launch_supervision(
                        req,
                        allowed_roots=launch_allowed,
                        transport_for=self.state.transport_for,
                        env=self.state.env,
                        board_home=self.state.board_home,
                    )
                else:
                    return self._send_json(404, {'ok': False, 'error': f'unknown endpoint: {path}'})
                return self._send_json(200, {'ok': True, 'result': res})
            except (ValueError, sqlite3.Error, OSError, RuntimeError, OverflowError, TypeError) as error:
                return self._send_json(400, {'ok': False, 'error': str(error)})
        return self._send_json(404, {'ok': False, 'error': f'not found: {path}'})


def create_server(*, host='127.0.0.1', port=0, auth_token=None, board_home=None, supervision_state_dirs=None, transport_for=None, env=None):
    if host != '127.0.0.1':
        raise dash_data.DashboardError(f'dashboard binds 127.0.0.1 only, refused {host!r}')
    token = auth_token or secrets.token_urlsafe(32)
    bhome = dash_data.assert_no_symlinks(board_home) if board_home is not None else None
    state = DashboardState(
        auth_token=token,
        port=port,
        board_home=bhome,
        supervision_state_dirs=[dash_data.assert_no_symlinks(d) for d in (supervision_state_dirs or [])],
        transport_for=transport_for,
        env=env,
    )
    return DashboardHTTPServer(('127.0.0.1', port), state)


def status_dashboard(*, dash_home=None, env=None):
    home = dash_data.assert_no_symlinks(dash_data.default_dashboard_home(env) if dash_home is None else dash_home)
    info = _read_server_info(home)
    unsupported = {} if _proc_identity_available() else {'startup_supported': False}
    if info is None:
        return {'running': False, 'stale': False, 'dashboard_home': str(home), 'server_json': str(home / 'server.json'), **unsupported}
    if _is_live_server(info, home):
        return {
            'running': True,
            'stale': False,
            'pid': info['pid'],
            'host': info['host'],
            'port': info['port'],
            'url': f"http://{info['host']}:{info['port']}/",
            'started_at': info.get('started_at'),
            'dashboard_home': str(home),
            'server_json': str(home / 'server.json'),
        }
    return {
        'running': False,
        'stale': True,
        'pid': info.get('pid'),
        'dashboard_home': str(home),
        'server_json': str(home / 'server.json'),
        **unsupported,
    }


def stop_dashboard(*, dash_home=None, timeout=5.0, env=None):
    home = dash_data.assert_no_symlinks(dash_data.default_dashboard_home(env) if dash_home is None else dash_home)
    if not home.exists() and not (home / 'server.json').exists():
        return {'stopped': False, 'already_stopped': True, 'stale_cleaned': False}
    with _instance_lock(home):
        info = _read_server_info(home)
        info_path = home / 'server.json'
        if info is None:
            return {'stopped': False, 'already_stopped': True, 'stale_cleaned': False}
        if not _is_live_server(info, home):
            info_path.unlink(missing_ok=True)
            return {'stopped': False, 'already_stopped': True, 'stale_cleaned': True}
        _signal_owned_server(info, home)
    return _wait_stopped(info, home, timeout)


def _wait_stopped(info, home, timeout):
    pid = info['pid']
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _same_process(info):
            with _instance_lock(home):
                current = _read_server_info(home)
                if current and current.get('pid') == pid and current.get('start_ticks') == info['start_ticks']:
                    (home / 'server.json').unlink(missing_ok=True)
            return {'stopped': True, 'pid': pid}
        time.sleep(0.05)
    raise dash_data.DashboardError(f'dashboard process {pid} did not exit within {timeout}s; no replacement was started')


def _retry_command(options, routing):
    command = ['env']
    for key in sorted(_ROUTING_KEYS | set(_ROUTING_ALIASES.values())):
        if routing.get(key) is None:
            command.extend(['-u', key])
    command.extend(f'{key}={value}' for key, value in sorted(routing.items()) if value is not None)
    args = ['dashboard', 'start', '--dashboard-home', str(options['dash_home']),
            '--board-home', options['board_home'], '--port', str(options['port'])]
    for root in options['supervision_state_dirs']:
        args.extend(['--supervision-state-dir', root])
    entry = Path(_ENTRY_PATH or __file__)
    launcher = entry.parent / 'pa2s'
    on_path = shutil.which('pa2s', path=routing.get('PATH'))
    try:
        public = (entry.name == 'dashboard' and on_path and Path(on_path).resolve() == launcher.resolve()
                  and 'MAINTENANCE = {' in launcher.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        public = False
    if public:
        return shlex.join([*command, 'pa2s', *args])
    return ('curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | '
            + shlex.join([*command, 'sh', '-s', '--', '--maintenance', *args]))


def restart_dashboard(*, dash_home=None, timeout=5.0):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise dash_data.DashboardError('dashboard restart prints a fresh login token; run it in your own interactive terminal')
    _proc_start_ticks(os.getpid())
    home = dash_data.assert_no_symlinks(dash_data.default_dashboard_home() if dash_home is None else dash_home)
    initial = _read_server_info(home)
    if initial is None:
        raise dash_data.DashboardError('dashboard is stopped; run dashboard start in your own terminal')
    with _instance_lock(home):
        info = _read_server_info(home)
        if info != initial:
            raise dash_data.DashboardError('dashboard record changed before recovery; repeat status in your own terminal')
        if not _is_live_server(info, home):
            raise dash_data.DashboardError('dashboard is stopped; run dashboard start in your own terminal')
        try:
            options = _recovery_options(info, home)
        except dash_data.DashboardError as error:
            raise dash_data.DashboardError(
                f'{error}. Dashboard was not stopped. Confirm the original startup paths in your own terminal; '
                'then use dashboard stop and dashboard start with the original --dashboard-home, --board-home, '
                '--port and --supervision-state-dir options and routing environment.'
            ) from None
        routing = options.pop('routing')
        print('Restarting the local dashboard; existing browser sessions and login token will expire.', flush=True)
        _signal_owned_server(info, home)
    _wait_stopped(info, home, timeout)
    try:
        return start_daemon(**options, env=_recovery_environment(routing))
    except (dash_data.DashboardError, OSError) as error:
        try:
            current = status_dashboard(dash_home=home)
        except (dash_data.DashboardError, OSError):
            raise dash_data.DashboardError(
                'original dashboard stopped but replacement status cannot be verified; inspect dashboard status before retrying. '
                f'If stopped, retry in your own terminal:\n{_retry_command(options, routing)}'
            ) from None
        if current['running']:
            raise dash_data.DashboardError(
                f"another dashboard is already running at {current['url']} (pid {current['pid']}); it was left running"
            ) from None
        raise dash_data.DashboardError(
            f'dashboard stopped but restart failed: {error}. Retry in your own terminal:\n{_retry_command(options, routing)}'
        ) from None


def _serve_foreground(*, host, port, dash_home, board_home=None, supervision_state_dirs=None, ready_fd=None, json_mode=False):
    auth_token = secrets.token_urlsafe(32)
    sdirs = [str(dash_data.assert_no_symlinks(d)) for d in (supervision_state_dirs or [])]
    pid = os.getpid()
    ticks = _proc_start_ticks(pid)
    if ticks is None:
        raise dash_data.DashboardError('cannot establish dashboard startup process identity')
    routing = _routing_environment(os.environ, Path.cwd())
    srv = None
    try:
        with _startup_update_lock(), _instance_lock(dash_home):
            existing = _read_server_info(dash_home)
            if _is_live_server(existing, dash_home):
                raise dash_data.DashboardError(
                    f"dashboard server is already running (pid {existing['pid']} at http://{existing['host']}:{existing['port']}/)"
                )
            if existing is not None:
                (dash_home / 'server.json').unlink(missing_ok=True)
            srv = create_server(host=host, port=port, auth_token=auth_token, board_home=board_home, supervision_state_dirs=sdirs)
            info = {
                'pid': pid,
                'start_ticks': ticks,
                'host': '127.0.0.1',
                'port': srv.actual_port,
                'started_at': time.time(),
                'supervision_state_dirs': sdirs,
                'startup_options': {
                    'dashboard_home': str(dash_home),
                    'board_home': str(board_home) if board_home is not None else routing['PA2S_BOARD_HOME'],
                    'routing': routing,
                },
            }
            _write_server_info(dash_home, info)
    except Exception as error:
        if srv is not None:
            srv.server_close()
        if ready_fd is not None:
            try:
                with os.fdopen(ready_fd, 'w', encoding='utf-8') as pipe:
                    pipe.write(json.dumps({'ok': False, 'error': str(error)}) + '\n')
                    pipe.flush()
            except OSError:
                pass
            return 1
        raise

    ready_payload = {
        'ok': True,
        'pid': pid,
        'host': '127.0.0.1',
        'port': srv.actual_port,
        'url': f'http://127.0.0.1:{srv.actual_port}/',
        'token': auth_token,
    }
    if ready_fd is not None:
        with os.fdopen(ready_fd, 'w', encoding='utf-8') as pipe:
            pipe.write(json.dumps(ready_payload) + '\n')
            pipe.flush()
    else:
        if json_mode:
            print(json.dumps(ready_payload), flush=True)
        else:
            print(f"PA2S dashboard listening at {ready_payload['url']} (pid {pid})", flush=True)
            print(f"Ephemeral token (in RAM only, printed once): {auth_token}", flush=True)

    def _handle_term(_signum, _frame):
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_term)
    signal.signal(signal.SIGINT, _handle_term)
    try:
        srv.serve_forever(poll_interval=0.2)
    finally:
        srv.server_close()
        try:
            with _instance_lock(dash_home):
                current = _read_server_info(dash_home)
                if current and current.get('pid') == pid and current.get('start_ticks') == ticks:
                    (dash_home / 'server.json').unlink(missing_ok=True)
        except Exception:
            pass
    return 0


def start_daemon(*, host='127.0.0.1', port=0, dash_home=None, board_home=None, supervision_state_dirs=None, json_mode=False, env=None, update_lock_fd=None):
    if host != '127.0.0.1':
        raise dash_data.DashboardError(f'dashboard binds 127.0.0.1 only, refused {host!r}')
    home = dash_data.assert_no_symlinks(dash_data.default_dashboard_home() if dash_home is None else dash_home)
    _proc_start_ticks(os.getpid())
    existing = _read_server_info(home)
    if _is_live_server(existing, home):
        raise dash_data.DashboardError(
            f"dashboard server is already running (pid {existing['pid']} at http://{existing['host']}:{existing['port']}/)"
        )

    r_fd, w_fd = os.pipe()
    entry = _ENTRY_PATH or str(Path(os.path.abspath(__file__)))
    argv = [sys.executable, '-B', entry, '--dashboard-home', str(home), '--host', host, '--port', str(port)]
    if board_home is not None:
        argv += ['--board-home', str(dash_data.assert_no_symlinks(board_home))]
    for sdir in (supervision_state_dirs or []):
        argv += ['--supervision-state-dir', str(dash_data.assert_no_symlinks(sdir))]
    argv += ['start', '--foreground', '--ready-fd', str(w_fd)]

    child_env = dict(os.environ if env is None else env)
    child_env.pop('PA2S_DASHBOARD_RESTORE_FD', None)
    pass_fds = (w_fd,)
    if update_lock_fd is not None:
        child_env['PA2S_DASHBOARD_RESTORE_FD'] = str(update_lock_fd)
        pass_fds = (w_fd, update_lock_fd)
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            pass_fds=pass_fds,
            env=child_env,
        )
    except Exception:
        os.close(r_fd)
        os.close(w_fd)
        raise
    os.close(w_fd)

    ready_line = ''
    try:
        readable, _, _ = select.select([r_fd], [], [], 10.0)
        if readable:
            chunks = []
            while True:
                data = os.read(r_fd, 4096)
                if not data:
                    break
                chunks.append(data)
                if b'\n' in data:
                    break
            ready_line = b''.join(chunks).decode('utf-8', errors='replace').splitlines()[0] if chunks else ''
    finally:
        os.close(r_fd)

    if not ready_line:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
        raise dash_data.DashboardError('dashboard failed to start: no readiness handshake')

    info = json.loads(ready_line)
    if not info.get('ok'):
        raise dash_data.DashboardError(info.get('error') or 'dashboard failed to start')
    if json_mode:
        print(json.dumps(info))
    else:
        print(f"PA2S dashboard listening at {info['url']} (pid {info['pid']})")
        print(f"Ephemeral token (in RAM only, printed once): {info['token']}")
    return 0


def _build_common_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--dashboard-home', default=argparse.SUPPRESS, help='Override dashboard state directory for server.json')
    common.add_argument('--board-home', default=argparse.SUPPRESS, help='Override shared board state directory')
    common.add_argument('--host', default=argparse.SUPPRESS, help='Bind host (must remain 127.0.0.1)')
    common.add_argument('--port', type=int, default=argparse.SUPPRESS, help='TCP port on 127.0.0.1 (default: ephemeral)')
    common.add_argument('--supervision-state-dir', action='append', default=argparse.SUPPRESS, help='Explicit supervision state root (repeatable)')
    common.add_argument('--json', action='store_true', dest='json_mode', default=argparse.SUPPRESS, help='Emit machine-readable JSON output')
    return common


def _build_parser():
    common = _build_common_parser()
    parser = argparse.ArgumentParser(description='PA2S local-only operator dashboard server', parents=[common])
    sub = parser.add_subparsers(dest='command', required=True)
    p_start = sub.add_parser('start', parents=[common], help='Start the local-only dashboard server on 127.0.0.1')
    mode_grp = p_start.add_mutually_exclusive_group()
    mode_grp.add_argument('--foreground', action='store_true', help='Run in foreground instead of detaching')
    mode_grp.add_argument('--daemonize', action='store_true', help='Detach in background and print URL/token once (default)')
    p_start.add_argument('--ready-fd', type=int, default=None, help=argparse.SUPPRESS)

    sub.add_parser('status', parents=[common], help='Show dashboard server status without creating files')
    sub.add_parser('stop', parents=[common], help='Stop the running dashboard server cleanly')
    sub.add_parser('restart', parents=[common], help='Recover login in your own terminal and invalidate existing sessions')
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    dash_home_arg = getattr(args, 'dashboard_home', None)
    board_home_arg = getattr(args, 'board_home', None)
    host_arg = getattr(args, 'host', '127.0.0.1')
    port_arg = getattr(args, 'port', 0)
    sup_dirs_arg = getattr(args, 'supervision_state_dir', [])
    json_mode = getattr(args, 'json_mode', False)

    try:
        home = dash_data.assert_no_symlinks(dash_data.default_dashboard_home() if dash_home_arg is None else dash_home_arg)
        board_home = dash_data.assert_no_symlinks(board_home_arg) if board_home_arg is not None else None
        if args.command == 'start':
            if host_arg != '127.0.0.1':
                raise dash_data.DashboardError(f'dashboard binds 127.0.0.1 only, refused {host_arg!r}')
            if port_arg < 0 or port_arg > 65535:
                raise dash_data.DashboardError(f'invalid TCP port: {port_arg}')
            if args.foreground:
                return _serve_foreground(
                    host=host_arg,
                    port=port_arg,
                    dash_home=home,
                    board_home=board_home,
                    supervision_state_dirs=sup_dirs_arg,
                    ready_fd=args.ready_fd,
                    json_mode=json_mode,
                )
            return start_daemon(
                host=host_arg,
                port=port_arg,
                dash_home=home,
                board_home=board_home,
                supervision_state_dirs=sup_dirs_arg,
                json_mode=json_mode,
            )
        if args.command == 'status':
            st = status_dashboard(dash_home=home)
            if json_mode:
                print(json.dumps(st))
            else:
                if st['running']:
                    print(f"running pid={st['pid']} url={st['url']}")
                else:
                    print('stopped' + (' (stale server.json detected)' if st.get('stale') else '')
                          + (' (startup requires Linux /proc)' if st.get('startup_supported') is False else ''))
            return 0
        if args.command == 'restart':
            if json_mode or any(hasattr(args, field) for field in ('board_home', 'host', 'port', 'supervision_state_dir')):
                raise dash_data.DashboardError('restart uses the existing dashboard configuration and interactive terminal output; supply only --dashboard-home if needed')
            return restart_dashboard(dash_home=home)
        if args.command == 'stop':
            res = stop_dashboard(dash_home=home)
            if json_mode:
                print(json.dumps(res))
            else:
                if res.get('stopped'):
                    print(f"stopped pid={res.get('pid')}")
                elif res.get('stale_cleaned'):
                    print('cleaned stale server.json')
                else:
                    print('already stopped')
            return 0
    except (dash_data.DashboardError, OSError) as error:
        if json_mode:
            print(json.dumps({'ok': False, 'error': str(error)}))
        else:
            print(f'error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    raise SystemExit(main())
