"""Session-file scanners for Claude Code and Codex, read by supervision and by memory.

Pure, incremental readers: each function takes a file path and the caller's own cursor state
and returns what the file gained since that cursor. No network or socket is touched; the only
process ever started is a local `zstd` decompress of a compressed Codex rollout (`*.jsonl.zst`,
written once a rollout is rotated), mirroring `shared/memory/codex_reader.py`. `ScanError` marks
an owned/typed-file problem the caller must decide how to report; every other failure is a plain
`OSError`/`ValueError` the caller already expects.
"""
import hashlib
import json
import os
import re
import stat
import subprocess
import time
from datetime import datetime, timedelta, timezone


class ScanError(RuntimeError):
    """An owned/typed-file problem found while scanning a session file."""


# The kit's own cross-session envelope marker (duplicated from shared/supervision/observe.py's
# CLAUDE_ENVELOPE family so this module does not import supervision).
MARKER = 'PA2S_SUPERVISION_EVENT '
LEGACY_MARKER = 'AI_KIT_SUPERVISION_EVENT '
MARKED = re.compile('(?:' + '|'.join(map(re.escape, (MARKER, LEGACY_MARKER))) + r')([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})')
USAGE = ('total', 'input', 'cached_input', 'output')


# ---------------------------------------------------------------------------
# Claude Code: one JSONL session file, read incrementally.
# ---------------------------------------------------------------------------

def stamp(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value).timestamp()
    except ValueError:
        return None


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return '\n'.join(block.get('text', '') for block in content
                         if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str))
    return ''


def close_turn(turn, status, memory=False):
    """`memory=False` (supervision's own, pre-existing shape -- never changed by this
    milestone) returns exactly the four keys `main`'s own `_close` always has: `id`, `status`,
    `started_at`, `completed_at`. `memory=True` (`shared/memory/claude_reader.py` only) adds
    `final_answer`/`files`/`commands`, which this module started collecting only for memory's
    own needs (task B1: "keep ... the extra cursor fields out of what supervision receives")."""
    evidence = turn.get('evidence')
    closed = {'id': turn['id'], 'status': evidence[0] if evidence else status, 'started_at': turn.get('started_at'),
              'completed_at': evidence[1] if evidence and evidence[1] is not None else turn.get('last_at')}
    if memory:
        closed['final_answer'] = turn.get('final_answer')
        closed['files'] = turn.get('files', [])
        closed['commands'] = turn.get('commands', [])
        closed['checkpoint_text'] = turn.get('checkpoint_text')
    return closed


# Must equal `memory.checkpoint._OPEN_DELIM` (guarded by tests/test_memory_checkpoint.py).
CHECKPOINT_OPEN_DELIM = '===PA2S-CHECKPOINT-BEGIN==='
LEGACY_CHECKPOINT_OPEN_DELIM = '===MRCALL-CHECKPOINT-BEGIN==='

FILE_TOOLS = ('Edit', 'Write', 'NotebookEdit', 'MultiEdit')
COMMAND_TOOLS = ('Bash', 'BashOutput')


def tool_calls(content):
    """('file', path) or ('command', command line) for each tool call an assistant message made."""
    found = []
    if not isinstance(content, list):
        return found
    for block in content:
        if not isinstance(block, dict) or block.get('type') != 'tool_use':
            continue
        name = block.get('name')
        arguments = block.get('input') if isinstance(block.get('input'), dict) else {}
        if name in FILE_TOOLS and isinstance(arguments.get('file_path'), str):
            found.append(('file', arguments['file_path']))
        elif name in COMMAND_TOOLS and isinstance(arguments.get('command'), str):
            found.append(('command', arguments['command']))
    return found


