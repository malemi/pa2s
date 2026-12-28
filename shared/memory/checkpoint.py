"""The delimited hand-off block, and the rule that decides whether one counts as a real
checkpoint.

Design contract (docs/briefs/2026-12-06-session-recall.md, "The checkpoint";
docs/execution-plans/2026-12-06-session-recall.md, milestone M4, "First deliverable: continuity
into a new session"). A hand-off is written only when the operator runs `ai-new`
(docs/briefs/2026-12-17-retire-automatic-checkpoint.md retired the milestone M3 automatic
request that used to ask a session for one on its own); this module holds no trigger of its own
any more, only:

- `HANDOFF_FIELDS` and the delimiters `ai-new`'s own fixed format uses (`claude/commands/
  ai-new.md` and its Codex/OpenCode counterparts carry the literal template; this module never
  prints it);
- `extract_checkpoint`, the delimited-block reader `importer.py` runs over every turn's own
  final answer, on every client alike, to find a hand-off wherever `ai-new` wrote one;
- the validity rule (`is_valid_checkpoint`, `invalid_fields`, `field_values`) that tells a real,
  filled-in hand-off from a block that only quotes the template back: "a block counts as a
  checkpoint when its fields carry text of their own. A block whose fields are empty, are
  placeholders, or repeat the format's own field descriptions is not one: a session that quotes
  the format leaves no checkpoint" (plan M4);
- `latest_valid_checkpoint`, the one shared accessor every reader (`recall resume`, the
  after-compaction slice, `recall status`) uses instead of re-deriving validity itself.
"""
from __future__ import annotations

import re


HANDOFF_FIELDS = ('Goal', 'Constraints', 'Decided', 'Rejected', 'State', 'Next', 'Ask')

_OPEN_DELIM = '===PA2S-CHECKPOINT-BEGIN==='
_CLOSE_DELIM = '===PA2S-CHECKPOINT-END==='
_LEGACY_DELIMITERS = ('===MRCALL-CHECKPOINT-BEGIN===', '===MRCALL-CHECKPOINT-END===')
_DELIMITERS = ((_OPEN_DELIM, _CLOSE_DELIM), _LEGACY_DELIMITERS)
_BLOCK_RE = re.compile('|'.join(re.escape(start) + r'\n(.*?)\n' + re.escape(end)
                               for start, end in _DELIMITERS), re.DOTALL)


def extract_checkpoint(text):
    """`(body, missing_fields)` for the first delimited block in `text`, or `(None, None)` when
    no exact `_OPEN_DELIM`/`_CLOSE_DELIM` pair is present at all -- never a loose, undelimited
    match: "the reader extracts the block by its exact delimiters" (design contract). `missing_fields`
    lists which of `HANDOFF_FIELDS` the block's own lines do not open with (`- Field:`), each
    checked independently so a partial hand-off is still stored, with its gaps named, rather than
    discarded outright.
    """
    if not isinstance(text, str):
        return None, None
    match_obj = _BLOCK_RE.search(text)
    if not match_obj:
        return None, None
    body = next(group for group in match_obj.groups() if group is not None).strip('\n')
    # Milestone review 1, finding 5: `\s` matches a newline too, so a bare `[ \t]*` (never `\s*`)
    # between the dash and the field name is what keeps this a same-line check -- the same class
    # of bug `_FIELD_LINE_RE` below had at the colon.
    missing = [field for field in HANDOFF_FIELDS
               if not re.search(r'(?m)^-[ \t]*' + re.escape(field) + r'[ \t]*:', body)]
    return body, missing


# --- Checkpoint validity (plan M4, "First deliverable: continuity into a new session") --------
#
# "A block counts as a checkpoint when its fields carry text of their own. A block whose fields
# are empty, are placeholders, or repeat the format's own field descriptions is not one: a
# session that quotes the format leaves no checkpoint. The rule reads the block alone, as the
# session file holds it, so a rebuild yields the same checkpoints ... One shared check applies
# it wherever a checkpoint is read: this text, the after-compaction one, and `recall status`. No
# stored row is deleted."
#
# `extract_checkpoint`'s own `missing_fields` only checks that a field's own line is PRESENT
# (`- Field: ...`); it says nothing about whether the text after the colon is real. A session
# that pastes the template back verbatim, or writes a bare "..." for every field, produces a
# block with every field's own line present -- no `missing_fields` at all -- yet carries no
# hand-off. This is the one shared function every reader calls instead of re-deriving validity
# itself: `slices.after_compaction_slice`, `recall status` and `recall resume`
# (`session_recall.py`). It is applied at READ time against the row's own stored `text` (exactly
# what `extract_checkpoint` already returns as `body`) -- never at write time, and `importer.py`
# still stores every extracted block, missing fields or placeholder fields alike, with
# `missing_fields_json` naming only the PRESENT/ABSENT gap it has always named: no stored row is
# ever deleted or rewritten because of this rule.

# A field's own value is the rest of its `- Field:` line (group 1) plus every line directly
# after it that is itself indented -- a real hand-off can write `- Constraints:` with nothing on
# that line and list the actual content as indented sub-bullets underneath (`  - one\n  - two`)
# rather than cramming it onto one line; group 2 captures that whole indented block, stopping at
# the first line with no leading whitespace at all (never crossing into the NEXT field's own
# `- Field:` line, which always starts at column 0). `[ \t]*`/`[ \t]+` -- horizontal whitespace
# only, never `\s`, which also matches a newline -- is what keeps an empty field (one with
# neither same-line text nor an indented continuation) reading as empty rather than silently
# picking up whatever follows it.
_FIELD_LINE_RE = {
    field: re.compile(r'(?m)^-[ \t]*' + re.escape(field) + r'[ \t]*:[ \t]*(.*)$((?:\n[ \t]+.*)*)')
    for field in HANDOFF_FIELDS
}


