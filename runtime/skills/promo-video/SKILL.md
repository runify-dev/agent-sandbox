---
name: promo-video
description: "做科技感产品宣传片、发布会动效视频，输出 MP4：新版本发布、产品上线、功能亮点介绍、发布会开场或暖场视频、AI 平台 / SaaS / App 宣传动画、品牌片头片尾、官网首屏视频、展会大屏循环片。Apple 发布会式的深空背景、体积光、霓虹粒子、流动数据光带，代码实时光线追踪的能量球和门户光环，玻璃拟态的截图面板和节点工作流，光流转场，立体字标和网址收尾，120 BPM 史诗电子配乐和逐镜头音效，剪辑点踩在节拍上。基于 HyperFrames（HTML + GSAP + WebGL 着色器逐帧渲染），纯代码生成，不用 AI 生图；交付前自动检查重叠、出框、对比度、闪烁和响度。Make tech product launch / keynote-style promo videos (MP4) with ray-marched backgrounds, glass UI panels, beat-synced music and SFX."
---
<!--
agent-sandbox 自己写的技能。渲染器是 HyperFrames 0.10.46（heygen-com/hyperframes，Apache-2.0，npm 包 hyperframes），动画库 GSAP 3.15.0，
都装在镜像的 /opt/hyperframes/app。HyperFrames 自带的英文参考文档在
/opt/hyperframes/app/node_modules/hyperframes/dist/skills/hyperframes/references/，本文件按需引用。
模板来自一支实际交付的 40 秒发布片（换成了虚构品牌 Nova），配乐和音效由 tools/music.py 用 numpy 合成。
-->

# promo-video：科技感产品宣传片

把一个产品的发布信息做成 30~60 秒的发布会风格动效片：开场亮出品牌和版本，三段功能亮点各 10~12 秒，片尾立体字标和网址。画面全部是代码：背景是 WebGL 着色器实时光线追踪（深空、体积光、粒子、数据光带、能量球、门户光环、镜面地面、光流转场），前景是 HTML / SVG 的玻璃面板、节点、图标和文字，用 GSAP 做动画。

不适合：讲解原理或数学（用 manim-skill）、讲故事（用 story-video）、剪辑实拍素材、需要真实 3D 模型的产品渲染、超过 90 秒的长片。

## 目录和命令

作品放在 `/opt/workspace/output/<作品名>/`（英文短横线命名，如 `output/acme-v2-launch`）：

```
output/<作品名>/
├── index.html            全片：window.PROMO 配置（品牌色、背景时间点）、场景表（每场 data-start / data-duration）、两条音轨
├── compositions/         五个场景：intro（开场）、orb（功能一：能量球）、flow（功能二：节点工作流）、portal（功能三：门户与生态）、end（片尾）
├── assets/js/bg.js       背景着色器（一般不用改，时间点和颜色都在 PROMO 里）
├── assets/logos/         Logo（模板里是虚构品牌 Nova 和三个合作方占位，换成用户的原图）
├── assets/audio/         music.wav、sfx.wav（promo-video music 生成）
├── audio/cues.json       配乐的速度和剪辑点、每个音效的时间（你写）
└── out/                  video.mp4、snapshot/、review/（命令生成）
```

```bash
promo-video new output/<作品名>                       # 从模板新建（同时合成一次配乐）
promo-video music output/<作品名>                     # 改了 audio/cues.json 后重新合成配乐和音效
promo-video check output/<作品名>                     # 检查（每次改完都跑）
promo-video snapshot output/<作品名> --at 2,6.5,20    # 截这几秒的画面：out/snapshot/frame-*.png 和 contact-sheet.jpg
promo-video render output/<作品名> --draft            # 快速草稿（15 fps、低码率）看节奏
promo-video render output/<作品名> --start 13 --end 27   # 只渲染一段（成片从 0 秒开始，带这一段的声音）
promo-video render output/<作品名>                    # 正式渲染：out/video.mp4（1920x1080 30 fps）
promo-video review output/<作品名>                    # 审片素材：out/review/ 下每场的联系表、每 0.5 秒一帧、report.json
```

