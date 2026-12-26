import hashlib
import json
import sys
import unittest
from pathlib import Path

from tests.okf.support import (BIN, OKF_INDEX, ROOT, CorpusTestCase, legacy_corpus, okf_corpus, requires_yaml,
                               run_without_yaml, snapshot)

sys.path.insert(0, str(BIN))
import _okf  # noqa: E402

SOURCE = BIN / 'okf-source'
COMMIT = '527e81aff55992be21507e97004286789126f88c'


class UpstreamTest(unittest.TestCase):
    def test_upstream_hashes_match_manifest(self):
        manifest = json.loads((SOURCE / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['commit'], COMMIT)
        self.assertEqual(set(manifest['files']), {
            'skills/okf-generate/scripts/validate.py', 'skills/okf-consume/scripts/scan.py', 'LICENSE.md'})
        for name, digest in manifest['files'].items():
            path = SOURCE / manifest.get('local_paths', {}).get(name, name)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest, name)

    def test_no_markdown_inside_cli(self):
        self.assertEqual(list(BIN.rglob('*.md')), [])

    def test_scope(self):
        for path in ('.', 'index.md', 'log.md', 'raw/x/README.md', 'knowledge/a.md'):
            self.assertTrue(_okf.in_scope(path), path)
        for path in ('README.md', 'docs/index.md', 'rawx/a.md', 'knowledge.md', 'x/knowledge/a.md'):
            self.assertFalse(_okf.in_scope(path), path)


