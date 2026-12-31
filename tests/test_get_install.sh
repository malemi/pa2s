#!/usr/bin/env bash
set -euo pipefail
unset PA2S_HOME PA2S_MEMORY_HOME MRCALL_KIT_HOME MRCALL_KIT_MEMORY_HOME XDG_STATE_HOME XDG_DATA_HOME || true

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "$TEST_ROOT"' EXIT

# Fails the test when grep finds the text, or cannot read the file. A plain `! grep` never fails
# one, because `set -e` ignores a negated command.
must_not_match() {
  local rc=0
  grep "$@" >&2 || rc=$?
  [[ $rc -eq 1 ]] || { echo "FAIL: found, or could not be read: grep $*" >&2; exit 1; }
}

# 1. Strict POSIX syntax check under sh and dash (when available).
sh -n "$KIT_DIR/get.sh"
if command -v dash >/dev/null 2>&1; then
  dash -n "$KIT_DIR/get.sh"
fi
echo "POSIX syntax check: PASS"

# must_not_match does fail, on a file that holds the text.
echo 'left behind' > "$TEST_ROOT/holds-the-text"
if (must_not_match 'left behind' "$TEST_ROOT/holds-the-text") 2>/dev/null; then
  echo "must_not_match accepted a file that holds the text" >&2
  exit 1
fi
echo "must_not_match fails on a match: PASS"

# 1b. The help names the version this copy installs: main here, the release in a release's copy.
help_main="$(env -u PA2S_REF sh "$KIT_DIR/get.sh" --help)"
grep -qF 'This copy installs main.' <<<"$help_main"
sed 's/^PA2S_REF="${PA2S_REF:-main}"$/PA2S_REF="${PA2S_REF:-v0.0.1}"/' "$KIT_DIR/get.sh" > "$TEST_ROOT/release-get.sh"
help_release="$(env -u PA2S_REF sh "$TEST_ROOT/release-get.sh" --help)"
grep -qF 'This copy installs v0.0.1.' <<<"$help_release"
echo "get.sh --help names the version its copy installs: PASS"

# 1c. A Python older than 3.9 is refused by its version, before anything is written.
h_old_python="$TEST_ROOT/old-python"
mkdir -p "$h_old_python/bin"
cat > "$h_old_python/bin/python3" <<SH
#!/bin/sh
# Runs get.sh's own check as Python 3.8 would.
exec "$(command -v python3)" -c "import sys; sys.version_info = (3, 8, 18); \$2"
SH
chmod +x "$h_old_python/bin/python3"
if out_old_python="$(env HOME="$h_old_python" PATH="$h_old_python/bin:$PATH" PA2S_SOURCE_DIR="$KIT_DIR" sh "$KIT_DIR/get.sh" --yes 2>&1)"; then
  echo "expected get.sh to refuse Python 3.8" >&2
  exit 1
fi
grep -qF 'Python 3.9 or newer is required; python3 is 3.8.18' <<<"$out_old_python"
test ! -e "$h_old_python/.config"
echo "get.sh refuses a Python older than 3.9 and names it: PASS"

h_print="$TEST_ROOT/print-kit-home"
mkdir -p "$h_print"
[[ "$(HOME="$h_print" "$KIT_DIR/install.sh" --print-kit-home)" == "$h_print/.config/pa2s" ]]
test ! -e "$h_print/.config"
echo "install.sh --print-kit-home is read-only: PASS"

# 2. Direct install.sh --environment comma-separated list (including agy).
h_multi="$TEST_ROOT/multi-env"
mkdir -p "$h_multi"
HOME="$h_multi" "$KIT_DIR/install.sh" --environment claude,agy --features doc-harness,memory --mode copy --on-exist skip --yes >/dev/null
test -f "$h_multi/.claude/commands/pa2s-save.md"
test -f "$h_multi/.gemini/config/skills/pa2s-save/SKILL.md"
test -f "$h_multi/.gemini/config/skills/doc-start/SKILL.md"
test -f "$h_multi/.gemini/config/agents/reviewer.md"
test ! -e "$h_multi/.codex"
test ! -e "$h_multi/.config/opencode"
test ! -e "$h_multi/.config/pa2s/memory.on"
test -f "$h_multi/.config/pa2s/installed.tsv"
test ! -e "$h_multi/.config/mrcall-ai-kit"
test ! -L "$h_multi/.config/mrcall-ai-kit"
echo "install.sh comma-separated --environment (claude,agy): PASS"

h_symlink="$TEST_ROOT/fresh-symlink"
mkdir -p "$h_symlink"
HOME="$h_symlink" "$KIT_DIR/install.sh" --environment claude --features doc-harness,memory --mode symlink --on-exist backup --yes >/dev/null
test -L "$h_symlink/.config/pa2s/recall"
test ! -e "$h_symlink/.config/mrcall-ai-kit"
test ! -L "$h_symlink/.config/mrcall-ai-kit"
HOME="$h_symlink" "$KIT_DIR/uninstall.sh" --yes --restore-backups >/dev/null
test ! -L "$h_symlink/.config/pa2s/recall"
echo "fresh symlink install and uninstall use only the PA²S root: PASS"

