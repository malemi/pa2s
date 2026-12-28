"""Brings one project's store up to date from the three clients' own files.

Idempotent and incremental: a file whose project-scoped catalog row still matches its current
inode and size is never opened again. Per-(client, path, project) scoping (not a single global
per-file cursor) means a session whose turns touch two projects is read once for each project
that imports it; this costs a repeat parse in that rare case and keeps every project's import
independent and correct without a shared cache of parsed messages.
"""
from collections import Counter, defaultdict
import datetime
import hashlib
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import urllib.parse

from . import store, paths, origin, match, checkpoint
from .reader import ReaderError

CLIENT_MODULES = {'claude': 'claude_reader', 'codex': 'codex_reader', 'opencode': 'opencode', 'agy': 'agy_reader'}

# The first, untimed import of a whole machine's history (design contract section 3, "Speed":
# "shows progress") reports one line per client here and one every this many newly scanned
# files; a reading command or a hook always passes its own `budget_seconds` (10s, the 0.3s
# startup top-up, or the hook's own 1s), so this only ever fires for a bare `recall import` /
# `--rebuild` run, never a hook entry (whose stdout a client reads literally) and never the
# startup text (`doc-check.py --startup` reads `recall slice startup`'s own stdout, not stderr).
PROGRESS_STEP = 200


def _reader(client):
    return importlib.import_module('memory.' + CLIENT_MODULES[client])


def _stat(path):
    try:
        info = os.stat(path)
        return info.st_ino, info.st_size
    except OSError:
        return None, None


def _belongs(working_dir, root):
    """True/False once a live resolution actually decides; `None` when it cannot decide at all
    (no working directory recorded, or `paths.project_root` itself fails -- most often because
    the directory no longer exists, task A3/e10: a linked worktree removed after the session
    ran). Returning `None` rather than `False` for the "could not resolve" case, distinct from a
    live resolution that succeeds and names a different project, is what lets `_import_entry`
    below fall back to this project's own catalog history instead of silently un-belonging a
    session the catalog already recorded here."""
    if not working_dir:
        return None
    resolved = paths.project_root(working_dir)
    if resolved is None:
        return None
    return resolved == str(root)


def _is_live_nested_git_init(raw_proj, prev_root, prev_is_wt, live_root, live_is_wt):
    """True only when `raw_proj` became a standalone nested git repo inside `prev_root`."""
    if live_is_wt:
        return False
    try:
        real_raw = Path(os.path.realpath(raw_proj))
        real_live = Path(live_root).resolve()
    except OSError:
        return False
    if real_live != real_raw and real_live not in real_raw.parents:
        return False
    parent = real_live.parent
    if parent == real_live:
        return False
    parent_root, parent_is_wt = paths.project_root_info(str(parent))
    return parent_root == prev_root and bool(parent_is_wt) == bool(prev_is_wt)


def _should_preserve_known_workspace(raw_proj, exact, live_root, live_is_wt):
    """Keep a prior linked-worktree mapping unless `raw_proj` became a nested `git init`."""
    if exact is None or not exact[1] or live_root is None or live_root == exact[0]:
        return False
    return not _is_live_nested_git_init(raw_proj, exact[0], exact[1], live_root, live_is_wt)


def _resolve_project_with_catalog(raw_proj, catalog, session_id=None, cache=None, replace=False):
    """Resolve a workspace path to its live Git root, falling back to `catalog` when absent."""
    if not raw_proj:
        return None
    if cache is not None and raw_proj in cache:
        return cache[raw_proj]
    resolved, is_wt = paths.project_root_info(raw_proj)
    if resolved is not None:
        if catalog is not None and session_id:
            exact = store.known_workspace_entry(catalog, session_id, raw_proj)
            if _should_preserve_known_workspace(raw_proj, exact, resolved, is_wt):
                resolved = exact[0]
            else:
                store.record_known_workspace(
                    catalog, session_id, raw_proj, resolved, is_worktree=is_wt, replace=replace
                )
    elif catalog is not None and session_id and not os.path.exists(raw_proj):
        resolved = store.known_workspace_project(catalog, session_id, raw_proj)
    if cache is not None:
        cache[raw_proj] = resolved
    return resolved


def _touches(turn, root, working_dir=None, touch_cache=None, catalog=None, session_id=None,
             preserve_removed_worktrees=False, client=None, env=None, owners=None):
    """Whether any file `turn` changed belongs live or via `known_workspaces` to `root`."""
    return store.turn_files_touch_project(
        turn.files or (),
        root,
        working_dir=working_dir,
        touch_cache=touch_cache,
        catalog_conn=catalog,
        session_id=session_id,
        record_worktrees=True,
        preserve_removed_worktrees=preserve_removed_worktrees,
        client=client,
        turn_id=getattr(turn, 'id', None),
        env=env,
        owners=owners,
    )


def _load_ledger_module():
    """`shared/supervision/ledger.py`, loaded standalone (it imports only the standard library):
    a sibling of `shared/memory/` in both the source tree and the installed layout. `None` when
    it cannot be found there — a stated limit (gap E), never an import-time failure."""
    candidate = Path(__file__).resolve().parents[1] / 'supervision' / 'ledger.py'
    if not candidate.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location('pa2s_supervision_ledger_ro', candidate)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


_LEDGER_MODULE = '_unresolved'


def _ledger_known(client_ids):
    """Best-effort membership in supervision's own ledger (design contract origin rule 1; gap
    E). Consulted only for a message that carries a `client_id` the ledger could know (a Claude
    peer message's `origin.msg_id`, a Codex rollout item's own `client_id`) — most messages carry
    none, and rule 1's envelope/marker check already catches the kit's own text independent of
    this. The ledger file is opened only if it already exists, so a project whose maintainer has
    never used supervision gets no ledger file created as a side effect of `recall import`.

    Opened through a plain read-only URI, never `ledger.Ledger(path)` (task B7): that
    constructor opens read-write and runs its own schema-creation statements inside a `BEGIN
    IMMEDIATE` write transaction -- a write lock taken on supervision's live ledger from inside
    a hook's own budget, for a call that only ever needs one `SELECT`. docs/memory.md already
    says "the ledger file is opened read-only"; this is what makes that true.
    """
    global _LEDGER_MODULE
    ids = sorted({value for value in client_ids if value})
    if not ids:
        return set()
    if _LEDGER_MODULE == '_unresolved':
        _LEDGER_MODULE = _load_ledger_module()
    if _LEDGER_MODULE is None:
        return set()
    path = _LEDGER_MODULE.default_path()
    if not path.exists():
        return set()
    try:
        encoded = urllib.parse.quote(str(path), safe='/')
        conn = sqlite3.connect(f'file:{encoded}?mode=ro', uri=True, timeout=10)
    except sqlite3.Error:
        return set()
    try:
        placeholders = ','.join('?' * len(ids))
        rows = conn.execute(f'SELECT client_id FROM messages WHERE client_id IN ({placeholders})', ids).fetchall()
        return {row[0] for row in rows}
    except sqlite3.Error:
        return set()
    finally:
        conn.close()


def _activation_time():
    """The flag's own recorded time (`register.write_flag` writes an ISO-8601 UTC timestamp),
    falling back to a bare float for a flag written some other way. Falling back to "now" on any
    parse failure made every message `imported`, never `open` (every message's own time is
    necessarily before "now" at read time): parse both shapes, and raise only on genuine
    corruption/absence, which the caller already treats as "not active"."""
    try:
        text = paths.activation_flag_path().read_text().strip()
    except OSError:
        return time.time()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return time.time()


def _reference(client, session_id, key):
    return 'op-' + hashlib.sha256(f'{client}:{session_id}:{key}'.encode()).hexdigest()[:10]


def _history_key(entry, occurrence=0, client=None):
    """The part of a reference that depends only on the prompt-history entry itself, never on a
    session file's own internal id — so a message matched to this entry gets the same reference
    whether or not its session file still exists (design contract section 3, "stable references";
    gap A: "the same stable reference it had, or would have had, while the session file
    existed"). `occurrence` disambiguates a repeated prompt or a paste with the same surrounding
    text (whose normalized text is therefore identical to an earlier entry's): it is the entry's
    own, fixed position among entries of this session/client with that same normalized text,
    computed once in `_load_prompt_history` from the history alone — never from which message or
    import run happens to consume it — so two distinct entries that normalize alike keep two
    distinct, stable references "the same before and after the session file is deleted"."""
    norm = match.normalize(entry.text)
    if client == 'agy':
        prefix = 'loose:hist:' if not entry.session_id else 'hist:'
        if occurrence == 0:
            return prefix + norm
        return f'occ:{occurrence}:{prefix}{norm}'
    base = 'hist:' + norm
    return base if occurrence == 0 else f'{base}:{occurrence}'


def _load_prompt_history(reader, env):
    """Every prompt-history entry, indexed for the origin rule's rule 3.

    `by_session[session_id]` holds `(entry, occurrence, normalized)` triples with a session id
    (Claude Code, Codex); `loose` holds the same triples for a client whose history carries none
    (OpenCode), matched by text alone. `occurrence` is the 0-based count of earlier entries in
    the same pool with an equal normalized text (see `_history_key`); `normalized` is that same
    `match.normalize(entry.text)` call's own result, carried alongside rather than thrown away,
    so `_match_prompt` below never has to recompute it candidate by candidate (task item 7: a
    session with hundreds of candidates and a few large messages measured 22,552 `normalize`
    calls -- 90,208 regex passes -- and 0.59 of a 1.73s hook call, the dominant, avoidable cost
    behind "the write phase" overrunning the budget; this is what removes it). Drafts and image
    placeholders are kept out of the match pools (never silently dropped from the source
    iteration itself) because neither can ever be the text of a real message.
    """
    by_session = defaultdict(list)
    loose = []
    if not hasattr(reader, 'read_prompt_history'):
        return by_session, loose
    seen = Counter()
    for entry in reader.read_prompt_history(env):
        if entry.is_draft or entry.is_placeholder or not entry.text:
            continue
        normalized = match.normalize(entry.text)
        pool_key = entry.session_id or None
        occurrence = seen[(pool_key, normalized)]
        seen[(pool_key, normalized)] += 1
        if entry.session_id:
            by_session[entry.session_id].append((entry, occurrence, normalized))
        else:
            loose.append((entry, occurrence, normalized))
    return by_session, loose


