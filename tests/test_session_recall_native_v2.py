"""Deterministic coverage for the protocol-2 (M1) parts of the native runner that need
no client: view assembly, manifest/digest verification, and result bookkeeping. The
client-driving paths (prepare_v2's installer run, run_claude_item_v2, run_codex_item_v2,
probe_v2) are proven separately through native Docker sessions; see docs/session-recall.md.
"""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tests/session_recall_native.py"
spec = importlib.util.spec_from_file_location("session_recall_native_under_test", SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), "-c", "user.email=fixture@localhost",
                                    "-c", "user.name=Fixture", *args], text=True).strip()


def fixture_repository(root):
    """A repository with one committed file; returns the revision."""
    root.mkdir(exist_ok=True)
    git(root, "init", "-q")
    (root / "existing.txt").write_text("before\n")
    git(root, "add", "existing.txt")
    git(root, "commit", "-q", "-m", "fixture")
    return git(root, "rev-parse", "HEAD")


class StateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)

    def write(self, relative, content):
        path = self.state / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        return path


class KeyAndMounts(StateTests):
    def test_the_protocol_is_one_unless_the_manifest_says_otherwise(self):
        self.assertEqual(runner.protocol_of(self.state), 1)
        for manifest, protocol in (({"project": "x"}, 1), ({"protocol": 2}, 2)):
            self.write("key/manifest.json", manifest)
            self.assertEqual(runner.protocol_of(self.state), protocol)

    def test_a_mount_never_exposes_the_key_and_needs_its_source(self):
        self.write("key/secret.txt", "private")
        (self.state / "checkout").mkdir()
        args = []
        for source in ("key", "key/secret.txt", "checkout/../key/secret.txt"):
            with self.subTest(source), self.assertRaisesRegex(ValueError, "private key"):
                runner.mount2(self.state, args, self.state / source, "/opt/secret")
        with self.assertRaises(FileNotFoundError):
            runner.mount2(self.state, args, self.state / "checkout/absent", "/workspace")
        self.assertEqual(args, [])
        runner.mount2(self.state, args, self.state / "checkout", "/workspace")
        self.assertTrue(args[-1].endswith(",readonly"))
        runner.mount2(self.state, args, self.state / "checkout", "/workspace", readonly=False)
        self.assertFalse(args[-1].endswith(",readonly"))

    def test_the_key_must_be_the_one_that_prepare_saw(self):
        def seal():
            return self.write("key/freeze.sha256", subprocess.check_output(
                ["sha256sum", "questions.json"], cwd=self.state / "key", text=True))

        self.write("key/questions.json", "[]\n")
        environment = {"freeze_sha256": sha(seal().read_bytes())}
        runner.verify_key_v2(self.state, environment)  # must not raise
        self.write("key/questions.json", "[1]\n")
        with self.assertRaises(subprocess.CalledProcessError):
            runner.verify_key_v2(self.state, environment)
        seal()  # sealed again after preparation: whole, but another key
        with self.assertRaisesRegex(ValueError, "changed since preparation"):
            runner.verify_key_v2(self.state, environment)


