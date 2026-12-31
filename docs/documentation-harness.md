# Documentation Harness Contract

The harness defines repository orientation, request scope, documentation
reconciliation, and reviewed delivery. Instructions, deterministic checks, and
observed runtime behavior are separate forms of evidence.

## Entry and ownership

Harness v9 uses root `AGENTS.md` as its single repository instruction entry.
Exactly one `pa2s:delivery` block contains the canonical managed
protocol. Everything outside that block remains project-owned: operating rules,
inventory, ownership, commands, and links. The default 200-line thin-index limit
counts the complete file, including the managed block.

The kit does not require a live root `CLAUDE.md`. Exact historical v6/v7/v8
templates remain migration data. A customized or foreign `CLAUDE.md` requires a
concrete preservation proposal and explicit adoption consent, never silent
deletion or a terminal refusal without recovery. The mechanical gate fails while a root `CLAUDE.md`,
`CLAUDE.local.md`, or `.claude/rules/doc-harness.md` exists in a v9 repository.
Loading `AGENTS.md` depends on the client and configuration; optional report
validation is separate from layout migration, and measured conditions are in
[`harness-runtime-support.md`](harness-runtime-support.md).

- `docs/README.md` routes readers without duplicating the root inventory.
- Durable documents describe current, verified behavior and ownership.
- `docs/active-context.md` is the current operational snapshot.
- `docs/briefs/YYYY-MM-DD-<slug>.md` records intent, decisions, and rationale.
- `docs/execution-plans/YYYY-MM-DD-<slug>.md` records execution and status.
- `docs/active-context-archive.md` preserves displaced session narrative.

Codex discovers user skills under `~/.agents/skills` and physical custom-role
profiles under `~/.codex/agents`; Antigravity CLI (`agy`) discovers user skills
under `~/.gemini/config/skills/` and custom-role Markdown files under
`~/.gemini/config/agents/` (installed as copies or symlinks per `--mode`), with its global kit
block (`AGENTS.block.md`) placed in `~/.gemini/config/AGENTS.md`; deprecated custom prompts are not
part of this design. A repository may vendor its own doc-start, doc-end, and doc-critic under
`.agents/skills/`; the managed block prefers each individual entry only when
present. An absent entry falls back to the exact installed source declared in
the current session's skill catalog, after expanding that catalog's root aliases.
Another skill's directory, or a CS-workflow symlink, establishes no harness entry.
The installer never creates repository-local copies. Its installed global
instruction block routes leads to the repository's
managed AGENTS entry and installed roles. Other content in the global file is
operator-owned. OpenCode-only orchestration and watchdog behavior remain
outside this cross-client documentation contract.

Filesystem skill selection uses the installed read-only `skill-path.py`:

```bash
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/skill-path.py" --declared "$declared_skill"
```

Set `declared_skill` from the actual catalog. Pass `--local "$local_entry"` only
when repository instructions require that override. A present local entry wins;
an absent one uses the declared source. Invalid present overrides and missing or
unreadable selected sources fail with a diagnostic and empty stdout. Default
output is the absolute selected path; `--read` emits its complete bytes. Support
files belong beside the selected entry. Resolve every batch input before reading;
partial output with a failed exit does not establish a complete read. Do not guess
other namespaces, copy global skills into repositories or suppress failures.

The helper ships wherever doc-harness or verification-warnings ships the managed
template. Existing copies need an explicit install refresh; symlinked instruction
assets may expose updated prose before a new helper is installed. A missing
helper is an installation diagnostic, not permission to invent paths. Nine actual
CLI tests cover source selection, the CS symlink failure, both installation modes,
warnings-only/combined delivery, ownership and uninstall. They do not prove that
a model always follows these instructions or establish operational clone behavior.

## Request scope and delivery

Before substantive source investigation, the lead invokes `doc-start` and
personally obtains the complete root index, docs index, active context, and
relevant durable documentation. Exact content already present in context is
reused. A worker summary never substitutes for these reads.

