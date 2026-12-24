"""A turn stays with the repository that held its path when the turn was written.

Repository B runs a turn at one path; then the path is C's, as a linked worktree or as a repository
created there. One setup writes the sessions the way each client does, for each way a turn names a path:

  file  the session runs in A and the turn writes a file at the path
  cwd   the path is the session's own directory
  hist  Antigravity only: the session runs in A and the typed prompt's history entry names the path
"""
import contextlib
import datetime
import json
import shutil

import test_memory_core as core
import test_memory_agy_reader as agy
from test_memory_resume import _block
from memory import checkpoint, importer, store

START = 1767261600  # 2026-01-01T10:00:00Z
TEXT = ('first prompt, run for B', 'second prompt, run for C', 'third prompt, run for B', 'fourth prompt, run for C')
NAMED = [(client, kind) for client in ('claude', 'codex', 'opencode', 'agy') for kind in ('file', 'cwd')]
NAMED.append(('agy', 'hist'))


def _iso(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


class PathCase(core.MemoryCase):
    def begin(self, client, kind, created=False):
        """A, B with a linked worktree at `self.path`, and C, which is `created` there or adds a worktree."""
        self.client, self.kind, self.created = client, kind, created
        self.activate('2020-01-01T00:00:00Z')
        self.a, self.b = self.make_repo('repo_a'), self.make_repo('repo_b')
        self.path = self.base / 'shared_path'
        self.c = self.path if created else self.make_repo('repo_c')
        self.records, self.files = {}, {}
        if client == 'opencode':
            self.db = self.opencode_db()
        if client == 'agy':
            self.agy_home = self.base / 'home/.gemini/antigravity-cli'
            self.agy_home.mkdir(parents=True)
        self.add_worktree(self.b)

    def add_worktree(self, repo):
        agy._git(repo, 'worktree', 'add', '-q', '-b', 'shared', self.path)

    def remove_worktree(self, repo):
        agy._git(repo, 'worktree', 'remove', '--force', self.path)
        agy._git(repo, 'branch', '-D', 'shared')

    def hand_over(self):
        self.remove_worktree(self.b)
        if self.created:
            shutil.copytree(core._committed_repository(), self.path)
        else:
            self.add_worktree(self.c)

    def sid(self, number):
        return f'01afixturesession000000000000000{number}a' if self.client == 'codex' else f'ses-{number}'

    def turn(self, n, session=0, cwd=None, target=None):
        """Turn `n` of a session, at the shared path unless `cwd` and `target` say otherwise."""
        at, sid = START + 60 * n, self.sid(session)
        if cwd is None:
            cwd = self.path if self.kind == 'cwd' else self.a
            target = self.path / f'file{n}.py' if self.kind == 'file' else None
        if target:
            target.write_text('x\n')
        first = sid not in self.records
        rows = self.records.setdefault(sid, [])
        getattr(self, f'_{self.client}_turn')(n, at, sid, cwd, target, rows, first)

    def _claude_turn(self, n, at, sid, cwd, target, rows, first):
        rows += [self.user(f'u{n}', TEXT[n], at=_iso(at), sid=sid, cwd=cwd, gitBranch='w'),
                 self.answer(f'a{n}', f'answer {n}', at=_iso(at + 5), sid=sid, edits=target)]
        self.files[sid] = self.write(*rows, sid=sid)
        self.write_history({'sessionId': sid, 'project': str(cwd), 'timestamp': at * 1000, 'display': TEXT[n]})

    def _codex_turn(self, n, at, sid, cwd, target, rows, first):
        def message(name, role, kind, text, when):
            return {'type': 'response_item', 'timestamp': _iso(when), 'payload': {
                'type': 'message', 'id': name, 'role': role, 'content': [{'type': kind, 'text': text}]}}
        if first:
            rows.append({'type': 'session_meta', 'timestamp': _iso(at), 'payload': {
                'id': sid, 'session_id': sid, 'cwd': str(cwd), 'source': 'cli', 'originator': 'codex-tui'}})
        rows.append(message(f'm{n}', 'user', 'input_text', TEXT[n], at))
        if target:
            rows.append({'type': 'event_msg', 'timestamp': _iso(at + 2), 'payload': {
                'type': 'item_completed', 'item': {'type': 'FileChange', 'changes': {str(target): {'type': 'add'}}}}})
        rows.append(message(f'r{n}', 'assistant', 'output_text', f'answer {n}', at + 5))
        day = self.codex_home / 'sessions/2026/01/01'
        day.mkdir(parents=True, exist_ok=True)
        self.files[sid] = day / f'rollout-2026-01-01T00-00-00-{sid}.jsonl'
        self.files[sid].write_text(''.join(json.dumps(row) + '\n' for row in rows))
        with open(self.codex_home / 'history.jsonl', 'a') as history:
            history.write(json.dumps({'session_id': sid, 'ts': at, 'text': TEXT[n]}) + '\n')

    def _opencode_turn(self, n, at, sid, cwd, target, rows, first):
        ms = at * 1000
        if first:
            self.db.execute('INSERT INTO session_v2 VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                            (sid, 'p', None, str(cwd), 't', '2.5.0', 'build', None, ms, ms, ms))
        content = [{'type': 'text', 'text': f'answer {n}'}]
        if target:
            content.append({'type': 'tool', 'name': 'edit', 'state': {
                'status': 'completed', 'input': {'filePath': str(target)}}})
        self.opencode_row(self.db, f'm{n}', sid, 'user', 2 * n, ms, {'text': TEXT[n]})
        self.opencode_row(self.db, f'r{n}', sid, 'assistant', 2 * n + 1, ms + 5000, {'content': content})

    def _agy_turn(self, n, at, sid, cwd, target, rows, first):
        when = datetime.datetime.fromtimestamp(at, datetime.timezone.utc)
        if first:
            agy._init_summaries_db(self.agy_home, [(sid, sid, '', 0, json.dumps([cwd.as_uri()]))])
        rows += [agy._prompt(2 * n, when, TEXT[n]),
                 agy._reply(2 * n + 1, when + datetime.timedelta(seconds=5), f'answer {n}', writes=target)]
        self.files[sid] = agy._write_transcript(self.agy_home, sid, rows)
        workspace = self.path if self.kind == 'hist' else cwd
        with open(self.agy_home / 'history.jsonl', 'a') as history:
            history.write(json.dumps(agy._typed(TEXT[n], when, workspace, sid)) + '\n')

    def drop_transcript(self, session=0):
        sid = self.sid(session)
        if self.client == 'opencode':
            self.db.execute('DELETE FROM session_message WHERE session_id=?', (sid,))
            self.db.execute('DELETE FROM session_v2 WHERE id=?', (sid,))
            self.db.commit()
        else:
            self.files[sid].unlink()

    def imports(self, *repos, rebuild=False):
        for repo in repos:
            importer.import_project(str(repo), env=self.env, clients=[self.client], rebuild=rebuild)

    def held(self, repo):
        prompts = self.column("SELECT text FROM messages WHERE text LIKE '% prompt, run for %' ORDER BY text", root=repo)
        return prompts, self.column('SELECT COUNT(*) FROM turns', root=repo)[0]

    def mark(self, repo):
        with contextlib.closing(store.open_project_db(str(repo), self.env)) as conn:
            conn.execute("UPDATE messages SET state='nothing-durable' WHERE text=?", (TEXT[0],))
            store.insert_after_compaction_delivery(conn, self.client, self.sid(0), START + 30, 10)
            conn.commit()

    def assert_marked(self, repo, when):
        self.assertEqual(
            (self.column('SELECT state FROM messages WHERE text=?', TEXT[0], root=repo),
             self.column('SELECT COUNT(*) FROM after_compaction_deliveries', root=repo)),
            (['nothing-durable'], [1]), when)

    def assert_each_has_its_own(self, when, c_exists=True):
        self.assertEqual(self.held(self.b), ([TEXT[0]], 1), f'B {when}')
        if c_exists:
            self.assertEqual(self.held(self.c), ([TEXT[1]], 1), f'C {when}')

    def as_9_20_0_left_it(self):
        """9.20.0 records the owner of a turn for the files it wrote and for nothing else."""
        self.assertNotEqual(self.kind, 'file')
        self.catalog('DELETE FROM known_worktree_turns')


class PathTakenByAnotherRepository(PathCase):
    def one_session_under_both_owners(self, client, kind):
        self.begin(client, kind)
        self.turn(0)
        self.imports(self.b)
        self.mark(self.b)
        self.hand_over()
        self.turn(1)
        self.imports(self.c, self.b)
        self.assert_each_has_its_own('after the next import')
        self.imports(self.c, rebuild=True)
        self.assert_each_has_its_own('after a rebuild in C')
        self.imports(self.b, rebuild=True)
        self.assert_each_has_its_own('after a rebuild in B while C holds the path')
        self.assert_marked(self.b, 'after a rebuild in B while C holds the path')
        self.remove_worktree(self.c)
        self.imports(self.b, self.c, rebuild=True)
        self.assert_each_has_its_own("after rebuilds without C's worktree")
        self.assert_marked(self.b, "after rebuilds without C's worktree")

    def two_sessions_seen_only_by_a(self, client, kind):
        """The import that saw B's turn was A's, and C is a repository created at the path."""
        self.begin(client, kind, created=True)
        self.turn(0)
        self.imports(self.a)
        self.hand_over()
        self.turn(1, session=1)
        self.imports(self.b, self.c)
        self.assert_each_has_its_own('after the next import')
        self.imports(self.c, self.b, rebuild=True)
        self.assert_each_has_its_own('after rebuilds while C holds the path')
        shutil.rmtree(self.path)
        self.imports(self.b, rebuild=True)
        self.assert_each_has_its_own('after a rebuild without C', c_exists=False)

    def test_a_hand_off_stays_with_the_owner_of_its_turn(self):
        # Codex: `recall resume` reads the hand-offs of a session again if an older reader catalogued it.
        def turn_with_hand_off(n, session=0, **where):
            self.turn(n, session, **where)
            rows = self.records[self.sid(session)]
            rows[-1]['payload']['content'][0]['text'] = _block(next_=TEXT[n])
            self.files[self.sid(session)].write_text(''.join(json.dumps(row) + '\n' for row in rows))

        def assert_only_its_own(repo, n):
            hand_off, _missing = checkpoint.extract_checkpoint(_block(next_=TEXT[n]))
            self.assertEqual(self.column('SELECT text FROM checkpoints', root=repo), [hand_off])

        self.begin('codex', 'cwd')
        turn_with_hand_off(0)
        self.imports(self.b)
        self.hand_over()
        turn_with_hand_off(1)
        turn_with_hand_off(3, session=1, cwd=self.a, target=self.path / 'written_from_a.py')
        self.imports(self.c, self.b)
        assert_only_its_own(self.b, 0)
        assert_only_its_own(self.c, 1)
        self.catalog("UPDATE files SET cursor=json_remove(cursor, '$.checkpoint_version')")
        with contextlib.closing(store.open_project_db(str(self.c), self.env)) as conn:
            conn.execute('DELETE FROM checkpoints')
            conn.commit()
        importer.refresh_codex_checkpoints(str(self.c), self.sid(0), env=self.env, budget=600)
        assert_only_its_own(self.c, 1)

    def test_a_rebuild_keeps_a_turn_whose_file_is_gone_while_its_session_goes_on_in_another(self):
        # Codex resumes a session in a second file under the same id. Alone, that file says "moved to C".
        self.begin('codex', 'cwd')
        self.turn(0)
        sid = self.sid(0)
        first = self.files[sid].rename(self.files[sid].with_name(f'rollout-2025-12-31T00-00-00-{sid}.jsonl'))
        self.imports(self.b)
        self.hand_over()
        del self.records[sid]
        self.turn(1)
        self.imports(self.c, self.b)
        first.unlink()
        self.imports(self.c, self.b, rebuild=True)
        self.assert_each_has_its_own('after rebuilds')


def _scenario(story, client, kind):
    def test(self):
        getattr(self, story)(client, kind)
    return test


for _client, _kind in NAMED:
    for _story in ('one_session_under_both_owners', 'two_sessions_seen_only_by_a'):
        setattr(PathTakenByAnotherRepository, f'test_{_story}_{_client}_{_kind}', _scenario(_story, _client, _kind))


class MemoryWrittenBy9_20_0(PathCase):
    """No record says whose the turn was, but the catalog names B for the session and B's store has it."""

    def before_the_correction(self, client, kind):
        self.begin(client, kind)
        self.turn(0)
        self.imports(self.b)
        self.mark(self.b)
        self.as_9_20_0_left_it()
        self.hand_over()
        self.turn(1)

    def settled(self):
        self.assert_each_has_its_own('after the first imports')
        self.imports(self.c, self.b, rebuild=True)
        self.assert_each_has_its_own('after rebuilds')
        self.assert_marked(self.b, 'after rebuilds')

    def test_the_earlier_owner_imports_first(self):
        # Codex: that import turns B's own row from "belongs" to "does not", the only name B had,
        # and reads again only the last of B's turns.
        self.begin('codex', 'cwd')
        self.turn(0)
        self.turn(2)
        self.imports(self.b)
        self.as_9_20_0_left_it()
        self.hand_over()
        self.turn(3)
        for rebuild in (False, True):
            self.imports(self.b, self.c, rebuild=rebuild)
            self.assertEqual((self.held(self.b), self.held(self.c)),
                             (([TEXT[0], TEXT[2]], 2), ([TEXT[3]], 1)), f'rebuild={rebuild}')

    def test_the_earlier_owner_rebuilds_first(self):
        self.before_the_correction('codex', 'cwd')
        self.imports(self.b, rebuild=True)
        self.imports(self.c)
        self.settled()

    def test_the_new_owner_imports_first(self):
        self.before_the_correction('opencode', 'cwd')
        self.imports(self.c, self.b)
        self.settled()

    def test_antigravity_gave_the_whole_session_to_its_first_owner(self):
        self.before_the_correction('agy', 'hist')
        self.imports(self.c, self.b)
        self.settled()

    def test_antigravity_named_the_owner_of_a_turn_that_only_a_had_imported(self):
        # B's store has nothing of the session: what names B is the first owner of the workspace.
        self.begin('agy', 'hist')
        self.turn(0)
        self.imports(self.a)
        self.as_9_20_0_left_it()
        self.hand_over()
        self.turn(1, session=1)
        self.imports(self.c, self.b)
        self.assert_each_has_its_own('after the first imports')
        self.imports(self.c, self.b, rebuild=True)
        self.assert_each_has_its_own('after rebuilds')

    def test_both_owners_are_named_and_the_path_is_gone(self):
        # Nobody holds the path any more: what tells is which of the two stores has the turn.
        self.begin('claude', 'cwd')
        self.turn(0)
        self.imports(self.b)
        self.hand_over()
        self.turn(1)
        self.imports(self.b, self.c)
        self.as_9_20_0_left_it()
        self.assertEqual(self.catalog('SELECT project_root FROM known_workspaces WHERE workspace_path=?',
                                      str(self.path)), [{'project_root': str(self.b)}])
        self.remove_worktree(self.c)
        self.imports(self.b, self.c, rebuild=True)
        self.assert_each_has_its_own('after rebuilds')


class WhatARecordDoesNotDecide(PathCase):
    def wrong_copy_in_c(self, client, kind):
        """No import saw B's turn, so C's took it; then B is on record as its owner."""
        self.begin(client, kind)
        self.turn(0)
        self.hand_over()
        self.imports(self.c)
        self.assertEqual(self.held(self.c), ([TEXT[0]], 1))
        turn_id = self.column('SELECT turn_id FROM turns', root=self.c)[0]
        self.catalog('DELETE FROM known_worktree_turns')
        self.catalog(
            'INSERT INTO known_worktree_turns(client, session_id, turn_id, workspace_path, project_root) '
            'VALUES(?,?,?,?,?)', client, self.sid(0), turn_id, str(self.path), str(self.b))

    def test_a_rebuild_removes_a_wrong_copy_while_its_transcript_can_be_read(self):
        self.wrong_copy_in_c('codex', 'cwd')
        self.imports(self.c, rebuild=True)
        self.assertEqual(self.held(self.c), ([], 0))
        self.imports(self.b)
        self.assertEqual(self.held(self.b), ([TEXT[0]], 1))

    def test_the_only_copy_stays_when_its_transcript_is_gone(self):
        self.wrong_copy_in_c('agy', 'file')
        self.drop_transcript()
        self.imports(self.c, rebuild=True)
        self.assertEqual(self.held(self.c), ([TEXT[0]], 1))

    def test_git_init_in_the_worktree_takes_the_turn(self):
        self.begin('codex', 'cwd')
        folder = self.path / 'folder'
        folder.mkdir()
        self.turn(0, cwd=folder)
        self.imports(self.b)
        agy._git(folder, 'init', '-q')
        self.imports(folder)
        self.assertEqual(self.held(folder), ([TEXT[0]], 1))
        self.imports(self.b, rebuild=True)
        self.assertEqual(self.held(self.b), ([], 0))

    def test_an_owner_that_no_longer_exists_leaves_the_turn_to_the_present_one(self):
        self.begin('codex', 'cwd')
        self.turn(0)
        self.imports(self.a)
        renamed = self.b.with_name('repo_b_renamed')
        self.b.rename(renamed)
        agy._git(renamed, 'worktree', 'repair', self.path)
        self.imports(renamed)
        self.assertEqual(self.held(renamed), ([TEXT[0]], 1))


class NestedRepositoryAndNoTranscript(PathCase):
    """`git init` in a folder of B, then B's rebuild when only its store still has the session."""

    def rebuild_without_transcript(self, folder):
        self.imports(self.b)
        self.mark(self.b)
        agy._git(folder, 'init', '-q')
        self.drop_transcript()
        self.imports(self.b, rebuild=True)
        self.assertEqual(self.held(self.b), ([TEXT[0]], 1))
        self.assert_marked(self.b, 'after the rebuild')

    def test_a_session_of_that_folder_that_wrote_elsewhere_in_b(self):
        self.begin('claude', 'cwd')
        folder = self.b / 'folder'
        folder.mkdir()
        self.turn(0, cwd=folder, target=self.b / 'main.py')
        self.rebuild_without_transcript(folder)

    def test_a_session_of_a_that_only_wrote_in_that_folder(self):
        self.begin('claude', 'file')
        folder = self.b / 'folder'
        folder.mkdir()
        self.turn(0, cwd=self.a, target=folder / 'main.py')
        self.rebuild_without_transcript(folder)
