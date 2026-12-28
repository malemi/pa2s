"""Exercise the installer migration transaction in isolated home directories."""
from pathlib import Path
import hashlib
import json
import os
import stat
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def home(tmp_path):
    home = tmp_path / 'home'
    home.mkdir()
    commands = tmp_path / 'bin'
    commands.mkdir()
    crontab = commands / 'crontab'
    crontab.write_text('#!/bin/sh\nif [ "$1" = -l ]; then echo "no crontab for fixture" >&2; exit 1; fi\nexit 14\n')
    crontab.chmod(0o700)
    env = dict(os.environ, HOME=str(home), PATH=f'{commands}:{os.environ["PATH"]}',
               XDG_STATE_HOME=str(home / 'state'), XDG_DATA_HOME=str(home / 'share'),
               PYTHONDONTWRITEBYTECODE='1')
    for key in ('PA2S_HOME', 'PA2S_MEMORY_HOME', 'PA2S_BOARD_HOME', 'PA2S_DASHBOARD_HOME',
                'MRCALL_KIT_HOME', 'MRCALL_KIT_MEMORY_HOME', 'MRCALL_KIT_BOARD_HOME', 'MRCALL_KIT_DASHBOARD_HOME',
                'MRCALL_SUPERVISION_RUNTIME', 'MRCALL_VERIFICATION_WARNINGS_STATE', 'MRCALL_SCOPE_GUARD_CORE',
                'CODEX_HOME', 'CLAUDE_CONFIG_DIR'):
        env.pop(key, None)
    legacy = home / '.config/mrcall-ai-kit'
    legacy.mkdir(parents=True)
    (legacy / 'installed.tsv').write_text('')
    (legacy / 'budget').write_text('low\n')
    state = home / 'state/mrcall-ai-kit'
    state.mkdir(parents=True)
    (state / 'evidence').write_text('retained state')
    data = home / 'share/mrcall-ai-kit'
    data.mkdir(parents=True)
    (data / 'evidence-a').write_text('retained data')
    new_data = home / 'share/pa2s'
    new_data.mkdir()
    (new_data / 'releases').write_text('preexisting release evidence')
    return home, env


def tree(root):
    result = {}
    for path in root.rglob('*'):
        mode = path.lstat().st_mode
        payload = os.readlink(path) if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest() if stat.S_ISREG(mode) else None
        result[str(path.relative_to(root))] = (mode, payload)
    return result


def installer(env, *args):
    return subprocess.run(['bash', str(ROOT / 'install.sh'), '--environment', 'claude', '--features', 'shortcuts',
                           '--mode', 'copy', '--on-exist', 'backup', '--yes', *args], env=env, text=True, capture_output=True, timeout=60)


def seed_budget_owner(root, mode):
    old = root / '.config/mrcall-ai-kit'
    owner = old / 'ai-budget.py'
    if mode == 'copy':
        owner.write_text('print("legacy budget command")\n')
        source = ROOT / 'shared/scripts/ai-budget.py'
        digest = hashlib.sha256(json.dumps(
            [['.', stat.S_IFREG, stat.S_IMODE(owner.stat().st_mode), hashlib.sha256(owner.read_bytes()).hexdigest()]],
            separators=(',', ':')).encode()).hexdigest()
    else:
        source = root.parent / 'old-checkout/ai-budget.py'
        source.parent.mkdir()
        source.write_text('print("legacy budget command")\n')
        owner.symlink_to(source)
        digest = ''
    backup = old / 'ai-budget.py.bak'
    backup.write_text('Original operator command.\n')
    (old / 'installed.tsv').write_text(
        f'2026-12-26T23:00:00Z\t{mode}\t{owner}\t{source}\t{backup}\t{digest}\n')
    return old


@pytest.mark.parametrize('old_mode', ['copy', 'symlink'])
def test_new_dependency_collision_refuses_before_mutation(home, old_mode):
    root, env = home
    old = seed_budget_owner(root, old_mode)
    (old / 'budget_cron.py').write_text('Foreign module.\n')
    before = tree(root)
    result = installer(dict(env, PA2S_BOOTSTRAP_TEMP_SOURCE='1'))
    assert result.returncode != 0, result.stdout + result.stderr
    assert f'new dependency has conflicting installed ownership: {old / "budget_cron.py"}' in result.stderr
    assert tree(root) == before


