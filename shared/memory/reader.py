"""The reader interface `shared/memory/importer.py` uses for every client.

A reader module is named for its client (`claude_reader`, `codex_reader`, `opencode_reader`,
each inside `shared/memory/`) and exposes the three functions below. `shared/memory/importer.py`
is the only caller; a reader never writes to the client's own store, never starts a process
except the `zstd` program a compressed Codex rollout needs, and never opens a file it does not
own (checked by ownership and type before any read).

    CLIENT = "claude" | "codex" | "opencode"            # module-level constant

    discover_session_files(env=os.environ) -> Iterator[SessionFile]
        Every root session file the client's own store holds, honouring the client's own
        relocation variables (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_DATA_HOME`,
        `XDG_STATE_HOME`) and otherwise `$HOME`; a subagent's own file is not a root session.
        A file the reader cannot even stat or whose owner is not the caller is still yielded,
        with `SessionFile.unreadable` set to why: nothing is skipped silently. Order is not
        significant; the importer sorts what it needs sorted.

    read_session(session_file, cursor, deadline=None) -> ScanResult
        Reads what `session_file.path` gained since `cursor` (`None` on a session's first read).
        Deterministic: the same bytes always yield the same messages, turns and compactions, and
        the same new cursor, so a rebuild from the same files matches byte for byte. An
        unparsable record is skipped and counted in `ScanResult.findings`, never raised; a
        genuine ownership/type refusal on the path itself raises `ReaderError`. Ordinary
        truncation of a live file's last line is not a finding. The reader opens a compressed
        Codex rollout (`.jsonl.zst`) itself, through the `zstd` program, read-only.
        `deadline`, a `time.monotonic()` value, optionally bounds a large first read (task item
        7: a hook's own one-second budget must hold even then): a reader that supports it stops
        at a clean record boundary once it is spent and sets `ScanResult.incomplete`, with a
        cursor that resumes exactly there on the next call; a reader that ignores the parameter
        (never incomplete) always reads everything newly available in one call, as before.

    read_prompt_history(env=os.environ) -> Iterator[PromptEntry]
        Every entry the client's own prompt history holds, for every project, oldest first.
        `PromptEntry.session_id` and `.at` are set where the client's history carries them
        (Claude Code, Codex); left `None` where it does not (OpenCode), and the importer then
        matches by text alone. An entry the client itself marks as a draft never sent, or an
        image placeholder, is yielded with `is_draft` or `is_placeholder` set, never silently
        dropped, so the importer can tell "no prompt here" from "a prompt the history does not
        explain".

Shapes (plain tuples of built-in types; no reader constructs a `sqlite3` row or touches a store):

    SessionFile    = (path, client, session_id, working_dir, front_end, model, unreadable)
                     `unreadable` is `None` or a short reason string.
    ScanResult     = (cursor, messages, turns, compactions, findings, incomplete)
                     `incomplete` is True when `read_session` stopped at `deadline` before
                     finishing everything newly available (task item 7); `False` (the default
                     when a reader omits it) otherwise. The returned `cursor` still lets a later
                     call resume exactly where this one stopped.
    Message        = (id, turn_id, at, text, client_marked_origin, prompt_source, client_id)
                     `client_marked_origin` is one of "typed", "injected", "inter_agent", or
                     `None` when the client marks nothing for this record (the origin rule then
                     falls through to the prompt-history match). `prompt_source` is whatever
                     short tag the client itself attaches (e.g. Claude's `promptSource`), or
                     `None`. `client_id` is the identifier supervision's own ledger would have
                     recorded this message under (a peer message's `origin.msg_id` on Claude, a
                     rollout item's own `client_id` on Codex), or `None` where the client carries
                     none; it exists only so the importer can consult that ledger (design
                     contract, origin rule 1) and is never itself an origin mark.
    Turn           = (id, started_at, ended_at, final_answer, files, commands,
                      commentary_checkpoint, final_answer_is_commentary,
                      checkpoint_at, checkpoint_tokens)
                     The optional commentary checkpoint is a valid block body.
                     The phase flag keeps interim commentary out of the ordinary
                     final-answer checkpoint extraction.
                     `files` and `commands` are lists of strings (a changed path, a run command
                     line), in first-seen order, a subagent's own folded into its parent turn
                     where the client's files attribute them deterministically; `[]` otherwise,
                     never `None`.
    Compaction     = (at, trigger, pre_tokens, post_tokens, model, window)
    PromptEntry    = (client, session_id, at, text, is_draft, is_placeholder, project, incomplete)
                     `project` is the working directory the client's own history recorded for
                     this entry (Claude's `project` field), or `None` where the history carries
                     none (Codex, OpenCode) or does not apply. `incomplete` is set when the entry
                     holds an unresolved paste placeholder whose body the history itself lost
                     (the session file, when one still exists, always carries the paste expanded
                     in full and is used instead); `False` otherwise. Both default when omitted,
                     so a reader built before they existed keeps working unchanged.
    Finding        = (path, kind, detail, at)

`ReaderError` is the one exception a reader raises; the importer reports it as a finding and
continues with the other files.

    session_meta(cursor) -> (working_dir, model, front_end)
        Optional. What the reader's own cursor dict learned about the session as it scanned, for
        `store.upsert_session`. A reader that already fills these in `SessionFile` at discovery
        time may omit this function; the importer calls it only when present.

    session_name(cursor) -> operator-given name, or None
        Optional (M4, `recall resume NAME`). The operator's OWN name for the session -- never a
        title the client generated on its own -- when this reader's client records one at all
        (Claude Code's `custom-title`; `claude_reader.session_name`). `None`, or the function
        omitted entirely, for a client with no such concept (Codex's session-index name is also
        set by the client itself, with nothing distinguishing the two in its own file; OpenCode
        has none established) -- the importer calls it only when present, same as `session_meta`.

    history_project(entry) -> project root string, or None
        Optional. Given a `PromptEntry` this reader's own `read_prompt_history` yielded, the
        project it belongs to when the client's history records enough to tell (Claude's own
        `project` field, resolved through `paths.project_root`); `None` when it does not (Codex,
        OpenCode) or the entry's project cannot be resolved. Only a reader whose history can
        answer this participates in importing a session whose file is gone (design contract,
        "History before activation"; gap A of the M2 report): the importer never guesses a
        project for an entry this returns `None` for.

    is_draft_entry(entry, rollout_messages) -> bool
        Optional (Codex). Given a `PromptEntry` and the plain text of every message a reader
        already read from that entry's own rollout this run, whether the entry is a draft the
        client's own UI cleared before it was ever sent (observed natively: Ctrl+C clears a typed
        draft into the history all the same). `None`/absent where the client's history carries no
        such ambiguity.
"""
from collections import namedtuple


