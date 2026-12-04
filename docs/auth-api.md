# 授权与配置接口（设计稿）

**实现状态**：已实现 scope env（第 5 节）、保留变量名（3.4）、环境变量的注入和覆盖（3.3）、输出脱敏的简单替换（3.5）、统一响应和错误码；`GET /v1/egress`、网络授权 `PUT/GET/DELETE /v1/scopes/{scope}/egress/{domain}`（第 6 节；预设还没有实现）已实现；`needs_user_action` 已实现 `egress` 类型（白名单代理拦截时按容器 IP 记录，exec 返回时汇总，每项带 `code`、`message` 和 `approvable`）。`sandbox-env require/reject`、其他类型的 `needs_user_action` 以及其他各节还没有实现。

这份文档描述沙箱里"访问外部资源"相关的接口：网络授权、环境变量、Git 凭据、SSH 远程机器。

## 1. 设计原则

1. **配置和授权都不经过 AI**：AI 只能从 exec 结果里看到"需要用户操作"（`needs_user_action`），由业务后端弹窗，用户同意或填写后，后端带 scope 调接口写入。AI 不能调用这些接口。
2. **敏感信息尽量不进沙箱**：凭据、secret、SSH 私钥加密存储在服务端；SSH 私钥只通过 ssh-agent 提供签名能力，沙箱拿不到。（Git token 和 secret 类环境变量例外，见各节"已知风险"。）
3. **全局白名单不变，scope 授权是叠加的**：`SANDBOX_EGRESS_ALLOWLIST` 照常对所有人生效，scope 授权只额外放行这个用户同意过的目标。
4. **默认关闭、有有效期、有审计**。

## 2. 通用约定

- 所有 `/v1/*` 接口需要 `X-API-Key: <key>` 或 `Authorization: Bearer <key>`（和现有接口一样）。
- `scope`、`session`、SSH 主机名只允许 `[A-Za-z0-9_-]`，最长 64。
- 时间统一用 RFC3339，例如 `2026-12-31T00:00:00Z`。
- 有效期用 `ttl_seconds`：不传或 0 用默认值，超过上限按上限处理。
- 统一响应（已实现）：HTTP 状态码永远是 200，返回 `{"code": 0, "message": "ok", "data": {...}}`，`code` 非 0 表示出错，错误码表见 README「统一响应和错误码」。下载文件成功时直接返回文件内容是唯一的例外。
- 本文后面的新接口还写的是 HTTP 状态码，表示错误的类别；实现时每个错误分配自己的 `code`，新模块用新的号段：

| 号段 | 模块 | 文中的状态码对应 |
|---|---|---|
| 1xxxx | 通用（已有） | 401 → `10001` |
| 2xxxx | 执行和沙箱（已有） | |
| 3xxxx | 文件（已有） | |
| 4xxxx | 环境变量（已有） | 503 → `40008` / `40009` |
| 5xxxx | 网络（50001–50005 已用于白名单代理的拦截，见 README） | 网络授权接口的 400 / 403 / 404 从 50101 起分配 |
| 6xxxx | Git 凭据 | 同上 |
| 7xxxx | SSH | 同上 |
| 8xxxx | 用户确认、审计 | 同上 |

  文中「403」指管理员不允许（如域名不在可批准范围、SSH 目标不在允许范围）；「503」指没有配置 `SANDBOX_SECRET_KEY`，需要加密存储的接口不可用。

- 现有的 `DELETE /v1/scopes/{scope}?purge=true` 会一并删除这个 scope 的所有授权、环境变量、凭据和 SSH 配置（都保存在 `<DataRoot>/<scope>/config/`，这个目录不挂进容器）。

## 3. 工作机制

### 3.1 识别连接属于哪个 scope

代理收到的连接里没有 scope 信息，只能看到来源 IP。Manager 维护一张 **容器 IP → (scope, session, 容器 ID)** 的表：

- 容器启动后、执行第一次 exec 之前写入；容器销毁或回收时先删除映射，再释放 IP（Docker 会复用 IP）。
- 服务重启时扫描现有沙箱容器重建。
- 查不到的来源 IP 只按全局白名单处理。

