#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
unset PA2S_HOME PA2S_MEMORY_HOME MRCALL_KIT_HOME MRCALL_KIT_MEMORY_HOME XDG_STATE_HOME XDG_DATA_HOME CLAUDE_CONFIG_DIR CODEX_HOME CLAUDECODE OPENCODE OPENCODE_BIN_PATH || true
for _v in $(compgen -e | grep '^ANTIGRAVITY_' || true); do
  unset "$_v"
done
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT

# Fails the test when grep finds the text, or cannot read the file. A plain `! grep` never fails
# one, because `set -e` ignores a negated command.
must_not_match() {
  local rc=0
  grep "$@" >&2 || rc=$?
  [[ $rc -eq 1 ]] || { echo "FAIL: found, or could not be read: grep $*" >&2; exit 1; }
}

install_memory() {
  HOME="$1" "$KIT_DIR/install.sh" --environment "$2" --features memory \
    --mode "$3" --on-exist skip --yes "${@:4}"
}

# Copy and symlink installs place complete, dormant kit-owned artifacts
# without touching any runtime configuration. Installing the feature creates
# no flag, no hook, no store.
for mode in copy symlink; do
  test_home="$TEST_ROOT/dormant-$mode"
  mkdir -p "$test_home/.config/opencode/plugins"
  install_memory "$test_home" all "$mode" >/dev/null
  test -f "$test_home/.config/pa2s/recall"
  test -f "$test_home/.config/pa2s/memory/register.py"
  test -f "$test_home/.config/pa2s/memory-opencode/memory.ts"
  test -f "$test_home/.claude/skills/pa2s-recall/SKILL.md"
  test -f "$test_home/.agents/skills/pa2s-recall/SKILL.md"
  test -f "$test_home/.config/opencode/commands/pa2s-recall.md"
  test -f "$test_home/.config/opencode/skills/pa2s-recall/SKILL.md"
  cmp -s "$KIT_DIR/opencode/skills/recall/SKILL.md" "$test_home/.config/opencode/skills/pa2s-recall/SKILL.md"
  # M4 ("First deliverable"): pa2s-save/pa2s-resume install alongside recall, in each client's own
  # command/skill location.
  test -f "$test_home/.claude/commands/pa2s-save.md"
  test -f "$test_home/.claude/commands/pa2s-resume.md"
  test -f "$test_home/.agents/skills/pa2s-save/SKILL.md"
  test -f "$test_home/.agents/skills/pa2s-resume/SKILL.md"
  test -f "$test_home/.config/opencode/commands/pa2s-save.md"
  test -f "$test_home/.config/opencode/commands/pa2s-resume.md"
  test -f "$test_home/.gemini/config/skills/pa2s-recall/SKILL.md"
  test -f "$test_home/.gemini/config/skills/pa2s-save/SKILL.md"
  test -f "$test_home/.gemini/config/skills/pa2s-resume/SKILL.md"
  if [[ "$mode" == symlink ]]; then
    test -L "$test_home/.config/pa2s/recall"
    test -L "$test_home/.config/opencode/skills/pa2s-recall"
  else
    test ! -L "$test_home/.config/pa2s/recall"
    test ! -L "$test_home/.config/opencode/skills/pa2s-recall"
  fi
  test ! -e "$test_home/.config/pa2s/memory.on"
  test ! -e "$test_home/.claude/settings.json"
  test ! -e "$test_home/.codex/hooks.json"
  test ! -e "$test_home/.config/opencode/plugins/pa2s-memory.ts"
  test ! -e "$test_home/.gemini/config/hooks.json"
  for legacy_root in .config/mrcall-ai-kit .local/state/mrcall-ai-kit .local/share/mrcall-ai-kit; do
    test ! -e "$test_home/$legacy_root"
    test ! -L "$test_home/$legacy_root"
  done
  HOME="$test_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
  test ! -e "$test_home/.config/pa2s/recall"
  test ! -L "$test_home/.config/pa2s/recall"
  test ! -e "$test_home/.config/opencode/skills/pa2s-recall"
  test ! -L "$test_home/.config/opencode/skills/pa2s-recall"
  for legacy_root in .config/mrcall-ai-kit .local/state/mrcall-ai-kit .local/share/mrcall-ai-kit; do
    test ! -e "$test_home/$legacy_root"
    test ! -L "$test_home/$legacy_root"
  done
done
echo "memory copy/symlink dormant install and uninstall use only the new default roots: PASS"

# A doc-harness install without the memory feature places nothing memory-related.
test_home="$TEST_ROOT/no-memory"
mkdir -p "$test_home"
HOME="$test_home" "$KIT_DIR/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist skip --yes >/dev/null
test ! -e "$test_home/.config/pa2s/recall"
test ! -e "$test_home/.config/pa2s/memory"
test ! -e "$test_home/.claude/skills/pa2s-recall"
test ! -e "$test_home/.claude/commands/pa2s-save.md"
test ! -e "$test_home/.claude/commands/pa2s-resume.md"
echo "doc-harness without memory installs nothing memory-related: PASS"

# recall on / recall off round-trips a client's configuration to byte-identical,
# and preserves a foreign hook/plugin untouched throughout.
test_home="$TEST_ROOT/round-trip"
mkdir -p "$test_home/.claude" "$test_home/.codex" "$test_home/.config/opencode/plugins" "$test_home/.gemini/config"
printf '%s\n' '{"foreign":"keep","hooks":{"Stop":[{"hooks":[{"type":"command","command":"foreign-stop"}]}]}}' > "$test_home/.claude/settings.json"
printf '%s\n' '{"foreign":"keep","hooks":{"Stop":[{"hooks":[{"type":"command","command":"foreign-stop-codex"}]}]}}' > "$test_home/.codex/hooks.json"
printf '%s\n' '{"foreign":"keep","hooks":{"enabled":false,"Stop":[{"name":"foreign-agy","type":"command","command":"foreign-stop-agy"}]}}' > "$test_home/.gemini/config/hooks.json"
printf 'foreign plugin\n' > "$test_home/.config/opencode/plugins/foreign.ts"
# Normalize the fixtures to register.py's own JSON serialization (indent=2)
# first: a round trip is judged byte-identical against what the file already
# looks like once the kit has touched it, not against an arbitrary external
# formatting style the kit never produced.
for cfg in "$test_home/.claude/settings.json" "$test_home/.codex/hooks.json" "$test_home/.gemini/config/hooks.json"; do
  python3 -c "import json,sys; p=sys.argv[1]; data=json.load(open(p)); open(p,'w').write(json.dumps(data, indent=2)+'\n')" "$cfg"
