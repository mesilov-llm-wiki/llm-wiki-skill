# LLM Wiki Skills

[English](README.md) · [Русский](README.ru.md) · **简体中文**

本项目按照 [Andrej Karpathy 的 LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) 思路，实现了一套基于 Markdown 的本地知识库。智能体把原始材料保存在 `raw/`，关联并更新 `knowledge/` 中的页面，维护概念术语表和重要知识变更的日志，并在回答问题时给出指向 wiki 材料的链接。

| 技能 | 作用 |
| --- | --- |
| [wiki-query](skills/wiki-query/SKILL.md) | 根据 wiki 回答问题，不修改文件 |
| [wiki-ingest](skills/wiki-ingest/SKILL.md) | 保存来源并补充相关页面 |
| [wiki-update](skills/wiki-update/SKILL.md) | 修订和重组已有页面 |
| [wiki-lint](skills/wiki-lint/SKILL.md) | 检查 wiki 的结构和内容 |
| [wiki-research](skills/wiki-research/SKILL.md) | 针对问题查找来源，并连同答案一起保存 |
| [wiki-maintainer](skills/wiki-maintainer/SKILL.md) | 通过 worktree、MR 和 CI 将修改送入主分支，并在完成后清理 |

技能、参考材料、`docs/` 中的文档、更新日志以及 CLI 的输出信息均为俄语。只有本 README 提供译文。

## 安装

需要 Python 3.10+。在本仓库的克隆目录中运行安装脚本，并传入已有项目目录的路径。

```bash
python3 scripts/install.py /path/to/project --init-wiki
```

默认按 Codex 配置安装。Claude Code 请加 `--agent claude`，OpenCode 请加 `--agent opencode`，DeepSeek Harness 请加 `--agent dsh`。如果项目里已经有 wiki，请去掉 `--init-wiki`。想先查看变更列表，请加 `--dry-run`。

技能安装到项目的 `.agents/skills/` 目录。Codex、OpenCode 和 DeepSeek Harness 会自行读取该目录。对于 Claude Code，安装脚本还会创建 `.claude/skills/<技能>` 链接。Codex 和 DeepSeek Harness 通过 `.git` 目录定位项目根目录。如果项目不在 Git 管理之下，请从项目根目录启动智能体。在 DeepSeek Harness 中，项目 `.dsh/skills/` 里的同名技能会替代已安装的技能。

上面的命令安装 `main` 分支的当前版本。要安装稳定版本，请按发布标签克隆仓库，并指定 `release` 通道：

```bash
git clone --branch v0.4.3 https://github.com/mesilov/llm-wiki-skill.git
```

```bash
python3 llm-wiki-skill/scripts/install.py /path/to/project --init-wiki --channel release
```

## 自检

在已安装工具集的项目中检查环境：

```bash
bin/wiki/doctor
```

在 Windows 上：`bin\wiki\doctor.cmd`。该命令检查是否有 Python 3.10+，以及是否至少有一个可用的 forge 客户端：`gh` 或 `glab`。它本身不依赖 Python，因此也能报告 Python 缺失。退出码：0 表示环境就绪，1 表示存在错误。doctor 不写入任何内容，不访问网络，也不检查登录状态。支持 Linux、macOS 和 Windows。如果只有 `python` 而没有 `python3`，请以 `python bin/wiki/<命令>` 的形式运行命令。

## 检查 wiki

在已安装工具集的项目中运行。

```bash
bin/wiki/lint --dry-run
```

CLI 检查本地链接和 wiki 结构。以下情况会给出警告：缺少必需页面 `knowledge/GLOSSARY.md` 或 `knowledge/log.md`；术语表中有重复或空的 H2 条目（`W_GLOSSARY_DUPLICATE`、`W_GLOSSARY_EMPTY`）；日志标题不符合格式，即不是日期、日期重复、较新的日期不在上方（`W_LOG_HEADING`、`W_LOG_DUPLICATE`、`W_LOG_ORDER`）。`knowledge/` 内的 `index.md` 和 `log.md` 中出现 frontmatter 属于错误（`E_INDEX_FRONTMATTER`、`E_LOG_FRONTMATTER`）：OKF 格式在这些文件中禁止 frontmatter，只允许根目录的 `index.md` 使用。要检查来源的格式，请先安装 `bin/wiki/requirements.txt` 中的依赖，再使用 `bin/wiki/raw-lint`。内容检查由 `wiki-lint` 技能负责。

## 交付修改

`wiki-maintainer` 技能负责把修改送入主分支：创建 worktree，运行检查，在 GitLab 上创建 MR 或在 GitHub 上创建 PR，等待 CI，在获得许可时合并，最后删除 worktree。项目设置保存在仓库根目录的 `wiki-maintainer.json` 中：

```json
{
  "schema_version": 1,
  "merge": "ask",
  "changelog": "CHANGELOG.md"
}
```

| 设置 | 普通修改 | 合并 |
| --- | --- | --- |
| 没有该文件 | 保留在本地；按要求创建 MR | 按要求 |
| `"merge": "ask"` | 直到创建 MR | 智能体先询问 |
| `"merge": "auto"` | 直到合并 | 检查通过且 CI 为绿色之后 |

该文件合并到 remote 的默认分支后才生效：任务分支不能修改自己的规则。安装程序和 updater 不会创建或修改它。

