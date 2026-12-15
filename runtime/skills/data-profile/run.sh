#!/bin/sh
# 命令入口：data-profile <文件> [选项]
# -I 隔离模式：不加载当前目录和 /opt/user/.local 里的同名模块，避免被对话里的文件劫持
exec python3 -I "$(dirname "$(readlink -f "$0")")/profile.py" "$@"
