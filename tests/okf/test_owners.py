"""bin/wiki/owners: who answers for knowledge pages and what waits for review."""
import json
import unittest

from tests.okf.support import CorpusTestCase, requires_yaml, run_without_yaml, snapshot

INDEX = '''---
okf_version: "0.3"
x-mslvllmwiki-owners:
  /knowledge/finance/: "human:petrova@example.com"
  /knowledge/: "human:Ivanov@example.com"
  /knowledge/finance/tax/: "human:orlov@example.com"
---
# Wiki
'''


def page(title, *extra, generated='2026-12-10T10:00:00Z', verified=None, by='human:petrova@example.com'):
    lines = ['type: Page', f'description: "{title}."', *extra, 'generated:', '  by: agent:wiki-update',
             f'  at: {generated}']
    if verified:
        lines += ['verified:', f'  - by: {by}', f'    at: {verified}']
    return '---\n' + '\n'.join(lines) + f'\n---\n# {title}\n'


@requires_yaml
class OwnersTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        self.write('index.md', INDEX)
        self.write('knowledge/index.md', '# Знания\n')
        self.write('knowledge/log.md', '# Журнал\n')
        self.write('knowledge/hr/vacation.md', page('Отпуск'))
        self.write('knowledge/finance/budget.md', page('Бюджет', verified='2026-12-11T10:00:00Z'))
        self.write('knowledge/finance/invoices.md', page('Накладные', 'x-mslvllmwiki-owner: "human:sidorov@example.com"',
                                                         verified='2026-12-09T10:00:00Z'))
        self.write('knowledge/finance/tax/vat.md', page('НДС', verified='2026-12-11T10:00:00Z', by='agent:review'))
        self.write('knowledge/finance/old.md', page('Старая', 'status: deprecated'))

    def report(self, *args, code=0):
        result = self.cli('owners', '--json', *args)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_most_precise_rule_wins(self):
        pages = {p['path']: p for p in self.report()['pages']}
        self.assertEqual({path: (p['owner'], p['source'], p['scope']) for path, p in pages.items()}, {
            'knowledge/hr/vacation.md': ('human:ivanov@example.com', 'base', '/knowledge/'),
            'knowledge/finance/budget.md': ('human:petrova@example.com', 'section', '/knowledge/finance/'),
            'knowledge/finance/old.md': ('human:petrova@example.com', 'section', '/knowledge/finance/'),
            'knowledge/finance/invoices.md': ('human:sidorov@example.com', 'page', None),
            'knowledge/finance/tax/vat.md': ('human:orlov@example.com', 'section', '/knowledge/finance/tax/'),
        })
        self.assertEqual(pages['knowledge/finance/invoices.md']['reviewers'],
                         ['human:sidorov@example.com', 'human:petrova@example.com', 'human:ivanov@example.com'])

    def test_review_state(self):
        states = {p['path']: (p['state'], p['pending']) for p in self.report()['pages']}
        self.assertEqual(states, {
            'knowledge/hr/vacation.md': ('не проверена', True),
            'knowledge/finance/budget.md': ('проверена человеком', False),
            'knowledge/finance/old.md': ('deprecated', False),
            'knowledge/finance/invoices.md': ('проверка до последней правки', True),
            'knowledge/finance/tax/vat.md': ('подтверждена процессом', True),
        })

    def test_filters(self):
        data = self.report('--owner', 'PETROVA@example.com')
        self.assertEqual([p['path'] for p in data['pages']],
                         ['knowledge/finance/budget.md', 'knowledge/finance/old.md'])
        self.assertEqual(data['owners'], [{'owner': 'human:petrova@example.com', 'scopes': ['/knowledge/finance/'],
                                           'pages': 2, 'pending': 0}])
        self.assertEqual(self.report('--owner', 'petrova@example.com', '--pending')['pages'], [])
        self.assertEqual(len(self.report('--pending')['pages']), 3)
        self.assertEqual(self.cli('owners', '--owner', 'petrova').returncode, 2)

    def test_output_is_deterministic_and_read_only(self):
        before = snapshot(self.root)
        for args in ((), ('--json',), ('--pending',)):
            first, second = self.cli('owners', *args), self.cli('owners', *args)
            self.assertEqual((first.returncode, first.stdout), (second.returncode, second.stdout))
        self.assertEqual(snapshot(self.root), before)
        text = self.cli('owners').stdout
        self.assertLess(text.index('/knowledge/ — ivanov@example.com (база)'),
                        text.index('/knowledge/finance/ — petrova@example.com (раздел)'))
        self.assertIn('knowledge/finance/invoices.md — sidorov@example.com, проверка до последней правки', text)

    def test_corpus_without_owners(self):
        self.write('index.md', '---\nokf_version: "0.3"\n---\n# Wiki\n')
        self.write('knowledge/finance/invoices.md', page('Накладные'))
        data = self.report()
        self.assertEqual((data['owners'], data['summary']['without_owner']), ([], 5))
        self.assertIn('Без владельца', self.cli('owners').stdout)

    def test_wrong_owner_does_not_fall_back_to_section(self):
        for value in ('"team:finance"', '"human:sidorov"', 'sidorov@example.com', '["human:a@b.c"]', ''):
            with self.subTest(value=value):
                self.write('knowledge/finance/invoices.md', page('Накладные', f'x-mslvllmwiki-owner: {value}'))
                data = self.report(code=1)
                self.assertEqual([(f['code'], f['path']) for f in data['findings']],
                                 [('E_OWNER_FORMAT', 'knowledge/finance/invoices.md')])
                found = next(p for p in data['pages'] if p['path'] == 'knowledge/finance/invoices.md')
                self.assertEqual((found['owner'], found['source']), (None, 'invalid'))

    def test_wrong_section_paths(self):
        for path in ('/knowledge/sales/', '/knowledge/Finance/', '/knowledge/finance', '/raw/', '/knowledge/../knowledge/',
                     '/knowledge/finance/budget.md/', '/knowledge//finance/'):
            with self.subTest(path=path):
                self.write('index.md', f'---\nokf_version: "0.3"\nx-mslvllmwiki-owners:\n  {path}: "human:a@example.com"\n---\n')
                data = self.report(code=1)
                self.assertEqual([f['code'] for f in data['findings']], ['E_OWNER_PATH'])
                self.assertEqual(data['rules'], [])

    def test_misplaced_and_broken_metadata(self):
        self.write('index.md', '---\nokf_version: "0.3"\nx-mslvllmwiki-owner: "human:a@example.com"\n'
                               'x-mslvllmwiki-owners: "human:a@example.com"\n---\n')
        self.write('knowledge/hr/vacation.md', page('Отпуск', 'x-mslvllmwiki-owners: {}'))
        self.write('knowledge/hr/broken.md', '---\ntype: [\n---\n# X\n')
        codes = [(f['path'], f['code']) for f in self.report(code=1)['findings']]
        self.assertEqual(codes, [('index.md', 'E_OWNER_FORMAT'), ('index.md', 'E_OWNER_KEY'),
                                 ('knowledge/hr/broken.md', 'E_OWNER_FRONTMATTER'),
                                 ('knowledge/hr/vacation.md', 'E_OWNER_KEY')])

    def test_owner_keys_pass_okf_lint(self):
        result = self.cli('okf-lint', '--json', '--extension-prefix', 'x-mslvllmwiki-')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual([f for f in json.loads(result.stdout)['findings'] if f['severity'] != 'info'], [])

    def test_needs_yaml(self):
        result = run_without_yaml('owners', cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn('PyYAML', result.stderr)


if __name__ == '__main__':
    unittest.main()
