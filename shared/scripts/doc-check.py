#!/usr/bin/env python3
"""
Documentation integrity gate for harness v9: project routing and the canonical
managed delivery block share AGENTS.md. Link, scope, secret, inventory, size,
status, baseline, and living-context checks are mechanical checks only.
--startup adds compact Git and lifecycle facts; --json emits all diagnostics.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

MD_LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
# An inline code span: a run of backticks, its content, the same run again.
INLINE_CODE = re.compile(r"(`+)[^`]*?\1")
HARNESS_VERSION = 9
RELEASE_PROTOCOLS = {8: 8, 9: 9, 10: 9}
PRE_REBRAND_V9_DELIVERY_SHA256 = "1c1cc934cabe4779a41dbb8a4863a005bc37a6e0ab3cebe9ea41e3f01c76cb55"
PREVIOUS_V9_DELIVERY_SHA256 = "6fea65231f0e861b04c3d66264b8b5d55cc26322d7eb3e86aae55dae1a675a60"
UPDATE_COMMAND = "curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh"
# Bytes per token: a stated convention for English prose, NOT a tokenizer result.
# It carries none of the argument — every size comparison is a ratio between two
# numbers produced by this divisor, so a wrong divisor cancels out.
BYTES_PER_TOKEN = 4
KNOWN_PROFILE_KEYS = {
    "harness_version", "schema_version", "mode", "index_file", "harness_file",
    "inventory_ignore", "build", "smoke", "release", "index_max_lines", "doc_max_lines",
}
PLAN_STATUSES = {"planned", "active", "blocked", "failed", "completed", "superseded"}
SESSION_STATUSES = {"open", "closed"}
CONTEXT_SECTIONS = {"state now", "unresolved", "next"}
# Cold storage that grows by design — exempt from the advisory size report.
SIZE_EXEMPT = {"docs/active-context-archive.md"}
# Work traces (briefs and execution plans) are dated so they sort by workstream.
TRACE_DIRS = ("docs/briefs", "docs/execution-plans")
# Closes the orientation head of a sub-repo index. An HTML comment rather than a
# heading: it vanishes from the rendered document but stays greppable, and unlike
# "everything above the first `##`" it gives this gate something to actually test.
ORIENTATION_MARKER = "<!-- orientation ends -->"
# Repo convention is the hyphenated ISO date (`2026-08-14-slug.md`); the old
# `^\d{8}` form never matched it and flagged every dated trace as undated.
TRACE_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-.+\.md$")
DOC_SCOPE_START = "<!-- doc-scope:start -->"
DOC_SCOPE_END = "<!-- doc-scope:end -->"
# Keys with a fixed prefix, matched at their full length. Group 1 is what a real key
# draws at random, the part `is_placeholder` judges. Google API keys are absent on
# purpose: Firebase publishes the same format in web pages.
SECRET_FORMATS = tuple((kind, re.compile(pattern)) for kind, pattern in (
    # The header alone is not a secret; it must be followed by one full line of data.
    # Between the two: line breaks (escaped ones in a JSON or .env value), quoting,
    # indentation, and header fields such as `Proc-Type: 4,ENCRYPTED`.
    ("private key", r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"
                    r"(?:\\+[nr]|[\s>]|[A-Za-z-]+: [^\r\n\\]*(?:[\r\n]|\\+[nr]))*"
                    r"(?=[A-Za-z0-9+/]{64})(.{16})"),
    ("Anthropic key", r"sk-ant-[a-z]+\d\d-([A-Za-z0-9_-]{95})"),
    # Every OpenAI key carries this marker, "OpenAI" in base64, between its two halves.
    ("OpenAI key", r"sk-(?:[A-Za-z]+-)?([A-Za-z0-9_-]{20,}T3BlbkFJ[A-Za-z0-9_-]{20,})"),
    ("GitHub token", r"gh[pousr]_([A-Za-z0-9]{36})"),
    ("GitHub token", r"github_pat_([A-Za-z0-9]{22}_[A-Za-z0-9]{59})"),
    ("AWS access key", r"(?<![A-Za-z0-9])(?:AKIA|ASIA)([A-Z2-7]{16})(?![A-Za-z0-9])"),
    ("Slack token", r"xox[bpe](?:-\d{8,14}){1,3}-([A-Za-z0-9]{24,})"),
    ("Slack token", r"xapp-\d-[A-Z0-9]+-\d+-([a-f0-9]{64})"),
))


class UndecodableDoc(Exception):
    def __init__(self, path: Path):
        super().__init__(str(path))
        self.path = path


def read_doc(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise UndecodableDoc(path) from None


def undecodable_violation(exc: UndecodableDoc, root: Path) -> str:
    try:
        rel = exc.path.relative_to(root).as_posix()
    except ValueError:
        rel = str(exc.path)
    return f"{rel}: cannot be decoded as UTF-8"


def repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        return Path(out.stdout.strip())
    except Exception:
        return Path.cwd()


def read_profile(root: Path) -> tuple[dict[str, str], list[str], bool]:
    prof = root / "docs" / ".doc-profile"
    profile_exists = prof.exists()
    values: dict[str, str] = {
        "mode": "leaf", "index_file": "AGENTS.md", "inventory_ignore": "",
        "index_max_lines": "200", "doc_max_lines": "400",
    }
    errors: list[str] = []
    if prof.exists():
        try:
            profile_text = read_doc(prof)
        except UndecodableDoc as exc:
            return values, [undecodable_violation(exc, root)], profile_exists
        seen: set[str] = set()
        for number, line in enumerate(profile_text.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                errors.append(f"docs/.doc-profile:{number}: expected `key = value`")
                continue
            k, _, v = line.partition("=")
            key, value = k.strip(), v.strip()
            if key not in KNOWN_PROFILE_KEYS:
                errors.append(f"docs/.doc-profile:{number}: unknown key `{key}`")
            elif key in seen:
                errors.append(f"docs/.doc-profile:{number}: duplicate key `{key}`")
            else:
                seen.add(key)
                values[key] = value
    if values["mode"].lower() not in {"leaf", "meta"}:
        errors.append("docs/.doc-profile: `mode` must be `leaf` or `meta`")
    if "schema_version" in values and values["schema_version"] != "1":
        errors.append("docs/.doc-profile: `schema_version` must be `1`")
    for key, label in (("index_file", "index"),):
        path = root / values[key]
        if profile_exists and (not values[key] or not path.is_file()):
            errors.append(f"docs/.doc-profile: {label} file `{values[key]}` does not exist")
        elif profile_exists:
            if path.suffix.lower() != ".md":
                errors.append(f"docs/.doc-profile: `{key}` must be a Markdown (`.md`) file")
            try:
                path.resolve().relative_to(root.resolve())
            except ValueError:
                errors.append(f"docs/.doc-profile: `{key}` must stay inside the repo")
    for key in ("build", "smoke", "release"):
        if key in values and not values[key]:
            errors.append(f"docs/.doc-profile: `{key}` must not be empty when present")
    for key in ("index_max_lines", "doc_max_lines"):
        try:
            if int(values[key]) < 0:
                raise ValueError
        except ValueError:
            errors.append(f"docs/.doc-profile: `{key}` must be a non-negative integer")
    if profile_exists:
        raw_version = values.get("harness_version")
        if raw_version is None:
            errors.append(
                "docs/.doc-profile: missing `harness_version`; repository docs use a "
                "legacy harness that doc-create cannot migrate (it migrates only v6-v8 profiles); "
                "this layout is unsupported until it is converted outside the kit"
            )
        else:
            try:
                profile_version = int(raw_version)
                if profile_version < 1:
                    raise ValueError
            except ValueError:
                errors.append("docs/.doc-profile: `harness_version` must be a positive integer")
            else:
                if profile_version < 6:
                    errors.append(
                        f"docs harness version {profile_version} is older than installed version "
                        f"{HARNESS_VERSION}; doc-create migrates only v6-v8 profiles, so this "
                        "layout is unsupported until it is converted outside the kit"
                    )
                elif profile_version < HARNESS_VERSION:
                    errors.append(
                        f"docs harness version {profile_version} is older than installed version "
                        f"{HARNESS_VERSION}; explicitly migrate docs/ with doc-create"
                    )
                elif profile_version > HARNESS_VERSION:
                    errors.append(
                        f"docs harness version {profile_version} is newer than installed version "
                        f"{HARNESS_VERSION}; upgrade the installed PA²S commands with "
                        f"`{UPDATE_COMMAND}`, then restart the client"
                    )
                else:
                    if values["index_file"] != "AGENTS.md":
                        errors.append("docs/.doc-profile: harness v9 requires `index_file = AGENTS.md`")
                    if "harness_file" in seen:
                        errors.append("docs/.doc-profile: harness v9 removes `harness_file`; migrate explicitly")
    if not profile_exists:
        errors.append("docs/.doc-profile: missing profile; run doc-create")
    return values, errors, profile_exists


def index_docs(root: Path, index_file: str, harness_file: str) -> list[Path]:
    docs = [root / "README.md", root / index_file]
    docs_dir = root / "docs"
    if docs_dir.exists():
        docs += sorted(docs_dir.rglob("*.md"))
    seen, out = set(), []
    for p in docs:
        if p.exists() and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def canonical_repo_dirs(root: Path, index_file: str) -> set[str]:
    """Bare dir names from the `Path` column of the index's `## Services` table."""
    idx = root / index_file
    if not idx.exists():
        return set()
    lines = read_doc(idx).splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() == "## Services")
    except StopIteration:
        return set()
    names: set[str] = set()
    for ln in lines[start + 1:]:
        if ln.startswith("## "):
            break
        if not ln.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0] in ("Service", "---") or set(cells[0]) <= {"-", ":"}:
            continue
        m = re.search(r"`([^`]+)`", cells[1])
        if m:
            names.add(m.group(1).strip().strip("/").split("/")[0])
    return names


