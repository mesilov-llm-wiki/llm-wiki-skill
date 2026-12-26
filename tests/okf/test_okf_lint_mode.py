import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

from tests.okf.support import (OKF_INDEX, ROOT, CorpusTestCase, legacy_corpus, requires_yaml,
                               run_without_yaml, snapshot)

BASE = '784b489'


def lint_json(case, *args):
    result = case.cli('lint', '--json', *args)
    return result.returncode, json.loads(result.stdout)


class OkfModeLintTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        self.write('index.md', OKF_INDEX)
        self.write('knowledge/index.md', '# Wiki\n\n- [A](a.md)\n')
        self.write('knowledge/GLOSSARY.md', '# Глоссарий\n')
        self.write('knowledge/log.md', '# Журнал\n')

    def codes(self):
        return {(f['code'], f['path']) for f in lint_json(self)[1]['findings']}

    def test_absolute_link_resolves_in_okf_mode(self):
        self.write('knowledge/a.md', '[B](/knowledge/b.md)\n')
        self.write('knowledge/b.md', '# B\n')
        code, data = lint_json(self)
        self.assertEqual(code, 0, data)
        self.assertEqual(data['findings'], [])

    def test_missing_absolute_target_in_okf_mode(self):
        self.write('knowledge/a.md', '[B](/knowledge/missing.md)\n[Esc](/../outside.md)\n')
        self.assertTrue({('E_LINK_MISSING', 'knowledge/a.md'), ('E_LINK_ESCAPE', 'knowledge/a.md')}
                        <= self.codes())

    def test_windows_and_file_links_stay_errors_in_okf_mode(self):
        self.write('knowledge/a.md', '[W](C:/x.md)\n[F](file:///x.md)\n[N](//host/x.md)\n')
        findings = [f for f in lint_json(self)[1]['findings'] if f['code'] == 'E_LINK_ABSOLUTE']
        self.assertEqual(len(findings), 3)

    def test_footnotes_ignored_in_okf_mode(self):
        self.write('knowledge/a.md', 'Утверждение.[^s1]\n\n[^s1]: GA4 schema и [B](missing.md)\n')
        code, data = lint_json(self)
        self.assertEqual(code, 1)
        self.assertEqual([f['message'] for f in data['findings']], ['цель не существует: missing.md'])

    def test_superseded_target_not_orphan(self):
        self.write('knowledge/a.md', '---\ntype: Page\nstatus: deprecated\nsuperseded_by: /knowledge/new.md\n---\n# A\n')
        self.write('knowledge/new.md', '# New\n')
        self.write('knowledge/rel.md', '---\nsuperseded_by: "new2.md"\n---\n')
        self.write('knowledge/new2.md', '# New2\n')
        self.assertNotIn(('W_ORPHAN', 'knowledge/new.md'), self.codes())
        self.assertNotIn(('W_ORPHAN', 'knowledge/new2.md'), self.codes())
        orphans = json.loads(self.cli('find-orphans', '--json').stdout)['orphans']
        self.assertEqual(orphans, ['knowledge/rel.md'])

    def test_affected_reports_superseded_by(self):
        self.write('knowledge/a.md', '---\nsuperseded_by: /knowledge/new.md\n---\n# A\n')
        self.write('knowledge/new.md', '# New\n')
        matches = json.loads(self.cli('affected', 'knowledge/new.md', '--json').stdout)['matches']
        self.assertIn('замена', matches['knowledge/a.md'])

    def test_root_index_links_checked_in_okf_mode(self):
        self.write('knowledge/a.md', '# A\n')
        self.write('index.md', OKF_INDEX + '* [Нет](missing.md)\n')
        self.assertIn(('E_LINK_MISSING', 'index.md'), self.codes())

    def test_lint_without_yaml_in_okf_mode(self):
        self.write('knowledge/a.md', '[B](/knowledge/b.md)\n')
        self.write('knowledge/b.md', '# B\n')
        for command in ('lint', 'find-orphans', 'status'):
            result = run_without_yaml(command, '--json', cwd=self.root)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            json.loads(result.stdout)

    def test_broken_root_frontmatter_does_not_crash(self):
        self.write('index.md', '---\nokf_version: "0.3"\ntitle: [\n---\n# Wiki\n')
        self.write('knowledge/a.md', '[B](/knowledge/a.md)\n')
        code, data = lint_json(self)
        self.assertEqual(code, 0, data)

    def test_status_okf_line(self):
        self.write('knowledge/a.md', '# A\n')
        result = self.cli('status')
        self.assertIn('okf_version: 0.3', result.stdout)
        self.assertNotIn('migrate', result.stdout)
        data = json.loads(self.cli('status', '--json').stdout)
        self.assertEqual(data['okf_version'], '0.3')
        self.assertNotIn('okf_migration', data)


