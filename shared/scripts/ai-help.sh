#!/usr/bin/env bash
# Inventory of what PA²S has installed, read from disk and emitted
# ready to print. It lives in its own file rather than inline in the command
# because Claude Code delimits an injected shell block with backticks, and a
# script that formats a model column needs backticks of its own.
#
# Argument: empty for the runtime this is running in, `all` for every runtime.
set -uo pipefail

here="Codex"
help_cmd='~/.config/pa2s/ai-help.sh'
[ -n "${CLAUDECODE:-}" ] && here="Claude Code" && help_cmd='/ai-help'
[ -n "${OPENCODE:-}${OPENCODE_BIN_PATH:-}" ] && here="OpenCode" && help_cmd='/ai-help'
[ -n "${ANTIGRAVITY_AGENT:-}" ] && here="Antigravity CLI" && help_cmd='~/.config/pa2s/ai-help.sh'

if [ "$#" -gt 1 ] || { [ -n "${1:-}" ] && [[ "$1" != all && "$1" != -h && "$1" != --help ]]; }; then
  if [ "$help_cmd" = /ai-help ]; then
    printf 'ai-help accepts only all or --help. Try %s --help.\n' "$help_cmd"
  else
    printf 'ai-help accepts only all or --help. Try %s --help.\n' "$help_cmd" >&2
  fi
  exit 2
fi
case "${1:-}" in
  -h|--help)
    printf '%s\n' 'Usage: ai-help.sh [all|-h|--help]' \
      'List installed commands, skills and agents.' \
      '  (no argument)  Show the current runtime.' \
      '  all            Show every runtime.' \
      '  -h, --help     Show this help.' \
      "Examples for $here:" "  $help_cmd" "  $help_cmd all"
    exit 0 ;;
  all) here=all ;;
esac

one_line() { # first sentence of the frontmatter description, capped
  awk -F'description: ' '/^description:/{print $2; exit}' "$1" \
    | sed 's/[.!?] .*/./; s/^\(.\{110\}\).*/\1…/'
}

model_of() { awk -F'model: ' '/^model:/{print $2; exit}' "$1"; }

codex_agent_row() { # name, model and description of one Codex agent, as a table row
  python3 - "$1" <<'PY'
import json, pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
try:
    import tomllib
    agent = tomllib.loads(text)
except ImportError:
    # Python before 3.11 has no TOML parser. The fields shown are one-line strings above any
    # table, and TOML writes a double-quoted one as JSON does.
    agent = {}
    top = re.split(r"^\[", text, maxsplit=1, flags=re.M)[0]
    for key, value in re.findall(r"""^(name|model|description) *= *("(?:[^"\\\n]|\\.)*"|'[^'\n]*')""", top, flags=re.M):
        agent.setdefault(key, json.loads(value) if value[0] == '"' else value[1:-1])
print("| {} | {} | {} |".format(agent.get("name", "(unnamed)"), agent.get("model", "inherits session model"), agent.get("description", "")))
PY
}

show() { [ "$here" = all ] || [ "$here" = "$1" ]; }
head2() { printf '\n**%s**\n\n| name | what it is |\n|---|---|\n' "$1"; }