def _count(state, item, at, keep, memory=False):
    """Add one model message's tokens to the cumulative counter; its records repeat the same usage.

    `memory=True` (task M3) also sets `state['last_context_tokens']`: this one request's own
    prompt size (input + cache creation + cache read, never cumulative, never including this
    same response's own output) -- the session's own live occupancy, stored on
    `sessions.last_context_tokens` (`store.upsert_session`). Read directly from `usage`, not
    from the cumulative `_[fresh, creation, cached, output]` delta `state['recent']` already
    tracks for supervision's own running total,
    because a delta can be zero on a record this function has already counted once (a line
    rewritten with the same usage, or a later record repeating an earlier one's totals) while the
    occupancy itself is still exactly what the last real request actually carried.
    """
    message = item.get('message') if isinstance(item.get('message'), dict) else {}
    usage = message.get('usage') if isinstance(message.get('usage'), dict) else None
    if usage is None:
        return
    number = lambda key: usage[key] if type(usage.get(key)) is int and usage[key] > 0 else 0
    read = [number('input_tokens'), number('cache_creation_input_tokens'), number('cache_read_input_tokens'), number('output_tokens')]
    if memory:
        state['last_context_tokens'] = read[0] + read[1] + read[2]
    ident = message.get('id') if isinstance(message.get('id'), str) else item.get('uuid')
    counted = state['recent'].get(ident) or [0, 0, 0, 0]
    fresh, creation, cached, output = (max(0, new - old) for new, old in zip(read, counted))
    state['recent'].pop(ident, None)
    state['recent'][ident] = [max(new, old) for new, old in zip(read, counted)]
    while len(state['recent']) > keep:
        state['recent'].pop(next(iter(state['recent'])))
    total = state['usage']
    total['input'] += fresh + creation + cached
    total['cached_input'] += cached
    total['output'] += output
    total['total'] += fresh + creation + cached + output
    if at is not None:
        total['at'] = at


def _digest(content):
    return hashlib.sha256(content.encode()).hexdigest()[:16] if isinstance(content, str) else None


def _queued_kind(content):
    """What a queued entry is, from the envelope the client gives it.

    `internal` is the session's own event, a task notification or a subagent's report: the client can hold one
    while the session rests and it delays no message. `peer` is another session's message, `prompt` typed text.
    """
    head = content.lstrip()[:40] if isinstance(content, str) else ''
    if head.startswith(('<task-notification', '<agent-message')):
        return 'internal'
    return 'peer' if head.startswith('<cross-session-message') else 'prompt'


def _unqueue(queue, digest=None, event=None, kind=None):
    """Drop the entry a record refers to: the same text, else the same kit event, else the oldest of its kind.

    With nothing to match, the oldest entry leaves. A kit entry leaves only by its text or its event.
    """
    position = next((i for i, entry in enumerate(queue) if digest and entry['id'] == digest), None)
    if position is None and event:
        position = next((i for i, entry in enumerate(queue) if entry['client_id'] == event), None)
    if position is None and kind:
        position = next((i for i, entry in enumerate(queue) if entry.get('kind') == kind and entry['client_id'] is None), None)
    if position is None and not (digest or event or kind) and queue:
        position = 0
    if position is not None:
        del queue[position]


_COMMAND_NAME_RE = re.compile(r'<command-name>\s*(.*?)\s*</command-name>', re.S)
_COMMAND_ARGS_RE = re.compile(r'<command-args>\s*(.*?)\s*</command-args>', re.S)


def command_as_typed(text):
    """`(as_typed_text, has_args)` for a human-typed custom-command or skill-invocation
    envelope -- "one human record whose text is the command envelope" (design contract 7a);
    `None` when `text` is not that shape. `as_typed_text` is the command name and its arguments
    the way the operator actually typed them ("`<command-message>probe</command-message>\\n
    <command-name>/probe</command-name>\\n<command-args>alpha beta</command-args>`" read back as
    the operator typed them: "/probe alpha beta", probe evidence against this machine's own
    session files), never the raw tags (task item 5: "a stored custom slash command should read
    as what was typed ..., not as the envelope"). `has_args` is False for a *bare* invocation (no
    `<command-args>` tag at all, or an empty one): the caller never stores that as a message at
    all (item 5: "a bare command ... [is] not a message"), only a command or skill invocation
    typed *with* arguments is."""
    if not isinstance(text, str) or '<command-name>' not in text:
        return None
    name_match = _COMMAND_NAME_RE.search(text)
    if not name_match:
        return None
    name = name_match.group(1).strip()
    if not name:
        return None
    args_match = _COMMAND_ARGS_RE.search(text)
    args = args_match.group(1).strip() if args_match else ''
    return (f'{name} {args}' if args else name), bool(args)


