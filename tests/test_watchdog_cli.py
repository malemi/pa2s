"""The watchdog client's command line against an isolated home and an OpenCode session database."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

CLI = Path(__file__).resolve().parents[1] / 'opencode/skills/orchestrator/scripts/watchdog-cli'


class WatchdogCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)

    def cli(self, *arguments):
        result = subprocess.run([sys.executable, str(CLI), *arguments], capture_output=True, text=True,
                                env=dict(os.environ, HOME=str(self.home)), timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_status_reports_the_worker_session_that_matches_the_task(self):
        registered = Path(self.cli('register', 'build')['path'])
        self.assertEqual(self.cli('status', 'build'), {'found': False, 'task_id': 'build'})

        now = time.time()
        task = json.loads(registered.read_text())
        task['created_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - 600))
        registered.write_text(json.dumps(task))
        database = self.home / '.local/share/opencode/opencode.db'
        database.parent.mkdir(parents=True)
        connection = sqlite3.connect(database)
        self.addCleanup(connection.close)
        connection.execute('CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, agent TEXT, model TEXT, '
                           'cost REAL, time_created INTEGER, time_updated INTEGER)')
        connection.execute('INSERT INTO session VALUES (?, ?, ?, ?, ?, ?, ?)', (
            'worker', 'lead', 'execute', json.dumps({'id': 'fixture-model', 'providerID': 'fixture'}), 0.25,
            int((now - 300) * 1000), int(now * 1000)))
        connection.commit()

        running = self.cli('status', 'build')
        elapsed = running.pop('elapsed_s')
        self.assertEqual(running, {'found': True, 'task_id': 'build', 'session_id': 'worker', 'agent': 'execute',
                                   'model': 'fixture-model', 'cost': 0.25, 'is_alive': True})
        self.assertGreaterEqual(elapsed, 299.9)
        self.assertLess(elapsed, 360)

        connection.execute('UPDATE session SET time_updated = ?', (int((now - 120) * 1000),))
        connection.commit()
        self.assertFalse(self.cli('status', 'build')['is_alive'])


if __name__ == '__main__':
    unittest.main()
