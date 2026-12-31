# Scope Guard

This document defines the inline scope declaration introduced by documentation
harness v4, its current v9 ownership model, and the contract for optional runtime
enforcement. The implementation is delivered with explicit operator acceptance
of the remaining verification gap. That acceptance does not prove unrun runtime
cases or promote an adapter's measured capability label.

## Declaration format

A declaration is a delimited block outside fenced code:

```markdown
<!-- doc-scope:start -->
Scope: A concise, non-empty statement of the document's purpose and boundary;
the text may continue on following lines.
<!-- doc-scope:end -->
```

The delimiters must occupy their own lines exactly. The content is non-empty
text beginning `Scope:` and may continue on following lines. Harness v9 requires
one block in each mechanically required routing document:

- the configured `index_file`, root `AGENTS.md`, containing its managed protocol
  block and project-owned content;
- `docs/README.md`;
- `docs/active-context.md`.

Each file owns its declaration. The guard parses only the target's inline
`doc-scope` block and never consults `docs/.doc-profile` or another document for
an external scope. The v5 `doc-index-scope` sidecar format is obsolete and the
mechanical gate rejects a remaining active declaration. Non-Markdown files are
never parsed for scope markers: source code and fixtures may contain the
canonical strings as examples without becoming protected files.

Other indexed Markdown files may omit a declaration. If either delimiter or a
block appears, the mechanical gate validates it and rejects partial, duplicate,
reversed, empty, or malformed declarations. The semantic critic separately
checks that valid scope text still matches the document's actual role and is not
misleading or over-broad.

The declaration is an instruction boundary, not a claim that the guard can
decide whether an edit is semantically relevant. The agent receives the scope
and owns that judgment.

## Runtime behavior

Use `$pa2s-settings scope-guard status` on Codex or
`/pa2s-settings scope-guard status` on Claude Code and OpenCode. Replace
`status` with `on` or `off` to change registration.

The optional guard is installed dormant. Interactive installation asks, once
per selected runtime:

`Activate scope guard for <runtime> now (it adds a hook)?`

The default is no. Non-interactive installation requires a separate explicit
activation option; accepting ordinary installer defaults must not activate a
hook. Once active, the guard does not ask the operator for confirmation during
writes, retries, scope changes, or deliberate unmarking.

For a supported file mutation, the adapter normalizes the runtime event and the
shared engine reads the complete target. An unmarked file passes without noise.
For an existing marked file, the first attempt is denied and returns the full
scope plus a challenge. The agent decides whether to stop or retry. A later
eligible attempt can proceed according to that runtime's measured capability
level. The proposed postimage is validated before an allowed mutation so a
normal supported tool cannot silently remove, duplicate, truncate, or corrupt
the block.

Claude Code's official `MessageDisplay` event carries assistant text in `delta`
batches with `message_id`, `index`, and `final`. Interactive runs may deliver
multiple batches; Agent SDK and `claude -p` runs deliver one final batch with
the complete message. The Claude adapter stores batches in owned per-session
state, rejects malformed or conflicting streams, and attests only a complete
contiguous message after `final`. It never parses the private transcript. This
also keeps a nonce and its reason valid when they cross batch boundaries.

The Codex adapter cannot rely on successive tool calls receiving distinct turn
identifiers. In degraded mode the engine therefore admits an identical retry
after a 200 ms boundary. Calls that arrive concurrently inside that boundary
remain denied, while the engine makes no unsupported claim that it attested the
commentary text.

Changing scope is protected as a transition bound to the exact old and new
content. Removing a declaration is a distinct challenge-based administrative
action, not an ordinary write and not a human permission prompt.

Codex's normal workspace sandbox cannot mutate guard state under
`~/.config/pa2s`. Its `$pa2s-settings scope-guard unmark <nonce>` command therefore
falls back to a per-user `/tmp` handoff containing only the random challenge
nonce. The host hook consumes a fresh request once, only for the exact pending
postimage, and deletes it. The handoff does not weaken ordinary writes or make
the sandbox request operator approval.

### When its script is missing

On Claude Code and Codex the guard then refuses every edit, in files without a scope
too. This is deliberate: a guard that disappears without a word is worse than one that
stops you. `/pa2s-settings scope-guard off` (`$pa2s-settings scope-guard off` on Codex) switches it off without the
script. Installing the feature again restores the script:

```sh
curl -fsSL https://github.com/malemi/pa2s/releases/latest/download/get.sh | sh -s -- --features scope-guard
```

## Capability levels

- `full`: the runtime proves the required visible-reason ordering before retry.
- `degraded`: the runtime reliably delivers scope and denies the first attempt,
  but cannot attest that a model-authored reason appeared in the operator UI.
- `unavailable`: the runtime cannot safely provide the required interception
  and context path.

The label is evidence, not aspiration. Unit and fixture tests do not promote an
adapter to `full` or `degraded`; that requires a captured run through the
installed user-facing client.

## Runtime verification matrix

