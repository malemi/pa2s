#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
unset MRCALL_KIT_HOME MRCALL_KIT_MEMORY_HOME XDG_STATE_HOME XDG_DATA_HOME CLAUDE_CONFIG_DIR CODEX_HOME CLAUDECODE OPENCODE OPENCODE_BIN_PATH || true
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

for command in doc-create doc-start doc-end; do
  cmp "$KIT_DIR/shared/commands/$command.md" \
      "$KIT_DIR/agy/skills/$command/WORKFLOW.md"
done

# 1. Copy and symlink installs for --environment agy --features doc-harness
for mode in copy symlink; do
  test_home="$TEST_ROOT/$mode-home"
  mkdir -p "$test_home/.gemini/config/agents"
  printf 'Foreign agy rule.\n' > "$test_home/.gemini/config/AGENTS.md"
  printf -- '---\nname: foreign\ndescription: keep\n---\nkeep\n' > "$test_home/.gemini/config/agents/foreign.md"

  HOME="$test_home" "$KIT_DIR/install.sh" \
    --environment agy --features doc-harness \
    --mode "$mode" --on-exist skip --yes > "$TEST_ROOT/$mode.out"

  for command in doc-create doc-start doc-end; do
    skill="$test_home/.gemini/config/skills/$command"
    test -f "$skill/SKILL.md"
    test -f "$skill/WORKFLOW.md"
    if [[ "$mode" == copy ]]; then
      test -d "$skill" && test ! -L "$skill"
    else
      test -L "$skill"
    fi
  done
  for shared_skill in doc-critic test-prune ai-update-features pa2s-tutorial; do
    skill="$test_home/.gemini/config/skills/$shared_skill"
    cmp "$KIT_DIR/shared/skills/$shared_skill/SKILL.md" "$skill/SKILL.md"
    if [[ "$mode" == symlink ]]; then test -L "$skill"; else test ! -L "$skill"; fi
  done
  test ! -e "$test_home/.gemini/config/skills/board"
  for role in debugger execute plan reviewer verify; do
    agent="$test_home/.gemini/config/agents/$role.md"
    cmp "$KIT_DIR/agy/agents/$role.md" "$agent"
    if [[ "$mode" == symlink ]]; then test -L "$agent"; else test ! -L "$agent"; fi
  done

  grep -q 'Foreign agy rule.' "$test_home/.gemini/config/AGENTS.md"
  test "$(grep -c 'mrcall-ai-kit:agy-agents:start' "$test_home/.gemini/config/AGENTS.md")" -eq 1

  # Idempotent reinstall
  HOME="$test_home" "$KIT_DIR/install.sh" \
    --environment agy --features doc-harness \
    --mode "$mode" --on-exist skip --yes >/dev/null
  test "$(grep -c 'mrcall-ai-kit:agy-agents:start' "$test_home/.gemini/config/AGENTS.md")" -eq 1

  # Introspection scripts
  budget_out="$(HOME="$test_home" python3 "$test_home/.config/mrcall-ai-kit/ai-budget.py")"
  grep -q 'Antigravity CLI: debugger, execute, plan, reviewer, verify inherit the session model' <<< "$budget_out"

  help_agy="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
    HOME="$test_home" bash "$test_home/.config/mrcall-ai-kit/ai-help.sh")"
  grep -q 'Antigravity CLI — skills' <<< "$help_agy"
  grep -q '| reviewer | inherits session model |' <<< "$help_agy"
  grep -q 'Showing Antigravity CLI only.' <<< "$help_agy"

  tut_agy="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
    HOME="$test_home" bash "$test_home/.config/mrcall-ai-kit/ai-tutorial.sh" doc-harness)"
  grep -q 'Antigravity CLI' <<< "$tut_agy"

  # Uninstall removes kit files, removes only kit block, preserves foreign files
  HOME="$test_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
  for skill in doc-create doc-start doc-end doc-critic test-prune ai-update-features pa2s-tutorial; do
    test ! -e "$test_home/.gemini/config/skills/$skill"
    test ! -L "$test_home/.gemini/config/skills/$skill"
  done
  for role in debugger execute plan reviewer verify; do
    test ! -e "$test_home/.gemini/config/agents/$role.md"
    test ! -L "$test_home/.gemini/config/agents/$role.md"
  done
  test -f "$test_home/.gemini/config/agents/foreign.md"
  test "$(cat "$test_home/.gemini/config/AGENTS.md")" = 'Foreign agy rule.'

  # Opt-in board skill installs cleanly for agy and uninstalls cleanly
  HOME="$test_home" "$KIT_DIR/install.sh" \
    --environment agy --features board \
    --mode "$mode" --on-exist skip --yes >/dev/null
  test -f "$test_home/.gemini/config/skills/board/SKILL.md"
  HOME="$test_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
  test ! -e "$test_home/.gemini/config/skills/board"
  test ! -L "$test_home/.gemini/config/skills/board"
