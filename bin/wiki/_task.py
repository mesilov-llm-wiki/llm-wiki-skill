"""Task worktrees: mechanics only. Commits, pushes and merges stay with the agent."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from _task_config import Config, TaskError, load_config, primary_root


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
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        root = primary_root(Path.cwd())
        config = load_config(root)
        if args.command == 'config':
            print_config(config, args.json)
        return 0
    except TaskError as error:
        print(f'Ошибка: {error}', file=sys.stderr)
        return error.code
    except KeyboardInterrupt:
        print('\nПрервано.', file=sys.stderr)
        return 130
