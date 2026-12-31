#!/usr/bin/env bash
# shared/scripts/release.sh refuses every precondition the "Releasing" rule
# lists (docs/documentation-harness.md) and, when all of them hold, tags,
# pushes and publishes. Proven against a throwaway clone with a bare remote
# and a `gh` stub that records what it was asked to do; nothing here touches
# the real remote or GitHub.
set -uo pipefail
KIT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT
mkdir "$TEST_ROOT/tmp"
export TMPDIR="$TEST_ROOT/tmp"

export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null

# --- fixture: bare remote + clone carrying a copy of the real script --------
git init --quiet --bare "$TEST_ROOT/remote.git"
git clone --quiet "$TEST_ROOT/remote.git" "$TEST_ROOT/work" 2>/dev/null
WORK="$TEST_ROOT/work"
cd "$WORK"
git checkout --quiet -b main
mkdir -p shared/scripts/tests tests
cp "$KIT_DIR/shared/scripts/release.sh" shared/scripts/release.sh
# The real ones: the line release.sh replaces has to be in the kit's own get.sh.
cp "$KIT_DIR/get.sh" "$KIT_DIR/uninstall.sh" .
# The gate stub: the HARNESS_VERSION line the script reads, and an exit code
# the test controls through FAKE_GATE_EXIT.
cat > shared/scripts/doc-check.py <<'EOF'
import os, sys
HARNESS_VERSION = 8
if __name__ == "__main__":
    sys.exit(int(os.environ.get("FAKE_GATE_EXIT", "0")))
EOF
sed -n '/^RELEASE_PROTOCOLS = /p' "$KIT_DIR/shared/scripts/doc-check.py" >> shared/scripts/doc-check.py
printf '#!/usr/bin/env bash\nexit 0\n' > tests/test_ok.sh
printf 'def test_ok():\n    assert True\n' > tests/test_trivial.py
printf 'def test_ok():\n    assert True\n' > shared/scripts/tests/test_scripts_trivial.py
cat > CHANGELOG.md <<'EOF'
# Changelog

## Unreleased

- nothing yet

## v8.1.0 — 2026-09-29

## Added

- the thing

## Verification

Suites passed.

## v8.0.0 — 2026-09-28

First release.
EOF
git add -A
git commit --quiet -m "fixture"
git push --quiet -u origin main 2>/dev/null

# --- gh stub: a disposable publication API with persistent release state ----
mkdir -p "$TEST_ROOT/bin" "$TEST_ROOT/attached"
export GH_LOG="$TEST_ROOT/gh.log" GH_NOTES_COPY="$TEST_ROOT/gh.notes" GH_ATTACHED="$TEST_ROOT/attached"
export GH_STATE="$TEST_ROOT/gh-state.json" GH_REMOTE="$TEST_ROOT/remote.git"
cat > "$TEST_ROOT/bin/gh" <<'EOF'
#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

args = sys.argv[1:]
state_file = Path(os.environ['GH_STATE'])
state = json.loads(state_file.read_text()) if state_file.exists() else {}
attached = Path(os.environ['GH_ATTACHED'])


def save():
    state_file.write_text(json.dumps(state))


def assets(version):
    release_dir = attached / version
    found = []
    if release_dir.is_dir():
        for path in sorted(release_dir.iterdir()):
            data = path.read_bytes()
            asset_id = state[version]['id'] * 100 + {'get.sh': 1, 'uninstall.sh': 2}.get(path.name, 3)
            found.append((path, dict(id=asset_id, name=path.name, state='uploaded', size=len(data),
                                     digest=None if os.environ.get('FAKE_NO_ASSET_DIGEST') else
                                     'sha256:' + hashlib.sha256(data).hexdigest())))
    return found


if args[0] == 'api':
    if os.environ.get('FAKE_API_EXIT'):
        sys.exit(1)
    endpoint = next(arg for arg in args if arg.startswith('repos/'))
    if '/git/ref/tags/' in endpoint:
        version = endpoint.split('/')[-1]
        remote = os.environ['GH_REMOTE']
        result = subprocess.run(['git', '--git-dir', remote, 'rev-parse', '--verify', f'refs/tags/{version}'],
                                text=True, capture_output=True)
        if result.returncode:
            sys.exit(1)
        sha = 'f' * 40 if os.environ.get('FAKE_TAG_MISMATCH') else result.stdout.strip()
        print(json.dumps(dict(ref=f'refs/tags/{version}', object=dict(type='tag', sha=sha))))
    elif '/releases/assets/' in endpoint:
        asset_id = int(endpoint.split('/')[-1])
        for version in state:
            for path, asset in assets(version):
                if asset['id'] == asset_id:
                    sys.stdout.buffer.write(path.read_bytes())
                    sys.exit(0)
        sys.exit(1)
    elif '/assets?' in endpoint:
        release_id = int(endpoint.split('/')[-2])
        version = next(version for version, release in state.items() if release['id'] == release_id)
        for _, asset in assets(version):
            if asset['name'] in ('get.sh', 'uninstall.sh'):
                print(json.dumps(asset))
    elif '/releases?' in endpoint:
        selector = args[args.index('--jq') + 1]
        version = re.search(r'\.tag_name=="(v[0-9.]+)"', selector).group(1)
        if version in state:
            print(json.dumps(state[version]))
    else:
        sys.exit(2)
    sys.exit(0)

