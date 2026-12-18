// agent-sandbox 加的（不是上游文件）：一行加一个样式统一、不会写坏文件的原生图表。
// SKILL.md「Creating with pptxgenjs — gotchas」里图表的那些坑都在这里处理好了：
// 每次新建选项对象（pptxgenjs 会改写传入的对象）、堆叠图数据标签只用 ctr、双轴组合图同时给 valAxes 和 catAxes、
// 只接受 hex 的选项（网格线）写 hex、其余颜色用主题色、图表文字用主题字体（默认是写死的 Arial）。
//
//   const { addChart } = require("/opt/skills/pptx/scripts/charts.js");
//   addChart(slide, pres, THEME, "column", [{ name: "收入", labels: ["Q1", "Q2"], values: [120, 150] }],
//            { x: 0.5, y: 1.3, w: 5.5, h: 3.6, title: "季度收入（万元）" });
//
// 种类：column 柱形 · bar 条形 · stackedColumn / stackedBar 堆叠 · percentColumn / percentBar 百分比堆叠 ·
//       line 折线 · area 面积 · pie 饼图 · doughnut 环形 · combo 柱形 + 折线（双轴）
// combo 的 data 是 { bars: [系列…], lines: [系列…] }，折线默认走右侧第二根轴（lineFormat 设它的数字格式）；
//       两组单位相同、想共用一根轴时传 { secondary: false }。
//
// 选项：pptxgenjs 的任何图表选项都能写，写了就覆盖默认值；另外几个简写：
//   title: "标题"           显示图表标题
//   format: "#,##0" / "0%"  数据标签和数值轴的数字格式（combo 里只管柱形）；lineFormat 管 combo 的折线和右轴
//   labels: false            不显示数据标签（默认显示；面积图默认不显示，要显示写 true）
//   legend: true / false     默认多系列和饼图显示、单系列不显示
//   onDark: true             图表放在深色底上：文字换成浅色
//   colors: ["accent2", …]  系列颜色，默认 accent1…accent6
//   log: true                数值轴用对数刻度（以 10 为底；写数字如 log: 2 换底数）。只用于 column、bar、line，
//                            所有值都要大于 0，否则直接报错。数据从个位数跨到几十万、线性轴上小值贴在底部看不见时用它，
//                            标题里写明"对数刻度"；几条线贴得很近时标签会叠在一起，加 labels: false
//
// 默认用主题色（accent1…、tx1/tx2），所以 pres.writeFile() 之后要照常调用 applyTheme，颜色才是 THEME 里的颜色。
"use strict";

const ACCENTS = ["accent1", "accent2", "accent3", "accent4", "accent5", "accent6"];
const KINDS = ["column", "bar", "stackedColumn", "stackedBar", "percentColumn", "percentBar", "line", "area", "pie", "doughnut", "combo"];

function mix(a, b, t) {
	const p = (h) => [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
	const [x, y] = [p(a), p(b)];
	return x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, "0")).join("").toUpperCase();
}

function hexOf(THEME, slot, fallback) {
	const c = ((THEME && (THEME.colors || THEME)) || {})[slot];
	return typeof c === "string" && /^#?[0-9A-Fa-f]{6}$/.test(c) ? c.replace("#", "").toUpperCase() : fallback;
}

// 所有图表共用的文字、轴、网格线样式：每次调用都新建，不共享对象
function base(THEME, o) {
	const dk = hexOf(THEME, "dk2", "44546A");
	const lt = hexOf(THEME, "lt1", "FFFFFF");
	const text = o.onDark ? "bg1" : "tx2";
	const grid = o.onDark ? mix(lt, hexOf(THEME, "dk1", "000000"), 0.7) : mix(dk, lt, 0.85);
	const font = "+mn-lt";
	const out = {
		catAxisLabelColor: text, catAxisLabelFontFace: font, catAxisLabelFontSize: 11,
		valAxisLabelColor: text, valAxisLabelFontFace: font, valAxisLabelFontSize: 10,
		dataLabelColor: text, dataLabelFontFace: font, dataLabelFontSize: 10,
		legendColor: text, legendFontFace: font, legendFontSize: 11, legendPos: "b",
		valGridLine: { color: grid, size: 0.75 },
		catGridLine: { style: "none" },
		catAxisLineShow: false, valAxisLineShow: false,
	};
	if (o.title) Object.assign(out, { showTitle: true, title: o.title, titleColor: o.onDark ? "bg1" : "tx1", titleFontFace: "+mj-lt", titleFontSize: 14 });
	if (o.format) Object.assign(out, { dataLabelFormatCode: o.format, valAxisLabelFormatCode: o.format });
	return out;
}

