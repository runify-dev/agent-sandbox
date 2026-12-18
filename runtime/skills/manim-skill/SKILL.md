---
name: manim-skill
description: "用 Manim 做教学讲解视频、知识科普动画、数学动画：公式推导、定理证明、函数图像、几何、物理过程、算法演示，3Blue1Brown 风格，带中文字幕，输出 MP4。 Create mathematical animations with Manim Community Edition(manimce), with optional TTS voiceover and synced subtitles. Generates distinctive, production-grade animations that avoid generic "AI slop" aesthetics. Use when user wants to animate concepts, equations, illustrate proofs, visualize algorithms, create math explainers, or produce 3Blue1Brown-style videos."
---
<!--
本文件改编自 Yusuke710/manim-skill（https://github.com/Yusuke710/manim-skill/tree/a0048d9e265499038f34a9aa58ff16d306b5034c/skills/manim-skill），MIT License，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：description 前加了中文描述；配音改用镜像里预装的离线 Kokoro 中文模型（sherpa-onnx），默认中文女声，
旁白按中文口语写；会话目录改到 output/；标题和大段文字用 Text + 文泉驿，公式里可以直接写中文（镜像的 LaTeX 换成了 xelatex + xeCJK）；Phase 4 加了合并字幕，Phase 5 同时合入配音和字幕；
Phase 2 补充了 timestamps.json 的结构；Phase 3 的模板改成按场景绝对时间收尾（wait_until，避免 wait(0) 报错和逐句累积的音画错位）；Phase 5 的音画同步改用 check-sync.py 检查；Phase 6 的网页预览器改成抽帧检查；
Contract 加了"同一个问题最多改 3 轮"的停止规则；工具：lint-subtitles.py 修了桩对象（float/int/格式化）、无字幕场景不再判失败、会报 wait(<=0)，tts-generate.py 换了合成后端（见文件头），新增 merge-subtitles.py、check-frames.py、check-sync.py、contact-sheet.py；Phase 6 抽帧检查改成按旁白逐句拼图（contact-sheet.py），并写了看图的规则；
末尾加了"agent-sandbox 补充说明"。上游的 video_viewer.py 没有带过来。
-->

You are a Manim animation expert. Create production-grade animations with Manim Community Edition (manimce).

## Contract

- For animation requests, continue until `video.mp4` exists; if blocked, return the exact blocker plainly.
- (agent-sandbox) **Stop rule.** If the same check (lint, render error, `check-sync.py`, `check-frames.py`) still fails on the same scene after 3 rounds of fixes, stop changing that scene: deliver what you have and tell the user which check fails, its exact output, and what you tried. Do not start a new round of investigation. Never monkeypatch manim (`Scene.play`, `Scene.wait`, `renderer.time`) or write ad-hoc timing harnesses: manim's timing is correct, and the tools below measure the rendered files.
- Deliver `script.py` and `video.mp4`. Do not create `plan.md` or a separate written scene plan unless the user explicitly requests one. Choose the visual design and scene structure directly in the animation code.

## Session Storage

(agent-sandbox: sessions live under `output/` in the workspace, so the result can be uploaded.) Every video is a flat session folder:

```
SESSION_DIR = /opt/workspace/output/<project-slug>/
├── narration.txt    # spoken lines only (when narrated)
├── voiceover.mp3    # concatenated TTS audio
├── timestamps.json  # per-subtitle timing
├── .tts-cache/      # per-line TTS cache
├── script.py        # Manim code
├── concat.txt       # ffmpeg scene list
├── video.srt        # merged subtitles (agent-sandbox)
├── video.mp4        # final deliverable
└── media/           # manim output
```

`<project-slug>` is a short kebab-case topic name (append `-2`, `-3`, ... on collision). `TOOLS_DIR` is `/opt/skills/manim-skill/tools`. When the video is about the user's code or files, read those from their original location — only outputs go in `SESSION_DIR`.

**Setup — run once at the very start**, then stay in `SESSION_DIR` for every phase so outputs land there; substitute `<TOOLS_DIR>` in the commands below with its absolute path (the tools are invoked in place, never copied):

```bash
SESSION_DIR="/opt/workspace/output/<project-slug>"
mkdir -p "$SESSION_DIR"
cd "$SESSION_DIR"
```

(agent-sandbox: every `run_command` starts in `/opt/workspace` again — begin each later command with `cd output/<project-slug> && ...`.)

