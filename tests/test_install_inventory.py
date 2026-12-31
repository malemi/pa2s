import importlib.util
import json
import os
from pathlib import Path
import subprocess
import shutil
import select
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / 'shared/scripts/install_inventory.py'
SPEC = importlib.util.spec_from_file_location('install_inventory', INVENTORY)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class InstallInventoryTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.home = Path(self.scratch.name) / 'home'
        self.bin = self.home / '.local/bin'
        self.bin.mkdir(parents=True)
        # Exercise installer transitions without touching a real user crontab.
        fixture_bin = Path(self.scratch.name) / 'fixture-bin'
        fixture_bin.mkdir()
        cron = fixture_bin / 'crontab'
        cron.write_text('#!/bin/sh\ncase "$1" in\n-l) if [ -f "$HOME/.fixture-cron" ]; then cat "$HOME/.fixture-cron"; else echo "no crontab for fixture" >&2; exit 1; fi ;;\n-) cat > "$HOME/.fixture-cron" ;;\n*) exit 7 ;;\nesac\n')
        cron.chmod(0o700)
        self.kit = self.home / '.config/pa2s'
        self.env = {**os.environ, 'HOME': str(self.home), 'PATH': f'{self.bin}{os.pathsep}{fixture_bin}{os.pathsep}{os.environ["PATH"]}',
                    'XDG_STATE_HOME': str(self.home / '.local/state'), 'XDG_DATA_HOME': str(self.home / '.local/share'),
                    'PYTHONDONTWRITEBYTECODE': '1', 'PA2S_SOURCE_DIR': str(ROOT)}
        for name in ('PA2S_HOME', 'PA2S_INSTALL_RELEASE', 'PA2S_BOOTSTRAP_TEMP_SOURCE', 'PA2S_MIGRATION_PUBLISHED',
                     'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'XDG_CONFIG_HOME', 'PA2S_SUPERVISION_RUNTIME',
                     'PA2S_MEMORY_HOME', 'PA2S_BOARD_HOME', 'PA2S_DASHBOARD_HOME', 'PA2S_OWNED_UPDATE_FD'):
            self.env.pop(name, None)

    def run_command(self, *args, expected=0, env=None):
        result = subprocess.run([str(a) for a in args], cwd=ROOT, env=env or self.env, capture_output=True, text=True, timeout=180)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def install(self, clients, features, mode='copy', env=None):
        return self.run_command('bash', ROOT / 'install.sh', '--environment', clients, '--features', features,
                                '--mode', mode, '--on-exist', 'backup', '--yes', env=env)

    def predecessor(self, tag='v9.28.0'):
        source = Path(self.scratch.name) / tag
        if not source.exists():
            source.mkdir()
            archive = subprocess.run(['git', 'archive', tag], cwd=ROOT, capture_output=True, check=True).stdout
            subprocess.run(['tar', '-xf', '-', '-C', str(source)], input=archive, check=True)
        return source

    def old_install(self, clients, features, tag='v9.28.0', policy='backup'):
        return self.run_command('bash', self.predecessor(tag) / 'install.sh', '--environment', clients,
                                '--features', features, '--mode', 'copy', '--on-exist', policy, '--yes')

    def bootstrap_predecessor(self, clients, features, tag='v9.28.0'):
        archive = Path(self.scratch.name) / f'{tag}.tar.gz'
        if not archive.exists():
            with archive.open('wb') as stream:
                subprocess.run(['git', 'archive', '--format=tar.gz', f'--prefix=pa2s-{tag[1:]}/', tag],
                               cwd=ROOT, stdout=stream, check=True)
        env = {**self.env, 'PA2S_ARCHIVE_URL': archive.as_uri()}
        env.pop('PA2S_SOURCE_DIR', None)
        return self.run_command('sh', ROOT / 'get.sh', '--ref', tag, '--clients', clients, '--features', features,
                                '--no-activate-memory', '--yes', env=env)

    def preview(self, expected=0):
        before = self.snapshot()
        output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', '--dry-run', expected=expected)
        self.assertEqual(self.snapshot(), before)
        return output

    def inventory(self):
        return MODULE.observe(self.home, self.kit)

    def test_preserving_update_reports_progress_before_slow_preflight_finishes(self):
        self.install('codex', 'memory')
        before = MODULE.groups(self.inventory())
        fixture_bin = Path(self.scratch.name) / 'fixture-bin'
        bash = fixture_bin / 'bash'
        real_bash = shutil.which('bash')
        bash.write_text('#!/bin/sh\ncase " $* " in\n'
                        '*install.sh*--dry-run*) sleep 12 ;;\n'
                        'esac\nexec "$PA2S_TEST_REAL_BASH" "$@"\n')
        bash.chmod(0o700)
        env = {**self.env, 'PA2S_TEST_REAL_BASH': real_bash}
        progress_log = Path(self.scratch.name) / 'progress.log'
        with progress_log.open('wb') as stream:
            process = subprocess.Popen(['sh', str(ROOT / 'get.sh'), '--preserve-installed', '--yes'],
                                       cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 40
                heartbeat = 'Still working: Checking update prerequisites for codex'
                while process.poll() is None and heartbeat not in progress_log.read_text():
                    if time.monotonic() >= deadline:
                        self.fail(progress_log.read_text())
                    time.sleep(0.1)
                output = progress_log.read_text()
                self.assertIn('Planning retained assets for codex', output)
                self.assertIn('Checking update prerequisites for codex', output)
                self.assertIn(heartbeat, output)
                self.assertIsNone(process.poll(), 'Heartbeat appeared only after the update completed')
                self.assertEqual(process.wait(timeout=45), 0, progress_log.read_text())
                self.assertIn('Installing and verifying codex', progress_log.read_text())
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        self.assertEqual(MODULE.groups(self.inventory()), before)

    def test_dashboard_conflict_recovery_diagnostics_and_absent_lock_read_only_status(self):
        self.install('codex', 'dashboard')
        lock = self.kit / '.ai-budget.lock'
        self.assertTrue(lock.is_file())
        lock.unlink()
        before = self.snapshot()
        launcher = self.bin / 'pa2s'
        self.assertIn('stopped', self.run_command(launcher, 'dashboard', 'status'))
        custom = Path(self.scratch.name) / 'uninitialized-dashboard'
        value = json.loads(self.run_command(launcher, 'dashboard', '--dashboard-home', custom, '--json', 'status'))
        self.assertFalse(value['running'])
        self.assertFalse(custom.exists())
        self.assertIn('usage:', self.run_command(launcher, 'dashboard', 'start', '--help'))
        self.assertIn('usage:', self.run_command(launcher, 'dashboard', '--help'))
        self.run_command(launcher, 'status', '--json')
        self.assertFalse(lock.exists())
        self.assertEqual(self.snapshot(), before)

        for asset in (self.kit / 'dashboard_app/server.py', self.kit / MODULE.RECEIPT):
            with self.subTest(asset=asset):
                original = asset.read_bytes()
                asset.write_bytes(original + b'\nlocal conflict\n')
                snapshot = self.snapshot()
                output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', expected=1)
                self.assertIn('modified or foreign asset:', output)
                self.assertIn('Move the conflicting asset to a safe new location', output)
                self.assertIn('restore the exact recorded asset at its original path', output)
                self.assertTrue('pa2s status' in output or '--maintenance status' in output)
                self.assertIn('--preserve-installed', output)
                self.assertIn('--dry-run', output)
                self.assertEqual(self.snapshot(), snapshot)
                output = self.run_command(launcher, 'update', '--dry-run', '--yes', expected=1)
                self.assertIn('Move the conflicting asset to a safe new location', output)
                self.assertIn('pa2s status', output)
                self.assertIn('pa2s update', output)
                self.assertIn('--dry-run', output)
                self.assertEqual(self.snapshot(), snapshot)
                asset.write_bytes(original)
                self.assertFalse(lock.exists())

    def test_v10_catalog_has_no_unaccounted_retirements(self):
        def destinations(source):
            output = self.run_command('bash', source / 'install.sh', '--environment', 'all', '--features', 'all',
                                      '--mode', 'copy', '--on-exist', 'backup', '--yes', '--path-inventory')
            return {Path(row.split('\t')[2]) for row in output.splitlines() if row.startswith('PA2S-INVENTORY\t')}

        previous = destinations(self.predecessor('v10.2.0'))
        current = destinations(ROOT)
        moves = {old: new for client in MODULE.CLIENTS
                 for old, new in MODULE.legacy_moves(self.home, self.kit, client).items()}
        removed = {self.home / '.claude/commands/router.md', self.kit / 'router-hook.py'}
        self.assertEqual(previous - current, set(moves) | removed)
        self.assertFalse(set(moves.values()) - current)
        self.assertEqual(MODULE.declared_pairs(self.home, current), MODULE.declared_pairs(self.home, previous))

    def test_exact_selection_update_and_uninstall(self):
        self.install('codex', 'memory,board')
        output = self.install('claude', 'memory,dashboard')
        self.assertIn('  Claude Code: dashboard, memory\n', output)
        self.assertIn('  Codex: board, memory\n', output)
        self.assertIn('  Shared components: dashboard\n', output)
        self.assertNotIn('All clients: dashboard', output)
        alias = self.bin / 'pa2s'
        self.assertEqual(os.readlink(alias), str(self.kit / 'pa2s'))
        before = self.inventory()
        self.assertEqual(MODULE.groups(before), [('claude', 'dashboard,memory'), ('codex', 'board,memory')])
        self.assertEqual(before['mode'], 'copy')
        self.assertEqual(before['version'], 'unknown')
        self.assertFalse((self.home / '.local/state/pa2s').exists())
        manifest = self.kit / 'installed.tsv'
        original = manifest.read_bytes()
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', '--dry-run')
        self.assertEqual(manifest.read_bytes(), original)
        output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        self.assertIn('  Claude Code: dashboard, memory\n', output)
        self.assertIn('  Codex: board, memory\n', output)
        self.assertIn('  Shared components: dashboard\n', output)
        self.assertNotIn('All clients: dashboard', output)
        self.assertEqual(MODULE.groups(self.inventory()), MODULE.groups(before))
        self.assertFalse((self.home / '.claude/skills/pa2s-board').exists())
        self.assertFalse((self.kit / 'memory.on').exists())
        protected = self.home / '.agents/skills/pa2s-save/SKILL.md'
        content = protected.read_bytes() + b'\nlocal edit\n'
        protected.write_bytes(content)
        original = manifest.read_bytes()
        output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', expected=1)
        self.assertIn('modified or foreign asset', output)
        self.assertEqual(protected.read_bytes(), content)
        self.assertEqual(manifest.read_bytes(), original)
        protected.write_bytes((ROOT / 'codex/skills/ai-new/SKILL.md').read_bytes())
        self.run_command('bash', ROOT / 'uninstall.sh', '--yes')
        self.assertFalse(alias.is_symlink())
        self.assertFalse((self.kit / MODULE.RECEIPT).exists())

    def test_symlink_and_foreign_path_alias(self):
        foreign = self.bin / 'pa2s'
        foreign.write_text('#!/bin/sh\necho foreign\n')
        foreign.chmod(0o755)
        self.assertIn('foreign pa2s command was preserved', self.install('claude', 'memory', 'symlink'))
        self.assertEqual(foreign.read_text(), '#!/bin/sh\necho foreign\n')
        report = self.inventory()
        self.assertEqual(report['mode'], 'symlink')
        self.assertEqual(report['source']['checkout'], str(ROOT))
        self.assertTrue(report['source']['revision'])
        self.run_command('bash', ROOT / 'uninstall.sh', '--yes')
        self.assertEqual(foreign.read_text(), '#!/bin/sh\necho foreign\n')

    def test_shadowing_and_unavailable_durable_path_use_public_fallback(self):
        earlier = self.home / 'other-bin'
        earlier.mkdir()
        foreign = earlier / 'pa2s'
        foreign.write_text('#!/bin/sh\necho unrelated\n')
        foreign.chmod(0o755)
        shadowed = {**self.env, 'PATH': f'{earlier}{os.pathsep}{self.env["PATH"]}'}
        output = self.install('codex', 'memory', env=shadowed)
        self.assertIn('an earlier PATH command shadows the launcher', output)
        self.assertIn('--maintenance help', output)
        self.assertNotIn(str(self.kit / 'pa2s') + ' help', output)
        self.assertFalse((self.bin / 'pa2s').exists())
        self.assertEqual(foreign.read_text(), '#!/bin/sh\necho unrelated\n')
        no_path = {**self.env, 'PATH': '/usr/bin:/bin', 'PA2S_HOME': str(self.home / 'runtime-override')}
        output = self.install('codex', 'memory', env=no_path)
        self.assertIn('no suitable durable PATH entry', output)
        self.assertTrue((self.kit / 'pa2s').is_file())
        self.assertFalse((self.bin / 'pa2s').exists())
        self.assertFalse((self.home / 'runtime-override').exists())

    def test_foreign_canonical_launcher_is_not_replaced_or_aliased(self):
        self.kit.mkdir(parents=True)
        canonical = self.kit / 'pa2s'
        canonical.write_text('#!/bin/sh\necho private-command\n')
        canonical.chmod(0o755)
        output = self.install('codex', 'memory')
        self.assertIn('preserve foreign maintenance launcher', output)
        self.assertEqual(canonical.read_text(), '#!/bin/sh\necho private-command\n')
        self.assertFalse((self.bin / 'pa2s').exists())
        self.assertFalse(self.inventory()['selection_known'])
        self.run_command('bash', ROOT / 'uninstall.sh', '--yes')
        self.assertEqual(canonical.read_text(), '#!/bin/sh\necho private-command\n')

    def test_budget_switch_retains_verified_release_provenance(self):
        self.install('claude', 'doc-harness')
        # Seed the release identity that the canonical tag bootstrap would
        # supply, without making a network request or claiming a real release.
        self.run_command('python3', INVENTORY, 'publish', '--kit', self.kit, '--source', INVENTORY,
                         '--start-line', '0', '--release', 'v99.0.0')
        self.assertEqual(self.inventory()['release'], 'v99.0.0')
        self.run_command('python3', self.kit / 'ai-budget.py', 'low')
        self.assertEqual(self.inventory()['release'], 'v99.0.0')
        self.run_command('python3', self.kit / 'ai-budget.py', 'high')
        self.assertEqual(self.inventory()['release'], 'v99.0.0')

    def record_copy(self, destination, source, content):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        MODULE.append_record(self.kit, 'copy', destination, source, MODULE.item_digest(destination))

    def snapshot(self):
        return {str(path.relative_to(self.home)): (path.lstat().st_mode, os.readlink(path) if path.is_symlink()
                                                   else path.read_bytes() if path.is_file() else None)
                for path in self.home.rglob('*')}

    def test_preserving_update_retirement_preview_and_historical_compatibility(self):
        self.install('claude', 'doc-harness')
        retirement_source, retirement_dest = next(
            row.split('\t') for row in (ROOT / 'shared/roles/retired.txt').read_text().splitlines()
            if row.startswith('claude/agents/'))
        retired = self.home / retirement_dest
        original = b'Owned historical role fixture\n'
        self.record_copy(retired, ROOT / retirement_source, original)
        legacy = self.kit / 'auto-av/opencode-v2'
        legacy.mkdir(parents=True)
        (legacy / 'index.js').write_bytes(b'Old compatibility asset\n')
        MODULE.append_record(self.kit, 'copy', legacy, ROOT / 'opencode/plugins/auto-av-v2', MODULE.item_digest(legacy))
        omitted = self.kit / 'obsolete-helper-fixture'
        self.record_copy(omitted, ROOT / 'shared/scripts/obsolete-helper-fixture', b'Owned omitted asset\n')
        omitted_second = self.kit / 'other-obsolete-fixture'
        self.record_copy(omitted_second, ROOT / 'shared/scripts/other-obsolete-fixture', b'Another omitted asset\n')
        explicit = ('--retire-asset', omitted, '--retire-asset', omitted_second)
        manifest = self.kit / 'installed.tsv'
        retired.write_bytes(original + b'Local edit\n')
        before = self.snapshot()
        base = ('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        output = self.run_command(*base, *explicit, expected=1)
        self.assertIn(str(retired), output)
        self.assertIn('modified or foreign asset', output)
        self.assertEqual(self.snapshot(), before)
        retired.write_bytes(original)
        before = self.snapshot()
        output = self.run_command(*base, expected=1)
        self.assertIn('--retire-asset ' + str(omitted), output)
        self.assertIn('--retire-asset ' + str(omitted_second), output)
        self.assertEqual(self.snapshot(), before)
        self.run_command(*base, *explicit, '--dry-run')
        self.assertEqual(self.snapshot(), before)
        self.run_command(*base, *explicit)
        entries = MODULE.read_manifest(manifest)
        for path, content in ((retired, original), (omitted, b'Owned omitted asset\n'),
                              (omitted_second, b'Another omitted asset\n')):
            self.assertEqual(entries[path][1], 'retired')
            self.assertFalse(path.exists())
            self.assertEqual(Path(entries[path][4]).read_bytes(), content)
        self.assertTrue(MODULE.same_content(ROOT / 'opencode/plugins/auto-av-v2', legacy))
        self.assertTrue(MODULE.unchanged(legacy, entries[legacy]))
        self.run_command(*base)
        final = MODULE.read_manifest(manifest)
        self.assertEqual(final[retired], entries[retired])
        self.assertEqual(final[omitted], entries[omitted])
        self.assertEqual(final[omitted_second], entries[omitted_second])
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'doc-harness')])

    def test_interrupted_receipt_publication_recovers_on_update(self):
        self.install('claude', 'dashboard')
        receipt = self.kit / MODULE.RECEIPT
        original = receipt.read_bytes()
        replace = os.replace

        def interrupted(source, dest):
            if Path(dest) == receipt:
                raise OSError('simulated interruption after receipt manifest publication')
            return replace(source, dest)

        with patch.object(MODULE.os, 'replace', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'simulated interruption'):
                MODULE.publish(self.kit, INVENTORY, 0, 'v99.1.0', ['claude'], [])
        entry = MODULE.read_manifest(self.kit / 'installed.tsv')[receipt]
        self.assertFalse(MODULE.unchanged(receipt, entry))
        self.assertEqual(receipt.read_bytes(), original)
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard')])
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        entry = MODULE.read_manifest(self.kit / 'installed.tsv')[receipt]
        self.assertTrue(MODULE.unchanged(receipt, entry))
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard')])
        original = receipt.read_bytes()
        receipt.write_bytes(b'Foreign receipt bytes')
        output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', expected=1)
        self.assertIn('modified or foreign asset', output)
        self.assertEqual(receipt.read_bytes(), b'Foreign receipt bytes')
        receipt.write_bytes(original)
        with patch.object(MODULE.os, 'replace', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'simulated interruption'):
                MODULE.publish(self.kit, INVENTORY, 0, 'v99.1.1', ['claude'], [])
        self.run_command('bash', ROOT / 'uninstall.sh', '--yes')
        self.assertFalse(receipt.exists())

    def test_legacy_inventory_and_ambiguous_dashboard(self):
        self.install('codex', 'memory')
        self.assertEqual(MODULE.groups(self.inventory()), [('codex', 'memory')])
        receipt = self.kit / MODULE.RECEIPT
        receipt.unlink()
        manifest = self.kit / 'installed.tsv'
        manifest.write_text(''.join(line for line in manifest.read_text().splitlines(keepends=True)
                                    if line.split('\t')[2] != str(receipt)))
        self.assertEqual(MODULE.groups(self.inventory()), [('codex', 'memory')])
        self.old_install('claude', 'dashboard', tag='v9.29.1')
        receipt.unlink()
        manifest.write_text(''.join(line for line in manifest.read_text().splitlines(keepends=True)
                                    if line.split('\t')[2] != str(receipt)))
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard'), ('codex', 'memory')])
        self.install('claude', 'dashboard')
        receipt.unlink()
        manifest.write_text(''.join(line for line in manifest.read_text().splitlines(keepends=True)
                                    if line.split('\t')[2] != str(receipt)))
        # Current skills positively identify Claude, but deleting the receipt
        # and its ownership history leaves the full selection unproven.
        inventory = self.inventory()
        self.assertEqual(inventory['dashboard_clients'], ['claude'])
        self.assertFalse(inventory['selection_known'])
        self.assertEqual(MODULE.groups({**inventory, 'selection_known': True}), [('claude', 'dashboard'), ('codex', 'memory')])
        # Simulate the older global-only dashboard install: no skill and no
        # receipt means there is no evidence for the selected dashboard client.
        legacy_skill = self.home / '.claude/skills/pa2s-dashboard'
        (legacy_skill / 'SKILL.md').unlink()
        legacy_skill.rmdir()
        manifest.write_text(''.join(line for line in manifest.read_text().splitlines(keepends=True)
                                    if line.split('\t')[2] != str(legacy_skill)))
        old = manifest.read_bytes()
        summary = self.run_command('bash', ROOT / 'install.sh', '--summary')
        self.assertIn('  Codex: memory\n', summary)
        self.assertIn('  Shared components: dashboard\n', summary)
        self.assertNotIn('All clients: dashboard', summary)
        self.assertIn('Dashboard client selection predates installation provenance', summary)
        self.assertEqual(manifest.read_bytes(), old)
        output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', expected=1)
        self.assertIn('selection is inconclusive', output)
        self.assertEqual(manifest.read_bytes(), old)


    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed dashboard identity uses Linux /proc')
    def test_preserving_update_restores_dashboard_at_custom_home(self):
        self.old_install('codex', 'dashboard', tag='v9.29.1')
        custom = Path(self.scratch.name) / 'custom-dashboard'
        board = Path(self.scratch.name) / 'custom-board'
        supervision = Path(self.scratch.name) / 'custom-supervision'
        dashboard = [sys.executable, '-B', self.kit / 'dashboard', '--dashboard-home', custom]
        try:
            self.run_command(*dashboard, 'start', '--board-home', board, '--supervision-state-dir', supervision)
            before = json.loads((custom / 'server.json').read_text())
            snapshot = self.snapshot()
            output = self.preview()
            self.assertIn('stop and restart the verified dashboard automatically', output)
            self.assertEqual(self.snapshot(), snapshot)
            self.assertEqual(json.loads((custom / 'server.json').read_text()), before)
            output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
            self.assertIn('Dashboard restarted at', output)
            self.assertNotIn('Ephemeral token', output)
            self.assertNotIn('Dashboard login token for', output)
            after = json.loads((custom / 'server.json').read_text())
            self.assertNotEqual(after['pid'], before['pid'])
            self.assertEqual(after['port'], before['port'])
            self.assertEqual(after['startup_options'], before['startup_options'])
            self.assertEqual(after['supervision_state_dirs'], before['supervision_state_dirs'])
            self.assertFalse((self.kit / '.dashboard-update.json').exists())
            self.assertIn('running', self.run_command(*dashboard, 'status'))
            preview = self.run_command(self.bin / 'pa2s', 'update', '--dry-run', '--yes')
            self.assertIn('stop and restart the verified dashboard automatically', preview)
            self.assertEqual(json.loads((custom / 'server.json').read_text()), after)
            output = self.run_command(self.bin / 'pa2s', 'update', '--yes')
            self.assertIn('Dashboard restarted at', output)
            self.assertNotIn('Dashboard login token for', output)
            final = json.loads((custom / 'server.json').read_text())
            self.assertNotEqual(final['pid'], after['pid'])
            self.assertEqual(final['port'], before['port'])
            self.assertEqual(final['startup_options'], before['startup_options'])
            self.assertFalse((self.kit / '.dashboard-update.json').exists())
            with patch.dict(os.environ, self.env, clear=True):
                server = MODULE.dashboard_module(ROOT, self.kit)
                options = server.upgrade_snapshot(self.kit / 'dashboard')[0]['options']
                retry = server._retry_command(options, options['routing'])
            self.assertIn('pa2s dashboard start', retry)
            self.assertNotIn(str(self.kit / 'dashboard') + ' start', retry)
            self.run_command(*dashboard, 'stop')
            result = subprocess.run(['sh', '-c', retry], cwd=ROOT, env=self.env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            self.assertEqual(result.returncode, 0)
            restarted = json.loads((custom / 'server.json').read_text())
            self.assertEqual(restarted['port'], before['port'])
            self.assertEqual(restarted['startup_options'], before['startup_options'])
        finally:
            self.run_command(*dashboard, 'stop')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed dashboard identity uses Linux /proc')
    def test_preserving_update_fences_legacy_dashboard_before_actual_guard_and_package_gap(self):
        self.old_install('codex', 'board,dashboard', tag='v9.29.1')
        base = Path(self.scratch.name)
        custom = base / 'late-dashboard'
        marker = base / 'late-dashboard-result'
        gap = base / 'board-package-gap-result'
        wrapper_dir = base / 'late-start-bin'
        wrapper_dir.mkdir()
        wrapper = wrapper_dir / 'python3'
        wrapper.write_text('''#!/bin/sh
if [ "$#" -eq 5 ] && [ "$1" = "-" ] && [ "$2" = "$PA2S_SOURCE_DIR" ] && \
   [ "$3" = "$HOME/.config/pa2s" ] && [ "$4" = false ] && [ "$5" = false ] && [ ! -e "$PA2S_TEST_RACE_MARKER" ]; then
    "$PA2S_TEST_REAL_PYTHON" "$@" || exit $?
    status=0
    "$PA2S_TEST_REAL_PYTHON" -B "$HOME/.config/pa2s/dashboard" --dashboard-home "$PA2S_TEST_RACE_HOME" start >/dev/null 2>"$PA2S_TEST_RACE_MARKER" || status=$?
    printf '\nexit=%s\n' "$status" >>"$PA2S_TEST_RACE_MARKER"
    exit 0
fi
exec "$PA2S_TEST_REAL_PYTHON" "$@"
''')
        wrapper.chmod(0o700)
        rm = wrapper_dir / 'rm'
        rm.write_text('''#!/bin/sh
"$PA2S_TEST_REAL_RM" "$@" || exit $?
for path in "$@"; do
    if [ "$path" = "$HOME/.config/pa2s/board_app" ] && [ ! -e "$path" ]; then
        status=0
        "$PA2S_TEST_REAL_PYTHON" -B "$HOME/.config/pa2s/dashboard" --dashboard-home "$PA2S_TEST_RACE_HOME" start >/dev/null 2>"$PA2S_TEST_GAP_MARKER" || status=$?
        printf '\nexit=%s\n' "$status" >>"$PA2S_TEST_GAP_MARKER"
    fi
done
''')
        rm.chmod(0o700)
        env = {**self.env, 'PATH': str(wrapper_dir) + os.pathsep + self.env['PATH'],
               'PA2S_TEST_REAL_PYTHON': sys.executable, 'PA2S_TEST_REAL_RM': shutil.which('rm'),
               'PA2S_TEST_RACE_HOME': str(custom), 'PA2S_TEST_RACE_MARKER': str(marker),
               'PA2S_TEST_GAP_MARKER': str(gap)}
        dashboard = [sys.executable, '-B', self.kit / 'dashboard', '--dashboard-home', custom]
        try:
            self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', env=env)
            for result in (marker, gap):
                self.assertIn('PA²S update is in progress', result.read_text())
                self.assertIn('exit=1', result.read_text())
            self.assertFalse((custom / 'server.json').exists())
            self.assertFalse((self.kit / '.dashboard-update.json').exists())
            self.assertFalse((self.kit / '.dashboard-launcher-update').exists())
            self.assertIn('stopped', self.run_command(*dashboard, 'status'))
        finally:
            self.run_command(*dashboard, 'stop')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed dashboard identity uses Linux /proc')
    def test_dashboard_launcher_fence_recovers_interrupted_publication(self):
        self.old_install('codex', 'dashboard', tag='v9.29.1')
        launcher = self.kit / 'dashboard'
        old_digest = MODULE.item_digest(launcher)
        script = '''
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import install_inventory
from budget_cron import budget_lock
kit = Path(sys.argv[2])
source = Path(sys.argv[1]) / 'dashboard.py'
install_inventory.append_record = lambda *args: os._exit(79)
with budget_lock(kit):
    install_inventory.publish_dashboard_fence(kit, source)
'''
        self.run_command(sys.executable, '-B', '-c', script, ROOT / 'shared/scripts', self.kit, expected=79)
        recovery = self.kit / '.dashboard-launcher-update'
        self.assertEqual(MODULE.item_digest(recovery / 'old'), old_digest)
        self.assertNotEqual(MODULE.item_digest(launcher), old_digest)
        self.assertIn('transition was interrupted', self.preview())
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        self.assertFalse(recovery.exists())
        self.assertIn('stopped', self.run_command(self.bin / 'pa2s', 'dashboard', 'status'))
        self.assertEqual(MODULE.groups(self.inventory()), [('codex', 'dashboard')])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed dashboard identity uses Linux /proc')
    def test_dashboard_launcher_fence_recovers_interrupted_receipt_checkpoint(self):
        self.old_install('codex', 'dashboard', tag='v9.29.1')
        launcher = self.kit / 'dashboard'
        script = '''
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import install_inventory
from budget_cron import budget_lock
kit = Path(sys.argv[2])
source = Path(sys.argv[1]) / 'dashboard.py'
install_inventory.publish = lambda *args, **kwargs: os._exit(79)
with budget_lock(kit):
    install_inventory.publish_dashboard_fence(kit, source)
'''
        self.run_command(sys.executable, '-B', '-c', script, ROOT / 'shared/scripts', self.kit, expected=79)
        recovery = self.kit / '.dashboard-launcher-update'
        rows = MODULE.manifest_rows(self.kit / 'installed.tsv')
        self.assertTrue(MODULE.unchanged(launcher, MODULE.effective_entries(rows)[launcher]))
        self.assertTrue((recovery / 'old').is_file())
        self.assertIn('transition was interrupted', self.preview())
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        self.assertFalse(recovery.exists())
        self.assertIn('stopped', self.run_command(self.bin / 'pa2s', 'dashboard', 'status'))
        self.assertEqual(MODULE.groups(self.inventory()), [('codex', 'dashboard')])

    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed dashboard identity uses Linux /proc')
    def test_preserving_update_refuses_unrecognized_dashboard_interpreter_options(self):
        self.old_install('codex', 'board,dashboard', tag='v9.29.1')
        for arguments in (('-X', 'dev'), ('-BX', 'dev'), ('-BW', 'ignore')):
            with self.subTest(arguments=arguments):
                home = Path(self.scratch.name) / ('unknown-arguments-dashboard-' + arguments[0][1:])
                launcher = self.kit / 'dashboard'
                process = subprocess.Popen([sys.executable, *arguments, str(launcher.relative_to(self.home)),
                                            '--dashboard-home', str(home), 'start', '--foreground'],
                                           cwd=self.home, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    deadline = time.monotonic() + 10
                    while not (home / 'server.json').is_file() and process.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.05)
                    before = (home / 'server.json').read_bytes()
                    self.assertEqual(json.loads(before)['pid'], process.pid)
                    snapshot = self.snapshot()
                    preview = self.preview()
                    self.assertIn(f'Dashboard process {process.pid} uses launcher arguments', preview)
                    self.assertIn('Finish or interrupt the original dashboard command in its terminal', preview)
                    output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', expected=1)
                    self.assertIn(f'Dashboard process {process.pid} uses launcher arguments', output)
                    self.assertIn('Finish or interrupt the original dashboard command in its terminal', output)
                    self.assertEqual(self.snapshot(), snapshot)
                    self.assertEqual((home / 'server.json').read_bytes(), before)
                    self.assertIsNone(process.poll())
                finally:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=10)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed service identities use Linux /proc')
    def test_preserving_service_preview_is_advisory_but_apply_is_strict(self):
        base = Path(self.scratch.name)
        board_home, dashboard_home, supervision_home = (base / name for name in ('custom-board', 'custom-dashboard', 'supervision-state'))
        project = base / 'project'
        project.mkdir()
        self.env.update(PA2S_BOARD_HOME=str(board_home), PA2S_DASHBOARD_HOME=str(dashboard_home),
                        PA2S_SUPERVISION_LEDGER=str(base / 'ledger.sqlite3'))
        self.install('claude', 'shortcuts')
        self.install('codex', 'board,dashboard,supervision')
        groups = [('claude', 'shortcuts'), ('codex', 'board,dashboard,supervision')]
        self.assertEqual(MODULE.groups(self.inventory()), groups)
        board = [sys.executable, '-B', self.kit / 'board']
        dashboard = [sys.executable, '-B', self.kit / 'dashboard']
        supervisor = [sys.executable, '-B', self.kit / 'supervision/cli.py', '--state-dir', supervision_home]
        bootstrap = ('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')

        def run(*argv, env=None):
            return subprocess.run(list(map(str, argv)), cwd=ROOT, env=env or self.env, capture_output=True, text=True, timeout=120)

        def service_status(command, *args):
            result = run(*command, '--json', *args)
            self.assertEqual(result.returncode, 0, 'fixture service status failed')
            value = json.loads(result.stdout)
            return value.get('result', value)

        def config_snapshot():
            roots = (self.home / '.config', self.home / '.claude', self.home / '.agents', self.home / '.codex',
                     self.home / '.gemini', self.bin, self.home / '.fixture-cron')
            return {str(path): MODULE.item_digest(path) if MODULE.exists(path) else None for path in roots}

        metadata = (board_home / 'router.json', dashboard_home / 'server.json', supervision_home / 'state.sqlite3')
        def runtime_snapshot():
            return {str(path): (MODULE.item_digest(path), path.stat().st_mtime_ns) if path.exists() else None for path in metadata}

        def preview_and_refuse(expected, strict, *, inherited=False):
            before, runtime_before = config_snapshot(), runtime_snapshot()
            output = self.run_command(*bootstrap, '--dry-run')
            self.assertIn('Dry-run completed', output)
            self.assertTrue(all(('PA²S upgrade plan: ' if item == 'dashboard is active' else 'PA²S apply precondition: ') + item in output for item in expected), output)
            self.assertEqual(config_snapshot(), before)
            self.assertEqual(runtime_snapshot(), runtime_before)
            refusal = self.run_command(*bootstrap, expected=1)
            self.assertIn('PA²S upgrade refused: ' + strict, refusal)
            self.assertEqual(config_snapshot(), before)
            self.assertEqual(runtime_snapshot(), runtime_before)
            if inherited:
                refusal = self.run_command(*bootstrap, expected=1, env={**self.env, 'PA2S_PREVIEW': '1'})
                self.assertIn('PA²S upgrade refused: ' + strict, refusal)
                self.assertEqual(config_snapshot(), before)
                self.assertEqual(runtime_snapshot(), runtime_before)
            return output

        router_running = dashboard_running = False
        waiter = writer = None
        original_router = original_dashboard = None
        try:
            started = run(*dashboard, 'start', '--json')
            self.assertEqual(started.returncode, 0, 'fixture dashboard start failed')
            dashboard_running = True
            started = run(*board, '--json', 'router', 'start')
            self.assertEqual(started.returncode, 0, 'fixture router start failed')
            router_running = True
            original_router = metadata[0].read_bytes()
            original_dashboard = metadata[1].read_bytes()
            router_pid = service_status(board, 'router', 'status')['pid']
            dashboard_pid = service_status(dashboard, 'status')['pid']
            self.run_command(*supervisor, 'init')
            writer = subprocess.Popen(list(map(str, [*supervisor, 'task-create'])), env=self.env,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # This real writer command waits for its ordinary JSON input. The
            # installed board command likewise waits using a finite deadline.
            waiter = subprocess.Popen(list(map(str, [*board, '--project', project, '--runtime', 'codex',
                                       '--session-id', 'fixture-waiter', 'wait', '--timeout', '300', '--progress'])),
                                      env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            readable, _, _ = select.select([waiter.stderr], [], [], 10)
            self.assertTrue(readable, 'fixture board wait did not start')
            self.assertIn(b'Waiting for board entries', waiter.stderr.readline())
            self.assertIsNone(waiter.poll())
            self.assertIsNone(writer.poll())
            first = run(*MODULE.installer_command(ROOT, 'claude', 'shortcuts'), '--dry-run')
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertNotIn('apply precondition', first.stdout)
            output = preview_and_refuse(('board router or board command is active', 'a supervision writer is active', 'dashboard is active'),
                                        'board router or board command is active', inherited=True)
            self.assertIn(str(board_home) + ' router stop', output)
            self.assertIn('stop and restart the verified dashboard automatically', output)
            self.assertEqual(service_status(board, 'router', 'status')['pid'], router_pid)
            self.assertEqual(service_status(dashboard, 'status')['pid'], dashboard_pid)
            self.assertIsNone(waiter.poll())
            self.assertIsNone(writer.poll())
            before = config_snapshot()
            explicit_board = ('bash', ROOT / 'install.sh', '--environment', 'codex', '--features', 'board',
                              '--mode', 'copy', '--on-exist', 'backup', '--yes')
            self.assertNotIn('apply precondition', self.run_command(*explicit_board, '--dry-run'))
            self.assertIn('board router or board command is active', self.run_command(*explicit_board, expected=1))
            self.assertEqual(config_snapshot(), before)

            # Unknown status is an apply precondition, not permission to stop
            # or repair an unverified service. The real processes stay alive.
            metadata[0].write_bytes(b'malformed-router-status')
            metadata[1].write_bytes(b'malformed-dashboard-status')
            output = preview_and_refuse(('cannot establish board router quiescence', 'board router or board command is active',
                                         'a supervision writer is active', 'cannot establish dashboard quiescence'),
                                        'cannot establish board router quiescence')
            self.assertNotIn('malformed-router-status', output)
            self.assertNotIn('malformed-dashboard-status', output)
            os.kill(router_pid, 0)
            os.kill(dashboard_pid, 0)
            metadata[0].write_bytes(original_router)
            metadata[1].write_bytes(original_dashboard)
            self.run_command(*board, 'router', 'stop')
            router_running = False
            preview_and_refuse(('board router or board command is active', 'a supervision writer is active', 'dashboard is active'),
                               'board router or board command is active')
            self.assertIsNone(waiter.poll())
            self.run_command(*board, '--project', project, '--runtime', 'codex', '--session-id', 'fixture-sender', 'post', 'Finish fixture wait')
            waiter.communicate(timeout=10)
            self.assertEqual(waiter.returncode, 0)
            waiter = None
            preview_and_refuse(('a supervision writer is active', 'dashboard is active'), 'a supervision writer is active')
            self.assertIsNone(writer.poll())
            writer.communicate(input=b'{}', timeout=10)
            self.assertNotEqual(writer.returncode, 0)
            writer = None
            self.assertIn('PA²S upgrade plan: dashboard is active', self.preview())
            metadata[1].write_bytes(b'malformed-dashboard-status')
            preview_and_refuse(('cannot establish dashboard quiescence',), 'cannot establish dashboard quiescence')
            metadata[1].write_bytes(original_dashboard)
            self.assertEqual(service_status(dashboard, 'status')['pid'], dashboard_pid)
            # An unrelated modified owned asset remains a hard preview failure
            # even while the service is running.
            protected = self.home / '.agents/skills/pa2s-dashboard/SKILL.md'
            content = protected.read_bytes()
            protected.write_bytes(content + b'\nfixture local edit\n')
            before = config_snapshot()
            self.assertIn('modified or foreign asset', self.run_command(*bootstrap, '--dry-run', expected=1))
            self.assertEqual(config_snapshot(), before)
            protected.write_bytes(content)
            before = config_snapshot()
            explicit = self.run_command('bash', ROOT / 'install.sh', '--environment', 'codex', '--features', 'dashboard',
                                        '--mode', 'copy', '--on-exist', 'backup', '--yes', '--dry-run')
            self.assertNotIn('apply precondition', explicit)
            self.assertIn('dashboard is active', self.run_command('bash', ROOT / 'install.sh', '--environment', 'codex', '--features', 'dashboard',
                                                                  '--mode', 'copy', '--on-exist', 'backup', '--yes', expected=1))
            self.assertEqual(config_snapshot(), before)
            self.run_command(*bootstrap)
            original_dashboard = metadata[1].read_bytes()
            self.assertNotEqual(service_status(dashboard, 'status')['pid'], dashboard_pid)
            self.assertEqual(MODULE.groups(self.inventory()), groups)
            self.assertNotIn('apply precondition', self.preview())
        finally:
            if waiter is not None and waiter.poll() is None:
                run(*board, '--project', project, '--runtime', 'codex', '--session-id', 'fixture-sender', 'post', 'Finish fixture wait')
                try:
                    waiter.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    waiter.terminate()
                    waiter.communicate(timeout=10)
            if writer is not None and writer.poll() is None:
                writer.communicate(input=b'{}', timeout=10)
            if router_running:
                if original_router is not None:
                    metadata[0].write_bytes(original_router)
                run(*board, 'router', 'stop')
            if dashboard_running:
                if original_dashboard is not None:
                    metadata[1].write_bytes(original_dashboard)
                run(*dashboard, 'stop')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed dashboard identity uses Linux /proc')
    def test_preserving_service_started_after_preflight_is_revalidated(self):
        self.install('claude', 'shortcuts')
        self.install('codex', 'dashboard')
        groups = MODULE.groups(self.inventory())
        manifest = self.kit / 'installed.tsv'
        before = MODULE.manifest_rows(manifest)
        real_run = MODULE.subprocess.run
        started = []

        def intercept(command, *args, **kwargs):
            if '--owned-update' in command:
                self.assertNotIn('PA2S_PREVIEW', kwargs['env'])
            result = real_run(command, *args, **kwargs)
            if '--owned-update' in command and '--dry-run' in command and 'codex' in command and not started:
                child = real_run([sys.executable, '-B', str(self.kit / 'dashboard'), 'start', '--json'],
                                 env=self.env, capture_output=True, text=True, timeout=30)
                self.assertEqual(child.returncode, 0, 'fixture dashboard start failed')
                started.append(True)
            return result

        try:
            with patch.dict(os.environ, {**self.env, 'PA2S_PREVIEW': '1'}, clear=True), patch.object(MODULE.subprocess, 'run', side_effect=intercept):
                with self.assertRaisesRegex(MODULE.Refusal, 'Dashboard changed during update preflight'):
                    MODULE.update(ROOT, self.kit, dry_run=False)
            self.assertTrue(started)
            self.assertEqual(MODULE.manifest_rows(manifest), before)
            self.assertEqual(MODULE.groups(self.inventory()), groups)
            self.assertIn('dashboard is active', self.preview())
        finally:
            if started:
                self.run_command(sys.executable, '-B', self.kit / 'dashboard', 'stop')
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        self.assertEqual(MODULE.groups(self.inventory()), groups)
        self.assertNotIn('apply precondition', self.preview())

    @unittest.skipUnless(sys.platform.startswith('linux'), 'installed dashboard identity uses Linux /proc')
    def test_preserving_update_restores_dashboard_after_partial_failure_and_pending_recovery(self):
        self.old_install('claude', 'shortcuts', tag='v9.29.1')
        self.old_install('codex', 'dashboard', tag='v9.29.1')
        custom = Path(self.scratch.name) / 'custom-dashboard'
        dashboard = [sys.executable, '-B', self.kit / 'dashboard', '--dashboard-home', custom]
        manifest = self.kit / 'installed.tsv'
        journal = self.kit / '.dashboard-update.json'
        real_run = MODULE.subprocess.run

        def intercept(command, *args, **kwargs):
            if ('--owned-update' in command and '--dry-run' not in command and '--path-inventory' not in command
                    and 'codex' in command):
                return subprocess.CompletedProcess(command, 7)
            return real_run(command, *args, **kwargs)

        try:
            self.run_command(*dashboard, 'start')
            before = json.loads((custom / 'server.json').read_text())
            rows = MODULE.manifest_rows(manifest)
            with patch.dict(os.environ, self.env, clear=True), patch.object(MODULE.subprocess, 'run', side_effect=intercept):
                with self.assertRaisesRegex(MODULE.Refusal, r'codex update apply failed \(exit 7\)'):
                    MODULE.update(ROOT, self.kit, dry_run=False)
                server = MODULE.dashboard_module(ROOT, self.kit)
                snapshot = server.upgrade_snapshot(self.kit / 'dashboard')
                self.assertEqual(len(snapshot), 1)
                MODULE.write_dashboard_recovery(journal, [{'pid': snapshot[0]['info']['pid'], 'start_ticks': snapshot[0]['info']['start_ticks'],
                                                           'options': snapshot[0]['options']}])
            self.assertGreater(len(MODULE.manifest_rows(manifest)), len(rows))
            after = json.loads((custom / 'server.json').read_text())
            self.assertNotEqual(after['pid'], before['pid'])
            self.assertEqual(after['port'], before['port'])
            self.run_command(*dashboard, 'stop')
            self.assertTrue(journal.is_file())
            self.preview()
            output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
            self.assertIn('Dashboard restarted at', output)
            self.assertFalse(journal.exists())
            self.assertEqual(json.loads((custom / 'server.json').read_text())['port'], before['port'])
        finally:
            self.run_command(*dashboard, 'stop')

    def test_final_receipt_shape_and_raw_manifest_boundary(self):
        self.install('claude', 'dashboard', mode='symlink')
        receipt = self.kit / MODULE.RECEIPT
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertNotIn('dashboard_history', json.loads(receipt.read_text()))
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard')])
        self.assertEqual(self.inventory()['mode'], 'symlink')
        self.run_command('bash', ROOT / 'uninstall.sh', '--yes')

        self.install('claude', 'dashboard')
        self.assertTrue(MODULE.receipt_owned(self.kit))
        original_receipt = receipt.read_bytes()
        document = json.loads(original_receipt)
        self.assertEqual(document['dashboard_clients'], ['claude'])
        self.assertFalse(document['dashboard_history']['unresolved'])
        document['entries'][str(self.kit / 'dashboard')]['release'] = {'malformed': True}
        receipt.write_text(json.dumps(document))
        MODULE.append_record(self.kit, 'copy', receipt, INVENTORY, MODULE.item_digest(receipt))
        self.assertTrue(MODULE.receipt_owned(self.kit))
        observed = self.inventory()
        self.assertFalse(observed['selection_known'])
        self.assertIn('receipt-unverified', observed['issue_codes'])
        self.assertNotIn('previous-partial-install', observed['issue_codes'])
        self.assertIn('Installation receipt is malformed, modified or foreign', self.preview(expected=1))
        before = self.snapshot()
        output = self.run_command(self.kit / 'pa2s', 'update', '--dry-run', expected=1)
        self.assertIn('Installation receipt is malformed, modified, foreign, or conflicts with the manifest.', output)
        self.assertEqual(self.snapshot(), before)

        receipt.write_bytes(original_receipt)
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard')])
        self.assertIn('Dry-run completed', self.preview())

        manifest = self.kit / 'installed.tsv'
        baseline = manifest.read_bytes()
        rows = MODULE.manifest_rows(manifest)
        alias_line = next(line for line in baseline.splitlines(keepends=True)
                          if line.split(b'\t')[2] == os.fsencode(self.bin / 'pa2s'))
        self.assertTrue(alias_line.endswith(b'\t\n'))
        altered = baseline.replace(alias_line, alias_line[:-2] + b'\n', 1)
        before = self.snapshot()
        real_run = MODULE.subprocess.run
        injected = []

        def intercept(command, *args, **kwargs):
            result = real_run(command, *args, **kwargs)
            if '--owned-update' in command and '--dry-run' in command and not injected:
                manifest.write_bytes(altered)
                self.assertEqual(MODULE.manifest_rows(manifest), rows)
                injected.append(True)
            return result

        with patch.dict(os.environ, self.env, clear=True), patch.object(MODULE.subprocess, 'run', side_effect=intercept):
            with self.assertRaisesRegex(MODULE.Refusal, 'Installation changed during update preflight'):
                MODULE.update(ROOT, self.kit, dry_run=False)
        self.assertTrue(injected)
        self.assertEqual(manifest.read_bytes(), altered)
        manifest.write_bytes(baseline)
        self.assertEqual(self.snapshot(), before)
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard')])
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertIn('Dry-run completed', self.preview())

    def test_genuine_v101_update_keeps_retired_skill_children_superseded(self):
        source = self.predecessor('v10.1.0') / 'codex/skills/doc-create'
        parent = self.home / '.agents/skills/doc-create'
        children = [parent / name for name in ('SKILL.md', 'WORKFLOW.md')]
        self.kit.mkdir(parents=True)
        for child in children:
            asset = source / child.name
            self.record_copy(child, asset, asset.read_bytes())
        self.old_install('codex', 'doc-harness', tag='v10.1.0')
        manifest = self.kit / 'installed.tsv'
        before = MODULE.manifest_rows(manifest)
        self.assertTrue(set(children).isdisjoint(MODULE.effective_entries(before)))
        self.assertEqual(self.inventory()['issues'], [])
        self.assertIn('Dry-run completed', self.preview())
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        rows = MODULE.manifest_rows(manifest)
        self.assertEqual(rows[:len(before)], before)
        self.assertFalse(MODULE.exists(parent))
        self.assertTrue((parent.with_name('pa2s-init') / 'SKILL.md').is_file())
        entries = MODULE.effective_entries(rows)
        self.assertEqual(entries[parent][1], 'retired')
        self.assertTrue(set(children).isdisjoint(entries))
        self.assertEqual(self.inventory()['issues'], [])
        self.assertEqual(MODULE.groups(self.inventory()), [('codex', 'doc-harness')])
        self.assertIn('Dry-run completed', self.preview())

    def test_retired_parent_requires_verified_backup_and_later_directory_copy(self):
        parent = self.home / '.agents/skills/doc-create'
        child = parent / 'SKILL.md'
        backup = self.kit / 'backups/doc-create'
        backup.mkdir(parents=True)
        (backup / child.name).write_text('original')
        previous = ['', 'copy', str(child), '', '', '']
        directory = ['', 'copy', str(parent), '', '', MODULE.item_digest(backup)]
        retired = ['', 'retired', str(parent), '', str(backup), '']
        rows = [previous, directory, retired]
        self.assertNotIn(child, MODULE.effective_entries(rows))
        self.assertIn(child, MODULE.effective_entries([directory, previous, retired]))
        self.assertIn(child, MODULE.effective_entries([*rows, previous]))
        self.assertIn(child, MODULE.effective_entries([previous, retired]))
        parent.mkdir(parents=True)
        self.assertIn(child, MODULE.effective_entries(rows))
        parent.rmdir()
        moved = backup.with_name('moved')
        backup.rename(moved)
        self.assertIn(child, MODULE.effective_entries(rows))
        backup.symlink_to(moved)
        self.assertIn(child, MODULE.effective_entries(rows))
        backup.unlink()
        moved.rename(backup)
        (backup / child.name).write_text('modified')
        self.assertIn(child, MODULE.effective_entries(rows))

    def test_genuine_full_legacy_with_superseded_nested_records(self):
        self.bootstrap_predecessor('all', 'all')
        manifest = self.kit / 'installed.tsv'
        source = self.predecessor()
        original = manifest.read_text()
        children = []
        for name, mode in (('doc-start', 'symlink'), ('doc-end', 'copy')):
            child = self.home / '.agents/skills' / name / 'SKILL.md'
            children.append(child)
            row = ['2025-01-01T00:00:00Z', mode, str(child), str(source / 'codex/skills' / name / 'SKILL.md'), '',
                   'obsolete-digest' if mode == 'copy' else '']
            original = '\t'.join(row) + '\n' + original
        manifest.write_text(original)
        inventory = self.inventory()
        self.assertEqual(inventory['mode'], 'copy')
        self.assertFalse(inventory['source_backed'])
        self.assertEqual(inventory['version'], 'unknown')
        self.assertEqual(set(inventory['dashboard_clients']), set(MODULE.CLIENTS))
        self.assertEqual(inventory['issues'], [])
        rows = MODULE.manifest_rows(manifest)
        active = MODULE.effective_entries(rows)
        for child in children:
            self.assertIn(child, MODULE.read_manifest(manifest))
            self.assertNotIn(child, active)
        self.assertIn('Dry-run completed', self.preview())
        output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--retire-asset', children[0], '--dry-run', expected=1)
        self.assertIn('Explicit retirement requires an omitted', output)
        self.assertEqual(manifest.read_text(), original)
        child = children[0]
        content = child.read_bytes()
        child.write_bytes(content + b'\nlocal change\n')
        self.assertIn(child, MODULE.effective_entries(rows))
        self.assertIn('asset-changed', self.inventory()['issue_codes'])
        self.assertIn('modified or foreign asset', self.preview(expected=1))
        child.write_bytes(content)
        parent = child.parent
        alternate = parent.with_name('temporary-owned-parent')
        parent.rename(alternate)
        self.assertIn(child, MODULE.effective_entries(rows))
        alternate.rename(parent)
        # A later independently recorded descendant remains effective.
        self.record_copy(child, source / 'codex/skills/doc-start/SKILL.md', content)
        self.assertIn(child, MODULE.effective_entries(MODULE.manifest_rows(manifest)))
        # Only a verified copy directory replacement can cover a descendant.
        parent.rename(alternate)
        parent.symlink_to(source / 'codex/skills/doc-start')
        linked = rows + [['2025-01-02T00:00:00Z', 'symlink', str(parent), str(source / 'codex/skills/doc-start'), '', '']]
        self.assertIn(child, MODULE.effective_entries(linked))
        parent.unlink()
        alternate.rename(parent)
        # An older partial receipt can carry an obsolete nested issue. The
        # next verified publication drops that issue, not the raw history.
        receipt = self.kit / MODULE.RECEIPT
        document = {'schema': 1, 'entries': {}, 'dashboard_clients': [], 'unverified': [str(children[1])]}
        self.record_copy(receipt, INVENTORY, json.dumps(document).encode())
        before = MODULE.manifest_rows(manifest)
        with patch.dict(os.environ, self.env):
            MODULE.publish(self.kit, INVENTORY, len(before), '', [], [])
        self.assertEqual(MODULE.manifest_rows(manifest)[:len(before)], before)
        published = json.loads(receipt.read_text())
        self.assertEqual(published['unverified'], [])
        self.assertNotIn(str(children[1]), published['entries'])
        self.assertEqual(set(published['dashboard_clients']), set(MODULE.CLIENTS))

    def test_genuine_additive_doc_subsets_and_partial_published_receipt(self):
        self.old_install('claude', 'doc-harness,dashboard')
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard,doc-harness')])
        self.old_install('codex', 'doc-harness,memory,dashboard')
        expected = [('claude', 'dashboard,doc-harness'), ('codex', 'dashboard,doc-harness,memory')]
        self.assertEqual(MODULE.groups(self.inventory()), expected)
        # Same source, no dashboard: no new dashboard client selection.
        self.old_install('agy', 'memory')
        expected.append(('agy', 'memory'))
        self.assertEqual(MODULE.groups(self.inventory()), expected)
        self.old_install('agy', 'memory', tag='v9.29.0')
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(MODULE.groups(self.inventory()), expected)
        self.assertIn('Dry-run completed', self.preview())
        # The corrected explicit partial publish also preserves the full union.
        self.install('agy', 'memory')
        receipt = json.loads((self.kit / MODULE.RECEIPT).read_text())
        self.assertEqual(receipt['dashboard_clients'], ['claude', 'codex'])
        self.assertEqual(MODULE.groups(self.inventory()), expected)

    def test_genuine_boundary_and_unknown_earlier_explicit_recovery(self):
        self.old_install('claude', 'dashboard', tag='v9.25.1')
        self.assertFalse(self.inventory()['selection_known'])
        # Reuse the same source pathname across genuine tagged versions. The
        # later non-dashboard invocation cannot close the earlier old write.
        legacy_source = self.predecessor('v9.25.1')
        next_source = self.predecessor('v9.26.0')
        shutil.rmtree(legacy_source)
        next_source.rename(legacy_source)
        self.old_install('codex', 'doc-harness,dashboard', tag='v9.25.1')
        # The later complete Codex proof still cannot resolve the older write.
        self.assertFalse(self.inventory()['selection_known'])
        self.assertEqual(self.inventory()['dashboard_clients'], ['codex'])
        self.old_install('agy', 'memory', tag='v9.25.1')
        self.assertFalse(self.inventory()['selection_known'])
        self.assertEqual(self.inventory()['dashboard_clients'], ['codex'])
        self.old_install('agy', 'memory', tag='v9.29.0')
        self.old_install('claude', 'dashboard', tag='v9.29.0')
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(self.inventory()['dashboard_clients'], ['claude', 'codex'])
        output = self.preview(expected=1)
        self.assertIn('Dashboard client selection predates installation provenance', output)
        self.assertIn('--clients CHOOSE_CLIENTS --features dashboard --yes --dry-run', output)
        self.run_command('sh', ROOT / 'get.sh', '--clients', 'claude', '--features', 'dashboard', '--yes')
        receipt = json.loads((self.kit / MODULE.RECEIPT).read_text())
        self.assertEqual(receipt['dashboard_clients'], ['claude', 'codex'])
        self.assertFalse(receipt['dashboard_history']['unresolved'])
        self.assertIn('Dry-run completed', self.preview())
        self.install('agy', 'memory')
        self.assertTrue(self.inventory()['selection_known'])
        self.assertEqual(self.inventory()['dashboard_clients'], ['claude', 'codex'])
        manifest = self.kit / 'installed.tsv'
        original = manifest.read_text()
        manifest.write_text(original.replace('T', 'X', 1))
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('conflicts with install manifest', self.inventory()['issues'][0])
        manifest.write_text(original)

    def test_genuine_v926_complete_and_incomplete_selection_evidence(self):
        self.bootstrap_predecessor('codex', 'doc-harness,dashboard', tag='v9.26.0')
        self.assertEqual(MODULE.groups(self.inventory()), [('codex', 'dashboard,doc-harness')])
        manifest = self.kit / 'installed.tsv'
        original = manifest.read_text()
        lines = original.splitlines(keepends=True)
        for omitted in ('doc-keywords.py', 'codex-agent-roster.py', 'env-migrate.py'):
            with self.subTest(omitted=omitted):
                manifest.write_text(''.join(line for line in lines if line.split('\t')[2] != str(self.kit / omitted)))
                self.assertFalse(self.inventory()['selection_known'])
        manifest.write_text(original)
        hidden = self.kit / 'agy-agent-roster.py'
        hidden.write_text('unrecorded possible prior asset')
        self.assertFalse(self.inventory()['selection_known'])
        hidden.unlink()
        self.assertTrue(self.inventory()['selection_known'])
        # A controlled manifest row with a new verified digest for changed
        # dashboard content must still fail historical layout recognition.
        app = self.kit / 'dashboard_app'
        changed = app / 'server.py'
        content = changed.read_bytes()
        changed.write_bytes(content + b'\n# unrelated fixture content\n')
        rows = MODULE.manifest_rows(manifest)
        for row in rows:
            if Path(row[2]) == app:
                row[5] = MODULE.item_digest(app)
        manifest.write_text(''.join('\t'.join(row) + '\n' for row in rows))
        self.assertTrue(MODULE.unchanged(app, MODULE.read_manifest(manifest)[app]))
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        changed.write_bytes(content)
        manifest.write_text(original)
        self.assertIn('Dry-run completed', self.preview())

    def test_genuine_v929_partial_dashboard_receipt_preserving_update(self):
        self.bootstrap_predecessor('claude', 'dashboard', tag='v9.29.0')
        receipt = self.kit / MODULE.RECEIPT
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(json.loads(receipt.read_text())['dashboard_clients'], ['claude'])
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard')])
        self.assertIn('Dry-run completed', self.preview())
        self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes')
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard')])
        self.assertIn('Dry-run completed', self.preview())

    def test_genuine_p0_receipt_keeps_an_unknown_older_dashboard_selection(self):
        previous = '64b636b7338e83ba77ef1e4d1c6168a4f5e75c7b'
        self.old_install('claude', 'dashboard')
        self.assertFalse(self.inventory()['selection_known'])
        self.old_install('codex', 'dashboard', tag=previous)
        self.old_install('agy', 'memory', tag=previous)
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(self.inventory()['dashboard_clients'], ['codex'])
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        self.run_command('sh', ROOT / 'get.sh', '--clients', 'claude,codex', '--features', 'dashboard', '--yes')
        self.assertEqual(self.inventory()['dashboard_clients'], ['claude', 'codex'])
        self.assertIn('Dry-run completed', self.preview())

    def test_genuine_p0_receipt_closing_and_binding(self):
        previous = '64b636b7338e83ba77ef1e4d1c6168a4f5e75c7b'
        self.old_install('codex,agy', 'dashboard', tag=previous)
        self.old_install('claude', 'memory', tag=previous)
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(self.inventory()['dashboard_clients'], ['agy', 'codex'])
        self.assertTrue(self.inventory()['selection_known'])
        self.assertIn('Dry-run completed', self.preview())
        receipt = self.kit / MODULE.RECEIPT
        original_receipt = receipt.read_bytes()
        manifest = self.kit / 'installed.tsv'
        original_manifest = manifest.read_bytes()
        rows = MODULE.manifest_rows(manifest)

        def write_rows(entries):
            manifest.write_text(''.join('\t'.join(row) + '\n' for row in entries))

        # All are actual owned asset digests. Break only one earlier closure
        # or publication row while leaving the later owned receipt intact.
        for name in ('env-migrate.py', 'pa2s', 'install_inventory.py', MODULE.RECEIPT):
            with self.subTest(omitted=name):
                index = next(i for i, row in enumerate(rows) if Path(row[2]) == self.kit / name)
                write_rows(rows[:index] + rows[index + 1:])
                self.assertTrue(MODULE.receipt_owned(self.kit))
                self.assertFalse(self.inventory()['selection_known'])
                self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        manifest.write_bytes(original_manifest)

        # Change a historical closure fingerprint, retaining a genuine later
        # active file and its current receipt. The earlier layout is unproven.
        for name in ('env-migrate.py', 'pa2s', 'install_inventory.py'):
            with self.subTest(altered=name):
                altered = [row.copy() for row in rows]
                first = next(row for row in altered if Path(row[2]) == self.kit / name)
                first[5] = 'a' * 64
                write_rows(altered)
                self.assertFalse(self.inventory()['selection_known'])
        manifest.write_bytes(original_manifest)
        app = self.kit / 'dashboard_app'
        changed = app / 'server.py'
        original_mode = changed.stat().st_mode & 0o777
        changed.chmod(original_mode ^ 0o100)
        altered = [row.copy() for row in rows]
        app_row = next(row for row in altered if Path(row[2]) == app)
        app_row[5] = MODULE.item_digest(app)
        write_rows(altered)
        self.assertTrue(MODULE.unchanged(app, app_row))
        self.assertFalse(self.inventory()['selection_known'])
        changed.chmod(original_mode)
        manifest.write_bytes(original_manifest)

        # An owned, structurally valid but conflicting receipt cannot bind
        # this selection. The correct historical receipt remains untouched.
        document = json.loads(original_receipt)
        document['entries'][str(self.kit / 'dashboard')]['record'][5] = 'a' * 64
        receipt.write_text(json.dumps(document))
        MODULE.append_record(self.kit, 'copy', receipt, INVENTORY, MODULE.item_digest(receipt))
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertFalse(self.inventory()['selection_known'])
        receipt.write_bytes(original_receipt)
        manifest.write_bytes(original_manifest)
        receipt.unlink()
        self.assertFalse(self.inventory()['selection_known'])
        receipt.write_bytes(original_receipt)
        receipt.chmod(0o600)
        self.assertIn('Dry-run completed', self.preview())

    def test_genuine_p0_interrupted_receipt_does_not_borrow_later_publication(self):
        previous = '64b636b7338e83ba77ef1e4d1c6168a4f5e75c7b'
        self.old_install('claude', 'dashboard', tag=previous)
        receipt = self.kit / MODULE.RECEIPT
        committed = receipt.read_bytes()
        self.old_install('codex', 'dashboard', tag=previous)
        self.assertEqual(self.inventory()['dashboard_clients'], ['claude', 'codex'])
        self.assertTrue(self.inventory()['selection_known'])
        # Reproduce the actual append-before-replace interruption: the new
        # receipt row and installed writes exist, but the old file survives.
        receipt.write_bytes(committed)
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        self.old_install('agy', 'memory', tag=previous)
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(json.loads(receipt.read_text())['dashboard_clients'], ['claude'])
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        self.old_install('all', 'dashboard', tag=previous)
        self.assertTrue(self.inventory()['selection_known'])
        self.assertEqual(set(self.inventory()['dashboard_clients']), set(MODULE.CLIENTS))

    def test_genuine_p0_aborted_closing_cannot_borrow_later_receipt(self):
        previous = '64b636b7338e83ba77ef1e4d1c6168a4f5e75c7b'
        foreign = self.kit / 'env-migrate.py'
        foreign.parent.mkdir(parents=True)
        foreign.write_text('foreign closing helper')
        backup = Path(str(foreign) + '.bak')
        backup.write_text('existing backup')
        output = self.run_command('bash', self.predecessor(previous) / 'install.sh', '--environment', 'claude',
                                  '--features', 'dashboard', '--mode', 'copy', '--on-exist', 'backup',
                                  '--yes', expected=1)
        self.assertIn('Cannot back up ' + str(foreign), output)
        self.assertEqual(foreign.read_text(), 'foreign closing helper')
        self.assertEqual(backup.read_text(), 'existing backup')
        self.assertFalse((self.kit / MODULE.RECEIPT).exists())
        foreign.unlink()
        backup.unlink()
        self.old_install('agy', 'memory', tag=previous)
        self.old_install('codex', 'dashboard', tag=previous)
        self.assertTrue(MODULE.receipt_owned(self.kit))
        self.assertEqual(self.inventory()['dashboard_clients'], ['codex'])
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))

    def test_genuine_opencode_agy_doc_and_all_memory_proof(self):
        self.old_install('opencode,agy', 'doc-harness,dashboard')
        self.assertEqual(self.inventory()['dashboard_clients'], ['agy', 'opencode'])
        self.assertTrue(self.inventory()['selection_known'])
        self.old_install('all', 'memory')
        self.assertEqual(self.inventory()['dashboard_clients'], ['agy', 'opencode'])
        self.old_install('all', 'memory,dashboard')
        self.assertEqual(set(self.inventory()['dashboard_clients']), set(MODULE.CLIENTS))
        self.assertTrue(self.inventory()['selection_known'])

    def test_genuine_board_skip_ambiguity_and_all_client_positive_proof(self):
        # These two actual old installer invocations record identical writes.
        # The second selected agy, but its already-present board skill is skipped.
        foreign = self.home / '.gemini/config/skills/board'
        shutil.copytree(self.predecessor() / 'shared/skills/board', foreign)
        self.old_install('claude', 'board,dashboard')
        manifest = self.kit / 'installed.tsv'
        def shape():
            return [row[1:] for row in MODULE.manifest_rows(manifest)]
        first = shape()
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        # Fresh profile, same source and same foreign existing skill.
        shutil.rmtree(self.home)
        self.bin.mkdir(parents=True)
        shutil.copytree(self.predecessor() / 'shared/skills/board', foreign)
        self.old_install('claude,agy', 'board,dashboard', policy='skip')
        self.assertEqual(shape(), first)
        self.assertFalse(self.inventory()['selection_known'])
        self.old_install('all', 'board,dashboard')
        self.assertEqual(set(self.inventory()['dashboard_clients']), set(MODULE.CLIENTS))
        self.assertTrue(self.inventory()['selection_known'])
        # A genuine local edit to an actual selected asset must still refuse.
        self.assertIn('Dry-run completed', self.preview())
        (foreign / 'SKILL.md').write_text('local edit')
        self.assertIn('modified or foreign asset', self.preview(expected=1))

    def test_genuine_skipped_closing_cannot_be_borrowed_by_dashboard_only(self):
        for feature, clients in (('doc-harness', 'claude'), ('board', 'all'), ('memory', 'all')):
            with self.subTest(feature=feature):
                # A non-dashboard install owns the closing asset. A fresh
                # universal feature under skip writes its selected block but
                # cannot write its already-existing closing row.
                shutil.rmtree(self.home)
                self.bin.mkdir(parents=True)
                initial = 'memory' if feature == 'doc-harness' else 'shortcuts'
                self.old_install('agy' if initial == 'memory' else 'claude', initial)
                manifest = self.kit / 'installed.tsv'
                start = len(MODULE.manifest_rows(manifest))
                output = self.old_install(clients, feature, policy='skip')
                selected = MODULE.manifest_rows(manifest)[start:]
                self.assertIn('env-migrate.py (exists)', output)
                self.assertFalse(any(Path(row[2]).name == 'env-migrate.py' for row in selected))
                middle = len(MODULE.manifest_rows(manifest))
                self.old_install('codex', 'dashboard')
                self.assertEqual([Path(row[2]).name for row in MODULE.manifest_rows(manifest)[middle:]],
                                 ['dashboard', 'dashboard_app', 'env-migrate.py'])
                report = self.inventory()
                self.assertFalse(report['selection_known'])
                self.assertEqual(report['dashboard_clients'], [])
                self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))

    def test_genuine_preboundary_doc_only_cannot_supply_newer_dashboard_selection(self):
        self.old_install('claude', 'doc-harness', tag='v9.25.1')
        manifest = self.kit / 'installed.tsv'
        self.assertFalse(any(Path(row[2]).name == 'env-migrate.py' for row in MODULE.manifest_rows(manifest)))
        previous = self.predecessor('v9.25.1')
        following = self.predecessor('v9.26.0')
        shutil.rmtree(previous)
        following.rename(previous)
        self.old_install('codex', 'dashboard', tag='v9.25.1')
        self.assertEqual(self.inventory()['dashboard_clients'], [])
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))

    def test_genuine_aborted_doc_memory_cannot_borrow_dashboard_closing(self):
        foreign = self.home / '.claude/commands/ai-new.md'
        foreign.parent.mkdir(parents=True)
        foreign.write_text('foreign command')
        backup = foreign.with_suffix('.md.bak')
        backup.write_text('existing backup')
        output = self.run_command('bash', self.predecessor() / 'install.sh', '--environment', 'claude',
                                  '--features', 'doc-harness,memory', '--mode', 'copy', '--on-exist', 'backup',
                                  '--yes', expected=1)
        self.assertIn('Cannot back up ' + str(foreign), output)
        manifest = self.kit / 'installed.tsv'
        partial = MODULE.manifest_rows(manifest)
        self.assertEqual([Path(row[2]).name for row in partial[-4:]], ['recall', 'session_scan.py', 'memory', 'recall'])
        self.assertFalse(any(Path(row[2]).name == 'env-migrate.py' for row in partial))
        self.old_install('codex', 'dashboard')
        report = self.inventory()
        self.assertEqual(report['dashboard_clients'], [])
        self.assertFalse(report['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        self.assertEqual(foreign.read_text(), 'foreign command')
        self.assertEqual(backup.read_text(), 'existing backup')

    def test_genuine_complete_intermediate_blocks_and_controlled_partial_rows(self):
        self.old_install('claude,codex', 'doc-harness,router,reread,verification-warnings,supervision,memory,board,dashboard')
        report = self.inventory()
        self.assertEqual(report['dashboard_clients'], ['claude', 'codex'])
        self.assertTrue(report['selection_known'])
        manifest = self.kit / 'installed.tsv'
        original = manifest.read_text()
        rows = MODULE.manifest_rows(manifest)
        # Controlled omissions from an actual complete selected batch: shared
        # memory only, partial client memory, and shared board without skills.
        memory_markers = {self.home / '.claude/skills/recall', self.home / '.claude/commands/ai-new.md',
                          self.home / '.claude/commands/ai-resume.md', self.home / '.agents/skills/recall',
                          self.home / '.agents/skills/ai-new', self.home / '.agents/skills/ai-resume'}
        board_markers = {self.home / '.claude/skills/board', self.home / '.agents/skills/board'}
        for omitted in (memory_markers, memory_markers - {self.home / '.claude/skills/recall'}, board_markers):
            with self.subTest(omitted=sorted(map(str, omitted))):
                manifest.write_text(''.join('\t'.join(row) + '\n' for row in rows if Path(row[2]) not in omitted))
                self.assertFalse(self.inventory()['selection_known'])
                self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        # An unrecognized row between the actual doc block and dashboard must
        # also invalidate the proof even if every known selected marker exists.
        dashboard_index = next(i for i, row in enumerate(rows) if Path(row[2]) == self.kit / 'dashboard')
        extra = rows[0].copy()
        extra[2] = str(self.kit / 'unrecognized-migration-fixture')
        manifest.write_text(''.join('\t'.join(row) + '\n' for row in [*rows[:dashboard_index], extra, *rows[dashboard_index:]]))
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        manifest.write_text(original)
        self.assertEqual(self.inventory()['dashboard_clients'], ['claude', 'codex'])
        self.assertTrue(self.inventory()['selection_known'])

    def test_genuine_complete_standalone_board_and_supervision_fallback_blocks(self):
        self.old_install('claude', 'doc-harness,supervision,board,dashboard', tag='v9.26.0')
        self.assertEqual(self.inventory()['dashboard_clients'], ['claude'])
        self.assertTrue(self.inventory()['selection_known'])
        shutil.rmtree(self.home)
        self.bin.mkdir(parents=True)
        self.old_install('opencode,agy', 'doc-harness,memory,board,dashboard')
        self.assertEqual(self.inventory()['dashboard_clients'], ['agy', 'opencode'])
        self.assertTrue(self.inventory()['selection_known'])

    def test_genuine_controlled_retained_brand_and_path_migration_refresh_rows(self):
        self.old_install('claude', 'doc-harness,dashboard')
        manifest = self.kit / 'installed.tsv'
        before = MODULE.manifest_rows(manifest)
        self.assertEqual(self.inventory()['dashboard_clients'], ['claude'])
        self.old_install('agy', 'memory')
        after = MODULE.manifest_rows(manifest)
        tail = after[len(before):]
        pair = [row for row in before if Path(row[2]) in (self.kit / 'dashboard', self.kit / 'dashboard_app')]
        helper = next(row for row in before if Path(row[2]) == self.kit / 'doc-check.py')
        # Controlled record variants reproduce the append-order distinction:
        # retained-brand writes follow a selected closing, and path migration
        # can append individually refreshed previous assets. All the rows use
        # identities emitted by the actual old installer. The later memory
        # invocation is also genuine and cannot close either refresh.
        for label, refreshed in (('retained-brand', pair), ('path-migration', [helper, *pair])):
            with self.subTest(refresh=label):
                manifest.write_text(''.join('\t'.join(row) + '\n' for row in [*before, *refreshed, *tail]))
                report = self.inventory()
                self.assertEqual(report['dashboard_clients'], ['claude'])
                self.assertFalse(report['selection_known'])
                self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        manifest.write_text(''.join('\t'.join(row) + '\n' for row in after))
        self.assertTrue(self.inventory()['selection_known'])

    def test_genuine_dashboard_shortcuts_and_legacy_migration_refusal(self):
        self.old_install('claude,agy', 'shortcuts,dashboard')
        self.assertFalse(self.inventory()['selection_known'])
        self.assertIn('CHOOSE_CLIENTS', self.preview(expected=1))
        journal = self.home / '.config/.pa2s-migration'
        journal.mkdir()
        self.assertIn('Pending PA²S directory migration journal', self.preview(expected=1))
        journal.rmdir()
        legacy = self.home / '.config/mrcall-ai-kit'
        self.kit.rename(legacy)
        self.assertIn('legacy root', self.preview(expected=1))



if __name__ == '__main__':
    unittest.main()
