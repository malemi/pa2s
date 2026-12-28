from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'shared/supervision'))
sys.path.insert(0, str(ROOT))
import path_migration_state as migration
import goal_acceptance
from goal_store import GoalStore
from shared.board.store import BoardStore
from shared.board.router_store import RouterStore
from shared.dashboard import data as dashboard
from shared.memory import store as memory_store
from shared.supervision.ledger import Ledger
from shared.supervision.store import Store


class Journal:
    def __init__(self):
        self.operations = []

    def step(self, kind, data, mutate):
        self.operations.append((kind, data))
        mutate()

    def replace_file(self, path, body, mode=None):
        original = path.read_bytes()
        self.operations.append(('file', (path, original, path.stat().st_mode)))
        path.write_bytes(body)
        if mode is not None:
            path.chmod(mode)

    def rename(self, old, new):
        self.operations.append(('rename', (old, new)))
        old.rename(new)

    def replace_link(self, path, target):
        self.operations.append(('link', (path, os.readlink(path))))
        path.unlink()
        path.symlink_to(target)

    def rollback(self):
        for kind, data in reversed(self.operations):
            if kind == 'rename':
                data[1].rename(data[0])
            elif kind == 'file':
                data[0].write_bytes(data[1])
                data[0].chmod(data[2])
            elif kind == 'link':
                data[0].unlink()
                data[0].symlink_to(data[1])
            else:
                migration.undo(kind, data)


@pytest.fixture
def roots(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    old = home / '.local/state/mrcall-ai-kit'
    new = old.with_name('pa2s')
    old.mkdir(parents=True, mode=0o700)
    config = home / '.config/mrcall-ai-kit'
    config.mkdir(parents=True)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.config'))
    monkeypatch.setattr(migration, 'cron_read', lambda: None)
    return home, old, new, config


def make_catalog(old):
    env = {'MRCALL_KIT_MEMORY_HOME': str(old / 'memory')}
    db = memory_store.open_catalog_db(env)
    db.close()
    return old / 'memory/catalog.sqlite', env


def sqlite_value(path, sql, args=()):
    with migration.connect(path, readonly=True) as db:
        return db.execute(sql, args).fetchall()


def fixture_databases(old, outside):
    catalog, env = make_catalog(old)
    projects = old / 'memory/projects'
    project = '/fixture/project'
    db = memory_store.open_project_db(project, env=env)
    db.close()
    project_path = memory_store.paths.project_db_path(project, env=env)
    pending_path = projects / 'retired-fixture.sqlite'
    pending_source = projects / 'pending-fixture.sqlite'
    with closing(sqlite3.connect(pending_path)) as db, db:
        db.executescript('CREATE TABLE sessions (id TEXT);')
    with closing(sqlite3.connect(catalog)) as db, db:
        db.execute('INSERT OR REPLACE INTO projects(root,db_path,activated_at) VALUES(?,?,?)', (project, str(project_path), 1))
        db.execute('INSERT INTO pending_retirements(old_root,retired_root,old_db_path,retired_db_path,activated_at) VALUES(?,?,?,?,?)', ('/pending', 'retired:/pending:1', str(pending_source), str(pending_path), 1))
    board = BoardStore(old / 'board')
    board.close()
    ledger_path = old / 'ledger/ledger.sqlite3'
    ledger = Ledger(ledger_path)
    state = old / 'supervision'
    db = Store(state, ledger_path=ledger_path)
    db.close()
    ext = Store(outside, ledger_path=ledger_path)
    ext.close()
    with ledger.conn:
        ledger.conn.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)', ('c', 's', 'wake', str(state), 't', 1))
        ledger.conn.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)', ('ext', 'x', 'wake', str(outside), 'u', 2))
        ledger.conn.execute('INSERT INTO claims VALUES(?,?,?,?)', ('target', str(state), 't', 1))
    ledger.close()
    return catalog, project, project_path, pending_path, ledger_path