不让容器自己上报 scope：AI 可以伪造请求头，但容器 cap-drop ALL、没有 `NET_ADMIN` / `NET_RAW`，无法伪造来源 IP。HTTP 代理、TCP 转发、SSH 转发、容器内部接口都用这张表识别身份。

### 3.2 需要用户操作时的流程

```
AI 执行代码 → 访问被拦截（网络 / 凭据 / 环境变量 / SSH）
  → 代理或 helper 按容器记下一个事件
  → exec 返回时把这次执行期间的事件汇总为 needs_user_action
  → 业务后端弹窗 → 用户同意或填写 → 后端调用对应接口写入
  → 让 AI 重试
```

### 3.3 环境变量的四层

每次 exec 时由服务合并注入（不是在创建容器时，所以修改后下一次 exec 立即生效，也不会出现在 `docker inspect` 里）：

| 优先级（高 → 低） | 来源 | 说明 |
|---|---|---|
| 1 | 系统固定变量 | 服务自己设置，**任何人都不能设置或覆盖**，名单见 3.4 |
| 2 | exec 的 `env` | 业务后端单次传入，只对这一次执行有效；同名时覆盖 scope env |
| 3 | scope env | 用户配置、长期保存，系统每次 exec 自动注入（第 5 节） |
| 4 | 系统默认值 | 如管理员配置的 `PIP_INDEX_URL`、`NPM_CONFIG_REGISTRY`，镜像里的 `MPLCONFIGDIR` 等，可以被 2、3 覆盖 |

exec 的 `env` 里传空字符串表示把变量设为空值，不是删除。

### 3.4 保留的变量名

exec `env` 和 scope env 使用以下名字时返回 `40002`：

- `PATH`、`HOME`、`USER`、`LOGNAME`、`SHELL`、`PWD`、`HOSTNAME`
- `HTTP_PROXY`、`HTTPS_PROXY`、`NO_PROXY`、`ALL_PROXY`（不区分大小写）、`NODE_USE_ENV_PROXY`
- `PYTHONUSERBASE`
- `GIT_CONFIG_GLOBAL`、`GIT_CONFIG_SYSTEM`、`GIT_CONFIG_NOSYSTEM`、`GIT_ASKPASS`、`GIT_SSH`、`GIT_SSH_COMMAND`、`SSH_AUTH_SOCK`
- 前缀 `LD_`、`SANDBOX_`

`GIT_AUTHOR_NAME`、`GIT_AUTHOR_EMAIL` 这类不影响认证的变量可以正常设置。

### 3.5 输出脱敏

目的：防止 key 被**无意中**打印出来（`env`、报错信息、调试日志、读取 `.env` 文件），进入对话记录、模型上下文和日志。它挡不住有意外传（换编码输出、通过网络发出去），不是安全边界。

**第一版：简单替换**

- **替换哪些值**：这个 scope 里 `secret: true` 的环境变量值、Git 凭据的 token。长度小于 8 的值跳过，避免误伤正常输出。exec `env` 传入的值不处理，由后端自己负责。
- **怎么替换**：原文精确匹配，替换为 `***`，重叠或相邻的匹配合并成一个 `***`。不处理编码、拆分、部分匹配。多行的值（如 PEM 私钥）按行匹配，替换后行数不变，read_file 的行号和 diff 的行号仍然正确。
- **哪些出口**：exec 的 `stdout` / `stderr`、read_file 的 `content`、edit_file 的 `diff`、`needs_user_action` 里的 `message`。原始下载接口（不带 `view=text`）是二进制，不处理。
- **先替换再截断**：输出按上限截断前先替换；采集输出时多保留"最长 secret 的长度"，避免 key 正好卡在截断位置时漏出前半截。
- **edit_file 的 diff**：对修改前后的内容分别脱敏后再计算 diff，diff 截断时也不会漏出半截。
- **副作用**：read_file 返回的内容里 key 变成了 `***`，用它作为 edit_file 的 `old` 时匹配不到，edit 返回 `30014`。可以接受，AI 不应该编辑包含 key 的内容。

