# coding=utf-8
"""
MaxKB 工具函数：每个函数对应沙箱的一个接口，可以单独复制到 MaxKB 的"工具"里使用。

MaxKB 的一个工具就是一个函数，所以每个函数都自带 import，互不依赖。

参数约定（和 create_file 一样）：
    api_key   沙箱的 SANDBOX_API_KEY，在 MaxKB 里设为启动参数，不要让模型填写
    scope     数据归属，一般填当前用户 ID，同样不要让模型填写
    session   当前对话 ID：传了操作这个对话的目录（容器里的 /opt/workspace），
              不传操作 scope 的长期空间（容器里的 /opt/user）
    base_url  沙箱服务地址
    timeout   HTTP 请求超时（秒）；run_command 里是代码最长执行时间

分两类：
    给模型调用的：run_command、list_allowed_sites、create_file、read_file、edit_file、list_files、delete_file
    给业务后端调用的（不要作为模型的工具）：allow_sites、allow_site、revoke_site、set_env、list_env、delete_env、cleanup_session、cleanup_scope

文件类函数的 path 都是相对路径：传了 session 时相对当前对话目录，不传时相对 scope 的长期空间。

返回值：所有函数都原样返回接口的统一响应，HTTP 状态码永远是 200，结果看 code：
    {"code": 0, "message": "ok", "data": {...}}                成功，下面各函数"返回"里写的是 data
    {"code": 30003, "message": "not found", "data": null}      失败，message 是写给模型看的，可以据此改正后重试
错误码见 README 的"统一响应和错误码"一节。只有网络错误、服务不可达时抛异常。
"""


# ---------------------------------------------------------------------------
# 给模型调用的工具
# ---------------------------------------------------------------------------


def run_command(code: str, api_key: str, scope: str = "test", session: str = "",
                language: str = "bash",
                base_url: str = "http://localhost:8090",
                timeout: int = 600):
    """
    调用 sandbox 执行代码或命令。

    参数:
        code:      要执行的代码/命令
        api_key:   X-API-Key
        scope:     数据归属，比如用户 id，默认 "test"
        session:   对话 id（chat_id），传了就在这个对话的私有目录 /opt/workspace 里执行；
                   不传则在 scope 的长期空间里执行
        language:  python | node | bash，默认 bash
        base_url:  服务地址，默认 http://localhost:8090
        timeout:   代码最长执行时间（秒），超过服务端 SANDBOX_MAX_TIMEOUT 时按上限处理；
                   HTTP 请求会多等 30 秒

    返回:
        成功（exit_code 为 0、没有超时、没有截断、没有被拦截的网络请求、没有 notice）: 只返回 stdout 字符串
        其他情况返回完整的统一响应，方便看出错原因:
        代码出错: {"code": 0, "message": "ok",
                   "data": {"stdout", "stderr", "exit_code", "timed_out", "truncated", "duration_ms",
                            "needs_user_action"（有请求被拦截时才有）,
                            "notice"（同一段代码连续多次输出相同时才有，照它说的换思路或停下来）}}
        接口失败: {"code": 非 0, "message": "错误原因", "data": null}
                  比如 20001 language 不对，20003 容器数达到上限，40002 用了保留的环境变量名，
                  20006 同一段代码已经连续多次输出相同、这次没有执行（不要再发同样的代码）

    网络访问:
        沙箱只能访问白名单里的网站和用户批准过的网站，内网地址和允许端口以外的端口始终不能访问。

        执行前：要访问外网时，先用 list_allowed_sites 确认目标网站能不能访问，不能访问就直接告诉用户，不要写代码去试。
                注意跳转：比如 pip 会从 pypi.org 跳到 files.pythonhosted.org 下载，GitHub 下载会跳到
                objects.githubusercontent.com，这些域名也要能访问。

        执行后：有请求被白名单拦截时，data 里多一个 needs_user_action（没有被拦截时没有这个字段），
                列出这次执行中被拦截的地址，同一个地址只出现一次:
            [{"type": "egress", "code": 50001, "message": "host api.example.com is not in allowlist ...",
              "host": "api.example.com", "port": 443, "approvable": false}]
            code: 50001 域名不在白名单，50002 端口不允许，50003 域名解析到内网地址
            不管脚本有没有打印报错都能拿到（curl 访问 HTTPS 只会显示 response 403，很多脚本会把报错吞掉），
            所以判断是不是被拦截以这个字段为准，不要靠猜 stdout / stderr。

        看到 needs_user_action 时:
            - 不要重试，也不要换写法、换工具、绕过代理去访问，结果都一样
            - 告诉用户哪个地址被拦截了（host 和 port）、原因（message）
            - approvable 为 true：用户可以自己批准，告诉用户需要允许访问这个网站
              approvable 为 false：用户批准不了，需要管理员放行
            - 不需要再调用 list_allowed_sites 确认，这个字段已经是准确的结果
            - 你不能自己批准或开通网站，这由用户和业务系统决定

        如果业务后端在用户确认后重新执行了代码，结果里会带 user_decision 说明用户的选择（允许或拒绝），按它继续。

        没有 needs_user_action 但请求失败（超时、连接被拒、DNS 解析失败、对方返回错误）:
            不是白名单的问题，是目标网站本身连不上或者出错了，按普通错误处理。
    """
    import requests

    payload = {
        "scope": scope,
        "session": session or "",
        "language": language,
        "code": code,
        "timeout": timeout,
    }
    resp = requests.post(
        f"{base_url}/v1/exec",
        headers={"X-API-Key": api_key},
        json=payload,
        timeout=timeout + 30,
    )
    resp.raise_for_status()  # 只有网络错误、服务不可达时才会抛异常
    result = resp.json()
    data = result.get("data") or {}
    if (result.get("code") == 0
            and data.get("exit_code") == 0
            and not data.get("timed_out")
            and not data.get("truncated")
            and not data.get("needs_user_action")
            and not data.get("notice")):
        return data.get("stdout", "")
    return result


