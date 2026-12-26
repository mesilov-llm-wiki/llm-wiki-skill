"""bin/wiki/migrate --raw-layout: перенос единиц raw в raw/sources/ и raw/research/ (issues #68, #86)."""
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from tests.okf.support import BIN, OKF_INDEX, ROOT, CorpusTestCase, requires_yaml, snapshot

sys.path.insert(0, str(BIN))
import _layout  # noqa: E402

SOURCE = ('---\ntype: Source\nsources:\n  - resource: "https://example.org/a"\n'
          'x-mslvllmwiki-retrieved: "{date}"\n---\n# Источник\n')
TOPIC = '''---
type: Page
description: Тема.
sources:
  - id: a
    resource: /raw/2026-11-01-a/README.md
  - id: g
    resource: "../raw/talks/infra/2026-10-05-gateway/README.md"
---
# Тема

Факт.[^a] [A](../raw/2026-11-01-a/README.md "заголовок") и [слайд](<../raw/talks/infra/2026-10-05-gateway/slides (1).pdf>#p2)
[B][b], `[код](../raw/2026-11-01-a/README.md)` и [битая](../raw/2026-11-09-missing/README.md).

```
[в блоке](../raw/2026-11-01-a/README.md)
```

[b]: /raw/2026-11-02-b/README.md
[^a]: Статья.
'''
EXPECTED_TOPIC = (TOPIC.replace('resource: /raw/2026-11-01-a/', 'resource: /raw/sources/2026-11-01-a/')
                  .replace('"../raw/talks/infra/2026-10-05-gateway/', '"../raw/sources/2026-10-05-gateway/')
                  .replace('[A](../raw/2026-11-01-a/', '[A](../raw/sources/2026-11-01-a/')
                  .replace('<../raw/talks/infra/', '<../raw/sources/')
                  .replace('[b]: /raw/2026-11-02-b/', '[b]: /raw/research/2026-11-02-b/'))


def git(root, *args):
    subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True,
                   env={'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
                        'GIT_COMMITTER_EMAIL': 't@t', 'HOME': str(root), 'PATH': '/usr/bin:/bin'})


