"""Settings of wiki-maintainer: read from the remote default branch, never from a task branch."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from _frontmatter import scan_scalar

CONFIG = 'wiki-maintainer.json'
REMOTE = 'origin'
CHOICES = {
    'merge': ('ask', 'auto'),
    'merge_method': ('merge', 'squash', 'rebase'),
    'ci': ('required', 'none'),
    'forge': ('github', 'gitlab'),
}
REF_RE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9._/-]*')


class TaskError(Exception):
    """A refusal reported without a traceback; code is the exit code."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Config:
    base_branch: str
    worktree_dir: str = '.worktree'
    branch_prefix: str = 'wiki/'
    merge: str = 'ask'
    merge_method: str | None = None
    ci: str = 'none'
    checks: tuple[tuple[str, ...], ...] = (('bin/wiki/lint', '--dry-run'),)
    changelog: str | None = None
    after_merge: tuple[tuple[str, ...], ...] = ()
    forge: str | None = None
    configured: bool = False


def git(*args: str, cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True,
                                encoding='utf-8', errors='replace',
                                env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    except FileNotFoundError as error:
        raise TaskError('поставка недоступна: git не найден в PATH') from error
    if check and result.returncode:
        raise TaskError(f'git {args[0]}: {(result.stderr or result.stdout).strip()}')
    return result


def primary_root(cwd: Path) -> Path:
    """Root of the primary checkout, also when called from a linked worktree."""
    result = git('worktree', 'list', '--porcelain', cwd=cwd, check=False)
    if result.returncode:
        raise TaskError('поставка недоступна: каталог не под Git')
    return Path(result.stdout.splitlines()[0].removeprefix('worktree ')).resolve()


def default_branch(root: Path) -> str:
    if git('remote', 'get-url', REMOTE, cwd=root, check=False).returncode:
        raise TaskError(f'поставка недоступна: нет remote {REMOTE}')
    answer = git('ls-remote', '--symref', REMOTE, 'HEAD', cwd=root, check=False)
    match = re.search(r'^ref: refs/heads/(\S+)\tHEAD$', answer.stdout, re.M)
    if answer.returncode == 0 and match:
        return match[1]
    local = git('symbolic-ref', '--short', f'refs/remotes/{REMOTE}/HEAD', cwd=root, check=False)
    if local.returncode:
        raise TaskError(f'не удалось определить основную ветку {REMOTE}')
    return local.stdout.strip().removeprefix(f'{REMOTE}/')


def fetch(root: Path, branch: str) -> None:
    git('fetch', '--quiet', REMOTE, f'+refs/heads/{branch}:refs/remotes/{REMOTE}/{branch}', cwd=root)


def invalid(message: str) -> TaskError:
    return TaskError(f'{CONFIG}: {message}', 2)


def parse_commands(name: str, value: object) -> tuple[tuple[str, ...], ...]:
    if not isinstance(value, list) or not all(
            isinstance(command, list) and command and
            all(isinstance(part, str) and '\0' not in part for part in command) and command[0]
            for command in value):
        raise invalid(f'{name}: нужен список команд, каждая — непустой список строк')
    return tuple(tuple(command) for command in value)


def parse_config(data: object, defaults: Config) -> Config:
    if not isinstance(data, dict):
        raise invalid('нужен объект JSON')
    if type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise invalid('schema_version должен быть равен 1')
    values: dict = {'configured': True}
    for name, value in data.items():
        if name == 'schema_version':
            continue
        if name in CHOICES:
            if not isinstance(value, str) or value not in CHOICES[name]:
                raise invalid(f'{name}: допустимо {", ".join(CHOICES[name])}')
        elif name in ('base_branch', 'branch_prefix'):
            if not isinstance(value, str) or not REF_RE.fullmatch(value) or '..' in value or '//' in value:
                raise invalid(f'{name}: недопустимое имя ветки')
        elif name in ('worktree_dir', 'changelog'):
            if name == 'changelog' and value is None:
                pass
            elif not relative_path(value):
                raise invalid(f'{name}: нужен относительный путь внутри проекта')
        elif name in ('checks', 'after_merge'):
            value = parse_commands(name, value)
        else:
            raise invalid(f'неизвестное поле {name}')
        values[name] = value
    return replace(defaults, **values)


def relative_path(value: object) -> bool:
    if not isinstance(value, str) or not value or any(char in value for char in '\\:\0\n'):
        return False
    path = PurePosixPath(value)
    return (not path.is_absolute() and path.as_posix() == value and value != '.' and
            '..' not in path.parts and path.parts[0].lower() != '.git')


def load_config(root: Path) -> Config:
    branch = default_branch(root)
    try:
        fetch(root, branch)
    except TaskError as error:
        print(f'Предупреждение: сведения о {REMOTE}/{branch} не обновлены: {error}', file=sys.stderr)
    ref = f'refs/remotes/{REMOTE}/{branch}'
    names = set(git('ls-tree', '--name-only', ref, cwd=root).stdout.splitlines())

    def read(name: str) -> str:
        return git('show', f'{ref}:{name}', cwd=root).stdout

    workflows = git('ls-tree', '--name-only', ref, '.github/workflows/', cwd=root).stdout
    checks = [('bin/wiki/lint', '--dry-run')]
    if 'raw' in names:
        checks.append(('bin/wiki/raw-lint',))
    if 'index.md' in names and scan_scalar(read('index.md'), 'okf_version'):
        checks.append(('bin/wiki/okf-lint',))
    defaults = Config(
        base_branch=branch,
        ci='required' if '.gitlab-ci.yml' in names or re.search(r'\.ya?ml$', workflows, re.M) else 'none',
        checks=tuple(checks),
        changelog='CHANGELOG.md' if 'CHANGELOG.md' in names else None)
    if CONFIG not in names:
        return defaults
    try:
        data = json.loads(read(CONFIG))
    except ValueError as error:
        raise invalid(f'не JSON: {error}') from error
    return parse_config(data, defaults)