class EnvironmentVerification(StateTests):
    def setUp(self):
        super().setUp()
        self.binary = self.write("bin", "#!/bin/sh\necho fixture\n")
        self.overlay = self.write("runtime/home-overlay/baseline/claude/marker.txt", "installed\n")
        self.environment = {
            "protocol": 2, "image": "fixture:latest", "home_path": "/home/evaluator", "prompt": runner.PROMPT,
            "clients": {"baseline": {"claude": {
                "binary": str(self.binary), "binary_sha256": sha(self.binary.read_bytes()),
                "model": "m", "effort": "medium", "install_sha256": {"marker.txt": sha(self.overlay.read_bytes())},
                "flags": runner.expected_flags_v2("m", "medium", "/home/evaluator", "claude"),
            }}},
        }
        self.client = self.environment["clients"]["baseline"]["claude"]
        patcher = mock.patch.object(runner, "docker_image_present", return_value=True)
        self.image_present = patcher.start()
        self.addCleanup(patcher.stop)

    def refused(self, message):
        with self.assertRaisesRegex(ValueError, message):
            runner.verify_environment_v2(self.state, self.environment)

    def test_every_recorded_run_condition_must_still_hold(self):
        runner.verify_environment_v2(self.state, self.environment)  # must not raise
        for record, key, value, message in (
                (self.environment, "protocol", 1, "protocol 2"),
                (self.environment, "prompt", "changed", "Run settings changed"),
                (self.client, "model", "a-different-model", "flags for baseline changed")):
            with self.subTest(key), mock.patch.dict(record, {key: value}):
                self.refused(message)
        for path, message in ((self.binary, "binary changed"), (self.overlay, "overlay changed")):
            with self.subTest(path.name):
                before = path.read_text()
                path.write_text("mutated\n")
                self.refused(message)
                path.write_text(before)
        self.image_present.return_value = False
        self.refused("image no longer exists")

    def test_flags_are_compared_only_until_the_profile_has_a_result(self):
        # A later fix to the flag-building functions must not invalidate the frozen record of a
        # profile that already ran.
        self.client["flags"]["task"].append("--extra-flag")
        self.refused("flags for baseline changed")
        self.write("runs/baseline/claude/item-1/result.json", {"session_id": "x"})
        runner.verify_environment_v2(self.state, self.environment)  # must not raise

    def test_the_checkout_must_be_clean_and_at_the_recorded_revision(self):
        checkout = self.state / "checkout"
        environment = {"revision": fixture_repository(checkout)}
        runner.verify_checkout_v2(self.state, environment)  # must not raise
        (checkout / "existing.txt").write_text("dirty\n")
        with self.assertRaisesRegex(ValueError, "not clean"):
            runner.verify_checkout_v2(self.state, environment)
        git(checkout, "commit", "-aqm", "drift")
        with self.assertRaisesRegex(ValueError, "revision changed"):
            runner.verify_checkout_v2(self.state, environment)

    def test_the_frozen_history_must_be_whole_and_inside_the_home(self):
        history = self.write("home/.claude/history.jsonl", '{"ok": true}\n')
        entry = {"path": ".claude/history.jsonl", "sha256": sha(history.read_bytes()), "bytes": 13}
        self.write("key/manifest.json", {"protocol": 2, "files": [entry]})
        runner.verify_home_v2(self.state)  # must not raise
        history.write_text('{"ok": null}\n')  # the same length
        with self.assertRaisesRegex(ValueError, "source changed"):
            runner.verify_home_v2(self.state)
        history.unlink()
        with self.assertRaisesRegex(ValueError, "source missing"):
            runner.verify_home_v2(self.state)
        for path in ("../../../etc/passwd", "/etc/passwd"):
            self.write("key/manifest.json", {"protocol": 2, "files": [dict(entry, path=path)]})
            with self.subTest(path), self.assertRaisesRegex(ValueError, "Invalid frozen history path"):
                runner.verify_home_v2(self.state)


class ViewMustNotHold(StateTests):
    def check(self, *patterns):
        runner.assert_view_omits(self.state, runner.forbidden_view_paths({"view_must_not_hold": list(patterns)}))

    def refused(self, pattern):
        with self.subTest(pattern), self.assertRaisesRegex(ValueError, "frozen key forbids"):
            self.check(pattern)

    def test_patterns_are_optional_and_stay_inside_the_home(self):
        self.assertEqual(runner.forbidden_view_paths({"protocol": 2}), [])
        for name in ("../outside", "/etc/passwd"):
            with self.subTest(name), self.assertRaises(ValueError):
                runner.forbidden_view_paths({"view_must_not_hold": [name]})

    def test_a_view_that_holds_a_forbidden_path_is_refused(self):
        self.write(".client/projects/-some-project/memory/note.md", "")
        self.write(".other/state_5.sqlite-wal", "")
        (self.state / "usage.json").symlink_to(self.state / "absent")
        self.check(".client/usage.json")  # not there: must not raise
        for pattern in (".client", ".client/projects/*/memory", "*/projects", ".other/state_*.sqlite*", "usage.json"):
            self.refused(pattern)

    def test_only_the_store_is_exempt_beneath_a_forbidden_directory(self):
        parent = runner.STORE_RELATIVE.parent
        self.write(runner.STORE_RELATIVE / "project.sqlite", "")
        self.check(parent.as_posix())  # must not raise
        (self.state / parent / "reviews").mkdir()
        self.refused(parent.as_posix())


