"""End-to-end stdlib tests for doc-check.py."""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
import random
import shutil
import string
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).parents[1] / "doc-check.py"
COMMANDS = Path(__file__).parents[2] / "commands"
HARNESS_DOC = Path(__file__).parents[3] / "docs" / "documentation-harness.md"
HARNESS_TEMPLATE = Path(__file__).parents[2] / "templates" / "AGENTS.block.md"
UPDATE_COMMAND = "curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh"
SCOPE = (
    "<!-- doc-scope:start -->\n"
    "Scope: Test routing document.\n"
    "<!-- doc-scope:end -->\n"
)


def harness_rules() -> str:
    return HARNESS_TEMPLATE.read_text(encoding="utf-8")


def flowed(path: Path) -> str:
    """A document's prose with all whitespace collapsed.

    Contract and command prose wrap at the margin, so a substring assertion on a
    sentence would break the moment an untouched paragraph is reflowed. Matching
    on collapsed whitespace pins the rule and not the line breaks.
    """
    return " ".join(path.read_text(encoding="utf-8").split())


def load_checker():
    """Import doc-check.py as a module (its hyphen keeps it off the import path).

    Only for assertions about a single function in isolation; everything else
    goes through the CLI, which is how the harness actually invokes it.
    """
    spec = importlib.util.spec_from_file_location("doc_check", CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Repository(unittest.TestCase):
    """A clean leaf repository, copied for each test, and a kit home with no `recall` in it.

    Every run gets that kit home, so that no result depends on the memory feature
    of the machine the tests run on.
    """

    @classmethod
    def setUpClass(cls) -> None:
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.template = root = Path(holder.name) / "repo"
        (root / "docs" / "execution-plans").mkdir(parents=True)
        (root / "README.md").write_text("# Readme\n", encoding="utf-8")
        (root / "AGENTS.md").write_text(harness_rules() + "# Index\n\n" + SCOPE, encoding="utf-8")
        (root / "docs" / "README.md").write_text("# Docs\n\n" + SCOPE, encoding="utf-8")
        cls.write_profile(root)
        for args in (("init", "-b", "main"), ("config", "user.email", "tests@example.invalid"),
                     ("config", "user.name", "Tests"), ("add", "."), ("commit", "-m", "initial")):
            cls.git_in(root, *args)
        baseline = cls.git_in(root, "rev-parse", "HEAD").stdout.strip()
        (root / "docs" / "active-context.md").write_text(
            f"---\ndoc_baseline_commit: {baseline}\n---\n# Context\n\n{SCOPE}", encoding="utf-8"
        )

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        shutil.copytree(self.template, self.root)
        self.kit_home = Path(temp.name) / "kit-home"
        self.kit_home.mkdir()
        self.outside = Path(temp.name) / "outside.md"
        self.outside.write_text("outside any repository\n", encoding="utf-8")
        self.env = dict(os.environ, PA2S_HOME=str(self.kit_home))
        for name in ("MRCALL_KIT_HOME", "MRCALL_KIT_MEMORY_HOME", "MRCALL_KIT_MEMORY_SLICE_TIMEOUT",
                     "PA2S_MEMORY_HOME", "PA2S_MEMORY_SLICE_TIMEOUT"):
            self.env.pop(name, None)

    @staticmethod
    def write_profile(root: Path, extra: str = "", *, mode: str = "leaf", version: str = "9") -> None:
        (root / "docs" / ".doc-profile").write_text(
            f"harness_version = {version}\nmode = {mode}\nindex_file = AGENTS.md\n{extra}", encoding="utf-8"
        )

    def profile(self, extra: str = "", **values: str) -> None:
        self.write_profile(self.root, extra, **values)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def git_in(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=True)

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.git_in(self.root, *args)

    def check(self, *flags: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), *flags],
            text=True, capture_output=True, env=self.env,
        )

    def startup(self) -> tuple[subprocess.CompletedProcess[str], dict]:
        result = self.check("--startup", "--json")
        return result, json.loads(result.stdout)


