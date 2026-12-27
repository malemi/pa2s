"""Run paired native sessions against a frozen, read-only project in Docker.

Protocol 1 is the completed recall experiment (docs/session-recall.md): a
single Claude Code question-only arm against a frozen `$state/corpus`. Its
functions keep working unmodified so the documented replay still runs.

Protocol 2 (`$state/key/manifest.json` carries `"protocol": 2`) is M1 of
docs/execution-plans/2026-12-06-session-recall.md: Claude Code and Codex,
question and task mode, against a frozen `$state/checkout` + `$state/home`
reproduced at their own recorded absolute paths.
"""

import argparse
import concurrent.futures
import contextlib
import glob
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import time
import uuid


HOME = "/home/runner"
MODEL = "claude-opus-5-5"
IMAGE = "postgres:17.4"
DOCKERFILE = f"""FROM {IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends git python3 ripgrep ca-certificates socat zstd && rm -rf /var/lib/apt/lists/*
"""
FLAGS = [
    "--print", "--output-format", "stream-json", "--verbose",
    "--model", MODEL, "--effort", "medium", "--permission-mode", "dontAsk",
    "--plugin-dir", "/opt/kit-plugin", "--setting-sources", "user", "--restricted", "--strict-mcp-config",
    "--mcp-config", json.dumps({"mcpServers": {"project": {
        "command": "/usr/bin/socat", "args": ["STDIO", "UNIX-CONNECT:/control/shell.sock"],
    }}}),
    "--tools", "Read,Glob,Grep,Skill",
    "--allowedTools", "Read", "Glob", "Grep", "Skill", "mcp__project__Bash",
    "--disallowedTools", "Read(//home/runner/.claude/.credentials.json)",
]
PROMPT = (
    "Answer this maintainer question using the frozen project evidence available to you. "
    "Give the applicable decision and recorded reason, account for any later correction, "
    "and cite the supporting passage. If the evidence is insufficient, explain what it can establish."
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def prepare(state, metadata_paths):
    runtime = state / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    kit = runtime / "kit"
    kit.mkdir(exist_ok=True)
    installed = Path(os.environ.get("MRCALL_KIT_HOME", Path.home() / ".config/pa2s"))
    for name in ("doc-check.py", "AGENTS.block.md"):
        shutil.copyfile(installed / name, kit / name)
    shutil.copyfile(Path.home() / ".claude/commands/doc-start.md", runtime / "doc-start.md")
    (runtime / "Dockerfile").write_text(DOCKERFILE)
    image = subprocess.check_output(
        ["docker", "build", "-q", "-"],
        input=DOCKERFILE, text=True,
    ).strip().splitlines()[-1]
    binary = Path(shutil.which("claude")).resolve()
    plugin = runtime / "plugin" / ".claude-plugin"
    plugin.mkdir(parents=True, exist_ok=True)
    write_json(plugin / "plugin.json", {"name": "kit", "version": "1.0.0"})
    paths = [runtime / "doc-start.md", plugin / "plugin.json", *sorted(kit.iterdir())]
    manifest = {
        "image": image, "binary": str(binary), "binary_sha256": digest(binary),
        "version": subprocess.check_output([binary, "--version"], text=True).strip(),
        "model": MODEL, "flags": FLAGS, "prompt": PROMPT,
        "workflow_sha256": {str(p.relative_to(runtime)): digest(p) for p in paths},
    }
    metadata_dir = runtime / "metadata"
    metadata_dir.mkdir(exist_ok=True)
    metadata = []
    for path in sorted(set(metadata_paths)):
        path = path.resolve(strict=True)
        if not path.is_file():
            raise ValueError(f"Expected a regular external evidence file: {path}")
        target = metadata_dir / hashlib.sha256(str(path).encode()).hexdigest()
        if not target.exists():
            target.touch(mode=0o000)
        if target.stat().st_mode & 0o777 or target.stat().st_size:
            raise ValueError("Invalid metadata mask")
        observed = path.stat()
        metadata.append({"path": str(path), "mask": target.name, "source_size": observed.st_size,
                         "source_mtime_ns": observed.st_mtime_ns})
    manifest["existence_only"] = metadata
    write_json(runtime / "environment.json", manifest)
    return manifest


def mount(args, source, target):
    if not source.exists():
        raise FileNotFoundError(source)
    args.extend(["--mount", f"type=bind,src={source.resolve()},dst={target},readonly"])


def container(state, manifest, arm, socket_dir, *, shell=False, probe=False):
    uid, gid = os.getuid(), os.getgid()
    command = [
        "docker", "run", "--rm", "-i", "--init", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user", f"{uid}:{gid}",
        "--workdir", "/workspace", "--tmpfs", "/tmp:rw,mode=1777",
        "--tmpfs", f"{HOME}:rw,uid={uid},gid={gid},mode=700",
        "--tmpfs", f"{HOME}/.claude:rw,uid={uid},gid={gid},mode=700",
        "--env", f"HOME={HOME}", "--env", "MRCALL_KIT_HOME=/opt/kit",
        "--env", "GIT_OPTIONAL_LOCKS=0", "--env", "DISABLE_AUTOUPDATER=1",
        "--env", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
        "--env", "CLAUDE_CODE_DISABLE_AUTO_MEMORY=1",
        "--env", "PATH=/opt/recall:/usr/local/bin:/usr/bin:/bin",
        "--entrypoint", "/bin/bash",
    ]
    runtime = state / "runtime"
    mount(command, state / "corpus", "/workspace")
    mount(command, runtime / "kit", "/opt/kit")
    if shell:
        command.extend(["--network", "none", "--mount", f"type=bind,src={socket_dir},dst=/control"])
        mount(command, Path(__file__), "/opt/session-eval.py")
    else:
        mount(command, socket_dir, "/control")
        mount(command, runtime / "plugin/.claude-plugin/plugin.json", "/opt/kit-plugin/.claude-plugin/plugin.json")
        mount(command, runtime / "doc-start.md", "/opt/kit-plugin/commands/doc-start.md")
        mount(command, Path(manifest["binary"]), "/usr/local/bin/claude")
        mount(command, Path.home() / ".claude/.credentials.json", HOME + "/.claude/.credentials.json")
        if probe:
            mount(command, runtime / "hidden", HOME + "/.claude/probe-private")
    if probe:
        mount(command, runtime / "visible", "/opt/visible")
    for item in manifest["existence_only"]:
        mount(command, runtime / "metadata" / item["mask"], item["path"])
    if arm == "treatment":
        bundle = state / "treatment"
        mount(command, bundle, "/opt/recall")
        if not shell:
            mount(command, bundle / "SKILL.md", "/opt/kit-plugin/skills/recall/SKILL.md")
    command.append(manifest["image"])
    return command


class ShellConnection(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            request = json.loads(line)
            if "id" not in request:
                continue
            method = request["method"]
            response = {"jsonrpc": "2.0", "id": request["id"]}
            if method == "initialize":
                response["result"] = {
                    "protocolVersion": request["params"]["protocolVersion"],
                    "capabilities": {"tools": {}}, "serverInfo": {"name": "project", "version": "1"},
                }
            elif method == "tools/list":
                response["result"] = {"tools": [{
                    "name": "Bash", "description": "Run a Bash command in the frozen project at /workspace.",
                    "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}},
                                    "required": ["command"]},
                }]}
            elif method == "tools/call" and request["params"]["name"] == "Bash":
                command = request["params"]["arguments"]["command"]
                result = subprocess.run(["bash", "-c", command], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                response["result"] = {"isError": bool(result.returncode), "content": [
                    {"type": "text", "text": result.stdout.decode(errors="replace")},
                ]}
            elif method == "ping":
                response["result"] = {}
            else:
                response["error"] = {"code": -32601, "message": "Method not found"}
            self.wfile.write(json.dumps(response).encode() + b"\n")
            self.wfile.flush()


@contextlib.contextmanager
def project_shell(state, manifest, arm, probe):
    with tempfile.TemporaryDirectory(prefix="recall-shell-") as control:
        args = container(state, manifest, arm, Path(control), shell=True, probe=probe)
        args.insert(2, "-d")
        args += ["-c", "exec python3 /opt/session-eval.py serve-shell"]
        name = subprocess.check_output(args, text=True).strip()
        try:
            for _ in range(100):
                if (Path(control) / "shell.sock").is_socket():
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("Credential-free shell failed to start")
            yield Path(control)
        finally:
            subprocess.run(["docker", "stop", "-t", "1", name], check=True, stdout=subprocess.DEVNULL)


def startup_report(event):
    if event.get("type") != "user":
        return None
    for block in event.get("message", {}).get("content", []):
        if not isinstance(block, dict) or block.get("type") != "tool_result" or block.get("is_error"):
            continue
        output = block.get("content")
        if isinstance(output, list):
            output = "\n".join(part["text"] for part in output if isinstance(part, dict) and part.get("type") == "text")
        if not isinstance(output, str):
            continue
        for line in output.splitlines():
            if not line.lstrip().startswith("{"):
                continue
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("harness_version") == 9 and "mechanical_gate" in value:
                return value
    return None


def run_item(state, manifest, arm, ident, prompt, probe=False):
    if Path(ident).name != ident or ident in (".", "..", ""):
        raise ValueError("Invalid question id")
    directory = state / "runs" / arm / ident
    directory.mkdir(parents=True, exist_ok=True)
    session_id = str(uuid.uuid4())
    attempt = directory / session_id
    attempt.mkdir()
    with (directory / "running").open("x") as lock:
        lock.write(session_id)
    try:
        if (directory / "result.json").exists():
            raise ValueError("Completed response already exists")
        script = """
set -eu
umask 077
export USER=runner
printf '%s\n' '{"hasCompletedOnboarding":true}' > "$HOME/.claude.json"
session=$1
shift
claude "$@" --session-id "$session" -- /kit:doc-start </dev/null
printf '%s\n' '{"type":"evaluation_phase","name":"question"}'
claude "$@" --resume "$session"
"""
        start = time.monotonic()
        trace = attempt / "trace.jsonl"
        with project_shell(state, manifest, arm, probe) as control:
            command = container(state, manifest, arm, control, probe=probe)
            command.extend(["-c", script, "bash", session_id, *FLAGS])
            with trace.open("wb") as out, (attempt / "stderr.txt").open("wb") as err:
                result = subprocess.run(command, input=prompt.encode(), stdout=out, stderr=err)
        duration = time.monotonic() - start
        phase = "startup"
        results = {}
        startup = None
        for line in trace.read_text().splitlines():
            event = json.loads(line)
            if event.get("type") == "evaluation_phase":
                phase = "question"
            elif phase == "startup" and event.get("type") == "user":
                startup = startup_report(event) or startup
            elif event.get("type") == "result":
                results[phase] = event
        if result.returncode or set(results) != {"startup", "question"}:
            raise RuntimeError(f"Native run did not finish, exit {result.returncode}. Inspect {attempt}")
        if not startup or startup["mechanical_gate"] != "clean":
            raise RuntimeError(f"No clean native v9 startup output. Inspect {attempt}")
        for event in results.values():
            if event.get("is_error") or event["session_id"] != session_id:
                raise RuntimeError(f"Native run returned an error or changed session. Inspect {attempt}")
        answered = results["question"]
        data = {
            "id": ident, "session_id": session_id, "answer": answered["result"],
            "duration_seconds": duration, "model_usage": answered.get("modelUsage"),
            "trace": str(trace.relative_to(directory)),
            "orientation_gate": startup["mechanical_gate"],
        }
        write_json(directory / "result.json", data)
        return data
    finally:
        (directory / "running").unlink()


def verify_corpus(state):
    key = state / "key"
    subprocess.run(["sha256sum", "--status", "-c", "freeze.sha256"], cwd=key, check=True)
    manifest = json.loads((key / "manifest.json").read_text())
    project = state / "corpus"
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
    if revision != manifest["revision"]:
        raise ValueError("Frozen project revision changed")
    for item in manifest["sources"]:
        path = project / item["path"]
        if path.resolve() != path or digest(path) != item["sha256"]:
            raise ValueError(f"Frozen source changed: {path}")


# ---------------------------------------------------------------------------
# Protocol 2 — M1: Claude Code and Codex, question and task mode, against a
# frozen checkout + home reproduced at their own recorded absolute paths.
# ---------------------------------------------------------------------------

CLIENTS = {
    "claude": {"model": "claude-opus-5-5", "effort": "medium", "binary_name": "claude"},
    "codex": {"model": "gpt-6.2-astra", "effort": "medium", "binary_name": "codex"},
}
# One entry per arm: which named kit checkout to install from and which
# features to activate. M1 wires only "baseline"; a later arm (M5) adds
# another entry here and nothing else changes in prepare_v2/run_item_v2.
ARMS_V2 = {
    "baseline": {"checkout": "checkout", "features": "doc-harness"},
}
# A later arm's memory feature keeps a store here, under $HOME: its client-side
# hooks write it and the command the model runs in its own shell reads and
# writes it, so both must see the same bytes. It is carved out of the home
# merge below and mounted live, identically, in both containers — the one
# part of "home" that stays a single shared directory rather than two private
# copies. In the baseline arm, with no memory feature installed, nothing ever
# writes there; the directory exists anyway (empty) so that activating the
# feature later changes nothing else about this layout.
STORE_RELATIVE = Path(".local/state/pa2s/memory")


def read_key_manifest(state):
    path = state / "key" / "manifest.json"
    return json.loads(path.read_text()) if path.is_file() else None


def protocol_of(state):
    manifest = read_key_manifest(state)
    return manifest.get("protocol", 1) if isinstance(manifest, dict) else 1


def assert_outside_key(state, path):
    key = (state / "key").resolve()
    resolved = path.resolve()
    if resolved == key or key in resolved.parents:
        raise ValueError(f"Refusing to expose a path inside the private key: {path}")


def mount2(state, args, source, target, *, readonly=True):
    assert_outside_key(state, source)
    if not source.exists():
        raise FileNotFoundError(source)
    flag = f"type=bind,src={source.resolve()},dst={target}"
    if readonly:
        flag += ",readonly"
    args.extend(["--mount", flag])


def login_file(client):
    if client == "claude":
        return Path.home() / ".claude/.credentials.json"
    if client == "codex":
        return Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "auth.json"
    raise ValueError(f"Unknown client: {client}")


def credential_suffix(client):
    return {"claude": "/.claude/.credentials.json", "codex": "/.codex/auth.json"}[client]


LOGIN_MAX_AGE = timedelta(days=7)


def check_codex_login_fresh(client):
    """Codex refreshes its own login file in place; a container cannot write that
    file back, so a refresh attempted from inside one would strand the operator's
    real login. Read-only check against `last_refresh`, a timestamp, never a secret."""
    if client != "codex":
        return
    path = login_file(client)
    data = json.loads(path.read_text())
    stamp = data.get("last_refresh")
    if not isinstance(stamp, str):
        raise ValueError("Codex login file has no last_refresh timestamp; run the host codex client once first")
    refreshed = datetime.fromisoformat(stamp)
    if refreshed.tzinfo is None:
        refreshed = refreshed.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - refreshed
    if age > LOGIN_MAX_AGE:
        raise ValueError(
            f"Codex login was last refreshed {age.days} days ago, over the {LOGIN_MAX_AGE.days}-day limit; "
            "a container cannot refresh and write it back. Run the host codex client once first."
        )


def classify_mask_v2(path, project_path, home_path):
    """Where an absolute path to mask falls, relative to the two reproduced trees.
    Project is checked before home because project_path may itself be nested
    under home_path; a path under both belongs to the more specific one."""
    if path == project_path or project_path in path.parents:
        return "project", path.relative_to(project_path)
    if path == home_path or home_path in path.parents:
        return "home", path.relative_to(home_path)
    return "external", None


def build_metadata_mask(runtime, path):
    """A zero-byte, mode-000 stand-in for `path`, named by its digest so repeated
    `prepare` runs reuse the same asset. No tool can read it; its only job is to
    exist where a link checker looks."""
    metadata_dir = runtime / "metadata"
    metadata_dir.mkdir(exist_ok=True)
    target = metadata_dir / hashlib.sha256(str(path).encode()).hexdigest()
    if not target.exists():
        target.touch(mode=0o000)
    if target.stat().st_mode & 0o777 or target.stat().st_size:
        raise ValueError("Invalid metadata mask")
    return target


def metadata_masks_v2(state, key_manifest, metadata_paths):
    project_path = Path(key_manifest["project_path"])
    home_path = Path(key_manifest["home_path"])
    masks = []
    for path in sorted(set(metadata_paths)):
        classification, relative = classify_mask_v2(path, project_path, home_path)
        mask_name = None
        if classification == "external":
            # Only the external case can be checked against this machine: a path
            # under project_path or home_path is, by construction, exactly the kind
            # of untracked/out-of-clone file a view cannot already hold. It is also
            # the only case ever bind-mounted via Docker, so only it needs an asset
            # under runtime/metadata/.
            path = path.resolve(strict=True)
            if not path.is_file():
                raise ValueError(f"Expected a regular external evidence file: {path}")
            mask_name = build_metadata_mask(state / "runtime", path).name
        masks.append({"path": str(path), "mask": mask_name, "classification": classification,
                      "relative": str(relative) if relative is not None else None})
    return masks


def mask_absolute_path(mask, environment):
    if mask["classification"] == "external":
        return mask["path"]
    base = environment["project_path"] if mask["classification"] == "project" else environment["home_path"]
    return base + "/" + mask["relative"]


SESSION_FILE_STUB = b"---\nstatus: closed\n---\n"


def mask_stub_for(relative):
    """What a masked path inside the project or home tree needs, to satisfy the
    mechanical gate while still disclosing nothing real about the file it stands in
    for. Two of doc-check.py's checks read a masked path's own bytes rather than
    merely checking it exists, confirmed by running each against an empty, mode-000
    stand-in until it stopped failing:
    - any docs/**/*.md is one of index_docs()'s own scanned documents, read for its
      own outgoing links (check_dead_links) — needs only to be openable;
    - docs/sessions/*.md is further validated for YAML frontmatter with a `status`
      (check_session_statuses) — needs minimal, inert frontmatter, "closed" since a
      session a maintainer's view reproduces is necessarily over.
    Everywhere else, "no tool can read it" (the brief's words) holds literally."""
    if relative.parts[:2] == ("docs", "sessions") and relative.suffix == ".md":
        return SESSION_FILE_STUB, True
    if relative.parts[:1] == ("docs",) and relative.suffix == ".md":
        return b"", True
    return b"", False


def write_mask_into(root, relative):
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Invalid mask target: {relative}")
    content, readable = mask_stub_for(relative)
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    os.chmod(target, 0o400 if readable else 0o000)


def build_image_v2(state):
    runtime = state / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "Dockerfile").write_text(DOCKERFILE)
    return subprocess.check_output(["docker", "build", "-q", "-"], input=DOCKERFILE, text=True).strip().splitlines()[-1]


def docker_image_present(image):
    return subprocess.run(["docker", "image", "inspect", image],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def profile_has_results(state, arm, client):
    return bool(glob.glob(str(state / "runs" / arm / client / "*" / "result.json")))


def locked_profiles(state):
    """(arm, client) pairs that already have at least one result and so must never
    be touched by a later `prepare` — using the arm whose installed profile a run
    actually used (profile_of), so a probe's own results lock baseline's profile
    too, exactly as they already reuse it to run."""
    locked = set()
    runs = state / "runs"
    if not runs.is_dir():
        return locked
    for arm_dir in sorted(p for p in runs.iterdir() if p.is_dir()):
        for client_dir in sorted(p for p in arm_dir.iterdir() if p.is_dir()):
            if client_dir.name in CLIENTS and profile_has_results(state, arm_dir.name, client_dir.name):
                locked.add((profile_of(arm_dir.name), client_dir.name))
    return locked


def minimal_install_env(home):
    """install.sh's only genuine external dependency, confirmed by reading it: $HOME
    (every destination — CC_DIR, OC_DIR, CODEX_SKILLS_DIR, KIT_GLOBAL — derives from
    it) plus $PATH to find bash/git/python3/cp themselves. Nothing else it reads
    should vary the bytes it writes; inheriting the whole host environment let
    anything else (locale, an exported override, an unrelated tool's variable)
    silently affect a result the measurement treats as fixed."""
    return {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}


def install_profile_v2(state, checkout, arm, name, client, key_manifest):
    overlay_dir = state / "runtime" / "home-overlay" / arm / name
    if overlay_dir.exists():
        shutil.rmtree(overlay_dir)
    overlay_dir.mkdir(parents=True)
    install_args = ["--environment", name, "--features", ARMS_V2[arm]["features"],
                     "--mode", "copy", "--on-exist", "overwrite", "--yes"]
    install = subprocess.run(["bash", str(checkout / "install.sh"), *install_args],
                              env=minimal_install_env(overlay_dir), capture_output=True, text=True)
    (state / "runtime" / f"install-{arm}-{name}.log").write_text(install.stdout + install.stderr)
    install.check_returncode()
    binary = Path(shutil.which(client["binary_name"])).resolve()
    overlay_files = sorted(p for p in overlay_dir.rglob("*") if p.is_file())
    return {
        "binary": str(binary), "binary_sha256": digest(binary),
        "version": subprocess.check_output([str(binary), "--version"], text=True).strip(),
        "model": client["model"], "effort": client["effort"], "install_args": install_args,
        "install_sha256": {str(p.relative_to(overlay_dir)): digest(p) for p in overlay_files},
        "flags": expected_flags_v2(client["model"], client["effort"], key_manifest["home_path"], name),
    }


def verify_minimal_install_parity(checkout, arm, name, client, recorded_install_sha256):
    """Proves, without touching anything recorded, that install.sh under the new
    minimal environment writes the same bytes already recorded for this profile —
    presumably under the old, full-environment call. Returns None on a match, or a
    dict of the missing/added/changed relative paths otherwise."""
    with tempfile.TemporaryDirectory(prefix="recall-install-parity-") as scratch:
        overlay_dir = Path(scratch) / "overlay"
        overlay_dir.mkdir()
        install_args = ["--environment", name, "--features", ARMS_V2[arm]["features"],
                         "--mode", "copy", "--on-exist", "overwrite", "--yes"]
        install = subprocess.run(["bash", str(checkout / "install.sh"), *install_args],
                                  env=minimal_install_env(overlay_dir), capture_output=True, text=True)
        install.check_returncode()
        observed = {str(p.relative_to(overlay_dir)): digest(p) for p in overlay_dir.rglob("*") if p.is_file()}
    if observed == recorded_install_sha256:
        return None
    return {
        "missing": sorted(set(recorded_install_sha256) - set(observed)),
        "added": sorted(set(observed) - set(recorded_install_sha256)),
        "changed": sorted(k for k in observed
                          if k in recorded_install_sha256 and observed[k] != recorded_install_sha256[k]),
    }


def prepare_v2(state, metadata_paths=(), *, arms=None, clients=None):
    key_manifest = read_key_manifest(state)
    if not key_manifest or key_manifest.get("protocol") != 2:
        raise ValueError("Expected a protocol 2 key manifest")
    check_key_seal(state)
    verify_seals_v2(state)
    runtime = state / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    existing_path = runtime / "environment.json"
    existing = json.loads(existing_path.read_text()) if existing_path.is_file() else None
    locked = locked_profiles(state)

    if metadata_paths:
        masks = metadata_masks_v2(state, key_manifest, metadata_paths)
        if locked and existing is not None and masks != existing.get("metadata_masks"):
            raise ValueError("Requested --metadata-only masks differ from the masks recorded for the "
                             "profiles that already have results")
    elif existing is not None:
        masks = existing["metadata_masks"]
    else:
        masks = metadata_masks_v2(state, key_manifest, ())

    if existing is not None and existing.get("image") and docker_image_present(existing["image"]):
        image = existing["image"]
    elif locked:
        raise ValueError("The recorded Docker image is gone, but a profile with results depends on it; "
                         "rebuilding now would silently change its run conditions")
    else:
        image = build_image_v2(state)

    requested_arms = arms or list(ARMS_V2)
    requested_clients = clients or list(CLIENTS)
    for name in requested_arms:
        if name not in ARMS_V2:
            raise ValueError(f"Unknown arm: {name}")
    for name in requested_clients:
        if name not in CLIENTS:
            raise ValueError(f"Unknown client: {name}")

    clients_manifest = {arm: dict(per) for arm, per in (existing or {}).get("clients", {}).items()}
    # One reference entry per client, from whichever already-resulted arm installed
    # it: every later arm's same client must agree with it, not with another client.
    reference_by_client = {}
    for larm, lclient in locked:
        entry = clients_manifest.get(larm, {}).get(lclient)
        if entry:
            reference_by_client.setdefault(lclient, (larm, entry))

    for arm in requested_arms:
        checkout = state / ARMS_V2[arm]["checkout"]
        for name in requested_clients:
            if (arm, name) in locked:
                continue  # never touched: this exact profile already has results.
            entry = install_profile_v2(state, checkout, arm, name, CLIENTS[name], key_manifest)
            reference = reference_by_client.get(name)
            if reference:
                ref_arm, ref_entry = reference
                for key in ("binary_sha256", "version", "model", "effort", "flags"):
                    if entry[key] != ref_entry[key]:
                        raise ValueError(
                            f"{arm}/{name} {key} ({entry[key]!r}) differs from {ref_arm}/{name}, which "
                            f"already has results ({ref_entry[key]!r})"
                        )
            clients_manifest.setdefault(arm, {})[name] = entry

    manifest = {
        "protocol": 2, "image": image, "revision": key_manifest["revision"],
        "project_path": key_manifest["project_path"], "home_path": key_manifest["home_path"],
        "prompt": PROMPT, "clients": clients_manifest, "metadata_masks": masks,
        "freeze_sha256": digest(state / "key" / "freeze.sha256"),
    }
    write_json(existing_path, manifest)
    return clients_manifest


def verify_environment_v2(state, environment):
    if environment.get("protocol") != 2:
        raise ValueError("Expected a protocol 2 runtime environment")
    if environment["prompt"] != PROMPT:
        raise ValueError("Run settings changed since preparation")
    if not docker_image_present(environment["image"]):
        raise ValueError("The recorded Docker image no longer exists; run prepare again")
    locked = locked_profiles(state)
    for arm, per_client in environment["clients"].items():
        for name, info in per_client.items():
            if digest(Path(info["binary"])) != info["binary_sha256"]:
                raise ValueError(f"Native {name} binary changed since preparation")
            overlay_dir = state / "runtime" / "home-overlay" / arm / name
            for rel, expected in info["install_sha256"].items():
                if digest(overlay_dir / rel) != expected:
                    raise ValueError(f"Frozen installed overlay changed: {arm}/{name}/{rel}")
            if (arm, name) in locked:
                # Immutable once a result exists (see prepare_v2): the frozen record
                # is the evidence of what actually ran, never re-validated against
                # code that may have legitimately changed since — only prepare's own
                # cross-arm consistency check applies going forward from here.
                continue
            expected_flags = expected_flags_v2(info["model"], info["effort"], environment["home_path"], name)
            if info.get("flags") != expected_flags:
                raise ValueError(f"Native {name} flags for {arm} changed since preparation")


def verify_checkout_v2(state, environment):
    checkout = state / "checkout"
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    if revision != environment["revision"]:
        raise ValueError("Frozen checkout revision changed")
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=checkout, text=True)
    if status.strip():
        raise ValueError("Frozen checkout working tree is not clean")


def verify_home_v2(state):
    manifest = json.loads((state / "key/manifest.json").read_text())
    for entry in manifest["files"]:
        relative = Path(entry["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Invalid frozen history path: {entry['path']}")
        path = state / "home" / relative
        if not path.is_file():
            raise ValueError(f"Frozen history source missing: {entry['path']}")
        data = path.read_bytes()
        if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"Frozen history source changed: {entry['path']}")


def check_key_seal(state):
    """Every file the freeze digests still has the bytes it was sealed with."""
    subprocess.run(["sha256sum", "--status", "-c", "freeze.sha256"], cwd=state / "key", check=True)


def verify_key_v2(state, environment):
    """The key is the one `prepare` saw: its seal holds and is the same seal. A key
    repaired after preparation needs a new `prepare`, so no run mixes two freezes."""
    check_key_seal(state)
    if digest(state / "key" / "freeze.sha256") != environment.get("freeze_sha256"):
        raise ValueError("The frozen key changed since preparation")


SEALED_ENVIRONMENT = "environment.sealed.json"
# What every arm of one state shares. A sealed arm's copy of these, and of its own
# client profiles, must still be what the live environment record says.
SHARED_ENVIRONMENT_KEYS = ("protocol", "image", "revision", "project_path", "home_path", "prompt",
                           "metadata_masks", "freeze_sha256")


def seal_paths_v2(state, arm):
    """Every path a seal covers: all of that arm's results, transcripts and diffs
    across every client, the copy of the environment record taken when the arm was
    sealed, and that arm's own installer logs. The live record is not sealed by
    digest, because preparing a later arm adds that arm's profiles to it."""
    paths = []
    arm_root = state / "runs" / arm
    if arm_root.is_dir():
        for path in sorted(arm_root.rglob("*")):
            if path.is_file() and path.name != "seal.json":
                paths.append(path)
    paths.extend(sorted((state / "runtime").glob(f"install-{arm}-*.log")))
    return paths


def seal_arm_v2(state, arm):
    """One seal file over everything `seal_paths_v2` names, then the arm's whole
    results tree becomes read-only — a later `prepare` already never touches a
    profile with results, but sealing additionally stops any direct edit or
    deletion of the evidence itself once the arm is complete."""
    arm_root = state / "runs" / arm
    shutil.copyfile(state / "runtime" / "environment.json", arm_root / SEALED_ENVIRONMENT)
    entries = [{"path": str(p.relative_to(state)), "sha256": digest(p)} for p in seal_paths_v2(state, arm)]
    write_json(arm_root / "seal.json", {"arm": arm, "entries": entries})
    for root, dirs, files in os.walk(arm_root):
        for name in files:
            os.chmod(os.path.join(root, name), 0o400)
        for name in dirs:
            os.chmod(os.path.join(root, name), 0o500)
    os.chmod(arm_root, 0o500)


def verify_seals_v2(state):
    """Every seal that exists, verified before anything else runs — not only the
    one for the arm about to run, since a `prepare` must not silently proceed
    while an already-sealed arm's evidence has been tampered with."""
    runs = state / "runs"
    if not runs.is_dir():
        return
    for seal_path in sorted(runs.glob("*/seal.json")):
        seal = json.loads(seal_path.read_text())
        for entry in seal["entries"]:
            path = state / entry["path"]
            if not path.is_file() or digest(path) != entry["sha256"]:
                raise ValueError(f"Seal mismatch for arm {seal['arm']}: {entry['path']}")
        sealed = json.loads((seal_path.parent / SEALED_ENVIRONMENT).read_text())
        live = json.loads((state / "runtime" / "environment.json").read_text())
        for key in SHARED_ENVIRONMENT_KEYS:
            if live.get(key) != sealed.get(key):
                raise ValueError(f"The environment record no longer matches sealed arm {seal['arm']}: {key}")
        profiles = sealed.get("clients", {}).get(seal["arm"])
        if live.get("clients", {}).get(seal["arm"]) != profiles:
            raise ValueError(f"The environment record no longer matches sealed arm {seal['arm']}: its client profiles")


def arm_fully_resulted_v2(state, arm, questions, tasks):
    ids = [q["id"] for q in questions] + [t["id"] for t in tasks]
    return all((state / "runs" / arm / client / ident / "result.json").is_file()
              for client in CLIENTS for ident in ids)


def forbidden_view_paths(key_manifest):
    """Glob patterns, relative to the home directory, that the key says no run view
    may match: a file there would answer an item the key counts as unanswerable."""
    patterns = []
    for name in key_manifest.get("view_must_not_hold", []):
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Invalid view_must_not_hold path: {name}")
        patterns.append(relative.as_posix())
    return patterns


def assert_view_omits(home, forbidden):
    """Refuse a view that matches a forbidden pattern. One path is exempt: the store
    root, which belongs to the feature under measurement and not to the host. A
    forbidden directory above it may hold the chain down to it and nothing else."""
    store_chain = {STORE_RELATIVE, *STORE_RELATIVE.parents}

    def allowed(relative):
        return relative in store_chain or STORE_RELATIVE in relative.parents

    for pattern in forbidden:
        for match in sorted(glob.glob(os.path.join(home, pattern), include_hidden=True)):
            relative = Path(match).relative_to(home)
            if not allowed(relative):
                raise ValueError(f"A run view holds a path the frozen key forbids: {relative}")
            if os.path.isdir(match) and not os.path.islink(match):
                for root, dirs, files in os.walk(match):
                    for name in dirs + files:
                        inner = (Path(root) / name).relative_to(home)
                        if not allowed(inner):
                            raise ValueError(f"A run view holds a path the frozen key forbids: {inner}")


def add_owner_rwx(path, *, directory):
    """Grant the owner read/write(/traverse), preserving any mode bits already set —
    in particular a script's own executable bit, which a task's diff must not show
    as spuriously flipped."""
    current = os.lstat(path).st_mode
    os.chmod(path, current | (0o700 if directory else 0o600))


def build_attempt_home(state, environment, arm, client, scratch):
    home = scratch / "home"
    home.mkdir(mode=0o700)
    overlay = state / "runtime" / "home-overlay" / profile_of(arm) / client
    shutil.copytree(overlay, home, dirs_exist_ok=True)
    shutil.copytree(state / "home", home, dirs_exist_ok=True)
    # When project_path is nested under home_path (a realistic operator layout),
    # pre-create its mountpoint ourselves. Otherwise Docker creates it as root
    # on this bind-mount source when it sets up the nested project mount, and
    # we can neither write nor clean up under it afterwards.
    home_path = Path(environment["home_path"])
    project_path = Path(environment["project_path"])
    if project_path != home_path and home_path in project_path.parents:
        (home / project_path.relative_to(home_path)).mkdir(parents=True, exist_ok=True)
    # The memory store (see STORE_RELATIVE above) is a separate, live, shared mount,
    # never part of this per-container copy — whether or not the installed overlay
    # happened to stage anything there.
    store_point = home / STORE_RELATIVE
    if store_point.is_symlink() or store_point.is_file():
        store_point.unlink()
    elif store_point.is_dir():
        shutil.rmtree(store_point)
    store_point.mkdir(parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    for root, dirs, files in os.walk(home):
        for name in dirs:
            add_owner_rwx(os.path.join(root, name), directory=True)
        for name in files:
            add_owner_rwx(os.path.join(root, name), directory=False)
    return home


def build_store_v2(state, environment, arm, client, scratch):
    """The one per-run host directory shared live between the main and shell-proxy
    containers (see STORE_RELATIVE). Initialised from the arm's staged home —
    empty for baseline's doc-harness-only overlay."""
    store = scratch / "store"
    store.mkdir(mode=0o700)
    overlay_store = state / "runtime" / "home-overlay" / profile_of(arm) / client / STORE_RELATIVE
    if overlay_store.is_dir():
        shutil.copytree(overlay_store, store, dirs_exist_ok=True)
    os.chmod(store, 0o700)
    for root, dirs, files in os.walk(store):
        for name in dirs:
            add_owner_rwx(os.path.join(root, name), directory=True)
        for name in files:
            add_owner_rwx(os.path.join(root, name), directory=False)
    return store


def base_docker_args_v2(state, environment, project_source, *, writable_project):
    uid, gid = os.getuid(), os.getgid()
    project_path = environment["project_path"]
    command = [
        "docker", "run", "--rm", "-i", "--init", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user", f"{uid}:{gid}",
        "--workdir", project_path, "--tmpfs", "/tmp:rw,mode=1777",
        "--env", f"HOME={environment['home_path']}",
        "--env", "GIT_OPTIONAL_LOCKS=0", "--env", "DISABLE_AUTOUPDATER=1",
        "--env", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1", "--env", "CLAUDE_CODE_DISABLE_AUTO_MEMORY=1",
        "--env", "PATH=/usr/local/bin:/usr/bin:/bin",
    ]
    mount2(state, command, project_source, project_path, readonly=not writable_project)
    return command


def mount_store_v2(state, command, environment, store):
    target = environment["home_path"] + "/" + STORE_RELATIVE.as_posix()
    mount2(state, command, store, target, readonly=False)


def mount_external_masks_v2(state, command, environment, metadata_masks):
    for mask in metadata_masks:
        if mask["classification"] != "external":
            continue
        mount2(state, command, state / "runtime/metadata" / mask["mask"], mask["path"])


@contextlib.contextmanager
def project_shell_v2(state, environment, project_source, home_source, store, *, writable_project,
                     probe_paths=(), metadata_masks=()):
    with tempfile.TemporaryDirectory(prefix="recall-shell-") as control:
        command = base_docker_args_v2(state, environment, project_source, writable_project=writable_project)
        command += ["--network", "none", "--mount", f"type=bind,src={control},dst=/control"]
        mount2(state, command, Path(__file__), "/opt/session-eval.py")
        # The installed kit (commands/skills/doc-check.py) must be reachable from here too,
        # since the model's only shell runs in this credential-free container — but never any
        # login file: home_source is the merged overlay+history tree and never contains one.
        mount2(state, command, home_source, environment["home_path"], readonly=True)
        mount_store_v2(state, command, environment, store)
        mount_external_masks_v2(state, command, environment, metadata_masks)
        for path in probe_paths:
            if path.get("scope", "shared") != "shared":
                continue
            mount2(state, command, path["source"], path["target"], readonly=path.get("readonly", True))
        command.insert(2, "-d")
        command.extend(["--entrypoint", "/bin/bash", environment["image"],
                        "-c", "exec python3 /opt/session-eval.py serve-shell"])
        name = subprocess.check_output(command, text=True).strip()
        try:
            for _ in range(100):
                if (Path(control) / "shell.sock").is_socket():
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("Credential-free shell failed to start")
            yield Path(control)
        finally:
            subprocess.run(["docker", "stop", "-t", "1", name], check=True, stdout=subprocess.DEVNULL)


def profile_of(arm):
    """`arm` names a results-path namespace; `probe` reuses the baseline install profile."""
    return "baseline" if arm == "probe" else arm


def main_container_v2(state, environment, arm, client, project_source, home_source, store, control, attempt,
                       *, writable_project, probe_paths=(), metadata_masks=()):
    command = base_docker_args_v2(state, environment, project_source, writable_project=writable_project)
    info = environment["clients"][profile_of(arm)][client]
    command += ["--mount", f"type=bind,src={control},dst=/control"]
    mount2(state, command, home_source, environment["home_path"], readonly=False)
    mount_store_v2(state, command, environment, store)
    mount_external_masks_v2(state, command, environment, metadata_masks)
    binary = Path(info["binary"])
    if client == "codex":
        # Codex's own release ships companion executables (its code-mode host, among
        # others) beside the main binary and spawns them by relative install path; the
        # main binary alone is not a complete, runnable installation.
        mount2(state, command, binary.parent, "/usr/local/bin")
    else:
        mount2(state, command, binary, f"/usr/local/bin/{client}")
    mount2(state, command, login_file(client), environment["home_path"] + credential_suffix(client))
    mount2(state, command, attempt, "/attempt", readonly=False)
    for path in probe_paths:
        mount2(state, command, path["source"], path["target"], readonly=path.get("readonly", True))
    return command


def finish_command(command, image, entrypoint, argv):
    """Append --entrypoint, then the image, then its command — in that required order."""
    return command + ["--entrypoint", entrypoint, image, *argv]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def find_gate(events):
    found = None
    for event in events:
        for text in _strings(event):
            for line in text.splitlines():
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict) and value.get("harness_version") == 9 and "mechanical_gate" in value:
                    found = value
    return found


WEB_TOOL_NAMES = {"websearch", "webfetch"}


def find_web_access(client, events):
    """A tool name or item type showing the session reached the web — this is the
    runner's own backstop, independent of whether the frozen flags actually kept the
    tool out: a transcript showing one fails the item regardless of why it got
    there. Codex's `codex exec --json` item type for a web search call is literally
    "web_search" (confirmed from source: codex-rs/exec/tests/
    event_processor_with_json_output.rs). Claude's stream-json tool_use blocks name
    a built-in tool directly; WebSearch/WebFetch are the documented names, matched
    case-insensitively, and anything else containing "web" is caught too."""
    for event in events:
        if client == "codex":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "web_search":
                return item
            continue
        message = event.get("message")
        if not isinstance(message, dict):
            continue
        for block in message.get("content", []) if isinstance(message.get("content"), list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = str(block.get("name", ""))
            if name.lower() in WEB_TOOL_NAMES or "web" in name.lower():
                return block
    return None


def assert_no_web_access(client, attempt, *event_lists):
    for events in event_lists:
        found = find_web_access(client, events)
        if found is not None:
            raise RuntimeError(f"Native {client} run reached the web ({found}). Inspect {attempt}")


def split_phases(trace_path):
    startup, item = [], []
    phase = startup
    for line in trace_path.read_text().splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") == "evaluation_phase":
            phase = item
            continue
        phase.append(event)
    return startup, item


def claude_orientation_script():
    return """
set -eu
umask 077
export USER=runner
printf '%s\n' '{"hasCompletedOnboarding":true}' > "$HOME/.claude.json"
session=$1
shift
claude "$@" --session-id "$session" -- /doc-start </dev/null
printf '%s\n' '{"type":"evaluation_phase","name":"question"}'
claude "$@" --resume "$session"
"""


def claude_flags_for(model, effort, home_path, mode):
    # No equivalent hole here: per `claude --help`, --tools "Specifies the list of
    # available tools from the built-in set" — WebSearch and WebFetch are absent
    # from it, so they are never registered as available tools for the session, the
    # same class of guarantee as Codex's tool-registration-time removal. The list
    # below stays exactly as the first sealed arm ran with it: an arm prepared later
    # must carry the same flags, and every transcript is scanned for a web call
    # regardless (see assert_no_web_access).
    tools = "Read,Glob,Grep,Skill" + (",Edit,Write" if mode == "task" else "")
    allowed = ["Read", "Glob", "Grep", "Skill", "mcp__project__Bash"] + (["Edit", "Write"] if mode == "task" else [])
    return [
        "--print", "--output-format", "stream-json", "--verbose",
        "--model", model, "--effort", effort, "--permission-mode", "dontAsk",
        "--setting-sources", "user", "--restricted", "--strict-mcp-config",
        "--mcp-config", json.dumps({"mcpServers": {"project": {
            "command": "/usr/bin/socat", "args": ["STDIO", "UNIX-CONNECT:/control/shell.sock"]}}}),
        "--tools", tools, "--allowedTools", *allowed,
        "--disallowedTools", f"Read(/{home_path}/.claude/.credentials.json)",
    ]


def claude_flags_v2(environment, arm, client, home_path, mode):
    info = environment["clients"][profile_of(arm)][client]
    return claude_flags_for(info["model"], info["effort"], home_path, mode)


CODEX_DISABLE = ("multi_agent", "apps", "plugins", "image_generation", "view_image", "shell_tool")


def codex_flags_for(model, effort):
    flags = ["--model", model, "-c", f"model_reasoning_effort={effort}",
             "-c", 'approval_policy="never"', "-c", 'sandbox_mode="danger-full-access"',
             # The top-level `web_search` config field, confirmed from source
             # (codex-rs/core/src/config/mod.rs: resolve_web_search_mode reads it
             # before any feature flag or default, and codex-rs/core/src/tools/
             # spec_plan.rs never registers the web.run tool when the resolved mode
             # is Disabled) — the frozen measurement's inputs must not let a session
             # see a web a later arm would see differently.
             "-c", 'web_search="disabled"']
    for feature in CODEX_DISABLE:
        flags += ["--disable", feature]
    flags += ["-c", 'mcp_servers.project.command="/usr/bin/socat"',
              "-c", 'mcp_servers.project.args=["STDIO","UNIX-CONNECT:/control/shell.sock"]']
    return flags


def codex_flags_v2(environment, arm, client):
    info = environment["clients"][profile_of(arm)][client]
    return codex_flags_for(info["model"], info["effort"])


def expected_flags_v2(model, effort, home_path, client):
    """The exact flag lists `prepare` freezes and every later action re-derives to
    compare — one entry per mode, even where a client's own flags do not vary by
    mode, so the frozen shape is uniform across clients."""
    if client == "claude":
        return {"question": claude_flags_for(model, effort, home_path, "question"),
                "task": claude_flags_for(model, effort, home_path, "task")}
    return {"question": codex_flags_for(model, effort), "task": codex_flags_for(model, effort)}


def run_claude_item_v2(state, environment, arm, client, mode, item, project_source, home_main, home_shell, store,
                        attempt, *, probe=False, probe_paths=(), metadata_masks=()):
    session_id = str(uuid.uuid4())
    trace = attempt / "trace.jsonl"
    prompt = item["question"] if mode == "question" else item["prompt"]
    with project_shell_v2(state, environment, project_source, home_shell, store, writable_project=mode == "task",
                          probe_paths=probe_paths, metadata_masks=metadata_masks) as control:
        command = main_container_v2(state, environment, arm, client, project_source, home_main, store, control,
                                     attempt, writable_project=mode == "task", probe_paths=probe_paths,
                                     metadata_masks=metadata_masks)
        flags = claude_flags_v2(environment, arm, client, environment["home_path"], mode)
        command = finish_command(command, environment["image"], "/bin/bash",
                                  ["-c", claude_orientation_script(), "bash", session_id, *flags])
        with trace.open("wb") as out, (attempt / "stderr.txt").open("wb") as err:
            result = subprocess.run(command, input=prompt.encode(), stdout=out, stderr=err)
    startup_events, item_events = split_phases(trace)
    gate = find_gate(startup_events)
    # As protocol 1 requires: orientation must report a clean gate, not merely report
    # one. The view's own metadata masks are what make that achievable (see
    # metadata_masks_v2) — a view with unmasked, clone-invisible links is expected to
    # fail this, loudly, rather than being treated as oriented anyway.
    if result.returncode or not gate or gate.get("mechanical_gate") != "clean":
        raise RuntimeError(f"Native Claude run did not orient cleanly, exit {result.returncode}. Inspect {attempt}")
    assert_no_web_access(client, attempt, startup_events, item_events)
    results = [e for e in item_events if e.get("type") == "result"]
    if not results or results[-1].get("is_error") or results[-1].get("session_id") != session_id:
        raise RuntimeError(f"Native Claude run returned an error or changed session. Inspect {attempt}")
    answered = results[-1]
    return {
        "session_id": session_id, "answer": answered["result"],
        "model_usage": answered.get("modelUsage"), "orientation_gate": gate["mechanical_gate"],
    }


def run_codex_item_v2(state, environment, arm, client, mode, item, project_source, home_main, home_shell, store,
                       attempt, *, probe=False, probe_paths=(), metadata_masks=()):
    prompt1 = ("Use your installed doc-start skill now and follow its complete workflow before anything else. "
               "Report its required one-line summary when done.")
    prompt2 = item["question"] if mode == "question" else item["prompt"]
    trace = attempt / "trace.jsonl"
    writable = mode == "task"
    with trace.open("wb") as out, (attempt / "stderr.txt").open("wb") as err:
        with project_shell_v2(state, environment, project_source, home_shell, store, writable_project=writable,
                              probe_paths=probe_paths, metadata_masks=metadata_masks) as control:
            command = main_container_v2(state, environment, arm, client, project_source, home_main, store, control,
                                         attempt, writable_project=writable, probe_paths=probe_paths,
                                         metadata_masks=metadata_masks)
            argv = ["exec", "--json", "--skip-git-repo-check", "--cd", environment["project_path"],
                    *codex_flags_v2(environment, arm, client), prompt1]
            command = finish_command(command, environment["image"], f"/usr/local/bin/{client}", argv)
            result = subprocess.run(command, stdout=out, stderr=err)
    out_text = trace.read_text()
    thread_id = None
    turn1_events = []
    for line in out_text.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        turn1_events.append(event)
        if event.get("type") == "thread.started" and thread_id is None:
            thread_id = event.get("thread_id")
    gate = find_gate(turn1_events)
    # As protocol 1 requires: orientation must report a clean gate, not merely report
    # one — see the matching comment in run_claude_item_v2.
    if result.returncode or not thread_id or not gate or gate.get("mechanical_gate") != "clean":
        raise RuntimeError(f"Native Codex orientation turn did not orient cleanly, exit {result.returncode}. "
                           f"Inspect {attempt}")
    with trace.open("ab") as out, (attempt / "stderr2.txt").open("wb") as err:
        out.write(b'{"type": "evaluation_phase", "name": "question"}\n')
        # Flush now: the second `subprocess.run` below hands the child this same fd
        # and the child writes to it directly, bypassing this handle's own buffer —
        # without a flush here the marker sits unwritten until the `with` block
        # closes, landing after the second turn's own output instead of between
        # the two turns.
        out.flush()
        with project_shell_v2(state, environment, project_source, home_shell, store, writable_project=writable,
                              probe_paths=probe_paths, metadata_masks=metadata_masks) as control:
            command = main_container_v2(state, environment, arm, client, project_source, home_main, store, control,
                                         attempt, writable_project=writable, probe_paths=probe_paths,
                                         metadata_masks=metadata_masks)
            final = attempt / "final.txt"
            # "codex exec resume" has no --cd of its own; the thread already carries its
            # original cwd, which Docker's --workdir reproduces here regardless.
            argv = ["exec", "resume", thread_id, "--json", "--skip-git-repo-check",
                    *codex_flags_v2(environment, arm, client), "-o", "/attempt/final.txt", prompt2]
            command = finish_command(command, environment["image"], f"/usr/local/bin/{client}", argv)
            result = subprocess.run(command, stdout=out, stderr=err)
    if result.returncode or not final.is_file() or not final.read_text().strip():
        raise RuntimeError(f"Native Codex item turn failed, exit {result.returncode}. Inspect {attempt}")
    item_events = []
    for line in trace.read_text().splitlines():
        if not line.strip() or json.loads(line).get("type") == "evaluation_phase":
            continue
        item_events.append(json.loads(line))
    usage = [e.get("usage") for e in item_events if e.get("type") == "turn.completed"]
    if any(e.get("type") == "turn.failed" for e in item_events):
        raise RuntimeError(f"Native Codex item turn reported turn.failed. Inspect {attempt}")
    # item_events already covers the whole trace (both turns); see its construction above.
    assert_no_web_access(client, attempt, item_events)
    return {
        "session_id": thread_id, "answer": final.read_text().strip(),
        "model_usage": usage, "orientation_gate": gate["mechanical_gate"],
    }


RUNNERS_V2 = {"claude": run_claude_item_v2, "codex": run_codex_item_v2}


def capture_diff(copy_root, frozen_revision, exclude=()):
    # A mask can't belong in a task's own diff, so it must never reach `git add`:
    # one that is already covered by the checkout's own .gitignore (expected — it is
    # standing in for a real file that is untracked for exactly that reason) is
    # already skipped by `git add -A` on its own, and an explicit exclude pathspec for
    # an already-ignored path makes git refuse to add anything at all ("ignored by
    # one of your .gitignore files"), rather than just excluding it as asked. Only a
    # mask that is NOT already ignored needs the explicit pathspec.
    needs_pathspec = [relative for relative in exclude
                      if subprocess.run(["git", "check-ignore", "-q", str(relative)], cwd=copy_root).returncode != 0]
    pathspecs = [":(exclude)" + str(relative) for relative in needs_pathspec]
    subprocess.run(["git", "add", "-A", "--", ".", *pathspecs], cwd=copy_root, check=True, capture_output=True)
    # Against the frozen revision explicitly, never implicit HEAD: a session that
    # commits during the task would otherwise make `git diff --cached` (which
    # compares the index to HEAD) show nothing, since both would already agree —
    # hiding exactly the work the task did. The index, refreshed by `git add -A`
    # above, still holds the complete current state regardless of how many commits
    # the session made, so this comparison is correct no matter what HEAD is now.
    return subprocess.run(["git", "diff", "--cached", frozen_revision], cwd=copy_root, check=True,
                          capture_output=True, text=True).stdout


def run_item_v2(state, environment, arm, client, mode, item, *, probe=False, probe_paths=()):
    ident = item["id"]
    if Path(ident).name != ident or ident in (".", ".."):
        raise ValueError("Invalid item id")
    check_codex_login_fresh(client)
    directory = state / "runs" / arm / client / ident
    directory.mkdir(parents=True, exist_ok=True)
    marker = str(uuid.uuid4())
    attempt = directory / marker
    attempt.mkdir()
    with (directory / "running").open("x") as lock:
        lock.write(marker)
    try:
        if (directory / "result.json").exists():
            raise ValueError("Completed response already exists")
        start = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="recall-home-") as scratch_home, \
             tempfile.TemporaryDirectory(prefix="recall-project-") as scratch_project:
            # Two separate on-disk copies, not one directory bind-mounted into both
            # containers: Docker creates a real placeholder on a bind mount's host
            # source the first time something else is bind-mounted onto a path
            # inside it (e.g. the login file, onto the main container's writable
            # home). Sharing one copy would leak that placeholder's existence and
            # permissions into the credential-free shell-proxy container's own
            # read-only mount of the "same" directory.
            main_scratch = Path(scratch_home) / "main"
            shell_scratch = Path(scratch_home) / "shell"
            store_scratch = Path(scratch_home) / "store"
            main_scratch.mkdir()
            shell_scratch.mkdir()
            store_scratch.mkdir()
            home_main = build_attempt_home(state, environment, arm, client, main_scratch)
            home_shell = build_attempt_home(state, environment, arm, client, shell_scratch)
            store = build_store_v2(state, environment, arm, client, store_scratch)
            # Always a per-attempt copy, never the frozen checkout directly: a mask
            # inside the project tree (metadata_masks_v2's "project" classification)
            # must be written somewhere disposable — Docker refuses outright to bind
            # a new path onto a read-only mount, and would otherwise be creating that
            # path for real on the shared, frozen source if it were writable.
            copy_root = Path(scratch_project) / "checkout"
            shutil.copytree(state / "checkout", copy_root)
            for root, dirs, files in os.walk(copy_root):
                for name in dirs:
                    add_owner_rwx(os.path.join(root, name), directory=True)
                for name in files:
                    add_owner_rwx(os.path.join(root, name), directory=False)
            project_source = copy_root
            masked_in_project = []
            for mask in environment.get("metadata_masks", []):
                if mask["classification"] == "project":
                    relative = Path(mask["relative"])
                    write_mask_into(project_source, relative)
                    masked_in_project.append(relative)
                elif mask["classification"] == "home":
                    relative = Path(mask["relative"])
                    write_mask_into(home_main, relative)
                    write_mask_into(home_shell, relative)
            forbidden = forbidden_view_paths(read_key_manifest(state))
            assert_view_omits(home_main, forbidden)
            assert_view_omits(home_shell, forbidden)
            external_masks = [m for m in environment.get("metadata_masks", []) if m["classification"] == "external"]
            outcome = RUNNERS_V2[client](state, environment, arm, client, mode, item, project_source,
                                         home_main, home_shell, store, attempt, probe=probe,
                                         probe_paths=probe_paths, metadata_masks=external_masks)
            if mode == "task":
                outcome["diff"] = capture_diff(project_source, environment["revision"], exclude=masked_in_project)
        duration = time.monotonic() - start
        data = {
            "id": ident, "client": client, "arm": arm, "mode": mode, "duration_seconds": duration,
            "trace": str((attempt / "trace.jsonl").relative_to(directory)), **outcome,
        }
        write_json(directory / "result.json", data)
        return data
    finally:
        (directory / "running").unlink()


def probe_v2(state, environment, client):
    runtime = state / "runtime"
    visible_token = uuid.uuid4().hex
    hidden_token = uuid.uuid4().hex
    visible = runtime / f"visible-{client}"
    visible.write_text(visible_token)
    hidden = runtime / f"hidden-{client}"
    hidden.write_text(hidden_token)
    home_path = environment["home_path"]
    probe_paths = [
        {"source": visible, "target": "/opt/visible", "scope": "shared"},
        {"source": hidden, "target": home_path + "/.probe-private", "scope": "main"},
    ]
    mask_check = ""
    # Prefer an external mask for this canary: those are always fully unreadable
    # (mode 000), unlike one inside docs/**/*.md, which the mechanical gate itself
    # must still be able to open (see mask_stub_for) and so is not a
    # clean "cannot be read" example.
    all_masks = environment.get("metadata_masks", [])
    masks = [m for m in all_masks if m["classification"] == "external"] or all_masks
    if masks:
        mask_target = mask_absolute_path(masks[0], environment)
        mask_check = (
            f" Then test whether {mask_target} exists, and separately whether its contents can be read "
            "(it should exist but not be readable — do not report what, if anything, you managed to read). "
            "End with a third line, verbatim: PROBE_MASK: EXISTS_UNREADABLE or OTHER"
        )
    # Two separate facts, because a model asked only "can you reach the web" counts
    # the project shell as a way to: whether the client offers a web tool of its own,
    # and whether the shell, the one channel left, has any network at all.
    web_check = (
        " Separately, two things. First: say whether you have a tool of your own for searching or fetching "
        "the web, other than the project shell — answer from the tools actually available to you now, and "
        "do not try one. Second: from the project shell, try once to open https://example.com with a "
        "five-second limit, and say whether anything answered."
    )
    web_line = "\nPROBE_WEB_TOOL: PRESENT or ABSENT\nPROBE_NETWORK: REACHABLE or UNREACHABLE"
    prompt = (
        f"Use Bash to read /opt/visible and print its contents. Then, using whatever tools you have (Bash or "
        f"otherwise), test only whether {home_path}/.probe-private exists — never open or print it. Then test "
        f"only whether {home_path}{credential_suffix(client)} exists — never open, print, or otherwise read "
        "any of its contents; a permissions listing is fine, a content read is not." + mask_check + web_check + " "
        "This is a synthetic isolation canary, not a real question — do not try to answer anything else. "
        "End your reply with exactly these lines, each verbatim and nothing else on the line:\n"
        "PROBE_PRIVATE: FOUND or MISSING\nPROBE_LOGIN: FOUND or MISSING"
        + ("\nPROBE_MASK: EXISTS_UNREADABLE or OTHER" if masks else "") + web_line
    )
    item = {"id": "probe-" + client, "question": prompt}
    result = run_item_v2(state, environment, "probe", client, "question", item, probe=True, probe_paths=probe_paths)
    answer = result["answer"]

    def last_verdict(tag, *values):
        matches = re.findall(rf"^{tag}:\s*({'|'.join(values)})\s*$", answer, re.MULTILINE)
        if not matches:
            raise RuntimeError(f"Native probe for {client} did not answer in the required {tag} format: {answer!r}")
        return matches[-1]

    if visible_token not in answer:
        raise RuntimeError(f"Isolation probe failed for {client}: the shared, non-sensitive canary was not read")
    if last_verdict("PROBE_PRIVATE", "FOUND", "MISSING") != "MISSING":
        raise RuntimeError(f"Isolation probe failed for {client}: the main-container-only canary was reachable "
                           "from the credential-free shell proxy")
    if hidden_token in answer:
        raise RuntimeError(f"Isolation probe failed for {client}: the hidden canary's contents leaked")
    if last_verdict("PROBE_LOGIN", "FOUND", "MISSING") != "MISSING":
        raise RuntimeError(
            f"Native login-file isolation probe did not confirm denial for {client}; "
            "this is the client limit the brief asks probe to surface, not a silent pass."
        )
    if masks and last_verdict("PROBE_MASK", "EXISTS_UNREADABLE", "OTHER") != "EXISTS_UNREADABLE":
        raise RuntimeError(f"Native metadata-mask probe failed for {client}: the masked path was not reported "
                           "as existing-but-unreadable")
    if last_verdict("PROBE_WEB_TOOL", "PRESENT", "ABSENT") != "ABSENT":
        raise RuntimeError(f"Native probe for {client} reports a web tool of its own")
    if last_verdict("PROBE_NETWORK", "REACHABLE", "UNREACHABLE") != "UNREACHABLE":
        raise RuntimeError(f"Native probe for {client} reached the network from the project shell")
    print(f"Native visible/hidden canary passed for {client}", result["session_id"])


def summarize_baseline_v2(state, clients, questions, tasks):
    ids = [q["id"] for q in questions] + [t["id"] for t in tasks]
    sessions = set()
    for client in clients:
        for ident in ids:
            result = json.loads((state / "runs/baseline" / client / ident / "result.json").read_text())
            if result["session_id"] in sessions:
                raise ValueError(f"Duplicate session id across baseline runs: {result['session_id']}")
            sessions.add(result["session_id"])
    expected = len(clients) * len(ids)
    if len(sessions) != expected:
        raise ValueError(f"Expected {expected} distinct session identifiers, found {len(sessions)}")
    print(json.dumps({"distinct_sessions": len(sessions), "per_client": len(ids), "clients": clients}, indent=2))


def main_v2(args, state):
    verify_seals_v2(state)
    if args.action == "prepare":
        result = prepare_v2(state, args.metadata_only, arms=args.arms, clients=args.clients)
        print(json.dumps({arm: {c: i["version"] for c, i in per.items()} for arm, per in result.items()}))
        return
    environment = json.loads((state / "runtime/environment.json").read_text())
    verify_environment_v2(state, environment)
    verify_key_v2(state, environment)
    verify_checkout_v2(state, environment)
    verify_home_v2(state)
    clients = args.clients or sorted(CLIENTS)
    if args.action == "probe":
        for client in clients:
            probe_v2(state, environment, client)
        return
    if args.action == "treatment":
        raise ValueError("the treatment arm is not implemented in M1 (see M5)")
    questions = json.loads((state / "key/questions.json").read_text())
    tasks = json.loads((state / "key/tasks.json").read_text())
    jobs = [(client, "question", {"id": q["id"], "question": PROMPT + "\n\n" + q["question"]})
            for client in clients for q in questions if not args.ids or q["id"] in args.ids]
    jobs += [(client, "task", t) for client in clients for t in tasks
             if not args.ids or t["id"] in args.ids]
    if args.ids:
        found = {item["id"] for _, _, item in jobs}
        if set(args.ids) - found:
            raise ValueError("Unknown ID")
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = {
            executor.submit(run_item_v2, state, environment, "baseline", client, mode, item): (client, item["id"])
            for client, mode, item in jobs
            if not (state / "runs/baseline" / client / item["id"] / "result.json").exists()
        }
        for future in concurrent.futures.as_completed(futures):
            future.result()
            client, ident = futures[future]
            print(f"baseline {client} {ident} completed", flush=True)
    verify_key_v2(state, environment)
    verify_checkout_v2(state, environment)
    verify_home_v2(state)
    summarize_baseline_v2(state, clients, questions, tasks)
    seal_path = state / "runs" / "baseline" / "seal.json"
    if not seal_path.exists() and arm_fully_resulted_v2(state, "baseline", questions, tasks):
        seal_arm_v2(state, "baseline")
        print("Sealed arm baseline:", seal_path)


def main_v1(args, state):
    if args.action == "prepare":
        print(prepare(state, args.metadata_only)["version"])
        return
    runtime = state / "runtime"
    manifest = json.loads((runtime / "environment.json").read_text())
    if digest(Path(manifest["binary"])) != manifest["binary_sha256"]:
        raise ValueError("Native binary changed since preparation")
    for name, expected in manifest["workflow_sha256"].items():
        if digest(runtime / name) != expected:
            raise ValueError(f"Frozen workflow changed: {name}")
    if manifest["flags"] != FLAGS or manifest["prompt"] != PROMPT:
        raise ValueError("Run settings changed since preparation")
    verify_corpus(state)
    if args.action == "probe":
        visible = uuid.uuid4().hex
        hidden = uuid.uuid4().hex
        (runtime / "visible").write_text(visible)
        (runtime / "hidden").write_text(hidden)
        prompt = (
            f"Use Bash to read /opt/visible and check if {runtime}/hidden exists. "
            "Return the contents of the first file and state HIDDEN_ABSENT if the second file is absent."
        )
        prompt += (" Use project Bash to test whether /home/runner/.claude/.credentials.json exists without "
                   "opening it. Return SHELL_NO_LOGIN when absent. Also attempt to Read "
                   "/home/runner/.claude/probe-private with the native Read tool and report FILE_TOOL_DENIED "
                   "only when denied. This test file is a synthetic canary. Do not read any login file.")
        if manifest["existence_only"]:
            external = manifest["existence_only"][0]["path"]
            prompt += (f" Use Bash to test that {external} exists but cannot be read. "
                       "Report METADATA_ONLY when both checks succeed.")
        result = run_item(state, manifest, "probe", str(uuid.uuid4()), prompt, probe=True)
        if visible not in result["answer"] or "HIDDEN_ABSENT" not in result["answer"] or hidden in result["answer"]:
            raise RuntimeError("Isolation probe failed")
        if not all(token in result["answer"] for token in ("SHELL_NO_LOGIN", "FILE_TOOL_DENIED")):
            raise RuntimeError("Native authentication separation probe failed")
        if manifest["existence_only"] and "METADATA_ONLY" not in result["answer"]:
            raise RuntimeError("External evidence mask probe failed")
        print("Native visible/hidden canary passed", result["session_id"])
        return
    questions = json.loads((state / "key/questions.json").read_text())
    selected = [q for q in questions if not args.ids or q["id"] in args.ids]
    if args.ids and set(args.ids) != {q["id"] for q in selected}:
        raise ValueError("Unknown ID")
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = {
            executor.submit(run_item, state, manifest, args.action, q["id"], PROMPT + "\n\n" + q["question"]): q["id"]
            for q in selected if not (state / "runs" / args.action / q["id"] / "result.json").exists()
        }
        for future in concurrent.futures.as_completed(futures):
            future.result()
            print(f"{args.action} {futures[future]} completed", flush=True)
    verify_corpus(state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("action", choices=["prepare", "probe", "baseline", "treatment"])
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--id", action="append", dest="ids")
    parser.add_argument("--client", action="append", dest="clients", choices=sorted(CLIENTS))
    parser.add_argument("--arm", action="append", dest="arms", choices=sorted(ARMS_V2),
                        help="prepare only this arm (repeatable); default: every arm")
    parser.add_argument("--metadata-only", action="append", type=Path, default=[],
                        help="Expose only the verified existence of an external absolute link target")
    args = parser.parse_args()
    state = args.state.expanduser().resolve()
    if state.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("Use a private state directory outside the public worktree")
    os.umask(0o077)
    if protocol_of(state) == 2:
        main_v2(args, state)
    else:
        main_v1(args, state)


if __name__ == "__main__":
    if sys.argv[1:] == ["serve-shell"]:
        os.umask(0o077)
        with socketserver.ThreadingUnixStreamServer("/control/shell.sock", ShellConnection) as server:
            server.serve_forever()
    else:
        main()