def is_independent_repo(d: Path) -> bool:
    return d.is_dir() and (d / ".git").exists()


def strip_code(text: str) -> str:
    """Markdown with fenced blocks and inline code spans blanked out.

    The link check must never see code. `MD_LINK` is `[...](...)`, and a great
    deal of ordinary source matches it exactly: `Array.fill[Byte](packetSize)`
    and `get[String]("from")` are both read as links to `packetSize` and
    `"from"`. Reporting those as dead links puts a clean gate out of reach for
    any repository that documents code, which is every repository — starchat's
    docs produced 19 of them against 1 real finding.

    Inline spans are stripped as well as fenced blocks, because the pattern
    fires on a single backticked snippet in a sentence, not only inside a fence.

    Line structure is preserved: blanked lines stay as empty lines, so a line
    number taken from this text still refers to the same line of the original.
    """
    out: list[str] = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            out.append("")
            continue
        out.append("" if fenced else INLINE_CODE.sub("", line))
    return "\n".join(out)


def enclosing_git_repo(path: Path) -> Path | None:
    """The nearest Git repository root enclosing `path`, by walking upward and
    testing for a `.git` entry. No subprocess: `path` is already a filesystem
    path this process can `stat`, and a link target inside a nested repository
    (a gitignored sub-repo in meta mode) must resolve to THAT repository, not
    the outer one, so the walk has to start at `path` itself. `.git` may be the
    ordinary directory or, inside a linked worktree, the file Git replaces it
    with; `Path.exists()` covers both. `None` means `path` is not inside any
    Git repository at all. A `path` that is itself a symlink is never entered
    (even one pointing at a directory): the walk starts at its own parent, so
    the symlink is judged where it actually sits, not where it points.
    """
    current = path if path.is_dir() and not path.is_symlink() else path.parent
    while True:
        if (current / ".git").exists():
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent


def ignored_and_untracked(repo_root: Path, relatives: list[str]) -> set[str] | None:
    """The subset of `relatives` (POSIX paths relative to `repo_root`) that
    `repo_root`'s own Git both ignores and does not track.

    One `git check-ignore` call per repository, not one per link: its own
    documentation states a tracked path is "not shown at all since [it is]
    not subject to exclude rules", even when a later `.gitignore` pattern
    would otherwise match it — exactly the "tracked wins" rule a link target
    needs, and already true of every path in one batched call, so nothing
    here queries `git ls-files` at all.

    Returns `None`, not an empty set, when the call itself could not answer
    the question: `git` is missing (`OSError`), or `check-ignore` exited with
    neither 0 (some matched) nor 1 (none matched) — for example 128, which it
    raises on a malformed or out-of-repository pathspec. `None` must never be
    read as "nothing is ignored": that reading is exactly what let a `..`
    relative link past this check once, because the failed call's silence
    looked identical to a clean answer. The caller treats `None` as it treats
    `repo_root is None` below — reported, not passed.
    """
    if not relatives:
        return set()
    payload = ("\0".join(relatives) + "\0").encode("utf-8")
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "check-ignore", "-z", "--stdin"],
            input=payload, capture_output=True,
        )
    except OSError:
        return None
    if result.returncode not in (0, 1):
        return None
    return {part.decode("utf-8", "replace") for part in result.stdout.split(b"\0") if part}


