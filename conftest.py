"""Session-wide: no test process in this run can resolve the REAL kit home, or the real memory
store directory, at all.

Milestone review 4 (2026-12-10): the previous guard (`tests/conftest.py`, removed by this
change) snapshotted the real, installed kit home before and after the whole run and asserted
it was unchanged. On a live machine the kit home is the operator's own installed one, which
real client hooks write to continuously; a real `Stop`/`SessionEnd` hook firing seconds after
this suite started legitimately seeded `memory-activated-clients.json` and its own `.lock`
there, correctly, and the guard failed on evidence that had nothing to do with this suite at
all. Comparing a directory other processes write to was the defect, not any individual test,
and the release runs the full suite for roughly fifteen minutes with real sessions active, so
that guard was going to fail again on every release.

Fixed at the point that actually matters: before any test module is imported, `PA2S_HOME`
in `os.environ` is repointed at a fresh, process-private temporary directory nothing else on the
machine has ever heard of. A root-level `conftest.py` loads ahead of every test file this
repository's own test runners collect -- confirmed empirically for both directories the release
script passes to `pytest` (`tests`, and `shared/scripts/tests`, which the milestone review found
this guard did not reach at all). Every later `os.environ` read in this process -- directly,
through `dict(os.environ, ...)`, or inherited by a subprocess that passes no explicit `env=` --
now resolves inside this private directory instead of the real one, so "a test reaches the real
kit home" stops being a possible outcome, rather than something to detect after the fact. A test
that builds its OWN, separate temporary kit home (the established pattern throughout this suite)
is unaffected, since its own explicit value simply takes precedence over this default. `HOME`
itself is left alone: `register.kit_dir()`/`paths.kit_home()` both already check
`PA2S_HOME` before ever falling back to `HOME`, so setting `PA2S_HOME` alone already
closes this specific gap.

Git's global configuration is private in the same way. Many tests commit to a real git repository
without configuring an author, so `GIT_CONFIG_GLOBAL` names a file holding one. The run needs no
`~/.gitconfig` and follows none of its other settings.

The guard this file keeps is now a check on that PRIVATE default, immune to any real,
concurrent session on the same machine: nothing outside this one pytest process has any way to
reach it, so a difference found here means a test in THIS run wrote there without isolating
its own `PA2S_HOME` -- never a hook belonging to someone else's real session.

Milestone review 2 of the ai-new/recall-resume repair (2026-12-10): a store named
`repo-<hash>.sqlite` appeared in the REAL memory store directory
(`~/.local/state/mrcall-ai-kit/memory/projects/`) during this same work, empty and
unreferenced in the catalog. `PA2S_HOME` alone never protected that directory at all --
`memory.paths.store_root` resolves it from `PA2S_MEMORY_HOME`, or `XDG_STATE_HOME`, or
(when neither is set) `Path.home() / '.local/state/pa2s/memory'`, entirely independent
of `PA2S_HOME`. Every test file in this suite that touches the memory store already
passes its own explicit `env` carrying `PA2S_MEMORY_HOME`, so the gap this closes is the
one case that pattern cannot cover: a call that reaches `memory.paths`/`memory.store` with no
explicit `env` at all (bare `os.environ`), or a `subprocess` call whose own `env=` omits it.
Both `PA2S_MEMORY_HOME` and `XDG_STATE_HOME` are repointed here, at the same point and for
the same reason as `PA2S_HOME` above, so neither path `store_root` tries reaches the real
directory by accident; a test building its own, separate store location is unaffected, exactly
as for the kit home. The guard that follows from this checks the PRIVATE directory these two
variables now point at, never the real one -- see milestone review 3's own note on the fixture
below for why watching the real directory itself was the wrong check.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_SHARED = Path(__file__).resolve().parent / "shared"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

# Module level: runs at collection time, before this or any other test module is imported, which
# is what lets every later, unisolated `os.environ` read in this process see it.
_FAKE_KIT_HOME_ROOT = Path(tempfile.mkdtemp(prefix="pa2s-pytest-kithome-"))
# Clear inherited overrides before establishing private canonical defaults.
# Old aliases are also cleared so compatibility tests can select them explicitly.
for _name in (
    "PA2S_HOME", "PA2S_DIR", "PA2S_MEMORY_HOME", "PA2S_BOARD_HOME",
    "PA2S_DASHBOARD_HOME", "PA2S_MEMORY_SLICE_TIMEOUT",
    "PA2S_OPENCODE_RUN_TIMEOUT_MS", "PA2S_SESSION_MEMORY",
    "MRCALL_KIT_HOME", "MRCALL_KIT_DIR", "MRCALL_KIT_MEMORY_HOME", "MRCALL_KIT_BOARD_HOME",
    "MRCALL_KIT_DASHBOARD_HOME", "MRCALL_KIT_MEMORY_SLICE_TIMEOUT",
    "MRCALL_KIT_OPENCODE_RUN_TIMEOUT_MS", "MRCALL_KIT_SESSION_MEMORY",
):
    os.environ.pop(_name, None)
os.environ["PA2S_HOME"] = str(_FAKE_KIT_HOME_ROOT / "kit")
os.environ["PA2S_MEMORY_HOME"] = str(_FAKE_KIT_HOME_ROOT / "memory")
os.environ["XDG_STATE_HOME"] = str(_FAKE_KIT_HOME_ROOT / "xdg-state")
_GIT_CONFIG = _FAKE_KIT_HOME_ROOT / "gitconfig"
_GIT_CONFIG.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n")
os.environ["GIT_CONFIG_GLOBAL"] = str(_GIT_CONFIG)

import memory.register as register  # noqa: E402
import memory.paths as memory_paths  # noqa: E402

# The private default memory store location `PA2S_MEMORY_HOME` now points at -- the same
# directory `memory.paths.store_root()` resolves to for any call in this process that passes no
# explicit `env` of its own (bare `os.environ`).
_DEFAULT_STORE_ROOT = _FAKE_KIT_HOME_ROOT / "memory"


def _snapshot(path: Path):
    if not path.exists():
        return None
    return sorted(
        (str(entry.relative_to(path)), entry.stat().st_size, entry.stat().st_mtime_ns)
        for entry in path.rglob("*") if entry.is_file()
    )


@pytest.fixture(scope="session", autouse=True)
def default_kit_home_stays_as_this_session_left_it():
    default_kit_home = register.kit_dir()
    before = _snapshot(default_kit_home)
    yield
    after = _snapshot(default_kit_home)
    assert after == before, (
        f"a test in this run wrote to the default (private, process-only) kit home "
        f"{default_kit_home} without isolating its own PA2S_HOME: before={before!r} "
        f"after={after!r}. Isolate the test that caused this; never delete this guard."
    )


@pytest.fixture(scope="session", autouse=True)
def memory_store_root_resolves_to_the_private_default():
    """`memory.paths.store_root()` -- called bare, the same way a call with no explicit `env`
    reaches it -- must resolve to the private, process-only directory this file redirected
    `PA2S_MEMORY_HOME`/`XDG_STATE_HOME` to, for the whole run: checked once at the start and
    again at the end, so a test that mutates `os.environ` and restores it incorrectly is caught
    even though no individual assertion inside that test would have failed."""
    assert memory_paths.store_root() == _DEFAULT_STORE_ROOT, (
        f"store_root() resolved to {memory_paths.store_root()!r} at session start, not the "
        f"private default {_DEFAULT_STORE_ROOT!r} this file set up; isolation is broken before "
        f"a single test ran."
    )
    yield
    assert memory_paths.store_root() == _DEFAULT_STORE_ROOT, (
        f"store_root() now resolves to {memory_paths.store_root()!r}, not the private default "
        f"{_DEFAULT_STORE_ROOT!r} -- a test in this run changed PA2S_MEMORY_HOME/"
        f"XDG_STATE_HOME in os.environ and did not restore it."
    )


@pytest.fixture(scope="session", autouse=True)
def default_memory_store_directory_stays_as_this_session_left_it():
    """Milestone review 3 of the ai-new/recall-resume repair (2026-12-10): the previous version
    of this guard watched the REAL memory store directory
    (`~/.local/state/mrcall-ai-kit/memory/projects/`) for any new `*.sqlite` file. A real Codex
    session wrote one there, correctly, during a reviewer's own run of this suite -- the same
    class of defect `default_kit_home_stays_as_this_session_left_it` above was already fixed for:
    comparing a directory other, real processes legitimately write to all day is itself the
    defect, not any test. Fixed the same way: this checks the PRIVATE directory
    `PA2S_MEMORY_HOME`/`XDG_STATE_HOME` now point at by default, immune to any real,
    concurrent session on this machine, byte-for-byte unchanged across the whole run. Every test
    file that touches the memory store already passes its own explicit, separate `env`, so
    nothing legitimate writes here at all; any difference means a test reached the store with no
    isolated `env` of its own."""
    before = _snapshot(_DEFAULT_STORE_ROOT)
    yield
    after = _snapshot(_DEFAULT_STORE_ROOT)
    assert after == before, (
        f"a test in this run wrote to the default (private, process-only) memory store "
        f"directory {_DEFAULT_STORE_ROOT} without isolating its own PA2S_MEMORY_HOME/"
        f"XDG_STATE_HOME: before={before!r} after={after!r}. Isolate the test that caused this; "
        f"never delete this guard."
    )


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_FAKE_KIT_HOME_ROOT, ignore_errors=True)
