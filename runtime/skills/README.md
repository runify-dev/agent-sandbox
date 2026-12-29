# 内置技能

这里的每个目录是一个内置技能，构建镜像时复制到 `/opt/skills/`（只读），模型用 `ctx skills --search` 搜到后读它的 `SKILL.md`。
规范见项目 README 的"内置技能"一节。

## 来源

`docx`、`xlsx`、`pptx`、`pdf`（document-skills）和 `slack-gif-creator`、`canvas-design`、`theme-factory` 改编自 Anthropic 的技能仓库：

- 仓库：https://github.com/anthropics/skills
- 版本：commit `c82f95bc9d46711013adb11f692bcd915f559ce0`
- 许可证：Apache License 2.0，每个技能目录里的 `LICENSE.txt` 是原文

`analyze`、`explore-data`、`statistical-analysis`、`data-visualization`、`build-dashboard`、`validate-data`（data 插件）和 `financial-statements`、`variance-analysis`（finance 插件）改编自 Anthropic 的 knowledge-work-plugins：

- 仓库：https://github.com/anthropics/knowledge-work-plugins（技能在 `data/skills/`、`finance/skills/`）
- 版本：commit `f25a35d97b8f776bae5361a19172c4d23b7694d6`
- 许可证：Apache License 2.0，每个技能目录里的 `LICENSE.txt` 是原文
- `build-dashboard/assets/` 里的 Chart.js 4.5.1、chartjs-adapter-date-fns 3.0.0（内含 date-fns）来自 npm，MIT，许可证原文在同目录；与上游模板里 jsdelivr 链接的 SRI 哈希逐字节一致

`svg-creation` 改编自社区仓库 dvy1987/agent-loom：

- 仓库：https://github.com/dvy1987/agent-loom（技能在 `.agents/skills/svg-creation/`）
- 版本：commit `54960e6b73986113709765f8515650589be64198`
- 许可证：MIT，`svg-creation/LICENSE.txt` 是原文

`manim-skill` 改编自社区仓库 Yusuke710/manim-skill：

- 仓库：https://github.com/Yusuke710/manim-skill（技能在 `skills/manim-skill/`）
- 版本：commit `a0048d9e265499038f34a9aa58ff16d306b5034c`
- 许可证：MIT，`manim-skill/LICENSE.txt` 是原文

`story-video` 是 agent-sandbox 自己写的（SKILL.md、`run.sh`、`tools/voice.py`、`template/`（含绘图工具箱 `storykit.js`）、`reference/`、`examples/three-little-pigs/`、`test.sh`），没有上游。它用到的第三方组件：

- 渲染器 flipbook：https://github.com/liustack/flipbook ，npm 包 `@liustack/flipbook` 0.9.0，MIT。装在镜像的 `/opt/flipbook/app`，它自带的英文参考文档（`node_modules/@liustack/flipbook/skills/flipbook/references/`）由 SKILL.md 引用，没有复制进本仓库。`runtime/flipbook/ffmpeg` 是兼容层：flipbook 0.9 测响度用了 ffmpeg 6 才有的 `ebur128=framelog=quiet`，镜像里 Debian 12 的 ffmpeg 5.1 不认识，换成等价的 `framelog=-8`
- flipbook 允许的三套字体：思源宋体 Noto Serif SC（OFL）、霞鹜文楷 LXGW WenKai（OFL）、缝合像素体 Fusion Pixel 12px（OFL），构建时由 flipbook 下载并校验
- 配音：复用 manim-skill 的 `tools/tts-generate.py` 和预装的 Kokoro 模型（见下文）

升级 flipbook：改 Dockerfile 里的版本号，读一遍新版的 `skills/flipbook/references/` 有没有改规则或命令（SKILL.md 里引用了 `story.md`、`rules.md`、`troubleshooting.md` 等），看 ffmpeg 兼容层还需不需要，然后构建镜像跑 `story-video/test.sh`（它会渲染模板作品、检查示例《三只小猪》）。