def _message(ident, turn, origin, at, text, memory=False):
    """A message a session received. Only what a human typed is not inter-agent.

    `memory=False` (supervision's own, unchanged shape) returns exactly the six keys `main`'s
    own `_message` always had. `memory=True` adds `origin_kind`/`prompt_source` (task B1: kept
    out of what supervision receives; claude_reader.py fills `prompt_source` itself after this
    call, exactly as before)."""
    if origin.get('kind') == 'peer':
        # The client wraps a peer message in its own words; the registry keeps what the sender wrote.
        body = origin.get('body')
        start = text.find('<cross-session-message')
        text = body if isinstance(body, str) and body.strip() else text[start:] if start > 0 else text
    message = {'id': ident, 'turn_id': turn['id'] if turn else None,
               'client_id': origin.get('msg_id') if origin.get('kind') == 'peer' and isinstance(origin.get('msg_id'), str) else None,
               'at': at, 'text': text, 'inter_agent': origin.get('kind') != 'human'}
    if memory:
        message['origin_kind'] = origin.get('kind')
        message['prompt_source'] = None
    return message


def claude_fresh_state(path, memory=False):
    """`memory=False` (supervision's own, unchanged shape) is exactly `main`'s own ten-key
    fresh state. `memory=True` adds `cwd`/`entrypoint`/`model`/`compactions`, new state this
    module started carrying only for memory's own needs (task B1)."""
    state = {'path': str(path), 'inode': None, 'offset': 0, 'usage': dict.fromkeys(USAGE, 0) | {'at': None},
             'recent': {}, 'turn': None, 'queue': [], 'dequeued': 0, 'created_at': None, 'clock': None}
    if memory:
        # `line_count`: milestone review 3 (2026-12-09), finding 2 -- how many lines of this
        # file have already been consumed across every call so far, so an unparsable-line
        # finding's own `detail` can carry the line's TRUE, absolute position in the file (the
        # per-call `index` below is only relative to this one call's own, offset-bounded read).
        # `custom_title`: M4, the operator's own name for the session (`recall resume NAME`).
        state.update(cwd=None, entrypoint=None, model=None, compactions=[], line_count=0, custom_title=None)
    return state


# Every top-level `"type"` this scanner acts on, plus every one actually observed on this
# machine's real Claude Code session files (180 files, every one of this project's and its
# probes' sessions) that it does not: routine client-side bookkeeping records (a mode change, a
# title, a cost snapshot, a file-history delta, ...) this importer has no reason to read, never
# "unfamiliar". Only a genuinely novel top-level type is a finding.
_KNOWN_RECORD_TYPES = (
    'user', 'assistant', 'system', 'attachment', 'queue-operation',
    'api-request', 'api-request-blob', 'api-request-shape', 'atis-latch', 'last-prompt', 'mode',
    'permission-mode', 'bridge-session', 'session-owner', 'ai-title', 'custom-title', 'agent-name',
    'file-history-snapshot', 'file-history-delta', 'tools-used', 'cost-state', 'frame-link',
    'artifact-autoreact-ledger', 'artifact-comment-monitor',
)