| Request | Required result and closure |
|---|---|
| Explanation or read-only diagnosis | Orient, investigate, answer with uncertainty; no required edits, trace, consolidation, baseline change, or release. |
| Brief-only or review-only | Orient and deliver the requested artifact or verdict; no automatic plan, implementation, migration, baseline change, or release. |
| Direct fast path | Establish every fast-path condition, implement, run the focused real check, and state documentation impact. Invoke proportional `doc-end` if docs are affected. |
| Documentation-only | Lead reconciliation, mechanical check, explicit `doc-critic`, living-context shape check, and completion check. No development review chain is required. |
| Substantial development | Reviewed brief, reviewed plan, reviewed milestones, documentation closure, and a separate final review before baseline finalization. |

The fast path requires a local, obvious, reversible change with no public
contract, behavior boundary, persistent data, security, dependency-graph, or
migration change; no decomposition or delegation; and one focused real check
that establishes the result. Every other development request is substantial.

Substantial work follows brief → fresh reviewer APPROVED → plan → fresh
reviewer APPROVED → implementation → milestone review before dependent work
and before entering `doc-end` → reconciliation and documentation checks →
separate final review through the final-user path → baseline finalization.
A `REVISE` finding blocks the next stage until repaired and re-reviewed by that reviewer. `FAST_PATH` requires
proof of every criterion. `BLOCKED` identifies something only the operator holds:
a credential, a payment, or a choice the operator explicitly reserved. These are internal gates, not
routine requests for human permission. Without fresh-review capability, make a
separate pass and disclose the limitation.