done
install_memory "$test_home" all copy >/dev/null
before_claude="$(cat "$test_home/.claude/settings.json")"
before_codex="$(cat "$test_home/.codex/hooks.json")"
before_agy="$(cat "$test_home/.gemini/config/hooks.json")"
register="$test_home/.config/pa2s/memory/register.py"
# A bare `recall on` activates every installed client except Codex, which is
# activated only by name.
HOME="$test_home" python3 "$register" on >/dev/null
grep -q 'recall\\" hook Stop' "$test_home/.claude/settings.json"
grep -q 'recall\\" hook Stop --client agy' "$test_home/.gemini/config/hooks.json"
grep -q 'recall\\" hook PreInvocation --client agy' "$test_home/.gemini/config/hooks.json"
test -L "$test_home/.config/opencode/plugins/pa2s-memory.ts"
[[ "$(cat "$test_home/.codex/hooks.json")" == "$before_codex" ]]
HOME="$test_home" python3 "$register" on codex >/dev/null
grep -q 'foreign-stop"' "$test_home/.claude/settings.json"
grep -q 'recall\\" hook Stop' "$test_home/.claude/settings.json"
grep -q 'foreign-stop-codex' "$test_home/.codex/hooks.json"
grep -q 'recall\\" hook Stop' "$test_home/.codex/hooks.json"
grep -q 'foreign-stop-agy' "$test_home/.gemini/config/hooks.json"
test -L "$test_home/.config/opencode/plugins/pa2s-memory.ts"
test "$(cat "$test_home/.config/opencode/plugins/foreign.ts")" = "foreign plugin"
test -f "$test_home/.config/pa2s/memory.on"
HOME="$test_home" python3 "$register" off >/dev/null
after_claude="$(cat "$test_home/.claude/settings.json")"
after_codex="$(cat "$test_home/.codex/hooks.json")"
after_agy="$(cat "$test_home/.gemini/config/hooks.json")"
[[ "$before_claude" == "$after_claude" ]]
[[ "$before_codex" == "$after_codex" ]]
[[ "$before_agy" == "$after_agy" ]]
test ! -e "$test_home/.config/opencode/plugins/pa2s-memory.ts"
test "$(cat "$test_home/.config/opencode/plugins/foreign.ts")" = "foreign plugin"
test ! -e "$test_home/.config/pa2s/memory.on"
echo "recall on/off round-trips to byte-identical configuration, foreign entries untouched: PASS"

# A partial activation (claude only) keeps the flag; turning off the last
# active client removes it.
HOME="$test_home" python3 "$register" on claude >/dev/null
HOME="$test_home" python3 "$register" on codex >/dev/null
test -f "$test_home/.config/pa2s/memory.on"
HOME="$test_home" python3 "$register" off claude >/dev/null
test -f "$test_home/.config/pa2s/memory.on"
HOME="$test_home" python3 "$register" off codex >/dev/null
test ! -e "$test_home/.config/pa2s/memory.on"
echo "activation flag reflects whether any client remains registered: PASS"

# Uninstall unregisters before removing artifacts, preserves foreign
# registrations, and leaves the private per-project store untouched.
fake_store="$test_home/.local/state/pa2s/memory/projects/fixture.sqlite"
mkdir -p "$(dirname "$fake_store")"
printf 'not a real store, just a marker\n' > "$fake_store"
HOME="$test_home" python3 "$register" on >/dev/null
HOME="$test_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
grep -q 'foreign-stop"' "$test_home/.claude/settings.json"
grep -q 'foreign-stop-codex' "$test_home/.codex/hooks.json"
must_not_match '/pa2s/recall\|/pa2s/memory' "$test_home/.claude/settings.json"
must_not_match '/pa2s/recall\|/pa2s/memory' "$test_home/.codex/hooks.json"
test -f "$test_home/.config/opencode/plugins/foreign.ts"
test ! -e "$test_home/.config/opencode/plugins/pa2s-memory.ts"
test ! -e "$test_home/.config/pa2s/memory"
test ! -e "$test_home/.config/pa2s/recall"
test -f "$fake_store"
test ! -e "$test_home/.claude/commands/pa2s-save.md"
test ! -e "$test_home/.claude/commands/pa2s-resume.md"
test ! -e "$test_home/.agents/skills/pa2s-save"
test ! -e "$test_home/.agents/skills/pa2s-resume"
test ! -e "$test_home/.config/opencode/commands/pa2s-save.md"
test ! -e "$test_home/.config/opencode/commands/pa2s-resume.md"
test ! -e "$test_home/.config/opencode/skills/pa2s-recall"
test ! -e "$test_home/.gemini/config/skills/pa2s-recall"
test ! -e "$test_home/.gemini/config/skills/pa2s-save"
test ! -e "$test_home/.gemini/config/skills/pa2s-resume"
must_not_match '/pa2s/recall\|/pa2s/memory' "$test_home/.gemini/config/hooks.json"
grep -q 'foreign-stop-agy' "$test_home/.gemini/config/hooks.json"
echo "uninstall removes what the kit installed, unregisters first, and leaves the store: PASS"

# Review A1a: a copy-mode install whose `memory` package has actually been run (any `recall`
# call imports it, leaving a `__pycache__` the install-time digest never saw) must still
# unregister the hooks and remove its own artifacts on uninstall -- not get silently "kept" as
# foreign, leaving a hook registered that points at a `recall` entry point about to disappear.
test_home="$TEST_ROOT/pycache"
mkdir -p "$test_home/.config/opencode/plugins" "$test_home/project/docs"
install_memory "$test_home" claude copy >/dev/null
register="$test_home/.config/pa2s/memory/register.py"
HOME="$test_home" python3 "$register" on claude >/dev/null
grep -q 'recall\\" hook Stop' "$test_home/.claude/settings.json"
git -C "$test_home/project" init -q
printf 'version = 9\n' > "$test_home/project/docs/.doc-profile"
git -C "$test_home/project" -c user.email=a@b -c user.name=x commit -q --allow-empty -m i
# Any recall subcommand imports the `memory` package; `status` is enough and needs no fixture
# session file. Its own exit code is not the point here -- the import's own side effect is.
(cd "$test_home/project" && HOME="$test_home" python3 "$test_home/.config/pa2s/recall" status) \
  >/dev/null 2>&1 || true
test -d "$test_home/.config/pa2s/memory/__pycache__"
HOME="$test_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
must_not_match '/pa2s/recall\|/pa2s/memory' "$test_home/.claude/settings.json"
test ! -e "$test_home/.config/pa2s/memory"
test ! -e "$test_home/.config/pa2s/recall"
echo "uninstall unregisters and removes a memory install a recall call has left __pycache__ in: PASS"

# Review A1: the EXACT command a real `recall on claude` registers in a real `~/.claude/
# settings.json` must exit 0 when its own entry point is deleted -- not a hand-built string,
# the one actually read back from the file the client would read.
test_home="$TEST_ROOT/missing-entry"
mkdir -p "$test_home/.config/opencode/plugins" "$test_home/project"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
registered_command="$(python3 -c "
import json
settings = json.load(open('$test_home/.claude/settings.json'))
print(settings['hooks']['Stop'][0]['hooks'][0]['command'])
")"
git -C "$test_home/project" init -q
git -C "$test_home/project" -c user.email=a@b -c user.name=x commit -q --allow-empty -m i
rm -f "$test_home/.config/pa2s/recall"
set +e
output="$(cd "$test_home/project" && HOME="$test_home" PA2S_HOME="$test_home/.config/pa2s" \
  sh -c "$registered_command" <<< '{"session_id":"s","cwd":"'"$test_home/project"'"}' 2>&1)"
rc=$?
set -e
[[ $rc -eq 0 ]] || { echo "registered Stop command exited $rc, not 0: $output" >&2; exit 1; }
echo "a real recall on claude registration's own Stop command exits 0 with its entry point deleted: PASS"

