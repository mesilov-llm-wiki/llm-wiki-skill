"""create and list: worktrees from the fresh remote base, local-only excludes."""
import json

from tests.task.support import TaskTestCase


class TaskWorktreeTest(TaskTestCase):
    def test_create_from_fresh_remote_without_upstream(self):
        tip = self.repo.advance_remote('new.md')
        result = self.repo.run('create', 'fix-page')
        self.assertEqual(result.returncode, 0, result.stderr)
        path = self.repo.root / '.worktree/fix-page'
        self.assertIn(str(path), result.stdout)
        self.assertEqual(self.repo.git('rev-parse', 'HEAD', cwd=path), tip)
        self.assertEqual(self.repo.git('config', 'branch.wiki/fix-page.wikitaskstart'), tip)
        self.assertEqual(self.repo.git('config', '--get', 'branch.wiki/fix-page.merge', check=False), '')

    def test_create_uses_project_settings(self):
        self.repo.git('push', '--quiet', 'origin', 'main:dev')
        self.repo.write_config({'schema_version': 1, 'base_branch': 'dev', 'branch_prefix': 'codex/',
                                'worktree_dir': 'work/trees'})
        self.assertEqual(self.repo.run('create', 'one').returncode, 0)
        path = self.repo.root / 'work/trees/one'
        self.assertEqual(self.repo.git('branch', '--show-current', cwd=path), 'codex/one')
        self.assertEqual(self.repo.git('rev-parse', 'HEAD', cwd=path), self.repo.git('rev-parse', 'origin/dev'))

    def test_create_excludes_locally(self):
        self.repo.run('create', 'one')
        exclude = self.repo.root / '.git/info/exclude'
        text = exclude.read_text()
        self.assertIn('/.worktree/\n', text)
        self.assertIn('/.wiki-kit-backups/\n', text)
        self.assertEqual(self.repo.git('status', '--porcelain'), '')
        self.repo.run('create', 'two')
        self.assertEqual(exclude.read_text(), text)

    def test_create_keeps_project_ignore_rules(self):
        self.repo.publish({'.gitignore': '.worktree/\n.wiki-kit-backups/\n'})
        exclude = self.repo.root / '.git/info/exclude'
        before = exclude.read_text() if exclude.exists() else ''
        self.assertEqual(self.repo.run('create', 'one').returncode, 0)
        self.assertEqual(exclude.read_text() if exclude.exists() else '', before)

    def test_create_from_task_worktree_uses_primary_root(self):
        self.repo.run('create', 'one')
        result = self.repo.run('create', 'two', cwd=self.repo.root / '.worktree/one')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.repo.root / '.worktree/two').is_dir())

    def test_create_refuses_bad_slug(self):
        for slug in ('Bad_Slug', '../x', 'a--b', 'правка'):
            with self.subTest(slug=slug):
                self.assertEqual(self.repo.run('create', slug).returncode, 2)

    def test_create_refuses_existing_branch_and_folder(self):
        self.repo.git('branch', 'wiki/one')
        head = self.repo.git('rev-parse', 'wiki/one')
        self.assertEqual(self.repo.run('create', 'one').returncode, 1)
        self.assertEqual(self.repo.git('rev-parse', 'wiki/one'), head)
        folder = self.repo.root / '.worktree/two'
        folder.mkdir(parents=True)
        (folder / 'note.txt').write_text('mine')
        self.assertEqual(self.repo.run('create', 'two').returncode, 1)
        self.assertEqual((folder / 'note.txt').read_text(), 'mine')
        self.assertEqual(self.repo.git('branch', '--list', 'wiki/two'), '')

    def test_create_stops_when_remote_is_unavailable(self):
        self.repo.remote.rename(self.repo.folder / 'gone.git')
        self.assertEqual(self.repo.run('create', 'one').returncode, 1)
        self.assertFalse((self.repo.root / '.worktree/one').exists())

    def test_list_reports_state(self):
        self.repo.run('create', 'one')
        path = self.repo.root / '.worktree/one'
        self.repo.commit({'page.md': 'x\n'}, cwd=path)
        (path / 'draft.md').write_text('draft')
        result = self.repo.run('list', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['slug'], rows[0]['branch'], rows[0]['dirty'], rows[0]['ahead']),
                         ('one', 'wiki/one', True, 1))
        self.assertIn('wiki/one', self.repo.run('list').stdout)

    def test_list_survives_deleted_folder_and_detached_head(self):
        self.repo.run('create', 'gone')
        self.repo.run('create', 'loose')
        (self.repo.root / '.worktree/gone').rename(self.repo.folder / 'moved')
        self.repo.git('switch', '--quiet', '--detach', cwd=self.repo.root / '.worktree/loose')
        result = self.repo.run('list', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({row['slug']: row['branch'] for row in json.loads(result.stdout)},
                         {'gone': 'wiki/gone', 'loose': None})

    def test_output_does_not_depend_on_console_encoding(self):
        result = self.repo.run('list', env={'PYTHONUTF8': '0', 'PYTHONIOENCODING': 'cp1252'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('нет', result.stdout)
