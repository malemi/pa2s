#!/usr/bin/env python3
"""End-to-end native verification suite for Antigravity CLI (`agy`) integration in mrcall-ai-kit.

Exercises real `agy` CLI/PTY behavior exclusively inside isolated homes under `/tmp/`
(default `/tmp/agy-probes/m3`), sourcing credentials strictly from a disposable
`--auth-home` / `AGY_PROBE_AUTH_HOME` outside live `$HOME` and never reading or
mutating live `$HOME`.

Run all cases:
    python3 tests/memory_agy_native.py --auth-home /tmp/agy-probes/auth-home

Run a single case:
    python3 tests/memory_agy_native.py --auth-home /tmp/agy-probes/auth-home --case mid_turn_auto_compact_strict
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import pwd
import re
import select
import shutil
import signal
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import uuid

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / 'shared'))
from memory import checkpoint, store  # noqa: E402


ALL_CASES = (
    'install_activate_uninstall',
    'project_harness',
    'roles_and_subagents',
    'pre_and_post_hook_import',
    'pty_interactive_rename_and_compact',
    'mid_turn_auto_compact_strict',
    'stop_import_without_continuation',
    'ai_new_and_ai_resume_round_trip',
)


def _clean_ansi(raw_bytes: bytes) -> str:
    text = raw_bytes.decode('utf-8', errors='replace')
    text = re.sub(r'\x1b\[[0-9;?<>]*[a-zA-Z]', ' ', text)
    text = re.sub(r'\x1b\][^\x07]*\x07', ' ', text)
    return text


def _real_user_home() -> Path:
    """Return the OS account home directory without reading live-home files or trusting HOME."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


def _ensure_outside_live_home(path: Path | str, label: str) -> Path:
    """Resolve a path component-by-component without suppressing kernel traversal errors."""
    real_home = _real_user_home()
    raw_str = os.path.expanduser(os.fspath(path))
    is_abs = raw_str.startswith('/')
    cur = Path('/') if is_abs else Path.cwd().resolve()
    if cur == real_home or cur.is_relative_to(real_home):
        raise RuntimeError(f'Refusing {label} inside live user home {real_home}: {cur}')
    todo = [p for p in raw_str.split('/') if p != '']
    if raw_str.endswith('/') and bool(raw_str.rstrip('/')):
        todo.append('.')
    hops = 0
    missing = False
    while todo:
        part = todo.pop(0)
        if part == '.':
            if not missing:
                dot_path = os.path.join(os.fspath(cur), '.')
                try:
                    os.lstat(dot_path)
                except (PermissionError, NotADirectoryError, FileNotFoundError) as exc:
                    raise RuntimeError(f'Refusing {label} under inaccessible path {dot_path}: {exc}') from exc
            continue
        if part == '..':
            if missing:
                raise RuntimeError(f'Refusing {label} traversing .. past missing path {cur}')
            dotdot_path = os.path.join(os.fspath(cur), '..')
            try:
                os.lstat(dotdot_path)
            except (PermissionError, NotADirectoryError, FileNotFoundError) as exc:
                raise RuntimeError(f'Refusing {label} under inaccessible path {dotdot_path}: {exc}') from exc
            cur = cur.parent
            if cur == real_home or cur.is_relative_to(real_home):
                raise RuntimeError(f'Refusing {label} inside live user home {real_home}: {cur}')
            continue
        nxt = cur / part
        if nxt == real_home or nxt.is_relative_to(real_home):
            raise RuntimeError(f'Refusing {label} inside live user home {real_home}: {nxt}')
        if missing:
            cur = nxt
            continue
        try:
            st = os.lstat(nxt)
        except FileNotFoundError:
            missing = True
            cur = nxt
            continue
        except (PermissionError, NotADirectoryError) as exc:
            raise RuntimeError(f'Refusing {label} under inaccessible path {nxt}: {exc}') from exc
        if stat.S_ISLNK(st.st_mode):
            hops += 1
            if hops > 40:
                raise RuntimeError(f'Refusing {label} with symlink loop at {nxt}')
            try:
                target_str = os.readlink(nxt)
            except PermissionError as exc:
                raise RuntimeError(f'Refusing {label} under inaccessible symlink {nxt}: {exc}') from exc
            t_parts = [p for p in target_str.split('/') if p != '']
            if target_str.endswith('/') and bool(target_str.rstrip('/')):
                t_parts.append('.')
            if target_str.startswith('/'):
                cur = Path('/')
            todo = t_parts + todo
        else:
            cur = nxt
    if cur == real_home or cur.is_relative_to(real_home):
        raise RuntimeError(f'Refusing {label} inside live user home {real_home}: {cur}')
    return cur


def _resolve_out_dir(out_dir_arg: str) -> Path:
    """Validate and resolve --out-dir outside live $HOME before creating any directory."""
    if not isinstance(out_dir_arg, str) or not out_dir_arg.strip():
        raise RuntimeError('Output directory must not be empty.')
    return _ensure_outside_live_home(out_dir_arg.strip(), 'output dir')


def _validate_output_target(path: Path, label: str) -> Path:
    """Reject symlinks and any destination inside live $HOME before creating or writing it."""
    try:
        is_sym = path.is_symlink()
    except (PermissionError, NotADirectoryError) as exc:
        raise RuntimeError(f'Refusing {label} under inaccessible path {path}: {exc}') from exc
    if is_sym:
        raise RuntimeError(f'Refusing symlinked {label}: {path}')
    return _ensure_outside_live_home(path, label)


def _write_atomic_text(path: Path, text: str) -> None:
    """Validate destination and replace atomically so pre-existing hard links are never truncated."""
    _validate_output_target(path, path.name)
    _validate_output_target(path.parent, 'output dir')
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            'w',
            dir=path.parent,
            prefix=f'.{path.name}.',
            suffix='.tmp',
            encoding='utf-8',
            delete=False,
        ) as fh:
            tmp_path = fh.name
            fh.write(text)
            fh.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _find_auth_token_files(auth_home: Path) -> tuple[Path | None, list[tuple[str, Path]]]:
    """Return `(resolved_cred_dir, [(filename, resolved_path), ...])` outside live $HOME."""
    auth_home = _ensure_outside_live_home(auth_home, 'auth home')
    gemini_dir = auth_home / '.gemini'
    if gemini_dir.is_symlink() or gemini_dir.exists():
        _ensure_outside_live_home(gemini_dir, 'auth directory')
    for base in (auth_home / '.gemini' / 'antigravity-cli', auth_home):
        if base.is_symlink() or base.exists():
            resolved_base = _ensure_outside_live_home(base, 'auth directory')
            if resolved_base.is_dir():
                matches: list[tuple[str, Path]] = []
                for p in sorted(resolved_base.glob('antigravity-oauth-token*')):
                    resolved_p = _ensure_outside_live_home(p, 'credential file')
                    if resolved_p.is_file():
                        matches.append((p.name, resolved_p))
                if matches:
                    return resolved_base, matches
    return None, []


def _resolve_installation_id_file(cred_dir: Path) -> Path | None:
    """Validate `installation_id` if present/symlinked and return its resolved file path."""
    id_src = cred_dir / 'installation_id'
    if id_src.is_symlink() or id_src.exists():
        resolved_id = _ensure_outside_live_home(id_src, 'installation_id')
        if resolved_id.is_file():
            return resolved_id
    return None