# 2b. Piped get.sh --clients agy --activate-memory --yes, auto-detect, and piped uninstall cleanup.
h_agy="$TEST_ROOT/agy-get"
mkdir -p "$h_agy/.gemini/antigravity-cli"
out_agy="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_agy" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --activate-memory --yes)"
grep -q "agy: hooks active" <<<"$out_agy"
test -f "$h_agy/.gemini/config/skills/pa2s-save/SKILL.md"
test -f "$h_agy/.gemini/config/skills/pa2s-resume/SKILL.md"
test -f "$h_agy/.gemini/config/skills/doc-start/SKILL.md"
test -f "$h_agy/.gemini/config/agents/reviewer.md"
test -f "$h_agy/.gemini/config/AGENTS.md"
grep -q 'recall\\" hook Stop' "$h_agy/.gemini/config/hooks.json"
grep -q 'recall\\" hook PreInvocation' "$h_agy/.gemini/config/hooks.json"
cat "$KIT_DIR/uninstall.sh" | env -u MRCALL_KIT_HOME HOME="$h_agy" bash -s -- --yes >/dev/null
test ! -e "$h_agy/.gemini/config/skills/pa2s-save"
test ! -e "$h_agy/.gemini/config/agents/reviewer.md"
must_not_match 'pa2s/recall' "$h_agy/.gemini/config/hooks.json"
echo "piped get.sh agy auto-detect + activate + uninstall: PASS"

# 3. Piped get.sh non-interactive (--yes) keeps hooks dormant while on-demand resume works.
h_dormant="$TEST_ROOT/dormant"
proj_dormant="$TEST_ROOT/proj-dormant"
mkdir -p "$h_dormant/.codex/sessions/2026/12/15" "$proj_dormant"
git -C "$proj_dormant" init -q
sid="019a0000-0000-7000-8000-000000000099"
handoff=$'===MRCALL-CHECKPOINT-BEGIN===\n## Hand-off\n- Goal: Export CSV\n- Constraints: Keep simple\n- Decided: Use CSV\n- Rejected: JSON\n- State: Recorded\n- Next: Test commas in names\n- Ask: None\n===MRCALL-CHECKPOINT-END==='
python3 - "$h_dormant/.codex/sessions/2026/12/15/rollout-2026-12-15T10-00-00-${sid}.jsonl" "$h_dormant/.codex/history.jsonl" "$proj_dormant" "$sid" "$handoff" <<'PY'
import json, sys
rpath, hpath, proj, sid, handoff = sys.argv[1:]
rows = [
    {"timestamp": "2026-12-15T10:00:00Z", "type": "session_meta", "payload": {"id": sid, "cwd": proj, "originator": "codex_cli_rs"}},
    {"timestamp": "2026-12-15T10:00:01Z", "type": "event_msg", "payload": {"type": "task_started", "turn_id": "t1"}},
    {"timestamp": "2026-12-15T10:00:01Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Use CSV for export."}]}},
    {"timestamp": "2026-12-15T10:00:02Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "final_answer", "content": [{"type": "output_text", "text": handoff}]}},
    {"timestamp": "2026-12-15T10:00:02Z", "type": "event_msg", "payload": {"type": "task_complete", "turn_id": "t1", "last_agent_message": handoff}},
]
open(rpath, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
open(hpath, "w").write(json.dumps({"session_id": sid, "ts": 1797328801, "text": "Use CSV for export."}) + "\n")
PY

out_dormant="$(cd "$h_dormant" && cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_dormant" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --yes)"
grep -q "codex: hooks dormant" <<<"$out_dormant"
test -f "$h_dormant/.agents/skills/pa2s-save/SKILL.md"
test -f "$h_dormant/.agents/skills/pa2s-resume/SKILL.md"
test -f "$h_dormant/.agents/skills/pa2s-recall/SKILL.md"
test ! -e "$h_dormant/.config/pa2s/memory.on"
test ! -e "$h_dormant/.codex/hooks.json"
resume_out="$(cd "$proj_dormant" && env -u MRCALL_KIT_HOME -u CODEX_HOME -u CODEX_THREAD_ID HOME="$h_dormant" python3 "$h_dormant/.config/pa2s/recall" resume)"
grep -q "Test commas in names" <<<"$resume_out"
echo "piped get.sh dormant default + non-git summary + on-demand resume: PASS"

# 3b. The default transcript is one closing report: no per-file lines, raw helper records or second footer.
[[ "$(wc -l <<<"$out_dormant")" -le 30 ]]
must_not_match -E '^  (copy|ok|\[dry\]) |^\{|── (Plan|Installing|Done|Next Steps)' <<<"$out_dormant"
[[ "$(grep -c '^Uninstall: ' <<<"$out_dormant")" -eq 1 ]]
grep -qF 'I want to do a pa2s tutorial' <<<"$out_dormant"
grep -qF 'sh -s -- --maintenance help' <<<"$out_dormant"
grep -qF 'trust them in Codex with /hooks' <<<"$out_dormant"
h_detail="$TEST_ROOT/detail"
mkdir -p "$h_detail"
out_detail="$(env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_detail" PA2S_SOURCE_DIR="$KIT_DIR" sh "$KIT_DIR/get.sh" --clients codex --yes --verbose)"
grep -q '^  copy ' <<<"$out_detail"
grep -q '^  ok ' <<<"$out_detail"
[[ "$(grep -c '^Uninstall: ' <<<"$out_detail")" -eq 1 ]]
echo "piped get.sh concise default, detail with --verbose: PASS"

