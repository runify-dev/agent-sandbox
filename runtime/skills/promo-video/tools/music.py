"""promo-video 的配乐和音效：纯代码合成（numpy / scipy），史诗电子风，A 小调，Am–F–C–G 每小节一个和弦。

用法：python3 -I music.py <作品目录>
读 <作品目录>/audio/cues.json，写 <作品目录>/assets/audio/music.wav 和 sfx.wav（48 kHz、16 bit、立体声，长度 = duration）。

cues.json：
  bpm       速度，默认 120（一小节 = 240 / bpm 秒）
  duration  全片秒数
  cuts      剪辑点（秒），应落在小节线上。第一个 = 鼓进来（drop），倒数第二个 = 进入高潮段（超锯齿和弦），
            最后一个 = 片尾重击（climax）；中间的剪辑点前一拍有军鼓过门，每个剪辑点有镲片
  sfx       音效列表，每项 {"t": 秒, "kind": 种类, ...}，声音自动比画面晚一帧（1/30 秒）落下：
            transition（光流转场，在 t 达到最响）  panel（面板滑入）  swoosh（小物件飞过）
            pop（弹出，可选 pitch、pan）  ticks（打字，n 个、间隔 every）  click（按钮）
            shimmer（闪光扫过，dur）  vacuum（吸入，dur）  boom（低频重击，level）
  可选 level：每个音效的音量倍数
同一个 cues.json 每次生成的结果完全相同（固定随机种子）。
"""
import sys
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, fftconvolve

SR = 48000
rng = np.random.default_rng(20261218)  # 固定种子：每次生成完全相同


def t_axis(n):
    return np.arange(n) / SR


def stereo(x, pan=0.0):
    # pan: -1 左 … 1 右（等功率）
    a = (pan + 1) * np.pi / 4
    return np.stack([x * np.cos(a), x * np.sin(a)], axis=1)


def add(buf, sig, t0):
    i0 = int(round(t0 * SR))
    if i0 < 0:
        sig = sig[-i0:]
        i0 = 0
    i1 = min(len(buf), i0 + len(sig))
    if i1 > i0:
        buf[i0:i1] += sig[: i1 - i0]


def lp(x, fc, order=2):
    return sosfilt(butter(order, min(fc, SR * 0.45), "low", fs=SR, output="sos"), x, axis=0)


def hp(x, fc, order=2):
    return sosfilt(butter(order, fc, "high", fs=SR, output="sos"), x, axis=0)


def bp(x, lo, hi, order=2):
    return sosfilt(butter(order, [lo, min(hi, SR * 0.45)], "band", fs=SR, output="sos"), x, axis=0)


def sweep_filter(x, f0, f1, kind="low", block=512):
    """随时间从 f0 扫到 f1 的滤波（逐块换系数）。"""
    out = np.zeros_like(x)
    nblk = int(np.ceil(len(x) / block))
    for b in range(nblk):
        k = b / max(nblk - 1, 1)
        f = f0 * (f1 / f0) ** k
        seg = x[b * block:(b + 1) * block]
        if kind == "band":
            sos = butter(2, [f * 0.7, min(f * 1.4, SR * 0.45)], "band", fs=SR, output="sos")
        else:
            sos = butter(2, min(f, SR * 0.45), kind, fs=SR, output="sos")
        # 块内独立滤波，块边界用短交叉淡化避免咔哒
        y = sosfilt(sos, np.concatenate([x[max(0, b * block - 256):b * block], seg]), axis=0)[-len(seg):]
        out[b * block:b * block + len(seg)] = y
    return out


def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def saw(f, n, phase=0.0):
    t = t_axis(n)
    return 2.0 * ((f * t + phase) % 1.0) - 1.0


def supersaw(f, n, voices=7, spread=0.012):
    out = np.zeros(n)
    for v in range(voices):
        d = (v - (voices - 1) / 2) / ((voices - 1) / 2) * spread
        out += saw(f * (1 + d), n, phase=rng.random())
    return out / voices


