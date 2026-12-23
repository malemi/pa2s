"""Text normalization for matching a prompt-history entry to a session message (origin rule 3).

A paste is stored by the history as a placeholder (`[Pasted text #2 +22 lines]`, `[Image #1]`)
and by the session file with the paste expanded inline (`<pasted_content id="...">...`). Both
sides are reduced to the same skeleton — every placeholder or pasted block replaced by one
marker, whitespace collapsed — and compared for equality: "the text around the placeholders
must appear in the message in the same order" (design contract, section 4).
"""
from collections import deque
import math
import re


_WS = re.compile(r'\s+')
_HISTORY_PLACEHOLDER = re.compile(r'\[(?:Pasted text #\d+(?: \+\d+ lines?)?|Image #\d+)\]')
# The real closing tag carries the same `id="..."` attribute as the opening one (probe evidence,
# memory-probes-20261207/claude/paste.out), not a bare `</pasted_content>`.
_SESSION_PASTE = re.compile(r'<pasted_content[^>]*>.*?</pasted_content[^>]*>', re.S)
_MARK = '￼'
# Codex's own skill-mention form in the prompt history is a markdown link, `[$name](path)`; the
# rollout stores only the bare `$name` the operator actually typed (design contract, "Matching
# and references"). Reduced to the bare form before the generic placeholder/paste normalization.
_CODEX_SKILL_LINK = re.compile(r'\[(\$[\w-]+)\]\([^)]*\)')


def normalize(text):
    text = _CODEX_SKILL_LINK.sub(r'\1', text)
    text = _SESSION_PASTE.sub(_MARK, text)
    text = _HISTORY_PLACEHOLDER.sub(_MARK, text)
    return _WS.sub(' ', text).strip()


def matches(prompt_text, message_text):
    if not prompt_text or not message_text:
        return False
    return normalize(prompt_text) == normalize(message_text)


def is_bare_command_or_shell(text):
    """Whether `text` (a prompt-history entry's own typed text) is a *bare* custom-command/skill
    invocation (no arguments) or shell-mode input -- design contract item 5: "a bare command and
    shell-mode input are not messages", never the operator's, in a file-backed session (where the
    reader itself already excludes them) or a history-only one (where only this text-shape check
    can tell). `!`-prefixed shell-mode input is never a message whatever follows the `!`; a
    `/`-prefixed command (never `//`, to avoid misreading a path or URL fragment as one) is bare
    only when nothing but whitespace follows its own first word."""
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if stripped.startswith('!'):
        return True
    if not stripped.startswith('/') or stripped.startswith('//'):
        return False
    rest = stripped[1:].split(None, 1)
    return len(rest) < 2 or not rest[1].strip()


def is_command_with_args(text):
    """Whether `text` (a prompt-history entry's own typed text) is a `/`-prefixed command or
    skill invocation typed *with* arguments -- the exact complement of `is_bare_command_or_shell`
    for the `/` case, and never true for `!`-prefixed shell-mode input regardless of what
    follows it (task item 2: "a bare command and shell input stay out, as now"). Used to find a
    *built-in* client command (a model switch, a rename, a goal and its text) that a file-backed
    session's own file carries no record of at all, under any shape -- its prompt-history entry
    is then the only place it exists, exactly as for a session whose file is gone entirely."""
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped.startswith('/') or stripped.startswith('//'):
        return False
    rest = stripped[1:].split(None, 1)
    return len(rest) >= 2 and bool(rest[1].strip())


def match_timestamps(msg_ats, hist_ats, before_slack=5.0, after_slack=15.0):
    """Maximum-cardinality minimum-cost bipartite matching between stored/transcript timestamps
    (`msg_ats`) and history timestamps (`hist_ats`), consistent with `history_time_matches`."""
    m = len(msg_ats)
    n = len(hist_ats)
    if not m or not n:
        return []
    source = 0
    left_offset = 1
    right_offset = 1 + m
    sink = right_offset + n
    total = sink + 1
    adj = [[] for _ in range(total)]

    def _add_edge(u, v, cap, cost):
        adj[u].append([v, cap, cost, len(adj[v])])
        adj[v].append([u, 0, -cost, len(adj[u]) - 1])

    for i in range(m):
        _add_edge(source, left_offset + i, 1, 0)
    for j in range(n):
        _add_edge(right_offset + j, sink, 1, 0)
    for i, mat in enumerate(msg_ats):
        for j, hat in enumerate(hist_ats):
            if history_time_matches(mat, hat, before_slack=before_slack, after_slack=after_slack):
                delta = _effective_history_delta(mat, hat)
                cost = 0 if delta is None else round(abs(delta) * 1_000_000)
                _add_edge(left_offset + i, right_offset + j, 1, cost)

    inf = 10**18
    while True:
        dist = [inf] * total
        parent_u = [-1] * total
        parent_e = [-1] * total
        in_q = [False] * total
        dist[source] = 0
        q = deque([source])
        in_q[source] = True
        while q:
            u = q.popleft()
            in_q[u] = False
            du = dist[u]
            for ei, (v, cap, cost, _rev) in enumerate(adj[u]):
                if cap > 0 and du + cost < dist[v]:
                    dist[v] = du + cost
                    parent_u[v] = u
                    parent_e[v] = ei
                    if not in_q[v]:
                        q.append(v)
                        in_q[v] = True
        if dist[sink] == inf:
            break
        v = sink
        while v != source:
            u = parent_u[v]
            ei = parent_e[v]
            edge = adj[u][ei]
            edge[1] -= 1
            adj[v][edge[3]][1] += 1
            v = u

    matched = []
    for i in range(m):
        for v, cap, _cost, _rev in adj[left_offset + i]:
            if right_offset <= v < sink and cap == 0:
                matched.append((i, v - right_offset))
    return matched


