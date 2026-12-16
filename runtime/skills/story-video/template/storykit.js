// storykit.js：story-video 技能的绘图工具箱，给 flipbook 的 index.html 用。
// 由 `story-video new` 复制进作品目录，可以随作品修改。所有函数都是 t 的纯函数，可以安全地在 seek(t) 里调用。
// 用法见 /opt/skills/story-video/reference/storykit.md
import {
  part, puppet, biped, walk, idle, blink, talk, rand, pencil, hatch, crossHatch, tornPaper, ellipsePoints,
  staticLayer, pageTurn, ease, lerp, clamp, cueProgress,
} from '/__flipbook/runtime.js';

// ---------------------------------------------------------------- 基础
export const INK = '#2b2622';
/** t 在 [a, b] 里走到了几成（0~1） */
export const seg = (t, a, b) => clamp((t - a) / (b - a), 0, 1);
export const easeIn = (x) => x * x * x;
export const fillPath = (c, color, draw) => { c.fillStyle = color; c.beginPath(); draw(c); c.fill(); };
export const blob = (c, x, y, rx, ry, color) => fillPath(c, color, (g) => g.ellipse(x, y, rx, ry, 0, 0, Math.PI * 2));
export const poly = (c, pts, color) => fillPath(c, color, (g) => { g.moveTo(...pts[0]); for (const p of pts.slice(1)) g.lineTo(...p); g.closePath(); });
/** 圆角矩形的 Path2D，给 hatch / crossHatch 的 clip 用 */
export const rr = (x, y, w, h, r) => { const p = new Path2D(); p.roundRect(x, y, w, h, r); return p; };
/** 胶囊形（手臂、腿）：宽 w，两端圆心相距 len */
export const limb = (w, len) => (g) => { g.arc(w / 2, w / 2, w / 2, Math.PI, 0); g.lineTo(w, len); g.arc(w / 2, len, w / 2, 0, Math.PI); g.closePath(); };
/** 铅笔线的 seed：每秒换 8 次，线条像手绘一样轻轻抖动 */
export const boilSeed = (t, k) => k * 101 + Math.floor(t * 8);
/** 以 (px, py) 为中心缩放画面：推镜头、拉镜头 */
export const camera = (c, px, py, z) => { c.translate(px, py); c.scale(z, z); c.translate(-px, -py); };
/** 镜头震动：t 在 [a, b] 里时返回一个抖动量（像素），之外是 0。key 区分不同的震动 */
export const shake = (t, a, b, amp, key = 'shake') =>
  t > a && t < b ? (rand(0, key, Math.floor(t * 12)) - 0.5) * 2 * amp * (1 - seg(t, a, b) * 0.6) : 0;

// ---------------------------------------------------------------- 角色
// critter(o)：侧身站立、朝右的卡通动物（用 flipbook 的 puppet 骨骼），猪、熊、兔、猫、鼠、狼、狐狸都能拼出来。
//   kind   'round' 圆滚滚的小动物（默认）| 'tall' 高个子、长嘴巴（狼、狐狸、狗）
//   skin   主色；dark 耳朵、尾巴等深色；belly 肚皮颜色（可省）；feet 手脚颜色
//   ears   'pointy' 尖耳 | 'round' 圆耳 | 'long' 长耳（兔）| 'floppy' 耷拉的耳朵
//   nose   'snout' 猪鼻 | 'button' 小圆鼻（熊、猫、鼠）| 'long' 长嘴（kind 'tall' 时总是长嘴）
//   whiskers 胡须；tail 'curl' | 'puff' | 'bushy' | 'none'
//   shirt  背带裤颜色（可省）；hat 'straw' | 'cap' | 'bow' | 'crown' | null，hatColor 帽子颜色
//   size   身高（像素，脚底到头顶，默认 round 300、tall 520，按 1080 高的画面算）
// 返回 { draw(c, x, ground, t, o), face(c, x, y, height, look), height }
const EYES = ['open', 'shut', 'wide', 'happy', 'cry', 'x', 'squeeze', 'angry'];
const MOUTHS = ['flat', 'smile', 'open', 'teeth'];