**Voiceover is on by default** (agent-sandbox: an offline Chinese voice model is preinstalled — no network needed). Skip narration, TTS and muxing only if the user asks for a silent video or no voiceover; keep `add_subcaption()` either way, so the video always has subtitles.

## Workflow: Narration → TTS → Code → Render → Mux → Check

### Phase 1: Narration

When voiceover is enabled, write only the spoken lines in `narration.txt`, using the exact format below. Each entry becomes one TTS clip **and the subtitle shown on screen**. (agent-sandbox: the Chinese voices speak ≈4.5 characters/second — a 3-minute video is about 800 characters. Keep each line under ~25 characters. **Write formulas the way they are read aloud**: `a 加 b 的平方`, `x 的平方`, `k 等于 2x` — never LaTeX or symbols like `^`, `²`, `√`, `∫`, which are read wrongly or skipped.) For silent videos, start with Code.

```
subtitles:
- First voiceover line.
- Second voiceover line.
- Each entry becomes one TTS clip.
```

### Phase 2: TTS

```
python "<TOOLS_DIR>/tts-generate.py" --narration narration.txt
```

(agent-sandbox) Offline Kokoro v1.1-zh, Chinese female voice `zf_001` by default; `--voice zm_010` for a male voice, `--list-voices` for all 100 Chinese voices. `--speed 0.9` speaks slower, `--pause 0.5` leaves longer gaps between lines. Synthesis takes roughly 0.3–0.5× the audio length (a 3-minute narration ≈ 1–2 minutes), so for long videos run it in batches of scenes if a command might time out. Unchanged lines are served from `.tts-cache/`.