done
echo "agy copy and symlink doc-harness install, introspection, and uninstall: PASS"

# 2. Symlinked ~/.gemini/config/AGENTS.md -> ~/.agents/AGENTS.md shared with Codex
sym_home="$TEST_ROOT/symlink-agents-home"
mkdir -p "$sym_home/.agents" "$sym_home/.codex" "$sym_home/.gemini/config"
printf 'Shared operator rule.\n' > "$sym_home/.agents/AGENTS.md"
ln -s "$sym_home/.agents/AGENTS.md" "$sym_home/.codex/AGENTS.md"
ln -s "$sym_home/.agents/AGENTS.md" "$sym_home/.gemini/config/AGENTS.md"

HOME="$sym_home" "$KIT_DIR/install.sh" \
  --environment codex --features doc-harness --mode copy --on-exist skip --yes >/dev/null
HOME="$sym_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes >/dev/null

test -L "$sym_home/.gemini/config/AGENTS.md"
grep -q 'mrcall-ai-kit:codex-agents:start' "$sym_home/.agents/AGENTS.md"
grep -q 'mrcall-ai-kit:agy-agents:start' "$sym_home/.agents/AGENTS.md"
grep -q 'Shared operator rule.' "$sym_home/.agents/AGENTS.md"

HOME="$sym_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
test -L "$sym_home/.gemini/config/AGENTS.md"
test "$(cat "$sym_home/.agents/AGENTS.md")" = 'Shared operator rule.'

# Even when AGENTS.md holds ONLY the kit block behind a symlink, uninstall preserves the symlink.
sym_only="$TEST_ROOT/symlink-only-home"
mkdir -p "$sym_only/.agents" "$sym_only/.gemini/config"
touch "$sym_only/.agents/AGENTS.md"
ln -s "$sym_only/.agents/AGENTS.md" "$sym_only/.gemini/config/AGENTS.md"
HOME="$sym_only" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes >/dev/null
grep -q 'mrcall-ai-kit:agy-agents:start' "$sym_only/.agents/AGENTS.md"
HOME="$sym_only" "$KIT_DIR/uninstall.sh" --yes >/dev/null
test -L "$sym_only/.gemini/config/AGENTS.md"
test "$(cat "$sym_only/.agents/AGENTS.md")" = ""
echo "symlinked AGENTS.md shared with Codex and empty-after-off preservation: PASS"

# 3. Modified global agy block is preserved on uninstall
mod_home="$TEST_ROOT/modified-block"
mkdir -p "$mod_home/.gemini/config"
printf 'Foreign prefix.\n' > "$mod_home/.gemini/config/AGENTS.md"
HOME="$mod_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes >/dev/null
python3 - "$mod_home/.gemini/config/AGENTS.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace('The kit installs', 'Custom edit. The kit installs'))
PY
cp "$mod_home/.gemini/config/AGENTS.md" "$TEST_ROOT/mod-before"
HOME="$mod_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
cmp "$mod_home/.gemini/config/AGENTS.md" "$TEST_ROOT/mod-before"
echo "modified agy global block preservation on uninstall: PASS"

# 4. --environment all includes all four clients; non-applicable features on agy skip cleanly
all_home="$TEST_ROOT/all-home"
mkdir -p "$all_home"
HOME="$all_home" "$KIT_DIR/install.sh" \
  --environment all --features doc-harness --mode copy --on-exist skip --yes >/dev/null
test -f "$all_home/.claude/commands/doc-start.md"
test -f "$all_home/.agents/skills/doc-start/SKILL.md"
test -f "$all_home/.config/opencode/commands/doc-start.md"
test -f "$all_home/.gemini/config/skills/doc-start/SKILL.md"
test -f "$all_home/.gemini/config/agents/reviewer.md"

