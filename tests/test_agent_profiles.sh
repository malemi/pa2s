#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT

fail() { echo "$1" >&2; exit 1; }

# The role agents that report to a delegating session, on both runtimes, in
# every budget's rendering.
roles=("$KIT_DIR"/claude/agents/{low,medium,high}/{execute,verify,reviewer,debugger}.md
       "$KIT_DIR"/opencode/agents/{low,medium,high}/{execute,verify,reviewer,debugger}.md)
for role in "${roles[@]}"; do [[ -f "$role" ]] || fail "missing role agent: $role"; done

# The contract must REACH every role agent; which route it takes is the runtime's
# business. OpenCode has no include, so its agents carry the text inline.
# Claude Code preloads a skill's full body into a subagent at startup, so its
# agents name the skill instead — verified end-to-end, not assumed: an agent
# whose body no longer holds the rule quotes it with zero tool calls.
role_skill="$KIT_DIR/shared/skills/kit-role-rules/SKILL.md"
[[ -f "$role_skill" ]] || fail "the role skill is missing: $role_skill"
carries() {  # $1 = file that must hold the proportional contract
  grep -q '^## Proportional execution$' "$1" || fail "missing proportional contract: $1"
  grep -q 'smallest real check that could fail because of your change' "$1" \
    || fail "missing focused verification rule: $1"
  grep -q 'do not expand it into unrelated research' "$1" \
    || fail "missing scope budget: $1"
}
carries "$role_skill"
for role in "${roles[@]}"; do
  if [[ "$role" == *"/claude/agents/"* ]]; then
    grep -q '^skills: kit-role-rules$' "$role" \
      || fail "claude role reaches the contract by neither route: $role"
  else
    carries "$role"
  fi
done
echo "all role agents reach the proportional-execution contract: PASS"

# The renderings of one agent differ only in their model line
# (test_agents_generated.sh), so one budget's text stands for all three.
primary="$KIT_DIR/opencode/agents/medium/orchestrator.md"
build="$KIT_DIR/opencode/agents/medium/build.md"
planner="$KIT_DIR/opencode/agents/medium/plan.md"
reviewer="$KIT_DIR/opencode/agents/medium/reviewer.md"
command="$KIT_DIR/opencode/commands/orchestrator.md"
skill="$KIT_DIR/opencode/skills/orchestrator/SKILL.md"
architecture="$KIT_DIR/opencode/skills/orchestrator/ARCHITECTURE.md"
template="$KIT_DIR/shared/templates/AGENTS.block.md"
grep -q "CTO" "$primary"
grep -q "CTO" "$skill"
grep -q "CTO" "$template"
grep -q 'Never delegate a trivial local edit' "$primary"
grep -q 'Do not delegate a trivial local edit' "$skill"
grep -Fq 'no decomposition/delegation' "$template" \
  || fail "template lost the trivial-delegation guard"

for banned in \
  'FIRST action must be to call the `question` tool' \
  'Default: NEVER write code' \
  'Everything else: delegate' \
  'ASK — Model Selection' \
  'ASK — Strategy' \
  'ASK — Task Decomposition'; do
  if grep -Fq "$banned" "$primary" "$skill"; then
    fail "mandatory ceremony remains: $banned"
  fi
done
echo "primary profiles require autonomy and contain no mandatory approval ceremony: PASS"

for lead in "$primary" "$build" "$skill"; do
  grep -q 'Use the fast path only when every condition holds\|direct fast path only when every condition holds\|Use the direct fast path only when every condition holds' "$lead" \
    || fail "missing strict fast-path gate: $lead"
  grep -q 'Do not write the execution plan until\|before writing the milestone plan\|before planning begins' "$lead" \
    || fail "missing brief-before-plan gate: $lead"
  grep -q 'separate final' "$lead" || fail "missing separate final review: $lead"
done
grep -A10 '^  task:' "$build" | grep -q 'reviewer: allow' \
  || fail "build cannot invoke reviewer"
grep -A6 '^  task:' "$planner" | grep -q 'reviewer: allow' \
  || fail "plan cannot invoke reviewer"
grep -q 'edit: deny' "$planner" && grep -q 'bash: deny' "$planner" \
  || fail "plan mode is not read-only"
grep -q 'Do not draft the plan until' "$planner" \
  || fail "plan mode can bypass brief review"
grep -q 'Never write the artifacts or begin implementation' "$planner" \
  || fail "plan mode lacks non-executing handoff"
