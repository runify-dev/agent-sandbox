---
name: story-video
description: "做讲故事的配音动画短片，输出 MP4：童话、寓言、绘本故事、儿童故事、睡前故事、成语故事、民间传说、历史小故事、品牌或产品的小故事。剪纸 + 铅笔手绘的纸面风格，卡通动物纸偶会走路、挥手、说话、换表情，翻页书转场，多角色离线中文配音（旁白和每个角色各用一个音色），顶部字幕，音效。基于 flipbook 逐帧渲染，交付前自动检查画面确定性、文字和故事结构。Make narrated animated story films (fairy tales, fables, picture-book stories) as MP4 with multi-voice Chinese voice-over, cut-paper puppets and page turns."
---
<!--
agent-sandbox 自己写的技能。渲染器是 flipbook 0.9.0（liustack/flipbook，MIT，npm 包 @liustack/flipbook），装在镜像的 /opt/flipbook；
它自带的英文参考文档在 /opt/flipbook/app/node_modules/@liustack/flipbook/skills/flipbook/references/，本文件按需引用。
配音复用 manim-skill 的 tools/tts-generate.py（sherpa-onnx + Kokoro v1.1-zh）。示例 three-little-pigs 是用本技能做的《三只小猪》。
-->

# story-video：有配音的故事动画

把一个故事做成 30 秒到 2 分钟的动画短片：旁白和角色台词用离线中文语音合成，画面是纸面上的剪纸和铅笔线，角色是会动的纸偶，每一页像翻绘本一样翻过去。

不适合：数学和原理讲解（用 manim-skill）、剪辑真实视频、3D、照片级画面、超过 3 分钟的长片。

## 目录和命令

作品放在 `/opt/workspace/output/<作品名>/`（英文短横线命名，如 `output/three-little-pigs`）：

```
output/<作品名>/
├── lines.json       台词：角色和音色、分场、每句话（你写）
├── story.json       故事结构：四个槽位、beats（你写；beats[].text 由 voice 自动填）
├── index.html       画面（你写，起点是模板）
├── storykit.js      绘图工具箱：角色、背景、特效、字幕、翻页书（模板带来的，可以改）
├── narration.js     每句台词和音效的时间（voice 生成，index.html 用它对口型、对动作）
├── timeline.json    场景、字幕、音效（voice 生成，不要手改）
├── assets/          narration.wav（voice 生成）、SOURCES.json
└── out/             video.mp4、contact-sheet.png、snapshot/（flipbook 生成，不要手改）
```

```bash
story-video new output/<作品名>                    # 从模板（小兔子种胡萝卜，3 场）新建
story-video new output/<作品名> --example three-little-pigs   # 从完整示例《三只小猪》新建（11 场，约 108 秒）
story-video voices                                 # 列出音色
story-video voice output/<作品名>                  # lines.json → 配音、timeline.json、narration.js
story-video check output/<作品名>                  # 检查（每次改完都跑）
story-video snapshot output/<作品名>               # 联系表 out/snapshot/contact-sheet.png
story-video snapshot output/<作品名> --count 1 --zoom 760,560,700,420 --at 12.5,30 --scale 1   # 放大某个区域：out/snapshot/zoom-f<帧号>.png
story-video render output/<作品名>                 # 渲染成 out/video.mp4 并验收
```

`check`、`snapshot`、`render` 就是 flipbook 的同名命令：stdout 是一份 JSON 报告（也存在 `<目录>/.flipbook/reports/<命令>.json`），进度在 stderr。退出码 0 通过；1 作品有问题，按 `failures` 里每个 `code` 修，看 flipbook 的 `references/troubleshooting.md`；2 命令写错；78 环境缺东西，把 `fix` 告诉用户，不要改作品。

## 步骤

### 1. 写故事（story.json）

先读 flipbook 的 `references/story.md`（路径见文件头）。故事要能写成一句话的四个槽位：谁（who）想要什么（wants），因为什么受阻或转折（because），最后变成什么样（becomes），各自在哪个 beat 里、通过画面（picture）、文字（words）还是声音（sound）让观众知道。再写 `leave`（留给观众什么）、`device`（贯穿全片的手法，如"同一块菜地"、"三座房子一页一页挨吹"）和 3~6 个 beats（第一个 `opening`，最后一个 `resolution`，中间至少一个 `turn`），每个 beat 的 `change` 写画面上从什么变成什么（写画得出来的东西，不写感受）。

