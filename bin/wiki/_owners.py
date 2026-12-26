"""Read-only map of knowledge owners built from OKF metadata.

The corpus root index.md names owners of the base and of its sections, a page
may name its own. The most precise rule wins: page, deepest section, base.
Trust comes from the upstream scan.py, so the map and okf-scan agree. The
output depends only on the corpus: no clock, no network, a fixed order.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from _core import WikiError, discover_repository, relative_path
from _frontmatter import KEY_PREFIX, FrontmatterError, scan_okf_version, split_frontmatter
from _meta import knowledge_pages
from _okf import MIGRATE_HINT, TRUST, emit, fail, require_yaml, run_upstream

SECTIONS, PAGE = KEY_PREFIX + 'owners', KEY_PREFIX + 'owner'
BASE = '/knowledge/'
OWNER_RE = re.compile(r'human:[^\s@:]+@[^\s@:]+')
FORMAT_HINT = 'нужен один человек в виде "human:<email>"'
CHANGED, NOT_CONCEPT, DEPRECATED = 'проверка до последней правки', 'вне OKF', 'deprecated'
SOURCES = {'page': 'статья', 'section': 'раздел', 'base': 'база'}
LIMITATIONS = ['Карта показывает ответственных из метаданных; права доступа и существование '
               'сотрудника не проверены.',
               'Состояние проверки — уровень доверия OKF; был ли проверивший владельцем, не проверено.']


def owner_id(value) -> str | None:
    """`human:<email>` in lower case, or None when the value has another form."""
    if not isinstance(value, str) or not OWNER_RE.fullmatch(value.strip()):
        return None
    return value.strip().lower()


def path_problem(root: Path, path) -> str | None:
    """Why a key of the sections mapping does not name a folder of knowledge/."""
    if not isinstance(path, str) or not path.startswith(BASE) or not path.endswith('/'):
        return f'путь раздела начинается с {BASE} и кончается на /'
    parts = path.strip('/').split('/')
    if any(part in ('', '.', '..') for part in parts):
        return 'путь раздела записан без пустых частей, . и ..'
    folder = root
    for part in parts:
        # Compare names as written: a case-insensitive disk would hide a wrong path.
        if folder.is_symlink() or not folder.is_dir() or part not in {item.name for item in folder.iterdir()}:
            return 'такого раздела нет'
        folder = folder / part
    return None if folder.is_dir() and not folder.is_symlink() else 'такого раздела нет'


def read_rules(root: Path, finding) -> dict[str, str]:
    """Valid rules of the corpus root index.md: section path -> owner."""
    index = root / 'index.md'
    if not index.is_file():
        return {}
    try:
        data = split_frontmatter(index.read_text(encoding='utf-8')).data
    except FrontmatterError as error:
        finding('E_OWNER_FRONTMATTER', index, f'frontmatter не разбирается: {error}')
        return {}
    if PAGE in data:
        finding('E_OWNER_KEY', index, f'{PAGE} — ключ статьи; владельца базы назначает {SECTIONS}')
    if SECTIONS not in data:
        return {}
    if not isinstance(data[SECTIONS], dict):
        finding('E_OWNER_FORMAT', index, f'{SECTIONS}: нужны пары «путь раздела: владелец»')
        return {}
    rules = {}
    for path, value in data[SECTIONS].items():
        problem, owner = path_problem(root, path), owner_id(value)
        if problem:
            finding('E_OWNER_PATH', index, f'{path}: {problem}')
        if owner is None:
            finding('E_OWNER_FORMAT', index, f'{path}: {FORMAT_HINT}')
        if not problem and owner:
            rules[path] = owner
    return dict(sorted(rules.items()))


def page_owner(path: Path, finding) -> tuple[bool, str | None]:
    """Whether the page names an owner of its own, and that owner when it is valid."""
    try:
        data = split_frontmatter(path.read_text(encoding='utf-8')).data
    except FrontmatterError as error:
        finding('E_OWNER_FRONTMATTER', path, f'frontmatter не разбирается: {error}')
        return False, None
    if SECTIONS in data:
        finding('E_OWNER_KEY', path, f'{SECTIONS} — ключ корневого index.md; в статье нужен {PAGE}')
    if PAGE not in data:
        return False, None
    owner = owner_id(data[PAGE])
    if owner is None:
        finding('E_OWNER_FORMAT', path, f'{PAGE}: {FORMAT_HINT}')
    return True, owner


def page_state(page: dict | None) -> tuple[str, bool]:
    """Review state of a page and whether it waits for its owner."""
    if page is None:
        return NOT_CONCEPT, True
    if page['status'] == 'deprecated':
        return DEPRECATED, False
    if page['verified_before_change']:
        return CHANGED, True
    return TRUST[page['trust']], page['trust'] != 'human-reviewed'


def owners_report(root: Path, owner: str | None = None, pending: bool = False) -> dict:
    findings = []

    def finding(code, path, message):
        findings.append({'severity': 'error', 'code': code, 'path': relative_path(path, root), 'message': message})

    rules = read_rules(root, finding)
    scanned = {page['path']: page for page in run_upstream('scan.py', root, []).get('concepts', [])}
    pages = []
    for path in knowledge_pages(root, None):
        name = relative_path(path, root)
        # Deepest section first: its path is the longest prefix of the page path.
        chain = sorted((rule for rule in rules if ('/' + name).startswith(rule)), key=len, reverse=True)
        named, own = page_owner(path, finding)
        if named:
            found, source, scope = own, 'page' if own else 'invalid', None
        elif chain:
            found, source, scope = rules[chain[0]], 'base' if chain[0] == BASE else 'section', chain[0]
        else:
            found, source, scope = None, 'none', None
        state, waits = page_state(scanned.get(name))
        # Owners above the page may verify it too; the order goes from the page up to the base.
        reviewers = list(dict.fromkeys([*([found] if found else []), *(rules[rule] for rule in chain)]))
        pages.append({'path': name, 'owner': found, 'source': source, 'scope': scope, 'state': state,
                      'pending': waits, 'reviewers': reviewers})
    everyone = sorted({*rules.values(), *(page['owner'] for page in pages if page['owner'])})
    owners = [{'owner': person, 'scopes': [rule for rule, value in rules.items() if value == person],
               'pages': sum(page['owner'] == person for page in pages),
               'pending': sum(page['owner'] == person and page['pending'] for page in pages)}
              for person in everyone if owner in (None, person)]
    shown = [page for page in pages if owner in (None, page['owner']) and (page['pending'] or not pending)]
    findings.sort(key=lambda item: (item['path'], item['code'], item['message']))
    return {'okf_version': scan_okf_version(root), 'filter': {'owner': owner, 'pending': pending},
            'rules': [{'path': path, 'owner': value} for path, value in rules.items()],
            'owners': owners, 'pages': shown, 'findings': findings,
            'summary': {'pages': len(pages), 'shown': len(shown), 'pending': sum(p['pending'] for p in pages),
                        'without_owner': sum(p['owner'] is None for p in pages), 'errors': len(findings)},
            'limitations': list(LIMITATIONS)}


def person(owner: str) -> str:
    return owner[len('human:'):]


def render(report: dict) -> list[str]:
    lines = []
    pages = report['pages']
    filtered = report['filter']['owner'] or report['filter']['pending']

    def block(title: str, items: list[dict], with_owner: bool = False) -> None:
        lines.append(title)
        lines.extend(f"  {page['path']} — " + (f"{person(page['owner'])}, " if with_owner else '') + page['state']
                     for page in items)
        lines.append('')

    for rule in report['rules']:
        items = [page for page in pages if page['scope'] == rule['path']]
        if items or not filtered:
            kind = SOURCES['base' if rule['path'] == BASE else 'section']
            block(f"{rule['path']} — {person(rule['owner'])} ({kind})", items)
    for title, source, with_owner in (('Владелец указан в статье', 'page', True),
                                      ('Владелец записан неверно', 'invalid', False),
                                      ('Без владельца', 'none', False)):
        items = [page for page in pages if page['source'] == source]
        if items:
            block(title, items, with_owner)
    if report['owners']:
        lines.append('Владельцы')
        lines.extend(f"  {person(item['owner'])} — статей: {item['pages']}, ждут проверки: {item['pending']}"
                     for item in report['owners'])
        lines.append('')
    lines.extend(f"ОШИБКА {item['code']} {item['path']}: {item['message']}" for item in report['findings'])
    summary = report['summary']
    lines.append(f"Итог: статей {summary['pages']}, показано {summary['shown']}, ждут проверки {summary['pending']}, "
                 f"без владельца {summary['without_owner']}, ошибок {summary['errors']}.")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Карта владельцев знаний по метаданным OKF; только чтение. '
                    'Код выхода 1 — владелец или путь раздела записан неверно.')
    parser.add_argument('--project', type=Path, help='корень корпуса с raw/ и knowledge/')
    parser.add_argument('--owner', metavar='EMAIL', help='только статьи этого владельца')
    parser.add_argument('--pending', action='store_true', help='только статьи, которые ждут проверки человеком')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    try:
        require_yaml('owners')
        owner = None
        if args.owner is not None:
            owner = owner_id(args.owner if args.owner.startswith('human:') else f'human:{args.owner}')
            if owner is None:
                raise WikiError('--owner: нужен email')
        root = discover_repository(args.project)
        report = owners_report(root, owner, args.pending)
        if report['okf_version'] is None:
            print(f'Замечание: {MIGRATE_HINT}', file=sys.stderr)
        return emit(args, report, render(report), 1 if report['findings'] else 0)
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        return fail(args, error)
