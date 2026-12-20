"""Read-only wrappers around the unmodified OKF 0.3 upstream scripts.

The scripts read every `.md` under the root they are given and fail on one that
is not UTF-8. When the corpus lives in a project root that root also holds
README files, docs and dependencies. So the scripts run on a temporary view of
the corpus: its pages are copied in, everything else is a symlink, which the
scripts skip as outside the bundle while links to it still resolve.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from _core import RAW_KINDS, WikiError, discover_repository, real_parent, relative_path
from _frontmatter import FrontmatterError, scan_okf_version, split_frontmatter

SOURCE = Path(__file__).resolve().parent / 'okf-source'
SCRIPTS = {
    'validate.py': SOURCE / 'skills/okf-generate/scripts/validate.py',
    'scan.py': SOURCE / 'skills/okf-consume/scripts/scan.py',
}
MIGRATE_HINT = 'режим OKF выключен: в корневом index.md нет okf_version; план перевода — bin/wiki/migrate'
MODE_OFF_CODES = {'W125', 'E004', 'E006'}  # Не зависят от объявленной версии.
LABELS = {'error': 'ОШИБКА', 'warning': 'ПРЕДУПРЕЖДЕНИЕ', 'info': 'СВЕДЕНИЕ'}
EXTENSION_CODE = 'E_OKF_X_PREFIX'
# Keys OKF 0.3 defines at the top level of a concept: KNOWN_KEYS in validate.py.
CONCEPT_KEYS = frozenset({
    'type', 'title', 'description', 'resource', 'tags', 'sources', 'usage_window',
    'generated', 'verified', 'status', 'superseded_by', 'stale_after', 'runtime',
    'parameters', 'computation', 'executor', 'attester', 'timestamp',
})
# Mappings that section 4.1 names as places for extension keys, with their own fields.
NESTED_KEYS = {
    'sources': frozenset({'resource', 'id', 'title', 'author', 'usage_count', 'last_modified',
                          'usage_window'}),
    'generated': frozenset({'by', 'at'}),
    'verified': frozenset({'by', 'at'}),
    'executor': frozenset({'resource', 'receipt'}),
    'attester': frozenset({'resource'}),
}
LIST_FIELDS = {'sources', 'verified'}
TRUST = {'human-reviewed': 'проверена человеком', 'machine-confirmed': 'подтверждена процессом',
         'unverified': 'не проверена'}


def in_scope(relative: str) -> bool:
    return (relative in ('.', 'index.md', 'log.md') or relative.startswith('raw/')
            or relative.startswith('knowledge/'))


def require_yaml(command: str) -> None:
    try:
        import yaml  # noqa: F401
    except ImportError as error:
        raise WikiError(f'{command} требует PyYAML; установите bin/wiki/requirements.txt') from error


def bundle_files(root: Path) -> list[Path]:
    """Corpus files that form the OKF bundle, symlinks included.

    The root index.md and log.md, every page in knowledge/, raw/README.md, the
    README.md of raw/sources/ and raw/research/ and the README.md of each raw
    unit: raw/sources/*/, raw/research/*/ and, before 0.4, raw/*/. Other files
    in raw/ are attachments: source material, not concepts, and possibly a
    foreign bundle (design §4)."""
    files = [root / name for name in ('index.md', 'log.md')
             if (root / name).is_file() or (root / name).is_symlink()]
    knowledge = root / 'knowledge'
    if knowledge.is_dir():
        files.extend(path for path in knowledge.rglob('*.md')
                     if (path.is_file() or path.is_symlink())
                     and not any(part.startswith('.') for part in path.relative_to(root).parts))
    raw = root / 'raw'
    if raw.is_dir():
        folders = [folder for folder in raw.iterdir()
                   if folder.is_dir() and not folder.is_symlink() and not folder.name.startswith('.')]
        for kind in RAW_KINDS:
            if (raw / kind) in folders:
                folders.extend(folder for folder in (raw / kind).iterdir()
                               if folder.is_dir() and not folder.is_symlink() and not folder.name.startswith('.'))
        candidates = [raw / 'README.md'] + [folder / 'README.md' for folder in folders]
        files.extend(path for path in candidates if path.is_file() or path.is_symlink())
    return sorted(set(files), key=lambda path: path.relative_to(root).as_posix())


def page_files(root: Path) -> list[Path]:
    """Bundle files the upstream scripts read: regular files, not symlinks."""
    return [path for path in bundle_files(root) if not path.is_symlink()]


def _mirror(source: Path, target: Path, root: Path, pages: set[Path], top: bool) -> None:
    for entry in sorted(os.scandir(source), key=lambda item: item.name):
        path, copy = Path(entry.path), target / entry.name
        if path.relative_to(root) in pages:
            shutil.copyfile(path, copy)
        elif (entry.is_dir(follow_symlinks=False) and not entry.name.startswith('.')
              and (not top or entry.name in ('raw', 'knowledge'))):
            copy.mkdir()
            _mirror(path, copy, root, pages, top=False)
        else:
            copy.symlink_to(path, target_is_directory=entry.is_dir())


@contextmanager
def bundle_view(root: Path):
    """Temporary bundle root with copies of the corpus pages and symlinks to everything else."""
    pages = {path.relative_to(root) for path in page_files(root)}
    with tempfile.TemporaryDirectory(prefix='wiki-okf-') as folder:
        view = Path(folder).resolve() / 'bundle'
        view.mkdir()
        _mirror(root, view, root, pages, top=True)
        yield view


def undecodable_markdown(root: Path) -> str | None:
    """First corpus page the upstream scripts read that is not UTF-8."""
    for path in page_files(root):
        try:
            path.read_bytes().decode('utf-8')
        except UnicodeError:
            return path.relative_to(root).as_posix()
        except OSError:
            continue
    return None


def run_upstream(name: str, root: Path, args: list[str]) -> dict:
    """Run an upstream script on a view of the corpus in its own process; return its JSON report."""
    with bundle_view(root) as view:
        # No -I: it would hide PyYAML installed with `pip install --user`.
        result = subprocess.run([sys.executable, '-B', str(SCRIPTS[name]), str(view), '--json', *args],
                                cwd=view, capture_output=True, text=True, check=False)
    lines = [line for line in result.stderr.splitlines() if line.strip()]
    detail = lines[-1] if lines else f'код {result.returncode}'
    if result.returncode not in (0, 1):
        raise WikiError(f'{name} завершился с ошибкой: {detail}')
    try:
        report = json.loads(result.stdout)
    except ValueError as error:
        bad = undecodable_markdown(root) if 'UnicodeDecodeError' in result.stderr else None
        if bad:
            raise WikiError(f'{name} падает на странице wiki не в UTF-8: {bad}; перекодируйте её в UTF-8') \
                from error
        raise WikiError(f'{name} не вернул JSON: {detail}') from error
    if not isinstance(report, dict):
        raise WikiError(f'{name} вернул неожиданный ответ')
    return report


def emit(args, report: dict, lines: list[str], code: int) -> int:
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else '\n'.join(lines))
    return code


def fail(args, error: Exception) -> int:
    if args.json:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
    else:
        print(f'Ошибка wiki-инструмента: {error}', file=sys.stderr)
    return 2



def unprefixed_keys(meta: dict, prefix: str) -> list[str]:
    """Paths of extension keys that do not start with prefix (OKF 0.3 section 4.1).

    Checks the top level of a concept and the mappings that section 4.1 names:
    a sources entry, generated, a verified entry, executor and attester. Keys
    under an extension key belong to that extension and are not checked."""
    found = [str(key) for key in meta
             if str(key) not in CONCEPT_KEYS and not str(key).startswith(prefix)]
    for field, known in NESTED_KEYS.items():
        value = meta.get(field)
        if field in LIST_FIELDS:
            # A bare mapping is a one-item list (section 5.2), as in validate.py.
            items = value if isinstance(value, list) else [value]
            entries = [(f'{field}[{index}]', entry) for index, entry in enumerate(items)]
        else:
            entries = [(field, value)]
        for name, entry in entries:
            if isinstance(entry, dict):
                found.extend(f'{name}.{key}' for key in entry
                             if str(key) not in known and not str(key).startswith(prefix))
    return found


def extension_report(root: Path, prefix: str) -> dict[str, list[str]]:
    """Concept pages with extension keys that lack the prefix: path -> key paths.

    Concepts are the files validate.py checks as such: not index.md or log.md,
    with frontmatter that parses and a non-empty type. A page whose frontmatter
    does not parse is left to validate.py, which reports it."""
    report = {}
    for path in page_files(root):
        if path.name in ('index.md', 'log.md'):
            continue
        try:
            frontmatter = split_frontmatter(path.read_text(encoding='utf-8'))
        except (FrontmatterError, OSError, UnicodeError):
            continue
        concept_type = frontmatter.data.get('type')
        if not frontmatter.present or not isinstance(concept_type, str) or not concept_type.strip():
            continue
        keys = unprefixed_keys(frontmatter.data, prefix)
        if keys:
            report[path.relative_to(root).as_posix()] = keys
    return report


def lint_main() -> int:
    parser = argparse.ArgumentParser(
        description='Проверка формата OKF 0.3 через validate.py апстрима; только чтение.')
    parser.add_argument('--project', type=Path, help='корень корпуса с raw/ и knowledge/')
    parser.add_argument('--now', help='текущее время RFC 3339 для проверки stale_after')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--strict-extensions', action='store_true',
                        help='собственные ключи frontmatter без префикса x- — ошибка '
                             f'{EXTENSION_CODE}, а не сведение I203; проверяются и записи sources '
                             'и verified, generated, executor, attester')
    parser.add_argument('--extension-prefix', metavar='ПРЕФИКС',
                        help='требуемый префикс ключей, например x-acme-; включает --strict-extensions')
    args = parser.parse_args()
    if args.extension_prefix is not None:
        if not args.extension_prefix.startswith('x-') or args.extension_prefix == 'x-':
            parser.error('--extension-prefix: нужна форма x-<производитель>-, например x-acme-')
        args.strict_extensions = True
    prefix = args.extension_prefix or 'x-'
    try:
        require_yaml('okf-lint')
        root = discover_repository(args.project)
        mode_off = scan_okf_version(root) is None
        if mode_off:
            print(f'Замечание: {MIGRATE_HINT}', file=sys.stderr)
        upstream = run_upstream('validate.py', root, ['--now', args.now] if args.now else [])
        strict = args.strict_extensions and not mode_off
        findings, filtered = [], 0
        for item in upstream.get('findings', []):
            if not in_scope(item.get('path', '')):
                filtered += 1
                continue
            if mode_off and item['code'] not in MODE_OFF_CODES:
                continue  # До миграции страницы не обязаны соответствовать OKF.
            if strict and item['code'] == 'I203':
                continue  # Заменено ошибками EXTENSION_CODE.
            findings.append({'severity': item['level'], 'code': item['code'], 'path': item['path'],
                             'line': item.get('line'), 'message': item['message']})
        if mode_off and not any(f['code'] == 'W125' for f in findings):
            # validate.py молчит о версии, когда frontmatter корневого index.md не разбирается.
            findings.insert(0, {'severity': 'warning', 'code': 'W125', 'path': 'index.md', 'line': 1,
                                'message': 'add okf_version: "0.3" to the root index.md (section 8.1)'})
        extensions = extension_report(root, prefix) if strict else {}
        for path, keys in extensions.items():
            findings.append({'severity': 'error', 'code': EXTENSION_CODE, 'path': path, 'line': 1,
                             'message': f"собственные ключи без префикса {prefix}: {', '.join(keys)} "
                                        '(OKF 0.3, раздел 4.1)'})
        counts = {level: sum(f['severity'] == level for f in findings) for level in LABELS}
        limitations = ['Проверены форма frontmatter, зарезервированные файлы и разрешение путей; '
                       'смысл, достоверность и обоснованность дат не проверены.',
                       'Сообщения validate.py приведены без перевода.']
        if mode_off:
            limitations[0] = ('Режим OKF выключен: проверено только отсутствие frontmatter в зарезервированных '
                              'файлах (E004, E006); формат страниц не проверен.')
            if args.strict_extensions:
                limitations.append('--strict-extensions не применён: режим OKF выключен.')
        elif strict:
            limitations.append('Ключи без префикса проверены на верхнем уровне понятий и в записях sources '
                               'и verified, generated, executor и attester; другие вложенные структуры '
                               'не проверены.')
        report = {'okf_version': None if mode_off else upstream.get('okf_version'), 'findings': findings,
                  'errors': counts['error'], 'warnings': counts['warning'], 'info': counts['info'],
                  'files_checked': len(page_files(root)), 'filtered': filtered,
                  'limitations': limitations}
        if strict:
            report['extension_prefix'] = prefix
            report['extension_keys'] = extensions
        lines = []
        for f in findings:
            location = f"{f['path']}:{f['line']}" if f['line'] else f['path']
            lines.append(f"{LABELS[f['severity']]} {f['code']} {location}: {f['message']}")
        if filtered:
            lines.append(f'Отброшено находок вне raw/ и knowledge/: {filtered}.')
        if strict:
            total = sum(len(keys) for keys in extensions.values())
            lines.append(f'Ключи без префикса {prefix}: {total}; страниц: {len(extensions)}.'
                         if extensions else f'Ключи без префикса {prefix}: нет.')
        lines.append(f"Итог: {counts['error']} блокирующих ошибок, {counts['warning']} предупреждений, "
                     f"{counts['info']} сведений.")
        return emit(args, report, lines, 1 if counts['error'] else 0)
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        return fail(args, error)


def freshness(page: dict) -> str:
    if page['stale']:
        if page['stale_after'] and any('malformed' in note for note in page['notes']):
            return f"устарела (stale_after не разбирается: {page['stale_after']})"
        return f"устарела с {page['stale_after']}"
    if page['stale_after']:
        return f"свежая до {page['stale_after']}"
    return 'без stale_after'


CLASSES = ('🛑', '⚠️', '⚪', '✅🤖', '✅🧐')
TRUST_CLASS = {'human-reviewed': '✅🧐', 'machine-confirmed': '✅🤖', 'unverified': '⚪'}
CLASS_STATE = {mark: TRUST[tier] for tier, mark in TRUST_CLASS.items()}
FOLDED = 5
DISCLAIMER = '✅ значит только, что механические проверки OKF чисты, а не что верен смысл.'


def plural(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return f'{count} статья'
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return f'{count} статьи'
    return f'{count} статей'


def short_name(path: str, parts: int = 1) -> str:
    """File name without `.md`; index and README say nothing alone, so they keep the folder."""
    pieces = path[:-3].split('/') if path.endswith('.md') else path.split('/')
    if pieces[-1] in ('index', 'README'):
        parts += 1
    return '/'.join(pieces[-parts:])


def page_class(page: dict) -> tuple[str, str]:
    """The heaviest class a page falls into and the reason shown next to its name."""
    if page['status'] == 'deprecated':
        target = page['replacement'] or page['superseded_by']
        return '🛑', f'deprecated, замена → {short_name(target)}' if target else 'deprecated'
    if page['status'] not in ('stable', 'draft'):
        return '🛑', f"статус {page['status']}"
    if page['stale']:
        if page['stale_after'] and any('malformed' in note for note in page['notes']):
            return '🛑', 'срок не читается'
        return '🛑', f"устарела с {page['stale_after']}"
    if page['status'] == 'draft':
        return '⚠️', 'draft'
    if page['verified_before_change']:
        return '⚠️', 'проверка до последней правки'
    state = TRUST[page['trust']]
    return TRUST_CLASS[page['trust']], f"{state}, свежая до {page['stale_after']}" if page['stale_after'] else state


def label_lines(items: list[tuple[str, str, str]], okf_on: bool) -> tuple[list[str], set[str]]:
    """The answer label: how far the scanned pages can be relied on.

    `items` holds (path, class, state). One page gives one line; several give a
    header with counts and a list ordered by class, then by path. The second
    value holds the paths that a folded class left without a line of their own."""
    prefix = '🔍 okf-scan: ' + ('' if okf_on else '🔌 OKF выключен · ')
    items = sorted(items, key=lambda item: (CLASSES.index(item[1]), item[0]))
    names = {path: short_name(path) for path, _, _ in items}
    for depth in (2, 3):
        repeated = {name for name in names.values() if list(names.values()).count(name) > 1}
        names = {path: short_name(path, depth) if name in repeated else name for path, name in names.items()}
    if not items:
        return [f'{prefix}нет статей для проверки'], set()
    if len(items) == 1:
        path, mark, state = items[0]
        return [f'{prefix}{mark} {names[path]} {state}'], set()
    groups = {mark: [item for item in items if item[1] == mark] for mark in CLASSES}
    header = prefix + ' · '.join([plural(len(items))] + [f'{mark} {len(group)}' for mark, group in groups.items() if group])
    rows, folded = [], set()
    for mark, group in groups.items():
        if len(group) > FOLDED and mark in CLASS_STATE:
            rows.append(f'- {mark} {len(group)} — {CLASS_STATE[mark]}')
            folded.update(path for path, _, _ in group)
            continue
        rows.extend(f'- {mark} {names[path]} — {state}' for path, _, state in group[:FOLDED])
        if len(group) > FOLDED:
            rows.append(f'- {mark} ещё {len(group) - FOLDED}')
            folded.update(path for path, _, _ in group[FOLDED:])
    return ([header] if len(rows) < 2 else [header, '', *rows]), folded


def note_text(page: dict, note: str, state: str) -> str | None:
    """A scan.py note in Russian, or None when the label already says the same."""
    if note.startswith('stale_after') and 'malformed' in note:
        return f"stale_after «{page['stale_after']}» не разбирается, страница считается устаревшей"
    if note == 'verified only before the last change':
        return None if state == 'проверка до последней правки' else 'проверки старше последней правки не учтены'
    if note.startswith('unknown status'):
        return None if state.startswith('статус ') else f"неизвестный статус {page['status']}, страница не текущая"
    return note


def requested_paths(root: Path, paths: list[Path]) -> set[str]:
    selected = set()
    for path in paths:
        absolute = real_parent(path)
        if not absolute.is_file():
            raise WikiError(f'Нет файла: {path}')
        relative = relative_path(absolute, root)
        pages = {page.relative_to(root).as_posix() for page in page_files(root)} - {'index.md', 'log.md'}
        if relative not in pages:
            raise WikiError(f'Не страница wiki (knowledge/ или README.md единицы raw): {path}')
        selected.add(relative)
    return selected


def scan_main() -> int:
    parser = argparse.ArgumentParser(
        description='Доверие, статус и свежесть страниц через scan.py апстрима; только чтение.')
    parser.add_argument('paths', nargs='*', type=Path, help='страницы относительно cwd; по умолчанию все')
    parser.add_argument('--project', type=Path, help='корень корпуса с raw/ и knowledge/')
    parser.add_argument('--now', help='текущее время RFC 3339 для проверки stale_after')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors='replace')  # A legacy console cannot print the label marks.
    try:
        require_yaml('okf-scan')
        root = discover_repository(args.project)
        version = scan_okf_version(root)
        if version is None:
            print(f'Замечание: {MIGRATE_HINT}', file=sys.stderr)
        selected = requested_paths(root, args.paths) if args.paths else None
        upstream = run_upstream('scan.py', root, ['--now', args.now] if args.now else [])

        def wanted(path: str) -> bool:
            return in_scope(path) and (selected is None or path in selected)

        pages = [dict(page, replacement=page['replacement_id'] + '.md' if page.get('replacement_id') else None)
                 for page in upstream.get('concepts', []) if wanted(page['path'])]
        not_concepts = [item for item in upstream.get('not_concepts', []) if wanted(item['path'])]
        summary = {'selected': len(pages), 'not_concepts': len(not_concepts),
                   'trust': {tier: sum(p['trust'] == tier for p in pages) for tier in TRUST},
                   'stale': sum(p['stale'] for p in pages),
                   'deprecated': sum(p['status'] == 'deprecated' for p in pages),
                   'not_current': sum(not p['current'] for p in pages)}
        items = [(page['path'], *page_class(page)) for page in pages]
        items += [(item['path'], '⚠️', 'вне OKF') for item in not_concepts]
        seen = {item[0] for item in items}
        # index.md и log.md ниже корня — навигация и журнал (SPEC OKF §8, §9), scan.py их не описывает.
        items += [(path, '⚠️', 'нет в выводе') for path in sorted((selected or set()) - seen)
                  if Path(path).name not in ('index.md', 'log.md')]
        label, folded = label_lines(items, version is not None)
        states = {path: state for path, _, state in items}
        order = {path: (CLASSES.index(mark), path) for path, mark, _ in items}
        report = {'okf_version': upstream.get('okf_version'), 'now': upstream.get('now'),
                  'label': '\n'.join(label), 'pages': pages, 'not_concepts': not_concepts, 'summary': summary,
                  'limitations': ['Уровень доверия и свежесть рассчитаны по frontmatter; '
                                  'истинность текста и источников не проверена.',
                                  'Заметки scan.py в pages приведены без перевода.']}
        # Блок кода дополняет ярлык: страницы без своей строки в нём и заметки, которых он не передал.
        details = []
        for page in sorted(pages, key=lambda page: order[page['path']]):
            notes = [text for text in (note_text(page, note, states[page['path']]) for note in page['notes']) if text]
            if page['path'] in folded:
                line = (f"{page['path']} [{page['type']}] {TRUST.get(page['trust'], page['trust'])}, "
                        f"{page['status']}, {freshness(page)}")
                if page['status'] == 'deprecated' and page['superseded_by']:
                    line += f", заменена {page['replacement'] or page['superseded_by']}"
                details.append(line)
                details.extend(f'    заметка: {note}' for note in notes)
            else:
                details.extend(f"{page['path']}: {note}" for note in notes)
        details.extend(f"{item['path']}: не концепция OKF ({item['reason']})"
                       for item in not_concepts if item['path'] in folded)
        details.extend(f'{path}: нет в выводе' for path in sorted(folded - {p['path'] for p in pages}
                                                                    - {n['path'] for n in not_concepts}))
        lines = [*label, '', '```text', *details, '```'] if details else list(label)
        marks = {mark for _, mark, _ in items}
        # Рядом с 🛑 читатель и так осторожен; оговорка нужна, когда ярлык выглядит чистым.
        if marks & {'✅🤖', '✅🧐'} and '🛑' not in marks:
            lines += ['', DISCLAIMER]
        return emit(args, report, lines, 0)
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        if args.json:
            return fail(args, error)
        print(f'🔍 okf-scan: ❌ проверка не выполнена: {error}', file=sys.stderr)
        return 2
