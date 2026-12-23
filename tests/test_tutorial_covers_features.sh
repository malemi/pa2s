#!/usr/bin/env bash
# The tutorial is prose, and prose is what rots. This is what stops it.
#
# `ai-help` cannot lie: it reads the installed files. A tutorial explains what
# those files are FOR, which no machine can derive, so someone writes it — and
# six weeks later it describes a command that was renamed and omits two that
# were added. That is not hypothetical: this repository's own follow-up plan
# records three documents that sat wrong until an unrelated trace walked past.
#
# So: every capability the kit ships must have a section, every section must
# point at an artifact that exists, and no section may be orphaned.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
FAIL=0
SRC="$ROOT/shared/tutorial.md"

step() { printf '\n== %s ==\n' "$*"; }

step "1. every section's proof artifact exists in the repository"
# A section claims a capability is present by naming a file. If that file is
# gone the section is describing something the kit no longer ships.
while IFS= read -r proof; do
  found=0
  for base in shared claude opencode codex agy; do
    # commands/x.md may ship as a command, or as a Codex skill of the same name
    name="$(basename "$proof" .md)"
    [ -e "$base/$proof" ] && found=1
    [ -e "$base/skills/$name/SKILL.md" ] && found=1
    # an agent ships once per budget, as agents/<budget>/<name>.md
    compgen -G "$base/agents/*/$(basename "$proof")" >/dev/null && found=1
  done
  if [ "$found" -eq 0 ]; then
    echo "FAIL: section proof '$proof' matches nothing the kit ships"; FAIL=1
  fi
done < <(grep -o 'proof: [^ ]*' "$SRC" | sed 's/proof: //')
[ "$FAIL" -eq 0 ] && echo "OK: $(grep -c 'capability:' "$SRC") sections, every proof present"
STEP1_FAIL=$FAIL

