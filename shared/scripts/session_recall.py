#!/usr/bin/env python3
"""Build or search the discardable index of a frozen project corpus."""
import argparse
from contextlib import closing
import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time


def sha(data):
    return hashlib.sha256(data).hexdigest()


def revision(root):
    return subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"], text=True
    ).strip()


def relative_source(name, kind):
    path = Path(name)
    if path.is_absolute() or path.as_posix() != name or ".." in path.parts:
        raise ValueError(f"Invalid source path: {name}")
    if kind == "markdown" and (name in {"README.md", "AGENTS.md"} or
                               (path.parts[:1] == ("docs",) and path.suffix == ".md")):
        return path
    if kind == "claude-jsonl" and path.parent == Path("history") and path.suffix == ".jsonl":
        return path
    raise ValueError(f"Outside the permitted source types: {name}")


def verified_bytes(root, source):
    path = relative_source(source["path"], source["kind"])
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root, flags)
    try:
        for part in path.parts[:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError(f"Expected regular file: {path}")
            data = stream.read()
    finally:
        os.close(directory)
    if sha(data) != source["sha256"]:
        raise ValueError(f"Stale source: {path}")
    return data


def passages(source, data):
    lines = data.decode("utf-8").splitlines()
    if source["kind"] == "claude-jsonl":
        session = Path(source["path"]).stem
        seen = set()
        for number, line in enumerate(lines, 1):
            item = json.loads(line)
            message = item["message"]
            role = message["role"]
            if (item["sessionId"] != session or item["uuid"] in seen or
                    role != item["type"] or role not in {"user", "assistant"} or
                    not isinstance(message["content"], str)):
                raise ValueError(f"Ambiguous or unsupported transcript record at {source['path']}:{number}")
            seen.add(item["uuid"])
            yield number, number, item["timestamp"], role, item["uuid"], message["content"]
        return
    start = 0
    for end in range(len(lines) + 1):
        if end == len(lines) or not lines[end].strip():
            if start < end:
                yield start + 1, end, source.get("timestamp"), "document", "", "\n".join(lines[start:end])
            start = end + 1


def private_parent(index, root):
    parent = index.parent
    if parent.resolve().is_relative_to(root.resolve()) or parent.resolve() != parent.absolute():
        raise ValueError("The index needs a private directory outside the corpus, without symlink components")
    parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = parent.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Index directory must be owned by this user with mode 0700")
    if index.is_symlink() or index.exists() and not index.is_file():
        raise ValueError("Invalid index destination")


def build(args):
    private_parent(args.index, args.root)
    raw = args.build_manifest.read_bytes()
    if not args.manifest_sha256 or sha(raw) != args.manifest_sha256:
        raise ValueError("Frozen manifest digest mismatch")
    manifest = json.loads(raw)
    if manifest["revision"] != revision(args.root) or not manifest["project"]:
        raise ValueError("Project revision differs from frozen manifest")
    fd, filename = tempfile.mkstemp(dir=args.index.parent, prefix=".recall-")
    os.close(fd)
    try:
        with closing(sqlite3.connect(filename)) as db:
            db.executescript("""
                PRAGMA temp_store=MEMORY;
                CREATE TABLE manifest (body TEXT NOT NULL);
                CREATE VIRTUAL TABLE passage USING fts5(
                    body, path, first UNINDEXED, last UNINDEXED, stamp UNINDEXED,
                    role UNINDEXED, record_id UNINDEXED
                );
            """)
            db.execute("INSERT INTO manifest VALUES (?)", (raw.decode(),))
            seen = set()
            count = 0
            for source in manifest["sources"]:
                name = source["path"]
                if name in seen:
                    raise ValueError(f"Duplicate source: {name}")
                seen.add(name)
                for first, last, stamp, role, record_id, body in passages(source, verified_bytes(args.root, source)):
                    db.execute("INSERT INTO passage VALUES (?,?,?,?,?,?,?)",
                               (body, name, first, last, stamp, role, record_id))
                    count += 1
            if not count:
                raise ValueError("No passages in frozen manifest")
            db.commit()
        os.replace(filename, args.index)
    finally:
        Path(filename).unlink(missing_ok=True)
    print(f"Indexed {count} passages from {len(seen)} sources for {manifest['project']} at {manifest['revision']}.")


def search(args):
    words = " ".join(args.query).split()
    if not words:
        raise ValueError("Enter one or more search terms")
    match = " AND ".join('"' + word.replace('"', '""') + '"' for word in words)
    if args.index.is_symlink():
        raise ValueError("Index symlink refused")
    uri = args.index.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        manifest = json.loads(db.execute("SELECT body FROM manifest").fetchone()[0])
        if revision(args.root) != manifest["revision"]:
            raise ValueError("Current project revision differs from index")
        for source in manifest["sources"]:
            verified_bytes(args.root, source)
        total = db.execute("SELECT count(*) FROM passage WHERE passage MATCH ?", (match,)).fetchone()[0]
        rows = db.execute("""
            SELECT body,path,first,last,stamp,role,record_id FROM passage
            WHERE passage MATCH ? ORDER BY rank, path, first LIMIT ? OFFSET ?
        """, (match, args.page_size if args.page_size is not None else -1, args.offset))
        print(f"{total} matching passages in {manifest['project']} at {manifest['revision']}.")
        emitted = 0
        for body, name, first, last, stamp, role, record_id in rows:
            print(f"\n{name}:{first}-{last}  {stamp or 'undated'}  {role} {record_id}".rstrip())
            print(body)
            emitted += 1
        if emitted + args.offset < total:
            print(f"\nMore results: rerun with --offset {emitted + args.offset}.")


def legacy_main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--index", type=Path, default=Path(__file__).absolute().with_name("recall.sqlite"))
    parser.add_argument("--build-manifest", type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--page-size", type=int)
    parser.add_argument("query", nargs="*")
    args = parser.parse_args(argv)
    if args.offset < 0 or args.page_size is not None and args.page_size <= 0:
        parser.error("Use a nonnegative offset and positive page size")
    os.umask(0o077)
    try:
        if args.build_manifest:
            build(args)
        else:
            search(args)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"recall: {exc}\n")


def _memory_sys_path():
    """Where the `memory` package lives: beside this entry point when installed, or `shared/memory` in the source tree."""
    here = Path(__file__).resolve()
    sibling = here.parent / "memory"
    if sibling.is_dir():
        return str(here.parent)
    source_tree = here.parents[1] / "memory"
    if source_tree.is_dir():
        return str(here.parents[1])
    raise ImportError("the memory package was not found near " + str(here))


def _load_memory():
    sys.path.insert(0, _memory_sys_path())
    import memory.importer as importer
    import memory.paths as mpaths
    import memory.store as mstore
    import memory.slices as slices
    import memory.register as register
    return importer, mpaths, mstore, slices, register


def _resolve_project_worktree(args, mpaths):
    """Resolve `args.project` (or cwd) to `(root, is_linked, checkout_root)` via `project_worktree_info`."""
    start = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
    root, is_wt, checkout_root = mpaths.project_worktree_info(start)
    if root is None:
        if getattr(args, "project", None):
            raise ValueError(f"not inside a Git repository: {args.project}")
        raise ValueError("not inside a Git repository; pass --project PATH")
    return root, is_wt, checkout_root


def _resolve_project_with_checkout(args, mpaths):
    """Resolve `args.project` (or cwd) to `(root, checkout_root)` via `project_worktree_info`."""
    root, _is_wt, checkout_root = _resolve_project_worktree(args, mpaths)
    return root, checkout_root


def _resolve_project(args, mpaths):
    """Task item 3 (review A5): `--project PATH` must resolve the same way the no-argument path
    already does -- to the repository's own root (a linked worktree's main worktree, never the
    linked directory itself), never PATH taken literally. Taking it literally gave a linked
    worktree or a subdirectory its own, separate, empty store instead of reaching the
    repository's real one, and the caller passing it (`doc-check.py --startup`, the OpenCode
    plugin, which always passes `--project`) never asked for that. A PATH that is not inside a
    Git repository at all is refused outright, the same as the no-argument case, rather than
    silently creating a store keyed to that non-project path."""
    return _resolve_project_with_checkout(args, mpaths)[0]


def _project_roots(args, mpaths, mstore, consolidate_dedup=False):
    """The one project (plus any unmerged legacy aliases) this invocation targets, or all for --all-projects."""
    if getattr(args, "all_projects", False):
        mstore.recover_pending_retirements()
        catalog = mstore.open_catalog_db()
        try:
            raw_roots = [row["root"] for row in catalog.execute("SELECT root FROM projects ORDER BY root")]
        finally:
            catalog.close()
        if not consolidate_dedup:
            return raw_roots
        seen = set()
        out = []
        for raw_root in raw_roots:
            canon = mpaths.canonical_project_root(raw_root)
            if canon not in seen:
                seen.add(canon)
                out.append(canon)
        return out
    start = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
    root, _checkout_root = _resolve_project_with_checkout(args, mpaths)
    mstore.recover_pending_retirements(root=root, start=start)
    return [root] + mpaths.project_alias_roots(root, start=start)


def _refresh(root, importer, budget=10):
    """Brings the store up to date before a reading command answers. `import_project` itself
    never raises for a budget running out (it reports `timed_out` instead) or for a per-file
    problem (recorded as a finding); the only exceptions it can still raise are a genuine
    refusal to open the store at all (`store.LayoutMismatch`, task item 3) or an equally fatal
    database error. Letting either propagate, rather than catching and logging it here, is what
    keeps the refusal to ONE line: every caller below immediately tries to open the very same
    project database itself to run its actual query, which would raise the identical error a
    second time and, through `recall_main`'s own top-level handler, print it again (the defect
    this fixes: 2 stderr lines for the same refusal, round 3's own N4 finding). The single
    `except (OSError, ValueError, KeyError, TypeError, sqlite3.Error)` in `recall_main` is the
    one and only place a refusal like this is ever reported."""
    return importer.import_project(root, budget_seconds=budget)


def _readable_time(at):
    if at is None:
        return "unknown time"
    return datetime.datetime.fromtimestamp(at, tz=datetime.timezone.utc).isoformat(timespec="seconds")


def cmd_search(args, importer, mpaths, mstore):
    roots = _project_roots(args, mpaths, mstore, consolidate_dedup=True)
    terms = " ".join(args.query).split()
    if not terms:
        raise ValueError("Enter one or more search terms")
    if args.context < 0:
        raise ValueError(f"--context must not be negative, got {args.context}")
    match = " AND ".join('"' + word.replace('"', '""') + '"' for word in terms)
    hits = []
    all_projects = getattr(args, "all_projects", False)
    for idx, root in enumerate(roots):
        if idx > 0 and not mpaths.project_db_path(root, ensure=False).exists():
            if not all_projects or not mpaths.project_alias_roots(root):
                continue
        if all_projects and not str(root).startswith("retired:"):
            retired = mstore.quarantine_replaced_project_store(root)
            if retired:
                root = retired
        if not str(root).startswith("retired:"):
            _refresh(root, importer)
        conn = mstore.open_project_db(root)
        try:
            clause = "is_operator=1" if args.operator else "1=1"
            session_clause = "AND session_id=?" if args.session else ""
            params = [match] + ([args.session] if args.session else [])
            rows = conn.execute(
                f"SELECT text, locator, reference, client, session_id, at, origin FROM search "
                f"WHERE search MATCH ? AND {clause} {session_clause} ORDER BY at DESC", params).fetchall()
            hits += [dict(row, project=root) for row in rows]
            if args.context:
                for hit in hits:
                    if hit.get("project") == root:
                        hit["context"] = _surrounding_turns(conn, hit["client"], hit["session_id"], hit["at"], args.context)
        finally:
            conn.close()
    hits.sort(key=lambda row: row["at"] or 0, reverse=True)
    if args.json:
        print(json.dumps(hits))
        return
    print(f"{len(hits)} matching passages.")
    for hit in hits:
        # Every hit reports what a reader in another client can cite: an operator message's own
        # stable `op-` reference where it has one, the locator otherwise, and a readable time
        # rather than raw epoch seconds (D6: a reader cited the locator, not something it could
        # paste into `recall show`).
        cite = hit["reference"] or hit["locator"]
        print(f"\n{cite}  {hit['client']}/{hit['session_id']}  {hit['origin']}  {_readable_time(hit['at'])}")
        print(hit["text"])
        for turn in hit.get("context", []):
            print(f"  turn {turn['turn_id']} answer={turn['final_answer']!r} files={turn['files']} commands={turn['commands']}")


def _surrounding_turns(conn, client, session_id, at, context_n):
    """`context_n` turns on each side of `at`, by start time, each with its final answer, files and commands."""
    before = conn.execute(
        "SELECT * FROM turns WHERE client=? AND session_id=? AND started_at<=? ORDER BY started_at DESC LIMIT ?",
        (client, session_id, at, context_n)).fetchall()
    after = conn.execute(
        "SELECT * FROM turns WHERE client=? AND session_id=? AND started_at>? ORDER BY started_at ASC LIMIT ?",
        (client, session_id, at, context_n)).fetchall()
    ordered = list(reversed(before)) + list(after)
    result = []
    for row in ordered:
        entry = dict(row)
        entry["files"] = json.loads(entry.pop("files_json") or "[]")
        entry["commands"] = json.loads(entry.pop("commands_json") or "[]")
        result.append(entry)
    return result


def cmd_session(args, importer, mpaths, mstore):
    root = _resolve_project(args, mpaths)
    _refresh(root, importer)
    conn = mstore.open_project_db(root)
    try:
        if args.id:
            client, session_id = args.id.split(":", 1) if ":" in args.id else (None, args.id)
        else:
            row = conn.execute("SELECT client, session_id FROM messages ORDER BY at DESC LIMIT 1").fetchone()
            if row is None:
                print("No sessions recorded.")
                return
            client, session_id = row["client"], row["session_id"]
        clause = "client=? AND session_id=?" if client else "session_id=?"
        params = (client, session_id) if client else (session_id,)
        rows = conn.execute(
            f"SELECT reference, at, text, state FROM messages WHERE {clause} AND origin='operator' ORDER BY at ASC",
            params).fetchall()
        if args.json:
            print(json.dumps([dict(row) for row in rows]))
            return
        if not rows:
            # Task item 9 (review B4): an unknown id must say so, not print nothing at all --
            # the same silence a missing session shares with a real one that simply has no
            # operator messages yet.
            print(f"No operator messages for session {args.id!r}." if args.id else
                 "No operator messages recorded.")
            return
        for row in rows:
            # A readable time, not raw epoch seconds, as `cmd_search` already gives (D6); this
            # command was missed by that fix even though it is the one the skill names for
            # "a session's operator messages in order" and so hits the same raw-epoch output.
            print(f"[{row['reference']}] {_readable_time(row['at'])} ({row['state']})\n{row['text']}\n")
    finally:
        conn.close()


# The "other recent sessions" list below the chosen one has no overall bound otherwise: a
# `Next` field is whatever the model wrote, with no cap of its own (milestone review 2: a
# fixture with four 3,000-byte `Next` fields produced a 12 KB list and a 15.8 KB total output).
# A few hundred bytes is enough for a real one (188-214 bytes on this machine's own real data)
# while keeping the WHOLE four-entry list's own worst case bounded; cut with a visible mark,
# never silently, so a long `Next` reads as cut rather than as the operator's whole plan.
_OTHER_SESSION_NEXT_BOUND = 200
_OTHER_SESSION_CUT_MARK = '…[cut]'


def _bounded_next(text):
    if not text:
        return text
    encoded = text.encode('utf-8')
    if len(encoded) <= _OTHER_SESSION_NEXT_BOUND:
        return text
    mark = _OTHER_SESSION_CUT_MARK.encode('utf-8')
    room = _OTHER_SESSION_NEXT_BOUND - len(mark)
    if room <= 0:
        return _OTHER_SESSION_CUT_MARK
    return encoded[:room].decode('utf-8', 'ignore') + _OTHER_SESSION_CUT_MARK


def _exclude_self():
    exclude = set()
    claude_sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if claude_sid:
        exclude.add(("claude", claude_sid))
    codex_tid = os.environ.get("CODEX_THREAD_ID")
    if codex_tid:
        exclude.add(("codex", codex_tid))
    if os.environ.get("ANTIGRAVITY_CONVERSATION_ID"):
        exclude.add(("agy", os.environ["ANTIGRAVITY_CONVERSATION_ID"]))
    if os.environ.get("ANTIGRAVITY_ROOT_CONVERSATION_ID"):
        exclude.add(("agy", os.environ["ANTIGRAVITY_ROOT_CONVERSATION_ID"]))
    return exclude


# `recall resume --adopt CLIENT`: the variable through which CLIENT names the asking session in
# the environment of a command it runs. The client is named on the command line because a shell
# can hold more than one client's variable (a client started from another client's shell).
_ADOPTING_SESSION_VARIABLE = {"claude": "CLAUDE_CODE_SESSION_ID"}


def _adopt(mstore, root, adopting_client, target):
    """Records that the asking `adopting_client` session works from the session `target`
    (`(client, session_id)`, or None when `recall resume` found none). Returns
    `(recorded, sentence)`: the sentence says what was recorded, or why nothing was."""
    variable = _ADOPTING_SESSION_VARIABLE[adopting_client]
    asking = os.environ.get(variable)
    if target is None:
        return False, "No adoption recorded: no session was found."
    if not asking:
        return False, f"No adoption recorded: {variable} is not set, so the asking session is not known."
    if target == (adopting_client, asking):
        return False, "No adoption recorded: the session found is the asking session itself."
    try:
        catalog = mstore.open_catalog_db()
        try:
            mstore.record_adoption(catalog, root, adopting_client, asking, target[0], target[1], time.time())
        finally:
            catalog.close()
    except Exception as exc:
        return False, f"No adoption recorded: {exc}"
    return True, f"Recorded: this session ({adopting_client}/{asking}) works from {target[0]}/{target[1]}."


CANDIDATE_CHECKPOINT_REPLAY_BUDGET = 2.0


def _print_resume_candidates(args, conn, importer, mstore, checkpoint, root, exclude, refreshed):
    sessions = mstore.recent_other_sessions(conn, exclude)
    replay_incomplete = importer.refresh_codex_checkpoints_for_sessions(
        root, [row["session_id"] for row in sessions if row["client"] == "codex"],
        budget=CANDIDATE_CHECKPOINT_REPLAY_BUDGET)
    candidates = []
    for row in sessions:
        client, session_id = row["client"], row["session_id"]
        at, _tokens, text = checkpoint.latest_valid_checkpoint(conn, client, session_id)
        fields = checkpoint.field_values(text) if text else {}
        operator = conn.execute(
            "SELECT reference, at, text, incomplete FROM messages WHERE client=? AND session_id=? "
            "AND origin='operator' ORDER BY at DESC LIMIT 1", (client, session_id)).fetchone()
        record_incomplete = mstore.import_incomplete(conn, client, session_id)
        if client == "codex":
            record_incomplete |= replay_incomplete[session_id]
        last_operator = None
        if operator:
            last_operator = dict(operator)
            last_operator["text"] = _bounded_next(operator["text"])
            last_operator["incomplete"] = bool(operator["incomplete"])
            record_incomplete |= last_operator["incomplete"]
        candidates.append(dict(row, has_checkpoint=text is not None, checkpoint_at=at,
                               goal=_bounded_next(fields.get("Goal")), next=_bounded_next(fields.get("Next")),
                               last_operator=last_operator, import_incomplete=record_incomplete))
    refreshed = refreshed or {}
    unreadable = sum(stats.get("files_unreadable", 0) for stats in refreshed.values()
                     if isinstance(stats, dict))
    incomplete = bool(refreshed.get("timed_out") or any(row["import_incomplete"] for row in candidates))
    if args.json:
        print(json.dumps({"candidates": candidates, "import_incomplete": incomplete,
                          "unreadable_files": unreadable}))
        return
    print(f"{len(candidates)} recorded other session(s) in this project.")
    for row in candidates:
        name = f" ({row['name']})" if row["name"] else " (unnamed)"
        print(f"- {row['client']}/{row['session_id']}{name}  {_readable_time(row['last_at'])}")
        print("  Valid checkpoint recorded." if row["has_checkpoint"] else "  No valid checkpoint recorded.")
        for field in ("goal", "next"):
            if row[field]:
                print(f"  {field.title()}: {' '.join(row[field].split())}")
        operator = row["last_operator"]
        if operator:
            print(f"  Latest operator message [{operator['reference']}] {_readable_time(operator['at'])}: "
                  f"{' '.join(operator['text'].split())}")
        if row["import_incomplete"]:
            print("  Session record incomplete.")
    if incomplete:
        print("The import or a recorded session is incomplete; retry before concluding that a session is absent.")
    if unreadable:
        print(f"{unreadable} client file(s) could not be read during discovery (may include other projects).")
    print("Use `recall search --operator TERMS` or `recall session ID` for more evidence, "
          "then run `recall resume --project . ID` for the chosen session.")


def _resume_candidate(token, root, exclude, mstore, *, refreshed=False):
    matches, unavailable = mstore.recorded_session_projects(token, root, exclude)
    if len(matches) > 1:
        choices = ', '.join(f"{client} in {project!r}" for project, client in sorted(matches))
        raise ValueError(f"ambiguous session id {token!r}, possible matches: {choices}. "
                         "Choose one with `pa2s recall resume --project PATH --client CLIENT ID`.")
    if unavailable:
        issue = (f"cannot check session IDs in {', '.join(unavailable)}. "
                 "Use `pa2s recall resume --project PATH ID` to limit lookup.")
        if matches or not root:
            raise ValueError(issue)
        if refreshed:
            print(f"recall: {issue}", file=sys.stderr)
    return matches.pop() if matches else None


def _resume_scope(args, importer, mpaths, mstore, exclude):
    tokens = args.name or []
    if args.project is not None or len(tokens) != 1 or len(tokens[0].split()) != 1:
        root = _resolve_project(args, mpaths)
        return root, None, _refresh(root, importer)
    root = mpaths.project_root()
    token = tokens[0]
    candidate = _resume_candidate(token, root, exclude, mstore)
    if not candidate and not root:
        raise ValueError(f"not inside a Git repository and no recorded project matched {token!r}. "
                         "Use `pa2s recall resume --project PATH ID` with the original Git repository.")
    project = candidate[0] if candidate else root
    refreshed = _refresh(project, importer)
    confirmed = _resume_candidate(token, root, exclude, mstore, refreshed=True)
    if not candidate and confirmed and confirmed[0] != project:
        candidate = confirmed
        project = candidate[0]
        refreshed = _refresh(project, importer)
        confirmed = _resume_candidate(token, root, exclude, mstore, refreshed=True)
    if candidate and candidate != confirmed:
        raise ValueError(f"project evidence changed for {token!r} during refresh. "
                         "Retry `pa2s recall resume --project PATH ID` in the intended repository.")
    return project, confirmed[1] if confirmed else None, refreshed


def cmd_resume(args, importer, mpaths, mstore):
    """M4 ("First deliverable: continuity into a new session"): `recall resume [NAME]` prints,
    for the project's most recent OTHER session (or, when `NAME` is given, the session with
    that operator-given name), its latest valid checkpoint when it has one, or else its own
    operator messages and closing exchange -- never requiring a checkpoint to be selected at
    all (milestone review 1, finding 1: the earlier version only considered a session that held
    one, which could skip a genuinely more recent session and resume an older, stale one). On
    Claude Code, a session a per-process `sessions/<pid>.json` file still names a live pid for
    (`claude_reader.session_running`) is preferred LAST among equally-recent candidates --
    "prefer a session known to have stopped over one still running"; elsewhere selection is by
    time alone. Up to four further recent sessions follow, one line each.

    Needs no session identifier: the asking session is found and excluded through whichever of
    `CLAUDE_CODE_SESSION_ID`/`CODEX_THREAD_ID` the running client sets in this process's own
    environment (OpenCode's own command-environment session id is not established either way,
    per the native probes, so an OpenCode caller is never excluded by this and could in
    principle see itself; this command's own `pa2s-resume` wiring is only ever run right after a
    fresh clear/new, before any checkpoint of the NEW session could exist yet, so this has no
    real effect today).

    `--adopt CLIENT` also records that the asking session of CLIENT works from the session
    found, so that the text it receives after a compaction carries that session's hand-off
    (`slices.after_compaction_slice`); one closing line, or the `adopted` member with `--json`,
    says whether it was recorded. Without the flag nothing is recorded and the output is
    unchanged."""
    import memory.checkpoint as checkpoint
    exclude = _exclude_self()
    root, expected_client, refreshed = _resume_scope(args, importer, mpaths, mstore, exclude)
    adopting_client = getattr(args, "adopt", None)
    import_incomplete = bool(refreshed and refreshed.get("timed_out"))
    conn = mstore.open_project_db(root)
    try:
        if getattr(args, "candidates", False):
            _print_resume_candidates(args, conn, importer, mstore, checkpoint, root, exclude, refreshed)
            return
        name_tokens = getattr(args, "name", None) or []
        name = " ".join(name_tokens) if name_tokens else None
        target = None
        target_name = None
        others = []
        # Task item 10: a single token is tried as a session id (exact, or an unambiguous
        # prefix of at least 8 characters) before falling back to a name match -- a real
        # session id never contains a space, so a multi-word argument is a name outright.
        if len(name_tokens) == 1:
            row = mstore.find_session_by_id(conn, name_tokens[0], exclude=exclude,
                                            client=args.client, exact_only=bool(expected_client))
            if expected_client and (row is None or row["client"] != expected_client):
                raise ValueError(f"cannot confirm session {name!r} in {root!r} after refresh. "
                                 "Run `pa2s recall import --project PATH` in the intended repository, "
                                 "then retry `pa2s recall resume --project PATH ID`.")
            if row is not None:
                target = (row["client"], row["session_id"])
                target_name = row["name"]
        if target is None and name and not args.client:
            row = mstore.find_session_by_name(conn, name, exclude=exclude)
            if row is not None:
                target = (row["client"], row["session_id"])
                target_name = row["name"]
        if target is None and not name:
            candidates = mstore.recent_other_sessions(conn, exclude)
            if candidates:
                import memory.claude_reader as claude_reader

                def confirmed_running(row):
                    return row["client"] == "claude" and claude_reader.session_running(row["session_id"])

                preferred = [row for row in candidates if not confirmed_running(row)]
                pool = preferred if preferred else candidates
                chosen = pool[0]
                target = (chosen["client"], chosen["session_id"])
                target_name = chosen["name"]
                others = [row for row in candidates
                         if (row["client"], row["session_id"]) != target][:4]
        if target is None:
            message = (f"No other session of this project is named {name!r}." if name else
                       "No other session of this project exists yet.")
            adopted, adoption_note = _adopt(mstore, root, adopting_client, None) if adopting_client else (None, None)
            if args.json:
                data = {"found": False, "message": message, "import_incomplete": import_incomplete}
                if adopting_client:
                    data.update({"adopted": adopted, "adoption_note": adoption_note})
                print(json.dumps(data))
            else:
                print(message)
                if import_incomplete:
                    print("(the import behind this answer is incomplete; the next run picks up the rest.)")
                if name:
                    print("Check the session name or ID, or run `recall resume` to select the latest other session.")
                    print("For an unindexed project run `pa2s recall import --project PATH`, "
                          "then `pa2s recall resume --project PATH ID`.")
                else:
                    print("Save a handoff in a coding session with /pa2s-save ($pa2s-save in Codex), "
                          "then open a fresh session in this project and retry.")
                if adopting_client:
                    print(f"({adoption_note})")
            return
        client, session_id = target
        import_incomplete |= mstore.import_incomplete(conn, client, session_id)
        if client == 'codex':
            import_incomplete |= importer.refresh_codex_checkpoints(root, session_id)
        at, _tokens, text = checkpoint.latest_valid_checkpoint(conn, client, session_id)
        message_clause = "AND at>?" if at is not None else ""
        params = (client, session_id, at) if at is not None else (client, session_id)
        after_rows = conn.execute(
            f"SELECT reference, at, text FROM messages WHERE client=? AND session_id=? AND origin='operator' "
            f"{message_clause} ORDER BY at ASC", params).fetchall()
        closing = conn.execute(
            "SELECT reference, at, text, turn_id FROM messages WHERE client=? AND session_id=? "
            "AND origin='operator' ORDER BY at DESC LIMIT 1", (client, session_id)).fetchone()
        closing_answer = None
        if closing and closing["turn_id"]:
            turn = mstore.get_turn(conn, client, session_id, closing["turn_id"])
            closing_answer = turn["final_answer"] if turn else None
        other_summaries = []
        for row in others:
            _oat, _otok, other_text = checkpoint.latest_valid_checkpoint(conn, row["client"], row["session_id"])
            next_value = checkpoint.field_values(other_text).get("Next") if other_text else None
            other_summaries.append({
                "client": row["client"], "session_id": row["session_id"], "name": row["name"],
                "last_at": row["last_at"], "next": _bounded_next(next_value) or None,
            })
        adopted, adoption_note = _adopt(mstore, root, adopting_client, target) if adopting_client else (None, None)
        if args.json:
            data = {
                "found": True, "client": client, "session_id": session_id, "name": target_name, "project_root": root,
                "checkpoint": {"at": at, "text": text} if text else None,
                "messages_after": [dict(row) for row in after_rows],
                "closing": {"operator": dict(closing) if closing else None, "answer": closing_answer},
                "others": other_summaries, "import_incomplete": import_incomplete,
            }
            if adopting_client:
                data.update({"adopted": adopted, "adoption_note": adoption_note})
            print(json.dumps(data))
            return
        label = f"{client}/{session_id}" + (f" ({target_name})" if target_name else "")
        print(f"Project: {root}")
        print(f"{'Selected session' if name else 'Most recent other session'}: {label}\n")
        if text:
            print(f"Latest checkpoint ({_readable_time(at)}):\n{text}\n")
        else:
            print("No valid checkpoint recorded for this session.\n")
        if after_rows:
            print("Operator messages after the checkpoint:" if text else "Operator messages:")
            for row in after_rows:
                print(f"[{row['reference']}] {_readable_time(row['at'])}\n{row['text']}\n")
        if closing:
            print(f"Closing exchange — operator [{closing['reference']}] {_readable_time(closing['at'])}:\n"
                 f"{closing['text']}")
            if closing_answer:
                print(f"\nAnswer:\n{closing_answer}")
        else:
            print("No operator message recorded for this session.")
        if other_summaries:
            print("\nOther recent sessions (`recall resume NAME` to reach a named one):")
            for item in other_summaries:
                bits = [item["client"]]
                if item["name"]:
                    bits.append(item["name"])
                bits.append(_readable_time(item["last_at"]))
                if item["next"]:
                    bits.append(f"Next: {item['next']}")
                print("  - " + ", ".join(bits))
        if import_incomplete:
            print("\n(the import behind this answer is incomplete; the next run picks up the rest.)")
        if adopting_client:
            print(f"\n({adoption_note})")
    finally:
        conn.close()


def cmd_show(args, importer, mpaths, mstore):
    all_projects = getattr(args, "all_projects", False)
    if not all_projects:
        start = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
        root = _resolve_project(args, mpaths)
        mstore.recover_pending_retirements(root=root, start=start)
        mstore.quarantine_replaced_project_store(root, start=start)
        aliases = mpaths.project_alias_roots(root, start=start)
        if aliases:
            mstore.consolidate_legacy_stores(root, aliases)
        roots = [root]
    else:
        roots = _project_roots(args, mpaths, mstore)
    for root in roots:
        exists = (
            mpaths.project_db_path(root, ensure=False).exists()
            if all_projects
            else mpaths.has_live_project_store(root)
        )
        if not exists:
            continue
        conn = mstore.open_project_db(root)
        try:
            row = conn.execute("SELECT * FROM messages WHERE reference=?", (args.ref,)).fetchone()
            if row:
                result = dict(row)
                turn = None
                if result.get("turn_id"):
                    turn = mstore.get_turn(conn, result["client"], result["session_id"], result["turn_id"])
                    if turn:
                        result["turn"] = turn
                if args.json:
                    print(json.dumps(result))
                else:
                    # Task item 9 (review B4): a Python `dict`'s own `repr()` is not output
                    # anyone reads -- the same readable shape `cmd_search`'s own hit line and
                    # turn-context line already give.
                    print(f"{result['reference']}  {result['client']}/{result['session_id']}  "
                         f"{result['origin']}  {_readable_time(result['at'])}")
                    print(result["text"])
                    if turn:
                        print(f"\n  turn {turn['turn_id']} answer={turn['final_answer']!r} "
                             f"files={turn['files']} commands={turn['commands']}")
                return
        finally:
            conn.close()
    raise ValueError(f"no operator message with reference {args.ref}")


def cmd_open(args, importer, mpaths, mstore):
    # A date without a time is local midnight, as `doc_baseline_date` is a local date.
    since = datetime.datetime.fromisoformat(args.since).timestamp() if args.since else None
    root = _resolve_project(args, mpaths)
    if args.existing and not (mpaths.has_live_project_store(root) or mpaths.project_alias_roots(root)):
        print("null" if args.json else "This project has no session memory.")
        return
    try:
        _refresh(root, importer)
        conn = mstore.open_project_db(root)
    except OSError as exc:
        # A sandbox can keep the store out of reach, as Codex's default one does. A caller that
        # asked with --existing must be able to tell that from a store it can use.
        if not (args.existing and exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM)):
            raise
        print(json.dumps({"unavailable": str(exc)}) if args.json else f"The session memory cannot be written here: {exc}")
        return
    try:
        every = conn.execute(
            "SELECT reference, client, session_id, at, text FROM messages WHERE state='open' ORDER BY at DESC").fetchall()
        # A message without a time passes `--since`: nothing says it is older.
        rows = [row for row in every
                if (args.session is None or row["session_id"] == args.session)
                and (since is None or row["at"] is None or row["at"] >= since)]
        if args.json:
            print(json.dumps([dict(row) for row in rows]))
            return
        if not rows:
            print("No open operator messages.")
        for row in rows:
            # Same D6 fix as `cmd_search`/`cmd_session`: a readable time, not raw epoch seconds.
            print(f"[{row['reference']}] {row['client']}/{row['session_id']} {_readable_time(row['at'])}\n{row['text']}\n")
        if len(every) > len(rows):
            print(f"{len(every) - len(rows)} other open operator message(s) of this project are not shown.")
    finally:
        conn.close()


