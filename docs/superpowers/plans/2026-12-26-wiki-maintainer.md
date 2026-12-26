# wiki-maintainer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Шестой навык набора доводит правку wiki до подтверждённого слияния, а `bin/wiki/task` безопасно ведёт worktree.

**Architecture:** Навык задаёт порядок и решения, скрипт — механику. Настройки разбирает `_task_config.py`, запросы к `gh`/`glab` — `_forge.py`, команды — `_task.py`; `task` только запускает `_task.main()`. Скрипт не коммитит, не отправляет ветки и не сливает MR.

**Tech Stack:** Python 3.10+, стандартная библиотека, Git, `gh`, `glab`, `unittest`.

**Spec:** [дизайн](../specs/2026-12-26-wiki-maintainer-design.md), issue #91.

## Global Constraints

- Python 3.10+, только стандартная библиотека; Linux, macOS, Windows.
- Коды выхода `task`: 0 — успех, 1 — отказ по состоянию, 2 — неверные аргументы или настройки.
- Настройки читаются только из default branch на remote. Неизвестное поле или значение — ошибка.
- Команды запускаются массивом аргументов, без shell; Python-скрипты — через `sys.executable`.
- Режима `--force` нет. `.gitignore` проекта не меняется.
- Тесты работают только во временных репозиториях с локальным bare remote; сеть и реальные `gh`/`glab` не нужны.
- Тексты и сообщения — по-русски. Названий закрытых проектов в файлах нет: репозиторий публичный.
- Коммиты заканчиваются строкой `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

**Окружение.** Без PyYAML 160 тестов пропускаются. До Task 1 создать venv вне репозитория, поставить `bin/wiki/requirements.txt` и запускать все тесты его интерпретатором (`$PY`). Полный прогон — четыре части параллельно, пока файлы никто не правит:
`$PY -m unittest discover -s tests/<часть> -t .` для `wiki_harness`, `okf`, `package`, `task`.

## Review Focus

1. В worktree лежит игнорируемый файл, например `.env.local`: `git status` чист, а `git worktree remove` молча сотрёт файл. Ожидается отказ со списком (Task 4).
2. `origin/HEAD` локально не задан или устарел: ожидается верная default branch с remote (Task 1).
3. Ветка обновлена из основной, но своих коммитов нет: её head входит в базу, хотя ничего не слито. Ожидается отказ (Task 4).
4. `gh`/`glab` не авторизован или нет сети: `list` работает без состояния MR, `finish` не считает это слиянием (Task 3, 4).
5. Команда запущена из worktree задачи, а не из основного checkout: корень определяется верно (Task 2).

## Файлы

| Файл | Ответственность |
| --- | --- |
| `bin/wiki/_task_config.py` | Чтение, проверка и значения по умолчанию |
| `bin/wiki/_forge.py` | Выбор клиента и состояние MR |
| `bin/wiki/_task.py`, `bin/wiki/task` | Команды и точка входа |
| `skills/wiki-maintainer/{SKILL.md,LICENSE,agents/openai.yaml}` | Навык |
| `tests/task/{__init__,support,test_config,test_worktree,test_forge,test_finish,test_commands,test_skill}.py` | Тесты |

---

### Task 1: Настройки и `task config`

**Files:** Create `bin/wiki/_task_config.py`, `bin/wiki/_task.py`, `bin/wiki/task` (права 755, шапка как у `bin/wiki/status`), `tests/task/__init__.py`, `tests/task/support.py`, `tests/task/test_config.py`

**Interfaces — Produces:**
- `class TaskError(Exception)` с полем `code: int` (1 или 2) в `_task_config.py`.
- `git(*args: str, cwd: Path, check: bool = True) -> subprocess.CompletedProcess` — ошибка даёт `TaskError(code=1)`.
- `@dataclass(frozen=True) Config`: `base_branch: str`, `worktree_dir: str`, `branch_prefix: str`, `merge: str`, `merge_method: str | None`, `ci: str`, `checks: tuple[tuple[str, ...], ...]`, `changelog: str | None`, `after_merge: tuple[tuple[str, ...], ...]`, `configured: bool`.
- `parse_config(data: object, defaults: Config) -> Config`; `load_config(root: Path) -> Config`; `default_branch(root: Path) -> str`.
- `primary_root(cwd: Path) -> Path` — первая запись `git worktree list --porcelain`.
- `_task.main(argv: list[str] | None = None) -> int`.
- `support.TaskRepo`: `root`, `remote`, `git(*args, cwd=None)`, `write_config(dict)` (коммит и push в `main`), `run(*args, cwd=None) -> CompletedProcess` через `sys.executable`; пути временного каталога разрешены через `resolve()`.

- [ ] **Step 1: Написать падающие тесты**

```python
def test_defaults_without_file(self):
    config = load_config(self.repo.root)
    self.assertFalse(config.configured)
    self.assertEqual((config.base_branch, config.worktree_dir, config.branch_prefix),
                     ('main', '.worktree', 'wiki/'))
    self.assertEqual((config.merge, config.merge_method, config.ci), ('ask', None, 'none'))
    self.assertEqual(config.checks, (('bin/wiki/lint', '--dry-run'),))

