# Installers that run on Apple's own bash and Python, tests anyone can see, documents that match the code

Scope: What to correct in the installers, the public checks and the public documents after
v9.19.0, and why; the execution plan of the same date carries the steps.

## Intent

A person who meets the kit sees a page of claims and one command to paste. At `3d25d0b`
(v9.19.0) that command fails on the tools Apple ships, installs whatever `main` holds at that
moment, and turns session hooks on when the person only presses Enter. Nobody outside the
maintainer's machine can see a test run, and some public sentences say more than the code does.

The next release corrects these points. It is a minor release, because two defaults change: what
the promoted command installs, and what Enter answers to the hook question.

## Scope

### Change

1. **The installers run on bash 3.2 and Python 3.9.** These are the versions Apple ships: bash with
   macOS, Python with the Command Line Tools, without which `/usr/bin/python3` only offers to
   install them. The README and the user guide state both minimum versions and, for macOS, the
   Command Line Tools.
   - On bash 3.2, `install.sh` stops on an empty array (line 985) before it writes anything, and
     `uninstall.sh` does not parse.
   - Pull request #1, open since 2026-10-19, corrects both scripts as they were at v9.3.1. Its
     approach is sound and is kept, but merging it is not enough. Git merges the two scripts
     without a conflict, while five blocks of `uninstall.sh` added since then (dashboard,
     supervision, session memory, automatic av, Antigravity) still test the arrays it removes.
     The merged uninstaller still does not parse on bash 3.2. On bash 5 it reports success and
     leaves the memory hooks registered in all four clients, pointing at files it has deleted.
   - With bash corrected, Python older than 3.11 stops both scripts, on Linux too, because
     `shared/scripts/auto_av.py` imports `tomllib` when it loads. The installation stops after
     copying its files, and the uninstallation before removing any. No document states a minimum
     Python version.
2. **Enter leaves the memory hooks off.** `install.sh` installs them dormant, but `get.sh` then asks
   whether to turn them on and takes Enter as yes. Enter becomes a no, and `get.sh` says how to turn
   them on later.
3. **The promoted command installs a release.** Every document promotes `get.sh` from `main`,
   which downloads `main`. Each release carries its own `get.sh`, which installs that release:
   `releases/latest/download/get.sh` never goes stale, and `releases/download/vX.Y.Z/get.sh`
   names one exact version. `--ref main` remains for the development version.
4. **A dry run says what it executes.** `--dry-run` downloads the archive and runs its installer
   and Python helpers in report-only mode. The help and the documents say so.
5. **Tests run on GitHub.** The suite runs on Linux. The installers run on macOS with the
   system's own bash and Python, so item 1 is proved where it happens. Eighteen assertions in
   four shell tests have the form `! grep …`, which `set -e` ignores, so they can never fail;
   several look for hooks left behind. They become assertions that can fail.
6. **Secrets are named where they can end up.** A key pasted into a session is stored with the
   session's messages until `recall forget`, and the limits in `docs/memory.md` do not say so.
   The documentation gate has no check for a key in a tracked document. It gains one for formats
   with a fixed, recognisable prefix, which names the file and line without printing the value.
7. **Public claims match the code.**
   - "Verified against code" covers two different things. The mechanical gate checks links,
     metadata and structure; only `doc-critic`, a reading by a model, compares documents with
     code. The README, the landing page and its diagram say which does what.
   - Muse Code loads every kit skill it finds in `~/.agents/skills`, not only the five the
     documents list.
   - The README explains once that the project was called `mrcall-ai-kit` and that installed
     paths and variables keep that name. Release titles say PA²S.
   - The README opens with what the kit is, whom it is for and the one command, then the two
     features installed by default. The optional ones follow.

The branch `outside-review-fixes` is merged first and ships in the same release. It corrects a
crash in OpenCode's watchdog, automatic av hooks left registered when another Python interpreter
had registered them, and the tests' undeclared needs on a fresh clone. It also moves a test-audit
record from the repository root to `docs/test-audits/`.

### Keep unchanged

Installed paths and variable names, every optional feature, the analogy on the landing page, and
the full test run inside `release.sh`.

### Not in this work

- **A checksum or signature for the download.** A checksum published beside the script comes from
  the same account over the same connection, so it proves nothing more. A signature needs a key
  the person already trusts.
- **The whole suite on macOS.** It needs its own port (GNU `head`, temporary directories behind a
  symlink), and nobody who installs the kit runs it.
- **Automatic removal of secrets from the memory store.** Recognising one in free conversation is
  a guess, and a wrong guess destroys the record.
- **The watchdog on OpenCode 2.** It reads a table that OpenCode 2 no longer fills, so it finds no
  worker. Porting or retiring it is a decision of its own; the backlog records it.
- **Points that need no correction.** Hooks run with the user's permissions because every client
  defines them so. The supervisor is optional, dormant until enabled and labelled experimental.
  The dashboard's origin checks, the board's file permissions and the cost of a hook per turn are
  already implemented and documented. The major version follows the harness version by design.
  The landing page's slogan about forgetting stands: the README says that a hand-off is written
  only when asked for, and since v9.19.0 a Claude Code compaction carries the work across.

## Constraints

- The contributor's commits reach `main` unchanged, so their authorship stays and GitHub marks
  the pull request as merged.
- No tracked file holds a string shaped like a credential; test fixtures assemble it at run time.
- Each correction has one check, through the path its user takes. The full suite runs once before
  the tag, in `release.sh`.

## Acceptance

1. On GitHub's macOS runner, with only the system directories on `PATH`, `get.sh` piped into `sh`
   installs for every client with the hooks on. There `recall status` answers, a hook called the
   way Claude Code calls it records a session, the documentation gate passes on this repository,
   and the uninstaller leaves no kit hook behind. Pull request #1 shows as merged.
2. A person who presses only Enter at the question gets an installation without hooks.
3. After the release, the README's command on a clean machine installs that release and names it.
4. The released commit shows a passing Linux run and a passing macOS run on GitHub.
5. A tracked document with a key in a recognised format makes the gate fail without printing the
   key, and this repository passes.
6. `doc-critic` finds nothing in the changed documents that the code contradicts, and the README
   and the user guide state the requirements of item 1.
7. A shell assertion that looks for something left behind fails when it is there.

## Assumptions

- GitHub's macOS runner has bash 3.2.57, as its published image list says, and Apple's Python 3.9
  at `/usr/bin/python3`, which is not confirmed. The job prints both versions and fails unless
  they are 3.2 and 3.9, so a wrong assumption shows.
