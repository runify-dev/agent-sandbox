#!/usr/bin/env python3
"""检查渲染出的画面有没有内容出框或贴边（agent-sandbox 加的，不是上游文件）。

按固定间隔抽帧，每帧估出背景色（出现最多的颜色），和背景色差得多的像素算作内容：
- FAIL 出框：画面最外圈 2 像素里有内容，说明文字或图形被画面边缘切掉了；
- WARN 贴边：内容离边缘不到画面宽/高的 1.5%，看起来挤在边上。
只沿边缘找成段的内容：穿过边缘的细线（曲线、坐标轴延伸出去）和贯穿整条边的线（背景网格、边框）不算。
不看文字之间是否重叠，重叠仍要按时间点抽帧检查。

输入是场景视频，或 concat.txt（逐个检查里面列的场景，结果按场景名和场景内时间报告，方便只重渲染出问题的场景）。
请检查没烧字幕的视频（各场景 mp4 或 video_silent.mp4），否则烧进去的字幕可能被当成内容。

用法：python3 check-frames.py concat.txt [--fps 2] [--save-dir bad-frames]
      python3 check-frames.py media/videos/script/480p15/Scene3_Solve.mp4
退出码：0 没有出框（可能有 WARN）；1 有内容出框；2 视频读不了。
"""
import argparse
import json
import os
import re
import subprocess
import sys

import numpy as np

EDGE_PX = 2          # 最外圈多少像素算"出框"
TOL = 48             # 和背景色在任一通道差多少算内容（0–255）
FULL_SPAN = 0.9      # 沿边连续超过这个比例的线（网格、边框）不算
EDGE_NAMES = {"left": "左边缘", "right": "右边缘", "top": "上边缘", "bottom": "下边缘"}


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


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", path],
        capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or "ffprobe 失败")
    streams = json.loads(out.stdout).get("streams") or []
    if not streams:
        raise RuntimeError("没有视频轨")
    return int(streams[0]["width"]), int(streams[0]["height"])


def frames(path, w, h, fps):
    """逐帧产出 (时间, HxWx3 uint8)。第一帧总在 0 秒，最后一帧也会抽到。"""
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-i", path,
         "-vf", f"fps={fps}:round=down", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    size = w * h * 3
    i = 0
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        yield i / fps, np.frombuffer(buf, np.uint8).reshape(h, w, 3)
        i += 1
    proc.stdout.close()
    err = proc.stderr.read().decode(errors="replace").strip()
    if proc.wait() != 0 or i == 0:
        raise RuntimeError(err or "一帧都没读出来")


def content_mask(img):
    q = (img >> 4).astype(np.int32)
    key = (q[..., 0] << 8) | (q[..., 1] << 4) | q[..., 2]
    bg = img[key == np.bincount(key.ravel()).argmax()].mean(axis=0)
    return (np.abs(img.astype(np.int16) - bg.astype(np.int16)) > TOL).any(axis=2)


def runs(profile, min_run, max_run, max_gap):
    """沿边找成簇的内容，返回 [(起, 止)]。

    被边缘切开的字形是一串挨得很近的短段（每一笔只有几像素），先把间隔不超过 max_gap 的段并成一簇；
    簇的总长在 [min_run, max_run) 才算。孤立的细线（网格线、曲线穿过边缘）太短，贯穿整条边的线太长，都不算。
    """
    padded = np.concatenate(([0], profile.astype(np.int8), [0]))
    d = np.diff(padded)
    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1) - 1
    clusters = []
    for s, e in zip(starts, ends):
        if clusters and s - clusters[-1][1] - 1 <= max_gap:
            clusters[-1][1] = e
        else:
            clusters.append([s, e])
    return [(int(s), int(e)) for s, e in clusters if min_run <= e - s + 1 < max_run]


def bands(mask, margin):
    """每条边的 (出框带, 贴边带)，都压成沿边方向的一维 profile。"""
    m = mask
    return {
        "left": (m[:, :EDGE_PX].any(1), m[:, EDGE_PX:margin[0]].any(1)),
        "right": (m[:, -EDGE_PX:].any(1), m[:, -margin[0]:-EDGE_PX].any(1)),
        "top": (m[:EDGE_PX, :].any(0), m[EDGE_PX:margin[1], :].any(0)),
        "bottom": (m[-EDGE_PX:, :].any(0), m[-margin[1]:-EDGE_PX, :].any(0)),
    }