`promo-video` 是 agent-sandbox 自己写的（SKILL.md、`run.sh`、`tools/music.py`（配乐和音效合成）、`tools/review.py`（审片素材和客观检查）、`template/`（一支 40 秒发布片：五个场景、WebGL 背景着色器 `assets/js/bg.js`、`audio/cues.json`，品牌换成了虚构的 Nova，Logo 是自己画的占位 SVG）、`test.sh`），没有上游。它用到的第三方组件：

- 渲染器 HyperFrames：https://github.com/heygen-com/hyperframes ，npm 包 `hyperframes` 0.10.46，Apache-2.0。装在镜像的 `/opt/hyperframes/app`，用 `/opt/ms-playwright` 里的 Chromium headless shell（不另下浏览器），没有 GPU 时 WebGL 走 SwiftShader 软件渲染。遥测、更新检查、自动安装都用环境变量关掉了。它自带的英文参考文档（`node_modules/hyperframes/dist/skills/hyperframes/references/`）由 SKILL.md 引用，没有复制进本仓库
- 动画库 GSAP：npm 包 `gsap` 3.15.0，GreenSock 的 Standard "no charge" license（免费、可商用，条款 https://gsap.com/standard-license ）。`promo-video new` 从 `/opt/hyperframes/app/node_modules/gsap/dist/gsap.min.js` 复制进作品，本仓库不带副本
- 西文字体 Outfit（OFL）：`promo-video new` 从 canvas-design 技能的 `canvas-fonts/` 复制进作品；中文用镜像里的文泉驿微米黑

升级 HyperFrames：改 Dockerfile 里的版本号，读一遍新版 `references/` 里 SKILL.md 引用的几篇（`spec.md`、`motion.md`、`look.md`、`sound.md`、`review.md`）有没有改规则，确认关遥测和更新检查的环境变量（`DO_NOT_TRACK`、`HYPERFRAMES_NO_TELEMETRY`、`HYPERFRAMES_NO_UPDATE_CHECK`、`HYPERFRAMES_NO_AUTO_INSTALL`、`HYPERFRAMES_SKIP_SKILLS`）和 `render` 的参数（`--workers`、`--low-memory-mode`、`--quality`、`--start/--end`）还在，然后构建镜像跑 `promo-video/test.sh`（它会检查模板、截图验证着色器画出来了、渲染片尾 4 秒并审片）。

`doc-ingest` 是 agent-sandbox 自己写的（SKILL.md、`run.sh`、`scripts/`、`test.sh`），没有上游。文档提取用镜像里的 LibreOffice、python-docx、python-pptx、openpyxl、poppler、pypdfium2 和 RapidOCR（Apache 2.0，模型随包自带），不依赖别的服务；技能目录里不含它们的代码。

`web-research` 是 agent-sandbox 自己写的（SKILL.md、`test.sh`；两个命令的代码在 `runtime/webtools/`），没有上游。它用到的第三方组件：

- 网页抓取 crawl4ai：https://github.com/unclecode/crawl4ai ，PyPI 包 `crawl4ai` 0.9.6，Apache-2.0。装在镜像的系统 Python 里，复用 Playwright 的 Chromium（不跑 `crawl4ai-setup`）。`webfetch`（`runtime/webtools/webfetch.py`）只用它的 `AsyncWebCrawler`、`PruningContentFilter` 和 `DefaultMarkdownGenerator`
- 搜索 SearXNG：https://github.com/searxng/searxng ，AGPL-3.0，作为独立容器和沙箱服务一起部署（docker-compose 的 `searxng` 服务，配置在仓库根目录的 `searxng/settings.yml`），没有修改它的代码。`websearch`（`runtime/webtools/websearch.py`）只调用它的 JSON 接口

升级 crawl4ai：改 Dockerfile 里的版本号，确认它要求的 playwright 版本仍然兼容镜像里固定的版本（否则会另下一份浏览器），构建镜像跑 `web-research/test.sh`。升级 SearXNG：改 `docker-compose.yml` 和 `install.sh` 里的镜像 tag（两处一致），对比新版默认配置里引擎的名字有没有变（`keep_only` 里写错名字的引擎会被静默忽略）

### 改动

脚本（`scripts/`、`LICENSE.txt`、模板和 schema）和上游一致，没有修改（下面写明的新增脚本除外）。改动的只有说明文档，修改过的文件开头都有注释说明：