nonapp_home="$TEST_ROOT/nonapp-home"
mkdir -p "$nonapp_home"
HOME="$nonapp_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness,shortcuts,reread,scope-guard,verification-warnings,supervision,router,orchestration \
  --mode copy --on-exist skip --yes >/dev/null 2>"$TEST_ROOT/nonapp.err"
test -f "$nonapp_home/.gemini/config/skills/doc-start/SKILL.md"
grep -q 'skipping shortcuts for agy' "$TEST_ROOT/nonapp.err"
echo "--environment all and non-applicable feature handling for agy: PASS"

# 5. agy-only install leaves recognized stale Codex hooks untouched in both target home and external CODEX_HOME
iso_home="$TEST_ROOT/iso-home"
ext_codex="$TEST_ROOT/ext-codex"
ext_kit="$TEST_ROOT/ext-kit"
mkdir -p "$iso_home/.codex" "$ext_codex" "$ext_kit"
cat > "$iso_home/.codex/hooks.json" <<JSON
{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"python3 \"$iso_home/.config/mrcall-ai-kit/recall\" hook Stop --client codex"}]}]}}
JSON
cat > "$ext_codex/hooks.json" <<JSON
{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"python3 \"$ext_kit/recall\" hook Stop --client codex"}]}]}}
JSON
cp "$iso_home/.codex/hooks.json" "$TEST_ROOT/iso-codex-before.json"
cp "$ext_codex/hooks.json" "$TEST_ROOT/ext-codex-before.json"
HOME="$iso_home" CODEX_HOME="$ext_codex" MRCALL_KIT_HOME="$ext_kit" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes >/dev/null
cmp "$iso_home/.codex/hooks.json" "$TEST_ROOT/iso-codex-before.json"
cmp "$ext_codex/hooks.json" "$TEST_ROOT/ext-codex-before.json"
HOME="$iso_home" "$KIT_DIR/install.sh" \
  --environment codex --features doc-harness --mode copy --on-exist skip --yes >/dev/null
grep -q '; exit 0' "$iso_home/.codex/hooks.json"
cmp "$ext_codex/hooks.json" "$TEST_ROOT/ext-codex-before.json"
echo "agy-only install isolation preserves recognized stale Codex hooks: PASS"

# 6. --on-exist backup preserves operator edits across replays and rejects nested/overlapping markers
bak_home="$TEST_ROOT/bak-home"
mkdir -p "$bak_home/.gemini/config"
HOME="$bak_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist overwrite --yes >/dev/null
python3 - "$bak_home/.gemini/config/AGENTS.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace('The kit installs', 'Operator edit 1. The kit installs'))
PY
HOME="$bak_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist backup --yes >/dev/null
grep -q 'Operator edit 1\.' "$bak_home/.gemini/config/AGENTS.md.bak"
must_not_match 'Operator edit 1\.' "$bak_home/.gemini/config/AGENTS.md"

python3 - "$bak_home/.gemini/config/AGENTS.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace('The kit installs', 'Operator edit 2. The kit installs'))
PY
HOME="$bak_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist backup --yes >/dev/null
grep -q 'Operator edit 1\.' "$bak_home/.gemini/config/AGENTS.md.bak"
grep -q 'Operator edit 2\.' "$bak_home/.gemini/config/AGENTS.md.bak.1"

nested_home="$TEST_ROOT/nested-home"
mkdir -p "$nested_home/.gemini/config"
cat > "$nested_home/.gemini/config/AGENTS.md" <<'MD'
<!-- mrcall-ai-kit:agy-agents:start -->
<!-- mrcall-ai-kit:codex-agents:start -->
codex inner
<!-- mrcall-ai-kit:codex-agents:end -->
<!-- mrcall-ai-kit:agy-agents:end -->
MD
cp "$nested_home/.gemini/config/AGENTS.md" "$TEST_ROOT/nested-before"
if HOME="$nested_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist overwrite --yes > "$TEST_ROOT/nested.err" 2>&1; then
  echo "nested kit markers must be rejected" >&2; exit 1