def _normalize(text):
    return re.sub(r'\s+', ' ', text).strip().lower()


# The retired milestone M3 automatic request's own template showed the model a verbose
# parenthetical description for each field (never the bare "..." `ai-new`'s own template uses);
# kept here, normalised once rather than at every check, so a session that quotes THAT wording
# back -- word for word, or with only whitespace/case changed -- still reads as not a hand-off.
# Nothing in the kit prints this text any more (the request itself is gone), but a row stored
# while it still fired, or a session that still carries that wording in its own context, must
# keep reading the same way a rebuild would re-derive it.
_RETIRED_REQUEST_TEMPLATE_TEXT = {
    'Goal': "(the operator's request, in the operator's own words)",
    'Constraints': "(every instruction that narrows the solution space)",
    'Decided': "(what was settled, and what it turned on)",
    'Rejected': "(what was considered and ruled out, with the reason)",
    'State': "(what is done, half-done, untouched)",
    'Next': "(the immediate next action)",
    'Ask': "(what needs the operator, and nothing that does not)",
}
_FIELD_PLACEHOLDER_NORM = {field: _normalize(text) for field, text in _RETIRED_REQUEST_TEMPLATE_TEXT.items()}

# A bare, generic placeholder a model might write instead of the template's own words -- "the
# format's own field descriptions" is one named case in the plan; an empty or elliptical field is
# the other ("empty, ... placeholders such as '...'"). `none` and `n/a` are deliberately NOT
# here, in any case and with or without a trailing period: "nothing was rejected" and "nothing
# needs the operator" are real, legitimate answers to `Rejected`/`Ask`, never fillers, whether or
# not a real session has happened to write exactly that word yet.
_GENERIC_PLACEHOLDER_NORM = {'', '...', '…', '.', '-', '–', '—', 'tbd'}


def field_values(body):
    """`{field: raw text}` for every `HANDOFF_FIELDS` member whose own `- Field:` line is present
    in `body`, matched the same way `extract_checkpoint`'s own `missing` check already matches a
    line. The value is the line's own tail PLUS any indented continuation lines directly below
    it (`_FIELD_LINE_RE`'s own group 2), so a field written as a bare heading with its real
    content in indented sub-bullets underneath still reads as non-empty. A field absent from
    `body` entirely is simply absent from this dict."""
    values = {}
    for field in HANDOFF_FIELDS:
        match_obj = _FIELD_LINE_RE[field].search(body)
        if match_obj:
            values[field] = (match_obj.group(1) + match_obj.group(2)).strip()
    return values


def _field_has_content(field, value):
    """`False` when `value` is empty, a bare/generic placeholder, or the retired request
    template's own field description repeated verbatim (whitespace- and case-insensitive) -- the
    plan's own wording: "not empty, not placeholders such as '...', not the format's own field
    descriptions"."""
    normalized = _normalize(value)
    if normalized in _GENERIC_PLACEHOLDER_NORM:
        return False
    if normalized == _FIELD_PLACEHOLDER_NORM.get(field):
        return False
    return True


def invalid_fields(body):
    """Every `HANDOFF_FIELDS` member that is missing, empty, a generic placeholder, or the
    retired request template's own description for that field -- the superset of
    `extract_checkpoint`'s own `missing_fields` the validity rule actually needs. `body is None`
    names every field."""
    if body is None:
        return list(HANDOFF_FIELDS)
    values = field_values(body)
    return [field for field in HANDOFF_FIELDS
            if field not in values or not _field_has_content(field, values[field])]


def is_valid_checkpoint(body):
    """The one shared validity check (plan M4): `True` only when every field carries text of its
    own. Reads `body` alone -- exactly what the `checkpoints.text` column stores -- so every
    reader (`slices.py`, `session_recall.py`'s `recall status` and `recall resume`) agrees
    without recomputing anything beyond this, and a rebuild that re-derives the same stored text
    yields the same verdict every time."""
    return body is not None and not invalid_fields(body)


def latest_valid_checkpoint(conn, client, session_id, before=None):
    """`(at, context_tokens, text)` of the most recent row of `checkpoints` for this session
    whose own `text` passes `is_valid_checkpoint` -- the one shared accessor every reader uses
    instead of re-deriving validity itself. `(None, None, None)` when none exists (including a
    session with only placeholder/quoted-format rows). With `before`, only rows written at or
    before that time count: the hand-off a session held when another session adopted it."""
    clause, params = '', [client, session_id]
    if before is not None:
        clause = 'AND at<=? '
        params.append(before)
    for row in conn.execute(
            'SELECT at, context_tokens, text FROM checkpoints WHERE client=? AND session_id=? '
            + clause + 'ORDER BY at DESC', params).fetchall():
        if not is_valid_checkpoint(row['text']):
            continue
        return row['at'], row['context_tokens'], row['text']
    return None, None, None


def has_open_delimiter(text):
    """Whether `text` carries the hand-off block's open delimiter at all."""
    return isinstance(text, str) and any(start in text for start, _ in _DELIMITERS)


def valid_handoff(text):
    """The valid hand-off block in `text` (an assistant message of a turn that carries the open
    delimiter), or None. The importer falls back to it when the turn's final answer holds no
    valid block, as it does after `ai-new` prints the block and then runs a command and writes
    its closing line in later messages."""
    body, _missing = extract_checkpoint(text)
    return body if is_valid_checkpoint(body) else None
