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
[ -n "${CLAUDECODE:-}" ] && here="Claude Code" && help_cmd='/pa2s-help'
[ -n "${OPENCODE:-}${OPENCODE_BIN_PATH:-}" ] && here="OpenCode" && help_cmd='/pa2s-help'
[ -n "${ANTIGRAVITY_AGENT:-}${ANTIGRAVITY_ROOT_CONVERSATION_ID:-}${ANTIGRAVITY_CONVERSATION_ID:-}" ] && here="Antigravity CLI" && help_cmd='~/.config/pa2s/ai-help.sh'

# The chat menu groups only PA²S actions. The full disk inventory below
# also serves maintainers who need to inspect agents and registrations.
if [[ "${1:-}" == --catalog ]]; then
  exec python3 - "$here" "$@" <<'PY'
from pathlib import Path
import sys

clients = {
    "claude": ("Claude Code", ".claude", "/"),
    "codex": ("Codex", ".agents", "$"),
    "opencode": ("OpenCode", ".config/opencode", "/"),
    "agy": ("Antigravity CLI", ".gemini/config", "/"),
}
sections = {
    "Get started": {
        "help": "List available actions",
        "tutorial": "Learn PA²S step by step",
        "status": "Check the installation and current project",
        "init": "Set up a project or upgrade its documentation",
    },
    "Memory": {
        "save": "Save a handoff for a new session",
        "resume": "Continue an earlier task",
        "recall": "Find a past conversation or decision",
    },
    "Teamwork": {
        "board": "Work with other sessions",
        "dashboard": "Open the local dashboard",
        "supervise": "Supervise a running session",
    },
    "Settings": {
        "models": "Inspect or change role budgets",
        "settings": "Inspect or configure agent behavior",
    },
    "Developer tools": {
        "update-features": "Build a feature catalog from Git history",
        "test-prune": "Review the test suite for redundant work",
    },
}

target = sys.argv[3] if len(sys.argv) > 3 else sys.argv[1]
if len(sys.argv) > 4 or target not in {*clients, "all", *(v[0] for v in clients.values())}:
    print("Usage: ai-help.sh --catalog [claude|codex|opencode|agy|all]", file=sys.stderr)
    sys.exit(2)
for client, (label, folder, marker) in clients.items():
    if target not in (client, label, "all"):
        continue
    root = Path.home() / folder
    print(f"PA²S · {label}")
    found = False
    for heading, actions in sections.items():
        rows = []
        for action, description in actions.items():
            name = "pa2s-" + action
            if ((root / "skills" / name / "SKILL.md").is_file()
                    or (client in ("claude", "opencode") and (root / "commands" / (name + ".md")).is_file())):
                rows.append(f"  {marker}{name:<22} {description}")
        if rows:
            found = True
            print(heading, *rows, sep="\n")
    if not found:
        print("  No PA²S actions installed for this client. Run pa2s status.")
    print()
PY
fi

if [ "$#" -gt 1 ] || { [ -n "${1:-}" ] && [[ "$1" != all && "$1" != -h && "$1" != --help ]]; }; then
  if [ "$help_cmd" = /pa2s-help ]; then
    printf 'ai-help accepts all, --catalog or --help. Try %s --help.\n' "$help_cmd"
  else
    printf 'ai-help accepts all, --catalog or --help. Try %s --help.\n' "$help_cmd" >&2
  fi
  exit 2
fi
case "${1:-}" in
  -h|--help)
    printf '%s\n' 'Usage: ai-help.sh [all|-h|--help]' \
      'List installed commands, skills and agents.' \
      '  --catalog [claude|codex|opencode|agy|all]  Show public PA²S actions.' \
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
  printf '\nSupervision: runtime adapters installed; activation is separate. Invoke pa2s-supervise or use its runtime.py run status command to inspect tasks and health.\n'
fi

if [ -e "$HOME/.config/pa2s/board" ]; then
  printf '\nShared board: installed at ~/.config/pa2s/board (client-agnostic local SQLite board under ~/.local/state/pa2s/board/).\n'
fi

if [ -e "$HOME/.config/pa2s/dashboard" ]; then
  printf '\nLocal dashboard: installed at ~/.config/pa2s/dashboard (%s).\n' \
    "$(PYTHONDONTWRITEBYTECODE=1 "$HOME/.config/pa2s/dashboard" status 2>/dev/null || echo 'status unavailable')"
fi

[ "$here" = all ] || printf '\nShowing %s only. `%s all` for every runtime.\n' "$here" "$help_cmd"
