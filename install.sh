#!/usr/bin/env bash
# Agent Sandbox 一键安装 / 升级脚本（Linux，需要 root）
#
#   curl -fsSL https://raw.githubusercontent.com/runify-dev/agent-sandbox/main/install.sh | sudo bash
#
# 可用环境变量覆盖默认值（sudo 需要用 sudo -E 或写在 sudo 后面，如 sudo VERSION=0.1.0 bash）：
#   INSTALL_DIR   安装目录，默认 /opt/agent-sandbox
#   DATA_DIR      沙箱数据目录，默认 $INSTALL_DIR/data
#   VERSION       镜像版本，默认 latest
#   SANDBOX_BIND  API 监听地址，默认 127.0.0.1（只允许本机访问）
#   SANDBOX_PORT  API 端口，默认 8090
#   MIRROR=aliyun 安装 Docker 时使用阿里云镜像源（国内服务器）
#   AGENT_SANDBOX_SKIP_PULL=1  不拉取镜像（离线安装：先用 docker load 导入镜像）
#   AGENT_SANDBOX_IMAGE_PREFIX 镜像仓库前缀，默认 ghcr.io/runify-dev/，可改为自建的镜像仓库
#   SEARXNG_IMAGE 网页搜索服务的镜像，默认 Docker Hub 上的 searxng/searxng，拉取慢时可换成镜像站（也可以写在 .env 里）
#
# 脚本只需要下载这一个文件，compose 配置和 SearXNG 配置内嵌在下面的 write_compose、write_searxng_settings 中。
#
# 重复执行即为升级：保留已有的 .env（包括 API key），拉取新镜像并重启服务。
set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/runify-dev/agent-sandbox/main"
INSTALL_DIR="${INSTALL_DIR:-/opt/agent-sandbox}"
DATA_DIR="${DATA_DIR:-$INSTALL_DIR/data}"
VERSION="${VERSION:-latest}"
SANDBOX_BIND="${SANDBOX_BIND:-127.0.0.1}"
SANDBOX_PORT="${SANDBOX_PORT:-8090}"
# 要和 write_compose 里 searxng 服务的默认镜像一致
SEARXNG_DEFAULT_IMAGE="searxng/searxng:2026.12.12-24d2ed53d"

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

if [ "$(id -u)" -ne 0 ] && [ -z "${AGENT_SANDBOX_ALLOW_NONROOT:-}" ]; then
  die "请使用 root 运行，例如：curl -fsSL $REPO_RAW/install.sh | sudo bash"
fi

# 1. Docker
if ! command -v docker >/dev/null 2>&1; then
  log "未检测到 Docker，开始安装"
  if [ "${MIRROR:-}" = "aliyun" ]; then
    curl -fsSL --retry 3 https://get.docker.com | sh -s -- --mirror Aliyun
  else
    curl -fsSL --retry 3 https://get.docker.com | sh
  fi
fi
if command -v systemctl >/dev/null 2>&1; then
  systemctl enable --now docker >/dev/null 2>&1 || true
fi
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