# Review finding 2: an already-registered client's old-form hook command must be upgraded to
# the current form by a later install.sh run (install or update), in place, with no foreign
# hook disturbed -- not left silently "healthy" until the operator remembers to re-run `recall
# on` by hand.
test_home="$TEST_ROOT/upgrade-stale"
mkdir -p "$test_home/.config/opencode/plugins" "$test_home/.claude"
printf '%s\n' '{"foreign":"keep","hooks":{"Stop":[{"hooks":[{"type":"command","command":"foreign-stop"}]}]}}' > "$test_home/.claude/settings.json"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
# Downgrade the just-written registration to the pre-A1 form: no `; exit 0`, no `timeout`.
python3 -c "
import json
path = '$test_home/.claude/settings.json'
value = json.load(open(path))
entry = '$test_home/.config/pa2s/recall'
for event, groups in value['hooks'].items():
    for group in groups:
        for hook in group.get('hooks', []):
            if hook.get('command', '').startswith('python3 \"' + entry + '\" hook'):
                hook['command'] = f'python3 \"{entry}\" hook {event} --client claude'
                hook.pop('timeout', None)
json.dump(value, open(path, 'w'), indent=2)
"
before_enabled="$(HOME="$test_home" python3 -c "
import importlib.util
spec = importlib.util.spec_from_file_location('register', '$test_home/.config/pa2s/memory/register.py')
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)
print(register.state()['claude']['enabled'])
")"
[[ "$before_enabled" == "False" ]] || { echo "the downgraded registration must read as not enabled before the upgrade: $before_enabled" >&2; exit 1; }
install_memory "$test_home" claude copy >/dev/null
after_enabled="$(HOME="$test_home" python3 -c "
import importlib.util
spec = importlib.util.spec_from_file_location('register', '$test_home/.config/pa2s/memory/register.py')
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)
print(register.state()['claude']['enabled'])
")"
[[ "$after_enabled" == "True" ]] || { echo "a second install.sh run must upgrade the stale registration: $after_enabled" >&2; exit 1; }
grep -q 'foreign-stop"' "$test_home/.claude/settings.json"
grep -q '; exit 0' "$test_home/.claude/settings.json"
echo "a second install.sh run upgrades an already-registered client's stale hook command in place: PASS"

# Review round 2, finding 1(a): declining the "Proceed?" prompt must leave an existing,
# stale registration untouched -- the upgrade runs in the execute phase now, which a decline
# never reaches at all.
test_home="$TEST_ROOT/decline-no-upgrade"
mkdir -p "$test_home/.config/opencode/plugins"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
python3 -c "
import json
path = '$test_home/.claude/settings.json'
value = json.load(open(path))
entry = '$test_home/.config/pa2s/recall'
for event, groups in value['hooks'].items():
    for group in groups:
        for hook in group.get('hooks', []):
            if hook.get('command', '').startswith('python3 \"' + entry + '\" hook'):
                hook['command'] = f'python3 \"{entry}\" hook {event} --client claude'
                hook.pop('timeout', None)
json.dump(value, open(path, 'w'), indent=2)
"
before_stop="$(cat "$test_home/.claude/settings.json")"
echo n | HOME="$test_home" "$KIT_DIR/install.sh" --environment claude --features memory \
  --mode copy --on-exist overwrite >/dev/null
after_stop="$(cat "$test_home/.claude/settings.json")"
[[ "$before_stop" == "$after_stop" ]] || { echo "a declined install must not touch the registration" >&2; exit 1; }
must_not_match '; exit 0' "$test_home/.claude/settings.json"
echo "declining the install prompt leaves an existing registration untouched: PASS"

# Review round 2, finding 1(b): an update from a copy-mode install whose own installed
# register.py predates refresh_registered_commands/active_clients must still upgrade, using
# the FRESH register.py this same run just installed, never the stale one it ran under before
# the Installing phase.
test_home="$TEST_ROOT/update-from-older-copy"
mkdir -p "$test_home/.config/opencode/plugins"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
python3 -c "
import json
path = '$test_home/.claude/settings.json'
value = json.load(open(path))
entry = '$test_home/.config/pa2s/recall'
for event, groups in value['hooks'].items():
    for group in groups:
        for hook in group.get('hooks', []):
            if hook.get('command', '').startswith('python3 \"' + entry + '\" hook'):
                hook['command'] = f'python3 \"{entry}\" hook {event} --client claude'
                hook.pop('timeout', None)
json.dump(value, open(path, 'w'), indent=2)
"
# Simulate the installed copy predating this version: replace it with a stub that has neither
# function the upgrade needs. If the upgrade used THIS file, it would fail; the fix must
# instead see the fresh one `install.sh`'s own Installing phase is about to overwrite it with.
printf '%s\n' 'raise RuntimeError("this stub must never run: the upgrade must use the freshly installed register.py")' \
  > "$test_home/.config/pa2s/memory/register.py"
install_memory "$test_home" claude copy --on-exist overwrite >/dev/null
after_enabled="$(HOME="$test_home" python3 -c "
import importlib.util
spec = importlib.util.spec_from_file_location('register', '$test_home/.config/pa2s/memory/register.py')
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)
print(register.state()['claude']['enabled'])
")"
[[ "$after_enabled" == "True" ]] || { echo "an update from an older copy-mode install must still upgrade, via the fresh register.py: $after_enabled" >&2; exit 1; }
grep -q '; exit 0' "$test_home/.claude/settings.json"
echo "an update from an older copy-mode install upgrades using the freshly installed register.py: PASS"

# docs/briefs/2026-12-17-retire-automatic-checkpoint.md retired the automatic checkpoint
# request that was `PostToolUse`'s only use on Claude; this installed version never registers
# it again, and both the upgrade path (`install.sh`, which calls `refresh_registered_commands`)
# and `recall on claude` (`mutate_json`) must remove a kit-owned `PostToolUse` group an earlier
# install left behind, leaving a foreign hook on that same event untouched and leaving
# Stop/SessionStart/PreCompact registered either way.
seed_stale_posttooluse() {
  python3 -c "
import json
path = '$1'
value = json.load(open(path))
entry = '$2'
value.setdefault('hooks', {})['PostToolUse'] = [
    {'hooks': [{'type': 'command', 'command': 'python3 \"' + entry + '\" hook PostToolUse --client claude; exit 0', 'timeout': 15}]},
    {'hooks': [{'type': 'command', 'command': 'echo not-ours'}]},
]
json.dump(value, open(path, 'w'), indent=2)
"
}
assert_posttooluse_retired_foreign_kept() {
  local settings="$1" label="$2"
  grep -q 'recall\\" hook PostToolUse' "$settings" \
    && { echo "$label: the retired kit-owned PostToolUse group must be gone" >&2; exit 1; }
  grep -q 'echo not-ours' "$settings" \
    || { echo "$label: a foreign hook on the same retired event must survive" >&2; exit 1; }
  for event in Stop SessionStart PreCompact; do
    grep -q "\"$event\"" "$settings" || { echo "$label: $event must stay registered" >&2; exit 1; }
  done
}

test_home="$TEST_ROOT/posttooluse-retired-removed-by-install"
mkdir -p "$test_home/.config/opencode/plugins"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
seed_stale_posttooluse "$test_home/.claude/settings.json" "$test_home/.config/pa2s/recall"
grep -q '"PostToolUse"' "$test_home/.claude/settings.json" \
  || { echo "setup failed: PostToolUse was not seeded" >&2; exit 1; }
