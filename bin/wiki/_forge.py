"""Read merge request state through gh or glab; never writes to the hosting."""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from _task_config import REMOTE, git

GH_FIELDS = 'number,state,headRefOid,url,baseRefName'
STATES = {'open': 'open', 'opened': 'open', 'locked': 'open', 'merged': 'merged', 'closed': 'closed'}


class ForgeUnavailable(Exception):
    """The hosting gave no answer: this is never proof that something is or is not merged."""


@dataclass(frozen=True)
class MergeRequest:
    number: int
    state: str
    head: str
    base: str
    url: str


def client(remote_url: str) -> str | None:
    if '://' in remote_url:
        host = urlsplit(remote_url).hostname or ''
    else:
        match = re.match(r'(?:[^@/:]+@)?([^/:]+):', remote_url)
        host = match[1] if match else ''
    host = host.lower()
    return 'gh' if 'github' in host else 'glab' if 'gitlab' in host else None


def run(args: list[str], cwd: Path) -> str:
    environment = {**os.environ, 'GH_PROMPT_DISABLED': '1', 'GH_NO_UPDATE_NOTIFIER': '1',
                   'NO_PROMPT': '1', 'GLAB_CHECK_UPDATE': 'false', 'NO_COLOR': '1'}
    try:
        result = subprocess.run(args, cwd=cwd, env=environment, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, encoding='utf-8', errors='replace', timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ForgeUnavailable(f'{args[0]}: {error}') from error
    if result.returncode:
        raise ForgeUnavailable(f'{args[0]}: {(result.stderr or result.stdout).strip()}')
    return result.stdout


CLIENTS = {'github': 'gh', 'gitlab': 'glab'}


def tool(root: Path, forge: str | None) -> str:
    if forge:
        return CLIENTS[forge]
    url = git('remote', 'get-url', REMOTE, cwd=root).stdout.strip()
    name = client(url)
    if name is None:
        raise ForgeUnavailable('хостинг remote не распознан: поддерживаются GitHub и GitLab; '
                               'для своего сервера задайте forge в wiki-maintainer.json')
    return name


def answer(name: str, args: list[str], root: Path) -> object:
    try:
        return json.loads(run([name, *args], root))
    except ValueError as error:
        raise ForgeUnavailable(f'{name}: ответ не JSON') from error


def parse(name: str, data: object) -> MergeRequest:
    keys = (('number', 'state', 'headRefOid', 'baseRefName', 'url') if name == 'gh' else
            ('iid', 'state', 'sha', 'target_branch', 'web_url'))
    try:
        number, state, head, base, url = (data[key] for key in keys)
        return MergeRequest(int(number), STATES[state.lower()], str(head), str(base), str(url))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ForgeUnavailable(f'{name}: неожиданный ответ') from error


def requests_for(root: Path, branch: str, forge: str | None = None) -> list[MergeRequest]:
    name = tool(root, forge)
    args = (['pr', 'list', '--head', branch, '--state', 'all', '--json', GH_FIELDS] if name == 'gh' else
            ['mr', 'list', '--source-branch', branch, '--all', '--output', 'json'])
    data = answer(name, args, root)
    if not isinstance(data, list):
        raise ForgeUnavailable(f'{name}: неожиданный ответ')
    return [parse(name, item) for item in data]


def request(root: Path, number: int, forge: str | None = None) -> MergeRequest:
    name = tool(root, forge)
    args = (['pr', 'view', str(number), '--json', GH_FIELDS] if name == 'gh' else
            ['mr', 'view', str(number), '--output', 'json'])
    return parse(name, answer(name, args, root))