@requires_yaml
class OkfLintTest(CorpusTestCase):
    def test_okf_lint_without_okf_version_checks_reserved_files(self):
        legacy_corpus(self.root)
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('bin/wiki/migrate', result.stderr)
        data = json.loads(result.stdout)
        self.assertIsNone(data['okf_version'])
        self.assertEqual([(f['code'], f['severity']) for f in data['findings']], [('W125', 'warning')])
        self.assertTrue(any('выключен' in note for note in data['limitations']))
        front = '---\ntitle: x\n---\n'
        self.write('knowledge/topic/index.md', front + '# Тема\n')
        self.write('knowledge/log.md', front + '# Журнал\n')
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        found = {(f['code'], f['path']) for f in json.loads(result.stdout)['findings']}
        self.assertEqual(found, {('W125', '.'), ('E004', 'knowledge/topic/index.md'),
                                 ('E006', 'knowledge/log.md')})
        text = self.cli('okf-lint')
        self.assertIn('ПРЕДУПРЕЖДЕНИЕ W125', text.stdout)
        self.assertIn('ОШИБКА E004 knowledge/topic/index.md:1', text.stdout)

    def test_okf_lint_reports_w125_for_every_way_the_mode_is_off(self):
        self.write('knowledge/index.md', '# Wiki\n')
        for name, index in (('no frontmatter', '# Wiki\n'), ('no key', '---\ntitle: x\n---\n# Wiki\n'),
                            ('not a scalar', '---\nokf_version: ["0.3"]\n---\n# Wiki\n'),
                            ('broken yaml', '---\ntitle: [\n---\n# Wiki\n')):
            with self.subTest(name=name):
                self.write('index.md', index)
                data = json.loads(self.cli('okf-lint', '--json').stdout)
                self.assertEqual([f['code'] for f in data['findings']], ['W125'], data)

    def test_okf_lint_clean_corpus(self):
        okf_corpus(self.root)
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data['okf_version'], '0.3')
        self.assertEqual((data['errors'], data['findings']), (0, []))
        self.assertEqual(data['files_checked'], 3)
        self.assertTrue(self.cli('okf-lint').stdout.rstrip().splitlines()[-1].startswith('Итог:'))

    def test_okf_lint_filters_out_of_scope(self):
        okf_corpus(self.root)
        self.write('README.md', '# Проект\n')
        self.write('docs/index.md', '---\ntitle: Site\n---\n# Docs\n')
        self.write('node_modules/pkg/log.md', '# Log\n\n## Version 1\n')
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(all(_okf.in_scope(f['path']) for f in data['findings']))
        self.assertEqual(data['filtered'], 0)  # Files outside the corpus never reach validate.py.
        self.assertEqual(data['errors'], 0)

    def test_okf_lint_reports_in_scope_error(self):
        okf_corpus(self.root)
        self.write('knowledge/log.md', '# Журнал\n\n## Без даты\n')
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        finding = json.loads(result.stdout)['findings'][0]
        self.assertEqual((finding['severity'], finding['code'], finding['path'], finding['line']),
                         ('error', 'E005', 'knowledge/log.md', 3))
        text = self.cli('okf-lint').stdout
        self.assertIn('ОШИБКА E005 knowledge/log.md:3:', text)

    def test_non_utf8_outside_corpus_is_not_read(self):
        okf_corpus(self.root)
        self.write('docs/bad.md', b'# \xff\n')
        self.write('node_modules/pkg/CHANGES.md', b'# \xe9t\xe9\n')
        for command in ('okf-lint', 'okf-scan'):
            with self.subTest(command=command):
                result = self.cli(command)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_non_utf8_inside_corpus_is_reported(self):
        okf_corpus(self.root)
        self.write('knowledge/bad.md', b'# \xff\n')
        result = self.cli('okf-lint')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertIn('validate.py', result.stderr)
        self.assertIn('knowledge/bad.md', result.stderr)
        scan = self.cli('okf-scan')
        self.assertEqual(scan.returncode, 2)
        self.assertIn('knowledge/bad.md', scan.stderr)

    def test_raw_attachments_are_material(self):
        okf_corpus(self.root)
        self.write('raw/2026-11-01-a/README.md', '---\ntype: Source\nsources:\n  - resource: "https://example.org"\n'
                                                 'x-mslvllmwiki-retrieved: "2026-11-01"\n---\n# A\n')
        self.write('raw/2026-11-01-a/bundle/index.md', '---\nokf_version: "0.3"\n---\n# Чужой bundle\n')
        self.write('raw/2026-11-01-a/log.md', '# Чужой журнал\n\n## Version 1.0\n')
        self.write('raw/2026-11-01-a/notes.md', b'# \xff\n')
        self.write('raw/2026-11-01-a/report.pdf', b'%PDF')
        self.write('docs/guide.md', '# Руководство\n')
        self.write('knowledge/b.md', '---\ntype: Page\ndescription: "B."\n---\n# B\n\n'
                                     '[Отчёт](/raw/2026-11-01-a/report.pdf), [заметки](../raw/2026-11-01-a/notes.md), '
                                     '[руководство](/docs/guide.md), [A](a.md).\n')
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual([f for f in data['findings'] if f['severity'] != 'info'], [], data['findings'])
        self.assertEqual(data['files_checked'], 5)
        scan = self.cli('okf-scan', '--json')
        self.assertEqual(scan.returncode, 0, scan.stdout + scan.stderr)
        seen = {p['path'] for p in json.loads(scan.stdout)['pages']}
        seen |= {p['path'] for p in json.loads(scan.stdout)['not_concepts']}
        self.assertEqual(seen, {'knowledge/a.md', 'knowledge/b.md', 'raw/2026-11-01-a/README.md'})

    def test_documented_envelope_on_template_gives_no_findings(self):
        # Issue #49: единица в форме из raw.md на штатном шаблоне не даёт находок, включая сведения I203.
        import re
        import shutil
        shutil.copytree(ROOT / 'templates/wiki', self.root, dirs_exist_ok=True)
        blocks = re.findall(r'```markdown\n(.*?)```', (ROOT / 'skills/wiki-query/references/raw.md').read_text(
            encoding='utf-8'), re.S)
        envelope = next(block for block in blocks if 'type: Source' in block)
        self.assertIn('x-mslvllmwiki-retrieved:', envelope)
        self.write('raw/sources/2026-11-11-article/README.md', envelope + '# Материал\n')
        result = self.cli('okf-lint', '--json')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['findings'], [])
        research = next(block for block in blocks if 'type: Research' in block)
        research = research.replace('YYYY-MM-DD-slug', '2026-11-11-article')
        self.write('raw/research/2026-11-12-question/README.md', research)
        raw = self.cli('raw-lint', '--json')
        self.assertEqual(raw.returncode, 0, raw.stdout + raw.stderr)
        self.assertEqual(json.loads(raw.stdout)['findings'], [])
        self.assertEqual(json.loads(self.cli('okf-lint', '--json').stdout)['findings'], [])

    def test_symlinked_page_outside_corpus_is_skipped(self):
        okf_corpus(self.root)
        outside = Path(self.temp.name) / 'outside.md'
        outside.write_text('# Вне\n', encoding='utf-8')
        (self.root / 'knowledge/link.md').symlink_to(outside)
        data = json.loads(self.cli('okf-lint', '--json').stdout)
        self.assertNotIn('knowledge/link.md', {f['path'] for f in data['findings']})

    def test_okf_tools_do_not_modify_files(self):
        okf_corpus(self.root)
        self.write('knowledge/log.md', '# Журнал\n\n## Без даты\n')
        before = snapshot(self.root)
        for command in ('okf-lint', 'okf-scan'):
            self.cli(command)
            self.cli(command, '--json')
        self.assertEqual(snapshot(self.root), before)


