#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT

# Fails the test when grep finds the text, or cannot read the file. A plain `! grep` never fails
# one, because `set -e` ignores a negated command.
must_not_match() {
  local rc=0
  grep "$@" >&2 || rc=$?
  [[ $rc -eq 1 ]] || { echo "FAIL: found, or could not be read: grep $*" >&2; exit 1; }
}

install_scope() {
  HOME="$1" "$KIT_DIR/install.sh" --environment "$2" --features scope-guard \
    --mode "$3" --on-exist skip --yes "${@:4}"
}

# Copy and symlink installs place complete, dormant kit-owned artifacts without
# touching any runtime hook registry. --yes is intentionally not activation.
for mode in copy symlink; do
  test_home="$TEST_ROOT/dormant-$mode"
  mkdir -p "$test_home"
  install_scope "$test_home" all "$mode" >/dev/null
  test -f "$test_home/.config/pa2s/scope-guard/scope_guard.py"
  test -f "$test_home/.config/pa2s/scope-guard/scope_guard_register.py"
  test -f "$test_home/.config/pa2s/scope-guard/claude/scope-guard.py"
  test -f "$test_home/.config/pa2s/scope-guard/codex/scope-guard.py"
  test -f "$test_home/.config/pa2s/scope-guard/opencode/scope-guard.ts"
  test -f "$test_home/.config/pa2s/actions/claude/scope-guard.md"
  test -f "$test_home/.config/pa2s/actions/codex/scope-guard/SKILL.md"
  test -f "$test_home/.config/pa2s/actions/opencode/scope-guard.md"
  if [[ "$mode" == symlink ]]; then
    test -L "$test_home/.config/pa2s/scope-guard/scope_guard.py"
  else
    test ! -L "$test_home/.config/pa2s/scope-guard/scope_guard.py"
  fi
  test ! -e "$test_home/.claude/settings.json"
  test ! -e "$test_home/.codex/hooks.json"
  test ! -e "$test_home/.config/opencode/plugins/pa2s-scope-guard.ts"
done
echo "scope guard copy/symlink dormant install: PASS"

# A real TTY install asks the exact question once per selected runtime and the
# empty answer defaults to no.
test_home="$TEST_ROOT/interactive-default"
mkdir -p "$test_home"
out="$(printf '\n\n\n' | HOME="$test_home" python3 "$KIT_DIR/tests/pty_run.py" \
  "$KIT_DIR/install.sh" --environment all --features scope-guard \
  --mode copy --on-exist skip --yes)"
for runtime in claude codex opencode; do
  [[ "$out" == *"Activate scope guard for $runtime now (it adds a hook)?"* ]]
done
test ! -e "$test_home/.claude/settings.json"
test ! -e "$test_home/.codex/hooks.json"
test ! -e "$test_home/.config/opencode/plugins/pa2s-scope-guard.ts"
echo "scope guard interactive prompt and default-no: PASS"

test_home="$TEST_ROOT/dry-run"
mkdir -p "$test_home"
out="$(install_scope "$test_home" claude copy --activate-scope-guard claude --dry-run)"
[[ "$out" == *"activate Claude scope guard -> $test_home/.claude/settings.json"* ]]
test ! -e "$test_home/.config/pa2s"
test ! -e "$test_home/.claude/settings.json"
echo "scope guard dry-run previews activation without writes: PASS"

# An interactive yes and the explicit non-interactive flag activate through the
# same helper. Merely passing --yes above did not.
test_home="$TEST_ROOT/interactive-yes"
mkdir -p "$test_home"
printf 'y\n' | HOME="$test_home" python3 "$KIT_DIR/tests/pty_run.py" \
  "$KIT_DIR/install.sh" --environment claude --features scope-guard \
  --mode copy --on-exist skip --yes >/dev/null
grep -q '/pa2s/scope-guard/claude/scope-guard.py' "$test_home/.claude/settings.json"

test_home="$TEST_ROOT/active"
mkdir -p "$test_home/.claude" "$test_home/.codex" "$test_home/.config/opencode/plugins"
printf '%s\n' '{"foreign":"keep","hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"foreign-claude"}]}]}}' > "$test_home/.claude/settings.json"
printf '%s\n' '{"foreign":"keep","hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"foreign-codex"}]}]}}' > "$test_home/.codex/hooks.json"
printf 'foreign plugin\n' > "$test_home/.config/opencode/plugins/foreign.ts"
install_scope "$test_home" all copy --activate-scope-guard all >/dev/null
grep -q 'foreign-claude' "$test_home/.claude/settings.json"
grep -q 'foreign-codex' "$test_home/.codex/hooks.json"
grep -q 'scope-guard/claude/scope-guard.py' "$test_home/.claude/settings.json"
grep -q 'scope-guard/codex/scope-guard.py' "$test_home/.codex/hooks.json"
test -L "$test_home/.config/opencode/plugins/pa2s-scope-guard.ts"
test "$(cat "$test_home/.config/opencode/plugins/foreign.ts")" = "foreign plugin"
echo "scope guard explicit activation preserves foreign registrations: PASS"

register="$test_home/.config/pa2s/scope-guard/scope_guard_register.py"
HOME="$test_home" python3 "$register" claude off >/dev/null
status="$(HOME="$test_home" python3 "$register" claude status)"
[[ "$status" == *"installed, dormant"* ]]
grep -q 'foreign-claude' "$test_home/.claude/settings.json"
must_not_match 'scope-guard/claude' "$test_home/.claude/settings.json"
HOME="$test_home" python3 "$register" claude on >/dev/null
status="$(HOME="$test_home" python3 "$register" claude status)"
[[ "$status" == *"enabled"* ]]
echo "scope guard on/off/status cycle: PASS"

