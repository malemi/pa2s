#!/usr/bin/env bash
# /ai-budget moves the installed agents between the renderings an install put
# beside the kit: it records the level, re-points each link or re-copies each
# copy, and logs every move. A copy install switches with the checkout gone.
set -euo pipefail
unset PA2S_HOME MRCALL_KIT_HOME

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }

mkdir -p "$TEST_ROOT/bin"
cat > "$TEST_ROOT/bin/crontab" <<'CRON'
#!/bin/sh
case "$1" in
  -l) if [ -f "$HOME/.test-crontab" ]; then cat "$HOME/.test-crontab"; else echo "no crontab for fixture" >&2; exit 1; fi ;;
  -) cat > "$HOME/.test-crontab" ;;
  *) exit 2 ;;
esac
CRON
chmod +x "$TEST_ROOT/bin/crontab"
export PATH="$TEST_ROOT/bin:$PATH"

install_kit() { # $1=home $2=mode $3=the kit to install from
  HOME="$1" "$3/install.sh" --environment both \
    --features doc-harness,orchestration,workers --mode "$2" --on-exist skip --yes >/dev/null
}
ai_budget() { # $1=home, then the arguments → the installed script, run as the command runs it
  HOME="$1" python3 "$1/.config/pa2s/ai-budget.py" "${@:2}"
}
selected() { # $1=runtime $2=budget $3=role → the model models.json holds
  python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["runtimes"][sys.argv[2]][sys.argv[3]]["roles"][sys.argv[4]]["model"])' \
    "$KIT_DIR/shared/roles/models.json" "$1" "$2" "$3"
}
last_log() { # $1=home $2=path → the install log's last "mode<TAB>source" for the path
  D="$2" awk -F'\t' '$3 == ENVIRON["D"] { l = $2 "\t" $4 } END { print l }' "$1/.config/pa2s/installed.tsv"
}
state() { # $1=home → everything a switch may change
  local f
  cat "$1/.config/pa2s/budget" 2>/dev/null || echo "(no budget file)"
  cksum < "$1/.config/pa2s/installed.tsv"
  for f in "$1"/.claude/agents/*.md "$1"/.config/opencode/agents/*.md; do
    if [[ -L "$f" ]]; then echo "$f -> $(readlink "$f")"; else echo "$f $(cksum < "$f")"; fi
  done
}

check_level() { # $1=home $2=mode $3=level $4=the kit the links point into
  local pair runtime dir f name rendering
  [[ "$(cat "$1/.config/pa2s/budget")" == "$3" ]] || fail "$2: the budget file does not say $3"
  for pair in claude:.claude/agents opencode:.config/opencode/agents; do
    runtime="${pair%%:*}" ; dir="$1/${pair#*:}"
    for f in "$dir"/*.md; do
      name="$(basename "$f" .md)"
      rendering="$1/.config/pa2s/agents/$runtime/$3/$name.md"
      cmp -s "$f" "$rendering" || fail "$2: $f is not the $3 rendering"
      if [[ "$2" == symlink ]]; then
        [[ -L "$f" && "$(readlink "$f")" == "$4/$runtime/agents/$3/$name.md" ]] \
          || fail "symlink: $f does not link to the kit's $3 rendering"
        [[ "$(last_log "$1" "$f")" == "symlink"$'\t'"$4/$runtime/agents/$3/$name.md" ]] \
          || fail "symlink: the install log does not record $f as it now is"
      else
        [[ ! -L "$f" ]] || fail "copy: $f became a link"
        [[ "$(last_log "$1" "$f")" == "copy"$'\t'* ]] \
          || fail "copy: the install log does not record $f as a copy"
      fi
    done
  done
}

# ── copy mode: a switch reads nothing from the checkout (AC9) ─────────────
home="$TEST_ROOT/copy-home" ; mkdir -p "$home"
mkdir -p "$TEST_ROOT/kit-copy"
tar -C "$KIT_DIR" --exclude=.git -cf - . | tar -C "$TEST_ROOT/kit-copy" -xf -
install_kit "$home" copy "$TEST_ROOT/kit-copy"
mv "$TEST_ROOT/kit-copy" "$TEST_ROOT/kit-moved-away"
before="$(state "$home")"
paths_before="$(find "$home" -print | sort)"
for flag in -h --help; do
  ai_budget "$home" "$flag" > "$TEST_ROOT/out" 2> "$TEST_ROOT/err" || fail "budget $flag failed"
  grep -q '^usage: ai-budget' "$TEST_ROOT/out" || fail "budget $flag did not show usage"
  grep -qF 'refresh --if-stale' "$TEST_ROOT/out" || fail "budget $flag did not describe refresh options"
  [[ ! -s "$TEST_ROOT/err" ]] || fail "budget $flag wrote to stderr"
  ai_budget "$home" --report "$flag" > "$TEST_ROOT/out" 2> "$TEST_ROOT/err" || fail "report $flag failed"
  grep -q '^usage: ai-budget' "$TEST_ROOT/out" || fail "report $flag did not show usage"
  [[ ! -s "$TEST_ROOT/err" ]] || fail "report $flag wrote to stderr"
done
[[ "$(state "$home")" == "$before" && "$(find "$home" -print | sort)" == "$paths_before" ]] \
  || fail "budget help changed the installed state"
for level in low high medium; do
  ai_budget "$home" "$level" > "$TEST_ROOT/out" || fail "copy: switching to $level failed with the checkout gone"
  check_level "$home" copy "$level" ""
done
before="$(state "$home")"
ai_budget "$home" medium >/dev/null
[[ "$(state "$home")" == "$before" ]] || fail "unchanged switch added to the manifest"
echo "copy mode switches between installed renderings with the checkout gone: PASS"

python3 - "$home/.config/pa2s/installed.tsv" <<'CHECK'
from pathlib import Path
import hashlib, json, stat, sys
latest={}
for line in Path(sys.argv[1]).read_text().splitlines():
    fields=line.split('\t')
    latest[fields[2]]=fields
for name,fields in latest.items():
    path=Path(name)
    if path.parent.name == 'agents' and path.suffix == '.md':
        records=[[".",stat.S_IFREG,stat.S_IMODE(path.stat().st_mode),hashlib.sha256(path.read_bytes()).hexdigest()]]
        expected=hashlib.sha256(json.dumps(records,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()
        assert len(fields)==6 and fields[5]==expected, name
print('budget switch retains exact copied-agent ownership digest: PASS')
CHECK

# Emulate an operator edit while the replacement file is being staged by the
# real installed command. The exact final pre-replace ownership check must fail.
python3 - "$home" "$TEST_ROOT" <<'STAGING'
import os
from pathlib import Path
import subprocess
import sys

home, base = map(Path, sys.argv[1:])
target = home / ".config/opencode/agents/reviewer.md"
manifest = home / ".config/pa2s/installed.tsv"
old = target.read_bytes()
assert old != (home / ".config/pa2s/agents/opencode/low/reviewer.md").read_bytes()

def record():
    return [line for line in manifest.read_text().splitlines() if line.split("\t")[2] == str(target)][-1]

before = record()
module = base / "edit-during-staging"
module.mkdir()
(module / "sitecustomize.py").write_text("""
import os
from pathlib import Path
import tempfile

target = Path(os.environ['BUDGET_EDIT_TARGET'])
original_mkstemp, original_fsync = tempfile.mkstemp, os.fsync
staged = set()
def mkstemp(*args, **kwargs):
    fd, path = original_mkstemp(*args, **kwargs)
    if Path(path).parent == target.parent and Path(path).name.startswith('.' + target.name + '.'):
        staged.add(fd)
    return fd, path
def fsync(fd):
    original_fsync(fd)
    if fd in staged:
        staged.remove(fd)
        target.write_bytes(target.read_bytes() + b'\\noperator edit during staging\\n')
tempfile.mkstemp, os.fsync = mkstemp, fsync
""")
env = dict(os.environ, HOME=str(home), PYTHONPATH=str(module), BUDGET_EDIT_TARGET=str(target))
p = subprocess.run([sys.executable, str(home / ".config/pa2s/ai-budget.py"), "low"],
                   text=True, capture_output=True, env=env, timeout=30)
assert p.returncode == 0, (p.stdout, p.stderr)
assert "changed since installation; left alone" in p.stdout, p.stdout
assert target.read_bytes() == old + b"\noperator edit during staging\n"
assert record() == before
assert not (home / ".config/pa2s/.ai-budget-pending.json").exists()
assert (home / ".config/pa2s/budget").read_text().strip() == "low"
print("installed switch preserves an edit made during atomic staging: PASS")
STAGING

# ── symlink mode: a switch re-points each link into the checkout ──────────
home="$TEST_ROOT/symlink-home" ; mkdir -p "$home"
install_kit "$home" symlink "$KIT_DIR"
ai_budget "$home" high > "$TEST_ROOT/out"
check_level "$home" symlink high "$KIT_DIR"
grep -q '^Budget: high (was medium)$' "$TEST_ROOT/out" || fail "symlink: the switch does not say what changed"
grep -q '^Claude Code: the next delegation runs on these models' "$TEST_ROOT/out" \
  || fail "the switch does not say when Claude Code picks it up"
grep -q '^OpenCode: an OpenCode started from now on runs on these models; one already running keeps its old models, in new sessions too' "$TEST_ROOT/out" \
  || fail "the switch does not say when OpenCode picks it up"
# These optional debug subcommands belong to OpenCode 1, not the v2 API.
if command -v opencode >/dev/null 2>&1 &&
   [[ "$(opencode --version)" =~ ^(opencode[[:space:]]v|v)?1\. ]]; then
  mkdir -p "$home/work"
  for level in low high; do
    ai_budget "$home" "$level" >/dev/null
    got="$(cd "$home/work" && HOME="$home" opencode debug agent verify < /dev/null 2>/dev/null \
      | python3 -c 'import json, sys; m = json.load(sys.stdin)["model"]; print(m["providerID"] + "/" + m["modelID"])')"
    [[ "$got" == "$(selected opencode "$level" verify)" ]] \
      || fail "after ai-budget $level, OpenCode resolves verify to $got"
  done
  echo "OpenCode resolves verify to the switched level's model: PASS"
else
  echo "SKIP: OpenCode 1 debug agent probe is unavailable for this client; installed model checks still run"
fi
before="$(state "$home")"
source_before="$(cksum < "$KIT_DIR/claude/agents/high/reviewer.md")"
if ai_budget "$home" refresh > "$TEST_ROOT/out" 2>&1; then fail "symlink refresh went ahead"; fi
grep -q 'cannot refresh a symlink installation' "$TEST_ROOT/out" || fail "symlink refresh refusal missing"
[[ "$(state "$home")" == "$before" && "$(cksum < "$KIT_DIR/claude/agents/high/reviewer.md")" == "$source_before" ]] \
  || fail "symlink refresh changed files or manifest"
echo "symlink mode re-points each agent and logs it; refresh refuses: PASS"

# ── an unknown level, or a missing rendering, changes nothing ─────────────
before="$(state "$home")"
if ai_budget "$home" lavish > "$TEST_ROOT/out" 2>&1; then fail "an unknown level was accepted"; fi
grep -q "'lavish' is not a budget; use one of low, medium, high. Nothing was changed." "$TEST_ROOT/out" \
  || fail "an unknown level is refused without saying why"
[[ "$(state "$home")" == "$before" ]] || fail "an unknown level changed something"
mv "$home/.config/pa2s/agents/claude/medium/execute.md" "$TEST_ROOT/set-aside"
if ai_budget "$home" medium > "$TEST_ROOT/out" 2>&1; then fail "a switch with a rendering missing went ahead"; fi
grep -q "execute.md: no medium rendering" "$TEST_ROOT/out" || fail "a missing rendering is not named"
[[ "$(state "$home")" == "$before" ]] || fail "a switch with a rendering missing changed something"
mv "$TEST_ROOT/set-aside" "$home/.config/pa2s/agents/claude/medium/execute.md"
echo "an unknown level and a missing rendering change nothing, and say why: PASS"

# ── agents linked into a checkout that is gone cannot switch ──────────────
# The script is a copy here and the OpenCode agents are links: mixed modes, as
# separate runs install them. (A symlink install's script is itself a link into
# the checkout, so it goes with it.)
gone="$TEST_ROOT/gone-home" ; mkdir -p "$gone" "$TEST_ROOT/kit-linked"
tar -C "$KIT_DIR" --exclude=.git -cf - . | tar -C "$TEST_ROOT/kit-linked" -xf -
HOME="$gone" "$TEST_ROOT/kit-linked/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist skip --yes >/dev/null
HOME="$gone" "$TEST_ROOT/kit-linked/install.sh" --environment opencode --features orchestration,workers \
  --mode symlink --on-exist skip --yes >/dev/null
mv "$TEST_ROOT/kit-linked" "$TEST_ROOT/kit-linked-moved"
before_gone="$(state "$gone")"
if ai_budget "$gone" low > "$TEST_ROOT/out" 2>&1; then fail "a switch into a missing checkout went ahead"; fi
grep -q "its low rendering links to $TEST_ROOT/kit-linked/.*, which is gone" "$TEST_ROOT/out" \
  || fail "a missing checkout is not named"
[[ "$(state "$gone")" == "$before_gone" ]] || fail "a switch into a missing checkout changed something"
echo "agents linked into a checkout that is gone refuse to switch, and say why: PASS"

# ── a file the operator put at an agent's path is left alone ─────────────
printf -- '---\nname: verify\ndescription: mine\nmodel: my-own\n---\n' > "$TEST_ROOT/mine.md"
ln -sfn "$TEST_ROOT/mine.md" "$home/.claude/agents/verify.md"
ai_budget "$home" low > "$TEST_ROOT/out"
[[ "$(readlink "$home/.claude/agents/verify.md")" == "$TEST_ROOT/mine.md" ]] || fail "the operator's verify was replaced"
grep -qE "^  verify +my-own +\(not the kit's file any more: left alone\)$" "$TEST_ROOT/out" \
  || fail "the operator's file is not listed as left alone"
[[ "$(readlink "$home/.claude/agents/execute.md")" == "$KIT_DIR/claude/agents/low/execute.md" ]] \
  || fail "the kit's other agents did not switch"
echo "an operator's file at an agent's path is left alone and listed: PASS"

# ── what an --on-exist backup install moved aside still comes back ───────
# A switch replaces the kit's file, not the operator's: the backup the install
# recorded stays the one uninstall --restore-backups puts back.
for mode in copy symlink; do
  home="$TEST_ROOT/$mode-backup-home" ; mkdir -p "$home/.claude/agents"
  printf -- '---\nname: verify\ndescription: mine\nmodel: my-own\n---\nmine\n' > "$home/.claude/agents/verify.md"
  cp "$home/.claude/agents/verify.md" "$TEST_ROOT/$mode-mine"
  HOME="$home" "$KIT_DIR/install.sh" --environment claude --features doc-harness \
    --mode "$mode" --on-exist backup --yes >/dev/null
  ai_budget "$home" high >/dev/null
  HOME="$home" "$KIT_DIR/uninstall.sh" --yes --restore-backups >/dev/null
  cmp -s "$home/.claude/agents/verify.md" "$TEST_ROOT/$mode-mine" \
    || fail "$mode: after a switch, uninstall --restore-backups did not put the operator's verify.md back"
done
echo "after a switch, uninstall still restores what a backup install moved aside: PASS"

# ── the command's form puts every outcome on stdout ───────────────────────
# OpenCode hands a command only the stdout of its shell line, and ignores the
# exit status, so the form /ai-budget runs must say everything there.
home="$TEST_ROOT/report-home" ; mkdir -p "$home"
install_kit "$home" symlink "$KIT_DIR"
for runtime_dir in .claude/commands .config/opencode/commands; do
  grep -qF 'ai-budget.py" --report $ARGUMENTS`' "$home/$runtime_dir/pa2s-models.md" \
    || fail "the installed $runtime_dir/pa2s-models.md does not run the script with --report"
done
before="$(state "$home")"
report() { # $1=what, then the arguments → stdout must say it, stderr stay empty, exit 0
  local what="$1"; shift
  ai_budget "$home" --report "$@" > "$TEST_ROOT/out" 2> "$TEST_ROOT/err" || fail "--report $*: exited non-zero"
  [[ ! -s "$TEST_ROOT/err" ]] || fail "--report $*: wrote to stderr"
  grep -q "$what" "$TEST_ROOT/out" || fail "--report $*: stdout does not say '$what'"
}
report "'extreme' is not a budget; use one of low, medium, high. Nothing was changed." extreme
report "usage: ai-budget" low high
mv "$home/.config/pa2s/agents/opencode/high/plan.md" "$TEST_ROOT/parked"
report "plan.md: no high rendering" high
grep -q -- "--on-exist overwrite" "$TEST_ROOT/out" || fail "--report: the refusal's advice is missing"
mv "$TEST_ROOT/parked" "$home/.config/pa2s/agents/opencode/high/plan.md"
[[ "$(state "$home")" == "$before" ]] || fail "--report: a refused switch changed something"
report "^Budget: medium"
echo lavish > "$home/.config/pa2s/budget"
report "says 'lavish', which is not one of low, medium, high"
rm "$home/.config/pa2s/budget"
echo "the command's form reports every outcome on stdout: PASS"

# ── the status ─────────────────────────────────────────────────────────────
home="$TEST_ROOT/status-home" ; mkdir -p "$home"
install_kit "$home" symlink "$KIT_DIR"
ai_budget "$home" > "$TEST_ROOT/out"
grep -q '^Budget: medium (the default: .* is absent)$' "$TEST_ROOT/out" || fail "status: the default budget is not shown"
for role in execute verify reviewer debugger; do
  grep -qE "^  $role +$(selected claude medium "${role/reviewer/review}")\$" "$TEST_ROOT/out" \
    || fail "status: Claude Code's $role does not show its medium model"
done
ai_budget "$home" low >/dev/null
ai_budget "$home" > "$TEST_ROOT/out"
grep -q "^Budget: low ($home/.config/pa2s/budget)\$" "$TEST_ROOT/out" || fail "status: the switched budget is not shown"
grep -qE "^  verify +$(selected opencode low verify)\$" "$TEST_ROOT/out" || fail "status: OpenCode's verify does not show its low model"
echo "the status shows the budget and each agent's model: PASS"

# ── installed refresh: local catalogue, offline cache, edited files ─────────
python3 - "$KIT_DIR" "$TEST_ROOT" <<'PY'
import datetime
import fcntl
import hashlib
import http.server
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import threading

kit_source, base = map(Path, sys.argv[1:])
home = base / "refresh-home"
home.mkdir()
kit = home / ".config/pa2s"
manifest = kit / "installed.tsv"
models = kit / "models.json"
foreign = home / ".claude/agents/reviewer.md"
foreign.parent.mkdir(parents=True)
original = b"---\nname: reviewer\nmodel: operator-model\n---\noriginal body\n"
foreign.write_bytes(original)
env = dict(os.environ, HOME=str(home), OPENROUTER_API_KEY="")
env.pop("OPENROUTER_API_KEY")

def run(args, *, success=True, changes=None):
    p = subprocess.run(list(map(str, args)), env=env | (changes or {}), text=True, capture_output=True, timeout=120)
    assert (p.returncode == 0) == success, (args, p.returncode, p.stdout, p.stderr)
    return p.stdout + p.stderr

install = [kit_source / "install.sh", "--environment", "both", "--features", "doc-harness,orchestration,workers",
           "--mode", "copy", "--on-exist", "backup", "--yes"]
run(install)
budget = [sys.executable, kit / "ai-budget.py"]
route_file = base / "model-routes"
opencode = base / "bin/opencode"
opencode.write_text('#!/bin/sh\n[ "$1" = models ] || exit 2\ncat "$BUDGET_ROUTES"\n')
opencode.chmod(0o755)
env["BUDGET_ROUTES"] = str(route_file)

def world(version):
    entries = []
    for name, price, intellect, coding in ((f"anthropic/claude-local-low-{version}", 4, 45, 56),
                                             (f"anthropic/claude-local-high-{version}", 18, 88, 60),
                                             (f"vendor/local-plan-{version}", 2, 65, 58)):
        entries.append({"id": name, "context_length": 200000, "supported_parameters": ["tools"],
                        "pricing": {"prompt": str(price / 5 / 1000000), "completion": str(price / 1000000)},
                        "benchmarks": {"artificial_analysis": {"intelligence_index": intellect, "coding_agent_index": coding}}})
    route_file.write_text("\n".join("openrouter/" + entry["id"] for entry in entries) + "\n")
    return json.dumps({"data": entries}).encode()

class Catalogue(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests += 1
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.server.catalogue)
    def log_message(self, *args):
        pass

class Server:
    def __init__(self, data):
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Catalogue)
        self.httpd.catalogue = data
        self.httpd.requests = 0
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        env["PA2S_OPENROUTER_API"] = f"http://127.0.0.1:{self.httpd.server_port}/api/v1"
    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()

def files():
    return sorted(list((kit / "agents").glob("*/*/*.md")) + list((home / ".claude/agents").glob("*.md"))
                  + list((home / ".config/opencode/agents").glob("*.md")))

def snapshot():
    return {p: p.read_bytes() for p in files()}

def record_state():
    return snapshot(), manifest.read_bytes(), models.read_bytes(), (kit / "budget").read_bytes() if (kit / "budget").exists() else None

def current(path):
    return next(line.split(b":", 1)[1].strip().decode() for line in path.read_bytes().splitlines() if line.startswith(b"model:"))

def selection():
    return json.loads(models.read_text())

def digest(path):
    return hashlib.sha256(json.dumps([[".", stat.S_IFREG, stat.S_IMODE(path.stat().st_mode),
             hashlib.sha256(path.read_bytes()).hexdigest()]], ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()

def entries():
    result = {}
    for line in manifest.read_text().splitlines():
        fields = line.split("\t")
        result[Path(fields[2])] = fields
    return result

def check_owned(exclude=()):
    records = entries()
    for path in files():
        if path not in exclude:
            assert records[path][5] == digest(path), path

def check_budget(level, exclude=()):
    for runtime, directory in (("claude", home / ".claude/agents"), ("opencode", home / ".config/opencode/agents")):
        for path in directory.glob("*.md"):
            if path not in exclude:
                assert path.read_bytes() == (kit / "agents" / runtime / level / path.name).read_bytes(), path

before = snapshot()
# A scheduled refresh while another mutation holds the lock may report busy,
# but must not recreate a removed log or alter any agent file.
before_log = manifest.read_bytes()
with (kit / ".ai-budget.lock").open("a+b") as lock:
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    unreachable = {"PA2S_OPENROUTER_API": "http://127.0.0.1:1/api/v1"}
    out = run(budget + ["refresh", "--if-stale"], changes=unreachable)
    assert "in progress" in out
    assert not (kit / "ai-budget.log").exists()
    (kit / "ai-budget.log").write_text("previous log\n")
    out = run(budget + ["refresh"], success=False, changes=unreachable)
    assert "in progress" in out and "in progress" in (kit / "ai-budget.log").read_text()
assert snapshot() == before and manifest.read_bytes() == before_log

server = Server(world(1))
try:
    run(budget + ["refresh"])
    assert server.httpd.requests == 1
    assert current(foreign) == "claude-local-high-1"
    assert current(home / ".config/opencode/agents/plan.md") == "openrouter/vendor/local-plan-1"
    for path, data in before.items():
        def without_model(value):
            return [line for line in value.splitlines(keepends=True) if not line.startswith(b"model:")]
        assert without_model(path.read_bytes()) == without_model(data), path
    check_owned()
    previous = record_state()
    run(budget + ["refresh", "--if-stale"])
    assert server.httpd.requests == 1 and record_state() == previous
    for runtime, invalid_id in (("claude", "#invalid"), ("opencode", "openrouter/vendor/#invalid")):
        invalid = selection()
        invalid["runtimes"][runtime]["medium"]["roles"]["review"]["model"] = invalid_id
        models.write_text(json.dumps(invalid) + "\n")
        unchanged = record_state()
        out = run(budget + ["refresh", "--if-stale"], success=False)
        assert "saved selection has invalid model" in out
        assert server.httpd.requests == 1 and record_state() == unchanged
        models.write_bytes(previous[2])
    invalid_catalogue = json.loads(server.httpd.catalogue)
    invalid_catalogue["data"][1]["id"] = "anthropic/#invalid"
    server.httpd.catalogue = json.dumps(invalid_catalogue).encode()
    out = run(budget + ["refresh"], success=False)
    assert "invalid model id" in out and record_state() == previous
    server.httpd.catalogue = b'{"data":['
    run(budget + ["refresh"], success=False)
    assert record_state() == previous
    server.httpd.catalogue = b'{"data":[]}'
    run(budget + ["refresh"], success=False)
    assert record_state() == previous
finally:
    server.close()

run(budget + ["refresh"], success=False)
assert record_state() == previous
run(install)
assert models.read_bytes() == previous[2]
assert current(foreign) != "claude-local-high-1"
run(budget + ["refresh", "--if-stale"])
assert snapshot() == previous[0]
assert not list(foreign.parent.glob("reviewer.md.bak.*"))
assert foreign.with_suffix(".md.bak").read_bytes() == original
check_owned()
for level in ("low", "high", "medium"):
    run(budget + [level])
    check_budget(level)
    check_owned()

edited = home / ".claude/agents/debugger.md"
edited.write_bytes(edited.read_bytes() + b"\noperator edit\n")
edit = edited.read_bytes()
run(budget + ["refresh", "--if-stale"])
run(budget + ["high"])
assert edited.read_bytes() == edit
check_budget("high", (edited,))
rendering = kit / "agents/claude/low/execute.md"
rendered = rendering.read_bytes()
rendering.write_bytes(rendered + b"\noperator rendering edit\n")
run(budget + ["refresh", "--if-stale"])
assert rendering.read_bytes().endswith(b"operator rendering edit\n")
prior = record_state()
run(budget + ["low"], success=False)
assert record_state() == prior
rendering.write_bytes(rendered)

old = selection()
old["as_of"]["opencode"] = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
models.write_text(json.dumps(old) + "\n")
old_opencode = {p: p.read_bytes() for p in files() if "opencode" in p.parts}
server = Server(world(2))
try:
    stub_path = base / "no-opencode"
    stub_path.mkdir()
    shutil.copy(base / "bin/crontab", stub_path / "crontab")
    no_opencode = {"PATH": str(stub_path)}
    out = run(budget + ["refresh"], changes=no_opencode)
    assert "keeping previous selection" in out
    refreshed = selection()
    assert refreshed["runtimes"]["opencode"] == old["runtimes"]["opencode"]
    assert refreshed["as_of"]["opencode"] == old["as_of"]["opencode"]
    assert {p: p.read_bytes() for p in old_opencode} == old_opencode
    assert current(foreign) == "claude-local-high-2"
    assert edited.read_bytes() == edit
    requests = server.httpd.requests
    out = run(budget + ["refresh", "--if-stale"], changes=no_opencode)
    assert "keeping previous selection" in out and server.httpd.requests == requests
    assert old["as_of"]["opencode"] in run(budget)
    run(budget + ["refresh", "--if-stale"])
    assert server.httpd.requests == requests + 1
    assert selection()["as_of"]["claude"] == refreshed["as_of"]["claude"]
    assert selection()["as_of"]["opencode"] != old["as_of"]["opencode"]
    assert current(home / ".config/opencode/agents/verify.md") == "openrouter/anthropic/claude-local-high-2"
finally:
    server.close()

# Simulate interruption after one atomic file replacement but before its manifest append.
path = home / ".claude/agents/execute.md"
record = entries()[path][1:2] + entries()[path][3:6]
new_bytes = path.read_bytes().replace(b"model: claude-local-low-2", b"model: claude-pending")
assert new_bytes != path.read_bytes()
path.write_bytes(new_bytes)
new_record = record[:3] + [digest(path)]
(kit / ".ai-budget-pending.json").write_text(json.dumps({"path": str(path), "old": record, "new": new_record}))
run(budget + ["refresh", "--if-stale"])
assert not (kit / ".ai-budget-pending.json").exists()
assert current(path) == "claude-local-low-2"
check_owned((edited,))
assert edited.read_bytes() == edit

# A user may edit the file after the interrupted replacement. Keep those bytes
# and its old ownership record rather than claiming the content on retry.
record = entries()[path][1:2] + entries()[path][3:6]
new_bytes = path.read_bytes().replace(b"model: claude-local-low-2", b"model: claude-pending-again")
path.write_bytes(new_bytes)
new_record = record[:3] + [digest(path)]
(kit / ".ai-budget-pending.json").write_text(json.dumps({"path": str(path), "old": record, "new": new_record}))
user_content = new_bytes + b"\noperator edit after interruption\n"
path.write_bytes(user_content)
out = run(budget + ["low"])
assert "changed during a pending budget update; left alone" in out
assert not (kit / ".ai-budget-pending.json").exists()
assert path.read_bytes() == user_content
assert entries()[path][1:2] + entries()[path][3:6] == record
check_budget("low", (edited, path))
check_owned((edited, path))
assert "refresh failed" in (kit / "ai-budget.log").read_text()
run([kit_source / "uninstall.sh", "--yes", "--restore-backups"])
assert foreign.read_bytes() == original
assert edited.read_bytes() == edit and path.read_bytes() == user_content
print("installed refresh, cache/reapply, offline switch, failure and edit preservation, partial retry and ownership recovery: PASS")
PY