def fixture_goal(old):
    root = old / 'goals'
    root.mkdir()
    (root / 'state').mkdir()
    bundle = root / 'acceptance/bundle'
    bundle.mkdir(parents=True)
    (bundle / 'check.py').write_text('print(True)\n')
    fd = goal_acceptance.directory_fd(bundle)
    try:
        manifest = goal_acceptance.tree_read(fd)
    finally:
        os.close(fd)
    config = {'mode': 'local', 'version': 1, 'root': str(root), 'native_paths': [],
              'ledger_path': str(old / 'ledger/ledger.sqlite3')}
    (root / 'config.json').write_text(json.dumps(config))
    acceptance = {'bundle_path': str(bundle), 'checker_manifest': manifest,
                  'bundle_digest': goal_acceptance.digest(manifest),
                  'candidate_root': str(root / 'candidate'), 'checker_root': '/fixture/checker',
                  'candidate_argv': ['/usr/bin/python3', '{candidate}/main.py'],
                  'checker_argv': ['/usr/bin/python3', '{checker}/check.py'],
                  'executables': {name: goal_acceptance.executable_identity('/usr/bin/python3') for name in ('candidate_argv', 'checker_argv')}}
    goal = {'id': 'goal', 'status': 'open', 'generation': 2, 'acceptance': acceptance,
            'acceptance_digest': goal_acceptance.digest(acceptance), 'last_receipt': {'run_path': str(root / 'runs/older')}}
    goal_path = root / 'state/goals.sqlite3'
    GoalStore(goal_path)
    with closing(sqlite3.connect(goal_path)) as db, db:
        db.execute('INSERT INTO goals VALUES (?,?)', ('goal', json.dumps(goal)))
        db.execute('INSERT INTO receipts VALUES (?,?,?,?)', ('old-receipt', 'goal', 1, json.dumps(goal['last_receipt'])))
    return goal_path, goal


def apply_fixture(home, old, new, config, *, forward=True):
    plan = migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
    journal = Journal()
    journal.plan = plan
    migration.suspend(plan, journal)
    fence = config.with_name('private-fence')
    with migration.tick_fence(plan):
        journal.rename(config, fence)
        migration.quiesce(plan, journal)
        journal.rename(old, new)
        migration.apply(plan, journal)
        migration.prepare(plan, journal, fence)
    if forward:
        journal.rename(fence, config.with_name('pa2s'))
        migration.finish(plan, journal)
    return journal


def test_catalog_ledger_external_root_goal_and_recovery(roots, monkeypatch):
    home, old, new, config = roots
    outside = home / 'outside'
    catalog, project, project_path, pending, ledger = fixture_databases(old, outside)
    with RouterStore(old / 'board') as router:
        router_project = str(old / 'fixture-project')
        claim = router.claim_delivery('fixture-entry', 1, router_project, 'claude', 'sender', 'codex', 'receiver')
        assert router.reserve_submission(
            [claim['delivery_id']], 'fixture-attempt', router_project, 'codex', 'receiver',
            target_limit=6, project_limit=20, window_seconds=60,
        )[0]
        router.update_delivery(claim['delivery_id'], state='delivered')
    goal_path, goal = fixture_goal(old)
    journal = apply_fixture(home, old, new, config, forward=False)
    assert not old.exists()
    assert sqlite_value(new / 'memory/catalog.sqlite', 'SELECT db_path FROM projects WHERE root=?', (project,)) == [(str(new / project_path.relative_to(old)),)]
    assert sqlite_value(new / 'memory/catalog.sqlite', 'SELECT old_db_path,retired_db_path FROM pending_retirements') == [(str(new / 'memory/projects/pending-fixture.sqlite'), str(new / pending.relative_to(old)))]
    data = dashboard.read_recall(env={'MRCALL_KIT_MEMORY_HOME': str(new / 'memory')})
    assert project in [item['project_root'] for item in data['projects']]
    assert sqlite_value(new / 'ledger/ledger.sqlite3', 'SELECT state_root FROM claims') == [(str(new / 'supervision'),)]
    assert sqlite_value(new / 'board/router.sqlite3', 'SELECT project_root FROM submission_attempts') == [(str(new / 'fixture-project'),)]
    assert set(sqlite_value(new / 'ledger/ledger.sqlite3', 'SELECT state_root FROM messages')) == {(str(new / 'supervision'),), (str(outside),)}
    assert sqlite_value(outside / 'state.sqlite3', "SELECT value FROM meta WHERE key='ledger_path'") == [(str(new / ledger.relative_to(old)),)]
    actual_goal = json.loads(sqlite_value(new / goal_path.relative_to(old), 'SELECT document FROM goals')[0][0])
    assert actual_goal['acceptance']['bundle_path'] == str(new / 'goals/acceptance/bundle')
    assert actual_goal['acceptance_digest'] == goal_acceptance.digest(actual_goal['acceptance'])
    assert actual_goal['last_receipt'] == goal['last_receipt']
    assert sqlite_value(new / goal_path.relative_to(old), 'SELECT event FROM audit') == [('path-migration',)]
    assert sqlite_value(new / goal_path.relative_to(old), 'SELECT document FROM receipts') == [(json.dumps(goal['last_receipt']),)]
    journal.rollback()
    assert old.exists() and not new.exists()
    assert sqlite_value(catalog, 'SELECT db_path FROM projects WHERE root=?', (project,)) == [(str(project_path),)]
    assert sqlite_value(old / 'board/router.sqlite3', 'SELECT project_root FROM submission_attempts') == [(router_project,)]
    assert sqlite_value(goal_path, 'SELECT document FROM goals') == [(json.dumps(goal),)]
    assert sqlite_value(goal_path, 'SELECT event FROM audit') == []
    apply_fixture(home, old, new, config)
    assert memory_store.recover_pending_retirements(env={'MRCALL_KIT_MEMORY_HOME': str(new / 'memory')}) == 1
    assert sqlite_value(new / 'memory/catalog.sqlite', 'SELECT count(*) FROM pending_retirements') == [(0,)]
    assert sqlite_value(new / 'memory/catalog.sqlite', "SELECT db_path FROM projects WHERE root='retired:/pending:1'") == [(str(new / pending.relative_to(old)),)]