function drawEye(c, x, y, eyes, r) {
  c.fillStyle = INK; c.strokeStyle = INK; c.lineWidth = r * 0.55; c.lineCap = 'round';
  const arc = () => { c.beginPath(); c.arc(x, y + r * 0.6, r * 1.2, Math.PI * 1.1, Math.PI * 1.9); c.stroke(); };
  if (eyes === 'open' || eyes === 'angry') blob(c, x, y, r * 0.85, r * 1.05, INK);
  else if (eyes === 'wide') { blob(c, x, y, r * 1.7, r * 1.85, '#fffaf0'); blob(c, x + r * 0.35, y + r * 0.1, r * 0.8, r * 0.9, INK); }
  else if (eyes === 'happy') arc();
  else if (eyes === 'cry') { arc(); blob(c, x - r * 0.5, y + r * 2.2, r * 0.7, r * 1.2, '#8fc4e6'); }
  else if (eyes === 'x') { c.beginPath(); c.moveTo(x - r, y - r); c.lineTo(x + r, y + r); c.moveTo(x + r, y - r); c.lineTo(x - r, y + r); c.stroke(); }
  else if (eyes === 'squeeze') { c.beginPath(); c.moveTo(x - r, y - r); c.lineTo(x + r * 0.9, y); c.lineTo(x - r, y + r); c.stroke(); }
  else { c.beginPath(); c.moveTo(x - r * 1.2, y + r * 0.3); c.lineTo(x + r * 1.2, y + r * 0.3); c.stroke(); }   // shut
  if (eyes === 'angry' || eyes === 'squeeze') { c.beginPath(); c.moveTo(x - r * 2.2, y - r * 2.4); c.lineTo(x + r * 1.6, y - r * 1.2); c.stroke(); }
}

function drawHat(c, hat, color, cx, top, w) {
  if (!hat) return;
  if (hat === 'straw') {
    const col = color || '#e9c25a';
    blob(c, cx, top + w * 0.22, w * 0.58, w * 0.1, col);
    fillPath(c, col, (g) => g.roundRect(cx - w * 0.25, top - w * 0.06, w * 0.5, w * 0.3, w * 0.1));
    fillPath(c, '#d0645a', (g) => g.rect(cx - w * 0.25, top + w * 0.12, w * 0.5, w * 0.07));
  } else if (hat === 'cap') {
    const col = color || '#4f7fb0';
    fillPath(c, col, (g) => { g.arc(cx, top + w * 0.3, w * 0.37, Math.PI, 0); g.closePath(); });
    blob(c, cx + w * 0.43, top + w * 0.3, w * 0.25, w * 0.07, col);
  } else if (hat === 'bow') {
    const col = color || '#e07b93', bx = cx + w * 0.14, by = top + w * 0.16;
    poly(c, [[bx, by], [bx - w * 0.18, by - w * 0.14], [bx - w * 0.16, by + w * 0.14]], col);
    poly(c, [[bx, by], [bx + w * 0.18, by - w * 0.14], [bx + w * 0.16, by + w * 0.14]], col);
    blob(c, bx, by, w * 0.06, w * 0.06, '#b84f6a');
  } else if (hat === 'crown') {
    const col = color || '#f2c95a', y0 = top + w * 0.26;
    poly(c, [[cx - w * 0.28, y0], [cx - w * 0.3, top - w * 0.08], [cx - w * 0.14, top + w * 0.1], [cx, top - w * 0.14],
      [cx + w * 0.14, top + w * 0.1], [cx + w * 0.3, top - w * 0.08], [cx + w * 0.28, y0]], col);
    blob(c, cx, top + w * 0.14, w * 0.04, w * 0.04, '#d0645a');
  }
}