class ReservedFrontmatterTest(CorpusTestCase):
    """SPEC OKF §8 и §9: у вложенного index.md и у любого log.md нет frontmatter."""

    FRONT = '---\ntitle: x\n---\n'

    def setUp(self):
        super().setUp()
        self.write('knowledge/index.md', '# Wiki\n\n- [Тема](topic/index.md)\n')
        self.write('knowledge/topic/index.md', '# Тема\n')
        self.write('knowledge/GLOSSARY.md', '# Глоссарий\n')
        self.write('knowledge/log.md', '# Журнал\n')

    def reserved(self, *args):
        code, data = lint_json(self, *args)
        return code, [(f['code'], f['path'], f['line'], f['severity']) for f in data['findings']
                      if f['code'] in ('E_INDEX_FRONTMATTER', 'E_LOG_FRONTMATTER')]

    def test_clean_reserved_files_give_no_findings(self):
        for okf in (False, True):
            with self.subTest(okf=okf):
                if okf:
                    self.write('index.md', OKF_INDEX)
                    self.write('log.md', '# Журнал пучка\n')
                code, data = lint_json(self)
                self.assertEqual((code, data['findings']), (0, []))

    def test_nested_index_and_log_frontmatter_in_both_modes(self):
        self.write('knowledge/topic/index.md', self.FRONT + '# Тема\n')
        self.write('knowledge/log.md', self.FRONT + '# Журнал\n')
        expected = [('E_LOG_FRONTMATTER', 'knowledge/log.md', 1, 'error'),
                    ('E_INDEX_FRONTMATTER', 'knowledge/topic/index.md', 1, 'error')]
        for okf in (False, True):
            with self.subTest(okf=okf):
                if okf:
                    self.write('index.md', OKF_INDEX)
                self.assertEqual(self.reserved(), (1, expected))
                self.assertEqual(self.reserved('--dry-run'), (1, expected))
                text = self.cli('lint', '--dry-run').stdout
                self.assertIn('ОШИБКА E_INDEX_FRONTMATTER knowledge/topic/index.md:1:', text)
                self.assertIn('ОШИБКА E_LOG_FRONTMATTER knowledge/log.md:1:', text)

    def test_knowledge_index_is_nested(self):
        self.write('knowledge/index.md', self.FRONT + '# Wiki\n\n- [Тема](topic/index.md)\n')
        self.assertEqual(self.reserved()[1], [('E_INDEX_FRONTMATTER', 'knowledge/index.md', 1, 'error')])

    def test_root_index_frontmatter_allowed_and_root_log_checked(self):
        self.write('index.md', OKF_INDEX)
        self.write('log.md', self.FRONT + '# Журнал пучка\n')
        self.assertEqual(self.reserved()[1], [('E_LOG_FRONTMATTER', 'log.md', 1, 'error')])

    def test_crlf_and_bom_count_as_frontmatter(self):
        for name, content in (('crlf', '---\r\ntitle: x\r\n---\r\n# Тема\r\n'),
                              ('bom', '\ufeff' + self.FRONT + '# Тема\n'),
                              ('unclosed', '---\n# Тема\n')):
            with self.subTest(name=name):
                self.write('knowledge/topic/index.md', content)
                self.write('knowledge/log.md', content)
                self.assertEqual(sorted(code for code, *_ in self.reserved()[1]),
                                 ['E_INDEX_FRONTMATTER', 'E_LOG_FRONTMATTER'])

    def test_not_frontmatter(self):
        for name, content in (('late', '# Тема\n\n---\ntitle: x\n---\n'), ('blank', '\n---\ntitle: x\n---\n'),
                              ('spaces', '--- \ntitle: x\n---\n'), ('long', '----\n'), ('empty', '')):
            with self.subTest(name=name):
                self.write('knowledge/topic/index.md', content)
                self.write('knowledge/log.md', content)
                self.assertEqual(self.reserved()[1], [])

    def test_raw_attachments_and_hidden_folders_are_not_checked(self):
        self.write('raw/README.md', '# Материалы\n')
        self.write('raw/2026-11-01-bundle/README.md', '# Снимок\n')
        self.write('raw/2026-11-01-bundle/docs/index.md', self.FRONT)
        self.write('raw/2026-11-01-bundle/log.md', self.FRONT)
        self.write('knowledge/.drafts/index.md', self.FRONT)
        self.assertEqual(self.reserved()[1], [])

    def test_symlink_out_of_project_is_not_read(self):
        outside = self.root.parent / 'outside-log.md'
        outside.write_text(self.FRONT, encoding='utf-8')
        self.addCleanup(outside.unlink)
        (self.root / 'knowledge/log.md').unlink()
        (self.root / 'knowledge/log.md').symlink_to(outside)
        code, data = lint_json(self)
        codes = [f['code'] for f in data['findings']]
        self.assertIn('E_FILE_ESCAPE', codes)
        self.assertNotIn('E_LOG_FRONTMATTER', codes)

    def test_without_root_index_and_without_yaml(self):
        self.write('knowledge/log.md', self.FRONT + '# Журнал\n')
        self.assertFalse((self.root / 'index.md').exists())
        result = run_without_yaml('lint', '--json', cwd=self.root)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('E_LOG_FRONTMATTER', [f['code'] for f in json.loads(result.stdout)['findings']])

    def test_lint_does_not_write(self):
        self.write('knowledge/topic/index.md', self.FRONT + '# Тема\n')
        self.write('knowledge/log.md', self.FRONT + '# Журнал\n')
        before = snapshot(self.root)
        self.cli('lint', '--dry-run')
        self.cli('lint', '--json')
        self.assertEqual(snapshot(self.root), before)


