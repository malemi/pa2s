import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'shared/scripts/env-migrate.py'


def environment(home, **overrides):
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(('PA2S_', 'MRCALL_')) and name != 'ZDOTDIR'}
    return dict(env, HOME=str(home), **overrides)


def invoke(home, *args, **overrides):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                          env=environment(home, **overrides), text=True, capture_output=True)


def test_profile_preview_apply_repeat_and_literals(tmp_path):
    profile = tmp_path / '.bashrc'
    original = b'''# retain MRCALL_KIT_BOARD_HOME in a comment
export MRCALL_KIT_BOARD_HOME="$HOME/a b"
MRCALL_KIT_MEMORY_HOME="${MRCALL_KIT_BOARD_HOME}/memory" MRCALL_KIT_SESSION_MEMORY=off command true
MRCALL_KIT_BOARD_HOME=/path\\ with\\ spaces MRCALL_KIT_MEMORY_HOME=/memory command true
printf '%s' 'literal MRCALL_KIT_MEMORY_HOME' "MRCALL_KIT_MEMORY_HOME" MRCALL_KIT_DIR=literal
printf '%s' "${MRCALL_KIT_MEMORY_HOME:-${MRCALL_KIT_BOARD_HOME}}" \\$MRCALL_KIT_HOME
export MRCALL_KIT_HOME="$HOME/custom"
export MRCALL_KIT_DIR
x=$(cat <<'EOF'
ordinary literal content MRCALL_KIT_MEMORY_HOME
EOF
)
'''
    profile.write_bytes(original)
    profile.chmod(0o640)
    preview = invoke(tmp_path)
    assert preview.returncode == 0, preview.stderr
    assert 'Would migrate' in preview.stdout and 'Legacy HOME retained' in preview.stdout
    assert profile.read_bytes() == original
    result = invoke(tmp_path, '--apply')
    assert result.returncode == 0, result.stderr
    expected = original.replace(b'MRCALL_KIT_BOARD_HOME=', b'PA2S_BOARD_HOME=').replace(
        b'MRCALL_KIT_MEMORY_HOME=', b'PA2S_MEMORY_HOME=').replace(
        b'${MRCALL_KIT_BOARD_HOME}', b'${PA2S_BOARD_HOME}').replace(
        b'${MRCALL_KIT_MEMORY_HOME:-', b'${PA2S_MEMORY_HOME:-').replace(
        b'MRCALL_KIT_SESSION_MEMORY=', b'PA2S_SESSION_MEMORY=').replace(
        b'export MRCALL_KIT_DIR\n', b'export PA2S_DIR\n')
    assert profile.read_bytes() == expected
    assert profile.stat().st_mode & 0o777 == 0o640
    repeated = invoke(tmp_path, '--apply')
    assert repeated.returncode == 0 and 'No environment names to migrate.' in repeated.stdout
    assert profile.read_bytes() == expected
    result = invoke(tmp_path, '--include-home', '--apply', profile)
    assert result.returncode == 0, result.stderr
    assert b'export PA2S_HOME=' in profile.read_bytes()
    assert b'\\$MRCALL_KIT_HOME' in profile.read_bytes()


def test_profiles_cross_file_conflicts_and_symlink(tmp_path):
    first = tmp_path / '.profile'
    first.write_text('export MRCALL_KIT_BOARD_HOME=legacy\nexport MRCALL_KIT_MEMORY_HOME=memory\n')
    target = tmp_path / 'dotfile'
    target.write_text('export PA2S_BOARD_HOME=current\n')
    link = tmp_path / '.zshrc'
    link.symlink_to(target)
    result = invoke(tmp_path, '--apply')
    assert result.returncode == 1 and 'MRCALL_KIT_BOARD_HOME / PA2S_BOARD_HOME' in result.stderr
    assert 'legacy' not in result.stderr and 'current' not in result.stderr
    assert first.read_text().startswith('export MRCALL_KIT_BOARD_HOME=')
    target.write_text('export MRCALL_KIT_DASHBOARD_HOME=dash\n')
    result = invoke(tmp_path, '--apply')
    assert result.returncode == 0, result.stderr
    assert link.is_symlink() and target.read_text() == 'export PA2S_DASHBOARD_HOME=dash\n'


