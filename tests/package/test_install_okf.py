import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.okf.support import HAS_YAML

ROOT = Path(__file__).resolve().parents[2]
NEW_FILES = ('bin/wiki/okf-lint', 'bin/wiki/okf-scan', 'bin/wiki/meta-lint', 'bin/wiki/migrate',
             'bin/wiki/_frontmatter.py', 'bin/wiki/_okf.py', 'bin/wiki/_meta.py', 'bin/wiki/_migrate.py',
             'bin/wiki/okf-source/skills/okf-generate/scripts/validate.py',
             'bin/wiki/okf-source/skills/okf-consume/scripts/scan.py',
             'bin/wiki/okf-source/LICENSE', 'bin/wiki/okf-source/manifest.json')


class InstallOkfTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/install.py'), str(self.root),
                                 '--init-wiki', '--agent', 'claude'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def run_cli(self, command, *args):
        return subprocess.run([str(self.root / 'bin/wiki' / command), *args], cwd=self.root,
                              capture_output=True, text=True)

    def test_init_wiki_is_okf_mode(self):
        status = json.loads(self.run_cli('status', '--json').stdout)
        self.assertEqual(status['okf_version'], '0.3')
        self.assertNotIn('okf_migration', status)

    @unittest.skipUnless(HAS_YAML, 'нужен PyYAML')
    def test_init_wiki_passes_all_checks(self):
        for command in ('lint', 'raw-lint', 'okf-lint', 'meta-lint'):
            with self.subTest(command=command):
                result = self.run_cli(command, '--json')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                data = json.loads(result.stdout)
                self.assertEqual(data['findings'], [], command)
        migrate = json.loads(self.run_cli('migrate', '--json', '--raw').stdout)
        self.assertEqual((migrate['steps'], migrate['blockers']), ([], []))

    def test_new_files_installed_maintainer_skill_absent(self):
        manifest = json.loads((self.root / 'skill-version.json').read_text())
        for name in NEW_FILES:
            with self.subTest(name=name):
                path = self.root / name
                self.assertTrue(path.is_file())
                self.assertIn(name, manifest['files'])
                self.assertEqual(path.stat().st_mode & 0o7777, manifest['modes'][name])
        for name in ('okf-lint', 'okf-scan', 'meta-lint', 'migrate'):
            self.assertEqual(manifest['modes'][f'bin/wiki/{name}'], 0o755)
        for folder in ('.agents/skills', '.claude/skills'):
            self.assertFalse((self.root / folder / 'llm-wiki-maintainer').exists())
        self.assertFalse(any('llm-wiki-maintainer' in name for name in manifest['files']))

    def test_existing_root_index_is_a_conflict(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'index.md').write_text('# Свой индекс\n', encoding='utf-8')
            result = subprocess.run([sys.executable, str(ROOT / 'scripts/install.py'), folder, '--init-wiki'],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertEqual((Path(folder) / 'index.md').read_text(encoding='utf-8'), '# Свой индекс\n')
            self.assertFalse((Path(folder) / 'knowledge').exists())


if __name__ == '__main__':
    unittest.main()
