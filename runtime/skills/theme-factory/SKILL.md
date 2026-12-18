---
name: theme-factory
description: "主题配色和字体搭配：10 套预设主题（配色方案、色板、标题和正文字体），给 PPT、Word、报告、网页、海报统一风格、换配色，也能按描述生成新主题。 Toolkit for styling artifacts with a theme. These artifacts can be slides, docs, reportings, HTML landing pages, etc. There are 10 pre-set themes with colors/fonts that you can apply to any artifact that has been creating, or can generate a new theme on-the-fly."
related: pptx, docx
license: Complete terms in LICENSE.txt
---
<!--
本文件改编自 Anthropic 的 theme-factory 技能（https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/theme-factory），Apache License 2.0，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：frontmatter 加了 related（常配合的技能，ctx skills 搜索结果里列出）；description 前加了中文描述（ctx skills 搜索用）；theme-showcase.pdf 和 themes/ 改成绝对路径；末尾加了"agent-sandbox 补充说明"一节。正文其余内容未改。
-->


# Theme Factory Skill

This skill provides a curated collection of professional font and color themes themes, each with carefully selected color palettes and font pairings. Once a theme is chosen, it can be applied to any artifact.

## Purpose

To apply consistent, professional styling to presentation slide decks, use this skill. Each theme includes:
- A cohesive color palette with hex codes
- Complementary font pairings for headers and body text
- A distinct visual identity suitable for different contexts and audiences

## Usage Instructions

To apply styling to a slide deck or other artifact:

1. **Show the theme showcase**: Display the `/opt/skills/theme-factory/theme-showcase.pdf` file to allow users to see all available themes visually. Do not make any modifications to it; simply show the file for viewing.
2. **Ask for their choice**: Ask which theme to apply to the deck
3. **Wait for selection**: Get explicit confirmation about the chosen theme
4. **Apply the theme**: Once a theme has been chosen, apply the selected theme's colors and fonts to the deck/artifact

## Themes Available

The following 10 themes are available, each showcased in `theme-showcase.pdf`:

1. **Ocean Depths** - Professional and calming maritime theme
2. **Sunset Boulevard** - Warm and vibrant sunset colors
3. **Forest Canopy** - Natural and grounded earth tones
4. **Modern Minimalist** - Clean and contemporary grayscale
5. **Golden Hour** - Rich and warm autumnal palette
6. **Arctic Frost** - Cool and crisp winter-inspired theme
7. **Desert Rose** - Soft and sophisticated dusty tones
8. **Tech Innovation** - Bold and modern tech aesthetic
9. **Botanical Garden** - Fresh and organic garden colors
10. **Midnight Galaxy** - Dramatic and cosmic deep tones

## Theme Details

Each theme is defined in the `/opt/skills/theme-factory/themes/` directory with complete specifications including:
- Cohesive color palette with hex codes
- Complementary font pairings for headers and body text
- Distinct visual identity suitable for different contexts and audiences

## Application Process

After a preferred theme is selected:
1. Read the corresponding theme file from the `/opt/skills/theme-factory/themes/` directory
2. Apply the specified colors and fonts consistently throughout the deck
3. Ensure proper contrast and readability
4. Maintain the theme's visual identity across all slides

## Create your Own Theme
To handle cases where none of the existing themes work for an artifact, create a custom theme. Based on provided inputs, generate a new theme similar to the ones above. Give the theme a similar name describing what the font/color combinations represent. Use any basic description provided to choose appropriate colors/fonts. After generating the theme, show it for review and verification. Following that, apply the theme as described above.

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **给用户看主题**：沙箱里不能直接展示文件。把 `/opt/skills/theme-factory/theme-showcase.pdf` 复制到 `output/` 再调用 `upload`，让用户打开挑选；同时用文字列出 10 个主题的中文名和适用场景，方便用户直接回复编号。用户已经说了想要的风格（如"科技感""稳重"）时，直接推荐一两个，不用先发 PDF。
- **主题名中文对照**：Ocean Depths 深海、Sunset Boulevard 日落大道、Forest Canopy 森林、Modern Minimalist 现代极简、Golden Hour 金色时光、Arctic Frost 极地霜雪、Desert Rose 沙漠玫瑰、Tech Innovation 科技创新、Botanical Garden 植物园、Midnight Galaxy 午夜星河。
- **字体要换成中文字体**：主题文件里的 DejaVu、FreeSans、FreeSerif 都是西文字体，中文文档按下面换：
  - PPT / Word（由用户的 Office 渲染）：标题 `微软雅黑` 或 `黑体`，正文 `微软雅黑`（PPT）或 `宋体`（Word）；西文仍可用 Arial。
  - 在沙箱里直接渲染的作品（PNG、reportlab 的 PDF、海报）：中文只有文泉驿（正黑做标题、微米黑做正文）。沙箱里没有 FreeSans / FreeSerif，用 DejaVu Sans / DejaVu Serif 代替。
- **和其他技能配合**：
  - pptx：把主题色填进 pptx 技能里的 `THEME.colors`（`dk1`、`lt1`、`accent1`…），pptxgenjs 的颜色**不带 `#`**。
  - docx：颜色用在标题样式、表头底纹（`shading.fill`）、强调文字上，同样不带 `#`。
  - 网页 / HTML：直接用带 `#` 的十六进制，写成 CSS 变量。
