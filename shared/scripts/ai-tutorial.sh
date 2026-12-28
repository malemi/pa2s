#!/usr/bin/env bash
# What each installed capability is for, and when to reach for it.
#
# `/ai-help` answers "what do I have"; this answers "what is it for". Different
# questions, so two commands rather than one that does both badly.
#
# It prints only the sections whose proof artifact is on disk, so a reader is
# never taught a feature they do not have. The prose lives in shared/tutorial.md,
# one section per CAPABILITY — a command ships three times for three runtimes,
# and explaining it three times is how the rest of this kit drifted.
#
# Argument: empty for the runtime this is running in, `all` for every runtime,
# or a capability name to print one section.
set -uo pipefail

WANT="${1:-}"
here="Codex"
tutorial_cmd='~/.config/pa2s/ai-tutorial.sh'
help_cmd='~/.config/pa2s/ai-help.sh'
[ -n "${CLAUDECODE:-}" ] && here="Claude Code" && tutorial_cmd='/ai-tutorial' && help_cmd='/ai-help'
[ -n "${OPENCODE:-}${OPENCODE_BIN_PATH:-}" ] && here="OpenCode" && tutorial_cmd='/ai-tutorial' && help_cmd='/ai-help'
[ -n "${ANTIGRAVITY_AGENT:-}" ] && here="Antigravity CLI" && tutorial_cmd='~/.config/pa2s/ai-tutorial.sh' && help_cmd='~/.config/pa2s/ai-help.sh'

tutorial_error() {
  if [ "$tutorial_cmd" = /ai-tutorial ]; then
    printf '%s\n' "$1"
  else
    printf '%s\n' "$1" >&2
  fi
}

if [ "$#" -gt 1 ]; then
  tutorial_error "ai-tutorial accepts one capability, all or --help. Try $tutorial_cmd --help."
  exit 2
fi
case "$WANT" in
  -h|--help)
    printf '%s\n' 'Usage: ai-tutorial.sh [CAPABILITY|all|-h|--help]' \
      'Explain what installed capabilities are for and when to use them.' \
      '  (no argument)  Explain capabilities installed for the current runtime.' \
      '  CAPABILITY     Explain one named capability, if installed.' \
      '  all            Explain capabilities installed for every runtime.' \
      '  -h, --help     Show this help.' \
      "Examples for $here:" "  $tutorial_cmd" "  $tutorial_cmd doc-harness" "  $tutorial_cmd all"
    exit 0 ;;
  -*)
    tutorial_error "Unknown option '$WANT'. Try $tutorial_cmd --help."
    exit 2 ;;
esac

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Installed next to the script by install.sh; in a source checkout it is a
# directory up. Checking both means the command works from either.
for candidate in "$SELF_DIR/tutorial.md" "$SELF_DIR/../tutorial.md"; do
  [ -f "$candidate" ] && TUTORIAL="$candidate" && break
done
if [ -z "${TUTORIAL:-}" ]; then
  echo "tutorial source not found — reinstall with ./install.sh --features doc-harness" >&2
  exit 1
fi

kit_home="${PA2S_HOME:-${MRCALL_KIT_HOME:-$HOME/.config/pa2s}}"

# Where an installed artifact would be, per runtime. A capability counts as
# present when its proof path exists under any root we are showing.
roots() {
  case "$here" in
    "Claude Code")     printf '%s\n' "$HOME/.claude" ;;
    OpenCode)          printf '%s\n' "$HOME/.config/opencode" ;;
    Codex)             printf '%s\n%s\n' "$HOME/.agents" "$HOME/.codex" ;;
    "Antigravity CLI") printf '%s\n%s\n' "$HOME/.gemini/config" "$HOME/.agents" ;;
  esac
  [ "$WANT" = all ] && printf '%s\n%s\n%s\n%s\n%s\n' \
    "$HOME/.claude" "$HOME/.config/opencode" "$HOME/.agents" "$HOME/.codex" "$HOME/.gemini/config"
}

