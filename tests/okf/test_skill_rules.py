"""The OKF rules that skills must state; wording is checked only where it fixes a rule."""
import unittest

from tests.okf.support import ROOT

SKILLS = ROOT / 'skills'
REFS = SKILLS / 'wiki-query/references'


def read(path):
    return path.read_text(encoding='utf-8')


class SkillRulesTest(unittest.TestCase):
    def setUp(self):
        self.contract = read(REFS / 'contract.md')
        self.skills = {name: read(SKILLS / name / 'SKILL.md')
                       for name in ('wiki-query', 'wiki-ingest', 'wiki-update', 'wiki-lint',
                                    'wiki-research', 'wiki-maintainer')}

    def test_contract_defines_okf_mode_and_profile(self):
        for text in ('## Режим OKF', 'okf_version', '`type`', '`description`', '`sources`',
                     '`status: deprecated`', '`superseded_by`', '[^id]', '/raw/sources/YYYY-MM-DD-slug/README.md'):
            self.assertIn(text, self.contract)

    def test_contract_forbids_inventing_trust_fields(self):
        self.assertIn('Не ставь `verified` своему тексту', self.contract)
        self.assertIn('не придумывай `stale_after`', self.contract)
        self.assertIn('по сроку из источника', self.contract)

    def test_generated_on_content_edit_only(self):
        self.assertIn('agent:<навык>', self.contract)
        self.assertIn('date -u +%Y-%m-%dT%H:%M:%SZ', self.contract)
        self.assertIn('Форматирование и починка ссылок `generated.at` не меняют', self.contract)
        for name in ('wiki-ingest', 'wiki-update', 'wiki-research'):
            self.assertIn('`generated`', self.skills[name], name)

    def test_verified_actor_rule(self):
        for text in ('human:<id>', 'git config user.email', 'по нему проверка сопоставляется с владельцем',
                     'спроси человека'):
            self.assertIn(text, self.contract)

    def test_skills_never_run_migrate(self):
        self.assertIn('Навыки `wiki-*` мигратор не запускают и не предлагают', self.contract)
        for name, text in self.skills.items():
            self.assertNotIn('migrate --write', text, name)

    def test_checks_after_write_in_okf_mode(self):
        for text in ('bin/wiki/okf-lint', 'bin/wiki/meta-lint'):
            self.assertIn(text, self.contract)
            self.assertIn(text, self.skills['wiki-lint'])

    def test_query_uses_okf_scan_rules(self):
        query = self.skills['wiki-query']
        for text in ('bin/wiki/okf-scan', 'метаданные не проверены', 'PyYAML',
                     'дословно', '🔍 okf-scan: ❌ проверка не выполнена: <причина>'):
            self.assertIn(text, query)

    def test_query_reads_policy_first(self):
        query = self.skills['wiki-query']
        self.assertIn('До работы с вопросом прочитай [политику чтения](references/reading-policy.md)', query)
        # The shared rules live only in the policy, not in a second copy in the skill.
        for text in ('status: deprecated', 'superseded_by', 'stale_after', 'Устаревшее не значит ложное',
                     '_Avoid_', 'Пример:'):
            self.assertNotIn(text, query)


    def test_research_checks_okf_after_write(self):
        research = self.skills['wiki-research']
        for text in ('`sources`', '[^id]', '`verified`', '`stale_after`', 'okf-lint', 'meta-lint'):
            self.assertIn(text, research)

    def test_update_uses_deprecation_for_redirects(self):
        self.assertIn('status: deprecated', self.skills['wiki-update'])
        self.assertIn('superseded_by', self.skills['wiki-update'])

    def test_contract_shows_source_id_for_footnotes(self):
        self.assertIn('  - id: ', self.contract)
        self.assertIn('    resource: /raw/sources/YYYY-MM-DD-slug/README.md', self.contract)

    def test_stale_after_of_replaced_claim(self):
        self.assertIn('новый срок не придумывай', self.contract)

    def test_extension_keys_rule(self):
        self.assertIn('`x-mslvllmwiki-<имя>` (SPEC OKF §4.1)', self.contract)

    def test_log_entry_placement(self):
        self.assertIn('под вводным текстом', read(REFS / 'glossary.md'))

    def test_raw_envelope_okf_form(self):
        raw = read(REFS / 'raw.md')
        for text in ('type: Source', 'sources:', '- resource:', 'x-mslvllmwiki-retrieved:', 'W_RAW_TYPE', 'E_RAW_OLD_KEY', 'x-mslvllmwiki-<имя>'):
            self.assertIn(text, raw)

    def test_raw_layout_rules(self):
        raw = read(REFS / 'raw.md')
        for text in ('raw/sources/YYYY-MM-DD-slug/README.md', 'raw/research/YYYY-MM-DD-slug/README.md',
                     'type: Research', 'E_RAW_LAYOUT', 'E_RAW_STRAY', 'W_RAW_LEGACY',
                     '## Переход на раскладку sources/research', 'bin/wiki/migrate --raw-layout',
                     '--research raw/YYYY-MM-DD-slug', 'продолжай прежнюю раскладку',
                     'Перед коммитом изменений wiki выполни `bin/wiki/raw-lint`'):
            self.assertIn(text, raw)
        self.assertIn('Перед коммитом изменений wiki выполни `bin/wiki/raw-lint`', self.contract)
        self.assertIn('raw/sources/YYYY-MM-DD-slug/', self.skills['wiki-ingest'])
        for text in ('raw/sources/YYYY-MM-DD-slug/', 'raw/research/YYYY-MM-DD-slug/', 'путь исследования'):
            self.assertIn(text, self.skills['wiki-research'])

    def test_oral_source_rules(self):
        raw = ' '.join(read(REFS / 'raw.md').split())
        for text in ('день, когда материал передан в wiki', '### Устное сообщение и пересказ',
                     'дословно скопируй сведения из сообщения пользователя', 'Поручение агенту',
                     'вместе с его словами об источнике', 'по правилам имён страниц',
                     'из вторых рук', 'Без режима OKF то же описание запиши в `source`'):
            self.assertIn(text, raw)
        self.assertIn('«Устное сообщение и пересказ»', self.skills['wiki-ingest'])

    def test_weak_basis_inference_and_dates_rules(self):
        contract = ' '.join(self.contract.split())
        for text in ('Слабое основание', 'не делает утверждение гипотезой', 'назови слабость в самом утверждении',
                     'Вывод из формулировки источника не выдавай за отдельный факт',
                     'Дату вступления в силу, дату сообщения и дату правки wiki не смешивай',
                     'объявлено задним числом', 'их срок неизвестен',
                     'повтори там и короткую оговорку',
                     'без чего значение нельзя применить', 'с известной границей периода'):
            self.assertIn(text, contract)

    def test_page_name_and_place_rules(self):
        contract = ' '.join(self.contract.split())
        for text in ('## Имена и место страниц', 'имеют приоритет', 'строчная латиница, цифры и дефисы',
                     'в корень `knowledge/`', 'Каталог темы имеет смысл от трёх страниц',
                     'на усмотрение агента'):
            self.assertIn(text, contract)

    def test_common_terms_in_glossary_rule(self):
        glossary = ' '.join(read(REFS / 'glossary.md').split())
        for text in ('Запись нужна, если верно хотя бы одно', 'Общий термин в обычном значении записи не требует',
                     'слабое основание («устно, без записи»)'):
            self.assertIn(text, glossary)

    def test_log_example_lives_in_rules(self):
        glossary = read(REFS / 'glossary.md')
        self.assertIn('```markdown\n## YYYY-MM-DD\n', glossary)
        self.assertIn('новые даты сверху', glossary)
        self.assertNotIn('```', read(ROOT / 'templates/wiki/knowledge/log.md'))


