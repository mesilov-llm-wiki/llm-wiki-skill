# LLM Wiki Skills

[English](README.md) · **Русский** · [简体中文](README.zh-CN.md)

Реализация подхода [LLM Wiki Андрея Карпатого](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) для локальной базы знаний в Markdown. Агент сохраняет оригиналы в `raw/`, связывает и обновляет страницы в `knowledge/`, ведёт глоссарий понятий и журнал значимых изменений знания и отвечает на вопросы со ссылками на материалы wiki.

| Навык | Что делает |
| --- | --- |
| [wiki-query](skills/wiki-query/SKILL.md) | Отвечает на вопросы по wiki без изменения файлов |
| [wiki-ingest](skills/wiki-ingest/SKILL.md) | Сохраняет источник и дополняет связанные страницы |
| [wiki-update](skills/wiki-update/SKILL.md) | Уточняет и перестраивает существующие страницы |
| [wiki-lint](skills/wiki-lint/SKILL.md) | Проверяет структуру и содержание wiki |
| [wiki-research](skills/wiki-research/SKILL.md) | Ищет источники по вопросу и сохраняет их вместе с ответом |
| [wiki-maintainer](skills/wiki-maintainer/SKILL.md) | Доводит правку до основной ветки через worktree, MR и CI и убирает за собой |

## Установка

Нужен Python 3.10+. Запустите из клона этого репозитория, указав путь к существующему каталогу проекта.

```bash
python3 scripts/install.py /path/to/project --init-wiki
```

По умолчанию установка настроена для Codex. Для Claude Code добавьте `--agent claude`, для OpenCode — `--agent opencode`, для DeepSeek Harness — `--agent dsh`. Если в проекте уже есть wiki, уберите `--init-wiki`. Чтобы предварительно посмотреть список изменений, добавьте `--dry-run`.

Навыки ставятся в `.agents/skills/` проекта. Codex, OpenCode и DeepSeek Harness читают этот каталог сами. Для Claude Code установщик дополнительно создаёт ссылки `.claude/skills/<навык>`. Codex и DeepSeek Harness ищут корень проекта по каталогу `.git`. Если проект не под Git, запускайте агента из его корня. В DeepSeek Harness навык с тем же именем в `.dsh/skills/` проекта заменяет установленный.

Команда выше ставит текущую версию из ветки `main`. Чтобы поставить стабильный релиз, клонируйте репозиторий на теге релиза и укажите канал `release`:

```bash
git clone --branch v0.4.3 https://github.com/mesilov/llm-wiki-skill.git
```

```bash
python3 llm-wiki-skill/scripts/install.py /path/to/project --init-wiki --channel release
```

## Самодиагностика

Проверьте окружение из проекта, куда установлен комплект:

```bash
bin/wiki/doctor
```

На Windows: `bin\wiki\doctor.cmd`. Команда проверяет, что есть Python 3.10+ и хотя бы один рабочий клиент forge: `gh` или `glab`. Сама она не зависит от Python, поэтому сообщит и о его отсутствии. Код выхода: 0 — окружение готово, 1 — есть ошибки. Doctor ничего не записывает, не обращается к сети и не проверяет авторизацию. Работает на Linux, macOS и Windows. Если есть только `python`, а `python3` нет, запускайте команды как `python bin/wiki/<команда>`.

## Проверка wiki

Запустите из проекта, куда установлен комплект.

```bash
bin/wiki/lint --dry-run
```

CLI проверяет локальные ссылки и структуру wiki и предупреждает, если нет обязательных страниц `knowledge/GLOSSARY.md` и `knowledge/log.md`, а в глоссарии есть повторяющиеся или пустые H2-записи (`W_GLOSSARY_DUPLICATE`, `W_GLOSSARY_EMPTY`), а заголовки журнала нарушают формат: не дата, повтор даты, новые даты не сверху (`W_LOG_HEADING`, `W_LOG_DUPLICATE`, `W_LOG_ORDER`). Frontmatter в `index.md` внутри `knowledge/` и в `log.md` — ошибка (`E_INDEX_FRONTMATTER`, `E_LOG_FRONTMATTER`): формат OKF его запрещает, а корневому `index.md` разрешает. Для проверки формата источников используйте `bin/wiki/raw-lint` после установки зависимостей из `bin/wiki/requirements.txt`. За проверку содержания отвечает навык `wiki-lint`.

## Поставка правок

Навык `wiki-maintainer` доводит правку до основной ветки: создаёт worktree, запускает проверки, открывает MR в GitLab или PR в GitHub, ждёт CI, сливает, если это разрешено, и удаляет worktree. Настройки проекта лежат в `wiki-maintainer.json` в корне репозитория:

```json
{
  "schema_version": 1,
  "merge": "ask",
  "changelog": "CHANGELOG.md"
}
```

| Настройка | Обычная правка | Слияние |
| --- | --- | --- |
| Файла нет | Остаётся локально; MR — по запросу | По запросу |
| `"merge": "ask"` | Доходит до MR | Агент спрашивает |
| `"merge": "auto"` | Доходит до слияния | После проверок и зелёного CI |

Файл действует, когда он влит в default branch на remote: ветка задачи не может изменить свои правила. Установщик и updater его не создают и не меняют.