// 圆滚滚的小动物的头：画布 140×170，头的中心在 (50, 112)，脖子在 (46, 154)
function roundHead(o, look) {
  const { eyes, mouth, cheeks } = look;
  return part(140, 170, [46, 154], (c) => {
    const cx = 50, cy = 112, R = 44;
    // 耳朵（在头后面的那只先画）
    if (o.ears === 'pointy') { poly(c, [[cx - 24, cy - 32], [cx - 20, cy - 60], [cx + 8, cy - 40]], o.dark); }
    else if (o.ears === 'round') { blob(c, cx - 18, cy - 40, 17, 17, o.dark); blob(c, cx - 18, cy - 40, 9, 9, o.inner); }
    else if (o.ears === 'long') {
      c.save(); c.translate(cx - 14, cy - 40); c.rotate(-0.25); blob(c, 0, -40, 14, 44, o.skin); blob(c, 0, -40, 7, 34, o.inner); c.restore();
      c.save(); c.translate(cx + 6, cy - 40); c.rotate(0.12); blob(c, 0, -40, 14, 44, o.skin); blob(c, 0, -40, 7, 34, o.inner); c.restore();
    }
    blob(c, cx, cy, R, R * 0.96, o.skin);
    fillPath(c, o.skin, (g) => g.rect(cx - 16, cy + 30, 24, 16));
    if (o.ears === 'floppy') { c.save(); c.translate(cx - 6, cy - 34); c.rotate(0.9); blob(c, 0, 18, 13, 26, o.dark); c.restore(); }
    if (o.ears === 'pointy') { poly(c, [[cx - 4, cy - 36], [cx + 8, cy - 66], [cx + 26, cy - 34]], o.dark); poly(c, [[cx + 4, cy - 38], [cx + 9, cy - 56], [cx + 20, cy - 38]], o.inner); }
    if (o.ears === 'round') { blob(c, cx + 14, cy - 42, 17, 17, o.dark); blob(c, cx + 14, cy - 42, 9, 9, o.inner); }
    // 鼻子
    if (o.nose === 'snout') {
      blob(c, cx + 48, cy + 6, 18, 15, o.snout);
      blob(c, cx + 52, cy + 2, 3.2, 5, '#8a4f52'); blob(c, cx + 44, cy + 4, 3.2, 5, '#8a4f52');
    } else {
      blob(c, cx + 34, cy + 14, 20, 15, o.belly || o.skin);
      blob(c, cx + 50, cy + 8, 7, 5.5, '#3a3036');
    }
    if (o.whiskers) {
      c.strokeStyle = INK; c.lineWidth = 1.6;
      for (const k of [-1, 0, 1]) { c.beginPath(); c.moveTo(cx + 40, cy + 16 + k * 4); c.lineTo(cx + 74, cy + 10 + k * 9); c.stroke(); }
    }
    // 脸颊
    if (cheeks === 'puff') blob(c, cx + 20, cy + 22, 24, 18, o.flush ? '#e08f8a' : o.inner);
    else blob(c, cx + 14, cy + 18, 9, 7, cheeks === 'blush' ? 'rgba(220, 90, 100, .6)' : 'rgba(232, 110, 120, .35)');
    drawEye(c, cx + 24, cy - 12, eyes, 6);
    // 嘴
    c.strokeStyle = INK; c.lineWidth = 3.2; c.lineCap = 'round';
    const mx = o.nose === 'snout' ? cx + 40 : cx + 38, my = o.nose === 'snout' ? cy + 28 : cy + 30;
    if (cheeks === 'puff') blob(c, mx + 6, my - 2, 5, 4, '#7d3c42');
    else if (mouth === 'open') blob(c, mx, my, 8, 7, '#7d3c42');
    else if (mouth === 'teeth') { blob(c, mx, my, 10, 7, '#7d3c42'); fillPath(c, '#fff8ea', (g) => g.rect(mx - 6, my - 7, 12, 4)); }
    else if (mouth === 'smile') { c.beginPath(); c.arc(mx - 2, my - 6, 8, Math.PI * 0.15, Math.PI * 0.85); c.stroke(); }
    else { c.beginPath(); c.moveTo(mx - 6, my); c.lineTo(mx + 6, my - 1); c.stroke(); }
    drawHat(c, o.hat, o.hatColor, cx - 2, cy - 58, 100);
  });
}

// 高个子长嘴巴（狼、狐狸、狗）的头：画布 230×160，脖子在 (58, 148)
function tallHead(o, look) {
  const { eyes, mouth, cheeks } = look;
  return part(230, 160, [58, 148], (c) => {
    const fur = o.flush ? mixColor(o.skin, '#d98a86', 0.45) : o.skin;
    if (o.ears === 'round') { blob(c, 44, 30, 20, 20, o.dark); blob(c, 80, 24, 20, 20, fur); }
    else if (o.ears === 'floppy') { /* 后面画 */ }
    else { poly(c, [[26, 48], [36, 4], [70, 36]], o.dark); poly(c, [[60, 40], [84, 2], [100, 46]], fur); poly(c, [[70, 36], [84, 12], [92, 40]], o.inner); }
    blob(c, 66, 86, 56, 52, fur);
    fillPath(c, fur, (g) => g.rect(40, 120, 40, 30));
    poly(c, [[96, 62], [204, 78], [210, 96], [108, 104]], fur);
    const open = mouth === 'open' || mouth === 'teeth';
    if (open) {
      poly(c, [[108, 104], [196, 100], [170, 134], [104, 124]], '#7d3c42');
      poly(c, [[108, 116], [190, 112], [168, 138], [100, 132]], o.belly || fur);
      if (mouth === 'teeth') for (let i = 0; i < 4; i++) poly(c, [[124 + i * 18, 101], [132 + i * 18, 114], [140 + i * 18, 100]], '#fff8ea');
    } else {
      poly(c, [[108, 100], [198, 98], [184, 116], [106, 116]], o.belly || fur);
      if (mouth === 'smile') { c.strokeStyle = INK; c.lineWidth = 3.2; c.beginPath(); c.moveTo(150, 104); c.quadraticCurveTo(172, 112, 190, 100); c.stroke(); }
    }
    blob(c, 206, 82, 9, 7, '#3a3036');
    if (o.ears === 'floppy') { c.save(); c.translate(52, 50); c.rotate(0.5); blob(c, 0, 26, 18, 36, o.dark); c.restore(); }
    if (cheeks === 'puff') { blob(c, 134, 104, 40, 30, o.flush ? '#e08f8a' : mixColor(fur, '#ffffff', 0.25)); blob(c, 214, 98, 7, 6, '#7d3c42'); }
    if (cheeks === 'blush' || o.flush) blob(c, 80, 100, 14, 10, 'rgba(220, 90, 90, .45)');
    if (o.whiskers) { c.strokeStyle = INK; c.lineWidth = 1.6; for (const k of [-1, 0, 1]) { c.beginPath(); c.moveTo(180, 92 + k * 4); c.lineTo(222, 86 + k * 10); c.stroke(); } }
    drawEye(c, 98, 70, eyes === 'angry' ? 'open' : eyes, 7);
    if (eyes === 'open' || eyes === 'angry') { c.strokeStyle = INK; c.lineWidth = 4; c.beginPath(); c.moveTo(84, 52); c.lineTo(110, 60); c.stroke(); }
    drawHat(c, o.hat, o.hatColor, 66, 26, 110);
  });
}

