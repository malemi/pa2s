#!/usr/bin/env bash
set -euo pipefail

# ──────────────────────────────────────────────────────────────────────────
# PA²S installer
#
# Installs reusable AI-tool config into your GLOBAL Claude Code, Codex, OpenCode,
# and/or Antigravity CLI config. Interactive by default; pass flags for non-interactive / CI use.
#
# Content is routed by tool-compatibility:
#   shared/    cross-tool  — the doc-harness (doc-* commands, doc-critic skill)
#              + documentation checker, keywords, migration helper and assets
#                (installed once to ~/.config/pa2s/)
#              + ai-help / ai-tutorial (installed with doc-harness; introspect whatever is
#                actually installed rather than a list that goes stale)
#   claude/    Claude Code-only — the role agents (execute, verify, reviewer)
#              the doc-* commands delegate to (part of doc-harness, not
#              optional); plus the opt-in model router (feature: router — hook
#              script, /router command)
#   opencode/  OpenCode-only — orchestrator and its leads, the role agents,
#              migrate-from-cc
#   agy/       Antigravity CLI — doc-* skills, composed role agents, and global
#              AGENTS block under ~/.gemini/config/
#
# Flags (any provided value skips its prompt):
#   --environment claude|codex|opencode|agy|all|both (or comma-separated list, e.g. claude,agy)
#   --features    doc-harness,orchestration,workers,migrate,router,reread,scope-guard,verification-warnings,supervision,memory,board,dashboard,shortcuts (or: all)
#   --activate-scope-guard claude|codex|opencode|all (explicit hook opt-in)
#   --mode        symlink|copy
#   --on-exist    skip|overwrite|backup
#   --yes         skip the final confirmation
#   --dry-run     show the plan, write nothing
#   --verbose     list every planned and installed item
#   --summary     print the closing report for what is installed, write nothing
#   --help
# ──────────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CC_DIR="$HOME/.claude"
OC_DIR="$HOME/.config/opencode"
CODEX_SKILLS_DIR="$HOME/.agents/skills"
CODEX_AGENTS_DIR="$HOME/.codex/agents"
AGY_CONFIG_DIR="$HOME/.gemini/config"
AGY_SKILLS_DIR="$AGY_CONFIG_DIR/skills"
AGY_AGENTS_DIR="$AGY_CONFIG_DIR/agents"
KIT_GLOBAL="$HOME/.config/pa2s"   # tool-independent home for doc-check.py

MANIFEST="$KIT_GLOBAL/installed.tsv"       # append-only install log, read by ./uninstall.sh
BACKUPS="$KIT_GLOBAL/backups"              # --on-exist backup of a directory, outside every scan path
RETIRED_LIST="$SCRIPT_DIR/shared/roles/retired.txt"  # files the kit shipped under names it has retired
CC_ROLES="execute verify reviewer debugger"          # Claude Code role agents (claude/agents/<budget>/)
OC_ROLES="execute verify debugger"                   # OpenCode role agents the leads delegate to
BUDGETS="low medium high"                   # one rendering of every agent per budget
BUDGET_FILE="$KIT_GLOBAL/budget"            # this machine's budget; medium when absent
AGENT_HOME="$KIT_GLOBAL/agents"             # every budget's rendering, installed: <runtime>/<budget>/<name>.md

ENVIRONMENT="" ; FEATURES="" ; MODE="" ; ON_EXIST="" ; ACTIVATE_SCOPE="" ; ACTIVATE_WARNINGS=""
ASSUME_YES=false ; DRY_RUN=false ; PATH_INVENTORY=false ; OWNED_UPDATE=false
VERBOSE=false ; SUMMARY=false ; SKIPPED=0
[[ "${PA2S_VERBOSE:-0}" != 1 ]] || VERBOSE=true   # get.sh preserving updates
EXPLICIT_RETIRE=()