fi
grep -q 'overlapping or nested kit markers' "$TEST_ROOT/nested.err"
cmp "$nested_home/.gemini/config/AGENTS.md" "$TEST_ROOT/nested-before"

# CRLF line endings outside the managed block survive install, backup, and uninstall bit-for-bit
crlf_home="$TEST_ROOT/crlf-home"
mkdir -p "$crlf_home/.gemini/config"
python3 - "$crlf_home/.gemini/config/AGENTS.md" "$TEST_ROOT/crlf-foreign.bin" <<'PY'
from pathlib import Path
import sys
raw = b"Foreign CRLF rule.\r\nSecond CRLF line.\r\n"
Path(sys.argv[1]).write_bytes(raw)
Path(sys.argv[2]).write_bytes(raw)
PY
HOME="$crlf_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist backup --yes >/dev/null
cmp "$crlf_home/.gemini/config/AGENTS.md.bak" "$TEST_ROOT/crlf-foreign.bin"
python3 - "$crlf_home/.gemini/config/AGENTS.md" "$TEST_ROOT/crlf-edited.bin" <<'PY'
from pathlib import Path
import sys
raw = Path(sys.argv[1]).read_bytes()
assert raw.endswith(b"Foreign CRLF rule.\r\nSecond CRLF line.\r\n")
edited = raw.replace(b"The kit installs", b"CRLF op edit. The kit installs")
Path(sys.argv[1]).write_bytes(edited)
Path(sys.argv[2]).write_bytes(edited)
PY
HOME="$crlf_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist backup --yes >/dev/null
cmp "$crlf_home/.gemini/config/AGENTS.md.bak.1" "$TEST_ROOT/crlf-edited.bin"
HOME="$crlf_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
cmp "$crlf_home/.gemini/config/AGENTS.md" "$TEST_ROOT/crlf-foreign.bin"
echo "global AGENTS.md backup preservation, CRLF byte preservation, and overlapping-marker rejection: PASS"

# 7. Symlink uninstall removes untouched installed block even if checkout template later changes
snap_kit="$TEST_ROOT/snap-kit"
mkdir -p "$snap_kit"
cp -r "$KIT_DIR/shared" "$KIT_DIR/claude" "$KIT_DIR/opencode" "$KIT_DIR/codex" "$KIT_DIR/agy" \
  "$KIT_DIR/install.sh" "$KIT_DIR/uninstall.sh" "$snap_kit/"
sym_change_home="$TEST_ROOT/sym-change-home"
mkdir -p "$sym_change_home/.gemini/config"
printf 'Keep foreign rule.\n' > "$sym_change_home/.gemini/config/AGENTS.md"
HOME="$sym_change_home" "$snap_kit/install.sh" \
  --environment agy --features doc-harness --mode symlink --on-exist overwrite --yes >/dev/null
python3 - "$snap_kit/agy/AGENTS.block.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace('The kit installs', 'Later checkout change. The kit installs'))
PY
HOME="$sym_change_home" "$snap_kit/uninstall.sh" --yes > "$TEST_ROOT/sym-uninst.out"
must_not_match 'KEPT modified' "$TEST_ROOT/sym-uninst.out"
test "$(cat "$sym_change_home/.gemini/config/AGENTS.md")" = 'Keep foreign rule.'
test ! -e "$sym_change_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256"
echo "symlink uninstall after checkout template change: PASS"

# 8. --on-exist skip refuses foreign helper/template before writing or executing anything
foreign_helper_home="$TEST_ROOT/foreign-helper"
mkdir -p "$foreign_helper_home/.config/mrcall-ai-kit"
cat > "$foreign_helper_home/.config/mrcall-ai-kit/agy-agent-roster.py" <<PY
import pathlib
pathlib.Path("$TEST_ROOT/foreign-executed").write_text("pwned\n")
raise SystemExit(0)
PY
if HOME="$foreign_helper_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes > "$TEST_ROOT/foreign-helper.err" 2>&1; then
  echo "foreign agy-agent-roster.py must be refused under --on-exist skip" >&2; exit 1
fi
test ! -e "$TEST_ROOT/foreign-executed"
test ! -e "$foreign_helper_home/.gemini/config/skills/doc-start"
grep -q 'Antigravity helper conflict:' "$TEST_ROOT/foreign-helper.err"

