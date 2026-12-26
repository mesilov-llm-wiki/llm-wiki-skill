"""Move raw units to the raw/sources/ and raw/research/ layout (issues #68, #86).

A plan by default; with write, the units are renamed, links and path fields
that point into them are rewritten and emptied category folders are removed.
Units come from raw/ itself, from category folders and from topic folders
inside raw/sources/ and raw/research/; the latter stay in their section.
Every step is undone if one fails. Links are rewritten as text, keeping their
form: absolute /raw/... stays absolute, relative stays relative. Attachments
inside units are material and are never edited.
"""
from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote
from uuid import uuid4

from _core import (INLINE_CODE_RE, LINK_RE, RAW_KINDS, REFERENCE_DEFINITION_RE, WikiError, raw_unit_name,
                   walk_legacy_raw, without_code_lines)
from _frontmatter import scan_okf_version

SLUG_RE = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
SCHEME_RE = re.compile(r'^[a-zA-Z][a-zA-Z0-9+.-]*:')
FIELD_RE = re.compile(r'^(?P<head>[ \t]*(?:-[ \t]+)?(?:resource|superseded_by|computation)[ \t]*:[ \t]*)'
                      r'(?P<q>["\']?)(?P<value>[^"\'\r\n]+?)(?P=q)(?P<tail>[ \t]*)$')
SAFE = "/-._~!$&'()*+,;=:@"
KIND_README = {
    'sources': ('Источники', 'Правила хранения источников с датой получения и происхождением.',
                'Новый источник: `YYYY-MM-DD-slug/README.md`; исходные вложения хранятся рядом.\n'
                'В YAML укажи `type: Source`, `sources` со ссылкой или описанием происхождения\n'
                'в `resource` и `x-mslvllmwiki-retrieved` (дата получения YYYY-MM-DD).\n'
                'Новые версии сохраняются отдельно. Исходные материалы не переписываются ради стиля.\n'),
    'research': ('Исследования', 'Правила хранения исследований и их артефактов.',
                 'Новое исследование: `YYYY-MM-DD-slug/README.md`; методика, сравнения и\n'
                 'промежуточные артефакты хранятся рядом. В YAML укажи `type: Research` и\n'
                 '`sources` со ссылками на использованные единицы `/raw/sources/…/README.md`.\n'
                 'Сами источники сохраняются отдельными единицами в `raw/sources/`.\n'),
}


def kind_readme(kind: str, okf: bool) -> str:
    """README of raw/sources/ or raw/research/, as in the template of a new wiki."""
    title, description, body = KIND_README[kind]
    head = f'---\ntype: Page\ntitle: {title}\ndescription: {description}\n---\n' if okf else ''
    return f'{head}# {title}\n\n{body}'


@dataclass
class LayoutPlan:
    moves: list[dict] = field(default_factory=list)       # {'from', 'to'}
    creates: list[str] = field(default_factory=list)
    edits: list[dict] = field(default_factory=list)       # {'path', 'from', 'links'}
    removes: list[str] = field(default_factory=list)
    blockers: list[dict] = field(default_factory=list)    # {'path', 'code', 'message'}
    notes: list[str] = field(default_factory=list)
    contents: dict[str, tuple[bytes, int]] = field(default_factory=dict)   # new path -> data
    originals: dict[str, tuple[bytes, int]] = field(default_factory=dict)  # old path -> data
    okf: bool = False

    def public(self) -> dict:
        return {'moves': self.moves, 'creates': self.creates, 'edits': self.edits, 'removes': self.removes,
                'blockers': self.blockers, 'notes': self.notes}

    @property
    def empty(self) -> bool:
        return not (self.moves or self.creates or self.edits or self.removes)


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


