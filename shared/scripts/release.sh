#!/usr/bin/env bash
# Cut a release of PA²S: shared/scripts/release.sh vX.Y.Z [--dry-run]
# --publication-status checks a staged version without mutating its publication
# (0 complete, 3 pending, 1 conflict or inspection failure).
#
# Product majors map to harness protocols in shared/scripts/doc-check.py.
# The release rule is in docs/documentation-harness.md,
# section "Releasing". Every check below runs and prints one PASS/FAIL line,
# so a single run shows everything that is wrong; any FAIL stops before the
# tag. All green: annotated tag, push, GitHub Release whose body is the
# version's CHANGELOG.md section, with uninstall.sh and a copy of get.sh that
# installs this version attached. A retry resumes an exact matching tag and
# publication, preserving existing assets. --dry-run runs the same checks
# and prints the intended operations instead of running them.
#
# RELEASE_REMOTE (default origin), RELEASE_BRANCH (default main) and GH_REPO
# exist so the test can point the script at a throwaway remote.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT" || exit 1
REMOTE="${RELEASE_REMOTE:-origin}"
BRANCH="${RELEASE_BRANCH:-main}"
GATE="shared/scripts/doc-check.py"
CHANGELOG="CHANGELOG.md"

VERSION=""
DRY_RUN=0
SKIP_TESTS=0
STATUS_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --skip-tests) SKIP_TESTS=1 ;;
    --publication-status) STATUS_ONLY=1 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $arg" >&2; exit 2 ;;
    *) VERSION="$arg" ;;
  esac
done
if [[ -z "$VERSION" ]]; then
  echo "usage: $0 vX.Y.Z [--dry-run]" >&2
  exit 2
fi
if (( STATUS_ONLY && (DRY_RUN || SKIP_TESTS) )); then
  echo "--publication-status is separate from release checks" >&2
  exit 2
fi

FAILED=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILED=1; }

# 1. Version shape. Nothing else can be judged without a major, so this is
#    the one check that stops the run on its own.
if [[ "$VERSION" =~ ^v([0-9]+)\.([0-9]+)\.([0-9]+)$ ]]; then
  MAJOR="${BASH_REMATCH[1]}"
  pass "version shape: $VERSION"
else
  fail "version shape: '$VERSION' is not vMAJOR.MINOR.PATCH"
  exit 1
fi

TITLE="PA²S $VERSION"
TAG_REF="refs/tags/$VERSION"
HEAD_COMMIT="$(git rev-parse --verify HEAD)" || exit 1

# Resolve both tag identities, including the peeled commit of the annotated
# remote tag. Recovery recognizes only the tag this release command makes.
# Status inspection may read a previously released commit; mutation must
# target the exact HEAD that passed the ordinary release preconditions.
check_tag() {
  local expected="$1" remote_tags peeled
  LOCAL_TAG="$(git rev-parse -q --verify "$TAG_REF")" || LOCAL_TAG=""
  if ! remote_tags="$(git ls-remote --tags "$REMOTE" "$TAG_REF" "$TAG_REF^{}" 2>/dev/null)"; then
    fail "cannot reach remote '$REMOTE' (git ls-remote failed)"
    return 1
  fi
  REMOTE_TAG="$(awk -F '\t' -v ref="$TAG_REF" '$2 == ref { print $1 }' <<<"$remote_tags")"
  peeled="$(awk -F '\t' -v ref="$TAG_REF^{}" '$2 == ref { print $1 }' <<<"$remote_tags")"
  TAG_COMMIT=""
  if [[ -n "$LOCAL_TAG" ]]; then
    if [[ "$(git cat-file -t "$LOCAL_TAG")" != tag ||
          "$(git for-each-ref --format='%(contents:subject)' "$TAG_REF")" != "$TITLE" ]] ||
        ! TAG_COMMIT="$(git rev-parse --verify "$TAG_REF^{commit}")"; then
      fail "tag $VERSION is not the expected annotated PA²S release tag"
      return 1
    fi
    if [[ -n "$expected" && "$TAG_COMMIT" != "$expected" ]]; then
      fail "tag $VERSION points to a different commit than the intended HEAD"
      return 1
    fi
  fi
  if [[ -n "$REMOTE_TAG" || -n "$peeled" ]]; then
    if [[ -z "$LOCAL_TAG" || "$LOCAL_TAG" != "$REMOTE_TAG" || "$TAG_COMMIT" != "$peeled" ]]; then
      fail "tag $VERSION differs locally and on $REMOTE (fetch and verify the tag)"
      return 1
    fi
  fi
  if [[ -n "$LOCAL_TAG" ]]; then
    pass "tag $VERSION matches the intended release commit${REMOTE_TAG:+ on $REMOTE}"
  else
    pass "tag $VERSION does not exist yet"
  fi
}

