---
description: End a work session — reconsolidate the docs to reality, verify against code, advance the baseline.
allowed-tools: Bash(git *) Bash(python3 *) Bash(cat *) Read Write Edit Glob Grep Skill(doc-critic) Agent
---

Use Git and this transcript. Read-only, brief-only and review-only stop. Substantial work enters closure only after milestone approvals. No-impact fast path: focused real check, justified impact decision and Phase 2 `recall reconcile REF --to PATH` or `--nothing`; leave undone requests open. No record, critic or baseline.

Lead owns Phases 2–3; workers lack its transcript. Delegate elsewhere when independence or context warrants it: `execute` for mechanical instructions, `verify` for critic. Missing role: inline. Worker report without actual command output fails; redo the check.

## Version preflight
This command implements `harness_version = 9`. Compare `docs/.doc-profile` first; on a mismatch edit nothing and stop:
- 6–8: docs are older; run `doc-create` and explicitly choose the upgrade.
- Missing key or 1–5: unsupported legacy harness; convert it outside the kit.
- Greater: upgrade the installed kit; give the operator `curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh`
  and ask them to restart the client to retry. Never downgrade docs.
- No profile: suggest `doc-create`.

For a missing or incompatible installed completion helper, report the specific setup
failure and give the same update command. Do not execute the updater from an error.

## Is a closure needed?
Read `docs/active-context.md` each time. Close if work is uncommitted or newly committed, context is stale, shape is wrong (`##` beyond `State now`, `Unresolved`, `Next`, narrative or well over 120 lines), a finished plan status is stale, or Phase 2 finds this session's open messages. Shape alone: archive and trim in Phase 3. If none, print `No consolidation needed.` with deciding fact and `shape OK`.

## Phase 1 — Orient
!`git status --short`
!`git log --oneline -n 15`
Changes: `git diff <doc_baseline_commit>..HEAD`, staged, unstaged and untracked files. Read baseline from `docs/active-context.md` frontmatter; require an ancestor of HEAD or report establishing one. Never guess a range or claim uncertain session work. List affected docs (changed and unchanged contracts/routes) and missing capability coverage; read affected docs.

## Phase 2 — Gather
From the diff: structure, dependencies, tests, debt. From the session, which git cannot show: decisions and reasons, rejected approaches, corrections, constraints. Read `docs/sessions/<id>.md` only if the router named it this turn.

Messages, with `kit="${PA2S_HOME:-$HOME/.config/pa2s}"`:
- `python3 "$kit/recall" open --existing --session "$CLAUDE_CODE_SESSION_ID"` (Codex: `$CODEX_THREAD_ID`): decide each in Phase 3. No store, one a sandbox keeps read-only, or no known session: say so and go on.
- `python3 "$kit/recall" open --existing --since <doc_baseline_date>`: other sessions' messages; settle those this work answered and report how many older ones remain open.

## Phase 3 — Consolidate
Merge, do not append. English, present tense.
- Call something working only if it ran end to end this session as its user runs it; otherwise it needs verification.
- `docs/active-context.md`: current state, unresolved, next. Move what is over, verbatim, under `## <date> — <title>` to the top of `docs/active-context-archive.md` (if new, give it a header and a line in `docs/README.md`); never invent a date. Durable facts go to their durable document.
- Durable documents change only when structure or contract did; delete what no longer exists. The index file alone holds the inventory.
- Plans: `status` is `planned | active | blocked | failed | completed | superseded`; `failed` keeps its reason, `completed` needs verified success. Leave a plan being completed `active`: `finalize` moves it. Finish other plan edits before review.
- Work trace: orchestrated work, or work that outlives the session, has a dated brief and plan; create a missing pair now. Otherwise state `not needed`.
- Log quality changes and enforcement gaps in their documents. Set a router session file to `status: closed` after promoting it.
- Each message: **settled** in its answering document, **nothing** durable, or **left open** with reason and `op-` reference in `docs/active-context.md`.

If committing is authorized, commit verified owned content by path before evidence checks. Finalize binds existing HEAD, not dirty content. Recommit repairs and refresh affected checks.

## Completion record
Define in each shell call: `dc() { python3 "$kit/doc-check.py" --repo "$root" --task "$task" --context-id "$ctx" --json --completion "$@"; }`. Use absolute root, one task ID, current knowledge token. `dc ACTION --help` lists flags. Set `evidence="$(git rev-parse --absolute-git-dir)/doc-completion/$task"`; `umask 077; mkdir -p "$evidence"`. Save every actual raw report there. Copy prior reports and exact approved versions byte-for-byte there before `dc result`; never reconstruct them. Retain all recorded paths and hashes after finalize; do not delete or move them. Never invent verdicts or reuse stale evidence.