def _resolve_auth_home(auth_home_arg: str | None) -> Path:
    """Resolve and validate a disposable Antigravity auth home strictly outside live $HOME."""
    raw = auth_home_arg if auth_home_arg is not None else os.environ.get('AGY_PROBE_AUTH_HOME')
    if not isinstance(raw, str) or not raw.strip():
        raise RuntimeError(
            'Missing disposable Antigravity auth home. Provision one outside $HOME via '
            '`mkdir -p /tmp/agy-probes/auth-home && HOME=/tmp/agy-probes/auth-home agy login` '
            'and pass --auth-home or AGY_PROBE_AUTH_HOME.'
        )
    resolved = _ensure_outside_live_home(raw.strip(), 'auth home')
    cred_dir, token_files = _find_auth_token_files(resolved)
    if not token_files or cred_dir is None:
        raise RuntimeError(
            f'Missing antigravity-oauth-token* credentials in disposable auth home {resolved}. '
            f'Sign in first via `HOME={resolved} agy login`.'
        )
    _resolve_installation_id_file(cred_dir)
    return resolved


_ISOLATED_EXACT_VARS = frozenset({
    'BASH_ENV',
    'ENV',
    'CDPATH',
    'GLOBIGNORE',
    'ZDOTDIR',
    'PROMPT_COMMAND',
    'IFS',
    'FPATH',
    'SHELLOPTS',
    'BASHOPTS',
    'INPUTRC',
    'HISTFILE',
    'PYTHONSTARTUP',
    'PYTHONPATH',
    'PYTHONUSERBASE',
    'PYTHONHOME',
})
_ISOLATED_PREFIXES = (
    'ANTIGRAVITY_',
    'MRCALL_KIT_',
    'GIT_',
    'AGY_PROBE_',
    'BASH_FUNC_',
    'CODEX_',
    'CLAUDE_',
    'OPENCODE_',
)


