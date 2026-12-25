"""finish removes only clean worktrees whose work is confirmed as merged."""
import io
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from tests.task.support import TaskTestCase

import _task
from _forge import ForgeUnavailable, MergeRequest
from _task_config import TaskError, load_config


class FinishTest(TaskTestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.repo.run('create', 'one').returncode, 0)
        self.path = self.repo.root / '.worktree/one'

    def merged(self, head=None, state='merged', base='main'):
        head = head or self.repo.git('rev-parse', 'wiki/one')
        return [MergeRequest(7, state, head, base, 'https://example.com/7')]

    def finish(self, answer, *, slug='one', empty=False, cwd=None):
        effect = {'side_effect': answer} if isinstance(answer, Exception) else {'return_value': answer}
        with patch('_forge.requests_for', **effect), redirect_stdout(io.StringIO()):
            _task.finish(self.repo.root, load_config(self.repo.root), slug, empty=empty, cwd=cwd or self.repo.root)

    def assert_refused(self, answer, text, **options):
        with self.assertRaises(TaskError) as caught:
            self.finish(answer, **options)
        self.assertEqual(caught.exception.code, 1)
        self.assertIn(text, str(caught.exception))
        self.assertTrue(self.path.is_dir())
        self.assertNotEqual(self.repo.git('branch', '--list', 'wiki/one'), '')

    def assert_removed(self, answer, **options):
        before = (self.repo.git('rev-parse', 'HEAD'), self.repo.git('status', '--porcelain'))
        self.finish(answer, **options)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.repo.git('branch', '--list', 'wiki/one'), '')
        self.assertEqual((self.repo.git('rev-parse', 'HEAD'), self.repo.git('status', '--porcelain')), before)

    def work(self):
        return self.repo.commit({'page.md': 'text\n'}, cwd=self.path)

    def merge(self):
        """Merge commit on the remote base, as a hosting would do."""
        self.repo.git('push', '--quiet', 'origin', 'wiki/one')
        other = self.repo.folder / 'other'
        self.repo.git('clone', '--quiet', str(self.repo.remote), str(other), cwd=self.repo.folder)
        self.repo.git('merge', '--quiet', '--no-ff', '-m', 'merge', 'origin/wiki/one', cwd=other)
        self.repo.git('push', '--quiet', cwd=other)

    def test_refuses_unknown_worktree(self):
        self.assert_refused([], 'не найден', slug='two')

    def test_refuses_foreign_prefix(self):
        self.repo.git('branch', '-m', 'wiki/one', 'feature/one')
        with self.assertRaises(TaskError):
            self.finish([])
        self.assertTrue(self.path.is_dir())
        self.assertNotEqual(self.repo.git('branch', '--list', 'feature/one'), '')

    def test_refuses_detached_head(self):
        self.work()
        self.repo.git('switch', '--quiet', '--detach', cwd=self.path)
        self.assert_refused(self.merged(), 'detached')

    def test_refuses_from_inside(self):
        self.work()
        self.assert_refused(self.merged(), 'внутри', cwd=self.path / 'knowledge')

    def test_refuses_dirty(self):
        self.work()
        (self.path / 'draft.md').write_text('draft')
        self.assert_refused(self.merged(), 'незакоммиченные')

    def test_refuses_ignored_env_file(self):
        self.repo.commit({'.gitignore': '.env.local\n__pycache__/\nbuild/\n'}, cwd=self.path)
        (self.path / '.env.local').write_text('TOKEN=x')
        (self.path / 'build').mkdir()
        (self.path / 'build/result.txt').write_text('x')
        self.assert_refused(self.merged(), '.env.local')
        self.assert_refused(self.merged(), 'build/')

    def test_ignored_caches_do_not_block(self):
        self.repo.commit({'.gitignore': '__pycache__/\n*.pyc\n.DS_Store\n'}, cwd=self.path)
        for name in ('bin/__pycache__/a.pyc', 'b.pyc', '.DS_Store', '.wiki-kit-backups/x/README.md'):
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('x')
        self.assert_removed(self.merged())

    def test_refuses_fresh_branch_without_empty(self):
        self.assert_refused([], '--empty')
        self.assert_removed([], empty=True)

    def test_removes_after_merge_commit(self):
        self.work()
        self.merge()
        self.assert_removed(self.merged())

    def test_removes_after_squash_with_same_head(self):
        self.work()
        self.assert_removed(self.merged())

    def test_refuses_squash_with_other_head(self):
        first = self.work()
        self.repo.commit({'later.md': 'not merged\n'}, cwd=self.path)
        self.assert_refused(self.merged(head=first), 'не подтверждено')

    def test_refusal_names_merged_request_with_other_head(self):
        head = self.work()
        self.assert_refused(self.merged(head='b' * 40), 'MR 7 слит с head ' + 'b' * 12)
        self.assert_refused(self.merged(head='b' * 40), head[:12])

    def test_refuses_unmerged_states_and_other_base(self):
        self.work()
        self.assert_refused([], 'не подтверждено')
        self.assert_refused(self.merged(state='open'), 'не подтверждено')
        self.assert_refused(self.merged(state='closed'), 'не подтверждено')
        self.assert_refused(self.merged(base='dev'), 'не подтверждено')
        self.assert_refused([], 'не подтверждено', empty=True)

    def test_refuses_branch_only_synced_with_base(self):
        self.repo.advance_remote('new.md')
        self.repo.git('fetch', '--quiet', cwd=self.path)
        self.repo.git('merge', '--quiet', '--ff-only', 'origin/main', cwd=self.path)
        self.assert_refused([], '--empty')
        self.assert_refused(ForgeUnavailable('нет входа'), '--empty')
        self.assert_removed([], empty=True)

    def test_forge_unavailable_accepts_only_ancestor(self):
        self.work()
        self.assert_refused(ForgeUnavailable('нет входа'), 'нет входа')
        self.merge()
        self.assert_removed(ForgeUnavailable('нет входа'))

    def test_unrecorded_start_needs_forge(self):
        self.work()
        self.repo.git('config', '--unset', 'branch.wiki/one.wikitaskstart')
        self.merge()
        self.assert_refused(ForgeUnavailable('нет входа'), 'нет входа')
        self.assert_removed(self.merged())

    def test_refuses_when_base_is_not_fresh(self):
        self.work()
        config = load_config(self.repo.root)
        self.repo.remote.rename(self.repo.folder / 'gone.git')
        with patch('_forge.requests_for', return_value=self.merged()), self.assertRaises(TaskError):
            _task.finish(self.repo.root, config, 'one', empty=False, cwd=self.repo.root)
        self.assertTrue(self.path.is_dir())

    def test_refuses_locked_worktree(self):
        self.work()
        self.repo.git('worktree', 'lock', str(self.path))
        self.assert_refused(self.merged(), 'lock')

    def test_untracked_files_block_despite_user_git_settings(self):
        self.work()
        self.repo.git('config', 'status.showUntrackedFiles', 'no')
        (self.path / 'draft.md').write_text('draft')
        self.assert_refused(self.merged(), 'незакоммиченные')

    def test_removes_record_of_deleted_folder(self):
        self.work()
        self.path.rename(self.repo.folder / 'moved')
        self.finish(self.merged())
        self.assertEqual(self.repo.git('branch', '--list', 'wiki/one'), '')
        self.assertNotIn('.worktree/one', self.repo.git('worktree', 'list'))

    def test_several_slugs_continue_after_refusal(self):
        self.work()
        self.repo.run('create', 'two')
        previous = os.getcwd()
        os.chdir(self.repo.root)
        self.addCleanup(os.chdir, previous)
        errors = io.StringIO()
        with patch('_forge.requests_for', return_value=[]), redirect_stdout(io.StringIO()), redirect_stderr(errors):
            code = _task.main(['finish', 'one', 'two', '--empty'])
        os.chdir(previous)
        self.assertEqual(code, 1)
        self.assertIn('one', errors.getvalue())
        self.assertTrue(self.path.is_dir())
        self.assertFalse((self.repo.root / '.worktree/two').exists())
