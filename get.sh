#!/bin/sh
set -eu

# PA²S (Persistent Agents Across Sessions) bootstrap installer.
# Designed for: curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh

PA2S_REPO="${PA2S_REPO:-malemi/pa2s}"
# shared/scripts/release.sh finds the next line by its exact text and puts the released version in
# place of `main` in the copy it attaches to a release.
PA2S_REF="${PA2S_REF:-main}"
DEFAULT_REF="$PA2S_REF"
PA2S_SOURCE_DIR="${PA2S_SOURCE_DIR:-}"
PA2S_ARCHIVE_URL="${PA2S_ARCHIVE_URL:-}"


CLIENTS=""
FEATURES="doc-harness,memory"
FEATURES_EXPLICIT=0
ACTIVATE_MEMORY=""
ASSUME_YES=0
DRY_RUN=0
VERBOSE=0
PRESERVE_INSTALLED=0
RETIRE_ASSETS=""
MAINTENANCE=""

print_help() {
  cat <<EOF
PA²S (Persistent Agents Across Sessions) bootstrap installer.

Usage:
  curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh
  curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- [OPTIONS]

Version:
  This copy installs $DEFAULT_REF. The copy attached to a release installs that release, and the
  copy in the repository installs main, the development version.
  One exact version:   curl -fsSL https://github.com/malemi/pa2s/releases/download/vX.Y.Z/get.sh | sh
  Development version: --ref main

Options:
  --clients LIST          Comma-separated clients: claude, codex, opencode, agy, both, all
                          (default: auto-detect installed clients, or all four if none found)
  --features LIST         Comma-separated installer features or 'all' (opt-in includes board,dashboard)
                          (default: doc-harness,memory)
  --activate-memory       Register automatic turn-end/compaction hooks without prompting
  --no-activate-memory    On a fresh install, keep hooks dormant; on reinstall, preserve active hooks
  --ref REF               Git ref (branch, tag, or commit) to download (default: $DEFAULT_REF)
  --yes, -y               Non-interactive mode (keeps hooks dormant on fresh install; preserves active hooks)
  --preserve-installed    Update all verified installed selections without activating new hooks
  --maintenance COMMAND [ARGS...]
                          Run an installed maintenance command without reinstalling (for older launchers):
                          help, status, dashboard, board, recall, env-migrate, ai-budget, supervision, supervision-runtime
  --retire-asset PATH     Explicitly back up and retire an omitted owned asset during preserving update
                         (repeat for more than one asset; preview with --dry-run)
  --verbose               List every installed and verified file
  --dry-run               Preview: downloads the kit to a temporary directory and runs its installer in
                          report-only mode: it executes the downloaded code and writes nothing to
                          your configuration
  --help, -h              Show this help text

Environment overrides:
  PA2S_REPO               GitHub owner/repo (default: malemi/pa2s)
  PA2S_REF                Ref to download when --ref is omitted
  PA2S_ARCHIVE_URL        Custom tarball URL to download instead of GitHub archive
  PA2S_SOURCE_DIR         Local checkout directory (skips download; useful offline/testing)
EOF
}

die() {
  printf 'pa2s: %s\n' "$*" >&2
  exit 1
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --clients)
      [ "$#" -ge 2 ] || die "--clients requires a value"
      [ -n "$2" ] || die "--clients cannot be empty"
      CLIENTS="$2"
      shift 2
      ;;
    --clients=*)
      [ -n "${1#*=}" ] || die "--clients cannot be empty"
      CLIENTS="${1#*=}"
      shift
      ;;
    --features)
      [ "$#" -ge 2 ] || die "--features requires a value"
      FEATURES="$2"
      FEATURES_EXPLICIT=1
      shift 2
      ;;
    --features=*)
      FEATURES="${1#*=}"
      FEATURES_EXPLICIT=1
      shift
      ;;
    --activate-memory)
      [ "$ACTIVATE_MEMORY" != "no" ] || die "cannot combine --activate-memory and --no-activate-memory"
      ACTIVATE_MEMORY="yes"
      shift
      ;;
    --no-activate-memory)
      [ "$ACTIVATE_MEMORY" != "yes" ] || die "cannot combine --activate-memory and --no-activate-memory"
      ACTIVATE_MEMORY="no"
      shift
      ;;
    --ref)
      [ "$#" -ge 2 ] || die "--ref requires a value"
      PA2S_REF="$2"
      shift 2
      ;;
    --ref=*)
      PA2S_REF="${1#*=}"
      shift
      ;;
    --yes|-y)
      ASSUME_YES=1
      shift
      ;;
    --preserve-installed)
      PRESERVE_INSTALLED=1
      shift
      ;;
    --maintenance)
      [ "$#" -ge 2 ] || die "--maintenance requires a command (try --help)"
      MAINTENANCE="$2"
      case "$MAINTENANCE" in
        help|status|dashboard|board|recall|env-migrate|ai-budget|supervision|supervision-runtime) ;;
        *) die "unknown maintenance command: $MAINTENANCE (try --help)" ;;
      esac
      shift 2
      break
      ;;
    --retire-asset)
      [ "$#" -ge 2 ] && [ -n "$2" ] || die "--retire-asset requires a path"
      RETIRE_ASSETS="${RETIRE_ASSETS}${RETIRE_ASSETS:+
}$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --verbose)
      VERBOSE=1
      shift
      ;;
    --help|-h)
      print_help
      exit 0
      ;;
    *)
      die "unknown option: $1 (try --help)"
      ;;
  esac
