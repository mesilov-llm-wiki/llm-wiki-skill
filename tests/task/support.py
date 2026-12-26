"""Temporary Git projects with a local bare remote for bin/wiki/task tests."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / 'bin/wiki'
if str(BIN) not in sys.path:
    sys.path.insert(0, str(BIN))

ISOLATED = {
    'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0',
    'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.com',
    'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.com',
    'PYTHONUTF8': '1',
}


class TaskRepo:
    def __init__(self, folder: Path):
        self.folder = folder.resolve()
        self.remote = self.folder / 'remote.git'
        self.root = self.folder / 'project'
        self.git('init', '--quiet', '--bare', '-b', 'main', str(self.remote), cwd=self.folder)
        self.git('clone', '--quiet', str(self.remote), str(self.root), cwd=self.folder)
        self.git('config', 'core.autocrlf', 'false')
        self.git('switch', '--quiet', '-c', 'main')
        self.commit({'knowledge/index.md': '# Знания\n'})
        self.git('push', '--quiet', '-u', 'origin', 'main')
        self.git('remote', 'set-head', 'origin', 'main')

    def git(self, *args, cwd=None, check=True) -> str:
        result = subprocess.run(['git', *args], cwd=cwd or self.root, capture_output=True,
                                text=True, encoding='utf-8')
        if check and result.returncode:
            raise AssertionError(f'git {args}: {result.stderr}')
        return result.stdout.strip()

    def commit(self, files: dict, cwd=None, message='change') -> str:
        cwd = cwd or self.root
        for name, content in files.items():
            path = cwd / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8', newline='\n')
        self.git('add', '--', *files, cwd=cwd)
        self.git('commit', '--quiet', '-m', message, cwd=cwd)
        return self.git('rev-parse', 'HEAD', cwd=cwd)

    def publish(self, files: dict) -> str:
        """Commit to main in the primary checkout and push."""
        head = self.commit(files)
        self.git('push', '--quiet', 'origin', 'main')
        return head

    def advance_remote(self, name: str) -> str:
        """Push a commit to main from another clone; the project does not know it yet."""
        other = self.folder / 'other'
        if not other.exists():
            self.git('clone', '--quiet', str(self.remote), str(other), cwd=self.folder)
        self.git('pull', '--quiet', cwd=other)
        head = self.commit({name: name + '\n'}, cwd=other)
        self.git('push', '--quiet', cwd=other)
        return head

    def write_config(self, data: dict) -> str:
        return self.publish({'wiki-maintainer.json': json.dumps(data)})

    def run(self, *args, cwd=None, env=None):
        return subprocess.run([sys.executable, str(BIN / 'task'), *args], cwd=cwd or self.root,
                              env={**os.environ, **(env or {})},
                              capture_output=True, text=True, encoding='utf-8')


class TaskTestCase(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, ISOLATED)
        environment.start()
        self.addCleanup(environment.stop)
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.repo = TaskRepo(Path(temp.name))
