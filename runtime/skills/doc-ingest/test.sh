#!/bin/sh
# doc-ingest 技能的测试：构建镜像时用沙箱用户运行，失败则构建失败。
# 构建时没有 MinerU 服务，用 scripts/selftest.py 起一个假的，返回固定的提取结果，覆盖：
# 提取 → 分段 → 完整性检查 → 手工调整，以及连不上服务、任务没跑完、内容缺失等出错情况
set -eu
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
python3 /opt/skills/doc-ingest/scripts/selftest.py
echo "doc-ingest ok"
