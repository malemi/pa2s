#!/usr/bin/env bash
set -euo pipefail

# ──────────────────────────────────────────────────────────────────────────
# PA²S uninstaller — manifest-driven.
# Removes EXACTLY what ./install.sh recorded in the install log; no guessing.
#   log: ~/.config/pa2s/installed.tsv  (timestamp, mode, dest, src, backup, optional copy digest)
#
# Flags:
#   --dry-run           show what would be removed, change nothing
#   --yes               skip the confirmation
#   --restore-backups   move each recorded backup back into place after removal:
#                       a <file>.bak, or a directory under
#                       ~/.config/pa2s/backups/. A file the install
#                       retired comes back the same way.
#   --help
# ──────────────────────────────────────────────────────────────────────────

KIT_GLOBAL="$HOME/.config/pa2s"
LEGACY_KIT_GLOBAL="$HOME/.config/mrcall-ai-kit"
if [[ -f "$LEGACY_KIT_GLOBAL/installed.tsv" && ! -e "$KIT_GLOBAL/installed.tsv" && ! -L "$KIT_GLOBAL/installed.tsv" ]]; then
  KIT_GLOBAL="$LEGACY_KIT_GLOBAL"
fi
# Only bridge overrides to historical child helpers when their installed
# release predates the canonical mappings.
if [[ "$KIT_GLOBAL" == "$LEGACY_KIT_GLOBAL" ]] || ! grep -q 'PA2S_OPENROUTER_API' "$KIT_GLOBAL/env-migrate.py" 2>/dev/null; then
  if [ -n "${PA2S_HOME:-}" ]; then export MRCALL_KIT_HOME="$PA2S_HOME"; fi
  if [ -n "${PA2S_DIR:-}" ]; then export MRCALL_KIT_DIR="$PA2S_DIR"; fi
  if [ -n "${PA2S_MEMORY_HOME:-}" ]; then export MRCALL_KIT_MEMORY_HOME="$PA2S_MEMORY_HOME"; fi
  if [ -n "${PA2S_BOARD_HOME:-}" ]; then export MRCALL_KIT_BOARD_HOME="$PA2S_BOARD_HOME"; fi
  if [ -n "${PA2S_DASHBOARD_HOME:-}" ]; then export MRCALL_KIT_DASHBOARD_HOME="$PA2S_DASHBOARD_HOME"; fi
  if [ -n "${PA2S_MEMORY_SLICE_TIMEOUT:-}" ]; then export MRCALL_KIT_MEMORY_SLICE_TIMEOUT="$PA2S_MEMORY_SLICE_TIMEOUT"; fi
  if [ -n "${PA2S_OPENCODE_RUN_TIMEOUT_MS:-}" ]; then export MRCALL_KIT_OPENCODE_RUN_TIMEOUT_MS="$PA2S_OPENCODE_RUN_TIMEOUT_MS"; fi
  if [ -n "${PA2S_SESSION_MEMORY:-}" ]; then export MRCALL_KIT_SESSION_MEMORY="$PA2S_SESSION_MEMORY"; fi
  if [ -n "${PA2S_SUPERVISION_LEDGER:-}" ]; then export MRCALL_SUPERVISION_LEDGER="$PA2S_SUPERVISION_LEDGER"; fi
  if [ -n "${PA2S_SUPERVISION_RUNTIME:-}" ]; then export MRCALL_SUPERVISION_RUNTIME="$PA2S_SUPERVISION_RUNTIME"; fi
  if [ -n "${PA2S_VERIFICATION_WARNINGS_STATE:-}" ]; then export MRCALL_VERIFICATION_WARNINGS_STATE="$PA2S_VERIFICATION_WARNINGS_STATE"; fi
  if [ -n "${PA2S_SCOPE_GUARD_CORE:-}" ]; then export MRCALL_SCOPE_GUARD_CORE="$PA2S_SCOPE_GUARD_CORE"; fi
  export MRCALL_KIT_HOME="$KIT_GLOBAL"