def check_dead_links(root: Path, index_file: str, harness_file: str) -> list[str]:
    """A link is reported when its target does not exist; when it exists but is
    outside every Git repository (for example a path under the maintainer's
    home directory that is not a checkout); when it exists, is inside a
    repository, and that repository both ignores it and does not track it; or
    when Git itself could not answer whether the target is tracked. A target
    that merely has not been `git add`ed yet — an ordinary new brief or plan a
    session links before its first commit — is none of those and passes,
    exactly as it did before this check existed.

    The target's PARENT directory is resolved (symlinks and any `..` segments
    collapsed) before its enclosing repository is looked up or its path is
    made relative to that repository's root; the target's own final component
    is never resolved. A relative link that climbs out of its own repository
    through `..` carries those `..` segments into its unresolved path;
    walking that path's lexical parents to find the nearest `.git` then
    climbs the wrong chain of directories (lexical `..` is not the real
    parent directory), so an escaping link could land back inside the very
    repository it left, or inside the wrong one, instead of correctly
    resolving to no repository at all. Resolving the parent makes that walk
    match the filesystem it is actually walking. Not resolving the final
    component matters when the target itself is a tracked symlink: following
    it all the way through would judge whatever it happens to point at today
    (possibly nothing a fresh clone's symlink would reach, if it is absolute
    or machine-specific) instead of the symlink entry itself — and a tracked
    symlink is exactly what a fresh clone gets, unchanged, regardless of
    where it currently resolves on this machine.

    When `root` itself is not a Git repository at all, every one of those
    distinctions is unavailable (there is no repository to ask), so this falls
    back to the original existence-only check for every link.
    """
    errors: list[str] = []
    root_is_repo = (root / ".git").exists()
    pending: list[tuple[Path, str, Path]] = []
    for doc in index_docs(root, index_file, harness_file):
        base = doc.parent
        try:
            text = read_doc(doc)
        except UndecodableDoc as exc:
            errors.append(undecodable_violation(exc, root))
            continue
        for m in MD_LINK.finditer(strip_code(text)):
            target = m.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target = target.split("#", 1)[0].strip()
            if not target:
                continue
            candidate = base / target
            if not candidate.exists():
                errors.append(f"{doc.relative_to(root)} → dead link: ({m.group(1)})")
            elif root_is_repo:
                effective = candidate.parent.resolve() / candidate.name
                pending.append((doc, m.group(1), effective))

    groups: dict[Path | None, list[tuple[Path, str, Path]]] = {}
    for item in pending:
        groups.setdefault(enclosing_git_repo(item[2]), []).append(item)

    for repo_root, items in groups.items():
        if repo_root is None:
            for doc, original, _candidate in items:
                errors.append(f"{doc.relative_to(root)} → link target is not tracked by Git: ({original})")
            continue
        relatives = []
        for _doc, _original, candidate in items:
            try:
                relatives.append(candidate.relative_to(repo_root).as_posix())
            except ValueError:
                relatives.append(None)
        ignored = ignored_and_untracked(repo_root, [rel for rel in relatives if rel is not None])
        for (doc, original, _candidate), rel in zip(items, relatives):
            if rel is None or ignored is None or rel in ignored:
                errors.append(f"{doc.relative_to(root)} → link target is not tracked by Git: ({original})")
    return errors


def check_doc_scopes(root: Path, index_file: str, harness_file: str) -> list[str]:
    """Validate v6 inline scope declarations on routing documents.

    A declaration is intentionally tiny and rigid so both the gate and runtime
    guards agree on one representation::

        <!-- doc-scope:start -->
        Scope: non-empty purpose and boundary, optionally continued
        <!-- doc-scope:end -->

    The managed harness entry point, project-owned index, docs router, and living
    snapshot require exactly one block. Other indexed Markdown may omit it, but
    a partial, duplicate, or malformed declaration is never treated as absent.
    Harness v9 has no external index-scope form.
    """
    required = {
        Path(index_file).as_posix(),
        "docs/README.md",
        "docs/active-context.md",
    }
    errors: list[str] = []
    for doc in index_docs(root, index_file, harness_file):
        rel = doc.relative_to(root).as_posix()
        try:
            lines = read_doc(doc).splitlines()
        except UndecodableDoc:
            errors.append(f"{rel}: cannot be decoded as UTF-8")
            continue
        visible: list[tuple[int, str]] = []
        fenced = False
        for i, line in enumerate(lines):
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
                continue
            if not fenced:
                visible.append((i, line))
        starts = [i for i, line in visible if line == DOC_SCOPE_START]
        ends = [i for i, line in visible if line == DOC_SCOPE_END]
        marker_like = [
            (i, line) for i, line in visible
            if line.strip().startswith("<!-- doc-scope:")
            and line not in {DOC_SCOPE_START, DOC_SCOPE_END}
        ]
        legacy_external = [
            (i, line) for i, line in visible
            if line.strip().startswith("<!-- doc-index-scope:")
        ]
        for number, line in legacy_external:
            errors.append(
                f"{rel}:{number + 1}: obsolete external index-scope delimiter "
                f"`{line.strip()}`; harness v{HARNESS_VERSION} requires inline scope"
            )

        if not starts and not ends and not marker_like:
            if rel in required:
                errors.append(f"{rel}: missing required doc-scope block")
            continue
        if marker_like:
            for number, line in marker_like:
                errors.append(
                    f"{rel}:{number + 1}: malformed doc-scope delimiter `{line.strip()}`"
                )
        if len(starts) != 1 or len(ends) != 1:
            errors.append(
                f"{rel}: expected exactly one `{DOC_SCOPE_START}` and one "
                f"`{DOC_SCOPE_END}` (found {len(starts)} start, {len(ends)} end)"
            )
            continue
        start, end = starts[0], ends[0]
        if start >= end:
            errors.append(f"{rel}: doc-scope delimiters are out of order")
            continue
        body = "\n".join(lines[start + 1:end]).strip()
        if not body.startswith("Scope:"):
            errors.append(f"{rel}: doc-scope content must begin with `Scope:`")
        elif not body[len("Scope:"):].strip():
            errors.append(f"{rel}: doc-scope `Scope:` text must not be empty")
    for rel in sorted(required):
        if not (root / rel).is_file():
            errors.append(f"{rel}: required doc-scope routing document does not exist")
    return errors


def is_placeholder(value: str) -> bool:
    """Whether a person typed this full-length value to stand for a key.

    It says EXAMPLE, as the key in AWS's own documentation does, or it holds five
    characters in a row that repeat or count up: `xxxxx`, `abcde`, `12345`. A key drawn
    at random holds such a run less than once in a thousand, and is then missed.
    """
    value = value.lower()
    steps = [ord(after) - ord(before) for before, after in zip(value, value[1:])]
    return "example" in value or any(
        steps[i:i + 4] in ([0] * 4, [1] * 4) for i in range(len(steps))
    )


def check_secrets(root: Path, index_file: str, harness_file: str) -> list[str]:
    """A key in a document that Git tracks, or will once it is added.

    A new document counts before its first commit, because afterwards the key is in the
    history. One that Git ignores never leaves this machine and is not read; when Git
    cannot answer, every document is. Code blocks are read like the rest of the text.
    The value is never reported: this output ends up in logs and session records.
    """
    docs = {doc.relative_to(root).as_posix(): doc
            for doc in index_docs(root, index_file, harness_file)}
    ignored = ignored_and_untracked(root, list(docs)) or set()
    errors: list[str] = []
    for rel, doc in docs.items():
        if rel in ignored:
            continue
        try:
            text = read_doc(doc)
        except UndecodableDoc:
            errors.append(f"{rel}: cannot be decoded as UTF-8")
            continue
        for kind, pattern in SECRET_FORMATS:
            for match in pattern.finditer(text):
                if not is_placeholder(match.group(1)):
                    line = text.count("\n", 0, match.start()) + 1
                    errors.append(
                        f"{rel}:{line}: {kind}; put a placeholder in its place and revoke the key"
                    )
    return errors


def find_harness_template() -> Path | None:
    configured = os.environ.get("PA2S_DOC_HARNESS_TEMPLATE") or os.environ.get("MRCALL_DOC_HARNESS_TEMPLATE")
    kit_home = os.environ.get("PA2S_HOME") or os.environ.get("MRCALL_KIT_HOME")
    candidates = [
        Path(configured) if configured else None,
        Path(kit_home) / "AGENTS.block.md" if kit_home else None,
        Path(__file__).resolve().parents[1] / "templates" / "AGENTS.block.md",
        Path(__file__).resolve().with_name("AGENTS.block.md"),
    ]
    return next((path for path in candidates if path is not None and path.is_file()), None)