def adsr(n, a, d, s, r, total=None):
    t = t_axis(n)
    total = total if total is not None else n / SR
    env = np.where(t < a, t / max(a, 1e-4), 1.0)
    env = np.where((t >= a) & (t < a + d), 1 - (1 - s) * (t - a) / max(d, 1e-4), env)
    env = np.where(t >= a + d, s, env)
    rel = np.clip((total - t) / max(r, 1e-4), 0, 1)
    return env * rel


def reverb_ir(seconds=2.4, seed=7):
    r = np.random.default_rng(seed)
    n = int(SR * seconds)
    t = t_axis(n)
    env = np.exp(-t * 6.9 / seconds)
    L = r.standard_normal(n) * env
    R = r.standard_normal(n) * env
    ir = np.stack([lp(L, 7000), lp(R, 7000)], axis=1)
    return ir / np.sqrt((ir ** 2).sum())


IR = reverb_ir()


def reverb(st, wet=0.2):
    l = fftconvolve(st[:, 0], IR[:, 0])[: len(st)]
    r = fftconvolve(st[:, 1], IR[:, 1])[: len(st)]
    return st + wet * np.stack([l, r], axis=1)


# ------------------------------------------------------------------ 乐器
def kick(level=1.0):
    n = int(0.45 * SR)
    t = t_axis(n)
    f = 46 + 110 * np.exp(-t * 28)
    ph = 2 * np.pi * np.cumsum(f) / SR
    body = np.sin(ph) * np.exp(-t * 7.5)
    click = hp(rng.standard_normal(n), 2500) * np.exp(-t * 300) * 0.35
    return np.tanh((body + click) * 1.6) * level


def clap(level=1.0):
    n = int(0.35 * SR)
    t = t_axis(n)
    noise = bp(rng.standard_normal(n), 900, 5200)
    env = np.zeros(n)
    for k, dt in enumerate([0.0, 0.011, 0.022]):
        env += np.exp(-np.clip(t - dt, 0, None) * 120) * (t >= dt) * (0.7 if k < 2 else 1.0)
    env += np.exp(-t * 14) * 0.35
    return noise * env * level


def hat(open_=False, level=1.0):
    n = int((0.32 if open_ else 0.06) * SR)
    t = t_axis(n)
    x = hp(rng.standard_normal(n), 7500)
    return x * np.exp(-t * (9 if open_ else 70)) * level


def crash(level=1.0, dur=2.6):
    n = int(dur * SR)
    t = t_axis(n)
    x = hp(rng.standard_normal(n), 4500)
    return x * np.exp(-t * 2.2) * level


def snare(level=1.0):
    n = int(0.22 * SR)
    t = t_axis(n)
    tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30)
    nz = bp(rng.standard_normal(n), 1500, 8000) * np.exp(-t * 22)
    return (tone * 0.5 + nz) * level


def boom(level=1.0, dur=3.5):
    n = int(dur * SR)
    t = t_axis(n)
    f = 32 + 60 * np.exp(-t * 6)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 1.3)
    nz = lp(rng.standard_normal(n), 900) * np.exp(-t * 5) * 0.8
    return np.tanh((body + nz) * 1.4) * level


def riser(dur, f0=200, f1=6000, level=1.0):
    n = int(dur * SR)
    t = t_axis(n)
    nz = sweep_filter(rng.standard_normal(n), f0, f1, "band")
    f = midi(45) * 2 ** (t / dur * 2.0)
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR) * 0.25
    env = (t / dur) ** 2.2
    return (nz * 1.6 + tone) * env * level


def reverse_swell(dur, level=1.0):
    n = int(dur * SR)
    t = t_axis(n)
    x = hp(rng.standard_normal(n), 3000) * np.exp(-(dur - t) * 3.2)
    return x * level


# ------------------------------------------------------------------ 编曲
# A 小调：Am – F – C – G，每和弦一小节
PROG = [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]]
ROOT = [45, 41, 48, 43]


def chord_at(bar):
    return PROG[bar % 4], ROOT[bar % 4]