@pytest.mark.parametrize('which', ['catalog', 'board', 'ledger', 'state', 'goal', 'memory'])
@pytest.mark.parametrize('kind', ['reader', 'writer'])
def test_busy_database_refuses_and_retries(roots, monkeypatch, which, kind):
    home, old, new, config = roots
    catalog, project, project_path, pending, ledger = fixture_databases(old, home / 'outside')
    goal_path, _ = fixture_goal(old)
    path = {'catalog': catalog, 'board': old / 'board/board.sqlite3', 'ledger': ledger,
            'state': old / 'supervision/state.sqlite3', 'goal': goal_path, 'memory': project_path}[which]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE migration_busy_fixture(value INTEGER)')
        db.execute('INSERT INTO migration_busy_fixture VALUES(1)')
    source = '''import sqlite3,sys
p, kind = sys.argv[1:]
db = sqlite3.connect(p)
if kind == 'reader':
    db.execute('BEGIN')
    db.execute('SELECT * FROM migration_busy_fixture').fetchall()
else:
    db.execute('BEGIN IMMEDIATE')
    db.execute('UPDATE migration_busy_fixture SET value=9')
print('ready', flush=True)
sys.stdin.read(1)
db.rollback()
db.close()
'''
    proc = subprocess.Popen([sys.executable, '-c', source, str(path), kind], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == 'ready'
        if kind == 'reader':
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('UPDATE migration_busy_fixture SET value=2')
        plan = migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
        journal = Journal()
        monkeypatch.setattr(migration, 'wait_for_writers', lambda plan: None)
        journal.rename(config, config.with_name('private-fence'))
        with pytest.raises((ValueError, sqlite3.Error)):
            migration.quiesce(plan, journal)
        journal.rollback()
        assert old.exists() and not new.exists() and config.exists()
    finally:
        proc.stdin.write('x'); proc.stdin.flush()
        assert proc.wait(timeout=10) == 0
    assert sqlite_value(path, 'SELECT * FROM migration_busy_fixture') == [(2 if kind == 'reader' else 1,)]
    apply_fixture(home, old, new, config)
    assert sqlite_value(new / path.relative_to(old), 'SELECT * FROM migration_busy_fixture') == [(2 if kind == 'reader' else 1,)]


def test_cron_block_hash_and_environment_preserved(roots):
    from cron import Cron
    home, old, new, config = roots
    cli = config / 'supervision/cli.py'
    cli.parent.mkdir(); cli.touch()
    state = old / 'supervision'
    cron = Cron(state, cli_path=cli, env={'HOME': str(home), 'PATH': os.defpath})
    foreign = '# foreign job\n30 1 * * * /usr/bin/true\n0 0 * * * ' + str(old) + '-evidence/rotate.sh\n'
    # A previous release emitted the legacy assignment.
    command = cron.command(board_home=old / 'board').replace('PA2S_BOARD_HOME=', 'MRCALL_KIT_BOARD_HOME=')
    existing = foreign + cron.start + '\n' + command + '\n' + cron.end + '\n'
    paths = set()
    result = migration.cron_plan(existing, [(config, config.with_name('pa2s')), (old, new)], cli, paths)
    assert result['middle'] == foreign and result['new'].startswith(foreign)
    target = Cron(new / 'supervision', cli_path=config.with_name('pa2s') / 'supervision/cli.py')
    assert target.start in result['new'] and target.end in result['new']
    assert 'PA2S_BOARD_HOME=' + str(new / 'board') in result['new']
    assert paths == {state}


def test_owned_runtime_relocates_actual_dependency(roots):
    import importlib.metadata
    import shutil
    import venv
    import websockets
    home, old, new, config = roots
    root = old / 'supervision/runtime'
    root.mkdir(parents=True, mode=0o700)
    marker = root / '.ai-kit-owned'
    marker.write_text('supervision-runtime-v1\n'); marker.chmod(0o600)
    venv.EnvBuilder(with_pip=False).create(root)
    site = Path(subprocess.check_output([str(root / 'bin/python'), '-I', '-c', 'import sysconfig; print(sysconfig.get_path("purelib"))'], text=True).strip())
    package = Path(websockets.__file__).parent
    distribution = Path(importlib.metadata.distribution('websockets')._path)
    shutil.copytree(package, site / package.name)
    shutil.copytree(distribution, site / distribution.name)
    executable = root / 'bin/fixture'
    executable.write_text(f'#!{root}/bin/python\nprint("ok")\n'); executable.chmod(0o755)
    assert migration.runtime.ready(root)
    journal = apply_fixture(home, old, new, config, forward=False)
    new_root = new / root.relative_to(old)
    assert migration.runtime.python_interpreter(new_root) == str(new_root / 'bin/python')
    assert (new_root / 'bin/fixture').read_text().splitlines()[0] == '#!' + str(new_root / 'bin/python')
    assert str(root) not in (new_root / 'bin/activate').read_text()
    journal.rollback()
    assert migration.runtime.ready(root)
    assert executable.read_text().splitlines()[0] == '#!' + str(root / 'bin/python')


@pytest.mark.parametrize('initial_active,linked', [(True, True), (False, False)])
def test_service_and_cron_suspend_restart_rollback(roots, monkeypatch, initial_active, linked):
    home, old, new, config = roots
    fixture_databases(old, home / 'outside')
    fixture_goal(old)
    unit = home / '.config/systemd/user/fixture.service'
    unit.parent.mkdir(parents=True)
    body = f'[Service]\nExecStart=/usr/bin/python3 -I {old}/goals/code/goal_service.py --config {old}/goals/config.json\nReadWritePaths={old}/goals\n'
    if linked:
        target = old / 'goals/fixture.service'
        target.write_text(body)
        unit.symlink_to(target)
        enabled = unit.parent / 'default.target.wants/fixture.service'
        enabled.parent.mkdir()
        enabled.symlink_to(os.path.relpath(target, enabled.parent))
        original_enabled = os.readlink(enabled)
        alias = unit.parent / 'multi-user.target.wants/fixture.service'
        alias.parent.mkdir()
        alias.symlink_to('../fixture.service')
    else:
        unit.write_text(body)
    service = {'active': initial_active, 'events': []}
    cron = migration.Cron(old / 'supervision', cli_path=config / 'supervision/cli.py', env={'HOME': str(home), 'PATH': os.defpath})
    Path(cron.cli_path).parent.mkdir(); Path(cron.cli_path).touch()
    original_cron = '# foreign\n' + cron.start + '\n' + cron.command() + '\n' + cron.end + '\n'
    tab = {'value': original_cron}
    monkeypatch.setattr(migration, 'cron_read', lambda: tab['value'])
    monkeypatch.setattr(migration, 'cron_write', lambda value: tab.update(value=value))
    def systemctl(*args, expected=(0,)):
        service['events'].append(args[0])
        if args[0] == 'is-active':
            return 'active' if service['active'] else 'inactive'
        if args[0] == 'stop':
            service['active'] = False
        elif args[0] == 'start':
            service['active'] = True
        return ''
    monkeypatch.setattr(migration, 'systemctl', systemctl)
    journal = apply_fixture(home, old, new, config, forward=False)
    assert not service['active'] and 'start' not in service['events']
    assert str(new / 'goals/code/goal_service.py') in unit.read_text()
    if linked:
        assert unit.resolve() == enabled.resolve() == alias.resolve() == new / 'goals/fixture.service'
    assert tab['value'] == '# foreign\n'
    journal.rollback()
    assert service['active'] == initial_active and unit.read_text() == body and tab['value'] == original_cron
    if linked:
        assert os.readlink(unit) == str(target) and os.readlink(enabled) == original_enabled
        assert os.readlink(alias) == '../fixture.service' and alias.resolve() == target
    service['events'].clear()
    completed = apply_fixture(home, old, new, config)
    assert service['active'] == initial_active and ('start' in service['events']) == initial_active
    assert str(old) not in tab['value'] and '# foreign\n' in tab['value']
    if linked:
        assert unit.resolve() == enabled.resolve() == alias.resolve() == new / 'goals/fixture.service'
    service['events'].clear()
    migration.finish(completed.plan, Journal())
    assert service['active'] == initial_active and 'start' not in service['events'] and 'stop' not in service['events']


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='dashboard PID ownership uses /proc')
def test_running_dashboard_relocated_with_explicit_roots(roots, monkeypatch):
    import shutil
    home, old, new, config = roots
    fixture_databases(old, home / 'outside')
    cli = config / 'dashboard'
    shutil.copyfile(ROOT / 'shared/scripts/dashboard.py', cli)
    shutil.copytree(ROOT / 'shared/dashboard', config / 'dashboard_app')
    monkeypatch.setenv('HOME', str(home))
    args = [sys.executable, '-B', str(cli), '--dashboard-home', str(old / 'dashboard'),
            '--board-home', str(old / 'board'), '--supervision-state-dir', str(old / 'supervision'), '--json', 'start']
    started = subprocess.run(args, text=True, capture_output=True, check=True)
    port = json.loads(started.stdout)['port']
    original_run = subprocess.run
    def quiet_dashboard(argv, **kwargs):
        if isinstance(argv, list) and 'start' in argv and any(str(word).endswith('/dashboard') for word in argv):
            kwargs.setdefault('capture_output', True)
            kwargs.setdefault('text', True)
        return original_run(argv, **kwargs)
    monkeypatch.setattr(migration.subprocess, 'run', quiet_dashboard)
    try:
        journal = apply_fixture(home, old, new, config, forward=False)
        assert not (new / 'dashboard/server.json').exists()
        journal.rollback()
        restored = migration.dashboard_status({'cli': str(cli), 'home': str(old / 'dashboard')})
        assert restored['running'] and restored['port'] == port
        completed = apply_fixture(home, old, new, config)
        target = {'cli': str(config.with_name('pa2s') / 'dashboard'), 'home': str(new / 'dashboard')}
        status = migration.dashboard_status(target)
        assert status['running'] and status['port'] == port
        command = migration.proc_argv(status['pid'])
        assert str(new / 'board') in command and str(new / 'supervision') in command
        migration.finish(completed.plan, Journal())
        assert migration.dashboard_status(target)['pid'] == status['pid']
    finally:
        for location, state in ((config, old), (config.with_name('pa2s'), new)):
            if (location / 'dashboard').is_file() and (state / 'dashboard/server.json').exists():
                migration.dashboard_control({'cli': str(location / 'dashboard'), 'home': str(state / 'dashboard'), 'port': port}, False)


