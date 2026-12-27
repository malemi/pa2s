"""Store root, project identity and client-store locations for the memory feature."""
import ctypes
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import urllib.parse


def kit_home():
    return Path(os.environ.get('PA2S_HOME') or os.environ.get('MRCALL_KIT_HOME', str(Path.home() / '.config/pa2s'))).absolute()


def store_root(env=None):
    env = os.environ if env is None else env
    explicit = env.get('PA2S_MEMORY_HOME') or env.get('MRCALL_KIT_MEMORY_HOME')
    if explicit:
        return Path(explicit).absolute()
    xdg = env.get('XDG_STATE_HOME')
    base = Path(xdg).absolute() if xdg else Path.home() / '.local/state'
    return base / 'pa2s' / 'memory'


def activation_flag_path():
    return kit_home() / 'memory.on'


def is_active():
    return activation_flag_path().exists()


def ensure_private_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def ensure_private_file_mode(path):
    os.chmod(path, 0o600)


def claude_config_dir(env=None):
    env = os.environ if env is None else env
    return Path(env.get('CLAUDE_CONFIG_DIR', str(Path.home() / '.claude'))).absolute()


def codex_home(env=None):
    env = os.environ if env is None else env
    return Path(env.get('CODEX_HOME', str(Path.home() / '.codex'))).absolute()


def opencode_data_dir(env=None):
    env = os.environ if env is None else env
    xdg = env.get('XDG_DATA_HOME')
    base = Path(xdg).absolute() if xdg else Path.home() / '.local/share'
    return base / 'opencode'


def agy_home(env=None):
    env = os.environ if env is None else env
    base = Path(env['HOME']).expanduser() if env.get('HOME') else Path.home()
    return (base / '.gemini' / 'antigravity-cli').absolute()


def agy_config_dir(env=None):
    env = os.environ if env is None else env
    base = Path(env['HOME']).expanduser() if env.get('HOME') else Path.home()
    return (base / '.gemini' / 'config').absolute()


def _git_stdout_path(args):
    """Run a `git` command returning one path line without normalizing `\\r` into `\\n`."""
    try:
        output = subprocess.run(args, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if output.returncode != 0:
        return None
    raw = output.stdout
    if raw.endswith(b'\n'):
        raw = raw[:-1]
    return os.fsdecode(raw)


_STATX_BTIME = 0x00000800
_AT_FDCWD = -100
_LIBC_HANDLE = None


class _StatxTimestamp(ctypes.Structure):
    _fields_ = [('tv_sec', ctypes.c_int64), ('tv_nsec', ctypes.c_uint32), ('__reserved', ctypes.c_int32)]


class _Statx(ctypes.Structure):
    _fields_ = [
        ('stx_mask', ctypes.c_uint32),
        ('stx_blksize', ctypes.c_uint32),
        ('stx_attributes', ctypes.c_uint64),
        ('stx_nlink', ctypes.c_uint32),
        ('stx_uid', ctypes.c_uint32),
        ('stx_gid', ctypes.c_uint32),
        ('stx_mode', ctypes.c_uint16),
        ('__spare0', ctypes.c_uint16 * 1),
        ('stx_ino', ctypes.c_uint64),
        ('stx_size', ctypes.c_uint64),
        ('stx_blocks', ctypes.c_uint64),
        ('stx_attributes_mask', ctypes.c_uint64),
        ('stx_atime', _StatxTimestamp),
        ('stx_btime', _StatxTimestamp),
        ('stx_ctime', _StatxTimestamp),
        ('stx_mtime', _StatxTimestamp),
        ('stx_rdev_major', ctypes.c_uint32),
        ('stx_rdev_minor', ctypes.c_uint32),
        ('stx_dev_major', ctypes.c_uint32),
        ('stx_dev_minor', ctypes.c_uint32),
        ('stx_mnt_id', ctypes.c_uint64),
        ('stx_dio_mem_align', ctypes.c_uint32),
        ('stx_dio_offset_align', ctypes.c_uint32),
        ('__spare3', ctypes.c_uint64 * 12),
    ]


def _path_birthtime(path):
    """Return creation timestamp (`stx_btime` / `st_birthtime`) for `path`, or `None`."""
    try:
        info = os.stat(path)
        btime = getattr(info, 'st_birthtime', None)
        if btime is not None and btime > 0:
            return float(btime)
    except OSError:
        return None
    if not sys.platform.startswith('linux'):
        return None
    global _LIBC_HANDLE
    try:
        if _LIBC_HANDLE is None:
            libc = ctypes.CDLL('libc.so.6', use_errno=True)
            libc.statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(_Statx)]
            libc.statx.restype = ctypes.c_int
            _LIBC_HANDLE = libc
        stx = _Statx()
        rc = _LIBC_HANDLE.statx(_AT_FDCWD, os.fsencode(str(path)), 0, _STATX_BTIME, ctypes.byref(stx))
        if rc == 0 and (stx.stx_mask & _STATX_BTIME):
            return stx.stx_btime.tv_sec + stx.stx_btime.tv_nsec / 1e9
    except (OSError, AttributeError):
        return None
    return None