Produces `voiceover.mp3` and `timestamps.json`. The run prints how many clips it found — confirm it matches your narration line count (a mismatch means the block didn't parse; fix the format in `narration.txt`). **Read `timestamps.json` before writing code** — each `duration_s` is the exact time budget for that subtitle's segment.

(agent-sandbox) `timestamps.json` is an object, not a list — the segments are under `subtitles`:

```json
{"total_duration_s": 176.0, "subtitles": [{"index": 0, "text": "今天我们一起来学习二元一次方程。", "start_s": 0.0, "end_s": 3.4, "duration_s": 3.4}, ...]}
```

```
python3 -c "import json; d = json.load(open('timestamps.json')); [print(x['index'], x['duration_s'], x['text']) for x in d['subtitles']]; print('total', d['total_duration_s'])"
```

### Phase 3: Code

Write `script.py`:

1. **One class per scene**, named descriptively (`Scene1_Introduction`, `Scene2_DerivePDE`) — this is what enables selective re-render during feedback and chapter navigation in the viewer.
2. **Render config lives in `script.py`** — set `config.pixel_width`, `config.pixel_height`, `config.frame_width`, `config.frame_height`, `config.frame_rate` there (it determines output paths). Iteration defaults unless the user asks otherwise:
   - `16:9` → 854×480, frame 16×9, 15 fps
   - `9:16` → 480×854, frame 9×16, 15 fps
   - `1:1` → 480×480, frame 8×8, 15 fps
   Keep the pixel and frame aspect ratios matched.
3. **Each narration line becomes exactly one `self.add_subcaption(text, duration=duration_s)` call — same text, same order** (a scene may hold several consecutive segments). Never burn subtitles in as text mobjects: `add_subcaption()` emits the per-scene `.srt` files the viewer uses; the linter simulates the calls in `script.py`. (agent-sandbox: for a silent video there is no `timestamps.json` — give each line about 4 characters per second, at least 2 s.) Inline each `duration_s` from `timestamps.json` as a literal, set explicit `run_time=` on every `play()`, keep total scheduled time (including `wait()` and `move_camera()`) within the budget, and end each segment with `wait_until(self, end)`, where `end` is the running sum of this scene's `duration_s` (agent-sandbox: replaces upstream's `self.wait(max(0, dur - used))`. In manim 0.22 `wait(0)` raises `ValueError`, and every `wait()` is rounded to whole frames, so relative waits drift — about 1.3 s behind the voiceover after 40 lines at 15 fps. `wait_until` aims at the scene's absolute time, so the error stays under one frame and never needs a `max(0, …)`.)
4. **`MathTex(...)` for formulas. For titles and prose use `Text(..., font="WenQuanYi Micro Hei")`** (agent-sandbox: upstream prefers `Tex` for prose. Here LaTeX is set up for Chinese: Chinese words inside a formula, e.g. `MathTex(r"速度 = \frac{路程}{时间}")`, render in the same font as `Text`. Titles and sentences still go in `Text`, which handles font size, weight and line breaks better.)

```python
from manim import *


def wait_until(scene, t):
    """Hold until scene time t (seconds). Aims at absolute time, so frame rounding never accumulates."""
    rest = t - scene.time
    if rest > 0.5 / config.frame_rate:
        scene.wait(rest + 0.5 / config.frame_rate)  # wait() floors to whole frames; +half a frame rounds


class Scene1_Introduction(Scene):
    def construct(self):
        title = Text("我的主题", font="WenQuanYi Micro Hei", font_size=48, color=BLUE)
        sub = Text("副标题", font="WenQuanYi Micro Hei", font_size=32).next_to(title, DOWN)
        end = 0.0

        self.add_subcaption("今天我们来学习我的主题。", duration=2.8)  # duration_s from timestamps.json
        end += 2.8
        self.play(Write(title), run_time=1.5)
        wait_until(self, end)

        self.add_subcaption("先看一个例子。", duration=2.1)
        end += 2.1
        self.play(FadeIn(sub), run_time=0.8)
        wait_until(self, end)
```

### Phase 4: Render

Lint first — render only when it passes (agent-sandbox: also for silent videos). Exit code 1 means timing issues; 2 means the simulation was incomplete or invalid. Fix the cause before rendering. (agent-sandbox: the linter runs the script against a stub, not real manim. If exit 2 comes from `Error in <Scene>.construct() at line N` and that line is valid manim code, it is the linter's limitation: render the scene and rely on `check-sync.py` instead of rewriting working code to please the stub. A `Note: no subtitles in …` line is not a failure.)
```
python "<TOOLS_DIR>/lint-subtitles.py" script.py
```

```
manim script.py Scene1_Introduction Scene2_Main ...
```

Scenes land in `media/videos/script/<pixel_height>p<frame_rate:g>/SceneName.mp4`. Write `concat.txt` listing them in order (the viewer needs it for chapters):

```
file 'media/videos/script/480p15/Scene1_Introduction.mp4'
file 'media/videos/script/480p15/Scene2_Main.mp4'
```

```
ffmpeg -y -f concat -safe 0 -i concat.txt -c copy -movflags +faststart video_silent.mp4
```

(agent-sandbox) Then merge the per-scene subtitles into one file:

```
python3 "<TOOLS_DIR>/merge-subtitles.py" concat.txt -o video.srt
```

### Phase 5: Mux

(agent-sandbox) Combine video, voiceover and subtitles. Default — a subtitle track the viewer can turn on or off:

```
ffmpeg -y -i video_silent.mp4 -i voiceover.mp3 -i video.srt \
  -map 0:v:0 -map 1:a:0 -map 2:s:0 \
  -c:v copy -c:a aac -c:s mov_text -metadata:s:s:0 language=chi \
  -movflags +faststart video.mp4
```

Many chat apps and web players ignore subtitle tracks — when the video will be shared there, burn the subtitles into the picture instead:

```
ffmpeg -y -i video_silent.mp4 -i voiceover.mp3 -map 0:v:0 -map 1:a:0 \
  -vf "subtitles=video.srt:force_style='FontName=WenQuanYi Micro Hei,FontSize=18,Outline=1'" \
  -c:v libx264 -crf 20 -c:a aac -movflags +faststart video.mp4
```

For a silent video, drop `-i voiceover.mp3` and its `-map` / `-c:a` options.

Verify `video.mp4` with `ffprobe`, check the contact sheet for readability and layout (Phase 6), and check rendered audio/video sync when narrated. The linter is a simulation, not a substitute for these checks.

(agent-sandbox) Check sync with the script, not by hand — it compares each rendered subtitle's start with the voiceover line's `start_s`, and the video length with the audio length:

```
python3 "<TOOLS_DIR>/check-sync.py" concat.txt
```

Exit 0 means in sync (within 0.3 s). Exit 1 prints `FAIL` lines with the scene, the line number in `narration.txt` order, and how far the picture is ahead or behind. The first `FAIL` is where the drift starts; later ones usually just inherit it. Fix only that scene (an animation longer than its segment, a missing `wait_until`, a scene without narration), re-render it, and run the check again — under the stop rule in Contract. Skip this for a silent video.

### Phase 6: Check & Deliver (agent-sandbox: replaces upstream's browser viewer)

First check every scene for content running off the frame. Do this before burning in subtitles: the check reads the scene files listed in `concat.txt`, which have none.

```
python3 "<TOOLS_DIR>/check-frames.py" concat.txt
```

It samples 2 frames per second and compares each pixel with that frame's background color, so it works for any text or background color. Exit code 1 means something is cut off by the frame edge. Each `FAIL` line names the scene, the time within that scene, the edge, and where along the edge the content is, in manim coordinates (e.g. `FAIL  Scene3_Solve  1.5–2.5s  左边缘内容出框  y 30–45 px（y≈+3.2~+3.5）`). Move or shrink that object, re-render only that scene, and run the check again until it exits 0 (at most 3 rounds per scene, per the stop rule in Contract). `WARN` means content sits within 1.5% of an edge: move it inward unless it is meant to be there; a `WARN` alone never blocks delivery. Thin lines crossing an edge (curves, grids, axes) are deliberately not reported. Do not write your own Pillow/numpy code to print frames as text art: this script replaces it. Add `--save-dir bad-frames` to keep the failing frames as PNGs for the user.

The script does not detect overlapping objects, and it skips thin lines, so a curve that runs off the top of the frame is not reported. Check the picture with a contact sheet — one frame per narration line, labeled with its line number, time, scene and text:

```
python3 "<TOOLS_DIR>/contact-sheet.py" concat.txt
```

It prints a table of line number → time in the video, and writes `sheets/sheet-1.png`, `sheet-2.png`, … (9 lines per sheet; a 3-minute video is about 5 sheets). Each frame is taken at 85% of its line, when that line's animations have finished. To get a specific moment, use `--lines 19` (one line, full resolution), `--lines 15-22`, `--scene Scene4_SelfSimilar`, or `--times 7` (seconds into the video, for feedback like "at 0:07 the label overlaps"). Never guess timestamps and extract frames one by one with `ffmpeg -ss`: the table tells you where every line is.

If you have a tool that shows you images (e.g. `view_image`):

1. Before viewing, decide what each line *should* show, from the narration and the math — not just "no overlap". E.g. #19 "三个缩小的原图拼在一起" → three small copies, each in its own third, matching the whole curve's shape.
2. View the sheets once, with a question that names those expectations. Look at several sheets in one call.
3. Right after viewing, write the conclusion in one or two sentences: which lines are wrong and how. Images are removed from your context later; only what you wrote stays.
4. Fix those scenes, re-render them, regenerate only their cells (`--lines`), and view those once more. At most 2 rounds of viewing per scene; then deliver and tell the user what still looks wrong.

If you cannot see images, do not analyze pixels with Pillow/numpy: `check-frames.py` and `check-sync.py` are the automated checks. Upload the sheets together with the video so the user can look.

Then call `upload` for `video.mp4` (and `script.py` if the user may want to edit it). When feedback references a moment, take that frame with `--times` and look at it before touching code.

Iterate: fix the named scenes, lint, re-render **only the affected scenes**, re-run `check-frames.py`, the concat, subtitle, `check-sync.py` and mux steps, and `contact-sheet.py --lines` for the lines you changed. Do not re-run the mux when nothing changed. When the user wants a line reworded, edit `narration.txt`, re-run TTS (only that line is regenerated), update its `duration_s` in `script.py`, and re-render the scene that contains it.

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **已预装**：manim 0.22、LaTeX（texlive-latex-base / latex-extra / fonts-recommended / xetex / lang-chinese + dvisvgm）、ffmpeg、离线配音（sherpa-onnx + Kokoro v1.1-zh 模型，在 `/opt/models/kokoro-multi-lang-v1_1`）。不要安装任何东西，也不要尝试在线配音服务。
- **配音**：旁白每一行同时是屏幕上的字幕，所以写成通顺的口语短句；公式、符号、单位都写成读法（`x 的平方`、`根号 2`、`每秒 3 米`）。用户嫌声音不好听，可以换音色（`--list-voices`，`zf_` 开头是女声、`zm_` 开头是男声）或调 `--speed`。
- **配音耗时**：合成速度取决于沙箱分到的 CPU，1 核时每秒音频约要 1.6 秒，2 核约 0.45 秒，4 核约 0.3 秒（50 句、约 3 分钟的旁白，1 核要 5 分钟左右）。所以合成命令要单独执行，并把这次执行的超时设得足够长（按音频时长 × 2 估算），不要和渲染放在一次执行里。没改动的句子走缓存（`.tts-cache/`），只改几句时重跑只合成改过的那几句。
- **中文**：标题、句子用 `Text("…", font="WenQuanYi Micro Hei")`（细一点用 `WenQuanYi Micro Hei`，粗一点用 `WenQuanYi Zen Hei`）；公式用 `MathTex`。
- **公式里带中文**：直接写，如 `MathTex(r"速度 = \frac{路程}{时间}")`、`MathTex(r"x + y = 10 \text{（元）}")`、`MathTex("单价", r"\times", "数量")`。镜像里的 manim 默认用 xelatex + xeCJK 编译公式（插件 `manim_zh_tex`），公式里的汉字和全角标点会自动包进 `\text{}`，字体和 `Text` 一样是文泉驿微米黑。不要自己改 `config.tex_template`，也不要加 `\usepackage{ctex}`。
- **公式里的符号**：优先写 LaTeX 命令（`\neq`、`\times`、`\div`、`\leq`、`\geq`、`^{\circ}`）；常见的 Unicode 符号（≠ − × ÷ ≤ ≥ ± ° π √ ∠ △ ∵ ∴ → 等）也能直接用。编译报 `LaTeX Error` 时，看报错里的 `Context of error`，那就是出错的位置。
- **分辨率**：调试用上文的 854×480 / 15fps；用户满意后，把 `config.pixel_width/height` 改成 1920×1080、`frame_rate` 改成 30 重新渲染一次作为交付版本。渲染很快（十几秒的视频几秒钟），但场景很多时分批渲染，避免单条命令超时。
- **宽和高必须是偶数**（如 854×480、1920×1080）：H.264 编码不接受奇数尺寸，渲染会报 `Failed to encode video segment`。
- **字幕节奏**：每条字幕 2～6 秒、不超过 25 个字；长句拆成几条。有配音时时长以 `timestamps.json` 为准，无配音时按每秒 4 个字估算。
- **音画同步**：每段用 `wait_until(self, end)` 收尾，不要写 `self.wait(max(0, dur - used))`（剩 0 秒时 manim 0.22 直接抛 `ValueError`，而且按帧取整的误差会一句句累积）。有配音时每个场景都要有旁白：不说话的片头、片尾会让后面的配音整体提前。渲染后用 `check-sync.py concat.txt` 检查，不要给 manim 的 `play` / `wait` 打补丁、读 `renderer.time` 来"调试"计时。
- **别陷进循环**：同一个场景的同一个检查改了 3 轮还不过，就停下来交付现有结果，把检查的原始输出和试过的改法告诉用户，由用户决定。
- **检查出框**：渲染、拼接之后，先运行 `check-frames.py concat.txt`，退出码 0 才算排版合格。不要自己写 Pillow/numpy 代码把帧打印成字符画来"看"：阈值和区域每次都是临时定的，结果时准时不准。脚本报的是场景名、场景内的时间和 manim 坐标，按这些找到对应对象，往里移或缩小，只重渲染那个场景。
- **看画面**：交付前用 `contact-sheet.py concat.txt` 按旁白逐句拼图（每句一格，标着句号、时间、场景和旁白），不要凭猜的时间点一帧帧抽。能看图时：先想好每句应该看到什么（按旁白和数学，不只是"有没有重叠"），带着这些问题一次看完几张图，看完马上用一两句话写下结论；改完只重出改过的句子（`--lines`）再看一次，同一个场景最多看 2 轮。看不到图时，把拼图和视频一起 upload 给用户，不要用 Pillow/numpy 分析像素。
- **演示要真的成立**：旁白说"放大后重合""三个缩小版拼在一起"，画面就要真的画出这件事（坐标真的拉伸、缩放，曲线真的对得上），能用数值验证的先算一下（比如用 numpy 比较放大前后的曲线差多少），不要只画个示意再在旁白里宣称。
- **交付**：`video.mp4` 放在 `output/<project-slug>/` 下，调用 `upload` 上传。告诉用户用的是哪个音色、字幕是可开关的字幕轨还是已烧进画面。