HOME="$test_home" "$KIT_DIR/install.sh" --environment claude --features doc-harness \
  --mode copy --on-exist skip --yes >/dev/null
assert_posttooluse_retired_foreign_kept "$test_home/.claude/settings.json" "install.sh"
echo "install.sh removes a retired PostToolUse group, keeps the foreign hook and Stop/SessionStart/PreCompact: PASS"

test_home="$TEST_ROOT/posttooluse-retired-removed-by-recall-on"
mkdir -p "$test_home/.config/opencode/plugins"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
seed_stale_posttooluse "$test_home/.claude/settings.json" "$test_home/.config/pa2s/recall"
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
assert_posttooluse_retired_foreign_kept "$test_home/.claude/settings.json" "recall on claude"
echo "recall on claude removes a retired PostToolUse group, keeps the foreign hook and Stop/SessionStart/PreCompact: PASS"

# Review round 3, finding 2: with `--on-exist skip` (the interactive default), the INSTALLED
# register.py is left exactly as it was, and before the fix it was that stale file the refresh
# loaded and ran -- an installed copy missing `active_clients()` made the whole install exit 1
# with a traceback, even on a run that does not select memory at all, skipping scope-guard
# registration and every later step. The fix runs the CHECKOUT's own register.py instead, so
# the stale installed copy must no longer matter: the hook is still refreshed, the install still
# exits 0, and a later feature (scope-guard) still runs.
test_home="$TEST_ROOT/skip-upgrade-with-stale-installed-copy"
mkdir -p "$test_home/.config/opencode/plugins"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
python3 -c "
import json
path = '$test_home/.claude/settings.json'
value = json.load(open(path))
entry = '$test_home/.config/pa2s/recall'
for event, groups in value['hooks'].items():
    for group in groups:
        for hook in group.get('hooks', []):
            if hook.get('command', '').startswith('python3 \"' + entry + '\" hook'):
                hook['command'] = f'python3 \"{entry}\" hook {event} --client claude'
                hook.pop('timeout', None)
json.dump(value, open(path, 'w'), indent=2)
"
# Simulate an installed copy that predates `active_clients()`/`refresh_registered_commands()`
# entirely -- exactly the real failure the review reproduced -- and never overwritten, since
# this run's own `--on-exist` is `skip`, the interactive default.
printf '%s\n' 'def on(*a, **k): raise RuntimeError("this stub must never run")' \
  > "$test_home/.config/pa2s/memory/register.py"
HOME="$test_home" "$KIT_DIR/install.sh" --environment claude --features memory,scope-guard \
  --mode copy --on-exist skip --yes --activate-scope-guard claude >/dev/null
[[ "$(cat "$test_home/.config/pa2s/memory/register.py")" == 'def on(*a, **k): raise RuntimeError("this stub must never run")' ]] \
  || { echo "setup check failed: the stale installed copy must stay untouched under --on-exist skip" >&2; exit 1; }
grep -q '; exit 0' "$test_home/.claude/settings.json" \
  || { echo "the hook must still be refreshed using the checkout's own register.py, not the stale installed copy" >&2; exit 1; }
test -f "$test_home/.config/pa2s/scope-guard/scope_guard_register.py" \
  || { echo "a later feature (scope-guard) must still have run" >&2; exit 1; }
echo "a skip-mode update with a stale installed register.py still refreshes the hook and finishes the install: PASS"

# Task item 1: the closing summary's "(hook command/timeout refreshed this run)" note must be
# true in all three cases -- a --dry-run (which never calls refresh_registered_commands, only
# echoes the plan), a failed refresh (which prints its own warning), and a genuine, successful
# refresh.
test_home="$TEST_ROOT/refresh-note-truthful"
mkdir -p "$test_home/.config/opencode/plugins"
install_memory "$test_home" claude copy >/dev/null
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null

dry_output="$(HOME="$test_home" "$KIT_DIR/install.sh" --environment claude --features memory \
  --mode copy --on-exist skip --yes --dry-run)"
grep -q 'hook command/timeout refreshed this run' <<<"$dry_output" \
  && { echo "a --dry-run summary must not claim the hook was refreshed this run" >&2; exit 1; }
grep -q 'would be refreshed' <<<"$dry_output" \
  || { echo "a --dry-run summary must say the refresh would happen, not stay silent" >&2; exit 1; }

# Force the refresh itself to fail (never `active_clients`, which reads the same file and would
# then report no clients at all, masking this case): downgrade to the stale hook form so a write
# is actually attempted, then deny write access to the directory `atomic_json` must create its
# temp file and backup in.
python3 -c "
import json
path = '$test_home/.claude/settings.json'
value = json.load(open(path))
entry = '$test_home/.config/pa2s/recall'
for event, groups in value['hooks'].items():
    for group in groups:
        for hook in group.get('hooks', []):
            if hook.get('command', '').startswith('python3 \"' + entry + '\" hook'):
                hook['command'] = f'python3 \"{entry}\" hook {event} --client claude'
                hook.pop('timeout', None)
json.dump(value, open(path, 'w'), indent=2)
"
chmod 555 "$test_home/.claude"
set +e
fail_output="$(HOME="$test_home" "$KIT_DIR/install.sh" --environment claude --features memory \
  --mode copy --on-exist skip --yes 2>&1)"
set -e
chmod 755 "$test_home/.claude"
grep -q 'hook command/timeout refreshed this run' <<<"$fail_output" \
  && { echo "a summary must not claim the hook was refreshed this run when the refresh itself failed" >&2; exit 1; }
grep -q 'NOT refreshed this run' <<<"$fail_output" \
  || { echo "a failed refresh must say so in the summary" >&2; exit 1; }

# Repair the fixture and confirm a genuine, successful refresh still says so.
printf '%s\n' '{"foreign":"keep","hooks":{"Stop":[{"hooks":[{"type":"command","command":"foreign-stop"}]}]}}' > "$test_home/.claude/settings.json"
HOME="$test_home" python3 "$test_home/.config/pa2s/memory/register.py" on claude >/dev/null
ok_output="$(HOME="$test_home" "$KIT_DIR/install.sh" --environment claude --features memory \
  --mode copy --on-exist skip --yes)"
grep -q 'hook command/timeout refreshed this run' <<<"$ok_output" \
  || { echo "a genuine, successful refresh must still say so in the summary" >&2; exit 1; }
echo "a dry-run, a failed refresh and a successful refresh each describe themselves truthfully: PASS"

# Antigravity-only memory install + bare `recall on` activates only agy (not Claude or Codex)
for mode in copy symlink; do
  agy_home="$TEST_ROOT/agy-only-$mode"
  mkdir -p "$agy_home/.gemini/config"
  cat > "$agy_home/.gemini/config/hooks.json" <<'JSON'
{
  "foreign": "keep",
  "hooks": {
    "enabled": false,
    "Stop": [
      {
        "name": "foreign-agy",
        "type": "command",
        "command": "echo keep"
      }
    ]
  }
}
JSON
  cp "$agy_home/.gemini/config/hooks.json" "$TEST_ROOT/agy-only-$mode-before.json"
  install_memory "$agy_home" agy "$mode" >/dev/null
  test -f "$agy_home/.gemini/config/skills/pa2s-recall/SKILL.md"
  test -f "$agy_home/.gemini/config/skills/pa2s-save/SKILL.md"
  test -f "$agy_home/.gemini/config/skills/pa2s-resume/SKILL.md"
  test ! -e "$agy_home/.claude/skills/pa2s-recall"
  test ! -e "$agy_home/.agents/skills/pa2s-recall"
  HOME="$agy_home" python3 "$agy_home/.config/pa2s/recall" on >/dev/null
  test ! -e "$agy_home/.claude/settings.json"
  test ! -e "$agy_home/.codex/hooks.json"
  python3 - "$agy_home/.gemini/config/hooks.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