def managed_block_span(data: bytes, name: bytes = b"delivery") -> tuple[int, int] | None:
    prefixes = (b"<!-- pa2s:" + name + b":", b"<!-- mrcall-ai-kit:" + name + b":")
    pairs = [(prefix + b"start -->", prefix + b"end -->") for prefix in prefixes]
    markers_to_find = tuple(prefix[:-1] for prefix in prefixes)
    if not any(marker in data for marker in markers_to_find):
        return None
    markers = []
    offset = 0
    fenced = False
    for line in data.splitlines(keepends=True):
        stripped = line.rstrip(b"\r\n")
        if stripped.lstrip().startswith((b"```", b"~~~")):
            fenced = not fenced
        if any(marker in line for marker in markers_to_find):
            if fenced or not any(stripped in pair for pair in pairs):
                raise ValueError("malformed or fenced managed block delimiter")
            markers.append((stripped, offset, offset + len(stripped)))
        offset += len(line)
    if len(markers) != 2 or tuple(marker[0] for marker in markers) not in pairs:
        raise ValueError("expected exactly one ordered managed delivery block")
    return markers[0][1], markers[1][2]


def previous_delivery_block_matches(current: bytes, target: bytes) -> bool:
    """Accept only the exact predecessor v9 blocks with current default paths."""
    digest = hashlib.sha256(current).hexdigest()
    if digest not in (PRE_REBRAND_V9_DELIVERY_SHA256, PREVIOUS_V9_DELIVERY_SHA256):
        return False
    current = current.replace(b"<!-- mrcall-ai-kit:", b"<!-- pa2s:")
    if digest == PREVIOUS_V9_DELIVERY_SHA256:
        current = current.replace(b"${MRCALL_KIT_HOME:-$HOME/.config/pa2s}",
                                  b"${PA2S_HOME:-$HOME/.config/pa2s}")
    else:
        current = current.replace(b"${PA2S_HOME:-${MRCALL_KIT_HOME:-$HOME/.config/pa2s}}",
                                  b"${PA2S_HOME:-$HOME/.config/pa2s}")
    return current == target


def check_harness_template(root: Path, harness_file: str) -> list[str]:
    errors = []
    for rel in ("CLAUDE.md", "CLAUDE.local.md", ".claude/rules/doc-harness.md"):
        if (root / rel).exists() or (root / rel).is_symlink():
            errors.append(f"{rel}: legacy or foreign instruction file remains; single-entry compatibility unresolved")
    template = find_harness_template()
    if template is None:
        return errors + [
            f"canonical AGENTS.md managed block is not installed; run `{UPDATE_COMMAND}` "
            "with the doc-harness feature selected, then restart the client"
        ]
    target = root / "AGENTS.md"
    if not target.is_file():
        return errors + ["AGENTS.md: managed instruction entry is missing"]
    expected = template.read_bytes()
    actual = target.read_bytes()
    try:
        span = managed_block_span(actual)
    except ValueError as exc:
        return errors + [f"AGENTS.md: {exc}"]
    if span is None:
        return errors + ["AGENTS.md: expected exactly one managed delivery block"]
    first, last = span
    current = actual[first:last]
    expected = expected.rstrip(b"\n")
    if current != expected and not previous_delivery_block_matches(current, expected):
        errors.append("AGENTS.md: managed delivery block differs from canonical template")
    return errors


def size_note(doc: Path, text: str) -> str:
    """`<bytes> bytes, ~<tokens> tokens` — the quantity the limits do NOT measure.

    Both size limits count lines, and a context window is billed in bytes. The
    two do not track each other: 160 lines of dense tables outweigh 400 lines of
    prose, so a file can pass the thin-index check while being the single most
    expensive thing a session loads. Reporting only lines describes the file;
    reporting bytes and tokens describes what opening it does to the session,
    which is the number any decision here actually turns on.

    Bytes come from `stat` — the number `wc -c` prints, reproducible by hand
    without opening the file, which is the same standard the line count is held
    to. Not `len(text.encode())`: `read_text` translates CRLF, so re-encoding
    would under-report a file by one byte per line. `text` is only the fallback
    for a doc that was readable a moment ago and can no longer be stat'd.

    Tokens are bytes // BYTES_PER_TOKEN, a convention recorded as such in
    docs/documentation-harness.md, printed with a `~` because it is an estimate
    and never a tokenizer result.
    """
    try:
        size = doc.stat().st_size
    except OSError:
        size = len(text.encode("utf-8"))
    return f"{size:,} bytes, ~{size // BYTES_PER_TOKEN:,} tokens"


def check_index_thin(root: Path, index_file: str, maximum: int) -> list[str]:
    index = root / index_file
    if not maximum or not index.is_file():
        return []
    try:
        text = read_doc(index)
    except UndecodableDoc as exc:
        return [undecodable_violation(exc, root)]
    count = len(text.splitlines())
    if count > maximum:
        return [
            f"{index_file} has {count} lines, {size_note(index, text)} "
            f"(thin-index limit: {maximum} lines; set `index_max_lines = 0` to disable)"
        ]
    return []


def check_doc_sizes(root: Path, index_file: str, harness_file: str, maximum: int) -> list[str]:
    """ADVISORY — name every doc that has grown past `doc_max_lines`.

    Never a gate failure. Whether a long document should be split, trimmed, or
    left alone is a judgement the operator makes with knowledge the harness does
    not have; the only thing worth automating is that nobody has to notice the
    growth by accident. So this reports and stops there.

    It deliberately reports the path, the line count, the byte size and a token
    estimate, and NOTHING else. That is what lets it cover `docs/projects/**`,
    which a session must never open at start-up: knowing `<project>/status.md` is
    900 lines and ~14,000 tokens costs a dozen tokens, while reading it to find
    out costs those fourteen thousand. The size is what makes the line
    actionable — see `size_note`.

    `docs/active-context-archive.md` is exempt — it is cold storage that grows
    forever by design, so flagging it every run would be noise, not signal.

    Defensive throughout: an advisory that raises would take the whole gate down
    with it, turning "your doc is long" into a blocked commit and a `/doc-end`
    that cannot advance its baseline. Anything it cannot measure, it skips —
    a doc that is genuinely unreadable is already the other checks' business.
    """
    if maximum <= 0:                      # 0 disables it; a negative value is invalid
        return []                         # and separately reported by read_profile
    oversized: list[tuple[int, str, str]] = []
    for doc in index_docs(root, index_file, harness_file):
        try:
            rel = doc.relative_to(root).as_posix()
        except ValueError:                # an index_file reached from outside the root
            rel = doc.as_posix()
        if rel in SIZE_EXEMPT:
            continue
        try:
            text = read_doc(doc)
        except (OSError, UndecodableDoc):
            continue
        # `count("\n")` and not `splitlines()`: the latter also breaks on form
        # feeds and unicode separators, so it can report more lines than `wc -l`.
        # The number has to be one the operator can reproduce without opening it.
        count = text.count("\n")
        if count > maximum:
            oversized.append((count, rel, size_note(doc, text)))
    return [
        f"{rel}: {count} line{'' if count == 1 else 's'}, {note} "
        f"(advisory limit: {maximum} lines)"
        for count, rel, note in sorted(oversized, key=lambda item: (-item[0], item[1]))
    ]


