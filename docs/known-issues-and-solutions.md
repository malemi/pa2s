# Known Issues and Solutions

Recurring problems and their fixes.

## Claude Code re-reads the agent directory between turns

**Behavior** (verified 2026-09-25, Claude Code 2.1.280): an agent file added to
or removed from `~/.claude/agents/` during a session takes effect at that
session's next turn. An agent file edited in a project's `.claude/agents/`,
including a link re-pointed to another file, takes effect at the next
delegation. An edit at user level, which is what a `/pa2s-models` switch makes, was
not run itself; it is expected to reach sessions already open the same way,
because the directory is re-read in both places.

**Verification**: a session started with the model-named workers installed.
Mid-session, they were retired and `execute`, `verify` and `reviewer` were
installed. At its next turn, that session delegated to `execute`, and it was
refused `worker-opus` with `Agent type 'worker-opus' not found. Available
agents: ... execute ... reviewer ... verify`.

**Verification of an edit**: one `claude -p` process in stream-json mode, two
turns, each delegating to an agent in the project's `.claude/agents/`. Between
the turns the agent's `model:` was changed from `claude-haiku-4-5` to
`claude-sonnet-5`, and in a second run its symlink was re-pointed from a
`claude-sonnet-5` file to a `claude-haiku-4-5` one, as `/pa2s-models` does in
symlink mode. In both runs each subagent ran on the model its file named at the
time of the call, as the subagent's own transcript records (`message.model`).
An agent added to the project between the turns was callable at the second.

**Older versions**: Claude Code 2.1.220 (verified 2026-08-04) built the
registry once, at session start. An agent installed mid-session was not found
until the session restarted.

**`*.md.bak` is not an agent** (verified 2026-09-25, Claude Code 2.1.280): a
project `.claude/agents/` holding `probe-live.md` and `probe-bak.md.bak` offers
only `probe-live`. The `<file>.bak` that `install.sh --on-exist backup` leaves
in an agent directory does not load.

## OpenCode reads its agent files once, when its process starts

**Symptom**: a new `*.md` created or copied into
`~/.config/opencode/agents/` during an active session returns `Unknown agent
type: <name> is not a valid agent type` when passed to `task()` as a
`subagent_type`.

**Root cause** (verified 2026-07-25, and on opencode 1.17.18 on 2026-09-25):
OpenCode loads its agent registry when its process starts and does not re-read
it. A session created later in the same process gets the same registry. The
model ID, YAML frontmatter, permissions, and path are not responsible.

**Verification**: a control agent named `worker-auto-test` used the known-good
`opencode/gpt-5.4-nano` model, identical to the operational `worker-gpt`, and
returned the same error. This isolates registry loading as the cause.

**An edited agent is not re-read either** (verified 2026-09-25, opencode
1.17.18): a headless `opencode serve` in a temporary home kept the model it had
loaded for an agent after the file's `model:` changed. `GET /agent` showed the
old model, also for a session created after the edit, and a prompt through the
server (`opencode run --attach`), which opens a new session, resolved the old
model id. A fresh `opencode run` resolved the new one. The ids were ones no
provider has, so the check called no model. The TUI was not driven. So a
`/pa2s-models` switch reaches an OpenCode started after it; one already running
keeps its old models, in new sessions too, until it is restarted.

**Solution**: restart OpenCode so the new agent, or the agent's new model,
enters the registry. Creating or editing an agent while OpenCode runs cannot
change that process, whichever session it is in.

**Anti-pattern**: do not retry configuration reloads, alternate paths, or
symlink workarounds. A restart is required.

## `opencode run` hangs when stdin is not a terminal

**Symptom**: `opencode run --agent <name> "<message>"` started from a script or
from an agent's shell prints nothing and never returns. Its log
(`~/.local/share/opencode/log/opencode.log`) ends at `message=init`, with no
session created and no model call.

**Root cause** (verified 2026-09-25, opencode 1.17.18): when stdin is not a
terminal, `opencode run` waits to read it, and an open pipe that never closes
keeps it waiting.

**Solution**: give it an empty stdin, `opencode run ... < /dev/null`. The same
command then delegated from `build` to `execute` and returned within seconds.

## `opencode debug` output stops at 64 KiB when stdout is a pipe

**Symptom** (verified 2026-09-25, opencode 1.17.18): `opencode debug skill |
<anything>` delivers exactly 65536 bytes, cut mid-JSON, while the same command
writing to a file delivers all of it (218128 bytes on the maintainer machine).
A check that counts skills through a pipe reads a truncated list: it can miss
the skill it looks for, or a duplicate of it.

**Solution**: write the output to a file and read the file, as
`tests/test_role_migration.sh` does.

## `/pa2s-models` on OpenCode shows only what the script prints on stdout