def test_dashboard_plan_skips_dead_predecessor_pid_without_proc(roots, monkeypatch):
    monkeypatch.delenv('PA2S_DASHBOARD_HOME', raising=False)
    monkeypatch.delenv('MRCALL_KIT_DASHBOARD_HOME', raising=False)
    _, old, _, _ = roots
    dashboard_home = old / 'dashboard'
    dashboard_home.mkdir(mode=0o700)
    record = dashboard_home / 'server.json'
    dead = subprocess.Popen([sys.executable, '-c', 'pass'])
    dead.wait(timeout=10)
    # The predecessor wrote null start ticks on macOS, where /proc is absent.
    info = {'pid': dead.pid, 'start_ticks': None, 'host': '127.0.0.1', 'port': 12345}
    record.write_text(json.dumps(info))
    record.chmod(0o600)
    cli = ROOT / 'shared/scripts/dashboard.py'
    run = subprocess.run
    simulated = ("import runpy, sys; module = runpy.run_path(sys.argv[1]); "
                 "server = module['_load_dashboard_pkg'](); sys.platform = 'darwin'; "
                 "raise SystemExit(server.main(sys.argv[2:]))")

    def run_without_proc(argv, **kwargs):
        assert argv[:3] == [sys.executable, '-B', str(cli)]
        return run([sys.executable, '-B', '-c', simulated, *argv[2:]], **kwargs)

    monkeypatch.setattr(migration.subprocess, 'run', run_without_proc)
    monkeypatch.setattr(migration.sys, 'platform', 'darwin')
    assert migration.dashboard_plan([old], cli, []) == []
    assert json.loads(record.read_text()) == info
    info['pid'] = os.getpid()
    record.write_text(json.dumps(info))
    with pytest.raises(ValueError, match='cannot establish dashboard status'):
        migration.dashboard_plan([old], cli, [])
    assert json.loads(record.read_text()) == info