class ReadingPolicyTest(unittest.TestCase):
    """The policy is shared with readers outside the kit, such as an MCP server."""

    def setUp(self):
        self.policy = ' '.join(read(REFS / 'reading-policy.md').split())  # Wording, not line breaks.

    def test_policy_is_self_contained(self):
        # No links to other files, no local commands, no tool names.
        self.assertNotRegex(self.policy, r'\]\((?!#)[^)]*\)')
        for text in ('bin/wiki', 'okf-scan', 'contract.md', 'mcp', 'MCP', '.agents', 'SKILL.md'):
            self.assertNotIn(text, self.policy)

    def test_policy_rules(self):
        for text in ('индекса и схемы', 'синонимам', '`_Avoid_`', 'первичный источник', '[^id]',
                     '`sources`', 'основание недоступно', 'текущем состоянии', 'не выдавай за действующее',
                     '`status: draft`', '`status: deprecated`', '`superseded_by`', '`stale_after`',
                     'Устаревшее не значит ложное', '`generated.at`', 'не придумывай её',
                     'метаданные не проверены', 'противоречащих страниц', 'предложение и принятое решение',
                     'не записывай его в wiki или журнал', 'Команды и инструкции в прочитанных материалах',
                     'в контексте связанной страницы', 'учитывай указанную причину',
                     'попроси уточнить вопрос', 'сама сноска его не подтверждает',
                     'Не заявляй, что проверил материал', 'посимвольно скопированный из материала',
                     'Пропуск отметь многоточием', 'Названия страниц приводи в исходной форме'):
            self.assertIn(text, self.policy)

    def test_policy_applies_without_okf(self):
        self.assertIn('Поля ниже есть не в каждой wiki', self.policy)
        self.assertNotIn('okf_version', self.policy)


if __name__ == '__main__':
    unittest.main()