# Status uses the tagged sources even when the working tree has advanced.
# No fetch, tag creation, upload, or test run is performed by this mode.
if (( STATUS_ONLY )); then
  check_tag "" || exit 1
  if [[ -z "$LOCAL_TAG" ]]; then
    echo "publication: pending (tag not created)"
    exit 3
  fi
else
  if compatibility="$(python3 - "$GATE" "$MAJOR" 2>&1 <<'PY'
import runpy
import sys

gate = runpy.run_path(sys.argv[1])
major = int(sys.argv[2])
protocol = gate["HARNESS_VERSION"]
if gate["RELEASE_PROTOCOLS"].get(major) != protocol:
    sys.exit(f"major {major} is incompatible with HARNESS_VERSION {protocol}")
print(f"major {major} supports HARNESS_VERSION {protocol}")
PY
  )" && [[ -n "$compatibility" ]]; then
    pass "$compatibility"
  else
    fail "${compatibility:-Missing release protocol information in $GATE}. Check docs/documentation-harness.md and retry."
  fi

  # 3. Check absent or recoverable tag. An unreachable remote is a FAIL.
  REMOTE_OK=1
  if ! git fetch --quiet --tags "$REMOTE" 2>/dev/null; then
    REMOTE_OK=0
    fail "cannot reach remote '$REMOTE' or fetch its tags"
  else
    check_tag "$HEAD_COMMIT" || true
  fi
fi

# 4. CHANGELOG.md has a non-empty section for this version.
RELEASE_TMP="$(mktemp -d)" || exit 1
trap 'rm -rf "$RELEASE_TMP"' EXIT
NOTES_FILE="$RELEASE_TMP/notes"
ASSETS="$RELEASE_TMP/assets"
mkdir "$ASSETS" || exit 1
CHANGELOG_SOURCE="$CHANGELOG"
GET_SOURCE=get.sh
UNINSTALL_SOURCE=uninstall.sh
read_commit_sources() {
  local commit="$1"
  CHANGELOG_SOURCE="$RELEASE_TMP/CHANGELOG.md"
  GET_SOURCE="$RELEASE_TMP/get.sh"
  UNINSTALL_SOURCE="$RELEASE_TMP/uninstall.sh"
  git show "$commit:CHANGELOG.md" > "$CHANGELOG_SOURCE" &&
    git show "$commit:get.sh" > "$GET_SOURCE" &&
    git show "$commit:uninstall.sh" > "$UNINSTALL_SOURCE"
}
if (( STATUS_ONLY )); then
  read_commit_sources "$TAG_COMMIT" || exit 1
fi
prepare_files() {
  local failed_before="$FAILED"
  if [[ -f "$CHANGELOG_SOURCE" ]]; then
    # A section ends at the next version heading, not at any '## ' line: the
    # notes themselves use '## Added'-style headings at the same level.
    awk -v v="$VERSION" '
      /^## (v[0-9]+\.[0-9]+\.[0-9]+|Unreleased)( |$)/ { if (found) exit; if ($2 == v) { found = 1; next } }
      found && !started && /^[[:space:]]*$/ { next }
      found { started = 1; print }
    ' "$CHANGELOG_SOURCE" | sed -e :a -e '/^\n*$/{$d;N;ba' -e '}' > "$NOTES_FILE"
    if [[ -s "$NOTES_FILE" ]] && grep -q '[^[:space:]]' "$NOTES_FILE"; then
      pass "$CHANGELOG has a '## $VERSION' section with notes"
    else
      fail "$CHANGELOG has no '## $VERSION' section with notes (add '## $VERSION — $(date +%F)' and its notes)"
    fi
  else
    fail "$CHANGELOG is missing"
  fi

  # 5. The two attached files. `gh` names an attached file after its base name, so
  #    the copy of get.sh is called get.sh too. One line of get.sh says which
  #    version it installs; the copy holds this version there and is otherwise
  #    the same file.
  REF_LINE='PA2S_REF="${PA2S_REF:-main}"'
  RELEASED_LINE="${REF_LINE/main/$VERSION}"
  if [[ "$(grep -cxF -- "$REF_LINE" "$GET_SOURCE" 2>/dev/null)" != 1 ]]; then
    fail "get.sh must hold the line $REF_LINE exactly once: the attached copy names $VERSION there"
  elif [[ ! -s "$UNINSTALL_SOURCE" ]]; then
    fail "uninstall.sh is missing or empty: the release attaches it"
  elif awk -v line="$REF_LINE" -v released="$RELEASED_LINE" '$0 == line { $0 = released } { print }' \
         "$GET_SOURCE" > "$ASSETS/get.sh" \
       && [[ "$(diff "$GET_SOURCE" "$ASSETS/get.sh" | grep '^[<>]')" == "< $REF_LINE"$'\n'"> $RELEASED_LINE" ]] \
       && cp "$UNINSTALL_SOURCE" "$ASSETS/uninstall.sh"; then
    pass "get.sh installing $VERSION and uninstall.sh are ready to attach"
  else
    fail "could not write a copy of get.sh that differs only in the version it installs"
  fi
  (( FAILED == failed_before ))
}
prepare_files || true

