// 宣传片背景：纯代码 GLSL 光线追踪 / 光线步进，画面只由时间 t 决定（可以任意 seek，逐帧渲染结果确定）。
// 深空渐变 + 体积光 + 霓虹粒子 + 流动数据光带 + 能量球（体积渲染）+ 门户光环（SDF 步进）
// + 镜面地面（反射光线再追踪一次）+ 光流转场 + 片尾汇聚闪光。
// 品牌色和所有时间点都来自 index.html 里的 window.PROMO，一般不用改这个文件。
(function () {
  "use strict";

  const VERT = `
attribute vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }`;

  const FRAG = `
precision highp float;
uniform vec2 uRes;
uniform float uT;
uniform vec4 uOrb;      // xyz 中心, w 半径
uniform float uOrbI;    // 能量球强度 0..1
uniform float uSuck;    // 吸入漩涡强度
uniform vec4 uPortal;   // xyz 中心, w 主半径
uniform float uPortalI; // 门户强度 0..1
uniform float uBands;   // 数据光带强度
uniform float uRays;    // 体积光强度
uniform float uFlow;    // 光流转场 0..1
uniform float uConv;    // 片尾汇聚 0..1
uniform float uFlash;   // 白光闪
uniform float uFloor;   // 地面可见度
uniform float uCamX;    // 镜头水平漂移

uniform vec3 C1;        // 品牌色：渐变起点
uniform vec3 C2;        // 品牌色：中间
uniform vec3 C3;        // 品牌色：终点

vec3 brand(float x) {
  x = clamp(x, 0.0, 1.0);
  return x < 0.5 ? mix(C1, C2, x * 2.0) : mix(C2, C3, x * 2.0 - 1.0);
}

float hash12(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
vec2 hash22(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.xx + p3.yz) * p3.zy);
}
float hash13(vec3 p3) {
  p3 = fract(p3 * 0.1031);
  p3 += dot(p3, p3.zyx + 31.32);
  return fract((p3.x + p3.y) * p3.z);
}
float noise2(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash12(i), hash12(i + vec2(1, 0)), u.x),
             mix(hash12(i + vec2(0, 1)), hash12(i + vec2(1, 1)), u.x), u.y);
}
float noise3(vec3 p) {
  vec3 i = floor(p), f = fract(p);
  vec3 u = f * f * (3.0 - 2.0 * f);
  float a = hash13(i), b = hash13(i + vec3(1, 0, 0));
  float c = hash13(i + vec3(0, 1, 0)), d = hash13(i + vec3(1, 1, 0));
  float e = hash13(i + vec3(0, 0, 1)), f1 = hash13(i + vec3(1, 0, 1));
  float g = hash13(i + vec3(0, 1, 1)), h = hash13(i + vec3(1, 1, 1));
  return mix(mix(mix(a, b, u.x), mix(c, d, u.x), u.y), mix(mix(e, f1, u.x), mix(g, h, u.x), u.y), u.z);
}
float fbm2(vec2 p) {
  float s = 0.0, a = 0.5;
  for (int i = 0; i < 5; i++) { s += a * noise2(p); p = p * 2.03 + 17.1; a *= 0.5; }
  return s;
}
float fbm3(vec3 p) {
  float s = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { s += a * noise3(p); p = p * 2.07 + 11.3; a *= 0.5; }
  return s;
}

// ---------- 能量球：解析求交 + 体内体积步进 ----------
vec2 sphereHit(vec3 ro, vec3 rd, vec3 c, float r) {
  vec3 oc = ro - c;
  float b = dot(oc, rd);
  float h = b * b - dot(oc, oc) + r * r;
  if (h < 0.0) return vec2(-1.0);
  h = sqrt(h);
  return vec2(-b - h, -b + h);
}

vec3 orbShade(vec3 ro, vec3 rd, out float alpha) {
  alpha = 0.0;
  if (uOrbI <= 0.001) return vec3(0.0);
  vec3 c = uOrb.xyz; float r = uOrb.w;
  vec3 col = vec3(0.0);
  // 外部光晕（光线到球心的最近距离）
  vec3 oc = c - ro;
  float tc = max(dot(oc, rd), 0.0);
  float dmin = length(oc - rd * tc);
  float outside = smoothstep(r * 0.97, r * 1.01, dmin);
  float halo = (exp(-max(dmin - r, 0.0) * 3.2) * 0.22 + exp(-max(dmin - r, 0.0) * 12.0) * 0.3) * outside;
  col += brand(0.35 + 0.25 * sin(uT * 0.8)) * halo;
  vec2 h = sphereHit(ro, rd, c, r);
  if (h.x > 0.0) {
    vec3 p0 = ro + rd * h.x;
    vec3 n = normalize(p0 - c);
    float fres = pow(1.0 - clamp(dot(n, -rd), 0.0, 1.0), 3.0);
    // 体内体积：沿光线积分发光等离子丝（脊状噪声）与核心
    float seg = (h.y - h.x) / 32.0;
    vec3 acc = vec3(0.0);
    for (int i = 0; i < 32; i++) {
      vec3 p = ro + rd * (h.x + (float(i) + 0.5) * seg);
      vec3 q = (p - c) / r;
      float rad = length(q);
      float ang = uT * (0.5 + 1.8 * uSuck) + (1.0 - rad) * 3.0 * uSuck;
      float cs = cos(ang), sn = sin(ang);
      vec3 qr = vec3(cs * q.x - sn * q.z, q.y, sn * q.x + cs * q.z);
      float n = fbm3(qr * 2.3 + vec3(0.0, uT * 0.25, 0.0));
      float ridge = 1.0 - abs(2.0 * n - 1.0);
      float fil = pow(ridge, 11.0) * (1.0 - smoothstep(0.8, 1.0, rad));
      float core = exp(-rad * rad * 12.0);
      vec3 e = brand(0.05 + rad * 0.95) * fil * 3.2 + mix(vec3(0.55, 0.7, 1.0), C1, 0.4) * core * 0.6;
      acc += e * seg * 0.75;
    }
    col += acc;
    // 玻璃外壳：菲涅尔边缘 + 高光
    vec3 L = normalize(vec3(-0.5, 0.8, -0.6));
    float spec = pow(max(dot(reflect(rd, n), L), 0.0), 60.0);
    col += brand(0.35 + 0.5 * fres) * pow(fres, 1.6) * 1.2 + vec3(1.0) * spec * 0.85 + brand(0.2) * 0.03;
    alpha = 1.0;
  }
  return col * uOrbI;
}

// ---------- 门户光环：环面 SDF 光线步进 ----------
float sdTorus(vec3 p, float R, float r) {
  vec2 q = vec2(length(p.xy) - R, p.z);
  return length(q) - r;
}

vec3 portalShade(vec3 ro, vec3 rd, int steps) {
  if (uPortalI <= 0.001) return vec3(0.0);
  vec3 c = uPortal.xyz; float R = uPortal.w; float rr = 0.045 + 0.02 * R;
  vec3 col = vec3(0.0);
  // 门户内部：光线与门户平面相交，画旋转的星门漩涡
  float tp = (c.z - ro.z) / rd.z;
  if (tp > 0.0) {
    vec3 pp = ro + rd * tp - c;
    float rad = length(pp.xy);
    if (rad < R) {
      float a = atan(pp.y, pp.x);
      float k = rad / max(R, 1e-3);
      float sw = sin(a * 5.0 + log(k + 0.02) * 7.0 - uT * 3.2) * 0.5 + 0.5;
      float spin = log(k + 0.05) * 2.2 - uT * 1.1;
      vec2 sp = mat2(cos(spin), -sin(spin), sin(spin), cos(spin)) * (pp.xy / max(R, 1e-3));
      float sw2 = fbm2(sp * 3.0 + 5.0);
      float m = pow(sw, 3.0) * 0.8 + sw2 * 0.7;
      col += brand(k * 0.8 + 0.1) * m * (0.22 + 0.6 * k * k) + vec3(0.6, 0.7, 1.0) * exp(-k * 5.0) * 0.3;
    }
  }
  // 环本体
  float t = 0.0, dmin = 1e9;
  for (int i = 0; i < 64; i++) {
    if (i >= steps) break;
    vec3 p = ro + rd * t - c;
    float d = sdTorus(p, R, rr);
    dmin = min(dmin, d);
    if (d < 0.001) {
      float a = atan(p.y, p.x);
      vec2 e2 = vec2(0.002, 0.0);
      vec3 n = normalize(vec3(sdTorus(p + e2.xyy, R, rr) - sdTorus(p - e2.xyy, R, rr),
                              sdTorus(p + e2.yxy, R, rr) - sdTorus(p - e2.yxy, R, rr),
                              sdTorus(p + e2.yyx, R, rr) - sdTorus(p - e2.yyx, R, rr)));
      float fres = pow(1.0 - clamp(abs(dot(n, rd)), 0.0, 1.0), 2.0);
      float flow = pow(0.5 + 0.5 * sin(a * 3.0 - uT * 4.0), 4.0);
      float spec = pow(max(dot(reflect(rd, n), normalize(vec3(-0.4, 0.8, -0.5))), 0.0), 40.0);
      col += brand(0.5 + 0.5 * sin(a + uT * 0.7)) * (0.3 + 0.8 * fres + 0.8 * flow) + vec3(1.0) * spec * 0.9;
      dmin = 0.0;
      break;
    }
    t += d;
    if (t > 20.0) break;
  }
  col += brand(0.45) * exp(-dmin * 16.0) * 0.8 + brand(0.8) * exp(-dmin * 4.5) * 0.25;
  return col * uPortalI;
}

// ---------- 场景（不含地面）----------
vec3 sceneEmit(vec3 ro, vec3 rd, int portalSteps, out float hitObj) {
  float a;
  vec3 col = orbShade(ro, rd, a);
  hitObj = a;
  col += portalShade(ro, rd, portalSteps);
  return col;
}

// ---------- 背景层 ----------
vec3 sky(vec2 uv) {
  vec3 col = mix(vec3(0.004, 0.005, 0.022), vec3(0.020, 0.010, 0.055), smoothstep(-0.6, 0.6, uv.y + 0.2 * uv.x));
  float neb = fbm2(uv * 2.2 + vec2(uT * 0.015, -uT * 0.01));
  float neb2 = fbm2(uv * 4.5 - vec2(uT * 0.02, 0.0) + 7.0);
  col += brand(0.3 + neb2 * 0.7) * pow(neb, 3.0) * 0.14;
  return col;
}

vec3 stars(vec2 uv) {
  vec3 col = vec3(0.0);
  for (int l = 0; l < 3; l++) {
    float fl = float(l);
    float sc = 22.0 + fl * 18.0;
    vec2 drift = vec2(uT * (0.012 + fl * 0.01) + uCamX * (0.15 + fl * 0.12), uT * 0.004);
    vec2 q = uv * (1.0 + uConv * (1.5 + fl)) ;
    vec2 g = q * sc + drift * sc;
    vec2 id = floor(g), f = fract(g) - 0.5;
    vec2 o = hash22(id + fl * 31.0) - 0.5;
    float d = length(f - o * 0.8);
    float h = hash12(id * 1.7 + fl);
    float tw = 0.6 + 0.4 * sin(uT * (1.0 + h * 3.0) + h * 40.0);
    float s = smoothstep(0.06 - fl * 0.012, 0.0, d) * step(0.72, h) * tw;
    // 霓虹粒子：少数更大、带品牌色
    float neon = smoothstep(0.12, 0.0, d) * step(0.965, h) * (0.6 + 0.4 * sin(uT * 2.0 + h * 9.0));
    col += vec3(0.75, 0.82, 1.0) * s * 0.9 + brand(h) * neon * 1.4;
  }
  return col;
}

vec3 bands(vec2 uv) {
  vec3 col = vec3(0.0);
  if (uBands <= 0.001) return col;
  for (int i = 0; i < 4; i++) {
    float fi = float(i);
    float ph = fi * 1.7;
    float y = -0.08 + (fi - 1.5) * 0.09
              + 0.10 * sin(uv.x * (1.6 + fi * 0.3) + uT * (0.5 + fi * 0.13) + ph)
              + 0.035 * sin(uv.x * 4.3 - uT * 0.9 + ph * 2.0);
    float d = abs(uv.y - y);
    float core = exp(-d * d * 22000.0);
    float glow = exp(-d * 55.0) * 0.35 + exp(-d * 12.0) * 0.08;
    float pk = pow(0.5 + 0.5 * sin(uv.x * 9.0 - uT * (3.0 + fi * 0.7) + ph * 3.0), 18.0);
    vec3 c = brand(0.5 + 0.5 * sin(uv.x * 1.2 + fi + uT * 0.3));
    col += c * (core * (0.5 + 1.6 * pk) + glow * (0.6 + pk));
  }
  return col * uBands;
}

vec3 godRays(vec2 uv) {
  if (uRays <= 0.001) return vec3(0.0);
  vec2 ls = vec2(0.35 + 0.05 * sin(uT * 0.1), 0.62);
  vec2 d = uv - ls;
  float ang = atan(d.x, -d.y);
  float r = length(d);
  float shafts = fbm2(vec2(ang * 7.0, uT * 0.08)) ;
  shafts = pow(smoothstep(0.35, 0.9, shafts), 1.6);
  float fall = exp(-r * 1.6);
  float cone = smoothstep(1.4, 0.2, abs(ang + 0.45));
  return (brand(0.25) * 0.8 + vec3(0.15, 0.2, 0.45)) * shafts * fall * cone * 0.32 * uRays
         + brand(0.2) * exp(-r * 5.0) * 0.12 * uRays;
}

vec3 flowFx(vec2 uv) {
  if (uFlow <= 0.001) return vec3(0.0);
  float r = length(uv);
  float a = atan(uv.y, uv.x);
  float streak = pow(noise2(vec2(a * 55.0, 0.0)), 6.0) + pow(noise2(vec2(a * 140.0, 3.0)), 10.0);
  float travel = 0.5 + 0.5 * sin((r * 1.2 - uT * 2.5) * 6.2832);
  vec3 c = mix(brand(0.0), brand(1.0), 0.5 + 0.5 * sin(a * 2.0 + uT));
  return (c * 1.3 + vec3(0.35)) * streak * r * 1.3 * uFlow + c * uFlow * 0.18 * travel * r;
}

vec3 aces(vec3 x) {
  return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0);
}

void main() {
  vec2 uv = (gl_FragCoord.xy - 0.5 * uRes) / uRes.y;
  vec3 ro = vec3(uCamX, 0.0, -6.4);
  vec3 rd = normalize(vec3(uv.x, uv.y, 1.6));

  vec3 col = sky(uv) + stars(uv) + godRays(uv);

  // 镜面地面：y = -1.55，反射光线再追踪一次能量球与门户
  float floorY = -1.55;
  if (rd.y < 0.0 && uFloor > 0.001) {
    float tf = (floorY - ro.y) / rd.y;
    vec3 pf = ro + rd * tf;
    float fade = exp(-max(tf - 5.0, 0.0) * 0.08);
    vec3 rr = reflect(rd, vec3(0.0, 1.0, 0.0));
    float hobj;
    vec3 refl = sceneEmit(pf + rr * 0.01, rr, 32, hobj);
    float fres = 0.18 + 0.6 * pow(1.0 - clamp(abs(rd.y), 0.0, 1.0), 5.0);
    // 细网格
    vec2 g = abs(fract(pf.xz * 1.2) - 0.5);
    float grid = smoothstep(0.03, 0.0, min(g.x, g.y)) * 0.25 * fade;
    vec3 fcol = vec3(0.012, 0.012, 0.03) + refl * fres * 0.75 + brand(0.4) * grid * 0.5;
    float horizon = smoothstep(0.0, -0.05, rd.y);
    col = mix(col, fcol, horizon * uFloor * fade);
  }

  float hit;
  vec3 em = sceneEmit(ro, rd, 64, hit);
  col = col * (1.0 - 0.7 * hit * uOrbI) + em;
  col += bands(uv);
  col += flowFx(uv);

  // 片尾汇聚：中心核心光
  float rc = length(uv);
  col += (vec3(0.8, 0.85, 1.0) * exp(-rc * 14.0) * 1.2 + brand(0.5) * exp(-rc * 4.0) * 0.6) * uConv;
  col += mix(vec3(0.85, 0.9, 1.0), brand(0.5), 0.55) * uFlash * exp(-rc * 2.2);

  // 暗角
  col *= 1.0 - 0.35 * pow(length(uv * vec2(0.9, 1.2)), 2.2);
  col = aces(col * 0.95);
  col = pow(col, vec3(1.0 / 2.2));
  // 静态抖动防色带（不随时间变化，避免闪烁）
  col += (hash12(gl_FragCoord.xy) - 0.5) / 255.0;
  gl_FragColor = vec4(col, 1.0);
}`;

  // ---------- 时间轴：t → uniforms ----------
  const sm = (a, b, x) => { const k = Math.min(1, Math.max(0, (x - a) / (b - a))); return k * k * (3 - 2 * k); };
  const lerp = (a, b, k) => a + (b - a) * k;
  const pulse = (t, c, w) => Math.exp(-Math.pow((t - c) / w, 2));

  const P = window.PROMO || {};
  const CUTS = P.cuts || [];
  const ORB = P.orb, PORTAL = P.portal, END = P.converge;
  const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const COLORS = (P.colors || ["#2F6BFF", "#7040F0", "#8B3DF0"]).map(hex);

  function params(t) {
    const p = { orbI: 0, orb: [0, 0, 0, 0.5], suck: 0, portalI: 0, portal: [0, 0, 0, 0.1] };
    // 能量球：show 出现 → dock 移到左侧 → hide 消失；suck 期间有吸入漩涡
    if (ORB) {
      p.orbI = sm(ORB.show, ORB.show + 0.9, t) * (1 - sm(ORB.hide[0], ORB.hide[1], t));
      const k = sm(ORB.dock[0], ORB.dock[1], t);
      const orad = lerp(0.85, 0.72, k) * (0.75 + 0.25 * sm(ORB.show, ORB.show + 1.1, t));
      p.orb = [lerp(0, -2.05, k), lerp(0.05, 0.1, k), 0, orad];
      p.suck = sm(ORB.suck[0], ORB.suck[0] + 0.6, t) * (1 - sm(ORB.suck[1] - 0.8, ORB.suck[1], t));
    }
    // 门户：open 展开 → dock 移到左侧并缩小 → close 收拢
    if (PORTAL) {
      const open = sm(PORTAL.open[0], PORTAL.open[1], t);
      const k = sm(PORTAL.dock[0], PORTAL.dock[1], t);
      p.portalI = open * (1 - sm(PORTAL.close[0] + 0.2, PORTAL.close[1], t));
      const pR = lerp(0.05, 1.05, open) * lerp(1, 0.78, k) * (1 - 0.8 * sm(PORTAL.close[0], PORTAL.close[1], t));
      p.portal = [lerp(0, -2.15, k), 0.08, 0, pR];
    }
    // 数据光带：开场强，每个剪辑点涌一下，片尾闪光时让开
    const first = CUTS.length ? CUTS[0] : 4;
    p.bands = 0.3 + 0.35 * (1 - sm(first - 0.4, first + 0.6, t));
    for (const c of CUTS.slice(1)) if (c !== END) p.bands += 0.25 * pulse(t, c, 0.6);
    if (END != null) {
      p.bands += 0.05 * sm(END + 0.2, END + 1.4, t);
      p.bands *= 1 - 0.85 * pulse(t, END + 0.1, 0.35);
    }
    // 体积光：中段（第二个功能段）压暗一些，让节点和文字更清楚
    p.rays = 0.9;
    if (CUTS.length >= 3) p.rays -= 0.4 * sm(CUTS[1], CUTS[1] + 1, t) * (1 - sm(CUTS[2] - 0.5, CUTS[2] + 0.5, t));
    // 光流转场：每个剪辑点一次；片尾汇聚那一次弱一些，主要靠中心闪光
    let flow = 0;
    for (const c of CUTS) flow = Math.max(flow, pulse(t, c, 0.28) * (c === END ? 0.3 : 1));
    p.flow = flow;
    p.conv = END == null ? 0 : sm(END - 1.2, END, t) * (1 - sm(END, END + 1.6, t) * 0.75);
    p.flash = END == null ? 0 : pulse(t, END, 0.17) * 0.45;
    p.floor = 1;
    p.camX = 0.12 * Math.sin(t * 0.18);
    return p;
  }
  window.__bgParams = params;

  // ---------- WebGL ----------
  const host = document.getElementById("bg");
  const canvas = document.createElement("canvas");
  // 渲染分辨率由 promo-video render 按 CPU 核数决定，写在 assets/js/render-env.js（snapshot 时总是 1）
  const SCALE = Math.min(1, Math.max(0.25, (window.PROMO_RENDER && window.PROMO_RENDER.bgScale) || 1));
  const W = Math.round(1920 * SCALE), H = Math.round(1080 * SCALE);
  canvas.width = W; canvas.height = H;
  canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block";
  host.appendChild(canvas);
  const gl = canvas.getContext("webgl", { antialias: false, preserveDrawingBuffer: true, alpha: false });
  function sh(type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  const prog = gl.createProgram();
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT));
  gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
  gl.useProgram(prog);
  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, "aPos");
  gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  const U = {};
  ["C1", "C2", "C3", "uRes", "uT", "uOrb", "uOrbI", "uSuck", "uPortal", "uPortalI", "uBands", "uRays", "uFlow", "uConv", "uFlash", "uFloor", "uCamX"]
    .forEach((n) => (U[n] = gl.getUniformLocation(prog, n)));
  gl.viewport(0, 0, W, H);
  gl.uniform3fv(U.C1, COLORS[0]); gl.uniform3fv(U.C2, COLORS[1]); gl.uniform3fv(U.C3, COLORS[2]);

  let last = -1;
  function draw(t) {
    if (t === last) return;
    last = t;
    const p = params(t);
    gl.uniform2f(U.uRes, W, H);
    gl.uniform1f(U.uT, t);
    gl.uniform4fv(U.uOrb, p.orb);
    gl.uniform1f(U.uOrbI, p.orbI);
    gl.uniform1f(U.uSuck, p.suck);
    gl.uniform4fv(U.uPortal, p.portal);
    gl.uniform1f(U.uPortalI, p.portalI);
    gl.uniform1f(U.uBands, p.bands);
    gl.uniform1f(U.uRays, p.rays);
    gl.uniform1f(U.uFlow, p.flow);
    gl.uniform1f(U.uConv, p.conv);
    gl.uniform1f(U.uFlash, p.flash);
    gl.uniform1f(U.uFloor, p.floor);
    gl.uniform1f(U.uCamX, p.camX);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    const px = new Uint8Array(4);
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px); // 等 GPU 画完
  }
  window.addEventListener("hf-seek", (e) => draw(e.detail.time));
  draw(0);
})();
