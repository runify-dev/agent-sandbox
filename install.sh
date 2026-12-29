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
#   SANDBOX_CPUS、SANDBOX_MEMORY_MB、SANDBOX_TCP_FORWARDS 等：.env 里的配置都可以这样传，会写进 .env（已有的值不覆盖）
#   SEARXNG_IMAGE 网页搜索服务的镜像，默认 Docker Hub 上的 searxng/searxng，拉取慢时可换成镜像站（也可以写在 .env 里）
#
# 脚本只需要下载这一个文件，compose 配置和 SearXNG 配置内嵌在下面的 write_compose、write_searxng_settings 中。
#
# 重复执行即为升级：保留已有的 .env（包括 API key），补上新版本增加的配置项（注释状态），拉取新镜像并重启服务。
set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/runify-dev/agent-sandbox/main"
INSTALL_DIR="${INSTALL_DIR:-/opt/agent-sandbox}"
# 升级时以 .env 里的数据目录为准
if [ -f "$INSTALL_DIR/.env" ]; then
  old_data="$(sed -n 's/^SANDBOX_DATA_ROOT=//p' "$INSTALL_DIR/.env" | tail -1 | tr -d "\"'")"
  if [ -n "$old_data" ]; then
    [ -z "${DATA_DIR:-}" ] || [ "$DATA_DIR" = "$old_data" ] || echo "WARN: 忽略 DATA_DIR=$DATA_DIR，沿用 .env 里的 $old_data" >&2
    DATA_DIR="$old_data"
  fi
fi
DATA_DIR="${DATA_DIR:-$INSTALL_DIR/data}"
VERSION="${VERSION:-latest}"
GIVEN_BIND="${SANDBOX_BIND:-}"
GIVEN_PORT="${SANDBOX_PORT:-}"
SANDBOX_BIND="${SANDBOX_BIND:-127.0.0.1}"
SANDBOX_PORT="${SANDBOX_PORT:-8090}"
# 要和 write_compose 里 searxng 服务的默认镜像一致
SEARXNG_DEFAULT_IMAGE="searxng/searxng:2026.12.12-24d2ed53d"

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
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
      SANDBOX_DEFAULT_TIMEOUT: ${SANDBOX_DEFAULT_TIMEOUT:-60}
      SANDBOX_MAX_TIMEOUT: ${SANDBOX_MAX_TIMEOUT:-600}
      SANDBOX_IDLE_TTL: ${SANDBOX_IDLE_TTL:-10m}
      SANDBOX_PIDS_LIMIT: ${SANDBOX_PIDS_LIMIT:-256}
      SANDBOX_TMP_MB: ${SANDBOX_TMP_MB:-512}
      SANDBOX_MAX_OUTPUT_KB: ${SANDBOX_MAX_OUTPUT_KB:-1024}
      SANDBOX_MAX_UPLOAD_MB: ${SANDBOX_MAX_UPLOAD_MB:-2048}
      SANDBOX_JOURNAL_MAX_KB: ${SANDBOX_JOURNAL_MAX_KB:-5120}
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