class ReaderError(RuntimeError):
    """An owned/typed-file problem found while discovering or reading a client's store."""


SessionFile = namedtuple('SessionFile', 'path client session_id working_dir front_end model unreadable')
ScanResult = namedtuple('ScanResult', 'cursor messages turns compactions findings incomplete')
# `incomplete` defaults to False: a reader that never stops before the end of what it read
# (every reader before task item 7, and OpenCode's own indexed-query read today) need not pass
# it at all. True means this call's own `deadline` ran out before the end of the file/query, so
# what it returned is a genuine prefix, not everything available -- the caller must not mark the
# file "complete" in the catalog, and the hook/importer must leave the session resumable.
ScanResult.__new__.__defaults__ = (False,)
Message = namedtuple('Message', 'id turn_id at text client_marked_origin prompt_source client_id')
Message.__new__.__defaults__ = (None,)  # client_id defaults to None for a reader built before this grew
Turn = namedtuple('Turn', 'id started_at ended_at final_answer files commands commentary_checkpoint final_answer_is_commentary checkpoint_at checkpoint_tokens')
Turn.__new__.__defaults__ = ([], [], None, False, None, None)
Compaction = namedtuple('Compaction', 'at trigger pre_tokens post_tokens model window')
PromptEntry = namedtuple('PromptEntry', 'client session_id at text is_draft is_placeholder project incomplete')
PromptEntry.__new__.__defaults__ = (None, False)  # project, incomplete default for a reader built before they existed
Finding = namedtuple('Finding', 'path kind detail at')


def session_file(path, client, session_id, working_dir=None, front_end=None, model=None, unreadable=None):
    return SessionFile(str(path), client, session_id, working_dir, front_end, model, unreadable)


def finding(path, kind, detail, at=None):
    return Finding(str(path), kind, detail, at)