class AttemptHomeAssembly(StateTests):
    environment = {"home_path": "/home/evaluator", "project_path": "/home/evaluator/work/kit"}

    def setUp(self):
        super().setUp()
        self.write("runtime/home-overlay/baseline/claude/.claude/commands/doc-start.md", "installed command\n")
        self.write("home/.claude/projects/-kit/old-session.jsonl", "{}\n")
        self.scratch = self.state / "scratch"
        self.scratch.mkdir()

    def test_an_attempt_gets_the_installed_files_the_history_and_its_mountpoints(self):
        self.write(Path("runtime/home-overlay/baseline/claude") / runner.STORE_RELATIVE / "seed.json", "{}")
        # A probe has no profile of its own: it runs with the baseline's.
        self.assertEqual([runner.profile_of(arm) for arm in ("probe", "treatment")], ["baseline", "treatment"])
        home = runner.build_attempt_home(self.state, self.environment, "probe", "claude", self.scratch)
        self.assertEqual((home / ".claude/commands/doc-start.md").read_text(), "installed command\n")
        self.assertTrue((home / ".claude/projects/-kit/old-session.jsonl").is_file())
        self.assertTrue((home / "work/kit").is_dir(), "Docker would create a missing mountpoint as root")
        # The live store is mounted over this one; the staged seed goes there, not here.
        self.assertEqual(list((home / runner.STORE_RELATIVE).iterdir()), [])
        store = runner.build_store_v2(self.state, self.environment, "probe", "claude", self.scratch)
        self.assertEqual((store / "seed.json").read_text(), "{}")

    def test_an_arm_that_stages_no_store_and_a_project_outside_the_home_add_nothing(self):
        environment = dict(self.environment, project_path="/elsewhere/kit")
        home = runner.build_attempt_home(self.state, environment, "baseline", "claude", self.scratch)
        self.assertFalse((home / "elsewhere").exists())
        store = runner.build_store_v2(self.state, environment, "baseline", "claude", self.scratch)
        self.assertEqual(list(store.iterdir()), [])

    def test_owner_permission_is_added_without_changing_the_executable_bit(self):
        path = self.write("run.sh", "")
        for before, after in ((0o555, 0o755), (0o444, 0o644)):
            os.chmod(path, before)
            runner.add_owner_rwx(str(path), directory=False)
            self.assertEqual(path.stat().st_mode & 0o777, after)


class TranscriptReading(unittest.TestCase):
    def test_the_gate_result_is_the_last_one_with_both_markers(self):
        first = {"harness_version": 9, "mechanical_gate": "violations"}
        last = {"harness_version": 9, "mechanical_gate": "clean", "indexed_docs": 10}
        partial = [{"text": json.dumps({"harness_version": 9})}, {"text": json.dumps({"mechanical_gate": "clean"})}]
        nested = {"item": {"type": "mcp_tool_call", "result": {"content": [
            {"type": "text", "text": "noise\n" + json.dumps(last) + "\nmore noise"}]}}}
        self.assertIsNone(runner.find_gate(partial))
        self.assertEqual(runner.find_gate([{"text": json.dumps(first)}, nested, *partial]), last)

    def test_a_run_that_reached_the_web_is_refused(self):
        def codex(kind):
            return "codex", [{"type": "item.completed", "item": {"id": "x", "type": kind}}]

        def claude(tool):
            return "claude", [{"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": tool, "input": {}}]}}]

        for client, clean in (codex("command_execution"), claude("Read")):
            with self.subTest(client):
                runner.assert_no_web_access(client, Path("attempt"), clean, clean)  # must not raise
        for client, web in (codex("web_search"), claude("WebSearch"), claude("webfetch")):
            with self.subTest(web), self.assertRaisesRegex(RuntimeError, "reached the web"):
                runner.assert_no_web_access(client, Path("attempt"), [], web)


