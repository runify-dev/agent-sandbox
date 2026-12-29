# Agent Sandbox

基于 Docker 的代码执行沙箱。Go 服务通过 Docker Engine API 管理容器。

数据按两级隔离：

- `scope`：数据归属，比如用户 id。每个 scope 有一个长期空间，跨对话共享
- `session`：scope 下的一次对话，比如 chat_id，可选。每个 session 有自己私有的工作目录和容器

```
宿主机                                      容器 (scope=u1, session=chatA)
<root>/u1/workspace/          ──bind──>     /opt/user        用户长期空间
<root>/u1/sessions/chatA/     ──bind──>     /opt/workspace   当前对话目录（cwd）
<root>/u1/journal/chatA/      ──bind(ro)──> /opt/journal     命令日志，只读
```

- chatA 的容器里根本没有挂载 chatB 的目录，对话之间真正隔离；`/opt/user` 所有对话共享
- 不传 session 时，`/opt/workspace` 和 `/opt/user` 都是 scope 的长期空间
- 第一次调用时创建容器，之后的调用通过 `exec` 复用；空闲超过 `SANDBOX_IDLE_TTL`（默认 10 分钟）自动销毁容器，**数据保留**
- 运行时镜像包含 Python 3.13、Node.js 22、ffmpeg、LibreOffice、LaTeX（texlive + xelatex/xeCJK，manim 公式用，公式里能直接写中文）、离线中文配音（sherpa-onnx + Kokoro 模型）、无界面浏览器（Playwright + Chromium，`webshot` 命令给 HTML 截图、转 PDF）、联网搜索和读网页（`websearch` 调用自建的 SearXNG，`webfetch` 用 crawl4ai 把网页正文转成 Markdown，见[网页搜索](#网页搜索searxng)）、git/curl/wget/zip/unzip/jq、数据库客户端（sqlite3/psql/mysql/redis-cli）和常用的 Python 包（含 SQLAlchemy、PostgreSQL/MySQL/Oracle/SQL Server/Redis/MongoDB/DuckDB/ClickHouse 驱动）（git 只能用 https 克隆，ssh 不可用），以及内置的上下文工具 `ctx`：对话级数据在 `/opt/workspace/.context`、用户级在 `/opt/user/.context`，按问题只召回相关内容，见 [docs/ctx.md](docs/ctx.md)；还内置了一组技能，放在 `/opt/skills`，见下文"内置技能"

建议在给模型的工具说明里写明：当前对话的工作目录是 `/opt/workspace`，生成的文件都放在这里；`/opt/user` 是用户的长期空间，只有用户明确要求时才使用。scope 和 session 由业务方根据当前会话填写，不要让模型传。

## 安装（生产环境）

Linux 服务器上一条命令完成安装：没有 Docker 时自动安装，生成 API key，拉取 GHCR 上发布的镜像并启动。

```bash
curl -fsSL https://raw.githubusercontent.com/runify-dev/agent-sandbox/main/install.sh | sudo bash
```

- 安装到 `/opt/agent-sandbox`，数据在 `/opt/agent-sandbox/data`，配置和 API key 在 `/opt/agent-sandbox/.env`
- 服务由 Docker Compose 管理（`restart: unless-stopped`），Docker 本身由 systemd 管理并开机自启，不需要额外的 systemd 服务
- 默认只监听 `127.0.0.1:8090`。需要给其他机器上的 MaxKB 调用时，在 `.env` 里设置 `SANDBOX_BIND=0.0.0.0` 并配好防火墙
- 指定版本：`curl -fsSL .../install.sh | sudo VERSION=0.1.0 bash`
- 修改配置：编辑 `/opt/agent-sandbox/.env`（列出了所有可改的配置，每项有说明，注释掉的是默认值），再执行 `cd /opt/agent-sandbox && docker compose up -d`
- 第一次安装时可以直接传配置，会写进 `.env`：`curl -fsSL .../install.sh | sudo SANDBOX_BIND=0.0.0.0 SANDBOX_CPUS=2 bash`
- 升级：重新执行安装命令，会保留已有的 `.env`，新版本增加的配置项以注释形式补在末尾；已有的值不会被命令行传的值覆盖
- 国内服务器：Docker 没装时可以用 `curl -fsSL .../install.sh | sudo MIRROR=aliyun bash` 从阿里云源安装 Docker。脚本只需要下载 `install.sh` 这一个文件；如果 `raw.githubusercontent.com` 不稳定，也可以 `git clone` 仓库后直接执行 `sudo ./install.sh`。GHCR 拉取镜像慢时，可以把镜像同步到自己的仓库并设置 `AGENT_SANDBOX_IMAGE_PREFIX`
- 离线安装：在能联网的机器上 `docker save` 三个镜像（沙箱服务、运行时、网页搜索用的 SearXNG，名字见 `install.sh`），拷到服务器上 `docker load`，然后用 `AGENT_SANDBOX_SKIP_PULL=1` 执行 `install.sh`。发布页的离线包（`offline/build.sh` 打的）已经包含这三个镜像
- 离线包分卷：GitHub Release 单个文件必须小于 2GiB，离线包太大时会切成 `.tar.part00`、`.tar.part01`……。把同一架构的所有分卷和 `.tar.sha256` 下载到同一个目录，校验后合并解压（没有分卷时直接 `tar -xf` 那个 `.tar`）：

  ```bash
  f=agent-sandbox-offline-0.1.7-linux-amd64   # 换成实际的版本和架构
  sha256sum -c $f.tar.sha256
  cat $f.tar.part* | tar -xf -
  cd $f
  sudo ./offline-install.sh
  ```
- 发布到阿里云 OSS（可选，维护者用）：在 GitHub 仓库的 Settings → Secrets and variables → Actions 里配置变量 `OSS_BUCKET`、`OSS_REGION`（如 `cn-hangzhou`）和密钥 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`，之后每次推送 `v*` 标签都会把离线包和 `install.sh` 传到 `agent-sandbox/v<版本>/`，并更新 `agent-sandbox/install.sh`。其他可选变量见 `offline/upload-oss.sh`

## 从源码构建与启动（开发）


```bash
cd agent-sandbox
docker build -t agent-sandbox-runtime:latest ./runtime
export SANDBOX_API_KEY=$(openssl rand -hex 24)
docker compose up -d --build sandbox-server
```

macOS 的 Docker Desktop 默认不共享 `/opt`，可以在 `.env` 里设置 `SANDBOX_DATA_ROOT=$HOME/agent-sandbox-data`。

启动后运行冒烟测试（会读取 `.env` 里的 key）：

```bash
./smoke_test.sh .
```

不用 Docker 直接运行（需要 Go 1.26+，并有 docker.sock 访问权限）：

```bash
cd agent-sandbox
SANDBOX_API_KEY=xxxxxxxxxxxxxxxx go run .
```

## CI 与发布

- `.github/workflows/ci.yml`：push 到 main 或提 PR 时运行 gofmt / vet / 单元测试，然后构建两个镜像、启动服务并跑完整的 `smoke_test.sh`
- `.github/workflows/release.yml`：推送 `v*` 标签（如 `git tag v0.1.0 && git push origin v0.1.0`）时构建 amd64 + arm64 镜像，发布到 `ghcr.io/runify-dev/agent-sandbox-server` 和 `ghcr.io/runify-dev/agent-sandbox-runtime`。runtime 镜像的两个架构分别在原生的 amd64、arm64 机器上构建（构建时要启动 Chromium 跑技能测试，QEMU 模拟下会失败），再合成一个多架构镜像

## API

所有 `/v1/*` 接口都需要携带 `X-API-Key: <key>` 或 `Authorization: Bearer <key>`。

### 统一响应和错误码

所有接口的 HTTP 状态码都是 200，结果看返回体里的 `code`，`0` 表示成功：

```json
{"code": 0, "message": "ok", "data": {"stdout": "hi\n", "exit_code": 0}}
{"code": 30003, "message": "not found", "data": null}
```

- 下面各接口写的「返回」都是 `data` 的内容
- 出错时 `data` 一般是 `null`，个别错误会带细节（比如 `30014` / `30015` 带 `edit_index` 和 `matches`）
- `message` 是给人和模型看的，可以直接作为工具结果返回；程序判断用 `code`，不要匹配 `message` 的文字
- 唯一的例外是**下载文件成功**：直接返回文件内容，带 `Content-Disposition: attachment`，Range 请求按 HTTP 标准返回 206 / 416。下载出错时同样是 200 + JSON，所以下载时要先看有没有 `Content-Disposition: attachment`，没有就按 JSON 解析错误
- 已经发布的错误码不会改含义，只会新增

| code | 含义 |
|---|---|
| 0 | 成功 |
| **通用** | |
| 10000 | 服务内部错误，`message` 里是原始错误 |
| 10001 | API key 缺失或错误 |
| 10002 | 请求体不是合法 JSON、字段类型不对或包含未知字段 |
| 10003 | 请求体超过大小限制 |
| 10004 | scope 格式不对（只允许 `[A-Za-z0-9_-]`，字母或数字开头，最长 64） |
| 10005 | session 格式不对（规则同 scope） |
| 10006 | 接口不存在，或者 HTTP 方法不对 |
| 10007 | 请求来自沙箱网络，不允许调用管理接口 |
| **执行和沙箱** | |
| 20001 | `language` 不是 `python` / `node` / `bash` |
| 20002 | `code` 为空 |
| 20003 | 活跃容器数达到 `SANDBOX_MAX_SESSIONS` |
| 20004 | 沙箱正在执行代码，不能销毁 |
| 20005 | 创建、执行或销毁容器时 Docker 出错 |
| 20006 | 这个对话里同一段代码已经连续 5 次输出完全相同，这次没有执行，见「重复执行」 |
| **文件** | |
| 30001 | 路径包含非法字符 |
| 30002 | 需要文件路径，传的是根目录 |
| 30003 | 文件或目录不存在 |
| 30004 | 需要文件，路径是目录 |
| 30005 | 路径是 FIFO、设备等特殊文件 |
| 30006 | 不能通过符号链接编辑文件 |
| 30007 | 文本接口遇到二进制文件（含 NUL 字节） |
| 30008 | 文本接口遇到非 UTF-8 文件（比如 GBK） |
| 30009 | 上传超过 `SANDBOX_MAX_UPLOAD_MB`，或文本文件超过 10MB |
| 30010 | 不能删除工作区根目录 |
| 30011 | `offset` / `limit` 不是正整数 |
| 30012 | `offset` 超过文件行数 |
| 30013 | `edits` 为空、超过 50 条，或某条 `old` / `new` 不合法 |
| 30014 | 某条编辑的 `old` 在文件里找不到，`data` 里有 `edit_index` 和 `matches` |
| 30015 | 某条编辑的 `old` 匹配到多处，`data` 里有 `edit_index` 和 `matches` |
| 30016 | `view` 不是 `text` / `list` |
| 30017 | 打开、创建、删除失败，包括路径通过符号链接逃出工作区 |
| 30018 | `view=list` 但路径是文件 |
| **环境变量** | |
| 40001 | 变量名不合法 |
| 40002 | 变量名是系统保留的 |
| 40003 | 缺少 `value` |
| 40004 | `value` 超过 64KB |
| 40005 | `value` 包含 NUL |
| 40006 | 变量数超过每个 scope 100 个的上限 |
| 40007 | 要删除的变量不存在 |
| 40008 | 服务没有配置 `SANDBOX_SECRET_KEY`，不能保存或读取 secret |
| 40009 | secret 解密失败，一般是 `SANDBOX_SECRET_KEY` 换过 |
| **网络**（不是接口错误，见下方说明） | |
| 50001 | 域名不在白名单 `SANDBOX_EGRESS_ALLOWLIST` |
| 50002 | 端口不在 `SANDBOX_EGRESS_PORTS` |
| 50003 | 域名解析到内网或保留地址，沙箱不能访问 |
| 50004 | 允许访问但连接失败：DNS 解析失败、连接超时、对方拒绝连接等 |
| 50005 | 发给代理的不是代理请求 |
| **网络授权接口** | |
| 50101 | 没有开启用户授权（`SANDBOX_EGRESS_APPROVABLE` 为空） |
| 50102 | 域名格式不对 |
| 50103 | 授权数超过每个 scope 100 条的上限 |
| 50104 | 要撤销的授权不存在（或已过期） |
| 50105 | `ttl_seconds` 不是非负整数 |
| 50106 | 要授权的地址不在 `SANDBOX_EGRESS_APPROVABLE` 范围内，需要管理员放行 |

50001–50005 是沙箱里的代码访问外网时，白名单代理返回给代码的错误，不会作为接口的 `code` 出现（`exec` 本身是成功的）。它们出现在两个地方：

- 代码自己看到的报错：HTTPS 请求的错误码在状态行里，比如 Python `requests` 报 `Tunnel connection failed: 403 sandbox egress denied [50001]: host api.example.com is not in allowlist ...`；HTTP 请求返回上面格式的 JSON。响应都带 `X-Sandbox-Code` 头。`curl` 访问 HTTPS 时只显示 `CONNECT tunnel failed, response 403`，看不到原因
- `exec` 返回的 `data.needs_user_action`：50001–50003 会被记录下来，不管代码有没有打印报错都能拿到，见「POST /v1/exec」

### POST /v1/exec

```json
{
  "scope": "u1",
  "session": "chatA",
  "language": "python",
  "code": "import os; print(os.listdir('.'))",
  "timeout": 30,
  "env": {"FOO": "bar"}
}
```

- `scope`：必填；`session`：可选
- `language`：`python` | `node` | `bash`（ffmpeg 通过 bash 调用）
- `timeout`：秒，不传使用默认值，最大不超过 `SANDBOX_MAX_TIMEOUT`
- `env`：可选，只对这一次执行有效。和 scope env（见下方「环境变量」）同名时覆盖它；不能使用系统保留的变量名
- 代码通过 stdin 传给解释器，工作目录是 `/opt/workspace`

返回：

```json
{"stdout": "...", "stderr": "", "exit_code": 0, "timed_out": false, "truncated": false, "duration_ms": 42}
```

`stdout` / `stderr` 里出现这个 scope 的 secret 环境变量原值时会替换成 `***`。

执行期间有请求被白名单代理拦截时，`data` 里多一个 `needs_user_action`（没有时不返回这个字段），同一个域名和端口只出现一次，最多 20 条：

```json
"needs_user_action": [
  {"type": "egress", "code": 50001, "message": "host api.example.com is not in allowlist (SANDBOX_EGRESS_ALLOWLIST); do not retry, tell the user an administrator must allow api.example.com", "host": "api.example.com", "port": 443, "approvable": false}
]
```

- `code`：50001 域名不在白名单，50002 端口不允许，50003 解析到内网地址。连接失败（50004）不在这里，那不是权限问题
- `approvable`：用户能否自己批准。50001 的 `host` 在 `SANDBOX_EGRESS_APPROVABLE` 范围内时为 `true`，`message` 也会改成 `host xxx is not in allowlist and has not been approved; ...`，业务后端可以问用户是否允许，同意后调 `PUT /v1/scopes/{scope}/egress`（一次传所有 host）授权再重新执行，见「网络授权」。50002、50003 永远是 `false`，用户批准了也解决不了
- 只在 `SANDBOX_NETWORK=proxy` 时有；`none` 模式下完全断网，没有代理，无法记录
- 模型能直接看到这个字段，不需要解析输出；建议在提示词里告诉模型「看到 `needs_user_action` 时不要重试，告诉用户需要放行哪个域名」

**重复执行**：模型偶尔会退化成反复发同一条命令（代码一字不差、输出一模一样，中间没有新的推理）。同一个 session 里同一段代码（`language` + `code`）连续第 3 次得到相同输出（`stdout`、`stderr`、`exit_code`、`timed_out` 都相同）时，`data` 里多一个 `notice`，提醒模型换思路或停下来告诉用户；连续 5 次相同之后，同样的代码不再执行，返回 `20006`。代码有任何改动、或者输出变了（比如轮询时进度在走），计数从头开始；通过文件接口写入或编辑了文件（内容没变的编辑不算）也从头开始，改完脚本再跑同一条命令不会被拒绝，改的是长期空间时这个 scope 的所有对话都重新计数；要等一个长时间不变的状态时，在一条命令里循环等到它变化（如 `until test -f done.flag; do sleep 5; done`），不要反复发同一条查询。

代码本身出错（异常、非 0 退出、超时）不算接口错误：`code` 仍然是 0，看 `data` 里的 `exit_code` / `timed_out`。常见的接口错误：`20001` `20002` 参数不对，`40001` `40002` `env` 的变量名不合法或是保留名，`20003` 容器数达到上限，`40008` `40009` scope 里存有 secret 但读不出来。

### 环境变量（scope env）

用户配置、长期保存的环境变量，服务在每次 exec 时自动注入，修改或删除后下一次执行立即生效，不需要重建容器。调用方（业务后端）只需要在用户配置时调一次，exec 时不需要传，也拿不到 secret 的值。

| 方法 | 路径 | 说明 |
|---|---|---|
| `PUT` | `/v1/scopes/{scope}/env/{name}` | 新增或修改，请求体 `{"value": "...", "secret": false}` |
| `GET` | `/v1/scopes/{scope}/env` | 列出这个 scope 的变量，secret 只返回掩码 |
| `DELETE` | `/v1/scopes/{scope}/env/{name}` | 删除，不存在时返回 `40007` |

```bash
# 普通配置：明文保存，查询时返回原值
curl -X PUT http://127.0.0.1:8090/v1/scopes/u1/env/PIP_INDEX_URL -H "X-API-Key: $KEY" \
  -d '{"value": "https://mirrors.aliyun.com/pypi/simple"}'
# secret：加密保存，查询时只返回掩码，输出里出现原值时替换成 ***
curl -X PUT http://127.0.0.1:8090/v1/scopes/u1/env/OPENAI_API_KEY -H "X-API-Key: $KEY" \
  -d '{"value": "sk-...", "secret": true}'
```

`PUT` 的 `data` 是 `{"name": "OPENAI_API_KEY", "secret": true, "value_hint": "sk-…xyz", "updated_at": "..."}`（非 secret 返回 `value`），`GET` 返回 `{"env": [...]}`，每一项格式相同。

- 变量名：`^[A-Za-z_][A-Za-z0-9_]*$`，最长 128；值最大 64KB，不能包含 NUL；每个 scope 最多 100 个
- 保留变量名，exec 的 `env` 和 scope env 都不能设置：`PATH` `HOME` `USER` `LOGNAME` `SHELL` `PWD` `HOSTNAME` `HTTP_PROXY` `HTTPS_PROXY` `NO_PROXY` `ALL_PROXY`（不区分大小写）`NODE_USE_ENV_PROXY` `PYTHONUSERBASE` `GIT_CONFIG_GLOBAL` `GIT_CONFIG_SYSTEM` `GIT_CONFIG_NOSYSTEM` `GIT_ASKPASS` `GIT_SSH` `GIT_SSH_COMMAND` `SSH_AUTH_SOCK`，以及 `LD_`、`SANDBOX_` 开头的名字
- 优先级：系统保留变量 > exec 的 `env` > scope env > 系统默认值（`SANDBOX_PIP_INDEX_URL`、`SANDBOX_NPM_REGISTRY` 等）
- 保存在 `<SANDBOX_DATA_ROOT>/<scope>/config/env.json`，这个目录不挂进容器；secret 用 `SANDBOX_SECRET_KEY` 做 AES-256-GCM 加密。没有配置密钥时保存 secret 返回 `40008`，普通变量不受影响
- `DELETE /v1/scopes/{scope}?purge=true` 会一并删除

**输出脱敏**：exec 的 `stdout` / `stderr`、`?view=text` 读取的内容、`PATCH` 返回的 `diff` 里，secret 的原值替换成 `***`（长度小于 8 的值不处理，多行的值按行匹配）。文件本身不会被修改，原始下载接口（不带 `view=text`）也不处理。这只能防止 key 被**无意中**打印出来（`env`、报错信息、调试日志），挡不住有意外传：代码可以直接读到环境变量，换个编码输出就能绕过。只建议存放可以撤销、权限可控的 key。

### 清理

| 方法 | 路径 | 说明 |
|---|---|---|
| `DELETE` | `/v1/scopes/{scope}/sessions/{session}` | 销毁这个对话的容器，数据保留 |
| `DELETE` | `/v1/scopes/{scope}/sessions/{session}?purge=true` | 同时删除这个对话的目录，对话被删除时调用 |
| `DELETE` | `/v1/scopes/{scope}` | 销毁这个 scope 下所有对话的容器，数据保留 |
| `DELETE` | `/v1/scopes/{scope}?purge=true` | 同时删除 scope 的全部数据，用户被删除时调用 |

成功时返回 `{"status": "removed"}`；有正在执行的任务时返回 `20004`。

### 命令日志

服务端自动把每次 exec 和文件操作追加到 `<root>/<scope>/journal/<session>/journal.jsonl`（不带 session 的调用写在 `journal/_scope/`）。它用于审计，也让 agent 异常退出、没来得及把进展写进 ctx 时，接手的对话可以用 `ctx journal` 看到上次实际执行了什么、做到哪一步。

- exec 执行前先写 `exec_start`（命令），结束后写 `exec_end`（退出码、耗时、stdout/stderr 结尾、被拦截的请求、错误）。只有 start 没有 end 的命令说明执行中服务重启、容器被重置或请求中断
- 文件接口记录 `file_write` / `file_edit` / `file_read` / `file_delete`，只记路径、大小、替换次数、读取的行范围，不记内容
- 命令、输出、错误都先用 secret 脱敏；命令最多记 8KB，输出各保留最后 2KB
- 日志目录不在沙箱可写的任何挂载里，**只读**挂到容器的 `/opt/journal`，容器里的 `CTX_JOURNAL=/opt/journal/journal.jsonl` 指向它：沙箱能读，但不能修改、删除或替换（Docker Desktop 上同样有效）
- 超过 `SANDBOX_JOURNAL_MAX_KB` 时只保留后一半；删除对话目录（`purge=true`）时一起删除这个对话的日志
- 旧版本写在对话目录里的 `.journal.jsonl` 不再更新，也不迁移（沙箱改得动，不能作为审计依据），可以手动删除。已经在运行的容器没有这个挂载，升级后重启服务（会清理旧容器）
- 写日志失败只记 warn 日志，不影响请求

### 文件接口

`{path}` 是相对路径。带 `?session=<session>` 时操作这个对话的目录（容器里的 `/opt/workspace`），不带时操作 scope 的长期空间（容器里的 `/opt/user`）。所有操作都通过 `os.Root` 限制在对应目录内，`../` 和指向目录外的符号链接都会被拒绝。

| 方法 | 路径 | 说明 |
|---|---|---|
| `PUT` | `/v1/files/{scope}/{path}` | 上传。请求体就是文件的原始字节，流式写入，自动创建上级目录，已存在则覆盖。上限 `SANDBOX_MAX_UPLOAD_MB`。不带 session 且路径在 `bin/` 下时文件可执行（0755），见「用户命令」 |
| `GET` | `/v1/files/{scope}/{path}` | 下载。文件直接返回内容（支持 Range，可以断点续传、拖动视频进度）；目录返回 JSON 文件列表；出错时返回 JSON（见「统一响应和错误码」） |
| `GET` | `/v1/files/{scope}/{path}?view=list` | 只列目录，路径是文件时返回 `30018`，不会下载文件 |
| `GET` | `/v1/files/{scope}/` | 列出根目录 |
| `DELETE` | `/v1/files/{scope}/{path}` | 删除文件或整个目录 |
| `GET` | `/v1/files/{scope}/{path}?view=text` | 带行号读取文本文件，见下方「文本读写」 |
| `PATCH` | `/v1/files/{scope}/{path}` | 按字符串替换修改文本文件，见下方「文本读写」 |

目录列表的 `data`：

```json
{"path": "videos", "entries": [{"name": "a.mp4", "is_dir": false, "size": 1048576, "mod_time": "2026-10-16T10:00:00Z"}]}
```

### 文本读写（给 AI agent 用）

这两个接口给模型读代码、改代码用，路径规则和上面的文件接口一样。只处理不超过 10MB 的 UTF-8 文本文件，二进制文件（含 NUL 字节）返回 `30007`，非 UTF-8 文件（比如 GBK）返回 `30008`。错误信息是写给模型看的，可以直接作为工具结果返回。

**读取：`GET /v1/files/{scope}/{path}?view=text&offset=1&limit=2000`**，返回的 `data`：

- `offset`：从第几行开始，从 1 开始数，默认 1
- `limit`：最多返回多少行，默认 2000，最大 2000

```json
{"path": "src/app.py", "content": "     1\tdef foo(x):\n     2\t    return x\n", "start_line": 1, "end_line": 2, "total_lines": 2, "truncated": false}
```

- `content` 每行前面是右对齐的行号加一个 tab，和 `cat -n` 一样，行号不是文件内容
- 后面还有内容没返回时 `truncated` 为 `true`：超过了 `limit`，或者返回内容超过 256KB
- 单行超过 2000 个字符会被截断，行尾加 `…[line truncated]`
- 不带 `view` 时还是原来的下载接口

**修改：`PATCH /v1/files/{scope}/{path}`**

```json
{
  "edits": [
    {"old": "def foo(x):\n    return x", "new": "def foo(x):\n    return x * 2"},
    {"old": "DEBUG = True", "new": "DEBUG = False", "replace_all": false}
  ]
}
```

- `edits` 1 到 50 条，按顺序应用，后一条看到的是前一条改完后的内容
- `old` 不能为空，必须和文件内容逐字匹配；`replace_all` 为 `false`（默认）时必须刚好出现一次，为 `true` 时替换所有出现的地方
- `new` 必填，空字符串表示删除；不能和 `old` 相同
- 全部成功才写入，任何一条失败文件都不会被修改。先写临时文件再改名，保留原文件权限
- 文件是 CRLF 换行而 `old` 里是 `\n` 时，会自动按 CRLF 匹配
- 只能修改已有的文件，新建文件用 `PUT`；不支持通过符号链接修改
- 同一个文件的修改请求串行执行

成功时 `data` 里是 unified diff（3 行上下文，最长 32KB，超过时 `diff_truncated` 为 `true`）：

```json
{"path": "src/app.py", "replacements": 2, "diff": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,4 +1,4 @@\n def foo(x):\n-    return x\n+    return x * 2\n \n-DEBUG = True\n+DEBUG = False\n", "diff_truncated": false}
```

`old` 没有找到返回 `30014`，不唯一返回 `30015`，`data` 里有第几条（`edit_index`，从 0 开始）和匹配次数：

```json
{"code": 30015, "message": "edits[1]: old matched 3 times; include more surrounding lines to make it unique, or set replace_all", "data": {"edit_index": 1, "matches": 3}}
```

**工具定义**

[examples/agent_file_tools.py](examples/agent_file_tools.py) 里有 `read_file` 和 `edit_file` 两个工具的定义（OpenAI function calling 格式）和调用实现，可以直接用：

- 工具参数里没有 scope 和 session，由业务方根据当前用户和对话传入，模型不能指定
- 模型传的是容器里的路径：`/opt/user/...` 操作 scope 长期空间，`/opt/workspace/...` 或相对路径操作当前对话目录，其他绝对路径直接报错
- 出错时返回错误文本给模型，不抛异常；`read_file` 没读完时会在末尾提示下一次的 `offset`
- 可选：业务方记录每个对话用 `read_file` 读过哪些文件，`edit_file` 遇到没读过的文件直接返回 `You must read this file with read_file before editing it.`，避免模型凭记忆编造 `old`

### GET /v1/egress

查询沙箱当前能访问哪些网站。可以做成模型的工具（见 `examples/maxkb_tools.py` 的 `list_allowed_sites`），让模型写访问外网的代码之前先确认，也可以由业务后端查询后写进提示词。

```json
{"code": 0, "message": "ok", "data": {
  "mode": "proxy",
  "allowlist": ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org"],
  "approvable": [],
  "ports": [80, 443],
  "presets": []
}}
```

| 字段 | 说明 |
|---|---|
| `mode` | `proxy`：只能访问白名单；`none`：完全断网；`unrestricted`：`SANDBOX_NETWORK` 是其他 Docker 网络，不做限制。不是 `proxy` 时 `allowlist` 和 `ports` 都是空的 |
| `allowlist` | `SANDBOX_EGRESS_ALLOWLIST`，写法见「网络与白名单」 |
| `ports` | `SANDBOX_EGRESS_PORTS`，从小到大排序 |
| `approvable` | `SANDBOX_EGRESS_APPROVABLE`（统一小写，CIDR 规范化），用户可以自己批准开通的范围；`[]` 表示只能由管理员放行，`["*"]` 表示任何网站都可以批准 |
| `presets` | 预设的一组域名，还没有实现，目前是空数组 |

`SANDBOX_EGRESS_PRIVATE_CIDRS`（放行的内网地址段）属于内部网络信息，不返回。不管白名单怎么写，内网地址都不能访问（除了这个配置里放行的）。

### 网络授权（scope egress）

配置了 `SANDBOX_EGRESS_APPROVABLE` 时，除了全局白名单，每个 scope 还可以访问用户批准过的网站，只能批准这个范围内的地址。授权由业务后端在用户同意后调用，**不要做成模型的工具**，否则模型可以自己批准自己。

| 方法 | 路径 | 说明 |
|---|---|---|
| `PUT` | `/v1/scopes/{scope}/egress` | 一次授权多个：`{"domains": ["api.example.com", "203.0.113.0/24"], "ttl_seconds": 3600}`（`ttl_seconds` 可省略）；全部通过才写入，有一项不行就都不写，`data.domain` 是出错的那一项；返回 `{"grants": [...]}` |
| `PUT` | `/v1/scopes/{scope}/egress/{domain}` | 授权一个，请求体可以为空或 `{"ttl_seconds": 3600}`；重复调用刷新有效期 |
| `GET` | `/v1/scopes/{scope}/egress` | 这个 scope 实际能访问的：全局白名单 + 授权 |
| `DELETE` | `/v1/scopes/{scope}/egress/{domain}` | 撤销，之后新建的连接被拒绝，已建立的连接不断开 |

```bash
curl -X PUT http://127.0.0.1:8090/v1/scopes/u1/egress -H "X-API-Key: $KEY" -d '{"domains":["api.example.com","cdn.example.com"]}'
# {"code":0,"message":"ok","data":{"grants":[{"domain":"api.example.com","created_at":"...","expires_at":"..."},{"domain":"cdn.example.com",...}]}}
curl -X PUT http://127.0.0.1:8090/v1/scopes/u1/egress/api.example.com -H "X-API-Key: $KEY"
# {"code":0,"message":"ok","data":{"domain":"api.example.com","created_at":"...","expires_at":"..."}}
curl http://127.0.0.1:8090/v1/scopes/u1/egress -H "X-API-Key: $KEY"
# {"code":0,"message":"ok","data":{"mode":"proxy","allowlist":["pypi.org"],"grants":[{"domain":"api.example.com",...}],"approvable":["*"],"ports":[80,443]}}
```

- `domain` 的写法和白名单一样：`api.example.com` 精确匹配，`*.example.com` 匹配所有子域名（不含 `example.com` 本身），`*` 表示所有网站，也可以是 IP 或网段（`203.0.113.0/24`，放在路径里时写成 `203.0.113.0%2F24`）。大小写和末尾的点会被统一掉
- `domain` 必须完全落在 `SANDBOX_EGRESS_APPROVABLE` 里，否则返回 `50106`：

  | `SANDBOX_EGRESS_APPROVABLE` | 可以授权 | 不能授权 |
  |---|---|---|
  | `*` | 任何写法，包括 `*` | |
  | `github.com,*.github.com` | `github.com`、`api.github.com`、`*.github.com`、`*.api.github.com` | `*.com`、`*`、`example.com` |
  | `*.github.com` | `api.github.com`、`*.github.com` | `github.com`（`*.` 不含主域名本身） |
  | `203.0.113.0/24` | `203.0.113.5`、`203.0.113.128/25` | `203.0.114.5`、`203.0.112.0/23`、域名 |

- 有效期：默认 `SANDBOX_EGRESS_GRANT_TTL`（30 天），授权 `*` 时默认最多 1 天；`ttl_seconds` 超过 `SANDBOX_EGRESS_GRANT_MAX_TTL` 时按上限处理。过期的授权不返回、不生效
- 授权对这个 scope 的所有对话生效，修改后下一个请求立即生效，不需要重建容器
- 不管怎么授权，内网地址和 `SANDBOX_EGRESS_PORTS` 以外的端口依然被拒绝
- 每个 scope 最多 100 条；保存在 `<SANDBOX_DATA_ROOT>/<scope>/config/egress.json`，`DELETE /v1/scopes/{scope}?purge=true` 会一并删除
- 缩小或清空 `SANDBOX_EGRESS_APPROVABLE` 后，超出新范围的授权不再生效（数据保留，范围恢复后重新生效）
- 代理按请求的来源 IP 判断属于哪个 scope 的容器

典型流程（判断由业务后端完成，不经过模型）：

```
run_command → data.needs_user_action 里有 approvable=true 的项
  → 问用户是否允许访问 host
     ├─ 允许 → PUT /v1/scopes/{scope}/egress {"domains": [所有 host]} → 重新执行 → 结果给模型
     └─ 拒绝 → 原结果 + 用户拒绝的说明给模型
```

### GET /healthz

健康检查，不需要 key，返回 `{"code": 0, "message": "ok", "data": {"status": "ok"}}`。

## 调用示例

上传视频 → 用 ffmpeg 处理 → 下载结果：

```bash
curl -s -X PUT "localhost:8090/v1/files/u1/input.mp4?session=chatA" -H "X-API-Key: $SANDBOX_API_KEY" --data-binary @input.mp4
curl -s localhost:8090/v1/exec -H "X-API-Key: $SANDBOX_API_KEY" -d '{
  "scope": "u1",
  "session": "chatA",
  "language": "bash",
  "code": "ffmpeg -y -i input.mp4 -vf scale=640:-2 output.mp4 2>&1 | tail -n 5"
}'
curl -s "localhost:8090/v1/files/u1/output.mp4?session=chatA" -H "X-API-Key: $SANDBOX_API_KEY" -o output.mp4
```

在 MaxKB 后端（Python）中调用：

```python
from urllib.parse import quote

import requests

def run_in_sandbox(scope: str, session: str | None, language: str, code: str, timeout: int = 60) -> dict:
    resp = requests.post(
        "http://127.0.0.1:8090/v1/exec",
        headers={"X-API-Key": SANDBOX_API_KEY},
        json={"scope": scope, "session": session or "", "language": language, "code": code, "timeout": timeout},
        timeout=timeout + 30,
    )
    resp.raise_for_status()  # 只有网络层的问题才会不是 200
    body = resp.json()
    if body["code"] != 0:
        raise RuntimeError(f"sandbox error {body['code']}: {body['message']}")
    return body["data"]


def upload_to_sandbox(scope: str, session: str | None, path: str, fileobj) -> dict:
    resp = requests.put(
        f"http://127.0.0.1:8090/v1/files/{scope}/{quote(path)}",
        params={"session": session} if session else None,
        headers={"X-API-Key": SANDBOX_API_KEY},
        data=fileobj,  # 文件对象会被流式发送，不会整个读进内存
    )
    resp.raise_for_status()
    body = resp.json()
    if body["code"] != 0:
        raise RuntimeError(f"sandbox error {body['code']}: {body['message']}")
    return body["data"]


def download_from_sandbox(scope: str, session: str | None, path: str, dest: str) -> None:
    with requests.get(
        f"http://127.0.0.1:8090/v1/files/{scope}/{quote(path)}",
        params={"session": session} if session else None,
        headers={"X-API-Key": SANDBOX_API_KEY},
        stream=True,
    ) as resp:
        resp.raise_for_status()
        # 出错时也是 200，返回 JSON；只有成功下载才带 attachment
        if "attachment" not in resp.headers.get("Content-Disposition", ""):
            body = resp.json()
            raise RuntimeError(f"sandbox error {body['code']}: {body['message']}")
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                f.write(chunk)
```

## 配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `SANDBOX_API_KEY` | 必填 | 至少 16 位 |
| `SANDBOX_LISTEN` | `:8090` | 监听地址 |
| `SANDBOX_IMAGE` | `agent-sandbox-runtime:latest` | 运行时镜像 |
| `SANDBOX_DATA_ROOT` | `/opt` | 数据根目录：`<root>/<scope>/workspace` 和 `<root>/<scope>/sessions/<session>` |
| `SANDBOX_MOUNT_TARGET` | `/opt/workspace` | 当前对话目录在容器内的挂载点 |
| `SANDBOX_USER_MOUNT_TARGET` | `/opt/user` | scope 长期空间在容器内的挂载点 |
| `SANDBOX_RUNTIME` | 空(runc) | 设为 `runsc` 使用 gVisor |
| `SANDBOX_NETWORK` | `none`（compose 中为 `proxy`） | 见下方「网络与白名单」 |
| `SANDBOX_MEMORY_MB` | `1024` | 每个容器的内存上限 |
| `SANDBOX_CPUS` | `1.0` | 每个容器的 CPU 上限。离线配音、视频渲染、浏览器截图都吃 CPU：1 核时 3 分钟的配音要合成 5 分钟左右，建议 2～4 核 |
| `SANDBOX_PIDS_LIMIT` | `256` | 每个容器的进程数上限 |
| `SANDBOX_TMP_MB` | `512` | `/tmp` 的 tmpfs 大小（计入内存） |
| `SANDBOX_UID` / `SANDBOX_GID` | `1000` | 容器内运行用户，工作区会被 chown 给它 |
| `SANDBOX_IDLE_TTL` | `10m` | 空闲回收时间 |
| `SANDBOX_MAX_SESSIONS` | `100` | 同时存在的容器上限（每个 scope + session 一个） |
| `SANDBOX_DEFAULT_TIMEOUT` | `60` | 默认执行超时（秒） |
| `SANDBOX_MAX_TIMEOUT` | `600` | 最大执行超时（秒），视频处理可以适当调大 |
| `SANDBOX_MAX_OUTPUT_KB` | `1024` | stdout / stderr 各自最多返回多少 KB |
| `SANDBOX_MAX_UPLOAD_MB` | `2048` | 单个上传文件的大小上限 |
| `SANDBOX_JOURNAL_MAX_KB` | `5120` | 命令日志 `journal.jsonl` 的大小上限，超过时只保留后一半；`0` 表示不记录，见[命令日志](#命令日志) |
| `SANDBOX_EGRESS_ALLOWLIST` | `pypi.org,files.pythonhosted.org,registry.npmjs.org` | proxy 模式下允许访问的域名，逗号分隔 |
| `SANDBOX_EGRESS_PORTS` | `80,443` | proxy 模式下允许访问的端口 |
| `SANDBOX_EGRESS_PRIVATE_CIDRS` | 空 | 额外允许访问的内网地址段，如内部镜像源 `10.1.2.3/32` |
| `SANDBOX_EGRESS_APPROVABLE` | 空 | 用户可以自己批准开通的范围，逗号分隔：`*`（任何网站）、`example.com`、`*.example.com`、IP（`203.0.113.10`）、CIDR（`203.0.113.0/24`）；为空时不能批准（见「网络授权」）。IP 和 CIDR 只匹配直接用 IP 访问的请求，不匹配域名解析出的 IP。格式不对时服务启动失败 |
| `SANDBOX_EGRESS_GRANT_TTL` | `720h` | 网络授权的默认有效期 |
| `SANDBOX_EGRESS_GRANT_MAX_TTL` | `720h` | 网络授权有效期上限 |
| `SANDBOX_TCP_FORWARDS` | 空（compose 中为 `8888=searxng:8080`） | proxy 模式下的 TCP 转发，用于数据库等非 HTTP 协议，格式 `监听端口=目标主机:端口`，多条用逗号分隔，见下方「连接数据库」。compose 默认转发到网页搜索服务，自己配置时要把 `8888=searxng:8080` 一起写上，见「网页搜索」 |
| `SANDBOX_PIP_INDEX_URL` | 空 | 注入容器的 `PIP_INDEX_URL` |
| `SANDBOX_NPM_REGISTRY` | 空 | 注入容器的 npm registry |
| `SANDBOX_SECRET_KEY` | 空 | 加密 secret 环境变量的密钥，32 字节 base64（`openssl rand -base64 32`）。不配置时不能保存 secret；丢失或更换后已保存的 secret 无法解密，需要重新填写 |
| `SANDBOX_PROXY_NETWORK` | `agent-sandbox-egress` | 沙箱接入的 internal 网络（compose 自动创建） |

## 网络与白名单

| `SANDBOX_NETWORK` | 效果 |
|---|---|
| `none` | 完全断网 |
| `proxy` | 沙箱只接入一个 internal 网络（没有出网路由），唯一出口是服务内置的白名单代理 |
| 其他值 | 作为 Docker 网络名直接使用，比如 `bridge` 不做任何限制，**不建议** |

`proxy` 模式下：

- 容器里已经设置好 `HTTP_PROXY` / `HTTPS_PROXY`，`pip`、`npm`、`curl`、`requests` 等会自动走代理
- 只放行 `SANDBOX_EGRESS_ALLOWLIST` 里的域名和 `SANDBOX_EGRESS_PORTS` 里的端口，其他请求返回 403，错误码和原因见「统一响应和错误码」的 5xxxx，例如 `sandbox egress denied [50001]: host xxx is not in allowlist`；`exec` 的返回里会列出被拦截的地址（`needs_user_action`）
- 配置了 `SANDBOX_EGRESS_APPROVABLE` 时，用户批准过的网站（见「网络授权」）也可以访问
- 白名单写法：`pypi.org` 精确匹配；`*.example.com` 匹配所有子域名（不含 `example.com` 本身）；单独一个 `*` 放行所有域名
- 即使配置了 `*`，内网地址、云厂商元数据地址和 `SANDBOX_EGRESS_PORTS` 以外的端口依然被拒绝，`*` 的含义是「整个公网」
- 即使白名单域名解析到内网地址，也会被拒绝（防 DNS rebinding），云厂商元数据地址 `169.254.169.254` 同样被拒绝。确实要访问内部镜像源时，把它的地址段加到 `SANDBOX_EGRESS_PRIVATE_CIDRS`
- 沙箱不能调用沙箱服务自己的管理接口
- 需要 `docker compose` 启动服务（服务要同时接入 internal 网络和外网）

修改白名单后重启服务生效：`docker compose up -d`。 当前生效的白名单可以通过 `GET /v1/egress` 查询。

使用国内镜像源的例子（`.env`）：

```bash
SANDBOX_EGRESS_ALLOWLIST=mirrors.aliyun.com,registry.npmmirror.com
SANDBOX_PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
SANDBOX_NPM_REGISTRY=https://registry.npmmirror.com
```

白名单里的域名仍然 403 时，看服务日志里的 `egress denied`：

```bash
docker compose logs sandbox-server | grep "egress denied"
```

如果原因是 `host xxx resolves to 198.18.x.x, a private or reserved address`（错误码 50003），说明宿主机开着 Clash / Surge 等 fake-ip 模式的代理，域名被解析到了 `198.18.0.0/15`。本地开发时可以在 `.env` 里加 `SANDBOX_EGRESS_PRIVATE_CIDRS=198.18.0.0/15` 放行，服务器上不要这样配置。

### 连接数据库（TCP 转发）

PostgreSQL、MySQL、Redis 等数据库用的是自己的 TCP 协议，不走 HTTP 代理，所以白名单对它们不起作用。需要让沙箱访问某个数据库时，在 `.env` 里显式配置转发：

```bash
# 沙箱连 sandbox-egress-proxy:5432 会被转发到 192.168.11.153:5432
SANDBOX_TCP_FORWARDS=5432=192.168.11.153:5432,3306=10.0.0.8:3306
```

执行 `docker compose up -d` 生效后，沙箱里用代理主机名加监听端口连接：

```python
import psycopg
conn = psycopg.connect(host="sandbox-egress-proxy", port=5432, dbname="mydb", user="readonly", password="...")
```

```bash
psql -h sandbox-egress-proxy -p 5432 -U readonly mydb
```

- 只转发到配置里写明的目标，沙箱不能自己指定地址，所以不受白名单和内网地址限制
- 只接受来自沙箱网络的连接，同一个 compose 里的其他容器连不上
- 沙箱里的环境变量 `SANDBOX_TCP_FORWARDS` 会列出可用的转发，如 `sandbox-egress-proxy:5432->192.168.11.153:5432`
- 每次连接都会记录到服务日志（`tcp forward`）
- 数据库账号密码需要交给沙箱里的程序，AI 能看到，请使用只读账号并只授权需要的库表

### 网页搜索（SearXNG）

内置技能 web-research 的 `websearch` 命令不用任何搜索 API 的 key，而是调用和沙箱服务部署在一起的 [SearXNG](https://github.com/searxng/searxng)（AGPL-3.0，单独的容器，没有改它的代码）。SearXNG 汇总 bing、百度、搜狗、360、Google、DuckDuckGo 等搜索引擎的结果：

- `docker-compose.yml` 里的 `searxng` 服务，配置在 [searxng/settings.yml](searxng/settings.yml)：启用哪些搜索引擎、每个引擎等多久。改完 `docker compose up -d searxng`
- 不暴露端口，也不接入沙箱网络。沙箱通过 TCP 转发访问它：`SANDBOX_TCP_FORWARDS` 默认带 `8888=searxng:8080`，沙箱里就是 `http://sandbox-egress-proxy:8888`，`websearch` 从环境变量 `SANDBOX_TCP_FORWARDS` 里自动找到这个地址（也可以用 scope env 设 `SEARXNG_URL` 指向别的 SearXNG）
- SearXNG 自己直接出网去请求搜索引擎，**不受沙箱白名单限制**；沙箱只能拿到搜索结果（标题、网址、摘要）
- 搜到的网页要用 `webfetch` 打开，这一步走沙箱的白名单代理：网站不在白名单里会被拦下，`webfetch` 会报出原因，`exec` 的 `needs_user_action` 里也有。要让模型能读搜到的任意网页，需要放开白名单（`SANDBOX_EGRESS_ALLOWLIST=*`），或者用 `SANDBOX_EGRESS_APPROVABLE` 让用户逐个批准。注意 `webfetch` 用浏览器打开网页，网页附带的统计、广告脚本（常在别的域名上）被拦时也会进 `needs_user_action`，即使正文已经读到；白名单收得很紧时，业务后端不要把这些域名都弹给用户批准
- 国内服务器上 Google、DuckDuckGo 等多半连不上，SearXNG 会在超时（`request_timeout`，默认 4 秒）后跳过它们，结果来自 bing、百度、搜狗、360；确定连不上的可以从 `settings.yml` 的 `keep_only` 里删掉，搜索会快一些
- 搜索引擎会限流：短时间内搜太多次，某个引擎可能暂时没有结果（SearXNG 会暂停它一段时间），其他引擎不受影响
- 生产环境由 `install.sh` 安装：`.env` 里 `COMPOSE_PROFILES=search` 时启动（默认打开），配置在 `/opt/agent-sandbox/searxng/settings.yml`。SearXNG 镜像不在本机时（Docker Hub 拉不下来）跳过它，沙箱服务照常启动。Docker Hub 拉取慢时用离线包（里面带了 SearXNG 镜像），或者在 `.env` 里设 `SEARXNG_IMAGE` 换成镜像站地址。服务器完全不能上网时 SearXNG 搜不到结果，可以把 `COMPOSE_PROFILES` 改成空

`pip install` 会自动装到用户长期空间的 `/opt/user/.local`（根文件系统只读），这个 scope 下所有对话都能用。镜像里已预装常用的包，见 [runtime/requirements.txt](runtime/requirements.txt)。

### 文档提取

内置技能 doc-ingest 全部在沙箱里完成提取，**不需要另外启动服务、不需要 GPU、不联网**，文档不出沙箱：

- Word、Excel、PPT、HTML、EPUB 和有文字层的 PDF 直接读文件里的文字；`.doc`、`.ppt`、`.xls` 等老格式先用 LibreOffice 转换
- 扫描件、图片，以及插在文档里的图片，用 [RapidOCR](https://github.com/RapidAI/RapidOCR)（PaddleOCR 的 PP-OCRv6 模型转成 ONNX，都是 Apache 2.0）识别，模型装在镜像里，约 30MB
- 分栏、标题、表格、页眉页脚由技能自己的脚本按坐标判断。双栏、有框线的表格（含合并单元格）、三线表可以还原；没有框线又对不齐的表格、手写、印章遮挡的字不可靠
- 默认的 1 核、1GB 够用：扫描件每页约 3～10 秒（看字数），内存峰值约 0.8GB；有文字层的 PDF 每页不到 1 秒（Apple M4 上的 Docker，x86 服务器会慢一些）。`SANDBOX_CPUS` 调大会更快，最多用 4 核
- 逐页保存进度，几百页的扫描件可以分几次跑完
- RapidOCR 会给出每行字的把握度，把握低的分段标成「需核对」，不会自动改字

### 用户命令

`/opt/user/bin`（宿主机上是 `<root>/<scope>/workspace/bin`）放这个 scope 自己的命令，所有对话共用，已加入 PATH：

- 创建容器时自动建好这个目录
- 业务方可以通过文件接口把工具传进去：`PUT /v1/files/{scope}/bin/<命令名>`（不带 session）。`bin/` 下的文件上传或用 `PATCH` 编辑后自动加上可执行位
- 模型可以把自己沉淀的技能做成命令放进来（一个转发到 `/opt/user/skills/<名>/` 的小脚本），见 [docs/agent-prompt.md](docs/agent-prompt.md)
- 二进制要是 linux 版、架构和宿主机一致，最好静态链接：运行时镜像是 Debian bookworm，不提供额外的动态库目录
- `/opt/user/bin`、`/opt/user/.local/bin`、`/opt/workspace/node_modules/.bin` 都排在 PATH **末尾**：只能新增命令，和系统命令（`python3`、`ls` 等）同名时运行的仍是系统命令。这些目录对沙箱可写，排在前面的话，一个对话写进去的同名文件会劫持这个用户以后的所有对话

### 内置技能

运行时镜像自带一组通用技能，源码在 [runtime/skills/](runtime/skills/)，打包进镜像的 `/opt/skills/<技能名>/`。格式和模型沉淀的用户技能（`/opt/user/skills/`）相同：`SKILL.md` 写什么时候用、怎么用，旁边放脚本。

目前的技能改编自 Anthropic 官方的技能仓库（[anthropics/skills](https://github.com/anthropics/skills)，commit `c82f95b`，Apache License 2.0）、Anthropic 官方的 [knowledge-work-plugins](https://github.com/anthropics/knowledge-work-plugins)（data、finance 插件，commit `f25a35d`，Apache License 2.0）和社区仓库 [dvy1987/agent-loom](https://github.com/dvy1987/agent-loom)（svg-creation，MIT）、[Yusuke710/manim-skill](https://github.com/Yusuke710/manim-skill)（manim-skill，MIT）；story-video 是我们自己写的，渲染器用 [liustack/flipbook](https://github.com/liustack/flipbook)（MIT）；promo-video 是我们自己写的，渲染器用 [HyperFrames](https://github.com/heygen-com/hyperframes)（Apache-2.0）和 [GSAP](https://gsap.com)（免费可商用的 Standard "no charge" license）；web-research 是我们自己写的，网页抓取用 [crawl4ai](https://github.com/unclecode/crawl4ai)（Apache-2.0），搜索用 [SearXNG](https://github.com/searxng/searxng)（AGPL-3.0，独立容器）。来源和改动见 [runtime/skills/README.md](runtime/skills/README.md)：

| 技能 | 做什么 | 主要依赖 |
|---|---|---|
| [docx](runtime/skills/docx/SKILL.md) | 生成和修改 Word：报告、方案、公文，修订、批注、接受修订、校验 | npm `docx`、LibreOffice |
| [xlsx](runtime/skills/xlsx/SKILL.md) | 生成和修改 Excel：公式、格式、财务模型，用 LibreOffice 重算公式并报告错误 | openpyxl、pandas、markitdown、LibreOffice |
| [pptx](runtime/skills/pptx/SKILL.md) | 生成和修改 PPT：主题、版式、图标、图表，套模板、增删幻灯片、缩略图 | npm `pptxgenjs`、`react-icons`、`sharp`、python-pptx |
| [pdf](runtime/skills/pdf/SKILL.md) | 读取、合并、拆分、加密 PDF，reportlab 生成中文 PDF，填写表单，OCR | pypdf、pdfplumber、reportlab、qpdf、pdf-lib |
| [doc-ingest](runtime/skills/doc-ingest/SKILL.md) | 文档入库：把 PDF、扫描件、图片、Word、PPT、Excel 提取成 Markdown，按标题切成知识库分段，逐字检查有没有漏；正文不进模型上下文，省 token | 不需要另外的服务，见「文档提取」 |
| [slack-gif-creator](runtime/skills/slack-gif-creator/SKILL.md) | 做 GIF 动图、表情包：缓动动画、渐变背景、颜色和大小优化、校验 | pillow、imageio、numpy |
| [canvas-design](runtime/skills/canvas-design/SKILL.md) | 海报、封面、艺术画等静态设计，先写设计理念再用代码绘制，输出 PNG / PDF；自带 30 多款开源西文字体 | pillow、reportlab、matplotlib |
| [theme-factory](runtime/skills/theme-factory/SKILL.md) | 10 套配色和字体主题，套到 PPT、Word、网页上，也能按描述生成新主题 | 无（纯文档） |
| [manim-skill](runtime/skills/manim-skill/SKILL.md) | 用 Manim 做教学讲解视频：LaTeX 公式和逐步推导动画、函数图像、中文文字和字幕（字幕轨或烧进画面），离线中文配音（100 个音色），输出 MP4 | manim、LaTeX、ffmpeg、sherpa-onnx + Kokoro 模型 |
| [story-video](runtime/skills/story-video/SKILL.md) | 做讲故事的配音动画短片：童话、寓言、绘本、儿童故事。剪纸加铅笔手绘的纸面风格，卡通动物纸偶会走路、说话、换表情，翻页书转场，多角色离线中文配音，顶部字幕和音效，输出 MP4；自带完整示例《三只小猪》 | flipbook（Chromium 逐帧渲染）、ffmpeg、sherpa-onnx + Kokoro 模型 |
| [promo-video](runtime/skills/promo-video/SKILL.md) | 做科技感产品宣传片、发布会动效视频：深空背景、体积光、霓虹粒子和数据光带，WebGL 着色器实时光线追踪的能量球和门户光环，玻璃拟态截图面板、节点工作流，光流转场，立体字标收尾；120 BPM 合成配乐和逐镜头音效，剪辑点踩拍；`review` 出每场的联系表并检查闪烁、响度、结尾黑场，输出 MP4；自带 40 秒发布片模板 | HyperFrames + GSAP（Chromium 逐帧渲染，WebGL 软件渲染）、ffmpeg、numpy / scipy |
| [analyze](runtime/skills/analyze/SKILL.md) | 回答数据问题：查指标、找变化原因、对比分组、写完整的分析报告 | pandas、DuckDB |
| [explore-data](runtime/skills/explore-data/SKILL.md) | 拿到新表格先摸清结构、空值、分布、重复和异常值，判断数据质量 | pandas、DuckDB |
| [statistical-analysis](runtime/skills/statistical-analysis/SKILL.md) | 描述统计、趋势、异常检测、相关性、假设检验（如 A/B 测试） | scipy、pandas |
| [data-visualization](runtime/skills/data-visualization/SKILL.md) | 画出版质量的图表：选图表类型、配色、中文字体；plotly 交互图存成离线 HTML | matplotlib、seaborn、plotly |
| [build-dashboard](runtime/skills/build-dashboard/SKILL.md) | 做仪表盘、数据大屏、看板：KPI 卡片、多图表、筛选器、明细表，单个 HTML 断网可打开，`webshot` 截图检查 | Chart.js（内嵌）、Chromium |
| [validate-data](runtime/skills/validate-data/SKILL.md) | 分析结果交付前核查口径、计算、样本偏差和结论 | 无（纯文档） |
| [financial-statements](runtime/skills/financial-statements/SKILL.md) | 编制利润表、资产负债表、现金流量表，同比环比、预算与实际差异、勾稽校验 | pandas、xlsx 技能 |
| [variance-analysis](runtime/skills/variance-analysis/SKILL.md) | 差异分析：量价、结构拆解，重要性判断，瀑布图和差异说明 | pandas、matplotlib |
| [web-research](runtime/skills/web-research/SKILL.md) | 联网搜索和读网页：`websearch` 用自建的 SearXNG 搜索（不需要 API key），`webfetch` 打开网页（能读动态加载的页面），去掉导航和广告，正文转成 Markdown | SearXNG（compose 里的服务）、crawl4ai、Chromium |
| [svg-creation](runtime/skills/svg-creation/SKILL.md) | 用代码画 SVG 图标、插画、示意图和 SVG 动画；`svgkit.py` 检查安全性并渲染成 PNG 预览，逐帧 SVG 合成 GIF | rsvg-convert（librsvg2-bin）、defusedxml、pillow |

- 模型用 `ctx skills --search "<几个关键词>"` 搜索内置技能和用户技能（`/opt/user/skills`），`ctx skills` 列出全部，见 [docs/ctx.md](docs/ctx.md#技能skills)。提示词要求它处理文件、生成文档、多步任务前先搜一次
- `/opt/skills` 在只读的根文件系统里，模型改不了也删不掉。要定制时复制到 `/opt/user/skills/` 再改
- 有 `run.sh` 的技能会装成同名命令（`/usr/local/bin/<技能名>`，链接到 `run.sh`），排在 PATH 前面，`/opt/user/bin` 里的同名文件覆盖不了；和已有命令重名时镜像构建失败
- 有 `test.sh` 的技能，构建镜像时用沙箱用户跑一遍，失败则构建失败。本地调试单个技能可以不重新构建镜像（镜像里要已经有它的依赖）：
  `docker run --rm -v "$PWD/runtime/skills/xlsx:/opt/skills/xlsx:ro" agent-sandbox-runtime:latest sh /opt/skills/xlsx/test.sh`
- 新增技能：在 `runtime/skills/` 下建目录，放 `SKILL.md`（frontmatter 里写 `name` 和 `description`，`name` 和目录名一致；搜索主要靠 description，用户可能的说法都写进去，用中文写；常要配合其他技能时写 `related: 技能a, 技能b`，并在正文里写清什么时候用、产出怎么接进来，见 pptx、docx 的"要配合的其他技能"）、脚本、可选的 `run.sh` 和 `test.sh`。SKILL.md 里的脚本路径写 `/opt/skills/<技能名>/…` 的绝对路径。依赖要预装在镜像里（`requirements.txt`、Dockerfile 里的 npm 包），模型不能安装。构建时 `ctx skills --check` 检查 SKILL.md 的格式，不合格则构建失败
- 构建时可以用 `--build-arg NPM_REGISTRY=https://registry.npmmirror.com` 指定 npm 镜像源，和 `APT_MIRROR`、`PIP_INDEX_URL` 一样
- 配音模型（约 430MB）构建时从 Hugging Face 下载，固定版本，按 `runtime/models/kokoro-multi-lang-v1_1.sha256` 逐个文件校验。访问 Hugging Face 慢时，用 `--build-arg KOKORO_BASE_URL=<地址>` 换成目录结构相同的镜像站或本地 HTTP 服务，校验照样进行
- story-video 的渲染器 flipbook（npm `@liustack/flipbook` 0.9.0）装在 `/opt/flipbook`，和 webshot 共用 `/opt/ms-playwright` 里的 Chromium（用 npm overrides 把它依赖的 playwright-core 换成和 Python Playwright 同一版本，不再另下一份约 280MB 的浏览器）。它只允许用三套中文字体（思源宋体、霞鹜文楷、缝合像素体，OFL，约 51MB），构建时由 flipbook 从 GitHub 下载并按 sha256 校验；访问 GitHub 慢时用 `--build-arg FLIPBOOK_FONT_BASE_URL=<地址>` 指向存有这三个字体文件（`NotoSerifSC-wght.ttf`、`LXGWWenKai-Regular.ttf`、`fusion-pixel-12px-proportional-zh_hans.otf.woff2`）的目录。构建时对 `runtime/flipbook/smoke/` 里的小作品跑一次 `flipbook check`
- story-video 渲染 1080p 时每页要约 1.5GB 内存：`SANDBOX_MEMORY_MB` 不到 2048 时 `story-video render` 自动改成 1280x720 渲染（约 0.9GB）。1 核时 1 分钟的片子约要 5 分钟渲染，2 核以上快一倍左右

## 安全说明

- 容器配置：只读根文件系统、`cap-drop ALL`、`no-new-privileges`、非 root 运行、断网或只能通过白名单代理出网、限制内存 / CPU / 进程数
- 执行命令外层包了 `timeout -s KILL`，超时会杀掉整个进程组；如果仍然卡住，服务会直接销毁并重建容器
- 服务本身挂载了 docker.sock，相当于拥有宿主机 root 权限：只监听内网，key 不要泄露
- proxy 模式下所有沙箱容器在同一个 internal 网络里，彼此之间网络可达（但都只是普通用户进程，没有对外服务）
- 执行不可信代码时强烈建议使用 gVisor（`SANDBOX_RUNTIME=runsc`）
- **磁盘配额没有限制**：bind mount 不受 Docker 存储限制，需要的话在宿主机上用 XFS project quota 或者给 `/opt` 单独分区
- 建议把 `SANDBOX_DATA_ROOT` 设为专用目录（比如 `/opt/sandbox`），不要和 `/opt` 下其他软件混在一起
- macOS 上的 Docker Desktop 需要在 File Sharing 里共享 `SANDBOX_DATA_ROOT`
