"""Installed maintenance launcher contract."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MaintenanceCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.home = self.base / 'home'
        self.bin = self.home / '.local/bin'
        self.bin.mkdir(parents=True)
        self.kit = self.home / '.config/pa2s'
        self.repo = self.base / 'private-project'
        self.repo.mkdir()
        self.env = {'HOME': str(self.home), 'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
                    'XDG_STATE_HOME': str(self.home / '.local/state'), 'XDG_DATA_HOME': str(self.home / '.local/share'),
                    'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 'Fixture', 'GIT_AUTHOR_EMAIL': 'fixture@example.com',
                    'GIT_COMMITTER_NAME': 'Fixture', 'GIT_COMMITTER_EMAIL': 'fixture@example.com'}

    def run_command(self, *args, cwd=None, env=None, expected=0):
        result = subprocess.run([str(a) for a in args], cwd=cwd or self.base, env=env or self.env,
                                capture_output=True, text=True, timeout=180)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def install(self, clients, features, mode='copy'):
        self.run_command(ROOT / 'install.sh', '--environment', clients, '--features', features,
                         '--mode', mode, '--on-exist', 'backup', '--yes')

    def snapshot(self):
        result = {}
        for path in self.home.rglob('*'):
            info = path.lstat()
            value = (os.readlink(path) if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest()
                     if path.is_file() else None)
            result[str(path.relative_to(self.home))] = (info.st_mode, info.st_ino, info.st_mtime_ns, value)
        if (self.repo / '.git/index').exists():
            index = self.repo / '.git/index'
            result['index'] = (index.stat().st_ino, index.stat().st_mtime_ns, index.read_bytes())
        return result

    def status(self, cwd=None, env=None):
        result = self.run_command('pa2s', 'status', '--json', cwd=cwd, env=env)
        self.assertEqual(result.stderr, '')
        self.assertNotIn(str(self.base), result.stdout)
        return json.loads(result.stdout)

    def test_help_status_read_only_and_codex_trust(self):
        self.install('codex', 'doc-harness,memory,board,dashboard')
        before = self.snapshot()
        for args in ((), ('help',), ('-h',), ('--help',)):
            self.assertIn('I want to do a pa2s tutorial', self.run_command('pa2s', *args).stdout)
        self.assertIn('--json', self.run_command('pa2s', 'status', '--help').stdout)
        self.assertIn('--retire-asset', self.run_command('pa2s', 'update', '--help').stdout)
        result = self.status()
        self.assertEqual(result['installation']['mode'], 'copy')
        self.assertEqual(self.run_command(self.kit / 'pa2s', '--version').stdout.strip(), result['installation']['version'])
        self.assertEqual(result['project']['state'], 'not applicable')
        self.assertEqual(result['memory']['clients']['codex']['state'], 'disabled')
        self.assertEqual(result['board']['relay']['state'], 'disabled')
        self.assertEqual(result['dashboard']['state'], 'disabled')
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / '.local/state/pa2s').exists())
        state = self.home / '.local/state/pa2s'
        for directory, name in (('board', 'router.json'), ('dashboard', 'server.json')):
            folder = state / directory
            folder.mkdir(mode=0o700, parents=True)
            record = folder / name
            record.write_text('[]')
            record.chmod(0o600)
        before = self.snapshot()
        result = self.status()
        self.assertEqual(result['board']['state'], 'unknown')
        self.assertEqual(result['dashboard']['state'], 'unknown')
        self.assertEqual(result['memory']['clients']['codex']['state'], 'disabled')
        self.assertEqual(result['project']['state'], 'not applicable')
        human = self.run_command('pa2s', 'status').stdout
        self.assertIn('Board: unknown', human)
        self.assertIn('Dashboard: unknown', human)
        self.assertIn('Memory: disabled', human)
        self.assertEqual(self.snapshot(), before)

        self.run_command('git', 'init', '-q', cwd=self.repo)
        (self.repo / 'private-data').write_text('private fixture')
        self.run_command('git', 'add', 'private-data', cwd=self.repo)
        self.run_command('git', 'commit', '-qm', 'init', cwd=self.repo)
        self.assertEqual(self.status(self.repo)['project']['state'], 'absent')
        docs = self.repo / 'docs'
        docs.mkdir()
        (docs / '.doc-profile').write_text('harness_version = 999\nindex_file = AGENTS.md\n')
        (self.repo / 'AGENTS.md').write_text('fixture')
        self.assertEqual(self.status(self.repo)['project']['state'], 'attention required')
        (docs / '.doc-profile').write_text('harness_version = 9\nindex_file = AGENTS.md\n')
        self.assertEqual(self.status(self.repo)['project']['mechanical_gate'], 'failed')
        scope = '<!-- doc-scope:start -->\nScope: Fixture.\n<!-- doc-scope:end -->\n'
        (self.repo / 'README.md').write_text('# Readme\n')
        (self.repo / 'AGENTS.md').write_text((ROOT / 'shared/templates/AGENTS.block.md').read_text() + '# Index\n\n' + scope)
        (docs / 'README.md').write_text('# Docs\n\n' + scope)
        (docs / 'execution-plans').mkdir()
        baseline = self.run_command('git', 'rev-parse', 'HEAD', cwd=self.repo).stdout.strip()
        (docs / 'active-context.md').write_text(f'---\ndoc_baseline_commit: {baseline}\n---\n# Context\n\n{scope}')
        self.assertEqual(self.status(self.repo)['project']['mechanical_gate'], 'clean')

        self.run_command('python3', self.kit / 'recall', 'on', 'codex')
        trust_file = self.home / '.codex/config.toml'
        expected = self.status(self.repo)['memory']['clients']['codex']
        self.assertEqual(expected['state'], 'attention required')
        self.assertIn('/hooks', expected['next_action'])
        hooks = self.home / '.codex/hooks.json'
        sections = [f'[hooks.state."{hooks}:{event}:0:0"]\ntrusted_hash = "fixture_hash"\n'
                    for event in ('stop', 'session_end', 'session_start')]
        trust_file.write_text(''.join(sections))
        value = self.status(self.repo)['memory']['clients']['codex']
        if value['trust'] != 'unknown':  # Python 3.9/3.10 have no tomllib
            self.assertEqual(value['trust'], 'present, unverified')
            trust_file.write_text(sections[0] + 'enabled = false\n' + ''.join(sections[1:]))
            self.assertEqual(self.status(self.repo)['memory']['clients']['codex']['state'], 'attention required')
        trust_file.write_bytes(b'\xff')
        self.assertEqual(self.status(self.repo)['memory']['clients']['codex']['trust'], 'unknown')

        # Keep a real WAL database open: launcher must not connect to it or change its files.
        memory_root = self.home / '.local/state/pa2s/memory'
        memory_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        database = memory_root / 'catalog.sqlite'
        with sqlite3.connect(database) as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('CREATE TABLE IF NOT EXISTS fixture(x)')
            conn.execute('INSERT INTO fixture VALUES (1)')
            conn.commit()
            database.chmod(0o600)
            before = self.snapshot()
            observed = self.status(self.repo)
            self.assertEqual(observed['memory']['catalog'], 'ready')
            self.assertEqual(observed['memory']['recording_history'], 'unknown')
            self.assertEqual(self.snapshot(), before)
        conn.close()

    @unittest.skipUnless(sys.platform.startswith('linux') and hasattr(os, 'pidfd_open')
                         and hasattr(signal, 'pidfd_send_signal'), 'verified dashboard identity uses Linux /proc and pidfd')
    def test_running_dashboard_status_preserves_files_and_credentials(self):
        for mode in ('copy', 'symlink'):
            with self.subTest(mode=mode):
                self.install('codex', 'dashboard', mode)
                dashboard = self.kit / 'dashboard'
                start = subprocess.run([sys.executable, '-B', str(dashboard), 'start', '--json'], cwd=self.base,
                                       env=self.env, capture_output=True, text=True, timeout=30)
                self.assertEqual(start.returncode, 0)
                started = json.loads(start.stdout)
                token = started['token']
                try:
                    before = self.snapshot()
                    direct = self.run_command('pa2s', 'dashboard', '--json', 'status')
                    verified = json.loads(direct.stdout)
                    self.assertTrue(verified['running'])
                    self.assertEqual(verified['pid'], started['pid'])
                    status = self.run_command('pa2s', 'status', '--json')
                    self.assertEqual(json.loads(status.stdout)['dashboard']['state'], 'ready')
                    human = self.run_command('pa2s', 'status')
                    self.assertIn('Dashboard: ready', human.stdout)
                    for result in (direct, status, human):
                        self.assertTrue(token not in result.stdout + result.stderr)
                    self.assertEqual(self.snapshot(), before)
                    refused = self.run_command(ROOT / 'install.sh', '--environment', 'codex',
                                              '--features', 'dashboard', '--mode', mode,
                                              '--on-exist', 'backup', '--yes', expected=1)
                    home = self.home / '.local/state/pa2s/dashboard'
                    stop_command = shlex.join(['pa2s', 'dashboard', '--dashboard-home', str(home), 'stop'])
                    self.assertIn(stop_command, refused.stderr)
                    self.assertIn('Then retry the original update or install command.', refused.stderr)
                    self.assertIn('--port ' + str(started['port']), refused.stderr)
                    self.assertEqual(self.snapshot(), before)
                finally:
                    self.run_command('pa2s', 'dashboard', 'stop')
                self.run_command(ROOT / 'uninstall.sh', '--yes')

    def test_public_maintenance_and_launcherless_bootstrap(self):
        self.install('codex', 'doc-harness,memory,board,dashboard,supervision')
        help_text = ' '.join(self.run_command('pa2s', 'help').stdout.split())
        commands = ('dashboard', 'board', 'recall', 'env-migrate', 'ai-budget',
                    'supervision', 'supervision-runtime')
        for command in commands:
            with self.subTest(command=command):
                self.assertIn(f'pa2s {command} --help', help_text)
                self.assertIn('usage:', self.run_command('pa2s', command, '--help').stdout)
        before = self.snapshot()
        home = self.base / 'custom dashboard home'
        self.run_command('pa2s', 'dashboard', '--dashboard-home', home, 'status')
        self.run_command('pa2s', 'board', 'router', 'status')
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(home.exists())

        launcher = self.kit / 'pa2s'
        launcher.unlink()
        env = {**self.env, 'PA2S_SOURCE_DIR': str(ROOT)}
        before = self.snapshot()
        fallback = ('sh', ROOT / 'get.sh', '--maintenance')
        self.run_command(*fallback, 'dashboard', '--dashboard-home', home, 'status', env=env)
        self.run_command(*fallback, 'board', 'router', 'status', env=env)
        self.run_command(*fallback, 'recall', '--help', env=env)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(home.exists())
        self.run_command(*fallback, 'unrecognized', expected=1, env=env)
        self.run_command('sh', ROOT / 'get.sh', '--dry-run', '--maintenance', 'dashboard', 'stop', expected=1, env=env)
        dashboard = self.kit / 'dashboard'
        marker = self.base / 'foreign-executed'
        dashboard.write_text(f'from pathlib import Path; Path({str(marker)!r}).touch()')
        refused = self.run_command(*fallback, 'dashboard', 'status', expected=1, env=env)
        self.assertIn('missing or changed', refused.stderr)
        self.assertIn('--maintenance status', refused.stderr)
        self.assertFalse(marker.exists())
        status = json.loads(self.run_command(*fallback, 'status', '--json', env=env).stdout)
        preview = 'curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --preserve-installed --dry-run'
        self.assertIn(preview, status['installation']['recovery_commands'])
        self.assertEqual(status['dashboard']['state'], 'attention required')
        self.assertIn(preview, refused.stderr)
        self.assertFalse(marker.exists())

    def test_missing_maintenance_feature_launcherless_recovery(self):
        self.install('codex', 'memory')
        (self.kit / 'pa2s').unlink()
        env = {**self.env, 'PA2S_SOURCE_DIR': str(ROOT)}
        fallback = ('sh', ROOT / 'get.sh', '--maintenance')
        refused = self.run_command(*fallback, 'dashboard', 'status', env=env, expected=1)
        self.assertIn('sh -s -- --maintenance status', refused.stderr)
        self.assertIn('sh -s -- --features dashboard --dry-run', refused.stderr)
        status = json.loads(self.run_command(*fallback, 'status', '--json', env=env).stdout)
        self.assertEqual(status['dashboard']['state'], 'absent')
        preview = 'curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --preserve-installed --dry-run'
        self.assertIn(preview, status['installation']['recovery_commands'])
        before = self.snapshot()
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--dry-run', env=env)
        self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(sys.platform.startswith('linux') and hasattr(os, 'pidfd_open')
                         and hasattr(signal, 'pidfd_send_signal'), 'verified dashboard identity uses Linux /proc and pidfd')
    def test_piped_maintenance_dashboard_restart_uses_controlling_terminal(self):
        self.install('codex', 'dashboard')
        env = {**self.env, 'PA2S_SOURCE_DIR': str(ROOT)}
        started = subprocess.run(['pa2s', 'dashboard', 'start', '--json'], cwd=self.base, env=env,
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(started.returncode, 0, 'dashboard fixture failed to start')
        original = json.loads(started.stdout)
        fallback = ('sh', ROOT / 'get.sh', '--maintenance', 'dashboard')
        try:
            (self.kit / 'pa2s').unlink()
            result = subprocess.run([sys.executable, ROOT / 'tests/pty_run.py', 'sh', '-c',
                                     'cat "$PA2S_SOURCE_DIR/get.sh" | sh -s -- --maintenance dashboard restart'],
                                    cwd=self.base, env=env, input=b'', capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, 'piped dashboard restart failed in a controlling terminal')
            self.assertTrue(b'Restarting the local dashboard' in result.stdout, 'restart announcement missing')
            status = self.run_command(*fallback, '--json', 'status', env=env)
            current = json.loads(status.stdout)
            self.assertTrue(current['running'])
            self.assertNotEqual(current['pid'], original['pid'])
            self.assertEqual(current['port'], original['port'])
        finally:
            self.run_command(*fallback, 'stop', env=env)

    def test_pending_dashboard_fence_routes_update_to_bootstrap_recovery(self):
        self.install('codex', 'dashboard')
        fence = self.kit / '.dashboard-launcher-update'
        fence.mkdir(mode=0o700)
        (self.kit / 'dashboard').write_bytes(b'interrupted launcher fixture')
        before = self.snapshot()
        report = self.status()
        self.assertEqual(report['installation']['state'], 'attention required')
        self.assertFalse(report['installation']['selection_known'])
        self.assertEqual(report['installation']['recovery_commands'], ['pa2s update --dry-run', 'pa2s update'])
        self.assertEqual(report['dashboard']['state'], 'unknown')
        env = {**self.env, 'PA2S_SOURCE_DIR': str(ROOT)}
        refused = self.run_command('pa2s', 'update', '--dry-run', env=env, expected=1)
        self.assertIn('Dashboard launcher recovery is pending', refused.stderr)
        self.assertNotIn('Installed selection is inconclusive.', refused.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_copy_update_and_symlink_instructions(self):
        self.install('codex', 'memory,board')
        self.install('claude', 'memory,dashboard')
        before = self.snapshot()
        env = {**self.env, 'PA2S_SOURCE_DIR': str(ROOT)}
        self.run_command('pa2s', 'update', '--dry-run', '--yes', '--ref', 'main', env=env)
        self.assertEqual(self.snapshot(), before)
        self.run_command('pa2s', 'update', '--yes', '--ref', 'main', env=env)
        self.assertEqual(self.status()['installation']['pairs'], {'claude': ['dashboard','memory'], 'codex': ['board','memory']})
        spec = importlib.util.spec_from_file_location('fixture_inventory', ROOT / 'shared/scripts/install_inventory.py')
        inventory = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(inventory)
        omitted = [self.kit / 'obsolete one', self.kit / 'obsolete-two']
        for path in omitted:
            path.write_bytes(b'owned fixture')
            inventory.append_record(self.kit, 'copy', path, ROOT / 'shared/scripts' / path.name, inventory.item_digest(path))
        before = self.snapshot()
        refused = self.run_command('pa2s', 'update', '--yes', '--ref', 'main', expected=1, env=env)
        preview_line = next(line.strip() for line in refused.stderr.splitlines() if line.strip().startswith('pa2s update '))
        preview = shlex.split(preview_line)
        self.assertEqual(preview[:5], ['pa2s', 'update', '--ref', 'main', '--yes'])
        self.assertEqual(preview.count('--retire-asset'), 2)
        self.assertEqual(preview[-1], '--dry-run')
        self.run_command(*preview, env=env)
        self.assertEqual(self.snapshot(), before)
        direct = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', expected=1, env=env)
        direct_preview = next(line.strip() for line in direct.stderr.splitlines() if line.strip().startswith('curl -fsSL '))
        self.assertIn(' | sh -s -- --preserve-installed ', direct_preview)
        self.assertIn('--dry-run', direct_preview)
        for path in omitted:
            self.assertIn(str(path), direct_preview)
        self.run_command(*preview[:-1], env=env)
        entries = inventory.read_manifest(self.kit / 'installed.tsv')
        for path in omitted:
            self.assertFalse(path.exists())
            self.assertEqual(Path(entries[path][4]).read_bytes(), b'owned fixture')
        before = self.snapshot()
        self.run_command('pa2s', 'update', '--unknown', expected=2, env=env)
        self.assertEqual(self.snapshot(), before)

        self.run_command(ROOT / 'uninstall.sh', '--yes')
        self.install('codex', 'memory,board,dashboard', 'symlink')
        before = self.snapshot()
        self.assertEqual(self.status()['board']['state'], 'ready')
        self.assertEqual(self.status()['installation']['mode'], 'symlink')
        output = self.run_command('pa2s', 'update', '--yes', '--dry-run', env=env).stdout
        self.assertIn('git pull --ff-only', output)
        self.assertIn('--environment codex --features board,dashboard,memory --mode symlink', output)
        self.assertEqual(self.snapshot(), before)
        for name in ('recall', 'board', 'dashboard'):
            broken = self.kit / name
            self.assertTrue(broken.is_symlink())
            broken.unlink()
            broken.symlink_to(self.base / 'missing-source' / name)
        before = self.snapshot()
        status = self.status()
        report = status['installation']
        self.assertIn('asset-changed', [item['kind'] for item in report['issues']])
        self.assertIn('source checkout', report['next_action'])
        self.assertTrue(all('--mode symlink' in command for command in report['recovery_commands']))
        self.assertEqual(status['memory']['clients']['codex']['state'], 'attention required')
        self.assertEqual(status['board']['state'], 'attention required')
        self.assertEqual(status['dashboard']['state'], 'attention required')
        self.assertNotIn('curl', json.dumps(status))
        human = self.run_command('pa2s', 'status').stdout
        self.assertNotIn('curl', human)
        self.assertIn('--mode symlink', human)
        output = self.run_command('pa2s', 'update', '--dry-run', env=env).stdout
        self.assertIn('Recorded installed assets are missing or changed.', output)
        self.assertIn('--mode symlink', output)
        self.assertEqual(self.snapshot(), before)

    def test_ambiguous_copy_recovery_names_unknown_selections(self):
        self.install('codex', 'memory')
        self.install('claude', 'dashboard')
        receipt = self.kit / 'installation.json'
        receipt.unlink()
        manifest = self.kit / 'installed.tsv'
        dashboard_skill = self.home / '.claude/skills/pa2s-dashboard'
        self.assertTrue((dashboard_skill / 'SKILL.md').is_file())
        shutil.rmtree(dashboard_skill)
        manifest.write_text(''.join(line for line in manifest.read_text().splitlines(keepends=True)
                                    if line.split('\t')[2] not in (str(receipt), str(dashboard_skill))))
        # A predecessor dashboard had only global assets, without a verified
        # per-client skill or an installation receipt naming the client.
        # A previous source-backed installation can leave old nested records
        # after copy-mode replacement of the containing skill directory.
        spec = importlib.util.spec_from_file_location('fixture_inventory', ROOT / 'shared/scripts/install_inventory.py')
        inventory = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(inventory)
        for skill in ('pa2s-save', 'pa2s-resume'):
            nested = self.home / '.agents/skills' / skill / 'SKILL.md'
            self.assertTrue(nested.is_file() and not nested.is_symlink())
            inventory.append_record(self.kit, 'symlink', nested,
                                    self.base / 'obsolete-checkout' / skill / 'SKILL.md')
        before = self.snapshot()
        report = self.status()['installation']
        self.assertEqual(report['mode'], 'copy')
        self.assertFalse(report['selection_known'])
        self.assertIn('dashboard-selection-unknown', [item['kind'] for item in report['issues']])
        self.assertIn('asset-changed', [item['kind'] for item in report['issues']])
        self.assertTrue(any('sh -s -- --clients codex --features memory' in command for command in report['recovery_commands']))
        self.assertTrue(any('sh -s -- --clients CHOOSE_CLIENTS --features dashboard' in command for command in report['recovery_commands']))
        self.assertEqual(len(report['recovery_commands']), 2)
        self.assertNotIn('--mode symlink', json.dumps(report))
        refused = self.run_command('pa2s', 'update', '--dry-run', expected=1)
        self.assertIn('Dashboard client selection predates installation provenance.', refused.stderr)
        for command in report['recovery_commands']:
            self.assertIn(command, refused.stderr)
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    unittest.main()
