import json
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.okf.support import (ROOT, CorpusTestCase, legacy_corpus, okf_corpus, requires_yaml,
                               run_without_yaml, snapshot)

BACKUPS = '.wiki-kit-backups'


def content_snapshot(root: Path) -> dict:
    return {path: (data, mode) for path, (data, mode, _) in snapshot(root).items()
            if not path.startswith(BACKUPS + '/')}


def restore(root: Path, backup: Path) -> None:
    """The documented manual restore: copy files/ back and delete created files."""
    meta = json.loads((backup / 'migration.json').read_text(encoding='utf-8'))
    for relative in meta['modified']:
        source = backup / 'files' / relative
        shutil.copy2(source, root / relative)
    for relative in meta['created']:
        (root / relative).unlink()


@requires_yaml
class MigrateTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        legacy_corpus(self.root)

    def plan(self, *args, code=0):
        result = self.cli('migrate', '--json', *args)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def migrate(self, *args, code=0):
        return self.plan('--write', *args, code=code)

    def read(self, relative):
        return (self.root / relative).read_text(encoding='utf-8')

    def test_plan_without_write_changes_nothing(self):
        before = snapshot(self.root)
        data = self.plan()
        self.assertFalse(data['written'])
        self.assertIsNone(data['backup'])
        paths = {step['path']: step['action'] for step in data['steps']}
        self.assertEqual(paths['index.md'], 'create')
        for page in ('knowledge/log.md', 'knowledge/topic.md', 'knowledge/GLOSSARY.md', 'knowledge/SCHEMA.md'):
            self.assertEqual(paths[page], 'modify', page)
        self.assertNotIn('knowledge/index.md', paths)
        self.assertNotIn('raw/2026-11-01-source/README.md', paths)
        text = self.cli('migrate')
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn('bin/wiki/migrate --write', text.stdout)
        self.assertTrue(text.stdout.rstrip().splitlines()[-1].startswith('Итог:'))
        self.assertEqual(snapshot(self.root), before)

    def test_write_then_okf_lint_has_no_errors(self):
        data = self.migrate()
        self.assertTrue(data['written'])
        self.assertTrue((self.root / data['backup']).is_dir())
        self.assertEqual(data['phase2_pages'], 3)
        lint = self.cli('okf-lint', '--json')
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        self.assertEqual(json.loads(lint.stdout)['errors'], 0)
        meta = self.cli('meta-lint', '--json')
        self.assertEqual(meta.returncode, 0, meta.stdout)
        pages = {f['path'] for f in json.loads(meta.stdout)['findings']}
        self.assertEqual(pages, {'knowledge/topic.md', 'knowledge/GLOSSARY.md', 'knowledge/SCHEMA.md'})
        self.assertEqual(self.cli('lint').returncode, 0, self.cli('lint').stdout)

    def test_second_run_has_no_steps(self):
        self.migrate()
        before = snapshot(self.root)
        data = self.migrate()
        self.assertEqual(data['steps'], [])
        self.assertFalse(data['written'])
        self.assertEqual(snapshot(self.root), before)
        self.assertIn('Изменений нет', self.cli('migrate').stdout)

    def test_backup_restores_original_state(self):
        (self.root / 'knowledge/topic.md').chmod(0o600)
        before = content_snapshot(self.root)
        data = self.migrate()
        self.assertNotEqual(content_snapshot(self.root), before)
        restore(self.root, self.root / data['backup'])
        self.assertEqual(content_snapshot(self.root), before)

    def test_trust_fields_never_written(self):
        self.migrate('--raw')
        for path in self.root.rglob('*.md'):
            if BACKUPS in path.parts:
                continue
            text = path.read_text(encoding='utf-8')
            for key in ('generated:', 'verified:', 'stale_after:'):
                self.assertNotIn(key, text, path)

    def test_page_frontmatter_added(self):
        self.migrate()
        self.assertTrue(self.read('knowledge/topic.md').startswith(
            '---\ntitle: "Тема"\ntype: Page\n---\n# Тема\n'))
        self.assertEqual(self.read('index.md').splitlines()[:3], ['---', 'okf_version: "0.3"', '---'])

    def test_page_without_h1_gets_only_type(self):
        self.write('knowledge/plain.md', 'Текст без заголовка.\n\n```\n# не заголовок\n```\n')
        self.migrate()
        self.assertTrue(self.read('knowledge/plain.md').startswith('---\ntype: Page\n---\nТекст'))

    def test_existing_keys_preserved_text_unchanged(self):
        original = '---\ntags: [a, b]   # комментарий\ncustom: {x: 1}\n---\n# Заголовок «X»\n'
        self.write('knowledge/keys.md', original)
        self.write('knowledge/typed.md', '---\ntype: Decision\ntitle: Свой\n---\n# Другой\n')
        self.write('knowledge/empty-type.md', '---\ntype:\n---\n# Пусто\n')
        data = self.migrate()
        self.assertEqual(self.read('knowledge/keys.md'),
                         '---\ntags: [a, b]   # комментарий\ncustom: {x: 1}\ntitle: "Заголовок «X»"\n'
                         'type: Page\n---\n# Заголовок «X»\n')
        self.assertEqual(self.read('knowledge/typed.md'), '---\ntype: Decision\ntitle: Свой\n---\n# Другой\n')
        self.assertTrue(self.read('knowledge/empty-type.md').startswith('---\ntype:\ntitle: "Пусто"\n---'))
        self.assertTrue(any('knowledge/empty-type.md' in note for note in data['notes']))

    def test_root_index_existing_variants(self):
        self.write('index.md', '# Проект\n')
        self.migrate()
        self.assertEqual(self.read('index.md'), '---\nokf_version: "0.3"\n---\n# Проект\n')
        self.write('index.md', '---\ntitle: Сайт\n---\n# Проект\n')
        self.migrate()
        self.assertEqual(self.read('index.md'), '---\ntitle: Сайт\nokf_version: "0.3"\n---\n# Проект\n')

    def test_log_titles_moved_and_dates_descending(self):
        self.migrate()
        log = self.read('knowledge/log.md')
        self.assertNotIn('```', log)
        self.assertNotIn('Формат записи', log)
        headings = [line for line in log.splitlines() if line.startswith('## ')]
        self.assertEqual(headings, ['## 2026-11-05', '## 2026-11-01'])
        self.assertIn('## 2026-11-05\n\n**Вторая запись**\n\n- Что изменилось: уточнение.\n', log)
        self.assertIn('## 2026-11-01\n\n**Первая запись**\n\n- Что изменилось: тема.\n', log)
        self.assertTrue(log.index('[Индекс](index.md)') < log.index('## 2026-11-05'))

    def test_log_same_date_sections_are_merged_newest_first(self):
        self.write('knowledge/log.md', '# Журнал\n\n## 2026-11-01 — A\n\nтекст A\n\n## 2026-11-02: B\n\n'
                                       'текст B\n\n## 2026-11-01 - C\n\nтекст C\n')
        data = self.migrate()
        self.assertEqual(self.read('knowledge/log.md'),
                         '# Журнал\n\n## 2026-11-02\n\n**B**\n\nтекст B\n\n'
                         '## 2026-11-01\n\n**C**\n\nтекст C\n\n**A**\n\nтекст A\n')
        changes = [c for step in data['steps'] if step['path'] == 'knowledge/log.md' for c in step['changes']]
        self.assertIn('разделы одной даты объединены: 2026-11-01', changes)

    def test_log_already_newest_first_keeps_order_inside_date(self):
        self.write('knowledge/log.md', '# Журнал\n\n## 2026-11-02\n\nБ.\n\n## 2026-11-01\n\nА2.\n\n'
                                       '## 2026-11-01\n\nА1.\n')
        self.migrate()
        self.assertEqual(self.read('knowledge/log.md'),
                         '# Журнал\n\n## 2026-11-02\n\nБ.\n\n## 2026-11-01\n\nА2.\n\nА1.\n')

    def test_log_with_entries_is_noted_for_processing(self):
        plan = self.plan()
        notes = [note for note in plan['notes'] if 'обработайте журнал' in note]
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith('knowledge/log.md: '))
        self.assertEqual([n for n in self.migrate()['notes'] if 'обработайте журнал' in n], notes)
        self.assertEqual(self.plan()['notes'], [])  # После записи шагов нет: заметка не повторяется.

    def test_log_without_entries_is_not_noted(self):
        self.write('knowledge/log.md', '# Журнал\n\n[Индекс](index.md)\n')
        self.assertFalse(any('обработайте журнал' in note for note in self.plan()['notes']))

    def test_custom_log_preamble_is_noted(self):
        self.write('knowledge/log.md', '# Журнал\n\nСвой вводный текст.\n\n## 2026-11-01 — A\n\nтекст\n')
        data = self.migrate()
        self.assertIn('Свой вводный текст.', self.read('knowledge/log.md'))
        self.assertTrue(any('knowledge/log.md' in note for note in data['notes']))

    def test_blockers_refuse_write(self):
        cases = {
            'M_FRONTMATTER': ('knowledge/dup.md', '---\ntype: A\ntype: B\n---\n'),
            'M_RESERVED_FRONTMATTER': ('knowledge/topic/index.md', '---\ntitle: x\n---\n# Индекс\n'),
            'M_LOG_HEADING': ('knowledge/topic/log.md', '# Журнал\n\n## Без даты\n'),
            'M_ENCODING': ('knowledge/bad.md', b'# \xff\n'),
        }
        for code, (path, content) in cases.items():
            with self.subTest(code=code):
                self.write(path, content)
                before = snapshot(self.root)
                data = self.migrate(code=1)
                self.assertFalse(data['written'])
                blockers = [(b['code'], b['path']) for b in data['blockers']]
                self.assertIn((code, path), blockers)
                self.assertEqual(snapshot(self.root), before)
                self.assertFalse((self.root / BACKUPS).exists())
                self.assertEqual(self.plan(code=1)['blockers'], data['blockers'])
                (self.root / path).unlink()

    def test_log_frontmatter_and_code_heading_are_blockers(self):
        self.write('knowledge/log.md', '---\ntitle: x\n---\n# Журнал\n')
        self.assertIn('M_RESERVED_FRONTMATTER', {b['code'] for b in self.plan(code=1)['blockers']})
        self.write('knowledge/log.md', '# Журнал\n\n## 2026-11-01 — A\n\n```md\n## Пример\n```\n')
        blocker = self.plan(code=1)['blockers'][0]
        self.assertEqual((blocker['code'], blocker['line']), ('M_LOG_HEADING', 6))

    def test_unclosed_fence_in_log_is_blocker(self):
        log = '# Журнал\n\n```markdown\n## 2026-01-01 — пример\n\n## 2026-02-01\n\nЗапись A\n'
        self.write('knowledge/log.md', log)
        data = self.migrate(code=1)
        blockers = {(b['code'], b['path'], b['line']) for b in data['blockers']}
        self.assertIn(('M_LOG_FENCE', 'knowledge/log.md', 3), blockers)
        self.assertEqual(self.read('knowledge/log.md'), log)
        self.assertFalse((self.root / BACKUPS).exists())

    def test_log_preamble_blank_lines_kept_without_example(self):
        preamble = '# Журнал\n\nСвой текст.\n\n\n```text\nстрока\n\n\nстрока\n```\n'
        self.write('knowledge/log.md', preamble + '\n## 2026-11-01\n\nА.\n\n## 2026-11-05\n\nБ.\n')
        self.migrate()
        self.assertEqual(self.read('knowledge/log.md'),
                         preamble + '\n## 2026-11-05\n\nБ.\n\n## 2026-11-01\n\nА.\n')

    def test_unrecognised_okf_version_is_blocker(self):
        for value in ('okf_version: ""\n', 'okf_version:\n', 'okf_version : "0.3"\n',
                      'okf_version: >-\n  0.3\n'):
            with self.subTest(value=value):
                self.write('index.md', '---\n' + value + '---\n# Wiki\n')
                before = snapshot(self.root)
                data = self.migrate(code=1)
                self.assertIn(('M_OKF_VERSION', 'index.md'), {(b['code'], b['path']) for b in data['blockers']})
                self.assertEqual(snapshot(self.root), before)
                self.assertFalse((self.root / BACKUPS).exists())

    def test_raw_attachments_do_not_block(self):
        unit = 'raw/2026-11-01-source/'
        self.write(unit + 'log.md', '# Чужой журнал\n\n## Version 1.0\n')
        self.write(unit + 'bundle/index.md', '---\nokf_version: "0.3"\n---\n')
        self.write(unit + 'dup.md', '---\ntype: A\ntype: B\n---\n')
        self.write(unit + 'latin1.md', b'# \xe9\n')
        outside = Path(self.temp.name) / 'outside.md'
        outside.write_text('# Вне\n', encoding='utf-8')
        (self.root / (unit + 'link.md')).symlink_to(outside)
        attachments = {path: value for path, value in snapshot(self.root).items() if path.startswith(unit)
                       and not path.endswith('/README.md')}
        for flags in ((), ('--raw',)):
            with self.subTest(flags=flags):
                data = self.plan(*flags)
                self.assertEqual(data['blockers'], [])
                self.assertFalse(any(step['path'].startswith(unit) and not step['path'].endswith('README.md')
                                     for step in data['steps']))
        self.migrate('--raw')
        self.assertEqual({path: value for path, value in snapshot(self.root).items() if path in attachments},
                         attachments)
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_symlink_page_is_blocker(self):
        target = Path(self.temp.name) / 'outside.md'
        target.write_text('# Вне\n', encoding='utf-8')
        (self.root / 'knowledge/link.md').symlink_to(target)
        data = self.plan(code=1)
        self.assertIn(('M_SYMLINK', 'knowledge/link.md'), {(b['code'], b['path']) for b in data['blockers']})

    @unittest.skipUnless((ROOT / 'templates/wiki/index.md').exists(), 'шаблон 0.3.0 появляется в задаче 6')
    def test_legacy_template_becomes_new_template(self):
        legacy = self.root.parent / 'legacy'
        legacy.mkdir()
        (legacy / '.git').mkdir()
        legacy_corpus(legacy, extra=False)
        result = self.cli('migrate', '--write', '--project', str(legacy))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in ('index.md', 'knowledge/log.md', 'knowledge/index.md'):
            self.assertEqual((legacy / name).read_bytes(), (ROOT / 'templates/wiki' / name).read_bytes(), name)

    def test_raw_flag_converts_source(self):
        body = '# Источник\n\nТекст.\n'
        data = self.migrate('--raw')
        unit = self.read('raw/2026-11-01-source/README.md')
        self.assertIn('raw/2026-11-01-source/README.md', {step['path'] for step in data['steps']})
        self.assertEqual(unit, '---\nsources:\n  - resource: "https://example.org/a"\n'
                               'x-mslvllmwiki-retrieved: "2026-11-01"\ntype: Source\n---\n' + body)
        import yaml
        meta = yaml.safe_load(unit.split('---\n')[1])
        self.assertEqual(meta['sources'][0]['resource'], 'https://example.org/a')
        self.assertNotIn('source', meta)
        self.assertNotIn('retrieved', meta)
        step = next(s for s in data['steps'] if s['path'] == 'raw/2026-11-01-source/README.md')
        self.assertIn('retrieved → x-mslvllmwiki-retrieved', step['changes'])
        self.assertEqual(self.migrate('--raw')['steps'], [])

    def test_raw_retrieved_renamed_in_okf_unit(self):
        name = 'raw/2026-11-03-okf/README.md'
        head = '---\ntype: Source\nsources:\n  - resource: "https://example.org/b"\n'
        self.write(name, head + 'retrieved: 2026-11-03 # дата получения\n---\n# B\n')
        data = self.migrate('--raw')
        self.assertEqual([s['changes'] for s in data['steps'] if s['path'] == name],
                         [['retrieved → x-mslvllmwiki-retrieved']])
        self.assertEqual(self.read(name), head + 'x-mslvllmwiki-retrieved: 2026-11-03 # дата получения\n---\n# B\n')
        self.assertEqual(self.migrate('--raw')['steps'], [])

    def test_raw_kit_key_before_05_renamed(self):
        name = 'raw/sources/2026-11-03-okf/README.md'
        head = '---\ntype: Source\nsources:\n  - resource: "https://example.org/b"\n'
        self.write(name, head + "x-llmwiki-retrieved: '2026-11-03'  # получено\n---\n# B\n\nx-llmwiki-retrieved: материал\n")
        data = self.migrate('--raw')
        self.assertEqual([s['changes'] for s in data['steps'] if s['path'] == name],
                         [['x-llmwiki-retrieved → x-mslvllmwiki-retrieved']])
        self.assertEqual(self.read(name), head + "x-mslvllmwiki-retrieved: '2026-11-03'  # получено\n---\n# B\n\n"
                                                 'x-llmwiki-retrieved: материал\n')
        self.assertEqual(self.migrate('--raw')['steps'], [])

    def test_raw_guides_name_the_current_key(self):
        name = 'raw/sources/README.md'
        self.write(name, '# Источники\n\nУкажи `x-llmwiki-retrieved` (дата).\n')
        self.migrate('--raw')
        self.assertEqual(self.read(name), '# Источники\n\nУкажи `x-mslvllmwiki-retrieved` (дата).\n')
        self.assertIn('`x-mslvllmwiki-retrieved`', self.read('raw/README.md'))

    def test_raw_repeated_date_keeps_one_key(self):
        name = 'raw/2026-11-03-both/README.md'
        head = '---\ntype: Source\nsources:\n  - resource: "https://example.org/b"\n'
        self.write(name, head + 'retrieved: "2026-11-03"\nx-llmwiki-retrieved: "2026-11-03"\n---\n# B\n')
        self.migrate('--raw')
        self.assertEqual(self.read(name).count('retrieved'), 1)
        self.assertIn('\nx-mslvllmwiki-retrieved: "2026-11-03"\n---\n', self.read(name))

    def test_raw_different_dates_block_the_write(self):
        name = 'raw/2026-11-03-both/README.md'
        text = ('---\ntype: Source\nsources:\n  - resource: "https://example.org/b"\n'
                'retrieved: "2026-11-03"\nx-mslvllmwiki-retrieved: "2026-11-04"\n---\n# B\n')
        self.write(name, text)
        blockers = self.plan('--raw', code=1)['blockers']
        self.assertEqual([(b['code'], b['path']) for b in blockers], [('M_RAW_RETRIEVED', name)])
        self.assertEqual(self.read(name), text)

    def test_raw_retrieved_in_nonstandard_layout_is_blocker(self):
        name = 'raw/2026-11-03-quoted/README.md'
        self.write(name, '---\ntype: Source\nsources:\n  - resource: "https://example.org/b"\n'
                         '"retrieved": "2026-11-03"\n---\n# B\n')
        blockers = self.plan('--raw', code=1)['blockers']
        self.assertEqual([(b['code'], b['path']) for b in blockers], [('M_RAW_RETRIEVED', name)])

    def test_raw_multiline_source_is_blocker(self):
        self.write('raw/2026-11-02-note/README.md', '---\nsource: >\n  Интервью\n  с владельцем\n'
                                                    'retrieved: "2026-11-02"\n---\n# Note\n')
        self.assertEqual(self.plan()['blockers'], [])
        blockers = self.plan('--raw', code=1)['blockers']
        self.assertEqual([(b['code'], b['path']) for b in blockers],
                         [('M_RAW_SOURCE', 'raw/2026-11-02-note/README.md')])

    def test_crlf_bom_and_mode_preserved(self):
        self.write('knowledge/win.md', '﻿# Окно\r\n\r\nТекст.\r\n', mode=0o600)
        self.write('knowledge/log.md', '# Журнал\r\n\r\n## 2026-11-01 — A\r\n\r\nтекст\r\n')
        self.migrate()
        page = (self.root / 'knowledge/win.md').read_bytes().decode('utf-8')
        self.assertEqual(page, '﻿---\r\ntitle: "Окно"\r\ntype: Page\r\n---\r\n# Окно\r\n\r\nТекст.\r\n')
        self.assertEqual((self.root / 'knowledge/win.md').stat().st_mode & 0o777, 0o600)
        log = (self.root / 'knowledge/log.md').read_bytes().decode('utf-8')
        self.assertEqual(log, '# Журнал\r\n\r\n## 2026-11-01\r\n\r\n**A**\r\n\r\nтекст\r\n')
        before = snapshot(self.root)
        self.assertEqual(self.migrate()['steps'], [])
        self.assertEqual(snapshot(self.root), before)

    def test_unicode_separators_and_mixed_newlines_preserved(self):
        original = '# Sep\n\nAAA\u2028BBB form\x0cfeed nel\x85x.\r\nLF line\n'
        self.write('knowledge/sep.md', original)
        self.migrate()
        self.assertEqual((self.root / 'knowledge/sep.md').read_bytes().decode('utf-8'),
                         '---\ntitle: "Sep"\ntype: Page\n---\n' + original)

    def test_edit_between_plan_and_apply_is_refused(self):
        import sys
        from tests.okf.support import BIN
        sys.path.insert(0, str(BIN))
        import _migrate
        plan = _migrate.plan_migration(self.root)
        self.write('knowledge/topic.md', '# Тема\n\nПравка человека.\n')
        with self.assertRaises(ValueError):
            _migrate.apply_migration(self.root, plan)
        self.assertEqual(self.read('knowledge/topic.md'), '# Тема\n\nПравка человека.\n')
        self.assertFalse((self.root / BACKUPS).exists())

    def test_nonstandard_frontmatter_layout_is_blocker(self):
        for name, front in (('indented', '---\n  title: X\n---\n'), ('flow', '---\n{title: X}\n---\n')):
            with self.subTest(name=name):
                path = f'knowledge/{name}.md'
                self.write(path, front + '# X\n')
                before = snapshot(self.root)
                data = self.migrate(code=1)
                self.assertIn(('M_FRONTMATTER_LAYOUT', path), {(b['code'], b['path']) for b in data['blockers']})
                self.assertEqual(snapshot(self.root), before)
                (self.root / path).unlink()

    def test_json_plan_shape(self):
        data = self.plan()
        for key in ('okf_version', 'steps', 'blockers', 'notes', 'written', 'backup', 'git', 'phase2_pages'):
            self.assertIn(key, data)
        self.assertIsNone(data['okf_version'])
        step = data['steps'][0]
        self.assertEqual(set(step), {'path', 'action', 'changes'})
        self.assertTrue(step['changes'])

    def test_okf_corpus_has_nothing_to_do(self):
        okf_root = self.root.parent / 'okf'
        okf_root.mkdir()
        (okf_root / '.git').mkdir()
        okf_corpus(okf_root)
        page = okf_root / 'knowledge/a.md'
        page.write_text(page.read_text(encoding='utf-8').replace('type: Page', 'type: Page\ntitle: A'),
                        encoding='utf-8')
        result = self.cli('migrate', '--json', '--project', str(okf_root))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['steps'], [])