def _match_prompt(by_session, loose, session_id, text, skip=0):
    """(matched, (entry, occurrence)): `matched` is True/False once a prompt history exists for
    this client/session, or `None` when there is none at all to match against. `skip` is how many
    earlier operator messages of this session already consumed an entry with this normalized
    text (a DB-grounded count the caller supplies), so a second occurrence of a repeated prompt
    or paste is matched to the SECOND history entry with that text, not the first one again.

    `text` (the message being classified) is normalized exactly once here, never once per
    candidate the way `match.matches(candidate.text, text)` used to do it (task item 7): each
    candidate's own normalized form was already computed once in `_load_prompt_history` and is
    compared directly, so this whole function costs one `normalize` call plus a plain string
    comparison per candidate, instead of two `normalize` calls per candidate."""
    if not by_session and not loose:
        return None, None
    normalized_text = match.normalize(text)
    seen = 0
    for candidate, occurrence, normalized_candidate in by_session.get(session_id, ()):
        if normalized_candidate == normalized_text:
            if seen == skip:
                return True, (candidate, occurrence)
            seen += 1
    seen = 0
    for candidate, occurrence, normalized_candidate in loose:
        if normalized_candidate == normalized_text:
            if seen == skip:
                return True, (candidate, occurrence)
            seen += 1
    return False, None


def _align_agy_prompts(by_session, loose, client, session_id, messages, project_db, working_dir=None, catalog=None, root=None, turn_active_projects=None, use_loose_align_ats=True, pinned_matches=None, exclude_refs=None, rebuild=False):
    """Align unseen non-kit `agy` messages monotonically to unclaimed history entries by `(norm, at)`."""
    used_refs = {
        row['reference']
        for row in project_db.execute(
            'SELECT reference FROM messages WHERE client=? AND session_id=? AND reference IS NOT NULL',
            (client, session_id),
        ).fetchall()
    }
    if pinned_matches:
        for cand, occ in pinned_matches.values():
            used_refs.add(_reference(client, session_id, _history_key(cand, occ, client=client)))
    if exclude_refs:
        used_refs.update(exclude_refs)
    loose_align_ats = {}
    if use_loose_align_ats and catalog is not None and root is not None and store._table_exists(project_db, '_layout_migration_preserved'):
        loose_match_map = store.agy_loose_match_ats(catalog, root, session_id=session_id)
        legacy_match_map = store.agy_loose_legacy_match_ats(catalog, root, session_id=session_id)
        if loose_match_map or legacy_match_map:
            for mrow in project_db.execute(
                'SELECT msg_id, reference FROM _layout_migration_preserved WHERE client=? AND session_id=?',
                (client, session_id),
            ).fetchall():
                matched_at = loose_match_map.get(mrow[0])
                if matched_at is None and mrow[1]:
                    matched_at = legacy_match_map.get(mrow[1])
                if matched_at is not None:
                    loose_align_ats[mrow[0]] = matched_at

    _proj_cache = {}

    def _proj(raw_proj):
        return _resolve_project_with_catalog(raw_proj, catalog, session_id=session_id, cache=_proj_cache, replace=bool(rebuild))

    sess_proj = _proj(working_dir)
    msg_records = []
    for idx, message in enumerate(messages):
        if pinned_matches and message.id in pinned_matches:
            continue
        if store.message_exists(project_db, client, session_id, message.id):
            continue
        body = message.text.lstrip()
        if body.startswith(origin.SUPERVISION_MARKERS) or origin.is_kit_envelope(message.text):
            continue
        if message.client_marked_origin in ('inter_agent', 'injected'):
            continue
        msg_proj = sess_proj
        if turn_active_projects is not None and message.turn_id in turn_active_projects:
            projs = turn_active_projects[message.turn_id]
            if len(projs) == 1:
                msg_proj = next(iter(projs))
        align_at = loose_align_ats.get(message.id, message.at)
        msg_records.append(((message.at is None, message.at or 0.0, idx),
                            (message.id, match.normalize(message.text), align_at, msg_proj)))
    msg_records.sort(key=lambda item: item[0])
    msg_items = [item[1] for item in msg_records]

    hist_records = []
    hist_by_key = {}
    for pool_order, pool in enumerate((by_session.get(session_id, ()), loose)):
        for idx, (candidate, occurrence, normalized_candidate) in enumerate(pool):
            if pool_order == 1:
                cand_proj = _proj(getattr(candidate, 'project', None))
                if cand_proj is None:
                    continue
                hist_proj = cand_proj
            else:
                hist_proj = None
            key = _history_key(candidate, occurrence, client=client)
            ref = _reference(client, session_id, key)
            if ref in used_refs:
                continue
            hist_records.append(((candidate.at is None, candidate.at or 0.0, pool_order, idx),
                                 (ref, normalized_candidate, candidate.at, hist_proj)))
            hist_by_key[ref] = (candidate, occurrence)
    hist_records.sort(key=lambda item: item[0])
    hist_items = [item[1] for item in hist_records]
    aligned = match.align_history_messages(msg_items, hist_items)
    result = dict(pinned_matches) if pinned_matches else {}
    for msg_id, ref in aligned.items():
        result[msg_id] = hist_by_key[ref]
    return result


def _insert_operator_message(project_db, client, session_id, msg_id, turn_id, at, text, rule, key, state,
                             incomplete=False):
    """`insert_message` with origin='operator', retrying once under a message-id-qualified
    reference if the history-derived one already names a different message of this project (a
    rare normalized-text collision within one session)."""
    reference = _reference(client, session_id, key)
    if store.reference_taken(project_db, reference, client, session_id, msg_id):
        reference = _reference(client, session_id, 'msg:' + str(msg_id))
    return store.insert_message(project_db, client, session_id, msg_id, turn_id, at, text, 'operator', rule,
                                reference, state, incomplete)


def _change_signature(reader, entry, env, handle=None):
    """`(token_a, token_b)`: changing means "this session gained something new to read".

    The file's own `(inode, size)` for a reader with one physical file per session (Claude,
    Codex). OpenCode's sessions all share one database the client writes to through its own
    `-wal` file while it runs: the main `opencode.db` file can keep one constant inode and size
    for a whole live session (observed: it stayed 4,096 bytes through an entire session), so
    comparing the file's own metadata never notices a session's later turns at all (gap D11). A
    reader that exposes `session_signature(entry, env)` — a cheap, per-session read straight from
    the database itself (row count and newest row's own time), the same read-only way
    `read_session` already reads live data — is asked for that signal instead; a failure there
    (the database vanished between discovery and this call) falls back to the file's own
    `(inode, size)` rather than raising. `handle`, when the caller already holds one open for
    this whole run (task item 9), is passed straight through rather than letting the reader open
    its own.
    """
    if hasattr(reader, 'session_signature'):
        try:
            signature = reader.session_signature(entry, env, handle=handle)
        except TypeError:
            signature = reader.session_signature(entry, env)
        except Exception:
            signature = None
        if signature is not None:
            return signature
    return _stat(entry.path)


def _import_entry(reader, client, project_db, catalog, root, entry, history_by_session, history_loose, rebuild,
                  env=None, deadline=None, handle=None, external_ref_holders=None, touch_cache=None):
    """`_import_entry_body` with a file-boundary safety net (task A2, the general defect behind
    the id-less-Codex-message fix: "a per-file exception aborts the project instead of becoming
    a finding, which is what plan check 10 and docs/memory.md promise"). A lone surrogate escape
    in stored text (what a client's own JSON encoder emits for a cut UTF-16 pair) is sanitized
    before it ever reaches SQLite (`store._sanitize_text`), so the common case never raises at
    all; this `except` is the backstop for anything that still does -- a bug in a reader beyond
    its own `ReaderError`, or in this module's own write path -- so ONE bad file is recorded as a
    finding and the import moves on to the next one, rather than the whole project's import, and
    every file after this one, aborting outright."""
    try:
        return _import_entry_body(reader, client, project_db, catalog, root, entry, history_by_session,
                                  history_loose, rebuild, env=env, deadline=deadline, handle=handle,
                                  external_ref_holders=external_ref_holders,
                                  touch_cache=touch_cache)
    except Exception as exc:
        if project_db.in_transaction:
            project_db.rollback()
        try:
            store.record_finding(catalog, client, entry.path, 'unreadable',
                                 f'{type(exc).__name__}: {exc}', time.time())
            catalog.commit()
        except Exception:
            pass
        return {'files_unreadable': 1}


