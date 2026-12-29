#!/bin/sh
# promo-video 技能的测试：构建镜像时用沙箱用户运行，失败则构建失败。
# 1. new：从模板新建，同时合成配乐；不能覆盖已有作品
# 2. check：模板 0 error
# 3. snapshot：WebGL 背景（软件渲染）真的画出来了：能量球那一帧中间亮、四周暗
# 4. render：草稿质量渲染片尾 4 秒，核对尺寸、时长、音轨；review：结尾淡出到黑、没有问题项
# 5. music：换一套 cues（100 BPM、30 秒）也能合成，长度对
set -eu
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "promo-video 测试失败：$1" >&2; tail -30 "$t/log" >&2 2>/dev/null || true; exit 1; }

promo-video new film > log 2>&1 || fail "new"
promo-video new film > log 2>&1 && fail "new 应该拒绝覆盖已有作品"
for f in index.html compositions/orb.html assets/js/bg.js assets/js/gsap.min.js assets/fonts/Outfit-Bold.ttf \
         assets/logos/logo-wordmark.svg audio/cues.json assets/audio/music.wav assets/audio/sfx.wav; do
    [ -s "film/$f" ] || fail "new 没有生成 $f"
done

promo-video check film > log 2>&1 || fail "check 没通过"
grep -q " 0 error(s)" log || fail "check 有 error"

promo-video snapshot film --at 6,20,38 > log 2>&1 || fail "snapshot"
[ "$(ls film/out/snapshot/frame-*-at-*s.png 2>/dev/null | wc -l)" -eq 3 ] || fail "snapshot 应该有 3 帧"
[ -s film/out/snapshot/frame-00-at-6s.png ] || fail "snapshot 没有 6s 的画面"
python3 -I - film/out/snapshot/frame-00-at-6s.png <<'PY' || fail "背景着色器没有画出来（能量球那一帧中间应该比四周亮）"
import subprocess, sys
def yavg(crop):
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", sys.argv[1], "-vf",
                          f"crop={crop},signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"],
                         capture_output=True, text=True, check=True).stdout
    return float(out.split("YAVG=")[1].split()[0])
center, corner = yavg("300:300:810:380"), yavg("300:300:0:780")
assert center > corner + 25, (center, corner)
PY

promo-video render film --draft --start 36 --end 40 > log 2>&1 || fail "render"
grep -q "背景按 0.5 倍分辨率渲染（草稿" log || fail "render --draft 应该用 0.5 倍背景分辨率"
grep -q "bgScale: 1 " film/assets/js/render-env.js || fail "render 完 render-env.js 应该恢复成全分辨率"
[ -s film/out/video.mp4 ] || fail "没有 out/video.mp4"
ffprobe -v error -show_entries stream=codec_type,width,height:format=duration -of json film/out/video.mp4 > probe.json 2>log || fail "ffprobe"
python3 -I - probe.json <<'PY' || fail "成片不对：$(cat probe.json)"
import json, sys
p = json.load(open(sys.argv[1]))
v = [s for s in p["streams"] if s["codec_type"] == "video"][0]
assert (v["width"], v["height"]) == (1920, 1080), v
assert any(s["codec_type"] == "audio" for s in p["streams"]), "没有音轨"
assert abs(float(p["format"]["duration"]) - 4.0) < 0.2, p["format"]
PY
promo-video review film > log 2>&1 || fail "review 报了问题"
python3 -I - film/out/review/report.json <<'PY' || fail "review 的结果不对"
import json, sys
r = json.load(open(sys.argv[1]))
assert r["audio"] and not r["problems"], r
assert r["luma"]["last"] <= 20, ("结尾应该淡出到黑", r["luma"])
assert any(s["sheets"] for s in r["scenes"]), r["scenes"]
PY
ls film/out/review/frames/t-*.png > /dev/null 2>&1 || fail "review 没有全分辨率帧"

python3 -I - film/audio/cues.json <<'PY' || fail "改 cues.json"
import json, sys
p = sys.argv[1]; d = json.load(open(p))
d.update(bpm=100, duration=30, cuts=[4.8, 12, 19.2, 26.4])
d["sfx"] = [e for e in d["sfx"] if e["t"] < 29] + [{"t": 26.4, "kind": "boom", "level": 1.2}]
json.dump(d, open(p, "w"), ensure_ascii=False)
PY
promo-video music film > log 2>&1 || fail "music（100 BPM、30 秒）"
ffprobe -v error -show_entries format=duration -of csv=p=0 film/assets/audio/music.wav > dur.txt 2>log || fail "ffprobe music.wav"
python3 -I -c 'import sys; d = float(open(sys.argv[1]).read()); assert abs(d - 30) < 0.05, d' dur.txt || fail "music.wav 应该是 30 秒：$(cat dur.txt)"
echo "promo-video 测试通过"
