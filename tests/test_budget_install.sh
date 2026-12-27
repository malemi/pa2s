#!/usr/bin/env bash
# Every kit agent ships once per budget. An install puts all three renderings of
# each agent it installs in the kit's home, and the one for the machine's budget
# where the runtime reads agents. The budget is ~/.config/pa2s/budget,
# and medium when that file is absent.
set -euo pipefail
unset PA2S_HOME MRCALL_KIT_HOME

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
BUDGETS=(low medium high)

mkdir -p "$TEST_ROOT/bin"
export CRONTAB_FIXTURE_FILE="$TEST_ROOT/crontab"
export PATH="$TEST_ROOT/bin:$TEST_ROOT/bin:$PATH"
cat > "$TEST_ROOT/bin/crontab" <<'CRONTAB'
#!/bin/sh
case "$1" in
  -l)
    if [ -e "$CRONTAB_FIXTURE_FILE.read-error" ]; then echo "cannot open fixture" >&2; exit 2; fi
    if [ -f "$CRONTAB_FIXTURE_FILE" ]; then cat "$CRONTAB_FIXTURE_FILE"
    else echo "no crontab for fixture" >&2; exit 1; fi ;;
  -)
    if [ -e "$CRONTAB_FIXTURE_FILE.write-error" ]; then echo "cannot write fixture" >&2; exit 2; fi
    cat > "$CRONTAB_FIXTURE_FILE" ;;
  *) exit 9 ;;
esac
CRONTAB
chmod 700 "$TEST_ROOT/bin/crontab"

install_kit() { # $1=home $2=mode
  HOME="$1" "$KIT_DIR/install.sh" --environment both \
    --features doc-harness,orchestration,workers --mode "$2" --on-exist skip --yes
}

placed_as() { # $1=installed path $2=the checkout's rendering $3=mode
  cmp -s "$1" "$2" || fail "$1 is not $2"
  if [[ "$3" == symlink ]]; then
    [[ -L "$1" && "$(readlink "$1")" == "$2" ]] || fail "$1 is not a link to $2"
  else
    [[ ! -L "$1" ]] || fail "$1 is a link in copy mode"
  fi
}