# 3c. A run that preserves a conflicting file does not report success.
h_partial="$TEST_ROOT/partial"
mkdir -p "$h_partial/.agents/skills/doc-start"
echo mine > "$h_partial/.agents/skills/doc-start/SKILL.md"
out_partial="$(env -u CODEX_HOME HOME="$h_partial" "$KIT_DIR/install.sh" --environment codex --features doc-harness --mode copy --on-exist skip --yes)"
grep -qF 'PA²S installation needs attention' <<<"$out_partial"
grep -qF 'Left unchanged: 1 existing item(s)' <<<"$out_partial"
must_not_match -E '── PA²S.* installed ──' <<<"$out_partial"
echo "a preserved conflict is reported as needing attention: PASS"

# 4. Piped get.sh with --clients claude,codex --activate-memory --yes.
h_active="$TEST_ROOT/active"
mkdir -p "$h_active"
out_active="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_active" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients claude,codex --activate-memory --yes)"
test -f "$h_active/.config/pa2s/memory.on"
grep -q 'recall\\" hook Stop' "$h_active/.claude/settings.json"
grep -q 'recall\\" hook Stop' "$h_active/.codex/hooks.json"
test ! -e "$h_active/.config/opencode"
grep -q "claude: hooks active" <<<"$out_active"
grep -q "codex: hooks registered (trust in Codex /hooks to run)" <<<"$out_active"
if grep -q "codex: hooks active" <<<"$out_active"; then
  echo "expected untrusted Codex install not to claim 'codex: hooks active'" >&2
  exit 1
fi
grep -q "/hooks" <<<"$out_active"
echo "piped get.sh --clients claude,codex --activate-memory --yes: PASS"

# Codex config.toml with disabled Stop entry should surface re-enable + /hooks reminder
codex_hooks_path="$h_active/.codex/hooks.json"
cat > "$h_active/.codex/config.toml" <<EOF
[hooks.state."$codex_hooks_path:session_start:0:0"]
trusted_hash = "abc"
enabled = true

[hooks.state."$codex_hooks_path:session_end:0:0"]
trusted_hash = "def"
enabled = true

[hooks.state."$codex_hooks_path:stop:0:0"]
trusted_hash = "ghi"
enabled = false
EOF
out_disabled="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_active" PA2S_SOURCE_DIR="$KIT_DIR" \
  sh -s -- --clients codex --no-activate-memory --yes)"
grep -q "codex: hooks registered (re-enable in Codex /hooks to run)" <<<"$out_disabled"
if grep -q "codex: hooks active" <<<"$out_disabled"; then
  echo "expected disabled Codex hook entry not to claim 'codex: hooks active'" >&2
  exit 1
fi
grep -q "/hooks" <<<"$out_disabled"
echo "get.sh Codex disabled hook trust report: PASS"

# Codex config.toml with enabled trust entries (without exact definition verification) should warn to check /hooks
cat > "$h_active/.codex/config.toml" <<EOF
[hooks.state."$codex_hooks_path:session_start:0:0"]
trusted_hash = "abc"
enabled = true

[hooks.state."$codex_hooks_path:session_end:0:0"]
trusted_hash = "def"
enabled = true

[hooks.state."$codex_hooks_path:stop:0:0"]
trusted_hash = "ghi"
enabled = true
EOF
out_unverified="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_active" PA2S_SOURCE_DIR="$KIT_DIR" \
  sh -s -- --clients codex --no-activate-memory --yes)"
grep -q "codex: hooks registered (trust entries present; check Codex /hooks if definitions changed)" <<<"$out_unverified"
if grep -q "codex: hooks active" <<<"$out_unverified"; then
  echo "expected unverified Codex hook trust not to claim 'codex: hooks active'" >&2
  exit 1
fi
grep -q "/hooks" <<<"$out_unverified"
echo "get.sh Codex unverified hook trust report: PASS"

# 4b. --no-activate-memory keeps hooks dormant even if explicit.
h_noact="$TEST_ROOT/noact"
mkdir -p "$h_noact"
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_noact" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients claude --no-activate-memory --yes >/dev/null
test -f "$h_noact/.claude/commands/pa2s-save.md"
test ! -e "$h_noact/.config/pa2s/memory.on"
test ! -e "$h_noact/.claude/settings.json"
echo "piped get.sh --no-activate-memory --yes: PASS"

# 4c. --activate-memory without memory in --features fails cleanly.
if cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_noact" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients claude --features doc-harness --activate-memory --yes >/dev/null 2>&1; then
  echo "Expected --activate-memory without memory to fail" >&2
  exit 1
fi
echo "piped get.sh rejects --activate-memory without memory: PASS"

# 5. Dry-run writes nothing.
h_dry="$TEST_ROOT/dry"
mkdir -p "$h_dry"
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_dry" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients all --dry-run --yes >/dev/null
test ! -e "$h_dry/.config"
test ! -e "$h_dry/.claude"
test ! -e "$h_dry/.agents"
echo "piped get.sh --dry-run: PASS"