def _catalog_project_meta(root, env=None, catalog_conn=None):
    """Return `(activated_at, common_dir, common_dir_ino)` for `root` from `catalog.sqlite`, or `None`."""
    conn = catalog_conn
    owns_conn = False
    if conn is None:
        cat_path = catalog_db_path(env=env, ensure=False)
        if not cat_path.exists():
            return None
        uri = f'file:{urllib.parse.quote(str(cat_path), safe="/")}?mode=ro'
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5)
        except sqlite3.Error:
            return None
        owns_conn = True
    try:
        cols = {row[1] for row in conn.execute('PRAGMA table_info(projects)').fetchall()}
        if not cols:
            return None
        common_sel = 'common_dir' if 'common_dir' in cols else 'NULL'
        ino_sel = 'common_dir_ino' if 'common_dir_ino' in cols else 'NULL'
        row = conn.execute(
            f'SELECT activated_at, {common_sel}, {ino_sel} FROM projects WHERE root=?', (str(root),)
        ).fetchone()
        return (row[0], row[1], row[2]) if row is not None else None
    except sqlite3.Error:
        return None
    finally:
        if owns_conn:
            conn.close()


def _linked_worktree_moved_or_recreated(cand_root, live_git, activated_at):
    """Return True when a linked worktree's git metadata was moved or created after `activated_at`."""
    gitdir_file = live_git / 'gitdir'
    if not gitdir_file.is_file():
        return True
    try:
        raw = gitdir_file.read_text(encoding='utf-8', errors='replace').rstrip('\n')
    except OSError:
        return True
    if not raw:
        return True
    expected_dot_git = os.path.normpath(str(Path(cand_root).resolve() / '.git'))
    raw_norm = os.path.normpath(raw)
    if raw_norm != expected_dot_git:
        try:
            if os.path.realpath(raw_norm) != os.path.realpath(expected_dot_git):
                return True
        except OSError:
            return True
    if activated_at is not None:
        btime = _path_birthtime(live_git)
        if btime is not None and btime > activated_at:
            return True
        try:
            if gitdir_file.stat().st_mtime > activated_at:
                return True
        except OSError:
            return True
        dot_git = Path(cand_root) / '.git'
        try:
            if dot_git.exists() and dot_git.stat().st_mtime > activated_at:
                return True
        except OSError:
            return True
    return False


def _absent_catalog_common_matches_store(stored_common, stored_common_ino, activated_at):
    """Verify `stored_common` still refers to the same physical Git dir recorded for an absent root."""
    if not stored_common or not os.path.exists(stored_common):
        return False
    stored_path = Path(stored_common).resolve()
    if stored_common_ino is not None:
        try:
            if stored_path.stat().st_ino != stored_common_ino:
                return False
        except OSError:
            return False
    if activated_at is not None:
        btime = _path_birthtime(stored_path)
        if btime is not None and btime > activated_at:
            return False
    return True


