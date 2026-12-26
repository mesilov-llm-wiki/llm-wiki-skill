"""Codex UI metadata for installable skills: agents/openai.yaml."""
import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ('wiki-query', 'wiki-ingest', 'wiki-update', 'wiki-lint', 'wiki-research',
          'wiki-maintainer')
FIELDS = ('display_name', 'short_description', 'default_prompt')
LINE = re.compile(r'  ([a-z_]+): "([^"\\]*)"')


def parse_interface(text):
    """Parse the flat `interface:` mapping without PyYAML: quoted strings only."""
    lines = text.splitlines()
    if not lines or lines[0] != 'interface:':
        raise ValueError('первая строка должна быть interface:')
    values = {}
    for line in lines[1:]:
        match = LINE.fullmatch(line)
        if not match:
            raise ValueError(f'неожиданная строка: {line!r}')
        key, value = match.groups()
        if key in values:
            raise ValueError(f'повтор ключа {key}')
        values[key] = value
    return values


class SkillMetadataTest(unittest.TestCase):
    def metadata(self, skill):
        path = ROOT / 'skills' / skill / 'agents/openai.yaml'
        self.assertTrue(path.is_file(), path)
        text = path.read_text(encoding='utf-8')
        self.assertTrue(text.endswith('\n') and not text.endswith('\n\n'), path)
        return text, parse_interface(text)

    def test_each_skill_has_interface_fields(self):
        for skill in SKILLS:
            with self.subTest(skill=skill):
                _, values = self.metadata(skill)
                self.assertEqual(tuple(values), FIELDS)
                for key in FIELDS:
                    self.assertTrue(values[key].strip(), key)
                self.assertLessEqual(len(values['short_description']), 64)
                self.assertIn(f'${skill}', values['default_prompt'])
                for other in SKILLS:
                    if other != skill:
                        self.assertNotIn(f'${other}', values['default_prompt'])

    def test_display_names_are_unique(self):
        names = [self.metadata(skill)[1]['display_name'] for skill in SKILLS]
        self.assertEqual(len(set(names)), len(names))

    @unittest.skipUnless(importlib.util.find_spec('yaml'), 'нужен PyYAML для сверки разбора')
    def test_pyyaml_reads_same_values(self):
        import yaml
        for skill in SKILLS:
            with self.subTest(skill=skill):
                text, values = self.metadata(skill)
                self.assertEqual(yaml.safe_load(text), {'interface': values})


if __name__ == '__main__':
    unittest.main()
