#!/usr/bin/env python3
"""Entry point for the PA²S local operator dashboard CLI/server."""
import importlib.util
import contextlib
import fcntl
import os
from pathlib import Path
import sys
import stat

sys.dont_write_bytecode = True


def _load_dashboard_pkg():
    logical = Path(os.path.abspath(__file__))
    if logical.name == 'dashboard.py' and logical.parent.name == 'scripts':
        install_root = logical.parents[1]
        pkg_dir = install_root / 'dashboard'
    else:
        install_root = logical.parent
        pkg_dir = install_root / 'dashboard_app'
    init_file = pkg_dir / '__init__.py'
    if not init_file.is_file():
        raise ImportError('dashboard_app package not found near ' + str(logical))
    if str(pkg_dir.parent) not in sys.path:
        sys.path.insert(0, str(pkg_dir.parent))
    spec = importlib.util.spec_from_file_location(
        'dashboard_app', init_file, submodule_search_locations=[str(pkg_dir)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules['dashboard_app'] = module
    spec.loader.exec_module(module)
    data_spec = importlib.util.spec_from_file_location('dashboard_app.data', pkg_dir / 'data.py')
    data_mod = importlib.util.module_from_spec(data_spec)
    sys.modules['dashboard_app.data'] = data_mod
    data_spec.loader.exec_module(data_mod)
    data_mod._INSTALL_ROOT = install_root
    srv_spec = importlib.util.spec_from_file_location('dashboard_app.server', pkg_dir / 'server.py')
    srv_mod = importlib.util.module_from_spec(srv_spec)
    sys.modules['dashboard_app.server'] = srv_mod
    srv_spec.loader.exec_module(srv_mod)
    srv_mod._ENTRY_PATH = str(logical)
    return srv_mod


def _read_only_invocation(argv):
    if not argv or '--help' in argv or '-h' in argv:
        return True
    values = ('--dashboard-home', '--board-home', '--host', '--port', '--supervision-state-dir')
    index = 0
    while index < len(argv):
        argument = argv[index]
        if argument in values:
            index += 2
        elif argument == '--json' or any(argument.startswith(option + '=') for option in values):
            index += 1
        else:
            return argument == 'status'
    return True


@contextlib.contextmanager
def _launcher_update_lock():
    logical = Path(os.path.abspath(__file__))
    if logical.name != 'dashboard':
        yield None
        return
    lock_path = logical.parent / '.ai-budget.lock'
    inherited = os.environ.get('PA2S_DASHBOARD_RESTORE_FD')
    if inherited is not None and not inherited.isdecimal():
        raise RuntimeError('cannot verify the dashboard update lock')
    read_only = inherited is None and _read_only_invocation(sys.argv[1:])
    if inherited is not None:
        fd = int(inherited)
    else:
        flags = os.O_RDONLY if read_only else os.O_CREAT | os.O_RDWR
        try:
            fd = os.open(lock_path, flags | os.O_NOFOLLOW, 0o600)
        except FileNotFoundError:
            if not read_only:
                raise
            yield None
            if os.path.lexists(lock_path):
                raise RuntimeError('PA²S update state changed during dashboard inspection; wait, then retry pa2s dashboard status')
            return
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or not os.path.samestat(info, lock_path.lstat())):
            raise RuntimeError('cannot verify the dashboard update lock')
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if inherited is not None else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('PA²S update is in progress; wait for it to finish, then retry the original dashboard command (for example, pa2s dashboard start)') from None
        yield fd if inherited is not None else None
    finally:
        if inherited is None:
            os.close(fd)


def main():
    try:
        with _launcher_update_lock() as inherited:
            server = _load_dashboard_pkg()
        if inherited is not None and not hasattr(server, '_startup_update_lock'):
            os.close(inherited)
            os.environ.pop('PA2S_DASHBOARD_RESTORE_FD', None)
        return server.main()
    except ImportError as error:
        print(f'error: Dashboard package unavailable ({error}). Inspect pa2s status and retry pa2s update.', file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