class FlagAssembly(unittest.TestCase):
    environment = {"clients": {"baseline": {client: {"model": "the-model", "effort": "medium"}
                                            for client in ("claude", "codex")}}}

    def test_claude_gets_edit_tools_for_a_task_only_and_never_the_web_or_the_login(self):
        expected = runner.expected_flags_v2("the-model", "medium", "/home/evaluator", "claude")
        self.assertEqual(set(expected), {"question", "task"})
        for mode, edit in (("question", []), ("task", ["Edit", "Write"])):
            with self.subTest(mode):
                flags = runner.claude_flags_v2(self.environment, "probe", "claude", "/home/evaluator", mode)
                self.assertEqual(flags, expected[mode])
                self.assertEqual(flags[flags.index("--model") + 1], "the-model")
                self.assertEqual(flags[flags.index("--tools") + 1].split(","), ["Read", "Glob", "Grep", "Skill"] + edit)
                disallowed = flags.index("--disallowedTools")
                self.assertEqual(flags[flags.index("--allowedTools") + 1:disallowed],
                                 ["Read", "Glob", "Grep", "Skill", "mcp__project__Bash"] + edit)
                # A later arm must carry the flags of the first sealed one, so this list does not
                # grow: the lists above are what keeps web tools out.
                self.assertEqual(flags[disallowed + 1:], ["Read(//home/evaluator/.claude/.credentials.json)"])

    def test_codex_gets_the_pinned_model_without_its_own_shell_or_the_web(self):
        flags = runner.codex_flags_v2(self.environment, "probe", "codex")
        self.assertEqual(runner.expected_flags_v2("the-model", "medium", "/home/evaluator", "codex"),
                         {"question": flags, "task": flags})
        self.assertEqual(flags[flags.index("--model") + 1], "the-model")
        self.assertIn("model_reasoning_effort=medium", flags)
        disabled = {flags[i + 1] for i, flag in enumerate(flags) if flag == "--disable"}
        self.assertLessEqual({"shell_tool", "multi_agent"}, disabled)
        # The authoritative switch is this top-level field, not a --disable feature flag.
        self.assertIn('web_search="disabled"', flags)


class DiffCapture(StateTests):
    def test_the_diff_holds_all_the_work_even_when_the_session_committed_some(self):
        frozen = fixture_repository(self.state)
        self.write("existing.txt", "after\n")
        # Against the index alone, work the session committed itself would not show.
        git(self.state, "commit", "-aqm", "session commit")
        self.write("new.txt", "brand new\n")
        diff = runner.capture_diff(self.state, frozen)
        for text in ("-before", "+after", "new.txt", "+brand new"):
            self.assertIn(text, diff)

    def test_a_mask_never_appears_in_the_diff(self):
        # Git refuses an exclude pathspec for a path it already ignores, so an ignored mask, the
        # realistic case, and any other one take different ways.
        frozen = fixture_repository(self.state)
        self.write(".git/info/exclude", "docs/sessions/\n")
        masks = [Path("docs/sessions/x.md"), Path("docs/evidence.md")]
        for ignored_or_not in masks:
            runner.write_mask_into(self.state, ignored_or_not)
        self.write("task-output.txt", "the task's own change\n")
        diff = runner.capture_diff(self.state, frozen, exclude=masks)
        self.assertIn("task-output.txt", diff)
        self.assertNotIn("docs", diff)


class ResultBookkeeping(StateTests):
    def test_an_item_id_that_is_a_path_is_refused(self):
        for ident in ("../escape", "a/b"):
            with self.subTest(ident), self.assertRaisesRegex(ValueError, "Invalid item id"):
                runner.run_item_v2(self.state, {}, "baseline", "claude", "question", {"id": ident, "question": "x"})

    def test_the_summary_needs_a_distinct_session_for_every_item(self):
        questions, tasks = [{"id": "q1"}, {"id": "q2"}], [{"id": "t1"}]

        def summarize():
            out = io.StringIO()
            with redirect_stdout(out):
                runner.summarize_baseline_v2(self.state, ["claude", "codex"], questions, tasks)
            return json.loads(out.getvalue())

        for client in ("claude", "codex"):
            for ident in ("q1", "q2", "t1"):
                self.write(f"runs/baseline/{client}/{ident}/result.json", {"session_id": f"{client}-{ident}"})
        summary = summarize()
        self.assertEqual((summary["distinct_sessions"], summary["per_client"]), (6, 3))
        last = self.write("runs/baseline/codex/t1/result.json", {"session_id": "claude-q1"})
        with self.assertRaisesRegex(ValueError, "Duplicate session id"):
            summarize()
        last.unlink()
        with self.assertRaises(FileNotFoundError):
            summarize()