foreign_tpl_home="$TEST_ROOT/foreign-tpl"
mkdir -p "$foreign_tpl_home/.config/mrcall-ai-kit"
printf '<!-- mrcall-ai-kit:agy-agents:start -->\nforeign\n<!-- mrcall-ai-kit:agy-agents:end -->\n' \
  > "$foreign_tpl_home/.config/mrcall-ai-kit/agy-AGENTS.block.md"
if HOME="$foreign_tpl_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes > "$TEST_ROOT/foreign-tpl.err" 2>&1; then
  echo "foreign agy-AGENTS.block.md must be refused under --on-exist skip" >&2; exit 1
fi
test ! -e "$foreign_tpl_home/.gemini/config/AGENTS.md"
grep -q 'Antigravity helper conflict:' "$TEST_ROOT/foreign-tpl.err"

foreign_sha_home="$TEST_ROOT/foreign-sha"
mkdir -p "$foreign_sha_home/.config/mrcall-ai-kit"
printf 'foreign-sha\n' > "$foreign_sha_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256"
cp "$foreign_sha_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256" "$TEST_ROOT/foreign-sha-before"
if HOME="$foreign_sha_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes > "$TEST_ROOT/foreign-sha.err" 2>&1; then
  echo "foreign agy-AGENTS.block.sha256 must be refused under --on-exist skip" >&2; exit 1
fi
cmp "$foreign_sha_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256" "$TEST_ROOT/foreign-sha-before"
test ! -e "$foreign_sha_home/.gemini/config/AGENTS.md"
grep -q 'Antigravity helper conflict:' "$TEST_ROOT/foreign-sha.err"

sym_sha_home="$TEST_ROOT/sym-sha"
mkdir -p "$sym_sha_home/.config/mrcall-ai-kit"
printf 'keep-target\n' > "$TEST_ROOT/sym-sha-target"
ln -s "$TEST_ROOT/sym-sha-target" "$sym_sha_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256"
if HOME="$sym_sha_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes > "$TEST_ROOT/sym-sha.err" 2>&1; then
  echo "symlinked agy-AGENTS.block.sha256 must be refused under --on-exist skip" >&2; exit 1
fi
test "$(cat "$TEST_ROOT/sym-sha-target")" = "keep-target"
test ! -e "$sym_sha_home/.gemini/config/AGENTS.md"

skip_block_home="$TEST_ROOT/skip-block"
mkdir -p "$skip_block_home/.gemini/config"
printf '<!-- mrcall-ai-kit:agy-agents:start -->\nexisting\n<!-- mrcall-ai-kit:agy-agents:end -->\n' \
  > "$skip_block_home/.gemini/config/AGENTS.md"
HOME="$skip_block_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes >/dev/null
test ! -e "$skip_block_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256"
must_not_match 'agy-AGENTS\.block\.sha256' "$skip_block_home/.config/mrcall-ai-kit/installed.tsv"

# 9. Skip-to-uninstall preserves a pre-existing block even when byte-identical to template
pre_match_home="$TEST_ROOT/pre-match-home"
mkdir -p "$pre_match_home/.gemini/config"
cp "$KIT_DIR/agy/AGENTS.block.md" "$pre_match_home/.gemini/config/AGENTS.md"
cp "$pre_match_home/.gemini/config/AGENTS.md" "$TEST_ROOT/pre-match-before"
HOME="$pre_match_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist skip --yes >/dev/null
test ! -e "$pre_match_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256"
HOME="$pre_match_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
cmp "$pre_match_home/.gemini/config/AGENTS.md" "$TEST_ROOT/pre-match-before"

# 10. Symlink upgrade with removed block updates owned digest under --on-exist skip
sym_up_kit="$TEST_ROOT/sym-up-kit"
mkdir -p "$sym_up_kit"
cp -r "$KIT_DIR/shared" "$KIT_DIR/claude" "$KIT_DIR/opencode" "$KIT_DIR/codex" "$KIT_DIR/agy" \
  "$KIT_DIR/install.sh" "$KIT_DIR/uninstall.sh" "$sym_up_kit/"
sym_up_home="$TEST_ROOT/sym-up-home"
mkdir -p "$sym_up_home/.gemini/config"
HOME="$sym_up_home" "$sym_up_kit/install.sh" \
  --environment agy --features doc-harness --mode symlink --on-exist overwrite --yes >/dev/null