class ModeOffTest(CorpusTestCase):
    def test_absolute_link_still_error_without_mode(self):
        self.write('knowledge/index.md', '[B](/knowledge/b.md)\n')
        self.write('knowledge/b.md', '# B\n')
        self.assertIn('E_LINK_ABSOLUTE', self.cli('lint').stdout)

    def test_footnotes_keep_v020_behaviour_without_mode(self):
        self.write('knowledge/index.md', 'Утверждение.[^s1]\n\n[^s1]: GA4 schema\n')
        self.assertIn('цель не существует: GA4', self.cli('lint').stdout)

    def test_status_migration_line(self):
        self.write('knowledge/index.md', '# Wiki\n')
        result = self.cli('status')
        self.assertIn('okf: выключен; миграция доступна: bin/wiki/migrate (без флагов — только план)',
                      result.stdout)
        data = json.loads(self.cli('status', '--json').stdout)
        self.assertIsNone(data['okf_version'])
        self.assertEqual(data['okf_migration'], 'bin/wiki/migrate')

    def test_mode_off_matches_base(self):
        legacy_corpus(self.root)
        self.write('knowledge/abs.md', '[A](/knowledge/topic.md)\n[^n]: note\n')
        self.write('knowledge/superseded.md', '---\nsuperseded_by: /knowledge/orphan.md\n---\n')
        self.write('knowledge/orphan.md', '# Orphan\n')
        self.write('raw/2026-11-02-sources/README.md',
                   '---\nsources:\n  - resource: x\nretrieved: "2026-11-02"\n---\n')
        with tempfile.TemporaryDirectory() as folder:
            archive = subprocess.run(['git', '-C', str(ROOT), 'archive', BASE, 'bin/wiki'],
                                     capture_output=True, check=True).stdout
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                tar.extractall(folder)
            base_bin = Path(folder) / 'bin/wiki'
            commands = [('lint',), ('find-orphans',), ('affected', 'knowledge/orphan.md'), ('status',)]
            if importlib_yaml():
                commands.append(('raw-lint',))
            for command in commands:
                with self.subTest(command=command):
                    old = subprocess.run([sys.executable, str(base_bin / command[0]), *command[1:], '--json'],
                                         cwd=self.root, capture_output=True, text=True)
                    new = self.cli(*command, '--json')
                    self.assertEqual(new.returncode, old.returncode, new.stdout)
                    new_data = json.loads(new.stdout)
                    if command[0] == 'status':
                        self.assertEqual(new_data.pop('okf_version'), None)
                        self.assertEqual(new_data.pop('okf_migration'), 'bin/wiki/migrate')
                        # Сигналы размера (issue #17) добавлены после 0.2.0 и от режима не зависят.
                        self.assertIsInstance(new_data.pop('knowledge_words'), int)
                        self.assertIsInstance(new_data.pop('longest_pages'), list)
                    if command[0] == 'raw-lint':
                        # Раскладка raw/sources/ и raw/research/ (issue #60) добавлена после 0.2.0:
                        # прежняя раскладка даёт одно предупреждение, код выхода прежний.
                        self.assertEqual(new_data.pop('layout')['scheme'], 'legacy')
                        legacy = [f for f in new_data['findings'] if f['code'] == 'W_RAW_LEGACY']
                        self.assertEqual([f['path'] for f in legacy], ['raw'])
                        new_data['findings'] = [f for f in new_data['findings'] if f not in legacy]
                        new_data['summary']['warnings'] -= len(legacy)
                        # Прежний ключ даты с 0.5 — ошибка в обоих режимах (issue #94).
                        old_key = [f for f in new_data['findings'] if f['code'] == 'E_RAW_OLD_KEY']
                        self.assertEqual(len(old_key), 2)
                        new_data['findings'] = [f for f in new_data['findings'] if f not in old_key]
                        new_data['summary']['errors'] -= len(old_key)
                    if command[0] == 'lint':
                        # Проверка журнала (issue #41) добавлена после 0.2.0: предупреждения в обоих режимах.
                        log = [f for f in new_data['findings'] if f['code'].startswith('W_LOG_')]
                        self.assertEqual([(f['code'], f['line']) for f in log],
                                         [('W_LOG_HEADING', 20), ('W_LOG_HEADING', 24), ('W_LOG_ORDER', 24)])
                        new_data['findings'] = [f for f in new_data['findings'] if f not in log]
                        new_data['warnings'] -= len(log)
                    self.assertEqual(new_data, json.loads(old.stdout))


