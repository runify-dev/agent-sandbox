#!/bin/sh
# pptx 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 覆盖 SKILL.md 里的主流程：pptxgenjs + react-icons/sharp 图标 + icons.js / charts.js + apply_theme.js
# → build.sh（validate.py、转 PDF、转图片）→ slide_text.py → thumbnail.py → add_slide.py / clean.py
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
const { icon } = require("/opt/skills/pptx/scripts/icons.js");
const { addChart, KINDS } = require("/opt/skills/pptx/scripts/charts.js");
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
  // icons.js：同一图标同一颜色两次拿到同一份；名字写错要报错并给出相近的名字
  if ((await icon("FaLeaf", "#028090")) !== (await icon("FaLeaf", "028090"))) throw new Error("icons.js 缓存没生效");
  await icon("lu/LuRocket", "FFFFFF");
  const bad = await icon("FaLeef").then(() => null, (e) => e.message);
  if (!bad || !bad.includes("FaLeaf")) throw new Error("icons.js 对错名字的报错不对：" + bad);
  // charts.js：每种图表各一页；堆叠图故意传 outEnd，应被改成 ctr，否则 validate.py 不过
  const q = ["一季度", "二季度", "三季度"];
  const one = [{ name: "收入", labels: q, values: [120, 150, 138] }];
  const two = [...one, { name: "成本", labels: q, values: [80, 95, 90] }];
  for (const kind of KINDS) {
    const slide = pres.addSlide();
    slide.addImage({ data: await icon("FaChartColumn", "028090"), x: 0.5, y: 0.3, w: 0.4, h: 0.4 });
    const data = kind === "combo" ? { bars: one, lines: [{ name: "增长率", labels: q, values: [0.05, 0.25, -0.08] }] }
      : kind === "pie" || kind === "doughnut" ? one : two;
    addChart(slide, pres, THEME, kind, data, { x: 0.5, y: 0.9, w: 9, h: 4.4, title: `图表 ${kind}`,
      ...(kind === "stackedColumn" ? { dataLabelPosition: "outEnd" } : {}), ...(kind === "combo" ? { lineFormat: "0%" } : {}) });
  }
  // log: true：跨几个数量级的数据用对数轴；有 0 或负数、或用在堆叠图上要报错
  const fib = [{ name: "F(n)", labels: ["5", "10", "20", "30"], values: [5, 55, 6765, 832040] }];
  const ls = pres.addSlide();  // 报错的两次调用也用这一页：报错发生在加图表之前，不会多出空页
  addChart(ls, pres, THEME, "line", fib, { x: 0.5, y: 0.9, w: 9, h: 4.4, title: "对数刻度", log: true, format: "#,##0" });
  const zero = [{ name: "差值", labels: ["甲", "乙"], values: [3, 0] }];
  const e1 = (() => { try { addChart(ls, pres, THEME, "column", zero, { log: true }); } catch (e) { return e.message; } })();
  if (!e1 || !e1.includes("「乙」")) throw new Error("charts.js 对数轴遇到 0 应该报错并指出是哪个点：" + e1);
  const e2 = (() => { try { addChart(ls, pres, THEME, "stackedColumn", two, { log: true }); } catch (e) { return e.message; } })();
  if (!e2 || !e2.includes("只支持")) throw new Error("charts.js 堆叠图用对数轴应该报错：" + e2);
  await pres.writeFile({ fileName: "汇报.pptx" });
  await applyTheme("汇报.pptx", THEME);
})().catch((e) => { console.error(e); process.exit(1); });
JS
node gen.js > log 2>&1 || fail "pptxgenjs 生成演示文稿（pptxgenjs、react、react-dom、react-icons、sharp 要能直接 require）"

sh "$s/build.sh" 汇报.pptx > log 2>&1 || fail "build.sh（validate.py 或渲染）没通过"
n=$(grep -c '/preview/汇报/slide-.*\.jpg$' log) || true
[ "$n" -eq 14 ] || fail "build.sh 应该打印 14 张图片路径，实际 $n"
python3 -c "import sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); sys.exit(0 if any('<c:logBase val=\"10\"/>' in z.read(n).decode() for n in z.namelist() if n.startswith('ppt/charts/chart')) else 1)" 汇报.pptx || fail "charts.js 的 log: true 没写出 <c:logBase>"
sh "$s/build.sh" gen.js 汇报.pptx --no-render > log 2>&1 || fail "build.sh 带生成脚本时没通过"
grep -q "改成 ctr" log || fail "charts.js 没有提示把堆叠图的 outEnd 改成 ctr"
echo 'process.exit(0)' > nop.js
! sh "$s/build.sh" nop.js 汇报.pptx --no-render > log 2>&1 || fail "生成脚本没写出新文件时 build.sh 应该失败"

node "$s/icons.js" search leaf > log 2>&1 && grep -q "FaLeaf" log || fail "icons.js search leaf 没找到 FaLeaf"
# SKILL.md 里提到的图标名（速查表和示例）都要存在：react-icons 升级改名时在这里失败
names=$(grep -o '`\(Fa\|Md\|Lu\|Tb\)[A-Z][A-Za-z0-9]*`' /opt/skills/pptx/SKILL.md | tr -d '`' | sort -u)
[ "$(echo "$names" | wc -l)" -gt 80 ] || fail "SKILL.md 速查表里的图标名太少，是不是格式变了"
node "$s/icons.js" check $names > log 2>&1 || fail "SKILL.md 里有不存在的图标名"
! node "$s/icons.js" check FaNoSuchIcon > log 2>&1 || fail "icons.js check 对不存在的名字应该失败"
python3 "$s/slide_text.py" 汇报.pptx > out.md 2> log || fail "slide_text.py"
grep -q "季度经营汇报" out.md && grep -q "演讲者备注" out.md || fail "slide_text.py 输出里缺标题或备注"
grep -q "增长率" out.md || fail "slide_text.py 输出里缺组合图的数据"

python3 "$s/thumbnail.py" 汇报.pptx thumbs > log 2>&1 || fail "thumbnail.py"
[ -s thumbs-1.jpg ] && [ -s thumbs-2.jpg ] || fail "thumbnail.py 超过 12 页应该分成 thumbs-1.jpg、thumbs-2.jpg"

python3 "$s/add_slide.py" 汇报.pptx slide1.xml -o added.pptx > log 2>&1 || fail "add_slide.py"
python3 "$s/office/validate.py" added.pptx > log 2>&1 || fail "add_slide.py 的输出没通过 validate.py"
python3 -I -c 'import zipfile,sys; n = [f for f in zipfile.ZipFile(sys.argv[1]).namelist() if f.startswith("ppt/slides/slide")]; assert len(n) == 15, n' added.pptx \
    || fail "add_slide.py 之后应该有 15 页"

echo "pptx ok"