@pytest.mark.parametrize('kind', ['catalog', 'ledger', 'goals', 'state', 'external-state'])
def test_late_structured_rows_and_databases_refused_before_move(roots, kind):
    home, old, new, config = roots
    catalog, project, project_path, pending, ledger = fixture_databases(old, home / 'outside')
    goal_path, goal = fixture_goal(old)
    plan = migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
    if kind == 'catalog':
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute('INSERT INTO projects(root,db_path,activated_at) VALUES(?,?,?)', ('/late', str(project_path), 2))
    elif kind == 'ledger':
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)', ('late', 's', 'wake', str(old / 'supervision'), 't', 2))
    elif kind == 'goals':
        with closing(sqlite3.connect(goal_path)) as db, db:
            db.execute('INSERT INTO goals VALUES (?,?)', ('late', json.dumps({**goal, 'id': 'late'})))
    else:
        state = (old / 'late-state') if kind == 'state' else (home / 'late-external')
        Store(state, ledger_path=ledger).close()
        if kind == 'external-state':
            with closing(sqlite3.connect(ledger)) as db, db:
                db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)', ('late', 's', 'wake', str(state), 't', 2))
    journal = Journal()
    journal.rename(config, config.with_name('private-fence'))
    with pytest.raises(ValueError, match='persistent state changed after preflight'):
        migration.quiesce(plan, journal)
    journal.rollback()
    assert old.exists() and not new.exists() and config.exists()
    apply_fixture(home, old, new, config)
    if kind == 'catalog':
        assert sqlite_value(new / 'memory/catalog.sqlite', "SELECT db_path FROM projects WHERE root='/late'") == [(str(new / project_path.relative_to(old)),)]
    elif kind == 'ledger':
        assert sqlite_value(new / 'ledger/ledger.sqlite3', "SELECT state_root FROM messages WHERE client_id='late'") == [(str(new / 'supervision'),)]
    elif kind == 'goals':
        document = json.loads(sqlite_value(new / goal_path.relative_to(old), "SELECT document FROM goals WHERE id='late'")[0][0])
        assert document['acceptance']['bundle_path'] == str(new / 'goals/acceptance/bundle')
        assert document['acceptance_digest'] == goal_acceptance.digest(document['acceptance'])
    else:
        moved_state = (new / state.relative_to(old)) if kind == 'state' else state
        assert sqlite_value(moved_state / 'state.sqlite3', "SELECT value FROM meta WHERE key='ledger_path'") == [(str(new / ledger.relative_to(old)),)]