# Repeated registration contains one owned group per event and leaves the
# foreign configuration intact.
HOME="$test_home" python3 "$register" claude on >/dev/null
HOME="$test_home" python3 "$register" codex on >/dev/null
HOME="$test_home" python3 - "$test_home" <<'PY'
import json, pathlib, sys
home = pathlib.Path(sys.argv[1])
for runtime, path in (("claude", home / ".claude/settings.json"), ("codex", home / ".codex/hooks.json")):
    data = json.loads(path.read_text())
    groups = [g for values in data["hooks"].values() for g in values]
    owned = [g for g in groups if any("scope-guard" in h.get("command", "") for h in g.get("hooks", []))]
    assert len(owned) == (3 if runtime == "claude" else 1), owned
PY
echo "scope guard registration idempotence: PASS"

# Uninstall unregisters only owned entries/plugins before removing artifacts.
HOME="$test_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
grep -q 'foreign-claude' "$test_home/.claude/settings.json"
grep -q 'foreign-codex' "$test_home/.codex/hooks.json"
must_not_match '/pa2s/scope-guard' "$test_home/.claude/settings.json"
must_not_match '/pa2s/scope-guard' "$test_home/.codex/hooks.json"
test -f "$test_home/.config/opencode/plugins/foreign.ts"
test ! -e "$test_home/.config/opencode/plugins/pa2s-scope-guard.ts"
test ! -e "$test_home/.config/pa2s/scope-guard/scope_guard_register.py"
echo "scope guard uninstall preserves foreign registrations: PASS"

# The closing report observes installed hook registrations, and summary-only
# client selection uses the same shorthands as installation.
test_home="$TEST_ROOT/closing-report"
mkdir -p "$test_home"
out="$(HOME="$test_home" "$KIT_DIR/install.sh" --environment all \
  --features doc-harness,memory,scope-guard,verification-warnings,shortcuts --mode copy --on-exist skip --yes)"
grep -qF 'Scope guard: Claude Code: dormant (use pa2s-settings scope-guard); Codex: dormant (use pa2s-settings scope-guard)' <<< "$out"
grep -qF 'Verification warnings: Claude Code: dormant (use pa2s-settings verification-warnings); Codex: dormant (use pa2s-settings verification-warnings)' <<< "$out"
must_not_match 'Required for Codex .* hooks:' <<< "$out"

out="$(HOME="$test_home" "$KIT_DIR/install.sh" --environment claude,codex \
  --features scope-guard,verification-warnings,shortcuts --mode copy --on-exist skip --yes \
  --activate-scope-guard claude,codex --activate-verification-warnings claude,codex)"
grep -qF 'Scope guard: Claude Code: registered; Codex: registered (trust unverified)' <<< "$out"
grep -qF 'Verification warnings: Claude Code: registered; Codex: registered (trust unverified)' <<< "$out"
grep -qF 'Required for Codex scope guard, verification warnings hooks: open Codex, run /hooks' <<< "$out"
grep -qFx '  - Shortcuts: use pa2s-settings answer or pa2s-settings autonomy.' <<< "$out"
for runtime in claude codex; do
  HOME="$test_home" python3 "$test_home/.config/pa2s/scope-guard/scope_guard_register.py" "$runtime" status | \
    grep -Eq 'enabled|registered; trust unverified'
  HOME="$test_home" python3 "$test_home/.config/pa2s/verification-warnings/register.py" "$runtime" status | grep -q 'registered'
done

HOME="$test_home" python3 "$test_home/.config/pa2s/recall" on codex >/dev/null
snapshot() {
  python3 - "$test_home" <<'PY'
import hashlib
import sys
from pathlib import Path

root = Path(sys.argv[1])
for path in sorted(root.rglob('*')):
    value = path.readlink() if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else 'directory'
    print(path.relative_to(root), value)
PY
}
before="$(snapshot)"
summary() { HOME="$test_home" "$KIT_DIR/install.sh" --summary "$@"; }
out_all="$(summary --environment all)"
[[ "$out_all" == "$(summary --environment claude,codex,opencode,agy)" ]]
grep -qF 'Restart open Claude Code, Codex, OpenCode, Antigravity CLI sessions' <<< "$out_all"
grep -qF "Agents: Claude Code and OpenCode read the medium budget's renderings" <<< "$out_all"
grep -qF 'Tutorial: in your client, say "I want to do a pa2s tutorial"' <<< "$out_all"
grep -qF 'Required for Codex memory, scope guard, verification warnings hooks: open Codex, run /hooks' <<< "$out_all"
[[ "$(grep -c 'Required for Codex .* hooks:' <<< "$out_all")" -eq 1 ]]

out_both="$(summary --environment both)"
[[ "$out_both" == "$(summary --environment claude,opencode)" ]]
grep -qF 'Restart open Claude Code, OpenCode sessions' <<< "$out_both"
grep -qFx '  - Shortcuts: use pa2s-settings answer or pa2s-settings autonomy.' <<< "$out_both"
grep -qF 'Scope guard: Claude Code: registered; OpenCode: dormant (use pa2s-settings scope-guard)' <<< "$out_both"
must_not_match 'Required for Codex .* hooks:' <<< "$out_both"
out_codex="$(summary --environment codex)"
grep -qFx '  - Shortcuts: use pa2s-settings answer or pa2s-settings autonomy.' <<< "$out_codex"
if summary --environment bogus >"$TEST_ROOT/bogus-summary" 2>&1; then
  echo 'FAIL: invalid summary environment succeeded' >&2
  exit 1
fi
grep -qF -- '--environment must be' "$TEST_ROOT/bogus-summary"
[[ "$(snapshot)" == "$before" ]]
echo 'closing report reflects actual optional hook registrations, trust, and read-only client selection: PASS'
