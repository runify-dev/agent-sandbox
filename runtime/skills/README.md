# 内置技能

这里的每个目录是一个内置技能，构建镜像时复制到 `/opt/skills/`（只读），模型用 `ctx skills --search` 搜到后读它的 `SKILL.md`。
规范见项目 README 的"内置技能"一节。

## 来源

`docx`、`xlsx`、`pptx`、`pdf`（document-skills）和 `slack-gif-creator`、`canvas-design`、`theme-factory` 改编自 Anthropic 的技能仓库：

- 仓库：https://github.com/anthropics/skills
- 版本：commit `c82f95bc9d46711013adb11f692bcd915f559ce0`
- 许可证：Apache License 2.0，每个技能目录里的 `LICENSE.txt` 是原文

`svg-creation` 改编自社区仓库 dvy1987/agent-loom：

- 仓库：https://github.com/dvy1987/agent-loom（技能在 `.agents/skills/svg-creation/`）
- 版本：commit `54960e6b73986113709765f8515650589be64198`
- 许可证：MIT，`svg-creation/LICENSE.txt` 是原文

`manim-skill` 改编自社区仓库 Yusuke710/manim-skill：

- 仓库：https://github.com/Yusuke710/manim-skill（技能在 `skills/manim-skill/`）
- 版本：commit `a0048d9e265499038f34a9aa58ff16d306b5034c`
- 许可证：MIT，`manim-skill/LICENSE.txt` 是原文

### 改动

脚本（`scripts/`、`LICENSE.txt`、模板和 schema）和上游一致，没有修改。改动的只有说明文档，修改过的文件开头都有注释说明：

- `SKILL.md`：
  - `description` 前加了中文描述，`ctx skills` 搜索主要靠它匹配
  - 脚本路径从"相对技能目录"改成 `/opt/skills/<技能名>/scripts/` 的绝对路径（模型的当前目录是 `/opt/workspace`）
  - "依赖缺了就 `npm install` / `pip install`"改成禁止安装：本沙箱的依赖都预装在镜像里
  - 末尾加了"agent-sandbox 补充说明"：工作目录和交付、Node 的 `NODE_PATH` 和 CommonJS、中文字体（镜像里只有文泉驿）等
- `slack-gif-creator/SKILL.md`：代码示例加了 `sys.path.insert` 一行，core 模块才能从技能目录导入；补充说明里写了中文字体（`draw_text` 用的默认字体没有中文）和其他聊天软件的表情限制
- `canvas-design/SKILL.md`：字体目录改成绝对路径；"需要什么字体就下载"改成只用已有字体；补充说明里写了可用的绘图库、中文字体（canvas-fonts 里都是西文字体，各自带 OFL 许可证）和检查方法
- `theme-factory/SKILL.md`：`theme-showcase.pdf`、`themes/` 改成绝对路径；补充说明里写了怎么把示例 PDF 发给用户、主题名中文对照、中文字体替换和怎么套到 pptx / docx 上
- `svg-creation/SKILL.md`：删去了调用原仓库其他技能和写原项目日志的步骤；位图转矢量改成说明沙箱里没有 vtracer / Potrace；交付改成保存到 `output/` 并上传；补充说明里写了"画完必须渲染查看"、中文字体、动画只能在浏览器里看、逐帧合成 GIF，以及 references 里提到但沙箱没有的工具。`references/github-safe-smil.md` 的 DNA 示例用了 `xlink:href` 却没声明 `xmlns:xlink`，严格的 XML 解析会失败，补上了声明；`references/` 其余内容没改。新增 `scripts/svgkit.py`：检查 XML、`viewBox`、脚本 / 事件 / 外部链接、重复 id、中文字体，用 rsvg-convert 渲染 PNG，逐帧合成 GIF
- `manim-skill/SKILL.md`：配音改用镜像里预装的离线 Kokoro 中文模型，默认中文女声，旁白按中文口语写（公式写成读法）；会话目录改到 `output/`；中文改用 `Text` + 文泉驿（LaTeX 没装中文支持）；Phase 5 同时合入配音和字幕（字幕轨或烧进画面）；网页预览器改成抽帧检查；补充说明里写了分辨率、配音、字幕节奏和交付方式
- `manim-skill/tools/`：`lint-subtitles.py` 未改；`tts-generate.py` 的命令行和输出格式不变，合成后端从 kokoro 包（依赖 PyTorch、运行时联网下载模型）换成 sherpa-onnx + 预装模型，加了 `--speed`、`--pause`、`--list-voices`；没带 `video_viewer.py`；新增 `merge-subtitles.py`：按场景时长合并各场景的 .srt
- 配音模型：Kokoro v1.1-zh（[hexgrad/Kokoro-82M-v1.1-zh](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh)，Apache 2.0）的 sherpa-onnx 打包版 [csukuangfj/kokoro-multi-lang-v1_1](https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1)，固定在 commit `423bfb9`，构建时下载到 `/opt/models/kokoro-multi-lang-v1_1`，文件清单和 SHA256 在 `runtime/models/kokoro-multi-lang-v1_1.sha256`（升级模型时重新生成）
- `pdf/FORMS.md`、`pdf/REFERENCE.md`：脚本路径改成绝对路径；pdf-lib 的 ESM `import` 改成 `require`
- 新增 `test.sh`（每个技能一个）：构建镜像时用沙箱用户跑一遍主流程，失败则构建失败

### 升级

1. 下载上游新版本，替换这几个技能目录（保留 `test.sh`）
2. 重新应用上面的文档改动，更新本文件和各 SKILL.md 开头注释里的 commit
3. 检查上游 SKILL.md 新提到的依赖（npm 包、pip 包、命令行工具）是否已经装进镜像
4. 构建镜像，`test.sh` 全部通过

svg-creation、manim-skill 的上游不是 Anthropic 的仓库，升级时同样替换目录（保留我们加的脚本和 `test.sh`），重新应用上面的改动。manim 升级大版本前先在本地试跑 manim-skill 的 test.sh
