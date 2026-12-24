---
status: completed
---
# Installers that run on Apple's own bash and Python, tests anyone can see, documents that match the code

Brief: [2026-12-23-installers-public-tests-and-claims.md](../briefs/2026-12-23-installers-public-tests-and-claims.md)

## Goal

The next minor release (v9.20.0) corrects the seven points of the brief. "Item N" below is point
N of its list; the reasons are there and are not repeated here.

## Ownership

One lead session owns M0, M2, the closure and the release. Only the lead writes `CHANGELOG.md`,
`docs/active-context.md`, `docs/known-issues-and-solutions.md`, `tests/test_bash32_scripts.sh`
and this plan. M1 has four parts, each in its own worktree on a branch from the M0 commit. Three
workers take them: one A, one B and C, one D. A worker changes only the files its part lists, and
reports to the lead when another file needs a change.

## Dependencies

- Every part of M1 starts from M0, because M0 changes the scripts and the test requirements.
- The parts of M1 do not depend on each other. What they share is fixed here:
  - Requirements: bash 3.2 or newer, Python 3.9 or newer (on macOS the Command Line Tools provide
    it), `tar`, and `curl` or `wget`.
  - Promoted command:
    `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
  - One exact version: the same with `releases/download/vX.Y.Z/get.sh`. Development version:
    `--ref main`.
  - Uninstall:
    `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/uninstall.sh | bash -s -- --yes`
  - `get.sh` keeps the line `PA2S_REF="${PA2S_REF:-main}"`; the release replaces `main` in it.
  - Dry run: "downloads the kit to a temporary directory and runs its installer in report-only
    mode: it executes the downloaded code and writes nothing to your configuration".
- M2 needs the four parts, and the closure needs M2.

## M0 — Merge the two existing branches (lead)

1. Merge `outside-review-fixes` (`5d7feee`) with a merge commit.
2. Fetch `pull/1/head` and merge `45d788ee8930423c2f8234dee6f9035ecd316cf0` with a merge commit,
   never a squash or a rebase. Four documents conflict: `CHANGELOG.md`, `README.md`,
   `docs/active-context.md` and `docs/known-issues-and-solutions.md`. Keep today's text and add
   the contributor's changelog and known-issue entries. Set the status of the plan it brings to
   `completed`.
3. In the same merge commit, make the five blocks named in item 1 use the contributor's lookup
   (`index_of`), so that no commit holds an uninstaller that skips them.
4. Adapt the contributor's test to what was added after it:
   - `agy-AGENTS.block.sha256` is written again by each installation and has no backup, so it is
     absent after a restore. Unmodified `main` fails the same assertion on bash 5.
   - An empty `crontab` command comes first on the test's `PATH`, because the uninstaller reads
     the crontab and the test must not reach the machine's own.
   - The hooks are turned on before the uninstallation, and the test fails when any client's hook
     file still names the kit: a merge that skips the five blocks is what this step corrects.
   - On a bash newer than 3.2 the test says so and exits 0. The other install tests cover that
     case.

**Check:** the contributor's test passes on bash 3.2.57 with Python 3.11, in a container that adds
`python3` and `git` to the `bash:3.2` image. A fresh reviewer judges both merges before M1 starts.

## M1 — Four parts at the same time

### A. Installers — items 1, 2 and 4, and the assertions of item 5

Files: `get.sh`, `install.sh`, `uninstall.sh`, `shared/scripts/auto_av.py`,
`shared/memory/register.py`, `tests/test_get_install.sh`, `tests/test_memory_install.sh`,
`tests/test_agy_install.sh`, `tests/test_scope_guard_install.sh`,
`tests/test_register_status_wording.py`.

- Import `tomllib` only in the function that uses it in `auto_av.py`, as `register.py` already
  does, and handle its absence in both: `register.state()` does not raise, and `recall status`
  says that Codex's trust record cannot be read on this Python instead of reporting the hooks as
  untrusted. One of the gate's own tests fails on Python 3.9 for this cause.
- Make the requirement check of `get.sh` (line 124) refuse a Python older than 3.9 and name the
  version it found.
- Ask the hook question of `get.sh` with `[y/N]`. After a no, print the command that turns the
  hooks on.
- Correct the help of `get.sh`: what a dry run executes, and which version this copy installs. A
  release's own copy installs that release, the copy in the repository installs `main`, and the
  help prints the default the copy really has.
- Delete `ALREADY_ACTIVE_SELECTED` from `get.sh`; nothing reads it.
- Rewrite the eighteen `! grep` assertions through one small function that fails the test on a
  match. Show once that it does, on a file that holds the text.

**Check:** a new case in `tests/test_get_install.sh` presses only Enter at the question in a
pseudo-terminal and fails if a hook is registered. The four shell tests listed above run once,
because their assertions changed. Python 3.9 is proved by the macOS job of part B.

### B. Release and workflow — items 3 and 5, and the release title of item 7

Files: `.github/workflows/tests.yml` (new), `shared/scripts/release.sh`, `tests/test_release.sh`.

- `release.sh` titles the tag and the release `PA²S vX.Y.Z`. It attaches `uninstall.sh` and a copy
  of `get.sh` whose default is the version being released, and refuses when `get.sh` does not hold
  the agreed line exactly once. Both files go in the one `gh release create` call, so no release
  becomes the latest without them. The dry run prints the same command.
- The workflow runs on pull requests and on pushes to `main`, with read-only permissions.
  - **Linux** (`ubuntu-24.04`): full Git history, `requirements-dev.txt`, Node.js 22.6 or later,
    then every `tests/test_*.sh` and the Python tests, as `release.sh` runs them. Some tests call
    `/usr/bin/python3`, which must be 3.11 or later.
  - **macOS**: full Git history too, because the gate checks the baseline commit. `PATH` holds
    only `/usr/bin:/bin:/usr/sbin:/sbin`. The job prints the versions of
    `bash` and `python3` and stops unless they are 3.2 and 3.9. It runs
    `tests/test_bash32_scripts.sh`, then acceptance 1 of the brief with the checkout as
    `PA2S_SOURCE_DIR`: the hook call and the gate are what show that the installed kit works on
    Python 3.9, not only its installer.

**Check:** `tests/test_release.sh` finds the title, the two attached files and the version inside
the attached `get.sh`. The first run of both jobs, in M2, proves the workflow.

### C. Secrets and harness documents — item 6

Files: `shared/scripts/doc-check.py`, `shared/scripts/tests/test_doc_check.py`,
`docs/documentation-harness.md`, `docs/memory.md`, `docs/harness-backlog.md`.

- Add a failure group to the gate that reads the tracked documents it already indexes, code blocks
  included. It looks for private-key headers and for the keys of Anthropic, OpenAI, GitHub, AWS
  and Slack at their full length, so that a placeholder passes. It prints the file, the line and
  the kind of key, never the value. Google API keys stay out, because Firebase publishes the same
  format in web pages by design.
- In `docs/documentation-harness.md`, describe that check, and under "Releasing" the two attached
  files.
- In the limits of `docs/memory.md`, say that a pasted secret is stored until `recall forget`, and
  that Codex's trust record needs Python 3.11 or later.
- Record in the backlog, as open, that `watchdog-cli` and `watchdog.py` find no worker on
  OpenCode 2. Both read the table `session`, while OpenCode 2 stores sessions in `session_v2`.
  With 2.5.0 and a new database, `status` prints `{"found": false}` and `no such table: session`.
  A database upgraded from version 1 keeps the old table without new rows, so there workers are
  missed without an error. The daemon's event and abort endpoints have not been tried on
  OpenCode 2.

**Check:** a test writes a key, assembled at run time, into a tracked document: the gate fails and
its output does not contain the key.

### D. Public documents — items 3, 4 and 7

Files: `README.md`, `docs/index.html`, `docs/assets/pa2s-pillars.svg`,
`docs/assets/pa2s-harness.svg`, `docs/platforms.md`, `docs/user-guide.md`, `docs/commands.md`,
`docs/pa2s.md`, `shared/skills/pa2s-tutorial/`.

- Replace the commands that name `main`, and state the requirements, the dry run and the new
  answer to the hook question.
- Rewrite the README opening, the former name and the "verified against code" sentences as item 7
  says. The landing page and its diagram follow.
- Run `muse skills list` and name the skills it loads. Keep the distinction between a skill that
  Muse loads and one that has been tried there.

**Check:** open the landing page in a browser at phone and desktop width, because text changes
inside its tabs, badges and diagram. `doc-critic` checks the claims once, at closure.

## M2 — Integration (lead)

Merge the four branches, push, and open a pull request to `main`, which starts both jobs. The lead
corrects what the first clean Linux run shows, since most test files have only run on the
maintainer's machine. Nothing else is built on M2, so the final review is the one that judges the
merged difference, with the two job results.

**Check:** both jobs pass on the commit under review.

## Closure and release (lead)

1. Run `doc-end`, with `doc-critic` over the changed documents. The changelog names the two
   changed defaults, credits pull request #1 and includes the corrections of
   `outside-review-fixes`. The separate final review follows.
2. Make the release's own two commits on the branch, the changelog heading and the baseline, and
   push. Both jobs run on that commit, which is the one that will carry the tag.
3. When both have passed, fast-forward `main` to it, push, and confirm that pull request #1 shows
   as merged. If `main` has moved, merge it into the branch first and wait for the jobs again.
4. Run `release.sh v9.20.0`, as `doc-end` does for a heading that has no tag yet. It runs the full
   suite, the only time this plan asks for it on the maintainer's machine. From the push of `main`
   until it ends, about half an hour, the README's command answers with a download error and
   installs nothing.

**Check:** the README's command, run in a clean container, prints and installs v9.20.0.

## Results

- **M0** is merged; the contributor's test passes on bash 3.2.57 and fails on the uninstaller that
  a plain merge produces.
- **M1** is merged. Besides the files listed above, three more needed a change for Python 3.9 or
  for a Mac: `shared/scripts/ai-help.sh` and `shared/supervision/ledger.py` used parts of Python
  3.11, and `shared/supervision/cron.py` is described below. The install button's image is
  deleted, because no document shows it any more.
- **M2**, first run of both jobs, on `d9467e9`:
  - On macOS the uninstaller stopped before removing anything. Supervision's lock was an abstract
    socket name, which only Linux has, so no Mac with that feature could uninstall. The lock has a
    second form for other systems, and
    [the whole job passes](https://github.com/malemi/pa2s/actions/runs/51503317405).
  - On Linux one test of 1,423 expected a `claude` on the machine. It brings its own now, and
    [the suite passes with no client installed](https://github.com/malemi/pa2s/actions/runs/51500344394).
- **Tests that failed by chance.** `echo "$X" | grep -q` under `pipefail` failed 6 runs of 60 in
  `tests/test_help_is_complete.sh`, and none of 120 as a here-string. Three memory tests depended
  on an import that has one second of clock time. Both repairs are also in v9.19.0.

## Rollback

Each part is a separate merge, so reverting that merge removes it. If an attached `get.sh` is
wrong, `gh release upload --clobber` replaces it, and the copy on `main` keeps working meanwhile.
