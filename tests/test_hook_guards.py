"""A hook of the kit that is itself broken must not stop the client."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
WARNINGS = 'verification-warnings/{0}/verification-warnings.py'


def load(path):
    spec = importlib.util.spec_from_file_location('under_test_' + Path(path).stem, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def at_home(home):
    clean = {name: value for name, value in os.environ.items() if name not in ('MRCALL_KIT_HOME', 'CODEX_HOME')}
    return mock.patch.dict(os.environ, {**clean, 'HOME': str(home)}, clear=True)


def kit_hooks(client, home):
    """Each hook that the kit registers for a client: its feature, its event and its definition.

    The scope guard is not among them: it is documented to refuse what it cannot check.
    """
    with at_home(home):
        memory, warnings = load('shared/memory/register.py'), load('shared/scripts/verification_warnings_register.py')
        found = [('memory', event, memory.hook_for(event, client)) for event in memory.events(client)]
        for notice in {'claude': (warnings.WARNINGS, warnings.REMINDER), 'codex': (warnings.WARNINGS,)}.get(client, ()):
            found += [(notice, event, warnings.definition(client, notice)) for event in warnings.events(client, notice)]
    for document in ('router', 'sc') if client == 'claude' else ():
        example = re.search(r'```json\n(.*?)```', (ROOT / f'claude/commands/{document}.md').read_text(), re.S)[1]
        for event, groups in json.loads(example.replace('/home/<user>', str(home)))['hooks'].items():
            found += [(document, event, hook) for group in groups for hook in group['hooks']]
    return found


class HookGuards(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.kit = self.home / '.config/mrcall-ai-kit'
        self.files = {'claude': self.home / '.claude/settings.json', 'codex': self.home / '.codex/hooks.json'}

    def write_what_an_older_kit_registered(self):
        """Its commands beside entries of the user's own, one of which blocks on purpose."""
        def entry(command, **more):
            return {'hooks': [{'type': 'command', 'command': command, **more}]}
        warnings = {client: entry(f'python3 "{self.kit / WARNINGS.format(client)}"', timeout=10) for client in self.files}
        foreign = {'matcher': 'Bash', **entry('python3 /opt/own/router-hook.py', timeout=3)}
        settings = {
            'claude': {'model': 'opus', 'note': 'perché', 'hooks': {
                'PreToolUse': [foreign, warnings['claude']], 'SessionEnd': [warnings['claude']],
                'UserPromptSubmit': [entry(f'python3 {self.kit}/router-hook.py')],
                'Stop': [entry('python3 ~/.config/mrcall-ai-kit/reread-hook.py'), entry("echo 'it is mine")]}},
            'codex': {'hooks': {'PreToolUse': [warnings['codex'], foreign]}}}
        for client, path in self.files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(settings[client], indent=2, ensure_ascii=False) + '\n')
            path.chmod(0o640)
        return settings

    def corrected(self, settings):
        """The same settings after an update: only the kit's commands differ."""
        expected = json.loads(json.dumps(settings))
        for client, event, index in (('claude', 'PreToolUse', 1), ('claude', 'SessionEnd', 0), ('claude', 'UserPromptSubmit', 0),
                                     ('claude', 'Stop', 0), ('codex', 'PreToolUse', 0)):
            hook = expected[client]['hooks'][event][index]['hooks'][0]
            hook.update(command=hook['command'] + '; exit 0', timeout=10)
        return expected

    def update(self, features):
        subprocess.run(['bash', str(ROOT / 'install.sh'), '--environment', 'claude,codex', '--features', features,
                        '--mode', 'copy', '--on-exist', 'backup', '--yes'], check=True, stdout=subprocess.DEVNULL,
                       env={**os.environ, 'HOME': str(self.home)})

    def test_a_missing_script_lets_the_client_go_on(self):
        for client in ('claude', 'codex', 'agy'):
            for feature, event, hook in kit_hooks(client, self.home):
                with self.subTest(client=client, feature=feature, event=event):
                    done = subprocess.run(['sh', '-c', hook['command']], input='{}', capture_output=True, text=True,
                                          env={**os.environ, 'HOME': str(self.home)})
                    self.assertEqual((0, ''), (done.returncode, done.stdout))
                    self.assertLessEqual(hook['timeout'], 15)

    def test_an_update_corrects_the_kit_commands_and_nothing_else(self):
        expected = self.corrected(self.write_what_an_older_kit_registered())
        for _ in range(2):  # the second update finds nothing to correct
            self.update('verification-warnings')
            for client, path in self.files.items():
                self.assertEqual(json.dumps(expected[client], indent=2, ensure_ascii=False) + '\n', path.read_text())
                self.assertEqual(0o640, path.stat().st_mode & 0o777)

    def test_the_default_update_corrects_an_older_warnings_hook_and_switches_none_on(self):
        manager = self.kit / 'verification-warnings/register.py'
        manager.parent.mkdir(parents=True)
        manager.write_text('# an older version\n')
        self.update('doc-harness,memory')
        self.assertFalse([path for path in self.files.values() if path.exists() and 'verification-warnings' in path.read_text()])
        self.assertEqual('# an older version\n', manager.read_text())
        expected = self.corrected(self.write_what_an_older_kit_registered())
        self.update('doc-harness,memory')
        self.assertEqual(expected, {client: json.loads(path.read_text()) for client, path in self.files.items()})
        self.assertEqual((ROOT / 'shared/scripts/verification_warnings_register.py').read_bytes(), manager.read_bytes())

    def test_a_kept_older_register_script_keeps_the_form_that_it_can_switch_off(self):
        self.write_what_an_older_kit_registered()
        manager = self.kit / 'verification-warnings/register.py'
        manager.parent.mkdir(parents=True)
        manager.write_text('# an older version\n')
        done = subprocess.run([sys.executable, str(ROOT / 'shared/scripts/repair_hooks.py'), 'claude'], check=True,
                              capture_output=True, text=True, env={**os.environ, 'HOME': str(self.home)})
        hooks = json.loads(self.files['claude'].read_text())['hooks']
        self.assertNotIn('exit 0', json.dumps(hooks['PreToolUse']))
        self.assertIn('router-hook.py; exit 0', json.dumps(hooks['UserPromptSubmit']))
        self.assertIn('can still stop the client', done.stderr)

    def test_the_register_script_knows_the_older_form(self):
        for enable, left in ((True, 2), (False, 0)):  # switched on, it has one hook for each of its two events
            with self.subTest(enable=enable), tempfile.TemporaryDirectory() as temporary, at_home(temporary):
                register, path = load('shared/scripts/verification_warnings_register.py'), Path(temporary, '.claude/settings.json')
                path.parent.mkdir()
                older = register.command('claude').removesuffix('; exit 0')
                path.write_text(json.dumps({'hooks': {'PreToolUse': [{'hooks': [{'type': 'command', 'command': older}]}]}}))
                self.assertTrue(register.enabled('claude'))
                register.mutate('claude', enable, False)
                self.assertEqual(left, path.read_text().count('verification-warnings.py'))
                self.assertEqual(enable, 'exit 0' in path.read_text() and register.enabled('claude'))


if __name__ == '__main__':
    unittest.main()
