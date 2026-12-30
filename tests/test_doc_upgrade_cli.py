"""Focused deterministic upgrade acceptance; no native clients or runtime claims."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pty
import select
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "shared/scripts"
SCOPE = "<!-- doc-scope:start -->\nScope: Disposable upgrade acceptance fixture.\n<!-- doc-scope:end -->\n"


class InitializeCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="doc-init-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "new project"
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(HOME=str(self.base), GIT_CONFIG_NOSYSTEM="1",
                        XDG_CONFIG_HOME=str(self.base / "config"))
        (self.base / ".gitconfig").write_text("[user]\nname = Fixture\nemail = fixture@example.invalid\n")
        self.command = [sys.executable, str(SCRIPTS / "doc-migrate.py"), "init", "--repo"]

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, text=True)

    def invoke(self, *args, root=None, expected=1, **overrides):
        result = subprocess.run([*self.command, root or self.root, "--json", *args],
                                cwd=self.base, env={**self.env, **overrides}, input="", text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def assert_initial_commit(self, title):
        self.assertEqual(self.git("branch", "--show-current"), "main\n")
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1\n")
        self.assertEqual(self.git("ls-tree", "--name-only", "HEAD"), "README.md\n")
        self.assertEqual(self.git("show", "HEAD:README.md"), f"# {title}\n")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("remote"), "")

    def test_chat_consent_and_literal_title(self):
        prompt = self.invoke()
        self.assertEqual(prompt["state"], "awaiting-authorization")
        self.assertEqual(prompt["default_name"], self.root.name)
        title = "Example $(touch unexpected) & 'Co'"
        name = f"--name={title}"
        self.invoke(name)
        self.invoke("--yes")
        self.assertEqual(list(self.root.iterdir()), [])
        result = self.invoke(name, "--yes", expected=0)
        self.assertEqual(result["state"], "initialized")
        self.assert_initial_commit(title)
        self.assertFalse((self.base / "unexpected").exists())
        self.invoke("--name=Replacement", "--yes")
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), result["head"])

    def terminal(self, answer, expected, before_answer=None):
        master, slave = pty.openpty()
        try:
            with subprocess.Popen([*self.command, self.root], cwd=self.base, env=self.env, stdin=slave,
                                  stdout=slave, stderr=slave) as proc:
                try:
                    os.write(master, b"\n")
                    output = b""
                    while b"[Y/n]" not in output:
                        self.assertTrue(select.select([master], [], [], 10)[0], output)
                        output += os.read(master, 4096)
                    self.assertIn(self.root.name.encode(), output)
                    if before_answer:
                        before_answer()
                    os.write(master, answer)
                    self.assertEqual(proc.wait(timeout=10), expected, output)
                finally:
                    if proc.poll() is None:
                        proc.kill()
        finally:
            os.close(slave)
            os.close(master)

    def test_terminal_requires_consent_before_using_default(self):
        for answer in (b"n\n", b"\x04"):
            self.terminal(answer, 1)
            self.assertEqual(list(self.root.iterdir()), [])
        self.terminal(b"y\n", 0)
        self.assert_initial_commit(self.root.name)

    def test_recheck_after_prompt_preserves_new_hidden_file(self):
        marker = self.root / ".keep"
        self.terminal(b"y\n", 1, lambda: marker.write_text("keep"))
        self.invoke("--name=Example", "--yes")
        self.assertEqual(list(self.root.iterdir()), [marker])
        self.assertEqual(marker.read_text(), "keep")

    def test_invalid_names_and_git_redirects_leave_target_empty(self):
        for title in (" ", "two\nlines", "../outside"):
            with self.subTest(title=title):
                self.invoke(f"--name={title}", "--yes")
        redirected = self.base / "elsewhere"
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            with self.subTest(key=key):
                self.invoke("--name=Example", "--yes", **{key: str(redirected)})
                self.assertFalse(redirected.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_symlink_unborn_and_nested_targets(self):
        alias = self.base / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.invoke("--name=Example", "--yes", root=alias)
        self.assertEqual(list(self.root.iterdir()), [])
        self.git("init", "-b", "existing")
        self.invoke("--name=Example", "--yes")
        self.assertEqual(self.git("symbolic-ref", "HEAD"), "refs/heads/existing\n")
        self.assertEqual(self.git("rev-list", "--all"), "")
        self.assertEqual(list(self.root.iterdir()), [self.root / ".git"])
        child = self.root / "child"
        child.mkdir()
        self.invoke("--name=Example", "--yes", root=child)
        self.assertEqual(list(child.iterdir()), [])

    def test_empty_git_folder_above_the_target_is_no_project(self):
        marker = self.base / ".git"
        marker.mkdir()
        self.assertEqual(self.invoke()["state"], "awaiting-authorization")
        (marker / "HEAD").write_text("broken")
        self.assertIn("existing Git project", json.dumps(self.invoke()))

    def test_failed_hook_preserves_partial_work(self):
        hook = self.base / "hooks/pre-commit"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\necho 'fixture refuses commit' >&2\nexit 1\n")
        hook.chmod(0o755)
        self.git("config", "--global", "core.hooksPath", str(hook.parent))
        failure = self.invoke("--name=Example", "--yes")
        self.assertEqual(failure["state"], "incomplete")
        self.assertIn("fixture refuses commit", str(failure))
        self.assertIn("git commit", str(failure))
        self.assertEqual(self.git("rev-list", "--all"), "")
        self.assertEqual((self.root / "README.md").read_text(), "# Example\n")


class UpgradeCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="doc-upgrade-cli-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        (self.root / "docs/execution-plans").mkdir(parents=True)
        (self.root / "AGENTS.md").write_text("# Project\n" + SCOPE + "Keep every operating rule.\n")
        (self.root / "docs/README.md").write_text(SCOPE)
        (self.root / "app.py").write_text("print('application unchanged')\n")
        self.git("init", "-b", "main")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        head = self.git("rev-parse", "HEAD").stdout.strip()
        (self.root / "docs/active-context.md").write_text(f"---\ndoc_baseline_commit: {head}\n---\n" + SCOPE + "## State now\nFixture.\n## Unresolved\nNone.\n## Next\nNone.\n")
        (self.root / "CLAUDE.md").write_bytes((ROOT / "shared/templates/legacy/v8/CLAUDE.md").read_bytes())
        (self.root / "docs/.doc-profile").write_text("harness_version = 8\nmode = leaf\nindex_file = AGENTS.md\nharness_file = CLAUDE.md\n")
        self.transaction = self.base / "transaction"

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, text=True, capture_output=True, check=True)

    def git_in(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=True)

    def tree(self):
        result = {}
        for base, directories, files in os.walk(self.root):
            if Path(base) == self.root:
                directories.remove(".git")
            for name in directories + files:
                path = Path(base) / name
                mode = path.lstat().st_mode
                payload = os.readlink(path) if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest() if stat.S_ISREG(mode) else ""
                result[str(path.relative_to(self.root))] = [mode, payload]
        return result

    def invoke(self, action, *args, expected=0):
        argv = [sys.executable, str(SCRIPTS / "doc-migrate.py"), action, "--repo", str(self.root), "--json", *map(str, args)]
        started = time.monotonic()
        proc = subprocess.run(argv, text=True, capture_output=True, timeout=20)
        log = os.environ.get("PA2S_UPGRADE_CLI_LOG")
        if log:
            with open(log, "a") as stream:
                stream.write(json.dumps({"test": self.id(), "argv": argv, "seconds": time.monotonic() - started, "exit": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}) + "\n")
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_default_upgrade_and_exact_rollback(self):
        before = self.tree()
        index_before = (self.root / ".git/index").read_bytes()
        for action in ("inspect", "dry-run"):
            result = self.invoke(action)
            self.assertTrue(result["ready"])
            self.assertEqual(result["compatibility"]["status"], "not-evaluated")
            self.assertEqual(before, self.tree())
            self.assertFalse(self.transaction.exists())
        self.assertEqual(self.invoke("apply", "--transaction", self.transaction)["state"], "applied")
        check = subprocess.run([sys.executable, str(SCRIPTS / "doc-check.py"), "--repo", str(self.root), "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertEqual(json.loads(check.stdout)["mechanical_gate"], "clean")
        manifest = json.loads((self.transaction / "manifest.json").read_text())
        self.assertEqual(manifest["compatibility"]["status"], "not-evaluated")
        self.assertEqual(self.invoke("inspect")["changes"], [])
        self.assertEqual(self.invoke("rollback", "--transaction", self.transaction)["state"], "rolled_back")
        self.assertEqual(before, self.tree())
        self.assertEqual(index_before, (self.root / ".git/index").read_bytes())

    def assert_v9_upgrade_preserves_project_and_profile_exactly(self, template, legacy, *, compatible):
        agents = self.root / "AGENTS.md"
        prefix = b"# Existing instructions\r\n\r\n"
        suffix = b"\r\n\r\n" + agents.read_bytes() + b"Keep historical path ~/.config/mrcall-ai-kit intact.\r\n"
        agents.write_bytes(prefix + legacy + suffix)
        agents.chmod(0o640)
        profile = self.root / "docs/.doc-profile"
        profile.write_bytes(b"# Retain exactly\r\nharness_version  =  9\r\nmode = leaf\r\nindex_file = AGENTS.md\r\n")
        profile.chmod(0o600)
        (self.root / "CLAUDE.md").unlink()
        before = self.tree()
        index_before = (self.root / ".git/index").read_bytes()
        check = subprocess.run([sys.executable, str(SCRIPTS / "doc-check.py"), "--repo", str(self.root), "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(check.returncode, 0 if compatible else 1, check.stdout + check.stderr)
        self.assertEqual(self.tree(), before)
        for action in ("inspect", "dry-run"):
            result = self.invoke(action)
            self.assertEqual(result["from_version"], 9)
            self.assertEqual(result["to_version"], 9)
            self.assertEqual(result["changes"], ["AGENTS.md"])
            self.assertEqual(self.tree(), before)
            self.assertFalse(self.transaction.exists())
        applied = self.invoke("apply", "--transaction", self.transaction)
        self.assertEqual(applied["state"], "applied")
        self.assertEqual(applied["changes"], ["AGENTS.md"])
        self.assertEqual(agents.read_bytes(), prefix + template + suffix)
        self.assertEqual(stat.S_IMODE(agents.stat().st_mode), 0o640)
        self.assertEqual(self.tree()["docs/.doc-profile"], before["docs/.doc-profile"])
        self.assertEqual((self.root / ".git/index").read_bytes(), index_before)
        self.assertEqual(self.invoke("inspect")["changes"], [])
        check = subprocess.run([sys.executable, str(SCRIPTS / "doc-check.py"), "--repo", str(self.root), "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertEqual(self.invoke("rollback", "--transaction", self.transaction)["state"], "rolled_back")
        self.assertEqual(self.tree(), before)

    def test_v9_legacy_path_upgrade_preserves_project_and_profile_exactly(self):
        template, previous = self.environment_block_versions()
        legacy = previous.replace(b"$HOME/.config/pa2s}", b"$HOME/.config/mrcall-ai-kit}")
        self.assertEqual(hashlib.sha256(legacy).hexdigest(), "63f2c7519ba56b5b5a5e467d01db4ddb650e32ccfae9d3044cb1097380683d34")
        self.assert_v9_upgrade_preserves_project_and_profile_exactly(template, legacy, compatible=False)

    def test_v9_previous_environment_block_is_compatible_and_explicitly_upgradable(self):
        template, previous = self.environment_block_versions()
        self.assert_v9_upgrade_preserves_project_and_profile_exactly(template, previous, compatible=True)

    def test_v9_prebrand_block_is_compatible_and_explicitly_upgradable(self):
        template, _ = self.environment_block_versions()
        prebrand = template.replace(b"<!-- pa2s:", b"<!-- mrcall-ai-kit:").replace(
            b"${PA2S_HOME:-$HOME/.config/pa2s}", b"${PA2S_HOME:-${MRCALL_KIT_HOME:-$HOME/.config/pa2s}}",
        )
        self.assertEqual(hashlib.sha256(prebrand).hexdigest(), "1c1cc934cabe4779a41dbb8a4863a005bc37a6e0ab3cebe9ea41e3f01c76cb55")
        self.assert_v9_upgrade_preserves_project_and_profile_exactly(template, prebrand, compatible=True)

    def environment_block_versions(self):
        template = (ROOT / "shared/templates/AGENTS.block.md").read_bytes().rstrip(b"\n")
        previous = template.replace(b"<!-- pa2s:", b"<!-- mrcall-ai-kit:").replace(
            b"${PA2S_HOME:-$HOME/.config/pa2s}", b"${MRCALL_KIT_HOME:-$HOME/.config/pa2s}",
        )
        self.assertEqual(hashlib.sha256(previous).hexdigest(), "6fea65231f0e861b04c3d66264b8b5d55cc26322d7eb3e86aae55dae1a675a60")
        return template, previous

    def test_v9_legacy_path_block_customized_or_malformed_refuses(self):
        _, previous = self.environment_block_versions()
        legacy = previous.replace(b"$HOME/.config/pa2s}", b"$HOME/.config/mrcall-ai-kit}")
        agents = self.root / "AGENTS.md"
        project = agents.read_bytes()
        (self.root / "CLAUDE.md").unlink()
        (self.root / "docs/.doc-profile").write_text("harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\n")
        for block in (previous.replace(b"Use this v9 entry", b"Custom v9 entry"),
                      legacy.replace(b"Use this v9 entry", b"Custom v9 entry"),
                      legacy.split(b"<!-- mrcall-ai-kit:delivery:end -->")[0],
                      legacy + b"\n" + legacy):
            with self.subTest(block_sha256=hashlib.sha256(block).hexdigest()):
                agents.write_bytes(block + b"\n\n" + project)
                before = self.tree()
                result = self.invoke("apply", "--transaction", self.transaction, expected=1)
                self.assertFalse(result["ready"])
                self.assertEqual(self.tree(), before)
                self.assertFalse(self.transaction.exists())

    def test_mechanical_repair_and_retry(self):
        plan = self.root / "docs/execution-plans/2026-10-08-fixture.md"
        plan.write_text("---\nstatus: done\n---\n# Finished fixture\nAll work finished.\n")
        (self.root / "README.md").write_text("[Instructions](CLAUDE.md)\n")
        before = self.tree()
        result = self.invoke("apply", "--transaction", self.transaction, expected=1)
        self.assertEqual(result["next_action"]["operation"], "repair-target-documentation")
        self.assertIn("PLAN STATUS", result["mechanical_validation"]["violations"])
        self.assertIn("DEAD LINKS", result["mechanical_validation"]["violations"])
        self.assertEqual(before, self.tree())
        self.assertFalse(self.transaction.exists())
        plan.write_text("---\nstatus: completed\n---\n# Finished fixture\nAll work finished.\n")
        (self.root / "README.md").write_text("[Instructions](AGENTS.md)\n")
        self.assertTrue(self.invoke("inspect")["ready"])

    def test_supplied_invalid_report_and_foreign_ownership_refuse(self):
        report = self.base / "bad-report.json"
        report.write_text('{"schema_version":1,"repo":"/wrong-target"}')
        before = self.tree()
        result = self.invoke("apply", "--compatibility", report, "--transaction", self.transaction, expected=1)
        self.assertEqual(result["next_action"]["operation"], "review-supplied-compatibility")
        self.assertEqual(before, self.tree())
        self.assertFalse(self.transaction.exists())
        (self.root / "CLAUDE.md").write_text("Foreign instructions; preserve me.\n")
        before = self.tree()
        result = self.invoke("apply", "--transaction", self.transaction, expected=1)
        self.assertEqual(result["next_action"]["operation"], "request-claude-adoption")
        self.assertEqual(result["state"], "awaiting-authorization")
        self.assertTrue(result["next_action"]["approval_required"])
        self.assertEqual(before, self.tree())
        self.assertFalse(self.transaction.exists())

    def test_custom_claude_consent_apply_and_exact_rollback(self):
        custom = self.root / "CLAUDE.md"
        custom.write_text("# Project rules\nKeep the invoice rounding rule.\n")
        custom.chmod(0o640)
        before_consent = self.tree()
        request = self.invoke("inspect", expected=1)
        approved = request["next_action"]["sha256"]
        self.assertEqual(approved, hashlib.sha256(custom.read_bytes()).hexdigest())
        self.assertEqual(before_consent, self.tree())
        self.assertFalse(self.transaction.exists())
        # Simulate the operator-approved preservation proposal, outside the
        # helper transaction; managed rollback preserves this separate repair.
        with (self.root / "AGENTS.md").open("a") as stream:
            stream.write("\nKeep the invoice rounding rule.\n")
        prepared = self.tree()
        for action in ("inspect", "dry-run"):
            result = self.invoke(action, "--adopt-claude-sha256", approved)
            self.assertTrue(result["ready"])
            self.assertEqual(prepared, self.tree())
        result = self.invoke("apply", "--adopt-claude-sha256", approved, "--transaction", self.transaction)
        self.assertEqual(result["state"], "applied")
        self.assertFalse(custom.exists())
        self.assertIn("Keep the invoice rounding rule.", (self.root / "AGENTS.md").read_text())
        manifest = json.loads((self.transaction / "manifest.json").read_text())
        self.assertEqual(manifest["claude_adoption"]["sha256"], approved)
        check = subprocess.run([sys.executable, str(SCRIPTS / "doc-check.py"), "--repo", str(self.root), "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.invoke("rollback", "--transaction", self.transaction)
        self.assertEqual(prepared, self.tree())

    def test_adoption_cannot_bypass_stale_absent_symlink_or_sidecar(self):
        custom = self.root / "CLAUDE.md"
        custom.write_text("Custom project instructions.\n")
        approved = self.invoke("inspect", expected=1)["next_action"]["sha256"]
        custom.write_text("Changed after proposal.\n")
        before = self.tree()
        result = self.invoke("apply", "--adopt-claude-sha256", approved, "--transaction", self.transaction, expected=1)
        self.assertIn("stale", result["reasons"][0])
        self.assertEqual(before, self.tree())
        self.assertFalse(self.transaction.exists())
        custom.unlink()
        before = self.tree()
        self.invoke("apply", "--adopt-claude-sha256", approved, "--transaction", self.transaction, expected=1)
        self.assertEqual(before, self.tree())
        custom.symlink_to("AGENTS.md")
        before = self.tree()
        self.invoke("apply", "--adopt-claude-sha256", approved, "--transaction", self.transaction, expected=1)
        self.assertEqual(before, self.tree())
        custom.unlink()
        custom.write_text("Custom project instructions.\n")
        (self.root / "CLAUDE.local.md").write_text("Preserve this unrelated file.\n")
        before = self.tree()
        self.invoke("apply", "--adopt-claude-sha256", approved, "--transaction", self.transaction, expected=1)
        self.assertEqual(before, self.tree())
        self.assertFalse(self.transaction.exists())

    def test_meta_child_data_remains_opaque(self):
        child = self.root / "child"
        child.mkdir()
        (child / ".git").mkdir()
        os.mkfifo(child / "runtime.pipe")
        with (self.root / "AGENTS.md").open("a") as stream:
            stream.write("\n## Services\n\n| Service | Path |\n|---|---|\n| Child | `child/` |\n")
        (self.root / "docs/.doc-profile").write_text("harness_version = 8\nmode = meta\nindex_file = AGENTS.md\nharness_file = CLAUDE.md\n")
        before = self.tree()
        self.assertTrue(self.invoke("inspect")["ready"])
        self.assertTrue(self.invoke("dry-run")["ready"])
        self.assertEqual(self.invoke("apply", "--transaction", self.transaction)["state"], "applied")
        check = subprocess.run([sys.executable, str(SCRIPTS / "doc-check.py"), "--repo", str(self.root), "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertEqual(self.invoke("rollback", "--transaction", self.transaction)["state"], "rolled_back")
        self.assertEqual(before, self.tree())

    def test_sibling_links_survive_cli_migration_and_rollback(self):
        """A real workspace sibling — the case the brief
        `docs/briefs/2026-11-06-migration-sibling-links.md` exists to support
        (mrcall-cs's own links to sibling HB docs and cs-kernel) — is itself a
        Git repository that tracks the referenced file; staging must present
        that real repository state, not the staging mirror's own, so the gate
        stays clean through inspect/dry-run/apply/rollback."""
        sibling = self.base / "shared"
        sibling.mkdir()
        target = sibling / "guide.md"
        target.write_text("Sibling documentation must stay unchanged.\n")
        target.chmod(0o640)
        self.git_in(sibling, "init", "-b", "main")
        self.git_in(sibling, "add", "guide.md")
        self.git_in(sibling, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "sibling fixture")
        (self.root / "README.md").write_text("[Guide](../shared/guide.md)\n")
        (self.root / "docs/README.md").write_text(SCOPE + "[Guide](../../shared/guide.md)\n")
        before = self.tree()
        sibling_before = (target.read_bytes(), target.stat().st_mode)
        for action in ("inspect", "dry-run"):
            self.assertTrue(self.invoke(action)["ready"])
            self.assertEqual(before, self.tree())
            self.assertEqual(list(self.base.glob(".doc-migrate-stage-*")), [])
        self.assertEqual(self.invoke("apply", "--transaction", self.transaction)["state"], "applied")
        check = subprocess.run([sys.executable, str(SCRIPTS / "doc-check.py"), "--repo", str(self.root), "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.invoke("rollback", "--transaction", self.transaction)
        self.assertEqual(before, self.tree())
        self.assertEqual(sibling_before, (target.read_bytes(), target.stat().st_mode))
        self.assertEqual(list(self.base.glob(".doc-migrate-stage-*")), [])

    def test_sibling_outside_any_git_repository_is_reported_by_gate_and_inspection(self):
        """A sibling that is NOT itself a Git repository — unlike the
        realistic case above — is the maintainer's-machine-only reference
        the rule exists to catch, whether read through the plain gate or
        through migration's own inspection, with a message a user can act on
        (name the broken link and its target)."""
        sibling = self.base / "shared"
        sibling.mkdir()
        target = sibling / "guide.md"
        target.write_text("Sibling documentation with no Git repository of its own.\n")
        (self.root / "README.md").write_text("[Guide](../shared/guide.md)\n")
        gate = subprocess.run([sys.executable, str(SCRIPTS / "doc-check.py"), "--repo", str(self.root), "--json"], capture_output=True, text=True, timeout=20)
        self.assertEqual(gate.returncode, 1, gate.stdout + gate.stderr)
        gate_result = json.loads(gate.stdout)
        self.assertEqual(
            gate_result["violations"]["DEAD LINKS"],
            ["README.md → link target is not tracked by Git: (../shared/guide.md)"],
        )
        inspection = self.invoke("inspect", expected=1)
        self.assertFalse(inspection["ready"])
        self.assertEqual(
            inspection["mechanical_validation"]["violations"]["DEAD LINKS"],
            ["README.md → link target is not tracked by Git: (../shared/guide.md)"],
        )
        self.assertEqual(inspection["next_action"]["operation"], "repair-target-documentation")

    def test_missing_sibling_refuses_without_mutation(self):
        (self.root / "README.md").write_text("[Missing](../shared/absent.md)\n")
        before = self.tree()
        for action in ("inspect", "apply"):
            result = self.invoke(action, "--transaction", self.transaction, expected=1)
            self.assertIn("DEAD LINKS", result["mechanical_validation"]["violations"])
            self.assertEqual(before, self.tree())
            self.assertFalse(self.transaction.exists())
            self.assertEqual(list(self.base.glob(".doc-migrate-stage-*")), [])

    def test_backreferences_cannot_use_live_retired_preimage(self):
        alias = self.base / "retired-link"
        alias.symlink_to(self.root / "CLAUDE.md")
        for target in ("../repo/CLAUDE.md", str(self.root / "CLAUDE.md"), "../retired-link"):
            with self.subTest(target=target):
                (self.root / "README.md").write_text(f"[Retired]({target})\n")
                before = self.tree()
                result = self.invoke("apply", "--transaction", self.transaction, expected=1)
                self.assertIn("DEAD LINKS", result["mechanical_validation"]["violations"])
                self.assertEqual(before, self.tree())
                self.assertFalse(self.transaction.exists())
                self.assertEqual(list(self.base.glob(".doc-migrate-stage-*")), [])
        (self.root / "README.md").write_text("[Retained](../repo/AGENTS.md)\n")
        self.assertTrue(self.invoke("dry-run")["ready"])

    def test_stage_allocation_failure_is_precise_and_preserves_tree(self):
        spec = importlib.util.spec_from_file_location("migration_stage_test", SCRIPTS / "doc-migrate.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        before = self.tree()
        with mock.patch.object(module.tempfile, "TemporaryDirectory", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(module.Refusal, "cannot create migration staging beside"):
                module.validate_stage(self.root, [], str(self.root / ".git"))
        self.assertEqual(before, self.tree())

    def test_existing_root_alias_cannot_hide_retired_claude(self):
        (self.root / "alias.md").symlink_to("CLAUDE.md")
        (self.root / "README.md").write_text("[Instructions](alias.md)\n")
        result = self.invoke("inspect", expected=1)
        self.assertIn("DEAD LINKS", result["mechanical_validation"]["violations"])
        self.assertEqual(os.readlink(self.root / "alias.md"), "CLAUDE.md")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--installed", action="store_true")
    options, remaining = parser.parse_known_args()
    if options.installed:
        SCRIPTS = Path(os.environ.get("PA2S_HOME", str(Path.home() / ".config/pa2s")))
    unittest.main(argv=[sys.argv[0], *remaining])