class Masks(StateTests):
    manifest = {"project_path": "/home/evaluator/work/kit", "home_path": "/home/evaluator"}

    def masks(self, path):
        (self.state / "runtime").mkdir(exist_ok=True)
        return runner.metadata_masks_v2(self.state, self.manifest, [Path(path)])

    def test_a_mask_in_the_project_or_the_home_needs_no_real_file(self):
        # The real file is untracked and invisible to a clone: there is nothing to check against.
        for path, classification, relative in (
                ("/home/evaluator/work/kit/docs/sessions/x.md", "project", "docs/sessions/x.md"),
                ("/home/evaluator/.cache/thing", "home", ".cache/thing")):
            with self.subTest(classification):
                [mask] = self.masks(path)
                self.assertEqual((mask["classification"], mask["relative"]), (classification, relative))
                self.assertEqual(runner.mask_absolute_path(mask, self.manifest), path)

    def test_an_external_mask_stands_for_a_real_file_with_an_unreadable_empty_one(self):
        with self.assertRaises(FileNotFoundError):
            self.masks("/no/such/file")
        real = self.write("evidence.txt", "real content\n").resolve()
        [mask] = self.masks(real)
        self.assertEqual(mask["classification"], "external")
        self.assertEqual(runner.mask_absolute_path(mask, self.manifest), str(real))
        asset = (self.state / "runtime/metadata" / mask["mask"]).stat()
        self.assertEqual((asset.st_size, asset.st_mode & 0o777), (0, 0))

    def test_a_mask_is_readable_only_where_the_documentation_gate_reads_it(self):
        # doc-check.py opens every docs/**/*.md for its links, and wants a status in the
        # frontmatter of docs/sessions/*.md.
        for relative, content, mode in (
                ("docs/sessions/x.md", b"---\nstatus: closed\n---\n", 0o400), ("docs/evidence.md", b"", 0o400),
                ("docs/evidence.tar.gz", b"", 0), ("elsewhere/x.txt", b"", 0)):
            with self.subTest(relative):
                runner.write_mask_into(self.state, Path(relative))
                target = self.state / relative
                self.assertEqual(target.stat().st_mode & 0o777, mode)
                os.chmod(target, 0o400)
                self.assertEqual(target.read_bytes(), content)
        for relative in ("../escape.md", "/etc/passwd"):
            with self.subTest(relative), self.assertRaisesRegex(ValueError, "Invalid mask target"):
                runner.write_mask_into(self.state, Path(relative))


class CodexLoginFreshness(StateTests):
    def test_only_a_recent_codex_login_is_accepted_and_its_token_is_never_shown(self):
        now = datetime.now(timezone.utc)
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.state)}):
            runner.check_codex_login_fresh("claude")  # reads no file: there is none yet
            for refreshed, accepted in ((now, True), (now - timedelta(days=8), False), (None, False)):
                self.write("auth.json", {"tokens": {"access_token": "super-secret-token"},
                                         **({"last_refresh": refreshed.isoformat()} if refreshed else {})})
                with self.subTest(refreshed):
                    if accepted:
                        runner.check_codex_login_fresh("codex")  # must not raise
                        continue
                    with self.assertRaises(ValueError) as refused:
                        runner.check_codex_login_fresh("codex")
                    self.assertNotIn("super-secret-token", str(refused.exception))


def sha256sum_lines(paths, root):
    return "\n".join(f"{sha(p.read_bytes())}  {p.relative_to(root).as_posix()}" for p in paths) + "\n"