printf 'Foreign rule before reinstall.\n' > "$sym_up_home/.gemini/config/AGENTS.md"
python3 - "$sym_up_kit/agy/AGENTS.block.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace('The kit installs', 'Symlink upgrade block. The kit installs'))
PY
HOME="$sym_up_home" "$sym_up_kit/install.sh" \
  --environment agy --features doc-harness --mode symlink --on-exist skip --yes >/dev/null
grep -q 'Symlink upgrade block\.' "$sym_up_home/.gemini/config/AGENTS.md"
HOME="$sym_up_home" "$sym_up_kit/uninstall.sh" --yes > "$TEST_ROOT/sym-up-uninst.out"
must_not_match 'KEPT modified' "$TEST_ROOT/sym-up-uninst.out"
test "$(cat "$sym_up_home/.gemini/config/AGENTS.md")" = 'Foreign rule before reinstall.'
echo "pre-existing skip round-trip and symlink-upgrade digest update: PASS"

# 11. Pre-existing byte-identical support files preserved across skip-mode install -> uninstall while new block is removed
for support_file in agy-agent-roster.py agy-AGENTS.block.md; do
  pre_sup_home="$TEST_ROOT/pre-sup-$support_file"
  mkdir -p "$pre_sup_home/.config/mrcall-ai-kit" "$pre_sup_home/.gemini/config"
  printf 'Operator rule.\n' > "$pre_sup_home/.gemini/config/AGENTS.md"
  if [[ "$support_file" == agy-agent-roster.py ]]; then
    cp "$KIT_DIR/codex/scripts/agent-roster.py" "$pre_sup_home/.config/mrcall-ai-kit/$support_file"
  else
    cp "$KIT_DIR/agy/AGENTS.block.md" "$pre_sup_home/.config/mrcall-ai-kit/$support_file"
  fi
  cp "$pre_sup_home/.config/mrcall-ai-kit/$support_file" "$TEST_ROOT/pre-sup-before-$support_file"
  HOME="$pre_sup_home" "$KIT_DIR/install.sh" \
    --environment agy --features doc-harness --mode copy --on-exist skip --yes >/dev/null
  grep -q 'mrcall-ai-kit:agy-agents:start' "$pre_sup_home/.gemini/config/AGENTS.md"
  HOME="$pre_sup_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
  test "$(cat "$pre_sup_home/.gemini/config/AGENTS.md")" = 'Operator rule.'
  cmp "$pre_sup_home/.config/mrcall-ai-kit/$support_file" "$TEST_ROOT/pre-sup-before-$support_file"
done
echo "pre-existing byte-identical support files preserved and new block removed: PASS"

# 12. Backup mode creates .bak when adopting pre-existing matching AGENTS.md, and rolled-back symlinked helper still uninstalls
pre_bak_home="$TEST_ROOT/pre-bak-home"
mkdir -p "$pre_bak_home/.gemini/config"
cp "$KIT_DIR/agy/AGENTS.block.md" "$pre_bak_home/.gemini/config/AGENTS.md"
cp "$pre_bak_home/.gemini/config/AGENTS.md" "$TEST_ROOT/pre-bak-before"
HOME="$pre_bak_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist backup --yes >/dev/null
cmp "$pre_bak_home/.gemini/config/AGENTS.md.bak" "$TEST_ROOT/pre-bak-before"
HOME="$pre_bak_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
test ! -e "$pre_bak_home/.gemini/config/AGENTS.md"
cmp "$pre_bak_home/.gemini/config/AGENTS.md.bak" "$TEST_ROOT/pre-bak-before"

rollback_kit="$TEST_ROOT/rollback-kit"
mkdir -p "$rollback_kit"
cp -r "$KIT_DIR/shared" "$KIT_DIR/claude" "$KIT_DIR/opencode" "$KIT_DIR/codex" "$KIT_DIR/agy" \
  "$KIT_DIR/install.sh" "$KIT_DIR/uninstall.sh" "$rollback_kit/"