| Runtime | Intended intercepted tools | Current status | Remaining unverified coverage |
|---|---|---|---|
| Claude Code | Native `Write` and `Edit` pre-tool events | Partially verified: v2.1.252 main-session `Edit` under `-p` | Interactive and `Write` coverage, scope transition, resume, and subagent write |
| Codex | Native `apply_patch` pre-tool events, including every target in a multi-file patch | Unverified | Trust/activation, single and multi-file patches, system-message visibility, resume, code-mode call, and subagent write |
| OpenCode | `write`, `edit`, and `apply_patch` through `ctx.tool.hook("execute.before", ...)` | Loads and denies on the installed OpenCode 2 client (2.5.0): a native probe drove a real `write` tool call through the installed engine and observed the hook fire with the real call arguments before the file existed, and the target file stay absent when the handler threw (`tests/opencode_plugins_native.py` repeats this for a scoped document); unverified on OpenCode 1 (native probe did not reach plugin loading; see [known issue](known-issues-and-solutions.md#opencode-2-refuses-a-plugin-that-has-no-default-definition)) | Visible-reason retry ordering (the capability-level distinction below), `edit` and `apply_patch` individually through the native engine, error/context visibility, resume, subagent write, and all of OpenCode 1 |

Exact runtime versions and observed capability labels are recorded here only
after those tests run. Until then, this matrix deliberately makes no claim that
an adapter works.

The recorded Claude `-p` run used the installed active hook against a disposable
scoped `active-context.md`. The first `Edit` was denied with the declared scope
and nonce, Claude emitted the required reason in visible assistant text, and the
one exact retry succeeded. This observation establishes the main-session `Edit`
path only and does not promote the remaining matrix cells.

Later documentation-lifecycle trials on Claude 2.1.280 print mode observed
guard denials that remained after visible-reason retries. OpenCode 1.18.32
documentation edits observed denials followed by successful retries. These
incidental observations do not replace the adapter acceptance matrix or prove
the cause of Claude's failure; see the exact tested configurations in
[`harness-runtime-support.md`](harness-runtime-support.md).

## State and safety boundary

Per-session state belongs below
`~/.config/pa2s/scope-guard/state/<runtime>/<session-id>/`. Target
records use a digest of the normalized canonical path rather than a path-derived
filename. State transitions are serialized and written atomically; stale state
is cleaned within a bounded owned directory.

The Codex administrative-unmark handoff uses a mode-0700 per-user directory in
`/tmp`, rejects symlinked roots, stores mode-0600 requests under nonce digests,
and accepts only exact requests newer than five minutes. Requests are single-use.

The guard evaluates both the existing document and the proposed result. A
mutation it cannot reconstruct safely is denied. Multi-file patches are atomic
from the guard's perspective: one protected unopened or invalid target denies
the call rather than allowing other targets to conceal it.

## Known limits

Coverage is limited to the file tools each adapter explicitly intercepts. Shell
writes, direct filesystem access, MCP tools, specialized tools, or another
process may bypass that path. A new file has no pre-existing declaration to
protect. There remains a time-of-check/time-of-use boundary between a hook
decision and the runtime's write. These are documented limits, not implied
coverage.

Activation also depends on each runtime loading and trusting its registered
hook or plugin. `status` reports what the kit registered — whether its own
link or hook entry is in place, as its printed output says — not
whether the client actually ran the plugin on its last launch: `not
installed`, `installed, dormant`, `enabled`, and for Codex `registered; trust
unverified`. No static check from outside the client can tell a registered
plugin from a loaded one without starting that client, which `status` does
not do. Two native trials in this kit start the real client and read its own
log for a load failure: `tests/opencode_plugins_native.py`, which checks that
each standalone plugin's path is at least attempted and that no `failed to
load plugin` line appears for it, and `tests/memory_opencode_native.py`,
which also reads the log for a `loading plugin` line. Neither kit plugin is
refused on the installed OpenCode 2 client (2.5.0); see the
[known issue](known-issues-and-solutions.md#opencode-2-refuses-a-plugin-that-has-no-default-definition)
for the version that refused them and the fix.

## Harness migration

Migration across harness versions is explicit through `pa2s-init` and its
deterministic helper. The v9 transition validates recognized legacy ownership,
preserves project content, places the managed protocol in `AGENTS.md`, and
publishes the profile version last. Compatibility reports are optional; without
one, migration records `not-evaluated` and makes no runtime support claim. An
explicitly supplied report must validate and never silently falls back.

The helper retires an exact recognized managed root `CLAUDE.md`, or an exact
customized file adopted with explicit consent. A customized file remains
untouched while the agent proposes preservation of project rules in AGENTS
outside the managed block and requests specific approval. After approval,
`--adopt-claude-sha256` binds inspect, dry-run, and apply to the approved source;
a changed source requires renewed consent. The transaction retains the original
custom bytes and mode. Waiting for that answer leaves the upgrade pending.

Required routing scopes remain inline in their own files. Symlinks, sidecars,
and ambiguous layouts prevent publication until resolved; routine local
documentation repairs belong to the authorized upgrade. Saved transactions
support rollback. The helper does not guess prose merges or trim an index to
pass its size limit. Historical v6/v7/v8 templates are migration data, not
current instruction entries. The complete migration contract lives in
[documentation-harness.md](documentation-harness.md).

`doc-start` and `doc-end` only compare versions. On an older repository they
stop and direct the operator to the explicit migration; neither workflow mutates
the repository to make its own preflight pass.