def manim_coord(edge, lo, hi, w, h):
    """沿边的像素区间换成 manim 坐标（按默认画面高 8 个单位、原点在中心）。"""
    unit = h / 8.0
    if edge in ("left", "right"):
        a, b = (h / 2 - hi) / unit, (h / 2 - lo) / unit
        return f"y≈{a:+.1f}~{b:+.1f}"
    a, b = (lo - w / 2) / unit, (hi - w / 2) / unit
    return f"x≈{a:+.1f}~{b:+.1f}"


def check_video(path, fps, margin_frac, save_dir):
    w, h = probe(path)
    margin = (max(EDGE_PX + 1, round(w * margin_frac)), max(EDGE_PX + 1, round(h * margin_frac)))
    min_run = max(6, h // 80)  # 线条（描边 2~8 像素）不够长，被切的字形够长
    max_gap = max(4, h // 60)  # 同一个字的笔画间隔
    hits = {}     # (level, edge) -> [t0, t1, lo, hi, frames]
    n = 0
    for t, img in frames(path, w, h, fps):
        n += 1
        bad = False
        for edge, (outer, inner) in bands(content_mask(img), margin).items():
            length = len(outer)
            for level, profile in (("FAIL", outer), ("WARN", inner)):
                found = runs(profile, min_run, int(length * FULL_SPAN), max_gap)
                if level == "WARN" and ("FAIL", edge) in hits and hits[("FAIL", edge)][1] == t:
                    continue  # 同一帧同一条边已经出框，贴边就不再报
                if not found:
                    continue
                lo, hi = min(s for s, _ in found), max(e for _, e in found)
                g = hits.get((level, edge))
                if g and t - g[1] <= 1.5 / fps:
                    g[1], g[2], g[3] = t, min(g[2], lo), max(g[3], hi)
                    g[4] += 1
                else:
                    if g:
                        hits.setdefault("done", []).append((level, edge, *g))
                    hits[(level, edge)] = [t, t, lo, hi, 1]
                bad |= level == "FAIL"
        if bad and save_dir:
            from PIL import Image
            os.makedirs(save_dir, exist_ok=True)
            name = os.path.splitext(os.path.basename(path))[0]
            Image.fromarray(img).save(os.path.join(save_dir, f"{name}_{t:.1f}s.png"))
    out = hits.pop("done", [])
    out += [(level, edge, *g) for (level, edge), g in hits.items()]
    out.sort(key=lambda r: (r[2], r[0] != "FAIL"))
    return n, w, h, out


def main():
    ap = argparse.ArgumentParser(description="检查画面有没有内容出框或贴边")
    ap.add_argument("inputs", nargs="+", help="场景 mp4，或 concat.txt")
    ap.add_argument("--fps", type=float, default=2, help="每秒抽几帧，默认 2")
    ap.add_argument("--margin", type=float, default=0.015, help="贴边阈值，占画面宽/高的比例，默认 0.015")
    ap.add_argument("--save-dir", help="把出框的帧存成 PNG 到这个目录（给用户看）")
    args = ap.parse_args()

    videos = []
    for p in args.inputs:
        videos += parse_concat(p) if p.endswith(".txt") else [p]
    if not videos:
        print("没有要检查的视频", file=sys.stderr)
        return 2

    total = fails = warns = 0
    for path in videos:
        name = os.path.splitext(os.path.basename(path))[0]
        try:
            n, w, h, found = check_video(path, args.fps, args.margin, args.save_dir)
        except (OSError, RuntimeError) as e:
            print(f"ERROR {name}：读不了 {path}：{e}", file=sys.stderr)
            return 2
        total += n
        for level, edge, t0, t1, lo, hi, cnt in found:
            axis = "y" if edge in ("left", "right") else "x"
            when = f"{t0:.1f}s" if t0 == t1 else f"{t0:.1f}–{t1:.1f}s"
            what = "内容出框" if level == "FAIL" else "内容贴边"
            print(f"{level}  {name}  {when}  {EDGE_NAMES[edge]}{what}  "
                  f"{axis} {lo}–{hi} px（{manim_coord(edge, lo, hi, w, h)}）  {cnt} 帧")
            fails += level == "FAIL"
            warns += level == "WARN"

    print(f"检查了 {len(videos)} 个视频、{total} 帧（每秒 {args.fps:g} 帧）："
          + (f"{fails} 处出框" if fails else "没有内容出框")
          + (f"，{warns} 处贴边" if warns else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
