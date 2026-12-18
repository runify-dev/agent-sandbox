# ctx：两级上下文工具

沙箱运行时镜像内置的上下文工具：模型把重要信息记到磁盘上，需要时按问题只取回相关的几条。单文件、只依赖 Python 标准库（`sqlite3`）。

- 源码：`runtime/ctx/ctx.py`，测试：`runtime/ctx/test_ctx.py`
- 镜像里装成命令 `ctx`（`/usr/local/bin/ctx`）和 Python 模块（`import ctx`），在只读的根文件系统里，模型改不了
- 给模型的用法写在 `docs/agent-prompt.md` 的"上下文（ctx）"一节

## 数据放在哪

```
/opt/user/.context/ctx.db           用户级：这个用户的所有对话共享
/opt/workspace/.context/ctx.db      对话级：只属于当前对话
```

代码在镜像里，数据在挂载目录里：升级镜像不影响已有数据；清理接口删除对话目录时，对话级上下文一起删除。

| 级别 | 存什么 | 谁能召回 |
|---|---|---|
| 用户级 `--scope user` | 长期偏好、规范、环境事实（表结构、接口）、踩过的坑 | 这个用户的每一个对话 |
| 对话级 `--scope session`（默认） | 本次的目标、进展、决定、中间结论、对话目录里的文件索引 | 只有当前对话 |

不传 session 调用沙箱时，`/opt/workspace` 和 `/opt/user` 是同一个目录，这时只有一个库，所有条目都按用户级处理。

用户的长期记忆全部放在用户级，不再单独维护 `MEMORY.md`：
- 长期偏好和规范用置顶的用户级条目（`-k preference --scope user --pin`），每个对话的每次召回都会带上。置顶先占用召回的字数预算，提示词要求控制在 15 条左右
- 环境事实、经验不置顶，按问题召回
- 技能（`/opt/user/skills`）和长篇笔记（`/opt/user/notes`）是文件，`ctx index skills notes --scope user` 建一次索引后按问题召回，之后自动跟上文件的增加和修改
- 旧版本留下的 `/opt/user/MEMORY.md` 由模型迁移成用户级条目后改名为 `MEMORY.md.migrated`，见 `docs/agent-prompt.md`

## 召回规则（"只召回对当前用户有用的"）

| 规则 | 说明 |
|---|---|
| 两级合并 | 默认同时查用户级和当前对话的对话级，放在一起统一打分；别的对话的对话级内容永远看不到 |
| 用户过滤 | 设置 `CTX_USER`（或 `--user`）后，只召回该用户的条目和没有归属的条目 |
| 相关度阈值 | 中英文混合检索（英文按词，中文按字 + 二元组，BM25）；结果必须覆盖足够比例的查询词（默认 30%），且不低于最高分的 40%；不相关就返回空，宁缺毋滥 |
| 有效性 | `forget` 的、被 `--supersedes` 取代的、`--ttl` 过期的、`compact` 归档的都不召回 |
| 置顶 | `--pin` 的条目每次召回都会带上；用户级置顶会出现在这个用户的每个对话里，只用于长期要求 |
| 加权 | 重要度 1-5、新近程度（24 小时半衰期）参与排序 |
| 去重和预算 | 内容高度重复的只留一条（包括两个级别记了同一件事）；总长度受 `--max-chars` 限制，长内容只截取命中关键词附近的片段 |
| 文件 | `index` 过的目录，每次召回前自动增量刷新，结果带 `路径:行号` |

## id

条目 id 带级别前缀：`s12` 是对话级第 12 条，`u5` 是用户级第 5 条。`get`、`update`、`forget`、`--supersedes` 都用这个 id；不带前缀按对话级处理。

## 函数 / 命令一览

命令行：`ctx <命令>`（`ctx --help`、`ctx <命令> --help` 看参数）；Python：`import ctx`。

| Python | 命令行 | 作用 |
|---|---|---|
| `add(content, kind, tags, importance, pin, scope, user, source, ttl, supersedes)` | `add "内容" -k fact --scope user -t a,b -i 4 --pin --ttl 2h --supersedes s3` | 记录；同一级别内容相同自动合并 |
| `promote(ids, pin)` | `promote s3,s5` | 对话级 → 用户级（原条目标记为被取代） |
| `recall(query, k, kinds, tags, scope, user, max_chars, include_pinned, include_files)` | `recall "问题" -k 8 --scope all --kinds fact,decision --no-files` | 按问题召回 |
| `get(ids)` | `get s3,u5` | 看完整内容 |
| `list_entries(kind, tag, scope, limit, status)` | `list --scope user --kind preference --status all` | 按时间列出 |
| `update(id, content, kind, tags, add_tags, importance, pin, ttl)` | `update u5 --content "..." --unpin` | 修改 |
| `forget(ids, hard)` | `forget s3,u5 [--hard]` | 不再召回（默认可恢复） |
| `restore(ids)` | `restore s3` | 恢复 |
| `index(paths, scope)` / `unindex(paths, scope)` | `index uploads output` / `index notes --scope user` | 文件建索引 / 移除；路径相对各自的根目录 |
| `digest(scope, max_chars, limit)` | `digest -n 20` | 不需要问题的概览：置顶 → 约束/偏好 → 任务 → 最近重要的 |
| `compact(keep, scope)` | `compact --keep 200 --scope session` | 条目过多时归档低价值的 |
| `stats()` / `export(fmt, scope)` | `stats` / `export --scope user` | 统计 / 导出 |
| `reset(scope, confirm)` | `reset --scope session --yes` | 清空某一级（不可恢复，必须指定级别） |
| `journal(n, failed, execs_only, ref)` | `journal` / `journal -n 50 --failed --execs` / `journal 12` | 查看命令日志（只读），见下文 |
| `skills(search, k, source)` / `check_skills(root)` | `skills` / `skills --search "表格 Excel xlsx"` / `skills --check` | 列出或搜索技能、检查 SKILL.md，见下文 |