def _import_entry_body(reader, client, project_db, catalog, root, entry, history_by_session, history_loose, rebuild,
                       env=None, deadline=None, handle=None, external_ref_holders=None,
                       touch_cache=None):
    """Read and store one session file's own gain. Returns a stats-increment dict, or `None` for
    an unreadable/vanished path (already recorded as a finding) or a file this run skips because
    it has not changed.

    `deadline` (task item 7) is passed to the reader so even the first, largest read of a
    session stays inside a hook's own one-second budget: when the reader stops early
    (`result.incomplete`), the file is left with catalog status `'partial'` rather than
    `'complete'`, so the next call -- another hook firing, or the bounded top-up every reading
    command runs -- is never skipped by the unchanged-inode/size check above and resumes from
    the reader's own returned cursor instead of starting over.

    `handle` (task item 9) is the one connection the caller already opened for this whole run
    on a reader with a single shared store (OpenCode); passed straight through to
    `_change_signature` and `read_session` so neither opens (and, for a WAL-mode database,
    re-touches the `-shm` file for) a fresh connection per session.
    """
    if entry.session_id and store.session_retired_for_root(catalog, client, entry.session_id, root):
        return None
    inode, size = _stat(entry.path)
    if inode is None:
        store.record_finding(catalog, client, entry.path, 'unreadable', 'vanished before read', time.time())
        return {'files_unreadable': 1}
    # Milestone review 7, finding 1: this entry's path just stat'd successfully, so if it is a
    # compressed Codex rollout (`.jsonl.zst`), its own uncompressed predecessor's catalog row
    # (if the client already compressed a session this one had already imported) is retired
    # here, before the unchanged-inode/size skip check below -- the skip path returns early and
    # must not be the only place this runs, or a session re-imported without --rebuild after
    # compression would keep the stale row around just as long as one only ever rebuilt.
    store.retire_compressed_predecessor(catalog, client, entry.path, entry.session_id, root)
    token_a, token_b = _change_signature(reader, entry, env, handle=handle)
    # Read unconditionally, even during a `--rebuild` (which otherwise ignores this catalog row
    # entirely, by design, to force a full re-read): kept aside as `historical` so the
    # belonging fallback below still has it on a rebuild, the one case task A3/e10 is about.
    historical = store.get_file_state(catalog, client, entry.path, entry.session_id, root)
    previous = None if rebuild else historical
    if (
        client == 'agy'
        and previous
        and previous.get('own_belongs') is None
        and not previous.get('working_dir')
        and previous.get('status') in ('unrelated', 'partial', 'complete')
    ):
        try:
            ws_known = bool(
                entry.working_dir
                or (
                    hasattr(reader, 'session_workspace_known')
                    and reader.session_workspace_known(entry, deadline=deadline)
                )
            )
        except ReaderError as error:
            store.record_finding(catalog, client, entry.path, 'unreadable', str(error), time.time())
            return {'files_unreadable': 1}
        if ws_known:
            # Workspace metadata just became available for a session scanned before any
            # working_dir/own_belongs was known: re-read from byte 0 once so earlier
            # non-touch prompts (`msg-0`) are recovered cleanly while existing rows dedup.
            previous = None
    if previous and previous.get('inode') == token_a and previous.get('size') == token_b and previous.get('status') in ('complete', 'unrelated'):
        if previous.get('own_belongs') is None:
            # Review round 2, finding 3: a catalog row written before the `own_belongs` column
            # existed (migrated in as NULL, never a live decision) -- or whose own live
            # resolution simply could not decide at that earlier time -- stays NULL forever once
            # this exact file stops changing, since THIS skip-check is precisely what keeps it
            # from ever being read again. This is the one remaining chance to backfill it: a
            # cheap, no-file-read live resolution from the SAME `working_dir` this row already
            # stored, written back through `put_file_state`'s own COALESCE (never clobbering a
            # row some other call already resolved in the meantime). A resolution that still
            # cannot decide leaves it NULL, exactly as before, tried again on the next skip.
            backfilled = _belongs(previous.get('working_dir'), root)
            if backfilled is not None:
                store.put_file_state(catalog, client, entry.path, root, previous.get('kind') or 'session',
                                     entry.session_id, token_a, token_b, previous.get('cursor'),
                                     previous['status'], time.time(), previous.get('working_dir'),
                                     own_belongs=backfilled)
                catalog.commit()
        return {'files_skipped': 1}
    cursor = previous.get('cursor') if previous else None
    if client == 'agy' and previous and previous.get('inode') != token_a:
        cursor = None
    cursor = json.loads(cursor) if isinstance(cursor, str) else None
    try:
        result = reader.read_session(entry, cursor, deadline=deadline, handle=handle)
    except ReaderError as error:
        store.record_finding(catalog, client, entry.path, 'unreadable', str(error), time.time())
        return {'files_unreadable': 1}
    stats = {'files_scanned': 1, 'messages_added': 0, 'operator_messages_added': 0,
             'turns_added': 0, 'compactions_added': 0,
             'checkpoints_added': 0, 'findings_added': len(result.findings)}
    working_dir = model = front_end = None
    if hasattr(reader, 'session_meta'):
        working_dir, model, front_end = reader.session_meta(result.cursor)
    # M4 (`recall resume NAME`): optional, like `session_meta` -- only Claude Code's reader has
    # one today; `store.upsert_session`'s own COALESCE leaves an earlier recorded name untouched
    # when this read observed none (a re-read of a session whose rename happened on an earlier
    # line already consumed, or a client/reader with no name concept at all).
    name = reader.session_name(result.cursor) if hasattr(reader, 'session_name') else None
    working_dir = working_dir or entry.working_dir
    front_end = front_end or entry.front_end
    model = model or entry.model
    session_id = (result.cursor or {}).get('session_id') if isinstance(result.cursor, dict) else None
    session_id = session_id or entry.session_id
    if session_id and session_id != entry.session_id and store.session_retired_for_root(catalog, client, session_id, root):
        return None
    owners = store.TurnOwners(catalog, client, session_id, root, project_db, entry.path, touch_cache, env)

    def _directory_is_here():
        live_root = owners.live(working_dir)[0] if working_dir else None
        return None if live_root is None else live_root == str(root)

    live_own_belongs = _directory_is_here()
    if (
        client == 'agy'
        and cursor is not None
        and previous
        and previous.get('own_belongs') is None
        and not previous.get('working_dir')
        and live_own_belongs is True
    ):
        # Workspace metadata became visible between the pre-read check and `read_session`:
        # discard the pre-workspace cursor now and re-scan from byte 0 so `msg-0` is kept.
        cursor = None
        try:
            result = reader.read_session(entry, None, deadline=deadline, handle=handle)
        except ReaderError as error:
            store.record_finding(catalog, client, entry.path, 'unreadable', str(error), time.time())
            return {'files_unreadable': 1}
        stats['findings_added'] = len(result.findings)
        if hasattr(reader, 'session_meta'):
            working_dir, model, front_end = reader.session_meta(result.cursor)
        name = reader.session_name(result.cursor) if hasattr(reader, 'session_name') else None
        working_dir = working_dir or entry.working_dir
        front_end = front_end or entry.front_end
        model = model or entry.model
        session_id = (result.cursor or {}).get('session_id') if isinstance(result.cursor, dict) else None
        session_id = session_id or entry.session_id
        owners = store.TurnOwners(catalog, client, session_id, root, project_db, entry.path, touch_cache, env)
        live_own_belongs = _directory_is_here()
    # `live_own_belongs` is kept distinct from `effective_own_belongs` below and is the ONLY
    # value ever persisted to the catalog's own `own_belongs` column (`store.put_file_state`):
    # review finding 1 found the previous fallback borrowing `status` instead -- 'complete' is
    # written just as readily for a session that only TOUCHED one of this project's files from
    # an unrelated directory (`belongs = bool(effective_own_belongs or turns)` below), and, since task A4,
    # 'partial' is written for a session that does not belong at all whenever its read is cut
    # short -- neither is evidence that the directory itself ever belonged here. Persisting the
    # raw, undecorated result of THIS call's own resolution, never the fallback's own borrowed
    # answer, is what keeps that column honest for every future call to consult.
    if client == 'agy' and working_dir and catalog is not None and session_id and os.path.exists(working_dir):
        live_root, live_is_wt, _toplevel = owners.live(working_dir)
        if live_root is not None:
            exact = store.known_workspace_entry(catalog, session_id, working_dir)
            if _should_preserve_known_workspace(working_dir, exact, live_root, live_is_wt):
                live_own_belongs = (exact[0] == str(root))
            else:
                store.record_known_workspace(
                    catalog, session_id, working_dir, live_root, is_worktree=live_is_wt, replace=bool(rebuild)
                )
    # (already computed above before checking live_own_belongs)
    effective_own_belongs = live_own_belongs
    if live_own_belongs is None and historical and historical.get('own_belongs') == 1:
        # Task A3/e10: this project's own catalog already recorded, from an EARLIER call whose
        # own live resolution reached a definite `True` (never borrowed from `status`), that
        # this exact file's own working directory belonged here -- read above into `historical`
        # specifically for this fallback, unconditionally of `rebuild`. A LIVE resolution that
        # cannot decide at all now (`_belongs` returning `None`: no working directory recorded,
        # or `paths.project_root` itself failing -- most often because a linked worktree was
        # removed after the session ran) must not retract that earlier, positive finding:
        # "`--rebuild` re-derives every record from the client files again" (docs/memory.md)
        # describes re-reading the SAME client files, not re-litigating a project's own
        # membership against whatever the filesystem happens to look like today -- the
        # session's own record is the only copy of it once its worktree is gone, so losing it
        # here is data loss, never a legitimate correction (docs/memory.md, "Limits": "a
        # `--rebuild`" clause). A live resolution that actually succeeds and confidently names a
        # DIFFERENT, still-existing project (`_belongs` returning `False`) still overrides
        # history: that is a real move, not a vanished path. Each turn is then decided on its own
        # (`store.TurnOwners`): this value is for what has no turn, or no answer there.
        effective_own_belongs = True
    if (
        live_own_belongs is False
        and historical
        and historical.get('own_belongs') == 1
        and historical.get('working_dir') == str(working_dir)
    ):
        # The row that names this project as the session's owner is about to say otherwise.
        owners.settle_held_turns(working_dir)
    loose_for_matching = ([] if (client == 'opencode' and front_end != 'tui') else history_loose)
    agy_matches = None
    stored_turn_ids = set()
    turn_explicit_projects = {}
    turn_workspaces = {}
    if client == 'agy':
        sess_hist_by_ref = {
            _reference(client, session_id, _history_key(c, o, client=client)): (c, o, norm)
            for c, o, norm in history_by_session.get(session_id, ())
        }
        saved_bound_refs = store.agy_bound_match_refs(catalog, session_id)
        if store._table_exists(project_db, '_layout_migration_preserved'):
            saved_bound_refs = dict(saved_bound_refs)
            used_saved_refs = set(saved_bound_refs.values())
            for prow in project_db.execute(
                'SELECT msg_id, reference FROM _layout_migration_preserved WHERE client=? AND session_id=?',
                (client, session_id),
            ).fetchall():
                pmid, pref = prow[0], prow[1]
                if (
                    pmid
                    and not str(pmid).startswith('hist-')
                    and pref
                    and pmid not in saved_bound_refs
                    and pref in sess_hist_by_ref
                    and pref not in used_saved_refs
                ):
                    saved_bound_refs[pmid] = pref
                    used_saved_refs.add(pref)
        db_used_refs = {
            r[0]
            for r in project_db.execute(
                'SELECT reference FROM messages WHERE client=? AND session_id=? AND reference IS NOT NULL',
                (client, session_id),
            ).fetchall()
        }
        issued_bound_pins = {}
        if saved_bound_refs and sess_hist_by_ref:
            for m in result.messages:
                pref = saved_bound_refs.get(m.id)
                if not pref or pref in db_used_refs:
                    continue
                if store.message_exists(project_db, client, session_id, m.id):
                    continue
                mbody = m.text.lstrip()
                if mbody.startswith(origin.SUPERVISION_MARKERS) or origin.is_kit_envelope(m.text):
                    continue
                if m.client_marked_origin in ('inter_agent', 'injected'):
                    continue
                hist_entry = sess_hist_by_ref.get(pref)
                if hist_entry is None:
                    continue
                cand, occ, norm = hist_entry
                if match.normalize(m.text) == norm and match.history_time_matches(m.at, cand.at):
                    issued_bound_pins[m.id] = (cand, occ)

        reserved_bound_refs = {
            pref
            for pmid, pref in saved_bound_refs.items()
            if pmid not in issued_bound_pins
        }

        agy_bound_matches = _align_agy_prompts(
            history_by_session,
            [],
            client,
            session_id,
            result.messages,
            project_db,
            working_dir=working_dir,
            catalog=catalog,
            root=root,
            use_loose_align_ats=False,
            exclude_refs=reserved_bound_refs or None,
            rebuild=rebuild,
        )
        stored_turn_ids = {
            r[0]
            for r in project_db.execute(
                "SELECT DISTINCT turn_id FROM turns WHERE client='agy' AND session_id=? "
                "UNION SELECT DISTINCT turn_id FROM messages WHERE client='agy' AND session_id=? AND turn_id IS NOT NULL",
                (session_id, session_id),
            ).fetchall()
        }
        _turn_proj_cache = {}

        def _resolve_proj(raw_proj):
            return _resolve_project_with_catalog(raw_proj, catalog, session_id=session_id, cache=_turn_proj_cache, replace=bool(rebuild))

        sess_hist = sorted(
            history_by_session.get(session_id, ()),
            key=lambda pair: pair[0].at if pair[0].at is not None else 0,
        )
        sess_hist_index = {
            _reference(client, session_id, _history_key(cand, occ, client=client)): idx
            for idx, (cand, occ, _norm) in enumerate(sess_hist)
        }
        unseen_msg_norms = []
        for msg in result.messages:
            if store.message_exists(project_db, client, session_id, msg.id):
                continue
            body = msg.text.lstrip()
            if body.startswith(origin.SUPERVISION_MARKERS) or origin.is_kit_envelope(msg.text):
                continue
            if msg.client_marked_origin in ('inter_agent', 'injected'):
                continue
            mnorm = match.normalize(msg.text)
            if mnorm:
                unseen_msg_norms.append((mnorm, msg.at))

        initial_prev_explicit = None
        initial_prev_at = None
        initial_prev_ref = None
        if isinstance(cursor, dict):
            carried = cursor.get('last_explicit_projects')
            if isinstance(carried, list) and carried:
                initial_prev_explicit = {str(p) for p in carried if p}
            initial_prev_at = cursor.get('last_explicit_at')
            initial_prev_ref = cursor.get('last_explicit_ref')
        initial_prev_marker = (
            (initial_prev_at, sess_hist_index.get(initial_prev_ref, -1))
            if initial_prev_at is not None
            else None
        )
        sess_proj = _resolve_proj(working_dir)
        initial_prev_workspaces = set()
        if initial_prev_explicit and initial_prev_ref in sess_hist_index:
            carried_path = getattr(sess_hist[sess_hist_index[initial_prev_ref]][0], 'project', None)
            if _resolve_proj(carried_path) in initial_prev_explicit:
                initial_prev_workspaces = {carried_path}

        def _latest_prior_sess_hist(at_limit, contending_refs, after_marker=None):
            if at_limit is None:
                return None
            for idx in range(len(sess_hist) - 1, -1, -1):
                cand, occ, _norm = sess_hist[idx]
                ref = _reference(client, session_id, _history_key(cand, occ, client=client))
                if ref in contending_refs:
                    continue
                if cand.at is None or cand.at > at_limit:
                    continue
                cand_marker = (cand.at, idx)
                if after_marker is not None and cand_marker <= after_marker:
                    continue
                rp = _resolve_proj(getattr(cand, 'project', None))
                if rp:
                    return (rp, cand.at, ref, idx)
            return None

        def _resolve_turn_attribution(cur_bound_matches):
            contending = set()
            if cur_bound_matches:
                for cand, occ in cur_bound_matches.values():
                    contending.add(_reference(client, session_id, _history_key(cand, occ, client=client)))
            if unseen_msg_norms:
                for cand, occ, norm in sess_hist:
                    ref = _reference(client, session_id, _history_key(cand, occ, client=client))
                    if ref in reserved_bound_refs or ref in db_used_refs:
                        continue
                    if any(mnorm == norm and match.history_time_matches(mat, cand.at) for mnorm, mat in unseen_msg_norms):
                        contending.add(ref)

            t_explicit = {}
            turn_workspaces.clear()
            t_marker = {}
            t_ref = {}
            if cur_bound_matches:
                for msg in result.messages:
                    if not msg.turn_id:
                        continue
                    matched = cur_bound_matches.get(msg.id)
                    if not matched:
                        continue
                    cand, occ = matched
                    resolved_proj = _resolve_proj(getattr(cand, 'project', None))
                    if resolved_proj:
                        t_explicit.setdefault(msg.turn_id, set()).add(resolved_proj)
                        turn_workspaces.setdefault(msg.turn_id, set()).add(cand.project)
                        ref = _reference(client, session_id, _history_key(cand, occ, client=client))
                        if cand.at is not None:
                            marker = (cand.at, sess_hist_index.get(ref, -1))
                            prev_m = t_marker.get(msg.turn_id)
                            if prev_m is None or marker > prev_m:
                                t_marker[msg.turn_id] = marker
                                t_ref[msg.turn_id] = ref

            p_explicit = set(initial_prev_explicit) if initial_prev_explicit else None
            p_marker = initial_prev_marker
            p_ref = initial_prev_ref
            p_workspaces = initial_prev_workspaces
            t_active_projects = {}
            for turn in result.turns:
                if turn.id in t_explicit:
                    p_explicit = t_explicit[turn.id]
                    if turn.id in t_marker:
                        p_marker = t_marker[turn.id]
                        p_ref = t_ref.get(turn.id)
                    t_active_projects[turn.id] = p_explicit
                    p_workspaces = turn_workspaces[turn.id]
                    continue
                newer = _latest_prior_sess_hist(turn.started_at, contending, after_marker=p_marker)
                if newer is not None:
                    p_workspaces = {sess_hist[newer[3]][0].project}
                turn_workspaces[turn.id] = p_workspaces
                if turn.id in stored_turn_ids:
                    if newer is not None:
                        rp, nat, nref, nidx = newer
                        stored_proj = {rp}
                        p_explicit = stored_proj
                        p_marker = (nat, nidx)
                        p_ref = nref
                    else:
                        stored_proj = set(p_explicit) if p_explicit else None
                    if stored_proj:
                        t_active_projects[turn.id] = stored_proj
                    elif sess_proj:
                        t_active_projects[turn.id] = {sess_proj}
                    continue
                if newer is not None:
                    rp, nat, nref, nidx = newer
                    resolved_cont = {rp}
                    p_marker = (nat, nidx)
                    p_ref = nref
                else:
                    resolved_cont = set(p_explicit) if p_explicit else None
                if resolved_cont:
                    t_explicit[turn.id] = resolved_cont
                    p_explicit = resolved_cont
                    t_active_projects[turn.id] = resolved_cont
                elif sess_proj:
                    t_active_projects[turn.id] = {sess_proj}
            return contending, t_explicit, t_active_projects, p_explicit, p_marker, p_ref

        def _bound_state_key(bound_dict):
            return frozenset(
                (mid, _reference(client, session_id, _history_key(c, o, client=client)))
                for mid, (c, o) in bound_dict.items()
            )

        bound_matches = dict(agy_bound_matches or {})
        best_bound = dict(issued_bound_pins) if issued_bound_pins else {}
        seen_bound_states = {_bound_state_key(bound_matches)}
        converged = False
        max_iters = len(result.turns) + 2
        for _ in range(max_iters):
            (
                batch_contending_refs,
                turn_explicit_projects,
                turn_active_projects,
                prev_explicit,
                prev_marker,
                prev_explicit_ref,
            ) = _resolve_turn_attribution(bound_matches)
            agy_matches = _align_agy_prompts(
                history_by_session,
                loose_for_matching,
                client,
                session_id,
                result.messages,
                project_db,
                working_dir=working_dir,
                catalog=catalog,
                root=root,
                turn_active_projects=turn_active_projects,
                use_loose_align_ats=False,
                pinned_matches=issued_bound_pins or None,
                exclude_refs=reserved_bound_refs or None,
                rebuild=rebuild,
            )
            next_bound = {
                mid: pair for mid, pair in agy_matches.items()
                if getattr(pair[0], 'session_id', None)
            }
            if len(next_bound) > len(best_bound) or (len(next_bound) == len(best_bound) and next_bound):
                best_bound = dict(next_bound)
            next_key = _bound_state_key(next_bound)
            if next_key == _bound_state_key(bound_matches):
                converged = len(next_bound) >= len(best_bound)
                break
            if next_key in seen_bound_states:
                break
            seen_bound_states.add(next_key)
            bound_matches = next_bound

        if not converged:
            pinned = dict(issued_bound_pins)
            pinned.update(best_bound if len(best_bound) >= len(bound_matches) else bound_matches)
            for _ in range(len(result.messages) + 1):
                (
                    batch_contending_refs,
                    turn_explicit_projects,
                    turn_active_projects,
                    prev_explicit,
                    prev_marker,
                    prev_explicit_ref,
                ) = _resolve_turn_attribution(pinned)
                agy_matches = _align_agy_prompts(
                    history_by_session,
                    loose_for_matching,
                    client,
                    session_id,
                    result.messages,
                    project_db,
                    working_dir=working_dir,
                    catalog=catalog,
                    root=root,
                    turn_active_projects=turn_active_projects,
                    use_loose_align_ats=False,
                    pinned_matches=pinned,
                    exclude_refs=reserved_bound_refs or None,
                    rebuild=rebuild,
                )
                final_bound = {
                    mid: pair for mid, pair in agy_matches.items()
                    if getattr(pair[0], 'session_id', None)
                }
                if _bound_state_key(final_bound) == _bound_state_key(pinned):
                    break
                pinned = final_bound

        if isinstance(result.cursor, dict):
            result.cursor['last_explicit_projects'] = sorted(prev_explicit) if prev_explicit else None
            result.cursor['last_explicit_at'] = prev_marker[0] if prev_marker is not None else None
            result.cursor['last_explicit_ref'] = prev_explicit_ref

    turns_by_id = {turn.id: turn for turn in result.turns}
    preserved_turn_ids = stored_turn_ids | store.saved_turn_ids(project_db, root, client, session_id, owners.cache)

    def _runs_here(turn_id):
        """Whether the turn ran in `root`: in the workspace that its Antigravity prompt names, or else
        in the session's own directory."""
        projects = turn_explicit_projects.get(turn_id)
        if projects:
            named = {path: _resolve_proj(path) for path in turn_workspaces.get(turn_id) or ()}
            return str(root) in (
                {owners.owner(turn_id, path) or project for path, project in named.items()}
                | (set(projects) - set(named.values())))
        if turn_id in stored_turn_ids:
            return True
        owner = owners.owner(turn_id, working_dir) if working_dir else None
        return bool(effective_own_belongs) if owner is None else owner == str(root)

    def _compaction_belongs(comp_idx, comp):
        if client != 'agy':
            return bool(effective_own_belongs)
        comp_turn_ids = result.cursor.get('compaction_turn_ids') if isinstance(result.cursor, dict) else None
        if isinstance(comp_turn_ids, list) and comp_idx < len(comp_turn_ids):
            owning_turn_id = comp_turn_ids[comp_idx]
            if owning_turn_id is not None:
                if owning_turn_id in turns_by_id and _touches(
                    turns_by_id[owning_turn_id],
                    root,
                    working_dir,
                    touch_cache=touch_cache,
                    catalog=catalog,
                    session_id=session_id,
                    preserve_removed_worktrees=(owning_turn_id in preserved_turn_ids),
                    client=client,
                    owners=owners,
                    env=env,
                ):
                    return True
                if owning_turn_id in stored_turn_ids:
                    return True
                return _runs_here(owning_turn_id)
            newer = _latest_prior_sess_hist(comp.at, batch_contending_refs, after_marker=initial_prev_marker)
            if newer is not None:
                return str(root) == newer[0]
            if initial_prev_explicit:
                return str(root) in initial_prev_explicit
            return bool(effective_own_belongs)
        owning_turn = None
        if comp.at is not None:
            for turn in reversed(result.turns):
                if turn.started_at is not None and turn.started_at <= comp.at:
                    owning_turn = turn
                    break
        elif result.turns:
            owning_turn = result.turns[-1]
        if owning_turn is not None:
            if (
                _touches(
                    owning_turn,
                    root,
                    working_dir,
                    touch_cache=touch_cache,
                    catalog=catalog,
                    session_id=session_id,
                    preserve_removed_worktrees=(owning_turn.id in preserved_turn_ids),
                    client=client,
                    owners=owners,
                    env=env,
                )
                or owning_turn.id in stored_turn_ids
            ):
                return True
            return _runs_here(owning_turn.id)
        newer = _latest_prior_sess_hist(comp.at, batch_contending_refs, after_marker=initial_prev_marker)
        if newer is not None:
            return str(root) == newer[0]
        if initial_prev_explicit:
            return str(root) in initial_prev_explicit
        return bool(effective_own_belongs)

    # A turn whose working directory is elsewhere still belongs to `root` when it changed one of
    # this project's own files (gap I: "a session started in a parent directory" — a turn run
    # from a meta-repository that edited a file inside this child repository) or when its matched
    # `agy` history entry names a workspace inside `root`.
    ran_here = {turn.id for turn in result.turns if _runs_here(turn.id)}
    turns = [
        turn for turn in result.turns
        if _touches(turn, root, working_dir, touch_cache=touch_cache, catalog=catalog, session_id=session_id,
                    preserve_removed_worktrees=(turn.id in preserved_turn_ids), client=client, env=env, owners=owners)
        or turn.id in ran_here
    ]
    if client == 'agy' and turns and catalog is not None and store._table_exists(project_db, '_layout_migration_preserved'):
        saved_loose_ids = set(store.agy_loose_match_ats(catalog, root, session_id=session_id).keys())
        saved_legacy_refs = store.agy_loose_legacy_match_ats(catalog, root, session_id=session_id)
        if saved_legacy_refs:
            for mrow in project_db.execute(
                'SELECT msg_id, reference FROM _layout_migration_preserved WHERE client=? AND session_id=?',
                (client, session_id),
            ).fetchall():
                if mrow[1] and mrow[1] in saved_legacy_refs:
                    saved_loose_ids.add(mrow[0])
        if saved_loose_ids:
            belonging_turn_ids = {turn.id for turn in turns}
            excluded_ids = {turn.id for turn in result.turns} - belonging_turn_ids
            belonging_messages = (
                [m for m in result.messages if m.turn_id not in excluded_ids]
                if effective_own_belongs
                else [m for m in result.messages if m.turn_id in belonging_turn_ids]
            )
            if belonging_messages:
                loose_anchor_messages = [m for m in belonging_messages if m.id in saved_loose_ids and m.id not in issued_bound_pins]
                if loose_anchor_messages:
                    loose_anchor_ids = {m.id for m in loose_anchor_messages}
                    claimed_other_refs = {
                        _reference(client, session_id, _history_key(c, o, client=client))
                        for mid, (c, o) in agy_matches.items()
                        if mid not in loose_anchor_ids
                    }
                    root_by_session = {
                        session_id: [
                            pair
                            for pair in history_by_session.get(session_id, ())
                            if _resolve_proj(getattr(pair[0], 'project', None)) == str(root)
                        ]
                    }
                    refined = _align_agy_prompts(
                        root_by_session,
                        loose_for_matching,
                        client,
                        session_id,
                        loose_anchor_messages,
                        project_db,
                        working_dir=working_dir,
                        catalog=catalog,
                        root=root,
                        turn_active_projects=turn_active_projects,
                        use_loose_align_ats=True,
                        exclude_refs=(claimed_other_refs | reserved_bound_refs) or None,
                        rebuild=rebuild,
                    )
                    for mid in loose_anchor_ids:
                        agy_matches.pop(mid, None)
                    for mid, val in refined.items():
                        if mid in loose_anchor_ids:
                            agy_matches[mid] = val
    compactions = [comp for comp_idx, comp in enumerate(result.compactions) if _compaction_belongs(comp_idx, comp)]
    belongs = bool(turns) or bool(compactions) or (bool(effective_own_belongs) and not result.turns and not result.compactions)
    if client == 'agy' and external_ref_holders is not None and agy_matches:
        if belongs:
            _belonging_turn_ids = {turn.id for turn in turns}
            _excluded_turn_ids = {turn.id for turn in result.turns} - _belonging_turn_ids
            _belonging_msg_ids = (
                {m.id for m in result.messages if m.turn_id not in _excluded_turn_ids}
                if effective_own_belongs
                else {m.id for m in result.messages if m.turn_id in _belonging_turn_ids}
            )
        else:
            _belonging_msg_ids = set()
        for mid, (cand, occ) in agy_matches.items():
            if mid not in _belonging_msg_ids:
                ext_ref = _reference(client, session_id, _history_key(cand, occ, client=client))
                external_ref_holders[ext_ref] = (client, session_id, mid)
    owners.flush()  # before the project's own rows: a stored turn always has its record
    for finding in result.findings:
        detail = finding.get('detail') if isinstance(finding, dict) else finding.detail
        kind = finding.get('kind') if isinstance(finding, dict) else finding.kind
        store.record_finding(catalog, client, entry.path, kind, detail, time.time())
    if belongs:
        # One transaction for this whole session's increment -- messages, their search rows,
        # turns (and the search row a final answer earns), compactions, the incomplete marker
        # (task B2): under the connection's own autocommit mode (`isolation_level=None`,
        # store._busy_connect), each bare `execute` used to commit on its own, so a hook killed
        # between a message's own insert and its search-table row (Claude Code's SessionEnd
        # kills at a 1s timeout; first imports are known to overrun) left that message
        # permanently unsearchable -- `message_exists` already sees it as stored on every later
        # import and never retries the row that would have filled in the missing search entry.
        # A `BEGIN` here (and the `COMMIT` at the end of this block) makes the whole increment
        # atomic: a kill anywhere inside it leaves nothing of this session's own call written at
        # all, exactly as if that call had not run, and the next one redoes it from scratch.
        project_db.execute('BEGIN')
        turn_ids = {turn.id for turn in turns}
        excluded_turn_ids = {turn.id for turn in result.turns} - turn_ids
        messages = (
            [message for message in result.messages if message.turn_id not in excluded_turn_ids]
            if effective_own_belongs
            else [message for message in result.messages if message.turn_id in turn_ids]
        )
        ats = [message.at for message in messages if message.at is not None]
        ats += [turn.started_at for turn in turns if turn.started_at is not None]
        ats += [comp.at for comp in compactions if comp.at is not None]
        first_at = min(ats) if ats else None
        last_at = max(ats) if ats else None
        # M3: opportunistic, never a reason to fail the import -- not every reader's cursor
        # carries these keys yet, and `result.cursor` can be a plain dict with no such entry at all.
        cursor_dict = result.cursor if isinstance(result.cursor, dict) else {}
        last_context_tokens = cursor_dict.get('last_context_tokens')
        last_context_window = cursor_dict.get('last_context_window')
        store.upsert_session(project_db, client, session_id, working_dir, front_end, model, first_at, last_at,
                             last_context_tokens=last_context_tokens, last_context_window=last_context_window,
                             name=name)
        # A client's history can be complete only for one front end (OpenCode's TUI): a session
        # from another front end on that client gets rule 4, not rule 5, even though the client
        # as a whole has no complete history.
        complete_history = (getattr(reader, 'COMPLETE_HISTORY', False)
                            or (client == 'opencode' and front_end != 'tui'))
        activated = paths.is_active()
        # Rule 5's own "started after activation" is about the SESSION, not about this one call's
        # own increment (non-blocking finding of the milestone review): on an incremental read,
        # `first_at` above is only the earliest timestamp THIS batch happens to carry, which for
        # a session already imported across several earlier calls is not its true first message
        # at all. `sessions.first_at` already accumulates the genuine minimum across every call
        # (`store.upsert_session`'s own `MIN(...)`); read it back, right after writing it, rather
        # than reusing the batch-local variable.
        session_row = project_db.execute(
            'SELECT first_at FROM sessions WHERE client=? AND session_id=?', (client, session_id)).fetchone()
        session_first_at = session_row['first_at'] if session_row and session_row['first_at'] is not None else first_at
        started_after = activated and (session_first_at or 0) >= _activation_time()
        ledger_ids = [message.client_id for message in messages if getattr(message, 'client_id', None)]
        known_ids = _ledger_known(ledger_ids)
        # OpenCode's prompt history is text-only (no session, no time): a textual match against
        # it is only meaningful evidence for a session the TUI itself could have produced it in.
        # A `run`/headless session's prompt happening to equal an unrelated, unsent TUI draft is
        # coincidence, never the operator's (design contract, "OpenCode origin"); gating the pool
        # per session rather than trusting rule 4's plain no-match keeps that prompt `unknown`.
        # How many existing operator messages of this session already carry a given normalized
        # text: the skip count that lets a repeated prompt or a paste with the same surrounding
        # text match the *next* history entry with that text, not the first one again (stable
        # references across the session file's own disappearance; design contract, "Matching and
        # references").
        existing_norm_counts = Counter(
            match.normalize(row['text']) for row in project_db.execute(
                'SELECT text FROM messages WHERE client=? AND session_id=? AND origin=?',
                (client, session_id, 'operator')).fetchall())
        has_any_history = bool(history_by_session or loose_for_matching)
        for message in messages:
            if store.message_exists(project_db, client, session_id, message.id):
                continue
            normalized = match.normalize(message.text)
            if agy_matches is not None:
                matched_pair = agy_matches.get(message.id)
                prompt_match = (matched_pair is not None) if has_any_history else None
            else:
                skip = existing_norm_counts[normalized]
                prompt_match, matched_pair = _match_prompt(
                    history_by_session, loose_for_matching, session_id, message.text, skip=skip)
            classify_text = (
                ''
                if (
                    client == 'agy'
                    and message.client_marked_origin == 'injected'
                    and (
                        origin.is_kit_envelope(message.text)
                        or message.text.lstrip().startswith(origin.SUPERVISION_MARKERS)
                    )
                )
                else message.text
            )
            decided, rule = origin.classify(
                classify_text, message.at, message.client_marked_origin, prompt_match,
                complete_history, started_after, known_to_ledger=getattr(message, 'client_id', None) in known_ids)
            if decided == 'operator':
                if matched_pair is not None:
                    candidate, occurrence = matched_pair
                    key = _history_key(candidate, occurrence, client=client)
                else:
                    key = 'msg:' + str(message.id)
                incomplete = False
                state = 'imported' if not activated or (message.at or 0) < _activation_time() else 'open'
                added = _insert_operator_message(project_db, client, session_id, message.id, message.turn_id,
                                                 message.at, message.text, rule, key, state, incomplete)
                if added:
                    existing_norm_counts[normalized] += 1
                    stats['operator_messages_added'] += 1
                    if client == 'agy' and matched_pair is not None:
                        if not getattr(candidate, 'session_id', None):
                            store.record_agy_loose_match(catalog, root, session_id, message.id, candidate.at)
                        else:
                            expected_ref = _reference(client, session_id, key)
                            stored_row = project_db.execute(
                                'SELECT reference FROM messages WHERE client=? AND session_id=? AND msg_id=?',
                                (client, session_id, message.id),
                            ).fetchone()
                            if stored_row and stored_row[0] == expected_ref:
                                store.record_agy_bound_match(catalog, root, session_id, message.id, expected_ref)
            else:
                added = store.insert_message(project_db, client, session_id, message.id, message.turn_id,
                                             message.at, message.text, decided, rule, None, None)
            if added:
                stats['messages_added'] += 1
        for turn in turns:
            if store.upsert_turn(project_db, client, session_id, turn):
                stats['turns_added'] += 1
        for compaction in compactions:
            if store.insert_compaction(project_db, client, session_id, compaction):
                stats['compactions_added'] += 1
        stats['checkpoints_added'] += _store_checkpoints(
            project_db, client, session_id,
            turns if client == 'agy' else [turn for turn in turns if turn.id in ran_here], last_context_tokens)
        # Scoped to `belongs` (own session or one it only touched), matching every other record
        # this block writes for this session: the after-compaction text asks this same store for
        # the same session id regardless of which made it belong here (task item 7).
        if result.incomplete:
            store.mark_import_incomplete(project_db, client, session_id, time.time())
        else:
            store.clear_import_incomplete(project_db, client, session_id)
        project_db.commit()
    elif not result.incomplete and store.import_incomplete(project_db, client, session_id):
        store.clear_import_incomplete(project_db, client, session_id)
        project_db.commit()
    # 'partial', never 'complete' or 'unrelated', when the reader itself stopped short of the
    # deadline (task item 7, and task A4: a session started in a parent repository whose FIRST
    # read is cut by the time budget before it ever finds a turn that touches a child project
    # must not be marked 'unrelated' -- the skip-check above treats 'unrelated' exactly like
    # 'complete' (an unchanged inode/size is reason enough to skip it forever), which is correct
    # for a file genuinely read to the end and found not to belong, but wrong for one this call
    # never finished reading at all: a later turn of the SAME session, already sitting past the
    # cut point in the very same file, would never be looked at again once the file stops
    # growing (review A4: "`importer.py:464` puts `unrelated` ahead of `partial`, so every later
    # import skips it"). `result.incomplete` is checked first, before `belongs` is even asked,
    # so an incomplete read is always resumed from `result.cursor` regardless of what little it
    # managed to classify so far.
    status = 'partial' if result.incomplete else ('unrelated' if not belongs else 'complete')
    # Review finding 1: `own_belongs=live_own_belongs`, never `effective_own_belongs` or
    # `belongs` -- only this call's own, undecorated live resolution is ever written to the
    # catalog's `own_belongs` column, so a later call's fallback can trust it as genuine
    # evidence rather than something an earlier fallback (or a touch-only `belongs`) already
    # laundered into looking the same. `put_file_state` itself preserves the existing stored
    # value whenever this round's own resolution is `None` (COALESCE), so a worktree's removal
    # never erases what an earlier, successful resolution already established.
    store.put_file_state(catalog, client, entry.path, root, 'session', session_id, token_a, token_b,
                         result.cursor, status, time.time(), working_dir, own_belongs=live_own_belongs)
    catalog.commit()
    return stats


