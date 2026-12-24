"""Local wiki link checks; adapted from the PDLC donor (MIT)."""
from __future__ import annotations

import json

import os

import re

import sys

import unicodedata

from dataclasses import dataclass

from datetime import date

from pathlib import Path

from urllib.parse import unquote, urlsplit

from _frontmatter import scan_okf_version, scan_scalar, starts_with_frontmatter

# A destination in angle brackets may contain ")" (CommonMark), so it is
# matched as a separate alternative before the plain form.
LINK_RE = re.compile(r"!?\[[^\]]*\]\([ \t]*(<[^<>\n]*>[^)\n]*|[^)\n]+)\)")

REFERENCE_DEFINITION_RE = re.compile(r"^ {0,3}\[((?:\\.|[^\]\\])+)\]:[ \t]*(.+)$")

REFERENCE_LINK_RE = re.compile(
    r"(?<!\\)!?\[((?:\\.|[^\]\\\n])+)\](?:[ \t]*\[((?:\\.|[^\]\\\n])*)\])?"
)

INLINE_CODE_RE = re.compile(r"(`+)(.*?)\1")

WINDOWS_ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[\\/]")

FENCE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")

RAW_KINDS = ('sources', 'research')  # raw/sources/ — материалы, raw/research/ — исследования (issue #60).
RAW_SERVICE_FILES = ('README.md', 'index.md')  # Файлы, разрешённые в raw/ и в raw/<вид>/ вне единиц.
RAW_UNIT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})-[a-z0-9]+(?:-[a-z0-9]+)*")


def raw_unit_name(name: str) -> bool:
    """Имя папки единицы raw: YYYY-MM-DD-slug с реальной датой."""
    match = RAW_UNIT_RE.fullmatch(name)
    if not match:
        return False
    try:
        date.fromisoformat(match[1])
    except ValueError:
        return False
    return True


def raw_unit_prefix(parts: tuple[str, ...]) -> tuple[str, ...] | None:
    """Части пути папки единицы raw, в которой лежит путь, или None.

    parts — путь относительно корня корпуса. Новая раскладка —
    raw/sources/YYYY-MM-DD-slug/ и raw/research/YYYY-MM-DD-slug/; прежняя,
    версий 0.1–0.3, — raw/YYYY-MM-DD-slug/."""
    if len(parts) >= 3 and parts[0] == 'raw' and parts[1] in RAW_KINDS and raw_unit_name(parts[2]):
        return parts[:3]
    if len(parts) >= 2 and parts[0] == 'raw' and raw_unit_name(parts[1]):
        return parts[:2]
    return None


def raw_new_layout(root: Path) -> bool:
    """Корпус перешёл на раскладку raw/sources/ и raw/research/."""
    return any((root / 'raw' / kind).is_dir() for kind in RAW_KINDS)


def walk_raw_folder(folder: Path):
    """Обход папки вне раскладки raw/: пары (вид, путь).

    unit — единица; folder — вложенная папка, отдаётся до своего содержимого;
    stray — файл вне единицы; symlink — ссылка, обход по ней не идёт. Скрытые
    имена пропускаются, внутрь единиц обход не заходит."""
    for entry in sorted(folder.iterdir()):
        if entry.name.startswith('.'):
            continue
        if entry.is_symlink():
            yield 'symlink', entry
        elif entry.is_dir():
            if raw_unit_name(entry.name):
                yield 'unit', entry
            else:
                yield 'folder', entry
                yield from walk_raw_folder(entry)
        else:
            yield 'stray', entry