EXTENSION_PAGE = ('---\ntype: Page\ndate: 2026-01-01\nx-acme-owner: me\n'
                  'sources:\n  - resource: https://example.org/a\n    archived_at: 2026-01-02\n'
                  '    x-acme-hash: h\n'
                  'verified:\n  by: human:me\n  at: 2026-01-01T00:00:00Z\n  note: ok\n'
                  'generated: {by: human:me, tool: x}\nexecutor: {resource: run.md, host: h}\n'
                  'attester: {resource: run.md, mode: m}\n'
                  'x-acme-extra:\n  plain: 1\n---\n# A\n')
EXTENSION_KEYS = ['date', 'sources[0].archived_at', 'generated.tool', 'verified[0].note',
                  'executor.host', 'attester.mode']


@requires_yaml
class OkfLintStrictExtensionsTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        okf_corpus(self.root)
        self.write('knowledge/run.md', '---\ntype: Page\n---\n# Run\n')

    def lint(self, *args):
        result = self.cli('okf-lint', '--json', *args)
        return result.returncode, json.loads(result.stdout)

    def test_default_output_and_code_unchanged(self):
        self.write('knowledge/a.md', EXTENSION_PAGE)
        code, data = self.lint()
        self.assertEqual(code, 0, data)
        self.assertEqual([f['code'] for f in data['findings']], ['I203'])
        self.assertNotIn('extension_keys', data)

    def test_strict_reports_top_level_and_nested_keys(self):
        self.write('knowledge/a.md', EXTENSION_PAGE)
        code, data = self.lint('--strict-extensions')
        self.assertEqual(code, 1, data)
        errors = [f for f in data['findings'] if f['code'] == 'E_OKF_X_PREFIX']
        self.assertEqual([(f['severity'], f['path']) for f in errors], [('error', 'knowledge/a.md')])
        self.assertNotIn('I203', {f['code'] for f in data['findings']})
        self.assertEqual(data['extension_keys'], {'knowledge/a.md': EXTENSION_KEYS})
        self.assertEqual(data['extension_prefix'], 'x-')
        text = self.cli('okf-lint', '--strict-extensions').stdout
        self.assertIn('sources[0].archived_at', text)
        self.assertIn('Ключи без префикса x-: 6; страниц: 1.', text)

    def test_strict_nested_key_alone_fails(self):
        self.write('knowledge/a.md', '---\ntype: Page\nsources:\n  - resource: https://example.org/a\n'
                                     '    archived_at: 2026-01-02\n---\n# A\n')
        code, data = self.lint('--strict-extensions')
        self.assertEqual(code, 1, data)
        self.assertEqual(data['extension_keys'], {'knowledge/a.md': ['sources[0].archived_at']})

    def test_strict_passes_with_prefixed_keys(self):
        self.write('knowledge/a.md', '---\ntype: Page\nx-acme-date: 2026-01-01\nsources:\n'
                                     '  - resource: https://example.org/a\n    x-acme-archived: 2026-01-02\n'
                                     'x-acme-extra:\n  plain: 1\n---\n# A\n')
        code, data = self.lint('--strict-extensions')
        self.assertEqual(code, 0, data)
        self.assertEqual((data['errors'], data['extension_keys']), (0, {}))
        self.assertIn('Ключи без префикса x-: нет.', self.cli('okf-lint', '--strict-extensions').stdout)

    def test_extension_prefix_requires_producer(self):
        self.write('knowledge/a.md', '---\ntype: Page\nx-acme-owner: me\nx-other: 1\n---\n# A\n')
        code, data = self.lint('--extension-prefix', 'x-acme-')
        self.assertEqual(code, 1, data)
        self.assertEqual(data['extension_keys'], {'knowledge/a.md': ['x-other']})
        for bad in ('acme-', 'x-'):
            result = self.cli('okf-lint', '--extension-prefix', bad)
            self.assertEqual(result.returncode, 2, bad)
            self.assertIn('x-<производитель>-', result.stderr)

    def test_strict_skips_reserved_files_and_non_concepts(self):
        self.write('index.md', '---\nokf_version: "0.3"\nlicense: MIT\nowner: me\n---\n# W\n\n'
                               '* [Знания](knowledge/index.md)\n')
        self.write('knowledge/note.md', '---\ndate: 2026-01-01\n---\n# Не понятие\n')
        code, data = self.lint('--strict-extensions')
        self.assertNotIn('E_OKF_X_PREFIX', {f['code'] for f in data['findings']}, data)
        self.assertEqual(data['extension_keys'], {})

    def test_strict_not_applied_when_okf_mode_off(self):
        legacy_corpus(self.root)
        (self.root / 'index.md').unlink()
        code, data = self.lint('--strict-extensions')
        self.assertEqual(code, 0, data)
        self.assertNotIn('extension_keys', data)
        self.assertIn('--strict-extensions не применён: режим OKF выключен.', data['limitations'])

    def test_help_describes_flags(self):
        text = self.cli('okf-lint', '--help').stdout
        self.assertIn('--strict-extensions', text)
        self.assertIn('--extension-prefix', text)