Codex and Antigravity CLI global kit instructions and generated kit agents also check the
decision to yield against the whole open assignment. A truthful unfinished
report is not completion while useful authorized work remains. The
[mandate-completion contract](reread-guard.md#mandate-completion) identifies
entry points, bounded native evidence and unsupported lead paths. This rule
does not change v9 migration or authorize work beyond a limited request.

The lead acts as the engineer responsible for deciding and finishing within
scope. Model instructions and reviewer judgments do not make the host intercept
every noncompliant final answer.

## Startup and context cost

`doc-check.py --repo PATH --startup` produces compact deterministic startup
facts; `--json` exposes the same facts. They include version and mechanical
outcome, indexed count, baseline validity, complete content-drift count,
separate staged/unstaged/untracked state, every open plan and open or malformed
issue status, violations, and advisories. Unknown metadata is reported rather
than silently treated as closed. With the memory feature installed and a store
for the repository, they also carry a bounded `memory` member
([contract](memory.md)); a slow or failing call becomes an advisory. The
feature's own health — a recent hook failure, a client detected as installed
whose own activation record says it is on while its registration is not fully
present, or a
session file the readers lost most or all of — becomes one or more
plain-English lines in `advisories.memory`, silent when none applies and
never left inside the `memory` member itself; exact rules and limits are in
[`memory.md`](memory.md).

The helper owns recursive integrity work and status scans. Its compact output
does not mean total filesystem work is constant. The lead consumes the result
without dumping inventories, historical records, or unrelated project bodies
into context. Repository indexes route meta-repository work; a child index is
read when entering that child's code, not as a substitute for parent routing.

Startup loads one applicable workflow copy and avoids rereading exact available
content. Mechanical work stays inline by default. Delegation must justify its
coordination cost; it is not an automatic way to reduce context. Changes to
repository, worktree, applicable instructions, or available context invalidate
the affected orientation; ordinary source edits do not require a complete
restart. A configured smoke/build command runs before code changes, including
when the initial working tree was clean.

Cost reports separate preloaded instructions, newly delivered workflow/docs/tool
results, assistant output, and child usage. Bytes divided by four are only a
token estimate. Cumulative billed tokens and visible text totals are not actual
context occupancy. Moving instructions into AGENTS preload is not eliminated
cost. Runtime measurements and their limitations are in
[`harness-runtime-support.md`](harness-runtime-support.md).

## Delegation boundary

Delegate bounded substantive work when parallelism, specialist capability, or
isolation exceeds prompting, waiting, and review costs. Use `execute` for decided
work, `debugger` for read-only causal investigation of a failing case,
`verify` for consequential truth checks, `plan` for read-only planning,
and `reviewer` for lifecycle gates where those installed roles are available.
Claude exposes `Agent`, OpenCode `task`, Codex `spawn_agent`, and Antigravity CLI
`invoke_subagent`.

Workers receive scoped ownership, relevant orientation, and current result
references. They reload only required knowledge they lack. The lead cannot
delegate session-signal gathering or deciding which knowledge remains current:
both require the transcript. Independent semantic verification may be delegated,
but a delegated critic reports living-context defects instead of reconstructing
the lead's session and repairing them.

Claude and OpenCode role models follow the machine's `/pa2s-models`; Codex and
Antigravity CLI roles inherit the session model. A missing worker means
eligible work runs inline,
not that the obligation disappears. Reports need actual command/result evidence;
a statement of success alone is insufficient.

## Mechanical and semantic checks

The mechanical gate indexes Markdown recursively under `docs/`, the root README,
and the configured AGENTS index. It checks relative links, keys left in the text,
profile fields, execution-plan and session-memory status, inventory ownership, inline scopes,
the exact single managed block, obsolete layout conflicts, and baseline format
and ancestry. It rejects active-context `##` headings other than `State now`,
`Unresolved`, and `Next`; fenced content and the archive are handled separately.

A link target must exist on disk, and `check_dead_links` reports it even so
when it is outside every Git repository, or when the repository that actually
holds it both ignores it and does not track it — never merely for being
untracked, since an ordinary new brief or plan a session links before its
first `git add` is untracked and not ignored, and must keep passing. The
target's PARENT directory is resolved (symlinks and any `..` segments
collapsed) before either question is asked, but its own final component
never is: an unresolved relative link that climbs out of its own repository
through `..` would otherwise walk the wrong chain of lexical parents looking
for the nearest `.git`, since lexical `..` is not the real parent directory,
and could resolve to the wrong repository, or to none, instead of correctly
landing outside every repository — resolving the parent fixes that. Leaving
the final component unresolved matters when the target itself is a tracked
symlink: a fresh clone gets that exact symlink entry, unchanged, regardless
of where it currently resolves on this machine, so it is judged by its own
tracked status, never by fully following it to wherever it happens to point
today. The repository that holds a target is found by walking upward from
the target's own (parent-resolved) path for a `.git` entry, never the outer
repository's: a target inside a nested repository — a gitignored sub-repo in
meta mode — is judged against that sub-repo's own ignore rules. One batched
`git check-ignore --stdin` call per repository, not one per link, reports
every target that repository both ignores and does not track; Git's own
`check-ignore` already excludes a tracked path from that output "since they
are not subject to exclude rules" (its own documentation), even one a later
`.gitignore` pattern would otherwise match, so no separate `git ls-files`
query is needed. A `check-ignore` call that itself fails — for example on a
pathspec outside the repository — is reported rather than read as "nothing
ignored". Existing on disk is not enough on its own, because a stray
gitignored file passes that check only in the one working tree that happens
to hold it and fails in every fresh clone; being actually ignored, not
merely unstaged, is the question a clone actually faces. When the checked
repository itself has no `.git` at all, none of this is available, and the
check falls back to existence alone. A reference to something that will
never be in any Git repository — machine-local evidence, a generated
artifact under the maintainer's home directory — is written as a plain path,
not a Markdown link, so the gate never evaluates it.