**以后**

- 匹配常见编码：base64（三种对齐位置）、hex、URL 编码，覆盖 HTTP Basic 认证头这类无意泄露。
- 占位符 + 代理注入：scope env 增加 `inject_hosts`（如 `["api.openai.com"]`），容器里只放占位符，请求发往指定域名时由代理把占位符换成真实值。沙箱里没有真实 key，可以防住有意外传。需要代理对这些域名做 TLS 拦截，和 Git token 的代理注入一起做。

## 4. 执行代码（现有接口，有改动）

### `POST /v1/exec`

**入参**：和现在一样（`scope`、`session`、`language`、`code`、`timeout`、`env`）。

改动：

- `env` 增加保留名检查（3.4），命中返回 `40002`。
- 系统按 3.3 自动注入 scope env，后端不需要也拿不到 secret 的值。

**出参**：

| 字段 | 说明 |
|---|---|
| `stdout`、`stderr`、`exit_code`、`timed_out`、`truncated`、`duration_ms` | 不变。输出里出现这个 scope 的 secret 环境变量或 Git token 原值时替换为 `***` |
| `needs_user_action` | **新增**，数组，这次执行期间因为缺少授权而被拦截的操作，同一项去重；没有时不返回这个字段 |

`needs_user_action` 的每一项：

| `type` | 其他字段 | 什么时候出现 | 后端应该做什么 |
|---|---|---|---|
| `egress` | `code`、`message`、`host`、`port`、`approvable` | 访问的域名不在全局白名单，也不在这个 scope 的授权里 | `approvable=true` 时弹窗，同意后调 `PUT /v1/scopes/{scope}/egress`（一次传所有 host）；`false` 表示管理员不允许批准，只提示，不弹窗 |
| `credential` | `host`、`reason` | git 需要凭据：`required` 没有配置，`rejected` 现有凭据被服务器拒绝 | 弹窗填写 token，调 `PUT /v1/scopes/{scope}/credentials/{host}` |
| `env` | `name`、`reason`、`message` | 代码执行了 `sandbox-env require/reject NAME`：`required` 缺少，`rejected` 值无效 | 弹窗填写，调 `PUT /v1/scopes/{scope}/env/{name}` |
| `ssh` | `host`、`reason` | 连接已配置的 SSH 主机，但没有有效授权（`approval_required`） | 弹窗确认，调 `PUT /v1/scopes/{scope}/ssh/hosts/{host}/grant` |

示例：

```json
{
  "stdout": "",
  "stderr": "fatal: could not read Username for 'https://github.com'",
  "exit_code": 128,
  "timed_out": false,
  "truncated": false,
  "duration_ms": 812,
  "needs_user_action": [
    {"type": "credential", "host": "github.com", "reason": "required"}
  ]
}
```

## 5. 环境变量（scope env）

用户配置、长期保存的环境变量，系统每次 exec 自动注入。`secret: true` 的加密存储、查询时只返回掩码、输出脱敏，用来放 API key、数据库密码等。

### `PUT /v1/scopes/{scope}/env/{name}`

新增或修改一个变量，下一次 exec 生效。

| 入参 | 说明 |
|---|---|
| `name`（路径） | 变量名，`^[A-Za-z_][A-Za-z0-9_]*$`，最长 128，不能是保留名（3.4） |
| `value` | 值，最长 64KB，不能包含 `\0` |
| `secret` | 是否敏感，默认 `false`。`true` 时需要配置 `SANDBOX_SECRET_KEY` |

| 出参 | 说明 |
|---|---|
| `name`、`secret`、`updated_at` | |
| `value` | 只在 `secret=false` 时返回 |
| `value_hint` | 只在 `secret=true` 时返回，掩码，如 `sk-…xyz` |

每个 scope 最多 100 个变量。

### `GET /v1/scopes/{scope}/env`