def scan_claude_session(path, state, light=False, deadline=None, memory=False):
    """Read what one Claude Code session file gained since `state`.

    Returns the new state, the turns that ended and the user messages found, plus (in
    `state['_findings']`, this call's own increment only, never carried forward) a finding for an
    unparsable line that is not the very last one read this call (that last one may still be a
    live file's in-progress write — never a finding) and for a record whose top-level `type` this
    scanner does not recognise at all. Raises `ScanError` when the file is not an owned regular
    file, or cannot be read at all (a permission bit `os.stat` alone does not catch).

    `deadline`, a `time.monotonic()` value, optionally bounds a large first read (task item 7: a
    hook's own one-second budget must hold on a 39 MB session file too, not only on an
    already-seen one): once past it, this stops at the next clean line boundary, with
    `state['offset']` left exactly after the last line it actually processed (never the whole
    batch it read into memory) and `state['_incomplete']` set, so the next call -- a later hook
    firing, or a plain `recall import` -- picks up precisely where this one left off rather than
    reprocessing or skipping anything.

    `memory`, default `False`, is a parameter supervision's own call (`claude/supervision/
    transport.py`) never sets (task B1: "The plan says supervision behaviour does not change").
    `False` reproduces, line for line, what `main`'s own (pre-shared-module) `_scan` always
    returned: a command envelope is stored verbatim, never rewritten to what was typed and never
    dropped for being bare; a closed turn carries no `final_answer`/`files`/`commands`; `state`
    carries no `cwd`/`entrypoint`/`model`/`compactions`/`_findings`/`_incomplete`, and an
    unparsable line or an unfamiliar record type is silently skipped exactly as it always was,
    never a finding. `True` (`shared/memory/claude_reader.py` only) is everything this module
    gained for memory's own needs across this milestone.
    """
    info = os.stat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ScanError('Claude history ownership/type refused: ' + str(path))
    grown = (isinstance(state, dict) and state.get('path') == str(path) and state.get('inode') == info.st_ino
             and isinstance(state.get('offset'), int) and 0 <= state['offset'] <= info.st_size)
    if grown:
        state = json.loads(json.dumps(state))
    else:
        state = claude_fresh_state(path, memory=memory)
        state['inode'] = info.st_ino
    try:
        with open(path, 'rb') as stream:
            stream.seek(state['offset'])
            data = stream.read()
    except OSError as error:
        raise ScanError('Claude history unreadable: ' + str(path) + ': ' + str(error)) from error
    end = data.rfind(b'\n')
    lines = data[:end].split(b'\n') if end >= 0 else []
    base_offset = state['offset']
    consumed = base_offset
    incomplete = False
    ended, messages, findings = [], [], []
    last_index = len(lines) - 1
    for index, line in enumerate(lines):
        if deadline is not None and index and index % 200 == 0 and time.monotonic() > deadline:
            incomplete = True
            break
        consumed += len(line) + 1
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            # Task B1: an unparsable line is a finding only for memory (`main`'s own `_scan`
            # always just skipped it silently, with no concept of a "finding" at all).
            if memory and index != last_index:
                # Not the last line read this call, so not a live file's in-progress write: a
                # genuine corruption, never skipped silently. `state['line_count']` (finding 2,
                # above) is how many lines earlier calls already consumed, so `+ index + 1`
                # recovers this line's own true, absolute position, never a position relative
                # to just this one call's own read.
                findings.append({'kind': 'unparsable-line', 'detail': f'line {state.get("line_count", 0) + index + 1}'})
            continue
        if not isinstance(item, dict):
            continue
        at = stamp(item.get('timestamp'))
        if at is not None and state['created_at'] is None:
            state['created_at'] = at
        if memory and state.get('cwd') is None and isinstance(item.get('cwd'), str):
            state['cwd'] = item['cwd']
        if memory and state.get('entrypoint') is None and isinstance(item.get('entrypoint'), str):
            state['entrypoint'] = item['entrypoint']
        kind = item.get('type')
        # M4 ("First deliverable", `recall resume NAME`): the operator's own name for the
        # session. Native probes: `/rename X` writes a `custom-title` record with key
        # `customTitle`, and after `/clear` the new session's own file starts with a COPY of the
        # cleared session's own `custom-title`/`agent-name` (native-probes.md, "Operator-given
        # name"). Always takes the LATEST value seen, never only the first: a later rename, or a
        # second `/rename`, must win over an earlier value, the same way a client overwrites its
        # own in-memory title on every rename.
        if memory and kind == 'custom-title' and isinstance(item.get('customTitle'), str):
            state['custom_title'] = item['customTitle']
        # A queued message is recorded when it is read and carries the time it was queued: the file's own clock says when it was read.
        read_at = state.get('clock')
        if at is not None and kind != 'attachment':
            state['clock'] = at if read_at is None else max(read_at, at)
        if kind == 'assistant':
            _count(state, item, at, 4 if light else 32, memory=memory)
        if light or item.get('isSidechain'):
            continue
        turn = state['turn']
        if kind == 'user':
            origin = item.get('origin') if isinstance(item.get('origin'), dict) else {}
            # A headless (`sdk`) prompt carries no `origin` key at all -- real evidence (task
            # B5): `promptSource: "sdk"`, `turnOrigin: "sdk"`, `entrypoint: "sdk-cli"`, no
            # `origin`. `main`'s own `_scan` never saw this shape as a message either (the gate
            # just below required `origin.get('kind')`), so its own turn started at the
            # assistant record instead -- a real, verified gap (task B5), fixed for memory only:
            # a synthetic `{'kind': 'human'}` lets it through the same gate and turn-building
            # logic below as any other message, while `prompt_source` staying `"sdk"` (never
            # `"typed"`/`"queued"`) keeps `claude_reader.py` from marking it `typed`; Claude's
            # own prompt history never has an entry for it (the client writes none for a
            # headless run), so the origin rule resolves it to `unknown` on its own (rule 4:
            # "a complete-history client's own unmatched message is unknown") -- this never
            # reaches supervision (gated by `memory`, see B1; supervision's own turn-tracking
            # keeps reading this exact shape as "no message here" exactly as `main` always did).
            headless = memory and not origin.get('kind') and item.get('promptSource') == 'sdk'
            if headless:
                origin = {'kind': 'human'}
            text = text_of((item.get('message') if isinstance(item.get('message'), dict) else {}).get('content'))
            # The human-typed envelope of a custom slash command or skill invocation ("isMeta" is
            # its separate expansion, never this record): read back as what was actually typed,
            # never the raw `<command-name>`/`<command-args>` tags (task item 5). Memory-only
            # (task B1): `main`'s own `_scan` never rewrote or dropped any command record, and
            # supervision's own triggers (a bare `/av` reactivating a blocked task, say) must
            # keep seeing the envelope exactly as the client wrote it.
            command = None if not memory or item.get('isMeta') else command_as_typed(text)
            if command is not None:
                text = command[0]
            if origin.get('kind') and not item.get('toolUseResult'):
                position = item.get('turnPosition') if isinstance(item.get('turnPosition'), dict) else {}
                index = position.get('turnIndex')
                # A client that records no turn origin starts a turn at each message that follows an ended one.
                starts = (turn is None or index is None or index != turn.get('index')) if item.get('turnOrigin') else (turn is None or bool(turn.get('evidence')))
                if starts:
                    if turn is not None:
                        ended.append(close_turn(turn, 'completed', memory=memory))
                    turn = state['turn'] = {'id': item.get('uuid'), 'index': index, 'started_at': at, 'last_at': at, 'evidence': None}
                sent = origin.get('msg_id') if origin.get('kind') == 'peer' else None
                if state.get('dequeued'):
                    own = origin.get('kind') != 'human' and (origin.get('kind') != 'peer' or origin.get('handback') or origin.get('senderTaskId'))
                    _unqueue(state['queue'], _digest(text), sent, 'internal' if own else 'prompt' if origin.get('kind') == 'human' else 'peer')
                    state['dequeued'] = 0
                elif sent:
                    _unqueue(state['queue'], event=sent)
                message = _message(item.get('uuid'), turn, origin, at, text, memory=memory)
                if memory:
                    message['prompt_source'] = item.get('promptSource')
                    message['is_meta'] = bool(item.get('isMeta'))
                    message['is_command_with_args'] = bool(command and command[1])
                # A *bare* command/skill invocation (no arguments) is never stored as a message
                # at all (task item 5: "a bare command and shell-mode input are not messages");
                # `recall accounting` is where it is counted, from the prompt history alone.
                # Memory-only, like the rewrite above: `command` is always `None` when `not
                # memory`, so this condition is always False there and every record is kept,
                # exactly as `main` always did.
                if not (command is not None and not command[1]):
                    messages.append(message)
            elif turn is not None:
                turn['last_at'] = at if at is not None else turn['last_at']
                stopped = bool(item.get('interruptedMessageId')) or text.startswith('[Request interrupted by user')
                turn['evidence'] = ['interrupted', at] if stopped else None
        elif kind == 'assistant':
            if turn is None:
                # Model activity outside a known turn, as when a hook makes an ended turn go on.
                turn = state['turn'] = {'id': item.get('uuid'), 'index': None, 'started_at': at, 'last_at': at, 'evidence': None}
            turn['last_at'] = at if at is not None else turn['last_at']
            message = item.get('message') if isinstance(item.get('message'), dict) else {}
            reason = message.get('stop_reason')
            turn['evidence'] = ['completed', at] if reason in ('end_turn', 'stop_sequence') else None
            # Final answer/model/files/commands are memory-only (task B1): `main`'s own `_scan`
            # never read `message.get('content')` here at all beyond the stop-reason check above.
            if memory:
                text = text_of(message.get('content'))
                if text.strip():
                    turn['final_answer'] = text
                if CHECKPOINT_OPEN_DELIM in text or LEGACY_CHECKPOINT_OPEN_DELIM in text:
                    # `ai-new` prints its hand-off block and then goes on (it runs a command and
                    # writes a closing line), so the block is usually not in the turn's final
                    # answer; the latest assistant text carrying one is kept for the reader.
                    turn['checkpoint_text'] = text
                model = message.get('model')
                if isinstance(model, str) and model:
                    state['model'] = model
                for block in tool_calls(message.get('content')):
                    if block[0] == 'file':
                        turn.setdefault('files', []).append(block[1])
                    elif block[0] == 'command':
                        turn.setdefault('commands', []).append(block[1])
        elif kind == 'system' and item.get('subtype') == 'turn_duration' and turn is not None:
            turn['evidence'] = ['completed', at]
        elif memory and kind == 'system' and item.get('subtype') == 'compact_boundary':
            # Memory-only (task B1): compaction tracking is new state `main`'s own `_scan`
            # never carried, and so never belongs in supervision's own persisted cursor.
            meta = item.get('compactMetadata') if isinstance(item.get('compactMetadata'), dict) else {}
            state.setdefault('compactions', []).append({
                'at': at, 'trigger': meta.get('trigger'), 'pre_tokens': meta.get('preTokens'), 'post_tokens': meta.get('postTokens')})
        elif kind == 'attachment':
            attachment = item.get('attachment') if isinstance(item.get('attachment'), dict) else {}
            origin = attachment.get('origin') if isinstance(attachment.get('origin'), dict) else {}
            if attachment.get('type') == 'queued_command' and origin.get('kind'):
                if turn is not None:
                    turn['last_at'] = at if at is not None else turn['last_at']
                    turn['evidence'] = None
                if origin.get('kind') == 'peer' and origin.get('msg_id'):
                    _unqueue(state['queue'], event=origin['msg_id'])
                queued_at = stamp(attachment.get('timestamp')) or at
                message = _message(attachment.get('source_uuid') or item.get('uuid'), turn, origin,
                                   max(filter(None, (queued_at, read_at)), default=None), text_of(attachment.get('prompt')),
                                   memory=memory)
                if memory:
                    message['prompt_source'] = 'queued'
                messages.append(message)
        elif kind == 'queue-operation':
            content = item.get('content')
            found = MARKED.search(content) if isinstance(content, str) else None
            event = found.group(1) if found else None
            if item.get('operation') == 'enqueue':
                state['queue'].append({'id': _digest(content), 'client_id': event, 'at': at, 'kind': _queued_kind(content)})
            elif item.get('operation') == 'dequeue':
                # The record names no entry: the message that starts the next turn says which one left.
                if state.get('dequeued'):
                    _unqueue(state['queue'])
                state['dequeued'] = 1
            elif item.get('operation') == 'remove':
                _unqueue(state['queue'], _digest(content), event, _queued_kind(content))
            elif item.get('operation') in ('popAll', 'clear'):
                state['queue'], state['dequeued'] = [], 0
        elif memory and kind not in _KNOWN_RECORD_TYPES:
            # Memory-only (task B1): an unfamiliar top-level type is a finding only for memory;
            # `main`'s own `_scan` had no such concept and simply ignored anything it did not
            # otherwise act on.
            findings.append({'kind': 'unfamiliar-record-type', 'detail': f'type {kind}'})
    # Overwritten, never accumulated: only this call's own new findings, since this call only
    # ever looks at lines it has not seen before (an earlier call's findings are already a
    # catalog row by the time `claude_reader.read_session` reports them; see store.record_finding's
    # own de-duplication for why re-reporting an old one, if it ever happened, would be harmless).
    # M3, memory-only: a turn this call leaves open (`state['turn']`) is otherwise never reported
    # at all until some LATER turn starts and closes it (`close_turn` is called only from the
    # mid-loop "a new turn starts" branch above) -- harmless for a turn still genuinely in
    # progress (no `stop_reason` seen yet, `evidence` still `None`), but it means the single most
    # important turn for `ai-new` -- the session's OWN LAST turn, the one whose own final answer
    # `extract_checkpoint` reads for a hand-off, and the one a `Stop` hook fires right after --
    # would never be stored until some future turn happened to follow it, which a session the
    # operator simply closes afterward never provides.
    # Flushed here only when this read reached a genuine stopping point for it: `evidence` is set
    # (a complete `stop_reason` of `end_turn`/`stop_sequence` was already seen -- never a
    # tool-use turn still awaiting its result) and this call was not cut short by its own
    # `deadline` (`incomplete`, task item 7) -- an incomplete read genuinely might still hold more
    # of this same turn just past where it stopped. `main`'s own non-memory callers (supervision)
    # never take this branch at all, so their own turn-closing timing is unchanged; `state['turn']`
    # is cleared so neither this flush nor a later one reports it twice.
    if memory and not incomplete and state.get('turn') is not None and state['turn'].get('evidence'):
        ended.append(close_turn(state['turn'], 'completed', memory=memory))
        state['turn'] = None
    # Both keys are memory-only (task B1): `main`'s own `_scan` returned a state dict with
    # neither, and supervision's own call never sets a `deadline` that could make `incomplete`
    # true anyway -- the key itself, not just its value, must stay out of what it receives.
    if memory:
        state['_findings'] = findings
        state['_incomplete'] = incomplete
        # Finding 2 above: how many of THIS call's own lines were actually reached (an
        # incomplete call stopped at `index`, before processing it; a complete one reached
        # every one of `lines`), added to whatever `line_count` already held.
        state['line_count'] = state.get('line_count', 0) + (index if incomplete else len(lines))
    state['offset'] = consumed
    return state, ended, messages


