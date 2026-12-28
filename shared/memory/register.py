"""Register PA²S memory feature (`recall on` / `recall off`).

Owned by the packaging stream of milestone M2
(docs/execution-plans/2026-12-06-session-recall.md). This module is the one
place that edits a client's own configuration for the memory feature: Claude
Code's `settings.json`, Codex's `hooks.json`, and the OpenCode plugin
directory. It never writes Codex's trust store (`~/.codex/config.toml`) and
never changes a client setting the kit did not itself register; a foreign
hook or plugin in the same event/group is left untouched.

`main(argv)` implements `recall on [CLIENT...]` and `recall off [CLIENT...]`;
`state()` reports, per client, what is registered and what the operator still
has to do, for `recall status` to print. Both are called by the `recall`
entry point (`shared/scripts/session_recall.py`); this module is also
directly runnable for development and testing: `python3 register.py on
claude`.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import sys
from pathlib import Path
import shutil
import tempfile


CLIENTS = ("claude", "codex", "opencode", "agy")
# Activated only when named. The kit's Codex hooks have not been observed in a native
# session since their command was last corrected (docs/memory.md, "Measured support"),
# so a bare `recall on` leaves them out and says so.
NAMED_ONLY = ("codex",)
# Per section 5a of the M2 design contract: Claude Code also gets StopFailure
# and PreCompact; Codex needs neither (no comparable after-compaction need and
# no failed-turn event observed in the probes).
#
# The retired milestone M3 automatic checkpoint request used to add PostToolUse to this set,
# conditionally, whenever its own mid-turn opt-in was set at the moment `recall on claude` ran
# (docs/briefs/2026-12-17-retire-automatic-checkpoint.md retires that request entirely, on every
# client). Claude never registers PostToolUse again: `refresh_registered_commands` and
# `mutate_json` (`recall on claude`) both still remove a kit-owned PostToolUse group an earlier
# install left registered, the same way either already removes any other kit-owned group this
# version no longer wants.
CLAUDE_EVENTS = ("Stop", "StopFailure", "SessionEnd", "SessionStart", "PreCompact")
CODEX_EVENTS = ("Stop", "SessionEnd", "SessionStart")
AGY_EVENTS = ("PreInvocation", "Stop")


def claude_events() -> tuple[str, ...]:
    return CLAUDE_EVENTS


def home() -> Path:
    return Path(os.environ.get("HOME", str(Path.home()))).expanduser()


def kit_dir() -> Path:
    return Path(os.environ.get("PA2S_HOME") or os.environ.get("MRCALL_KIT_HOME", str(home() / ".config" / "pa2s")))


def recall_entry() -> Path:
    return kit_dir() / "recall"


def codex_home() -> Path:
    # Same resolution as shared/memory/paths.py's codex_home(): the real Codex client reads
    # CODEX_HOME when set, $HOME/.codex otherwise. register.py duplicates the one-line lookup
    # rather than importing paths (its own home()/kit_dir() already duplicate paths.py's
    # equivalents) because its docstring promises it also runs standalone, outside the package
    # a relative import would need (`python3 register.py on claude`).
    return Path(os.environ.get("CODEX_HOME", str(home() / ".codex")))


def opencode_adapter() -> Path:
    # Kept outside kit_dir()/"memory": that whole directory is one installed
    # copy (or symlink) of the shared/memory/ Python package, and a second
    # install entry nested inside it would write through a symlinked
    # directory into the checkout itself.
    return kit_dir() / "memory-opencode" / "memory.ts"


def agy_config_dir() -> Path:
    return home() / ".gemini" / "config"


def agy_hooks_path() -> Path:
    return agy_config_dir() / "hooks.json"


def flag_path() -> Path:
    return kit_dir() / "memory.on"


def events(runtime: str) -> tuple[str, ...]:
    if runtime == "claude":
        return claude_events()
    if runtime == "codex":
        return CODEX_EVENTS
    if runtime == "agy":
        return AGY_EVENTS
    raise ValueError(runtime)


def command(event: str, runtime: str) -> str:
    # Review A1: the registered command must never be able to report a blocking exit status to
    # the client, whatever happens to the script it names -- missing (an interrupted uninstall,
    # or a bare `rm` of the entry point by hand), unreadable, or an older revision that does not
    # even recognise the `hook` subcommand (`PA2S_HOME` symlinked into a checkout later
    # checked out to a commit before this feature existed). None of that is something the script
    # itself can defend against once invoked -- `python3` can fail to find or parse the file
    # before a single line of `session_recall.py`'s own code (its own "a hook entry always exits
    # 0" contract, `run_hook_entry`) ever runs. The one place that is always true regardless is
    # the shell this whole string already runs under (both clients' own generic "command" hooks
    # are shell commands, confirmed by the existing quoting here): `; exit 0` forces the overall
    # exit status to 0 no matter what the command before it did, while leaving its stdout -- the
    # text `PreCompact` and the after-compaction `SessionStart` print for the client -- untouched,
    # since it is still the first (and only) command actually run. `is_owned_command` below still
    # matches this exact prefix, so ownership detection (and so `recall off`/uninstall) is
    # unaffected.
    return f'python3 "{recall_entry()}" hook {event} --client {runtime}; exit 0'


def settings_path(runtime: str) -> Path:
    if runtime == "claude":
        return home() / ".claude" / "settings.json"
    if runtime == "codex":
        return codex_home() / "hooks.json"
    if runtime == "agy":
        return agy_hooks_path()
    raise ValueError(runtime)


# Claude Code's documented default when its own `cleanupPeriodDays` setting is unset (design
# contract/docs/memory.md, "deleted after 30 days by default").
CLAUDE_DEFAULT_CLEANUP_DAYS = 30


def retention(runtime: str) -> dict[str, object]:
    """This client's own retention of session files, read from its settings and never changed
    (task B6: a plan deliverable `recall status` must report -- "each client's own retention of
    session files"). Claude Code is the only one of the three with a real setting to read
    (`cleanupPeriodDays` in `settings.json`); Codex only ever compresses an old rollout, and
    OpenCode has no deletion observed at all, so both simply report that nothing is deleted."""
    if runtime != "claude":
        return {"deletes_sessions": False}
    days, used_default = CLAUDE_DEFAULT_CLEANUP_DAYS, True
    try:
        value = read_json(settings_path("claude")).get("cleanupPeriodDays")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            days, used_default = value, False
    except (OSError, ValueError):
        pass
    return {"deletes_sessions": True, "cleanup_period_days": days, "default": used_default}


# Review A1: every registered hook gets an explicit timeout now, not only SessionEnd -- a hang
# (never covered by `command()`'s own `; exit 0`, which only ever runs once the command in
# front of it has actually returned) is the one failure mode that trick cannot defend against,
# and both clients already accept a generic "timeout" field on any hook entry the same way
# (`shared/scripts/scope_guard_register.py`'s own precedent: "timeout": 10 on PreToolUse/
# MessageDisplay/SessionEnd alike, and docs/memory.md's own "Hook trust" row already lists
# "timeout" as one of the fields Codex hashes for every hook definition, generically). 15
# seconds is comfortably above the store's own busy-wait (`store._busy_connect`'s 10s
# `busy_timeout`, the slowest real case this hook can hit, B1) plus the hook's own ~1s import
# budget, so an ordinary call -- near a second on this machine's largest files (docs/memory.md,
# "Cost") -- is never at risk of being cut short by this.
GENERIC_HOOK_TIMEOUT_SECONDS = 15


def hook_for(event: str, runtime: str) -> dict[str, object]:
    hook: dict[str, object] = {"type": "command", "command": command(event, runtime)}
    if runtime == "agy":
        hook["name"] = AGY_HOOK_GROUP
    # Claude Code gives a SessionEnd hook about 1.4s (probe,
    # memory-probes-20261207/claude/NOTES.txt); Codex caps SessionEnd at 3s
    # regardless of what is asked (probe, .../codex/FINDINGS.txt Q2 EXTRA SRC).
    # Both leave headroom for the hook's own one-second import budget. Kept at its own, tighter
    # value -- dictated by the client's own cap on this specific event, not by the generic
    # budget above -- rather than widened to GENERIC_HOOK_TIMEOUT_SECONDS.
    hook["timeout"] = 1 if event == "SessionEnd" else GENERIC_HOOK_TIMEOUT_SECONDS
    return hook


# M4 (task item 4, "Fix while there"): Codex's own PascalCase hook event name, as the camelCase
# `hooks.json` registers it, mapped to the snake_case name Codex's OWN `trusted_hash` key uses
# (`~/.codex/config.toml`'s `[hooks.state."<hooks file>:<event>:<group>:<index>"]`). Confirmed
# against a real `config.toml`/`hooks.json` pair on this machine: the kit's registered `Stop`,
# `SessionEnd` and `SessionStart` hooks there key as `stop`, `session_end` and `session_start`.
# Only the three events `CODEX_EVENTS` actually registers for Codex are named; a future addition
# would need its own entry here too.
_CODEX_EVENT_SNAKE_CASE = {
    "Stop": "stop",
    "SessionEnd": "session_end",
    "SessionStart": "session_start",
}


def codex_hooks_path() -> Path:
    return codex_home() / "hooks.json"


def _codex_trust_table(*, strict=False) -> "dict[str, object] | None":
    """The raw `[hooks.state]` table of Codex's own `~/.codex/config.toml`, read read-only and
    never written by this module (docs/memory.md, "Install and activate": "The kit never writes
    Codex's own hook-trust state"). `{}` when the file is absent, unreadable, or carries no such
    table at all -- advisory only, so a missing or foreign file is silently nothing to report,
    never a raised error. `None` when the file is there and this Python cannot parse it: `tomllib`
    came with Python 3.11, and the kit runs from 3.9. Strict inspection also returns `None`
    when an existing file cannot be read or parsed, distinguishing that from an absent record."""
    try:
        text = (codex_home() / "config.toml").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError):
        return None if strict else {}
    try:
        import tomllib
    except ImportError:
        return None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None if strict else {}
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return {}
    state = hooks.get("state")
    return state if isinstance(state, dict) else {}


def _owned_hook_location(runtime: str, event: str) -> "tuple[int, int] | None":
    """`(group_index, hook_index)` of the kit's OWN hook inside `event`'s own list of groups in
    `runtime`'s hooks file, located by content (`is_owned_group`'s own test, and a `command`
    match against the exact entry `_owned_hook_in_group` already extracts) -- never assumed to
    sit at `0, 0`. Milestone review 1, finding 3: `mutate_json` appends the kit's own group
    AFTER every group already present for that event, so a foreign hook the kit itself also
    registers in the same file (the scope guard's own `SessionEnd`, `auto_av`'s own `Stop`) can
    push the kit's group to index 1 or later; a fixed `0:0` would then read THAT foreign group's
    own trust entry and report it as the kit's. `None` when this event has no owned group in
    the file at all."""
    value = read_json(settings_path(runtime))
    hooks = value.get("hooks", {})
    if not isinstance(hooks, dict):
        return None
    groups = hooks.get(event)
    if not isinstance(groups, list):
        return None
    for group_index, group in enumerate(groups):
        owned = _owned_hook_in_group(group)
        if owned is None:
            continue
        hook_list = group.get("hooks") if isinstance(group, dict) else None
        if isinstance(hook_list, list):
            for hook_index, item in enumerate(hook_list):
                if item is owned:
                    return group_index, hook_index
        return group_index, 0
    return None


def codex_trust(events_to_check: "tuple[str, ...] | None" = None, *, strict=False) -> dict[str, object]:
    """Whether the operator has trusted the kit's own Codex hook definitions, read from Codex's
    own `config.toml` (never written here). The kit's own hook's actual position within its own
    event -- never assumed to be group 0, hook 0 -- is located first (`_owned_hook_location`,
    milestone review 1, finding 3), then that one composite key is read; this never computes or
    compares a hash itself, because how Codex derives its own `trusted_hash` from a hook's
    definition is not established (docs/memory.md: "current definition match not verified").

    Returns `{"entries": {event: {"trusted_hash": str|None, "enabled": bool}}, "missing": [...],
    "disabled": [...], "unreadable": bool}`: `unreadable` is true when this Python cannot parse the
    record at all, and then the other three are empty and say nothing about trust; `missing` names
    an event in `events_to_check` (default `CODEX_EVENTS`) with no owned group registered at all,
    or none at the key its own located position names;
    `disabled` names one whose own entry sets `enabled = false` (Codex's own `config.toml` makes
    this field optional per entry, defaulting to trusted and on when absent -- a real `config.
    toml` on this machine has shown an entry with no `enabled` key sitting beside one that
    explicitly sets `enabled = false`, confirming the field is genuinely per-entry rather than
    file-wide)."""
    events_to_check = events_to_check if events_to_check is not None else CODEX_EVENTS
    table = _codex_trust_table(strict=strict)
    hooks_path = str(codex_hooks_path())
    entries: dict[str, object] = {}
    missing: list[str] = []
    disabled: list[str] = []
    if table is None:
        return {"entries": entries, "missing": missing, "disabled": disabled, "unreadable": True}
    for event in events_to_check:
        snake = _CODEX_EVENT_SNAKE_CASE.get(event)
        location = _owned_hook_location("codex", event) if snake else None
        if location is None:
            missing.append(event)
            continue
        group_index, hook_index = location
        key = f"{hooks_path}:{snake}:{group_index}:{hook_index}"
        row = table.get(key)
        if not isinstance(row, dict):
            missing.append(event)
            continue
        enabled = row.get("enabled", True) is not False
        entries[event] = {"trusted_hash": row.get("trusted_hash"), "enabled": enabled}
        if not enabled:
            disabled.append(event)
    return {"entries": entries, "missing": missing, "disabled": disabled, "unreadable": False}


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve(strict=False)
    except OSError:
        return path


def _recall_path_from_command(value: object) -> Path | None:
    if not isinstance(value, str) or not value.startswith('python3 "'):
        return None
    end = value.find('" hook ', 9)
    if end <= 9:
        return None
    return Path(value[9:end]).expanduser()


def _resolve_no_follow_leaf(path: Path) -> Path:
    if path.name in ("", ".", ".."):
        return _safe_resolve(path)
    return _safe_resolve(path.parent) / path.name


def _matches_recall_entry(reg_recall: Path, entry: Path) -> bool:
    reg = reg_recall.expanduser()
    ent = entry.expanduser()
    kit_target = _safe_resolve(ent.parent)
    ent_in_kit = kit_target / ent.name
    cur = _resolve_no_follow_leaf(reg)
    seen: set[Path] = set()
    for _ in range(32):
        if cur == ent or cur == ent_in_kit:
            return True
        if cur.name == ent.name and _safe_resolve(cur.parent) == kit_target:
            return True
        if cur in seen:
            break
        seen.add(cur)
        try:
            if not cur.is_symlink():
                break
            raw = os.readlink(cur)
        except OSError:
            break
        target = Path(raw)
        if not target.is_absolute():
            target = cur.parent / target
        cur = _resolve_no_follow_leaf(target)
    return _safe_resolve(reg) == ent_in_kit


def is_owned_command(value: object) -> bool:
    reg = _recall_path_from_command(value)
    return reg is not None and _matches_recall_entry(reg, recall_entry())


def is_owned_group(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    hooks = value.get("hooks")
    if not isinstance(hooks, list):
        return False
    return any(isinstance(item, dict) and is_owned_command(item.get("command")) for item in hooks)


def read_json(path: Path) -> dict[str, object]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot read {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"{path} must contain a JSON object")
    return value


def atomic_json(path: Path, value: dict[str, object], dry_run: bool) -> None:
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".memory.bak"))
    fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(raw)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


AGY_HOOK_GROUP = "pa2s-memory"
LEGACY_AGY_HOOK_GROUP = "mrcall-memory"


def _hooks_key(runtime: str) -> str:
    return AGY_HOOK_GROUP if runtime == "agy" else "hooks"


def _registered_hook_groups(value, runtime):
    keys = (AGY_HOOK_GROUP, LEGACY_AGY_HOOK_GROUP) if runtime == "agy" else ("hooks",)
    return [value[key] for key in keys if isinstance(value.get(key), dict)]


def _migrate_agy_group(value):
    """Move only our per-event commands; preserve foreign entries and their group state."""
    legacy = value.get(LEGACY_AGY_HOOK_GROUP)
    if not isinstance(legacy, dict):
        return False
    owned = {
        event: [entry for entry in entries if _owned_hook_in_slot(entry, "agy") is not None]
        for event, entries in legacy.items() if isinstance(entries, list)
    }
    owned = {event: entries for event, entries in owned.items() if entries}
    if not owned:
        return False
    current = value.get(AGY_HOOK_GROUP)
    if current is None:
        current = {}
        if "enabled" in legacy:
            current["enabled"] = legacy["enabled"]
        value[AGY_HOOK_GROUP] = current
    elif not isinstance(current, dict):
        raise RuntimeError("canonical Antigravity memory hook group is foreign or malformed")
    elif (current.get("enabled") is False) != (legacy.get("enabled") is False):
        raise RuntimeError("Antigravity memory hook groups have conflicting enabled states")
    for event, entries in owned.items():
        target = current.setdefault(event, [])
        if not isinstance(target, list):
            raise RuntimeError(f"canonical Antigravity memory event {event} is malformed")
        # Only one owned handler per event, including an interrupted earlier migration.
        others = [entry for entry in target if _owned_hook_in_slot(entry, "agy") is None]
        if event in AGY_EVENTS:
            others.append(hook_for(event, "agy"))
        if others:
            current[event] = others
        else:
            current.pop(event, None)
        remaining = [entry for entry in legacy[event] if _owned_hook_in_slot(entry, "agy") is None]
        if remaining:
            legacy[event] = remaining
        else:
            del legacy[event]
    if not any(key != "enabled" for key in legacy):
        value.pop(LEGACY_AGY_HOOK_GROUP, None)
    return True


def _is_flat_runtime(runtime: str) -> bool:
    return runtime == "agy"


def _owned_hook_in_slot(slot: object, runtime: str) -> dict[str, object] | None:
    if _is_flat_runtime(runtime):
        if isinstance(slot, dict) and is_owned_command(slot.get("command")):
            return slot
        return None
    return _owned_hook_in_group(slot)


def registered_events(runtime: str) -> set[str]:
    value = read_json(settings_path(runtime))
    return {
        event for hooks in _registered_hook_groups(value, runtime)
        for event, groups in hooks.items()
        if isinstance(groups, list) and any(_owned_hook_in_slot(group, runtime) is not None for group in groups)
    }


def _owned_hook_in_group(group: object) -> dict[str, object] | None:
    """The kit's own hook entry inside an owned group, or `None`. `is_owned_group` already
    confirms one exists; this is the one place that actually reads it back out, for comparing
    its own `command`/`timeout` against what this version would register right now."""
    if not isinstance(group, dict):
        return None
    hooks = group.get("hooks")
    if not isinstance(hooks, list):
        return None
    for item in hooks:
        if isinstance(item, dict) and is_owned_command(item.get("command")):
            return item
    return None


def _hook_matches(owned: dict[str, object], expected: dict[str, object], runtime: str) -> bool:
    if owned.get("command") != expected.get("command") or owned.get("timeout") != expected.get("timeout"):
        return False
    if _is_flat_runtime(runtime):
        return owned.get("name") == expected.get("name") and owned.get("type") == expected.get("type")
    return True


def current_events(runtime: str) -> set[str]:
    """Review finding 2: a registered event whose own stored hook entry is the kit's
    but whose `command`/`timeout` no longer equals what `hook_for(event, runtime)` would write
    today must not be reported the same as a genuinely current one."""
    value = read_json(settings_path(runtime))
    hooks = value.get(_hooks_key(runtime), {})
    if not isinstance(hooks, dict):
        return set()
    found = set()
    for event in registered_events(runtime):
        groups = hooks.get(event)
        if not isinstance(groups, list):
            continue
        expected = hook_for(event, runtime)
        for group in groups:
            owned = _owned_hook_in_slot(group, runtime)
            if owned is not None and _hook_matches(owned, expected, runtime):
                found.add(event)
                break
    return found


def refresh_registered_commands(runtime: str, dry_run: bool, *, rename: bool = True) -> bool:
    """Review round 2, finding 2: upgrades the `command`/`timeout` of each event this runtime
    ALREADY has one of the kit's own groups under, to whatever `hook_for` would write right now
    -- never adds an event, and scans every key `hooks` itself actually holds, not only
    `events(runtime)`, so an upgrade run touches exactly what is really in the file.

    Also removes a kit-owned group under an event no longer in `events(runtime)` at all (never a
    foreign hook on that same event) -- the one way this installed version retires an event a
    previous one used to register, e.g. the `PostToolUse` entry an install made before
    docs/briefs/2026-12-17-retire-automatic-checkpoint.md retired the automatic checkpoint
    request that was PostToolUse's only use on Claude: a later, unrelated `install.sh` run must
    still remove that stale entry rather than leave it registered (and paid for on every tool
    call) forever.

    On OpenCode, move the owned predecessor plugin link to the current name.
    Returns whether anything actually changed."""
    if runtime == "opencode":
        return mutate_opencode(True, dry_run) if rename and opencode_enabled() else False
    path = settings_path(runtime)
    value = read_json(path)
    changed = runtime == "agy" and rename and _migrate_agy_group(value)
    hooks_key = LEGACY_AGY_HOOK_GROUP if runtime == "agy" and not rename else _hooks_key(runtime)
    if hooks_key not in value:
        hooks_key = _hooks_key(runtime)
    hooks = value.get(hooks_key)
    if not isinstance(hooks, dict):
        return False
    expected = set(events(runtime))
    for event in list(hooks.keys()):
        groups = hooks.get(event)
        if not isinstance(groups, list):
            continue
        if event not in expected:
            kept = [group for group in groups if _owned_hook_in_slot(group, runtime) is None]
            if kept != groups:
                changed = True
                if kept:
                    hooks[event] = kept
                else:
                    hooks.pop(event, None)
            continue
        expected_hook = hook_for(event, runtime)
        if runtime == "agy":
            expected_hook["name"] = hooks_key
        for group in groups:
            owned = _owned_hook_in_slot(group, runtime)
            if owned is None:
                continue
            if not _hook_matches(owned, expected_hook, runtime):
                owned["command"] = expected_hook["command"]
                owned["timeout"] = expected_hook["timeout"]
                if _is_flat_runtime(runtime):
                    owned["name"] = expected_hook["name"]
                    owned["type"] = expected_hook["type"]
                changed = True
    if not hooks:
        value.pop(hooks_key, None)
    if changed:
        atomic_json(path, value, dry_run)
    return changed


def _agy_group_disabled(value: dict[str, object]) -> bool:
    return any(hooks.get("enabled") is False and any(
        isinstance(entries, list) and any(_owned_hook_in_slot(entry, "agy") is not None for entry in entries)
        for entries in hooks.values()
    ) for hooks in _registered_hook_groups(value, "agy"))


def json_enabled(runtime: str) -> bool:
    expected = set(events(runtime))
    if not expected or registered_events(runtime) != expected:
        return False
    if runtime == "agy" and _agy_group_disabled(read_json(settings_path("agy"))):
        return False
    return True


def mutate_json(runtime: str, enable: bool, dry_run: bool) -> bool:
    path = settings_path(runtime)
    value = read_json(path)
    if runtime == "agy" and not enable:
        changed = False
        for key in (AGY_HOOK_GROUP, LEGACY_AGY_HOOK_GROUP):
            hooks = value.get(key)
            if not isinstance(hooks, dict):
                continue
            removed = False
            for event, entries in list(hooks.items()):
                if not isinstance(entries, list):
                    continue
                kept = [entry for entry in entries if _owned_hook_in_slot(entry, runtime) is None]
                if kept != entries:
                    removed = True
                    if kept:
                        hooks[event] = kept
                    else:
                        del hooks[event]
            if removed:
                changed = True
                if not any(event != "enabled" for event in hooks):
                    value.pop(key, None)
        if changed:
            atomic_json(path, value, dry_run)
        return changed
    changed = runtime == "agy" and _migrate_agy_group(value)
    hooks_key = _hooks_key(runtime)
    hooks = value.get(hooks_key)
    if hooks is None and not enable:
        return False
    if hooks is None:
        hooks = {}
        value[hooks_key] = hooks
    if not isinstance(hooks, dict):
        raise RuntimeError(f"{path}: `{hooks_key}` must be a JSON object")
    if runtime == "agy" and enable and hooks.get("enabled") is False:
        hooks.pop("enabled", None)
        changed = True
    expected = set(events(runtime))
    # Scanning every event `hooks` already holds, not only `expected`, is what removes a
    # kit-owned group under an event this installed version no longer registers at all -- e.g.
    # the `PostToolUse` entry an earlier install made for the retired milestone M3 automatic
    # checkpoint request (docs/briefs/2026-12-17-retire-automatic-checkpoint.md) -- while this
    # loop still leaves a foreign (non-kit) hook on an unrelated event name untouched.
    for event in set(hooks) | expected:
        if runtime == "agy" and event == "enabled":
            continue
        groups = hooks.get(event)
        want = enable and event in expected
        if groups is None and not want:
            continue
        if groups is None:
            groups = []
            hooks[event] = groups
        if not isinstance(groups, list):
            raise RuntimeError(f"{path}: `{hooks_key}.{event}` must be a JSON array")
        kept = [group for group in groups if _owned_hook_in_slot(group, runtime) is None]
        if want:
            kept.append(hook_for(event, runtime) if _is_flat_runtime(runtime) else {"hooks": [hook_for(event, runtime)]})
        if kept != groups:
            hooks[event] = kept
            changed = True
        if not kept:
            hooks.pop(event, None)
            changed = True
    if runtime == "agy" and not enable and all(k == "enabled" for k in hooks):
        hooks.pop("enabled", None)
    if not hooks:
        value.pop(hooks_key, None)
    if changed:
        atomic_json(path, value, dry_run)
    return changed


def opencode_plugin() -> Path:
    return home() / ".config" / "opencode" / "plugins" / "pa2s-memory.ts"


def legacy_opencode_plugin() -> Path:
    return opencode_plugin().with_name("mrcall-memory.ts")


def _owned_plugin(path):
    return path.is_symlink() and path.lstat().st_uid == os.getuid() and path.resolve(strict=False) == opencode_adapter().resolve(strict=False)


def opencode_enabled() -> bool:
    return any(_owned_plugin(path) for path in (opencode_plugin(), legacy_opencode_plugin()))


def mutate_opencode(enable: bool, dry_run: bool) -> bool:
    active = opencode_plugin()
    legacy = legacy_opencode_plugin()
    source = opencode_adapter()
    owned_active, owned_legacy = _owned_plugin(active), _owned_plugin(legacy)
    if enable:
        if not source.exists():
            raise RuntimeError(f"memory OpenCode plugin is not installed: {source}")
        if (active.exists() or active.is_symlink()) and not owned_active:
            raise RuntimeError(f"refusing to replace foreign OpenCode plugin: {active}")
        if not dry_run:
            if not owned_active:
                active.parent.mkdir(parents=True, exist_ok=True)
                active.symlink_to(source)
                if owned_legacy:
                    legacy.unlink()
            elif owned_legacy:
                legacy.unlink()
        return not owned_active or owned_legacy
    if not dry_run:
        for path, owned in ((active, owned_active), (legacy, owned_legacy)):
            if owned:
                path.unlink()
    return owned_active or owned_legacy


def _file_contains_all(path: Path, markers: tuple[str, ...]) -> bool:
    try:
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return all(marker in text for marker in markers)


def _has_recall_skill(path: Path) -> bool:
    return any(_file_contains_all(path, (name, "recall")) for name in ("PA2S_HOME", "MRCALL_KIT_HOME"))


def _has_checkpoint_skill(path):
    return any(_file_contains_all(path, (marker,)) for marker in (
        "===PA2S-CHECKPOINT-BEGIN===", "===MRCALL-CHECKPOINT-BEGIN==="
    ))


def _has_kit_client_files(runtime: str) -> bool:
    if runtime == "opencode":
        return opencode_adapter().exists()
    if runtime == "claude":
        return _has_recall_skill(
            home() / ".claude" / "skills" / "recall" / "SKILL.md"
        ) or _has_checkpoint_skill(home() / ".claude" / "commands" / "ai-new.md")
    if runtime == "codex":
        return _has_recall_skill(
            home() / ".agents" / "skills" / "recall" / "SKILL.md"
        ) or _has_checkpoint_skill(home() / ".agents" / "skills" / "ai-new" / "SKILL.md")
    if runtime == "agy":
        return _has_recall_skill(
            agy_config_dir() / "skills" / "recall" / "SKILL.md"
        ) or _has_checkpoint_skill(agy_config_dir() / "skills" / "ai-new" / "SKILL.md")
    return False


def _has_installed_client_layout() -> bool:
    return (kit_dir() / "installed.tsv").exists() or any(
        _has_kit_client_files(c) for c in ("claude", "codex", "agy")
    )


def installed(runtime: str) -> bool:
    if runtime == "opencode":
        return opencode_adapter().exists()
    if runtime == "agy":
        return recall_entry().exists() and _has_kit_client_files("agy")
    if not recall_entry().exists():
        return False
    if _has_installed_client_layout():
        return _has_kit_client_files(runtime)
    return True


def _bare_on_targets(held: list[str]) -> list[str]:
    """Select non-`NAMED_ONLY` clients actually installed on this machine for bare `recall on`."""
    candidates = [name for name in CLIENTS if name not in held]
    has_recall = recall_entry().exists()
    layout_known = _has_installed_client_layout()
    oc_installed = opencode_adapter().exists()
    selected = []
    for name in candidates:
        if name == "opencode":
            if oc_installed:
                selected.append(name)
        elif name == "claude":
            if layout_known:
                if has_recall and _has_kit_client_files("claude"):
                    selected.append(name)
            elif has_recall and not oc_installed:
                selected.append(name)
        elif name == "agy":
            if has_recall and _has_kit_client_files("agy"):
                selected.append(name)
    return selected


def any_registered() -> bool:
    return (
        bool(registered_events("claude"))
        or bool(registered_events("codex"))
        or bool(registered_events("agy"))
        or opencode_enabled()
    )


def active_clients() -> list[str]:
    found = []
    if registered_events("claude"):
        found.append("claude")
    if registered_events("codex"):
        found.append("codex")
    if opencode_enabled():
        found.append("opencode")
    if registered_events("agy"):
        found.append("agy")
    return found


def write_flag(dry_run: bool) -> None:
    """Writes the activation time only when the flag is absent (task B3): a staged activation
    (Claude Code and OpenCode now, Codex days later) must keep the FIRST client's own activation
    time, never move it forward on a later `recall on` for another client -- the importer marks
    a message `open` only when it is newer than this time, so rewriting it on every `recall on`
    would turn every message imported in between, and every message of a client not yet
    imported through a hook, into `imported` rather than `open`."""
    if dry_run or flag_path().exists():
        return
    flag_path().parent.mkdir(parents=True, exist_ok=True)
    flag_path().write_text(
        datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds") + "\n",
        encoding="utf-8",
    )


def remove_flag(dry_run: bool) -> None:
    if dry_run:
        return
    flag_path().unlink(missing_ok=True)


def activated_clients_path() -> Path:
    return kit_dir() / "memory-activated-clients.json"


def read_activated_clients() -> dict[str, bool]:
    """`recall on CLIENT`/`recall off CLIENT` record THAT client here, and
    `seed_activated_clients` below fills in any client still absent the first time a
    write-capable path runs, so a reader can tell "on" from "off" from "not decided yet" for
    each client without ever reading a client's own current registration or this project's
    store as evidence of its activation (milestone review 2, 2026-12-09, finding 1: every
    import fills a project's store from every client's own session files regardless of whether
    that client's hooks were ever registered, so a store holding a session is not evidence a
    hook was ever on). A client absent here has not yet been reached by a hook entry, `recall
    on`/`recall off`, or `recall import` since this record began existing on this machine; the
    startup health check (`slices._registration_losses`) reports nothing at all for it until
    one of those runs."""
    try:
        value = read_json(activated_clients_path())
    except RuntimeError:
        return {}
    return {name: bool(value[name]) for name in CLIENTS if name in value}


@contextlib.contextmanager
def _locked_activated_clients():
    """Milestone review 3 (2026-12-09), N3 (the reviewer's own unreproduced race): a first-ever
    seed from a hook (`seed_activated_clients`, below) and an explicit `recall on X`/`off X`
    (`_write_activated_clients`, right below this) each read the whole record, modify their own
    part of it, and write the whole thing back; without serialising the two, a seed that reads
    the file BEFORE a concurrent `recall on X` has written its own change, then writes AFTER,
    would overwrite that change with its own, now-stale copy -- a lost update, not merely a
    torn write (`atomic_json`'s own rename already rules out a torn write on its own). Locked
    on a SEPARATE lock-file path, never the JSON file itself: `atomic_json` replaces that file
    by rename on every write, so a lock held on the path, rather than the still-open file
    descriptor behind it, could end up locking a file nothing points at any more."""
    path = activated_clients_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.parent / (path.name + ".lock")
    with open(lock_path, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _write_activated_clients(clients: list[str], on: bool, dry_run: bool) -> None:
    if dry_run:
        return
    with _locked_activated_clients():
        path = activated_clients_path()
        value = read_json(path) if path.exists() else {}
        changed = False
        for name in clients:
            if value.get(name) is not on:
                value[name] = on
                changed = True
        if changed:
            atomic_json(path, value, dry_run)


def record_activated_clients(clients: list[str], dry_run: bool) -> None:
    _write_activated_clients(clients, True, dry_run)


def clear_activated_clients(clients: list[str], dry_run: bool) -> None:
    _write_activated_clients(clients, False, dry_run)


def seed_activated_clients(dry_run: bool = False) -> None:
    """Milestone review 2 (2026-12-09), finding 1's own repair: fills in, for each client ABSENT
    from the per-client record, that one client's CURRENT registration (fully registered ->
    `True`, otherwise -> `False`) -- never a project's store, which is not evidence of
    activation at all. A client already present keeps its own recorded value untouched; this
    never overwrites an explicit `recall on`/`recall off` or a previous seed.

    Called only from a path that already writes -- a hook entry (`session_recall.py::_do_hook`),
    `recall on`/`recall off` (`main`, below, before it processes its own targets, so a client
    this call does not name gets seeded from its own current state too), and `recall import`
    (`session_recall.py::cmd_import`) -- never from the read-only startup health check itself.

    Locked against `_write_activated_clients` (N3, `_locked_activated_clients`'s own comment)
    so a concurrent `recall on X` never loses its own write to this one, or the reverse."""
    if dry_run:
        return
    activated = read_activated_clients()
    missing = [name for name in CLIENTS if name not in activated]
    if not missing:
        return
    with _locked_activated_clients():
        path = activated_clients_path()
        value = read_json(path) if path.exists() else {}
        changed = False
        for name in missing:
            if name in value:
                continue
            seed = opencode_enabled() if name == "opencode" else json_enabled(name)
            value[name] = seed
            changed = True
        if changed:
            atomic_json(path, value, dry_run)


def state() -> dict[str, object]:
    """Per client: what is registered, installed and left for the operator.

    Shape:
        {"claude": {"installed": bool, "registered_events": [...],
                     "expected_events": [...], "enabled": bool, "todo": [...],
                     "retention": {...}},
         "codex": {same shape},
         "opencode": {"installed": bool, "enabled": bool, "todo": [...], "retention": {...}},
         "activation_flag": <ISO time string> or None}

    `recall status` (owned by the core command) renders this; this function
    only establishes the facts, and never changes a client setting. `retention`
    (task B6, a plan deliverable) is read from each client's own settings.

    `enabled` (review finding 2) is false whenever a registered event's own owned hook is a
    STALE form -- present (`registered_events`, by prefix) but not matching what `hook_for`
    would write today (`current_events`, exact command/timeout) -- never reported as healthy
    just because the kit's own prefix is there. `todo` then names the exact fix: re-run `recall
    on RUNTIME`, which `mutate_json` already rewrites the owned group with, in place, foreign
    hooks untouched.
    """
    result: dict[str, object] = {}
    for runtime in ("claude", "codex", "agy"):
        present = registered_events(runtime)
        current = current_events(runtime)
        expected = set(events(runtime))
        stale = present - current
        todo: list[str] = []
        if stale:
            todo.append(
                f"the {runtime} hook definition for {', '.join(sorted(stale))} is an older form; "
                f"run `recall on {runtime}` to upgrade it in place"
            )
        if runtime == "codex" and present:
            # M4 (task item 4, "Fix while there"): read Codex's own hook-trust state
            # (`~/.codex/config.toml`'s `[hooks.state...]`) for every event actually registered
            # (`present`, not the fixed `CODEX_EVENTS`, so an event this run does not expect --
            # already reported `stale` above -- is not ALSO reported as never trusted). The
            # reminder clears once every one of them has a trust entry at all; it is never
            # reported as a confirmed MATCH, since how Codex derives `trusted_hash` from a hook's
            # own definition is not established here.
            trust = codex_trust(tuple(sorted(present)))
            if trust["unreadable"]:
                todo.append(
                    "Codex's trust record cannot be read on this Python "
                    f"({sys.version_info.major}.{sys.version_info.minor}; reading it needs 3.11 or "
                    "later), so check in Codex, with /hooks, that the kit's hooks are trusted and enabled"
                )
            elif trust["missing"]:
                todo.append(
                    "trust the kit's hook definitions once in Codex for "
                    + ", ".join(trust["missing"])
                    + " (start the TUI, choose \"Trust all and continue\", or /hooks -> review)"
                )
            else:
                todo.append("trust present, current definition match not verified")
            if trust["disabled"]:
                todo.append(
                    "Codex has the trusted hook for " + ", ".join(sorted(trust["disabled"]))
                    + " disabled (its own config.toml sets enabled = false); re-enable it there, "
                    "e.g. with /hooks, or it will not run"
                )
            if stale:
                todo.append(
                    "re-running `recall on codex` changes the hashed hook definition Codex "
                    "trusted before, so it must be trusted again there too"
                )
        disabled_in_cfg = runtime == "agy" and bool(present) and _agy_group_disabled(read_json(settings_path("agy")))
        if disabled_in_cfg:
            todo.append(
                "Antigravity CLI has its PA²S memory hook group disabled (`enabled = false`); "
                "run `recall on agy` (or remove `enabled = false` in ~/.gemini/config/hooks.json) to re-enable it"
            )
        result[runtime] = {
            "installed": installed(runtime),
            "registered_events": sorted(present),
            "expected_events": sorted(expected),
            "enabled": present == expected and not stale and not disabled_in_cfg,
            "todo": todo,
            "retention": retention(runtime),
        }
    result["opencode"] = {
        "installed": installed("opencode"),
        "enabled": opencode_enabled(),
        "todo": [],
        "retention": retention("opencode"),
    }
    result["activation_flag"] = (
        flag_path().read_text(encoding="utf-8").strip() if flag_path().exists() else None
    )
    return result


def main(argv: list[str]) -> int:
    # "unregister" is accepted as an alias for "off", for uninstall.sh to call
    # uniformly with the scope-guard/verification-warnings registration scripts.
    parser = argparse.ArgumentParser(prog="recall", description=__doc__)
    parser.add_argument("action", choices=("on", "off", "unregister"))
    parser.add_argument("clients", nargs="*", choices=CLIENTS)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    enable = args.action == "on"
    held = [name for name in NAMED_ONLY if enable and not args.clients]
    if args.clients:
        targets = args.clients
    elif enable:
        targets = _bare_on_targets(held)
    else:
        targets = list(CLIENTS)
    try:
        has_codex_only = (
            enable
            and not targets
            and held
            and recall_entry().exists()
            and _has_kit_client_files("codex")
        )
        if enable and not targets and not has_codex_only:
            raise RuntimeError("memory is not installed for any client")
        seed_activated_clients(args.dry_run)
        for runtime in targets:
            if enable and not installed(runtime):
                raise RuntimeError(f"memory for {runtime} is not installed")
            if runtime == "opencode":
                mutate_opencode(enable, args.dry_run)
            else:
                mutate_json(runtime, enable, args.dry_run)
        if targets:
            if enable:
                write_flag(args.dry_run)
                record_activated_clients(targets, args.dry_run)
            else:
                clear_activated_clients(targets, args.dry_run)
                if not any_registered():
                    remove_flag(args.dry_run)
            verb = "would enable" if args.dry_run and enable else "would disable" if args.dry_run else "enabled" if enable else "disabled"
            print(f"memory for {', '.join(targets)}: {verb}")
        for name in held:
            print(f"memory for {name}: left as it is; `recall on {name}` activates it by name")
        return 0
    except RuntimeError as exc:
        print(f"recall: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