def list_allowed_sites(api_key: str, scope: str = "test",
                       base_url: str = "http://localhost:8090",
                       timeout: int = 60) -> dict:
    """
    查询当前用户的沙箱能访问哪些网站。写访问外网的代码之前先调用，确认目标网站能访问。
    只读，可以给模型调用。

    返回（统一响应）:
        {"code": 0, "message": "ok", "data": {
            "mode": "proxy",
            "allowlist": ["pypi.org", "files.pythonhosted.org", "*.github.com"],
            "grants": [{"domain": "api.example.com", "created_at": "...", "expires_at": "..."}],
            "approvable": ["*.github.com"],
            "ports": [80, 443]}}

    怎么判断一个地址能不能访问:
        能访问的网站 = allowlist（所有用户都能访问）+ grants 里的 domain（这个用户批准过的，过期的不会返回）
        mode:
            proxy         只能访问上面这些网站，按下面的规则判断
            none          完全断网，任何网站都不能访问
            unrestricted  不做限制
        allowlist 和 grants 的写法:
            pypi.org        只匹配 pypi.org，不匹配它的子域名
            *.github.com    匹配 api.github.com、a.b.github.com 等所有子域名，但不包括 github.com 本身
            *               所有网站
        ports: 只能访问这些端口，https 默认 443，http 默认 80
        不管怎么写，内网地址（10.x、192.168.x、127.0.0.1、169.254.169.254 等）都不能访问。
        注意跳转：请求会跳到别的域名时（比如 pip 从 pypi.org 跳到 files.pythonhosted.org），
        跳转后的域名也要能访问。

        approvable: 用户可以自己批准开通的范围，写法同上，还可以是 IP 或 CIDR（如 203.0.113.0/24）；
                    ["*"] 表示任何网站都可以批准，[] 表示只能由管理员放行。
        不能访问的网站：告诉用户需要允许访问哪个域名，不要写代码去试。你不能自己批准。
    """
    import requests

    resp = requests.get(
        f"{base_url}/v1/scopes/{scope}/egress",
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def create_file(content: str, path: str, api_key: str, scope: str = "test", session: str = "",
                base_url: str = "http://localhost:8090",
                timeout: int = 60) -> dict:
    """
    创建或覆盖文件，上级目录会自动创建。

    path 是相对路径：传了 session 时相对当前对话目录（容器里的 /opt/workspace），
    不传时相对 scope 的长期空间（容器里的 /opt/user）。

    返回:
        {"path": "...", "size": 字节数}
    """
    from urllib.parse import quote

    import requests

    if isinstance(content, str):
        content = content.encode("utf-8")
    resp = requests.put(
        f"{base_url}/v1/files/{scope}/{quote(path)}",
        params={"session": session} if session else None,
        headers={"X-API-Key": api_key},
        data=content,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def read_file(path: str, api_key: str, scope: str = "test", session: str = "",
              offset: int = 0, limit: int = 0,
              base_url: str = "http://localhost:8090",
              timeout: int = 60) -> dict:
    """
    读取文本文件，每行前面带行号和一个制表符（和 cat -n 一样），行号和制表符不是文件内容。

    offset: 从第几行开始读（从 1 开始），不传从第 1 行开始
    limit:  最多读多少行，不传或超过 2000 时按 2000 处理
    只支持不超过 10MB 的 UTF-8 文本文件；secret 环境变量的原值会显示为 ***。

    返回:
        {"path": "...", "content": "     1\\tline1\\n...", "start_line": 1, "end_line": 120,
         "total_lines": 120, "truncated": false}
        truncated 为 true 时用 offset=end_line+1 继续读。
    """
    from urllib.parse import quote

    import requests

    params = {"view": "text"}
    if session:
        params["session"] = session
    if offset:
        params["offset"] = int(offset)
    if limit:
        params["limit"] = int(limit)
    resp = requests.get(
        f"{base_url}/v1/files/{scope}/{quote(path)}",
        params=params,
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def edit_file(path: str, edits, api_key: str, scope: str = "test", session: str = "",
              base_url: str = "http://localhost:8090",
              timeout: int = 60) -> dict:
    """
    按字符串替换修改已有的文本文件。

    edits: 列表（或 JSON 字符串），每一项 {"old": "原文", "new": "新内容", "replace_all": false}
      - old 必须和文件内容完全一致（包括缩进），不要带 read_file 输出里的行号前缀
      - old 必须在文件里只出现一次；不唯一时多带几行上下文，或者设 replace_all 为 true
      - 按顺序执行，全部成功才写入，任何一条失败文件都不变
      - new 为空字符串表示删除
    修改前应该先用 read_file 读过这个文件。

    返回:
        {"path": "...", "replacements": 1, "diff": "--- a/...\\n+++ b/...\\n@@ ...", "diff_truncated": false}
        匹配失败时 code 是 30014（找不到）或 30015（不唯一），data 里有 edit_index（第几条，从 0 开始）和 matches（匹配次数）。
    """
    import json
    from urllib.parse import quote

    import requests

    if isinstance(edits, str):
        try:
            edits = json.loads(edits)
        except ValueError as e:
            return {"code": 30013, "message": f"edits must be a JSON array: {e}", "data": None}
    if isinstance(edits, dict):
        edits = [edits]
    resp = requests.patch(
        f"{base_url}/v1/files/{scope}/{quote(path)}",
        params={"session": session} if session else None,
        headers={"X-API-Key": api_key},
        json={"edits": edits},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def list_files(api_key: str, path: str = "", scope: str = "test", session: str = "",
               base_url: str = "http://localhost:8090",
               timeout: int = 60) -> dict:
    """
    列出目录内容，path 为空时列出根目录（传了 session 是 /opt/workspace，否则是 /opt/user）。

    返回:
        {"path": "...", "entries": [{"name": "a.py", "is_dir": false, "size": 123, "mod_time": "..."}]}
        path 是文件时 code 是 30018。
    """
    from urllib.parse import quote

    import requests

    params = {"view": "list"}
    if session:
        params["session"] = session
    resp = requests.get(
        f"{base_url}/v1/files/{scope}/{quote(path)}",
        params=params,
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def delete_file(path: str, api_key: str, scope: str = "test", session: str = "",
                base_url: str = "http://localhost:8090",
                timeout: int = 60) -> dict:
    """
    删除文件或整个目录（包括里面的所有内容），不能删除根目录。

    返回:
        {"status": "deleted"}
    """
    from urllib.parse import quote

    import requests

    resp = requests.delete(
        f"{base_url}/v1/files/{scope}/{quote(path)}",
        params={"session": session} if session else None,
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# 给业务后端调用的函数：不要作为模型的工具，否则模型可以改用户的配置、删除数据
# ---------------------------------------------------------------------------


def allow_sites(domains: list, api_key: str, scope: str = "test", ttl_seconds: int = 0,
                base_url: str = "http://localhost:8090",
                timeout: int = 60) -> dict:
    """
    用户同意后，一次允许这个 scope 访问多个网站，对这个用户的所有对话生效，下一个请求立即生效。
    全部校验通过才写入，有一个不行就都不写（data.domain 是出错的那一项）。重复授权刷新有效期。
    只能授权服务配置的 SANDBOX_EGRESS_APPROVABLE 范围内的地址：
    没有配置时 code 是 50101，超出范围时 code 是 50106（需要管理员放行）。

    domains: 列表，每一项可以是
             api.example.com   精确匹配
             *.example.com     所有子域名（不含 example.com 本身）
             *                 所有网站
             203.0.113.10      一个 IP
             203.0.113.0/24    一个网段
             一般直接用 run_command 返回的 needs_user_action 里的 host
    ttl_seconds: 有效期（秒），0 表示默认（30 天，授权 * 时 1 天），超过服务端上限时按上限处理

    返回的 data:
        {"grants": [{"domain": "api.example.com", "created_at": "...", "expires_at": "..."}, ...]}

    典型用法（业务后端，不经过模型）:
        r = run_command(code, ...)
        actions = [a for a in (r.get("data") or {}).get("needs_user_action", [])
                   if a["type"] == "egress" and a["approvable"]]
        if actions 且用户同意:
            allow_sites([a["host"] for a in actions], ...)
            r = run_command(code, ...)   # 重新执行；注意代码第一次执行时可能已经产生了副作用
            r["data"]["user_decision"] = {"egress": [{"host": a["host"], "decision": "allowed"} for a in actions]}
        elif actions:
            r["data"]["user_decision"] = {"egress": [{"host": a["host"], "decision": "denied"} for a in actions],
                                          "note": "用户拒绝访问这些网站，不要再尝试访问"}
        把 r 交给模型
    """
    import requests

    body = {"domains": list(domains)}
    if ttl_seconds:
        body["ttl_seconds"] = int(ttl_seconds)
    resp = requests.put(
        f"{base_url}/v1/scopes/{scope}/egress",
        headers={"X-API-Key": api_key},
        json=body,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def allow_site(domain: str, api_key: str, scope: str = "test", ttl_seconds: int = 0,
               base_url: str = "http://localhost:8090",
               timeout: int = 60) -> dict:
    """
    用户同意后，允许这个 scope 访问一个网站。和 allow_sites 一样，只是一次一个；写法和错误码见 allow_sites。

    返回的 data:
        {"domain": "api.example.com", "created_at": "...", "expires_at": "..."}
    """
    import requests
    from urllib.parse import quote

    resp = requests.put(
        f"{base_url}/v1/scopes/{scope}/egress/{quote(domain, safe='*')}",
        headers={"X-API-Key": api_key},
        json={"ttl_seconds": int(ttl_seconds)} if ttl_seconds else None,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def revoke_site(domain: str, api_key: str, scope: str = "test",
                base_url: str = "http://localhost:8090",
                timeout: int = 60) -> dict:
    """
    撤销 allow_sites / allow_site 的一条授权，之后新建的连接被拒绝。授权不存在或已过期时 code 是 50104。
    domain 要和授权时的写法一样（网段写 203.0.113.0/24）。
    查看当前授权用 list_allowed_sites（返回里的 grants）。

    返回的 data:
        {"status": "deleted"}
    """
    import requests
    from urllib.parse import quote

    resp = requests.delete(
        f"{base_url}/v1/scopes/{scope}/egress/{quote(domain, safe='*')}",
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def set_env(name: str, value: str, api_key: str, scope: str = "test", secret: bool = False,
            base_url: str = "http://localhost:8090",
            timeout: int = 60) -> dict:
    """
    新增或修改 scope 的环境变量，之后每次 run_command 都会自动注入，不需要重建容器。

    secret 为 true 时加密保存（服务需要配置 SANDBOX_SECRET_KEY），查询时只返回掩码，
    执行输出里出现原值时替换成 ***。用来放 API key、数据库密码等。

    name 只能是字母、数字、下划线，不能以数字开头，不能是 PATH、HOME、HTTP_PROXY、LD_*、SANDBOX_* 等保留名。

    返回:
        {"name": "OPENAI_API_KEY", "secret": true, "value_hint": "sk-…xyz", "updated_at": "..."}
        非 secret 时返回 "value" 而不是 "value_hint"
    """
    import requests

    resp = requests.put(
        f"{base_url}/v1/scopes/{scope}/env/{name}",
        headers={"X-API-Key": api_key},
        json={"value": value, "secret": bool(secret)},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def list_env(api_key: str, scope: str = "test",
             base_url: str = "http://localhost:8090",
             timeout: int = 60) -> dict:
    """
    列出 scope 的环境变量，secret 只返回掩码。

    返回:
        {"env": [{"name": "PIP_INDEX_URL", "secret": false, "value": "...", "updated_at": "..."},
                 {"name": "OPENAI_API_KEY", "secret": true, "value_hint": "sk-…xyz", "updated_at": "..."}]}
    """
    import requests

    resp = requests.get(
        f"{base_url}/v1/scopes/{scope}/env",
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def delete_env(name: str, api_key: str, scope: str = "test",
               base_url: str = "http://localhost:8090",
               timeout: int = 60) -> dict:
    """
    删除 scope 的环境变量，下一次 run_command 起不再注入。变量不存在时 code 是 40007。

    返回:
        {"status": "deleted"}
    """
    import requests

    resp = requests.delete(
        f"{base_url}/v1/scopes/{scope}/env/{name}",
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def cleanup_session(session: str, api_key: str, scope: str = "test", purge: bool = False,
                    base_url: str = "http://localhost:8090",
                    timeout: int = 60) -> dict:
    """
    销毁这个对话的容器。purge 为 true 时同时删除对话目录（/opt/workspace 的内容），对话被删除时调用。
    scope 的长期空间和环境变量不受影响。有任务正在执行时 code 是 20004。

    返回:
        {"status": "removed"}
    """
    import requests

    resp = requests.delete(
        f"{base_url}/v1/scopes/{scope}/sessions/{session}",
        params={"purge": "true"} if purge else None,
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def cleanup_scope(api_key: str, scope: str = "test", purge: bool = False,
                  base_url: str = "http://localhost:8090",
                  timeout: int = 60) -> dict:
    """
    销毁这个 scope 下所有对话的容器。purge 为 true 时同时删除 scope 的全部数据
    （长期空间、所有对话目录、环境变量），用户被删除时调用。有任务正在执行时 code 是 20004。

    返回:
        {"status": "removed"}
    """
    import requests

    resp = requests.delete(
        f"{base_url}/v1/scopes/{scope}",
        params={"purge": "true"} if purge else None,
        headers={"X-API-Key": api_key},
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()
