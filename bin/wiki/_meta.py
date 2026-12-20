"""Read-only completeness check of knowledge-page metadata against the kit profile."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote

from _core import (WikiError, discover_repository, raw_unit_prefix, real_parent, link_destinations_in_text, relative_path,
                   resolve_link, without_code_lines)
from _frontmatter import FrontmatterError, scan_okf_version, split_frontmatter

KINDS = {'type': 'W_META_TYPE', 'description': 'W_META_DESCRIPTION', 'sources': 'W_META_SOURCES',
         'footnote': 'W_META_FOOTNOTE', 'evidence': 'W_META_EVIDENCE'}
DEFAULT_KINDS = ('type', 'description', 'sources')
SERVICE_PAGES = ('GLOSSARY.md', 'SCHEMA.md')
SKIPPED_NAMES = ('index.md', 'log.md')
FOOTNOTE_RE = re.compile(r'\[\^([^\]\s]+)\]')
SCHEME_RE = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*:')
NOT_CHECKED = ('Не проверяются: verified, stale_after и generated. Их заполняет навык или человек '
               'по правилам набора; пустое поле не ошибка.')
AGENT_HINT = ('Агенту: «Заполни description, type и sources страниц из списка '
              'bin/wiki/meta-lint --limit 20 по правилам wiki-update; verified и stale_after не трогай».')
LIMITATIONS = ['Проверены наличие и форма полей профиля; смысл description, точность type и '
               'соответствие источников утверждениям не проверены.']
EXAMPLES = '''Примеры:
  bin/wiki/meta-lint                       все страницы knowledge/
  bin/wiki/meta-lint knowledge/topic --json
  bin/wiki/meta-lint --limit 20            первые 20 страниц с находками
  bin/wiki/meta-lint --kind footnote --kind evidence

Коды: W_META_TYPE, W_META_DESCRIPTION, W_META_SOURCES (по умолчанию);
W_META_FOOTNOTE, W_META_EVIDENCE (подсказки, только с --kind);
E_META_FRONTMATTER (всегда). Только чтение.'''


def blank(value) -> bool:
    return value is None or value == '' or value == []


def as_list(value) -> list:
    if blank(value):
        return []
    return value if isinstance(value, list) else [value]


def raw_unit(root: Path, target: Path) -> str | None:
    """`/raw/<unit>/README.md` for any path inside a raw unit directory.

    Units are raw/sources/DATE-slug/, raw/research/DATE-slug/ and, from
    versions 0.1-0.3, raw/DATE-slug/."""
    try:
        parts = target.resolve().relative_to(root.resolve()).parts
    except ValueError:
        return None
    prefix = raw_unit_prefix(parts)
    if prefix is None or len(parts) == len(prefix):
        return None
    return '/' + '/'.join(prefix) + '/README.md'


def resource_unit(root: Path, page: Path, value) -> str | None:
    if not isinstance(value, str) or SCHEME_RE.match(value) or value.startswith('//'):
        return None
    clean = unquote(value.split('#', 1)[0].split('?', 1)[0])
    if not clean or re.search(r'\s', clean):
        return None
    base = root if clean.startswith('/') else page.parent
    return raw_unit(root, Path(os.path.normpath(base / clean.lstrip('/'))))


def knowledge_pages(root: Path, paths: list[Path] | None) -> list[Path]:
    knowledge = root / 'knowledge'
    if paths:
        candidates = []
        for path in paths:
            absolute = real_parent(path)
            relative = relative_path(absolute, root)
            if relative == 'raw' or relative.startswith('raw/'):
                raise WikiError(f'{path}: единицы raw проверяет bin/wiki/raw-lint')
            if not absolute.exists():
                raise WikiError(f'Нет пути: {path}')
            if not (relative == 'knowledge' or relative.startswith('knowledge/')):
                raise WikiError(f'Путь вне knowledge/: {path}')
            if absolute.is_file() and absolute.suffix != '.md':
                raise WikiError(f'Не страница Markdown (.md): {path}')
            candidates.extend(sorted(absolute.rglob('*.md')) if absolute.is_dir() else [absolute])
    else:
        candidates = sorted(knowledge.rglob('*.md'))
    pages = []
    for path in candidates:
        relative = path.relative_to(root).parts
        if (path.name in SKIPPED_NAMES or any(part.startswith('.') for part in relative)
                or not path.is_file() or not path.resolve().is_relative_to(root.resolve())):
            continue
        pages.append(path)
    return sorted(set(pages), key=lambda p: relative_path(p, root))


def page_findings(root: Path, page: Path, kinds: set[str]) -> list[dict]:
    path = relative_path(page, root)
    text = page.read_text(encoding='utf-8')

    def finding(code, message, line=None, severity='warning', **extra):
        return dict(severity=severity, code=code, path=path, line=line, message=message, **extra)

    try:
        front = split_frontmatter(text)
    except FrontmatterError as error:
        return [finding('E_META_FRONTMATTER', f'frontmatter не разбирается: {error}', error.line, 'error')]
    data = front.data
    findings = []
    if 'type' in kinds and (not isinstance(data.get('type'), str) or not data['type'].strip()):
        findings.append(finding('W_META_TYPE', 'нет frontmatter' if not front.present else 'пустой type', 1))
    if 'description' in kinds and (not isinstance(data.get('description'), str)
                                   or not data['description'].strip()):
        findings.append(finding('W_META_DESCRIPTION', 'description отсутствует, пуст или не строка', 1))
    if page.parent == root / 'knowledge' and page.name in SERVICE_PAGES:
        return findings
    lines = text.splitlines()
    body_start = front.body_line - 1 if front.present else 0
    body = '\n'.join([''] * body_start + lines[body_start:])
    linked: dict[str, int] = {}
    for line, destination in link_destinations_in_text(body, okf=True):
        reference = resolve_link(root, page, line, destination, okf=True)
        if reference.finding is None and reference.target is not None:
            unit = raw_unit(root, reference.target)
            if unit:
                linked.setdefault(unit, line)
    sources = [entry for entry in as_list(data.get('sources'))
               if isinstance(entry, dict) and not blank(entry.get('resource'))]
    covered = {resource_unit(root, page, entry.get('resource')) for entry in sources}
    missing = sorted(unit for unit in linked if unit not in covered)
    if 'sources' in kinds and missing:
        findings.append(finding('W_META_SOURCES', 'в тексте есть ссылки на raw без записи в sources: '
                                + ', '.join(missing), linked[missing[0]], candidates=missing))
    if 'footnote' in kinds:
        used = set(FOOTNOTE_RE.findall('\n'.join(without_code_lines(body))))
        absent = [str(entry['id']) for entry in sources if not blank(entry.get('id'))
                  and str(entry['id']) not in used]
        if absent:
            findings.append(finding('W_META_FOOTNOTE', 'нет сноски для sources[].id: ' + ', '.join(absent), 1))
    if 'evidence' in kinds and not sources and not linked:
        findings.append(finding('W_META_EVIDENCE', 'нет ни sources, ни ссылок на raw', 1))
    return findings


def meta_report(root: Path, paths: list[Path] | None = None, kinds: Iterable[str] | None = None,
                limit: int | None = None) -> dict:
    selected = set(kinds or DEFAULT_KINDS)
    unknown = selected - set(KINDS)
    if unknown:
        raise WikiError('Неизвестный --kind: ' + ', '.join(sorted(unknown)))
    pages = knowledge_pages(root, paths)
    checked, by_page = [], []
    for page in pages:
        checked.append(relative_path(page, root))
        findings = page_findings(root, page, selected)
        if findings:
            by_page.append(findings)
    shown = by_page if limit is None else by_page[:limit]
    every = [f for findings in by_page for f in findings]
    errors = sum(f['severity'] == 'error' for f in every)
    return {'okf_version': scan_okf_version(root), 'checked': checked,
            'findings': [f for findings in shown for f in findings],
            'summary': {'checked': len(checked), 'errors': errors, 'warnings': len(every) - errors,
                        'pages_with_findings': len(by_page), 'pages_shown': len(shown),
                        'by_code': dict(sorted(Counter(f['code'] for f in every).items()))},
            'limitations': list(LIMITATIONS)}


def render(report: dict) -> list[str]:
    lines = []
    for f in report['findings']:
        label = 'ОШИБКА' if f['severity'] == 'error' else 'ПРЕДУПРЕЖДЕНИЕ'
        location = f"{f['path']}:{f['line']}" if f['line'] else f['path']
        lines.append(f"{label} {f['code']} {location}: {f['message']}")
    summary = report['summary']
    lines.append(NOT_CHECKED)
    if summary['pages_with_findings']:
        lines.append(AGENT_HINT)
    if summary['pages_shown'] < summary['pages_with_findings']:
        lines.append(f"Показаны {summary['pages_shown']} из {summary['pages_with_findings']} "
                     'страниц с находками (--limit).')
    lines.append(f"Итог: {summary['errors']} блокирующих ошибок, {summary['warnings']} предупреждений; "
                 f"страниц с находками {summary['pages_with_findings']} из {summary['checked']}.")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(
        description=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='bin/wiki/meta-lint [ПУТЬ ...] [--project КОРЕНЬ] [--kind ВИД ...] [--limit N] [--json]')
    parser.add_argument('paths', nargs='*', type=Path, help='страницы или каталоги внутри knowledge/')
    parser.add_argument('--project', type=Path, help='корень корпуса с raw/ и knowledge/')
    parser.add_argument('--kind', action='append', choices=sorted(KINDS),
                        help='проверка; повторяется и заменяет набор по умолчанию')
    parser.add_argument('--limit', type=int, help='число страниц с находками в выводе')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    try:
        try:
            import yaml  # noqa: F401
        except ImportError as error:
            raise WikiError('meta-lint требует PyYAML; установите bin/wiki/requirements.txt') from error
        if args.limit is not None and args.limit < 0:
            raise WikiError('--limit должен быть неотрицательным')
        root = discover_repository(args.project)
        report = meta_report(root, args.paths or None, args.kind, args.limit)
        if report['okf_version'] is None:
            print('Замечание: режим OKF выключен: в корневом index.md нет okf_version; '
                  'план перевода — bin/wiki/migrate', file=sys.stderr)
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else '\n'.join(render(report)))
        return 1 if report['summary']['errors'] else 0
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        if args.json:
            print(json.dumps({'error': str(error)}, ensure_ascii=False))
        else:
            print(f'Ошибка wiki-инструмента: {error}', file=sys.stderr)
        return 2
