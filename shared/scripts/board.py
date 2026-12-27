#!/usr/bin/env python3
"""Entry point for the PA²S client-agnostic shared local board."""
import importlib.util
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True


def _load_board_pkg():
    logical = Path(os.path.abspath(__file__))
    if logical.name == 'board.py' and logical.parent.name == 'scripts':
        install_root = logical.parents[1]
        pkg_dir = install_root / 'board'
    else:
        install_root = logical.parent
        pkg_dir = install_root / 'board_app'
    init_file = pkg_dir / '__init__.py'
    if not init_file.is_file():
        raise ImportError('board_app package not found near ' + str(logical))
    if str(pkg_dir.parent) not in sys.path:
        sys.path.insert(0, str(pkg_dir.parent))
    spec = importlib.util.spec_from_file_location(
        'board_app', init_file, submodule_search_locations=[str(pkg_dir)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules['board_app'] = module
    module._INSTALL_ROOT = install_root
    module._ENTRY_PATH = str(logical)
    spec.loader.exec_module(module)
    cli_spec = importlib.util.spec_from_file_location('board_app.cli', pkg_dir / 'cli.py')
    cli_mod = importlib.util.module_from_spec(cli_spec)
    sys.modules['board_app.cli'] = cli_mod
    cli_spec.loader.exec_module(cli_mod)
    cli_mod._INSTALL_ROOT = install_root
    cli_mod._ENTRY_PATH = str(logical)
    router_mod = sys.modules.get('board_app.router')
    if router_mod is not None:
        router_mod._INSTALL_ROOT = install_root
        router_mod._ENTRY_PATH = str(logical)
    return cli_mod


if __name__ == '__main__':
    raise SystemExit(_load_board_pkg().main())