- `beats[].at` 写场景 id（`lines.json` 里的），一个 beat 可以包含好几场。`beats[].text` 不用写，`voice` 会按位置把字幕填进去。
- 用户在对话里时，先把故事（四个槽位、留下什么、手法、beats）用一条消息给他看，同意了再往下做；用户说"直接做"就按自己的来。
- 经典故事按用户熟悉的版本讲，不要自己改结局。

### 2. 写台词（lines.json），合成配音

```json
{
  "width": 1920, "height": 1080, "fps": 24,
  "voices": {
    "旁白": { "voice": "zf_001", "speed": 0.95 },
    "猪大哥": { "voice": "zm_010", "speed": 1.05 },
    "大灰狼": { "voice": "zm_098", "speed": 0.85 }
  },
  "scenes": [
    { "id": "setoff", "lines": [["旁白", "从前，森林边住着三只小猪。"]] },
    { "id": "wolf", "lines": [["大灰狼", "小猪小猪，快开门！"], { "who": "猪大哥", "text": "不开不开！", "after": 1.0 }],
      "pad": 1.5, "cues": [{ "id": "gust", "line": 2, "at": 1.2, "sfx": "sweep" }] },
    { "id": "title", "duration": 3, "hold": true }
  ]
}
```

| 字段 | 说明 |
|---|---|
| `voices` | 每个角色一个音色，`speed` 语速（默认 1）。`zf_` 开头女声、`zm_` 开头男声，`story-video voices` 列全部 |
| `scenes[].id` | 场景 id：英文字母、数字、`-`、`_`。一场对应画面上一个连续的镜头，换场景时可以翻页 |
| `scenes[].lines` | `["角色", "台词"]`，或 `{ "who", "text", "say", "after" }`：`say` 是给语音读的文字（多音字、数字读法和字幕不同时用），`after` 是这句之后的停顿秒数 |
| `pad` | 这一场最后一句后面留几秒给动作（默认 0.8）。动作戏（房子倒、跳进锅里）要留够 |
| `lead` | 这一场第一句前面空几秒（默认 0.3） |
| `duration` | 这一场至少几秒；没有台词的场景必须写 |
| `hold` | 画面故意静止超过 1.5 秒的场景（片尾卡） |
| `cues` | 音效：`{ "id", "sfx", "at" }`，`at` 是场景内秒数；加 `"line": n` 时从第 n 句开始算。会吸附到最近的整拍（0.25 秒）。内置音效 `paper`（翻纸）、`drop`（落水、扑通）、`ding`（叮）、`sweep`（呼的一阵风） |
| 顶层 `gap`、`pause`、`lead`、`ending` | 句间停顿（0.35）、每场末尾停顿（0.8）、每场开头空白（0.3）、最后一场额外留的结尾（2.5） |
| 顶层 `captions` | 默认 `true`：每句台词同时是顶部字幕。设 `false` 不出字幕（这时故事槽位不能走 words） |

然后运行 `story-video voice output/<作品名>`。它打印每场的起止时间、每句台词和音效在场景内的时间：写画面时照着这个表安排动作。改了台词或停顿就重跑，没改的句子走缓存，不会重新合成。

**音色参考**（《三只小猪》用过的）：旁白 `zf_001` 0.95；大哥 `zm_010` 1.05；二哥 `zf_018` 1.05；小弟 `zf_088` 1.1；大灰狼 `zm_098` 0.85。音色读起来像什么样子，以用户的感受为准，不满意就换。

**台词写法**：口语、短句，一句不超过 22 个字（字幕一行放得下）；数字、符号写成读法；象声词（呼、扑通）可以写，`❓` 之类的符号会被跳过。

**耗时**：合成速度取决于沙箱的 CPU，1 核时每秒音频约要 1.6 秒。配音单独执行，超时按音频时长 × 2 估。

### 3. 画画面（index.html）

先读 `reference/storykit.md`（工具箱怎么用）和 flipbook 的 `references/rules.md`（硬规则）。模板 `index.html` 就是一个能跑的完整作品，照它的结构改：

- 每一页 `{ scenes: [...], draw(c, t) }` 交给 `storybook()`，翻到新的一页时自动翻页；`draw` 里先算场景内时间 `lt = t - book.scenes.<id>.start`。
- 动作对准台词：`narration.js` 的 `LINES`（每句的 `start`/`end`，全片时间）和 `CUES`（音效时间）。说话的角色传 `talk: talkOf(LINES, '角色', t, 场景起点)`，嘴会跟着这句一张一合。
- 角色用 `critter()`，背景用 `meadow()` / `room()`，风、碎片、水花用 `gust()` / `flyOff()` / `splash()`。故事特有的东西（房子、锅、胡萝卜）在 index.html 里用 `fillPath` / `poly` / `blob` / `pencil` / `hatch` 画。

