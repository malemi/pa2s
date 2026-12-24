"""The lead reminder, run through the exact command that an installed copy registers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FOREIGN = {'PostToolBatch': [{'hooks': [{'type': 'command', 'command': 'foreign-sentinel'}]}]}


class LeadReminderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.home = Path(cls.temp.name)
        cls.env = {'HOME': str(cls.home), 'PATH': os.environ['PATH'], 'CLAUDE_CODE_SESSION_ATTENDED': '1'}
        cls.settings = cls.home / '.claude/settings.json'
        cls.settings.parent.mkdir(parents=True)
        cls.settings.write_text(json.dumps({'hooks': FOREIGN}))
        cls.kit = cls.home / '.config/mrcall-ai-kit/verification-warnings'
        cls.counts = cls.kit / 'state/lead-reminder'
        cls.shell('bash', ROOT / 'install.sh', '--environment', 'claude', '--features', 'verification-warnings',
                  '--mode', 'copy', '--on-exist', 'overwrite', '--yes')

    @classmethod
    def shell(cls, *argv):
        result = subprocess.run([str(a) for a in argv], env=cls.env, cwd=ROOT, capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        return result.stdout

    def switch(self, action, notice='lead-reminder'):
        return self.shell(sys.executable, self.kit / 'register.py', 'claude', action, '--notice', notice)

    def hooks(self):
        return json.loads(self.settings.read_text())['hooks']

    def setUp(self):
        self.switch('on')
        self.command = self.hooks()['PostToolBatch'][1]['hooks'][0]['command']
        self.addCleanup(self.switch, 'off')

    def send(self, event, attended='1', **payload):
        result = subprocess.run(['sh', '-c', self.command], text=True, capture_output=True,
                                input=json.dumps({'hook_event_name': event, 'session_id': 'lead', **payload}),
                                env={**self.env, 'CLAUDE_CODE_SESSION_ATTENDED': attended})
        self.assertEqual((0, ''), (result.returncode, result.stderr))
        return json.loads(result.stdout)['hookSpecificOutput']['additionalContext'] if result.stdout else ''

    def operator(self, prompt='why is it off?'):
        self.assertEqual('', self.send('UserPromptSubmit', prompt=prompt))

    def batch(self, count=1, tool='Bash', response='x', **payload):
        calls = [{'tool_name': tool, 'tool_input': {}, 'tool_response': response}] * count
        return self.send('PostToolBatch', tool_calls=calls, **payload)

    def test_each_limit_alone_reminds_once_per_operator_message(self):
        self.operator()
        self.assertEqual('', self.batch(19))
        text = self.batch()
        self.assertIn('docs/README.md', text)
        self.assertIn('worker', text)
        self.assertEqual('', self.batch(30))
        self.operator('<task-notification>done</task-notification>')
        self.assertEqual('', self.batch(30))
        self.operator()
        self.assertEqual('', self.batch(response='x' * 59_999))
        self.assertIn('60,000', self.batch(response=[{'type': 'text', 'text': 'x'}]))

    def test_silent_when_it_is_not_the_operators_session_doing_the_work(self):
        self.assertEqual('', self.batch(30), 'no operator message on record')
        self.operator()
        self.assertEqual('', self.batch(30, agent_id='worker'))
        self.assertEqual('', self.batch(30, attended='0'))
        self.assertEqual('', self.batch(30, tool='TaskOutput'))
        self.assertEqual('[0, 0]', (self.counts / 'lead').read_text())
        for tool in ('Agent', 'SendMessage'):
            self.operator()
            self.assertEqual('', self.batch(tool=tool))
            self.assertEqual('', self.batch(30))
        self.operator()
        (self.counts / 'lead').write_text('{damaged')
        self.assertEqual('', self.batch(30))

    def test_a_broken_script_can_neither_end_nor_hold_a_turn(self):
        self.assertEqual([1, 1], [self.hooks()[event][-1]['hooks'][0]['timeout'] for event in ('PostToolBatch', 'UserPromptSubmit')])
        script = self.kit / 'claude/lead-reminder.py'
        content = script.read_text()
        self.addCleanup(script.write_text, content)
        script.unlink()
        self.operator()

    def test_switches_are_independent_and_uninstall_leaves_only_foreign_hooks(self):
        self.operator()
        self.switch('on', 'verification-warnings')
        self.switch('off')
        self.assertFalse(self.counts.exists())
        self.assertEqual({'PostToolBatch', 'PreToolUse', 'SessionEnd'}, set(self.hooks()))
        self.assertIn('dormant', self.switch('status'))
        self.switch('on')
        self.switch('off', 'verification-warnings')
        self.assertIn('registered', self.switch('status'))
        self.operator()
        self.switch('unregister')
        self.assertEqual(FOREIGN, self.hooks())
        self.assertFalse(self.counts.exists())


if __name__ == '__main__':
    unittest.main()