class Planner:
    def __init__(self, root: Path, research: list[str]):
        self.root = root
        self.raw = root / 'raw'
        self.research = set(research)
        self.plan = LayoutPlan(okf=scan_okf_version(root) is not None)
        self.units: list[Path] = []          # units outside the layout, in walk order
        self.current: list[Path] = []        # units already in raw/sources/ or raw/research/
        self.folders: list[Path] = []        # category and topic folders visited, deepest last
        self.strays: list[str] = []
        self.moves: dict[Path, Path] = {}

    def block(self, path: str, code: str, message: str) -> None:
        self.plan.blockers.append({'path': path, 'code': code, 'message': message})

    # ---- discovery ----------------------------------------------------------

    def walk(self) -> None:
        for sort, entry in walk_legacy_raw(self.raw):
            name = rel(self.root, entry)
            if sort == 'unit':
                self.units.append(entry)
            elif sort == 'folder':
                self.folders.append(entry)
            elif sort == 'stray':
                self.strays.append(name)
            elif sort == 'symlink':
                self.block(name, 'L_SYMLINK', 'symlink в raw/: перенос не следует по ссылкам; уберите его вручную')
            elif not entry.is_dir():
                self.block(name, 'L_KIND_FILE', f'raw/{entry.name} — файл, а нужен каталог')
            else:
                self.current.extend(item for item in sorted(entry.iterdir())
                                    if item.is_dir() and not item.is_symlink() and raw_unit_name(item.name))

    def targets(self) -> None:
        known = {rel(self.root, unit) for unit in self.units}
        unknown = sorted(self.research - known)
        if unknown:
            raise WikiError('--research: не единица вне раскладки sources/research: ' + ', '.join(unknown))
        taken = {kind: {item.name for item in (self.raw / kind).iterdir()} if (self.raw / kind).is_dir() else set()
                 for kind in RAW_KINDS}
        for unit in self.units:
            name = rel(self.root, unit)
            section = unit.relative_to(self.raw).parts[0]
            # A unit in a topic folder of raw/research/ is a study already; --research names the others.
            kind = 'research' if name in self.research or section == 'research' else 'sources'
            target = unit.name
            if target in taken[kind]:
                topic = unit.parent.name if unit.parent != self.raw else None
                alternative = f'{unit.name}-{topic}' if topic and SLUG_RE.fullmatch(topic) else None
                if alternative is None or alternative in taken[kind]:
                    self.block(name, 'L_NAME_CONFLICT',
                               f'raw/{kind}/{unit.name} уже есть; переименуйте единицу вручную')
                    continue
                target = alternative
            taken[kind].add(target)
            self.moves[unit] = self.raw / kind / target
            self.plan.moves.append({'from': name, 'to': rel(self.root, self.moves[unit])})

    def removable(self) -> None:
        """Category and topic folders that hold nothing but moved units and other such folders."""
        gone = set(self.moves)
        for folder in reversed(self.folders):
            if all(entry in gone for entry in folder.iterdir()):
                gone.add(folder)
                self.plan.removes.append(rel(self.root, folder))
        kept = [rel(self.root, folder) for folder in self.folders if folder not in gone]
        if kept or self.strays:
            self.plan.notes.append('останется вне раскладки, raw-lint сообщит об ошибке — перенесите или '
                                   'удалите вручную: ' + ', '.join(sorted(kept + self.strays)))

    # ---- rewriting ----------------------------------------------------------

    def mapped(self, path: Path) -> Path:
        # By ancestors, not by moves: a corpus has hundreds of units and thousands of links.
        for old in (path, *path.parents):
            new = self.moves.get(old)
            if new is not None:
                return new / path.relative_to(old)
            if old == self.raw:
                break
        return path

    def documents(self) -> list[Path]:
        """Markdown files whose links are rewritten: everything but attachments inside units."""
        files = [self.root / name for name in ('index.md', 'log.md') if (self.root / name).is_file()]
        knowledge = self.root / 'knowledge'
        if knowledge.is_dir():
            files.extend(path for path in knowledge.rglob('*.md')
                         if not any(part.startswith('.') for part in path.relative_to(self.root).parts))
        units = set(self.units + self.current)
        for path in self.raw.rglob('*.md'):
            parts = path.relative_to(self.root).parts
            if any(part.startswith('.') for part in parts):
                continue
            owner = next((parent for parent in path.parents if parent in units), None)
            if owner is None or path == owner / 'README.md':
                files.append(path)
        return sorted(set(files))

    def convert(self, destination: str, old_file: Path, new_file: Path) -> str | None:
        angle = destination.startswith('<') and destination.endswith('>')
        core = destination[1:-1] if angle else destination
        if not core or core.startswith('#') or core.startswith('//') or SCHEME_RE.match(core):
            return None
        cut = min((index for index in (core.find('#'), core.find('?')) if index >= 0), default=len(core))
        path_part, suffix = core[:cut], core[cut:]
        decoded = unquote(path_part)
        if not decoded:
            return None
        absolute = decoded.startswith('/')
        base = self.root / decoded.lstrip('/') if absolute else old_file.parent / decoded
        old_target = Path(os.path.normpath(base))
        if not (old_target.exists() or old_target.is_symlink()):
            return None  # A broken link stays as it is: lint reports it.
        try:
            old_target.relative_to(self.root)
        except ValueError:
            return None
        new_target = self.mapped(old_target)
        if absolute:
            new = '/' + rel(self.root, new_target)
        else:
            new = Path(os.path.relpath(new_target, new_file.parent)).as_posix()
        if decoded.endswith('/') and not new.endswith('/'):
            new += '/'
        if new == decoded:
            return None
        encoded = quote(new, safe=SAFE) if path_part != decoded else new
        return (f'<{encoded}>' if angle else encoded) + suffix

    def rewrite(self, text: str, old_file: Path, new_file: Path) -> tuple[str, int]:
        lines = text.splitlines(keepends=True)
        count = 0

        def apply(line: str, start: int, end: int) -> str:
            nonlocal count
            token = line[start:end]
            replaced = self.convert(token, old_file, new_file)
            if replaced is None:
                return line
            count += 1
            return line[:start] + replaced + line[end:]

        body_start = 0
        if lines and lines[0].rstrip('\r\n') == '---':
            close = next((i for i in range(1, len(lines)) if lines[i].rstrip('\r\n') == '---'), None)
            if close is not None:
                for index in range(1, close):
                    content = lines[index].rstrip('\r\n')
                    match = FIELD_RE.match(content)
                    if match:
                        updated = apply(content, match.start('value'), match.end('value'))
                        lines[index] = updated + lines[index][len(content):]
                body_start = close + 1
        body = lines[body_start:]
        visible = without_code_lines(''.join(body), preserve_inline=True)
        for offset, line in enumerate(body):
            if offset < len(visible) and not visible[offset].strip() and line.strip():
                continue  # Fenced or indented code.
            content = line.rstrip('\r\n')
            code = [match.span() for match in INLINE_CODE_RE.finditer(content)]
            spans = []
            definition = REFERENCE_DEFINITION_RE.match(content)
            if definition and not definition.group(1).startswith('^'):
                spans.append(definition.span(2))
            else:
                spans.extend(match.span(1) for match in LINK_RE.finditer(content)
                             if not any(s < match.end() and match.start() < e for s, e in code))
            for start, end in sorted(spans, reverse=True):
                raw = content[start:end]
                stripped = raw.lstrip(' \t')
                start += len(raw) - len(stripped)
                if stripped.startswith('<') and '>' in stripped:
                    end = start + stripped.index('>') + 1
                else:
                    end = start + len(stripped.split(None, 1)[0]) if stripped.strip() else start
                if end > start:
                    content = apply(content, start, end)
            body[offset] = content + line[len(line.rstrip('\r\n')):]
        return ''.join(lines[:body_start] + body), count

    def edits(self) -> None:
        for path in self.documents():
            name = rel(self.root, path)
            if path.is_symlink():
                continue
            new_path = self.mapped(path)
            try:
                data = path.read_bytes()
                text = data.decode('utf-8')
            except UnicodeError:
                self.block(name, 'L_ENCODING', 'файл не в UTF-8; ссылки в нём не исправить')
                continue
            updated, count = self.rewrite(text, path, new_path)
            if count:
                mode = stat.S_IMODE(path.stat().st_mode)
                self.plan.originals[name] = (data, mode)
                self.plan.contents[rel(self.root, new_path)] = (updated.encode('utf-8'), mode)
                self.plan.edits.append({'path': rel(self.root, new_path), 'from': name, 'links': count})

    def attachments(self) -> None:
        """Markdown attachments of moved units whose links would break: reported, not edited."""
        broken = []
        for unit in self.moves:
            for path in sorted(unit.rglob('*.md')):
                if path == unit / 'README.md' or path.is_symlink() or not path.is_file():
                    continue
                try:
                    text = path.read_text(encoding='utf-8')
                except (OSError, UnicodeError):
                    continue
                if self.rewrite(text, path, self.mapped(path))[1]:
                    broken.append(rel(self.root, self.mapped(path)))
        if broken:
            self.plan.notes.append('вложения — материал и не меняются; после переноса в них не разрешатся '
                                   'ссылки за пределы единицы: ' + ', '.join(broken))

    def outside(self) -> None:
        names = [move['from'] for move in self.plan.moves]
        mentioned = []
        for candidate in ('README.md', 'AGENTS.md', 'CLAUDE.md'):
            path = self.root / candidate
            if path.is_file():
                try:
                    text = path.read_text(encoding='utf-8')
                except (OSError, UnicodeError):
                    continue
                if any(name in text for name in names):
                    mentioned.append(candidate)
        if mentioned:
            self.plan.notes.append('вне корпуса упоминаются переносимые единицы, исправьте вручную: '
                                   + ', '.join(mentioned))
        self.plan.notes.append('ссылки из других проектов и документации проверки не видят')

    def run(self) -> LayoutPlan:
        if not self.raw.is_dir() or self.raw.is_symlink():
            raise WikiError('Нет каталога raw/')
        self.walk()
        self.targets()
        if self.plan.blockers:
            return self.plan
        self.removable()
        for kind in RAW_KINDS:
            if not (self.raw / kind / 'README.md').exists():
                name = f'raw/{kind}/README.md'
                self.plan.creates.append(name)
                self.plan.contents[name] = (kind_readme(kind, self.plan.okf).encode('utf-8'), 0o644)
        self.edits()
        self.attachments()
        if any(unit.parent != self.raw for unit in self.moves):
            self.plan.notes.append('единицы внутри папок проверки раньше не считали единицами raw: после '
                                   'переноса raw-lint проверит их README, а meta-lint — ссылки страниц на них; '
                                   'возможны новые находки')
        studies = [move['to'] for move in self.plan.moves
                   if move['to'].startswith('raw/research/') and not move['from'].startswith('raw/research/')]
        if studies:
            self.plan.notes.append(
                'проверьте frontmatter исследований: '
                + ('type: Research, ' if self.plan.okf else '')
                + 'основания — в sources[].resource; находки формы источника для них больше не показываются: '
                + ', '.join(studies))
        if self.plan.moves:
            self.outside()
            self.plan.notes.append('обновите текст raw/README.md: он описывает разделы sources и research')
        return self.plan


