#!/usr/bin/env python3
"""Remind the session the operator talks to that documents and workers exist.

Claude Code runs this for two events. An operator message starts a count, each
batch of tool calls adds to it, and past either limit the reminder is printed
once. It only advises. Any failure here must stay silent: the registered command
discards stderr and ends in `exit 0`, because status 2 would end the turn.
"""
import json
import os
from pathlib import Path
import re
import sys
import time

COUNTS = Path.home() / '.config/mrcall-ai-kit/verification-warnings/state/lead-reminder'
MAX_CALLS = 20
MAX_CHARACTERS = 60_000
KEEP_SECONDS = 7 * 24 * 3600
SPENT = '[]'
# The client opens the prompts it submits by itself with one of these tags.
MACHINE_TAGS = ('<task-notification', '<agent-message', '<cross-session-message')
HANDS_OVER = {'Agent', 'Task', 'Workflow', 'SendMessage'}
COORDINATES = {'TaskOutput', 'TaskStop', 'ListAgents', 'ToolSearch', 'ReadNotifications', 'Monitor',
               'TodoWrite', 'AskUserQuestion', 'ExitPlanMode', 'SendFeedback'}
TEXT = (
    "Reminder from the PA²S kit, advice only. Since the operator's last message this session has made "
    "{calls} tool calls itself, taken in {characters:,} characters of their output, and handed nothing to "
    "a worker. It needs its context for the operator. If you have not checked the documents yet, open the "
    "one that the index (`docs/README.md`) names for this subject. If that does not settle it, give what "
    "is left to a worker: state the goal and tell it to start from `docs/`. If little is left, just finish.")


def length(response):
    if isinstance(response, str):
        return len(response)
    return sum(len(block.get('text') or '') for block in response or [] if isinstance(block, dict))


def main():
    payload = json.load(sys.stdin)
    # A worker's payload names the lead's session, so stop before touching the lead's count.
    if payload.get('agent_id') or os.environ.get('CLAUDE_CODE_SESSION_ATTENDED') != '1':
        return
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', payload['session_id']):
        return
    count = COUNTS / payload['session_id']
    if payload['hook_event_name'] == 'UserPromptSubmit':
        if payload['prompt'].lstrip().startswith(MACHINE_TAGS):
            return
        COUNTS.mkdir(parents=True, exist_ok=True)
        count.write_text('[0, 0]')
        for old in COUNTS.iterdir():
            if old.stat().st_mtime < time.time() - KEEP_SECONDS:
                old.unlink(missing_ok=True)
        return
    counted = json.loads(count.read_text()) if count.exists() else None
    if not counted:
        return  # no operator message seen yet, or already spent
    own = [call for call in payload['tool_calls'] if call['tool_name'] not in COORDINATES]
    calls = counted[0] + len(own)
    characters = counted[1] + sum(length(call.get('tool_response')) for call in own)
    handed_over = any(call['tool_name'] in HANDS_OVER for call in own)
    due = calls >= MAX_CALLS or characters >= MAX_CHARACTERS
    # Saved before printing: a failure can lose a reminder but cannot repeat one.
    count.write_text(SPENT if handed_over or due else json.dumps([calls, characters]))
    if due and not handed_over:
        print(json.dumps({'hookSpecificOutput': {
            'hookEventName': 'PostToolBatch',
            'additionalContext': TEXT.format(calls=calls, characters=characters)}}))


if __name__ == '__main__':
    main()