@requires_yaml
class MigrateLayoutTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        (self.root / '.git').rmdir()
        self.write('index.md', OKF_INDEX.replace('* [Знания]', '* [A](raw/2026-11-01-a/README.md)\n* [Знания]'))
        self.write('knowledge/index.md', '# Wiki\n\n- [Тема](topic.md)\n')
        self.write('knowledge/topic.md', TOPIC)
        self.write('raw/README.md', '# Первичные материалы\n')
        self.write('raw/2026-11-01-a/README.md', SOURCE.format(date='2026-11-01') +
                   '\n[Тема](../../knowledge/topic.md), [B](../2026-11-02-b/README.md), [битая](../nope.md).\n')
        self.write('raw/2026-11-01-a/notes.md', '[тема](../../knowledge/topic.md)\n')
        self.write('raw/2026-11-02-b/README.md', '---\ntype: Research\n---\n# B\n\n[файл](<sub dir/f (1).txt>)\n')
        self.write('raw/2026-11-02-b/sub dir/f (1).txt', 'f')
        self.write('raw/talks/infra/2026-10-05-gateway/README.md', SOURCE.format(date='2026-10-05'))
        self.write('raw/talks/infra/2026-10-05-gateway/slides (1).pdf', 'pdf')

    def migrate(self, *args):
        result = self.cli('migrate', '--raw-layout', '--json', '--research', 'raw/2026-11-02-b', *args)
        return result.returncode, json.loads(result.stdout or '{}'), result

    def test_plan_writes_nothing(self):
        before = snapshot(self.root)
        code, data, _ = self.migrate()
        self.assertEqual(code, 0, data)
        self.assertEqual(data['moves'], [
            {'from': 'raw/2026-11-01-a', 'to': 'raw/sources/2026-11-01-a'},
            {'from': 'raw/2026-11-02-b', 'to': 'raw/research/2026-11-02-b'},
            {'from': 'raw/talks/infra/2026-10-05-gateway', 'to': 'raw/sources/2026-10-05-gateway'}])
        self.assertEqual(data['creates'], ['raw/sources/README.md', 'raw/research/README.md'])
        self.assertEqual({e['path']: e['links'] for e in data['edits']},
                         {'index.md': 1, 'knowledge/topic.md': 5, 'raw/sources/2026-11-01-a/README.md': 2})
        self.assertEqual(data['removes'], ['raw/talks/infra', 'raw/talks'])
        self.assertFalse(data['written'])
        self.assertEqual(snapshot(self.root), before)
        text = self.cli('migrate', '--raw-layout').stdout
        self.assertIn('перенести raw/talks/infra/2026-10-05-gateway → raw/sources/2026-10-05-gateway', text)
        self.assertIn('Ничего не записано. Запись: bin/wiki/migrate --raw-layout --write', text)

    def test_write_moves_units_and_rewrites_links(self):
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 0, data)
        self.assertTrue(data['written'])
        self.assertTrue(data['backup'].startswith('.wiki-kit-backups/raw-layout-'))
        backup = self.root / data['backup']
        self.assertEqual((backup / 'files/knowledge/topic.md').read_text(encoding='utf-8'), TOPIC)
        self.assertEqual(json.loads((backup / 'raw-layout.json').read_text())['moves'], data['moves'])
        self.assertEqual((self.root / 'knowledge/topic.md').read_text(encoding='utf-8'), EXPECTED_TOPIC)
        unit = (self.root / 'raw/sources/2026-11-01-a/README.md').read_text(encoding='utf-8')
        self.assertIn('[Тема](../../../knowledge/topic.md), [B](../../research/2026-11-02-b/README.md), '
                      '[битая](../nope.md)', unit)
        # Вложения — материал: не меняются, переносятся вместе с единицей.
        self.assertEqual((self.root / 'raw/sources/2026-11-01-a/notes.md').read_text(encoding='utf-8'),
                         '[тема](../../knowledge/topic.md)\n')
        self.assertTrue((self.root / 'raw/research/2026-11-02-b/sub dir/f (1).txt').is_file())
        self.assertFalse((self.root / 'raw/talks').exists())
        readme = (self.root / 'raw/sources/README.md').read_text(encoding='utf-8')
        self.assertEqual(readme, (ROOT / 'templates/wiki/raw/sources/README.md').read_text(encoding='utf-8'))
        raw = json.loads(self.cli('raw-lint', '--json').stdout)
        self.assertEqual(raw['layout']['legacy_units'], [])
        self.assertEqual(raw['layout']['nonconforming'], [])
        lint = json.loads(self.cli('lint', '--json').stdout)
        missing = [f['message'] for f in lint['findings'] if f['code'] == 'E_LINK_MISSING']
        self.assertEqual(sorted(missing), ['цель не существует: ../../knowledge/topic.md',
                                           'цель не существует: ../nope.md',
                                           'цель не существует: ../raw/2026-11-09-missing/README.md'])
        self.assertIn('raw/sources/2026-11-01-a/notes.md', ' '.join(data['notes']))
        self.assertTrue(any('type: Research' in note and 'raw/research/2026-11-02-b' in note
                            for note in data['notes']), data['notes'])
        okf = json.loads(self.cli('okf-lint', '--json').stdout)
        self.assertNotIn('W116', {f['code'] for f in okf['findings'] if f['path'] == 'knowledge/topic.md'})
        again = self.cli('migrate', '--raw-layout', '--json')
        self.assertEqual(json.loads(again.stdout)['moves'], [])
        self.assertIn('Изменений нет', self.cli('migrate', '--raw-layout').stdout)

    def test_templates_match_kind_readmes(self):
        for kind in ('sources', 'research'):
            with self.subTest(kind=kind):
                self.assertEqual(_layout.kind_readme(kind, True),
                                 (ROOT / f'templates/wiki/raw/{kind}/README.md').read_text(encoding='utf-8'))
                self.assertFalse(_layout.kind_readme(kind, False).startswith('---'))

    def test_git_holds_originals_without_backup(self):
        git(self.root, 'init', '-q')
        git(self.root, 'add', '-A')
        git(self.root, 'commit', '-qm', 'init')
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 0, data)
        self.assertIsNone(data['backup'])
        self.assertTrue(data['git']['commit'])
        self.assertFalse((self.root / '.wiki-kit-backups').exists())

    def test_name_conflict_uses_topic_then_blocks(self):
        self.write('raw/2026-10-05-gateway/README.md', SOURCE.format(date='2026-10-05'))
        code, data, _ = self.migrate()
        self.assertEqual(code, 0, data)
        self.assertIn({'from': 'raw/talks/infra/2026-10-05-gateway', 'to': 'raw/sources/2026-10-05-gateway-infra'},
                      data['moves'])
        self.write('raw/sources/2026-10-05-gateway-infra/README.md', SOURCE.format(date='2026-10-05'))
        before = snapshot(self.root)
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 1, data)
        self.assertEqual([b['code'] for b in data['blockers']], ['L_NAME_CONFLICT'])
        self.assertFalse(data['written'])
        self.assertEqual(snapshot(self.root), before)

    def test_strays_and_unknown_research(self):
        self.write('raw/notes.txt', 'x')
        self.write('raw/talks/README.md', '# Доклады\n')
        _, data, _ = self.migrate()
        self.assertTrue(any('raw/notes.txt' in note and 'raw/talks' in note for note in data['notes']), data)
        self.assertEqual(data['removes'], ['raw/talks/infra'])
        result = self.cli('migrate', '--raw-layout', '--research', 'raw/2026-01-01-none')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--research', result.stderr)
        for args in (('--raw-layout', '--raw'), ('--research', 'raw/2026-11-02-b')):
            self.assertEqual(self.cli('migrate', *args).returncode, 2, args)

    def test_failed_write_is_undone(self):
        def content():  # Restored files get a new mtime; bytes and mode must match.
            return {name: value[:2] for name, value in snapshot(self.root).items()}

        before = content()
        plan = _layout.plan_layout(self.root, ['raw/2026-11-02-b'])
        original = Path.rmdir

        def failing(path):
            if path.name == 'talks':
                raise OSError('сбой')
            return original(path)

        with patch.object(Path, 'rmdir', failing):
            with self.assertRaises(ValueError):
                _layout.apply_layout(self.root, plan, backup_needed=False)
        self.assertEqual(content(), before)
        self.assertFalse((self.root / 'raw/sources').exists())

    def test_symlink_blocks(self):
        (self.root / 'raw/2026-11-03-link').symlink_to(self.root / 'raw/2026-11-01-a')
        code, data, _ = self.migrate()
        self.assertEqual(code, 1)
        self.assertEqual([b['code'] for b in data['blockers']], ['L_SYMLINK'])