function mixColor(a, b, k) {
  const p = (s) => [1, 3, 5].map((i) => parseInt(s.slice(i, i + 2), 16));
  const [x, y] = [p(a), p(b)];
  return '#' + x.map((v, i) => Math.round(v + (y[i] - v) * k).toString(16).padStart(2, '0')).join('');
}

export function critter(opts = {}) {
  const tall = opts.kind === 'tall';
  const o = {
    skin: tall ? '#8f97a8' : '#f3b3ad', ears: 'pointy', nose: tall ? 'long' : 'button', tail: tall ? 'bushy' : 'none',
    hat: null, shirt: null, whiskers: false, ...opts,
  };
  o.dark ??= mixColor(o.skin, '#3a3036', 0.28);
  o.inner ??= mixColor(o.skin, '#e6a2a8', 0.6);
  o.snout ??= mixColor(o.skin, '#ec9aa1', 0.5);
  o.feet ??= mixColor(o.skin, '#3a3036', 0.45);
  const parts = {};
  if (tall) {
    parts.torso = part(220, 236, [132, 206], (c) => {
      if (o.tail === 'bushy') {
        fillPath(c, o.skin, (g) => { g.moveTo(96, 170); g.quadraticCurveTo(30, 150, 8, 96); g.quadraticCurveTo(40, 120, 70, 124); g.quadraticCurveTo(50, 90, 60, 66); g.quadraticCurveTo(80, 120, 110, 140); g.closePath(); });
        blob(c, 22, 100, 14, 10, o.belly || '#f4f0ea');
      } else if (o.tail === 'curl' || o.tail === 'puff') blob(c, 84, 150, 16, 14, o.dark);
      blob(c, 134, 120, 52, 92, o.skin);
      if (o.shirt) fillPath(c, o.shirt, (g) => { g.ellipse(134, 120, 52, 92, 0, -0.2, Math.PI + 0.2); g.closePath(); });
      else if (o.belly) blob(c, 152, 128, 30, 66, o.belly);
    }, { sockets: { neck: [140, 36], shoulder: [138, 76], hip: [132, 206] } });
    parts.arm = part(34, 66, [17, 13], (c) => fillPath(c, o.skin, limb(34, 50)), { sockets: { elbow: [17, 52] } });
    parts.fore = part(30, 62, [15, 11], (c) => fillPath(c, o.skin, limb(30, 48)), { sockets: { wrist: [15, 50] } });
    parts.hand = part(34, 30, [17, 8], (c) => blob(c, 17, 15, 15, 12, o.feet));
    parts.thigh = part(40, 76, [20, 14], (c) => fillPath(c, o.skin, limb(40, 60)), { sockets: { knee: [20, 62] } });
    parts.shin = part(70, 88, [20, 12], (c) => { fillPath(c, o.skin, limb(36, 64)); fillPath(c, o.feet, (g) => g.roundRect(4, 64, 64, 22, 11)); });
  } else {
    parts.torso = part(140, 136, [70, 114], (c) => {
      if (o.tail === 'curl') {
        c.strokeStyle = o.dark; c.lineWidth = 5; c.lineCap = 'round'; c.beginPath();
        for (let i = 0; i <= 20; i++) { const a = i / 20 * Math.PI * 2.6, r = 4 + 9 * (1 - i / 20); c.lineTo(18 + Math.cos(a) * r - i * 0.4, 62 + Math.sin(a) * r); }
        c.stroke();
      } else if (o.tail === 'puff') blob(c, 20, 70, 15, 14, o.belly || '#fbf6ea');
      else if (o.tail === 'bushy') fillPath(c, o.dark, (g) => { g.moveTo(30, 80); g.quadraticCurveTo(-2, 70, 6, 20); g.quadraticCurveTo(26, 50, 40, 64); g.closePath(); });
      blob(c, 72, 70, 54, 56, o.skin);
      if (o.belly) blob(c, 84, 78, 34, 40, o.belly);
      if (o.shirt) {
        fillPath(c, o.shirt, (g) => { g.moveTo(18, 74); g.lineTo(54, 74); g.lineTo(54, 44); g.lineTo(98, 44); g.lineTo(98, 74); g.lineTo(126, 74); g.ellipse(72, 70, 54, 56, 0, 0.07, Math.PI - 0.07); g.closePath(); });
        blob(c, 62, 54, 4, 4, '#fff8ea'); blob(c, 90, 54, 4, 4, '#fff8ea');
      }
    }, { sockets: { neck: [80, 22], shoulder: [78, 52], hip: [70, 114] } });
    parts.arm = part(26, 48, [13, 11], (c) => fillPath(c, o.skin, limb(26, 36)), { sockets: { elbow: [13, 38] } });
    parts.fore = part(24, 44, [12, 10], (c) => fillPath(c, o.skin, limb(24, 32)), { sockets: { wrist: [12, 34] } });
    parts.hand = part(28, 24, [14, 6], (c) => blob(c, 14, 12, 12, 10, o.feet));
    parts.thigh = part(30, 32, [15, 10], (c) => fillPath(c, o.skin, limb(30, 20)), { sockets: { knee: [15, 22] } });
    parts.shin = part(46, 38, [14, 9], (c) => { fillPath(c, o.skin, limb(28, 18)); fillPath(c, o.feet, (g) => g.roundRect(2, 20, 42, 16, 8)); });
  }
  // 头按表情现画现存：第一次用到某个表情时生成，之后复用（结果只取决于表情，和调用顺序无关）
  const headOf = (look) => {
    const key = `h_${look.eyes}_${look.mouth}_${look.cheeks || 'none'}`;
    if (!parts[key]) {
      if (!EYES.includes(look.eyes)) throw new Error(`critter: eyes 只能是 ${EYES.join(' / ')}，收到 "${look.eyes}"`);
      if (!MOUTHS.includes(look.mouth)) throw new Error(`critter: mouth 只能是 ${MOUTHS.join(' / ')}，收到 "${look.mouth}"`);
      parts[key] = tall ? tallHead(o, look) : roundHead(o, look);
    }
    return key;
  };
  parts.head = parts[headOf({ eyes: 'open', mouth: 'smile' })];
  const raw = puppet({
    parts, scale: 1, outline: { width: tall ? 3.6 : 3.2, color: INK },
    bones: biped({ armBack: 'arm', armFront: 'arm', foreBack: 'fore', foreFront: 'fore', handBack: 'hand', handFront: 'hand',
      thighBack: 'thigh', thighFront: 'thigh', shinBack: 'shin', shinFront: 'shin' }),
  });
  const legs = raw.legs();
  const natural = tall ? 520 : 300;                      // scale 1 时大约的身高
  const k = (o.size ?? natural) / natural;               // 再按 size 缩放
  const LEG = legs.thigh + legs.shin;
  const step = 0.36 * LEG;
  const ARMS = {
    rest: tall ? null : { armFront: -28, foreFront: -30, armBack: 22, foreBack: -20 },
    up: (t) => ({ armFront: -150 + 10 * Math.sin(t * 9), foreFront: -20, armBack: -140 + 10 * Math.sin(t * 9 + 1), foreBack: -20 }),
    carry: { armFront: -70, foreFront: -60, armBack: -60, foreBack: -55 },
    wave: (t) => ({ armFront: -120, foreFront: -40 + 25 * Math.sin(t * 12) }),
    point: { armFront: -85, foreFront: -5 },
    cover: { armFront: -125, foreFront: -95, armBack: -115, foreBack: -95 },
    claws: { armFront: -110, foreFront: -50, armBack: -100, foreBack: -45 },
    knock: (t) => ({ armFront: -95 + 18 * Math.abs(Math.sin(t * 9)), foreFront: -70 }),
    flail: (t) => ({ armFront: -160 + 25 * Math.sin(t * 25), foreFront: -30, armBack: -150 + 25 * Math.cos(t * 23), foreBack: -30 }),
    hips: { armFront: 30, foreFront: -110, armBack: 25, foreBack: -100 },
  };
  /**
   * 画在 x（脚的位置）、ground（地面 y），时间 t（秒，常用场景内时间）。
   * o.walk {from, to, t0, t1, cadence}：t0~t1 从 from 走到 to，之前站在 from、之后站在 to；有 walk 时忽略 x
   * o.flip 朝左；o.hop 0~1 跳起的相位（如 (t*1.5)%1）；o.lean 身体前倾角度；o.dy 整体下移；o.scale 再缩放
   * o.arms 'rest' | 'up' | 'carry' | 'wave' | 'point' | 'cover' | 'claws' | 'knock' | 'flail' | 'hips' | 自定义 pose 对象
   * o.eyes / o.mouth / o.cheeks 表情（见 EYES、MOUTHS；cheeks 'puff' 鼓腮 | 'blush' 脸红）；不给 eyes 时自动眨眼
   * o.talk [t0, t1]：这段时间里嘴一张一合（盖过 mouth）
   */
  function draw(c, x, ground, t, a = {}) {
    let pose = idle(t * (tall ? 0.8 : 1) + (a.phase || 0));
    if (a.walk) {
      const w = a.walk, kk = seg(t, w.t0, w.t1);
      if (kk > 0 && kk < 1) pose = walk(t - w.t0, { ...legs, cadence: w.cadence || (tall ? 2.0 : 2.6), step }).pose;
      x = lerp(w.from, w.to, kk);
    }
    const arms = a.arms ?? 'rest';
    const extra = typeof arms === 'string' ? ARMS[arms] : arms;
    if (extra === undefined) throw new Error(`critter: arms 只能是 ${Object.keys(ARMS).join(' / ')} 或 pose 对象，收到 "${arms}"`);
    if (extra) pose = { ...pose, ...(typeof extra === 'function' ? extra(t) : extra) };
    if (a.lean) pose = { ...pose, torso: (pose.torso || 0) + a.lean };
    const s = k * (a.scale ?? 1);
    let y = ground - LEG * s;
    if (a.hop) y -= Math.max(0, Math.sin(a.hop * Math.PI)) * LEG * 2.2 * s;
    if (a.dy) y += a.dy;
    const eyes = a.eyes ?? (blink(t, { seed: o.seed ?? o.skin }) ? 'shut' : 'open');
    const open = a.talk && talk(t, a.talk[0], a.talk[1], { seed: o.seed ?? o.skin });
    const mouth = a.talk ? (open ? 'open' : (a.mouth === 'open' ? 'flat' : a.mouth ?? 'flat')) : (a.mouth ?? 'smile');
    const head = headOf({ eyes, mouth, cheeks: a.cheeks });
    c.save(); c.translate(x, y); c.scale(s, s);
    raw.draw(c, 0, 0, { pose, flip: !!a.flip, swap: { head } });
    c.restore();
    return { x, y };
  }
  /** 只画头（窗户里探出的脸等）：中心在 (x, y)，高度 h 像素 */
  function face(c, x, y, h, look = {}) {
    const key = headOf({ eyes: look.eyes ?? 'open', mouth: look.mouth ?? 'smile', cheeks: look.cheeks });
    const p = parts[key], sc = h / (tall ? 150 : 110);
    c.save(); c.translate(x, y); c.scale(look.flip ? -sc : sc, sc);
    const cy = tall ? 86 : 112, cx = tall ? 90 : 50;
    c.drawImage(p.canvas, -cx, -cy, p.width, p.height);
    c.restore();
  }
  return { draw, face, height: natural * k, legs: LEG * k, options: o };
}