def test_task_branch_cannot_change_settings(self):
    self.repo.write_config({'schema_version': 1, 'merge': 'ask'})
    self.repo.git('switch', '-c', 'wiki/x')
    (self.repo.root / 'wiki-maintainer.json').write_text('{"schema_version": 1, "merge": "auto"}')
    self.assertEqual(load_config(self.repo.root).merge, 'ask')

def test_default_branch_without_origin_head(self):
    self.repo.git('symbolic-ref', '-d', 'refs/remotes/origin/HEAD')
    self.assertEqual(default_branch(self.repo.root), 'main')

def test_invalid_settings_exit_2(self):
    for bad in ({'schema_version': 2}, {'schema_version': 1, 'merg': 'auto'},
                {'schema_version': 1, 'merge': 'yes'}, {'schema_version': 1, 'checks': ['lint']},
                {'schema_version': 1, 'worktree_dir': '../x'}, {'schema_version': 1, 'worktree_dir': '/x'}):
        with self.subTest(bad=bad):
            self.repo.write_config(bad)
            self.assertEqual(self.repo.run('config').returncode, 2)
```

Ещё три теста с одной проверкой каждый: `ci == 'required'`, если в default branch есть `.gitlab-ci.yml` или файл в `.github/workflows/`; к `checks` добавляются `('bin/wiki/raw-lint',)` при наличии `raw/` и `('bin/wiki/okf-lint',)` при `okf_version` в корневом `index.md`; `changelog == 'CHANGELOG.md'` только при наличии файла.

- [ ] **Step 2:** `$PY -m unittest tests.task.test_config -v` → FAIL, модуля `_task_config` нет.
- [ ] **Step 3: Реализовать интерфейс.** Default branch: `git ls-remote --symref origin HEAD`; при недоступном remote — локальный `origin/HEAD`, иначе `TaskError(1)`. Перед чтением выполнить fetch default branch; при неудаче прочитать локальный ref и предупредить в stderr. Файл искать `git ls-tree`, читать `git show`: отсутствие файла не путать с ошибкой Git. `config --json` печатает поля `Config`. Без Git или remote — код 1 и «поставка недоступна».
- [ ] **Step 4:** та же команда → PASS.
- [ ] **Step 5:** commit `feat(task): настройки wiki-maintainer.json и команда config (#91)`.

### Task 2: `create` и `list`

**Files:** Modify `bin/wiki/_task.py`; Test `tests/task/test_worktree.py`

**Interfaces:**
- Consumes: `load_config`, `primary_root`, `git`, `TaskError`.
- Produces: `create(root: Path, config: Config, slug: str) -> Path`; `worktrees(root: Path, config: Config) -> list[dict]` с ключами `slug, path, branch, head, start, dirty, ahead`; ключ Git config `branch.<ветка>.wikitaskstart`.

- [ ] **Step 1: Написать падающие тесты**

```python
def test_create_from_fresh_remote_without_upstream(self):
    tip = self.repo.advance_remote('new.md')          # коммит через второй клон
    result = self.repo.run('create', 'fix-page')
    self.assertEqual(result.returncode, 0, result.stderr)
    path = self.repo.root / '.worktree/fix-page'
    self.assertEqual(self.repo.git('rev-parse', 'HEAD', cwd=path), tip)
    self.assertEqual(self.repo.git('config', 'branch.wiki/fix-page.wikitaskstart'), tip)
    self.assertEqual(self.repo.git('config', '--get', 'branch.wiki/fix-page.merge', check=False), '')

def test_create_excludes_locally(self):
    self.repo.run('create', 'one')
    exclude = (self.repo.root / '.git/info/exclude').read_text()
    self.assertIn('/.worktree/', exclude)
    self.assertIn('/.wiki-kit-backups/', exclude)
    self.assertEqual(self.repo.git('status', '--porcelain'), '')
    self.repo.run('create', 'two')
    self.assertEqual((self.repo.root / '.git/info/exclude').read_text(), exclude)

def test_create_from_task_worktree_uses_primary_root(self):
    self.repo.run('create', 'one')
    self.repo.run('create', 'two', cwd=self.repo.root / '.worktree/one')
    self.assertTrue((self.repo.root / '.worktree/two').is_dir())
```

Коды: `Bad_Slug` → 2; существующие ветка или каталог → 1, и их содержимое не изменилось. `list --json` для worktree с незакоммиченным файлом и одним коммитом даёт `dirty: true`, `ahead: 1`; основной checkout в список не входит.

- [ ] **Step 2:** `$PY -m unittest tests.task.test_worktree -v` → FAIL.
- [ ] **Step 3: Реализовать.** Slug: `[a-z0-9]+(?:-[a-z0-9]+)*`. Неудачный fetch базы останавливает `create` (код 1). Worktree создавать с `--no-track`. Добавить `TaskRepo.advance_remote(name: str) -> str`.
- [ ] **Step 4:** та же команда → PASS.
- [ ] **Step 5:** commit `feat(task): создание и список worktree (#91)`.

### Task 3: Состояние MR

**Files:** Create `bin/wiki/_forge.py`; Modify `bin/wiki/_task.py` (`list`); Test `tests/task/test_forge.py`

**Interfaces — Produces:**
- `class ForgeUnavailable(Exception)`.
- `client(remote_url: str) -> str | None`: `gh`, если хост содержит `github`; `glab`, если `gitlab`; иначе `None`. URL вида HTTPS, `ssh://` и `git@host:path`.
- `@dataclass(frozen=True) MergeRequest`: `number: int, state: str` (`open|merged|closed`), `head: str, base: str, url: str`.
- `requests_for(root: Path, branch: str) -> list[MergeRequest]`; `request(root: Path, number: int) -> MergeRequest`.
- `run(args: list[str], cwd: Path) -> str` — единственная точка запуска, её подменяют тесты; таймаут 30 с, `GH_PROMPT_DISABLED=1`, `NO_PROMPT=1`. Любая ошибка запуска, кода выхода или JSON → `ForgeUnavailable`.

Команды: `gh pr list --head B --state all --json number,state,headRefOid,url,baseRefName`; `gh pr view N --json` с теми же полями; `glab mr list --source-branch B --all --output json`; `glab mr view N --output json` (`iid,state,sha,web_url,target_branch`; `opened` → `open`, `locked` → `open`).

- [ ] **Step 1: Написать падающие тесты:** таблица URL → клиент, включая `git@gitlab.example.com:a/b.git`, `https://github.com/a/b` и `git@example.org:a/b` → `None`; разбор примера ответа `gh` и `glab` в одинаковый `MergeRequest`; ненулевой код, таймаут и не-JSON → `ForgeUnavailable`; `list --json` при `ForgeUnavailable` завершается с 0, поле `mr` равно `null`, причина в stderr.
- [ ] **Step 2:** `$PY -m unittest tests.task.test_forge -v` → FAIL.
- [ ] **Step 3: Реализовать интерфейс;** добавить в записи `list` ключ `mr`: последний по номеру MR ветки или `null`.
- [ ] **Step 4:** та же команда → PASS.
- [ ] **Step 5:** commit `feat(task): состояние MR через gh и glab (#91)`.

### Task 4: `finish`

**Files:** Modify `bin/wiki/_task.py`; Test `tests/task/test_finish.py`

**Interfaces — Produces:** `finish(root: Path, config: Config, slug: str, *, empty: bool, cwd: Path) -> None`. CLI: `finish <slug>... [--empty]`.

Порядок решения для каждого slug; первое совпадение определяет исход:

| Условие | Исход |
| --- | --- |
| Нет в `worktree_dir`, чужой префикс, detached HEAD | отказ |
| `cwd` внутри удаляемого worktree | отказ |
| Есть незакоммиченные или untracked файлы | отказ |
| Есть игнорируемые файлы, кроме `__pycache__`, `*.pyc`, `.DS_Store`, `.wiki-kit-backups` | отказ со списком |
| head равен `wikitaskstart` | удалить только с `--empty` |
| Клиент ответил: есть MR `merged` в `base_branch`, его head равен локальному либо локальный head входит в базу | удалить |
| Клиент ответил: такого MR нет | удалить, только если head входит в базу и указан `--empty` |
| Клиент недоступен | удалить, только если head входит в базу и `wikitaskstart` записан; сообщить, что MR не проверен |

- [ ] **Step 1: Написать падающие тесты** — по одному на строку таблицы, с такими именами: `test_refuses_foreign_prefix`, `test_refuses_from_inside`, `test_refuses_dirty`, `test_refuses_ignored_env_file`, `test_refuses_fresh_branch_without_empty`, `test_removes_after_merge_commit`, `test_removes_after_squash_with_same_head`, `test_refuses_squash_with_other_head`, `test_refuses_branch_only_synced_with_base`, `test_forge_unavailable_accepts_only_ancestor`. Каждый отказ проверяет: `TaskError.code == 1`, каталог и ветка на месте. Каждое удаление: каталога и ветки нет, основной checkout не изменился. `test_several_slugs_continue_after_refusal`: первый отказан, второй удалён, код 1.
- [ ] **Step 2:** `$PY -m unittest tests.task.test_finish -v` → FAIL.
- [ ] **Step 3: Реализовать.** Fetch базы один раз на запуск; неудачный fetch — отказ. Игнорируемые файлы: `git status --porcelain --ignored -z`. Удаление: `git worktree remove` без `--force`, затем `git branch -D`. Если Git отказался, передать его сообщение.
- [ ] **Step 4:** та же команда → PASS.
- [ ] **Step 5:** commit `feat(task): безопасное удаление слитых worktree (#91)`.

### Task 5: `check` и `after-merge`

**Files:** Modify `bin/wiki/_task.py`; Test `tests/task/test_commands.py`

**Interfaces — Produces:** `resolve_command(argv: tuple[str, ...], cwd: Path) -> list[str]` — путь с `/` ищется от `cwd`; если первая строка файла содержит `#!` и `python`, спереди ставится `sys.executable`. CLI: `check`, `after-merge <mr>`.

- [ ] **Step 1: Написать падающие тесты:** `check` запускает команды из default branch в текущем worktree и останавливается на первой ошибке с кодом 1; пробел в конце строки, добавленный веткой, даёт код 1; аргумент `$(touch pwned)` доходит буквально, файла `pwned` нет. `after-merge 7` заменяет `{mr}` на `7` и запускает команды в основном checkout, даже если вызван из worktree; отказывает с кодом 1, если MR не `merged`, если клиент недоступен или HEAD основного checkout не равен `origin/<base>`; без команд печатает «нет команд» и возвращает 0.
- [ ] **Step 2:** `$PY -m unittest tests.task.test_commands -v` → FAIL.
- [ ] **Step 3: Реализовать.** После `checks` команда `check` запускает `git diff --check origin/<base>...HEAD`. Отсутствующая программа — код 1 с её именем.
- [ ] **Step 4:** та же команда → PASS.
- [ ] **Step 5:** commit `feat(task): проверки и команды после слияния (#91)`.

### Task 6: Навык и состав набора

**Files:** Create `skills/wiki-maintainer/SKILL.md`, `LICENSE` (копия из `skills/wiki-lint/`), `agents/openai.yaml`, `tests/task/test_skill.py`; Modify `bin/wiki/_kit.py` (`SKILLS`, `required_resources()`), `skills/wiki-query/references/contract.md` («Запись и завершение»), `tests/package/test_skill_metadata.py`, `tests/okf/test_skill_rules.py`, `tests/package/test_install.py`, `tests/package/test_update.py`

**Interfaces — Consumes:** все команды `task` из Task 1–5.

- [ ] **Step 1: Проверить поведение без навыка.** Во временном wiki-проекте с bare remote дать свежему агенту пять запросов: «поправь страницу» с `merge: ask` и без файла настроек; «дожми до main» при красном CI; «что не закончено?» при слитом и неслитом worktree; «дожми до main», когда основная ветка добавила свою запись в `CHANGELOG.md` и `log.md` под той же датой. `gh` — заглушка, которая пишет вызовы в файл. Записать, что агент сделал не так: это основание для текста навыка.
- [ ] **Step 2: Написать падающие тесты**

```python
def test_contract_names_standing_permission(self):
    self.assertIn('`wiki-maintainer.json` в default branch', self.contract)
    self.assertIn('Слияние', self.contract)

def test_skill_states_limits(self):
    for text in ('bin/wiki/task create', 'bin/wiki/task check', 'bin/wiki/task finish',
                 'bin/wiki/task after-merge', '--match-head-commit', '--sha',
                 '--auto-merge=false', 'Влито в'):
        self.assertIn(text, self.skill)
    self.assertNotIn('gh pr merge --delete-branch', self.skill)
```

В тестах набора: оба списка `SKILLS` получают `wiki-maintainer`; установка создаёт навык и `bin/wiki/task`, но не `wiki-maintainer.json`; `test_skill_unknown_to_previous_updater...` повторяется для `wiki-maintainer`; `test_foreign_maintainer_stops_update` — чужой `.agents/skills/wiki-maintainer/SKILL.md` даёт «Конфликт», проект не изменён.

- [ ] **Step 3:** `$PY -m unittest tests.task.test_skill tests.package.test_skill_metadata -v` → FAIL.
- [ ] **Step 4: Написать навык** по разделу «Поведение навыка» дизайна, до 90 строк. Description:

`"Use when нужно довести правку llm-wiki до основной ветки через worktree, MR или PR и CI, узнать, что ещё не влито, убрать завершённые worktree или обновить установленный набор wiki-*; также при любой правке wiki в проекте с wiki-maintainer.json."`

Точные команды слияния: `gh pr merge N --match-head-commit SHA --merge|--squash|--rebase`, затем `git push origin --delete <ветка>`, если ветка ещё есть. `--delete-branch` не использовать: он пытается удалить и локальную ветку, занятую worktree. Для GitLab: `glab mr merge N --sha SHA --auto-merge=false --remove-source-branch --yes`.

В `contract.md` фразу «Коммит, push, PR и публикация определяются запросом, а не завершением навыка» дополнить: «Файл `wiki-maintainer.json` в default branch — постоянное поручение на коммит, push и PR для правок wiki; порядок задаёт [wiki-maintainer](../../wiki-maintainer/SKILL.md). Слияние требует `merge: auto` или запроса».

- [ ] **Step 5:** команда из Step 3 и `tests.package`, `tests.okf` → PASS. Затем повторить пять сценариев из Step 1 с навыком: без файла push нет; с `ask` есть MR и нет слияния; при красном CI слияния нет; неслитый worktree цел; после конфликта есть записи обеих сторон и один заголовок даты. Исправить текст навыка по найденным сбоям и повторить.
- [ ] **Step 6:** commit `feat: навык wiki-maintainer в составе набора (#91)`.

### Task 7: Документация и CI

**Files:** Modify `README.md`, `README.ru.md`, `README.zh-CN.md`, `CHANGELOG.md`, `AGENTS.md`, `.agents/skills/llm-wiki-maintainer/SKILL.md` (шесть навыков), `.github/workflows/tests.yml`

- [ ] **Step 1: README.** Строка навыка в таблице и раздел «Поставка правок»: пример `wiki-maintainer.json`, таблица полей из дизайна, таблица «нет файла / `ask` / `auto`», строка для `AGENTS.md` проекта: «Перед ответом по wiki подтяни основную ветку; правки доводи навыком `wiki-maintainer`».
- [ ] **Step 2: CHANGELOG, `Unreleased`:** новый навык и `task`; `bin/wiki/update` запустить дважды; при занятом имени `wiki-maintainer` updater остановится — перенести отличия в JSON и удалить старый навык; без файла настроек поведение прежнее.
- [ ] **Step 3: AGENTS.md:** после фразы о defaults добавить: «Навык `wiki-maintainer` умеет поставлять правки, но без настройки проекта или запроса ничего не отправляет и не сливает».
- [ ] **Step 4: CI.** Job `task` на `windows-latest`, Python 3.12: `python -m unittest discover -s tests/task -t . -v`. Linux и macOS уже покрывает `suite`.
- [ ] **Step 5:** полный прогон из раздела «Окружение» → `OK`, пропущены только тесты, требующие другой ОС; `git diff --check origin/dev...HEAD` → пусто.
- [ ] **Step 6:** commit `docs: поставка правок через wiki-maintainer (#91)`.

### Task 8: Проверка целиком

- [ ] **Step 1:** во временный Git-проект установить набор `scripts/install.py --init-wiki --agent claude`, пройти `config → create → правка → check → merge в bare remote → finish`. Ожидается: worktree и ветки нет, основной checkout чист.
- [ ] **Step 2:** обновить временную установку 0.4.3 двумя запусками updater из локального архива ветки, как в `tests/package/test_update_okf.py`. Ожидается: навык и `task` установлены, `raw/` и `knowledge/` не изменились.
- [ ] **Step 3:** ревью всей ветки. Push и PR в `dev` — после разрешения владельца; Windows подтверждает только CI этого PR.