# Enumerate releases through the authenticated, paginated API. The list also
# includes visible drafts and avoids conflating a failed request with a 404
# from the published-release-by-tag endpoint. Verify the API's actual tag ref
# against the Git remote before trusting or changing an existing publication.
publication() {
  python3 - "$1" "$VERSION" "$TITLE" "$NOTES_FILE" "$ASSETS" "$REMOTE_TAG" <<'PY'
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

action, version, title, notes_file, assets_dir, remote_tag = sys.argv[1:]
assets = {name: Path(assets_dir) / name for name in ('get.sh', 'uninstall.sh')}
repo = ['--repo', os.environ['GH_REPO']] if os.environ.get('GH_REPO') else []


def api(*args):
    result = subprocess.run(['gh', 'api', *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        endpoint = next(arg for arg in args if arg.startswith('repos/'))
        raise RuntimeError(f'GitHub API inspection failed for {endpoint} (exit {result.returncode})')
    return result.stdout


def records(endpoint, selector):
    # gh emits one JSON value per selected item, across every fetched page.
    text = api('--paginate', endpoint, '--jq', selector).decode('utf-8').strip()
    decoder = json.JSONDecoder()
    found = []
    while text:
        value, end = decoder.raw_decode(text)
        if not isinstance(value, dict):
            raise RuntimeError('invalid GitHub API record')
        found.append(value)
        text = text[end:].lstrip()
    return found


def release_command(*args):
    result = subprocess.run(['gh', 'release', args[0], version, *repo, *args[1:]])
    if result.returncode:
        raise RuntimeError(f'gh release {args[0]} failed (exit {result.returncode}); retry this version')


def inspect():
    if remote_tag:
        ref = json.loads(api(f'repos/{{owner}}/{{repo}}/git/ref/tags/{version}'))
        if (not isinstance(ref, dict) or ref.get('ref') != f'refs/tags/{version}' or
                not isinstance(ref.get('object'), dict) or
                ref.get('object', {}).get('type') != 'tag' or
                ref['object'].get('sha') != remote_tag):
            raise RuntimeError('GitHub tag identity differs from the verified Git remote')

    releases = records('repos/{owner}/{repo}/releases?per_page=100',
                       f'.[] | select(.tag_name=="{version}")')
    if not releases:
        return None, list(assets)
    if len(releases) != 1 or not remote_tag:
        raise RuntimeError('existing release has no unique verified remote tag')
    release = releases[0]
    if (release.get('tag_name') != version or release.get('name') != title or
            not isinstance(release.get('body'), str) or release['body'].rstrip('\n') != notes or
            release.get('prerelease') is not False or type(release.get('draft')) is not bool or
            type(release.get('id')) is not int):
        raise RuntimeError('existing release metadata differs from the intended publication; preserved')

    # Inspect the complete asset collection, and never replace a present asset.
    published = records(f'repos/{{owner}}/{{repo}}/releases/{release["id"]}/assets?per_page=100',
                        '.[] | select(.name=="get.sh" or .name=="uninstall.sh")')
    missing = []
    for name, path in assets.items():
        matches = [asset for asset in published if asset.get('name') == name]
        if not matches:
            missing.append(name)
            continue
        expected = path.read_bytes()
        if (len(matches) != 1 or matches[0].get('state') != 'uploaded' or
                matches[0].get('size') != len(expected) or type(matches[0].get('id')) is not int):
            raise RuntimeError(f'existing asset {name} has unexpected identity or state; preserved')
        match = matches[0]
        digest = match.get('digest')
        if digest:
            identical = digest == 'sha256:' + hashlib.sha256(expected).hexdigest()
        else:
            # Older API responses may lack a digest. Compare the actual bytes
            # by asset ID, so a draft or private release can also be inspected.
            actual = api('-H', 'Accept: application/octet-stream',
                         f'repos/{{owner}}/{{repo}}/releases/assets/{match["id"]}')
            identical = actual == expected
        if not identical:
            raise RuntimeError(f'existing asset {name} differs from intended bytes; preserved')
    return release, missing


def describe(release, missing):
    if release is not None and not release['draft'] and not missing:
        print('publication: complete')
        return 0
    reason = 'release missing' if release is None else (
        'draft; ' if release['draft'] else '') + ('missing ' + ', '.join(missing) if missing else 'ready to publish')
    print(f'publication: pending ({reason})')
    return 3


try:
    notes = Path(notes_file).read_bytes().decode('utf-8').rstrip('\n')
    release, missing = inspect()
    if action == 'inspect':
        sys.exit(describe(release, missing))
    if not remote_tag:
        raise RuntimeError('cannot publish without a verified remote tag')
    if release is None:
        release_command('create', '--verify-tag', '--title', title, '--notes-file', notes_file,
                        *(str(path) for path in assets.values()))
        release, missing = inspect()
        if release is None:
            raise RuntimeError('release not visible after creation; retry this version')
    if missing:
        release_command('upload', *(str(assets[name]) for name in missing))
        release, missing = inspect()
        if release is None or missing:
            raise RuntimeError('required assets not visible after upload; retry this version')
    if release['draft']:
        release_command('edit', '--draft=false')
        release, missing = inspect()
    if describe(release, missing):
        raise RuntimeError('publication remains incomplete; retry this version')
except (OSError, ValueError, RuntimeError) as error:
    print(f'FAIL  publication: {error}', file=sys.stderr)
    sys.exit(1)
PY
}

if (( STATUS_ONLY )); then
  (( ! FAILED )) || exit 1
  publication inspect
  exit $?
fi

# 6. No modified tracked files. Untracked files are not released and do not
#    count.
if [[ -z "$(git status --porcelain --untracked-files=no)" ]]; then
  pass "no modified tracked files"
else
  fail "modified tracked files: commit or discard them first"
fi

# 7. On the release branch, at the remote's tip.
CURRENT="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$CURRENT" != "$BRANCH" ]]; then
  fail "branch is '$CURRENT', releases are cut from '$BRANCH'"