have() { # $1 = proof path relative to a runtime root
  local proof="$1" root name
  while read -r root; do
    [ -n "$root" ] || continue
    if [ "$root" = "$HOME/.agents" ]; then
      if [ "$here" = "Antigravity CLI" ] && [ "$WANT" != all ]; then
        case "$proof" in
          skills/ai-update-features/SKILL.md) [ -e "$root/$proof" ] && return 0 ;;
        esac
        continue
      fi
      case "$proof" in
        skills/*/SKILL.md) [ -e "$root/$proof" ] && return 0 ;;
        commands/*.md)
          name="${proof#commands/}"; name="${name%.md}"
          [ -e "$root/skills/$name/SKILL.md" ] && return 0
          if [ "$proof" = "commands/ai-help.md" ] && [ -e "$kit_home/ai-help.sh" ] && \
             [ -e "$root/skills/doc-start/SKILL.md" ]; then
            return 0
          fi ;;
      esac
      continue
    fi
    [ -e "$root/$proof" ] && return 0
    case "$proof" in
      commands/*.md)
        # Codex/Antigravity ship commands as skills: commands/x.md -> skills/x/SKILL.md
        name="${proof#commands/}"; name="${name%.md}"
        [ -e "$root/skills/$name/SKILL.md" ] && return 0
        # Codex/Antigravity install ai-help as a global shell script beside doc-harness rather than a command/skill
        if [ "$proof" = "commands/ai-help.md" ] && [ -e "$kit_home/ai-help.sh" ] && \
           { [ -e "$root/commands/doc-start.md" ] || [ -e "$root/skills/doc-start/SKILL.md" ]; }; then
          return 0
        fi ;;
      skills/*/SKILL.md)
        # OpenCode/Claude can ship skills as commands: skills/x/SKILL.md -> commands/x.md
        name="${proof#skills/}"; name="${name%/SKILL.md}"
        [ -e "$root/commands/$name.md" ] && return 0 ;;
      agents/*.md)
        # Codex ships custom role agents as TOML under ~/.codex/agents/
        name="${proof#agents/}"; name="${name%.md}"
        [ "$root" = "$HOME/.codex" ] && [ -e "$root/agents/$name.toml" ] && return 0 ;;
      scripts/dashboard.py)
        [ -e "$HOME/.config/pa2s/dashboard" ] && return 0 ;;
    esac
  done < <(roots)
  return 1
}

shown=0
matched=0
while IFS= read -r line; do
  case "$line" in
    "<!-- capability: "*)
      cap="${line#<!-- capability: }"; cap="${cap%% *}"
      proof="${line##*proof: }"; proof="${proof%% *}"
      printing=0
      if [ -n "$WANT" ] && [ "$WANT" != all ]; then
        if [ "$WANT" = "$cap" ]; then
          matched=1
          have "$proof" && printing=1
        fi
      elif have "$proof"; then
        printing=1
      fi
      [ "$printing" = 1 ] && shown=$((shown + 1))
      continue ;;
    "<!--"*|*"-->") continue ;;
  esac
  [ "${printing:-0}" = 1 ] && printf '%s\n' "$line"
done < "$TUTORIAL"

if [ "$shown" -eq 0 ]; then
  if [ -n "$WANT" ] && [ "$WANT" != all ]; then
    if [ "$matched" -eq 1 ]; then
      echo "Section '$WANT' is not installed for $here. Run $tutorial_cmd with no argument for what you have."
    else
      tutorial_error "No section named '$WANT'. Run $tutorial_cmd with no argument for what you have."
      exit 2
    fi
  else
    echo "Nothing from this kit is installed for $here."
  fi
  exit 0
fi

[ "$WANT" = all ] || printf '\n---\nShowing what is installed for %s. `%s all` for every runtime, `%s` for the bare inventory.\n' "$here" "$tutorial_cmd" "$help_cmd"