```json
{"env": [
  {"name": "PIP_INDEX_URL", "value": "https://mirrors.aliyun.com/pypi/simple", "secret": false, "updated_at": "..."},
  {"name": "OPENAI_API_KEY", "value_hint": "sk-…xyz", "secret": true, "updated_at": "..."}
]}
```

### `DELETE /v1/scopes/{scope}/env/{name}`

删除变量，下一次 exec 不再注入。

**已知风险**：环境变量注入后，AI 可以 `echo $OPENAI_API_KEY` 看到原值，输出脱敏（3.5）只能防直接打印（换成 base64 就绕过了）。只建议存放可以撤销、权限可控的 key；以后的占位符模式可以解决这个问题。

## 6. 网络授权（egress）

### `GET /v1/egress`（已实现）

系统的网络策略：所有 scope 都能访问的网站，以及用户最多能开通到哪些网站。可以做成模型的工具，让模型写访问外网的代码之前先确认。

```json
{"mode": "proxy", "allowlist": ["pypi.org"], "approvable": ["github.com", "*.github.com"], "ports": [80, 443],
 "presets": [{"name": "github", "domains": ["github.com", "api.github.com"]}]}
```

- `mode`：`proxy` 只能访问白名单，`none` 完全断网，`unrestricted` 不做限制
- `allowlist`：`SANDBOX_EGRESS_ALLOWLIST`；`approvable`：`SANDBOX_EGRESS_APPROVABLE`；`ports`：`SANDBOX_EGRESS_PORTS`；`presets` 同 `GET /v1/egress/presets`
- 不返回 `SANDBOX_EGRESS_PRIVATE_CIDRS`，那是内部网络信息
- `presets` 还没有实现，返回空数组

### `GET /v1/egress/presets`

列出管理员配置的预设，供弹窗显示"允许访问 GitHub"这样的选项。

```json
{"presets": [{"name": "github", "domains": ["github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com"]}]}
```

### `PUT /v1/scopes/{scope}/egress`（批量）

一次允许多个地址：`{"domains": ["api.example.com", "203.0.113.0/24"], "ttl_seconds": 3600}`，`ttl_seconds` 可省略。每一项的写法和校验同下面的单个接口；全部通过才写入，有一项不行就都不写，错误响应的 `data.domain` 是出错的那一项。重复的项只算一次，写入后总数超过 100 条时整批拒绝（`50103`）。出参：`{"grants": [{"domain", "created_at", "expires_at"}, ...]}`，顺序同请求。

### `PUT /v1/scopes/{scope}/egress/{domain}`

允许这个 scope 访问一个地址，重复调用刷新有效期。

| 入参 | 说明 |
|---|---|
| `domain`（路径） | 精确域名（`pypi.org`）、通配（`*.pythonhosted.org`）、`*`（所有网站）、IP 或网段（路径里写成 `203.0.113.0%2F24`），必须被 `SANDBOX_EGRESS_APPROVABLE` 完全包含，否则 `50106` |
| `ttl_seconds` | 默认 30 天（`domain` 为 `*` 时默认 1 天），上限 `SANDBOX_EGRESS_GRANT_MAX_TTL` |

出参：`{"domain", "created_at", "expires_at"}`

错误码：`50101` 没有配置 `SANDBOX_EGRESS_APPROVABLE`，`50102` 域名格式不对，`50103` 超过 100 条，`50104` 撤销的授权不存在，`50105` `ttl_seconds` 不对，`50106` 不在可批准范围内。

**范围校验**：申请的范围必须完全落在可批准名单里。可批准名单还可以写 IP 和 CIDR（`203.0.113.0/24`），只匹配直接用 IP 访问的请求。匹配规则和现有白名单一致：`*` 匹配所有域名，`*.example.com` 匹配所有子域名但**不包括** `example.com` 本身，其他写法精确匹配。

| 可批准名单 | 申请 | 结果 |
|---|---|---|
| `*` | 任何写法，包括 `*` | 允许 |
| `*.github.com` | `api.github.com`、`*.github.com`、`*.api.github.com` | 允许 |
| `*.github.com` | `github.com` | 403，需要可批准名单里同时有 `github.com` |
| `github.com` | `*.github.com` | 403，申请的范围比可批准的大 |
| 不是 `*` | `*` | 403 |

