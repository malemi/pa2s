#!/usr/bin/env python3
"""Show or switch the machine's agent budget, refresh models, or set auto refresh.

Copy installations keep every budget's rendering in the kit's home. A switch
uses those files offline; a refresh uses the free catalogue and changes only
the model lines of owned files. Symlink installations can switch budgets and
refresh their source checkout with resolve-models.py --apply.

`--report`, which /ai-budget passes, prints refusals on stdout and exits 0,
because OpenCode ignores the shell command's stderr and exit status.
"""
from __future__ import annotations

import datetime
import hashlib
import importlib.util
import json
import os
import pathlib
import stat
import sys
import tempfile
from typing import Callable, NamedTuple

sys.dont_write_bytecode = True

from budget_cron import BudgetBusy, CronError, auto_status, budget_lock, set_auto

BUDGETS = ("low", "medium", "high")
DEFAULT = "medium"
HOME = pathlib.Path.home()
KIT = pathlib.Path(os.environ.get("PA2S_HOME") or os.environ.get("MRCALL_KIT_HOME", str(HOME / ".config" / "pa2s")))
BUDGET_FILE = KIT / "budget"
MANIFEST = KIT / "installed.tsv"
RENDERINGS = KIT / "agents"
MODELS = KIT / "models.json"
SHIPPED_MODELS = KIT / "shipped-models.json"
PENDING = KIT / ".ai-budget-pending.json"
LOG_FILE = KIT / "ai-budget.log"
CODEX_AGENTS = HOME / ".codex" / "agents"
AGY_AGENTS = HOME / ".gemini" / "config" / "agents"
RUNTIMES = {
    "claude": (HOME / ".claude" / "agents", "Claude Code"),
    "opencode": (HOME / ".config" / "opencode" / "agents", "OpenCode"),
}
TAKES_EFFECT = {
    "claude": "the next delegation runs on these models, in sessions already open too.",
    "opencode": "an OpenCode started from now on runs on these models; one already running "
                "keeps its old models, in new sessions too, until it is restarted.",
}
SYMLINK_REFRESH = ("cannot refresh a symlink installation; run resolve-models.py --apply "
                   "in the source checkout, then build-agents.py to regenerate its agents.")


class Refused(Exception):
    """The operation cannot be made safely."""


class Entry(NamedTuple):
    mode: str
    source: str
    backup: str
    digest: str


class Move(NamedTuple):
    path: pathlib.Path
    old: Entry
    new: Entry
    data: bytes | None
    permissions: int | None


def installed() -> dict[pathlib.Path, Entry]:
    latest = {}
    if MANIFEST.is_symlink() or (MANIFEST.exists() and not MANIFEST.is_file()):
        raise Refused(f"{MANIFEST} is not a regular file")
    if not MANIFEST.exists():
        return latest
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if len(fields) >= 4 and fields[2]:
            backup = fields[4] if len(fields) > 4 else ""
            digest = fields[5] if len(fields) > 5 else ""
            latest[pathlib.Path(fields[2])] = Entry(fields[1], fields[3], backup, digest)
    return latest


def copy_digest(data: bytes, permissions: int) -> str:
    records = [[".", stat.S_IFREG, permissions, hashlib.sha256(data).hexdigest()]]
    return hashlib.sha256(json.dumps(records, ensure_ascii=True,
                                   separators=(",", ":")).encode()).hexdigest()


def copy_snapshot(path: pathlib.Path) -> tuple[bytes, int] | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            return handle.read(), stat.S_IMODE(info.st_mode)
    except (FileNotFoundError, IsADirectoryError):
        return None
    except OSError:
        if path.is_symlink():
            return None
        raise


def owned_copy(path: pathlib.Path, entry: Entry) -> tuple[bytes, int] | None:
    snapshot = copy_snapshot(path)
    return snapshot if snapshot is not None and copy_digest(*snapshot) == entry.digest else None


def still_the_kits(dest: pathlib.Path, entry: Entry) -> bool:
    if entry.mode == "symlink":
        return dest.is_symlink() and os.readlink(dest) == entry.source
    return entry.mode == "copy" and owned_copy(dest, entry) is not None