class PrepareImmutability(StateTests):
    """Deterministic coverage of prepare_v2's locking, image reuse, and
    cross-arm consistency — using a tiny fixture install.sh (not the real
    repository one) and fixture claude/codex binaries resolved first on PATH,
    so no native client or Docker build is required."""

    def setUp(self):
        super().setUp()
        checkout = self.state / "checkout"
        checkout.mkdir()
        install_sh = checkout / "install.sh"
        install_sh.write_text(
            "#!/bin/bash\nset -eu\nmkdir -p \"$HOME\"\necho \"installed: $*\" > \"$HOME/marker.txt\"\n"
        )
        install_sh.chmod(0o755)
        key = self.state / "key"
        key.mkdir()
        manifest = {"protocol": 2, "project": "fixture", "project_path": "/home/evaluator/work/kit",
                    "home_path": "/home/evaluator", "revision": "fixture", "files": []}
        (key / "manifest.json").write_text(json.dumps(manifest))
        (key / "questions.json").write_text("[]")
        (key / "tasks.json").write_text("[]")
        (key / "freeze.sha256").write_text(sha256sum_lines(
            [key / "manifest.json", key / "questions.json", key / "tasks.json"], key))

        self.bins = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.bins, ignore_errors=True))
        for name, text in (("claude", "claude-fixture-1"), ("codex", "codex-fixture-1")):
            path = self.bins / name
            path.write_text(f"#!/bin/sh\necho {text}\n")
            path.chmod(0o755)
        path_patcher = mock.patch.dict(os.environ, {"PATH": f"{self.bins}:{os.environ.get('PATH', '')}"})
        path_patcher.start()
        self.addCleanup(path_patcher.stop)
        image_patcher = mock.patch.object(runner, "build_image_v2", return_value="fixture-image")
        image_patcher.start()
        self.addCleanup(image_patcher.stop)
        present_patcher = mock.patch.object(runner, "docker_image_present", return_value=True)
        present_patcher.start()
        self.addCleanup(present_patcher.stop)

    def result_for(self, arm, client, ident="item-1"):
        directory = self.state / "runs" / arm / client / ident
        directory.mkdir(parents=True)
        (directory / "result.json").write_text(json.dumps({"session_id": f"{arm}-{client}-{ident}"}))

    def install(self, client="claude"):
        return self.state / "runtime/home-overlay/baseline" / client / "marker.txt"

    def recorded(self):
        return json.loads((self.state / "runtime/environment.json").read_text())["clients"]

    def test_the_first_prepare_installs_every_profile_and_the_next_reuses_the_image(self):
        self.assertEqual(set(runner.prepare_v2(self.state)["baseline"]), {"claude", "codex"})
        self.assertTrue(self.install("claude").is_file() and self.install("codex").is_file())
        with mock.patch.object(runner, "build_image_v2", side_effect=AssertionError("must not rebuild")):
            runner.prepare_v2(self.state, clients=["claude"])  # must not raise

    def test_scoping_to_one_client_leaves_the_other_alone(self):
        for wrong in ({"arms": ["no-such-arm"]}, {"clients": ["no-such-client"]}):
            with self.subTest(wrong), self.assertRaisesRegex(ValueError, "Unknown"):
                runner.prepare_v2(self.state, **wrong)
        runner.prepare_v2(self.state, clients=["claude"])
        self.assertFalse(self.install("codex").parent.exists())
        self.assertEqual(set(self.recorded()["baseline"]), {"claude"})

    def test_a_profile_with_results_keeps_the_conditions_it_ran_under(self):
        runner.prepare_v2(self.state)
        self.write("runs/baseline/claude/item-1/result.json", {"session_id": "x"})
        self.install().write_text("mutated by hand, must survive untouched\n")
        runner.prepare_v2(self.state, clients=["claude"])
        self.assertEqual(self.install().read_text(), "mutated by hand, must survive untouched\n")
        evidence = self.write("evidence.txt", "external\n")
        with self.assertRaisesRegex(ValueError, "masks differ"):
            runner.prepare_v2(self.state, metadata_paths=[evidence])
        with mock.patch.object(runner, "docker_image_present", return_value=False):
            with self.assertRaisesRegex(ValueError, "image is gone"):
                runner.prepare_v2(self.state)

    def test_a_later_arm_must_match_the_same_client_of_a_profile_with_results(self):
        arm = {"treatment-fixture": {"checkout": "checkout", "features": "doc-harness"}}
        with mock.patch.dict(runner.ARMS_V2, arm):
            runner.prepare_v2(self.state, arms=["baseline"])
            self.write("runs/baseline/claude/item-1/result.json", {"session_id": "x"})
            for name in ("claude", "codex"):  # both clients were updated since
                (self.bins / name).write_text("#!/bin/sh\necho fixture-2\n")
            with self.assertRaisesRegex(ValueError, "treatment-fixture/claude binary_sha256"):
                runner.prepare_v2(self.state, arms=["treatment-fixture"], clients=["claude"])
            # Codex has no result yet, so nothing binds it.
            runner.prepare_v2(self.state, arms=["treatment-fixture"], clients=["codex"])
            self.assertEqual(set(self.recorded()["treatment-fixture"]), {"codex"})

    def test_the_installer_sees_only_home_and_path_and_writes_the_recorded_bytes(self):
        env = runner.minimal_install_env(Path("/home/evaluator"))
        self.assertEqual((set(env), env["HOME"]), ({"HOME", "PATH"}, "/home/evaluator"))
        recorded = runner.prepare_v2(self.state)["baseline"]["claude"]["install_sha256"]

        def parity(expected):
            return runner.verify_minimal_install_parity(
                self.state / "checkout", "baseline", "claude", runner.CLIENTS["claude"], expected)

        self.assertIsNone(parity(recorded))
        self.assertEqual(parity({"marker.txt": "0" * 64, "gone.txt": "0" * 64}),
                         {"missing": ["gone.txt"], "added": [], "changed": ["marker.txt"]})