def walk_legacy_raw(raw: Path):
    """Обход raw/ для raw-lint и migrate --raw-layout: пары (вид, путь).

    unit — единица вне раскладки raw/sources/ и raw/research/: в самом raw/,
    в папке категории или в папке темы внутри раздела; folder — папка категории
    или темы, отдаётся до своего содержимого; stray — файл вне единицы; kind —
    raw/sources или raw/research; symlink — ссылка, обход по ней не идёт.
    Скрытые имена и служебные файлы в raw/ пропускаются, внутрь единиц обход не
    заходит. Из раздела отдаются только папки тем с их содержимым: единицы,
    файлы и ссылки уровня раздела проверяет raw-lint."""
    for entry in sorted(raw.iterdir()):
        if entry.name.startswith('.'):
            continue
        if entry.is_symlink():
            yield 'symlink', entry
        elif entry.name in RAW_KINDS:
            yield 'kind', entry
            if entry.is_dir():
                for item in sorted(entry.iterdir()):
                    if (not item.name.startswith('.') and item.is_dir() and not item.is_symlink()
                            and not raw_unit_name(item.name)):
                        yield 'folder', item
                        yield from walk_raw_folder(item)
        elif entry.is_dir():
            if raw_unit_name(entry.name):
                yield 'unit', entry
            else:
                yield 'folder', entry
                yield from walk_raw_folder(entry)
        elif entry.name not in RAW_SERVICE_FILES:
            yield 'stray', entry


class WikiError(RuntimeError):
    """Контролируемая ошибка вызова harness."""

@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    path: Path
    message: str
    line: int | None = None

    def sort_key(self, root: Path) -> tuple[str, str, int, str]:
        return (
            self.severity,
            relative_path(self.path, root),
            self.line or 0,
            self.code,
        )

    def render(self, root: Path) -> str:
        location = relative_path(self.path, root)
        if self.line is not None:
            location = f"{location}:{self.line}"
        label = "ОШИБКА" if self.severity == "error" else "ПРЕДУПРЕЖДЕНИЕ"
        return f"{label} {self.code} {location}: {self.message}"

@dataclass(frozen=True)
class LinkReference:
    source: Path
    line: int
    destination: str
    target: Path | None
    finding: Finding | None

def relative_path(path: Path, root: Path) -> str:
    try:
        return path.absolute().relative_to(root.absolute()).as_posix()
    except ValueError:
        return path.as_posix()

def real_parent(path: Path) -> Path:
    """Absolute `path` with symlinked directories resolved, to compare with a resolved root.

    The last part is kept, so a symlinked file is still seen as itself."""
    absolute = Path(os.path.normpath(path.absolute()))
    return Path(os.path.realpath(absolute.parent)) / absolute.name

def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False

def without_code_lines(text: str, *, preserve_inline: bool = False) -> list[str]:
    result: list[str] = []
    fence_character: str | None = None
    fence_length = 0
    fence_indent = 0
    indented_code = False
    paragraph = False
    list_indents: list[int] = []

    for line in text.splitlines():
        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(' '))
        if fence_character is not None:
            fence = FENCE_RE.match(expanded[fence_indent:] if indent >= fence_indent else expanded)
            if (fence and fence.group(1)[0] == fence_character
                    and len(fence.group(1)) >= fence_length and not fence.group(2).strip()):
                fence_character = None
                fence_length = 0
            result.append('')
            continue

        if not line.strip():
            result.append('')
            paragraph = False
            continue

        # A continuation is indented relative to its list item, not the page.
        # Four spaces can therefore be ordinary list text, rather than code.
        while list_indents and indent < list_indents[-1]:
            list_indents.pop()
        container_indent = list_indents[-1] if list_indents else 0
        if indent - container_indent >= 4 and (indented_code or not paragraph):
            result.append('')
            indented_code = True
            continue
        indented_code = False

        marker = re.match(r"^ *(?:[-+*]|\d{1,9}[.)]) +(?=\S)", expanded)
        if marker and indent - container_indent < 4:
            list_indents.append(marker.end())
            paragraph = True
        content_line = expanded[container_indent:]
        fence = FENCE_RE.match(content_line)
        if fence:
            marker = fence.group(1)
            fence_character = marker[0]
            fence_length = len(marker)
            fence_indent = container_indent
            paragraph = False
            result.append('')
            continue

        # An indented block cannot interrupt a prose paragraph. Headings,
        # reference definitions and separators end that paragraph instead.
        paragraph = not bool(re.match(
            r"^ {0,3}(?:#{1,6}(?:\s|$)|\[[^\]]+\]:|(?:[-*_] *){3,}$)", content_line
        ))
        result.append(line if preserve_inline else INLINE_CODE_RE.sub("", line))

    return result

def link_destination(raw_destination: str) -> str:
    destination = raw_destination.strip()
    if destination.startswith("<") and ">" in destination:
        return destination[1 : destination.index(">")]
    return destination.split(maxsplit=1)[0]

