import importlib.util
import json
import os
from pathlib import Path
import subprocess
import shutil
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

    def preview(self, expected=0):
        before = self.snapshot()
        output = self.run_command('sh', ROOT / 'get.sh', '--preserve-installed', '--yes', '--dry-run', expected=expected)
        self.assertEqual(self.snapshot(), before)
        return output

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

    def test_genuine_full_legacy_with_superseded_nested_records(self):
        self.old_install('all', 'all')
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
        self.old_install('codex', 'doc-harness,dashboard', tag='v9.26.0')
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
        self.assertIn('Dry-run completed', self.preview())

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