elif (( ! REMOTE_OK )) || ! git fetch --quiet "$REMOTE" "$BRANCH" 2>/dev/null; then
  fail "cannot compare HEAD with $REMOTE/$BRANCH: the remote is unreachable"
else
  REMOTE_TIP="$(git rev-parse -q --verify "refs/remotes/$REMOTE/$BRANCH" 2>/dev/null)"
  if [[ -z "$REMOTE_TIP" ]]; then
    fail "$REMOTE/$BRANCH is unknown: the branch was never pushed"
  elif [[ "$(git rev-parse HEAD)" == "$REMOTE_TIP" ]]; then
    pass "HEAD is $BRANCH at $REMOTE/$BRANCH"
  else
    fail "HEAD differs from $REMOTE/$BRANCH: push (or pull) first"
  fi
fi

# 8. The mechanical gate.
LOG_DIR="$(mktemp -d)"
if python3 "$GATE" --repo . > "$LOG_DIR/gate.log" 2>&1; then
  pass "gate: $GATE --repo ."
else
  fail "gate: $GATE --repo . (output: $LOG_DIR/gate.log)"
fi

# 9–10. Explicit operator deferral leaves all other release checks enforced.
if (( SKIP_TESTS )); then
  printf 'DEFERRED  shell and Python tests: explicit --skip-tests\n'
else
# 9. Shell tests.
SHELL_FAILED=()
SHELL_COUNT=0
for t in tests/test_*.sh; do
  [[ -e "$t" ]] || continue
  SHELL_COUNT=$((SHELL_COUNT + 1))
  if ! bash "$t" > "$LOG_DIR/$(basename "$t").log" 2>&1; then
    SHELL_FAILED+=("$t")
  fi
done
if (( SHELL_COUNT == 0 )); then
  fail "shell tests: no tests/test_*.sh found"
