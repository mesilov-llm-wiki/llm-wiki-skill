"""Read-only provenance checks for the minimal raw envelope."""
import argparse
import json
import re
from datetime import date
from pathlib import Path

from urllib.parse import unquote

from _core import (RAW_KINDS, RAW_SERVICE_FILES, WikiError, discover_repository, raw_new_layout,
                   raw_unit_name, raw_unit_prefix, relative_path, walk_legacy_raw, walk_raw_folder)
from _frontmatter import scan_okf_version, yaml_loader

RETRIEVED, LEGACY_RETRIEVED = 'x-llmwiki-retrieved', 'retrieved'
SCHEME = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*:')
NEW_UNIT = 'raw/sources/YYYY-MM-DD-slug/ или raw/research/YYYY-MM-DD-slug/'
MOVE_HINT = 'план переноса: bin/wiki/migrate --raw-layout'


def visible(directory: Path) -> list[Path]:
    """Содержимое каталога без скрытых имён (.gitkeep, .DS_Store): они не часть раскладки."""
    return sorted(entry for entry in directory.iterdir() if not entry.name.startswith('.'))


def research_source(root: Path, unit: Path, resource) -> str | None:
    """Почему запись sources исследования не ведёт на единицу raw; None, если ведёт."""
    if not isinstance(resource, str) or not resource.strip():
        return 'error:нужен непустой resource'
    if SCHEME.match(resource) or resource.startswith('//'):
        return 'warning:внешний адрес; сохраните источник единицей raw/sources/ и сошлитесь на неё'
    clean = unquote(resource.split('#', 1)[0])
    target = (root / clean.lstrip('/')) if clean.startswith('/') else (unit / clean)
    if not target.exists():
        return f'error:нет файла {resource}'
    try:
        parts = target.resolve().relative_to(root.resolve()).parts
    except ValueError:
        return f'error:{resource} вне корпуса'
    prefix = raw_unit_prefix(parts)
    if prefix is None or (len(prefix) == 3 and prefix[1] != 'sources'):
        return f'warning:{resource} — не единица raw/sources/'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*', type=Path, help='unit directories or README.md paths relative to cwd')
    parser.add_argument('--project', type=Path)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    findings, checked = [], []

    def finding(code, path, message, severity='error'):
        findings.append(dict(code=code, path=relative_path(path, root), message=message, severity=severity))

    def check_research(path, metadata):
        if okf and (not isinstance(metadata.get('type'), str) or not metadata['type'].strip()):
            finding('W_RAW_TYPE', path, 'Нет type; для исследования в режиме OKF — type: Research', 'warning')
        sources = metadata.get('sources')
        if sources is None:
            return
        for index, entry in enumerate(sources if isinstance(sources, list) else [sources]):
            problem = research_source(root, path.parent, entry.get('resource') if isinstance(entry, dict) else None)
            if problem:
                severity, message = problem.split(':', 1)
                finding('E_RAW_RESEARCH_SOURCE' if severity == 'error' else 'W_RAW_RESEARCH_SOURCE', path,
                        f'sources[{index}]: {message}', severity)

    try:
        root = discover_repository(args.project)
        raw = root / 'raw'
        okf = scan_okf_version(root) is not None
        if not raw.is_dir():
            raise WikiError('Нет каталога raw/')
        new_layout = raw_new_layout(root)
        units, nonconforming, legacy_units = [], [], []

        def outside(path, folder):
            nonconforming.append(relative_path(path, root))
            if folder:
                nested = []  # Те же единицы, что переносит migrate --raw-layout.
                for sort, entry in walk_raw_folder(path):
                    if sort == 'unit':
                        nested.append(relative_path(entry, root))
                    elif sort == 'symlink':
                        finding('E_RAW_PATH', entry, 'Symlink не проверяется')
                legacy_units.extend(nested)
                finding('E_RAW_LAYOUT', path, f'Папка вне конвенции; ожидается {NEW_UNIT}'
                        + (f'; вложенные единицы не проверены: {", ".join(nested)}; {MOVE_HINT}' if nested else ''))
            else:
                finding('E_RAW_STRAY', path, f'Файл вне единицы; положите его в папку {NEW_UNIT}')

        if args.paths:
            for path in args.paths:
                path = path.absolute()
                units.append(path if path.name == 'README.md' else path / 'README.md')
        elif new_layout:
            for kind in RAW_KINDS:
                if not (raw / kind).is_dir():
                    finding('E_RAW_LAYOUT', raw / kind, f'Нет каталога raw/{kind}/')
            for entry in visible(raw):
                if entry.name in RAW_SERVICE_FILES and not entry.is_dir() and not entry.is_symlink():
                    continue
                if entry.is_symlink():
                    finding('E_RAW_PATH', entry, 'Symlink не проверяется')
                elif entry.is_dir() and entry.name in RAW_KINDS:
                    for item in visible(entry):
                        if item.name in RAW_SERVICE_FILES and not item.is_dir() and not item.is_symlink():
                            continue
                        if item.is_symlink():
                            finding('E_RAW_PATH', item, 'Symlink не проверяется')
                        elif item.is_dir() and raw_unit_name(item.name):
                            units.append(item / 'README.md')
                        else:
                            outside(item, item.is_dir())
                elif entry.is_dir() and raw_unit_name(entry.name):
                    units.append(entry / 'README.md')  # Прежняя раскладка: предупреждение ниже.
                else:
                    outside(entry, entry.is_dir())
        else:
            categories = {}  # Папка верхнего уровня вне раскладки -> единицы внутри неё.
            for sort, entry in walk_legacy_raw(raw):
                top = raw / entry.relative_to(raw).parts[0]
                if sort == 'unit':
                    legacy_units.append(relative_path(entry, root))
                    if entry == top:
                        units.append(entry / 'README.md')
                    else:
                        categories[top].append(legacy_units[-1])
                elif sort == 'folder':
                    categories.setdefault(top, [])
                elif sort == 'symlink':
                    finding('E_RAW_PATH', entry, 'Symlink не проверяется')
                elif entry == top:
                    finding('W_RAW_UNSCANNED', entry, 'Файл вне единицы источника; не проверен', 'warning')
            for folder, nested in categories.items():
                finding('E_RAW_TREE', folder, 'Папка вне раскладки raw/YYYY-MM-DD-slug/; '
                        + (f'вложенные единицы не проверены: {", ".join(nested)}' if nested else 'единиц внутри нет'))
            finding('W_RAW_LEGACY', raw,
                    f'Прежняя раскладка raw/: нет raw/sources/ и raw/research/ (единиц: {len(legacy_units)}); '
                    f'новые единицы — {NEW_UNIT}; {MOVE_HINT}', 'warning')
        if units:
            try:
                import yaml
            except ImportError as error:
                raise WikiError('raw-lint требует PyYAML; установите bin/wiki/requirements.txt') from error
            UniqueSafeLoader = yaml_loader(text_timestamps=False, string_keys=True)
        for path in sorted(set(units)):
            if not path.is_relative_to(raw) or not path.resolve().is_relative_to(raw.resolve()):
                finding('E_RAW_PATH', path, 'Источник вне raw/')
                continue
            if any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(raw)):
                finding('E_RAW_PATH', path, 'Symlink не проверяется')
                continue
            folder = path.parent.relative_to(root).parts
            prefix = raw_unit_prefix(folder)
            if prefix != folder:
                if new_layout:
                    finding('E_RAW_LAYOUT', path, f'Ожидается README.md в {NEW_UNIT}')
                else:
                    finding('E_RAW_TREE', path, 'Ожидается raw/YYYY-MM-DD-slug/README.md; существующий корпус не мигрируется')
                continue
            research = len(prefix) == 3 and prefix[1] == 'research'
            if len(prefix) == 2 and new_layout:
                legacy_units.append(relative_path(path.parent, root))
                finding('W_RAW_LEGACY', path.parent,
                        f'Единица в прежней раскладке; перенесите её в raw/sources/; {MOVE_HINT}', 'warning')
            if not path.is_file():
                finding('E_RAW_ROOT', path, 'Нет README.md исследования' if research else 'Нет README.md источника')
                continue
            checked.append(relative_path(path, root))
            lines = path.read_text(encoding='utf-8').splitlines()
            try:
                if not lines or lines[0] != '---':
                    raise ValueError('Нет YAML frontmatter')
                end = lines.index('---', 1)
                metadata = yaml.load('\n'.join(lines[1:end]), Loader=UniqueSafeLoader)
                if not isinstance(metadata, dict):
                    raise ValueError('Метаданные должны быть объектом')
            except (ValueError, yaml.YAMLError) as error:
                finding('E_RAW_YAML', path, str(error))
                continue
            if research:
                check_research(path, metadata)
                continue
            if okf and 'sources' in metadata and 'source' not in metadata:
                sources = metadata['sources']
                entries = sources if isinstance(sources, list) else [sources]
                if not any(isinstance(entry, dict) and isinstance(entry.get('resource'), str)
                           and entry['resource'].strip() for entry in entries):
                    finding('E_RAW_SOURCE', path, 'Нужен sources[].resource (или source): URL или описание '
                                                  'происхождения')
            elif not isinstance(metadata.get('source'), str) or not metadata['source'].strip():
                finding('E_RAW_SOURCE', path, 'Нужно непустое source: URL или описание происхождения'
                        + ('; в режиме OKF — sources[].resource' if okf else ''))
            if okf and (not isinstance(metadata.get('type'), str) or not metadata['type'].strip()):
                finding('W_RAW_TYPE', path, 'Нет type; для единицы raw в режиме OKF — type: Source', 'warning')
            # Ключ расширения по SPEC OKF §4.1; прежний retrieved читается, в режиме OKF — с предупреждением.
            if okf and LEGACY_RETRIEVED in metadata:
                finding('W_RAW_X_PREFIX', path,
                        (f'Есть и {LEGACY_RETRIEVED}, и {RETRIEVED}; оставьте {RETRIEVED}'
                         if RETRIEVED in metadata else
                         f'{LEGACY_RETRIEVED} без префикса x- (сведение I203 okf-lint); переименуйте в '
                         f'{RETRIEVED}: bin/wiki/migrate --raw'), 'warning')
            retrieved = str(metadata.get(RETRIEVED, metadata.get(LEGACY_RETRIEVED, '')))
            try:
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', retrieved):
                    raise ValueError()
                date.fromisoformat(retrieved)
            except ValueError:
                finding('E_RAW_DATE', path, f'{RETRIEVED} (или прежний {LEGACY_RETRIEVED}): '
                                            'реальная дата YYYY-MM-DD')
        errors = sum(f['severity'] == 'error' for f in findings)
        report = {'checked': checked, 'findings': findings,
                  'summary': {'checked': len(checked), 'errors': errors, 'warnings': len(findings) - errors},
                  'layout': {'scheme': 'sources-research' if new_layout else 'legacy',
                             'nonconforming': nonconforming, 'legacy_units': sorted(set(legacy_units))}}
        code = 1 if errors else 0
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        report = {'error': str(error), 'checked': checked, 'findings': findings}
        code = 2
    report['limitations'] = ['Проверены только локальные envelopes; содержимое источников, свежесть и внешние URL не проверены.']
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else
          '\n'.join([f"{f['code']} {f['path']}: {f['message']}" for f in findings]
                    + [str(report.get('error', report.get('summary')))]))
    return code