@requires_yaml
@unittest.skipUnless(shutil.which('git'), 'git не установлен')
class MigrateGitTest(CorpusTestCase):
    """Under git the committed originals are the restore point, so no backup is made."""

    def setUp(self):
        super().setUp()
        legacy_corpus(self.root)
        dot_git = self.root / '.git'
        if dot_git.is_dir() and not any(dot_git.iterdir()):
            dot_git.rmdir()  # the fixture's placeholder is not a repository
        self.git('init', '-q')
        self.commit('init')

    def git(self, *args):
        done = subprocess.run(
            ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
             '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', *args],
            cwd=self.root, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)

    def migrate(self, *args, code=0):
        result = self.cli('migrate', '--json', '--write', *args)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_committed_wiki_gets_no_backup(self):
        self.git('switch', '-q', '-c', 'okf-migration')
        commit = self.git('rev-parse', '--short', 'HEAD').strip()
        data = self.migrate()
        self.assertTrue(data['written'])
        self.assertIsNone(data['backup'])
        self.assertEqual(data['git'], {'branch': 'okf-migration', 'commit': commit})
        self.assertFalse((self.root / BACKUPS).exists())
        text = self.cli('migrate').stdout
        self.assertIn('Изменений нет', text)

    def test_git_restores_original_state(self):
        before = content_snapshot(self.root)
        data = self.migrate()
        self.assertNotEqual(content_snapshot(self.root), before)
        created = [step['path'] for step in data['steps'] if step['action'] == 'create']
        self.git('checkout', '-q', '--', '.')
        for relative in created:
            (self.root / relative).unlink()
        after = {path: value for path, value in content_snapshot(self.root).items()
                 if not path.startswith('.git/')}
        self.assertEqual(after, {path: value for path, value in before.items()
                                 if not path.startswith('.git/')})

    def test_uncommitted_edit_keeps_backup(self):
        self.write('knowledge/topic.md', '# Тема\n\nНезакоммиченная правка.\n')
        data = self.migrate()
        backup = self.root / data['backup']
        self.assertIsNone(data['git'])
        self.assertEqual((backup / 'files/knowledge/topic.md').read_text(encoding='utf-8'),
                         '# Тема\n\nНезакоммиченная правка.\n')

    def test_untracked_page_keeps_backup(self):
        self.write('knowledge/new.md', '# Новая\n')
        data = self.migrate()
        self.assertIsNone(data['git'])
        self.assertTrue((self.root / data['backup'] / 'files/knowledge/new.md').is_file())

    def test_ignored_page_keeps_backup(self):
        self.write('.gitignore', 'knowledge/private.md\n')
        self.commit('ignore')
        self.write('knowledge/private.md', '# Личное\n')
        data = self.migrate()
        self.assertTrue((self.root / data['backup'] / 'files/knowledge/private.md').is_file())

    def test_repository_without_commit_keeps_backup(self):
        shutil.rmtree(self.root / '.git')
        self.git('init', '-q')
        data = self.migrate()
        self.assertTrue((self.root / data['backup']).is_dir())

    def test_plan_names_restore_point(self):
        text = self.cli('migrate').stdout
        self.assertIn('backup не создаётся', text)
        self.assertIn('в отдельной ветке', text)
        self.write('knowledge/topic.md', '# Тема\n\nПравка.\n')
        text = self.cli('migrate').stdout
        self.assertIn('будет создан backup', text)
        self.assertIsNone(json.loads(self.cli('migrate', '--json').stdout)['git'])


class MigrateWithoutYamlTest(CorpusTestCase):
    def test_without_yaml_exit_2(self):
        legacy_corpus(self.root)
        before = snapshot(self.root)
        result = run_without_yaml('migrate', '--write', cwd=self.root)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('requirements.txt', result.stderr)
        self.assertEqual(snapshot(self.root), before)


if __name__ == '__main__':
    unittest.main()
