"""wiki-maintainer.json: source, defaults and strict validation."""
import json
import subprocess
import sys

from tests.task.support import BIN, TaskTestCase

from _task_config import default_branch, load_config, primary_root


class TaskConfigTest(TaskTestCase):
    def test_defaults_without_file(self):
        config = load_config(self.repo.root)
        self.assertFalse(config.configured)
        self.assertEqual((config.base_branch, config.worktree_dir, config.branch_prefix),
                         ('main', '.worktree', 'wiki/'))
        self.assertEqual((config.merge, config.merge_method, config.ci), ('ask', None, 'none'))
        self.assertEqual(config.checks, (('bin/wiki/lint', '--dry-run'),))
        self.assertIsNone(config.changelog)
        self.assertEqual(config.after_merge, ())

    def test_file_values_replace_defaults(self):
        self.repo.write_config({
            'schema_version': 1, 'base_branch': 'dev', 'worktree_dir': 'work/trees',
            'branch_prefix': 'codex/', 'merge': 'auto', 'merge_method': 'squash', 'ci': 'required',
            'checks': [['make', 'test']], 'changelog': None, 'after_merge': [['bin/notify', '{mr}']]})
        config = load_config(self.repo.root)
        self.assertTrue(config.configured)
        self.assertEqual((config.base_branch, config.worktree_dir, config.branch_prefix),
                         ('dev', 'work/trees', 'codex/'))
        self.assertEqual((config.merge, config.merge_method, config.ci), ('auto', 'squash', 'required'))
        self.assertEqual(config.checks, (('make', 'test'),))
        self.assertEqual(config.after_merge, (('bin/notify', '{mr}'),))

    def test_task_branch_cannot_change_settings(self):
        self.repo.write_config({'schema_version': 1, 'merge': 'ask'})
        self.repo.git('switch', '--quiet', '-c', 'wiki/x')
        (self.repo.root / 'wiki-maintainer.json').write_text('{"schema_version": 1, "merge": "auto"}')
        self.assertEqual(load_config(self.repo.root).merge, 'ask')

    def test_settings_come_from_fresh_remote(self):
        other = self.repo.folder / 'other'
        self.repo.git('clone', '--quiet', str(self.repo.remote), str(other))
        self.repo.commit({'wiki-maintainer.json': '{"schema_version": 1, "merge": "auto"}'}, cwd=other)
        self.repo.git('push', '--quiet', cwd=other)
        self.assertEqual(load_config(self.repo.root).merge, 'auto')

    def test_default_branch_without_origin_head(self):
        self.repo.git('symbolic-ref', '-d', 'refs/remotes/origin/HEAD')
        self.assertEqual(default_branch(self.repo.root), 'main')

    def test_offline_uses_local_copy_with_warning(self):
        self.repo.write_config({'schema_version': 1, 'merge': 'auto'})
        self.repo.remote.rename(self.repo.folder / 'gone.git')
        result = self.repo.run('config', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['merge'], 'auto')
        self.assertIn('не обновлены', result.stderr)

    def test_invalid_settings_exit_2(self):
        for bad in ({'schema_version': 2}, {}, [], {'schema_version': 1, 'merg': 'auto'},
                    {'schema_version': 1, 'merge': 'yes'}, {'schema_version': 1, 'merge_method': 'ff'},
                    {'schema_version': 1, 'ci': True}, {'schema_version': 1, 'checks': ['lint']},
                    {'schema_version': 1, 'checks': [[]]}, {'schema_version': 1, 'base_branch': '-x'},
                    {'schema_version': 1, 'branch_prefix': ''}, {'schema_version': 1, 'changelog': 1},
                    {'schema_version': 1, 'worktree_dir': '../x'}, {'schema_version': 1, 'worktree_dir': '/x'},
                    {'schema_version': 1, 'worktree_dir': '.'}, {'schema_version': 1, 'worktree_dir': '.git/x'}):
            with self.subTest(bad=bad):
                self.repo.write_config(bad)
                result = self.repo.run('config')
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn('wiki-maintainer.json', result.stderr)

    def test_ci_required_when_configured_on_hosting(self):
        for name in ('.gitlab-ci.yml', '.github/workflows/tests.yml'):
            with self.subTest(name=name):
                self.repo.publish({name: 'x: 1\n'})
                self.assertEqual(load_config(self.repo.root).ci, 'required')
                self.repo.git('rm', '--quiet', name)
                self.repo.git('commit', '--quiet', '-m', 'drop')
                self.repo.git('push', '--quiet')

    def test_default_checks_follow_corpus(self):
        self.repo.publish({'raw/README.md': '# Raw\n', 'index.md': '---\nokf_version: "0.3"\n---\n# Wiki\n'})
        self.assertEqual(load_config(self.repo.root).checks,
                         (('bin/wiki/lint', '--dry-run'), ('bin/wiki/raw-lint',), ('bin/wiki/okf-lint',)))

    def test_changelog_only_when_present(self):
        self.repo.publish({'CHANGELOG.md': '# Changelog\n'})
        self.assertEqual(load_config(self.repo.root).changelog, 'CHANGELOG.md')

    def test_primary_root_from_linked_worktree(self):
        linked = self.repo.folder / 'linked'
        self.repo.git('worktree', 'add', '--quiet', '--detach', str(linked))
        self.assertEqual(primary_root(linked), self.repo.root)

    def test_without_git_or_remote_exit_1(self):
        plain = self.repo.folder / 'plain'
        plain.mkdir()
        self.assertEqual(self.repo.run('config', cwd=plain).returncode, 1)
        self.repo.git('remote', 'remove', 'origin')
        result = self.repo.run('config')
        self.assertEqual(result.returncode, 1)
        self.assertIn('поставка недоступна', result.stderr)

    def test_bad_arguments_exit_2(self):
        result = subprocess.run([sys.executable, str(BIN / 'task'), 'merge'], capture_output=True, text=True,
                                encoding='utf-8')
        self.assertEqual(result.returncode, 2)
