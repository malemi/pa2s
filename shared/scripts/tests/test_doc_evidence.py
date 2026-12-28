"""Completion CLI mechanics with fixture attestations, not model-judgment proof."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
CHECKER = SCRIPTS / "doc-check.py"
SHARED = SCRIPTS.parent
HANG = 300  # Ends a test that would wait for ever; nothing asserted depends on it.
SCOPE = "<!-- doc-scope:start -->\nScope: Fixture routing and current state.\n<!-- doc-scope:end -->\n"
UPDATE_COMMAND = "curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        # Neither the kit installed on this machine nor the session that runs the tests takes part.
        for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "MRCALL_KIT_MEMORY_HOME", "PA2S_MEMORY_HOME", "MRCALL_KIT_HOME", "PA2S_HOME"):
            if name in os.environ:
                self.addCleanup(os.environ.__setitem__, name, os.environ.pop(name))
        environment = mock.patch.dict(os.environ, {"HOME": str(self.base / "home"), "PA2S_HOME": str(self.base / "kit")})
        environment.start()
        self.addCleanup(environment.stop)
        self.root = self.base / "repo"
        (self.root / "docs/execution-plans").mkdir(parents=True)
        (self.root / "docs/briefs").mkdir()
        (self.root / "src").mkdir()
        (self.root / "src/tool.py").write_text("print('real fixture CLI')\n")
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("add", ".")
        self.git("commit", "-m", "initial source")
        initial = self.git("rev-parse", "HEAD").stdout.strip()
        (self.root / "AGENTS.md").write_bytes((SHARED / "templates/AGENTS.block.md").read_bytes() + SCOPE.encode())
        (self.root / "docs/.doc-profile").write_text("harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\n")
        (self.root / "docs/README.md").write_text(SCOPE + "[Contract](contract.md)\n")
        (self.root / "docs/active-context.md").write_text(f"---\ndoc_baseline_commit: {initial}\ndoc_baseline_date: 2026-01-01\n---\n" + SCOPE + "## State now\nWorking fixture.\n## Unresolved\nNone.\n## Next\nNone.\n")
        (self.root / "docs/contract.md").write_text("# Contract\nThe tool prints real fixture CLI.\n")
        (self.root / "docs/briefs/task.md").write_text("# Brief\nPreserve the fixture CLI.\n")
        (self.root / "docs/execution-plans/task.md").write_text("---\nstatus: active\n---\n# Plan\nM1: Verify fixture.\n")
        self.git("add", ".")
        self.git("commit", "-m", "fixture documentation")
        self.task = "fixture-task"
        self.context = "lead-context-1"
        self.sequence = 0
        self.workflows = {}
        for key, source in {"doc_start": SHARED / "commands/doc-start.md", "doc_end": SHARED / "commands/doc-end.md", "doc_critic": SHARED / "skills/doc-critic/SKILL.md"}.items():
            path = self.base / (key + ".md")
            shutil.copyfile(source, path)
            self.workflows[key] = str(path)
        self.config = {"kind": "documentation", "scope": ["src", "docs", "AGENTS.md"], "base": self.git("rev-parse", "HEAD").stdout.strip(), "workflows": self.workflows}
        self.documents = ["AGENTS.md", "docs/README.md", "docs/active-context.md", "docs/.doc-profile", "docs/contract.md"]

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, text=True, capture_output=True, check=True)

    def input_file(self, data):
        self.sequence += 1
        path = self.base / f"input-{self.sequence}.json"
        path.write_text(json.dumps(data))
        return path

    def command(self, action, data=None, *, context=True, phase=None):
        argv = [sys.executable, str(CHECKER), "--repo", str(self.root), "--completion", action, "--task", self.task, "--json"]
        if data is not None:
            argv += ["--input", str(self.input_file(data))]
        if context:
            argv += ["--context-id", self.context]
        if phase:
            argv += ["--phase", phase]
        return argv

    def call(self, action, data=None, *, expected=0, context=True, phase=None, env=None):
        argv = self.command(action, data, context=context, phase=phase)
        result = subprocess.run(argv, text=True, capture_output=True, env=env, timeout=HANG)
        log = os.environ.get("PA2S_COMPLETION_TEST_LOG")
        if log:
            with open(log, "a") as handle:
                handle.write(json.dumps({"test": self.id(), "argv": argv, "exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr}) + "\n")
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def initialize(self, kind="documentation", transition=False):
        self.config["kind"] = kind
        if kind == "development":
            self.config["reviews"] = {"brief": "docs/briefs/task.md", "plan": "docs/execution-plans/task.md", "milestones": {"M1": "docs/execution-plans/task.md"}}
        if transition:
            self.config["plan_transition"] = {"path": "docs/execution-plans/task.md", "from": "active", "to": "completed"}
        return self.call("init", self.config)

    def orient(self):
        return self.call("attest", {"obligation": "startup", "producer": "lead", "documents": self.documents, "context_id": self.context, "available": True})

    def lead_closure(self, impact=True):
        self.orient()
        self.call("attest", {"obligation": "impact", "producer": "lead", "doc_impact": impact, "affected_docs": ["docs/contract.md"] if impact else [], "reason": "Fixture impact decision; no real model judgment claimed.", "work_trace": "fixture brief and plan"})
        if self.config["kind"] != "fastpath" or impact:
            self.call("attest", {"obligation": "reconciliation", "producer": "lead", "reason": "Fixture content reconciled."})

    def record(self):
        directory = Path(self.git("rev-parse", "--absolute-git-dir").stdout.strip())
        return directory / "doc-completion" / (self.task + ".json")

    def envelope(self, gate="critic", outcome="APPROVED", shape="pass", deferrals=None):
        current = self.call("snapshot")
        self.sequence += 1
        report = self.base / f"fixture-report-{self.sequence}.txt"
        report.write_text(f"Fixture-only {gate} result {outcome}; simulated judgment for gate mechanics.\n")
        value = {"schema_version": 1, **current["binding"], "snapshot": current["snapshot"], "producer": "fixture-" + gate,
                 "gate_kind": gate, "outcome": outcome, "reviewed_docs": ["docs/contract.md", "docs/active-context.md"],
                 "shape": shape, "deferrals": deferrals or [], "report": str(report)}
        if gate == "critic":
            value["skill"] = "doc-critic"
        if gate == "final-review":
            value["evidence_digest"] = current["evidence_digest"]
            record = json.loads(self.record().read_text())
            value["approved_versions"] = [
                {"gate_key": key, "source": previous["source"], "approved_sha256": previous["artifact"]["sha256"],
                 "current_sha256": sha(self.root / previous["source"]), "scope_preserved": True,
                 "substantive_changes": False, "comparison_reason": "Fixture comparison of approved scope and current progress."}
                for key, previous in record["results"].items() if "artifact" in previous]
        return value

    def prior_reviews(self):
        current = self.call("snapshot")
        for gate, gate_id, source in (("brief-review", "brief", "docs/briefs/task.md"), ("plan-review", "plan", "docs/execution-plans/task.md"), ("milestone-review", "M1", "docs/execution-plans/task.md")):
            self.sequence += 1
            approved = self.base / f"approved-{self.sequence}.md"
            shutil.copyfile(self.root / source, approved)
            report = self.base / f"prior-report-{self.sequence}.txt"
            report.write_text("Fixture approved-version review; no real semantic evidence.\n")
            self.call("result", {"schema_version": 1, **current["binding"], "scope_digest": current["scope_digest"], "gate_kind": gate,
                                 "gate_id": gate_id, "source": source, "artifact": {"path": str(approved), "sha256": sha(approved)},
                                 "producer": "fixture-reviewer", "outcome": "APPROVED", "deferrals": [], "report": str(report)})

    def close(self, initialize=True, kind="documentation", impact=True, final=True, transition=False):
        if initialize:
            self.initialize(kind, transition)
            if kind == "development":
                self.prior_reviews()
        self.lead_closure(impact)
        if kind in {"development", "fastpath"}:
            self.call("focused", {"argv": [sys.executable, "src/tool.py"]})
        if kind != "fastpath" or impact:
            self.call("mechanical")
            self.call("result", self.envelope())
        if kind == "development" and final:
            self.call("check", phase="pre-review")
            self.call("result", self.envelope("final-review"))
        return self.call("check") if kind != "development" or final else self.call("check", expected=1)


class CompletionTests(Fixture):
    def test_documentation_completion_and_metadata_only_finalization(self):
        self.initialize()
        self.lead_closure()
        self.call("mechanical")
        self.assertIn("critic", self.call("check", expected=1)["pending"])
        self.call("result", self.envelope())
        self.call("check")
        record = json.loads(self.record().read_text())
        self.assertEqual(record["results"]["mechanical"]["exit_status"], 0)
        self.assertNotIn("stdout", record["results"]["mechanical"])
        self.assertNotIn("Fixture-only", self.record().read_text())
        result = self.call("finalize")
        self.assertEqual(result["state"], "finalized")
        self.assertEqual(result["baseline"], self.git("rev-parse", "HEAD").stdout.strip())
        self.call("check")
        self.assertEqual(self.call("finalize")["state"], "already-finalized")
        with (self.root / "docs/active-context.md").open("a") as handle:
            handle.write("Changed body after review.\n")
        self.assertIn("stale", " ".join(self.call("check", expected=1)["reasons"]))

    def test_development_requires_prior_gates_final_review_and_comparison(self):
        self.initialize("development", True)
        self.lead_closure()
        self.call("focused", {"argv": [sys.executable, "src/tool.py"]})
        self.call("mechanical")
        self.call("result", self.envelope())
        missing = self.call("check", phase="pre-review", expected=1)
        self.assertIn("brief-review", missing["pending"])
        self.assertIn("plan-review", missing["pending"])
        self.assertIn("milestone-review:M1", missing["pending"])
        self.prior_reviews()
        with (self.root / "docs/execution-plans/task.md").open("a") as handle:
            handle.write("\nProgress: M1 fixture command passed.\n")
        self.close(initialize=False, kind="development", final=False)
        prereview = self.call("check", phase="pre-review")
        self.assertNotIn("final-review", prereview["required"])
        wrong = self.envelope("final-review")
        wrong["approved_versions"][0]["scope_preserved"] = False
        self.call("result", wrong, expected=1)
        self.call("result", self.envelope("final-review"))
        self.call("check")
        self.call("finalize")
        self.assertIn("status: completed", (self.root / "docs/execution-plans/task.md").read_text())
        self.call("check")

    def test_replaced_or_altered_supporting_evidence_invalidates_final_review(self):
        self.close(kind="development")
        previous = self.envelope("final-review")
        self.call("result", self.envelope())
        result = self.call("check", expected=1)
        self.assertIn("supporting evidence changed", " ".join(result["reasons"]))
        self.call("result", previous, expected=1)
        self.call("result", self.envelope("final-review"))
        self.call("check")
        self.context = "reloaded-context"
        self.orient()
        self.call("check")
        approved = Path(json.loads(self.record().read_text())["results"]["plan-review"]["artifact"]["path"])
        approved.write_bytes(approved.read_bytes() + b"Changed approved version.\n")
        self.assertIn("approved artifact/version changed", " ".join(self.call("check", expected=1)["reasons"]))

    def test_unborn_repository_refuses_initialization_without_creating_record(self):
        self.git("checkout", "--orphan", "unborn")
        result = self.call("init", self.config, expected=1)
        self.assertIn("existing committed HEAD", " ".join(result["reasons"]))
        self.assertFalse(self.record().parent.exists())

    def test_stale_reviews_changed_untracked_paths_and_fresh_repair(self):
        self.config["scope"] = ["src"]
        self.close()
        with (self.root / "src/tool.py").open("a") as handle:
            handle.write("print('changed')\n")
        result = self.call("check", expected=1)
        self.assertIn("startup", result["completed"])
        self.assertIn("critic", result["pending"])
        self.close(initialize=False)
        (self.root / "outside-recorded-scope.txt").write_text("new untracked content\n")
        self.assertIn("critic", self.call("check", expected=1)["pending"])

    def test_symlink_target_content_mode_and_resolved_identity_require_fresh_review(self):
        doc = self.root / "docs/contract.md"
        target = self.base / "external-contract.md"
        original = doc.read_bytes()
        target.write_bytes(original)
        target.chmod(0o644)
        intermediate = self.base / "contract-link"
        intermediate.symlink_to(target)
        doc.unlink()
        doc.symlink_to(intermediate)
        self.close()
        target.write_text("# Contract\nChanged external documentation.\n")
        failed = self.call("check", expected=1)
        self.assertIn("critic", failed["pending"])
        self.assertIn("startup", failed["pending"])
        target.write_bytes(original)
        self.call("check")
        target.chmod(0o600)
        self.call("check", expected=1)
        target.chmod(0o644)
        self.call("check")
        replacement = self.base / "replacement-contract.md"
        replacement.write_bytes(original)
        replacement.chmod(0o644)
        intermediate.unlink()
        intermediate.symlink_to(replacement)
        self.call("check", expected=1)
        self.close(initialize=False)
        self.call("finalize")
        self.call("check")

    def test_changed_or_missing_affected_document_refuses_without_evidence_mutation(self):
        self.close()
        record = self.record().read_bytes()
        doc = self.root / "docs/contract.md"
        doc.write_text("# Contract\nUnreviewed behavior.\n")
        result = self.call("check", expected=1)
        self.assertIn("critic", result["pending"])
        self.assertIn("startup", result["pending"])
        doc.unlink()
        doc.symlink_to(self.base / "missing-target.md")
        result = self.call("check", expected=1)
        self.assertIn("cannot bind symlink target", " ".join(result["reasons"]))
        self.assertEqual(record, self.record().read_bytes())

    def test_altered_evidence_workflow_and_recorded_scope_refuse(self):
        self.close()
        record = json.loads(self.record().read_text())
        for name in ("report", "envelope"):
            path = Path(record["results"]["critic"][name]["path"])
            original = path.read_bytes()
            path.write_bytes(original + b"Altered\n")
            self.assertIn("altered", " ".join(self.call("check", expected=1)["reasons"]))
            path.write_bytes(original)
        self.call("check")
        path = Path(self.workflows["doc_end"])
        original = path.read_bytes()
        path.write_bytes(original + b"Changed workflow\n")
        self.assertIn("workflow versions changed", " ".join(self.call("check", expected=1)["reasons"]))
        path.write_bytes(original)
        record = json.loads(self.record().read_text())
        record["config"]["scope"] = ["elsewhere"]
        self.record().write_text(json.dumps(record))
        self.assertIn("scope/configuration binding changed", self.call("check", expected=1)["reasons"][0])

    def test_unapproved_or_incomplete_critic_result_refuses_then_repair(self):
        self.close()
        approved = self.envelope()
        shapeless = {key: value for key, value in approved.items() if key != "shape"}
        for refused in ({**approved, "outcome": "STALE"}, {**approved, "outcome": "UNVERIFIABLE"},
                        {**approved, "shape": "fail"}, shapeless,
                        {**approved, "reviewed_docs": ["docs/contract.md"]},
                        {**approved, "reviewed_docs": ["docs/active-context.md"]}):
            self.call("result", refused)
            self.assertIn("critic", self.call("check", expected=1)["pending"])
        self.call("result", approved)
        self.call("check")
        deferrals = [{"claim": "Untested host mode", "reason": "No host trial in fixture", "nonblocking": True}]
        self.call("result", {**approved, "deferrals": deferrals})
        result = self.call("check")
        self.assertEqual(result["verification"], "qualified")
        self.assertEqual(result["deferrals"], deferrals)

    def test_index_stat_cache_is_ignored_but_staged_content_and_renames_are_bound(self):
        (self.root / "outside-recorded-scope.txt").write_text("untracked content\n")
        self.close()
        self.git("add", "outside-recorded-scope.txt")
        self.call("check", expected=1)
        self.git("reset")
        record_before = self.call("snapshot")["snapshot"]
        os.utime(self.root / ".git/index", None)
        self.git("update-index", "--refresh")
        self.assertEqual(record_before, self.call("snapshot")["snapshot"])
        self.call("check")
        tool = self.root / "src/tool.py"
        original = tool.read_bytes()
        tool.write_bytes(original + b"print('staged')\n")
        self.git("add", "src/tool.py")
        tool.write_bytes(original)
        self.call("check", expected=1)
        self.git("reset", "--hard")
        self.call("check")
        self.git("mv", "src/tool.py", "src/renamed.py")
        current = self.call("snapshot")
        self.assertIn("src/tool.py", current["changed_paths"])
        self.assertIn("src/renamed.py", current["changed_paths"])
        self.call("check", expected=1)

    def test_restart_recovery_requires_available_lead_context(self):
        self.close()
        before = self.record().read_bytes()
        result = self.call("recover", context=False, expected=1)
        self.assertIn("startup", result["pending"])
        self.assertEqual(before, self.record().read_bytes())
        self.context = "fresh-context-after-compaction"
        self.call("check", expected=1)
        self.orient()
        self.call("recover")
        self.call("check")

    def test_record_and_envelope_cannot_cross_task_or_worktree(self):
        self.close()
        original_task = self.task
        self.task = "other-task"
        foreign_record = self.record()
        shutil.copyfile(foreign_record.with_name(original_task + ".json"), foreign_record)
        self.assertIn("worktree mismatch", self.call("check", expected=1)["reasons"][0])
        self.task = original_task
        old_root = self.root
        old_record = self.record()
        child = self.base / "worktree"
        self.git("worktree", "add", "-b", "child", str(child))
        self.root = child
        new_record = self.record()
        new_record.parent.mkdir()
        shutil.copyfile(old_record, new_record)
        self.assertIn("worktree mismatch", self.call("check", expected=1)["reasons"][0])
        new_record.unlink()
        self.close()
        self.call("check")
        self.root = old_root

    def test_readonly_kinds_cannot_create_records_and_fastpath_none_is_proportional(self):
        for kind in ("explanation", "brief", "review", "startup"):
            self.config["kind"] = kind
            self.call("init", self.config, expected=1)
            self.assertFalse(self.record().parent.exists())
        self.close(kind="fastpath", impact=False)
        record = json.loads(self.record().read_text())
        self.assertNotIn("critic", record["results"])
        self.assertNotIn("reconciliation", record["attestations"])
        self.call("finalize", expected=1)

    def test_mechanical_and_focused_results_are_actual_failures(self):
        self.initialize("fastpath")
        self.lead_closure(False)
        result = self.call("focused", {"argv": [sys.executable, "-c", "raise SystemExit(7)"]}, expected=1)
        self.assertEqual(result["command"]["exit_status"], 7)
        self.call("check", expected=1)
        self.call("focused", {"argv": [sys.executable, "src/tool.py"]})
        self.call("check")
        result = self.call("focused", {"argv": [sys.executable, "-c", "from pathlib import Path; Path('src/tool.py').write_text('print(42)\\n')"]}, expected=1)
        self.assertEqual(result["command"]["exit_status"], 0)
        self.assertFalse(result["command"]["content_unchanged"])
        self.call("check", expected=1)
        (self.root / "docs/contract.md").write_text("[broken](missing.md)\n")
        result = self.call("mechanical", expected=1)
        self.assertEqual(result["command"]["exit_status"], 1)
        self.assertIn("DEAD LINKS", result["command"]["stdout"])

    @contextlib.contextmanager
    def paused_finalize(self):
        """`finalize`, stopped once its first file is published; yields what lets it end."""
        barrier = self.base / "barrier"
        barrier.mkdir()
        os.mkfifo(barrier / "continue")
        process = subprocess.Popen(self.command("finalize"), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   env=dict(os.environ, PA2S_DOC_COMPLETION_TEST_BARRIER=str(barrier)))

        def finish(expected):
            with (barrier / "continue").open("wb") as handle:
                handle.write(b"1")
            stdout, stderr = process.communicate(timeout=HANG)
            self.assertEqual(process.returncode, expected, stdout + stderr)
            return stdout

        try:
            deadline = time.monotonic() + HANG
            while not (barrier / "published").exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue((barrier / "published").exists())
            yield finish
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()

    def test_finalization_serializes_every_task_mutation_and_allows_other_tasks(self):
        self.close()
        record_before = self.record().read_bytes()
        with self.paused_finalize() as finish:
            revised = self.envelope(outcome="REVISE")
            for action, data in (("init", self.config), ("attest", {"obligation": "reconciliation", "producer": "lead", "reason": "Concurrent reconciliation"}),
                                 ("mechanical", None), ("focused", {"argv": [sys.executable, "-c", "raise SystemExit(9)"]}),
                                 ("result", revised), ("finalize", None)):
                result = self.call(action, data, expected=1)
                self.assertIn("task mutation already in progress", " ".join(result["reasons"]))
                self.assertEqual(self.record().read_bytes(), record_before)
            original_task, self.task = self.task, "independent-task"
            self.call("init", self.config)
            self.assertTrue(self.record().is_file())
            self.task = original_task
            finish(0)
        self.call("result", revised)
        current = json.loads(self.record().read_bytes())
        self.assertEqual(current["results"]["critic"]["outcome"], "REVISE")
        self.assertNotIn("finalized", current)
        self.call("check", expected=1)
        self.close(initialize=False)
        self.call("finalize")
        self.call("check")

    def test_finalization_artifact_change_rolls_back_metadata_before_record_publication(self):
        baseline = self.root / "docs/active-context.md"
        plan = self.root / "docs/execution-plans/task.md"
        baseline.chmod(0o640)
        plan.chmod(0o600)
        self.close(kind="development", transition=True)
        old_baseline, old_plan = baseline.read_bytes(), plan.read_bytes()
        old_record = self.record().read_bytes()
        old_status = self.git("status", "--porcelain").stdout
        report = Path(json.loads(old_record)["results"]["critic"]["report"]["path"])
        with self.paused_finalize() as finish:
            report.write_text("Concurrent changed critic report must survive.\n")
            stdout = finish(1)
        self.assertIn("finalization evidence changed", stdout)
        self.assertIn("altered report artifact", stdout)
        self.assertEqual(baseline.read_bytes(), old_baseline)
        self.assertEqual(plan.read_bytes(), old_plan)
        self.assertEqual(stat.S_IMODE(baseline.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(plan.stat().st_mode), 0o600)
        self.assertEqual(self.record().read_bytes(), old_record)
        self.assertEqual(self.git("status", "--porcelain").stdout, old_status)
        self.assertEqual(report.read_text(), "Concurrent changed critic report must survive.\n")
        self.call("check", expected=1)

    def test_finalization_metadata_ownership_conflict_preserves_concurrent_value(self):
        self.close()
        path = self.root / "docs/active-context.md"
        with self.paused_finalize() as finish:
            changed = "\n".join("doc_baseline_date: 2099-12-31" if line.startswith("doc_baseline_date:") else line for line in path.read_text().split("\n"))
            path.write_text(changed)
            self.assertIn("metadata ownership conflict", finish(1))
        self.assertEqual(path.read_text(), changed)
        self.call("check", expected=1)

    def test_finalization_detects_concurrent_body_edit_and_preserves_it(self):
        self.close()
        path = self.root / "docs/active-context.md"
        before = path.read_bytes()
        with self.paused_finalize() as finish:
            with path.open("ab") as handle:
                handle.write(b"Concurrent body change must survive.\n")
            self.assertIn("non-metadata content changed", finish(1))
        self.assertEqual(path.read_bytes(), before + b"Concurrent body change must survive.\n")
        self.call("check", expected=1)


class FlagTests(Fixture):
    """The same record without hand-written JSON."""

    def flags(self, action, *arguments, expected=0):
        argv = self.command(action) + [str(value) for value in arguments]
        result = subprocess.run(argv, text=True, capture_output=True, timeout=HANG)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout) if expected != 2 else result.stderr

    def development_by_flags(self, *, report_dir=None, retain_dir=None):
        source, plan = "docs/briefs/task.md", "docs/execution-plans/task.md"
        self.flags("init", "--kind", "development", "--scope", *self.config["scope"], "--base", self.config["base"], "--plan-transition", plan,
                   "--brief", source, "--plan", plan, "--milestone", "M1", plan, *[part for item in self.workflows.items() for part in ("--workflow", *item)])
        report_dir = report_dir or self.base
        if retain_dir is not None:
            retain_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

        def retain(path):
            if retain_dir is None:
                return path
            destination = retain_dir / path.name
            shutil.copyfile(path, destination)
            return destination

        report = report_dir / "report.txt"
        report.write_text("Fixture report.\n")
        report = retain(report)
        for gate, path, extra in (("brief-review", source, ()), ("plan-review", plan, ()), ("milestone-review", plan, ("--gate-id", "M1"))):
            approved = report_dir / (gate + ".md")
            shutil.copyfile(self.root / path, approved)
            approved = retain(approved)
            self.flags("result", "--gate", gate, "--producer", "fixture-reviewer", "--outcome", "APPROVED", "--report", report, "--artifact", approved, *extra)
        self.flags("attest", "--obligation", "startup", "--producer", "lead", "--available", "--document", *self.documents)
        self.flags("attest", "--obligation", "impact", "--producer", "lead", "--doc-impact", "yes", "--affected-doc", "docs/contract.md", "--reason", "Fixture impact.", "--work-trace", "fixture")
        self.flags("attest", "--obligation", "reconciliation", "--producer", "lead", "--reason", "Fixture reconciled.")
        self.flags("focused", "--", sys.executable, "src/tool.py", "--", "--json")
        self.flags("mechanical")
        self.review = ("--producer", "fixture", "--outcome", "APPROVED", "--report", report, "--reviewed-doc", "docs/contract.md", "docs/active-context.md", "--shape", "pass")
        self.flags("result", "--gate", "critic", "--skill", "doc-critic", "--snapshot", self.call("snapshot")["snapshot"], *self.review)
        self.compared = [part for key in ("brief-review", "plan-review", "milestone-review:M1") for part in ("--compared", key, "yes", "no", "Same text.")]

    def final(self, current, *compared, expected=0):
        return self.flags("result", "--gate", "final-review", "--snapshot", current["snapshot"], "--evidence-digest", current["evidence_digest"],
                          *self.review, *compared, expected=expected)

    def test_flags_and_json_give_the_same_record(self):
        self.development_by_flags()
        self.final(self.call("snapshot"), *self.compared)
        self.call("check")
        by_flags = json.loads(self.record().read_text())
        self.record().unlink()
        self.config.update(kind="development", reviews={"brief": "docs/briefs/task.md", "plan": "docs/execution-plans/task.md", "milestones": {"M1": "docs/execution-plans/task.md"}},
                           plan_transition={"path": "docs/execution-plans/task.md", "from": "active", "to": "completed"})
        self.call("init", self.config)
        for name in ("brief-review", "plan-review", "milestone-review"):
            stored, = self.record().with_suffix("").glob(name + "-*.json")
            self.call("result", json.loads(stored.read_text()))
        self.orient()
        self.call("attest", {"obligation": "impact", "producer": "lead", "doc_impact": True, "affected_docs": ["docs/contract.md"], "reason": "Fixture impact.", "work_trace": "fixture"})
        self.call("attest", {"obligation": "reconciliation", "producer": "lead", "reason": "Fixture reconciled."})
        self.call("focused", {"argv": [sys.executable, "src/tool.py", "--", "--json"]})
        self.call("mechanical")
        for name in ("critic", "final-review"):
            stored, = self.record().with_suffix("").glob(name + "-*.json")
            envelope = json.loads(stored.read_text())
            if name == "final-review":  # The digest covers where each envelope lies, which is all that differs.
                envelope["evidence_digest"] = self.call("snapshot")["evidence_digest"]
            self.call("result", envelope)
        by_json = json.loads(self.record().read_text())
        for record in (by_flags, by_json):
            for result in record["results"].values():
                result.pop("envelope", None)
                result.pop("evidence_digest", None)
        self.assertEqual(by_flags, by_json)
        self.call("check")
        self.call("finalize")

    def test_retained_evidence_survives_scratch_cleanup_and_metadata_commit(self):
        (self.root / "src/tool.py").write_text("print('updated fixture CLI')\n")
        (self.root / "docs/contract.md").write_text("# Contract\nThe tool prints updated fixture CLI.\n")
        self.git("add", "src/tool.py", "docs/contract.md")
        self.git("commit", "-m", "Reviewed fixture content")
        reviewed_head = self.git("rev-parse", "HEAD").stdout.strip()

        caller_scratch = self.base / "caller-scratch"
        caller_scratch.mkdir()
        evidence = self.record().with_suffix("")
        self.development_by_flags(report_dir=caller_scratch, retain_dir=evidence)
        self.call("check", phase="pre-review")
        self.final(self.call("snapshot"), *self.compared)
        self.call("check")
        finalized = self.call("finalize")
        self.assertEqual(finalized["state"], "finalized")
        self.assertEqual(finalized["baseline"], reviewed_head)
        self.assertIn("status: completed", (self.root / "docs/execution-plans/task.md").read_text())
        self.assertEqual(stat.S_IMODE(evidence.stat().st_mode), 0o700)

        shutil.rmtree(caller_scratch)
        record = json.loads(self.record().read_text())
        references = [result[label] for result in record["results"].values()
                      for label in ("report", "artifact", "envelope") if label in result]
        self.assertTrue(references)
        for reference in references:
            path = Path(reference["path"])
            self.assertTrue(path.is_relative_to(evidence))
            self.assertEqual(sha(path), reference["sha256"])
        self.call("check")

        report = Path(record["results"]["critic"]["report"]["path"])
        approved_report = report.read_bytes()
        report.unlink()
        self.assertIn("critic: missing report artifact", self.call("check", expected=1)["reasons"])
        report.write_bytes(approved_report)
        self.call("check")

        self.git("add", "docs/active-context.md", "docs/execution-plans/task.md")
        self.git("commit", "-m", "Finalize checked metadata")
        self.assertEqual(set(self.git("diff", "--name-only", reviewed_head, "HEAD").stdout.splitlines()),
                         {"docs/active-context.md", "docs/execution-plans/task.md"})
        startup = subprocess.run([sys.executable, str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
                                 text=True, capture_output=True, timeout=HANG)
        self.assertEqual(startup.returncode, 0, startup.stdout + startup.stderr)
        baseline = json.loads(startup.stdout)["baseline"]
        self.assertEqual(baseline["commit"], reviewed_head)
        self.assertTrue(baseline["valid"])
        self.assertEqual(baseline["content_drift_commits"], 0)
        for reference in references:
            self.assertEqual(sha(Path(reference["path"])), reference["sha256"])

    def test_digests_and_judgments_of_a_reviewer_are_never_filled_in(self):
        self.development_by_flags()
        given = self.call("snapshot")
        for missing in ("--snapshot", "--evidence-digest"):
            flags = ["--snapshot", given["snapshot"], "--evidence-digest", given["evidence_digest"]]
            del flags[flags.index(missing):flags.index(missing) + 2]
            self.assertIn(missing, self.flags("result", "--gate", "final-review", *flags, *self.review, *self.compared, expected=1)["reasons"][0])
        self.assertIn("compare every approved", self.final(given, expected=1)["reasons"][0])
        self.assertIn("yes or no", self.final(given, "--compared", "brief-review", "", "no", "Same.", expected=1)["reasons"][0])
        self.assertIn("substantive", self.final(given, *["yes" if part == "no" else part for part in self.compared], expected=1)["reasons"][0])
        with (self.root / "docs/contract.md").open("a") as handle:
            handle.write("Changed after the review was given its snapshot.\n")
        self.assertIn("stale", self.final(given, *self.compared, expected=1)["reasons"][0])

    def test_misplaced_flags_are_refused(self):
        self.assertIn("unrecognized", self.flags("snapshot", "--reason", "x", expected=2))
        self.assertIn("one or the other", self.flags("init", "--input", self.input_file(self.config), "--kind", "documentation", expected=2))
        self.assertIn("after --", self.flags("mechanical", "--", "true", expected=2))
        self.call("init", self.config)
        self.assertIn("--settled", self.flags("attest", "--obligation", "impact", "--producer", "lead", "--settled", "op-1", "docs/contract.md", expected=1)["reasons"][0])

    def test_the_installed_workflows_are_found(self):
        base = ("init", "--kind", "documentation", "--scope", "docs", "--base", "HEAD")
        self.assertIn("--workflow", self.flags(*base, expected=1)["reasons"][0])
        for name in ("doc-start/WORKFLOW.md", "doc-end/WORKFLOW.md", "doc-critic/SKILL.md"):
            path = Path(os.environ["HOME"]) / ".agents/skills" / name
            path.parent.mkdir(parents=True)
            path.write_text("Fixture workflow.\n")
        self.assertIn(".agents/skills/doc-end/WORKFLOW.md", self.flags(*base)["workflows"]["doc_end"])


class MessageTests(Fixture):
    """A closure decides every open message of its session, and marks them only when it has succeeded."""

    def setUp(self):
        super().setUp()
        kit = self.base / "kit"
        kit.mkdir()
        (kit / "recall").symlink_to(SCRIPTS / "session_recall.py")

    def store(self, *messages):
        sys.path.insert(0, str(SHARED))
        self.addCleanup(sys.path.remove, str(SHARED))
        from memory import store
        catalog, _ = store.prepare_project_store(str(self.root))
        catalog.close()
        conn = store.open_project_db(str(self.root))
        for number, (reference, client, session, at) in enumerate(messages):
            store.insert_message(conn, client, session, f"m{number}", None, at, f"Fixture message {number}.", "operator", "fixture", reference, "open")
        conn.commit()
        conn.close()

    def recall(self, *arguments):
        result = subprocess.run([sys.executable, str(self.base / "kit/recall"), "--project", str(self.root), *arguments], text=True, capture_output=True, timeout=HANG)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def opened(self):
        return {row["reference"] for row in json.loads(self.recall("--json", "open"))}

    def reconcile(self, *arguments, expected=0):
        argv = self.command("attest") + ["--obligation", "reconciliation", "--producer", "lead", "--reason", "Fixture.", *arguments]
        result = subprocess.run(argv, text=True, capture_output=True, timeout=HANG)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        value = json.loads(result.stdout)
        return value["messages"] if not expected else value["reasons"][0]

    def test_open_filters_by_session_and_date_and_counts_the_rest(self):
        self.store(("op-aaaaaaaaaa", "claude", "one", 1767312000), ("op-bbbbbbbbbb", "codex", "two", 1735776000), ("op-cccccccccc", "claude", "two", None))
        text = self.recall("open", "--session", "one")
        self.assertIn("op-aaaaaaaaaa", text)
        self.assertNotIn("op-bbbbbbbbbb", text)
        self.assertIn("2 other open operator message(s)", text)
        since = json.loads(self.recall("--json", "open", "--since", "2026-01-01"))
        self.assertEqual({row["reference"] for row in since}, {"op-aaaaaaaaaa", "op-cccccccccc"})

    def test_no_store_is_no_obligation_and_creates_none(self):
        self.initialize()
        self.lead_closure()
        self.assertEqual(self.reconcile()["coverage"], "no session memory")
        self.assertIn("no session memory", self.reconcile("--nothing", "op-aaaaaaaaaa", expected=1))
        self.assertFalse(list(Path(os.environ["HOME"]).rglob("*.sqlite*")))

    def test_outdated_recall_refuses_reconciliation_with_update_guidance(self):
        recall = self.base / "kit/recall"
        recall.unlink()
        recall.write_text("import sys\nsys.exit(2)\n")
        self.initialize()
        self.orient()
        self.call("attest", {"obligation": "impact", "producer": "lead", "doc_impact": True,
                             "affected_docs": [], "reason": "Fixture.", "work_trace": "fixture"})
        refusal = self.reconcile(expected=1)
        self.assertIn("older than this checker", refusal)
        self.assertIn(UPDATE_COMMAND, refusal)
        self.assertIn("memory feature selected", refusal)
        canonical = self.base / "canonical-kit"
        canonical.mkdir()
        preferred = canonical / "recall"
        preferred.write_text("import sys\nsys.exit(2)\n")
        with mock.patch.dict(os.environ, PA2S_HOME=str(canonical)):
            refusal = self.reconcile(expected=1)
        self.assertIn(str(preferred), refusal)

    def test_a_store_out_of_reach_is_reported_and_does_not_stop_the_closure(self):
        self.store(("op-aaaaaaaaaa", "codex", "mine", 1))
        os.environ["CODEX_THREAD_ID"] = "mine"
        # A sandbox mounts the store read-only; permissions cannot stand in, since its owner may change them.
        recall = self.base / "kit/recall"
        recall.unlink()
        recall.write_text(f"""import errno, os, sys
