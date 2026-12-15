// agent-sandbox 加的（不是上游文件）：把 react-icons 图标直接渲染成 PPT 能插的 PNG，不落盘、不用先导出再核对。
//
// 在生成脚本里：
//   const { icon } = require("/opt/skills/pptx/scripts/icons.js");
//   slide.addImage({ data: await icon("FaLeaf", "FFFFFF"), x, y, w: 0.5, h: 0.5 });
//
//   icon(名字, 颜色 = "000000", 像素 = 256) → Promise<"image/png;base64,...">，同样的参数只渲染一次。
//   名字就是 react-icons 的组件名（FaLeaf、MdSavings、LuRocket……），也可以写成 "fa/FaLeaf" 指定图标包；
//   同名时优先新版的包（fa6 先于 fa，io5 先于 io，hi2 先于 hi）。颜色是 6 位 hex，带不带 # 都行。
//   名字不存在时直接报错，错误里列出相近的名字。
//
// 在 shell 里：
//   node /opt/skills/pptx/scripts/icons.js search leaf tree recycle   每个英文关键词列出匹配的图标名
//   node /opt/skills/pptx/scripts/icons.js check FaLeaf MdSavings      逐个确认名字存在，有不存在的就退出码 1
"use strict";

const fs = require("fs");
const path = require("path");

// 常用、风格统一的包排在前面：搜索结果和同名解析都按这个顺序
const PREFERRED = ["fa6", "md", "lu", "tb", "pi", "ri", "bs", "io5", "hi2", "bi", "fa", "io", "hi"];

let _packs = null;
function packs() {
	if (_packs) return _packs;
	// package.json 不在 exports 里，不能直接 resolve：从 fa 的入口往上一级就是包目录
	const root = path.dirname(path.dirname(require.resolve("react-icons/fa")));
	const all = fs.readdirSync(root).filter((d) => d !== "lib" && fs.existsSync(path.join(root, d, "index.js")));
	_packs = [...PREFERRED.filter((p) => all.includes(p)), ...all.filter((p) => !PREFERRED.includes(p)).sort()];
	return _packs;
}

const _mods = new Map();
function pack(p) {
	if (!_mods.has(p)) _mods.set(p, require(`react-icons/${p}`));
	return _mods.get(p);
}

// "FaLeaf" → 组件；"fa/FaLeaf" → 只在 fa 里找
function resolve(name) {
	const m = /^([a-z0-9]+)\/(\w+)$/.exec(name);
	if (m) {
		if (!packs().includes(m[1])) return null;
		const c = pack(m[1])[m[2]];
		return typeof c === "function" ? { pack: m[1], comp: c } : null;
	}
	if (!/^[A-Z]\w+$/.test(name)) return null;
	for (const p of packs()) {
		// 组件名的前缀就是包名去掉数字后首字母大写（fa6 → Fa，tfi → Tfi），先排除前缀对不上的包
		const prefix = p.replace(/\d+$/, "");
		if (!name.startsWith(prefix[0].toUpperCase() + prefix.slice(1))) continue;
		const c = pack(p)[name];
		if (typeof c === "function") return { pack: p, comp: c };
	}
	return null;
}

// 驼峰拆成小写单词：FaArrowTrendUp → [arrow, trend, up]（去掉包前缀）
function words(name) {
	return name.replace(/^[A-Z][a-z]*/, "").split(/(?=[A-Z0-9])/).map((w) => w.toLowerCase()).filter(Boolean);
}

// 按关键词找图标名：整词匹配排在子串匹配前面，同一档里按包的优先顺序、名字短的在前
function search(keyword, limit = 15) {
	const kw = keyword.toLowerCase();
	const hits = [];
	packs().forEach((p, pi) => {
		for (const name of Object.keys(pack(p))) {
			const ws = words(name);
			const exact = ws.includes(kw);
			if (!exact && !ws.join("").includes(kw)) continue;
			hits.push({ name, score: (exact ? 0 : 1000) + pi * 10 + ws.length });
		}
	});
	const seen = new Set();
	return hits.sort((a, b) => a.score - b.score || a.name.length - b.name.length)
		.map((h) => h.name).filter((n) => !seen.has(n) && seen.add(n)).slice(0, limit);
}

function distance(a, b, max) {
	if (Math.abs(a.length - b.length) > max) return max + 1;
	let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
	for (let i = 1; i <= a.length; i++) {
		const cur = [i];
		for (let j = 1; j <= b.length; j++) cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
		prev = cur;
	}
	return prev[b.length];
}

function suggest(name) {
	const bare = name.replace(/^[a-z0-9]+\//, "");
	const out = [];
	// 先找拼写接近的（FaLeef → FaLeaf），再按名字里的单词找
	const lower = bare.toLowerCase();
	const close = [];
	for (const p of packs()) for (const n of Object.keys(pack(p))) {
		const d = distance(lower, n.toLowerCase(), 2);
		if (d <= 2) close.push([d, n]);
	}
	for (const [, n] of close.sort((a, b) => a[0] - b[0]).slice(0, 4)) if (!out.includes(n)) out.push(n);
	for (const w of words(bare).sort((a, b) => b.length - a.length)) {
		for (const n of search(w, 6)) if (!out.includes(n)) out.push(n);
		if (out.length >= 8) break;
	}
	return out.slice(0, 8);
}

function unknown(name) {
	const s = suggest(name);
	return new Error(`没有叫 ${JSON.stringify(name)} 的图标。` +
		(s.length ? `相近的：${s.join(", ")}。` : "") +
		"用 node /opt/skills/pptx/scripts/icons.js search <英文关键词> 查名字。");
}

const _cache = new Map();
function icon(name, color = "000000", size = 256) {
	const hex = String(color).replace(/^#/, "");
	if (!/^[0-9A-Fa-f]{6}$/.test(hex)) return Promise.reject(new Error(`图标颜色要 6 位 hex（如 "FFFFFF"），收到 ${JSON.stringify(color)}`));
	const key = `${name}|${hex}|${size}`;
	if (!_cache.has(key)) {
		_cache.set(key, (async () => {
			const r = resolve(name);
			if (!r) throw unknown(name);
			const React = require("react");
			const { renderToStaticMarkup } = require("react-dom/server");
			const sharp = require("sharp");
			// 线条类图标（lu、tb 等）用 stroke="currentColor"，librsvg 不一定认 style 里的 color，直接换成颜色值
			const svg = renderToStaticMarkup(React.createElement(r.comp, { color: `#${hex}`, size }))
				.replace(/currentColor/g, `#${hex}`);
			const png = await sharp(Buffer.from(svg)).resize(size, size, { fit: "contain", background: { r: 0, g: 0, b: 0, alpha: 0 } }).png().toBuffer();
			return "image/png;base64," + png.toString("base64");
		})());
		_cache.get(key).catch(() => _cache.delete(key));
	}
	return _cache.get(key);
}

module.exports = { icon, search, resolve: (n) => (resolve(n) ? true : false) };

if (require.main === module) {
	const [cmd, ...args] = process.argv.slice(2);
	if (cmd === "search" && args.length) {
		for (const kw of args) console.log(`${kw}: ${search(kw).join(" ") || "（没有匹配，换个英文同义词）"}`);
	} else if (cmd === "check" && args.length) {
		let bad = 0;
		for (const n of args) {
			if (resolve(n)) console.log(`ok  ${n}`);
			else { bad++; console.log(`缺  ${unknown(n).message}`); }
		}
		process.exit(bad ? 1 : 0);
	} else {
		console.error("用法：node icons.js search <英文关键词>...  |  node icons.js check <图标名>...");
		process.exit(2);
	}
}
