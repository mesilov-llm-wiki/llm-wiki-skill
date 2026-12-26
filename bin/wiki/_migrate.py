"""Phase 1 of the move to OKF 0.3: a plan by default, a recoverable write on request.

The migrator edits text line by line and never re-serializes YAML. It does not
write generated, verified or stale_after: who checked old pages, and when, is
unknown. Places it cannot fix mechanically block the whole write. Before a
write the originals are copied to a backup, unless git already holds them.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from _core import WikiError, discover_repository, raw_unit_prefix, without_code_lines
from _frontmatter import BOM, FrontmatterError, scan_okf_version, split_frontmatter
from _okf import bundle_files
from _raw import OLD_RETRIEVED, RETRIEVED

OKF_VERSION = '0.3'
RAW_GUIDES = ('raw/README.md', 'raw/sources/README.md')
COMMAND = 'bin/wiki/migrate'
GUIDE_URL = 'https://github.com/mesilov/llm-wiki-skill/blob/main/docs/migration-0.3.0.md'
LOG_NOTE = ('{name}: после записи обработайте журнал — мигратор меняет только заголовки и порядок; '
            'записи приведите к правилам журнала и уберите технический шум (порядок миграции для агента, шаг 7)')
BACKUPS = '.wiki-kit-backups'
ROOT_INDEX_BODY = ['# Wiki', '',
                   '* [Знания](knowledge/index.md) — страницы знаний, глоссарий и журнал.',
                   '* [Первичные материалы](raw/README.md) — источники с датой получения.']
LEGACY_LOG_PREAMBLE = [
    'Добавляйте датированные записи при значимом изменении понимания: что изменилось,',
    'почему, на основании какого evidence и какие страницы затронуты. Новые записи',
    'добавляются в конец; смысл прежних записей не переписывается, но их ссылки',
    'исправляются при переносе страниц.']
NEW_LOG_PREAMBLE = [
    'Добавляйте записи при значимом изменении понимания: что изменилось, почему,',
    'на основании какого evidence и какие страницы затронуты. Заголовок записи —',
    'только дата `## YYYY-MM-DD`; новые даты идут сверху. Смысл прежних записей',
    'не переписывается, но их ссылки исправляются при переносе страниц. Формат',
    'записи описан в правилах журнала набора llm-wiki.']
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
ENTRY_RE = re.compile(r'^## (\d{4}-\d{2}-\d{2})(?:[ \t]*(?:—|–|-|:)?[ \t]*(.*?))?[ \t]*$')
H1_RE = re.compile(r'^ {0,3}#[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$')
FENCE_RE = re.compile(r'^ {0,3}(`{3,}|~{3,})')


@dataclass
class Step:
    path: str
    action: str
    changes: list[str]


@dataclass
class Blocker:
    path: str
    line: int | None
    code: str
    message: str


@dataclass
class Plan:
    steps: list[Step] = field(default_factory=list)
    blockers: list[Blocker] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    contents: dict[str, tuple[bytes, int]] = field(default_factory=dict)
    originals: dict[str, tuple[bytes, int] | None] = field(default_factory=dict)


def migration_hint(root: Path) -> str | None:
    """One line about the available migration, or None (stdlib only)."""
    if not (root / 'knowledge').is_dir() or scan_okf_version(root) is not None:
        return None
    return (f'Wiki не переведена на OKF {OKF_VERSION}. Миграция доступна: {COMMAND} '
            f'(без флагов — только план). Руководство: {GUIDE_URL}')


class Text:
    """A file split on \\n only. Each line keeps its own \\r, so mixed line
    endings and characters such as U+2028 or form feed stay as they are."""

    def __init__(self, raw: str):
        self.bom = raw.startswith(BOM)
        body = raw[1:] if self.bom else raw
        self.lines = body.split('\n')
        self.final_newline = body.endswith('\n')
        if self.final_newline:
            self.lines.pop()
        self.cr = '\r' if self.lines and self.lines[0].endswith('\r') else ''

    def new(self, line: str) -> str:
        return line + self.cr

    def front_end(self) -> int | None:
        """Index of the closing --- line, or None without a frontmatter block."""
        if not self.lines or bare(self.lines[0]) != '---':
            return None
        return next((i for i in range(1, len(self.lines)) if bare(self.lines[i]) == '---'), None)

    def render(self, lines: list[str]) -> str:
        text = '\n'.join(lines)
        if self.final_newline:
            text += '\n'
        elif lines != self.lines:
            text += self.cr + '\n'
        return (BOM if self.bom else '') + text


def bare(line: str) -> str:
    return line[:-1] if line.endswith('\r') else line


def relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def starts_with_frontmatter(lines: list[str]) -> bool:
    return bool(lines) and bare(lines[0]) == '---'


def fenced_flags(lines: list[str]) -> list[bool]:
    """True for lines inside or delimiting a fenced code block."""
    return fence_state(lines)[0]


def fence_state(lines: list[str]) -> tuple[list[bool], int | None]:
    """Fenced-line flags and the index of the opening line of an unclosed fence, if any."""
    flags, fence, opened = [], None, None
    for index, line in enumerate(lines):
        match = FENCE_RE.match(line)
        if fence is None:
            if match:
                fence, opened = match.group(1), index
                flags.append(True)
                continue
            flags.append(False)
        else:
            flags.append(True)
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence) \
                    and not line.strip()[len(match.group(1)):].strip():
                fence = None
    return flags, (opened if fence is not None else None)


def valid_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def page_title(lines: list[str], start: int) -> str | None:
    visible = without_code_lines('\n'.join(bare(line) for line in lines[start:]), preserve_inline=True)
    for line in visible:
        match = H1_RE.match(line)
        if match:
            return match.group(1).strip()
    return None


def front_insert(text: Text, additions: list[str]) -> list[str]:
    added = [text.new(line) for line in additions]
    end = text.front_end()
    if end is not None:
        return text.lines[:end] + added + text.lines[end:]
    return [text.new('---'), *added, text.new('---'), *text.lines]


class Planner:
    def __init__(self, root: Path, include_raw: bool):
        self.root = root
        self.include_raw = include_raw
        self.plan = Plan()
        self.logs_with_entries: list[str] = []

    def block(self, path: Path, line, code: str, message: str) -> None:
        self.plan.blockers.append(Blocker(relative(self.root, path), line, code, message))

    def change(self, path: Path, action: str, changes: list[str], text: str, mode: int,
               expected: dict | None = None) -> None:
        """Record a change; with `expected`, the edited frontmatter must parse to it."""
        if expected is not None:
            try:
                actual = split_frontmatter(text).data
            except FrontmatterError:
                actual = None
            if actual != expected:
                self.block(path, 1, 'M_FRONTMATTER_LAYOUT',
                           'frontmatter записан нестандартно (отступ, flow-стиль или особые символы); '
                           'добавьте вручную: ' + '; '.join(changes))
                return
        name = relative(self.root, path)
        self.plan.steps.append(Step(name, action, changes))
        self.plan.contents[name] = (text.encode('utf-8'), mode)

    def run(self) -> Plan:
        files = bundle_files(self.root)  # Attachments in raw/ are material and are never read.
        index = self.root / 'index.md'
        if not index.exists() and not index.is_symlink():
            self.create_index()
        for path in files:
            name = relative(self.root, path)
            if path.is_symlink():
                self.block(path, None, 'M_SYMLINK', 'symlink: мигратор не пишет и не читает через ссылки')
                continue
            try:
                data = path.read_bytes()
                raw = data.decode('utf-8')
            except UnicodeError:
                self.block(path, None, 'M_ENCODING', 'файл не в UTF-8; validate.py на нём падает')
                continue
            text = Text(raw)
            mode = stat.S_IMODE(path.stat().st_mode)
            self.plan.originals[name] = (data, mode)
            top = path.parent == self.root
            if path.name == 'index.md':
                if top:
                    self.root_index(path, text, mode)
                elif starts_with_frontmatter(text.lines):
                    self.block(path, 1, 'M_RESERVED_FRONTMATTER',
                               'у вложенного index.md не может быть frontmatter (SPEC §8)')
            elif path.name == 'log.md':
                self.log(path, text, mode, writable=not name.startswith('raw/'))
            else:
                front = self.frontmatter(path, raw)
                if front is None:
                    continue
                if name.startswith('knowledge/'):
                    self.page(path, text, front, mode)
                elif self.include_raw and self.is_unit(path):
                    self.raw_unit(path, text, front, mode)
                elif self.include_raw and name in RAW_GUIDES:
                    self.raw_guide(path, text, mode)
        self.plan.steps.sort(key=lambda step: step.path)
        self.plan.blockers.sort(key=lambda b: (b.path, b.line or 0, b.code))
        if self.plan.steps:
            # Мигратор меняет в журнале только заголовки и порядок; содержание записей приводит агент.
            self.plan.notes.extend(LOG_NOTE.format(name=name) for name in sorted(self.logs_with_entries))
        return self.plan

    def frontmatter(self, path: Path, raw: str):
        try:
            return split_frontmatter(raw)
        except FrontmatterError as error:
            self.block(path, error.line, 'M_FRONTMATTER', f'frontmatter не разбирается: {error}')
            return None

    def is_unit(self, path: Path) -> bool:
        """README.md of a source unit: raw/sources/DATE-slug/ or, before 0.4, raw/DATE-slug/.

        Research units are written by the current skills in their final form."""
        parts = path.relative_to(self.root).parts
        prefix = raw_unit_prefix(parts)
        return (prefix is not None and parts == (*prefix, 'README.md')
                and (len(prefix) == 2 or prefix[1] == 'sources'))

    def create_index(self) -> None:
        body = [line for line in ROOT_INDEX_BODY
                if 'knowledge/index.md' not in line or (self.root / 'knowledge/index.md').is_file()]
        body = [line for line in body if 'raw/README.md' not in line or (self.root / 'raw/README.md').is_file()]
        lines = ['---', f'okf_version: "{OKF_VERSION}"', '---', *body]
        self.plan.originals['index.md'] = None
        self.change(self.root / 'index.md', 'create', [f'okf_version: "{OKF_VERSION}"'],
                    '\n'.join(lines) + '\n', 0o644)

    def root_index(self, path: Path, text: Text, mode: int) -> None:
        front = self.frontmatter(path, text.render(text.lines))
        if front is None:
            return
        if scan_okf_version(self.root) is not None:
            return  # The same signal every command uses to switch OKF mode on.
        if front.present and 'okf_version' in front.data:
            self.block(path, 1, 'M_OKF_VERSION', 'okf_version пуст или записан в форме, которую команды набора '
                       f'не распознают; запишите одной строкой okf_version: "{OKF_VERSION}"')
            return
        lines = front_insert(text, [f'okf_version: "{OKF_VERSION}"'])
        self.change(path, 'modify', [f'добавить okf_version: "{OKF_VERSION}"'], text.render(lines), mode,
                    expected={**front.data, 'okf_version': OKF_VERSION})

    def page(self, path: Path, text: Text, front, mode: int) -> None:
        additions, changes, expected = [], [], dict(front.data)
        name = relative(self.root, path)
        end = text.front_end()
        if 'title' not in front.data:
            title = page_title(text.lines, end + 1 if end is not None else 0)
            if title:
                additions.append('title: ' + json.dumps(title, ensure_ascii=False))
                changes.append(f'title из H1: {title}')
                expected['title'] = title
        if 'type' not in front.data:
            additions.append('type: Page')
            changes.append('type: Page')
            expected['type'] = 'Page'
        elif not isinstance(front.data['type'], str) or not front.data['type'].strip():
            self.plan.notes.append(f'{name}: пустой type не изменён; заполните его (meta-lint W_META_TYPE)')
        if additions:
            self.change(path, 'modify', changes, text.render(front_insert(text, additions)), mode,
                        expected=expected)

    def raw_unit(self, path: Path, text: Text, front, mode: int) -> None:
        if not front.present:
            self.plan.notes.append(f'{relative(self.root, path)}: нет frontmatter; см. raw-lint')
            return
        lines = list(text.lines)
        changes = []
        data = front.data
        expected = dict(data)
        end = text.front_end() or 0
        if 'source' in data and 'sources' not in data:
            index = next((i for i in range(1, end) if re.match(r'^source:', lines[i])), None)
            value = bare(lines[index])[len('source:'):].strip() if index is not None else ''
            continuation = index is not None and index + 1 < end and lines[index + 1][:1] in (' ', '\t')
            if index is None or not value or value[0] in '|>' or continuation:
                self.block(path, (index or 0) + 1, 'M_RAW_SOURCE',
                           'source не однострочный; перенесите его в sources[].resource вручную')
                return
            lines[index:index + 1] = [text.new('sources:'), text.new(f'  - resource: {value}')]
            changes.append('source → sources[].resource')
            expected.pop('source')
            expected['sources'] = [{'resource': data['source']}]
        elif 'source' in data:
            self.plan.notes.append(f'{relative(self.root, path)}: есть и source, и sources; не изменено')
        old = [key for key in OLD_RETRIEVED if key in data]
        if old:
            values = {str(data[key]) for key in (RETRIEVED, *old) if key in data}
            if len(values) > 1:
                self.block(path, 1, 'M_RAW_RETRIEVED',
                           f'разные даты в {", ".join(key for key in (RETRIEVED, *old) if key in data)}; '
                           f'оставьте одну в {RETRIEVED}')
                return
            for key in old:
                stop = end + len(lines) - len(text.lines)  # Правки выше могли сдвинуть строки.
                index = next((i for i in range(1, stop) if re.match(rf'^{re.escape(key)}:', lines[i])), None)
                if index is None:
                    self.block(path, 1, 'M_RAW_RETRIEVED',
                               f'{key} записан нестандартно; переименуйте его в {RETRIEVED} вручную')
                    return
                expected.pop(key)
                if RETRIEVED in expected:
                    del lines[index]
                    changes.append(f'{key} удалён: та же дата есть в {RETRIEVED}')
                    continue
                lines[index] = text.new(RETRIEVED + bare(lines[index])[len(key):])
                changes.append(f'{key} → {RETRIEVED}')
                expected[RETRIEVED] = data[key]
        if 'type' not in data:
            end += len(lines) - len(text.lines)
            lines[end:end] = [text.new('type: Source')]
            changes.append('type: Source')
            expected['type'] = 'Source'
        if changes:
            self.change(path, 'modify', changes, text.render(lines), mode, expected=expected)

    def raw_guide(self, path: Path, text: Text, mode: int) -> None:
        """README files of raw/ tell people which key to write; keep them in step with the units."""
        lines = list(text.lines)
        for key in OLD_RETRIEVED:
            lines = [line.replace(f'`{key}`', f'`{RETRIEVED}`') for line in lines]
        if lines != list(text.lines):
            self.change(path, 'modify', [f'имя ключа в правилах → {RETRIEVED}'], text.render(lines), mode)

    def log(self, path: Path, text: Text, mode: int, writable: bool) -> None:
        lines = text.lines
        if starts_with_frontmatter(lines):
            self.block(path, 1, 'M_RESERVED_FRONTMATTER', 'у log.md не может быть frontmatter (SPEC §9)')
            return
        fenced, unclosed = fence_state(lines)
        if unclosed is not None:
            # Every later heading would look like code, and the entries would be dropped as an example.
            self.block(path, unclosed + 1, 'M_LOG_FENCE', 'блок кода не закрыт до конца журнала')
            return
        first = next((i for i, line in enumerate(lines) if line.startswith('## ') and not fenced[i]), len(lines))
        blocked = False
        for number, line in enumerate(lines, start=1):
            if not line.startswith('## '):
                continue
            heading = line[3:].strip()
            if DATE_RE.match(heading) and valid_date(heading):
                continue
            entry = ENTRY_RE.match(bare(line))
            if fenced[number - 1]:
                if number - 1 < first and writable:
                    continue  # A format example in the preamble is removed below.
                message = 'строка «## » внутри блока кода: validate.py считает её заголовком журнала'
            elif writable and entry and valid_date(entry.group(1)):
                continue
            else:
                message = f'заголовок журнала без даты YYYY-MM-DD: {heading!r}'
            self.block(path, number, 'M_LOG_HEADING', message)
            blocked = True
        if blocked or not writable:
            return
        changes = []
        preamble = self.log_preamble(lines[:first], changes, relative(self.root, path), text)
        entries = []
        for i in range(first, len(lines)):
            if lines[i].startswith('## ') and not fenced[i]:
                entries.append([lines[i]])
            else:
                entries[-1].append(lines[i])
        if entries:
            self.logs_with_entries.append(relative(self.root, path))
        moved = []
        for entry in entries:
            match = ENTRY_RE.match(bare(entry[0]))
            heading_date, title = match.group(1), match.group(2)
            if title:
                body = entry[1:]
                entry[:] = ([text.new(f'## {heading_date}'), text.new(''), text.new(f'**{title}**')]
                            + ([text.new('')] if body and body[0].strip() else []) + body)
                moved.append(heading_date)
        if moved:
            changes.append('название записи перенесено в текст: ' + ', '.join(moved))
        dates = [e[0][3:13] for e in entries]
        if dates != sorted(dates, reverse=True):
            # Журнал вели дописыванием в конец: поздняя запись новее, в том числе внутри одной даты.
            entries = sorted(reversed(entries), key=lambda e: e[0][3:13], reverse=True)
            changes.append('новые даты сверху')
        ordered, merged = [], []
        for entry in entries:
            if ordered and ordered[-1][0][3:13] == entry[0][3:13]:
                section = ordered[-1]
                while section and not section[-1].strip():
                    section.pop()
                body = entry[1:]
                while body and not body[0].strip():
                    body.pop(0)
                section.extend([text.new('')] + body)
                if entry[0][3:13] not in merged:
                    merged.append(entry[0][3:13])
            else:
                ordered.append(list(entry))
        if merged:
            changes.append('разделы одной даты объединены: ' + ', '.join(merged))
        if not changes:
            return
        result = list(preamble)
        for entry in ordered:
            while result and not result[-1].strip():
                result.pop()
            body = list(entry)
            while body and not body[-1].strip():
                body.pop()
            result.extend([text.new('')] + body if result else body)
        self.change(path, 'modify', changes, text.render(result), mode)

    def log_preamble(self, lines: list[str], changes: list[str], name: str, text: Text) -> list[str]:
        fenced = fenced_flags(lines)
        drop = set()
        i = 0
        while i < len(lines):
            if fenced[i]:
                j = i
                while j < len(lines) and fenced[j]:
                    j += 1
                if any(line.startswith('## ') for line in lines[i:j]):
                    drop.update(range(i, j))
                    k = i - 1
                    while k >= 0 and not lines[k].strip():
                        k -= 1
                    if k >= 0 and lines[k].rstrip().endswith(':'):
                        drop.update(range(k, i))
                i = j
            else:
                i += 1
        result, dropped = [], False
        for i, line in enumerate(lines):
            if i in drop:
                dropped = True
                continue
            if dropped and not line.strip() and result and not result[-1].strip():
                continue  # Keep a single blank line where the example was.
            result.append(line)
            dropped = dropped and not line.strip()
        if drop:
            changes.append('удалён пример формата записи')
        for start in range(len(result)):
            if [bare(line) for line in result[start:start + len(LEGACY_LOG_PREAMBLE)]] == LEGACY_LOG_PREAMBLE:
                result[start:start + len(LEGACY_LOG_PREAMBLE)] = [text.new(line) for line in NEW_LOG_PREAMBLE]
                changes.append('вводный текст шаблона 0.2.0 заменён текстом 0.3.0')
                break
        else:
            if any(line.strip() and not line.startswith('#') for line in result) and \
                    not any(NEW_LOG_PREAMBLE[0] == bare(line) for line in result):
                self.plan.notes.append(f'{name}: проверьте вводный текст журнала — новые даты теперь сверху')
        return result


def plan_migration(root: Path, *, include_raw: bool = False) -> Plan:
    import yaml  # noqa: F401  (fail early, before any reading)
    return Planner(root, include_raw).run()


def run_git(root: Path, *args: str) -> str | None:
    """Output of a read-only git command in `root`; None if git or the repository is unavailable."""
    try:
        done = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, check=False,
                              env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def git_restore_point(root: Path, plan: Plan) -> dict | None:
    """The commit that already holds every file the plan modifies, or None.

    None means git cannot restore the originals: no repository, no commit, or a
    file of the plan is untracked, ignored or has uncommitted changes."""
    if (run_git(root, 'rev-parse', '--is-inside-work-tree') or '').strip() != 'true':
        return None
    commit = (run_git(root, 'rev-parse', '--short', 'HEAD') or '').strip()
    if not commit:
        return None
    existing = [name for name, original in plan.originals.items() if original is not None]
    if existing:
        status = run_git(root, 'status', '--porcelain', '--ignored', '--', *existing)
        if status is None or status.strip():
            return None
    branch = (run_git(root, 'symbolic-ref', '--quiet', '--short', 'HEAD') or '').strip()
    return {'branch': branch or None, 'commit': commit}


def apply_migration(root: Path, plan: Plan) -> Path | None:
    """Write the plan. Returns the backup directory, or None when git holds the originals."""
    from _kit import check_destination
    from _update import atomic_write

    if plan.blockers:
        raise ValueError('Есть неисправимые места; запись отменена')
    originals: dict[str, tuple[bytes, int] | None] = {}
    for name in plan.contents:
        target = root / name
        check_destination(target, root)
        originals[name] = ((target.read_bytes(), stat.S_IMODE(target.stat().st_mode))
                           if target.exists() else None)
        # The plan was computed from what the planner read; refuse a newer edit.
        if originals[name] != plan.originals.get(name):
            raise ValueError(f'Файл изменился после составления плана: {name}; '
                             'запустите миграцию заново')
    backup = None
    if git_restore_point(root, plan) is None:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = root / BACKUPS / f'migrate-{stamp}-{uuid4().hex[:8]}'
        check_destination(backup, root)
        (backup / 'files').mkdir(parents=True)
        for name, original in originals.items():
            if original is not None:
                target = backup / 'files' / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(original[0])
                target.chmod(original[1])
        meta = {'okf_version': OKF_VERSION, 'created': sorted(n for n, o in originals.items() if o is None),
                'modified': sorted(n for n, o in originals.items() if o is not None)}
        (backup / 'migration.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n',
                                               encoding='utf-8')
    completed = []
    try:
        for name, desired in plan.contents.items():
            target = root / name
            current = (target.read_bytes(), stat.S_IMODE(target.stat().st_mode)) if target.exists() else None
            if current != originals[name]:
                raise ValueError(f'Файл изменился во время подготовки: {name}')
        for name, desired in plan.contents.items():
            completed.append(name)
            atomic_write(root / name, *desired)
    except (OSError, ValueError) as error:
        for name in reversed(completed):
            original = originals[name]
            try:
                if original is None:
                    (root / name).unlink(missing_ok=True)
                else:
                    atomic_write(root / name, *original)
            except OSError:
                pass
        kept = f'backup: {backup}' if backup else 'исходные версии — в git'
        raise ValueError(f'Миграция не выполнена: {error}; {kept}') from error
    return backup


def render_plan(root: Path, plan: Plan) -> list[str]:
    lines = [f'План миграции на OKF {OKF_VERSION}: {root}']
    for step in plan.steps:
        verb = 'создать' if step.action == 'create' else 'изменить'
        lines.append(f'  {verb} {step.path}: ' + '; '.join(step.changes))
    if plan.blockers:
        lines.append('Неисправимые места; исправьте вручную, иначе запись невозможна:')
        for b in plan.blockers:
            location = f'{b.path}:{b.line}' if b.line else b.path
            lines.append(f'  {b.code} {location}: {b.message}')
    lines.extend(f'Заметка: {note}' for note in plan.notes)
    return lines


def render_restore(git: dict | None, *, in_repository: bool) -> str:
    if git:
        place = f'ветка {git["branch"]}' if git['branch'] else 'HEAD без ветки'
        return (f'Wiki под git ({place}, коммит {git["commit"]}): backup не создаётся, откат — средствами git. '
                'Ведите миграцию в отдельной ветке.')
    if in_repository:
        return ('Wiki под git, но часть файлов плана не закоммичена: перед записью будет создан backup. '
                'Чтобы обойтись без него, закоммитьте их.')
    return f'Перед записью будет создан backup в {BACKUPS}/.'


def layout_main(root: Path, args) -> int:
    from _layout import apply_layout, plan_layout, render_layout

    research = [Path(os.path.normpath(item)).as_posix().rstrip('/') for item in args.research]
    plan = plan_layout(root, research)
    result = {'mode': 'raw-layout', **plan.public(), 'written': False, 'backup': None, 'git': None}
    lines = render_layout(root, plan)
    in_repository = run_git(root, 'rev-parse', '--is-inside-work-tree') is not None
    git = None
    if in_repository and (run_git(root, 'rev-parse', '--short', 'HEAD') or '').strip():
        status = run_git(root, 'status', '--porcelain', '--ignored', '--', 'raw', 'knowledge', 'index.md', 'log.md')
        if status is not None and not status.strip():
            git = {'branch': (run_git(root, 'symbolic-ref', '--quiet', '--short', 'HEAD') or '').strip() or None,
                   'commit': (run_git(root, 'rev-parse', '--short', 'HEAD') or '').strip()}
    if plan.empty and not plan.blockers:
        lines = ['Изменений нет: raw уже в раскладке sources/research.'] + lines[1:]
    elif args.write and plan.blockers:
        lines.append('Запись отменена: сначала исправьте неисправимые места.')
    elif args.write:
        backup = apply_layout(root, plan, backup_needed=git is None)
        result.update(written=True, backup=backup.relative_to(root).as_posix() if backup else None,
                      git=None if backup else git)
        kept = (f'Backup: {result["backup"]}' if backup
                else f'Backup не создан: исходные версии — в git, коммит {git["commit"]}')
        lines += [f'Перенесено единиц: {len(plan.moves)}, изменено файлов: {len(plan.edits)}. {kept}',
                  'Проверка: bin/wiki/raw-lint, bin/wiki/lint --dry-run; в режиме OKF — bin/wiki/okf-lint '
                  'и bin/wiki/meta-lint.']
    else:
        result['git'] = git
        if git:
            place = f'ветка {git["branch"]}' if git['branch'] else 'HEAD без ветки'
            lines.append(f'Wiki под git ({place}, коммит {git["commit"]}): backup не создаётся, откат — '
                         'средствами git. Ведите перенос в отдельной ветке.')
        else:
            lines.append('Перед записью будет создан backup изменяемых файлов в .wiki-kit-backups/ '
                         + ('(часть raw/ или knowledge/ не закоммичена).' if in_repository else
                            '(wiki не под git).'))
        lines.append(f'Ничего не записано. Запись: {COMMAND} --raw-layout --write'
                     + ''.join(f' --research {item}' for item in research) + '.')
    lines.append(f'Итог: единиц к переносу {len(plan.moves)}, файлов к изменению {len(plan.edits)}, '
                 f'неисправимых мест {len(plan.blockers)}, записано {"да" if result["written"] else "нет"}.')
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else '\n'.join(lines))
    return 1 if plan.blockers else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Фаза 1 перевода wiki на OKF 0.3. Без --write только показывает план.')
    parser.add_argument('--project', type=Path, help='корень корпуса с raw/ и knowledge/')
    parser.add_argument('--raw', action='store_true', help='также frontmatter единиц raw (материал не меняется)')
    parser.add_argument('--write', action='store_true', help='записать изменения; backup делается, если исходные версии не хранит git')
    parser.add_argument('--raw-layout', action='store_true',
                        help='перенести единицы raw в raw/sources/ и raw/research/, в том числе из папок тем '
                             'внутри этих разделов, и исправить ссылки на них (вместо перевода на OKF)')
    parser.add_argument('--research', action='append', default=[], metavar='ЕДИНИЦА',
                        help='с --raw-layout: единица вне раскладки, например raw/2026-01-01-slug, '
                             'которая переносится в raw/research/; можно повторять. Единицы из папок '
                             'внутри raw/research/ остаются в этом разделе без флага')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    if args.raw_layout and args.raw:
        parser.error('--raw-layout и --raw выполняются отдельными запусками')
    if args.research and not args.raw_layout:
        parser.error('--research работает только с --raw-layout')
    try:
        try:
            import yaml  # noqa: F401
        except ImportError as error:
            raise WikiError('migrate требует PyYAML; установите bin/wiki/requirements.txt') from error
        root = discover_repository(args.project)
        if args.raw_layout:
            return layout_main(root, args)
        plan = plan_migration(root, include_raw=args.raw)
        result = {'okf_version': scan_okf_version(root), 'steps': [asdict(s) for s in plan.steps],
                  'blockers': [asdict(b) for b in plan.blockers], 'notes': plan.notes,
                  'written': False, 'backup': None, 'git': None, 'phase2_pages': None}
        lines = render_plan(root, plan)
        code = 1 if plan.blockers else 0
        if not plan.steps and not plan.blockers:
            lines = [f'Изменений нет: фаза 1 перевода на OKF {OKF_VERSION} уже выполнена.'] + lines[1:]
        if args.write and plan.steps and not plan.blockers:
            from _meta import meta_report
            git = git_restore_point(root, plan)
            backup = apply_migration(root, plan)
            pages = meta_report(root)['summary']['pages_with_findings']
            result.update(written=True, backup=backup.relative_to(root).as_posix() if backup else None,
                          git=None if backup else git, phase2_pages=pages, okf_version=scan_okf_version(root))
            kept = (f'Backup: {result["backup"]}' if backup
                    else f'Backup не создан: исходные версии — в git, коммит {git["commit"]}')
            lines += [f'Записано файлов: {len(plan.steps)}. {kept}',
                      'Проверка: bin/wiki/lint и bin/wiki/okf-lint.',
                      f'Фаза 2: страниц с пробелами в метаданных — {pages}; список: bin/wiki/meta-lint.']
        elif args.write and plan.blockers:
            lines.append('Запись отменена: сначала исправьте неисправимые места.')
        elif plan.steps:
            result['git'] = git_restore_point(root, plan)
            lines.append(render_restore(result['git'], in_repository=run_git(
                root, 'rev-parse', '--is-inside-work-tree') is not None))
            lines.append(f'Ничего не записано. Запись: {COMMAND} --write'
                         + (' --raw' if args.raw else '') + f'. Руководство: {GUIDE_URL}')
        lines.append(f'Итог: файлов к изменению {len(plan.steps)}, неисправимых мест {len(plan.blockers)}, '
                     f'записано {"да" if result["written"] else "нет"}.')
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else '\n'.join(lines))
        return code
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        if args.json:
            print(json.dumps({'error': str(error)}, ensure_ascii=False))
        else:
            print(f'Ошибка wiki-инструмента: {error}', file=sys.stderr)
        return 2
