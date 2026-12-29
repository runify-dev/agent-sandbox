# 沙箱运行时镜像：Python 3.13 + Node.js 22 + ffmpeg + LibreOffice + LaTeX + Chromium（无界面）
FROM node:22-bookworm-slim AS node

# manim（内置技能 manim-skill 用的数学动画库）依赖的 manimpango、pycairo、moderngl 在 Python 3.13 下
# 没有预编译的 wheel（x86_64 和 arm64 都没有），在这个阶段编译好，运行时镜像里不留编译器和头文件
FROM python:3.13-slim-bookworm AS manim-wheels
ARG APT_MIRROR=
ARG PIP_INDEX_URL=
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|http://deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends gcc g++ pkg-config libcairo2-dev libpango1.0-dev libgl-dev \
    && rm -rf /var/lib/apt/lists/*
RUN pip wheel --no-deps ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} --wheel-dir /wheels \
        "manimpango>=0.6,<1" "pycairo>=1.13,<2" "moderngl>=5,<6"

FROM python:3.13-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 构建时可指定镜像源加速，例如：
#   --build-arg APT_MIRROR=https://mirrors.aliyun.com --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
#   --build-arg NPM_REGISTRY=https://registry.npmmirror.com
#   --build-arg PLAYWRIGHT_DOWNLOAD_HOST=https://registry.npmmirror.com/-/binary/playwright
ARG APT_MIRROR=
ARG PIP_INDEX_URL=
ARG NPM_REGISTRY=

RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|http://deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        ca-certificates \
        fonts-wqy-microhei \
        procps \
    && rm -rf /var/lib/apt/lists/*

# 办公文档相关的系统工具：
#   libreoffice  docx / xlsx / pptx 与 pdf 等格式互转（soffice --headless --convert-to）
#   poppler      pdf2image、pdftotext 依赖
#   pandoc       markdown / html / docx 互转（pypandoc 依赖）
#   tesseract    OCR，含简体中文
#   pango        weasyprint（HTML 转 PDF）依赖
#   qpdf         PDF 合并、拆分、加解密、修复（内置技能 pdf 用到）
#   librsvg2-bin rsvg-convert，把 SVG 渲染成 PNG（内置技能 svg-creation 用到）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-writer \
        libreoffice-calc \
        libreoffice-impress \
        poppler-utils \
        pandoc \
        tesseract-ocr \
        tesseract-ocr-chi-sim \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        fonts-wqy-zenhei \
        qpdf \
        librsvg2-bin \
    && rm -rf /var/lib/apt/lists/*

# LaTeX：manim 的公式（MathTex / Tex）要用它编译，再用 dvisvgm 转成矢量图。
# latex-extra 提供 manim 默认模板要的 standalone 宏包。
# xetex + lang-chinese（xeCJK / ctex，约 230MB）让公式里能直接写中文和 ≠ − × 这类 Unicode 符号：
# 模型很容易写出 MathTex(r"x=1，y=2")，只有 pdfLaTeX 时会编译失败，见下面的 manim-zh-tex。
# libpangocairo 是 manimpango 渲染文字要的运行库
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        texlive-latex-base \
        texlive-latex-extra \
        texlive-fonts-recommended \
        texlive-xetex \
        texlive-lang-chinese \
        dvisvgm \
        libpangocairo-1.0-0 \
    && rm -rf /var/lib/apt/lists/*

# 常用命令行工具与数据库客户端（git 走 HTTPS_PROXY，只支持 https 克隆，ssh 方式不可用）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        git \
        curl \
        wget \
        zip \
        unzip \
        jq \
        sqlite3 \
        postgresql-client \
        default-mysql-client \
        redis-tools \
    && rm -rf /var/lib/apt/lists/*

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# 内置技能（runtime/skills，改编自 Anthropic 的 document-skills）用到的 npm 包，装到全局目录：
#   docx       生成 Word（docx 技能）        pptxgenjs  生成 PPT（pptx 技能）
#   react / react-dom / react-icons / sharp  PPT 里的图标渲染成图片（pptx 技能）
#   pdf-lib    处理 PDF、填表单（pdf 技能的参考文档）
# 按大版本固定，避免上游改 API 让技能里的写法失效。NODE_PATH 让任何目录下的脚本都能 require 到它们
RUN npm install -g ${NPM_REGISTRY:+--registry=$NPM_REGISTRY} \
        docx@9 pptxgenjs@4 react@19 react-dom@19 react-icons@5 sharp@0.35 pdf-lib@1 \
    && npm cache clean --force \
    && rm -rf /root/.npm
ENV NODE_PATH=/usr/local/lib/node_modules

COPY requirements.txt /tmp/requirements.txt
RUN pip install ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} -r /tmp/requirements.txt && rm /tmp/requirements.txt

# manim：用上面编译好的 wheel，--only-binary 保证这三个包不会在这里退回源码编译（这里没有编译器）
COPY --from=manim-wheels /wheels /tmp/manim-wheels
RUN pip install ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} --find-links /tmp/manim-wheels \
        --only-binary manimpango,pycairo,moderngl "manim==0.22.*" \
    && rm -rf /tmp/manim-wheels \
    && manim --version

# manim-zh-tex：manim 插件，把 Tex / MathTex 的默认模板换成 xelatex + xeCJK（文泉驿），公式里的汉字自动包进 \text{}，
# 常见 Unicode 数学符号映射成 LaTeX 命令。另生成一份去掉竖排度量表的文泉驿字体给 LaTeX 用（dvisvgm 3.0.3 的 bug，
# 见 manim_zh_tex.py 开头）。manim-skill 的 test.sh 会检查公式里的中文有没有渲染出来、位置对不对
COPY manim-zh-tex/ /tmp/manim-zh-tex/
RUN sh /tmp/manim-zh-tex/install.sh && rm -rf /tmp/manim-zh-tex \
    && python3 -c "import manim; from manim import config; assert type(config.tex_template).__name__ == 'ZhTexTemplate'"

# 无界面浏览器：Playwright（Python）+ Chromium headless shell，给 webshot 命令和 agent 自己的脚本用，
# 截图检查 HTML 仪表盘、大屏、网页、交互图表，HTML 转 PDF。沙箱本身不能随便联网，浏览器实际只能打开本地文件和 localhost。
# - 只装 headless shell 和它要用的几个库，不用 playwright 的 --with-deps（会多装 xvfb、X server 和一批用不上的字体）；
#   fonts-liberation 与 Arial / Times 等宽，fonts-noto-color-emoji 显示 emoji，中文用前面装的文泉驿
# - Playwright 自带一份约 150MB 的 Node.js，镜像里已经有 Node 22：用 PLAYWRIGHT_NODEJS_PATH 指过去，删掉自带的
# - 浏览器下载慢时用 --build-arg PLAYWRIGHT_DOWNLOAD_HOST 换成镜像站
ARG PLAYWRIGHT_DOWNLOAD_HOST=
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    PLAYWRIGHT_NODEJS_PATH=/usr/local/bin/node
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 libxcomposite1 libxdamage1 \
        fonts-liberation fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/* \
    && pip install ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} "playwright==1.66.*" \
    && rm -f "$(python3 -c 'import os, playwright; print(os.path.dirname(playwright.__file__))')/driver/node" \
    && if [ -z "$PLAYWRIGHT_DOWNLOAD_HOST" ]; then unset PLAYWRIGHT_DOWNLOAD_HOST; fi \
    && playwright install --only-shell chromium \
    && chmod -R a+rX /opt/ms-playwright

# webshot：用上面的浏览器给本地 HTML 截图或导出 PDF，并报出页面脚本错误、拦下外网请求（runtime/webshot/webshot.py）。
# 和 ctx 一样装成模块 + 命令，命令用 -I 隔离模式运行
COPY webshot/webshot.py /tmp/webshot.py
RUN install -m 644 /tmp/webshot.py "$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/webshot.py" \
    && rm /tmp/webshot.py \
    && printf '#!/bin/sh\nexec python3 -I -m webshot "$@"\n' > /usr/local/bin/webshot \
    && chmod 755 /usr/local/bin/webshot \
    && webshot --help >/dev/null

# 离线配音（manim-skill 的 tools/tts-generate.py 用）：sherpa-onnx 运行 Kokoro v1.1-zh 全精度模型，
# 100 个中文音色、能读中英混排，不依赖 PyTorch，运行时不联网。sherpa-onnx 自带 onnxruntime，有 x86_64 和 arm64 的 wheel
RUN pip install ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} "sherpa-onnx==1.12.*" \
    && python3 -c "import sherpa_onnx"

# 模型来自 Hugging Face 的 csukuangfj/kokoro-multi-lang-v1_1（sherpa-onnx 官方打包，Apache 2.0），约 430MB。
# 固定在一个 commit，按 models/kokoro-multi-lang-v1_1.sha256 逐个文件校验，任何一个不一致构建就失败。
# 访问 Hugging Face 慢时，可以用 --build-arg KOKORO_BASE_URL=... 换成目录结构相同的镜像站或本地 HTTP 服务（校验照样进行）
ARG KOKORO_BASE_URL=https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1/resolve/423bfb9ccd6a66115a76602a9630ffea265ae176
COPY models/ /tmp/models/
RUN python3 /tmp/models/fetch-model.py /tmp/models/kokoro-multi-lang-v1_1.sha256 "$KOKORO_BASE_URL" /opt/models/kokoro-multi-lang-v1_1 \
    && chmod -R a+rX /opt/models \
    && rm -rf /tmp/models

# flipbook（内置技能 story-video 用的逐帧动画渲染器，liustack/flipbook，MIT）：把 HTML 动画逐帧截图成 MP4，渲染前检查画面确定性、文字和故事结构。
# - 固定 0.9.0。它锁定的 playwright-core 1.63 要另一版 Chromium（又一个约 280MB）：用 npm overrides 换成和上面 Python Playwright
#   同版本的 playwright-core，flipbook 就直接用 /opt/ms-playwright 里那个 headless shell
# - 缓存目录 FLIPBOOK_CACHE_DIR=/opt/flipbook：browsers 链到 /opt/ms-playwright；fonts 是 flipbook 只允许用的三套中文字体
#   （思源宋体 Noto Serif SC、霞鹜文楷、缝合像素体，都是 OFL，约 51MB），构建时由 flipbook 自己下载并按 sha256 校验，运行时只读、不联网
# - flipbook 0.9 用了 ffmpeg 6 才有的 ebur128=framelog=quiet，Debian 12 的 ffmpeg 5.1 不认识：/usr/local/bin/flipbook 是个启动脚本，
#   把 /opt/flipbook/bin 里的 ffmpeg 兼容层（flipbook/ffmpeg，只改写这一个参数）放在 PATH 最前面
# - 下载字体的同时对 flipbook/smoke/ 里的小作品跑一次 check（启动浏览器、确定性检查、文字检查），不通过则构建失败
# - 访问 GitHub 慢时用 --build-arg FLIPBOOK_FONT_BASE_URL=<地址> 指向存有同名字体文件的目录（NotoSerifSC-wght.ttf、
#   LXGWWenKai-Regular.ttf、fusion-pixel-12px-proportional-zh_hans.otf.woff2），校验照样进行
ARG FLIPBOOK_FONT_BASE_URL=
ENV FLIPBOOK_CACHE_DIR=/opt/flipbook
COPY flipbook/ /tmp/flipbook/
RUN set -e; \
    pv=$(pip show playwright | awk '/^Version:/ { print $2 }'); \
    mkdir -p /opt/flipbook/app /opt/flipbook/bin; cd /opt/flipbook/app; \
    printf '{"private": true, "dependencies": {"@liustack/flipbook": "0.9.0"}, "overrides": {"playwright-core": "%s"}}\n' "$pv" > package.json; \
    npm install --omit=dev --no-audit --no-fund ${NPM_REGISTRY:+--registry=$NPM_REGISTRY}; \
    npm cache clean --force; rm -rf /root/.npm; \
    install -m 755 /tmp/flipbook/ffmpeg /opt/flipbook/bin/ffmpeg; \
    install -m 755 /tmp/flipbook/flipbook /usr/local/bin/flipbook; \
    ln -s /opt/ms-playwright /opt/flipbook/browsers; \
    if [ -z "$FLIPBOOK_FONT_BASE_URL" ]; then unset FLIPBOOK_FONT_BASE_URL; fi; \
    flipbook check /tmp/flipbook/smoke > /tmp/flipbook/check.json 2>&1 || { cat /tmp/flipbook/check.json; exit 1; }; \
    flipbook doctor --json > /tmp/flipbook/doctor.json || true; \
    node -e ' \
      const d = require("/tmp/flipbook/doctor.json"); \
      const missing = d.cache.fonts.filter((f) => !f.present).map((f) => f.family); \
      if (!d.ok || !d.launch.ok || missing.length) { console.error(JSON.stringify(d, null, 2)); process.exit(1); }'; \
    rm -rf /tmp/flipbook; chmod -R a+rX /opt/flipbook; \
    flipbook --version

# 扫描件和图片的文字识别（内置技能 doc-ingest 用）：RapidOCR 用 ONNX Runtime 运行 PaddleOCR 的 PP-OCRv6 模型，都是 Apache 2.0。
# 版本固定：检测、识别模型（约 30MB）就在 wheel 里，不另外下载，运行时不联网。
# ORT_DISABLE_TELEMETRY：新版 ONNX Runtime 在 Linux 上也会上报使用数据，关掉
ENV ORT_DISABLE_TELEMETRY=1
RUN pip install ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} "rapidocr==3.10.1" onnxruntime \
    && python3 -c "import numpy; from rapidocr import RapidOCR; RapidOCR()(numpy.full((64, 200, 3), 255, 'uint8'))"

# 联网搜索和读网页（内置技能 web-research）：
# - websearch：调用和沙箱服务一起部署的 SearXNG（docker-compose 里的 searxng 服务，经 TCP 转发访问），只用 httpx
# - webfetch：crawl4ai（unclecode/crawl4ai，Apache-2.0）用无界面 Chromium 打开网页，正文转 Markdown。
#   它要求 playwright>=1.64，和上面的 1.66 兼容，所以直接用 /opt/ms-playwright 里的 headless shell，不跑 crawl4ai-setup 再下一份浏览器；
#   同时固定 playwright 版本，避免被它的依赖升级。它还会装 patchright（Playwright 的反检测分支），自带的 Node.js 驱动删掉，
#   和 Playwright 一样用 PLAYWRIGHT_NODEJS_PATH 指向镜像里的 Node
# 放在镜像靠后的位置：改这里不会让前面配音模型、flipbook 字体这些下载慢的层重建
# - CRAWL4AI_NO_CLOUD_NOTICE：不打印 crawl4ai 云服务的广告横幅（agent 自己写脚本用 crawl4ai 时也不会看到）
ENV CRAWL4AI_NO_CLOUD_NOTICE=1
RUN pip install ${PIP_INDEX_URL:+--index-url $PIP_INDEX_URL} "crawl4ai==0.9.6" "playwright==1.66.*" \
    && rm -f "$(python3 -c 'import os, patchright; print(os.path.dirname(patchright.__file__))')/driver/node" \
    && python3 -c "import crawl4ai, patchright"
COPY webtools/ /tmp/webtools/
RUN set -e; site=$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])'); \
    for n in websearch webfetch; do \
        install -m 644 "/tmp/webtools/$n.py" "$site/$n.py"; \
        printf '#!/bin/sh\nexec python3 -I -m %s "$@"\n' "$n" > "/usr/local/bin/$n"; \
        chmod 755 "/usr/local/bin/$n"; \
        "$n" --help >/dev/null; \
    done; \
    rm -rf /tmp/webtools

# HyperFrames（内置技能 promo-video 用的 HTML 视频渲染器，heygen-com/hyperframes，Apache-2.0）和 GSAP 3（动画库，GreenSock 的 Standard 'no charge' license，免费、可商用，条款见 https://gsap.com/standard-license）：
# - 固定 hyperframes 0.10.46、gsap 3.15.0，装在 /opt/hyperframes/app。不另下浏览器：promo-video 命令把 HYPERFRAMES_BROWSER_PATH
#   指向 /opt/ms-playwright 里的 headless shell；没有 GPU 时 WebGL 走 Chromium 自带的 SwiftShader 软件渲染
# - 关掉遥测（DO_NOT_TRACK 也让其他遵守它的工具不上报）、更新检查、自动安装和技能同步：沙箱断网或只走白名单代理
ENV DO_NOT_TRACK=1 HYPERFRAMES_NO_TELEMETRY=1 HYPERFRAMES_NO_UPDATE_CHECK=1 HYPERFRAMES_NO_AUTO_INSTALL=1 HYPERFRAMES_SKIP_SKILLS=1
RUN set -e; mkdir -p /opt/hyperframes/app; cd /opt/hyperframes/app; \
    printf '{"private": true, "dependencies": {"hyperframes": "0.10.46", "gsap": "3.15.0"}}\n' > package.json; \
    npm install --omit=dev --no-audit --no-fund ${NPM_REGISTRY:+--registry=$NPM_REGISTRY}; \
    npm cache clean --force; rm -rf /root/.npm; chmod -R a+rX /opt/hyperframes; \
    test -f node_modules/gsap/dist/gsap.min.js; \
    node_modules/.bin/hyperframes --version

# matplotlib 默认字体不支持中文，图表里的中文会显示成方块
RUN printf 'font.sans-serif: WenQuanYi Micro Hei, DejaVu Sans\naxes.unicode_minus: False\n' > /etc/matplotlibrc
ENV MATPLOTLIBRC=/etc/matplotlibrc

# 工作目录是宿主机挂载的，属主可能和沙箱用户对不上，git 会报 dubious ownership；
# 沙箱里只有一个用户，信任所有目录。默认提交身份避免 git commit 因缺少 user.name 失败
RUN git config --system --add safe.directory '*' \
    && git config --system user.name sandbox \
    && git config --system user.email sandbox@localhost \
    && git config --system init.defaultBranch main

# ctx：上下文工具（docs/ctx.md）。装成 Python 模块（import ctx）和命令 ctx；
# 命令用 -I 隔离模式运行，对话目录或 /opt/user/.local 里同名的 ctx.py 不会被误加载
COPY ctx/ctx.py /tmp/ctx.py
RUN install -m 644 /tmp/ctx.py "$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')/ctx.py" \
    && rm /tmp/ctx.py \
    && printf '#!/bin/sh\nexec python3 -I -m ctx "$@"\n' > /usr/local/bin/ctx \
    && chmod 755 /usr/local/bin/ctx \
    && ctx --help >/dev/null

# 内置技能（runtime/skills/<技能名>/，格式和用户技能相同，来源见 runtime/skills/README.md）：放在 /opt/skills，只读。
# 模型用 ctx skills 列出和搜索技能，靠的是每个 SKILL.md 的 frontmatter（name、description），
# 所以先用 ctx skills --check 严格检查：缺 SKILL.md、缺 name / description、name 和目录名不一致都构建失败。
# 有 run.sh 的技能装成同名命令放进 /usr/local/bin：在 PATH 的前面，/opt/user/bin 里的同名文件覆盖不了；
# 和已有命令同名时构建失败。新增技能只要在 runtime/skills 下建目录，不用改这里
COPY skills/ /opt/skills/
RUN set -e; chmod -R a+rX,go-w /opt/skills; \
    ctx skills --check /opt/skills; \
    for d in /opt/skills/*/; do \
        n=$(basename "$d"); \
        if [ -f "$d/run.sh" ]; then \
            if command -v "$n" >/dev/null; then echo "技能 $n 和已有命令 $(command -v "$n") 同名" >&2; exit 1; fi; \
            chmod 755 "$d/run.sh"; \
            ln -s "${d}run.sh" "/usr/local/bin/$n"; \
        fi; \
    done