# 2. 目录与 compose 文件（每次安装 / 升级都覆盖，配置都在 .env 里）
log "安装目录 $INSTALL_DIR，数据目录 $DATA_DIR"
mkdir -p "$INSTALL_DIR" "$DATA_DIR"
write_compose() {
  cat <<'COMPOSE'
# 由 install.sh 生成，升级时会被覆盖；修改配置请编辑同目录的 .env
# 运行时镜像较大，服务第一次启动时如果本地没有会自动拉取，期间 /healthz 不可用
services:
  sandbox-server:
    image: ${AGENT_SANDBOX_IMAGE_PREFIX-ghcr.io/runify-dev/}agent-sandbox-server:${AGENT_SANDBOX_VERSION:-latest}
    restart: unless-stopped
    environment:
      SANDBOX_API_KEY: ${SANDBOX_API_KEY:?SANDBOX_API_KEY is required}
      SANDBOX_IMAGE: ${AGENT_SANDBOX_IMAGE_PREFIX-ghcr.io/runify-dev/}agent-sandbox-runtime:${AGENT_SANDBOX_VERSION:-latest}
      SANDBOX_DATA_ROOT: ${SANDBOX_DATA_ROOT:?SANDBOX_DATA_ROOT is required}
      SANDBOX_NETWORK: ${SANDBOX_NETWORK:-proxy}
      SANDBOX_EGRESS_ALLOWLIST: ${SANDBOX_EGRESS_ALLOWLIST:-pypi.org,files.pythonhosted.org,registry.npmjs.org}
      SANDBOX_EGRESS_PRIVATE_CIDRS: ${SANDBOX_EGRESS_PRIVATE_CIDRS:-}
      SANDBOX_EGRESS_PORTS: ${SANDBOX_EGRESS_PORTS:-80,443}
      # 用户可以自己批准开通的范围（业务后端调 PUT /v1/scopes/{scope}/egress/{domain}），逗号分隔：*、example.com、*.example.com、IP、CIDR；为空时不能
      SANDBOX_EGRESS_APPROVABLE: ${SANDBOX_EGRESS_APPROVABLE:-}
      SANDBOX_EGRESS_GRANT_TTL: ${SANDBOX_EGRESS_GRANT_TTL:-720h}
      SANDBOX_EGRESS_GRANT_MAX_TTL: ${SANDBOX_EGRESS_GRANT_MAX_TTL:-720h}
      # 8888=searxng:8080 是给 websearch 用的搜索服务，自己配数据库等转发时把它一起写上
      SANDBOX_TCP_FORWARDS: ${SANDBOX_TCP_FORWARDS:-8888=searxng:8080}
      SANDBOX_PIP_INDEX_URL: ${SANDBOX_PIP_INDEX_URL:-}
      SANDBOX_NPM_REGISTRY: ${SANDBOX_NPM_REGISTRY:-}
      SANDBOX_SECRET_KEY: ${SANDBOX_SECRET_KEY:-}
      SANDBOX_RUNTIME: ${SANDBOX_RUNTIME:-}
      SANDBOX_MEMORY_MB: ${SANDBOX_MEMORY_MB:-1024}
      SANDBOX_CPUS: ${SANDBOX_CPUS:-1.0}
      SANDBOX_MAX_SESSIONS: ${SANDBOX_MAX_SESSIONS:-100}
      SANDBOX_MAX_TIMEOUT: ${SANDBOX_MAX_TIMEOUT:-600}
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      # 挂载源路径由宿主机上的 dockerd 解析，所以服务容器内外的路径必须一致
      - ${SANDBOX_DATA_ROOT}:${SANDBOX_DATA_ROOT}
    networks:
      default: {}
      egress:
        aliases: [sandbox-egress-proxy]
    ports:
      - "${SANDBOX_BIND:-127.0.0.1}:${SANDBOX_PORT:-8090}:8090"
    logging:
      driver: json-file
      options:
        max-size: 50m
        max-file: "3"

  # 网页搜索（沙箱里的 websearch 命令用）：沙箱经上面的 TCP 转发访问，不暴露端口。
  # .env 里 COMPOSE_PROFILES 含 search 时启动；配置在同目录的 searxng/settings.yml
  searxng:
    image: ${SEARXNG_IMAGE:-searxng/searxng:2026.12.12-24d2ed53d}
    profiles: ["search"]
    restart: unless-stopped
    environment:
      SEARXNG_SECRET: ${SEARXNG_SECRET:-}
    volumes:
      - ./searxng/settings.yml:/etc/searxng/settings.yml:ro
    logging:
      driver: json-file
      options:
        max-size: 20m
        max-file: "3"

networks:
  egress:
    name: agent-sandbox-egress
    internal: true
COMPOSE
}
write_compose >"$INSTALL_DIR/docker-compose.yml"

