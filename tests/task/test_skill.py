"""Rules that wiki-maintainer and the shared contract must state."""
import unittest

from tests.task.support import ROOT

REFS = ROOT / 'skills/wiki-query/references'


class MaintainerSkillTest(unittest.TestCase):
    def setUp(self):
        self.contract = ' '.join((REFS / 'contract.md').read_text(encoding='utf-8').split())
        self.skill = (ROOT / 'skills/wiki-maintainer/SKILL.md').read_text(encoding='utf-8')

    def test_contract_names_standing_permission(self):
        self.assertIn('`wiki-maintainer.json` в default branch', self.contract)
        self.assertIn('Слияние требует `merge: auto` или запроса', self.contract)

    def test_skill_uses_task_commands_and_pinned_merge(self):
        for text in ('bin/wiki/task config', 'bin/wiki/task create', 'bin/wiki/task check',
                     'bin/wiki/task list', 'bin/wiki/task after-merge', 'bin/wiki/task finish',
                     '--match-head-commit', '--sha', '--auto-merge=false', 'Влито в'):
            self.assertIn(text, self.skill)

    def test_skill_covers_fresh_base_moved_edits_and_rebase(self):
        for text in ('git fetch origin', 'Правка уже сделана в основном checkout', '--force-with-lease'):
            self.assertIn(text, self.skill)

    def test_skill_is_short(self):
        self.assertLessEqual(len(self.skill.splitlines()), 110)


if __name__ == '__main__':
    unittest.main()
