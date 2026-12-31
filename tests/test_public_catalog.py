"""Public chat help must match native client entry points."""
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]


def test_catalog(tmp_path):
    env = dict(os.environ, HOME=str(tmp_path), PA2S_HOME=str(tmp_path / ".config/pa2s"))

    def run(*cmd):
        return subprocess.check_output(["bash", *cmd], cwd=ROOT, env=env, text=True)

    def shown(client, marker):
        output = run("shared/scripts/ai-help.sh", "--catalog", client)
        return sorted(line.split()[0][1:] for line in output.splitlines()
                      if line.startswith("  " + marker))

    inventory = run("install.sh", "--environment", "all", "--features", "all",
                    "--mode", "copy", "--on-exist", "backup", "--yes", "--path-inventory")
    oc_dir = tmp_path / ".config/opencode/commands"
    oc_commands = []
    for line in inventory.splitlines():
        if line.startswith("PA2S-INVENTORY\t"):
            _, source, target = line.split("\t")
            path = Path(target)
            if path.parent == oc_dir and path.name.startswith("pa2s-"):
                oc_commands.append(path.stem)
                if Path(source).name.startswith("pa2s-"):
                    command = Path(source).read_text()
                    assert f"Load the `{path.stem}` skill" in command
                    assert "$ARGUMENTS" in command
            if path.parent.name == "skills":
                path = path / "SKILL.md"
            elif path.parent.name != "commands":
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    common = "help tutorial status init save resume recall board dashboard settings update-features test-prune".split()
    for client in ("claude", "codex", "opencode", "agy"):
        expected = common.copy()
        if client in ("claude", "opencode"):
            expected.append("models")
        if client in ("claude", "codex"):
            expected.append("supervise")
        names = sorted("pa2s-" + x for x in expected)
        assert shown(client, "$" if client == "codex" else "/") == names
        if client == "opencode":
            assert sorted(oc_commands) == names

    memory = run("install.sh", "--environment", "opencode", "--features", "memory",
                 "--mode", "copy", "--on-exist", "backup", "--yes", "--path-inventory")
    paths = [Path(row.split("\t")[2]) for row in memory.splitlines()
             if row.startswith("PA2S-INVENTORY\t")]
    assert sorted(p.stem for p in paths if p.parent == oc_dir) == [
        "pa2s-help", "pa2s-recall", "pa2s-resume", "pa2s-save", "pa2s-settings", "pa2s-status"]

    (tmp_path / ".agents/skills/pa2s-board/SKILL.md").unlink()
    assert "pa2s-board" not in shown("codex", "$")
    assert "pa2s-board" in shown("claude", "/")
