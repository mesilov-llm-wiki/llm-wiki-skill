# Раскладка raw и проверка в CI

С версии 0.4 первичные материалы wiki лежат в двух папках:

- `raw/sources/YYYY-MM-DD-slug/` — источник: материал, добавленный человеком
  или навыком `wiki-ingest`, и источники, найденные `wiki-research`;
- `raw/research/YYYY-MM-DD-slug/` — исследование: вопрос, методика,
  сравнения и промежуточные артефакты. Найденные источники лежат отдельными
  единицами в `raw/sources/`, исследование ссылается на них.

Других файлов и папок в `raw/` нет. Формат `README.md` единиц и порядок
перехода описаны в [references/raw.md](../skills/wiki-query/references/raw.md)
навыка `wiki-query`.

## Новая и существующая wiki

`scripts/install.py --init-wiki` создаёт обе папки с README.

Wiki версий 0.1–0.3 продолжает работать без изменений. `bin/wiki/raw-lint`
проверяет её единицы `raw/YYYY-MM-DD-slug/` как раньше и добавляет одно
предупреждение `W_RAW_LEGACY`; код выхода не меняется. Навыки продолжают
прежнюю раскладку, пока в wiki нет `raw/sources/` и `raw/research/`.

Папка категории вида `raw/<категория>/…` в такой wiki — ошибка `E_RAW_TREE`.
Находка указывает на саму папку и называет единицы внутри неё; их содержимое
`raw-lint` не проверяет. В счёт `W_RAW_LEGACY` и в `legacy_units` эти единицы
входят: это те же единицы, которые переносит `bin/wiki/migrate --raw-layout`.

Переход выполняется отдельной правкой по решению человека командой
`bin/wiki/migrate --raw-layout`. Без `--write` она только показывает план:

- какие единицы куда переносятся, включая единицы из папок категорий вида
  `raw/<категория>/<тема>/…` и из папок тем внутри разделов, например
  `raw/sources/<тема>/…`; при совпадении имени к slug добавляется тема;
- в каких файлах и сколько ссылок меняется: ссылки в тексте и
  `sources[].resource` в `knowledge/`, корневом `index.md` и README единиц,
  с сохранением абсолютной или относительной формы;
- какие README разделов создаются и какие опустевшие папки удаляются;
- что остаётся вручную: файлы вне раскладки, вложения со ссылками за пределы
  единицы, упоминания единиц вне корпуса.

Единицы из папок внутри `raw/research/` остаются в этом разделе. Остальные
уходят в `raw/sources/`; исследования среди них назовите флагами
`--research raw/YYYY-MM-DD-slug`. С `--write` перенос выполняется целиком
или не выполняется: при сбое уже сделанные шаги отменяются. Если исходные
версии не хранит git, изменяемые файлы копируются в `.wiki-kit-backups/`.
Вложения единиц — материал, команда их не меняет. Затем проверьте
`raw-lint`, `lint --dry-run`, а в режиме OKF — `okf-lint` и `meta-lint`.
Порядок для агента — в `references/raw.md` навыка `wiki-query`.

### Папки тем внутри разделов

Дерево `raw/sources/<тема>/YYYY-MM-DD-slug/` и
`raw/research/<тема>/YYYY-MM-DD-slug/` создавал, например, набор
llm-wiki4pdlc-skill 0.1.0. Та же команда поднимает такие единицы на уровень
раздела: `raw/sources/<тема>/2026-10-01-page/` → `raw/sources/2026-10-01-page/`.
Вложенные папки тем обходятся на любую глубину.

- Тема из пути исчезает; она остаётся в имени единицы только при совпадении
  имён. Если тема нужна, сохраните план (`--json`, поле `moves`) до записи.
- Папка темы удаляется, когда в ней не осталось ничего, кроме перенесённых
  единиц. Папку с README, другими файлами или скрытым `.gitkeep` план
  называет в заметке; ссылки в её Markdown-файлах исправляются.
- До переноса проверки не считают такие единицы единицами raw: `raw-lint` не
  читает их README, `meta-lint` не сверяет ссылки страниц на них с `sources`.
  После переноса возможны новые находки, например `E_RAW_DATE` у источника
  без `x-mslvllmwiki-retrieved`. План предупреждает об этом заметкой.
- Перевод frontmatter единиц на OKF (`bin/wiki/migrate --raw`) выполняйте
  после переноса: до него команда этих единиц не видит.

## Что проверяет raw-lint

В wiki с `raw/sources/` или `raw/research/` нарушения раскладки — ошибки
с кодом выхода 1:

| Код | Нарушение |
| --- | --- |
| `E_RAW_LAYOUT` | Нет `raw/sources/` или `raw/research/`; папка вне раскладки, например `raw/<категория>/<тема>/…` или `raw/sources/<тема>/…` |
| `E_RAW_STRAY` | Файл вне единицы |
| `E_RAW_RESEARCH_SOURCE` | Запись `sources` исследования ведёт на несуществующий файл |
| `W_RAW_RESEARCH_SOURCE` | Запись `sources` исследования ведёт не на единицу `raw/sources/` |
| `W_RAW_LEGACY` | Единица прежней раскладки |

Вне единиц разрешены `README.md` и `index.md` в `raw/`, `raw/sources/` и
`raw/research/`; скрытые файлы вроде `.gitkeep` не проверяются. В `--json`
поле `layout` содержит списки папок вне раскладки (`nonconforming`) и единиц
вне раскладки (`legacy_units`): прежней раскладки и вложенных в папки.
Находка `E_RAW_LAYOUT` о папке называет единицы внутри неё; их README
`raw-lint` не проверяет. Symlink внутри такой папки даёт `E_RAW_PATH`.
`legacy_units` — те же единицы, которые переносит
`bin/wiki/migrate --raw-layout`.

## CI на merge request

`raw-lint` проверяет wiki проекта, поэтому шаг CI добавляется в проект,
а не в набор. Установщик файлы CI не создаёт. Шагу нужен Python 3.10+ и
PyYAML из `bin/wiki/requirements.txt`. Если корпус лежит не в корне проекта,
добавьте `--project путь-к-корпусу`.

GitHub Actions, `.github/workflows/wiki.yml`:

```yaml
name: wiki
on: pull_request
jobs:
  wiki:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - run: python -m pip install -r bin/wiki/requirements.txt
      - run: python bin/wiki/raw-lint
      - run: python bin/wiki/lint --dry-run
```

GitLab CI, задание в `.gitlab-ci.yml`:

```yaml
wiki:
  image: python:3.12
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
  script:
    - python -m pip install -r bin/wiki/requirements.txt
    - python bin/wiki/raw-lint
    - python bin/wiki/lint --dry-run
```

Задание падает на ошибках; предупреждения, в том числе `W_RAW_LEGACY`, его
не останавливают. Успех проверки подтверждает раскладку и форму README, но
не полноту и достоверность источников.
