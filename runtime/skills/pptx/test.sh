#!/bin/sh
# pptx 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 覆盖 SKILL.md 里的主流程：pptxgenjs + react-icons/sharp 图标 + apply_theme.js → validate.py → slide_text.py
# → thumbnail.py → add_slide.py / clean.py
set -eu
s=/opt/skills/pptx/scripts
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "pptx 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }

cat > gen.js <<'JS'
const pptxgen = require("pptxgenjs");
const React = require("react");
const ReactDOMServer = require("react-dom/server");
const sharp = require("sharp");
const { FaChartLine } = require("react-icons/fa");
const { applyTheme } = require("/opt/skills/pptx/scripts/apply_theme.js");
const THEME = { name: "测试主题", headFontFace: "Microsoft YaHei", bodyFontFace: "Microsoft YaHei",
  colors: { dk1: "1E2761", lt1: "FFFFFF", dk2: "36454F", lt2: "F2F2F2", accent1: "028090", accent2: "00A896",
    accent3: "02C39A", accent4: "F96167", accent5: "F9E795", accent6: "2F3C7E", hlink: "028090", folHlink: "6D2E46" } };
(async () => {
  const svg = ReactDOMServer.renderToStaticMarkup(React.createElement(FaChartLine, { color: "#028090", size: 256 }));
  const png = await sharp(Buffer.from(svg)).png().toBuffer();
  const pres = new pptxgen();
  pres.layout = "LAYOUT_16x9";
  pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
  const C = pres.SchemeColor;
  for (const [title, body] of [["季度经营汇报", "收入同比增长 12%"], ["下一步计划", "扩大华南市场"]]) {
    const slide = pres.addSlide();
    slide.addText(title, { x: 0.5, y: 0.4, w: 9, h: 0.8, fontSize: 32, bold: true, color: C.text1, fontFace: "Microsoft YaHei", isTextBox: true });
    slide.addText(body, { x: 0.5, y: 1.5, w: 6, h: 0.6, fontSize: 16, color: C.text2, fontFace: "Microsoft YaHei", isTextBox: true });
    slide.addImage({ data: "image/png;base64," + png.toString("base64"), x: 7.5, y: 1.5, w: 1.5, h: 1.5 });
    slide.addNotes("演讲者备注：" + title);
  }
  await pres.writeFile({ fileName: "汇报.pptx" });
  await applyTheme("汇报.pptx", THEME);
})().catch((e) => { console.error(e); process.exit(1); });
JS
node gen.js > log 2>&1 || fail "pptxgenjs 生成演示文稿（pptxgenjs、react、react-dom、react-icons、sharp 要能直接 require）"

python3 "$s/office/validate.py" 汇报.pptx > log 2>&1 || fail "validate.py 没通过"
python3 "$s/slide_text.py" 汇报.pptx > out.md 2> log || fail "slide_text.py"
grep -q "季度经营汇报" out.md && grep -q "演讲者备注" out.md || fail "slide_text.py 输出里缺标题或备注"

python3 "$s/thumbnail.py" 汇报.pptx thumbs > log 2>&1 || fail "thumbnail.py"
[ -s thumbs.jpg ] || fail "thumbnail.py 没生成 thumbs.jpg"

python3 "$s/add_slide.py" 汇报.pptx slide1.xml -o added.pptx > log 2>&1 || fail "add_slide.py"
python3 "$s/office/validate.py" added.pptx > log 2>&1 || fail "add_slide.py 的输出没通过 validate.py"
python3 -I -c 'import zipfile,sys; n = [f for f in zipfile.ZipFile(sys.argv[1]).namelist() if f.startswith("ppt/slides/slide")]; assert len(n) == 3, n' added.pptx \
    || fail "add_slide.py 之后应该有 3 页"

echo "pptx ok"
