"""Codex rollout and prompt-history reader (reader interface in reader.py).

Reading messages, turns, files, commands and compactions from rollout files is new code: the
Codex supervision transport reads live messages through the app-server, not from the rollout
(design contract, section 2). An uncompressed, already-seen rollout is resumed from its own byte
offset — the one carried in `cursor['raw_offset']` — reading and parsing only what was appended
since the last call; a hook's own one-second budget depends on this for a large, live rollout
(measured: 4.6s per `Stop` re-reading a 168 MB file in full). A file seen for the first time, or
a compressed `.jsonl.zst` one (decompressed into memory through the `zstd` program; immutable
once written, so never resumed), is still read whole.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import time
import subprocess

from . import checkpoint, paths
from .reader import ReaderError, ScanResult, Message, Turn, Compaction, PromptEntry, session_file


CLIENT = 'codex'
CHECKPOINT_CURSOR_VERSION = 1
# The TUI writes a complete prompt history; `exec` and app-server clients write none at all.
# That makes Codex a "complete history" client under the origin rule's rule 4: an unmatched
# message on any front end is `unknown`, never promoted by rule 5's post-activation fallback.
COMPLETE_HISTORY = True
TEXT_KINDS = ('input_text', 'output_text', 'text')
TOOL_CALL_TYPES = ('custom_tool_call', 'function_call', 'local_shell_call')
# This installation's tool surface wraps every shell command inside a JS `exec` call
# (`tools.exec_command({cmd:"...", ...})`); a `cmd` string is the closest deterministic text to
# "the command it ran" available without executing the JS. `files` comes from a different,
# structured source: an `event_msg`/`item_completed` record whose `item.type` is `"FileChange"`
# names every path it touched as the keys of its own `item.changes` object (gap D), independent
# of any shell command text.
# Only the deterministic PREFIX ("cmd", then ":", then the opening quote) is a regex: finding
# where a quoted value *starts* has no backreference and no repeated two-way alternation, so it
# cannot itself backtrack catastrophically. The quoted VALUE itself is read by `_quoted_value_at`
# below, a plain linear scan, never a regex -- replacing the single capturing group this used to
# have, `((?:\\.|(?!\1).)*)`. That group's own alternation (an escaped-pair branch competing with
# a negative-lookahead-guarded single char, both able to match the very same position) is a
# textbook catastrophic-backtracking shape, and it is not theoretical: task item 1's own
# real-data investigation found ONE real `exec` call's `input` (5,440 characters, no adversarial
# intent, just many quote characters inside it) that alone cost this regex 26.2 of the 28.6
# seconds a real, unbounded read of one real rollout took -- not reading, not JSON-parsing
# (0.8s for the whole file's ~52,000 records), not decompression (0.35s), not a store write or
# the search index (never reached). A deadline check, however fine-grained, cannot help here:
# Python's own `re` engine cannot be interrupted mid-match, so a single call into the old regex
# could already outlast a hook's whole one-second budget on legitimate content before the loop
# that calls it ever gets to check anything again.
EXEC_CMD_PREFIX = re.compile(r'cmd\s*:\s*(["\'])')


def _quoted_value_at(text, start, quote):
    """The exact span of a `quote`-delimited string literal whose content begins at `start`
    (just after the opening quote) -- linear in `len(text)`, the same semantics the old regex's
    capturing group had (`\\\\.` is always two characters wide and never itself closes the
    string) with none of its backtracking. `None` when `text` ends before an unescaped `quote`
    closes it."""
    index, length = start, len(text)
    while index < length:
        char = text[index]
        if char == '\\':
            index += 2
            continue
        if char == quote:
            return text[start:index]
        index += 1
    return None


def _commands_in(call):
    name = call.get('name')
    if name == 'exec':
        text = call.get('input')
        if not isinstance(text, str):
            return []
        found = []
        position = 0
        while True:
            prefix = EXEC_CMD_PREFIX.search(text, position)
            if prefix is None:
                break
            quote = prefix.group(1)
            value = _quoted_value_at(text, prefix.end(), quote)
            if value is None:
                # No unescaped closing quote before the string ends: never matched by the old
                # regex either (it required the same closing `\1`), so this `cmd:` mention is
                # not a real one -- try again strictly after this prefix, not inside it.
                position = prefix.end()
                continue
            found.append(value.encode().decode('unicode_escape'))
            position = prefix.end() + len(value) + 1
        return found
    command = call.get('command') or call.get('arguments')
    if isinstance(command, list) and all(isinstance(part, str) for part in command):
        return [' '.join(command)]
    if isinstance(command, str):
        try:
            parsed = json.loads(command)
            value = parsed.get('command') if isinstance(parsed, dict) else None
            if isinstance(value, list):
                return [' '.join(str(part) for part in value)]
            if isinstance(value, str):
                return [value]
        except ValueError:
            pass
    return []


def _load_session_scan():
    source = Path(__file__).resolve().parents[1] / 'session_scan.py'
    spec = importlib.util.spec_from_file_location('pa2s_session_scan', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_scan = _load_session_scan()


def _thread_id_from_name(name):
    stem = name[:-len('.jsonl.zst')] if name.endswith('.jsonl.zst') else name[:-len('.jsonl')]
    return stem[-36:]


def _first_line(path):
    """The first line only, without decompressing the rest of a `.zst` rollout."""
    if path.name.endswith('.zst'):
        proc = subprocess.Popen(['zstd', '-dc', '--', str(path)], stdout=subprocess.PIPE)
        try:
            line = proc.stdout.readline()
        finally:
            proc.stdout.close()
            proc.terminate()
            proc.wait(timeout=5)
        return line
    with open(path, 'rb') as handle:
        return handle.readline()


def _session_id_and_worker(path):
    """(session_id, is_worker) from the first line only, one `zstd` spawn per file.

    Real evidence (not the probe's own wording, which this corrects): every segment of a
    resumed, paginated rollout — `rollout-<time>-<id>.jsonl` then one or more
    `rollout-<time>-<id>_<segment>.jsonl` — carries the *same*, constant
    `session_meta.payload.id`/`session_id` throughout, equal to the very first segment's own id;
    only `history_base.thread_id` (the segment immediately before this one) varies per file, and
    naming that session is not needed for session identity. So every segment of one chain
    already reports the one correct, constant session id on its own, with no chain to walk: gap
    C ("one session, no record twice, in every order of these events") holds for free. `is_worker`
    is true when a worker/subagent's own id differs from the root session id it names (a
    worker/subagent rollout `discover_session_files` never yields).
    """
    try:
        record = json.loads(_first_line(path))
    except (ValueError, OSError, subprocess.SubprocessError):
        return None, False
    if not isinstance(record, dict) or record.get('type') != 'session_meta':
        return None, False
    payload = record.get('payload') or {}
    own_id, parent_id = payload.get('id'), payload.get('session_id')
    is_worker = bool(own_id and parent_id and own_id != parent_id)
    return (own_id or parent_id), is_worker


_DISCOVERY_CACHE_NAME = 'codex-discovery-cache.json'


def _discovery_cache_path(env):
    return paths.store_root(env) / _DISCOVERY_CACHE_NAME


def _load_discovery_cache(env):
    try:
        with open(_discovery_cache_path(env), 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_discovery_cache(env, cache):
    try:
        path = paths.ensure_private_dir(paths.store_root(env)) / _DISCOVERY_CACHE_NAME
        tmp = path.with_suffix('.tmp')
        with open(tmp, 'w', encoding='utf-8') as handle:
            json.dump(cache, handle)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        pass  # a cache is an optimization only; losing it costs speed, never correctness.


def discover_session_files(env=None, deadline=None, handle=None):
    """`deadline`, a `time.monotonic()` value, bounds discovery itself: the first-line check
    below spawns `zstd` per compressed file, which a budgeted caller (the startup slice) must be
    able to cut short before it, not only between the entries this generator yields. `handle` is
    accepted for interface parity with OpenCode's reader (task item 9) but never used: Codex
    keeps one physical rollout file per session, never one shared store to hold a connection
    open against.

    `_session_id_and_worker`'s result for an unchanged file (same inode/mtime/size) is cached
    across calls, under the store root, never the client's own store: a no-op re-import
    otherwise still spawns `zstd` once per compressed rollout just to resolve an identity that
    cannot have changed (measured: tens of seconds across hundreds of files). The cache is an
    accelerator only — a stale or unreadable cache file is silently rebuilt, never trusted over
    the file's own current stat.
    """
    env = os.environ if env is None else env
    root = paths.codex_home(env) / 'sessions'
    if not root.is_dir():
        return
    cache = _load_discovery_cache(env)
    cache_dirty = False
    try:
        for day_dir in sorted(root.glob('*/*/*')):
            if deadline is not None and time.monotonic() > deadline:
                return
            if not day_dir.is_dir():
                continue
            names = sorted(entry.name for entry in day_dir.iterdir()
                           if entry.name.startswith('rollout-') and (entry.name.endswith('.jsonl') or entry.name.endswith('.jsonl.zst')))
            for name in names:
                if deadline is not None and time.monotonic() > deadline:
                    return
                path = day_dir / name
                name_id = _thread_id_from_name(name)
                try:
                    info = path.stat()
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                        yield session_file(path, CLIENT, name_id, unreadable='ownership/type refused')
                        continue
                except OSError as error:
                    yield session_file(path, CLIENT, name_id, unreadable=str(error))
                    continue
                key = str(path)
                stamp = [info.st_mtime_ns, info.st_size]
                cached = cache.get(key)
                if isinstance(cached, list) and len(cached) == 4 and cached[0] == stamp[0] and cached[1] == stamp[1]:
                    session_id, is_worker = cached[2], cached[3]
                else:
                    session_id, is_worker = _session_id_and_worker(path)
                    cache[key] = [stamp[0], stamp[1], session_id, is_worker]
                    cache_dirty = True
                if is_worker:
                    continue
                yield session_file(path, CLIENT, session_id or name_id)
    finally:
        if cache_dirty:
            _save_discovery_cache(env, cache)


def _read_bytes(path):
    path = Path(path)
    try:
        info = path.lstat()
        if not stat.S_ISREG(path.stat().st_mode) or info.st_uid != os.getuid():
            raise ReaderError('Codex rollout ownership/type refused: ' + str(path))
    except OSError as error:
        raise ReaderError('Codex rollout unreadable: ' + str(path) + ': ' + str(error)) from error
    if path.name.endswith('.zst'):
        try:
            result = subprocess.run(['zstd', '-dc', '--', str(path)], capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError) as error:
            raise ReaderError('zstd decompression failed for ' + str(path) + ': ' + str(error)) from error
        return result.stdout
    try:
        return path.read_bytes()
    except OSError as error:
        # A file the user cannot read (checked here, not only at discovery time, which only
        # catches ownership/type, not a permission bit) is a finding, never a crash of the whole
        # import run (design contract, "Nothing skipped silently").
        raise ReaderError('Codex rollout unreadable: ' + str(path) + ': ' + str(error)) from error


def _text_of(content):
    if not isinstance(content, list):
        return ''
    return '\n'.join(block.get('text', '') for block in content
                     if isinstance(block, dict) and block.get('type') in TEXT_KINDS and isinstance(block.get('text'), str))


def _content_item_kinds(payload):
    """What the client marks a `response_item` message's content as (design contract, "What the
    client marks"). Native evidence: this lives under `payload.internal_chat_message_metadata_
    passthrough.content_item_kinds`, not directly on `payload` — reading it from the wrong place
    left every injected class (an AGENTS.md/instructions dump, a Stop-hook continuation, a skill
    body) `unknown` instead of `client` (native defect D10)."""
    meta = payload.get('internal_chat_message_metadata_passthrough')
    kinds = meta.get('content_item_kinds') if isinstance(meta, dict) else None
    return kinds if isinstance(kinds, list) else None


# Top-level `"type"` values actually observed on this machine's real rollouts (FINDINGS.txt and
# direct inspection), beside the ones this reader acts on (`session_meta`, `event_msg`,
# `response_item`, `compacted`): recognised, deliberately not acted on, never "unfamiliar".
_OTHER_KNOWN_KINDS = ('token_usage_record', 'turn_context', 'world_state', 'inter_agent_communication_metadata')


def _new_lines(path, cursor):
    """The lines to parse this call, and the new cursor fields describing how far they reach.

    Returns `(lines, fresh, base_offset, skip_lines)`. `fresh` is True when this is a first
    read: every piece of per-session state the caller carries across calls (`meta`, the one
    still-open turn, the compaction/token-size trackers) starts over. `False` resumes either
    from `cursor['raw_offset']` (an uncompressed rollout, reading and parsing only what the file
    gained since then; `base_offset` is that same offset, 0 when fresh) or, for a compressed
    `.jsonl.zst` rollout, from `cursor['zst_line_index']`.

    A `.zst` rollout is immutable and cannot be resumed by byte offset at all -- there is no
    seek table into compressed data, so `lines` here is always the WHOLE file's own decompress,
    every call. Without `skip_lines`, that forced every call to re-parse and rebuild a
    `Message`/`Turn` for every record from line 1 again, so a budget that ran out before the end
    made no net progress call after call -- stuck at the same count forever (task item 1's own
    finding; the real culprit that first made this look unfixable, a catastrophic-backtracking
    regex in `_commands_in`, is fixed separately above). `skip_lines` is the index this call
    must walk past WITHOUT `json.loads`-ing or building anything from it (the caller's own loop
    does this almost for free, no regex, no object construction): real forward progress on a
    compressed rollout is only ever "read fewer of the already-seen lines each time", never "read
    none of them".
    """
    compressed = path.name.endswith('.zst')
    if compressed:
        data = _read_bytes(path)
        end = data.rfind(b'\n')
        lines = data[:end].split(b'\n') if end >= 0 else []
        resumed = cursor.get('raw_path') == str(path) and isinstance(cursor.get('zst_line_index'), int)
        return lines, not resumed, 0, (cursor['zst_line_index'] if resumed else 0)
    resumable = (cursor.get('raw_path') == str(path)
                and isinstance(cursor.get('raw_offset'), int) and cursor['raw_offset'] >= 0)
    if not resumable:
        data = _read_bytes(path)
        end = data.rfind(b'\n')
        lines = data[:end].split(b'\n') if end >= 0 else []
        return lines, True, 0, 0
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ReaderError('Codex rollout ownership/type refused: ' + str(path))
        with open(path, 'rb') as handle:
            handle.seek(cursor['raw_offset'])
            tail = handle.read()
    except OSError as error:
        raise ReaderError('Codex rollout unreadable: ' + str(path) + ': ' + str(error)) from error
    end = tail.rfind(b'\n')
    lines = tail[:end].split(b'\n') if end >= 0 else []
    return lines, False, cursor['raw_offset'], 0


def read_session(entry, cursor, deadline=None, handle=None):
    """`handle` is accepted for interface parity with OpenCode's reader (task item 9) but never
    used: Codex has one physical rollout file per session, so there is no shared connection to
    reuse here."""
    cursor = dict(cursor) if isinstance(cursor, dict) else {}
    path = Path(entry.path)
    lines, fresh, base_offset, skip_lines = _new_lines(path, cursor)
    compressed = path.name.endswith('.zst')
    # Milestone review 3 (2026-12-09), finding 2: an UNCOMPRESSED rollout read incrementally
    # (a hook importing one turn at a time, `_new_lines`'s own `resumable` branch) gets only the
    # TAIL in `lines`, so `number` (`enumerate(lines, 1)`, below) restarts at 1 every call --
    # `line {number}` in an unparsable-line finding's own `detail` is then relative to that
    # call's own tail, not the file, so the SAME physical line gets a DIFFERENT `detail` string
    # depending on how much of the file had already been read when it was reached, and `store.
    # record_finding`'s own de-duplication on that string then undercounts a file imported many
    # small reads at a time (reproduced: 60 healthy turns then 20 lost ones, imported one turn
    # at a time, recorded only 31 distinct `detail` strings for what a single bulk read of the
    # same content recorded 639 of). A compressed rollout never has this problem: `_new_lines`'s
    # own compressed branch always re-decompresses and hands back the WHOLE file in `lines`
    # (`zst_line_index` is what lets a later call skip straight past lines already walked,
    # never what lets it read only a tail), so `number` is already the absolute line within the
    # whole file there. `base_line_count`, persisted across calls only for the uncompressed
    # case (`raw_line_count` below), is how many lines were already consumed in EARLIER calls,
    # added to `number` to recover the one true, absolute line number either way.
    base_line_count = 0 if compressed or fresh else (cursor.get('raw_line_count') or 0)

    if fresh:
        meta = {'cwd': None, 'model': None, 'front_end': None, 'session_id': entry.session_id}
        current_turn = None
        turns_map = {}
        last_context_tokens = last_context_window = None
        pending_compaction = None
    else:
        meta = {'cwd': cursor.get('cwd'), 'model': cursor.get('model'), 'front_end': cursor.get('front_end'),
                'session_id': cursor.get('session_id') or entry.session_id}
        current_turn = cursor.get('current_turn')
        open_turn = cursor.get('open_turn')
        turns_map = {current_turn: dict(open_turn)} if current_turn is not None and isinstance(open_turn, dict) else {}
        last_context_tokens = cursor.get('last_context_tokens')
        last_context_window = cursor.get('last_context_window')
        pending = cursor.get('pending_compaction')
        pending_compaction = dict(pending) if isinstance(pending, dict) else None

    messages = []
    compactions = []
    findings = []
    position = base_offset
    line_index = skip_lines
    incomplete = False
    for number, raw_line in enumerate(lines, 1):
        # A compressed rollout includes its already processed prefix.
        if number <= skip_lines:
            continue
        # The hook's own one-second budget (design contract, "Speed") must hold on the first,
        # largest read of a session too (task item 7: 2.4s/22s/16s measured on this machine's
        # biggest files); checked every 200 lines, not every one, so the check itself stays
        # cheap next to the JSON parsing it is bounding. `position` tracks exactly how many
        # bytes of `lines` have actually been committed so a later call resumes right after the
        # last one processed here, never reprocessing or skipping a line (an uncompressed
        # rollout only); `line_index` is the same bookkeeping by line count, for a compressed
        # one, where `lines` is always the whole file and only the index survives across calls.
        if deadline is not None and number % 200 == 0 and time.monotonic() > deadline:
            incomplete = True
            break
        line = raw_line.strip() if isinstance(raw_line, bytes) else raw_line.strip()
        position += len(raw_line) + 1
        line_index = number
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            findings.append({'path': entry.path, 'kind': 'unparsable-line',
                             'detail': f'line {base_line_count + number}', 'at': None})
            continue
        if not isinstance(record, dict):
            continue
        kind = record.get('type')
        at = _scan.parse_timestamp(record.get('timestamp'))
        payload = record.get('payload') if isinstance(record.get('payload'), dict) else {}
        if kind == 'session_meta':
            # `meta['session_id']` stays `entry.session_id` (discovery's own, chain-resolved root
            # id for a multi-segment session): this record's own id names only this one segment.
            meta['cwd'] = payload.get('cwd') or meta['cwd']
            source = payload.get('source')
            originator = payload.get('originator')
            meta['front_end'] = originator or source or meta['front_end']
        elif kind == 'event_msg' and payload.get('type') == 'thread_settings_applied':
            settings = payload.get('thread_settings') if isinstance(payload.get('thread_settings'), dict) else {}
            meta['model'] = settings.get('model') or meta['model']
        elif kind == 'event_msg' and payload.get('type') == 'item_completed':
            # A structured `FileChange` item names every path it touched as the keys of its own
            # `changes` object, independent of the `exec` shell-command text `_commands_in` reads
            # (design contract gap D: "take the paths from the structured patch bodies").
            item = payload.get('item') if isinstance(payload.get('item'), dict) else {}
            if item.get('type') == 'FileChange' and current_turn is not None:
                changes = item.get('changes')
                if isinstance(changes, dict):
                    turn = turns_map.setdefault(current_turn, {'started_at': at, 'ended_at': at, 'final_answer': None})
                    turn.setdefault('files', []).extend(path for path in changes if isinstance(path, str))
                    turn['ended_at'] = at
        elif kind == 'event_msg' and payload.get('type') == 'token_count':
            # Compaction sizes are context sizes, not the thread's cumulative counter (design
            # contract, "Compaction sizes"; native D7): the input tokens of the *last* request
            # and the model window in force, from this record's own `info`, never
            # `token_usage_record`'s `thread_token_usage` (cumulative over the whole thread).
            info = payload.get('info') if isinstance(payload.get('info'), dict) else {}
            last_usage = info.get('last_token_usage') if isinstance(info.get('last_token_usage'), dict) else {}
            tokens = last_usage.get('input_tokens')
            window = info.get('model_context_window')
            if isinstance(tokens, (int, float)):
                last_context_tokens = tokens
                if isinstance(window, (int, float)):
                    last_context_window = window
                if pending_compaction is not None and pending_compaction.get('post_tokens') is None:
                    pending_compaction['post_tokens'] = tokens
                    if isinstance(window, (int, float)):
                        pending_compaction['window'] = window
                    compactions.append(dict(pending_compaction))
                    pending_compaction = None
        elif kind == 'event_msg' and payload.get('type') in ('task_complete', 'turn_aborted'):
            if current_turn in turns_map:
                turns_map[current_turn]['finished'] = True
        elif kind == 'event_msg':
            pass  # a recognised envelope whose own payload.type this reader does not act on
        elif kind == 'compacted':
            # The model *in force at this compaction* (design contract, "Compaction sizes": a
            # context size "read at the point the client itself recorded it"), never the
            # session's own last/current model this scan ends on: a later `thread_settings_
            # applied` record changing `meta['model']` must never retroactively relabel an
            # earlier compaction (task item 6: "12 of 77 rows carry the session's last model").
            compaction = {'at': at, 'trigger': None, 'pre_tokens': last_context_tokens,
                          'post_tokens': None, 'window': last_context_window, 'model': meta['model']}
            compactions.append(dict(compaction))
            pending_compaction = compaction
        elif kind == 'response_item' and payload.get('type') in TOOL_CALL_TYPES:
            # Keyed by the triggering user message's own id, the same turn_id every message and
            # turn here uses; the item's own metadata turn_id is a different namespace and would
            # create a turn no message ever points to.
            if current_turn is not None:
                turn = turns_map.setdefault(current_turn, {'started_at': at, 'ended_at': at, 'final_answer': None, 'commands': []})
                turn.setdefault('commands', []).extend(_commands_in(payload))
                turn['ended_at'] = at
        elif kind == 'response_item':
            role = payload.get('role')
            msg_id = payload.get('id')
            text = _text_of(payload.get('content'))
            if role == 'user' and not isinstance(msg_id, str):
                # A rollout written by an older client carries no id on a message. The store keys
                # a message by its id, so one is derived from what the record holds; a second
                # read of the same record derives the same one.
                msg_id = 'noid-' + hashlib.sha1(f'{at}|{text}'.encode('utf-8', 'replace')).hexdigest()[:20]
            kinds = _content_item_kinds(payload)
            if role == 'user':
                if current_turn in turns_map:
                    turns_map[current_turn]['finished'] = True
                marked = None
                if kinds and any(item not in ('user.text', 'user.image') for item in kinds):
                    marked = 'injected'
                current_turn = msg_id
                turns_map.setdefault(msg_id, {'started_at': at, 'ended_at': at, 'final_answer': None})
                messages.append(Message(msg_id, msg_id, at, text, marked, None, payload.get('client_id')))
            elif role == 'assistant' and current_turn is not None:
                turn = turns_map.setdefault(current_turn, {'started_at': at, 'ended_at': at, 'final_answer': None})
                turn['ended_at'] = at
                if text.strip():
                    turn['final_answer'] = text
                    is_commentary = payload.get('phase') == 'commentary'
                    turn['final_answer_is_commentary'] = is_commentary
                    if is_commentary:
                        body, _ = checkpoint.extract_checkpoint(text)
                        if checkpoint.is_valid_checkpoint(body):
                            turn['commentary_checkpoint'] = body
        elif kind in _OTHER_KNOWN_KINDS:
            pass
        else:
            # "A truncated or corrupt file, a file the user cannot read and an unfamiliar record
            # type are each stored as a finding" (design contract, "Nothing skipped silently").
            findings.append({'path': entry.path, 'kind': 'unfamiliar-record-type', 'detail': f'type {kind}', 'at': at})

    turns = []
    for turn_id, info in turns_map.items():
        is_commentary = info.get('final_answer_is_commentary', False)
        # Keep a complete block from commentary pending while the assistant may
        # still write a separate final answer. Preserve the closing text either way.
        handoff = info.get('commentary_checkpoint') if info.get('finished') or not is_commentary else None
        turns.append(Turn(turn_id, info['started_at'], info['ended_at'], info['final_answer'],
                          info.get('files', []), info.get('commands', []), handoff, is_commentary))
    compaction_objs = [Compaction(record['at'], record['trigger'], record['pre_tokens'], record.get('post_tokens'),
                                  record.get('model') or meta['model'], record.get('window'))
                      for record in compactions]
    # A compressed rollout's own byte offset is still never tracked (no seek table into
    # compressed data), but `zst_line_index` (task item 1) is: it is what lets the NEXT call
    # skip straight past every line this one already walked, instead of re-decompressing and
    # re-parsing from line 1 and never advancing. The idempotent inserts downstream (store.py's
    # own dedup on `(client, session_id, msg_id)`/`(..., at)`) make either path safe regardless.
    new_cursor = {
        'raw_path': str(path), 'raw_offset': None if compressed else position,
        'zst_line_index': line_index if compressed else None,
        # Finding 2 above: how many lines of this UNCOMPRESSED rollout have been consumed in
        # total, across every call so far, so the NEXT call's own `base_line_count` can still
        # recover the absolute line number of a bad line inside its own, tail-only `lines`.
        # `None` for a compressed rollout, where `number` is already absolute on every call.
        'raw_line_count': None if compressed else base_line_count + line_index,
        'session_id': meta['session_id'], 'cwd': meta['cwd'], 'model': meta['model'], 'front_end': meta['front_end'],
        'current_turn': current_turn, 'open_turn': turns_map.get(current_turn) if current_turn is not None else None,
        'last_context_tokens': last_context_tokens, 'last_context_window': last_context_window,
        'pending_compaction': pending_compaction,
        'checkpoint_version': CHECKPOINT_CURSOR_VERSION if fresh else cursor.get('checkpoint_version'),
    }
    return ScanResult(new_cursor, messages, turns, compaction_objs, findings, incomplete)


def session_meta(cursor):
    """Working directory, model and front end this scan observed, for `store.upsert_session`."""
    cursor = cursor or {}
    return cursor.get('cwd'), cursor.get('model'), cursor.get('front_end')


def read_prompt_history(env=None):
    env = os.environ if env is None else env
    path = paths.codex_home(env) / 'history.jsonl'
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ReaderError('Codex prompt history ownership/type refused: ' + str(path))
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
            text = item.get('text')
            if not isinstance(text, str):
                continue
            ts = item.get('ts')
            at = float(ts) if isinstance(ts, (int, float)) else None
            session_id = item.get('session_id')
            yield PromptEntry(CLIENT, session_id if isinstance(session_id, str) else None, at, text, False, False)