class DocCheckTests(Repository):
    def test_clean_repo_reports_mechanical_gate(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("MECHANICAL GATE CLEAN", result.stdout)
        self.assertIn("harness v9", result.stdout)

    def test_all_commands_embed_the_checker_harness_version(self) -> None:
        checker_source = CHECKER.read_text(encoding="utf-8")
        self.assertIn("HARNESS_VERSION = 9", checker_source)
        for name in ("doc-create.md", "doc-start.md", "doc-end.md"):
            command = (COMMANDS / name).read_text(encoding="utf-8")
            expected = "This workflow is v9" if name == "doc-start.md" else "implements `harness_version = 9`"
            self.assertIn(expected, command, name)

    def test_workflows_and_contract_keep_the_rules_only_prose_carries(self) -> None:
        """No code enforces these rules, so an edit that drops one breaks nothing else."""
        critic = COMMANDS.parent / "skills" / "doc-critic" / "SKILL.md"
        rules = {
            COMMANDS / "doc-create.md": (
                "doc-migrate.py", "dry-run", "compatibility",
                "`docs/briefs/`", "YYYY-MM-DD-<slug>.md",
            ),
            critic: (
                "Scope declarations — validate meaning, not only syntax",
                "misleading or over-broad declaration", "do not invent a replacement",
            ),
            COMMANDS / "doc-start.md": ("docs/projects/**", "docs/sessions/**", "--startup"),
            # Text once "split" out of an index went into a generated file, to be destroyed.
            COMMANDS / "doc-end.md": (
                "Work trace", "## Oversized docs — reviewed", "`docs/harness-backlog.md`",
                "$kit/doc-end/oversized.md", "$kit/doc-end/release.md",
            ),
            COMMANDS.parent / "doc-end" / "oversized.md": (
                "`split` means deletion, never relocation.", "Never move text into a generated file.",
                "A durable document is never an append target.",
                "belongs in the template that produces the file",
                "keep whole", "split logs, never split indexes",
            ),
            HARNESS_DOC: (
                "Bytes divided by four are only a token estimate.",
                "Cumulative billed tokens and visible text totals are not actual context occupancy.",
                "`Oversized docs — reviewed` ledger in `docs/harness-backlog.md`",
                "`doc-start` reports size advisories without editing files. During `doc-end`",
                "deletion-first split rules in `shared/doc-end/oversized.md`",
                "do not relocate redundant prose into existing or generated documents",
            ),
        }
        for path, sentences in rules.items():
            for sentence in sentences:
                with self.subTest(document=path.name, sentence=sentence):
                    self.assertIn(sentence, flowed(path))
        self.assertNotIn("Oversized docs — reviewed", flowed(COMMANDS / "doc-start.md"))

    def test_required_routing_docs_each_need_one_valid_scope(self) -> None:
        required = ("AGENTS.md", "docs/README.md", "docs/active-context.md")
        for rel in required:
            path = self.root / rel
            path.write_text(path.read_text(encoding="utf-8").replace(SCOPE, ""), encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[DOC SCOPE]", result.stdout)
        for rel in required:
            self.assertIn(f"{rel}: missing required doc-scope block", result.stdout)

    def test_malformed_scopes_are_refused_even_where_scope_is_optional(self) -> None:
        start, end = "<!-- doc-scope:start -->\n", "<!-- doc-scope:end -->\n"
        cases = {
            "duplicate": (SCOPE + SCOPE, "found 2 start, 2 end"),
            "partial": (start + "Scope: partial\n", "found 1 start, 0 end"),
            "reversed": (end + "Scope: reversed\n" + start, "delimiters are out of order"),
            "prefix": (start + "Purpose: one\n" + end, "content must begin with `Scope:`"),
            "empty": (start + "Scope: \n" + end, "`Scope:` text must not be empty"),
            "external": (
                "<!-- doc-index-scope:start -->\nIndex: AGENTS.md\nScope: old\n<!-- doc-index-scope:end -->\n",
                "obsolete external index-scope",
            ),
        }
        for name, (body, _) in cases.items():
            self.write(f"docs/{name}.md", body)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        for name, (_, expected) in cases.items():
            with self.subTest(name):
                reported = [line for line in result.stdout.splitlines() if f"docs/{name}.md:" in line]
                self.assertTrue(any(expected in line for line in reported), result.stdout)

    def test_external_scope_message_names_the_installed_protocol(self) -> None:
        checker = load_checker()
        self.write(
            "docs/old.md",
            "<!-- doc-index-scope:start -->\nIndex: AGENTS.md\nScope: old\n<!-- doc-index-scope:end -->\n",
        )
        result = self.check()
        self.assertIn(f"harness v{checker.HARNESS_VERSION} requires inline scope", result.stdout)

    def test_absent_multiline_and_fenced_example_scopes_are_accepted(self) -> None:
        self.write("docs/absent.md", "# Optional\n")
        self.write("docs/multiline.md", SCOPE.replace("document.", "document; it does\nnot own design."))
        self.write("docs/example.md", "# Example\n\n```markdown\n" + SCOPE + SCOPE + "```\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_index_exactly_at_the_default_line_limit_passes(self) -> None:
        body = harness_rules() + SCOPE
        self.write("AGENTS.md", body + "repository owned\n" * (200 - len(body.splitlines())))
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_thin_index_limit_is_configurable_and_zero_disables_it(self) -> None:
        """A dense index passes a line limit while being the dearest file a session loads,
        so the failure carries bytes and tokens too."""
        size = (self.root / "AGENTS.md").stat().st_size
        lines = len((self.root / "AGENTS.md").read_text(encoding="utf-8").splitlines())
        self.profile("index_max_lines = 2\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[THIN INDEX]", result.stdout)
        self.assertIn(f"AGENTS.md has {lines} lines, {size:,} bytes, ~{size // 4:,} tokens", result.stdout)
        self.profile("index_max_lines = 0\n")
        self.assertEqual(self.check().returncode, 0)

    def test_legacy_instruction_files_are_refused(self) -> None:
        self.write("CLAUDE.md", harness_rules() + "project rule\n")
        self.write(".claude/rules/doc-harness.md", "# Obsolete\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[HARNESS TEMPLATE]", result.stdout)
        for rel in ("CLAUDE.md", ".claude/rules/doc-harness.md"):
            self.assertIn(f"- {rel}: legacy or foreign instruction file remains; "
                          "single-entry compatibility unresolved", result.stdout)

    def test_managed_harness_comparison_does_not_normalize_crlf(self) -> None:
        (self.root / "AGENTS.md").write_bytes(
            HARNESS_TEMPLATE.read_bytes().replace(b"\n", b"\r\n")
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[HARNESS TEMPLATE]", result.stdout)
        self.assertIn("differs from canonical template", result.stdout)

    def test_managed_block_rejects_duplicate_partial_malformed_and_fenced_markers(self):
        index = self.root / "AGENTS.md"
        canonical = index.read_bytes()
        cases = [canonical + HARNESS_TEMPLATE.read_bytes(), canonical.replace(b"delivery:end", b"delivery:broken"), b"```\n" + canonical + b"```\n", canonical.replace(b"<!-- pa2s:delivery:start -->", b" <!-- pa2s:delivery:start -->"), canonical.replace(b"<!-- pa2s:delivery:start -->", b"<!-- mrcall-ai-kit:delivery:start -->")]
        for data in cases:
            index.write_bytes(data)
            self.assertIn("[HARNESS TEMPLATE]", self.check().stdout)


    def test_only_real_links_are_checked_in_every_document(self) -> None:
        """Ordinary code matches the link pattern: `Array.fill[Byte](packetSize)`.

        Fenced blocks and inline spans are both blanked, and the dead link beside
        them is still found, in a nested folder and in the archive alike.
        """
        self.write("docs/briefs/nested/2026-01-01-code.md", (
            "# Code\n\n"
            "```scala\nval buf = Array.fill[Byte](packetSize)(0)\n```\n\n"
            'Inline, mid-sentence: `get[String]("from")` is a field read.\n'
            '~~~python\nd = payload["k"](arg)\n~~~\n'
            "[gone](nowhere.md)\n"
        ))
        self.write("docs/active-context-archive.md", "## old\n[missing](nope.md)\n")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("[DEAD LINKS]", result.stdout)
        self.assertEqual(
            [line.strip() for line in result.stdout.splitlines() if "dead link" in line],
            ["- docs/active-context-archive.md → dead link: (nope.md)",
             "- docs/briefs/nested/2026-01-01-code.md → dead link: (nowhere.md)"],
        )

    def test_a_key_in_a_document_fails_the_gate_and_is_not_printed(self) -> None:
        """Assembled here, so that no tracked file holds a string shaped like a key."""
        draw = random.Random(9).choices
        mixed = "".join(draw(string.ascii_letters + string.digits, k=200))
        upper = "".join(draw(string.ascii_uppercase + "234567", k=16))
        lower = "".join(draw("0123456789abcdef", k=64))
        begin = "-----BEGIN " + "PRIVATE KEY-----"
        keys = [
            ("private key", begin + "\\n" + mixed[:64] + "\\n"),
            ("private key", begin.replace("PRIVATE", "RSA PRIVATE") + "\nProc-Type: 4,ENCRYPTED\n\n" + mixed[:64]),
            ("Anthropic key", "sk-" + "ant-api03-" + mixed[:93] + "AA"),
            ("OpenAI key", "sk-" + "proj-" + mixed[:74] + "T3Blbk" + "FJ" + mixed[74:148]),
            ("OpenAI key", "sk-" + mixed[:20] + "T3Blbk" + "FJ" + mixed[20:40]),
            ("GitHub token", "ghp" + "_" + mixed[:36]),
            ("GitHub token", "github" + "_pat_" + mixed[:22] + "_" + mixed[22:81]),
            ("AWS access key", "AK" + "IA" + upper),
            ("Slack token", "xox" + "b-2147483647-2147483647123-" + mixed[:24]),
            ("Slack token", "xapp" + "-1-A0" + upper[:9] + "-2147483647123-" + lower),
        ]
        text, expected = "# Notes\n\n```\n", []
        for kind, key in keys:
            expected.append(f"docs/leak.md:{text.count(chr(10)) + 1}: {kind};")
            text += f"value = {key}\n"
        (self.root / "docs" / "leak.md").write_text(text + "```\n", encoding="utf-8")
        self.git("add", "docs/leak.md")
        # A document nobody has added yet is reported too: the next commit would carry it.
        (self.root / "docs" / "new.md").write_text(keys[5][1] + "\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        for message in [*expected, "docs/new.md:1: GitHub token;"]:
            self.assertIn(message, result.stdout)
        self.assertEqual(result.stdout.count("revoke the key"), len(keys) + 1, result.stdout)
        for part in (mixed[:16], upper[:9], lower[:16]):
            self.assertNotIn(part, result.stdout + result.stderr)

    def test_placeholders_and_ignored_documents_pass_the_secret_check(self) -> None:
        begin, end = "-----BEGIN " + "PRIVATE KEY-----", "-----END " + "PRIVATE KEY-----"
        (self.root / "docs" / "setup.md").write_text("\n".join([
            f"The file starts with `{begin}`; its SHA-256 is {'0f1e2d3c' * 8}.",
            f'"private_key": "{begin}\\n...\\n{end}\\n"',
            f"{begin}\n{'X' * 64}\n{end}",
            f"{begin}\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC...\n{end}",
            "sk-" + "ant-api03-...", "sk-" + "ant-api03-" + "x" * 95, "sk-" + "proj-your-key-here",
            "ghp" + "_" + "x" * 36, "ghp" + "_" + string.ascii_lowercase + string.digits,
            "AK" + "IA" + "IOSFODNN7" + "EXAMPLE", "AK" + "IA" + "X" * 16,
            "xox" + "b-000000000000-0000000000000-" + string.ascii_lowercase[:24],
        ]) + "\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("docs/private.md\n", encoding="utf-8")
        (self.root / "docs" / "private.md").write_text(
            "ghp" + "_" + "".join(random.Random(9).choices(string.ascii_letters, k=36)) + "\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def untracked_links(self) -> list[str]:
        """The targets the gate says a fresh clone would not have."""
        result = self.check()
        reported = [line.rsplit("(", 1)[1].rstrip(")") for line in result.stdout.splitlines()
                    if "docs/link.md → link target is not tracked by Git: (" in line]
        self.assertEqual(result.returncode, 1 if reported else 0, result.stdout)
        return reported

    def test_only_an_ignored_link_target_is_reported(self) -> None:
        """Git never ships an ignored file, so its link works only on this machine. A new
        brief, linked before its first `git add`, is ordinary unfinished work."""
        self.write(".gitignore", "docs/loose.md\n")
        self.write("docs/loose.md", "ignored\n")
        self.write("docs/fresh.md", "brand new\n")
        self.write("docs/link.md", "[tracked](../README.md) [fresh](fresh.md) [loose](loose.md)\n")
        self.assertEqual(self.untracked_links(), ["loose.md"])

    def test_link_outside_any_git_repository_is_reported(self) -> None:
        """By an absolute path and by a relative one: a `..` path once walked the wrong
        parents, and passed."""
        relative = os.path.relpath(self.outside, self.root / "docs")
        self.write("docs/link.md", f"[absolute]({self.outside}) [relative]({relative})\n")
        self.assertEqual(self.untracked_links(), [str(self.outside), relative])

    def test_failing_check_ignore_is_reported_not_passed(self) -> None:
        """Exit 128, on a path outside the repository, must not read as "nothing is ignored"."""
        checker = load_checker()
        self.assertIsNone(checker.ignored_and_untracked(self.root, ["../outside-the-repo.txt"]))
        self.assertEqual(checker.ignored_and_untracked(self.root, []), set())

    def test_a_linked_symlink_is_judged_by_its_own_entry_not_its_target(self) -> None:
        """A fresh clone gets the tracked entry itself, wherever it points on this machine."""
        self.write(".gitignore", "docs/ignored.md\n")
        for name in ("tracked", "untracked", "ignored"):
            (self.root / "docs" / f"{name}.md").symlink_to(self.outside)
        self.git("add", "docs/tracked.md")
        self.write("docs/link.md", "[a](tracked.md) [b](untracked.md) [c](ignored.md)\n")
        self.assertEqual(self.untracked_links(), ["ignored.md"])

    def test_link_into_a_nested_repository_is_checked_against_its_own_index(self) -> None:
        """Meta mode holds sub-repositories: a target inside one follows that one's rules."""
        nested = self.root / "docs" / "nested-repo"
        self.write("docs/nested-repo/.gitignore", "ignored.txt\n")
        for name in ("tracked", "ignored", "untracked"):
            self.write(f"docs/nested-repo/{name}.txt", "text\n")
        self.git_in(nested, "init")
        self.git_in(nested, "add", "tracked.txt", ".gitignore")
        self.write("docs/link.md", "[a](nested-repo/tracked.txt) [b](nested-repo/ignored.txt) "
                                   "[c](nested-repo/untracked.txt)\n")
        self.assertEqual(self.untracked_links(), ["nested-repo/ignored.txt"])

    def test_non_git_root_keeps_existence_only_behavior(self) -> None:
        shutil.rmtree(self.root / ".git")
        self.write("docs/link.md", "[ok](README.md)\n[gone](nope.md)\n")
        errors = load_checker().check_dead_links(self.root, "AGENTS.md", "AGENTS.md")
        self.assertEqual(errors, ["docs/link.md → dead link: (nope.md)"])

    def test_every_invalid_profile_value_is_named(self) -> None:
        self.write("INDEX.txt", "index\n")
        self.write("docs/.doc-profile", (
            "harness_version = 9\nschema_version = 2\nmode = other\nindex_file = INDEX.txt\n"
            "harness_file = CLAUDE.md\nbuild =\nrelease =\nunknown = yes\n"
            "index_max_lines = no\ndoc_max_lines = abc\n"
        ))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[PROFILE]", result.stdout)
        for message in (
            "unknown key `unknown`", "`mode` must be `leaf` or `meta`", "`schema_version` must be `1`",
            "`index_file` must be a Markdown (`.md`) file", "requires `index_file = AGENTS.md`",
            "removes `harness_file`", "`build` must not be empty", "`release` must not be empty",
            "`index_max_lines` must be a non-negative integer", "`doc_max_lines` must be a non-negative integer",
        ):
            self.assertIn(message, result.stdout)

    def test_optional_profile_keys_are_accepted(self) -> None:
        self.profile("schema_version = 1\nrelease = scripts/release.sh\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_unsupported_harness_versions_name_the_way_out(self) -> None:
        cases = {
            None: ("missing `harness_version`", "pa2s-init cannot migrate"),
            "0": ("must be a positive integer",),
            "7": ("docs harness version 7 is older than installed version 9", "migrate docs/"),
            "8": ("docs harness version 8 is older than installed version 9", "migrate docs/"),
            "10": ("newer than installed version 9", "upgrade the installed", UPDATE_COMMAND),
        }
        for version, expected in cases.items():
            with self.subTest(version=version):
                if version is None:
                    self.write("docs/.doc-profile", "mode = leaf\nindex_file = AGENTS.md\n")
                else:
                    self.profile(version=version)
                result, facts = self.startup()
                self.assertEqual(result.returncode, 1)
                self.assertEqual(facts["profile_version"], version)
                self.assertEqual(len(facts["violations"]["PROFILE"]), 1)
                for text in expected:
                    self.assertIn(text, facts["violations"]["PROFILE"][0])
                if version != "10":
                    self.assertNotIn(UPDATE_COMMAND, facts["violations"]["PROFILE"][0])

    def test_incomplete_installed_checker_names_the_update_command(self) -> None:
        checker = self.kit_home / "doc-check.py"
        shutil.copyfile(CHECKER, checker)
        self.env.pop("PA2S_DOC_HARNESS_TEMPLATE", None)
        for flags, problem in (
            ([], "canonical AGENTS.md managed block is not installed"),
            (["--completion", "check"], "completion helper is not installed"),
        ):
            with self.subTest(flags=flags):
                result = subprocess.run(
                    [sys.executable, str(checker), "--repo", str(self.root), "--json", *flags],
                    env=self.env, text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                data = json.loads(result.stdout)
                reasons = data["reasons"] if flags else data["violations"]["HARNESS TEMPLATE"]
                self.assertTrue(any(problem in reason and UPDATE_COMMAND in reason for reason in reasons))

    def test_every_plan_status_is_valid_and_only_unfinished_plans_are_open(self) -> None:
        for status in ("planned", "active", "blocked", "failed", "completed", "superseded"):
            self.write(f"docs/execution-plans/2026-10-23-{status}.md", f"---\nstatus: {status}\n---\n# Attempt\n")
        result, facts = self.startup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual({item["status"] for item in facts["open_plans"]}, {"planned", "active", "blocked"})

    def test_invalid_and_duplicate_statuses_stay_open_and_visible(self) -> None:
        """A duplicate whose last value closes the file must not hide it."""
        self.write("docs/execution-plans/2026-10-23-invalid.md", "---\nstatus: failure\n---\n")
        self.write("docs/execution-plans/2026-10-23-duplicate.md", "---\nstatus: active\nstatus: failed\n---\n")
        self.write("docs/known-issues/duplicate.md", "---\nstatus: open\nstatus: fixed\n---\n")
        result, facts = self.startup()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual([item["status"] for item in facts["open_plans"]], ["unknown", "unknown"])
        self.assertEqual([item["status"] for item in facts["open_issues"]], ["unknown"])
        duplicate, invalid = facts["violations"]["PLAN STATUS"]
        self.assertIn("exactly one `status`", duplicate)
        self.assertIn("invalid status `failure`", invalid)
        self.assertIn("duplicate", facts["advisories"]["unstated_issues"][0])

    def test_missing_baseline_commit_is_a_violation(self) -> None:
        self.write("docs/active-context.md", "---\ndoc_baseline_commit: deadbeef\n---\n")
        result = self.check()
        self.assertIn("[BASELINE]", result.stdout)
        self.assertIn("does not exist", result.stdout)

    def test_existing_non_ancestor_baseline_is_a_violation(self) -> None:
        orphan = self.git("commit-tree", "HEAD^{tree}", "-m", "orphan").stdout.strip()
        self.write("docs/active-context.md", f"---\ndoc_baseline_commit: {orphan}\n---\n")
        self.assertIn("not an ancestor of HEAD", self.check().stdout)

    def test_living_context_accepts_only_the_canonical_sections(self) -> None:
        """Whatever their case, with subsections, and with any heading inside a code fence."""
        context = self.root / "docs" / "active-context.md"
        original = context.read_text(encoding="utf-8")
        context.write_text(original + (
            "\n## state now\nfine\n### a subsection is fine\n"
            "```markdown\n## 2026-05-28 — an example, not a section\n```\n~~~\n## nor is this\n~~~\n"
            "\n## Unresolved\n- none\n\n## NEXT\n- ship\n"
        ), encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        context.write_text(original + (
            "\n## State now\nfine\n\n## 2026-05-28 — what we did\nnarrative\n\n## Next\n- ship\n"
        ), encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[LIVING CONTEXT]", result.stdout)
        self.assertIn("2026-05-28 — what we did", result.stdout)
        self.assertIn("active-context-archive.md", result.stdout)

    def test_a_missing_living_context_is_reported_not_raised(self) -> None:
        (self.root / "docs" / "active-context.md").unlink()
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("docs/active-context.md: required doc-scope routing document does not exist", result.stdout)

    def test_an_undecodable_document_is_named_without_a_second_violation(self) -> None:
        context = self.root / "docs" / "active-context.md"
        context.write_bytes("# Context\n\nCaf\xe9 au lait\n".encode("latin-1"))
        self.write("docs/note.md", "[missing](nope.md)\n")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("[DEAD LINKS]", result.stdout)
        self.assertIn("docs/note.md", result.stdout)
        for group in ("[DOC SCOPE]", "[BASELINE]", "[LIVING CONTEXT]"):
            self.assertNotIn(group, result.stdout)
        self.assertEqual(result.stdout.count("docs/active-context.md: cannot be decoded as UTF-8"), 1, result.stdout)
        self.assertNotIn("missing required doc-scope block", result.stdout)
        self.assertNotIn("missing frontmatter `doc_baseline_commit`", result.stdout)

    def test_an_undecodable_document_is_named_exactly_once_in_every_form(self) -> None:
        """docs/active-context.md is read by DEAD LINKS, DOC SCOPE, SECRETS, BASELINE and LIVING
        CONTEXT alike; a decode failure there names the file once in the whole report, not once per
        check that reads it, and still reports every real, unrelated violation."""
        context = self.root / "docs" / "active-context.md"
        context.write_bytes("# Context\n\nCaf\xe9 au lait\n".encode("latin-1"))
        self.write("docs/note.md", "[missing](nope.md)\n")
        for flags in ((), ("--startup",), ("--json",), ("--startup", "--json")):
            with self.subTest(flags=flags):
                result = self.check(*flags)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(result.stdout.count("docs/active-context.md: cannot be decoded as UTF-8"), 1, result.stdout)
                self.assertIn("docs/note.md", result.stdout)

    def test_the_archive_may_grow_and_hold_dated_sections(self) -> None:
        """Cold storage grows forever by design; only active-context.md is shaped and sized."""
        self.write("docs/active-context-archive.md", "## 2026-05-28 — old\nnarrative\n" * 2500)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("advisory", result.stdout)

    def test_oversized_docs_are_reported_without_failing_the_gate(self) -> None:
        """A session must never open docs/projects/**, so a path and a size is the only
        way it can learn that one has exploded."""
        self.write("docs/projects/acme/status.md", "filler\n" * 500)
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("MECHANICAL GATE CLEAN", result.stdout)
        self.assertIn("docs/projects/acme/status.md: 500 lines", result.stdout)
        self.assertIn("NOT a gate failure", result.stdout)

    def test_size_report_gives_reproducible_sizes_largest_first(self) -> None:
        """The numbers are those of `wc -l` and `wc -c`: a form feed or a unicode separator
        is not a line, and a CRLF file keeps its carriage returns. A document exactly at the
        limit is not reported. Tokens are bytes over four, a stated convention."""
        docs = self.root / "docs"
        for name, count in (("at-limit", 100), ("over", 101), ("alpha", 200), ("beta", 200), ("big", 300)):
            self.write(f"docs/{name}.md", "filler\n" * count)
        self.write("docs/feed.md", "filler\n" * 101 + "a\x0cb\x0cc\u2028d\n")
        (docs / "crlf.md").write_bytes(b"filler\r\n" * 150)
        self.profile("doc_max_lines = 100\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        limit = "(advisory limit: 100 lines)"
        self.assertEqual(
            [line.strip() for line in result.stdout.splitlines() if line.strip().startswith("- docs/")],
            [f"- docs/big.md: 300 lines, 2,100 bytes, ~525 tokens {limit}",
             f"- docs/alpha.md: 200 lines, 1,400 bytes, ~350 tokens {limit}",
             f"- docs/beta.md: 200 lines, 1,400 bytes, ~350 tokens {limit}",
             f"- docs/crlf.md: 150 lines, 1,200 bytes, ~300 tokens {limit}",
             f"- docs/feed.md: 102 lines, 717 bytes, ~179 tokens {limit}",
             f"- docs/over.md: 101 lines, 707 bytes, ~176 tokens {limit}"],
        )
        self.profile("doc_max_lines = 0\n")
        self.assertNotIn("advisory", self.check().stdout)

    def test_negative_doc_max_lines_reports_nothing_beyond_the_profile_error(self) -> None:
        """A negative limit must not make every document oversized under the real answer."""
        self.write("docs/any.md", "filler\n" * 5)
        self.profile("doc_max_lines = -1\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("`doc_max_lines` must be a non-negative integer", result.stdout)
        self.assertNotIn("advisory", result.stdout)

    def test_size_report_degrades_instead_of_raising(self) -> None:
        """An exception in an advisory would block a commit over a long document.

        Driven directly: through the CLI, an undecodable document already stops
        `check_dead_links`, which runs first.
        """
        (self.root / "docs" / "binary.md").write_bytes(b"\xff\xfe\x00bad\n" * 500)
        self.write("docs/fine.md", "filler\n" * 50)
        warnings = load_checker().check_doc_sizes(self.root, "AGENTS.md", "missing-harness.md", 10)
        self.assertEqual(
            [w for w in warnings if not w.startswith("AGENTS.md:")],
            ["docs/fine.md: 50 lines, 350 bytes, ~87 tokens (advisory limit: 10 lines)"],
        )

    def test_size_report_survives_a_doc_outside_the_repo_root(self) -> None:
        """Profile validation accepts an index reached through a symlink alias of the root,
        where `relative_to` would raise. Nothing in normal use reaches this guard."""
        alias = self.root.with_name("alias")
        alias.symlink_to(self.root, target_is_directory=True)
        self.write("long.md", "filler\n" * 50)
        warnings = load_checker().check_doc_sizes(self.root, str(alias / "long.md"), "missing-harness.md", 10)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("long.md: 50 lines", warnings[0])

    def test_undated_trace_files_are_reported_without_failing_the_gate(self) -> None:
        """Advisory on purpose: blocking on a filename would break every repository older
        than the convention. A README there is routing, not a trace."""
        self.write("docs/briefs/README.md", "# Briefs\n")
        self.write("docs/briefs/notes.md", "# Notes\n")
        self.write("docs/execution-plans/work.md", "---\nstatus: active\n---\n# W\n")
        self.write("docs/execution-plans/2026-08-14-ok.md", "---\nstatus: active\n---\n# OK\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("2 undated work-trace file(s), NOT a gate failure", result.stdout)
        self.assertIn("docs/briefs/notes.md", result.stdout)
        self.assertIn("docs/execution-plans/work.md", result.stdout)

    def test_session_status_must_be_one_open_or_closed(self) -> None:
        cases = {
            "invalid": ("---\nstatus: doing\n---\n", "invalid status `doing`"),
            "duplicate": ("---\nstatus: open\nstatus: closed\n---\n", "exactly one `status`"),
            "missing": ("---\nsession_id: abc\n---\n", "frontmatter is missing `status`"),
            "bare": ("no frontmatter here\n", "missing YAML frontmatter with `status`"),
        }
        for name, (body, _) in cases.items():
            self.write(f"docs/sessions/{name}.md", body)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[SESSION STATUS]", result.stdout)
        for name, (_, expected) in cases.items():
            self.assertRegex(result.stdout, rf"docs/sessions/{name}\.md: .*{expected}")

    def test_open_sessions_are_reported_without_failing_the_gate(self) -> None:
        """An open legacy session is advisory."""
        self.write("docs/sessions/abc123.md", "---\nstatus: open\n---\n# Session\n")
        self.write("docs/sessions/def456.md", "---\nstatus: closed\n---\n# Session\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("1 open session file(s)", result.stdout)
        self.assertIn("docs/sessions/abc123.md: session still open", result.stdout)
        self.assertNotIn("def456", result.stdout)

    def make_meta(self, **indexes: str) -> None:
        """A meta-repository whose `## Services` table names one sub-repository per keyword."""
        self.profile(mode="meta")
        rows = "".join(f"| {name} | `{name}/` | a sub-repo |\n" for name in indexes)
        self.write("AGENTS.md", harness_rules() + "# Index\n\n" + SCOPE
                   + "\n## Services\n\n| Service | Path | Role |\n|---|---|---|\n" + rows)
        for name, body in indexes.items():
            self.write(f"{name}/AGENTS.md", body)

    def test_sub_repo_indexes_without_an_orientation_head_are_reported(self) -> None:
        """On the index each one's own profile declares; a leaf repository has none."""
        marked = "# Sub\n\n**Stack**: Python\n\n<!-- orientation ends -->\n\n## Docs\n"
        self.make_meta(plain="# Sub\n\n## Docs\n", marked=marked, own=marked)
        self.write("own/docs/.doc-profile", "harness_version = 9\nmode = leaf\nindex_file = INDEX.md\n")
        self.write("own/INDEX.md", "# Sub\n\n## Docs\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("2 sub-repo index(es) without an orientation head", result.stdout)
        self.assertIn("plain/AGENTS.md: no orientation head", result.stdout)
        self.assertIn("own/INDEX.md: no orientation head", result.stdout)
        self.profile()
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("orientation head", result.stdout)

    def test_advisories_accompany_a_failing_gate_without_masking_it(self) -> None:
        self.make_meta(sub="# Sub\n\n## Docs\n")
        self.write("docs/projects/acme/status.md", "filler\n" * 500)
        self.write("docs/note.md", "[missing](nope.md)\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("MECHANICAL GATE FAILED", result.stdout)
        self.assertIn("[DEAD LINKS]", result.stdout)
        self.assertIn("docs/projects/acme/status.md: 500 lines", result.stdout)
        self.assertIn("sub/AGENTS.md: no orientation head", result.stdout)

    def test_inventory_drift_reports_unlisted_and_stale_repos(self) -> None:
        self.make_meta(phantom="# Phantom\n")
        shutil.rmtree(self.root / "phantom")
        (self.root / "shadow").mkdir()
        self.git_in(self.root / "shadow", "init", "-b", "main")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[INVENTORY DRIFT]", result.stdout)
        self.assertIn("phantom/` but that directory does not exist", result.stdout)
        self.assertIn("repo `shadow/` is checked out under the repo root but is MISSING", result.stdout)

    def test_duplicate_index_reports_a_repeated_inventory_table(self) -> None:
        self.make_meta(alpha="# Alpha\n", beta="# Beta\n", gamma="# Gamma\n")
        self.write(
            "README.md",
            "# Readme\n\n| Service | Path |\n|---|---|\n"
            "| alpha | `alpha/` |\n| beta | `beta/` |\n| gamma | `gamma/` |\n",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[DUPLICATE INDEX]", result.stdout)
        self.assertIn("README.md: a markdown table lists 3 repos", result.stdout)

    def test_startup_text_json_share_every_fact_and_diagnostic(self):
        self.write("docs/known-issues/open.md", "---\nstatus: open\n---\n")
        self.write("docs/known-issues/missing.md", "No status\n")
        self.write("docs/execution-plans/invalid.md", "---\nstatus: invalid\n---\n[bad](missing.md)\n")
        self.write("docs/large.md", "filler\n" * 401)
        (self.kit_home / "recall").write_text("print('{\"text\": \"x\", \"bytes\": 1}')\n", encoding="utf-8")
        json_result, facts = self.startup()
        text_result = self.check("--startup")
        self.assertEqual(json_result.returncode, 1)
        self.assertEqual(text_result.returncode, 1)
        parsed = {key: json.loads(value) for key, value in
                  (line.split(": ", 1) for line in text_result.stdout.splitlines()[1:])}
        for key in facts.keys() - {"harness_version", "indexed_docs", "mechanical_gate"}:
            self.assertEqual(parsed[key], facts[key], key)
        self.assertIn("DEAD LINKS", facts["violations"])
        self.assertIn("PLAN STATUS", facts["violations"])
        self.assertIn("oversized", facts["advisories"])
        self.assertIn("unstated_issues", facts["advisories"])
        self.assertEqual(facts["open_plans"][0]["status"], "unknown")
        self.assertEqual(len(facts["open_issues"]), 2)
        self.assertEqual(facts["memory"], {"text": "x", "bytes": 1})

    def test_startup_separates_staged_unstaged_and_untracked(self):
        self.git("add", ".")
        self.git("commit", "-m", "context")
        (self.root / "README.md").write_text("# Staged\n")
        self.git("add", "README.md")
        (self.root / "README.md").write_text("# Also unstaged\n")
        (self.root / "untracked.txt").write_text("new\n")
        _, facts = self.startup()
        self.assertEqual(facts["working_tree"], {"dirty": True, "staged": 1, "unstaged": 1, "untracked": 1})
        self.assertEqual(facts["baseline"]["content_drift_commits"], 0)

    def test_startup_drift_covers_merged_content_history_without_docs_only_commits(self):
        self.git("add", ".")
        self.git("commit", "-m", "context")
        branch = self.git("branch", "--show-current").stdout.strip()
        self.git("checkout", "-b", "feature")
        (self.root / "feature.py").write_text("print(1)\n")
        self.git("add", ".")
        self.git("commit", "-m", "feature")
        self.git("checkout", branch)
        (self.root / "docs/note.md").write_text("# Docs only\n")
        self.git("add", ".")
        self.git("commit", "-m", "docs only")
        self.git("merge", "--no-ff", "feature", "-m", "merge feature")
        _, facts = self.startup()
        self.assertTrue(facts["baseline"]["valid"])
        self.assertEqual(facts["baseline"]["content_drift_commits"], 2)

    def test_startup_irrelevant_bodies_do_not_enter_orientation_output(self):
        self.git("add", ".")
        self.git("commit", "-m", "context")
        _, initial = self.startup()
        (self.root / "docs/projects").mkdir()
        for number in range(15):
            (self.root / f"docs/projects/{number}.md").write_text("PRIVATE_SENTINEL\n" * 10)
        self.git("add", ".")
        self.git("commit", "-m", "project documents")
        _, grown = self.startup()
        initial.pop("indexed_docs")
        grown.pop("indexed_docs")
        self.assertEqual(initial, grown)
        self.assertNotIn("PRIVATE_SENTINEL", json.dumps(grown))

    def test_status_only_reader_does_not_read_body(self):
        checker = load_checker()
        from unittest.mock import mock_open, patch
        stream = mock_open(read_data="---\nstatus: active\n---\nDO NOT READ BODY\n")
        with patch.object(Path, "open", stream):
            self.assertEqual(checker.read_frontmatter(Path("plan.md")), ({"status": "active"}, set()))
            self.assertEqual(stream().read.call_count, 0)
            self.assertEqual(stream().readline.call_count, 1)


class ProtocolReleaseInvariantTests(Repository):
    """Kit-self invariant: HARNESS_VERSION matches the release's protocol.

    The fixture is a complete clean leaf harness repo plus the kit marker
    (shared/scripts/doc-check.py with a HARNESS_VERSION line), so CLI exit
    codes reflect only this check.
    """

    def setUp(self) -> None:
        super().setUp()
        self.set_constant(9)
        self.git("add", ".")
        self.git("commit", "-m", "kit marker and living context")

    def set_constant(self, value: int) -> None:
        self.write("shared/scripts/doc-check.py", f'"""Fixture stub."""\n\nHARNESS_VERSION = {value}\n')

    def gate(self) -> tuple[subprocess.CompletedProcess[str], dict]:
        result = self.check("--json")
        return result, json.loads(result.stdout)

    def violations(self, payload: dict) -> list[str]:
        return payload["violations"].get("PROTOCOL RELEASE", [])

    def advisories(self, payload: dict) -> list[str]:
        return payload["advisories"].get("protocol_release", [])

    def test_ahead_without_changelog_section_blocks(self) -> None:
        self.git("tag", "v8.2.0")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 1)
        errors = self.violations(payload)
        self.assertEqual(len(errors), 1)
        self.assertIn("ahead of the newest release tag v8.2.0", errors[0])
        self.assertIn("revert the bump", errors[0])
        self.assertIn("git fetch --tags", errors[0])

    def test_ahead_with_version_heading_is_advisory(self) -> None:
        self.git("tag", "v8.2.0")
        (self.root / "CHANGELOG.md").write_text(
            "# Changelog\n\n## Unreleased\n\n## v9.0.0 — 2026-10-06\n\n- notes\n", encoding="utf-8"
        )
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])
        advisories = self.advisories(payload)
        self.assertEqual(len(advisories), 1)
        self.assertIn("release pending", advisories[0])

    def test_version_heading_of_other_major_does_not_exempt(self) -> None:
        self.git("tag", "v8.2.0")
        (self.root / "CHANGELOG.md").write_text(
            "# Changelog\n\n## Unreleased\n\n## v10.0.0 — 2026-10-06\n\n- notes\n", encoding="utf-8"
        )
        result, payload = self.gate()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.violations(payload)), 1)

    def test_product_major_without_protocol_change(self) -> None:
        self.git("tag", "v9.30.1")
        self.write("CHANGELOG.md", "## Unreleased\n\n## v10.0.0 — 2026-12-30\n\n## v9.30.1\n")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("v10 release pending", self.advisories(payload)[0])
        self.git("tag", "v10.0.0")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.advisories(payload), [])
        self.profile(version="10")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("newer than installed version 9", payload["violations"]["PROFILE"][0])
        self.profile()
        self.set_constant(10)
        result, payload = self.gate()
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.violations(payload))
        self.set_constant(9)
        self.write("CHANGELOG.md", "## Unreleased\n\n## v11.0.0 — 2026-12-31\n")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("v11 release pending", self.advisories(payload)[0])
        self.git("tag", "v11.0.0")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.advisories(payload), [])
        self.git("tag", "v12.0.0")
        self.set_constant(12)
        result, payload = self.gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unknown protocol", self.violations(payload)[0])

    def test_behind_newest_tag_blocks(self) -> None:
        self.set_constant(8)
        self.git("tag", "v9.0.0")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 1)
        errors = self.violations(payload)
        self.assertEqual(len(errors), 1)
        self.assertIn("behind the newest release tag v9.0.0", errors[0])
        self.assertIn("revert the downgrade", errors[0])

    def test_non_kit_repository_is_silent(self) -> None:
        (self.root / "shared" / "scripts" / "doc-check.py").unlink()
        self.git("tag", "v3.4.5")
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("PROTOCOL RELEASE", payload["violations"])
        self.assertEqual(self.advisories(payload), [])

    def test_no_visible_tag_is_advisory(self) -> None:
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])
        advisories = self.advisories(payload)
        self.assertEqual(len(advisories), 1)
        self.assertIn("no release tag is visible", advisories[0])

    def test_highest_semver_wins_over_newest_created(self) -> None:
        self.git("tag", "v9.0.0")
        self.git("tag", "v8.9.0")  # created last, but lower
        result, payload = self.gate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])
        self.assertEqual(self.advisories(payload), [])

    def test_outside_main_only_the_installed_checkout_is_enforced(self) -> None:
        """Its symlinks expose the working tree to the whole machine at once, whatever the branch."""
        self.git("tag", "v8.2.0")
        for checkout in (("-b", "protocol-v10"), ("--detach",)):
            with self.subTest(checkout=checkout):
                self.git("checkout", *checkout)
                result, payload = self.gate()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.violations(payload), [])
                installed = self.kit_home / "doc-check.py"
                installed.symlink_to(self.root / "shared" / "scripts" / "doc-check.py")
                result, payload = self.gate()
                installed.unlink()
                self.assertEqual(result.returncode, 1)
                self.assertEqual(len(self.violations(payload)), 1)
                self.assertIn("ahead of the newest release tag v8.2.0", self.violations(payload)[0])


class DocCheckMemoryStartupTests(Repository):
    """What `--startup` does with the answer of the installed `recall`, from a stand-in that
    honours its contract: JSON on stdout, `null` when the repository has no store."""

    def write_recall(self, body: str) -> None:
        (self.kit_home / "recall").write_text(body, encoding="utf-8")

    def test_each_answer_becomes_a_member_an_advisory_or_nothing(self) -> None:
        """A health warning goes to the advisories, which a session already sees, and never
        stays in the member. With nothing else to say there is no member at all."""
        member = {"text": '<pa2s-memory kind="startup">CANARY</pa2s-memory>', "bytes": 42, "open_total": 3}
        health = ["memory: 2 hook failure(s) were logged; run `recall status` to see them."]
        cases = (
            ("not installed", None, None, None),
            ("no store", None, None, None),
            ("store", member, member, None),
            ("store and health", {**member, "health": health}, member, health),
            ("store and empty health", {**member, "health": []}, member, None),
            ("health alone", {"health": health}, None, health),
        )
        for name, answer, expected, advisory in cases:
            with self.subTest(name):
                if name != "not installed":
                    self.write_recall(f"import json\nprint(json.dumps({answer!r}))\n")
                result, facts = self.startup()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(facts.get("memory", "absent"), expected or "absent")
                self.assertEqual(facts["advisories"].get("memory"), advisory)

    def test_failing_recall_is_an_advisory_beside_a_real_failure(self) -> None:
        self.write("docs/execution-plans/broken.md", "---\nstatus: nonsense\n---\n# Attempt\n")
        self.write_recall("import sys\nsys.stderr.write('CANARY-BOOM\\n')\nsys.exit(1)\n")
        result, facts = self.startup()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(list(facts["violations"]), ["PLAN STATUS"])
        self.assertNotIn("memory", facts)
        self.assertIn("CANARY-BOOM", facts["advisories"]["memory"][0])
        self.assertNotIn(UPDATE_COMMAND, facts["advisories"]["memory"][0])

    def test_outdated_recall_keeps_startup_nonblocking_and_names_the_update_command(self) -> None:
        self.write_recall("import sys\nsys.stderr.write('unknown slice command\\n')\nsys.exit(2)\n")
        result, facts = self.startup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        advisory = facts["advisories"]["memory"][0]
        self.assertIn("unknown slice command", advisory)
        self.assertIn(UPDATE_COMMAND, advisory)
        self.assertIn("memory feature selected", advisory)

    def test_malformed_output_is_an_advisory(self) -> None:
        self.write_recall("print('not json')\n")
        result, facts = self.startup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        self.assertIn("did not return JSON", facts["advisories"]["memory"][0])

    def test_slow_recall_is_an_advisory_never_a_gate_failure(self) -> None:
        self.write_recall("import time\ntime.sleep(60)\n")
        self.env["PA2S_MEMORY_SLICE_TIMEOUT"] = "0.2"
        result, facts = self.startup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        self.assertIn("did not finish within 0.2s", facts["advisories"]["memory"][0])

    def test_canonical_home_and_timeout_win_over_legacy_values(self) -> None:
        canonical = self.kit_home.with_name("canonical-kit")
        canonical.mkdir()
        (canonical / "AGENTS.block.md").write_bytes(HARNESS_TEMPLATE.read_bytes())
        (self.kit_home / "AGENTS.block.md").write_text("wrong legacy template\n")
        (canonical / "recall").write_text("import time\ntime.sleep(60)\n")
        self.write_recall("raise RuntimeError('wrong legacy helper')\n")
        self.env.update(PA2S_HOME=str(canonical), PA2S_MEMORY_SLICE_TIMEOUT="0.2")
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:
                    self.env.update(MRCALL_KIT_HOME=str(self.kit_home), MRCALL_KIT_MEMORY_SLICE_TIMEOUT="1")
                else:
                    self.env.pop("MRCALL_KIT_HOME", None)
                    self.env.pop("MRCALL_KIT_MEMORY_SLICE_TIMEOUT", None)
                result, facts = self.startup()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("did not finish within 0.2s", facts["advisories"]["memory"][0])

    def test_plain_invocation_without_startup_never_calls_recall(self) -> None:
        called = self.kit_home / "called"
        self.write_recall(f"open({str(called)!r}, 'w').close()\nprint('null')\n")
        self.assertEqual(self.check().returncode, 0)
        self.assertFalse(called.exists())
        self.startup()
        self.assertTrue(called.exists())


class RealRecallStartupTests(Repository):
    """The same path through the real `recall`, with every home of its own and a time limit
    that no slow machine reaches."""

    def setUp(self) -> None:
        super().setUp()
        self.recall = self.kit_home / "recall"
        self.recall.symlink_to(CHECKER.with_name("session_recall.py"))
        self.store = self.kit_home / "store"
        self.home = self.kit_home / "home"
        self.home.mkdir()
        self.env.update(
            HOME=str(self.home), CODEX_HOME=str(self.home / ".codex"),
            CLAUDE_CONFIG_DIR=str(self.home / ".claude"),
            PA2S_MEMORY_HOME=str(self.store), PA2S_MEMORY_SLICE_TIMEOUT="120",
        )

    def run_recall(self, *args: str, stdin: str | None = None) -> None:
        result = subprocess.run([sys.executable, str(self.recall), *args], cwd=self.root,
                                input=stdin, text=True, capture_output=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def advisories(self) -> list[str]:
        result, facts = self.startup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return facts["advisories"].get("memory", [])

    def activation(self) -> dict:
        return json.loads((self.kit_home / "memory-activated-clients.json").read_text(encoding="utf-8"))

    def claude_session(self, name: str, text: str) -> Path:
        path = self.home / ".claude" / "projects" / "-fixture" / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def claude_user(self, name: str) -> dict:
        return {"type": "user", "uuid": "u1", "sessionId": name, "timestamp": "2026-01-01T00:00:00Z",
                "cwd": str(self.root), "entrypoint": "cli", "origin": {"kind": "human"}, "promptSource": "typed",
                "message": {"role": "user", "content": "FIXTURE hello"}}

    @staticmethod
    def claude_reply(name: str, number: int) -> dict:
        return {"type": "assistant", "uuid": f"a{number}", "sessionId": name, "timestamp": "2026-01-01T00:01:00Z",
                "message": {"role": "assistant", "model": "claude-fixture", "stop_reason": "end_turn",
                            "content": [{"type": "text", "text": f"reply {number}"}]}}

    def test_only_a_recent_hook_failure_is_reported(self) -> None:
        """And with no store in this repository, the warning brings no member along."""
        self.store.mkdir()
        now = datetime.datetime.now(datetime.timezone.utc)
        old = (now - datetime.timedelta(hours=48)).isoformat(timespec="seconds")
        log = self.store / "hook.log"
        log.write_text(f"{old} claude Stop CANARY-OLD-FAILURE\n", encoding="utf-8")
        self.assertEqual(self.advisories(), [])
        with log.open("a", encoding="utf-8") as handle:
            handle.write(f"{now.isoformat(timespec='seconds')} claude Stop CANARY-FRESH-FAILURE\n")
        _, facts = self.startup()
        self.assertEqual(len(facts["advisories"]["memory"]), 1, facts["advisories"]["memory"])
        self.assertIn("recall status", facts["advisories"]["memory"][0])
        self.assertNotIn("memory", facts)

    def test_a_lost_registration_is_reported_for_each_client(self) -> None:
        for client in ("claude", "codex"):
            self.run_recall("on", client)
        self.assertEqual(self.advisories(), [])
        settings = self.home / ".claude" / "settings.json"
        value = json.loads(settings.read_text(encoding="utf-8"))
        del value["hooks"]
        settings.write_text(json.dumps(value), encoding="utf-8")
        (self.home / ".codex" / "hooks.json").unlink()
        reported = "\n".join(self.advisories())
        self.assertIn("claude hook registration is missing", reported)
        self.assertIn("codex hook registration is missing", reported)
        self.assertIn("recall status", reported)

    def test_a_client_turned_off_on_purpose_stays_silent(self) -> None:
        """On the next startup and on the one after it."""
        adapter = self.kit_home / "memory-opencode" / "memory.ts"
        adapter.parent.mkdir()
        adapter.write_text("// fixture adapter\n", encoding="utf-8")
        for client in ("claude", "codex", "opencode"):
            self.run_recall("on", client)
        self.run_recall("off", "opencode")
        for _ in range(2):
            self.assertEqual(self.advisories(), [])

    @unittest.skipIf(os.geteuid() == 0, "root reads a file whatever its mode")
    def test_an_unreadable_hook_log_is_reported(self) -> None:
        self.store.mkdir()
        log = self.store / "hook.log"
        log.write_text("placeholder\n", encoding="utf-8")
        log.chmod(0o000)
        self.assertIn("recall status", self.advisories()[0])

    def test_a_claude_session_not_fully_read_is_reported(self) -> None:
        """Pretty-printed JSON instead of one object per line, from the first record or only
        after it, when one message is stored and the later turns are lost."""
        for name, first_indent in (("whole", 2), ("later", None)):
            with self.subTest(name):
                records = [json.dumps(self.claude_user(name), indent=first_indent)]
                records += [json.dumps(self.claude_reply(name, number), indent=2) for number in range(5)]
                session = self.claude_session(name, "\n".join(records) + "\n")
                self.run_recall("--project", str(self.root), "import")
                self.assertIn("could not be fully read", self.advisories()[0])
                session.unlink()
                shutil.rmtree(self.store)

    def test_a_hook_seeds_the_activation_record(self) -> None:
        session = self.claude_session("sess-hook", json.dumps(self.claude_user("sess-hook")) + "\n")
        self.run_recall("hook", "Stop", "--client", "claude", stdin=json.dumps(
            {"session_id": "sess-hook", "cwd": str(self.root), "transcript_path": str(session)}))
        self.assertEqual(self.activation(), {"claude": False, "codex": False, "opencode": False, "agy": False})

    def test_an_import_seeds_the_activation_record(self) -> None:
        self.run_recall("--project", str(self.root), "import")
        self.assertEqual(self.activation(), {"claude": False, "codex": False, "opencode": False, "agy": False})

    def test_a_never_activated_client_with_imported_sessions_stays_silent(self) -> None:
        """An import reads every client's files, whether or not its hooks were ever registered."""
        self.run_recall("on", "claude")
        rollout = self.home / ".codex" / "sessions" / "2026" / "01" / "01" / "rollout-2026-01-01T00-00-00-01abc.jsonl"
        rollout.parent.mkdir(parents=True)
        rollout.write_text(json.dumps({
            "timestamp": "2026-01-01T00:00:00Z", "type": "session_meta",
            "payload": {"id": "01abc", "cwd": str(self.root), "cli_version": "0.175.0"},
        }) + "\n", encoding="utf-8")
        self.run_recall("--project", str(self.root), "import")
        self.assertIs(self.activation()["codex"], False)
        self.assertEqual(self.advisories(), [])


if __name__ == "__main__":
    unittest.main()