def music(cfg):
    bpm = float(cfg.get("bpm", 120))
    beat = 60.0 / bpm
    bar_len = 4 * beat
    dur = float(cfg["duration"])
    n_all = int(SR * dur)
    cuts = sorted(cfg.get("cuts", []))
    drop = cuts[0] if cuts else bar_len * 2
    climax = cuts[-1] if len(cuts) >= 2 else dur - bar_len * 2
    epic = cuts[-2] if len(cuts) >= 3 else climax - bar_len * 4
    mids = cuts[1:-1]
    bar_of = lambda t: int(round(t / bar_len))
    b_drop, b_epic, b_climax = bar_of(drop), bar_of(epic), bar_of(climax)
    n_bars = int(np.ceil(dur / bar_len))

    drums = np.zeros((n_all, 2)); bass = np.zeros(n_all); pads = np.zeros((n_all, 2))
    arp = np.zeros((n_all, 2)); lead = np.zeros((n_all, 2)); fx = np.zeros((n_all, 2))
    kicks = []
    mid_bar = bar_of(mids[0]) if mids else b_drop + 2

    for bar in range(n_bars):
        t0 = bar * bar_len
        notes, root = chord_at(bar - b_drop)
        if bar >= b_climax:
            notes, root = PROG[0], ROOT[0]
        # 铺底和弦：开场轻、中段适中、高潮段最满
        lvl = 0.55 if bar < b_drop else (0.7 if bar < b_epic else (1.0 if bar < b_climax else 0.9))
        n = int((bar_len + 0.6) * SR)
        p = np.zeros(n)
        for m in notes + [notes[0] + 12]:
            p += supersaw(midi(m), n)
        p = lp(p, 1800 if bar < b_epic else 3200) * adsr(n, 0.25, 0.4, 0.8, 0.6) * lvl
        add(pads, stereo(p, -0.35) * 0.55 + stereo(p, 0.35) * 0.55, t0)

        drums_on = b_drop <= bar < b_climax
        last = bar == b_climax - 1  # 高潮前一小节：只留前两拍的底鼓，后面是军鼓滚奏
        for bt in range(4):
            tb = t0 + bt * beat
            if drums_on and not (last and bt >= 2):
                add(drums, stereo(kick(0.95)), tb); kicks.append(tb)
            if drums_on and bt in (1, 3) and not last:
                add(drums, stereo(clap(0.42), 0.05), tb)
            if drums_on and not last:
                add(drums, stereo(hat(level=0.16), 0.3), tb + beat / 2)
                if bar >= mid_bar:
                    add(drums, stereo(hat(level=0.07), -0.3), tb + beat / 4)
                    add(drums, stereo(hat(level=0.07), -0.3), tb + 3 * beat / 4)
                if bar >= b_epic and bt == 3:
                    add(drums, stereo(hat(True, 0.09), 0.2), tb + beat / 2)
        # 贝斯：八分音符根音
        if drums_on:
            for e in range(8 if not last else 4):
                n = int(min(0.24, beat * 0.48) * SR)
                f = midi(root - 12 if e % 2 == 0 else root)
                b = saw(f, n) * 0.6 + np.sin(2 * np.pi * f * t_axis(n)) * 0.7
                add(bass, lp(b, 900) * adsr(n, 0.004, 0.08, 0.6, 0.05) * 0.55, t0 + e * beat / 2)
        # 琶音：16 分音符
        if drums_on and not last:
            seq = [notes[0], notes[1], notes[2], notes[0] + 12, notes[2], notes[1], notes[0] + 12, notes[2]]
            for k in range(16):
                n = int(min(0.16, beat * 0.32) * SR)
                f = midi(seq[k % 8] + 12)
                a = saw(f, n) * 0.5 + np.sign(np.sin(2 * np.pi * f * t_axis(n))) * 0.25
                a = lp(a, 2600 if bar < mid_bar else 4200) * adsr(n, 0.003, 0.09, 0.0, 0.02)
                add(arp, stereo(a * (0.16 if bar < b_epic else 0.2), 0.45 * np.sin(k * 0.9)), t0 + k * beat / 4)
        # 高潮段：超锯齿和弦切分重拍
        if b_epic <= bar < b_climax - 1:
            for off in (0.0, 1.5 * beat, 3 * beat):
                n = int(0.42 * SR)
                st = np.zeros(n)
                for m in notes + [notes[0] + 12]:
                    st += supersaw(midi(m + 12), n, spread=0.016)
                st = lp(st, 5200) * adsr(n, 0.004, 0.2, 0.35, 0.12)
                add(lead, stereo(st, -0.5) * 0.18 + stereo(st, 0.5) * 0.18, t0 + off)

    # 剪辑点：镲片；中间的剪辑点前加军鼓过门
    for c in cuts[:-1]:
        add(fx, stereo(crash(0.32), 0.1), c)
    for c in mids:
        for k in range(4):
            add(drums, stereo(snare(0.25 + 0.08 * k), -0.1), c - beat + k * beat / 4)
    # 开场：低频长音 + 上升铺垫进 drop
    n = int((drop + 0.2) * SR)
    sub = np.sin(2 * np.pi * midi(33) * t_axis(n)) * adsr(n, min(1.5, drop / 3), 0.5, 1.0, 0.5) * 0.35
    add(fx, stereo(sub), 0.0)
    rl = min(2.0, drop)
    add(fx, stereo(riser(rl, 300, 5000, 0.22)), drop - rl)
    # 高潮前：军鼓滚奏逐渐加密 + 上升铺垫，最后 1/8 拍留白，climax 重击
    t, start = climax - bar_len, climax - bar_len
    while t < climax - beat / 2 * 0.56:
        prog_k = (t - start) / bar_len
        add(drums, stereo(snare(0.18 + 0.35 * prog_k), 0.05), t)
        t += beat / 2 if prog_k < 0.25 else (beat / 4 if prog_k < 0.5 else beat / 8)
    add(fx, stereo(riser(bar_len, 250, 9000, 0.32)), climax - bar_len - 0.25)
    add(fx, stereo(reverse_swell(1.2, 0.25)), climax - 1.2)
    add(fx, stereo(boom(0.9)), climax)
    add(fx, stereo(crash(0.45, 3.5), -0.1), climax)
    add(drums, stereo(kick(1.0)), climax); kicks.append(climax)

    # 侧链：贝斯、铺底、琶音随底鼓压缩
    sc = np.ones(n_all); tt = t_axis(n_all)
    for k in kicks:
        i0 = int(k * SR); seg = tt[i0:i0 + int(0.3 * SR)] - k
        sc[i0:i0 + len(seg)] = np.minimum(sc[i0:i0 + len(seg)], 1 - 0.65 * np.exp(-seg / 0.09))
    bass_st = stereo(bass * sc); pads *= sc[:, None]; arp *= sc[:, None]
    # 琶音延迟（附点八分）
    d = int(0.75 * beat * SR); dl = np.zeros_like(arp)
    dl[d:] += arp[:-d] * 0.35; dl[2 * d:] += arp[:-2 * d] * 0.15
    arp = arp + dl[:, ::-1]

    wet_bus = reverb(pads + arp + lead * 0.8 + fx * 0.5, 0.22)
    mix = drums + bass_st + wet_bus + fx * 0.5 + lead * 0.2
    mix *= np.clip((dur - tt) / 1.2, 0, 1)[:, None]  # 最后 1.2 秒淡出
    return mix