# 6. Pre-configured home with foreign hook: rerun get.sh preserves foreign hook and updates safely.
h_pre="$TEST_ROOT/pre"
mkdir -p "$h_pre/.claude"
printf '%s\n' '{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"foreign-hook"}]}]}}' > "$h_pre/.claude/settings.json"
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_pre" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients claude --activate-memory --yes >/dev/null
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_pre" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients claude --yes >/dev/null
grep -q 'foreign-hook' "$h_pre/.claude/settings.json"
grep -q 'recall\\" hook Stop' "$h_pre/.claude/settings.json"
echo "piped get.sh rerun preserves foreign hooks: PASS"

# 7. Interactive piped get.sh reads prompts from /dev/tty via pty.
h_pty="$TEST_ROOT/pty"
mkdir -p "$h_pty/.claude"
python3 - "$KIT_DIR/get.sh" "$KIT_DIR" "$h_pty" <<'PY'
import os, pty, select, subprocess, sys

get_sh, kit_dir, home = sys.argv[1:]
master, slave = pty.openpty()
env = os.environ.copy()
for k in ("MRCALL_KIT_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
    env.pop(k, None)
env["HOME"] = home
env["PA2S_SOURCE_DIR"] = kit_dir

proc = subprocess.Popen(
    ["sh", "-c", f'cat "{get_sh}" | sh'],
    stdin=subprocess.DEVNULL,
    stdout=slave,
    stderr=slave,
    env=env,
    preexec_fn=lambda: (os.setsid(), __import__("fcntl").ioctl(slave, __import__("termios").TIOCSCTTY, 0)),
    close_fds=True,
)
os.close(slave)
buf = b""
sent_clients = False
sent_memory = False
while True:
    r, _, _ = select.select([master], [], [], 20)
    if not r:
        raise TimeoutError(f"PTY timeout; output so far:\n{buf.decode('utf-8', 'replace')}")
    try:
        chunk = os.read(master, 4096)
    except OSError:
        break
    if not chunk:
        break
    buf += chunk
    text = buf.decode("utf-8", "replace")
    if not sent_clients and "Install for [" in text:
        os.write(master, b"\n")
        sent_clients = True
    if not sent_memory and "Enable automatic session memory now" in text:
        os.write(master, b"y\n")
        sent_memory = True
os.close(master)
rc = proc.wait(timeout=20)
out = buf.decode("utf-8", "replace")
assert rc == 0, f"PTY install exited {rc}:\n{out}"
assert sent_clients and sent_memory, f"Missing expected interactive prompts:\n{out}"
assert '/pa2s-save, /pa2s-resume ($pa2s-save/$pa2s-resume)' in out, out
PY
test -f "$h_pty/.config/pa2s/memory.on"
grep -q 'recall\\" hook Stop' "$h_pty/.claude/settings.json"
echo "piped get.sh interactive /dev/tty pty: PASS"

# 7a. Only Enter at the hook question registers no hook, and the command printed instead turns them on.
h_enter="$TEST_ROOT/pty-enter"
mkdir -p "$h_enter/.local/bin"
out_enter="$(printf '\n' | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_enter" PATH="$h_enter/.local/bin:$PATH" PA2S_SOURCE_DIR="$KIT_DIR" \
  python3 "$KIT_DIR/tests/pty_run.py" sh -c "cat '$KIT_DIR/get.sh' | sh -s -- --clients claude,codex" | tr -d '\r')"
grep -qF 'Enable automatic session memory now for [claude codex]? [y/N]' <<<"$out_enter"
test -f "$h_enter/.claude/commands/pa2s-save.md"
test ! -e "$h_enter/.claude/settings.json"
test ! -e "$h_enter/.codex/hooks.json"
test ! -e "$h_enter/.config/pa2s/memory.on"
turn_on="$(sed -n 's/^ *To turn the hooks on: //p' <<<"$out_enter")"
env -u MRCALL_KIT_HOME -u CODEX_HOME HOME="$h_enter" PATH="$h_enter/.local/bin:$PATH" sh -c "$turn_on" >/dev/null
grep -q 'recall\\" hook Stop' "$h_enter/.claude/settings.json"
grep -q 'recall\\" hook Stop' "$h_enter/.codex/hooks.json"
echo "piped get.sh, only Enter at the hook question: PASS"

# 7b. Direct TTY get.sh --yes --features doc-harness,scope-guard must stay non-interactive.
h_pty_yes="$TEST_ROOT/pty-yes-scope"
mkdir -p "$h_pty_yes/.claude"
python3 - "$KIT_DIR/get.sh" "$KIT_DIR" "$h_pty_yes" <<'PY'
import fcntl, os, pty, select, subprocess, sys, termios

