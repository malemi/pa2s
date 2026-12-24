#!/usr/bin/env bash
# The scripts an operator's machine runs with the `bash` first on its PATH run on
# the oldest bash it may have: /bin/bash on a Mac is GNU bash 3.2, which Apple
# ships and does not update. Before this gate, install.sh stopped under it on an
# empty array (`set -u` before bash 4.4) and uninstall.sh did not even parse
# (associative arrays, `[[ -v ]]`). See docs/briefs/2026-10-19-bash-3-2-installers.md.
#
# The bash under test is /bin/bash when it exists, else the first bash on PATH;
# the installers are run through it explicitly, so their shebang does not choose.
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Resolved: on a Mac mktemp answers under /var, a symlink, and the verification
# warnings helper refuses a state path through a symlink (a HOME never is one).
TEST_ROOT="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$TEST_ROOT"' EXIT
# The uninstaller reads the crontab: an empty one, never the machine's own.
mkdir -p "$TEST_ROOT/bin"
printf '#!/bin/sh\nexit 0\n' > "$TEST_ROOT/bin/crontab"; chmod +x "$TEST_ROOT/bin/crontab"
export PATH="$TEST_ROOT/bin:$PATH"

if [[ -x /bin/bash ]]; then OLD_BASH=/bin/bash; else OLD_BASH="$(command -v bash)"; fi
echo "bash under test: $OLD_BASH ($("$OLD_BASH" -c 'echo "$BASH_VERSION"'))"

read -r OLD_BASH_MAJOR OLD_BASH_MINOR < <("$OLD_BASH" -c 'echo "${BASH_VERSINFO[0]} ${BASH_VERSINFO[1]}"')
if (( OLD_BASH_MAJOR > 3 || (OLD_BASH_MAJOR == 3 && OLD_BASH_MINOR > 2) )); then
  echo "bash under test is newer than 3.2 ($OLD_BASH_MAJOR.$OLD_BASH_MINOR); the other install tests cover it. SKIP"
  exit 0
fi

fail() { echo "FAIL: $*"; exit 1; }

# One command of a run, from the kit's directory, in the run's HOME and with nothing
# to read. A command that fails shows all it printed: the uninstaller stops on some
# errors that a helper reports on standard output only.
step() {
  local what="$1" log="$TEST_ROOT/step.log" status=0; shift
  (cd "$KIT_DIR" && HOME="$home" "$@") < /dev/null > "$log" 2>&1 || status=$?
  (( status == 0 )) || { sed 's/^/    /' "$log"; fail "$what (exit $status)"; }
}

for script in install.sh uninstall.sh shared/scripts/ai-help.sh shared/scripts/ai-tutorial.sh; do
  "$OLD_BASH" -n "$KIT_DIR/$script" || fail "$script does not parse"
done

# An install and its uninstall in a sandboxed HOME: once with no runtime to
# register verification warnings for (an empty array), once with all of them.
run() {
  local name="$1"; shift
  local home="$TEST_ROOT/$name"
  mkdir -p "$home"
  local flags=(--environment all --features all --mode symlink --on-exist overwrite "$@")
  step "$name: install --dry-run" "$OLD_BASH" ./install.sh "${flags[@]}" --dry-run
  step "$name: install" "$OLD_BASH" ./install.sh "${flags[@]}" --yes
  local manifest="$home/.config/mrcall-ai-kit/installed.tsv"
  [[ -s "$manifest" ]] || fail "$name: no manifest after install"
  local recorded; recorded="$(cut -f3 "$manifest" | sort -u)"
  # The installed helpers, run the way the /ai-help and /ai-tutorial commands run them.
  local helper arg
  for helper in ai-help.sh ai-tutorial.sh; do
    for arg in "" all; do
      step "$name: installed $helper ${arg:-(no argument)}" "$OLD_BASH" "$home/.config/mrcall-ai-kit/$helper" $arg
    done
  done
  # A reinstall over the first, keeping backups: every destination twice in the
  # manifest (last line wins), each with a backup; one kit file then modified, so
  # the uninstall keeps it and the manifest rewrite keeps its line.
  step "$name: reinstall with backups" "$OLD_BASH" ./install.sh "${flags[@]/overwrite/backup}" --yes
  local modified="$home/.codex/agents/verify.toml"
  [[ -f "$modified" && ! -L "$modified" ]] || fail "$name: expected a copied file at $modified"
  echo "# modified" >> "$modified"
  # The hooks are turned on, explicitly for every client, before the
  # uninstall: the five blocks uninstall.sh gained after the contributor's
  # version (dashboard, supervision, session memory, automatic av,
  # Antigravity) must not skip past a hook that is actually registered.
  step "$name: recall on" python3 "$home/.config/mrcall-ai-kit/recall" on claude codex agy opencode
  step "$name: uninstall --dry-run" "$OLD_BASH" ./uninstall.sh --dry-run
  step "$name: uninstall" "$OLD_BASH" ./uninstall.sh --yes --restore-backups
  # Only the modified file stays, and the rewritten manifest keeps its one line.
  [[ "$(cut -f3 "$manifest")" == "$modified" ]] || fail "$name: the manifest does not keep exactly the modified file"
  grep -q '^# modified$' "$modified" || fail "$name: the modified file was not kept"
  # Every other backup went back into place; the modified file's stays beside it,
  # because its path holds a file the kit did not put there. `*.memory.bak`
  # files are register.py's own unrecorded safety copy of a file it just
  # edited while turning hooks on or off, never a manifest artifact, so they
  # are excluded here.
  local left; left="$(cd "$home" && find . -name '*.bak' -not -name '*.memory.bak' -print)"
  [[ "$left" == "./.codex/agents/verify.toml.bak" ]] || fail "$name: backups left after restore: ${left:-none}"
  local dest
  while IFS= read -r dest; do
    [[ -z "$dest" ]] && continue
    # Written again by every installation, so it never has a backup.
    [[ "$dest" == */agy-AGENTS.block.sha256 ]] && continue
    [[ -e "$dest" || -L "$dest" ]] || fail "$name: $dest was not restored"
  done <<< "$recorded"
  # No client's hook file still names the kit: a merge that skips the five
  # blocks above leaves a hook pointing at a path the uninstall just removed.
  local hook_file
  for hook_file in "$home/.claude/settings.json" "$home/.codex/hooks.json" "$home/.gemini/config/hooks.json"; do
    if [[ -f "$hook_file" ]] && grep -q 'mrcall-ai-kit' "$hook_file"; then
      fail "$name: $hook_file still names the kit after uninstall"
    fi
  done
  local oc_plugin="$home/.config/opencode/plugins/mrcall-memory.ts"
  if [[ -e "$oc_plugin" || -L "$oc_plugin" ]]; then
    fail "$name: $oc_plugin still names the kit after uninstall"
  fi
  echo "  $name: installed and uninstalled under $OLD_BASH"
}
run plain
run warnings --activate-verification-warnings all

echo "installers and helpers run on the oldest bash: PASS"
