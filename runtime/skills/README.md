# 内置技能

这里的每个目录是一个内置技能，构建镜像时复制到 `/opt/skills/`（只读），模型用 `ctx skills --search` 搜到后读它的 `SKILL.md`。
规范见项目 README 的"内置技能"一节。

## 来源

`docx`、`xlsx`、`pptx`、`pdf` 改编自 Anthropic 的 document-skills：

- 仓库：https://github.com/anthropics/skills
- 版本：commit `c82f95bc9d46711013adb11f692bcd915f559ce0`
- 许可证：Apache License 2.0，每个技能目录里的 `LICENSE.txt` 是原文

### 改动

脚本（`scripts/`、`LICENSE.txt`、模板和 schema）和上游一致，没有修改。改动的只有说明文档，修改过的文件开头都有注释说明：

- `SKILL.md`：
  - `description` 前加了中文描述，`ctx skills` 搜索主要靠它匹配
  - 脚本路径从"相对技能目录"改成 `/opt/skills/<技能名>/scripts/` 的绝对路径（模型的当前目录是 `/opt/workspace`）
  - "依赖缺了就 `npm install` / `pip install`"改成禁止安装：本沙箱的依赖都预装在镜像里
  - 末尾加了"agent-sandbox 补充说明"：工作目录和交付、Node 的 `NODE_PATH` 和 CommonJS、中文字体（镜像里只有文泉驿）等
- `pdf/FORMS.md`、`pdf/REFERENCE.md`：脚本路径改成绝对路径；pdf-lib 的 ESM `import` 改成 `require`
- 新增 `test.sh`（每个技能一个）：构建镜像时用沙箱用户跑一遍主流程，失败则构建失败

### 升级

1. 下载上游新版本，替换四个目录（保留 `test.sh`）
2. 重新应用上面的文档改动，更新本文件和各 SKILL.md 开头注释里的 commit
3. 检查上游 SKILL.md 新提到的依赖（npm 包、pip 包、命令行工具）是否已经装进镜像
4. 构建镜像，`test.sh` 全部通过