done

features_has() {
  target="$1"
  [ "$FEATURES" = "all" ] && return 0
  case ",$FEATURES," in
    *,"$target",*) return 0 ;;
    *) return 1 ;;
  esac
}

if [ -n "$MAINTENANCE" ] && { [ "$PRESERVE_INSTALLED" -eq 1 ] || [ "$FEATURES_EXPLICIT" -eq 1 ] || [ -n "$CLIENTS" ] || [ -n "$ACTIVATE_MEMORY" ] || [ "$DRY_RUN" -eq 1 ] || [ -n "$RETIRE_ASSETS" ]; }; then
  die "--maintenance cannot be combined with installation options"
fi

if [ -n "$RETIRE_ASSETS" ] && [ "$PRESERVE_INSTALLED" -ne 1 ]; then
  die "--retire-asset requires --preserve-installed"
fi
if [ "$ACTIVATE_MEMORY" = "yes" ] && ! features_has memory; then
  die "--activate-memory requires memory in --features"
fi

# Check runtime prerequisites upfront.
for cmd in bash python3 tar; do
  command -v "$cmd" >/dev/null 2>&1 || die "missing required tool: $cmd"
done
# A Mac without the Command Line Tools has a python3 that only offers to install them.
PYTHON_VERSION="$(python3 -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')" \
  || die "python3 does not run; Python 3.9 or newer is required (on macOS: xcode-select --install)"
case "$PYTHON_VERSION" in
  [0-2].*|3.[0-8].*) die "Python 3.9 or newer is required; python3 is $PYTHON_VERSION" ;;
esac

DOWNLOADER=""
if [ -z "$PA2S_SOURCE_DIR" ]; then
  if command -v curl >/dev/null 2>&1; then
    DOWNLOADER="curl"
  elif command -v wget >/dev/null 2>&1; then
    DOWNLOADER="wget"
  else
    die "missing required download tool: install curl or wget"
  fi
fi

if ! command -v git >/dev/null 2>&1; then
  printf 'pa2s: note: git was not found; project-scoped recall requires git inside repositories.\n' >&2
fi

# Determine interactivity: piped curl has stdin on the pipe, so read prompts from /dev/tty.
INTERACTIVE=0
if [ "$ASSUME_YES" -eq 0 ] && [ "$DRY_RUN" -eq 0 ] && [ -t 1 ] && [ -r /dev/tty ]; then
  if (: </dev/tty) 2>/dev/null; then
    INTERACTIVE=1
  fi
fi

if [ -z "$MAINTENANCE" ] && [ "$ASSUME_YES" -eq 0 ] && [ "$DRY_RUN" -eq 0 ] && [ "$INTERACTIVE" -eq 0 ]; then
  die "non-interactive environment without a controlling terminal; re-run with --yes"
fi

normalize_clients() {
  raw="$1"
  has_cc=0
  has_codex=0
  has_oc=0
  has_agy=0
  old_ifs="$IFS"
  set -f
  IFS=','
  set -- $raw
  IFS="$old_ifs"
  set +f
  [ "$#" -gt 0 ] || return 1
  for item in "$@"; do
    case "$item" in
      claude)   has_cc=1 ;;
      codex)    has_codex=1 ;;
      opencode) has_oc=1 ;;
      agy)
        if [ "$ARCHIVE_HAS_AGY" -ne 1 ]; then
          return 2
        fi
        has_agy=1
        ;;
      both)     has_cc=1; has_oc=1 ;;
      all)
        has_cc=1; has_codex=1; has_oc=1
        if [ "$ARCHIVE_HAS_AGY" -eq 1 ]; then
          has_agy=1
        fi
        ;;
      *)        return 1 ;;
    esac
  done
  out=""
  [ "$has_cc" -eq 1 ] && out="${out:+${out},}claude"
  [ "$has_codex" -eq 1 ] && out="${out:+${out},}codex"
  [ "$has_oc" -eq 1 ] && out="${out:+${out},}opencode"
  [ "$has_agy" -eq 1 ] && out="${out:+${out},}agy"
  [ -n "$out" ] || return 1
  printf '%s' "$out"
}