**授权 `*`**：表示这个 scope 可以访问所有网站，之后不再出现 `egress` 类型的 `needs_user_action`。只有可批准名单包含 `*` 时才允许；界面上应作为单独的"允许访问所有网站"选项，不要和单个域名的弹窗混在一起。

**无论怎么授权都不变的限制**：内网、本机、云服务器元数据地址仍然被拦截；只能访问 `SANDBOX_EGRESS_PORTS` 里的端口；访问照常写审计日志。

### `PUT /v1/scopes/{scope}/egress/presets/{preset}`

授权预设里的所有域名。入参 `ttl_seconds`；出参 `{"preset", "domains", "expires_at"}`。

### `GET /v1/scopes/{scope}/egress`

这个 scope 实际能访问哪些网站：全局白名单 + 这个 scope 的授权。同时带上可批准范围，界面可以据此显示"已允许"和"可以申请"。

```json
{"allowlist": ["pypi.org"], "grants": [{"domain": "api.github.com", "created_at": "...", "expires_at": "..."}],
 "approvable": ["github.com", "*.github.com"], "ports": [80, 443]}
```

不返回已过期的授权。

### `DELETE /v1/scopes/{scope}/egress/{domain}`
### `DELETE /v1/scopes/{scope}/egress/presets/{preset}`

撤销授权，之后新建的连接被拒绝；已建立的连接不断开。

## 7. Git 凭据

使用 HTTPS + token（推荐 GitHub fine-grained PAT：只选需要的仓库，只开 Contents、Pull requests 权限，有效期不超过 30 天）。

容器里 git 通过 `GIT_CONFIG_GLOBAL=/opt/user/.gitconfig` 使用 `sandbox-git-credential` 这个 helper，helper 向容器内部接口（第 10 节）要凭据。

### `PUT /v1/scopes/{scope}/credentials/{host}`

| 入参 | 说明 |
|---|---|
| `host`（路径） | git 服务器域名，如 `github.com` |
| `username` | 用户名，GitHub PAT 填 `x-access-token` 即可 |
| `token` | 必填 |

`host` 是 `github.com` 时，保存前调用 GitHub API 校验，无效返回 400。保存后如果 `host` 在 `SANDBOX_EGRESS_APPROVABLE` 内且还没有网络授权，自动加上（待确认，见第 13 节）。

| 出参 | 说明 |
|---|---|
| `host`、`username`、`updated_at` | |
| `token_hint` | 掩码，如 `github_pat_…a1b2` |
| `expires_at` | GitHub 返回的 token 过期时间，可能为空 |
| `warnings` | 数组，如 `"classic token，权限过大"`、`"token 没有设置过期时间"`、`"host 不在可批准范围，网络不通"` |

### `GET /v1/scopes/{scope}/credentials`

```json
{"credentials": [{"host": "github.com", "username": "x-access-token", "token_hint": "github_pat_…a1b2", "expires_at": "...", "updated_at": "..."}]}
```

### `DELETE /v1/scopes/{scope}/credentials/{host}`

删除后 git 再要凭据时拿不到。

**已知风险**：helper 会把 token 明文交给 git，AI 可以执行 `git credential fill` 拿到 token。用最小权限、有效期、出网白名单、审计来控制影响。以后可以升级为"代理拦截 HTTPS 并注入 Authorization 头"，沙箱里彻底没有 token。

## 8. SSH 远程机器

服务为每台机器生成 ed25519 密钥对，私钥加密存储；每个 scope 一个 ssh-agent，socket 挂进容器（`/run/sandbox/agent.sock`，`SSH_AUTH_SOCK` 指向它）。沙箱只能请 agent 签名，拿不到私钥。

容器里 AI 直接执行 `ssh web-01`：镜像内置 `/etc/ssh/ssh_config.d/sandbox.conf`（`Include /run/sandbox/ssh_config`），服务生成的 ssh_config 把主机名指向代理上的转发端口，并使用 `/run/sandbox/known_hosts` 严格校验主机公钥。`/run/sandbox/` 是这个 scope 的只读挂载目录，修改主机配置后正在运行的容器立即可用。