assert data["foreign"] == "keep"
assert data["hooks"]["enabled"] is False
assert len(data["hooks"]["Stop"]) == 1
assert data["hooks"]["Stop"][0]["name"] == "foreign-agy"
grp = data["pa2s-memory"]
assert grp["Stop"][0]["name"] == "pa2s-memory"
assert "--client agy; exit 0" in grp["Stop"][0]["command"]
assert grp["PreInvocation"][0]["name"] == "pa2s-memory"
PY
  HOME="$agy_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
  cmp "$agy_home/.gemini/config/hooks.json" "$TEST_ROOT/agy-only-$mode-before.json"
  test ! -e "$agy_home/.gemini/config/skills/pa2s-recall"
done
echo "agy-only dormant memory install, bare recall on, flat hooks, and uninstall: PASS"

# Upgrade safety under --on-exist skip vs overwrite for pre-agy memory installs
pre_agy_home="$TEST_ROOT/pre-agy-upgrade"
install_memory "$pre_agy_home" claude copy >/dev/null
# Replace installed register.py and recall with pre-agy stubs (no 'agy' in CLIENTS / hook choices)
cat > "$pre_agy_home/.config/pa2s/memory/register.py" <<'PY'
import argparse, json, os, pathlib, sys
CLIENTS = ("claude", "codex", "opencode")
def active_clients(): return []
def state(): return {"claude": {"installed": True, "enabled": False, "todo": [], "retention": {}}, "codex": {"installed": True, "enabled": False, "todo": [], "retention": {}}, "opencode": {"installed": False, "enabled": False, "todo": [], "retention": {}}, "activation_flag": None}
def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("on", "off", "unregister"))
    p.add_argument("clients", nargs="*", choices=CLIENTS)
    p.add_argument("--dry-run", action="store_true")
    p.parse_args(argv)
    return 0
if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
PY
printf '#!/usr/bin/env python3\n# pre-agy recall stub\n' > "$pre_agy_home/.config/pa2s/recall"
if HOME="$pre_agy_home" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/pre-agy-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over pre-agy copy" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/pre-agy-skip.err"
test ! -e "$pre_agy_home/.gemini/config/skills/pa2s-recall"

HOME="$pre_agy_home" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist overwrite --yes >/dev/null
mkdir -p "$pre_agy_home/.gemini/config"
printf '{"hooks":{"Stop":[{"name":"foreign-keep","type":"command","command":"keep"}]}}\n' \
  > "$pre_agy_home/.gemini/config/hooks.json"
HOME="$pre_agy_home" python3 "$pre_agy_home/.config/pa2s/recall" on agy >/dev/null
grep -q 'recall\\" hook Stop --client agy' "$pre_agy_home/.gemini/config/hooks.json"
HOME="$pre_agy_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
must_not_match '/pa2s/recall' "$pre_agy_home/.gemini/config/hooks.json"
grep -q 'foreign-keep' "$pre_agy_home/.gemini/config/hooks.json"
echo "pre-agy --on-exist skip refusal and --on-exist overwrite upgrade -> recall on agy -> uninstall: PASS"

# Non-agy --on-exist skip install with pre-agy register.py + uninstall passes only supported CLIENTS
non_agy_stub_home="$TEST_ROOT/non-agy-stub"
install_memory "$non_agy_stub_home" claude copy >/dev/null
mkdir -p "$non_agy_stub_home/.claude"
printf '%s\n' '{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"foreign-claude-stop"}]}]}}' \
  > "$non_agy_stub_home/.claude/settings.json"
cat > "$non_agy_stub_home/.config/pa2s/memory/register.py" <<'PY'
import argparse, json, os, pathlib, sys
CLIENTS = ("claude", "codex", "opencode")
def active_clients(): return []
def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("on", "off", "unregister"))
    p.add_argument("clients", nargs="*", choices=CLIENTS)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if args.action in ("off", "unregister") and "agy" in args.clients:
        raise SystemExit(2)
    return 0
if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
PY
# Re-hash stub recall/register? No: install.sh --on-exist skip keeps retained register.py when claude only
HOME="$non_agy_stub_home" "$KIT_DIR/install.sh" --environment claude --features memory \
  --mode copy --on-exist skip --yes >/dev/null
HOME="$non_agy_stub_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
grep -q 'foreign-claude-stop' "$non_agy_stub_home/.claude/settings.json"
echo "non-agy --on-exist skip install and version-safe uninstall against pre-agy register.py: PASS"

# Weak-stub upgrade safety under --on-exist skip (CLIENTS=('agy',) + unrelated 'agy' literal in recall)
weak_stub_home="$TEST_ROOT/weak-stub-skip"
install_memory "$weak_stub_home" claude copy >/dev/null
cat > "$weak_stub_home/.config/pa2s/memory/register.py" <<'PY'
CLIENTS = ("agy",)
AGY_EVENTS = ("PreInvocation", "Stop")
PY
cat > "$weak_stub_home/.config/pa2s/recall" <<'PY'
#!/usr/bin/env python3
print("agy")
PY
if HOME="$weak_stub_home" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/weak-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over weak partial stub" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/weak-stub-skip.err"
test ! -e "$weak_stub_home/.gemini/config/skills/pa2s-recall"

# Unrelated Claude skill named `recall` in an agy-only install must not activate Claude on bare `recall on`
unrelated_claude_home="$TEST_ROOT/agy-unrelated-claude"
mkdir -p "$unrelated_claude_home/.claude/skills/recall" "$unrelated_claude_home/.gemini/config"
printf '# unrelated recall note\n' > "$unrelated_claude_home/.claude/skills/recall/SKILL.md"
install_memory "$unrelated_claude_home" agy copy >/dev/null
HOME="$unrelated_claude_home" python3 "$unrelated_claude_home/.config/pa2s/recall" on >/dev/null
test ! -e "$unrelated_claude_home/.claude/settings.json"
test -f "$unrelated_claude_home/.gemini/config/hooks.json"
if HOME="$unrelated_claude_home" python3 "$unrelated_claude_home/.config/pa2s/recall" on claude >/dev/null 2>&1; then
  echo "expected recall on claude to refuse when only an unrelated Claude skill exists in an agy-only install" >&2; exit 1
fi

# Mixed-version --on-exist skip preflight: current recall/register.py with empty agy_reader.py and importer lacking agy
mixed_stub_home="$TEST_ROOT/mixed-stub-skip"
install_memory "$mixed_stub_home" claude copy >/dev/null
: > "$mixed_stub_home/.config/pa2s/memory/agy_reader.py"
python3 - "$mixed_stub_home/.config/pa2s/memory/importer.py" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
text = p.read_text(encoding='utf-8').replace(", 'agy': 'agy_reader'", '')
p.write_text(text, encoding='utf-8')
PY
if HOME="$mixed_stub_home" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/mixed-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over mixed-version package lacking agy importer/reader" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/mixed-stub-skip.err"
test ! -e "$mixed_stub_home/.gemini/config/skills/pa2s-recall"