// ---------------------------------------------------------------- 场景（背景是静态层，在 setup 里建一次）
/**
 * 草地外景：天空、太阳 / 月亮和星星、云、两座撕纸小山、草地、可选一棵树。
 * o: { W, H, ground, night, seed, tree: x 或 false, sky: [上, 下] 两个颜色 }
 */
export function meadow(o) {
  const { W, H, ground: G, night = false, seed = 1 } = o, U = Math.min(W, H) / 1080;
  return staticLayer(W, H, (c) => {
    const sky = c.createLinearGradient(0, 0, 0, G);
    const [top, bottom] = o.sky ?? (night ? ['rgba(54, 62, 112, .92)', 'rgba(112, 104, 160, .9)'] : ['rgba(150, 196, 226, .75)', 'rgba(232, 236, 222, .6)']);
    sky.addColorStop(0, top); sky.addColorStop(1, bottom);
    c.fillStyle = sky; c.fillRect(0, 0, W, G);
    if (night) {
      blob(c, W - 280 * U, 190 * U, 64 * U, 64 * U, '#f4e8bf');
      for (let i = 0; i < 26; i++) { const r = (3 + 3 * rand(seed, 'ss', i)) * U; blob(c, rand(seed, 'sx', i) * W, rand(seed, 'sy', i) * 430 * U, r, r, '#f4e8bf'); }
    } else {
      blob(c, W - 260 * U, 170 * U, 70 * U, 70 * U, '#f2c95a');
      tornPaper(c, ellipsePoints(W * 0.22, 230 * U, 150 * U, 46 * U), { seed: seed + 4, fill: '#fbf6ea', shadow: 0.15 });
      tornPaper(c, ellipsePoints(W * 0.57, 160 * U, 110 * U, 34 * U), { seed: seed + 5, fill: '#fbf6ea', shadow: 0.15 });
    }
    tornPaper(c, ellipsePoints(W * 0.17, G + 160 * U, 820 * U, 300 * U), { seed: seed + 6, fill: night ? '#56705f' : '#a9c48f', shadow: 0.2 });
    tornPaper(c, ellipsePoints(W * 0.83, G + 190 * U, 900 * U, 320 * U), { seed: seed + 7, fill: night ? '#4b6556' : '#98b97e', shadow: 0.2 });
    tornPaper(c, { x: -40, y: G - 6 * U, width: W + 80, height: H - G + 60 }, { seed: seed + 8, fill: night ? '#3f574a' : '#8aae72', shadow: 0.25 });
    hatch(c, { x: 0, y: G, width: W, height: H - G }, { seed: seed + 9, spacing: 18 * U, length: 22 * U, angle: -1.2, tone: 0.45, color: night ? '#2c3d34' : '#5f8a4f', opacity: 0.5 });
    if (o.tree !== false) {
      const tx = o.tree ?? 168 * U;
      fillPath(c, night ? '#5a4636' : '#8a6446', (g) => g.rect(tx - 17 * U, G - 230 * U, 34 * U, 236 * U));
      tornPaper(c, ellipsePoints(tx, G - 300 * U, 120 * U, 110 * U), { seed: seed + 10, fill: night ? '#3d5a45' : '#6f9e5a', shadow: 0.2 });
    }
  });
}