VENDOR = 'raw/sources/pricing/2026-10-01-vendor-page'
PRICES = 'raw/sources/pricing/vendors/2026-10-03-price-list'
STUDY = 'raw/research/market/2026-10-02-competitors'
PAGE = '''---
type: Page
description: Цены.
sources:
  - id: v
    resource: /raw/sources/pricing/2026-10-01-vendor-page/README.md
  - id: f
    resource: /raw/sources/2026-09-01-flat/README.md
  - resource: ../raw/research/market/2026-10-02-competitors/README.md
  - resource: "../raw/sources/pricing/vendors/2026-10-03-price-list/README.md"
---
# Цены

Факт.[^v] [Сравнение](../raw/research/market/2026-10-02-competitors/compare.csv) и
[прайс](../raw/sources/pricing/vendors/2026-10-03-price-list/README.md).[^f]

[^v]: Страница поставщика.
[^f]: Прежний источник.
'''
EXPECTED_PAGE = (PAGE.replace('/raw/sources/pricing/2026-10-01-', '/raw/sources/2026-10-01-')
                 .replace('../raw/research/market/', '../raw/research/')
                 .replace('../raw/sources/pricing/vendors/', '../raw/sources/'))


@requires_yaml
class MigrateTopicFoldersTest(CorpusTestCase):
    """Папки тем внутри raw/sources/ и raw/research/: дерево llm-wiki4pdlc-skill 0.1.0 (issue #86)."""

    def setUp(self):
        super().setUp()
        (self.root / '.git').rmdir()
        self.write('index.md', OKF_INDEX)
        self.write('knowledge/index.md', '# Wiki\n\n- [Цены](pricing.md)\n')
        self.write('knowledge/pricing.md', PAGE)
        self.write('raw/README.md', '# Первичные материалы\n')
        for kind in ('sources', 'research'):
            self.write(f'raw/{kind}/README.md', _layout.kind_readme(kind, True))
        self.write('raw/sources/2026-09-01-flat/README.md', SOURCE.format(date='2026-09-01') +
                   '\n[Поставщик](../pricing/2026-10-01-vendor-page/README.md)\n')
        self.write(f'{VENDOR}/README.md', SOURCE.format(date='2026-10-01') +
                   '\n[Прайс](../vendors/2026-10-03-price-list/README.md), [цены](../../../../knowledge/pricing.md)\n')
        self.write(f'{VENDOR}/page.html', '<html></html>')
        self.write(f'{PRICES}/README.md', SOURCE.format(date='2026-10-03'))
        self.write(f'{STUDY}/README.md', '---\ntype: Research\nsources:\n'
                                         '  - resource: ../../../sources/pricing/2026-10-01-vendor-page/README.md\n'
                                         '---\n# Конкуренты\n\n[Сравнение](compare.csv)\n')
        self.write(f'{STUDY}/compare.csv', 'a,b\n')

    def migrate(self, *args):
        result = self.cli('migrate', '--raw-layout', '--json', *args)
        return result.returncode, json.loads(result.stdout or '{}'), result

    def raw_lint(self):
        return json.loads(self.cli('raw-lint', '--json').stdout)

    def test_plan_names_units_of_both_sections_and_writes_nothing(self):
        before = snapshot(self.root)
        code, data, _ = self.migrate()
        self.assertEqual(code, 0, data)
        self.assertEqual(data['moves'], [
            {'from': STUDY, 'to': 'raw/research/2026-10-02-competitors'},
            {'from': VENDOR, 'to': 'raw/sources/2026-10-01-vendor-page'},
            {'from': PRICES, 'to': 'raw/sources/2026-10-03-price-list'}])
        self.assertEqual(data['creates'], [])
        self.assertEqual({e['path']: e['links'] for e in data['edits']},
                         {'knowledge/pricing.md': 5, 'raw/research/2026-10-02-competitors/README.md': 1,
                          'raw/sources/2026-09-01-flat/README.md': 1,
                          'raw/sources/2026-10-01-vendor-page/README.md': 2})
        self.assertEqual(data['removes'], ['raw/sources/pricing/vendors', 'raw/sources/pricing',
                                           'raw/research/market'])
        notes = ' '.join(data['notes'])
        self.assertIn('раньше не считали единицами raw', notes)
        self.assertNotIn('frontmatter исследований', notes)  # Раздел единицы не менялся.
        self.assertEqual(snapshot(self.root), before)
        lint = self.raw_lint()
        self.assertEqual(lint['layout']['legacy_units'], sorted(move['from'] for move in data['moves']))
        messages = {f['path']: f['message'] for f in lint['findings'] if f['code'] == 'E_RAW_LAYOUT'}
        self.assertEqual(sorted(messages), ['raw/research/market', 'raw/sources/pricing'])
        self.assertIn(f'{VENDOR}, {PRICES}; план переноса: bin/wiki/migrate --raw-layout',
                      messages['raw/sources/pricing'])
        text = self.cli('migrate', '--raw-layout').stdout
        self.assertIn(f'перенести {STUDY} → raw/research/2026-10-02-competitors', text)
        self.assertIn('Ничего не записано. Запись: bin/wiki/migrate --raw-layout --write.', text)

    def test_write_lifts_units_and_rewrites_links(self):
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 0, data)
        self.assertTrue(data['written'])
        self.assertEqual((self.root / 'knowledge/pricing.md').read_text(encoding='utf-8'), EXPECTED_PAGE)
        self.assertIn('[Прайс](../2026-10-03-price-list/README.md), [цены](../../../knowledge/pricing.md)',
                      (self.root / 'raw/sources/2026-10-01-vendor-page/README.md').read_text(encoding='utf-8'))
        self.assertIn('[Поставщик](../2026-10-01-vendor-page/README.md)',
                      (self.root / 'raw/sources/2026-09-01-flat/README.md').read_text(encoding='utf-8'))
        self.assertIn('  - resource: ../../sources/2026-10-01-vendor-page/README.md\n',
                      (self.root / 'raw/research/2026-10-02-competitors/README.md').read_text(encoding='utf-8'))
        self.assertTrue((self.root / 'raw/sources/2026-10-01-vendor-page/page.html').is_file())
        self.assertTrue((self.root / 'raw/research/2026-10-02-competitors/compare.csv').is_file())
        self.assertFalse((self.root / 'raw/sources/pricing').exists())
        self.assertFalse((self.root / 'raw/research/market').exists())
        lint = self.raw_lint()
        self.assertEqual(lint['findings'], [])
        self.assertEqual(lint['summary']['checked'], 4)
        self.assertEqual(lint['layout'], {'scheme': 'sources-research', 'nonconforming': [], 'legacy_units': []})
        links = json.loads(self.cli('lint', '--json').stdout)
        self.assertEqual([f for f in links['findings'] if f['code'].startswith('E_LINK')], [])
        meta = self.cli('meta-lint', '--json', '--kind', 'sources', '--kind', 'footnote', '--kind', 'evidence')
        self.assertEqual(json.loads(meta.stdout)['findings'], [])
        code, again, _ = self.migrate()
        self.assertEqual((code, again['moves'], again['edits'], again['removes']), (0, [], [], []))
        self.assertIn('Изменений нет', self.cli('migrate', '--raw-layout').stdout)

    def test_corpus_already_in_layout_has_no_changes(self):
        for name in (VENDOR, PRICES, STUDY):
            (self.root / name).rename(self.root / Path(name).parts[0] / Path(name).parts[1] / Path(name).name)
        for name in ('raw/sources/pricing/vendors', 'raw/sources/pricing', 'raw/research/market'):
            (self.root / name).rmdir()
        before = snapshot(self.root)
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 0, data)
        self.assertEqual({key: data[key] for key in ('moves', 'creates', 'edits', 'removes', 'blockers', 'notes')},
                         {'moves': [], 'creates': [], 'edits': [], 'removes': [], 'blockers': [], 'notes': []})
        self.assertFalse(data['written'])
        self.assertEqual(snapshot(self.root), before)
        self.assertIn('Изменений нет', self.cli('migrate', '--raw-layout').stdout)

    def test_same_name_in_two_topics_gets_topic_then_blocks(self):
        self.write('raw/sources/legal/2026-10-01-vendor-page/README.md', SOURCE.format(date='2026-10-01'))
        self.write('raw/sources/misc/2026-09-01-flat/README.md', SOURCE.format(date='2026-09-01'))
        code, data, _ = self.migrate()
        self.assertEqual(code, 0, data)
        targets = {move['from']: move['to'] for move in data['moves']}
        self.assertEqual(targets['raw/sources/legal/2026-10-01-vendor-page'], 'raw/sources/2026-10-01-vendor-page')
        self.assertEqual(targets[VENDOR], 'raw/sources/2026-10-01-vendor-page-pricing')
        self.assertEqual(targets['raw/sources/misc/2026-09-01-flat'], 'raw/sources/2026-09-01-flat-misc')
        self.assertEqual(len(set(targets.values())), len(targets))
        self.write('raw/sources/2026-09-01-flat-misc/README.md', SOURCE.format(date='2026-09-01'))
        before = snapshot(self.root)
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 1, data)
        self.assertEqual([(b['code'], b['path']) for b in data['blockers']],
                         [('L_NAME_CONFLICT', 'raw/sources/misc/2026-09-01-flat')])
        self.assertFalse(data['written'])
        self.assertEqual(snapshot(self.root), before)

    def test_same_name_in_both_sections_is_not_a_conflict(self):
        self.write('raw/research/market/2026-10-01-vendor-page/README.md', '---\ntype: Research\n---\n# R\n')
        code, data, _ = self.migrate()
        self.assertEqual(code, 0, data)
        targets = {move['from']: move['to'] for move in data['moves']}
        self.assertEqual(targets['raw/research/market/2026-10-01-vendor-page'], 'raw/research/2026-10-01-vendor-page')
        self.assertEqual(targets[VENDOR], 'raw/sources/2026-10-01-vendor-page')

    def test_topic_folder_with_other_files_stays(self):
        self.write('raw/sources/pricing/README.md', '# Цены\n\n[Поставщик](2026-10-01-vendor-page/README.md)\n')
        self.write('raw/research/market/.gitkeep', '')
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 0, data)
        self.assertEqual(data['removes'], ['raw/sources/pricing/vendors'])
        note = next(note for note in data['notes'] if 'останется вне раскладки' in note)
        for name in ('raw/sources/pricing', 'raw/sources/pricing/README.md', 'raw/research/market'):
            self.assertIn(name, note)
        self.assertEqual((self.root / 'raw/sources/pricing/README.md').read_text(encoding='utf-8'),
                         '# Цены\n\n[Поставщик](../2026-10-01-vendor-page/README.md)\n')
        lint = self.raw_lint()
        found = {(f['code'], f['path']): f['message'] for f in lint['findings']}
        self.assertEqual(sorted(found), [('E_RAW_LAYOUT', 'raw/research/market'),
                                         ('E_RAW_LAYOUT', 'raw/sources/pricing')])
        self.assertNotIn('migrate --raw-layout', found[('E_RAW_LAYOUT', 'raw/sources/pricing')])
        self.assertEqual(lint['layout']['legacy_units'], [])

    def test_research_flag_and_units_of_other_layouts(self):
        self.write('raw/2026-08-01-old/README.md', SOURCE.format(date='2026-08-01'))
        self.write('raw/interviews/2026-08-02-cto/README.md', SOURCE.format(date='2026-08-02'))
        code, data, _ = self.migrate('--research', PRICES, '--research', 'raw/2026-08-01-old')
        self.assertEqual(code, 0, data)
        self.assertEqual({move['from']: move['to'] for move in data['moves']}, {
            'raw/2026-08-01-old': 'raw/research/2026-08-01-old',
            'raw/interviews/2026-08-02-cto': 'raw/sources/2026-08-02-cto',
            STUDY: 'raw/research/2026-10-02-competitors',
            VENDOR: 'raw/sources/2026-10-01-vendor-page',
            PRICES: 'raw/research/2026-10-03-price-list'})
        studies = next(note for note in data['notes'] if 'frontmatter исследований' in note)
        self.assertIn('raw/research/2026-08-01-old', studies)
        self.assertIn('raw/research/2026-10-03-price-list', studies)
        self.assertNotIn('2026-10-02-competitors', studies)
        self.assertEqual(self.raw_lint()['layout']['legacy_units'], sorted(move['from'] for move in data['moves']))
        result = self.cli('migrate', '--raw-layout', '--research', 'raw/sources/2026-09-01-flat')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--research', result.stderr)

    def test_symlink_in_topic_folder_blocks(self):
        (self.root / 'raw/sources/pricing/2026-10-04-link').symlink_to(self.root / VENDOR)
        before = snapshot(self.root)
        code, data, _ = self.migrate('--write')
        self.assertEqual(code, 1, data)
        self.assertEqual([(b['code'], b['path']) for b in data['blockers']],
                         [('L_SYMLINK', 'raw/sources/pricing/2026-10-04-link')])
        self.assertEqual(snapshot(self.root), before)
        self.assertIn(('E_RAW_PATH', 'raw/sources/pricing/2026-10-04-link'),
                      [(f['code'], f['path']) for f in self.raw_lint()['findings']])
