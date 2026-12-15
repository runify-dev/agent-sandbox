---
name: manim-skill
description: "用 Manim 做教学讲解视频、知识科普动画、数学动画：公式推导、定理证明、函数图像、几何、物理过程、算法演示，3Blue1Brown 风格，带中文字幕，输出 MP4。 Create mathematical animations with Manim Community Edition(manimce), with optional TTS voiceover and synced subtitles. Generates distinctive, production-grade animations that avoid generic "AI slop" aesthetics. Use when user wants to animate concepts, equations, illustrate proofs, visualize algorithms, create math explainers, or produce 3Blue1Brown-style videos."
---
<!--
本文件改编自 Yusuke710/manim-skill（https://github.com/Yusuke710/manim-skill/tree/a0048d9e265499038f34a9aa58ff16d306b5034c/skills/manim-skill），MIT License，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：description 前加了中文描述；配音（Kokoro TTS）在本沙箱不可用，相关步骤标成跳过，改成"只有字幕"的流程；
会话目录改到 output/；文字用 Text + 文泉驿（中文不能进 LaTeX）；Phase 4 加了合并字幕、Phase 6 的网页预览器改成抽帧检查；
工具只带了 lint-subtitles.py（未改），新增 merge-subtitles.py；末尾加了"agent-sandbox 补充说明"。上游的 tts-generate.py、video_viewer.py 没有带过来。
-->

You are a Manim animation expert. Create production-grade animations with Manim Community Edition (manimce).

## Contract

- For animation requests, continue until `video.mp4` exists; if blocked, return the exact blocker plainly.
- Deliver `script.py` and `video.mp4`. Do not create `plan.md` or a separate written scene plan unless the user explicitly requests one. Choose the visual design and scene structure directly in the animation code.

## Session Storage

(agent-sandbox: sessions live under `output/` in the workspace, so the result can be uploaded.) Every video is a flat session folder:

```
SESSION_DIR = /opt/workspace/output/<project-slug>/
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

**Voiceover is not available in this sandbox** (agent-sandbox: the Kokoro TTS model is not installed and cannot be downloaded). Make **subtitled, silent** videos: skip Phase 1, Phase 2 and Phase 5, but keep `add_subcaption()` — the subtitles carry the narration. If the user asks for a voiceover, say it is not supported here; if they provide an audio file, mux it in Phase 5 and time the subtitles to it.

## Workflow: Code → Render → Subtitles → View (agent-sandbox: Narration, TTS and Mux are skipped)

### Phase 1: Narration (skipped in this sandbox)

When voiceover is enabled, write only the spoken lines in `narration.txt`, using the exact format below. Each entry becomes one TTS clip. Kokoro speaks ≈2.5 words/second — size the lines to the target video length. For silent videos, start with Code.

```
subtitles:
- First voiceover line.
- Second voiceover line.
- Each entry becomes one TTS clip.
```

### Phase 2: TTS (skipped in this sandbox)

```
python "<TOOLS_DIR>/tts-generate.py" --narration narration.txt
```

Local Kokoro voice `af_heart` by default; `--voice <name>` (e.g. `am_adam`, `bf_emma`) for another. Unchanged lines are served from `.tts-cache/`.

Produces `voiceover.mp3` and `timestamps.json`. The run prints how many clips it found — confirm it matches your narration line count (a mismatch means the block didn't parse; fix the format in `narration.txt`). **Read `timestamps.json` before writing code** — each `duration_s` is the exact time budget for that subtitle's segment.

### Phase 3: Code

Write `script.py`:

1. **One class per scene**, named descriptively (`Scene1_Introduction`, `Scene2_DerivePDE`) — this is what enables selective re-render during feedback and chapter navigation in the viewer.
2. **Render config lives in `script.py`** — set `config.pixel_width`, `config.pixel_height`, `config.frame_width`, `config.frame_height`, `config.frame_rate` there (it determines output paths). Iteration defaults unless the user asks otherwise:
   - `16:9` → 854×480, frame 16×9, 15 fps
   - `9:16` → 480×854, frame 9×16, 15 fps
   - `1:1` → 480×480, frame 8×8, 15 fps
   Keep the pixel and frame aspect ratios matched.
3. (agent-sandbox: with no TTS, write the subtitle lines yourself and give each a reading time of about **4 Chinese characters per second**, at least 2 s.) **Each narration line becomes exactly one `self.add_subcaption(text, duration=duration_s)` call — same text, same order** (a scene may hold several consecutive segments). Never burn subtitles in as text mobjects: `add_subcaption()` emits the per-scene `.srt` files the viewer uses; the linter simulates the calls in `script.py`. Inline each `duration_s` from `timestamps.json` as a literal, set explicit `run_time=` on every `play()`, keep total scheduled time (including `wait()` and `move_camera()`) within the budget, and end each segment with `self.wait(max(0, dur - used))`.
4. **`MathTex(...)` for formulas. For prose use `Text(..., font="WenQuanYi Micro Hei")`** (agent-sandbox: upstream prefers `Tex` for prose, but LaTeX here has no CJK support — Chinese inside `Tex` / `MathTex` fails to compile. Keep Chinese in `Text`, formulas in `MathTex`, and place them side by side.)

```python
from manim import *

