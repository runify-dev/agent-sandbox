#!/usr/bin/env bash
# 把离线安装包和安装脚本上传到阿里云 OSS，发布流程（.github/workflows/release.yml）用，也可以手动执行。
#
#   offline/upload-oss.sh <version> <离线包目录> <install.sh 路径>
#
# 需要 ossutil 2.x，环境变量：
#   OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET  RAM 用户的 AccessKey，只需要目标路径的写权限
#   OSS_BUCKET            bucket 名
#   OSS_REGION            bucket 所在地域，例如 cn-hangzhou
#   OSS_ENDPOINT          可选，自定义域名或其他 endpoint，默认用地域的公网 endpoint
#   OSS_ADDRESSING_STYLE  可选，OSS_ENDPOINT 是绑定到 bucket 的自定义域名时填 cname
#   OSS_PREFIX            可选，路径前缀，默认 agent-sandbox
#   OSS_UPDATE_LATEST=1   可选，同时更新 <前缀>/install.sh（发布新版本时用，补传旧版本时不要设）
#
# 上传到：
#   oss://<bucket>/<前缀>/v<version>/   离线包、校验和、同版本的 install.sh
#   oss://<bucket>/<前缀>/install.sh    最新版本的安装脚本
set -euo pipefail

[ $# -eq 3 ] || { sed -n '2,18p' "$0"; exit 2; }
VERSION="${1#v}"
DIST="$2"
INSTALL_SH="$3"

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

for name in OSS_ACCESS_KEY_ID OSS_ACCESS_KEY_SECRET OSS_BUCKET OSS_REGION; do
  [ -n "${!name:-}" ] || die "没有配置 $name"
done
# 空的 OSS_ENDPOINT 当作没有设置
[ -n "${OSS_ENDPOINT:-}" ] || unset OSS_ENDPOINT
command -v ossutil >/dev/null 2>&1 || die "未检测到 ossutil"
[ -f "$INSTALL_SH" ] || die "找不到 $INSTALL_SH"

shopt -s nullglob
files=("$DIST"/agent-sandbox-offline-"$VERSION"-*)
[ "${#files[@]}" -gt 0 ] || die "$DIST 里没有 $VERSION 的离线包"

PREFIX="${OSS_PREFIX:-agent-sandbox}"
PREFIX="${PREFIX#/}"
BASE="oss://$OSS_BUCKET/${PREFIX%/}"

upload() {
  local src="$1" dst="$2"
  shift 2
  log "上传 $dst"
  # -f：同名文件直接覆盖，重新执行就是重传
  ossutil cp "$src" "$dst" -f --parallel 10 ${OSS_ADDRESSING_STYLE:+--addressing-style "$OSS_ADDRESSING_STYLE"} "$@"
}

for f in "${files[@]}"; do
  upload "$f" "$BASE/v$VERSION/$(basename "$f")"
done
upload "$INSTALL_SH" "$BASE/v$VERSION/install.sh"
# 离线包都传完再更新入口脚本；no-cache 避免 CDN 或浏览器一直给旧脚本
if [ "${OSS_UPDATE_LATEST:-}" = 1 ]; then
  upload "$INSTALL_SH" "$BASE/install.sh" --cache-control no-cache
fi
log "完成"
