import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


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
        for key in ('MRCALL_KIT_BOARD_HOME', 'MRCALL_KIT_MEMORY_HOME', 'MRCALL_KIT_DASHBOARD_HOME', 'MRCALL_KIT_HOME', 'MRCALL_SUPERVISION_LEDGER'):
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
        return subprocess.run(cmd, cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=60)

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
        kit = self.home / '.config/mrcall-ai-kit'
        self.assertFalse((kit / 'board').exists())
        self.assertFalse((kit / 'board_app').exists())
        self.assertFalse((kit / 'dashboard').exists())
        self.assertFalse((kit / 'dashboard_app').exists())
        for skill_dir in (
            self.home / '.claude/skills/board',
            self.home / '.agents/skills/board',
            self.home / '.config/opencode/skills/board',
        ):
            self.assertFalse(skill_dir.exists())
        self.assertFalse((self.home / '.local/state/mrcall-ai-kit').exists())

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
        kit = self.home / '.config/mrcall-ai-kit'
        self.assertTrue((kit / 'board').is_symlink())
        self.assertTrue((kit / 'board_app').is_symlink())
        self.assertTrue((self.home / '.agents/skills/board').is_symlink())
        self.assertFalse((kit / 'dashboard').exists())
        self.assertFalse((self.home / '.local/state/mrcall-ai-kit').exists())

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
        self.assertFalse((self.home / '.agents/skills/board').exists())

        # get.sh default and explicit board,dashboard against local tarball
        tar_path = Path(self.tmp.name) / 'pa2s.tar.gz'
        subprocess.run(['git', '-C', str(ROOT), 'archive', '--format=tar.gz', '-o', str(tar_path), 'HEAD'], check=True)
        # Overlay local working tree tar for M4 changes (since HEAD might precede M4 edits before commit)
        src_copy = Path(self.tmp.name) / 'src'
        subprocess.run(['git', '-C', str(ROOT), 'clone', str(ROOT), str(src_copy)], check=True, capture_output=True)
        for rel in ('install.sh', 'uninstall.sh', 'get.sh', 'shared/scripts/ai-help.sh', 'shared/scripts/ai-tutorial.sh', 'shared/tutorial.md'):
            shutil.copy2(ROOT / rel, src_copy / rel)
        subprocess.run(['tar', '-czf', str(tar_path), '-C', str(self.tmp.name), 'src'], check=True)
        get_env = self._clean_runtime_env({'PA2S_ARCHIVE_URL': tar_path.as_uri()})
        g_def = subprocess.run(['sh', str(ROOT / 'get.sh'), '--clients', 'codex', '--no-activate-memory', '--yes'], env=get_env, capture_output=True, text=True, timeout=60)
        self.assertEqual(g_def.returncode, 0, g_def.stdout + g_def.stderr)
        self.assertFalse((kit / 'board').exists())
        self.assertFalse((kit / 'dashboard').exists())

        g_opt = subprocess.run(['sh', str(ROOT / 'get.sh'), '--clients', 'codex', '--features', 'doc-harness,memory,board,dashboard', '--no-activate-memory', '--yes'], env=get_env, capture_output=True, text=True, timeout=60)
        self.assertEqual(g_opt.returncode, 0, g_opt.stdout + g_opt.stderr)
        self.assertTrue((kit / 'board').is_file())
        self.assertTrue((kit / 'dashboard').is_file())
        self.assertTrue((self.home / '.agents/skills/board/SKILL.md').is_file())

    def test_opt_in_dashboard_uninstall_safety_dry_run_foreign_stop_failure_and_state_preservation(self):
        res = self._run_install(environment='all', features='doc-harness,board,dashboard', mode='copy')
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        kit = self.home / '.config/mrcall-ai-kit'
        self.assertTrue((kit / 'dashboard').is_file())
        self.assertTrue((kit / 'dashboard_app/server.py').is_file())
        self.assertFalse((self.home / '.local/state/mrcall-ai-kit').exists())

        proj = Path(self.tmp.name) / 'proj'
        proj.mkdir()
        post = subprocess.run(
            [str(kit / 'board'), '--project', str(proj), '--runtime', 'codex', '--session-id', 's1', 'post', 'Keep state across uninstall'],
            env=self.env, capture_output=True, text=True,
        )
        self.assertEqual(post.returncode, 0, post.stdout + post.stderr)
        board_db = self.home / '.local/state/mrcall-ai-kit/board/board.sqlite3'
        self.assertTrue(board_db.is_file())

        start = subprocess.run([str(kit / 'dashboard'), 'start', '--json'], env=self.env, capture_output=True, text=True)
        self.assertEqual(start.returncode, 0, start.stdout + start.stderr)
        pid = json.loads(start.stdout)['pid']
        srv_json = self.home / '.local/state/mrcall-ai-kit/dashboard/server.json'
        self.assertTrue(srv_json.is_file())
        self.addCleanup(lambda: subprocess.run(['kill', '-TERM', str(pid)], capture_output=True))

        # Check ai-help and ai-tutorial even when MRCALL_KIT_HOME points to another dir
        fake_kit_home = Path(self.tmp.name) / 'other-kit-home'
        fake_kit_home.mkdir()
        clean_env = self._clean_runtime_env({'MRCALL_KIT_HOME': str(fake_kit_home)})
        hlp = subprocess.run(['bash', str(kit / 'ai-help.sh'), 'all'], env=clean_env, capture_output=True, text=True)
        self.assertEqual(hlp.returncode, 0)
        self.assertIn('Shared board: installed', hlp.stdout)
        self.assertIn(f'Local dashboard: installed at ~/.config/mrcall-ai-kit/dashboard (running pid={pid}', hlp.stdout)

        tut = subprocess.run(['bash', str(kit / 'ai-tutorial.sh'), 'dashboard'], env=clean_env, capture_output=True, text=True)
        self.assertEqual(tut.returncode, 0, tut.stdout + tut.stderr)
        self.assertIn('PA²S operator dashboard', tut.stdout)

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
        self.assertFalse((self.home / '.claude/skills/board').exists())
        self.assertTrue(board_db.is_file())

        deadline = time.monotonic() + 3.0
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
                result = self._run_install(environment='codex', features='dashboard', mode=mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                entry = home / '.config/mrcall-ai-kit/dashboard'
                probe(entry, False, self.env)
                probe(entry, True, dict(self.env, MRCALL_KIT_HOME=str(ROOT / 'shared')))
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

    def test_symlink_dashboard_plus_copy_supervision_and_standalone_dashboard(self):
        # Mix install: supervision in copy mode, dashboard in symlink mode
        sup_res = self._run_install(environment='claude,codex', features='supervision', mode='copy')
        self.assertEqual(sup_res.returncode, 0, sup_res.stdout + sup_res.stderr)
        dash_res = self._run_install(environment='claude,codex', features='dashboard', mode='symlink')
        self.assertEqual(dash_res.returncode, 0, dash_res.stdout + dash_res.stderr)

        kit = self.home / '.config/mrcall-ai-kit'
        # Verify installed symlink dashboard resolves $KIT_GLOBAL/supervision (not source checkout)
        probe = subprocess.run(
            [
                sys.executable, '-I', '-c',
                f"import importlib.machinery, importlib.util, os; "
                f"loader = importlib.machinery.SourceFileLoader('dentry', {str(kit / 'dashboard')!r}); "
                f"spec = importlib.util.spec_from_loader('dentry', loader); "
                f"m = importlib.util.module_from_spec(spec); loader.exec_module(m); "
                f"srv = m._load_dashboard_pkg(); import dashboard_app.data as d; "
                f"mods = d._load_supervision_package(os.environ); "
                f"assert str(mods['_dir']) == {str(kit / 'supervision')!r}, mods['_dir']",
            ],
            env=self._clean_runtime_env(),
            capture_output=True,
            text=True,
        )
        self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)

        # Verify runtime.python_interpreter raises cleanly under PYTHONNOUSERSITE=1 when unready, and works when prepared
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


if __name__ == '__main__':
    unittest.main()
