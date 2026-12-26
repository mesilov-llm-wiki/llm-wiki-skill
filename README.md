# LLM Wiki Skills

**English** · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

An implementation of [Andrej Karpathy's LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) approach for a local Markdown knowledge base. The agent keeps original materials in `raw/`, links and updates pages in `knowledge/`, maintains a glossary of concepts and a log of significant knowledge changes, and answers questions with links to wiki materials.

| Skill | What it does |
| --- | --- |
| [wiki-query](skills/wiki-query/SKILL.md) | Answers questions from the wiki without changing files |
| [wiki-ingest](skills/wiki-ingest/SKILL.md) | Saves a source and extends the related pages |
| [wiki-update](skills/wiki-update/SKILL.md) | Refines and restructures existing pages |
| [wiki-lint](skills/wiki-lint/SKILL.md) | Checks the structure and content of the wiki |
| [wiki-research](skills/wiki-research/SKILL.md) | Finds sources for a question and saves them together with the answer |
| [wiki-maintainer](skills/wiki-maintainer/SKILL.md) | Takes an edit to the main branch through a worktree, MR and CI, then cleans up |

The skills, their reference materials, the documents in `docs/`, the changelog and the CLI messages are written in Russian. Only this README is translated.

## Installation

Python 3.10+ is required. Run the installer from a clone of this repository and pass the path to an existing project directory.

```bash
python3 scripts/install.py /path/to/project --init-wiki
```

By default the installation is set up for Codex. Add `--agent claude` for Claude Code, `--agent opencode` for OpenCode, or `--agent dsh` for DeepSeek Harness. If the project already has a wiki, drop `--init-wiki`. To preview the list of changes first, add `--dry-run`.

Skills are installed into the project's `.agents/skills/` directory. Codex, OpenCode and DeepSeek Harness read this directory on their own. For Claude Code the installer also creates `.claude/skills/<skill>` links. Codex and DeepSeek Harness locate the project root by its `.git` directory. If the project is not under Git, start the agent from the project root. In DeepSeek Harness, a skill with the same name in the project's `.dsh/skills/` replaces the installed one.

The command above installs the current version from the `main` branch. To install a stable release, clone the repository at the release tag and select the `release` channel:

```bash
git clone --branch v0.4.3 https://github.com/mesilov/llm-wiki-skill.git
```

```bash
python3 llm-wiki-skill/scripts/install.py /path/to/project --init-wiki --channel release
```

## Self-diagnostics

Check the environment from the project where the kit is installed:

```bash
bin/wiki/doctor
```

On Windows: `bin\wiki\doctor.cmd`. The command checks that Python 3.10+ and at least one working forge client, `gh` or `glab`, are available. It does not depend on Python itself, so it also reports a missing Python. Exit code: 0 means the environment is ready, 1 means there are errors. Doctor writes nothing, does not access the network and does not check authentication. It runs on Linux, macOS and Windows. If only `python` is available and `python3` is not, run the commands as `python bin/wiki/<command>`.

## Checking the wiki

Run from the project where the kit is installed.

```bash
bin/wiki/lint --dry-run
```

The CLI checks local links and the wiki structure. It warns when the required pages `knowledge/GLOSSARY.md` and `knowledge/log.md` are missing, when the glossary has duplicate or empty H2 entries (`W_GLOSSARY_DUPLICATE`, `W_GLOSSARY_EMPTY`), and when log headings break the format: not a date, a repeated date, newer dates not on top (`W_LOG_HEADING`, `W_LOG_DUPLICATE`, `W_LOG_ORDER`). Frontmatter in an `index.md` inside `knowledge/` or in `log.md` is an error (`E_INDEX_FRONTMATTER`, `E_LOG_FRONTMATTER`): the OKF format forbids it there and allows it in the root `index.md`. To check the format of sources, use `bin/wiki/raw-lint` after installing the dependencies from `bin/wiki/requirements.txt`. Checking the content is the job of the `wiki-lint` skill.

## Delivering edits

The `wiki-maintainer` skill takes an edit to the main branch: it creates a worktree, runs the checks, opens an MR on GitLab or a PR on GitHub, waits for CI, merges when that is allowed, and removes the worktree. Project settings live in `wiki-maintainer.json` in the repository root:

```json
{
  "schema_version": 1,
  "merge": "ask",
  "changelog": "CHANGELOG.md"
}
```

| Setting | Ordinary edit | Merge |
| --- | --- | --- |
| No file | Stays local; an MR on request | On request |
| `"merge": "ask"` | Goes as far as an MR | The agent asks |
| `"merge": "auto"` | Goes as far as the merge | After the checks and a green CI |

The file takes effect once it is merged into the default branch on the remote: a task branch cannot change its own rules. The installer and the updater never create or change it.

| Field | When not set |
| --- | --- |
| `base_branch` | the default branch on the remote |
| `worktree_dir` | `.worktree` |
| `branch_prefix` | `wiki/` |
| `merge`: `ask` or `auto` | `ask` |
| `merge_method`: `merge`, `squash` or `rebase` | the only method the hosting allows, otherwise `merge` |
| `ci`: `required` or `none` | `required` when there is GitHub Actions or `.gitlab-ci.yml` |
| `checks`: a list of commands | `lint`, plus `raw-lint` and `okf-lint` where they apply |
| `forge`: `github` or `gitlab` | from the remote host name; set it for your own server without `github` or `gitlab` in the name |
| `changelog`: a path or `null` | `CHANGELOG.md` if it exists |
| `after_merge`: a list of commands | empty; `{mr}` is replaced with the MR number |

A command is a list of arguments, for example `["bin/notify-log", "{mr}"]`; no shell is involved. `after_merge` commands must be safe to run again.

```bash
bin/wiki/task config
bin/wiki/task list
```

`config` validates the settings, `list` shows the task worktrees and their MRs. `bin/wiki/task finish <task>` removes a worktree and its local branch only after a confirmed merge. It refuses when there are uncommitted edits or files that Git ignores, such as `.env.local`.

To have the agent use a fresh wiki for questions too, add this to the project `AGENTS.md`: "Before answering from the wiki, pull the main branch; deliver edits with the `wiki-maintainer` skill".

## OKF mode

A wiki can be kept in the [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format) 0.3: knowledge pages have frontmatter with `type`, `description`, their grounds (`sources`) and verification fields. The mode is switched on by `okf_version: "0.3"` in the root `index.md`. A new wiki created with `--init-wiki` starts in this mode.

| Command | What it does |
| --- | --- |
| `bin/wiki/okf-lint` | Checks the OKF format with the upstream validator |
| `bin/wiki/okf-scan [pages]` | Shows the reliability label, trust, status and freshness of pages |
| `bin/wiki/meta-lint [pages]` | Lists pages with gaps in their metadata |
| `bin/wiki/owners` | Shows the map of [knowledge owners](docs/owners.md) and the pages that wait for their review |
| `bin/wiki/migrate` | Shows the plan for converting an existing wiki; writes only with `--write` |

`migrate --write` is the only CLI command besides `update` that writes to the corpus. It makes a backup before writing; if the wiki is under git and the files in the plan are committed, no backup is needed, because git keeps the original versions. These commands need PyYAML from `bin/wiki/requirements.txt`; `lint` works without it. Until the root `index.md` has `okf_version`, `okf-lint` checks only the reserved files and warns with `W125`. The conversion procedure, verification and rollback are described in the [migration guide](docs/migration-0.3.0.md); the step-by-step procedure for an agent is in a [separate file](docs/migration-0.3.0-agent.md). [Source format](skills/wiki-query/references/raw.md) · [raw layout and CI](docs/raw-layout.md) · [Glossary and log](skills/wiki-query/references/glossary.md) · [Rules for working with the wiki](skills/wiki-query/references/contract.md) · [Wiki reading policy](skills/wiki-query/references/reading-policy.md)

## Recommended tools

If the wiki has 10 thousand documents or more, try the local search tool [qmd](https://github.com/tobi/qmd). At that size an agent can no longer comfortably read the whole index and search with `grep`. qmd searches Markdown without external services: full-text search, vector search and reranking with local models. Its `--json` and `--files` output suits agents. Before relying on it, test it on your own wiki and typical questions.

The kit does not install qmd and does not depend on it. The qmd index is stored outside the wiki, in `~/.cache/qmd/`, and is not committed. Things to keep in mind:

- Node.js 22+ is required. On first run qmd downloads models, about 2.3 GB.
- `qmd query` works best, especially with explicit `lex:` and `vec:` lines. The full-text `qmd search` does not handle Russian morphology and finds exact word forms only.
- The index does not watch files. After edits, run `qmd update && qmd embed`.

## Updating the tools

```bash
bin/wiki/update --check
bin/wiki/update
```

The first command checks whether an update is available. The second offers to install it.

The updater takes updates from the channel chosen at installation. The `main` channel follows the latest commit of the `main` branch. The `release` channel follows the latest stable release on GitHub. To switch channels, add `--channel main` or `--channel release`. The new channel is saved for subsequent updates.

The updater changes only the skills and `bin/wiki/`. Files in `raw/` and `knowledge/` are not changed without your consent. If the wiki has not been converted to OKF 0.3, the updater shows the migration command. In a terminal it offers the plan and migrates only after you agree; `--yes` does not start the migration. If you have edited managed files by hand, the updater stops. With the `--force` flag it replaces them and saves the previous versions in `.wiki-kit-backups/`. The list of changes by version is in the [CHANGELOG](CHANGELOG.md).

[MIT](LICENSE) license. Third-party materials are covered by their own licenses.