1. `dc init --kind documentation|development|fastpath --scope PATH... --base COMMIT`; to complete a plan add `--plan-transition PLAN`; for development add `--brief P --plan P --milestone M1 PATH`. The baseline keys must already exist. An unborn repository is refused: report it.
2. Development: record each earlier review with the version it approved, saved at that review: `dc result --gate brief-review|plan-review|milestone-review [--gate-id M1] --producer WHO --outcome APPROVED --report ABS --artifact ABS`. Never rebuild that version from later text; a changed scope needs a new review.
3. `dc attest --producer lead` three times:
   - `--obligation startup --available --document AGENTS.md docs/.doc-profile docs/README.md docs/active-context.md ...`, only for documents you hold yourself;
   - `--obligation impact --doc-impact yes|no --affected-doc PATH... --reason TEXT --work-trace TEXT`, including unchanged affected documents;
   - `--obligation reconciliation --reason TEXT [--settled REF PATH] [--nothing REF...] [--left-open REF REASON]`. It refuses while a message of this session has no decision.

After compaction or a resume: `dc recover` with a new token, reload the documents you lost, attest startup again; do not reset the task.

## Phase 4 — Verify
1. `dc mechanical` must pass. Advisories never block: report them, and trim nothing because of them, least of all `docs/projects/**`. If the oversized list names a document without a row under `## Oversized docs — reviewed` in `docs/harness-backlog.md`, read `$kit/doc-end/oversized.md` and record its verdict.
2. `python3 "$kit/doc-keywords.py" --repo . --json`: an uncovered keyword naming a shipped capability is a missing document.
3. After repairs, commit owned content if authorized, reattest impact and reconciliation (earlier message decisions stand), rerun `mechanical`. Development and fast path: `dc focused -- COMMAND ARGS`, the check as the user runs it. If `$kit/verification-warnings/verification_warnings.py` exists, run its `check --repo "$root" --task "$task"`; it is advisory.
4. `dc snapshot`, then invoke `doc-critic` over every affected document and the shape of `docs/active-context.md`, even if unchanged. Give a delegated critic that list and say it runs delegated from Phase 4: it reports a bad shape, and you redo Phase 3. Repair until zero STALE; keep UNVERIFIABLE findings and never call them clean. Then `dc result --gate critic --skill doc-critic --snapshot DIGEST --producer WHO --outcome OUTCOME --report ABS --reviewed-doc PATH... --shape pass|fail`. `--nonblocking-deferral CLAIM REASON` qualifies an approval; it never waives an acceptance condition.
5. `dc check --phase pre-review`.
6. Development: `dc snapshot`, then a fresh final reviewer gets the approved brief and plan, earlier verdicts, real-use results, task, context ID, `snapshot` and `evidence_digest`, and compares each approved version with the current source. Record it as in step 4 with `--gate final-review`, without `--skill`, plus `--evidence-digest DIGEST` and, per earlier gate, `--compared GATE yes|no yes|no REASON` (scope preserved, substantive changes; a milestone is `milestone-review:M1`). Any later content edit or commit reopens the checks.
7. `dc check`, `dc finalize`, then `dc check` before any further commit. Only finalize changes baseline/status and marks messages; never hand-edit them. Retry marking failures as instructed. If committing, only finalized metadata afterward; verify retained hashes and no new startup content drift.

## Phase 5 — Release
After `finalize`, if the profile has `release = <command>` and the operator has not withheld it, read `$kit/doc-end/release.md` before deciding whether a release is needed. On the release branch (`main` unless the repository says otherwise), or when a protocol major waits on this one, follow its pending-publication and version-selection rules even if `Unreleased` is empty or the newest tag exists. It needs no further authorization. Otherwise report `none, <reason>`, or `not configured`.

## Output
`Session state consolidated. Baseline advanced to <sha>. [docs touched]. [mechanical gate]. [completion: passed|qualified, <record>]. [messages: N settled, N nothing durable, N left open; N older open]. [keyword coverage]. [semantic review: N confirmed, N repaired, N unverifiable]. [work trace: created|updated <slug> | not needed]. [release: vX.Y.Z cut | none, <reason> | not cut — <reason> | not configured].`

Add the gate's advisory lines verbatim and every UNVERIFIABLE claim. If a blocking condition remains, print instead `Session state consolidated, BASELINE NOT ADVANCED — <condition>. [docs touched]. [what remains].`
