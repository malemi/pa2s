"""End-to-end stdlib tests for doc-check.py."""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
import random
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


class DocCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "docs" / "execution-plans").mkdir(parents=True)
        (self.root / "README.md").write_text("# Readme\n", encoding="utf-8")
        (self.root / "AGENTS.md").write_text(harness_rules() + "# Index\n\n" + SCOPE, encoding="utf-8")
        (self.root / "docs" / "README.md").write_text(
            "# Docs\n\n" + SCOPE, encoding="utf-8"
        )
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\n"
            "inventory_ignore =\n",
            encoding="utf-8",
        )
        self.git("init")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Tests")
        self.git("add", ".")
        self.git("commit", "-m", "initial")
        baseline = self.git("rev-parse", "HEAD").stdout.strip()
        (self.root / "docs" / "active-context.md").write_text(
            f"---\ndoc_baseline_commit: {baseline}\n---\n# Context\n\n{SCOPE}", encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=self.root, text=True, capture_output=True, check=True
        )

    def git_in(self, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=cwd, text=True, capture_output=True, check=True
        )

    def check(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root)],
            text=True, capture_output=True,
        )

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

    def test_doc_create_calls_explicit_migration_helper(self) -> None:
        create = flowed(COMMANDS / "doc-create.md")
        self.assertIn("doc-migrate.py", create)
        self.assertIn("dry-run", create)
        self.assertIn("compatibility", create)

    def test_doc_critic_semantically_checks_scope_declarations(self) -> None:
        critic = flowed(Path(__file__).parents[2] / "skills" / "doc-critic" / "SKILL.md")
        self.assertIn("Scope declarations — validate meaning, not only syntax", critic)
        self.assertIn("misleading or over-broad declaration", critic)
        self.assertIn("do not invent a replacement", critic)

    def test_required_routing_docs_each_need_one_valid_scope(self) -> None:
        for rel in (
            "AGENTS.md",
            "docs/README.md",
            "docs/active-context.md",
        ):
            path = self.root / rel
            original = path.read_text(encoding="utf-8")
            start = original.index("<!-- doc-scope:start -->")
            end = original.index("<!-- doc-scope:end -->", start) + len(
                "<!-- doc-scope:end -->"
            )
            path.write_text(original[:start] + original[end:], encoding="utf-8")
            result = self.check()
            self.assertEqual(result.returncode, 1, rel)
            self.assertIn("[DOC SCOPE]", result.stdout)
            self.assertIn(f"{rel}: missing required doc-scope block", result.stdout)
            path.write_text(original, encoding="utf-8")

    def test_optional_scope_is_validated_when_present(self) -> None:
        doc = self.root / "docs" / "optional.md"
        doc.write_text("# Optional\n", encoding="utf-8")
        self.assertEqual(self.check().returncode, 0)
        doc.write_text(
            "# Optional\n\n<!-- doc-scope:start -->\nScope: \n<!-- doc-scope:end -->\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("`Scope:` text must not be empty", result.stdout)

    def test_scope_rejects_duplicate_partial_reversed_and_wrong_prefix(self) -> None:
        doc = self.root / "docs" / "optional.md"
        cases = (
            (SCOPE + SCOPE, "found 2 start, 2 end"),
            ("<!-- doc-scope:start -->\nScope: partial\n", "found 1 start, 0 end"),
            (
                "<!-- doc-scope:end -->\nScope: reversed\n<!-- doc-scope:start -->\n",
                "delimiters are out of order",
            ),
            (
                "<!-- doc-scope:start -->\nPurpose: one\n<!-- doc-scope:end -->\n",
                "content must begin with `Scope:`",
            ),
        )
        for body, expected in cases:
            with self.subTest(expected=expected):
                doc.write_text(body, encoding="utf-8")
                result = self.check()
                self.assertEqual(result.returncode, 1)
                self.assertIn(expected, result.stdout)

    def test_scope_text_may_continue_across_lines(self) -> None:
        (self.root / "docs" / "optional.md").write_text(
            "<!-- doc-scope:start -->\n"
            "Scope: This document owns current state; it does\n"
            "not own durable design.\n"
            "<!-- doc-scope:end -->\n",
            encoding="utf-8",
        )
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_scope_markers_in_code_examples_are_not_declarations(self) -> None:
        (self.root / "docs" / "example.md").write_text(
            "# Example\n\n```markdown\n" + SCOPE + "```\n", encoding="utf-8"
        )
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_external_index_scope_is_obsolete(self) -> None:
        index = self.root / "AGENTS.md"
        index.write_text(
            index.read_text(encoding="utf-8")
            + "\n<!-- doc-index-scope:start -->\nIndex: AGENTS.md\n"
            + "Scope: obsolete\n<!-- doc-index-scope:end -->\n",
            encoding="utf-8",
        )
        self.assertIn("obsolete external index-scope", self.check().stdout)

    def test_configured_index_owns_inline_scope_and_full_line_budget(self) -> None:
        (self.root / "AGENTS.md").write_text(harness_rules() + SCOPE + ("repository owned\n" * (197 - len(harness_rules().splitlines()))), encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("doc-scope", (self.root / "AGENTS.md").read_text(encoding="utf-8"))

    def test_managed_harness_must_match_installed_template(self) -> None:
        (self.root / "CLAUDE.md").write_text(harness_rules() + "project rule\n", encoding="utf-8")
        result = self.check()
        self.assertIn("[HARNESS TEMPLATE]", result.stdout)
        self.assertIn("single-entry compatibility unresolved", result.stdout)

    def test_managed_harness_comparison_does_not_normalize_crlf(self) -> None:
        (self.root / "AGENTS.md").write_bytes(
            HARNESS_TEMPLATE.read_bytes().replace(b"\n", b"\r\n")
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[HARNESS TEMPLATE]", result.stdout)
        self.assertIn("differs from canonical template", result.stdout)

    def test_obsolete_v5_sidecar_is_rejected(self) -> None:
        sidecar = self.root / ".claude" / "rules" / "doc-harness.md"
        sidecar.parent.mkdir(parents=True)
        sidecar.write_text("# Obsolete\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("single-entry compatibility unresolved", result.stdout)

    def test_dead_links_are_checked_recursively(self) -> None:
        nested = self.root / "docs" / "briefs" / "nested"
        nested.mkdir(parents=True)
        (nested / "brief.md").write_text("[missing](nope.md)\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("docs/briefs/nested/brief.md", result.stdout)
        self.assertIn("[DEAD LINKS]", result.stdout)

    def test_code_is_not_scanned_for_links(self) -> None:
        """Source that looks like a link is not a link.

        `MD_LINK` is `[...](...)`, which a great deal of ordinary code matches:
        `Array.fill[Byte](packetSize)` reads as a link to `packetSize`. Running
        the gate over starchat's docs produced 19 such findings against 1 real
        one, which puts a clean gate out of reach for any repository that
        documents code. Both forms must be blanked — a fenced block and a
        backtick span inside a sentence.
        """
        (self.root / "docs" / "code.md").write_text(
            "# Code\n\n"
            "```scala\n"
            "val buf = Array.fill[Byte](packetSize)(0)\n"
            "```\n\n"
            'Inline, mid-sentence: `get[String]("from")` is a field read.\n'
            "~~~python\n"
            "d = payload[\"k\"](arg)\n"
            "~~~\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("dead link", result.stdout)

    def test_a_real_dead_link_still_fails_beside_code(self) -> None:
        """Blanking code must not blank the document — the check still works."""
        (self.root / "docs" / "mixed.md").write_text(
            "# Mixed\n\n"
            "```scala\n"
            "Array.fill[Byte](packetSize)\n"
            "```\n\n"
            "[gone](nowhere.md)\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("dead link: (nowhere.md)", result.stdout)
        self.assertNotIn("packetSize", result.stdout)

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

    def test_link_to_an_untracked_not_ignored_target_passes(self) -> None:
        """A brand new brief or plan, linked before its first `git add`, is
        untracked but not ignored: ordinary unfinished work, not a violation.
        Every session that writes one and runs the gate before committing
        depends on this passing."""
        (self.root / "docs" / "fresh.md").write_text("brand new\n", encoding="utf-8")
        (self.root / "docs" / "link.md").write_text("[fresh](fresh.md)\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_link_to_an_ignored_target_is_reported(self) -> None:
        """Existence alone passes only on the machine that still holds the
        gitignored file; a fresh clone never gets it, since Git never ships
        it at all."""
        (self.root / ".gitignore").write_text("docs/loose.md\n", encoding="utf-8")
        (self.root / "docs" / "loose.md").write_text("ignored\n", encoding="utf-8")
        (self.root / "docs" / "link.md").write_text("[loose](loose.md)\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "docs/link.md → link target is not tracked by Git: (loose.md)",
            result.stdout,
        )

    def test_link_to_a_tracked_target_passes(self) -> None:
        (self.root / "docs" / "link.md").write_text("[readme](../README.md)\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_link_outside_any_git_repository_is_reported(self) -> None:
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        external = Path(outside.name) / "external.md"
        external.write_text("outside any repository\n", encoding="utf-8")
        (self.root / "docs" / "link.md").write_text(f"[outside]({external})\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            f"docs/link.md → link target is not tracked by Git: ({external})",
            result.stdout,
        )

    def test_relative_link_escaping_the_repo_through_dotdot_is_reported(self) -> None:
        """The same existing file outside every Git repository must be
        reported whether the link reaches it by an absolute path or by a
        relative `..` path. Before the target was resolved first, the `..`
        path walked the wrong lexical parent chain and passed silently."""
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        external = Path(outside.name) / "evidence.txt"
        external.write_text("outside any repository\n", encoding="utf-8")
        relative = os.path.relpath(external, self.root / "docs")
        (self.root / "docs" / "link.md").write_text(f"[rel]({relative})\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            f"docs/link.md → link target is not tracked by Git: ({relative})",
            result.stdout,
        )

    def test_failing_check_ignore_is_reported_not_passed(self) -> None:
        """A `git check-ignore` call that exits with neither 0 nor 1 (for
        example 128, on a pathspec outside the repository) must not be read
        as "nothing is ignored" — that silent reading is the other half of
        the `..` bug: it is what let the escaping link's relative path pass
        once `check-ignore` choked on it."""
        checker = load_checker()
        self.assertIsNone(checker.ignored_and_untracked(self.root, ["../outside-the-repo.txt"]))
        self.assertEqual(checker.ignored_and_untracked(self.root, []), set())

    def test_tracked_symlink_target_passes_even_though_it_resolves_outside_the_repo(self) -> None:
        """A fresh clone gets the tracked symlink entry itself, unchanged,
        whatever it currently resolves to on this machine — so a link whose
        target is a symlink is judged by the symlink entry's own tracked
        status, never by fully following it to wherever it happens to point
        today."""
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        external = Path(outside.name) / "external.md"
        external.write_text("outside any repository\n", encoding="utf-8")
        link_path = self.root / "docs" / "symlink.md"
        link_path.symlink_to(external)
        self.git("add", "docs/symlink.md")
        self.git("commit", "-m", "track the symlink entry")
        (self.root / "docs" / "doc.md").write_text("[sym](symlink.md)\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_ignored_symlink_entry_is_reported_even_though_an_untracked_one_passes(self) -> None:
        """The symlink entry's own tracked status, not its resolved target,
        decides this — so an untracked-but-not-ignored symlink passes like
        any other unstaged new path (same rule the first fix established for
        ordinary files), while the same symlink, gitignored, is reported."""
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        external = Path(outside.name) / "external.md"
        external.write_text("outside any repository\n", encoding="utf-8")
        link_path = self.root / "docs" / "symlink.md"
        link_path.symlink_to(external)
        (self.root / "docs" / "doc.md").write_text("[sym](symlink.md)\n", encoding="utf-8")
        passing = self.check()
        self.assertEqual(passing.returncode, 0, passing.stdout)

        (self.root / ".gitignore").write_text("docs/symlink.md\n", encoding="utf-8")
        reported = self.check()
        self.assertEqual(reported.returncode, 1, reported.stdout)
        self.assertIn(
            "docs/doc.md → link target is not tracked by Git: (symlink.md)",
            reported.stdout,
        )

    def test_link_into_a_nested_repository_is_checked_against_its_own_index(self) -> None:
        """Meta mode holds gitignored sub-repos; a link target inside one is
        checked against that sub-repo's own Git ignore rules, not the outer
        one's — and an untracked file the nested repo does not ignore still
        passes there too."""
        nested = self.root / "docs" / "nested-repo"
        nested.mkdir()
        self.git_in(nested, "init")
        self.git_in(nested, "config", "user.email", "tests@example.invalid")
        self.git_in(nested, "config", "user.name", "Tests")
        (nested / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        (nested / "tracked.txt").write_text("hi\n", encoding="utf-8")
        self.git_in(nested, "add", "tracked.txt", ".gitignore")
        self.git_in(nested, "commit", "-m", "init")
        (nested / "ignored.txt").write_text("ignored\n", encoding="utf-8")
        (nested / "untracked.txt").write_text("not ignored, not yet added\n", encoding="utf-8")
        (self.root / "docs" / "link.md").write_text(
            "[tracked](nested-repo/tracked.txt)\n"
            "[ignored](nested-repo/ignored.txt)\n"
            "[untracked](nested-repo/untracked.txt)\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("nested-repo/tracked.txt", result.stdout)
        self.assertNotIn("nested-repo/untracked.txt", result.stdout)
        self.assertIn(
            "docs/link.md → link target is not tracked by Git: (nested-repo/ignored.txt)",
            result.stdout,
        )

    def test_non_git_root_keeps_existence_only_behavior(self) -> None:
        """Without a `.git` at all there is no repository to ask about
        tracking or ignoring, so the check falls back to its original
        existence-only behavior. Driven directly: the full CLI's setup always
        creates a Git repo, which is exactly the case this guards against."""
        checker = load_checker()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "README.md").write_text("# Readme\n", encoding="utf-8")
            (root / "docs" / "exists.md").write_text("content\n", encoding="utf-8")
            (root / "docs" / "link.md").write_text(
                "[ok](exists.md)\n[gone](nope.md)\n", encoding="utf-8"
            )
            errors = checker.check_dead_links(root, "AGENTS.md", "AGENTS.md")
        self.assertEqual(errors, ["docs/link.md → dead link: (nope.md)"])

    def test_profile_schema_rejects_unknown_invalid_and_empty_values(self) -> None:
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = other\nindex_file = missing.md\n"
            "build =\nunknown = yes\nindex_max_lines = no\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertIn("[PROFILE]", result.stdout)
        self.assertIn("unknown key `unknown`", result.stdout)
        self.assertIn("must be `leaf` or `meta`", result.stdout)
        self.assertIn("`build` must not be empty", result.stdout)
        self.assertIn("non-negative integer", result.stdout)

    def test_release_key_is_optional_and_must_not_be_empty(self) -> None:
        profile = self.root / "docs" / ".doc-profile"
        base = "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\n"
        profile.write_text(base, encoding="utf-8")
        self.assertEqual(self.check().returncode, 0)  # absent: the release phase is not configured
        profile.write_text(base + "release = scripts/release.sh\n", encoding="utf-8")
        self.assertEqual(self.check().returncode, 0)
        profile.write_text(base + "release =\n", encoding="utf-8")
        self.assertIn("`release` must not be empty", self.check().stdout)

    def test_index_file_must_be_markdown(self) -> None:
        (self.root / "INDEX.txt").write_text("index\n", encoding="utf-8")
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = INDEX.txt\n", encoding="utf-8"
        )
        self.assertIn("must be a Markdown (`.md`) file", self.check().stdout)

    def test_schema_version_one_is_supported_and_optional(self) -> None:
        profile = self.root / "docs" / ".doc-profile"
        self.assertEqual(self.check().returncode, 0)  # schema_version is independent and optional
        profile.write_text(
            "harness_version = 9\nschema_version = 1\nmode = leaf\nindex_file = AGENTS.md\n",
            encoding="utf-8",
        )
        self.assertEqual(self.check().returncode, 0)
        profile.write_text(
            "harness_version = 9\nschema_version = 2\nmode = leaf\nindex_file = AGENTS.md\n",
            encoding="utf-8",
        )
        self.assertIn("`schema_version` must be `1`", self.check().stdout)

    def test_harness_file_is_removed_in_v9(self) -> None:
        profile = self.root / "docs/.doc-profile"
        profile.write_text(profile.read_text() + "harness_file = CLAUDE.md\n")
        self.assertIn("removes `harness_file`", self.check().stdout)

    def test_v6_profile_paths_are_fixed_by_ownership_contract(self) -> None:
        (self.root / "PROJECT.md").write_text("# Project\n\n" + SCOPE, encoding="utf-8")
        (self.root / "HARNESS.md").write_text(harness_rules(), encoding="utf-8")
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = PROJECT.md\n"
            "harness_file = HARNESS.md\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertIn("requires `index_file = AGENTS.md`", result.stdout)
        self.assertIn("removes `harness_file`", result.stdout)

    def test_thin_index_limit_is_configurable_and_zero_disables_it(self) -> None:
        (self.root / "AGENTS.md").write_text(harness_rules() + SCOPE, encoding="utf-8")
        profile = self.root / "docs" / ".doc-profile"
        profile.write_text("harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\nindex_max_lines = 2\n", encoding="utf-8")
        self.assertIn("[THIN INDEX]", self.check().stdout)
        profile.write_text("harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\nindex_max_lines = 0\n", encoding="utf-8")
        self.assertEqual(self.check().returncode, 0)

    def test_missing_harness_version_is_unsupported_legacy(self) -> None:
        (self.root / "docs" / ".doc-profile").write_text(
            "mode = leaf\nindex_file = AGENTS.md\n", encoding="utf-8"
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing `harness_version`", result.stdout)
        self.assertIn("doc-create cannot migrate", result.stdout)
        self.assertNotIn("migrate docs/ with", result.stdout)

    def test_non_positive_harness_version_is_rejected(self) -> None:
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 0\nmode = leaf\nindex_file = AGENTS.md\n", encoding="utf-8"
        )
        result = self.check()
        self.assertIn("positive integer", result.stdout)

    def test_newer_harness_version_requires_command_upgrade(self) -> None:
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 10\nmode = leaf\nindex_file = AGENTS.md\n", encoding="utf-8"
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("newer than installed version 9", result.stdout)
        self.assertIn("upgrade the installed", result.stdout)

    def test_older_harness_version_requires_docs_upgrade(self) -> None:
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 7\nmode = leaf\nindex_file = AGENTS.md\n", encoding="utf-8"
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("docs harness version 7 is older than installed version 9", result.stdout)
        self.assertIn("migrate docs/", result.stdout)

    def test_execution_plan_requires_enumerated_status(self) -> None:
        plan = self.root / "docs" / "execution-plans" / "work.md"
        plan.write_text("---\nstatus: doing\n---\n# Work\n", encoding="utf-8")
        result = self.check()
        self.assertIn("[PLAN STATUS]", result.stdout)
        self.assertIn("invalid status `doing`", result.stdout)
        plan.write_text("---\nstatus: active\n---\n# Work\n", encoding="utf-8")
        self.assertEqual(self.check().returncode, 0)

    def test_execution_plan_rejects_duplicate_status(self) -> None:
        plan = self.root / "docs" / "execution-plans" / "work.md"
        plan.write_text(
            "---\nstatus: active\nstatus: completed\n---\n# Work\n", encoding="utf-8"
        )
        result = self.check()
        self.assertIn("exactly one `status`", result.stdout)

    def test_missing_baseline_commit_is_a_violation(self) -> None:
        (self.root / "docs" / "active-context.md").write_text(
            "---\ndoc_baseline_commit: deadbeef\n---\n", encoding="utf-8"
        )
        result = self.check()
        self.assertIn("[BASELINE]", result.stdout)
        self.assertIn("does not exist", result.stdout)

    def test_existing_non_ancestor_baseline_is_a_violation(self) -> None:
        main = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("checkout", "--orphan", "detached-history")
        for path in self.root.iterdir():
            if path.name != ".git" and path.is_file():
                path.unlink()
        self.git("add", "-A")
        (self.root / "orphan.txt").write_text("orphan\n", encoding="utf-8")
        self.git("add", "orphan.txt")
        self.git("commit", "-m", "orphan")
        orphan = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("checkout", main)
        (self.root / "docs" / "active-context.md").write_text(
            f"---\ndoc_baseline_commit: {orphan}\n---\n", encoding="utf-8"
        )
        result = self.check()
        self.assertIn("not an ancestor of HEAD", result.stdout)

    def _context(self, body: str) -> None:
        baseline = self.git("rev-parse", "HEAD").stdout.strip()
        (self.root / "docs" / "active-context.md").write_text(
            f"---\ndoc_baseline_commit: {baseline}\n---\n\n# Active Context\n\n{SCOPE}{body}",
            encoding="utf-8",
        )

    def test_living_context_accepts_only_the_canonical_sections(self) -> None:
        self._context(
            "\n## State now\nfine\n\n## Unresolved\n- none\n\n## Next\n- ship\n"
        )
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        self._context(
            "\n## State now\nfine\n\n## 2026-05-28 — what we did\nnarrative\n\n## Next\n- ship\n"
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[LIVING CONTEXT]", result.stdout)
        self.assertIn("2026-05-28 — what we did", result.stdout)
        self.assertIn("active-context-archive.md", result.stdout)

    def test_living_context_section_match_is_case_insensitive_and_allows_subsections(self) -> None:
        self._context(
            "\n## state now\nfine\n### a subsection is fine\ndetail\n\n## NEXT\n- ship\n"
        )
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_living_context_ignores_headings_inside_code_fences(self) -> None:
        """A `## ...` line inside a fenced block is content, not a section."""
        self._context(
            "\n## State now\n\n```markdown\n## 2026-05-28 — this is an example, not a section\n```\n\n"
            "~~~\n## nor is this\n~~~\n\n## Next\n- ship\n"
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_living_context_check_is_skipped_when_the_file_is_absent(self) -> None:
        (self.root / "docs" / "active-context.md").unlink()
        result = self.check()
        self.assertNotIn("[LIVING CONTEXT]", result.stdout)

    def test_living_context_does_not_police_the_archive(self) -> None:
        """The archive is all dated sections by design; only active-context.md is shaped."""
        self._context("\n## State now\nfine\n\n## Next\n- ship\n")
        (self.root / "docs" / "active-context-archive.md").write_text(
            "# Active Context Archive\n\n## 2026-05-28 — old\nnarrative\n\n## 2026-05-01 — older\nmore\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_archive_file_is_indexed_like_any_other_doc(self) -> None:
        """docs/active-context-archive.md gets no special treatment: it is
        link-checked like any other file under docs/, and is not subject to
        the thin-index line limit (that only applies to index_file)."""
        archive = self.root / "docs" / "active-context-archive.md"
        archive.write_text(
            "# Active Context Archive\n\n" + ("## old — filler\ncontent\n" * 200)
            + "\n[missing](nope.md)\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("docs/active-context-archive.md", result.stdout)
        self.assertIn("[DEAD LINKS]", result.stdout)
        self.assertNotIn("[THIN INDEX]", result.stdout)
    def test_oversized_docs_are_reported_without_failing_the_gate(self) -> None:
        """Advisory by construction: it names the file and changes nothing else.

        A doc under docs/projects/** is the case that matters — a session must
        never open those, so a path and a line count is the only way it can learn
        one has exploded.
        """
        project = self.root / "docs" / "projects" / "acme"
        project.mkdir(parents=True)
        (project / "status.md").write_text("filler\n" * 500, encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("MECHANICAL GATE CLEAN", result.stdout)
        self.assertIn("docs/projects/acme/status.md: 500 lines", result.stdout)
        self.assertIn("NOT a gate failure", result.stdout)

    def test_doc_size_limit_is_configurable_and_zero_disables_it(self) -> None:
        project = self.root / "docs" / "projects" / "acme"
        project.mkdir(parents=True)
        (project / "status.md").write_text("filler\n" * 150, encoding="utf-8")
        (project / "small.md").write_text("filler\n" * 50, encoding="utf-8")
        profile = self.root / "docs" / ".doc-profile"
        profile.write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = 100\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertIn(
            "status.md: 150 lines, 1,050 bytes, ~262 tokens (advisory limit: 100 lines)",
            result.stdout,
        )
        self.assertNotIn("small.md", result.stdout)
        profile.write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = 0\n",
            encoding="utf-8",
        )
        self.assertNotIn("advisory", self.check().stdout)

    def test_oversized_archive_is_exempt_from_the_size_report(self) -> None:
        """Cold storage grows forever by design; flagging it every run is noise."""
        (self.root / "docs" / "active-context-archive.md").write_text(
            "filler\n" * 5000, encoding="utf-8"
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("advisory", result.stdout)

    def test_size_advisory_accompanies_a_failing_gate_without_masking_it(self) -> None:
        project = self.root / "docs" / "projects" / "acme"
        project.mkdir(parents=True)
        (project / "status.md").write_text("filler\n" * 500, encoding="utf-8")
        (self.root / "docs" / "README.md").write_text("[missing](nope.md)\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("MECHANICAL GATE FAILED", result.stdout)
        self.assertIn("[DEAD LINKS]", result.stdout)
        self.assertIn("docs/projects/acme/status.md: 500 lines", result.stdout)

    def test_invalid_doc_max_lines_is_a_profile_error(self) -> None:
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = abc\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("`doc_max_lines` must be a non-negative integer", result.stdout)

    def test_size_report_boundary_is_strictly_greater_than_the_limit(self) -> None:
        """Exactly at the limit is fine; one line over is not.

        Without this the `>` could silently become `>=` and every fixture built
        on 500-vs-400 would still pass while the whole repo gained a warning.
        """
        doc = self.root / "docs" / "edge.md"
        profile = self.root / "docs" / ".doc-profile"
        profile.write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = 100\n",
            encoding="utf-8",
        )
        doc.write_text("filler\n" * 100, encoding="utf-8")
        self.assertNotIn("edge.md", self.check().stdout)
        doc.write_text("filler\n" * 101, encoding="utf-8")
        self.assertIn("edge.md: 101 lines", self.check().stdout)

    def test_size_report_counts_lines_the_way_wc_does(self) -> None:
        """The number must be reproducible without opening the file.

        `splitlines()` also breaks on form feeds and unicode separators, so it
        would report more lines than `wc -l` for a doc containing them.
        """
        (self.root / "docs" / "feed.md").write_text(
            "filler\n" * 101 + "a\x0cb\x0cc d\n", encoding="utf-8"
        )
        profile = self.root / "docs" / ".doc-profile"
        profile.write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = 100\n",
            encoding="utf-8",
        )
        self.assertIn("feed.md: 102 lines", self.check().stdout)

    def test_size_report_carries_bytes_and_a_token_estimate(self) -> None:
        """Lines describe the file; bytes and tokens describe what opening it costs.

        The limits count lines and the context window is billed in bytes, and the
        two do not track each other — so the advisory has to carry the quantity
        that is actually paid, or every argument built on it is unmeasurable.
        `filler\\n` is 7 bytes, so 150 lines is 1,050 bytes and 262 tokens at the
        stated bytes/4 convention.
        """
        docs = self.root / "docs"
        (docs / "long.md").write_text("filler\n" * 150, encoding="utf-8")
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = 100\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "docs/long.md: 150 lines, 1,050 bytes, ~262 tokens (advisory limit: 100 lines)",
            result.stdout,
        )

    def test_token_estimate_is_bytes_over_four(self) -> None:
        """The divisor is a stated convention, not a tokenizer, and is pinned here.

        Changing it silently would move every number the harness reports while
        every other test still passed.
        """
        checker = load_checker()
        self.assertEqual(checker.BYTES_PER_TOKEN, 4)
        doc = self.root / "docs" / "exact.md"
        doc.write_bytes(b"x" * 4001)
        self.assertEqual(checker.size_note(doc, ""), "4,001 bytes, ~1,000 tokens")

    def test_size_report_counts_bytes_the_way_wc_does(self) -> None:
        """Bytes are `stat`, not `len(text.encode())`.

        `read_text` translates CRLF to LF, so re-encoding the text it returns
        under-reports a CRLF file by one byte per line — 1,050 instead of the
        1,200 `wc -c` prints. The operator has to be able to reproduce the number
        without opening the file, which is the same standard the line count meets.
        """
        (self.root / "docs" / "crlf.md").write_bytes(b"filler\r\n" * 150)
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = 100\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertIn(
            "docs/crlf.md: 150 lines, 1,200 bytes, ~300 tokens (advisory limit: 100 lines)",
            result.stdout,
        )
        self.assertNotIn("1,050 bytes", result.stdout)

    def test_thin_index_failure_carries_bytes_and_a_token_estimate(self) -> None:
        """The thin-index failure is where the line/byte divergence bites hardest.

        A dense table index passes a 200-line limit while being the single most
        expensive item a session loads, so the failure message reports the same
        three numbers as the advisory.
        """
        (self.root / "AGENTS.md").write_text(harness_rules() + SCOPE, encoding="utf-8")
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\nindex_max_lines = 2\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[THIN INDEX]", result.stdout)
        self.assertIn(
            f"AGENTS.md has {len(harness_rules().splitlines()) + 3} lines, ",
            result.stdout,
        )

    def test_contract_records_the_token_figure_as_a_convention(self) -> None:
        """The estimate must never be presentable as a tokenizer result.

        The contract must label bytes/4 as an estimate and distinguish usage
        totals from actual context occupancy.
        """
        contract = flowed(HARNESS_DOC)
        self.assertIn("Bytes divided by four are only a token estimate.", contract)
        self.assertIn("Cumulative billed tokens and visible text totals are not actual context occupancy.", contract)

    def test_oversized_docs_have_a_recorded_consumer(self) -> None:
        """The advisory's actuator is prose, so a future edit must not drop it.

        A sensor with no actuator is how a document grows from 26 KB to 71 KB
        while being reported at every session: `doc-end` owns the verdict,
        `doc-start` deliberately owns nothing, and the contract records both.
        """
        contract = flowed(HARNESS_DOC)
        self.assertIn("`Oversized docs — reviewed` ledger in `docs/harness-backlog.md`", contract)
        self.assertIn("`doc-start` reports size advisories without editing files. During `doc-end`", contract)
        end = flowed(COMMANDS / "doc-end.md")
        self.assertIn("## Oversized docs — reviewed", end)
        self.assertIn("`docs/harness-backlog.md`", end)

    def test_split_is_deletion_and_never_relocation(self) -> None:
        """The rule exists because the opposite was done, and it cost real work.

        An oversized index was "split" by moving 107 lines of prose into that
        repository's architecture document — which is generated from a template
        and states so in its own header, so the moved text was scheduled for
        destruction on arrival. Nothing was decided, one file shrank, and the
        repository got bigger. A future edit must not quietly drop this.
        """
        end = flowed(COMMANDS / "doc-end.md")
        self.assertIn("`split` means deletion, never relocation.", end)
        self.assertIn("Never move text into a generated file.", end)
        self.assertIn("A durable document is never an append target.", end)
        self.assertIn("belongs in the template that produces the file", end)
        # The contract records that the rule exists; the command file states it.
        contract = flowed(HARNESS_DOC)
        self.assertIn("deletion-first split rules in the closure workflow", contract)
        self.assertIn("do not relocate redundant prose into existing or generated documents", contract)
        self.assertIn("keep whole", end)
        self.assertIn("split logs, never split indexes", end)
        start = flowed(COMMANDS / "doc-start.md")
        self.assertNotIn("Oversized docs — reviewed", start)

    def test_size_report_orders_largest_first_then_alphabetically(self) -> None:
        docs = self.root / "docs"
        (docs / "big.md").write_text("filler\n" * 300, encoding="utf-8")
        (docs / "beta.md").write_text("filler\n" * 200, encoding="utf-8")
        (docs / "alpha.md").write_text("filler\n" * 200, encoding="utf-8")
        profile = self.root / "docs" / ".doc-profile"
        profile.write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = 100\n",
            encoding="utf-8",
        )
        listed = [
            line.split(":")[0].strip().removeprefix("- ")
            for line in self.check().stdout.splitlines()
            if line.strip().startswith("- docs/")
        ]
        self.assertEqual(
            listed, ["docs/big.md", "docs/alpha.md", "docs/beta.md"]
        )

    def test_negative_doc_max_lines_reports_nothing_beyond_the_profile_error(self) -> None:
        """A negative limit must not make `count > maximum` true for every doc.

        The profile error is the real answer; dumping the whole repo underneath
        it would flood exactly the context this report exists to protect.
        """
        (self.root / "docs" / "any.md").write_text("filler\n" * 5, encoding="utf-8")
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ndoc_max_lines = -1\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("`doc_max_lines` must be a non-negative integer", result.stdout)
        self.assertNotIn("advisory", result.stdout)

    def test_size_report_degrades_instead_of_raising(self) -> None:
        """The advisory must never raise: it reports on a run whose exit code is
        otherwise already decided, so an exception there would turn "this doc is
        long" into a blocked commit and a `/doc-end` that cannot advance.

        Driven directly rather than through the CLI on purpose. An undecodable
        `.md` already crashes `check_dead_links`, which runs first — a
        pre-existing defect this check neither causes nor is allowed to hide.
        """
        checker = load_checker()
        (self.root / "docs" / "binary.md").write_bytes(b"\xff\xfe\x00bad\n" * 500)
        (self.root / "docs" / "fine.md").write_text("filler\n" * 50, encoding="utf-8")
        warnings = checker.check_doc_sizes(
            self.root, "AGENTS.md", "missing-harness.md", 10
        )
        # the unreadable doc is skipped, and the scan carries on past it
        self.assertEqual(
            [w for w in warnings if not w.startswith("AGENTS.md:")],
            ["docs/fine.md: 50 lines, 350 bytes, ~87 tokens (advisory limit: 10 lines)"],
        )

    def test_size_report_survives_a_doc_outside_the_repo_root(self) -> None:
        """`index_file` can resolve inside the repo while not being lexically under
        it — an absolute path reaching the root through a symlink alias. Profile
        validation accepts that (it compares resolved paths), so `relative_to`
        would raise here and take the whole gate down over a long document.

        Pinned because the guard is invisible: nothing in normal use reaches it,
        so a refactor can delete it and every other test still passes.
        """
        checker = load_checker()
        alias = Path(self.temp.name).parent / f"alias-{Path(self.temp.name).name}"
        alias.symlink_to(self.root, target_is_directory=True)
        self.addCleanup(alias.unlink)
        (self.root / "long.md").write_text("filler\n" * 50, encoding="utf-8")
        warnings = checker.check_doc_sizes(
            self.root, str(alias / "long.md"), "missing-harness.md", 10
        )
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("long.md: 50 lines", warnings[0])

    def test_undated_trace_files_are_reported_without_failing_the_gate(self) -> None:
        """Work traces are dated by convention; the gate reports, never enforces.

        Blocking on a filename would break every repo predating the convention
        and require a harness version bump — advisory is the deliberate choice.
        """
        briefs = self.root / "docs" / "briefs"
        briefs.mkdir(parents=True)
        (briefs / "notes.md").write_text("# Notes\n", encoding="utf-8")
        plans = self.root / "docs" / "execution-plans"
        (plans / "work.md").write_text("---\nstatus: active\n---\n# W\n", encoding="utf-8")
        (plans / "2026-08-14-ok.md").write_text("---\nstatus: active\n---\n# OK\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("MECHANICAL GATE CLEAN", result.stdout)
        self.assertIn("2 undated work-trace file(s), NOT a gate failure", result.stdout)
        self.assertIn("docs/briefs/notes.md", result.stdout)
        self.assertIn("docs/execution-plans/work.md", result.stdout)
        self.assertNotIn("2026-08-14-ok.md", result.stdout)

    def test_trace_naming_exempts_readme(self) -> None:
        """A README inside a trace directory is routing, not a trace."""
        briefs = self.root / "docs" / "briefs"
        briefs.mkdir(parents=True)
        (briefs / "README.md").write_text("# Briefs\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("advisory", result.stdout)

    def test_commands_carry_the_work_trace_rule(self) -> None:
        """The creation rule is prose, so a future edit must not drop it.

        The gap this closes was exactly "the artifacts are defined but nothing
        says when to create them": doc-create must ship the briefs directory and
        the naming convention, and doc-end must own the retroactive creation.
        """
        create = (COMMANDS / "doc-create.md").read_text(encoding="utf-8")
        self.assertIn("`docs/briefs/`", create)
        self.assertIn("YYYY-MM-DD-<slug>.md", create)
        end = (COMMANDS / "doc-end.md").read_text(encoding="utf-8")
        self.assertIn("Work traces", end)

    def test_session_status_requires_open_or_closed(self) -> None:
        sessions = self.root / "docs" / "sessions"
        sessions.mkdir()
        session = sessions / "abc123.md"
        session.write_text("---\nstatus: doing\n---\n# Session\n", encoding="utf-8")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("[SESSION STATUS]", result.stdout)
        self.assertIn("invalid status `doing`", result.stdout)
        session.write_text("---\nstatus: open\n---\n# Session\n", encoding="utf-8")
        self.assertEqual(self.check().returncode, 0)
        session.write_text("---\nstatus: closed\n---\n# Session\n", encoding="utf-8")
        self.assertEqual(self.check().returncode, 0)

    def test_session_status_rejects_duplicate_and_missing_status(self) -> None:
        sessions = self.root / "docs" / "sessions"
        sessions.mkdir()
        session = sessions / "abc123.md"
        session.write_text(
            "---\nstatus: open\nstatus: closed\n---\n# Session\n", encoding="utf-8"
        )
        self.assertIn("exactly one `status`", self.check().stdout)
        session.write_text("---\nsession_id: abc123\n---\n# Session\n", encoding="utf-8")
        self.assertIn("frontmatter is missing `status`", self.check().stdout)
        session.write_text("no frontmatter here\n", encoding="utf-8")
        self.assertIn("missing YAML frontmatter with `status`", self.check().stdout)

    def test_open_sessions_are_reported_without_failing_the_gate(self) -> None:
        """Advisory by construction: open mid-session is normal, not drift.

        Whether an open file is stale is a judgment this check has no way to
        make (no PID, no lock) — it only counts, `/router sweep` decides.
        """
        sessions = self.root / "docs" / "sessions"
        sessions.mkdir()
        (sessions / "abc123.md").write_text(
            "---\nstatus: open\nsession_id: abc123\n---\n# Session\n", encoding="utf-8"
        )
        (sessions / "def456.md").write_text(
            "---\nstatus: closed\nsession_id: def456\n---\n# Session\n", encoding="utf-8"
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("MECHANICAL GATE CLEAN", result.stdout)
        self.assertIn("1 open session file(s)", result.stdout)
        self.assertIn("docs/sessions/abc123.md: session still open", result.stdout)
        self.assertNotIn("def456", result.stdout)

    def test_doc_start_never_opens_project_folders(self) -> None:
        command = (COMMANDS / "doc-start.md").read_text(encoding="utf-8")
        self.assertIn("docs/projects/**", command)
        self.assertIn("docs/sessions/**", command)
        self.assertIn("--startup", command)

    # --- ORIENTATION HEADS (meta mode, advisory) ---

    def _meta_with_sub_repo(self, index_body: str, *, profile: str | None = None) -> None:
        """A meta-repo whose `## Services` table names one sub-repo.

        `index_body` is that sub-repo's index; `profile` gives it a profile of its
        own, which is the case the fallback to `AGENTS.md` must not swallow.
        """
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = meta\nindex_file = AGENTS.md\ninventory_ignore =\n",
            encoding="utf-8",
        )
        (self.root / "AGENTS.md").write_text(
            harness_rules() + "# Index\n\n" + SCOPE + "\n## Services\n\n"
            "| Service | Path | Role |\n"
            "|---------|------|------|\n"
            "| sub | `sub/` | a sub-repo |\n",
            encoding="utf-8",
        )
        sub = self.root / "sub"
        sub.mkdir()
        if profile is None:
            (sub / "AGENTS.md").write_text(index_body, encoding="utf-8")
        else:
            (sub / "docs").mkdir()
            (sub / "docs" / ".doc-profile").write_text(profile, encoding="utf-8")
            (sub / "CLAUDE.md").write_text("# Decoy\n", encoding="utf-8")
            (sub / "AGENTS.md").write_text(index_body, encoding="utf-8")

    def test_sub_repo_index_without_an_orientation_head_is_reported(self) -> None:
        self._meta_with_sub_repo("# Sub\n\n## Docs\n\nsee docs/\n")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("MECHANICAL GATE CLEAN", result.stdout)
        self.assertIn("1 sub-repo index(es) without an orientation head", result.stdout)
        self.assertIn("sub/AGENTS.md: no orientation head", result.stdout)

    def test_orientation_marker_silences_the_advisory(self) -> None:
        self._meta_with_sub_repo(
            "# Sub\n\n**Stack**: Python\n\n<!-- orientation ends -->\n\n## Docs\n"
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("orientation head", result.stdout)

    def test_orientation_advisory_does_not_run_in_leaf_mode(self) -> None:
        """A leaf repo has no sub-repos, so the check has nothing to say."""
        self._meta_with_sub_repo("# Sub\n\n## Docs\n")
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ninventory_ignore =\n",
            encoding="utf-8",
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("orientation head", result.stdout)

    def test_sub_repo_profile_names_the_index_that_is_checked(self) -> None:
        """A sub-repo with its own profile is judged on the index it declares."""
        self._meta_with_sub_repo(
            "# Sub\n\n## Docs\n",
            profile="harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\n",
        )
        result = self.check()
        self.assertIn("sub/AGENTS.md: no orientation head", result.stdout)
        self.assertNotIn("sub/CLAUDE.md", result.stdout)

    def test_orientation_advisory_never_fails_the_gate(self) -> None:
        """It rides alongside a real failure without changing the exit code's cause."""
        self._meta_with_sub_repo("# Sub\n\n## Docs\n")
        (self.root / "docs" / "execution-plans" / "p.md").write_text(
            "---\nstatus: nonsense\n---\n# Plan\n", encoding="utf-8"
        )
        result = self.check()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("[PLAN STATUS]", result.stdout)
        self.assertIn("sub/AGENTS.md: no orientation head", result.stdout)

    def startup(self, structured=True):
        args = ["python3", str(CHECKER), "--repo", str(self.root), "--startup"]
        if structured:
            args.append("--json")
        result = subprocess.run(args, text=True, capture_output=True)
        return result, json.loads(result.stdout) if structured else result.stdout

    def test_startup_text_json_share_every_fact_and_diagnostic(self):
        (self.root / "docs/known-issues").mkdir()
        (self.root / "docs/known-issues/open.md").write_text("---\nstatus: open\n---\n")
        (self.root / "docs/known-issues/missing.md").write_text("No status\n")
        (self.root / "docs/execution-plans/invalid.md").write_text("---\nstatus: invalid\n---\n[bad](missing.md)\n")
        (self.root / "docs/large.md").write_text("filler\n" * 401)
        json_result, facts = self.startup()
        text_result, output = self.startup(False)
        self.assertEqual(json_result.returncode, 1)
        self.assertEqual(text_result.returncode, 1)
        parsed = {line.split(": ", 1)[0]: json.loads(line.split(": ", 1)[1]) for line in output.splitlines()[1:]}
        for key in facts.keys() - {"harness_version", "indexed_docs", "mechanical_gate"}:
            self.assertEqual(parsed[key], facts[key], key)
        self.assertIn("DEAD LINKS", facts["violations"])
        self.assertIn("PLAN STATUS", facts["violations"])
        self.assertIn("oversized", facts["advisories"])
        self.assertIn("unstated_issues", facts["advisories"])
        self.assertEqual(facts["open_plans"][0]["status"], "unknown")
        self.assertEqual(len(facts["open_issues"]), 2)

    def test_startup_duplicate_closed_statuses_remain_unknown_and_visible(self):
        (self.root / "docs/known-issues").mkdir()
        (self.root / "docs/known-issues/duplicate.md").write_text("---\nstatus: open\nstatus: fixed\n---\n")
        (self.root / "docs/execution-plans/duplicate.md").write_text("---\nstatus: active\nstatus: completed\n---\n")
        _, facts = self.startup()
        self.assertEqual(facts["open_issues"][0]["status"], "unknown")
        self.assertEqual(facts["open_plans"][0]["status"], "unknown")
        self.assertIn("duplicate", facts["advisories"]["unstated_issues"][0])

    def test_failed_plan_is_valid_terminal_state_in_real_cli(self):
        plans = self.root / "docs/execution-plans"
        for status in ("planned", "active", "blocked", "failed", "completed", "superseded"):
            (plans / f"2026-10-23-{status}.md").write_text(
                f"---\nstatus: {status}\n---\n# Attempt\n", encoding="utf-8"
            )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result, facts = self.startup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            {item["status"] for item in facts["open_plans"]},
            {"planned", "active", "blocked"},
        )
        result, output = self.startup(False)
        self.assertEqual(result.returncode, 0, output)
        open_line = next(line for line in output.splitlines() if line.startswith("open_plans: "))
        self.assertEqual(json.loads(open_line.split(": ", 1)[1]), facts["open_plans"])

    def test_failed_plan_does_not_hide_invalid_or_duplicate_metadata(self):
        plans = self.root / "docs/execution-plans"
        invalid = plans / "2026-10-23-invalid.md"
        duplicate = plans / "2026-10-23-duplicate.md"
        invalid.write_text("---\nstatus: failure\n---\n", encoding="utf-8")
        duplicate.write_text("---\nstatus: active\nstatus: failed\n---\n", encoding="utf-8")
        result, facts = self.startup()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(all(item["status"] == "unknown" for item in facts["open_plans"]))
        self.assertEqual(len(facts["open_plans"]), 2)
        self.assertIn("invalid status `failure`", result.stdout)
        self.assertIn("exactly one `status`", result.stdout)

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

    def test_managed_block_rejects_duplicate_partial_malformed_and_fenced_markers(self):
        index = self.root / "AGENTS.md"
        canonical = index.read_bytes()
        cases = [canonical + HARNESS_TEMPLATE.read_bytes(), canonical.replace(b"delivery:end", b"delivery:broken"), b"```\n" + canonical + b"```\n", canonical.replace(b"<!-- mrcall-ai-kit:delivery:start -->", b" <!-- mrcall-ai-kit:delivery:start -->")]
        for data in cases:
            index.write_bytes(data)
            self.assertIn("[HARNESS TEMPLATE]", self.check().stdout)

    def test_v8_is_rejected_without_silent_reinterpretation(self):
        profile = self.root / "docs/.doc-profile"
        profile.write_text(profile.read_text().replace("harness_version = 9", "harness_version = 8"))
        _, facts = self.startup()
        self.assertEqual(facts["profile_version"], "8")
        self.assertIn("older than installed version 9", facts["violations"]["PROFILE"][0])

    def test_status_only_reader_does_not_read_body(self):
        checker = load_checker()
        from unittest.mock import mock_open, patch
        stream = mock_open(read_data="---\nstatus: active\n---\nDO NOT READ BODY\n")
        with patch.object(Path, "open", stream):
            self.assertEqual(checker.read_frontmatter(Path("plan.md")), ({"status": "active"}, set()))
            self.assertEqual(stream().read.call_count, 0)
            self.assertEqual(stream().readline.call_count, 1)



class ProtocolReleaseInvariantTests(unittest.TestCase):
    """Kit-self invariant: HARNESS_VERSION equals the newest release tag's major.

    The fixture is a complete clean leaf harness repo plus the kit marker
    (shared/scripts/doc-check.py with a HARNESS_VERSION line), so CLI exit
    codes reflect only this check.
    """

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "docs").mkdir()
        (self.root / "shared" / "scripts").mkdir(parents=True)
        (self.root / "AGENTS.md").write_text(harness_rules() + "# Index\n\n" + SCOPE, encoding="utf-8")
        (self.root / "docs" / "README.md").write_text("# Docs\n\n" + SCOPE, encoding="utf-8")
        (self.root / "docs" / ".doc-profile").write_text(
            "harness_version = 9\nmode = leaf\nindex_file = AGENTS.md\ninventory_ignore =\n",
            encoding="utf-8",
        )
        self.git("init", "-b", "main")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Tests")
        self.git("add", ".")
        self.git("commit", "-m", "initial")
        baseline = self.git("rev-parse", "HEAD").stdout.strip()
        (self.root / "docs" / "active-context.md").write_text(
            f"---\ndoc_baseline_commit: {baseline}\n---\n# Context\n\n{SCOPE}", encoding="utf-8"
        )
        self.set_constant(9)
        self.git("add", ".")
        self.git("commit", "-m", "kit marker and living context")

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=self.root, text=True, capture_output=True, check=True
        )

    def set_constant(self, value: int) -> None:
        (self.root / "shared" / "scripts" / "doc-check.py").write_text(
            f'"""Fixture stub."""\n\nHARNESS_VERSION = {value}\n', encoding="utf-8"
        )

    def check(self, kit_home: str | None = None) -> tuple[subprocess.CompletedProcess[str], dict]:
        env = dict(os.environ)
        if kit_home is not None:
            env["MRCALL_KIT_HOME"] = kit_home
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--json"],
            text=True, capture_output=True, env=env,
        )
        return result, json.loads(result.stdout)

    def violations(self, payload: dict) -> list[str]:
        return payload["violations"].get("PROTOCOL RELEASE", [])

    def advisories(self, payload: dict) -> list[str]:
        return payload["advisories"].get("protocol_release", [])

    def with_kit_home(self):
        """An MRCALL_KIT_HOME whose doc-check.py resolves inside the fixture:
        the fixture is the installed checkout."""
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        (Path(home.name) / "doc-check.py").symlink_to(self.root / "shared" / "scripts" / "doc-check.py")
        return home.name

    def with_foreign_kit_home(self):
        """An MRCALL_KIT_HOME that resolves nowhere near the fixture."""
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        (Path(home.name) / "doc-check.py").write_text("HARNESS_VERSION = 9\n", encoding="utf-8")
        return home.name

    def test_equal_protocol_and_tag_is_clean(self) -> None:
        self.git("tag", "v9.0.0")
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])
        self.assertEqual(self.advisories(payload), [])

    def test_ahead_without_changelog_section_blocks(self) -> None:
        self.git("tag", "v8.2.0")
        result, payload = self.check(self.with_foreign_kit_home())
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
        result, payload = self.check(self.with_foreign_kit_home())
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
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.violations(payload)), 1)

    def test_behind_newest_tag_blocks(self) -> None:
        self.set_constant(8)
        self.git("tag", "v9.0.0")
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 1)
        errors = self.violations(payload)
        self.assertEqual(len(errors), 1)
        self.assertIn("behind the newest release tag v9.0.0", errors[0])
        self.assertIn("revert the downgrade", errors[0])

    def test_non_kit_repository_is_silent(self) -> None:
        (self.root / "shared" / "scripts" / "doc-check.py").unlink()
        self.git("tag", "v3.4.5")
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("PROTOCOL RELEASE", payload["violations"])
        self.assertEqual(self.advisories(payload), [])

    def test_no_visible_tag_is_advisory(self) -> None:
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])
        advisories = self.advisories(payload)
        self.assertEqual(len(advisories), 1)
        self.assertIn("no release tag is visible", advisories[0])

    def test_highest_semver_wins_over_newest_created(self) -> None:
        self.git("tag", "v9.0.0")
        self.git("tag", "v8.9.0")  # created last, but lower
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])
        self.assertEqual(self.advisories(payload), [])

    def test_non_main_branch_silent_outside_installed_checkout(self) -> None:
        self.git("tag", "v8.2.0")
        self.git("checkout", "-b", "protocol-v10")
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])

    def test_detached_head_silent_outside_installed_checkout(self) -> None:
        self.git("tag", "v8.2.0")
        self.git("checkout", "--detach")
        result, payload = self.check(self.with_foreign_kit_home())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.violations(payload), [])

    def test_installed_checkout_enforces_every_branch(self) -> None:
        self.git("tag", "v8.2.0")
        self.git("checkout", "-b", "protocol-v10")
        result, payload = self.check(self.with_kit_home())
        self.assertEqual(result.returncode, 1)
        errors = self.violations(payload)
        self.assertEqual(len(errors), 1)
        self.assertIn("ahead of the newest release tag v8.2.0", errors[0])

    def test_installed_checkout_enforces_detached_head(self) -> None:
        self.git("tag", "v8.2.0")
        self.git("checkout", "--detach")
        result, payload = self.check(self.with_kit_home())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(self.violations(payload)), 1)