def _store_checkpoints(project_db, client, session_id, turns, context_tokens):
    count = 0
    for turn in turns:
        final = None if turn.final_answer_is_commentary else turn.final_answer
        body, missing = checkpoint.extract_checkpoint(final)
        if turn.commentary_checkpoint and not checkpoint.is_valid_checkpoint(body):
            body, missing = turn.commentary_checkpoint, []
        if body is not None:
            cp_at = getattr(turn, 'checkpoint_at', None)
            if cp_at is None:
                cp_at = turn.ended_at or turn.started_at
            cp_tokens = getattr(turn, 'checkpoint_tokens', None) if client == 'agy' else context_tokens
            if store.insert_checkpoint(
                project_db, client, session_id, turn.id, cp_at,
                body, cp_tokens, missing, refresh=client in ('codex', 'agy') and checkpoint.is_valid_checkpoint(body),
            ):
                count += 1
    return count


def _merge(totals, increment):
    for key, value in increment.items():
        totals[key] = totals.get(key, 0) + value


def _history_only_sessions(reader, client, project_db, catalog, root, history_by_session, discovered_ids,
                           deadline=None, env=None, external_ref_holders=None, rebuild=False,
                           moved_sessions=None, touch_cache=None):
    """Sessions a client's prompt history still holds whose own file is gone (gap A): every
    message such a session has is the prompt history's own, in order, each stored exactly as a
    file-sourced operator message would be, under the same stable reference (`_history_key`).
    Only a reader that can tell which project a history-only session belongs to (`history_project`,
    e.g. Claude's `project` field or Antigravity CLI's `workspace`) participates, excluding any
    session IDs reported by `excluded_sessions` (such as `agy` child subagents); without
    `history_project`, entries stay unclassified rather than guessed into a project they may not
    belong to.

    `history_project` resolves a project root with a `git` subprocess (`paths.project_root`);
    called once per distinct `entry.project` string, memoized here, instead of once per
    history-only session (measured: 1,615 sessions on this machine, almost all sharing a
    handful of working directories, took 5.6s unmemoized — the startup budget's whole point).
    `deadline`, a `time.monotonic()` value, additionally bounds the loop itself for whatever
    distinct-project variety a cache cannot absorb.

    A session whose file still exists (`session_id in discovered_ids`) is not skipped outright
    any more (task item 2): a *built-in* client command typed with arguments -- a model switch,
    a rename, a goal and its text -- is an operator message of that session by the origin rule
    just as a typed prompt is, but the client writes no record of it to the session file at all,
    of any shape (verified: no origin, no record of any kind near that timestamp). Its own
    prompt-history entry is then the only source, exactly as for a history-only session, so the
    same recovery runs here too -- narrowed to `match.is_command_with_args` candidates only,
    since an ordinary typed prompt of a file-backed session already has its own file message
    (found by the main per-message loop above) and a *custom* command/skill invocation typed
    with arguments is stored there too, as what was typed (`session_scan.command_as_typed`), so
    it already matched that file message there under this very same stable reference; the
    dedup check below (shared with the history-only case) is what keeps either from ever being
    inserted a second time here. A bare command/skill invocation and shell-mode input stay out
    of a file-backed session exactly as they already did (design contract item 5): never a
    candidate in the first place.
    """
    if not hasattr(reader, 'history_project'):
        return {'messages_added': 0, 'sessions_added': 0}
    excluded_ids = set()
    if hasattr(reader, 'excluded_sessions'):
        try:
            raw_excluded = reader.excluded_sessions(env)
        except ReaderError:
            return {'messages_added': 0, 'sessions_added': 0}
        if raw_excluded is None:
            return {'messages_added': 0, 'sessions_added': 0}
        excluded_ids = set(raw_excluded)
    project_cache = {}
    session_project_cache = {}

    def cached_project(entry, sid):
        key = getattr(entry, 'project', None)
        if not key:
            return None
        cache_key = (sid, key)
        if cache_key in session_project_cache:
            return session_project_cache[cache_key]
        if key not in project_cache:
            live_root = reader.history_project(entry)
            live_is_wt = False
            if live_root is not None and os.path.exists(key):
                info_root, info_wt = paths.project_root_info(key)
                live_is_wt = bool(info_wt and info_root == live_root)
            project_cache[key] = (live_root, live_is_wt)
        live_root, live_is_wt = project_cache[key]
        resolved = None
        if live_root is not None:
            if catalog is not None and sid:
                exact = store.known_workspace_entry(catalog, sid, key)
                if _should_preserve_known_workspace(key, exact, live_root, live_is_wt):
                    resolved = exact[0]
                else:
                    store.record_known_workspace(
                        catalog, sid, key, live_root, is_worktree=live_is_wt, replace=bool(rebuild)
                    )
                    resolved = live_root
            else:
                resolved = live_root
        elif catalog is not None and sid and not os.path.exists(key):
            resolved = store.known_workspace_project(catalog, sid, key)
        session_project_cache[cache_key] = resolved
        return resolved

    added_messages = added_sessions = 0
    for session_id, pairs in history_by_session.items():
        if deadline is not None and time.monotonic() > deadline:
            break
        if session_id in excluded_ids:
            continue
        if store.session_retired_for_root(catalog, client, session_id, root):
            continue
        file_backed = session_id in discovered_ids
        ordered = sorted(pairs, key=lambda pair: pair[0].at if pair[0].at is not None else 0)
        # The project a session's own prompt-history entries name (`entry.project`, resolved
        # through `history_project`) decides whether this session is even a candidate for THIS
        # project's store -- for a history-only session as much as a file-backed one (the exact
        # defect this closes): `discovered_ids` names every session this CLIENT's files hold
        # ANYWHERE on the machine (discovery walks every project directory, not just `root`'s
        # own), so "file-backed" alone never meant "belongs to this project" -- it only ever
        # meant "exists somewhere". Skipping this check for a file-backed session let a built-in
        # command typed in one project's session reach every OTHER project's store too (its own
        # `root` never entered into it at all): measured on this machine, 14 of 19 such rows in
        # one store and 23 in another, all from sessions of other projects entirely. A real
        # per-turn belonging check (`_belongs`/`_touches`, main loop above) already protects an
        # ordinary file-sourced message; a built-in command has no turn of its own to run that
        # check against, so this is the one place it must run instead.
        session_fallback_project = None
        for entry, _occurrence, _normalized in ordered:
            session_fallback_project = cached_project(entry, session_id)
            if session_fallback_project:
                break
        matching = []
        resolved_other = False
        any_unresolved = False
        for pair in ordered:
            entry = pair[0]
            entry_project = (
                cached_project(entry, session_id)
                if getattr(entry, 'project', None)
                else session_fallback_project
            )
            if entry_project == str(root):
                matching.append(pair)
            else:
                if entry_project is not None:
                    resolved_other = True
                else:
                    any_unresolved = True
                if client == 'agy' and external_ref_holders is not None and entry_project is not None:
                    if not file_backed or match.is_command_with_args(entry.text):
                        ext_ref = _reference(client, session_id, _history_key(entry, pair[1], client=client))
                        external_ref_holders.setdefault(ext_ref, (client, session_id, f'ext-hist:{entry_project}:{pair[1]}'))
        if not matching:
            if (
                not file_backed
                and resolved_other
                and not any_unresolved
                and moved_sessions is not None
                and catalog is not None
            ):
                file_rows = catalog.execute(
                    'SELECT own_belongs, working_dir FROM files WHERE client=? AND session_id=? AND project_root=?',
                    (client, session_id, str(root)),
                ).fetchall()
                is_touch_only = any(row[0] == 0 for row in file_rows)
                wd_still_here = False
                for _ob, f_wd in file_rows:
                    if not f_wd:
                        continue
                    wd_resolved = _resolve_project_with_catalog(f_wd, catalog, session_id=session_id, replace=False)
                    if wd_resolved is None or wd_resolved == str(root):
                        wd_still_here = True
                        break
                touches_here = False
                if (
                    not is_touch_only
                    and not wd_still_here
                    and store._table_exists(project_db, '_layout_migration_preserved_extra')
                ):
                    pres_wd = next((row[1] for row in file_rows if row[1]), None)
                    for tn, rjson in project_db.execute(
                        'SELECT table_name, row_json FROM _layout_migration_preserved_extra'
                    ).fetchall():
                        if tn != 'turns':
                            continue
                        prow = json.loads(rjson)
                        if prow.get('client') != client or prow.get('session_id') != session_id:
                            continue
                        if store._preserved_turn_touches_project(
                            prow.get('files_json'),
                            root,
                            pres_wd,
                            touch_cache=touch_cache,
                            catalog_conn=catalog,
                            session_id=session_id,
                            client=client,
                            turn_id=prow.get('turn_id'),
                            env=env,
                        ):
                            touches_here = True
                            break
                if not is_touch_only and not wd_still_here and not touches_here:
                    moved_sessions.add((client, session_id))
            continue
        if file_backed:
            # The file already covers everything but a built-in command with arguments (see the
            # docstring above): narrow the candidates instead of walking `matching` in full, so an
            # ordinary typed prompt — already stored from the file, under this very reference —
            # is never even considered for a second, "hist-"-numbered insertion here.
            candidates = [pair for pair in matching if match.is_command_with_args(pair[0].text)]
            if not candidates:
                continue
        else:
            candidates = matching
            session_existed = store.session_exists(project_db, client, session_id)
            if not session_existed:
                first_at = next((entry.at for entry, _occ, _norm in candidates if entry.at is not None), None)
                last_at = next((entry.at for entry, _occ, _norm in reversed(candidates) if entry.at is not None), None)
                store.upsert_session(project_db, client, session_id, None, None, None, first_at, last_at)
                added_sessions += 1
        activated = paths.is_active()
        # A file-backed session's own recovered entries get a distinct `hist-cmd-N` msg_id
        # namespace (never plain `hist-N`, the history-only numbering) purely so the two
        # schemes can never collide if this ever ran over the very same `pairs` twice; `N` is
        # this filtered list's own fixed position, stable across reimports like `ordered`'s.
        prefix = 'hist-cmd-' if file_backed else 'hist-'
        superseded_loose_ats = {}
        if client == 'agy':
            loose_match_map = store.agy_loose_match_ats(catalog, root, session_id=session_id)
            legacy_match_map = store.agy_loose_legacy_match_ats(catalog, root, session_id=session_id)
            bound_refs_by_norm = {}
            for entry, occurrence, normalized in candidates:
                if match.is_bare_command_or_shell(entry.text):
                    continue
                bound_refs_by_norm.setdefault(normalized, set()).add(
                    _reference(client, session_id, _history_key(entry, occurrence, client=client))
                )
            for row in project_db.execute(
                "SELECT msg_id, text, reference, at FROM messages WHERE client='agy' AND session_id=? AND origin='operator'",
                (session_id,),
            ).fetchall():
                ref = row['reference']
                if not ref:
                    continue
                norm = match.normalize(row['text'])
                if norm not in bound_refs_by_norm or ref in bound_refs_by_norm[norm]:
                    continue
                if row['msg_id'] in loose_match_map:
                    matched_at = loose_match_map[row['msg_id']]
                    superseded_loose_ats.setdefault(norm, []).append(
                        matched_at if matched_at is not None else row['at']
                    )
                    continue
                if ref in legacy_match_map:
                    matched_at = legacy_match_map[ref]
                    superseded_loose_ats.setdefault(norm, []).append(
                        matched_at if matched_at is not None else row['at']
                    )
                    continue
                loose_refs = {_reference('agy', session_id, 'loose:hist:' + norm)} | {
                    _reference('agy', session_id, f'occ:{k}:loose:hist:{norm}') for k in range(1, 64)
                }
                if ref in loose_refs:
                    superseded_loose_ats.setdefault(norm, []).append(row['at'])
        superseded_indices = set()
        if client == 'agy' and superseded_loose_ats:
            cands_by_norm = {}
            for index, (entry, occurrence, normalized) in enumerate(candidates):
                if not entry.session_id or match.is_bare_command_or_shell(entry.text):
                    continue
                key = _history_key(entry, occurrence, client=client)
                reference = _reference(client, session_id, key)
                msg_id = prefix + reference[3:]
                if store.message_exists(project_db, client, session_id, msg_id):
                    continue
                if project_db.execute('SELECT 1 FROM messages WHERE reference=?', (reference,)).fetchone():
                    continue
                cands_by_norm.setdefault(normalized, []).append((index, entry))
            for norm, loose_ats in superseded_loose_ats.items():
                cand_list = cands_by_norm.get(norm)
                if not cand_list:
                    continue
                matched_pairs = match.match_timestamps(
                    loose_ats,
                    [entry.at for _cand_idx, entry in cand_list],
                )
                for _loose_idx, pos in matched_pairs:
                    superseded_indices.add(cand_list[pos][0])
        for index, (entry, occurrence, normalized) in enumerate(candidates):
            # A bare command/skill invocation (no arguments) or shell-mode input is never a
            # message, in a history-only session exactly as in a file-backed one (design
            # contract item 5: "a bare command and shell-mode input are not messages"; the
            # defect this fixes stored every one of them as the operator's here, with no way for
            # a file-backed import of the same session to have ever disagreed).
            if match.is_bare_command_or_shell(entry.text):
                continue
            key = _history_key(entry, occurrence, client=client)
            reference = _reference(client, session_id, key)
            msg_id = prefix + reference[3:] if client == 'agy' else prefix + str(index)
            if store.message_exists(project_db, client, session_id, msg_id):
                continue
            if project_db.execute('SELECT 1 FROM messages WHERE reference=?', (reference,)).fetchone():
                continue
            if index in superseded_indices:
                continue
            state = 'imported' if not activated or (entry.at or 0) < _activation_time() else 'open'
            rule = 'history-only-session' if not file_backed else 'built-in-command-history-only'
            if _insert_operator_message(project_db, client, session_id, msg_id, None, entry.at, entry.text,
                                        rule, key, state, entry.incomplete):
                added_messages += 1
        project_db.commit()
    return {'messages_added': added_messages, 'sessions_added': added_sessions}