def cmd_reconcile(args, importer, mpaths, mstore):
    # Non-blocking finding of the milestone review: neither flag given used to record state
    # 'reconciled' with a NULL destination (silently wrong), and both given silently preferred
    # `--to`. Exactly one of the two is required.
    if bool(args.to) == bool(args.nothing):
        raise ValueError("recall reconcile needs exactly one of --to PATH or --nothing")
    start = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
    root = _resolve_project(args, mpaths)
    mstore.recover_pending_retirements(root=root, start=start)
    mstore.quarantine_replaced_project_store(root, start=start)
    aliases = mpaths.project_alias_roots(root, start=start)
    if aliases:
        mstore.consolidate_legacy_stores(root, aliases)
    if not mpaths.project_db_path(root, ensure=False).exists():
        raise ValueError(f"{args.refs[0]} is not an operator message of this project")
    conn = mstore.open_project_db(root)
    try:
        # Vocabulary (design contract section 1): `--nothing` records the state `nothing-durable`
        # with no destination; `--to PATH` records `reconciled` with that destination. The two
        # used to collapse into the same hardcoded 'reconciled' state regardless of `--nothing`,
        # which lost the distinction `recall status`'s own counts-by-state depend on.
        state, destination = ("nothing-durable", None) if args.nothing else ("reconciled", args.to)
        # One transaction for the whole call (non-blocking finding): under the connection's own
        # autocommit mode, each `UPDATE` used to commit on its own, so a call naming several
        # references left every one before the refused one updated anyway. A refusal must change
        # nothing at all.
        conn.execute('BEGIN')
        try:
            for ref in args.refs:
                row = conn.execute("SELECT 1 FROM messages WHERE reference=? AND origin='operator'", (ref,)).fetchone()
                if not row:
                    raise ValueError(f"{ref} is not an operator message of this project")
                conn.execute("UPDATE messages SET state=?, reconciled_to=? WHERE reference=?",
                            (state, destination, ref))
            conn.commit()
        except Exception:
            conn.execute('ROLLBACK')
            raise
        print(f"Reconciled {len(args.refs)} message(s).")
    finally:
        conn.close()


