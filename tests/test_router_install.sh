#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT
unset PA2S_HOME MRCALL_KIT_HOME CLAUDE_CONFIG_DIR PA2S_UPDATE_ENTRY PA2S_ARCHIVE_URL
export PYTHONDONTWRITEBYTECODE=1
mkdir "$TEST_ROOT/v10"
git -C "$KIT_DIR" archive v10.2.0 | tar -xf - -C "$TEST_ROOT/v10"

seed() {
  export HOME="$TEST_ROOT/$1"
  export XDG_STATE_HOME="$HOME/state" XDG_DATA_HOME="$HOME/share"
  kit="$HOME/.config/pa2s"
  settings="$HOME/.claude/settings.json"
  mkdir -p "$HOME/.claude/commands"
  echo 'user content' > "$HOME/.claude/commands/router.md"
  bash "$TEST_ROOT/v10/install.sh" --environment claude --features "$2" --mode "$3" --on-exist backup --yes >/dev/null
  mkdir -p "$kit/sessions"
  echo pinned > "$kit/sessions/id"
  touch "$kit/router.on"
  cat > "$settings" <<JSON
{"model":"test","hooks":{"UserPromptSubmit":[{"hooks":[
  {"type":"command","command":"python3 '$kit/router-hook.py'; exit 0","timeout":10},
  {"type":"command","command":"python3 /opt/other/router-hook.py"},
  {"type":"command","command":"python3 '$kit/router-hook.py' --extra"}
]},{"hooks":[{"type":"command","command":"python3 ~/.config/pa2s/router-hook.py"}]}],
"Stop":[{"hooks":[{"type":"command","command":"custom"}]}]}}
JSON
}

check_retired() {
  for path in "$kit/router-hook.py" "$HOME/.claude/commands/router.md" "$kit/router.on"; do
    test ! -e "$path" && test ! -L "$path" || exit 1
  done
  test "$(cat "$kit/sessions/id")" = pinned
  python3 - "$settings" "$kit" <<'PY'
import json, sys
from pathlib import Path
assert json.loads(Path(sys.argv[1]).read_text()) == {'model': 'test', 'hooks': {
    'UserPromptSubmit': [{'hooks': [
        {'type': 'command', 'command': 'python3 /opt/other/router-hook.py'},
        {'type': 'command', 'command': f"python3 '{sys.argv[2]}/router-hook.py' --extra"}]}],
    'Stop': [{'hooks': [{'type': 'command', 'command': 'custom'}]}]}}
PY
}

upgrade() {
  PA2S_SOURCE_DIR="$KIT_DIR" sh "$KIT_DIR/get.sh" --preserve-installed --yes "$@" > "$TEST_ROOT/update.log"
}

seed 'copy standalone' router copy
upgrade --dry-run
test -f "$kit/router.on"
test -f "$kit/router-hook.py"
grep -q 'doc-harness' "$TEST_ROOT/update.log"
upgrade
check_retired
test ! -e "$HOME/.claude/agents/execute.md"
test ! -e "$HOME/.claude/commands/doc-start.md"
test -x "$kit/pa2s"
upgrade
check_retired
bash -s -- --yes < "$KIT_DIR/uninstall.sh" --restore-backups >/dev/null
test "$(cat "$HOME/.claude/commands/router.md")" = 'user content'
test ! -e "$kit/router-hook.py"
echo 'v10 standalone Claude router preview, upgrade, retry and restore: PASS'

seed mixed router,memory copy
old="$HOME/.claude/commands/ai-new.md"
new="$HOME/.claude/commands/pa2s-save.md"
echo edited >> "$old"
if upgrade 2>"$TEST_ROOT/refusal"; then exit 1; fi
grep -Fq "$old" "$TEST_ROOT/refusal"
test -f "$kit/router.on"
test ! -e "$new"
mv "$old" "$TEST_ROOT/edited"
echo foreign > "$new"
if upgrade 2>"$TEST_ROOT/refusal"; then exit 1; fi
grep -Fq "$new" "$TEST_ROOT/refusal"
test "$(cat "$new")" = foreign
rm "$new"
upgrade --dry-run
test -f "$kit/router.on"
upgrade
check_retired
test -f "$new"
test ! -e "$HOME/.claude/agents/execute.md"
echo 'v10 mixed copy upgrade preserves edited and foreign entries: PASS'

seed linked router,doc-harness,memory symlink
bash "$KIT_DIR/install.sh" --environment claude --features doc-harness,memory --mode symlink --on-exist backup --yes >/dev/null
check_retired
test -L "$HOME/.claude/commands/pa2s-save.md"
test ! -L "$HOME/.claude/commands/ai-new.md"
test -L "$HOME/.claude/agents/execute.md"
test -L "$HOME/.claude/commands/doc-start.md"
echo 'v10 symlink upgrade retires only owned router assets: PASS'

seed uninstall router symlink
bash "$KIT_DIR/uninstall.sh" --dry-run >/dev/null
test -f "$kit/router.on"
bash -s -- --yes < "$KIT_DIR/uninstall.sh" >/dev/null
check_retired
echo 'v10 direct uninstall removes the activation flag and owned hooks: PASS'