def check_trace_naming(root: Path) -> list[str]:
    """ADVISORY — name every work-trace file whose filename lacks a date prefix.

    Briefs and execution plans are the durable trace of a workstream; the
    `YYYY-MM-DD-` prefix is what lets them sort chronologically and answer "when
    was this decided" without git archaeology. Advisory, not a failure:
    repositories predating the convention hold undated files whose renaming is
    the operator's call, and making the filename a gate failure would require a
    `harness_version` bump plus an explicit migration. A `README.md` inside
    either directory is routing, not a trace, and is exempt.
    """
    warnings: list[str] = []
    for rel_dir in TRACE_DIRS:
        base = root / rel_dir
        if not base.exists():
            continue
        for doc in sorted(base.rglob("*.md")):
            if doc.name.lower() == "readme.md":
                continue
            if not TRACE_NAME.match(doc.name):
                warnings.append(
                    f"{doc.relative_to(root).as_posix()}: work-trace file without "
                    "a `YYYY-MM-DD-` date prefix"
                )
    return warnings


def frontmatter(text: str) -> tuple[dict[str, str], set[str]] | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    values: dict[str, str] = {}
    duplicates: set[str] = set()
    for line in lines[1:]:
        if line.strip() == "---":
            return values, duplicates
        if ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            if key in values:
                duplicates.add(key)
            values[key] = value.strip().strip("\"'")
    return None


def read_frontmatter(path: Path) -> tuple[dict[str, str], set[str]] | None:
    try:
        with path.open(encoding="utf-8") as handle:
            first = handle.readline()
            if first.strip() != "---":
                return None
            lines = [first]
            for line in handle:
                lines.append(line)
                if line.strip() == "---":
                    return frontmatter("".join(lines))
    except UnicodeDecodeError:
        raise UndecodableDoc(path) from None
    return None


def check_plan_statuses(root: Path) -> list[str]:
    plans = root / "docs" / "execution-plans"
    if not plans.exists():
        return []
    errors: list[str] = []
    for plan in sorted(plans.rglob("*.md")):
        rel = plan.relative_to(root)
        try:
            parsed = read_frontmatter(plan)
        except UndecodableDoc:
            errors.append(f"{rel}: cannot be decoded as UTF-8")
            continue
        if parsed is None:
            errors.append(f"{rel}: missing YAML frontmatter with `status`")
            continue
        metadata, duplicates = parsed
        if "status" in duplicates:
            errors.append(f"{rel}: frontmatter must contain exactly one `status`")
        elif "status" not in metadata:
            errors.append(f"{rel}: frontmatter is missing `status`")
        elif metadata["status"].lower() not in PLAN_STATUSES:
            allowed = "|".join(sorted(PLAN_STATUSES))
            errors.append(f"{rel}: invalid status `{metadata['status']}` (expected {allowed})")
    return errors


def check_session_statuses(root: Path) -> list[str]:
    """docs/sessions/*.md is the router's shared-memory blackboard: one file
    per Claude Code session, `status: open` until `/doc-end` promotes it into
    active-context.md and flips it to `closed`. Same enforcement shape as
    execution-plan status — a gate failure, not an advisory, because an
    invalid value here is a typo in a file the harness itself writes, not a
    judgment call.
    """
    sessions = root / "docs" / "sessions"
    if not sessions.exists():
        return []
    errors: list[str] = []
    for session in sorted(sessions.glob("*.md")):
        rel = session.relative_to(root)
        try:
            parsed = read_frontmatter(session)
        except UndecodableDoc:
            errors.append(f"{rel}: cannot be decoded as UTF-8")
            continue
        if parsed is None:
            errors.append(f"{rel}: missing YAML frontmatter with `status`")
            continue
        metadata, duplicates = parsed
        if "status" in duplicates:
            errors.append(f"{rel}: frontmatter must contain exactly one `status`")
        elif "status" not in metadata:
            errors.append(f"{rel}: frontmatter is missing `status`")
        elif metadata["status"].lower() not in SESSION_STATUSES:
            allowed = "|".join(sorted(SESSION_STATUSES))
            errors.append(f"{rel}: invalid status `{metadata['status']}` (expected {allowed})")
    return errors


def check_open_sessions(root: Path) -> list[str]:
    """ADVISORY — count docs/sessions/*.md still `status: open`.

    An open file mid-session is normal, not drift; only a stale one — its
    owning session long dead — is worth attention, and this check has no way
    to tell the two apart (no PID, no lock, just a transcript mtime that means
    nothing for a session left idle rather than closed). So it counts and
    stops: judging which open files are actually stale is `/router sweep`'s
    job, with the transcript timestamps this check does not have.
    """
    sessions = root / "docs" / "sessions"
    if not sessions.exists():
        return []
    open_files: list[str] = []
    for session in sorted(sessions.glob("*.md")):
        try:
            parsed = read_frontmatter(session)
        except UndecodableDoc:
            continue
        metadata = parsed[0] if parsed else {}
        if metadata.get("status", "").lower() == "open":
            open_files.append(session.relative_to(root).as_posix())
    return [f"{rel}: session still open" for rel in open_files]


VALID_ISSUE_STATUSES = {"open", "fixed", "unknown"}


def check_unstated_issues(root: Path) -> list[str]:
    """ADVISORY — name every docs/known-issues/*.md with no usable `status:`.

    `doc-start` counts open issues from this frontmatter, so a file without it
    is invisible to the count rather than merely untidy. It stays advisory and
    not a gate failure on purpose: the directory predates the field in every
    repository that has one, and a log of real incidents must not become a
    reason the gate refuses to run. README.md is the index, not an incident.
    """
    issues = root / "docs" / "known-issues"
    if not issues.exists():
        return []
    warnings: list[str] = []
    for issue in sorted(issues.glob("*.md")):
        if issue.name.lower() == "readme.md":
            continue
        try:
            parsed = read_frontmatter(issue)
        except UndecodableDoc:
            continue
        metadata = parsed[0] if parsed else {}
        status = str(metadata.get("status", "")).lower()
        if not status:
            warnings.append(f"{issue.relative_to(root).as_posix()}: no `status:` frontmatter")
        elif parsed and "status" in parsed[1]:
            warnings.append(f"{issue.relative_to(root).as_posix()}: duplicate `status:` frontmatter")
        elif status not in VALID_ISSUE_STATUSES:
            warnings.append(
                f"{issue.relative_to(root).as_posix()}: status `{status}` is not "
                f"one of {', '.join(sorted(VALID_ISSUE_STATUSES))}"
            )
    return warnings