def importlib_yaml():
    import importlib.util
    return importlib.util.find_spec('yaml') is not None


@requires_yaml
class RawLintOkfTest(CorpusTestCase):
    def setUp(self):
        super().setUp()
        self.write('knowledge/index.md', '# Wiki\n')
        (self.root / 'raw/sources').mkdir(parents=True)
        (self.root / 'raw/research').mkdir()

    def raw(self):
        result = self.cli('raw-lint', '--json')
        return result.returncode, json.loads(result.stdout)

    def test_raw_lint_sources_form_and_type_warning(self):
        self.write('index.md', OKF_INDEX)
        unit = 'raw/sources/2026-11-01-a/README.md'
        self.write(unit, '---\nsources:\n  - resource: "https://example.org"\nx-mslvllmwiki-retrieved: "2026-11-01"\n---\n')
        code, data = self.raw()
        self.assertEqual(code, 0, data)
        self.assertEqual([f['code'] for f in data['findings']], ['W_RAW_TYPE'])
        self.write(unit, '---\ntype: Source\nsources:\n  - resource: "https://example.org"\nx-mslvllmwiki-retrieved: "2026-11-01"\n---\n')
        self.assertEqual(self.raw(), (0, self.raw()[1]))
        self.assertEqual(self.raw()[1]['findings'], [])
        for bad in ('sources: []', 'sources:\n  - resource: ""', 'sources:\n  - id: x', 'sources: "x"'):
            with self.subTest(bad=bad):
                self.write(unit, f'---\ntype: Source\n{bad}\nx-mslvllmwiki-retrieved: "2026-11-01"\n---\n')
                code, data = self.raw()
                self.assertEqual(code, 1, data)
                finding = data['findings'][0]
                self.assertEqual(finding['code'], 'E_RAW_SOURCE')
                self.assertIn('sources[].resource', finding['message'])

    def test_retrieved_key_in_okf_mode(self):
        self.write('index.md', OKF_INDEX)
        unit = 'raw/sources/2026-11-01-a/README.md'
        head = '---\ntype: Source\nsources:\n  - resource: "https://example.org"\n'
        self.write(unit, head + 'x-mslvllmwiki-retrieved: "2026-11-01"\n---\n')
        self.assertEqual(self.raw(), (0, self.raw()[1]))
        self.assertEqual(self.raw()[1]['findings'], [])
        for keys in ('retrieved: "2026-11-01"\n', 'x-llmwiki-retrieved: "2026-11-01"\n',
                     'x-llmwiki-retrieved: "2026-11-01"\nx-mslvllmwiki-retrieved: "2026-11-01"\n'):
            with self.subTest(keys=keys):
                self.write(unit, head + keys + '---\n')
                code, data = self.raw()
                self.assertEqual(code, 1, data)
                self.assertEqual([(f['code'], f['severity']) for f in data['findings']],
                                 [('E_RAW_OLD_KEY', 'error')])
                self.assertIn('x-mslvllmwiki-retrieved', data['findings'][0]['message'])
                self.assertIn('bin/wiki/migrate --raw', data['findings'][0]['message'])
        for keys, codes in (('x-mslvllmwiki-retrieved: "2026-02-30"\n', ['E_RAW_DATE']),
                            ('', ['E_RAW_DATE'])):
            with self.subTest(keys=keys):
                self.write(unit, head + keys + '---\n')
                code, data = self.raw()
                self.assertEqual(code, 1, data)
                self.assertEqual(sorted(f['code'] for f in data['findings']), sorted(codes))
                date = next(f for f in data['findings'] if f['code'] == 'E_RAW_DATE')
                self.assertIn('x-mslvllmwiki-retrieved', date['message'])

    def test_sources_form_rejected_without_mode(self):
        self.write('raw/sources/2026-11-01-a/README.md',
                   '---\nsources:\n  - resource: "https://example.org"\nx-mslvllmwiki-retrieved: "2026-11-01"\n---\n')
        code, data = self.raw()
        self.assertEqual(code, 1)
        self.assertEqual([f['code'] for f in data['findings']], ['E_RAW_SOURCE'])

    def test_migrated_raw_unit_passes_raw_lint(self):
        legacy_corpus(self.root)
        for kind in ('sources', 'research'):
            (self.root / 'raw' / kind).rmdir()
        result = self.cli('migrate', '--write', '--raw')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        code, data = self.raw()
        # migrate не переносит единицы между папками: остаётся только предупреждение о раскладке.
        self.assertEqual((code, [f['code'] for f in data['findings']]), (0, ['W_RAW_LEGACY']))


if __name__ == '__main__':
    unittest.main()