def iter_link_destinations(path: Path, *, okf: bool = False) -> list[tuple[int, str]]:
    return link_destinations_in_text(path.read_text(encoding="utf-8"), okf=okf)

def link_destinations_in_text(text: str, *, okf: bool = False) -> list[tuple[int, str]]:
    destinations: list[tuple[int, str]] = []
    # Definitions retain quoted titles and inline code in file names; usages
    # exclude inline code. Both passes retain the original source line numbers.
    definition_lines = without_code_lines(text, preserve_inline=True)
    definitions: dict[str, str] = {}
    excluded: set[int] = set()
    for line_number, line in enumerate(definition_lines, start=1):
        match = REFERENCE_DEFINITION_RE.match(line)
        # In OKF mode [^id] is a footnote (SPEC 5.1), not a reference link.
        if match and not (okf and match.group(1).startswith("^")):
            label = normalized_reference_label(match.group(1))
            definitions.setdefault(label, link_destination(match.group(2)))
            excluded.add(line_number)
    for line_number, line in enumerate(without_code_lines(text), start=1):
        if line_number in excluded:
            continue
        inline_spans = []
        for match in LINK_RE.finditer(line):
            destinations.append((line_number, link_destination(match.group(1))))
            inline_spans.append(match.span())
        for match in REFERENCE_LINK_RE.finditer(line):
            if any(start < match.end() and match.start() < end for start, end in inline_spans):
                continue
            label = normalized_reference_label(match.group(2) or match.group(1))
            if label in definitions:
                destinations.append((line_number, definitions[label]))
    return destinations

def normalized_reference_label(label: str) -> str:
    label = re.sub(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])", r"\1", label)
    return " ".join(label.casefold().split())

def resolve_link(root: Path, source: Path, line: int, destination: str,
                 *, okf: bool = False) -> LinkReference:
    if not destination or destination.startswith("#"):
        return LinkReference(source, line, destination, None, None)

    # OKF resolves a leading "/" from the bundle root (SPEC 6).
    root_relative = okf and destination.startswith("/") and not destination.startswith("//")
    if (
        (destination.startswith("/") and not root_relative)
        or WINDOWS_ABSOLUTE_RE.match(destination)
    ):
        finding = Finding(
            "error",
            "E_LINK_ABSOLUTE",
            source,
            f"абсолютная локальная ссылка запрещена: {destination}",
            line,
        )
        return LinkReference(source, line, destination, None, finding)

    parsed = urlsplit(destination)
    scheme = parsed.scheme.casefold()
    if (scheme and scheme != "file") or destination.startswith("//"):
        return LinkReference(source, line, destination, None, None)

    if scheme == "file":
        finding = Finding(
            "error",
            "E_LINK_ABSOLUTE",
            source,
            f"абсолютная локальная ссылка запрещена: {destination}",
            line,
        )
        return LinkReference(source, line, destination, None, finding)

    target_text = unquote(parsed.path).replace("\\ ", " ")
    if not target_text:
        return LinkReference(source, line, destination, None, None)

    candidate = root / target_text.lstrip("/") if root_relative else source.parent / target_text
    resolved_root = root.resolve()
    resolved_target = candidate.resolve(strict=False)
    if not is_within(resolved_target, resolved_root):
        finding = Finding(
            "error",
            "E_LINK_ESCAPE",
            source,
            f"локальная ссылка выходит за границу репозитория: {destination}",
            line,
        )
        return LinkReference(source, line, destination, None, finding)

    if not candidate.exists():
        finding = Finding(
            "error",
            "E_LINK_MISSING",
            source,
            f"цель не существует: {destination}",
            line,
        )
        return LinkReference(source, line, destination, resolved_target, finding)

    if resolved_target.is_dir():
        readme = resolved_target / "README.md"
        if readme.is_file():
            resolved_target = readme.resolve()
            if not is_within(resolved_target, resolved_root):
                finding = Finding('error', 'E_LINK_ESCAPE', source,
                                  f'README каталога выходит за границу проекта: {destination}', line)
                return LinkReference(source, line, destination, None, finding)

    return LinkReference(source, line, destination, resolved_target, None)

