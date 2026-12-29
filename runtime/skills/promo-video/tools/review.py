"""promo-video review：给成片做审片素材和客观检查。

用法：python3 -I review.py <作品目录>
读 <作品目录>/out/video.mp4 和 index.html 里的场景表，写 <作品目录>/out/review/：
  <序号>-<场景>/sheet-<起>s-<止>s.jpg   每场一组联系表：4 列 × 3 行、每秒 4 帧（一张 3 秒），从左到右、从上到下
  frames/t-<秒>.png                     每 0.5 秒一帧全分辨率画面，看文字、Logo、边缘细节时用
  report.json                           时长、尺寸、音轨、响度、闪烁嫌疑、结尾黑场等检查结果
stdout 打印一份中文摘要。有问题时退出码 1（闪烁嫌疑除外：剪辑点的光流和片尾闪光是有意的，由人判断）。
"""
import json
import os
import re
import shutil
import subprocess
import sys

FPS_SHEET = 4
FLICKER = 18  # 相邻帧平均亮度（YAVG，0–255）变化超过这个值记为闪烁嫌疑


def run(args):
    return subprocess.run(args, check=True, capture_output=True, text=True)


def scenes(index_html):
    html = open(index_html, encoding="utf-8").read()
    out = []
    for m in re.finditer(r"<div\b[^>]*\bdata-composition-src=\"[^\"]+\"[^>]*>", html):
        tag = m.group(0)
        cid = re.search(r'data-composition-id="([^"]+)"', tag)
        st = re.search(r'data-start="([\d.]+)"', tag)
        du = re.search(r'data-duration="([\d.]+)"', tag)
        if cid and st and du:
            out.append((cid.group(1), float(st.group(1)), float(du.group(1))))
    return sorted(out, key=lambda s: s[1])


