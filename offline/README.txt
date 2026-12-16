Agent Sandbox @VERSION@ 离线安装包（linux/@ARCH@）

内容
  images.tar.gz        镜像：ghcr.io/runify-dev/agent-sandbox-server:@VERSION@
                             ghcr.io/runify-dev/agent-sandbox-runtime:@VERSION@
                             searxng/searxng（网页搜索服务，websearch 命令用）
  install.sh           同版本的安装脚本
  offline-install.sh   离线安装入口：校验 → docker load → 运行 install.sh（跳过拉取）
  SHA256SUMS           文件校验和

前提
  Linux @ARCH@，已安装 Docker 和 Docker Compose v2（离线环境无法自动安装 Docker）

安装 / 升级
  tar -xf agent-sandbox-offline-@VERSION@-linux-@ARCH@.tar
  cd agent-sandbox-offline-@VERSION@-linux-@ARCH@
  sudo ./offline-install.sh

  默认安装到 /opt/agent-sandbox，API 只监听 127.0.0.1:8090。
  对外开放：sudo SANDBOX_BIND=0.0.0.0 ./offline-install.sh
  重复执行即为升级，已有的 .env（包括 API key）会保留。

网页搜索
  默认启动 SearXNG（/opt/agent-sandbox/searxng/settings.yml 配置用哪些搜索引擎）。
  它要能上网才搜得到结果；服务器完全不能上网时，在 /opt/agent-sandbox/.env 里把
  COMPOSE_PROFILES=search 改成 COMPOSE_PROFILES= ，再执行
  cd /opt/agent-sandbox && docker compose --profile search rm -sf searxng

只导入镜像
  docker load -i images.tar.gz