# SearXNG 配置：和仓库里的 searxng/settings.yml 相同。管理员可能改过（启用哪些搜索引擎），已有时不覆盖
write_searxng_settings() {
  cat <<'SEARXNG'
# SearXNG 配置：给沙箱里的 websearch 命令用（见 README「网页搜索」）。
# 在官方默认配置（searx/settings.yml）的基础上只改下面这些，其余保持默认。
# 改完执行 docker compose up -d searxng 生效。
use_default_settings:
  engines:
    # 只留这些通用网页搜索引擎。默认配置里还有几十个小众引擎，结果噪音大、拖慢响应。
    # 国内的服务器上 google、duckduckgo、brave、startpage、mojeek 多半连不上，SearXNG 会在 request_timeout 后跳过它们，
    # 不影响结果，只是每次搜索多等这么久；确定连不上可以从这里删掉
    keep_only:
      - bing
      - baidu
      - sogou
      - 360search
      - google
      - duckduckgo
      - brave
      - startpage
      - mojeek
      - wikipedia

general:
  instance_name: agent-sandbox search

search:
  # websearch 用 JSON 接口
  formats: [html, json]
  safe_search: 0
  autocomplete: ""

server:
  # 只在沙箱服务的内部网络里用，不对外：不开限流（开了要另配 valkey，还会把沙箱当成机器人拦掉）、不代理图片
  limiter: false
  public_instance: false
  image_proxy: false
  # secret_key 由 docker-compose.yml 里的 SEARXNG_SECRET 覆盖

outgoing:
  # 每个搜索引擎最多等几秒。连不上的引擎会拖到这个时间才被跳过
  request_timeout: 4.0
  max_request_timeout: 8.0

engines:
  # 下面几个在默认配置里是关着的，这里打开
  - name: bing
    disabled: false
  - name: baidu
    disabled: false
  - name: sogou
    disabled: false
  - name: 360search
    disabled: false
  - name: google
    disabled: false
SEARXNG
}
mkdir -p "$INSTALL_DIR/searxng"
if [ ! -f "$INSTALL_DIR/searxng/settings.yml" ]; then
  write_searxng_settings >"$INSTALL_DIR/searxng/settings.yml"
fi

# 3. 配置：已有 .env 时只更新版本，其余保持不变
ENV_FILE="$INSTALL_DIR/.env"
if [ -f "$ENV_FILE" ]; then
  log "保留已有配置 $ENV_FILE"
  if grep -q '^AGENT_SANDBOX_VERSION=' "$ENV_FILE"; then
    sed -i.bak "s/^AGENT_SANDBOX_VERSION=.*/AGENT_SANDBOX_VERSION=$VERSION/" "$ENV_FILE" && rm -f "$ENV_FILE.bak"
  else
    echo "AGENT_SANDBOX_VERSION=$VERSION" >>"$ENV_FILE"
  fi
  # 旧版本安装没有这个密钥：补上一个（之前不能保存 secret，不存在需要用旧密钥解密的数据）
  if ! grep -q '^SANDBOX_SECRET_KEY=' "$ENV_FILE"; then
    echo "SANDBOX_SECRET_KEY=$(head -c 32 /dev/urandom | base64 | tr -d '\n')" >>"$ENV_FILE"
  fi
  # 旧版本没有网页搜索：补上 SearXNG 的密钥；没写过 COMPOSE_PROFILES 时打开搜索
  # （离线包里带了 SearXNG 镜像；镜像不在时下面会跳过它，不影响沙箱服务）
  if ! grep -q '^SEARXNG_SECRET=' "$ENV_FILE"; then
    echo "SEARXNG_SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')" >>"$ENV_FILE"
  fi
  if ! grep -q '^COMPOSE_PROFILES=' "$ENV_FILE"; then
    printf '# 网页搜索服务 SearXNG（websearch 命令用），不要时改成空\nCOMPOSE_PROFILES=search\n' >>"$ENV_FILE"
  fi