def is_replaced_project_store(root, live_common_dir=None, live_git_dir=None, env=None, catalog_conn=None):
    """Return `(is_replaced, activated_at)` when an existing store at `root` belongs to an older Git repo."""
    if not root:
        return False, None
    root_str = str(root)
    if root_str.startswith('retired:') or not os.path.exists(root_str):
        return False, None
    if not project_db_path(root_str, env=env, ensure=False).exists():
        return False, None
    meta = _catalog_project_meta(root_str, env=env, catalog_conn=catalog_conn)
    if meta is None:
        return False, None
    activated_at, stored_common, stored_common_ino = meta
    if live_common_dir is not None:
        live_common = Path(live_common_dir).resolve()
    else:
        raw_common = _git_stdout_path(
            ['git', '-C', root_str, 'rev-parse', '--path-format=absolute', '--git-common-dir']
        )
        if raw_common is None:
            return False, activated_at
        live_common = Path(raw_common).resolve()
    if live_git_dir is not None:
        live_git = Path(live_git_dir).resolve()
    else:
        raw_git = _git_stdout_path(
            ['git', '-C', root_str, 'rev-parse', '--path-format=absolute', '--absolute-git-dir']
        )
        live_git = Path(raw_git).resolve() if raw_git is not None else live_common
    if stored_common_ino is not None:
        try:
            live_ino = live_common.stat().st_ino
        except OSError:
            return True, activated_at
        if live_ino != stored_common_ino:
            return True, activated_at
        if activated_at is not None:
            btime = _path_birthtime(live_git)
            if btime is not None and btime > activated_at:
                return True, activated_at
            if live_git != live_common and _linked_worktree_moved_or_recreated(root_str, live_git, activated_at):
                return True, activated_at
        return False, activated_at
    if stored_common:
        try:
            stored_resolved = Path(stored_common).resolve()
        except OSError:
            stored_resolved = None
        if stored_resolved is None:
            return True, activated_at
        if stored_resolved != live_common and (stored_resolved.is_dir() or live_git != live_common):
            return True, activated_at
    if activated_at is not None:
        btime = _path_birthtime(live_git)
        if btime is not None and btime > activated_at:
            return True, activated_at
        if live_git != live_common and _linked_worktree_moved_or_recreated(root_str, live_git, activated_at):
            return True, activated_at
    return False, activated_at


def has_live_project_store(root, env=None):
    """Return whether `root` has a store belonging to its current live repository."""
    if not root:
        return False
    return (
        project_db_path(root, env=env, ensure=False).exists()
        and not is_replaced_project_store(root, env=env)[0]
    )


