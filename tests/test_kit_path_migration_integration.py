"""Installed upgrade from the previous PA²S release, with no model or network calls."""
from contextlib import closing
import copy
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import venv

ROOT = Path(__file__).resolve().parents[1]
# The M1 release commit, also usable while its publication is still in flight.
M1_RELEASE = "v9.23.0"
M1_COMMIT = "e161403d2a2601398acbb669692ef291c1c85563"
SESSION = "7d3f1c52-0b7e-4a4e-9a53-2f0e8c1d6b90"
MESSAGE = "Retain the marigold migration record"
BOARD_MESSAGE = "Retain this coordination entry"
SCOPE = "<!-- doc-scope:start -->\nScope: Disposable migration fixture.\n<!-- doc-scope:end -->\n"


class InstalledPathMigrationIntegration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pa2s-upgrade-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir(mode=0o700)
        self.project = self.base / "project"
        self.project.mkdir()
        self.state = self.home / "state"
        self.share = self.home / "share"
        self.old = self.home / ".config/mrcall-ai-kit"
        self.new = self.home / ".config/pa2s"
        self.old_state = self.state / "mrcall-ai-kit"
        self.new_state = self.state / "pa2s"
        self.old_share = self.share / "mrcall-ai-kit"
        self.new_share = self.share / "pa2s"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("MRCALL", "PA2S", "CLAUDE", "CODEX", "OPENCODE", "ANTIGRAVITY", "XDG_", "GIT_"))}
        # Exercise the documented XDG overrides and prevent any real scheduled service changes.
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        for name in ("crontab", "systemctl"):
            script = bin_dir / name
            script.write_text("#!/bin/sh\nexit 0\n")
            script.chmod(0o700)
        self.env.update(HOME=str(self.home), XDG_STATE_HOME=str(self.state),
                        XDG_DATA_HOME=str(self.share), XDG_CONFIG_HOME=str(self.home / ".config"),
                        XDG_CACHE_HOME=str(self.home / "cache"), PYTHONDONTWRITEBYTECODE="1",
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
                        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def run_command(self, *args, cwd=None, env=None, input_text=None):
        command = list(map(str, args))
        result = subprocess.run(command, cwd=cwd or self.project, env=env or self.env,
                                input=input_text, text=True, capture_output=True, timeout=600)
        self.assertEqual(result.returncode, 0, f"{command!r}\n{result.stdout}\n{result.stderr}")
        return result.stdout

    def git(self, *args, cwd=None):
        return self.run_command("git", *args, cwd=cwd)

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)

    @staticmethod
    def json_write(path, data):
        InstalledPathMigrationIntegration.write(path, json.dumps(data, indent=2) + "\n")

    def absent(self, path):
        self.assertFalse(path.exists() or path.is_symlink(), str(path))

    def legacy_absent(self):
        for root in (self.old, self.old_state, self.old_share):
            self.absent(root)

    def prepare_previous_release(self):
        # Use the published tag in normal CI and the exact reviewed M1 source during development.
        lookup = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", f"refs/tags/{M1_RELEASE}^{{commit}}"],
                                capture_output=True, text=True, env=self.env)
        self.release_ref = lookup.stdout.strip() if lookup.returncode == 0 else M1_COMMIT
        archive = self.base / "m1.tar.gz"
        self.git("archive", "--format=tar.gz", "--prefix=m1/", "-o", archive, self.release_ref, cwd=ROOT)
        with tarfile.open(archive, "r:gz") as source:
            source.extractall(self.base)
        self.previous_source = self.base / "m1"
        return archive

    def prepare_current_archive(self):
        # CI archives the checked-out tracked source, including the candidate changes
        # during development. Exercise the bootstrap's own extraction and cleanup.
        self.current_archive = self.base / "current.tar.gz"
        with tarfile.open(self.current_archive, "w:gz") as archive:
            for name in self.git("ls-files", "-z", cwd=ROOT).split("\0"):
                if name:
                    archive.add(ROOT / name, arcname="pa2s/" + name, recursive=False)
        self.downloads = self.base / "downloads"
        self.downloads.mkdir()

    @staticmethod
    def source_snapshot(root):
        records = {}
        for path in root.rglob("*"):
            info = path.lstat()
            payload = os.readlink(path) if path.is_symlink() else (
                hashlib.sha256(path.read_bytes()).hexdigest() if stat.S_ISREG(info.st_mode) else None)
            records[path.relative_to(root)] = (info.st_dev, info.st_ino, info.st_mode, payload)
        return records

    def seed_project(self):
        self.git("init", "-b", "main")
        self.write(self.project / "AGENTS.md", (self.previous_source / "shared/templates/AGENTS.block.md").read_text()
                   + "\n\n# Fixture\n" + SCOPE + "Keep this project instruction.\n")
        self.write(self.project / "docs/.doc-profile", "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\n")
        self.write(self.project / "docs/README.md", SCOPE)
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        baseline = self.git("rev-parse", "HEAD").strip()
        self.write(self.project / "docs/active-context.md", f"---\ndoc_baseline_commit: {baseline}\n---\n" + SCOPE
                   + "## State now\nFixture.\n## Unresolved\nNone.\n## Next\nNone.\n")

    def install_previous(self, mode, archive):
        # Both backup forms are genuine installer artifacts. The later upgrade omits the recall skill.
        self.foreign_skill = self.home / ".claude/skills/recall/SKILL.md"
        self.foreign_command = self.home / ".claude/commands/ai-budget.md"
        self.write(self.foreign_skill, "Original operator skill.\n")
        self.write(self.foreign_command, "Original operator command.\n")
        self.claude_settings = self.home / ".claude/settings.json"
        self.codex_settings = self.home / ".codex/hooks.json"
        self.agy_settings = self.home / ".gemini/config/hooks.json"
        self.codex_trust = self.home / ".codex/config.toml"
        for path in (self.claude_settings, self.codex_settings):
            self.json_write(path, {"foreign": "keep", "hooks": {"Stop": [
                {"hooks": [{"type": "command", "command": "foreign-stop"}]}]}})
        self.json_write(self.agy_settings, {"foreign": "keep", "hooks": {"Stop": [
            {"name": "foreign-agy", "type": "command", "command": "foreign-agy-stop"}]}})
        self.write(self.codex_trust, '# Keep the user trust configuration.\nmodel = "fixture-provider"\n')
        self.trust_before = self.codex_trust.read_bytes()
        self.write(self.home / ".codex/AGENTS.md", "Foreign Codex instruction.\n")
        self.write(self.home / ".gemini/config/AGENTS.md", "Foreign agy instruction.\n")
        if mode == "copy":
            self.run_command("sh", self.previous_source / "get.sh", "--clients", "all", "--features", "all",
                             "--no-activate-memory", "--yes", env=dict(self.env, PA2S_ARCHIVE_URL=archive.as_uri()))
        else:
            self.run_command("bash", self.previous_source / "install.sh", "--environment", "all", "--features", "all",
                             "--mode", "symlink", "--on-exist", "backup", "--yes")
        self.assertTrue((self.old / "installed.tsv").is_file())
        self.absent(self.new)
        self.run_command(sys.executable, self.old / "recall", "on", "claude", "codex", "opencode")
        self.run_command(sys.executable, self.old / "scope-guard/scope_guard_register.py", "claude", "on")
        self.run_command(sys.executable, self.old / "verification-warnings/register.py", "codex", "on")
        self.run_command(sys.executable, self.old / "ai-budget.py", "low")
        self.budget_output = self.run_command(sys.executable, self.old / "ai-budget.py")
        self.memory_flag = (self.old / "memory.on").read_bytes()
        self.memory_clients = (self.old / "memory-activated-clients.json").read_bytes()
        claude = json.loads(self.claude_settings.read_text())
        group = next(group for group in claude["hooks"]["Stop"]
                     if any(str(self.old / "recall") in hook.get("command", "") for hook in group["hooks"]))
        group["hooks"].append({"type": "command", "command": "foreign-sibling mrcall-ai-kit"})
        self.json_write(self.claude_settings, claude)
        self.before_settings = {path: json.loads(path.read_text()) for path in
                                (self.claude_settings, self.codex_settings, self.agy_settings)}
        self.before_global = {path: path.read_bytes() for path in
                              (self.home / ".codex/AGENTS.md", self.home / ".gemini/config/AGENTS.md")}
        self.before_manifests = self.manifest(self.old)
        self.assertTrue(self.before_manifests[str(self.foreign_skill.parent)][4])
        self.assertTrue(self.before_manifests[str(self.foreign_command)][4])
        if mode == "copy":
            self.assertTrue(any(row[1] == "copy" and not Path(row[3]).exists() for row in self.before_manifests.values()),
                            "The previous archive bootstrap must leave expired source paths in the manifest")

    @staticmethod
    def manifest(root):
        records = {}
        for line in (root / "installed.tsv").read_text().splitlines():
            row = line.split("\t")
            records[row[2]] = row
        return records

    def seed_data(self):
        folder = self.home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.project))
        common = {"sessionId": SESSION, "cwd": str(self.project), "isSidechain": False, "entrypoint": "cli"}
        transcript = [
            {"type": "user", "uuid": "prompt-1", "parentUuid": None, "timestamp": "2026-01-01T09:00:00.000Z",
             "origin": {"kind": "human"}, "promptSource": "typed", "message": {"role": "user", "content": MESSAGE}},
            {"type": "assistant", "uuid": "answer-1", "parentUuid": "prompt-1", "timestamp": "2026-01-01T09:00:05.000Z",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Done."}], "stop_reason": "end_turn"}},
        ]
        self.write(folder / f"{SESSION}.jsonl", "".join(json.dumps({**common, **line}) + "\n" for line in transcript))
        old_status = json.loads(self.run_command(sys.executable, self.old / "recall", "status", "--json"))
        self.old_memory_db = Path(old_status["store"])
        self.assertTrue(self.old_memory_db.is_relative_to(self.old_state))
        self.memory_rows = self.query(self.old_memory_db, "select * from messages order by client, session_id, msg_id")
        self.assertTrue(any(MESSAGE in row for row in self.memory_rows))
        self.run_command(sys.executable, self.old / "board", "--runtime", "codex", "--session-id", "fixture", "post", BOARD_MESSAGE)
        board_status = json.loads(self.run_command(sys.executable, self.old / "board", "--json", "status"))["result"]
        self.old_board_db = Path(board_status["path"])
        expected_board_home = Path(self.env.get("MRCALL_KIT_BOARD_HOME", self.old_state / "board"))
        self.assertEqual(self.old_board_db, expected_board_home / "board.sqlite3")
        self.board_rows = self.query(self.old_board_db, "select * from entries order by sequence")
        self.assertEqual(len(self.board_rows), 1)
        self.write(self.old_share / "session-close/retained.log", "Historical evidence.\n")
        self.write(self.new_share / "releases/existing.txt", "Pre-existing data.\n")
        self.external_evidence = self.base / "mrcall-ai-kit-evidence/record.txt"
        self.write(self.external_evidence, "Outside the migrated roots.\n")
        (self.old_share / "session-close/external-link").symlink_to(self.external_evidence)
        (self.old_share / "session-close/internal-link").symlink_to(self.old_share / "session-close/retained.log")
        self.old_supervision_db = None
        # The macOS CI path uses only Apple's Python, without the Linux-only
        # supervision runtime dependency. Its retained assets still migrate.
        if sys.platform != "darwin":
            self.prepare_runtime()
            self.run_command(sys.executable, self.old / "supervision/runtime.py", "run", "status")
            self.old_supervision_db = self.old_state / "supervision/state.sqlite3"
            self.supervision_meta = self.query(self.old_supervision_db, "select key, value from meta order by key")
            self.assertIn(("ledger_path", str(self.old_state / "ledger/ledger.sqlite3")), self.supervision_meta)

    @staticmethod
    def query(path, sql, parameters=()):
        # A quiescent WAL-mode database can have no sidecars, especially after
        # migration checkpoints it and restores WAL mode. Use the same
        # side-effect-free read as the migration's own preflight. If WAL data
        # exists, read it rather than treating the main file as immutable.
        assert path.is_file(), f"Missing database: {path}"
        wal = Path(str(path) + "-wal")
        shm = Path(str(path) + "-shm")
        mode = "mode=ro"
        if not wal.exists():
            mode += "&immutable=1"
        try:
            with closing(sqlite3.connect(path.as_uri() + "?" + mode, uri=True)) as conn:
                return conn.execute(sql, parameters).fetchall()
        except sqlite3.Error as error:
            with path.open("rb") as stream:
                journal_header = stream.read(20)[18:20].hex()
            raise AssertionError(
                f"SQLite {sqlite3.sqlite_version}: {path}, {mode}, journal header={journal_header}, "
                f"WAL bytes={wal.stat().st_size if wal.exists() else 'absent'}, SHM={shm.exists()}: {error}"
            ) from error

    def prepare_runtime(self):
        import websockets

        # Use the project's pinned dependency already installed by the test requirements.
        # The real runtime validates this private environment; setup need not contact PyPI.
        runtime = self.old_state / "supervision/runtime"
        runtime.parent.mkdir(mode=0o700, parents=True)
        runtime.mkdir(mode=0o700)
        venv.EnvBuilder(with_pip=False).create(runtime)
        marker = runtime / ".ai-kit-owned"
        marker.write_text("supervision-runtime-v1\n")
        marker.chmod(0o600)
        site = Path(self.run_command(runtime / "bin/python", "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))").strip())
        distribution = importlib.metadata.distribution("websockets")
        shutil.copytree(Path(websockets.__file__).parent, site / "websockets")
        for file in distribution.files:
            if file.name == "METADATA" and file.parent.name.endswith(".dist-info"):
                shutil.copytree(distribution.locate_file(file.parent), site / file.parent.name)
                break
        else:
            self.fail("Websockets distribution metadata is missing")

    def mapped(self, path):
        for previous, current in ((self.old, self.new), (self.old_state, self.new_state), (self.old_share, self.new_share)):
            if path.is_relative_to(previous):
                return current / path.relative_to(previous)
        return path

    def upgrade(self, mode, dry_run=False):
        input_text = None
        if mode == "archive-copy":
            command = ["sh", "-s", "--", "--clients", "claude", "--features", "shortcuts",
                       "--no-activate-memory", "--yes"]
            env = dict(self.env, PA2S_ARCHIVE_URL=self.current_archive.as_uri(), TMPDIR=str(self.downloads))
            input_text = (ROOT / "get.sh").read_text()
        elif mode == "copy":
            command = ["sh", ROOT / "get.sh", "--clients", "claude", "--features", "shortcuts",
                       "--no-activate-memory", "--yes"]
            env = dict(self.env, PA2S_SOURCE_DIR=str(ROOT))
        else:
            command = ["bash", ROOT / "install.sh", "--environment", "claude", "--features", "shortcuts",
                       "--mode", "symlink", "--on-exist", "skip", "--yes"]
            env = self.env
        if dry_run:
            command.append("--dry-run")
        output = self.run_command(*command, env=env, input_text=input_text)
        if mode == "archive-copy":
            self.assertEqual(list(self.downloads.iterdir()), [], "The downloaded source must be cleaned")
        return output

    def assert_registrations(self):
        for path, before in self.before_settings.items():
            expected = copy.deepcopy(before)
            # Commands registered by the fixture point at the old exact install root.
            # Foreign command text, groups, event order and timeouts must remain identical.
            def remap_commands(value):
                if isinstance(value, dict):
                    for key, item in value.items():
                        if key == "command" and isinstance(item, str):
                            value[key] = item.replace(str(self.old) + "/", str(self.new) + "/")
                        else:
                            remap_commands(item)
                elif isinstance(value, list):
                    for item in value:
                        remap_commands(item)
            remap_commands(expected)
            self.assertEqual(json.loads(path.read_text()), expected, str(path))
        self.assertEqual(self.codex_trust.read_bytes(), self.trust_before)
        self.assertEqual((self.new / "memory.on").read_bytes(), self.memory_flag)
        self.assertEqual((self.new / "memory-activated-clients.json").read_bytes(), self.memory_clients)
        plugin = self.home / ".config/opencode/plugins/pa2s-memory.ts"
        self.assertTrue(plugin.is_symlink())
        self.assertEqual(Path(os.readlink(plugin)), self.new / "memory-opencode/memory.ts")
        for path, before in self.before_global.items():
            name = 'codex' if path.parent.name == '.codex' else 'agy'
            block = (ROOT / name / 'AGENTS.block.md').read_bytes().rstrip(b'\n')
            self.assertIn(block, path.read_bytes())
            self.assertIn(f'Foreign {"Codex" if name == "codex" else "agy"} instruction.\n'.encode(), path.read_bytes())
            self.assertNotIn(b'<!-- mrcall-ai-kit:', path.read_bytes())

    def assert_assets(self, mode):
        later = self.manifest(self.new)
        inventory = runpy.run_path(str(ROOT / "shared/scripts/install_inventory.py"))
        replacements = {old: new for client in inventory["CLIENTS"]
                        for old, new in inventory["legacy_moves"](self.home, self.new, client).items()}
        if mode == "archive-copy":
            digest = runpy.run_path(str(ROOT / "shared/scripts/path-migrate.py"))["item_digest"]
        for destination, before in self.before_manifests.items():
            mapped = self.mapped(Path(destination))
            self.assertIn(str(mapped), later)
            after = later[str(mapped)]
            converted = mode == "archive-copy" and before[1] == "symlink"
            expected_mode = "copy" if converted else before[1]
            if after[1] == "retired" and before[1] != "retired":
                self.absent(mapped)
                self.assertEqual(after[4], str(self.mapped(Path(before[4]))) if before[4] else "")
                if mapped in (self.new / "router-hook.py", self.home / ".claude/commands/router.md"):
                    continue
                mapped = replacements[mapped]
                self.assertIn(str(mapped), later)
                after = later[str(mapped)]
            self.assertEqual(after[1], expected_mode, str(mapped))
            if before[4] and mapped == self.mapped(Path(destination)):
                self.assertEqual(after[4], str(self.mapped(Path(before[4]))))
                self.assertTrue(Path(after[4]).exists() or Path(after[4]).is_symlink())
            if before[1] == "retired":
                continue
            self.assertTrue(mapped.exists(), str(mapped))
            self.assertEqual(mapped.is_symlink(), expected_mode == "symlink", str(mapped))
            if mapped.is_symlink():
                self.assertFalse(Path(os.readlink(mapped)).is_relative_to(self.previous_source), str(mapped))
            if converted:
                self.assertFalse(Path(after[3]).exists(), "The former archive source has been removed")
                self.assertEqual(after[5], digest(mapped), str(mapped))
        self.assertTrue((self.new / "supervision/runtime.py").is_file())
        dependencies = {
            "ai-budget.py": ("budget_cron.py", "cron_lock.py", "resolve-models.py",
                             "requirements.json", "agents.json", "shipped-models.json"),
            "supervision/cron.py": ("supervision/cron_lock.py",),
        }
        for owner, names in dependencies.items():
            expected_mode = "copy" if mode == "archive-copy" else self.before_manifests[str(self.old / owner)][1]
            for name in names:
                path = self.new / name
                self.assertNotIn(str(self.old / name), self.before_manifests)
                self.assertIn(str(path), later)
                self.assertEqual(later[str(path)][1], expected_mode, str(path))
                self.assertTrue(path.is_file(), str(path))
                self.assertEqual(path.is_symlink(), expected_mode == "symlink", str(path))
                if mode == "archive-copy":
                    self.assertFalse(Path(later[str(path)][3]).exists(), str(path))
                    self.assertEqual(later[str(path)][5], digest(path), str(path))
        skill = self.home / ".agents/skills/pa2s-recall/SKILL.md"
        self.assertIn(".config/pa2s", skill.read_text())
        self.assertEqual((self.new / "budget").read_text().strip(), "low")

    def assert_data(self):
        for path, sql, rows in ((self.old_memory_db, "select * from messages order by client, session_id, msg_id", self.memory_rows),
                                (self.old_board_db, "select * from entries order by sequence", self.board_rows)):
            target = self.mapped(path)
            self.assertEqual(self.query(target, "PRAGMA integrity_check"), [("ok",)])
            self.assertEqual(self.query(target, sql), rows)
        catalog = self.new_state / "memory/catalog.sqlite"
        self.assertEqual(self.query(catalog, "select db_path from projects where root=?", (str(self.project),)),
                         [(str(self.mapped(self.old_memory_db)),)])
        if self.old_supervision_db is not None:
            supervision = self.mapped(self.old_supervision_db)
            expected_meta = [(key, str(self.mapped(Path(value))) if key == "ledger_path" else value)
                             for key, value in self.supervision_meta]
            self.assertEqual(self.query(supervision, "PRAGMA integrity_check"), [("ok",)])
            self.assertEqual(self.query(supervision, "select key, value from meta order by key"), expected_meta)
        self.assertEqual((self.new_share / "session-close/retained.log").read_text(), "Historical evidence.\n")
        self.assertEqual((self.new_share / "releases/existing.txt").read_text(), "Pre-existing data.\n")
        self.assertEqual(Path(os.readlink(self.new_share / "session-close/external-link")), self.external_evidence)
        self.assertEqual(Path(os.readlink(self.new_share / "session-close/internal-link")), self.new_share / "session-close/retained.log")

    def exercise(self, mode, archive_upgrade=False):
        if mode == "symlink" and not archive_upgrade:
            self.env["MRCALL_KIT_BOARD_HOME"] = str(self.home / "custom-board")
        archive = self.prepare_previous_release()
        self.seed_project()
        self.install_previous(mode, archive)
        self.seed_data()
        upgrade_mode = "archive-copy" if archive_upgrade else mode
        if archive_upgrade:
            self.prepare_current_archive()
            checkout_before = self.source_snapshot(self.previous_source)
        old_source = self.previous_source / "codex/skills/recall/SKILL.md"
        old_source_bytes = old_source.read_bytes()
        old_manifest_bytes = (self.old / "installed.tsv").read_bytes()
        dry_run_output = self.upgrade(upgrade_mode, dry_run=True)
        if archive_upgrade:
            self.assertIn("source-backed symlink assets to standalone copies", dry_run_output)
            self.assertEqual(self.source_snapshot(self.previous_source), checkout_before)
        self.assertEqual((self.old / "installed.tsv").read_bytes(), old_manifest_bytes)
        self.absent(self.new)
        self.absent(self.new_state)
        for path, before in self.before_settings.items():
            self.assertEqual(json.loads(path.read_text()), before)
        self.assertEqual(self.query(self.old_memory_db, "select * from messages order by client, session_id, msg_id"), self.memory_rows)
        self.assertEqual(self.query(self.old_board_db, "select * from entries order by sequence"), self.board_rows)
        self.upgrade(upgrade_mode)
        self.legacy_absent()
        self.assertEqual(old_source.read_bytes(), old_source_bytes)
        self.assert_assets(upgrade_mode)
        self.assert_registrations()
        self.assert_data()  # Compare raw database rows before a reader can re-import the fixture transcript.
        status = json.loads(self.run_command(sys.executable, self.new / "recall", "status", "--json"))
        self.assertEqual(status["store"], str(self.mapped(self.old_memory_db)))
        for client, active in (("claude", True), ("codex", True), ("agy", False), ("opencode", True)):
            self.assertEqual(status["activation"][client]["enabled"], active, (client, status["activation"]))
        self.assertIn(MESSAGE, self.run_command(sys.executable, self.new / "recall", "session", SESSION))
        self.assertIn(BOARD_MESSAGE, self.run_command(sys.executable, self.new / "board", "feed"))
        self.assertIn("Entries: 1", self.run_command(sys.executable, self.new / "board", "status"))
        budget_output = self.run_command(sys.executable, self.new / "ai-budget.py")
        previous_output = self.budget_output.replace(str(self.old) + "/", str(self.new) + "/").replace("/ai-budget ", "/pa2s-models ")
        self.assertTrue(budget_output.startswith(previous_output), budget_output)
        selection = json.loads((self.new / "shipped-models.json").read_text())
        dates = selection["as_of"]
        selection_lines = budget_output.removeprefix(previous_output).splitlines()
        self.assertEqual(len(selection_lines), 3, selection_lines)
        for line, runtime, label in zip(selection_lines[:2], ("claude", "opencode"), ("Claude Code", "OpenCode")):
            date = dates.get(runtime, dates.get("catalogue"))
            self.assertTrue(date, runtime)
            self.assertRegex(line, rf"^{label} selection: {re.escape(date)} \(\d+\.\d hours old\)$")
        self.assertEqual(selection_lines[2], "Daily refresh: off")
        if self.old_supervision_db is not None:
            self.run_command(sys.executable, self.new / "supervision/runtime.py", "run", "status")
        self.run_command(sys.executable, self.new / "doc-migrate.py", "apply", "--repo", self.project,
                         "--transaction", self.base / "doc-migration")
        self.run_command(sys.executable, self.new / "doc-check.py", "--repo", self.project)
        self.upgrade(upgrade_mode)
        self.legacy_absent()
        self.assert_assets(upgrade_mode)
        self.assert_registrations()
        self.assert_data()
        self.run_command("bash", ROOT / "uninstall.sh", "--dry-run")
        self.assert_assets(upgrade_mode)
        self.run_command("bash", ROOT / "uninstall.sh", "--yes", "--restore-backups")
        self.legacy_absent()
        self.assertEqual(self.foreign_command.read_text(), "Original operator command.\n")
        self.assertEqual(self.foreign_skill.read_text(), "Original operator skill.\n")
        self.absent(self.new / "recall")
        self.absent(self.home / ".config/opencode/plugins/pa2s-memory.ts")
        self.assertEqual(self.codex_trust.read_bytes(), self.trust_before)
        self.assertEqual(self.query(self.mapped(self.old_board_db), "select * from entries order by sequence"), self.board_rows)
        if archive_upgrade:
            self.assertEqual(self.source_snapshot(self.previous_source), checkout_before)

    def test_copy_bootstrap_upgrade_from_previous_release(self):
        self.exercise("copy")

    def test_symlink_upgrade_with_explicit_board_home(self):
        self.exercise("symlink")

    def test_archived_bootstrap_copy_from_legacy_symlink(self):
        self.exercise("symlink", archive_upgrade=True)


if __name__ == "__main__":
    unittest.main()