class SealArm(StateTests):
    def setUp(self):
        super().setUp()
        self.live = {"protocol": 2, "clients": {"baseline": {"claude": {"model": "m"}}}}
        self.write("runtime/environment.json", self.live)
        self.write("runtime/install-baseline-claude.log", "log\n")
        for client in ("claude", "codex"):
            self.write(f"runs/baseline/{client}/q1/result.json", {"session_id": f"{client}-q1"})
            self.write(f"runs/baseline/{client}/q1/trace.jsonl", '{"type": "result"}\n')

    def test_a_seal_covers_the_results_the_record_and_the_logs_read_only(self):
        runner.seal_arm_v2(self.state, "baseline")
        sealed = {entry["path"] for entry in json.loads((self.state / "runs/baseline/seal.json").read_text())["entries"]}
        self.assertEqual(sealed, {
            "runs/baseline/environment.sealed.json", "runtime/install-baseline-claude.log",
            *(f"runs/baseline/{client}/q1/{name}" for client in ("claude", "codex")
              for name in ("result.json", "trace.jsonl"))})
        result = self.state / "runs/baseline/claude/q1/result.json"
        self.assertEqual([path.stat().st_mode & 0o222 for path in (result, result.parent, self.state / "runs/baseline")],
                         [0, 0, 0])
        runner.verify_seals_v2(self.state)  # must not raise
        os.chmod(result, 0o600)
        result.write_text(json.dumps({"session_id": "tampered"}))
        with self.assertRaisesRegex(ValueError, "Seal mismatch"):
            runner.verify_seals_v2(self.state)

    def test_only_another_arm_may_be_added_to_the_record_of_a_sealed_one(self):
        runner.seal_arm_v2(self.state, "baseline")
        clients = self.live["clients"]
        self.write("runtime/environment.json", dict(self.live, clients=dict(clients, treatment={"claude": {}})))
        runner.verify_seals_v2(self.state)  # must not raise
        for changed, message in ((dict(self.live, image="sha256:another"), "image"),
                                 (dict(self.live, clients={"baseline": {"claude": {"model": "other"}}}), "profiles")):
            with self.subTest(message), self.assertRaisesRegex(ValueError, f"no longer matches.*{message}"):
                self.write("runtime/environment.json", changed)
                runner.verify_seals_v2(self.state)

    def test_an_arm_is_complete_only_with_every_client_and_item(self):
        self.assertTrue(runner.arm_fully_resulted_v2(self.state, "baseline", [{"id": "q1"}], []))
        self.assertFalse(runner.arm_fully_resulted_v2(self.state, "baseline", [{"id": "q1"}], [{"id": "t1"}]))
        (self.state / "runs/baseline/codex/q1/result.json").unlink()
        self.assertFalse(runner.arm_fully_resulted_v2(self.state, "baseline", [{"id": "q1"}], []))


if __name__ == "__main__":
    unittest.main()
