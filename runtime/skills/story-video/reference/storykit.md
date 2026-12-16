# storykit.js 用法

`story-video new` 把 `storykit.js` 复制进作品目录，index.html 用 `import { ... } from './storykit.js'` 引入。所有函数都只依赖传进去的参数和 `t`，可以在 `seek(t)` 里放心调用。缺什么可以直接改作品目录里的 storykit.js。

坐标约定：按 1080 高的画面写坐标，乘以 `U = Math.min(W, H) / 1080`，换尺寸（720p、竖屏）时自动适配。地面 `G = 880 * U`。

## 角色：critter(o)

侧身、朝右、两条腿站着的卡通动物，基于 flipbook 的纸偶骨骼。`setup` 之前（模块顶层）创建，每帧调用 `draw`。

```js
const pig  = critter({ skin: '#f3b3ad', nose: 'snout', ears: 'pointy', tail: 'curl', shirt: '#e9c25a', hat: 'straw', seed: 'big' });
const bear = critter({ skin: '#a8754f', ears: 'round', belly: '#e8c9a0', size: 340 * U });
const bunny = critter({ skin: '#f6f1ea', ears: 'long', tail: 'puff', shirt: '#9cbf83' });
const cat  = critter({ skin: '#f2b36b', ears: 'pointy', whiskers: true, tail: 'bushy' });
const wolf = critter({ kind: 'tall', skin: '#8f97a8', belly: '#d9dce4', seed: 'wolf' });
const fox  = critter({ kind: 'tall', skin: '#e0813f', belly: '#fbf3e6', whiskers: true });
```

| 选项 | 取值 |
|---|---|
| `kind` | `'round'` 圆滚滚的小动物（默认，身高约 300）；`'tall'` 高个子长嘴巴（狼、狐狸、狗，身高约 520） |
| `skin` | 主色，`#rrggbb`。`dark`（耳朵、尾巴）、`inner`（耳朵里、腮帮）、`snout`、`feet` 不写时由 skin 算出来 |
| `ears` | `'pointy'` 尖耳、`'round'` 圆耳（熊、鼠）、`'long'` 长耳（兔）、`'floppy'` 耷拉耳（狗） |
| `nose` | `'snout'` 猪鼻、`'button'` 小圆鼻（默认）；`kind: 'tall'` 总是长嘴 |
| `tail` | `'curl'` 卷尾巴、`'puff'` 绒球、`'bushy'` 大尾巴、`'none'` |
| `belly`、`shirt` | 肚皮颜色、背带裤颜色（都可省） |
| `hat`、`hatColor` | `'straw'` 草帽、`'cap'` 鸭舌帽、`'bow'` 蝴蝶结、`'crown'` 王冠 |
| `whiskers` | 胡须 |
| `size` | 身高（像素），默认按 1080 画面的 300 / 520，要乘 `U` |
| `seed` | 眨眼、说话节奏的种子，几个同色角色要各给一个，不然会同时眨眼 |

### draw(c, x, ground, t, o)

画在 `x`（脚的位置）、`ground`（地面 y），`t` 通常用场景内时间。返回 `{ x, y }`（实际位置，走路时有用）。

| o 的字段 | 作用 |
|---|---|
| `flip` | 朝左 |
| `walk: { from, to, t0, t1, cadence }` | t0~t1 秒从 from 走到 to（之前站在 from，之后站在 to），这时忽略 x |
| `arms` | `'rest'`（默认）、`'up'` 举起欢呼、`'carry'` 抱东西、`'wave'` 挥手、`'point'` 指、`'cover'` 捂嘴害怕、`'claws'` 张牙舞爪、`'knock'` 敲门、`'flail'` 乱挥、`'hips'` 叉腰，或者自己写 pose 对象 `{ armFront: -90, foreFront: -20 }`（角度，负数往前上方） |
| `eyes` | `'open'`、`'shut'`、`'wide'` 吃惊、`'happy'` 笑眯眯、`'cry'` 哭、`'x'` 晕、`'squeeze'` 使劲、`'angry'`。不写时自动眨眼 |
| `mouth` | `'flat'`、`'smile'`（默认）、`'open'`、`'teeth'` |
| `cheeks` | `'puff'` 鼓腮帮（吹气）、`'blush'` 脸红 |
| `talk: [t0, t1]` | 这段时间嘴一张一合。配合台词：`talk: talkOf(LINES, '大灰狼', t, S.wolf.start)` |
| `hop` | 跳起的相位 0~1，如 `(lt * 1.5) % 1` 连续蹦跳 |
| `lean` | 身体前倾角度（吹气时 8，累瘫时 14） |
| `dy`、`scale` | 往下挪、再缩放（站在远处的角色） |
| `phase` | 呼吸相位，几个角色站在一起时错开 |

`flush: true` 写在 `critter({...})` 的选项里，角色一直是涨红的脸色；要临时脸红就用 `cheeks: 'blush'`。

### face(c, x, y, h, look)