def run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def check_protocol_release(root: Path) -> tuple[list[str], list[str]]:
    """Kit-self invariant: the enforced protocol equals the released protocol.

    Only the kit checkout carries `shared/scripts/doc-check.py` at its root, so
    this is silent in every other repository. The installed checkout — the one
    the machine's `${PA2S_HOME:-~/.config/pa2s}/doc-check.py`
    resolves into — is enforced on every branch and detached HEAD, because
    symlinks expose its working tree machine-wide the moment it changes; any
    other checkout (linked worktree, clone, copy-mode install) is enforced
    only on `main`, the release source, so development worktrees legitimately
    precede a release. Ahead of the newest tag is a violation unless
    `CHANGELOG.md` carries a `## vN.x.y` heading — the state doc-end Phase 5
    stages before the release command runs — which downgrades to an advisory;
    behind the newest tag is always a violation. Highest semver among local
    tags wins; the gate never fetches, so every message names the staleness
    caveat.
    """
    gate = root / "shared" / "scripts" / "doc-check.py"
    if not gate.is_file():
        return [], []
    match = re.search(
        r"^HARNESS_VERSION = (\d+)$",
        gate.read_text(encoding="utf-8", errors="replace"),
        re.M,
    )
    if not match:
        return [], []
    protocol = int(match.group(1))
    kit_home = Path(os.environ.get("PA2S_HOME") or os.environ.get("MRCALL_KIT_HOME") or (Path.home() / ".config" / "pa2s"))
    installed = kit_home / "doc-check.py"
    try:
        installed_checkout = installed.exists() and installed.resolve().is_relative_to(root.resolve())
    except OSError:
        installed_checkout = False
    branch = run_git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if not installed_checkout and branch != "main":
        return [], []
    versions = []
    for name in run_git(root, "tag", "--list").stdout.split():
        parsed = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", name)
        if parsed:
            versions.append((tuple(int(part) for part in parsed.groups()), name))
    if not versions:
        return [], [
            f"HARNESS_VERSION {protocol} but no release tag is visible: the protocol/release "
            "invariant cannot be verified (fresh or shallow clone? run `git fetch --tags`)"
        ]
    newest_version, newest_tag = max(versions)
    major = newest_version[0]
    required = RELEASE_PROTOCOLS.get(major)
    stale = " If local tags are stale, run `git fetch --tags`."
    if required is None:
        return [f"Unknown protocol for {newest_tag}. Run pa2s update, restart and retry doc-start.{stale}"], []
    if required > protocol:
        return [
            f"HARNESS_VERSION {protocol} is behind the newest release tag {newest_tag}: this "
            "checkout enforces a protocol older than its own release — restore the released "
            f"protocol with an ordinary commit (revert the downgrade).{stale}"
        ], []
    changelog = root / "CHANGELOG.md"
    if changelog.is_file():
        heading = re.search(
            r"^## v(\d+)\.\d+\.\d+(?: |$)",
            changelog.read_text(encoding="utf-8", errors="replace"),
            re.M,
        )
        if heading and int(heading.group(1)) > major:
            pending = int(heading.group(1))
            if pending == major + 1 and RELEASE_PROTOCOLS.get(pending) == protocol:
                return [], [
                    f"PA²S v{pending} release pending for protocol v{protocol}: "
                    f"complete the release (doc-end Phase 5 retries it).{stale}"
                ]
            return [
                f"PA²S v{pending} cannot follow {newest_tag} with HARNESS_VERSION {protocol}. "
                f"Check the release sequence and protocol in docs/documentation-harness.md and retry doc-end.{stale}"
            ], []
    if required == protocol:
        return [], []
    return [
        f"HARNESS_VERSION {protocol} is ahead of the newest release tag {newest_tag}: unreleased "
        "protocol — cut the release via doc-end Phase 5, or revert the bump." + stale
    ], []


def check_baseline(root: Path) -> list[str]:
    context = root / "docs" / "active-context.md"
    if not context.is_file():
        return []
    try:
        parsed = read_frontmatter(context)
    except UndecodableDoc as exc:
        return [undecodable_violation(exc, root)]
    metadata = parsed[0] if parsed else {}
    baseline = metadata.get("doc_baseline_commit", "")
    if parsed and "doc_baseline_commit" in parsed[1]:
        return ["docs/active-context.md: duplicate frontmatter `doc_baseline_commit`"]
    if not baseline:
        return ["docs/active-context.md: missing frontmatter `doc_baseline_commit`"]
    if run_git(root, "rev-parse", "--is-inside-work-tree").returncode:
        return ["cannot validate doc baseline: repo is not a Git worktree"]
    if run_git(root, "cat-file", "-e", f"{baseline}^{{commit}}").returncode:
        return [f"docs/active-context.md: baseline commit `{baseline}` does not exist"]
    if run_git(root, "merge-base", "--is-ancestor", baseline, "HEAD").returncode:
        return [f"docs/active-context.md: baseline `{baseline}` is not an ancestor of HEAD"]
    return []


def check_living_context(root: Path) -> list[str]:
    """`docs/active-context.md` is a snapshot, so its only `##` sections are the
    canonical three. Any other one is the append-only-changelog drift the living
    context must never accumulate; the pruned narrative belongs in
    `docs/active-context-archive.md`, which this check deliberately ignores.

    Headings are the objective half of the shape contract. Narrative prose and
    "too long for what it says" need judgment and stay with the semantic critic.
    """
    context = root / "docs" / "active-context.md"
    if not context.is_file():
        return []
    try:
        text = read_doc(context)
    except UndecodableDoc as exc:
        return [undecodable_violation(exc, root)]
    errors: list[str] = []
    fenced = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith("```") or line.startswith("~~~"):
            fenced = not fenced          # a `## ...` inside a code fence is content, not a heading
            continue
        if fenced or not line.startswith("## "):
            continue
        title = line[3:].strip()
        if title.lower() not in CONTEXT_SECTIONS:
            errors.append(
                f"docs/active-context.md:{number}: section `{title}` is not one of "
                "`State now` / `Unresolved` / `Next` — current material belongs folded "
                "into one of those, historical material in docs/active-context-archive.md"
            )
    return errors


def sub_repo_index(root: Path, name: str) -> Path | None:
    """A sub-repo's index file, honouring its own profile when it has one.

    Most sub-repos have no `docs/.doc-profile` at all, which is exactly why this
    advisory is enforced from the meta-repo: `AGENTS.md` is the v6 fallback.
    """
    base = root / name
    if not base.is_dir():
        return None
    index_name = "AGENTS.md"
    try:
        profile = read_doc(base / "docs" / ".doc-profile")
    except (OSError, UndecodableDoc):
        profile = ""
    for raw in profile.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line.startswith("index_file") and "=" in line:
            candidate = line.split("=", 1)[1].strip()
            if candidate:
                index_name = candidate
    idx = base / index_name
    return idx if idx.is_file() else None


def check_orientation_heads(root: Path, index_file: str) -> list[str]:
    """ADVISORY — name every sub-repo index whose head is not marked.

    Defensive throughout, like the other advisories: it must never take the gate
    down. A sub-repo whose index is missing or unreadable is skipped in silence,
    because that is INVENTORY DRIFT's finding to report and saying it twice in
    two different vocabularies helps nobody.
    """
    missing: list[str] = []
    try:
        names = sorted(canonical_repo_dirs(root, index_file) - {"docs"})
    except (OSError, UndecodableDoc):
        return []
    for name in names:
        idx = sub_repo_index(root, name)
        if idx is None:
            continue
        try:
            text = read_doc(idx)
        except (OSError, UndecodableDoc):
            continue
        if ORIENTATION_MARKER in text:
            continue
        missing.append(
            f"{idx.relative_to(root)}: no orientation head — a session must read "
            f"the whole index to learn the stack, the entry points and the build "
            f"command (close the head with `{ORIENTATION_MARKER}`)"
        )
    return missing


