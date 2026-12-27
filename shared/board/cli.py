"""CLI logic for the PA²S shared local message board."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys

from .store import (
    KINDS,
    RUNTIMES,
    BoardError,
    BoardStore,
    canonical_project,
    detect_actor,
)
from .watch import wait_for_entries

_INSTALL_ROOT = None
_ENTRY_PATH = None


def _add_routing_flags(subparser, *, include_target=True):
    if include_target:
        subparser.add_argument('--to-runtime', choices=RUNTIMES, help='Intended target runtime')
        subparser.add_argument('--to-session', help='Intended target session ID')
    subparser.add_argument('--max-hops', type=int, help='Causal hop ceiling for this thread (1..16, default 4)')
    subparser.add_argument('--max-tokens', type=int, help='Optional fail-closed token ceiling for target sessions')
    subparser.add_argument('--no-push', action='store_true', help='Write to board only without reactive delivery')


def _build_parser():
    parser = argparse.ArgumentParser(prog='board', description='PA²S client-agnostic shared local board')
    parser.add_argument('--board-home', help='Override board state directory (default PA2S_BOARD_HOME / MRCALL_KIT_BOARD_HOME)')
    parser.add_argument('--project', help='Target project path (defaults to canonical Git repo root)')
    parser.add_argument('--all-projects', action='store_true', help='Query across all projects (read commands)')
    parser.add_argument('--runtime', choices=RUNTIMES, help='Explicit actor runtime when env detection is unavailable')
    parser.add_argument('--session-id', help='Explicit actor session identifier (1-128 printable non-whitespace chars)')
    parser.add_argument('--json', action='store_true', help='Emit structured JSON output')

    sub = parser.add_subparsers(dest='command', required=True)

    p_post = sub.add_parser('post', help='Post a message to the shared board')
    p_post.add_argument('--scope', help='Optional scope key')
    p_post.add_argument('--ref', help='Optional referenced board entry ID')
    _add_routing_flags(p_post)
    p_post.add_argument('body', help='Message body')

    p_claim = sub.add_parser('claim', help='Claim a scope key for coordination')
    p_claim.add_argument('scope', help='Scope key (e.g. file path or milestone)')
    p_claim.add_argument('--reason', default='', help='Reason or note (required with --force)')
    p_claim.add_argument('--force', action='store_true', help='Override another active claim with a logged reason')

    p_rel = sub.add_parser('release', help='Release an active scope claim')
    p_rel.add_argument('scope', help='Scope key to release')
    p_rel.add_argument('--reason', default='', help='Release note (required with --force)')
    p_rel.add_argument('--force', action='store_true', help='Force-release another session claim with a reason')

    p_ho = sub.add_parser('handoff', help='Publish a handoff pointer to the shared board')
    p_ho.add_argument('body', help='Handoff summary')
    p_ho.add_argument('--to-runtime', choices=RUNTIMES, help='Intended target runtime')
    p_ho.add_argument('--to-session', help='Intended target session ID')
    p_ho.add_argument('--recall-ref', help='Optional recall session/message reference')
    p_ho.add_argument('--scope', help='Optional scope key')
    _add_routing_flags(p_ho, include_target=False)

    p_hold = sub.add_parser('hold', help='Raise an advisory HOLD marker')
    p_hold.add_argument('--scope', default='project', help='Scope key (default: project)')
    p_hold.add_argument('reason', help='Why work should pause')

    p_veto = sub.add_parser('veto', help='Raise a hard VETO marker (blocks supervision interventions)')
    p_veto.add_argument('--scope', default='project', help='Scope key (default: project)')
    p_veto.add_argument('reason', help='Why supervision interventions must be blocked')

    p_lift = sub.add_parser('lift', help='Lift an active HOLD or VETO marker')
    p_lift.add_argument('ref_id', help='Entry ID of the HOLD or VETO to lift')
    p_lift.add_argument('reason_pos', nargs='?', help='Reason for lifting the marker')
    p_lift.add_argument('--reason', dest='reason_opt', help='Reason for lifting the marker')

    p_q = sub.add_parser('question', help='Post a board coordination question')
    p_q.add_argument('--scope', help='Optional scope key')
    _add_routing_flags(p_q)
    p_q.add_argument('body', help='Question text')

    p_r = sub.add_parser('reply', help='Reply to a board question, message, handoff, or reply')
    p_r.add_argument('ref_id', help='Referenced entry ID')
    _add_routing_flags(p_r)
    p_r.add_argument('body', help='Reply text')

    p_feed = sub.add_parser('feed', help='Read recent board entries')
    p_feed.add_argument('--kind', choices=KINDS, help='Filter by entry kind')
    p_feed.add_argument('--since', type=int, default=0, help='Return entries with sequence > N')
    p_feed.add_argument('--limit', type=int, default=50, help='Maximum entries (1..1000)')

    p_wait = sub.add_parser('wait', help='Wait at zero tokens via OS watcher for new board entries')
    p_wait.add_argument('--since', type=int, default=None, help='Wait for entries with sequence > N (default: current max)')
    p_wait.add_argument('--for-me', action='store_true', help='Only match entries addressed to this session and register a wait lease')
    p_wait.add_argument('--kind', choices=KINDS, help='Filter by entry kind')
    p_wait.add_argument('--timeout', type=float, default=None, help='Optional timeout in seconds')

    sub.add_parser('active', help='List active claims, HOLDs, VETOes, and open questions')
    sub.add_parser('status', help='Show board summary and store status')
    return parser


def _format_entry(item):
    scope = f" [{item['scope_key']}]" if item.get('scope_key') else ''
    ref = f" -> {item['ref_id']}" if item.get('ref_id') else ''
    meta = item.get('metadata') or {}
    target = ''
    if meta.get('to_runtime') or meta.get('to_session'):
        to_rt = meta.get('to_runtime') or '*'
        to_sid = f":{meta['to_session']}" if meta.get('to_session') else ''
        target = f' @{to_rt}{to_sid}'
    return (
        f"#{item['sequence']} {item['id']} {item['kind'].upper()}{scope}{ref}{target} "
        f"({item['runtime']}:{item['session_id']} via {item['attribution_source']}): {item['body']}"
    )


def _print_result(result, as_json, command):
    if as_json:
        print(json.dumps({'ok': True, 'result': result}, allow_nan=False))
        return
    if command == 'feed':
        if not result:
            print('(no board entries)')
            return
        for item in result:
            print(_format_entry(item))
    elif command == 'wait':
        if result.get('timed_out'):
            print(f"(wait timed out at sequence #{result['last_sequence']})")
            return
        for item in result.get('entries', []):
            print(_format_entry(item))
    elif command == 'active':
        for label, key in (
            ('Claims', 'active_claims'),
            ('HOLDs', 'active_holds'),
            ('VETOes', 'active_vetoes'),
            ('Open questions', 'open_questions'),
        ):
            print(f'{label}: {len(result[key])}')
            for item in result[key]:
                print('  ' + _format_entry(item))
    elif command == 'status':
        print(f"Store: {result['path']} ({'present' if result['exists'] else 'absent'})")
        if result['project']:
            print(f"Project: {result['project']}")
        print(
            f"Entries: {result['total_entries']} | Claims: {len(result['active_claims'])} | "
            f"HOLDs: {len(result['active_holds'])} | VETOes: {len(result['active_vetoes'])} | "
            f"Open questions: {len(result['open_questions'])}"
        )
    else:
        print(_format_entry(result))


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)
    read_commands = ('feed', 'active', 'status', 'wait')
    is_read = args.command in read_commands

    try:
        if args.all_projects and not is_read:
            raise BoardError('--all-projects is valid only for read commands (feed, active, status, wait)')
        ref_only = args.command in ('lift', 'reply')
        if ref_only:
            project = canonical_project(args.project) if args.project is not None else None
        else:
            project = None if args.all_projects else canonical_project(args.project)
        if args.command == 'wait':
            runtime, session_id = None, None
            if args.for_me:
                runtime, session_id, _source = detect_actor(args.runtime, args.session_id)
            result = wait_for_entries(
                args.board_home,
                project=project,
                since_seq=args.since,
                for_me=args.for_me,
                runtime=runtime,
                session_id=session_id,
                kind=args.kind,
                timeout=args.timeout,
            )
        elif is_read:
            with BoardStore(args.board_home, read_only=True) as store:
                if args.command == 'feed':
                    result = store.feed(project=project, kind=args.kind, since_seq=args.since, limit=args.limit)
                elif args.command == 'active':
                    st = store.status(project=project)
                    result = {
                        'project': project,
                        'active_claims': st['active_claims'],
                        'active_holds': st['active_holds'],
                        'active_vetoes': st['active_vetoes'],
                        'open_questions': st['open_questions'],
                    }
                else:
                    result = store.status(project=project)
        else:
            runtime, session_id, source = detect_actor(args.runtime, args.session_id)
            deliver = 'none' if getattr(args, 'no_push', False) else None
            with BoardStore(args.board_home, read_only=False) as store:
                if args.command == 'post':
                    result = store.post(
                        project, runtime, session_id, args.body,
                        scope_key=args.scope, ref_id=args.ref, attribution_source=source,
                        target_runtime=args.to_runtime, target_session_id=args.to_session,
                        max_hops=args.max_hops, max_tokens=args.max_tokens, deliver=deliver,
                    )
                elif args.command == 'claim':
                    result = store.claim(
                        project, runtime, session_id, args.scope,
                        args.reason, force=args.force, attribution_source=source,
                    )
                elif args.command == 'release':
                    result = store.release(
                        project, runtime, session_id, args.scope,
                        args.reason, force=args.force, attribution_source=source,
                    )
                elif args.command == 'handoff':
                    result = store.handoff(
                        project, runtime, session_id, args.body,
                        target_runtime=args.to_runtime, target_session_id=args.to_session,
                        recall_ref=args.recall_ref, scope_key=args.scope, attribution_source=source,
                        max_hops=args.max_hops, max_tokens=args.max_tokens, deliver=deliver,
                    )
                elif args.command == 'hold':
                    result = store.hold(
                        project, runtime, session_id, args.reason,
                        scope_key=args.scope, attribution_source=source,
                    )
                elif args.command == 'veto':
                    result = store.veto(
                        project, runtime, session_id, args.reason,
                        scope_key=args.scope, attribution_source=source,
                    )
                elif args.command == 'lift':
                    if args.reason_pos and args.reason_opt:
                        raise BoardError('pass lift reason either positionally or via --reason, not both')
                    lift_reason = args.reason_opt if args.reason_opt is not None else args.reason_pos
                    result = store.lift(
                        runtime, session_id, args.ref_id, lift_reason,
                        attribution_source=source, project_root=project,
                    )
                elif args.command == 'question':
                    result = store.question(
                        project, runtime, session_id, args.body,
                        scope_key=args.scope, attribution_source=source,
                        target_runtime=args.to_runtime, target_session_id=args.to_session,
                        max_hops=args.max_hops, max_tokens=args.max_tokens, deliver=deliver,
                    )
                elif args.command == 'reply':
                    result = store.reply(
                        runtime, session_id, args.ref_id, args.body,
                        attribution_source=source, project_root=project,
                        target_runtime=args.to_runtime, target_session_id=args.to_session,
                        max_hops=args.max_hops, max_tokens=args.max_tokens, deliver=deliver,
                    )
        _print_result(result, args.json, args.command)
        return 0
    except (BoardError, sqlite3.Error, OSError, ValueError) as error:
        if args.json:
            print(json.dumps({'ok': False, 'error': str(error)}))
        else:
            print(f'board: {error}', file=sys.stderr)
        return 1