所有命令加 `--json`（放在子命令前：`ctx --json recall ...`）输出 JSON。
内容很长或包含引号时用标准输入：`ctx add -k fact <<'EOF' ... EOF`。

`kind`：`preference` 偏好、`constraint` 限制、`fact` 事实、`decision` 决定、`task` 目标/待办、`progress` 进展、`note` 笔记（默认）、`turn` 对话要点、`tool` 工具结论、`summary` 阶段总结。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `CTX_ROOT` | `/opt/workspace`（不存在时用当前目录） | 对话目录 |
| `CTX_HOME` | `$CTX_ROOT/.context` | 对话级数据目录 |
| `CTX_USER_ROOT` | `/opt/user`（不存在时没有用户级） | 用户目录 |
| `CTX_USER_HOME` | `$CTX_USER_ROOT/.context` | 用户级数据目录 |
| `CTX_USER` | 空 | 当前用户；可以由业务后端在 exec 的 `env` 里传 |
| `CTX_JOURNAL` | `$CTX_ROOT/.journal.jsonl`；沙箱里由服务设置为 `/opt/journal/journal.jsonl` | 命令日志文件 |
| `CTX_SKILLS_DIR` | `/opt/skills` | 内置技能目录 |

## 命令日志（journal）

沙箱服务在每次 `run_command` 和文件操作前后自动追加命令日志（服务端 `journal.go`，格式见 README 的"命令日志"）。日志在沙箱挂载之外，只读挂到 `/opt/journal`，服务通过 `CTX_JOURNAL` 告诉 ctx 它的位置。模型和 ctx 都不能写这个文件，ctx 只负责读：

- `ctx journal`：最近 20 条（`-n 0` 全部），每条一行：编号、时间（UTC）、语言、状态、命令第一行；文件操作显示路径
- 状态：`exit=N 耗时`、`超时`、`出错`、`未完成`（没有结束记录，结果未知）、`执行中`（最后一条没结束的命令，通常就是这次调用 `ctx journal` 的命令）
- `--failed` 只看失败、超时、出错和未完成的命令；`--execs` 不看文件操作
- `ctx journal 12`（编号或日志里的 id）：这一条的完整命令、stdout / stderr 结尾和错误

命令日志是原始流水，不参与 `recall`，也不会被 `index`（以 `.` 开头的文件不建索引）。从日志里得出的结论由模型自己 `ctx add` 记下来。

## 技能（skills）

技能是一个目录，`SKILL.md` 开头的 frontmatter 写 `name`（和目录名一致）和 `description`，正文写步骤和注意事项。`ctx skills` 从两处读：

| 来源 | 目录 | 说明 |
|---|---|---|
| 内置 | `$CTX_SKILLS_DIR`（`/opt/skills`） | 镜像自带，只读，源码在 `runtime/skills/` |
| 用户 | `$CTX_USER_ROOT/skills`（`/opt/user/skills`） | 模型给这个用户沉淀的；和内置技能同名时覆盖内置的 |

- `ctx skills`：列出全部，内置和用户的分开显示。`--source builtin|user` 只看一处，`builtin` 也列出被用户覆盖的内置技能
- `ctx skills --search "表格 Excel xlsx 分析"`（也可以不写 `--search`）：任意一个词命中就算，按 BM25 打分，名字 ×3、描述 ×2、正文 ×1，只命中单个汉字不算，返回最相关的 `-k` 个（默认 5）。不做语义理解：由模型把用户的问题改写成多个关键词（同义词、中英文、文件格式），提示词里有要求
- 每次现读 `SKILL.md`，不建索引，增删技能马上生效
- frontmatter 可以写 `related`：做这类任务时常要配合的其他技能，逗号分隔的技能名（如 pptx 的 `related: theme-factory, data-visualization, …`）。模型搜技能用的是用户原话里的词，搜不到"做 PPT 还要用的配色、图表技能"，所以由写技能的人声明。搜索和列出时每个技能下多一行"常配合：…"（只列实际存在的技能，用户技能可以引用内置技能），JSON 里是 `related` 数组。什么时候用、产出怎么接进来写在正文里
- `ctx skills --check [目录]`：严格检查（默认内置目录），缺 `SKILL.md`、缺 frontmatter / `name` / `description`、`name` 和目录名不一致、目录名不是小写短横线、`related` 里的技能不存在或正文没提到它（没写怎么配合），都报出来并返回 1。构建镜像时对 `/opt/skills` 运行。列出和搜索时不严格，用户技能有问题也照样列出，并附上问题

## 测试

```bash
cd runtime/ctx && python3 -m unittest test_ctx
```

CI 的 `ctx unit tests` 跑单元测试，`smoke_test.sh` 在真实沙箱里验证命令可用、两级召回和对话隔离。