def _effective_history_delta(msg_at, hist_at):
    """Timestamp delta accounting for second-resolution transcript `created_at` vs ms history."""
    if msg_at is None or hist_at is None:
        return None
    if math.floor(msg_at) == msg_at and math.floor(hist_at) == msg_at:
        return 0.0
    return msg_at - hist_at


def history_time_matches(msg_at, hist_at, before_slack=1e-6, after_slack=15.0):
    """Whether a transcript `USER_INPUT` at `msg_at` aligns with a `history.jsonl` entry at `hist_at`."""
    delta = _effective_history_delta(msg_at, hist_at)
    if delta is None:
        return True
    return -before_slack <= delta <= after_slack


def _projects_compatible(msg_proj, hist_proj):
    """Allow alignment unless a scoped history entry requires an active project that disagrees."""
    if hist_proj is None:
        return True
    return msg_proj is not None and msg_proj == hist_proj


def align_history_messages(msg_items, hist_items, before_slack=1e-6, after_slack=15.0):
    """Find optimal monotonic 1-to-1 alignment between transcript messages and history entries.

    `msg_items`: iterable of `(msg_key, normalized_text, msg_at[, msg_proj])` in chronological order.
    `hist_items`: iterable of `(hist_key, normalized_text, hist_at[, hist_proj])` in chronological order.
    Returns `dict[msg_key, hist_key]` maximizing matched count and minimizing timestamp error.
    """
    msgs_by_norm = {}
    for item in msg_items:
        msg_key, norm, msg_at = item[0], item[1], item[2]
        msg_proj = item[3] if len(item) > 3 else None
        if norm:
            msgs_by_norm.setdefault(norm, []).append((msg_key, msg_at, msg_proj))
    hists_by_norm = {}
    for item in hist_items:
        hist_key, norm, hist_at = item[0], item[1], item[2]
        hist_proj = item[3] if len(item) > 3 else None
        if norm:
            hists_by_norm.setdefault(norm, []).append((hist_key, hist_at, hist_proj))

    matched = {}
    for norm, m_list in msgs_by_norm.items():
        h_list = hists_by_norm.get(norm)
        if not h_list:
            continue
        m_len = len(m_list)
        h_len = len(h_list)
        prefix = [[(0, 0) for _ in range(h_len + 1)] for _ in range(m_len + 1)]
        for i in range(1, m_len + 1):
            _mkey, mat, mproj = m_list[i - 1]
            for j in range(1, h_len + 1):
                _hkey, hat, hproj = h_list[j - 1]
                best = prefix[i - 1][j]
                if prefix[i][j - 1] > best:
                    best = prefix[i][j - 1]
                delta = _effective_history_delta(mat, hat)
                if _projects_compatible(mproj, hproj) and (delta is None or -before_slack <= delta <= after_slack):
                    cost_us = 0 if delta is None else round(abs(delta) * 1_000_000)
                    prv = prefix[i - 1][j - 1]
                    cand = (prv[0] + 1, prv[1] - cost_us)
                    if cand > best:
                        best = cand
                prefix[i][j] = best

        suffix = [[(0, 0) for _ in range(h_len + 1)] for _ in range(m_len + 1)]
        for i in range(m_len - 1, -1, -1):
            _mkey, mat, mproj = m_list[i]
            for j in range(h_len - 1, -1, -1):
                _hkey, hat, hproj = h_list[j]
                best = suffix[i + 1][j]
                if suffix[i][j + 1] > best:
                    best = suffix[i][j + 1]
                delta = _effective_history_delta(mat, hat)
                if _projects_compatible(mproj, hproj) and (delta is None or -before_slack <= delta <= after_slack):
                    cost_us = 0 if delta is None else round(abs(delta) * 1_000_000)
                    nxt = suffix[i + 1][j + 1]
                    cand = (nxt[0] + 1, nxt[1] - cost_us)
                    if cand > best:
                        best = cand
                suffix[i][j] = best

        target = suffix[0][0]
        if target[0] == 0:
            continue
        # Only match messages required in EVERY optimal alignment so ambiguous ties preserve uncertainty.
        prev_j = -1
        for k in range(m_len):
            best_without_k = max(
                (prefix[k][j][0] + suffix[k + 1][j][0], prefix[k][j][1] + suffix[k + 1][j][1])
                for j in range(h_len + 1)
            )
            if best_without_k == target:
                continue
            mat, mproj = m_list[k][1], m_list[k][2]
            for j in range(prev_j + 1, h_len):
                hat, hproj = h_list[j][1], h_list[j][2]
                if not _projects_compatible(mproj, hproj):
                    continue
                delta = _effective_history_delta(mat, hat)
                if delta is not None and not (-before_slack <= delta <= after_slack):
                    continue
                cost_us = 0 if delta is None else round(abs(delta) * 1_000_000)
                prv = prefix[k][j]
                nxt = suffix[k + 1][j + 1]
                if (prv[0] + 1 + nxt[0], prv[1] - cost_us + nxt[1]) == target:
                    matched[m_list[k][0]] = h_list[j][0]
                    prev_j = j
                    break
    return matched