def cmd_status(args, importer, mpaths, mstore):
    root = _resolve_project(args, mpaths)
    _refresh(root, importer)
    conn = mstore.open_project_db(root)
    catalog = mstore.open_catalog_db()
    try:
        counts = {}
        for row in conn.execute("SELECT client, origin, state, count(*) AS n FROM messages GROUP BY client, origin, state"):
            counts.setdefault(row["client"], {}).setdefault(row["origin"], {})[row["state"] or "n/a"] = row["n"]
        findings = [dict(row) for row in catalog.execute(
            "SELECT client, path, kind, detail FROM findings")]
        compactions = [dict(row) for row in conn.execute(
            "SELECT client, session_id, at, model, pre_tokens, post_tokens FROM compactions ORDER BY at")]
        # D13 (native, round 2): the only record, on OpenCode, that an after-compaction text was
        # ever delivered at all (the client itself stores the `context` hook's own text nowhere;
        # docs/memory.md, "After a compaction").
        after_compaction_deliveries = {}
        for row in conn.execute(
                "SELECT client, count(*) AS n FROM after_compaction_deliveries GROUP BY client"):
            after_compaction_deliveries[row["client"]] = row["n"]
        db_path = mpaths.project_db_path(root)
        try:
            activation = register.state()
        except Exception as exc:
            activation = {"error": str(exc)}
        # Task B6 (a plan deliverable): the time of the last import, and the hook log -- every
        # hook failure goes to the store root's own `hook.log` (`_hook_log` above) and was never
        # read by anything until now, so a hook failing on every turn was invisible.
        last_import_row = catalog.execute(
            "SELECT max(last_scanned_at) FROM files WHERE project_root=?", (root,)).fetchone()
        last_import_at = last_import_row[0] if last_import_row else None
        hook_log_path = mpaths.store_root() / "hook.log"
        try:
            hook_log_lines = hook_log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            hook_log_lines = []
        # The same recency window the startup health advisory uses
        # (`memory.slices.HOOK_FAILURE_RECENT_SECONDS`): how many of the lines above are still
        # inside it, alongside the existing total and sample rather than in place of them.
        # Milestone review 1 (2026-12-09), finding 4: `recent_hook_failures` itself now lets
        # anything other than a missing file propagate (never a false `0`); caught here so an
        # unreadable log reports as unknown, not healthy.
        try:
            recent_failures = slices.recent_hook_failures()
        except OSError as exc:
            recent_failures = f"unknown: {exc}"
        hook_log = {"failure_count": len(hook_log_lines), "recent": hook_log_lines[-5:],
                    "recent_failures": recent_failures}
        # A plan M4 deliverable: the count of valid checkpoints recorded per client. "Valid" is
        # the plan M4 rule (`memory.checkpoint.is_valid_checkpoint`): a stored row whose fields
        # are empty or placeholders is not counted here, even though the row itself is never
        # deleted.
        import memory.checkpoint as checkpoint
        checkpoint_counts = {}
        for row in conn.execute("SELECT client, text FROM checkpoints"):
            if checkpoint.is_valid_checkpoint(row["text"]):
                checkpoint_counts[row["client"]] = checkpoint_counts.get(row["client"], 0) + 1
        result = {"store": str(db_path), "size_bytes": db_path.stat().st_size if db_path.exists() else 0,
                  "counts": counts, "findings": findings, "compactions": compactions,
                  "after_compaction_deliveries": after_compaction_deliveries, "activation": activation,
                  "last_import_at": last_import_at, "hook_log": hook_log,
                  "checkpoints": checkpoint_counts}
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            _print_status(result)
    finally:
        conn.close()
        catalog.close()