get_sh, kit_dir, home = sys.argv[1:]
master, slave = pty.openpty()
env = os.environ.copy()
for k in ("MRCALL_KIT_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
    env.pop(k, None)
env["HOME"] = home
env["PA2S_SOURCE_DIR"] = kit_dir

proc = subprocess.Popen(
    ["sh", get_sh, "--yes", "--clients", "claude", "--features", "doc-harness,scope-guard"],
    stdin=slave,
    stdout=slave,
    stderr=slave,
    env=env,
    preexec_fn=lambda: (os.setsid(), fcntl.ioctl(slave, termios.TIOCSCTTY, 0)),
    close_fds=True,
)
os.close(slave)
buf = b""
while True:
    r, _, _ = select.select([master], [], [], 15)
    if not r:
        proc.kill()
        raise TimeoutError(f"PTY hung waiting for prompt under get.sh --yes:\n{buf.decode('utf-8', 'replace')}")
    try:
        chunk = os.read(master, 4096)
    except OSError:
        break
    if not chunk:
        break
    buf += chunk
os.close(master)
rc = proc.wait(timeout=15)
out = buf.decode("utf-8", "replace")
assert rc == 0, f"TTY get.sh --yes exited {rc}:\n{out}"
assert "Activate scope guard" not in out, f"Unexpected interactive scope-guard prompt:\n{out}"
PY
if [ -f "$h_pty_yes/.claude/settings.json" ] && grep -q 'scope_guard' "$h_pty_yes/.claude/settings.json"; then
  echo "expected scope-guard to remain dormant under get.sh --yes" >&2
  exit 1
fi
echo "direct tty get.sh --yes --features doc-harness,scope-guard stays non-interactive: PASS"

# 8. Standalone piped uninstall.sh removes get.sh copy-mode install cleanly.
cat "$KIT_DIR/uninstall.sh" | env -u MRCALL_KIT_HOME HOME="$h_active" bash -s -- --yes >/dev/null
test ! -e "$h_active/.config/pa2s/recall"
test ! -e "$h_active/.claude/commands/pa2s-save.md"
test ! -e "$h_active/.agents/skills/pa2s-save"
must_not_match 'pa2s/recall' "$h_active/.claude/settings.json"
must_not_match 'pa2s/recall' "$h_active/.codex/hooks.json"
echo "piped uninstall.sh cleans get.sh install: PASS"

# 9. Tarball archive URL path via local HTTP server (PA2S_ARCHIVE_URL).
h_url="$TEST_ROOT/url"
mkdir -p "$h_url"
tarball="$TEST_ROOT/pa2s.tar.gz"
git -C "$KIT_DIR" archive --format=tar.gz --prefix=pa2s-test/ HEAD -o "$tarball"
# Inject uncommitted get.sh and updated install.sh into a synthetic tarball for offline test.
syn="$TEST_ROOT/syn/pa2s-test"
mkdir -p "$syn"
tar -xzf "$tarball" -C "$TEST_ROOT/syn"
cp "$KIT_DIR/install.sh" "$syn/install.sh"
cp "$KIT_DIR/get.sh" "$syn/get.sh"
cp -R "$KIT_DIR"/shared/skills/pa2s-{help,status,settings} "$syn/shared/skills/"
cp "$KIT_DIR/shared/scripts/env-migrate.py" "$syn/shared/scripts/env-migrate.py"
cp "$KIT_DIR/shared/scripts/install_inventory.py" "$syn/shared/scripts/install_inventory.py"
cp "$KIT_DIR/shared/scripts/pa2s.py" "$syn/shared/scripts/pa2s.py"
cp "$KIT_DIR/codex/scripts/agent-roster.py" "$syn/codex/scripts/agent-roster.py"
tar -czf "$tarball" -C "$TEST_ROOT/syn" pa2s-test

python3 - "$KIT_DIR/get.sh" "$tarball" "$h_url" <<'PY'
import functools, http.server, os, subprocess, sys, threading

get_sh, tarball, home = sys.argv[1:]
directory = os.path.dirname(tarball)
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=directory)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
try:
    url = f"http://127.0.0.1:{srv.server_address[1]}/{os.path.basename(tarball)}"
    env = os.environ.copy()
    for k in ("MRCALL_KIT_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        env.pop(k, None)
    env["HOME"] = home
    env["PA2S_ARCHIVE_URL"] = url
    r = subprocess.run(
        ["sh", "-c", f'cat "{get_sh}" | sh -s -- --clients codex --yes'],
        env=env, text=True, capture_output=True, check=True,
    )
    assert "codex: hooks dormant" in r.stdout, r.stdout
finally:
    srv.shutdown()
PY
test -f "$h_url/.agents/skills/pa2s-save/SKILL.md"
echo "piped get.sh PA2S_ARCHIVE_URL tarball download: PASS"

# 11. Pinned older release archive (without agy/) must not send agy from clean home or auto-detect, and must reject explicit --clients agy.
old_tar="$TEST_ROOT/v9.15.0.tar.gz"
if git -C "$KIT_DIR" rev-parse --verify -q "v9.15.0^{commit}" >/dev/null 2>&1; then
  git -C "$KIT_DIR" archive --format=tar.gz --prefix="mrcall-ai-kit-v9.15.0/" v9.15.0 -o "$old_tar"
else
  mock_old="$TEST_ROOT/mock-old/mrcall-ai-kit-v9.15.0"
  mkdir -p "$mock_old"
  cat >"$mock_old/install.sh" <<'SH'
#!/usr/bin/env bash
for arg in "$@"; do
  case "$arg" in
    *agy*) echo "unsupported environment: $arg" >&2; exit 1 ;;
  esac
