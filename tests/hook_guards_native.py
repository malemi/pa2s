"""Break every hook of the kit that can stop Claude Code or Codex, and check that the real client goes on.

    python3 tests/hook_guards_native.py [--before]

The clients run in isolated homes against scripted models on the loopback interface, so nothing is
spent. `--before` leaves out `exit 0`, one feature at a time, to show what each hook stopped.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).parent))
import completion_stop_native as codex_transport
import lead_reminder_native as claude_native
from test_hook_guards import kit_hooks

BROKEN = {'missing': None, 'crashing': 'raise RuntimeError("broken on purpose")\n', 'hanging': 'import time\ntime.sleep(60)\n'}


def register(hooks, state):
    """The client's hook settings, with every script in the given state."""
    groups = {}
    for _, event, hook in hooks:
        groups.setdefault(event, []).append({'hooks': [hook]})
        script = Path(re.search(r'/[^" ;]+', hook['command'])[0])
        script.unlink(missing_ok=True)
        if BROKEN[state]:
            script.parent.mkdir(parents=True, exist_ok=True)
            script.write_text(BROKEN[state])
    return groups


def printed(argv, **more):
    """What the client prints in a run of its own; nothing if the turn has not ended after 90 seconds."""
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, **more).stdout
    except subprocess.TimeoutExpired:
        return ''


def claude(temp, hooks, state, cache={}):
    if not cache:
        cache['model'] = claude_native.Model()
        cache['env'], cache['workspace'], _ = claude_native.prepare(temp, cache['model'])
    model, settings = cache['model'], temp / 'home/.claude/settings.json'
    settings.write_text(json.dumps({**json.loads(settings.read_text()), 'hooks': register(hooks, state)}))
    before = len(model.requests)
    text = printed(['claude', '-p', 'DO calls 2'], env=cache['env'], cwd=cache['workspace'])
    asked = [request for request in model.requests[before:] if request.todo]
    results = [str(block['content']) for message in (asked[-1].messages if asked else []) if isinstance(message['content'], list)
               for block in message['content'] if block.get('type') == 'tool_result']
    return len(asked) == 3 and results == ['step'] * 2 and text.strip() == 'DONE', f'{len(asked)} requests, results {results}'


def codex(temp, hooks, state):
    directory = Path(tempfile.mkdtemp(dir=temp))
    config, workspace = temp / 'home/.codex', temp / 'workspace'
    config.mkdir(parents=True, exist_ok=True)

    def responder(request, count):
        if any(item.get('type') == 'function_call_output' for item in request['input']):
            return {'id': f'msg_{count}', 'type': 'message', 'role': 'assistant', 'status': 'completed',
                    'content': [{'type': 'output_text', 'text': 'DONE', 'annotations': []}]}
        return {'id': f'fc_{count}', 'type': 'function_call', 'call_id': f'call_{count}', 'name': 'exec_command',
                'arguments': json.dumps({'cmd': 'echo step'}), 'status': 'completed'}

    server = codex_transport.serve(directory, responder)
    (config / 'config.toml').write_text(
        'model = "offline-fixture"\nmodel_provider = "fixture"\napproval_policy = "never"\n[model_providers.fixture]\n'
        f'name = "Offline fixture"\nbase_url = "http://127.0.0.1:{server.server_port}/v1"\nwire_api = "responses"\n'
        'requires_openai_auth = false\n')
    (config / 'hooks.json').write_text(json.dumps({'hooks': register(hooks, state)}))
    env = {name: value for name, value in os.environ.items() if not name.endswith('_API_KEY')}
    text = printed(['codex', 'exec', '--json', '--ephemeral', '--skip-git-repo-check', '--sandbox', 'read-only',
                    '--dangerously-bypass-hook-trust', '--cd', str(workspace), 'Go.'],
                   env={**env, 'HOME': str(temp / 'home'), 'CODEX_HOME': str(config)})
    server.shutdown()
    asked = [json.loads(line)['body'] for line in (directory / 'requests.jsonl').read_text().splitlines()]
    results = [str(item['output']) for item in asked[-1]['input'] if item.get('type') == 'function_call_output']
    return len(asked) == 2 and len(results) == 1 and 'step\n' in results[0] and 'DONE' in text, f'{len(asked)} requests, results {results}'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--before', action='store_true')
    before, failed = parser.parse_args().before, False
    for client, run in (('claude', claude), ('codex', codex)):
        if not shutil.which(client):
            print(f'not run {client} is not installed')
            continue
        with tempfile.TemporaryDirectory(prefix='hook-guards-', ignore_cleanup_errors=True) as temporary:
            temp = Path(temporary)
            (temp / 'home').mkdir() if client == 'codex' else None
            (temp / 'workspace').mkdir() if client == 'codex' else None
            hooks = kit_hooks(client, temp / 'home')
            cases = [(state, state, hooks) for state in BROKEN]
            if before:
                bare = [(name, event, {**hook, 'command': re.sub(r'( 2>/dev/null)?; exit 0$', '', hook['command'])}) for name, event, hook in hooks]
                cases = [(f'{name}, missing', 'missing', [hook for hook in bare if hook[0] == name]) for name in dict.fromkeys(h[0] for h in bare)]
            for label, state, chosen in cases:
                start = time.time()
                went_on, seen = run(temp, chosen, state)
                failed |= not went_on
                print(f'{"went on" if went_on else "STOPPED"} {client}, {label}, {time.time() - start:.0f} s' + ('' if went_on else ': ' + seen[:330]), flush=True)
    return failed


if __name__ == '__main__':
    raise SystemExit(main())