def import_project(root, env=None, budget_seconds=None, clients=None, rebuild=False):
    """Import every client file relevant to `root`. Returns a stats dict per client."""
    start = time.monotonic()
    # Milestone review 3, finding 1: the wall-clock moment this run started, before its own
    # fresh pass wrote anything -- threaded through to `apply_preserved_store_only_records` so
    # it only trusts a `files` row's `own_belongs`/`status` as THIS run's own finding, never a
    # stale reading an earlier run left behind for a session whose file this run never reached.
    wall_start = time.time()
    root = paths.canonical_project_root(root, env=env)
    if str(root).startswith('retired:'):
        return {}
    catalog, project_db = store.prepare_project_store(root, env=env, rebuild=rebuild)
    stats = {}
    timed_out = False
    deadline = (start + budget_seconds) if budget_seconds is not None else None
    # See PROGRESS_STEP above: only the untimed path (a bare `recall import`, or `--rebuild`)
    # ever reports progress, and only for a client that actually has new files to scan — a
    # no-op re-import of an already-seen machine stays silent.
    show_progress = budget_seconds is None
    external_ref_holders = {}
    moved_sessions = set()
    touch_cache = {}
    try:
        for client in (clients or CLIENT_MODULES):
            if deadline is not None and time.monotonic() > deadline:
                timed_out = True
                break
            reader = _reader(client)
            history_by_session, history_loose = _load_prompt_history(reader, env)
            totals = {'messages_added': 0, 'turns_added': 0, 'compactions_added': 0,
                     'files_scanned': 0, 'files_skipped': 0, 'files_unreadable': 0}
            discovered_ids = set()
            client_scanned = 0
            client_started = False
            # One shared connection for this whole client's share of the run, on a reader with a
            # single store all its sessions live in (OpenCode): opening and closing a fresh one
            # per session there (discovery, then `session_signature`, then `read_session`, for
            # every one of possibly hundreds of sessions on a no-op re-import) is what touched
            # the WAL's own `-shm` file 221 times for nothing new to read (task item 9).
            handle = reader.open_handle(env) if hasattr(reader, 'open_handle') else None
            use_cursor = False
            cursor_state = None
            client_timed_out = False
            try:
                disc_kwargs = {'deadline': deadline, 'handle': handle}
                try:
                    disc_params = inspect.signature(reader.discover_session_files).parameters
                except (TypeError, ValueError):
                    disc_params = {}
                has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in disc_params.values())
                if 'handle' not in disc_params and not has_varkw:
                    disc_kwargs.pop('handle', None)
                accepts_resume = 'resume_after' in disc_params or has_varkw
                use_cursor = (
                    accepts_resume
                    and hasattr(reader, 'load_discovery_cursor')
                    and hasattr(reader, 'save_discovery_cursor')
                )
                if use_cursor and budget_seconds is not None:
                    resume_after = reader.load_discovery_cursor(env, project_root=root)
                    disc_kwargs['resume_after'] = resume_after
                    cursor_state = {'last_cid': resume_after, 'completed': False}
                    if 'cursor_state' in disc_params or has_varkw:
                        disc_kwargs['cursor_state'] = cursor_state
                file_iter = reader.discover_session_files(env, **disc_kwargs)
                for entry in file_iter:
                    if budget_seconds is not None and time.monotonic() - start > budget_seconds:
                        timed_out = True
                        client_timed_out = True
                        break
                    discovered_ids.add(entry.session_id)
                    if entry.unreadable:
                        store.record_finding(catalog, client, entry.path, 'unreadable', entry.unreadable, time.time())
                        totals['files_unreadable'] += 1
                        if cursor_state is not None and entry.session_id:
                            cursor_state['last_cid'] = entry.session_id
                        continue
                    increment = _import_entry(reader, client, project_db, catalog, root, entry,
                                              history_by_session, history_loose, rebuild, env=env,
                                              deadline=deadline, handle=handle,
                                              external_ref_holders=external_ref_holders,
                                              touch_cache=touch_cache)
                    if increment:
                        _merge(totals, increment)
                        if show_progress and increment.get('files_scanned'):
                            if not client_started:
                                sys.stderr.write(f'recall import: {client}: scanning...\n')
                                sys.stderr.flush()
                                client_started = True
                            client_scanned += increment['files_scanned']
                            if client_scanned % PROGRESS_STEP == 0:
                                sys.stderr.write(f'recall import: {client}: {client_scanned} files scanned\n')
                                sys.stderr.flush()
                    if cursor_state is not None and entry.session_id:
                        file_state = store.get_file_state(catalog, client, entry.path, entry.session_id, root)
                        entry_incomplete = bool(file_state and file_state.get('status') == 'partial')
                        if entry_incomplete:
                            timed_out = True
                            client_timed_out = True
                            break
                        cursor_state['last_cid'] = entry.session_id
                if deadline is not None and (
                    time.monotonic() > deadline
                    or (cursor_state is not None and not cursor_state.get('completed'))
                ):
                    timed_out = True
                    client_timed_out = True
                if use_cursor:
                    if not client_timed_out:
                        reader.save_discovery_cursor(env, None, project_root=root)
                    elif budget_seconds is not None and cursor_state is not None and cursor_state.get('last_cid') is not None:
                        reader.save_discovery_cursor(env, cursor_state['last_cid'], project_root=root)
            finally:
                if handle is not None:
                    handle.close()
            if not timed_out:
                # One transaction for what the prompt history adds, as for a session's increment:
                # a kill leaves none of it, and the next import writes it again.
                project_db.execute('BEGIN')
                try:
                    increment = _history_only_sessions(reader, client, project_db, catalog, root,
                                                       history_by_session, discovered_ids,
                                                       deadline=deadline, env=env,
                                                       external_ref_holders=external_ref_holders,
                                                       rebuild=rebuild,
                                                       moved_sessions=moved_sessions,
                                                       touch_cache=touch_cache)
                    project_db.commit()
                except BaseException:
                    project_db.rollback()
                    raise
                _merge(totals, increment)
                if deadline is not None and time.monotonic() > deadline:
                    timed_out = True
            if show_progress and client_started:
                sys.stderr.write(f'recall import: {client}: done, {client_scanned} file(s) scanned\n')
                sys.stderr.flush()
            if timed_out:
                break
            stats[client] = totals
        # A no-op unless `store.open_project_db` above just rebuilt this project's own database
        # from an earlier layout version; then it restores the `state`/`reconciled_to` that
        # function preserved before re-deriving every record (task item 4). MUST run before
        # `apply_preserved_store_only_records` below: that function's own `messages` branch
        # (milestone review 4, finding 1) trusts this call's identity/reference lookups to decide
        # whether a message was already handled.
        store.apply_preserved_reconciliation(project_db, external_ref_holders=external_ref_holders)
        # Review finding 3: restores any turn/compaction/checkpoint/message the fresh pass above
        # could not re-derive (most often because the session's own file is gone), and every
        # after-compaction delivery regardless (the importer never writes it) -- except review round 2 finding 4, narrowed by review round 3 finding 1:
        # never for a session THIS SAME fresh pass just confirmed, live, belongs nowhere here
        # at all any more (own_belongs=0 AND status='unrelated', not a touch-only session's
        # permanent own_belongs=0 with status='complete') -- `catalog` and `wall_start` are
        # passed through so that check can read `files.own_belongs`/`status`/`last_scanned_at`
        # for this project, scoped to this run. Milestone review 4, finding 1: `messages` now
        # joins this restore too, any origin, not only an operator message -- the gap the review
        # found for a touch-only session's own message once its file is gone. Also a no-op unless
        # `open_project_db` just rebuilt.
        store.apply_preserved_store_only_records(
            project_db,
            catalog,
            root,
            wall_start,
            moved_sessions=moved_sessions,
            external_ref_holders=external_ref_holders,
            touch_cache=touch_cache,
            env=env,
        )
        project_db.commit()
    finally:
        project_db.close()
        catalog.close()
    stats['timed_out'] = timed_out
    stats['elapsed_seconds'] = time.monotonic() - start
    return stats