**硬规则**（flipbook 检查会抓）：
- 画面只取决于 `t`：不用 CSS 动画、定时器、`Date`、`Math.random`、网络。随机数用 runtime 的 `rand(seed, ...)`。
- 文字只用 `"LXGW WenKai"`（霞鹜文楷，默认的字幕字体）或 `"Noto Serif SC"`（思源宋体）。
- `pencil()` 的颜色只能写 `#rrggbb`，半透明用 `ctx.globalAlpha`。
- 每一场的画面都要在动（推拉镜头、呼吸、风吹），静止超过 1.5 秒的场景要在 lines.json 里写 `hold`。
- 不要改 `.flipbook/`、`out/`、`timeline.json`、`narration.js`。

### 4. 检查和看图

`story-video check` 修到退出码 0，再 `story-video snapshot` 打开 `out/snapshot/contact-sheet.png` 看。每次改完都重跑 check。重点看（这些 check 抓不到）：

- 角色是不是被画框、字幕挡住或切掉；关键动作有没有发生在画面中间；
- 角色太小：主要角色身高至少占画面的 1/4，不够就用 `camera()` 推近；
- 被吹散、飞走的碎片是不是真的飞出画面，纹理（`hatch`）有没有溢出形状（用 `clip`）；
- 角色在窗户里、在锅里时，遮挡关系对不对（后画的盖住先画的，必要时 `ctx.clip()`）；
- 翻页中间那一帧是正常的（半张旧页、半张新页）。

细节用 `--zoom x,y,w,h --at 秒数,秒数` 放大看（坐标按 1920×1080 的画面，`--scale` 是 1~4 的放大倍数，`--count` 至少写 1），每个时刻一张 `out/snapshot/zoom-f<帧号>.png`。

### 5. 渲染和交付

`story-video render output/<作品名>`。它按沙箱的 CPU 和内存决定同时渲染几页；内存不到 2GB 时自动改成 1280×720 渲染（1080p 渲染要约 1.5GB）。退出码 1 说明成片验收没过，按 `failures` 修了回到第 4 步。

渲染耗时（1080p，24fps）：1 核约 5 帧/秒，即 1 分钟的片子约 5 分钟；2 核约 8 帧/秒。渲染命令单独执行，超时按 `时长 × 24 ÷ 4` 秒估。

通过后打开 `out/contact-sheet.png`，按 story.json 一个槽位一个槽位核对：走画面的槽位在那个 beat 的画面里看得到，走文字的在字幕里读得到，走声音的音效本身就能说明。然后 `upload` 交付 `out/video.mp4`（需要时连同 `out/contact-sheet.png`）。

## 停下来的时候

- 报告里 `stop: true` 时停下：把卡在哪、联系表、报告路径和 `stopReason` 告诉用户。上限是同一个错误连续 3 次、check 8 轮、渲染失败 3 次。
- `internal-error` 是 flipbook 的 bug：停下来把报告给用户。
- 用户要改台词：改 lines.json → `voice` → 按新的时间表调 index.html 里的动作时间 → check → render。

## 参考

| 读 | 什么时候 |
|---|---|
| `reference/storykit.md` | 写 index.html 之前 |
| `examples/three-little-pigs/` | 想看一个完整作品怎么组织：11 场、5 个角色、房子被吹散、烟囱、开水锅 |
| flipbook `references/story.md` | 写 story.json 之前，出现 `story-*` 错误时 |
| flipbook `references/rules.md` | 写 index.html 之前，出现确定性、文字、图层相关错误时 |
| flipbook `references/troubleshooting.md` | check 或 render 退出码不是 0 时 |
| flipbook `references/characters.md` | 想做 storykit 以外的角色（自己拼骨骼、换部件）时 |
| flipbook `references/materials.md`、`paper.md` | 铅笔线、排线、点画、撕纸、纸张质感 |
| flipbook `references/templates.md` | 想要别的贯穿手法（物件拼字、镜头蒙太奇）时 |

flipbook 的参考文档在 `/opt/flipbook/app/node_modules/@liustack/flipbook/skills/flipbook/references/`。它们是写给 flipbook 自己的启动脚本的：文档里的 `bash <skill-dir>/scripts/run.sh <命令>` 在这里一律换成 `story-video <命令>`；文档里说的配乐（`audio.mode: score`）、下载素材（`stock`）在本技能里不用：声音就是配音加内置音效，沙箱也不能联网下载。