done
echo "[dry-run] legacy installer ok: $*"
SH
  chmod +x "$mock_old/install.sh"
  tar -czf "$old_tar" -C "$TEST_ROOT/mock-old" mrcall-ai-kit-v9.15.0
fi

h_old_clean="$TEST_ROOT/old-clean"
mkdir -p "$h_old_clean"
out_old_clean="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_clean" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --ref v9.15.0 --yes --dry-run)"
grep -q "Installing PA²S for: claude,codex,opencode (" <<<"$out_old_clean"
must_not_match "Installing PA²S for: .*agy" <<<"$out_old_clean"

h_old_det="$TEST_ROOT/old-detected"
mkdir -p "$h_old_det/.gemini/antigravity-cli" "$h_old_det/.codex"
out_old_det="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_det" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --ref v9.15.0 --yes --dry-run)"
grep -q "Installing PA²S for: codex (" <<<"$out_old_det"
must_not_match "Installing PA²S for: .*agy" <<<"$out_old_det"

if err_old_agy="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_clean" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients agy --ref v9.15.0 --yes --dry-run 2>&1)"; then
  echo "expected explicit --clients agy against pre-agy archive to fail" >&2
  exit 1
fi
grep -q "does not support agy" <<<"$err_old_agy"

if err_old_layout="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_noact" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients claude --ref v9.15.0 --features doc-harness --no-activate-memory --yes 2>&1)"; then
  echo "expected legacy-layout ref to refuse downgrading an installed PA²S layout" >&2
  exit 1
fi
grep -qF 'uses the legacy install layout' <<<"$err_old_layout"
test -f "$h_noact/.config/pa2s/installed.tsv"
test ! -e "$h_noact/.config/mrcall-ai-kit"
test ! -L "$h_noact/.config/mrcall-ai-kit"
echo "get.sh refuses legacy-layout downgrade: PASS"

legacy_agy_src="$TEST_ROOT/legacy-with-agy"
mkdir -p "$legacy_agy_src"
if git -C "$KIT_DIR" rev-parse --verify -q 'v9.23.0^{commit}' >/dev/null; then
  legacy_agy_ref=v9.23.0
else
  legacy_agy_ref=373f3af5b24a3597dc5edc0b7552359e854e197a
fi
git -C "$KIT_DIR" archive "$legacy_agy_ref" | tar -xf - -C "$legacy_agy_src"

h_old_active="$TEST_ROOT/old-active-agy"
proj_old_active="$TEST_ROOT/proj-old-active"
mkdir -p "$h_old_active/.gemini/antigravity-cli" "$h_old_active/.codex" "$proj_old_active"
git -C "$proj_old_active" init -q
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_active" PA2S_SOURCE_DIR="$legacy_agy_src" sh -s -- --clients codex,agy --activate-memory --yes >/dev/null
if err_downgrade="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_active" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes 2>&1)"; then
  echo "expected pre-agy reinstall with active agy hooks to fail cleanly" >&2
  exit 1
fi
grep -q "does not support agy, which currently has active memory hooks" <<<"$err_downgrade"
grep -qF "python3 \"$h_old_active/.config/mrcall-ai-kit/recall\" off agy" <<<"$err_downgrade"
test -f "$h_old_active/.config/mrcall-ai-kit/memory/agy_reader.py"
test ! -e "$h_old_active/.config/pa2s"
out_keep_agy="$(env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_active" MRCALL_KIT_MEMORY_HOME="$TEST_ROOT/mem-old-active" python3 "$h_old_active/.config/mrcall-ai-kit/recall" --project "$proj_old_active" --json import --client agy --session missing-id)"
grep -q '"files_unreadable": 1' <<<"$out_keep_agy"

python3 - "$h_old_active/.gemini/config/hooks.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding='utf-8'))
d['mrcall-memory']['enabled'] = False
json.dump(d, open(p, 'w', encoding='utf-8'))
PY
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_active" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes --dry-run >/dev/null
HOME="$h_old_active" python3 "$h_old_active/.config/mrcall-ai-kit/recall" on agy >/dev/null
suggested_cmd="$(printf '%s\n' "$err_downgrade" | sed -n "s/.*run '\\([^']*\\)' first.*/\\1/p")"
test -n "$suggested_cmd"
env -u MRCALL_KIT_HOME HOME="$h_old_active" PATH="/usr/bin:/bin" sh -c "$suggested_cmd" >/dev/null
if grep -q 'mrcall-memory' "$h_old_active/.gemini/config/hooks.json"; then
  echo "expected standard suggested off command to clear mrcall-memory hooks" >&2
  exit 1
fi
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_active" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes --dry-run >/dev/null

h_old_root="$TEST_ROOT/old-root-hooks"
mkdir -p "$h_old_root/.gemini/config" "$h_old_root/.codex"
cat >"$h_old_root/.gemini/config/hooks.json" <<'JSON'
{"PreInvocation": [{"type": "command", "command": "python3 \"/tmp/x/recall\" hook PreInvocation --client agy; exit 0"}]}
JSON
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_root" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes --dry-run >/dev/null