def check_inventory(root: Path, index_file: str, ignore: set[str]) -> list[str]:
    errors: list[str] = []
    try:
        canonical = canonical_repo_dirs(root, index_file)
    except UndecodableDoc as exc:
        return [undecodable_violation(exc, root)]
    if not canonical:
        return [f"meta mode requires a non-empty `## Services` table in {index_file}"]
    on_disk = {d.name for d in root.iterdir() if is_independent_repo(d) and d.name not in ignore}
    for repo in sorted(on_disk - canonical):
        errors.append(
            f"repo `{repo}/` is checked out under the repo root but is MISSING from "
            f"{index_file}'s `## Services` table (add it, or list it in inventory_ignore)"
        )
    for name in sorted(canonical):
        if not (root / name).exists():
            errors.append(
                f"{index_file} `## Services` lists `{name}/` but that directory does not exist (stale row)"
            )
    return errors


def check_no_dup_index(root: Path, index_file: str) -> list[str]:
    """README.md / docs/README.md must not carry a repo-inventory TABLE."""
    errors: list[str] = []
    try:
        repos = canonical_repo_dirs(root, index_file) - {"docs"}
    except UndecodableDoc as exc:
        return [undecodable_violation(exc, root)]
    if not repos:
        return errors
    for rel in ("README.md", "docs/README.md"):
        doc = root / rel
        if not doc.exists():
            continue
        block: list[str] = []

        def flush(block: list[str]) -> None:
            joined = "\n".join(block)
            hits = {r for r in repos if re.search(rf"\b{re.escape(r)}\b", joined)}
            if len(hits) >= 3:
                errors.append(
                    f"{rel}: a markdown table lists {len(hits)} repos "
                    f"({', '.join(sorted(hits))}) — the repo inventory belongs ONLY in "
                    f"{index_file}; replace with a pointer"
                )

        try:
            text = read_doc(doc)
        except UndecodableDoc as exc:
            errors.append(undecodable_violation(exc, root))
            continue
        for ln in text.splitlines():
            if ln.lstrip().startswith("|"):
                block.append(ln)
            elif block:
                flush(block)
                block = []
        if block:
            flush(block)
    return errors


MEMORY_SLICE_TIMEOUT = 5  # seconds; a slow `recall` becomes an advisory, never a startup failure.


