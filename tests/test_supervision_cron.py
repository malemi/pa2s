from pathlib import Path
from types import SimpleNamespace
import tempfile
import json
import os
import shutil
import subprocess
from unittest.mock import patch
import unittest
import uuid
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shared.supervision.cron import Cron, activate, deactivate, deactivate_owned, mutation_lock, rename_environment
from shared.supervision.store import StateCommittedError, Store, StoreError


def test_predecessor_cron_writer_excludes_current_mutation():
    if not sys.platform.startswith('linux'):
        return
    import socket
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as old_writer:
        old_writer.bind(f'\0mrcall-ai-kit.supervision.cron.{os.getuid()}'.encode())
        proc = subprocess.run([sys.executable, '-c',
            'from shared.supervision.cron_lock import mutation_lock; mutation_lock().__enter__()'],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
        assert proc.returncode != 0
        assert 'another dashboard launch or cron change is in progress' in proc.stderr


class CrontabFixture:
    def __init__(self):
        self.content = 'MAILTO=owner@example.org\n5 * * * * /foreign/job\n'
        self.writes = 0

    def __call__(self, args, **kwargs):
        if args == ['crontab', '-l']:
            return SimpleNamespace(returncode=0, stdout=self.content, stderr='')
        self.content = kwargs['input']
        self.writes += 1
        return SimpleNamespace(returncode=0, stdout='', stderr='')


class NativeFixture:
    def metadata(self, session):
        return {'id': session, 'canAcceptDirectInput': True, 'parentThreadId': None}


class CronTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        env = patch.dict(os.environ, {'XDG_STATE_HOME': state.name})
        env.start()
        os.environ.pop('PA2S_SUPERVISION_LEDGER', None)
        os.environ.pop('MRCALL_SUPERVISION_LEDGER', None)
        self.addCleanup(env.stop)

    def test_environment_rename_keeps_verified_cron_tokens_and_foreign_commands(self):
        from shared.scripts import budget_cron
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kit = root / "kit space%"
            kit.mkdir()
            (kit / 'ai-budget.py').touch()
            # The legacy token spelling within the PATH value is not an assignment.
            with patch.dict(os.environ, {'PATH': str(root / 'MRCALL_KIT_HOME=foreign')}):
                canonical = budget_cron.command(kit, 19)
            legacy = canonical.replace('PA2S_HOME=', 'MRCALL_KIT_HOME=', 1)
            start, end = budget_cron.markers(kit)
            foreign = '# MRCALL_KIT_HOME=unrelated\n5 * * * * /foreign/job\n'
            existing = foreign + start + '\n' + legacy + '\n' + end + '\n'
            expected = foreign + start + '\n' + canonical + '\n' + end + '\n'
            self.assertEqual(budget_cron.rename_environment(existing, kit), expected)
            self.assertEqual(budget_cron.rename_environment(expected, kit), expected)
            self.assertEqual(budget_cron.rename_environment(foreign, kit), foreign)
            self.assertEqual(budget_cron.locate(existing, kit)[3], 19)

            cli = root / 'cli.py'
            cli.touch()
            board = root / "board 'space%"
            cron = Cron(root / 'state', cli_path=cli, env={
                'HOME': tmp, 'PATH': os.defpath,
                'MRCALL_KIT_BOARD_HOME': str(root / 'legacy-board'),
                'PA2S_BOARD_HOME': str(board),
            })
            canonical = cron.command()
            legacy = canonical.replace('PA2S_BOARD_HOME=', 'MRCALL_KIT_BOARD_HOME=', 1)
            self.assertNotIn('legacy-board', canonical)
            existing = foreign + cron.start + '\n' + legacy + '\n' + cron.end + '\n'
            expected = foreign + cron.start + '\n' + canonical + '\n' + cron.end + '\n'
            self.assertEqual(rename_environment(existing, cli), expected)
            self.assertEqual(rename_environment(expected, cli), expected)
            self.assertEqual(rename_environment(foreign, cli), foreign)
            ambiguous = existing.replace(str(cron.interpreter), 'PA2S_BOARD_HOME=/other ' + str(cron.interpreter), 1)
            with self.assertRaises(StoreError):
                rename_environment(ambiguous, cli)

    def test_deactivate_owned_custom_roots_and_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = CrontabFixture()
            original = fixture.content
            cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
            roots = [Path(tmp) / 'custom state%one', Path(tmp) / 'second']
            for root in roots:
                store = Store(root)
                store.bind({'id': 'bound', 'session_id': str(uuid.uuid4())})
                store.add_memory({'supervisor_id': 'bound', 'kind': 'fact', 'content': 'retained', 'source': 'test'})
                store.close()
                Cron(root, cli_path=cli, runner=fixture).apply(True)
            foreign_cli = Path(tmp) / 'foreign.py'
            foreign_cli.write_text('raise SystemExit("must never execute")')
            foreign = Cron(Path(tmp) / 'foreign', cli_path=foreign_cli)
            foreign_block = foreign.render('', True)
            malformed = '# mrcall-ai-kit:supervision:aaaaaaaaaaaaaaaa:start\n# foreign malformed retained\n'
            fixture.content += foreign_block + malformed
            preview = deactivate_owned(cli, fixture, dry_run=True)
            self.assertEqual(len(preview['state_dirs']), 2)
            result = deactivate_owned(cli, fixture)
            self.assertEqual(result['state_dirs'], [str(root) for root in roots])
            self.assertEqual(fixture.content, original + foreign_block + malformed)
            for root in roots:
                store = Store(root)
                self.assertEqual(store.binding('bound')['status'], 'detached')
                self.assertEqual(store.memory({'supervisor_id': 'bound'})[0]['content'], 'retained')
                store.close()

    def test_deactivate_owned_real_cli_and_failure_preserves_cron(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'custom%state'
            store = Store(root)
            store.bind({'id': 'bound', 'session_id': str(uuid.uuid4())})
            store.close()
            cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
            fixture = Path(tmp) / 'crontab-data'
            fixture.write_text(Cron(root, cli_path=cli).render('5 * * * * /foreign/job\n', True))
            binary = Path(tmp) / 'crontab'
            binary.write_text('#!' + sys.executable + '\nimport pathlib,sys\np=pathlib.Path(' + repr(str(fixture)) + ')\nif sys.argv[1]=="-l": print(p.read_text(),end="")\nelse: p.write_text(sys.stdin.read())\n')
            binary.chmod(0o700)
            result = subprocess.run([sys.executable, str(cli), 'deactivate-owned'], env={**os.environ, 'PATH': tmp + os.pathsep + os.environ['PATH']}, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(json.loads(result.stdout)['result']['changed'])
            self.assertEqual(fixture.read_text(), '5 * * * * /foreign/job\n')
            store = Store(root)
            self.assertEqual(store.binding('bound')['status'], 'detached')
            store.close()
            bad = CrontabFixture()
            bad.content = Cron(Path(tmp) / 'missing', cli_path=cli).render('', True)
            before = bad.content
            with self.assertRaisesRegex(StoreError, 'missing'):
                deactivate_owned(cli, bad)
            self.assertEqual(bad.content, before)
            self.assertEqual(bad.writes, 0)

    def test_deactivate_owned_absent_cron_and_refused_write(self):
        def absent(*args, **kwargs):
            raise FileNotFoundError('crontab')
        self.assertTrue(deactivate_owned(runner=absent)['cron_unavailable'])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'state'
            store = Store(root)
            store.bind({'id': 's', 'session_id': str(uuid.uuid4())})
            store.close()
            fixture = CrontabFixture()
            fixture.content = Cron(root).render('', True)
            original = fixture.content
            def refused(args, **kwargs):
                if args == ['crontab', '-']:
                    return SimpleNamespace(returncode=1, stdout='', stderr='write refused')
                return fixture(args, **kwargs)
            with self.assertRaisesRegex(StoreError, 'retain helpers'):
                deactivate_owned(runner=refused)
            self.assertEqual(fixture.content, original)
            store = Store(root)
            self.assertEqual(store.binding('s')['status'], 'detached')
            store.close()

    def test_cron_large_environment_uses_short_path_and_absolute_codex(self):
        with tempfile.TemporaryDirectory() as tmp:
            codex = Path(tmp) / 'codex'
            codex.write_text('must not execute')
            codex.chmod(0o700)
            enormous = tmp + os.pathsep + os.pathsep.join('/long/unused/path/' + str(i) for i in range(1000))
            self.assertGreater(len(enormous), 5000)
            with patch.dict(os.environ, {'PATH': enormous}):
                command = Cron(Path(tmp) / 'state').command()
                self.assertLess(len(command), 1000)
                self.assertIn('PATH=' + os.defpath, command)
                self.assertIn('--codex-path ' + str(codex), command)
                explicit = Cron(Path(tmp) / 'state').command('/explicit/codex')
                self.assertIn('--codex-path /explicit/codex', explicit)
                self.assertNotIn('--codex-path ' + str(codex), explicit)

    def test_malformed_and_newline_rejected(self):
        cron = Cron('/tmp/state')
        with self.assertRaises(StoreError):
            cron.render(cron.start + '\n', True)
        with self.assertRaises(StoreError):
            Cron('/tmp/state\n* * * * * evil').command()
        with self.assertRaises(StoreError):
            cron.command('relative-codex')

    def test_the_claude_configuration_directory_is_passed_on_only_when_the_account_sets_it(self):
        cron = Cron('/tmp/state')
        with patch.dict(os.environ):
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
            plain = cron.render('', True, claude_path='/custom/claude')
            self.assertNotIn('CLAUDE_CONFIG_DIR', plain)
            self.assertIn('--claude-path /custom/claude', plain)
            # The entry without the variable is still recognized as owned and kept as it is.
            self.assertEqual(cron.render(plain, True), plain)
            self.assertEqual(cron.render(plain, False), '')
        with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '/custom/config'}):
            moved = cron.render('', True, claude_path='/custom/claude')
            self.assertIn('CLAUDE_CONFIG_DIR=/custom/config', moved)
        with patch.dict(os.environ):
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
            # An entry that carries the variable keeps it when the entry is rendered again.
            self.assertEqual(cron.render(moved, True), moved)

    def test_activation_detachment_no_native_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state')
            try:
                fixture = CrontabFixture()
                cron = Cron(store.root, runner=fixture)
                binding = {'id': 's', 'session_id': str(uuid.uuid4())}
                activate(store, NativeFixture(), binding, cron, dry_run=True)
                self.assertEqual(store.status()['bindings'], [])
                activate(store, NativeFixture(), binding, cron, codex_path='/custom/codex')
                activate(store, NativeFixture(), binding, cron)
                self.assertEqual(fixture.writes, 1)
                claude = {'id': 'claude', 'runtime': 'claude', 'session_id': str(uuid.uuid4())}
                activate(store, NativeFixture(), claude, cron, claude_path='/custom/claude')
                activate(store, NativeFixture(), binding, cron)
                self.assertIn('--codex-path /custom/codex', fixture.content)
                self.assertIn('--claude-path /custom/claude', fixture.content)
                self.assertEqual(fixture.content.count(cron.start), 1)
                deactivate(store, cron)
                self.assertEqual(store.binding('s')['status'], 'detached')
                self.assertNotIn(cron.start, fixture.content)
            finally:
                store.close()

    def test_activate_continues_when_bind_commits_but_ledger_cleanup_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state')
            try:
                fixture = CrontabFixture()
                cron = Cron(store.root, runner=fixture)
                binding_data = {'id': 's', 'session_id': str(uuid.uuid4())}
                real_bind = store.bind

                real_binding = store.binding
                armed = {'forbid_binding_reread': False}

                def bind_then_fail(data):
                    result = real_bind(data)
                    committed = StateCommittedError(f"bind committed for {result['id']}; ledger cleanup failed: boom")
                    committed.result = result
                    armed['forbid_binding_reread'] = True
                    raise committed

                def binding_guard(binding_id):
                    # Real until bind_then_fail has raised (real_bind's own internal binding() read, which
                    # the mock setup itself needs, must go through normally); forbidden after, so that a
                    # fallible re-read in activate() -- instead of using bind_committed.result -- surfaces
                    # here as an unhandled exception, not as a silently-passing test.
                    if armed['forbid_binding_reread']:
                        raise AssertionError('activate() re-read store.binding() instead of using bind_committed.result')
                    return real_binding(binding_id)

                with patch.object(store, 'bind', side_effect=bind_then_fail), \
                     patch.object(store, 'binding', side_effect=binding_guard):
                    result = activate(store, NativeFixture(), binding_data, cron)
                self.assertEqual(result['binding']['id'], 's')
                self.assertEqual(store.binding('s')['status'], 'active')
                self.assertEqual(fixture.writes, 1)
                # The bind's ledger problem survives on the successful return instead of being dropped.
                self.assertEqual(len(result.get('ledger_problems', [])), 1)
                self.assertIn('bind', result['ledger_problems'][0])
            finally:
                store.close()

    def test_restore_keeps_unrelated_edits_and_refuses_a_replaced_block(self):
        fixture = CrontabFixture()
        cron = Cron(Path(os.environ['XDG_STATE_HOME']) / 'state', runner=fixture)
        cron.apply(True, codex_path='/original')
        prior = fixture.content
        installed = cron.apply(True, codex_path='/new')['crontab']
        fixture.content = '# unrelated\n' + installed + '# end\n'
        cron.restore(prior, installed)
        self.assertEqual(fixture.content, '# unrelated\n' + prior + '# end\n')
        replaced = cron.apply(True, codex_path='/other')['crontab']
        with self.assertRaisesRegex(StoreError, 'changed during launch'):
            cron.restore(prior, installed)
        self.assertEqual(fixture.content, replaced)

    def test_second_activation_cannot_adopt_a_failing_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state')
            binding = {'id': 'binding', 'session_id': str(uuid.uuid4())}
            fixture = CrontabFixture()
            competing = Cron(store.root, runner=fixture)
            cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
            attempts = []

            def fail_write(args, **kwargs):
                if args == ['crontab', '-l']:
                    return fixture(args, **kwargs)
                for call in (
                    lambda: activate(store, NativeFixture(), binding, competing),
                    lambda: deactivate(store, competing),
                    lambda: competing.apply(True),
                    lambda: competing.restore('', ''),
                ):
                    with self.assertRaisesRegex(StoreError, 'in progress'):
                        call()
                result = subprocess.run(
                    [sys.executable, str(cli), 'deactivate-owned'], capture_output=True, text=True,
                    env=dict(os.environ, PATH=tmp), timeout=10,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn('in progress', json.loads(result.stdout)['error'])
                attempts.append('busy')
                return SimpleNamespace(returncode=1, stdout='', stderr='install refused')

            try:
                with self.assertRaisesRegex(StoreError, 'install refused'):
                    activate(store, NativeFixture(), binding, Cron(store.root, runner=fail_write))
                self.assertEqual(attempts, ['busy'])
                self.assertEqual(fixture.writes, 0)
                self.assertEqual(store.binding('binding')['status'], 'detached')
                activate(store, NativeFixture(), binding, competing)
                self.assertEqual(store.binding('binding')['status'], 'active')
                self.assertEqual(fixture.writes, 1)
            finally:
                store.close()

    def test_the_lock_of_a_system_that_has_no_abstract_sockets(self):
        """The one macOS takes. On a Mac, tests/test_bash32_scripts.sh takes it through the uninstaller."""
        with tempfile.TemporaryDirectory() as home, patch('sys.platform', 'darwin'), \
                patch('pwd.getpwuid', return_value=SimpleNamespace(pw_dir=home)):
            with mutation_lock() as lock:
                with mutation_lock(lock) as nested:
                    self.assertEqual(nested, lock)
                with self.assertRaisesRegex(StoreError, 'in progress'), mutation_lock():
                    pass
                with open(os.devnull) as other, self.assertRaisesRegex(StoreError, 'invalid'), mutation_lock(other.fileno()):
                    pass
            with mutation_lock():
                self.assertEqual(os.listdir(home), [])

    def test_failed_activation_preserves_another_activation_or_live_task(self):
        for other in ('generation', 'task'):
            with self.subTest(other=other), tempfile.TemporaryDirectory() as tmp:
                store = Store(Path(tmp) / 'state')
                binding = {'id': 'binding', 'session_id': str(uuid.uuid4())}

                def fail_write(args, **kwargs):
                    if args == ['crontab', '-l']:
                        return SimpleNamespace(returncode=0, stdout='', stderr='')
                    concurrent = Store(store.root)
                    try:
                        if other == 'generation':
                            concurrent.detach({'id': 'binding', 'reason': 'replace'})
                            concurrent.bind(binding)
                        else:
                            concurrent.create_task({
                                'id': 'other', 'supervisor_id': 'binding', 'mode': 'observation',
                                'operator_channel': {'kind': 'dashboard'}, 'acceptance': ['Done'],
                                'instruction': 'Observe', 'scope': 'Repo',
                            })
                    finally:
                        concurrent.close()
                    return SimpleNamespace(returncode=1, stdout='', stderr='install refused')

                try:
                    with self.assertRaisesRegex(StoreError, 'install refused'):
                        activate(store, NativeFixture(), binding, Cron(store.root, runner=fail_write))
                    self.assertEqual(store.binding('binding')['status'], 'active')
                    if other == 'task':
                        self.assertEqual(store.task('other')['status'], 'active')
                finally:
                    store.close()

    def test_activate_rollback_detach_commits_raises_original_cron_error_with_cause(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state')
            try:
                def fail_write(args, **kwargs):
                    if args == ['crontab', '-']:
                        return SimpleNamespace(returncode=1, stdout='', stderr='install refused')
                    return SimpleNamespace(returncode=0, stdout='', stderr='')
                cron = Cron(store.root, runner=fail_write)
                binding_data = {'id': 's', 'session_id': str(uuid.uuid4())}
                real_detach = store.detach

                def detach_then_fail(data, **kwargs):
                    result = real_detach(data, **kwargs)
                    raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")

                with patch.object(store, 'detach', side_effect=detach_then_fail):
                    with self.assertRaisesRegex(StoreError, 'cannot install crontab') as caught:
                        activate(store, NativeFixture(), binding_data, cron)
                # The detach's ledger problem is folded into the raised error's own message -- what the CLI
                # actually prints via str(error) -- not only into an invisible __cause__.
                self.assertIn('ledger problems', str(caught.exception))
                self.assertIn('detach', str(caught.exception))
                self.assertEqual(store.binding('s')['status'], 'detached')
            finally:
                store.close()

    def test_deactivate_owned_continues_past_one_committed_detach_and_reports_ledger_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'state'
            cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
            fixture = CrontabFixture()
            baseline = fixture.content
            store = Store(root)
            try:
                store.bind({'id': 'a', 'session_id': str(uuid.uuid4())})
                store.bind({'id': 'b', 'session_id': str(uuid.uuid4())})
            finally:
                store.close()
            Cron(root, cli_path=cli, runner=fixture).apply(True)
            real_detach = Store.detach

            def detach_patch(self, data):
                result = real_detach(self, data)
                if data['id'] == 'a':
                    raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")
                return result

            with patch.object(Store, 'detach', detach_patch):
                result = deactivate_owned(cli, fixture)
            self.assertEqual(result['state_dirs'], [str(root)])
            self.assertEqual(len(result.get('ledger_problems', [])), 1)
            self.assertIn(str(root), result['ledger_problems'][0])
            self.assertIn('a', result['ledger_problems'][0])
            self.assertEqual(fixture.content, baseline)
            store = Store(root)
            try:
                self.assertEqual(store.binding('a')['status'], 'detached')
                self.assertEqual(store.binding('b')['status'], 'detached')
            finally:
                store.close()

    def test_deactivate_continues_past_one_committed_detach_and_reports_ledger_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state')
            try:
                store.bind({'id': 'a', 'session_id': str(uuid.uuid4())})
                store.bind({'id': 'b', 'session_id': str(uuid.uuid4())})
                fixture = CrontabFixture()
                cron = Cron(store.root, runner=fixture)
                cron.apply(True)
                real_detach = Store.detach

                def detach_patch(self, data):
                    result = real_detach(self, data)
                    if data['id'] == 'a':
                        raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")
                    return result

                with patch.object(Store, 'detach', detach_patch):
                    result = deactivate(store, cron)
                self.assertEqual(len(result.get('ledger_problems', [])), 1)
                self.assertIn(str(store.root), result['ledger_problems'][0])
                self.assertIn('a', result['ledger_problems'][0])
                self.assertNotIn(cron.start, fixture.content)
                self.assertEqual(store.binding('a')['status'], 'detached')
                self.assertEqual(store.binding('b')['status'], 'detached')
            finally:
                store.close()

    def test_deactivate_attaches_ledger_problem_to_a_later_crontab_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'state')
            try:
                store.bind({'id': 'a', 'session_id': str(uuid.uuid4())})
                fixture = CrontabFixture()
                cron = Cron(store.root, runner=fixture)
                cron.apply(True)  # install the owned block first, so disabling it attempts a real write

                def refused(args, **kwargs):
                    if args == ['crontab', '-']:
                        return SimpleNamespace(returncode=1, stdout='', stderr='write refused')
                    return fixture(args, **kwargs)

                cron.runner = refused
                real_detach = Store.detach

                def detach_then_commit_fail(self, data):
                    result = real_detach(self, data)
                    raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")

                with patch.object(Store, 'detach', detach_then_commit_fail):
                    with self.assertRaisesRegex(StoreError, 'cannot install crontab') as caught:
                        deactivate(store, cron)
                # The detach's ledger problem is folded into the raised error's own message, not dropped by
                # the later crontab write refusal, and not only attached as an invisible __cause__.
                self.assertIn('ledger problems', str(caught.exception))
                self.assertIn('a', str(caught.exception))
                self.assertEqual(store.binding('a')['status'], 'detached')
            finally:
                store.close()

    def test_deactivate_owned_attaches_ledger_problem_to_a_later_crontab_removal_failure(self):
        for bindings in (('a',), ('a', 'b')):
            with self.subTest(bindings=bindings), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / 'state'
                cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
                fixture = CrontabFixture()
                store = Store(root)
                try:
                    for binding_id in bindings:
                        store.bind({'id': binding_id, 'session_id': str(uuid.uuid4())})
                finally:
                    store.close()
                Cron(root, cli_path=cli, runner=fixture).apply(True)
                real_detach = Store.detach

                def detach_then_commit_fail(self, data):
                    result = real_detach(self, data)
                    if data['id'] == 'a':
                        raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")
                    return result

                def refuse_write(args, **kwargs):
                    if args == ['crontab', '-']:
                        return SimpleNamespace(returncode=1, stdout='', stderr='write refused')
                    return fixture(args, **kwargs)

                with patch.object(Store, 'detach', detach_then_commit_fail):
                    with self.assertRaisesRegex(StoreError, 'owned cron removal failed') as caught:
                        deactivate_owned(cli, refuse_write)
                # Folded into the raised error's own message, not only attached as an invisible __cause__.
                self.assertIn('ledger problems', str(caught.exception))
                self.assertIn(f'{root}:a:', str(caught.exception))
                store = Store(root)
                try:
                    for binding_id in bindings:
                        self.assertEqual(store.binding(binding_id)['status'], 'detached')
                finally:
                    store.close()

    def test_deactivate_owned_missing_later_state_root_keeps_earlier_ledger_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            root1 = Path(tmp) / 'state1'
            root2 = Path(tmp) / 'state2'
            cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
            fixture = CrontabFixture()
            store1 = Store(root1)
            try:
                store1.bind({'id': 'a', 'session_id': str(uuid.uuid4())})
            finally:
                store1.close()
            store2 = Store(root2)
            try:
                store2.bind({'id': 'c', 'session_id': str(uuid.uuid4())})
            finally:
                store2.close()
            Cron(root1, cli_path=cli, runner=fixture).apply(True)
            Cron(root2, cli_path=cli, runner=fixture).apply(True)
            # root1's owned block is listed before root2's (installed first, appended first); root2's own
            # state is gone by the time deactivate_owned() reaches it.
            shutil.rmtree(root2)
            real_detach = Store.detach

            def detach_then_commit_fail(self, data):
                result = real_detach(self, data)
                raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")

            with patch.object(Store, 'detach', detach_then_commit_fail):
                with self.assertRaisesRegex(StoreError, 'owned cron state is missing') as caught:
                    deactivate_owned(cli, fixture)
            # root1's ledger problem survives a later, unrelated failure of a completely different kind.
            self.assertIn('ledger problems', str(caught.exception))
            self.assertIn('a', str(caught.exception))
            store1 = Store(root1)
            try:
                self.assertEqual(store1.binding('a')['status'], 'detached')
            finally:
                store1.close()

    def test_deactivate_owned_non_committed_detach_failure_keeps_earlier_ledger_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'state'
            cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
            fixture = CrontabFixture()
            store = Store(root)
            try:
                store.bind({'id': 'a', 'session_id': str(uuid.uuid4())})
                store.bind({'id': 'b', 'session_id': str(uuid.uuid4())})
            finally:
                store.close()
            Cron(root, cli_path=cli, runner=fixture).apply(True)
            real_detach = Store.detach

            def detach_patch(self, data):
                if data['id'] == 'a':
                    result = real_detach(self, data)
                    raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")
                raise RuntimeError('detach exploded for ' + data['id'])

            with patch.object(Store, 'detach', detach_patch):
                with self.assertRaisesRegex(StoreError, 'deactivation failed') as caught:
                    deactivate_owned(cli, fixture)
            # 'a's committed-detach ledger problem survives 'b's unrelated, non-committed detach failure.
            self.assertIn('ledger problems', str(caught.exception))
            self.assertIn('a', str(caught.exception))
            store = Store(root)
            try:
                self.assertEqual(store.binding('a')['status'], 'detached')
            finally:
                store.close()

    def test_deactivate_owned_crontab_runner_exception_keeps_earlier_ledger_problem(self):
        # subprocess.TimeoutExpired (like OSError) builds its own __str__ from attributes other than
        # .args, so a fix that only mutated .args would leave this exception's message unchanged.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'state'
            cli = Path(__file__).resolve().parents[1] / 'shared/supervision/cli.py'
            fixture = CrontabFixture()
            store = Store(root)
            try:
                store.bind({'id': 'a', 'session_id': str(uuid.uuid4())})
            finally:
                store.close()
            Cron(root, cli_path=cli, runner=fixture).apply(True)
            real_detach = Store.detach

            def detach_then_commit_fail(self, data):
                result = real_detach(self, data)
                raise StateCommittedError(f"detach committed for {result['id']}; ledger cleanup failed: boom")

            def timeout_on_write(args, **kwargs):
                if args == ['crontab', '-']:
                    raise subprocess.TimeoutExpired(cmd=args, timeout=10)
                return fixture(args, **kwargs)

            with patch.object(Store, 'detach', detach_then_commit_fail):
                with self.assertRaises(StoreError) as caught:
                    deactivate_owned(cli, timeout_on_write)
            self.assertIn('timed out', str(caught.exception))
            self.assertIn('ledger problems', str(caught.exception))
            self.assertIn('a', str(caught.exception))
            self.assertIsInstance(caught.exception.__cause__, subprocess.TimeoutExpired)
            store = Store(root)
            try:
                self.assertEqual(store.binding('a')['status'], 'detached')
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