step "2. every shipped command is covered by some section"
# The failure this catches: a command is added and nobody writes its section,
# so /ai-tutorial silently teaches an incomplete kit. A section declares what it
# covers rather than the test guessing from names — several commands belong to
# one capability (doc-start, doc-create and doc-end are one harness), and a test
# that cannot express that would force a section per file, which is the
# duplication this whole file exists to avoid.
BAD=0
# Everything between `covers: ` and the closing marker. A character class would
# stop at the first hyphen and turn `doc-start` into `doc`.
COVERED="$(sed -n 's/.*covers: \(.*\) -->.*/\1/p' "$SRC" | tr ' ' '\n' | grep -v '^$')"
for f in shared/commands/*.md claude/commands/*.md opencode/commands/*.md; do
  [ -e "$f" ] || continue
  name="$(basename "$f" .md)"
  echo "$COVERED" | grep -qx "$name" \
    || { echo "FAIL: command '$name' is in no section's 'covers:' list"; BAD=1; FAIL=1; }
done
[ "$BAD" -eq 0 ] && echo "OK: $(echo "$COVERED" | wc -l) names covered"

step "3. no section is orphaned"
while IFS= read -r cap; do
  grep -q "capability: $cap " "$SRC" || { echo "FAIL: '$cap' listed twice or malformed"; FAIL=1; }
done < <(grep -o 'capability: [a-z-]*' "$SRC" | sed 's/capability: //' | sort -u)
DUP="$(grep -o 'capability: [a-z-]*' "$SRC" | sort | uniq -d)"
if [ -n "$DUP" ]; then echo "FAIL: duplicated capability: $DUP"; FAIL=1; else echo "OK"; fi

step "4. each section says what it is AND when to reach for it"
# A tutorial entry that only describes is a second inventory. The "when" is the
# half /ai-help cannot produce, and the only reason this file exists.
python3 - <<'PY' || FAIL=1
import pathlib, re, sys
src = pathlib.Path("shared/tutorial.md").read_text()
sections = re.split(r'<!-- capability: ([a-z-]+) \|[^>]*-->', src)[1:]
bad = []
for cap, body in zip(sections[::2], sections[1::2]):
    if not re.search(r'\bReach for (it|one|them)\b', body):
        bad.append(cap)
for c in bad:
    print(f"FAIL: section '{c}' never says when to reach for it")
sys.exit(1 if bad else 0)
PY
[ $? -eq 0 ] && echo "OK"

step "5. the script checks proof for named sections and refuses an unknown one"
test_home="$(mktemp -d)"
trap 'rm -rf "$test_home"' EXIT
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh sc 2>&1)"
echo "$OUT" | grep -q "Section 'sc' is not installed for Codex" \
  || { echo "FAIL: absent capability was taught"; FAIL=1; }
mkdir -p "$test_home/.agents/skills/sc"
touch "$test_home/.agents/skills/sc/SKILL.md"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh sc 2>&1)"
echo "$OUT" | grep -q '^## ' || { echo "FAIL: a known capability printed nothing"; FAIL=1; }
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh no-such-thing 2>&1)"
STEP5=0
echo "$OUT" | grep -q "No section named" || { echo "FAIL: an unknown name did not say so"; STEP5=1; FAIL=1; }
mkdir -p "$test_home/.gemini/config/skills/doc-start"
touch "$test_home/.gemini/config/skills/doc-start/SKILL.md"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh doc-harness 2>&1)"
echo "$OUT" | grep -q 'Antigravity CLI' || { echo "FAIL: ANTIGRAVITY_AGENT did not select Antigravity CLI"; STEP5=1; FAIL=1; }
mkdir -p "$test_home/.codex/agents"
touch "$test_home/.codex/agents/execute.toml"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh workers 2>&1)"
echo "$OUT" | grep -q '^## The role agents' || { echo "FAIL: Codex workers TOML proof was not detected"; STEP5=1; FAIL=1; }
mkdir -p "$test_home/.config/opencode/commands"
touch "$test_home/.config/opencode/commands/recall.md"
OUT="$(env -u CLAUDECODE -u ANTIGRAVITY_AGENT OPENCODE=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh memory 2>&1)"
echo "$OUT" | grep -q '^## `recall`' || { echo "FAIL: OpenCode memory command proof was not detected"; STEP5=1; FAIL=1; }
mkdir -p "$test_home/.config/opencode/agents"
touch "$test_home/.config/opencode/agents/execute.md"
OUT="$(env -u CLAUDECODE -u ANTIGRAVITY_AGENT OPENCODE=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh 2>&1)"
echo "$OUT" | grep -q '^## The role agents' || { echo "FAIL: OpenCode execute did not show workers"; STEP5=1; FAIL=1; }
if echo "$OUT" | grep -q '^## The reviewer role'; then
  echo "FAIL: OpenCode without reviewer.md showed reviewer section"; STEP5=1; FAIL=1
fi
echo "$OUT" | grep -q '`/ai-tutorial all`.*`/ai-help`' || { echo "FAIL: OpenCode footer did not keep slash commands"; STEP5=1; FAIL=1; }
touch "$test_home/.config/opencode/agents/reviewer.md"
OUT="$(env -u CLAUDECODE -u ANTIGRAVITY_AGENT OPENCODE=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh reviewer 2>&1)"
echo "$OUT" | grep -q '^## The reviewer role' || { echo "FAIL: OpenCode reviewer proof was not detected"; STEP5=1; FAIL=1; }
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh 2>&1)"
FOOTER="$(echo "$OUT" | tail -n 1)"
if echo "$FOOTER" | grep -qE '(^|[[:space:]`])/ai-tutorial all|(^|[[:space:]`])/ai-help([[:space:]`]|$)'; then
  echo "FAIL: Antigravity CLI footer still referenced slash commands: $FOOTER"; STEP5=1; FAIL=1
fi
echo "$FOOTER" | grep -q '~/.config/mrcall-ai-kit/ai-tutorial.sh all.*~/.config/mrcall-ai-kit/ai-help.sh' || {
  echo "FAIL: Antigravity CLI footer missing shell script paths: $FOOTER"; STEP5=1; FAIL=1
}
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh 2>&1)"
FOOTER="$(echo "$OUT" | tail -n 1)"
if echo "$FOOTER" | grep -qE '(^|[[:space:]`])/ai-tutorial all|(^|[[:space:]`])/ai-help([[:space:]`]|$)'; then
  echo "FAIL: Codex footer still referenced slash commands: $FOOTER"; STEP5=1; FAIL=1
fi
echo "$FOOTER" | grep -q '~/.config/mrcall-ai-kit/ai-tutorial.sh all.*~/.config/mrcall-ai-kit/ai-help.sh' || {
  echo "FAIL: Codex footer missing shell script paths: $FOOTER"; STEP5=1; FAIL=1
}
# ai-help must remain hidden before ai-help.sh exists, then appear on Codex and Antigravity CLI once installed with doc-harness
mkdir -p "$test_home/.agents/skills/doc-start"
touch "$test_home/.agents/skills/doc-start/SKILL.md"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh ai-help 2>&1)"
echo "$OUT" | grep -q "Section 'ai-help' is not installed" || {
  echo "FAIL: ai-help shown on agy without ai-help.sh: $OUT"; STEP5=1; FAIL=1
}
mkdir -p "$test_home/.config/mrcall-ai-kit"
touch "$test_home/.config/mrcall-ai-kit/ai-help.sh"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh ai-help 2>&1)"
echo "$OUT" | grep -q '^## `ai-help`' || {
  echo "FAIL: ai-help missing on agy with doc-harness + ai-help.sh: $OUT"; STEP5=1; FAIL=1
}
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh ai-help 2>&1)"
echo "$OUT" | grep -q '^## `ai-help`' || {
  echo "FAIL: ai-help missing on Codex with doc-harness + ai-help.sh: $OUT"; STEP5=1; FAIL=1
}
# plan role proof: present on Codex/agy/full-OpenCode, hidden on Claude Code and OpenCode without plan.md
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q "Section 'plan' is not installed" || {
  echo "FAIL: plan shown on agy without agents/plan.md"; STEP5=1; FAIL=1
}
mkdir -p "$test_home/.agents/agents"
touch "$test_home/.agents/agents/plan.md"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q "Section 'plan' is not installed" || {
  echo "FAIL: plan shown on agy from ~/.agents/agents/plan.md: $OUT"; STEP5=1; FAIL=1
}
mkdir -p "$test_home/.gemini/config/agents" "$test_home/.claude/agents"
touch "$test_home/.gemini/config/agents/plan.toml"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q "Section 'plan' is not installed" || {
  echo "FAIL: plan shown on agy from ~/.gemini/config/agents/plan.toml: $OUT"; STEP5=1; FAIL=1
}
touch "$test_home/.gemini/config/agents/plan.md" "$test_home/.codex/agents/plan.toml" "$test_home/.claude/agents/execute.md"
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q '^## The plan role' || { echo "FAIL: plan missing on agy"; STEP5=1; FAIL=1; }
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q '^## The plan role' || { echo "FAIL: plan missing on Codex"; STEP5=1; FAIL=1; }
OUT="$(env -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT CLAUDECODE=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q "Section 'plan' is not installed" || { echo "FAIL: plan shown on Claude Code"; STEP5=1; FAIL=1; }
OUT="$(env -u CLAUDECODE -u ANTIGRAVITY_AGENT OPENCODE=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q "Section 'plan' is not installed" || { echo "FAIL: plan shown on OpenCode without plan.md"; STEP5=1; FAIL=1; }
touch "$test_home/.config/opencode/agents/plan.md"
OUT="$(env -u CLAUDECODE -u ANTIGRAVITY_AGENT OPENCODE=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh plan 2>&1)"
echo "$OUT" | grep -q '^## The plan role' || { echo "FAIL: plan missing on OpenCode with plan.md"; STEP5=1; FAIL=1; }
# Antigravity CLI skill discovery must cover ~/.agents/skills alongside ~/.gemini/config/skills
mkdir -p "$test_home/.agents/skills/ai-update-features"
cat > "$test_home/.agents/skills/ai-update-features/SKILL.md" << 'EOF'
---
name: ai-update-features
description: Feature catalog updater.
---
EOF
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-help.sh 2>&1)"
echo "$OUT" | grep -q '| ai-update-features |' || { echo "FAIL: ai-help omitted ~/.agents/skills on agy: $OUT"; STEP5=1; FAIL=1; }
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh ai-update-features 2>&1)"
echo "$OUT" | grep -q '^## `ai-update-features`' || { echo "FAIL: ai-tutorial omitted ~/.agents/skills on agy: $OUT"; STEP5=1; FAIL=1; }
# Codex-only capabilities under ~/.agents/skills must NOT appear as installed for Antigravity CLI
for codex_skill in verification-warnings scope-guard supervisor sc nr recall; do
  mkdir -p "$test_home/.agents/skills/$codex_skill"
  touch "$test_home/.agents/skills/$codex_skill/SKILL.md"
done
for hidden_cap in verification-warnings scope-guard supervision sc memory; do
  OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH ANTIGRAVITY_AGENT=1 \
    HOME="$test_home" bash shared/scripts/ai-tutorial.sh "$hidden_cap" 2>&1)"
  echo "$OUT" | grep -q "is not installed for Antigravity CLI" || {
    echo "FAIL: agy tutorial exposed Codex-only section '$hidden_cap' from ~/.agents/skills: $OUT"; STEP5=1; FAIL=1
  }
done
OUT="$(env -u CLAUDECODE -u OPENCODE -u OPENCODE_BIN_PATH -u ANTIGRAVITY_AGENT \
  HOME="$test_home" bash shared/scripts/ai-tutorial.sh verification-warnings 2>&1)"
echo "$OUT" | grep -q '^## Verification warnings' || {
  echo "FAIL: Codex tutorial hid verification-warnings: $OUT"; STEP5=1; FAIL=1
}
[ "$STEP5" -eq 0 ] && echo "OK"

echo
if [ "$FAIL" -ne 0 ]; then echo "RESULT: FAIL"; exit 1; fi
echo "RESULT: the tutorial covers what the kit ships, and says when to use it"