def _print_status(result):
    print(f"Store: {result['store']} ({result['size_bytes']} bytes)")
    print("\nMessages by client, origin and state:")
    if not result["counts"]:
        print("  No messages recorded.")
    for client, origins in sorted(result["counts"].items()):
        print(f"  {client}")
        for origin, states in sorted(origins.items()):
            for state, count in sorted(states.items()):
                print(f"    {origin} / {state}: {count}")
    print(f"\nFindings: {len(result['findings'])} (machine-wide)")
    if result["findings"]:
        print("  Run `recall status --json` for details.")
    print(f"Compactions recorded: {len(result['compactions'])}")
    for label, counts in (("After-compaction deliveries", result["after_compaction_deliveries"]),
                          ("Valid checkpoints", result["checkpoints"])):
        summary = ", ".join(f"{client}: {count}" for client, count in sorted(counts.items()))
        print(f"{label}: {summary or 'none recorded'}")

    print("\nAutomatic memory registration:")
    activation = result["activation"]
    if "error" in activation:
        print(f"  Unknown: {activation['error']}")
    else:
        print(f"  Activation flag: {activation['activation_flag'] or 'not set'}")
        for client, state in activation.items():
            if client == "activation_flag":
                continue
            installed = "installed" if state["installed"] else "not installed"
            enabled = "enabled" if state["enabled"] else "not fully enabled"
            print(f"  {client}: {installed}; {enabled}")
            if "registered_events" in state:
                registered = ", ".join(state["registered_events"]) or "none"
                expected = ", ".join(state["expected_events"])
                print(f"    Registered events: {registered}")
                print(f"    Expected events: {expected}")
            retention = state["retention"]
            if retention["deletes_sessions"]:
                default = " (default)" if retention["default"] else ""
                print(f"    Retention: {retention['cleanup_period_days']} days{default}")
            else:
                print("    Retention: no automatic session-file deletion reported")
            for action in state["todo"]:
                print(f"    {action}")
            if state["installed"] and not state["enabled"] and not state["todo"]:
                print(f"    To enable automatic recording, run `recall on {client}`.")

    last_import = result["last_import_at"]
    print(f"\nLast import: {_readable_time(last_import) if last_import is not None else 'no session files imported yet'}")
    hook_log = result["hook_log"]
    print(f"Hook log: {hook_log['failure_count']} failures recorded")
    print(f"  Recent failures (past 24 hours): {hook_log['recent_failures']}")
    if hook_log["recent"]:
        print("  Last entries:")
        for line in hook_log["recent"]:
            print(f"    {line}")