/**
 * 室内：砖墙、木地板，可选壁炉。o: { W, H, ground, seed, wall, floor, fireplace: {x, w} }
 * 壁炉里的火和锅在 seek 里另画（会动）
 */
export function room(o) {
  const { W, H, ground: G, seed = 1 } = o, U = Math.min(W, H) / 1080;
  return staticLayer(W, H, (c) => {
    c.fillStyle = o.wall ?? 'rgba(226, 178, 152, .9)'; c.fillRect(0, 0, W, H);
    for (let r = 0; r < Math.ceil(G / (82 * U)) + 1; r++) for (let i = 0; i < Math.ceil(W / (160 * U)) + 1; i++) {
      const x = i * 160 * U - (r % 2) * 80 * U, y = r * 82 * U;
      c.fillStyle = `rgba(196, 118, 96, ${0.35 + 0.2 * rand(seed, 'rb', r, i)})`; c.fillRect(x + 4, y + 4, 152 * U, 74 * U);
    }
    tornPaper(c, { x: -40, y: G, width: W + 80, height: H - G + 40 }, { seed: seed + 12, fill: o.floor ?? '#9a6a48', shadow: 0.3 });
    if (o.fireplace) {
      const { x, w = 540 * U } = o.fireplace, h = w * 0.82, fw = w * 0.45;
      const shape = new Path2D(); shape.rect(x - w / 2, G - h, w, h); shape.rect(x - fw / 2, -20, fw, G - h + 20);
      c.fillStyle = '#b5604c'; c.fill(shape);
      crossHatch(c, { x: x - w / 2, y: -20, width: w, height: G + 20 }, { seed: seed + 13, clip: shape, tone: 0.35, color: '#6e3326', spacing: 12 });
      fillPath(c, '#3f2e2e', (g) => g.roundRect(x - w * 0.37, G - h * 0.77, w * 0.74, h * 0.77, [80 * U, 80 * U, 0, 0]));
    }
  });
}

