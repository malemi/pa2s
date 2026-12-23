"""Claude Code session-file and prompt-history reader (reader interface in reader.py)."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import time

from . import checkpoint, paths
from .reader import ReaderError, ScanResult, Message, Turn, Compaction, PromptEntry, session_file, finding


CLIENT = 'claude'
# Claude's prompt history is written by the interactive terminal only; a headless (`sdk`) prompt
# has no entry there. The client still qualifies as "complete history" for the origin rule
# because that front end's own record is complete, and an unmatched message of another front
# end on this client is `unknown` (rule 4), never promoted by rule 5.
COMPLETE_HISTORY = True


def _load_session_scan():
    source = Path(__file__).resolve().parents[1] / 'session_scan.py'
    spec = importlib.util.spec_from_file_location('ai_kit_session_scan', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_scan = _load_session_scan()


def discover_session_files(env=None, deadline=None, handle=None):
    """`handle` is accepted for interface parity with OpenCode's reader (task item 9) but never
    used: Claude keeps one physical file per session, never one shared store to hold a
    connection open against."""
    env = os.environ if env is None else env
    base = paths.claude_config_dir(env) / 'projects'
    if not base.is_dir():
        return
    for project_dir in sorted(base.glob('*')):
        if deadline is not None and time.monotonic() > deadline:
            return
        if not project_dir.is_dir():
            continue
        for path in sorted(project_dir.glob('*.jsonl')):
            if deadline is not None and time.monotonic() > deadline:
                return
            session_id = path.stem
            try:
                info = path.stat()
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    yield session_file(path, CLIENT, session_id, unreadable='ownership/type refused')
                    continue
            except OSError as error:
                yield session_file(path, CLIENT, session_id, unreadable=str(error))
                continue
            yield session_file(path, CLIENT, session_id)


def read_session(entry, cursor, deadline=None, handle=None):
    """`entry` is a `reader.SessionFile`; `cursor` the opaque state this reader returned before.
    `deadline` (task item 7) bounds a large first read; see `ScanResult.incomplete`. `handle`
    is accepted for interface parity with OpenCode's reader (task item 9) but never used: Claude
    has one physical file per session, so there is no shared connection to reuse here."""
    try:
        state, ended, raw_messages = _scan.scan_claude_session(entry.path, cursor, light=False, deadline=deadline, memory=True)
    except _scan.ScanError as error:
        raise ReaderError(str(error)) from error
    incomplete = bool(state.pop('_incomplete', False))
    findings = [finding(entry.path, item['kind'], item['detail']) for item in state.pop('_findings', [])]
    messages = []
    for item in raw_messages:
        marked = None
        if item.get('is_meta'):
            marked = 'injected'
        elif item.get('origin_kind') == 'human' and (
                item.get('prompt_source') in ('typed', 'queued')
                or (item.get('is_command_with_args') and item.get('prompt_source') != 'sdk')):
            # A command with arguments in a headless run (`promptSource` "sdk") was passed by a
            # script or a scheduler, not typed: it stays unmarked and falls to `unknown`.
            # A headless (`sdk`) prompt is also `origin_kind` human but carries no such mark:
            # the probes found it unrecognised by the client's own terminal history either. A
            # custom slash command or skill invocation typed with arguments carries no
            # `promptSource` at all (probe evidence against this machine's own session files),
            # so its own envelope's `origin.kind: human` is the positive mark instead (task item
            # 5: "an operator message with the text as typed"; design contract 7a, "the client's
            # own mark of a typed prompt counts as the positive evidence of rule 3 ... either is
            # enough").
            marked = 'typed'
        elif item.get('inter_agent'):
            marked = 'inter_agent'
        messages.append(Message(item['id'], item.get('turn_id'), item.get('at'), item.get('text') or '',
                                 marked, item.get('prompt_source'), item.get('client_id')))
    turns = [Turn(turn['id'], turn.get('started_at'), turn.get('completed_at'), turn.get('final_answer'),
                  turn.get('files', []), turn.get('commands', []), checkpoint.valid_handoff(turn.get('checkpoint_text')))
             for turn in ended]
    compactions = [Compaction(record.get('at'), record.get('trigger'), record.get('pre_tokens'),
                               record.get('post_tokens'), state.get('model'), None)
                   for record in state.get('compactions', [])]
    return ScanResult(state, messages, turns, compactions, findings, incomplete)


def session_meta(cursor):
    """Working directory, model and front end this scan observed, for `store.upsert_session`."""
    if not isinstance(cursor, dict):
        return None, None, None
    return cursor.get('cwd'), cursor.get('model'), (cursor.get('entrypoint') or 'interactive')


def session_name(cursor):
    """M4 (`recall resume NAME`): the operator's own name for this session (the client's own
    `custom-title` record, never a title it generated on its own -- `ai-title` is a different
    record this reader never reads), or `None` when the session was never renamed. Optional
    reader interface member, like `session_meta`; `importer.py` checks `hasattr` before calling
    it, so a reader with no name concept at all (Codex, OpenCode) needs none of this."""
    if not isinstance(cursor, dict):
        return None
    return cursor.get('custom_title')


def _pid_alive(pid):
    """`True` when `pid` names a process that still exists, on this machine, right now --
    `os.kill(pid, 0)` sends no signal at all, only asks the kernel whether delivery would be
    possible. `PermissionError` -- the pid exists, owned by someone else -- still counts as
    alive, and is checked FIRST: it is itself a subclass of `OSError`, so an `OSError` handler
    listed before it would silently swallow it and report a live pid of another user as dead.
    Any OTHER `OSError` (most commonly `ProcessLookupError`, no such pid) does not count as
    alive."""
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _proc_start_ticks(pid):
    """The kernel's own start-time field for `pid` (`/proc/<pid>/stat` field 22, in clock ticks
    since boot) -- the same field the client's own per-process file records as `procStart`
    (native probes: "procStart equals the /proc/<pid>/stat start time of the client process").
    `None` when `/proc/<pid>/stat` cannot be read at all (the pid is already gone, or this is not
    Linux) or does not parse as expected. `comm` (field 2) is parenthesized and can itself
    contain spaces or `)`, so this splits on the LAST `)` rather than counting fields from the
    start -- the standard technique for this file -- leaving `state` (field 3) at index 0 of the
    remainder and `starttime` (field 22) at index 19."""
    try:
        raw = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8')
    except OSError:
        return None
    fields = raw.rpartition(')')[2].split()
    if len(fields) <= 19:
        return None
    try:
        return int(fields[19])
    except ValueError:
        return None


def session_running(session_id, env=None):
    """M4 (`recall resume`'s own "prefer a session known to have stopped" preference): `True`
    only when `$CLAUDE_CONFIG_DIR/sessions/<pid>.json` names `session_id`, that pid is alive
    right now, AND its own live `/proc/<pid>/stat` start time matches the `procStart` the file
    itself recorded -- a plain liveness check alone cannot tell a session's own original process
    from a LATER, unrelated process the kernel has since reused that exact pid for (confirmed
    with a fixture: a reused pid, alive, with a different start time, must not read as this
    session still running). When the start time cannot be read on either side -- the file carries
    no usable `procStart`, or `/proc/<pid>/stat` cannot be read right now -- liveness alone
    decides, same as before this check existed. Native probes, "Stopped signal": the client
    writes this per-pid file while a terminal session (or a `--print` run) is active and REMOVES
    it on a clean exit; SIGKILL leaves it behind, still naming the pid it always did. Every other
    case -- no file names this session at all, its own pid is dead, an unreadable `sessions`
    directory -- answers `False`: "not confirmed running", the safe default for a live signal
    nothing stored in the project's own database tracks (no reader records a session's own
    starting pid anywhere)."""
    env = os.environ if env is None else env
    sessions_dir = paths.claude_config_dir(env) / 'sessions'
    try:
        entries = list(sessions_dir.glob('*.json'))
    except OSError:
        return False
    for entry in entries:
        try:
            data = json.loads(entry.read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict) or data.get('sessionId') != session_id:
            continue
        pid = data.get('pid')
        if isinstance(pid, bool) or not isinstance(pid, int):
            continue
        if not _pid_alive(pid):
            continue
        recorded_start = data.get('procStart')
        if isinstance(recorded_start, bool) or not isinstance(recorded_start, (int, float)):
            return True  # no usable procStart to compare against; liveness alone decides.
        live_start = _proc_start_ticks(pid)
        if live_start is None:
            return True  # can't read /proc/<pid>/stat right now; liveness alone decides.
        if int(recorded_start) == live_start:
            return True
        # Alive, but a different start time: this pid now names a LATER, unrelated process (a
        # kernel reuse), never this session -- keep looking at any other per-pid file.
    return False


def _pastes_incomplete(item):
    """True when the entry holds a paste placeholder whose body the history did not keep.

    `pastedContents` carries one entry per placeholder; its own `content` is the pasted text
    inline, or `None` when only a cache reference survived (probe evidence,
    memory-probes-20261207/claude/NOTES.txt: "the history holds a placeholder with the paste
    inline or as a hash into a cache that rarely survives"). The session file, read while it
    still exists, always carries the paste expanded in full and is used instead of this entry.
    """
    pasted = item.get('pastedContents')
    if not isinstance(pasted, dict):
        return False
    return any(isinstance(entry, dict) and entry.get('content') is None for entry in pasted.values())


def read_prompt_history(env=None):
    env = os.environ if env is None else env
    path = paths.claude_config_dir(env) / 'history.jsonl'
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ReaderError('Claude prompt history ownership/type refused: ' + str(path))
    except FileNotFoundError:
        return
    with open(path, 'rb') as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            text = item.get('display')
            if not isinstance(text, str):
                continue
            timestamp = item.get('timestamp')
            at = timestamp / 1000 if isinstance(timestamp, (int, float)) else _scan.stamp(timestamp)
            session_id = item.get('sessionId')
            project = item.get('project')
            yield PromptEntry(CLIENT, session_id if isinstance(session_id, str) else None, at, text, False, False,
                               project if isinstance(project, str) else None, _pastes_incomplete(item))


def history_project(entry):
    """The project `entry.project` resolves to, or `None` (reader interface, `history_project`)."""
    if not entry.project:
        return None
    return paths.project_root(entry.project)