# 3. 配置：已有 .env 时更新版本、补上缺少的配置项，已有的值保持不变
ENV_FILE="$INSTALL_DIR/.env"
# 可选配置：每段是几行说明加一行「变量=默认值」，段之间空一行。默认值要和 write_compose 里的一致（install_test.go 会检查）
env_options() {
  cat <<'OPTIONS'
# 每个沙箱容器的 CPU 核数上限。扫描件识别、配音、视频渲染时 1 核偏慢，建议 2～4
SANDBOX_CPUS=1.0

# 每个沙箱容器的内存上限（MB）
SANDBOX_MEMORY_MB=1024

# 同时存在的沙箱容器上限，按服务器内存估算：容器数 × SANDBOX_MEMORY_MB
SANDBOX_MAX_SESSIONS=100

# 沙箱空闲多久后回收（文件会保留）
SANDBOX_IDLE_TTL=10m

# 每个沙箱容器的进程数上限
SANDBOX_PIDS_LIMIT=256

# 沙箱里 /tmp 的大小（MB），占用算在内存上限里
SANDBOX_TMP_MB=512

# 一次执行的默认超时（秒），不能大于 SANDBOX_MAX_TIMEOUT
SANDBOX_DEFAULT_TIMEOUT=60

# 一次执行的最大超时（秒），处理视频、整本扫描件时可以调大
SANDBOX_MAX_TIMEOUT=600

# 单个上传文件的大小上限（MB）
SANDBOX_MAX_UPLOAD_MB=2048

# stdout、stderr 各自最多返回多少 KB
SANDBOX_MAX_OUTPUT_KB=1024

# 每个对话的命令日志大小上限（KB），0 表示不记录
SANDBOX_JOURNAL_MAX_KB=5120

# 沙箱网络：proxy 只能经白名单代理访问外网，none 完全断网（网页搜索、TCP 转发也不能用）
SANDBOX_NETWORK=proxy

# 允许访问的端口
SANDBOX_EGRESS_PORTS=80,443

# 允许访问的内网地址段，逗号分隔，如内部 pip 源、业务接口：10.1.2.3/32。内网域名还要加进 SANDBOX_EGRESS_ALLOWLIST
SANDBOX_EGRESS_PRIVATE_CIDRS=

# 用户可以自己批准开通的范围，逗号分隔：*、example.com、*.example.com、IP、CIDR；空表示不能自己批准
SANDBOX_EGRESS_APPROVABLE=

# 网络授权的默认有效期，不能大于 SANDBOX_EGRESS_GRANT_MAX_TTL
SANDBOX_EGRESS_GRANT_TTL=720h

# 网络授权有效期的上限
SANDBOX_EGRESS_GRANT_MAX_TTL=720h

# TCP 转发（连数据库用），格式 监听端口=目标主机:端口，逗号分隔。沙箱里连 sandbox-egress-proxy:监听端口。
# 8888=searxng:8080 是网页搜索用的，要保留，例如 8888=searxng:8080,5432=10.0.0.8:5432
SANDBOX_TCP_FORWARDS=8888=searxng:8080

# 沙箱里 pip 用的镜像源，离线环境填内部源。源的域名要加进 SANDBOX_EGRESS_ALLOWLIST，内网地址还要加进 SANDBOX_EGRESS_PRIVATE_CIDRS
SANDBOX_PIP_INDEX_URL=

# 沙箱里 npm 用的镜像源，放行方法同上
SANDBOX_NPM_REGISTRY=

# 设为 runsc 用 gVisor 加强隔离，宿主机要先装好 gVisor
SANDBOX_RUNTIME=

# 镜像仓库前缀，用自建仓库时改
AGENT_SANDBOX_IMAGE_PREFIX=ghcr.io/runify-dev/

# 网页搜索服务的镜像
SEARXNG_IMAGE=@SEARXNG@
OPTIONS
}
has_env() { grep -q "^[[:space:]]*$1=" "$ENV_FILE"; }
# 写成 docker compose 和 shell 都能读的形式
quote_env() {
  case "$1" in
    *[!A-Za-z0-9_./:,@%+=*-]*) printf "'%s'" "$1" ;;
    *) printf '%s' "$1" ;;
  esac
}
# 把 .env 里还没有的可选配置追加进去：安装时用环境变量传了值的直接生效，其余写成注释
add_env_options() {
  local line comment="" name def value title="$1"
  while IFS= read -r line; do
    case "$line" in
      '') comment="" ; continue ;;
      '#'*) comment="$comment$line"$'\n' ; continue ;;
    esac
    name="${line%%=*}"
    def="${line#*=}"
    [ "$def" != "@SEARXNG@" ] || def="$SEARXNG_DEFAULT_IMAGE"
    value="${!name:-}"
    if has_env "$name"; then
      [ -z "$value" ] || [ "$value" = "$(sed -n "s/^[[:space:]]*$name=//p" "$ENV_FILE" | tail -1 | tr -d "\"'")" ] \
        || warn "$name 沿用 $ENV_FILE 里已有的值，这次传的 $value 没有生效，要改请编辑这个文件"
    elif [ -n "$value" ] || { [ "$name" = AGENT_SANDBOX_IMAGE_PREFIX ] && [ -n "${!name+x}" ]; }; then
      [ -z "$title" ] || { printf '\n%s\n' "$title"; title=""; }
      printf '\n%s%s=%s\n' "$comment" "$name" "$(quote_env "$value")"
    elif ! grep -q "^[#[:space:]]*$name=" "$ENV_FILE"; then
      [ -z "$title" ] || { printf '\n%s\n' "$title"; title=""; }
      printf '\n%s#%s=%s\n' "$comment" "$name" "$def"
    fi
    comment=""
  done < <(env_options) >"$ENV_FILE.add"
  cat "$ENV_FILE.add" >>"$ENV_FILE"
  rm -f "$ENV_FILE.add"
}
if [ -f "$ENV_FILE" ]; then
  log "保留已有配置 $ENV_FILE"
  umask 077
  [ -z "$(tail -c 1 "$ENV_FILE")" ] || echo >>"$ENV_FILE"
  for kv in "SANDBOX_BIND=$GIVEN_BIND" "SANDBOX_PORT=$GIVEN_PORT"; do
    old="$(sed -n "s/^${kv%%=*}=//p" "$ENV_FILE" | tail -1)"
    if [ -n "${kv#*=}" ] && [ -n "$old" ] && [ "$old" != "${kv#*=}" ]; then
      warn "${kv%%=*} 沿用 $ENV_FILE 里的 $old，这次传的 ${kv#*=} 没有生效，要改请编辑这个文件"
    fi
  done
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
  add_env_options "# ---- 升级到 $VERSION 时补上的可选配置，去掉行首的 # 再改值 ----"