list_entries() { # $1=dir → comma-joined basenames (strip .md), or (none)
  local d="$1" out="" f
  [[ -d "$d" ]] || { echo "(none)"; return; }
  for f in "$d"/*; do [[ -e "$f" ]] || continue; out+="${out:+, }$(basename "$f" .md)"; done
  echo "${out:-(none)}"
}

print_help() {
  cat <<'EOF'
PA²S installer — global AI-tool config for Claude Code, Codex, OpenCode, and/or Antigravity CLI.
Interactive by default; pass flags for non-interactive / CI use.

Usage: ./install.sh [--environment LIST] [--features LIST|all]
                    [--mode symlink|copy] [--on-exist skip|overwrite|backup]
                    [--activate-scope-guard RUNTIMES|all]
                    [--activate-verification-warnings RUNTIMES|all]
                    [--yes] [--dry-run] [--verbose] [--summary] [--path-inventory] [--print-kit-home] [--owned-update] [--retire-asset PATH] [--help]

  --environment: which AI tools to install for. claude, codex, opencode, agy, a
              comma-separated combination (e.g. claude,agy), or a shorthand:
              both = Claude Code + OpenCode, all = all four. A runtime you do
              not have installed is harmless — the files land in its config
              directory and nothing reads them until it exists. Features that
              only make sense elsewhere are skipped with a note.
  --features: doc-harness, orchestration, workers, migrate, router, reread, scope-guard,
              verification-warnings, supervision, memory, board, dashboard, shortcuts (comma list, or: all). Each is described below.
  --activate-scope-guard: explicitly register scope-guard hooks/plugins for a
              comma-separated subset of claude,codex,opencode (or: all).
              --yes and --features scope-guard alone leave it dormant.
  --activate-verification-warnings: optional advisory hooks; feature installation
              stays dormant without this flag or explicit on.
  --mode:     symlink = the installed file points at this checkout, so editing
              the kit edits your live config — and moving or deleting the
              checkout breaks it. Codex custom agents are always copied because
              current Codex clients reject symlinked agent TOML files.
              Protected goal assets and the Codex transport are also always
              copied so administrative goal setup can verify regular files.
              copy = a frozen snapshot, unaffected by the
              checkout afterwards; re-run the installer to pick up changes.
  --on-exist: what to do when a target file already exists.
              skip      = leave the existing file alone and install nothing
                          over it. Updating an existing install does nothing.
              overwrite = replace it. This is what you want when updating.
              backup    = replace unchanged kit-owned items, keeping any
                          recorded backup. Otherwise move the item aside, then
                          install. A file moves to <file>.bak. A directory,
                          such as a skill, moves to
                          ~/.config/pa2s/backups/<its path under ~>,
                          where no runtime loads it.
                          Local changes to previously backed-up items get
                          numbered backups.
              The same choice applies to the files the kit once installed
              under names it has retired (shared/roles/retired.txt), in a run
              that installs the role agents replacing them: doc-harness or
              router for Claude Code, workers for OpenCode. overwrite deletes
              them, backup moves them aside, and skip leaves them and lists
              them. A run that installs other things for that runtime only
              lists them. A file there is the kit's when it is what the
              install log records the kit putting there, or when its bytes
              match a version this checkout's git history shipped at that
              path. Anything else stays, and the installer lists it.
  --yes:      skip the final confirmation prompt. Feature choices remain explicit.
              Doc-harness retires owned automatic-av registrations.
              Manual av remains available through the shortcuts feature.
  --dry-run:  print exactly what would be written, and write nothing.
  --verbose:  also list every planned and installed item and the helpers'
              own reports. Backups, conflicts and errors are always shown.
  --summary:  print the closing report (installed clients and features, memory
              hook state, next actions) from the installation on this machine,
              and exit without writes. --environment limits the next actions.
  --path-inventory: print the source and destination inventory used by directory
              migration in tab-separated rows, and exit without writes.
  --print-kit-home: report the default install root and exit without writes.
  --owned-update: maintenance update; refuse occupied destinations not proved
              to be unchanged kit assets. Requires copy mode and backup policy.
  --retire-asset: explicitly retire an omitted owned asset with backup; only
              available during an owned update.
  --help:     this text.

What gets installed
───────────────────
EOF
  echo "  doc-harness    [cross-tool → Claude Code + Codex + OpenCode + Antigravity CLI]"
  echo "     commands:   $(list_entries "$SCRIPT_DIR/shared/commands")"
  echo "     skills:     ai-update-features, doc-critic, kit-role-rules, pa2s-tutorial, test-prune (Codex omits kit-role-rules)"
  echo "     scripts:    doc-check.py + doc-compat.py + doc-evidence.py + doc-keywords.py + doc-migrate.py + skill-path.py + AGENTS.block.md + legacy/ + doc-end/, and ai-help, ai-tutorial and"
  echo "                 ai-budget and its model resolver (-> ~/.config/pa2s/); automatic refresh is opt-in."
  echo "     agents:     $(list_entries "$SCRIPT_DIR/claude/agents/medium")  [Claude Code only — the role"
  echo "                 agents the doc-* commands delegate to; installed with doc-harness]"
  echo "     Codex:      debugger, execute, plan, reviewer, verify custom agents (-> ~/.codex/agents/)"
  echo "     Antigravity: debugger, execute, plan, reviewer, verify custom agents (-> ~/.gemini/config/agents/), doc-* skills (-> ~/.gemini/config/skills/), and global block (-> ~/.gemini/config/AGENTS.md)"
  echo "                 auto-av: removes owned automatic registrations; retains inactive management assets."
  echo
  echo "  shortcuts      [cross-tool -> Claude Code + OpenCode as typed commands; Codex differs, see below]"
  echo "     commands:   nr, av  (-> ~/.claude/commands/, ~/.config/opencode/commands/)"
  echo "     nr:         answer one question now — no tools, subagents, work trace, or review gates, for that turn"
  echo "     av:         restate the engineering-lead stance on demand"
  echo "     Codex:      nr, av install as model-invoked skills (-> ~/.agents/skills/), not typed commands —"
  echo "                 Codex has no operator-typed prompt directory; each still runs only when the"
  echo "                 operator explicitly asks for it by name, which is a weaker guarantee than a typed command"
  echo
  echo "  supervision    [Claude Code + Codex; dormant until the supervisor skill activates it]"
  echo "     installs:   persistent tasks/memory, minute scheduler, native transport and supervisor skill"
  echo "     setup:      invoke supervisor to prepare its owned Python environment and bind exact sessions"
  echo "                 Installation never enables cron or installs Python dependencies."
  echo "     goals:      protected goal service/setup assets and Codex transport are always copied."
  echo "                 Separate root goal_setup.py provisioning is required; installation stays dormant."
  echo
  echo "  orchestration  [OpenCode only]"
  echo "     command:    orchestrator     agents: build, plan, reviewer, orchestrator     skill: orchestrator"
  echo
  echo "  workers        [OpenCode only]"
  echo "     agents:     $OC_ROLES  (the roles the leads delegate to)"
  echo
  echo "  migrate        [OpenCode only]"
  echo "     command:    migrate-check     skill: migrate-from-cc"
  echo
  echo "  router         [Claude Code only]"
  echo "     command:    router  (on/off/status/sweep/unregister — opt-in, dormant until /router on)"
  echo "     agents:     $CC_ROLES + the kit-role-rules skill  (installed with doc-harness too, if selected)"
  echo "     script:     router-hook.py  (-> ~/.config/pa2s/, a dormant UserPromptSubmit hook)"
  echo
  echo "  reread         [Claude Code + Codex + OpenCode; skipped on agy; guarantee differs by runtime]
     Claude Code: /sc <question> uses a Stop hook before delivery; /sc on/off
                 controls every answer. Answers under SC_MIN_CHARS (500 by default)
                 skip the pass.
     OpenCode:   /sc <question> instructs one in-turn pass, even on short answers.
     Codex:      \$sc <question> is a model-invoked skill for the same in-turn pass.
     checklist:  reread-checklist.md  (-> ~/.config/pa2s/, edit to taste)
     limit:      OpenCode and Codex have no enforced pre-delivery interception
                 or always-on mode. Their pass depends on the model following
                 the instruction.

  scope-guard    [Claude Code + Codex + OpenCode; skipped on agy; opt-in hook/plugin]"
  echo "     installs:   common engine, registration helper, runtime adapter, command/skill"
  echo "     activation: dormant by default; interactive prompt or --activate-scope-guard"
  echo
  echo "  verification-warnings [Claude Code + Codex + OpenCode; skipped on agy; optional advisory]"
  echo "     installs:   receipt checks and optional notifications; dormant until explicit on. Native UI unverified."
  echo "                 On Claude Code also /lead-reminder, off until \`/lead-reminder on\`: it sends the"
  echo "                 operator's session to the documents and to workers when it does long work itself."
  echo
  echo "  memory         [cross-tool -> every selected runtime; dormant until \`recall on\`]"
  echo "     installs:   the recall entry point, the memory store/readers, a recall skill for"
  echo "                 Claude Code, Codex, Antigravity CLI and OpenCode, the OpenCode plugin and command,"
  echo "                 and ai-new/ai-resume (a command, a Codex skill, an OpenCode command, and an"
  echo "                 Antigravity CLI skill each) to checkpoint a session now and resume another one"
  echo "                 with no session id -- confirmed with a real model on Claude Code, Codex,"
  echo "                 and Antigravity CLI; OpenCode's own commands install but are"
  echo "                 UNVERIFIED with a real model (fixture-only)."
  echo "     activation: \`recall on [CLIENT...]\` registers each client's hooks (Claude Code, Codex,"
  echo "                 Antigravity CLI) or plugin (OpenCode) and writes the kit's own activation flag."
  echo "                 Installing the feature alone creates no flag, no hook, no store. Codex still"
  echo "                 requires the operator to trust the hooks once; \`recall status\` reads that"
  echo "                 trust from Codex's own config.toml."
  echo
  echo "  board          [cross-tool -> Claude Code + Codex + OpenCode + Antigravity CLI; opt-in local SQLite coordination board; dormant]"
  echo "     installs:   $KIT_GLOBAL/board CLI + board_app module + client-agnostic board skill"
  echo "                 Creates no state directory or database until first CLI write."
  echo
  echo "  dashboard      [GLOBAL; opt-in local-only PA²S operator dashboard; dormant]"
  echo "     installs:   $KIT_GLOBAL/dashboard CLI/server + dashboard_app module + dashboard skill for selected clients"
  echo "                 Binds 127.0.0.1 only when explicitly started; installs no cron or running process."
  echo "Destinations: Claude Code -> ~/.claude/{commands,skills,agents}/ ; Codex -> ~/.agents/skills/ + ~/.codex/{agents,AGENTS.md} ; OpenCode -> ~/.config/opencode/{commands,skills,agents}/ ; Antigravity CLI -> ~/.gemini/config/{skills,agents,AGENTS.md}"
  echo "Agents: Claude Code and OpenCode agents are rendered once per budget (low, medium, high),"
  echo "        each with the models the kit resolved for it; all three renderings go to"
  echo "        ~/.config/pa2s/agents/ and /ai-budget low|medium|high switches them."
  echo "        Codex and Antigravity CLI render a single profile per role and inherit the session model."
  echo "Environment alias: both = Claude Code + OpenCode; all = all four tools."
  echo "Global install only. A repo's own docs/ is bootstrapped separately by invoking the doc-create workflow."
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --environment)
      [[ -n "${2:-}" ]] || { echo "--environment requires a value" >&2; exit 1; }
      ENVIRONMENT="$2"; shift 2 ;;
    --features)    FEATURES="${2:-}";    shift 2 ;;
    --mode)        MODE="${2:-}";        shift 2 ;;
    --on-exist)    ON_EXIST="${2:-}";    shift 2 ;;
    --activate-verification-warnings) ACTIVATE_WARNINGS="${2:-}"; shift 2 ;;
    --activate-scope-guard) ACTIVATE_SCOPE="${2:-}"; shift 2 ;;
    --yes|-y)      ASSUME_YES=true;      shift ;;
    --dry-run)     DRY_RUN=true;         shift ;;
    --verbose)     VERBOSE=true;         shift ;;
    --summary)     SUMMARY=true;         shift ;;
    --path-inventory) PATH_INVENTORY=true; shift ;;
    --owned-update) OWNED_UPDATE=true; shift ;;
    --retire-asset) EXPLICIT_RETIRE+=("${2:?--retire-asset requires a path}"); shift 2 ;;
    --print-kit-home) printf '%s\n' "$KIT_GLOBAL"; exit 0 ;;
    --help|-h) print_help; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done


note() { if $VERBOSE; then echo "$@"; fi; }

# A helper's own report is detail: shown with --verbose, or when it fails.
quiet() {
  if $VERBOSE; then "$@"; return; fi
  local out rc=0
  out="$("$@")" || rc=$?
  if [[ $rc -ne 0 && -n "$out" ]]; then printf '%s\n' "$out" >&2; fi
  return $rc
}

WANT_CC=false ; WANT_CODEX=false ; WANT_OC=false ; WANT_AGY=false
select_requested_clients() {
  local env_item requested_envs
  IFS=',' read -r -a requested_envs <<< "$ENVIRONMENT"
  for env_item in "${requested_envs[@]}"; do
    case "$env_item" in
      claude)   WANT_CC=true ;;
      codex)    WANT_CODEX=true ;;
      opencode) WANT_OC=true ;;
      agy)      WANT_AGY=true ;;
      both)     WANT_CC=true; WANT_OC=true ;;
      all)      WANT_CC=true; WANT_CODEX=true; WANT_OC=true; WANT_AGY=true ;;
      *) echo "--environment must be claude, codex, opencode, agy, both, all, or a comma-separated combination" >&2; exit 1 ;;
    esac
  done
}

selected_clients() {
  local selected=""
  $WANT_CC && selected="$selected claude"
  $WANT_CODEX && selected="$selected codex"
  $WANT_OC && selected="$selected opencode"
  $WANT_AGY && selected="$selected agy"
  printf '%s' "$selected"
}

# The one closing report, from what is installed and registered on this machine.
# get.sh asks for it with --summary after it has registered the memory hooks.
print_summary() { # $1=comma-separated clients this run addressed; empty = all installed
  PYTHONDONTWRITEBYTECODE=1 PA2S_HOME="$KIT_GLOBAL" python3 - "$SCRIPT_DIR/shared/scripts" "$KIT_GLOBAL" "$1" <<'SUMMARY'
import importlib.util, os, shlex, shutil, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from install_inventory import CLIENTS, alias_destination, observe, read_manifest, unchanged
import scope_guard_register
import verification_warnings_register

kit = Path(sys.argv[2])
home = Path.home()
facts = observe(home, kit)
pairs = {client: list(facts['pairs'].get(client, [])) for client in CLIENTS}
installed = [c for c in CLIENTS if pairs[c] or c in facts['dashboard_clients']]
run = sys.argv[3].split(',') if sys.argv[3] else installed
run = [c for c in installed if c in run]
NAMES = {'claude': 'Claude Code', 'codex': 'Codex', 'opencode': 'OpenCode', 'agy': 'Antigravity CLI'}
launcher = kit / 'pa2s'
entries = read_manifest(kit / 'installed.tsv')
entry = entries.get(launcher)
on_path = shutil.which('pa2s')
launcher_ready = bool(entry and unchanged(launcher, entry) and on_path and Path(on_path).resolve() == launcher.resolve())


def maintenance(*args):
    if launcher_ready:
        return shlex.join(['pa2s', *args])
    return 'curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- ' + shlex.join(['--maintenance', *args])


def having(feature):
    return [c for c in run if feature in pairs[c]]


def names(clients):
    return ', '.join(NAMES[c] for c in clients)


# A release tag or a source revision is worth naming; "unknown" and "mixed" are not.
version = facts['version']
if version.startswith('v'):
    version = f' {version}'
elif facts['mode'] == 'symlink' and version != 'unknown':
    version = f" (source {version[:12]}{', modified' if version.endswith('(dirty)') else ''})"
else:
    version = ''
print(f"\n── PA²S installation needs attention ──" if facts['issues'] else f'\n── PA²S{version} installed ──')
for client in installed:
    features = set(pairs[client])
    if client in facts['dashboard_clients']:
        features.add('dashboard')
    print(f"  {NAMES[client]}: {', '.join(sorted(features)) or 'no client assets'}")
if facts['global_features']:
    print(f"  Shared components: {', '.join(facts['global_features'])}")
if not installed and not facts['global_features']:
    print('  No complete client feature is recorded.')
for message in facts['issues']:
    print(f'  Attention: {message}')
budgeted = [c for c in run if c == 'claude' and {'doc-harness', 'router'} & set(pairs[c])
            or c == 'opencode' and {'doc-harness', 'workers', 'orchestration'} & set(pairs[c])]
if budgeted:
    budget = kit / 'budget'
    if budget.is_file():
        level, origin = ''.join(budget.read_text().split()), str(budget)
    else:
        level, origin = 'medium', f'the default, {budget} is absent'
    print(f"Agents: {' and '.join(NAMES[c] for c in budgeted)} read the {level} budget's renderings ({origin}).")

memory = [c for c in CLIENTS if 'memory' in pairs[c]]
trust_needed = False
dormant = []
if memory:
    print('Memory hooks:')
    try:
        spec = importlib.util.spec_from_file_location('register', kit / 'memory/register.py')
        register = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(register)
        states = register.state()
    except (OSError, ImportError, RuntimeError, ValueError, AttributeError) as error:
        states = None
        print(f'  unknown: registration could not be read ({error}); run {maintenance("recall", "status")}')
    for client in memory if states is not None else []:
        info = states.get(client, {})
        todo = info.get('todo', [])
        codex = client == 'codex' and info.get('enabled', False)
        if not info.get('enabled', False):
            status = 'hooks dormant (on-demand skills/commands active)'
            if client in run:
                dormant.append(client)
        elif codex and any(item.startswith("trust the kit's hook definitions") for item in todo):
            status = 'hooks registered (trust in Codex /hooks to run)'
            trust_needed = client in run
        elif codex and any(item.startswith('Codex has the trusted hook') for item in todo):
            status = 'hooks registered (re-enable in Codex /hooks to run)'
            trust_needed = client in run
        elif codex and 'trust present, current definition match not verified' in todo:
            status = 'hooks registered (trust entries present; check Codex /hooks if definitions changed)'
            trust_needed = client in run
        elif codex and any(item.startswith("Codex's trust record cannot be read") for item in todo):
            status = 'hooks registered (this Python cannot read their trust; check it in Codex /hooks)'
            trust_needed = client in run
        else:
            status = 'hooks active'
        print(f'  {client}: {status}')
    if dormant:
        print(f'  To turn the hooks on: {maintenance("recall", "on", *dormant)}')
        if 'codex' in dormant:
            print('  After turning on Codex hooks, trust them in Codex with /hooks.')

trust_features = ['memory'] if trust_needed else []
hook_features = (
    ('scope-guard', 'Scope guard',
     lambda c: scope_guard_register.opencode_enabled() if c == 'opencode' else scope_guard_register.json_enabled(c),
     {'claude': '/scope-guard on', 'codex': 'the scope-guard skill', 'opencode': '/scope-guard on'}),
    ('verification-warnings', 'Verification warnings', verification_warnings_register.enabled,
     {'claude': '/verification-warnings', 'codex': 'the verification-warnings skill', 'opencode': '/verification-warnings'}),
)
for feature, label, enabled, forms in hook_features:
    states = []
    for client in having(feature):
        try:
            if enabled(client):
                state = 'registered (trust unverified)' if client == 'codex' else 'registered'
                if client == 'codex':
                    trust_features.append(label.lower())
            else:
                state = f'dormant (use {forms[client]})'
        except (OSError, RuntimeError, ValueError) as error:
            state = f'unknown ({error})'
        states.append(f'{NAMES[client]}: {state}')
    if states:
        print(f'{label}: ' + '; '.join(states))

print('Next:')
steps = []
if facts['issues']:
    steps.append(f'Required: run {maintenance("status")} and resolve the items above.')
if run:
    steps.append(f'Restart open {names(run)} sessions to load the changes.')
if trust_features:
    steps.append(f'Required for Codex {", ".join(trust_features)} hooks: open Codex, run /hooks, and trust or re-enable the PA²S hooks.')
if having('doc-harness'):
    skill = ' (or $pa2s-tutorial in Codex)' if 'codex' in having('doc-harness') else ''
    steps.append(f'Tutorial: in your client, say "I want to do a pa2s tutorial"{skill}.')
for number, step in enumerate(steps, 1):
    print(f'  {number}. {step}')

optional = []
docs = having('doc-harness')
if docs:
    forms = []
    others = [c for c in docs if c != 'codex']
    if others:
        forms.append(f'/doc-create ({names(others)})')
    if 'codex' in docs:
        forms.append('$doc-create (Codex)')
    optional.append(f"Project docs, inside a repository: {' or '.join(forms)}.")
    if any(c in docs for c in ('claude', 'codex', 'opencode')):
        optional.append('Automatic av: owned registrations are retired when management assets are trusted; foreign registrations are preserved.')
handoff = {'claude': '/ai-new, /clear, /ai-resume', 'codex': '$ai-new, /new, $ai-resume',
           'opencode': '/ai-new, new session, /ai-resume', 'agy': '/ai-new, new session, /ai-resume'}
if having('memory'):
    optional.append('Hand-off: ' + '; '.join(f'{NAMES[c]}: {handoff[c]}' for c in having('memory')) + '.')
if having('router'):
    optional.append('Router (dormant until enabled): /router on, then restart and switch to Haiku.')
if having('reread'):
    forms = {'claude': '/sc <question> or /sc on', 'codex': 'the $sc skill', 'opencode': '/sc <question>'}
    optional.append('Re-read pass: ' + '; '.join(f'{NAMES[c]}: {forms[c]}' for c in having('reread')) + '.')
if having('supervision'):
    optional.append('Supervision (dormant by default): no goal service was activated by installation; invoke the '
                    'supervisor skill to set up and activate it. Protected goals need separate root goal_setup.py provisioning.')
if having('shortcuts'):
    forms = {'claude': '/nr and /av', 'codex': 'ask for the nr or av skill', 'opencode': '/nr and /av'}
    optional.append('Shortcuts: ' + '; '.join(f'{NAMES[c]}: {forms[c]}' for c in having('shortcuts')) + '.')
if having('board'):
    optional.append(f'Shared board: ask your agent to use the board skill, or run {maintenance("board", "--help")}.')
if 'dashboard' in facts['global_features']:
    guide = 'Ask your coding agent to open it. ' if any('dashboard' in pairs[c] for c in installed) else ''
    optional.append(f'Dashboard: {guide}Check {maintenance("dashboard", "status")}. '
                    f'For first sign-in, run {maintenance("dashboard", "start")} in your own ordinary terminal (127.0.0.1 only).')
if optional:
    print('Optional:')
    for line in optional:
        print(f'  - {line}')

if not entry or not unchanged(launcher, entry):
    print(f'Maintenance launcher unavailable: resolve the occupied or missing path {launcher}, then reinstall.')
elif not launcher_ready:
    _, reason = alias_destination(home, kit, entries)
    if not reason:
        reason = ('an earlier PATH command shadows the launcher' if on_path else 'no suitable durable PATH entry')
    print(f'Maintenance launcher: {reason}. Put a user-owned ~/.local/bin on PATH, resolve conflicts and reinstall for the short command.')
print('Help: ' + maintenance('help'))
uninstall = os.environ.get('PA2S_SUMMARY_UNINSTALL') or f'./uninstall.sh from the kit checkout (install log: {kit / "installed.tsv"})'
print(f'Uninstall: {uninstall}')
SUMMARY
}

if $SUMMARY; then
  summary_clients=""
  if [[ -n "$ENVIRONMENT" ]]; then
    select_requested_clients
    summary_clients="$(selected_clients)"
    summary_clients="${summary_clients# }"
  fi
  print_summary "${summary_clients// /,}"
  exit
fi

# A preview lists everything; so does --verbose.
if $DRY_RUN && { ! $OWNED_UPDATE || [[ "${PA2S_PREVIEW:-0}" == 1 ]]; }; then VERBOSE=true; fi
if $DRY_RUN || $PATH_INVENTORY; then export PYTHONDONTWRITEBYTECODE=1; fi
if [[ -n "${EXPLICIT_RETIRE[0]:-}" ]] && ! $OWNED_UPDATE; then
  echo "--retire-asset requires --owned-update." >&2; exit 1
fi
if $OWNED_UPDATE && [[ "$MODE" != copy || "$ON_EXIST" != backup ]]; then
  echo "Owned update requires copy mode and backup ownership checks." >&2; exit 1
fi

is_tty() { [[ -t 0 && -t 1 ]]; }

# Fail loudly rather than hang when piped/CI with missing choices.
need_tty_or_flag() {
  if ! is_tty; then
    echo "Non-interactive (no TTY): provide $1 as a flag." >&2
    exit 2
  fi
}

ask_yn() { # $1=prompt $2=default(y/n)
  local ans def="$2"
  if ! is_tty; then [[ "$def" == y ]]; return; fi
  read -r -p "$1 [$( [[ $def == y ]] && echo 'Y/n' || echo 'y/N' )] " ans || true
  ans="${ans:-$def}"; [[ "$ans" =~ ^[Yy] ]]
}

ask_choice() { # $1=prompt $2=default $3..=options ; echoes the chosen value
  local prompt="$1" def="$2"; shift 2; local opts=("$@") ans
  if ! is_tty; then echo "$def"; return; fi
  read -r -p "$prompt ($(IFS=/; echo "${opts[*]}")) [$def] " ans || true
  ans="${ans:-$def}"
  local o; for o in "${opts[@]}"; do [[ "$ans" == "$o" ]] && { echo "$o"; return; }; done
  echo "$def"
}

# ── Detect environments already present ────────────────────────────────────
# Shown with --verbose, and as context for the prompts that follow.
if $VERBOSE || [[ -z "$ENVIRONMENT" ]]; then
  echo "PA²S installer"
  echo "  kit:         $SCRIPT_DIR"
  echo -n "  Claude Code: "; [[ -d "$CC_DIR" ]] && echo "found ($CC_DIR)" || echo "not found"
  echo -n "  OpenCode:    "; [[ -d "$OC_DIR" ]] && echo "found ($OC_DIR)" || echo "not found"
  echo -n "  Codex:       "; [[ -d "$HOME/.codex" || -d "$CODEX_SKILLS_DIR" ]] && echo "found ($CODEX_SKILLS_DIR)" || echo "not found"
  echo -n "  Antigravity: "; [[ -d "$HOME/.gemini/antigravity-cli" || -d "$AGY_CONFIG_DIR" ]] && echo "found ($AGY_CONFIG_DIR)" || echo "not found"
  echo
fi

# ── Resolve environment(s) ─────────────────────────────────────────────────
if [[ -n "$ENVIRONMENT" ]]; then
  select_requested_clients
else
  need_tty_or_flag "--environment"
  ask_yn "Install for Claude Code?"     "$([[ -d $CC_DIR ]] && echo y || echo n)" && WANT_CC=true
  ask_yn "Install for Codex?"           "$([[ -d $HOME/.codex || -d $CODEX_SKILLS_DIR ]] && echo y || echo n)" && WANT_CODEX=true
  ask_yn "Install for OpenCode?"        "$([[ -d $OC_DIR ]] && echo y || echo n)" && WANT_OC=true
  ask_yn "Install for Antigravity CLI?" "$([[ -d $HOME/.gemini/antigravity-cli || -d $AGY_CONFIG_DIR ]] && echo y || echo n)" && WANT_AGY=true
fi
$WANT_CC || $WANT_CODEX || $WANT_OC || $WANT_AGY || { echo "Nothing selected. Exiting." >&2; exit 1; }

# ── Resolve features (offer OC-only content only if OpenCode is selected) ───
want_feature() { [[ ",$FEATURES," == *",$1,"* || "$FEATURES" == all ]]; }
DO_DOC=false ; DO_ORCH=false ; DO_WORKERS=false ; DO_MIGRATE=false ; DO_ROUTER=false ; DO_SCOPE=false ; DO_SHORTCUTS=false ; DO_REREAD=false ; DO_WARNINGS=false ; DO_SUPERVISION=false ; DO_MEMORY=false ; DO_BOARD=false ; DO_DASHBOARD=false
if [[ -n "$FEATURES" ]]; then
  want_feature doc-harness  && DO_DOC=true
  want_feature orchestration && DO_ORCH=true
  want_feature workers       && DO_WORKERS=true
  want_feature migrate       && DO_MIGRATE=true
  want_feature router       && DO_ROUTER=true
  want_feature scope-guard  && DO_SCOPE=true
  want_feature shortcuts    && DO_SHORTCUTS=true
  want_feature reread       && DO_REREAD=true
  want_feature verification-warnings && DO_WARNINGS=true
  want_feature supervision && DO_SUPERVISION=true
  want_feature memory       && DO_MEMORY=true
  want_feature board        && DO_BOARD=true
  want_feature dashboard    && DO_DASHBOARD=true
else
  need_tty_or_flag "--features"
  ask_yn "Install doc-harness (doc-create/start/end + doc-check + doc-critic)? [GLOBAL, cross-tool]" y && DO_DOC=true
  if $WANT_OC; then
    ask_yn "Install orchestration (orchestrator + build/plan/reviewer)? [OpenCode only]" n && DO_ORCH=true
    ask_yn "Install the role agents ($OC_ROLES)? [OpenCode only]" n && DO_WORKERS=true
    ask_yn "Install migrate-from-cc (skill + /migrate-check)? [OpenCode only]" n && DO_MIGRATE=true
  fi
  if $WANT_CC; then
    ask_yn "Install the opt-in model router (Haiku session as classifier + the role agents)? [Claude Code only, dormant until /router on]" n && DO_ROUTER=true
  fi
  ask_yn "Install the re-read pass (Claude Stop hook; OpenCode /sc; Codex \$sc skill)? [GLOBAL, cross-tool]" n && DO_REREAD=true
  ask_yn "Install scope guard (dormant unless activated separately)? [GLOBAL, cross-tool]" n && DO_SCOPE=true
  ask_yn "Install verification warnings (dormant, advisory only)?" n && DO_WARNINGS=true
  if $WANT_CODEX || $WANT_CC; then
    ask_yn "Install persistent supervision (dormant until supervisor activation)? [Claude Code + Codex]" n && DO_SUPERVISION=true
  fi
  ask_yn "Install memory (recall across sessions and clients; dormant until recall on)? [GLOBAL, cross-tool]" n && DO_MEMORY=true
  ask_yn "Install shared local board (client-agnostic messages/claims/holds/vetoes/questions)? [GLOBAL, cross-tool]" n && DO_BOARD=true
  ask_yn "Install local PA²S dashboard (127.0.0.1 HTTP view + live launcher; dormant until start)? [GLOBAL]" n && DO_DASHBOARD=true
  ask_yn "Install shortcuts (nr, av — on-demand instruction overrides; typed commands on Claude Code/OpenCode, a model-invoked skill on Codex)? [GLOBAL, cross-tool]" n && DO_SHORTCUTS=true
fi
# OC-only features are meaningless without OpenCode selected.
if ! $WANT_OC && { $DO_ORCH || $DO_WORKERS || $DO_MIGRATE; }; then
  echo "orchestration/workers/migrate are OpenCode-only; ignoring them (OpenCode not selected)." >&2
  DO_ORCH=false ; DO_WORKERS=false ; DO_MIGRATE=false
fi
# router is Claude Code-only.
if ! $WANT_CC && $DO_ROUTER; then
  echo "router is Claude Code-only; ignoring it (Claude Code not selected)." >&2
  DO_ROUTER=false
fi
if ! $WANT_CODEX && ! $WANT_CC && $DO_SUPERVISION; then
  echo "supervision requires Claude Code or Codex; ignoring it (neither selected)." >&2
  DO_SUPERVISION=false
fi
if $WANT_AGY && ! $WANT_CC && ! $WANT_CODEX && ! $WANT_OC; then
  if $DO_REREAD; then
    echo "reread is not supported on Antigravity CLI; skipping reread for agy." >&2
    DO_REREAD=false
  fi
  if $DO_SCOPE; then
    echo "scope-guard is not supported on Antigravity CLI; skipping scope-guard for agy." >&2
    DO_SCOPE=false
  fi
  if $DO_WARNINGS; then
    echo "verification-warnings is not supported on Antigravity CLI; skipping verification-warnings for agy." >&2
    DO_WARNINGS=false
  fi
  if $DO_SHORTCUTS; then
    echo "shortcuts is not supported on Antigravity CLI; skipping shortcuts for agy." >&2
    DO_SHORTCUTS=false
  fi
fi
# Scope-guard activation is always a separate opt-in. `--yes` only skips the
# final installer confirmation and never enables a hook by itself.
ACTIVATE_CC=false ; ACTIVATE_CODEX=false ; ACTIVATE_OC=false
activate_requested() { [[ ",$ACTIVATE_SCOPE," == *",$1,"* || "$ACTIVATE_SCOPE" == all ]]; }
if $DO_SCOPE; then
  if [[ -n "$ACTIVATE_SCOPE" ]]; then
    IFS=',' read -r -a requested_scope_runtimes <<< "$ACTIVATE_SCOPE"
    for runtime in "${requested_scope_runtimes[@]}"; do
      case "$runtime" in claude|codex|opencode|all) ;; *) echo "--activate-scope-guard must be claude,codex,opencode or all" >&2; exit 1 ;; esac
    done
    if [[ "$ACTIVATE_SCOPE" == all ]]; then
      ACTIVATE_CC=$WANT_CC ; ACTIVATE_CODEX=$WANT_CODEX ; ACTIVATE_OC=$WANT_OC
    else
      activate_requested claude   && ACTIVATE_CC=true
      activate_requested codex    && ACTIVATE_CODEX=true
      activate_requested opencode && ACTIVATE_OC=true
    fi
  elif is_tty; then
    $WANT_CC && ask_yn "Activate scope guard for claude now (it adds a hook)?" n && ACTIVATE_CC=true
    $WANT_CODEX && ask_yn "Activate scope guard for codex now (it adds a hook)?" n && ACTIVATE_CODEX=true
    $WANT_OC && ask_yn "Activate scope guard for opencode now (it adds a hook)?" n && ACTIVATE_OC=true
  fi
else
  [[ -z "$ACTIVATE_SCOPE" ]] || { echo "--activate-scope-guard requires --features scope-guard (or all)" >&2; exit 1; }
fi
$ACTIVATE_CC && ! $WANT_CC && { echo "cannot activate scope guard for unselected runtime: claude" >&2; exit 1; }
$ACTIVATE_CODEX && ! $WANT_CODEX && { echo "cannot activate scope guard for unselected runtime: codex" >&2; exit 1; }
$ACTIVATE_OC && ! $WANT_OC && { echo "cannot activate scope guard for unselected runtime: opencode" >&2; exit 1; }
$WANT_CC || ACTIVATE_CC=false
$WANT_CODEX || ACTIVATE_CODEX=false
$WANT_OC || ACTIVATE_OC=false

WARNING_RUNTIMES=()
if [[ -n "$ACTIVATE_WARNINGS" ]]; then
  $DO_WARNINGS || { echo "--activate-verification-warnings requires feature verification-warnings" >&2; exit 1; }
  IFS=',' read -r -a warning_requested <<< "$ACTIVATE_WARNINGS"
  for runtime in "${warning_requested[@]}"; do
    case "$runtime" in
      all)
        if $WANT_CC; then WARNING_RUNTIMES+=(claude); fi
        if $WANT_CODEX; then WARNING_RUNTIMES+=(codex); fi
        if $WANT_OC; then WARNING_RUNTIMES+=(opencode); fi ;;
      claude) $WANT_CC || exit 1; WARNING_RUNTIMES+=(claude) ;;
      codex) $WANT_CODEX || exit 1; WARNING_RUNTIMES+=(codex) ;;
      opencode) $WANT_OC || exit 1; WARNING_RUNTIMES+=(opencode) ;;
      *) echo "Invalid verification warning runtime: $runtime" >&2; exit 1 ;;
    esac
  done
fi

# ── Mode + existing-file policy ────────────────────────────────────────────
[[ -n "$MODE" ]]     || { need_tty_or_flag "--mode";     MODE="$(ask_choice 'Symlink or copy? (symlink = edit kit = edit config)' symlink symlink copy)"; }
[[ -n "$ON_EXIST" ]] || { need_tty_or_flag "--on-exist"; ON_EXIST="$(ask_choice 'If a file already exists?' skip skip overwrite backup)"; }
case "$MODE" in symlink|copy) ;; *) echo "--mode must be symlink|copy" >&2; exit 1 ;; esac
case "$ON_EXIST" in skip|overwrite|backup) ;; *) echo "--on-exist must be skip|overwrite|backup" >&2; exit 1 ;; esac

MIGRATION_NEEDED=false
MIGRATION_RECOVERY=false
MIGRATION_SCRIPT="$SCRIPT_DIR/shared/scripts/path-migrate.py"
if ! $PATH_INVENTORY; then
  legacy_config="$HOME/.config/mrcall-ai-kit"
  legacy_state="${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit"
  legacy_data="${XDG_DATA_HOME:-$HOME/.local/share}/mrcall-ai-kit"
  journal="$HOME/.config/.pa2s-migration"
  for candidate in "$legacy_config" "$legacy_state" "$legacy_data" "$journal"; do
    if [[ -e "$candidate" || -L "$candidate" ]]; then MIGRATION_NEEDED=true; break; fi
  done
  if $MIGRATION_NEEDED; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$MIGRATION_SCRIPT" inspect --mode "$MODE"
    if [[ -e "$journal" || -L "$journal" ]]; then MIGRATION_RECOVERY=true; fi
    if [[ -f "$legacy_config/installed.tsv" ]]; then MANIFEST="$legacy_config/installed.tsv"; BUDGET_FILE="$legacy_config/budget"; fi
  fi
fi

continue_after_migration() {
  local clients="" features="" item feature
  $WANT_CC && clients="${clients:+$clients,}claude"
  $WANT_CODEX && clients="${clients:+$clients,}codex"
  $WANT_OC && clients="${clients:+$clients,}opencode"
  $WANT_AGY && clients="${clients:+$clients,}agy"
  $DO_DOC && features="${features:+$features,}doc-harness"
  $DO_ORCH && features="${features:+$features,}orchestration"
  $DO_WORKERS && features="${features:+$features,}workers"
  $DO_MIGRATE && features="${features:+$features,}migrate"
  $DO_ROUTER && features="${features:+$features,}router"
  $DO_SCOPE && features="${features:+$features,}scope-guard"
  $DO_WARNINGS && features="${features:+$features,}verification-warnings"
  $DO_REREAD && features="${features:+$features,}reread"
  $DO_SHORTCUTS && features="${features:+$features,}shortcuts"
  $DO_SUPERVISION && features="${features:+$features,}supervision"
  $DO_MEMORY && features="${features:+$features,}memory"
  $DO_BOARD && features="${features:+$features,}board"
  $DO_DASHBOARD && features="${features:+$features,}dashboard"
  local scope="" warnings=""
  $ACTIVATE_CC && scope="${scope:+$scope,}claude"
  $ACTIVATE_CODEX && scope="${scope:+$scope,}codex"
  $ACTIVATE_OC && scope="${scope:+$scope,}opencode"
  for item in ${WARNING_RUNTIMES[@]+"${WARNING_RUNTIMES[@]}"}; do warnings="${warnings:+$warnings,}$item"; done
  [[ -n "$features" ]] || { echo "Nothing to install. Exiting." >&2; exit 1; }
  PYTHONDONTWRITEBYTECODE=1 python3 "$MIGRATION_SCRIPT" apply --mode "$MODE"
  local args=(--environment "$clients" --features "$features" --mode "$MODE" --on-exist "$ON_EXIST" --yes)
  [[ -z "$scope" ]] || args+=(--activate-scope-guard "$scope")
  [[ -z "$warnings" ]] || args+=(--activate-verification-warnings "$warnings")
  if $VERBOSE; then args+=(--verbose); fi
  # The root migration has already fenced old writers and restarted retained
  # services with current assets. Do not refuse those newly published processes
  # when the selected-feature install resumes.
  PA2S_MIGRATION_PUBLISHED=1 exec bash "$SCRIPT_DIR/install.sh" "${args[@]}"
}

if $MIGRATION_RECOVERY; then
  if $DRY_RUN; then echo "Dry-run leaves the pending migration journal untouched."; exit 0; fi
  if ! $ASSUME_YES; then ask_yn "Recover and retry the pending directory migration?" n || { echo "Aborted."; exit 0; }; fi
  continue_after_migration
fi

# ── Budget: which rendering of each agent the runtimes read ────────────────
# Checked where an agent is planned, so a run that places no agent does not
# depend on it.
BUDGET=medium ; BUDGET_FROM="the default, $BUDGET_FILE is absent"
if $PATH_INVENTORY; then
  BUDGET="${PA2S_INVENTORY_BUDGET:-medium}"
elif [[ -f "$BUDGET_FILE" ]]; then
  BUDGET="$(tr -d '[:space:]' < "$BUDGET_FILE")" ; BUDGET_FROM="$BUDGET_FILE"
fi

item_digest() {
  PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/shared/scripts/install_inventory.py" digest --source "$1"
}

unchanged_installed_item() { # Only execute/update assets the manifest still owns.
  [[ -f "$MANIFEST" ]] || return 1
  if $OWNED_UPDATE || [[ "$1" == "$KIT_GLOBAL/pa2s" ]]; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/shared/scripts/install_inventory.py" owns --kit "$(dirname "$MANIFEST")" --source "$1"
    return
  fi
  local entry mode source recorded_hash
  entry="$(D="$1" awk -F'\t' '$3 == ENVIRON["D"] { m=$2; s=$4; h=$6 } END { print m "\t" s "\t" h }' "$MANIFEST")"
  IFS=$'\t' read -r mode source recorded_hash <<< "$entry"
  case "$mode" in
    symlink) [[ -L "$1" && "$(readlink "$1")" == "$source" ]] ;;
    copy) [[ -e "$1" && ! -L "$1" && -n "$recorded_hash" && "$(item_digest "$1")" == "$recorded_hash" ]] ;;
    *) return 1 ;;
  esac
}

verify_installed_source() { # $1=checkout source $2=installed destination (fail preflight under skip on foreign file)
  local src="$1" dst="$2"
  [[ -e "$dst" || -L "$dst" ]] || return 0
  if [[ -L "$dst" ]]; then
    [[ "$(readlink "$dst")" == "$src" ]] && return 0
  elif [[ -f "$dst" ]]; then
    cmp -s "$src" "$dst" && return 0
    unchanged_installed_item "$dst" && return 0
  fi
  return 1
}

# ── Build the plan: arrays of "src|dst" ────────────────────────────────────
PLAN_SRC=() ; PLAN_DST=() ; AGENTS_PLANNED=false
add_dir() { # $1=src dir  $2=dst dir  — one entry per top-level item
  local src="$1" dst="$2" entry name
  [[ -d "$src" ]] || return 0
  for entry in "$src"/*; do
    [[ -e "$entry" ]] || continue
    name="$(basename "$entry")"
    PLAN_SRC+=("$entry"); PLAN_DST+=("$dst/$name")
  done
}
add_one() { # $1=source item $2=destination — required sources fail before writes
  [[ -e "$1" ]] || { echo "Missing install source: $1" >&2; exit 1; }
  PLAN_SRC+=("$1"); PLAN_DST+=("$2")
}
add_agent() { # $1=runtime (claude|opencode) $2=agent name $3=the runtime's agents directory
  # The runtime reads the rendering for this machine's budget. Every budget's
  # rendering goes beside the kit, where a budget switch finds it without the
  # checkout.
  local b
  [[ " $BUDGETS " == *" $BUDGET "* ]] \
    || { echo "$BUDGET_FILE says '$BUDGET'; a budget is one of: $BUDGETS" >&2; exit 1; }
  add_one "$SCRIPT_DIR/$1/agents/$BUDGET/$2.md" "$3/$2.md"
  for b in $BUDGETS; do add_one "$SCRIPT_DIR/$1/agents/$b/$2.md" "$AGENT_HOME/$1/$b/$2.md"; done
  AGENTS_PLANNED=true
}

if $DO_DOC; then
  # doc-check.py → kit-global, once (the commands call it from here)
  add_one "$SCRIPT_DIR/shared/scripts/doc-check.py" "$KIT_GLOBAL/doc-check.py"
  add_one "$SCRIPT_DIR/shared/scripts/doc-evidence.py" "$KIT_GLOBAL/doc-evidence.py"
  add_one "$SCRIPT_DIR/shared/scripts/doc-keywords.py" "$KIT_GLOBAL/doc-keywords.py"
  add_one "$SCRIPT_DIR/shared/scripts/doc-compat.py" "$KIT_GLOBAL/doc-compat.py"
  add_one "$SCRIPT_DIR/shared/scripts/doc-migrate.py" "$KIT_GLOBAL/doc-migrate.py"
  add_one "$SCRIPT_DIR/shared/scripts/skill-path.py" "$KIT_GLOBAL/skill-path.py"
  add_one "$SCRIPT_DIR/shared/templates/AGENTS.block.md" "$KIT_GLOBAL/AGENTS.block.md"
  for legacy_asset in legacy/manifest.json legacy/codex-agents.block.md legacy/v6/CLAUDE.md legacy/v7/CLAUDE.md legacy/v8/CLAUDE.md legacy/v8/CLAUDE.initial.md legacy/v8/CLAUDE.review.md; do
    [[ -f "$SCRIPT_DIR/shared/templates/$legacy_asset" ]] || { echo "Missing install source: $SCRIPT_DIR/shared/templates/$legacy_asset" >&2; exit 1; }
  done
  add_one "$SCRIPT_DIR/shared/templates/legacy" "$KIT_GLOBAL/legacy"
  # doc-end reads these two only when a release is due or an oversized document needs a verdict.
  add_one "$SCRIPT_DIR/shared/doc-end/release.md" "$KIT_GLOBAL/doc-end/release.md"
  add_one "$SCRIPT_DIR/shared/doc-end/oversized.md" "$KIT_GLOBAL/doc-end/oversized.md"
  # ai-help emits its own listing from here rather than inline in the command:
  # Claude Code delimits an injected shell block with backticks, and the script
  # needs backticks of its own to format a model column.
  add_one "$SCRIPT_DIR/shared/scripts/ai-help.sh" "$KIT_GLOBAL/ai-help.sh"
  # ai-tutorial does the same, and its prose ships beside it: the script prints
  # only the sections whose capability is installed, so the source has to travel
  # with it rather than be read out of a checkout that may not be there.
  add_one "$SCRIPT_DIR/shared/scripts/ai-tutorial.sh" "$KIT_GLOBAL/ai-tutorial.sh"
  add_one "$SCRIPT_DIR/shared/tutorial.md" "$KIT_GLOBAL/tutorial.md"
  # /ai-budget switches the installed agents between the renderings installed
  # beside the kit, so it needs neither the checkout nor a network.
  add_one "$SCRIPT_DIR/shared/scripts/ai-budget.py" "$KIT_GLOBAL/ai-budget.py"
  add_one "$SCRIPT_DIR/shared/scripts/resolve-models.py" "$KIT_GLOBAL/resolve-models.py"
  add_one "$SCRIPT_DIR/shared/roles/requirements.json" "$KIT_GLOBAL/requirements.json"
  add_one "$SCRIPT_DIR/shared/roles/agents.json" "$KIT_GLOBAL/agents.json"
  add_one "$SCRIPT_DIR/shared/roles/models.json" "$KIT_GLOBAL/shipped-models.json"
  add_one "$SCRIPT_DIR/shared/scripts/budget_cron.py" "$KIT_GLOBAL/budget_cron.py"
  add_one "$SCRIPT_DIR/shared/supervision/cron_lock.py" "$KIT_GLOBAL/cron_lock.py"
  # The doc-* commands delegate to the role agents, so those agents are part of
  # doc-harness rather than an opt-out: without them the delegation dies.
  if $WANT_CC; then
    add_dir "$SCRIPT_DIR/shared/commands" "$CC_DIR/commands"
    for skill in ai-update-features doc-critic kit-role-rules pa2s-tutorial test-prune; do
      add_one "$SCRIPT_DIR/shared/skills/$skill" "$CC_DIR/skills/$skill"
    done
    for agent in "$SCRIPT_DIR/claude/agents/$BUDGET"/*.md; do add_agent claude "$(basename "$agent" .md)" "$CC_DIR/agents"; done
  fi
  if $WANT_CODEX; then
    for command in doc-create doc-start doc-end; do
      # Codex discovers a symlinked skill directory, but not a real directory
      # containing symlinked SKILL.md/WORKFLOW.md files. Install atomically.
      add_one "$SCRIPT_DIR/codex/skills/$command" "$CODEX_SKILLS_DIR/$command"
    done
    add_one "$SCRIPT_DIR/shared/skills/doc-critic" "$CODEX_SKILLS_DIR/doc-critic"
    add_one "$SCRIPT_DIR/shared/skills/test-prune" "$CODEX_SKILLS_DIR/test-prune"
    add_one "$SCRIPT_DIR/shared/skills/ai-update-features" "$CODEX_SKILLS_DIR/ai-update-features"
    add_one "$SCRIPT_DIR/shared/skills/pa2s-tutorial" "$CODEX_SKILLS_DIR/pa2s-tutorial"
    for agent in "$SCRIPT_DIR/codex/agents"/*.toml; do
      add_one "$agent" "$CODEX_AGENTS_DIR/$(basename "$agent")"
      if [[ "$ON_EXIST" == skip && ( -e "$CODEX_AGENTS_DIR/$(basename "$agent")" || -L "$CODEX_AGENTS_DIR/$(basename "$agent")" ) ]] \
         && ! $PATH_INVENTORY && ! { $MIGRATION_NEEDED && unchanged_installed_item "$CODEX_AGENTS_DIR/$(basename "$agent")"; } \
         && { [[ -L "$CODEX_AGENTS_DIR/$(basename "$agent")" ]] || ! cmp -s "$agent" "$CODEX_AGENTS_DIR/$(basename "$agent")"; }; then
        echo "Codex role conflict: $CODEX_AGENTS_DIR/$(basename "$agent") is symlinked or differs from the kit profile. Use --on-exist backup or overwrite; no files were installed." >&2
        exit 1
      fi
    done
    add_one "$SCRIPT_DIR/codex/scripts/agent-roster.py" "$KIT_GLOBAL/codex-agent-roster.py"
    add_one "$SCRIPT_DIR/codex/AGENTS.block.md" "$KIT_GLOBAL/codex-AGENTS.block.md"
    if ! $PATH_INVENTORY; then python3 "$SCRIPT_DIR/codex/scripts/agent-roster.py" check --home "$HOME"; fi
  fi
  if $WANT_AGY; then
    for command in doc-create doc-start doc-end; do
      add_one "$SCRIPT_DIR/agy/skills/$command" "$AGY_SKILLS_DIR/$command"
    done
    add_one "$SCRIPT_DIR/shared/skills/doc-critic" "$AGY_SKILLS_DIR/doc-critic"
    add_one "$SCRIPT_DIR/shared/skills/test-prune" "$AGY_SKILLS_DIR/test-prune"
    add_one "$SCRIPT_DIR/shared/skills/ai-update-features" "$AGY_SKILLS_DIR/ai-update-features"
    add_one "$SCRIPT_DIR/shared/skills/pa2s-tutorial" "$AGY_SKILLS_DIR/pa2s-tutorial"
    for agent in "$SCRIPT_DIR/agy/agents"/*.md; do
      add_one "$agent" "$AGY_AGENTS_DIR/$(basename "$agent")"
    done
    add_one "$SCRIPT_DIR/codex/scripts/agent-roster.py" "$KIT_GLOBAL/agy-agent-roster.py"
    add_one "$SCRIPT_DIR/agy/AGENTS.block.md" "$KIT_GLOBAL/agy-AGENTS.block.md"
    if [[ "$ON_EXIST" == skip ]]; then
      for pair in \
        "$SCRIPT_DIR/codex/scripts/agent-roster.py|$KIT_GLOBAL/agy-agent-roster.py" \
        "$SCRIPT_DIR/agy/AGENTS.block.md|$KIT_GLOBAL/agy-AGENTS.block.md"; do
        src="${pair%%|*}" ; dst="${pair#*|}"
        if ! verify_installed_source "$src" "$dst"; then
          echo "Antigravity helper conflict: $dst is foreign or modified. Use --on-exist backup or overwrite; no files were installed." >&2
          exit 1
        fi
      done
      if [[ -e "$KIT_GLOBAL/agy-AGENTS.block.sha256" || -L "$KIT_GLOBAL/agy-AGENTS.block.sha256" ]] &&
         { [[ -L "$KIT_GLOBAL/agy-AGENTS.block.sha256" ]] || ! unchanged_installed_item "$KIT_GLOBAL/agy-AGENTS.block.sha256"; }; then
        echo "Antigravity helper conflict: $KIT_GLOBAL/agy-AGENTS.block.sha256 is foreign or modified. Use --on-exist backup or overwrite; no files were installed." >&2
        exit 1
      fi
    fi
    if ! $PATH_INVENTORY; then python3 "$SCRIPT_DIR/codex/scripts/agent-roster.py" check --home "$HOME" --target .gemini/config/AGENTS.md --marker agy-agents; fi
  fi
  if $WANT_OC; then
    add_dir "$SCRIPT_DIR/shared/commands" "$OC_DIR/commands"
    for skill in ai-update-features doc-critic kit-role-rules pa2s-tutorial test-prune; do
      add_one "$SCRIPT_DIR/shared/skills/$skill" "$OC_DIR/skills/$skill"
    done
  fi
  add_one "$SCRIPT_DIR/shared/scripts/auto_av.py" "$KIT_GLOBAL/auto-av/auto_av.py"
  add_one "$SCRIPT_DIR/shared/scripts/completion_check.py" "$KIT_GLOBAL/auto-av/retired_completion.py"
  add_one "$SCRIPT_DIR/shared/shortcuts/av.md" "$KIT_GLOBAL/auto-av/av.md"
  add_one "$SCRIPT_DIR/shared/shortcuts/selector.md" "$KIT_GLOBAL/auto-av/selector.md"
  if $WANT_OC; then
    if ! $DO_WORKERS; then
      add_agent opencode verify "$OC_DIR/agents"
      add_agent opencode debugger "$OC_DIR/agents"
    fi
  fi
fi
if $DO_ROUTER; then
  # Claude Code-only (gated above); dormant until `/router on` creates the flag.
  add_one "$SCRIPT_DIR/claude/scripts/router-hook.py" "$KIT_GLOBAL/router-hook.py"
  # Only the router's own command. claude/commands also holds the commands of
  # the reread and scope-guard features, and each of those is installed by its
  # own feature: /sc registers a hook script only `--features reread` ships.
  add_one "$SCRIPT_DIR/claude/commands/router.md" "$CC_DIR/commands/router.md"
  # The role agents the router delegates to ride with doc-harness's
  # claude/agents/<budget> sweep when both are selected; add them alone only when
  # doc-harness was skipped. Their rules arrive through the preloaded
  # kit-role-rules skill, so that ships with them — without doc-harness nothing
  # else installs shared/skills.
  if ! $DO_DOC; then
    for r in $CC_ROLES; do add_agent claude "$r" "$CC_DIR/agents"; done
    add_one "$SCRIPT_DIR/shared/skills/kit-role-rules" "$CC_DIR/skills/kit-role-rules"
  fi
fi
if $DO_REREAD; then
  # Shared checklist and in-turn procedure belong to this feature, not to the
  # doc-harness directory sweep. Add each shared destination exactly once.
  add_one "$SCRIPT_DIR/shared/roles/reread-checklist.md" "$KIT_GLOBAL/reread-checklist.md"
  if $WANT_OC || $WANT_CODEX; then
    add_one "$SCRIPT_DIR/shared/shortcuts/sc-core.md" "$KIT_GLOBAL/sc-core.md"
  fi
  if $WANT_CC; then
    add_one "$SCRIPT_DIR/claude/scripts/reread-hook.py" "$KIT_GLOBAL/reread-hook.py"
    add_one "$SCRIPT_DIR/claude/commands/sc.md" "$CC_DIR/commands/sc.md"
  fi
  $WANT_OC && add_one "$SCRIPT_DIR/opencode/commands/sc.md" "$OC_DIR/commands/sc.md"
  $WANT_CODEX && add_one "$SCRIPT_DIR/codex/skills/sc" "$CODEX_SKILLS_DIR/sc"
fi
if $DO_WARNINGS; then
  add_one "$SCRIPT_DIR/shared/scripts/verification_warnings.py" "$KIT_GLOBAL/verification-warnings/verification_warnings.py"
  add_one "$SCRIPT_DIR/shared/scripts/verification_warnings_register.py" "$KIT_GLOBAL/verification-warnings/register.py"
  if ! $DO_DOC; then
    add_one "$SCRIPT_DIR/shared/scripts/doc-check.py" "$KIT_GLOBAL/doc-check.py"
    add_one "$SCRIPT_DIR/shared/scripts/doc-evidence.py" "$KIT_GLOBAL/doc-evidence.py"
    add_one "$SCRIPT_DIR/shared/scripts/skill-path.py" "$KIT_GLOBAL/skill-path.py"
    add_one "$SCRIPT_DIR/shared/templates/AGENTS.block.md" "$KIT_GLOBAL/AGENTS.block.md"
  fi
  if $WANT_CC; then
    add_one "$SCRIPT_DIR/claude/scripts/verification-warnings-hook.py" "$KIT_GLOBAL/verification-warnings/claude/verification-warnings.py"
    add_one "$SCRIPT_DIR/claude/commands/verification-warnings.md" "$CC_DIR/commands/verification-warnings.md"
    add_one "$SCRIPT_DIR/claude/scripts/lead-reminder-hook.py" "$KIT_GLOBAL/verification-warnings/claude/lead-reminder.py"
    add_one "$SCRIPT_DIR/claude/commands/lead-reminder.md" "$CC_DIR/commands/lead-reminder.md"
  fi
  if $WANT_CODEX; then
    add_one "$SCRIPT_DIR/codex/scripts/verification-warnings-hook.py" "$KIT_GLOBAL/verification-warnings/codex/verification-warnings.py"
    add_one "$SCRIPT_DIR/codex/skills/verification-warnings" "$CODEX_SKILLS_DIR/verification-warnings"
  fi
  if $WANT_OC; then
    add_one "$SCRIPT_DIR/opencode/plugins/verification-warnings.ts" "$KIT_GLOBAL/verification-warnings/opencode/verification-warnings.ts"
    add_one "$SCRIPT_DIR/opencode/commands/verification-warnings.md" "$OC_DIR/commands/verification-warnings.md"
  fi
else
  # Where an older version registered this feature's hook, repair_hooks.py corrects it below. The older register
  # script could not switch the corrected hook off, so the current one comes along, and nothing else of the feature.
  for runtime in claude codex; do
    if [[ $runtime == claude ]]; then $WANT_CC || continue; else $WANT_CODEX || continue; fi
    # A settings file that cannot be read is reported when the hooks are corrected.
    if python3 "$SCRIPT_DIR/shared/scripts/repair_hooks.py" "$runtime" --has-older-warnings 2>/dev/null; then
      add_one "$SCRIPT_DIR/shared/scripts/verification_warnings_register.py" "$KIT_GLOBAL/verification-warnings/register.py"
      break
    fi
  done
fi
if $DO_SUPERVISION; then
  for asset in __init__.py __main__.py cli.py store.py scheduler.py cron.py cron_lock.py harness.py control.py runtime.py ledger.py observe.py authority.py review.py requirements.txt POLICY.md COMMANDS.md goal_acceptance.py goal_child.py goal_client.py goal_driver.py goal_native.py goal_service.py goal_setup.py goal_store.py goal.service; do
    add_one "$SCRIPT_DIR/shared/supervision/$asset" "$KIT_GLOBAL/supervision/$asset"
  done
  add_one "$SCRIPT_DIR/codex/supervision/transport.py" "$KIT_GLOBAL/supervision/codex_transport.py"
  add_one "$SCRIPT_DIR/claude/supervision/transport.py" "$KIT_GLOBAL/supervision/claude_transport.py"
  # Both transports import the shared scanner; memory's recall entry point
  # needs the same sibling file, so install it once regardless of which of
  # the two features is selected (guarded below to avoid a duplicate entry).
  if ! $DO_MEMORY; then
    add_one "$SCRIPT_DIR/shared/session_scan.py" "$KIT_GLOBAL/session_scan.py"
  fi
  $WANT_CODEX && add_one "$SCRIPT_DIR/codex/skills/supervisor" "$CODEX_SKILLS_DIR/supervisor"
  $WANT_CC && add_one "$SCRIPT_DIR/claude/skills/supervisor" "$CC_DIR/skills/supervisor"
  if ! $DO_WARNINGS; then
    add_one "$SCRIPT_DIR/shared/scripts/verification_warnings.py" "$KIT_GLOBAL/verification-warnings/verification_warnings.py"
  fi
  if ! $DO_DOC && ! $DO_WARNINGS; then
    add_one "$SCRIPT_DIR/shared/scripts/doc-check.py" "$KIT_GLOBAL/doc-check.py"
    add_one "$SCRIPT_DIR/shared/scripts/doc-evidence.py" "$KIT_GLOBAL/doc-evidence.py"
    add_one "$SCRIPT_DIR/shared/scripts/skill-path.py" "$KIT_GLOBAL/skill-path.py"
    add_one "$SCRIPT_DIR/shared/templates/AGENTS.block.md" "$KIT_GLOBAL/AGENTS.block.md"
  fi
fi
if $DO_MEMORY; then
  # The entry point keeps the frozen-manifest mode of session_recall.py and
  # becomes the `recall` command when invoked with any other form (plan,
  # M2 "Deliverable"; design contract section 2). Installed without its .py
  # suffix: every client and skill invokes it as .../recall.
  add_one "$SCRIPT_DIR/shared/scripts/session_recall.py" "$KIT_GLOBAL/recall"
  # The scanner module recall's readers and the supervision transports both
  # import; installed as recall's own sibling so it resolves at
  # $KIT_GLOBAL/session_scan.py regardless of which feature put it there.
  add_one "$SCRIPT_DIR/shared/session_scan.py" "$KIT_GLOBAL/session_scan.py"
  # One directory, one entry: shared/memory/ is a single Python package whose
  # files belong to three different owners (core, OpenCode, register.py here).
  # Installing it as one unit means none of their file lists has to be known
  # here in advance.
  add_one "$SCRIPT_DIR/shared/memory" "$KIT_GLOBAL/memory"
  if $WANT_CC; then
    add_one "$SCRIPT_DIR/claude/skills/recall" "$CC_DIR/skills/recall"
    # M4 ("First deliverable: continuity into a new session"), shipped ahead of the automatic
    # continuity text: `/ai-new` writes the running session's own checkpoint on request;
    # `/ai-resume` runs `recall resume` and continues from its hand-off. Neither needs a
    # session id typed by hand.
    add_one "$SCRIPT_DIR/claude/commands/ai-new.md" "$CC_DIR/commands/ai-new.md"
    add_one "$SCRIPT_DIR/claude/commands/ai-resume.md" "$CC_DIR/commands/ai-resume.md"
  fi
  if $WANT_CODEX; then
    add_one "$SCRIPT_DIR/codex/skills/recall" "$CODEX_SKILLS_DIR/recall"
    add_one "$SCRIPT_DIR/codex/skills/ai-new" "$CODEX_SKILLS_DIR/ai-new"
    add_one "$SCRIPT_DIR/codex/skills/ai-resume" "$CODEX_SKILLS_DIR/ai-resume"
  fi
  if $WANT_AGY; then
    add_one "$SCRIPT_DIR/agy/skills/recall" "$AGY_SKILLS_DIR/recall"
    add_one "$SCRIPT_DIR/agy/skills/ai-new" "$AGY_SKILLS_DIR/ai-new"
    add_one "$SCRIPT_DIR/agy/skills/ai-resume" "$AGY_SKILLS_DIR/ai-resume"
    if [[ "$ON_EXIST" == skip ]] && [[ -e "$KIT_GLOBAL/recall" || -L "$KIT_GLOBAL/recall" || -e "$KIT_GLOBAL/session_scan.py" || -L "$KIT_GLOBAL/session_scan.py" || -e "$KIT_GLOBAL/memory" || -L "$KIT_GLOBAL/memory" ]]; then
      if ! python3 - "$KIT_GLOBAL" "$SCRIPT_DIR" <<'AGY_MEM_CHECK'
import os, pathlib, sys
kit = pathlib.Path(sys.argv[1])
src = pathlib.Path(sys.argv[2])

def same_file(dst_p, src_p):
    if not dst_p.is_file():
        return False
    try:
        return dst_p.read_bytes() == src_p.read_bytes()
    except OSError:
        return False

if os.path.lexists(kit / 'recall'):
    if not same_file(kit / 'recall', src / 'shared' / 'scripts' / 'session_recall.py'):
        sys.exit(1)
if os.path.lexists(kit / 'session_scan.py'):
    if not same_file(kit / 'session_scan.py', src / 'shared' / 'session_scan.py'):
        sys.exit(1)
if os.path.lexists(kit / 'memory'):
    if not (kit / 'memory').is_dir():
        sys.exit(1)
    for src_file in sorted((src / 'shared' / 'memory').glob('*.py')):
        if not same_file(kit / 'memory' / src_file.name, src_file):
            sys.exit(1)
AGY_MEM_CHECK
      then
        echo "Antigravity memory upgrade conflict under --on-exist skip: existing $KIT_GLOBAL/recall or $KIT_GLOBAL/memory lacks 'agy' support. Re-run with --on-exist overwrite or --on-exist backup; no files were installed." >&2
        exit 1
      fi
    fi
  fi
  if $WANT_OC; then
    add_one "$SCRIPT_DIR/opencode/skills/recall" "$OC_DIR/skills/recall"
    add_one "$SCRIPT_DIR/opencode/commands/recall.md" "$OC_DIR/commands/recall.md"
    add_one "$SCRIPT_DIR/opencode/commands/ai-new.md" "$OC_DIR/commands/ai-new.md"
    add_one "$SCRIPT_DIR/opencode/commands/ai-resume.md" "$OC_DIR/commands/ai-resume.md"
    # Dormant location, outside $KIT_GLOBAL/memory (the whole-directory
    # install above) so this entry never nests inside that symlinked tree.
    # `recall on opencode` (shared/memory/register.py) symlinks it into the
    # live plugin directory; installing the feature does not.
    add_one "$SCRIPT_DIR/opencode/plugins/memory.ts" "$KIT_GLOBAL/memory-opencode/memory.ts"
    # memory.ts imports this sibling by relative path; `recall on opencode`'s own symlink
    # (shared/memory/register.py, mutate_opencode) follows the TARGET's own directory when
    # resolving that import, so the sibling has to live right beside it here too.
    add_one "$SCRIPT_DIR/opencode/plugins/memory-delivery.js" "$KIT_GLOBAL/memory-opencode/memory-delivery.js"
  fi
fi
if $DO_BOARD; then
  add_one "$SCRIPT_DIR/shared/scripts/board.py" "$KIT_GLOBAL/board"
  add_one "$SCRIPT_DIR/shared/board" "$KIT_GLOBAL/board_app"
  # Standalone board installs need only the ledger and native transport helpers
  # (never supervision/store.py, which signals full supervision to dashboard).
  if ! $DO_SUPERVISION; then
    add_one "$SCRIPT_DIR/shared/supervision/ledger.py" "$KIT_GLOBAL/supervision/ledger.py"
    add_one "$SCRIPT_DIR/claude/supervision/transport.py" "$KIT_GLOBAL/supervision/claude_transport.py"
    add_one "$SCRIPT_DIR/codex/supervision/transport.py" "$KIT_GLOBAL/supervision/codex_transport.py"
    if ! $DO_MEMORY; then
      add_one "$SCRIPT_DIR/shared/session_scan.py" "$KIT_GLOBAL/session_scan.py"
    fi
  fi
  $WANT_CC    && add_one "$SCRIPT_DIR/shared/skills/board" "$CC_DIR/skills/board"
  $WANT_CODEX && add_one "$SCRIPT_DIR/shared/skills/board" "$CODEX_SKILLS_DIR/board"
  $WANT_AGY   && add_one "$SCRIPT_DIR/shared/skills/board" "$AGY_SKILLS_DIR/board"
  $WANT_OC    && add_one "$SCRIPT_DIR/shared/skills/board" "$OC_DIR/skills/board"
fi
if $DO_DASHBOARD; then
  add_one "$SCRIPT_DIR/shared/scripts/dashboard.py" "$KIT_GLOBAL/dashboard"
  add_one "$SCRIPT_DIR/shared/dashboard" "$KIT_GLOBAL/dashboard_app"
  $WANT_CC    && add_one "$SCRIPT_DIR/shared/skills/dashboard" "$CC_DIR/skills/dashboard"
  $WANT_CODEX && add_one "$SCRIPT_DIR/shared/skills/dashboard" "$CODEX_SKILLS_DIR/dashboard"
  $WANT_AGY   && add_one "$SCRIPT_DIR/shared/skills/dashboard" "$AGY_SKILLS_DIR/dashboard"
  $WANT_OC    && add_one "$SCRIPT_DIR/shared/skills/dashboard" "$OC_DIR/skills/dashboard"
fi
if $DO_SCOPE; then
  add_one "$SCRIPT_DIR/shared/scripts/scope_guard.py" "$KIT_GLOBAL/scope-guard/scope_guard.py"
  add_one "$SCRIPT_DIR/shared/scripts/scope_guard_register.py" "$KIT_GLOBAL/scope-guard/scope_guard_register.py"
  if $WANT_CC; then
    add_one "$SCRIPT_DIR/claude/scripts/scope-guard-hook.py" "$KIT_GLOBAL/scope-guard/claude/scope-guard.py"
    add_one "$SCRIPT_DIR/claude/commands/scope-guard.md" "$CC_DIR/commands/scope-guard.md"
  fi
  if $WANT_CODEX; then
    add_one "$SCRIPT_DIR/codex/scripts/scope-guard-hook.py" "$KIT_GLOBAL/scope-guard/codex/scope-guard.py"
    add_one "$SCRIPT_DIR/codex/skills/scope-guard" "$CODEX_SKILLS_DIR/scope-guard"
  fi
  if $WANT_OC; then
    add_one "$SCRIPT_DIR/opencode/plugins/scope-guard.ts" "$KIT_GLOBAL/scope-guard/opencode/scope-guard.ts"
    add_one "$SCRIPT_DIR/opencode/commands/scope-guard.md" "$OC_DIR/commands/scope-guard.md"
  fi
fi
if $WANT_OC; then
  if $DO_ORCH; then
    add_one "$SCRIPT_DIR/opencode/commands/orchestrator.md" "$OC_DIR/commands/orchestrator.md"
    add_one "$SCRIPT_DIR/opencode/skills/orchestrator" "$OC_DIR/skills/orchestrator"
    for a in build plan reviewer orchestrator; do add_agent opencode "$a" "$OC_DIR/agents"; done
  fi
  if $DO_WORKERS; then
    for r in $OC_ROLES; do add_agent opencode "$r" "$OC_DIR/agents"; done
  fi
  if $DO_MIGRATE; then
    add_one "$SCRIPT_DIR/opencode/commands/migrate-check.md" "$OC_DIR/commands/migrate-check.md"
    add_one "$SCRIPT_DIR/opencode/skills/migrate-from-cc" "$OC_DIR/skills/migrate-from-cc"
  fi
fi
if $DO_SHORTCUTS; then
  # On-demand instruction overrides (nr, av). Sources live in shared/shortcuts/,
  # kept out of the shared/commands/ sweep above (doc-harness, :283,292) so this
  # explicit add can never collide with it under --on-exist backup.
  if $WANT_CC; then
    add_one "$SCRIPT_DIR/shared/shortcuts/nr.md" "$CC_DIR/commands/nr.md"
    add_one "$SCRIPT_DIR/shared/shortcuts/av.md" "$CC_DIR/commands/av.md"
  fi
  if $WANT_OC; then
    add_one "$SCRIPT_DIR/shared/shortcuts/nr.md" "$OC_DIR/commands/nr.md"
    add_one "$SCRIPT_DIR/shared/shortcuts/av.md" "$OC_DIR/commands/av.md"
  fi
  if $WANT_CODEX; then
    # Codex discovers a symlinked skill directory, but not a real directory
    # containing symlinked SKILL.md files. Install atomically, same as
    # doc-harness's Codex skills above.
    add_one "$SCRIPT_DIR/codex/skills/nr" "$CODEX_SKILLS_DIR/nr"
    add_one "$SCRIPT_DIR/codex/skills/av" "$CODEX_SKILLS_DIR/av"
  fi
fi
[[ ${#PLAN_SRC[@]} -gt 0 ]] || { echo "Nothing to install. Exiting." >&2; exit 1; }
add_one "$SCRIPT_DIR/shared/scripts/env-migrate.py" "$KIT_GLOBAL/env-migrate.py"
add_one "$SCRIPT_DIR/shared/scripts/pa2s.py" "$KIT_GLOBAL/pa2s"
add_one "$SCRIPT_DIR/shared/scripts/install_inventory.py" "$KIT_GLOBAL/install_inventory.py"

# These historical paths keep cached hook/plugin entry points safe. The
# migration inventory also recognizes their current compatibility sources.
# Refresh only an existing recorded asset during a preserving update.
if $OWNED_UPDATE && [[ -f "$MANIFEST" ]]; then
  for pair in shared/scripts/completion_check.py:completion-check/completion_check.py opencode/plugins/auto-av-v2:auto-av/opencode-v2; do
    destination="$KIT_GLOBAL/${pair#*:}"
    if D="$destination" awk -F'\t' '$3 == ENVIRON["D"] { m=$2 } END { exit !(m=="copy" || m=="symlink") }' "$MANIFEST"; then
      add_one "$SCRIPT_DIR/${pair%%:*}" "$destination"
    fi
  done
fi

# Current-root upgrades may omit previously installed features. Refresh only
# manifest-owned assets whose predecessor names change and their verified required companions.
# Retained assets are not new feature selections and never activate dormant features.
RETAINED_DST=() ; RETAINED_MODE=() ; RETAINED_SUPERVISION_DST=() ; BRAND_MIGRATION=false
HAD_INSTALLATION=false
[[ ! -f "$MANIFEST" ]] || HAD_INSTALLATION=true
RETAINED_CODEX_BLOCK=false ; RETAINED_AGY_BLOCK=false ; RETAINED_SUPERVISION_HELD=false
if { ! $PATH_INVENTORY || $OWNED_UPDATE; } && ! $MIGRATION_NEEDED && [[ "$ON_EXIST" != skip && -f "$MANIFEST" ]]; then
  retained_options=(--mode "$MODE")
  $DO_SUPERVISION && retained_options+=(--supervision-selected)
  retained_plan="$(PYTHONDONTWRITEBYTECODE=1 python3 "$MIGRATION_SCRIPT" retained-brand-inventory "${retained_options[@]}")"
  while IFS=$'\t' read -r kind source destination mode; do
    case "$kind" in
      PA2S-RETAINED|PA2S-RETAINED-SUPERVISION)
        if [[ "$kind" == PA2S-RETAINED-SUPERVISION ]]; then RETAINED_SUPERVISION_DST+=("$destination"); fi
        already_planned=false
        for planned in "${PLAN_DST[@]}"; do
          if [[ "$planned" == "$destination" ]]; then already_planned=true; break; fi
        done
        if ! $already_planned; then
          add_one "$source" "$destination"
          RETAINED_DST+=("$destination") ; RETAINED_MODE+=("$mode")
        fi
        BRAND_MIGRATION=true ;;
      PA2S-RETAINED-SUPERVISION-HELD) RETAINED_SUPERVISION_HELD=true ;;
      PA2S-RETAINED-BLOCK)
        if [[ "$source" == codex ]]; then RETAINED_CODEX_BLOCK=true; else RETAINED_AGY_BLOCK=true; fi
        BRAND_MIGRATION=true ;;
    esac
  done <<< "$retained_plan"
  # This is also needed for source-backed installs whose adapter bytes already
  # reflect the current checkout while the old live link still remains.
  legacy_plugins="$(python3 - "$KIT_GLOBAL" "$DO_DOC" "$WANT_OC" <<'PLUGIN_PREFLIGHT'
from pathlib import Path
import sys, os
kit = Path(sys.argv[1])
plugins = Path.home() / '.config/opencode/plugins'
for name, adapter in (('memory', 'memory-opencode/memory.ts'),
                      ('scope-guard', 'scope-guard/opencode/scope-guard.ts'),
                      ('verification-warnings', 'verification-warnings/opencode/verification-warnings.ts'),
                      ('auto-av', 'auto-av/opencode-v2')):
    suffix = '' if name == 'auto-av' else '.ts'
    old = plugins / ('mrcall-' + name + suffix)
    current = plugins / ('pa2s-' + name + suffix)
    expected = (kit / adapter).resolve(strict=False)
    if old.is_symlink() and old.resolve(strict=False) == expected:
        if old.lstat().st_uid != os.getuid():
            print(f'  retain {old}: foreign plugin owner', file=sys.stderr)
            continue
        retiring = name == 'auto-av' and sys.argv[2:4] == ['true', 'true']
        if not retiring and (current.exists() or current.is_symlink()) and (not current.is_symlink() or current.lstat().st_uid != os.getuid() or current.resolve(strict=False) != expected):
            raise SystemExit(f'PA²S plugin name migration refused: current path occupied by a foreign plugin: {current}')
        print(name)
PLUGIN_PREFLIGHT
)"
  if [[ -n "$legacy_plugins" ]]; then BRAND_MIGRATION=true; fi
  # Retain the existing helper only when we can also preserve its registration
  # ownership. The source refresh below recognizes either exact group name.
  if [[ -f "$AGY_CONFIG_DIR/hooks.json" && -f "$KIT_GLOBAL/memory/register.py" ]]; then
    if PYTHONDONTWRITEBYTECODE=1 PA2S_HOME="$KIT_GLOBAL" python3 - "$SCRIPT_DIR/shared/memory/register.py" <<'AGY_BRAND'
from pathlib import Path
import importlib.util, sys
spec = importlib.util.spec_from_file_location('register', sys.argv[1])
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)
try:
    value = register.read_json(register.agy_hooks_path())
except RuntimeError as error:
    print(f'  retain Antigravity hooks: {error}', file=sys.stderr)
    raise SystemExit(1)
try:
    raise SystemExit(0 if register._migrate_agy_group(value) else 1)
except RuntimeError as error:
    print(f'PA²S hook name migration refused: {error}', file=sys.stderr)
    raise SystemExit(2)
AGY_BRAND
    then BRAND_MIGRATION=true
    else
      status=$?
      [[ "$status" == 1 ]] || exit "$status"
    fi
  fi
fi
if $PATH_INVENTORY && ! $OWNED_UPDATE; then
  for ((i=0; i<${#PLAN_SRC[@]}; i++)); do printf 'PA2S-INVENTORY\t%s\t%s\n' "${PLAN_SRC[$i]}" "${PLAN_DST[$i]}"; done
  exit 0
fi


# ── Retired names: find the kit's files under them ─────────────────────────
# retired.txt holds one file per line: the repository path, a tab, and the
# destination under $HOME. A file found at a destination is the kit's when the
# install log's last line for it is an install that still stands, or when its
# bytes equal a version the kit shipped at that repository path, which this
# checkout's history answers. The second test covers what was installed before
# the log existed. Anything else stays and is listed. A runtime this run does
# not install for is not looked at.
[[ -f "$RETIRED_LIST" ]] || { echo "Missing install source: $RETIRED_LIST" >&2; exit 1; }

recorded_by_kit() { # $1=destination → the log's last line for it is an install that still stands
  [[ -f "$MANIFEST" ]] || return 1
  local line mode src
  line="$(D="$1" awk -F'\t' '$3 == ENVIRON["D"] { m = $2; s = $4 } END { if (m != "") print m "\t" s }' "$MANIFEST")"
  [[ -n "$line" ]] || return 1
  mode="${line%%$'\t'*}" ; src="${line#*$'\t'}"
  case "$mode" in
    symlink) [[ -L "$1" && "$(readlink "$1")" == "$src" ]] ;;
    copy)    [[ -e "$1" && ! -L "$1" ]] ;;
    *)       return 1 ;;   # retired: the kit has put nothing there since
  esac
}

HISTORY=true ; HISTORY_NOTE=""
if [[ "$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel 2>/dev/null)" != "$(cd "$SCRIPT_DIR" && pwd -P)" ]]; then
  HISTORY=false
  HISTORY_NOTE="this kit is not a git checkout, so only the install log can show that a file is the kit's"
elif [[ "$(git -C "$SCRIPT_DIR" rev-parse --is-shallow-repository)" == true ]]; then
  HISTORY_NOTE="this checkout is a shallow clone, so a version older than its history is not recognised"
fi

shipped_in() { # $1=file $2=repository path → prints the newest commit holding these bytes there
  $HISTORY && [[ -f "$1" ]] || return 1   # a dangling link has no bytes to compare
  local blob commit
  blob="$(git -C "$SCRIPT_DIR" hash-object --stdin < "$1")" || return 1
  # --find-object also lists the commit that replaced the blob, so each hit is
  # checked for the blob actually being at that path.
  for commit in $(git -C "$SCRIPT_DIR" log --all --format=%h --find-object="$blob" -- "$2"); do
    if [[ "$(git -C "$SCRIPT_DIR" rev-parse -q --verify "$commit:$2" 2>/dev/null)" == "$blob" ]]; then
      echo "$commit" ; return 0
    fi
  done
  return 1
}

selected_for() { # $1=destination → this run installs for the runtime it belongs to
  case "$1" in
    "$CC_DIR"/*)           $WANT_CC ;;
    "$OC_DIR"/*)           $WANT_OC ;;
    "$CODEX_SKILLS_DIR"/*) $WANT_CODEX ;;
    "$AGY_CONFIG_DIR"/*)   $WANT_AGY ;;
    *)                     true ;;
  esac
}

# A runtime's retired files go in a run that installs the role agents replacing
# them, so no run removes an old agent without putting its successor in place.
# A run that installs other things for that runtime lists them and leaves them.
installs_roles_for() { # $1=destination → this run installs role agents for its runtime
  local dir roles r i
  case "$1" in
    "$CC_DIR"/*) dir="$CC_DIR/agents" ; roles="$CC_ROLES" ;;
    "$OC_DIR"/*) $DO_WORKERS || return 1; dir="$OC_DIR/agents" ; roles="$OC_ROLES" ;;
    *)           return 0 ;;   # no role agents replace it
  esac
  i=0
  while [[ $i -lt ${#PLAN_DST[@]} ]]; do
    for r in $roles; do [[ "${PLAN_DST[$i]}" == "$dir/$r.md" ]] && return 0; done
    i=$((i+1))
  done
  return 1
}

backup_path() { # $1=destination → where --on-exist backup moves it
  # A directory, or a link to one, leaves the runtimes' scan paths: OpenCode
  # loads skills/<name>.bak/SKILL.md as the skill <name>, and with the new skill
  # beside it keeps one of the two at random.
  if [[ -d "$1" ]]; then echo "$BACKUPS/${1#"$HOME"/}"; else echo "$1.bak"; fi
}

RET_DST=() ; RET_SRC=() ; RET_WHY=() ; WAIT_DST=() ; WAIT_WHY=() ; KEEP_DST=()
while IFS=$'\t' read -r r_src r_rel || [[ -n "${r_src:-}" ]]; do
  [[ -z "$r_src" || "$r_src" == \#* ]] && continue
  r_dst="$HOME/$r_rel"
  selected_for "$r_dst" || continue
  if [[ ! -e "$r_dst" && ! -L "$r_dst" ]]; then
    if $OWNED_UPDATE && [[ -f "$MANIFEST" ]] && D="$r_dst" awk -F'\t' '$3 == ENVIRON["D"] { m=$2 } END { exit !(m=="copy" || m=="symlink") }' "$MANIFEST" && installs_roles_for "$r_dst"; then
      RET_DST+=("$r_dst") ; RET_SRC+=("$SCRIPT_DIR/$r_src") ; RET_WHY+=("recorded retired asset already absent")
    fi
    continue
  fi
  if recorded_by_kit "$r_dst"; then
    r_why="recorded in the install log"
  elif r_commit="$(shipped_in "$r_dst" "$r_src")"; then
    r_why="shipped in $r_commit"
  else
    KEEP_DST+=("$r_dst") ; continue
  fi
  if installs_roles_for "$r_dst"; then
    RET_DST+=("$r_dst") ; RET_SRC+=("$SCRIPT_DIR/$r_src") ; RET_WHY+=("$r_why")
  else
    WAIT_DST+=("$r_dst") ; WAIT_WHY+=("$r_why")
  fi
done < "$RETIRED_LIST"

if $DO_DOC && [[ -e "$KIT_GLOBAL/CLAUDE.template.md" || -L "$KIT_GLOBAL/CLAUDE.template.md" ]]; then
  legacy_owned=false
  for legacy_asset in "$SCRIPT_DIR"/shared/templates/legacy/v*/CLAUDE*.md; do
    if cmp -s "$KIT_GLOBAL/CLAUDE.template.md" "$legacy_asset"; then legacy_owned=true; break; fi
  done
  if $legacy_owned; then
    RET_DST+=("$KIT_GLOBAL/CLAUDE.template.md")
    RET_SRC+=("$SCRIPT_DIR/shared/templates/CLAUDE.md")
    RET_WHY+=("exact recognized historical template")
  else
    KEEP_DST+=("$KIT_GLOBAL/CLAUDE.template.md")
  fi
fi

for destination in ${EXPLICIT_RETIRE[@]+"${EXPLICIT_RETIRE[@]}"}; do
  case "$destination" in "$HOME/"*) ;; *) echo "Retirement destination is outside HOME: $destination" >&2; exit 1 ;; esac
  case "$destination" in
    "$KIT_GLOBAL/installation.json"|"$HOME/.local/bin/pa2s"|"$KIT_GLOBAL/agy-AGENTS.block.sha256")
      echo "Cannot explicitly retire installation metadata or the maintenance alias: $destination" >&2; exit 1 ;;
  esac
  # The preserving update validates against all target groups first. Also
  # prevent a direct installer invocation from retiring a selected destination.
  for planned in "${PLAN_DST[@]}"; do
    case "$destination" in "$planned"|"$planned/"*) echo "Cannot retire a selected install asset: $destination" >&2; exit 1 ;; esac
    case "$planned" in "$destination/"*) echo "Cannot retire a directory containing selected assets: $destination" >&2; exit 1 ;; esac
  done
  if [[ ! -f "$MANIFEST" ]] || ! prior_source="$(D="$destination" awk -F'\t' '$3 == ENVIRON["D"] { m=$2; s=$4 } END { if (m!="copy" && m!="symlink") exit 1; print s }' "$MANIFEST")"; then
    echo "Retirement requires a current install record: $destination" >&2; exit 1
  fi
  for retired in ${RET_DST[@]+"${RET_DST[@]}"}; do
    [[ "$retired" != "$destination" ]] || { echo "Asset already selected for retirement: $destination" >&2; exit 1; }
  done
  RET_DST+=("$destination") ; RET_SRC+=("$prior_source") ; RET_WHY+=("explicit owned retirement")
