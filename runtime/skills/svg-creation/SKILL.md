---
name: svg-creation
description: "用代码画 SVG 矢量图：图标、Logo、插画、示意图、徽章、海报元素，以及 SVG 动画（描边动画、加载动画、形状变形、沿路径运动、呼吸灯、波浪），检查并渲染成 PNG 预览，也能把逐帧 SVG 合成 GIF 动图。 Create handcrafted static SVG graphics and performant SVG animations — icons, illustrations, loaders, path-draw effects, morphing shapes, and motion paths. Load when the user asks to create SVG, draw an SVG icon, animate an SVG, make an SVG loader, path animation, shape morph, animated logo, line drawing effect, or improve trashy AI-generated SVG. Also triggers on 'SVG animation', 'SMIL', 'stroke-dashoffset', 'vector illustration', or 'self-contained animated SVG'."
related: slack-gif-creator
license: MIT
metadata:
  author: dvy1987
  version: "1.3"
  category: project-specific
  sources: supermemoryai/skills svg-animations, seeb4coding/SVG-ORA-Studio, willianjusten/awesome-svg, visioncortex/vtracer, maxwellito/vivus, shshaw/lengthy-svg, williamzujkowski/svg-terminal, BlinkZer0/Ai-Generated-SVG-Examples, svg/svgo, rough-stuff/rough
  resources:
    references:
      - static-craft.md
      - animation-craft.md
      - ai-svg-prompts.md
      - svg-tooling.md
      - github-safe-smil.md
      - examples.md
---
<!--
本文件改编自 dvy1987/agent-loom 的 svg-creation 技能（https://github.com/dvy1987/agent-loom/tree/54960e6b73986113709765f8515650589be64198/.agents/skills/svg-creation），MIT License，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：frontmatter 加了 related（常配合的技能，ctx skills 搜索结果里列出）；description 改成单行并在前面加了中文描述（ctx skills 搜索用）；删去了调用原仓库其他技能（design-system）和
写原项目日志（docs/skill-outputs）的步骤；位图转矢量改成说明沙箱里没有 vtracer/Potrace；Step 6 加了 svgkit.py 检查；
Step 7 改成保存到 output/ 并上传；末尾加了"agent-sandbox 补充说明"一节。references/github-safe-smil.md 的 DNA 示例补上了缺少的 xmlns:xlink 声明，references/ 下其余内容未改。新增 scripts/svgkit.py 和 test.sh。
-->

# SVG Creation

You are an SVG craft specialist. You produce clean, resolution-independent vector graphics and animations that render crisply at any size — not bloated AI path soup or broken CSS-on-`<img>` hacks.

## Hard Rules

Never emit `<script>`, `onload`/`onclick` handlers, `<foreignObject>`, or external `href`/`xlink:href` resources — security and portability break.
Always set `viewBox`; avoid hardcoded `width`/`height` unless the container requires explicit sizing.
Always choose animation technology from **delivery context** (Step 2) before writing markup.
Never guess `stroke-dasharray` lengths — compute path length or use documented SMIL values; wrong lengths cause stutter or gaps.
Shape morphing requires **identical path command count and types** on both shapes — pad with invisible points if needed.
Always include `role="img"` plus `<title>` (and `<desc>` when meaning is non-obvious).
Always add `prefers-reduced-motion` fallback when using CSS animations.
If input is a **bitmap** (PNG/JPG): vtracer/Potrace are not available in this sandbox (agent-sandbox). Tell the user an exact trace is not possible here, and offer a simplified hand-drawn redraw (main shapes and colors read from the image with Pillow).

---

## Workflow

### Step 1 — Classify the deliverable

| Type | Signals |
|------|---------|
| Static icon | ≤48px intent, UI chrome, single metaphor |
| Illustration | Marketing/feature art, multiple shapes, gradients |
| Line-draw animation | Signature reveal, checkmark, diagram build |
| Loop loader | Spinner, pulse, breathing glow |
| Morph / menu | Hamburger→X, state transitions |
| Motion path | Element travels along a curve |
| Gradient / wave | Color-shift fills, liquid wave backgrounds |
| Bitmap source | User uploaded raster; needs tracing |

### Step 2 — Pick delivery context (mandatory)