def agents(log: dict) -> list[dict]:
    found = []
    for dest, entry in sorted(log.items()):
        if entry.mode not in ("symlink", "copy") or dest.suffix != ".md":
            continue
        runtime = next((rt for rt, (where, _) in RUNTIMES.items() if dest.parent == where), None)
        if runtime is None:
            continue
        renderings = {}
        for level in BUDGETS:
            path = RENDERINGS / runtime / level / dest.name
            item = log.get(path)
            if item and item.mode in ("symlink", "copy") and (path.exists() or path.is_symlink()):
                renderings[level] = (path, item)
        found.append({"runtime": runtime, "name": dest.stem, "dest": dest, "entry": entry,
                      "renderings": renderings, "kits": still_the_kits(dest, entry)})
    return found


def session_model_role_notes(log: dict) -> list[str]:
    notes = []
    for label, directory, suffix in (
        ("Codex", CODEX_AGENTS, ".toml"),
        ("Antigravity CLI", AGY_AGENTS, ".md"),
    ):
        roles = sorted(path.stem for path, entry in log.items()
                       if path.parent == directory and path.suffix == suffix
                       and still_the_kits(path, entry))
        if roles:
            notes.append(f"{label}: {', '.join(roles)} inherit the session model; /ai-budget does not switch {label} models.")
    return notes


def current_budget() -> tuple[str, str]:
    if not BUDGET_FILE.is_file():
        return DEFAULT, f"the default: {BUDGET_FILE} is absent"
    return BUDGET_FILE.read_text(encoding="utf-8").strip(), str(BUDGET_FILE)


def write_atomically(path: pathlib.Path, data: bytes, permissions: int | None = None,
                     before_replace: Callable[[], bool] | None = None) -> bool:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise Refused(f"{path} is not a regular file")
    if permissions is None:
        if path.exists():
            permissions = stat.S_IMODE(path.stat().st_mode)
        else:
            umask = os.umask(0)
            os.umask(umask)
            permissions = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), permissions)
            os.fsync(handle.fileno())
        if before_replace is not None and not before_replace():
            return False
        os.replace(tmp, path)
        return True
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


def link_atomically(path: pathlib.Path, target: str,
                    before_replace: Callable[[], bool]) -> bool:
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}.") as directory:
        tmp = pathlib.Path(directory) / "link"
        os.symlink(target, tmp)
        if not before_replace():
            return False
        os.replace(tmp, path)
        return True


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def append_manifest(path: pathlib.Path, entry: Entry) -> None:
    content = MANIFEST.read_bytes() if MANIFEST.exists() else b""
    if content and not content.endswith(b"\n"):
        raise Refused(f"{MANIFEST} has an incomplete last line")
    mode, source, backup, digest = entry
    line = f"{utc_now()}\t{mode}\t{path}\t{source}\t{backup}\t{digest}\n"
    write_atomically(MANIFEST, content + line.encode("utf-8"))


def rendering_parts(path: pathlib.Path) -> tuple[str, str, str] | None:
    if path.suffix != ".md":
        return None
    parts = path.parts
    if path.parent.parent.parent == RENDERINGS and parts[-3] in RUNTIMES and parts[-2] in BUDGETS:
        return parts[-3], parts[-2], path.stem
    return None


def live_runtime(path: pathlib.Path) -> str | None:
    if path.suffix != ".md":
        return None
    return next((rt for rt, (where, _) in RUNTIMES.items() if path.parent == where), None)


def recover_pending() -> list[str]:
    if not (PENDING.exists() or PENDING.is_symlink()):
        return []
    if PENDING.is_symlink() or not PENDING.is_file():
        raise Refused(f"{PENDING} is not a regular file")
    try:
        intent = json.loads(PENDING.read_text(encoding="utf-8"))
        path = pathlib.Path(intent["path"])
        old, new = Entry(*intent["old"]), Entry(*intent["new"])
    except (ValueError, KeyError, TypeError) as err:
        raise Refused(f"invalid pending budget update: {err}") from err
    if (not (rendering_parts(path) or live_runtime(path)) or old.mode not in ("copy", "symlink")
            or new.mode != old.mode or new.backup != old.backup):
        raise Refused(f"invalid pending budget update for {path}")
    record = installed().get(path)
    notes = []
    if record != new:
        if record != old:
            raise Refused(f"{path}: install record changed during a pending budget update; review {PENDING}")
        if still_the_kits(path, new):
            append_manifest(path, new)
        elif not still_the_kits(path, old):
            notes.append(f"{path}: changed during a pending budget update; left alone")
    PENDING.unlink()
    return notes