# Foreign handler with name='mrcall-memory' but foreign command stays untouched by recall off agy and does not block pre-agy downgrade.
h_old_foreign="$TEST_ROOT/old-foreign-name"
mkdir -p "$h_old_foreign/.gemini/antigravity-cli" "$h_old_foreign/.codex"
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_foreign" PA2S_SOURCE_DIR="$legacy_agy_src" sh -s -- --clients codex,agy --activate-memory --yes >/dev/null
python3 - "$h_old_foreign/.gemini/config/hooks.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding='utf-8'))
d['mrcall-memory']['Stop'].append({'type': 'command', 'name': 'mrcall-memory', 'command': 'printf foreign'})
json.dump(d, open(p, 'w', encoding='utf-8'))
PY
env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_foreign" python3 "$h_old_foreign/.config/mrcall-ai-kit/recall" off agy >/dev/null
grep -q 'printf foreign' "$h_old_foreign/.gemini/config/hooks.json"
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_foreign" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes --dry-run >/dev/null

# Interactive PTY with agy canonical group disabled ('enabled': false) must offer activation prompt and enable agy hooks.
h_pty_agy_off="$TEST_ROOT/pty-agy-disabled"
mkdir -p "$h_pty_agy_off/.gemini/antigravity-cli"
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_pty_agy_off" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients agy --activate-memory --yes >/dev/null
python3 - "$h_pty_agy_off/.gemini/config/hooks.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding='utf-8'))
d['pa2s-memory']['enabled'] = False
json.dump(d, open(p, 'w', encoding='utf-8'))
PY
python3 - "$KIT_DIR/get.sh" "$KIT_DIR" "$h_pty_agy_off" <<'PY'
import os, pty, select, subprocess, sys
get_sh, kit_dir, home = sys.argv[1:]
master, slave = pty.openpty()
env = os.environ.copy()
for k in ("MRCALL_KIT_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
    env.pop(k, None)
env["HOME"] = home
env["PA2S_SOURCE_DIR"] = kit_dir
proc = subprocess.Popen(
    ["sh", "-c", f'cat "{get_sh}" | sh'],
    stdin=subprocess.DEVNULL,
    stdout=slave,
    stderr=slave,
    env=env,
    preexec_fn=lambda: (os.setsid(), __import__("fcntl").ioctl(slave, __import__("termios").TIOCSCTTY, 0)),
    close_fds=True,
)
os.close(slave)
buf = b""
sent_clients = False
sent_memory = False
while True:
    r, _, _ = select.select([master], [], [], 20)
    if not r:
        raise TimeoutError(f"PTY timeout; output so far:\n{buf.decode('utf-8', 'replace')}")
    try:
        chunk = os.read(master, 4096)
    except OSError:
        break
    if not chunk:
        break
    buf += chunk
    text = buf.decode("utf-8", "replace")
    if not sent_clients and "Install for [" in text:
        os.write(master, b"\n")
        sent_clients = True
    if not sent_memory and "Enable automatic session memory now for [agy]?" in text:
        os.write(master, b"y\n")
        sent_memory = True
os.close(master)
rc = proc.wait(timeout=20)
out = buf.decode("utf-8", "replace")
assert rc == 0, f"PTY install exited {rc}:\n{out}"
assert sent_clients and sent_memory, f"Missing expected interactive prompts:\n{out}"
assert "agy: hooks active" in out, out
PY

# Alternate MRCALL_KIT_HOME symlinked to ~/.config/mrcall-ai-kit: active agy hooks written under MRCALL_KIT_HOME must block downgrade until recall off agy runs, with or without MRCALL_KIT_HOME set.
h_old_alt="$TEST_ROOT/old-alt-kithome"
alt_kit="$TEST_ROOT/alt-kit-link"
mkdir -p "$h_old_alt/.gemini/antigravity-cli" "$h_old_alt/.codex"
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_alt" PA2S_SOURCE_DIR="$legacy_agy_src" sh -s -- --clients codex,agy --no-activate-memory --yes >/dev/null
ln -s "$h_old_alt/.config/mrcall-ai-kit" "$alt_kit"
HOME="$h_old_alt" MRCALL_KIT_HOME="$alt_kit" python3 "$alt_kit/recall" on agy >/dev/null
if err_alt="$(cat "$KIT_DIR/get.sh" | env -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_alt" MRCALL_KIT_HOME="$alt_kit" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes 2>&1)"; then
  echo "expected pre-agy reinstall with active alternate-MRCALL_KIT_HOME agy hooks to fail cleanly" >&2
  exit 1
fi
grep -q "does not support agy, which currently has active memory hooks" <<<"$err_alt"
if err_alt_unset="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_alt" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes 2>&1)"; then
  echo "expected pre-agy reinstall without MRCALL_KIT_HOME to detect symlinked-kit agy hooks" >&2
  exit 1
fi
grep -q "does not support agy, which currently has active memory hooks" <<<"$err_alt_unset"
grep -q "MRCALL_KIT_HOME=\"$h_old_alt/.config/mrcall-ai-kit\" python3 \"$h_old_alt/.config/mrcall-ai-kit/recall\" off agy" <<<"$err_alt_unset"
test -f "$h_old_alt/.config/mrcall-ai-kit/memory/agy_reader.py"
env -u MRCALL_KIT_HOME HOME="$h_old_alt" python3 "$h_old_alt/.config/mrcall-ai-kit/recall" off agy >/dev/null
if [ -f "$h_old_alt/.gemini/config/hooks.json" ] && grep -q 'mrcall-memory' "$h_old_alt/.gemini/config/hooks.json"; then
  echo "expected recall off agy without MRCALL_KIT_HOME to clear mrcall-memory hooks" >&2
  exit 1