**Behavior** (verified 2026-09-25, opencode 1.17.18): a command's `!` shell line
is replaced by that line's stdout; stderr is dropped and the exit status is
ignored. So `/pa2s-models` runs `ai-budget.py --report`, which prints every
outcome, a refusal included, on stdout and exits 0. An empty block therefore
means the script did not run.

**Verification**: a temporary home whose only OpenCode provider was a local
stand-in endpoint that records requests; no model ran. `/pa2s-models extreme` and
a refused switch each reached the recorded prompt with the script's message in
the block.

## A Claude role agent runs without its shared rules when its skill is missing

**Symptom** (2026-09-22 to 2026-09-24, on this kit's maintainer machine): the
Claude Code role agents ran without the shared blocks — proportional
execution, the report budget, the delivery contract. Asked for its report
limit, a worker answered NONE.

**Root cause**: since `33c3b18` a Claude agent file carries only its role text
and preloads the shared rules with `skills: kit-role-rules`. The machine's
agents were links into the checkout, so they took the new bodies, but nothing
had installed `~/.claude/skills/kit-role-rules`. A preloaded skill that is not
installed fails silently: the agent loads and runs without it.

**Fix** (2026-09-24): the skill was linked as `install.sh` links it, with an
install-log line, and the same probe answered 20. A fresh install always
installs the skill with the agents: `tests/test_agent_profiles.sh:156-162`
fails when an installed agent preloads a skill that is not installed, in copy
and in symlink mode.

**Not covered**: a machine installed before an agent gained its `skills:` line
is not checked; see [`harness-backlog.md`](harness-backlog.md).

## OpenCode 2 refuses a plugin that has no default definition

**Symptom** (verified 2026-12-08, opencode 2.0.32): the kit's scope guard and
its verification-warnings plugin never ran. The client started and answered as
usual. Only its log said why, each time it loaded the plugin: `failed to load
plugin`, with the cause `Plugin must export a default definition with an id and
an effect or setup function`. `scope-guard status` still printed `enabled` and
`verification-warnings status` still printed `registered`: each read the link
it placed, not what the client loaded.

**Root cause**: OpenCode 2 loads a plugin only when the file's default export
is an object with an `id` and an `effect` or `setup` function.
`opencode/plugins/scope-guard.ts` and `opencode/plugins/verification-warnings.ts`
exported a named function instead. `opencode/plugins/memory.ts` already
exported the default definition and already loaded.

**Verification**: one `opencode run --standalone --print-logs` in a temporary
home whose only provider was a local stand-in endpoint; no model ran. Its
plugin directory held copies of the two files and the memory plugin, linked as
the installer links it. The log carried the refusal for the two and none for
the memory plugin. The third-party `opencode-claude-hooks` 0.1.0, named in that
home's configuration, was refused the same way. The maintainer's own client log
held the same refusals of the scope guard and of `opencode-claude-hooks` from
2026-10-23, on the same version.

**Fix** (2026-12-09): both files now export the default `{id, setup}` shape and
load (`tests/opencode_plugins_native.py`, a native trial in an isolated home: no
`failed to load plugin` line for either, and the engine's own log carries a
`loading plugin` line for each). A further native probe, built to answer
whether OpenCode 2 gives a plugin a point before a file mutation at all
(the open question this entry used to leave in `harness-backlog.md`), found
that it does: a `setup`-based plugin's `ctx.tool.hook("execute.before",
handler)` runs before the engine's own tool execution, and throwing from the
handler blocks the mutation — confirmed by driving a real `write` tool call
through the engine and observing the target file stay absent. The ported
scope guard uses that point; `tests/opencode_plugins_native.py` also drives a
real denied write against a scoped document and a real allowed write against
an unscoped one. All of this — the native probe behind this fix, that trial,
and the `write`/`edit` argument finding below — ran against the installed
OpenCode binary, which was 2.5.0 throughout 2026-12-09 (installed 10:42 UTC
that day, before the probe, the port commit, and every rerun); none of it ran
on 2.0.32. Rerun again on 2026-12-09 for this record, both
`tests/opencode_plugins_native.py` and `tests/memory_opencode_native.py` still
pass against the installed 2.5.0 client. The same probe found that the real
`write` tool names its target file's argument `path`, not `filePath` as the
ported bridge previously assumed for both `write` and `edit` (the engine's own
validation error for a call missing it: `Invalid arguments for tool "write":
- path: Missing key`); the port corrects this. A separate native round trip
against `edit` with the same wrong key (`filePath`) got the matching real
error, `Invalid arguments for tool "edit": - path: Missing key`, confirming
`edit` also names its target argument `path`.

**Not covered**: `ctx.tui` — the channel the OpenCode 1 version of
verification-warnings.ts used to show a toast — does not exist in this API. An
isolated probe (2026-12-09, against the installed 2.5.0 binary, headless
`opencode serve`, no interactive client, no model spend) dumped the actual
`ctx` object a `setup` plugin receives: it has no `ui`, `tui`, or `client` key
at all, and its `ctx.event` exposes only `subscribe`, never `publish`. So a
`setup` plugin has no way to raise the `tui.toast.show` bus event the
interactive terminal client's own handler subscribes to (that event type and
its handler both exist in the 2.5.0 binary — `toast` occurs well over a dozen
times there — but neither is reachable from this plugin kind). The context's
other keys (`session`, `rpc`, `shell`, `experimental.terminal`) are unexplored
as a way to show text to the operator. The binary also contains a second,
separate "tui" plugin runtime with its own `ui.toast.show` API; what a plugin
needs in order to run there is not established. So
after the port the plugin loads and evaluates the same advisory on every tool
call but still delivers no visible notification on OpenCode 2; see
[`verification-warnings.md`](verification-warnings.md). Whether either ported
plugin loads or runs correctly on OpenCode 1 is unverified: a native probe
against the installed 1.17.18 binary did not reach plugin loading before
`opencode run` hung, for a cause unrelated to either file; this was not
re-tried on 2.5.0. The third-party `opencode-claude-hooks` was refused the
same way on OpenCode 2.0.32 on 2026-12-08. Re-established on 2.5.0, 2026-12-09:
an isolated probe (headless `opencode serve`, local fixture provider, no model
spend) dropped a plugin in the same pre-port shape — a named export, no
default `{id, setup}` — into a fresh project's plugin directory and drove one
real turn through it; the engine's log still carries `failed to load plugin`
for it, with the same cause, `Plugin must export a default definition with an
id and an effect or setup function`. So the refusal mechanism itself is
confirmed still active on 2.5.0. The `opencode-claude-hooks` package itself is
not installed locally, so whether that specific package still exports the
refused shape on 2.5.0 is unverified; its own refusal on 2.0.32 is only
historical evidence for it by extension. This kit does not patch a third-party
package regardless; the migration skill and `/migrate-check` say so instead
of claiming it handles Claude Code hooks there
(`opencode/skills/migrate-from-cc/SKILL.md`, `opencode/commands/migrate-check.md`).

## The OpenCode 2 background service cannot start while a leftover one holds its port

**Symptom** (verified 2026-12-08, opencode 2.0.32): the client's background
service does not start, `opencode service status` prints `stopped`, and
`opencode service start` and the client's log give the reason:

```
Managed service port 49374 on 127.0.0.1 is already in use by another process.
Configure another port with `opencode service set port <port>` and start the
service again.
```

On the maintainer's machine every start of that service failed this way from
2026-10-21 until the leftover one was stopped on 2026-12-08.

**Root cause**: OpenCode 2 runs sessions and plugins in a background service,
`opencode serve --service`, which the terminal client, `opencode run` and other
commands start when they need it and which outlives them. Started under another home
directory, it takes the same default port. On the maintainer's machine one was
started on 2026-10-20 under a temporary home that held an installation of the
kit, and it kept listening on that port after its parent was gone.

**Solution**: stop the process that holds the port; `ss -ltnp` names it. On the
maintainer's machine the service started at the next attempt once that process
was stopped, on 2026-12-08. `opencode service stop` stops the service of the
home it is run under.

**Avoiding it**: the kit's native trials do not use the background service of
a temporary home. They run `opencode run --standalone`, which hosts its own
server and leaves no process, or start `opencode serve` on a port of their own
and end it, as `tests/memory_opencode_native.py` does.

## The uninstaller exits 1 when `HOME` goes through a symlink

**Symptom** (2026-10-19, macOS): `uninstall.sh --yes` after an install with
`--features all`, in a `HOME` made by `mktemp -d` (under `/var/folders`, and
`/var` is a symlink to `/private/var`), prints `symlink state path refused` and
exits 1. The same happens with the uninstaller before and after its bash 3.2
change, under bash 5.

**Root cause**: `shared/scripts/verification_warnings.py:92` refuses a state
path any of whose components is a symlink, and the warnings' unregistration
resolves its state under `HOME`.

**Effect on the suite** (measured 2026-10-19, identical at `v9.3.1` with bash 5
first on `PATH` and after the bash 3.2 change with either bash): on macOS `tests/test_verification_warnings_delivery.py`
fails 4 cases on this refusal, and `tests/test_skill_path.py` fails 1 case and
errors in 4 (its uninstall exits 1; one comparison sees `/var/...` against
`/private/var/...`). Both build their `HOME` with Python's temporary directory.

**Workaround in the tests**: `tests/test_bash32_scripts.sh` resolves its
temporary root with `pwd -P`. A real `HOME` under `/Users` has no symlinked
component.

**Not covered**: an operator whose `HOME` itself goes through a symlink; whether
the refusal should accept a symlinked `HOME` prefix is undecided.

