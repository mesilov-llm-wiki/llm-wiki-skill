import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_install(self, *args):
        return subprocess.run([sys.executable, str(ROOT / 'scripts/install.py'),
                               str(self.root), *args], capture_output=True, text=True)

    def test_dry_run_writes_nothing(self):
        result = self.run_install('--init-wiki', '--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_dry_run_names_each_agent_and_its_discovery_path(self):
        expected = {
            'codex': ('Codex', '.agents/skills/'),
            'claude': ('Claude Code', '.claude/skills/ -> .agents/skills/'),
            'opencode': ('OpenCode', '.agents/skills/'),
            'dsh': ('DeepSeek Harness', '.agents/skills/ (после .dsh/skills/ проекта)'),
        }
        for agent, (title, discovery) in expected.items():
            with self.subTest(agent=agent):
                result = self.run_install('--agent', agent, '--dry-run')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'Агент: {title}\n', result.stdout)
                self.assertIn(f'Обнаружение {title}: {discovery}\n', result.stdout)
                self.assertIn('План: .agents/skills/wiki-query/SKILL.md\n', result.stdout)
                self.assertEqual('План: .claude/skills/wiki-query' in result.stdout, agent == 'claude')
                self.assertEqual(list(self.root.iterdir()), [])

    def test_unknown_agent_rejected(self):
        result = self.run_install('--agent', 'deepseek', '--dry-run')
        self.assertEqual(result.returncode, 2)
        self.assertIn('invalid choice', result.stderr)

    def test_each_agent_repeat_install_writes_nothing(self):
        for agent in ('codex', 'claude', 'opencode', 'dsh'):
            with self.subTest(agent=agent), tempfile.TemporaryDirectory() as folder:
                self.root = Path(folder)
                first = self.run_install('--agent', agent, '--init-wiki')
                self.assertEqual(first.returncode, 0, first.stderr)
                again = self.run_install('--agent', agent, '--init-wiki')
                self.assertEqual(again.returncode, 0, again.stderr)
                self.assertIn('Файлов: 0; ссылок: 0.', again.stdout)
                self.assertNotIn('Запись: skill-version.json', again.stdout)
                self.assertEqual((self.root / '.claude').exists(), agent == 'claude')
                self.assertFalse((self.root / '.dsh').exists())

    def test_claude_alias_conflict_does_not_partially_install(self):
        alias = self.root / '.claude/skills/wiki-query'
        alias.mkdir(parents=True)
        result = self.run_install('--agent', 'claude')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Конфликт', result.stderr)
        self.assertFalse((self.root / '.agents').exists())
        self.assertFalse(alias.is_symlink())

    def test_dsh_conflict_in_shared_skills_does_not_partially_install(self):
        skill = self.root / '.agents/skills/wiki-query/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('user skill')
        result = self.run_install('--agent', 'dsh')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Конфликт', result.stderr)
        self.assertEqual(skill.read_text(), 'user skill')
        self.assertFalse((self.root / 'bin').exists())
        self.assertFalse((self.root / 'skill-version.json').exists())

    def test_install_all_agents_and_repeat_without_changes(self):
        for agent in ('codex', 'claude', 'opencode', 'dsh'):
            with self.subTest(agent=agent):
                result = self.run_install('--agent', agent, '--init-wiki')
                self.assertEqual(result.returncode, 0, result.stderr)
                manifest = json.loads((self.root / 'skill-version.json').read_text())
                self.assertEqual(manifest['repository'], 'mesilov/llm-wiki-skill')
                self.assertEqual(len(list((self.root / '.agents/skills').glob('*/SKILL.md'))), 6)
                self.assertEqual(len(list((self.root / '.agents/skills').glob('*/agents/openai.yaml'))), 6)
                self.assertIn('.agents/skills/wiki-query/agents/openai.yaml', manifest['files'])
                for name, digest in manifest['files'].items():
                    path = self.root / name
                    self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
                    self.assertEqual(path.stat().st_mode & 0o7777, manifest['modes'][name])
                self.assertFalse((self.root / 'wiki.config.json').exists())
                self.assertFalse((self.root / 'AGENTS.md').exists())
                self.assertFalse((self.root / 'wiki-maintainer.json').exists())
                self.assertIn('bin/wiki/task', manifest['files'])
        for name in ('wiki-query', 'wiki-research', 'wiki-maintainer'):
            self.assertTrue((self.root / '.claude/skills' / name).is_symlink())

    def test_preflight_conflict_does_not_partially_install(self):
        (self.root / 'knowledge').mkdir()
        original = self.root / 'knowledge/index.md'
        original.write_text('user content')
        result = self.run_install('--init-wiki')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(original.read_text(), 'user content')
        self.assertFalse((self.root / '.agents').exists())

    def test_symlink_destination_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            (self.root / '.agents').symlink_to(outside, target_is_directory=True)
            result = self.run_install()
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(list(Path(outside).iterdir()), [])

    def test_installed_cli_works_outside_source(self):
        result = self.run_install('--init-wiki')
        self.assertEqual(result.returncode, 0, result.stderr)
        for cmd in ('lint', 'status', 'find-orphans', 'raw-lint'):
            run = subprocess.run([str(self.root / 'bin/wiki' / cmd), '--json'], cwd=self.root,
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            json.loads(run.stdout)
        for name in ('GLOSSARY.md', 'log.md'):
            self.assertTrue((self.root / 'knowledge' / name).is_file())
        lint = subprocess.run([str(self.root / 'bin/wiki/lint'), '--json'], cwd=self.root,
                              capture_output=True, text=True)
        self.assertEqual(json.loads(lint.stdout)['findings'], [])

    def test_installs_doctor_for_posix_and_windows(self):
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads((self.root / 'skill-version.json').read_text())
        self.assertEqual(manifest['modes']['bin/wiki/doctor'], 0o755)
        self.assertEqual(manifest['modes']['bin/wiki/doctor.cmd'], 0o644)
        script = (self.root / 'bin/wiki/doctor.cmd').read_bytes()
        self.assertEqual(script.count(b'\n'), script.count(b'\r\n'), 'doctor.cmd must keep CRLF')
        run = subprocess.run([str(self.root / 'bin/wiki/doctor'), '--help'], cwd=self.root,
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_utr_upstream_hashes(self):
        ref = ROOT / 'skills/wiki-query/references/utr-source'
        manifest = json.loads((ref / 'manifest.json').read_text())
        for name, digest in manifest['files'].items():
            path = ref / manifest.get('local_paths', {}).get(name, name)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest, name)
