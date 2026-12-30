"""The per-project SQLite store and the store-root catalog of client files."""
from contextlib import ExitStack, closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import urllib.parse

from . import match, paths


PROJECT_SCHEMA = """
PRAGMA journal_mode=WAL;
-- `last_context_tokens` is this session's own live occupancy, as of the most recent read -- a
-- reader's own cursor carries it opportunistically (Codex and OpenCode already tracked it for
-- their own compaction records; Claude's `session_scan.py` now does too). Recorded as general
-- session metadata; nothing in this version reads it back (the retired milestone M3 automatic
-- checkpoint request was its only reader -- docs/briefs/2026-12-17-retire-automatic-checkpoint.md).
-- `name` (M4, "First deliverable": `recall resume NAME`) is the operator's OWN name for the
-- session, never a title the client generates on its own -- Claude Code's `custom-title` record
-- only (`claude_reader.session_name`); Codex's session index carries a generated name that a
-- rename also writes over, with nothing in its own file distinguishing the two (native probes,
-- "Is the thread name in session_index.jsonl set only by the operator's rename: OBSERVED, no"),
-- so Codex sessions are never named here at all, and OpenCode has no name concept established
-- either. NULL by default; filled in only when a reader's own `session_name` finds one.
CREATE TABLE IF NOT EXISTS sessions(
    client TEXT NOT NULL, session_id TEXT NOT NULL, working_dir TEXT, front_end TEXT, model TEXT,
    first_at REAL, last_at REAL, last_context_tokens INTEGER, last_context_window INTEGER,
    name TEXT,
    PRIMARY KEY(client, session_id));
CREATE TABLE IF NOT EXISTS turns(
    client TEXT NOT NULL, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
    started_at REAL, ended_at REAL, final_answer TEXT, files_json TEXT, commands_json TEXT,
    PRIMARY KEY(client, session_id, turn_id));
CREATE TABLE IF NOT EXISTS messages(
    client TEXT NOT NULL, session_id TEXT NOT NULL, msg_id TEXT NOT NULL, turn_id TEXT,
    at REAL, text TEXT NOT NULL, origin TEXT NOT NULL, origin_rule TEXT NOT NULL,
    reference TEXT, state TEXT, reconciled_to TEXT, incomplete INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(client, session_id, msg_id));
CREATE UNIQUE INDEX IF NOT EXISTS messages_reference_idx ON messages(reference) WHERE reference IS NOT NULL;
CREATE TABLE IF NOT EXISTS compactions(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, trigger_kind TEXT,
    pre_tokens INTEGER, post_tokens INTEGER, model TEXT, window_size INTEGER);
-- A reader that re-reads a whole file on every call (Codex) re-emits every compaction record
-- it still holds; the index below makes a second sighting of the same recorded compaction a
-- no-op instead of a duplicate row. Keyed on (client, session_id, at) only, never on pre/post
-- tokens: SQL treats NULL as distinct from NULL, so a compaction first seen with its post size
-- still unknown (NULL) would otherwise insert a fresh row every time the file grows and that
-- size becomes known, instead of filling the one row in (store.insert_compaction's upsert).
CREATE UNIQUE INDEX IF NOT EXISTS compactions_idx ON compactions(client, session_id, at);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
    text, locator UNINDEXED, client UNINDEXED, session_id UNINDEXED, at UNINDEXED,
    origin UNINDEXED, is_operator UNINDEXED, reference UNINDEXED);
-- One row per hand-off `shared/memory/checkpoint.py` extracted from a turn's own final answer
-- (written through `ai-new`, never asked for automatically --
-- docs/briefs/2026-12-17-retire-automatic-checkpoint.md). `turn_id` is the dedup key (a reader
-- that re-emits an already-seen turn, or a turn whose final answer this call only now
-- completed, must not duplicate the one checkpoint that turn's own answer carries);
-- `context_tokens` is this session's own live occupancy at write time, carried through so a
-- later reader never has to re-read a client file to find it again.
-- `turn_id` defaults to '' rather than staying NULL for a checkpoint this module itself always
-- supplies one for (`importer.py`'s own call never omits it): SQLite's UPSERT target must name a
-- real UNIQUE/PRIMARY KEY constraint, and a UNIQUE index still lets any number of NULLs through
-- unconflicted, which would have silently let a second checkpoint for the same turn duplicate.
CREATE TABLE IF NOT EXISTS checkpoints(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, text TEXT, state TEXT,
    turn_id TEXT NOT NULL, context_tokens INTEGER, missing_fields_json TEXT,
    UNIQUE(client, session_id, turn_id));
-- D13 (native, round 2): one row per delivery of the after-compaction text. On a client with no
-- hook after a compaction at all (none of the three, today) and on OpenCode specifically -- the
-- client itself stores the `context` hook's own text nowhere -- this row and the plugin's own
-- log are the only evidence the text was ever produced.
CREATE TABLE IF NOT EXISTS after_compaction_deliveries(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, bytes INTEGER, compaction_at REAL);
-- Task item 7: present for a session whose most recent read of its own file stopped at a
-- reader's own `deadline` before reaching the end of what was newly available (a hook's
-- one-second budget on a large first import); removed once a later read finishes it. The
-- after-compaction text consults this to say the import behind it may still be incomplete.
CREATE TABLE IF NOT EXISTS incomplete_imports(
    client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, PRIMARY KEY(client, session_id));
"""

# Bumped whenever PROJECT_SCHEMA changes an existing table's own shape in a way an OLDER
# installed copy of this module could not simply keep working against unaware -- a column
# removed or retyped, or one a query of that older code could not tolerate being there.
# `CREATE TABLE IF NOT EXISTS` never alters a table that is already there, so opening an older
# store with a newer version of this module left it silently on its old shape until a query
# against the gained column failed with a raw database error (task item 4: a store built by an
# earlier commit hit "table search has no column named reference" on every `import`/`search`).
# `PRAGMA user_version` records which shape a given project database was last written in.
#
# Milestone review 1, finding 4: `sessions.name` (M4, "First deliverable") does NOT bump this.
# A plain, nullable column an older reader never selects by name costs that reader nothing --
# every one of its own fixed-column `INSERT`/`SELECT` lists simply ignores it -- so there is no
# reason to make an installed OLDER copy of this module refuse a store this version has already
# touched, which a version bump would (the older code's own `mismatch = version !=
# LAYOUT_VERSION` check has no way to know an additive, backward-compatible column from a
# genuinely incompatible shape change; it refuses both alike, and the plan's own rollback for
# this deliverable -- "the stored names are additive" -- depends on NOT needing a rebuild to
# revert). `_ensure_sessions_name_column` below adds it in place, under the same lock technique
# this function already uses for the v2->v3 migration, independent of `LAYOUT_VERSION` entirely.
LAYOUT_VERSION = 3

_PROJECT_TABLES = ('sessions', 'turns', 'messages', 'compactions', 'search', 'checkpoints',
                   'after_compaction_deliveries')


class LayoutMismatch(ValueError):
    """Raised by `open_project_db` for a store from a layout version this module has no additive
    migration for, and the caller did not ask for a rebuild; a `ValueError` so the CLI's existing
    top-level catch already turns it into the one-line refusal the design contract asks for."""


def _execute_schema(conn, schema):
    """Runs `schema`'s own statements one at a time via `execute`, never `executescript`:
    `executescript` issues an implicit COMMIT the instant the connection is already mid-
    transaction, regardless of `isolation_level` (verified: a connection opened with
    `isolation_level=None`, after its own explicit `BEGIN IMMEDIATE`, still has `executescript`
    commit that transaction before running), which would silently release a caller's own write
    lock partway through `open_project_db`'s rebuild branch below. Comment lines (`-- ...`) are
    stripped first; every remaining statement is its own `;`-terminated line and none of
    `PROJECT_SCHEMA`'s statements contain a semicolon of their own."""
    body = '\n'.join(line for line in schema.splitlines() if not line.strip().startswith('--'))
    for statement in body.split(';'):
        statement = statement.strip()
        if statement:
            conn.execute(statement)


