# coding=utf-8
"""
给 AI agent 用的 read_file / edit_file 工具：工具定义（OpenAI function calling 格式）和调用沙箱的实现。

scope / session 由业务方根据当前用户和对话填写，不出现在工具参数里，模型不能指定。
模型传的 path 是它在容器里看到的路径（/opt/workspace/... 或 /opt/user/...），这里转换成文件接口的参数。
出错时把错误信息作为工具结果返回给模型，不抛异常：错误信息是写给模型看的，它会据此重试。

用法：
    tools = [READ_FILE_TOOL, EDIT_FILE_TOOL]
    # 模型发起工具调用后：
    result = run_file_tool(tool_name, tool_arguments, scope="<user_id>", session="<chat_id>")
    # 把 result（字符串）作为工具结果返回给模型
"""

import json
import os
import posixpath
from urllib.parse import quote

import requests

SANDBOX_URL = os.environ.get("SANDBOX_URL", "http://127.0.0.1:8090")
SANDBOX_API_KEY = os.environ.get("SANDBOX_API_KEY", "")

WORKSPACE = "/opt/workspace"  # 当前对话目录，对应 SANDBOX_MOUNT_TARGET
USER_SPACE = "/opt/user"  # scope 长期空间，对应 SANDBOX_USER_MOUNT_TARGET

_PATH_PARAM = {
    "type": "string",
    "description": f"File path, either absolute (under {WORKSPACE} or {USER_SPACE}) or relative to {WORKSPACE}.",
}

READ_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": (
            "Read a text file in the sandbox. Returns the content with a line number and a tab "
            "at the start of each line, like `cat -n`.\n\n"
            "Rules:\n"
            "- The line number and the tab are NOT part of the file. When you copy text into "
            "edit_file's `old`, copy only what comes after the tab.\n"
            "- By default it returns the first 2000 lines. For larger files, use `offset` and `limit` "
            "to read the part you need; the result tells you the total number of lines.\n"
            "- Always read a file before editing it with edit_file.\n"
            "- Binary files and directories are not supported; use the code execution tool "
            "(e.g. `ls`, `file`, `head -c`) for those."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": _PATH_PARAM,
                "offset": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Line number to start reading from (1-based). Defaults to 1.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 2000,
                    "description": "Maximum number of lines to return. Defaults to 2000.",
                },
            },
            "required": ["path"],
        },
    },
}

EDIT_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": "edit_file",
        "description": (
            "Edit an existing text file in the sandbox by exact string replacement.\n\n"
            "Rules:\n"
            "- Read the file first with read_file. Never edit a file you have not read in this conversation.\n"
            "- `old` must match the file content exactly, including indentation, blank lines and quotes. "
            "Do not include the line-number prefixes from read_file output.\n"
            "- Each `old` must appear exactly once in the file. If it is not unique, include a few "
            "surrounding lines, or set `replace_all` to true to change every occurrence.\n"
            "- Put all changes to the same file in one call; edits are applied in order, and either "
            "all of them succeed or the file is left unchanged.\n"
            "- To delete code, set `new` to an empty string. To create a new file, use the code "
            "execution tool instead.\n"
            "- On success the tool returns a unified diff; check it to confirm the change is what you intended."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": _PATH_PARAM,
                "edits": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 50,
                    "items": {
                        "type": "object",
                        "properties": {
                            "old": {"type": "string", "description": "Exact text to replace. Must not be empty."},
                            "new": {"type": "string", "description": "Replacement text. Empty string deletes `old`."},
                            "replace_all": {
                                "type": "boolean",
                                "default": False,
                                "description": "Replace every occurrence instead of requiring exactly one.",
                            },
                        },
                        "required": ["old", "new"],
                    },
                },
            },
            "required": ["path", "edits"],
        },
    },
}


def _resolve(path: str, session: str | None) -> tuple[str, str | None]:
    """把模型看到的容器路径换成文件接口的 (相对路径, session)"""
    p = posixpath.normpath(path or ".")
    if p == USER_SPACE or p.startswith(USER_SPACE + "/"):
        rel, session = p[len(USER_SPACE):].lstrip("/"), None
    elif p == WORKSPACE or p.startswith(WORKSPACE + "/"):
        rel = p[len(WORKSPACE):].lstrip("/")
    elif p.startswith("/"):
        raise ValueError(f"path must be under {WORKSPACE} or {USER_SPACE}")
    else:
        rel = p
    if rel in ("", ".") or rel == ".." or rel.startswith("../"):
        raise ValueError("path must point to a file inside the workspace")
    return rel, session


def _call(method: str, scope: str, session: str | None, rel: str, params: dict | None = None, body=None):
    params = dict(params or {})
    if session:
        params["session"] = session
    resp = requests.request(
        method,
        f"{SANDBOX_URL}/v1/files/{quote(scope)}/{quote(rel)}",
        params=params,
        json=body,
        headers={"X-API-Key": SANDBOX_API_KEY},
        timeout=60,
    )
    # 统一响应：HTTP 状态码永远是 200，code 为 0 表示成功，否则 message 是写给模型看的错误信息
    try:
        body = resp.json()
        return body["code"], body["data"], body["message"]
    except (ValueError, KeyError, TypeError):
        return -1, None, f"HTTP {resp.status_code}: {resp.text[:200]}"


def read_file(scope: str, session: str | None, path: str, offset: int | None = None, limit: int | None = None) -> str:
    try:
        rel, session = _resolve(path, session)
        params = {"view": "text"}
        if offset:
            params["offset"] = offset
        if limit:
            params["limit"] = limit
        code, data, message = _call("GET", scope, session, rel, params=params)
    except (ValueError, requests.RequestException) as e:
        return f"Error: {e}"
    if code != 0:
        return f"Error: {message}"
    if data["total_lines"] == 0:
        return "(empty file)"
    text = data["content"]
    if data["truncated"]:
        text += (
            f"\n(showing lines {data['start_line']}-{data['end_line']} of {data['total_lines']}; "
            f"call read_file with offset={data['end_line'] + 1} to read more)"
        )
    return text


def edit_file(scope: str, session: str | None, path: str, edits: list) -> str:
    try:
        rel, session = _resolve(path, session)
        code, data, message = _call("PATCH", scope, session, rel, body={"edits": edits})
    except (ValueError, requests.RequestException) as e:
        return f"Error: {e}"
    if code != 0:
        return f"Error: {message}"
    diff = data["diff"] or "(file unchanged)"
    if data["diff_truncated"]:
        diff += "\n(diff truncated)"
    return f"Edited {path} ({data['replacements']} replacement(s)):\n{diff}"


def run_file_tool(name: str, arguments, scope: str, session: str | None = None) -> str:
    """执行模型发起的工具调用，arguments 可以是 dict 或 JSON 字符串，返回给模型的文本"""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError as e:
            return f"Error: invalid tool arguments: {e}"
    if name == "read_file":
        return read_file(scope, session, arguments.get("path", ""), arguments.get("offset"), arguments.get("limit"))
    if name == "edit_file":
        return edit_file(scope, session, arguments.get("path", ""), arguments.get("edits") or [])
    return f"Error: unknown tool {name}"
