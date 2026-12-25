"""Task worktrees: mechanics only. Commits, pushes and merges stay with the agent."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import _forge
from _task_config import REMOTE, Config, TaskError, fetch, git, load_config, primary_root

SLUG_RE = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
LOCAL_EXCLUDES = ('.wiki-kit-backups',)


def base_ref(config: Config) -> str:
    return f'refs/remotes/{REMOTE}/{config.base_branch}'


def start_key(branch: str) -> str:
    return f'branch.{branch}.wikitaskstart'


def exclude_locally(root: Path, folders: tuple[str, ...]) -> None:
    """Ignore service folders in this clone only; the project .gitignore stays untouched."""
    missing = [f'/{folder}/' for folder in folders
               if git('check-ignore', '--quiet', f'{folder}/x', cwd=root, check=False).returncode]
    if not missing:
        return
    path = root / git('rev-parse', '--git-path', 'info/exclude', cwd=root).stdout.strip()
    text = path.read_text(encoding='utf-8') if path.exists() else ''
    if text and not text.endswith('\n'):
        text += '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + '\n'.join(missing) + '\n', encoding='utf-8', newline='\n')


def create(root: Path, config: Config, slug: str) -> Path:
    if not SLUG_RE.fullmatch(slug):
        raise TaskError(f'имя задачи «{slug}»: нужны строчная латиница, цифры и дефисы, '
                        'например fix-page', 2)
    branch = config.branch_prefix + slug
    path = root / config.worktree_dir / slug
    if path.exists():
        raise TaskError(f'каталог уже существует: {path}')
    if git('show-ref', '--verify', '--quiet', f'refs/heads/{branch}', cwd=root, check=False).returncode == 0:
        raise TaskError(f'ветка {branch} уже существует')
    fetch(root, config.base_branch)
    exclude_locally(root, (config.worktree_dir, *LOCAL_EXCLUDES))
    start = git('rev-parse', base_ref(config), cwd=root).stdout.strip()
    # Without an upstream a bare `git push` cannot target the base branch.
    git('worktree', 'add', '--quiet', '--no-track', '-b', branch, str(path), start, cwd=root)
    git('config', start_key(branch), start, cwd=root)
    return path


def worktrees(root: Path, config: Config) -> list[dict]:
    """Registered worktrees directly inside worktree_dir."""
    folder = (root / config.worktree_dir).resolve()
    rows = []
    for block in git('worktree', 'list', '--porcelain', cwd=root).stdout.strip().split('\n\n'):
        fields = dict(line.partition(' ')[::2] for line in block.splitlines())
        path = Path(fields['worktree']).resolve()
        if path.parent != folder:
            continue
        branch = fields['branch'].removeprefix('refs/heads/') if 'branch' in fields else None
        head = fields.get('HEAD')
        start = git('config', '--get', start_key(branch), cwd=root, check=False).stdout.strip() if branch else ''
        ahead = git('rev-list', '--count', f'{base_ref(config)}..{head}', cwd=root, check=False).stdout.strip()
        rows.append({
            'slug': path.name, 'path': str(path), 'branch': branch, 'head': head, 'start': start or None,
            'dirty': bool(git('status', '--porcelain', '--untracked-files=normal', cwd=path).stdout) if path.is_dir() else None,
            'ahead': int(ahead) if ahead else None})
    return rows


def refresh_base(root: Path, config: Config) -> None:
    try:
        fetch(root, config.base_branch)
    except TaskError as error:
        print(f'Предупреждение: база не обновлена: {error}', file=sys.stderr)


def add_requests(root: Path, config: Config, rows: list[dict]) -> None:
    """Add the latest merge request of each branch; None when there is none or no answer."""
    def latest(row):
        found = _forge.requests_for(root, row['branch'], config.forge)
        return asdict(max(found, key=lambda item: item.number)) if found else None

    for row in rows:
        row['mr'] = None
    named = [row for row in rows if row['branch']]
    try:
        if named:
            # The first call shows whether the client works before asking about the rest.
            named[0]['mr'] = latest(named[0])
            with ThreadPoolExecutor(max_workers=8) as pool:
                for row, found in zip(named[1:], pool.map(latest, named[1:])):
                    row['mr'] = found
    except _forge.ForgeUnavailable as error:
        print(f'Предупреждение: состояние MR получено не полностью: {error}', file=sys.stderr)


def refuse_unsaved(path: Path) -> None:
    """`git worktree remove` silently deletes ignored files, so they are reported too."""
    ignored = []
    entries = git('status', '--porcelain', '--untracked-files=all', '--ignored=matching', '-z', cwd=path).stdout
    for entry in entries.split('\0'):
        if not entry:
            continue
        if not entry.startswith('!! '):
            raise TaskError('есть незакоммиченные правки или новые файлы')
        name = entry[3:]
        parts = name.rstrip('/').split('/')
        if not ('__pycache__' in parts or parts[0] in LOCAL_EXCLUDES or
                parts[-1] == '.DS_Store' or parts[-1].endswith('.pyc')):
            ignored.append(name)
    if ignored:
        raise TaskError('удаление сотрёт файлы, которые игнорирует Git: ' + ', '.join(ignored) +
                        '; перенесите или удалите их сами')


def confirm_merged(root: Path, config: Config, row: dict, empty: bool) -> str:
    """Why the branch may be deleted; TaskError when that is not proven."""
    head, ref = row['head'], base_ref(config)
    if head == row['start']:
        if empty:
            return 'в ветке нет своих коммитов'
        raise TaskError('в ветке нет своих коммитов, задача могла только начаться; '
                        'для своей пустой задачи добавьте --empty')
    contained = git('merge-base', '--is-ancestor', head, ref, cwd=root, check=False).returncode == 0
    other = ''
    try:
        for item in _forge.requests_for(root, row['branch'], config.forge):
            if item.state != 'merged' or item.base != config.base_branch:
                continue
            if item.head == head or contained:
                return f'MR {item.number} слит'
            other = (f'; MR {item.number} слит с head {item.head[:12]}, а в worktree {head[:12]}: '
                     'сверьте коммиты, ветку могли дополнить или перебазировать')
        unavailable = None
    except _forge.ForgeUnavailable as error:
        unavailable = str(error)
    if not contained:
        raise TaskError(f'слияние в {config.base_branch} не подтверждено' +
                        (f': {unavailable}' if unavailable else other))
    if empty:
        return 'все коммиты ветки уже в базе'
    # A branch that only pulled the base sits on its first-parent line; a merged one does not.
    mainline = head in git('rev-list', '--first-parent', ref, cwd=root).stdout.split()
    if unavailable and row['start'] and not mainline:
        return f'коммиты ветки уже в базе, MR не проверен: {unavailable}'
    raise TaskError('слитый MR не найден, хотя коммиты ветки уже в базе; для своей задачи добавьте --empty' +
                    (f' ({unavailable})' if unavailable else ''))


def finish(root: Path, config: Config, slug: str, *, empty: bool, cwd: Path) -> None:
    row = next((item for item in worktrees(root, config) if item['slug'] == slug), None)
    if row is None:
        raise TaskError(f'worktree {config.worktree_dir}/{slug} не найден')
    if row['branch'] is None:
        raise TaskError('detached HEAD: коммиты могут не принадлежать ни одной ветке')
    if not row['branch'].startswith(config.branch_prefix):
        raise TaskError(f"ветка {row['branch']} не начинается с {config.branch_prefix}: это не задача этого навыка")
    path = Path(row['path'])
    if cwd.resolve().is_relative_to(path):
        raise TaskError(f'текущий каталог внутри удаляемого worktree; перейдите в {root}')
    if path.is_dir():
        refuse_unsaved(path)
    fetch(root, config.base_branch)
    reason = confirm_merged(root, config, row, empty)
    git('worktree', 'remove', str(path), cwd=root)
    git('branch', '-D', row['branch'], cwd=root)
    print(f"{slug}: удалены worktree и ветка {row['branch']} ({reason})")


def resolve_command(argv: tuple[str, ...], cwd: Path) -> list[str]:
    """Project scripts by path; Python ones through this interpreter, as Windows has no shebang."""
    if '/' not in argv[0]:
        return [shutil.which(argv[0]) or argv[0], *argv[1:]]
    path = cwd / argv[0]
    try:
        with path.open('rb') as stream:
            first = stream.readline(200)
    except OSError:
        first = b''
    python = first.startswith(b'#!') and b'python' in first
    return [*([sys.executable] if python else []), str(path), *argv[1:]]


def run_commands(commands: tuple[tuple[str, ...], ...], cwd: Path) -> None:
    for argv in commands:
        shown = ' '.join(argv)
        print(f'Запуск: {shown}', flush=True)
        try:
            code = subprocess.run(resolve_command(argv, cwd), cwd=cwd, stdin=subprocess.DEVNULL,
                                  env={'PYTHONIOENCODING': 'utf-8', **os.environ}, check=False).returncode
        except (OSError, ValueError) as error:
            raise TaskError(f'не удалось запустить {shown}: {error}') from error
        if code:
            raise TaskError(f'{shown}: код {code}')


def check(config: Config, cwd: Path) -> None:
    root = Path(git('rev-parse', '--show-toplevel', cwd=cwd).stdout.strip()).resolve()
    run_commands(config.checks, root)
    base = git('merge-base', base_ref(config), 'HEAD', cwd=root).stdout.strip()
    result = git('diff', '--check', base, cwd=root, check=False)
    if result.returncode:
        raise TaskError(f'git diff --check:\n{result.stdout.strip() or result.stderr.strip()}')


def after_merge(root: Path, config: Config, number: int) -> None:
    if not config.after_merge:
        print('После слияния нет команд.')
        return
    try:
        item = _forge.request(root, number, config.forge)
    except _forge.ForgeUnavailable as error:
        raise TaskError(f'состояние MR {number} не получено: {error}') from error
    if item.state != 'merged' or item.base != config.base_branch:
        raise TaskError(f'MR {number} не слит в {config.base_branch}: состояние {item.state}, база {item.base}')
    fetch(root, config.base_branch)
    head = git('rev-parse', 'HEAD', cwd=root).stdout.strip()
    if head != git('rev-parse', base_ref(config), cwd=root).stdout.strip():
        raise TaskError(f'основной checkout не совпадает с {REMOTE}/{config.base_branch}; сначала обнови его: {root}')
    run_commands(tuple(tuple(part.replace('{mr}', str(number)) for part in argv)
                       for argv in config.after_merge), root)


def print_worktrees(rows: list[dict], config: Config, as_json: bool) -> None:
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        print(f'В {config.worktree_dir}/ нет рабочих worktree.')
    for row in rows:
        state = {None: 'каталог отсутствует', True: 'есть незакоммиченные правки', False: 'чисто'}[row['dirty']]
        print(f"{row['slug']}  {row['branch'] or 'detached HEAD'}  {state}; коммитов вне базы: "
              f"{'?' if row['ahead'] is None else row['ahead']}; "
              + (f"MR {row['mr']['number']} {row['mr']['state']} {row['mr']['url']}" if row['mr'] else 'MR: нет или не проверен'))


def print_config(config: Config, as_json: bool) -> None:
    values = asdict(config)
    if as_json:
        print(json.dumps(values, ensure_ascii=False, indent=2))
        return
    print('Настройки: ' + ('wiki-maintainer.json' if config.configured else 'по умолчанию, файла нет'))
    for name, value in values.items():
        if name != 'configured':
            print(f'{name}: {json.dumps(value, ensure_ascii=False)}')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='bin/wiki/task', description='Рабочие worktree для правок wiki.')
    commands = parser.add_subparsers(dest='command', required=True)
    config = commands.add_parser('config', help='проверить и показать настройки поставки')
    config.add_argument('--json', action='store_true')
    new = commands.add_parser('create', help='создать worktree и ветку от свежей базы')
    new.add_argument('slug', help='имя задачи: строчная латиница, цифры, дефисы')
    listing = commands.add_parser('list', help='показать worktree и их состояние')
    listing.add_argument('--json', action='store_true')
    commands.add_parser('check', help='запустить проверки проекта в текущем worktree')
    hook = commands.add_parser('after-merge', help='запустить команды проекта для слитого MR')
    hook.add_argument('mr', type=int)
    done = commands.add_parser('finish', help='удалить worktree и ветку после подтверждённого слияния')
    done.add_argument('slug', nargs='+')
    done.add_argument('--empty', action='store_true', help='разрешить удалить ветку без своих коммитов')
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    args = build_parser().parse_args(argv)
    try:
        root = primary_root(Path.cwd())
        config = load_config(root)
        if args.command == 'config':
            print_config(config, args.json)
        elif args.command == 'create':
            path = create(root, config, args.slug)
            print(f'Создан worktree: {path}')
            print(f'Ветка: {config.branch_prefix}{args.slug} от {REMOTE}/{config.base_branch}')
        elif args.command == 'list':
            refresh_base(root, config)
            rows = worktrees(root, config)
            add_requests(root, config, rows)
            print_worktrees(rows, config, args.json)
        elif args.command == 'check':
            refresh_base(root, config)
            check(config, Path.cwd())
            print('Проверки прошли.')
        elif args.command == 'after-merge':
            after_merge(root, config, args.mr)
        elif args.command == 'finish':
            code = 0
            for slug in args.slug:
                try:
                    finish(root, config, slug, empty=args.empty, cwd=Path.cwd())
                except TaskError as error:
                    print(f'{slug}: не удалён: {error}', file=sys.stderr)
                    code = 1
            return code
        return 0
    except TaskError as error:
        print(f'Ошибка: {error}', file=sys.stderr)
        return error.code
    except KeyboardInterrupt:
        print('\nПрервано.', file=sys.stderr)
        return 130