fi
export PA2S_HOME="$KIT_GLOBAL"
MANIFEST="$KIT_GLOBAL/installed.tsv"
DRY_RUN=false ; ASSUME_YES=false ; RESTORE=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)          DRY_RUN=true ;    shift ;;
    --yes|-y)           ASSUME_YES=true ; shift ;;
    --restore-backups)  RESTORE=true ;    shift ;;
    --help|-h)
      echo "Usage: ./uninstall.sh [--dry-run] [--yes] [--restore-backups]"
      echo "Removes unchanged kit-owned assets recorded in $MANIFEST; preserves modified or foreign content."
      exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

if $DRY_RUN; then export PYTHONDONTWRITEBYTECODE=1; fi
if [[ -e "$HOME/.config/.pa2s-migration" || -L "$HOME/.config/.pa2s-migration" ]]; then
  echo "PA²S directory migration recovery is pending; retry the installer before uninstalling." >&2
  exit 1
fi

[[ -f "$MANIFEST" ]] || { echo "No install manifest at $MANIFEST — nothing to uninstall."; exit 0; }

# Unique destinations in order of first appearance, last line wins (re-installs
# append duplicate lines). Indexed arrays, one per field, and a lookup from a
# destination to its position: the bash a Mac ships (3.2) has no associative
# arrays and no `[[ -v ]]`.
order=() ; MODE_AT=() ; SRC_AT=() ; BAK_AT=() ; HASH_AT=()
# Prints the position of a destination; fails when the manifest does not name it.
index_of() {
  local i
  for ((i = 0; i < ${#order[@]}; i++)); do
    [[ "${order[$i]}" == "$1" ]] && { echo "$i"; return 0; }
  done
  return 1
}
read_manifest() {
  order=() ; MODE_AT=() ; SRC_AT=() ; BAK_AT=() ; HASH_AT=()
  while IFS= read -r line || [[ -n "${line:-}" ]]; do
    IFS=$'\x1f' read -r ts mode dest src bak content_hash <<< "${line//$'\t'/$'\x1f'}"
    [[ -n "${dest:-}" ]] || continue
    i="$(index_of "$dest")" || { i=${#order[@]}; order+=("$dest"); }
    if [[ "$mode" == retired && "$src" == */shared/scripts/install_inventory.py ]]; then
      bak="${BAK_AT[$i]:-}"
    fi
    MODE_AT[$i]="$mode" ; SRC_AT[$i]="$src" ; BAK_AT[$i]="${bak:-}" ; HASH_AT[$i]="${content_hash:-}"
  done < "$MANIFEST"
}
read_manifest

[[ ${#order[@]} -gt 0 ]] || { echo "Manifest is empty — nothing to uninstall."; exit 0; }

records() { index_of "$1" > /dev/null; }

# The fields of a destination the manifest names (empty for one it does not).
mode_of()   { local i; i="$(index_of "$1")" && echo "${MODE_AT[$i]}"; }
backup_of() { local i; i="$(index_of "$1")" && echo "${BAK_AT[$i]}"; }

# A backup that is a moved symlink may dangle, and still is one.
has_backup() { local b; b="$(backup_of "$1")"; [[ -n "$b" ]] && [[ -e "$b" || -L "$b" ]]; }

# Once an entry is handled, a file the kit did not put there may still sit at
# its path. No backup goes back onto an occupied foreign path.
item_digest() {
  python3 - "$1" <<'DIGEST'
from pathlib import Path
import hashlib, json, os, stat, sys
root = Path(sys.argv[1])
items = [root]
if root.is_dir() and not root.is_symlink():
    for base, directories, files in os.walk(root, followlinks=False):
        # Review A1a: running `recall` at all imports the memory package, which leaves a
        # `__pycache__` of compiled modules inside an installed copy-mode directory -- a byte-
        # for-byte change this digest never saw at install time, so the ownership check below
        # (and install.sh's own matching item_digest, computed once, before anything has ever
        # run) must never let it count. Pruned from `directories` too, not only excluded from
        # `items`, so os.walk never descends into it at all.
        directories[:] = [name for name in directories if name != '__pycache__']
        items.extend(Path(base) / name for name in directories + files)
records = []
for item in sorted(items):
    mode = item.lstat().st_mode
    payload = os.readlink(item) if item.is_symlink() else hashlib.sha256(item.read_bytes()).hexdigest() if item.is_file() else ''
    records.append([str(item.relative_to(root)), stat.S_IFMT(mode), stat.S_IMODE(mode), payload])
print(hashlib.sha256(json.dumps(records, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest())
DIGEST
}

owned_item() {
  local dest="$1" i source mode hash
  i="$(index_of "$dest")" || return 1
  source="${SRC_AT[$i]}" ; mode="${MODE_AT[$i]}" ; hash="${HASH_AT[$i]}"
  case "$dest" in
    "$HOME/.local/bin/pa2s"|"$KIT_GLOBAL/pa2s"|"$KIT_GLOBAL/install_inventory.py"|"$KIT_GLOBAL/installation.json")
      if ! python3 - "$dest" <<'OWNED_MAINTENANCE'
import os, sys
try:
    raise SystemExit(0 if os.lstat(sys.argv[1]).st_uid == os.getuid() else 1)
except OSError:
    raise SystemExit(1)
OWNED_MAINTENANCE
      then return 1; fi ;;
  esac
  if [[ -L "$dest" ]]; then
    [[ "$mode" == symlink && "$(readlink "$dest")" == "$source" ]]
  elif [[ "$mode" == copy && -n "$hash" && -e "$dest" ]]; then
    local actual
    actual="$(item_digest "$dest")"
    if [[ "$actual" == "$hash" ]]; then return 0; fi
    # Receipt publication can be interrupted after recording its next digest.
    # The unchanged prior receipt is still owned when its digest is historical.
    [[ "$dest" == "$KIT_GLOBAL/installation.json" ]] &&
      D="$dest" H="$actual" awk -F'\t' '$3 == ENVIRON["D"] && $2 == "copy" && $6 == ENVIRON["H"] { found=1 } END { exit !found }' "$MANIFEST"
  elif [[ "$mode" == copy && -e "$source" ]]; then
    if [[ -d "$dest" && -d "$source" ]]; then diff -qr "$source" "$dest" > /dev/null
    else cmp -s "$source" "$dest"
    fi
  else
    return 1
  fi
}

stays_occupied() {
  [[ -e "$1" || -L "$1" ]] && ! owned_item "$1"
}

echo "Uninstall plan (from $MANIFEST):"
for d in "${order[@]}"; do
  if [[ "$(mode_of "$d")" == retired ]]; then
    # The install removed the kit's file here and put nothing in its place.
    printf "  retired %s\n" "$d  [nothing to remove]"
  else
    state="$(mode_of "$d")"; [[ -e "$d" || -L "$d" ]] || state="$state, already gone"
    if [[ -e "$d" || -L "$d" ]] && ! owned_item "$d"; then
      printf "  keep    %s\n" "$d  [modified, foreign, or ownership unavailable]"
    else
      printf "  remove  %s\n" "$d  [$state]"
    fi
  fi
  if $RESTORE && has_backup "$d"; then
    if stays_occupied "$d"; then
      echo "          backup stays at $(backup_of "$d"): $d holds a file the kit did not put there"
    else
      echo "          then restore <- $(backup_of "$d")"
    fi
  fi
done
echo

if ! $DRY_RUN && ! $ASSUME_YES; then
  read -r -p "Proceed? [y/N] " a || true
  [[ "${a:-}" =~ ^[Yy] ]] || { echo "Aborted."; exit 0; }
fi

if $DRY_RUN; then RM="would remove"; RS="would restore"; else RM="removed"; RS="restored"; fi

# Registrations live in runtime-owned settings/plugin locations and therefore
# are not manifest artifacts. Remove only entries identified by the shared
# structural helper before that helper itself is uninstalled.
if records "$KIT_GLOBAL/router-hook.py" && [[ "$(mode_of "$KIT_GLOBAL/router-hook.py")" != retired ]]; then
  script="$KIT_GLOBAL/router-hook.py"
  if [[ -e "$script" || -L "$script" ]] && ! owned_item "$script"; then
    echo "Modified or foreign $script. Preserve it elsewhere and retry uninstall." >&2
    exit 1
  fi
  python3 - "$KIT_GLOBAL" "$DRY_RUN" <<'REMOVE_ROUTER'
from pathlib import Path
import json, os, shlex, shutil, sys, tempfile
kit = Path(sys.argv[1])
dry = sys.argv[2] == 'true'
flag = kit / 'router.on'
if flag.is_symlink() or flag.exists():
    info = flag.lstat()
    if flag.is_symlink() or not flag.is_file() or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_size:
        sys.exit(f'Unexpected router flag at {flag}. Preserve it elsewhere and retry uninstall.')

def owned(hook):
    if hook.get('type') != 'command':
        return False
    command = hook.get('command', '').removesuffix('; exit 0')
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return (len(words) == 2 and command.startswith('python3 ') and
            os.path.expandvars(os.path.expanduser(words[1])) == str(kit / 'router-hook.py'))

paths = {Path.home() / '.claude/settings.json'}
if os.environ.get('CLAUDE_CONFIG_DIR'):
    paths.add(Path(os.environ['CLAUDE_CONFIG_DIR']).expanduser() / 'settings.json')
for name in paths:
    if not os.path.lexists(name):
        continue
    path = name.resolve(strict=True)
    info = path.stat()
    if not path.is_file() or info.st_uid != os.getuid() or info.st_nlink != 1:
        sys.exit(f'Cannot safely edit {path}. Resolve ownership and retry uninstall.')
    before = path.read_bytes()
    settings = json.loads(before)
    hooks = settings.get('hooks', {})
    groups = hooks.get('UserPromptSubmit', [])
    changed = False
    for group in groups[:]:
        items = group.get('hooks', [])
        kept = [hook for hook in items if not owned(hook)]
        if len(kept) != len(items):
            changed = True
            if kept:
                group['hooks'] = kept
            else:
                groups.remove(group)
    if not changed:
        continue
    if not groups:
        del hooks['UserPromptSubmit']
    print(f'  {"would remove" if dry else "removing"} Claude model router hook from {path}')
    if not dry:
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(json.dumps(settings, indent=2, ensure_ascii=False) + '\n')
            shutil.copymode(path, tmp)
            if path.read_bytes() != before:
                sys.exit(f'{path} changed while editing hooks. Retry uninstall.')
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)
if flag.exists():
    print(f'  {"would remove" if dry else "removing"} {flag}')
    if not dry:
        flag.unlink()
REMOVE_ROUTER
fi
BUDGET_HELPER="$KIT_GLOBAL/budget_cron.py"
BUDGET_CRON_LOCK="$KIT_GLOBAL/cron_lock.py"
BUDGET_LOCKED=false
if records "$BUDGET_HELPER"; then
  if [[ ! -f "$BUDGET_HELPER" || ! -f "$BUDGET_CRON_LOCK" ]] || ! records "$BUDGET_CRON_LOCK" \
     || ! owned_item "$BUDGET_HELPER" || ! owned_item "$BUDGET_CRON_LOCK"; then
    echo "Cannot disable budget refresh safely: missing or modified owned helper. No assets were removed." >&2
    exit 1
  fi
  if $DRY_RUN; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$BUDGET_HELPER" cleanup "$KIT_GLOBAL" --dry-run
  else
    PYTHONDONTWRITEBYTECODE=1 python3 "$BUDGET_HELPER" prepare-lock "$KIT_GLOBAL"
    exec 9<> "$KIT_GLOBAL/.ai-budget.lock"
    PYTHONDONTWRITEBYTECODE=1 python3 "$BUDGET_HELPER" verify-lock "$KIT_GLOBAL" 9
    BUDGET_LOCKED=true
    read_manifest
    if ! owned_item "$BUDGET_HELPER" || ! owned_item "$BUDGET_CRON_LOCK"; then
      echo "Budget helper changed during uninstall planning; retry uninstall." >&2
      exit 1
    fi
    PYTHONDONTWRITEBYTECODE=1 python3 "$BUDGET_HELPER" cleanup "$KIT_GLOBAL"
  fi
fi
DASHBOARD_ENTRY="$KIT_GLOBAL/dashboard"
DASHBOARD_APP="$KIT_GLOBAL/dashboard_app"
if records "$DASHBOARD_ENTRY" || records "$DASHBOARD_APP"; then
  if [[ ! -f "$DASHBOARD_ENTRY" || ! -d "$DASHBOARD_APP" ]] || ! records "$DASHBOARD_ENTRY" || ! records "$DASHBOARD_APP" \
     || ! owned_item "$DASHBOARD_ENTRY" || ! owned_item "$DASHBOARD_APP"; then
    echo "Cannot stop or remove dashboard safely: missing or modified owned helper under $KIT_GLOBAL/dashboard*. No dashboard assets were removed." >&2
    exit 1
  fi
  if $DRY_RUN; then
    dash_status="$(PYTHONDONTWRITEBYTECODE=1 python3 "$DASHBOARD_ENTRY" status)"
    printf '  dashboard: %s\n' "$dash_status"
  elif $BUDGET_LOCKED; then
    PA2S_DASHBOARD_RESTORE_FD=9 PYTHONDONTWRITEBYTECODE=1 python3 "$DASHBOARD_ENTRY" stop
  else
    PYTHONDONTWRITEBYTECODE=1 python3 "$DASHBOARD_ENTRY" stop
  fi
fi
BOARD_ENTRY="$KIT_GLOBAL/board"
BOARD_APP="$KIT_GLOBAL/board_app"
if records "$BOARD_ENTRY" || records "$BOARD_APP"; then
  if [[ ! -f "$BOARD_ENTRY" || ! -d "$BOARD_APP" ]] || ! records "$BOARD_ENTRY" || ! records "$BOARD_APP" \
     || ! owned_item "$BOARD_ENTRY" || ! owned_item "$BOARD_APP"; then
    echo "Cannot stop or remove board safely: missing or modified owned helper under $KIT_GLOBAL/board*. No board assets were removed." >&2
    exit 1
  fi
  if [[ -f "$BOARD_APP/router.py" ]]; then
    if $DRY_RUN; then
      board_router_status="$(PYTHONDONTWRITEBYTECODE=1 python3 "$BOARD_ENTRY" router status)"
      printf '  board router: %s\n' "$board_router_status"
    else
      PYTHONDONTWRITEBYTECODE=1 python3 "$BOARD_ENTRY" router stop
    fi
  fi
fi
SUPERVISION_CLI="$KIT_GLOBAL/supervision/cli.py"
if records "$SUPERVISION_CLI"; then
  supervision_modules="cli.py store.py scheduler.py cron.py harness.py control.py ledger.py observe.py authority.py review.py"
  if records "$KIT_GLOBAL/supervision/cron_lock.py"; then supervision_modules="$supervision_modules cron_lock.py"; fi
  for module in $supervision_modules; do
    asset="$KIT_GLOBAL/supervision/$module"
    if [[ ! -f "$asset" ]] || ! records "$asset" || ! owned_item "$asset"; then
      echo "Cannot disable supervision safely: missing or modified owned helper $asset. No supervision assets were removed." >&2
      exit 1
    fi
  done
  if $DRY_RUN; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$SUPERVISION_CLI" deactivate-owned --dry-run
  else
    PYTHONDONTWRITEBYTECODE=1 python3 "$SUPERVISION_CLI" deactivate-owned
  fi
fi
SCOPE_REGISTER="$KIT_GLOBAL/scope-guard/scope_guard_register.py"
if [[ -f "$SCOPE_REGISTER" && -n "$(index_of "$SCOPE_REGISTER")" ]] && owned_item "$SCOPE_REGISTER"; then
  for runtime in claude codex opencode; do
    if $DRY_RUN; then
      python3 "$SCOPE_REGISTER" "$runtime" unregister --dry-run
    else
      python3 "$SCOPE_REGISTER" "$runtime" unregister
    fi
  done
fi
WARNINGS_REGISTER="$KIT_GLOBAL/verification-warnings/register.py"
if [[ -f "$WARNINGS_REGISTER" && -n "$(index_of "$WARNINGS_REGISTER")" ]] && owned_item "$WARNINGS_REGISTER"; then
  for runtime in claude codex opencode; do
    if $DRY_RUN; then python3 "$WARNINGS_REGISTER" "$runtime" unregister --dry-run
    else python3 "$WARNINGS_REGISTER" "$runtime" unregister
    fi
  done
fi
MEMORY_REGISTER="$KIT_GLOBAL/memory/register.py"
MEMORY_RECALL_ENTRY="$KIT_GLOBAL/recall"
# Review A1a: gated on `recall`'s OWN entry, not on the whole `memory/` package directory's
# digest. Any `recall` run leaves a `__pycache__` inside that directory (excluded from the
# digest itself above, but the two checks are kept independent on purpose): the real question
# this gate answers is "is the `recall` entry point about to disappear", since that is what
# leaves a hook pointing at nothing -- not "is every file of the memory package still exactly
# as installed". Checking `$MEMORY_RECALL_ENTRY`'s own ownership instead means this unregisters
# the hooks whenever `recall` itself is about to be removed by the loop below, regardless of
# what has happened inside `memory/` since install (this is also why `register.py` needs no
# `PYTHONDONTWRITEBYTECODE` guard here unlike the supervision CLI call above: run directly as
# the main script, it never creates its own `__pycache__` entry -- only `import`ing it would).
if [[ -f "$MEMORY_REGISTER" ]] && records "$MEMORY_RECALL_ENTRY" && owned_item "$MEMORY_RECALL_ENTRY"; then
  # recall's own CLI shape is `recall off [CLIENT...]` (action first; see
  # shared/memory/register.py), unlike the runtime-first scope-guard/
  # verification-warnings registration scripts above. Query the installed
  # register.py's own CLIENTS so an older copy kept under --on-exist skip
  # does not fail on `'agy'` while a current copy unregisters `agy` too.
  UNREGISTER_CLIENTS="$(PYTHONDONTWRITEBYTECODE=1 python3 - "$MEMORY_REGISTER" <<'MEM_CLIENTS'
import ast, pathlib, sys
try:
    tree = ast.parse(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))
    clients_val = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == 'CLIENTS':
                    clients_val = ast.literal_eval(node.value)
    clients = [c for c in (clients_val or ()) if c in ('claude', 'codex', 'opencode', 'agy')]
    print(' '.join(clients) if clients else 'claude codex opencode')
except Exception:
    print('claude codex opencode')
MEM_CLIENTS
  )"
  if $DRY_RUN; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$MEMORY_REGISTER" unregister $UNREGISTER_CLIENTS --dry-run
  else
    PYTHONDONTWRITEBYTECODE=1 python3 "$MEMORY_REGISTER" unregister $UNREGISTER_CLIENTS
  fi
fi
AV_REGISTER="$KIT_GLOBAL/auto-av/auto_av.py"
if [[ -f "$AV_REGISTER" ]] && records "$AV_REGISTER" && owned_item "$AV_REGISTER"; then
  for runtime in claude codex opencode; do
    if $DRY_RUN; then python3 "$AV_REGISTER" off --runtime "$runtime" --dry-run
    else python3 "$AV_REGISTER" off --runtime "$runtime"
    fi
  done
  if $DRY_RUN; then python3 "$AV_REGISTER" retire --dry-run
  else python3 "$AV_REGISTER" retire
  fi
fi
CODEX_ROSTER="$KIT_GLOBAL/codex-agent-roster.py"
CODEX_BLOCK="$KIT_GLOBAL/codex-AGENTS.block.md"
if [[ -f "$CODEX_ROSTER" && -f "$CODEX_BLOCK" && -n "$(index_of "$CODEX_ROSTER")" && -n "$(index_of "$CODEX_BLOCK")" ]] && owned_item "$CODEX_ROSTER" && owned_item "$CODEX_BLOCK"; then
  if $DRY_RUN; then
    python3 "$CODEX_ROSTER" off --home "$HOME" --block "$KIT_GLOBAL/codex-AGENTS.block.md" --dry-run
  else
    python3 "$CODEX_ROSTER" off --home "$HOME" --block "$KIT_GLOBAL/codex-AGENTS.block.md"
  fi
fi
AGY_BLOCK_SHA="$KIT_GLOBAL/agy-AGENTS.block.sha256"
if [[ -f "$AGY_BLOCK_SHA" ]] && records "$AGY_BLOCK_SHA" && owned_item "$AGY_BLOCK_SHA"; then
  python3 - "$HOME/.gemini/config/AGENTS.md" "$AGY_BLOCK_SHA" "$DRY_RUN" <<'AGY_OFF'
import hashlib, pathlib, re, sys
target = pathlib.Path(sys.argv[1])
sha_file = pathlib.Path(sys.argv[2])
dry_run = sys.argv[3] == "true"
if target.exists() and not sha_file.is_symlink() and sha_file.is_file():
    raw = target.read_bytes()
    current = raw.decode("utf-8")
    prefix = "pa2s" if "<!-- pa2s:agy-agents:start -->" in current else "mrcall-ai-kit"
    start = f"<!-- {prefix}:agy-agents:start -->"
    end = f"<!-- {prefix}:agy-agents:end -->"
    open_m = None
    seen = set()
    for m in re.finditer(r"<!-- (pa2s|mrcall-ai-kit):([a-z0-9-]+):(start|end) -->", current):
        namespace, name, kind = m.groups()
        if kind == "start":
            if open_m is not None or name in seen:
                print(f"KEPT global AGENTS.md: overlapping, nested, or duplicate kit markers ({name})")
                sys.exit(0)
            open_m = (namespace, name)
        else:
            if open_m != (namespace, name):
                print(f"KEPT global AGENTS.md: incomplete or mismatched kit markers ({name})")
                sys.exit(0)
            seen.add(name)
            open_m = None
    if open_m is not None:
        print(f"KEPT global AGENTS.md: incomplete or duplicate kit markers ({open_m})")
        sys.exit(0)
    if start in current:
        before, rest = current.split(start, 1)
        body, after = rest.split(end, 1)
        installed_block = start + body + end
        digest = hashlib.sha256(installed_block.rstrip("\n").encode("utf-8")).hexdigest()
        if digest != sha_file.read_text(encoding="utf-8").strip():
            print("KEPT modified global AGENTS.md kit block")
        elif dry_run:
            print(f"would off kit block in {target}")
        else:
            if after.startswith("\n"):
                after = after[1:]
            elif after.startswith("\r\n"):
                after = after[2:]
            new = before + after
            if new:
                target.write_bytes(new.encode("utf-8"))
            elif target.is_symlink():
                target.write_bytes(b"")
            else:
                target.unlink(missing_ok=True)
AGY_OFF
fi

removed=0
for d in "${order[@]}"; do
  if [[ "$(mode_of "$d")" == retired ]]; then
    :   # anything here now was put there after the retirement, and not by the kit
  elif [[ -L "$d" ]]; then
    tgt="$(readlink "$d" || true)"
    if owned_item "$d"; then
      $DRY_RUN || rm -f "$d"; echo "  $RM symlink  $d"; removed=$((removed + 1))
    else
      echo "  KEPT (symlink not ours -> $tgt)  $d"
    fi
  elif [[ -e "$d" ]]; then
    if owned_item "$d"; then
      $DRY_RUN || rm -rf "$d"; echo "  $RM  $d"; removed=$((removed + 1))
    else
      echo "  KEPT (modified, foreign, or ownership unavailable)  $d"
    fi
  else
    echo "  already gone  $d"
  fi
  if $RESTORE && has_backup "$d"; then
    if stays_occupied "$d"; then
      echo "  KEPT backup  $(backup_of "$d")  ($d holds a file the kit did not put there)"
    else
      $DRY_RUN || mv "$(backup_of "$d")" "$d"; echo "  $RS backup  $d"
    fi
  fi
done

if ! $DRY_RUN; then
  remaining="$(mktemp "$KIT_GLOBAL/installed.XXXXXX")"
  for d in "${order[@]}"; do
    if stays_occupied "$d"; then
      D="$d" awk -F '\t' '$3 == ENVIRON["D"] { line = $0 } END { if (line != "") print line }' "$MANIFEST" >> "$remaining"
    fi
  done
  mv "$remaining" "$MANIFEST"
  if $BUDGET_LOCKED; then
    rm -f "$KIT_GLOBAL/.ai-budget.lock"
    exec 9>&-
  fi
fi
echo
echo "Done. $removed item(s) removed.$($DRY_RUN && echo ' (dry-run — nothing changed)' || true)"