def copy_move(path: pathlib.Path, old: Entry, data: bytes, permissions: int,
              source: str) -> Move:
    return Move(path, old, Entry("copy", source, old.backup, copy_digest(data, permissions)),
                data, permissions)


def apply_moves(moves: list[Move]) -> tuple[int, list[str]]:
    changed = 0
    skipped = []
    for move in moves:
        path, old, new, data, permissions = move

        def still_owned() -> bool:
            return installed().get(path) == old and still_the_kits(path, old)

        if not still_owned():
            skipped.append(f"{path}: changed since installation; left alone")
            continue
        if still_the_kits(path, new):
            continue
        if MANIFEST.exists() and not MANIFEST.read_bytes().endswith(b"\n"):
            raise Refused(f"{MANIFEST} has an incomplete last line")
        write_atomically(PENDING, json.dumps({"path": str(path), "old": old, "new": new}).encode(), 0o600)
        if not still_owned():
            replaced = False
        elif data is None:
            replaced = link_atomically(path, new.source, still_owned)
        else:
            replaced = write_atomically(path, data, permissions, still_owned)
        if not replaced:
            PENDING.unlink()
            skipped.append(f"{path}: changed since installation; left alone")
            continue
        append_manifest(path, new)
        PENDING.unlink()
        changed += 1
    return changed, skipped


def switch_plan(level: str, found: list[dict]) -> list[Move]:
    moves, problems = [], []
    for agent in found:
        if not agent["kits"]:
            continue
        dest, entry = agent["dest"], agent["entry"]
        rendering = agent["renderings"].get(level)
        if rendering is None:
            problems.append(f"{dest}: no {level} rendering in {RENDERINGS}")
            continue
        path, item = rendering
        if not still_the_kits(path, item):
            problems.append(f"{dest}: its {level} rendering {path} changed since installation")
            continue
        if entry.mode == "symlink":
            if not os.path.exists(item.source):
                problems.append(f"{dest}: its {level} rendering links to {item.source}, which is gone")
                continue
            moves.append(Move(dest, entry, Entry("symlink", item.source, entry.backup, ""), None, None))
        else:
            if not path.exists():
                problems.append(f"{dest}: its {level} rendering {path} is gone")
                continue
            snapshot = owned_copy(dest, entry)
            if snapshot is None:
                continue
            selected = owned_copy(path, item) if item.mode == "copy" else None
            if item.mode == "copy" and selected is None:
                problems.append(f"{dest}: its {level} rendering {path} changed since installation")
                continue
            data = selected[0] if selected is not None else path.read_bytes()
            moves.append(copy_move(dest, entry, data, snapshot[1], str(path)))
    if problems:
        raise Refused("cannot switch every agent, so none was switched:\n  "
                      + "\n  ".join(problems)
                      + "\nReinstall from the kit with ./install.sh --on-exist overwrite (or backup) to put "
                        "every budget's rendering in place; --on-exist skip leaves these files as they are.")
    return moves


