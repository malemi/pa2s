#!/usr/bin/env python3
"""`status` for both the scope guard and verification-warnings registers must
say plainly that it reports what the kit registered, not what the client
loaded — no static check from outside the client can tell the two apart.
On a Python that has no TOML parser, `recall status` must say that it cannot
read Codex's trust record, and the help must still list Codex's agents."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCOPE_GUARD_REGISTER = ROOT / "shared" / "scripts" / "scope_guard_register.py"
VERIFICATION_WARNINGS_REGISTER = ROOT / "shared" / "scripts" / "verification_warnings_register.py"
SESSION_RECALL = ROOT / "shared" / "scripts" / "session_recall.py"
AI_HELP = ROOT / "shared" / "scripts" / "ai-help.sh"
NOTE = "reports what the kit registered, not what the client loaded"


class RegisterStatusWordingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def status(self, script: Path, runtime: str) -> str:
        result = subprocess.run(
            ["python3", str(script), runtime, "status"],
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
            text=True, capture_output=True, check=True,
        )
        return result.stdout.strip()

    def test_scope_guard_status_states_registration_not_loading(self) -> None:
        self.assertIn(NOTE, self.status(SCOPE_GUARD_REGISTER, "claude"))

    def test_verification_warnings_status_states_registration_not_loading(self) -> None:
        self.assertIn(NOTE, self.status(VERIFICATION_WARNINGS_REGISTER, "claude"))


class WithoutTomllibTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        (self.home / ".codex").mkdir()
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin"}
        # `None` in sys.modules makes `import tomllib` fail, as it does on Python before 3.11.
        blocker = self.home / "blocker"
        blocker.mkdir()
        (blocker / "sitecustomize.py").write_text("import sys; sys.modules['tomllib'] = None\n", encoding="utf-8")
        self.old_python = dict(self.env, PYTHONPATH=str(blocker))

    def run_kit(self, *command: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(command, env=env, text=True, capture_output=True, check=True)

    def test_recall_status_does_not_call_hooks_untrusted_when_it_cannot_read_the_record(self) -> None:
        project = self.home / "project"
        entry = self.home / ".config" / "mrcall-ai-kit" / "recall"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(SESSION_RECALL)
        (self.home / ".codex" / "config.toml").write_text('model = "any"\n', encoding="utf-8")
        self.run_kit("git", "init", "-q", str(project), env=self.env)
        self.run_kit("python3", str(entry), "on", "codex", env=self.old_python)
        status = self.run_kit(
            "python3", str(entry), "--project", str(project), "--json", "status", env=self.old_python)
        todo = json.loads(status.stdout)["activation"]["codex"]["todo"]
        self.assertEqual(len(todo), 1, todo)
        self.assertIn("trust record cannot be read on this Python", todo[0])

    def test_help_shows_the_same_row_for_every_codex_agent(self) -> None:
        agents = self.home / ".codex" / "agents"
        shutil.copytree(ROOT / "codex" / "agents", agents)
        shipped = len(list(agents.glob("*.toml")))
        (agents / "own.toml").write_text(
            "name = 'own'\n"
            'model = "some-model"  # a comment\n'
            r'description = "Says \"hi\"."' "\n"
            '[mcp_servers.example]\nname = "not the agent"\n', encoding="utf-8")
        without = self.run_kit("bash", str(AI_HELP), env=self.old_python)
        self.assertEqual(without.stderr, "")
        self.assertEqual(without.stdout.count("| inherits session model |"), shipped)
        self.assertIn('| own | some-model | Says "hi". |', without.stdout)
        self.assertEqual(without.stdout, self.run_kit("bash", str(AI_HELP), env=self.env).stdout)


if __name__ == "__main__":
    unittest.main()