**渲染很慢，开工前先告诉用户**：沙箱没有 GPU，背景着色器用 CPU 软件渲染，计算量和背景的像素数成正比。`render` 按沙箱的核数自动选背景分辨率并打印预计耗时（实测，40 秒成片）：

| 核数 | 背景分辨率 | 约要 |
|---|---|---|
| 4 核以上 | 全分辨率 | 7 分钟 |
| 2~3 核 | 0.75 倍 | 15 分钟左右（粗估） |
| 1 核 | 0.5 倍 | 13 分钟（全分辨率要 48 分钟） |

背景不是全分辨率时光晕和星点略软，前景的文字、面板、Logo 不受影响（始终按 1920x1080 渲染）。`--bg-scale 1` 强制全分辨率，`--draft` 用 0.5 倍、15 fps。所以：先用 `snapshot` 看关键帧（几秒一帧，总是全分辨率），满意了再 `--draft` 看节奏，最后正式渲染一次；只改了一段就 `--start/--end` 只渲染那一段确认。渲染命令单独执行，超时按打印的预计耗时 × 1.5 设；超时设不了那么长时，分段渲染（每段 `--start/--end`，段落切在剪辑点上），再用 ffmpeg 的 concat 拼起来（`-c copy`）。

`check` 的输出里 `0 error(s)` 才算通过。警告要看一遍：模板自带的一类是 `font_face_local_only`（文泉驿是系统字体），可以忽略。

## 步骤

### 1. 把需求写成分镜表，先给用户看

宣传片的节奏靠剪辑点：配乐 120 BPM 时一小节 2 秒，**剪辑点都放在偶数秒**（小节线）上，背景在剪辑点放一次光流转场，配乐在剪辑点有镲片和过门。模板的分镜：

| 时间 | 场景 | 画面 |
|---|---|---|
| 0–4 | intro | 玻璃圆里的品牌图标浮现，小字眉题，大标题「版本号 + 一句定位」 |
| 4–14 | orb | 文档和图片卡片从四周螺旋吸进能量球；球移到左侧，三个能力标签依次点亮，光线连到截图面板；对外接口徽章和第二块截图 |
| 14–26 | flow | 一句需求逐字打出，点「生成」，节点依次弹出并连线，扫描后自动对齐；高亮一个节点配截图；最后一个节点引出多种输出格式 |
| 26–36 | portal | 门户光环展开，截图从环里飞出；两条交织光带连到中心胶囊，再分到三个合作方图标；接入配置截图；底部「一套 API Key」胶囊 |
| 36–40 | end | 全片汇聚成中心闪光，立体字标 + 版本号，网址和标语，缓慢推近后淡出到黑 |

做法：

- 把用户给的需求拆成「开场一句话 + 三个功能亮点 + 片尾」。每个亮点要有画得出来的动作（被吸入、生成、连接、展开），不要只是一行字配一张截图。三个亮点的内容和模板的三种画面（吸入 / 生成 / 连接）对不上时，改场景的内容而不是硬套。
- 用户在对话里时，先把分镜表（每段时间、画面、屏幕上的文字）用一条消息给他看，同意了再做；用户说"直接做"就按自己的来。
- 屏幕上的文字只用用户给的说法或产品官网的说法。功能名、产品名一个字都不要改；自己编的示例（比如输入框里的那句需求、输出格式）交付时要列出来请用户确认。

### 2. 素材：Logo 和产品截图

