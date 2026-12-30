#!/usr/bin/env python3
"""Initialize a local Git project or manage an explicit AGENTS-only v9 migration."""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

SCRIPT = Path(__file__).resolve()
CHECKER_PATH = SCRIPT.with_name("doc-check.py")
CHECK = None
if CHECKER_PATH.is_file():
    SPEC = importlib.util.spec_from_file_location("doc_check", CHECKER_PATH)
    CHECK = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(CHECK)
UPDATE_COMMAND = "curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh"
UPDATE_HINT = f"run `{UPDATE_COMMAND}` with the doc-harness feature selected, then restart the client"
OWNED = ("AGENTS.md", "CLAUDE.md", "docs/.doc-profile")
LEGACY_V9_DELIVERY_SHA256 = "63f2c7519ba56b5b5a5e467d01db4ddb650e32ccfae9d3044cb1097380683d34"
SCOPES = {"explanation", "development", "documentation", "brief", "review", "fastpath", "startup"}
LIMIT = "Compatibility is a finite observed configuration policy plus caller attestation; artifact hashes do not authenticate runtime behavior. Whole-lifecycle bypass remains possible."
NEXT_ACTION = {
    "operation": "resolve-target-layout",
    "instruction": "Resolve the reported target layout or setup conflict within the authorized upgrade. Preserve customized/foreign files; ask only when ownership or intended content is ambiguous. Do not inspect or edit PA²S source or client configuration during a downstream task.",
}


class Refusal(Exception):
    pass


class AdoptionRequired(Refusal):
    def __init__(self, source):
        self.source = source
        super().__init__("customized or foreign CLAUDE.md preserved; propose preservation of project instructions and request exact-file adoption consent")


class MechanicalRefusal(Refusal):
    def __init__(self, validation):
        self.validation = validation
        super().__init__("staged v9 mechanical validation failed; repair the reported target documentation, then retry: " + json.dumps(validation.get("violations", {}), ensure_ascii=False))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_path(path):
    for item in (path, *path.parents):
        if item.is_symlink():
            raise Refusal(f"symlink path refused: {item}")
    if path.exists() and not path.is_file():
        raise Refusal(f"file collision: {path}")


def snapshot(path):
    safe_path(path)
    if not path.exists():
        return None
    data = path.read_bytes()
    return {"base64": base64.b64encode(data).decode("ascii"), "mode": stat.S_IMODE(path.stat().st_mode), "sha256": digest(data)}


def encoded(data, mode=0o644):
    return {"base64": base64.b64encode(data).decode("ascii"), "mode": mode, "sha256": digest(data)}


def gitdir(root):
    result = CHECK.run_git(root, "rev-parse", "--absolute-git-dir")
    if result.returncode:
        raise Refusal("a Git worktree with an existing commit is required")
    if CHECK.run_git(root, "rev-parse", "--verify", "HEAD").returncode:
        raise Refusal("a Git worktree with an existing commit is required")
    top = CHECK.run_git(root, "rev-parse", "--show-toplevel")
    if top.returncode or Path(top.stdout.strip()).resolve() != root:
        raise Refusal("--repo must name the Git worktree root")
    return str(Path(result.stdout.strip()).resolve())


def empty_project(root):
    redirects = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                 "GIT_CEILING_DIRECTORIES", "GIT_IMPLICIT_WORK_TREE", "GIT_SHALLOW_FILE"}
    active = sorted(redirects.intersection(os.environ))
    if active:
        raise Refusal(f"unset {' '.join(active)} and retry init from a normal shell")
    if not str(root).isprintable() or not root.is_dir() or any(root.iterdir()):
        raise Refusal("init needs an empty directory with a printable path and no hidden files. "
                      "Use doc-create at a committed repository root or retry init in an empty directory.")
    for parent in root.parents:
        marker = parent / ".git"
        try:
            if stat.S_ISDIR(marker.lstat().st_mode) and not any(marker.iterdir()):
                continue  # Git ignores an empty folder of this name, which a client's sandbox can leave behind.
        except FileNotFoundError:
            continue
        except PermissionError:
            pass
        raise Refusal(f"inside an existing Git project at {parent}. Retry init outside it.")
    probe = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True)
    if probe.returncode == 0:
        raise Refusal("inside a Git repository. Retry init outside it.")
    if probe.returncode != 128:
        raise Refusal(f"Git discovery failed. Check git --version and retry init: {probe.stderr.decode(errors='replace')}")
    return root.stat()


