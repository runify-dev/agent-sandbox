#!/usr/bin/env bash
# 打离线安装包：拉取指定架构的 server + runtime 镜像和网页搜索用的 SearXNG 镜像，连同安装脚本打成一个 tar。
#
#   offline/build.sh <version> <arch> [source-tag]
#
#   version     安装包版本，也是镜像在包里的 tag，例如 0.1.3
#   arch        amd64 或 arm64
#   source-tag  从仓库拉取的镜像 tag，默认等于 version（CI 里用 sha-xxxxxxx）
#
# 环境变量：
#   IMAGE_PREFIX  镜像仓库前缀，默认 ghcr.io/runify-dev/（要和 install.sh 的默认前缀一致）
#   OUT_DIR       输出目录，默认 dist
#   SEARXNG_IMAGE SearXNG 镜像，默认取 install.sh 里的 SEARXNG_DEFAULT_IMAGE（安装时按这个名字找镜像，两边要一致）
#
# 输出 $OUT_DIR/agent-sandbox-offline-<version>-linux-<arch>.tar
set -euo pipefail

[ $# -ge 2 ] || { sed -n '2,15p' "$0"; exit 2; }
VERSION="$1"
ARCH="$2"
SRC_TAG="${3:-$VERSION}"
PREFIX="${IMAGE_PREFIX:-ghcr.io/runify-dev/}"
OUT_DIR="${OUT_DIR:-dist}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

case "$ARCH" in amd64 | arm64) ;; *) die "arch 只能是 amd64 或 arm64" ;; esac

NAME="agent-sandbox-offline-$VERSION-linux-$ARCH"
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
STAGE="$OUT_DIR/$NAME"
rm -rf "$STAGE" "$STAGE.tar"
mkdir -p "$STAGE"

images=()
for name in agent-sandbox-server agent-sandbox-runtime; do
  src="$PREFIX$name:$SRC_TAG"
  dst="$PREFIX$name:$VERSION"
  log "拉取 $src (linux/$ARCH)"
  docker pull -q --platform "linux/$ARCH" "$src"
  [ "$src" = "$dst" ] || docker tag "$src" "$dst"
  images+=("$dst")
done

# SearXNG（网页搜索）是 Docker Hub 上的第三方镜像，名字和 tag 原样打包：install.sh 按 SEARXNG_DEFAULT_IMAGE 找它
SEARXNG="${SEARXNG_IMAGE:-$(sed -n 's/^SEARXNG_DEFAULT_IMAGE="\(.*\)"$/\1/p' "$ROOT/install.sh")}"
[ -n "$SEARXNG" ] || die "install.sh 里找不到 SEARXNG_DEFAULT_IMAGE"
log "拉取 $SEARXNG (linux/$ARCH)"
docker pull -q --platform "linux/$ARCH" "$SEARXNG"
images+=("$SEARXNG")

log "导出镜像"
RAW="$STAGE/images.tar"
# containerd 镜像存储里一个 tag 可能带多个架构，--platform 只导出需要的那个；旧版 Docker 不支持这个参数时退回普通导出
if ! docker save --platform "linux/$ARCH" -o "$RAW" "${images[@]}" 2>/dev/null; then
  docker save -o "$RAW" "${images[@]}"
fi

# 确认包里每个镜像都是目标架构，避免把宿主机架构的镜像打进去
python3 - "$RAW" "$ARCH" <<'PY'
import json, sys, tarfile
path, arch = sys.argv[1], sys.argv[2]
with tarfile.open(path) as t:
    manifest = json.load(t.extractfile("manifest.json"))
    for entry in manifest:
        cfg = json.load(t.extractfile(entry["Config"]))
        got = cfg.get("architecture")
        tags = ", ".join(entry.get("RepoTags") or [])
        print(f"   {tags}: linux/{got}")
        if got != arch:
            sys.exit(f"{tags} 的架构是 {got}，不是 {arch}")
PY

log "压缩镜像"
if command -v pigz >/dev/null 2>&1; then pigz -f "$RAW"; else gzip -f "$RAW"; fi
# docker save -o 生成的文件是 0600，解压到别的用户下也要能读
chmod 644 "$RAW.gz"

sed -e "s/@VERSION@/$VERSION/g" -e "s/@ARCH@/$ARCH/g" "$ROOT/offline/offline-install.sh" >"$STAGE/offline-install.sh"
sed -e "s/@VERSION@/$VERSION/g" -e "s/@ARCH@/$ARCH/g" "$ROOT/offline/README.txt" >"$STAGE/README.txt"
cp "$ROOT/install.sh" "$STAGE/install.sh"
chmod +x "$STAGE/offline-install.sh" "$STAGE/install.sh"

(
  cd "$STAGE"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum images.tar.gz install.sh offline-install.sh README.txt >SHA256SUMS
  else
    shasum -a 256 images.tar.gz install.sh offline-install.sh README.txt >SHA256SUMS
  fi
)

log "打包 $NAME.tar"
# images.tar.gz 已经压缩过，外层只做归档
COPYFILE_DISABLE=1 tar -C "$OUT_DIR" -cf "$STAGE.tar" "$NAME"
rm -rf "$STAGE"
ls -lh "$STAGE.tar"
