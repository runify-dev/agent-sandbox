#!/usr/bin/env python3
"""合并各场景的字幕（agent-sandbox 加的，不是上游文件）。

manim 给每个场景生成一个和 mp4 同名的 .srt（来自 add_subcaption），时间都从 0 开始。
这里按 concat.txt 的顺序，用 ffprobe 量出每个场景的实际时长，把后面场景的字幕整体往后挪，合成一个 video.srt。

用法：python3 merge-subtitles.py concat.txt [-o video.srt]
退出码：0 成功；1 场景文件缺失或没有任何字幕。
"""
import argparse
import os
import re
import subprocess
import sys

TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_concat(path):
    base = os.path.dirname(os.path.abspath(path))
    files = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"\s*file\s+'(.+)'\s*$", line) or re.match(r"\s*file\s+(\S+)\s*$", line)
            if m:
                p = m.group(1)
                files.append(p if os.path.isabs(p) else os.path.join(base, p))
    return files


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", path], capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def to_s(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000


def fmt(t):
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def read_srt(path):
    """返回 [(开始秒, 结束秒, 文本)]。"""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as f:
        blocks = re.split(r"\n\s*\n", f.read().strip())
    out = []
    for b in blocks:
        lines = b.strip().splitlines()
        for i, line in enumerate(lines):
            m = TIME_RE.search(line)
            if m:
                g = m.groups()
                text = "\n".join(lines[i + 1:]).strip()
                if text:
                    out.append((to_s(*g[:4]), to_s(*g[4:]), text))
                break
    return out


def main():
    ap = argparse.ArgumentParser(description="按 concat.txt 合并各场景的 .srt 字幕")
    ap.add_argument("concat")
    ap.add_argument("-o", "--output", default="video.srt")
    a = ap.parse_args()

    scenes = parse_concat(a.concat)
    if not scenes:
        print("concat.txt 里没有场景", file=sys.stderr)
        return 1
    offset, cues = 0.0, []
    for mp4 in scenes:
        if not os.path.exists(mp4):
            print("场景视频不存在：%s" % mp4, file=sys.stderr)
            return 1
        d = duration(mp4)
        for start, end, text in read_srt(os.path.splitext(mp4)[0] + ".srt"):
            cues.append((offset + start, offset + min(end, d), text))
        offset += d
    if not cues:
        print("没有找到任何字幕（场景里要调用 self.add_subcaption）", file=sys.stderr)
        return 1
    with open(a.output, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(cues, 1):
            f.write("%d\n%s --> %s\n%s\n\n" % (i, fmt(start), fmt(end), text))
    print("合并了 %d 个场景、%d 条字幕，总时长 %.1f 秒 → %s" % (len(scenes), len(cues), offset, a.output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