def _existing_catalog_projects(env=None):
    cat_path = catalog_db_path(env=env, ensure=False)
    if not cat_path.exists():
        return []
    uri = f'file:{urllib.parse.quote(str(cat_path), safe="/")}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        cols = {row[1] for row in conn.execute('PRAGMA table_info(projects)').fetchall()}
        if not cols:
            return []
        common_sel = 'common_dir' if 'common_dir' in cols else 'NULL'
        ino_sel = 'common_dir_ino' if 'common_dir_ino' in cols else 'NULL'
        act_sel = 'activated_at' if 'activated_at' in cols else 'NULL'
        return conn.execute(
            f'SELECT root, {common_sel}, {ino_sel}, {act_sel} FROM projects ORDER BY root'
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _unpruned_worktree_checkouts(common_resolved):
    paths_out = {}
    wt_dir = common_resolved / 'worktrees'
    if not wt_dir.is_dir():
        return paths_out
    try:
        entries = list(wt_dir.iterdir())
    except OSError:
        return paths_out
    for entry in entries:
        gitdir_file = entry / 'gitdir'
        if not gitdir_file.is_file():
            continue
        try:
            raw = gitdir_file.read_text(encoding='utf-8', errors='replace').rstrip('\n')
        except OSError:
            continue
        if raw:
            paths_out[os.path.normpath(str(Path(raw).parent))] = entry
    return paths_out


def _stored_common_moved_to(stored_common, stored_common_ino, activated_at, common_resolved, common_ino, common_btime):
    """Return True when `stored_common` refers to the physical Git dir now live at `common_resolved`."""
    if not stored_common or stored_common_ino is None or common_ino is None:
        return False
    if stored_common_ino != common_ino:
        return False
    if activated_at is not None and common_btime is not None and common_btime > activated_at:
        return False
    try:
        same_path = Path(stored_common).resolve() == common_resolved
    except OSError:
        same_path = os.path.normpath(stored_common) == str(common_resolved)
    if same_path:
        return False
    try:
        if os.path.exists(stored_common) and os.lstat(stored_common).st_ino == common_ino:
            return False
    except OSError:
        return False
    return True


def _retired_common_matches_live(stored_common, stored_common_ino, activated_at, common_resolved, common_ino, common_btime):
    """Return True when a retired store's physical Git dir was moved elsewhere or restored to its original path."""
    if not stored_common or stored_common_ino is None or common_ino is None:
        return False
    if stored_common_ino != common_ino:
        return False
    if activated_at is not None and common_btime is not None and common_btime > activated_at:
        return False
    try:
        same_path = Path(stored_common).resolve() == common_resolved
    except OSError:
        same_path = os.path.normpath(stored_common) == str(common_resolved)
    if same_path:
        return True
    try:
        if os.path.exists(stored_common) and os.lstat(stored_common).st_ino == common_ino:
            return False
    except OSError:
        return False
    return True


def existing_catalog_roots_for_common_dir(common_dir, exclude_root=None, env=None):
    """Return existing catalog project roots sharing `common_dir`, main checkouts first."""
    rows = _existing_catalog_projects(env=env)
    if not rows:
        return []
    common_resolved = Path(common_dir).resolve()
    try:
        common_ino = common_resolved.stat().st_ino
    except OSError:
        common_ino = None
    common_btime = _path_birthtime(common_resolved)
    unpruned_wts = _unpruned_worktree_checkouts(common_resolved)
    excl = str(exclude_root) if exclude_root is not None else None
    main_matches = []
    other_matches = []
    for cand_root, stored_common, stored_common_ino, activated_at in rows:
        if not cand_root or (excl is not None and cand_root == excl):
            continue
        if not project_db_path(cand_root, env=env, ensure=False).exists():
            continue
        if os.path.exists(cand_root):
            cand_common = _git_stdout_path(
                ['git', '-C', cand_root, 'rev-parse', '--path-format=absolute', '--git-common-dir']
            )
            if cand_common is None or Path(cand_common).resolve() != common_resolved:
                if (
                    bool(stored_common)
                    and os.path.normpath(cand_root) == os.path.normpath(stored_common)
                    and _stored_common_moved_to(
                        stored_common, stored_common_ino, activated_at, common_resolved, common_ino, common_btime
                    )
                ):
                    other_matches.append(cand_root)
                continue
            cand_git = _git_stdout_path(
                ['git', '-C', cand_root, 'rev-parse', '--path-format=absolute', '--absolute-git-dir']
            )
            if is_replaced_project_store(cand_root, live_common_dir=cand_common, live_git_dir=cand_git, env=env)[0]:
                continue
            if cand_git is not None and Path(cand_git).resolve() == common_resolved:
                main_matches.append(cand_root)
            else:
                other_matches.append(cand_root)
        else:
            if cand_root.startswith('retired:'):
                if _retired_common_matches_live(
                    stored_common, stored_common_ino, activated_at, common_resolved, common_ino, common_btime
                ):
                    other_matches.append(cand_root)
                continue
            ino_match = _stored_common_moved_to(
                stored_common, stored_common_ino, activated_at, common_resolved, common_ino, common_btime
            )
            norm_cand = os.path.normpath(cand_root)
            wt_entry = unpruned_wts.get(norm_cand)
            stored_match = False
            if stored_common:
                try:
                    stored_match = Path(stored_common).resolve() == common_resolved
                except OSError:
                    stored_match = stored_common == str(common_resolved)
            if wt_entry is None and not stored_match and not ino_match:
                continue
            if stored_common_ino is not None and (common_ino is None or common_ino != stored_common_ino):
                continue
            if activated_at is not None and common_btime is not None and common_btime > activated_at:
                continue
            if wt_entry is not None and activated_at is not None:
                wt_btime = _path_birthtime(wt_entry)
                if wt_btime is not None and wt_btime > activated_at:
                    continue
                gfile = wt_entry / 'gitdir'
                try:
                    if gfile.exists() and gfile.stat().st_mtime > activated_at:
                        continue
                except OSError:
                    continue
            other_matches.append(cand_root)
    return main_matches + other_matches


def project_alias_roots(root, start=None, env=None):
    """Return any secondary catalog project roots sharing the same `--git-common-dir` as `start`/`root`."""
    cat_path = catalog_db_path(env=env, ensure=False)
    if not cat_path.exists():
        return []
    common_raw = None
    for probe in (start, root):
        if probe is None or not os.path.exists(str(probe)):
            continue
        common_raw = _git_stdout_path(
            ['git', '-C', str(probe), 'rev-parse', '--path-format=absolute', '--git-common-dir']
        )
        if common_raw is not None:
            break
    if common_raw is None and root is not None:
        root_str = str(root)
        for cand_root, stored_common, stored_common_ino, activated_at in _existing_catalog_projects(env=env):
            if cand_root == root_str and _absent_catalog_common_matches_store(
                stored_common, stored_common_ino, activated_at
            ):
                common_raw = stored_common
                break
    if common_raw is None:
        return []
    root_str = str(root)
    return [
        cand
        for cand in existing_catalog_roots_for_common_dir(common_raw, exclude_root=root_str, env=env)
        if cand != root_str
    ]


def canonical_project_root(root, env=None):
    """Return the canonical root for `root` (unifying linked/separate checkouts on one store key)."""
    if root is None:
        return None
    root_str = str(root)
    if os.path.exists(root_str):
        return project_root(root_str, env=env) or root_str
    for cand_root, stored_common, stored_common_ino, activated_at in _existing_catalog_projects(env=env):
        if cand_root == root_str and _absent_catalog_common_matches_store(
            stored_common, stored_common_ino, activated_at
        ):
            return _resolve_common_root(Path(stored_common), env=env)
    return root_str


def _resolve_common_root(common_dir, env=None):
    core_wt = _git_stdout_path(['git', '--git-dir', str(common_dir), 'config', '--get', 'core.worktree'])
    if core_wt:
        wt_path = Path(core_wt)
        canonical = str((wt_path if wt_path.is_absolute() else (common_dir / wt_path)).resolve())
    elif common_dir.name == '.git':
        canonical = str(common_dir.parent.resolve())
    else:
        canonical = str(common_dir)
    if not project_db_path(canonical, env=env, ensure=False).exists():
        matches = existing_catalog_roots_for_common_dir(common_dir, env=env)
        for cand in matches:
            if not os.path.exists(cand):
                continue
            cand_git = _git_stdout_path(
                ['git', '-C', cand, 'rev-parse', '--path-format=absolute', '--absolute-git-dir']
            )
            if cand_git is not None and Path(cand_git).resolve() == Path(common_dir).resolve():
                return cand
    return canonical


def project_worktree_info(start=None, env=None):
    """Return `(root, is_linked_worktree, toplevel)` for `start` (default: current directory).

    A linked worktree belongs to the repository of its main worktree (design contract,
    "Vocabulary"): `--show-toplevel` alone would return the linked worktree's own directory, so
    when the absolute git dir (`--absolute-git-dir`) differs from the common dir
    (`--git-common-dir`), the main repository root — the common dir's parent for `.git`, or its
    configured `core.worktree` / separate git dir otherwise — is returned with
    `is_linked_worktree=True` and the worktree's own `--show-toplevel`. A submodule has no such
    split (its git dir equals its common dir), so it keeps its `core.worktree` / `--show-toplevel`
    with `False`.
    """
    start = Path.cwd() if start is None else Path(start)
    toplevel_raw = _git_stdout_path(['git', '-C', str(start), 'rev-parse', '--show-toplevel'])
    if toplevel_raw is None:
        common_raw = _git_stdout_path(
            ['git', '-C', str(start), 'rev-parse', '--path-format=absolute', '--git-common-dir']
        )
        if common_raw is None:
            return None, False, None
        common_dir = Path(common_raw).resolve()
        try:
            start_resolved = start.resolve()
        except OSError:
            start_resolved = start
        if common_dir.name == '.git' or common_dir != start_resolved:
            return None, False, None
        if _git_stdout_path(['git', '--git-dir', str(common_dir), 'rev-parse', '--is-bare-repository']) != 'false':
            return None, False, None
        return _resolve_common_root(common_dir, env=env), False, None
    toplevel = str(Path(toplevel_raw).resolve())
    git_raw = _git_stdout_path(
        ['git', '-C', str(start), 'rev-parse', '--path-format=absolute', '--absolute-git-dir']
    )
    common_raw = _git_stdout_path(
        ['git', '-C', str(start), 'rev-parse', '--path-format=absolute', '--git-common-dir']
    )
    if git_raw is not None and common_raw is not None:
        git_dir = Path(git_raw).resolve()
        common_dir = Path(common_raw).resolve()
        is_linked = git_dir != common_dir
        if common_dir == Path(toplevel) / '.git':
            return toplevel, False, toplevel
        resolved = _resolve_common_root(common_dir, env=env)
        if (
            not is_linked
            and resolved != toplevel
            and not project_db_path(resolved, env=env, ensure=False).exists()
            and project_db_path(toplevel, env=env, ensure=False).exists()
            and not is_replaced_project_store(toplevel, live_common_dir=common_dir, live_git_dir=git_dir, env=env)[0]
        ):
            resolved = toplevel
        return resolved, is_linked, toplevel
    return toplevel, False, toplevel


def _is_separate_git_dir_without_core_worktree(common_dir):
    if common_dir.name == '.git':
        return False
    return not _git_stdout_path(['git', '--git-dir', str(common_dir), 'config', '--get', 'core.worktree'])


def has_harness_profile(start, root=None, checkout_root=None, is_linked=None):
    """Return whether `docs/.doc-profile` exists on disk or in a separate-git-dir common index."""
    for base in (root, checkout_root):
        if base and (Path(base) / 'docs' / '.doc-profile').exists():
            return True
    if not start:
        return False
    linked = bool(is_linked) if is_linked is not None else bool(project_worktree_info(start)[1])
    if not linked:
        return False
    common_raw = _git_stdout_path(
        ['git', '-C', str(start), 'rev-parse', '--path-format=absolute', '--git-common-dir']
    )
    if common_raw is None:
        return False
    common_dir = Path(common_raw).resolve()
    if not _is_separate_git_dir_without_core_worktree(common_dir):
        return False
    if _git_stdout_path(['git', '--git-dir', str(common_dir), 'ls-files', '--error-unmatch', 'docs/.doc-profile']) is not None:
        return True
    return False


def project_root_info(start=None, env=None):
    """Return `(root, is_linked_worktree)` for `start` (default: current directory)."""
    root, is_linked, _toplevel = project_worktree_info(start, env=env)
    return root, is_linked


def project_root(start=None, env=None):
    """The project root of `start` (default: the current directory), or None outside a repository."""
    return project_worktree_info(start, env=env)[0]


def path_project_root_info(file_path, working_dir=None, cache=None):
    """Return `(owner, is_linked, toplevel, dir_exists, resolved_path)` for `file_path`."""
    path = Path(file_path)
    base = Path(working_dir) if working_dir else None
    try:
        resolved = (base / path).resolve() if (not path.is_absolute() and base is not None) else path.resolve()
    except OSError:
        resolved = path
    target_dir = resolved if resolved.is_dir() else resolved.parent
    dir_exists = target_dir.exists()
    cur = target_dir
    while not cur.exists():
        parent = cur.parent
        if parent == cur:
            return None, False, None, dir_exists, str(resolved)
        cur = parent
    key = str(cur)
    if cache is not None and key in cache:
        cached = cache[key]
        if isinstance(cached, tuple):
            owner, is_linked, toplevel = cached
        else:
            owner, is_linked, toplevel = cached, False, cached
    else:
        owner, is_linked, toplevel = project_worktree_info(key)
        if cache is not None:
            cache[key] = (owner, is_linked, toplevel)
    return owner, is_linked, toplevel, dir_exists, str(resolved)


def path_project_root(file_path, working_dir=None, cache=None):
    """Return the live owning Git repository root for `file_path` (file or directory)."""
    return path_project_root_info(file_path, working_dir=working_dir, cache=cache)[0]


def project_slug(root):
    """A filesystem-safe, stable name for a project's database file."""
    digest = hashlib.sha256(str(root).encode()).hexdigest()[:16]
    tail = Path(root).name or 'root'
    safe = ''.join(char if char.isalnum() or char in '-_' else '-' for char in tail)[:40]
    return f'{safe}-{digest}'


def project_db_path(root, env=None, ensure=True):
    """The project's database path. `ensure=False` only computes the path, creating no directory
    — a check for whether a store already exists must never itself create one (a reading
    command or a hook with no store for the repository "answers that there is none and creates
    nothing")."""
    directory = store_root(env) / 'projects'
    if ensure:
        ensure_private_dir(directory)
    return directory / (project_slug(root) + '.sqlite')


def catalog_db_path(env=None, ensure=True):
    directory = store_root(env)
    if ensure:
        ensure_private_dir(directory)
    return directory / 'catalog.sqlite'