assert args[0] == 'release', args
operation, version = args[1:3]
with open(os.environ['GH_LOG'], 'a') as log:
    log.write(' '.join(args) + '\n')
remaining = args[3:]
if remaining[:1] == ['--repo']:
    remaining = remaining[2:]
directory = attached / version
if operation == 'create':
    assert remaining[:1] == ['--verify-tag'] and version not in state, args
    if os.environ.get('FAKE_CREATE_EXIT'):
        sys.exit(1)
    partial = bool(os.environ.get('FAKE_CREATE_PARTIAL'))
    title = remaining[remaining.index('--title') + 1]
    notes = Path(remaining[remaining.index('--notes-file') + 1])
    shutil.copyfile(notes, os.environ['GH_NOTES_COPY'])
    files = remaining[remaining.index('--notes-file') + 2:]
    directory.mkdir()
    state[version] = dict(tag_name=version, name=title, body=notes.read_text(), draft=partial,
                          prerelease=False, id=len(state) + 1)
    for path in files[:1] if partial else files:
        shutil.copyfile(path, directory / Path(path).name)
    save()
    sys.exit(1 if partial else 0)
elif operation == 'upload':
    assert version in state and '--clobber' not in remaining, args
    if os.environ.get('FAKE_UPLOAD_EXIT'):
        sys.exit(1)
    for path in remaining:
        destination = directory / Path(path).name
        assert not destination.exists(), destination
        shutil.copyfile(path, destination)
elif operation == 'edit':
    assert remaining == ['--draft=false'], args
    assert all((directory / name).is_file() for name in ('get.sh', 'uninstall.sh'))
    if os.environ.get('FAKE_EDIT_EXIT'):
        sys.exit(1)
    state[version]['draft'] = False
    save()
else:
    sys.exit(2)
EOF
chmod +x "$TEST_ROOT/bin/gh"
export PATH="$TEST_ROOT/bin:$PATH"

release() { shared/scripts/release.sh "$@"; }

# expect_fail <substring of the FAIL line> <release args...>
expect_fail() {
  local needle="$1"; shift
  local out rc
  out="$(release "$@" 2>&1)"; rc=$?
  if (( rc != 1 )); then
    echo "FAIL: expected exit 1 for '$*', got $rc"; echo "$out"; exit 1
  fi
  if ! grep -q "^FAIL  .*$needle" <<<"$out"; then
    echo "FAIL: expected a FAIL line matching '$needle' for '$*'"; echo "$out"; exit 1
  fi
  if grep -q '^released\|^dry run' <<<"$out"; then
    echo "FAIL: '$*' refused yet reported a release"; echo "$out"; exit 1
  fi
}

# --- refusals ----------------------------------------------------------------
expect_fail "incompatible with HARNESS_VERSION 8" v7.0.0
expect_fail "not vMAJOR.MINOR.PATCH" 8.1.0
expect_fail "no '## v8.2.0' section" v8.2.0

echo "edit" >> CHANGELOG.md
expect_fail "modified tracked files" v8.1.0
git checkout --quiet -- CHANGELOG.md

# The version goes into one line of get.sh: gone or doubled, there is no safe copy to attach.
sed -i.bak 's/:-main}/:-next}/' get.sh
expect_fail "get.sh must hold the line" v8.1.0
cp get.sh.bak get.sh; grep -xF 'PA2S_REF="${PA2S_REF:-main}"' get.sh.bak >> get.sh
expect_fail "get.sh must hold the line" v8.1.0
rm get.sh.bak; git checkout --quiet -- get.sh
rm uninstall.sh
expect_fail "uninstall.sh is missing" v8.1.0
git checkout --quiet -- uninstall.sh

git checkout --quiet -b feature
expect_fail "branch is 'feature'" v8.1.0
git checkout --quiet main
git branch --quiet -D feature

