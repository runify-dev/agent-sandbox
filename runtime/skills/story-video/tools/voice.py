#!/usr/bin/env python3
"""story-video voice <作品目录>：按 lines.json 合成多角色配音，并生成 flipbook 要的时间轴。

读 <作品目录>/lines.json（角色和音色、分场、每句台词），用镜像里预装的离线 Kokoro 中文模型（sherpa-onnx，
复用 manim-skill 的 tools/tts-generate.py）逐句合成，按句间停顿排进各场，写出：

  assets/narration.wav   整条配音（每句放在算好的时间上）
  assets/SOURCES.json    配音的来源记录（flipbook 要求每个声音文件都有）
  timeline.json          场景（每拍 0.25 秒，场景长度按台词算）、每句一个字幕 cue、音效 cue、配音音轨
  narration.js           每句的说话人和起止时间、每个音效的时间（ES 模块：import { LINES, SCENES, CUES } from './narration.js'）
  narration.json         同上，给人看；narration.srt 字幕文件
  story.json             已经存在时，按各 beat 的位置重填 beats[].text（和字幕 cue 一致）

每句的音频按 (文字, 音色, 语速) 缓存在 <作品目录>/.tts-cache/，改了一句只重新合成这一句。
"""
import argparse
import importlib.util
import json
import math
import sys
import wave
from pathlib import Path

TTS_TOOL = Path("/opt/skills/manim-skill/tools/tts-generate.py")
BEAT = 0.25                 # timeline 用 bpm 240、每小节 1 拍：1 拍 = 1 小节 = 0.25 秒
DEFAULTS = {"gap": 0.35, "pause": 0.8, "lead": 0.3, "ending": 2.5}


def fail(msg):
    sys.exit(f"story-video voice：{msg}")