- **Logo 原样贴图**：用户给的 Logo 文件放进 `assets/logos/`，用 `<img>` 显示，只定一个边（`width` 固定、`height: auto`），不加滤镜、不改色、不裁切，不要用代码重画 Logo。白底的 JPG Logo 放在纯白底板上（模板的合作方图标底板就是 `#ffffff`），不要拿去抠图。需要立体感时，在 Logo **后面**叠阴影（模板 end.html 的 `drop-shadow` 叠层），正面保持原图。
- **产品截图原样呈现**：有截图就把 `.shot` 面板里的 `.ph` 占位换成 `<img src="assets/shots/xxx.png" style="width:100%;height:100%;object-fit:cover">`，面板比例跟截图一致（模板是 16:10）。截图不要改字、不要重绘。
- **没有截图就保留占位面板**：占位面板上写着「产品截图占位 · 名称 · 替换为官方产品截图」，交付时明确告诉用户哪几处是占位。不要用 HTML 自己画一个假界面冒充产品截图。
- 素材要从网上找时，只用官网和官方发布的图，不要用 AI 生图。

### 3. 改场景

- **改文字**：每个场景的文字在 `compositions/<场景>.html` 的 HTML 里，动画在同一文件的 `<script>` 里（GSAP 时间线，时间是这个场景内的秒数，加上场景的 `data-start` 才是全片时间）。
- **改品牌色**：`index.html` 的 `PROMO.colors`（三个颜色：渐变起点、中间、终点），背景着色器和光带都跟着变；场景里写死的颜色（`#2F6BFF` 等）用查找替换一起改。
- **改时长或剪辑点**：三处要一起改：`index.html` 里场景的 `data-start` / `data-duration`（相邻场景重叠约 0.5 秒）、`PROMO` 里的 `cuts` / `orb` / `portal` / `converge`、`audio/cues.json` 的 `duration` / `cuts` 和音效时间。全片时长还要改根节点、`#bg` 和两条 `<audio>` 的 `data-duration`。
- **增删场景**：场景是独立的 `<template>` 文件，复制一个改 `data-composition-id`、元素 id 前缀和 `window.__timelines["<id>"]`，再在 `index.html` 加一行。背景的能量球和门户只在 `PROMO.orb` / `PROMO.portal` 设置的时间出现，不用就删掉这两项。
- **背景坐标**：着色器里的能量球、门户中心在画面上的像素位置是 `x = 960 + 世界坐标x × 270`、`y = 540 − 世界坐标y × 270`（球停靠时在 x ≈ 407）。前景元素要贴着球或环摆放时按这个算，orb.html 的 `CX, CY` 就是球心。

HyperFrames 的写法规则（时间线注册、`data-*` 属性、确定性）见参考文档的 `spec.md`；动效和版式见 `motion.md`、`look.md`；声音见 `sound.md`；审片见 `review.md`。

### 4. 配乐和音效

`audio/cues.json` 写速度、剪辑点和音效，`promo-video music` 合成 `music.wav`（配乐）和 `sfx.wav`（音效），相同的 cues 每次结果一样。音效的种类和参数见 `/opt/skills/promo-video/tools/music.py` 开头的说明。规则：

- 每个画面动作（面板滑入、标签点亮、节点弹出、打字、转场）配一个音效，`t` 写画面动作开始的全片时间，声音自动晚一帧落下。
- 同一种音效连续出现时变一下 `pitch` 和 `pan`，不要完全一样。
- 音量在 `index.html` 两条 `<audio>` 的 `data-volume` 调（模板：配乐 0.45、音效 1），`review` 会报响度，网络视频 -16 ~ -14 LUFS。
- 合成的配乐只验证过节拍、时间和响度，没有人听过。交付时告诉用户：正式发布建议换一首授权的 120 BPM 电子乐（替换 `assets/audio/music.wav`，剪辑点不用动）。

### 5. 检查、看画面、审片

每改一轮都按顺序做：

1. `promo-video check`：有 error 必须修。常见的：同一元素同一属性的动画时间重叠（`overlapping_tween`）、文字被盖住或出框（layout）、对比度不够（contrast）。
2. `promo-video snapshot --at <改动的时刻>`：用看图工具打开 `out/snapshot/contact-sheet.jpg` 和单帧，确认改对了。`check` 通过不代表好看。
3. 全片改完后 `promo-video render`，再 `promo-video review`，**逐场**看 `out/review/<序号>-<场景>/` 的联系表（每张 4 列 × 3 行、每秒 4 帧，文件名是起止秒），文字和 Logo 细节看 `out/review/frames/t-<秒>.png`。按下面的审片清单一条条对，记下「时间点、看到什么、为什么不对、怎么改」，改完重新渲染再审，直到每场都没有问题。