@pytest.mark.parametrize('old_mode', ['copy', 'symlink'])
def test_new_dependencies_roll_back_and_retry_after_manifest_interruption(home, old_mode):
    root, env = home
    old = seed_budget_owner(root, old_mode)
    env = dict(env, PA2S_BOOTSTRAP_TEMP_SOURCE='1')
    new = root / '.config/pa2s'
    original_owner = (old / 'ai-budget.py').read_bytes()
    original_manifest = (old / 'installed.tsv').read_bytes()
    if old_mode == 'symlink':
        original_target = (old / 'ai-budget.py').readlink()
        source_before = tree(original_target.parent)
    interrupted = installer(dict(env, PA2S_MIGRATION_TEST_CRASH_AFTER='file'))
    assert interrupted.returncode == 88, interrupted.stdout + interrupted.stderr
    assert not old.exists() and not new.exists()
    fenced = root / '.config/.pa2s-migration/fenced-config'
    assert (fenced / 'budget_cron.py').is_file()
    assert (fenced / 'shipped-models.json').is_file()
    assert str(new / 'budget_cron.py') in (fenced / 'installed.tsv').read_text()
    assert not (fenced / 'ai-budget.py').is_symlink()
    interrupted_retry = installer(dict(env, PA2S_MIGRATION_TEST_CRASH_AFTER=str(old)))
    assert interrupted_retry.returncode == 88, interrupted_retry.stdout + interrupted_retry.stderr
    assert (fenced / 'ai-budget.py').read_bytes() == original_owner
    assert (fenced / 'ai-budget.py').is_symlink() == (old_mode == 'symlink')
    if old_mode == 'symlink':
        assert (fenced / 'ai-budget.py').readlink() == original_target
    assert (fenced / 'installed.tsv').read_bytes() == original_manifest
    assert not (fenced / 'budget_cron.py').exists() and not (fenced / 'shipped-models.json').exists()
    retry = installer(env)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert not old.exists() and not fenced.exists()
    rows = [line.split('\t') for line in (new / 'installed.tsv').read_text().splitlines()]
    owner = [row for row in rows if row[2] == str(new / 'ai-budget.py')][-1]
    assert owner[1] == 'copy' and owner[4] == str(new / 'ai-budget.py.bak') and owner[5]
    assert (new / 'ai-budget.py.bak').read_text() == 'Original operator command.\n'
    assert not (new / 'ai-budget.py').is_symlink()
    if old_mode == 'symlink':
        assert tree(original_target.parent) == source_before
    for name in ('budget_cron.py', 'cron_lock.py', 'resolve-models.py', 'requirements.json', 'agents.json', 'shipped-models.json'):
        path = new / name
        records = [row for row in rows if row[2] == str(path)]
        assert len(records) == 1 and records[0][1] == 'copy' and records[0][4] == '' and records[0][5]
        assert path.is_file() and not path.is_symlink()
    result = subprocess.run([sys.executable, str(new / 'ai-budget.py')], env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Daily refresh: off' in result.stdout


def test_dry_run_and_disjoint_data_merge(home):
    root, env = home
    before = tree(root)
    dry = installer(env, '--dry-run')
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert 'PA²S installed-path migration:' in dry.stdout
    assert tree(root) == before
    result = installer(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PA²S installed-path migration committed' in result.stdout
    assert (root / '.config/pa2s/budget').read_text() == 'low\n'
    assert (root / 'state/pa2s/evidence').read_text() == 'retained state'
    assert (root / 'share/pa2s/evidence-a').read_text() == 'retained data'
    assert (root / 'share/pa2s/releases').read_text() == 'preexisting release evidence'
    for path in (root / '.config/mrcall-ai-kit', root / 'state/mrcall-ai-kit', root / 'share/mrcall-ai-kit'):
        assert not os.path.lexists(path)
    repeat = installer(env)
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert 'PA²S installed-path migration:' not in repeat.stdout


@pytest.mark.parametrize('collision', ['config', 'state', 'data', 'symlink'])
def test_preflight_refuses_collisions_without_mutation(home, collision):
    root, env = home
    if collision == 'config':
        (root / '.config/pa2s').mkdir()
    elif collision == 'state':
        (root / 'state/pa2s').mkdir()
    elif collision == 'data':
        (root / 'share/pa2s/evidence-a').write_text('foreign conflicting evidence')
    else:
        external = root / 'external'
        external.mkdir()
        (root / 'state/mrcall-ai-kit/evidence').unlink()
        (root / 'state/mrcall-ai-kit').rmdir()
        (root / 'state/mrcall-ai-kit').symlink_to(external, target_is_directory=True)
    before = tree(root)
    result = installer(env)
    assert result.returncode != 0, result.stdout + result.stderr
    assert 'migration refused' in result.stderr
    assert tree(root) == before


@pytest.mark.parametrize('name', ['PA2S_BOARD_HOME', 'MRCALL_KIT_BOARD_HOME'])
def test_migration_refuses_override_into_relocated_root(home, name):
    root, env = home
    env[name] = str(root / 'state/mrcall-ai-kit/custom-board')
    before = tree(root)
    result = installer(env)
    assert result.returncode != 0, result.stdout + result.stderr
    assert f'{name} points inside a root being moved' in result.stderr
    assert tree(root) == before


def test_interruption_after_entrypoint_fence_retries_without_legacy_link(home):
    root, env = home
    old = root / '.config/mrcall-ai-kit'
    (old / 'recall').write_text('from pathlib import Path\nPath(__file__).parent.mkdir(parents=True, exist_ok=True)\n')
    interrupted = installer(dict(env, PA2S_MIGRATION_TEST_CRASH_AFTER=str(old)))
    assert interrupted.returncode == 88, interrupted.stdout + interrupted.stderr
    assert not os.path.lexists(old)
    fenced = root / '.config/.pa2s-migration/fenced-config'
    assert (fenced / 'recall').is_file()
    attempted = subprocess.run([sys.executable, str(old / 'recall')], env=env, capture_output=True)
    assert attempted.returncode != 0
    assert not os.path.lexists(old)
    dry = installer(env, '--dry-run')
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert fenced.is_dir() and not os.path.lexists(old)
    retry = installer(env)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert (root / '.config/pa2s/recall').is_file()
    assert not os.path.lexists(old)
    assert not (root / '.config/.pa2s-migration').exists()


def test_forward_retry_preserves_board_write_after_entrypoint_publication(home):
    root, env = home
    old = root / '.config/mrcall-ai-kit'
    new = root / '.config/pa2s'
    project = root / 'project'
    project.mkdir()
    subprocess.run(['git', 'init', '-q', str(project)], env=env, check=True)
    board_source = ROOT / 'shared/scripts/board.py'
    (old / 'board').symlink_to(board_source)
    board_package = ROOT / 'shared/board'
    (old / 'board_app').symlink_to(board_package, target_is_directory=True)
    (old / 'installed.tsv').write_text(
        f'2026-12-26T23:00:00Z\tsymlink\t{old / "board"}\t{board_source}\t\t\n'
        f'2026-12-26T23:00:00Z\tsymlink\t{old / "board_app"}\t{board_package}\t\t\n')
    actor = ['--project', str(project), '--runtime', 'codex', '--session-id', 'forward-retry-fixture']
    seeded = subprocess.run([sys.executable, str(old / 'board'), '--board-home', str(root / 'state/mrcall-ai-kit/board'),
                             *actor, 'post', 'Before migration'], env=env, text=True, capture_output=True)
    assert seeded.returncode == 0, seeded.stdout + seeded.stderr
    interrupted = installer(dict(env, PA2S_MIGRATION_TEST_CRASH_AFTER='publish-config'))
    assert interrupted.returncode == 88, interrupted.stdout + interrupted.stderr
    assert not os.path.lexists(old)
    assert (new / 'board').is_file()
    journal = root / '.config/.pa2s-migration/journal.json'
    assert '"state": "forward"' in journal.read_text()
    posted = subprocess.run([sys.executable, str(new / 'board'), *actor, 'post', 'After publication'],
                            env=env, text=True, capture_output=True)
    assert posted.returncode == 0, posted.stdout + posted.stderr
    retry = installer(env)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    feed = subprocess.run([sys.executable, str(new / 'board'), '--project', str(project), 'feed'], env=env, text=True, capture_output=True)
    assert feed.returncode == 0, feed.stdout + feed.stderr
    assert 'Before migration' in feed.stdout and 'After publication' in feed.stdout
    assert not os.path.lexists(old)
    assert not (root / 'state/mrcall-ai-kit').exists()
    assert not journal.exists()


def test_foreign_prefix_siblings_are_preserved(home):
    root, env = home
    old = root / '.config/mrcall-ai-kit'
    sibling = root / '.config/mrcall-ai-kit-evidence'
    sibling.mkdir()
    (sibling / 'record').write_text('external evidence')
    settings = root / '.claude/settings.json'
    settings.parent.mkdir()
    settings.write_text('{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"python3 ' + str(sibling / 'record') + '"}]}]}}\n')
    original_settings = settings.read_bytes()
    asset = root / '.claude/commands/ai-resume.md'
    asset.parent.mkdir()
    asset.write_text('Locally edited path: ' + str(sibling / 'record') + '\n')
    (old / 'installed.tsv').write_text(f'2026-12-26T23:00:00Z\tcopy\t{asset}\t{ROOT / "claude/commands/ai-resume.md"}\t\t{"0" * 64}\n')
    result = installer(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert settings.read_bytes() == original_settings
    assert asset.read_text() == 'Locally edited path: ' + str(sibling / 'record') + '\n'
    assert (sibling / 'record').read_text() == 'external evidence'


def test_modified_asset_with_actual_legacy_root_still_refuses(home):
    root, env = home
    old = root / '.config/mrcall-ai-kit'
    asset = root / '.claude/commands/ai-resume.md'
    asset.parent.mkdir(parents=True)
    asset.write_text('Locally edited path: ${MRCALL_KIT_HOME:-$HOME/.config/mrcall-ai-kit}/recall\n')
    (old / 'installed.tsv').write_text(f'2026-12-26T23:00:00Z\tcopy\t{asset}\t{ROOT / "claude/commands/ai-resume.md"}\t\t{"0" * 64}\n')
    before = tree(root)
    result = installer(env)
    assert result.returncode != 0, result.stdout + result.stderr
    assert 'locally modified or foreign installed asset still references a moved path' in result.stderr
    assert tree(root) == before


def test_known_settings_alias_chain_retains_topology_and_rebinds_target(home):
    root, env = home
    old = root / '.config/mrcall-ai-kit'
    new = root / '.config/pa2s'
    source = ROOT / 'shared/scripts/session_recall.py'
    (old / 'recall').symlink_to(source)
    (old / 'installed.tsv').write_text(f'2026-12-26T23:00:00Z\tsymlink\t{old / "recall"}\t{source}\t\t\n')
    actual = old / 'shared-settings.json'
    actual.write_text('{"foreign":"keep","hooks":{"Stop":[{"hooks":[{"type":"command","command":"python3 \\"' + str(old / 'recall') + '\\" hook Stop --client claude; exit 0","timeout":15}]}]}}\n')
    alias = root / 'settings-alias'
    alias.symlink_to(actual)
    settings = root / '.claude/settings.json'
    settings.parent.mkdir()
    settings.symlink_to('../settings-alias')
    result = installer(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert settings.is_symlink() and os.readlink(settings) == '../settings-alias'
    assert alias.is_symlink() and os.readlink(alias) == str(new / 'shared-settings.json')
    assert '"foreign": "keep"' in settings.read_text()
    assert str(new / 'recall') in settings.read_text()
    assert not os.path.lexists(old)


def test_late_state_destination_never_merges(home, monkeypatch):
    import contextlib
    import importlib.util
    root, env = home
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    spec = importlib.util.spec_from_file_location('late_state_migration', ROOT / 'shared/scripts/path-migrate.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    new_state = root / 'state/pa2s'

    class LateDestination:
        @staticmethod
        def mutation_lock():
            return contextlib.nullcontext()

        @staticmethod
        def preflight(*args):
            return {}

        @staticmethod
        def suspend(plan, journal):
            return None

        @staticmethod
        def tick_fence(plan):
            return contextlib.nullcontext()

        @staticmethod
        def quiesce(plan, journal):
            assert not (root / '.config/mrcall-ai-kit').exists()
            new_state.mkdir()
            (new_state / 'foreign').write_text('new independent data')

    monkeypatch.setattr(migration, 'state_module', lambda: LateDestination())
    monkeypatch.setattr(sys, 'argv', [str(ROOT / 'shared/scripts/path-migrate.py'), 'apply', '--mode', 'copy'])
    assert migration.main() == 1
    assert (root / '.config/mrcall-ai-kit/installed.tsv').is_file()
    assert (root / 'state/mrcall-ai-kit/evidence').read_text() == 'retained state'
    assert list(new_state.iterdir()) == [new_state / 'foreign']
    assert (new_state / 'foreign').read_text() == 'new independent data'
    assert not (root / '.config/pa2s').exists()
    assert not (root / '.config/.pa2s-migration').exists()


def test_state_only_legacy_conflicts_with_existing_executable_root(home):
    root, env = home
    old = root / '.config/mrcall-ai-kit'
    (old / 'installed.tsv').unlink()
    (old / 'budget').unlink()
    old.rmdir()
    new = root / '.config/pa2s'
    new.mkdir()
    (new / 'recall').write_text('existing executable')
    before = tree(root)
    result = installer(env, '--dry-run')
    assert result.returncode != 0, result.stdout + result.stderr
    assert 'legacy state or data remains beside an existing PA²S configuration' in result.stderr
    assert tree(root) == before


def test_state_only_legacy_upgrades_when_neither_config_exists(home):
    root, env = home
    old = root / '.config/mrcall-ai-kit'
    (old / 'installed.tsv').unlink()
    (old / 'budget').unlink()
    old.rmdir()
    result = installer(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / 'state/pa2s/evidence').read_text() == 'retained state'
    assert (root / 'share/pa2s/evidence-a').read_text() == 'retained data'
    assert (root / '.config/pa2s/installed.tsv').is_file()
    assert not os.path.lexists(old)


def test_owned_stale_goal_control_socket_moves_with_local_goal_state(home):
    import json
    import socket
    root, env = home
    goal = root / 'state/mrcall-ai-kit/goals'
    (goal / 'state').mkdir(parents=True)
    lock = goal / 'state/service.lock'
    lock.touch(mode=0o600)
    (goal / 'config.json').write_text(json.dumps({'mode': 'local', 'version': 1, 'root': str(goal), 'native_paths': []}))
    cwd = Path.cwd()
    try:
        os.chdir(goal)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind('control.sock')
    finally:
        os.chdir(cwd)
    stale = goal / 'control.sock'
    stale.chmod(0o600)
    inode = stale.lstat().st_ino
    result = installer(env)
    assert result.returncode == 0, result.stdout + result.stderr
    moved = root / 'state/pa2s/goals/control.sock'
    assert stat.S_ISSOCK(moved.lstat().st_mode)
    assert moved.lstat().st_ino == inode
    assert not os.path.lexists(stale)


def test_unrecognized_socket_refuses_without_mutation(home):
    import socket
    root, env = home
    old = root / 'state/mrcall-ai-kit'
    cwd = Path.cwd()
    try:
        os.chdir(old)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind('foreign.sock')
    finally:
        os.chdir(cwd)
    before = tree(root)
    result = installer(env, '--dry-run')
    assert result.returncode != 0, result.stdout + result.stderr
    assert 'unsafe object in relocated root' in result.stderr
    assert tree(root) == before


SUPERVISION_GROUP = ('store.py', 'cron_lock.py', 'control.py', 'cron.py', 'cli.py')


def supervision_manifest_rows(kit):
    paths = {str(kit / 'supervision' / name) for name in SUPERVISION_GROUP}
    return {row[2]: row for line in (kit / 'installed.tsv').read_text().splitlines()
            if (row := line.split('\t'))[2] in paths}


def assert_current_retained_supervision(kit, mode, run, *, dashboard=False):
    # Use a logical installed package entry, independent of Python's script-symlink sys.path.
    output = run(sys.executable, '-c', '''
import json, pathlib, runpy, sys
kit = pathlib.Path(sys.argv[1])
if sys.argv[2] == 'dashboard':
    entry = runpy.run_path(str(kit / 'dashboard'))
    entry['_load_dashboard_pkg']()
    import dashboard_app.data as data
    mods = data._load_supervision_package()
    mods['cron_lock'] = sys.modules[mods['cron'].__package__ + '.cron_lock']
else:
    sys.path.insert(0, str(kit))
    from supervision import store, cron_lock, control, cron, cli
    mods = {'store': store, 'cron_lock': cron_lock, 'control': control, 'cron': cron, 'cli': cli}
print(json.dumps({name: {'path': mod.__file__, 'resolved': str(pathlib.Path(mod.__file__).resolve())}
                  for name, mod in mods.items() if name in ('store', 'cron_lock', 'control', 'cron', 'cli')}))
''', kit, 'dashboard' if dashboard else 'package')
    loaded = json.loads(output)
    rows = supervision_manifest_rows(kit)
    assert set(rows) == {str(kit / 'supervision' / name) for name in SUPERVISION_GROUP}
    all_rows = (kit / 'installed.tsv').read_text().splitlines()
    group_positions = {name: max(i for i, line in enumerate(all_rows)
                                  if line.split('\t')[2] == str(kit / 'supervision' / name))
                       for name in SUPERVISION_GROUP}
    assert list(group_positions.values()) == sorted(group_positions.values())
    for filename in SUPERVISION_GROUP:
        path = kit / 'supervision' / filename
        name = path.stem
        source = ROOT / 'shared/supervision' / path.name
        assert rows[str(path)][1] == mode
        assert path.read_bytes() == source.read_bytes()
        assert Path(loaded[name]['path']) == path
        assert Path(loaded[name]['resolved']) == (source if mode == 'symlink' else path)
    assert not (kit / 'supervision/codex_transport.py').is_symlink()


@pytest.mark.parametrize('mode', ['copy', 'symlink'])
def test_current_root_rename_preserves_retained_registrations(tmp_path, mode):
    import shlex
    import tarfile

    previous = tmp_path / 'previous'
    previous.mkdir()
    archive = tmp_path / 'previous.tar'
    subprocess.run(['git', 'archive', '-o', str(archive), 'v9.27.1'], cwd=ROOT, check=True)
    with tarfile.open(archive) as source:
        source.extractall(previous)
    root = tmp_path / 'home'
    root.mkdir()
    kit = root / '.config/pa2s'
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('PA2S_', 'MRCALL_', 'XDG_', 'CLAUDE', 'CODEX', 'OPENCODE', 'ANTIGRAVITY'))}
    commands = tmp_path / 'bin'
    commands.mkdir()
    cron_file = tmp_path / 'current.crontab'
    crontab = commands / 'crontab'
    crontab.write_text('#!/bin/sh\ncase "$1" in\n-l) if [ -f "$CRON_FIXTURE" ]; then cat "$CRON_FIXTURE"; else echo "no crontab for fixture" >&2; exit 1; fi ;;\n-) cat > "$CRON_FIXTURE" ;;\n*) exit 7 ;;\nesac\n')
    crontab.chmod(0o700)
    env.update(HOME=str(root), XDG_STATE_HOME=str(root / 'state'), PYTHONDONTWRITEBYTECODE='1',
               PATH=f'{commands}:{os.environ["PATH"]}', CRON_FIXTURE=str(cron_file))

    def run(*command):
        proc = subprocess.run(list(map(str, command)), env=env, text=True, capture_output=True, timeout=120)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout

    flags = ['--environment', 'opencode,agy,codex', '--mode', mode, '--on-exist', 'backup', '--yes']
    run('bash', previous / 'install.sh', *flags, '--features', 'doc-harness,memory,scope-guard,verification-warnings,board,supervision')
    flags = ['--environment', 'codex', '--mode', mode, '--on-exist', 'backup', '--yes']
    run(sys.executable, kit / 'recall', 'on', 'opencode', 'agy')
    run(sys.executable, kit / 'scope-guard/scope_guard_register.py', 'opencode', 'on')
    run(sys.executable, kit / 'verification-warnings/register.py', 'opencode', 'on')
    plugins = root / '.config/opencode/plugins'
    hooks_path = root / '.gemini/config/hooks.json'
    old = json.loads(hooks_path.read_text())
    foreign = {'type': 'command', 'name': 'foreign', 'command': 'printf foreign'}
    old['mrcall-memory']['Stop'].append(foreign)
    old['mrcall-memory']['enabled'] = False
    hooks_path.write_text(json.dumps(old))
    activation = (kit / 'memory.on').read_bytes()
    project = root / 'project'
    project.mkdir()
    run('git', 'init', '-q', project)
    run(sys.executable, kit / 'board', '--project', project, '--runtime', 'codex', '--session-id', 'retained-fixture', 'post', 'Keep the earlier board entry')
    board = root / 'state/pa2s/board/board.sqlite3'
    assert board.is_file()
    assert (root / '.gemini/config/AGENTS.md').read_text().startswith('<!-- mrcall-ai-kit:agy-agents:start -->')
    assert (kit / 'supervision/control.py').is_file()
    supervision_state = root / 'state/retained-supervision'
    run(sys.executable, kit / 'supervision/cli.py', '--state-dir', supervision_state, 'status')
    key = hashlib.sha256(str(supervision_state).encode()).hexdigest()[:16]
    old_prefix = f'# mrcall-ai-kit:supervision:{key}:'
    foreign_cron = '5 * * * * /foreign/job\n'
    installed_cli = kit / 'supervision/cli.py'
    previous_cli = installed_cli.resolve() if mode == 'symlink' else installed_cli
    command = '* * * * * ' + shlex.join(['/usr/bin/env', '-i', f'HOME={root}', 'CODEX_HOME=' + str(root / '.codex'), 'PATH=/usr/bin', 'MRCALL_KIT_BOARD_HOME=' + str(root / 'state/pa2s/board'), sys.executable, str(previous_cli), '--state-dir', str(supervision_state), 'tick']) + ' >/dev/null 2>&1\n'
    cron_file.write_text(foreign_cron + old_prefix + 'start\n' + command + old_prefix + 'end\n')
    modified = root / '.config/opencode/commands/ai-resume.md'
    modified_content = modified.read_text() + '\nLocal operator instruction.\n'
    if modified.is_symlink():
        modified.unlink()
    modified.write_text(modified_content)
    for feature in ('memory', 'scope-guard', 'verification-warnings'):
        assert (plugins / f'mrcall-{feature}.ts').is_symlink()
    collision = plugins / 'pa2s-memory.ts'
    collision.write_text('Foreign plugin.')
    before = tree(root)
    refused = subprocess.run(['bash', str(ROOT / 'install.sh'), *flags, '--features', 'doc-harness,memory'],
                             env=env, text=True, capture_output=True, timeout=120)
    assert refused.returncode != 0 and 'current path occupied by a foreign plugin' in refused.stderr
    assert tree(root) == before
    collision.unlink()
    run('bash', ROOT / 'install.sh', *flags, '--features', 'doc-harness,memory')
    assert_current_retained_supervision(kit, mode, run)
    assert json.loads(run(sys.executable, kit / 'supervision/cli.py', '--state-dir', supervision_state, 'status'))['ok']
    current = json.loads(hooks_path.read_text())
    assert cron_file.read_text() == (foreign_cron + old_prefix + 'start\n' + command + old_prefix + 'end\n').replace(old_prefix, old_prefix.replace('mrcall-ai-kit', 'pa2s')).replace('MRCALL_KIT_BOARD_HOME=', 'PA2S_BOARD_HOME=').replace(str(previous_cli), str(installed_cli))
    assert modified.read_text() == modified_content
    assert (root / '.gemini/config/AGENTS.md').read_text().startswith('<!-- pa2s:agy-agents:start -->')
    assert 'Keep the earlier board entry' in run(sys.executable, kit / 'board', '--project', project, 'feed')
    output = run(sys.executable, '-c', '''
import sys
sys.path.insert(0, sys.argv[1])
from board_app.envelope import render_peer_envelope
from supervision.authority import CURRENT_MARKERS, LEGACY_MARKERS
from memory.origin import classify
message = render_peer_envelope({'id': 'bd-test', 'sequence': 1, 'kind': 'question', 'runtime': 'codex', 'session_id': 's', 'body': 'Question'}, 'event', '/project')
assert message.startswith('PA2S_BOARD_MESSAGE ')
assert 'PA2S_SUPERVISION_NOTICE ' in CURRENT_MARKERS and 'AI_KIT_SUPERVISION_NOTICE ' in LEGACY_MARKERS
assert classify(message, None, None, None, False, True)[0] == 'kit'
assert classify(message.replace('PA2S_BOARD_MESSAGE ', 'AI_KIT_BOARD_MESSAGE ', 1), None, None, None, False, True)[0] == 'kit'
print(message.splitlines()[0])
''', kit)
    assert output.startswith('PA2S_BOARD_MESSAGE ')
    assert current['mrcall-memory'] == {'Stop': [foreign], 'enabled': False}
    assert current['pa2s-memory']['enabled'] is False
    assert current['pa2s-memory']['Stop'][0]['name'] == 'pa2s-memory'
    assert (kit / 'memory.on').read_bytes() == activation
    for feature in ('memory', 'scope-guard', 'verification-warnings'):
        assert (plugins / f'pa2s-{feature}.ts').is_symlink()
        assert not os.path.lexists(plugins / f'mrcall-{feature}.ts')
    run(sys.executable, kit / 'recall', 'on', 'agy')
    assert json.loads(hooks_path.read_text())['pa2s-memory'].get('enabled') is not False
    run('bash', ROOT / 'uninstall.sh', '--yes')
    assert json.loads(hooks_path.read_text()) == {'mrcall-memory': {'Stop': [foreign], 'enabled': False}}
    assert board.is_file()
    assert cron_file.read_text() == foreign_cron
    assert modified.read_text() == modified_content
    assert not (kit / 'board').exists() and not (kit / 'supervision/control.py').exists()
    assert not any((plugins / f'pa2s-{feature}.ts').is_symlink()
                   for feature in ('memory', 'scope-guard', 'verification-warnings'))



def tagged_predecessor(tmp_path_factory, tag):
    import tarfile

    previous = tmp_path_factory.mktemp(f'published-{tag}')
    archive = previous / 'predecessor.tar'
    subprocess.run(['git', 'archive', '-o', str(archive), tag], cwd=ROOT, check=True)
    with tarfile.open(archive) as source:
        source.extractall(previous)
    archive.unlink()
    return previous


@pytest.fixture(scope='module')
def published_predecessor(tmp_path_factory):
    return tagged_predecessor(tmp_path_factory, 'v9.28.0')


@pytest.fixture(scope='module', params=['v9.24.0', 'v9.25.1'])
def older_supervision_predecessor(tmp_path_factory, request):
    return request.param, tagged_predecessor(tmp_path_factory, request.param)


@pytest.fixture
def retained_home(tmp_path):
    root = tmp_path / 'home'
    root.mkdir()
    kit = root / '.config/pa2s'
    commands = tmp_path / 'bin'
    commands.mkdir()
    cron_file = tmp_path / 'current.crontab'
    crontab = commands / 'crontab'
    crontab.write_text('#!/bin/sh\ncase "$1" in\n-l) if [ -f "$CRON_FIXTURE" ]; then cat "$CRON_FIXTURE"; else echo "no crontab for fixture" >&2; exit 1; fi ;;\n-) cat > "$CRON_FIXTURE" ;;\n*) exit 7 ;;\nesac\n')
    crontab.chmod(0o700)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('PA2S_', 'MRCALL_', 'XDG_', 'CLAUDE', 'CODEX', 'OPENCODE', 'ANTIGRAVITY', 'GIT_'))}
    env.update(HOME=str(root), XDG_STATE_HOME=str(root / 'state'), PYTHONDONTWRITEBYTECODE='1',
               PATH=f'{commands}:{os.environ["PATH"]}', CRON_FIXTURE=str(cron_file))

    def run(*command):
        proc = subprocess.run(list(map(str, command)), env=env, text=True, capture_output=True, timeout=120)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc

    return root, kit, cron_file, run


def seed_retained_cron(root, kit, cron_file, state, *, cli_path=None):
    import shlex

    state_key = hashlib.sha256(str(state).encode()).hexdigest()[:16]
    kit_key = hashlib.sha256(os.fsencode(kit)).hexdigest()[:16]
    budget_prefix = f'# pa2s:ai-budget:{kit_key}:'
    supervision_prefix = f'# mrcall-ai-kit:supervision:{state_key}:'
    budget = '23 * * * * ' + shlex.join(['/usr/bin/env', '-i', f'HOME={root}', 'PATH=/usr/bin',
        f'MRCALL_KIT_HOME={kit}', '/usr/bin/python3', str(kit / 'ai-budget.py'), 'refresh', '--if-stale']) + ' >/dev/null 2>&1\n'
    cli_path = cli_path or kit / 'supervision/cli.py'
    supervision = '* * * * * ' + shlex.join(['/usr/bin/env', '-i', f'HOME={root}',
        f'CODEX_HOME={root / ".codex"}', 'PATH=/usr/bin', f'MRCALL_KIT_BOARD_HOME={root / "board"}',
        '/usr/bin/python3', str(cli_path), '--state-dir', str(state), 'tick']) + ' >/dev/null 2>&1\n'
    foreign = '9 * * * * MRCALL_KIT_HOME=foreign printf MRCALL_KIT_BOARD_HOME=unrelated\n'
    before = foreign + budget_prefix + 'start\n' + budget + budget_prefix + 'end\n' + supervision_prefix + 'start\n' + supervision + supervision_prefix + 'end\n'
    budget_migrated = before.replace(budget, budget.replace('MRCALL_KIT_HOME=', 'PA2S_HOME='))
    all_migrated = budget_migrated.replace(supervision, supervision.replace('MRCALL_KIT_BOARD_HOME=', 'PA2S_BOARD_HOME='))
    all_migrated = all_migrated.replace(supervision_prefix, supervision_prefix.replace('mrcall-ai-kit', 'pa2s'))
    all_migrated = all_migrated.replace(str(cli_path), str(kit / 'supervision/cli.py'))
    cron_file.write_text(before)
    return before, budget_migrated, all_migrated


@pytest.mark.parametrize('mode', ['copy', 'symlink'])
def test_published_predecessor_retained_supervision_package(published_predecessor, retained_home, mode):
    root, kit, cron_file, run = retained_home
    flags = ['--environment', 'codex', '--mode', mode, '--on-exist', 'backup', '--yes']
    run('bash', published_predecessor / 'install.sh', *flags, '--features', 'doc-harness,supervision,board,dashboard')
    state = root / 'state/retained-supervision'
    run(sys.executable, kit / 'supervision/cli.py', '--state-dir', state, 'status')
    project = root / 'project'
    project.mkdir()
    run('git', 'init', '-q', project)
    run(sys.executable, kit / 'board', '--project', project, '--runtime', 'codex', '--session-id', 'retained-fixture', 'post', 'Keep the earlier board entry')
    foreign = kit / 'supervision/foreign.conf'
    foreign.write_text('operator-owned configuration')
    _, _, migrated = seed_retained_cron(root, kit, cron_file, state)
    run('bash', ROOT / 'install.sh', *flags, '--features', 'doc-harness')
    assert_current_retained_supervision(kit, mode, lambda *args: run(*args).stdout, dashboard=True)
    assert json.loads(run(sys.executable, kit / 'supervision/cli.py', '--state-dir', state, 'status').stdout)['ok']
    assert cron_file.read_text() == migrated
    assert 'Keep the earlier board entry' in run(sys.executable, kit / 'board', '--project', project, 'feed').stdout
    assert foreign.read_text() == 'operator-owned configuration'
    run('bash', ROOT / 'uninstall.sh', '--yes')
    assert foreign.read_text() == 'operator-owned configuration'
    assert (root / 'state/pa2s/board/board.sqlite3').is_file()
    assert (state / 'state.sqlite3').is_file()
    assert cron_file.read_text() == '9 * * * * MRCALL_KIT_HOME=foreign printf MRCALL_KIT_BOARD_HOME=unrelated\n'


@pytest.mark.parametrize('mode', ['copy', 'symlink'])
def test_older_retained_supervision_cron_dependency(older_supervision_predecessor, retained_home, mode):
    tag, previous = older_supervision_predecessor
    root, kit, cron_file, run = retained_home
    flags = ['--environment', 'codex', '--mode', mode, '--on-exist', 'backup', '--yes']
    run('bash', previous / 'install.sh', *flags, '--features', 'doc-harness,supervision,dashboard')
    state = root / 'state/retained-supervision'
    cli = kit / 'supervision/cli.py'
    run(sys.executable, cli, '--state-dir', state, 'status')
    before = tree(kit / 'supervision')
    before_rows = supervision_manifest_rows(kit)
    _, budget_migrated, migrated = seed_retained_cron(root, kit, cron_file, state, cli_path=cli.resolve())
    outcome = run('bash', ROOT / 'install.sh', *flags, '--features', 'doc-harness')
    if tag == 'v9.24.0':
        # The predecessor does not own cron_lock.py, so no partial refresh is safe.
        assert f'required companion {kit / "supervision/cron_lock.py"}' in outcome.stderr
        assert tree(kit / 'supervision') == before
        assert supervision_manifest_rows(kit) == before_rows
        assert cron_file.read_text() == budget_migrated
        assert not (kit / 'supervision/cron_lock.py').exists()
        output = run(sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); from supervision import store, control, cron, cli; print("held package imports")', kit).stdout
        assert output.strip() == 'held package imports'
    else:
        assert_current_retained_supervision(kit, mode, lambda *args: run(*args).stdout, dashboard=True)
        assert cron_file.read_text() == migrated
    assert json.loads(run(sys.executable, cli, '--state-dir', state, 'status').stdout)['ok']
    run('bash', ROOT / 'uninstall.sh', '--yes')
    assert (state / 'state.sqlite3').is_file()
    assert cron_file.read_text() == '9 * * * * MRCALL_KIT_HOME=foreign printf MRCALL_KIT_BOARD_HOME=unrelated\n'


def test_interrupted_retained_resolver_refresh_converges(published_predecessor, retained_home):
    root, kit, _, run = retained_home
    flags = ['--environment', 'codex', '--mode', 'symlink', '--on-exist', 'backup', '--yes']
    run('bash', published_predecessor / 'install.sh', *flags, '--features', 'supervision,dashboard')
    state = root / 'state/retained-supervision'
    run(sys.executable, kit / 'supervision/cli.py', '--state-dir', state, 'status')
    # Model interruption after the new store, lock, and control were installed,
    # using the same recorded links a real installer would publish.
    manifest = kit / 'installed.tsv'
    old_rows = supervision_manifest_rows(kit)
    with manifest.open('a') as output:
        for name in ('store.py', 'cron_lock.py', 'control.py'):
            path = kit / 'supervision' / name
            source = ROOT / 'shared/supervision' / name
            path.unlink()
            path.symlink_to(source)
            row = list(old_rows[str(path)])
            row[3] = str(source)
            output.write('\t'.join(row) + '\n')
    assert (kit / 'supervision/cli.py').resolve() == published_predecessor / 'shared/supervision/cli.py'
    run('bash', ROOT / 'install.sh', *flags, '--features', 'doc-harness')
    assert_current_retained_supervision(kit, 'symlink', lambda *args: run(*args).stdout, dashboard=True)
    assert json.loads(run(sys.executable, kit / 'supervision/cli.py', '--state-dir', state, 'status').stdout)['ok']
    run('bash', ROOT / 'uninstall.sh', '--yes')
    assert (state / 'state.sqlite3').is_file()


def test_current_retained_modified_store_needs_no_name_refresh(retained_home):
    _, kit, _, run = retained_home
    flags = ['--environment', 'codex', '--mode', 'copy', '--on-exist', 'backup', '--yes']
    run('bash', ROOT / 'install.sh', *flags, '--features', 'supervision')
    store = kit / 'supervision/store.py'
    store.write_bytes(store.read_bytes() + b'\n# local operator change\n')
    before = tree(kit / 'supervision')
    rows = supervision_manifest_rows(kit)
    outcome = run('bash', ROOT / 'install.sh', *flags, '--features', 'doc-harness')
    assert 'required companion' not in outcome.stderr
    assert tree(kit / 'supervision') == before
    assert supervision_manifest_rows(kit) == rows


@pytest.mark.parametrize('mode,companion', [('copy', 'modified'), ('symlink', 'modified'),
                                             ('copy', 'missing'), ('symlink', 'missing'), ('copy', 'modified-control')])
def test_unverified_retained_supervision_companion_preserves_group(published_predecessor, retained_home, mode, companion):
    root, kit, cron_file, run = retained_home
    flags = ['--environment', 'codex', '--mode', mode, '--yes']
    run('bash', published_predecessor / 'install.sh', *flags, '--on-exist', 'backup', '--features', 'doc-harness,supervision')
    state = root / 'state/retained-supervision'
    run(sys.executable, kit / 'supervision/cli.py', '--state-dir', state, 'status')
    before_cron, budget_migrated, migrated = seed_retained_cron(root, kit, cron_file, state)
    filename = {'modified': 'store.py', 'missing': 'cli.py', 'modified-control': 'control.py'}[companion]
    affected = kit / 'supervision' / filename
    if companion.startswith('modified'):
        original = affected.read_bytes()
        if affected.is_symlink():
            affected.unlink()
        affected.write_bytes(original + b'\n# local operator change\n')
    else:
        affected.unlink()
    before = tree(kit / 'supervision')
    before_rows = supervision_manifest_rows(kit)
    if mode == 'copy' and companion == 'modified':
        run('bash', ROOT / 'install.sh', *flags, '--on-exist', 'skip', '--features', 'shortcuts')
        assert tree(kit / 'supervision') == before
        assert cron_file.read_text() == before_cron
    outcome = run('bash', ROOT / 'install.sh', *flags, '--on-exist', 'backup', '--features', 'doc-harness')
    assert f'required companion {affected}' in outcome.stderr
    assert 'reinstall supervision' in outcome.stderr
    assert tree(kit / 'supervision') == before
    assert supervision_manifest_rows(kit) == before_rows
    assert cron_file.read_text() == budget_migrated
    assert (state / 'state.sqlite3').is_file()
    assert (kit / 'doc-check.py').read_bytes() == (ROOT / 'shared/scripts/doc-check.py').read_bytes()
    # Explicit selection keeps the existing normal replacement and backup policy.
    policy = 'backup' if companion.startswith('modified') else 'overwrite'
    run('bash', ROOT / 'install.sh', *flags, '--on-exist', policy, '--features', 'supervision')
    if companion.startswith('modified'):
        assert affected.with_name(affected.name + '.bak').read_bytes() == original + b'\n# local operator change\n'
    for name in SUPERVISION_GROUP:
        path = kit / 'supervision' / name
        assert path.read_bytes() == (ROOT / 'shared/supervision' / name).read_bytes()
    assert cron_file.read_text() == migrated
    assert json.loads(run(sys.executable, kit / 'supervision/cli.py', '--state-dir', state, 'status').stdout)['ok']


def test_board_only_retained_helpers_are_not_supervision_group(published_predecessor, retained_home):
    root, kit, _, run = retained_home
    flags = ['--environment', 'codex', '--mode', 'symlink', '--on-exist', 'backup', '--yes']
    run('bash', published_predecessor / 'install.sh', *flags, '--features', 'board')
    assert (kit / 'supervision/ledger.py').is_file()
    project = root / 'project'
    project.mkdir()
    run(sys.executable, kit / 'board', '--project', project, '--runtime', 'codex', '--session-id', 'board-only', 'post', 'Keep board-only data')
    outcome = run('bash', ROOT / 'install.sh', *flags, '--features', 'doc-harness')
    assert 'required companion' not in outcome.stderr
    for name in SUPERVISION_GROUP:
        assert not (kit / 'supervision' / name).exists()
    assert 'Keep board-only data' in run(sys.executable, kit / 'board', '--project', project, 'feed').stdout
    run('bash', ROOT / 'uninstall.sh', '--yes')
    assert (root / 'state/pa2s/board/board.sqlite3').is_file()


def test_retained_codex_block_renamed_by_downloaded_archive_after_symlink_source_update(tmp_path):
    import shutil
    import tarfile

    previous_archive = tmp_path / 'previous.tar'
    subprocess.run(['git', 'archive', '-o', str(previous_archive), 'v9.27.1'], cwd=ROOT, check=True)
    source = tmp_path / 'persistent-source'
    source.mkdir()
    with tarfile.open(previous_archive) as previous:
        previous.extractall(source)
    root = tmp_path / 'home'
    root.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('PA2S_', 'MRCALL_', 'XDG_', 'CLAUDE', 'CODEX', 'OPENCODE', 'ANTIGRAVITY', 'GIT_'))}
    env.update(HOME=str(root), XDG_STATE_HOME=str(root / 'state'), PYTHONDONTWRITEBYTECODE='1')

    def install(installer, runtime, features, mode):
        proc = subprocess.run(['bash', str(installer), '--environment', runtime, '--features', features,
                               '--mode', mode, '--on-exist', 'backup', '--yes'], env=env,
                              text=True, capture_output=True, timeout=120)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc

    install(source / 'install.sh', 'codex', 'doc-harness', 'symlink')
    kit = root / '.config/pa2s'
    target = root / '.codex/AGENTS.md'
    previous_block = target.read_bytes().rstrip(b'\n')
    assert previous_block.startswith(b'<!-- mrcall-ai-kit:codex-agents:start -->')
    prefix = b'# Original operator prefix\n\n'
    suffix = b'\n\n# Original operator suffix\n'
    target.write_bytes(prefix + previous_block + suffix)

    current_archive = tmp_path / 'downloaded.tar'
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\x00')
    with tarfile.open(current_archive, 'w') as archive:
        for name in tracked:
            if name:
                archive.add(ROOT / name, arcname=name, recursive=False)
    downloaded = tmp_path / 'downloaded-source'
    downloaded.mkdir()
    with tarfile.open(current_archive) as archive:
        archive.extractall(downloaded)
    shutil.copytree(downloaded, source, dirs_exist_ok=True, symlinks=True)
    assert not (downloaded / '.git').exists() and not (source / '.git').exists()
    assert (kit / 'codex-AGENTS.block.md').is_symlink()
    canonical = (downloaded / 'codex/AGENTS.block.md').read_bytes().rstrip(b'\n')
    assert (kit / 'codex-AGENTS.block.md').read_bytes().rstrip(b'\n') == canonical

    install(downloaded / 'install.sh', 'claude', 'shortcuts', 'copy')
    assert target.read_bytes() == prefix + canonical + suffix

    # An edited old block does not match the published predecessor fingerprint,
    # even with the same verified template/roster installation records.
    edited = previous_block.replace(b'<!-- mrcall-ai-kit:codex-agents:end -->',
                                    b'Operator customization.\n<!-- mrcall-ai-kit:codex-agents:end -->')
    custom = prefix + edited + suffix
    target.write_bytes(custom)
    proc = install(downloaded / 'install.sh', 'claude', 'shortcuts', 'copy')
    assert target.read_bytes() == custom
    assert 'predecessor block differs from the verified installed template' in proc.stderr