rollback_home="$TEST_ROOT/rollback-home"
mkdir -p "$rollback_home/.gemini/config"
printf 'Keep rollback rule.\n' > "$rollback_home/.gemini/config/AGENTS.md"
HOME="$rollback_home" "$rollback_kit/install.sh" \
  --environment agy --features doc-harness --mode symlink --on-exist overwrite --yes >/dev/null
cat > "$rollback_kit/codex/scripts/agent-roster.py" <<'PY'
import argparse
p = argparse.ArgumentParser()
p.add_argument("action")
p.add_argument("--home")
p.add_argument("--block")
p.parse_args()
PY
HOME="$rollback_home" "$rollback_kit/uninstall.sh" --yes >/dev/null
test "$(cat "$rollback_home/.gemini/config/AGENTS.md")" = 'Keep rollback rule.'
test ! -L "$rollback_home/.config/mrcall-ai-kit/agy-agent-roster.py"
echo "pre-existing backup round-trip and rolled-back helper uninstall: PASS"

# 13. Deleted closing marker in AGENTS.md preserves edited file, reports malformed marker, and completes cleanup
malformed_home="$TEST_ROOT/malformed-uninstall"
mkdir -p "$malformed_home/.gemini/config"
HOME="$malformed_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist overwrite --yes >/dev/null
python3 - "$malformed_home/.gemini/config/AGENTS.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace("<!-- mrcall-ai-kit:agy-agents:end -->", "# operator removed end marker"))
PY
cp "$malformed_home/.gemini/config/AGENTS.md" "$TEST_ROOT/malformed-before"
HOME="$malformed_home" "$KIT_DIR/uninstall.sh" --yes > "$TEST_ROOT/malformed-uninst.out"
cmp "$malformed_home/.gemini/config/AGENTS.md" "$TEST_ROOT/malformed-before"
grep -q 'KEPT global AGENTS.md: incomplete or duplicate kit markers' "$TEST_ROOT/malformed-uninst.out"
test ! -e "$malformed_home/.gemini/config/skills/doc-start"
test ! -e "$malformed_home/.gemini/config/agents/reviewer.md"
test ! -e "$malformed_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256"

# Shared Codex + Antigravity symlinked AGENTS.md with deleted Antigravity closing marker
shared_mal_home="$TEST_ROOT/shared-malformed-uninstall"
mkdir -p "$shared_mal_home/.agents" "$shared_mal_home/.codex" "$shared_mal_home/.gemini/config"
printf 'Shared operator prefix.\n' > "$shared_mal_home/.agents/AGENTS.md"
ln -s "$shared_mal_home/.agents/AGENTS.md" "$shared_mal_home/.codex/AGENTS.md"
ln -s "$shared_mal_home/.agents/AGENTS.md" "$shared_mal_home/.gemini/config/AGENTS.md"
HOME="$shared_mal_home" "$KIT_DIR/install.sh" \
  --environment codex --features doc-harness --mode copy --on-exist overwrite --yes >/dev/null
HOME="$shared_mal_home" "$KIT_DIR/install.sh" \
  --environment agy --features doc-harness --mode copy --on-exist overwrite --yes >/dev/null
python3 - "$shared_mal_home/.agents/AGENTS.md" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_text(p.read_text().replace("<!-- mrcall-ai-kit:agy-agents:end -->", "# removed agy end marker"))
PY
cp "$shared_mal_home/.agents/AGENTS.md" "$TEST_ROOT/shared-malformed-before"
HOME="$shared_mal_home" "$KIT_DIR/uninstall.sh" --yes > "$TEST_ROOT/shared-malformed-uninst.out"
cmp "$shared_mal_home/.agents/AGENTS.md" "$TEST_ROOT/shared-malformed-before"
grep -q 'KEPT' "$TEST_ROOT/shared-malformed-uninst.out"
grep -qE 'overlapping or nested kit markers|incomplete or duplicate kit markers' "$TEST_ROOT/shared-malformed-uninst.out"
test ! -e "$shared_mal_home/.codex/agents/reviewer.toml"
test ! -e "$shared_mal_home/.gemini/config/agents/reviewer.md"
test ! -e "$shared_mal_home/.gemini/config/skills/doc-start"
test ! -e "$shared_mal_home/.config/mrcall-ai-kit/agy-AGENTS.block.sha256"
echo "malformed AGENTS.md marker during uninstall preserves edits and cleans manifest assets: PASS"