def link_references(root: Path, files: list[Path] | None = None, *, okf: bool = False) -> list[LinkReference]:
    references: list[LinkReference] = []
    for source in files or markdown_files(root, okf=okf):
        for line, destination in iter_link_destinations(source, okf=okf):
            references.append(resolve_link(root, source, line, destination, okf=okf))
    return references

def path_field_references(root: Path, files: list[Path]) -> list[LinkReference]:
    """`superseded_by` as a graph edge (SPEC 6.4), read without PyYAML."""
    references: list[LinkReference] = []
    for source in files:
        value = scan_scalar(source.read_text(encoding="utf-8"), "superseded_by")
        if value:
            references.append(resolve_link(root, source, 1, value, okf=True))
    return references

def link_findings(root: Path, *, okf: bool = False) -> list[Finding]:
    findings = unsafe_markdown_findings(root, okf=okf)
    findings.extend(
        reference.finding
        for reference in link_references(root, okf=okf)
        if reference.finding is not None
    )
    return findings

def affected_documents(root: Path, query: str, *, okf: bool = False) -> dict[Path, set[str]]:
    query_path = Path(query)
    candidate = query_path if query_path.is_absolute() else root / query_path
    path_mode = candidate.exists()
    target: Path | None = None
    relative_query = ""
    basename = ""
    stem = ""

    if path_mode:
        target = candidate.resolve()
        if not is_within(target, root.resolve()):
            raise WikiError("указанный путь выходит за границу репозитория")
        relative_query = target.relative_to(root.resolve()).as_posix().casefold()
        basename = target.name.casefold()
        stem = target.stem.casefold()

    matches: dict[Path, set[str]] = {}
    for source in markdown_files(root, okf=okf):
        if target is not None and source.resolve() == target:
            continue
        text = source.read_text(encoding="utf-8")
        folded = text.casefold()
        types: set[str] = set()

        if target is not None:
            for reference in link_references(root, [source], okf=okf):
                if (
                    reference.finding is None
                    and reference.target is not None
                    and reference.target.resolve() == target
                ):
                    types.add("прямая-ссылка")
            if okf and any(reference.finding is None and reference.target is not None
                           and reference.target.resolve() == target
                           for reference in path_field_references(root, [source])):
                types.add("замена")
            if relative_query and relative_query in folded:
                types.add("путь")
            if basename and basename in folded:
                types.add("имя-файла")
            if stem and stem != basename and stem in folded:
                types.add("основа-имени")
        elif query.casefold() in folded:
            types.add("фраза")

        if types:
            matches[source] = types

    return dict(sorted(matches.items(), key=lambda item: relative_path(item[0], root)))


