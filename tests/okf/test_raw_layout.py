"""Раскладка raw/sources/ и raw/research/ (issue #60) в raw-lint, meta-lint, okf и migrate."""
import json
import sys
import unittest

from tests.okf.support import BIN, OKF_INDEX, ROOT, CorpusTestCase, legacy_corpus, requires_yaml

sys.path.insert(0, str(BIN))
import _core  # noqa: E402
import _okf  # noqa: E402

SOURCE = ('---\ntype: Source\nsources:\n  - resource: "https://example.org/a"\n'
          'x-mslvllmwiki-retrieved: "2026-12-01"\n---\n# Источник\n')
LEGACY_SOURCE = '---\nsource: "https://example.org/a"\nx-mslvllmwiki-retrieved: "2026-11-01"\n---\n# Источник\n'


def research(*resources, kind='Research'):
    head = f'---\ntype: {kind}\n' if kind else '---\n'
    if resources:
        head += 'sources:\n' + ''.join(f'  - resource: {value}\n' for value in resources)
    return head + '---\n# Исследование\n'


class UnitPrefixTest(unittest.TestCase):
    def test_new_and_legacy_units(self):
        cases = {
            ('raw', 'sources', '2026-12-01-a', 'README.md'): ('raw', 'sources', '2026-12-01-a'),
            ('raw', 'research', '2026-12-01-a', 'data', 'x.csv'): ('raw', 'research', '2026-12-01-a'),
            ('raw', '2026-12-01-a', 'README.md'): ('raw', '2026-12-01-a'),
            ('raw', 'sources', 'topic', '2026-12-01-a', 'README.md'): None,
            ('raw', 'other', '2026-12-01-a', 'README.md'): None,
            ('raw', 'sources', '2026-02-30-a', 'README.md'): None,
            ('raw', 'sources', '2026-12-01-A', 'README.md'): None,
            ('knowledge', '2026-12-01-a', 'README.md'): None,
        }
        for parts, expected in cases.items():
            with self.subTest(parts=parts):
                self.assertEqual(_core.raw_unit_prefix(parts), expected)