def plan_layout(root: Path, research: list[str] | None = None) -> LayoutPlan:
    return Planner(root, list(research or [])).run()


def apply_layout(root: Path, plan: LayoutPlan, *, backup_needed: bool) -> Path | None:
    """Carry out the plan; undo every completed step if one fails."""
    from _kit import check_destination
    from _update import atomic_write

    if plan.blockers:
        raise ValueError('Есть неисправимые места; запись отменена')
    for name, original in plan.originals.items():
        path = root / name
        current = (path.read_bytes(), stat.S_IMODE(path.stat().st_mode)) if path.is_file() else None
        if current != original:
            raise ValueError(f'Файл изменился после составления плана: {name}; запустите перенос заново')
    for move in plan.moves:
        if not (root / move['from']).is_dir() or (root / move['to']).exists():
            raise ValueError(f'Раскладка изменилась после составления плана: {move["from"]}')
    for name in [*plan.contents, *(move['to'] for move in plan.moves)]:
        check_destination(root / name, root)
    backup = None
    if backup_needed:
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = root / '.wiki-kit-backups' / f'raw-layout-{stamp}-{uuid4().hex[:8]}'
        check_destination(backup, root)
        (backup / 'files').mkdir(parents=True)
        for name, (data, mode) in plan.originals.items():
            target = backup / 'files' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(mode)
        meta = {'moves': plan.moves, 'created': plan.creates, 'removed': plan.removes,
                'modified': sorted(plan.originals)}
        (backup / 'raw-layout.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n',
                                                 encoding='utf-8')
    undo = []
    try:
        for kind in RAW_KINDS:
            folder = root / 'raw' / kind
            if not folder.exists():
                folder.mkdir()
                undo.append(('rmdir', folder))
        for move in plan.moves:
            source, target = root / move['from'], root / move['to']
            source.rename(target)
            undo.append(('rename', target, source))
        for edit in plan.edits:
            path = root / edit['path']
            previous = plan.originals[edit['from']]
            atomic_write(path, *plan.contents[edit['path']])
            undo.append(('write', path, previous))
        for name in plan.creates:
            path = root / name
            atomic_write(path, *plan.contents[name])
            undo.append(('unlink', path))
        for name in plan.removes:
            (root / name).rmdir()
            undo.append(('mkdir', root / name))
    except OSError as error:
        for step in reversed(undo):
            try:
                if step[0] == 'rmdir':
                    step[1].rmdir()
                elif step[0] == 'rename':
                    step[1].rename(step[2])
                elif step[0] == 'write':
                    atomic_write(step[1], *step[2])
                elif step[0] == 'unlink':
                    step[1].unlink(missing_ok=True)
                elif step[0] == 'mkdir':
                    step[1].mkdir()
            except OSError:
                pass
        kept = f'backup: {backup}' if backup else 'исходные версии — в git'
        raise ValueError(f'Перенос не выполнен, изменения отменены: {error}; {kept}') from error
    return backup


def render_layout(root: Path, plan: LayoutPlan) -> list[str]:
    lines = [f'План перевода raw на раскладку sources/research: {root}']
    lines += [f'  перенести {move["from"]} → {move["to"]}' for move in plan.moves]
    lines += [f'  создать {name}' for name in plan.creates]
    lines += [f'  изменить {edit["path"]}: ссылок {edit["links"]}' for edit in plan.edits]
    lines += [f'  удалить пустую папку {name}' for name in plan.removes]
    if plan.blockers:
        lines.append('Неисправимые места; исправьте вручную, иначе запись невозможна:')
        lines += [f'  {b["code"]} {b["path"]}: {b["message"]}' for b in plan.blockers]
    lines += [f'Заметка: {note}' for note in plan.notes]
    return lines