class Scene1_Introduction(Scene):
    def construct(self):
        title = Text("我的主题", font="WenQuanYi Micro Hei", font_size=48, color=BLUE)

        dur = 2.8        # duration_s from timestamps.json
        anim_rt = 1.5
        self.add_subcaption("Introduction to My Topic", duration=dur)
        self.play(Write(title), run_time=anim_rt)
        self.wait(max(0, dur - anim_rt))
```

### Phase 4: Render

Lint first — render only when it passes (agent-sandbox: also for subtitled silent videos). Exit code 1 means timing issues; 2 means the simulation was incomplete or invalid. Fix the cause before rendering. 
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

(agent-sandbox) Then merge the per-scene subtitles and attach them:

```
python3 "<TOOLS_DIR>/merge-subtitles.py" concat.txt -o video.srt
ffmpeg -y -i video_silent.mp4 -i video.srt -map 0 -map 1 -c copy -c:s mov_text -metadata:s:s:0 language=chi -movflags +faststart video.mp4
```

This adds a subtitle track the viewer can turn on or off. Many chat apps and web players ignore subtitle tracks — when the video will be shared there, burn the subtitles into the picture instead:

```
ffmpeg -y -i video_silent.mp4 -vf "subtitles=video.srt:force_style='FontName=WenQuanYi Micro Hei,FontSize=18,Outline=1'" -c:v libx264 -crf 20 -movflags +faststart video.mp4
```

Skip Phase 5.

### Phase 5: Mux (skipped in this sandbox, unless the user provides an audio file)

```
ffmpeg -y -i video_silent.mp4 -i voiceover.mp3 \
  -map 0:v:0 -map 1:a:0 \
  -c:v copy -c:a aac \
  -movflags +faststart video.mp4
```

Verify `video.mp4` with `ffprobe`, inspect representative frames for readability and layout, and check rendered audio/video sync when narrated. The linter is a simulation, not a substitute for these checks.

### Phase 6: Check & Deliver (agent-sandbox: replaces upstream's browser viewer)

Extract representative frames and look at them — check text overlap, clipping, formula size, colors:

```
mkdir -p frames && for t in 1 5 10 15; do ffmpeg -loglevel error -y -ss $t -i video.mp4 -vframes 1 frames/f$t.png; done
```

Then call `upload` for `video.mp4` (and `script.py` if the user may want to edit it). When feedback references a moment (e.g. "at 0:07 the label overlaps"), extract that exact frame and look at it before touching code.

Iterate: fix the named scenes, lint, re-render **only the affected scenes**, re-run the concat and subtitle steps.

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **已预装**：manim 0.22、LaTeX（texlive-latex-base / latex-extra / fonts-recommended + dvisvgm）、ffmpeg。不要安装任何东西。
- **中文**：中文一律用 `Text("…", font="WenQuanYi Micro Hei")`（细一点用 `WenQuanYi Micro Hei`，粗一点用 `WenQuanYi Zen Hei`）；公式用 `MathTex`。`Tex` / `MathTex` 里出现中文会编译失败。
- **公式里要带说明文字**：拆成两个对象并排，如 `VGroup(MathTex(r"v = \frac{s}{t}"), Text("（速度 = 路程 ÷ 时间）", font=ZH, font_size=28)).arrange(RIGHT)`。
- **分辨率**：调试用上文的 854×480 / 15fps；用户满意后，把 `config.pixel_width/height` 改成 1920×1080、`frame_rate` 改成 30 重新渲染一次作为交付版本。渲染很快（十几秒的视频几秒钟），但场景很多时分批渲染，避免单条命令超时。
- **宽和高必须是偶数**（如 854×480、1920×1080）：H.264 编码不接受奇数尺寸，渲染会报 `Failed to encode video segment`。
- **字幕节奏**：中文按每秒 4 个字左右估算，每条字幕 2～6 秒、不超过 20 个字；长句拆成几条。
- **交付**：`video.mp4` 放在 `output/<project-slug>/` 下，调用 `upload` 上传。告诉用户字幕是可开关的字幕轨（或已烧进画面）。