Migration staging (`doc-migrate.py`'s `validate_stage`) runs this same check
against its staged proxy, which stands for the real repository, not a
separate one: the proxy is created as a real sibling of the repository being
migrated (`root.parent`), so a relative sibling link resolves through the staged
proxy to the exact same real target it resolves to from the repository itself
and is judged against that sibling Git repository's tracked state. No
special-casing is needed for this: the rule stands for both staged checks and
ordinary ones — a target in no Git repository at all is reported as an error
either way, catching sibling references that exist only on the maintainer's
machine.

A key in one of the indexed documents fails the gate. It looks for private keys
(the header followed by its data) and for the keys of Anthropic, OpenAI, GitHub,
AWS (the access key ID) and Slack at their full length, in code blocks as well as
in prose. The message gives the file, the line and the kind of key, never the
value. A new document is read before its first `git add`; one that Git ignores
and does not track is not read.

- **Passes on purpose:** a shortened key, one that says `EXAMPLE`, and one with
  five characters in a row that repeat or count up, such as `xxxxx` or `12345`.
- **Not recognised:** passwords and keys without a fixed prefix. Google API keys
  are left out because Firebase publishes the same format in web pages by design.
- **Repair:** put a placeholder in the document and revoke the key. Once it has
  been committed, removing the text leaves it in the Git history.

A document that is not UTF-8 is a violation of its own, reported once and without
any of its content: `<path>: cannot be decoded as UTF-8`. The gate goes on with
every other document, and `--startup` reports the same line. Save the file as
UTF-8 to repair it.

Required scope declarations remain in AGENTS, docs/README, and active-context:

```markdown
<!-- doc-scope:start -->
Scope: A non-empty statement of this document's purpose and boundary.
<!-- doc-scope:end -->
```

Delimiters occupy exact standalone lines outside fences. Partial, duplicate,
reversed, malformed, empty, or obsolete `doc-index-scope` blocks fail. Other
indexed files need no scope, but any present declaration must be valid. The
semantic critic also checks whether a declaration matches the document's role.
Optional scope-write interception is a separate feature documented in
[`scope-guard.md`](scope-guard.md).

Advisories report oversized docs, undated work traces, open session memories,
and missing meta-child orientation heads without changing the exit status.
Orientation heads end with `<!-- orientation ends -->`; they are an advisory
on a complete index, not permission to truncate required reads. Size messages
include lines, bytes, and explicitly estimated tokens.

`doc-start` reports size advisories without editing files. During `doc-end`, each
newly named oversized document gets one verdict in the `Oversized docs —
reviewed` ledger in `docs/harness-backlog.md`: `keep whole` with a reason, or
`split` plus an ordinary backlog item. Existing rows are not reconsidered on
every run. Projects are outside automatic cleanup; active-context shape belongs
to reconciliation. A verdict does not authorize a split. Follow the full
deletion-first split rules in `shared/doc-end/oversized.md`: do not relocate redundant
prose into existing or generated documents to evade a size advisory.

A clean mechanical gate proves graph/metadata consistency, not factual truth.
The lead identifies affected documentation from changed behavior, including
unchanged contracts, dependencies, routing, and missing coverage. Explicitly
invoke the current `doc-critic` skill over that scope, always including
active-context shape even when untouched. Generic code review is not a critic
result. The affected-document list bounds documentation reads; an additional
document needs a concrete dependency on changed behavior. Unrelated project
and session histories are not ambient audit input. Repair STALE claims and repeat affected checks; retain UNVERIFIABLE
claims honestly. Repository artifacts remain English.

## Starting in an empty directory

When you ask for `pa2s-init` in an empty directory outside Git, the agent
offers the directory name as the README title and asks for permission to
initialize a local repository and make the first commit. A different title
leaves the directory name unchanged. No remote is created.

The [terminal command](commands.md#start-in-an-empty-directory) prompts
directly. For chat, `doc-migrate.py init --repo PATH --json` checks eligibility
without writing. Exit 1 with `state: awaiting-authorization` supplies
`default_name`. After consent, pass `--name=TITLE` as one argument and add
`--yes` to that command. An agent must never infer consent from the request
for documentation alone. Declining leaves the directory empty.

The helper rechecks eligibility before writing. Hidden entries, an existing
repository without commits and directories inside other repositories are
ineligible. A successful result (`state: initialized`) supplies the initial
commit as `head`. The workflow uses it as the documentation baseline and
continues with the regular bootstrap. The README and Git history are outside
the migration transaction. If a Git operation fails, inspect the reported
state and `git status` before completing any missing step. Once the first
commit exists, retry `pa2s-init` in that repository.

## Profile and version handshake

`docs/.doc-profile` contains `key = value` records:

| Key | Meaning |
|---|---|
| `harness_version` | Required exact protocol version, now 9. |
| `schema_version` | `1` for new profiles; legacy absence follows checker compatibility rules. |
| `mode` | `leaf` or `meta`. |
| `index_file` | Root `AGENTS.md`; includes both managed and project-owned content. |
| `inventory_ignore` | Optional comma-separated top-level directory names excluded from meta inventory. |
| `build`, `smoke` | Optional known real commands; commented examples are not configuration. |
| `release` | Optional command accepting one `vX.Y.Z`; opts the repository into a release at each passing closure and sets its changelog format. |
| `index_max_lines` | Optional nonnegative thin-index limit; `0` disables it. |
| `doc_max_lines` | Optional nonnegative advisory limit, default `400`; `0` disables it. |

The v9 profile has no `harness_file`. Unknown keys and invalid values fail.
Commands require a matching version before ordinary work. v6, v7, and v8
profiles migrate explicitly through `pa2s-init`; a profile without
`harness_version`, v1–v5 profiles, and ambiguous layouts are unsupported and the
helper refuses them. A repository with no profile is a fresh bootstrap. A newer repository
requires upgrading the kit installation. Missing kit helpers and newer-profile
diagnostics supply the released update command:

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh
```

Select the required feature and restart the client before retrying. Startup and
closure never perform an implicit project migration or downgrade. Codex wrappers
use their installed shared WORKFLOW version.

Migration uses the deterministic `doc-migrate.py` helper, with inspection,
dry-run, apply, and exact rollback. It validates ownership, scopes, symlinks,
collisions, markers, and recognized historical
bytes before mutation. It preserves project bytes and optional profile
settings, validates staged v9 content, retires recognized managed CLAUDE or an
exact customized file adopted with explicit consent, and publishes the profile
version last. Saved transactions permit
recovery; rollback refuses unrelated subsequent edits. Customized files remain
untouched while the agent proposes preservation and requests consent; ambiguous
layouts require a concrete resolution question instead of a guessed merge. Installing the kit
does not migrate repositories or change client instruction-loading settings.

For a v9 repository that still carries an exact predecessor managed delivery
block, update it using the current helper. The recognized predecessor blocks
with the current configuration path remain compatible during the transition.
A custom `PA2S_HOME` should retain its legacy HOME alias until those repository
blocks are updated:

```sh
python3 "$HOME/.config/pa2s/doc-migrate.py" dry-run --repo PATH
python3 "$HOME/.config/pa2s/doc-migrate.py" apply --repo PATH --transaction PRIVATE_DIR
```

Choose a new absolute transaction directory outside repository content or in
its Git metadata, with an existing parent. The helper replaces only the
recognized managed block, keeps the v9 profile, preserves project-owned bytes
and refuses a malformed or customized block. Its ordinary rollback applies to
this path update.

Compatibility reports are optional for deterministic layout migration. Without
a report, the result and transaction record `not-evaluated`, with no claim of
measured runtime support. An explicitly supplied `--compatibility` report must
validate; failed evidence never silently falls back. Legacy explicit
`--allow-unverified` retains `operator-authorized-unverified` and cannot be
combined with a report. Ownership, staging, publication and rollback remain
enforced in every mode. Native client experiments are a separate task.

Migration staging uses a private temporary sibling of the target repository so
relative links to other workspace repositories retain their real context. It
requires permission to create that sibling; allocation failure refuses migration.
Links back into the target are also checked against staged postimages, so a
retired file cannot be validated through its still-present original path.
Migration staging references application and child-repository trees instead of
copying them. Managed files are isolated copies; documentation directories are
recreated with read-only checker references to their source files. Mechanical
refusals return structured violations and `repair-target-documentation` as the
next action. These local preflight repairs belong to the authorized upgrade.
Agents reconcile local links, lifecycle states, inventory and index duplication
from actual content, then retry without another routine approval. Unresolved
ownership, meaning or external setup remains a real blocker. Project-prose
repairs remain outside the helper's three-file transaction.

For a customized root CLAUDE, `inspect` returns `awaiting-authorization` with
`next_action.operation: request-claude-adoption` and the source hash. The agent
reads both instruction files, proposes preservation of project rules outside
the managed AGENTS block and retirement of obsolete protocol prose, then asks
for that specific approval. After approval, it reconciles project prose and
uses `--adopt-claude-sha256` with the approved hash for inspect, dry-run and
apply. The transaction retains original custom bytes/mode and records the
adoption binding. A changed source requires renewed consent; symlinks, sidecars
and other layout checks remain enforced. The option is a caller attestation,
not authenticated proof of consent or semantic preservation. The workflow
verifies the approved mapping with doc-critic. Waiting for an answer leaves the
task pending; it is not a completed refused upgrade.

## Reconciliation, evidence, and baseline

`doc-end` gathers committed changes since the valid baseline plus staged,
unstaged, and relevant untracked changes. The lead also gathers session-only
decisions, corrections, and rejected approaches, then reconciles living docs.
Configured session memory is read only when this session's exact file is known;
do not glob unrelated sessions to reconstruct a history.

Substantial work enters closure after its milestone approvals. Order is lead
reconciliation → authorized owned-content commit → mechanical and affected-document
semantic checks → completion pre-review check and applicable final review →
completion check → baseline finalization → immediate completion check →
authorized metadata-only commit → release. A documentation-only change still
needs explicit completion even without a development reviewer. Missing or stale
required evidence blocks closure. Changed code, docs, instructions, or reviewed
artifacts require affected results to be refreshed; a receipt cannot restore
knowledge lost from the lead's context.

`doc_baseline_commit` must be a real ancestor of HEAD. It means the last reviewed
repository commit, never the hypothetical commit containing current dirty work.
Documentation/index-only commits do not create content drift; dirty changes are
reported separately. Where commits are authorized, commit verified owned content
by explicit path before Phase 4 and its snapshots, including any needed repairs.
Finalize binds the existing HEAD. Advance the baseline only after mechanical
success, zero STALE findings, valid living-context shape, and all applicable
reviews. Run `check`, `finalize`, then `check` again before another commit.
Commit only the finalized baseline/status metadata afterward, verify retained
artifact hashes and valid startup baseline with no new content drift. The
completion snapshot binds HEAD and the index, so a later metadata commit can
make the historical task's snapshot stale. Keep its recorded evidence and verify
its hashes and startup facts after that commit without rebinding the historical
review.

The closing session states its evidence as flags of `doc-check.py --completion
ACTION` (`--completion ACTION --help` lists them). The checker fills in the
schema version, the repository binding, the installed workflow paths, the scope
digest and the file hashes, and stores each result beside its record under
`<git-dir>/doc-completion/`. Keep actual raw reports and exact approved versions
in the existing private task directory `<git-dir>/doc-completion/<task>/`,
copying them byte-for-byte before registering `dc result`. Preserve the approved
version saved at its gate and never rebuild it from later text. Retain every
recorded path and hash after finalization, including when caller scratch is
removed. The checker binds the referenced files by hash. It cannot authenticate
the judgment in the contents. Outcome, producer, report, reviewed documents,
shape, deferrals, version comparisons, and the
snapshot and evidence digest a reviewer was given are the caller's, and a stale
digest is refused. `--input FILE` still accepts the same data as JSON.

Closure also settles what the operator said. With session memory present and the
session known (`CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID` or `--session`), the
reconciliation is refused while an open message of that session has no decision:
settled in a document, nothing durable, or left open with a reason and its
reference in `docs/active-context.md`. `finalize` writes the marks only after the
documents are final; if that fails it says so, prints the commands that remain,
and completes them when run again. Without a store, a known session, or write
access to the store, it records that nothing was settled and continues.

`doc-end` reads two further files, installed once under
`~/.config/pa2s/doc-end/`, only when they apply: `release.md` to cut a
release, `oversized.md` to give a newly oversized document its verdict.

The completion checker is a refusing CLI gate when invoked. It is not a
host-level guarantee that a model cannot bypass the entire lifecycle or invent
an attestation. Preserve actual result references, pending obligations, and
unverifiable findings across delegation and resumption.

Doc-harness removes owned [automatic-av registrations](runtime-completion.md)
from selected runtimes. It does not install the OpenCode automatic-av plugin or
its dependencies. Manual `pa2s-settings autonomy` remains available with shortcuts and the automatic pass is disabled.
Already loaded native hooks/plugins may need a session restart. This does not
remove the separate repository completion-evidence CLI or lifecycle reviews.

The optional [verification advisory](verification-warnings.md) reads required
mechanical/focused receipts for an explicitly selected task and reports missing,
failed or stale evidence without blocking a session. Finalized historical tasks
stay quiet. Optional notifications require an exact runtime/session binding;
they never infer a current task or replace this completion contract.

## Work traces and living context

Substantial or multi-session work has a dated brief and plan before execution.
Briefs record intent and rationale without lifecycle frontmatter. Plans use
`status: planned | active | blocked | failed | completed | superseded`.
`failed` closes an unsuccessful attempt and retains its unmet result and failure
reason; `blocked` identifies resumable work. Startup excludes failed, completed
and superseded plans from its open list. Only `completed` means verified success;
`failed` never certifies delivery or relaxes completion evidence. Checkboxes are
reading aids, not authoritative state. A small
single-session fix can omit the pair with an explicit work-trace decision.
Consolidation creates a missing required trace from the lead's transcript;
delegated critics report absence instead of inventing content.

Active context contains verified operational facts, unresolved work, and next
actions under only `State now`, `Unresolved`, and `Next`; target about 120 lines.
It is not a changelog. Route durable facts to durable docs. Preserve displaced
session narrative verbatim in dated sections at the top of the archive, with
an honest unknown date when necessary. Do not silently delete history.

The archive remains indexed for links but is exempt from the oversized-doc
advisory and startup reading. The mechanical gate checks headings; the semantic
critic checks narrative and excess length. Shape alone can require closure even
on a clean tree. A delegated shape failure blocks baseline advancement and
returns reconciliation to the lead.

## Test-pruning memory

The shared `pa2s-test-prune` skill ships with doc-harness to Claude, Codex, OpenCode
and Antigravity CLI skill directories. In Codex, request `$pa2s-test-prune tests/`
or name a narrower suite.
Its [instructions](../shared/skills/test-prune/SKILL.md) define risk-based pruning,
coverage transfers, evidence retention and scope boundaries. Installation checks
establish delivered bytes and ownership, not native invocation or pruning judgment.

Authorized cleanup retains dated decisions under `docs/test-audits/`, with a link
from the repository's docs index on first use. An audit identifies removals and
retained risks, deliberately lost checks, actual results, log locations and
unresolved causes. Resumption reuses the relevant audit and applicable work trace.
Without a harness the skill uses a named repository scratch audit; it does not
bootstrap or migrate documentation. Read-only requests remain read-only.
Current testing guidance belongs in durable docs; active context retains only
current state and unresolved work. Existing lifecycle gates govern the change.

## Releasing

Versions are `MAJOR.MINOR.PATCH`. The cross-project resume release is
PA²S v10.0.0. The public chat rename is v11.0.0. Product lines v9, v10 and v11 use documentation protocol v9.
Keep `harness_version = 9` in existing profiles. Other features increment
the minor version and fixes increment the patch. A protocol change requires
a new product major and explicit repository migration. Develop protocol
changes in a separate clone or linked worktree because installed symlinks
can expose checkout edits immediately.

The checker and release script use `RELEASE_PROTOCOLS` in
`shared/scripts/doc-check.py` to validate product and protocol pairs.
The table also recognizes historical v8 tags with protocol v8.
The kit checkout checks its highest local semver tag on `main` and on every
branch or detached HEAD exposed through an installed checker symlink.
An unknown tag major or an incompatible protocol blocks the gate.
A matching next-major changelog heading permits a pending release and
reports an advisory. A checkout without visible release tags gets an
advisory. The checker never fetches tags.

An older installed checker on the kit's own `main` checkout may report that
the v10 or v11 tag is incompatible with protocol v9. For a copy installation run
`pa2s update --dry-run`, then `pa2s update`, restart the client and retry
`doc-start`. For symlinks follow the checkout instructions from `pa2s update`.
[Upgrade instructions](user-guide.md#8-commands-update-troubleshoot--uninstall)
cover older launchers. Downstream v9 projects need no migration.

`CHANGELOG.md` contains `Unreleased` and dated version sections. With a configured
command, `doc-end` Phase 5 first retries the newest `## vX.Y.Z` heading when no
matching tag exists. For the kit's release command it also checks publication
of an existing newest tag and retries an incomplete Release or missing
required assets, even if `Unreleased` is empty, unless withheld. A conflict or
unavailable publication check retains the pending version and reports the
diagnostic. Otherwise, it releases
at every passing closure on the release branch (`main`) whose `Unreleased` section
is not empty and whose tracked tree carries no unrelated changes; it needs no
separate authorization, and skips when not on `main`, when unrelated tracked
changes exist, when `Unreleased` is empty, or when the operator withholds the
release in the current task. `shared/doc-end/release.md` owns version selection, changelog/commit
ordering, baseline update, push, and invocation; unrelated tracked work is not
included.

`shared/scripts/release.sh` runs from the checkout, never the installed command
directory. It checks semver, protocol compatibility, intended tag identity,
nonempty changelog section, clean tracked tree, `main` at `origin/main`, the
mechanical gate, shell tests and Python suites before tagging, pushing and
publishing. A retry verifies the same intended HEAD and existing tag and
publication content, then completes missing steps without overwriting existing
assets. `--publication-status` is read-only: exit 0 means the tagged release and
required assets are complete, exit 3 means pending publication, and exit 1
reports an error or conflict. `--dry-run` runs checks and prints publication
commands. Fixture tests use a bare remote and a `gh` stub.

The tag and the release are titled `PA²S vX.Y.Z`. The release carries two files:
`uninstall.sh`, and a copy of `get.sh` that installs the version being released.
So `releases/latest/download/get.sh` installs the latest release, and
`releases/download/vX.Y.Z/get.sh` that exact one; the copy in the repository
installs `main`. The version goes into one line of `get.sh`,
`PA2S_REF="${PA2S_REF:-main}"`, and the script refuses when that line is not there
exactly once.

GitHub runs the same shell and Python tests on Linux for every pull request and
every push to `main`. On macOS it installs, uses and removes the kit with Apple's
own bash and Python (`.github/workflows/tests.yml`). Manual dispatch can select
a standard hosted macOS runner. Its default runs both jobs. Use `macos_only=true`
for allocation recovery after verifying an actual successful Linux job on the
same release commit. The workflow preserves the Apple Bash and Python preflight
on every runner. `release.sh` does not read CI results. Before release, the lead
checks both actual successful job conclusions on the exact commit, including
when they come from separate runs. Skipped and unallocated jobs supply no pass.

An explicit operator request to defer tests permits `--skip-tests`; the script
reports shell/Python testing as deferred and retains all other release checks.