for verdict in APPROVED REVISE FAST_PATH BLOCKED; do
  grep -q "\`$verdict\`" "$reviewer" || fail "reviewer lacks $verdict verdict"
done
for kind in brief plan milestone final; do
  grep -q "\`$kind\`" "$reviewer" || fail "reviewer lacks $kind review kind"
done
grep -q 'internal engineering gates, never CTO approval prompts' "$reviewer" \
  || fail "reviewer turns gates into CTO approval"
grep -q 'brief, plan, milestone, and separate final review gates' "$command" \
  || fail "orchestrator command omits reviewed lifecycle"
grep -q 'brief -> fresh review -> APPROVED' "$architecture" \
  || fail "architecture omits brief review transition"
echo "OpenCode primaries and reviewer enforce the reviewed delivery lifecycle: PASS"

router_home="$TEST_ROOT/router-home"
mkdir -p "$router_home/.config/pa2s"
touch "$router_home/.config/pa2s/router.on"
# The sentinel is load-bearing: `$( )` strips trailing newlines, so a hook that
# fell through to a bare `print()` would emit one blank line and still look
# empty here. Appending a dot makes the difference visible.
hook_out="$(printf '{"session_id":"tiny","cwd":"/nonexistent","transcript_path":"/tmp/tiny.jsonl"}' \
  | HOME="$router_home" python3 "$KIT_DIR/claude/scripts/router-hook.py"; printf .)"
[[ "$hook_out" == "." ]] \
  || fail "router reprints standing instructions the session already holds"
echo "router's real hook output carries no standing directive: PASS"

grep -Fq 'one focused real check proves it. Implement and' "$template" \
  || fail "template does not keep narrow work local"
grep -Fq 'parallelism, expertise, or isolation exceeds coordination cost' "$template" \
  || fail "template lacks positive-value delegation gate"
grep -Fq 'Fast path requires ALL:' "$template" \
  || fail "template lacks strict fast-path criteria"
grep -Fq 'Order: brief → fresh reviewer APPROVED → plan → fresh reviewer APPROVED →' "$template" \
  || fail "template can plan before brief approval"
grep -Fq 'implementation → milestone integration review before dependent work → separate' "$template" \
  || fail "template can delegate or implement before plan approval"
grep -Fq 'final review through the final-user path' "$template" \
  || fail "template lacks separate final review"
grep -Fq 'Verdicts: APPROVED, REVISE, FAST_PATH' "$template" \
  || fail "template lacks bounded review verdicts"
echo "the managed template carries what the router stopped reprinting: PASS"

for mode in copy symlink; do
  test_home="$TEST_ROOT/$mode-home"
  mkdir -p "$test_home"
  HOME="$test_home" "$KIT_DIR/install.sh" \
    --environment all --features doc-harness,orchestration,workers,router \
    --mode "$mode" --on-exist skip --yes >/dev/null
  grep -q 'human CTO' "$test_home/.config/pa2s/AGENTS.block.md"
  grep -q 'Never delegate a trivial local edit' "$test_home/.config/opencode/agents/orchestrator.md"
  grep -q 'reviewer: allow' "$test_home/.config/opencode/agents/build.md"
  grep -q 'Do not draft the plan until' "$test_home/.config/opencode/agents/plan.md"
  grep -q 'Return exactly one verdict' "$test_home/.config/opencode/agents/reviewer.md"
  grep -q '^# Role: review$' "$test_home/.claude/agents/reviewer.md"
  grep -q 'Review is \*\*read-only\*\*' "$test_home/.claude/agents/reviewer.md"
  grep -q 'Return exactly one verdict' "$test_home/.claude/agents/reviewer.md"
  # Claude's copy reaches the contract through the installed skill, not inline.
  grep -q '^skills: kit-role-rules$' "$test_home/.claude/agents/execute.md"
  grep -q '^## Proportional execution$' "$test_home/.claude/skills/kit-role-rules/SKILL.md"
  grep -q '^## Proportional execution$' "$test_home/.config/opencode/agents/execute.md"
  # A preloaded skill that is not installed fails silently: the agent loads and
  # runs without the rules. So every skill an installed agent names must be there.
  for agent in "$test_home"/.claude/agents/*.md; do
    skill="$(awk -F': ' '/^skills:/{print $2; exit}' "$agent")"
    [[ -z "$skill" || -f "$test_home/.claude/skills/$skill/SKILL.md" ]] \
      || fail "$agent preloads $skill, which is not installed"
  done
done
echo "copy and symlink installs ship the new primary and role contracts: PASS"
