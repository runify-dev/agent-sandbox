#!/bin/sh
# doc-ingest 命令的入口，构建镜像时链接到 /usr/local/bin/doc-ingest
exec python3 /opt/skills/doc-ingest/scripts/doc_ingest.py "$@"