class DocCheckMemoryStartupTests(DocCheckTests):
    """`doc-check.py --startup --json` gains a `memory` member (M2 design
    contract, section 6) only when the installed `recall` entry point exists
    and answers `recall slice startup --project ROOT --json`. `recall` itself
    (shared/scripts/session_recall.py) is still being built by a concurrent
    stream of this milestone; these tests stand in for it with a minimal
    script that honours its documented contract — JSON on stdout, or `null`
    when the repository has no store — so this checker's own logic is
    verified independently of that other stream's completion.
    """

    def setUp(self) -> None:
        super().setUp()
        kit_home = tempfile.TemporaryDirectory()
        self.addCleanup(kit_home.cleanup)
        self.kit_home = Path(kit_home.name)
        self.recall = self.kit_home / "recall"

    def write_recall(self, body: str) -> None:
        self.recall.write_text(body, encoding="utf-8")
        self.recall.chmod(0o755)

    def startup_with_recall(self, timeout: str | None = None) -> tuple[subprocess.CompletedProcess[str], dict]:
        env = dict(os.environ)
        env["MRCALL_KIT_HOME"] = str(self.kit_home)
        if timeout is not None:
            env["MRCALL_KIT_MEMORY_SLICE_TIMEOUT"] = timeout
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        return result, json.loads(result.stdout)

    def test_missing_entry_point_adds_nothing(self) -> None:
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        self.assertNotIn("memory", facts["advisories"])

    def test_installed_but_no_store_adds_nothing(self) -> None:
        self.write_recall("import json\nprint(json.dumps(None))\n")
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        self.assertNotIn("memory", facts["advisories"])

    def test_store_present_adds_the_bounded_member_unchanged(self) -> None:
        payload = {
            "text": '<mrcall-kit-memory kind="startup">CANARY-19FA</mrcall-kit-memory>',
            "bytes": 42, "bound": 4096, "open_total": 3, "open_shown": 1, "remaining_bytes": 900,
        }
        self.write_recall(f"import json\nprint(json.dumps({payload!r}))\n")
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(facts["memory"], payload)
        self.assertNotIn("memory", facts["advisories"])

    def test_health_warnings_move_into_advisories_and_out_of_the_member(self) -> None:
        """The slice's own `"health"` list (`memory.slices.startup_health`) is relayed through
        `advisories["memory"]`, the existing channel every other failure here already uses, and
        is never left inside `facts["memory"]` itself -- a session already sees every advisory
        unchanged, so a health warning repeated inside the member too would just be the same
        sentence shown twice."""
        payload = {
            "text": '<mrcall-kit-memory kind="startup">CANARY-HEALTH</mrcall-kit-memory>',
            "bytes": 42, "bound": 4096, "open_total": 1, "open_shown": 1, "remaining_bytes": 0,
            "health": ["memory: 2 hook failure(s) were logged in the last 24 hours; "
                       "run `recall status` to see them."],
        }
        self.write_recall(f"import json\nprint(json.dumps({payload!r}))\n")
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("health", facts["memory"])
        self.assertEqual(facts["memory"]["text"], payload["text"])
        self.assertEqual(facts["advisories"]["memory"], payload["health"])

    def test_health_only_payload_with_no_store_adds_no_memory_member(self) -> None:
        """`memory.slices.startup_slice` answers `{"health": [...]}` alone when this repository
        has no store of its own but health still has something to say (the three signals health
        reads are machine-wide, never project-scoped). `facts["memory"]` must then stay absent
        entirely -- not an empty object -- exactly as when there is no store and nothing to warn
        about either."""
        payload = {"health": ["memory: the startup health check itself failed; "
                               "run `recall status` to check by hand."]}
        self.write_recall(f"import json\nprint(json.dumps({payload!r}))\n")
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        self.assertEqual(facts["advisories"]["memory"], payload["health"])

    def test_empty_health_list_is_silent_like_no_health_key_at_all(self) -> None:
        payload = {
            "text": '<mrcall-kit-memory kind="startup">CANARY-EMPTY-HEALTH</mrcall-kit-memory>',
            "bytes": 48, "bound": 4096, "open_total": 1, "open_shown": 1, "remaining_bytes": 0,
            "health": [],
        }
        self.write_recall(f"import json\nprint(json.dumps({payload!r}))\n")
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("health", facts["memory"])
        self.assertNotIn("memory", facts["advisories"])

    def test_failing_recall_is_an_advisory_never_a_gate_failure(self) -> None:
        (self.root / "docs" / "execution-plans" / "broken.md").write_text(
            "---\nstatus: nonsense\n---\n# Attempt\n", encoding="utf-8"
        )
        self.write_recall("import sys\nsys.stderr.write('CANARY-BOOM\\n')\nsys.exit(1)\n")
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("PLAN STATUS", facts["violations"])
        self.assertNotIn("memory", facts)
        self.assertIn("CANARY-BOOM", facts["advisories"]["memory"][0])

    def test_malformed_output_is_an_advisory(self) -> None:
        self.write_recall("print('not json')\n")
        result, facts = self.startup_with_recall()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        self.assertIn("did not return JSON", facts["advisories"]["memory"][0])

    def test_slow_recall_is_an_advisory_never_a_gate_failure(self) -> None:
        self.write_recall("import time\ntime.sleep(2)\n")
        result, facts = self.startup_with_recall(timeout="0.2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", facts)
        self.assertIn("did not finish within 0.2s", facts["advisories"]["memory"][0])

    def test_non_json_startup_shares_the_same_facts(self) -> None:
        payload = {"text": "x", "bytes": 1, "bound": 4096, "open_total": 1, "open_shown": 1, "remaining_bytes": 0}
        self.write_recall(f"import json\nprint(json.dumps({payload!r}))\n")
        env = dict(os.environ)
        env["MRCALL_KIT_HOME"] = str(self.kit_home)
        json_result, facts = self.startup_with_recall()
        text_result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(text_result.returncode, 0, text_result.stdout + text_result.stderr)
        memory_line = next(line for line in text_result.stdout.splitlines() if line.startswith("memory: "))
        self.assertEqual(json.loads(memory_line.split(": ", 1)[1]), facts["memory"])

    def test_plain_invocation_without_startup_never_calls_recall(self) -> None:
        self.write_recall("import sys\nsys.exit(99)\n")
        env = dict(os.environ)
        env["MRCALL_KIT_HOME"] = str(self.kit_home)
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root)],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("memory", result.stdout)

    def test_health_advisory_appears_and_disappears_through_the_real_recall_entry_point(self) -> None:
        """End to end through the REAL `recall` entry point (`session_recall.py` itself, not the
        fake stand-in the other tests in this class write): a hook failure outside
        `memory.slices.HOOK_FAILURE_RECENT_SECONDS` stays silent, and the identical real
        mechanism, with one failure now inside the window, reports it in
        `advisories["memory"]` and leaves no `"memory"` member behind (this throwaway repo has
        no store of its own, and health is the only thing there was to say)."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        store_root.mkdir()
        hook_log = store_root / "hook.log"
        old_stamp = (datetime.datetime.now(datetime.timezone.utc)
                     - datetime.timedelta(hours=48)).isoformat(timespec="seconds")
        hook_log.write_text(f"{old_stamp} claude Stop CANARY-OLD-FAILURE\n", encoding="utf-8")
        env = dict(os.environ)
        env["MRCALL_KIT_HOME"] = str(self.kit_home)
        env["MRCALL_KIT_MEMORY_HOME"] = str(store_root)

        quiet = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(quiet.returncode, 0, quiet.stdout + quiet.stderr)
        quiet_facts = json.loads(quiet.stdout)
        self.assertNotIn("memory", quiet_facts.get("advisories", {}),
                         "a 48h-old failure is outside the 24h recency window and must stay silent")
        self.assertNotIn("memory", quiet_facts)

        fresh_stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        with open(hook_log, "a", encoding="utf-8") as handle:
            handle.write(f"{fresh_stamp} claude Stop CANARY-FRESH-FAILURE\n")
        loud = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(loud.returncode, 0, loud.stdout + loud.stderr)
        loud_facts = json.loads(loud.stdout)
        self.assertIn("memory", loud_facts["advisories"])
        self.assertEqual(len(loud_facts["advisories"]["memory"]), 1, loud_facts["advisories"]["memory"])
        self.assertIn("recall status", loud_facts["advisories"]["memory"][0])
        self.assertNotIn("memory", loud_facts,
                         "this repo has no store of its own; only the health advisory applies")

    def _real_env(self, store_root: Path) -> dict:
        fake_home = self.kit_home / "fake-home"
        fake_home.mkdir(exist_ok=True)
        fake_codex_home = self.kit_home / "fake-codex-home"
        fake_codex_home.mkdir(exist_ok=True)
        env = dict(os.environ, MRCALL_KIT_HOME=str(self.kit_home), MRCALL_KIT_MEMORY_HOME=str(store_root),
                  HOME=str(fake_home), CODEX_HOME=str(fake_codex_home))
        return env

    def _mark_opencode_installed(self) -> None:
        adapter = self.kit_home / "memory-opencode" / "memory.ts"
        adapter.parent.mkdir(parents=True, exist_ok=True)
        adapter.write_text("// fixture adapter\n", encoding="utf-8")

    def test_total_registration_loss_warns_through_the_real_cli(self) -> None:
        """Milestone review 1 (2026-12-09), finding 2: a client's own settings file rewritten
        with no `hooks` key at all, through the real `recall on`/`recall off` entry point and
        the real `doc-check.py --startup --json`, start to finish."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        env = self._real_env(store_root)
        on = subprocess.run([sys.executable, str(self.recall), "on", "claude"],
                            text=True, capture_output=True, env=env)
        self.assertEqual(on.returncode, 0, on.stdout + on.stderr)
        settings_path = Path(env["HOME"]) / ".claude" / "settings.json"
        self.assertTrue(settings_path.exists())
        value = json.loads(settings_path.read_text(encoding="utf-8"))
        value.pop("hooks", None)
        settings_path.write_text(json.dumps(value), encoding="utf-8")
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        facts = json.loads(result.stdout)
        self.assertIn("memory", facts["advisories"])
        self.assertIn("claude hook registration is missing", facts["advisories"]["memory"][0])
        self.assertIn("recall status", facts["advisories"]["memory"][0])

    def test_codex_hooks_file_deleted_warns_through_the_real_cli(self) -> None:
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        env = self._real_env(store_root)
        on = subprocess.run([sys.executable, str(self.recall), "on", "codex"],
                            text=True, capture_output=True, env=env)
        self.assertEqual(on.returncode, 0, on.stdout + on.stderr)
        hooks_path = Path(env["CODEX_HOME"]) / "hooks.json"
        self.assertTrue(hooks_path.exists())
        hooks_path.unlink()
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        facts = json.loads(result.stdout)
        self.assertIn("memory", facts["advisories"])
        self.assertIn("codex hook registration is missing", facts["advisories"]["memory"][0])

    def test_deliberate_opencode_off_with_claude_and_codex_on_stays_silent_through_the_real_cli(self) -> None:
        """Milestone review 1 (2026-12-09), finding 3: `recall off opencode`, with Claude and
        Codex explicitly left on, must stay silent -- on the very next startup, and the one
        after that too, through the real `recall on`/`recall off` entry point."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        self._mark_opencode_installed()
        store_root = self.kit_home / "store"
        env = self._real_env(store_root)
        for client in ("claude", "codex", "opencode"):
            r = subprocess.run([sys.executable, str(self.recall), "on", client],
                               text=True, capture_output=True, env=env)
            self.assertEqual(r.returncode, 0, (client, r.stdout, r.stderr))
        off = subprocess.run([sys.executable, str(self.recall), "off", "opencode"],
                             text=True, capture_output=True, env=env)
        self.assertEqual(off.returncode, 0, off.stdout + off.stderr)
        for attempt in range(2):
            result = subprocess.run(
                ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
                text=True, capture_output=True, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            facts = json.loads(result.stdout)
            self.assertNotIn("memory", facts.get("advisories", {}), f"attempt {attempt}: {facts}")

    def test_unreadable_hook_log_becomes_an_advisory_through_the_real_cli(self) -> None:
        """Milestone review 1 (2026-12-09), finding 4: a `hook.log` nobody, not even its own
        owner, can read must become an advisory, never a silent `0`."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        store_root.mkdir()
        hook_log = store_root / "hook.log"
        hook_log.write_text("placeholder\n", encoding="utf-8")
        hook_log.chmod(0o000)
        self.addCleanup(hook_log.chmod, 0o600)
        env = self._real_env(store_root)
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        facts = json.loads(result.stdout)
        self.assertIn("memory", facts["advisories"])
        self.assertIn("recall status", facts["advisories"]["memory"][0])

    def test_pretty_printed_claude_session_warns_through_the_real_cli(self) -> None:
        """Milestone review 1 (2026-12-09), finding 1: a Claude session file framed as
        pretty-printed JSON instead of one compact object per line, imported through the real
        `recall import` and read back through the real `doc-check.py --startup --json`."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        claude_home = self.kit_home / "claude-home-pp"
        (claude_home / "projects" / "-fxpp").mkdir(parents=True)
        cwd = str(self.root)
        records = [
            {"type": "user", "uuid": "u1", "sessionId": "sess-pp", "timestamp": "2026-01-01T00:00:00Z",
             "cwd": cwd, "entrypoint": "cli", "origin": {"kind": "human"}, "promptSource": "typed",
             "message": {"role": "user", "content": "FXPRETTYPRINTED hello"}},
            {"type": "assistant", "uuid": "a1", "sessionId": "sess-pp", "timestamp": "2026-01-01T00:01:00Z",
             "message": {"role": "assistant", "model": "claude-fixture", "stop_reason": "end_turn",
                         "content": [{"type": "text", "text": "hi"}]}},
        ]
        text = "\n".join(json.dumps(record, indent=2) for record in records) + "\n"
        (claude_home / "projects" / "-fxpp" / "sess-pp.jsonl").write_text(text, encoding="utf-8")
        env = self._real_env(store_root)
        env["CLAUDE_CONFIG_DIR"] = str(claude_home)
        imported = subprocess.run([sys.executable, str(self.recall), "--project", str(self.root), "import"],
                                  text=True, capture_output=True, env=env)
        self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        facts = json.loads(result.stdout)
        self.assertIn("memory", facts["advisories"])
        self.assertIn("could not be fully read", facts["advisories"]["memory"][0])

    def _activated_clients_path(self) -> Path:
        return self.kit_home / "memory-activated-clients.json"

    def test_a_hook_entry_seeds_the_activation_record_through_the_real_cli(self) -> None:
        """Milestone review 2 (2026-12-09), finding 1's own repair: a hook entry is one of the
        write-capable paths that seeds the per-client record once, through the real `recall
        hook` entry point."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        env = self._real_env(store_root)
        claude_home = self.kit_home / "claude-home-hook"
        (claude_home / "projects" / "-fxhook").mkdir(parents=True)
        session_path = claude_home / "projects" / "-fxhook" / "sess-hook.jsonl"
        session_path.write_text(json.dumps({
            "type": "user", "uuid": "u1", "sessionId": "sess-hook", "timestamp": "2026-01-01T00:00:00Z",
            "cwd": str(self.root), "entrypoint": "cli", "origin": {"kind": "human"}, "promptSource": "typed",
            "message": {"role": "user", "content": "FXHOOKSEED hello"},
        }) + "\n", encoding="utf-8")
        env["CLAUDE_CONFIG_DIR"] = str(claude_home)
        self.assertFalse(self._activated_clients_path().exists())
        result = subprocess.run(
            [sys.executable, str(self.recall), "hook", "Stop", "--client", "claude"],
            cwd=str(self.root),
            input=json.dumps({"session_id": "sess-hook", "cwd": str(self.root), "transcript_path": str(session_path)}),
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        recorded = json.loads(self._activated_clients_path().read_text(encoding="utf-8"))
        self.assertEqual(recorded, {"claude": False, "codex": False, "opencode": False, "agy": False}, recorded)

    def test_recall_import_seeds_the_activation_record_through_the_real_cli(self) -> None:
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        env = self._real_env(store_root)
        self.assertFalse(self._activated_clients_path().exists())
        result = subprocess.run(
            [sys.executable, str(self.recall), "--project", str(self.root), "import"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self._activated_clients_path().exists())

    def test_a_never_activated_codex_with_imported_sessions_stays_silent_through_the_real_cli(self) -> None:
        """Milestone review 2 (2026-12-09), finding 1, reproduced exactly through the real CLI:
        Codex sessions get imported (every import reads every client's own files regardless of
        activation) without Codex's own hooks ever having been registered; the advisory must
        stay silent, not say "the kit was activated"."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        env = self._real_env(store_root)
        on = subprocess.run([sys.executable, str(self.recall), "on", "claude"],
                            text=True, capture_output=True, env=env)
        self.assertEqual(on.returncode, 0, on.stdout + on.stderr)
        codex_home = Path(env["CODEX_HOME"])
        session_dir = codex_home / "sessions" / "2026" / "01" / "01"
        session_dir.mkdir(parents=True)
        rollout = session_dir / "rollout-2026-01-01T00-00-00-01abc.jsonl"
        rollout.write_text(json.dumps({
            "timestamp": "2026-01-01T00:00:00Z", "type": "session_meta",
            "payload": {"id": "01abc", "cwd": str(self.root), "cli_version": "0.175.0"},
        }) + "\n", encoding="utf-8")
        imported = subprocess.run([sys.executable, str(self.recall), "--project", str(self.root), "import"],
                                  text=True, capture_output=True, env=env)
        self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
        recorded = json.loads(self._activated_clients_path().read_text(encoding="utf-8"))
        self.assertEqual(recorded.get("codex"), False, recorded)
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        facts = json.loads(result.stdout)
        self.assertNotIn("memory", facts.get("advisories", {}), facts.get("advisories"))

    def test_a_claude_session_that_changes_format_mid_stream_warns_through_the_real_cli(self) -> None:
        """Milestone review 2 (2026-12-09), finding 2a, through the real CLI: a session file
        whose first record is read fine, then switches to pretty-printed JSON for everything
        after -- the reviewer's own reproduction shape (1 message stored, many later turns
        lost)."""
        real_recall = Path(__file__).parents[1] / "session_recall.py"
        self.recall.symlink_to(real_recall)
        store_root = self.kit_home / "store"
        env = self._real_env(store_root)
        claude_home = self.kit_home / "claude-home-midchange"
        (claude_home / "projects" / "-fxmid").mkdir(parents=True)
        cwd = str(self.root)
        first = json.dumps({
            "type": "user", "uuid": "u1", "sessionId": "sess-mid", "timestamp": "2026-01-01T00:00:00Z",
            "cwd": cwd, "entrypoint": "cli", "origin": {"kind": "human"}, "promptSource": "typed",
            "message": {"role": "user", "content": "FXMIDSTREAM hello"},
        })
        later_records = [
            {"type": "assistant", "uuid": f"a{i}", "sessionId": "sess-mid", "timestamp": "2026-01-01T00:01:00Z",
             "message": {"role": "assistant", "model": "claude-fixture", "stop_reason": "end_turn",
                         "content": [{"type": "text", "text": f"reply {i}"}]}}
            for i in range(5)
        ]
        text = first + "\n" + "\n".join(json.dumps(record, indent=2) for record in later_records) + "\n"
        (claude_home / "projects" / "-fxmid" / "sess-mid.jsonl").write_text(text, encoding="utf-8")
        env["CLAUDE_CONFIG_DIR"] = str(claude_home)
        imported = subprocess.run([sys.executable, str(self.recall), "--project", str(self.root), "import"],
                                  text=True, capture_output=True, env=env)
        self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
        result = subprocess.run(
            ["python3", str(CHECKER), "--repo", str(self.root), "--startup", "--json"],
            text=True, capture_output=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        facts = json.loads(result.stdout)
        self.assertIn("memory", facts["advisories"])
        self.assertIn("could not be fully read", facts["advisories"]["memory"][0])


if __name__ == "__main__":
    unittest.main()