else
  log "生成配置 $ENV_FILE"
  umask 077
  cat >"$ENV_FILE" <<EOF
# Agent Sandbox 配置。改完要执行才生效：cd $INSTALL_DIR && ${COMPOSE[*]} up -d
# 升级时这个文件会保留

# 调用 API 的密钥，业务系统用请求头 X-API-Key 传；至少 16 位
SANDBOX_API_KEY=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')

# 加密 secret 环境变量的密钥。请另外备份：丢失后已保存的 secret 无法解密，需要重新填写
SANDBOX_SECRET_KEY=$(head -c 32 /dev/urandom | base64 | tr -d '\n')

# 沙箱数据目录（用户的文件都在这里）。改路径前先停服务，并把原目录的内容搬过去
SANDBOX_DATA_ROOT=$DATA_DIR

# 镜像版本，升级时自动更新
AGENT_SANDBOX_VERSION=$VERSION

# API 监听地址和端口。127.0.0.1 只允许本机访问；给其他机器用时改成 0.0.0.0 或本机内网 IP，并配好防火墙
SANDBOX_BIND=$SANDBOX_BIND
SANDBOX_PORT=$SANDBOX_PORT

# 沙箱允许访问的域名，逗号分隔，* 表示所有公网（内网地址要另外放行，见下面的 SANDBOX_EGRESS_PRIVATE_CIDRS）
SANDBOX_EGRESS_ALLOWLIST=$(quote_env "${SANDBOX_EGRESS_ALLOWLIST:-pypi.org,files.pythonhosted.org,registry.npmjs.org}")

# 网页搜索服务 SearXNG（websearch 命令用），不要时改成空（服务器完全不能上网时它搜不到结果）
COMPOSE_PROFILES=search
SEARXNG_SECRET=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
EOF
  add_env_options "# ---- 可选配置：下面都是默认值，要改时去掉行首的 # 再改 ----"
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
  printf '\033[1;33mWARN:\033[0m 没有 %s 镜像，网页搜索（websearch）先不启动。可以在 .env 里设 SEARXNG_IMAGE 换成能拉到的镜像地址，或者 docker load 导入后重新执行本脚本。不需要搜索时把 .env 里的 COMPOSE_PROFILES 改成空，否则以后执行 up -d 还会去拉这个镜像\n' "$SEARXNG_IMAGE" >&2
  export COMPOSE_PROFILES=