| 字段 | 未设置时 |
| --- | --- |
| `base_branch` | remote 的默认分支 |
| `worktree_dir` | `.worktree` |
| `branch_prefix` | `wiki/` |
| `merge`：`ask` 或 `auto` | `ask` |
| `merge_method`：`merge`、`squash` 或 `rebase` | 托管平台唯一允许的方式，否则为 `merge` |
| `ci`：`required` 或 `none` | 存在 GitHub Actions 或 `.gitlab-ci.yml` 时为 `required` |
| `checks`：命令列表 | `lint`，适用时还包括 `raw-lint` 和 `okf-lint` |
| `forge`：`github` 或 `gitlab` | 根据 remote 主机名判断；自建服务器名称中不含 `github` 或 `gitlab` 时需要设置 |
| `changelog`：路径或 `null` | 存在时为 `CHANGELOG.md` |
| `after_merge`：命令列表 | 空；`{mr}` 会替换为 MR 编号 |

每条命令是一个参数列表，例如 `["bin/notify-log", "{mr}"]`，不经过 shell。`after_merge` 中的命令必须可以安全地重复运行。

```bash
bin/wiki/task config
bin/wiki/task list
```

`config` 检查设置，`list` 显示任务的 worktree 及其 MR。`bin/wiki/task finish <任务>` 只在确认合并后才删除 worktree 和本地分支。如果存在未提交的修改，或存在被 Git 忽略的文件（例如 `.env.local`），该命令会拒绝执行。

如果希望智能体回答问题时也使用最新的 wiki，请在项目的 `AGENTS.md` 中加入：“回答 wiki 问题前先拉取主分支；使用 `wiki-maintainer` 技能交付修改”。

## OKF 模式

wiki 可以采用 [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format) 0.3 格式：知识页面带有 frontmatter，其中包含 `type`、`description`、依据（`sources`）和核验字段。根目录 `index.md` 中的 `okf_version: "0.3"` 表示启用该模式。用 `--init-wiki` 新建的 wiki 一开始就处于该模式。

| 命令 | 作用 |
| --- | --- |
| `bin/wiki/okf-lint` | 用上游校验器检查 OKF 格式 |
| `bin/wiki/okf-scan [页面]` | 显示页面的可靠性标签、可信度、状态和新鲜度 |
| `bin/wiki/meta-lint [页面]` | 列出元数据不完整的页面 |
| `bin/wiki/owners` | 显示[知识负责人](docs/owners.md)分布图以及等待其审核的页面 |
| `bin/wiki/migrate` | 显示已有 wiki 的转换计划；只有加 `--write` 才会写入 |

除 `update` 外，`migrate --write` 是唯一会写入语料库的 CLI 命令。写入前它会做备份；如果 wiki 在 git 管理之下且计划中的文件都已提交，则不需要备份，原始版本由 git 保存。这些命令需要 `bin/wiki/requirements.txt` 中的 PyYAML；`lint` 不需要它。在根目录 `index.md` 没有 `okf_version` 之前，`okf-lint` 只检查保留文件，并给出警告 `W125`。转换步骤、检查和回滚见[迁移指南](docs/migration-0.3.0.md)；供智能体使用的分步流程见[单独的文件](docs/migration-0.3.0-agent.md)。[来源格式](skills/wiki-query/references/raw.md) · [raw 布局与 CI](docs/raw-layout.md) · [术语表和日志](skills/wiki-query/references/glossary.md) · [wiki 工作规则](skills/wiki-query/references/contract.md) · [wiki 阅读规则](skills/wiki-query/references/reading-policy.md)

## 推荐工具

如果 wiki 中的文档达到 1 万篇以上，可以试试本地搜索工具 [qmd](https://github.com/tobi/qmd)。到了这个规模，智能体已经很难完整读取索引并用 `grep` 搜索。qmd 不依赖外部服务即可搜索 Markdown：全文搜索、向量搜索，以及用本地模型重排序。`--json` 和 `--files` 输出便于智能体使用。在依赖它之前，请先用自己的 wiki 和典型问题验证效果。

工具集不安装 qmd，也不依赖它。qmd 的索引保存在 wiki 之外的 `~/.cache/qmd/` 中，不提交到仓库。注意事项：

- 需要 Node.js 22+。首次运行时 qmd 会下载模型，约 2.3 GB。
- `qmd query` 效果最好，尤其是显式写出 `lex:` 和 `vec:` 行时。全文搜索 `qmd search` 不处理俄语词形变化，只能找到完全一致的词形。
- 索引不会监视文件变化。修改后请运行 `qmd update && qmd embed`。

## 更新工具

```bash
bin/wiki/update --check
bin/wiki/update
```

第一条命令检查是否有更新。第二条命令提示安装更新。

updater 从安装时选择的通道获取更新。`main` 通道跟随 `main` 分支的最新提交。`release` 通道跟随 GitHub 上最新的稳定版本。要切换通道，请加 `--channel main` 或 `--channel release`。新通道会保存下来，供以后的更新使用。

updater 只修改技能和 `bin/wiki/`。未经您同意，`raw/` 和 `knowledge/` 中的文件不会被修改。如果 wiki 尚未转换为 OKF 0.3，updater 会显示迁移命令。在终端中它会给出计划，只有在您同意后才执行迁移；`--yes` 不会启动迁移。如果您手动修改过受管理的文件，updater 会停止。加上 `--force` 后，它会替换这些文件，并把之前的版本保存到 `.wiki-kit-backups/`。各版本的变更列表见 [CHANGELOG](CHANGELOG.md)。

许可证：[MIT](LICENSE)。第三方材料适用其各自的许可证。