只画头，中心在 (x, y)、高 h 像素，`look` 是 `{ eyes, mouth, cheeks, flip }`。窗户里探出的脸、锅里露出的头都用它。

## 背景（setup 里建一次）

```js
let DAY, NIGHT, ROOM;
composition({ setup() {
  paperLayer(W, H, { seed: tl.seed });
  DAY = meadow({ W, H, ground: G, seed: tl.seed });
  NIGHT = meadow({ W, H, ground: G, seed: tl.seed, night: true, tree: 168 * U });
  ROOM = room({ W, H, ground: G, seed: tl.seed, fireplace: { x: 770 * U } });
  ...
}});
// 页面里：DAY.blit(c)
```

- `meadow({ W, H, ground, night, seed, tree, sky })`：天空（白天太阳和云，夜里月亮和星星）、两座撕纸小山、草地；`tree` 是树的 x，`false` 不要树；`sky` 换天空两端的颜色。
- `room({ W, H, ground, seed, wall, floor, fireplace: { x, w } })`：砖墙、木地板、可选壁炉。火用 `flames(c, x, ground, w, t)` 每帧画。

## 特效

- `gust(c, x, y, t, k, len, U)`：一阵风从 (x, y) 往右吹，`k` 是强度 0~1（开始和结束时渐变）。
- `flyOff(px, py, i, blow, U, seed, dir)`：第 i 块碎片被吹走，`blow` 0~1，返回 `[x, y, 旋转]`，配合 `piece(c, x, y, rot, draw)` 画。整座房子拆成几十块，每块各自 flyOff，就是被吹散。
- `splash(c, x, y, p, U)`：水花，p 0~1。
- `steam(c, x, y, t, n, U)`：往上飘的热气 / 炊烟。
- `shake(t, a, b, amp, key)`：a~b 秒之间的镜头震动量，加在 `c.translate(shake(...), 0)` 上。
- `camera(c, px, py, z)`：以 (px, py) 为中心缩放，推镜头、拉镜头。每一页都慢慢推拉一点，画面就不会定住。

## 字幕和翻页书

```js
import { LINES, CUES } from './narration.js';
const PAGES = [
  { scenes: ['setoff'], draw(c, t) { const lt = t - book.scenes.setoff.start; ... } },
  { scenes: ['wolf', 'blowstraw'], draw(c, t) { ... } },   // 一页可以包含连续的几场，中间不翻页
];
book = storybook({ tl, pages: PAGES });                     // setup 里
book.draw(ctx, t);                                          // seek 里
captions(document.getElementById('cap'), tl, time);         // seek 里，用原始 time
```

- `storybook` 要求每个场景都在某一页里，翻页时长默认 0.8 秒。
- `captions` 一次显示一句，样式在模板的 `#cap` CSS 里（顶部居中、米色底、霞鹜文楷）。字幕在顶部，角色和关键动作放在画面中下部。
- `speaking(LINES, who, t)` 返回这一刻某个角色正在说的那句，`talkOf` 返回给 `talk` 用的时间段。
- `CUES.<id>` 是音效的准确时间（已经吸附到整拍），动作对着它做：`const hit = CUES.splash - S.pot.start;`

## 画法小工具

`fillPath(c, color, g => ...)`、`blob(c, x, y, rx, ry, color)`、`poly(c, points, color)`、`rr(x, y, w, h, r)`（圆角矩形 Path2D，给 `hatch` 的 `clip`）、`limb(w, len)`、`boilSeed(t, k)`（铅笔线每秒换 8 次 seed，线条轻轻抖动）、`seg(t, a, b)`（a~b 之间走到几成）、`easeIn`、`INK`（墨色）。

flipbook runtime 本身的 `pencil`、`hatch`、`crossHatch`、`stipple`、`tornPaper`、`ellipsePoints`、`ease`、`lerp`、`clamp`、`rand` 也都能直接从 `/__flipbook/runtime.js` 引入，见 flipbook 的 `references/materials.md`。

## 常见问题

| 现象 | 做法 |
|---|---|
| 角色太小、动作看不清 | 页面开头 `camera(c, 角色附近, 地面附近, 1.15~1.3)` |
| 半透明的铅笔线报错 `Colors here are #rgb or #rrggbb` | 颜色写 `#rrggbb`，外面 `c.save(); c.globalAlpha *= a; ...; c.restore()` |
| 排线溢出形状 | `hatch(c, rect, { clip: rr(...) 或 Path2D })` |
| 角色的腿从烟囱、锅沿下面露出来 | 先 `c.save(); c.beginPath(); c.rect(...); c.clip()` 再画角色，或者画完角色再把遮挡物画一遍 |
| 站在画框边上被切掉 | 主要角色离左右边至少 150 像素（按 1080 画面），推镜头后再看一次联系表 |
| `freeze`：某场画面定住 | 加镜头推拉、角色呼吸（`critter` 默认就有），确实要静止就在 lines.json 写 `hold` |
| `audio-cue-offset` | 两个音效至少隔一拍（0.25 秒），重跑 `voice` |