@requires_yaml
class RawLayoutLintTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        self.write('knowledge/index.md', '# Wiki\n')
        self.write('raw/README.md', '# Первичные материалы\n')

    def new_layout(self):
        for name in ('raw/sources/README.md', 'raw/research/README.md'):
            self.write(name, '# Раздел\n')

    def raw(self, *args):
        result = self.cli('raw-lint', '--json', *args)
        return result.returncode, json.loads(result.stdout)

    def codes(self, data):
        return [(f['code'], f['path']) for f in data['findings']]

    def test_legacy_layout_warns_once_and_keeps_exit_code(self):
        self.write('raw/2026-11-01-a/README.md', LEGACY_SOURCE)
        self.write('raw/2026-11-02-b/README.md', LEGACY_SOURCE)
        code, data = self.raw()
        self.assertEqual(code, 0, data)
        self.assertEqual(self.codes(data), [('W_RAW_LEGACY', 'raw')])
        self.assertIn('единиц: 2', data['findings'][0]['message'])
        self.assertEqual(data['layout'], {'scheme': 'legacy', 'nonconforming': [],
                                          'legacy_units': ['raw/2026-11-01-a', 'raw/2026-11-02-b']})
        self.assertEqual(data['summary']['checked'], 2)

    def test_legacy_category_folders_are_reported_with_nested_units(self):
        nested = 'raw/talks/infra/2026-10-05-gateway'
        self.write('raw/2026-11-01-source/README.md', LEGACY_SOURCE)
        self.write('raw/2026-11-20-study/README.md', LEGACY_SOURCE)
        self.write(f'{nested}/README.md', LEGACY_SOURCE)
        self.write(f'{nested}/2026-10-06-attachment/README.md', '# Вложение\n')
        self.write('raw/drafts/notes.md', '# Черновик\n')
        self.write('raw/loose.txt', 'x')
        self.write('raw/.obsidian/app.json', '{}')
        code, data = self.raw()
        self.assertEqual(code, 1, data)
        self.assertEqual(sorted(self.codes(data)),
                         [('E_RAW_TREE', 'raw/drafts'), ('E_RAW_TREE', 'raw/talks'),
                          ('W_RAW_LEGACY', 'raw'), ('W_RAW_UNSCANNED', 'raw/loose.txt')])
        messages = {f['path']: f['message'] for f in data['findings']}
        self.assertIn(nested, messages['raw/talks'])
        self.assertIn('единиц внутри нет', messages['raw/drafts'])
        self.assertIn('единиц: 3', messages['raw'])
        plan = json.loads(self.cli('migrate', '--raw-layout', '--json').stdout)
        self.assertEqual(data['layout']['legacy_units'], [move['from'] for move in plan['moves']])
        self.assertEqual(data['checked'], ['raw/2026-11-01-source/README.md', 'raw/2026-11-20-study/README.md'])

    def test_legacy_symlink_in_category_folder_is_not_followed(self):
        self.write('raw/2026-11-01-a/README.md', LEGACY_SOURCE)
        (self.root / 'raw/talks').mkdir()
        (self.root / 'raw/talks/2026-11-02-link').symlink_to(self.root / 'raw/2026-11-01-a')
        code, data = self.raw()
        self.assertEqual(code, 1, data)
        self.assertIn(('E_RAW_PATH', 'raw/talks/2026-11-02-link'), self.codes(data))
        self.assertEqual(data['layout']['legacy_units'], ['raw/2026-11-01-a'])

    def test_new_layout_clean(self):
        self.new_layout()
        self.write('raw/index.md', '# Индекс\n')
        self.write('raw/sources/.gitkeep', '')
        self.write('raw/sources/2026-12-01-a/README.md', LEGACY_SOURCE.replace('2026-11-01', '2026-12-01'))
        self.write('raw/sources/2026-12-01-a/page.pdf', 'pdf')
        self.write('raw/research/2026-12-02-study/README.md',
                   research('/raw/sources/2026-12-01-a/README.md', '../../sources/2026-12-01-a/README.md',
                            kind=None))
        self.write('raw/research/2026-12-02-study/compare.csv', 'a,b\n')
        code, data = self.raw()
        self.assertEqual((code, data['findings']), (0, []), data)
        self.assertEqual(data['summary']['checked'], 2)
        self.assertEqual(data['layout'], {'scheme': 'sources-research', 'nonconforming': [], 'legacy_units': []})

    def test_missing_kind_directory_is_an_error(self):
        self.write('raw/sources/README.md', '# Источники\n')
        code, data = self.raw()
        self.assertEqual(code, 1, data)
        self.assertEqual(self.codes(data), [('E_RAW_LAYOUT', 'raw/research')])

    def test_stray_files_and_foreign_folders_are_listed(self):
        self.new_layout()
        self.write('raw/sources/2026-12-01-a/README.md', LEGACY_SOURCE)
        self.write('raw/notes.txt', 'x')
        self.write('raw/sources/loose.pdf', 'x')
        self.write('raw/topic/2026-12-01-b/README.md', LEGACY_SOURCE)
        self.write('raw/sources/talks/2026-12-01-c/README.md', LEGACY_SOURCE)
        self.write('raw/research/draft/README.md', '# Черновик\n')
        self.write('raw/2026-11-01-old/README.md', LEGACY_SOURCE)
        code, data = self.raw()
        self.assertEqual(code, 1, data)
        nonconforming = ['raw/notes.txt', 'raw/research/draft', 'raw/sources/loose.pdf',
                         'raw/sources/talks', 'raw/topic']
        self.assertEqual(sorted(data['layout']['nonconforming']), nonconforming)
        # Единицы внутри папок входят в legacy_units: их переносит migrate --raw-layout (issue #86).
        self.assertEqual(data['layout']['legacy_units'],
                         ['raw/2026-11-01-old', 'raw/sources/talks/2026-12-01-c', 'raw/topic/2026-12-01-b'])
        plan = json.loads(self.cli('migrate', '--raw-layout', '--json').stdout)
        self.assertEqual(data['layout']['legacy_units'], sorted(move['from'] for move in plan['moves']))
        messages = {f['path']: f['message'] for f in data['findings'] if f['code'] == 'E_RAW_LAYOUT'}
        self.assertIn('вложенные единицы не проверены: raw/sources/talks/2026-12-01-c; план переноса: '
                      'bin/wiki/migrate --raw-layout', messages['raw/sources/talks'])
        self.assertNotIn('вложенные', messages['raw/research/draft'])
        self.assertEqual(data['checked'], ['raw/2026-11-01-old/README.md', 'raw/sources/2026-12-01-a/README.md'])
        found = {(f['code'], f['path'], f['severity']) for f in data['findings']}
        self.assertTrue({('E_RAW_STRAY', 'raw/notes.txt', 'error'), ('E_RAW_STRAY', 'raw/sources/loose.pdf', 'error'),
                         ('E_RAW_LAYOUT', 'raw/topic', 'error'), ('E_RAW_LAYOUT', 'raw/sources/talks', 'error'),
                         ('E_RAW_LAYOUT', 'raw/research/draft', 'error'),
                         ('W_RAW_LEGACY', 'raw/2026-11-01-old', 'warning')} <= found, found)
        text = self.cli('raw-lint').stdout
        for path in nonconforming:
            self.assertIn(path, text)

    def test_symlink_in_kind_directory_is_not_followed(self):
        self.new_layout()
        self.write('raw/sources/2026-12-01-a/README.md', LEGACY_SOURCE)
        (self.root / 'raw/sources/2026-12-02-link').symlink_to(self.root / 'raw/sources/2026-12-01-a')
        code, data = self.raw()
        self.assertEqual(code, 1, data)
        self.assertIn(('E_RAW_PATH', 'raw/sources/2026-12-02-link'), self.codes(data))

    def test_research_unit_envelope(self):
        self.write('index.md', OKF_INDEX)
        self.new_layout()
        self.write('raw/sources/2026-12-01-a/README.md', SOURCE)
        unit = 'raw/research/2026-12-02-study/README.md'
        self.write(unit, research('/raw/sources/2026-12-01-a/README.md', '"https://example.org/x"',
                                  '/raw/sources/2026-12-09-missing/README.md', '/knowledge/index.md'))
        code, data = self.raw()
        self.assertEqual(code, 1, data)
        self.assertEqual([(f['code'], f['message'].split(':')[0]) for f in data['findings']],
                         [('W_RAW_RESEARCH_SOURCE', 'sources[1]'), ('E_RAW_RESEARCH_SOURCE', 'sources[2]'),
                          ('W_RAW_RESEARCH_SOURCE', 'sources[3]')])
        self.write(unit, research('/raw/sources/2026-12-01-a/README.md', kind=None))
        code, data = self.raw()
        self.assertEqual((code, self.codes(data)), (0, [('W_RAW_TYPE', unit)]))
        self.assertIn('type: Research', data['findings'][0]['message'])
        self.write(unit, '# Без frontmatter\n')
        self.assertEqual(self.codes(self.raw()[1]), [('E_RAW_YAML', unit)])
        (self.root / unit).unlink()
        self.assertEqual(self.codes(self.raw()[1]), [('E_RAW_ROOT', unit)])

    def test_documented_oral_source_is_clean(self):
        text = (ROOT / 'skills/wiki-query/references/raw.md').read_text(encoding='utf-8')
        section = text.split('### Устное сообщение и пересказ\n', 1)[1]
        example = section.split('```markdown\n', 1)[1].split('```', 1)[0]
        self.write('index.md', OKF_INDEX)
        self.new_layout()
        self.write('raw/sources/2026-11-11-invoice-retention/README.md', example)
        code, data = self.raw()
        self.assertEqual((code, data['findings'], data['summary']['checked']), (0, [], 1), data)
        okf = json.loads(self.cli('okf-lint', '--json').stdout)
        self.assertEqual([f for f in okf['findings'] if 'invoice-retention' in (f['path'] or '')], [])

    def test_research_without_sources_needs_no_provenance(self):
        self.new_layout()
        self.write('raw/research/2026-12-02-study/README.md', '---\ntitle: Исследование\n---\n# R\n')
        self.assertEqual(self.raw(), (0, self.raw()[1]))
        self.assertEqual(self.raw()[1]['findings'], [])

    def test_explicit_paths(self):
        self.new_layout()
        self.write('raw/sources/2026-12-01-a/README.md', LEGACY_SOURCE)
        self.write('raw/sources/talks/2026-12-01-c/README.md', LEGACY_SOURCE)
        code, data = self.raw('raw/sources/2026-12-01-a')
        self.assertEqual((code, data['findings'], data['checked']),
                         (0, [], ['raw/sources/2026-12-01-a/README.md']))
        code, data = self.raw('raw/sources/talks/2026-12-01-c')
        self.assertEqual((code, self.codes(data)),
                         (1, [('E_RAW_LAYOUT', 'raw/sources/talks/2026-12-01-c/README.md')]))