elif (( ${#SHELL_FAILED[@]} == 0 )); then
  pass "shell tests: $SHELL_COUNT passed"
else
  fail "shell tests: ${SHELL_FAILED[*]} (logs: $LOG_DIR)"
fi

# 10. Python tests.
PY_DIRS=()
for d in tests shared/scripts/tests; do [[ -d "$d" ]] && PY_DIRS+=("$d"); done
if (( ${#PY_DIRS[@]} == 0 )); then
  fail "python tests: no test directory found"
elif python3 -m pytest -q "${PY_DIRS[@]}" > "$LOG_DIR/pytest.log" 2>&1; then
  pass "python tests: $(tail -1 "$LOG_DIR/pytest.log")"
else
  fail "python tests: $(tail -1 "$LOG_DIR/pytest.log") (log: $LOG_DIR/pytest.log)"
fi

fi # SKIP_TESTS

if (( FAILED )); then
  echo "not releasing $VERSION: fix every FAIL above and run again" >&2
  exit 1
fi
rm -rf "$LOG_DIR"

# Tests can run for minutes in a shared checkout. Never publish from a HEAD or
# branch that changed during them. A release must tag the very commit checked.
if [[ "$(git rev-parse HEAD)" != "$HEAD_COMMIT" ||
      "$(git rev-parse --abbrev-ref HEAD)" != "$BRANCH" ||
      -n "$(git status --porcelain --untracked-files=no)" ]]; then
  fail "release checkout changed during checks; retry from a clean intended HEAD"
  exit 1
fi
if ! remote_branch="$(git ls-remote --heads "$REMOTE" "refs/heads/$BRANCH" 2>/dev/null)" ||
    [[ "$(awk -F '\t' -v ref="refs/heads/$BRANCH" '$2 == ref { print $1 }' <<<"$remote_branch")" != "$HEAD_COMMIT" ]]; then
  fail "cannot verify that $REMOTE/$BRANCH still matches the checked HEAD"
  exit 1
fi
check_tag "$HEAD_COMMIT" || exit 1

# Stage the final release material from the checked commit itself. The
# ordinary checks above still diagnose a dirty/invalid working tree, but
# publication must never include a concurrent edit made during those checks.
if ! read_commit_sources "$HEAD_COMMIT" || ! prepare_files >/dev/null; then
  fail "cannot prepare release material from the checked commit"
  exit 1
fi

# Inspect before creating a tag, to avoid attaching a new tag to an unrelated
# preexisting draft. API failure is never interpreted as an absent release.
inspection="$(publication inspect)"; INSPECTION_RC=$?
[[ -z "$inspection" ]] || printf '%s\n' "$inspection"
if (( INSPECTION_RC != 0 && INSPECTION_RC != 3 )); then
  exit 1
fi
if (( INSPECTION_RC == 0 )); then
  if (( DRY_RUN )); then
    echo "dry run: publication already complete"
  else
    echo "released $TITLE (already complete)"
  fi
  exit 0
fi

if (( DRY_RUN )); then
  echo "dry run: every check passed; a real run would execute"
  [[ -n "$LOCAL_TAG" ]] || echo "  git tag -a $VERSION -m \"$TITLE\" $HEAD_COMMIT"
  [[ -n "$REMOTE_TAG" ]] || echo "  git push $REMOTE $TAG_REF:$TAG_REF"
  if [[ "$inspection" == 'publication: pending (release missing)' ]]; then
    echo "  gh release create $VERSION${GH_REPO:+ --repo $GH_REPO} --verify-tag --title \"$TITLE\" --notes-file <the '## $VERSION' section of $CHANGELOG> <get.sh installing $VERSION> uninstall.sh"
  else
    echo "  verify the existing release, upload only missing required assets, and publish its draft if needed"
  fi
  exit 0
fi

if [[ -z "$LOCAL_TAG" ]]; then
  git tag -a "$VERSION" -m "$TITLE" "$HEAD_COMMIT" || exit 1
fi
if [[ -z "$REMOTE_TAG" ]]; then
  if ! git push "$REMOTE" "$TAG_REF:$TAG_REF"; then
    # A transport error can follow a successful remote write. Keep the exact
    # local tag for the next invocation to verify and recover safely.
    echo "FAIL  push of $VERSION failed; tag retained, retry this version" >&2
    exit 1
  fi
fi
check_tag "$HEAD_COMMIT" || exit 1
if [[ -z "$REMOTE_TAG" ]]; then
  fail "tag $VERSION is not visible on $REMOTE after push; retry this version"
  exit 1
fi
publication publish || exit 1
echo "released $TITLE"
