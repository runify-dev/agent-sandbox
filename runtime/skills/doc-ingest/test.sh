#!/bin/sh
# doc-ingest 技能的测试：构建镜像时用沙箱用户运行，失败则构建失败。
# scripts/selftest.py 现场生成 Word、Excel、PPT、网页、PDF 和扫描件，真的跑一遍 OCR，覆盖：
# 提取 → 分段 → 完整性检查 → 手工调整，以及没跑完接着跑、文件损坏、内容缺失等情况。不联网，约 20 秒
set -eu
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
python3 /opt/skills/doc-ingest/scripts/selftest.py
echo "doc-ingest ok"