def test_stale_owned_goal_socket_moved_without_discarding_inode(roots):
    import socket
    home, old, new, config = roots
    fixture_goal(old)
    endpoint = old / 'goals/control.sock'
    lock = endpoint.parent / 'state/service.lock'
    lock.touch(mode=0o600)
    with migration.local_socket_address(endpoint) as address, socket.socket(socket.AF_UNIX) as listener:
        listener.bind(address)
        endpoint.chmod(0o600)
    identity = migration.goal_socket_identity(endpoint)
    journal = apply_fixture(home, old, new, config, forward=False)
    assert migration.goal_socket_identity(new / 'goals/control.sock') == identity
    journal.rollback()
    assert migration.goal_socket_identity(endpoint) == identity
    apply_fixture(home, old, new, config)
    assert migration.goal_socket_identity(new / 'goals/control.sock') == identity


def test_goal_socket_listener_refuses_before_move(roots):
    import socket
    home, old, new, config = roots
    fixture_goal(old)
    endpoint = old / 'goals/control.sock'
    (endpoint.parent / 'state/service.lock').touch(mode=0o600)
    with migration.local_socket_address(endpoint) as address, socket.socket(socket.AF_UNIX) as listener:
        listener.bind(address)
        listener.listen(1)
        endpoint.chmod(0o600)
        plan = migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
        journal = Journal()
        with migration.tick_fence(plan):
            journal.rename(config, config.with_name('private-fence'))
            with pytest.raises(ValueError, match='still (has a live endpoint|accepts connections)'):
                migration.quiesce(plan, journal)
        journal.rollback()
        assert old.exists() and endpoint.is_socket() and not new.exists() and config.exists()