def cmd_on_off(args, importer, mpaths, mstore):
    extra = ["--dry-run"] if getattr(args, "dry_run", False) else []
    sys.exit(register.main([args.command] + list(args.clients) + extra))


def _store_creation_allowed(root, mpaths, checkout_root=None, start=None, is_linked=None):
    """Whether a store may be CREATED for `root` by an automatic, client-driven call -- a hook
    entry, or the OpenCode plugin's own `recall import --client ...`/`recall slice after-
    compaction --client ...` calls, neither ever typed by hand -- rather than a plain `recall
    import` or any other reading command a person runs directly: an existing store, or the
    repository already carrying the harness profile (design contract 5a: "a hook creates a
    project's store at its first event only when the repository already carries the harness
    profile"; task B4: the plugin's own two client-scoped calls lacked this gate entirely, so an
    OpenCode turn in any Git repository at all -- harness profile or not -- created one)."""
    if mpaths.has_live_project_store(root) or mpaths.project_alias_roots(root, start=start):
        return True
    return mpaths.has_harness_profile(
        start or checkout_root or root, root=root, checkout_root=checkout_root, is_linked=is_linked
    )


def cmd_import(args, importer, mpaths, mstore):
    # Milestone review 2 (2026-12-09), finding 1: `recall import` is one of the write-capable
    # paths that seeds the per-client activation record for whichever client this installation
    # has not yet decided (`register.seed_activated_clients`'s own docstring); never lets a
    # seeding problem stop the import itself.
    try:
        register.seed_activated_clients()
    except Exception:
        pass
    start = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
    root, is_wt, checkout_root = _resolve_project_worktree(args, mpaths)
    if args.client:
        # `recall import --client CLIENT --session ID [--budget SECONDS]` (design contract
        # section 5a): the OpenCode plugin's own idempotent import of one session at turn end.
        if not args.session:
            raise ValueError("recall import --client CLIENT needs --session ID")
        # Gated like a hook entry only for OpenCode (task B4): Claude and Codex already get this
        # exact gate at their own hook entry's first touch of a session (`_do_hook`, unchanged);
        # OpenCode has no hook of its own at all and calls this form as its only entry point, so
        # it is the one client this form must refuse to create a store for on its own. Claude's
        # and Codex's own self-import through this same form (D12, round 2: a mid-turn automatic
        # compaction's own message, not yet through any turn-end import) is a documented
        # exception that must keep working regardless of the harness profile.
        if args.client == 'opencode' and not _store_creation_allowed(
            root, mpaths, checkout_root=checkout_root, start=start, is_linked=is_wt
        ):
            print(json.dumps({args.client: {}}) if args.json else str({args.client: {}}))
            return
        stats = importer.import_session(root, args.client, args.session, budget=args.budget)
    else:
        stats = importer.import_project(root, rebuild=args.rebuild)
    print(json.dumps(stats) if args.json else str(stats))