# ------------------------------------------------------------------ 音效
FR = 1 / 30  # 一帧：声音比画面晚一帧落下


def whoosh(dur, peak, f0=300, f1=4000, level=1.0, pan0=-0.6, pan1=0.6):
    n = int(dur * SR)
    t = t_axis(n)
    x = sweep_filter(rng.standard_normal(n), f0, f1, "band")
    env = np.exp(-((t - peak) / (dur * 0.28)) ** 2)
    pan = pan0 + (pan1 - pan0) * t / dur
    a = (pan + 1) * np.pi / 4
    return np.stack([x * env * np.cos(a), x * env * np.sin(a)], axis=1) * level


def pop(level=1.0, pitch=1.0):
    n = int(0.12 * SR)
    t = t_axis(n)
    f = (420 + 380 * np.exp(-t * 60)) * pitch
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 45)
    tick = hp(rng.standard_normal(n), 3000) * np.exp(-t * 400) * 0.4
    return (body + tick) * level


def key_tick(level=1.0):
    n = int(0.03 * SR)
    t = t_axis(n)
    return bp(rng.standard_normal(n), 2500, 9000) * np.exp(-t * 260) * level


def ui_click(level=1.0):
    n = int(0.06 * SR)
    t = t_axis(n)
    return (bp(rng.standard_normal(n), 1200, 7000) * np.exp(-t * 180) + np.sin(2 * np.pi * 900 * t) * np.exp(-t * 120) * 0.4) * level