def test_goal_external_executable_drift_preserved_without_rebinding(roots):
    home, old, new, config = roots
    goal_path, goal = fixture_goal(old)
    for binding in goal['acceptance']['executables'].values():
        binding['sha256'] = '0' * 64
    goal['acceptance_digest'] = goal_acceptance.digest(goal['acceptance'])
    with closing(sqlite3.connect(goal_path)) as db, db:
        db.execute('UPDATE goals SET document=?', (json.dumps(goal),))
    original = goal['acceptance']['executables']
    apply_fixture(home, old, new, config)
    moved_db = new / goal_path.relative_to(old)
    relocated = json.loads(sqlite_value(moved_db, 'SELECT document FROM goals')[0][0])
    assert relocated['acceptance']['executables'] == original
    assert relocated['acceptance_digest'] == goal_acceptance.digest(relocated['acceptance'])
    assert all(goal_acceptance.executable_identity(relocated['acceptance'][field][0]) != binding
               for field, binding in original.items())
    audit = json.loads(sqlite_value(moved_db, 'SELECT payload FROM audit')[0][0])
    assert audit['verified_relocated_executables'] == []
    assert audit['retained_external_executables'] == ['candidate_argv', 'checker_argv']


def test_drifted_executable_that_would_move_is_refused(roots):
    home, old, new, config = roots
    goal_path, goal = fixture_goal(old)
    executable = old / 'candidate'
    executable.write_text('#!/bin/sh\nexit 0\n')
    executable.chmod(0o755)
    goal['acceptance']['candidate_argv'][0] = str(executable)
    goal['acceptance']['executables']['candidate_argv'] = goal_acceptance.executable_identity(str(executable))
    goal['acceptance_digest'] = goal_acceptance.digest(goal['acceptance'])
    with closing(sqlite3.connect(goal_path)) as db, db:
        db.execute('UPDATE goals SET document=?', (json.dumps(goal),))
    executable.write_text('#!/bin/sh\nexit 1\n')
    with pytest.raises(ValueError, match='goal executable identity changed: candidate_argv'):
        migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
    assert old.exists() and config.exists() and not new.exists()


def test_external_systemd_alias_into_moved_goal_is_refused_before_mutation(roots, monkeypatch):
    home, old, new, config = roots
    fixture_goal(old)
    target = old / 'goals/fixture.service'
    target.write_text(f'[Service]\nExecStart=/usr/bin/python3 -I {old}/goals/code/goal_service.py --config {old}/goals/config.json\n')
    outside = home / 'external-unit-alias'
    outside.symlink_to(target)
    unit = home / '.config/systemd/user/fixture.service'
    unit.parent.mkdir(parents=True)
    unit.symlink_to(outside)
    monkeypatch.setattr(migration, 'systemctl', lambda *args, **kwargs: 'inactive')
    with pytest.raises(ValueError, match='unmapped external symlink alias'):
        migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
    assert unit.resolve() == target and outside.resolve() == target
    assert old.exists() and config.exists() and not new.exists()