sys.path[:0] = [{str(SCRIPTS)!r}, {str(SHARED)!r}]
import session_recall
def refuse(*_):
    raise OSError(errno.EROFS, os.strerror(errno.EROFS))
session_recall._refresh = refuse
sys.exit(session_recall.main())
""")
        self.initialize()
        self.lead_closure()
        self.assertIn("cannot be written here", self.reconcile()["coverage"])
        self.assertIn("Read-only file system", self.reconcile("--nothing", "op-aaaaaaaaaa", expected=1))

    def test_every_message_of_the_session_needs_a_decision_that_holds(self):
        self.store(("op-aaaaaaaaaa", "codex", "mine", 1), ("op-bbbbbbbbbb", "codex", "mine", 2), ("op-cccccccccc", "claude", "other", 3))
        self.initialize()
        self.orient()
        self.call("attest", {"obligation": "impact", "producer": "lead", "doc_impact": True, "affected_docs": [], "reason": "Fixture.", "work_trace": "fixture"})
        self.assertIn("session unknown", self.reconcile()["coverage"])
        os.environ["CODEX_THREAD_ID"] = "mine"
        refusal = self.reconcile("--nothing", "op-aaaaaaaaaa", expected=1)
        self.assertIn("op-bbbbbbbbbb", refusal)
        self.assertNotIn("op-cccccccccc", refusal)
        self.assertIn("does not cite", self.reconcile("--nothing", "op-aaaaaaaaaa", "--left-open", "op-bbbbbbbbbb", "Later.", expected=1))
        self.assertIn("does not exist", self.reconcile("--nothing", "op-aaaaaaaaaa", "--settled", "op-bbbbbbbbbb", "docs/absent.md", expected=1))
        self.assertIn("no operator message", self.reconcile("--nothing", "op-aaaaaaaaaa", "op-bbbbbbbbbb", "op-dddddddddd", expected=1))
        with (self.root / "docs/active-context.md").open("a") as handle:
            handle.write("A request remains (op-bbbbbbbbbb).\n")
        self.reconcile("--nothing", "op-aaaaaaaaaa", "--left-open", "op-bbbbbbbbbb", "Later.")
        self.assertEqual(len(self.reconcile()["decisions"]), 2, "earlier decisions of the task stand")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "other"
        self.assertIn("two sessions", self.reconcile(expected=1))
        self.assertIn("op-cccccccccc", self.reconcile("--session", "other", expected=1))

    def test_marks_follow_a_successful_finalization_and_are_completed_on_a_second_run(self):
        self.store(("op-aaaaaaaaaa", "claude", "mine", 1), ("op-bbbbbbbbbb", "claude", "other", 2))
        os.environ["CLAUDE_CODE_SESSION_ID"] = "mine"
        self.initialize()
        self.orient()
        self.call("attest", {"obligation": "impact", "producer": "lead", "doc_impact": True, "affected_docs": ["docs/contract.md"], "reason": "Fixture.", "work_trace": "fixture"})
        self.reconcile("--nothing", "op-aaaaaaaaaa", "--settled", "op-bbbbbbbbbb", "docs/contract.md")
        self.call("finalize", expected=1)
        self.assertEqual(len(self.opened()), 2, "a refused finalization marks nothing")
        self.call("mechanical")
        self.call("result", self.envelope())
        recall = self.base / "kit/recall"
        recall.unlink()
        recall.write_text("import sys\nsys.exit('store is locked')\n")
        result = self.call("finalize", expected=1)
        self.assertEqual(result["state"], "finalized")
        self.assertIn("store is locked", result["reasons"][0])
        self.assertEqual(len(result["remaining_commands"]), 2)
        self.assertNotIn(UPDATE_COMMAND, result["reasons"][0])
        recall.write_text("import sys\nsys.exit(2)\n")
        result = self.call("finalize", expected=1)
        self.assertIn("recall reconcile exited 2", result["reasons"][0])
        self.assertIn(UPDATE_COMMAND, result["reasons"][0])
        self.assertEqual(len(result["remaining_commands"]), 2)
        recall.unlink()
        result = self.call("finalize", expected=1)
        self.assertIn("recall is no longer installed", result["reasons"][0])
        self.assertIn(UPDATE_COMMAND, result["reasons"][0])
        self.assertEqual(len(result["remaining_commands"]), 2)
        recall.symlink_to(SCRIPTS / "session_recall.py")
        self.assertEqual(self.call("finalize")["messages_marked"], 2)
        self.assertEqual(self.opened(), set())
        self.assertEqual(self.call("finalize")["messages_marked"], 0)


if __name__ == "__main__":
    unittest.main()
