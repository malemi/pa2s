import contextlib
import datetime
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.parse
import uuid

SCHEMA_VERSION = 3
SUPPORTED_RUNTIMES = ('codex', 'claude')
CURRENT_CONTRACTS = (2, 3)
TERMINAL = {'completed', 'failed', 'cancelled'}
LEGACY = ('this state root uses the earlier schema and is kept as it is: use a new state root (--state-dir) '
          'and create the task there with the required fields')
TECHNICAL = {'assessment_timeout_seconds': 180, 'transport_timeout_seconds': 10, 'recovery_attempts': 1,
             'heartbeat_seconds': 1800, 'delivery_latest_seconds': 1800, 'step_bound': 5, 'review_timeout_seconds': 600}
OPEN_EXECUTIONS = ('pending', 'claimed', 'running', 'delivered', 'sending', 'uncertain', 'not-delivered', 'unhealthy')
USAGE = ('total', 'input', 'cached_input', 'output')
FOUR = ('target {session} is {state} and owns an open acceptance item: close the assessment for it with an intervention '
        'sent in this assessment and accepted by the transport, a wait on a time, a file or a process exit with a latest '
        'time, a park (outcome blocked with a park), or a conclusion (task-state complete or fail)')


class StoreError(ValueError):
    pass


class StateCommittedError(StoreError):
    """A Store.transaction() body's state.sqlite3 change committed, but the ledger could not finish its own
    bookkeeping around it: a caller that undoes other work on failure must treat this as a committed outcome,
    never a failed one, and must not retry or compensate the state change itself.

    `result` carries the committed operation's own return value (the same binding/task/dict a successful
    call would have returned), set by the claim-staging method that raised this -- never by a fallible
    re-read after the fact, which can itself fail and leave a caller with no result and nothing to recover
    from a state that is, in fact, already committed. None until that method attaches it."""
    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result


def text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise StoreError(f'{name} must be a nonempty string')
    return value


def strings(value, name, nonempty=False):
    if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
        raise StoreError(f'{name} must be a string list')
    if nonempty and not value:
        raise StoreError(f'{name} must not be empty')
    return value


def identity(value, name):
    try:
        return str(uuid.UUID(text(value, name)))
    except (ValueError, AttributeError):
        raise StoreError(f'{name} must be an exact UUID') from None


def _canonical_uuid(value):
    """The canonical (lowercase, hyphenated) string form of value if it parses as a UUID, else None. Two
    UUID strings that differ only in case or hyphenation are the same session id, so every comparison of a
    stored or queried id against another must go through this, never a raw string match."""
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _valid_uuid(value):
    return _canonical_uuid(value) is not None


def _canonical_form(value):
    """True if value is a session id already in exactly its canonical (lowercase, hyphenated) UUID form --
    the one form identity() has ever written to an ownership field since the first supervision release.
    False for anything else, including a UUID spelled in a different case or without hyphens: no code
    resolves two spellings of one id, so a stored ownership field in any other form was not written by
    this kit and is malformed, not an alias to resolve."""
    return isinstance(value, str) and _canonical_uuid(value) == value


def _valid_task_targets(mode, target_ids):
    """True if mode is a task's own known mode and target_ids is a list whose every entry is already
    canonical, non-empty when mode is completion. A worker identifier is never a target_ids entry, so this
    never has to tell one apart from a malformed owner; target_ids and mode are the only fields _claim_alive
    and _stage_claim need to decide whether a task's own ownership record is well-formed."""
    if mode not in ('completion', 'observation'):
        return False
    if not isinstance(target_ids, list):
        return False
    if mode == 'completion' and not target_ids:
        return False
    return all(_canonical_form(tid) for tid in target_ids)


def _dedupe_stored_targets(payload):
    """payload with target_ids deduped, first occurrence kept: a target repeated in a stored task record
    (inherited from an earlier release that did not dedupe on write) is one target to every reader of the
    stored record, not a caller-supplied duplicate for _task_payload() to refuse when it is merely
    inherited through an update that never touched target_ids. Used wherever a task's stored payload is
    read -- Store.task() and every raw payload read that a caller or _stage_claim() might see target_ids
    from -- so every consumer sees the same, already-distinct list."""
    if isinstance(payload, dict) and isinstance(payload.get('target_ids'), list):
        return payload | {'target_ids': list(dict.fromkeys(payload['target_ids']))}
    return payload


def _sane_number(value):
    """True only if value is a real number usable in ordinary arithmetic: not a bool, finite, and within
    a range that keeps it from overflowing when mixed with a float elsewhere (math.isfinite() itself
    raises OverflowError on a plain int too large to convert to a float, so that is caught here, not left
    to surface as an uncaught exception downstream; a non-numeric value, a string resets_at among them,
    fails the isinstance check before any arithmetic is attempted)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and -1e15 < value < 1e15
    except OverflowError:
        return False


def valid_allowance(allowance):
    """True only if allowance is a dict whose used_percent, and whose resets_at and at when present, are
    each a sane number: a scanner can hand back an allowance object with one of these of the wrong type,
    non-finite, or absurdly large while still reporting it as present, and every consumer of an allowance
    reading -- admission, tracking and spend -- does arithmetic on them without checking first unless it
    goes through this."""
    if not isinstance(allowance, dict):
        return False
    if not _sane_number(allowance.get('used_percent')) or not 0 <= allowance['used_percent'] <= 100:
        return False
    resets_at = allowance.get('resets_at')
    if resets_at is not None and not _sane_number(resets_at):
        return False
    at = allowance.get('at')
    return at is None or _sane_number(at)


def valid_usage(usage):
    """True only if usage is a dict whose four cumulative counters are each a sane, non-negative number:
    the one shape every arithmetic site over a usage dict in this subsystem requires before it is stored,
    subtracted or treated as a baseline."""
    if not isinstance(usage, dict):
        return False
    return all(_sane_number(usage.get(key)) and usage[key] >= 0 for key in USAGE)


def _uncached(usage):
    if 'uncached_input' in usage:
        return usage['uncached_input']
    if all(_sane_number(usage.get(k)) and usage[k] >= 0 for k in ('input', 'cached_input')):
        return max(0, usage['input'] - usage['cached_input'])
    return 0


def usage_delta(usage, base):
    if not valid_usage(base) or not isinstance(usage, dict):
        return None
    delta = {key: max(0, usage[key] - base[key]) if _sane_number(usage.get(key)) and usage[key] >= 0 else 0
             for key in USAGE}
    delta['uncached_input'] = max(0, _uncached(usage) - _uncached(base))
    delta['input'] = max(delta['input'], delta['uncached_input'] + delta['cached_input'])
    return delta


def _spend_totals(retired):
    total = {key: (retired or {}).get(key, 0) for key in USAGE}
    total['uncached_input'] = (retired or {}).get('uncached_input', max(0, total['input'] - total['cached_input']))
    return total


def _currency_bound(total, prices):
    unclassified = max(0, total['input'] - total['uncached_input'] - total['cached_input'])
    return (total['uncached_input'] * prices['input'] + total['cached_input'] * prices['cached_input']
            + unclassified * min(prices['input'], prices['cached_input']) + total['output'] * prices['output']) / 1_000_000


def same_usage_counters(left, right):
    return all(left.get(key) == right.get(key) for key in USAGE) and _uncached(left) == _uncached(right)


def merge_usage_counters(current, incoming):
    """Preserve cumulative maxima. Only a pair from one reading establishes uncached input."""
    base = current if isinstance(current, dict) else {}
    merged = {}
    for key in USAGE:
        values = (base.get(key), incoming.get(key))
        merged[key] = max((v for v in values if _sane_number(v) and v >= 0), default=None)
    uncached = max(_uncached(base), _uncached(incoming))
    if uncached != _uncached(merged):
        merged['uncached_input'] = uncached
    return merged


def fresh_worker_record(record):
    """True only when a stored worker record is both marked fresh by this subsystem's own freshness
    tracking and carries a valid usage: a baseline is taken only from a reading this observation actually
    confirmed, never from one inherited, absent or malformed. A record without the 'inherited' key (one
    an earlier release wrote) is not fresh."""
    return bool(record) and record.get('inherited') is False and valid_usage(record.get('usage'))


TRACKER_FIELDS = ('base', 'last', 'carried', 'resets_at', 'at', 'readable')


def normalize_tracker(tracker):
    """A stored allowance tracker, sanitized for every reader before arithmetic: resets_at and at that
    are not sane numbers count as absent, and 'measurable' is False when base, last or carried is not a
    sane number, so a value a buggy release once wrote is a reported-unknown measurement everywhere,
    never a crash. None when there is no tracker. The returned dict always carries 'measurable' for the
    caller's own branching; a caller that re-stores a tracker takes only TRACKER_FIELDS from it, never
    that key, so it is never written into the counters state."""
    if not isinstance(tracker, dict):
        return None
    resets_at, at = tracker.get('resets_at'), tracker.get('at')
    measurable = all(_sane_number(tracker.get(key)) for key in ('base', 'last', 'carried'))
    return {
        'base': tracker.get('base'), 'last': tracker.get('last'), 'carried': tracker.get('carried'),
        'resets_at': resets_at if _sane_number(resets_at) else None,
        'at': at if _sane_number(at) else None,
        'readable': bool(tracker.get('readable', True)),
        'measurable': measurable,
    }


def qualifying_reading(observation, worker_id, since):
    """The usage inside `observation` (an observe_session()-style dict: 'failed' plus a 'snapshot'
    carrying 'usage'/'unknown'/'workers'/'observed_at') that may become the baseline of `worker_id`
    (None for the session itself) within a window starting at `since`: obtained by this observation
    (not failed), valid (not flagged unknown for a session, fresh for a worker), and acquired at or
    after `since`. None when it may not -- the one check every passively-observed baseline capture
    applies, so a reading from outside a participant's current window, or one this observation never
    actually confirmed, is never taken as its baseline."""
    if observation.get('failed') or (observation.get('snapshot') or {}).get('stale_since'):
        return None
    snapshot = observation.get('snapshot') or {}
    if worker_id is None:
        usage = snapshot.get('usage')
        if 'usage' in (snapshot.get('unknown') or []) or not valid_usage(usage):
            return None
    else:
        record = (snapshot.get('workers') or {}).get(worker_id)
        if not fresh_worker_record(record):
            return None
        usage = record['usage']
    acquired_at = snapshot.get('observed_at')
    if not _sane_number(acquired_at) or acquired_at < since:
        return None
    if worker_id is not None and _sane_number(record.get('created_at')) and record['created_at'] >= since:
        return dict.fromkeys(USAGE, 0)
    return usage


def _supplied_reading(entry):
    if isinstance(entry, dict) and 'usage' in entry:
        return entry.get('usage'), entry.get('at'), entry.get('revision')
    return entry, None, None


def _starting_reading(entry, revision, since, snapshot, worker=None):
    usage, at, acquired_revision = _supplied_reading(entry)
    if valid_usage(usage) and (valid_usage(entry) or (_sane_number(at) and at >= since and acquired_revision == revision)):
        return usage
    return qualifying_reading({'snapshot': snapshot}, worker, since)


def timestamp(value, name='next_run_at'):
    if isinstance(value, str):
        try:
            parsed = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                raise ValueError()
            value = parsed.timestamp()
        except ValueError:
            raise StoreError(f'{name} must be an epoch or timezone-aware ISO timestamp') from None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise StoreError(f'{name} must be a finite nonnegative timestamp')
    return float(value)


def number(value, name, minimum=1):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise StoreError(f'{name} must be an integer >= {minimum}')
    return value


def object_value(value, name):
    if not isinstance(value, dict):
        raise StoreError(f'{name} must be an object')
    return value


def normalize_binding_input(data):
    """Accept legacy single-runtime or explicit cross-runtime binding definitions."""
    if not isinstance(data, dict):
        raise StoreError('binding input must be a JSON object')
    binding_id = text(data.get('id'), 'id')
    if 'supervisor' in data or 'targets' in data:
        supervisor = object_value(data.get('supervisor'), 'supervisor')
        sup_runtime = supervisor.get('runtime', 'codex')
        if sup_runtime not in SUPPORTED_RUNTIMES:
            raise StoreError('supervisor runtime must be codex or claude')
        sup_session = identity(supervisor.get('session_id'), 'supervisor.session_id')
        raw_targets = data.get('targets', [])
        if not isinstance(raw_targets, list):
            raise StoreError('targets must be a list of {runtime, session_id} objects')
        targets = []
        for entry in raw_targets:
            item = object_value(entry, 'targets entry')
            t_rt = item.get('runtime', sup_runtime)
            if t_rt not in SUPPORTED_RUNTIMES:
                raise StoreError('target runtime must be codex or claude')
            t_sid = identity(item.get('session_id'), 'targets.session_id')
            targets.append({'runtime': t_rt, 'session_id': t_sid})
    else:
        sup_runtime = data.get('runtime', 'codex')
        if sup_runtime not in SUPPORTED_RUNTIMES:
            raise StoreError('runtime must be codex or claude')
        sup_session = identity(data.get('session_id'), 'session_id')
        target_runtimes_raw = data.get('target_runtimes') or {}
        if not isinstance(target_runtimes_raw, dict):
            raise StoreError('target_runtimes must be an object mapping session_id to runtime')
        target_runtimes = {}
        for k, v in target_runtimes_raw.items():
            nk = identity(k, 'target_runtimes key')
            if nk in target_runtimes:
                raise StoreError('duplicate target_runtimes key: ' + nk)
            if v not in SUPPORTED_RUNTIMES:
                raise StoreError('target_runtimes value must be codex or claude')
            target_runtimes[nk] = v
        targets = []
        for sid in strings(data.get('target_ids', []), 'target_ids'):
            t_sid = identity(sid, 'target_id')
            t_rt = target_runtimes.get(t_sid, sup_runtime)
            if t_rt not in SUPPORTED_RUNTIMES:
                raise StoreError('target runtime must be codex or claude')
            targets.append({'runtime': t_rt, 'session_id': t_sid})
        if set(target_runtimes) - {item['session_id'] for item in targets}:
            raise StoreError('target_runtimes contains unknown target session IDs')
    target_ids = [item['session_id'] for item in targets]
    if len(set(target_ids)) != len(target_ids) or sup_session in target_ids:
        raise StoreError('target IDs must be distinct from one another and supervisor')
    participants = [{'session_id': sup_session, 'runtime': sup_runtime, 'role': 'supervisor'}] + [
        {'session_id': item['session_id'], 'runtime': item['runtime'], 'role': 'target'} for item in targets
    ]
    runtimes = sorted({item['runtime'] for item in participants})
    return {
        'id': binding_id,
        'runtime': sup_runtime,
        'session_id': sup_session,
        'target_ids': target_ids,
        'participants': participants,
        'runtimes': runtimes,
        'cross_runtime': len(runtimes) > 1,
    }


def _canonical_project_fallback(project_path):
    resolved = Path(project_path).expanduser().resolve()
    if not resolved.exists():
        return str(resolved)
    try:
        top = subprocess.run(['git', '-C', str(resolved), 'rev-parse', '--show-toplevel'], capture_output=True, text=True, timeout=10)
        if top.returncode != 0:
            return str(resolved)
        toplevel = str(Path(top.stdout.strip()).resolve())
        dirs = subprocess.run(
            ['git', '-C', str(resolved), 'rev-parse', '--path-format=absolute', '--absolute-git-dir', '--git-common-dir'],
            capture_output=True, text=True, timeout=10,
        )
        lines = dirs.stdout.splitlines() if dirs.returncode == 0 else []
        if len(lines) == 2:
            git_dir, common_dir = Path(lines[0]), Path(lines[1])
            if git_dir != common_dir and common_dir.name == '.git':
                return str(common_dir.parent.resolve())
        return toplevel
    except (OSError, subprocess.SubprocessError):
        return str(resolved)


def _load_board_store_module():
    candidates = []
    kit_home = os.environ.get('PA2S_HOME') or os.environ.get('MRCALL_KIT_HOME')
    if kit_home:
        candidates.append(Path(kit_home) / 'board_app/store.py')
    here = Path(__file__).absolute()
    candidates.append(here.parents[1] / 'board/store.py')
    candidates.append(here.parents[1] / 'board_app/store.py')
    for candidate in candidates:
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location('pa2s_board_store', candidate)
            if spec is None or spec.loader is None:
                raise StoreError(f'board module loader unavailable: {candidate}')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return None


def canonical_project_path(raw_path):
    """Use the effective board package's project identity or the standalone Git fallback."""
    module = _load_board_store_module()
    if module is not None:
        return module.canonical_project(raw_path)
    return _canonical_project_fallback(raw_path)


