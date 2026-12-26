# Происхождение комплекта

Донор: `mesilov/pdlc-llm-wiki4sdlc-skill`, локальный checkout на commit
`5602547` (проверен 2026-11-11). Код и инструкции распространяются под MIT;
уведомление `Copyright (c) 2026 mesilov` сохранено в корне и каждом навыке.

Заимствованы и адаптированы:

- Markdown-парсер ссылок и поиск влияния из `bin/wiki/_core.py`;
- разбор H2-записей глоссария и проверки дублей и пустых определений
  (`glossary_entries`, `glossary_findings`) — как предупреждения, без профиля,
  проверки порядка и `lint --fix`; добавлены пропуск frontmatter и правило
  для строк `_Avoid_:` и `**Контекст:**`;
- manifest, проверка путей, получение архива, планирование, backup и rollback
  из `_kit.py` и `_update.py`, установщик `scripts/install.py`;
- независимые тесты ссылок и updater;
- принципы источников, синтеза, неопределённости, границ чтения/записи;
- полный каталог `skills/wiki-query/references/utr-source/`;
- шаблоны `GLOSSARY.md` и `log.md`, правила глоссария и журнала
  из `references/glossary.md` и таблиц метастраниц навыков.

В этом наборе пять навыков вместо восьми. `wiki-research` перенесён из
`skills/wiki-research/SKILL.md` того же commit в сжатом виде: без профиля
`wiki.config.json`, представлений, трассировки, метастраниц и категорий raw;
метаданные — по профилю OKF этого набора. Убраны PDLC, OpenSpec, forge doctor,
профиль конфигурации, CLI-проверки решений и порядка глоссария, `lint --fix`.
В 0.2.0 raw использовал минимальный envelope вместо формата OKF донора.
В 0.3.0 это решение пересмотрено: в режиме OKF единица raw получает
`type: Source` и `sources[].resource`, а дата получения остаётся ключом
расширения (раздел 8.3 [проекта](superpowers/specs/2026-11-22-okf-support-design.md)).
По SPEC §4.1 этот ключ называется `x-mslvllmwiki-retrieved`. Прежние `retrieved`
и `x-llmwiki-retrieved` не читаются, их переводит `migrate --raw` (issues #49, #94).
Минимальная форма с `source` по-прежнему принимается. Updater получил
безопасное неинтерактивное подтверждение `--yes` и защиту локальных удалений.
`bin/wiki/doctor` и `doctor.cmd` написаны заново, а не перенесены из forge
doctor донора. Они проверяют только Python 3.10+ и наличие `gh` или `glab`:
без сети, авторизации, выбора remote и Python-зависимости
([issue #20](https://github.com/mesilov/llm-wiki-skill/issues/20)).

Файлы `skills/wiki-*/agents/openai.yaml` повторяют формат донора, тексты
написаны заново. Поля `interface` (`display_name`, `short_description`,
`default_prompt`) сверены 2026-11-30 со страницей Codex
[Build skills](https://developers.openai.com/codex/skills) и справкой
[`openai_yaml.md`](https://github.com/openai/skills/blob/main/skills/.system/skill-creator/references/openai_yaml.md)
навыка skill-creator. Из справки взяты правила: строки в кавычках,
`short_description` не длиннее 64 символов, `default_prompt` называет навык
через `$имя`. Чтение файла проверено вызовом `skills/list` в `codex app-server`
(codex-cli 0.162.1).

SimpleEn-RU: `GregoryPletnev/SimpleEn-RU`, commit
`aefcd51664f549801758bd5530d9e0f6bba415fc`. Восемь исходных файлов проверяются
по [manifest](../skills/wiki-query/references/utr-source/manifest.json).
Исходный SKILL.md переименован в SKILL.source.md без изменения содержимого.
Сохранена [MIT-лицензия](../skills/wiki-query/references/utr-source/LICENSE)
с уведомлением `Copyright (c) 2026 AminBlg`.

Справочник содержит авторский пересказ стандарта. Полная нормативная сверка
этим проектом не проводилась; копирование не означает подтверждения всех
фактических утверждений исходника. Wiki-обвязка явно отделена от исходного текста.

При реализации raw-lint использована [официальная документация PyYAML](https://pyyaml.org/wiki/PyYAMLDocumentation)
о SafeLoader. Context7 в этой сессии был недоступен среди подключённых инструментов.

## Open Knowledge Format

Апстрим: `open-knowledge-format/open-knowledge-format`, commit
`527e81aff55992be21507e97004286789126f88c` от 2026-11-18, спецификация OKF 0.3.
Тегов и релизов у апстрима нет, поэтому версия закреплена по коммиту.
Лицензия Apache-2.0, текст сохранён в
[bin/wiki/okf-source/LICENSE](../bin/wiki/okf-source/LICENSE).

`skills/okf-generate/scripts/validate.py` и `skills/okf-consume/scripts/scan.py`
лежат в `bin/wiki/okf-source/` без изменений. SHA-256 проверяется по
[manifest](../bin/wiki/okf-source/manifest.json); `LICENSE.md` апстрима хранится
как `LICENSE`. `SPEC.md` использован для сверки и в комплект не входит. Текст
навыков `okf-generate` и `okf-consume` в набор не включён.

Скрипты запускаются отдельным процессом из обёрток `okf-lint` и `okf-scan` на
временном представлении корпуса: страницы wiki скопированы, остальные файлы
проекта и вложения `raw/` подключены symlink. Скрипты пропускают такие файлы
как лежащие вне bundle, а ссылки на них разрешаются. Обёртки обходят дефекты,
но не исправляют скрипты. Найденные дефекты апстрима (о них нужно сообщить
в апстрим):

- `validate.py` не пропускает блоки кода в `log.md` и выдаёт ложную `E005`
  на строке `## ` внутри блока. Обход в наборе: пример формата журнала хранится
  в правилах, а `migrate` называет такие строки неисправимыми.
- `validate.py` и `scan.py` завершаются с traceback и кодом 1 на любом `.md`
  не в UTF-8 под корнем, в том числе вне корпуса. Код 1 совпадает с кодом
  «найдены ошибки». Обход: файлы вне wiki в представление не копируются; для
  страницы wiki обёртки распознают сбой по отсутствию JSON и возвращают код 2.
- `scan.py` молча принимает повторный ключ во frontmatter и берёт последнее
  значение; `validate.py` такой файл отклоняет (`E007`).
- Оба скрипта обходят всё дерево под корнем, включая `node_modules`;
  ограничить обход нельзя. Обход: представление корпуса вместо корня проекта.

## Каталоги навыков харнесов

Правила обнаружения для `scripts/install.py --agent`
([issue #14](https://github.com/mesilov/llm-wiki-skill/issues/14)) проверены
2026-11-30 во временных Git-проектах после установки.

- Claude Code 2.1.325: событие `system/init` в `claude -p --output-format
  stream-json --setting-sources project` перечисляет четыре навыка через ссылки
  `.claude/skills/`.
- Codex CLI 0.162.1: `codex debug prompt-input` показывает `.agents/skills`
  проекта среди skill roots и четыре навыка в нём.
- OpenCode 1.18.19: `opencode debug skill` показывает четыре навыка
  с путями в `.agents/skills/` проекта.
- DeepSeek Harness: проверено по исходникам `deepseek-ai/deepseek-harness`
  (MIT), commit `841f76d3c51966375ebed9b25512ebce4ac02079` от 2026-11-28
  (`dsh-v0.2.3-alpha.3`; на npm `latest` — `0.2.2-rc.5`). Пакет
  `packages/skill/skill-filesystem` (README и `src/index.ts`) просматривает
  `<projectRoot>/.dsh/skills`, `<projectRoot>/.agents/skills`,
  `customSkillDirs`, `~/.dsh/skills` и `~/.agents/skills`. При совпадении
  имён побеждает первый найденный. Корень проекта — ближайший предок
  с `.git`, без него — текущий каталог. Навык — `<имя>/SKILL.md` верхнего
  уровня с `name` и `description` во frontmatter; имя соответствует
  `^[a-z0-9]+(?:-[a-z0-9]+)*$`. Провайдер подключён в базовой сборке
  (`packages/bundle/base/cordis.patch.yml`). Установленные навыки сверены
  с этими правилами; сам DSH не запускался.