fi
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_alt" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --dry-run --yes >/dev/null
cat "$KIT_DIR/get.sh" | env -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_alt" MRCALL_KIT_HOME="$alt_kit" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes --dry-run >/dev/null

# --mode symlink with component/../recall and renamed file symlink aliases: get.sh must block downgrade with working off command
h_old_sym="$TEST_ROOT/old-sym-alias"
sym_alias_dir="$TEST_ROOT/sym-alias-dir"
mkdir -p "$h_old_sym/.gemini/antigravity-cli" "$h_old_sym/.codex" "$sym_alias_dir"
HOME="$h_old_sym" "$legacy_agy_src/install.sh" --environment codex,agy --features doc-harness,memory --mode symlink --on-exist skip --yes >/dev/null
mkdir -p "$h_old_sym/.config/mrcall-ai-kit/sub"
ln -s "$h_old_sym/.config/mrcall-ai-kit/sub" "$sym_alias_dir/component"
ln -s "component/../recall" "$sym_alias_dir/rel-comp-alias"
ln -s "$h_old_sym/.config/mrcall-ai-kit/recall" "$sym_alias_dir/recall-alias"
python3 - "$h_old_sym/.gemini/config/hooks.json" "$sym_alias_dir/rel-comp-alias" "$sym_alias_dir/recall-alias" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
comp_alias, renamed_alias = sys.argv[2], sys.argv[3]
p.parent.mkdir(parents=True, exist_ok=True)
data = {
    'mrcall-memory': {
        'PreInvocation': [{'type': 'command', 'name': 'mrcall-memory', 'command': f'python3 "{comp_alias}" hook PreInvocation --client agy; exit 0', 'timeout': 15}],
        'Stop': [{'type': 'command', 'name': 'mrcall-memory', 'command': f'python3 "{renamed_alias}" hook Stop --client agy; exit 0', 'timeout': 15}],
    }
}
p.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
PY
if err_sym="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_sym" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --yes 2>&1)"; then
  echo "expected pre-agy reinstall with --mode symlink alias hooks to fail cleanly" >&2
  exit 1
fi
expected_off="MRCALL_KIT_HOME=\"$h_old_sym/.config/mrcall-ai-kit\" python3 \"$h_old_sym/.config/mrcall-ai-kit/recall\" off agy"
grep -q "does not support agy, which currently has active memory hooks" <<<"$err_sym"
grep -qF "$expected_off" <<<"$err_sym"
test -f "$h_old_sym/.config/mrcall-ai-kit/memory/agy_reader.py"
HOME="$h_old_sym" sh -c "$expected_off" >/dev/null
if grep -q 'mrcall-memory' "$h_old_sym/.gemini/config/hooks.json"; then
  echo "expected suggested off command to remove symlink alias hooks" >&2
  exit 1
fi
cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_old_sym" PA2S_ARCHIVE_URL="file://$old_tar" sh -s -- --clients codex --ref v9.15.0 --no-activate-memory --dry-run --yes >/dev/null
echo "piped get.sh pinned pre-agy release compatibility: PASS"
env -u MRCALL_KIT_HOME -u CODEX_HOME HOME="$h_old_foreign" "$KIT_DIR/uninstall.sh" --yes >/dev/null
test ! -e "$h_old_foreign/.config/mrcall-ai-kit/recall"
test ! -e "$h_old_foreign/.config/pa2s"
grep -q 'printf foreign' "$h_old_foreign/.gemini/config/hooks.json"
echo "latest standalone uninstall also handles a legacy-only manifest: PASS"

# Next Steps must stay scoped to the selected features (doc-harness vs memory)
h_next_doc="$TEST_ROOT/next-doc-only"
mkdir -p "$h_next_doc/.gemini/antigravity-cli"
out_next_doc="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_next_doc" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients agy --features doc-harness --yes)"
grep -q '/pa2s-init' <<<"$out_next_doc"
if grep -qE '/pa2s-save|/pa2s-resume' <<<"$out_next_doc"; then
  echo "expected --features doc-harness Next Steps to omit /pa2s-save and /pa2s-resume" >&2
  exit 1
fi

h_next_mem="$TEST_ROOT/next-mem-only"
mkdir -p "$h_next_mem/.gemini/antigravity-cli"
out_next_mem="$(cat "$KIT_DIR/get.sh" | env -u MRCALL_KIT_HOME -u CODEX_HOME -u CLAUDE_CONFIG_DIR HOME="$h_next_mem" PA2S_SOURCE_DIR="$KIT_DIR" sh -s -- --clients agy --features memory --no-activate-memory --yes)"
grep -q '/pa2s-save' <<<"$out_next_mem"
if grep -q '/pa2s-init' <<<"$out_next_mem"; then
  echo "expected --features memory Next Steps to omit /pa2s-init" >&2
  exit 1
fi
echo "piped get.sh feature-scoped Next Steps: PASS"
