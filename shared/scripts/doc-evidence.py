"""Content-bound completion records for doc-check.py; judgments remain attestations."""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile

LIMIT = "This CLI checks evidence coverage, hashes, and freshness. Lead context availability and reviewer judgments are attestations, not authenticated proof. A host can still skip this entire gate."
ORIENTATION = {"AGENTS.md", "docs/README.md", "docs/active-context.md", "docs/.doc-profile"}
BASELINE_KEYS = {b"doc_baseline_commit", b"doc_baseline_date"}
REINSTALL_MEMORY = (
    "run `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh` "
    "with the memory feature selected, then restart the client"
)


class Refusal(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Refusal(message)


def hashed(data):
    return hashlib.sha256(data).hexdigest()


def packed(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def git(root, *args):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True)
    require(result.returncode == 0, result.stderr.decode(errors="replace").strip() or "Git command failed")
    return result.stdout


def committed_head(root):
    result = subprocess.run(["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=root, capture_output=True)
    require(result.returncode == 0, "completion requires an existing committed HEAD and ancestor base; unborn repositories cannot initialize or finalize evidence")
    return result.stdout.decode().strip()


def identity(root, task):
    require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", task or "")), "--task must be a simple nonempty task ID")
    require(Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() == root, "--repo must be the worktree root")
    directory = str(Path(git(root, "rev-parse", "--absolute-git-dir").decode().strip()).resolve())
    return {"repo": str(root), "git_dir": directory, "task_id": task}


def no_symlinks(path):
    for part in (path, *path.parents):
        require(not part.is_symlink(), f"symlink evidence path refused: {part}")


def record_path(binding):
    path = Path(binding["git_dir"]) / "doc-completion" / (binding["task_id"] + ".json")
    no_symlinks(path)
    return path


@contextlib.contextmanager
def task_mutation_lock(binding):
    path = record_path(binding).with_suffix(".lock")
    no_symlinks(path)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refusal("task mutation already in progress; retry this action after it finishes") from exc
        yield
    finally:
        os.close(descriptor)


def write_bytes(path, data, mode=0o600):
    no_symlinks(path)
    fd, temporary = tempfile.mkstemp(prefix=".doc-completion-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            os.fchmod(handle.fileno(), mode)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def evidence_directory(binding):
    """Where the checker stores the envelopes it builds, and a caller may keep raw reports."""
    path = record_path(binding).with_suffix("")
    no_symlinks(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def save(record):
    path = record_path(record["binding"])
    path.parent.mkdir(mode=0o700, exist_ok=True)
    write_bytes(path, packed(record) + b"\n")


def load(binding):
    path = record_path(binding)
    require(path.is_file(), "no record for this task; initialize only an authorized mutating task")
    record = json.loads(path.read_text())
    require(isinstance(record, dict), "record must be a JSON object")
    require(record.get("schema_version") == 1 and record.get("binding") == binding, "record schema/task/repository/worktree mismatch")
    require(isinstance(record.get("config"), dict) and isinstance(record.get("attestations"), dict) and isinstance(record.get("results"), dict), "invalid record structure")
    require(record.get("scope_digest") == hashed(packed({"binding": binding, "config": record["config"]})), "record scope/configuration binding changed")
    return record


def relative(value, allow_root=False):
    require(isinstance(value, str) and bool(value), "paths must be nonempty repository-relative strings")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts and ".git" not in path.parts, f"path leaves repository content: {value}")
    result = path.as_posix()
    require(allow_root or result != ".", "a file path is required")
    return result


def paths(values, allow_root=False):
    require(isinstance(values, list), "expected a path list")
    return sorted({relative(value, allow_root) for value in values})


def file_digest(path):
    require(path.is_file(), f"required artifact does not exist: {path}")
    return hashed(path.read_bytes())


def workflows(config, checker):
    supplied = config["workflows"]
    require(isinstance(supplied, dict) and set(supplied) == {"doc_start", "doc_end", "doc_critic"}, "workflows must name doc_start, doc_end, and doc_critic")
    template = checker.find_harness_template()
    require(template is not None, "canonical managed block is unavailable")
    selected = {**supplied, "checker": str(Path(checker.__file__).resolve()), "completion": str(Path(__file__).resolve()), "managed_block": str(template.resolve())}
    result = {}
    for key, value in selected.items():
        path = Path(value)
        require(path.is_absolute(), f"workflow {key} must be an absolute path")
        result[key] = {"path": str(path.resolve()), "sha256": file_digest(path)}
    return result


def metadata(data, replacements=None, normalize=()):
    lines = data.splitlines(keepends=True)
    require(bool(lines) and lines[0].strip() == b"---", "finalization requires existing YAML frontmatter")
    found = set()
    closed = False
    output = [lines[0]]
    keys = set(normalize) | set(replacements or {})
    for number, line in enumerate(lines[1:], 1):
        if line.strip() == b"---":
            output.extend(lines[number:])
            closed = True
            break
        key, colon, value = line.partition(b":")
        name = key.strip()
        if colon and name in keys:
            require(name not in found, f"duplicate finalization field: {name.decode()}")
            found.add(name)
            ending = b"\r\n" if line.endswith(b"\r\n") else b"\n" if line.endswith(b"\n") else b""
            replacement = b"<metadata>" if name in normalize else replacements[name]
            line = key + b": " + replacement + ending
        output.append(line)
    require(closed and found == keys, "finalization fields must already exist exactly once before review")
    return b"".join(output)


def metadata_values(data, keys):
    result = {}
    require(data.splitlines() and data.splitlines()[0].strip() == b"---", "concurrent metadata structure changed")
    closed = False
    for line in data.splitlines(keepends=True)[1:]:
        if line.strip() == b"---":
            closed = True
            break
        key, colon, value = line.partition(b":")
        if colon and key.strip() in keys:
            require(key.strip() not in result, "concurrent duplicate metadata field")
            result[key.strip()] = value.rstrip(b"\r\n")
    require(closed and set(result) == keys, "concurrent metadata structure changed")
    return result


def restore_metadata(current, original, published, keys):
    old = metadata_values(original, keys)
    expected = metadata_values(published, keys)
    actual = metadata_values(current, keys)
    require(actual == expected or actual == old, "concurrent metadata ownership conflict")
    if actual == old:
        return current
    result = []
    in_header = True
    for number, line in enumerate(current.splitlines(keepends=True)):
        if number and line.strip() == b"---":
            in_header = False
        key, colon, value = line.partition(b":")
        if in_header and colon and key.strip() in keys:
            ending = b"\r\n" if line.endswith(b"\r\n") else b"\n" if line.endswith(b"\n") else b""
            line = key + b":" + old[key.strip()] + ending
        result.append(line)
    return b"".join(result)


def normalized_content(record, rel, data):
    if rel == "docs/active-context.md":
        return metadata(data, normalize=BASELINE_KEYS)
    transition = record["config"].get("plan_transition")
    if transition and rel == transition["path"]:
        return metadata(data, normalize={b"status"})
    return data


def working_file(root, rel, record, normalized=False):
    path = root / rel
    for parent in path.parents:
        if parent == root:
            break
        require(not parent.is_symlink(), f"cannot bind content under symlink directory: {rel}")
    if path.is_symlink():
        try:
            target = path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise Refusal(f"cannot bind symlink target: {rel}: {exc}") from exc
        require(target.is_file(), f"cannot bind non-file symlink target: {rel}")
        data = target.read_bytes()
        if normalized:
            data = normalized_content(record, rel, data)
        return {"kind": "symlink", "sha256": hashed(os.fsencode(os.readlink(path))),
                "target": {"path": str(target), "sha256": hashed(data), "mode": stat.S_IMODE(target.stat().st_mode)}}
    if not path.exists():
        return None
    require(path.is_file(), f"cannot bind directory/submodule as file content: {rel}")
    data = path.read_bytes()
    if normalized:
        data = normalized_content(record, rel, data)
    return {"kind": "file", "sha256": hashed(data), "mode": stat.S_IMODE(path.stat().st_mode)}


def names(data):
    return {os.fsdecode(value) for value in data.split(b"\0") if value}


def snapshot(record, checker, normalized=False):
    root = Path(record["binding"]["repo"])
    config = record["config"]
    head = committed_head(root)
    require(subprocess.run(["git", "merge-base", "--is-ancestor", config["base"], head], cwd=root, capture_output=True).returncode == 0, "task base is no longer an ancestor of HEAD")
    committed = names(git(root, "diff", "--no-renames", "--name-only", "-z", config["base"], head, "--"))
    dirty = names(git(root, "diff", "--no-renames", "--name-only", "-z", "--"))
    staged = names(git(root, "diff", "--cached", "--no-renames", "--name-only", "-z", "--"))
    untracked = names(git(root, "ls-files", "--others", "--exclude-standard", "-z"))
    tracked = names(git(root, "ls-files", "--cached", "-z"))
    changed = committed | dirty | staged | untracked
    scope = config["scope"]
    relevant = {rel for rel in tracked | untracked if any(part == "." or rel == part or rel.startswith(part + "/") for part in scope)}
    relevant |= changed | ORIENTATION | set(record.get("impact", {}).get("affected_docs", []))
    reviews = config.get("reviews", {})
    relevant |= set([reviews["brief"], reviews["plan"], *reviews["milestones"].values()]) if reviews else set()
    transition = config.get("plan_transition")
    if transition:
        relevant.add(transition["path"])
    working = {rel: working_file(root, rel, record, normalized) for rel in sorted(relevant)}
    if normalized:
        exempt = {"docs/active-context.md"} | ({transition["path"]} if transition else set())
        changed -= exempt
        untracked -= exempt
    return {"binding": record["binding"], "scope_digest": record["scope_digest"], "head": head, "base": config["base"],
            "workflows": workflows(config, checker), "index_content": hashed(git(root, "ls-files", "--stage", "-z")),
            "working": working, "changed_paths": sorted(changed), "untracked_paths": sorted(untracked),
            "reviewed_docs": record.get("impact", {}).get("affected_docs", []), "doc_impact": record.get("impact", {}).get("doc_impact"),
            "approved_versions": {key: {"artifact": value["artifact"], "source": value["source"], "scope_digest": value["scope_digest"]}
                                  for key, value in sorted(record["results"].items()) if "artifact" in value}}


def snapshot_digest(value):
    return hashed(packed(value))


def evidence_digest(record):
    return hashed(packed({"impact": record.get("impact"),
                          "attestations": {key: value for key, value in record["attestations"].items() if key != "startup"},
                          "results": {key: value for key, value in record["results"].items() if key != "final-review"}}))


def startup_digest(record, checker, documents):
    root = Path(record["binding"]["repo"])
    return hashed(packed({"binding": record["binding"], "workflows": workflows(record["config"], checker),
                         "documents": {rel: working_file(root, rel, record) for rel in documents}}))


def required(record):
    result = ["startup", "impact"]
    kind = record["config"]["kind"]
    if kind in {"development", "fastpath"}:
        result.append("focused")
    if kind != "fastpath" or record.get("impact", {}).get("doc_impact") is not False:
        result += ["reconciliation", "mechanical", "critic"]
    if kind == "development":
        result += ["brief-review", "plan-review"]
        result += ["milestone-review:" + key for key in record["config"]["reviews"]["milestones"]]
        result.append("final-review")
    return result


def init(binding, data, checker):
    require(isinstance(data, dict), "init requires a JSON object")
    require(data.get("kind") in {"documentation", "development", "fastpath"}, "only authorized documentation/development/fastpath mutations may create records")
    scope = paths(data.get("scope"), True)
    require(bool(scope), "task scope must not be empty")
    root = Path(binding["repo"])
    committed_head(root)
    base = git(root, "rev-parse", "--verify", str(data.get("base", "")) + "^{commit}").decode().strip()
    require(subprocess.run(["git", "merge-base", "--is-ancestor", base, "HEAD"], cwd=root, capture_output=True).returncode == 0, "base must be an existing ancestor of HEAD")
    config = {"kind": data["kind"], "scope": scope, "base": base, "workflows": data.get("workflows")}
    transition = data.get("plan_transition")
    if transition:
        require(transition.get("from") == "active" and transition.get("to") == "completed", "only a predeclared active -> completed plan transition is supported")
        config["plan_transition"] = {"path": relative(transition["path"]), "from": "active", "to": "completed"}
    if data["kind"] == "development":
        reviews = data.get("reviews", {})
        require(isinstance(reviews.get("milestones"), dict) and bool(reviews["milestones"]), "development requires explicit brief, plan, and milestone review artifacts")
        config["reviews"] = {"brief": relative(reviews.get("brief")), "plan": relative(reviews.get("plan")), "milestones": {key: relative(value) for key, value in sorted(reviews["milestones"].items())}}
    record = {"schema_version": 1, "binding": binding, "config": config, "scope_digest": hashed(packed({"binding": binding, "config": config})),
              "workflow_hashes": workflows(config, checker), "attestations": {}, "results": {}, "limit": LIMIT}
    path = record_path(binding)
    if path.exists():
        old = load(binding)
        require(old["config"] == config, "task already exists with a different immutable scope/configuration; use a new task ID")
        return old
    record["initial_snapshot"] = snapshot(record, checker)
    save(record)
    return record


def store_command(record, *args):
    """The installed `recall` for this project, or None where memory is not installed."""
    entry = Path(os.environ.get("PA2S_HOME") or os.environ.get("MRCALL_KIT_HOME", str(Path.home() / ".config/pa2s"))) / "recall"
    return [sys.executable, str(entry), "--project", record["binding"]["repo"], *args] if entry.exists() else None


def ask_store(record, *args):
    argv = store_command(record, "--json", *args)
    if argv is None:
        return None
    result = subprocess.run(argv, capture_output=True, text=True)
    require(result.returncode != 2, f"{argv[1]} is older than this checker; {REINSTALL_MEMORY}")
    require(result.returncode == 0, "the session memory could not be read: " + (result.stderr.strip() or f"exit {result.returncode}"))
    return json.loads(result.stdout)


def known_session(data):
    if data.get("session"):
        return data["session"]
    # A client started from another client's shell carries both variables, and neither says which is asking.
    found = [os.environ[name] for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID") if os.environ.get(name)]
    require(len(found) < 2, "the environment names two sessions; pass --session with this one's ID")
    return found[0] if found else None


def message_decisions(record, data):
    """Every open message of this session with where it went; earlier decisions of the task stand unless replaced."""
    supplied = data.get("messages", [])
    require(isinstance(supplied, list) and all(isinstance(item, dict) for item in supplied), "messages must be a list of decisions")
    opened = ask_store(record, "open", "--existing")
    if opened is None:
        require(not supplied, "this project has no session memory, so no message can be settled")
        return {"coverage": "no session memory", "decisions": []}
    if isinstance(opened, dict):
        require(not supplied, f"no message can be settled here, where the session memory cannot be written: {opened['unavailable']}")
        return {"coverage": f"the session memory cannot be written here, so no message was settled: {opened['unavailable']}", "decisions": []}
    previous = record["attestations"].get("reconciliation", {}).get("messages", {}).get("decisions", [])
    decisions = {item["reference"]: item for item in previous}
    root = Path(record["binding"]["repo"])
    for item in supplied:
        reference, decision = item.get("reference"), item.get("decision")
        require(isinstance(reference, str) and bool(reference), "each message decision needs its reference")
        require(decision in {"settled", "nothing-durable", "left-open"}, f"{reference}: decide settled, nothing-durable or left-open")
        value = {"reference": reference, "decision": decision}
        if decision == "settled":
            value["to"] = item.get("to")
        if decision == "left-open":
            require(isinstance(item.get("reason"), str) and bool(item["reason"].strip()), f"{reference}: a message left open needs a reason")
            value["reason"] = item["reason"]
        decisions[reference] = value
    references = {row["reference"] for row in opened}
    snapshot_text = (root / "docs/active-context.md").read_text(encoding="utf-8")
    for reference, value in decisions.items():
        if reference not in references:
            require(ask_store(record, "show", reference).get("origin") == "operator", f"{reference} is not an operator message of this project")
        if value["decision"] == "settled":
            file_digest(root / relative(str(value["to"] or "").partition("#")[0]))
        if value["decision"] == "left-open":
            require(bool(re.search(rf"(?<![\w-]){re.escape(reference)}(?![\w-])", snapshot_text)), f"{reference} is left open but docs/active-context.md does not cite it")
    session = known_session(data)
    missing = [row["reference"] for row in opened if row["session_id"] == session and row["reference"] not in decisions]
    require(not missing, f"open messages of this session have no decision: {' '.join(missing)}; read them with `recall open --session {session}`")
    return {"coverage": f"session {session}" if session else "session unknown; its messages were not checked",
            "decisions": [decisions[key] for key in sorted(decisions)]}


def write_marks(record):
    """Mark the settled messages in the store. Documents are final by now, so a failure is reported, not undone."""
    marked = record.setdefault("marked", {})
    groups = {}
    for item in record["attestations"].get("reconciliation", {}).get("messages", {}).get("decisions", []):
        if item["decision"] != "left-open":
            target = ["--to", item["to"]] if item["decision"] == "settled" else ["--nothing"]
            if marked.get(item["reference"]) != target:
                groups.setdefault(tuple(target), []).append(item["reference"])
    written, failures, remaining = 0, [], []
    for target, references in groups.items():
        argv = store_command(record, "reconcile", *references, *target)
        result = subprocess.run(argv, capture_output=True, text=True) if argv else None
        if result is not None and result.returncode == 0:
            marked.update({reference: list(target) for reference in references})
            written += len(references)
        else:
            failure = (
                (result.stderr.strip() or f"recall reconcile exited {result.returncode}")
                if result is not None else "recall is no longer installed"
            )
            if result is None or result.returncode == 2:
                failure += f"; {REINSTALL_MEMORY}"
            failures.append(failure)
            remaining.append(shlex.join(argv or ["recall", "reconcile", *references, *target]))
    if written:
        save(record)
    return written, failures, remaining


def attestation(record, data, checker):
    require(data.get("producer") == "lead", "lead-only decisions require producer=lead")
    obligation = data.get("obligation")
    require(obligation in {"startup", "impact", "reconciliation"}, "invalid lead obligation")
    if obligation != "startup":
        record.pop("finalized", None)
    if obligation == "startup":
        documents = paths(data.get("documents"))
        require(ORIENTATION <= set(documents), "startup attestation must cover AGENTS, docs index, active context, and profile")
        require(data.get("available") is True and bool(data.get("context_id")), "lead must reload missing knowledge before attesting context availability")
        for rel in documents:
            file_digest(Path(record["binding"]["repo"]) / rel)
        value = {"producer": "lead", "documents": documents, "context_id": data["context_id"], "available": True,
                 "digest": startup_digest(record, checker, documents)}
    else:
        require(isinstance(data.get("reason"), str) and data["reason"].strip(), "lead decision requires an explicit reason")
        if obligation == "impact":
            require(isinstance(data.get("doc_impact"), bool), "impact requires doc_impact true or false")
            docs = paths(data.get("affected_docs", []))
            if record["config"]["kind"] != "fastpath" or data["doc_impact"]:
                docs = sorted(set(docs) | {"docs/active-context.md"})
            for rel in docs:
                file_digest(Path(record["binding"]["repo"]) / rel)
            require(bool(data.get("work_trace")), "impact requires an explicit work_trace decision/reference")
            record["impact"] = {"doc_impact": data["doc_impact"], "affected_docs": docs, "reason": data["reason"], "work_trace": data["work_trace"]}
        require("impact" in record, "record the lead impact decision before reconciliation")
        value = {"producer": "lead", "reason": data["reason"], "snapshot": snapshot_digest(snapshot(record, checker))}
        if obligation == "reconciliation":
            value["messages"] = message_decisions(record, data)
    record["attestations"][obligation] = value
    save(record)
    return value


def run_check(record, action, data, checker):
    before = snapshot(record, checker)
    if action == "mechanical":
        argv = [sys.executable, str(Path(checker.__file__).resolve()), "--repo", record["binding"]["repo"], "--json"]
    else:
        argv = data.get("argv")
        require(isinstance(argv, list) and bool(argv) and all(isinstance(a, str) for a in argv), "focused check requires an explicit argv array")
    result = subprocess.run(argv, cwd=record["binding"]["repo"], capture_output=True)
    after = snapshot(record, checker)
    value = {"producer": "doc-check.py", "argv": argv, "exit_status": result.returncode, "stdout_sha256": hashed(result.stdout),
             "stderr_sha256": hashed(result.stderr), "snapshot": snapshot_digest(before), "content_unchanged": before == after}
    record["results"][action] = value
    record.pop("finalized", None)
    save(record)
    return {**value, "stdout": result.stdout.decode(errors="replace"), "stderr": result.stderr.decode(errors="replace")}


def prior_artifact(record, gate, gate_id):
    reviews = record["config"].get("reviews", {})
    if gate == "brief-review":
        require(gate_id == "brief", "brief-review requires gate_id=brief")
        return reviews.get("brief")
    if gate == "plan-review":
        require(gate_id == "plan", "plan-review requires gate_id=plan")
        return reviews.get("plan")
    if gate == "milestone-review":
        return reviews.get("milestones", {}).get(gate_id)
    return None


def register_result(record, data, checker, path=None):
    """Record one review envelope: the caller's file at `path`, or one built from flags and stored here."""
    if path is None:
        built = packed(data) + b"\n"
        path = evidence_directory(record["binding"]) / f"{data['gate_kind']}-{hashed(built)[:16]}.json"
        write_bytes(path, built)
    require(data.get("schema_version") == 1, "review envelope requires schema_version 1")
    for key, value in record["binding"].items():
        require(data.get(key) == value, "review result task/repository/worktree mismatch")
    gate = data.get("gate_kind")
    require(gate in {"critic", "final-review", "brief-review", "plan-review", "milestone-review"}, "invalid review gate kind")
    require(isinstance(data.get("producer"), str) and data["producer"].strip(), "review result must name its actual producer")
    require(data.get("outcome") in {"APPROVED", "STALE", "REVISE", "UNVERIFIABLE"}, "invalid review outcome")
    deferrals = data.get("deferrals", [])
    require(isinstance(deferrals, list) and all(isinstance(d, dict) and bool(d.get("claim")) and bool(d.get("reason")) and d.get("nonblocking") is True for d in deferrals), "deferrals require claim, reason, and nonblocking=true; unmet required acceptance cannot be deferred")
    report = Path(data.get("report", ""))
    require(report.is_absolute(), "review report must reference an existing absolute artifact path")
    root = Path(record["binding"]["repo"])
    for artifact in (path, report):
        require(not artifact.resolve().is_relative_to(root) or artifact.resolve().is_relative_to(Path(record["binding"]["git_dir"])), "review evidence must live outside reviewed repository content")
    item = {"producer": data["producer"], "gate_kind": gate, "outcome": data["outcome"], "deferrals": deferrals,
            "envelope": {"path": str(path), "sha256": file_digest(path)}, "report": {"path": str(report.resolve()), "sha256": file_digest(report)}}
    if gate in {"critic", "final-review"}:
        require(data.get("snapshot") == snapshot_digest(snapshot(record, checker)), "review result snapshot is stale")
        item["snapshot"] = data["snapshot"]
        item["reviewed_docs"] = paths(data.get("reviewed_docs", []))
        item["shape"] = data.get("shape")
        if gate == "critic":
            require(data.get("skill") == "doc-critic", "critic result must explicitly attest invocation of doc-critic")
            item["skill"] = "doc-critic"
        if gate == "final-review":
            require(data.get("evidence_digest") == evidence_digest(record), "final review supporting evidence is stale or missing")
            item["evidence_digest"] = data["evidence_digest"]
            comparisons = data.get("approved_versions")
            require(isinstance(comparisons, list), "final review requires approved_versions comparisons")
            expected = {key: value for key, value in record["results"].items() if "artifact" in value}
            require(len(comparisons) == len(expected) and {value.get("gate_key") for value in comparisons} == set(expected), "final review must compare every approved gate version")
            for comparison in comparisons:
                previous = expected[comparison["gate_key"]]
                require(comparison.get("source") == previous["source"] and comparison.get("approved_sha256") == previous["artifact"]["sha256"] and comparison.get("current_sha256") == file_digest(root / previous["source"]), "final review approved/current version comparison is stale")
                require(comparison.get("scope_preserved") is True and comparison.get("substantive_changes") is False and bool(comparison.get("comparison_reason")), "substantive scope changes require fresh applicable review and approved-version reference")
            item["approved_versions"] = comparisons
        key = gate
    else:
        gate_id = data.get("gate_id")
        expected = prior_artifact(record, gate, gate_id)
        require(bool(expected) and data.get("scope_digest") == record["scope_digest"], "prior review scope/gate binding mismatch")
        artifact = data.get("artifact", {})
        approved = Path(artifact.get("path", ""))
        require(data.get("source") == expected and approved.is_absolute(), "prior review must bind its declared source and absolute approved version")
        require(not approved.resolve().is_relative_to(root) or approved.resolve().is_relative_to(Path(record["binding"]["git_dir"])), "approved version must be retained outside live repository content")
        require(artifact.get("sha256") == file_digest(approved), "prior review approved artifact/version is stale")
        item.update(artifact=artifact, source=expected, scope_digest=data["scope_digest"], gate_id=gate_id)
        key = gate + (":" + gate_id if gate == "milestone-review" else "")
    record["results"][key] = item
    record.pop("finalized", None)
    save(record)
    return key


def completion(record, checker, context_id, phase=None):
    current = snapshot(record, checker)
    digest = snapshot_digest(current)
    final = record.get("finalized", {})
    effective = final.get("before_digest") if final.get("after_digest") == digest else digest
    required_items = required(record)
    if phase == "pre-review":
        required_items = [key for key in required_items if key != "final-review"]
    failures = []
    completed = []
    deferrals = []
    if current["workflows"] != record["workflow_hashes"]:
        failures.append("workflow versions changed; task evidence requires fresh configuration and review")
    for key in required_items:
        value = record["attestations"].get(key) or record["results"].get(key)
        error = None
        if not value:
            error = "missing"
        elif key == "startup":
            if not context_id or context_id != value["context_id"] or not value.get("available"):
                error = "lead knowledge unavailable; personally reload required documents and attest the new context_id"
            else:
                expected = final.get("startup_digest") if final.get("after_digest") == digest else value["digest"]
                if startup_digest(record, checker, value["documents"]) != expected:
                    error = "orientation changed; reload affected documents"
        elif key in {"impact", "reconciliation", "mechanical", "focused", "critic", "final-review"} and value.get("snapshot") != effective:
            error = "stale content snapshot"
        if not error and key in {"mechanical", "focused"}:
            if value.get("exit_status") != 0 or value.get("content_unchanged") is not True:
                error = "actual command failed or changed reviewed content"
        if not error and (key.endswith("review") or key.startswith("milestone-review:") or key == "critic"):
            if value.get("outcome") != "APPROVED":
                error = "outcome " + str(value.get("outcome"))
            for label in ("envelope", "report"):
                ref = value[label]
                try:
                    if file_digest(Path(ref["path"])) != ref["sha256"]:
                        error = f"altered {label} artifact"
                except (OSError, Refusal):
                    error = f"missing {label} artifact"
            if key in {"critic", "final-review"}:
                if not set(record.get("impact", {}).get("affected_docs", [])) <= set(value.get("reviewed_docs", [])):
                    error = "review omits affected documentation"
                if key == "critic" and value.get("shape") != "pass":
                    error = "living-context shape is not verified"
            else:
                artifact = value["artifact"]
                if file_digest(Path(artifact["path"])) != artifact["sha256"]:
                    error = "approved artifact/version changed"
            if key == "final-review":
                if value.get("evidence_digest") != evidence_digest(record):
                    error = "supporting evidence changed after final review"
                for comparison in value.get("approved_versions", []):
                    expected_hash = comparison["current_sha256"]
                    if final.get("after_digest") == digest:
                        expected_hash = final.get("artifacts", {}).get(comparison["source"], expected_hash)
                    if file_digest(Path(record["binding"]["repo"]) / comparison["source"]) != expected_hash:
                        error = "current approved-source comparison changed"
            deferrals.extend(value.get("deferrals", []))
        if error:
            failures.append(key + ": " + error)
        else:
            completed.append(key)
    return {"passed": not failures, "phase": phase or "completion", "snapshot": digest, "evidence_digest": evidence_digest(record), "scope_digest": record["scope_digest"], "required": required_items,
            "completed": completed, "pending": [key for key in required_items if key not in completed], "reasons": failures,
            "deferrals": deferrals, "verification": "qualified" if deferrals else "evidence-consistent", "limit": LIMIT}


def finalize(record, checker, context_id):
    outcome = completion(record, checker, context_id)
    require(outcome["passed"], "completion refused: " + "; ".join(outcome["reasons"]))
    require("critic" in required(record), "fastpath without documentation impact has no baseline finalization")
    root = Path(record["binding"]["repo"])
    before = snapshot(record, checker)
    require(snapshot_digest(before) == outcome["snapshot"], "content changed after completion check")
    if record.get("finalized", {}).get("after_digest") == snapshot_digest(before):
        return {**outcome, "state": "already-finalized"}
    normalized = snapshot(record, checker, True)
    baseline = root / "docs/active-context.md"
    changes = [(baseline, metadata(baseline.read_bytes(), {b"doc_baseline_commit": before["head"].encode(), b"doc_baseline_date": datetime.date.today().isoformat().encode()}))]
    transition = record["config"].get("plan_transition")
    if transition:
        plan = root / transition["path"]
        parsed = checker.read_frontmatter(plan)
        require(parsed is not None and "status" not in parsed[1] and parsed[0].get("status") == "active", "planned status transition requires current status active")
        changes.insert(0, (plan, metadata(plan.read_bytes(), {b"status": b"completed"})))
    original = {str(path): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) for path, _ in changes}
    for path, _ in changes:
        no_symlinks(path)
        require(os.access(path.parent, os.W_OK | os.X_OK, effective_ids=True), f"finalization cannot publish in directory: {path.parent}")
    require(snapshot(record, checker) == before, "content changed during finalization preflight")
    try:
        for number, (path, data) in enumerate(changes):
            write_bytes(path, data, original[str(path)][1])
            barrier = os.environ.get("MRCALL_DOC_COMPLETION_TEST_BARRIER")
            if barrier and number == 0:
                signal = Path(barrier)
                require(signal.is_absolute() and not signal.resolve().is_relative_to(root), "test barrier must be outside repository content")
                (signal / "published").write_text(str(path))
                with (signal / "continue").open("rb") as handle:
                    handle.read(1)
            require(snapshot(record, checker, True) == normalized, "non-metadata content changed during finalization")
            for published_path, published_data in changes[:number + 1]:
                keys = BASELINE_KEYS if published_path == baseline else {b"status"}
                require(metadata_values(published_path.read_bytes(), keys) == metadata_values(published_data, keys), "metadata changed during finalization")
        after = snapshot(record, checker)
        startup = record["attestations"]["startup"]
        record["finalized"] = {"before_digest": snapshot_digest(before), "after_digest": snapshot_digest(after), "baseline": before["head"],
                               "startup_digest": startup_digest(record, checker, startup["documents"]),
                               "artifacts": {str(path.relative_to(root)): hashed(data) for path, data in changes},
                               "dirty_paths": after["changed_paths"]}
        outcome = completion(record, checker, context_id)
        require(outcome["passed"], "finalization evidence changed: " + "; ".join(outcome["reasons"]))
        require(snapshot(record, checker) == after, "content changed during final evidence validation")
        save(record)
    except Exception as original_error:
        record.pop("finalized", None)
        failures = []
        for path, published in reversed(changes):
            old, _ = original[str(path)]
            try:
                current = path.read_bytes()
                keys = BASELINE_KEYS if path == baseline else {b"status"}
                restored = restore_metadata(current, old, published, keys)
                if restored != current:
                    write_bytes(path, restored, stat.S_IMODE(path.stat().st_mode))
            except (OSError, Refusal) as exc:
                failures.append(f"{path}: {exc}")
        if failures:
            raise Refusal(f"finalization failed: {original_error}; recovery incomplete: {'; '.join(failures)}") from original_error
        raise
    return {**outcome, "state": "finalized", "baseline": before["head"], "dirty_paths": after["changed_paths"], "baseline_meaning": "reviewed ancestor HEAD; dirty working content remains separate"}


def action_parser(action):
    parser = argparse.ArgumentParser(prog=f"doc-check.py --completion {action}", allow_abbrev=False,
                                     description="These flags build the data that --input carries as JSON.")
    add = parser.add_argument
    if action == "init":
        add("--kind", required=True, help="documentation, development or fastpath")
        add("--scope", nargs="+", action="extend", required=True, metavar="PATH")
        add("--base", required=True, metavar="COMMIT")
        add("--plan-transition", metavar="PLAN", help="active plan that finalization marks completed")
        add("--brief", metavar="PATH")
        add("--plan", metavar="PATH")
        add("--milestone", nargs=2, action="append", default=[], metavar=("ID", "PATH"))
        add("--workflow", nargs=2, action="append", default=[], metavar=("NAME", "PATH"), help="doc_start, doc_end or doc_critic, when not the installed one")
    elif action == "attest":
        add("--obligation", required=True, help="startup, impact or reconciliation")
        add("--producer", required=True, help="lead: these decisions are never a worker's")
        add("--available", action="store_true", help="startup: the documents are in the lead's context now")
        add("--document", nargs="+", action="extend", default=[], metavar="PATH")
        add("--doc-impact", choices=("yes", "no"))
        add("--affected-doc", nargs="+", action="extend", default=[], metavar="PATH")
        add("--work-trace", metavar="TEXT")
        add("--reason", metavar="TEXT")
        add("--session", metavar="ID", help="this client session, when the environment does not name it")
        add("--settled", nargs=2, action="append", default=[], metavar=("REF", "PATH"), help="message that this document now carries")
        add("--nothing", nargs="+", action="extend", default=[], metavar="REF", help="messages that hold nothing durable")
        add("--left-open", nargs=2, action="append", default=[], metavar=("REF", "REASON"), help="message still owed, cited in docs/active-context.md")
    elif action == "result":
        add("--gate", required=True, help="critic, final-review, brief-review, plan-review or milestone-review")
        add("--gate-id", metavar="ID", help="the declared milestone")
        add("--producer", required=True)
        add("--outcome", required=True)
        add("--report", required=True, metavar="PATH", help="absolute path of the reviewer's raw report")
        add("--artifact", metavar="PATH", help="earlier review: absolute path of the version it approved")
        add("--snapshot", metavar="DIGEST", help="critic, final review: the one the reviewer was given")
        add("--evidence-digest", metavar="DIGEST", help="final review: the one the reviewer was given")
        add("--skill", metavar="NAME", help="critic: doc-critic")
        add("--reviewed-doc", nargs="+", action="extend", default=[], metavar="PATH")
        add("--shape", choices=("pass", "fail"))
        add("--compared", nargs=4, action="append", default=[], metavar=("GATE", "SCOPE_PRESERVED", "SUBSTANTIVE_CHANGES", "REASON"),
            help="final review: its yes/no judgments on an approved version, as brief-review yes no 'why'")
        add("--nonblocking-deferral", nargs=2, action="append", default=[], metavar=("CLAIM", "REASON"))
    return parser


def installed_workflows(root, chosen):
    """The workflow files of the client that asks. The kit installs the same bytes for every client."""
    home = Path.home()
    skills = {"doc_start": "doc-start/WORKFLOW.md", "doc_end": "doc-end/WORKFLOW.md", "doc_critic": "doc-critic/SKILL.md"}
    commands = {"doc_start": "commands/doc-start.md", "doc_end": "commands/doc-end.md", "doc_critic": "skills/doc-critic/SKILL.md"}
    layouts = [(home / ".claude", commands), (home / ".agents/skills", skills), (home / ".config/opencode", commands),
               (home / ".gemini/config/skills", skills)]
    if os.environ.get("CODEX_THREAD_ID"):
        layouts.insert(0, layouts.pop(1))
    result = {}
    for key, value in chosen:
        require(key in skills, f"unknown workflow {key}: name doc_start, doc_end or doc_critic")
        result[key] = value
    for key, name in skills.items():
        local = root / ".agents/skills" / name
        if key not in result and local.parent.joinpath("SKILL.md").is_file():
            result[key] = str(local if local.is_file() else local.with_name("SKILL.md"))
    for directory, names in layouts:
        if all((directory / name).is_file() for name in names.values()):
            return {**{key: str(directory / name) for key, name in names.items()}, **result}
    require(set(result) == set(skills), "the installed doc-start, doc-end and doc-critic were not found; name them with --workflow")
    return result


def init_input(options, binding):
    data = {"kind": options.kind, "scope": options.scope, "base": options.base,
            "workflows": installed_workflows(Path(binding["repo"]), options.workflow)}
    if options.plan_transition:
        data["plan_transition"] = {"path": options.plan_transition, "from": "active", "to": "completed"}
    if options.brief or options.plan or options.milestone:
        require(options.kind == "development", "only a development task declares --brief, --plan and --milestone")
        data["reviews"] = {"brief": options.brief, "plan": options.plan, "milestones": dict(options.milestone)}
    return data


def attest_input(options, context_id):
    given = {name for name, value in vars(options).items() if value} - {"obligation", "producer"}
    allowed = {"startup": {"available", "document"}, "impact": {"doc_impact", "affected_doc", "work_trace", "reason"},
               "reconciliation": {"reason", "session", "settled", "nothing", "left_open"}}
    require(options.obligation in allowed, "invalid lead obligation")
    extra = given - allowed[options.obligation]
    require(not extra, f"{options.obligation} does not take " + ", ".join("--" + name.replace("_", "-") for name in sorted(extra)))
    data = {"obligation": options.obligation, "producer": options.producer}
    if options.obligation == "startup":
        return {**data, "documents": options.document, "context_id": context_id, "available": options.available}
    data["reason"] = options.reason
    if options.obligation == "impact":
        return {**data, "doc_impact": {"yes": True, "no": False}.get(options.doc_impact), "affected_docs": options.affected_doc, "work_trace": options.work_trace}
    messages = ([{"reference": ref, "decision": "settled", "to": path} for ref, path in options.settled]
                + [{"reference": ref, "decision": "nothing-durable"} for ref in options.nothing]
                + [{"reference": ref, "decision": "left-open", "reason": reason} for ref, reason in options.left_open])
    references = [item["reference"] for item in messages]
    require(len(references) == len(set(references)), "a message has two decisions")
    return {**data, "session": options.session, "messages": messages}


def result_input(options, record):
    """The envelope of one review. Digests and judgments the reviewer owns are never filled in here."""
    root = Path(record["binding"]["repo"])
    data = {"schema_version": 1, **record["binding"], "gate_kind": options.gate, "producer": options.producer, "outcome": options.outcome,
            "report": options.report,
            "deferrals": [{"claim": claim, "reason": reason, "nonblocking": True} for claim, reason in options.nonblocking_deferral]}
    closing = {"--snapshot": options.snapshot, "--reviewed-doc": options.reviewed_doc, "--shape": options.shape}
    if options.gate in {"critic", "final-review"}:
        require(bool(options.snapshot), "state the --snapshot that the reviewer was given")
        require(not options.artifact and not options.gate_id, f"{options.gate} does not take --artifact or --gate-id")
        data.update(snapshot=options.snapshot, reviewed_docs=options.reviewed_doc, shape=options.shape)
        if options.gate == "critic":
            require(not options.evidence_digest and not options.compared, "critic does not take --evidence-digest or --compared")
            return {**data, "skill": options.skill}
        require(bool(options.evidence_digest), "state the --evidence-digest that the reviewer was given")
        data["evidence_digest"] = options.evidence_digest
        data["approved_versions"] = []
        for key, preserved, substantive, reason in options.compared:
            previous = record["results"].get(key, {})
            require("artifact" in previous, f"no approved version is recorded for {key}")
            require({preserved, substantive} <= {"yes", "no"}, f"{key}: answer yes or no to scope preserved and to substantive changes")
            data["approved_versions"].append({"gate_key": key, "source": previous["source"], "approved_sha256": previous["artifact"]["sha256"],
                                              "current_sha256": file_digest(root / previous["source"]), "scope_preserved": preserved == "yes",
                                              "substantive_changes": substantive == "yes", "comparison_reason": reason})
        return data
    require(not any(closing.values()) and not options.evidence_digest and not options.compared and not options.skill,
            f"{options.gate} takes --artifact and --report, not the flags of a closing review")
    require(bool(options.artifact), "state the --artifact that the reviewer approved")
    gate_id = options.gate_id or {"brief-review": "brief", "plan-review": "plan"}.get(options.gate)
    return {**data, "scope_digest": record["scope_digest"], "gate_id": gate_id, "source": prior_artifact(record, options.gate, gate_id),
            "artifact": {"path": options.artifact, "sha256": file_digest(Path(options.artifact))}}


def main(args, checker, rest=(), command=None):
    parser = action_parser(args.completion)
    if args.help:
        parser.print_help()
        return 0
    if args.input and (rest or command is not None):
        parser.error("--input replaces the action's own flags; give one or the other")
    if command is not None and args.completion != "focused":
        parser.error("only a focused check takes a command after --")
    options = None if args.input else parser.parse_args(rest)
    result = {"action": args.completion, "passed": False, "reasons": [], "limit": LIMIT}
    try:
        root = checker.repo_root(args.repo)
        binding = identity(root, args.task)
        data = json.loads(Path(args.input).read_text()) if args.input else {}
        if options and args.completion == "init":
            data = init_input(options, binding)
        elif options and args.completion == "attest":
            data = attest_input(options, args.context_id)
        elif options and args.completion == "focused":
            data = {"argv": command}
        require(isinstance(data, dict), "completion input must be a JSON object")
        if args.completion not in {"recover", "check"}:
            _, profile_errors, _ = checker.read_profile(root)
            require(not profile_errors, "profile preflight refused: " + "; ".join(profile_errors))
        mutation = args.completion in {"init", "attest", "mechanical", "focused", "result", "finalize"}
        if args.completion == "init":
            require(data.get("kind") in {"documentation", "development", "fastpath"}, "only authorized documentation/development/fastpath mutations may create records")
            committed_head(root)
        with task_mutation_lock(binding) if mutation else contextlib.nullcontext():
            if args.completion == "init":
                record = init(binding, data, checker)
                result.update(passed=True, state="initialized", scope_digest=record["scope_digest"], required=required(record),
                              workflows=record["config"]["workflows"], evidence_directory=str(evidence_directory(binding)))
            else:
                record = load(binding)
                if args.completion == "attest":
                    value = attestation(record, data, checker)
                    result.update(passed=True, state="attested", obligation=data["obligation"])
                    if "messages" in value:
                        result["messages"] = value["messages"]
                elif args.completion == "snapshot":
                    current = snapshot(record, checker)
                    result.update(passed=True, snapshot=snapshot_digest(current), evidence_digest=evidence_digest(record), scope_digest=record["scope_digest"], binding=binding, changed_paths=current["changed_paths"])
                elif args.completion in {"mechanical", "focused"}:
                    value = run_check(record, args.completion, data, checker)
                    result.update(passed=value["exit_status"] == 0 and value["content_unchanged"], command=value)
                elif args.completion == "result":
                    path = Path(args.input).resolve() if args.input else None
                    result.update(passed=True, recorded=register_result(record, data if path else result_input(options, record), checker, path))
                elif args.completion in {"check", "recover"}:
                    result.update(completion(record, checker, args.context_id, args.phase))
                    if args.completion == "recover":
                        result["recovery"] = "Only this task was loaded. Records cannot restore unavailable lead knowledge; reload and attest a new context_id after context loss."
                elif args.completion == "finalize":
                    result.update(finalize(record, checker, args.context_id))
                    written, failures, remaining = write_marks(record)
                    result["messages_marked"] = written
                    if failures:
                        result["passed"] = False
                        result["remaining_commands"] = remaining
                        result["reasons"] = ["the documents are finalized, but messages are not marked: " + "; ".join(failures)
                                             + "; finalize again before committing, or run the remaining commands"]
        result["record"] = str(record_path(binding))
    except (Refusal, OSError, ValueError, KeyError, TypeError) as exc:
        result["passed"] = False
        result["reasons"].append(str(exc))
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print("doc-check: COMPLETION " + ("PASS" if result["passed"] else "REFUSED"))
        for key, value in result.items():
            if key != "passed":
                print(f"{key}: {json.dumps(value, ensure_ascii=False)}")
    return 0 if result["passed"] else 1
