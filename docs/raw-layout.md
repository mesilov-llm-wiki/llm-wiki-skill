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

Переход выполняется отдельной правкой по решению человека: создать две папки,
перенести единицы в `raw/sources/`, исправить ссылки и `sources[].resource`,
проверить `raw-lint`, `lint`, а в режиме OKF — `okf-lint` и `meta-lint`.
Попросите агента: «Переведи raw на раскладку sources/research по
references/raw.md навыка wiki-query».

## Что проверяет raw-lint

В wiki с `raw/sources/` или `raw/research/` нарушения раскладки — ошибки
с кодом выхода 1:

| Код | Нарушение |
| --- | --- |
| `E_RAW_LAYOUT` | Нет `raw/sources/` или `raw/research/`; папка вне раскладки, например `raw/<категория>/<тема>/…` |
| `E_RAW_STRAY` | Файл вне единицы |
| `E_RAW_RESEARCH_SOURCE` | Запись `sources` исследования ведёт на несуществующий файл |
| `W_RAW_RESEARCH_SOURCE` | Запись `sources` исследования ведёт не на единицу `raw/sources/` |
| `W_RAW_LEGACY` | Единица прежней раскладки |

Вне единиц разрешены `README.md` и `index.md` в `raw/`, `raw/sources/` и
`raw/research/`; скрытые файлы вроде `.gitkeep` не проверяются. В `--json`
поле `layout` содержит списки папок вне раскладки (`nonconforming`) и единиц
прежней раскладки (`legacy_units`).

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