fi
log "启动服务"
"${COMPOSE[@]}" up -d

# 5. 等待就绪
# 只监听某个内网 IP 时，127.0.0.1 连不上
case "${SANDBOX_BIND:-127.0.0.1}" in
  0.0.0.0 | 127.0.0.1 | localhost | *:*) HOST=127.0.0.1 ;;
  *) HOST="$SANDBOX_BIND" ;;
esac
URL="http://$HOST:${SANDBOX_PORT:-8090}"
for _ in $(seq 1 60); do
  if curl -sf --noproxy '*' "$URL/healthz" >/dev/null 2>&1; then
    log "安装完成"
    case "${SANDBOX_BIND:-127.0.0.1}" in
      127.0.0.1 | localhost) ACCESS="只有本机能访问。要给其他机器用，把 .env 里的 SANDBOX_BIND 改成 0.0.0.0，并配好防火墙" ;;
      *) ACCESS="其他机器能访问。这个服务能控制本机的 Docker，请用防火墙只放行业务服务器" ;;
    esac
    if [ -n "${COMPOSE_PROFILES:-}" ]; then SEARCH="已启动，服务器要能上网才搜得到结果"; else SEARCH="没有启动"; fi
    if [ "${SANDBOX_NETWORK:-proxy}" = none ]; then NET="完全断网"; elif [ "${SANDBOX_EGRESS_ALLOWLIST:-}" = "*" ]; then NET="能访问所有公网，内网地址不能访问（除了 .env 里放行的）"; else NET="只能访问 ${SANDBOX_EGRESS_ALLOWLIST:-pypi.org,files.pythonhosted.org,registry.npmjs.org}"; fi
    cat <<EOF

  版本:      ${AGENT_SANDBOX_VERSION}
  API 地址:  http://${SANDBOX_BIND:-127.0.0.1}:${SANDBOX_PORT:-8090}
             $ACCESS
  API Key:   sudo grep '^SANDBOX_API_KEY=' $ENV_FILE
  数据目录:  ${SANDBOX_DATA_ROOT}
  每个沙箱:  ${SANDBOX_CPUS:-1.0} 核，${SANDBOX_MEMORY_MB:-1024}MB 内存，最多同时 ${SANDBOX_MAX_SESSIONS:-100} 个
  沙箱网络:  $NET
  网页搜索:  $SEARCH

  试一下（输出里有 hello 就正常，第一次要等容器启动）:
    curl -s --noproxy '*' $URL/v1/exec -H 'Content-Type: application/json' \\
      -H "X-API-Key: \$(sudo sed -n 's/^SANDBOX_API_KEY=//p' $ENV_FILE)" \\
      -d '{"scope":"test","language":"bash","code":"echo hello"}'

  常改的配置（都在 $ENV_FILE 里，每项有说明）:
    给其他机器调用    SANDBOX_BIND
    调大 CPU、内存    SANDBOX_CPUS、SANDBOX_MEMORY_MB
    放行外网域名      SANDBOX_EGRESS_ALLOWLIST
    访问内网接口      SANDBOX_EGRESS_PRIVATE_CIDRS（内网域名还要加进 SANDBOX_EGRESS_ALLOWLIST）
    连接数据库        SANDBOX_TCP_FORWARDS
    内部 pip、npm 源  SANDBOX_PIP_INDEX_URL、SANDBOX_NPM_REGISTRY

  请备份 $ENV_FILE：里面的 SANDBOX_SECRET_KEY 丢失后，已保存的密钥类变量无法解密

  查看日志:  cd $INSTALL_DIR && ${COMPOSE[*]} logs -f
  修改配置:  编辑 $ENV_FILE 后执行 cd $INSTALL_DIR && ${COMPOSE[*]} up -d
  升级:      重新执行安装命令（可加 VERSION=x.y.z）
  卸载:      cd $INSTALL_DIR && ${COMPOSE[*]} down（数据目录要手动删除）

EOF
    exit 0
  fi
  sleep 2
done
"${COMPOSE[@]}" logs --tail 50
die "服务未能在 2 分钟内就绪，请检查上面的日志"