def cmd_accounting(args, importer, mpaths, mstore):
    """Gap B: every prompt-history entry of the project that did not become an operator
    message, classified by why (never sent, slash/shell input, outside this project, a real
    matching failure), after bringing the store up to date. Internal/diagnostic, not part of the
    design contract's command table."""
    import memory.accounting as accounting
    root = _resolve_project(args, mpaths)
    importer.import_project(root)
    result = accounting.history_accounting(root)
    print(json.dumps(result) if args.json else str(result))


def cmd_forget(args, importer, mpaths, mstore):
    start = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
    root = _resolve_project(args, mpaths)
    if not args.yes:
        raise ValueError("recall forget needs --yes to confirm")
    mstore.quarantine_replaced_project_store(root, start=start)
    aliases = mpaths.project_alias_roots(root, start=start)
    all_targets = [root] + [a for a in aliases if a != root]
    removed = []
    catalog = mstore.open_catalog_db()
    try:
        for target in all_targets:
            db_path = mpaths.project_db_path(target, ensure=False)
            db_path.unlink(missing_ok=True)
            for suffix in ("-wal", "-shm", "-journal"):
                Path(str(db_path) + suffix).unlink(missing_ok=True)
            mstore.forget_project(catalog, target)
            removed.append(str(db_path))
        catalog.commit()
    finally:
        catalog.close()
    print(f"Removed {removed[0]}.")


def _hook_log(mpaths, client, event, detail):
    # Owner-only whatever the caller's own umask is (non-blocking finding of the milestone
    # review): the `hook` subcommand returns before `recall_main`'s own `os.umask(0o077)` ever
    # runs, and a bare `mkdir`/`open` here otherwise creates the store root and this file under
    # whichever mode the calling process's umask happens to leave -- 0775/0664 observed. The
    # store's own files already force this explicitly (`store._busy_connect`'s own
    # `paths.ensure_private_dir`/`ensure_private_file_mode`); this reuses the exact same helpers
    # rather than depending on any umask at all.
    #
    # Each line opens with an ISO-8601 UTC timestamp (health advisory task, 2026-12-09):
    # `memory.slices.recent_hook_failures` needs one to tell a failure that just happened from
    # one long fixed, and a bare prefix keeps every line just as readable as the old
    # `"{client} {event} {detail}"` shape -- `recall status`'s own `hook_log['recent']` still
    # prints the raw line either way, timestamp and all.
    try:
        log_path = mpaths.store_root() / "hook.log"
        mpaths.ensure_private_dir(log_path.parent)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        with open(log_path, "a") as handle:
            handle.write(f"{stamp} {client} {event} {detail}\n")
        mpaths.ensure_private_file_mode(log_path)
    except Exception:
        pass  # the hook entry itself must never fail because its own logging did.


def _do_hook(client, event, payload, importer, mpaths, slices):
    """The hook's actual work, independent of how `client`/`event`/`payload` were obtained
    (argparse's own `hook` subcommand, or the tolerant entry point below that bypasses it).

    `event == "PostToolUse"` is no longer registered for any client (the retired milestone M3
    automatic checkpoint request was its only use, docs/briefs/2026-12-17-retire-automatic-
    checkpoint.md); it returns at once below, before any import, so a call still reaching this
    from a stale registration an earlier install left behind pays nothing per tool call."""
    workspace_paths = payload.get("workspacePaths")
    first_ws = workspace_paths[0] if isinstance(workspace_paths, list) and workspace_paths else None
    if isinstance(first_ws, str) and first_ws.startswith("file://"):
        import memory.agy_reader as agy_reader
        first_ws = agy_reader._uri_to_path(first_ws)
    cwd = payload.get("cwd") or first_ws or str(Path.cwd())
    root, is_wt, checkout_root = mpaths.project_worktree_info(cwd)
    if root is None:
        return
    if not _store_creation_allowed(root, mpaths, checkout_root=checkout_root, start=cwd, is_linked=is_wt):
        # Dormant outside a harness repository: "a hook creates a project's store at its first
        # event when the repository carries the harness profile; elsewhere a store exists only
        # after `recall import` was run there by hand" (design contract 5a; D8).
        return
    if event == "PostToolUse":
        # `register.py` no longer registers PostToolUse for any client (it existed only for the
        # retired milestone M3 automatic checkpoint request); a call still arriving here from a
        # stale registration an earlier install left behind returns at once, with no import, so
        # an install that was not refreshed pays nothing per tool call.
        return
    if client == "claude" and payload.get("agent_id"):
        # Claude Code fires a subagent's (or an in-process teammate's) hooks with the lead's
        # `session_id` and `transcript_path`, plus `agent_id`. Such a call is a worker's: the
        # lead's after-compaction text is not its own to receive, no delivery to the lead
        # happened, and the lead's own events import the lead's session. `agent_type` alone does
        # not mark a worker: the main thread of a session started with `--agent` carries it too.
        if event == "PreCompact":
            print(slices.compaction_instructions(worker=True))
        return
    session_id = payload.get("session_id") or payload.get("conversationId")
    root_conversation_id = payload.get("rootConversationId")
    if client == "agy" and root_conversation_id and session_id and session_id != root_conversation_id:
        return
    transcript_path = payload.get("transcript_path") or payload.get("transcriptPath")
    if client == "agy":
        import memory.agy_reader as agy_reader
        transcript_path = agy_reader.transcript_path_for(session_id, raw_path=transcript_path)
    # Milestone review 2 (2026-12-09), finding 1: a hook entry (every event below this point
    # already pays for a full session import) is one of the write-capable paths that seeds the
    # per-client activation record for whichever client this installation has not yet decided
    # (`register.seed_activated_clients`'s own docstring); never lets a seeding problem stop
    # the hook itself.
    try:
        register.seed_activated_clients()
    except Exception as exc:
        _hook_log(mpaths, client, event, exc)
    try:
        # Imports this hook's own session only (design contract 5a; gap G): a whole-catalog scan,
        # even budgeted, measured over one second end to end on this machine's real stores.
        importer.import_session(
            root,
            client,
            session_id,
            path=transcript_path,
            working_dir=cwd if client == "agy" else None,
        )
    except Exception as exc:
        _hook_log(mpaths, client, event, exc)
        return
    if event == "SessionStart" and payload.get("source") == "compact" and session_id:
        problems = []
        text = slices.after_compaction_slice(root, client, session_id, problems=problems)
        for problem in problems:
            _hook_log(mpaths, client, event, problem)
        if text:
            print(text)
            slices.record_after_compaction_delivery(root, client, session_id, text)
    elif event == "PreCompact" and client == "claude":
        print(slices.compaction_instructions())
    elif event == "PreInvocation" and client == "agy" and session_id:
        text = slices.claim_after_compaction_delivery(root, client, session_id)
        if text:
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": text}}]}))


def cmd_hook(args, importer, mpaths, mstore):
    payload = json.loads(sys.stdin.read() or "{}")
    _do_hook(args.client, args.event, payload, importer, mpaths, slices)