def check_memory_startup(root: Path) -> tuple[dict | None, list[str]]:
    """Call the installed `recall` entry point for the startup slice.

    Returns `(member, advisories)`. `member` is the parsed JSON object to
    merge into startup facts under "memory", or `None` when the memory
    feature is not installed, the repository has no store, or the call
    failed. A failure (nonzero exit, malformed output, or a timeout) is
    reported only as an advisory: this never fails the mechanical gate.

    The slice's own `"health"` list (`memory.slices.startup_health`), when
    present, is moved here into the second, advisory half of the return and
    never left in `member`: a session already reads every advisory this
    function returns unchanged (`doc-start`), so there is exactly one place
    a health warning is shown, not two. A `member` left with nothing else in
    it once `"health"` is removed (no store yet, nothing else to say) comes
    back as `None` instead of an empty object — the healthy, no-store case
    then adds no key to the startup facts at all, same as before this
    health check existed.
    """
    kit_home = os.environ.get("PA2S_HOME") or os.environ.get("MRCALL_KIT_HOME", str(Path.home() / ".config" / "pa2s"))
    entry = Path(kit_home) / "recall"
    if not entry.exists():
        return None, []
    try:
        timeout = float(os.environ.get("PA2S_MEMORY_SLICE_TIMEOUT") or os.environ.get("MRCALL_KIT_MEMORY_SLICE_TIMEOUT", MEMORY_SLICE_TIMEOUT))
    except ValueError:
        timeout = MEMORY_SLICE_TIMEOUT
    try:
        # `recall`'s global flags (--project, --json) are declared on its top
        # parser, not on each subcommand, so they must precede the subcommand
        # name: `recall --project ROOT --json slice startup`, not the reverse.
        result = subprocess.run(
            ["python3", str(entry), "--project", str(root), "--json", "slice", "startup"],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None, [f"memory: `recall slice startup` did not finish within {timeout}s"]
    except OSError as exc:
        return None, [f"memory: `recall slice startup` could not run: {exc}"]
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else f"exit {result.returncode}"
        if result.returncode == 2:
            detail += (
                f"; installed recall may be older than this checker; run `{UPDATE_COMMAND}` "
                "with the memory feature selected, then restart the client"
            )
        return None, [f"memory: `recall slice startup` failed: {detail}"]
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, ["memory: `recall slice startup` did not return JSON"]
    if value is None:
        return None, []
    if not isinstance(value, dict):
        return None, ["memory: `recall slice startup` returned an unexpected shape"]
    health = value.pop("health", None)
    advisories = [str(item) for item in health] if isinstance(health, list) else []
    return (value or None), advisories


def startup_facts(root: Path, prof: dict[str, str]) -> dict:
    context = root / "docs/active-context.md"
    try:
        parsed = read_frontmatter(context) if context.is_file() else None
    except UndecodableDoc:
        parsed = None
    baseline = (parsed[0] if parsed else {}).get("doc_baseline_commit", "")
    valid = bool(baseline) and not check_baseline(root)
    drift = None
    git_errors = []
    if valid:
        result = run_git(root, "rev-list", "--count", "--full-history", f"{baseline}..HEAD", "--", ".", ":(exclude)docs/**", f":(exclude){prof['index_file']}")
        if result.returncode:
            git_errors.append(result.stderr.strip())
        else:
            drift = int(result.stdout.strip())
    state = run_git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    changes = []
    records = iter(state.stdout.split("\0"))
    for entry in records:
        if not entry:
            continue
        item = {"status": entry[:2], "path": entry[3:]}
        if "R" in entry[:2] or "C" in entry[:2]:
            item["from"] = next(records, "")
        changes.append(item)
    for result in (state,):
        if result.returncode:
            git_errors.append(result.stderr.strip())
    plans = []
    for path in sorted((root / "docs/execution-plans").rglob("*.md")):
        try:
            parsed = read_frontmatter(path)
        except UndecodableDoc:
            parsed = None
        status = (parsed[0] if parsed else {}).get("status", "unknown").lower()
        if not parsed or "status" in parsed[1] or status not in PLAN_STATUSES:
            status = "unknown"
        if status not in {"failed", "completed", "superseded"}:
            plans.append({"path": path.relative_to(root).as_posix(), "status": status})
    issues = []
    for path in sorted((root / "docs/known-issues").glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        try:
            parsed = read_frontmatter(path)
        except UndecodableDoc:
            parsed = None
        status = (parsed[0] if parsed else {}).get("status", "unknown").lower()
        if not parsed or "status" in parsed[1]:
            status = "unknown"
        if status != "fixed":
            issues.append({"path": path.relative_to(root).as_posix(), "status": status if status in VALID_ISSUE_STATUSES else "unknown"})
    return {
        "baseline": {"commit": baseline or None, "valid": valid, "content_drift_commits": drift},
        "working_tree": {"dirty": bool(changes), "staged": sum(c["status"][0] not in " ?" for c in changes), "unstaged": sum(c["status"][1] not in " ?" for c in changes), "untracked": sum(c["status"] == "??" for c in changes)},
        "open_plans": plans, "open_issues": issues,
        "git_errors": git_errors,
    }


def main() -> int:
    # What follows `--` is the command of a focused check, never a flag of this one.
    argv, command = sys.argv[1:], None
    if "--" in argv:
        argv, command = argv[:argv.index("--")], argv[argv.index("--") + 1:]
    ap = argparse.ArgumentParser(description="Documentation integrity gate (PA²S).", add_help=False,
                                 epilog="Each completion action takes its own flags: --completion ACTION --help.")
    ap.add_argument("-h", "--help", action="store_true", help="show this help")
    ap.add_argument("--repo", help="repo root (default: git toplevel, else cwd)")
    ap.add_argument("--startup", action="store_true", help="include compact startup facts")
    ap.add_argument("--json", action="store_true", help="emit structured diagnostics")
    ap.add_argument("--completion", choices=("init", "attest", "snapshot", "mechanical", "focused", "result", "check", "recover", "finalize"), help="explicit mutating-task evidence action; never required by startup alone")
    ap.add_argument("--task", help="worktree-local completion task ID")
    ap.add_argument("--input", help="JSON input or actual review envelope, in place of the action's own flags")
    ap.add_argument("--context-id", help="caller attestation identifying currently available lead context")
    ap.add_argument("--phase", choices=("pre-review",), help="check all obligations except final-review")
    args, rest = ap.parse_known_args(argv)
    if args.help and not args.completion:
        ap.print_help()
        return 0
    if not args.completion and (rest or command is not None):
        ap.error("unrecognized arguments: " + " ".join(rest or ["--"]))
    if args.completion:
        if args.startup:
            ap.error("--startup and --completion are separate operations")
        import importlib.util
        helper = Path(__file__).resolve().with_name("doc-evidence.py")
        if not helper.is_file():
            reason = (
                f"completion helper is not installed: {helper}; run `{UPDATE_COMMAND}` "
                "with the doc-harness feature selected, then restart the client"
            )
            if args.json:
                print(json.dumps({"action": args.completion, "passed": False, "reasons": [reason]}))
            else:
                print(f"doc-check: COMPLETION REFUSED: {reason}")
            return 1
        spec = importlib.util.spec_from_file_location("doc_evidence", helper)
        evidence = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(evidence)
        return evidence.main(args, sys.modules[__name__], rest, command)

    root = repo_root(args.repo)
    prof, profile_errors, _ = read_profile(root)
    index_file = prof["index_file"]
    harness_file = prof["index_file"]
    meta = prof["mode"].lower() == "meta"
    ignore = {s.strip() for s in prof["inventory_ignore"].split(",") if s.strip()}

    try:
        index_max_lines = int(prof["index_max_lines"])
    except ValueError:
        index_max_lines = 0
    try:
        doc_max_lines = int(prof["doc_max_lines"])
    except ValueError:
        doc_max_lines = 0
    groups = [
        ("PROFILE", profile_errors),
        ("DEAD LINKS", check_dead_links(root, index_file, harness_file)),
        ("DOC SCOPE", check_doc_scopes(root, index_file, harness_file)),
        ("SECRETS", check_secrets(root, index_file, harness_file)),
        ("HARNESS TEMPLATE", check_harness_template(root, harness_file)),
        ("THIN INDEX", check_index_thin(root, index_file, index_max_lines)),
        ("PLAN STATUS", check_plan_statuses(root)),
        ("SESSION STATUS", check_session_statuses(root)),
        ("BASELINE", check_baseline(root)),
        ("LIVING CONTEXT", check_living_context(root)),
    ]
    protocol_errors, protocol_advisories = check_protocol_release(root)
    groups.append(("PROTOCOL RELEASE", protocol_errors))
    if meta:
        groups.append(("INVENTORY DRIFT", check_inventory(root, index_file, ignore)))
        groups.append(("DUPLICATE INDEX", check_no_dup_index(root, index_file)))

    # Advisories, deliberately outside `groups`: they must never change the exit code.
    oversized = check_doc_sizes(root, index_file, harness_file, doc_max_lines)
    undated = check_trace_naming(root)
    open_sessions = check_open_sessions(root)
    unstated_issues = check_unstated_issues(root)
    unoriented = check_orientation_heads(root, index_file) if meta else []

    memory_member, memory_advisory = check_memory_startup(root) if args.startup else (None, [])
    facts = startup_facts(root, prof) if args.startup else {}
    if memory_member is not None:
        facts["memory"] = memory_member
    if facts.get("git_errors"):
        groups.append(("STARTUP GIT", facts["git_errors"]))
    seen_undecodable: set[str] = set()
    for _, errors in groups:
        kept = []
        for error in errors:
            if error.endswith(": cannot be decoded as UTF-8"):
                if error in seen_undecodable:
                    continue
                seen_undecodable.add(error)
            kept.append(error)
        errors[:] = kept
    failed = [(name, errs) for name, errs in groups if errs]
    if args.json or args.startup:
        result = {
            "harness_version": HARNESS_VERSION,
            "profile_version": prof.get("harness_version"),
            "mode": prof["mode"],
            "indexed_docs": len(index_docs(root, index_file, harness_file)),
            "mechanical_gate": "failed" if failed else "clean",
            "violations": {name: errors for name, errors in failed},
            "advisories": {name: warnings for name, warnings in (("oversized", oversized), ("undated_traces", undated), ("open_sessions", open_sessions), ("unstated_issues", unstated_issues), ("unoriented_indexes", unoriented), ("protocol_release", protocol_advisories), ("memory", memory_advisory)) if warnings},
            **facts,
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        else:
            print(f"doc-check: MECHANICAL GATE {result['mechanical_gate'].upper()} — harness v{HARNESS_VERSION}; {result['indexed_docs']} docs indexed")
            for key, value in result.items():
                if key not in {"harness_version", "indexed_docs", "mechanical_gate"}:
                    print(f"{key}: {json.dumps(value, ensure_ascii=False)}")
        return 1 if failed else 0
    if not failed:
        print(
            f"doc-check: MECHANICAL GATE CLEAN — {root.name} "
            f"({'meta' if meta else 'leaf'} mode, harness v{HARNESS_VERSION})"
        )
    else:
        print("doc-check: MECHANICAL GATE FAILED")
        print("violations:")
        for name, errs in failed:
            print(f"  [{name}]")
            for e in errs:
                print(f"    - {e}")
    if oversized:
        print(f"advisory — {len(oversized)} oversized doc(s), NOT a gate failure:")
        for warning in oversized:
            print(f"    - {warning}")
    if undated:
        print(f"advisory — {len(undated)} undated work-trace file(s), NOT a gate failure:")
        for warning in undated:
            print(f"    - {warning}")
    if open_sessions:
        print(f"advisory — {len(open_sessions)} open session file(s), NOT a gate failure:")
        for warning in open_sessions:
            print(f"    - {warning}")
    if unstated_issues:
        print(
            f"advisory — {len(unstated_issues)} known issue(s) without a usable "
            "`status:`, NOT a gate failure:"
        )
        for warning in unstated_issues:
            print(f"    - {warning}")
    if unoriented:
        print(
            f"advisory — {len(unoriented)} sub-repo index(es) without an "
            f"orientation head, NOT a gate failure:"
        )
        for warning in unoriented:
            print(f"    - {warning}")
    if protocol_advisories:
        print("advisory — protocol/release invariant, NOT a gate failure:")
        for warning in protocol_advisories:
            print(f"    - {warning}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
