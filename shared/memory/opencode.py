"""OpenCode database and prompt-history reader (reader interface in reader.py).

OpenCode keeps every session in one shared SQLite database, not one file per session, so
`discover_session_files` yields one `SessionFile` per root session it finds there, all sharing
the database's own path; `read_session` then scopes every query to that one session's rows,
ordered by time. The live tables are `session_v2`/`session_message`; the legacy tables
`session`/`message`/`part` hold a session's content from before its migration to v2 and are
merged in by time, oldest first, with text assembled from a message's own parts.

Turns are re-derived in full on every call (one indexed query per table, cheap even for the
largest session on this machine: 45 sessions' `session_message` rows alone in well under a
tenth of a second) and returned every time, because `store.upsert_turn` already dedupes its own
search-index insert by locator and its `turns` table upsert is itself idempotent. Messages and
compactions are filtered to new-since-cursor before being returned, because `store.insert_message`
and `store.insert_compaction` are not idempotent against a repeat (the first inserts
unconditionally into the FTS5 `search` table; the second has no unique constraint at all) — a
reader that returned an already-seen message or compaction on a later call would duplicate it.

Origin evidence this reader adds, beyond the generic rule in `origin.py`:

  - A user message whose text is an installed command template's body with its `$ARGUMENTS`
    placeholder filled in (prefix/suffix match against every `command`/`commands` directory
    under the session's own working directory and under the client's global config directory,
    both names because OpenCode itself scans both) is marked `client_marked_origin="injected"`,
    which `origin.classify` already turns into `client` origin. Without this, a command
    expansion falls through to the no-complete-history fallback and would read as the
    operator's, which the design contract forbids.
  - `session_meta(cursor)` reports a `front_end` of `"tui"` when `session_v2.time_viewed` is set
    (OpenCode persists this the first time its full terminal client displays the session; a
    headless `run`, `mini`, ACP or `serve` front end never sets it, confirmed against a native
    probe: memory-probes-20261207/opencode/NOTES.txt), when the session lives only in the legacy
    (v1-table) tables, or when a `session_v2` row's own `version` names a release 1.x build —
    every one of these predates `time_viewed` tracking entirely (real data on this machine: every
    `session_v2` row it has, release `1.17.18`, carries it NULL) and was written by the one full
    terminal front end that existed at the time, so each is "tui" too, never conflated with a
    release-2-or-later `session_v2` row `time_viewed` has not yet reached — and `None` only for
    that last case. Nothing distinguishes a `run` prompt from a typed one at submission time:
    both reach the plugin's `prompt` hook
    with the identical shape, and both are stored identically in `session_message`. This reader
    cannot therefore mark a single message `operator` or `unknown` by itself; it reports the
    session-level fact so the importer's call to `origin.classify` can treat a never-viewed
    session like a client with a complete prompt history (no match there means `unknown`, never
    a guess from the activation time) while still falling back to the activation-time guess for
    a session OpenCode has genuinely never had a terminal look at. The one residual gap: a
    brand-new interactive session's very first message can be imported before the client
    records the view (the view event trails the first prompt by some tens to hundreds of
    milliseconds in the probe), so that one message falls back to the activation-time guess too;
    later reads of the same session see the session-level fact once the client has recorded it.
    This moves a true operator message toward `unknown` in that narrow window, never a run
    prompt toward `operator`, which is the safe direction and is the stated remaining limit.

Files changed and commands run, per turn, including a subagent's own tool calls folded into the
turn that spawned it (a `task` tool call's `input.task_id`/`state.metadata.sessionId` names the
child session `discover_session_files` never yields on its own, since only root sessions are
yielded): computed inline in `read_session` below, now that `Turn` and the `turns` table carry
the two fields. `turn_activity`, further down, keeps the same computation available standalone
(over a session id rather than the rows `read_session` already has in hand); the native test and
`tests/test_memory_opencode_reader.py` exercise it directly.
"""
import json
import os
import sqlite3
import stat
import urllib.parse
from pathlib import Path

from . import checkpoint, paths
from .reader import ReaderError, ScanResult, Message, Turn, Compaction, PromptEntry, session_file, finding


CLIENT = 'opencode'

_FILE_TOOLS = ('edit', 'write')
_COMMAND_TOOLS = ('bash', 'shell')
_ARGUMENTS = '$ARGUMENTS'