def main():
    if len(sys.argv) != 2:
        raise SystemExit("用法：review.py <作品目录>")
    root = sys.argv[1]
    video = os.path.join(root, "out", "video.mp4")
    if not os.path.isfile(video):
        raise SystemExit(f"没有 {video}，先 promo-video render {root}")
    out = os.path.join(root, "out", "review")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(os.path.join(out, "frames"))
    rep = {"video": video, "problems": [], "notes": []}

    probe = json.loads(run(["ffprobe", "-v", "error", "-show_entries",
                            "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", video]).stdout)
    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
    dur = float(probe["format"]["duration"])
    rep.update(width=v["width"], height=v["height"], fps=v["r_frame_rate"], duration=round(dur, 3),
               audio=any(s["codec_type"] == "audio" for s in probe["streams"]))
    if not rep["audio"]:
        rep["problems"].append("成片没有音轨")

    # 每场的联系表（前后各多看 0.2 秒，交接处两边都能看到）
    # 分段渲染（--start/--end）的成片和场景表的时间对不上：整段当成一场
    html = open(os.path.join(root, "index.html"), encoding="utf-8").read()
    m = re.search(r'data-composition-id="main"[^>]*data-duration="([\d.]+)"', html)
    full = float(m.group(1)) if m else dur
    groups = scenes(os.path.join(root, "index.html"))
    if abs(full - dur) > 0.5:
        rep["notes"].append(f"成片 {dur:.1f} 秒、全片 {full:g} 秒：是分段渲染，联系表按整段出，时间从这一段的 0 秒算")
        groups = [("clip", 0.0, dur)]
    rep["scenes"] = []
    for i, (cid, st, du) in enumerate(groups, 1):
        a, b = max(0.0, st - 0.2), min(dur, st + du + 0.2)
        d = os.path.join(out, f"{i}-{cid}")
        os.makedirs(d)
        run(["ffmpeg", "-loglevel", "error", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", video,
             "-vf", f"fps={FPS_SHEET},scale=640:-1,tile=4x3:padding=4:color=black", os.path.join(d, "tmp-%02d.jpg")])
        sheets = []
        for k, f in enumerate(sorted(os.listdir(d))):
            s0 = a + k * 12 / FPS_SHEET
            name = f"sheet-{s0:g}s-{s0 + 12 / FPS_SHEET:g}s.jpg"
            os.rename(os.path.join(d, f), os.path.join(d, name))
            sheets.append(name)
        rep["scenes"].append({"id": cid, "start": st, "end": round(st + du, 3), "dir": d, "sheets": sheets})

    run(["ffmpeg", "-loglevel", "error", "-i", video, "-vf", "fps=2", "-start_number", "0",
         os.path.join(out, "frames", "f-%03d.png")])
    for f in os.listdir(os.path.join(out, "frames")):
        n = int(f[2:5])
        os.rename(os.path.join(out, "frames", f), os.path.join(out, "frames", f"t-{n / 2:04.1f}.png"))

    # 逐帧平均亮度：闪烁嫌疑、结尾是否落到黑场
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", video, "-vf",
                        "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"],
                       check=True, capture_output=True, text=True).stdout
    ys, t = [], 0.0
    for line in r.splitlines():
        if "pts_time:" in line:
            t = float(line.split("pts_time:")[1].split()[0])
        elif "YAVG=" in line:
            ys.append((t, float(line.split("=")[1])))
    sus = [{"t": round(t1, 3), "from": round(y0, 1), "to": round(y1, 1)}
           for (t0, y0), (t1, y1) in zip(ys, ys[1:]) if abs(y1 - y0) > FLICKER]
    rep["flicker_suspects"] = sus
    rep["luma"] = {"min": round(min(y for _, y in ys), 1), "max": round(max(y for _, y in ys), 1),
                   "last": round(ys[-1][1], 1)}
    if ys[-1][1] > 20:
        rep["notes"].append(f"最后一帧平均亮度 {ys[-1][1]:.0f}（黑场约 16）：结尾没有淡出到黑，是硬切")
    if rep["luma"]["max"] > 160:
        t_max = max(ys, key=lambda p: p[1])[0]
        rep["notes"].append(f"{t_max:.2f}s 平均亮度 {rep['luma']['max']:.0f}，接近整屏发白，看一下是否刺眼")

    # 响度（EBU R128）：网络视频一般 -16 ~ -14 LUFS，真峰值不超过 -1 dBTP
    if rep["audio"]:
        e = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", video, "-af", "ebur128=peak=true",
                            "-f", "null", "-"], capture_output=True, text=True).stderr
        i_m = re.findall(r"I:\s+(-?[\d.]+) LUFS", e)
        p_m = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", e)
        if i_m:
            rep["loudness_lufs"] = float(i_m[-1])
            if not -18 <= rep["loudness_lufs"] <= -12:
                rep["notes"].append(f"响度 {rep['loudness_lufs']} LUFS，网络视频一般 -16 ~ -14：调 index.html 里两条 <audio> 的 data-volume")
        if p_m:
            rep["true_peak_db"] = float(p_m[-1])
            if rep["true_peak_db"] > -0.5:
                rep["problems"].append(f"真峰值 {rep['true_peak_db']} dB，会削波：把 data-volume 调小")

    json.dump(rep, open(os.path.join(out, "report.json"), "w"), ensure_ascii=False, indent=1)
    print(f"成片 {rep['width']}x{rep['height']} {rep['fps']} fps，{dur:.2f} 秒，音轨：{'有' if rep['audio'] else '无'}，"
          f"响度 {rep.get('loudness_lufs', '-')} LUFS，峰值 {rep.get('true_peak_db', '-')} dB")
    for s in rep["scenes"]:
        print(f"  {s['id']}（{s['start']:g}–{s['end']:g}s）：{s['dir']}/ 下 {len(s['sheets'])} 张联系表")
    print(f"  全分辨率帧（每 0.5 秒）：{out}/frames/t-<秒>.png")
    print(f"闪烁嫌疑 {len(sus)} 处" + ("：" + "，".join(f"{x['t']}s（{x['from']}→{x['to']}）" for x in sus[:12]) if sus else ""))
    for n in rep["notes"]:
        print("注意：" + n)
    for p in rep["problems"]:
        print("问题：" + p)
    sys.exit(1 if rep["problems"] else 0)


if __name__ == "__main__":
    main()
