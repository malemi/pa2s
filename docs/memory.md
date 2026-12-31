# Project memory (`recall`)

The `memory` feature keeps a private, per-machine record of root sessions that Claude Code, Codex,
OpenCode and Antigravity CLI (`agy`) run against a project (excluding `agy` child subagent
conversations): what the operator typed, what the session
answered, what files and commands each turn touched. Use `pa2s-recall` in a client or `pa2s recall` in a terminal to
search and manage the record. Below, `recall` refers to the underlying helper. By default the record lives outside
every repository (under `${XDG_STATE_HOME:-$HOME/.local/state}/pa2s/memory/`;
`PA2S_MEMORY_HOME` overrides that path explicitly) and is never
committed; a public repository's own tracked files cite a reference and a generic paraphrase, never
record text.

A project is a Git repository root. A linked worktree belongs to the repository of its main
worktree. Each project gets its own SQLite database; a turn belongs to the project of its own
working directory (or, on Antigravity CLI, the Git workspace resolved from its session-bound
prompt-history entry — falling back for a `Stop` continuation or unmatched/headless turn to the session's latest prior
history workspace — which overrides the session's opening directory when a conversation switches
repositories across turns, while unbound history entries without a session id match only within
the session's active workspace repository) and to every project a file it changed (or, on
Antigravity CLI, targeted in a recorded
file-write tool call) lies in, so a turn run from a parent (meta-repository) directory still
reaches a child repository it touched. Checkpoints and Antigravity CLI compactions follow the same per-turn/active-workspace project attribution. On Antigravity CLI, `transcript_full.jsonl` records planned
`tool_calls` arguments without tool-execution results or denial status, so an attempted or denied
file-write call targeting another repository still attributes that turn to the target repository.

**When a path changes hands.** A linked worktree can be removed and its path taken by another
repository, with a worktree of its own or as a repository created there. A turn, with its prompts and its
hand-off, stays with the repository that held the path when an import first saw the turn, whether it
names the path through a file it changed, through its session's directory or, on Antigravity CLI,
through the workspace of its prompt. That first import, in any project, records the owner of the turn
(`known_worktree_turns` in the catalog), and every later import and rebuild follows the record. Two
changes are real moves, and there the record gives way: a repository created inside the recorded
worktree (`git init` in one of its folders), and a recorded repository that no longer exists
because it was deleted, renamed or folded into the repository around it. "Limits" says what
happens to a turn without a record.

The record carries a model-written checkpoint, a delimited hand-off written only when the
operator invokes `pa2s-save` or explicitly asks to save progress for a fresh session or another
client ("The checkpoint" below); handoffs require that explicit request, and the record does
not yet carry an automatic closure run. `recall` covers full-text search and
management of what is already stored.

## Install and activate

```sh
./install.sh --environment all --features memory --mode copy --on-exist backup --yes
```

The installer places the `recall` helper and the memory package in the kit directory.
Claude Code gets the `pa2s-recall` skill and the `pa2s-save` and `pa2s-resume` commands.
Codex and Antigravity CLI expose all three as skills. OpenCode gets all three commands,
the `pa2s-recall` skill and the memory plugin. Installation leaves capture off on a fresh
install. Use `pa2s-settings memory on` or `pa2s-settings memory off` in a client to
control capture for that client.
The Codex reader needs the `zstd` program to read a rollout the client has compressed.

```sh
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/recall" on claude opencode agy
```

Name one or more of `claude`, `codex`, `opencode`, `agy`. With no name, `recall on` activates
installed non-`NAMED_ONLY` clients (Claude Code, OpenCode and Antigravity CLI) and leaves Codex as
it is: Codex is activated only by name, for the reason given
under "Measured support". `recall on` registers each client's hooks (Claude Code, Codex,
Antigravity CLI) or plugin (OpenCode) in
that client's own configuration, the way scope guard and verification warnings do: a foreign hook
in the same event and a foreign plugin are left untouched. Antigravity CLI stores `"pa2s-memory"`
in `~/.gemini/config/hooks.json` with flat `PreInvocation` and `Stop` handler lists (`; exit 0`,
15s timeout); `recall status` reports `"enabled": false` on that group as disabled, while
`recall on agy` clears `"enabled": false` to re-enable registration. The kit owns its registered entries:
on Claude Code and Codex `recall on` replaces each kit-owned group and `recall off` removes it (so
a hook someone added inside that group goes with it), while on Antigravity CLI non-kit handler entries in `"pa2s-memory"` whose command does not target the
kit's recall-hook entry point (directly or via a symlink alias) are preserved.
An update converts a verified owned predecessor OpenCode plugin link and
Antigravity hook group to the canonical names, retaining foreign entries and
activation settings. The `recall on` command also writes the kit's own activation
flag, `memory.on` under the kit home.
The flag holds the time of the first activation and keeps it while any client stays registered.
`recall off [CLIENT...]` reverses the registration for the named clients, every client when none
is named, and removes the flag once no client remains registered. `uninstall.sh` removes what it
installed and leaves the store; the store itself is removed only by `recall forget`.

The kit never writes Codex's own hook-trust state (`~/.codex/config.toml`). On Codex the operator
still trusts the kit's hook definitions once, in the client itself: the TUI's "Trust all and
continue" at startup, or `/hooks` to review and trust them individually. Codex records that trust
readably, in `~/.codex/config.toml` under `[hooks.state."<hooks file path>:<event>:<group>:
<index>"]` — confirmed against a real `config.toml`/`hooks.json` pair on this machine: the kit's
registered `Stop`, `SessionEnd` and `SessionStart` hooks key as `stop`, `session_end` and
`session_start` — with a `trusted_hash` and an optional `enabled`. The kit's own hook is never
assumed to sit at group `0`, index `0`: it registers alongside other Codex hooks in the same file
(such as the scope guard's `SessionEnd` hook, while `install.sh` retires owned `auto_av`
registrations), appended after whichever groups already exist for that event, so its own position
is located by matching its own command, never read from a fixed index (`register._owned_hook_location`): a
foreign group preceding the kit's own would otherwise have its own trust entry read and
reported as the kit's.
`recall status` (`register.codex_trust`) reads this table, read-only, for every event it
currently registers for Codex: it clears the "trust the kit's hook definitions" reminder once
every one of those events has a trust entry at all, replacing it with "trust present, current
definition match not verified" — how Codex itself derives `trusted_hash` from a hook's own
definition is not established here, so a present entry is never reported as a confirmed match,
only as not missing — and separately names any event whose own entry sets `enabled = false`.

## What it stores

For every root session of the four clients that belongs to the project:

| Record | Fields |
|---|---|
| Session | client, identifier, working directory, front end, model, first and last time |
| Message | text verbatim, origin, the rule that decided it, time; an operator message also gets a stable reference and a state |
| Turn | id, start and end time, final answer, files changed and commands run (on Antigravity CLI, planned `PLANNER_RESPONSE` file-write targets and `run_command` calls recorded without execution status) |
| Compaction | time, trigger, context size before and after where recorded, model, window |
| After-compaction delivery | one row each time the after-compaction text is handed to a session |
| Adoption | which session a Claude Code session resumed with `recall resume --adopt claude`, and when; one per adopting session, kept in the machine's catalog rather than in the project's database |
| Finding | an unreadable file, an unparsable line, an unfamiliar record type, or any other per-file exception a reader or the import's own write raised |

Current and predecessor kit envelopes retain the same provenance when read from
recorded messages.

A message's **origin** is one of `operator`, `kit`, `client`, `inter-agent` or `unknown`; only an
operator message gets a **state**: `open`, `reconciled` (with a destination), `nothing-durable` or
`imported`. A message that predates the feature's activation on this machine starts `imported`, so
turning the feature on creates no backlog; a later message starts `open`.

