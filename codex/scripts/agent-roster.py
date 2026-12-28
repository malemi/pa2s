#!/usr/bin/env python3
"""Install or remove the kit-owned block in a client's global AGENTS.md."""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import re
import tempfile

MARKER_RE = re.compile(r"<!-- (pa2s|mrcall-ai-kit):([a-z0-9-]+):(start|end) -->")


def markers(name: str, prefix="pa2s") -> tuple[str, str]:
    return (f"<!-- {prefix}:{name}:start -->", f"<!-- {prefix}:{name}:end -->")


def existing_markers(current: str, name: str) -> tuple[str, str]:
    for prefix in ("pa2s", "mrcall-ai-kit"):
        start, end = markers(name, prefix)
        if start in current:
            return start, end
    return markers(name)


def block_digest(text: str) -> str:
    return hashlib.sha256(text.rstrip("\n").encode("utf-8")).hexdigest()


def validate_all_markers(current: str) -> None:
    open_marker: tuple[str, str] | None = None
    seen_closed: set[str] = set()
    for match in MARKER_RE.finditer(current):
        prefix, name, kind = match.groups()
        if kind == "start":
            if open_marker is not None:
                raise ValueError(
                    f"global AGENTS.md has overlapping or nested kit markers ({name} inside {open_marker})"
                )
            if name in seen_closed:
                raise ValueError(f"global AGENTS.md has duplicate kit markers for {name}")
            open_marker = (prefix, name)
        else:
            if open_marker != (prefix, name):
                raise ValueError(
                    f"global AGENTS.md has incomplete or mismatched kit markers for {name}"
                )
            seen_closed.add(name)
            open_marker = None
    if open_marker is not None:
        raise ValueError(f"global AGENTS.md has incomplete or duplicate kit markers for {open_marker}")


def _next_backup_path(real_target: pathlib.Path) -> pathlib.Path:
    base = real_target.with_name(f"{real_target.name}.bak")
    if not base.exists() and not base.is_symlink():
        return base
    n = 1
    while True:
        candidate = real_target.with_name(f"{real_target.name}.bak.{n}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        n += 1


def changed(current: str, block: str, action: str, marker: str = "codex-agents") -> str:
    validate_all_markers(current)
    start, end = existing_markers(current, marker)
    if start not in current:
        return block + current if action == "on" else current
    before, rest = current.split(start, 1)
    _, after = rest.split(end, 1)
    if action == "on":
        return before + block.rstrip("\n") + after
    if after.startswith("\n"):
        after = after[1:]
    elif after.startswith("\r\n"):
        after = after[2:]
    return before + after


def _write_digest_atomic(digest_file: pathlib.Path, digest: str) -> None:
    digest_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{digest_file.name}.", dir=digest_file.parent)
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(digest + "\n")
        os.replace(tmp_path, digest_file)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("on", "off", "check", "check-owned"))
    parser.add_argument("--home", type=pathlib.Path, default=pathlib.Path.home())
    parser.add_argument("--target", default=".codex/AGENTS.md")
    parser.add_argument("--marker", default="codex-agents")
    parser.add_argument("--block", type=pathlib.Path)
    parser.add_argument("--digest-file", type=pathlib.Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--expected-old-digest")
    parser.add_argument("--on-exist", choices=("skip", "overwrite", "backup"), default="overwrite")
    args = parser.parse_args()
    target = args.home / args.target
    raw_current = target.read_bytes() if target.exists() else b""
    current = raw_current.decode("utf-8")
    block = args.block.read_bytes().decode("utf-8") if args.block and args.block.exists() else ""
    if args.action == "on":
        block_start, block_end = existing_markers(block, args.marker)
        if not block.startswith(block_start) or not block.rstrip().endswith(block_end):
            parser.error("--block must contain the complete kit block")
    start, end = existing_markers(current, args.marker)
    try:
        validate_all_markers(current)
        installed = start + current.split(start, 1)[1].split(end, 1)[0] + end if start in current else ""
        observed_digest = block_digest(installed) if installed else "absent"
        if args.action == "check-owned":
            if installed and installed != block.rstrip("\n"):
                raise ValueError(f"owned update refused: modified or foreign block in {args.target}")
            print(observed_digest)
            return 0
        if args.expected_old_digest is not None and observed_digest != args.expected_old_digest:
            raise ValueError(f"owned update refused: block in {args.target} changed after preview")
        new = changed(current, block, "on" if args.action == "check" else args.action, args.marker)
    except ValueError as error:
        if args.action == "off":
            print(f"KEPT {args.target}: {error}")
            return 0
        parser.error(str(error))
    if args.action == "on" and args.on_exist == "skip" and start in current:
        return 0
    if args.action == "off" and start in current:
        installed_block = start + current.split(start, 1)[1].split(end, 1)[0] + end
        if args.digest_file is not None:
            expected_digest = (
                args.digest_file.read_text(encoding="utf-8").strip()
                if not args.digest_file.is_symlink() and args.digest_file.is_file()
                else ""
            )
            modified = not expected_digest or block_digest(installed_block) != expected_digest
        else:
            modified = installed_block != block.rstrip("\n")
        if modified:
            print("KEPT modified global AGENTS.md kit block")
            return 0
    if args.action == "check":
        return 0
    if new == current:
        if (
            args.action == "on"
            and args.digest_file
            and args.on_exist != "skip"
            and not args.digest_file.exists()
            and not args.digest_file.is_symlink()
            and not args.dry_run
            and start in current
        ):
            installed_block = start + current.split(start, 1)[1].split(end, 1)[0] + end
            if installed_block == block.rstrip("\n"):
                if args.on_exist == "backup" and target.exists():
                    real_target = target.resolve() if target.is_symlink() else target
                    _next_backup_path(real_target).write_bytes(raw_current)
                _write_digest_atomic(args.digest_file, block_digest(block))
        return 0
    if args.dry_run:
        print(f"would {args.action} kit block in {target}")
        return 0
    if args.action == "on" and args.digest_file and args.on_exist == "skip" and args.digest_file.is_symlink():
        parser.error(f"refusing symlinked digest file under --on-exist skip: {args.digest_file}")
    if args.action == "on" and args.on_exist == "backup" and target.exists():
        real_target = target.resolve() if target.is_symlink() else target
        bak = _next_backup_path(real_target)
        bak.write_bytes(raw_current)
    if new:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            target.resolve().parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(new.encode("utf-8"))
    elif target.is_symlink():
        if target.exists():
            target.write_bytes(b"")
    else:
        target.unlink(missing_ok=True)
    if args.action == "on" and args.digest_file:
        if args.on_exist == "backup" and (args.digest_file.exists() or args.digest_file.is_symlink()):
            bak_digest = _next_backup_path(args.digest_file)
            os.replace(args.digest_file, bak_digest)
        _write_digest_atomic(args.digest_file, block_digest(block))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