def shimmer(dur, level=1.0):
    n = int(dur * SR)
    t = t_axis(n)
    x = bp(rng.standard_normal(n), 5000, 12000) * (0.5 + 0.5 * np.sin(2 * np.pi * 14 * t))
    env = np.sin(np.pi * t / dur) ** 1.5
    pan = -0.8 + 1.6 * t / dur
    a = (pan + 1) * np.pi / 4
    return np.stack([x * env * np.cos(a), x * env * np.sin(a)], axis=1) * level


def vacuum(dur, level=1.0):
    n = int(dur * SR)
    t = t_axis(n)
    x = sweep_filter(rng.standard_normal(n), 2500, 300, "band") * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    env = np.sin(np.pi * t / dur) ** 0.8
    return stereo(x * env * level)


def sfx(cfg):
    n_all = int(SR * float(cfg["duration"]))
    s = np.zeros((n_all, 2))
    for i, e in enumerate(cfg.get("sfx", [])):
        t, kind, lv = float(e["t"]), e["kind"], float(e.get("level", 1.0))
        pan = float(e.get("pan", 0.0))
        if kind == "transition":  # 三种走向轮换，避免每次一样
            v = [(1.0, 0.82, 400, 6000, -0.6, 0.6), (1.2, 0.95, 250, 3500, 0.6, -0.6), (0.9, 0.7, 500, 8000, -0.6, 0.6)][i % 3]
            add(s, whoosh(v[0], v[1], v[2], v[3], 0.55 * lv, v[4], v[5]), t - v[1] + FR)
        elif kind == "panel":
            add(s, whoosh(0.7, 0.35, 300, 2500, 0.22 * lv, 0.7, 0.2), t - 0.35 + FR)
        elif kind == "swoosh":
            add(s, whoosh(0.5, 0.3, 800, 5000, 0.18 * lv, pan - 0.4, pan), t)
        elif kind == "pop":
            add(s, stereo(pop(0.38 * lv, float(e.get("pitch", 1.0))), pan), t + FR)
        elif kind == "ticks":
            for k in range(int(e.get("n", 10))):
                add(s, stereo(key_tick((0.16 + 0.04 * (k % 3)) * lv), 0.15 * ((k % 5) - 2) / 2), t + k * float(e.get("every", 0.085)) + FR)
        elif kind == "click":
            add(s, stereo(ui_click(0.45 * lv), pan), t + FR)
        elif kind == "shimmer":
            add(s, shimmer(float(e.get("dur", 1.0)), 0.15 * lv), t)
        elif kind == "vacuum":
            add(s, vacuum(float(e.get("dur", 3.0)), 0.35 * lv), t)
        elif kind == "boom":
            add(s, stereo(boom(0.5 * lv, float(e.get("dur", 2.5)))), t + FR)
        else:
            raise SystemExit(f"cues.json 第 {i + 1} 个音效的 kind 不认识：{kind}")
    return s


def master(x, peak_db=-1.0):
    x = np.tanh(x * 1.2) / 1.2  # 柔和限幅
    peak = np.abs(x).max()
    return x * (10 ** (peak_db / 20) / peak) if peak > 0 else x


if __name__ == "__main__":
    import json, os
    if len(sys.argv) != 2:
        raise SystemExit("用法：music.py <作品目录>")
    root = sys.argv[1]
    cfg = json.load(open(os.path.join(root, "audio", "cues.json"), encoding="utf-8"))
    out = os.path.join(root, "assets", "audio")
    os.makedirs(out, exist_ok=True)
    m = master(music(cfg), -1.0)
    s = master(sfx(cfg), -3.0)
    wavfile.write(os.path.join(out, "music.wav"), SR, (m * 32767).astype(np.int16))
    wavfile.write(os.path.join(out, "sfx.wav"), SR, (s * 32767).astype(np.int16))
    print(f"已生成 {out}/music.wav、sfx.wav（{len(m) / SR:.1f} 秒，{len(cfg.get('sfx', []))} 个音效）")