@requires_yaml
class OkfScanTest(CorpusTestCase):
    def scan(self, *args):
        result = self.cli('okf-scan', '--json', *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_okf_scan_filters_and_selects_paths(self):
        okf_corpus(self.root)
        self.write('knowledge/b.md', '---\ntype: Page\n---\n# B\n')
        self.write('docs/x.md', '---\ntype: Page\n---\n# X\n')
        data = self.scan()
        self.assertEqual([p['path'] for p in data['pages']], ['knowledge/a.md', 'knowledge/b.md'])
        data = self.scan('knowledge/a.md')
        self.assertEqual([p['path'] for p in data['pages']], ['knowledge/a.md'])
        self.assertEqual(data['summary']['selected'], 1)
        self.assertEqual(self.cli('okf-scan', 'knowledge/a.md').stdout, '🔍 okf-scan: ⚪ a не проверена\n')

    def test_okf_scan_paths_through_symlinked_project(self):
        okf_corpus(self.root)
        link = Path(self.temp.name) / 'link'
        link.symlink_to(self.root, target_is_directory=True)
        data = self.scan('--project', str(link), str(link / 'knowledge/a.md'))
        self.assertEqual([p['path'] for p in data['pages']], ['knowledge/a.md'])

    def test_okf_scan_rejects_bad_paths(self):
        okf_corpus(self.root)
        self.write('docs/x.md', '---\ntype: Page\n---\n')
        for path in ('docs/x.md', 'knowledge/missing.md'):
            with self.subTest(path=path):
                self.assertEqual(self.cli('okf-scan', path).returncode, 2)

    def test_okf_scan_non_concept_requested(self):
        okf_corpus(self.root)
        self.write('knowledge/plain.md', '# Plain\n')
        data = self.scan('knowledge/plain.md')
        self.assertEqual(data['pages'], [])
        self.assertEqual(data['not_concepts'][0]['path'], 'knowledge/plain.md')

    def test_okf_scan_trust_timezones(self):
        okf_corpus(self.root)
        self.write('knowledge/t.md', '---\ntype: Page\ngenerated: {by: agent:wiki-update, at: "2026-11-22T12:00:00+03:00"}\n'
                                     'verified: {by: "human:x", at: "2026-11-22T09:00:00Z"}\n---\n')
        page = self.scan('knowledge/t.md')['pages'][0]
        self.assertEqual(page['trust'], 'human-reviewed')
        self.assertFalse(page['verified_before_change'])

    def test_okf_scan_stale_and_superseded(self):
        okf_corpus(self.root)
        self.write('knowledge/b.md', '---\ntype: Page\nstale_after: "2026-11-30"\n---\n')
        self.write('knowledge/old.md', '---\ntype: Page\nstatus: deprecated\nsuperseded_by: /knowledge/b.md\n---\n')
        data = self.scan('--now', '2026-12-01T00:00:00Z')
        pages = {p['path']: p for p in data['pages']}
        self.assertTrue(pages['knowledge/b.md']['stale'])
        self.assertFalse(pages['knowledge/a.md']['stale'])
        self.assertEqual(pages['knowledge/old.md']['replacement'], 'knowledge/b.md')
        self.assertFalse(pages['knowledge/old.md']['current'])
        text = self.cli('okf-scan', '--now', '2026-12-01T00:00:00Z').stdout
        self.assertIn('- 🛑 old — deprecated, замена → b', text)

    def test_okf_scan_rewritten_after_review_is_unverified(self):
        okf_corpus(self.root)
        self.write('knowledge/r.md', '---\ntype: Page\n'
                                     'verified: [{by: "human:Ivan-Petrov", at: "2026-11-20T10:00:00Z"}]\n'
                                     'generated: {by: "agent:wiki-update", at: "2026-11-21T10:00:00Z"}\n---\n')
        page = self.scan('knowledge/r.md')['pages'][0]
        self.assertEqual(page['trust'], 'unverified')
        self.assertTrue(page['verified_before_change'])

    def test_okf_scan_without_okf_version_warns(self):
        self.write('knowledge/index.md', '# Wiki\n')
        result = self.cli('okf-scan', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(result.stdout)['okf_version'])
        self.assertIn('bin/wiki/migrate', result.stderr)


PAGE = '---\ntype: Page\n{}---\n'
HUMAN = 'verified: {by: "human:x", at: "2026-11-22T09:00:00Z"}\n'
AGENT = 'verified: {by: "agent:check", at: "2026-11-22T09:00:00Z"}\n'
NOW = ('--now', '2026-12-01T00:00:00Z')


@requires_yaml
class OkfScanLabelTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        self.write('index.md', OKF_INDEX)

    def page(self, name, fields=''):
        self.write(f'knowledge/{name}.md', PAGE.format(fields))
        return f'knowledge/{name}.md'

    def text(self, *args):
        result = self.cli('okf-scan', *NOW, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def label(self, *args):
        return self.text(*args).rstrip('\n').split('\n\n```text\n')[0].split('\n\n✅ значит')[0]

    def test_single_page_states(self):
        cases = {
            'human': (HUMAN, '✅🧐 human проверена человеком'),
            'agent': (AGENT, '✅🤖 agent подтверждена процессом'),
            'plain': ('', '⚪ plain не проверена'),
            'draft': (HUMAN + 'status: draft\n', '⚠️ draft draft'),
            'rewritten': (HUMAN + 'generated: {by: "agent:x", at: "2026-11-23T09:00:00Z"}\n',
                          '⚠️ rewritten проверка до последней правки'),
            'stale': (HUMAN + 'stale_after: "2026-06-01"\n', '🛑 stale устарела с 2026-06-01'),
            'malformed': ('stale_after: "скоро"\n', '🛑 malformed срок не читается'),
            'odd': ('status: archived\n', '🛑 odd статус archived'),
            'gone': ('status: deprecated\n', '🛑 gone deprecated'),
        }
        for name, (fields, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.label(self.page(name, fields)), f'🔍 okf-scan: {expected}')

    def test_deprecated_names_replacement(self):
        self.page('roi-v2', HUMAN)
        old = self.page('roi', 'status: deprecated\nsuperseded_by: /knowledge/roi-v2.md\nstale_after: "2026-06-01"\n')
        self.assertEqual(self.label(old), '🔍 okf-scan: 🛑 roi deprecated, замена → roi-v2')

    def test_non_concept_and_missing_page(self):
        self.write('knowledge/plain.md', '# Plain\n')
        self.assertEqual(self.label('knowledge/plain.md'), '🔍 okf-scan: ⚠️ plain вне OKF')

    def test_nested_index_and_log_are_not_articles(self):
        self.write('knowledge/topic/index.md', '# Раздел\n')
        self.write('knowledge/topic/log.md', '# Журнал\n')
        page = self.page('topic/telegram', HUMAN)
        self.assertEqual(self.label(page, 'knowledge/topic/index.md', 'knowledge/topic/log.md'),
                         '🔍 okf-scan: ✅🧐 telegram проверена человеком')
        self.assertEqual(self.text('knowledge/topic/index.md'), '🔍 okf-scan: нет статей для проверки\n')

    def test_output_is_ready_markdown(self):
        text = self.text(self.page('telegram', HUMAN))
        self.assertEqual(text.splitlines(), [
            '🔍 okf-scan: ✅🧐 telegram проверена человеком', '',
            '✅ значит только, что механические проверки OKF чисты, а не что верен смысл.'])
        self.assertEqual(self.text(self.page('plain')), '🔍 okf-scan: ⚪ plain не проверена\n')

    def test_code_block_adds_only_what_label_lacks(self):
        bad = self.page('ok', 'stale_after: "до конца года"\n')
        self.assertEqual(self.text(bad, self.page('vk')).splitlines(), [
            '🔍 okf-scan: 2 статьи · 🛑 1 · ⚪ 1', '',
            '- 🛑 ok — срок не читается', '- ⚪ vk — не проверена', '', '```text',
            'knowledge/ok.md: stale_after «до конца года» не разбирается, страница считается устаревшей', '```'])
        hidden = self.page('old', HUMAN + 'status: deprecated\ngenerated: {by: "agent:x", at: "2026-11-23T09:00:00Z"}\n')
        self.assertEqual(self.text(hidden).splitlines(), [
            '🔍 okf-scan: 🛑 old deprecated', '', '```text',
            'knowledge/old.md: проверки старше последней правки не учтены', '```'])
        for fields in (HUMAN + 'generated: {by: "agent:x", at: "2026-11-23T09:00:00Z"}\n', 'status: archived\n'):
            self.assertNotIn('```', self.text(self.page('same', fields)))

    def test_folded_pages_are_listed_in_code_block(self):
        stale = [self.page(f's{i}', 'stale_after: "2026-06-01"\n') for i in range(6)]
        plain = [self.page(f'p{i}') for i in range(6)]
        block = self.text(*stale, *plain).split('```text\n')[1].splitlines()
        self.assertEqual(block, ['knowledge/s5.md [Page] не проверена, stable, устарела с 2026-06-01']
                         + [f'knowledge/p{i}.md [Page] не проверена, stable, без stale_after' for i in range(6)] + ['```'])

    def test_disclaimer_is_dropped_next_to_stop_mark(self):
        clean, draft = self.page('telegram', HUMAN), self.page('vk', 'status: draft\n')
        stale = self.page('roi', 'stale_after: "2026-06-01"\n')
        self.assertIn('✅ значит', self.text(clean, draft))
        self.assertNotIn('✅ значит', self.text(clean, stale))

    def test_future_term_is_named(self):
        self.assertEqual(self.label(self.page('max', 'stale_after: "2027-06-01"\n')),
                         '🔍 okf-scan: ⚪ max не проверена, свежая до 2027-06-01')
        self.assertEqual(self.label(self.page('tg', HUMAN + 'stale_after: "2027-06-01"\n')),
                         '🔍 okf-scan: ✅🧐 tg проверена человеком, свежая до 2027-06-01')
        plain = [self.page(f'p{i}', 'stale_after: "2027-06-01"\n' if i == 0 else '') for i in range(6)]
        self.assertEqual(self.label(*plain), '🔍 okf-scan: 6 статей · ⚪ 6')

    def test_several_pages_sorted_by_class_then_path(self):
        paths = [self.page('platforms/telegram', HUMAN), self.page('platforms/bot', AGENT),
                 self.page('analytics/index'), self.page('dzen'),
                 self.page('analytics/roi', HUMAN + 'stale_after: "2026-06-01"\n'),
                 self.page('vk', 'status: draft\n')]
        self.assertEqual(self.label(*paths).splitlines(), [
            '🔍 okf-scan: 5 статей · 🛑 1 · ⚠️ 1 · ⚪ 1 · ✅🤖 1 · ✅🧐 1', '',
            '- 🛑 roi — устарела с 2026-06-01',
            '- ⚠️ vk — draft',
            '- ⚪ dzen — не проверена',
            '- ✅🤖 bot — подтверждена процессом',
            '- ✅🧐 telegram — проверена человеком'])

    def test_same_names_get_folder(self):
        paths = [self.page('x/roi', HUMAN), self.page('y/roi', HUMAN)]
        self.assertEqual(self.label(*paths).splitlines(), [
            '🔍 okf-scan: 2 статьи · ✅🧐 2', '',
            '- ✅🧐 x/roi — проверена человеком', '- ✅🧐 y/roi — проверена человеком'])

    def test_long_classes_fold(self):
        stale = [self.page(f's{i}', 'stale_after: "2026-06-01"\n') for i in range(7)]
        plain = [self.page(f'p{i}') for i in range(6)]
        lines = self.label(*stale, *plain).splitlines()
        self.assertEqual(lines[0], '🔍 okf-scan: 13 статей · 🛑 7 · ⚪ 6')
        self.assertEqual(lines[2:], [f'- 🛑 s{i} — устарела с 2026-06-01' for i in range(5)]
                         + ['- 🛑 ещё 2', '- ⚪ 6 — не проверена'])
        self.assertEqual(self.label(*plain), '🔍 okf-scan: 6 статей · ⚪ 6')

    def test_plural_forms(self):
        for count, word in ((1, 'статья'), (2, 'статьи'), (5, 'статей'), (11, 'статей'), (21, 'статья'),
                            (22, 'статьи'), (112, 'статей')):
            self.assertEqual(_okf.plural(count), f'{count} {word}')

    def test_okf_off_prefix(self):
        (self.root / 'index.md').unlink()
        self.assertEqual(self.label(self.page('plain')), '🔍 okf-scan: 🔌 OKF выключен · ⚪ plain не проверена')
        self.page('other')
        self.assertTrue(self.label().startswith('🔍 okf-scan: 🔌 OKF выключен · 2 статьи · ⚪ 2'))

    def test_json_has_label(self):
        result = self.cli('okf-scan', '--json', *NOW, self.page('telegram', HUMAN))
        self.assertEqual(json.loads(result.stdout)['label'], '🔍 okf-scan: ✅🧐 telegram проверена человеком')

    def test_failure_is_a_label(self):
        self.page('plain')
        result = self.cli('okf-scan', 'knowledge/missing.md')
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith('🔍 okf-scan: ❌ проверка не выполнена: Нет файла'), result.stderr)


class WithoutYamlTest(CorpusTestCase):
    def test_okf_tools_without_yaml_exit_2(self):
        okf_corpus(self.root)
        for command in ('okf-lint', 'okf-scan'):
            with self.subTest(command=command):
                result = run_without_yaml(command, cwd=self.root)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('requirements.txt', result.stderr)
                self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__':
    unittest.main()