def import_session(root, client, session_id, path=None, env=None, budget=None, working_dir=None):
    """Import exactly one session, bypassing the whole-catalog scan: what a turn-end/session-end
    hook calls (design contract section 5a, "Imports the session's own file"; gap G), and what
    `recall import --client CLIENT --session ID [--budget SECONDS]` runs (section 5a's own form,
    which the OpenCode plugin calls at turn end).

    Without `path` (Claude/Codex's hook gives its own `transcript_path`; OpenCode has one shared
    database and never needs to) this resolves the client's own single store file through
    `reader._db_path` when the reader exposes one (OpenCode), or else degrades to a tightly
    budgeted `import_project` scoped to this client only (`budget`, default 1 second), so a hook
    payload missing the field still returns promptly rather than scanning the whole machine's
    history for this client under the usual multi-second budget.

    Codex: `path` names one physical file, and its records are stored under the session the
    caller names (`session_id`, from a hook's own payload). A whole-project import takes the
    session from the file instead, and every file of a resumed rollout carries the session's one
    constant id (`codex_reader._session_id_and_worker`). Whether a hook's payload names that same
    id after a resume has not been observed natively. If it named another, the hook's records
    and a later whole-project import's would sit under two sessions: no code merges them.
    """
    root = paths.canonical_project_root(root, env=env)
    if str(root).startswith('retired:'):
        return {}
    reader = _reader(client)
    resolved_entry = None
    if not path and hasattr(reader, 'resolve_session_file'):
        try:
            resolved_entry = reader.resolve_session_file(session_id, env=env)
        except ReaderError as error:
            catalog = store.open_catalog_db(env)
            try:
                target = str(paths.agy_home(env) / 'conversation_summaries.db') if client == 'agy' else session_id
                store.record_finding(catalog, client, target, 'unreadable', str(error), time.time())
                catalog.commit()
            finally:
                catalog.close()
            return {client: {'files_unreadable': 1}}
        if resolved_entry is None or resolved_entry.unreadable:
            catalog = store.open_catalog_db(env)
            try:
                if resolved_entry is not None and resolved_entry.path:
                    target = resolved_entry.path
                elif hasattr(reader, 'transcript_path_for'):
                    target = reader.transcript_path_for(session_id, env=env)
                else:
                    target = session_id
                detail = (
                    str(resolved_entry.unreadable)
                    if resolved_entry is not None and resolved_entry.unreadable
                    else 'transcript not found'
                )
                store.record_finding(catalog, client, target, 'unreadable', detail, time.time())
                catalog.commit()
            finally:
                catalog.close()
            return {client: {'files_unreadable': 1}}
        path = resolved_entry.path
    elif not path and hasattr(reader, '_db_path'):
        path = str(reader._db_path(env))
    if not path:
        return import_project(root, env=env, budget_seconds=budget if budget is not None else 1.0, clients=[client])
    # Task item 7: this one file's own read must stay inside the same budget, even on its
    # first, largest read (measured: 2.4s/22s/16s on this machine's biggest Claude/Codex
    # files) -- a hook's own ~1s to run (design contract 7a) depended on `read_session` always
    # finishing in one call, which a 39 MB/26 MB-compressed file does not guarantee.
    deadline = time.monotonic() + (budget if budget is not None else 1.0)
    catalog, project_db = store.prepare_project_store(root, env=env)
    # Task item 9: the one connection this single session's own `session_signature` and
    # `read_session` calls would otherwise each open for themselves.
    handle = reader.open_handle(env) if hasattr(reader, 'open_handle') else None
    try:
        history_by_session, history_loose = _load_prompt_history(reader, env)
        info = _stat(path)
        if info[0] is None:
            store.record_finding(catalog, client, str(path), 'unreadable', 'vanished before read', time.time())
            catalog.commit()
            return {client: {'files_unreadable': 1}}
        from .reader import session_file
        if resolved_entry is not None:
            entry = (
                session_file(
                    resolved_entry.path,
                    resolved_entry.client,
                    resolved_entry.session_id,
                    working_dir=resolved_entry.working_dir or working_dir,
                    front_end=resolved_entry.front_end,
                    model=resolved_entry.model,
                    unreadable=resolved_entry.unreadable,
                )
                if working_dir and not resolved_entry.working_dir
                else resolved_entry
            )
        else:
            entry = session_file(path, client, session_id, working_dir=working_dir)
        touch_cache = {}
        increment = _import_entry(reader, client, project_db, catalog, root, entry,
                                  history_by_session, history_loose, rebuild=False, env=env,
                                  deadline=deadline, handle=handle,
                                  touch_cache=touch_cache) or {}
        return {client: increment}
    finally:
        if handle is not None:
            handle.close()
        project_db.close()
        catalog.close()