def model_of(path: pathlib.Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return "(unreadable)"
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("model:"):
            return line.split(":", 1)[1].strip()
    return "(no model)"


def show(found: list[dict], budget: str) -> list[str]:
    lines = []
    for runtime, (_, label) in RUNTIMES.items():
        mine = [a for a in found if a["runtime"] == runtime]
        if not mine:
            continue
        lines.append(f"{label}:")
        width = max(len(a["name"]) for a in mine)
        for agent in mine:
            note = ""
            if not agent["kits"]:
                note = "  (not the kit's file any more: left alone)"
            else:
                rendering = agent["renderings"].get(budget)
                if rendering is None:
                    note = (f"  (installed without a {budget} rendering: reinstall with "
                            "--on-exist overwrite or backup to switch it)")
                else:
                    try:
                        same = agent["dest"].read_bytes() == rendering[0].read_bytes()
                    except OSError:
                        same = None
                    if same is None:
                        note = "  (unreadable: reinstall from the kit)"
                    elif not same:
                        note = f"  (not the {budget} rendering)"
            lines.append(f"  {agent['name']:<{width}}  {model_of(agent['dest'])}{note}")
    return lines


def show_agents(log: dict, level: str) -> None:
    role_notes = session_model_role_notes(log)
    lines = show(agents(log), level)
    print("\n".join(lines) if lines else
          ("No budget-switched kit agents are installed." if role_notes else
           "No kit agents are installed; the next install places this budget's renderings."))
    for note in role_notes:
        print(note)


def load_json(path: pathlib.Path) -> dict:
    if not path.is_file() or path.is_symlink() and path == MODELS:
        raise Refused(f"{path} is not a readable regular file")
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise Refused(f"{path} does not contain a JSON object")
    return result


def saved_selection() -> dict | None:
    for path in (MODELS, SHIPPED_MODELS):
        if path.exists() or path.is_symlink():
            return load_json(path)
    return None


def selection_lines(selection: dict | None) -> list[str]:
    dates = (selection or {}).get("as_of", {})
    if not isinstance(dates, dict):
        raise Refused("selection has invalid date information")
    lines = []
    now = datetime.datetime.now(datetime.timezone.utc)
    runtimes = (selection or {}).get("runtimes", {})
    if not isinstance(runtimes, dict):
        raise Refused("selection has invalid runtimes")
    for runtime, (_, label) in RUNTIMES.items():
        date = dates.get(runtime) if runtime in runtimes else None
        if runtime in runtimes and runtime not in dates and "requirements_sha256" not in selection:
            date = dates.get("catalogue")
        if not date:
            lines.append(f"{label} selection: unknown date")
            continue
        try:
            read_at = datetime.datetime.fromisoformat(date.replace("Z", "+00:00"))
            if read_at.tzinfo is None:
                raise ValueError("without timezone")
            age = max(0, (now - read_at).total_seconds() / 3600)
        except (AttributeError, ValueError, TypeError) as err:
            raise Refused(f"selection has invalid {label} date: {date}") from err
        lines.append(f"{label} selection: {date} ({age:.1f} hours old)")
    return lines


def check_refresh_installation(log: dict) -> None:
    assets = (KIT / "resolve-models.py", KIT / "requirements.json", KIT / "agents.json", SHIPPED_MODELS)
    if any(path.is_symlink() for path in assets) or any(entry.mode == "symlink" for path, entry in log.items()
           if rendering_parts(path) or live_runtime(path) or path in assets):
        raise Refused(SYMLINK_REFRESH)
    if not all(path.is_file() for path in assets):
        raise Refused("refresh requires the installed resolver and model data; update PA²S first")


def load_resolver():
    spec = importlib.util.spec_from_file_location("pa2s_model_resolver", KIT / "resolve-models.py")
    if spec is None or spec.loader is None:
        raise Refused("cannot load installed model resolver")
    resolver = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = resolver
    try:
        spec.loader.exec_module(resolver)
    except ImportError as err:
        raise Refused(f"cannot load installed model resolver: {err}") from err
    return resolver


def replace_model(path: pathlib.Path, data: bytes, model: str) -> bytes:
    lines = data.splitlines(keepends=True)
    if not lines or lines[0].rstrip(b"\r\n") != b"---":
        raise Refused(f"{path}: missing agent frontmatter")
    closing = next((i for i in range(1, len(lines)) if lines[i].rstrip(b"\r\n") == b"---"), None)
    if closing is None:
        raise Refused(f"{path}: unterminated agent frontmatter")
    indices = [i for i in range(1, closing) if lines[i].startswith(b"model:")]
    if len(indices) != 1:
        raise Refused(f"{path}: expected exactly one model line")
    index = indices[0]
    line = lines[index]
    value = line.rstrip(b"\r\n")
    if value.split(b":", 1)[1].strip() == model.encode("utf-8"):
        return data
    lines[index] = b"model: " + model.encode("utf-8") + line[len(value):]
    return b"".join(lines)


def refresh_plan(selection: dict, log: dict, budget: str,
                 partial_opencode: bool) -> tuple[list[Move], list[str]]:
    mapping = {(entry["runtime"], entry["name"]): entry["role"]
               for entry in load_json(KIT / "agents.json").values()}
    candidates = []
    skipped = []
    for path, entry in sorted(log.items()):
        parts = rendering_parts(path)
        if parts is None:
            runtime = live_runtime(path)
            parts = (runtime, budget, path.stem) if runtime else None
        if parts is None or entry.mode != "copy":
            continue
        snapshot = owned_copy(path, entry)
        if snapshot is None:
            skipped.append(f"{path}: changed since installation; left alone")
            continue
        candidates.append((path, entry, parts, snapshot))
    models = {}
    incomplete_opencode = False
    for path, _, parts, _ in candidates:
        runtime, level, name = parts
        try:
            role = mapping[runtime, name]
            model = selection["runtimes"][runtime][level]["roles"][role]["model"]
        except (KeyError, TypeError) as err:
            if runtime == "opencode" and partial_opencode:
                incomplete_opencode = True
                continue
            raise Refused(f"{path}: no selected model for {runtime}/{level}/{name}") from err
        models[parts] = model
    moves = []
    if incomplete_opencode:
        skipped.append("OpenCode: saved selection is incomplete for the installed roles; left all OpenCode files alone")
    for path, entry, parts, (data, permissions) in candidates:
        if incomplete_opencode and parts[0] == "opencode":
            continue
        moves.append(copy_move(path, entry, replace_model(path, data, models[parts]), permissions, entry.source))
    return moves, skipped


def log_refresh(message: str, *, create: bool) -> None:
    flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(LOG_FILE, flags | (os.O_CREAT if create else 0), 0o600)
    except FileNotFoundError:
        if not create:
            return
        raise
    with os.fdopen(fd, "ab") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise Refused(f"{LOG_FILE} is not an owned regular file")
        handle.write((utc_now() + " " + message + "\n").encode("utf-8"))


def refresh(if_stale: bool) -> list[str]:
    recovered = recover_pending()
    log = installed()
    check_refresh_installation(log)
    budget, _ = current_budget()
    if budget not in BUDGETS:
        raise Refused(f"invalid current budget '{budget}'; choose one of {', '.join(BUDGETS)} first")
    resolver = load_resolver()
    previous = saved_selection()
    try:
        selection, warnings = resolver.refresh_selection(previous, if_stale=if_stale)
        resolver.validate_saved_selection(selection)
    except (resolver.Refused, resolver.ConfigError) as err:
        raise Refused(str(err)) from err
    moves, skipped = refresh_plan(selection, log, budget, bool(warnings))
    dates = selection_lines(selection)
    data = (json.dumps(selection, indent=2) + "\n").encode("utf-8")
    if not MODELS.exists() or MODELS.read_bytes() != data:
        write_atomically(MODELS, data)
    changed, late = apply_moves(moves)
    return [f"Refresh: {'saved selection' if selection == previous else 'new selection'}; {changed} model files changed.",
            *dates, *warnings, *recovered, *skipped, *late]


def report_refresh(lines: list[str], code: int, errors, *, create_log: bool) -> int:
    print("\n".join(lines), file=errors if code else sys.stdout)
    try:
        log_refresh("\n".join(lines), create=create_log)
    except (OSError, Refused) as err:
        print(f"ai-budget: cannot log refresh: {err}", file=errors)
        return 1
    return code


def run_refresh(if_stale: bool, errors) -> int:
    script = KIT / "ai-budget.py"
    if not script.is_file():
        print("ai-budget: refresh requires an installed PA²S budget command", file=errors)
        return 1
    try:
        with budget_lock(KIT):
            try:
                lines = refresh(if_stale)
                code = 0
            except (Refused, CronError, OSError, ValueError, KeyError, TypeError) as err:
                lines = [f"ai-budget: refresh failed: {err}"]
                code = 1
            return report_refresh(lines, code, errors, create_log=script.is_file())
    except BudgetBusy as err:
        return report_refresh([f"ai-budget: {err}"], 0 if if_stale else 1, errors, create_log=False)
    except (CronError, OSError) as err:
        return report_refresh([f"ai-budget: refresh failed: {err}"], 1, errors, create_log=False)


def main(argv: list[str]) -> int:
    report = bool(argv) and argv[0] == "--report"
    if report:
        argv = argv[1:]
    errors = sys.stdout if report else sys.stderr

    def failed(code: int) -> int:
        return 0 if report else code

    if argv in (["-h"], ["--help"], ["refresh", "-h"], ["refresh", "--help"],
                ["auto", "-h"], ["auto", "--help"]):
        print("""usage: ai-budget [low|medium|high|refresh [--if-stale]|auto on|off|-h|--help]
Show or manage the Claude Code and OpenCode role-model budget.
  (no argument)      Show the budget, selected models and automatic refresh state.
  low|medium|high    Switch the installed model budget.
  refresh            Refresh model selections for a copy installation.
  refresh --if-stale Refresh only if the saved selection needs updating.
  auto on|off        Enable or disable daily refresh.
  -h, --help         Show this help.
Terminal example: python3 ~/.config/pa2s/ai-budget.py medium
In Claude Code and OpenCode: /ai-budget medium
Codex and Antigravity CLI roles inherit the session model.""")
        return 0

    if argv in (["refresh"], ["refresh", "--if-stale"]):
        return failed(run_refresh("--if-stale" in argv, errors))
    try:
        if argv in (["auto", "on"], ["auto", "off"]):
            enabled = argv[1] == "on"
            with budget_lock(KIT):
                recovered = recover_pending()
                if enabled:
                    check_refresh_installation(installed())
                set_auto(KIT, enabled)
            print(f"Daily refresh: {'on' if enabled else 'off'}")
            for note in recovered:
                print(note)
            return 0
        if len(argv) > 1:
            print("usage: ai-budget [low|medium|high|refresh [--if-stale]|auto on|off]", file=errors)
            return failed(2)
        if not argv:
            budget, source = current_budget()
            valid = budget in BUDGETS
            print(f"Budget: {budget} ({source})" if valid
                  else f"Budget: {source} says '{budget}', which is not one of {', '.join(BUDGETS)}")
            show_agents(installed(), budget if valid else DEFAULT)
            print("\n".join(selection_lines(saved_selection())))
            try:
                print(f"Daily refresh: {'on' if auto_status(KIT) else 'off'}")
            except CronError as err:
                print(f"Daily refresh: unknown ({err})", file=errors)
                return failed(1)
            return 0 if valid else failed(1)
        level = argv[0]
        if level not in BUDGETS:
            print(f"ai-budget: '{level}' is not a budget; use one of {', '.join(BUDGETS)}. "
                  "Nothing was changed.", file=errors)
            return failed(2)
        with budget_lock(KIT):
            recovered = recover_pending()
            log = installed()
            found = agents(log)
            budget, _ = current_budget()
            if BUDGET_FILE.is_symlink() or (BUDGET_FILE.exists() and not BUDGET_FILE.is_file()):
                raise Refused(f"{BUDGET_FILE} is not a regular file")
            moves = switch_plan(level, found)
            _, skipped = apply_moves(moves)
            if budget != level or not BUDGET_FILE.exists():
                write_atomically(BUDGET_FILE, f"{level}\n".encode())
            was = budget if budget in BUDGETS else f"'{budget}'"
            print(f"Budget: {level}" + (" (unchanged)" if budget == level else f" (was {was})"))
            show_agents(installed(), level)
            for note in recovered + skipped:
                print(note)
            for runtime, (_, label) in RUNTIMES.items():
                if any(a["runtime"] == runtime for a in found):
                    print(f"{label}: {TAKES_EFFECT[runtime]}")
        return 0
    except (Refused, CronError, OSError, ValueError, KeyError, TypeError) as err:
        print(f"ai-budget: {err}", file=errors)
        return failed(1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