代理在 `SANDBOX_SSH_PORT_RANGE` 端口段上监听，按"来源 IP 对应的 scope + 端口"找到目标机器：有有效授权才转发，否则断开并记录 `ssh` 事件。

### `POST /v1/ssh/keyscan`

服务去目标机器取主机公钥，给用户核对指纹。

| 入参 | 说明 |
|---|---|
| `host` | 地址，必须在 `SANDBOX_SSH_ALLOWED_TARGETS` 内，否则 403 |
| `port` | 默认 22 |

```json
{"host_keys": [{"type": "ssh-ed25519", "key": "ssh-ed25519 AAAA...", "fingerprint": "SHA256:..."}]}
```

### `PUT /v1/scopes/{scope}/ssh/hosts/{name}`

添加或修改一台机器。

| 入参 | 说明 |
|---|---|
| `name`（路径） | 给 AI 用的主机名，如 `web-01` |
| `host` | 真实地址，必须在 `SANDBOX_SSH_ALLOWED_TARGETS` 内 |
| `port` | 默认 22 |
| `user` | 登录用户，如 `deploy` |
| `host_key` | 目标机器公钥，必填（一般来自 keyscan、经用户确认） |
| `rotate_key` | `true` 时重新生成密钥对，旧公钥作废；默认 `false`，修改其他字段时保留原密钥 |

| 出参 | 说明 |
|---|---|
| `name`、`host`、`port`、`user`、`created_at`、`updated_at` | |
| `public_key` | 用户加到目标机器 `~/.ssh/authorized_keys` 的一整行，带来源限制，如 `from="<服务 IP>" ssh-ed25519 AAAA... sandbox-alice-web-01` |
| `key_fingerprint` | 密钥指纹 |
| `host_key_fingerprint` | 主机公钥指纹 |

### `GET /v1/scopes/{scope}/ssh/hosts`

```json
{"hosts": [{"name": "web-01", "host": "10.0.0.5", "port": 22, "user": "deploy",
            "public_key": "...", "key_fingerprint": "...", "grant_expires_at": "2026-12-01T10:30:00Z"}]}
```

`grant_expires_at` 为空表示当前没有授权。

### `DELETE /v1/scopes/{scope}/ssh/hosts/{name}`

删除机器、私钥和授权。

### `PUT /v1/scopes/{scope}/ssh/hosts/{name}/grant`

用户同意 AI 在一段时间内连接这台机器。入参 `ttl_seconds`（默认 30 分钟，上限 `SANDBOX_SSH_GRANT_MAX_TTL`）；出参 `{"name", "expires_at"}`。

### `DELETE /v1/scopes/{scope}/ssh/hosts/{name}/grant`

提前结束授权，新连接被拒绝；加 `?kill=true` 同时断开已建立的会话。

**目标机器侧**：用专门的低权限用户，sudo 只开放需要的命令；`authorized_keys` 带 `from=` 限制；生产机器先不开放。

## 9. 审计

### `GET /v1/scopes/{scope}/audit`

| 入参（query） | 说明 |
|---|---|
| `since` | 只返回这个时间之后的记录 |
| `type` | `egress`、`env`、`credential`、`ssh` |
| `limit` | 默认 100，最大 1000 |

```json
{"events": [{"time": "...", "session": "chat1", "type": "ssh", "action": "granted", "target": "web-01", "detail": "ttl=1800s"}]}
```

`action`：`granted`（授权或写入）、`revoked`（撤销或删除）、`used`（凭据被读取、SSH 连接建立）、`denied`（被拦截）。

## 10. 容器内部接口（不给业务后端用）

挂在代理监听地址上，只接受沙箱网络内的请求，按来源 IP 识别 scope，不需要 API key。