# Mixed-version --on-exist skip preflight: current recall/register/importer/reader/paths with pre-M2 checkpoint.py/slices.py
stale_hooks_stub="$TEST_ROOT/stale-hooks-stub-skip"
install_memory "$stale_hooks_stub" claude copy >/dev/null
cat > "$stale_hooks_stub/.config/pa2s/memory/checkpoint.py" <<'PY'
DEFAULT_THRESHOLD = 0.85
PY
cat > "$stale_hooks_stub/.config/pa2s/memory/slices.py" <<'PY'
def after_compaction_slice(*a, **k):
    return ''
PY
if HOME="$stale_hooks_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/stale-hooks-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over pre-M2 checkpoint.py/slices.py" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/stale-hooks-stub-skip.err"
test ! -e "$stale_hooks_stub/.gemini/config/skills/pa2s-recall"

# Mixed-version --on-exist skip preflight: updated --client choices in recall CLI with pre-M2 hook dispatch
stale_hook_dispatch_stub="$TEST_ROOT/stale-hook-dispatch-stub-skip"
install_memory "$stale_hook_dispatch_stub" claude copy >/dev/null
python3 - "$stale_hook_dispatch_stub/.config/pa2s/recall" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text("""import argparse
def _emit_checkpoint_request_if_due(client, event, session_id, root, payload):
    return None
def _do_hook(client, event, payload, importer, mpaths, slices):
    session_id = payload.get("session_id")
    if event == "SessionStart" and payload.get("source") == "compact" and session_id:
        print("legacy")
def main():
    sub = argparse.ArgumentParser().add_subparsers(dest="command")
    import_p = sub.add_parser("import")
    import_p.add_argument("--client", choices=("claude", "codex", "opencode", "agy"))
    hook_p = sub.add_parser("hook")
    hook_p.add_argument("--client", required=True, choices=("claude", "codex", "agy"))
""", encoding="utf-8")
PY
if HOME="$stale_hook_dispatch_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/stale-hook-dispatch-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over recall entry point lacking PreInvocation/Stop dispatch" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/stale-hook-dispatch-stub-skip.err"
test ! -e "$stale_hook_dispatch_stub/.gemini/config/skills/pa2s-recall"

# Mixed-version --on-exist skip preflight: current recall/reader/checkpoint/slices + importer declaring agy without single-session resolution
stale_importer_stub="$TEST_ROOT/stale-importer-stub-skip"
install_memory "$stale_importer_stub" claude copy >/dev/null
python3 - "$stale_importer_stub/.config/pa2s/memory/importer.py" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text("""CLIENT_MODULES = {'claude': 'claude_reader', 'codex': 'codex_reader', 'opencode': 'opencode', 'agy': 'agy_reader'}
def import_session(root, client, session_id, path=None, env=None, budget=None):
    return {}
""", encoding="utf-8")
PY
if HOME="$stale_importer_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/stale-importer-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over stale importer lacking single-session resolution" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/stale-importer-stub-skip.err"
test ! -e "$stale_importer_stub/.gemini/config/skills/pa2s-recall"

# Mixed-version --on-exist skip preflight: retained agy_reader.py whose resolve_session_file misses env=None
stale_sig_reader_stub="$TEST_ROOT/stale-sig-reader-stub-skip"
install_memory "$stale_sig_reader_stub" claude copy >/dev/null
python3 - "$stale_sig_reader_stub/.config/pa2s/memory/agy_reader.py" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text("""CLIENT = 'agy'
def _uri_to_path(uri):
    return None
def discover_session_files(env=None, deadline=None):
    return []
def read_session(entry, cursor, deadline=None, handle=None):
    return None
def resolve_session_file(session_id):
    return None
def transcript_path_for(session_id, raw_path=None):
    return None
def session_meta(cursor):
    return None, None, 'cli'
def session_name(cursor):
    return None
def read_prompt_history(env=None, deadline=None):
    return []
""", encoding="utf-8")
PY
if HOME="$stale_sig_reader_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/stale-sig-reader-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over agy_reader.py resolve_session_file lacking env=None" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/stale-sig-reader-stub-skip.err"
test ! -e "$stale_sig_reader_stub/.gemini/config/skills/pa2s-recall"
test ! -e "$stale_sig_reader_stub/.gemini/config/hooks.json"

# Mixed-version --on-exist skip preflight: retained agy_reader.py with reordered resolve_session_file(env=None, session_id=None)
reordered_sig_reader_stub="$TEST_ROOT/reordered-sig-reader-stub-skip"
install_memory "$reordered_sig_reader_stub" claude copy >/dev/null
python3 - "$reordered_sig_reader_stub/.config/pa2s/memory/agy_reader.py" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text("""CLIENT = 'agy'
def _uri_to_path(uri):
    return None
def discover_session_files(env=None, deadline=None, handle=None):
    return []
def read_session(entry, cursor, deadline=None, handle=None):
    return None
def resolve_session_file(env=None, session_id=None):
    return None
def transcript_path_for(session_id, env=None, raw_path=None):
    return None
def session_signature(entry, env=None, handle=None):
    return None
def history_project(entry):
    return None
def session_meta(cursor):
    return None, None, 'cli'
def session_name(cursor):
    return None
def read_prompt_history(env=None, deadline=None):
    return []
""", encoding="utf-8")
PY
if HOME="$reordered_sig_reader_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/reordered-sig-reader-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over reordered resolve_session_file(env=None, session_id=None)" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/reordered-sig-reader-stub-skip.err"
test ! -e "$reordered_sig_reader_stub/.gemini/config/skills/pa2s-recall"
test ! -e "$reordered_sig_reader_stub/.gemini/config/hooks.json"

# Mixed-version --on-exist skip preflight: retained agy_reader.py with keyword-only env in session_signature
kwonly_sig_reader_stub="$TEST_ROOT/kwonly-sig-reader-stub-skip"
install_memory "$kwonly_sig_reader_stub" claude copy >/dev/null
python3 - "$kwonly_sig_reader_stub/.config/pa2s/memory/agy_reader.py" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text("""CLIENT = 'agy'
def _uri_to_path(uri):
    return None
def discover_session_files(env=None, deadline=None, handle=None):
    return []
def read_session(entry, cursor, deadline=None, handle=None):
    return None
def resolve_session_file(session_id, env=None):
    return None
def transcript_path_for(session_id, env=None, raw_path=None):
    return None
def session_signature(entry, *, env=None, handle=None):
    return None
def history_project(entry):
    return None
def session_meta(cursor):
    return None, None, 'cli'
def session_name(cursor):
    return None
def read_prompt_history(env=None, deadline=None):
    return []
""", encoding="utf-8")
PY
if HOME="$kwonly_sig_reader_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/kwonly-sig-reader-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over session_signature(entry, *, env=None, handle=None)" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/kwonly-sig-reader-stub-skip.err"
test ! -e "$kwonly_sig_reader_stub/.gemini/config/skills/pa2s-recall"
test ! -e "$kwonly_sig_reader_stub/.gemini/config/hooks.json"