else
  log "生成配置 $ENV_FILE"
  umask 077
  cat >"$ENV_FILE" <<EOF
SANDBOX_API_KEY=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
# 加密 secret 环境变量的密钥，丢失后已保存的 secret 无法解密，需要重新填写
SANDBOX_SECRET_KEY=$(head -c 32 /dev/urandom | base64 | tr -d '\n')
SANDBOX_DATA_ROOT=$DATA_DIR
AGENT_SANDBOX_VERSION=$VERSION
SANDBOX_BIND=$SANDBOX_BIND
SANDBOX_PORT=$SANDBOX_PORT
# 白名单代理允许访问的域名，* 表示所有公网
SANDBOX_EGRESS_ALLOWLIST=pypi.org,files.pythonhosted.org,registry.npmjs.org
# 网页搜索服务 SearXNG（websearch 命令用），不要时改成空（服务器完全不能上网时它搜不到结果）
COMPOSE_PROFILES=search
SEARXNG_SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
EOF
fi
chmod 600 "$ENV_FILE"

# 4. 拉取镜像并启动
cd "$INSTALL_DIR"
set -a
# shellcheck source=/dev/null
. "$ENV_FILE"
set +a
RUNTIME_IMAGE="${AGENT_SANDBOX_IMAGE_PREFIX-ghcr.io/runify-dev/}agent-sandbox-runtime:${AGENT_SANDBOX_VERSION}"
SEARXNG_IMAGE="${SEARXNG_IMAGE:-$SEARXNG_DEFAULT_IMAGE}"
search_on() { case ",${COMPOSE_PROFILES:-}," in *,search,*) return 0 ;; *) return 1 ;; esac; }
if [ -z "${AGENT_SANDBOX_SKIP_PULL:-}" ]; then
  log "拉取镜像（运行时镜像约 3GB，首次需要一些时间）"
  "${COMPOSE[@]}" pull sandbox-server
  docker pull "$RUNTIME_IMAGE"
  if search_on; then
    docker pull "$SEARXNG_IMAGE" || true
  fi
fi
# 搜索服务是可选的：镜像没拉下来（国内访问 Docker Hub 慢、旧版离线包里没有）时这次先不启动它，不影响沙箱服务
if search_on && ! docker image inspect "$SEARXNG_IMAGE" >/dev/null 2>&1; then
  printf '\033[1;33mWARN:\033[0m 没有 %s 镜像，网页搜索（websearch）先不启动。可以在 .env 里设 SEARXNG_IMAGE 换成能拉到的镜像地址，或者 docker load 导入后重新执行本脚本\n' "$SEARXNG_IMAGE" >&2
  export COMPOSE_PROFILES=
fi
log "启动服务"
"${COMPOSE[@]}" up -d

# 5. 等待就绪
URL="http://127.0.0.1:${SANDBOX_PORT:-8090}/healthz"
for _ in $(seq 1 60); do
  if curl -sf "$URL" >/dev/null 2>&1; then
    log "安装完成"
    cat <<EOF

  API 地址:  http://${SANDBOX_BIND:-127.0.0.1}:${SANDBOX_PORT:-8090}
  API Key:   见 $ENV_FILE 中的 SANDBOX_API_KEY
  数据目录:  $DATA_DIR

  查看日志:  cd $INSTALL_DIR && ${COMPOSE[*]} logs -f
  修改配置:  编辑 $ENV_FILE 后执行 cd $INSTALL_DIR && ${COMPOSE[*]} up -d
  升级:      重新执行安装命令（可加 VERSION=x.y.z）
  卸载:      cd $INSTALL_DIR && ${COMPOSE[*]} down（数据目录需手动删除）

EOF
    exit 0
  fi
  sleep 2
done
"${COMPOSE[@]}" logs --tail 50
die "服务未能在 2 分钟内就绪，请检查上面的日志"