审片清单：

- **穿模和遮挡**：面板压住图标或文字、光带横穿文字、卡片从标题或能量球**前面**穿过、元素贴边或被画面裁切、两个元素挤在一起（间距小于 40px 看着就是粘住了）。
- **闪烁和跳变**：元素突然出现或消失、位置跳一下、亮度一帧突变。`review` 的「闪烁嫌疑」列出相邻帧平均亮度变化大于 18 的时刻；剪辑点上的光流和片尾闪光是有意的，但峰值平均亮度不要超过约 130，升降各至少 6 帧。
- **文字**：错别字、产品名写错、被截断或折行、字太小（正文不小于 24px）、在亮的光带上看不清、中英文和数字之间的间距、显示时间太短读不完（一行字至少停 1.5 秒）。
- **Logo**：有没有拉伸、裁切、改色；字标和旁边的版本号是否同高、底边对齐、整组居中（PNG 两侧的透明留白要算进去）。
- **质感**：画面空或挤、主次不清、所有东西同时动、动作没有缓动、结尾硬切。

这些坑做模板时都踩过，写新场景时直接避开：

- SVG 的发光滤镜和渐变要用画布坐标（`filterUnits="userSpaceOnUse"`、`gradientUnits="userSpaceOnUse"`）：线条一旦变成水平线，包围盒高度为 0，按包围盒算的滤镜和渐变会让整条线消失。
- 不要给 `letterSpacing` 做动画（会一跳一跳的）；同一个元素的同一个属性，两段动画的时间不要重叠。
- 截图面板用不透明的深色底，光带、光线放在面板下层（`z-index`），不然光带会从面板和字上穿过去。
- 卡片被吸入能量球时，在靠近球的阶段变成半透明并加模糊，否则看起来是从球前面飞过去。
- 扫光只落在字上：用 `background-clip: text` 的渐变做，不要用一块矩形亮条从字上划过（矩形会露出硬边）。
- 标题压在亮光带上时，给文字加一层深色的 `filter: drop-shadow(0 0 24px rgba(20,10,60,.65))`。
- 占位面板缩小时，里面的字号也要跟着改小，不然会折行。
- 片尾的淡出要在片长之内结束（最后 3~4 帧是纯黑）。

### 6. 交付

成片是 `out/video.mp4`（H.264 + AAC，1920x1080 30 fps）。按沙箱的规则把它交给用户，并说明：

- 哪些画面是截图占位、要用户提供什么截图；替换后重新 `render` 即可。
- 配乐和音效是代码合成的，建议正式发布换授权音乐。
- 自己编的示例文字（输入框里的需求、示例输出格式等）请用户确认。
- 背景的"光线追踪"是 WebGL 着色器的实时光线步进，不是离线路径追踪渲染器；画面都是代码生成，没有用 AI 生图。

## 补充说明

- 字体：西文和数字用 Outfit（OFL，`new` 时复制进 `assets/fonts/`），中文用文泉驿微米黑（镜像里的系统字体）。需要别的西文字体时，从 `/opt/skills/canvas-design/canvas-fonts/` 复制 `.ttf` 进 `assets/fonts/` 再写 `@font-face`。不要从网上加载字体，渲染时没有网络。
- 渲染时不联网：所有图片、字体、脚本都放在作品目录里用相对路径引用，不要用 CDN。
- 画面必须由时间决定：不要用 `Math.random()`、`Date.now()`、`setTimeout`、CSS 的 `animation`，随机数用固定种子，动画都写在 GSAP 时间线上；背景着色器只读时间 `t`。
- 模板只做了 1920x1080 横屏。要竖屏或方形版本时，`index.html` 和各场景的 `data-width` / `data-height`、`assets/js/bg.js` 里写死的画布尺寸（1920、1080）和所有前景元素的像素位置都要改，工作量接近重做版式，先跟用户说明。