git commit --quiet --allow-empty -m "unpushed"
expect_fail "HEAD differs from origin/main" v8.1.0
git reset --quiet --hard origin/main

FAKE_GATE_EXIT=1 expect_fail "gate:" v8.1.0

printf '#!/usr/bin/env bash\nexit 1\n' > tests/test_fail.sh
expect_fail "shell tests: tests/test_fail.sh" v8.1.0
rm tests/test_fail.sh

printf 'def test_bad():\n    assert False\n' > tests/test_bad.py
expect_fail "python tests:" v8.1.0
rm tests/test_bad.py

# An unreachable remote is a refusal, not a PASS on checks it could not run.
RELEASE_REMOTE="$TEST_ROOT/nowhere.git" expect_fail "cannot reach remote" v8.1.0
out="$(RELEASE_REMOTE="$TEST_ROOT/nowhere.git" release v8.1.0 2>&1)"
if grep -q '^PASS  tag\|^PASS  HEAD' <<<"$out"; then
  echo "FAIL: an unreachable remote still passed a remote check"; echo "$out"; exit 1
fi

# A refused run leaves nothing behind: no tag, no gh call.
if git rev-parse -q --verify refs/tags/v8.1.0 >/dev/null || [[ -e "$GH_LOG" ]]; then
  echo "FAIL: a refused run created a tag or called gh"; exit 1
fi

# --- dry run on a green tree: every check passes, nothing is created ---------
out="$(release v8.1.0 --dry-run 2>&1)"; rc=$?
if (( rc != 0 )) || grep -q '^FAIL' <<<"$out"; then
  echo "FAIL: dry run on a green tree did not pass"; echo "$out"; exit 1
fi
for cmd in 'git tag -a v8.1.0 -m "PA²S v8.1.0"' 'git push origin refs/tags/v8.1.0:refs/tags/v8.1.0' \
  'gh release create v8.1.0 --verify-tag --title "PA²S v8.1.0"' '<get.sh installing v8.1.0> uninstall.sh'; do
  grep -qF "$cmd" <<<"$out" || { echo "FAIL: dry run did not print: $cmd"; echo "$out"; exit 1; }
done
if git rev-parse -q --verify refs/tags/v8.1.0 >/dev/null || [[ -e "$GH_LOG" ]]; then
  echo "FAIL: dry run created a tag or called gh"; exit 1
fi

# --- the real thing, with a failure between tag push and publication ---------
FAKE_API_EXIT=1 expect_fail 'GitHub API inspection failed' v8.1.0 --skip-tests
if git rev-parse -q --verify refs/tags/v8.1.0 >/dev/null || [[ -e "$GH_LOG" ]]; then
  echo "FAIL: API refusal created a tag or attempted publication"; exit 1
fi
FAKE_CREATE_EXIT=1 expect_fail 'gh release create failed' v8.1.0 --skip-tests
first_tag="$(git rev-parse refs/tags/v8.1.0)"
[[ "$(git --git-dir "$GH_REMOTE" rev-parse refs/tags/v8.1.0)" == "$first_tag" ]] || exit 1
out="$(release v8.1.0 --publication-status 2>&1)"; rc=$?
[[ "$rc" -eq 3 && "$out" == *'publication: pending (release missing)'* ]] || { echo "$out"; exit 1; }
out="$(GH_REPO=owner/kit release v8.1.0 --skip-tests 2>&1)"; rc=$?
if (( rc != 0 )) || ! grep -q '^released PA²S v8.1.0$' <<<"$out"; then
  echo "FAIL: release on a green tree did not succeed"; echo "$out"; exit 1
fi
remote_tag="$(git --git-dir "$TEST_ROOT/remote.git" for-each-ref refs/tags/v8.1.0 --format='%(objecttype) %(contents:subject)')"
[[ "$remote_tag" == "tag PA²S v8.1.0" ]] \
  || { echo "FAIL: remote tag is '$remote_tag', expected an annotated tag with message 'PA²S v8.1.0'"; exit 1; }
grep -qF 'release create v8.1.0 --repo owner/kit --verify-tag --title PA²S v8.1.0 --notes-file' "$GH_LOG" \
  || { echo "FAIL: gh was not asked to create the release as specified"; cat "$GH_LOG"; exit 1; }
# Both files go in the call that creates the release, so it is never the latest without them.
[[ "$(wc -l < "$GH_LOG")" -eq 2 && "$(ls "$GH_ATTACHED/v8.1.0")" == $'get.sh\nuninstall.sh' ]] \
  || { echo "FAIL: expected failed create and one successful create with both assets"; cat "$GH_LOG"; ls "$GH_ATTACHED"; exit 1; }