detect_clients() {
  detected=""
  if [ -d "$HOME/.claude" ]; then
    detected="${detected:+${detected},}claude"
  fi
  if [ -d "$HOME/.codex" ] || [ -d "$HOME/.agents/skills" ]; then
    detected="${detected:+${detected},}codex"
  fi
  if [ -d "$HOME/.config/opencode" ]; then
    detected="${detected:+${detected},}opencode"
  fi
  if [ "$ARCHIVE_HAS_AGY" -eq 1 ] && { [ -d "$HOME/.gemini/antigravity-cli" ] || [ -d "$HOME/.gemini/config" ]; }; then
    detected="${detected:+${detected},}agy"
  fi
  if [ -n "$detected" ]; then
    printf '%s' "$detected"
  elif [ "$ARCHIVE_HAS_AGY" -eq 1 ]; then
    printf 'claude,codex,opencode,agy'
  else
    printf 'claude,codex,opencode'
  fi
}

TMP_DIR=""
cleanup() {
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT INT TERM

if [ -n "$PA2S_SOURCE_DIR" ]; then
  [ -f "$PA2S_SOURCE_DIR/install.sh" ] || die "PA2S_SOURCE_DIR does not contain install.sh: $PA2S_SOURCE_DIR"
  SRC_DIR="$PA2S_SOURCE_DIR"
else
  export PA2S_BOOTSTRAP_TEMP_SOURCE=1
  TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/pa2s-install.XXXXXX")"
  ARCHIVE_FILE="$TMP_DIR/pa2s.tar.gz"
  EXTRACT_DIR="$TMP_DIR/src"
  mkdir -p "$EXTRACT_DIR"

  if [ -n "$PA2S_ARCHIVE_URL" ]; then
    URL="$PA2S_ARCHIVE_URL"
  elif [ "$PA2S_REPO" = malemi/pa2s ] && printf '%s\n' "$PA2S_REF" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$'; then
    URL="https://github.com/${PA2S_REPO}/archive/refs/tags/${PA2S_REF}.tar.gz"
  else
    URL="https://github.com/${PA2S_REPO}/archive/${PA2S_REF}.tar.gz"
  fi

  printf 'Downloading PA²S (%s)...\n' "$PA2S_REF"
  if [ "$DOWNLOADER" = "curl" ]; then
    curl -fsSL "$URL" -o "$ARCHIVE_FILE" || die "failed to download $URL"
  else
    wget -qO "$ARCHIVE_FILE" "$URL" || die "failed to download $URL"
  fi

  tar -xzf "$ARCHIVE_FILE" -C "$EXTRACT_DIR" || die "failed to extract archive"
  SRC_DIR=""
  for candidate in "$EXTRACT_DIR"/*; do
    if [ -f "$candidate/install.sh" ]; then
      SRC_DIR="$candidate"
      break
    fi
  done
  [ -n "$SRC_DIR" ] || die "extracted archive did not contain install.sh"
fi

# Only old archives need inherited canonical overrides mirrored to their legacy names.
# Preserve both original aliases for the current archive's path migration preflight.
if [ ! -f "$SRC_DIR/shared/scripts/env-migrate.py" ]; then
  if [ -n "${PA2S_HOME:-}" ]; then export MRCALL_KIT_HOME="$PA2S_HOME"; fi
  if [ -n "${PA2S_DIR:-}" ]; then export MRCALL_KIT_DIR="$PA2S_DIR"; fi
  if [ -n "${PA2S_MEMORY_HOME:-}" ]; then export MRCALL_KIT_MEMORY_HOME="$PA2S_MEMORY_HOME"; fi
  if [ -n "${PA2S_BOARD_HOME:-}" ]; then export MRCALL_KIT_BOARD_HOME="$PA2S_BOARD_HOME"; fi
  if [ -n "${PA2S_DASHBOARD_HOME:-}" ]; then export MRCALL_KIT_DASHBOARD_HOME="$PA2S_DASHBOARD_HOME"; fi
  if [ -n "${PA2S_MEMORY_SLICE_TIMEOUT:-}" ]; then export MRCALL_KIT_MEMORY_SLICE_TIMEOUT="$PA2S_MEMORY_SLICE_TIMEOUT"; fi
  if [ -n "${PA2S_OPENCODE_RUN_TIMEOUT_MS:-}" ]; then export MRCALL_KIT_OPENCODE_RUN_TIMEOUT_MS="$PA2S_OPENCODE_RUN_TIMEOUT_MS"; fi
  if [ -n "${PA2S_SESSION_MEMORY:-}" ]; then export MRCALL_KIT_SESSION_MEMORY="$PA2S_SESSION_MEMORY"; fi
fi

# Older selected releases also need the overrides whose names changed later.
if ! grep -q 'PA2S_OPENROUTER_API' "$SRC_DIR/shared/scripts/env-migrate.py" 2>/dev/null; then
  if [ -n "${PA2S_SUPERVISION_LEDGER:-}" ]; then export MRCALL_SUPERVISION_LEDGER="$PA2S_SUPERVISION_LEDGER"; fi
  if [ -n "${PA2S_SUPERVISION_RUNTIME:-}" ]; then export MRCALL_SUPERVISION_RUNTIME="$PA2S_SUPERVISION_RUNTIME"; fi
  if [ -n "${PA2S_SUPERVISION_REVIEW_COMMAND:-}" ]; then export MRCALL_SUPERVISION_REVIEW_COMMAND="$PA2S_SUPERVISION_REVIEW_COMMAND"; fi
  if [ -n "${PA2S_SCOPE_GUARD_CORE:-}" ]; then export MRCALL_SCOPE_GUARD_CORE="$PA2S_SCOPE_GUARD_CORE"; fi
  if [ -n "${PA2S_VERIFICATION_WARNINGS_STATE:-}" ]; then export MRCALL_VERIFICATION_WARNINGS_STATE="$PA2S_VERIFICATION_WARNINGS_STATE"; fi
  if [ -n "${PA2S_MEMORY_DEBUG:-}" ]; then export MRCALL_MEMORY_DEBUG="$PA2S_MEMORY_DEBUG"; fi
  if [ -n "${PA2S_DOC_HARNESS_TEMPLATE:-}" ]; then export MRCALL_DOC_HARNESS_TEMPLATE="$PA2S_DOC_HARNESS_TEMPLATE"; fi
  if [ -n "${PA2S_DOC_COMPAT_TIMEOUT:-}" ]; then export MRCALL_DOC_COMPAT_TIMEOUT="$PA2S_DOC_COMPAT_TIMEOUT"; fi
  if [ -n "${PA2S_AUTO_AV_SELECTOR:-}" ]; then export MRCALL_AUTO_AV_SELECTOR="$PA2S_AUTO_AV_SELECTOR"; fi
  if [ -n "${PA2S_OPENROUTER_API:-}" ]; then export MRCALL_AI_KIT_OPENROUTER_API="$PA2S_OPENROUTER_API"; fi
fi

LEGACY_KIT_GLOBAL="$HOME/.config/mrcall-ai-kit"
NEW_KIT_GLOBAL="$HOME/.config/pa2s"
KIT_GLOBAL="$LEGACY_KIT_GLOBAL"
if grep -q -F -- '--print-kit-home)' "$SRC_DIR/install.sh"; then
  KIT_GLOBAL="$(bash "$SRC_DIR/install.sh" --print-kit-home)" || die "selected installer could not report its install root"
  [ "$KIT_GLOBAL" = "$NEW_KIT_GLOBAL" ] || die "selected installer reported an unexpected install root"
fi
if [ "$KIT_GLOBAL" = "$LEGACY_KIT_GLOBAL" ] && { [ -e "$NEW_KIT_GLOBAL/installed.tsv" ] || [ -L "$NEW_KIT_GLOBAL/installed.tsv" ]; }; then
  die "selected archive ($PA2S_REF) uses the legacy install layout, but PA²S is installed under $NEW_KIT_GLOBAL; install a current ref"
fi
INSTALLED_KIT_GLOBAL="$KIT_GLOBAL"
if [ "$KIT_GLOBAL" = "$NEW_KIT_GLOBAL" ] && [ -f "$LEGACY_KIT_GLOBAL/installed.tsv" ] && [ ! -e "$NEW_KIT_GLOBAL/installed.tsv" ]; then
  INSTALLED_KIT_GLOBAL="$LEGACY_KIT_GLOBAL"
fi

if [ -n "$MAINTENANCE" ]; then
  [ -f "$SRC_DIR/shared/scripts/pa2s.py" ] || die "selected release has no maintenance dispatcher; use the latest bootstrap"
  export PA2S_HOME="${PA2S_HOME:-$INSTALLED_KIT_GLOBAL}" PYTHONDONTWRITEBYTECODE=1
  if [ "$MAINTENANCE" = dashboard ] && [ -t 1 ] && [ -r /dev/tty ] && (: </dev/tty) 2>/dev/null; then
    python3 "$SRC_DIR/shared/scripts/pa2s.py" "$MAINTENANCE" "$@" </dev/tty
  else
    python3 "$SRC_DIR/shared/scripts/pa2s.py" "$MAINTENANCE" "$@"
  fi
  exit 0
fi

# A canonical downloaded tag carries release identity; local checkouts,
# custom archives, forks and development refs never certify a release.
PA2S_INSTALL_RELEASE=""
if [ -z "$PA2S_SOURCE_DIR" ] && [ -z "$PA2S_ARCHIVE_URL" ] && [ "$PA2S_REPO" = malemi/pa2s ] &&
   printf '%s\n' "$PA2S_REF" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$' &&
   [ "$(basename "$SRC_DIR")" = "pa2s-${PA2S_REF#v}" ]; then
  PA2S_INSTALL_RELEASE="$PA2S_REF"
fi
export PA2S_INSTALL_RELEASE

# Current installers report once, on request; historical ones print their own report.
# PA2S_BOOTSTRAP_SUMMARY tells the installer to leave the closing report to this script.
HAS_SUMMARY=0
if grep -q -F -- '--summary)' "$SRC_DIR/install.sh"; then
  HAS_SUMMARY=1
  export PA2S_BOOTSTRAP_SUMMARY=1
fi
VERBOSE_OPTION=""
if [ "$VERBOSE" -eq 1 ] && grep -q -F -- '--verbose)' "$SRC_DIR/install.sh"; then
  VERBOSE_OPTION="--verbose"
fi
export PA2S_SUMMARY_UNINSTALL="curl -fsSL https://github.com/$PA2S_REPO/releases/latest/download/uninstall.sh | bash -s -- --yes"

if [ "$PRESERVE_INSTALLED" -eq 1 ]; then
  [ -z "$CLIENTS" ] && [ "$FEATURES_EXPLICIT" -eq 0 ] && [ "$ACTIVATE_MEMORY" != yes ] ||
    die "--preserve-installed uses the recorded selections and never activates hooks"
  [ "$KIT_GLOBAL" = "$NEW_KIT_GLOBAL" ] && [ -f "$SRC_DIR/shared/scripts/install_inventory.py" ] &&
    grep -q -F -- '--owned-update)' "$SRC_DIR/install.sh" ||
    die "Selected target does not support verified preserving updates; use an explicit bootstrap selection."
  if [ -e "$HOME/.config/.pa2s-migration" ] || [ -L "$HOME/.config/.pa2s-migration" ]; then
    die "Pending PA²S directory migration journal; rerun the original explicit bootstrap with its retained --clients and --features selections to recover it. Then retry --preserve-installed."
  fi
  if [ "$INSTALLED_KIT_GLOBAL" = "$LEGACY_KIT_GLOBAL" ] || [ -e "$LEGACY_KIT_GLOBAL" ] || [ -L "$LEGACY_KIT_GLOBAL" ] ||
     [ -e "${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit" ] || [ -L "${XDG_STATE_HOME:-$HOME/.local/state}/mrcall-ai-kit" ] ||
     [ -e "${XDG_DATA_HOME:-$HOME/.local/share}/mrcall-ai-kit" ] || [ -L "${XDG_DATA_HOME:-$HOME/.local/share}/mrcall-ai-kit" ]; then
    die "Installation has a legacy root requiring migration; preview using the explicit bootstrap options --clients RETAINED_CLIENTS --features RETAINED_FEATURES --yes --dry-run (replace the retained selections). Apply explicitly before using --preserve-installed."
  fi
  # The update runs the installer itself; --verbose reaches it through this wrapper's environment.
  export PA2S_REF PA2S_UPDATE_YES="$ASSUME_YES" PA2S_UPDATE_RETIRE_ASSETS="$RETIRE_ASSETS"
  case "${PA2S_UPDATE_ENTRY:-}" in
    pa2s) ;;
    *) unset PA2S_UPDATE_ENTRY ;;
  esac
  if [ "${PA2S_PUBLIC_MAINTENANCE:-0}" != 1 ] &&
     cmp -s "$KIT_GLOBAL/pa2s" "$SRC_DIR/shared/scripts/pa2s.py" &&
     PYTHONDONTWRITEBYTECODE=1 python3 - "$KIT_GLOBAL/pa2s" <<'PY'
from pathlib import Path
import shutil, sys
entry = shutil.which('pa2s')
raise SystemExit(0 if entry and Path(entry).resolve() == Path(sys.argv[1]).resolve() else 1)
PY
  then
    export PA2S_PUBLIC_MAINTENANCE=1
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    PA2S_PREVIEW=1 PYTHONDONTWRITEBYTECODE=1 python3 "$SRC_DIR/shared/scripts/install_inventory.py" update --source "$SRC_DIR" --kit "$KIT_GLOBAL" --retire-assets "$RETIRE_ASSETS" --dry-run
    printf 'Dry-run completed; no files were written to your user configuration.\n'
  else
    printf 'Updating the installed PA²S selections...\n'
    PA2S_VERBOSE="$VERBOSE" PYTHONDONTWRITEBYTECODE=1 python3 "$SRC_DIR/shared/scripts/install_inventory.py" update --source "$SRC_DIR" --kit "$KIT_GLOBAL" --retire-assets "$RETIRE_ASSETS"
    [ "$HAS_SUMMARY" -eq 0 ] || bash "$SRC_DIR/install.sh" --summary </dev/null
  fi
  exit 0
fi

ARCHIVE_HAS_AGY=0
if [ -d "$SRC_DIR/agy" ]; then
  ARCHIVE_HAS_AGY=1
fi
if [ "$ARCHIVE_HAS_AGY" -eq 1 ]; then
  SUPPORTED_CLIENTS="claude,codex,opencode,agy"
else
  SUPPORTED_CLIENTS="claude,codex,opencode"
fi

# Resolve client selection.
if [ -n "$CLIENTS" ]; then
  rc=0
  CLIENTS="$(normalize_clients "$CLIENTS")" || rc=$?
  if [ "$rc" -eq 2 ]; then
    die "selected archive ($PA2S_REF) does not support agy"
  elif [ "$rc" -ne 0 ]; then
    die "--clients must be claude, codex, opencode, agy, both, all, or a comma-separated list"
  fi
else
  DETECTED_CLIENTS="$(detect_clients)"
  if [ "$INTERACTIVE" -eq 1 ]; then
    printf '\nPA²S · Persistent Agents Across Sessions\n'
    printf 'Detected clients (or default if none found): %s\n' "$DETECTED_CLIENTS"
    printf 'Install for [%s] (comma list of %s, or Enter to accept): ' "$DETECTED_CLIENTS" "$SUPPORTED_CLIENTS"
    IFS= read -r reply </dev/tty || reply=""
    if [ -n "$reply" ]; then
      rc=0
      CLIENTS="$(normalize_clients "$reply")" || rc=$?
      if [ "$rc" -eq 2 ]; then
        die "selected archive ($PA2S_REF) does not support agy"
      elif [ "$rc" -ne 0 ]; then
        die "invalid client selection: $reply"
      fi
    else
      CLIENTS="$DETECTED_CLIENTS"
    fi
  else
    CLIENTS="$DETECTED_CLIENTS"
  fi
fi

# A historical release's helper may read only the predecessor override. Current
# archives use the canonical one even while inspecting a legacy installation.
kit_python() {
  target_kit="$1"; shift
  if [ "$KIT_GLOBAL" = "$LEGACY_KIT_GLOBAL" ]; then
    PA2S_HOME="$target_kit" MRCALL_KIT_HOME="$target_kit" python3 "$@"
  else
    PA2S_HOME="$target_kit" python3 "$@"
  fi
}

# Determine which selected clients lack active memory hooks/plugin.
CLIENTS_SPACE="$(printf '%s' "$CLIENTS" | tr ',' ' ')"
REGISTER_SRC="$SRC_DIR/shared/memory/register.py"
INACTIVE_SELECTED=""

if features_has memory && [ -f "$REGISTER_SRC" ]; then
  ACTIVE_ALL="$(PYTHONDONTWRITEBYTECODE=1 kit_python "$INSTALLED_KIT_GLOBAL" - "$REGISTER_SRC" "$KIT_GLOBAL" <<'PY'
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location('register', sys.argv[1])
reg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reg)
if os.environ["PA2S_HOME"] != sys.argv[2] and hasattr(reg, "active_clients"):
    print(" ".join(reg.active_clients()))
else:
    st = reg.state()
    active = {c for c, info in st.items() if isinstance(info, dict) and info.get('enabled')}
    if 'agy' in getattr(reg, 'CLIENTS', ()) and hasattr(reg, 'json_enabled') and reg.json_enabled('agy'):
        active.add('agy')
    print(' '.join(c for c in ('claude', 'codex', 'opencode', 'agy') if c in active))
PY
)"
  for c in $CLIENTS_SPACE; do
    case " $ACTIVE_ALL " in
      *" $c "*) ;;
      *)        INACTIVE_SELECTED="${INACTIVE_SELECTED:+${INACTIVE_SELECTED} }$c" ;;
    esac
  done
fi

SAVE=ai-new
RESUME=ai-resume
PREFIX=""
if [ -d "$SRC_DIR/shared/skills/pa2s-help" ]; then
  SAVE=pa2s-save
  RESUME=pa2s-resume
  PREFIX=pa2s-
fi

ACTIVATE_TARGETS=""
if features_has memory; then
  if [ "$ACTIVATE_MEMORY" = "yes" ]; then
    ACTIVATE_TARGETS="$CLIENTS_SPACE"
  elif [ "$ACTIVATE_MEMORY" = "no" ]; then
    ACTIVATE_TARGETS=""
  elif [ "$INTERACTIVE" -eq 1 ] && [ -n "$INACTIVE_SELECTED" ]; then
    printf '\nSession memory:\n'
    printf '  - /%s, /%s ($%s/$%s), and on-demand recall work immediately without hooks.\n' "$SAVE" "$RESUME" "$SAVE" "$RESUME"
    printf '  - Automatic memory records turns and restores context after compaction. Run %s to write a handoff.\n  - Hooks are registered\n' "$SAVE"
    if [ "$ARCHIVE_HAS_AGY" -eq 1 ]; then
      printf '    in client config (~/.claude/settings.json, ~/.codex/hooks.json, ~/.gemini/config/hooks.json, ~/.config/opencode/plugins/).\n'
    else
      printf '    in client config (~/.claude/settings.json, ~/.codex/hooks.json, ~/.config/opencode/plugins/).\n'
    fi
    printf 'Enable automatic session memory now for [%s]? [y/N] ' "$INACTIVE_SELECTED"
    IFS= read -r mem_reply </dev/tty || mem_reply=""
    case "$mem_reply" in
      [Yy]|[Yy][Ee][Ss]) ACTIVATE_TARGETS="$INACTIVE_SELECTED" ;;
      *) ACTIVATE_TARGETS="" ;;
    esac
  fi
fi

if features_has memory && [ "$ARCHIVE_HAS_AGY" -eq 0 ] && [ -f "$HOME/.gemini/config/hooks.json" ]; then
  AGY_OFF_HINT="$(python3 - "$HOME/.gemini/config/hooks.json" "$INSTALLED_KIT_GLOBAL" <<'PY'
import json, os, sys
from pathlib import Path
try:
    data = json.load(open(sys.argv[1], encoding='utf-8'))
except Exception:
    data = None
def safe_resolve(path):
    try:
        return path.resolve(strict=False)
    except OSError:
        return path
def resolve_no_follow_leaf(path):
    if path.name in ('', '.', '..'):
        return safe_resolve(path)
    return safe_resolve(path.parent) / path.name
def matches_entry(reg_recall, entry):
    reg = reg_recall.expanduser()
    ent = entry.expanduser()
    kit_target = safe_resolve(ent.parent)
    ent_in_kit = kit_target / ent.name
    cur = resolve_no_follow_leaf(reg)
    seen = set()
    for _ in range(32):
        if cur == ent or cur == ent_in_kit:
            return True
        if cur.name == ent.name and safe_resolve(cur.parent) == kit_target:
            return True
        if cur in seen:
            break
        seen.add(cur)
        try:
            if not cur.is_symlink():
                break
            raw = os.readlink(cur)
        except OSError:
            break
        target = Path(raw)
        if not target.is_absolute():
            target = cur.parent / target
        cur = resolve_no_follow_leaf(target)
    return safe_resolve(reg) == ent_in_kit
default_recall = Path(sys.argv[2]) / 'recall'
if isinstance(data, dict):
    for group_name in ('pa2s-memory', 'mrcall-memory'):
        grp = data.get(group_name)
        if not isinstance(grp, dict) or grp.get('enabled') is False:
            continue
        for ev in ('PreInvocation', 'Stop'):
            items = grp.get(ev)
            if not isinstance(items, list):
                continue
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                cmd = entry.get('command')
                if isinstance(cmd, str) and cmd.startswith('python3 "'):
                    end = cmd.find('" hook ', 9)
                    if end > 9:
                        reg_recall = Path(cmd[9:end]).expanduser()
                        if matches_entry(reg_recall, default_recall):
                            if reg_recall == default_recall and (os.environ.get('PA2S_HOME') or os.environ.get('MRCALL_KIT_HOME', '')) in ('', str(default_recall.parent)):
                                print(f'python3 "{default_recall}" off agy')
                            else:
                                print(f'MRCALL_KIT_HOME="{default_recall.parent}" python3 "{default_recall}" off agy')
                            raise SystemExit(0)
PY
)"
  if [ -n "$AGY_OFF_HINT" ]; then
    die "selected archive ($PA2S_REF) does not support agy, which currently has active memory hooks; run '$AGY_OFF_HINT' first or install a newer ref"
  fi
fi

# Run the underlying installer in standalone copy mode with backups.
printf '\nInstalling PA²S for: %s (features: %s, mode: copy, on-exist: backup)\n' "$CLIENTS" "$FEATURES"
set -- --environment "$CLIENTS" --features "$FEATURES" --mode copy --on-exist backup --yes
[ -z "$VERBOSE_OPTION" ] || set -- "$@" "$VERBOSE_OPTION"
[ "$DRY_RUN" -eq 0 ] || set -- "$@" --dry-run
bash "$SRC_DIR/install.sh" "$@" </dev/null

# Activate memory hooks/plugin if requested.
if [ -n "$ACTIVATE_TARGETS" ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '[dry-run] Would activate automatic session memory for: %s\n' "$ACTIVATE_TARGETS"
  else
    # Pass explicit client names so Codex (NAMED_ONLY in register.py) is activated when selected.
    # The closing report states the resulting state, so the helper's own line is detail.
    # shellcheck disable=SC2086
    ACTIVATION="$(kit_python "$KIT_GLOBAL" "$KIT_GLOBAL/recall" on $ACTIVATE_TARGETS)" ||
      die "files are installed, but turning on memory hooks failed for: $ACTIVATE_TARGETS${ACTIVATION:+ ($ACTIVATION)}"
    [ "$VERBOSE" -eq 0 ] || printf '%s\n' "$ACTIVATION"
  fi
fi

# Verify installed files (works outside any Git repository).
if [ "$DRY_RUN" -eq 1 ]; then
  printf '\nDry-run completed; no files were written to your user configuration.\n'
  exit 0
fi

VERIFY_FAIL=0
check_path() {
  if [ -e "$1" ]; then
    [ "$VERBOSE" -eq 0 ] || printf '  ok   %s\n' "$1"
  else
    printf '  FAIL missing %s\n' "$1" >&2
    VERIFY_FAIL=1
  fi
}
if [ -f "$SRC_DIR/shared/scripts/install_inventory.py" ]; then
  check_path "$KIT_GLOBAL/install_inventory.py"
  if PYTHONDONTWRITEBYTECODE=1 python3 "$SRC_DIR/shared/scripts/install_inventory.py" owns --kit "$KIT_GLOBAL" --source "$KIT_GLOBAL/pa2s"; then
    check_path "$KIT_GLOBAL/pa2s"
  else
    printf '  Maintenance launcher unavailable; resolve the occupied or missing path %s before using pa2s.\n' "$KIT_GLOBAL/pa2s" >&2
  fi
fi
if [ -f "$SRC_DIR/shared/scripts/env-migrate.py" ]; then
  check_path "$KIT_GLOBAL/env-migrate.py"
fi
if features_has doc-harness; then
  check_path "$KIT_GLOBAL/doc-check.py"
fi
if features_has memory; then
  check_path "$KIT_GLOBAL/recall"
fi
if features_has board; then
  check_path "$KIT_GLOBAL/board"
fi
if features_has dashboard; then
  check_path "$KIT_GLOBAL/dashboard"
fi
for c in $CLIENTS_SPACE; do
  case "$c" in
    claude)
      features_has memory && check_path "$HOME/.claude/commands/$SAVE.md"
      features_has memory && check_path "$HOME/.claude/commands/$RESUME.md"
      features_has doc-harness && check_path "$HOME/.claude/commands/doc-start.md"
      features_has board && check_path "$HOME/.claude/skills/${PREFIX}board/SKILL.md"
      features_has dashboard && [ -f "$SRC_DIR/shared/skills/dashboard/SKILL.md" ] && check_path "$HOME/.claude/skills/${PREFIX}dashboard/SKILL.md"
      ;;
    codex)
      features_has memory && check_path "$HOME/.agents/skills/$SAVE/SKILL.md"
      features_has memory && check_path "$HOME/.agents/skills/$RESUME/SKILL.md"
      features_has doc-harness && check_path "$HOME/.agents/skills/doc-start/SKILL.md"
      features_has board && check_path "$HOME/.agents/skills/${PREFIX}board/SKILL.md"
      features_has dashboard && [ -f "$SRC_DIR/shared/skills/dashboard/SKILL.md" ] && check_path "$HOME/.agents/skills/${PREFIX}dashboard/SKILL.md"
      ;;
    opencode)
      features_has memory && check_path "$HOME/.config/opencode/commands/$SAVE.md"
      features_has memory && check_path "$HOME/.config/opencode/commands/$RESUME.md"
      features_has memory && [ -f "$SRC_DIR/opencode/skills/recall/SKILL.md" ] && check_path "$HOME/.config/opencode/skills/${PREFIX}recall/SKILL.md"
      features_has doc-harness && check_path "$HOME/.config/opencode/commands/doc-start.md"
      features_has board && check_path "$HOME/.config/opencode/skills/${PREFIX}board/SKILL.md"
      features_has dashboard && [ -f "$SRC_DIR/shared/skills/dashboard/SKILL.md" ] && check_path "$HOME/.config/opencode/skills/${PREFIX}dashboard/SKILL.md"
      ;;
    agy)
      features_has memory && check_path "$HOME/.gemini/config/skills/$SAVE/SKILL.md"
      features_has memory && check_path "$HOME/.gemini/config/skills/$RESUME/SKILL.md"
      features_has doc-harness && check_path "$HOME/.gemini/config/skills/doc-start/SKILL.md"
      features_has board && check_path "$HOME/.gemini/config/skills/${PREFIX}board/SKILL.md"
      features_has dashboard && [ -f "$SRC_DIR/shared/skills/dashboard/SKILL.md" ] && check_path "$HOME/.gemini/config/skills/${PREFIX}dashboard/SKILL.md"
      ;;
  esac
done

[ "$VERIFY_FAIL" -eq 0 ] || die "verification failed: expected files are missing"

if [ "$HAS_SUMMARY" -eq 1 ]; then
  bash "$SRC_DIR/install.sh" --summary --environment "$CLIENTS" </dev/null
  exit 0
fi

# A historical installer has printed its own report above and offers no state-based one.
printf '\nRestart any open coding client session so it loads the new skills and commands.\n'
if features_has memory; then
  printf 'Check the memory hooks with: python3 "%s/recall" status (Codex hooks also need trust in /hooks).\n' "$KIT_GLOBAL"
fi
printf 'To uninstall later: %s\n' "$PA2S_SUMMARY_UNINSTALL"