def _db_path(env=None):
    return paths.opencode_data_dir(env) / 'opencode.db'


def _state_dir(env=None):
    env = os.environ if env is None else env
    xdg = env.get('XDG_STATE_HOME')
    base = Path(xdg).absolute() if xdg else Path.home() / '.local/state'
    return base / 'opencode'


def _check_owned_file(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ReaderError('OpenCode store ownership/type refused: ' + str(path))


def _connect_ro(path):
    """Opens the client's own database, creating or modifying nothing beside it. A WAL-mode
    database needs its own `-shm`/`-wal` files for a connection to track the write-ahead log,
    and SQLite creates them if absent even for a `mode=ro` connection; `immutable=1` tells it
    there is nothing to track because nothing will change underneath this read, which is true
    exactly when no `-wal` file exists yet (design contract, privacy; native defect "privacy:
    writes outside root" — `opencode.db-wal`/`-shm` were being created by a plain `mode=ro` open).
    When a `-wal` file *does* exist (a concurrent writer may still append to it), this opens
    plain `mode=ro` instead, consistent with a concurrent reader already being safe (probe
    evidence, 0 errors in thousands of concurrent reads during writes)."""
    try:
        _check_owned_file(path)
    except OSError as error:
        raise ReaderError(str(error)) from error
    wal_present = Path(str(path) + '-wal').exists()
    mode = 'mode=ro' if wal_present else 'mode=ro&immutable=1'
    try:
        encoded = urllib.parse.quote(str(path), safe='/')
        conn = sqlite3.connect(f'file:{encoded}?{mode}', uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA busy_timeout=10000')
        conn.execute('SELECT 1').fetchone()
    except sqlite3.Error as error:
        raise ReaderError('OpenCode database unavailable: ' + str(error)) from error
    return conn


def _model_label(raw):
    if not raw:
        return None
    if isinstance(raw, dict):
        value = raw
    else:
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return raw if isinstance(raw, str) else None
    if not isinstance(value, dict):
        return None
    provider, model_id = value.get('providerID'), value.get('id')
    return f'{provider}/{model_id}' if provider and model_id else model_id or provider


def open_handle(env=None):
    """One shared, read-only connection to the client's single database, for a whole import run
    (task item 9: "opens the client's database once per import, not once per session") --
    `discover_session_files`, `session_signature` and `read_session` each accept it as `handle`
    instead of opening their own. `None` when the database does not exist at all yet (the
    caller then has nothing to close either)."""
    env = os.environ if env is None else env
    path = _db_path(env)
    if not path.exists():
        return None
    return _connect_ro(path)


def discover_session_files(env=None, handle=None, deadline=None):
    """`deadline` is accepted for interface parity with the other two readers (task item 7) but
    never acted on: discovery here is one indexed query, cheap even for this machine's largest
    session count (module docstring above)."""
    env = os.environ if env is None else env
    path = _db_path(env)
    if not path.exists():
        return
    conn = handle
    owns_conn = conn is None
    if owns_conn:
        try:
            conn = _connect_ro(path)
        except ReaderError as error:
            yield session_file(path, CLIENT, None, unreadable=str(error))
            return
    try:
        # Task item 7 (review B2): an upstream format drift that renames or drops this table
        # entirely must become one finding for THIS session discovery, never an uncaught
        # exception that -- raised while this generator is driven from inside the shared
        # per-client loop in `importer.import_project` -- would abort every other client's own
        # share of the same `recall import`/search, not only OpenCode's. The legacy `session`
        # table below was already this tolerant; this query was the one gap.
        try:
            rows = conn.execute(
                'SELECT id, directory, model FROM session_v2 WHERE parent_id IS NULL ORDER BY time_created').fetchall()
        except sqlite3.OperationalError as error:
            yield session_file(path, CLIENT, None, unreadable=str(error))
            rows = []
        v2_ids = {row['id'] for row in rows}
        for row in rows:
            yield session_file(path, CLIENT, row['id'], working_dir=row['directory'], model=_model_label(row['model']))
        try:
            legacy = conn.execute(
                'SELECT id, directory, model FROM session WHERE parent_id IS NULL ORDER BY time_created').fetchall()
        except sqlite3.OperationalError:
            legacy = []
        for row in legacy:
            if row['id'] in v2_ids:
                continue
            yield session_file(path, CLIENT, row['id'], working_dir=row['directory'], model=_model_label(row['model']))
    finally:
        if owns_conn:
            conn.close()


def _text_of(parts):
    return '\n'.join(part.get('text', '') for part in parts or []
                      if isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str))


def _v1_rows(conn, session_id):
    """Legacy message/part rows for one session, oldest first; text assembled from its parts."""
    try:
        messages = conn.execute(
            'SELECT id, time_created, data FROM message WHERE session_id=? ORDER BY time_created, id',
            (session_id,)).fetchall()
    except sqlite3.OperationalError:
        return
    for row in messages:
        try:
            data = json.loads(row['data'])
        except ValueError:
            continue
        role = data.get('role')
        part_rows = conn.execute('SELECT data FROM part WHERE message_id=? ORDER BY time_created, id', (row['id'],)).fetchall()
        parts = []
        for part_row in part_rows:
            try:
                parts.append(json.loads(part_row['data']))
            except ValueError:
                continue
        at = row['time_created'] / 1000.0
        if role == 'user':
            text = _text_of([part for part in parts if part.get('type') == 'text'])
            yield row['id'], 'user', at, {'text': text}, parts
        elif role == 'assistant':
            content = [{'type': 'text', 'text': part.get('text', '')}
                       for part in parts if part.get('type') == 'text' and not part.get('synthetic')]
            content += [part for part in parts if part.get('type') == 'tool']
            yield row['id'], 'assistant', at, {'content': content}, parts
        else:
            yield row['id'], role or 'system', at, data, parts


def _v2_assistant_parts(conn, session_id, message_id):
    """The real parts of a v2 assistant message, oldest first: its own `session_message.data`
    carries an empty `content: []` in the installed schema (native: every assistant row of a
    real conversation), and its actual text and tool-call parts live in `session_part`, keyed by
    `(message_id, ordinal)` -- never read by this module before M3 (the gap that left
    `read_session`'s own `turn.final_answer` -- and so every checkpoint block it could ever
    carry -- `None` for a v2 session, M2's own native checks never having asserted on it
    directly: they read the live `/api/session/:id/context` endpoint instead of this store)."""
    try:
        rows = conn.execute(
            'SELECT data FROM session_part WHERE session_id=? AND message_id=? ORDER BY ordinal',
            (session_id, message_id)).fetchall()
    except sqlite3.OperationalError:
        # A fixture or an older schema with no `session_part` table at all: treated the same as
        # one that exists but holds no row for this message, never a crash (same tolerance
        # `_v1_rows` already gives the legacy `message`/`part` pair for a database missing those).
        return []
    parts = []
    for row in rows:
        try:
            parts.append(json.loads(row['data']))
        except ValueError:
            continue
    return parts


def _v2_rows(conn, session_id, since_seq=-1):
    for row in conn.execute(
            'SELECT id, type, seq, time_created, data FROM session_message WHERE session_id=? AND seq > ? ORDER BY seq',
            (session_id, since_seq)):
        try:
            data = json.loads(row['data'])
        except ValueError:
            continue
        if row['type'] == 'assistant':
            parts = _v2_assistant_parts(conn, session_id, row['id'])
            if parts:
                # Mirrors `_v1_rows`'s own reconstruction for the legacy schema, over the real
                # v2 parts instead of the legacy `part` table: a text part is normalised to its
                # minimal shape and a synthetic (auto-continue) one is dropped, exactly as the
                # legacy path already does; a tool part passes through raw, which is what
                # `_tool_activity` below already expects.
                data = dict(data, content=[
                    {'type': 'text', 'text': part.get('text', '')}
                    for part in parts if isinstance(part, dict) and part.get('type') == 'text'
                    and not part.get('synthetic')
                ] + [part for part in parts if isinstance(part, dict) and part.get('type') == 'tool'])
        yield row['id'], row['type'], row['seq'], row['time_created'] / 1000.0, data


def _has_v2_rows(conn, session_id):
    return conn.execute('SELECT 1 FROM session_message WHERE session_id=? LIMIT 1', (session_id,)).fetchone() is not None


def session_signature(entry, env=None, handle=None):
    """`(row_count, newest_time_created)` for this one session, read straight from the live
    database (gap D11): OpenCode writes through its own `opencode.db-wal` file while a session
    runs, so the shared `opencode.db` file's own inode and size can stay constant for a whole
    live session (observed: 4,096 bytes throughout), and `_import_entry`'s generic inode/size
    skip then never notices that session's later turns at all. This reads the same way
    `read_session` already reads live data — `_connect_ro` picks a plain read-only connection
    once a `-wal` file exists beside the main one, never `immutable=1`, so a concurrent writer's
    own uncommitted rows are visible here exactly as they are to a real import. `None` when the
    database itself cannot be opened (the caller then falls back to the file's own inode/size).
    `handle`, the one connection `open_handle` gives a whole import run (task item 9), is reused
    instead of opening (and, on every no-op import, re-touching the WAL's own `-shm` file for)
    a fresh one per session.
    """
    conn = handle
    owns_conn = conn is None
    if owns_conn:
        try:
            conn = _connect_ro(Path(entry.path))
        except ReaderError:
            return None
    try:
        v2 = conn.execute(
            'SELECT count(*) AS n, max(time_created) AS last FROM session_message WHERE session_id=?',
            (entry.session_id,)).fetchone()
        legacy = None
        try:
            legacy = conn.execute(
                'SELECT count(*) AS n, max(time_created) AS last FROM message WHERE session_id=?',
                (entry.session_id,)).fetchone()
        except sqlite3.OperationalError:
            pass
        count = (v2['n'] or 0) + (legacy['n'] if legacy and legacy['n'] else 0)
        candidates = [value for value in (v2['last'], legacy['last'] if legacy else None) if value is not None]
        newest = max(candidates) if candidates else None
        return count, newest
    finally:
        if owns_conn:
            conn.close()


def _merged_rows(conn, session_id, v1_seen, v2_seq):
    """Every row of a session, oldest first: `(at, type, id, data, parts_or_none, is_new)`.

    A real session migrated to v2 keeps its full content mirrored in the legacy `message`/`part`
    tables too (observed: 74 legacy rows beside 75 live ones for the same session), so the
    legacy tables are read only for a session version 1 never carried into `session_v2` at all
    (`discover_session_files`'s v1-only root sessions); reading both for a migrated session would
    double every message. `parts_or_none` is the legacy part list for a v1 row, `None` for a v2
    one. `is_new` is False for a v1 row whose id is in `v1_seen` or a v2 row whose seq is not
    greater than `v2_seq`.
    """
    rows = []
    max_seq = v2_seq
    if _has_v2_rows(conn, session_id):
        for mid, typ, seq, at, data in _v2_rows(conn, session_id):
            rows.append((at, typ, mid, data, None, seq > v2_seq))
            max_seq = max(max_seq, seq)
    else:
        rows = [(at, typ, mid, data, parts, mid not in v1_seen) for mid, typ, at, data, parts in _v1_rows(conn, session_id)]
    rows.sort(key=lambda item: item[0])
    return rows, max_seq


def _tool_activity(content_parts):
    files, commands, child_sessions = [], [], []
    for part in content_parts or []:
        if not isinstance(part, dict) or part.get('type') != 'tool':
            continue
        state = part.get('state') or {}
        tool_input = state.get('input') if isinstance(state.get('input'), dict) else {}
        name = part.get('name') or part.get('tool')
        if name in _FILE_TOOLS:
            target = tool_input.get('filePath') or tool_input.get('path')
            if isinstance(target, str) and target:
                files.append(target)
        elif name in _COMMAND_TOOLS:
            command = tool_input.get('command')
            if isinstance(command, str) and command:
                commands.append(command)
        elif name == 'task':
            child_id = tool_input.get('task_id') or (state.get('metadata') or {}).get('sessionId')
            if isinstance(child_id, str):
                child_sessions.append(child_id)
    return files, commands, child_sessions


def _patch_files(parts):
    files = []
    for part in parts or []:
        if isinstance(part, dict) and part.get('type') == 'patch' and isinstance(part.get('files'), list):
            files.extend(path for path in part['files'] if isinstance(path, str))
    return files


def _opencode_config_dir(env):
    xdg = env.get('XDG_CONFIG_HOME')
    base = Path(xdg).absolute() if xdg else Path.home() / '.config'
    return base / 'opencode'


def _project_opencode_dirs(working_dir):
    """Every `.opencode` directory between `working_dir` and its own project root, inclusive,
    nearest first: a session started in a subdirectory still finds the project's own commands,
    which OpenCode keeps at the project root, not necessarily beside the session's own working
    directory (design contract, "OpenCode origin" — "a project command expanded in a session
    started in a subdirectory is recognised as a command")."""
    if not working_dir:
        return []
    current = Path(working_dir)
    project_root = paths.project_root(working_dir)
    dirs = [current / '.opencode']
    if project_root is None:
        return dirs
    while str(current) != project_root:
        parent = current.parent
        if parent == current:
            break
        current = parent
        dirs.append(current / '.opencode')
        if str(current) == project_root:
            break
    return dirs


def _command_templates(working_dir, env):
    """(prefix, suffix) pairs from every installed command's `$ARGUMENTS` body, project and global."""
    env = os.environ if env is None else env
    roots = _project_opencode_dirs(working_dir)
    roots.append(_opencode_config_dir(env))
    pairs = []
    for root in roots:
        for dirname in ('command', 'commands'):
            directory = root / dirname
            if not directory.is_dir():
                continue
            for candidate in sorted(directory.glob('*.md')):
                try:
                    text = candidate.read_text(encoding='utf-8')
                except OSError:
                    continue
                body = text
                if body.startswith('---\n'):
                    end = body.find('\n---', 4)
                    if end >= 0:
                        body = body[end + 4:].lstrip('\n')
                body = body.rstrip('\n')
                if _ARGUMENTS in body:
                    prefix, _, suffix = body.partition(_ARGUMENTS)
                    pairs.append((prefix, suffix))
                elif body:
                    pairs.append((body, ''))
    return pairs


def _is_command_expansion(text, templates):
    for prefix, suffix in templates:
        if not prefix and not suffix:
            continue
        if not suffix:
            if text == prefix:
                return True
            continue
        if text.startswith(prefix) and text.endswith(suffix) and len(text) >= len(prefix) + len(suffix):
            return True
    return False


def _predates_view_tracking(version):
    """Whether a session's own recorded `version` (the client release that wrote it, e.g.
    `'1.17.18'` or `'2.0.32'`) is from before OpenCode started recording `time_viewed` at all.

    Real data on this machine: every `session_v2`-table session this project has, going back to
    release `1.17.18`, carries `time_viewed` NULL regardless of whether the TUI ever displayed
    it — confirmed against every one of this machine's 220 `session_v2` rows, all `NULL`, none
    from release 2.x or later actually run here yet. `time_viewed` is release-2 evidence (probe,
    OpenCode 2.0.32); a release-1 session already living in `session_v2` (schema migration
    reached it before the release line did) is exactly as good evidence of "the TUI could have
    produced it" as the genuinely pre-`session_v2`, legacy-table one below, never conflated with
    a release-2-or-later session the view event has simply not reached yet (task item 1: "15
    messages equal to a kept terminal prompt became unknown"). `False` (no special-casing, so
    `time_viewed` alone decides) for a missing or unparseable version, or one of release 2+."""
    if not isinstance(version, str) or not version:
        return False
    try:
        return int(version.split('.', 1)[0]) < 2
    except ValueError:
        return False


def _session_meta_row(conn, session_id, fallback_dir, fallback_model):
    """`(directory, model, has_complete_history)`. `has_complete_history` says whether this
    session's own front end is one whose prompt history is sound evidence for rule 3 (design
    contract, "OpenCode origin": "a session stored in the legacy tables of version 1, and a
    version 2 session the terminal client has displayed, use the text match of rule 3; a version
    2 session it never displayed does not"). A legacy (v1-table) session, and a `session_v2` one
    from release 1.x (`_predates_view_tracking`), each predate `time_viewed` entirely and count
    as viewed; only a release-2-or-later `session_v2` row with `time_viewed` still NULL
    (headless `run`/`mini`/ACP/`serve`, or a brand-new interactive session the view event has not
    yet reached) does not. Conflating either kind of "predates tracking" session with "never
    viewed" here, as an earlier fix did, is the defect that made a headless `run` prompt
    `unknown` also strip the text match from every one of them (task item 1)."""
    meta = conn.execute('SELECT directory, model, time_viewed, version FROM session_v2 WHERE id=?',
                        (session_id,)).fetchone()
    if meta is not None:
        viewed = meta['time_viewed'] is not None or _predates_view_tracking(meta['version'])
        return meta['directory'], _model_label(meta['model']), viewed
    try:
        legacy = conn.execute('SELECT directory, model FROM session WHERE id=?', (session_id,)).fetchone()
    except sqlite3.OperationalError:
        legacy = None
    if legacy is not None:
        return legacy['directory'], _model_label(legacy['model']), True
    return fallback_dir, fallback_model, False


def _token_size(tokens):
    """The context size a compaction's own row never carries directly: the sum of the last
    assistant message's own token fields (input, both cache directions, output, reasoning) —
    what the verifier's independent count used (design contract, "Compaction sizes": "on OpenCode
    what its compaction row records"); `None` when no assistant message with a usable `tokens`
    field preceded it."""
    if not isinstance(tokens, dict):
        return None
    cache = tokens.get('cache') if isinstance(tokens.get('cache'), dict) else {}
    parts = (tokens.get('input'), cache.get('read'), cache.get('write'), tokens.get('output'), tokens.get('reasoning'))
    if any(not isinstance(part, (int, float)) for part in parts):
        return None
    return sum(parts)


def read_session(entry, cursor, env=None, deadline=None, handle=None):
    """`deadline` is accepted for interface parity with the other two readers (task item 7) but
    never acted on: every query here is one indexed read over this one session's own rows, cheap
    even for the largest session on this machine (module docstring above), so there is nothing
    in this function worth stopping early. `handle`, the one connection `open_handle` gives a
    whole import run (task item 9), is reused instead of opening a fresh one per session."""
    cursor = dict(cursor) if isinstance(cursor, dict) else {}
    v1_seen = set(cursor.get('v1_seen') or [])
    v2_seq = cursor.get('v2_seq', -1)
    conn = handle if handle is not None else _connect_ro(Path(entry.path))
    owns_conn = handle is None
    try:
        working_dir, model, viewed = _session_meta_row(conn, entry.session_id, entry.working_dir, entry.model)
        templates = _command_templates(working_dir, env)
        rows, max_seq = _merged_rows(conn, entry.session_id, v1_seen, v2_seq)

        messages, turns, compactions, findings = [], [], [], []
        current = None
        new_v1_seen = set(v1_seen)
        last_assistant_tokens = None
        last_assistant_model = None

        for at, typ, mid, data, parts, is_new in rows:
            if parts is not None and is_new:
                new_v1_seen.add(mid)
            if typ == 'user':
                if current is not None:
                    turns.append(Turn(current['id'], current['started_at'], current['ended_at'], current['final_answer'],
                                      current['files'], current['commands'],
                                      checkpoint.valid_handoff(current.get('checkpoint_text'))))
                current = {'id': mid, 'started_at': at, 'ended_at': at, 'final_answer': None, 'files': [], 'commands': []}
                if is_new:
                    raw_text = data.get('text')
                    text = raw_text if isinstance(raw_text, str) else ''
                    if 'text' not in data or not isinstance(raw_text, str):
                        # Milestone review 2 (2026-12-09), finding 2b: a user record whose own
                        # `text` field has moved (a schema change renaming or relocating it,
                        # never read here) still becomes a stored message -- empty, with no
                        # finding at all before this. Milestone review 3 (2026-12-09), finding
                        # 3: firing whenever the COMPUTED text merely came out empty also caught
                        # a record whose `text` key is genuinely present and blank (real data: 4
                        # of the maintainer's own 1061 real v2 user records, months old, not a
                        # format change) -- so the key's own ABSENCE, or a value that is not a
                        # string at all, is the actual signal something moved; a present, blank
                        # string stays silent. The health check (`slices._recent_lost_findings`)
                        # counts this kind unconditionally, the same as `unfamiliar-record-type`.
                        findings.append(finding(entry.path, 'empty-message', f'session {entry.session_id} message {mid}'))
                    marked = 'injected' if _is_command_expansion(text, templates) else None
                    messages.append(Message(mid, mid, at, text, marked, None))
            elif typ == 'assistant':
                if current is None:
                    current = {'id': mid, 'started_at': at, 'ended_at': at, 'final_answer': None, 'files': [], 'commands': []}
                text = _text_of(data.get('content'))
                if text:
                    current['final_answer'] = text
                    if checkpoint.has_open_delimiter(text):
                        # The block may sit in an earlier message than the turn's last one.
                        current['checkpoint_text'] = text
                current['ended_at'] = at
                files, commands, child_sessions = _tool_activity(data.get('content'))
                current['files'].extend(files)
                current['commands'].extend(commands)
                if parts is not None:
                    current['files'].extend(_patch_files(parts))
                for child_id in child_sessions:
                    child_files, child_commands = _child_activity(conn, child_id)
                    current['files'].extend(child_files)
                    current['commands'].extend(child_commands)
                if isinstance(data.get('tokens'), dict) and not data.get('error'):
                    last_assistant_tokens = data['tokens']
                    last_assistant_model = data.get('model') if isinstance(data.get('model'), dict) else None
            elif typ == 'compaction' and is_new:
                size = _token_size(last_assistant_tokens)
                compactions.append(Compaction(at, data.get('reason'), size, None,
                                              _model_label(last_assistant_model) or model, None))
            if parts is not None and is_new:
                for part in parts:
                    if isinstance(part, dict) and part.get('type') == 'compaction':
                        size = _token_size(last_assistant_tokens)
                        compactions.append(Compaction(at, 'auto' if part.get('auto') else 'manual', size, None,
                                                      _model_label(last_assistant_model) or model, None))
        if current is not None:
            turns.append(Turn(current['id'], current['started_at'], current['ended_at'], current['final_answer'],
                              current['files'], current['commands'],
                              checkpoint.valid_handoff(current.get('checkpoint_text'))))

        new_cursor = {'v1_seen': sorted(new_v1_seen), 'v2_seq': max_seq,
                      'cwd': working_dir, 'model': model, 'front_end': 'tui' if viewed else None,
                      # M3: this session's own live occupancy as of the last assistant message
                      # this call saw -- read opportunistically by `importer.py`, the same way it
                      # already reads `last_context_tokens` from Codex's own cursor; `None` when
                      # no assistant message with a usable `tokens` field has been seen yet.
                      'last_context_tokens': _token_size(last_assistant_tokens)}
        return ScanResult(new_cursor, messages, turns, compactions, findings)
    finally:
        if owns_conn:
            conn.close()


def session_meta(cursor):
    """Working directory, model and front end this scan observed, for `store.upsert_session`."""
    if not isinstance(cursor, dict):
        return None, None, None
    return cursor.get('cwd'), cursor.get('model'), cursor.get('front_end')


def turn_activity(path, session_id, env=None):
    """Files changed and commands run per turn of one session, a subagent's own folded in.

    Not part of the published reader interface (`reader.py`'s `Turn` has no field for it yet,
    and neither does `store.py`'s `turns` table): the importer does not call this today. Returns
    `{turn_id: {"files": [...], "commands": [...]}}` in first-seen order, ready for the day
    `Turn` carries these two fields.
    """
    conn = _connect_ro(Path(path))
    try:
        rows, _max_seq = _merged_rows(conn, session_id, set(), -1)
        activity = {}
        current_turn = None
        for at, typ, mid, data, parts, _is_new in rows:
            if typ == 'user':
                current_turn = mid
                activity.setdefault(current_turn, {'files': [], 'commands': []})
            elif typ == 'assistant' and current_turn is not None:
                bucket = activity.setdefault(current_turn, {'files': [], 'commands': []})
                files, commands, child_sessions = _tool_activity(data.get('content'))
                bucket['files'].extend(files)
                bucket['commands'].extend(commands)
                if parts is not None:
                    bucket['files'].extend(_patch_files(parts))
                for child_id in child_sessions:
                    child_files, child_commands = _child_activity(conn, child_id)
                    bucket['files'].extend(child_files)
                    bucket['commands'].extend(child_commands)
        return activity
    finally:
        conn.close()


def _child_activity(conn, child_session_id):
    files, commands = [], []
    for mid, typ, seq, at, data in _v2_rows(conn, child_session_id):
        if typ == 'assistant':
            f, c, _grandchildren = _tool_activity(data.get('content'))
            files.extend(f)
            commands.extend(c)
    return files, commands


def read_prompt_history(env=None):
    env = os.environ if env is None else env
    path = _state_dir(env) / 'prompt-history.jsonl'
    try:
        _check_owned_file(path)
    except FileNotFoundError:
        return
    except OSError as error:
        raise ReaderError(str(error)) from error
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
            if 'input' in item:
                text = item.get('input')
            else:
                text = item.get('text')
            if not isinstance(text, str) or not text:
                continue
            # OpenCode's history carries no session, time or explicit draft/sent flag (NOTES.txt):
            # a cleared draft reads exactly like a sent prompt, so `is_draft` stays unestablished.
            yield PromptEntry(CLIENT, None, None, text, False, False)
