"""gh and glab answers become one MergeRequest; any failure is ForgeUnavailable."""
import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from tests.task.support import TaskTestCase

import _forge
import _task
from _forge import ForgeUnavailable, MergeRequest, client

GH = {'number': 7, 'state': 'MERGED', 'headRefOid': 'a' * 40, 'url': 'https://github.com/a/b/pull/7',
      'baseRefName': 'main'}
GLAB = {'iid': 7, 'state': 'merged', 'sha': 'a' * 40, 'target_branch': 'main',
        'web_url': 'https://gitlab.example.com/a/b/-/merge_requests/7'}


class ClientTest(unittest.TestCase):
    def test_client_by_host(self):
        for url, expected in {
                'https://github.com/a/b.git': 'gh', 'git@github.com:a/b.git': 'gh',
                'ssh://git@gitlab.example.com:2222/a/b.git': 'glab', 'git@gitlab.example.com:a/b.git': 'glab',
                'https://user@gitlab.com/a/b': 'glab', 'git@example.org:github/b.git': None,
                'https://example.org/gitlab/b': None, '/srv/github/b.git': None}.items():
            with self.subTest(url=url):
                self.assertEqual(client(url), expected)

    def test_run_reports_every_failure_as_unavailable(self):
        completed = subprocess.CompletedProcess(['gh'], 1, '', 'not logged in')
        for effect in ({'return_value': completed}, {'side_effect': FileNotFoundError('gh')},
                       {'side_effect': subprocess.TimeoutExpired('gh', 30)}):
            with self.subTest(effect=effect), patch('_forge.subprocess.run', **effect):
                with self.assertRaises(ForgeUnavailable):
                    _forge.run(['gh', 'pr', 'list'], os.getcwd())


class RequestsTest(TaskTestCase):
    def use(self, url):
        self.repo.git('remote', 'set-url', 'origin', url)

    def test_github_requests(self):
        self.use('https://github.com/a/b.git')
        with patch('_forge.run', return_value=json.dumps([GH])) as run:
            found = _forge.requests_for(self.repo.root, 'wiki/x')
        self.assertEqual(found, [MergeRequest(7, 'merged', 'a' * 40, 'main', GH['url'])])
        self.assertEqual(run.call_args.args[0][:6], ['gh', 'pr', 'list', '--head', 'wiki/x', '--state'])

    def test_gitlab_requests(self):
        self.use('git@gitlab.example.com:a/b.git')
        with patch('_forge.run', return_value=json.dumps([GLAB])) as run:
            found = _forge.requests_for(self.repo.root, 'wiki/x')
        self.assertEqual(found, [MergeRequest(7, 'merged', 'a' * 40, 'main', GLAB['web_url'])])
        self.assertIn('--all', run.call_args.args[0])

    def test_forge_setting_covers_hosts_without_known_name(self):
        self.use('git@git.example.org:group/sub/b.git')
        for forge, name, answer in (('gitlab', 'glab', GLAB), ('github', 'gh', GH)):
            with self.subTest(forge=forge), patch('_forge.run', return_value=json.dumps([answer])) as run:
                self.assertEqual(_forge.requests_for(self.repo.root, 'wiki/x', forge)[0].number, 7)
                self.assertEqual(run.call_args.args[0][0], name)
        with patch('_forge.run', return_value=json.dumps(GLAB)):
            self.assertEqual(_forge.request(self.repo.root, 7, 'gitlab').number, 7)
        with self.assertRaisesRegex(ForgeUnavailable, 'forge'):
            _forge.requests_for(self.repo.root, 'wiki/x')

    def test_commands_pass_forge_setting(self):
        self.use(str(self.repo.remote))
        self.repo.write_config({'schema_version': 1, 'forge': 'gitlab'})
        self.assertEqual(self.repo.run('create', 'one').returncode, 0)
        with patch('_forge.run', return_value=json.dumps([GLAB])) as run, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            config = _task.load_config(self.repo.root)
            rows = _task.worktrees(self.repo.root, config)
            _task.add_requests(self.repo.root, config, rows)
        self.assertEqual(rows[0]['mr']['number'], 7)
        self.assertEqual(run.call_args.args[0][0], 'glab')

    def test_single_request_and_open_states(self):
        self.use('git@gitlab.example.com:a/b.git')
        for state, expected in {'opened': 'open', 'locked': 'open', 'closed': 'closed'}.items():
            with self.subTest(state=state), patch('_forge.run', return_value=json.dumps({**GLAB, 'state': state})):
                self.assertEqual(_forge.request(self.repo.root, 7).state, expected)
        self.use('https://github.com/a/b.git')
        with patch('_forge.run', return_value=json.dumps({**GH, 'state': 'OPEN'})):
            self.assertEqual(_forge.request(self.repo.root, 7).state, 'open')

    def test_unexpected_answer_is_unavailable(self):
        self.use('https://github.com/a/b.git')
        for answer in ('oops', '{}', '[{}]', '[1]', json.dumps([{**GH, 'state': 'NEW'}])):
            with self.subTest(answer=answer), patch('_forge.run', return_value=answer):
                with self.assertRaises(ForgeUnavailable):
                    _forge.requests_for(self.repo.root, 'wiki/x')

    def test_unknown_hosting_is_unavailable(self):
        with self.assertRaises(ForgeUnavailable):
            _forge.requests_for(self.repo.root, 'wiki/x')

    def listing(self, **effect):
        previous = os.getcwd()
        os.chdir(self.repo.root)
        self.addCleanup(os.chdir, previous)
        out, err = io.StringIO(), io.StringIO()
        with patch('_forge.requests_for', **effect), redirect_stdout(out), redirect_stderr(err):
            code = _task.main(['list', '--json'])
        os.chdir(previous)
        return code, json.loads(out.getvalue()), err.getvalue()

    def test_list_shows_latest_request(self):
        self.repo.run('create', 'one')
        old = MergeRequest(3, 'closed', 'b' * 40, 'main', 'u3')
        new = MergeRequest(9, 'open', 'a' * 40, 'main', 'u9')
        code, rows, _ = self.listing(return_value=[new, old])
        self.assertEqual(code, 0)
        self.assertEqual((rows[0]['mr']['number'], rows[0]['mr']['state']), (9, 'open'))

    def test_list_works_without_forge(self):
        self.repo.run('create', 'one')
        self.repo.run('create', 'two')
        code, rows, errors = self.listing(side_effect=ForgeUnavailable('нет входа'))
        self.assertEqual(code, 0)
        self.assertEqual([row['mr'] for row in rows], [None, None])
        self.assertEqual(errors.count('нет входа'), 1)
