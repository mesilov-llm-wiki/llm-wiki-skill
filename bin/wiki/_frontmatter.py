"""Frontmatter helpers shared by wiki commands.

Line scans (`scan_okf_version`, `scan_scalar`) use only the standard library,
so `lint` and its neighbours keep working without PyYAML. Full parsing
(`split_frontmatter`) imports PyYAML lazily and follows the OKF block rules:
the first line is exactly `---` and the block ends at the next `---` line.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

BOM = '﻿'
# Own keys of the kit (SPEC OKF 4.1); the contract names the same prefix.
KEY_PREFIX = 'x-mslvllmwiki-'
EMPTY_SCALARS = {'', 'null', 'Null', 'NULL', '~'}


class FrontmatterError(ValueError):
    """Frontmatter that cannot be read as a YAML mapping."""

    def __init__(self, message: str, line: int | None = None, duplicate: bool = False):
        super().__init__(message)
        self.line = line
        self.duplicate = duplicate


@dataclass
class Frontmatter:
    present: bool
    data: dict = field(default_factory=dict)
    start: int = 0
    end: int = 0
    body_line: int = 1
    newline: str = '\n'
    bom: bool = False


def starts_with_frontmatter(text: str) -> bool:
    """True when the first line is exactly `---`; a BOM and `\\r` do not count."""
    lines = text.lstrip(BOM).splitlines()
    return bool(lines) and lines[0].rstrip('\r') == '---'


def _block_lines(text: str) -> list[str] | None:
    """Lines between the opening and closing `---`, or None without a closed block."""
    if not starts_with_frontmatter(text):
        return None
    lines = text.lstrip(BOM).splitlines()
    for index in range(1, len(lines)):
        if lines[index].rstrip('\r') == '---':
            return [line.rstrip('\r') for line in lines[1:index]]
    return None


def _plain_scalar(raw: str) -> str | None:
    value = raw.strip()
    if value[:1] in ('"', "'"):
        quote = value[0]
        end = value.find(quote, 1)
        if end == -1:
            return None
        value = value[1:end]
        return value or None
    value = re.split(r'\s+#', value, maxsplit=1)[0].strip()
    if value in EMPTY_SCALARS or value[:1] in ('|', '>', '[', '{', '&', '*', '!'):
        return None
    return value


def scan_scalar(text: str, key: str) -> str | None:
    """Value of a top-level one-line scalar `key:` in frontmatter, without YAML."""
    block = _block_lines(text)
    if block is None:
        return None
    pattern = re.compile(rf'^{re.escape(key)}:(?:\s+(.*))?$')
    for line in block:
        match = pattern.match(line)
        if match:
            return _plain_scalar(match.group(1) or '')
    return None


def scan_okf_version(root: Path) -> str | None:
    """`okf_version` of the bundle-root index.md, read without PyYAML."""
    index = root / 'index.md'
    if not index.is_file():
        return None
    try:
        text = index.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return None
    return scan_scalar(text, 'okf_version')


def yaml_loader(*, text_timestamps: bool = True, string_keys: bool = False):
    """A SafeLoader that refuses duplicate keys at every level."""
    import yaml

    class UniqueSafeLoader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            self.flatten_mapping(node)
            seen = set()
            for key_node, _ in node.value:
                key = self.construct_object(key_node, deep=deep)
                if string_keys and not isinstance(key, str):
                    raise FrontmatterError('Ключи метаданных должны быть строками',
                                           key_node.start_mark.line + 1)
                try:
                    duplicate = key in seen
                    seen.add(key)
                except TypeError:
                    duplicate = False
                if duplicate:
                    raise FrontmatterError('Повторяющийся ключ YAML',
                                           key_node.start_mark.line + 1, duplicate=True)
            return super().construct_mapping(node, deep=deep)

    if text_timestamps:
        UniqueSafeLoader.yaml_implicit_resolvers = {
            first: [(tag, regexp) for tag, regexp in resolvers if tag != 'tag:yaml.org,2002:timestamp']
            for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
        }
    return UniqueSafeLoader


def load_mapping(block: str, *, text_timestamps: bool = True, string_keys: bool = False,
                 line_offset: int = 0) -> dict:
    """Parse a frontmatter block; raise FrontmatterError with file line numbers."""
    import yaml

    try:
        data = yaml.load(block, Loader=yaml_loader(text_timestamps=text_timestamps,
                                                   string_keys=string_keys))
    except FrontmatterError as error:
        raise FrontmatterError(str(error), (error.line or 0) + line_offset or None,
                               error.duplicate) from error
    except yaml.YAMLError as error:
        mark = getattr(error, 'problem_mark', None)
        line = mark.line + 1 + line_offset if mark is not None else None
        raise FrontmatterError(f'YAML не разбирается: {str(error).splitlines()[0]}', line) from error
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise FrontmatterError('Метаданные должны быть объектом', line_offset + 1)
    return data


def split_frontmatter(text: str, *, text_timestamps: bool = True,
                      string_keys: bool = False) -> Frontmatter:
    bom = text.startswith(BOM)
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.lstrip(BOM).splitlines()
    if not lines or lines[0].rstrip('\r') != '---':
        return Frontmatter(False, newline=newline, bom=bom)
    for index in range(1, len(lines)):
        if lines[index].rstrip('\r') == '---':
            block = '\n'.join(line.rstrip('\r') for line in lines[1:index])
            data = load_mapping(block, text_timestamps=text_timestamps, string_keys=string_keys,
                                line_offset=1)
            return Frontmatter(True, data, 0, index, index + 2, newline, bom)
    raise FrontmatterError('Нет закрывающей строки --- во frontmatter', 1)