def _parse_hook_argv(raw_args):
    """`event` (the first token that is not a flag or a flag's value) and `--client`/`--client=`,
    read without argparse's strict validation: a hook is fired by the client from a registered
    command string, never typed by hand, so a missing or malformed argument (an old or
    differently-registered command, a bad event name) must never make this exit nonzero (D1).
    Either comes back `None` when absent; the caller logs and exits 0 regardless."""
    event, client = None, None
    index = 0
    while index < len(raw_args):
        token = raw_args[index]
        if token == "--client" and index + 1 < len(raw_args):
            client = raw_args[index + 1]
            index += 2
            continue
        if token.startswith("--client="):
            client = token.split("=", 1)[1]
            index += 1
            continue
        if event is None and not token.startswith("-"):
            event = token
        index += 1
    return event, client


def run_hook_entry(raw_args, importer, mpaths, mstore):
    """The hook entry point: exits 0 whatever happens — bad arguments, a missing `--client`, an
    unreadable or malformed stdin payload, any exception doing the actual import — and prints
    only what `_do_hook` itself decides the client should receive. Everything else goes to the
    store root's log, which `recall status` shows (D1: a nonzero exit from a Stop hook reads as
    "keep working" to Claude Code and Codex, which re-prompted/looped on the previous, argparse-
    validated `hook` subcommand's `--client`-required exit 2)."""
    event, client = _parse_hook_argv(raw_args)
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception as exc:
        _hook_log(mpaths, client, event, f"unreadable hook input: {exc}")
        return
    if not isinstance(payload, dict):
        payload = {}
    if not client or not event:
        _hook_log(mpaths, client, event, "hook invoked without a recognised --client or event")
        return
    try:
        _do_hook(client, event, payload, importer, mpaths, slices)
    except Exception as exc:
        _hook_log(mpaths, client, event, exc)


# Startup reads what the store already holds; it does not wait on a fresh import of the client
# stores, only on a best-effort top-up bounded comfortably below the second doc-check's startup
# budget. Measured on the maintainer's machine with nothing new to read, the import of all three
# clients' prompt histories and session files, in order, takes 0.7 to 0.85 seconds; 1.5 seconds
# gives that honest margin while leaving the outer `MEMORY_SLICE_TIMEOUT` (5s, in doc-check.py)
# most of its own budget for the slice read and the subprocess itself.
STARTUP_REFRESH_BUDGET = 1.5
# D12 (native, round 2): the after-compaction text is built from what the store already holds,
# and a message typed in the very turn that compacts can still be waiting for its own first
# import (a mid-turn automatic compaction fires before that turn's own turn-end import call, on
# every client this call can reach directly). This self-import is bounded the same way a hook
# entry already is, and its own failure never blocks the slice (unlike `_refresh`, which lets a
# genuine store refusal propagate instead of answering from what it has, task item 3): an
# incomplete or failed import here still answers from whatever the store already has.
AFTER_COMPACTION_IMPORT_BUDGET = 1.0


def cmd_slice(args, importer, mpaths, mstore):
    if args.kind == "startup":
        root = _resolve_project(args, mpaths)
        # A store that does not exist yet is never created just to answer the startup text (same
        # rule as `slices.startup_slice` itself): the bounded top-up below only ever refreshes a
        # store that already exists, by hand or by an activated hook.
        existed = mpaths.has_live_project_store(root)
        refreshed = _refresh(root, importer, budget=STARTUP_REFRESH_BUDGET) if existed else None
        # Task item 5 (review A7): the asking session's own open message and its own closing
        # exchange must never be read back to itself as another session's record -- the same
        # exclusion `cmd_resume` already applies, by whichever of these two environment
        # variables the running client sets (not established on OpenCode either way).
        exclude = _exclude_self()
        result = slices.startup_slice(root, exclude=exclude)
        # `import_incomplete` answers "did the import behind this text finish" -- meaningless,
        # and left off, when there was no store to import at all: `existed` is exactly when
        # `result` can be the real member rather than a health-only `{"health": [...]}` (health
        # advisory task, 2026-12-09: `startup_slice` now answers that shape even with no store,
        # since all three signals it reads are machine-wide; setting this key unconditionally
        # here used to add it to that shape too, the one bit of "new key noise" a healthy-but-
        # storeless repository must not get).
        if result is not None and existed:
            result["import_incomplete"] = bool(refreshed and refreshed.get("timed_out"))
        print(json.dumps(result) if result else "null")
    elif args.kind == "compacted":
        # The OpenCode plugin's own restart-recovery check (task item 2, docs/memory.md "After a
        # compaction"): a plain, read-only lookup, never a self-import -- it must stay cheap on
        # an ordinary new session's very first request, the common case, which has never
        # compacted at all.
        root = _resolve_project(args, mpaths)
        result = {"compacted": slices.has_compaction(root, args.client, args.session)}
        print(json.dumps(result) if args.json else str(result))
    else:
        start = Path(args.project).resolve() if getattr(args, "project", None) else Path.cwd()
        root, is_wt, checkout_root = _resolve_project_worktree(args, mpaths)
        # The same store-creation gate as cmd_import's --client branch above, now for every
        # client, not opencode alone: round 4's own reproduction found `recall slice
        # after-compaction --client claude|codex ...`, called directly rather than through
        # Claude/Codex's own hook entry, still created a store with neither an existing one nor
        # the harness profile present. The exception this used to carve out for Claude/Codex (D12:
        # "their own hook entry already applied this gate at that session's first turn") does not
        # hold for this CLI form at all: Claude's and Codex's own hook (`_do_hook`, the SessionStart
        # "compact" branch) never reaches this function -- it calls `slices.after_compaction_slice`
        # directly and already applied `_store_creation_allowed` itself before doing so. This
        # command's own self-import is reachable ONLY as a standalone CLI call (by hand, or by a
        # test), for every client alike, so it must refuse exactly like the plugin's own call does.
        gated_out = args.session and not _store_creation_allowed(
            root, mpaths, checkout_root=checkout_root, start=start, is_linked=is_wt
        )
        if args.client and args.session and not gated_out:
            try:
                importer.import_session(root, args.client, args.session, budget=AFTER_COMPACTION_IMPORT_BUDGET)
            except Exception as exc:
                sys.stderr.write(f"recall: import before after-compaction slice did not complete: {exc}\n")
        problems = []
        text = slices.after_compaction_slice(root, args.client, args.session, problems=problems) or ""
        for problem in problems:
            sys.stderr.write(f"recall: after-compaction slice: {problem}\n")
        if text and args.client and args.session:
            slices.record_after_compaction_delivery(root, args.client, args.session, text)
        print(text)


def _emergency_hook_log(detail):
    """Review A8: `_load_memory()` used to run unconditionally, before the hook entry's own try
    blocks even start, so a broken or incompatible `memory` package (an import error from a
    stale or partially-installed copy) made every hook call raise straight out of `recall_main`
    with no logging at all -- invisible to `recall status`'s own hook-log report, and dependent
    purely on the registered command's own `; exit 0` (register.py) to avoid blocking a turn.
    This is the one call this file ever makes before a hook's own try/except starts, so it gets
    its own minimal, standalone fallback rather than depending on anything that just failed to
    import: a second, narrower attempt at only `memory.paths` (lighter than the full `_load_
    memory()`, and the one module every other hook-logging path already depends on), silently
    giving up if even that fails.

    doc-critic (session close, 2026-12-10), finding 3a: this line used to open with a literal
    `"- -"` instead of `_hook_log`'s own ISO-8601 UTC timestamp, so `slices.recent_hook_failures`
    -- which only ever counts a line whose own first token parses as one -- silently skipped it
    forever; a broken or incompatible installed `memory` package never raised the startup health
    advisory's own hook-log sentence at all, however many times it failed. Stamped the same way
    `_hook_log` stamps every other line, client and event stay `-` since neither has been parsed
    out of `argv` yet at this point in `recall_main` -- only `detail` (the import exception) is
    known here."""
    try:
        sys.path.insert(0, _memory_sys_path())
        import memory.paths as mpaths
        log_path = mpaths.store_root() / "hook.log"
        mpaths.ensure_private_dir(log_path.parent)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        with open(log_path, "a") as handle:
            handle.write(f"{stamp} - - could not load the memory package for a hook call: {detail}\n")
        mpaths.ensure_private_file_mode(log_path)
    except Exception:
        pass  # this fallback itself must never raise; the registered command's own `; exit 0` is the last line of defence.