def refresh_codex_checkpoints(root, session_id, env=None, budget=2.0):
    """Replay just checkpoints for a Codex session catalogued by an older reader."""
    return refresh_codex_checkpoints_for_sessions(root, (session_id,), env=env, budget=budget)[session_id]


def refresh_codex_checkpoints_for_sessions(root, session_ids, env=None, budget=2.0):
    """Replay legacy checkpoints with one cooperative deadline for all selected sessions."""
    from .reader import session_file

    deadline = time.monotonic() + budget
    incomplete = {session_id: False for session_id in session_ids}
    if not incomplete:
        return incomplete
    reader = _reader('codex')
    version = reader.CHECKPOINT_CURSOR_VERSION
    catalog = store.open_catalog_db(env)
    project_db = None
    try:
        if len(incomplete) == 1:
            records = store.files_for_session(catalog, root, 'codex', next(iter(incomplete)))
        else:
            records = catalog.execute(
                "SELECT * FROM files WHERE client='codex' AND project_root=? ORDER BY path DESC",
                (str(root),)).fetchall()
        for record in records:
            session_id = record['session_id']
            if session_id not in incomplete:
                continue
            if record['own_belongs'] != 1 or record['status'] not in ('complete', 'partial'):
                continue
            indexed = json.loads(record['cursor']) if record['cursor'] else {}
            if (indexed or {}).get('checkpoint_version') == version:
                continue
            path = record['path']
            inode, size = _stat(path)
            if inode is None:
                incomplete[session_id] = True
                continue
            progress = store.get_codex_checkpoint_replay(catalog, root, session_id, path)
            cursor = None
            if progress and progress['version'] == version and progress['inode'] == inode and progress['size'] <= size:
                if progress['complete'] and progress['size'] == size:
                    continue
                cursor = json.loads(progress['cursor'])
            if time.monotonic() >= deadline:
                # Still inspect the remaining file metadata to identify every session whose
                # legacy replay remains pending, without reading another rollout.
                incomplete[session_id] = True
                continue

            try:
                result = reader.read_session(session_file(path, 'codex', session_id), cursor, deadline=deadline)
            except ReaderError as error:
                store.record_finding(catalog, 'codex', path, 'unreadable', str(error), time.time())
                incomplete[session_id] = True
                continue
            directory = result.cursor.get('cwd') or record['working_dir'] or ''
            if _belongs(directory, root) is not False:
                if project_db is None:
                    project_db = store.open_project_db(root, env)
                owners = store.TurnOwners(catalog, 'codex', session_id, root, project_db, path, env=env)
                with project_db:
                    project_db.execute('BEGIN')
                    _store_checkpoints(project_db, 'codex', session_id, [
                        turn for turn in result.turns
                        if owners.owner(turn.id, directory) in (None, str(root))], None)
                store.put_codex_checkpoint_replay(catalog, root, session_id, path, inode, size,
                                                   version, result.cursor, not result.incomplete)
            else:
                incomplete[session_id] = True
            incomplete[session_id] |= result.incomplete
        return incomplete
    finally:
        if project_db is not None:
            project_db.close()
        catalog.close()
