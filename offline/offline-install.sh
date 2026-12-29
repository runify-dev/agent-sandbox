#!/usr/bin/env bash
# Agent Sandbox 离线安装 / 升级（Linux，需要 root，宿主机已装好 Docker 和 Docker Compose v2）
#
#   sudo ./offline-install.sh
#
# 可用环境变量（写在 sudo 后面，如 sudo SANDBOX_BIND=0.0.0.0 ./offline-install.sh）：
#   INSTALL_DIR / DATA_DIR / SANDBOX_BIND / SANDBOX_PORT，以及 .env 里的其他配置（如 SANDBOX_CPUS=4），含义同 install.sh。
#   第一次安装时会写进 .env；升级时已有的值不覆盖，要改请编辑 .env
#
# @VERSION@ / @ARCH@ 由 offline/build.sh 打包时替换。
set -euo pipefail

VERSION="@VERSION@"
ARCH="@ARCH@"
cd "$(dirname "$0")"

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请使用 root 运行：sudo ./offline-install.sh"
case "$ARCH:$(uname -m)" in
  amd64:x86_64 | amd64:amd64 | arm64:aarch64 | arm64:arm64) ;;
  *) die "这个离线包只包含 linux/$ARCH 镜像，当前机器是 $(uname -m)" ;;
esac
command -v docker >/dev/null 2>&1 || die "未检测到 Docker。离线环境请先手动安装 Docker（含 Compose v2 插件）"
docker info >/dev/null 2>&1 || die "Docker 未运行"
# Compose v2 有两种装法：插件（docker compose）和独立命令（docker-compose），都支持；v1 不支持。
# sudo 的 PATH 可能不含 /usr/local/bin（CentOS / RHEL），所以独立命令再按绝对路径找一次
COMPOSE=()
if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
else
  for c in docker-compose /usr/local/bin/docker-compose; do
    v="$("$c" version --short 2>/dev/null)" || continue
    v="${v#v}"
    case "${v%%.*}" in
      '' | *[!0-9]* | 0 | 1) ;;
      *) COMPOSE=("$c"); break ;;
    esac
  done
fi
[ "${#COMPOSE[@]}" -gt 0 ] || die "未检测到 Docker Compose v2：docker compose 和 docker-compose 都不可用，或 docker-compose 是 v1"

if command -v sha256sum >/dev/null 2>&1; then
  log "校验文件完整性"
  sha256sum -c SHA256SUMS
fi

log "导入镜像（运行时镜像较大，需要几分钟）"
docker load -i images.tar.gz

log "安装 Agent Sandbox $VERSION"
VERSION="$VERSION" AGENT_SANDBOX_SKIP_PULL=1 bash ./install.sh