def recall_main(argv):
    global slices, register
    if argv and argv[0] == "hook" and not any(token in ("-h", "--help") for token in argv[1:]):
        try:
            importer, mpaths, mstore, slices, register = _load_memory()
        except Exception as exc:
            _emergency_hook_log(exc)
            return
        run_hook_entry(argv[1:], importer, mpaths, mstore)
        return
    # Two parents for the same three flags, so --project/--all-projects/--json work both before
    # and after the subcommand name (the contract and the generated docs use both orders). The
    # subparser copy defaults to SUPPRESS: argparse reparses the shared namespace at the
    # subparser, and a plain `default=None` there would silently overwrite a value the main
    # parser already set from a flag given before the subcommand.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", metavar="PATH", help="Use the Git repository at PATH.")
    common.add_argument("--all-projects", action="store_true", help="Search all recorded projects.")
    common.add_argument("--json", action="store_true", help="Return structured output where supported.")
    common_sub = argparse.ArgumentParser(add_help=False)
    common_sub.add_argument("--project", metavar="PATH", default=argparse.SUPPRESS,
                            help="Use the Git repository at PATH.")
    common_sub.add_argument("--all-projects", action="store_true", default=argparse.SUPPRESS,
                            help="Search all recorded projects.")
    common_sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                            help="Return structured output where supported.")

    parser = argparse.ArgumentParser(
        prog="recall", description="Work with the session-memory store of a Git project.",
        parents=[common], formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Examples:\n  recall "retry handling"\n  recall search help\n'
               '  recall resume\n  recall status\n\n'
               'Run `recall COMMAND --help` for command-specific options.')
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    clients = ("claude", "codex", "opencode", "agy")

    def command_parser(name, summary, example):
        return sub.add_parser(name, parents=[common_sub], help=summary,
                              description=summary, epilog=f"Example: recall {example}")

    search_p = command_parser("search", "Search recorded sessions for words or phrases.",
                              'search --operator "retry handling"')
    search_p.add_argument("--operator", action="store_true", help="Show only operator messages.")
    search_p.add_argument("--session", metavar="ID", help="Search only this session.")
    search_p.add_argument("--context", type=int, default=0, help="Include this many surrounding turns.")
    search_p.add_argument("query", nargs="*", help="Terms to search for (including command names).")

    session_p = command_parser("session", "List a session's operator messages.", "session")
    session_p.add_argument("id", nargs="?", help="Session ID; defaults to the most recent session.")

    resume_p = command_parser("resume", "Recover a session by full ID across recorded Git projects. "
                              "Names, prefixes and recency stay local. Use --project PATH to restrict lookup.",
                              'resume --project . --client codex ID')
    resume_p.add_argument("--client", choices=clients, help="Select a client with --project PATH and a full ID.")
    # Milestone review 1, finding 2: a name is one or more words (Claude Code's own rename
    # accepts a sentence, e.g. "my plan"); `nargs="*"` collects every token, joined with a
    # single space in `cmd_resume`, rather than `nargs="?"`'s single token, which rejected
    # `recall resume my plan` outright as an unrecognised extra argument.
    resume_p.add_argument("name", nargs="*", help="Optional session name, ID, or unambiguous ID prefix (8+ characters).")
    # The adopting client is named, never guessed from the environment (`_ADOPTING_SESSION_VARIABLE`).
    resume_options = resume_p.add_mutually_exclusive_group()
    resume_options.add_argument("--adopt", choices=sorted(_ADOPTING_SESSION_VARIABLE), default=None,
                                help="Record the selected session for after-compaction recovery in this client.")
    resume_options.add_argument("--candidates", action="store_true",
                                help="List all recorded other sessions and task clues without selecting or adopting one.")

    show_p = command_parser("show", "Read one operator message and its turn.", "show op-123456789abc")
    show_p.add_argument("ref", help="Operator message reference (op-...).")

    open_p = command_parser("open", "List open operator messages.", "open --existing")
    open_p.add_argument("--session", help="only this session's messages")
    open_p.add_argument("--since", metavar="DATE", help="only messages from this ISO date on")
    open_p.add_argument("--existing", action="store_true",
                        help="answer nothing (null with --json) instead of creating a store")

    reconcile_p = command_parser("reconcile", "Record what happened to operator messages.",
                                 "reconcile op-123456789abc --to docs/decisions.md")
    reconcile_p.add_argument("refs", nargs="+", help="One or more operator message references.")
    reconcile_p.add_argument("--to", metavar="PATH", help="Document the messages' destination.")
    reconcile_p.add_argument("--nothing", action="store_true", help="Record that nothing durable was needed.")

    command_parser("status", "Refresh the project's store and report memory health; creates the store if needed.",
                   "status --json")

    import_p = command_parser("import", "Import sessions into the current project's store.", "import --rebuild")
    import_p.add_argument("--rebuild", action="store_true", help="Rebuild the store from its sources.")
    import_p.add_argument("--client", choices=clients, help="Select a client when importing one session.")
    import_p.add_argument("--session", help="Session ID for a client-specific import.")
    import_p.add_argument("--budget", type=float, help="Import time budget in seconds.")

    command_parser("accounting", "Report memory accounting for the current project.", "accounting --json")

    forget_p = command_parser("forget", "Remove the current project's memory store.", "forget --yes")
    forget_p.add_argument("--yes", action="store_true", help="Confirm removal of the project store.")

    hook_p = command_parser("hook", "Internal client hook entry point.", "hook Stop --client claude")
    hook_p.add_argument("event")
    hook_p.add_argument("--client", required=True, choices=("claude", "codex", "agy"))

    slice_p = command_parser("slice", "Internal entry point for session and compaction context.", "slice startup --json")
    slice_p.add_argument("kind", choices=("startup", "after-compaction", "compacted"))
    slice_p.add_argument("--client")
    slice_p.add_argument("--session")

    for name in ("on", "off"):
        summary = "Enable automatic recording for selected clients." if name == "on" else "Disable automatic recording for selected clients."
        on_off_p = command_parser(name, summary, f"{name} codex --dry-run")
        on_off_p.add_argument("clients", nargs="*", choices=clients,
                              help="Client names; enabling Codex requires naming it explicitly.")
        on_off_p.add_argument("--dry-run", action="store_true", help="Preview without changing registrations.")

    # A bare query with no subcommand name is a search, unless it collides with a subcommand
    # word. The query can follow --project/--all-projects/--json given first, so the first
    # token that is not one of those flags or a flag's value decides, not simply argv[0]. A
    # search-specific flag given before any query word (`recall --operator TERM...`, the plan's
    # own verification-1 form) also starts with "-" and must still get "search" inserted ahead
    # of it: only the three flags advanced over above are ever top-level, so anything else here,
    # dash or not, belongs to a subcommand (D5: this used to stop at any leading "-" and leave
    # `--operator` to the top-level parser, which does not know it, exit 2).
    # Task item 9 (review B4): a bare `recall`, nothing at all, is a usage error (contract: exit
    # 2), never the same "a refusal or failure" exit 1 as an explicit, empty `recall --operator`
    # search -- the difference being whether anything was asked for at all.
    if not argv:
        parser.error("recall: a subcommand or one or more search terms is required")
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--project":
            if index + 1 == len(argv):
                parser.error("argument --project: expected one argument")
            index += 2
        elif token.startswith("--project=") or token in ("--all-projects", "--json"):
            index += 1
        else:
            break
    if argv[index:] == ["help"]:
        argv = argv[:index] + ["--help"]
    elif index >= len(argv) or (argv[index] not in sub.choices and argv[index] not in ("-h", "--help")):
        argv = argv[:index] + ["search"] + argv[index:]

    args = parser.parse_args(argv)
    if args.command == "resume" and args.candidates and (args.name or args.all_projects):
        resume_p.error("--candidates lists sessions of one project; omit the session name and --all-projects")
    if args.command == "resume" and args.client and (not args.project or len(args.name) != 1):
        resume_p.error("--client requires --project PATH and one full session ID")
    importer, mpaths, mstore, slices, register = _load_memory()
    os.umask(0o077)
    handlers = {"search": cmd_search, "session": cmd_session, "resume": cmd_resume, "show": cmd_show,
                "open": cmd_open, "reconcile": cmd_reconcile, "status": cmd_status, "import": cmd_import,
                "forget": cmd_forget, "hook": cmd_hook, "slice": cmd_slice,
                "on": cmd_on_off, "off": cmd_on_off, "accounting": cmd_accounting}
    handler = handlers.get(args.command)
    if handler is None:
        parser.error("unknown recall command")
    if args.command == "hook":
        # A hook entry always exits 0: its failure goes to the store root's log, not to the client.
        try:
            handler(args, importer, mpaths, mstore)
        except Exception as exc:
            sys.stderr.write(f"recall hook: {exc}\n")
        return
    try:
        handler(args, importer, mpaths, mstore)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, importer.ReaderError) as exc:
        parser.exit(1, f"recall: {exc}\n")


def main():
    argv = sys.argv[1:]
    if any(token in ("--build-manifest", "--index") or token.startswith(("--build-manifest=", "--index="))
           for token in argv):
        legacy_main(argv)
    else:
        recall_main(argv)


if __name__ == "__main__":
    main()