def test_current_shell_safe_defaults_and_conflicts(tmp_path):
    env = environment(tmp_path, MRCALL_KIT_HOME='/custom root', MRCALL_KIT_MEMORY_HOME='memory path')
    code = invoke(tmp_path, '--shell').stdout
    assert '/custom root' not in code and 'memory path' not in code
    shell = subprocess.run(['sh', '-eu', '-c', code + '''
[ "$PA2S_HOME" = "$MRCALL_KIT_HOME" ]
[ "$PA2S_MEMORY_HOME" = "memory path" ]
[ "${MRCALL_KIT_MEMORY_HOME+x}" = "" ]
'''], env=env, text=True, capture_output=True)
    assert shell.returncode == 0, shell.stderr
    code = invoke(tmp_path, '--shell', '--include-home').stdout
    shell = subprocess.run(['sh', '-eu', '-c', code + '\n[ "$PA2S_HOME" = "/custom root" ] && [ "${MRCALL_KIT_HOME+x}" = "" ]'],
                           env=env, text=True, capture_output=True)
    assert shell.returncode == 0, shell.stderr
    result = subprocess.run(['sh', '-c', code], env=dict(env, PA2S_HOME='/different root'),
                            text=True, capture_output=True)
    assert result.returncode != 0 and 'Conflicting MRCALL_KIT_HOME / PA2S_HOME' in result.stderr
    assert '/different root' not in result.stderr and '/custom root' not in result.stderr


def test_heredoc_refusal_preserves_profiles(tmp_path):
    profile = tmp_path / '.profile'
    contents = b"export MRCALL_KIT_BOARD_HOME=board\ncat <<EOF\n$MRCALL_KIT_MEMORY_HOME expansion\nEOF\n"
    profile.write_bytes(contents)
    result = invoke(tmp_path, '--apply')
    assert result.returncode == 1 and 'here-document' in result.stderr
    assert profile.read_bytes() == contents