def archived_sqlite(old, *, checkpoint=True, relative='reviews/historical/native/memory-store/catalog.sqlite'):
    path = old / relative
    path.parent.mkdir(parents=True, mode=0o700)
    script = """import os,sqlite3,sys
os.umask(0o077)
db=sqlite3.connect(sys.argv[1])
db.execute('PRAGMA journal_mode=WAL')
db.execute('PRAGMA wal_autocheckpoint=0')
db.execute('CREATE TABLE evidence(value INTEGER)')
db.execute('INSERT INTO evidence VALUES(42)')
db.commit()
if sys.argv[2] == 'yes':
    assert db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone() == (0,0,0)
os._exit(0)
"""
    subprocess.run([sys.executable, '-c', script, str(path), 'yes' if checkpoint else 'no'], check=True)
    return path


def archive_group_bytes(path):
    return [(entry.stat().st_ino, entry.read_bytes()) for entry in
            (path, Path(str(path) + '-wal'), Path(str(path) + '-shm'))]


def test_opaque_archived_sqlite_bytes_and_inodes_preserved(roots):
    home, old, new, config = roots
    database = archived_sqlite(old)
    original = archive_group_bytes(database)
    journal = apply_fixture(home, old, new, config, forward=False)
    moved = new / database.relative_to(old)
    assert archive_group_bytes(moved) == original
    journal.rollback()
    assert archive_group_bytes(database) == original
    apply_fixture(home, old, new, config)
    assert archive_group_bytes(moved) == original
    db = sqlite3.connect(moved.as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        assert db.execute('SELECT value FROM evidence').fetchall() == [(42,)]
    finally:
        db.close()
    assert archive_group_bytes(moved) == original


@pytest.mark.parametrize('kind', ['reader', 'writer'])
def test_opaque_archive_busy_reader_writer_refuses_before_mutation(roots, kind):
    home, old, new, config = roots
    database = archived_sqlite(old)
    script = """import os,sqlite3,sys
db=sqlite3.connect(sys.argv[1])
if sys.argv[2]=='reader':
    db.execute('BEGIN')
    db.execute('SELECT * FROM evidence').fetchall()
else:
    db.execute('BEGIN IMMEDIATE')
    db.execute('UPDATE evidence SET value=9')
print('ready',flush=True)
sys.stdin.read(1)
db.rollback()
os._exit(0)
"""
    worker = subprocess.Popen([sys.executable, '-c', script, str(database), kind], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert worker.stdout.readline().strip() == 'ready'
        plan = migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
        original = archive_group_bytes(database)
        with pytest.raises(ValueError, match='archived SQLite group is busy|still has open descriptors'):
            with migration.tick_fence(plan):
                pytest.fail('active archived connection escaped the fence')
        assert archive_group_bytes(database) == original
        assert old.exists() and not new.exists() and config.exists()
    finally:
        worker.stdin.write('x')
        worker.stdin.flush()
        assert worker.wait(timeout=10) == 0
    original = archive_group_bytes(database)
    apply_fixture(home, old, new, config)
    assert archive_group_bytes(new / database.relative_to(old)) == original


def test_nonempty_opaque_wal_refuses_without_modifying_evidence(roots):
    home, old, new, config = roots
    database = archived_sqlite(old, checkpoint=False)
    original = archive_group_bytes(database)
    with pytest.raises(ValueError, match='opaque archived SQLite WAL is nonempty'):
        migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
    assert archive_group_bytes(database) == original
    assert old.exists() and not new.exists() and config.exists()


def test_unknown_sqlite_group_outside_archive_refuses(roots):
    home, old, new, config = roots
    database = archived_sqlite(old, relative='unrecognized/current.sqlite')
    original = archive_group_bytes(database)
    with pytest.raises(ValueError, match='unexplained SQLite sidecar'):
        migration.preflight(home, [(config, config.with_name('pa2s')), (old, new)])
    assert archive_group_bytes(database) == original
    assert old.exists() and not new.exists() and config.exists()


def test_explicit_supervision_root_under_reviews_remains_live(roots):
    home, old, new, config = roots
    ledger_path = old / 'ledger/ledger.sqlite3'
    ledger = Ledger(ledger_path)
    state = old / 'reviews/live-supervision'
    Store(state, ledger_path=ledger_path).close()
    ledger.conn.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)', ('live', 's', 'wake', str(state), 't', 1))
    ledger.close()
    apply_fixture(home, old, new, config)
    relocated = new / state.relative_to(old) / 'state.sqlite3'
    assert sqlite_value(relocated, "SELECT value FROM meta WHERE key='ledger_path'") == [(str(new / ledger_path.relative_to(old)),)]