| 接口 | 调用方 | 作用 |
|---|---|---|
| `GET /internal/v1/credentials/{host}` | `sandbox-git-credential get` | 返回 `{"username", "password"}`；没有时 404 并记录 `credential/required` |
| `POST /internal/v1/credentials/{host}/rejected` | `sandbox-git-credential erase`（git 认证失败时自动调用） | 记录 `credential/rejected` |
| `POST /internal/v1/env/{name}/required` | `sandbox-env require NAME "说明"` | 记录 `env/required` |
| `POST /internal/v1/env/{name}/rejected` | `sandbox-env reject NAME "说明"` | 记录 `env/rejected` |

容器里的命令（镜像内置）：

| 命令 | 用途 |
|---|---|
| `sandbox-git-credential get\|store\|erase` | git credential helper，`store` 什么都不做 |
| `sandbox-env require NAME [说明]` | 脚本发现缺少环境变量时调用，非 0 退出 |
| `sandbox-env reject NAME [说明]` | 脚本发现环境变量的值无效（如 key 被拒绝）时调用，非 0 退出 |

SSH 不走 HTTP：ssh 客户端通过 `SSH_AUTH_SOCK` 找 agent 签名，连接由代理的 SSH 转发端口处理。

## 11. 管理员配置（服务的环境变量）

| 变量 | 作用 | 默认 |
|---|---|---|
| `SANDBOX_SECRET_KEY` | 加密 secret 环境变量、凭据、SSH 私钥的主密钥（32 字节，base64） | 空，相关接口返回 503 |
| `SANDBOX_EGRESS_APPROVABLE` | 用户可以批准的域名范围，逗号分隔，写法同 `SANDBOX_EGRESS_ALLOWLIST`（`*`、`*.example.com`、`example.com`），另外支持 IP 和 CIDR。设为 `*` 时用户可以批准任意网站，也可以授权"所有网站"，数据外传风险较大，只建议内部可信用户使用 | 空，用户不能批准任何域名 |
| `SANDBOX_EGRESS_PRESETS` | 预设，如 `github=github.com,api.github.com,codeload.github.com,objects.githubusercontent.com` | 内置 github |
| `SANDBOX_EGRESS_GRANT_MAX_TTL` | 网络授权有效期上限 | `720h` |
| `SANDBOX_SSH_ALLOWED_TARGETS` | SSH 可以连接的目标 CIDR | 空，SSH 功能关闭 |
| `SANDBOX_SSH_PORT_RANGE` | 代理上 SSH 转发的端口段 | `22001-22999` |
| `SANDBOX_SSH_GRANT_MAX_TTL` | SSH 授权有效期上限 | `8h` |

现有的 `SANDBOX_EGRESS_ALLOWLIST`、`SANDBOX_TCP_FORWARDS` 不变。

## 12. 分期

| 阶段 | 内容 |
|---|---|
| P0 底座 | IP → scope 映射、加密存储、`/run/sandbox` 挂载、事件收集与 `needs_user_action`、审计、输出脱敏（简单替换，见 3.5）、保留变量名检查 |
| P1 | 网络授权（含 github 预设）、Git 凭据 + helper |
| P2 | scope env + `sandbox-env` |
| P3 | SSH |
| 以后 | GitHub OAuth、代理注入（Git token 和 secret 占位符）、脱敏匹配常见编码、SSH 跳板（会话录制、逐条审批） |

P1、P2、P3 互不依赖，P0 之后可以按需求排序。

## 13. 待确认

1. 默认值：所有功能默认关闭；网络授权默认 30 天（已按此实现，`SANDBOX_EGRESS_GRANT_TTL`），SSH 授权默认 30 分钟。
2. ~~授权粒度~~：已定，按 scope（同一用户的所有对话共用）。
3. secret 环境变量、Git token 能被 AI 读到，是否接受。
4. SSH 密钥只由服务生成，还是也允许上传已有私钥。
5. 保存 Git 凭据时是否自动给对应 host 加网络授权。
6. 第一期范围：P0 + P1，还是 P0 到 P3。
7. 授权 `*`（所有网站）的默认有效期是否用 1 天（已按 1 天实现）。
