"""The origin rule for a user message (design contract section 4)."""
import re


ENVELOPE_KINDS = ('startup', 'after-compaction', 'first-prompt', 'checkpoint-request', 'closure-run')
ENVELOPE_OPEN = re.compile(r'^<(?:pa2s-memory|mrcall-kit-memory) kind="(' + '|'.join(ENVELOPE_KINDS) + r')">')

# Supervision's own markers (shared/supervision/authority.py MARKERS) plus the cross-session
# envelope its Claude transport writes, duplicated here so this module needs no import of
# supervision: a message opening with any of these is the kit's own text, never the operator's.
SUPERVISION_MARKERS = (
    'PA2S_SUPERVISOR_EVENT ', 'PA2S_GOAL_EVENT ', 'PA2S_OPERATOR_QUESTION ',
    'PA2S_SUPERVISION_NOTICE ', 'PA2S_SUPERVISION_MESSAGE ', 'PA2S_SUPERVISION_EVENT ',
    'PA2S_BOARD_MESSAGE ',
    'AI_KIT_SUPERVISOR_EVENT ', 'AI_KIT_GOAL_EVENT ', 'AI_KIT_OPERATOR_QUESTION ',
    'AI_KIT_SUPERVISION_NOTICE ', 'AI_KIT_SUPERVISION_MESSAGE ', 'AI_KIT_SUPERVISION_EVENT ',
    'AI_KIT_BOARD_MESSAGE ', '<cross-session-message',
)


def is_kit_envelope(text):
    return bool(ENVELOPE_OPEN.match(text.lstrip()))


def classify(text, at, client_marked_origin, prompt_match, complete_history, session_started_after_activation,
             known_to_ledger=False):
    """Origin and the rule that decided it, in the order the design contract fixes.

    `prompt_match` is True/False when a prompt-history match was attempted, or None when there
    is no prompt history to match against for this client/front end at all. `complete_history`
    says whether this client and front end write a complete prompt history (rule 4 applies only
    then). `known_to_ledger` is a best-effort signal from supervision's own ledger where that
    ledger is reachable; its absence never produces a false negative because rule 1 also matches
    the envelope and marker text directly.
    """
    body = text.lstrip()
    if known_to_ledger or body.startswith(SUPERVISION_MARKERS) or is_kit_envelope(text):
        return 'kit', 'envelope-or-marker'
    if client_marked_origin == 'inter_agent':
        return 'inter-agent', 'client-mark'
    if client_marked_origin == 'injected':
        return 'client', 'client-mark'
    if client_marked_origin == 'typed' or prompt_match is True:
        return 'operator', 'typed-or-prompt-history-match'
    if complete_history:
        return 'unknown', 'complete-history-no-match'
    return ('operator' if session_started_after_activation else 'unknown'), 'no-complete-history-fallback'