def load_tts():
    if not TTS_TOOL.exists():
        fail(f"找不到配音工具 {TTS_TOOL}（在 manim-skill 里，镜像里应该预装）")
    spec = importlib.util.spec_from_file_location("tts_generate", TTS_TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_wav(path):
    import numpy as np
    with wave.open(str(path)) as w:
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32767
    return data, rate


def parse(cfg):
    """把 lines.json 规整成 scenes：[{id, lines: [{who, text, say, after}], pad, lead, duration, hold, cues}]"""
    voices = cfg.get("voices") or {}
    if not voices:
        fail('lines.json 缺少 "voices"：每个角色的音色，如 {"旁白": {"voice": "zf_001", "speed": 0.95}}')
    scenes = cfg.get("scenes")
    if not scenes:
        fail('lines.json 缺少 "scenes"')
    seen, out = set(), []
    for si, s in enumerate(scenes):
        sid = s.get("id")
        if not sid or not all(ch.isascii() and (ch.isalnum() or ch in "-_") for ch in sid):
            fail(f"第 {si + 1} 个场景的 id 只能用英文字母、数字、- 和 _（收到 {sid!r}）")
        if sid in seen:
            fail(f"场景 id 重复：{sid}")
        seen.add(sid)
        lines = []
        for li, ln in enumerate(s.get("lines") or []):
            if isinstance(ln, list):
                if len(ln) != 2:
                    fail(f"场景 {sid} 第 {li + 1} 句要写成 [\"角色\", \"台词\"]")
                ln = {"who": ln[0], "text": ln[1]}
            who, text = ln.get("who"), (ln.get("text") or "").strip()
            if who not in voices:
                fail(f"场景 {sid} 第 {li + 1} 句的角色 {who!r} 不在 voices 里（有：{'、'.join(voices)}）")
            if not text:
                fail(f"场景 {sid} 第 {li + 1} 句没有台词")
            lines.append({"who": who, "text": text, "say": (ln.get("say") or text).strip(), "after": ln.get("after")})
        if not lines and not s.get("duration"):
            fail(f"场景 {sid} 没有台词，要写 duration（秒）")
        out.append({**s, "lines": lines})
    return voices, out


def main():
    ap = argparse.ArgumentParser(prog="story-video voice", description="按 lines.json 合成多角色配音并生成 timeline.json")
    ap.add_argument("dir", help="作品目录（里面有 lines.json）")
    a = ap.parse_args()
    root = Path(a.dir)
    src = root / "lines.json"
    if not src.exists():
        fail(f"{src} 不存在。先用 story-video new {a.dir} 建作品目录")
    try:
        cfg = json.loads(src.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        fail(f"lines.json 不是合法的 JSON：{e}")
    opt = {k: float(cfg.get(k, v)) for k, v in DEFAULTS.items()}
    voices, scenes = parse(cfg)

    tts = load_tts()
    tts.CACHE_DIR = root / ".tts-cache"
    for who, v in voices.items():
        if v.get("voice") not in tts.VOICES:
            fail(f"角色 {who} 的音色 {v.get('voice')!r} 不存在，用 story-video voices 查看可选音色")

    # 1. 逐句合成（有缓存就跳过）
    clips, made = {}, 0
    for s in scenes:
        for ln in s["lines"]:
            v = voices[ln["who"]]
            speed = float(v.get("speed", 1.0))
            cp = tts.cache_path(ln["say"], v["voice"], speed, 0.0)
            if not cp.exists():
                tts.synthesize(ln["say"], v["voice"], speed, 0.0, cp)
                made += 1
                print(f"  合成 {ln['who']}：{ln['text']}", file=sys.stderr, flush=True)
            ln["wav"] = cp
            clips[cp] = None
    print(f"配音：{len(clips) - made} 句用缓存，{made} 句新合成", file=sys.stderr)

    # 2. 排时间：每场从拍子网格上开始，句与句之间留 gap，最后一句后留 pause（场景的 pad 可改），
    #    场景长度向上取整到整拍；最后一场再多留 ending 秒给结尾
    import numpy as np
    rate = None
    t0, timeline_scenes, lines_out, cues, cue_times = 0.0, [], [], [], {}
    for si, s in enumerate(scenes):
        t = t0 + float(s.get("lead", opt["lead"] if s["lines"] else 0))
        for li, ln in enumerate(s["lines"]):
            data, r = read_wav(ln["wav"])
            if rate is None:
                rate = r
            ln["id"] = f"{s['id']}-{li + 1}"
            ln["start"], ln["end"] = round(t, 3), round(t + len(data) / r, 3)
            ln["data"] = data
            t = ln["end"] + (float(ln["after"]) if ln.get("after") is not None else opt["gap"])
        end = (s["lines"][-1]["end"] if s["lines"] else t0) + float(s.get("pad", opt["pause"]))
        if si == len(scenes) - 1:
            end += opt["ending"]
        end = max(end, t0 + float(s.get("duration", 0)))
        bars = max(1, math.ceil((end - t0) / BEAT - 1e-6))
        sc = {"id": s["id"], "bars": bars}
        if s.get("hold"):
            sc["hold"] = True
        timeline_scenes.append(sc)
        s["start"], s["end"] = round(t0, 3), round(t0 + bars * BEAT, 3)
        for ln in s["lines"]:
            beat = round((ln["start"] - t0) / BEAT, 2)
            settle = round(min(1.0, bars - beat - 0.05), 2)
            if cfg.get("captions", True):
                cues.append({"id": ln["id"], "scene": s["id"], "beat": beat, "kind": "text", "text": ln["text"],
                             "settleBeats": max(0, settle)})
            lines_out.append({"id": ln["id"], "scene": s["id"], "who": ln["who"], "text": ln["text"],
                              "start": ln["start"], "end": ln["end"]})
        for q in s.get("cues") or []:
            if "id" not in q:
                fail(f"场景 {s['id']} 的 cues 每项都要有 id")
            at = float(q.get("at", 0))
            if q.get("line"):
                n = int(q["line"])
                if not 1 <= n <= len(s["lines"]):
                    fail(f"场景 {s['id']} 的 cue {q['id']} 指向第 {n} 句，这一场只有 {len(s['lines'])} 句")
                at += s["lines"][n - 1]["start"] - t0
            # 音效吸附到整拍：flipbook 验收时要求音效的峰值落在 cue 那一帧上，落在半拍上的 cue 在 ffmpeg 5.1 下会差出几帧
            beat = round(at / BEAT)
            if not 0 <= beat < bars:
                fail(f"场景 {s['id']} 的 cue {q['id']} 落在 {at:.2f} 秒，超出了这一场（{bars * BEAT:.2f} 秒）")
            cue = {"id": q["id"], "scene": s["id"], "beat": beat, "kind": q.get("kind", "sfx")}
            for k in ("sfx", "file", "gain"):
                if k in q:
                    cue[k] = q[k]
            cues.append(cue)
            cue_times[q["id"]] = round(t0 + beat * BEAT, 3)
        t0 += bars * BEAT
    total = t0
    rate = rate or 24000

    # 3. 混音：每句放在自己的起点上
    mix = np.zeros(int(math.ceil(total * rate)) + 1, dtype="float32")
    for s in scenes:
        for ln in s["lines"]:
            i = int(round(ln["start"] * rate))
            seg = ln.pop("data")[: len(mix) - i]
            mix[i:i + len(seg)] += seg
    (root / "assets").mkdir(exist_ok=True)
    with wave.open(str(root / "assets" / "narration.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(mix, -1, 1) * 32767).astype("<i2").tobytes())

    # 4. timeline.json（保留已有的 seed）
    tl_path = root / "timeline.json"
    old = json.loads(tl_path.read_text(encoding="utf-8")) if tl_path.exists() else {}
    tl = {"version": 1, "width": int(cfg.get("width", 1920)), "height": int(cfg.get("height", 1080)),
          "fps": int(cfg.get("fps", 24)), "seed": int(cfg.get("seed", old.get("seed", 1))),
          "bpm": 240, "beatsPerBar": 1, "scenes": timeline_scenes, "cues": cues,
          "audio": {"mode": "file", "file": "assets/narration.wav", "offset": 0, "fadeIn": 0, "fadeOut": 0.3}}
    tl_path.write_text(json.dumps(tl, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 5. 声音来源记录
    sp = root / "assets" / "SOURCES.json"
    sources = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    sources["narration.wav"] = {
        "source": "本作品的配音，由 story-video voice 按 lines.json 离线合成",
        "license": "generated",
        "tool": "Kokoro v1.1-zh（sherpa-onnx，离线）",
        "prompt": "\n".join(f"{l['who']}（{voices[l['who']]['voice']}）：{l['text']}" for l in lines_out),
    }
    sp.write_text(json.dumps(sources, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 6. 给 index.html 和人看的台词时间表、字幕
    scene_out = {s["id"]: {"start": s["start"], "end": s["end"], "lines": [ln["id"] for ln in s["lines"]]} for s in scenes}
    (root / "narration.js").write_text(
        "// 由 story-video voice 根据 lines.json 生成，不要手改（改 lines.json 后重新运行）。时间单位：秒，从片头算起\n"
        f"export const LINES = {json.dumps(lines_out, ensure_ascii=False, indent=1)};\n"
        f"export const SCENES = {json.dumps(scene_out, ensure_ascii=False, indent=1)};\n"
        f"export const CUES = {json.dumps(cue_times, ensure_ascii=False)};\n", encoding="utf-8")
    (root / "narration.json").write_text(json.dumps({"duration": round(total, 3), "scenes": scene_out, "lines": lines_out,
                                                     "cues": cue_times},
                                                    ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def ts(x):
        return f"{int(x // 3600):02d}:{int(x % 3600 // 60):02d}:{x % 60:06.3f}".replace(".", ",")
    (root / "narration.srt").write_text("".join(f"{i + 1}\n{ts(l['start'])} --> {ts(l['end'])}\n{l['text']}\n\n"
                                                for i, l in enumerate(lines_out)), encoding="utf-8")

    # 7. story.json：按 beat 的位置把字幕分给各个 beat（flipbook 要求 beats[].text 和字幕 cue 一字不差、顺序一致）
    st_path = root / "story.json"
    if st_path.exists() and cfg.get("captions", True):
        story = json.loads(st_path.read_text(encoding="utf-8"))
        beats = story.get("beats") or []
        starts = []
        for b in beats:
            at = b.get("at")
            sid, off = (at, 0) if isinstance(at, str) else ((at or {}).get("scene"), float((at or {}).get("beat", 0)))
            if sid not in scene_out:
                fail(f"story.json 的 beat {b.get('id')!r} 的 at 指向不存在的场景 {sid!r}")
            starts.append(scene_out[sid]["start"] + off * BEAT)
        for i, b in enumerate(beats):
            lo, hi = starts[i], starts[i + 1] if i + 1 < len(beats) else math.inf
            text = [l["text"] for l in lines_out if lo - 1e-6 <= l["start"] < hi - 1e-6]
            if text:
                b["text"] = text
            else:
                b.pop("text", None)
        st_path.write_text(json.dumps(story, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 8. 汇报
    print(f"总时长 {total:.2f} 秒，{len(scenes)} 场，{len(lines_out)} 句")
    for s in scenes:
        print(f"  {s['id']:<16} {s['start']:7.2f} ~ {s['end']:7.2f} 秒（{s['end'] - s['start']:.2f} 秒）")
        for ln in s["lines"]:
            print(f"      {ln['id']:<20} {ln['start'] - s['start']:6.2f} ~ {ln['end'] - s['start']:6.2f}  {ln['who']}：{ln['text']}")
        for q in s.get("cues") or []:
            print(f"      音效 {q['id']:<17} {cue_times[q['id']] - s['start']:6.2f}  {q.get('sfx') or q.get('file')}")
    print("（每句后面的时间是场景内时间。已写入 assets/narration.wav、timeline.json、narration.js、narration.json、narration.srt"
          + ("、story.json 的 beats[].text" if st_path.exists() and cfg.get("captions", True) else "") + "）")


if __name__ == "__main__":
    main()