[[ "$(git rev-parse refs/tags/v8.1.0)" == "$first_tag" ]] || exit 1
cmp uninstall.sh "$GH_ATTACHED/v8.1.0/uninstall.sh" || { echo "FAIL: the attached uninstall.sh is another file"; exit 1; }
changed="$(diff get.sh "$GH_ATTACHED/v8.1.0/get.sh" | grep '^[<>]')"
[[ "$changed" == $'< PA2S_REF="${PA2S_REF:-main}"\n> PA2S_REF="${PA2S_REF:-v8.1.0}"' ]] \
  || { echo "FAIL: the attached get.sh must differ only in the version it installs:"; echo "$changed"; exit 1; }
expected_notes="$(printf '## Added\n\n- the thing\n\n## Verification\n\nSuites passed.')"
[[ "$(cat "$GH_NOTES_COPY")" == "$expected_notes" ]] \
  || { echo "FAIL: release notes differ from the changelog section"; diff <(echo "$expected_notes") "$GH_NOTES_COPY"; exit 1; }

# A completed publication is idempotent and status is strictly read-only.
release v8.1.0 --publication-status | grep -q '^publication: complete$' || exit 1
release v8.1.0 --skip-tests | grep -q '^released PA²S v8.1.0 (already complete)$' || exit 1
[[ "$(wc -l < "$GH_LOG")" -eq 2 ]] || exit 1
echo "failed release create, exact-tag retry and idempotent publication: PASS"

new_version() {
  python3 - "$1" <<'PY'
from pathlib import Path
import sys
p = Path('CHANGELOG.md')
p.write_text(p.read_text().replace('## Unreleased\n',
                                 f'## Unreleased\n\n## {sys.argv[1]} — 2026-09-30\n\n- repair {sys.argv[1]}\n', 1))
PY
  git add CHANGELOG.md
  git commit --quiet -m "prepare $1"
  git push --quiet origin main
}

new_version v8.2.0
# The old tag has a different commit than HEAD, but its own tagged assets and
# notes still establish that publication is complete.
release v8.1.0 --publication-status | grep -q '^publication: complete$' || exit 1
expect_fail 'different commit than the intended HEAD' v8.1.0 --skip-tests
FAKE_CREATE_PARTIAL=1 expect_fail 'gh release create failed' v8.2.0 --skip-tests
partial_tag="$(git rev-parse refs/tags/v8.2.0)"
partial_bytes="$(git hash-object "$GH_ATTACHED/v8.2.0/get.sh")"
printf 'unrelated asset\n' > "$GH_ATTACHED/v8.2.0/extra.txt"
out="$(release v8.2.0 --publication-status 2>&1)"; rc=$?
[[ "$rc" -eq 3 && "$out" == *'publication: pending (draft; missing uninstall.sh)'* ]] || { echo "$out"; exit 1; }
before_calls="$(wc -l < "$GH_LOG")"
FAKE_TAG_MISMATCH=1 expect_fail 'GitHub tag identity differs' v8.2.0 --skip-tests
FAKE_API_EXIT=1 expect_fail 'GitHub API inspection failed' v8.2.0 --skip-tests
[[ "$(wc -l < "$GH_LOG")" == "$before_calls" ]] || exit 1
FAKE_UPLOAD_EXIT=1 expect_fail 'gh release upload failed' v8.2.0 --skip-tests
[[ ! -e "$GH_ATTACHED/v8.2.0/uninstall.sh" ]] || exit 1
FAKE_EDIT_EXIT=1 expect_fail 'gh release edit failed' v8.2.0 --skip-tests
[[ -f "$GH_ATTACHED/v8.2.0/uninstall.sh" ]] || exit 1
out="$(release v8.2.0 --publication-status 2>&1)"; rc=$?
[[ "$rc" -eq 3 && "$out" == *'publication: pending (draft; ready to publish)'* ]] || { echo "$out"; exit 1; }
FAKE_NO_ASSET_DIGEST=1 release v8.2.0 --skip-tests | grep -q '^released PA²S v8.2.0$' || exit 1
[[ "$(git rev-parse refs/tags/v8.2.0)" == "$partial_tag" ]] || exit 1
[[ "$(git hash-object "$GH_ATTACHED/v8.2.0/get.sh")" == "$partial_bytes" ]] || exit 1
[[ "$(cat "$GH_ATTACHED/v8.2.0/extra.txt")" == 'unrelated asset' ]] || exit 1
[[ "$(grep -c '^release upload v8.2.0 ' "$GH_LOG")" -eq 2 ]] || exit 1
grep -F 'release upload v8.2.0' "$GH_LOG" | grep -q 'get.sh' && exit 1
echo "partial draft, failed upload/edit, retry without digest, and unrelated asset preservation: PASS"