@requires_yaml
class RawLayoutConsumersTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        self.write('index.md', OKF_INDEX)
        self.write('knowledge/index.md', '# Wiki\n\n- [Тема](topic.md)\n')
        self.write('raw/sources/2026-12-01-a/README.md', SOURCE)
        self.write('raw/research/2026-12-02-study/README.md', research('/raw/sources/2026-12-01-a/README.md'))

    def test_meta_lint_accepts_new_units_as_sources(self):
        self.write('knowledge/topic.md', '---\ntype: Page\ndescription: Тема.\nsources:\n'
                                         '  - id: a\n    resource: /raw/sources/2026-12-01-a/README.md\n'
                                         '  - resource: ../raw/research/2026-12-02-study/README.md\n---\n'
                                         '# Тема\n\nФакт.[^a] [Исследование](../raw/research/2026-12-02-study/data.csv)\n'
                                         '\n[^a]: Источник.\n')
        self.write('raw/research/2026-12-02-study/data.csv', 'a\n')
        result = self.cli('meta-lint', '--json', '--kind', 'sources', '--kind', 'footnote', '--kind', 'evidence')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['findings'], [])

    def test_meta_lint_reports_link_to_new_unit_without_sources(self):
        self.write('knowledge/topic.md', '---\ntype: Page\ndescription: Тема.\n---\n'
                                         '# Тема\n\n[Источник](../raw/sources/2026-12-01-a/README.md)\n')
        data = json.loads(self.cli('meta-lint', '--json').stdout)
        self.assertIn('/raw/sources/2026-12-01-a/README.md', data['findings'][0]['message'])

    def test_okf_bundle_includes_new_units(self):
        self.write('raw/README.md', '# Первичные материалы\n')
        self.write('raw/sources/README.md', '# Источники\n')
        self.write('raw/sources/2026-12-01-a/notes.md', '# Вложение\n')
        files = {path.relative_to(self.root).as_posix() for path in _okf.bundle_files(self.root)}
        self.assertTrue({'raw/README.md', 'raw/sources/README.md', 'raw/sources/2026-12-01-a/README.md',
                         'raw/research/2026-12-02-study/README.md'} <= files, files)
        self.assertNotIn('raw/sources/2026-12-01-a/notes.md', files)
        result = self.cli('okf-scan', 'raw/research/2026-12-02-study/README.md', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_migrate_converts_source_units_only(self):
        legacy_corpus(self.root, extra=False)
        self.write('raw/sources/2026-12-03-b/README.md', LEGACY_SOURCE)
        self.write('raw/research/2026-12-04-c/README.md', '---\nx-mslvllmwiki-retrieved: "2026-12-04"\n---\n# R\n')
        self.write('raw/2026-11-01-old/README.md', LEGACY_SOURCE)
        plan = self.cli('migrate', '--json', '--raw').stdout
        self.assertIn('raw/sources/2026-12-03-b/README.md', plan)
        self.assertIn('raw/2026-11-01-old/README.md', plan)
        self.assertNotIn('raw/research/2026-12-04-c/README.md', plan)


if __name__ == '__main__':
    unittest.main()