def _migrate_v2_to_v3(conn):
    """In place, before the mismatch check, so opening a v2 store under the new code never
    raises and never needs `--rebuild` (milestone review of M3, finding B2: all four real
    project stores on this machine were still at v2 when M3 bumped `LAYOUT_VERSION` to 3, and
    the old refuse-unless-rebuilt path would have stopped every one of them, dropping their
    `after_compaction_deliveries` rows along the way since no client file can re-derive those).

    Additive only, never drops or rewrites an existing value:
    - `sessions` gains `last_context_tokens`/`last_context_window` (`ALTER TABLE ... ADD COLUMN`,
      which SQLite fills with NULL for every existing row -- exactly "not yet observed", the same
      meaning `session_live_occupancy` already gives a session this module has no reading for).
    - `checkpoints` gains `turn_id` (NOT NULL in the v3 shape, naming no column in v2 at all),
      `context_tokens` and `missing_fields_json`, plus the `UNIQUE(client, session_id, turn_id)`
      constraint the v3 shape adds. SQLite cannot add a NOT NULL column with no default to a
      table that may already hold rows, or add a UNIQUE constraint to an existing table, so the
      table is recreated under the v3 shape and every v2 row is copied across with a synthetic
      `'legacy-' || rowid` turn_id -- unique by construction, since `rowid` already is -- and
      `context_tokens`/`missing_fields_json` left NULL (truthfully: the v2 shape never recorded
      either). No v2 `checkpoints` row is dropped.
    - `checkpoint_requests` did not exist at v2 at all; created fresh, empty, by this migration
      -- there was nothing to preserve for a table that recorded nothing before this version.
      (The table itself was retired by docs/briefs/2026-12-17-retire-automatic-checkpoint.md;
      `_drop_checkpoint_requests_table`, called right after this migration returns, drops it
      again before `open_project_db` hands the connection back.)
    """
    session_cols = {row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
    if 'last_context_tokens' not in session_cols:
        conn.execute('ALTER TABLE sessions ADD COLUMN last_context_tokens INTEGER')
    if 'last_context_window' not in session_cols:
        conn.execute('ALTER TABLE sessions ADD COLUMN last_context_window INTEGER')
    checkpoint_cols = {row[1] for row in conn.execute('PRAGMA table_info(checkpoints)')}
    if 'turn_id' not in checkpoint_cols:
        conn.execute('ALTER TABLE checkpoints RENAME TO checkpoints_v2_migrate')
        conn.execute("""
            CREATE TABLE checkpoints(
                client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, text TEXT, state TEXT,
                turn_id TEXT NOT NULL, context_tokens INTEGER, missing_fields_json TEXT,
                UNIQUE(client, session_id, turn_id))
        """)
        conn.execute("""
            INSERT INTO checkpoints(client, session_id, at, text, state, turn_id, context_tokens, missing_fields_json)
            SELECT client, session_id, at, text, state, 'legacy-' || rowid, NULL, NULL
            FROM checkpoints_v2_migrate
        """)
        conn.execute('DROP TABLE checkpoints_v2_migrate')
    conn.execute("""
        CREATE TABLE IF NOT EXISTS checkpoint_requests(
            client TEXT NOT NULL, session_id TEXT NOT NULL, at REAL, context_tokens INTEGER,
            threshold INTEGER, window_size INTEGER, source TEXT, answered_at REAL)
    """)


def _ensure_sessions_name_column(conn):
    """Additive, idempotent, and deliberately NOT tied to `LAYOUT_VERSION` (milestone review 1,
    finding 4): `sessions` gains `name`, the operator's own name for a session (`recall resume
    NAME`). `ALTER TABLE ... ADD COLUMN` fills every existing row with `NULL` -- "not yet
    observed", the same meaning `last_context_tokens`/`last_context_window` already carry for a
    session no reader has filled in yet. No existing row's own data is dropped or rewritten.

    Called on every `open_project_db`, not only during a version-mismatch migration, since there
    is no version bump to gate it on any more. The cheap column-existence read happens TWICE --
    once here, uncontended, before any lock is taken (the common case: the column is already
    there, costing one extra `PRAGMA` per open and nothing else), and once again after
    `BEGIN IMMEDIATE` actually acquires the write lock, in case a concurrent opener's own call
    already added it while this one was waiting -- the same double-checked-locking shape
    `open_project_db`'s own v2->v3 migration already uses `BEGIN IMMEDIATE` for, so concurrent
    first opens of the same store never race the `ALTER TABLE` itself."""
    session_cols = {row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
    if 'name' in session_cols:
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        session_cols = {row[1] for row in conn.execute('PRAGMA table_info(sessions)')}
        if 'name' not in session_cols:
            conn.execute('ALTER TABLE sessions ADD COLUMN name TEXT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    else:
        conn.execute('COMMIT')


def _drop_checkpoint_requests_table(conn):
    """Idempotent, and deliberately NOT tied to `LAYOUT_VERSION`, the same as
    `_ensure_sessions_name_column` just above -- the retired milestone M3 automatic checkpoint
    request (docs/briefs/2026-12-17-retire-automatic-checkpoint.md) is the only thing that ever
    wrote `checkpoint_requests`; dropping it here, in place, rather than bumping the layout
    version, is what lets an OLDER installed copy of this module -- one that still runs
    `CREATE TABLE IF NOT EXISTS checkpoint_requests(...)` as part of `PROJECT_SCHEMA` -- keep
    opening the exact same store this version just touched: it simply recreates the table empty
    again on its own next open, and this function drops it again the next time a current copy
    opens it. No stored row is anything but request bookkeeping (the brief's own assumption), and
    nothing else in this version reads or restores one.

    Called on every `open_project_db` of an existing store, not only right after a v2->v3
    migration -- a store already at `LAYOUT_VERSION` from before this change still carries the
    table until its first open under this version. The cheap existence check happens twice, once
    uncontended before any lock, and once again after `BEGIN IMMEDIATE` actually takes the write
    lock, in case a concurrent opener's own call already dropped it while this one was waiting --
    the same double-checked-locking shape `_ensure_sessions_name_column` already uses."""
    if not _table_exists(conn, 'checkpoint_requests'):
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        if _table_exists(conn, 'checkpoint_requests'):
            conn.execute('DROP TABLE checkpoint_requests')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    else:
        conn.execute('COMMIT')


CATALOG_SCHEMA = """
PRAGMA journal_mode=WAL;
-- `own_belongs` (review finding 1): the last time `importer._belongs` reached a DEFINITE
-- answer for this exact (client, path, session_id, project_root) row -- 1 when a live
-- resolution of the session's own working directory actually named this project, 0 when it
-- named a different one, NULL when it has never been decided either way (including every row
-- written before this column existed, by a plain `ALTER TABLE ... ADD COLUMN`, which SQLite
-- fills with NULL). Never set to 1 merely because `status` happened to be 'complete' or
-- 'partial': both of those are written just as readily for a session that only TOUCHED one of
-- this project's files from an unrelated working directory (`belongs = bool(own_belongs or
-- turns)`), or, since task A4, for a session that does not belong at all whose read was cut
-- short -- neither is evidence that the directory itself ever belonged here.
CREATE TABLE IF NOT EXISTS files(
    client TEXT NOT NULL, path TEXT NOT NULL, session_id TEXT NOT NULL, project_root TEXT NOT NULL,
    kind TEXT NOT NULL, inode INTEGER, size INTEGER, cursor TEXT, status TEXT, last_scanned_at REAL,
    working_dir TEXT, own_belongs INTEGER,
    PRIMARY KEY(client, path, session_id, project_root));
CREATE TABLE IF NOT EXISTS codex_checkpoint_replays(
    project_root TEXT NOT NULL, session_id TEXT NOT NULL, path TEXT NOT NULL,
    version INTEGER NOT NULL, inode INTEGER NOT NULL, size INTEGER NOT NULL,
    position INTEGER NOT NULL, cursor TEXT NOT NULL, complete INTEGER NOT NULL,
    PRIMARY KEY(project_root, session_id, path));
CREATE TABLE IF NOT EXISTS findings(
    client TEXT, path TEXT, kind TEXT, detail TEXT, at REAL);
CREATE TABLE IF NOT EXISTS prompt_history_seen(
    client TEXT NOT NULL, key TEXT NOT NULL, project_root TEXT NOT NULL,
    PRIMARY KEY(client, key, project_root));
CREATE TABLE IF NOT EXISTS agy_loose_matches(
    project_root TEXT NOT NULL, session_id TEXT NOT NULL, msg_id TEXT NOT NULL,
    matched_at REAL,
    PRIMARY KEY(project_root, session_id, msg_id));
CREATE TABLE IF NOT EXISTS agy_bound_matches(
    project_root TEXT NOT NULL, session_id TEXT NOT NULL, msg_id TEXT NOT NULL,
    reference TEXT NOT NULL,
    PRIMARY KEY(project_root, session_id, msg_id));
CREATE TABLE IF NOT EXISTS known_workspaces(
    session_id TEXT NOT NULL, workspace_path TEXT NOT NULL, project_root TEXT NOT NULL,
    is_worktree INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(session_id, workspace_path));
CREATE TABLE IF NOT EXISTS known_worktree_turns(
    client TEXT NOT NULL, session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
    workspace_path TEXT NOT NULL, project_root TEXT NOT NULL,
    PRIMARY KEY(client, session_id, turn_id, workspace_path));
CREATE TABLE IF NOT EXISTS projects(
    root TEXT PRIMARY KEY, db_path TEXT NOT NULL, activated_at REAL, common_dir TEXT, common_dir_ino INTEGER);
CREATE TABLE IF NOT EXISTS pending_retirements(
    old_root TEXT PRIMARY KEY, retired_root TEXT NOT NULL,
    old_db_path TEXT NOT NULL, retired_db_path TEXT NOT NULL, activated_at REAL,
    common_dir TEXT, common_dir_ino INTEGER);
CREATE TABLE IF NOT EXISTS adoptions(
    project_root TEXT NOT NULL, client TEXT NOT NULL, session_id TEXT NOT NULL,
    from_client TEXT NOT NULL, from_session_id TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY(client, session_id));
"""


def _sanitize_text(text):
    """Task A2: a lone UTF-16 surrogate escape (`\\ud83d`, what a client's own JSON encoder
    emits for a cut UTF-16 pair -- a real assistant message, reproduced by the review's e7)
    makes Python's `sqlite3` module raise `UnicodeEncodeError: 'utf-8' codec can't encode
    character ... surrogates not allowed` the moment this text is bound to a TEXT column, since a
    lone surrogate is a legal Python `str` character but not a well-formed Unicode scalar value
    and so has no UTF-8 encoding at all. Replacing just that one character with the official
    Unicode replacement character (U+FFFD) before the bind, rather than catching the write
    failure after the fact, keeps the row's own text valid, storable and FTS5-searchable AROUND
    the substitution (docs/memory.md documents this as the defined, deterministic way such text
    is stored) -- the general fix the review asks for, not a special case for this one escape:
    any lone surrogate, anywhere in the text, is replaced the same way. The common case (no
    surrogate at all) costs one cheap `encode` call that succeeds and changes nothing; only text
    that would otherwise fail to store pays for the slower, exact per-character rebuild."""
    if text is None:
        return text
    try:
        text.encode('utf-8')
        return text
    except UnicodeEncodeError:
        return ''.join('�' if 0xD800 <= ord(char) <= 0xDFFF else char for char in text)


def _busy_connect(path):
    paths.ensure_private_dir(path.parent)
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout=10000')
    paths.ensure_private_file_mode(path) if path.exists() else None
    return conn


def _table_exists(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name=?", (name,)).fetchone() is not None


def _read_reconciliation_states(conn):
    """Best-effort snapshot, keyed by the message's own identity `(client, session_id, msg_id)`
    -- never by `reference` alone -- of everything a rebuild must restore for a message that was
    `operator` before it (task item 4: a rebuild "keeps the reconciliation states it can read";
    non-blocking finding of the milestone review: a client with a bounded, rotating prompt
    history -- OpenCode keeps at most 50 entries -- can have evicted the one entry that matched
    this message long before a `--rebuild` re-derives everything from the client files alone,
    with no durable record of that entry left anywhere; re-deriving from scratch could then
    reclassify the message as something other than `operator` and never even attempt to reuse
    its own stable reference). Keying by identity rather than by reference is what lets this be
    restored even when the fresh re-derive's own reference for this same message differs or is
    altogether absent (`NULL`, for a message no longer classified `operator` at all) -- a
    reference-keyed join could never find the row to fix in that case. `{}` when the table is
    missing or too different in shape even for this one query."""
    try:
        rows = conn.execute(
            "SELECT client, session_id, msg_id, reference, state, reconciled_to, origin, origin_rule "
            "FROM messages WHERE reference IS NOT NULL").fetchall()
    except sqlite3.Error:
        return {}
    return {(row[0], row[1], row[2]): (row[3], row[4], row[5], row[6], row[7]) for row in rows}


# Review finding 3: `turns`, `compactions` and `checkpoints` hold data no client file can ever
# reproduce once that session's own file is gone (a turn's final answer, files and commands; a
# compaction's own sizes; a checkpoint's own hand-off text) -- a rebuild dropping and re-
# deriving these tables the same way it does `messages` loses them outright, since nothing in
# `_history_only_sessions` (messages only) or any reader recreates a turn, a compaction or a
# checkpoint from a file that no longer exists. `after_compaction_deliveries` is strictly WORSE:
# the importer never writes it at all (only `shared/scripts/session_recall.py`'s own hook
# entries do, outside any import), so EVERY rebuild emptied it, session file present or not.
# These tables are snapshotted here and restored by `apply_preserved_store_only_records` after
# the fresh pass -- the exact same preserve/restore shape `_read_reconciliation_states`/
# `apply_preserved_reconciliation` already use for `messages`, kept as a separate pair originally
# because these tables have no reconciliation state of their own to merge: either a fresh row
# already exists for its own identity (trusted fully, the row is left alone) or it does not (the
# preserved row is reinserted verbatim).
#
# Milestone review 4, finding 1 (review's own `rev/f12.py`): `_read_reconciliation_states`/
# `apply_preserved_reconciliation` only ever UPDATE a `messages` row the fresh pass (or the
# history-only path) already reproduced, by identity or by a still-resolving reference -- never
# INSERT one for a message neither reproduces at all, which is exactly what happens for a
# touch-only session's own message once its file is gone (its history-only entries resolve to
# the OTHER project, never this one). That dropped the message row, its `search` row, its
# reference and any reconciliation -- the same A3 data loss `turns`/`compactions`/`checkpoints`
# were fixed against, just one table later. `messages` now joins this tuple too: a row neither
# the fresh pass nor `apply_preserved_reconciliation` (which always runs first; see
# `importer.import_project`) reproduced, under its own identity OR its own reference, is
# reinserted verbatim here, together with its own `search` row, for ANY origin -- not only an
# operator message -- removing the exception this used to need.
#
# `checkpoint_requests` used to sit in this tuple too, for the same "the importer never writes
# it" reason; it was dropped from the schema entirely
# (docs/briefs/2026-12-17-retire-automatic-checkpoint.md retired the table its own automatic
# checkpoint request bookkept), so there is nothing left to preserve or restore for it.
_STORE_ONLY_TABLES = ('turns', 'compactions', 'checkpoints', 'after_compaction_deliveries', 'messages')


def _read_store_only_records(conn):
    """`{table_name: [row_dict, ...]}` for every row of `_STORE_ONLY_TABLES`, read before a
    rebuild drops them. `{}` for a table missing or too different in shape even for `SELECT *`."""
    preserved = {}
    for table in _STORE_ONLY_TABLES:
        try:
            rows = conn.execute(f'SELECT * FROM {table}').fetchall()
        except sqlite3.Error:
            continue
        if rows:
            preserved[table] = [dict(row) for row in rows]
    return preserved


def _session_moved_away(catalog_conn, client, session_id, project_root, since):
    """Milestone review 3, finding 1 (a regression in milestone review 2's own finding-4 fix,
    reproduced by the review's own `rev/f9.py`): `own_belongs=0` ALONE is not evidence that a
    session moved away -- it is also the normal, PERMANENT value for a session run from a
    parent or meta-repository that only ever belongs here by TOUCHING one of this project's
    files (`belongs = bool(effective_own_belongs or turns)`, `turns` already filtered to the
    ones that touch, in `importer._import_entry_body`), which the round-2 fix wrongly treated the
    same as review round 2's own finding-4 scenario (a subdirectory that became its own git
    repository, so a session that once belonged here now belongs nowhere here at all). The two
    are told apart by `status`, already computed by the exact same rule: a touch-only session
    is `belongs=True` (via touches) and so reads `status='complete'` even with `own_belongs=0`;
    a genuinely moved session is `belongs=False` (own_belongs False AND no touches at all) and
    so reads `status='unrelated'`. Requiring `status='unrelated'` is what keeps a touch-only
    meta-repository session's own record intact once its file is gone (the catalog row for it
    then simply stops being updated at all, own_belongs and status both frozen at their last
    genuine 'complete' reading, and this check never matches it).

    `since` (`import_project`'s own wall-clock time, read at ITS start, before this rebuild's
    fresh pass ran) additionally requires `last_scanned_at` to be from THIS SAME rebuild, not a
    stale reading from an earlier one: "whether THIS rebuild's own fresh pass actually read the
    file and found it neither belongs to this project nor touches it" (review's own wording),
    never a catalog row this run never touched at all because the file is simply gone -- the
    exact case this whole function must NOT treat as a move."""
    row = catalog_conn.execute(
        'SELECT 1 FROM files WHERE client=? AND session_id=? AND project_root=? AND own_belongs=0 '
        "AND status='unrelated' AND last_scanned_at>=?",
        (client, session_id, str(project_root), since)).fetchone()
    return row is not None


# Milestone review 5, finding 1 (review's own `rev/f13.py`): the restore used to apply to EVERY
# session not excluded by `_session_moved_away`, including one whose file this rebuild's own
# fresh pass just read -- so a stale row an older reader wrote (a message under a retired id
# scheme, a record a reader fix now correctly excludes) never went away, surviving every later
# `--rebuild` forever, short of `recall forget`. These are the tables the importer itself ever
# writes (`after_compaction_deliveries` is not: only a hook or the OpenCode plugin writes it, so
# nothing fresh ever competes with its own preserved row, read or not -- it stays unconditional,
# exactly as review finding 3 first set it up).
# When the file WAS read this round, the fresh pass had a full, current opportunity to re-derive
# every record of this session's own; `--rebuild`'s own contract ("drops and re-derives every
# record", docs/memory.md) means trusting that pass completely, not patching its gaps from a
# stale copy. Only when the file is genuinely unreachable this round -- gone, or a linked
# worktree keeping it from resolving -- is the preserved row still the only copy, and restored.
_READER_WRITABLE_STORE_ONLY_TABLES = ('turns', 'compactions', 'checkpoints', 'messages')


def _session_fully_read_this_rebuild(catalog_conn, client, session_id, project_root, since):
    """Milestone review 6, finding 1 (review's own `rev/f14.py`): a Codex session can span
    several rollout files under one session id (a resumed thread, chained by the client's own
    `history_base` -- 55 of 4,499 live threads on the review's own machine). The round-5 gate
    ("was the session's file read this round") checked ANY one `files` row for this session and
    trusted the fresh pass completely the moment a SINGLE segment was found -- so when one
    segment's file went missing while another was still read, the fresh pass (which never even
    attempts the gone segment, no matter how many OTHER segments it did read) silently dropped
    that segment's own turns and messages, the same A3 loss finding 1 of review 5 was fixed
    against. Trusting the fresh pass completely therefore requires EVERY known file of the
    session to have been read this round, not merely one: this counts this project's own `files`
    rows for the session two ways, those scanned this rebuild (`last_scanned_at>=since`) against
    the total recorded for it, and only returns True when they are equal and at least one row
    exists at all. When any known file was NOT read this round, the preserved snapshot is
    restored for the whole session: the existing identity/reference checks already in
    `apply_preserved_store_only_records` skip any row the fresh pass DID reproduce for the
    segment(s) it could read, so only the missing segment's own, otherwise unrecoverable rows
    actually get reinserted -- there is no way to tell a turn or a message apart by which
    segment's file produced it (neither table records one), so a session with a missing segment
    keeps that segment's own rows exactly as they last stood, while a segment still read keeps
    getting re-derived fresh every time, same as a single-file session always has."""
    total, read = catalog_conn.execute(
        "SELECT COUNT(*), SUM(CASE WHEN last_scanned_at>=? AND status != 'partial' THEN 1 ELSE 0 END) "
        'FROM files WHERE client=? AND session_id=? AND project_root=?',
        (since, client, session_id, str(project_root))).fetchone()
    return bool(total) and total == read


def _open_project_db_read_only(project_root, env=None):
    db_path = paths.project_db_path(project_root, env=env, ensure=False)
    if not db_path.exists():
        return None
    try:
        return sqlite3.connect(f'file:{urllib.parse.quote(str(db_path), safe="/")}?mode=ro', uri=True, timeout=5)
    except sqlite3.Error:
        return None


def saved_turn_ids(conn, project_root, client, session_id, cache):
    """Ids of a session's turns among the rows a rebuild has set aside; the rows are read once per run."""
    key = ('_saved_turns', str(project_root))
    if key not in cache:
        found = cache[key] = {}
        if _table_exists(conn, '_layout_migration_preserved_extra'):
            for (row_json,) in conn.execute(
                    "SELECT row_json FROM _layout_migration_preserved_extra WHERE table_name='turns'").fetchall():
                row = json.loads(row_json)
                if row.get('turn_id'):
                    found.setdefault((row.get('client'), row.get('session_id')), set()).add(row['turn_id'])
    return cache[key].get((client, session_id), set())


class TurnOwners:
    """The repository that each turn of one session belongs to, for a path the turn names.

    A path can change hands: a linked worktree is removed and another repository takes its place.
    The first import that sees a turn at such a path records who holds it (`known_worktree_turns`),
    and that record decides for the turn from then on. It gives way only to a repository created
    inside the recorded worktree (`git init` in a folder), or when the recorded repository no longer
    exists (deleted, renamed, or folded into the repository around it).

    New records wait in memory for `flush`, which writes them in one transaction.
    """

    def __init__(self, catalog_conn, client, session_id, project_root, project_db=None, path=None,
                 cache=None, env=None):
        self.catalog, self.client, self.session_id = catalog_conn, client, session_id
        self.project_root, self.project_db, self.path, self.env = str(project_root), project_db, path, env
        self.cache = {} if cache is None else cache
        self.usable = bool(catalog_conn is not None and client and session_id
                           and _table_exists(catalog_conn, 'known_worktree_turns'))
        self._records, self._held, self._named, self._new = {}, {}, {}, []

    def live(self, directory):
        """`(repository, is_linked, toplevel)` that hold an existing directory now."""
        key = ('_live', str(directory))
        if key not in self.cache:
            self.cache[key] = (paths.project_worktree_info(str(directory), env=self.env)
                               if os.path.isdir(directory) else (None, False, None))
        return self.cache[key]

    def _rows(self, turn_id):
        if turn_id not in self._records:
            self._records[turn_id] = dict(tuple(row) for row in self.catalog.execute(
                'SELECT workspace_path, project_root FROM known_worktree_turns '
                'WHERE client=? AND session_id=? AND turn_id=?',
                (self.client, self.session_id, turn_id)).fetchall()) if self.usable and turn_id else {}
        return self._records[turn_id]

    def recorded(self, turn_id, path):
        """`(worktree, repository)` on record for the turn at `path`, or at the nearest folder above it."""
        rows = self._rows(turn_id)
        if rows:
            for start in (os.path.normpath(str(path)), os.path.realpath(str(path))):
                for place in (start, *map(str, Path(start).parents)):
                    if place in rows:
                        return place, rows[place]
        return None

    def stands(self, known, live_root, is_linked, toplevel):
        """Whether a record still decides, given who holds the path now."""
        worktree, repository = known
        if live_root is None or live_root == repository:
            return True
        if not self._still_there(repository):
            return False
        top = Path(toplevel or live_root)
        created_inside = not is_linked and Path(os.path.realpath(worktree)) in top.parents
        return not (created_inside and self.live(top.parent)[0] == repository)

    def _still_there(self, repository):
        """Whether an earlier owner still exists: not deleted, renamed or folded into another repository."""
        return os.path.exists(repository) and self.live(repository)[0] in (None, repository)

    def keeps(self, turn_id, directory=None):
        """Whether a record still gives the turn to this project, looking from the session's `directory`
        when that lies in the recorded worktree."""
        inside = {str(directory), *map(str, Path(directory).parents)} if directory else ()
        return any(repository == self.project_root
                   and self.stands((worktree, repository), *self.live(directory if worktree in inside else worktree))
                   for worktree, repository in self._rows(turn_id).items())

    def record(self, turn_id, worktree, repository):
        if not self.usable or not turn_id:
            return
        rows = self._rows(turn_id)
        for place in (os.path.normpath(str(worktree)), os.path.realpath(str(worktree))):
            if place not in rows:
                rows[place] = str(repository)
                self._new.append((self.client, self.session_id, turn_id, place, str(repository)))

    def flush(self):
        rows, self._new = self._new, []
        if not rows:
            return
        alone = not self.catalog.in_transaction
        if alone:
            self.catalog.execute('BEGIN')
        self.catalog.executemany(
            'INSERT OR IGNORE INTO known_worktree_turns(client, session_id, turn_id, workspace_path, project_root) '
            'VALUES(?,?,?,?,?)', rows)
        if alone:
            self.catalog.commit()

    def owner(self, turn_id, directory):
        """The repository that held `directory` when the turn ran there; `None` when nothing tells."""
        live_root, is_linked, toplevel = self.live(directory)
        known = self.recorded(turn_id, directory)
        if known is not None and self.stands(known, live_root, is_linked, toplevel):
            return known[1]
        if known is not None or not self.usable:
            return live_root
        first, named, whole_session = self._named_owners(directory)
        holders = [repository for repository in named if turn_id in self._held_by(repository)]
        # With nobody at the path, two stores that both hold the turn are no evidence of who came first.
        if holders and (live_root is not None or len(holders) == 1 or holders[0] == first):
            self.record(turn_id, directory, holders[0])
            return holders[0]
        if whole_session:
            self.record(turn_id, directory, first)
            return first
        if live_root is None:
            return None
        if is_linked or (toplevel and toplevel != live_root):
            self.record(turn_id, toplevel, live_root)
        return live_root

    def settle_held_turns(self, directory):
        """Decide every turn this project's store holds, while its row still names it as an owner."""
        for turn_id in sorted(self._held_by(self.project_root)):
            self.owner(turn_id, directory)

    def _named_owners(self, directory):
        """What memory written up to 9.20.0 says of `directory`: `(first owner, owners from the earliest,
        whether the first one owns every turn)`.

        It named them for a whole session: the first one of a linked worktree (`known_workspaces`)
        and each project that found the session's own directory to be its own (`files.own_belongs`).
        One of them is the owner of the turns that its store holds. Empty when nobody but the present
        owner is named, or a single one for a path that is gone: every session whose path never
        changed hands, so that no other store is opened for it.

        The first owner of an Antigravity session owned every turn of it. That still holds when it is
        all there is to go by: no turn on record, and none in that owner's store."""
        if directory not in self._named:
            live_root, is_linked, toplevel = self.live(directory)
            known = known_workspace_match(self.catalog, self.session_id, directory)
            first = known[1] if known is not None and known[2] else None
            path = str(self.path)
            named = [(first, True)] if first else []
            named += [(row[0], None) for row in self.catalog.execute(
                'SELECT project_root FROM files WHERE client=? AND path IN (?,?) AND session_id=? '
                'AND own_belongs=1 AND working_dir=? ORDER BY last_scanned_at',
                (self.client, path, path.removesuffix('.zst'), self.session_id, str(directory))).fetchall()]
            if len({live_root, *(repository for repository, _linked in named)} - {None}) < 2:
                named = []
            elif live_root is not None and not is_linked:
                # `git init` in a folder of a named owner is a real move, as it always was.
                around, around_linked, _top = self.live(Path(toplevel or live_root).parent)
                named = [(repository, linked) for repository, linked in named
                         if repository != around or linked not in (None, around_linked)]
            named = list(dict.fromkeys(
                repository for repository, _linked in named if self._still_there(repository)))
            whole_session = (
                self.client == 'agy' and live_root is not None and first in named and first != live_root
                and not self._held_by(first)
                and self.catalog.execute(
                    'SELECT 1 FROM known_worktree_turns WHERE client=? AND session_id=? LIMIT 1',
                    (self.client, self.session_id)).fetchone() is None)
            self._named[directory] = first, named, whole_session
        return self._named[directory]

    def _held_by(self, repository):
        """Ids of this session's turns in a project's store, with those a rebuild has set aside."""
        own = repository == self.project_root and self.project_db is not None
        # Another project's store does not change during a run; this project's own does.
        cache = self._held if own else self.cache
        key = ('_held', repository, self.client, self.session_id)
        if key not in cache:
            conn = self.project_db if own else _open_project_db_read_only(repository, self.env)
            found = set()
            if conn is not None:
                try:
                    found = {row[0] for row in conn.execute(
                        'SELECT turn_id FROM turns WHERE client=? AND session_id=?',
                        (self.client, self.session_id)).fetchall()}
                    found |= saved_turn_ids(conn, repository, self.client, self.session_id,
                                            self.cache if own else {})
                except sqlite3.Error:
                    pass
                finally:
                    if not own:
                        conn.close()
            cache[key] = found
        return cache[key]


def turn_files_touch_project(files, project_root, working_dir=None, touch_cache=None,
                             catalog_conn=None, session_id=None, record_worktrees=False,
                             preserve_removed_worktrees=False, client=None, turn_id=None, env=None,
                             owners=None, only_copy=False):
    """Return whether any path in `files` belongs to `project_root`: by the turn's own record, else live
    or via `known_workspaces`. For an `only_copy`, a saved row whose transcript is gone, the present
    holder of the path is a sign as good as the record."""
    if not files:
        return False
    cache = touch_cache if touch_cache is not None else {}
    if owners is None:
        owners = TurnOwners(catalog_conn, client, session_id, project_root, cache=cache, env=env)
    resolved_root = str(Path(project_root).resolve())
    if resolved_root not in cache:
        cache[resolved_root] = paths.project_worktree_info(resolved_root, env=env)
    cached_root = cache[resolved_root]
    root_owner = cached_root[0] if isinstance(cached_root, tuple) else cached_root
    if root_owner is not None:
        matched = False
        for file_path in files:
            owner, is_linked, toplevel, dir_exists, resolved_str = paths.path_project_root_info(
                file_path, working_dir=working_dir, cache=cache
            )
            known = owners.recorded(turn_id, resolved_str)
            decided = known is not None and (
                not (dir_exists or os.path.exists(known[0])) if only_copy
                else owners.stands(known, owner, is_linked, toplevel))
            if (
                record_worktrees
                and not decided
                and owner is not None
                and toplevel
                and (is_linked or toplevel != owner)
                and catalog_conn is not None
                and session_id
            ):
                record_known_workspace(
                    catalog_conn, session_id, toplevel, owner, is_worktree=is_linked, replace=False
                )
                owners.record(turn_id, toplevel, owner)
            effective_owner = owner
            if decided:
                effective_owner = str(Path(known[1]).resolve())
            elif not dir_exists and catalog_conn is not None and session_id:
                kw = known_workspace_match(catalog_conn, session_id, resolved_str)
                if kw is not None and not os.path.exists(kw[0]):
                    known_root = str(Path(kw[1]).resolve())
                    if (client and turn_id and turn_id in owners._held_by(known_root)) or (
                            preserve_removed_worktrees and (owner is None or known_root == root_owner)):
                        effective_owner = known_root
                        if record_worktrees:
                            owners.record(turn_id, kw[0], known_root)
            if effective_owner == root_owner:
                matched = True
        return matched
    prefix = resolved_root + os.sep
    base = Path(working_dir) if working_dir else None
    for file_path in files:
        path = Path(file_path)
        try:
            resolved = str((base / path).resolve()) if (not path.is_absolute() and base is not None) else str(path.resolve())
        except OSError:
            resolved = str(path)
        if resolved == prefix[:-1] or resolved.startswith(prefix):
            return True
    return False


def _preserved_turn_touches_project(files_json, project_root, working_dir=None, touch_cache=None,
                                    catalog_conn=None, session_id=None, client=None, turn_id=None, env=None):
    """Return whether a preserved turn's `files_json` edits any file owned by `project_root`."""
    try:
        files = json.loads(files_json) if files_json else ()
    except (TypeError, ValueError):
        return False
    return turn_files_touch_project(
        files,
        project_root,
        working_dir=working_dir,
        touch_cache=touch_cache,
        catalog_conn=catalog_conn,
        session_id=session_id,
        preserve_removed_worktrees=True,
        client=client,
        turn_id=turn_id,
        env=env,
        only_copy=True,
    )


def apply_preserved_store_only_records(conn, catalog_conn, project_root, since,
                                       moved_sessions=None, external_ref_holders=None,
                                       touch_cache=None, env=None):
    """Reinserts, from the side table `_read_store_only_records` populated before the rebuild's
    own `DROP TABLE`, a row of `turns`/`compactions`/`checkpoints`/`messages` ONLY for a session
    not EVERY one of whose known files this rebuild's own fresh pass read
    (`_session_fully_read_this_rebuild` false -- any known file is gone, or a linked worktree
    keeps it from resolving; milestone review 6, finding 1, a multi-segment Codex session): when
    it read EVERY known file, the fresh pass had a full, current chance to re-derive that
    session's own record of every one of those four kinds, and is trusted completely, never
    patched from a preserved row a reader fix might have made stale (milestone review 5, finding
    1). The existing identity/reference checks below still apply row by row, so when only SOME
    of a session's segments were read, a row either table already reproduced for a read segment
    is left alone and only a row neither reproduces -- a now-unreadable segment's own -- is
    reinserted verbatim. Every row of `after_compaction_deliveries` is still restored
    unconditionally, whether or not any file was read (the importer never writes it, rebuild or
    not, so nothing fresh ever competes with the preserved one) -- UNLESS `_session_moved_away`
    says this rebuild's own fresh pass actually read this exact session's file and found it
    belongs to a different, still-existing project now, in which case nothing of its is restored
    into this one at all, for any of the five kinds. Must run AFTER
    `apply_preserved_reconciliation` (see `importer.import_project`), whose own identity/reference
    lookups this function's own `messages` branch relies on to decide whether a row was already
    handled by it. `since` is threaded straight through to `_session_moved_away` and
    `_session_fully_read_this_rebuild`. A no-op unless this project's database was just rebuilt.
    Returns the number of rows actually reinserted."""
    if not _table_exists(conn, '_layout_migration_preserved_extra'):
        return 0
    restored = 0
    moved_cache = {}
    read_cache = {}
    claimed_hist_ids = set()
    rows = conn.execute('SELECT table_name, row_json FROM _layout_migration_preserved_extra').fetchall()
    active_rows = []
    session_wds = {}
    for table_name, row_json in rows:
        row = json.loads(row_json)
        session_key = (row['client'], row['session_id'])
        if session_key not in session_wds and catalog_conn is not None:
            wd_row = catalog_conn.execute(
                'SELECT working_dir FROM files WHERE client=? AND session_id=? AND project_root=? '
                'AND working_dir IS NOT NULL LIMIT 1',
                (row['client'], row['session_id'], str(project_root)),
            ).fetchone()
            session_wds[session_key] = wd_row[0] if wd_row else None
        if session_key not in moved_cache:
            moved_cache[session_key] = (
                bool(moved_sessions and session_key in moved_sessions)
                or _session_moved_away(catalog_conn, row['client'], row['session_id'], project_root, since)
            )
            if moved_cache[session_key]:
                # Not moved away while a turn of it is still on record as this project's.
                owners = TurnOwners(catalog_conn, *session_key, project_root, cache=touch_cache, env=env)
                moved_cache[session_key] = not any(
                    owners.keeps(turn_id, session_wds.get(session_key))
                    for turn_id in saved_turn_ids(conn, project_root, *session_key, owners.cache))
        if moved_cache[session_key]:
            continue
        if table_name in _READER_WRITABLE_STORE_ONLY_TABLES:
            if session_key not in read_cache:
                read_cache[session_key] = _session_fully_read_this_rebuild(
                    catalog_conn, row['client'], row['session_id'], project_root, since)
            if read_cache[session_key]:
                continue
        active_rows.append((table_name, row))

    skipped_indices = set()
    external_refs = set(external_ref_holders.keys()) if external_ref_holders else set()
    if external_refs:
        local_cache = touch_cache if touch_cache is not None else {}
        touching_turns = {
            (r['client'], r['session_id'], r['turn_id'])
            for tn, r in active_rows
            if tn == 'turns'
            and (TurnOwners(catalog_conn, r['client'], r['session_id'], project_root, cache=local_cache, env=env)
                 .keeps(r['turn_id'], session_wds.get((r['client'], r['session_id'])))
                 or _preserved_turn_touches_project(
                r.get('files_json'),
                project_root,
                session_wds.get((r['client'], r['session_id'])),
                touch_cache=local_cache,
                catalog_conn=catalog_conn,
                session_id=r['session_id'],
                client=r['client'],
                turn_id=r['turn_id'],
                env=env,
            ))
        }
        turns_with_skipped_msgs = set()
        for active_idx, (table_name, row) in enumerate(active_rows):
            if table_name != 'messages':
                continue
            ref = row.get('reference')
            if ref not in external_refs:
                continue
            tkey = (row['client'], row['session_id'], row.get('turn_id'))
            if row.get('turn_id') is None or tkey not in touching_turns:
                skipped_indices.add(active_idx)
                if row.get('turn_id') is not None:
                    turns_with_skipped_msgs.add(tkey)
        if turns_with_skipped_msgs:
            turns_with_kept_msgs = {
                (r['client'], r['session_id'], r['turn_id'])
                for idx, (tn, r) in enumerate(active_rows)
                if tn == 'messages' and r.get('turn_id') is not None and idx not in skipped_indices
            }
            for active_idx, (table_name, row) in enumerate(active_rows):
                if table_name != 'turns':
                    continue
                tkey = (row['client'], row['session_id'], row['turn_id'])
                if tkey not in turns_with_skipped_msgs or tkey in touching_turns or tkey in turns_with_kept_msgs:
                    continue
                has_conn_msg = conn.execute(
                    'SELECT 1 FROM messages WHERE client=? AND session_id=? AND turn_id=?',
                    (row['client'], row['session_id'], row['turn_id']),
                ).fetchone()
                if not has_conn_msg:
                    skipped_indices.add(active_idx)

    preserved_refs = {
        row['reference']
        for active_idx, (table_name, row) in enumerate(active_rows)
        if active_idx not in skipped_indices and table_name == 'messages' and row.get('reference') is not None
    }
    agy_loose_candidates = {}
    matched_hist_by_idx = {}
    loose_match_map = agy_loose_match_ats(catalog_conn, project_root)
    legacy_loose_map = agy_loose_legacy_match_ats(catalog_conn, project_root)
    for active_idx, (table_name, row) in enumerate(active_rows):
        if active_idx in skipped_indices:
            continue
        if (
            table_name != 'messages'
            or row['client'] != 'agy'
            or row['origin'] != 'operator'
            or row['reference'] is None
        ):
            continue
        exists_by_id = conn.execute(
            'SELECT 1 FROM messages WHERE client=? AND session_id=? AND msg_id=?',
            (row['client'], row['session_id'], row['msg_id']),
        ).fetchone()
        if exists_by_id:
            continue
        exists_by_ref = conn.execute(
            'SELECT 1 FROM messages WHERE reference=?', (row['reference'],)
        ).fetchone()
        if exists_by_ref:
            continue
        key = (row['session_id'], match.normalize(row['text'] or ''))
        matched_at = loose_match_map.get((row['session_id'], row['msg_id']))
        if matched_at is None:
            matched_at = legacy_loose_map.get((row['session_id'], row['reference']))
        effective_at = matched_at if matched_at is not None else row['at']
        agy_loose_candidates.setdefault(key, []).append((active_idx, effective_at))

    if agy_loose_candidates:
        hist_by_key = {}
        for hrow in conn.execute(
            "SELECT rowid, session_id, msg_id, text, at, reference FROM messages "
            "WHERE client='agy' AND origin='operator' AND msg_id LIKE 'hist-%' ORDER BY rowid"
        ).fetchall():
            if hrow['reference'] in preserved_refs:
                continue
            hkey = (hrow['session_id'], match.normalize(hrow['text'] or ''))
            if hkey in agy_loose_candidates:
                hist_by_key.setdefault(hkey, []).append((hrow['rowid'], hrow['msg_id'], hrow['at']))
        for key, p_list in agy_loose_candidates.items():
            h_list = hist_by_key.get(key)
            if not h_list:
                continue
            matched_pairs = match.match_timestamps(
                [p_at for _p_idx, p_at in p_list],
                [h_at for _h_rowid, _h_msg_id, h_at in h_list],
            )
            for li, ri in matched_pairs:
                p_idx = p_list[li][0]
                h_msg_id = h_list[ri][1]
                claimed_hist_ids.add((key[0], h_msg_id))
                matched_hist_by_idx[p_idx] = h_msg_id

    for active_idx, (table_name, row) in enumerate(active_rows):
        if active_idx in skipped_indices:
            continue
        if table_name == 'turns':
            _upsert_consolidated_turn(conn, row)
            _sync_consolidated_turn_search(conn, row['client'], row['session_id'], row['turn_id'])
            restored += 1
        elif table_name == 'compactions':
            _upsert_consolidated_compaction(conn, row)
            restored += 1
        elif table_name == 'checkpoints':
            _upsert_consolidated_checkpoint(conn, row)
            restored += 1
        elif table_name == 'after_compaction_deliveries':
            _upsert_consolidated_delivery(conn, row)
            restored += 1
        elif table_name == 'messages':
            # Milestone review 4, finding 1: a row by IDENTITY means the fresh pass reproduced
            # this exact message itself (and `apply_preserved_reconciliation`, which always runs
            # first, already patched its reconciliation state back in) -- never reinsert over
            # it unless the live row is partial/empty (`incomplete` or missing `text`/`turn_id`/`at`/`state`).
            # A row by REFERENCE alone (identity gone, reference still unique in the table)
            # means the history-only path recreated it under a different `msg_id` (e8), which
            # `apply_preserved_reconciliation` already found and fixed up too -- reinserting here
            # would duplicate it and, worse, collide with `messages`'s own UNIQUE reference
            # index. Only when NEITHER lookup finds a row at all -- nothing reproduced this
            # message under any identity or reference -- is the preserved row genuinely missing,
            # exactly the gap `rev/f12.py` found for a touch-only session's own message once its
            # file is gone (its history-only entries resolve to the OTHER project, never this
            # one, so nothing ever re-derives it here at all).
            exists = conn.execute(
                'SELECT turn_id, at, text, state, reference, origin, origin_rule, reconciled_to, incomplete '
                'FROM messages WHERE client=? AND session_id=? AND msg_id=?',
                (row['client'], row['session_id'], row['msg_id'])).fetchone()
            if exists:
                if (
                    not exists['text']
                    or exists['turn_id'] is None
                    or exists['at'] is None
                    or exists['state'] is None
                    or exists['incomplete']
                ):
                    t_origin, t_is_op, target_ref = _merge_existing_target_message(conn, exists, row)
                    _sync_target_search_entry(
                        conn, row['client'], row['session_id'], row['msg_id'], t_origin, t_is_op, target_ref
                    )
                    restored += 1
                continue
            matched_hist = None
            if row['reference'] is not None:
                ref_row = conn.execute(
                    'SELECT client, session_id, msg_id, turn_id FROM messages WHERE reference=?',
                    (row['reference'],),
                ).fetchone()
                if ref_row is not None:
                    # For agy, preserve transcript-backed metadata (turn_id, original msg_id) when
                    # rebuild fell back to a synthetic hist-* placeholder under the same reference.
                    if (
                        row['client'] == 'agy'
                        and ref_row[0] == 'agy'
                        and ref_row[1] == row['session_id']
                        and str(ref_row[2]).startswith('hist-')
                        and ref_row[3] is None
                        and (row['turn_id'] is not None or not str(row['msg_id']).startswith('hist-'))
                    ):
                        matched_hist = ref_row[2]
                        claimed_hist_ids.add((row['session_id'], matched_hist))
                    else:
                        continue
            if matched_hist is None:
                matched_hist = matched_hist_by_idx.get(active_idx)
            if matched_hist is not None:
                conn.execute(
                    'DELETE FROM messages WHERE client=? AND session_id=? AND msg_id=?',
                    (row['client'], row['session_id'], matched_hist),
                )
                hlocator = f"{row['client']}:{row['session_id']}:msg:{matched_hist}"
                conn.execute('DELETE FROM search WHERE locator=?', (hlocator,))
            conn.execute(
                'INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, origin_rule, '
                'reference, state, reconciled_to, incomplete) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (row['client'], row['session_id'], row['msg_id'], row['turn_id'], row['at'], row['text'],
                 row['origin'], row['origin_rule'], row['reference'], row['state'], row['reconciled_to'],
                 row['incomplete']))
            locator = f"{row['client']}:{row['session_id']}:msg:{row['msg_id']}"
            if not conn.execute('SELECT 1 FROM search WHERE locator=?', (locator,)).fetchone():
                conn.execute(
                    'INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
                    'VALUES(?,?,?,?,?,?,?,?)',
                    (row['text'], locator, row['client'], row['session_id'], row['at'], row['origin'],
                     1 if row['origin'] == 'operator' else 0, row['reference']))
            restored += 1
    conn.execute('DROP TABLE _layout_migration_preserved_extra')
    return restored


def apply_preserved_reconciliation(conn, external_ref_holders=None):
    """Copies back, by the message's own `(client, session_id, msg_id)` identity, what a layout
    rebuild preserved from the store's previous shape, then drops the side table holding it. A
    no-op when this project's database was not just rebuilt (the common case on every ordinary
    import). Two different things are being preserved here, kept deliberately separate so
    neither fix undoes the other:

    - `state`/`reconciled_to` (task item 4: "a rebuild ... keeps the states") are the operator's
      own reconciliation record and are copied back whenever the fresh re-derive still produced
      a reference for this message at all -- trusting that fresh pass's own `origin`/
      `origin_rule`/`reference` fully, including a legitimately different one (task B2: a
      `--rebuild` must genuinely re-derive, not just keep a stale value from before).
    - `reference`/`origin`/`origin_rule` themselves are restored only as a FALLBACK, when the
      fresh re-derive produced no reference at all for this message (non-blocking finding of the
      milestone review): a client with a bounded, rotating prompt history (OpenCode keeps at
      most 50 entries) can have evicted the one entry that matched this message long before a
      rebuild re-derives everything from the client files alone, with no durable record of that
      entry anywhere else, and the fresh pass would otherwise reclassify a once-`operator`
      message as something else and lose its stable reference entirely.

    Two further cases, both task A3 (the stable-reference promise in docs/memory.md: "it
    survives ... a `--rebuild` of the store" — unconditional, not "when the identity triple
    happens to match too"):

    - e8: the message's own `(client, session_id, msg_id)` triple itself does not survive a
      rebuild when its session file is gone and the history-only path (`_history_only_sessions`)
      recreates it under its own, always-different `hist-N`/`hist-cmd-N` numbering. Its stable
      reference is unaffected (`_history_key` depends on the matched text, never on `msg_id`), so
      a direct identity lookup finding nothing is retried once by `reference` alone before this
      row is given up on as truly gone.
    - e9: the fresh re-derive can still say `operator` for the SAME identity triple yet compute a
      DIFFERENT reference than before, purely because whether `_match_prompt` found a match this
      time flipped (an OpenCode prompt-history entry that matched before has since rotated out of
      its own fixed 50-entry window) -- `_reference`'s own key formula depends on that match, not
      on anything about the message itself. The preserved reference, not the fresh one, is kept
      whenever the two disagree: an `origin`/`origin_rule` the fresh pass disagrees with is still
      trusted (task B2's own "genuinely re-derive"), but the reference's own stability promise
      has no such exception.

    Either way the `search` row (its own `reference`/`origin`/`is_operator`) is kept in sync
    with whatever `messages` ends up holding.
    """
    if not _table_exists(conn, '_layout_migration_preserved'):
        return 0
    preserved = conn.execute(
        'SELECT client, session_id, msg_id, reference, state, reconciled_to, origin, origin_rule '
        'FROM _layout_migration_preserved').fetchall()
    resolved_updates = []
    seen_targets = set()
    for client, session_id, msg_id, reference, state, reconciled_to, origin, origin_rule in preserved:
        current = None
        if str(msg_id).startswith('hist-') and reference is not None:
            by_reference = conn.execute(
                'SELECT client, session_id, msg_id, reference FROM messages WHERE reference=?',
                (reference,)).fetchone()
            if by_reference is not None:
                client, session_id, msg_id = by_reference[0], by_reference[1], by_reference[2]
                current = (by_reference[3],)
        if current is None:
            current = conn.execute(
                'SELECT reference FROM messages WHERE client=? AND session_id=? AND msg_id=?',
                (client, session_id, msg_id)).fetchone()
        if current is None and reference is not None:
            # e8: the exact identity triple is gone; the same stable reference may have landed
            # on a freshly-recreated row under a different msg_id (the history-only path's own
            # numbering). `messages.reference` is unique, so at most one row can match.
            by_reference = conn.execute(
                'SELECT client, session_id, msg_id, reference FROM messages WHERE reference=?',
                (reference,)).fetchone()
            if by_reference is not None and str(by_reference[2]).startswith('hist-'):
                client, session_id, msg_id = by_reference[0], by_reference[1], by_reference[2]
                current = (by_reference[3],)
        if current is None:
            continue  # this message was not re-derived at all this time (its own file and history-only path both gone).
        target_key = (client, session_id, msg_id)
        if target_key in seen_targets:
            continue
        seen_targets.add(target_key)
        resolved_updates.append((client, session_id, msg_id, current[0], reference, state, reconciled_to, origin, origin_rule))

    reassigned = {}
    claimed_refs = set()
    for tc, ts, tm, cur_ref, target_ref, _state, _reconciled_to, _origin, _origin_rule in resolved_updates:
        if target_ref is not None and cur_ref != target_ref and target_ref not in claimed_refs:
            reassigned[(tc, ts, tm)] = target_ref
            claimed_refs.add(target_ref)

    changed = True
    while changed and reassigned:
        changed = False
        for target_key, target_ref in list(reassigned.items()):
            holder = conn.execute(
                'SELECT client, session_id, msg_id FROM messages WHERE reference=?',
                (target_ref,)).fetchone()
            if holder is not None and (holder[0], holder[1], holder[2]) not in reassigned:
                del reassigned[target_key]
                changed = True
                continue
            if external_ref_holders:
                ext_holder = external_ref_holders.get(target_ref)
                if ext_holder is not None and ext_holder != target_key and ext_holder not in reassigned:
                    del reassigned[target_key]
                    changed = True

    fixed = 0
    started_tx = not conn.in_transaction
    if started_tx:
        conn.execute('BEGIN')
    try:
        for tc, ts, tm, cur_ref, _target_ref, _state, _reconciled_to, _origin, _origin_rule in resolved_updates:
            if (tc, ts, tm) in reassigned and cur_ref is not None:
                conn.execute(
                    'UPDATE messages SET reference=NULL WHERE client=? AND session_id=? AND msg_id=?',
                    (tc, ts, tm))
        for tc, ts, tm, cur_ref, target_ref, state, reconciled_to, origin, origin_rule in resolved_updates:
            locator = f'{tc}:{ts}:msg:{tm}'
            if cur_ref is None:
                # The fresh re-derive could not reproduce an operator classification for this
                # message at all: fall back to everything this store once had for it (skipping
                # a locked reference rather than violating UNIQUE if held elsewhere).
                assign_ref = target_ref if (tc, ts, tm) in reassigned else None
                conn.execute(
                    'UPDATE messages SET reference=?, state=?, reconciled_to=?, origin=?, origin_rule=? '
                    'WHERE client=? AND session_id=? AND msg_id=?',
                    (assign_ref, state, reconciled_to, origin, origin_rule, tc, ts, tm))
                conn.execute('UPDATE search SET reference=?, origin=?, is_operator=1 WHERE locator=?',
                             (assign_ref, origin, locator))
            else:
                # The fresh re-derive is still `operator`: its own origin/origin_rule are trusted
                # (both already agree `operator` here, by construction), but the reference itself
                # (e9) is pinned back to the preserved value whenever the fresh pass computed a
                # different one and no outside holder retains it.
                if (tc, ts, tm) in reassigned:
                    conn.execute(
                        'UPDATE messages SET reference=? WHERE client=? AND session_id=? AND msg_id=?',
                        (target_ref, tc, ts, tm))
                    conn.execute('UPDATE search SET reference=? WHERE locator=?', (target_ref, locator))
                conn.execute(
                    'UPDATE messages SET state=COALESCE(?, state), reconciled_to=COALESCE(?, reconciled_to) '
                    'WHERE client=? AND session_id=? AND msg_id=?',
                    (state, reconciled_to, tc, ts, tm))
            fixed += 1
        conn.execute('DROP TABLE _layout_migration_preserved')
        if started_tx:
            conn.execute('COMMIT')
    except Exception:
        if started_tx:
            conn.execute('ROLLBACK')
        raise
    return fixed


def open_project_db(root, env=None, rebuild=False):
    """Opens (creating if absent) this project's own database. A store from an earlier layout
    version is left untouched and refused with `LayoutMismatch` unless `rebuild` is set.

    `rebuild=True` drops and recreates every project table fresh -- regardless of whether the
    store's own layout version already matches this one (task B2: "`--rebuild` on a
    current-layout store only ignores the catalog cursors; `message_exists` skips every stored
    message, so nothing is re-derived" -- the design contract says plainly "A rebuild re-derives
    every record", not only a layout migration's own). The caller (`import_project`'s own
    `rebuild=True` path) then re-derives every record from the client files again, and
    `apply_preserved_reconciliation` restores the `state`/`reconciled_to` `_read_reconciliation_
    states` could still read before dropping the old tables (design contract section 3, "A
    rebuild re-derives every record and keeps the states"; task item 4)."""
    path = paths.project_db_path(root, env)
    conn = _busy_connect(path)
    if _table_exists(conn, 'messages'):
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version == 2:
            # Milestone review of M3, round 3, non-blocking note 1: a plain `BEGIN` is DEFERRED
            # -- it takes no lock until the migration's own first write -- so when several
            # processes open the same real version-2 store at once, more than one can pass the
            # `version == 2` check and then race to upgrade to a write lock together; whichever
            # loses that race got `OperationalError: database is locked` even with the 10s
            # `busy_timeout` `_busy_connect` already sets (reproduced: 18 of 30 concurrent first
            # opens of 10 real stores failed this way). `BEGIN IMMEDIATE` takes the write lock up
            # front, before `_migrate_v2_to_v3` ever runs, so a second process blocks cleanly on
            # acquiring it -- honouring the existing busy_timeout instead of racing a lock
            # upgrade -- until the first one commits. `_migrate_v2_to_v3` is itself idempotent
            # (every step is already guarded by an existence check), so a process that blocked
            # here and only then sees the store already at version 3 just re-sets the same
            # version number rather than re-doing the migration.
            conn.execute('BEGIN IMMEDIATE')
            try:
                _migrate_v2_to_v3(conn)
                conn.execute(f'PRAGMA user_version={LAYOUT_VERSION}')
            except Exception:
                conn.execute('ROLLBACK')
                raise
            else:
                conn.execute('COMMIT')
            version = LAYOUT_VERSION
        mismatch = version != LAYOUT_VERSION
        if mismatch and not rebuild:
            conn.close()
            raise LayoutMismatch(
                f"store layout at {path} predates this version; run `recall import --rebuild`")
        if not rebuild:
            # Milestone review 1, finding 4: additive, NOT tied to `LAYOUT_VERSION` at all (see
            # that constant's own comment) -- runs on every open of an existing store, version 3
            # included, so an INSTALLED OLDER copy of this module (one that predates
            # `sessions.name`) still opens the exact same store this version just touched, with
            # no `LayoutMismatch` and no rebuild, which a version bump would have broken. Skipped
            # when about to rebuild: `PROJECT_SCHEMA` below already creates the column fresh, so
            # adding it here first would only be dropped a moment later.
            _ensure_sessions_name_column(conn)
            # Retires the automatic checkpoint request's own table in place, the same way:
            # skipped when about to rebuild. The rebuild drops and recreates only `_PROJECT_TABLES`,
            # which no longer names `checkpoint_requests`, so a leftover table survives the
            # rebuild and this call drops it on the next ordinary open.
            _drop_checkpoint_requests_table(conn)
        if rebuild:
            # Milestone review 5, finding 1's own repair exposed a pre-existing race this
            # project's own non-blocking "two rebuilds at once" case had always had, masked by
            # the old, broader restore (which silently re-inserted whatever a second rebuild's
            # own interleaved DROP had wiped mid-scan): a plain, unguarded `DROP`+recreate here
            # let a SECOND concurrent `--rebuild` of this SAME project drop and recreate the
            # tables again while the FIRST one's own `import_project` loop was still mid-way
            # through writing them, discarding whatever it had already written. `BEGIN IMMEDIATE`
            # takes the write lock up front, the same technique the version-2 migration above
            # already uses for the identical reason: a second process's own call blocks cleanly
            # on `_busy_connect`'s existing busy_timeout until the first commits, instead of
            # racing a second drop into the middle of the first's own fresh import.
            conn.execute('BEGIN IMMEDIATE')
            try:
                leftover_preserved = {}
                if _table_exists(conn, '_layout_migration_preserved') or _table_exists(
                    conn, '_layout_migration_preserved_extra'
                ):
                    _restore_target_interrupted_rebuild(conn, str(root))
                    if _table_exists(conn, '_layout_migration_preserved'):
                        for prow in conn.execute(
                            'SELECT client, session_id, msg_id, reference, state, reconciled_to, origin, origin_rule '
                            'FROM _layout_migration_preserved'
                        ).fetchall():
                            leftover_preserved[(prow[0], prow[1], prow[2])] = (
                                prow[3], prow[4], prow[5], prow[6], prow[7]
                            )
                    conn.execute('DROP TABLE IF EXISTS _layout_migration_preserved')
                    conn.execute('DROP TABLE IF EXISTS _layout_migration_preserved_extra')
                preserved = _read_reconciliation_states(conn)
                for pkey, pval in leftover_preserved.items():
                    preserved.setdefault(pkey, pval)
                preserved_extra = _read_store_only_records(conn)
                for name in _PROJECT_TABLES:
                    conn.execute(f'DROP TABLE IF EXISTS {name}')
                _execute_schema(conn, PROJECT_SCHEMA)
                conn.execute(f'PRAGMA user_version={LAYOUT_VERSION}')
                if preserved:
                    conn.execute(
                        'CREATE TABLE _layout_migration_preserved(client TEXT, session_id TEXT, msg_id TEXT, '
                        'reference TEXT, state TEXT, reconciled_to TEXT, origin TEXT, origin_rule TEXT, '
                        'PRIMARY KEY(client, session_id, msg_id))')
                    conn.executemany('INSERT INTO _layout_migration_preserved VALUES(?,?,?,?,?,?,?,?)',
                                     [(client, session_id, msg_id, reference, state, reconciled_to, origin, origin_rule)
                                      for (client, session_id, msg_id), (reference, state, reconciled_to, origin, origin_rule)
                                      in preserved.items()])
                if preserved_extra:
                    # Review finding 3: `turns`/`compactions`/`checkpoints`/`messages`/
                    # `after_compaction_deliveries` hold data no client
                    # file can ever reproduce once a session's own file is gone; see
                    # `_read_store_only_records`'s own docstring. One flat side table, tagged by
                    # its own source table name, rather than one side table per record shape --
                    # restored and dropped together by `apply_preserved_store_only_records`.
                    conn.execute('CREATE TABLE _layout_migration_preserved_extra(table_name TEXT, row_json TEXT)')
                    conn.executemany(
                        'INSERT INTO _layout_migration_preserved_extra VALUES(?,?)',
                        [(table_name, json.dumps(row)) for table_name, rows in preserved_extra.items() for row in rows])
            except Exception:
                conn.execute('ROLLBACK')
                raise
            else:
                conn.execute('COMMIT')
            paths.ensure_private_file_mode(path)
            return conn
    conn.executescript(PROJECT_SCHEMA)
    conn.execute(f'PRAGMA user_version={LAYOUT_VERSION}')
    paths.ensure_private_file_mode(path)
    return conn


def _migrate_agy_loose_matches(conn, env):
    """Preserve legacy `(project_root, session_id, reference)` loose-match timestamps when upgrading
    to the `(project_root, session_id, msg_id)` catalog layout, resolving `reference -> msg_id`
    against existing per-project stores and holding unresolved entries in `agy_loose_matches_legacy`."""
    loose_cols = {row[1] for row in conn.execute('PRAGMA table_info(agy_loose_matches)')}
    if not loose_cols or 'msg_id' in loose_cols:
        return
    conn.execute('BEGIN IMMEDIATE')
    try:
        loose_cols = {row[1] for row in conn.execute('PRAGMA table_info(agy_loose_matches)')}
        if not loose_cols or 'msg_id' in loose_cols:
            conn.execute('COMMIT')
            return
        conn.execute("""
            CREATE TABLE IF NOT EXISTS agy_loose_matches_legacy(
                project_root TEXT NOT NULL, session_id TEXT NOT NULL, reference TEXT NOT NULL,
                matched_at REAL,
                PRIMARY KEY(project_root, session_id, reference))
        """)
        conn.execute("""
            INSERT OR REPLACE INTO agy_loose_matches_legacy(project_root, session_id, reference, matched_at)
            SELECT project_root, session_id, reference, matched_at FROM agy_loose_matches
        """)
        conn.execute('DROP TABLE agy_loose_matches')
        conn.execute("""
            CREATE TABLE IF NOT EXISTS agy_loose_matches(
                project_root TEXT NOT NULL, session_id TEXT NOT NULL, msg_id TEXT NOT NULL,
                matched_at REAL,
                PRIMARY KEY(project_root, session_id, msg_id))
        """)
        registered = {
            row['root']: row['db_path']
            for row in conn.execute('SELECT root, db_path FROM projects').fetchall()
        }
        legacy_rows = conn.execute(
            'SELECT project_root, session_id, reference, matched_at FROM agy_loose_matches_legacy'
        ).fetchall()
        by_root = {}
        for row in legacy_rows:
            by_root.setdefault(row['project_root'], []).append(row)
        for project_root, entries in by_root.items():
            candidates = []
            reg_db = registered.get(project_root)
            if reg_db:
                candidates.append(Path(reg_db))
            computed_db = paths.project_db_path(project_root, env, ensure=False)
            if computed_db not in candidates:
                candidates.append(computed_db)
            ref_to_msg_id = None
            for cand_path in candidates:
                if not cand_path.is_file():
                    continue
                pconn = None
                try:
                    pconn = sqlite3.connect(f'{cand_path.resolve().as_uri()}?mode=ro', uri=True, timeout=5)
                    ref_to_msg_id = {
                        (mrow[0], mrow[1]): mrow[2]
                        for mrow in pconn.execute(
                            "SELECT session_id, reference, msg_id FROM messages WHERE client='agy' AND reference IS NOT NULL"
                        ).fetchall()
                    }
                    break
                except (sqlite3.Error, OSError):
                    ref_to_msg_id = None
                finally:
                    if pconn is not None:
                        pconn.close()
            if not ref_to_msg_id:
                continue
            for row in entries:
                msg_id = ref_to_msg_id.get((row['session_id'], row['reference']))
                if msg_id:
                    conn.execute(
                        'INSERT OR IGNORE INTO agy_loose_matches(project_root, session_id, msg_id, matched_at) VALUES(?,?,?,?)',
                        (project_root, row['session_id'], msg_id, row['matched_at']),
                    )
                    conn.execute(
                        'DELETE FROM agy_loose_matches_legacy WHERE project_root=? AND session_id=? AND reference=?',
                        (project_root, row['session_id'], row['reference']),
                    )
        remaining = conn.execute('SELECT COUNT(*) FROM agy_loose_matches_legacy').fetchone()[0]
        if remaining == 0:
            conn.execute('DROP TABLE agy_loose_matches_legacy')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    else:
        conn.execute('COMMIT')


def open_catalog_db(env=None):
    path = paths.catalog_db_path(env)
    conn = _busy_connect(path)
    conn.executescript(CATALOG_SCHEMA)
    # Additive migration (review finding 1): `CREATE TABLE IF NOT EXISTS` above never alters an
    # existing `files` table, so a catalog from before this column existed needs its own
    # `ALTER TABLE`. Every existing row gets NULL -- "never decided" -- exactly the same meaning
    # `own_belongs` already gives a row this version writes fresh but whose live resolution
    # could not decide; nothing in `_import_entry`'s own fallback ever treats NULL as 1.
    columns = {row[1] for row in conn.execute('PRAGMA table_info(files)')}
    if 'own_belongs' not in columns:
        conn.execute('ALTER TABLE files ADD COLUMN own_belongs INTEGER')
    loose_cols = {row[1] for row in conn.execute('PRAGMA table_info(agy_loose_matches)')}
    if loose_cols and 'msg_id' not in loose_cols:
        _migrate_agy_loose_matches(conn, env)
    kw_cols = {row[1] for row in conn.execute('PRAGMA table_info(known_workspaces)')}
    if kw_cols and 'session_id' not in kw_cols:
        conn.execute('DROP TABLE known_workspaces')
        conn.execute(
            'CREATE TABLE IF NOT EXISTS known_workspaces('
            'session_id TEXT NOT NULL, workspace_path TEXT NOT NULL, project_root TEXT NOT NULL, '
            'is_worktree INTEGER NOT NULL DEFAULT 0, '
            'PRIMARY KEY(session_id, workspace_path))'
        )
    kw_cols = {row[1] for row in conn.execute('PRAGMA table_info(known_workspaces)')}
    if kw_cols and 'is_worktree' not in kw_cols:
        conn.execute('ALTER TABLE known_workspaces ADD COLUMN is_worktree INTEGER NOT NULL DEFAULT 1')
        for sid, wpath, proot in conn.execute(
            'SELECT session_id, workspace_path, project_root FROM known_workspaces'
        ).fetchall():
            is_main_root = os.path.normpath(wpath) == os.path.normpath(proot)
            if not is_main_root and os.path.exists(wpath) and os.path.exists(proot):
                try:
                    is_main_root = os.path.realpath(wpath) == os.path.realpath(proot)
                except OSError:
                    is_main_root = False
            if is_main_root:
                conn.execute(
                    'UPDATE known_workspaces SET is_worktree=0 WHERE session_id=? AND workspace_path=?',
                    (sid, wpath),
                )
    proj_cols = {row[1] for row in conn.execute('PRAGMA table_info(projects)')}
    if proj_cols and 'common_dir' not in proj_cols:
        conn.execute('ALTER TABLE projects ADD COLUMN common_dir TEXT')
    if proj_cols and 'common_dir_ino' not in proj_cols:
        conn.execute('ALTER TABLE projects ADD COLUMN common_dir_ino INTEGER')
    ret_cols = {row[1] for row in conn.execute('PRAGMA table_info(pending_retirements)')}
    if ret_cols and 'common_dir' not in ret_cols:
        conn.execute('ALTER TABLE pending_retirements ADD COLUMN common_dir TEXT')
    if ret_cols and 'common_dir_ino' not in ret_cols:
        conn.execute('ALTER TABLE pending_retirements ADD COLUMN common_dir_ino INTEGER')
    paths.ensure_private_file_mode(path)
    return conn


def register_project(catalog_conn, root, env=None):
    root_str = str(root)
    db_path = str(paths.project_db_path(root_str, env))
    common_dir = None
    common_dir_ino = None
    if os.path.exists(root_str):
        raw_common = paths._git_stdout_path(
            ['git', '-C', root_str, 'rev-parse', '--path-format=absolute', '--git-common-dir']
        )
        if raw_common is not None:
            resolved_common = Path(raw_common).resolve()
            common_dir = str(resolved_common)
            try:
                common_dir_ino = os.stat(resolved_common).st_ino
            except OSError:
                common_dir_ino = None
    catalog_conn.execute(
        'INSERT INTO projects(root, db_path, activated_at, common_dir, common_dir_ino) VALUES(?,?,?,?,?) '
        'ON CONFLICT(root) DO UPDATE SET db_path=excluded.db_path, '
        'common_dir=COALESCE(excluded.common_dir, projects.common_dir), '
        'common_dir_ino=COALESCE(excluded.common_dir_ino, projects.common_dir_ino)',
        (root_str, db_path, time.time(), common_dir, common_dir_ino),
    )


def session_exists(conn, client, session_id):
    return conn.execute('SELECT 1 FROM sessions WHERE client=? AND session_id=?',
                        (client, session_id)).fetchone() is not None


def set_message_state(conn, client, session_id, msg_id, state):
    conn.execute('UPDATE messages SET state=? WHERE client=? AND session_id=? AND msg_id=?',
                (state, client, session_id, msg_id))


def upsert_session(conn, client, session_id, working_dir, front_end, model, first_at, last_at,
                   last_context_tokens=None, last_context_window=None, name=None):
    """`name` (M4): the operator's own name for the session, e.g. Claude Code's `custom-title`
    (`claude_reader.session_name`) -- `None` from a reader that never observed one, or has no
    such concept at all (Codex, OpenCode), which `COALESCE` below leaves whatever name an
    earlier read already recorded untouched, exactly like `model`/`front_end` above."""
    conn.execute("""
        INSERT INTO sessions(client, session_id, working_dir, front_end, model, first_at, last_at,
                             last_context_tokens, last_context_window, name)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(client, session_id) DO UPDATE SET
            working_dir=COALESCE(excluded.working_dir, working_dir),
            front_end=COALESCE(excluded.front_end, front_end),
            model=COALESCE(excluded.model, model),
            first_at=MIN(COALESCE(first_at, excluded.first_at), COALESCE(excluded.first_at, first_at)),
            last_at=MAX(COALESCE(last_at, excluded.last_at), COALESCE(excluded.last_at, last_at)),
            last_context_tokens=COALESCE(excluded.last_context_tokens, last_context_tokens),
            last_context_window=COALESCE(excluded.last_context_window, last_context_window),
            name=COALESCE(excluded.name, name)
    """, (client, session_id, working_dir, front_end, model, first_at, last_at,
          last_context_tokens, last_context_window, name))


def session_live_occupancy(conn, client, session_id):
    """`(last_context_tokens, last_context_window)`, this session's own live occupancy as of
    the most recent read; `(None, None)` for a session not yet recorded. No current caller
    (the retired milestone M3 automatic checkpoint request was its only reader --
    docs/briefs/2026-12-17-retire-automatic-checkpoint.md); kept as general session metadata."""
    row = conn.execute('SELECT last_context_tokens, last_context_window FROM sessions WHERE client=? AND session_id=?',
                       (client, session_id)).fetchone()
    return (row['last_context_tokens'], row['last_context_window']) if row else (None, None)


def session_front_end(conn, client, session_id):
    """The front end `importer.py` last observed for this session (`session_meta`'s own third
    element): the client's own `entrypoint` string (`'cli'` for Claude Code's terminal
    client, `'sdk-cli'` for a headless `claude --print`/`claude -p` run, confirmed native).
    `None` when the session has no row yet."""
    row = conn.execute('SELECT front_end FROM sessions WHERE client=? AND session_id=?',
                       (client, session_id)).fetchone()
    return row['front_end'] if row else None


def find_session_by_name(conn, name, exclude=()):
    """M4 (`recall resume NAME`): the most recently active session whose own operator-given
    `name` matches `name` exactly, as `dict`, or `None`. Only Claude Code's `custom-title` ever
    fills `sessions.name` today (`claude_reader.session_name`); Codex and OpenCode sessions have
    no row here to match, by design (see `sessions.name`'s own schema comment).

    `exclude` (`{(client, session_id), ...}`, the asking session) is applied INSIDE this query,
    never by the caller filtering a single already-fetched row afterward (milestone review 1,
    finding 2): after `/clear`, Claude Code copies the cleared session's own `custom-title` into
    the NEW session's file (native probes, "Operator-given name" caveat), so the asking session
    can carry the very same name and, being newer, is exactly what a bare `ORDER BY last_at DESC
    LIMIT 1` with no exclusion would return -- which a caller that only checks the row it got
    back against `exclude` AFTER the fact can never recover from: there is no older match left
    to fall back to once the one row the query returned is thrown away. Excluding inside the
    query instead lets the real, older session with the same name still be found."""
    if not exclude:
        row = conn.execute(
            'SELECT client, session_id, name, last_at FROM sessions WHERE name=? '
            'ORDER BY last_at DESC LIMIT 1', (name,)).fetchone()
        return dict(row) if row else None
    exclusion = ' OR '.join(['(client=? AND session_id=?)'] * len(exclude))
    params = [name]
    for client, session_id in exclude:
        params.extend((client, session_id))
    row = conn.execute(
        f'SELECT client, session_id, name, last_at FROM sessions WHERE name=? AND NOT ({exclusion}) '
        'ORDER BY last_at DESC LIMIT 1', params).fetchone()
    return dict(row) if row else None


def recorded_session_projects(token, current, exclude=()):
    """Return candidate (root, client) pairs. The selected store must confirm the exact ID after refresh."""
    matches = set()
    unavailable = []
    if not paths.catalog_db_path(ensure=False).exists():
        return matches, unavailable
    with closing(open_catalog_db()) as catalog:
        roots = {row[0] for row in catalog.execute("SELECT root FROM projects WHERE root NOT LIKE 'retired:%'")}
        if current:
            roots.add(current)
        for root in sorted(roots):
            db = paths.project_db_path(root, ensure=False)
            if not db.exists():
                continue
            try:
                with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as conn:
                    clients = [client for (client,) in conn.execute(
                        'SELECT client FROM sessions WHERE session_id=?', (token,))
                        if (client, token) not in exclude]
            except sqlite3.Error as error:
                unavailable.append(f"{root!r}: {error}")
                continue
            if not clients:
                continue
            canonical = paths.canonical_project_root(root)
            if (not os.path.isabs(root) or paths.project_root(canonical) != canonical
                    or paths.is_replaced_project_store(root, catalog_conn=catalog)[0]
                    or (root != canonical and root not in paths.project_alias_roots(canonical))):
                raise ValueError(f"cannot verify the recorded Git project {root!r} for {token!r}. "
                                 "Check its location and retry `pa2s recall resume --project PATH ID`.")
            matches.update((canonical, client) for client in clients)
        for client, directory in catalog.execute(
                "SELECT DISTINCT client, working_dir FROM files WHERE session_id=? "
                "AND working_dir IS NOT NULL AND project_root NOT LIKE 'retired:%'", (token,)):
            if (client, token) in exclude or not os.path.isabs(directory):
                continue
            owner = paths.project_root(directory)
            if owner and not session_retired_for_root(catalog, client, token, owner):
                matches.add((owner, client))
    return matches, unavailable


def find_session_by_id(conn, token, exclude=(), client=None, exact_only=False):
    """Match an exact session ID first. Prefixes are local and require eight characters."""
    exact = [dict(row) for row in conn.execute(
        'SELECT client, session_id, name, last_at FROM sessions WHERE session_id=?', (token,)).fetchall()
        if (row['client'], row['session_id']) not in exclude and (not client or row['client'] == client)]
    if len(exact) > 1:
        labels = ', '.join(row['client'] for row in exact)
        raise ValueError(f"ambiguous session id {token!r} matches clients {labels}. "
                         "Choose one with `pa2s recall resume --project PATH --client CLIENT ID`.")
    if exact:
        return exact[0]
    if client or exact_only or len(token) < 8:
        return None
    escaped = token.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    rows = conn.execute(
        "SELECT client, session_id, name, last_at FROM sessions WHERE session_id LIKE ? ESCAPE '\\'",
        (escaped + '%',)).fetchall()
    candidates = [dict(row) for row in rows if (row['client'], row['session_id']) not in exclude]
    if not candidates:
        return None
    if len(candidates) > 1:
        labels = ', '.join(f"{row['client']}/{row['session_id']}" for row in candidates)
        raise ValueError(f"ambiguous session id prefix {token!r} matches {len(candidates)} sessions: {labels}")
    return candidates[0]


def recent_other_sessions(conn, exclude):
    """M4 (`recall resume` with no NAME): every session this project's store knows, newest
    `last_at` first, excluding `exclude` (`{(client, session_id), ...}`, the asking session) --
    "the most recent other session of the project" (plan), regardless of whether it happens to
    hold a checkpoint at all (milestone review 1, finding 1: the earlier version filtered to
    sessions with a checkpoint row first, which skipped a genuinely more recent session that
    simply never ran `/ai-new` and resumed an older, stale one instead). The caller decides what
    to show for whichever session it picks -- its latest valid checkpoint when it has one,
    otherwise its own operator messages and closing exchange."""
    rows = conn.execute(
        'SELECT client, session_id, name, last_at FROM sessions ORDER BY last_at DESC').fetchall()
    return [dict(row) for row in rows if (row['client'], row['session_id']) not in exclude]


def get_turn(conn, client, session_id, turn_id):
    row = conn.execute('SELECT * FROM turns WHERE client=? AND session_id=? AND turn_id=?',
                       (client, session_id, turn_id)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result['files'] = json.loads(result.pop('files_json') or '[]')
    result['commands'] = json.loads(result.pop('commands_json') or '[]')
    return result


def upsert_turn(conn, client, session_id, turn):
    """Returns True when `turn.id` was not yet in the table (gap F: a repeat scan that only
    refreshes an already-known turn's `ended_at`/answer/files/commands is not counted as new)."""
    is_new = not conn.execute('SELECT 1 FROM turns WHERE client=? AND session_id=? AND turn_id=?',
                              (client, session_id, turn.id)).fetchone()
    final_answer = _sanitize_text(turn.final_answer)
    conn.execute("""
        INSERT INTO turns(client, session_id, turn_id, started_at, ended_at, final_answer, files_json, commands_json)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(client, session_id, turn_id) DO UPDATE SET
            ended_at=COALESCE(excluded.ended_at, ended_at),
            final_answer=COALESCE(excluded.final_answer, final_answer),
            files_json=CASE WHEN excluded.files_json != '[]' THEN excluded.files_json ELSE files_json END,
            commands_json=CASE WHEN excluded.commands_json != '[]' THEN excluded.commands_json ELSE commands_json END
    """, (client, session_id, turn.id, turn.started_at, turn.ended_at, final_answer,
          json.dumps(list(turn.files or [])), json.dumps(list(turn.commands or []))))
    locator = f'{client}:{session_id}:turn:{turn.id}'
    if final_answer and not conn.execute('SELECT 1 FROM search WHERE locator=?', (locator,)).fetchone():
        conn.execute('INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
                     'VALUES(?,?,?,?,?,?,0,NULL)',
                     (final_answer, locator, client, session_id, turn.ended_at, 'assistant'))
    return is_new


def message_exists(conn, client, session_id, msg_id):
    return conn.execute('SELECT 1 FROM messages WHERE client=? AND session_id=? AND msg_id=?',
                        (client, session_id, msg_id)).fetchone() is not None


def reference_taken(conn, reference, client, session_id, msg_id):
    """Whether `reference` already names a different message of this project (a collision:
    design contract section 3, "stable references" — two distinct prompt-history entries that
    happen to normalize to the same text). The caller falls back to a message-id-qualified
    reference instead of ever inserting a second row under the first one's reference."""
    if reference is None:
        return False
    row = conn.execute('SELECT 1 FROM messages WHERE reference=? AND NOT (client=? AND session_id=? AND msg_id=?)',
                       (reference, client, session_id, msg_id)).fetchone()
    return row is not None


def insert_message(conn, client, session_id, msg_id, turn_id, at, text, origin, origin_rule, reference, state,
                   incomplete=False):
    """Insert one message; returns True when a new row was written, False on an idempotent repeat."""
    text = _sanitize_text(text)
    cursor = conn.execute("""
        INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, origin_rule, reference, state, reconciled_to, incomplete)
        VALUES(?,?,?,?,?,?,?,?,?,?,NULL,?)
        ON CONFLICT(client, session_id, msg_id) DO NOTHING
    """, (client, session_id, msg_id, turn_id, at, text, origin, origin_rule, reference, state, int(bool(incomplete))))
    if cursor.rowcount == 0:
        return False
    locator = f'{client}:{session_id}:msg:{msg_id}'
    conn.execute('INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
                 'VALUES(?,?,?,?,?,?,?,?)',
                 (text, locator, client, session_id, at, origin, 1 if origin == 'operator' else 0, reference))
    return True


def insert_compaction(conn, client, session_id, compaction):
    """Insert or fill in one compaction, keyed on (client, session_id, at). Returns True only for
    a genuinely new row (gap F's counting rule); a growth that only fills in a previously-unknown
    size (pre/post tokens, model, window) updates the existing row in place instead of adding a
    second one — a reader that re-emits the same compaction on every call (Codex) must not
    duplicate it once its post size becomes known."""
    existing = conn.execute(
        'SELECT 1 FROM compactions WHERE client=? AND session_id=? AND at=?',
        (client, session_id, compaction.at)).fetchone()
    if existing is None:
        conn.execute("""
            INSERT INTO compactions(client, session_id, at, trigger_kind, pre_tokens, post_tokens, model, window_size)
            VALUES(?,?,?,?,?,?,?,?)
        """, (client, session_id, compaction.at, compaction.trigger, compaction.pre_tokens,
              compaction.post_tokens, compaction.model, compaction.window))
        return True
    conn.execute("""
        UPDATE compactions SET
            trigger_kind=COALESCE(trigger_kind, ?), pre_tokens=COALESCE(pre_tokens, ?),
            post_tokens=COALESCE(post_tokens, ?), model=COALESCE(model, ?), window_size=COALESCE(window_size, ?)
        WHERE client=? AND session_id=? AND at=?
    """, (compaction.trigger, compaction.pre_tokens, compaction.post_tokens, compaction.model, compaction.window,
          client, session_id, compaction.at))
    return False


def insert_checkpoint(conn, client, session_id, turn_id, at, text, context_tokens, missing_fields, *, refresh=False):
    """Store one checkpoint per turn. A reader may refresh an older projection with
    a valid authoritative block. Repeated reads of the same block are a no-op."""
    cursor = conn.execute("""
        INSERT INTO checkpoints(client, session_id, at, text, state, turn_id, context_tokens, missing_fields_json)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(client, session_id, turn_id) DO UPDATE SET
            at=excluded.at, text=excluded.text, missing_fields_json=excluded.missing_fields_json,
            context_tokens=CASE
                WHEN excluded.client='agy' THEN excluded.context_tokens
                ELSE COALESCE(excluded.context_tokens, checkpoints.context_tokens)
            END
        WHERE ? AND COALESCE(excluded.at, 0) >= COALESCE(checkpoints.at, 0)
          AND (
              excluded.text != checkpoints.text
              OR (
                  excluded.client = 'agy'
                  AND (
                      COALESCE(excluded.at, 0) > COALESCE(checkpoints.at, 0)
                      OR excluded.context_tokens IS NOT checkpoints.context_tokens
                  )
              )
          )
    """, (client, session_id, at, _sanitize_text(text), 'received', turn_id, context_tokens,
          json.dumps(list(missing_fields or [])), refresh))
    return cursor.rowcount != 0


def insert_after_compaction_delivery(conn, client, session_id, at, num_bytes, compaction_at=None):
    """D13 (native, round 2): one row per time the after-compaction text was actually handed to
    a session, never deduplicated -- each delivery is its own event, not a state."""
    conn.execute(
        'INSERT INTO after_compaction_deliveries(client, session_id, at, bytes, compaction_at) VALUES(?,?,?,?,?)',
        (client, session_id, at, num_bytes, compaction_at))


def mark_import_incomplete(conn, client, session_id, at):
    """Task item 7: records that the most recent read of this session's own file stopped at the
    reader's own `deadline` before reaching everything newly available."""
    conn.execute("""
        INSERT INTO incomplete_imports(client, session_id, at) VALUES(?,?,?)
        ON CONFLICT(client, session_id) DO UPDATE SET at=excluded.at
    """, (client, session_id, at))


def clear_import_incomplete(conn, client, session_id):
    conn.execute('DELETE FROM incomplete_imports WHERE client=? AND session_id=?', (client, session_id))


def import_incomplete(conn, client, session_id):
    return conn.execute('SELECT 1 FROM incomplete_imports WHERE client=? AND session_id=?',
                        (client, session_id)).fetchone() is not None


def record_finding(catalog_conn, client, path, kind, detail, at):
    exists = catalog_conn.execute(
        'SELECT 1 FROM findings WHERE client=? AND path=? AND kind=? AND detail=?', (client, path, kind, detail)).fetchone()
    if not exists:
        catalog_conn.execute('INSERT INTO findings(client, path, kind, detail, at) VALUES(?,?,?,?,?)',
                             (client, path, kind, detail, at))


def get_file_state(catalog_conn, client, path, session_id, project_root):
    # Keyed by session, not only by path: OpenCode's one database holds every session, so an
    # unchanged inode/size must still let an unseen session_id through.
    row = catalog_conn.execute('SELECT * FROM files WHERE client=? AND path=? AND session_id=? AND project_root=?',
                               (client, str(path), session_id, str(project_root))).fetchone()
    return dict(row) if row else None


def put_file_state(catalog_conn, client, path, project_root, kind, session_id, inode, size, cursor, status, now,
                   working_dir=None, own_belongs=None):
    """`own_belongs` (review finding 1) is the ONE piece of evidence `_import_entry`'s own
    worktree-removal fallback may ever trust: `True`/`False` when this call's own live
    resolution of the session's working directory reached a definite answer this round (written
    through, overwriting whatever was there), or `None` when it could not decide at all (the
    existing stored value, including a genuine earlier `True`, is preserved rather than
    overwritten with "unknown") -- never conflated with `status`, which is written the same way
    regardless of whether the directory itself ever belonged here."""
    own_belongs_value = None if own_belongs is None else int(bool(own_belongs))
    catalog_conn.execute("""
        INSERT INTO files(client, path, session_id, project_root, kind, inode, size, cursor, status, last_scanned_at, working_dir, own_belongs)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(client, path, session_id, project_root) DO UPDATE SET
            inode=excluded.inode, size=excluded.size,
            cursor=excluded.cursor, status=excluded.status, last_scanned_at=excluded.last_scanned_at,
            working_dir=COALESCE(excluded.working_dir, working_dir),
            own_belongs=COALESCE(excluded.own_belongs, own_belongs)
    """, (client, str(path), session_id, str(project_root), kind, inode, size,
          json.dumps(cursor) if cursor is not None else None, status, now, working_dir, own_belongs_value))


def retire_compressed_predecessor(catalog_conn, client, path, session_id, project_root):
    """Milestone review 7, finding 1: Codex compresses a rollout by renaming `X.jsonl` to
    `X.jsonl.zst`, in place on disk -- the same session, the same content, read normally by
    `codex_reader.py`'s own `.zst` branch. The catalog keys a row by its own exact `path` string,
    though, so the moment discovery finds the new name it writes a BRAND NEW row for it; the old
    `X.jsonl` row is never found (nothing on disk still answers to that exact path) and so never
    updated again, frozen forever at whatever `last_scanned_at` it last had -- nothing deletes a
    catalog row for a vanished path except `recall forget` (`forget_project`, the only other
    `DELETE FROM files` in this module). Two rows then exist for what is really the one rollout:
    `_session_fully_read_this_rebuild`'s own count of "every known file of the session" never
    again equals "every one read this round", so a `--rebuild` restores this session's whole
    snapshot every time, forever -- the exact stale-row problem `_session_fully_read_this_
    rebuild` itself closed (milestone review 6, finding 1) for every OTHER session, reopened
    for a compressed one. Called whenever `path` ends in `.zst`, before the unchanged-inode/size
    skip check even runs (so a plain, non-rebuild import retires the old row too, not only a
    rebuild).

    Milestone review 8, finding 1 (review's own `rev/f16.py`): a plain `DELETE` alone throws away
    the predecessor row's own `own_belongs`/`working_dir`/`status` -- the only recorded evidence,
    for a Codex session whose own working directory was a linked worktree later removed, that
    `importer._belongs`'s live resolution once reached a confident `True` for THIS exact file
    (`_import_entry_body`'s own e10 fallback, task A3). A worktree is normally removed long before
    its rollout is ever compressed, so by the time the `.zst` successor is first read, its own
    live resolution can no longer decide at all (the worktree is gone) and has no history of its
    own to fall back on yet -- the predecessor's history was the only copy, and a plain delete lost
    it outright, re-dropping the same session a `--rebuild` was already fixed not to drop (review
    6). The predecessor's `kind`/`status`/`working_dir`/`own_belongs` are read first and copied
    into the successor's own row (created now if this is the `.zst` path's first appearance) with
    `COALESCE(<successor's existing value>, <predecessor's value>)` -- the successor's own,
    already-persisted finding always wins over whatever came from the file it replaced; the
    predecessor's value only ever fills a gap, never overwrites a value the successor's own
    resolution already set. This is what makes the e10 fallback's own `historical.get('own_belongs')
    == 1` check (read right after this call returns) see the predecessor's confident finding on the
    successor's first read, and what makes `put_file_state`'s own `COALESCE(excluded.own_belongs,
    own_belongs)` keep it from then on, across every later call this same row ever receives.

    Deletes the row for the matching uncompressed path (`path` with `.zst` stripped), for this
    exact client/session/project, if one still exists. A no-op once already retired, or for a
    session this client never had an uncompressed row for at all."""
    if not str(path).endswith('.zst'):
        return
    uncompressed = str(path)[:-len('.zst')]
    predecessor = catalog_conn.execute(
        'SELECT kind, status, working_dir, own_belongs FROM files '
        'WHERE client=? AND path=? AND session_id=? AND project_root=?',
        (client, uncompressed, session_id, str(project_root))).fetchone()
    if predecessor is not None and (predecessor['status'] is not None
                                     or predecessor['working_dir'] is not None
                                     or predecessor['own_belongs'] is not None):
        catalog_conn.execute("""
            INSERT INTO files(client, path, session_id, project_root, kind, status, working_dir, own_belongs)
            VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(client, path, session_id, project_root) DO UPDATE SET
                status=COALESCE(status, excluded.status),
                working_dir=COALESCE(working_dir, excluded.working_dir),
                own_belongs=COALESCE(own_belongs, excluded.own_belongs)
        """, (client, str(path), session_id, str(project_root), predecessor['kind'] or 'session',
              predecessor['status'], predecessor['working_dir'], predecessor['own_belongs']))
    catalog_conn.execute(
        'DELETE FROM files WHERE client=? AND path=? AND session_id=? AND project_root=?',
        (client, uncompressed, session_id, str(project_root)))


def forget_project(catalog_conn, project_root):
    """Removes this project's own rows from the catalog -- the `files` cursor/status cache,
    its `prompt_history_seen` dedup keys, and its `projects` registration -- so that a later
    `recall import` re-scans every client file from scratch instead of finding every one of
    them still marked 'complete'/'unrelated' from before `recall forget` and skipping all of
    them (task item 3: "forget --yes followed by import gives the same store as a first
    import"; the defect this fixes left the catalog's own rows in place, so the freshly empty
    project database stayed empty until `--rebuild` forced a re-derive)."""
    project_root = str(project_root)
    catalog_conn.execute('DELETE FROM files WHERE project_root=?', (project_root,))
    catalog_conn.execute('DELETE FROM prompt_history_seen WHERE project_root=?', (project_root,))
    catalog_conn.execute('DELETE FROM codex_checkpoint_replays WHERE project_root=?', (project_root,))
    catalog_conn.execute('DELETE FROM agy_loose_matches WHERE project_root=?', (project_root,))
    catalog_conn.execute('DELETE FROM agy_bound_matches WHERE project_root=?', (project_root,))
    catalog_conn.execute('DELETE FROM known_workspaces WHERE project_root=?', (project_root,))
    if _table_exists(catalog_conn, 'known_worktree_turns'):
        catalog_conn.execute('DELETE FROM known_worktree_turns WHERE project_root=?', (project_root,))
    if _table_exists(catalog_conn, 'agy_loose_matches_legacy'):
        catalog_conn.execute('DELETE FROM agy_loose_matches_legacy WHERE project_root=?', (project_root,))
    catalog_conn.execute('DELETE FROM adoptions WHERE project_root=?', (project_root,))
    catalog_conn.execute('DELETE FROM projects WHERE root=?', (project_root,))


def record_adoption(catalog_conn, project_root, client, session_id, from_client, from_session_id, at):
    """Records that `client`/`session_id` works from the hand-off of
    `from_client`/`from_session_id`, as `recall resume --adopt` found it at time `at`. One row per
    adopting session: a later adoption replaces the earlier one. No client file can re-derive
    this fact, so it lives in the catalog, which a rebuild of the project store leaves alone."""
    catalog_conn.execute(
        'INSERT INTO adoptions(project_root, client, session_id, from_client, from_session_id, at) '
        'VALUES(?,?,?,?,?,?) ON CONFLICT(client, session_id) DO UPDATE SET '
        'project_root=excluded.project_root, from_client=excluded.from_client, '
        'from_session_id=excluded.from_session_id, at=excluded.at',
        (str(project_root), client, session_id, from_client, from_session_id, at))


def adoption_for(catalog_conn, project_root, client, session_id):
    """The adoption row (`from_client`, `from_session_id`, `at`) of `client`/`session_id` in
    this project, or None. The adopted session's records live in the project's own store, so a
    row recorded under another project root is not this project's to read."""
    return catalog_conn.execute(
        'SELECT from_client, from_session_id, at FROM adoptions '
        'WHERE client=? AND session_id=? AND project_root=?',
        (client, session_id, str(project_root))).fetchone()


def get_codex_checkpoint_replay(conn, root, session_id, path):
    return conn.execute(
        'SELECT * FROM codex_checkpoint_replays WHERE project_root=? AND session_id=? AND path=?',
        (str(root), session_id, path),
    ).fetchone()


def put_codex_checkpoint_replay(conn, root, session_id, path, inode, size, version, cursor, complete):
    position = cursor['raw_offset'] if cursor['raw_offset'] is not None else cursor['zst_line_index']
    conn.execute(
        """
        INSERT INTO codex_checkpoint_replays(project_root, session_id, path, version, inode,
                                             size, position, cursor, complete)
        VALUES(?,?,?,?,?,?,?,?,?)
        ON CONFLICT(project_root, session_id, path) DO UPDATE SET
            version=excluded.version, inode=excluded.inode, size=excluded.size, position=excluded.position,
            cursor=excluded.cursor, complete=excluded.complete
        WHERE excluded.version != codex_checkpoint_replays.version
           OR excluded.inode != codex_checkpoint_replays.inode
           OR excluded.position >= codex_checkpoint_replays.position
        """,
        (str(root), session_id, path, version, inode, size, position, json.dumps(cursor), complete),
    )


def files_for_session(catalog_conn, project_root, client, session_id):
    return catalog_conn.execute(
        'SELECT * FROM files WHERE client=? AND session_id=? AND project_root=? ORDER BY path DESC',
        (client, session_id, str(project_root)),
    ).fetchall()


def files_for_project(catalog_conn, project_root):
    rows = catalog_conn.execute('SELECT * FROM files WHERE project_root=?', (str(project_root),)).fetchall()
    return [dict(row) for row in rows]


def prompt_seen(catalog_conn, client, key, project_root):
    return catalog_conn.execute('SELECT 1 FROM prompt_history_seen WHERE client=? AND key=? AND project_root=?',
                                (client, key, str(project_root))).fetchone() is not None


def mark_prompt_seen(catalog_conn, client, key, project_root):
    catalog_conn.execute('INSERT OR IGNORE INTO prompt_history_seen(client, key, project_root) VALUES(?,?,?)',
                         (client, key, str(project_root)))


def record_agy_loose_match(catalog_conn, project_root, session_id, msg_id, matched_at):
    """Record the matched loose history entry timestamp for rebuild/recovery disambiguation."""
    if not msg_id:
        return
    catalog_conn.execute(
        'INSERT OR REPLACE INTO agy_loose_matches(project_root, session_id, msg_id, matched_at) VALUES(?,?,?,?)',
        (str(project_root), session_id, msg_id, matched_at),
    )


def agy_loose_match_ats(catalog_conn, project_root, session_id=None):
    """Return recorded loose history timestamps keyed by `msg_id` or `(session_id, msg_id)`."""
    if catalog_conn is None or not _table_exists(catalog_conn, 'agy_loose_matches'):
        return {}
    if session_id is not None:
        rows = catalog_conn.execute(
            'SELECT msg_id, matched_at FROM agy_loose_matches WHERE project_root=? AND session_id=?',
            (str(project_root), session_id),
        ).fetchall()
        return {row[0]: row[1] for row in rows}
    rows = catalog_conn.execute(
        'SELECT session_id, msg_id, matched_at FROM agy_loose_matches WHERE project_root=?',
        (str(project_root),),
    ).fetchall()
    return {(row[0], row[1]): row[2] for row in rows}


def agy_loose_legacy_match_ats(catalog_conn, project_root, session_id=None):
    """Return unmigrated legacy loose timestamps keyed by `reference` or `(session_id, reference)`."""
    if catalog_conn is None or not _table_exists(catalog_conn, 'agy_loose_matches_legacy'):
        return {}
    if session_id is not None:
        rows = catalog_conn.execute(
            'SELECT reference, matched_at FROM agy_loose_matches_legacy WHERE project_root=? AND session_id=?',
            (str(project_root), session_id),
        ).fetchall()
        return {row[0]: row[1] for row in rows}
    rows = catalog_conn.execute(
        'SELECT session_id, reference, matched_at FROM agy_loose_matches_legacy WHERE project_root=?',
        (str(project_root),),
    ).fetchall()
    return {(row[0], row[1]): row[2] for row in rows}


def record_agy_bound_match(catalog_conn, project_root, session_id, msg_id, reference):
    """Record an issued session-bound reference for an `agy` transcript message."""
    if catalog_conn is None or not msg_id or not reference or str(msg_id).startswith('hist-'):
        return
    catalog_conn.execute(
        'INSERT OR REPLACE INTO agy_bound_matches(project_root, session_id, msg_id, reference) VALUES(?,?,?,?)',
        (str(project_root), session_id, msg_id, reference),
    )


def agy_bound_match_refs(catalog_conn, session_id):
    """Return unambiguous `{msg_id: reference}` pins across active projects for `session_id`."""
    if catalog_conn is None or not _table_exists(catalog_conn, 'agy_bound_matches'):
        return {}
    rows = catalog_conn.execute(
        'SELECT msg_id, reference FROM agy_bound_matches WHERE session_id=?',
        (session_id,),
    ).fetchall()
    refs_by_msg = {}
    msgs_by_ref = {}
    for msg_id, ref in rows:
        refs_by_msg.setdefault(msg_id, set()).add(ref)
        msgs_by_ref.setdefault(ref, set()).add(msg_id)
    return {
        msg_id: next(iter(refs))
        for msg_id, refs in refs_by_msg.items()
        if len(refs) == 1 and len(msgs_by_ref[next(iter(refs))]) == 1
    }


def record_known_workspace(catalog_conn, session_id, workspace_path, project_root,
                           is_worktree=False, replace=False):
    """Remember a live `(session_id, workspace_path) -> project_root` mapping for worktree rebuilds."""
    if catalog_conn is None or not session_id or not workspace_path or not project_root:
        return
    verb = 'INSERT OR REPLACE' if replace else 'INSERT OR IGNORE'
    norm = os.path.normpath(str(workspace_path))
    root = str(project_root)
    wt_flag = 1 if is_worktree else 0
    catalog_conn.execute(
        f'{verb} INTO known_workspaces(session_id, workspace_path, project_root, is_worktree) VALUES(?,?,?,?)',
        (session_id, norm, root, wt_flag),
    )
    if os.path.exists(norm):
        real = os.path.realpath(norm)
        if real != norm:
            catalog_conn.execute(
                f'{verb} INTO known_workspaces(session_id, workspace_path, project_root, is_worktree) VALUES(?,?,?,?)',
                (session_id, real, root, wt_flag),
            )


def known_workspace_entry(catalog_conn, session_id, workspace_path):
    """Return `(project_root, is_worktree)` for exact `(session_id, workspace_path)` only."""
    if catalog_conn is None or not session_id or not workspace_path or not _table_exists(catalog_conn, 'known_workspaces'):
        return None
    norm = os.path.normpath(str(workspace_path))
    candidates = [norm]
    if os.path.exists(norm):
        real = os.path.realpath(norm)
        if real != norm:
            candidates.append(real)
    for key in candidates:
        row = catalog_conn.execute(
            'SELECT project_root, is_worktree FROM known_workspaces WHERE session_id=? AND workspace_path=?',
            (session_id, key),
        ).fetchone()
        if row is not None:
            return (row[0], bool(row[1]))
    return None


def known_workspace_match(catalog_conn, session_id, workspace_path):
    """Return `(matched_workspace_path, project_root, is_worktree)` for exact path or ancestor."""
    if catalog_conn is None or not session_id or not workspace_path or not _table_exists(catalog_conn, 'known_workspaces'):
        return None
    norm = os.path.normpath(str(workspace_path))
    row = catalog_conn.execute(
        'SELECT workspace_path, project_root, is_worktree FROM known_workspaces '
        'WHERE session_id=? AND workspace_path=?',
        (session_id, norm),
    ).fetchone()
    if row is not None:
        return (row[0], row[1], bool(row[2]))
    for parent in Path(norm).parents:
        parent_str = str(parent)
        if not parent_str or parent_str == os.sep:
            continue
        row = catalog_conn.execute(
            'SELECT workspace_path, project_root, is_worktree FROM known_workspaces '
            'WHERE session_id=? AND workspace_path=?',
            (session_id, parent_str),
        ).fetchone()
        if row is not None:
            return (row[0], row[1], bool(row[2]))
    return None


def known_workspace_project(catalog_conn, session_id, workspace_path):
    """Return a recorded project root for `(session_id, workspace_path)` or its ancestors."""
    matched = known_workspace_match(catalog_conn, session_id, workspace_path)
    return matched[1] if matched is not None else None


def _rekey_catalog_project(catalog_conn, old_root, target_root):
    for table in (
        'files',
        'prompt_history_seen',
        'codex_checkpoint_replays',
        'agy_loose_matches',
        'agy_bound_matches',
        'known_workspaces',
        'known_worktree_turns',
        'agy_loose_matches_legacy',
        'adoptions',
    ):
        if not _table_exists(catalog_conn, table):
            continue
        catalog_conn.execute(f'UPDATE OR IGNORE {table} SET project_root=? WHERE project_root=?', (target_root, old_root))
        catalog_conn.execute(f'DELETE FROM {table} WHERE project_root=?', (old_root,))
    catalog_conn.execute('DELETE FROM projects WHERE root=?', (old_root,))


def _disambiguate_consolidated_reference(conn, client, session_id, msg_id, reserved_refs=None):
    """Return an unused `op-` reference when merging a distinct colliding message."""
    reserved = reserved_refs or ()
    candidate = 'op-' + hashlib.sha256(f'{client}:{session_id}:msg:{msg_id}'.encode()).hexdigest()[:10]
    suffix = 0
    while candidate in reserved or reference_taken(conn, candidate, client, session_id, msg_id):
        suffix += 1
        candidate = 'op-' + hashlib.sha256(
            f'{client}:{session_id}:msg:{msg_id}:merge:{suffix}'.encode()
        ).hexdigest()[:10]
    return candidate


def _read_legacy_consolidation_rows(old_conn, old_root):
    """Collect live and interrupted-rebuild recovery rows from `old_conn`."""
    sessions = [dict(r) for r in old_conn.execute('SELECT * FROM sessions').fetchall()]
    turns = [dict(r) for r in old_conn.execute('SELECT * FROM turns').fetchall()]
    messages = [dict(r) for r in old_conn.execute('SELECT * FROM messages').fetchall()]
    compactions = [dict(r) for r in old_conn.execute('SELECT * FROM compactions').fetchall()]
    checkpoints = [dict(r) for r in old_conn.execute('SELECT * FROM checkpoints').fetchall()]
    after_compaction_deliveries = [
        dict(r) for r in old_conn.execute('SELECT * FROM after_compaction_deliveries').fetchall()
    ]

    msg_by_id = {(r['client'], r['session_id'], r['msg_id']): r for r in messages}
    if _table_exists(old_conn, '_layout_migration_preserved_extra'):
        delivery_by_key = {(r['client'], r['session_id'], r['at']): r for r in after_compaction_deliveries}
        for table_name, row_json in old_conn.execute(
            'SELECT table_name, row_json FROM _layout_migration_preserved_extra'
        ).fetchall():
            row = json.loads(row_json)
            if table_name == 'turns':
                turns.append(row)
            elif table_name == 'messages':
                key = (row['client'], row['session_id'], row['msg_id'])
                if key not in msg_by_id:
                    row.setdefault('reconciled_to', None)
                    row.setdefault('incomplete', 0)
                    msg_by_id[key] = row
                    messages.append(row)
                else:
                    msg = msg_by_id[key]
                    if msg.get('turn_id') is None and row.get('turn_id') is not None:
                        msg['turn_id'] = row['turn_id']
                    if msg.get('at') is None and row.get('at') is not None:
                        msg['at'] = row['at']
                    if not msg.get('text') and row.get('text'):
                        msg['text'] = row['text']
                    if row.get('origin') == 'operator' and msg.get('origin') != 'operator':
                        msg['origin'] = 'operator'
                        msg['origin_rule'] = row.get('origin_rule')
                    if msg.get('reference') is None and row.get('reference') is not None:
                        msg['reference'] = row['reference']
                    if row.get('state') in ('reconciled', 'nothing-durable') and msg.get('state') not in ('reconciled', 'nothing-durable'):
                        msg['state'] = row['state']
                        msg['reconciled_to'] = row.get('reconciled_to')
                    elif msg.get('state') is None and row.get('state') is not None:
                        msg['state'] = row['state']
                        msg['reconciled_to'] = row.get('reconciled_to')
                    if not row.get('incomplete'):
                        msg['incomplete'] = 0
            elif table_name == 'compactions':
                compactions.append(row)
            elif table_name == 'checkpoints':
                row.setdefault('turn_id', '')
                row.setdefault('context_tokens', None)
                row.setdefault('missing_fields_json', None)
                checkpoints.append(row)
            elif table_name == 'after_compaction_deliveries':
                key = (row['client'], row['session_id'], row['at'])
                if key not in delivery_by_key:
                    delivery_by_key[key] = row
                    after_compaction_deliveries.append(row)
                else:
                    dlv = delivery_by_key[key]
                    for col in ('bytes', 'compaction_at'):
                        if dlv.get(col) is None and row.get(col) is not None:
                            dlv[col] = row[col]

    unmatched_preserved = []
    if _table_exists(old_conn, '_layout_migration_preserved'):
        for p_row in old_conn.execute(
            'SELECT client, session_id, msg_id, reference, state, reconciled_to, origin, origin_rule '
            'FROM _layout_migration_preserved'
        ).fetchall():
            key = (p_row['client'], p_row['session_id'], p_row['msg_id'])
            if key in msg_by_id:
                msg = msg_by_id[key]
                if p_row['origin'] == 'operator' and msg['origin'] != 'operator':
                    msg['origin'] = 'operator'
                    msg['origin_rule'] = p_row['origin_rule']
                if msg['reference'] is None and p_row['reference'] is not None:
                    msg['reference'] = p_row['reference']
                if p_row['state'] in ('reconciled', 'nothing-durable') and msg['state'] not in ('reconciled', 'nothing-durable'):
                    msg['state'] = p_row['state']
                    msg['reconciled_to'] = p_row['reconciled_to']
            else:
                unmatched_preserved.append(dict(p_row))

    seen_sessions = {(r['client'], r['session_id']) for r in sessions}
    session_times = {}
    for seq, fields in (
        (messages, ('at',)),
        (turns, ('started_at', 'ended_at')),
        (checkpoints, ('at',)),
        (compactions, ('at',)),
        (after_compaction_deliveries, ('at',)),
    ):
        for r in seq:
            key = (r['client'], r['session_id'])
            if key in seen_sessions:
                continue
            vals = [r[f] for f in fields if r.get(f) is not None]
            if key not in session_times:
                session_times[key] = [min(vals) if vals else None, max(vals) if vals else None]
            elif vals:
                cur_first, cur_last = session_times[key]
                session_times[key] = [
                    min(cur_first, *vals) if cur_first is not None else min(vals),
                    max(cur_last, *vals) if cur_last is not None else max(vals),
                ]
    for (c, sid), (first_at, last_at) in session_times.items():
        sessions.append({
            'client': c, 'session_id': sid, 'working_dir': old_root, 'front_end': None, 'model': None,
            'first_at': first_at, 'last_at': last_at, 'last_context_tokens': None,
            'last_context_window': None, 'name': None,
        })
    return {
        'sessions': sessions, 'turns': turns, 'messages': messages, 'compactions': compactions,
        'checkpoints': checkpoints,
        'after_compaction_deliveries': after_compaction_deliveries,
        'unmatched_preserved': unmatched_preserved,
    }


def _merge_existing_target_message(target_conn, existing, row, reserved_refs=None):
    """Merge legacy/preserved metadata, classification, reference and state onto an existing `target_conn` row."""
    reserved = reserved_refs or ()
    row_d = dict(row)
    promoted_to_operator = (row_d['origin'] == 'operator' and existing['origin'] != 'operator')
    target_origin = 'operator' if promoted_to_operator else existing['origin']
    target_origin_rule = row_d['origin_rule'] if promoted_to_operator else existing['origin_rule']
    target_turn_id = existing['turn_id'] if existing['turn_id'] is not None else row_d.get('turn_id')
    target_at = existing['at'] if existing['at'] is not None else row_d.get('at')
    target_text = existing['text'] if existing['text'] else (row_d.get('text') or existing['text'])
    target_incomplete = (
        0 if (existing['incomplete'] and ('incomplete' in row_d) and not row_d['incomplete']) else existing['incomplete']
    )
    target_ref = existing['reference']
    if target_ref is None and row_d['reference'] is not None:
        if row_d['reference'] in reserved or reference_taken(
            target_conn, row_d['reference'], row_d['client'], row_d['session_id'], row_d['msg_id']
        ):
            target_ref = _disambiguate_consolidated_reference(
                target_conn, row_d['client'], row_d['session_id'], row_d['msg_id'], reserved_refs=reserved
            )
        else:
            target_ref = row_d['reference']
    if row_d['state'] in ('reconciled', 'nothing-durable') and existing['state'] not in ('reconciled', 'nothing-durable'):
        target_state, target_reconciled_to = row_d['state'], row_d['reconciled_to']
    elif promoted_to_operator and existing['state'] not in ('reconciled', 'nothing-durable') and row_d['state'] is not None:
        target_state, target_reconciled_to = row_d['state'], row_d['reconciled_to']
    elif existing['state'] is None and row_d.get('state') is not None:
        target_state, target_reconciled_to = row_d['state'], row_d['reconciled_to']
    else:
        target_state, target_reconciled_to = existing['state'], existing['reconciled_to']
    if (
        target_turn_id, target_at, target_text, target_origin, target_origin_rule,
        target_ref, target_state, target_reconciled_to, target_incomplete,
    ) != (
        existing['turn_id'], existing['at'], existing['text'], existing['origin'],
        existing['origin_rule'], existing['reference'], existing['state'],
        existing['reconciled_to'], existing['incomplete'],
    ):
        target_conn.execute(
            'UPDATE messages SET turn_id=?, at=?, text=?, origin=?, origin_rule=?, '
            'reference=?, state=?, reconciled_to=?, incomplete=? '
            'WHERE client=? AND session_id=? AND msg_id=?',
            (target_turn_id, target_at, target_text, target_origin, target_origin_rule,
             target_ref, target_state, target_reconciled_to, target_incomplete,
             row_d['client'], row_d['session_id'], row_d['msg_id']),
        )
    return target_origin, 1 if target_origin == 'operator' else 0, target_ref


def _sync_target_search_entry(target_conn, s_client, s_sess_id, s_msg_id, s_origin, s_is_op, s_ref):
    """Ensure `target_conn.search` has an entry matching the merged `messages` row."""
    locator = f'{s_client}:{s_sess_id}:msg:{s_msg_id}'
    msg_row = target_conn.execute(
        'SELECT text, at FROM messages WHERE client=? AND session_id=? AND msg_id=?',
        (s_client, s_sess_id, s_msg_id),
    ).fetchone()
    existing_s = target_conn.execute(
        'SELECT text, at, origin, is_operator, reference FROM search WHERE locator=?',
        (locator,),
    ).fetchone()
    if existing_s is None:
        if msg_row is not None:
            target_conn.execute(
                'INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
                'VALUES(?,?,?,?,?,?,?,?)',
                (msg_row['text'], locator, s_client, s_sess_id, msg_row['at'], s_origin, s_is_op, s_ref),
            )
        return
    target_text = msg_row['text'] if msg_row is not None else existing_s['text']
    target_at = msg_row['at'] if msg_row is not None else existing_s['at']
    if (existing_s['text'], existing_s['at'], existing_s['origin'], existing_s['is_operator'], existing_s['reference']) != (
        target_text, target_at, s_origin, s_is_op, s_ref
    ):
        target_conn.execute(
            'UPDATE search SET text=?, at=?, origin=?, is_operator=?, reference=? WHERE locator=?',
            (target_text, target_at, s_origin, s_is_op, s_ref, locator),
        )


def _upsert_consolidated_session(target_conn, row):
    """Insert or enrich a session row without discarding populated target fields."""
    target_conn.execute(
        'INSERT INTO sessions(client, session_id, working_dir, front_end, model, '
        'first_at, last_at, last_context_tokens, last_context_window, name) '
        'VALUES(?,?,?,?,?,?,?,?,?,?) '
        'ON CONFLICT(client, session_id) DO UPDATE SET '
        'working_dir=COALESCE(sessions.working_dir, excluded.working_dir), '
        'front_end=COALESCE(sessions.front_end, excluded.front_end), '
        'model=COALESCE(sessions.model, excluded.model), '
        'first_at=CASE '
        '    WHEN sessions.first_at IS NULL THEN excluded.first_at '
        '    WHEN excluded.first_at IS NULL THEN sessions.first_at '
        '    ELSE MIN(sessions.first_at, excluded.first_at) '
        'END, '
        'last_at=CASE '
        '    WHEN sessions.last_at IS NULL THEN excluded.last_at '
        '    WHEN excluded.last_at IS NULL THEN sessions.last_at '
        '    ELSE MAX(sessions.last_at, excluded.last_at) '
        'END, '
        'last_context_tokens=COALESCE(sessions.last_context_tokens, excluded.last_context_tokens), '
        'last_context_window=COALESCE(sessions.last_context_window, excluded.last_context_window), '
        'name=COALESCE(sessions.name, excluded.name)',
        (row['client'], row['session_id'], row['working_dir'], row['front_end'], row['model'],
         row['first_at'], row['last_at'], row['last_context_tokens'],
         row['last_context_window'], row['name']),
    )


def _upsert_consolidated_turn(target_conn, row):
    """Insert or enrich a turn row, preferring completed answers/logs over incomplete partials."""
    target_conn.execute(
        'INSERT INTO turns(client, session_id, turn_id, started_at, ended_at, '
        'final_answer, files_json, commands_json) VALUES(?,?,?,?,?,?,?,?) '
        'ON CONFLICT(client, session_id, turn_id) DO UPDATE SET '
        'started_at=CASE '
        '    WHEN turns.started_at IS NULL THEN excluded.started_at '
        '    WHEN excluded.started_at IS NULL THEN turns.started_at '
        '    ELSE MIN(turns.started_at, excluded.started_at) '
        'END, '
        'ended_at=CASE '
        '    WHEN turns.ended_at IS NULL THEN excluded.ended_at '
        '    WHEN excluded.ended_at IS NULL THEN turns.ended_at '
        '    ELSE MAX(turns.ended_at, excluded.ended_at) '
        'END, '
        "final_answer=CASE "
        "    WHEN excluded.final_answer IS NOT NULL AND excluded.final_answer != '' AND ("
        "        turns.final_answer IS NULL OR turns.final_answer = '' "
        "        OR (turns.ended_at IS NULL AND excluded.ended_at IS NOT NULL) "
        "        OR (turns.ended_at IS NOT NULL AND excluded.ended_at IS NOT NULL AND excluded.ended_at > turns.ended_at) "
        "        OR (turns.ended_at IS NULL AND excluded.ended_at IS NULL AND length(excluded.final_answer) > length(turns.final_answer))"
        "    ) THEN excluded.final_answer "
        "    ELSE COALESCE(NULLIF(turns.final_answer, ''), excluded.final_answer) "
        "END, "
        "files_json=CASE "
        "    WHEN excluded.files_json IS NOT NULL AND excluded.files_json != '[]' AND excluded.files_json != '' AND ("
        "        turns.files_json IS NULL OR turns.files_json = '[]' OR turns.files_json = '' "
        "        OR (turns.ended_at IS NULL AND excluded.ended_at IS NOT NULL) "
        "        OR (turns.ended_at IS NOT NULL AND excluded.ended_at IS NOT NULL AND excluded.ended_at > turns.ended_at)"
        "    ) THEN excluded.files_json "
        "    ELSE COALESCE(NULLIF(NULLIF(turns.files_json, '[]'), ''), excluded.files_json) "
        "END, "
        "commands_json=CASE "
        "    WHEN excluded.commands_json IS NOT NULL AND excluded.commands_json != '[]' AND excluded.commands_json != '' AND ("
        "        turns.commands_json IS NULL OR turns.commands_json = '[]' OR turns.commands_json = '' "
        "        OR (turns.ended_at IS NULL AND excluded.ended_at IS NOT NULL) "
        "        OR (turns.ended_at IS NOT NULL AND excluded.ended_at IS NOT NULL AND excluded.ended_at > turns.ended_at)"
        "    ) THEN excluded.commands_json "
        "    ELSE COALESCE(NULLIF(NULLIF(turns.commands_json, '[]'), ''), excluded.commands_json) "
        "END",
        (row['client'], row['session_id'], row['turn_id'], row['started_at'], row['ended_at'],
         row['final_answer'], row['files_json'], row['commands_json']),
    )


def _upsert_consolidated_compaction(target_conn, row):
    """Insert or enrich a compaction row on conflict without losing size/model fields."""
    target_conn.execute(
        'INSERT INTO compactions(client, session_id, at, trigger_kind, pre_tokens, '
        'post_tokens, model, window_size) VALUES(?,?,?,?,?,?,?,?) '
        'ON CONFLICT(client, session_id, at) DO UPDATE SET '
        'trigger_kind=COALESCE(compactions.trigger_kind, excluded.trigger_kind), '
        'pre_tokens=COALESCE(compactions.pre_tokens, excluded.pre_tokens), '
        'post_tokens=COALESCE(compactions.post_tokens, excluded.post_tokens), '
        'model=COALESCE(compactions.model, excluded.model), '
        'window_size=COALESCE(compactions.window_size, excluded.window_size)',
        (row['client'], row['session_id'], row['at'], row['trigger_kind'], row['pre_tokens'],
         row['post_tokens'], row['model'], row['window_size']),
    )


def _checkpoint_missing_fields(raw_json):
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return ['invalid']
    return parsed if isinstance(parsed, list) else ['invalid']


def _checkpoint_is_complete(row):
    from . import checkpoint as _checkpoint
    text = row['text']
    return bool(text) and not _checkpoint_missing_fields(row['missing_fields_json']) and _checkpoint.is_valid_checkpoint(text)


def _upsert_consolidated_checkpoint(target_conn, row):
    """Insert or enrich a checkpoint row on conflict, preferring a valid complete handoff."""
    turn_id = row['turn_id'] or ''
    existing = target_conn.execute(
        'SELECT at, text, state, context_tokens, missing_fields_json FROM checkpoints '
        'WHERE client=? AND session_id=? AND turn_id=?',
        (row['client'], row['session_id'], turn_id),
    ).fetchone()
    if existing is None:
        target_conn.execute(
            'INSERT INTO checkpoints(client, session_id, at, text, state, turn_id, '
            'context_tokens, missing_fields_json) VALUES(?,?,?,?,?,?,?,?)',
            (row['client'], row['session_id'], row['at'], row['text'], row['state'],
             turn_id, row['context_tokens'], row['missing_fields_json']),
        )
        return
    cur_complete = _checkpoint_is_complete(existing)
    new_complete = _checkpoint_is_complete(row)
    cur_missing = _checkpoint_missing_fields(existing['missing_fields_json'])
    new_missing = _checkpoint_missing_fields(row['missing_fields_json'])
    cur_has_text = bool(existing['text'])
    new_has_text = bool(row['text'])
    prefer_new = False
    if new_complete != cur_complete:
        prefer_new = new_complete
    elif new_complete and cur_complete:
        if (row['at'] or 0.0) > (existing['at'] or 0.0):
            prefer_new = True
    elif new_has_text != cur_has_text:
        prefer_new = new_has_text
    elif new_has_text and cur_has_text and len(new_missing) < len(cur_missing):
        prefer_new = True
    chosen = row if prefer_new else existing
    other = existing if prefer_new else row
    same_snapshot = (
        cur_complete == new_complete
        and existing['text'] == row['text']
        and existing['at'] == row['at']
    )
    merged_at = chosen['at'] if chosen['at'] is not None else other['at']
    merged_ctx = (
        chosen['context_tokens']
        if (chosen['context_tokens'] is not None or not same_snapshot)
        else other['context_tokens']
    )
    merged_state = chosen['state'] if chosen['state'] is not None else other['state']
    target_conn.execute(
        'UPDATE checkpoints SET at=?, text=?, state=?, context_tokens=?, missing_fields_json=? '
        'WHERE client=? AND session_id=? AND turn_id=?',
        (merged_at, chosen['text'], merged_state, merged_ctx, chosen['missing_fields_json'],
         row['client'], row['session_id'], turn_id),
    )


def _upsert_consolidated_delivery(target_conn, row):
    """Insert or fill NULL metadata on an after_compaction_deliveries row."""
    existing = target_conn.execute(
        'SELECT bytes, compaction_at FROM after_compaction_deliveries '
        'WHERE client=? AND session_id=? AND at IS ?',
        (row['client'], row['session_id'], row['at']),
    ).fetchone()
    if existing is None:
        target_conn.execute(
            'INSERT INTO after_compaction_deliveries(client, session_id, at, bytes, compaction_at) '
            'VALUES(?,?,?,?,?)',
            (row['client'], row['session_id'], row['at'], row['bytes'], row['compaction_at']),
        )
        return
    merged_bytes = existing['bytes'] if existing['bytes'] is not None else row['bytes']
    merged_cat = existing['compaction_at'] if existing['compaction_at'] is not None else row['compaction_at']
    if (merged_bytes, merged_cat) != (existing['bytes'], existing['compaction_at']):
        target_conn.execute(
            'UPDATE after_compaction_deliveries SET bytes=?, compaction_at=? '
            'WHERE client=? AND session_id=? AND at IS ?',
            (merged_bytes, merged_cat, row['client'], row['session_id'], row['at']),
        )


def _sync_consolidated_turn_search(target_conn, client, session_id, turn_id):
    """Keep the FTS turn entry aligned with the merged `turns` row."""
    t_row = target_conn.execute(
        'SELECT final_answer, ended_at FROM turns WHERE client=? AND session_id=? AND turn_id=?',
        (client, session_id, turn_id),
    ).fetchone()
    if t_row is None or not t_row['final_answer']:
        return
    tloc = f'{client}:{session_id}:turn:{turn_id}'
    existing = target_conn.execute('SELECT text, at FROM search WHERE locator=?', (tloc,)).fetchone()
    if existing is None:
        target_conn.execute(
            'INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
            'VALUES(?,?,?,?,?,?,0,NULL)',
            (t_row['final_answer'], tloc, client, session_id, t_row['ended_at'], 'assistant'),
        )
    elif existing['text'] != t_row['final_answer'] or existing['at'] != t_row['ended_at']:
        target_conn.execute(
            'UPDATE search SET text=?, at=? WHERE locator=?',
            (t_row['final_answer'], t_row['ended_at'], tloc),
        )


def _restore_target_interrupted_rebuild(target_conn, target_root):
    """Restore any pending interrupted `--rebuild` recovery rows on `target_conn` inside its transaction."""
    has_extra = _table_exists(target_conn, '_layout_migration_preserved_extra')
    has_pres = _table_exists(target_conn, '_layout_migration_preserved')
    if not has_extra and not has_pres:
        return set()
    recovered = _read_legacy_consolidation_rows(target_conn, target_root)
    for row in recovered['sessions']:
        _upsert_consolidated_session(target_conn, row)
    for row in recovered['turns']:
        _upsert_consolidated_turn(target_conn, row)
        _sync_consolidated_turn_search(target_conn, row['client'], row['session_id'], row['turn_id'])
    for row in recovered['compactions']:
        _upsert_consolidated_compaction(target_conn, row)
    for row in recovered['checkpoints']:
        _upsert_consolidated_checkpoint(target_conn, row)
    for row in recovered['after_compaction_deliveries']:
        _upsert_consolidated_delivery(target_conn, row)
    for row in recovered['messages']:
        existing = target_conn.execute(
            'SELECT turn_id, at, text, state, reference, origin, origin_rule, reconciled_to, incomplete '
            'FROM messages WHERE client=? AND session_id=? AND msg_id=?',
            (row['client'], row['session_id'], row['msg_id']),
        ).fetchone()
        if existing is not None:
            t_origin, t_is_op, target_ref = _merge_existing_target_message(target_conn, existing, row)
        else:
            target_ref = row['reference']
            if target_ref is not None and reference_taken(
                target_conn, target_ref, row['client'], row['session_id'], row['msg_id']
            ):
                target_ref = _disambiguate_consolidated_reference(
                    target_conn, row['client'], row['session_id'], row['msg_id']
                )
            target_conn.execute(
                'INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, '
                'origin_rule, reference, state, reconciled_to, incomplete) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (row['client'], row['session_id'], row['msg_id'], row['turn_id'], row['at'], row['text'],
                 row['origin'], row['origin_rule'], target_ref, row['state'], row['reconciled_to'],
                 row['incomplete']),
            )
            t_origin, t_is_op = row['origin'], (1 if row['origin'] == 'operator' else 0)
        _sync_target_search_entry(
            target_conn, row['client'], row['session_id'], row['msg_id'], t_origin, t_is_op, target_ref
        )
    if has_extra:
        target_conn.execute('DROP TABLE IF EXISTS _layout_migration_preserved_extra')
    still_unmatched = []
    for p_row in recovered['unmatched_preserved']:
        existing = target_conn.execute(
            'SELECT turn_id, at, text, state, reference, origin, origin_rule, reconciled_to, incomplete '
            'FROM messages WHERE client=? AND session_id=? AND msg_id=?',
            (p_row['client'], p_row['session_id'], p_row['msg_id']),
        ).fetchone()
        if existing is not None:
            t_origin, t_is_op, target_ref = _merge_existing_target_message(target_conn, existing, p_row)
            _sync_target_search_entry(
                target_conn, p_row['client'], p_row['session_id'], p_row['msg_id'], t_origin, t_is_op, target_ref
            )
        else:
            still_unmatched.append(p_row)
    if has_pres:
        if not still_unmatched:
            target_conn.execute('DROP TABLE IF EXISTS _layout_migration_preserved')
            return set()
        target_conn.execute('DELETE FROM _layout_migration_preserved')
        target_conn.executemany(
            'INSERT OR IGNORE INTO _layout_migration_preserved VALUES(?,?,?,?,?,?,?,?)',
            [(r['client'], r['session_id'], r['msg_id'], r['reference'],
              r['state'], r['reconciled_to'], r['origin'], r['origin_rule'])
             for r in still_unmatched],
        )
    return {r['reference'] for r in still_unmatched if r.get('reference') is not None}


def _consolidate_legacy_stores_locked(target_root, alias_roots, env=None, catalog=None):
    """Merge split legacy stores sharing a Git common dir into `target_root` while `_retire_lock` is held."""
    if not alias_roots:
        return
    target_root = str(target_root)
    target_db_path = paths.project_db_path(target_root, env=env, ensure=False)
    for old_root in alias_roots:
        old_root = str(old_root)
        if not old_root or old_root == target_root:
            continue
        old_db_path = paths.project_db_path(old_root, env=env, ensure=False)
        if not old_db_path.exists() or old_db_path == target_db_path:
            continue
        target_conn = open_project_db(target_root, env=env)
        old_conn = open_project_db(old_root, env=env)
        owns_cat = catalog is None
        cat_conn = open_catalog_db(env) if owns_cat else catalog
        started_cat_tx = not cat_conn.in_transaction
        try:
            search_truth = {}
            turn_keys = []
            agy_ref_updates = []
            legacy = _read_legacy_consolidation_rows(old_conn, old_root)
            target_conn.execute('BEGIN IMMEDIATE')
            if started_cat_tx:
                cat_conn.execute('BEGIN IMMEDIATE')
            else:
                cat_conn.execute('SAVEPOINT consolidate_cat')
            target_reserved_refs = _restore_target_interrupted_rebuild(target_conn, target_root)
            for row in legacy['sessions']:
                _upsert_consolidated_session(target_conn, row)
            for row in legacy['turns']:
                _upsert_consolidated_turn(target_conn, row)
                turn_keys.append((row['client'], row['session_id'], row['turn_id']))
            for row in legacy['messages']:
                locator = f"{row['client']}:{row['session_id']}:msg:{row['msg_id']}"
                existing = target_conn.execute(
                    'SELECT turn_id, at, text, state, reference, origin, origin_rule, reconciled_to, incomplete '
                    'FROM messages WHERE client=? AND session_id=? AND msg_id=?',
                    (row['client'], row['session_id'], row['msg_id']),
                ).fetchone()
                if existing is not None:
                    t_origin, t_is_op, target_ref = _merge_existing_target_message(
                        target_conn, existing, row, reserved_refs=target_reserved_refs
                    )
                    search_truth[locator] = (
                        row['client'], row['session_id'], row['msg_id'], t_origin, t_is_op, target_ref
                    )
                    if row['client'] == 'agy' and target_ref is not None and target_ref != row['reference']:
                        agy_ref_updates.append((row['session_id'], row['msg_id'], row['reference'], target_ref))
                    continue
                ref = row['reference']
                target_ref = ref
                if ref is not None:
                    ref_hit = target_conn.execute(
                        'SELECT 1 FROM messages WHERE reference=?',
                        (ref,),
                    ).fetchone()
                    if ref_hit is not None or ref in target_reserved_refs:
                        target_ref = _disambiguate_consolidated_reference(
                            target_conn, row['client'], row['session_id'], row['msg_id'],
                            reserved_refs=target_reserved_refs,
                        )
                        if row['client'] == 'agy':
                            agy_ref_updates.append((row['session_id'], row['msg_id'], ref, target_ref))
                search_truth[locator] = (
                    row['client'], row['session_id'], row['msg_id'],
                    row['origin'], 1 if row['origin'] == 'operator' else 0, target_ref,
                )
                target_conn.execute(
                    'INSERT INTO messages(client, session_id, msg_id, turn_id, at, text, origin, '
                    'origin_rule, reference, state, reconciled_to, incomplete) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                    (row['client'], row['session_id'], row['msg_id'], row['turn_id'], row['at'], row['text'],
                     row['origin'], row['origin_rule'], target_ref, row['state'], row['reconciled_to'],
                     row['incomplete']),
                )
            for p_row in legacy['unmatched_preserved']:
                existing = target_conn.execute(
                    'SELECT turn_id, at, text, state, reference, origin, origin_rule, reconciled_to, incomplete '
                    'FROM messages WHERE client=? AND session_id=? AND msg_id=?',
                    (p_row['client'], p_row['session_id'], p_row['msg_id']),
                ).fetchone()
                if existing is not None:
                    locator = f"{p_row['client']}:{p_row['session_id']}:msg:{p_row['msg_id']}"
                    t_origin, t_is_op, target_ref = _merge_existing_target_message(
                        target_conn, existing, p_row, reserved_refs=target_reserved_refs
                    )
                    search_truth[locator] = (
                        p_row['client'], p_row['session_id'], p_row['msg_id'], t_origin, t_is_op, target_ref
                    )
                    if p_row['client'] == 'agy' and target_ref is not None and target_ref != p_row['reference']:
                        agy_ref_updates.append((p_row['session_id'], p_row['msg_id'], p_row['reference'], target_ref))
                else:
                    target_conn.execute(
                        'CREATE TABLE IF NOT EXISTS _layout_migration_preserved(client TEXT, session_id TEXT, msg_id TEXT, '
                        'reference TEXT, state TEXT, reconciled_to TEXT, origin TEXT, origin_rule TEXT, '
                        'PRIMARY KEY(client, session_id, msg_id))'
                    )
                    target_conn.execute(
                        'INSERT OR IGNORE INTO _layout_migration_preserved VALUES(?,?,?,?,?,?,?,?)',
                        (p_row['client'], p_row['session_id'], p_row['msg_id'], p_row['reference'],
                         p_row['state'], p_row['reconciled_to'], p_row['origin'], p_row['origin_rule']),
                    )
            for row in legacy['compactions']:
                _upsert_consolidated_compaction(target_conn, row)
            for row in legacy['checkpoints']:
                _upsert_consolidated_checkpoint(target_conn, row)
            for row in legacy['after_compaction_deliveries']:
                _upsert_consolidated_delivery(target_conn, row)
            for row in old_conn.execute('SELECT * FROM incomplete_imports').fetchall():
                target_conn.execute(
                    'INSERT OR IGNORE INTO incomplete_imports(client, session_id, at) VALUES(?,?,?)',
                    (row['client'], row['session_id'], row['at']),
                )
            for row in old_conn.execute(
                'SELECT text, locator, client, session_id, at, origin, is_operator, reference FROM search'
            ).fetchall():
                if row['locator'] in search_truth:
                    _, _, _, s_origin, s_is_op, s_ref = search_truth[row['locator']]
                else:
                    s_origin, s_is_op, s_ref = row['origin'], row['is_operator'], row['reference']
                exists = target_conn.execute(
                    'SELECT origin, is_operator, reference FROM search WHERE client=? AND session_id=? AND locator=?',
                    (row['client'], row['session_id'], row['locator']),
                ).fetchone()
                if exists is None:
                    target_conn.execute(
                        'INSERT INTO search(text, locator, client, session_id, at, origin, is_operator, reference) '
                        'VALUES(?,?,?,?,?,?,?,?)',
                        (row['text'], row['locator'], row['client'], row['session_id'], row['at'],
                         s_origin, s_is_op, s_ref),
                    )
                elif (exists['origin'], exists['is_operator'], exists['reference']) != (s_origin, s_is_op, s_ref):
                    target_conn.execute(
                        'UPDATE search SET origin=?, is_operator=?, reference=? '
                        'WHERE client=? AND session_id=? AND locator=?',
                        (s_origin, s_is_op, s_ref, row['client'], row['session_id'], row['locator']),
                    )
            for locator, (s_client, s_sess_id, s_msg_id, s_origin, s_is_op, s_ref) in search_truth.items():
                _sync_target_search_entry(
                    target_conn, s_client, s_sess_id, s_msg_id, s_origin, s_is_op, s_ref
                )
            for t_client, t_sess_id, t_id in turn_keys:
                _sync_consolidated_turn_search(target_conn, t_client, t_sess_id, t_id)
            if _table_exists(cat_conn, 'agy_bound_matches'):
                for sess_id, msg_id, old_ref, new_ref in agy_ref_updates:
                    cat_conn.execute(
                        'UPDATE agy_bound_matches SET reference=? WHERE project_root IN (?, ?) AND session_id=? AND msg_id=?',
                        (new_ref, old_root, target_root, sess_id, msg_id),
                    )
            if _table_exists(cat_conn, 'agy_loose_matches_legacy'):
                for sess_id, msg_id, old_ref, new_ref in agy_ref_updates:
                    if old_ref is not None:
                        cat_conn.execute(
                            'UPDATE OR IGNORE agy_loose_matches_legacy SET reference=? '
                            'WHERE project_root=? AND session_id=? AND reference=?',
                            (new_ref, old_root, sess_id, old_ref),
                        )
            register_project(cat_conn, target_root, env)
            _rekey_catalog_project(cat_conn, old_root, target_root)
            target_conn.commit()
            if started_cat_tx:
                cat_conn.commit()
            else:
                cat_conn.execute('RELEASE SAVEPOINT consolidate_cat')
        except Exception:
            if target_conn.in_transaction:
                target_conn.rollback()
            if started_cat_tx:
                if cat_conn.in_transaction:
                    cat_conn.rollback()
            else:
                cat_conn.execute('ROLLBACK TO SAVEPOINT consolidate_cat')
                cat_conn.execute('RELEASE SAVEPOINT consolidate_cat')
            raise
        finally:
            if owns_cat:
                cat_conn.close()
            old_conn.close()
            target_conn.close()
        old_db_path.unlink(missing_ok=True)
        for suffix in ('-wal', '-shm', '-journal'):
            Path(str(old_db_path) + suffix).unlink(missing_ok=True)


def consolidate_legacy_stores(target_root, alias_roots, env=None):
    """Merge split legacy stores sharing a Git common dir into `target_root` and retire aliases."""
    if not alias_roots:
        return
    with _project_locks([target_root, *alias_roots], env=env):
        _consolidate_legacy_stores_locked(target_root, alias_roots, env=env)


@contextmanager
def _project_locks(roots, env=None):
    unique = sorted({str(r) for r in roots if r}, key=paths.project_slug)
    projects_dir = paths.store_root(env) / 'projects'
    paths.ensure_private_dir(projects_dir)
    with ExitStack() as stack:
        for root_str in unique:
            lock_path = projects_dir / f'.{paths.project_slug(root_str)}.lock'
            handle = stack.enter_context(open(lock_path, 'a+b'))
            paths.ensure_private_file_mode(lock_path)
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            stack.callback(fcntl.flock, handle.fileno(), fcntl.LOCK_UN)
        yield


@contextmanager
def _retire_lock(env=None, root=None):
    if root is not None:
        with _project_locks([root], env=env):
            yield
        return
    store_dir = paths.store_root(env)
    paths.ensure_private_dir(store_dir)
    lock_path = store_dir / '.retire.lock'
    with open(lock_path, 'a+b') as handle:
        paths.ensure_private_file_mode(lock_path)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _recover_pending_retirements_locked(catalog, only_root=None):
    if only_root is not None:
        rows = catalog.execute(
            'SELECT old_root, retired_root, old_db_path, retired_db_path, activated_at, common_dir, common_dir_ino '
            'FROM pending_retirements WHERE old_root=?',
            (str(only_root),),
        ).fetchall()
    else:
        rows = catalog.execute(
            'SELECT old_root, retired_root, old_db_path, retired_db_path, activated_at, common_dir, common_dir_ino '
            'FROM pending_retirements'
        ).fetchall()
    for old_root, retired_root, old_db_path, retired_db_path, activated_at, common_dir, common_dir_ino in rows:
        old_exists = Path(old_db_path).exists()
        retired_exists = Path(retired_db_path).exists()
        if retired_exists and not old_exists:
            _rekey_catalog_project(catalog, old_root, retired_root)
            catalog.execute(
                'INSERT OR REPLACE INTO projects(root, db_path, activated_at, common_dir, common_dir_ino) '
                'VALUES(?,?,?,?,?)',
                (retired_root, retired_db_path, activated_at, common_dir, common_dir_ino),
            )
            Path(str(old_db_path) + '-shm').unlink(missing_ok=True)
        elif retired_exists and old_exists:
            cur_proj = catalog.execute('SELECT activated_at FROM projects WHERE root=?', (old_root,)).fetchone()
            if cur_proj is not None and cur_proj[0] == activated_at:
                _rekey_catalog_project(catalog, old_root, retired_root)
            catalog.execute(
                'INSERT OR REPLACE INTO projects(root, db_path, activated_at, common_dir, common_dir_ino) '
                'VALUES(?,?,?,?,?)',
                (retired_root, retired_db_path, activated_at, common_dir, common_dir_ino),
            )
        catalog.execute('DELETE FROM pending_retirements WHERE old_root=?', (old_root,))
    return len(rows)


def recover_pending_retirements(env=None, root=None, start=None):
    """Complete or clean up any interrupted store retirement recorded in `pending_retirements`."""
    cat_path = paths.catalog_db_path(env=env, ensure=False)
    if not cat_path.exists():
        return 0
    uri = f'file:{urllib.parse.quote(str(cat_path), safe="/")}?mode=ro'
    try:
        probe = sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.Error:
        return 0
    try:
        cols = {row[1] for row in probe.execute('PRAGMA table_info(pending_retirements)').fetchall()}
        if not cols:
            return 0
        ino_sel = 'common_dir_ino' if 'common_dir_ino' in cols else 'NULL'
        pending_rows = probe.execute(f'SELECT old_root, {ino_sel} FROM pending_retirements').fetchall()
    except sqlite3.Error:
        return 0
    finally:
        probe.close()
    if not pending_rows:
        return 0
    if root is not None:
        root_str = str(root)
        target_ino = None
        for candidate in (start, root):
            if candidate is None or not os.path.exists(str(candidate)):
                continue
            raw_common = paths._git_stdout_path(
                ['git', '-C', str(candidate), 'rev-parse', '--path-format=absolute', '--git-common-dir']
            )
            if raw_common is not None:
                try:
                    target_ino = os.stat(Path(raw_common).resolve()).st_ino
                except OSError:
                    target_ino = None
                break
        pending_roots = [
            old_root
            for old_root, pending_ino in pending_rows
            if old_root == root_str or (target_ino is not None and pending_ino == target_ino)
        ]
    else:
        pending_roots = [old_root for old_root, _pending_ino in pending_rows]
    if not pending_roots:
        return 0
    recovered = 0
    for old_root in pending_roots:
        with _project_locks([old_root], env=env):
            catalog = open_catalog_db(env)
            tx_open = False
            try:
                catalog.execute('PRAGMA busy_timeout=5000')
                catalog.execute('BEGIN IMMEDIATE')
                tx_open = True
                recovered += _recover_pending_retirements_locked(catalog, only_root=old_root)
                catalog.execute('COMMIT')
                tx_open = False
            except Exception:
                if tx_open:
                    try:
                        catalog.execute('ROLLBACK')
                    except sqlite3.Error:
                        pass
                raise
            finally:
                catalog.close()
    return recovered


def _quarantine_replaced_project_store_locked(root, env=None, catalog=None):
    """Archive a legacy store at `root` under a `retired:` key while its project lock is held."""
    old_root = str(root)
    old_db_path = paths.project_db_path(old_root, env=env, ensure=False)
    if not old_db_path.exists():
        return None
    owns_cat = catalog is None
    cat_conn = open_catalog_db(env) if owns_cat else catalog
    tx_open = False
    try:
        cat_conn.execute('PRAGMA busy_timeout=5000')
        cat_conn.execute('BEGIN IMMEDIATE')
        tx_open = True
        _recover_pending_retirements_locked(cat_conn, only_root=old_root)
        replaced, activated_at = paths.is_replaced_project_store(old_root, env=env, catalog_conn=cat_conn)
        if not replaced or not old_db_path.exists():
            cat_conn.execute('COMMIT')
            tx_open = False
            return None
        proj_meta = cat_conn.execute(
            'SELECT common_dir, common_dir_ino FROM projects WHERE root=?', (old_root,)
        ).fetchone()
        old_common_dir = proj_meta[0] if proj_meta is not None else None
        old_common_ino = proj_meta[1] if proj_meta is not None else None
        stamp = int(activated_at) if activated_at is not None else int(time.time())
        base_retired = f'retired:{old_root}:{stamp}'
        retired_root = base_retired
        suffix_idx = 2
        while (
            cat_conn.execute('SELECT 1 FROM projects WHERE root=?', (retired_root,)).fetchone() is not None
            or paths.project_db_path(retired_root, env=env, ensure=False).exists()
        ):
            retired_root = f'{base_retired}-{suffix_idx}'
            suffix_idx += 1
        retired_db_path = paths.project_db_path(retired_root, env=env, ensure=True)
        wal_conn = sqlite3.connect(str(old_db_path), timeout=0.5)
        try:
            chk = wal_conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            if chk is None or chk[0] != 0 or (chk[1] > 0 and chk[2] < chk[1]):
                raise sqlite3.OperationalError(f'project store is busy and cannot be retired: {old_db_path}')
            mode_row = wal_conn.execute('PRAGMA journal_mode=DELETE').fetchone()
            if mode_row is None or str(mode_row[0]).lower() != 'delete':
                raise sqlite3.OperationalError(f'project store is busy and cannot leave WAL mode: {old_db_path}')
        finally:
            wal_conn.close()
        if Path(str(old_db_path) + '-wal').exists() or Path(str(old_db_path) + '-journal').exists():
            raise sqlite3.OperationalError(f'project store still has active journal files: {old_db_path}')
        cat_conn.execute(
            'INSERT OR REPLACE INTO pending_retirements('
            'old_root, retired_root, old_db_path, retired_db_path, activated_at, common_dir, common_dir_ino) '
            'VALUES(?,?,?,?,?,?,?)',
            (old_root, retired_root, str(old_db_path), str(retired_db_path), activated_at,
             old_common_dir, old_common_ino),
        )
        cat_conn.execute('COMMIT')
        tx_open = False
        try:
            os.replace(old_db_path, retired_db_path)
        except Exception:
            try:
                cat_conn.execute('BEGIN IMMEDIATE')
                cat_conn.execute('DELETE FROM pending_retirements WHERE old_root=?', (old_root,))
                cat_conn.execute('COMMIT')
            except sqlite3.Error:
                pass
            raise
        paths.ensure_private_file_mode(retired_db_path)
        Path(str(old_db_path) + '-shm').unlink(missing_ok=True)
        cat_conn.execute('BEGIN IMMEDIATE')
        tx_open = True
        _rekey_catalog_project(cat_conn, old_root, retired_root)
        cat_conn.execute(
            'INSERT OR REPLACE INTO projects(root, db_path, activated_at, common_dir, common_dir_ino) '
            'VALUES(?,?,?,?,?)',
            (retired_root, str(retired_db_path), activated_at, old_common_dir, old_common_ino),
        )
        cat_conn.execute('DELETE FROM pending_retirements WHERE old_root=?', (old_root,))
        cat_conn.execute('COMMIT')
        tx_open = False
        return retired_root
    except Exception:
        if tx_open:
            try:
                cat_conn.execute('ROLLBACK')
            except sqlite3.Error:
                pass
        raise
    finally:
        if owns_cat:
            cat_conn.close()


def quarantine_replaced_project_store(root, env=None, start=None):
    """Archive a legacy store at `root` under a `retired:` key when a new Git repo replaced that path."""
    recover_pending_retirements(env=env, root=root, start=start)
    replaced, _ = paths.is_replaced_project_store(root, env=env)
    if not replaced:
        return None
    old_root = str(root)
    old_db_path = paths.project_db_path(old_root, env=env, ensure=False)
    if not old_db_path.exists():
        return None
    with _project_locks([old_root], env=env):
        return _quarantine_replaced_project_store_locked(old_root, env=env)


def prepare_project_store(root, env=None, rebuild=False):
    """Serialize retirement recovery, quarantine, alias consolidation, and live store creation."""
    root_str = str(root)
    recover_pending_retirements(env=env, root=root_str)
    alias_roots = paths.project_alias_roots(root_str, env=env)
    lock_roots = [root_str, *alias_roots]
    while True:
        with _project_locks(lock_roots, env=env):
            catalog = open_catalog_db(env)
            try:
                catalog.execute('PRAGMA busy_timeout=5000')
                catalog.execute('BEGIN IMMEDIATE')
                _recover_pending_retirements_locked(catalog, only_root=root_str)
                catalog.execute('COMMIT')
                _quarantine_replaced_project_store_locked(root_str, env=env, catalog=catalog)
                fresh_aliases = paths.project_alias_roots(root_str, env=env)
                missing_locks = [a for a in fresh_aliases if str(a) not in lock_roots]
                if missing_locks:
                    lock_roots = [root_str, *fresh_aliases]
                    catalog.close()
                    continue
                if fresh_aliases:
                    _consolidate_legacy_stores_locked(root_str, fresh_aliases, env=env, catalog=catalog)
                project_db = open_project_db(root_str, env, rebuild=rebuild)
                try:
                    register_project(catalog, root_str, env)
                    catalog.commit()
                except Exception:
                    project_db.close()
                    raise
                return catalog, project_db
            except Exception:
                catalog.close()
                raise


def session_retired_for_root(catalog_conn, client, session_id, project_root):
    """Return whether `(client, session_id)` already belongs to a retired store for `project_root`."""
    if catalog_conn is None or not client or not session_id or not project_root:
        return False
    prefix = f'retired:{project_root}:'
    row = catalog_conn.execute(
        'SELECT 1 FROM files WHERE client=? AND session_id=? '
        "AND substr(project_root, 1, ?)=? AND (own_belongs=1 OR status IN ('complete', 'partial')) LIMIT 1",
        (client, session_id, len(prefix), prefix),
    ).fetchone()
    if row is not None:
        return True
    row_kw = catalog_conn.execute(
        'SELECT 1 FROM known_workspaces WHERE session_id=? AND substr(project_root, 1, ?)=? LIMIT 1',
        (session_id, len(prefix), prefix),
    ).fetchone()
    return row_kw is not None