def test_real_installed_script_and_uninstall(tmp_path):
    env = environment(tmp_path)
    subprocess.run(['bash', str(ROOT / 'install.sh'), '--environment', 'claude', '--features', 'shortcuts',
                    '--mode', 'copy', '--on-exist', 'backup', '--yes'], env=env, check=True, capture_output=True)
    script = tmp_path / '.config/pa2s/env-migrate.py'
    assert script.is_file()
    profile = tmp_path / '.zshrc'
    profile.write_text('export MRCALL_KIT_DIR=checkout\n')
    result = subprocess.run([sys.executable, str(script), '--apply'], env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert profile.read_text() == 'export PA2S_DIR=checkout\n'
    subprocess.run(['bash', str(ROOT / 'uninstall.sh'), '--yes'], env=env, check=True, capture_output=True)
    assert not script.exists()
    assert profile.read_text() == 'export PA2S_DIR=checkout\n'


def test_owned_cron_migration_and_absence(tmp_path):
    import hashlib
    import shlex

    kit = tmp_path / '.config/pa2s'
    cron_file = tmp_path / 'fixture-crontab'
    scripts = tmp_path / 'bin'
    scripts.mkdir()
    cron = scripts / 'crontab'
    cron.write_text('''#!/bin/sh
case "$1" in
  -l) if [ -f "$CRON_FIXTURE" ]; then cat "$CRON_FIXTURE"; else echo 'no crontab for fixture' >&2; exit 1; fi ;;
  -) cat > "$CRON_FIXTURE" ;;
  *) exit 2 ;;
esac
''')
    cron.chmod(0o755)
    env = environment(tmp_path, PATH=str(scripts) + ':' + os.environ['PATH'], CRON_FIXTURE=str(cron_file))
    subprocess.run(['bash', str(ROOT / 'install.sh'), '--environment', 'claude', '--features', 'doc-harness,supervision',
                    '--mode', 'copy', '--on-exist', 'backup', '--yes'], env=env, check=True, capture_output=True)
    script = kit / 'env-migrate.py'
    kit_key = hashlib.sha256(os.fsencode(kit)).hexdigest()[:16]
    state = tmp_path / 'custom state'
    state_key = hashlib.sha256(str(state).encode()).hexdigest()[:16]
    budget_prefix = f'# pa2s:ai-budget:{kit_key}:'
    supervision_prefix = f'# mrcall-ai-kit:supervision:{state_key}:'
    budget = '23 * * * * ' + shlex.join(['/usr/bin/env', '-i', f'HOME={tmp_path}', 'PATH=/usr/bin',
        f'MRCALL_KIT_HOME={kit}', '/usr/bin/python3', str(kit / 'ai-budget.py'), 'refresh', '--if-stale']) + ' >/dev/null 2>&1\n'
    supervision = '* * * * * ' + shlex.join(['/usr/bin/env', '-i', f'HOME={tmp_path}',
        f'CODEX_HOME={tmp_path / ".codex"}', 'PATH=/usr/bin', f'MRCALL_KIT_BOARD_HOME={tmp_path / "custom board"}',
        '/usr/bin/python3', str(kit / 'supervision/cli.py'), '--state-dir', str(state), 'tick']) + ' >/dev/null 2>&1\n'
    foreign = '9 * * * * MRCALL_KIT_HOME=foreign printf MRCALL_KIT_BOARD_HOME=unrelated\n'
    source = foreign + budget_prefix + 'start\n' + budget + budget_prefix + 'end\n' + supervision_prefix + 'start\n' + supervision + supervision_prefix + 'end\n'
    expected = source.replace(budget, budget.replace('MRCALL_KIT_HOME=', 'PA2S_HOME=')).replace(
        supervision, supervision.replace('MRCALL_KIT_BOARD_HOME=', 'PA2S_BOARD_HOME=')).replace(
        supervision_prefix, supervision_prefix.replace('mrcall-ai-kit', 'pa2s'))
    cron_file.write_text(source)
    for options, persisted in [(['--cron'], source), (['--cron', '--apply'], expected), (['--cron', '--apply'], expected)]:
        result = subprocess.run([sys.executable, str(script), *options], env=env, text=True, capture_output=True)
        assert result.returncode == 0, (result.stderr, result.stdout)
        assert cron_file.read_text() == persisted
    cron_file.unlink()
    result = subprocess.run([sys.executable, str(script), '--cron', '--apply'], env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert not cron_file.exists()


def test_bootstrap_historical_archive_receives_canonical_values(tmp_path):
    import tarfile

    archive = tmp_path / 'old.tar.gz'
    tag = subprocess.run(['git', 'rev-parse', '--verify', 'v9.23.0^{commit}'], cwd=ROOT, capture_output=True)
    ref = 'v9.23.0' if tag.returncode == 0 else '373f3af5b24a3597dc5edc0b7552359e854e197a'
    subprocess.run(['git', 'archive', '--format=tar.gz', '--prefix=old/', '-o', str(archive), ref], cwd=ROOT, check=True)
    with tarfile.open(archive, 'r:gz') as old:
        old.extractall(tmp_path)
    source = tmp_path / 'old'
    installer = source / 'install.sh'
    installer.rename(source / 'install-legacy.sh')
    names = ('HOME', 'DIR', 'MEMORY_HOME', 'BOARD_HOME', 'DASHBOARD_HOME', 'MEMORY_SLICE_TIMEOUT',
             'OPENCODE_RUN_TIMEOUT_MS', 'SESSION_MEMORY')
    assertions = '\n'.join(f'[ "$MRCALL_KIT_{name}" = "$PA2S_{name}" ]' for name in names)
    installer.write_text('#!/bin/sh\nset -eu\n' + assertions + '\nprintf "legacy bridge verified\\n"\nexec bash "$(dirname "$0")/install-legacy.sh" "$@"\n')
    with tarfile.open(archive, 'w:gz') as old:
        old.add(source, arcname='old')
    home = tmp_path / 'home'
    home.mkdir()
    values = {f'PA2S_{name}': str(tmp_path / name.lower()) for name in names}
    values.update(PA2S_MEMORY_SLICE_TIMEOUT='20', PA2S_OPENCODE_RUN_TIMEOUT_MS='5000', PA2S_SESSION_MEMORY='off')
    env = environment(home, PA2S_ARCHIVE_URL=archive.as_uri(), MRCALL_KIT_HOME=str(tmp_path / 'old-home'), **values)
    result = subprocess.run(['sh', str(ROOT / 'get.sh'), '--ref', 'v9.23.0', '--clients', 'claude',
                             '--features', 'doc-harness', '--yes', '--dry-run'], env=env, text=True, capture_output=True)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert 'legacy bridge verified' in result.stdout
    assert not (home / '.config/mrcall-ai-kit').exists()


def test_live_bare_variable_references_continue_working(tmp_path):
    profile = tmp_path / 'fixture.sh'
    profile.write_text('''export MRCALL_KIT_MEMORY_SLICE_TIMEOUT=20
export MRCALL_KIT_BOARD_HOME=/custom
(( MRCALL_KIT_MEMORY_SLICE_TIMEOUT > 0 ))
printf '%s\\n' "$((MRCALL_KIT_MEMORY_SLICE_TIMEOUT + 1))"
[[ -v MRCALL_KIT_BOARD_HOME ]] && printf '%s\\n' yes
test -v "MRCALL_KIT_BOARD_HOME"
printf -v MRCALL_KIT_BOARD_HOME %s '/new board'
printf '%s\\n' "$MRCALL_KIT_BOARD_HOME"
read -r MRCALL_KIT_SESSION_MEMORY <<<'off'
printf '%s\\n' "$MRCALL_KIT_SESSION_MEMORY"
export "MRCALL_KIT_DIR=checkout"
printf '%s\\n' "$MRCALL_KIT_DIR"
printf '%s\\n' 'literal MRCALL_KIT_BOARD_HOME'
''')
    env = environment(tmp_path)
    original = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    result = invoke(tmp_path, '--apply', profile)
    assert result.returncode == 0, result.stderr
    migrated = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    assert migrated.stdout == original.stdout == '21\nyes\n/new board\noff\ncheckout\nliteral MRCALL_KIT_BOARD_HOME\n'


def test_dynamic_variable_refusal_preflights_every_file(tmp_path):
    first = tmp_path / '.profile'
    first.write_text('export MRCALL_KIT_DIR=checkout\n')
    second = tmp_path / '.bashrc'
    examples = ['name=MRCALL_KIT_DIR\nprintf "%s" "${!name}"\n',
                'eval "export MRCALL_KIT_DIR=checkout"\n',
                'let "MRCALL_KIT_MEMORY_SLICE_TIMEOUT++"\n',
                'for MRCALL_KIT_DIR in checkout; do echo "$MRCALL_KIT_DIR"; done\n',
                'result="$(MRCALL_KIT_DIR=checkout env)"\n',
                'result=`MRCALL_KIT_DIR=checkout env`\n',
                'sh -c "export MRCALL_KIT_DIR=checkout"\n']
    for example in examples:
        second.write_text(example)
        result = invoke(tmp_path, '--apply')
        assert result.returncode == 1 and 'review this profile manually' in result.stderr
        assert first.read_text() == 'export MRCALL_KIT_DIR=checkout\n'
        assert second.read_text() == example



def test_quoted_substitution_refuses_actual_behavior_change(tmp_path):
    profile = tmp_path / 'fixture.sh'
    original = """export MRCALL_KIT_DIR=outer
result="$(MRCALL_KIT_DIR=inner bash -c 'printf "%s" "$MRCALL_KIT_DIR"')"
printf '%s\\n' "$result"
"""
    profile.write_text(original)
    env = environment(tmp_path)
    before = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    result = invoke(tmp_path, '--apply', profile)
    assert result.returncode == 1 and 'quoted command substitution' in result.stderr
    assert profile.read_text() == original
    after = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    assert before.stdout == after.stdout == 'inner\n'


def test_unrelated_complex_arithmetic_preserved(tmp_path):
    profile = tmp_path / 'fixture.sh'
    original = """export MRCALL_KIT_DIR=checkout
number=$(( $(printf 20) + 1 ))
printf '%s\\n' "$number" "$MRCALL_KIT_DIR"
"""
    profile.write_text(original)
    env = environment(tmp_path)
    before = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    result = invoke(tmp_path, '--apply', profile)
    assert result.returncode == 0, result.stderr
    assert profile.read_text() == original.replace('MRCALL_KIT_DIR', 'PA2S_DIR')
    after = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    assert before.stdout == after.stdout == '21\ncheckout\n'



def test_dynamic_printf_target_refuses_actual_behavior_change(tmp_path):
    profile = tmp_path / 'fixture.sh'
    original = """export MRCALL_KIT_DIR=checkout
stem=MRCALL_KIT
suffix=DIR
name="${stem}_${suffix}"
printf -v "$name" new
printf '%s\\n' "$MRCALL_KIT_DIR"
"""
    profile.write_text(original)
    env = environment(tmp_path)
    before = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    result = invoke(tmp_path, '--apply', profile)
    assert result.returncode == 1 and 'dynamic variable-name argument' in result.stderr
    assert profile.read_text() == original
    after = subprocess.run(['bash', '-eu', str(profile)], env=env, text=True, capture_output=True, check=True)
    assert before.stdout == after.stdout == 'new\n'


def test_indexed_array_refuses_before_changing_profiles(tmp_path):
    first = tmp_path / '.profile'
    first.write_text('export MRCALL_KIT_DIR=checkout\n')
    second = tmp_path / '.bashrc'
    originals = [
        'export MRCALL_KIT_MEMORY_SLICE_TIMEOUT=1\nvalues=(zero one)\n'
        'printf "%s\\n" "${values[MRCALL_KIT_MEMORY_SLICE_TIMEOUT]}"\n',
        'export MRCALL_KIT_MEMORY_SLICE_TIMEOUT=1\nvalues=(zero one)\n'
        'values[MRCALL_KIT_MEMORY_SLICE_TIMEOUT]=two\nprintf "%s\\n" "${values[1]}"\n',
        'export MRCALL_KIT_MEMORY_SLICE_TIMEOUT=1\nvalues=(zero one)\n'
        'printf "%s\\n" "${values[$(printf 0) + MRCALL_KIT_MEMORY_SLICE_TIMEOUT]}"\n',
        'export MRCALL_KIT_MEMORY_SLICE_TIMEOUT=1\nvalues=(zero one)\n'
        'printf -v "values[MRCALL_KIT_MEMORY_SLICE_TIMEOUT]" %s two\nprintf "%s\\n" "${values[1]}"\n',
        'export MRCALL_KIT_MEMORY_SLICE_TIMEOUT=1\nvalues=([MRCALL_KIT_MEMORY_SLICE_TIMEOUT]=one)\n'
        'printf "%s\\n" "${values[1]}"\n',
        'export MRCALL_KIT_MEMORY_SLICE_TIMEOUT=1\ndeclare -a values=(\n'
        '  [0]=zero [MRCALL_KIT_MEMORY_SLICE_TIMEOUT]=one\n)\nprintf "%s\\n" "${values[1]}"\n',
    ]
    env = environment(tmp_path)
    for original, expected in zip(originals, ('one\n', 'two\n', 'one\n', 'two\n', 'one\n', 'one\n')):
        second.write_text(original)
        before = subprocess.run(['bash', '-eu', str(second)], env=env, text=True, capture_output=True, check=True)
        result = invoke(tmp_path, '--apply')
        assert result.returncode == 1 and 'array subscript' in result.stderr
        assert first.read_text() == 'export MRCALL_KIT_DIR=checkout\n'
        assert second.read_text() == original
        after = subprocess.run(['bash', '-eu', str(second)], env=env, text=True, capture_output=True, check=True)
        assert before.stdout == after.stdout == expected

    second.write_text('export PA2S_MEMORY_SLICE_TIMEOUT=1\nvalues=([0]=zero [PA2S_MEMORY_SLICE_TIMEOUT]=one)\n'
                      'printf "%s\\n" "${values[PA2S_MEMORY_SLICE_TIMEOUT]}"\n')
    result = invoke(tmp_path, '--apply')
    assert result.returncode == 0, result.stderr
    assert first.read_text() == 'export PA2S_DIR=checkout\n'
    assert subprocess.run(['bash', '-eu', str(second)], env=env, text=True, capture_output=True,
                          check=True).stdout == 'one\n'