/** 壁炉里跳动的火苗：中心 x，地面 ground，宽 w */
export function flames(c, x, ground, w, t, seed = 1) {
  for (let i = 0; i < 5; i++) {
    const fl = 1 + 0.2 * Math.sin(t * 9 + i * 2), x0 = x - w / 2 + i * w / 5;
    poly(c, [[x0, ground - 6], [x0 + w / 10, ground - (0.13 + 0.07 * rand(seed, 'fl', i)) * w * fl], [x0 + w / 5, ground - 6]], i % 2 ? '#f2c95a' : '#e0805e');
  }
}

// ---------------------------------------------------------------- 特效
/** 一阵风（吹气）：从 (x, y) 往右吹，k 是强度 0~1，len 是长度（像素） */
export function gust(c, x, y, t, k, len = 900, U = 1, seed = 1) {
  if (k <= 0.01) return;
  for (let i = 0; i < 7; i++) {
    const ph = (t * 1.6 + rand(seed, 'g', i)) % 1, off = (i - 3) * 30 * U * (0.4 + ph);
    const x0 = x + ph * len * 0.5, x1 = x0 + len * (0.25 + 0.2 * rand(seed, 'gl', i));
    const pts = []; for (let j = 0; j <= 10; j++) { const q = j / 10; pts.push([lerp(x0, x1, q), y + off + Math.sin(q * 6 + t * 9 + i) * 14 * U * (1 + ph)]); }
    c.save(); c.globalAlpha *= k * (1 - ph * 0.6);
    pencil(c, pts, { color: '#ebf4fa', width: 7 * U, seed: boilSeed(t, 60 + i) });   // pencil 只收 #rrggbb，透明度用 globalAlpha
    c.restore();
  }
}
/**
 * 碎片被吹飞：第 i 块原来在 (px, py)，blow 0~1 是吹走的进度。返回 [x, y, 旋转角]。
 * dir 1 往右飞、-1 往左飞
 */
