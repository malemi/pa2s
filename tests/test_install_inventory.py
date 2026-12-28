import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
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
        self.kit = self.home / '.config/pa2s'
        self.env = {**os.environ, 'HOME': str(self.home), 'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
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

    def inventory(self):
        return MODULE.observe(self.home, self.kit)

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
        self.assertFalse((self.home / '.claude/skills/board').exists())
        self.assertFalse((self.kit / 'memory.on').exists())
        protected = self.home / '.agents/skills/ai-new/SKILL.md'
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

    def test_shadowing_and_unavailable_durable_path_use_canonical_fallback(self):
        earlier = self.home / 'other-bin'
        earlier.mkdir()
        foreign = earlier / 'pa2s'
        foreign.write_text('#!/bin/sh\necho unrelated\n')
        foreign.chmod(0o755)
        shadowed = {**self.env, 'PATH': f'{earlier}{os.pathsep}{self.env["PATH"]}'}
        output = self.install('codex', 'memory', env=shadowed)
        self.assertIn('an earlier PATH command shadows the launcher', output)
        self.assertIn(str(self.kit / 'pa2s'), output)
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
        self.install('claude', 'dashboard')
        receipt.unlink()
        manifest.write_text(''.join(line for line in manifest.read_text().splitlines(keepends=True)
                                    if line.split('\t')[2] != str(receipt)))
        # Current dashboard skills establish client selection without metadata.
        self.assertEqual(MODULE.groups(self.inventory()), [('claude', 'dashboard'), ('codex', 'memory')])
        # Simulate the older global-only dashboard install: no skill and no
        # receipt means there is no evidence for the selected dashboard client.
        legacy_skill = self.home / '.claude/skills/dashboard'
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


if __name__ == '__main__':
    unittest.main()