| Поле | Без настройки |
| --- | --- |
| `base_branch` | default branch на remote |
| `worktree_dir` | `.worktree` |
| `branch_prefix` | `wiki/` |
| `merge`: `ask` или `auto` | `ask` |
| `merge_method`: `merge`, `squash` или `rebase` | единственный разрешённый на хостинге способ, иначе `merge` |
| `ci`: `required` или `none` | `required`, если есть GitHub Actions или `.gitlab-ci.yml` |
| `checks`: список команд | `lint`, а также `raw-lint` и `okf-lint`, если они применимы |
| `forge`: `github` или `gitlab` | по имени хоста remote; задайте для своего сервера без `github` или `gitlab` в имени |
| `changelog`: путь или `null` | `CHANGELOG.md`, если он есть |
| `after_merge`: список команд | пусто; `{mr}` заменяется номером MR |

Команда — список аргументов, например `["bin/notify-log", "{mr}"]`; shell не используется. Команды `after_merge` должны выдерживать повторный запуск.

```bash
bin/wiki/task config
bin/wiki/task list
```

`config` проверяет настройки, `list` показывает рабочие worktree и их MR. `bin/wiki/task finish <задача>` удаляет worktree и локальную ветку только после подтверждённого слияния. Команда откажет, если есть незакоммиченные правки или файлы, которые игнорирует Git, например `.env.local`.

Чтобы агент брал свежую wiki и для вопросов, добавьте в `AGENTS.md` проекта: «Перед ответом по wiki подтяни основную ветку; правки доводи навыком `wiki-maintainer`».

## Режим OKF

Wiki может вестись в формате [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format) 0.3: у страниц знаний есть frontmatter с `type`, `description`, основаниями (`sources`) и полями проверки. Признак режима — `okf_version: "0.3"` в корневом `index.md`. Новая wiki из `--init-wiki` создаётся сразу в этом режиме.

| Команда | Что делает |
| --- | --- |
| `bin/wiki/okf-lint` | Проверяет формат OKF валидатором апстрима |
| `bin/wiki/okf-scan [страницы]` | Показывает ярлык надёжности, доверие, статус и свежесть страниц |
| `bin/wiki/meta-lint [страницы]` | Перечисляет страницы с пробелами в метаданных |
| `bin/wiki/owners` | Показывает карту [владельцев знаний](docs/owners.md) и статьи, которые ждут их проверки |
| `bin/wiki/migrate` | Показывает план перевода существующей wiki; пишет только с `--write` |

`migrate --write` — единственная команда CLI, кроме `update`, которая пишет в корпус. Перед записью она делает backup; если wiki под git и файлы плана закоммичены, backup не нужен — исходные версии хранит git. Этим командам нужен PyYAML из `bin/wiki/requirements.txt`; `lint` работает без него. Пока в корневом `index.md` нет `okf_version`, `okf-lint` проверяет только зарезервированные файлы и предупреждает `W125`. Порядок перевода, проверка и откат — в [руководстве по миграции](docs/migration-0.3.0.md); пошаговый порядок для агента — в [отдельном файле](docs/migration-0.3.0-agent.md). [Формат источников](skills/wiki-query/references/raw.md) · [Раскладка raw и CI](docs/raw-layout.md) · [Глоссарий и журнал](skills/wiki-query/references/glossary.md) · [Правила работы с wiki](skills/wiki-query/references/contract.md) · [Политика чтения wiki](skills/wiki-query/references/reading-policy.md)

## Рекомендуемые инструменты

Если в wiki от 10 тысяч документов, попробуйте локальный поиск [qmd](https://github.com/tobi/qmd). На таком объёме агенту уже трудно читать индекс целиком и искать по `grep`. qmd ищет по markdown без внешних сервисов: полнотекстовый поиск, векторный поиск и переранжирование локальными моделями. Вывод `--json` и `--files` удобен агентам. Перед тем как на него опираться, проверьте его на своей wiki и типовых вопросах.

Комплект не ставит qmd и не зависит от него. Индекс qmd хранится вне wiki, в `~/.cache/qmd/`, и не коммитится. Что учесть:

- Нужен Node.js 22+. При первом запуске qmd скачивает модели, около 2,3 ГБ.
- Лучше всего работает `qmd query`, особенно с явными строками `lex:` и `vec:`. Полнотекстовый `qmd search` не знает русской морфологии и находит только точные словоформы.
- Индекс не следит за файлами. После правок запустите `qmd update && qmd embed`.

## Обновление инструментов

```bash
bin/wiki/update --check
bin/wiki/update
```

Первая команда проверяет наличие обновления. Вторая предлагает его установить.

Updater берёт обновления из канала, выбранного при установке. Канал `main` следует за последним коммитом ветки `main`. Канал `release` следует за последним стабильным релизом на GitHub. Чтобы сменить канал, добавьте `--channel main` или `--channel release`. Новый канал сохраняется для следующих обновлений.

Updater меняет только навыки и `bin/wiki/`. Файлы в `raw/` и `knowledge/` без вашего согласия не меняются. Если wiki не переведена на OKF 0.3, updater показывает команду миграции. В терминале он предлагает план и мигрирует только после вашего согласия; `--yes` миграцию не запускает. Если вы правили управляемые файлы вручную, updater остановится. С флагом `--force` он заменит их и сохранит прежние версии в `.wiki-kit-backups/`. Список изменений по версиям — в [CHANGELOG](CHANGELOG.md).

Лицензия [MIT](LICENSE). Для сторонних материалов действуют их лицензии.