RUN groupadd -g 1000 sandbox \
    && useradd -u 1000 -g 1000 -M -d /tmp -s /bin/bash sandbox \
    && mkdir -p /opt/workspace /opt/user \
    && chown 1000:1000 /opt/workspace /opt/user

# 根文件系统是只读的：HOME 和各种缓存放 /tmp(tmpfs)。
# /opt/workspace 是当前对话的目录，/opt/user 是用户长期空间：
# /opt/user/bin 放用户的命令（技能脚本、上传的工具），所有对话共用；
# pip install --user 装到用户空间，所有对话共用；npm install 装到当前对话目录。
# 这些可写目录都放在 PATH 末尾：只能新增命令，不能覆盖系统命令（python3、ls 等），
# 避免某个对话写进去的同名文件劫持这个用户以后的所有对话
ENV HOME=/tmp \
    MPLCONFIGDIR=/tmp/.matplotlib \
    NPM_CONFIG_CACHE=/tmp/.npm \
    PYTHONUSERBASE=/opt/user/.local \
    PATH=$PATH:/opt/user/bin:/opt/user/.local/bin:/opt/workspace/node_modules/.bin

WORKDIR /opt/workspace
USER 1000:1000

# 用沙箱用户和运行时的环境变量跑每个内置技能的 test.sh，失败则构建失败
RUN set -e; for d in /opt/skills/*/; do \
        n=$(basename "$d"); \
        if [ -f "$d/run.sh" ]; then "$n" --help >/dev/null; fi; \
        if [ -f "$d/test.sh" ]; then sh "$d/test.sh"; fi; \
    done
CMD ["sleep", "infinity"]