check_home() { # $1=home $2=mode $3=the budget the runtimes must read
  local pair runtime dir f name b count
  for pair in claude:.claude/agents:4 opencode:.config/opencode/agents:7; do
    IFS=: read -r runtime dir count <<< "$pair"
    [[ "$(ls "$1/$dir"/*.md | wc -l)" -eq "$count" ]] || fail "$2: expected $count agents in $dir"
    for f in "$1/$dir"/*.md; do
      name="$(basename "$f")"
      placed_as "$f" "$KIT_DIR/$runtime/agents/$3/$name" "$2"
      for b in "${BUDGETS[@]}"; do
        placed_as "$1/.config/pa2s/agents/$runtime/$b/$name" "$KIT_DIR/$runtime/agents/$b/$name" "$2"
      done
    done
  done
}

# OpenCode resolves an installed agent without calling a model, which shows the
# model string it would run. It does not show that the model can be called.
opencode_model() { # $1=home $2=agent → provider/model as OpenCode resolves it
  mkdir -p "$1/work"
  (cd "$1/work" && HOME="$1" opencode debug agent "$2" < /dev/null 2>/dev/null) \
    | python3 -c 'import json, sys; m = json.load(sys.stdin)["model"]; print(m["providerID"] + "/" + m["modelID"])'
}
selected() { # $1=runtime $2=budget $3=role → the model models.json holds
  python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["runtimes"][sys.argv[2]][sys.argv[3]]["roles"][sys.argv[4]]["model"])' \
    "$KIT_DIR/shared/roles/models.json" "$1" "$2" "$3"
}

for mode in copy symlink; do
  home="$TEST_ROOT/$mode-default" ; mkdir -p "$home"
  install_kit "$home" "$mode" > "$TEST_ROOT/out" || fail "$mode: install failed"
  check_home "$home" "$mode" medium
  kit="$home/.config/pa2s"
  placed_as "$kit/resolve-models.py" "$KIT_DIR/shared/scripts/resolve-models.py" "$mode"
  placed_as "$kit/requirements.json" "$KIT_DIR/shared/roles/requirements.json" "$mode"
  placed_as "$kit/agents.json" "$KIT_DIR/shared/roles/agents.json" "$mode"
  placed_as "$kit/shipped-models.json" "$KIT_DIR/shared/roles/models.json" "$mode"
  placed_as "$kit/budget_cron.py" "$KIT_DIR/shared/scripts/budget_cron.py" "$mode"
  placed_as "$kit/cron_lock.py" "$KIT_DIR/shared/supervision/cron_lock.py" "$mode"
  [[ ! -e "$kit/models.json" && ! -e "$kit/ai-budget.log" && ! -e "$CRONTAB_FIXTURE_FILE" ]] \
    || fail "$mode: fresh install enabled the refresh or wrote runtime selection"
  grep -q "read the medium budget's renderings (the default" "$TEST_ROOT/out" \
    || fail "$mode: the install does not say which budget the runtimes read"

  home="$TEST_ROOT/$mode-low" ; mkdir -p "$home/.config/pa2s"
  echo low > "$home/.config/pa2s/budget"
  install_kit "$home" "$mode" >/dev/null || fail "$mode: install with a low budget failed"
  check_home "$home" "$mode" low
done
echo "each mode places the machine's budget at the runtime paths, and every budget in the kit's home: PASS"

# The router installs Claude Code's role agents on its own when doc-harness is
# not selected, and places them the same way.
for mode in copy symlink; do
  home="$TEST_ROOT/$mode-router" ; mkdir -p "$home/.config/pa2s"
  echo high > "$home/.config/pa2s/budget"
  HOME="$home" "$KIT_DIR/install.sh" --environment claude --features router \
    --mode "$mode" --on-exist skip --yes >/dev/null || fail "$mode: router install failed"
  [[ "$(ls "$home/.claude/agents"/*.md | wc -l)" -eq 4 ]] || fail "$mode: router did not install all role agents"
  for f in "$home/.claude/agents"/*.md; do
    name="$(basename "$f")"
    placed_as "$f" "$KIT_DIR/claude/agents/high/$name" "$mode"
    for b in "${BUDGETS[@]}"; do
      placed_as "$home/.config/pa2s/agents/claude/$b/$name" "$KIT_DIR/claude/agents/$b/$name" "$mode"
    done
  done
done
echo "the router alone places Claude Code's roles by budget, with every budget in the kit's home: PASS"

# These optional debug subcommands belong to OpenCode 1, not the v2 API.
if command -v opencode >/dev/null 2>&1 &&
   [[ "$(opencode --version)" =~ ^(opencode[[:space:]]v|v)?1\. ]]; then
  for budget in medium low; do
    home="$TEST_ROOT/symlink-default" ; [[ "$budget" == low ]] && home="$TEST_ROOT/symlink-low"
    got="$(opencode_model "$home" verify)" || fail "opencode debug agent verify failed"
    want="$(selected opencode "$budget" verify)"
    [[ "$got" == "$want" ]] || fail "OpenCode resolves verify to $got at $budget; models.json holds $want"
  done
  echo "OpenCode resolves verify to models.json's model for the budget: PASS"
else
  echo "SKIP: OpenCode 1 debug agent probe is unavailable for this client; installed model checks still run"
fi

# The help's inventory names the agents, not the budget directories.
help="$("$KIT_DIR/install.sh" --help)"
grep -q 'agents:     debugger, execute, reviewer, verify' <<< "$help" \
  || fail "--help does not list the Claude Code agents by name"
echo "--help lists the agents by name: PASS"

# A budget file that names no budget stops the install before it writes.
home="$TEST_ROOT/unknown" ; mkdir -p "$home/.config/pa2s"
echo lavish > "$home/.config/pa2s/budget"
if install_kit "$home" symlink > "$TEST_ROOT/out" 2>&1; then fail "an unknown budget was accepted"; fi
grep -q "says 'lavish'; a budget is one of: low medium high" "$TEST_ROOT/out" \
  || fail "an unknown budget is refused without saying why"
[[ ! -e "$home/.claude" && ! -e "$home/.config/opencode" && ! -e "$home/.config/pa2s/installed.tsv" ]] \
  || fail "an unknown budget still wrote files"
# A run that places no agent does not depend on the budget.
HOME="$home" "$KIT_DIR/install.sh" --environment claude --features shortcuts \
  --mode symlink --on-exist skip --yes >/dev/null 2>&1 || fail "an unknown budget stopped an install that places no agent"
[[ -e "$home/.claude/commands/nr.md" ]] || fail "the shortcuts install did not run"
echo "an unknown budget stops only the installs that place agents, and says why: PASS"

# Both placements are in the install log, so uninstall removes them all.
home="$TEST_ROOT/copy-default"
HOME="$home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
left="$(find "$home/.claude/agents" "$home/.config/opencode/agents" "$home/.config/pa2s/agents" -type f 2>/dev/null | wc -l)"
[[ "$left" -eq 0 ]] || fail "uninstall left $left agent files"
echo "uninstall removes every rendering it installed: PASS"

home="$TEST_ROOT/repeated-copy" ; mkdir -p "$home/.claude/agents" "$home/.claude/skills/doc-critic"
older="$TEST_ROOT/older-kit" ; mkdir "$older"
cp -r "$KIT_DIR/shared" "$KIT_DIR/claude" "$KIT_DIR/install.sh" "$older/"
printf 'Older reviewer rendering.\n' >> "$older/claude/agents/medium/reviewer.md"
printf 'Older execute rendering.\n' >> "$older/claude/agents/medium/execute.md"
printf 'Older critic skill.\n' >> "$older/shared/skills/doc-critic/SKILL.md"
printf 'Original reviewer.\n' > "$home/.claude/agents/reviewer.md"
printf 'Original critic.\n' > "$home/.claude/skills/doc-critic/SKILL.md"
HOME="$home" "$older/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist backup --yes > /dev/null
reviewer="$home/.claude/agents/reviewer.md"
execute="$home/.claude/agents/execute.md"
critic="$home/.claude/skills/doc-critic"
critic_backup="$home/.config/pa2s/backups/.claude/skills/doc-critic"
manifest="$home/.config/pa2s/installed.tsv"
printf 'Unrecorded backup.\n' > "$execute.bak"
cp "$manifest" "$TEST_ROOT/pre-update-manifest"
HOME="$home" "$KIT_DIR/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist backup --yes --dry-run > "$TEST_ROOT/out"
grep -qF "keep backup $reviewer.bak; replace unchanged kit file $reviewer" "$TEST_ROOT/out" \
  || fail "dry-run did not describe existing backup preservation"
grep -qF "replace unchanged kit file $execute" "$TEST_ROOT/out" \
  || fail "dry-run did not describe the owned file replacement"
cmp -s "$manifest" "$TEST_ROOT/pre-update-manifest" || fail "dry-run modified the manifest"
cmp -s "$reviewer" "$older/claude/agents/medium/reviewer.md" || fail "dry-run updated reviewer"
cmp -s "$execute" "$older/claude/agents/medium/execute.md" || fail "dry-run updated execute"
cmp -s "$critic/SKILL.md" "$older/shared/skills/doc-critic/SKILL.md" || fail "dry-run updated skill"

HOME="$home" "$KIT_DIR/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist backup --yes > /dev/null
cmp -s "$reviewer" "$KIT_DIR/claude/agents/medium/reviewer.md" || fail "updated reviewer not installed"
cmp -s "$execute" "$KIT_DIR/claude/agents/medium/execute.md" || fail "updated execute not installed"
cmp -s "$critic/SKILL.md" "$KIT_DIR/shared/skills/doc-critic/SKILL.md" || fail "updated skill not installed"
[[ "$(cat "$reviewer.bak")" == 'Original reviewer.' ]] || fail "reviewer backup overwritten"
[[ "$(cat "$execute.bak")" == 'Unrecorded backup.' ]] || fail "unrecorded execute backup overwritten"
[[ "$(cat "$critic_backup/SKILL.md")" == 'Original critic.' ]] || fail "skill backup overwritten"
[[ ! -e "$reviewer.bak.1" && ! -e "$execute.bak.1" && ! -e "$critic_backup.1" ]] \
  || fail "updating an unchanged kit file produced an extra backup"
[[ ! -e "$home/.config/pa2s/doc-check.py.bak" ]] || fail "owned helper gained a backup"

printf 'Operator edited reviewer.\n' > "$reviewer"
HOME="$home" "$KIT_DIR/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist backup --yes > /dev/null
[[ "$(cat "$reviewer.bak.1")" == 'Operator edited reviewer.' ]] || fail "edited reviewer was not backed up"
HOME="$home" "$KIT_DIR/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist backup --yes > /dev/null
[[ ! -e "$reviewer.bak.2" ]] || fail "repeated update created a second numbered backup"
HOME="$home" "$KIT_DIR/uninstall.sh" --yes --restore-backups > /dev/null
[[ "$(cat "$reviewer")" == 'Operator edited reviewer.' ]] || fail "latest reviewer backup was not restored"
[[ "$(cat "$reviewer.bak")" == 'Original reviewer.' ]] || fail "initial reviewer backup changed"
[[ "$(cat "$critic/SKILL.md")" == 'Original critic.' ]] || fail "initial skill backup was not restored"
[[ ! -e "$execute" && "$(cat "$execute.bak")" == 'Unrecorded backup.' ]] || fail "unrecorded backup was adopted"
echo "copy updates preserve recorded backups, preserve unrecorded backups, and restore operator edits: PASS"


home="$TEST_ROOT/cron copy%percent" ; mkdir -p "$home"
install_kit "$home" copy > /dev/null
kit="$home/.config/pa2s"
manifest="$kit/installed.tsv"
budget() { HOME="$home" python3 "$kit/ai-budget.py" "$@"; }
printf 'MAILTO=fixture@example.org\r\n17 * * * * /foreign/job\n' > "$CRONTAB_FIXTURE_FILE"
cp "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/foreign-crontab"
budget auto on > "$TEST_ROOT/out"
cp "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/registered-crontab"
budget auto on > "$TEST_ROOT/out"
cmp -s "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/registered-crontab" || fail "repeated auto on changed the schedule"
HOME="$home" python3 - "$kit" "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/foreign-crontab" <<'CRON_STATE'
import os, shlex, sys
from pathlib import Path
kit, table, foreign = map(Path, sys.argv[1:])
sys.path.insert(0, str(kit))
import budget_cron
raw = table.read_bytes()
assert raw.startswith(foreign.read_bytes())
prefix, block, suffix, minute = budget_cron.locate(raw.decode(), kit)
assert block and minute is not None and not suffix
assert budget_cron.auto_status(kit)
command = block.splitlines()[1].split(maxsplit=5)[5]
expected_path = os.pathsep.join(dict.fromkeys(os.environ['PATH'].split(os.pathsep)))
assert shlex.split(command.replace('\\%', '%'))[3] == 'PATH=' + expected_path
CRON_STATE
budget auto off > "$TEST_ROOT/out"
cmp -s "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/foreign-crontab" || fail "auto off changed foreign crontab"

cat "$TEST_ROOT/registered-crontab" "$TEST_ROOT/registered-crontab" > "$CRONTAB_FIXTURE_FILE"
cp "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/malformed-crontab"
if budget auto off > "$TEST_ROOT/out" 2>&1; then fail "duplicate cron block accepted"; fi
cmp -s "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/malformed-crontab" || fail "malformed cron modified"
cp "$TEST_ROOT/foreign-crontab" "$CRONTAB_FIXTURE_FILE"
touch "$CRONTAB_FIXTURE_FILE.read-error"
if budget auto on > "$TEST_ROOT/out" 2>&1; then fail "crontab read error accepted"; fi
rm "$CRONTAB_FIXTURE_FILE.read-error"
touch "$CRONTAB_FIXTURE_FILE.write-error"
if budget auto on > "$TEST_ROOT/out" 2>&1; then fail "crontab write error accepted"; fi
rm "$CRONTAB_FIXTURE_FILE.write-error"
cmp -s "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/foreign-crontab" || fail "cron error changed foreign crontab"
python="$(command -v python3)"
if HOME="$home" PATH= "$python" "$kit/ai-budget.py" auto on > "$TEST_ROOT/out" 2>&1; then fail "missing crontab accepted"; fi
grep -qi 'crontab' "$TEST_ROOT/out" || fail "missing crontab lacked diagnostic"

(cd "$KIT_DIR" && HOME="$home" python3 - "$kit" "$CRONTAB_FIXTURE_FILE" <<'CRON_LOCK'
import os, subprocess, sys
from pathlib import Path
from shared.supervision.cron import mutation_lock
kit, table = map(Path, sys.argv[1:])
before = table.read_bytes()
with mutation_lock():
    result = subprocess.run([sys.executable, str(kit / 'ai-budget.py'), 'auto', 'on'],
                            capture_output=True, text=True)
assert result.returncode != 0 and 'in progress' in result.stdout + result.stderr
assert table.read_bytes() == before
CRON_LOCK
) || fail "budget cron and supervision did not share the per-user lock"

budget auto on > "$TEST_ROOT/out"
cp "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/registered-crontab"
cp "$kit/shipped-models.json" "$kit/models.json"
cp "$kit/models.json" "$TEST_ROOT/cache-before"
printf 'Existing budget refresh log.\n' > "$kit/ai-budget.log"
cp "$kit/ai-budget.log" "$TEST_ROOT/log-before"
HOME="$home" "$KIT_DIR/install.sh" --environment both --features doc-harness,orchestration,workers \
  --mode copy --on-exist backup --yes > /dev/null
cmp -s "$kit/models.json" "$TEST_ROOT/cache-before" || fail "update replaced machine selection"
cmp -s "$kit/ai-budget.log" "$TEST_ROOT/log-before" || fail "update replaced refresh log"
cmp -s "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/registered-crontab" || fail "update changed cron activation"
[[ ! -e "$kit/ai-budget.py.bak" && ! -e "$kit/shipped-models.json.bak" ]] || fail "update added owned backup"

(cd "$KIT_DIR" && HOME="$home" python3 - "$kit" "$CRONTAB_FIXTURE_FILE" "$KIT_DIR" <<'BUDGET_LOCK'
import subprocess, sys
from pathlib import Path
kit, table, source = map(Path, sys.argv[1:])
sys.path.insert(0, str(kit))
from budget_cron import budget_lock
manifest = kit / 'installed.tsv'
before = (manifest.read_bytes(), table.read_bytes())
with budget_lock(kit):
    for args in ([str(source / 'install.sh'), '--environment', 'both', '--features', 'doc-harness',
                  '--mode', 'copy', '--on-exist', 'backup', '--yes'],
                 [str(source / 'uninstall.sh'), '--yes']):
        result = subprocess.run(args, capture_output=True, text=True)
        assert result.returncode != 0 and 'in progress' in result.stdout + result.stderr
        assert (manifest.read_bytes(), table.read_bytes()) == before
BUDGET_LOCK
) || fail "installer/uninstaller did not respect budget refresh lock"

HOME="$home" "$KIT_DIR/uninstall.sh" --dry-run > /dev/null
cmp -s "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/registered-crontab" || fail "dry-run removed cron"
cmp -s "$kit/models.json" "$TEST_ROOT/cache-before" || fail "dry-run removed cache"
HOME="$home" bash -s -- --yes < "$KIT_DIR/uninstall.sh" > /dev/null
cmp -s "$CRONTAB_FIXTURE_FILE" "$TEST_ROOT/foreign-crontab" || fail "uninstall modified foreign cron or left refresh scheduled"
for name in models.json ai-budget.log .ai-budget.lock cron_lock.py budget_cron.py; do
  [[ ! -e "$kit/$name" && ! -L "$kit/$name" ]] || fail "uninstall left $name"
done
echo "automatic refresh cron activation, shared locks, cache and uninstall cleanup: PASS"