def initialize(root, args, result):
    if any(v is not None for v in (args.mode, args.transaction, args.adopt_claude_sha256, args.compatibility)) or args.allow_unverified:
        raise Refusal("init is separate from migration. Retry with --repo and optional --name TITLE --yes.")
    before = empty_project(root)
    name = args.name
    if args.yes != (name is not None):
        raise Refusal("supply both --name TITLE and --yes after approval, or omit both to request approval")
    if not args.yes:
        if args.json or not (sys.stdin.isatty() and sys.stdout.isatty()):
            result.update(state="awaiting-authorization", default_name=root.name,
                          next_action={"operation": "request-git-init", "approval_required": True,
                                       "instruction": "Ask for the project name and approval to initialize local main and commit README.md. Only after approval retry init with --name TITLE --yes."})
            return
        print(f"No Git repository found in {root}.")
        name = input(f"Repository name [{root.name}]: ") or root.name
    if not name.isprintable() or name.strip() in {"", ".", ".."} or "/" in name or "\\" in name:
        raise Refusal("retry init with a nonempty printable project name, not a path")
    name = name.strip()
    if not args.yes:
        answer = input(f"Initialize local Git on main and commit README.md for {name}? [Y/n] ")
        if answer.strip().lower() not in {"", "y", "yes"}:
            result.update(state="cancelled")
            return
    if root.resolve(strict=True) != root or not os.path.samestat(before, empty_project(root)):
        raise Refusal("directory changed during confirmation. Check the target and retry init.")

    def git(*command):
        proc = subprocess.run(["git", *command], cwd=root, capture_output=True, encoding="utf-8")
        if proc.returncode:
            raise Refusal(f"git {command[0]} failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
        return proc.stdout

    readme = root / "README.md"
    title = f"# {name}\n"
    metadata = root / ".git"
    metadata.mkdir()
    result.update(state="incomplete", next_action={
        "operation": "inspect-git-state",
        "instruction": "Preserve the partial setup. Inspect .git and git status. Correct the reported problem. "
                       "On unborn main, verify README.md, run git add -- README.md and "
                       "git commit -m 'Initial commit' --only -- README.md, then retry doc-create. "
                       "If HEAD exists, verify it before continuing without another commit."
    })
    git("init", "--initial-branch=main")
    if (Path(git("rev-parse", "--show-toplevel").rstrip("\n")) != root
            or git("symbolic-ref", "HEAD") != "refs/heads/main\n" or git("for-each-ref")
            or set(root.iterdir()) != {metadata}):
        raise Refusal("Git did not initialize an empty main worktree at the requested path")
    with readme.open("x", encoding="utf-8") as file:
        file.write(title)
    git("add", "--", "README.md")
    git("commit", "-m", "Initial commit", "--only", "--", "README.md")
    head = git("rev-parse", "--verify", "HEAD").strip()
    if (gitdir(root) != str(metadata) or git("symbolic-ref", "HEAD") != "refs/heads/main\n"
            or git("rev-list", "--parents", "HEAD").splitlines() != [head]
            or git("ls-tree", "-r", "--name-only", "HEAD") != "README.md\n"
            or readme.is_symlink() or git("show", "HEAD:README.md") != title
            or readme.read_text(encoding="utf-8") != title):
        raise Refusal("the initial commit or README.md differs from the approved setup")
    result.update(state="initialized", ready=True, name=name, head=head,
                  next_action={"operation": "doc-create", "instruction": "Continue doc-create at this repository root using HEAD as the baseline."})


def instruction_files(root):
    candidates = {Path.home() / ".claude/CLAUDE.md", root / "CLAUDE.local.md"}
    for parent in root.parents:
        candidates.update((parent / "CLAUDE.md", parent / "CLAUDE.local.md"))
    result = []
    for path in sorted(candidates):
        if path.exists() or path.is_symlink():
            if not path.is_file():
                raise Refusal(f"unreadable instruction file: {path}")
            result.append({"path": str(path), "sha256": digest(path.read_bytes())})
    return result


def compatibility(root, filename, observed, allow_unverified=False):
    if allow_unverified:
        return {"sha256": None, "clients": [], "required_scopes": [],
                "status": "operator-authorized-unverified",
                "limit": "Compatibility verification explicitly deferred by operator; no runtime compatibility is claimed. " + LIMIT}
    if not filename:
        return {"sha256": None, "clients": [], "required_scopes": [],
                "status": "not-evaluated",
                "limit": "Layout migration does not evaluate client runtime compatibility. " + LIMIT}
    path = Path(filename)
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("repo") != str(root):
        raise Refusal("compatibility evidence schema or repository binding does not match")
    if data.get("instruction_files") != observed:
        raise Refusal("compatibility instruction_files differ from current ancestor/local/user observations")
    # Additive inventory: old measured reports retain their bounded contract.
    # New collector reports bind additions/removals as well as existing bytes.
    if "environment_files" in data:
        spec = importlib.util.spec_from_file_location("doc_compat_inventory", SCRIPT.with_name("doc-compat.py"))
        collector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(collector)
        try:
            current_environment = collector.environment_files(root)
        except collector.Refusal as exc:
            raise Refusal(str(exc)) from exc
        if data["environment_files"] != current_environment:
            raise Refusal("compatibility environment_files differ from current target/ancestor/user/config observations")
    requested = data.get("required_scopes", ["startup", "documentation"])
    if not isinstance(requested, list) or not requested or any(s not in SCOPES for s in requested):
        raise Refusal("invalid compatibility required_scopes")
    required = set(requested) | {"startup", "documentation"}
    clients = data.get("clients")
    if not isinstance(clients, list) or not clients:
        raise Refusal("compatibility requires evidence for every intended client")
    outcomes = []
    for client in clients:
        if not isinstance(client, dict):
            raise Refusal("each compatibility client must be an object")
        identity = (client.get("client"), client.get("version"), client.get("mode"))
        if identity in {("codex", "0.160.1", "native-app-server"), ("opencode", "1.18.34", "run-explicit-dir")} and "environment_files" not in data:
            raise Refusal("current client versions require extended environment_files evidence, or explicit operator --allow-unverified authorization")
        config = client.get("configuration")
        if identity in {("codex", "0.160.0", "native-app-server"), ("codex", "0.160.1", "native-app-server")}:
            allowed = SCOPES
            expected = {"ambient": "tested"}
        elif identity in {("opencode", "1.18.32", "run-explicit-dir"), ("opencode", "1.18.34", "run-explicit-dir")}:
            allowed = SCOPES - {"development", "fastpath"}
            expected = {"ambient": "tested", "explicit_dir": True}
        elif client.get("client") == "claude":
            raise Refusal("Claude 2.1.280 print migration unsupported: observed startup/closure failed under ambient guard/router; ancestor CLAUDE and ancestor/same-directory CLAUDE.local suppress default AGENTS; combined instruction setting is loading-only tested; DISABLE_TELEMETRY=1 lost AGENTS. User CLAUDE presence alone does not establish suppression.")
        else:
            raise Refusal(f"unsupported or untested client/version/mode: {identity}")
        scopes = client.get("scopes")
        if config != expected or client.get("instruction_loading") != "observed" or client.get("lifecycle") != "pass":
            raise Refusal(f"missing or failing measured configuration evidence: {identity}")
        if not isinstance(scopes, list) or any(s not in allowed for s in scopes) or not required <= set(scopes):
            raise Refusal(f"unsupported or missing required scopes for {identity}; supported scopes: {', '.join(sorted(allowed))}; other paths are untested")
        evidence = client.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise Refusal(f"missing result artifacts for {identity}")
        for item in evidence:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise Refusal("each evidence reference must contain an absolute path and sha256")
            artifact = Path(item["path"])
            if not artifact.is_absolute() or not artifact.is_file() or digest(artifact.read_bytes()) != item.get("sha256"):
                raise Refusal(f"missing or changed compatibility result artifact: {artifact}")
        outcomes.append({"client": identity[0], "version": identity[1], "mode": identity[2], "scopes": sorted(set(scopes)), "untested_scopes": sorted(SCOPES - allowed)})
    return {"sha256": digest(path.read_bytes()), "clients": outcomes, "required_scopes": sorted(required), "limit": LIMIT}


def profile_bytes(root, mode):
    path = root / "docs/.doc-profile"
    safe_path(path)
    if not path.exists():
        if mode is None:
            raise Refusal("fresh bootstrap requires --mode leaf|meta and prepared scoped AGENTS/docs routing files")
        return None, f"harness_version = 9\nschema_version = 1\nmode = {mode}\nindex_file = AGENTS.md\n".encode()
    source = path.read_bytes()
    values = {}
    for line in source.decode("utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or key in values:
            raise Refusal("malformed, duplicate, or unknown profile key")
        values[key] = value
    version = values.get("harness_version")
    try:
        newer = int(version) > 9
    except (TypeError, ValueError):
        newer = False
    if newer:
        raise Refusal(f"docs harness version {version} is newer than installed version 9; {UPDATE_HINT}")
    if set(values) - CHECK.KNOWN_PROFILE_KEYS:
        raise Refusal("malformed, duplicate, or unknown profile key")
    if version not in {"6", "7", "8", "9"}:
        raise Refusal("only exact known v6/v7/v8 layouts or v9 reapplication are supported")
    if values.get("index_file") != "AGENTS.md" or (version != "9" and values.get("harness_file") != "CLAUDE.md"):
        raise Refusal("unsupported legacy ownership collision; expected project AGENTS.md and managed CLAUDE.md")
    if values.get("mode") not in {"leaf", "meta"} or (mode and mode != values["mode"]):
        raise Refusal("--mode must agree with the existing valid profile mode")
    if version == "9":
        if "harness_file" in values:
            raise Refusal("v9 profile must not contain harness_file")
        return 9, source
    lines = []
    for line in source.splitlines(keepends=True):
        key = line.split(b"=", 1)[0].strip()
        if key == b"harness_file":
            continue
        if key == b"harness_version":
            ending = b"\r\n" if line.endswith(b"\r\n") else b"\n" if line.endswith(b"\n") else b""
            line = b"harness_version = 9" + ending
        lines.append(line)
    return int(version), b"".join(lines)


def proposed(root, mode, adopt_claude_sha256=None):
    for rel in OWNED:
        safe_path(root / rel)
    for rel in ("docs/README.md", "docs/active-context.md"):
        safe_path(root / rel)
        if not (root / rel).is_file():
            raise Refusal(f"prepare required scoped routing document before bootstrap: {rel}")
    for path in (root / "docs").rglob("*"):
        if path.is_symlink():
            raise Refusal(f"symlink documentation path refused: {path}")
    for rel in ("CLAUDE.local.md", ".claude/rules/doc-harness.md"):
        if (root / rel).exists() or (root / rel).is_symlink():
            raise Refusal(f"foreign or obsolete instruction collision preserved: {rel}")
    version, profile = profile_bytes(root, mode)
    template = CHECK.find_harness_template()
    if template is None:
        raise Refusal(f"canonical AGENTS.block.md is not installed; {UPDATE_HINT}")
    legacy = template.parent / "legacy"
    before = {rel: snapshot(root / rel) for rel in OWNED}
    if adopt_claude_sha256 is not None:
        if before["CLAUDE.md"] is None or before["CLAUDE.md"]["sha256"] != adopt_claude_sha256:
            raise Refusal("CLAUDE.md adoption hash is absent or stale; read the current file and renew the preservation proposal and consent")
    if before["AGENTS.md"] is None:
        raise Refusal("prepare project AGENTS.md with its scope before bootstrap")
    agents = (root / "AGENTS.md").read_bytes()
    if version in {6, 7, 8}:
        known = list((legacy / f"v{version}").glob("CLAUDE*.md"))
        if before["CLAUDE.md"] is None:
            raise Refusal("legacy CLAUDE.md is missing; resolve the incomplete legacy layout")
        if not adopt_claude_sha256 and not any((root / "CLAUDE.md").read_bytes() == p.read_bytes() for p in known):
            raise AdoptionRequired(before["CLAUDE.md"])
    elif before["CLAUDE.md"] is not None:
        if not adopt_claude_sha256:
            raise AdoptionRequired(before["CLAUDE.md"])
    old = CHECK.managed_block_span(agents, b"codex-agents")
    if old:
        legacy_block = legacy / "codex-agents.block.md"
        if not legacy_block.is_file() or agents[old[0]:old[1]] != legacy_block.read_bytes().rstrip(b"\n"):
            raise Refusal("customized legacy Codex block preserved")
        agents = agents[:old[0]] + agents[old[1]:]
    span = CHECK.managed_block_span(agents)
    block = template.read_bytes()
    if span:
        first, last = span
        current = agents[first:last]
        target = block.rstrip(b"\n")
        if current != target:
            previous = current
            if digest(current) == LEGACY_V9_DELIVERY_SHA256:
                previous = current.replace(b"$HOME/.config/mrcall-ai-kit}", b"$HOME/.config/pa2s}")
            compatible = getattr(CHECK, "previous_delivery_block_matches", None)
            if version != 9 or (previous != target and not (compatible and compatible(previous, target))):
                raise Refusal("customized or stale managed delivery block preserved")
            agents = agents[:first] + target + agents[last:]
    else:
        agents = block + b"\n" + agents
    after = {"AGENTS.md": encoded(agents, before["AGENTS.md"]["mode"]), "CLAUDE.md": None,
             "docs/.doc-profile": encoded(profile, before["docs/.doc-profile"]["mode"] if before["docs/.doc-profile"] else 0o644)}
    changes = [{"path": rel, "before": before[rel], "after": after[rel]} for rel in OWNED if before[rel] != after[rel]]
    return version, changes


def publication_preflight(root, changes):
    for change in changes:
        path = root / change["path"]
        parent = path.parent
        if not os.access(parent, os.W_OK | os.X_OK, effective_ids=True):
            raise Refusal(f"publication requires write and search access to directory: {parent}")
        if os.statvfs(parent).f_flag & os.ST_RDONLY:
            raise Refusal(f"publication requires a writable filesystem: {parent}")
        directory = parent.stat()
        if directory.st_mode & stat.S_ISVTX and path.exists() and os.geteuid() not in {0, directory.st_uid, path.stat().st_uid}:
            raise Refusal(f"publication cannot replace another owner's file in sticky directory: {path}")


def validate_stage(root, changes, git_directory):
    # A sibling root keeps external relative links in their real workspace.
    try:
        temporary = tempfile.TemporaryDirectory(prefix=".doc-migrate-stage-", dir=root.parent)
    except OSError as exc:
        raise Refusal(f"cannot create migration staging beside {root}: {exc}") from exc
    with temporary as temp:
        stage = Path(temp)
        # The checker reads project trees only for link existence and meta
        # inventory. Reference those trees instead of copying application data,
        # dependencies, nested repositories and their Git object databases.
        for entry in root.iterdir():
            if entry.name == ".git":
                continue
            target = stage / entry.name
            if entry.name == "docs":
                shutil.copytree(entry, target, copy_function=os.symlink)
            elif entry.name in OWNED:
                shutil.copy2(entry, target)
            elif entry.is_symlink():
                target.symlink_to(os.readlink(entry), target_is_directory=entry.is_dir())
            else:
                target.symlink_to(entry, target_is_directory=entry.is_dir())
        profile = stage / "docs/.doc-profile"
        if profile.is_symlink():
            profile.unlink()
            shutil.copy2(root / "docs/.doc-profile", profile)
        (stage / ".git").write_text(f"gitdir: {git_directory}\n")
        for change in changes:
            path = stage / change["path"]
            if change["after"] is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(base64.b64decode(change["after"]["base64"]))
        env = dict(os.environ, PA2S_DOC_HARNESS_TEMPLATE=str(CHECK.find_harness_template()))
        result = subprocess.run([sys.executable, str(SCRIPT.with_name("doc-check.py")), "--repo", str(stage), "--json"], capture_output=True, text=True, env=env)
        try:
            validation = json.loads(result.stdout)
        except ValueError:
            raise Refusal(f"staged checker failed: {result.stdout.strip()} {result.stderr.strip()}")
        # References back through the original name or a symlink must not
        # validate a retired file against its still-present live preimage.
        postimage_errors = []
        for doc in CHECK.index_docs(stage, "AGENTS.md", ""):
            original_base = (root / doc.relative_to(stage)).parent
            for match in CHECK.MD_LINK.finditer(CHECK.strip_code(doc.read_text(encoding="utf-8"))):
                target = match.group(1).strip()
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                target = target.split("#", 1)[0].strip()
                if not target:
                    continue
                resolved = (original_base / target).resolve()
                if resolved.is_relative_to(root) and not (stage / resolved.relative_to(root)).exists():
                    postimage_errors.append(f"{doc.relative_to(stage)} → dead staged link: ({match.group(1)})")
        if postimage_errors:
            validation.setdefault("violations", {}).setdefault("DEAD LINKS", []).extend(postimage_errors)
            validation["mechanical_gate"] = "failed"
        if result.returncode or postimage_errors:
            raise MechanicalRefusal(validation)
        return validation


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path, data, mode, temporary=None):
    safe_path(path)
    if temporary is None:
        fd, temporary = tempfile.mkstemp(prefix=".doc-migrate-", dir=path.parent)
    else:
        safe_path(temporary)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            if os.environ.get("PA2S_DOC_MIGRATE_TEST_CRASH_DURING") == path.name:
                handle.write(data[:max(1, len(data) // 2)])
                handle.flush()
                os.fsync(handle.fileno())
                os._exit(87)
            handle.write(data)
            os.fchmod(handle.fileno(), mode)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def publish(path, state, temporary=None):
    if state is None:
        safe_path(path)
        path.unlink(missing_ok=True)
        sync_dir(path.parent)
    else:
        atomic_write(path, base64.b64decode(state["base64"]), state["mode"], temporary)


def manifest_write(transaction, manifest):
    atomic_write(transaction / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode(), 0o600)


def transaction_path(root, git_directory, value):
    if not value:
        raise Refusal("apply and rollback require --transaction outside the repository or under its worktree Git directory")
    path = Path(value).absolute()
    for item in (path, *path.parents):
        if item.is_symlink():
            raise Refusal(f"symlink transaction path refused: {item}")
    path = path.resolve()
    if path == Path(git_directory) or path == root or (path.is_relative_to(root) and not path.is_relative_to(Path(git_directory))):
        raise Refusal("transaction must be outside repository content or below its worktree Git directory")
    if not path.parent.is_dir():
        raise Refusal("transaction parent must already exist")
    return path


def rollback(root, transaction, git_directory):
    safe_path(transaction / "manifest.json")
    manifest = json.loads((transaction / "manifest.json").read_text())
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1 or manifest.get("repo") != str(root) or manifest.get("git_dir") != git_directory:
        raise Refusal("transaction schema/repository/worktree mismatch")
    paths = []
    for change in manifest["changes"]:
        rel = change["path"]
        if rel not in OWNED or rel in paths:
            raise Refusal("invalid transaction path")
        paths.append(rel)
        temporary = Path(change.get("temporary", ""))
        if temporary.parent != Path(rel).parent or not temporary.name.startswith(".doc-migrate-") or len(temporary.name) != len(".doc-migrate-") + 32:
            raise Refusal("invalid transaction temporary path")
        if any(c not in "0123456789abcdef" for c in temporary.name[len(".doc-migrate-"):]):
            raise Refusal("invalid transaction temporary name")
        safe_path(root / temporary)
        for key in ("before", "after"):
            value = change[key]
            if value is not None:
                data = base64.b64decode(value["base64"], validate=True)
                if digest(data) != value["sha256"] or not isinstance(value["mode"], int) or not 0 <= value["mode"] <= 0o7777:
                    raise Refusal("invalid transaction snapshot")
        try:
            current = snapshot(root / rel)
        except OSError:
            continue
        if current not in (change["before"], change["after"]):
            raise Refusal(f"rollback refuses unrelated post-transaction edit: {rel}")
    failures = []
    restored = []
    manifest["state"] = "rolling_back"
    try:
        manifest_write(transaction, manifest)
    except OSError as exc:
        failures.append(f"transaction journal: {exc}")
    for change in reversed(manifest["changes"]):
        path = root / change["path"]
        temporary = root / change["temporary"]
        try:
            current = snapshot(path)
            if current not in (change["before"], change["after"]):
                raise Refusal(f"rollback refuses unrelated post-transaction edit: {change['path']}")
            if temporary.exists():
                temporary.unlink()
                sync_dir(temporary.parent)
            if current != change["before"]:
                publish(path, change["before"], temporary)
            restored.append(change["path"])
        except (OSError, Refusal) as exc:
            failures.append(f"{change['path']}: {exc}")
    manifest["state"] = "rollback_incomplete" if failures else "rolled_back"
    manifest["rollback_errors"] = failures.copy()
    try:
        manifest_write(transaction, manifest)
    except OSError as exc:
        failures.append(f"transaction journal: {exc}")
    if failures:
        raise Refusal("rollback incomplete; recoverable paths restored: " + ", ".join(restored) + "; remaining failures: " + "; ".join(failures))
    return {"state": "rolled_back", "transaction": str(transaction), "restored": paths}


def apply(root, transaction, git_directory, changes, compat, adoption=None):
    if not changes:
        return {"state": "unchanged", "changes": []}
    if transaction.exists():
        raise Refusal("transaction already exists; inspect its manifest or explicitly roll back")
    publication_preflight(root, changes)
    for change in changes:
        if snapshot(root / change["path"]) != change["before"]:
            raise Refusal(f"file changed during preflight: {change['path']}")
    for change in changes:
        change["temporary"] = str(Path(change["path"]).with_name(".doc-migrate-" + uuid.uuid4().hex))
        if (root / change["temporary"]).exists():
            raise Refusal("temporary path collision")
    transaction.mkdir(mode=0o700)
    manifest = {"schema_version": 1, "repo": str(root), "git_dir": git_directory, "state": "prepared", "compatibility": compat, "changes": changes, "completed_steps": [], "created_directories": []}
    if adoption:
        manifest["claude_adoption"] = adoption
    manifest_write(transaction, manifest)
    try:
        for change in changes:
            if snapshot(root / change["path"]) != change["before"]:
                raise Refusal(f"file changed during migration: {change['path']}")
            publish(root / change["path"], change["after"], root / change["temporary"])
            manifest["completed_steps"].append(change["path"])
            manifest["state"] = "applying"
            manifest_write(transaction, manifest)
            if os.environ.get("PA2S_DOC_MIGRATE_TEST_CRASH_AFTER") == change["path"]:
                os._exit(86)
            if os.environ.get("PA2S_DOC_MIGRATE_TEST_FAIL_AFTER") == change["path"]:
                raise Refusal("injected migration write failure")
        manifest["state"] = "applied"
        manifest_write(transaction, manifest)
    except Exception as original:
        try:
            rollback(root, transaction, git_directory)
        except Exception as recovery:
            raise Refusal(f"migration failed: {original}; recovery failed: {recovery}") from original
        raise
    return {"state": "applied", "transaction": str(transaction), "changes": [c["path"] for c in changes]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "init --repo PATH prompts in an operator terminal for a name and permission "
        "to create local main and commit README.md in an empty independent directory. "
        "init --repo PATH --json only checks eligibility and requests authorization (exit 1). "
        "After confirmation use init --repo PATH --name TITLE --yes, then continue doc-create. "
        "Migration rollback leaves Git and README.md intact. "
        "inspect and dry-run never write repository content or save transactions. "
        "Client compatibility reports are optional; without a report compatibility is not evaluated. "
        "Fresh bootstrap requires prepared scoped AGENTS.md, docs/README.md, and "
        "docs/active-context.md plus --mode. Existing v6/v7/v8 profiles preserve mode "
        "and optional settings. An exact old-path v9 block upgrades in place without rewriting the profile. "
        "apply requires a new external (or worktree Gitdir) "
        "transaction directory and publishes the v9 profile last. rollback restores "
        "exact bytes/modes, skips unchanged files, and refuses later edits. Publication "
        "requires writable/searchable parent directories; rollback attempts all recoverable "
        "paths and reports any remaining I/O failures. Compatibility schema 1 requires "
        "repo realpath, instruction_files [{path,sha256}], optional required_scopes "
        "(default startup+documentation), and clients [{client,version,mode,scopes," 
        "instruction_loading:'observed',lifecycle:'pass',configuration,evidence:[{path,sha256}]}]. "
        "When a report is supplied, every declared client must cover startup+documentation and required_scopes. --allow-unverified retains explicit legacy deferral behavior. Observed report policy: "
        "Codex 0.160.0 native-app-server configuration {ambient:'tested'}; "
        "OpenCode 1.18.32 run-explicit-dir {ambient:'tested',explicit_dir:true}, "
        "development/fastpath untested. Claude 2.1.280 print startup/closure unsupported; "
        "combined-setting loading alone is insufficient. Current Codex 0.160.1 and OpenCode 1.18.34 identities are accepted with extended environment evidence; native verification is pending. " + LIMIT))
    parser.add_argument("action", choices=("init", "inspect", "dry-run", "apply", "rollback"))
    parser.add_argument("--repo", required=True)
    parser.add_argument("--name", help="approved README title for init with --yes")
    parser.add_argument("--yes", action="store_true", help="confirm local Git initialization and the first README.md commit with --name")
    parser.add_argument("--mode", choices=("leaf", "meta"))
    evidence_options = parser.add_mutually_exclusive_group()
    evidence_options.add_argument("--compatibility", help="optional schema 1 scoped compatibility evidence; supplied reports must validate")
    evidence_options.add_argument("--allow-unverified", action="store_true", help="legacy explicit compatibility deferral; ordinary migration needs neither flag nor report")
    parser.add_argument("--transaction", help="new saved transaction directory outside repository content")
    parser.add_argument("--adopt-claude-sha256", help="exact CLAUDE.md hash explicitly approved for retirement after project-rule reconciliation; original bytes/mode are retained in the transaction")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    root = Path(args.repo).absolute()
    result = {"action": args.action, "repo": str(root), "ready": False, "reasons": [], "limit": LIMIT}
    if args.action == "init":
        del result["limit"]
    phase = "layout"
    try:
        if CHECK is None:
            raise Refusal(f"documentation checker is not installed: {CHECKER_PATH}; {UPDATE_HINT}")
        # A saved transaction's rollback validates its own manifest and
        # preimages; it only needs the checker's Git repository lookup.
        if args.action != "rollback" and getattr(CHECK, "HARNESS_VERSION", None) != 9:
            raise Refusal(f"installed documentation checker is incompatible with the v9 migration helper; {UPDATE_HINT}")
        if args.action == "init" and not args.repo:
            raise Refusal("retry init with --repo pointing to an empty directory")
        for item in (root, *root.parents):
            if item.is_symlink():
                raise Refusal(f"symlink repository path refused: {item}")
        root = root.resolve()
        result["repo"] = str(root)
        if args.action != "init":
            if args.name is not None or args.yes:
                raise Refusal("--name and --yes apply only to init")
            directory = gitdir(root)
        if args.action == "init":
            initialize(root, args, result)
        elif args.action == "rollback":
            result.update(rollback(root, transaction_path(root, directory, args.transaction), directory))
            result["ready"] = True
        else:
            observed = instruction_files(root)
            result["instruction_files"] = observed
            result["existing_paths"] = [rel for rel in OWNED if (root / rel).exists() or (root / rel).is_symlink()]
            version, changes = proposed(root, args.mode, args.adopt_claude_sha256)
            adoption = None
            if args.adopt_claude_sha256:
                adoption = {"path": "CLAUDE.md", "sha256": args.adopt_claude_sha256,
                            "authorization": "caller-attested-exact-file-consent",
                            "limit": "The caller must obtain consent for the preservation proposal; this CLI does not authenticate operator approval or semantic reconciliation."}
                result["claude_adoption"] = adoption
            result["from_version"] = version
            result["to_version"] = 9
            result["changes"] = [c["path"] for c in changes]
            phase = "compatibility"
            compat = compatibility(root, args.compatibility, observed, args.allow_unverified)
            result["compatibility"] = compat
            phase = "layout"
            publication_preflight(root, changes)
            result["mechanical_validation"] = validate_stage(root, changes, directory)
            result["ready"] = True
            if args.action == "apply":
                result.update(apply(root, transaction_path(root, directory, args.transaction), directory, changes, compat, adoption))
    except (EOFError, KeyboardInterrupt):
        if args.action != "init":
            raise
        result.setdefault("state", "cancelled")
        result["reasons"].append("initialization interrupted")
    except (Refusal, ValueError, OSError, KeyError, TypeError) as exc:
        result["ready"] = False
        result["reasons"].append(str(exc))
        if isinstance(exc, AdoptionRequired):
            result["state"] = "awaiting-authorization"
            result["next_action"] = {
                "operation": "request-claude-adoption",
                "approval_required": True,
                "path": "CLAUDE.md",
                "sha256": exc.source["sha256"],
                "instruction": "Read CLAUDE.md and AGENTS.md fully. Present a concrete mapping preserving project rules outside the managed AGENTS block and retiring obsolete harness prose. Ask the operator to authorize that exact proposal; remain pending and resume after consent, do not conclude the task as refused. After consent reconcile project prose, then use --adopt-claude-sha256 with this hash consistently for inspect, dry-run and apply. Retain the transaction containing the original CLAUDE bytes/mode. Project-prose repairs have a separate recovery boundary. Changed source requires renewed consent. Do not manually delete or replace CLAUDE.md."
            }
        elif isinstance(exc, MechanicalRefusal):
            result["mechanical_validation"] = exc.validation
            result["next_action"] = {
                "operation": "repair-target-documentation",
                "instruction": "Within the authorized migration, reconcile target documentation links, valid statuses and inventory with actual content; retry inspect/dry-run/apply. Preserve project meaning and historical text. Do not modify PA²S or client configuration."
            }
        elif phase == "compatibility":
            result["next_action"] = {
                "operation": "review-supplied-compatibility",
                "instruction": "The explicitly supplied compatibility report failed validation. Correct or recollect its actual evidence; never fabricate results or silently fall back to migration without the requested report. Do not inspect or edit PA²S source or client configuration."
            }
        elif args.action == "init":
            result.setdefault("state", "refused")
        elif args.action != "rollback":
            result["next_action"] = NEXT_ACTION
    if args.json:
        print(json.dumps(result, sort_keys=True))
    elif args.action == "init":
        print(f"doc-migrate: {result['state'].replace('-', ' ')}")
        if result["ready"]:
            print(f"Created main at {result['head']} with README.md.")
        for reason in result["reasons"]:
            print(reason)
        if "next_action" in result:
            print(result["next_action"]["instruction"])
    else:
        status = 'READY' if result['ready'] else 'AWAITING AUTHORIZATION' if result.get('state') == 'awaiting-authorization' else 'REFUSED'
        print(f"doc-migrate: {args.action.upper()} {status}")
        for key, value in result.items():
            if key not in {"action", "ready"}:
                print(f"{key}: {json.dumps(value, ensure_ascii=False)}")
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