# ---------------------------------------------------------------------------
# Codex: a rollout file (JSONL, optionally zstd-compressed), read incrementally.
# ---------------------------------------------------------------------------

def parse_timestamp(value):
    if not isinstance(value, str):
        return None
    text = value[:-1] + '+00:00' if value.endswith('Z') else value
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def complete_lines(handle, start):
    handle.seek(start)
    data = handle.read()
    parts = data.rsplit(b'\n', 1)
    if len(parts) == 1:
        return [], start
    body = parts[0]
    offset = start + len(body) + 1
    if not body:
        return [], offset
    return [line.decode('utf-8', 'replace') for line in body.split(b'\n')], offset


def relevant_line(line):
    return 'token_usage_record' in line or 'token_count' in line


def _decompressed_lines(path):
    """A `.jsonl.zst` rollout's complete decompressed lines, read whole every call.

    Compressed means rotated and immutable (`shared/memory/codex_reader.py`'s own reasoning for
    its `.zst` handling): there is no seek table into compressed data, so unlike a live `.jsonl`
    rollout this is never resumed from a byte offset. The caller still records `new_offset` as
    the file's own size, so a cursor written for a compressed rollout looks the same shape as
    one written for an uncompressed one.
    """
    result = subprocess.run(['zstd', '-dc', '--', path], capture_output=True, check=True)
    data = result.stdout
    end = data.rfind(b'\n')
    body = data[:end] if end >= 0 else b''
    return [line.decode('utf-8', 'replace') for line in body.split(b'\n')] if body else []


