"""check and after-merge run project commands without a shell and in the right checkout."""
import io
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from tests.task.support import TaskTestCase

import _task
from _forge import ForgeUnavailable, MergeRequest

RECORD = '''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["RECORD"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps([sys.argv[1:], os.path.realpath(os.getcwd())]) + "\\n")
raise SystemExit(int(os.environ.get("RECORD_CODE", "0")))
'''


class CommandsTest(TaskTestCase):
    def setUp(self):
        super().setUp()
        self.record = self.repo.folder / 'record.jsonl'
        environment = patch.dict(os.environ, {'RECORD': str(self.record)})
        environment.start()
        self.addCleanup(environment.stop)
        # No executable bit: the interpreter must be chosen by the shebang.
        self.repo.publish({'bin/record': RECORD})

    def configure(self, **fields):
        self.repo.write_config({'schema_version': 1, **fields})

    def calls(self):
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text(encoding='utf-8').splitlines()]

    def task(self):
        self.assertEqual(self.repo.run('create', 'one').returncode, 0)
        return self.repo.root / '.worktree/one'

    def test_check_runs_in_current_worktree_with_literal_arguments(self):
        self.configure(checks=[['bin/record', '$(touch pwned)', 'a b']])
        path = self.task()
        result = self.repo.run('check', cwd=path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [[['$(touch pwned)', 'a b'], str(path)]])
        self.assertFalse((path / 'pwned').exists())

    def test_check_works_from_subfolder(self):
        self.configure(checks=[['bin/record']])
        path = self.task()
        self.assertEqual(self.repo.run('check', cwd=path / 'knowledge').returncode, 0)
        self.assertEqual(self.calls(), [[[], str(path)]])

    def test_check_ignores_commands_of_task_branch(self):
        self.configure(checks=[['bin/record', 'base']])
        path = self.task()
        self.repo.commit({'wiki-maintainer.json': '{"schema_version": 1, "checks": []}'}, cwd=path)
        self.assertEqual(self.repo.run('check', cwd=path).returncode, 0)
        self.assertEqual([call[0] for call in self.calls()], [['base']])

    def test_check_stops_at_first_failure(self):
        self.configure(checks=[['bin/record', 'first'], ['bin/record', 'second']])
        path = self.task()
        result = self.repo.run('check', cwd=path, env={'RECORD_CODE': '3'})
        self.assertEqual(result.returncode, 1)
        self.assertIn('bin/record first', result.stderr)
        self.assertEqual([call[0] for call in self.calls()], [['first']])

    def test_check_names_missing_program(self):
        self.configure(checks=[['no-such-program-91']])
        result = self.repo.run('check', cwd=self.task())
        self.assertEqual(result.returncode, 1)
        self.assertIn('no-such-program-91', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_check_finds_whitespace_errors_committed_and_not(self):
        self.configure(checks=[])
        path = self.task()
        (path / 'knowledge/index.md').write_text('# Знания \n', encoding='utf-8')
        self.assertEqual(self.repo.run('check', cwd=path).returncode, 1)
        self.repo.commit({'knowledge/index.md': '# Знания \n'}, cwd=path)
        self.assertEqual(self.repo.run('check', cwd=path).returncode, 1)
        self.repo.commit({'knowledge/index.md': '# Знания\n'}, cwd=path)
        self.assertEqual(self.repo.run('check', cwd=path).returncode, 0)

    def after_merge(self, answer, cwd=None):
        previous = os.getcwd()
        os.chdir(cwd or self.repo.root)
        self.addCleanup(os.chdir, previous)
        effect = {'side_effect': answer} if isinstance(answer, Exception) else {'return_value': answer}
        out, err = io.StringIO(), io.StringIO()
        with patch('_forge.request', **effect), redirect_stdout(out), redirect_stderr(err):
            code = _task.main(['after-merge', '7'])
        os.chdir(previous)
        return code, out.getvalue(), err.getvalue()

    def request(self, state='merged', base='main'):
        return MergeRequest(7, state, 'a' * 40, base, 'https://example.com/7')

    def test_after_merge_runs_in_primary_checkout(self):
        self.configure(after_merge=[['bin/record', '--mr={mr}']])
        path = self.task()
        code, _, errors = self.after_merge(self.request(), cwd=path)
        self.assertEqual(code, 0, errors)
        self.assertEqual(self.calls(), [[['--mr=7'], str(self.repo.root)]])

    def test_after_merge_refuses_unconfirmed_merge(self):
        self.configure(after_merge=[['bin/record']])
        for answer in (self.request('open'), self.request('closed'), self.request(base='dev'),
                       ForgeUnavailable('нет входа')):
            with self.subTest(answer=answer):
                self.assertEqual(self.after_merge(answer)[0], 1)
        self.assertEqual(self.calls(), [])

    def test_after_merge_refuses_outdated_primary_checkout(self):
        self.configure(after_merge=[['bin/record']])
        self.repo.advance_remote('new.md')
        code, _, errors = self.after_merge(self.request())
        self.assertEqual(code, 1)
        self.assertIn('основной checkout', errors)
        self.assertEqual(self.calls(), [])

    def test_after_merge_reports_failed_command(self):
        self.configure(after_merge=[['bin/record', 'x']])
        with patch.dict(os.environ, {'RECORD_CODE': '1'}):
            self.assertEqual(self.after_merge(self.request())[0], 1)

    def test_after_merge_without_commands(self):
        code, output, _ = self.after_merge(ForgeUnavailable('нет входа'))
        self.assertEqual(code, 0)
        self.assertIn('нет команд', output.lower())

    def test_python_scripts_use_current_interpreter(self):
        self.assertEqual(_task.resolve_command(('bin/record', 'x'), self.repo.root),
                         [sys.executable, str(self.repo.root / 'bin/record'), 'x'])

    def test_programs_are_found_with_their_extension(self):
        # Without this, Windows cannot start npm.cmd by the name npm.
        with patch('_task.shutil.which', return_value='C:/node/npm.cmd'):
            self.assertEqual(_task.resolve_command(('npm', 'test'), self.repo.root), ['C:/node/npm.cmd', 'test'])
        with patch('_task.shutil.which', return_value=None):
            self.assertEqual(_task.resolve_command(('npm', 'test'), self.repo.root), ['npm', 'test'])