for entry in "Claude Code|$HOME/.claude" "OpenCode|$HOME/.config/opencode"; do
  name=${entry%%|*}; root=${entry#*|}
  show "$name" || continue

  if compgen -G "$root/commands/*.md" >/dev/null; then
    head2 "$name — commands (type /<name>)"
    for f in "$root"/commands/*.md; do
      printf '| %s | %s |\n' "$(basename "$f" .md)" "$(one_line "$f")"
    done
  fi

  if compgen -G "$root/skills/*/SKILL.md" >/dev/null; then
    head2 "$name — skills (model-invoked)"
    for f in "$root"/skills/*/SKILL.md; do
      printf '| %s | %s |\n' "$(basename "$(dirname "$f")")" "$(one_line "$f")"
    done
  fi

  if compgen -G "$root/agents/*.md" >/dev/null; then
    printf '\n**%s — agents**\n\n| name | model | what it is |\n|---|---|---|\n' "$name"
    for f in "$root"/agents/*.md; do
      printf '| %s | `%s` | %s |\n' \
        "$(basename "$f" .md)" "$(model_of "$f")" "$(one_line "$f")"
    done
  fi
done

if show Codex && compgen -G "$HOME/.agents/skills/*/SKILL.md" >/dev/null; then
  head2 "Codex — skills (ask by name, or by the trigger in its description)"
  for f in "$HOME"/.agents/skills/*/SKILL.md; do
    printf '| %s | %s |\n' "$(basename "$(dirname "$f")")" "$(one_line "$f")"
  done
fi
if show Codex && compgen -G "$HOME/.codex/agents/*.toml" >/dev/null; then
  printf '\n**Codex — agents**\n\n| name | model | what it is |\n|---|---|---|\n'
  for f in "$HOME"/.codex/agents/*.toml; do
    codex_agent_row "$f"
  done
fi
if show "Antigravity CLI" && { compgen -G "$HOME/.gemini/config/skills/*/SKILL.md" >/dev/null || compgen -G "$HOME/.agents/skills/*/SKILL.md" >/dev/null; }; then
  head2 "Antigravity CLI — skills (invoke /<name> or by name)"
  seen_agy_skills=""
  for f in "$HOME"/.gemini/config/skills/*/SKILL.md "$HOME"/.agents/skills/*/SKILL.md; do
    [ -e "$f" ] || continue
    skill_name="$(basename "$(dirname "$f")")"
    case " $seen_agy_skills " in
      *" $skill_name "*) continue ;;
    esac
    seen_agy_skills="$seen_agy_skills $skill_name"
    printf '| %s | %s |\n' "$skill_name" "$(one_line "$f")"
  done
fi
if show "Antigravity CLI" && compgen -G "$HOME/.gemini/config/agents/*.md" >/dev/null; then
  printf '\n**Antigravity CLI — agents**\n\n| name | model | what it is |\n|---|---|---|\n'
  for f in "$HOME"/.gemini/config/agents/*.md; do
    m="$(model_of "$f")"
    printf '| %s | %s | %s |\n' "$(basename "$f" .md)" "${m:-inherits session model}" "$(one_line "$f")"
  done
fi

# Hook-backed features have a state the file listing cannot show: a command can
# be installed while its hook is dormant, or registered and switched off. Each
# line below is one such feature — flag first, then whether Claude Code actually
# calls it, because a flag with no registration does nothing at all.
hook_state() { # $1=label $2=flag file $3=script name to find in settings.json
  printf '\n%s: ' "$1"
  [ -f "$HOME/.config/pa2s/$2" ] && printf 'flag ON' || printf 'flag off'
  grep -q "$3" "$HOME/.claude/settings.json" 2>/dev/null \
    && printf ', hook registered\n' || printf ', hook not registered\n'
}
hook_state router router.on router-hook
if [ -f "$HOME/.config/pa2s/reread-hook.py" ]; then
  # The re-read guard has two flags: one armed for a single answer, one that
  # stays. Report the persistent one — a one-shot is spent before anyone reads
  # this, so printing it would only ever be noise.
  hook_state "re-read guard" reread.on reread-hook
fi

if [ -f "$HOME/.config/pa2s/verification-warnings/register.py" ]; then
  for entry in "Claude Code|claude" "Codex|codex" "OpenCode|opencode"; do
    name=${entry%%|*}; runtime=${entry#*|}
    show "$name" || continue
    python3 "$HOME/.config/pa2s/verification-warnings/register.py" "$runtime" status
    [ "$runtime" = claude ] && [ -f "$HOME/.config/pa2s/verification-warnings/claude/lead-reminder.py" ] \
      && python3 "$HOME/.config/pa2s/verification-warnings/register.py" claude status --notice lead-reminder
  done
fi

if { show Codex || show "Claude Code"; } && [ -f "$HOME/.config/pa2s/supervision/cli.py" ]; then
  printf '\nSupervision: runtime adapters installed; activation is separate. Invoke the supervisor skill or use its runtime.py run status command to inspect tasks and health.\n'
fi

if [ -e "$HOME/.config/pa2s/board" ]; then
  printf '\nShared board: installed at ~/.config/pa2s/board (client-agnostic local SQLite board under ~/.local/state/pa2s/board/).\n'
fi

if [ -e "$HOME/.config/pa2s/dashboard" ]; then
  printf '\nLocal dashboard: installed at ~/.config/pa2s/dashboard (%s).\n' \
    "$(PYTHONDONTWRITEBYTECODE=1 "$HOME/.config/pa2s/dashboard" status 2>/dev/null || echo 'status unavailable')"
fi

[ "$here" = all ] || printf '\nShowing %s only. `%s all` for every runtime.\n' "$here" "$help_cmd"