A finding is the one record kept for the whole machine and not for a project: the import records
it for every client file it reads, whichever project that file belongs to; `recall status`
reports the machine-wide finding count (`Findings: N`) and `recall status --json` lists every
recorded finding and file path, whichever project it is asked about. A per-file exception is always caught at
that file's own boundary and recorded as a finding; the import continues with the next file
rather than aborting the whole project. Text with a lone surrogate escape (`\ud83d`, what a
client's own JSON encoder emits for a cut UTF-16 pair) is stored with that one character replaced
by the Unicode replacement character (U+FFFD) before the write, since a lone surrogate has no
UTF-8 encoding of its own; the words around it are untouched and remain searchable, and `recall
status` never has to report it as a finding at all.

An operator message's reference is `op-` plus ten hexadecimal digits, derived from the client, the
session and the prompt-history entry it matches (or the message id when none matches). It survives
the deletion of the session's own file and a `--rebuild` of the store. `import --rebuild`
re-derives every record from the client files again; it keeps each message's reconciliation state.
Where a fresh pass cannot classify a message as the operator's, it keeps the reference and
origin the store already held: OpenCode's prompt history holds at most 50 entries, and the entry
that matched can have left it. A rebuild therefore cannot withdraw an origin the store once gave,
and, for the same reason, cannot move an already-stable reference either: a message whose fresh
pass still agrees it is the operator's, but whose own matched prompt-history entry has since
rotated out, keeps the reference it already had rather than the different one the fresh pass
would otherwise compute from no match at all. The same identity triple — client, session, message
id — does not always survive a rebuild either: a session whose own file has since been deleted is
recreated by the history-only path under its own, always-different numbering, never the original
file-sourced id; that recreated row is found by its stable reference and keeps its own
reconciliation record exactly as if the identity triple had matched directly. On Antigravity CLI,
when the store already preserved a transcript-backed row before its transcript was deleted, the
rebuild replaces that provisional `hist-*` placeholder with the preserved `msg-*` row and its
`turn_id`, keeping the same stable reference and reconciliation record
(`store.apply_preserved_store_only_records`).

**What `import --rebuild` re-derives, what it keeps, and when.** A rebuild drops and re-derives
every message, turn, compaction and checkpoint of a session whose every known file this rebuild's
own fresh pass scanned completely (`status != 'partial'`), trusting that fresh pass completely: a row the current reader would
not write -- a message kept under a retired id scheme, a record the current import excludes --
does not survive (`store._session_fully_read_this_rebuild`). If an earlier rebuild was interrupted
while `_layout_migration_preserved` or `_layout_migration_preserved_extra` still existed on disk, the
next `open_project_db(..., rebuild=True)` recovers and merges those pending tables first (carrying over
unmatched preserved reconciliation entries as well) before dropping them to start the fresh rebuild. A session whose own working directory
was a linked worktree later removed is re-derived this same way, not restored: its own file is
still there and still read in full, and each of its turns goes to the repository on record for it
("When a path changes hands", above). A turn without a record falls back to the catalog's own
recorded `own_belongs=1` for the session from an earlier, confident read (`importer._belongs`), and
is re-derived fresh exactly as if the directory still existed. A turn with neither is not kept by
this rule.

The moment any of a session's own known files is missing or only partially scanned during this
rebuild, the rebuild keeps what the fresh pass re-derived from readable files and restores or
merges saved rows from `_layout_migration_preserved_extra` via `store.apply_preserved_store_only_records`:
missing `messages` (text, origin, reference, state, `reconciled_to` and `search`), `turns`,
`compactions`, and `checkpoints` are restored, incomplete live `messages` (missing `text`, `turn_id`,
`at`, `state`, or still `incomplete=1`) are healed from the saved row, partial `turns` rows are
upgraded with completed saved `final_answer`, `files_json` and `commands_json`, valid complete
`checkpoints` replace incomplete stubs without borrowing `context_tokens` across stubs or different
timestamps, and `after_compaction_deliveries` rows regain missing metadata. For a multi-segment Codex session with a
missing segment, rows restored from the gone segment and saved complete fields therefore survive alongside
updated readable segments, while updated answers on existing turn IDs are merged rather than
overwritten by partial state.

A catalog row for a path that is simply gone, never replaced, keeps its session in this state on
every rebuild until `recall forget` derives it from nothing instead. A rollout Codex compresses
(`X.jsonl` renamed to `X.jsonl.zst`, still read the same way) counts as the same file as its plain
predecessor, never a vanished one: `store.retire_compressed_predecessor` carries the predecessor's
own `own_belongs`/`working_dir`/`status` into the successor's row -- never overwriting a value the
successor's own resolution already set -- before retiring the predecessor, so the session returns
to being fully read and trusted completely once the `.zst` file is read. Preserved
`after_compaction_deliveries` rows survive a rebuild unless the session is confirmed to have
moved away (`_session_moved_away`). Hooks and the OpenCode plugin write new delivery records.

A session whose working directory the same fresh pass finds resolving to a different,
still-existing project, with no turn of it on record for this project or touching it either, reads
as a genuine move and keeps none of the above -- the one case short of `recall forget` where a rebuild drops a
session's own prior records outright (`store._session_moved_away`). The same move rule applies when a
session's transcript file is already gone and every live prompt-history workspace path for it (along
with any recorded session working directory) now resolves to another existing project, with prior
own-workspace ownership and no preserved turn on record for this project or touching it
(`importer._history_only_sessions`, `store.apply_preserved_store_only_records`). When only some prompt-history entries of a vanished
Antigravity CLI session resolve to another existing project while another entry remains unresolved,
the rebuild drops only the preserved messages and turns whose references are claimed by the other
project, and that are neither on record for this project nor touch it, and retains the unresolved
turns in this store. A session that only ever
belonged here by touching one of this project's own files from elsewhere, never by its own working
directory, is not a move: its own directory has always resolved elsewhere, which reads as
`status='complete'` via the touch, never `status='unrelated'`, so this never matches it. `recall
forget` followed by `recall import` derives everything from the client files alone, with no record
left to fall back to.

A turn that is on record for another repository, and that changed no file of this one, leaves this
project's store at its next rebuild, with its reconciliation mark, when the rebuild reads the turn's
transcript again. This removes the copies that versions up to 9.20.0 left in the project that took a
path over ("Limits" names the exceptions). A copy whose transcript the client has deleted stays. The
owner's own rebuild brings back a turn that is missing there; until then it can be missing from both,
and a message that was reconciled only in the wrong copy is open again.

A Claude Code or Antigravity CLI root session whose own file the client has already deleted (or
not yet written) is still imported from whatever its prompt history holds with a session id and
project/workspace path, under the reference it would have carried had the file existed; Antigravity
CLI excludes child subagent sessions here just as during transcript discovery (failing closed if
`conversation_summaries.db` is missing or unreadable). Codex deletes a rollout only when asked to and its
prompt history carries no project path, so Codex has no history-only path. A resumed Codex session
can span several physical rollout files, chained by the client's own `history_base`; they are read
as the separate files they are but stored as the one session they represent.

A search, `session`, `open` and `status` first import what the client files gained, within a time
budget: ten seconds for these commands, 1.5 seconds for the startup text, about one second for a
hook. `show` reads what the store holds. A
first, untimed `recall import` of a whole machine's history reports progress on standard error.

**Cost.** A hook's import call stays near a second on the largest files of the maintainer's
machine: a
51 MB Claude Code session (151 messages) and a 58 MB uncompressed Codex rollout (47 messages) each
finish inside the one call that discovers them, in under a second; a 54 MB compressed Codex
rollout needs seven calls, 1.17–1.24 seconds each. A much larger live rollout costs more on its
first import: a 168 MB uncompressed one took about two seconds a call over three calls, and its
26 MB compressed form 1.2–2.5 seconds a call over nine calls. Every call makes progress, and a
later call or reading command finishes the import.

## Origin

In order, the first rule that applies decides:

| Order | Condition | Origin |
|---|---|---|
| 1 | Opens with the kit's own envelope or a supervision marker, or is already known to supervision's ledger | `kit` |
| 2 | The client marks it injected or inter-agent | `client` or `inter-agent` |
| 3 | The client marks it typed, or it matches an entry of the client's prompt history | `operator` |
| 4 | No match, in a client/front end whose prompt history is complete | `unknown` |
| 5 | No match, where no complete prompt history exists (OpenCode) and the session started after activation | `operator`, otherwise `unknown` |

A match against the prompt history compares normalized whitespace text: on Claude Code and Codex
it matches within the same session (telling equal prompts apart by position); on Antigravity CLI,
`_align_agy_prompts` (`shared/memory/importer.py`) aligns unseen prompts against both that
session's `history.jsonl` entries and entries lacking `conversationId` (`loose`) using monotonic
timestamp-tolerant matching (`shared/memory/match.py`), leaving a message unattributed
(`unknown`) when it can be omitted without lowering the optimal alignment score and
deterministically picking the first equal-score history entry when every optimal alignment
includes it. Where the client stored a paste as a placeholder, the text around the placeholders
must appear in the message in the same order. OpenCode's history carries no session or time, so
there the match is by text alone.

On OpenCode specifically: a command expansion is marked `client` by matching it against the body of
an installed command, with its `$ARGUMENTS` placeholder filled in; a `run` prompt reaches the
plugin with the same shape as a typed one, so the reader instead asks whether the session's own
`time_viewed` column shows the full terminal client has displayed it. A session it has not
displayed (a headless `run`, `mini`, ACP or `serve` session, or a very new interactive one) gets
neither the prompt-history match nor the start-time fallback: its user messages are `unknown`. An instruction dump, environment context and a skill body never reach a
candidate message on OpenCode at all — the client stores each as a `system`- or `skill`-typed row,
never a `user` one.

On Claude Code a command typed with arguments is an operator message, stored as it was typed; a
bare command and shell-mode input are not messages. On OpenCode a command's expansion is the
client's, and Codex writes no slash command to its prompt history. On Claude Code a built-in client
command typed with
arguments (a model switch, a rename, a goal and its text) is not written to the session file as a
typed prompt. It is taken from the client's prompt history and belongs to the project that entry
names. A command passed with arguments to a headless run is not typed and stays `unknown`. A
record the client flags as injected and gives no origin is not stored at all.

On Antigravity CLI (`agy`), directory discovery and ID lookup (`resolve_session_file`) read
`~/.gemini/antigravity-cli/brain/<conversation_id>/.system_generated/logs/transcript_full.jsonl`
(skipping sessions without `transcript_full.jsonl`), while hook calls (`transcript_path_for`)
prefer a sibling `transcript_full.jsonl` over a hook-supplied compact `transcript.jsonl` path and
read the compact file if only that file exists; workspace and parent metadata sit in
`conversation_summaries.db` and interactive prompts and `/rename` commands in `history.jsonl`.
Subagent child conversations (`parent_conversation_id` / `rootConversationId`) are excluded so
only root sessions enter the store; when `brain/` holds sessions (or on direct `resolve_session_file`
and history-only recovery), missing or unreadable `conversation_summaries.db` fails closed rather
than importing unverified child transcripts. Interactive CLI sessions record typed prompts in
`history.jsonl` and classify via per-normalized-text monotonic `(norm, at)` alignment (`last_turn_interactive`);
headless `agy -p` runs (`front_end='sdk-cli'`) keep unmatched prompts as `unknown`. `SYSTEM` notices
carrying one complete recognized kit envelope (`origin.ENVELOPE_KINDS`) with no trailing text
(either bare or inside a `Stop` wrapper) unwrap under Origin Rule 1, while all other `SYSTEM` notices stay verbatim
`client`-origin (`injected`).