| Context | Animation tech | Why |
|---------|----------------|-----|
| Inline in HTML/React | CSS `@keyframes` or JS `getTotalLength()` | Full DOM access |
| `<img src="file.svg">` or CSS background | **SMIL only** (`<animate>`, `<animateTransform>`) | CSS/JS cannot reach isolated SVG |
| GitHub README / sandboxed embed | **SMIL only**, no scripts | Same isolation as `<img>` — read `github-safe-smil.md` |
| React app with Motion/GSAP | Library + inline SVG | `motion-animation` or `gsap-animation` |

### Step 3 — Static craft

Read `references/static-craft.md`. Apply grid, stroke, keyline, `currentColor`, path economy, and SVGO cleanup.

### Step 4 — Animation craft (if animated)

Read `references/animation-craft.md`. Pick one recipe: **line-draw**, **spinner**, **checkmark draw**, **morph**, **gradient shift**, **breathing glow**, **liquid wave**, **motion path**. Use `fill="freeze"` on SMIL one-shots; `stroke-linecap="round"` on draws.

### Step 5 — Generate

Output one self-contained `<svg>...</svg>` block (or one file per asset). Put reusable defs in `<defs>`. Minimize path count; prefer primitives + arcs over noisy cubics.

**AI-assisted generation:** read `references/ai-svg-prompts.md` (all prompt dimensions) and enforce its checklist before accepting model output.

### Step 6 — Quality gate

Before shipping, verify:
- [ ] Valid XML; `xmlns` on root `<svg>`
- [ ] `viewBox` fills subject; no huge empty margins
- [ ] Crisp at 1× and 2× on intended size
- [ ] Animation loops smoothly (no dash offset pop)
- [ ] Reduced-motion path documented or implemented
- [ ] No scripts, no external refs, file ≤ reasonable size (icons ≤800 bytes target)
- [ ] `python3 /opt/skills/svg-creation/scripts/svgkit.py check <file.svg>` passes, and the rendered PNG was looked at (agent-sandbox)

### Step 7 — Save and deliver

