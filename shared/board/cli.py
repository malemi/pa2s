"""CLI logic for the PA²S shared local message board."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

from .presence import discover_all, prune_stale, touch_caller
from .router import (
    deliver_entry_inline,
    run_router_once,
    start_router,
    status_router,
    stop_router,
)
from .router_store import RouterStore
from .store import (
    AGENT_RUNTIMES,
    KINDS,
    RUNTIMES,
    BoardError,
    BoardStore,
    canonical_project,
    default_board_home,
    detect_actor,
)
from .watch import WaitOutputError, wait_for_entries

_INSTALL_ROOT = None
_ENTRY_PATH = None


def _add_routing_flags(subparser, *, include_target=True):
    if include_target:
        subparser.add_argument('--to-runtime', choices=RUNTIMES, help='Intended target runtime')
        subparser.add_argument('--to-session', help='Intended target session ID')
    subparser.add_argument('--max-hops', type=int, help='Causal hop ceiling for this thread (1..16, default 4)')
    subparser.add_argument('--max-tokens', type=int, help='Optional fail-closed token ceiling for target sessions')
    subparser.add_argument('--no-push', action='store_true', help='Write to board only without reactive delivery')
    subparser.add_argument('--ensure-router', action='store_true', help='Start dormant board router if not already running')


def _build_parser():
    parser = argparse.ArgumentParser(prog='board', description='PA²S client-agnostic shared local board')
    parser.add_argument('--board-home', help='Override board state directory (default PA2S_BOARD_HOME)')
    parser.add_argument('--project', help='Target project path (defaults to canonical Git repo root)')
    parser.add_argument('--all-projects', action='store_true', help='Query across all projects (read commands)')
    parser.add_argument('--runtime', choices=RUNTIMES, help='Explicit actor runtime when env detection is unavailable')
    parser.add_argument('--session-id', help='Explicit actor session identifier (1-128 printable non-whitespace chars)')
    parser.add_argument('--json', action='store_true', help='Emit structured JSON output')

    sub = parser.add_subparsers(dest='command')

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
    p_wait.add_argument('--since', type=int, default=None,
                        help='Return matching entries with sequence > N, at most 200 per call; go on from the last '
                             'sequence. With --for-me, only those this session has not received. Default: with '
                             '--for-me, the oldest entry this session has not received yet; otherwise the next new entries')
    p_wait.add_argument('--for-me', action='store_true',
                        help='Only match entries addressed to this session, and show it to the others as waiting')
    p_wait.add_argument('--kind', choices=KINDS, help='Filter by entry kind')
    p_wait.add_argument('--timeout', type=float, default=None, help='Optional timeout in seconds')
    p_wait.add_argument('--progress', action='store_true', help='Report waiting scope and deadline on stderr')

    p_pres = sub.add_parser('presence', help='Inspect, register, or prune live session presence')
    p_pres.add_argument('action', nargs='?', default='list', choices=('list', 'register', 'prune'),
                        help='Presence action (default: list)')
    p_pres.add_argument('--runtime-filter', choices=AGENT_RUNTIMES, help='Filter presence listing by runtime')
    p_pres.add_argument('--persist', action='store_true', help='Persist discovered live sessions into router.sqlite3')
    p_pres.add_argument('--wait-kind', choices=KINDS,
                        help='For list, report board-only readiness for the next entry of this kind')

    p_router = sub.add_parser('router', help='Manage the optional local board relay daemon')
    rsub = p_router.add_subparsers(dest='router_action', required=True)
    p_rstart = rsub.add_parser('start', help='Start the local board router daemon')
    p_rstart.add_argument('--max-project-tokens', type=int, default=None,
                          help='Optional fail-closed token ceiling for target sessions')
    p_rstart.add_argument('--foreground', action='store_true', help='Run router in foreground')
    p_rstart.add_argument('--ready-fd', type=int, default=None, help=argparse.SUPPRESS)
    rsub.add_parser('status', help='Show board router daemon status without creating files')
    rsub.add_parser('stop', help='Stop the running board router daemon cleanly')
    p_ronce = rsub.add_parser('run-once', help='Execute one deterministic router pass')
    p_ronce.add_argument('--max-project-tokens', type=int, default=None,
                         help='Optional fail-closed token ceiling for target sessions')

    p_deliv = sub.add_parser('deliveries', help='List recorded peer delivery receipts')
    p_deliv.add_argument('--entry-id', help='Filter receipts by board entry ID')
    p_deliv.add_argument('--state', help='Filter receipts by delivery state')
    p_deliv.add_argument('--limit', type=int, default=50, help='Maximum delivery rows (1..500)')

    sub.add_parser('active', help='List active claims, HOLDs, VETOes, and open questions')
    sub.add_parser('status', help='Show board summary, store status and waiting sessions')
    for command in (*sub.choices.values(), *rsub.choices.values()):
        command.add_argument('--json', action='store_true', default=argparse.SUPPRESS,
                             help='Emit structured JSON output')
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
    deliv = ''
    if isinstance(item.get('delivery'), dict) and item['delivery'].get('state'):
        deliv = f" [delivery={item['delivery']['state']}]"
    return (
        f"#{item['sequence']} {item['id']} {item['kind'].upper()}{scope}{ref}{target}{deliv} "
        f"({item['runtime']}:{item['session_id']} via {item['attribution_source']}): {item['body']}"
    )


def _print_result(result, as_json, command, extra=None):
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
            print('(no message for this session yet; run the same command again to keep waiting)' if extra == 'unread'
                  else f"(wait timed out at sequence #{result['last_sequence']})")
            return
        for item in result.get('entries', []):
            print(_format_entry(item))
    elif command == 'presence':
        if extra == 'register':
            print(
                f"registered {result['runtime']}:{result['session_id']} "
                f"(project={result['project_root']}, endpoint={'yes' if result.get('has_endpoint') else 'no'})"
            )
            return
        if extra == 'prune':
            print(
                f"pruned presence={len(result.get('removed_presence', []))} "
                f"wait_leases={result.get('removed_leases', 0)}"
            )
            return
        if not result:
            print('(no live or registered sessions)')
            return
        for item in result:
            wait = ''
            if 'board_wait_ready' in item:
                ready = item['board_wait_ready']
                wait = ' board-wait=' + ('unavailable' if ready is None else 'yes' if ready else 'no')
            print(
                f"{item['runtime']}:{item['session_id']} status={item.get('live_status') or item.get('state')} "
                f"push={'yes' if item.get('can_accept_input') else 'no'} "
                f"endpoint={'yes' if item.get('has_endpoint') else 'no'} "
                f"project={item.get('project_root') or '-'}{wait}"
            )
    elif command == 'router':
        if extra == 'status':
            if result.get('running'):
                print(f"running pid={result['pid']}")
            else:
                print('stopped' + (' (stale router.json detected)' if result.get('stale') else ''))
        elif extra == 'stop':
            if result.get('stopped'):
                print(f"stopped pid={result.get('pid')}")
            elif result.get('stale_cleaned'):
                print('cleaned stale router.json')
            else:
                print('already stopped')
        elif extra == 'start':
            print(f"board router started pid={result.get('pid')} backend={result.get('backend', '-')}")
        else:
            print(
                f"router pass: processed={result.get('processed_entries', 0)} "
                f"deliveries={len(result.get('deliveries', []))} "
                f"reconciled={len(result.get('reconciled', []))} "
                f"last_sequence={result.get('last_sequence', 0)}"
            )
    elif command == 'deliveries':
        if not result:
            print('(no delivery records)')
            return
        for item in result:
            err = f" err={item['last_error']}" if item.get('last_error') else ''
            print(
                f"{item['entry_id']} -> {item['target_runtime']}:{item['target_session_id']} "
                f"state={item['state']} via={item['via']} attempts={item['attempts']}{err}"
            )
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
        waiting = result['waiting_sessions']
        print('Sessions waiting for a message: ' + (
            f"unknown. {result['waiting_sessions_unknown']}" if waiting is None
            else ', '.join(f"{item['runtime']}:{item['session_id']}" for item in waiting) or 'none'
        ))
    else:
        print(_format_entry(result))


def _publish_wait_result(result, as_json):
    """Write all wait output, distinguishing a proven zero-byte error from partial output."""
    sent = 0
    try:
        text = (json.dumps({'ok': True, 'result': result}, allow_nan=False) if as_json
                else '\n'.join(_format_entry(item) for item in result['entries']))
        payload = memoryview((text + '\n').encode(sys.stdout.encoding or 'utf-8', sys.stdout.errors or 'strict'))
        sys.stdout.flush()
        fd = sys.stdout.fileno()
        while sent < len(payload):
            written = os.write(fd, payload[sent:sent + 4096])
            if written <= 0:
                raise OSError('stdout made no write progress')
            sent += written
        sys.stdout.flush()
    except (OSError, ValueError) as error:
        detail = 'partial wait output; inspect board history' if sent else 'wait output failed before writing any bytes; retry'
        raise WaitOutputError(f'{detail}: {error}', partial=bool(sent)) from error


def _wait_progress(cursor, deadline, project, runtime, session_id, kind):
    remaining = 'no deadline' if deadline is None else f'deadline in {max(0.0, deadline - time.monotonic()):.3g}s'
    recipient = f'{runtime}:{session_id}' if runtime else 'any'
    wanted = 'the oldest entry this session has not received' if cursor is None else f'board entries after #{cursor}'
    print(f'Waiting for {wanted} (project={project or "all"}, '
          f'kind={kind or "any"}, recipient={recipient}, {remaining}).', file=sys.stderr, flush=True)


def _maybe_touch_read_caller(board_home, args, project):
    """Refresh caller presence only when router.sqlite3 already exists (never creates files)."""
    if project is None:
        return
    try:
        rt, sid, _src = detect_actor(args.runtime, args.session_id)
    except BoardError:
        return
    try:
        touch_caller(
            board_home, rt, sid, project,
            create_if_missing=False, install_root=_INSTALL_ROOT,
        )
    except (BoardError, OSError, sqlite3.Error):
        pass


def _waiting_sessions(board_home, project):
    """Sessions with a live wait on this project. None when that cannot be known, and then the reason."""
    root = Path(board_home or default_board_home()).expanduser()
    # A client's sandbox shows the board read-only and hides the processes outside it.
    sandbox = root.exists() and not os.access(root, os.W_OK)
    hidden = "This client's sandbox hides the other sessions. Run this command again outside the sandbox."
    try:
        with RouterStore(board_home, read_only=True) as rstore:
            found = rstore.matching_waiter_details(project, None, None)
            if not found and sandbox and rstore.has_unexpired_wait(project):
                return None, hidden
            return found, None
    except (BoardError, OSError, sqlite3.Error) as error:
        return None, hidden if sandbox else f'The wait records cannot be read: {error}'


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = 'status'
    read_commands = ('feed', 'active', 'status', 'wait', 'deliveries')
    is_read = args.command in read_commands or (args.command == 'presence' and args.action == 'list')

    try:
        if args.all_projects and not is_read:
            raise BoardError(
                '--all-projects is valid only for read commands (feed, active, status, wait, deliveries, presence list)'
            )

        if args.command == 'router':
            if args.router_action == 'status':
                result = status_router(args.board_home)
            elif args.router_action == 'stop':
                result = stop_router(args.board_home)
            elif args.router_action == 'start':
                if args.foreground:
                    out = start_router(
                        args.board_home,
                        max_project_tokens=args.max_project_tokens,
                        foreground=True,
                        ready_fd=args.ready_fd,
                        entry_path=_ENTRY_PATH,
                        install_root=_INSTALL_ROOT,
                    )
                    return int(out.get('exit_code', 0))
                result = start_router(
                    args.board_home,
                    max_project_tokens=args.max_project_tokens,
                    foreground=False,
                    entry_path=_ENTRY_PATH,
                    install_root=_INSTALL_ROOT,
                )
            else:
                result = run_router_once(
                    args.board_home,
                    max_project_tokens=args.max_project_tokens,
                    install_root=_INSTALL_ROOT,
                )
            _print_result(result, args.json, 'router', extra=args.router_action)
            return 0

        if args.command == 'presence':
            if args.wait_kind is not None and args.action != 'list':
                raise BoardError('--wait-kind is valid only for presence list')
            if args.action == 'prune':
                result = prune_stale(args.board_home, install_root=_INSTALL_ROOT)
            elif args.action == 'register':
                project = canonical_project(args.project)
                runtime, session_id, _source = detect_actor(args.runtime, args.session_id)
                result = touch_caller(
                    args.board_home, runtime, session_id, project,
                    create_if_missing=True, install_root=_INSTALL_ROOT, capture_baseline=True,
                )
                if result is None:
                    raise BoardError(f'runtime {runtime!r} cannot register agent presence')
            else:
                project = None if args.all_projects else canonical_project(args.project)
                result = discover_all(
                    args.board_home,
                    project_root=project,
                    runtime=args.runtime_filter,
                    install_root=_INSTALL_ROOT,
                    persist=bool(args.persist),
                    wait_kind=args.wait_kind,
                )
            _print_result(result, args.json, 'presence', extra=args.action)
            return 0

        if args.command == 'deliveries':
            if args.limit < 1 or args.limit > 500:
                raise BoardError('limit must be in 1..500')
            project = None if args.all_projects else canonical_project(args.project)
            states = [args.state] if args.state else None
            with RouterStore(args.board_home, read_only=True) as rstore:
                result = rstore.list_deliveries(
                    project_root=project,
                    entry_id=args.entry_id,
                    states=states,
                    limit=args.limit,
                )
            _print_result(result, args.json, 'deliveries')
            return 0

        ref_only = args.command in ('lift', 'reply')
        if ref_only:
            project = canonical_project(args.project) if args.project is not None else None
        else:
            project = None if args.all_projects else canonical_project(args.project)

        if args.command == 'wait':
            runtime, session_id = None, None
            if args.for_me:
                runtime, session_id, _source = detect_actor(args.runtime, args.session_id)
                if project is not None:
                    try:
                        touch_caller(
                            args.board_home, runtime, session_id, project,
                            create_if_missing=True, install_root=_INSTALL_ROOT,
                        )
                    except (BoardError, OSError, sqlite3.Error):
                        pass
            result = wait_for_entries(
                args.board_home,
                project=project,
                since_seq=args.since,
                for_me=args.for_me,
                runtime=runtime,
                session_id=session_id,
                kind=args.kind,
                timeout=args.timeout,
                publish=(lambda result: _publish_wait_result(result, args.json)) if args.for_me else None,
                progress=(lambda cursor, deadline: _wait_progress(
                    cursor, deadline, project, runtime, session_id, args.kind)) if args.progress else None,
            )
            if args.for_me and not result['timed_out']:
                return 0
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
                    result['waiting_sessions'], unknown = _waiting_sessions(args.board_home, project)
                    if unknown:
                        result['waiting_sessions_unknown'] = unknown
            _maybe_touch_read_caller(args.board_home, args, project)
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
            entry_project = result.get('project_root') or project
            if entry_project is not None:
                try:
                    touch_caller(
                        args.board_home, runtime, session_id, entry_project,
                        create_if_missing=True, install_root=_INSTALL_ROOT,
                    )
                except (BoardError, OSError, sqlite3.Error):
                    pass
            if args.command in ('post', 'question', 'reply', 'handoff'):
                try:
                    deliv = deliver_entry_inline(
                        args.board_home,
                        result,
                        ensure_router=bool(getattr(args, 'ensure_router', False)),
                        install_root=_INSTALL_ROOT,
                        entry_path=_ENTRY_PATH,
                    )
                except Exception as exc:
                    deliv = {'state': 'pending_relay', 'last_error': str(exc)}
                if deliv is not None:
                    result = dict(result, delivery=deliv)

        unread = args.command == 'wait' and args.for_me and args.since is None
        _print_result(result, args.json, args.command, extra='unread' if unread else None)
        return 0
    except WaitOutputError as error:
        print(f'board: {error}', file=sys.stderr)
        return 1
    except (BoardError, sqlite3.Error, OSError, ValueError) as error:
        if args.json:
            print(json.dumps({'ok': False, 'error': str(error)}))
        else:
            print(f'board: {error}', file=sys.stderr)
        return 1