def default_state_dir():
    base = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state'))
    return base / 'pa2s/supervision'


def modules():
    try:
        from . import authority, ledger
    except ImportError:
        import authority
        import ledger
    return authority, ledger


def session_state(snapshot):
    """working, idle, waiting, unreachable or unknown: only `working` means the session is doing work."""
    if not snapshot or snapshot.get('stale_since'):
        return 'unknown'
    status = snapshot.get('status')
    if status == 'idle':
        return 'idle'
    if status == 'active':
        return 'waiting' if snapshot.get('flags') else 'working'
    if status in ('notLoaded', 'systemError'):
        return 'unreachable'
    return 'unknown'


class Store:
    def __init__(self, state_dir=None, ledger_path=None):
        # Lexically normalized before any symlink check, not merely made absolute: an un-normalized
        # "/no-such-component/../bin/probe" walks parents that never include /bin itself, so a real,
        # possibly symlinked /bin stays invisible to the loop below and the later .resolve() can follow
        # it unchecked. normpath collapses the ".." purely as text, with no filesystem access of its own.
        self.root = Path(os.path.normpath(str(Path(state_dir or default_state_dir()).absolute())))
        for part in [self.root, *self.root.parents]:
            if part.is_symlink():
                raise StoreError(f'symlink state path refused: {part}')
        # Canonical identity after the symlink checks above, not whatever spelling the caller gave: a
        # root given as temporary/../persistent must be the same identity as persistent, so removing the
        # intermediate directory later never makes a still-live claim's own database read as absent.
        self.root = self.root.resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._private(self.root, directory=True)
        self.path = self.root / 'state.sqlite3'
        for suffix in ('', '-wal', '-shm', '-journal'):
            # Another process can delete a sidecar at any moment. One lstat call decides.
            self._private(Path(str(self.path) + suffix), missing_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self._private(self.path)
        self.conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA foreign_keys=ON')
        self.conn.execute('PRAGMA busy_timeout=10000')
        self.legacy = False
        self.schema_version = SCHEMA_VERSION
        self._ledger = None
        # The override this call was given, absolute and expanded, or None to mean "use the default":
        # resolved once here, before any schema decision, so a fresh root persists the ledger it was
        # actually given, not always the environment's default regardless of what the caller asked for.
        requested_ledger = str(Path(ledger_path).expanduser().absolute()) if ledger_path is not None else None
        try:
            with self.transaction():
                version = self.conn.execute('PRAGMA user_version').fetchone()[0]
                if version > SCHEMA_VERSION:
                    raise StoreError(f'newer schema {version}; supported {SCHEMA_VERSION}; writes refused')
                if version == 0:
                    tables = self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    if tables:
                        raise StoreError('unversioned populated database refused; no automatic migration')
                    if self.path.stat().st_size:
                        backup = self.root / 'state.sqlite3.v0.backup'
                        if backup.exists() or backup.is_symlink():
                            self._private(backup)
                        else:
                            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                            with os.fdopen(fd, 'wb') as output:
                                output.write(self.path.read_bytes())
                                output.flush()
                                os.fsync(output.fileno())
                    self._schema(requested_ledger)
                    self.schema_version = SCHEMA_VERSION
                elif version < 2:
                    # Schema 1 roots stay read/stop-only; schema 2 roots stay active for single-runtime tasks without migration.
                    self.legacy = True
                    self.schema_version = version
                else:
                    self.schema_version = version
            if self.legacy:
                self.ledger_path = None
            else:
                recorded = self.meta('ledger_path')
                if requested_ledger is not None and recorded is not None and requested_ledger != recorded:
                    raise StoreError(
                        f'ledger_path {requested_ledger} conflicts with {recorded}, the ledger this state root '
                        'was created with; reopen without an override, or with the recorded path'
                    )
                self.ledger_path = requested_ledger if requested_ledger is not None else recorded
        except BaseException:
            self.conn.close()
            raise

    @staticmethod
    def _private(path, directory=False, *, missing_ok=False):
        try:
            info = path.lstat()
        except FileNotFoundError:
            if missing_ok:
                return
            raise
        wanted = stat.S_ISDIR if directory else stat.S_ISREG
        if not wanted(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise StoreError(f'unsafe ownership, type or permissions: {path}')
        if missing_ok and not info.st_nlink:
            return  # another process deleted it during the lstat call
        if not directory and info.st_nlink != 1:
            raise StoreError(f'hard-linked state file refused: {path}')

    def _schema(self, requested_ledger=None):
        _, ledger = modules()
        statements = [
            'CREATE TABLE bindings (id TEXT PRIMARY KEY, runtime TEXT NOT NULL, session_id TEXT NOT NULL UNIQUE, target_ids TEXT NOT NULL, status TEXT NOT NULL, generation INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)',
            'CREATE TABLE binding_participants (binding_id TEXT NOT NULL REFERENCES bindings(id), session_id TEXT NOT NULL, runtime TEXT NOT NULL, role TEXT NOT NULL, PRIMARY KEY(binding_id, session_id))',
            'CREATE TABLE tasks (id TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL REFERENCES bindings(id), status TEXT NOT NULL, revision INTEGER NOT NULL, generation INTEGER NOT NULL, next_run_at REAL NOT NULL, interval_seconds INTEGER, payload TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)',
            'CREATE TABLE executions (id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), supervisor_id TEXT NOT NULL REFERENCES bindings(id), generation INTEGER NOT NULL, binding_generation INTEGER NOT NULL, status TEXT NOT NULL, scheduled_at REAL NOT NULL, started_at REAL, finished_at REAL, lease_until REAL, result TEXT, triggers TEXT, closing_set TEXT, working INTEGER, UNIQUE(task_id, scheduled_at, generation))',
            'CREATE TABLE outbox (id TEXT PRIMARY KEY, execution_id TEXT NOT NULL REFERENCES executions(id), status TEXT NOT NULL, payload TEXT NOT NULL, client_message_id TEXT NOT NULL UNIQUE, native_submission_id TEXT, attempts INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL)',
            'CREATE TABLE audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, entity_id TEXT NOT NULL, details TEXT NOT NULL)',
            'CREATE TABLE memory (id TEXT PRIMARY KEY, supervisor_id TEXT NOT NULL REFERENCES bindings(id), task_id TEXT REFERENCES tasks(id), kind TEXT NOT NULL, content TEXT NOT NULL, source TEXT NOT NULL, evidence TEXT NOT NULL, created_at REAL NOT NULL, supersedes TEXT UNIQUE REFERENCES memory(id))',
            'CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)',
            'CREATE TABLE sessions (session_id TEXT NOT NULL, runtime TEXT NOT NULL, snapshot TEXT NOT NULL, cursor TEXT, observed_at REAL NOT NULL, stale_since REAL, PRIMARY KEY(runtime, session_id))',
            'CREATE TABLE observations (sequence INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, session_id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL)',
            'CREATE TABLE messages (session_id TEXT NOT NULL, id TEXT NOT NULL, turn_id TEXT, client_id TEXT, at REAL, origin TEXT NOT NULL, ref TEXT UNIQUE, text TEXT NOT NULL, observed_at REAL NOT NULL, PRIMARY KEY(session_id, id))',
            'CREATE TABLE deliveries (client_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, kind TEXT NOT NULL, task_id TEXT, execution_id TEXT, state TEXT NOT NULL, text TEXT NOT NULL, sent_at REAL NOT NULL, latest_at REAL NOT NULL, consumed_at REAL, turn_id TEXT, detail TEXT)',
            'CREATE TABLE items (task_id TEXT NOT NULL REFERENCES tasks(id), id TEXT NOT NULL, owner TEXT, text TEXT NOT NULL, status TEXT NOT NULL, evidence TEXT NOT NULL, closed_at REAL, PRIMARY KEY(task_id, id))',
            'CREATE TABLE steps (task_id TEXT NOT NULL REFERENCES tasks(id), id TEXT NOT NULL, session_id TEXT NOT NULL, description TEXT NOT NULL, artifact TEXT NOT NULL, estimate_seconds INTEGER NOT NULL, declared_at REAL NOT NULL, declared_execution TEXT NOT NULL, status TEXT NOT NULL, closed_at REAL, flags TEXT NOT NULL, PRIMARY KEY(task_id, id))',
            'CREATE TABLE closures (task_id TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, execution_id TEXT, at REAL NOT NULL, PRIMARY KEY(task_id, kind, ref))',
            'CREATE TABLE waits (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, session_id TEXT NOT NULL, execution_id TEXT NOT NULL, condition TEXT NOT NULL, latest_at REAL NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, resolved_at REAL)',
            'CREATE TABLE parks (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, execution_id TEXT, reason TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL, positions TEXT NOT NULL, question_id TEXT, created_at REAL NOT NULL, effective_at REAL)',
            'CREATE TABLE triggers (sequence INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL, at REAL NOT NULL, execution_id TEXT)',
            'CREATE TABLE reviews (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, kind TEXT NOT NULL, park_id TEXT, reason TEXT NOT NULL, status TEXT NOT NULL, pid INTEGER, started_at REAL NOT NULL, finished_at REAL, verdict TEXT, tokens INTEGER)',
            'CREATE TABLE counters (task_id TEXT PRIMARY KEY, no_closure INTEGER NOT NULL, step_closures INTEGER NOT NULL, step_reviews INTEGER NOT NULL, rejections INTEGER NOT NULL, abandoned INTEGER NOT NULL, state TEXT NOT NULL)',
            'CREATE TABLE baselines (task_id TEXT NOT NULL, session_id TEXT NOT NULL, usage TEXT NOT NULL, PRIMARY KEY(task_id, session_id))',
            'CREATE INDEX task_due ON tasks(status, next_run_at)',
            'CREATE INDEX execution_state ON executions(supervisor_id, status)',
            'CREATE INDEX memory_scope ON memory(supervisor_id, task_id)',
            'CREATE INDEX trigger_pending ON triggers(task_id, execution_id)',
            'CREATE INDEX message_client ON messages(session_id, client_id)',
            'CREATE INDEX session_id_lookup ON sessions(session_id)',
        ]
        for statement in statements:
            self.conn.execute(statement)
        for table in ('audit', 'memory', 'observations', 'messages'):
            for action in ('UPDATE', 'DELETE'):
                self.conn.execute(f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT, 'append-only table'); END")
        # Record the ledger actually selected for this root, not always the environment's default: an
        # explicit override at creation must be the one path every later reopen without an override reads
        # back, or a second live task in the same root could end up checked against a different ledger
        # than the one its first task's claim is actually in.
        self.conn.execute('INSERT INTO meta VALUES(?,?)', ('ledger_path', requested_ledger if requested_ledger is not None else str(ledger.default_path())))
        self.conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')

    def _commit_staged_claims(self, ledger_mod, ledger, staged):
        """Commit transaction()'s staged claims against the ledger, in a frame of its own rather than a
        try/except nested inside the generator that calls this: see the call site's own comment for why."""
        state_committed = False

        def commit_state():
            nonlocal state_committed
            self.conn.execute('COMMIT')
            state_committed = True

        try:
            ledger.commit_claim_sets(staged, str(self.root), self._claim_alive, commit_state)
        except BaseException as error:
            # But only an Exception is ever turned into the committed-outcome error: KeyboardInterrupt
            # and SystemExit are not failures of the ledger's own bookkeeping to report as one, and
            # must propagate exactly as raised, never wrapped.
            if state_committed and isinstance(error, Exception):
                raise StateCommittedError(
                    f"the state change for task(s) {', '.join(sorted(staged))} of {self.root} is committed; "
                    f'the ledger could not finish: {error}'
                ) from error
            if isinstance(error, ledger_mod.LedgerError):
                raise StoreError('one completion task per target: ' + str(error)) from None
            raise

    @contextlib.contextmanager
    def transaction(self):
        """One state.sqlite3 transaction; a body that stages claims via `_stage_claim`/`_stage_release` commits
        them against the ledger as one coordinated batch (`Ledger.commit_claim_sets()`), ordered so the ledger
        never claims a target the state change did not also commit. See StateCommittedError for the one failure
        mode that is not a plain rollback.

        Refused immediately, before any rollback handling runs, when this connection is already inside a
        transaction: a caller's own already-open transaction must never be touched by a nested attempt's
        error handling."""
        if self.conn.in_transaction:
            raise StoreError('a transaction is already open on this connection; nested transactions are refused')
        staged = {}
        _, ledger_mod = modules()
        try:
            try:
                self.conn.execute('BEGIN IMMEDIATE')
                yield staged
                if not staged or self.legacy:
                    self.conn.execute('COMMIT')
                    return
                ledger = self.ledger()
                # Called rather than nested inline: a try/except entered directly in this generator frame,
                # right after it resumes past yield, can leave the finally below unreached if an asynchronous
                # exception lands exactly on entry to that nested try -- a gap between the outer frame's own
                # exception handling and the inner one's that a plain function call does not have.
                self._commit_staged_claims(ledger_mod, ledger, staged)
            finally:
                # One continuous try/finally over the whole lifetime: the yielded body raising, BEGIN/COMMIT
                # itself failing, ledger() failing to acquire, or commit_claim_sets() failing before its own
                # commit_state() ran, all leave the state transaction open here, rolled back below or caught
                # by the outer guard -- close_if_in_transaction() states the two cases this cannot cover.
                # Nothing to do when commit_state() already ran: that COMMIT already closed the transaction.
                if self.conn.in_transaction:
                    error = sys.exc_info()[1] or StoreError('transaction left open without a propagating exception')
                    ledger_mod.rollback_or_close(self.conn, error)
        finally:
            # Outer guard around the inner try/finally above, not a nested try entered right after yield
            # (the pattern the comment above protects against): an asynchronous exception landing inside
            # that inner finally, before its own ROLLBACK runs, can leave the transaction open even after
            # it returns. This cannot protect against a second asynchronous exception landing inside
            # itself, between the check and close().
            ledger_mod.close_if_in_transaction(self.conn)

    def close(self):
        if self._ledger is not None:
            self._ledger.close()
        self.conn.close()

    def meta(self, key):
        row = self.conn.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return row[0] if row else None

    def ledger(self):
        """The account ledger this root recorded at creation; the environment cannot redirect it later."""
        if self.legacy:
            raise StoreError(LEGACY)
        if self._ledger is None:
            self._ledger = modules()[1].Ledger(self.ledger_path)
        return self._ledger

    def current(self):
        if self.legacy:
            raise StoreError(LEGACY)

    def audit(self, action, entity_id, details, actor='operator'):
        self.conn.execute('INSERT INTO audit(at, actor, action, entity_id, details) VALUES(?,?,?,?,?)',
                          (time.time(), text(actor, 'actor'), action, entity_id, json.dumps(details, allow_nan=False)))

    # ---- bindings ----

    def binding(self, binding_id):
        row = self.conn.execute('SELECT * FROM bindings WHERE id=?', (binding_id,)).fetchone()
        if row is None:
            raise StoreError(f'unknown binding: {binding_id}')
        result = dict(row)
        result['target_ids'] = json.loads(result['target_ids'])
        if self.schema_version >= 3:
            prows = self.conn.execute(
                "SELECT session_id, runtime, role FROM binding_participants WHERE binding_id=? ORDER BY CASE WHEN role='supervisor' THEN 0 ELSE 1 END, rowid",
                (binding_id,),
            ).fetchall()
            participants = [dict(r) for r in prows] if prows else (
                [{'session_id': result['session_id'], 'runtime': result['runtime'], 'role': 'supervisor'}]
                + [{'session_id': tid, 'runtime': result['runtime'], 'role': 'target'} for tid in result['target_ids']]
            )
        else:
            participants = (
                [{'session_id': result['session_id'], 'runtime': result['runtime'], 'role': 'supervisor'}]
                + [{'session_id': tid, 'runtime': result['runtime'], 'role': 'target'} for tid in result['target_ids']]
            )
        result['participants'] = participants
        result['participant_runtimes'] = {item['session_id']: item['runtime'] for item in participants}
        result['target_runtimes'] = {item['session_id']: item['runtime'] for item in participants if item['role'] == 'target'}
        result['runtimes'] = sorted({item['runtime'] for item in participants})
        return result

    def bind(self, data):
        self.current()
        norm = normalize_binding_input(data)
        binding_id = norm['id']
        runtime = norm['runtime']
        session = norm['session_id']
        targets = norm['target_ids']
        if self.schema_version < 3 and norm['cross_runtime']:
            raise StoreError('this state root uses schema 2 and supports single-runtime bindings only: use a new state root (--state-dir) for cross-runtime bindings')
        now = time.time()
        result = None
        try:
            with self.transaction() as staged:
                existing_by_sid = {}
                for brow in self.conn.execute('SELECT id, runtime, session_id, target_ids FROM bindings WHERE id!=?', (binding_id,)).fetchall():
                    existing_by_sid[brow['session_id']] = brow['runtime']
                    if self.schema_version < 3:
                        for tid in json.loads(brow['target_ids']):
                            existing_by_sid[tid] = brow['runtime']
                if self.schema_version >= 3:
                    for prow in self.conn.execute('SELECT session_id, runtime FROM binding_participants WHERE binding_id!=?', (binding_id,)).fetchall():
                        existing_by_sid[prow['session_id']] = prow['runtime']
                for participant in norm['participants']:
                    prev_rt = existing_by_sid.get(participant['session_id'])
                    if prev_rt and prev_rt != participant['runtime']:
                        raise StoreError(
                            f"session {participant['session_id']} is already bound under runtime {prev_rt} in this state root; "
                            'use a distinct --state-dir'
                        )
                old = self.conn.execute('SELECT * FROM bindings WHERE id=?', (binding_id,)).fetchone()
                if old:
                    current = self.binding(binding_id)
                    same = (current['runtime'] == runtime and current['session_id'] == session
                            and current['target_ids'] == targets and current['participants'] == norm['participants'])
                    if same:
                        if current['status'] == 'active':
                            # Found already active, by this check inside this call's own write lock: no
                            # activation happened here just now, whoever last did it, so a caller deciding
                            # whether to roll back an activation it is not sure is its own must not count
                            # this as one.
                            return current | {'reactivated': False}
                        self.conn.execute("UPDATE bindings SET status='active',generation=generation+1,updated_at=? WHERE id=?", (now, binding_id))
                        stray = self.conn.execute(
                            "SELECT id FROM tasks WHERE supervisor_id=? AND status IN ('active','blocked')",
                            (binding_id,),
                        ).fetchall()
                        for srow in stray:
                            self._fence(srow['id'])
                            self.conn.execute(
                                "UPDATE tasks SET status='paused',revision=revision+1,generation=generation+1,updated_at=? WHERE id=?",
                                (now, srow['id']),
                            )
                        self._stage_release(staged, [srow['id'] for srow in stray])
                        self.audit('reattach', binding_id, {'session_id': session, 'target_ids': targets, 'tasks_remain_paused': True}, data.get('actor', 'operator'))
                        # This call's own write lock just moved it from inactive to active: a caller
                        # deciding whether to roll back an activation that is its own can rely on this.
                        result = self.binding(binding_id) | {'reactivated': True}
                    else:
                        raise StoreError('binding identity cannot change; register a distinct session separately')
                else:
                    self.conn.execute('INSERT INTO bindings VALUES(?,?,?,?,?,?,?,?)', (binding_id, runtime, session, json.dumps(targets), 'active', 1, now, now))
                    if self.schema_version >= 3:
                        for participant in norm['participants']:
                            self.conn.execute('INSERT INTO binding_participants VALUES(?,?,?,?)',
                                              (binding_id, participant['session_id'], participant['runtime'], participant['role']))
                    self.audit('bind', binding_id, {'session_id': session, 'target_ids': targets, 'participants': norm['participants']}, data.get('actor', 'operator'))
                    result = self.binding(binding_id) | {'reactivated': True}
        except StateCommittedError as committed:
            # result is already the committed binding read inside the same transaction, before the ledger's
            # own bookkeeping failed: a caller never needs a second, fallible read to recover it.
            committed.result = result
            raise
        return result

    # ---- registry ----

    def registered(self, reference):
        return self.conn.execute("SELECT 1 FROM messages WHERE ref=? AND origin='operator'", (reference,)).fetchone() is not None

    def registry_message(self, reference):
        row = self.conn.execute("SELECT * FROM messages WHERE ref=? AND origin='operator'", (reference,)).fetchone()
        if row is None:
            raise StoreError(f'{reference} is not in the registry')
        return dict(row)

    def registry(self, session_id=None):
        query = "SELECT ref,session_id,turn_id,at,text FROM messages WHERE origin='operator'"
        rows = self.conn.execute(query + (' AND session_id=?' if session_id else '') + ' ORDER BY at,ref',
                                 ((session_id,) if session_id else ())).fetchall()
        return [dict(row) for row in rows]

    # ---- tasks ----

    def task(self, task_id):
        row = self.conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if row is None:
            raise StoreError(f'unknown task: {task_id}')
        columns = dict(row)
        payload = _dedupe_stored_targets(json.loads(columns.pop('payload')))
        # The row's own columns are authoritative: a payload key of the same name (however it got
        # there) must never shadow id/supervisor_id/status/revision/generation/next_run_at/
        # interval_seconds/created_at/updated_at, so merge the row last.
        return payload | columns

    def _limits(self, value, mode, runtimes=None):
        authority, _ = modules()
        limits = dict(object_value({} if value is None else value, 'limits'))
        extra = set(limits) - set(TECHNICAL) - {'provenance', 'parameter_provenance', 'spend', 'deadline_at', 'max_checks'}
        if extra:
            raise StoreError('unknown limits: ' + ', '.join(sorted(extra)) + '; an operator limit is a deadline, an assessment '
                             'count or a spend limit, and an estimate or a time slot an agent wrote is not a limit')
        provenance = limits.get('provenance')
        if provenance is not None:
            text(provenance, 'limits.provenance')
        sources = dict(object_value(limits.get('parameter_provenance', {}), 'limits.parameter_provenance'))
        for key, default in TECHNICAL.items():
            if key not in limits:
                limits[key] = default
                sources[key] = 'supervisor-default'
            else:
                sources.setdefault(key, provenance or 'supervisor')
            text(sources[key], 'limits.parameter_provenance.' + key)
            number(limits[key], 'limits.' + key, minimum=0 if key == 'recovery_attempts' else 1)
        limits['parameter_provenance'] = {key: sources[key] for key in TECHNICAL}
        limits['spend'] = authority.spend_limit(limits.get('spend'), self.registered, required=mode == 'completion', runtimes=runtimes)
        for key in ('deadline_at', 'max_checks'):
            entry = limits.get(key)
            if entry is None:
                limits[key] = None
                continue
            if not isinstance(entry, dict) or set(entry) != {'value', 'cites'}:
                raise StoreError(f'limits.{key} must be an object with value and cites; text an agent wrote is not an operator limit')
            checked = timestamp(entry['value'], 'limits.deadline_at.value') if key == 'deadline_at' else number(entry['value'], 'limits.max_checks.value')
            limits[key] = {'value': checked, 'cites': authority.cites(entry['cites'], f'limits.{key}.cites', self.registered)}
        return limits

    def _acceptance(self, value, targets, mode, task_id=None):
        if not isinstance(value, list) or not value:
            raise StoreError('acceptance must be a nonempty list')
        entries = []
        for entry in value:
            if isinstance(entry, str):
                entry = {'text': entry}
            if not isinstance(entry, dict) or set(entry) - {'id', 'text', 'owner'}:
                raise StoreError('each acceptance item is an object with text, owner and optionally id')
            owner = entry.get('owner')
            if owner is not None:
                owner = identity(owner, 'acceptance.owner')
                if owner not in targets:
                    raise StoreError('each acceptance item is owned by one of the task targets')
            elif mode == 'completion':
                raise StoreError('each acceptance item of a completion task names its owner among the targets')
            entries.append({'id': entry.get('id'), 'text': text(entry.get('text'), 'acceptance.text'), 'owner': owner})
        known = {row[0] for row in self.conn.execute('SELECT id FROM items WHERE task_id=?', (task_id,))} if task_id else set()
        used = [entry['id'] for entry in entries if entry['id'] is not None]
        if len(set(used)) != len(used) or any(ident not in known for ident in used):
            raise StoreError('an acceptance id is one Python already assigned to this task, used once')
        highest = max([int(ident[1:]) for ident in known] or [0])
        for entry in entries:
            if entry['id'] is None:
                highest += 1
                entry['id'] = f'A{highest}'
        return entries

    def _participating_runtimes(self, binding, targets):
        by_sid = binding.get('participant_runtimes', {})
        return sorted({by_sid.get(sid, binding['runtime']) for sid in [binding['session_id'], *targets]})

    def _operator_channel(self, data, binding):
        raw_channel = data.get('operator_channel')
        raw_sid = data.get('operator_session_id')
        if raw_channel is not None:
            channel = object_value(raw_channel, 'operator_channel')
            kind = channel.get('kind')
            if kind == 'dashboard':
                if self.schema_version < 3:
                    raise StoreError('this state root uses schema 2 and does not support dashboard operator channels: use a new state root (--state-dir)')
                if set(channel) - {'kind'}:
                    raise StoreError('dashboard operator_channel takes only {"kind": "dashboard"}')
                if raw_sid not in (None, 'dashboard'):
                    raise StoreError('operator_session_id cannot name a session when operator_channel is dashboard')
                return 'dashboard', {'kind': 'dashboard'}
            if kind == 'session':
                if set(channel) - {'kind', 'runtime', 'session_id'}:
                    raise StoreError('session operator_channel accepts only kind, runtime and session_id')
                op_sid = identity(channel.get('session_id'), 'operator_channel.session_id')
                if raw_sid is not None and identity(raw_sid, 'operator_session_id') != op_sid:
                    raise StoreError('operator_session_id conflicts with operator_channel.session_id')
                by_sid = binding.get('participant_runtimes', {})
                op_rt = channel.get('runtime') or by_sid.get(op_sid, binding['runtime'])
                if op_rt not in SUPPORTED_RUNTIMES:
                    raise StoreError('operator_channel.runtime must be codex or claude')
                if op_sid in by_sid and op_rt != by_sid[op_sid]:
                    raise StoreError('operator_channel.runtime contradicts bound session runtime')
                if self.schema_version < 3 and op_rt != binding['runtime']:
                    raise StoreError('this state root uses schema 2 and supports single-runtime bindings only: use a new state root (--state-dir)')
                return op_sid, {'kind': 'session', 'runtime': op_rt, 'session_id': op_sid}
            raise StoreError('operator_channel.kind must be session or dashboard')
        if raw_sid is None:
            raise StoreError('operator_session_id is required: the session where the operator gave the mandate, unless the operator names another')
        if raw_sid == 'dashboard':
            if self.schema_version < 3:
                raise StoreError('this state root uses schema 2 and does not support dashboard operator channels: use a new state root (--state-dir)')
            return 'dashboard', {'kind': 'dashboard'}
        op_sid = identity(raw_sid, 'operator_session_id')
        by_sid = binding.get('participant_runtimes', {})
        op_rt = data.get('operator_runtime') or by_sid.get(op_sid, binding['runtime'])
        if op_rt not in SUPPORTED_RUNTIMES:
            raise StoreError('operator_runtime must be codex or claude')
        if op_sid in by_sid and op_rt != by_sid[op_sid]:
            raise StoreError('operator_runtime contradicts bound session runtime')
        if self.schema_version < 3 and op_rt != binding['runtime']:
            raise StoreError('this state root uses schema 2 and supports single-runtime bindings only: use a new state root (--state-dir)')
        return op_sid, {'kind': 'session', 'runtime': op_rt, 'session_id': op_sid}

    def _task_board_project(self, data):
        board_project = data.get('board_project')
        if board_project is None:
            return None
        if self.schema_version < 3:
            raise StoreError('this state root uses schema 2 and does not support board_project: use a new state root (--state-dir)')
        return canonical_project_path(text(board_project, 'board_project'))

    def _task_payload(self, data, binding, task_id=None, *, board_project):
        authority, _ = modules()
        instruction = text(data.get('instruction'), 'instruction')
        mode = data.get('mode')
        if mode not in ('completion', 'observation'):
            raise StoreError('mode must be completion or observation')
        targets = [identity(x, 'target_id') for x in strings(data.get('target_ids', []), 'target_ids', nonempty=mode == 'completion')]
        if len(set(targets)) != len(targets):
            raise StoreError('target_ids must not list the same target twice')
        if not set(targets).issubset(binding['target_ids']):
            raise StoreError('task target is outside the exact binding')
        operator, operator_channel = self._operator_channel(data, binding)
        acceptance = self._acceptance(data.get('acceptance'), targets, mode, task_id)
        scope = text(data.get('scope'), 'scope')
        runtimes = self._participating_runtimes(binding, targets)
        limits = self._limits(data.get('limits'), mode, runtimes=runtimes)
        changes = data.get('ask_first')
        asks, record = authority.ask_first(changes, self.registered)
        statements = authority.cites(data.get('statements'), 'statements', self.registered, required=False)
        harness = data.get('harness')
        if harness is not None:
            object_value(harness, 'harness')
            for key in ('repo', 'git_dir', 'task_id'):
                text(harness.get(key), f'harness.{key}')
            if not Path(harness['repo']).is_absolute() or not Path(harness['git_dir']).is_absolute():
                raise StoreError('harness repo and git_dir must be absolute')
        payload = {'contract': 3 if self.schema_version >= 3 else 2, 'mode': mode, 'operator_session_id': operator,
                   'instruction': instruction, 'target_ids': targets, 'acceptance': acceptance, 'scope': scope,
                   'limits': limits, 'ask_first': asks, 'ask_first_changes': record, 'statements': statements,
                   'harness': harness, 'evidence': strings(data.get('evidence', []), 'evidence'),
                   'remaining': strings(data.get('remaining', []), 'remaining')}
        if self.schema_version >= 3:
            payload['operator_channel'] = operator_channel
            if board_project is not None:
                payload['board_project'] = board_project
        return payload

    def _claim_alive(self, state_root, task_id, session_id=None):
        """(status, detail): status is held, free or unknown — whether state_root's own committed
        state.sqlite3 (read through a fresh read-only connection, even when state_root is this very root,
        so an open transaction's uncommitted writes never decide this) records task_id as active/blocked
        under an active binding and, when session_id is given, as an active completion claim naming it.
        detail is None for held/free and names the specific cause when status is unknown, so a refusal can
        report the owner and why it could not be verified.

        free needs positive evidence: the database is confirmed absent (ENOENT only; every other OSError,
        including ENOTDIR and EACCES, is unknown), or it is readable and shows the task absent, not
        active/blocked, under a binding that is not active, a record of the first contract (the root's own
        schema predates the mode/claim concept entirely, so no mode is ever present and no task under it
        ever held a claim), or a valid observation task. Anything else — an unreadable database, an SQLite
        error, a malformed payload, a mode that is neither completion nor observation, or a completion task
        whose target_ids is not a nonempty list of canonical session ids — is unknown: an observation task
        with a malformed target list is unknown too, not free, since the validator runs before the mode is
        read, and a schema-2-or-later payload with 'mode' stripped by other means is unknown too, not the
        first contract, since that is read from the root's own schema version, never the payload alone."""
        # A claim recorded under an old, non-canonical spelling of state_root (one containing an
        # intermediate directory later removed, for instance) must never read as free on that account:
        # the raw spelling is tried first, since that is the common, already-canonical case, and only
        # when it is confirmed absent does the canonicalized form get a second, independent try before
        # free is actually returned.
        candidates = list(dict.fromkeys([Path(state_root), Path(state_root).resolve()]))
        path = None
        for candidate in candidates:
            candidate_path = candidate / 'state.sqlite3'
            try:
                candidate_path.stat()
            except FileNotFoundError:
                continue
            except OSError as error:
                return 'unknown', f'{candidate_path} could not be confirmed absent: {error}'
            path = candidate_path
            break
        if path is None:
            return 'free', None
        try:
            uri = 'file:' + urllib.parse.quote(str(path), safe='/') + '?mode=ro'
            other = sqlite3.connect(uri, uri=True, timeout=5)
        except (sqlite3.Error, OSError) as error:
            return 'unknown', f'{path} could not be opened: {error}'
        try:
            try:
                other_schema_version = other.execute('PRAGMA user_version').fetchone()[0]
                row = other.execute(
                    "SELECT t.status,b.status,t.payload FROM tasks t JOIN bindings b ON b.id=t.supervisor_id WHERE t.id=?",
                    (task_id,),
                ).fetchone()
            except sqlite3.Error as error:
                return 'unknown', f'{path} could not be read: {error}'
        finally:
            other.close()
        if row is None:
            return 'free', None
        if row[0] not in ('active', 'blocked') or row[1] != 'active':
            return 'free', None
        try:
            payload = json.loads(row[2])
        except (ValueError, TypeError) as error:
            return 'unknown', f'task {task_id} of {path} has a malformed payload: {error}'
        if not isinstance(payload, dict):
            return 'unknown', f'task {task_id} of {path} has a non-object payload'
        mode = payload.get('mode')
        if mode is None and other_schema_version < 2:
            # A record of the first contract: this root's own schema predates the mode/claim concept
            # entirely, so no task it holds ever had a claim to begin with. Read from the database's own
            # schema version, never the payload alone -- a payload with 'mode' stripped by other means,
            # under a root whose schema does have modes, is a malformed record, not a first-contract one.
            return 'free', None
        targets = payload.get('target_ids')
        if not _valid_task_targets(mode, targets):
            return 'unknown', f'task {task_id} of {path} has a malformed mode or target_ids: mode={mode!r} target_ids={targets!r}'
        if mode == 'observation':
            return 'free', None
        if session_id is not None and session_id not in targets:
            return 'free', None
        return 'held', None

    def _stage_claim(self, staged, task_id, payload):
        """Refuse to stage a malformed payload -- an unknown mode, or a completion task whose target_ids is
        not an exact-canonical, nonempty list -- rather than stage a claim key that might not be the one
        the ledger already compares, upserts and looks up by. A task is re-staged from its stored payload
        on block, resume, reactivation, a dashboard reply and a rejected challenge; none of them re-run
        _task_payload()'s own validation, so this is where a payload in any other form is caught. No alias
        resolution: a target id that is not already canonical is a malformed payload, not a key to fix up
        here. A repeated target is valid and is staged once."""
        if self.legacy:
            return
        mode = payload.get('mode')
        targets = payload.get('target_ids')
        if not _valid_task_targets(mode, targets):
            raise StoreError(f'task {task_id} has a malformed mode or target_ids; cannot stage its claim: mode={mode!r} target_ids={targets!r}')
        if mode != 'completion':
            staged[task_id] = []
            return
        staged[task_id] = list(dict.fromkeys(targets))

    def _stage_release(self, staged, task_ids):
        if self.legacy:
            return
        for tid in task_ids:
            if tid:
                staged[tid] = []

    def _sync_items(self, task_id, acceptance):
        kept = {entry['id'] for entry in acceptance}
        for entry in acceptance:
            row = self.conn.execute('SELECT status FROM items WHERE task_id=? AND id=?', (task_id, entry['id'])).fetchone()
            if row is None:
                self.conn.execute('INSERT INTO items VALUES(?,?,?,?,?,?,?)', (task_id, entry['id'], entry['owner'], entry['text'], 'open', '[]', None))
            else:
                self.conn.execute("UPDATE items SET owner=?,text=?,status=CASE status WHEN 'dropped' THEN 'open' ELSE status END WHERE task_id=? AND id=?",
                                  (entry['owner'], entry['text'], task_id, entry['id']))
        for row in self.conn.execute('SELECT id FROM items WHERE task_id=?', (task_id,)).fetchall():
            if row[0] not in kept:
                self.conn.execute("UPDATE items SET status='dropped' WHERE task_id=? AND id=?", (task_id, row[0]))

    def _measurable(self, payload, binding):
        """A spend limit as a share of the allowance window needs every participating runtime to report its window."""
        limit = payload['limits'].get('spend')
        if not limit or limit['unit'] != 'allowance_percent':
            return
        by_sid = binding.get('participant_runtimes', {})
        spenders = [binding['session_id'], *payload['target_ids']]
        runtimes = {by_sid.get(s, binding['runtime']) for s in spenders}
        if len(runtimes) > 1 or 'claude' in runtimes:
            raise StoreError('no allowance window is shared across mixed or Claude runtimes, so allowance_percent is refused: give the spend limit in tokens')
        if not all(valid_allowance((snap := (self.session(session, runtime=by_sid.get(session, binding['runtime'])) or {})).get('allowance'))
                   and not snap.get('stale_since') and 'allowance' not in snap.get('unknown', []) for session in spenders):
            raise StoreError('every spending session of this task must report an allowance window for allowance_percent; give the spend limit in tokens')

    def _init_allowance_tracker(self, task_id, payload, binding):
        limit = payload['limits'].get('spend')
        if not limit or limit['unit'] != 'allowance_percent':
            return
        by_sid = binding.get('participant_runtimes', {})
        spenders = list(dict.fromkeys([binding['session_id'], *payload['target_ids']]))
        readings = []
        for sid in spenders:
            snap = self.session(sid, runtime=by_sid.get(sid, binding['runtime'])) or {}
            if valid_allowance(snap.get('allowance')) and not snap.get('stale_since') and 'allowance' not in snap.get('unknown', []):
                readings.append(snap['allowance'])
        if not readings:
            return
        newest = max(readings, key=lambda reading: reading.get('at') or 0)
        self._state(task_id, allowance={
            'base': newest['used_percent'],
            'last': newest['used_percent'],
            'resets_at': newest.get('resets_at'),
            # Absent, not coerced to 0: a missing 'at' is a state every reader already handles, and a
            # synthesized 0 would wrongly out-rank a later, genuinely timestamped reading as newer.
            'at': newest.get('at'),
            'carried': 0,
            'readable': True,
        })

    def preview_task(self, data):
        """Validate a task without creating it: what Python would record, for the display before activation."""
        self.current()
        binding = self.binding(text(data.get('supervisor_id'), 'supervisor_id'))
        if binding['status'] != 'active':
            raise StoreError('binding is detached')
        board_project = self._task_board_project(data)
        return {'id': text(data.get('id'), 'id'), 'supervisor_id': binding['id'],
                **self._task_payload(data, binding, board_project=board_project)}

    def create_task(self, data, baseline=None):
        self.current()
        task_id = text(data.get('id'), 'id')
        binding_id = text(data.get('supervisor_id'), 'supervisor_id')
        actor = text(data.get('actor', 'operator'), 'actor')
        interval = data.get('interval_seconds', 600)
        if interval is not None:
            number(interval, 'interval_seconds')
        now = time.time()
        due = timestamp(data.get('next_run_at', now))
        baseline = baseline or {}
        board_project = self._task_board_project(data)
        result = None
        try:
            with self.transaction() as staged:
                binding = self.binding(binding_id)
                if binding['status'] != 'active':
                    raise StoreError('binding is detached')
                payload = self._task_payload(data, binding, board_project=board_project)
                # The creation window starts at the launch observation: each participant's own
                # target_since is the acquisition time of its creation baseline reading (what
                # observe.baseline() stamped it with), not the blanket `now` of this insert --
                # a legacy plain usage dict (no acquisition time at all) keeps the old behaviour,
                # trusted as of this very call.
                decoded = {sid: _supplied_reading(entry) for sid, entry in baseline.items()}
                payload['target_since'] = {}
                for sid in dict.fromkeys([binding['session_id'], *payload['target_ids']]):
                    usage, at, _revision = decoded.get(sid, (None, None, None))
                    payload['target_since'][sid] = at if (valid_usage(usage) and _sane_number(at)) else now
                if payload['mode'] == 'completion':
                    # An entry that is not a valid usage counts as absent, same as a missing one: a
                    # caller-supplied reading this malformed was never actually read.
                    unread = [s for s in [binding['session_id'], *payload['target_ids']] if not valid_usage(decoded.get(s, (None,))[0])]
                    if unread:
                        raise StoreError('the token counter of ' + ', '.join(unread) + ' could not be read, so the spend limit could not be '
                                         'measured: creation refused; run registry-scan, check each session is readable, and retry')
                self._measurable(payload, binding)
                self.conn.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',
                                  (task_id, binding_id, 'active', 1, 1, due, interval, json.dumps(payload), now, now))
                self._sync_items(task_id, payload['acceptance'])
                self.conn.execute('INSERT INTO counters VALUES(?,?,?,?,?,?,?)', (task_id, 0, 0, 0, 0, 0, '{}'))
                self._init_allowance_tracker(task_id, payload, binding)
                for session in baseline:
                    usage = decoded[session][0]
                    if valid_usage(usage):
                        self.conn.execute('INSERT INTO baselines VALUES(?,?,?)', (task_id, session, json.dumps(usage)))
                self.trigger(task_id, 'activated', {})
                self.audit('task-create', task_id, payload, actor)
                self._stage_claim(staged, task_id, payload)
                result = self.task(task_id)
        except StateCommittedError as committed:
            committed.result = result
            raise
        return result

    def _fence(self, task_id):
        now = time.time()
        self.conn.execute("UPDATE outbox SET status='uncertain', updated_at=? WHERE execution_id IN (SELECT id FROM executions WHERE task_id=?) AND status='sending'", (now, task_id))
        self.conn.execute("UPDATE outbox SET status='cancelled', updated_at=? WHERE execution_id IN (SELECT id FROM executions WHERE task_id=?) AND status IN ('pending','claimed','not-delivered')", (now, task_id))
        if not self.legacy:
            # Triggers a fenced assessment held go back to pending: the observation is still owed a judgment.
            self.conn.execute("UPDATE triggers SET execution_id=NULL WHERE task_id=? AND execution_id IN (SELECT id FROM executions WHERE task_id=? AND status IN ('pending','claimed','running','delivered','sending','uncertain','not-delivered','unhealthy'))", (task_id, task_id))
            stale_done = list((self.counters(task_id)['state'].get('review_generations') or {}).keys())
            if stale_done:
                ph = ','.join('?' * len(stale_done))
                self.conn.execute(
                    f"UPDATE reviews SET status='invalidated', finished_at=? WHERE task_id=? AND kind='convergence' AND status='done' AND id IN ({ph})",
                    (now, task_id, *stale_done),
                )
            self.conn.execute("UPDATE reviews SET status='invalidated', finished_at=? WHERE task_id=? AND kind='convergence' AND status IN ('requested','running')", (now, task_id))
            self._state(task_id, limit_grace=None, review_message=None, review_generations={})
        self.conn.execute("UPDATE executions SET status='invalidated', finished_at=? WHERE task_id=? AND status IN ('pending','claimed','running','delivered','sending','uncertain','not-delivered','unhealthy')", (now, task_id))

    def update_task(self, data, baseline=None):
        self.current()
        task_id = text(data.get('id'), 'id')
        revision = number(data.get('revision'), 'revision')
        changes = object_value(data.get('changes'), 'changes')
        actor = text(data.get('actor', 'operator'), 'actor')
        allowed = {'instruction', 'target_ids', 'acceptance', 'scope', 'limits', 'harness', 'interval_seconds', 'next_run_at',
                   'operator_session_id', 'operator_channel', 'board_project', 'ask_first', 'statements'}
        if not changes or set(changes) - allowed:
            raise StoreError('unknown or empty task changes')
        board_project = self._task_board_project(changes) if 'board_project' in changes else None
        update_now = time.time()
        result = None
        try:
            with self.transaction() as staged:
                old = self.task(task_id)
                if old['revision'] != revision:
                    raise StoreError('revision conflict')
                if old['status'] in TERMINAL:
                    raise StoreError('terminal task cannot be updated')
                if old.get('contract') not in CURRENT_CONTRACTS:
                    raise StoreError(LEGACY)
                merged = old | {'ask_first': old['ask_first_changes']} | changes
                if 'operator_session_id' in changes and 'operator_channel' not in changes:
                    merged.pop('operator_channel', None)
                elif 'operator_channel' in changes and 'operator_session_id' not in changes:
                    merged.pop('operator_session_id', None)
                binding = self.binding(old['supervisor_id'])
                if binding['status'] != 'active':
                    raise StoreError('binding is detached')
                payload = _dedupe_stored_targets(json.loads(self.conn.execute('SELECT payload FROM tasks WHERE id=?', (task_id,)).fetchone()[0]))
                old_spend_unit = ((payload.get('limits') or {}).get('spend') or {}).get('unit')
                if 'board_project' not in changes:
                    board_project = old.get('board_project')
                new_payload = self._task_payload(merged, binding, task_id, board_project=board_project)
                payload.update(new_payload)
                if 'board_project' not in new_payload:
                    payload.pop('board_project', None)
                self._measurable(payload, binding)
                by_sid = binding.get('participant_runtimes', {})
                target_since = dict(payload.get('target_since') or {
                    sid: old['created_at'] for sid in dict.fromkeys([binding['session_id'], *old['target_ids']])
                })
                target_since.setdefault(binding['session_id'], old['created_at'])
                retired_spend = _spend_totals(payload.get('retired_spend'))
                retired_by_session = dict(payload.get('retired_by_session') or {})
                retired_unknown = list(payload.get('retired_unknown') or [])
                # A duplicated target stored by an earlier release (one that did not dedupe on write) is
                # one target: process it once so its baseline is retired once, not once per duplicate.
                removed_targets = list(dict.fromkeys(
                    sid for sid in old['target_ids'] if sid not in payload['target_ids'] and sid != binding['session_id']
                ))
                baseline_times = self.counters(task_id)['state'].get('baseline_times', {})

                def forget_baseline(ident):
                    self.conn.execute('DELETE FROM baselines WHERE task_id=? AND session_id=?', (task_id, ident))
                    baseline_times.pop(ident, None)

                for sid in removed_targets:
                    target_since.pop(sid, None)
                    rt = by_sid.get(sid, binding['runtime'])
                    snap = self.session(sid, runtime=rt) or {}
                    unreadable = bool(snap.get('stale_since')) or 'usage' in snap.get('unknown', [])

                    def retire_unit(ident, unit_usage, unit_unreadable):
                        brow = self.conn.execute('SELECT usage FROM baselines WHERE task_id=? AND session_id=?', (task_id, ident)).fetchone()
                        base = json.loads(brow['usage']) if brow else None
                        delta = usage_delta(unit_usage, base)
                        if (unit_unreadable or delta is None or not valid_usage(unit_usage)) and ident not in retired_unknown:
                            retired_unknown.append(ident)
                        if delta is not None:
                            for key in delta:
                                retired_spend[key] += delta[key]
                            retired_by_session[ident] = retired_by_session.get(ident, 0) + delta['total']
                        forget_baseline(ident)

                    retire_unit(sid, snap.get('usage'), unreadable)
                    for wid, wrec in (snap.get('workers') or {}).items():
                        retire_unit(wid, (wrec or {}).get('usage'),
                                   unreadable or 'workers' in snap.get('unknown', []) or bool((wrec or {}).get('unreadable')))
                baseline_map = dict(baseline or {})
                for sid in payload['target_ids']:
                    if sid not in old['target_ids']:
                        # The window starts at the acquisition time of a reading the caller acquired
                        # specifically for this insertion -- tagged with the exact revision this call
                        # is itself updating from, so a reading from an earlier or later revision (one
                        # a removal changed, in particular) never starts this window -- else at the
                        # update's own time, as it always was.
                        usage, at, entry_revision = _supplied_reading(baseline_map.get(sid))
                        target_since[sid] = at if (valid_usage(usage) and _sane_number(at) and entry_revision == revision) else update_now
                        # Re-entry replaces any inherited baseline: a row already existing for this
                        # session or one of its current workers -- left behind by an earlier release
                        # that did not clean it up on removal, or by an earlier removal in this same
                        # task's own history -- must never be kept as if it reflected usage from before
                        # this session rejoined. The capture loop below gives it a fresh one instead.
                        forget_baseline(sid)
                        reentry_rt = by_sid.get(sid, binding['runtime'])
                        reentry_snap = self.session(sid, runtime=reentry_rt) or {}
                        for wid in (reentry_snap.get('workers') or {}).keys():
                            forget_baseline(wid)
                if 'target_ids' in changes:
                    self._state(task_id, baseline_times=baseline_times or None)
                payload['target_since'] = target_since
                if any(retired_spend.values()) or retired_by_session or retired_unknown:
                    payload['retired_spend'] = retired_spend
                    payload['retired_by_session'] = retired_by_session
                    payload['retired_unknown'] = retired_unknown
                missing_spenders = []
                for sid in dict.fromkeys([binding['session_id'], *payload['target_ids']]):
                    since = target_since.get(sid, old['created_at'])
                    rt = by_sid.get(sid, binding['runtime'])
                    snap = self.session(sid, runtime=rt) or {}
                    if not self.conn.execute('SELECT 1 FROM baselines WHERE task_id=? AND session_id=?', (task_id, sid)).fetchone():
                        usage = _starting_reading(baseline_map.get(sid), revision, since, snap)
                        if usage:
                            self.conn.execute('INSERT INTO baselines VALUES(?,?,?)', (task_id, sid, json.dumps(usage)))
                        elif payload['mode'] == 'completion' and (snap.get('stale_since') or 'usage' in snap.get('unknown', []) or not valid_usage(snap.get('usage'))):
                            missing_spenders.append(sid)
                    for wid in snap.get('workers') or {}:
                        wusage = _starting_reading(baseline_map.get(wid), revision, since, snap, wid)
                        if wusage:
                            self.conn.execute('INSERT OR IGNORE INTO baselines VALUES(?,?,?)', (task_id, wid, json.dumps(wusage)))
                if missing_spenders:
                    raise StoreError('the token counter of ' + ', '.join(missing_spenders) + ' could not be read, so the spend limit could not be measured: update refused')
                interval = merged['interval_seconds']
                if interval is not None:
                    number(interval, 'interval_seconds')
                due = timestamp(merged['next_run_at'])
                self._fence(task_id)
                self.conn.execute('UPDATE tasks SET revision=revision+1,generation=generation+1,next_run_at=?,interval_seconds=?,payload=?,updated_at=? WHERE id=?',
                                  (due, interval, json.dumps(payload), update_now, task_id))
                self._sync_items(task_id, payload['acceptance'])
                new_spend_unit = ((payload.get('limits') or {}).get('spend') or {}).get('unit')
                if old_spend_unit != new_spend_unit:
                    state_now = self.counters(task_id)['state']
                    fired_clean = {k: v for k, v in (state_now.get('fired') or {}).items() if not k.startswith('spend-')}
                    if new_spend_unit == 'allowance_percent':
                        self._init_allowance_tracker(task_id, payload, binding)
                    else:
                        self._state(task_id, allowance=None)
                    new_lb = self.spend(self.task(task_id))['lower_bound'] or 0
                    self._state(task_id, fired=fired_clean, closure_spend=new_lb, spend_readable=True)
                elif new_spend_unit == 'allowance_percent':
                    tracker = normalize_tracker(self.counters(task_id)['state'].get('allowance'))
                    if not tracker:
                        self._init_allowance_tracker(task_id, payload, binding)
                    elif 'target_ids' in changes:
                        spenders = list(dict.fromkeys([binding['session_id'], *payload['target_ids']]))
                        readable = all(
                            valid_allowance((snap := (self.session(sid, runtime=by_sid.get(sid, binding['runtime'])) or {})).get('allowance'))
                            and not snap.get('stale_since')
                            and 'allowance' not in snap.get('unknown', [])
                            for sid in spenders
                        )
                        # Re-stored through TRACKER_FIELDS only, not the normalized dict's 'measurable'
                        # key: this also rewrites a malformed resets_at/at (one an earlier release wrote)
                        # to absent the next time this tracker is touched.
                        self._state(task_id, allowance={key: tracker[key] for key in TRACKER_FIELDS} | {'readable': readable})
                if old['status'] in ('active', 'blocked'):
                    self.trigger(task_id, 'task-updated', {'changes': sorted(changes)})
                self.audit('task-update', task_id, changes, actor)
                if old['status'] in ('active', 'blocked'):
                    self._stage_claim(staged, task_id, payload)
                result = self.task(task_id)
        except StateCommittedError as committed:
            committed.result = result
            raise
        return result

    def task_state(self, data):
        task_id = text(data.get('id'), 'id')
        revision = number(data.get('revision'), 'revision')
        action = text(data.get('action'), 'action')
        states = {'pause': 'paused', 'resume': 'active', 'complete': 'completed', 'fail': 'failed', 'cancel': 'cancelled', 'block': 'blocked'}
        if action not in states:
            raise StoreError('invalid task state action')
        reason = text(data.get('reason'), 'reason')
        actor = text(data.get('actor', 'operator'), 'actor')
        evidence = strings(data.get('evidence', []), 'evidence')
        remaining = strings(data.get('remaining', []), 'remaining')
        if action == 'complete' and (not evidence or remaining):
            raise StoreError('completion requires evidence and no remaining obligations')
        if action in ('fail', 'block') and not remaining:
            raise StoreError('failed or blocked task requires remaining obligations')
        result = None
        try:
            with self.transaction() as staged:
                old = self.task(task_id)
                if old['revision'] != revision:
                    raise StoreError('revision conflict')
                if old['status'] in TERMINAL:
                    raise StoreError('terminal task cannot transition')
                current = old.get('contract') in CURRENT_CONTRACTS
                if not current and action in ('resume', 'block'):
                    raise StoreError(LEGACY)
                if action == 'resume' and old['status'] not in ('paused', 'blocked'):
                    raise StoreError('only paused or blocked tasks can resume')
                if action in ('resume', 'block') and self.binding(old['supervisor_id'])['status'] != 'active':
                    raise StoreError(f'cannot {action} task on detached binding')
                payload = _dedupe_stored_targets(json.loads(self.conn.execute('SELECT payload FROM tasks WHERE id=?', (task_id,)).fetchone()[0]))
                payload.update(reason=reason, evidence=evidence, remaining=remaining)
                park = None
                parked = self.conn.execute("SELECT id,status,created_at FROM parks WHERE task_id=? AND status IN ('challenging','parked') ORDER BY created_at DESC", (task_id,)).fetchone() if current else None
                is_dashboard = (payload.get('operator_channel') or {}).get('kind') == 'dashboard' or payload.get('operator_session_id') == 'dashboard'
                return_to_park = False
                if parked and action == 'resume':
                    if is_dashboard:
                        if old['status'] == 'paused':
                            return_to_park = True
                        else:
                            raise StoreError('dashboard-channel parks resume only via POST /api/supervision/park-reply once parked')
                    else:
                        # A park ends with the operator's words: an operator message newer than the park, read by the tick or cited here.
                        authority, _ = modules()
                        cited = authority.cites(data.get('cites'), 'cites', self.registered, required=False)
                        if not any(not ref.startswith('config:') and (self.registry_message(ref)['at'] or 0) > parked['created_at'] for ref in cited):
                            raise StoreError('the task is parked and waits for the operator: it resumes when the operator writes in an observed '
                                             'session, or with a resume that cites an operator message newer than the park')
                if current and action == 'block':
                    problems = []
                    park = self._park_checked(data.get('park'), old, problems)
                    if problems:
                        raise StoreError('; '.join(problems))
                if current and action == 'complete' and old['mode'] == 'completion':
                    problems = []
                    marks = self._marks(task_id, data.get('items'), problems, required=False)
                    if problems:
                        raise StoreError('; '.join(problems))
                    self._close_items(task_id, marks, None)
                    still = [row[0] for row in self.conn.execute("SELECT id FROM items WHERE task_id=? AND status='open' ORDER BY id", (task_id,))]
                    if still:
                        raise StoreError('completion requires every acceptance item closed with evidence; still open: ' + ', '.join(still))
                self._fence(task_id)
                next_status = 'blocked' if return_to_park else states[action]
                self.conn.execute('UPDATE tasks SET status=?,revision=revision+1,generation=generation+1,payload=?,updated_at=? WHERE id=?',
                                  (next_status, json.dumps(payload), time.time(), task_id))
                if current:
                    if action == 'block':
                        self._park_insert(self.task(task_id), park, None, actor, blocked=True)
                        self._stage_claim(staged, task_id, payload)
                    elif action == 'resume':
                        if return_to_park:
                            self.trigger(task_id, 'activated', {'resumed_to_park': parked['id']})
                        else:
                            if parked:
                                self.conn.execute("UPDATE parks SET status='resumed' WHERE task_id=? AND status IN ('challenging','parked')", (task_id,))
                                self.operator_spoke(task_id)
                                self.conn.execute('UPDATE counters SET abandoned=0 WHERE task_id=?', (task_id,))
                                self._state(task_id, reactivated_park=parked['id'], limit_grace=True, reactivation_results=0)
                            self.trigger(task_id, 'activated', {'resumed': True})
                        self._stage_claim(staged, task_id, payload)
                    else:
                        self._stage_release(staged, [task_id])
                self.audit('task-' + action, task_id, payload, actor)
                result = self.task(task_id)
        except StateCommittedError as committed:
            committed.result = result
            raise
        return result

    def detach(self, data, *, rollback_generation=None):
        binding_id = text(data.get('id'), 'id')
        reason = text(data.get('reason'), 'reason')
        actor = text(data.get('actor', 'operator'), 'actor')
        result = None
        try:
            with self.transaction() as staged:
                binding = self.binding(binding_id)
                if rollback_generation is not None:
                    if binding['generation'] != rollback_generation or self.conn.execute(
                        "SELECT 1 FROM tasks WHERE supervisor_id=? AND status IN ('active','blocked')", (binding_id,)
                    ).fetchone():
                        return binding
                if binding['status'] == 'detached':
                    return binding
                self.conn.execute("UPDATE bindings SET status='detached',generation=generation+1,updated_at=? WHERE id=?", (time.time(), binding_id))
                ids = self.conn.execute("SELECT id FROM tasks WHERE supervisor_id=? AND status NOT IN ('completed','failed','cancelled')", (binding_id,)).fetchall()
                for row in ids:
                    self._fence(row['id'])
                    self.conn.execute("UPDATE tasks SET status='paused',revision=revision+1,generation=generation+1,updated_at=? WHERE id=?", (time.time(), row['id']))
                self.audit('detach', binding_id, {'reason': reason, 'underlying_sessions_cancelled': False}, actor)
                self._stage_release(staged, [row['id'] for row in ids])
                result = self.binding(binding_id)
        except StateCommittedError as committed:
            committed.result = result
            raise
        return result

    # ---- memory ----

    def add_memory(self, data):
        memory_id = data.get('id', str(uuid.uuid4()))
        text(memory_id, 'id')
        binding_id = text(data.get('supervisor_id'), 'supervisor_id')
        task_id = data.get('task_id')
        kind = data.get('kind')
        if kind not in ('fact', 'hypothesis', 'decision', 'correction', 'authorization', 'failure', 'intervention', 'next-action'):
            raise StoreError('invalid memory kind')
        if kind == 'decision' and not self.legacy:
            parts = {key: data.get(key) for key in ('what', 'why', 'undo')}
            if any(not isinstance(value, str) or not value.strip() for value in parts.values()):
                raise StoreError('a decision taken without the operator is recorded with what, why and undo')
            data = data | {'content': json.dumps(parts)}
        content = text(data.get('content'), 'content')
        source = text(data.get('source'), 'source')
        evidence = strings(data.get('evidence', []), 'evidence')
        supersedes = data.get('supersedes')
        with self.transaction():
            self.binding(binding_id)
            if task_id is not None and self.task(task_id)['supervisor_id'] != binding_id:
                raise StoreError('memory task belongs to another supervisor')
            if supersedes:
                old = self.conn.execute('SELECT * FROM memory WHERE id=?', (supersedes,)).fetchone()
                if not old or old['supervisor_id'] != binding_id or old['task_id'] != task_id:
                    raise StoreError('superseded memory must exist in the same exact scope')
            self.conn.execute('INSERT INTO memory VALUES(?,?,?,?,?,?,?,?,?)',
                              (memory_id, binding_id, task_id, kind, content, source, json.dumps(evidence), time.time(), supersedes))
            self.audit('memory-add', memory_id, {'supervisor_id': binding_id, 'task_id': task_id, 'supersedes': supersedes}, data.get('actor', 'operator'))
        return {'id': memory_id, 'supersedes': supersedes}

    def memory(self, data):
        binding_id = text(data.get('supervisor_id'), 'supervisor_id')
        self.binding(binding_id)
        task_id = data.get('task_id')
        query = 'SELECT m.* FROM memory m WHERE m.supervisor_id=? AND m.task_id IS ?'
        if not data.get('include_history', False):
            query += ' AND NOT EXISTS(SELECT 1 FROM memory n WHERE n.supersedes=m.id)'
        rows = self.conn.execute(query + ' ORDER BY created_at,id', (binding_id, task_id)).fetchall()
        return [dict(row) | {'evidence': json.loads(row['evidence'])} for row in rows]

    # ---- observation records ----

    def session(self, session_id, runtime=None):
        if runtime is not None:
            row = self.conn.execute('SELECT * FROM sessions WHERE runtime=? AND session_id=?', (runtime, session_id)).fetchone()
        else:
            row = self.conn.execute('SELECT * FROM sessions WHERE session_id=? ORDER BY observed_at DESC LIMIT 1', (session_id,)).fetchone()
        if row is None:
            return None
        snapshot = json.loads(row['snapshot']) | {'session_id': session_id, 'runtime': row['runtime'],
                                                  'observed_at': row['observed_at'], 'stale_since': row['stale_since']}
        snapshot['state'] = session_state(snapshot)
        return snapshot

    def trigger(self, task_id, kind, data):
        """One pending trigger per kind and content; a trigger is pending until an execution carries it."""
        encoded = json.dumps(data, sort_keys=True, allow_nan=False)
        if self.conn.execute('SELECT 1 FROM triggers WHERE task_id=? AND kind=? AND data=? AND execution_id IS NULL', (task_id, kind, encoded)).fetchone():
            return False
        self.conn.execute('INSERT INTO triggers(task_id,kind,data,at) VALUES(?,?,?,?)', (task_id, kind, encoded, time.time()))
        return True

    def pending_triggers(self, task_id):
        rows = self.conn.execute('SELECT sequence,kind,data,at FROM triggers WHERE task_id=? AND execution_id IS NULL ORDER BY sequence', (task_id,)).fetchall()
        return [{'sequence': row['sequence'], 'kind': row['kind'], 'at': row['at'], **json.loads(row['data'])} for row in rows]

    def counters(self, task_id):
        row = self.conn.execute('SELECT * FROM counters WHERE task_id=?', (task_id,)).fetchone()
        result = dict(row)
        result['state'] = json.loads(result['state'])
        return result

    def _state(self, task_id, **changes):
        row = self.conn.execute('SELECT state FROM counters WHERE task_id=?', (task_id,)).fetchone()
        if row is None:
            return
        state = json.loads(row[0])
        for key, value in changes.items():
            if value is None:
                state.pop(key, None)
            else:
                state[key] = value
        self.conn.execute('UPDATE counters SET state=? WHERE task_id=?', (json.dumps(state), task_id))

    def delivery_add(self, client_id, session_id, kind, task_id, execution_id, body, state, latest_seconds, detail=None, now=None):
        now = time.time() if now is None else now
        self.conn.execute('INSERT OR REPLACE INTO deliveries VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                          (client_id, session_id, kind, task_id, execution_id, state, body, now, now + latest_seconds, None, None,
                           json.dumps(detail) if detail is not None else None))

    def delivery(self, client_id):
        row = self.conn.execute('SELECT * FROM deliveries WHERE client_id=?', (client_id,)).fetchone()
        return dict(row) if row else None

    # ---- spend and limits ----

    def spend(self, task):
        """Change in each cumulative counter since its baseline, over the supervisor, the targets and their workers."""
        limit = task['limits'].get('spend')
        unit = limit['unit'] if limit else 'tokens'
        binding = self.binding(task['supervisor_id'])
        bases = {row['session_id']: json.loads(row['usage']) for row in self.conn.execute('SELECT * FROM baselines WHERE task_id=?', (task['id'],))}
        total = _spend_totals(task.get('retired_spend'))
        by_session = dict(task.get('retired_by_session') or {})
        unknown = list(task.get('retired_unknown') or [])

        def add(ident, usage, unreadable):
            base = bases.get(ident)
            delta = usage_delta(usage, base)
            if (unreadable or delta is None or not valid_usage(usage)) and ident not in unknown:
                unknown.append(ident)
            if delta is None:
                return
            by_session[ident] = by_session.get(ident, 0) + delta['total']
            for key in delta:
                total[key] += delta[key]

        by_sid = binding.get('participant_runtimes', {})
        for session_id in dict.fromkeys([binding['session_id'], *task['target_ids']]):
            snapshot = self.session(session_id, runtime=by_sid.get(session_id, binding['runtime'])) or {}
            unreadable = bool(snapshot.get('stale_since')) or 'usage' in snapshot.get('unknown', [])
            add(session_id, snapshot.get('usage'), unreadable)
            for worker, record in (snapshot.get('workers') or {}).items():
                add(worker, record.get('usage'), unreadable or 'workers' in snapshot.get('unknown', []) or bool((record or {}).get('unreadable')))
        if unit == 'allowance_percent':
            for session_id in dict.fromkeys([binding['session_id'], *task['target_ids']]):
                snapshot = self.session(session_id, runtime=by_sid.get(session_id, binding['runtime'])) or {}
                if (snapshot.get('stale_since') or 'allowance' in snapshot.get('unknown', []) or not valid_allowance(snapshot.get('allowance'))) and session_id not in unknown:
                    unknown.append(session_id)
            tracker = normalize_tracker(self.counters(task['id'])['state'].get('allowance'))
            # A tracker whose base/last/carried are not each a sane number (one a buggy release wrote)
            # is unrecoverable here: reported unknown, never subtracted.
            bound = None if not tracker or not tracker['measurable'] else tracker['carried'] + tracker['last'] - tracker['base']
            if (not tracker or not tracker['measurable'] or not tracker['readable']) and not unknown:
                unknown.append('allowance')
            value = None if (not tracker or unknown or not tracker['measurable'] or not tracker['readable']) else bound
        else:
            bound = _currency_bound(total, limit['prices']) if unit == 'currency' else total['total']
            value = None if unknown else bound
        result = {'unit': unit, 'value': value, 'lower_bound': bound, 'tokens': None if unknown else total['total'], 'unknown': unknown,
                  'last_read_tokens': total['total'], 'by_session': by_session}
        if limit:
            result.update(target=limit['target'], ceiling=limit['ceiling'], cites=limit['cites'],
                          fraction=None if value is None else value / limit['ceiling'])
        return result

    def limits_reached(self, task, now=None):
        """Operator limits the records show as reached: deadline, count, spend ceiling."""
        now = time.time() if now is None else now
        limits = task['limits']
        reached = []
        if limits.get('deadline_at') and now >= limits['deadline_at']['value']:
            reached.append({'limit': 'deadline', 'value': limits['deadline_at']['value'], 'cites': limits['deadline_at']['cites']})
        # An assessment counts when it has ended: the last one allowed is not cut off while it runs.
        checks = self.conn.execute(f"SELECT count(*) FROM executions WHERE task_id=? AND status NOT IN ({','.join('?' * len(OPEN_EXECUTIONS))})",
                                   (task['id'], *OPEN_EXECUTIONS)).fetchone()[0]
        if limits.get('max_checks') and checks >= limits['max_checks']['value']:
            reached.append({'limit': 'count', 'value': limits['max_checks']['value'], 'measured': checks, 'cites': limits['max_checks']['cites']})
        spend = self.spend(task)
        if limits.get('spend') and spend['lower_bound'] is not None and spend['lower_bound'] >= limits['spend']['ceiling']:
            reached.append({'limit': 'spend', 'value': limits['spend']['ceiling'], 'measured': spend['lower_bound'],
                            'at_least': bool(spend['unknown']), 'unit': spend['unit'], 'cites': limits['spend']['cites']})
        return reached

    # ---- parks ----

    def _park_checked(self, park, task, problems):
        authority, _ = modules()
        if not isinstance(park, dict):
            problems.append('outcome blocked is a park: give a park object with reason, questions, completed and cites')
            return None
        reason = park.get('reason')
        if reason not in authority.PARK_REASONS:
            problems.append(f'{reason!r} is not a reason to park ({", ".join(authority.PARK_REASONS)}): decide, proceed, '
                            'and record the decision with its undo')
            return None
        request = {'questions': []}
        try:
            questions = park.get('questions')
            if not isinstance(questions, list) or not questions:
                raise StoreError('park.questions must list at least one question')
            for question in questions:
                object_value(question, 'park.questions entry')
                options = strings(question.get('options'), 'park.questions.options')
                if len(options) < 2:
                    raise StoreError('each question offers at least two options')
                request['questions'].append({'matter': text(question.get('matter'), 'park.questions.matter'), 'options': options,
                                             'recommendation': text(question.get('recommendation'), 'park.questions.recommendation')})
            request['completed'] = text(park.get('completed'), 'park.completed')
            request['cites'] = authority.cites(park.get('cites'), 'park.cites', self.registered, required=reason == 'operator-restriction')
            if reason == 'ask-first':
                if park.get('item') not in task['ask_first']:
                    raise StoreError('park.item must name the ask-first entry the action falls under: ' + '; '.join(task['ask_first']))
                request['item'] = park['item']
        except StoreError as error:
            problems.append(str(error))
            return None
        counts = self.counters(task['id'])
        shown = {
            'limit-reached': lambda: bool(self.limits_reached(task)),
            'closure-bounds': lambda: counts['no_closure'] >= 2 or counts['step_reviews'] >= 1 and counts['step_closures'] >= task['limits']['step_bound'],
            'delivery-unresolved': lambda: counts['abandoned'] >= 2 or self.conn.execute(
                "SELECT 1 FROM deliveries WHERE task_id=? AND state='unresolved'", (task['id'],)).fetchone() is not None,
        }
        if reason in shown and not shown[reason]():
            problems.append(f'the records do not show {reason}: Python measures this reason itself and it is not true now')
            return None
        return {'reason': reason, 'request': request}

    def _park_insert(self, task, park, execution_id, actor, blocked=False):
        """Record the park and stop the clock in the caller's transaction."""
        authority, _ = modules()
        now = time.time()
        state = self.counters(task['id'])['state']
        previous = self.conn.execute('SELECT * FROM parks WHERE id=?', (state.get('reactivated_park'),)).fetchone() if state.get('reactivated_park') else None
        matters = lambda request: [question['matter'] for question in request['questions']]
        repeated = bool(previous) and previous['reason'] == park['reason'] and matters(json.loads(previous['request'])) == matters(park['request'])
        # Whoever wrote the request, a supervisor or a convergence review, the second reading comes before the park takes effect.
        challenged = park['reason'] in authority.CHALLENGED and not repeated
        park_id = str(uuid.uuid4())
        op_ch = task.get('operator_channel') or {}
        is_dashboard = op_ch.get('kind') == 'dashboard' or task.get('operator_session_id') == 'dashboard'
        question_id = previous['question_id'] if (repeated and not is_dashboard) else None
        self.conn.execute('INSERT INTO parks VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (park_id, task['id'], execution_id, park['reason'], json.dumps(park['request']),
                           'challenging' if challenged else 'parked', previous['positions'] if repeated else '[]',
                           question_id, now, None if challenged else now))
        if not blocked:
            self._fence(task['id'])
            self.conn.execute("UPDATE tasks SET status='blocked',revision=revision+1,generation=generation+1,updated_at=? WHERE id=?", (now, task['id']))
        self._state(task['id'], reactivated_park=None, limit_grace=None)
        self.audit('park', park_id, {'task_id': task['id'], 'reason': park['reason'], 'repeated': repeated, 'challenged': challenged}, actor)
        return park_id

    def park(self, task_id, reason, questions, completed, actor='scheduler', execution_id=None):
        """A park Python decides from its own measurements."""
        task = self.task(task_id)
        if task['status'] != 'active':
            return None
        return self._park_insert(task, {'reason': reason, 'request': {'questions': questions, 'completed': completed, 'cites': []}}, execution_id, actor)

    def reactivate(self, task_id, reference, staged):
        """An operator message makes a parked task active again, for one assessment that receives it. Called
        from inside a `with self.transaction() as staged:` block; the caller's transaction commits the claim."""
        task = self.task(task_id)
        park = self.conn.execute("SELECT id FROM parks WHERE task_id=? AND status IN ('challenging','parked') ORDER BY created_at DESC", (task_id,)).fetchone()
        self.conn.execute("UPDATE parks SET status='reactivated' WHERE task_id=? AND status IN ('challenging','parked')", (task_id,))
        self.conn.execute("UPDATE tasks SET status='active',revision=revision+1,updated_at=? WHERE id=? AND status='blocked'", (time.time(), task_id))
        self._state(task_id, reactivated_park=park['id'] if park else None, limit_grace=True, reactivation_results=0)
        self.audit('task-reactivate', task_id, {'operator_message': reference, 'park': park['id'] if park else None}, 'scheduler')
        if task['status'] == 'blocked':
            self._stage_claim(staged, task_id, task)

    def operator_spoke(self, task_id):
        self.conn.execute('UPDATE counters SET no_closure=0,step_closures=0,step_reviews=0,rejections=0 WHERE task_id=?', (task_id,))

    def _insert_dashboard_message(self, body, now):
        msg_id = str(uuid.uuid4())
        ref = 'op-' + hashlib.sha256(('dashboard:' + msg_id).encode()).hexdigest()[:10]
        self.conn.execute(
            'INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)',
            ('dashboard', msg_id, None, None, now, 'operator', ref, body, now),
        )
        self.conn.execute(
            'INSERT INTO observations(at,session_id,kind,data) VALUES(?,?,?,?)',
            (now, 'dashboard', 'message', json.dumps({'id': msg_id, 'origin': 'operator', 'rule': 'dashboard', 'ref': ref}, allow_nan=False)),
        )
        return {'id': msg_id, 'ref': ref, 'session_id': 'dashboard', 'at': now, 'origin': 'operator', 'text': body}

    def record_dashboard_mandate_message(self, body):
        """Record an authenticated dashboard-submitted operator mandate in the task registry."""
        self.current()
        if self.schema_version < 3:
            raise StoreError('this state root uses schema 2 and does not support dashboard operator channels: use a new state root (--state-dir)')
        body = text(body, 'body')
        now = time.time()
        with self.transaction():
            entry = self._insert_dashboard_message(body, now)
            self.audit('dashboard-mandate', entry['ref'], {'session_id': 'dashboard', 'ref': entry['ref']}, 'dashboard')
            return entry

    def record_dashboard_operator_reply(self, task_id, park_id, body):
        """Record an authenticated browser park reply as an operator message and reactivate the task."""
        self.current()
        if self.schema_version < 3:
            raise StoreError('this state root uses schema 2 and does not support dashboard operator channels: use a new state root (--state-dir)')
        task_id = text(task_id, 'task_id')
        park_id = text(park_id, 'park_id')
        body = text(body, 'body')
        now = time.time()
        result = None
        try:
            with self.transaction() as staged:
                task = self.task(task_id)
                if task.get('contract') not in CURRENT_CONTRACTS:
                    raise StoreError(LEGACY)
                binding = self.binding(task['supervisor_id'])
                if binding['status'] != 'active':
                    raise StoreError('cannot reply to park on detached binding')
                if task['status'] != 'blocked':
                    raise StoreError(f'task {task_id} is {task["status"]}, not blocked on a park')
                op_ch = task.get('operator_channel') or {}
                if op_ch.get('kind') != 'dashboard' and task.get('operator_session_id') != 'dashboard':
                    raise StoreError(f'task {task_id} does not use a dashboard operator channel')
                park = self.conn.execute(
                    'SELECT * FROM parks WHERE id=? AND task_id=?',
                    (park_id, task_id),
                ).fetchone()
                if park is None:
                    raise StoreError(f'park {park_id} is not an open park of task {task_id}')
                if park['status'] == 'challenging':
                    raise StoreError(f'park {park_id} is undergoing challenge review; wait until it is parked')
                if park['status'] != 'parked':
                    raise StoreError(f'park {park_id} is not an open park of task {task_id} (status: {park["status"]})')
                entry = self._insert_dashboard_message(body, now)
                self.operator_spoke(task_id)
                self.reactivate(task_id, entry['ref'], staged=staged)
                self.trigger(task_id, 'operator-message', {'session_id': 'dashboard', 'ref': entry['ref'], 'source': 'dashboard', 'park_id': park_id})
                self.audit('dashboard-park-reply', park_id, {'task_id': task_id, 'ref': entry['ref']}, 'dashboard')
                result = {'task_id': task_id, 'park_id': park_id, 'ref': entry['ref'], 'status': 'active', 'session_id': 'dashboard'}
        except StateCommittedError as committed:
            # The dashboard launch relies on this same attribute: a committed reply/reactivation whose
            # ledger bookkeeping failed still has a result -- never a second, fallible read to recover one.
            committed.result = result
            raise
        return result

    # ---- assessment results ----

    def _marks(self, task_id, marks, problems, required=True):
        """Item marks of a result: {id: (status, evidence)}; every item is required in an assessment result."""
        items = {row['id']: dict(row) for row in self.conn.execute("SELECT * FROM items WHERE task_id=? AND status!='dropped'", (task_id,))}
        found = {}
        if marks is None and not required:
            return found
        if not isinstance(marks, list):
            problems.append('items must mark every acceptance item open or closed: ' + ', '.join(sorted(items)))
            return found
        for mark in marks:
            if not isinstance(mark, dict) or mark.get('id') not in items or mark.get('status') not in ('open', 'closed'):
                problems.append('each items entry needs an id of this task and status open or closed')
                continue
            evidence = mark.get('evidence', [])
            if mark['status'] == 'closed' and (not isinstance(evidence, list) or not evidence or any(not isinstance(x, str) or not x.strip() for x in evidence)):
                problems.append(f"item {mark['id']} is closed without evidence")
                continue
            found[mark['id']] = (mark['status'], evidence if mark['status'] == 'closed' else [])
        missing = sorted(set(items) - set(found))
        if required and missing:
            problems.append('items missing from the result: ' + ', '.join(missing))
        return found

    def _close_items(self, task_id, marks, execution_id):
        """Apply item marks; return how many closures are new. A closure counts once."""
        now = time.time()
        new = 0
        for ident, (status, evidence) in marks.items():
            if status == 'closed':
                self.conn.execute("UPDATE items SET status='closed',evidence=?,closed_at=? WHERE task_id=? AND id=?", (json.dumps(evidence), now, task_id, ident))
                new += self.conn.execute('INSERT OR IGNORE INTO closures VALUES(?,?,?,?,?)', (task_id, 'item', ident, execution_id, now)).rowcount
            else:
                self.conn.execute("UPDATE items SET status='open',closed_at=NULL WHERE task_id=? AND id=?", (task_id, ident))
        return new

    def _wait_checked(self, entry, targets, problems, now):
        condition = entry.get('condition')
        kind = condition.get('kind') if isinstance(condition, dict) else None
        if kind == 'operator':
            problems.append('a wait on the operator is a park: use outcome blocked with a park')
            return None
        try:
            if entry.get('session_id') not in targets:
                raise StoreError('a wait names one of the task targets')
            if kind == 'time':
                condition = {'kind': 'time', 'at': timestamp(condition.get('at'), 'wait.condition.at')}
            elif kind == 'file':
                path = text(condition.get('path'), 'wait.condition.path')
                if not Path(path).is_absolute():
                    raise StoreError('wait.condition.path must be absolute')
                condition = {'kind': 'file', 'path': path}
            elif kind == 'process':
                condition = {'kind': 'process', 'pid': number(condition.get('pid'), 'wait.condition.pid')}
            else:
                raise StoreError('a wait condition is a time, a file or a process exit that Python can observe')
            latest = timestamp(entry.get('latest_at'), 'wait.latest_at')
            if latest <= now or kind == 'time' and latest < condition['at']:
                raise StoreError('wait.latest_at must lie in the future and not before the awaited time')
        except StoreError as error:
            problems.append(str(error))
            return None
        return {'session_id': entry['session_id'], 'condition': condition, 'latest_at': latest}

    def _close_assessment(self, row, task, data):
        """Validate and apply a completion result. Every reason for refusal is reported together."""
        now = time.time()
        task_id = task['id']
        problems = []
        outcome = data['outcome']
        marks = self._marks(task_id, data.get('items'), problems)
        items = {r['id']: dict(r) for r in self.conn.execute("SELECT * FROM items WHERE task_id=? AND status!='dropped'", (task_id,))}
        after = {ident: marks.get(ident, (item['status'],))[0] for ident, item in items.items()}
        open_owners = {items[ident]['owner'] for ident, status in after.items() if status == 'open'}
        if items and not open_owners and not problems:
            problems.append('every acceptance item is closed: conclude the task with task-state complete, passing the same items, '
                            'instead of recording another assessment')
        known = {r['id']: dict(r) for r in self.conn.execute('SELECT * FROM steps WHERE task_id=?', (task_id,))}
        declared, continued, named = [], [], set()
        closing_now = data.get('steps_closed') if isinstance(data.get('steps_closed'), list) else []
        entries = data.get('steps', [])
        if not isinstance(entries, list):
            problems.append('steps must be a list')
            entries = []
        for entry in entries:
            try:
                object_value(entry, 'steps entry')
                session = identity(entry.get('session_id'), 'steps.session_id')
                if session not in task['target_ids']:
                    raise StoreError('a step belongs to one of the task targets')
                if entry.get('id') is not None:
                    step = known.get(entry['id'])
                    if not step or step['status'] != 'open' or step['session_id'] != session:
                        raise StoreError(f"step {entry['id']} is not an open step of that target")
                else:
                    artifact = text(entry.get('artifact'), 'steps.artifact')
                    if not Path(artifact).is_absolute():
                        raise StoreError('steps.artifact must be the absolute path of the file that will show the step done')
                    description = text(entry.get('description'), 'steps.description')
                    estimate = number(entry.get('estimate_seconds'), 'steps.estimate_seconds')
                    same = [step['id'] for step in known.values() if step['status'] == 'open' and step['session_id'] == session
                            and step['description'] == description and step['artifact'] == artifact and step['id'] not in closing_now]
                    if same:
                        # The open step declared again in the same words is that step: its declaration time and estimate stand.
                        continued.append(same[0])
                    else:
                        declared.append({'session_id': session, 'description': description, 'artifact': artifact, 'estimate_seconds': estimate})
                named.add(session)
            except StoreError as error:
                problems.append(str(error))
        for owner in sorted(open_owners - named - {None}):
            problems.append(f'steps must name the step target {owner} is on, the artifact that will show it done, and its estimate')
        closed_steps, kept_open = [], []
        requested = data.get('steps_closed', [])
        if not isinstance(requested, list):
            problems.append('steps_closed must be a list of step ids')
            requested = []
        for ident in requested:
            step = known.get(ident)
            if not step or step['status'] != 'open':
                problems.append(f'step {ident} is not an open step')
                continue
            try:
                modified = os.stat(step['artifact']).st_mtime
            except OSError:
                modified = None
            if modified is None:
                kept_open.append({'id': ident, 'why': 'its artifact does not exist'})
            elif modified <= step['declared_at']:
                kept_open.append({'id': ident, 'why': 'its artifact is older than the declaration'})
            else:
                closed_steps.append(ident)
        park, waits = None, []
        closing_set = json.loads(row['closing_set'] or '[]')
        if outcome == 'blocked':
            park = self._park_checked(data.get('park'), task, problems)
        else:
            closing = data.get('closing', [])
            if not isinstance(closing, list) or any(not isinstance(entry, dict) for entry in closing):
                problems.append('closing must be a list of objects')
                closing = []
            by_session = {}
            for entry in closing:
                by_session[entry.get('session_id')] = entry
                if entry.get('kind') == 'wait':
                    wait = self._wait_checked(entry, task['target_ids'], problems, now)
                    if wait:
                        waits.append(wait)
            waiting_for = {wait['session_id'] for wait in waits}
            for member in closing_set:
                session = member['session_id']
                if session not in open_owners:
                    continue
                entry = by_session.get(session) or {}
                accepted = session in waiting_for
                if entry.get('kind') == 'intervention' and member['state'] == 'idle':
                    delivery = self.delivery(entry.get('event_id')) or {}
                    accepted = (delivery.get('execution_id') == row['id'] and delivery.get('session_id') == session
                                and delivery.get('state') in ('queued', 'consumed'))
                if not accepted and not (entry.get('kind') == 'wait' and session not in waiting_for):
                    problems.append(FOUR.format(session=session, state=member['state'])
                                    + ('' if member['state'] == 'idle' else '; a message cannot reach it now, so an intervention does not close it'))
        new_item_marks = sum(1 for ident, (status, _) in marks.items() if status == 'closed'
                             and not self.conn.execute("SELECT 1 FROM closures WHERE task_id=? AND kind='item' AND ref=?", (task_id, ident)).fetchone())
        closes = new_item_marks + len(closed_steps)
        counts = self.counters(task_id)
        raises = outcome != 'blocked' and not row['working'] and not closes and not waits
        allowed = counts['state'].get('allowed_action') and any(entry.get('kind') == 'intervention' for entry in data.get('closing', []) if isinstance(entry, dict))
        # At the bound a wait is no way on: only a park or a conclusion follows two results that closed nothing.
        if outcome != 'blocked' and not row['working'] and not closes and counts['no_closure'] >= 2 and not allowed:
            problems.append('two assessments in a row closed nothing while no target was working: this one is accepted only as a park '
                            '(outcome blocked with reason closure-bounds) or the task is concluded')
        if problems:
            raise StoreError('; '.join(dict.fromkeys(problems)))
        closed_items = self._close_items(task_id, marks, row['id'])
        number_of = len(known)
        declared_ids = []
        for step in declared:
            self.conn.execute("UPDATE steps SET status='superseded' WHERE task_id=? AND session_id=? AND status='open'", (task_id, step['session_id']))
            number_of += 1
            declared_ids.append(f'S{number_of}')
            self.conn.execute('INSERT INTO steps VALUES(?,?,?,?,?,?,?,?,?,?,?)', (task_id, declared_ids[-1], step['session_id'], step['description'],
                              step['artifact'], step['estimate_seconds'], now, row['id'], 'open', None, '{}'))
        for ident in closed_steps:
            self.conn.execute("UPDATE steps SET status='closed',closed_at=? WHERE task_id=? AND id=?", (now, task_id, ident))
            self.conn.execute('INSERT OR IGNORE INTO closures VALUES(?,?,?,?,?)', (task_id, 'step', ident, row['id'], now))
        for wait in waits:
            self.conn.execute('INSERT INTO waits VALUES(?,?,?,?,?,?,?,?,?)', (str(uuid.uuid4()), task_id, wait['session_id'], row['id'],
                              json.dumps(wait['condition']), wait['latest_at'], 'pending', now, None))
        if closed_items:
            self.conn.execute('UPDATE counters SET no_closure=0,step_closures=0,step_reviews=0,rejections=0 WHERE task_id=?', (task_id,))
        elif closed_steps:
            self.conn.execute('UPDATE counters SET no_closure=0,rejections=0,step_closures=step_closures+? WHERE task_id=?', (len(closed_steps), task_id))
        elif raises:
            self.conn.execute('UPDATE counters SET no_closure=no_closure+1 WHERE task_id=?', (task_id,))
        self.conn.execute('UPDATE counters SET abandoned=0 WHERE task_id=?', (task_id,))
        results = counts['state'].get('reactivation_results')
        self._state(task_id, allowed_action=None, limit_grace=None,
                    reactivation_results=None if results is None else results + 1,
                    reactivated_park=None if closes or results else counts['state'].get('reactivated_park'))
        counts = self.counters(task_id)
        effect = {'closures': closed_items + len(closed_steps), 'steps_declared': declared_ids, 'steps_continued': continued,
                  'steps_kept_open': kept_open, 'no_closure_count': counts['no_closure'], 'step_closures': counts['step_closures']}
        if park:
            effect['park'] = park
        elif counts['step_closures'] >= task['limits']['step_bound']:
            # Steps close and no acceptance item does: a convergence review first, a park the second time.
            if counts['step_reviews'] == 0:
                self.conn.execute('UPDATE counters SET step_reviews=1,step_closures=0 WHERE task_id=?', (task_id,))
                self.review_request(task_id, 'convergence', 'step-bound')
                effect['convergence_review'] = 'step-bound'
            else:
                effect['park'] = {'reason': 'closure-bounds', 'request': {'cites': [], 'questions': [{
                    'matter': f"Steps keep closing on task {task_id} and no acceptance item closes, after a convergence review already ran.",
                    'options': ['Continue with a new instruction on what to cut', 'Stop the task'],
                    'recommendation': 'Say what to cut or which acceptance item to drop.'}],
                    'completed': f"{counts['step_closures']} more steps closed since that review; no acceptance item closed."}}
                effect['python_park'] = True
        return effect

    def review_request(self, task_id, kind, reason, park_id=None):
        """One open review per task, kind and reason; the tick launches it."""
        if self.conn.execute("SELECT 1 FROM reviews WHERE task_id=? AND kind=? AND reason=? AND IFNULL(park_id,'')=IFNULL(?,'') AND status IN ('requested','running')",
                             (task_id, kind, reason, park_id)).fetchone():
            return None
        review_id = str(uuid.uuid4())
        self.conn.execute('INSERT INTO reviews VALUES(?,?,?,?,?,?,?,?,?,?,?)', (review_id, task_id, kind, park_id, reason, 'requested', None, time.time(), None, None, None))
        if kind == 'convergence':
            gens = dict(self.counters(task_id)['state'].get('review_generations') or {})
            gens[review_id] = self.task(task_id)['generation']
            self._state(task_id, review_generations=gens)
        return review_id

    def execution_result(self, data):
        execution_id = text(data.get('id'), 'id')
        generation = number(data.get('generation'), 'generation')
        outcome = data.get('outcome')
        if outcome not in ('completed', 'failed', 'blocked'):
            raise StoreError('invalid execution outcome')
        result = {'outcome': outcome, 'evidence': strings(data.get('evidence', []), 'evidence'),
                  'remaining': strings(data.get('remaining', []), 'remaining'), 'summary': text(data.get('summary'), 'summary')}
        if outcome == 'completed' and not result['evidence']:
            raise StoreError('completed execution requires evidence')
        with self.transaction():
            row = self.conn.execute('SELECT * FROM executions WHERE id=?', (execution_id,)).fetchone()
            if row is None:
                raise StoreError('unknown execution')
            task = self.task(row['task_id'])
            binding = self.binding(row['supervisor_id'])
            if row['generation'] != generation or task['generation'] != generation or binding['generation'] != row['binding_generation'] or binding['status'] != 'active' or task['status'] != 'active':
                raise StoreError('stale execution fence')
            if row['status'] not in ('running', 'delivered', 'unhealthy'):
                raise StoreError('execution is not running or delivered')
            effect = {}
            if task.get('contract') in CURRENT_CONTRACTS:
                if task['mode'] == 'completion':
                    effect = self._close_assessment(row, task, data)
                elif outcome == 'blocked':
                    problems = []
                    effect = {'park': self._park_checked(data.get('park'), task, problems)}
                    if problems:
                        raise StoreError('; '.join(problems))
                self.conn.execute('UPDATE counters SET abandoned=0 WHERE task_id=?', (task['id'],))
                self._state(task['id'], limit_grace=None)
            self.conn.execute('UPDATE executions SET status=?,finished_at=?,result=? WHERE id=?',
                              (outcome, time.time(), json.dumps(result), execution_id))
            park = effect.pop('park', None)
            python = effect.pop('python_park', False)
            changed = False
            if park:
                effect['park_id'] = self._park_insert(task, park, execution_id, 'scheduler' if python else data.get('actor', 'supervisor'))
                changed = True
            self.audit('execution-result', execution_id, result | effect, data.get('actor', 'supervisor'))
        return {'id': execution_id, **result, **effect, 'task_state_changed': changed}

    # ---- status ----

    def measured(self, task_id):
        """What Python recorded about a task, readable without any session's history."""
        task = self.task(task_id)
        binding = self.binding(task['supervisor_id'])
        sessions = {}
        by_sid = binding.get('participant_runtimes', {})
        session_list = [binding['session_id'], *task['target_ids']]
        op_ch = task.get('operator_channel') or {}
        if op_ch.get('kind') != 'dashboard' and task.get('operator_session_id') != 'dashboard':
            session_list.append(task['operator_session_id'])
        op_rt = op_ch.get('runtime')
        for session_id in dict.fromkeys(session_list):
            rt = by_sid.get(session_id, op_rt if session_id == task.get('operator_session_id') and op_rt else binding['runtime'])
            snapshot = self.session(session_id, runtime=rt)
            sessions[session_id] = None if snapshot is None else {key: snapshot.get(key) for key in (
                'state', 'status', 'flags', 'running_turn', 'last_turn', 'queue', 'unknown', 'observed_at', 'stale_since')}
        rows = lambda query, *args: [dict(row) for row in self.conn.execute(query, args)]
        counts = self.counters(task_id)
        parks = rows('SELECT id,reason,status,request,positions,question_id,created_at,effective_at FROM parks WHERE task_id=? ORDER BY created_at', task_id)
        for park in parks:
            park['request'], park['positions'] = json.loads(park['request']), json.loads(park['positions'])
        decisions = [dict(row) for row in self.conn.execute("SELECT id,content,source,created_at FROM memory m WHERE task_id=? AND kind='decision' AND NOT EXISTS(SELECT 1 FROM memory n WHERE n.supersedes=m.id) ORDER BY created_at", (task_id,))]
        items = rows('SELECT id,owner,text,status,evidence,closed_at FROM items WHERE task_id=? ORDER BY id', task_id)
        waits = rows("SELECT id,session_id,condition,latest_at,status FROM waits WHERE task_id=? AND status='pending' ORDER BY created_at", task_id)
        reviews = rows('SELECT id,kind,reason,status,started_at,finished_at,verdict,tokens FROM reviews WHERE task_id=? ORDER BY started_at', task_id)
        for row, key in [(row, 'evidence') for row in items] + [(row, 'condition') for row in waits] + [(row, 'verdict') for row in reviews]:
            row[key] = json.loads(row[key]) if row[key] else None
        interrupts = [json.loads(row['data']) | {'session_id': row['session_id'], 'at': row['at']}
                      for row in self.conn.execute("SELECT * FROM observations WHERE kind='interrupt' ORDER BY sequence")]
        interrupts = [entry for entry in interrupts if entry.get('task_id') == task_id]
        # A limit stops admission; where the runtime could not interrupt a running turn, that turn continues and status says so.
        continuing = [entry for entry in interrupts if entry['status'] in ('continues', 'requested') and entry.get('turn_id') is not None
                      and ((sessions.get(entry['session_id']) or {}).get('running_turn') or {}).get('id') == entry['turn_id']]
        return {
            'items': items,
            'steps': rows('SELECT id,session_id,description,artifact,estimate_seconds,declared_at,status,closed_at FROM steps WHERE task_id=? ORDER BY declared_at,id', task_id),
            'counts': {key: counts[key] for key in ('no_closure', 'step_closures', 'step_reviews', 'rejections', 'abandoned')},
            'sessions': sessions,
            'deliveries': rows('SELECT client_id,session_id,kind,state,sent_at,latest_at,consumed_at,turn_id,execution_id FROM deliveries WHERE task_id=? ORDER BY sent_at', task_id),
            'spend': self.spend(task),
            'limits_reached': self.limits_reached(task),
            'interrupts': interrupts,
            'turns_continuing': continuing,
            'parks': parks,
            'open_questions': [park for park in parks if park['status'] in ('challenging', 'parked')],
            'triggers': self.pending_triggers(task_id),
            'waits': waits,
            'reviews': reviews,
            'decisions': decisions,
            'ledger': self.ledger_path,
        }

    def status(self, task_id=None):
        if task_id is not None:
            task = self.task(task_id)
            if task.get('contract') in CURRENT_CONTRACTS:
                return task | {'measured': self.measured(task_id)}
            return task | {'legacy_contract': True, 'remedy': LEGACY}
        tick = self.conn.execute("SELECT details FROM audit WHERE action='tick' AND actor='scheduler' ORDER BY sequence DESC LIMIT 1").fetchone()
        last_tick = json.loads(tick['details'])['at'] if tick else None
        age = max(0, time.time() - last_tick) if last_tick is not None else None
        activation = self.conn.execute("SELECT max(updated_at) FROM bindings WHERE status='active'").fetchone()[0]
        active = activation is not None
        scheduler_state = 'dormant' if not active else ('active' if age is not None and age <= 180 else 'overdue')
        if active and last_tick is None and max(0, time.time() - activation) <= 180:
            scheduler_state = 'waiting-first-tick'
        tasks = [self.task(row[0]) for row in self.conn.execute('SELECT id FROM tasks ORDER BY id')]
        for task in tasks:
            if task.get('contract') not in CURRENT_CONTRACTS:
                task.update(legacy_contract=True, remedy=LEGACY)
        return {'schema_version': self.schema_version,
                'bindings': [self.binding(row[0]) for row in self.conn.execute('SELECT id FROM bindings ORDER BY id')],
                'tasks': tasks,
                'executions': [dict(row) for row in self.conn.execute('SELECT * FROM executions ORDER BY scheduled_at,id')],
                'outbox': [dict(row) for row in self.conn.execute('SELECT * FROM outbox ORDER BY created_at,id')],
                'health': {'scheduler': {'state': scheduler_state, 'last_tick_at': last_tick, 'age_seconds': age, 'grace_seconds': 180},
                           'attention': [dict(row) for row in self.conn.execute("SELECT id,task_id,status,result FROM executions WHERE status IN ('unhealthy','uncertain','not-delivered') OR (status='pending' AND json_extract(result,'$.dispatch_wait_overdue')=1)")]}}
