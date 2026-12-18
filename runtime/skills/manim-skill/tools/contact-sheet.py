#!/usr/bin/env python3
"""按旁白逐句抽帧，拼成几张带标注的总览图（agent-sandbox 加的，不是上游文件）。

每句旁白（各场景 .srt 里的一条字幕）取一帧，默认取在这句 85% 处：动画通常在句首播放、句尾停住，
这时看到的是这一句最终的画面。没有旁白的场景取中间一帧。每格下方标着
「#句号 · 视频里的秒数 · 场景名 场景内秒数」和这句旁白，句号和 timestamps.json 的 index、
check-sync.py 的「第 N 句」一致。

用途：
- 交付前看一遍整个视频：一张图里有 9 句，比一帧一帧地抽、一帧一帧地看省得多；
- 找某个画面：先看打印出的「句号 → 时间」对照表，按句号或时间取图，不要猜时间点反复抽帧；
- 没有看图工具时，把这几张图连同视频一起 upload 给用户。
读的是各场景的 mp4（没有烧字幕），所以画面不会被字幕挡住。

用法：python3 contact-sheet.py concat.txt                  # 全部句子，每张 3×3，写到 sheets/
      python3 contact-sheet.py concat.txt --lines 15-22     # 只要第 15～22 句
      python3 contact-sheet.py concat.txt --scene Scene4_SelfSimilar
      python3 contact-sheet.py concat.txt --times 7,12.5    # 视频里第 7、12.5 秒（用户说「0:07 那里」时用）
      python3 contact-sheet.py concat.txt --lines 19        # 只有一格时按原分辨率输出
退出码：0 成功；1 没有可取的帧（句号、场景名或时间不对）；2 输入读不了。
"""
import argparse
import importlib.util
import io
import os
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

# 复用 merge-subtitles.py 的 concat / srt 解析和时长测量，句号和时间与 check-sync.py 一致
_spec = importlib.util.spec_from_file_location(
    "merge_subtitles", os.path.join(os.path.dirname(os.path.abspath(__file__)), "merge-subtitles.py"))
ms = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ms)

FONT = "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"
SHEET_W = 1920  # 一张图的最大宽度；看图工具一般还会缩到长边 1024 左右


def parse_lines(spec):
    """'3,5-7' -> {3, 5, 6, 7}"""
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out


def grab(mp4, t):
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "%.3f" % max(0.0, t), "-i", mp4,
                        "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                       capture_output=True)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("取不到 %s 在 %.2fs 的帧：%s" % (mp4, t, r.stderr.decode(errors="replace").strip()))
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def fit(draw, text, f, width):
    """截断到一行放得下。"""
    if draw.textlength(text, font=f) <= width:
        return text
    while text and draw.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return text + "…"