# Mixed-version --on-exist skip preflight: real importer.py with ONLY import_session altered to require keyword-only path
kwonly_path_importer_stub="$TEST_ROOT/kwonly-path-importer-stub-skip"
install_memory "$kwonly_path_importer_stub" claude copy >/dev/null
python3 - "$KIT_DIR/shared/memory/importer.py" "$kwonly_path_importer_stub/.config/pa2s/memory/importer.py" <<'PY'
import pathlib, sys
src = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
old = "def import_session(root, client, session_id, path=None, env=None, budget=None, working_dir=None):"
new = "def import_session(root, client, session_id, *, path, env=None, budget=None, working_dir=None):"
assert old in src
pathlib.Path(sys.argv[2]).write_text(src.replace(old, new, 1), encoding="utf-8")
PY
if HOME="$kwonly_path_importer_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/kwonly-path-importer-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over import_session requiring keyword-only path" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/kwonly-path-importer-stub-skip.err"
test ! -e "$kwonly_path_importer_stub/.gemini/config/skills/pa2s-recall"
test ! -e "$kwonly_path_importer_stub/.gemini/config/hooks.json"

# Mixed-version --on-exist skip preflight: retained register.py declaring CLIENTS/AGY_EVENTS/AGY_HOOK_GROUP without agy runtime support
const_only_register_stub="$TEST_ROOT/const-only-register-stub-skip"
install_memory "$const_only_register_stub" claude copy >/dev/null
cat > "$const_only_register_stub/.config/pa2s/memory/register.py" <<'PY'
import argparse, pathlib, sys
CLIENTS = ("claude", "codex", "opencode", "agy")
AGY_EVENTS = ("PreInvocation", "Stop")
AGY_HOOK_GROUP = "pa2s-memory"
def events(runtime):
    if runtime == "claude":
        return ("SessionStart", "PreCompact", "Stop")
    if runtime == "codex":
        return ("SessionStart", "Stop")
    raise KeyError(runtime)
def settings_path(runtime):
    return pathlib.Path.home() / (".claude/settings.json" if runtime == "claude" else ".codex/hooks.json")
def hook_for(event, runtime):
    return {}
def json_enabled(runtime):
    return False
def mutate_json(runtime, enable, dry_run):
    return False
def installed(runtime):
    return runtime == "claude"
def refresh_registered_commands(runtime, dry_run):
    return False
def any_registered():
    return False
def active_clients():
    return []
def state():
    return {"claude": {"installed": True, "enabled": False, "todo": [], "retention": {}}, "activation_flag": None}
def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("on", "off", "unregister"))
    p.add_argument("clients", nargs="*", choices=CLIENTS)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    for client in args.clients:
        if client not in ("claude", "codex", "opencode"):
            print(f"recall: {client}", file=sys.stderr)
            return 1
    return 0
if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
PY
if HOME="$const_only_register_stub" python3 "$const_only_register_stub/.config/pa2s/recall" on agy --dry-run >/dev/null 2>&1; then
  echo "expected baseline register stub to fail recall on agy --dry-run" >&2; exit 1
fi
if HOME="$const_only_register_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/const-only-register-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over register.py declaring agy constants without agy support" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/const-only-register-stub-skip.err"
test ! -e "$const_only_register_stub/.gemini/config/skills/pa2s-recall"
test ! -e "$const_only_register_stub/.gemini/config/hooks.json"

# Round-18 regression: real register.py with ONLY main() altered to pre-agy bare activation
# (breaks `recall on --dry-run` in agy-only install while explicit `recall on agy --dry-run` succeeds)
stale_main_register_stub="$TEST_ROOT/stale-main-register-stub-skip"
install_memory "$stale_main_register_stub" agy copy >/dev/null
python3 - "$KIT_DIR/shared/memory/register.py" "$stale_main_register_stub/.config/pa2s/memory/register.py" <<'PY'
import pathlib, sys
src = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
old = """    if args.clients:
        targets = args.clients
    elif enable:
        targets = _bare_on_targets(held)
    else:
        targets = list(CLIENTS)"""
new = """    targets = args.clients or [name for name in CLIENTS if name not in held]"""
assert old in src
pathlib.Path(sys.argv[2]).write_text(src.replace(old, new, 1), encoding="utf-8")
PY
if HOME="$stale_main_register_stub" python3 "$stale_main_register_stub/.config/pa2s/recall" on --dry-run >/dev/null 2>"$TEST_ROOT/stale-main-bare.err"; then
  echo "expected altered register.py main() to fail bare recall on --dry-run in agy-only home" >&2; exit 1
fi
grep -q 'memory for claude is not installed' "$TEST_ROOT/stale-main-bare.err"
HOME="$stale_main_register_stub" python3 "$stale_main_register_stub/.config/pa2s/recall" on agy --dry-run >/dev/null
rm -rf "$stale_main_register_stub/.gemini"
if HOME="$stale_main_register_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/stale-main-register-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip when register.py main() breaks bare recall on" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/stale-main-register-stub-skip.err"
test ! -e "$stale_main_register_stub/.gemini/config/skills/pa2s-recall"
test ! -e "$stale_main_register_stub/.gemini/config/hooks.json"

# Positive idempotent upgrade: up-to-date claude copy install + `--environment agy --features memory --on-exist skip` succeeds
current_claude_then_agy="$TEST_ROOT/current-claude-then-agy"
install_memory "$current_claude_then_agy" claude copy >/dev/null
HOME="$current_claude_then_agy" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes >/dev/null
test -f "$current_claude_then_agy/.gemini/config/skills/pa2s-recall/SKILL.md"
HOME="$current_claude_then_agy" python3 "$current_claude_then_agy/.config/pa2s/recall" on agy --dry-run >/dev/null

# Round-19 regression: stale session_scan.py missing deadline alongside current recall & memory/*.py must be refused
stale_scan_stub="$TEST_ROOT/stale-scan-stub-skip"
install_memory "$stale_scan_stub" claude copy >/dev/null
python3 - "$KIT_DIR/shared/session_scan.py" "$stale_scan_stub/.config/pa2s/session_scan.py" <<'PY'
import pathlib, sys
src = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
old = "def scan_claude_session(path, state, light=False, deadline=None, memory=False):"
new = "def scan_claude_session(path, state, light=False, memory=False):"
assert old in src
pathlib.Path(sys.argv[2]).write_text(src.replace(old, new, 1), encoding="utf-8")
PY
if HOME="$stale_scan_stub" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/stale-scan-stub-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over stale session_scan.py" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/stale-scan-stub-skip.err"
test ! -e "$stale_scan_stub/.gemini/config/skills/pa2s-recall"
test ! -e "$stale_scan_stub/.gemini/config/hooks.json"

# Round-20 regression: supervision-only install leaves current session_scan.py without recall/memory;
# adding `--environment agy --features memory --on-exist skip` must retain the scanner and succeed,
# whereas a stale scanner from an older supervision-only install must still be refused before writes.
sup_then_agy="$TEST_ROOT/sup-then-agy-skip"
mkdir -p "$sup_then_agy"
HOME="$sup_then_agy" "$KIT_DIR/install.sh" --environment codex --features supervision \
  --mode copy --on-exist skip --yes >/dev/null