new_version v8.3.0
FAKE_CREATE_PARTIAL=1 expect_fail 'gh release create failed' v8.3.0 --skip-tests
# Same-size conflicting bytes must still be rejected and left untouched.
python3 - "$GH_ATTACHED/v8.3.0/get.sh" <<'PY'
from pathlib import Path
import sys
p = Path(sys.argv[1])
p.write_bytes(b'X' + p.read_bytes()[1:])
PY
conflicting="$(git hash-object "$GH_ATTACHED/v8.3.0/get.sh")"
before_calls="$(wc -l < "$GH_LOG")"
expect_fail 'existing asset get.sh differs' v8.3.0 --skip-tests
[[ "$(git hash-object "$GH_ATTACHED/v8.3.0/get.sh")" == "$conflicting" ]] || exit 1
[[ "$(wc -l < "$GH_LOG")" == "$before_calls" ]] || exit 1

new_version v8.4.0
python3 - <<'PY'
from pathlib import Path
import json, os
p = Path(os.environ['GH_STATE'])
state = json.loads(p.read_text())
state['v8.4.0'] = dict(tag_name='v8.4.0', name='unrelated', body='foreign', draft=True,
                      prerelease=False, id=len(state) + 1)
p.write_text(json.dumps(state))
PY
expect_fail 'existing release has no unique verified remote tag' v8.4.0 --skip-tests
if git rev-parse -q --verify refs/tags/v8.4.0 >/dev/null; then
  echo "FAIL: unrelated draft acquired a tag"; exit 1
fi
[[ "$(wc -l < "$GH_LOG")" == "$before_calls" ]] || exit 1
git tag -a v8.4.0 -m 'PA²S v8.4.0'
git push --quiet origin refs/tags/v8.4.0
expect_fail 'existing release metadata differs' v8.4.0 --skip-tests
[[ "$(wc -l < "$GH_LOG")" == "$before_calls" ]] || exit 1
echo "conflicting asset, unrelated draft and wrong-commit retry refused safely: PASS"

new_version v8.5.0
git tag -a v8.5.0 -m 'PA²S v8.5.0'
local_tag="$(git rev-parse refs/tags/v8.5.0)"
out="$(release v8.5.0 --publication-status 2>&1)"; rc=$?
[[ "$rc" -eq 3 && "$out" == *'publication: pending (release missing)'* ]] || { echo "$out"; exit 1; }
release v8.5.0 --skip-tests | grep -q '^released PA²S v8.5.0$' || exit 1
[[ "$(git rev-parse refs/tags/v8.5.0)" == "$local_tag" &&
   "$(git --git-dir "$GH_REMOTE" rev-parse refs/tags/v8.5.0)" == "$local_tag" ]] || exit 1
echo "local-only exact tag picked up and published without changing its identity: PASS"

python3 -c 'from pathlib import Path; p = Path("shared/scripts/doc-check.py"); p.write_text(p.read_text().replace("HARNESS_VERSION = 8", "HARNESS_VERSION = 9"))'
git add shared/scripts/doc-check.py
new_version v9.30.1
out="$(release v9.30.1 --dry-run 2>&1)" || { echo "$out"; exit 1; }
[[ "$out" == *"dry run: every check passed"* ]] || exit 1
new_version v10.0.0
out="$(release v10.0.0 --dry-run 2>&1)" || { echo "$out"; exit 1; }
[[ "$out" == *"major 10 supports HARNESS_VERSION 9"* && "$out" == *"get.sh installing v10.0.0"* ]] || exit 1
new_version v11.0.0
out="$(release v11.0.0 --dry-run 2>&1)" || { echo "$out"; exit 1; }
[[ "$out" == *"major 11 supports HARNESS_VERSION 9"* && "$out" == *"get.sh installing v11.0.0"* ]] || exit 1
expect_fail "incompatible with HARNESS_VERSION 9" v12.0.0 --dry-run
python3 -c 'from pathlib import Path; p = Path("shared/scripts/doc-check.py"); p.write_text(p.read_text().replace("HARNESS_VERSION = 9", "HARNESS_VERSION = 10"))'
expect_fail "incompatible with HARNESS_VERSION 10" v10.0.0 --dry-run
echo "product v9, v10 and v11 dry runs use protocol v9 and reject unlisted pairs: PASS"

echo "release.sh refusals, dry run, publication and recovery: PASS"
