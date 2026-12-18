#!/usr/bin/env python3
"""检查渲染出的视频和配音是否同步（agent-sandbox 加的，不是上游文件）。

配音 voiceover.mp3 是一条连续的音轨，第 i 句从 timestamps.json 的 start_s 开始；
画面里第 i 条字幕（add_subcaption）的开始时间 = 前面各场景的实际时长之和 + 它在本场景里的时间。
两者之差就是这一句的音画错位。这里按 concat.txt 量出每个场景的实际时长（ffprobe），
读各场景同名的 .srt，逐句和 timestamps.json 对比，并比较视频总长和配音总长。

用渲染结果说话：不要为了查同步去给 manim 的 play / wait 打补丁、读 renderer.time，
manim 自己的计时是对的，这个脚本量的就是最终视频。

用法：python3 check-sync.py concat.txt [--timestamps timestamps.json] [--tol 0.3]
退出码：0 同步；1 有错位（每行 FAIL 写明场景、第几句、差多少秒、怎么改）；2 文件缺失或读不了。
"""
import argparse
import importlib.util
import json
import os
import sys

# 复用 merge-subtitles.py 的 concat / srt 解析和时长测量，保证两边算法一致
_spec = importlib.util.spec_from_file_location(
    "merge_subtitles", os.path.join(os.path.dirname(os.path.abspath(__file__)), "merge-subtitles.py"))
ms = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ms)


def main():
    ap = argparse.ArgumentParser(description="对比渲染出的字幕时间和配音时间")
    ap.add_argument("concat")
    ap.add_argument("--timestamps", default="timestamps.json")
    ap.add_argument("--tol", type=float, default=0.3, help="允许的错位秒数，默认 0.3")
    a = ap.parse_args()

    try:
        with open(a.timestamps, encoding="utf-8") as f:
            ts = json.load(f)
        lines = ts["subtitles"]
        scenes = ms.parse_concat(a.concat)
    except (OSError, ValueError, KeyError) as exc:
        print("读不了输入：%s" % exc, file=sys.stderr)
        return 2
    if not scenes:
        print("concat.txt 里没有场景", file=sys.stderr)
        return 2

    cues, offset = [], 0.0  # (场景名, 场景内开始, 绝对开始, 文本)
    for mp4 in scenes:
        if not os.path.exists(mp4):
            print("场景视频不存在：%s" % mp4, file=sys.stderr)
            return 2
        name = os.path.splitext(os.path.basename(mp4))[0]
        d = ms.duration(mp4)
        subs = ms.read_srt(os.path.splitext(mp4)[0] + ".srt")
        if not subs:
            print("WARN  %s  这个场景没有旁白（%.2fs）：配音是连续的，它后面的每一句都会比画面早 %.2fs"
                  % (name, d, d))
        for start, _end, text in subs:
            cues.append((name, start, offset + start, text))
        offset += d

    fails = []
    if len(cues) != len(lines):
        fails.append("字幕 %d 条，配音 %d 句：每句旁白要对应一次 add_subcaption，数量和顺序都要一致"
                     % (len(cues), len(lines)))
    worst = 0.0
    for i, ((name, local, start, text), line) in enumerate(zip(cues, lines)):
        if text.replace("\n", "") != line["text"].replace("\n", ""):
            fails.append("%s  第 %d 句文字和 narration 不一致：画面「%s」，配音「%s」"
                         % (name, i, text[:30], line["text"][:30]))
            break  # 后面的对应关系已经乱了，逐句比较没有意义
        drift = start - line["start_s"]
        worst = max(worst, abs(drift))
        if abs(drift) > a.tol:
            fails.append("%s  第 %d 句（场景内 %.2fs）画面比配音%s %.2fs：「%s」"
                         % (name, i, local, "晚" if drift > 0 else "早", abs(drift), line["text"][:20]))
    total = ts.get("total_duration_s", lines[-1]["end_s"] if lines else 0.0)
    if abs(offset - total) > a.tol:
        fails.append("视频总长 %.2fs，配音总长 %.2fs，差 %.2fs" % (offset, total, offset - total))

    if fails:
        for msg in fails[:20]:
            print("FAIL  " + msg)
        if len(fails) > 20:
            print("……还有 %d 条" % (len(fails) - 20))
        print("改法：只看第一条 FAIL 所在的场景——错位是从那里开始的，后面的多半是被它带偏的。"
              "每段用 wait_until(self, 段落结束时间) 收尾（见 SKILL.md 的模板），"
              "动画总时长不要超过这一段的 duration_s，然后只重渲染这个场景再检查。")
        return 1
    print("同步：%d 句，最大错位 %.2fs，视频 %.2fs / 配音 %.2fs" % (len(cues), worst, offset, total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