test -f "$sup_then_agy/.config/pa2s/session_scan.py"
test ! -e "$sup_then_agy/.config/pa2s/recall"
HOME="$sup_then_agy" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes >/dev/null
test -f "$sup_then_agy/.config/pa2s/recall"
test -f "$sup_then_agy/.gemini/config/skills/pa2s-recall/SKILL.md"
HOME="$sup_then_agy" python3 "$sup_then_agy/.config/pa2s/recall" on agy --dry-run >/dev/null

stale_sup_only="$TEST_ROOT/stale-sup-only-skip"
mkdir -p "$stale_sup_only"
HOME="$stale_sup_only" "$KIT_DIR/install.sh" --environment codex --features supervision \
  --mode copy --on-exist skip --yes >/dev/null
python3 - "$KIT_DIR/shared/session_scan.py" "$stale_sup_only/.config/pa2s/session_scan.py" <<'PY'
import pathlib, sys
src = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
old = "def scan_claude_session(path, state, light=False, deadline=None, memory=False):"
new = "def scan_claude_session(path, state, light=False, memory=False):"
assert old in src
pathlib.Path(sys.argv[2]).write_text(src.replace(old, new, 1), encoding="utf-8")
PY
if HOME="$stale_sup_only" "$KIT_DIR/install.sh" --environment agy --features memory \
  --mode copy --on-exist skip --yes > "$TEST_ROOT/stale-sup-only-skip.err" 2>&1; then
  echo "expected preflight refusal under --on-exist skip over stale supervision-only session_scan.py" >&2; exit 1
fi
grep -q 'Antigravity memory upgrade conflict under --on-exist skip' "$TEST_ROOT/stale-sup-only-skip.err"
test ! -e "$stale_sup_only/.config/pa2s/recall"
test ! -e "$stale_sup_only/.gemini/config/skills/pa2s-recall"
test ! -e "$stale_sup_only/.gemini/config/hooks.json"

# Symlinked MRCALL_KIT_HOME -> ~/.config/pa2s: recall off agy and uninstall.sh without MRCALL_KIT_HOME
# must still recognize and remove the owned pa2s-memory hooks while keeping foreign entries untouched.
sym_off_home="$TEST_ROOT/sym-kithome-off"
sym_off_link="$TEST_ROOT/sym-kithome-off-link"
install_memory "$sym_off_home" agy copy >/dev/null
printf '%s\n' '{"hooks":{"Stop":[{"name":"foreign-sym-off","type":"command","command":"echo keep"}]}}' > "$sym_off_home/.gemini/config/hooks.json"
ln -s "$sym_off_home/.config/pa2s" "$sym_off_link"
HOME="$sym_off_home" MRCALL_KIT_HOME="$sym_off_link" python3 "$sym_off_link/recall" on agy >/dev/null
grep -q 'pa2s-memory' "$sym_off_home/.gemini/config/hooks.json"
env -u MRCALL_KIT_HOME HOME="$sym_off_home" python3 "$sym_off_home/.config/pa2s/recall" off agy >/dev/null
if grep -q 'pa2s-memory' "$sym_off_home/.gemini/config/hooks.json"; then
  echo "expected recall off agy without MRCALL_KIT_HOME to remove hooks registered via symlinked MRCALL_KIT_HOME" >&2; exit 1
fi
test ! -e "$sym_off_home/.config/pa2s/memory.on"
grep -q 'foreign-sym-off' "$sym_off_home/.gemini/config/hooks.json"

sym_un_home="$TEST_ROOT/sym-kithome-uninstall"
sym_un_link="$TEST_ROOT/sym-kithome-uninstall-link"
install_memory "$sym_un_home" agy copy >/dev/null
printf '%s\n' '{"hooks":{"Stop":[{"name":"foreign-sym-un","type":"command","command":"echo keep"}]}}' > "$sym_un_home/.gemini/config/hooks.json"
ln -s "$sym_un_home/.config/pa2s" "$sym_un_link"
HOME="$sym_un_home" MRCALL_KIT_HOME="$sym_un_link" python3 "$sym_un_link/recall" on agy >/dev/null
grep -q 'pa2s-memory' "$sym_un_home/.gemini/config/hooks.json"
env -u MRCALL_KIT_HOME HOME="$sym_un_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
if grep -q 'pa2s-memory' "$sym_un_home/.gemini/config/hooks.json"; then
  echo "expected uninstall.sh without MRCALL_KIT_HOME to remove hooks registered via symlinked MRCALL_KIT_HOME" >&2; exit 1
fi
test ! -e "$sym_un_home/.config/pa2s/recall"
test ! -e "$sym_un_home/.config/pa2s/memory/agy_reader.py"
grep -q 'foreign-sym-un' "$sym_un_home/.gemini/config/hooks.json"

# Two independent kit installations sharing one hooks.json: inherited MRCALL_KIT_HOME="$other_kit"
# must NOT redirect install.sh or uninstall.sh (dry-run or real) away from $HOME/.config/pa2s.
indep_home="$TEST_ROOT/indep-kithome-uninstall"
other_kit="$TEST_ROOT/indep-other-kit"
mkdir -p "$other_kit"
cp "$KIT_DIR/shared/scripts/session_recall.py" "$other_kit/recall"
install_memory "$indep_home" agy copy >/dev/null
env -u MRCALL_KIT_HOME HOME="$indep_home" python3 "$indep_home/.config/pa2s/recall" on agy >/dev/null
python3 - "$indep_home/.gemini/config/hooks.json" "$other_kit/recall" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
other_recall = sys.argv[2]
data = json.loads(p.read_text(encoding='utf-8'))
grp = data['pa2s-memory']
for ev in ('PreInvocation', 'Stop'):
    grp[ev].append({
        'type': 'command',
        'name': 'pa2s-memory',
        'command': f'python3 "{other_recall}" hook {ev} --client agy; exit 0',
        'timeout': 99,
    })
p.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
PY
HOME="$indep_home" MRCALL_KIT_HOME="$other_kit" "$KIT_DIR/install.sh" --environment agy --features memory --mode copy --on-exist skip --yes >/dev/null
HOME="$indep_home" MRCALL_KIT_HOME="$other_kit" "$KIT_DIR/uninstall.sh" --yes --dry-run >/dev/null
test -f "$indep_home/.config/pa2s/recall"
HOME="$indep_home" MRCALL_KIT_HOME="$other_kit" "$KIT_DIR/uninstall.sh" --yes >/dev/null
test ! -e "$indep_home/.config/pa2s/recall"
python3 - "$indep_home/.gemini/config/hooks.json" "$indep_home/.config/pa2s/recall" "$other_kit/recall" <<'PY'
import json, pathlib, sys
data = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))
default_recall, other_recall = sys.argv[2], sys.argv[3]
grp = data.get('pa2s-memory', {})
for ev in ('PreInvocation', 'Stop'):
    cmds = [e.get('command', '') for e in grp.get(ev, [])]
    assert not any(default_recall in c for c in cmds), f'default hook remained in {ev}: {cmds}'
    matched = [e for e in grp.get(ev, []) if other_recall in e.get('command', '')]
    assert len(matched) == 1 and matched[0].get('timeout') == 99, f'other kit hook altered in {ev}: {grp.get(ev)}'
PY

echo "weak-stub skip preflight, mixed-version reader/importer/register/scanner/checkpoint/slices/recall-dispatch/signature checks, and unrelated-skill isolation: PASS"