const SHORTHANDS = ["title", "format", "lineFormat", "labels", "legend", "onDark", "colors", "secondary", "log"];
const LOG_KINDS = ["column", "bar", "line"];

// 对数轴：0 和负数在对数轴上没有位置，PowerPoint 会画错或报错，所以先查一遍；堆叠、饼图、组合图不支持
function logBaseOf(kind, data, o) {
	const base = o.log === true ? 10 : o.log || o.valAxisLogScaleBase;
	if (!base) return null;
	if (!LOG_KINDS.includes(kind)) {
		throw new Error(`addChart：对数轴（log）只支持 ${LOG_KINDS.join("、")}，${kind} 不行。组合图拆成两张图，或者改画比值、百分比`);
	}
	if (!Number.isFinite(base) || base < 2 || base > 1000) throw new Error(`addChart：对数轴的底数要在 2 到 1000 之间，现在是 ${JSON.stringify(base)}`);
	for (const s of data) {
		(s.values || []).forEach((v, i) => {
			if (!(v > 0)) {
				throw new Error(`addChart：对数轴上所有值都要大于 0，系列「${s.name}」的「${(s.labels || [])[i] ?? i}」是 ${v}。` +
					"去掉这个点，或者不用对数轴（比如改画误差百分比）");
			}
		});
	}
	return base;
}

function rest(o) {
	const r = structuredClone(o);
	for (const k of SHORTHANDS) delete r[k];
	return r;
}

function addChart(slide, pres, THEME, kind, data, opts = {}) {
	if (!KINDS.includes(kind)) throw new Error(`addChart：不认识的图表种类 ${JSON.stringify(kind)}，可选：${KINDS.join(", ")}`);
	const o = structuredClone(opts);
	const colors = o.colors ? [...o.colors] : [...ACCENTS];
	const labels = o.labels !== false;
	const C = pres.charts;

	if (kind === "combo") {
		if (o.log || o.valAxisLogScaleBase) logBaseOf(kind, data, o);
		return addCombo(slide, pres, THEME, data, o, colors, labels);
	}
	if (!Array.isArray(data) || !data.length) throw new Error("addChart：data 要是系列数组 [{ name, labels, values }]");

	const series = data.length;
	const opt = base(THEME, o);
	let type;
	if (/^(column|bar|stacked|percent)/.test(kind)) {
		type = C.BAR;
		const grouping = kind.startsWith("stacked") ? "stacked" : kind.startsWith("percent") ? "percentStacked" : "clustered";
		Object.assign(opt, {
			barDir: /Column$|^column$/.test(kind) ? "col" : "bar",
			barGrouping: grouping,
			barGapWidthPct: 60,
			// 单系列柱形图给多个 chartColors 只接受 hex：单系列就只给一个颜色
			chartColors: series === 1 ? [colors[0]] : colors,
			showValue: labels,
		});
		if (grouping === "clustered") opt.dataLabelPosition = "outEnd";
		else Object.assign(opt, { dataLabelPosition: "ctr", dataLabelColor: "bg1" });
		// 条形图默认从下往上排（第一个类别在最底下）：倒过来，和表格、读的顺序一致
		if (opt.barDir === "bar") opt.catAxisOrientation = "maxMin";
		if (grouping === "percentStacked" && !o.format) Object.assign(opt, { valAxisLabelFormatCode: "0%" });
	} else if (kind === "line" || kind === "area") {
		type = kind === "line" ? C.LINE : C.AREA;
		// 面积图的标签落在色块中间看不清，默认不显示
		Object.assign(opt, { chartColors: colors, showValue: kind === "line" ? labels : o.labels === true });
		if (kind === "line") Object.assign(opt, { lineSize: 2.5, lineDataSymbol: "circle", lineDataSymbolSize: 7, dataLabelPosition: "t" });
		else Object.assign(opt, { chartColorsOpacity: 85 });
	} else {
		type = kind === "pie" ? C.PIE : C.DOUGHNUT;
		Object.assign(opt, {
			chartColors: colors, showPercent: labels, showValue: false, showLegend: true,
			dataLabelColor: "bg1", dataLabelFontSize: 11, dataLabelFormatCode: o.format || "0%",
		});
		if (kind === "pie") opt.dataLabelPosition = "bestFit";
		else opt.holeSize = 60;
		delete opt.valAxisLabelFormatCode;
	}
	if (kind !== "pie" && kind !== "doughnut") opt.showLegend = o.legend ?? series > 1;
	else if (o.legend === false) opt.showLegend = false;

	Object.assign(opt, rest(o));
	const logBase = logBaseOf(kind, data, o);
	if (logBase) opt.valAxisLogScaleBase = logBase;
	// 堆叠图上 outEnd 会写坏文件：改成 ctr
	if (/^(stacked|percent)/.test(kind) && !["ctr", "inEnd", "inBase"].includes(opt.dataLabelPosition)) {
		console.warn(`addChart：堆叠图的 dataLabelPosition 只能是 ctr / inEnd / inBase，已把 ${JSON.stringify(opt.dataLabelPosition)} 改成 ctr`);
		opt.dataLabelPosition = "ctr";
	}
	return slide.addChart(type, data, opt);
}

