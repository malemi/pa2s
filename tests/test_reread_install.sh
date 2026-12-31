#!/usr/bin/env bash
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT

absent() { [[ ! -e "$1" && ! -L "$1" ]]; }

for mode in copy symlink; do
  for runtime in claude opencode codex all; do
    test_home="$TEST_ROOT/$mode-$runtime"
    mkdir -p "$test_home"
    HOME="$test_home" "$KIT_DIR/install.sh" --environment "$runtime" \
      --features reread --mode "$mode" --on-exist skip --yes >/dev/null

    kit="$test_home/.config/pa2s"
    cc="$test_home/.config/pa2s/actions/claude/sc.md"
    hook="$kit/reread-hook.py"
    oc="$test_home/.config/pa2s/actions/opencode/sc.md"
    cx="$test_home/.config/pa2s/actions/codex/sc"
    core="$kit/sc-core.md"
    checklist="$kit/reread-checklist.md"

    test -f "$checklist"
    cmp "$KIT_DIR/shared/roles/reread-checklist.md" "$checklist"

    if [[ "$runtime" == claude || "$runtime" == all ]]; then
      test -f "$cc"; test -f "$hook"
      cmp "$KIT_DIR/claude/commands/sc.md" "$cc"
    else
      absent "$cc"; absent "$hook"
    fi
    if [[ "$runtime" == opencode || "$runtime" == all ]]; then
      test -f "$oc"
      cmp "$KIT_DIR/opencode/commands/sc.md" "$oc"
    else
      absent "$oc"
    fi
    if [[ "$runtime" == codex || "$runtime" == all ]]; then
      test -f "$cx/SKILL.md"
      cmp "$KIT_DIR/codex/skills/sc/SKILL.md" "$cx/SKILL.md"
    else
      absent "$cx"
    fi
    if [[ "$runtime" == opencode || "$runtime" == codex || "$runtime" == all ]]; then
      test -f "$core"
      cmp "$KIT_DIR/shared/shortcuts/sc-core.md" "$core"
    else
      absent "$core"
    fi

    if [[ "$mode" == symlink ]]; then
      test -L "$checklist"
      [[ "$runtime" == claude ]] || test -L "$core"
      [[ "$runtime" != codex && "$runtime" != all ]] || test -L "$cx"
    else
      test ! -L "$checklist"
      [[ "$runtime" == claude ]] || test ! -L "$core"
      [[ "$runtime" != codex && "$runtime" != all ]] || { test -d "$cx"; test ! -L "$cx"; }
    fi

    manifest="$kit/installed.tsv"
    python3 - "$manifest" <<'PY'
from collections import Counter
from pathlib import Path
import sys

destinations = [line.split("\t")[2] for line in Path(sys.argv[1]).read_text().splitlines()]
duplicates = {path: count for path, count in Counter(destinations).items() if count != 1}
assert not duplicates, duplicates
PY

    HOME="$test_home" "$KIT_DIR/uninstall.sh" --yes >/dev/null
    absent "$cc"; absent "$hook"; absent "$oc"; absent "$cx"
    absent "$core"; absent "$checklist"
  done
done
echo "reread copy/symlink install and manifest uninstall per runtime: PASS"

# The doc-harness directory sweeps must not install sc on their own or add a
# second copy when both features are selected under the backup policy.
doc_only="$TEST_ROOT/doc-only"
mkdir -p "$doc_only"
HOME="$doc_only" "$KIT_DIR/install.sh" --environment all \
  --features doc-harness --mode symlink --on-exist skip --yes >/dev/null
absent "$doc_only/.config/pa2s/actions/claude/sc.md"
absent "$doc_only/.config/pa2s/actions/opencode/sc.md"
absent "$doc_only/.config/pa2s/actions/codex/sc"
absent "$doc_only/.config/pa2s/sc-core.md"
absent "$doc_only/.config/pa2s/reread-checklist.md"

combined="$TEST_ROOT/combined"
mkdir -p "$combined"
HOME="$combined" "$KIT_DIR/install.sh" --environment all \
  --features doc-harness,reread --mode symlink --on-exist backup --yes >/dev/null
test -f "$combined/.config/pa2s/actions/claude/sc.md"
test -f "$combined/.config/pa2s/actions/opencode/sc.md"
test -f "$combined/.config/pa2s/actions/codex/sc/SKILL.md"
test -f "$combined/.config/pa2s/sc-core.md"
test -f "$combined/.config/pa2s/reread-checklist.md"
python3 - "$combined/.config/pa2s/installed.tsv" "$KIT_DIR/opencode/plugins/auto-av-v2" <<'PY'
from collections import defaultdict
from pathlib import Path
import hashlib, json, os, stat, sys

manifest = Path(sys.argv[1])
entries = defaultdict(list)
for line in manifest.read_text().splitlines():
    fields = line.split("\t")
    entries[fields[2]].append(fields)
duplicates = {path: records for path, records in entries.items() if len(records) != 1}
bundle = manifest.parent / "auto-av/opencode-v2"
if str(bundle) in duplicates:
    records = duplicates.pop(str(bundle))
    assert len(records) == 2, records
    assert all(len(record) == 6 and record[1] == "copy" and record[3] == sys.argv[2] for record in records), records
    assert records[0][4] == records[1][4] == "", records
    assert records[0][5] != records[1][5], records
    items = [bundle]
    for base, directories, files in os.walk(bundle, followlinks=False):
        items.extend(Path(base) / name for name in directories + files)
    content = []
    for item in sorted(items):
        mode = item.lstat().st_mode
        payload = os.readlink(item) if item.is_symlink() else hashlib.sha256(item.read_bytes()).hexdigest() if item.is_file() else ""
        content.append([str(item.relative_to(bundle)), stat.S_IFMT(mode), stat.S_IMODE(mode), payload])
    digest = hashlib.sha256(json.dumps(content, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
    assert records[-1][5] == digest, records[-1]
assert not duplicates, duplicates
PY
for file in \
  "$combined/.config/pa2s/actions/claude/sc.md.bak" \
  "$combined/.config/pa2s/actions/opencode/sc.md.bak" \
  "$combined/.config/pa2s/sc-core.md.bak" \
  "$combined/.config/pa2s/reread-checklist.md.bak"; do
  absent "$file"
done
absent "$combined/.config/pa2s/backups/.config/pa2s/actions/codex/sc"
HOME="$combined" "$KIT_DIR/uninstall.sh" --yes >/dev/null
absent "$combined/.config/pa2s/actions/claude/sc.md"
absent "$combined/.config/pa2s/actions/opencode/sc.md"
absent "$combined/.config/pa2s/actions/codex/sc"
absent "$combined/.config/pa2s/sc-core.md"
absent "$combined/.config/pa2s/reread-checklist.md"
echo "reread stays inside its feature gate and creates no duplicate destination: PASS"