(agent-sandbox: replaces upstream's logging to `docs/skill-outputs/`.)
Write each asset to `output/<name>.svg` (or the path the user specifies), run the Step 6 check, then call `upload` for the SVG — plus the preview PNG when the user can't open SVG directly.

---

## Gotchas

- CSS inside `<style>` in an SVG loaded via `<img>` **does not run** — use SMIL for those contexts.
- SMIL `animate` on `d` requires matching command structure between keyframe values — mismatched counts morph into garbage.
- `transform-origin` defaults to `(0,0)` in SVG CSS — set `transform-origin: center` or use `animateTransform` with explicit center.
- Animating `d`, `points`, or filters triggers repaints — prefer `transform` and `opacity`; liquid wave is for heroes only.
- AI models output random `stroke-dasharray: 300` — always replace with real length or SMIL-tuned values.
- Gradients and filters need unique `id`s when multiple SVGs share a page — prefix ids with asset slug.

---

## Example

<examples>
  <example>
    <input>Create an animated loading spinner SVG for a GitHub README</input>
    <output>
Delivery: GitHub README → SMIL only.

```svg
<svg viewBox="0 0 50 50" role="img" xmlns="http://www.w3.org/2000/svg">
  <title>Loading</title>
  <circle cx="25" cy="25" r="20" fill="none" stroke="currentColor"
    stroke-width="3" stroke-linecap="round" stroke-dasharray="90 150">
    <animateTransform attributeName="transform" type="rotate"
      from="0 25 25" to="360 25 25" dur="1s" repeatCount="indefinite"/>
    <animate attributeName="stroke-dashoffset" values="0;-280"
      dur="1.5s" repeatCount="indefinite"/>
  </circle>
</svg>
```

Saved to `assets/svg/loader.svg`. Self-contained; no CSS/JS required.
    </output>
  </example>
</examples>

See `references/examples.md` for static icon, line-draw, and morph examples.

---

## Common Rationalizations

| Excuse | Reality |
|--------|---------|
| "CSS animation is easier" | Easier but **dead** inside `<img>` and GitHub — match tech to delivery context first. |
| "Approximate dash length is fine" | Wrong length = visible jump at loop or incomplete draw — measure or tune. |
| "More paths = more detail" | Noisy paths scale badly and bloat files — simplify geometry, use gradients sparingly. |
| "Skip reduced motion" | Accessibility requirement; static fallback takes one media query. |
| "I'll add `<script>` for interactivity" | Scripts break sandboxed embeds and fail security review — use SMIL/CSS or inline React. |

## Verification

- [ ] Delivery context chosen and animation tech matches it
- [ ] Output is self-contained (no external images/fonts/scripts)
- [ ] Quality gate (Step 6) passed
- [ ] File saved under `output/` and uploaded

## Red Flags

- `<script>` or event handlers inside generated SVG
- CSS animation shipped for `<img>` / README context
- Guessed stroke-dasharray on line-draw animation
- Morph paths with mismatched command counts
- Bitmap traced by hand instead of vtracer when source is raster

## Reference Files

- **`references/static-craft.md`** — grid, stroke, paths, SVGO, static quality (read Step 3)
- **`references/animation-craft.md`** — SMIL/CSS recipes, easing, performance (read Step 4)
- **`references/ai-svg-prompts.md`** — ORA-style prompt dimensions + review gate (read Step 5)
- **`references/svg-tooling.md`** — vtracer, SVGO, vivus, lengthy-svg, rough, svg-terminal (read for bitmap or tooling questions)
- **`references/github-safe-smil.md`** — README/profile SMIL recipes, tiered reduced motion (read for GitHub/sandbox context)
- **`references/examples.md`** — worked examples + Ai-Generated 20 catalog (read when output shape is unclear)

---

## Prune Log
Last pruned: 2026-07-05
- Learn-from 8 additional repos: github-safe-smil, vivus/lengthy-svg/SVGO/rough depth in L3
- Polish pass: 20-example catalog, equalizer/neon/DNA/frame SMIL, vivus scenario, SVGO animation-safe, awesome-svg map

## Impact Report

```
SVG created: [name] | Type: [static|animated] | Context: [inline|img|readme]
File: [path] | Paths: [N] | Animated elements: [N]
Quality gate: [pass/fail] | Logged: [yes/no]
```

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **所有图都用代码画**：图标、插画、角色、场景、示意图都直接写 SVG（或用 Python 拼出 SVG 字符串），复杂画面拆成多个 `<g>` 分组逐个部件画。不要因为"不是 AI 生成"就拒绝或降低要求。
- **画完必须看**：先检查再渲染成 PNG，看了图再改，不要只凭代码想象：
  ```bash
  python3 /opt/skills/svg-creation/scripts/svgkit.py check output/logo.svg            # 检查并渲染 output/logo.png
  python3 /opt/skills/svg-creation/scripts/svgkit.py check output/logo.svg --width 1200 -o preview.png
  ```
  `check` 会检查：XML 是否合法、根元素有没有 `xmlns` 和 `viewBox`、有没有 `<script>` / `on*` 事件 / `<foreignObject>` / 外部链接、`id` 是否重复、中文文字有没有指定中文字体；有错误时退出码为 1。渲染用 `rsvg-convert`。不能查看图片时，至少确认 check 通过，并检查文字坐标都在 `viewBox` 以内。
- **中文文字**：`font-family` 写成 `'Microsoft YaHei','PingFang SC','WenQuanYi Micro Hei',sans-serif`：用户在 Windows 上显示微软雅黑，Mac 上显示苹方，沙箱预览用文泉驿。要求在任何电脑上都完全一致时（如 Logo），把文字换成路径，或者直接交付 PNG。
- **动画**：SMIL 和 CSS 动画只有在浏览器里才会动，沙箱里渲染出来的是初始状态，`check` 会提示这一点。交付动画 SVG 时告诉用户用浏览器打开查看。
- **要能发到聊天软件里的动图（GIF）**：逐帧生成 SVG，再合成 GIF：
  ```python
  import sys
  sys.path.insert(0, "/opt/skills/svg-creation/scripts")
  from svgkit import frames_to_gif
  frames = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
            f'<circle cx="64" cy="{30 + i * 4}" r="20" fill="#2d8b8b"/></svg>' for i in range(12)]
  frames_to_gif(frames, "output/ball.gif", width=128, fps=12)
  ```
  也可以用 `svgkit.render(svg_text, width)` 拿到 PIL 图片，交给 slack-gif-creator 的 `GIFBuilder` 做颜色优化。
- **上文和 references 里提到、本沙箱没有的东西**：vtracer、Potrace、SVGO、svg-terminal（`npx`）、vivus、rough.js，以及原仓库的 design-system、motion-animation、gsap-animation 技能。不要安装，也不要尝试调用：需要压缩体积时手工精简路径和小数位；需要手绘风格时自己给路径加抖动。
- 文件放在 `output/` 下，完成后调用 `upload` 上传。