function addCombo(slide, pres, THEME, data, o, colors, labels) {
	const bars = data && data.bars, lines = data && data.lines;
	if (!Array.isArray(bars) || !bars.length || !Array.isArray(lines) || !lines.length) {
		throw new Error("addChart combo：data 要是 { bars: [系列…], lines: [系列…] }，两组都不能空");
	}
	const secondary = o.secondary !== false;
	const opt = base(THEME, o);
	const barOpts = {
		barDir: "col", barGrouping: "clustered", barGapWidthPct: 60,
		// 柱子的标签放在柱内顶端，把柱顶上方留给折线的标签，两组标签不打架
		chartColors: colors.slice(0, bars.length), showValue: labels, dataLabelPosition: "inEnd", dataLabelColor: "bg1",
	};
	const lineOpts = {
		chartColors: colors.slice(bars.length, bars.length + lines.length).concat(colors).slice(0, lines.length),
		lineSize: 2.5, lineDataSymbol: "circle", lineDataSymbolSize: 7,
		showValue: labels, dataLabelPosition: "t",
	};
	if (o.format) barOpts.dataLabelFormatCode = o.format;
	if (o.lineFormat) lineOpts.dataLabelFormatCode = o.lineFormat;
	Object.assign(opt, { showLegend: o.legend ?? true });
	if (secondary) {
		Object.assign(lineOpts, { secondaryValAxis: true, secondaryCatAxis: true });
		// 双轴：valAxes 和 catAxes 都要两项，否则 PowerPoint 丢掉整个图表
		const ax = { valAxisLabelColor: opt.valAxisLabelColor, valAxisLabelFontFace: opt.valAxisLabelFontFace, valAxisLabelFontSize: opt.valAxisLabelFontSize, valAxisLineShow: false };
		opt.valAxes = [
			{ ...ax, valGridLine: { ...opt.valGridLine }, ...(o.format ? { valAxisLabelFormatCode: o.format } : {}) },
			{ ...ax, valGridLine: { style: "none" }, ...(o.lineFormat ? { valAxisLabelFormatCode: o.lineFormat } : {}) },
		];
		opt.catAxes = [
			{ catAxisLabelColor: opt.catAxisLabelColor, catAxisLabelFontFace: opt.catAxisLabelFontFace, catAxisLabelFontSize: opt.catAxisLabelFontSize, catAxisLineShow: false },
			{ catAxisHidden: true },
		];
	}
	Object.assign(opt, rest(o));
	return slide.addChart([
		{ type: pres.charts.BAR, data: bars, options: barOpts },
		{ type: pres.charts.LINE, data: lines, options: lineOpts },
	], opt);
}

module.exports = { addChart, KINDS };