## Commands

For a read-only health summary that works outside Git, use `pa2s status`
(`pa2s status --json` for structured output). It inspects local registration,
Codex trust, recent hook failures and database presence without opening SQLite
stores or importing session files. A present trust record does not verify its
current definition match; malformed or unreadable records are unknown.
`recall status` remains the detailed project operation and can initialize the
store and import sessions.

Every form is invoked the same way in every client:

```sh
python3 "${PA2S_HOME:-$HOME/.config/pa2s}/recall" ...
```

| Form | Does |
|---|---|
| `recall -h` / `recall --help` / `recall help` | Lists available operations without importing or creating stores; `recall search help` searches for the word `help`. Individual subcommands accept `--help`. |
| `recall [--operator] [--session ID] [--context N] TERM...` | Full-text search of the current project, newest first. `--operator` keeps operator messages only. `--context N` adds N surrounding turns with their final answers, files and commands. |
| `recall session [ID]` | One session's operator messages in order, with no query; the most recent session when ID is omitted. |
| `recall resume [ID-OR-NAME]` | The project's most recent OTHER session — ranked by time across all clients while skipping any Claude Code session confirmed still running when another candidate exists (Codex, OpenCode and Antigravity CLI carry no PID-liveness signal) — or, given an exact session id or an unambiguous prefix of it (at least 8 characters), that session directly, or, given a name (one or more words), the session the operator gave that name with the client's own rename command. Prints its latest valid checkpoint when it has one (otherwise says it has none), then its operator messages (after the checkpoint when it has one, every one of them when it does not) and its closing exchange with its own answer — the checkpoint never replaces these, only adds to them — and, when selecting by recency with no argument, up to four further recent sessions (client, name, last activity, `Next`). Needs no session identifier: the asking session is excluded through whichever of `CLAUDE_CODE_SESSION_ID`/`CODEX_THREAD_ID`/`ANTIGRAVITY_CONVERSATION_ID` (and `ANTIGRAVITY_ROOT_CONVERSATION_ID`) the running client sets in the command's own environment (OpenCode has no self-exclusion variable wired in `session_recall.py`). With no other session at all, no session by that id or name, or an ambiguous prefix (which lists the matches instead), says so and exits nonzero for the ambiguous case. `--adopt claude` also records that the asking Claude Code session works from the session found ("After a compaction" below) and, unless the command is refused, adds one closing line saying whether that was recorded (`adopted` and `adoption_note` with `--json`); without the flag nothing is recorded and the output is unchanged. |
| `recall resume --candidates [--json]` | Inspect all eligible recorded sessions of the current project, without resuming or recording adoption. The JSON result has `candidates`, `import_incomplete` and `unreadable_files`; each candidate has client/session identity, name and last activity when available, checkpoint presence/time, bounded Goal and Next excerpts, latest attributed operator message and per-record import completeness. It refreshes records within the import budget and replays legacy Codex checkpoint fields as necessary. A reported incomplete or unreadable import limits the available evidence. The inspection excludes the asking session where wired, like resume. |
| `recall show REF` | One operator message with its turn, by its `op-` reference. A hit that is not an operator message has no reference; `--context N` on the search shows its turn. |
| `recall open [--session ID] [--since DATE]` | This project's open operator messages, of one session or since an ISO date (a bare date means local midnight; a message without a time is kept). The text output counts the ones a filter hides. `--existing` creates no store: with `--json` it prints `null` when there is none, and `{"unavailable": REASON}` when a sandbox keeps it read-only. |
| `recall reconcile REF... --to PATH` / `--nothing` | Records where a message went, or that it carried nothing durable; needs exactly one of `--to`/`--nothing`. Refuses a reference that is not an operator message of this project, and changes nothing at all when it does. `doc-end` marks the messages of the session it closes ([documentation harness](documentation-harness.md#reconciliation-evidence-and-baseline)). |
| `recall status` | Refreshes the project's store, initializing it if necessary. Reports store path and size, counts by client/origin/state, the number of compactions recorded (with `--json`, each one's context size and model), after-compaction deliveries by client, each client's registration and retention of session files, time of the last import, findings, the hook log's own failure count with its most recent lines and the count still inside the startup health check's own 24-hour window, and the count of valid checkpoints per client. |
| `recall import [--rebuild]` | Brings the store up to date; first use creates it. `--rebuild` drops and re-derives from disk while preserving store-only history for missing files plus after-compaction deliveries (except sessions now confirmed unrelated). `--client CLIENT --session ID` imports one session: `agy` resolves `conversation_summaries.db` and the transcript directly, exiting `1` with one line on stderr for an invalid or child subagent ID and exiting `0` (emitting `{"agy": {"files_unreadable": 1}}` under `--json`, empty stderr, and a catalog `unreadable` finding) when either is missing or unreadable; `opencode` returns `{"opencode": {}}` under `--json` when store creation is disallowed and otherwise opens `opencode.db` via `open_handle` (exiting `1` with one line on stderr when an existing path cannot be opened, e.g. a directory, or recording `unreadable` with `files_unreadable: 1` and exit `0` when the file is missing or `read_session` fails); `claude` and `codex` fall back to a tightly budgeted single-client `import_project` scan and exit `0`. |
| `recall forget` | Removes this project's store and its adoptions, after confirmation (`--yes`). A later `recall import` then starts genuinely from scratch. |
| `recall on [CLIENT...]` / `recall off [CLIENT...]` | Activation, described above. |

`--project PATH` names another project; `--all-projects` widens a search beyond the current one.
Global search includes legacy linked-worktree records even before a local search initializes
the canonical store. A message with a unique reference keeps it and appears once.
`--json` works on every reading command. A term that is also a subcommand name is searched with
`recall search WORD`; a leading flag of a bare search (`recall --operator TERM...`) is recognised
the same way. Exit status is 0 on success, including an empty result, 1 on a refusal or failure with one line
on standard error, and 2 on a usage error.

`recall hook EVENT --client claude|codex|agy` (`PreInvocation` and `Stop` on Antigravity CLI) and
`recall slice startup|after-compaction|compacted` are internal entry points a
hook or the OpenCode plugin calls; nobody types them by hand. A `PostToolUse` hook call still
arriving from a registration an older install left behind returns at once, with no import
(`session_recall.py`'s own `_do_hook`): the kit never registers that event itself, and
`recall on claude` and the installer's upgrade both remove such a leftover kit-owned group. A hook entry
always exits 0, whatever it is given, and writes its own failures to the store root's log instead,
which `recall status` shows: a nonzero exit from a turn-end hook reads as "the turn is not
finished" to Claude Code and Codex. That guarantee does not depend on `session_recall.py` running
at all: the registered command itself (`recall on`'s own `python3 "<entry>" hook EVENT --client
RUNTIME; exit 0`) forces the overall exit status to 0 regardless of what runs before the
semicolon — a missing or unreadable entry point, or one so old it predates the `hook` subcommand
— while still passing through whatever that command printed on its own exit, so the text a hook
prints for the client (the `PreCompact` instructions, the after-compaction text) reaches it unchanged. Every registered hook also carries an explicit
timeout (15 seconds, except `SessionEnd`'s own 1-second cap, dictated by the client rather than by
this), so a wedged call is killed rather than left to hang past what the shell trick alone could
ever cover. `session_recall.py`'s own internal exit-0 handling (`run_hook_entry`, and a dedicated
fallback when the `memory` package itself fails to import) is the defense-in-depth layer for when
the entry point is reachable but broken, not the only line of defense. **A hook registered by an
older `recall on` run must be re-registered**: `recall status` (`register.state()`) checks every
registered event's own `command` and `timeout` (plus `name` and `type` for flat `agy` hooks) against
what this version would write, not only whether the kit's own prefix is present, and reports
`enabled: false` with a `todo` entry naming the exact fix whenever they differ — an old-form
registration is never shown as healthy. The operator's own manual fix, `recall on` run again for the
named client, re-derives and replaces the whole registration, event set included, under whatever
environment that run itself sees. `install.sh`, on every install or update, instead calls a narrower
upgrade (`register.refresh_registered_commands`) for every **selected** client (`--environment`) it
finds already registered, in the execute phase, after the operator has confirmed: it rewrites only
the `command`/`timeout` (plus `name`/`type` for `agy`) of an event that selected client already
has, by scanning the registration file's own keys directly, never the full set a fresh `recall on`
would derive from the installer's own environment. The Claude Code upgrade also removes
obsolete kit-owned `PostToolUse` registrations. The upgrade always runs the checkout's own
`register.py`, never whatever copy is or is not installed at the time, so `--on-exist skip` (when
preflight allows execute to run — note that `agy` `memory` installs under `skip` exit before writes
if shared `$KIT_GLOBAL/{recall,session_scan.py,memory}` files already exist and differ from the
checkout) refreshes the selected client's hook just the same as `overwrite` or `backup`; a failure
is one warning line naming the manual `recall on` fallback, never an abort of the rest of the install.
Either way leaves a foreign hook on the same event untouched. On Codex
specifically, `install.sh` (`refresh_registered_commands`) updates changed
entries in place and performs zero writes when an existing entry already
conforms, so re-trusting in `/hooks` is needed only when the registered hook
definition actually changes (`command`, `timeout`, or other hashed fields; see
the hook-trust paragraph above); `recall on codex`, by contrast, rebuilds the
kit group at the tail of each event list and writes `hooks.json` only when the
resulting configuration differs — a conforming kit group already at the tail
produces zero writes, while one followed by a foreign group is moved to the
tail and written, which can change the group index in Codex's `/hooks` trust
key even when commands and timeouts are unchanged. A command a person runs (`recall import`, a search, `recall status`) creates the project's store
on first use, in any repository. A hook and the OpenCode plugin create one at their first event
only when the repository carries the harness profile (`docs/.doc-profile` on disk in the resolved
project root or current checkout, plus the common index when a linked worktree uses a
separate Git directory not named `.git` without `core.worktree`: Git itself makes a separate
directory named `.git` indistinguishable from an ordinary repository at its parent, and does not
record the main checkout's path for an untracked file there). On upgrade, a live
linked-worktree legacy store is merged into the main project store before retiring
the legacy database; distinct messages that independently received the same `op-`
reference across split stores are both preserved with their own reconciliation
states, disambiguating the merged message's reference and keeping its search index
entry in sync. A pre-upgrade separate-git-dir linked-worktree store whose
worktree directory was already pruned with `git worktree remove` before upgrade stays reachable via
`--all-projects` because Git retains no path back to a pruned worktree. The startup text never
creates one.

## Automatic uses

**Startup.** `doc-check.py --startup --json` gains a `memory` member when the feature is installed
and a store exists for the repository: the project's open operator messages, newest first, and the
closing exchange of its most recent OTHER session — that session's own last operator message and
that turn's final answer. The asking session's own open message and its own closing exchange are
excluded, through whichever of `CLAUDE_CODE_SESSION_ID`/`CODEX_THREAD_ID`/`ANTIGRAVITY_CONVERSATION_ID`
(and `ANTIGRAVITY_ROOT_CONVERSATION_ID`) the running client sets
(OpenCode has no self-exclusion variable wired in `session_recall.py`, the same as `recall resume`); a non-empty
text opens with one fixed line naming it a record of earlier sessions, read into this one without
being asked for it, never an instruction to act on. The member's text is bounded to a hard 4,096 UTF-8 bytes, envelope included. In the startup JSON
the text is escaped and sits beside a few counters: the member is about 4.3 KB there when its text
fills the bound, and larger when that text is dense in newlines or quotes. Its `import_incomplete`
field is true when the 1.5-second import before the text ran out of time, so the text can miss
what the clients' files gained since the last import. That import takes the clients in a fixed
order, Claude Code first, then Codex, then OpenCode, then Antigravity CLI. In the earlier
three-client measurement on the maintainer's machine, with nothing new to read, Claude Code,
Codex and OpenCode finished inside the budget (Claude Code's share 0.4 to 0.5 seconds, Codex's
0.2 to 0.3, OpenCode's under 0.05; total 0.7 to 0.85 seconds); Antigravity CLI runs fourth under
the same 1.5-second shared budget. A history long
enough, or a machine slow enough, can still exceed the budget; the field says so rather than
guessing, and what the clients' files gained then enters the text only after a hook or a reading
command. A
message that does not fit is cut in place with a visible mark rather than dropped, and what does
not fit is counted. A missing feature or store adds nothing; a slow or failing call adds an
advisory and never fails the mechanical gate. `doc-start` shows the member and names `pa2s-recall` for
the rest. Without the feature, a doc-harness installation behaves exactly as if it had never been
installed.

The same `recall slice startup` call also carries a **health** check (`memory.slices.
startup_health`, whose warning text directs the operator to `recall status` for hook failures
and missing registrations and `recall status --json` for unreadable-file findings), independent
of whether this repository has a store of its own:

- A recent `hook.log` failure (any line that opens with its own ISO-8601 timestamp and falls
  inside the last 24 hours, including the one a broken or incompatible installed `memory`
  package writes on the hook path; a line written before every line carried a timestamp has
  none and is never counted; a missing log counts as none, a log nobody can read becomes its own
  warning instead of a false "no failures").
- A client that `register.state()` still detects as installed (`installed: true`) and whose own entry in the kit's per-client activation record (`recall on CLIENT`/`recall
  off CLIENT` write it; a bare `recall on` writes each installed non-`NAMED_ONLY` client —
  Claude Code, OpenCode and Antigravity CLI — while a bare `recall off` clears all four, Codex
  included, matching the asymmetry of registration itself described above) says `true` while its current registration
  is not fully present — total or partial, or present only in an older form (a stale command or
  timeout the operator has not yet refreshed reads `enabled: false` the exact same way as one
  genuinely missing), Claude/Codex/OpenCode/Antigravity CLI alike. If the artifacts that identify a client as installed disappear (`installed: false`), this warning is not emitted even when the activation record says `true`. A client with NO entry
  yet is never reported, however this project's own store looks: a project's store is filled
  from every client's own session files on every import regardless of whether that client's
  hooks were ever registered, so it is never read as evidence of activation. Only a WRITE path
  fills in a missing entry, once, from that client's own CURRENT registration: a hook entry, an
  explicit `recall on`/`recall off` (which also fills in every OTHER client's entry, not only
  the one named), or `recall import`. Reading commands never do this — `doc-check --startup`,
  `recall status`, and every `recall slice`/`recall search`/`recall session`/`recall open` call
  read the record exactly as they found it and never write it. The two write paths that can
  reach the record without a client name — a hook's own first-ever seed and an explicit
  `recall on`/`recall off` — hold an exclusive file lock around their own read-modify-write
  cycle, so a seed racing a concurrent explicit call can never overwrite it with a stale copy;
  only the ORDER of two cycles that do not overlap decides the outcome, same as if they ran one
  after the other by hand. Before some write path has run at least once since the record last
  stopped existing, this condition reports nothing for any client it has not yet decided — and
  a client whose registration had ALREADY gone before that first write ran is seeded `false`
  then, exactly like one that was simply never activated; the two are indistinguishable from
  any evidence the check can read, and this cannot be closed with anything the code has to
  read, since no snapshot exists from before the loss — see "Limits" below.
- A session file the readers lost most or all of, recorded in the last 7 days: `recall status`
  counts every catalogued finding (and `recall status --json` lists them all), whereas this
  startup health check excludes the benign `vanished before read` detail (a client's own
  retention deleting a file between discovery and read) and counts every remaining unfamiliar
  record type or whole-file finding unconditionally; a file with unparsable lines counts once, never once per bad line, when it
  produced no message at all, or when at least two of its own bad lines sit on ADJACENT lines of
  the file. Each reader carries the line's own true, absolute position across however many separate reads
  reached it, never a number relative to just one read, so the count behind this rule does not
  depend on how a file was imported. On OpenCode, opening errors on `opencode.db` itself (for
  example when the path is a directory) raise from `open_handle` before per-file handlers,
  causing `recall import` to exit `1` and triggering the separate "`recall slice startup` failed"
  advisory. Once `opencode.db` opens, a `sqlite3.OperationalError` on the `session_v2` discovery
  query (`SELECT id, directory, model FROM session_v2 WHERE parent_id IS NULL`) yields a
  whole-file `unreadable` finding (`files_unreadable: 1`, triggering the startup read warning with
  exit `0`); inside readable rows, a user record whose `text` field is absent or present but not a
  string stores an empty message with an unconditional `empty-message` finding (a present blank
  string stays silent), whereas an assistant record whose `content` field cannot be traversed as
  text/parts (such as a bare integer) raises during read and becomes an `unreadable` finding too
  (`files_unreadable: 1` and startup read warning). Changes to other non-fatal readable-row fields
  (such as an assistant `tokens` or `model` field, or a compaction record) stay silent unless an
  uncaught error makes `recall slice startup` fail outright. The same narrowness applies to
  Claude Code and Codex: a
  change to an existing field inside an otherwise still-parseable record is silent too, on both
  clients, since neither reader validates a record's own shape beyond parsing it as JSON.

Each condition becomes one plain sentence naming `recall status` (or `recall status --json` for the unreadable-session-file warning) as the next step, moved into
`doc-check.py`'s own `advisories.memory` list — never left inside the `memory` member — and
silent, adding nothing at all, when none applies. An error computing one condition becomes one
more such sentence, never a raised exception, and never discards a warning a different
condition already found. `doc-start`
reproduces this advisory unchanged, the same as every other one.

**After a compaction.** The session is given its own operator messages back, verbatim, with its
latest checkpoint when one exists, bounded to a hard 8,192 UTF-8 bytes, with the same cut-and-count
rule. Claude Code and Codex attempt delivery on each `SessionStart`/`compact` callback of the
session itself (on Claude Code a worker's callback attempts none, below) right
after compaction — inside the turn when the compaction happened there, at the next turn after
a compaction by command — emitting text and recording a delivery whenever the text is not
empty: when `operator` messages or a valid checkpoint exist, and on Claude Code also in the
cases listed below (`session_recall.py`, `slices.after_compaction_slice`). On
Antigravity CLI, `PreInvocation`
checks the latest recorded compaction and, if that specific compaction has not been served yet,
atomically claims it once (`slices.claim_after_compaction_delivery`, deduplicated by
`(project_db, session_id, recorded_compaction_timestamp)`, so two compactions with the same
timestamp coalesce and never fall back to older unserved compactions) and injects
`{"injectSteps": [{"systemMessage": {"systemMessage": text}}]}`
when non-empty, covering both manual `/compact` on the next turn and mid-turn auto-compaction
before `invocationNum > 0`. OpenCode has no hook after a compaction; the plugin instead carries
the text through its `context` hook, which runs before every request of the session — computing the
text once per compaction and handing back the same bytes on every later request until the next
compaction arms a fresh one, so a provider can cache the unchanging part of the request. The cost is the text's size, at most
8,192 bytes, on every request of that session from its first compaction on. After the
host's background service restarts, the plugin asks the store once per session, through `recall
slice compacted`, whether a compaction already exists there, and arms a recompute from a positive
answer.

On Claude Code four more rules apply. They were observed natively on that client only
("Measured support" below); the other three clients keep the text described above.

- **A worker receives nothing of its lead.** Claude Code fires a subagent's hooks with the
  lead's own session id and transcript path, plus an `agent_id`, which its documentation defines
  as the identifier of the subagent or in-process teammate the hook fires in. A hook call whose
  input carries `agent_id` imports nothing, prints no after-compaction text and records no
  delivery; its `PreCompact` prints the summary instructions written for a worker (last rule).
  A teammate's compaction was not observed.
- **A resumed session gets back the hand-off it works from.** `recall resume --adopt claude`,
  the form `/pa2s-resume` runs on Claude Code, records an adoption: the asking session, named by
  `CLAUDE_CODE_SESSION_ID`, works from the session found. The catalog keeps one adoption per
  adopting session, the latest replacing an earlier one; `recall forget` removes the project's
  adoptions and `import --rebuild` keeps them. When the hook runs in the resolved project, until the session writes its own
  hand-off after adoption, its after-compaction text opens with the adopted session's latest valid
  hand-off as it stood when it was adopted, under a line that names that session and
  `recall resume <id>`, the command that prints the hand-off whole; the session's operator
  messages follow. The hand-off and the messages share the room: each gets at least half of it
  when it needs that much, and what one leaves goes to the other. When the adopted session left
  no valid hand-off, one line names it and the command instead, and the session's own older
  hand-off, when it has one, stays where it always stands, after the messages.
- **A session with no operator message gets back its prompts.** A session a script starts
  (`claude -p`) holds no operator message: its prompts are stored with origin `unknown`
  ("Origin" above). Its text carries those prompts in the messages' place, under a line saying
  their origin is not established as the operator's; a cut carries the plain mark, since only
  an operator message has a reference to name, and the omission notice counts prompts. A
  session with at least one operator message never gets its `unknown` prompts this way.
- **The summary is asked for the working state.** The client appends what a `PreCompact` hook
  prints to its own summary request. The kit's hook prints a request for a section titled
  "Working state", with one line for each of the hand-off's seven fields and identifiers copied
  exactly. The goal is asked for in plain words, but the instructions that still limit the work word
  for word: only the newest operator messages come back after a compaction, so this line can hold
  the only exact copy of an early limit. For a worker the lines are its task word for word, the
  state, the next step and what the session that started it expects back. The summary stays the client's own text: it is not
  stored as a checkpoint, and the request holds no hand-off delimiter.

**Turn end and session end.** The hook imports only its own session's file. It adds no turn and
prints nothing to the model, except the after-compaction and `PreCompact` text. On Claude Code a
worker's hook call imports nothing (above).

## Cross-project resume

A complete session ID supplied to `pa2s recall resume ID` can select another
recorded project on this machine, even from outside Git. A match requires exact equality. The
private catalog and per-project records provide discovery without duplicating
transcripts. An exact ID takes precedence over a local name or prefix.
A recorded working directory can identify another possible owner even
before it has a store. The selected project must confirm the exact ID
after refresh. An unreadable database can prevent an unambiguous choice.
Success reports the project in text and as `project_root` in JSON.
Several project or client matches require a choice before any handoff or
adoption. Use `--project PATH` to pin the repository and `--client CLIENT` to
resolve a client collision there. For task-based requests the installed
workflows pass `--project .` when restoring a locally selected candidate.

The helper does not change the caller's working directory. The agent must
orient and work in the selected project, or direct the operator to reopen the
client there if the host prevents access. Discovery is limited to available
records. A missing result cannot establish that the session never existed.
Run `pa2s recall import` in the original repository and retry there if needed.
Claude Code records adoption under the resolved root. A compaction hook
running in the starting repository cannot retrieve the other project's
adoption. For automatic recovery after compaction, open the client in the
resolved repository and resume there. See the [native cross-project trial](execution-plans/2026-12-30-cross-project-resume.md#verification).

## The checkpoint

A hand-off is a delimited block the operator explicitly asks the running session to write
through `pa2s-save` or a natural-language request to save progress for a fresh session or another
client. Fill all seven fields with real content between the exact delimiters below.

```
===PA2S-CHECKPOINT-BEGIN===
## Hand-off
- Goal: ...
- Constraints: ...
- Decided: ...
- Rejected: ...
- State: ...
- Next: ...
- Ask: ...
===PA2S-CHECKPOINT-END===
```

The reader also accepts the exact previous matched delimiter pair, so existing
hand-offs remain recoverable after an update.

`shared/memory/checkpoint.py` holds the delimited-block reader and the validity rule;
`shared/memory/importer.py` runs that
reader over every turn's own final answer (or commentary fallback when present), on every client alike,
and records at most one checkpoint row per turn (the first delimited block extracted from that text),
keyed by `(client, session_id, turn_id)` so a re-read of the same turn never duplicates it. When no
row exists for that turn yet, even a block missing one or more fields is inserted with its gaps named
(`checkpoints.missing_fields_json`); once a row exists, `ON CONFLICT` replaces it only on Codex and
Antigravity CLI and only when the incoming block passes `is_valid_checkpoint` (and satisfies the
timestamp/text/tokens conditions), so a second incomplete block for an already stored turn does not
overwrite it, and existing rows remain untouched by incremental re-reads that carry no block (whereas
`recall import --rebuild` re-derives `checkpoints` from disk when every file of a session is re-read
and omits blocks a current parse no longer finds).

**Validity.** A stored row is read back as a real checkpoint only when it passes one further,
shared rule (`checkpoint.is_valid_checkpoint`): every one of the seven fields is present AND
carries text of its own — not empty, not a bare generic filler ("...", ".", "-", "tbd"), and not
the retired automatic request's own verbose field description (kept for backward compatibility,
`checkpoint._RETIRED_REQUEST_TEMPLATE_TEXT`; `pa2s-save`'s own template shows a bare "..." instead)
repeated back, whitespace and case aside. "None" and "n/a" are real answers, never fillers —
"nothing was rejected" and "nothing needs the operator" are genuine content for `Rejected`/`Ask`
— in any case and with or without a trailing period. A field's own value is the rest of its
`- Field:` line plus any lines directly below it that are themselves indented — a real hand-off
can write `- Constraints:` with nothing on that line and the actual content as indented
sub-bullets underneath, rather than crammed onto one line — up to the first line with no leading
whitespace at all, which is always either the next field or the end of the block. The match
otherwise never crosses a line break at all (`checkpoint.py`'s own `_FIELD_LINE_RE` joins the
dash, the field name and the same-line value with `[ \t]*`, never `\s*`, which also matches a
newline): an EMPTY field with no indented continuation reads as empty, never as the text of the
field that happens to follow it. A session that quotes the template verbatim leaves a row with
every field's own line present (so `missing_fields_json` alone reads `[]`) but nothing real in
any of them; this rule is what keeps that from counting as a hand-off. It is applied at READ
time, against the row's own stored `text`, not at write time, so a rebuild that re-derives the
same text yields the same verdict: the one shared function
(`checkpoint.latest_valid_checkpoint`/`is_valid_checkpoint`) backs the after-compaction text,
`recall resume`, and `recall status`'s own count of valid checkpoints. Read read-only against
copies of the real stores this machine holds (deleted after counting): 42 checkpoint rows, 39
valid, 3 rejected — all three are 81-byte rows from one session, every one of the seven fields
genuinely empty; the rule rejects 0 real hand-offs.

**Conversational handoff and explicit commands.** Installed workflows on Claude Code, Codex,
Antigravity CLI and OpenCode route an unambiguous save-for-new-session request to `pa2s-save`
and a request to continue an earlier task to `pa2s-resume`. A decision-only question uses
`recall search`, while a combined earlier-task continuation and decision question restores the
requested work before answering. Ordinary current-session continuation, file saving and new
work do not request a handoff. Claude Code and OpenCode route through the `pa2s-recall` skill and
existing command definitions. Codex and Antigravity CLI expose the handoff skills directly.

For task-specific resumption, the agent inspects `recall resume --candidates --json` and may
use search or session records to identify the task. Candidate excerpts are selection evidence.
The agent restores the selected full session ID through the existing `recall resume` before
acting on its handoff. Claude Code keeps `--adopt claude` on that actual resume only. A newer
unrelated session does not match the specified task. Duplicate names, unnamed sessions and
incomplete imports can require a recognizable choice from the operator. If the records cannot
establish the requested work, the agent reports the evidence gap and any useful retry or save
step. Explicit natural-language requests for the latest eligible session use the existing bare
recency rules on Claude Code, Codex and Antigravity CLI. OpenCode inspects candidates even for
a natural request for the latest eligible session because the helper cannot exclude its own
session. Its explicit `/pa2s-resume` command retains bare recency.

`/pa2s-save` (a command on Claude Code and OpenCode; `$pa2s-save`, a skill, on Codex; `/pa2s-save` or
`$pa2s-save`, a skill, on Antigravity CLI) tells the running session to write the delimited block above
right now, for an agent that knows nothing about the session. The goal is in plain words, and the
operator is quoted only where the exact words matter. `Constraints` says what is authorised and what
is not, and who set each limit; a limit of one client is not passed on to another. `Next` lists the
steps in order, with commands, paths and the sign that each is done. A fact that could make the
steps unnecessary, such as a finished version elsewhere, is settled by the session or made the first
step, never passed on as a remark. Dates, history and detail that a document already holds are left
out unless they change what the next agent does, and the session removes every such sentence before
printing. What the next agent can read for itself (an instruction file, a document, `git status`) is
a path or a command, and steps beyond the next review or test run take one line each. These are
instructions to the model: they name a usual length, and no code measures it. The four clients carry
the same text. Lists are asked for on indented lines, because the validity rule above reads a field
only that far. Text a hook injected into the conversation is never a source. The command then tells
the operator, in one line, to start a new session (`/clear` on Claude Code, `/new` on Codex, or
`/new` / a fresh `agy` session on Antigravity CLI) and resume there: Claude Code and Codex fill in
this session's own id (`/pa2s-resume <ID>` / `$pa2s-resume <ID>`, read from
`CLAUDE_CODE_SESSION_ID`/`CODEX_THREAD_ID`, the same variables `recall resume` reads to exclude the
asking session below); Antigravity CLI instructs bare `/pa2s-resume` by default with optional
`/pa2s-resume <NAME>` or `/pa2s-resume <ID>` (reading `ANTIGRAVITY_CONVERSATION_ID`, and `recall resume`
also excludes `ANTIGRAVITY_ROOT_CONVERSATION_ID`); OpenCode is not wired to pass an excluded session
id to `recall resume`, so its command instructs bare `/pa2s-resume`, finding this session by recency
alone. When the operator says that the next session is another client, the line names that client's
step instead, for example to open Codex in the project folder and type `$pa2s-resume <ID>`. The
command only asks for the hand-off; the normal import at the next turn end or read still has to
record it as a checkpoint — `recall resume`'s own `_refresh` call (the same bounded top-up import
run by `recall search`, `recall resume`, `recall session`, `recall open`, and `recall status` across
supported client readers within the import budget even with hooks off, whereas `recall show` reads
already-indexed records without importing) is what makes that happen before the new session asks for
it, so a hand-off recorded only after the writing session has actually ended is still found.

On Claude Code, `/pa2s-save` prints the block, runs a command to learn the session id and then
writes its closing line, so the block sits in an earlier assistant message of the turn than the
final answer. The Claude reader keeps the latest assistant text of the turn that carries the open
delimiter (`session_scan.py`'s `checkpoint_text`), and the importer stores its block when it is
valid and the final answer holds no valid one; an earlier valid block followed in the same turn
by a later message with an invalid one is not recovered. OpenCode's `/pa2s-save` runs no command;
its reader applies the same fallback defensively, for a block split from the closing line into
separate messages, with no fixture or native run behind that case. A session file indexed before
this reader kept that text needs `recall import --rebuild` to recover an earlier hand-off.

In Codex, the hand-off can appear in assistant commentary while the final
answer contains the resume instruction. The importer keeps a valid commentary
checkpoint across incremental reads and preserves the closing answer. When both
messages carry a valid hand-off, the final answer takes precedence. Both bare
`$pa2s-resume` and an explicit ID use this rule. When the selected session's
rollout was indexed by an older reader, resume replays its checkpoints and
leaves the rest of the index intact. File reads and decompression can take
the replay past its cooperative parsing deadline.

`recall resume [ID-OR-NAME]` (and the matching `/pa2s-resume` command on Claude Code and OpenCode,
`$pa2s-resume` skill on Codex, `/pa2s-resume`/`$pa2s-resume` skill on Antigravity CLI) is the other half: with no argument, it ranks the
project's other sessions by recency across supported clients — excluding the asking session on Claude
Code, Codex, and Antigravity CLI (OpenCode has no self-exclusion ID wired, so it can select the
caller if indexed) and deprioritizing any Claude Code session confirmed still running when another
candidate exists — without filtering to sessions that hold a checkpoint, so a session that never ran `/pa2s-save` is still the
one resumed rather than skipped in favour of an older, stale hand-off. A single-token argument is
tried first as a session id (`store.find_session_by_id`) — an [exact match](#cross-project-resume) or an
unambiguous prefix of at least 8 characters within the selected project —
before falling back to a name match, since a real session id never contains a space; a prefix
matching more than one session raises a refusal naming every match, the same single path every
other CLI error already uses, rather than guessing. On Claude Code, a session a
per-process `$CLAUDE_CONFIG_DIR/sessions/<pid>.json` file still names a pid for is preferred
LAST among the candidates across all clients (`recall resume` ranks other sessions by time and skips
any Claude Code session confirmed still running when another candidate exists) — falling back to
the newest confirmed-running Claude Code session only when no other candidate exists; for Codex,
OpenCode and Antigravity CLI, no PID-liveness signal is read, so candidates from those clients are
ordered by time alone (note: when an `agy` session calls `recall resume`, an older unrunning or
non-running candidate is preferred over a still-running Claude Code session even if the Claude Code
session is newer). A session counts as
running (`claude_reader.session_running`) only when that pid is alive AND its live
`/proc/<pid>/stat` start time matches the `procStart` the file itself recorded — liveness alone
cannot tell a session's own original process from a LATER, unrelated process the kernel has
since reused that exact pid for, which would otherwise hide the very session that stopped; when
either start time cannot be read, liveness alone decides. Given a name
(one or more words — `find_session_by_name`'s own query excludes the asking session itself, so a
newer session that merely copied an older one's name, Claude Code's own behaviour right after
`/clear`, never masks the real, older match), it finds the session the operator renamed to that
with the client's own rename command (Claude Code's `custom-title` and Antigravity CLI's
`/rename` entries in `history.jsonl`; Codex's own session-index
name is set by the client itself on every session, rename or not, with nothing in its own file
telling the two apart, so Codex sessions are never named here). It prints the chosen session's
latest valid checkpoint when it has one, then its operator messages — after the checkpoint when
it has one, every one of them when it does not — and its closing exchange (the checkpoint adds
to these, never replaces them), and — when selecting by recency with no argument — up to four further recent sessions below it, one line each
(client, name when it
has one, last activity, its own hand-off's `Next` when it has one, cut to 200 bytes with a
visible mark when longer) — `recall resume NAME` is the way to a named one of those. The
asking session is
excluded automatically through whichever of `CLAUDE_CODE_SESSION_ID`/`CODEX_THREAD_ID`/`ANTIGRAVITY_CONVERSATION_ID`
(and `ANTIGRAVITY_ROOT_CONVERSATION_ID`) the
client exposes to a command it runs; `session_recall.py` (`_exclude_self`) wires exclusions
only for Claude Code, Codex, and Antigravity CLI, so an OpenCode `/pa2s-resume` run is not
self-excluded by session id (though the intended use right after starting a fresh session does
not hit that case in practice). The `/pa2s-resume` command then tells the model to say, in its own first line, which
session it is continuing, then to continue from the hand-off's own `Next` field when one exists
(otherwise from what the resumed session's own last messages asked for), honoring every
`Constraints` line, and to decide for itself whatever the operator did not reserve rather than
waiting — a limit that the hand-off does not attribute to the operator is a claim to weigh, not a
rule.

### Historical handoff measurements

These trials used earlier command names. They document the behavior observed on
those client versions. See the [public skills plan](execution-plans/2026-12-31-public-skills.md)
for release checks under the current names.

Confirmed natively, real model, real clients, a disposable project (never this repository),
isolated homes: a real Claude Code session (`claude-opus-5-5`) given a goal and a constraint,
`/ai-new` (a complete, well-filled block, all seven fields), `/clear`, then `/ai-resume` — the
new session's own `recall resume` call named no session id, found the cleared session, and
stated both the goal and the constraint correctly, including correctly recognising the
constraint as the OPERATOR's own words rather than acting past the hand-off's own `Ask` (it did
not create the file the hand-off said still needed the operator's go-ahead). The same round trip
on Codex (`$ai-new`, `/new`, `$ai-resume`, kept to two real turns given the account's own weekly
limit) succeeded the same way: Codex's own model DOES comply with the delimited-block request
through this explicit, skill-invoked path. Both stores recorded exactly one checkpoint row each,
`missing_fields_json: []`. OpenCode's own `/ai-new`/`/ai-resume` commands install the same way;
confirmed only against a fixture provider (native-probes, 2026-12-09), never with a real model,
and are UNVERIFIED on that basis — distinct from the OpenCode memory plugin's own import, which
IS verified with a real model in isolated homes (`docs/active-context.md`).

On Antigravity CLI 1.5.32 and 1.6.2, isolated native probes (`tests/memory_agy_native.py`) verify
manual hand-offs. With the obsolete threshold set to 500 tokens, an interactive turn
exceeded it and a headless turn resumed that session with the obsolete opt-in set.
`Stop` imported both answers intact, with zero continuations and zero checkpoints.
In a separate session, the first ordinary turn produced no checkpoint. Explicit
`/ai-new` stored one valid hand-off. In a fresh session, bare `/ai-resume` called
`recall resume` without a session ID and recovered the original constraint.
The probe does not exercise a non-empty operator decision in `Ask`.

The [conversational workflow evidence](execution-plans/2026-12-28-conversational-continuity-and-coordination.md)
uses native TUI sessions with Claude Code 2.1.357, Codex 0.180.0 and Antigravity CLI 1.6.4 in a
disposable project. It covers four cross-client transitions (Claude Code → Codex → Antigravity CLI
→ Codex → Claude Code), valid stored handoffs, exact pending outputs, original constraints,
Claude Code adoption, an older task selected despite newer unrelated work, and ordinary-work
negative cases. Targeted native Codex retries with the current routing instructions restore both
exact source handoffs after candidate inspection, including combined decision requests, and
keep a decision-only query and three negative prompts outside the resume workflow. The plan
records the initial routing failures and Antigravity permission-driver interruptions. This
trial uses natural-language prompts and verifies installed explicit paths and low-level resume;
it does not exercise native slash commands or establish current Codex hook-definition trust.
OpenCode has installed and fixture evidence for this workflow, with no paid native model trial.

## Measured support

Observed against the versions named, on the maintainer's machine in December 2026. "Native"
means exercised in a run of the client, "source" means read in that version's source, "not
established" means neither.

| Capability | Claude Code 2.1.323 | Codex 0.175.0 | OpenCode 2.5.0 | Antigravity CLI 1.5.30 |
|---|---|---|---|---|
| Turn-end hook | Native: `Stop` on success, `StopFailure` on a failed turn; both registered | Native (generic hooks): `Stop` fires in `exec`, the TUI and an app-server client; the kit's own registered hook, re-observed by the addendum, has run only from the TUI; the final answer is already in the rollout when it fires | Native: no turn-end hook exists; the plugin imports on `session.execution.succeeded` and `interrupted` (observed) and on `failed` (read in the source) instead | Native: `Stop` registered in `~/.gemini/config/hooks.json` (`PreInvocation`/`Stop` flat lists) and imports completed turns |
| Session-end hook | Native: fires on exit, SIGINT, SIGTERM, SIGHUP, never SIGKILL; about 1.4s to run | Native (generic hooks), not dependable: a background process sends it ~60s after the last client detaches, sometimes more than once, never after that process is killed; the kit relies on `Stop` and on import at read time instead | Native: not delivered for any session; killing the terminal client does not stop a turn, the background service finishes it | Not relied on; imports run on `PreInvocation`, `Stop`, and command reads |
| After-compaction delivery | Native: a `SessionStart` hook with source `compact`, for a manual and an automatic compaction | Native: the same `SessionStart`/`compact` mechanism, at the next turn after a manual compaction (not re-observed by the addendum, no manual compaction ran there) and inside the same turn after an automatic one (re-observed by the addendum, through the kit's own corrected hook); re-confirmed on 0.175.0 by M3's own diagnostic, across two further real automatic compactions on the interactive TUI, no regression from 0.174.0 | Native: the `context` hook's own system part, computed once per compaction and resent on every later request, including across the background service restarting | Native: `PreInvocation` inspects the latest recorded `CHECKPOINT` compaction and, if that compaction has not yet been served, injects the after-compaction memory envelope into `SYSTEM_SDK` once when non-empty (never falling back to older unserved compactions), verified natively on PTY `/compact` and mid-turn auto-compaction |
| Hook trust | Source: none required | Native (generic hooks): an untrusted definition is skipped silently; the operator trusts once per hooks-file path, event, group and handler, over a hash of the hook's definition: event, matcher, command, timeout and its other fields | Source: no trust step for a plugin | Native: no interactive trust step required (`~/.gemini/config/hooks.json` active on restart) |
| Prompt-history completeness | Native: written by the interactive terminal only; drops a prompt identical to the one before it | Native: written by the TUI only, not by `exec`, a resumed `exec`, or a raw app-server client | Native: written by the full terminal client only; holds at most 50 entries, with no session, time or working directory | Native: `history.jsonl` records interactive CLI prompts and `/rename` slash commands, not headless `agy -p` prompts |
| Origin marking in the client's own record | Native: a typed prompt is marked `origin.kind: human`; a headless prompt is marked `promptSource: sdk` | Native and source: typed and API-submitted messages share one mark with several injected classes, so origin needs the prompt-history match, not the mark alone | Native: a command expansion and a `run` prompt reach the plugin's own hook with the same shape as a typed prompt; an installed command's own on-disk template and `session_v2.time_viewed` are what the reader uses to tell them apart | Native: `USER_INPUT` has `source='USER_EXPLICIT'` in both interactive and `-p`; `agy_reader.py` sets session `front_end` (`cli` vs `sdk-cli`) from `last_turn_interactive`, while `importer.py` classifies each message individually against `history.jsonl` (`match.align_history_messages`), so a session resumed headlessly (`sdk-cli`) preserves prior interactive `operator` messages alongside later unattributed `unknown` messages |
| Injected text excluded before origin runs | Native: an instruction/environment dump and a skill body carry `isMeta`; a task notification and a cross-session message carry another `origin.kind` | Native and source: the same classes carry a distinguishing `content_item_kinds` entry, except a subagent's own task notification, marked the same as a typed message and left `unknown` | Native: three of six classes never reach a candidate message — stored as `system`/`skill`-typed rows, never `user` — and the other three have no shape to test: no supervision transport reads an OpenCode session, and a subagent's own task lives only in its own session | Native: `SYSTEM_SDK` messages are skipped; `SYSTEM` messages unwrap under Rule 1 only when the entire wrapper carries one complete recognized kit envelope (`origin.ENVELOPE_KINDS`) with no trailing text, while all other `SYSTEM` notices store verbatim as `client` (`injected`); child subagents filtered by `parent_conversation_id` / `rootConversationId` |
| Old session files | Native: deleted after 30 days by default | Native and source: compressed to `.jsonl.zst` after 7 days when a feature is on or a request asks for it; deleted only by an explicit delete | Native: no deletion observed | Native: JSONL transcripts retained under `~/.gemini/antigravity-cli/brain/<id>/`; no automatic deletion observed |

On Codex, the trust row and the Session-end ~60s delay rest on a generic hook probe rather than
the kit's registered hooks. Installer-registered kit hooks (`recall on codex` in an isolated
`CODEX_HOME`) are verified natively in interactive TUI sessions for `Stop` recording,
cross-client recall, and `SessionStart`/`compact` after-compaction delivery across automatic
compactions on 0.174.0 and 0.175.0 (recording a developer-role item after each compaction,
though Codex's own compaction can also retain prompt text). Headless `codex exec` / `exec
resume` compaction probes instead configure
the kit's `Stop` and `SessionStart` hooks directly in an isolated `hooks.json`. A resumed
session split across multiple `_<segment>` rollout files chained by `history_base` has not been
produced natively; the Codex rollout reader is verified separately against rollout fixtures (full
trial records live in [the session-recall execution plan](execution-plans/2026-12-06-session-recall.md)). A bare `recall on` still
leaves Codex out by design (`register.py`'s `NAMED_ONLY`); Codex is activated only by naming it,
`recall on codex`. On the maintainer's machine it is activated: `recall status` shows Codex
`enabled`, with per-definition `/hooks` trust in the Codex client required whenever
a registered hook definition is added or changes. When the Codex entry is absent
from `memory-activated-clients.json`, a bare `recall on` runs `seed_activated_clients()`
to initialize Codex from its actual current hook registration (`false` when absent
or incomplete, `true` if already registered), while `recall status` leaves
missing entries absent rather than populating them on read. On Codex, a trusted
`SessionStart` (`compact`) hook can still return after-compaction text even if
another expected event is missing from `hooks.json`; Codex receives no
after-compaction text only when `SessionStart` itself is missing or untrusted (or
when neither operator messages nor a valid checkpoint exist).

In the headless `codex exec`/`exec resume` compaction probe,
prompts carry no typed-prompt history (`operator`), while the reader still classifies kit and
injected items (`kit`/`client`) rather than marking every record `unknown`.
On Codex `after_compaction_slice` (`shared/memory/slices.py`) emits text only when `operator`
messages or a valid checkpoint exist, so a headless probe with neither records no entry in
`after_compaction_deliveries`.

**Claude Code compaction, observed natively on 2.1.357.** Four runs used disposable
repositories with an isolated kit home and store and a 100,000-token window; a fifth ran on the
maintainer's own installation at a 232,000-token window
([results](execution-plans/2026-12-23-compaction-carries-the-work.md#results)).

- A subagent's compaction fires `PreCompact`, `SessionStart` (`compact`) and `PostCompact` with
  the lead's `session_id` and `transcript_path`, plus `agent_id` and `agent_type`; the lead's
  own events carry no `agent_id`. What a `SessionStart` hook prints there lands in the
  subagent's own transcript. Under the worker rule a subagent that compacted five times
  received no kit text and the store recorded no delivery for its lead; the same scenario run
  without the rule handed the subagent its lead's text five times.
- The client appends what `PreCompact` prints to its summary request, under "Additional
  Instructions:", including for the summary it prepares in the background before the limit.
  All seventeen summaries of these runs hold the "Working state" section.
- After `/clear`, `CLAUDE_CODE_SESSION_ID` names the new session in a command that session
  runs: the adoption `/ai-resume` recorded carries the id the client's hook input gives for it.
  The resumed session received the adopted hand-off after each of its compactions: five and
  three in the two isolated runs, two on the maintainer's installation.
- A hand-off written after a compaction keeps what the session inherited: in one run a session
  that resumed another and compacted three times wrote its own hand-off, with the rule typed
  only in the first session under its constraints, and a third session that resumed it followed
  that rule.
- A `claude -p` session received its prompt back after each of its two compactions.
- **Where the client compacts.** About 32,000 tokens below its window. In sessions that read
  one 16 KB file per request, compactions were recorded at 63,972 to 72,645 tokens with a
  100,000 window and at 199,082 and 201,008 with 232,000. A long working session at the 400,000
  the client applies by default to the models observed recorded 367,704 to 375,503 in seven
  compactions, and once 213,467 after 53 idle minutes, consistent with the client's separate
  idle compaction (`idleCompaction`). The size
  the client records is its last request plus an estimate of what was added since, so a larger
  step records a larger size. The `autoCompactWindow` key of a settings file sets the window,
  like the `CLAUDE_CODE_AUTO_COMPACT_WINDOW` variable, for a client started after the key is
  written: a session already open keeps the window it has, and so does the session `/clear`
  opens in the same process.

A capability a client cannot support is recorded as unsupported for that client; it is never
replaced by an instruction and reported as equivalent.

Codex is at 0.175.0 and OpenCode at 2.5.0; the table's Claude Code column was observed on
2.1.323, and the compaction paragraph above names its own version. The OpenCode plugin's
own events (`session.execution.succeeded`/`.failed`/`.interrupted`, `session.compaction.ended`)
are absent from the version published for `@opencode-ai/plugin`'s own typed `Hooks`/`Event`
interfaces, which instead name `session.idle` and `session.compacted`; the installed 2.5.0
binary still accepts and fires the OLDER names through `ctx.session.hook`/`ctx.event.subscribe`
(confirmed native, `tests/memory_opencode_native.py`). The published type package is therefore
not a reliable source for what this plugin API still accepts; a native run against the actual
installed binary is.

## Limits

- The record is private and per-machine; it is never synchronised and never committed. A public
  repository's tracked files cite a reference and a generic paraphrase, never record text.
- A key or password pasted into a session is stored with the session's messages, and a search
  returns it like any other text. `recall forget` alone does not get rid of it: the next import
  reads the client's own session file again, and the key comes back. Delete it from that file
  first, or delete the session in the client, and then run `recall forget` in the project. A turn
  that changed files of another project is stored there too, so run it there as well. Revoke the
  key in any case.
- A turn has no record of its owner when no import saw it before its path changed hands. It goes to
  the repository that holds the path now, and a rebuild in the earlier owner's project drops it
  there. If the path is gone by then, a turn that both projects hold can stay in both. The same can happen to a Codex or OpenCode session that ran in the path under both
  repositories, if version 9.20.0 or earlier imported it after the change.
- An Antigravity CLI session that ran in the path under both repositories stays whole with the first
  one in two cases: version 9.20.0 or earlier imported it after the change, or had imported it before
  the change in other projects only. So do the prompts of a Claude Code or Antigravity CLI
  session that ran there under both, if its transcript is deleted before its later turns are
  imported. When a path went to another repository and came back, and version 9.20.0 or earlier
  imported both projects in between, nothing tells whose a turn was: it can go to the wrong one.
- A search covers only sessions the importer has already read; a slow or partial import, or a
  disabled feature, can make an empty result look like silence that was never there.
- Codex's prompt history is written by its TUI only; `codex exec` and a raw app-server client
  contribute no typed-prompt evidence beyond the rollout itself, so their user prompts with no
  other origin marker are `unknown` rather than `operator` (kit and injected items still
  classify as `kit`/`client`).
- Claude Code's own headless (`promptSource: "sdk"`) prompt carries no `origin` key and no
  prompt-history entry either, so it is `unknown`, the same as any other unmatched message of a
  client with a complete history. After a compaction the session gets it back under a line
  saying so, never as an operator message.
- The adopted hand-off, the prompts of a session with no operator message, the worker rule and
  the summary request exist on Claude Code only. On Codex, OpenCode and Antigravity CLI
  `recall resume` records nothing and the after-compaction text is the session's own operator
  messages and checkpoint.
- An adoption exists only for a session that ran `recall resume --adopt claude` while
  `CLAUDE_CODE_SESSION_ID` named it. A session that ran `/ai-resume` under a version without
  the flag has none. Running `/pa2s-resume` records one.
- The compaction summary is written by the client's model: the "Working state" section is a
  request, followed in every compaction observed ("Measured support"), not a guarantee.
- A version of the kit older than the `adoptions` table leaves it alone. After its
  `recall forget` the project's adoptions stay in the catalog, and are read again once a store
  exists at the same root; after it merges a legacy store into another root, the adoptions stay
  under the old root, unread.
- A prompt that a program types into a client's terminal is classified exactly as a person's typed
  prompt, so it is stored as the operator's wherever a person's would be. The native checks of this
  feature typed theirs through a terminal multiplexer or PTY, and on all four clients the store holds
  terminal-typed probe prompts (including kill-check prompts on Claude Code, Codex and OpenCode) as
  the operator's. Claude Code marks such a prompt typed
  and writes it to its prompt history exactly as it does for a person, so nothing in its files tells
  the two apart.
- OpenCode's prompt history is small, time-free and session-free by construction (at most 50
  entries); for a session the terminal client has displayed, a message that matches no entry is the
  operator's when the session started after activation, and nothing else tells a typed prompt from
  another one there.
- A turn's files and commands come from the client's own edit/shell tool records (Claude, OpenCode,
  and Antigravity CLI — extracting `write_file`/`edit_file`/`write_to_file`/`replace_file_content`/
  `multi_replace_file_content` target paths and `run_command` commands from `PLANNER_RESPONSE` tool calls)
  or, on Codex, a structured `FileChange` item alongside the `exec` call's own command text; a
  subagent's own actions are included only where the client's files attribute them to the parent
  turn deterministically (on Antigravity CLI, child subagent conversations are excluded by root tracking).
- A turn run from a directory outside every project reaches a child project only through the files
  it changed (or, on Antigravity CLI, file-write target paths in recorded `PLANNER_RESPONSE` tool calls); one with no attributable file write from such a directory is recorded nowhere.
- On OpenCode, a delivery made after the client's background service restarts adds its own
  delivery row even for a compaction already delivered before the restart: the plugin's in-memory
  state does not survive the restart, so it recomputes and redelivers once per session rather than
  once per compaction in that case.
- OpenCode's `context` hook waits on a `python3` subprocess (the import/slice call) before every
  model request, measured 0.15-0.19s against the fixture store, bounded by a 5s default
  (`opencode/plugins/memory.ts`'s `RUN_TIMEOUT_MS`, overridable via
  `PA2S_OPENCODE_RUN_TIMEOUT_MS`, matching `shared/scripts/doc-check.py`'s own
  `MEMORY_SLICE_TIMEOUT`), after which the process is killed and the call resolves as if it had
  failed outright (empty text, nothing injected) rather than hanging the turn.
- The startup health check warns only inside a harness repository: `doc-check.py --startup` is
  the one caller, and a repository without `docs/.doc-profile` never runs it at all, so a client
  or finding problem on the maintainer's machine gets no warning through a repository that lacks
  the profile, even though the three signals it reads are themselves machine-wide.
- Whether the operator has trusted the kit's own hook definitions inside Codex is not reported by
  the STARTUP HEALTH CHECK (`memory.slices.startup_health`, surfaced through `doc-check.py
  --startup` and `doc-start`): although `startup_health` calls `register.state()` (which inspects
  Codex's `config.toml` trust entries when Codex hooks are present), the advisory evaluates only
  `installed`, `enabled`, and the activation record, ignoring the trust result -- so an
  untrusted-but-registered Codex hook reads as healthy through THIS check. `recall status`, separately
  ("Install and activate" above, `register.codex_trust`), reads Codex's own `config.toml`
  read-only and clears its reminder once every registered event has a trust entry, though it
  still cannot confirm that entry's own `trusted_hash` actually matches the current hook
  definition -- how Codex computes that hash is not established here.
- Codex's trust record needs Python 3.11 or later: it is a TOML file, which older versions of
  Python cannot read without another package. There `recall status` says that the record cannot
  be read, and does not report the hooks as untrusted.
- The per-client activation record (`memory-activated-clients.json` in the kit home) answers
  nothing for a client it has no entry for -- not a false warning, but not a detected loss
  either -- until one of the three WRITE-capable paths next runs and fills it in from that
  client's own current registration: a hook entry, an explicit `recall on`/`recall off`, or
  `recall import`. Reading a slice, `recall status`, or `doc-check --startup` itself never fills
  it in, however many times they run. On any installation this check is new to, that first write
  has not happened yet for a client nothing has touched since.
- **A loss that races the very first write is permanently unrecoverable, not merely delayed.**
  If a client's registration is already gone by the moment the FIRST write-capable path ever
  seeds its entry, that entry is written `false` -- the same value a client that was simply
  never activated gets. From then on this check is silent for that client until the operator
  runs `recall on <client>` by hand, exactly as if nothing had ever been lost. There is no
  evidence inside this machine that tells the two cases apart: the kit's own `memory.on` flag
  only says the FEATURE was activated for at least one client at some point, never which one,
  and the hooks present for the OTHER clients say nothing about this one either. No snapshot
  exists from before the loss for any future version of this check to read.
- A session-file finding beyond `unparsable-line`, `unfamiliar-record-type`, `unreadable`, and
  OpenCode's own `empty-message` case is invisible to this check entirely: a Claude
  Code or Codex record that still parses as JSON but has a field renamed or moved inside it, and
  non-fatal OpenCode readable-row changes beyond an absent-or-non-string user `text` (`empty-message`)
  or an untraversable assistant `content` (`unreadable`), are silent.
- A Claude Code session renamed before this feature's own `name` tracking existed gets its name
  only after `recall import --rebuild`: an ordinary, incremental import resumes each file from
  where its own cursor already stopped, and a `custom-title` line that cursor has already passed
  is never read again on its own. `recall resume NAME` cannot find such a session until a
  rebuild has run once.
- Antigravity CLI records `created_at` with integer-second resolution. The kit omits
  `reread`, `shortcuts`, `scope-guard`, and `verification-warnings` on this client.