done

if $PATH_INVENTORY; then
  for ((i=0; i<${#PLAN_SRC[@]}; i++)); do printf 'PA2S-INVENTORY\t%s\t%s\n' "${PLAN_SRC[$i]}" "${PLAN_DST[$i]}"; done
  for ((i=0; i<${#RET_SRC[@]}; i++)); do printf 'PA2S-RETIRABLE\t%s\t%s\n' "${RET_SRC[$i]}" "${RET_DST[$i]}"; done
  exit 0
fi

retained_index() {
  local index
  for ((index=0; index<${#RETAINED_DST[@]}; index++)); do
    [[ "${RETAINED_DST[$index]}" != "$1" ]] || { echo "$index"; return 0; }
  done
  return 1
}

installation_mode() {
  local index
  case "$1" in
    "$CODEX_AGENTS_DIR/"*|"$KIT_GLOBAL/supervision/goal_"*.py|"$KIT_GLOBAL/supervision/goal.service"|"$KIT_GLOBAL/supervision/codex_transport.py") echo copy ;;
    *)
      if [[ "$MODE" == symlink ]] && index="$(retained_index "$1")"; then echo "${RETAINED_MODE[$index]}"
      else echo "$MODE"; fi ;;
  esac
}

SELECTED_CLIENTS="$(selected_clients)"

# ── Preview ────────────────────────────────────────────────────────────────
if $VERBOSE; then
  echo "── Plan (mode: $MODE, on-exist: $ON_EXIST$($DRY_RUN && echo ', DRY-RUN' || true)) ──"
  i=0
  while [[ $i -lt ${#PLAN_SRC[@]} ]]; do
    preview_mode="$(installation_mode "${PLAN_DST[$i]}")"
    if retained_index "${PLAN_DST[$i]}" >/dev/null; then
      printf "  %-8s %s (retained feature, name migration)\n" "$preview_mode" "${PLAN_DST[$i]}"
    else
      printf "  %-8s %s\n" "$preview_mode" "${PLAN_DST[$i]}"
    fi
    i=$((i+1))
  done
  $ACTIVATE_CC && printf "  %-8s %s\n" "activate" "Claude scope guard -> $CC_DIR/settings.json"
  $ACTIVATE_CODEX && printf "  %-8s %s\n" "activate" "Codex scope guard -> $HOME/.codex/hooks.json"
  $ACTIVATE_OC && printf "  %-8s %s\n" "activate" "OpenCode scope guard -> $OC_DIR/plugins/pa2s-scope-guard.ts"
  echo
elif ! $DRY_RUN && ! $ASSUME_YES; then
  echo "About to install ${#PLAN_SRC[@]} item(s) for:$SELECTED_CLIENTS (mode: $MODE, on-exist: $ON_EXIST). --verbose lists them."
  $ACTIVATE_CC && echo "  activate Claude scope guard -> $CC_DIR/settings.json"
  $ACTIVATE_CODEX && echo "  activate Codex scope guard -> $HOME/.codex/hooks.json"
  $ACTIVATE_OC && echo "  activate OpenCode scope guard -> $OC_DIR/plugins/pa2s-scope-guard.ts"
fi
if [[ ${#RET_DST[@]} -gt 0 || ${#WAIT_DST[@]} -gt 0 || ${#KEEP_DST[@]} -gt 0 ]]; then
  echo "── Retired names: files the kit once installed under a name it no longer ships ──"
  i=0
  while [[ $i -lt ${#RET_DST[@]} ]]; do
    case "$ON_EXIST" in
      overwrite) printf "  %-8s %s  (%s)\n" "remove" "${RET_DST[$i]}" "${RET_WHY[$i]}" ;;
      backup)    printf "  %-8s %s -> %s  (%s)\n" "backup" "${RET_DST[$i]}" "$(backup_path "${RET_DST[$i]}")" "${RET_WHY[$i]}" ;;
      skip)      printf "  %-8s %s  (%s)\n" "found" "${RET_DST[$i]}" "${RET_WHY[$i]}" ;;
    esac
    i=$((i+1))
  done
  i=0
  while [[ $i -lt ${#WAIT_DST[@]} ]]; do
    printf "  %-8s %s  (%s)\n" "found" "${WAIT_DST[$i]}" "${WAIT_WHY[$i]}"
    i=$((i+1))
  done
  i=0
  while [[ $i -lt ${#KEEP_DST[@]} ]]; do
    printf "  %-8s %s  (%s)\n" "keep" "${KEEP_DST[$i]}" "not the kit's: no install record, and no version the kit shipped matches"
    i=$((i+1))
  done
  [[ -z "$HISTORY_NOTE" ]] || echo "  note:    $HISTORY_NOTE."
  if [[ "$ON_EXIST" == skip && ${#RET_DST[@]} -gt 0 ]]; then
    echo "  --on-exist skip retires nothing: overwrite or backup completes the migration."
  fi
  if [[ ${#WAIT_DST[@]} -gt 0 ]]; then
    echo "  A runtime's retired files go only in a run that installs its role agents. Reinstall"
    echo "  what calls them in that same run: for Claude Code doc-harness, with router if"
    echo "  installed; for OpenCode workers, with orchestration if its leads are installed."
  fi
  echo
fi

if $VERBOSE || { ! $DRY_RUN && ! $ASSUME_YES; }; then
  for runtime in ${WARNING_RUNTIMES[@]+"${WARNING_RUNTIMES[@]}"}; do echo "  activate verification warnings for $runtime"; done
fi

# ── Confirm ────────────────────────────────────────────────────────────────
if ! $DRY_RUN && ! $ASSUME_YES; then
  ask_yn "Proceed?" n || { echo "Aborted."; exit 0; }
fi

if $MIGRATION_NEEDED; then
  if $DRY_RUN; then echo "Dry-run leaves the existing installation untouched; owned assets will be refreshed as part of the migration."; exit 0; fi
  continue_after_migration
fi

if ! $DRY_RUN && { $DO_DOC || $DO_DASHBOARD || [[ -e "$KIT_GLOBAL/budget_cron.py" || -L "$KIT_GLOBAL/budget_cron.py" ]]; }; then
  if $OWNED_UPDATE && [[ "${PA2S_OWNED_UPDATE_FD:-}" =~ ^[0-9]+$ ]]; then
    budget_lock_fd="$PA2S_OWNED_UPDATE_FD"
  else
    PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/shared/scripts/budget_cron.py" prepare-lock "$KIT_GLOBAL"
    exec 9<> "$KIT_GLOBAL/.ai-budget.lock"
    budget_lock_fd=9
  fi
  PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/shared/scripts/budget_cron.py" verify-lock "$KIT_GLOBAL" "$budget_lock_fd"
  current_budget=medium
  if [[ -f "$BUDGET_FILE" ]]; then current_budget="$(tr -d '[:space:]' < "$BUDGET_FILE")"; fi
  if [[ "$current_budget" != "$BUDGET" ]]; then
    echo "Budget changed during install planning; retry the installer." >&2
    exit 1
  fi
fi

if [[ -f "$MANIFEST" && "${PA2S_MIGRATION_PUBLISHED:-0}" != 1 ]] && { $DO_BOARD || $DO_SUPERVISION || $DO_MEMORY || $DO_DASHBOARD || $BRAND_MIGRATION; }; then
  # An update's silent preflight preview must not repeat the warning.
  if $VERBOSE || ! { $DRY_RUN && $OWNED_UPDATE; }; then
    echo "Upgrade: finish board commands and supervision writers before replacing their code. Preserving updates restart a verified running dashboard. Restart coding clients before using the refreshed features."
  fi
  if ! $DRY_RUN || $OWNED_UPDATE; then
    advisory=false
    if $DRY_RUN && $OWNED_UPDATE && [[ "${PA2S_PREVIEW:-0}" == 1 ]]; then advisory=true; fi
    managed_dashboard=false
    if $DRY_RUN && $OWNED_UPDATE && [[ "${PA2S_MANAGED_DASHBOARD_PREFLIGHT:-0}" == 1 ]]; then managed_dashboard=true; fi
    PYTHONDONTWRITEBYTECODE=1 python3 - "$SCRIPT_DIR" "$KIT_GLOBAL" "$advisory" "$managed_dashboard" <<'WRITER_QUIESCENCE'
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
source = Path(sys.argv[1])
kit = Path(sys.argv[2])
advisory = sys.argv[3] == 'true'
managed_dashboard = sys.argv[4] == 'true'
sys.path.insert(0, str(source / 'shared/supervision'))
from path_migration_state import active_processes, board_router_plan
root = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'pa2s'


def public_launcher():
    if os.environ.get('PA2S_PUBLIC_MAINTENANCE') == '1':
        return True
    entry = shutil.which('pa2s')
    if not entry or Path(entry).resolve() != (kit / 'pa2s').resolve():
        return False
    try:
        return (kit / 'pa2s').read_bytes() == (source / 'shared/scripts/pa2s.py').read_bytes()
    except OSError:
        return False


def command_line(command):
    if command[0] != 'pa2s':
        return shlex.join(command)
    if public_launcher():
        return shlex.join(command)
    return ('curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- '
            + shlex.join(['--maintenance', *command[1:]]))


def report(message, commands=(), *, managed=False, after=()):
    output = sys.stdout if advisory or managed else sys.stderr
    prefix = 'PA²S upgrade plan: ' if managed else 'PA²S apply precondition: ' if advisory else 'PA²S upgrade refused: '
    print(prefix + message, file=output)
    for command in commands:
        print('  ' + command_line(command), file=output)
    if not managed:
        print('Then retry the original update or install command.', file=output)
    if after:
        print('After successful installation, restore the service if still needed:', file=output)
        for command in after:
            print('  ' + command_line(command), file=output)
    if not (advisory or managed):
        raise SystemExit(1)


def probe(check, unavailable, commands=()):
    try:
        return check()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        report(unavailable, commands)
        return None


def process_check(pids):
    return ['ps', '-p', ','.join(str(pid) for pid in pids), '-o', 'pid=,ppid=,comm=']


def scheduled_timers(pids):
    if not sys.platform.startswith('linux'):
        return []
    import re
    timers = set()
    for pid in pids:
        try:
            lines = (Path('/proc') / str(pid) / 'cgroup').read_text().splitlines()
            units = {line.split(':', 2)[-1].rsplit('/', 1)[-1] for line in lines}
            for unit in units:
                if not re.fullmatch(r'[A-Za-z0-9_.@:-]+\.service', unit):
                    continue
                result = subprocess.run(['systemctl', '--user', 'show', '-p', 'TriggeredBy', '--value', unit],
                                        capture_output=True, text=True, timeout=2)
                if result.returncode == 0:
                    timers.update(word for word in result.stdout.split() if re.fullmatch(r'[A-Za-z0-9_.@:-]+\.timer', word))
        except (OSError, subprocess.SubprocessError):
            continue
    return sorted(timers)


entry = kit / 'board'
if entry.is_file():
    board_action = 'Finish active waits/sends. Stop the router if it is running.'
    routers = probe(lambda: board_router_plan([root], entry, []),
                    'cannot establish board router quiescence. Check its status and resolve the reported problem.',
                    [['pa2s', 'board', 'router', 'status']])
    commands = probe(lambda: active_processes({'moves': [], 'sources': [str(entry)]}),
                     'cannot establish board command quiescence. Finish active board commands before retrying.',
                     [['pa2s', 'board', 'router', 'status']])
    if routers or commands:
        stop_commands = [['pa2s', 'board', '--board-home', row['old']['home'], 'router', 'stop'] for row in routers or []]
        timers = scheduled_timers(commands or [])
        if commands:
            stop_commands.append(process_check(commands))
        stop_commands.extend(['systemctl', '--user', 'stop', timer] for timer in timers)
        report('board router or board command is active. ' + board_action +
               ' Finish or cancel the listed commands from their terminals. If a command keeps returning, pause its service or timer.',
               stop_commands, after=[['systemctl', '--user', 'start', timer] for timer in timers])
supervision = kit / 'supervision/cli.py'
if supervision.is_file():
    writers = probe(lambda: active_processes({'moves': [], 'sources': [str(supervision.parent)]}),
                    'cannot establish supervision writer quiescence. Finish active supervision commands.',
                    [['pa2s', 'supervision', 'deactivate-owned', '--dry-run']])
    if writers:
        report('a supervision writer is active. Wait for it to finish. If it is scheduled, pause its scheduler; '
               'inspect the planned scheduler changes with the following command first.',
               [process_check(writers), ['pa2s', 'supervision', 'deactivate-owned', '--dry-run']])
dashboard = kit / 'dashboard'
if dashboard.is_file():
    sys.path.insert(0, str(source / 'shared'))
    from dashboard.server import DashboardUpgradeBlocked, upgrade_snapshot

    def dashboard_status():
        try:
            return upgrade_snapshot(dashboard)
        except DashboardUpgradeBlocked as error:
            report(str(error))
            return None

    running = probe(dashboard_status,
                    'cannot establish dashboard quiescence. Inspect its status and resolve the reported problem.',
                    [['pa2s', 'dashboard', 'status']])
    if running:
        if managed_dashboard:
            report('dashboard is active. The preserving update will stop and restart the verified dashboard automatically.', managed=True)
        else:
            stop_commands = []
            start_commands = []
            for row in running:
                options = row['options']
                command = ['pa2s', 'dashboard', '--dashboard-home', str(row['home'])]
                stop_commands.append([*command, 'stop'])
                start = [*command, '--host', options['host'], '--port', str(options['port']),
                         '--board-home', options['board_home']]
                for state_dir in options['supervision_state_dirs']:
                    start.extend(['--supervision-state-dir', state_dir])
                start_commands.append([*start, 'start'])
            report('dashboard is active. Stop it, retry the update, then start it again using its original environment.',
                   stop_commands, after=start_commands)
WRITER_QUIESCENCE
  fi
fi

# The maintenance update is deliberately narrower than an explicit install.
# Refuse occupied foreign destinations before modifying any artifact, then
# check each destination again immediately before an owned replacement.
CODEX_OLD_BLOCK=() ; AGY_OLD_BLOCK=()
if $OWNED_UPDATE; then
  if { $DO_DOC && $WANT_CODEX; } || $RETAINED_CODEX_BLOCK; then
    old_digest="$(python3 "$SCRIPT_DIR/codex/scripts/agent-roster.py" check-owned --home "$HOME" --block "$KIT_GLOBAL/codex-AGENTS.block.md")"
    CODEX_OLD_BLOCK=(--expected-old-digest "$old_digest")
  fi
  if { $DO_DOC && $WANT_AGY; } || $RETAINED_AGY_BLOCK; then
    old_digest="$(python3 "$SCRIPT_DIR/codex/scripts/agent-roster.py" check-owned --home "$HOME" --target .gemini/config/AGENTS.md --marker agy-agents --block "$KIT_GLOBAL/agy-AGENTS.block.md")"
    AGY_OLD_BLOCK=(--expected-old-digest "$old_digest")
    if [[ -e "$KIT_GLOBAL/agy-AGENTS.block.sha256" || -L "$KIT_GLOBAL/agy-AGENTS.block.sha256" ]] && ! unchanged_installed_item "$KIT_GLOBAL/agy-AGENTS.block.sha256"; then
      echo "Update refused: changed Antigravity block digest; preserved." >&2; exit 1
    fi
  fi
  for path in ${PLAN_DST[@]+"${PLAN_DST[@]}"} ${RET_DST[@]+"${RET_DST[@]}"}; do
    if [[ -e "$path" || -L "$path" ]] && ! unchanged_installed_item "$path"; then
      echo "Update refused: changed or foreign asset $path; preserved." >&2; exit 1
    fi
  done
fi
INSTALL_START_LINE=0
if [[ -f "$MANIFEST" ]]; then INSTALL_START_LINE="$(wc -l < "$MANIFEST")"; fi

# ── Execute ────────────────────────────────────────────────────────────────
record_install() { # $1=mode $2=dest $3=src $4=backup — append one manifest line
  mkdir -p "$KIT_GLOBAL"
  local content_hash=""
  if [[ "$1" == copy ]]; then content_hash="$(item_digest "$2")"; fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$1" "$2" "$3" "${4:-}" "$content_hash" >> "$MANIFEST"
}

move_aside() { # $1=path $2=its backup — one generation: an older backup is replaced
  rm -rf "$2"
  mkdir -p "$(dirname "$2")"
  mv "$1" "$2"
}

next_backup_path() { # $1=occupied backup path -> first free numbered sibling
  local base="$1" n=1
  while [[ -e "$base.$n" || -L "$base.$n" ]]; do n=$((n+1)); done
  echo "$base.$n"
}

prior_backup() { # $1=destination -> latest backup recorded for it
  [[ -f "$MANIFEST" ]] || return 0
  D="$1" awk -F'\t' '$3 == ENVIRON["D"] { b = $5 } END { print b }' "$MANIFEST"
}

install_item() { # $1=src $2=dst
  local src="$1" dst="$2" bak="" item_mode
  item_mode="$(installation_mode "$dst")"
  if $OWNED_UPDATE && ! $DRY_RUN && [[ "$dst" == "$KIT_GLOBAL/dashboard" && "${PA2S_MANAGED_DASHBOARD_LAUNCHER:-0}" == 1 ]]; then
    if [[ "$item_mode" != copy || "$src" != "$SCRIPT_DIR/shared/scripts/dashboard.py" ||
          ! "${PA2S_OWNED_UPDATE_FD:-}" =~ ^[0-9]+$ || "${budget_lock_fd:-}" != "$PA2S_OWNED_UPDATE_FD" ||
          ! -f "$dst" || -L "$dst" || ! -x "$dst" ]] ||
       ! PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/shared/scripts/budget_cron.py" verify-lock "$KIT_GLOBAL" "$budget_lock_fd" ||
       ! unchanged_installed_item "$dst" || ! cmp -s "$src" "$dst"; then
      echo "Update refused: the managed dashboard launcher could not be verified. Retry the preserving update." >&2
      exit 1
    fi
    bak="$(prior_backup "$dst")"
    record_install copy "$dst" "$src" "$bak"
    note "  preserve already published dashboard launcher $dst"
    return
  fi
  if [[ "$dst" == "$KIT_GLOBAL/pa2s" && ( -e "$dst" || -L "$dst" ) ]] && ! unchanged_installed_item "$dst"; then
    echo "  preserve foreign maintenance launcher $dst; resolve it explicitly before using pa2s." >&2
    if $OWNED_UPDATE; then exit 1; fi
    return
  fi
  if retained_index "$dst" >/dev/null && ! unchanged_installed_item "$dst"; then
    echo "Retained feature changed after the name migration preview: $dst; preserved; retry the installer." >&2
    exit 1
  fi
  if [[ -e "$dst" || -L "$dst" ]]; then
    if $OWNED_UPDATE && ! unchanged_installed_item "$dst"; then
      echo "Update refused: $dst changed after preview; preserved." >&2; exit 1
    fi
    case "$ON_EXIST" in
      skip)      SKIPPED=$((SKIPPED+1)); note "  skip     $dst (exists)"; return ;;
      backup)
        bak="$(prior_backup "$dst")"
        if unchanged_installed_item "$dst"; then
          $DRY_RUN || rm -rf "$dst"
          if [[ -n "$bak" ]]; then note "  keep backup $bak; replace unchanged kit file $dst"
          else note "  replace unchanged kit file $dst"; fi
        elif [[ -n "$bak" && ( -e "$bak" || -L "$bak" ) ]] && recorded_by_kit "$dst"; then
          bak="$(next_backup_path "$(backup_path "$dst")")"
          $DRY_RUN || move_aside "$dst" "$bak"
          echo "  backup   $dst -> $bak (changed since installation)"
        else
          bak="$(backup_path "$dst")"
          if [[ -e "$bak" || -L "$bak" ]]; then
            echo "Cannot back up $dst: $bak already exists and would be replaced. Resolve it first." >&2
            exit 1
          fi
          $DRY_RUN || move_aside "$dst" "$bak"
          echo "  backup   $dst -> $bak"
        fi ;;
      overwrite) $DRY_RUN || rm -rf "$dst"; echo "  remove   $dst (overwrite)" ;;
    esac
  elif [[ "$ON_EXIST" == backup ]]; then
    bak="$(prior_backup "$dst")"
    if [[ -n "$bak" && ( -e "$bak" || -L "$bak" ) ]]; then
      note "  keep backup $bak; reinstall absent kit file $dst"
    else
      bak=""
    fi
  fi
  if $DRY_RUN; then note "  [dry]    $item_mode $dst"; return; fi
  mkdir -p "$(dirname "$dst")"
  if [[ "$item_mode" == symlink ]]; then ln -s "$src" "$dst"; else cp -r "$src" "$dst"; fi
  record_install "$item_mode" "$dst" "$src" "$bak"
  note "  $item_mode   $dst"
}

retire_item() { # $1=destination $2=the source the kit shipped it from — under skip, never called
  local dst="$1" bak=""
  if $OWNED_UPDATE; then
    if [[ ! -e "$dst" && ! -L "$dst" ]]; then
      bak="$(prior_backup "$dst")"
      $DRY_RUN || record_install retired "$dst" "$2" "$bak"
      note "  retired record $dst (already absent)"
      return
    fi
    if ! unchanged_installed_item "$dst"; then
      echo "Update refused: retired asset $dst changed after preview; preserved." >&2; exit 1
    fi
  fi
  case "$ON_EXIST" in
    backup)
      bak="$(backup_path "$dst")"
      if [[ -e "$bak" || -L "$bak" ]]; then bak="$(next_backup_path "$bak")"; fi
      $DRY_RUN || move_aside "$dst" "$bak"
      echo "  backup   $dst -> $bak (retired)" ;;
    overwrite) $DRY_RUN || rm -rf "$dst"; echo "  remove   $dst (retired)" ;;
  esac
  # The log's last line for the path now says the kit put nothing there: a file
  # made there later is not taken for the kit's, and --restore-backups can put
  # this one back.
  $DRY_RUN || record_install retired "$dst" "$2" "$bak"
}

# Recheck the whole retained dependency group before any member is written.
# The inventory declares its order, including store and cron_lock before their importers.
for destination in ${RETAINED_SUPERVISION_DST[@]+"${RETAINED_SUPERVISION_DST[@]}"}; do
  if ! index="$(retained_index "$destination")" || [[ ! -f "$destination" || ! -f "$SCRIPT_DIR/shared/supervision/${destination##*/}" ]] ||
     [[ "$(D="$destination" awk -F'\t' '$3 == ENVIRON["D"] { m=$2 } END { print m }' "$MANIFEST")" != "${RETAINED_MODE[$index]}" ]] ||
     ! PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/shared/scripts/install_inventory.py" owns --kit "$KIT_GLOBAL" --source "$destination"; then
    echo "Retained supervision companion changed after preview: $destination; no group member replaced. Resolve ownership and retry." >&2
    exit 1
  fi
done
if $VERBOSE; then echo "── Installing ──"
elif [[ "${PA2S_BOOTSTRAP_SUMMARY:-0}" != 1 ]]; then echo "Installing PA²S (${#PLAN_SRC[@]} items) for:$SELECTED_CLIENTS ..."
fi
i=0
while [[ $i -lt ${#PLAN_SRC[@]} ]]; do
  install_item "${PLAN_SRC[$i]}" "${PLAN_DST[$i]}"
  i=$((i+1))
done

# After the installs, so a failed install never leaves a runtime with neither
# the old files nor the new ones.
if [[ "$ON_EXIST" != skip && ${#RET_DST[@]} -gt 0 ]]; then
  echo "── Retiring ──"
  i=0
  while [[ $i -lt ${#RET_DST[@]} ]]; do
    retire_item "${RET_DST[$i]}" "${RET_SRC[$i]}"
    i=$((i+1))
  done
fi

# Rewrite only verified kit cron assignments/markers with their upgraded
# installed owners. An upgrade never edits the operator's shell profiles.
if $HAD_INSTALLATION && ! $DRY_RUN && [[ "$ON_EXIST" != skip && -f "$KIT_GLOBAL/env-migrate.py" ]] &&
   { [[ -f "$KIT_GLOBAL/supervision/cron.py" ]] || [[ -f "$KIT_GLOBAL/budget_cron.py" ]]; } &&
   cmp -s "$SCRIPT_DIR/shared/scripts/env-migrate.py" "$KIT_GLOBAL/env-migrate.py"; then
  cron_options=(--cron-only --apply)
  $RETAINED_SUPERVISION_HELD && cron_options+=(--preserve-supervision-cron)
  PYTHONDONTWRITEBYTECODE=1 PA2S_HOME="$KIT_GLOBAL" quiet python3 "$KIT_GLOBAL/env-migrate.py" "${cron_options[@]}"
fi

# Review round 2, finding 1: this must run here, in the EXECUTE phase, after the Installing
# loop above has actually written the new files -- never in the planning phase, which ran
# against whatever `register.py` was PREVIOUSLY on disk (an update's own `active_clients()`
# call used to fail against an older installed copy that predates it, silently, under the
# `2>/dev/null || true` below this comment used to carry). Everything from the Confirm gate
# above onward never runs at all once the operator declines, so an upgrade here never writes
# anything a declined install should not have. Finding 2: the upgrade itself
# (`register.refresh_registered_commands`) touches only the command/timeout of an event this
# runtime ALREADY has registered, and removes a kit-owned group under an event this installed
# version no longer registers at all -- e.g. the `PostToolUse` entry an earlier install made
# for the retired milestone M3 automatic checkpoint request
# (docs/briefs/2026-12-17-retire-automatic-checkpoint.md) -- leaving a foreign hook on that same
# event untouched either way. Unconditional on $DO_MEMORY -- this also runs an UPDATE that does
# not reselect the feature this time, as long as it was registered by an earlier run.
#
# Review round 3, finding 2: this loads the CHECKOUT's own `shared/memory/register.py`, never
# whatever is already installed at `$KIT_GLOBAL/memory/register.py` -- under `--on-exist skip`
# (the interactive default), an update over an older copy-mode install leaves that installed
# file exactly as it was, which can predate `active_clients()` entirely and raise
# `AttributeError` for every such run, selecting memory this time or not. `register.py`'s own
# `register.py`'s `codex_home()` reads `CODEX_HOME` and both HOME override names are pinned to `$KIT_GLOBAL`
# so active-client detection and hook refresh target this installation (and its symlink aliases)
# rather than an unrelated inherited override. Either
# way, a failure here (a missing module on a stripped-down checkout, a permission error, a
# traceback from client config this version of `register.py` cannot parse) is reported as a
# warning line and never aborts the install: every step after this one, scope-guard and
# verification-warnings registration and the summary, must still run.
MEMORY_REGISTER_SOURCE="$SCRIPT_DIR/shared/memory/register.py"
# Tracks the one true outcome of this run's own refresh attempt -- "refreshed", "dry" or
# "failed" -- so the closing summary's own "(hook command/timeout refreshed this run)" note can
# say so only when a refresh genuinely ran and succeeded, never on a --dry-run (which never
# calls refresh_registered_commands at all, only echoes the plan above) and never when the
# refresh itself printed the warning just above.
MEMORY_REFRESH_STATUS=""
if [[ -f "$MEMORY_REGISTER_SOURCE" ]]; then
  MEMORY_REFRESH_ERR="$(mktemp)"
  if ACTIVE_MEMORY_CLIENTS="$(PA2S_HOME="$KIT_GLOBAL" python3 -c "
import importlib.util
spec = importlib.util.spec_from_file_location('register', '$MEMORY_REGISTER_SOURCE')
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)
selected = set('$SELECTED_CLIENTS'.split())
if '$BRAND_MIGRATION' == 'true':
    selected.update(('agy', 'opencode'))
print(' '.join(c for c in register.active_clients() if c in selected))
" 2>"$MEMORY_REFRESH_ERR")"; then
    if [[ -n "$ACTIVE_MEMORY_CLIENTS" ]]; then
      if $DRY_RUN; then
        note "  [dry]    refresh the memory hook command/timeout already active for: $ACTIVE_MEMORY_CLIENTS"
        MEMORY_REFRESH_STATUS="dry"
      else
        note "Refreshing the memory hook command/timeout already active for: $ACTIVE_MEMORY_CLIENTS"
        if PA2S_HOME="$KIT_GLOBAL" python3 -c "
import importlib.util
spec = importlib.util.spec_from_file_location('register', '$MEMORY_REGISTER_SOURCE')
register = importlib.util.module_from_spec(spec)
spec.loader.exec_module(register)
from pathlib import Path
installed = Path('$KIT_GLOBAL/memory/register.py')
current = installed.is_file() and installed.read_bytes() == Path('$MEMORY_REGISTER_SOURCE').read_bytes()
for runtime in '$ACTIVE_MEMORY_CLIENTS'.split():
    rename = current
    if runtime == 'opencode':
        adapter = Path('$KIT_GLOBAL/memory-opencode/memory.ts')
        rename = rename and adapter.is_file() and adapter.read_bytes() == Path('$SCRIPT_DIR/opencode/plugins/memory.ts').read_bytes()
    register.refresh_registered_commands(runtime, False, rename=rename)
    if not rename and runtime in ('opencode', 'agy'):
        print('  retained prior registration until the memory feature is updated; reinstall memory to complete the name migration')
" 2>"$MEMORY_REFRESH_ERR"; then
          MEMORY_REFRESH_STATUS="refreshed"
        else
          echo "  warn     could not refresh the memory hook command/timeout; run \`recall on $ACTIVE_MEMORY_CLIENTS\` by hand ($(tail -n1 "$MEMORY_REFRESH_ERR"))" >&2
          MEMORY_REFRESH_STATUS="failed"
        fi
      fi
    fi
  else
    echo "  warn     could not tell which clients have the memory hook registered, so it was not refreshed; run \`recall on <client>\` by hand if it needs one ($(tail -n1 "$MEMORY_REFRESH_ERR"))" >&2
    MEMORY_REFRESH_STATUS="failed"
  fi
  rm -f "$MEMORY_REFRESH_ERR"
fi

# Preserve the activation state of already-owned OpenCode registrations while
# switching their filenames once both the installed helper and adapter are current.
if { $WANT_OC || $BRAND_MIGRATION; } && ! $DRY_RUN; then
  python3 - "$SCRIPT_DIR" "$KIT_GLOBAL" "$DO_DOC" "$WANT_OC" <<'PLUGIN_NAMES'
import importlib.util, pathlib, sys, os
source, kit = map(pathlib.Path, sys.argv[1:3])
for feature, name, adapter, helper, entry in (
    ('scope-guard', 'scope-guard', 'scope-guard.ts', 'scope_guard_register.py', 'scope_guard_register.py'),
    ('verification-warnings', 'verification-warnings', 'verification-warnings.ts', 'register.py', 'verification_warnings_register.py'),
):
    old = pathlib.Path.home() / '.config/opencode/plugins' / ('mrcall-' + name + '.ts')
    installed_helper = kit / feature / helper
    installed_adapter = kit / feature / 'opencode' / adapter
    if not old.is_symlink() or old.resolve() != installed_adapter.resolve():
        continue
    if not (installed_helper.is_file() and installed_adapter.is_file()
            and installed_helper.read_bytes() == (source / 'shared/scripts' / entry).read_bytes()
            and installed_adapter.read_bytes() == (source / 'opencode/plugins' / adapter).read_bytes()):
        print(f'  retained prior {feature} registration until its installed feature is updated')
        continue
    spec = importlib.util.spec_from_file_location('pa2s_' + name.replace('-', '_'), installed_helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if feature == 'scope-guard':
        module.mutate_opencode(True, False)
    else:
        module.mutate('opencode', True, False)
# The retired feature is removed by a selected doc-harness install. A partial
# install retains its prior activation and changes only the verified filename.
if sys.argv[3:5] != ['true', 'true']:
    old = pathlib.Path.home() / '.config/opencode/plugins/mrcall-auto-av'
    current = old.with_name('pa2s-auto-av')
    target = kit / 'auto-av/opencode-v2'
    if old.is_symlink() and old.lstat().st_uid == os.getuid() and old.resolve() == target.resolve():
        previous = source / 'opencode/plugins/auto-av-v2'
        helper = kit / 'auto-av/auto_av.py'
        if (helper.is_file() and helper.read_bytes() == (source / 'shared/scripts/auto_av.py').read_bytes() and
                all((target / name).is_file() and (target / name).read_bytes() == (previous / name).read_bytes()
                    for name in ('index.js', 'package.json', 'protocol.js'))):
            if not current.is_symlink():
                current.symlink_to(target, target_is_directory=True)
            elif current.lstat().st_uid != os.getuid() or current.resolve() != target.resolve():
                raise SystemExit(f'PA²S plugin name migration refused: current path occupied by a foreign plugin: {current}')
            old.unlink()
        else:
            print('  retained prior automatic-av registration until its installed plugin is updated')
PLUGIN_NAMES
fi

# A hook that an earlier version registered can stop the client when its script is missing. Correct it
# whatever features this run selects: a registration outlives the choice of its feature.
for runtime in claude codex; do
  [[ " $SELECTED_CLIENTS " == *" $runtime "* ]] || continue
  if $OWNED_UPDATE; then
    if $DRY_RUN; then python3 "$SCRIPT_DIR/shared/scripts/repair_hooks.py" "$runtime" --dry-run --on-exist "$ON_EXIST"
    else python3 "$SCRIPT_DIR/shared/scripts/repair_hooks.py" "$runtime"; fi
  elif $DRY_RUN; then python3 "$SCRIPT_DIR/shared/scripts/repair_hooks.py" "$runtime" --dry-run --on-exist "$ON_EXIST" || true
  else python3 "$SCRIPT_DIR/shared/scripts/repair_hooks.py" "$runtime" || true  # it has printed its warning
  fi
done

if $DO_SCOPE; then
  register_scope_guard() { # $1=runtime $2=registry path
    local runtime="$1" registry="$2"
    if $DRY_RUN; then
      note "  [dry]    register scope guard for $runtime in $registry"
    else
      quiet python3 "$KIT_GLOBAL/scope-guard/scope_guard_register.py" "$runtime" on
    fi
  }
  $ACTIVATE_CC && register_scope_guard claude "$CC_DIR/settings.json"
$ACTIVATE_CODEX && register_scope_guard codex "$HOME/.codex/hooks.json"
  $ACTIVATE_OC && register_scope_guard opencode "$OC_DIR/plugins/pa2s-scope-guard.ts"
fi
for runtime in ${WARNING_RUNTIMES[@]+"${WARNING_RUNTIMES[@]}"}; do
  if $DRY_RUN; then note "  [dry] register verification warnings for $runtime"
  else quiet python3 "$KIT_GLOBAL/verification-warnings/register.py" "$runtime" on
  fi
done
if { $DO_DOC && $WANT_CODEX; } || $RETAINED_CODEX_BLOCK; then
  if $DRY_RUN; then
    note "  [dry]    install kit block in $HOME/.codex/AGENTS.md"
  else
    python3 "$KIT_GLOBAL/codex-agent-roster.py" on --home "$HOME" \
      --block "$KIT_GLOBAL/codex-AGENTS.block.md" --on-exist "$ON_EXIST" ${CODEX_OLD_BLOCK[@]+"${CODEX_OLD_BLOCK[@]}"}
  fi
fi
if { $DO_DOC && $WANT_AGY; } || $RETAINED_AGY_BLOCK; then
  AGY_BLOCK_SHA="$KIT_GLOBAL/agy-AGENTS.block.sha256"
  if $DRY_RUN; then
    note "  [dry]    install kit block in $AGY_CONFIG_DIR/AGENTS.md"
  elif ! verify_installed_source "$SCRIPT_DIR/codex/scripts/agent-roster.py" "$KIT_GLOBAL/agy-agent-roster.py" ||
       ! verify_installed_source "$SCRIPT_DIR/agy/AGENTS.block.md" "$KIT_GLOBAL/agy-AGENTS.block.md"; then
    echo "Antigravity block install skipped: preserved helper or template is foreign or modified." >&2
    exit 1
  else
    sha_before="" ; sha_bak=""
    if [[ -f "$AGY_BLOCK_SHA" && ! -L "$AGY_BLOCK_SHA" ]]; then
      sha_before="$(item_digest "$AGY_BLOCK_SHA")"
    fi
    if [[ "$ON_EXIST" == backup && ( -e "$AGY_BLOCK_SHA" || -L "$AGY_BLOCK_SHA" ) ]] && ! unchanged_installed_item "$AGY_BLOCK_SHA"; then
      sha_bak="$(backup_path "$AGY_BLOCK_SHA")"
      if [[ -e "$sha_bak" || -L "$sha_bak" ]]; then sha_bak="$(next_backup_path "$sha_bak")"; fi
      move_aside "$AGY_BLOCK_SHA" "$sha_bak"
      sha_before=""
    elif [[ "$ON_EXIST" == overwrite && ( -e "$AGY_BLOCK_SHA" || -L "$AGY_BLOCK_SHA" ) ]]; then
      rm -rf "$AGY_BLOCK_SHA"
      sha_before=""
    fi
    python3 "$KIT_GLOBAL/agy-agent-roster.py" on --home "$HOME" \
      --target .gemini/config/AGENTS.md --marker agy-agents \
      --block "$KIT_GLOBAL/agy-AGENTS.block.md" \
      --digest-file "$AGY_BLOCK_SHA" --on-exist "$ON_EXIST" ${AGY_OLD_BLOCK[@]+"${AGY_OLD_BLOCK[@]}"}
    if [[ -f "$AGY_BLOCK_SHA" && ! -L "$AGY_BLOCK_SHA" ]]; then
      sha_after="$(item_digest "$AGY_BLOCK_SHA")"
      if [[ -n "$sha_bak" || -z "$sha_before" || "$sha_after" != "$sha_before" ]]; then
        record_install copy "$AGY_BLOCK_SHA" "$SCRIPT_DIR/agy/AGENTS.block.md" "$sha_bak"
      fi
    fi
  fi
fi
if $DO_DOC; then
  if $DRY_RUN; then
    note "  [dry]    retire owned old completion hooks and automatic-av registrations for selected runtimes"
  elif ! unchanged_installed_item "$KIT_GLOBAL/auto-av/auto_av.py" ||
       ! unchanged_installed_item "$KIT_GLOBAL/auto-av/av.md" ||
       ! unchanged_installed_item "$KIT_GLOBAL/auto-av/selector.md" ||
       ! unchanged_installed_item "$KIT_GLOBAL/auto-av/retired_completion.py"; then
    echo "  Automatic av retirement skipped: preserved helper or shared asset is foreign or modified; registrations were not changed."
  else
    if $WANT_CODEX; then quiet python3 "$KIT_GLOBAL/auto-av/auto_av.py" retire; fi
    if $WANT_CC; then quiet python3 "$KIT_GLOBAL/auto-av/auto_av.py" off --runtime claude; fi
    if $WANT_CODEX; then quiet python3 "$KIT_GLOBAL/auto-av/auto_av.py" off --runtime codex; fi
    if $WANT_OC; then quiet python3 "$KIT_GLOBAL/auto-av/auto_av.py" off --runtime opencode; fi
  fi
fi

if $OWNED_UPDATE && [[ "$MEMORY_REFRESH_STATUS" == failed ]]; then
  echo "Update incomplete: retained memory registration could not be verified; correct the reported problem before retrying." >&2
  exit 1
fi
if ! $DRY_RUN; then
  # The closing report states where the launcher is and why it is not on PATH.
  PYTHONDONTWRITEBYTECODE=1 quiet python3 "$SCRIPT_DIR/shared/scripts/install_inventory.py" alias --kit "$KIT_GLOBAL"
  DASHBOARD_CLIENTS=""
  if $DO_DASHBOARD; then
    for runtime in $SELECTED_CLIENTS; do DASHBOARD_CLIENTS="${DASHBOARD_CLIENTS:+$DASHBOARD_CLIENTS,}$runtime"; done
  fi
  INSTALL_RELEASE=""
  if [[ "$MODE" == copy && "${PA2S_BOOTSTRAP_TEMP_SOURCE:-0}" == 1 && -n "${PA2S_INSTALL_RELEASE:-}" &&
        "$(basename "$SCRIPT_DIR")" == "pa2s-${PA2S_INSTALL_RELEASE#v}" ]]; then
    INSTALL_RELEASE="$PA2S_INSTALL_RELEASE"
  fi
  resolution=()
  if ! $OWNED_UPDATE && [[ "$MODE" == copy && "$FEATURES" == dashboard ]]; then
    resolution+=(--resolve-legacy-dashboard)
  fi
  PYTHONDONTWRITEBYTECODE=1 python3 "$SCRIPT_DIR/shared/scripts/install_inventory.py" publish \
    --kit "$KIT_GLOBAL" --source "$SCRIPT_DIR/shared/scripts/install_inventory.py" \
    --start-line "$INSTALL_START_LINE" --release "$INSTALL_RELEASE" --dashboard-clients "$DASHBOARD_CLIENTS" \
    ${resolution[@]+"${resolution[@]}"} --expected "${PLAN_DST[@]}"
fi

# ── Summary ────────────────────────────────────────────────────────────────
still=${#WAIT_DST[@]} ; [[ "$ON_EXIST" != skip ]] || still=$((still + ${#RET_DST[@]}))
if [[ $still -gt 0 ]]; then
  echo "  Retired names: $still file(s) the kit once installed are still in place, listed above with what completes the migration."
fi
if [[ $SKIPPED -gt 0 ]]; then
  echo "  Left unchanged: $SKIPPED existing item(s) were not installed over (--on-exist skip; --verbose lists them)."
fi
$DRY_RUN && $AGENTS_PLANNED && note "  Agents: Claude Code/OpenCode read the $BUDGET budget's renderings ($BUDGET_FROM)."
$DRY_RUN && $DO_DOC && note "  Automatic av: owned registrations are retired when management assets are trusted; foreign registrations are preserved. Loaded plugins may require a session restart."
$DO_DOC && $WANT_CODEX && note "  Codex agents: roles inherit the session model; /ai-budget does not switch them."
$DO_DOC && $WANT_AGY && note "  Antigravity agents: roles inherit the session model; /ai-budget does not switch them."
if [[ -n "${ACTIVE_MEMORY_CLIENTS:-}" ]]; then
  case "${MEMORY_REFRESH_STATUS:-}" in
    refreshed) echo "  Memory active for: $ACTIVE_MEMORY_CLIENTS (hook command/timeout refreshed this run)" ;;
    dry) note "  Memory active for: $ACTIVE_MEMORY_CLIENTS (dry-run: hook command/timeout would be refreshed, nothing was written)" ;;
    failed) echo "  Memory active for: $ACTIVE_MEMORY_CLIENTS (hook command/timeout NOT refreshed this run; see the warning above)" ;;
  esac
fi
# get.sh registers hooks after this installer and then reports once, itself.
if [[ "${PA2S_BOOTSTRAP_SUMMARY:-0}" == 1 ]]; then exit 0; fi
if $DRY_RUN; then
  echo
  echo "── Done ──"
  echo "(dry-run — nothing was written)"
  exit 0
fi
closing_clients="${SELECTED_CLIENTS# }"
print_summary "${closing_clients// /,}"
