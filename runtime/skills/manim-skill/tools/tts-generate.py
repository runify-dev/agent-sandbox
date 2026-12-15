#!/usr/bin/env python3
"""
Offline TTS for the Manim voiceover pipeline (sherpa-onnx + Kokoro v1.1-zh).

agent-sandbox 改编自 Yusuke710/manim-skill 的 tools/tts-generate.py（MIT，许可证见 ../LICENSE.txt）：
命令行参数、narration.txt 格式、timestamps.json 格式和按行缓存的方式保持不变；
后端从 kokoro 包（依赖 PyTorch、运行时联网下载模型）换成 sherpa-onnx + 镜像里预装的
Kokoro v1.1-zh 全精度模型（/opt/models/kokoro-multi-lang-v1_1），默认音色改成中文女声 zf_001，
加了 --speed / --pause / --list-voices，每条之后留一小段停顿，片段用 wav 无损拼接后只编码一次 mp3；
推理线程数按容器的 CPU 配额（cgroup）决定，不按宿主机核数。

Usage:
    python3 tts-generate.py --narration narration.txt                # 默认中文女声 zf_001
    python3 tts-generate.py --narration narration.txt --voice zm_010 # 中文男声
    python3 tts-generate.py --list-voices
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

MODEL_DIR = Path(os.environ.get("MANIM_TTS_MODEL", "/opt/models/kokoro-multi-lang-v1_1"))
# 全精度 model.onnx；目录里只有 int8 版时用 int8
MODEL_FILE = next((MODEL_DIR / f for f in ("model.onnx", "model.int8.onnx") if (MODEL_DIR / f).exists()), MODEL_DIR / "model.onnx")
MODEL_ID = "kokoro-multi-lang-v1_1/" + MODEL_FILE.name
DEFAULT_VOICE = "zf_001"
CACHE_DIR = Path(".tts-cache")
# voices.bin 里音色的顺序（= sherpa-onnx 的 sid），来自 hexgrad/Kokoro-82M-v1.1-zh 的 voices/ 目录
VOICES = ("af_maple af_sol bf_vale zf_001 zf_002 zf_003 zf_004 zf_005 zf_006 zf_007 zf_008 zf_017 zf_018 "
          "zf_019 zf_021 zf_022 zf_023 zf_024 zf_026 zf_027 zf_028 zf_032 zf_036 zf_038 zf_039 zf_040 zf_042 "
          "zf_043 zf_044 zf_046 zf_047 zf_048 zf_049 zf_051 zf_059 zf_060 zf_067 zf_070 zf_071 zf_072 zf_073 "
          "zf_074 zf_075 zf_076 zf_077 zf_078 zf_079 zf_083 zf_084 zf_085 zf_086 zf_087 zf_088 zf_090 zf_092 "
          "zf_093 zf_094 zf_099 zm_009 zm_010 zm_011 zm_012 zm_013 zm_014 zm_015 zm_016 zm_020 zm_025 zm_029 "
          "zm_030 zm_031 zm_033 zm_034 zm_035 zm_037 zm_041 zm_045 zm_050 zm_052 zm_053 zm_054 zm_055 zm_056 "
          "zm_057 zm_058 zm_061 zm_062 zm_063 zm_064 zm_065 zm_066 zm_068 zm_069 zm_080 zm_081 zm_082 zm_089 "
          "zm_091 zm_095 zm_096 zm_097 zm_098 zm_100").split()


def cache_path(text, voice, speed, pause):
    obj = {"model_id": MODEL_ID, "text": text, "voice_id": voice, "speed": speed, "pause": pause}
    key = hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return CACHE_DIR / f"{key}.wav"


def parse_subtitles(narration_path):
    """narration.txt 里 `subtitles:` 下面以 `- ` 开头的每一行（与上游相同）。"""
    text = Path(narration_path).read_text(encoding="utf-8")
    stripped = re.sub(r"```[^\n]*\n", "", text).replace("```", "")
    match = re.search(r"^subtitles:\s*\n(.*?)(?=\n[^\s\-\n]|\Z)", stripped, re.MULTILINE | re.DOTALL)
    if not match:
        sys.exit(f"Error: No 'subtitles:' block found in {narration_path}")
    items = [re.sub(r"^[ \t]*-\s*", "", line).strip()
             for line in match.group(1).splitlines() if re.match(r"^[ \t]*-", line)]
    if not items:
        sys.exit("Error: Empty subtitles list in narration.txt")
    return items


_TTS = None


def cpu_limit():
    """容器实际能用的 CPU 数。docker --cpus 是 cgroup 配额，os.cpu_count() 看到的仍是宿主机全部核数；
    线程开得比配额多会互相抢时间片，反而更慢。"""
    n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    try:  # cgroup v2："<quota> <period>" 或 "max <period>"
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if quota != "max":
            n = min(n, max(1, -(-int(quota) // int(period))))
    except (OSError, ValueError):
        try:  # cgroup v1
            quota = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
            period = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
            if quota > 0:
                n = min(n, max(1, -(-quota // period)))
        except (OSError, ValueError):
            pass
    return n


def get_tts():
    global _TTS
    if _TTS is None:
        import sherpa_onnx
        m = MODEL_DIR
        if not MODEL_FILE.exists():
            sys.exit(f"Error: TTS model not found in {m}")
        cfg = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                    model=str(MODEL_FILE), voices=str(m / "voices.bin"),
                    tokens=str(m / "tokens.txt"), data_dir=str(m / "espeak-ng-data"),
                    dict_dir=str(m / "dict"),
                    lexicon=f"{m / 'lexicon-us-en.txt'},{m / 'lexicon-zh.txt'}"),
                num_threads=min(4, cpu_limit()), provider="cpu"),
            rule_fsts=",".join(str(m / f) for f in ("date-zh.fst", "phone-zh.fst", "number-zh.fst")),
            max_num_sentences=1)
        _TTS = sherpa_onnx.OfflineTts(cfg)
    return _TTS


def synthesize(text, voice, speed, pause, out):
    import numpy as np
    audio = get_tts().generate(text, sid=VOICES.index(voice), speed=speed)
    samples = np.asarray(audio.samples, dtype=np.float32)
    if samples.size == 0:
        raise RuntimeError(f"TTS returned no audio for {text!r}")
    samples = np.concatenate([samples, np.zeros(int(pause * audio.sample_rate), np.float32)])
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(audio.sample_rate)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())


def wav_duration(path):
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def main():
    ap = argparse.ArgumentParser(description="用离线 Kokoro 中文模型把 narration.txt 合成配音")
    ap.add_argument("--narration", "--plan", dest="narration", default="narration.txt")
    ap.add_argument("--voice", default=DEFAULT_VOICE, help="音色，默认 zf_001（中文女声）；中文男声如 zm_010")
    ap.add_argument("--speed", type=float, default=1.0, help="语速，默认 1.0")
    ap.add_argument("--pause", type=float, default=0.3, help="每条之后的停顿秒数，默认 0.3")
    ap.add_argument("--out-audio", default="voiceover.mp3")
    ap.add_argument("--out-timestamps", default="timestamps.json")
    ap.add_argument("--bust", metavar="INDEX_OR_TEXT", help="删掉某一条的缓存（序号从 0 开始，或文字片段）后退出")
    ap.add_argument("--list-voices", action="store_true")
    a = ap.parse_args()

    if a.list_voices:
        print("中文女声：", " ".join(v for v in VOICES if v.startswith("zf_")))
        print("中文男声：", " ".join(v for v in VOICES if v.startswith("zm_")))
        print("英文：", " ".join(v for v in VOICES if not v.startswith("z")))
        return
    if a.voice not in VOICES:
        sys.exit(f"Error: unknown voice {a.voice!r}; see --list-voices")

    subtitles = parse_subtitles(a.narration)
    if a.bust is not None:
        try:
            target = subtitles[int(a.bust)]
        except (ValueError, IndexError):
            hits = [s for s in subtitles if a.bust in s]
            if not hits:
                sys.exit(f"Error: no subtitle matching {a.bust!r}")
            target = hits[0]
        cp = cache_path(target, a.voice, a.speed, a.pause)
        print(("Busted cache for: " if cp.exists() else "No cache entry for: ") + repr(target))
        cp.unlink(missing_ok=True)
        return

    print(f"Found {len(subtitles)} subtitle(s). Voice: {a.voice}. Generating TTS...")
    parts, made, started = [], 0, time.perf_counter()
    for i, text in enumerate(subtitles):
        cp = cache_path(text, a.voice, a.speed, a.pause)
        if cp.exists():
            print(f"  [{i}] cached")
        else:
            synthesize(text, a.voice, a.speed, a.pause, cp)
            made += 1
            print(f"  [{i}] done ({wav_duration(cp):.1f}s)")
        parts.append(cp)
    print(f"  {len(parts) - made} cached, {made} generated in {time.perf_counter() - started:.1f}s")

    # wav 直接拼接，只编码一次 mp3，时长不会因为编码器补帧而漂移
    with tempfile.TemporaryDirectory() as tmp:
        lst = Path(tmp) / "list.txt"
        lst.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-codec:a", "libmp3lame", "-q:a", "2", a.out_audio], check=True)

    start, entries = 0.0, []
    for i, (text, p) in enumerate(zip(subtitles, parts)):
        d = wav_duration(p)
        entries.append({"index": i, "text": text, "start_s": round(start, 3),
                        "end_s": round(start + d, 3), "duration_s": round(d, 3)})
        start += d
    Path(a.out_timestamps).write_text(json.dumps({"total_duration_s": round(start, 3), "subtitles": entries},
                                                 ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Done. {a.out_audio} + {a.out_timestamps} written. Total: {start:.1f}s audio.")


if __name__ == "__main__":
    main()