def scan_rollout(path, cursor_rollout):
    """Read a Codex rollout's token-usage and rate-limit records since `cursor_rollout`.

    Returns `(usage, allowance, new_cursor, ok)`. `ok` is False when the file is not an owned
    regular file at the given path, or a compressed rollout's decompression fails; the caller
    then keeps its previous cursor unchanged. A `path` ending `.zst` is a compressed, rotated
    rollout decompressed through the local `zstd` program, exactly as `shared/memory/
    codex_reader.py` reads one.
    """
    try:
        if not isinstance(path, str) or not os.path.isabs(path):
            raise OSError('rollout path missing or not absolute')
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise OSError('rollout path not a regular file owned by the current user')
    except OSError:
        return None, None, cursor_rollout, False

    inode, size = info.st_ino, info.st_size
    compressed = path.endswith('.zst')
    stored_inode = cursor_rollout.get('inode')
    stored_offset = cursor_rollout.get('offset')
    # The same file, grown: read what was appended, and its cached reading is still the current
    # file's own. A rotated, replaced or truncated rollout (a different inode, or shorter than the
    # stored offset) is a different file's identity: its cached reading belongs to the file that
    # produced it, never carried forward onto this one, so a replacement that happens to add no new
    # usage record of its own is not mistaken for a fresh confirmation of the old value.
    same_file = not compressed and cursor_rollout.get('path') == path and stored_inode == inode and isinstance(stored_offset, int) and size >= stored_offset
    usage = cursor_rollout.get('usage') if same_file else None
    allowance = cursor_rollout.get('allowance') if same_file else None
    try:
        if compressed:
            lines, new_offset = _decompressed_lines(path), size
        else:
            with open(path, 'rb') as handle:
                if same_file:
                    lines, new_offset = complete_lines(handle, stored_offset)
                else:
                    window_start = max(0, size - 8 * 1024 * 1024)
                    lines, new_offset = complete_lines(handle, window_start)
                    if not any(relevant_line(line) for line in lines):
                        lines, new_offset = complete_lines(handle, 0)
        for line in lines:
            if not relevant_line(line):
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            if record.get('type') == 'token_usage_record':
                thread_usage = (record.get('payload') or {}).get('thread_token_usage')
                if isinstance(thread_usage, dict):
                    usage = {'total': thread_usage.get('total_tokens'), 'input': thread_usage.get('input_tokens'),
                              'cached_input': thread_usage.get('cached_input_tokens'),
                              'output': thread_usage.get('output_tokens'),
                              'at': parse_timestamp(record.get('timestamp'))}
            elif record.get('type') == 'event_msg':
                payload = record.get('payload') or {}
                if payload.get('type') == 'token_count':
                    rate_limits = payload.get('rate_limits') or {}
                    primary = rate_limits.get('primary') or {}
                    allowance = {'used_percent': primary.get('used_percent'),
                                  'window_minutes': primary.get('window_minutes'),
                                  'resets_at': primary.get('resets_at'),
                                  'plan_type': rate_limits.get('plan_type'),
                                  'at': parse_timestamp(record.get('timestamp'))}
    except (OSError, subprocess.SubprocessError):
        return None, None, cursor_rollout, False

    new_cursor = {'path': path, 'inode': inode, 'offset': new_offset, 'usage': usage, 'allowance': allowance}
    return usage, allowance, new_cursor, True