def discover_repository(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    if start is not None:
        candidates = (current,)
    else:
        candidates = (current, *current.parents)
    for root in candidates:
        if (root / 'knowledge').is_dir():
            for name in ('raw', 'knowledge'):
                if (root / name).is_symlink():
                    raise WikiError(f'Корень {name} не должен быть symlink')
            return root
        if (root / '.git').exists() or (root / 'skill-version.json').exists():
            break
    raise WikiError('Не найден knowledge/ в выбранном проекте; используйте --project PATH')


def candidate_markdown_files(root: Path, *, okf: bool = False) -> list[Path]:
    names = ('README.md', 'AGENTS.md', 'index.md', 'log.md') if okf else ('README.md', 'AGENTS.md')
    files = {root / name for name in names if (root / name).is_file()}
    for name in ('raw', 'knowledge'):
        directory = root / name
        if directory.is_dir():
            files.update(path for path in directory.rglob('*.md') if path.is_file() or path.is_symlink())
    return sorted(files)


def markdown_files(root: Path, *, okf: bool = False) -> list[Path]:
    return [path for path in candidate_markdown_files(root, okf=okf)
            if path.is_file() and is_within(path.resolve(), root.resolve())]


def unsafe_markdown_findings(root: Path, *, okf: bool = False) -> list[Finding]:
    return [Finding('error', 'E_FILE_ESCAPE', path, 'Markdown symlink выходит за пределы проекта')
            for path in candidate_markdown_files(root, okf=okf) if not is_within(path.resolve(), root.resolve())]


def orphan_pages(root: Path, *, okf: bool = False) -> list[Path]:
    files = markdown_files(root, okf=okf)
    pages = [p for p in files if p.is_relative_to(root / 'knowledge')]
    references = link_references(root, okf=okf)
    if okf:
        references += path_field_references(root, files)
    inbound = {ref.target for ref in references if ref.finding is None
               and ref.target is not None and ref.target != ref.source.resolve()}
    supporting = {'index.md', 'SCHEMA.md', 'README.md', 'GLOSSARY.md', 'log.md'}
    return [p for p in pages if p.resolve() not in inbound
            and not (p.parent == root / 'knowledge' and p.name in supporting)]


GLOSSARY_HEADING_RE = re.compile(r"^ {0,3}##(?:[ \t]+(.*)|[ \t]*)$")

GLOSSARY_SERVICE_RE = re.compile(r"^ {0,3}(?:_Avoid_:|\*\*Контекст:\*\*)")

HEADING_RE = re.compile(r"^ {0,3}(?:#{1,6}(?:[ \t]|$)|([-*_])(?:[ \t]*\1){2,}[ \t]*$)")


@dataclass(frozen=True)
class GlossaryEntry:
    title: str
    line: int
    has_definition: bool

    def normalized_title(self) -> str:
        title = INLINE_CODE_RE.sub(lambda match: match.group(2), self.title)
        return " ".join(unicodedata.normalize("NFC", title).casefold().split())


def frontmatter_length(lines: list[str]) -> int:
    """Число строк блока frontmatter в начале файла или 0, если блока нет."""
    if not lines or lines[0].lstrip("\ufeff").rstrip() != "---":
        return 0
    for index in range(1, len(lines)):
        if lines[index].rstrip() in ("---", "..."):
            return index + 1
    return 0


def has_definition_text(lines: list[str], masked: list[str]) -> bool:
    """Есть ли под заголовком текст кроме _Avoid_, Контекста, подзаголовков, линий и комментариев."""
    service_paragraph = False
    in_comment = False
    previous_blank = True
    for line, visible in zip(lines, masked):
        if not visible.strip():
            if line.strip():
                return True  # Содержимое или граница блока кода.
            previous_blank = True
            service_paragraph = False
            continue
        content = visible
        if in_comment:
            if "-->" not in content:
                continue
            content = content.split("-->", 1)[1]
            in_comment = False
        content = re.sub(r"<!--.*?-->", "", content)
        if "<!--" in content:
            content = content.split("<!--", 1)[0]
            in_comment = True
        starts_paragraph = previous_blank
        previous_blank = False
        if not content.strip():
            continue
        if HEADING_RE.match(content):
            previous_blank = True
            service_paragraph = False
            continue
        if starts_paragraph:
            service_paragraph = bool(GLOSSARY_SERVICE_RE.match(content))
        if not service_paragraph:
            return True
    return False


def glossary_entries(text: str) -> list[GlossaryEntry]:
    lines = text.splitlines()
    skipped = frontmatter_length(lines)
    masked = [""] * skipped + without_code_lines("\n".join(lines[skipped:]), preserve_inline=True)
    headings: list[tuple[int, str]] = []
    for index, line in enumerate(masked):
        match = GLOSSARY_HEADING_RE.match(line)
        if match:
            title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", match.group(1) or "").strip()
            headings.append((index, title))
    entries = []
    for offset, (index, title) in enumerate(headings):
        end = headings[offset + 1][0] if offset + 1 < len(headings) else len(lines)
        body = slice(index + 1, end)
        entries.append(GlossaryEntry(title, index + 1, has_definition_text(lines[body], masked[body])))
    return entries


def glossary_findings(root: Path, path: Path) -> list[Finding]:
    if not is_within(path.resolve(), root.resolve()):
        return []  # E_FILE_ESCAPE выдаёт общая проверка.
    findings = []
    seen: dict[str, int] = {}
    for entry in glossary_entries(path.read_text(encoding="utf-8")):
        title = entry.normalized_title()
        if not title:
            findings.append(Finding("warning", "W_GLOSSARY_EMPTY", path,
                                    "запись глоссария без названия", entry.line))
        elif not entry.has_definition:
            findings.append(Finding("warning", "W_GLOSSARY_EMPTY", path,
                                    f"у записи «{entry.title}» нет текста определения", entry.line))
        if title and title in seen:
            findings.append(Finding("warning", "W_GLOSSARY_DUPLICATE", path,
                                    f"повтор названия «{entry.title}» из строки {seen[title]}", entry.line))
        if title:
            seen.setdefault(title, entry.line)
    return findings


LOG_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def log_date(value: str) -> str | None:
    """Календарная дата YYYY-MM-DD в начале строки или None."""
    match = LOG_DATE_RE.match(value)
    if not match:
        return None
    try:
        date.fromisoformat(match.group())
    except ValueError:
        return None
    return match.group()


def log_findings(root: Path, path: Path) -> list[Finding]:
    """Заголовки журнала: формат `## YYYY-MM-DD`, одна дата — один раздел, новые даты сверху.

    Правило одно для обоих режимов. Блоки кода и frontmatter заголовками не считаются."""
    if not is_within(path.resolve(), root.resolve()):
        return []  # E_FILE_ESCAPE выдаёт общая проверка.
    lines = path.read_text(encoding="utf-8").splitlines()
    skipped = frontmatter_length(lines)
    masked = [""] * skipped + without_code_lines("\n".join(lines[skipped:]), preserve_inline=True)
    findings = []
    seen: dict[str, int] = {}
    dated: list[tuple[int, str]] = []
    for number, line in enumerate(masked, start=1):
        match = GLOSSARY_HEADING_RE.match(line)
        if not match:
            continue
        title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", match.group(1) or "").strip()
        day = log_date(title)
        if day:
            dated.append((number, day))
        if day != title:
            findings.append(Finding("warning", "W_LOG_HEADING", path,
                                    f"заголовок журнала должен быть датой `## YYYY-MM-DD`: «{title}»", number))
        elif day in seen:
            findings.append(Finding("warning", "W_LOG_DUPLICATE", path,
                                    f"повтор раздела даты {day} из строки {seen[day]}", number))
        else:
            seen[day] = number
    misplaced = [(number, day, previous) for (_, previous), (number, day) in zip(dated, dated[1:])
                 if day > previous]
    if misplaced:
        number, day, previous = misplaced[0]
        findings.append(Finding("warning", "W_LOG_ORDER", path,
                                f"новые даты должны идти сверху: {day} стоит ниже {previous}; "
                                f"таких мест в журнале: {len(misplaced)}", number))
    return findings


LONGEST_PAGES = 5


def page_sizes(root: Path, files: list[Path]) -> list[tuple[str, int]]:
    """Число слов страниц knowledge/ без frontmatter, от длинных к коротким."""
    sizes = []
    for path in files:
        if path.is_relative_to(root / 'knowledge'):
            lines = path.read_text(encoding='utf-8').splitlines()
            words = sum(len(line.split()) for line in lines[frontmatter_length(lines):])
            sizes.append((relative_path(path, root), words))
    return sorted(sizes, key=lambda item: (-item[1], item[0]))


def reserved_frontmatter_findings(root: Path) -> list[Finding]:
    """Frontmatter в зарезервированных файлах пучка: SPEC OKF §8 и §9.

    Пучок — корневые index.md и log.md и страницы knowledge/; вложения raw/ в него не входят.
    Правило не зависит от okf_version, поэтому проверяется и в выключенном режиме."""
    findings = []
    for path in markdown_files(root, okf=True):
        parts = path.relative_to(root).parts
        if path.name not in ('index.md', 'log.md') or any(part.startswith('.') for part in parts):
            continue
        if not (len(parts) == 1 or parts[0] == 'knowledge'):
            continue
        if path.name == 'index.md' and len(parts) == 1:
            continue  # Корневому index.md frontmatter разрешён (§8.1).
        if not starts_with_frontmatter(path.read_text(encoding='utf-8')):
            continue
        if path.name == 'index.md':
            findings.append(Finding('error', 'E_INDEX_FRONTMATTER', path,
                                    'у index.md ниже корня пучка не может быть frontmatter (SPEC OKF §8)', 1))
        else:
            findings.append(Finding('error', 'E_LOG_FRONTMATTER', path,
                                    'у log.md не может быть frontmatter (SPEC OKF §9)', 1))
    return findings


def lint_findings(root: Path, *, okf: bool = False) -> list[Finding]:
    findings = link_findings(root, okf=okf)
    findings.extend(reserved_frontmatter_findings(root))
    index = root / 'knowledge/index.md'
    if not index.is_file():
        findings.append(Finding('error', 'E_INDEX_MISSING', index, 'Нет входной страницы knowledge/index.md'))
    for name, code in (('GLOSSARY.md', 'W_GLOSSARY_MISSING'), ('log.md', 'W_LOG_MISSING')):
        path = root / 'knowledge' / name
        if not path.is_file():
            findings.append(Finding('warning', code, path, f'Нет обязательной страницы knowledge/{name}'))
        elif name == 'GLOSSARY.md':
            findings.extend(glossary_findings(root, path))
        else:
            findings.extend(log_findings(root, path))
    findings.extend(Finding('warning', 'W_ORPHAN', p, 'Нет входящих ссылок') for p in orphan_pages(root, okf=okf))
    return sorted(findings, key=lambda f: f.sort_key(root))


def main(command: str) -> int:
    import argparse
    parser = argparse.ArgumentParser(description='Read-only local wiki checks; no network requests')
    parser.add_argument('--project', type=Path, help='corpus root containing raw/ and knowledge/')
    parser.add_argument('--json', action='store_true')
    if command == 'lint':
        parser.add_argument('--dry-run', action='store_true', help='explicit read-only mode (default)')
    if command == 'affected':
        parser.add_argument('query', help='existing source path or text phrase')
    args = parser.parse_args()
    try:
        root = discover_repository(args.project)
        version = scan_okf_version(root)
        okf = version is not None
        if command == 'lint':
            findings = lint_findings(root, okf=okf)
            errors = sum(f.severity == 'error' for f in findings)
            result = {'findings': [dict(severity=f.severity, code=f.code, path=relative_path(f.path, root),
                                        line=f.line, message=f.message) for f in findings],
                      'errors': errors, 'warnings': len(findings) - errors}
            lines = [f.render(root) for f in findings]
            lines.append(f'Итог: {errors} блокирующих ошибок, {len(findings) - errors} предупреждений.')
            code = 1 if errors else 0
        elif command == 'status':
            files = markdown_files(root, okf=okf)
            sizes = page_sizes(root, files)
            result = {'knowledge_pages': sum(p.is_relative_to(root / 'knowledge') for p in files),
                      'raw_pages': sum(p.is_relative_to(root / 'raw') for p in files),
                      'link_errors': len(link_findings(root, okf=okf)),
                      'orphans': len(orphan_pages(root, okf=okf)),
                      'knowledge_words': sum(words for _, words in sizes)}
            lines = [f'{key}: {value}' for key, value in result.items()]
            result['longest_pages'] = [{'path': path, 'words': words} for path, words in sizes[:LONGEST_PAGES]]
            lines.append('longest_pages:' if sizes else 'longest_pages: нет')
            lines.extend(f'  {page["words"]} {page["path"]}' for page in result['longest_pages'])
            result['okf_version'] = version
            if okf:
                lines.append(f'okf_version: {version}')
            else:
                result['okf_migration'] = 'bin/wiki/migrate'
                lines.append('okf: выключен; миграция доступна: bin/wiki/migrate (без флагов — только план)')
            code = 0
        elif command == 'find-orphans':
            result = {'orphans': [relative_path(p, root) for p in orphan_pages(root, okf=okf)]}
            lines = ['Страницы-сироты: ' + str(len(result['orphans'])), *result['orphans']]
            code = 0
        else:
            if not args.query.strip():
                raise WikiError('Нужен непустой путь или текст')
            matches = affected_documents(root, args.query, okf=okf)
            result = {'matches': {relative_path(p, root): sorted(kinds) for p, kinds in matches.items()}}
            lines = [f'[{", ".join(kinds)}] {path}' for path, kinds in result['matches'].items()]
            code = 0
        result['limitations'] = ['Локальные пути, без проверки якорей, внешних URL и истинности утверждений.']
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else '\n'.join(lines))
        return code
    except (OSError, UnicodeError, ValueError, RuntimeError) as error:
        if args.json:
            print(json.dumps({'error': str(error)}, ensure_ascii=False))
        else:
            print(f'Ошибка wiki-инструмента: {error}', file=sys.stderr)
        return 2