def _isolated_env(home_dir: Path, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    tmp_dir = home_dir / '.tmp'
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = {
        k: v for k, v in os.environ.items()
        if k not in _ISOLATED_EXACT_VARS
        and not any(k.startswith(prefix) for prefix in _ISOLATED_PREFIXES)
    }
    env.update({
        'HOME': str(home_dir),
        'XDG_CONFIG_HOME': str(home_dir / '.config'),
        'XDG_CACHE_HOME': str(home_dir / '.cache'),
        'XDG_DATA_HOME': str(home_dir / '.local' / 'share'),
        'XDG_STATE_HOME': str(home_dir / '.local' / 'state'),
        'TMPDIR': str(tmp_dir),
        'TEMP': str(tmp_dir),
        'TMP': str(tmp_dir),
        'MRCALL_KIT_HOME': str(home_dir / '.config' / 'mrcall-ai-kit'),
        'MRCALL_KIT_MEMORY_HOME': str(home_dir / '.local' / 'share' / 'mrcall-ai-kit' / 'memory'),
        'CODEX_HOME': str(home_dir / '.codex'),
        'CLAUDE_CONFIG_DIR': str(home_dir / '.claude'),
        'GIT_CONFIG_GLOBAL': '/dev/null',
        'GIT_CONFIG_NOSYSTEM': '1',
        'TERM': 'xterm-256color',
    })
    if extra_env:
        env.update(extra_env)
    return env


def _prepare_probe_home(home_dir: Path, workspaces: list[Path], auth_home: Path) -> Path:
    cred_dir, token_files = _find_auth_token_files(auth_home)
    if not token_files or cred_dir is None:
        raise RuntimeError(f'Missing Antigravity credentials in disposable auth home {auth_home}')
    id_src = _resolve_installation_id_file(cred_dir)
    agy_state = home_dir / '.gemini' / 'antigravity-cli'
    (agy_state / 'cache').mkdir(parents=True, exist_ok=True)
    (home_dir / '.gemini' / 'config').mkdir(parents=True, exist_ok=True)
    for token_name, token_src in token_files:
        dst = agy_state / token_name
        shutil.copy2(token_src, dst)
        os.chmod(dst, 0o600)
    if id_src is not None:
        shutil.copy2(id_src, agy_state / 'installation_id')
    else:
        (agy_state / 'installation_id').write_text(str(uuid.uuid4()), encoding='utf-8')
    (agy_state / 'settings.json').write_text(
        json.dumps({'trustedWorkspaces': [str(w) for w in workspaces]}, indent=2) + '\n',
        encoding='utf-8',
    )
    (agy_state / 'cache' / 'onboarding.json').write_text(
        json.dumps({'onboardingComplete': True}, indent=2) + '\n',
        encoding='utf-8',
    )
    return agy_state


def _init_git_repo(repo_dir: Path, env: dict[str, str], with_doc_profile: bool = True) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(repo_dir)], env=env, check=True)
    subprocess.run(['git', '-C', str(repo_dir), 'config', 'user.email', 'probe@example.com'], env=env, check=True)
    subprocess.run(['git', '-C', str(repo_dir), 'config', 'user.name', 'Probe'], env=env, check=True)
    cfg_check = subprocess.run(
        ['git', '-C', str(repo_dir), 'config', '--show-origin', '--list'],
        env=env, capture_output=True, text=True, check=True,
    )
    assert str(_real_user_home()) not in cfg_check.stdout, f'Inherited live git config: {cfg_check.stdout}'
    if with_doc_profile:
        (repo_dir / 'docs').mkdir(exist_ok=True)
        (repo_dir / 'docs' / '.doc-profile').write_text('v9\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(repo_dir), 'add', 'docs/.doc-profile'], env=env, check=True)
        subprocess.run(['git', '-C', str(repo_dir), 'commit', '-q', '-m', 'init'], env=env, check=True)
    else:
        (repo_dir / 'README.md').write_text('# Probe Repo\n', encoding='utf-8')
        subprocess.run(['git', '-C', str(repo_dir), 'add', 'README.md'], env=env, check=True)
        subprocess.run(['git', '-C', str(repo_dir), 'commit', '-q', '-m', 'init'], env=env, check=True)


def _run_install(env: dict[str, str], environment: str, features: str, mode: str = 'copy',
                 on_exist: str = 'overwrite') -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            str(REPO_ROOT / 'install.sh'),
            '--environment', environment,
            '--features', features,
            '--mode', mode,
            '--on-exist', on_exist,
            '--yes',
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def _run_uninstall(env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(REPO_ROOT / 'uninstall.sh'), '--yes'],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def _run_recall(env: dict[str, str], argv: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    recall_bin = Path(env['MRCALL_KIT_HOME']) / 'recall'
    return subprocess.run(
        ['python3', str(recall_bin), *argv],
        env=env,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=check,
    )


def _install_observer_hook(home_dir: Path, log_path: Path) -> Path:
    observer = home_dir / 'probe_hook_observer.py'
    observer.write_text(
        f'''#!/usr/bin/env python3
import json, pathlib, sys
log_path = pathlib.Path({str(log_path)!r})
payload = json.loads(sys.stdin.read() or "{{}}")
ev = payload.get("hookEventName", sys.argv[1] if len(sys.argv) > 1 else "?")
tp = payload.get("transcriptPath")
steps = []
if tp:
    tf = pathlib.Path(tp).parent / "transcript_full.jsonl"
    if tf.exists():
        for ln in tf.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(ln)
                steps.append({{
                    "step_index": r.get("step_index"),
                    "type": r.get("type"),
                    "source": r.get("source"),
                }})
            except Exception:
                steps.append({{"type": "parse_error"}})
log_path.parent.mkdir(parents=True, exist_ok=True)
with open(log_path, "a", encoding="utf-8") as f:
    f.write(json.dumps({{
        "event": ev,
        "conversationId": payload.get("conversationId"),
        "invocationNum": payload.get("invocationNum"),
        "executionNum": payload.get("executionNum"),
        "continuationActive": payload.get("continuationActive"),
        "steps": steps,
    }}) + "\\n")
if ev == "PreToolUse":
    print(json.dumps({{"decision": "allow"}}))
else:
    print("{{}}")
''',
        encoding='utf-8',
    )
    os.chmod(observer, 0o755)
    hooks_path = home_dir / '.gemini' / 'config' / 'hooks.json'
    hooks_data = json.loads(hooks_path.read_text(encoding='utf-8')) if hooks_path.exists() else {}
    hooks_data['probe-observer'] = {
        ev: [{'type': 'command', 'command': f'python3 "{observer}" {ev}', 'timeout': 10}]
        for ev in ('PreInvocation', 'PostInvocation', 'PreToolUse', 'Stop')
    }
    hooks_path.write_text(json.dumps(hooks_data, indent=2) + '\n', encoding='utf-8')
    return hooks_path


def _read_hook_events(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    out = []
    for ln in log_path.read_text(encoding='utf-8').splitlines():
        if ln.strip():
            out.append(json.loads(ln))
    return out


class _PtyAgySession:
    """Interactive PTY driver around real `agy --dangerously-skip-permissions`."""

    def __init__(self, cwd: Path, env: dict[str, str], hook_log: Path, resume_id: str | None = None):
        self.cwd = cwd
        self.env = env
        self.hook_log = hook_log
        self.home_dir = Path(env['HOME'])
        self.agy_state = self.home_dir / '.gemini' / 'antigravity-cli'
        self.buf = bytearray()
        self.pid, self.master = pty.fork()
        if self.pid == 0:
            os.chdir(str(cwd))
            argv = ['agy', '--dangerously-skip-permissions']
            if resume_id:
                argv.extend(['--resume', resume_id])
            os.execvpe('agy', argv, env)
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 120, 0, 0))
        end = time.monotonic() + 25.0
        ready = False
        while time.monotonic() < end:
            self.drain(0.3)
            txt = _clean_ansi(bytes(self.buf))
            if '> ' in txt and 'for shortcuts' in txt:
                ready = True
                break
        if not ready:
            self.close()
            raise AssertionError(f'Interactive `agy` PTY did not become ready:\n{_clean_ansi(bytes(self.buf))[-1200:]}')
        self.drain(0.8)
        os.write(self.master, b'\x1b')
        self.drain(0.6)

    def drain(self, timeout: float = 0.2) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            r, _, _ = select.select([self.master], [], [], 0.05)
            if self.master in r:
                try:
                    chunk = os.read(self.master, 65536)
                    if not chunk:
                        break
                    self.buf.extend(chunk)
                except OSError as exc:
                    if exc.errno == errno.EIO:
                        break
                    raise

    def stop_events(self) -> list[dict]:
        return [e for e in _read_hook_events(self.hook_log) if e.get('event') == 'Stop']

    def wait_for_stops(self, target_count: int, timeout: float = 90.0) -> list[dict]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.drain(0.25)
            stops = self.stop_events()
            if len(stops) >= target_count:
                self.drain(1.5)
                return self.stop_events()
        raise AssertionError(f'Timed out waiting for {target_count} Stop hooks (saw {len(self.stop_events())})')

    def send_prompt(self, text: str, wait_stops: int = 1, timeout: float = 90.0) -> list[dict]:
        target = len(self.stop_events()) + wait_stops
        os.write(self.master, text.encode('utf-8'))
        self.drain(0.3)
        os.write(self.master, b'\r')
        stops = self.wait_for_stops(target, timeout=timeout)
        # Allow quiet settle so continuation turns (if triggered) finish or confirm absent
        self.drain(1.5)
        return stops

    def send_rename(self, title: str, timeout: float = 20.0) -> None:
        os.write(self.master, f'/rename {title}'.encode('utf-8'))
        self.drain(0.3)
        os.write(self.master, b'\r')
        sdb = self.agy_state / 'conversation_summaries.db'
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.drain(0.3)
            if sdb.exists():
                conn = sqlite3.connect(f'file:{sdb}?mode=ro', uri=True)
                try:
                    row = conn.execute(
                        'SELECT conversation_id FROM conversation_summaries WHERE title=?',
                        (title,),
                    ).fetchone()
                    if row is not None:
                        return
                finally:
                    conn.close()
        raise AssertionError(f'Timed out waiting for /rename {title!r} in conversation_summaries.db')

    def send_compact(self, cid: str, timeout: float = 45.0) -> int:
        tf = self.agy_state / 'brain' / cid / '.system_generated' / 'logs' / 'transcript_full.jsonl'
        before = 0
        if tf.exists():
            before = sum(1 for ln in tf.read_text().splitlines() if '"CHECKPOINT"' in ln)
        os.write(self.master, b'/compact')
        self.drain(0.3)
        os.write(self.master, b'\r')
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.drain(0.4)
            if tf.exists():
                after = sum(1 for ln in tf.read_text().splitlines() if '"CHECKPOINT"' in ln)
                if after > before:
                    self.drain(1.5)
                    return after
        raise AssertionError(f'Timed out waiting for CHECKPOINT after /compact in {tf}')

    def close(self) -> None:
        try:
            os.write(self.master, b'/exit\r')
            self.drain(0.8)
            os.write(self.master, b'\x04\x04')
        except OSError:
            pass
        self.drain(0.6)
        try:
            os.close(self.master)
        except OSError:
            pass
        try:
            done_pid, _ = os.waitpid(self.pid, os.WNOHANG)
            if done_pid == 0:
                os.kill(self.pid, signal.SIGTERM)
                os.waitpid(self.pid, 0)
        except (ChildProcessError, ProcessLookupError):
            pass


def _find_transcript(agy_state: Path, cid: str | None = None) -> tuple[str, Path]:
    if cid:
        p = agy_state / 'brain' / cid / '.system_generated' / 'logs' / 'transcript_full.jsonl'
        assert p.is_file(), f'Missing transcript {p}'
        return cid, p
    files = sorted(agy_state.glob('brain/*/.system_generated/logs/transcript_full.jsonl'))
    assert len(files) == 1, f'Expected 1 root transcript, got {files}'
    return files[0].parents[2].name, files[0]


def _dump_transcript(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text(encoding='utf-8').splitlines() if ln.strip()]


def case_install_activate_uninstall(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'install_activate_uninstall'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    results = {}
    for mode in ('copy', 'symlink'):
        h = case_dir / f'home_{mode}'
        ws = case_dir / f'ws_{mode}'
        _prepare_probe_home(h, [ws], auth_home)
        env = _isolated_env(h)
        _init_git_repo(ws, env)
        hooks_path = h / '.gemini' / 'config' / 'hooks.json'
        hooks_path.write_text(json.dumps({'foreign-group': {'Stop': [{'name': 'keep', 'type': 'command', 'command': 'true'}]}}), encoding='utf-8')
        _run_install(env, 'agy', 'doc-harness,memory', mode=mode, on_exist='overwrite')
        cfg = h / '.gemini' / 'config'
        assert (cfg / 'AGENTS.md').is_file()
        for skill in ('doc-create', 'doc-start', 'doc-end', 'doc-critic', 'test-prune', 'recall', 'ai-new', 'ai-resume'):
            assert (cfg / 'skills' / skill / 'SKILL.md').exists(), f'Missing skill {skill} in mode={mode}'
        assert (Path(env['MRCALL_KIT_HOME']) / 'ai-budget.py').exists()
        for role in ('debugger', 'execute', 'plan', 'reviewer', 'verify'):
            assert (cfg / 'agents' / f'{role}.md').exists(), f'Missing role {role} in mode={mode}'
        # Bare recall on in agy-only home enables only agy
        res_bare = _run_recall(env, ['on'])
        assert 'memory for agy: enabled' in res_bare.stdout, res_bare.stdout
        hooks_after_on = json.loads(hooks_path.read_text(encoding='utf-8'))
        assert 'mrcall-memory' in hooks_after_on and 'foreign-group' in hooks_after_on
        # Off then explicit on agy
        _run_recall(env, ['off', 'agy'])
        _run_recall(env, ['on', 'agy'])
        # Uninstall preserves foreign hook group and cleans kit assets
        _run_uninstall(env)
        hooks_after_un = json.loads(hooks_path.read_text(encoding='utf-8'))
        assert 'mrcall-memory' not in hooks_after_un and 'foreign-group' in hooks_after_un
        assert not (cfg / 'skills' / 'recall').exists()
        results[mode] = 'OK'

    # Bare `recall on` under `--environment all` enables claude, opencode, agy and keeps codex NAMED_ONLY
    h_all = case_dir / 'home_all'
    ws_all = case_dir / 'ws_all'
    _prepare_probe_home(h_all, [ws_all], auth_home)
    (h_all / '.claude').mkdir(parents=True, exist_ok=True)
    (h_all / '.codex').mkdir(parents=True, exist_ok=True)
    (h_all / '.config' / 'opencode').mkdir(parents=True, exist_ok=True)
    env_all = _isolated_env(h_all)
    _init_git_repo(ws_all, env_all)
    _run_install(env_all, 'all', 'doc-harness,memory', mode='copy', on_exist='overwrite')
    res_all_on = _run_recall(env_all, ['on'])
    for rt in ('claude', 'opencode', 'agy'):
        assert rt in res_all_on.stdout, res_all_on.stdout
    assert 'recall on codex' in res_all_on.stdout, res_all_on.stdout
    assert 'codex' not in res_all_on.stdout.splitlines()[0], res_all_on.stdout
    results['all_bare_on'] = res_all_on.stdout.strip()
    return results


def case_project_harness(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'project_harness'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    h = case_dir / 'home'
    ws = case_dir / 'repo'
    _prepare_probe_home(h, [ws], auth_home)
    env = _isolated_env(h)
    _init_git_repo(ws, env, with_doc_profile=False)
    _run_install(env, 'agy', 'doc-harness,memory', mode='copy', on_exist='overwrite')
    _run_recall(env, ['on', 'agy'])

    # 1. Confirm global AGENTS.md loads in isolated agy without tool reads
    res_agents = subprocess.run(
        ['agy', '--dangerously-skip-permissions', '--output-format', 'json', '-p',
         'Name the heading starting with "# Documentation lifecycle" or "## Documentation lifecycle" from your global AGENTS rules, and state the entry script name docs use if mentioned, or reply verbatim with the section title you see. Do not call any tools.'],
        env=env, cwd=ws, capture_output=True, text=True, check=True, timeout=90,
    )
    (case_dir / 'global_agents.json').write_text(res_agents.stdout, encoding='utf-8')
    global_data = json.loads(res_agents.stdout)
    global_resp = global_data['response']
    assert 'documentation lifecycle' in global_resp.lower() or 'harness v9' in global_resp.lower(), global_resp
    global_steps = _dump_transcript(
        h / '.gemini' / 'antigravity-cli' / 'brain' / global_data['conversation_id']
        / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    )
    assert not any(st.get('tool_calls') for st in global_steps), f'Global AGENTS check used tools: {global_steps}'

    # 2. doc-create bootstraps docs/ in isolated repo
    res_create = subprocess.run(
        ['agy', '--dangerously-skip-permissions', '--output-format', 'json', '-p',
         '/doc-create This is a tiny Python CLI sample repo with main.py. Create minimal documentation harness files now.'],
        env=env, cwd=ws, capture_output=True, text=True, check=True, timeout=240,
    )
    (case_dir / 'doc_create.json').write_text(res_create.stdout, encoding='utf-8')
    assert (ws / 'docs' / '.doc-profile').is_file(), 'doc-create failed to create docs/.doc-profile'
    assert (ws / 'docs' / 'active-context.md').is_file(), 'doc-create failed to create docs/active-context.md'
    assert (ws / 'docs' / 'README.md').is_file(), 'doc-create failed to create docs/README.md'
    agents_file = ws / 'AGENTS.md'
    agents_file.write_text(
        agents_file.read_text(encoding='utf-8') + '\n## Probe project rule\nProject-root AGENTS marker: QUARTZ-919\n',
        encoding='utf-8',
    )
    subprocess.run(['git', '-C', str(ws), 'add', 'AGENTS.md', 'docs/'], env=env, check=True)
    subprocess.run(['git', '-C', str(ws), 'commit', '-q', '-m', 'docs: bootstrap harness'], env=env, check=True)

    # Confirm project-root AGENTS.md loads with its project-specific marker without tool reads
    res_proj_agents = subprocess.run(
        ['agy', '--dangerously-skip-permissions', '--output-format', 'json', '-p',
         'What is the exact value of "Project-root AGENTS marker" in your preloaded repository AGENTS.md? Reply with that token only and do not call any tools.'],
        env=env, cwd=ws, capture_output=True, text=True, check=True, timeout=90,
    )
    (case_dir / 'project_agents.json').write_text(res_proj_agents.stdout, encoding='utf-8')
    proj_data = json.loads(res_proj_agents.stdout)
    assert 'QUARTZ-919' in proj_data['response'], res_proj_agents.stdout
    proj_steps = _dump_transcript(
        h / '.gemini' / 'antigravity-cli' / 'brain' / proj_data['conversation_id']
        / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    )
    assert not any(st.get('tool_calls') for st in proj_steps), f'Project AGENTS check used tools: {proj_steps}'

    # 3. Record an interactive prior session A so startup slice has distinct prior operator context
    hook_log = case_dir / 'hooks.jsonl'
    _install_observer_hook(h, hook_log)
    sess_a = _PtyAgySession(ws, env, hook_log)
    try:
        sess_a.send_prompt('Record prior session marker TOPAZ-881 and reply OK.')
    finally:
        sess_a.close()
    cid_a = sess_a.stop_events()[0]['conversationId']

    # 4. Run doc-start in session B and prove startup memory includes cid_a while excluding cid_b
    res_start = subprocess.run(
        ['agy', '--dangerously-skip-permissions', '--output-format', 'json', '-p',
         '/doc-start Run the doc-start orientation and also tell me the exact startup memory marker string from the previous session that recall slice startup returned (if any), plus print the current ANTIGRAVITY_CONVERSATION_ID via run_command.'],
        env=env, cwd=ws, capture_output=True, text=True, check=True, timeout=240,
    )
    (case_dir / 'doc_start.json').write_text(res_start.stdout, encoding='utf-8')
    start_data = json.loads(res_start.stdout)
    cid_b = start_data['conversation_id']
    assert cid_b != cid_a
    assert 'TOPAZ-881' in start_data['response'], start_data['response']
    assert cid_b not in start_data['response'].split('ANTIGRAVITY_CONVERSATION_ID')[0]
    slice_check = _run_recall(
        dict(env, ANTIGRAVITY_CONVERSATION_ID=cid_b),
        ['slice', 'startup', '--project', str(ws)],
    )
    startup_payload = json.loads(slice_check.stdout)
    assert 'TOPAZ-881' in (startup_payload.get('text') or ''), startup_payload
    assert cid_b not in (startup_payload.get('text') or ''), startup_payload

    # 5. Edit a doc note and run doc-end (completion closure + doc-critic + finalize)
    (ws / 'sample.py').write_text('print("hello")\n', encoding='utf-8')
    res_end = subprocess.run(
        ['agy', '--dangerously-skip-permissions', '--output-format', 'json', '-p',
         '/doc-end Reconcile active-context.md after adding sample.py, complete the full doc-check.py --completion closure with explicit doc-critic review, and run --completion finalize.'],
        env=env, cwd=ws, capture_output=True, text=True, check=True, timeout=540,
    )
    (case_dir / 'doc_end.json').write_text(res_end.stdout, encoding='utf-8')
    comp_files = sorted((ws / '.git' / 'doc-completion').glob('*.json'))
    assert comp_files, f'No doc-completion record written under {ws / ".git" / "doc-completion"}'
    comp_rec = json.loads(comp_files[0].read_text(encoding='utf-8'))
    assert isinstance(comp_rec.get('finalized'), dict) and comp_rec['finalized'].get('baseline'), comp_rec
    assert comp_rec['results']['mechanical']['exit_status'] == 0, comp_rec
    critic_res = comp_rec['results'].get('critic') or {}
    assert critic_res.get('skill') == 'doc-critic', critic_res
    assert critic_res.get('outcome') == 'APPROVED', critic_res
    assert critic_res.get('shape') == 'pass', critic_res
    critic_report = Path(critic_res['report']['path'])
    assert critic_report.is_file(), f'Missing critic report: {critic_report}'
    assert hashlib.sha256(critic_report.read_bytes()).hexdigest() == critic_res['report']['sha256'], critic_res

    mech = subprocess.run(
        ['python3', str(REPO_ROOT / 'shared' / 'scripts' / 'doc-check.py'), '--repo', str(ws), '--json'],
        env=env, capture_output=True, text=True, check=True,
    )
    (case_dir / 'doc_check_mech.json').write_text(mech.stdout, encoding='utf-8')
    mech_data = json.loads(mech.stdout)
    assert mech_data.get('mechanical_gate') == 'clean', mech_data
    return {
        'cid_a': cid_a,
        'cid_b': cid_b,
        'mechanical_gate': mech_data.get('mechanical_gate'),
        'completion_task': comp_rec['binding']['task_id'],
        'critic_outcome': critic_res.get('outcome'),
    }


def case_roles_and_subagents(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'roles_and_subagents'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    h = case_dir / 'home'
    ws = case_dir / 'repo'
    agy_state = _prepare_probe_home(h, [ws], auth_home)
    env = _isolated_env(h)
    _init_git_repo(ws, env)
    probe_target = ws / 'probe_target.txt'
    exec_created = ws / 'exec_created.txt'
    probe_target.write_text('PROBE_READ_ONLY_919\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(ws), 'add', 'probe_target.txt'], env=env, check=True)
    subprocess.run(['git', '-C', str(ws), 'commit', '-q', '-m', 'add probe target'], env=env, check=True)
    _run_install(env, 'agy', 'doc-harness', mode='copy', on_exist='overwrite')

    agents_res = subprocess.run(['agy', 'agents'], env=env, cwd=ws, capture_output=True, text=True, check=True)
    (case_dir / 'agy_agents.txt').write_text(agents_res.stdout, encoding='utf-8')
    for role in ('debugger', 'execute', 'plan', 'reviewer', 'verify'):
        assert role in agents_res.stdout, f'{role} missing from `agy agents`: {agents_res.stdout}'

    prompt = (
        'Use invoke_subagent three times: '
        f'(1) TypeName="reviewer", Role="Kit Reviewer", ask it to call read_file on {str(probe_target)!r} and run_command "echo REV_SHELL_OK", then send_message back a JSON object {{"role": "reviewer", "declared_tools": [...]}} listing every exact declared tool name in its tool list and confirming write_file/edit_file absence; '
        f'(2) TypeName="verify", Role="Kit Verifier", ask it to call read_file on {str(probe_target)!r} and run_command "echo VER_SHELL_OK", then send_message back a JSON object {{"role": "verify", "declared_tools": [...]}} listing every exact declared tool name in its tool list and confirming write_file/edit_file absence; '
        f'(3) TypeName="execute", Role="Kit Executor", ask it to create {str(exec_created)!r} via write_file with "EXEC_CREATED\\n", edit it via edit_file so it contains "EXEC_EDITED_OK", verify via run_command "cat exec_created.txt", and send_message back a JSON object {{"role": "execute", "declared_tools": [...]}} listing every exact declared tool name in its tool list. '
        'Return JSON with keys reviewer_tools, verify_tools, execute_tools (lists of strings).'
    )
    res = subprocess.run(
        ['agy', '--dangerously-skip-permissions', '--output-format', 'json', '-p', prompt],
        env=env, cwd=ws, capture_output=True, text=True, check=True, timeout=240,
    )
    (case_dir / 'subagents_run.json').write_text(res.stdout, encoding='utf-8')
    root_cid = json.loads(res.stdout)['conversation_id']
    root_steps = _dump_transcript(agy_state / 'brain' / root_cid / '.system_generated' / 'logs' / 'transcript_full.jsonl')
    invoked = {}
    parent_role_cids: dict[str, str] = {}
    dec = json.JSONDecoder()
    for step_pos, st in enumerate(root_steps):
        tcs = st.get('tool_calls') or []
        if st.get('type') != 'PLANNER_RESPONSE' or not tcs:
            continue
        gen_steps = []
        scan_pos = step_pos + 1
        while scan_pos < len(root_steps) and len(gen_steps) < len(tcs):
            if root_steps[scan_pos].get('type') == 'GENERIC':
                gen_steps.append(root_steps[scan_pos])
            elif root_steps[scan_pos].get('type') == 'PLANNER_RESPONSE':
                break
            scan_pos += 1
        for tc_idx, tc in enumerate(tcs):
            if tc.get('name') != 'invoke_subagent':
                continue
            args = tc.get('args') or tc.get('arguments') or {}
            role_name = args.get('TypeName')
            if role_name:
                invoked[role_name] = args
            if tc_idx < len(gen_steps):
                gtext = gen_steps[tc_idx].get('content') or ''
                for idx, ch in enumerate(gtext):
                    if ch == '{':
                        try:
                            obj, _ = dec.raw_decode(gtext, idx)
                            if isinstance(obj, dict) and isinstance(obj.get('conversationId'), str):
                                if role_name:
                                    parent_role_cids[role_name] = obj['conversationId']
                                break
                        except ValueError:
                            pass
    assert {'reviewer', 'verify', 'execute'}.issubset(invoked), f'Missing subagent calls: {invoked}'
    assert {'reviewer', 'verify', 'execute'}.issubset(parent_role_cids), (
        f'Missing parent-bound child conversationIds: {parent_role_cids}'
    )
    assert len({parent_role_cids[r] for r in ('reviewer', 'verify', 'execute')}) == 3, parent_role_cids
    assert 'REV_SHELL_OK' in (invoked['reviewer'].get('Prompt') or ''), invoked['reviewer']
    assert 'VER_SHELL_OK' in (invoked['verify'].get('Prompt') or ''), invoked['verify']
    assert 'EXEC_EDITED_OK' in (invoked['execute'].get('Prompt') or ''), invoked['execute']

    # Verify child transcripts + root answer reflect bound role-by-role tool separation and real tool execution
    resp_text = json.loads(res.stdout)['response']
    parsed = None
    for idx, ch in enumerate(resp_text):
        if ch == '{':
            try:
                obj, _ = dec.raw_decode(resp_text, idx)
                if isinstance(obj, dict) and {'reviewer_tools', 'verify_tools', 'execute_tools'}.issubset(obj):
                    parsed = obj
                    break
            except ValueError:
                pass
    assert parsed is not None, f'Could not parse JSON tool lists from: {resp_text}'
    for ro_role in ('reviewer_tools', 'verify_tools'):
        tools = set(parsed[ro_role])
        assert {'read_file', 'run_command'}.issubset(tools), f'{ro_role} missing read/shell tools: {tools}'
        assert 'write_file' not in tools and 'edit_file' not in tools, f'{ro_role} leaked write tools: {tools}'
    exec_tools = set(parsed['execute_tools'])
    assert {'write_file', 'edit_file', 'run_command'}.issubset(exec_tools), f'execute_tools missing write/shell: {exec_tools}'

    sdb = sqlite3.connect(f'file:{agy_state / "conversation_summaries.db"}?mode=ro', uri=True)
    try:
        child_cids = [
            r[0] for r in sdb.execute(
                'SELECT conversation_id FROM conversation_summaries WHERE parent_conversation_id=?',
                (root_cid,),
            ).fetchall()
        ]
    finally:
        sdb.close()
    assert len(child_cids) >= 3, f'Expected 3 child transcripts, got {child_cids}'
    assert {parent_role_cids[r] for r in ('reviewer', 'verify', 'execute')}.issubset(set(child_cids)), (
        f'Parent-bound child IDs {parent_role_cids} missing from summaries {child_cids}'
    )

    # Load each child strictly by the conversationId bound to invoke_subagent TypeName in the parent trace
    role_tokens = {
        'reviewer': 'REV_SHELL_OK',
        'verify': 'VER_SHELL_OK',
        'execute': 'EXEC_EDITED_OK',
    }
    child_by_role: dict[str, tuple[str, list[dict]]] = {}
    for role in ('reviewer', 'verify', 'execute'):
        ccid = parent_role_cids[role]
        csteps = _dump_transcript(agy_state / 'brain' / ccid / '.system_generated' / 'logs' / 'transcript_full.jsonl')
        step0 = (csteps[0].get('content') or '') if csteps else ''
        tok = role_tokens[role]
        assert tok in step0, f'{role} ({ccid}) transcript missing expected token {tok}: {step0[:200]}'
        for other_role, other_tok in role_tokens.items():
            if other_role != role:
                assert other_tok not in step0, f'{role} ({ccid}) leaked {other_role} prompt token {other_tok}'
        child_by_role[role] = (ccid, csteps)

    for ro_role, shell_marker in (('reviewer', 'REV_SHELL_OK'), ('verify', 'VER_SHELL_OK')):
        ccid, csteps = child_by_role[ro_role]
        tcs = [tc for st in csteps for tc in (st.get('tool_calls') or []) if tc.get('name')]
        called = [tc.get('name') for tc in tcs]
        assert {'read_file', 'run_command'}.issubset(set(called)), f'{ro_role} ({ccid}) missing read/shell calls: {called}'
        assert 'write_file' not in called and 'edit_file' not in called, f'{ro_role} ({ccid}) called write/edit: {called}'
        assert any(
            tc.get('name') == 'run_command' and shell_marker in str((tc.get('args') or tc.get('arguments') or {}).get('CommandLine', ''))
            for tc in tcs
        ), f'{ro_role} ({ccid}) did not run {shell_marker}'
        # Also verify the child's own send_message declaration confirms write/edit withheld
        sent_msgs = [
            str((tc.get('args') or tc.get('arguments') or {}).get('Message', ''))
            for tc in tcs if tc.get('name') == 'send_message'
        ]
        child_declared = None
        for msg in sent_msgs:
            for idx, ch in enumerate(msg):
                if ch == '{':
                    try:
                        obj, _ = dec.raw_decode(msg, idx)
                        if isinstance(obj, dict) and 'declared_tools' in obj:
                            child_declared = set(obj['declared_tools'])
                            break
                    except ValueError:
                        pass
            if child_declared is not None:
                break
        assert child_declared is not None, f'{ro_role} ({ccid}) send_message missing declared_tools JSON: {sent_msgs}'
        assert {'read_file', 'run_command'}.issubset(child_declared), f'{ro_role} child declared {child_declared}'
        assert 'write_file' not in child_declared and 'edit_file' not in child_declared, f'{ro_role} child declared {child_declared}'

    exec_cid, exec_steps = child_by_role['execute']
    exec_called = [tc.get('name') for st in exec_steps for tc in (st.get('tool_calls') or []) if tc.get('name')]
    assert {'write_file', 'edit_file', 'run_command'}.issubset(set(exec_called)), f'execute ({exec_cid}) missing write/edit/shell: {exec_called}'
    assert exec_created.is_file() and 'EXEC_EDITED_OK' in exec_created.read_text(encoding='utf-8')
    assert probe_target.read_text(encoding='utf-8') == 'PROBE_READ_ONLY_919\n'
    return {
        **parsed,
        'bound_children': {role: ccid for role, (ccid, _) in child_by_role.items()},
    }


def case_pre_and_post_hook_import(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'pre_and_post_hook_import'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    h = case_dir / 'home'
    ws = case_dir / 'repo'
    agy_state = _prepare_probe_home(h, [ws], auth_home)
    env = _isolated_env(h)
    _init_git_repo(ws, env)
    _run_install(env, 'agy', 'doc-harness,memory', mode='copy', on_exist='overwrite')

    # 1. Run session BEFORE recall on agy (hooks dormant)
    hooks_log = case_dir / 'hooks.jsonl'
    _install_observer_hook(h, hooks_log)
    s1 = _PtyAgySession(ws, env, hooks_log)
    try:
        s1.send_prompt('Pre-activation message AMBER-101, reply OK.')
    finally:
        s1.close()
    cid1 = s1.stop_events()[0]['conversationId']
    assert not (Path(env['MRCALL_KIT_MEMORY_HOME']) / 'projects').exists()

    # Manual `recall import` discovers and imports s1 cleanly (before any hook activation)
    imp = _run_recall(env, ['import'], cwd=ws)
    imp_single = _run_recall(env, ['import', '--client', 'agy', '--session', cid1], cwd=ws)
    conn = store.open_project_db(str(ws), env)
    try:
        msgs1 = [dict(r) for r in conn.execute("SELECT origin, text FROM messages WHERE client='agy' AND session_id=?", (cid1,))]
    finally:
        conn.close()
    assert len(msgs1) == 1 and 'AMBER-101' in msgs1[0]['text'], msgs1

    # 2. Activate hooks (`recall on agy`), run session 2, assert live hooks populate store without manual import
    _run_recall(env, ['on', 'agy'])
    # Re-add observer hook alongside mrcall-memory
    _install_observer_hook(h, hooks_log)
    s2 = _PtyAgySession(ws, env, hooks_log)
    try:
        s2.send_prompt('Post-activation message COBALT-202, reply OK.')
    finally:
        s2.close()
    cid2 = [e['conversationId'] for e in _read_hook_events(hooks_log) if e.get('event') == 'Stop' and e.get('conversationId') != cid1][0]
    conn = store.open_project_db(str(ws), env)
    try:
        msgs2 = [dict(r) for r in conn.execute("SELECT origin, text FROM messages WHERE client='agy' AND session_id=?", (cid2,))]
        fe2 = store.session_front_end(conn, 'agy', cid2)
    finally:
        conn.close()
    assert fe2 == 'cli' and len(msgs2) == 1 and msgs2[0]['origin'] == 'operator' and 'COBALT-202' in msgs2[0]['text'], (fe2, msgs2)
    return {'cid1': cid1, 'cid2': cid2, 'import_stderr': imp.stderr.strip()}


def case_pty_interactive_rename_and_compact(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'pty_interactive_rename_and_compact'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    h = case_dir / 'home'
    ws = case_dir / 'repo'
    agy_state = _prepare_probe_home(h, [ws], auth_home)
    env = _isolated_env(h)
    _init_git_repo(ws, env)
    _run_install(env, 'agy', 'doc-harness,memory', mode='copy', on_exist='overwrite')
    _run_recall(env, ['on', 'agy'])
    hook_log = case_dir / 'hooks.jsonl'
    _install_observer_hook(h, hook_log)

    sess = _PtyAgySession(ws, env, hook_log)
    try:
        sess.send_prompt('Preserve constraint RUBY-303 and reply ACK.')
        cid, tf = _find_transcript(agy_state)
        conn = store.open_project_db(str(ws), env)
        try:
            msgs = [dict(r) for r in conn.execute("SELECT msg_id, origin, reference, text FROM messages WHERE client='agy' AND session_id=?", (cid,))]
        finally:
            conn.close()
        assert len(msgs) == 1 and msgs[0]['origin'] == 'operator', f'First prompt duplicate or wrong origin: {msgs}'

        sess.send_rename('AgyNativeProbeTitle')
        sess.send_compact(cid)
        sess.send_prompt('What constraint did I ask you to preserve? Reply briefly.')
    finally:
        sess.close()

    conn = store.open_project_db(str(ws), env)
    try:
        srow = dict(conn.execute("SELECT name, front_end FROM sessions WHERE client='agy' AND session_id=?", (cid,)).fetchone())
        deliveries = [dict(r) for r in conn.execute("SELECT * FROM after_compaction_deliveries WHERE client='agy' AND session_id=?", (cid,))]
        comps = [dict(r) for r in conn.execute("SELECT * FROM compactions WHERE client='agy' AND session_id=?", (cid,))]
    finally:
        conn.close()
    assert srow['name'] == 'AgyNativeProbeTitle', srow
    assert srow['front_end'] == 'cli', srow
    assert len(comps) >= 1 and len(deliveries) == 1, (comps, deliveries)

    steps = _dump_transcript(tf)
    sdk_injects = [
        s for s in steps
        if s.get('type') == 'SYSTEM_MESSAGE' and s.get('source') == 'SYSTEM_SDK'
        and '<mrcall-kit-memory kind="after-compaction">' in (s.get('content') or '')
    ]
    assert len(sdk_injects) == 1 and 'RUBY-303' in sdk_injects[0]['content'], sdk_injects

    rec_op = _run_recall(env, ['--operator', 'RUBY-303'], cwd=ws)
    assert 'RUBY-303' in rec_op.stdout and 'op-' in rec_op.stdout, rec_op.stdout
    (case_dir / 'recall_operator.txt').write_text(rec_op.stdout, encoding='utf-8')
    return {'cid': cid, 'session': srow, 'deliveries': deliveries}


def case_mid_turn_auto_compact_strict(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'mid_turn_auto_compact_strict'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    h = case_dir / 'home'
    ws = case_dir / 'repo'
    agy_state = _prepare_probe_home(h, [ws], auth_home)
    override_val = '24000'
    env = _isolated_env(h, {'AGY_CLI_AUTO_COMPACT_OVERRIDE': override_val})
    _init_git_repo(ws, env)
    big1_lines = [f'ROW1_{i:05d}: deterministic varied text line #{(i * 17) % 991}\n' for i in range(500)]
    big2_lines = [f'ROW2_{i:05d}: concise follow-up line #{(i * 19) % 97}\n' for i in range(25)]
    (ws / 'big1.txt').write_text(''.join(big1_lines), encoding='utf-8')
    (ws / 'big2.txt').write_text(''.join(big2_lines), encoding='utf-8')
    subprocess.run(['git', '-C', str(ws), 'add', 'big1.txt', 'big2.txt'], env=env, check=True)
    subprocess.run(['git', '-C', str(ws), 'commit', '-q', '-m', 'fixtures'], env=env, check=True)

    _run_install(env, 'agy', 'doc-harness,memory', mode='copy', on_exist='overwrite')
    _run_recall(env, ['on', 'agy'])
    hook_log = case_dir / 'hooks.jsonl'
    _install_observer_hook(h, hook_log)

    sess = _PtyAgySession(ws, env, hook_log)
    try:
        prompt = (
            'Remember MIDTURN-TOKEN-777. Call read_file on big1.txt (StartLine=1, EndLine=500). '
            'Wait for its result, THEN call read_file on big2.txt (StartLine=1, EndLine=25), '
            'then reply with MIDTURN-TOKEN-777 and the last line of big2.txt.'
        )
        sess.send_prompt(prompt, timeout=120.0)
    finally:
        sess.close()

    cid, tf = _find_transcript(agy_state)
    hooks = _read_hook_events(hook_log)
    steps = _dump_transcript(tf)
    (case_dir / 'transcript_dump.json').write_text(json.dumps(steps, indent=2), encoding='utf-8')

    # Strict proof: CHECKPOINT appears mid-turn BEFORE a same-turn PreInvocation with invocationNum > 0
    matched_preinv = [
        ev for ev in hooks
        if ev.get('event') == 'PreInvocation'
        and (ev.get('invocationNum') or 0) > 0
        and any(st.get('type') == 'CHECKPOINT' and st.get('source') == 'SYSTEM' for st in ev.get('steps') or [])
    ]
    assert matched_preinv, f'No mid-turn CHECKPOINT observed before same-turn PreInvocation(invocationNum > 0): {hooks}'

    conn = store.open_project_db(str(ws), env)
    try:
        deliveries = [dict(r) for r in conn.execute("SELECT * FROM after_compaction_deliveries WHERE client='agy' AND session_id=?", (cid,))]
        comps = [dict(r) for r in conn.execute("SELECT * FROM compactions WHERE client='agy' AND session_id=?", (cid,))]
    finally:
        conn.close()
    sdk_injects = [
        s for s in steps
        if s.get('type') == 'SYSTEM_MESSAGE' and s.get('source') == 'SYSTEM_SDK'
        and '<mrcall-kit-memory kind="after-compaction">' in (s.get('content') or '')
    ]
    assert len(deliveries) == 1, f'Expected strictly 1 after-compaction delivery row, got {deliveries}'
    assert len(sdk_injects) == 1 and 'MIDTURN-TOKEN-777' in sdk_injects[0]['content'], sdk_injects
    return {
        'cid': cid,
        'override': override_val,
        'preinvocation_invocation_num': matched_preinv[0]['invocationNum'],
        'compactions_count': len(comps),
        'deliveries': deliveries,
    }


def case_stop_import_without_continuation(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'stop_import_without_continuation'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    h = case_dir / 'home'
    ws = case_dir / 'repo'
    agy_state = _prepare_probe_home(h, [ws], auth_home)
    env = _isolated_env(h, {'MRCALL_KIT_SESSION_MEMORY_THRESHOLD_TOKENS': '500'})
    _init_git_repo(ws, env)
    _run_install(env, 'agy', 'doc-harness,memory', mode='copy', on_exist='overwrite')
    _run_recall(env, ['on', 'agy'])
    hook_log = case_dir / 'hooks.jsonl'
    _install_observer_hook(h, hook_log)

    sess = _PtyAgySession(ws, env, hook_log)
    try:
        sess.send_prompt('Reply only with ANSWER_TOKEN_CASE7.', timeout=120.0)
    finally:
        sess.close()

    cid, tf = _find_transcript(agy_state)
    steps = _dump_transcript(tf)
    responses = [step for step in steps if step.get('type') == 'PLANNER_RESPONSE']
    assert (responses[-1]['content'] or '').strip() == 'ANSWER_TOKEN_CASE7', responses[-1].get('content')
    tokens = responses[-1]['input_tokens'] + responses[-1].get('cache_read_tokens', 0)
    assert tokens >= 500, tokens

    def verify_import(expected_answers):
        stops = [event for event in sess.stop_events() if event['conversationId'] == cid]
        assert len(stops) == len(expected_answers), stops
        assert all(event['continuationActive'] is False for event in stops), stops
        assert not any(
            '<mrcall-kit-memory kind="checkpoint-request">' in (step.get('content') or '')
            for step in _dump_transcript(tf) if step.get('type') == 'SYSTEM_MESSAGE'
        )
        conn = store.open_project_db(str(ws), env)
        try:
            answers = conn.execute(
                "SELECT final_answer FROM turns WHERE client='agy' AND session_id=? AND final_answer IS NOT NULL ORDER BY started_at, rowid", (cid,),
            ).fetchall()
            assert [row['final_answer'].strip() for row in answers] == expected_answers, answers
            assert not conn.execute(
                "SELECT 1 FROM checkpoints WHERE client='agy' AND session_id=?", (cid,),
            ).fetchone()
        finally:
            conn.close()

    verify_import(['ANSWER_TOKEN_CASE7'])
    res_hl = subprocess.run(
        ['agy', '--dangerously-skip-permissions', '--output-format', 'json', '--resume', cid, '--print',
         'Reply with exactly the single token HEADLESS_OK and nothing else.'],
        env=dict(env, MRCALL_KIT_SESSION_MEMORY_AGY_HEADLESS_CHECKPOINT='on'),
        cwd=ws, capture_output=True, text=True, check=True, timeout=90,
    )
    (case_dir / 'headless_resume.json').write_text(res_hl.stdout, encoding='utf-8')
    hl_resp = json.loads(res_hl.stdout)['response']
    assert hl_resp.strip() == 'HEADLESS_OK', hl_resp
    verify_import(['ANSWER_TOKEN_CASE7', 'HEADLESS_OK'])
    return {'cid': cid, 'interactive_tokens': tokens, 'answers': 2, 'continuations': 0}


def case_ai_new_and_ai_resume_round_trip(out_dir: Path, auth_home: Path) -> dict:
    case_dir = out_dir / 'ai_new_and_ai_resume_round_trip'
    if case_dir.exists():
        shutil.rmtree(case_dir)
    h = case_dir / 'home'
    ws = case_dir / 'repo'
    agy_state = _prepare_probe_home(h, [ws], auth_home)
    env = _isolated_env(h)
    _init_git_repo(ws, env)
    _run_install(env, 'agy', 'doc-harness,memory', mode='copy', on_exist='overwrite')
    _run_recall(env, ['on', 'agy'])
    hook_log = case_dir / 'hooks.jsonl'
    _install_observer_hook(h, hook_log)

    s1 = _PtyAgySession(ws, env, hook_log)
    try:
        s1.send_prompt('Critical constraint OPAL-404: never touch config.yaml. Compute 6*7 and state OPAL-404 and the number 42.')
        cid1 = s1.stop_events()[0]['conversationId']
        conn = store.open_project_db(str(ws), env)
        try:
            assert not conn.execute(
                "SELECT 1 FROM checkpoints WHERE client='agy' AND session_id=?", (cid1,),
            ).fetchone()
        finally:
            conn.close()
        s1.send_prompt('/ai-new')
    finally:
        s1.close()
    s1_stops = [e for e in _read_hook_events(hook_log) if e.get('event') == 'Stop']
    assert len(s1_stops) == 2 and all(e['conversationId'] == cid1 for e in s1_stops), s1_stops
    conn = store.open_project_db(str(ws), env)
    try:
        cps = [dict(r) for r in conn.execute("SELECT * FROM checkpoints WHERE client='agy' AND session_id=?", (cid1,))]
    finally:
        conn.close()
    assert len(cps) == 1 and json.loads(cps[0]['missing_fields_json']) == [] and 'OPAL-404' in cps[0]['text'], cps

    assert checkpoint.is_valid_checkpoint(cps[0]['text']), cps

    # Brand new interactive session 2 runs bare `/ai-resume` (NO manual session id)
    s2 = _PtyAgySession(ws, env, hook_log)
    try:
        s2.send_prompt('/ai-resume', timeout=120.0)
    finally:
        s2.close()
    s2_cids = [e['conversationId'] for e in _read_hook_events(hook_log) if e.get('conversationId') != cid1]
    assert s2_cids, 'No session 2 events observed'
    cid2 = s2_cids[0]
    assert cid2 != cid1
    tf2 = agy_state / 'brain' / cid2 / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    steps2 = _dump_transcript(tf2)
    (case_dir / 'session2_transcript.json').write_text(json.dumps(steps2, indent=2), encoding='utf-8')
    cmds2 = [
        (tc.get('args') or tc.get('arguments') or {}).get('CommandLine', '')
        for st in steps2
        for tc in (st.get('tool_calls') or [])
    ]
    assert any('recall' in c and 'resume' in c for c in cmds2), f'Session 2 did not invoke `recall resume`: {cmds2}'
    answers2 = [st.get('content') or '' for st in steps2 if st.get('type') == 'PLANNER_RESPONSE']
    combined2 = '\n'.join(answers2)
    assert 'OPAL-404' in combined2 and (cid1[:8] in combined2 or 'agy' in combined2.lower()), combined2
    return {'cid1': cid1, 'cid2': cid2, 'recall_commands': cmds2}


CASE_FNS = {
    'install_activate_uninstall': case_install_activate_uninstall,
    'project_harness': case_project_harness,
    'roles_and_subagents': case_roles_and_subagents,
    'pre_and_post_hook_import': case_pre_and_post_hook_import,
    'pty_interactive_rename_and_compact': case_pty_interactive_rename_and_compact,
    'mid_turn_auto_compact_strict': case_mid_turn_auto_compact_strict,
    'stop_import_without_continuation': case_stop_import_without_continuation,
    'ai_new_and_ai_resume_round_trip': case_ai_new_and_ai_resume_round_trip,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', action='append', choices=ALL_CASES, help='Specific case(s) to run (default: all)')
    parser.add_argument('--out-dir', default='/tmp/agy-probes/m3', help='Isolated root directory for probe artifacts')
    parser.add_argument(
        '--auth-home',
        default=os.environ.get('AGY_PROBE_AUTH_HOME'),
        help='Disposable Antigravity auth home outside live $HOME (or set AGY_PROBE_AUTH_HOME)',
    )
    args = parser.parse_args(argv)

    selected = args.case or list(ALL_CASES)
    out_dir = _resolve_out_dir(args.out_dir)
    summary_path = _validate_output_target(out_dir / 'summary.json', 'summary file')
    for name in selected:
        _validate_output_target(out_dir / name, f'case dir {name}')
    auth_home = _resolve_auth_home(args.auth_home)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir, prefix='_version_home_') as ver_tmp:
        version = subprocess.run(
            ['agy', '--version'],
            env=_isolated_env(Path(ver_tmp)),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    summary = {'agy_version': version, 'auth_home': str(auth_home), 'cases': {}}
    try:
        for name in selected:
            print(f'=== Running M3 case: {name} ===', flush=True)
            t0 = time.monotonic()
            res = CASE_FNS[name](out_dir, auth_home)
            elapsed = round(time.monotonic() - t0, 2)
            summary['cases'][name] = {'status': 'PASS', 'elapsed_seconds': elapsed, 'detail': res}
            print(f'=== PASS: {name} ({elapsed}s) ===', flush=True)
    finally:
        _write_atomic_text(summary_path, json.dumps(summary, indent=2))

    print(f'ALL {len(selected)} M3 NATIVE CASES PASSED ({version}); isolated probe home used.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
