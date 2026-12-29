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
  重复执行即为升级，已有的 .env（包括 API key）会保留，新版本增加的配置项以注释形式补在末尾。

安装后
  屏幕上会显示 API 地址、查看 API Key 的命令和一条测试命令。
  API Key：sudo grep '^SANDBOX_API_KEY=' /opt/agent-sandbox/.env

修改配置
  所有配置都在 /opt/agent-sandbox/.env，每项都有说明；带 # 的是默认值，要改时去掉 # 再改。
  改完执行：cd /opt/agent-sandbox && sudo docker compose up -d
  （Compose 是独立命令时用 docker-compose up -d）

  常改的：
    SANDBOX_BIND                    API 监听地址，给其他机器调用时改成 0.0.0.0 并配好防火墙
    SANDBOX_CPUS、SANDBOX_MEMORY_MB  每个沙箱的 CPU 和内存，识别扫描件、做视频时建议 2～4 核
    SANDBOX_EGRESS_ALLOWLIST        沙箱能访问的域名
    SANDBOX_EGRESS_PRIVATE_CIDRS    沙箱能访问的内网地址段
    SANDBOX_TCP_FORWARDS            连接数据库，要保留 8888=searxng:8080
    SANDBOX_PIP_INDEX_URL、SANDBOX_NPM_REGISTRY  内部 pip、npm 源

  第一次安装时也可以直接传，会写进 .env：
    sudo SANDBOX_BIND=0.0.0.0 SANDBOX_CPUS=2 ./offline-install.sh

  请备份 .env：SANDBOX_SECRET_KEY 丢失后，已保存的密钥类变量无法解密。

网页搜索
  默认启动 SearXNG（/opt/agent-sandbox/searxng/settings.yml 配置用哪些搜索引擎）。
  它要能上网才搜得到结果；服务器完全不能上网时，在 /opt/agent-sandbox/.env 里把
  COMPOSE_PROFILES=search 改成 COMPOSE_PROFILES= ，再执行
  cd /opt/agent-sandbox && docker compose --profile search rm -sf searxng

只导入镜像
  docker load -i images.tar.gz