export function flyOff(px, py, i, blow, U = 1, seed = 1, dir = 1) {
  if (blow <= 0) return [px, py, 0];
  const k = easeIn(clamp(blow * (1.1 + rand(seed, 'fa', i) * 0.6) - rand(seed, 'fb', i) * 0.25, 0, 1));
  return [px + dir * k * (700 + 800 * rand(seed, 'fc', i)) * U, py - k * (260 + 420 * rand(seed, 'fd', i)) * U + k * k * 220 * U, k * (rand(seed, 'fe', i) - 0.5) * 9];
}
/** 在 (x, y) 处旋转 rot 后调用 draw(c)：配合 flyOff 画一块碎片 */
export function piece(c, x, y, rot, draw) { c.save(); c.translate(x, y); c.rotate(rot); draw(c); c.restore(); }
/** 水花：p 0~1 是进度 */
export function splash(c, x, y, p, U = 1, seed = 1, color = '#8fc4e6') {
  if (p <= 0 || p >= 1) return;
  for (let i = 0; i < 10; i++) {
    const a = -Math.PI * (0.15 + 0.7 * rand(seed, 'dr', i)), r = (60 + 340 * ease.outCubic(p)) * U;
    blob(c, x + Math.cos(a) * r, y + Math.sin(a) * r + p * p * 220 * U, 12 * U, 16 * U, color);
  }
}
/** 往上飘的热气 / 炊烟：从 (x, y) 开始，n 缕 */
export function steam(c, x, y, t, n = 4, U = 1, gap = 80) {
  for (let i = 0; i < n; i++) {
    const a = (t * 0.5 + i / n) % 1, sx = x + (i - (n - 1) / 2) * gap * U, sy = y - a * 260 * U;
    c.save(); c.globalAlpha *= 1 - a;
    pencil(c, [[sx, sy], [sx + 24 * U, sy - 60 * U], [sx, sy - 120 * U]], { color: '#fffaf0', width: 8 * U, seed: 90 + i });
    c.restore();
  }
}

// ---------------------------------------------------------------- 配音和字幕
/** 某个角色在 t 时是不是正在说话：返回这句台词（LINES 里的一项）或 null */
export function speaking(LINES, who, t) {
  return LINES.find((l) => l.who === who && t >= l.start && t < l.end) ?? null;
}
/**
 * 给 critter 的 o.talk 用：角色 who 在全片时间 t 正在说的那句台词的 [开始, 结束]，减去 from（通常是场景起点，
 * 这样和传给 draw 的场景内时间对得上）；没在说话时返回 undefined。
 *   bunny.draw(c, x, G, lt, { talk: talkOf(LINES, '小兔子', t, S.wait.start) })
 */
export function talkOf(LINES, who, t, from = 0) {
  const l = speaking(LINES, who, t);
  return l ? [l.start - from, l.end - from] : undefined;
}
/**
 * 顶部字幕：一次显示一句（timeline 里的 text cue），淡入、换句时淡出。el 是 <p id="cap">。
 * 结尾前 0.6 秒淡出。
 */
export function captions(el, tl, t) {
  const TEXT = tl.cues.filter((q) => q.kind === 'text');
  let cur = null;
  for (const q of TEXT) if (t >= q.time) cur = q;
  if (!cur) { el.style.opacity = '0'; return; }
  const i = TEXT.indexOf(cur), next = TEXT[i + 1];
  const out = next ? 1 - seg(t, next.time - 0.15, next.time) : 1 - seg(t, tl.durationSec - 0.6, tl.durationSec - 0.1);
  const p = ease.outCubic(cueProgress(tl, t, cur.id));
  if (el.textContent !== cur.text) el.textContent = cur.text;
  el.style.opacity = String(Math.min(p, out));
  el.style.transform = `translateX(-50%) translateY(${(1 - p) * 14}px)`;
}

// ---------------------------------------------------------------- 翻页书
/**
 * 把各场的画面装订成一本书：每一页覆盖一场或几场，翻到下一页的第一场时翻页。
 * pages: [{ scenes: ['id', ...], draw(c, t) }]，draw 画整页（t 是全片时间）
 * 返回 { draw(ctx, t) }，在 seek 里调用。turn 翻页时长（秒）
 */
export function storybook({ tl, pages, turn = 0.8, paper = '#efe5d0' }) {
  const S = Object.fromEntries(tl.scenes.map((s) => [s.id, s]));
  for (const p of pages) for (const id of p.scenes) if (!S[id]) throw new Error(`storybook: timeline.json 里没有场景 "${id}"`);
  const listed = pages.flatMap((p) => p.scenes);
  const missing = tl.scenes.map((s) => s.id).filter((id) => !listed.includes(id));
  if (missing.length) throw new Error(`storybook: 这些场景没有放进任何一页：${missing.join(', ')}`);
  const turns = pages.slice(1).map((p) => S[p.scenes[0]].start);
  const book = pageTurn({
    box: { x: 0, y: 0, width: tl.width, height: tl.height }, turns, duration: turn, paper,
    front: (c, i, t) => { c.save(); pages[i].draw(c, t); c.restore(); },
  });
  return { draw: (ctx, t) => book.draw(ctx, t), scenes: S };
}
