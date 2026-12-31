import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Ends a command that hangs. An install starts a process or more for every asset, and takes a minute on a busy machine.
COMMAND_LIMIT = 600


class BoardDashboardInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.env = os.environ.copy()
        self.env['HOME'] = str(self.home)
        self.env['XDG_STATE_HOME'] = str(self.home / '.local/state')
        self.env.pop('PYTHONDONTWRITEBYTECODE', None)
        for key in (
            'PA2S_BOARD_HOME', 'PA2S_HOME', 'PA2S_MEMORY_HOME', 'PA2S_DASHBOARD_HOME',
            'MRCALL_KIT_BOARD_HOME', 'MRCALL_KIT_MEMORY_HOME', 'MRCALL_KIT_DASHBOARD_HOME',
            'MRCALL_KIT_HOME', 'MRCALL_SUPERVISION_LEDGER', 'PA2S_SUPERVISION_LEDGER',
        ):
            self.env.pop(key, None)

    def _clean_runtime_env(self, extra=None):
        env = {k: v for k, v in self.env.items() if k not in ('CLAUDECODE', 'OPENCODE', 'OPENCODE_BIN_PATH')}
        if extra:
            env.update(extra)
        return env

    def _run_install(self, *, environment='all', features='doc-harness,memory', mode='copy', dry_run=False):
        cmd = [
            'bash', str(ROOT / 'install.sh'),
            '--environment', environment,
            '--features', features,
            '--mode', mode,
            '--on-exist', 'backup',
            '--yes',
        ]
        if dry_run:
            cmd.append('--dry-run')
        return subprocess.run(cmd, cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=COMMAND_LIMIT)

    def test_help_and_default_excludes_board_and_dashboard_including_dry_run(self):
        inst_help = subprocess.run(['bash', str(ROOT / 'install.sh'), '--help'], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(inst_help.returncode, 0)
        self.assertIn('board', inst_help.stdout)
        self.assertIn('dashboard', inst_help.stdout)

        get_help = subprocess.run(['sh', str(ROOT / 'get.sh'), '--help'], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(get_help.returncode, 0)
        self.assertIn('(default: doc-harness,memory)', get_help.stdout)

        # Dry-run writes nothing to HOME
        dry = self._run_install(environment='all', features='doc-harness,board,dashboard', dry_run=True)
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

        res = self._run_install(environment='all', features='doc-harness,memory')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        kit = self.home / '.config/pa2s'
        self.assertFalse((kit / 'board').exists())
        self.assertFalse((kit / 'board_app').exists())
        self.assertFalse((kit / 'dashboard').exists())
        self.assertFalse((kit / 'dashboard_app').exists())
        for runtime in ('.claude', '.agents', '.config/opencode', '.gemini/config'):
            self.assertFalse((self.home / runtime / 'skills/pa2s-dashboard').exists())
        for skill_dir in (
            self.home / '.claude/skills/pa2s-board',
            self.home / '.agents/skills/pa2s-board',
            self.home / '.config/opencode/skills/pa2s-board',
        ):
            self.assertFalse(skill_dir.exists())
        self.assertFalse((self.home / '.local/state/pa2s').exists())

        # Negative checks when board/dashboard are absent
        clean_env = self._clean_runtime_env()
        hlp = subprocess.run(['bash', str(kit / 'ai-help.sh'), 'all'], env=clean_env, capture_output=True, text=True)
        self.assertEqual(hlp.returncode, 0)
        self.assertNotIn('Shared board:', hlp.stdout)
        self.assertNotIn('Local dashboard:', hlp.stdout)
        tut_b = subprocess.run(['bash', str(kit / 'ai-tutorial.sh'), 'board'], env=clean_env, capture_output=True, text=True)
        self.assertIn("Section 'board' is not installed", tut_b.stdout)
        tut_d = subprocess.run(['bash', str(kit / 'ai-tutorial.sh'), 'dashboard'], env=clean_env, capture_output=True, text=True)
        self.assertIn("Section 'dashboard' is not installed", tut_d.stdout)

    def test_opt_in_board_install_copy_and_symlink_and_get_sh_local_repo(self):
        # Test symlink mode install, CLI use, ai-tutorial, ai-help, and uninstall
        res = self._run_install(environment='all', features='doc-harness,board', mode='symlink')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        kit = self.home / '.config/pa2s'
        self.assertTrue((kit / 'board').is_symlink())
        self.assertTrue((kit / 'board_app').is_symlink())
        skills = [self.home / runtime / 'skills/pa2s-board' for runtime in ('.claude', '.agents', '.config/opencode', '.gemini/config')]
        for skill in skills:
            self.assertTrue(skill.is_symlink(), skill)
        self.assertFalse((kit / 'dashboard').exists())
        for runtime in ('.claude', '.agents', '.config/opencode', '.gemini/config'):
            self.assertFalse((self.home / runtime / 'skills/pa2s-dashboard').exists())
        self.assertFalse((self.home / '.local/state/pa2s').exists())

        clean_env = self._clean_runtime_env()
        tut_b = subprocess.run(['bash', str(kit / 'ai-tutorial.sh'), 'board'], env=clean_env, capture_output=True, text=True)
        self.assertIn('Shared coordination board', tut_b.stdout)
        hlp = subprocess.run(['bash', str(kit / 'ai-help.sh'), 'all'], env=clean_env, capture_output=True, text=True)
        self.assertIn('Shared board: installed', hlp.stdout)
        self.assertNotIn('Local dashboard:', hlp.stdout)

        # Uninstall symlink mode cleanly
        uninst = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--yes'], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(uninst.returncode, 0, uninst.stdout + uninst.stderr)
        self.assertFalse((kit / 'board').exists())
        for skill in skills:
            self.assertFalse(skill.exists() or skill.is_symlink(), skill)

        # get.sh default and explicit board,dashboard against local tarball
        tar_path = Path(self.tmp.name) / 'pa2s.tar.gz'
        # The tracked files as they are in this checkout and, as in a published archive, no git history.
        tracked = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z'], check=True, capture_output=True, text=True).stdout
        with tarfile.open(tar_path, 'w:gz', compresslevel=1) as archive:
            for name in tracked.split('\0'):
                if name and os.path.lexists(ROOT / name):
                    archive.add(ROOT / name, 'src/' + name)
        get_env = self._clean_runtime_env({'PA2S_ARCHIVE_URL': tar_path.as_uri()})
        # What a default bootstrap would install, from its own plan; test_get_install.sh runs a real one from an archive.
        g_def = subprocess.run(['sh', str(ROOT / 'get.sh'), '--clients', 'codex', '--no-activate-memory', '--yes', '--dry-run'], env=get_env, capture_output=True, text=True, timeout=COMMAND_LIMIT)
        self.assertEqual(g_def.returncode, 0, g_def.stdout + g_def.stderr)
        self.assertIn(f'{kit}/recall\n', g_def.stdout)
        for name in ('board', 'dashboard'):
            self.assertNotIn(f'{kit}/{name}', g_def.stdout)

        g_opt = subprocess.run(['sh', str(ROOT / 'get.sh'), '--clients', 'codex', '--features', 'doc-harness,memory,board,dashboard', '--no-activate-memory', '--yes'], env=get_env, capture_output=True, text=True, timeout=COMMAND_LIMIT)
        self.assertEqual(g_opt.returncode, 0, g_opt.stdout + g_opt.stderr)
        self.assertTrue((kit / 'board').is_file())
        self.assertTrue((kit / 'dashboard').is_file())
        self.assertTrue((self.home / '.agents/skills/pa2s-board/SKILL.md').is_file())
        self.assertTrue((self.home / '.agents/skills/pa2s-dashboard/SKILL.md').is_file())
        for runtime in ('.claude', '.config/opencode', '.gemini/config'):
            self.assertFalse((self.home / runtime / 'skills/pa2s-dashboard').exists())

    def test_dashboard_and_memory_skill_update_from_launcher_bearing_archive(self):
        # The reviewed P0 installer already records dashboard client selections,
        # before the optional dashboard skill and OpenCode recall skill existed.
        previous = '64b636b7338e83ba77ef1e4d1c6168a4f5e75c7b'
        base = Path(self.tmp.name)
        earlier = base / 'earlier.tar.gz'
        subprocess.run(['git', 'archive', '--format=tar.gz', '--prefix=earlier/',
                        '-o', str(earlier), previous], cwd=ROOT, check=True)
        candidate = base / 'candidate.tar.gz'
        names = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
        with tarfile.open(candidate, 'w:gz', compresslevel=1) as archive:
            for name in names:
                if name and os.path.lexists(ROOT / name):
                    archive.add(ROOT / name, 'candidate/' + name, recursive=False)
        env = self._clean_runtime_env({
            'CLAUDE_CONFIG_DIR': str(self.home / '.claude'), 'CODEX_HOME': str(self.home / '.codex'),
            'XDG_DATA_HOME': str(self.home / '.local/share'), 'XDG_CONFIG_HOME': str(self.home / '.config'),
            'PYTHONDONTWRITEBYTECODE': '1',
        })
        for name in ('PA2S_SOURCE_DIR', 'CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID',
                     'ANTIGRAVITY_CONVERSATION_ID', 'ANTIGRAVITY_ROOT_CONVERSATION_ID'):
            env.pop(name, None)

        def run(*command, archive=None, cwd=ROOT):
            command_env = dict(env)
            if archive is not None:
                command_env['PA2S_ARCHIVE_URL'] = archive.as_uri()
            result = subprocess.run([str(x) for x in command], cwd=cwd,
                                    env=command_env, capture_output=True, text=True, timeout=COMMAND_LIMIT)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        bootstrap = ('sh', ROOT / 'get.sh')
        run(*bootstrap, '--clients', 'codex,agy', '--features', 'dashboard', '--yes', archive=earlier)
        run(*bootstrap, '--clients', 'claude,opencode', '--features', 'doc-harness,memory,board', '--yes', archive=earlier)
        kit = self.home / '.config/pa2s'
        self.assertTrue((kit / 'pa2s').is_file())
        previous_selection = json.loads(run(sys.executable, kit / 'install_inventory.py', 'observe'))
        self.assertEqual(previous_selection['dashboard_clients'], ['agy', 'codex'])
        self.assertFalse((self.home / '.agents/skills/dashboard').exists())
        self.assertFalse((self.home / '.config/opencode/skills/recall').exists())
        self.assertFalse((self.home / '.local/state/pa2s').exists())
        manifest = kit / 'installed.tsv'
        before = manifest.read_bytes()
        run(*bootstrap, '--preserve-installed', '--yes', '--dry-run', archive=candidate)
        self.assertEqual(manifest.read_bytes(), before)
        self.assertFalse((self.home / '.agents/skills/dashboard').exists())
        run(*bootstrap, '--preserve-installed', '--yes', archive=candidate)
        current = json.loads(run(sys.executable, kit / 'install_inventory.py', 'observe'))
        self.assertTrue(current['selection_known'])
        self.assertEqual(current['dashboard_clients'], ['agy', 'codex'])
        self.assertEqual(current['pairs'], {
            'claude': ['board', 'doc-harness', 'memory'], 'opencode': ['board', 'doc-harness', 'memory'],
            'codex': ['dashboard'], 'agy': ['dashboard'],
        })
        selected = (self.home / '.agents/skills/pa2s-dashboard', self.home / '.gemini/config/skills/pa2s-dashboard')
        for skill in selected:
            text = (skill / 'SKILL.md').read_text()
            self.assertEqual(text, (ROOT / 'shared/skills/dashboard/SKILL.md').read_text())
            self.assertIn('Never run either token-printing command from the coding session', text)
            self.assertIn('own ordinary terminal', text)
        for runtime in ('.claude', '.config/opencode'):
            self.assertFalse((self.home / runtime / 'skills/pa2s-dashboard').exists())
        oc_recall = self.home / '.config/opencode/skills/pa2s-recall/SKILL.md'
        self.assertEqual(oc_recall.read_bytes(), (ROOT / 'opencode/skills/recall/SKILL.md').read_bytes())
        self.assertFalse((self.home / '.agents/skills/pa2s-recall').exists())
        self.assertFalse((self.home / '.gemini/config/skills/pa2s-recall').exists())
        self.assertFalse((kit / 'memory.on').exists())
        self.assertFalse((self.home / '.codex/hooks.json').exists())
        self.assertFalse((self.home / '.gemini/config/hooks.json').exists())
        self.assertFalse((self.home / '.config/opencode/plugins/pa2s-memory.ts').exists())
        self.assertFalse((self.home / '.claude/settings.json').exists())
        self.assertFalse((self.home / '.local/state/pa2s').exists())

        # Current skills prove positive client selections, but removing every
        # P0 receipt and publication row loses evidence of other possible
        # historical dashboard clients that had no skill of their own.
        receipt = kit / 'installation.json'
        receipt_bytes, manifest_bytes = receipt.read_bytes(), manifest.read_bytes()
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
        receipt.unlink()
        manifest.write_bytes(b''.join(line for line in manifest_bytes.splitlines(keepends=True)
                                     if line.split(b'\t')[2] != os.fsencode(receipt)))
        inferred = json.loads(run(sys.executable, kit / 'install_inventory.py', 'observe'))
        self.assertFalse(inferred['selection_known'])
        self.assertEqual(inferred['issue_codes'], ['dashboard-selection-unknown'])
        self.assertEqual(inferred['pairs'], current['pairs'])
        self.assertEqual(inferred['dashboard_clients'], current['dashboard_clients'])
        receipt.write_bytes(receipt_bytes)
        receipt.chmod(0o600)
        manifest.write_bytes(manifest_bytes)
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
        self.assertEqual(receipt.read_bytes(), receipt_bytes)
        self.assertEqual(manifest.read_bytes(), manifest_bytes)
        restored = json.loads(run(sys.executable, kit / 'install_inventory.py', 'observe'))
        self.assertTrue(restored['selection_known'])
        self.assertEqual(restored['pairs'], current['pairs'])
        self.assertEqual(restored['dashboard_clients'], current['dashboard_clients'])

        # Actual installed read paths: no dashboard start, token or state
        # initialization. Board status accepts both JSON flag spellings.
        status = json.loads(run(kit / 'dashboard', '--json', 'status'))
        self.assertFalse(status['running'])
        self.assertNotIn('token', status)
        project = base / 'fixture-project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        left = json.loads(run(kit / 'board', '--project', project, '--json', 'status'))
        right = json.loads(run(kit / 'board', '--project', project, 'status', '--json'))
        self.assertEqual(left, right)
        json.loads(run(kit / 'board', '--project', project, '--json', 'presence', 'list', '--runtime-filter', 'muse'))
        self.assertFalse((self.home / '.local/state/pa2s').exists())
        help_text = run(sys.executable, kit / 'recall', '--help')
        self.assertIn('resume', help_text)
        self.assertIn('search', help_text)
        for runtime in ('.claude', '.config/opencode'):
            entry = self.home / runtime / 'commands/pa2s-save.md'
            self.assertIn('===PA2S-CHECKPOINT-BEGIN===', entry.read_text())
            self.assertTrue((self.home / runtime / 'commands/pa2s-resume.md').is_file())
            tutorial = (self.home / runtime / 'skills/pa2s-tutorial/TUTORIAL.md').read_text()
            self.assertIn('Open the PA²S dashboard.', tutorial)
            self.assertIn('own ordinary terminal', tutorial)
        text = run('bash', kit / 'ai-tutorial.sh', 'dashboard')
        self.assertIn('Open the PA²S dashboard.', text)
        self.assertIn('never run the', text)

        # A local invented transcript exercises the installed memory CLI, not a
        # native model. It carries a complete valid hand-off for this project.
        sessions = self.home / '.claude/projects/fixture-project'
        sessions.mkdir(parents=True)
        session_id = '11111111-2222-4333-8444-555555555555'
        checkpoint = ('===PA2S-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: Fixture goal\n'
                      '- Constraints: Keep fixture\n- Decided: Fixture decision\n- Rejected: None\n'
                      '- State: Ready\n- Next: Fixture next action\n- Ask: None\n===PA2S-CHECKPOINT-END===')
        records = [
            {'type': 'user', 'uuid': 'fixture-user', 'sessionId': session_id,
             'timestamp': '2026-01-01T00:00:00Z', 'cwd': str(project), 'entrypoint': 'cli',
             'origin': {'kind': 'human'}, 'promptSource': 'typed', 'turnOrigin': True,
             'turnPosition': {'turnIndex': 0}, 'message': {'role': 'user', 'content': '/pa2s-save'}},
            {'type': 'assistant', 'uuid': 'fixture-assistant', 'sessionId': session_id,
             'timestamp': '2026-01-01T00:00:01Z', 'message': {'role': 'assistant', 'model': 'fixture',
              'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': checkpoint}]}},
        ]
        (sessions / f'{session_id}.jsonl').write_text(''.join(json.dumps(record) + '\n' for record in records))
        candidates = json.loads(run(sys.executable, kit / 'recall', 'resume', '--candidates', '--json', cwd=project))
        selected_record = next(row for row in candidates['candidates'] if row['session_id'] == session_id)
        self.assertTrue(selected_record['has_checkpoint'])
        self.assertIn('Fixture next action', json.dumps(json.loads(run(sys.executable, kit / 'recall', '--json', 'resume', session_id, cwd=project))))
        run(kit / 'board', '--project', project, '--runtime', 'claude', '--session-id', session_id, 'post', 'Keep fixture state')
        state = self.home / '.local/state/pa2s'
        board_db = state / 'board/board.sqlite3'
        memory_dbs = list((state / 'memory/projects').rglob('*.sqlite'))
        self.assertTrue(board_db.is_file())
        self.assertTrue(memory_dbs)
        run('bash', ROOT / 'uninstall.sh', '--yes')
        for skill in (*selected, oc_recall.parent):
            self.assertFalse(skill.exists() or skill.is_symlink())
        self.assertFalse((kit / 'dashboard').exists())
        self.assertFalse((kit / 'recall').exists())
        self.assertTrue(board_db.is_file())
        self.assertTrue(all(path.is_file() for path in memory_dbs))

    def test_opt_in_dashboard_uninstall_safety_dry_run_foreign_stop_failure_and_state_preservation(self):
        # One runtime: stopping the server belongs to none of them, and each of the four uninstalls below
        # starts a process or more for every installed asset.
        res = self._run_install(environment='codex', features='doc-harness,board,dashboard', mode='copy')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        kit = self.home / '.config/pa2s'
        self.assertTrue((kit / 'dashboard').is_file())
        self.assertTrue((kit / 'dashboard_app/server.py').is_file())
        self.assertTrue((self.home / '.agents/skills/pa2s-board/SKILL.md').is_file())
        self.assertTrue((self.home / '.agents/skills/pa2s-dashboard/SKILL.md').is_file())
        self.assertFalse((self.home / '.local/state/pa2s').exists())

        proj = Path(self.tmp.name) / 'proj'
        proj.mkdir()
        post = subprocess.run(
            [str(kit / 'board'), '--project', str(proj), '--runtime', 'codex', '--session-id', 's1', 'post', 'Keep state across uninstall'],
            env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(post.returncode, 0, post.stdout + post.stderr)
        board_db = self.home / '.local/state/pa2s/board/board.sqlite3'
        self.assertTrue(board_db.is_file())

        start = subprocess.run([str(kit / 'dashboard'), 'start', '--json'], env=self.env, capture_output=True, text=True)
        self.assertEqual(start.returncode, 0, start.stdout + start.stderr)
        pid = json.loads(start.stdout)['pid']
        srv_json = self.home / '.local/state/pa2s/dashboard/server.json'
        self.assertTrue(srv_json.is_file())
        self.addCleanup(lambda: subprocess.run(['kill', '-TERM', str(pid)], capture_output=True))
        manifest = (kit / 'installed.tsv').read_bytes()
        refused_upgrade = self._run_install(environment='codex', features='board,dashboard')
        self.assertNotEqual(refused_upgrade.returncode, 0)
        self.assertIn('dashboard is active', refused_upgrade.stderr)
        self.assertEqual((kit / 'installed.tsv').read_bytes(), manifest)
        self.assertTrue(srv_json.is_file())

        # Check ai-help and ai-tutorial even when PA2S_HOME points to another dir
        fake_kit_home = Path(self.tmp.name) / 'other-kit-home'
        fake_kit_home.mkdir()
        clean_env = self._clean_runtime_env({'PA2S_HOME': str(fake_kit_home)})
        hlp = subprocess.run(['bash', str(kit / 'ai-help.sh'), 'all'], env=clean_env, capture_output=True, text=True)
        self.assertEqual(hlp.returncode, 0)
        self.assertIn('Shared board: installed', hlp.stdout)
        self.assertIn(f'Local dashboard: installed at ~/.config/pa2s/dashboard (running pid={pid}', hlp.stdout)

        tut = subprocess.run(['bash', str(kit / 'ai-tutorial.sh'), 'dashboard'], env=clean_env, capture_output=True, text=True)
        self.assertEqual(tut.returncode, 0, tut.stdout + tut.stderr)
        self.assertIn('PA²S operator dashboard', tut.stdout)
        self.assertIn('Open the PA²S dashboard.', tut.stdout)
        self.assertIn('own ordinary terminal', tut.stdout)
        self.assertNotIn('Start the local PA²S dashboard and tell me how to sign in.', tut.stdout)

        # uninstall.sh --dry-run keeps dashboard running and prints status
        dry_uninst = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--dry-run'], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(dry_uninst.returncode, 0, dry_uninst.stdout + dry_uninst.stderr)
        self.assertIn(f'running pid={pid}', dry_uninst.stdout)
        self.assertTrue(Path(f'/proc/{pid}').exists())
        self.assertTrue(srv_json.is_file())

        # Modified foreign dashboard_app/server.py is refused BEFORE executing foreign code or deleting dashboard
        server_copy = kit / 'dashboard_app/server.py'
        orig_bytes = server_copy.read_bytes()
        marker = Path(self.tmp.name) / 'pwned'
        server_copy.write_text(f"import pathlib; pathlib.Path({str(marker)!r}).write_text('ran')\n")
        bad_uninst = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--yes'], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(bad_uninst.returncode, 1)
        self.assertFalse(marker.exists())
        self.assertTrue((kit / 'dashboard').exists())
        self.assertTrue(Path(f'/proc/{pid}').exists())
        server_copy.write_bytes(orig_bytes)

        # If dashboard stop fails (e.g. unsafe 0644 server.json), uninstall refuses BEFORE deleting files out from under live PID
        srv_json.chmod(0o644)
        fail_stop = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--yes'], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(fail_stop.returncode, 1)
        self.assertTrue((kit / 'dashboard').exists())
        self.assertTrue((kit / 'dashboard_app/server.py').exists())
        self.assertTrue(Path(f'/proc/{pid}').exists())
        srv_json.chmod(0o600)

        # Clean uninstall succeeds, stops dashboard PID, removes manifest files, and preserves board DB
        uninst = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--yes'], cwd=ROOT, env=self.env, capture_output=True, text=True)
        self.assertEqual(uninst.returncode, 0, uninst.stdout + uninst.stderr)
        self.assertFalse(srv_json.exists())
        self.assertFalse((kit / 'dashboard').exists())
        self.assertFalse((kit / 'board').exists())
        self.assertFalse((self.home / '.agents/skills/pa2s-board').exists())
        self.assertFalse((self.home / '.agents/skills/pa2s-dashboard').exists())
        self.assertTrue(board_db.is_file())

        deadline = time.monotonic() + 30
        alive = True
        while time.monotonic() < deadline:
            if not Path(f'/proc/{pid}').exists():
                alive = False
                break
            time.sleep(0.05)
        self.assertFalse(alive, f'dashboard pid {pid} still alive after uninstall')

    def test_dashboard_only_never_loads_checkout_features(self):
        def probe(entry, expected, env):
            script = """
import runpy, sys
runpy.run_path(sys.argv[1])['_load_dashboard_pkg']()
from dashboard_app import data
enabled = sys.argv[2] == 'True'
assert bool(data._load_memory_pkg()) == enabled
assert bool(data._load_board_store()) == enabled
try:
    modules = data._load_supervision_package()
except data.DashboardError as error:
    assert not enabled and 'package unavailable' in str(error)
else:
    assert enabled and str(modules['_dir']) == sys.argv[3]
"""
            result = subprocess.run(
                [sys.executable, '-I', '-B', '-c', script, str(entry), str(expected), str(ROOT / 'shared/supervision')],
                cwd=self.home, env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

        probe(ROOT / 'shared/scripts/dashboard.py', True, self.env)
        for mode in ('copy', 'symlink'):
            with self.subTest(mode=mode):
                home = self.home / mode
                home.mkdir(mode=0o700)
                self.env.update(HOME=str(home), XDG_STATE_HOME=str(home / '.local/state'))
                result = self._run_install(environment='all', features='dashboard', mode=mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                kit = home / '.config/pa2s'
                skills = [home / runtime / 'skills/pa2s-dashboard' for runtime in ('.claude', '.agents', '.config/opencode', '.gemini/config')]
                for skill in skills:
                    self.assertEqual(skill.is_symlink(), mode == 'symlink')
                    self.assertEqual((skill / 'SKILL.md').read_bytes(), (ROOT / 'shared/skills/dashboard/SKILL.md').read_bytes())
                for package in ('recall', 'board', 'board_app', 'memory', 'supervision'):
                    self.assertFalse((kit / package).exists())
                self.assertFalse((home / '.local/state/pa2s').exists())
                self.assertFalse((home / '.config/opencode/skills/pa2s-recall').exists())
                repeat = self._run_install(environment='codex', features='dashboard', mode=mode)
                self.assertEqual(repeat.returncode, 0, repeat.stderr)
                self.assertTrue(all((skill / 'SKILL.md').is_file() for skill in skills))
                self.assertFalse((home / '.local/state/pa2s').exists())
                entry = kit / 'dashboard'
                probe(entry, False, self.env)
                probe(entry, True, dict(self.env, PA2S_HOME=str(ROOT / 'shared')))
                info = json.loads(subprocess.check_output([str(entry), 'start', '--json'], env=self.env, timeout=15))
                try:
                    for endpoint, message in (
                        ('board/post', 'board module unavailable'),
                        ('supervision/park-reply', 'supervision package unavailable'),
                        ('supervision/launch', 'supervision package unavailable'),
                    ):
                        conn = http.client.HTTPConnection('127.0.0.1', info['port'], timeout=5)
                        try:
                            conn.request('POST', '/api/' + endpoint,
                                         body=json.dumps({'project_root': str(home), 'body': 'Test'}),
                                         headers={'Authorization': 'Bearer ' + info['token']})
                            response = conn.getresponse()
                            self.assertEqual(response.status, 400)
                            self.assertEqual(json.load(response)['error'], message)
                        finally:
                            conn.close()
                finally:
                    subprocess.run([str(entry), 'stop'], env=self.env, check=True, capture_output=True, timeout=15)
                uninst = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--yes'], cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=COMMAND_LIMIT)
                self.assertEqual(uninst.returncode, 0, uninst.stderr)
                self.assertTrue(all(not skill.exists() and not skill.is_symlink() for skill in skills))

    def test_symlink_dashboard_plus_copy_supervision_and_standalone_dashboard(self):
        # Mix install: supervision in copy mode, dashboard in symlink mode
        sup_res = self._run_install(environment='claude,codex', features='supervision', mode='copy')
        self.assertEqual(sup_res.returncode, 0, sup_res.stdout + sup_res.stderr)
        dash_res = self._run_install(environment='claude,codex', features='dashboard', mode='symlink')
        self.assertEqual(dash_res.returncode, 0, dash_res.stdout + dash_res.stderr)

        kit = self.home / '.config/pa2s'
        rt_probe = subprocess.run(
            [
                sys.executable, '-I', '-c',
                "import importlib.machinery, importlib.util, os\n"
                f"loader = importlib.machinery.SourceFileLoader('dentry', {str(kit / 'dashboard')!r})\n"
                "spec = importlib.util.spec_from_loader('dentry', loader)\n"
                "m = importlib.util.module_from_spec(spec)\n"
                "loader.exec_module(m)\n"
                "m._load_dashboard_pkg()\n"
                "import dashboard_app.data as d\n"
                "mods = d._load_supervision_package(os.environ)\n"
                f"assert str(mods['_dir']) == {str(kit / 'supervision')!r}, mods['_dir']\n"
                "rt = mods['runtime']\n"
                "assert hasattr(rt, 'python_interpreter')\n"
                "try:\n"
                "    rt.python_interpreter()\n"
                "except Exception as e:\n"
                "    print(type(e).__name__, e)\n",
            ],
            env=self._clean_runtime_env(),
            capture_output=True,
            text=True,
        )
        self.assertEqual(rt_probe.returncode, 0, rt_probe.stdout + rt_probe.stderr)
        self.assertIn('runtime.py setup', rt_probe.stdout)

    def test_standalone_board_helpers_no_store_no_duplicates_and_router_uninstall(self):
        # 1. Zero duplicate PLAN_DST entries under --features board and --features all
        for feats in ('board', 'all'):
            inv = subprocess.run(
                ['bash', str(ROOT / 'install.sh'), '--environment', 'all', '--features', feats,
                 '--mode', 'copy', '--on-exist', 'backup', '--yes', '--path-inventory'],
                cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=COMMAND_LIMIT,
            )
            self.assertEqual(inv.returncode, 0, inv.stdout + inv.stderr)
            dsts = [line.split('\t')[2] for line in inv.stdout.splitlines() if line.startswith('PA2S-INVENTORY\t')]
            self.assertEqual(len(dsts), len(set(dsts)), f'duplicate destinations for --features {feats}')

        # 2. Standalone --features board installs ledger + transports + session_scan, NEVER supervision/store.py
        res = self._run_install(environment='codex,agy', features='board', mode='symlink')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        kit = self.home / '.config/pa2s'
        self.assertTrue((kit / 'board').is_symlink())
        self.assertTrue((kit / 'board_app').is_symlink())
        self.assertTrue((kit / 'supervision/ledger.py').is_symlink())
        self.assertTrue((kit / 'supervision/claude_transport.py').is_symlink())
        # codex_transport.py is always copied by installation_mode
        self.assertTrue((kit / 'supervision/codex_transport.py').is_file() and not (kit / 'supervision/codex_transport.py').is_symlink())
        self.assertTrue((kit / 'session_scan.py').is_symlink())
        self.assertFalse((kit / 'supervision/store.py').exists())

        # Adding dashboard on top of standalone board still does NOT falsely detect full supervision
        dash_res = self._run_install(environment='codex', features='dashboard', mode='copy')
        self.assertEqual(dash_res.returncode, 0, dash_res.stdout + dash_res.stderr)
        sup_probe = subprocess.run(
            [
                sys.executable, '-I', '-B', '-c',
                "import runpy, sys\n"
                "runpy.run_path(sys.argv[1])['_load_dashboard_pkg']()\n"
                "from dashboard_app import data\n"
                "try:\n"
                "    data._load_supervision_package()\n"
                "except data.DashboardError as err:\n"
                "    assert 'package unavailable' in str(err)\n"
                "else:\n"
                "    raise AssertionError('standalone board must not trigger full supervision detection')\n",
                str(kit / 'dashboard'),
            ],
            env=self._clean_runtime_env(),
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(sup_probe.returncode, 0, sup_probe.stdout + sup_probe.stderr)

        # 3. Live board router under PA2S_BOARD_HOME (taking precedence over MRCALL_KIT_BOARD_HOME) stops cleanly on uninstall
        pa2s_board = Path(self.tmp.name) / 'pa2s-board-home'
        legacy_board = Path(self.tmp.name) / 'legacy-board-home'
        run_env = self._clean_runtime_env({
            'PA2S_BOARD_HOME': str(pa2s_board),
            'MRCALL_KIT_BOARD_HOME': str(legacy_board),
        })
        proj = Path(self.tmp.name) / 'repo'
        proj.mkdir()
        subprocess.run(
            [sys.executable, '-B', str(kit / 'board'), '--project', str(proj), '--runtime', 'codex', '--session-id', 's1', 'post', 'Preserve me'],
            env=run_env, check=True, capture_output=True, text=True,
        )
        self.assertTrue((pa2s_board / 'board.sqlite3').is_file())
        self.assertFalse(legacy_board.exists())

        start_r = subprocess.run(
            [sys.executable, '-B', str(kit / 'board'), '--json', 'router', 'start'],
            env=run_env, check=True, capture_output=True, text=True,
        )
        rpid = json.loads(start_r.stdout)['result']['pid']
        self.addCleanup(lambda: subprocess.run(['kill', '-TERM', str(rpid)], capture_output=True))
        self.assertTrue((pa2s_board / 'router.json').is_file())
        manifest = (kit / 'installed.tsv').read_bytes()
        refused_upgrade = subprocess.run(['bash', str(ROOT / 'install.sh'), '--environment', 'codex,agy',
                                          '--features', 'board', '--mode', 'copy', '--on-exist', 'backup', '--yes'],
                                         cwd=ROOT, env=run_env, capture_output=True, text=True)
        self.assertNotEqual(refused_upgrade.returncode, 0)
        self.assertIn('board router or board command is active', refused_upgrade.stderr)
        self.assertEqual((kit / 'installed.tsv').read_bytes(), manifest)
        self.assertTrue((pa2s_board / 'router.json').is_file())

        dry_u = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--dry-run'], cwd=ROOT, env=run_env, capture_output=True, text=True)
        self.assertEqual(dry_u.returncode, 0, dry_u.stdout + dry_u.stderr)
        self.assertIn(f'board router: running pid={rpid}', dry_u.stdout)
        self.assertTrue(Path(f'/proc/{rpid}').exists())

        real_u = subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--yes'], cwd=ROOT, env=run_env, capture_output=True, text=True)
        self.assertEqual(real_u.returncode, 0, real_u.stdout + real_u.stderr)
        self.assertFalse((kit / 'board').exists())
        self.assertFalse((pa2s_board / 'router.json').exists())
        self.assertTrue((pa2s_board / 'board.sqlite3').is_file())
        self.assertTrue((pa2s_board / 'router.sqlite3').is_file())
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and Path(f'/proc/{rpid}').exists():
            time.sleep(0.05)
        self.assertFalse(Path(f'/proc/{rpid}').exists())


if __name__ == '__main__':
    unittest.main()
