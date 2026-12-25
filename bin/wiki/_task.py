"""Task worktrees: mechanics only. Commits, pushes and merges stay with the agent."""
from __future__ import annotations

import argparse
import json
import re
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
            'dirty': bool(git('status', '--porcelain', cwd=path).stdout) if path.is_dir() else None,
            'ahead': int(ahead) if ahead else None})
    return rows


def refresh_base(root: Path, config: Config) -> None:
    try:
        fetch(root, config.base_branch)
    except TaskError as error:
        print(f'Предупреждение: база не обновлена: {error}', file=sys.stderr)


def add_requests(root: Path, rows: list[dict]) -> None:
    """Add the latest merge request of each branch; None when there is none or no answer."""
    def latest(row):
        found = _forge.requests_for(root, row['branch'])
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
            add_requests(root, rows)
            print_worktrees(rows, config, args.json)
        return 0
    except TaskError as error:
        print(f'Ошибка: {error}', file=sys.stderr)
        return error.code
    except KeyboardInterrupt:
        print('\nПрервано.', file=sys.stderr)
        return 130
