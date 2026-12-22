#!/usr/bin/env python3
"""Entry point for the PA²S local operator dashboard CLI/server."""
import importlib.util
import os
from pathlib import Path
import sys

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


if __name__ == '__main__':
    raise SystemExit(_load_dashboard_pkg().main())
