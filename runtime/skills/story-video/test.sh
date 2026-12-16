#!/bin/sh
# story-video 技能的测试：构建镜像时用沙箱用户运行，失败则构建失败。
# 1. 模板作品（3 场，1920x1080，帧率降到 8 省时间）：配音 → 配音缓存 → check → render（内存按 1GB 算，应自动降到 1280x720、1 页）
#    → 用 ffprobe 核对成片的尺寸、时长、音轨
# 2. 示例《三只小猪》：配音 → check（保证示例一直能用）
set -eu
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "story-video 测试失败：$1" >&2; tail -30 "$t/log" >&2 2>/dev/null || true; exit 1; }
failures() { python3 -I -c 'import json, sys; d = json.load(open(sys.argv[1])); [print(f["code"], f["message"][:300]) for f in d.get("failures", [])]; print(d.get("error", ""), d.get("message", ""))' "$1" >> log 2>&1 || true; }

story-video new bunny > log 2>&1 || fail "new"
story-video new bunny > log 2>&1 && fail "new 应该拒绝覆盖已有作品"
python3 -I - bunny/lines.json <<'PY' || fail "改 lines.json"
import json, sys
p = sys.argv[1]; d = json.load(open(p)); d.update(fps=8); json.dump(d, open(p, "w"), ensure_ascii=False)
PY
story-video voice bunny > log 2>&1 || fail "voice"
for f in assets/narration.wav assets/SOURCES.json timeline.json narration.js narration.srt; do [ -s "bunny/$f" ] || fail "voice 没有生成 $f"; done
python3 -I - bunny <<'PY' || fail "voice 的输出不对"
import json, sys
root = sys.argv[1]
tl = json.load(open(f"{root}/timeline.json")); story = json.load(open(f"{root}/story.json"))
assert [s["id"] for s in tl["scenes"]] == ["plant", "wait", "grow"], tl["scenes"]
assert (tl["width"], tl["height"], tl["fps"]) == (1920, 1080, 8), tl
text = [q["text"] for q in tl["cues"] if q["kind"] == "text"]
assert len(text) == 4 and text[2] == "它是不是口渴了？", text
assert [q["id"] for q in tl["cues"] if q["kind"] == "sfx"] == ["pop"]
assert sum(len(b.get("text", [])) for b in story["beats"]) == 4, story["beats"]
js = open(f"{root}/narration.js").read()
assert "export const LINES" in js and "export const CUES" in js and '"pop"' in js
PY
story-video voice bunny > log 2>&1 && grep -q "4 句用缓存，0 句新合成" log || fail "配音缓存没有生效"

story-video check bunny > check.json 2>log || { failures check.json; fail "check"; }
STORY_VIDEO_MEM_MB=1024 story-video render bunny > render.json 2>log || { failures render.json; fail "render"; }
grep -q "同时渲染 1 页，内存不够 1080p，改成 1280x720" log || fail "内存 1GB 时 render 应该改成 1280x720、1 页"
[ -s bunny/out/video.mp4 ] || fail "没有 out/video.mp4"
ffprobe -v error -show_entries stream=codec_type,width,height:format=duration -of json bunny/out/video.mp4 > probe.json 2>log || fail "ffprobe"
python3 -I - probe.json bunny/timeline.json <<'PY' || fail "成片不对：$(cat probe.json)"
import json, sys
p = json.load(open(sys.argv[1])); tl = json.load(open(sys.argv[2]))
v = [s for s in p["streams"] if s["codec_type"] == "video"][0]
assert (v["width"], v["height"]) == (1280, 720), v
assert any(s["codec_type"] == "audio" for s in p["streams"]), "没有音轨"
want = sum(s["bars"] for s in tl["scenes"]) * 0.25
assert abs(float(p["format"]["duration"]) - want) < 0.2, (p["format"], want)
PY

story-video new pigs --example three-little-pigs > log 2>&1 || fail "new --example"
story-video voice pigs > log 2>&1 || fail "示例三只小猪配音"
story-video check pigs > check.json 2>log || { failures check.json; fail "示例三只小猪 check"; }
echo "story-video 测试通过"