- `SKILL.md`：
  - `description` 前加了中文描述，`ctx skills` 搜索主要靠它匹配
  - 脚本路径从"相对技能目录"改成 `/opt/skills/<技能名>/scripts/` 的绝对路径（模型的当前目录是 `/opt/workspace`）
  - "依赖缺了就 `npm install` / `pip install`"改成禁止安装：本沙箱的依赖都预装在镜像里
  - 末尾加了"agent-sandbox 补充说明"：工作目录和交付、Node 的 `NODE_PATH` 和 CommonJS、中文字体（镜像里只有文泉驿）等
- `slack-gif-creator/SKILL.md`：代码示例加了 `sys.path.insert` 一行，core 模块才能从技能目录导入；补充说明里写了中文字体（`draw_text` 用的默认字体没有中文）和其他聊天软件的表情限制
- `canvas-design/SKILL.md`：字体目录改成绝对路径；"需要什么字体就下载"改成只用已有字体；补充说明里写了可用的绘图库、中文字体（canvas-fonts 里都是西文字体，各自带 OFL 许可证）和检查方法
- `theme-factory/SKILL.md`：`theme-showcase.pdf`、`themes/` 改成绝对路径；补充说明里写了怎么把示例 PDF 发给用户、主题名中文对照、中文字体替换和怎么套到 pptx / docx 上
- `svg-creation/SKILL.md`：删去了调用原仓库其他技能和写原项目日志的步骤；位图转矢量改成说明沙箱里没有 vtracer / Potrace；交付改成保存到 `output/` 并上传；补充说明里写了"画完必须渲染查看"、中文字体、动画只能在浏览器里看、逐帧合成 GIF，以及 references 里提到但沙箱没有的工具。`references/github-safe-smil.md` 的 DNA 示例用了 `xlink:href` 却没声明 `xmlns:xlink`，严格的 XML 解析会失败，补上了声明；`references/` 其余内容没改。新增 `scripts/svgkit.py`：检查 XML、`viewBox`、脚本 / 事件 / 外部链接、重复 id、中文字体，用 rsvg-convert 渲染 PNG，逐帧合成 GIF
- `manim-skill/SKILL.md`：配音改用镜像里预装的离线 Kokoro 中文模型，默认中文女声，旁白按中文口语写（公式写成读法）；会话目录改到 `output/`；标题和句子用 `Text` + 文泉驿，公式里可以直接写中文（镜像里的 `manim_zh_tex` 插件把 manim 默认的 TeX 模板换成 xelatex + xeCJK，源码在 `runtime/manim-zh-tex/`）；Phase 5 同时合入配音和字幕（字幕轨或烧进画面）；网页预览器改成按旁白逐句拼图检查，并写了看图的规则；补充说明里写了分辨率、配音、字幕节奏和交付方式
- `manim-skill/tools/`：`lint-subtitles.py` 修了桩对象（`float()`、`int()`、格式化不再让模拟崩掉）、没字幕的场景只提示不判失败、会报 `wait(<=0)`；`tts-generate.py` 的命令行和输出格式不变，合成后端从 kokoro 包（依赖 PyTorch、运行时联网下载模型）换成 sherpa-onnx + 预装模型，加了 `--speed`、`--pause`、`--list-voices`，推理线程数按容器的 CPU 配额（cgroup）决定；没带 `video_viewer.py`；新增 `merge-subtitles.py`：按场景时长合并各场景的 .srt；新增 `check-frames.py`：抽帧检查内容是否出框或贴边；新增 `check-sync.py`：逐句对比渲染出的字幕时间和配音时间，检查音画同步；新增 `contact-sheet.py`：每句旁白取一帧，拼成带句号、时间和旁白的总览图，并打印句号到时间的对照表
- 配音模型：Kokoro v1.1-zh（[hexgrad/Kokoro-82M-v1.1-zh](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh)，Apache 2.0）的 sherpa-onnx 打包版 [csukuangfj/kokoro-multi-lang-v1_1](https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1)，固定在 commit `423bfb9`，构建时下载到 `/opt/models/kokoro-multi-lang-v1_1`，文件清单和 SHA256 在 `runtime/models/kokoro-multi-lang-v1_1.sha256`（升级模型时重新生成）
- data、finance 插件的 8 个 `SKILL.md`：连接器（MCP 数据仓库、ERP）的提示改成本沙箱的数据来源说明（上传的文件、预装的数据库客户端）；补充说明里写了已预装的库、中文和交付方式。`data-visualization` 的样式代码补了中文字体（`plt.style.use` 会覆盖字体），plotly 示例的 `fig.show()` 改成存离线 HTML。`build-dashboard` 的模板字体加了中文字体，第 7 步改成内嵌图表库、`webshot` 截图检查、上传，补充说明里加了数据大屏的做法；新增 `scripts/inline_assets.py`：把模板里 CDN 上的 Chart.js 换成内嵌的本地副本。`financial-statements` 补充了按《企业会计准则》列示和勾稽校验
- `pptx/SKILL.md`：图标、图表、渲染预览三处加了指向补充说明的括注；补充说明里加了图标速查表、PPT 图表用原生图表不用 matplotlib、数据跨几个数量级时的画法和"数字先算好存 data.json、不要反复重算"，以及做 PPT 时要配合的其他技能（主题、查资料、数据分析、读 Word/PDF、非原生图表、插图、封面）各在什么时候用、产出怎么接进 PPT。新增 `scripts/icons.js`（图标在内存里渲染成 PNG，名字写错时报错并给出相近的名字，`search` 按关键词查名字）、`scripts/charts.js`（`addChart` 一行生成样式统一的原生图表，处理掉 gotchas 里图表的坑；`log: true` 画对数轴，先检查值都大于 0）、`scripts/build.sh`（生成、校验、转 PDF、转图片一条命令做完）；`test.sh` 覆盖这三个脚本，并检查速查表里的图标名都存在
- 技能之间的配合：15 个技能的 frontmatter 加了 `related`（常配合的技能，`ctx skills` 搜索结果里列出，`--check` 检查名字存在、正文提到）。docx、xlsx、pdf 的补充说明末尾加了"要配合的其他技能"一表（pptx 的在图表说明后面）；analyze、explore-data、statistical-analysis、validate-data、build-dashboard 的"交付"补了汇报 PPT 用 pptx 技能；explore-data 补了探查完接着用 analyze。pptx、docx、xlsx、pdf 指向 `doc-ingest`（提取分段、入库、识别图中文字）；pdf 的 OCR 从 pytesseract 改为 `doc-ingest`，只有生成可搜索 PDF 时仍用 pytesseract
- `pdf/FORMS.md`、`pdf/REFERENCE.md`：脚本路径改成绝对路径；pdf-lib 的 ESM `import` 改成 `require`
- 新增 `test.sh`：构建镜像时用沙箱用户跑一遍主流程，失败则构建失败。纯文档的技能（`explore-data`、`statistical-analysis`、`validate-data`、`financial-statements`、`variance-analysis`）没有单独的测试，它们用到的库由 `analyze/test.sh` 检查

### 升级

1. 下载上游新版本，替换这几个技能目录（保留 `test.sh` 和 `pptx/scripts/` 下新增的 `icons.js`、`charts.js`、`build.sh`）
2. 重新应用上面的文档改动，更新本文件和各 SKILL.md 开头注释里的 commit
3. 检查上游 SKILL.md 新提到的依赖（npm 包、pip 包、命令行工具）是否已经装进镜像
4. 构建镜像，`test.sh` 全部通过

knowledge-work-plugins 的技能同样替换目录（保留 `test.sh`、`build-dashboard/scripts/inline_assets.py` 和 `assets/`），重新应用上面的改动；上游模板换了 Chart.js 版本时，同步更新 `assets/` 并核对 SRI 哈希。

svg-creation、manim-skill 的上游不是 Anthropic 的仓库，升级时同样替换目录（保留我们加的脚本和 `test.sh`），重新应用上面的改动。manim 升级大版本前先在本地试跑 manim-skill 的 test.sh（`runtime/manim-zh-tex` 依赖 manim 的插件加载方式和 `TexTemplate.get_texcode_for_expression*` 两个方法，test.sh 里有对应的检查）