def cell(img, cell_w, head, body):
    scale = cell_w / img.width
    pic = img.resize((cell_w, max(1, round(img.height * scale))), Image.LANCZOS)
    size = max(12, cell_w // 28)
    f = font(size)
    pad = size // 3
    strip = 2 * size + 3 * pad
    out = Image.new("RGB", (cell_w, pic.height + strip), (32, 32, 32))
    out.paste(pic, (0, 0))
    d = ImageDraw.Draw(out)
    d.text((pad, pic.height + pad), fit(d, head, f, cell_w - 2 * pad), font=f, fill=(255, 214, 102))
    d.text((pad, pic.height + 2 * pad + size), fit(d, body, f, cell_w - 2 * pad), font=f, fill=(235, 235, 235))
    return out


def main():
    ap = argparse.ArgumentParser(description="按旁白逐句抽帧，拼成带标注的总览图")
    ap.add_argument("concat")
    ap.add_argument("--lines", help="只要这些句，如 15-22 或 3,5,7（句号从 0 开始，同 timestamps.json 的 index）")
    ap.add_argument("--scene", help="只要这个场景")
    ap.add_argument("--times", help="改为取视频里这些秒数的帧，如 7,12.5")
    ap.add_argument("--at", type=float, default=0.85, help="取在一句的哪个位置，0～1，默认 0.85（动画播完、画面停住时）")
    ap.add_argument("--cols", type=int, default=3)
    ap.add_argument("--rows", type=int, default=3)
    ap.add_argument("-o", "--out-dir", default="sheets")
    a = ap.parse_args()

    try:
        scenes = ms.parse_concat(a.concat)
    except OSError as exc:
        print("读不了 %s：%s" % (a.concat, exc), file=sys.stderr)
        return 2
    if not scenes:
        print("concat.txt 里没有场景", file=sys.stderr)
        return 2

    # 每句旁白一项：(句号或 None, 场景名, mp4, 场景内取帧时间, 视频里的时间, 旁白)
    items, offset, n = [], 0.0, 0
    table, cues = [], []  # cues: (场景名, 场景内开始, 结束, 句号, 旁白)，给 --times 找对应的旁白
    for mp4 in scenes:
        if not os.path.exists(mp4):
            print("场景视频不存在：%s" % mp4, file=sys.stderr)
            return 2
        name = os.path.splitext(os.path.basename(mp4))[0]
        d = ms.duration(mp4)
        last = max(0.0, d - 0.05)
        subs = ms.read_srt(os.path.splitext(mp4)[0] + ".srt")
        if not subs:
            items.append((None, name, mp4, d / 2, offset + d / 2, "（这个场景没有旁白，取中间一帧）"))
        for start, end, text in subs:
            t = min(start + a.at * (end - start), last)
            items.append((n, name, mp4, t, offset + t, text.replace("\n", "")))
            cues.append((name, start, end, n, text.replace("\n", "")))
            table.append("#%-3d %-13s %s  %s" % (n, "%.1f–%.1fs" % (offset + start, offset + end), name,
                                                  text.replace("\n", "")[:24]))
            n += 1
        offset += d

    if a.times:
        picked = []
        for tt in a.times.split(","):
            t = float(tt)
            off = 0.0
            for mp4 in scenes:
                d = ms.duration(mp4)
                if t < off + d or mp4 == scenes[-1]:
                    local = min(max(0.0, t - off), max(0.0, d - 0.05))
                    name = os.path.splitext(os.path.basename(mp4))[0]
                    # 这一刻对应的旁白
                    hit = next((c for c in cues if c[0] == name and c[1] <= local < c[2]), None)
                    picked.append((hit[3] if hit else None, name, mp4, local, off + local,
                                   hit[4] if hit else "（这一刻没有旁白）"))
                    break
                off += d
        items = picked
    else:
        if a.lines:
            want = parse_lines(a.lines)
            items = [it for it in items if it[0] in want]
        if a.scene:
            items = [it for it in items if it[1] == a.scene]
    if not items:
        print("没有可取的帧：检查 --lines / --scene / --times（共 %d 句，视频 %.1fs）" % (n, offset), file=sys.stderr)
        return 1

    os.makedirs(a.out_dir, exist_ok=True)
    per = a.cols * a.rows
    written = []
    for k in range(0, len(items), per):
        chunk = items[k:k + per]
        cols = min(a.cols, len(chunk))
        gap = 4
        cells = []
        for idx, name, mp4, local, absolute, say in chunk:
            img = grab(mp4, local)
            cell_w = min(img.width, (SHEET_W - (cols - 1) * gap) // cols)
            head = "%s%.1fs · %s %.1fs" % ("#%d · " % idx if idx is not None else "", absolute, name, local)
            cells.append(cell(img, cell_w, head, say))
        cw = max(c.width for c in cells)
        ch = max(c.height for c in cells)
        rows = (len(cells) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cw + (cols - 1) * gap, rows * ch + (rows - 1) * gap), (90, 90, 90))
        for i, c in enumerate(cells):
            sheet.paste(c, ((i % cols) * (cw + gap), (i // cols) * (ch + gap)))
        path = os.path.join(a.out_dir, "sheet-%d.png" % (k // per + 1))
        sheet.save(path)
        labels = [("%.1fs" % it[4]) if a.times or it[0] is None else ("#%d" % it[0]) for it in chunk]
        written.append("%s  %d×%d  %s" % (path, sheet.width, sheet.height, " ".join(labels)))

    if not a.times and not a.lines and not a.scene:
        print("句号 → 视频里的时间（找画面按句号取，不要猜时间点）：")
        print("\n".join(table))
        print()
    print("写了 %d 张图：" % len(written))
    print("\n".join(written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
