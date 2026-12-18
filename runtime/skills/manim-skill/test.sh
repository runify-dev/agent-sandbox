#!/bin/sh
# manim-skill 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 按 SKILL.md 的流程走一遍：离线配音 → 公式里的中文 → 写脚本（中文 Text + LaTeX 公式 + 逐项变形 + 坐标轴数字）→ 字幕检查
# → 渲染 → 拼接 → 出框检查 → 合并字幕 → 合入配音和字幕轨 / 烧进画面
set -eu
T=/opt/skills/manim-skill/tools
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "manim-skill 测试失败：$1" >&2; tail -30 "$t/log" >&2 2>/dev/null || true; exit 1; }

cat > narration.txt <<'TXT'
subtitles:
- 用定义一步步化简。
- 切线斜率等于 2x。
TXT
python3 "$T/tts-generate.py" --narration narration.txt > log 2>&1 || fail "tts-generate.py 配音"
python3 - <<'PY' || fail "timestamps.json 不对：$(cat timestamps.json)"
import json
d = json.load(open("timestamps.json"))
assert [e["text"] for e in d["subtitles"]] == ["用定义一步步化简。", "切线斜率等于 2x。"]
assert all(1.0 < e["duration_s"] < 5 for e in d["subtitles"]), d
PY
python3 "$T/tts-generate.py" --narration narration.txt > log 2>&1 && grep -q "2 cached, 0 generated" log || fail "配音缓存没有生效"
python3 "$T/tts-generate.py" --list-voices | grep -q "zm_010" || fail "--list-voices"

cat > script.py <<'PY'
from manim import *

config.pixel_width = 426
config.pixel_height = 240
config.frame_rate = 8
ZH = "WenQuanYi Micro Hei"


class Scene1_Derive(Scene):
    def construct(self):
        title = Text("求导", font=ZH, font_size=40).to_edge(UP)
        a = MathTex(r"f'(x)", "=", r"\lim_{h \to 0}", r"\frac{(x+h)^2 - x^2}{h}")
        b = MathTex(r"f'(x)", "=", r"2x")
        self.add_subcaption("用定义一步步化简。", duration=2)
        self.play(FadeIn(title), Write(a), run_time=1)
        self.play(TransformMatchingTex(a, b), run_time=1)


class Scene2_Graph(Scene):
    def construct(self):
        axes = Axes(x_range=[0, 3, 1], y_range=[0, 9, 3], x_length=5, y_length=3,
                    axis_config={"include_numbers": True})
        curve = axes.plot(lambda x: x ** 2, color=BLUE)
        n = DecimalNumber(1.5, num_decimal_places=2).to_corner(UR)
        # 第二个场景的公式里也有中文：manim 每个场景都会还原一次 config，插件的 xelatex 模板要还在
        k = MathTex(r"斜率 = 2x", font_size=36).to_corner(UL)
        self.add_subcaption("切线斜率等于 2x。", duration=2)
        self.play(Create(axes), Create(curve), FadeIn(n), FadeIn(k), run_time=2)
PY

# 公式里的中文和 Unicode 符号（manim_zh_tex 插件：xelatex + xeCJK）：数字形个数防止汉字被静默丢掉，
# 比位置防止 dvisvgm 把汉字挪离基线（字体副本没去掉竖排度量表时会这样）
python3 - > log 2>&1 <<'PY' || fail "公式里的中文（manim_zh_tex 插件）"
from manim import *

def glyphs(m):
    return m.family_members_with_points()

a = MathTex(r"速度 = \frac{路程}{时间}")
assert len(glyphs(a)) == 8, ("速度 = 路程/时间 应有 8 个字形", len(glyphs(a)))
b = MathTex(r"x=1，y=2")
assert len(glyphs(b)) == 7, ("x=1，y=2 应有 7 个字形", len(glyphs(b)))
MathTex(r"x ≠ y,\ a − b,\ 2 × 3 ÷ 6,\ x ≤ 5,\ 90°")
c = MathTex("速度", "=", r"\frac{s}{t}")
assert len(c) == 3 and len(glyphs(c[0])) == 2, "MathTex 分段"
er, yi, h = glyphs(Tex("二一H"))
height = max(er.get_top()[1], h.get_top()[1]) - min(er.get_bottom()[1], h.get_bottom()[1])
assert abs(er.get_bottom()[1] - h.get_bottom()[1]) < 0.05 * height, "汉字没有落在基线上"
assert abs(yi.get_center()[1] - er.get_center()[1]) < 0.15 * height, "汉字上下错位"
PY

python3 "$T/lint-subtitles.py" script.py > log 2>&1 || fail "lint-subtitles.py"
manim script.py Scene1_Derive Scene2_Graph > log 2>&1 || fail "manim 渲染（中文 Text、MathTex、TransformMatchingTex、坐标轴数字、第二个场景公式里的中文）"
d=media/videos/script/240p8
printf "file '%s'\nfile '%s'\n" "$d/Scene1_Derive.mp4" "$d/Scene2_Graph.mp4" > concat.txt
ffmpeg -loglevel error -y -f concat -safe 0 -i concat.txt -c copy -movflags +faststart video_silent.mp4 > log 2>&1 || fail "ffmpeg 拼接"

python3 "$T/check-frames.py" concat.txt > log 2>&1 || fail "check-frames.py 把正常画面（坐标轴、角落数字）报成了出框"
cat > clipped.py <<'PY'
from manim import *

config.pixel_width = 426
config.pixel_height = 240
config.frame_rate = 8


class Clipped(Scene):
    def construct(self):
        self.camera.background_color = WHITE
        self.add(Text("答案", font="WenQuanYi Micro Hei", color=DARK_BLUE).move_to(RIGHT * 7))
        self.wait(1)
PY
manim clipped.py Clipped > log 2>&1 || fail "manim 渲染出框场景"
python3 "$T/check-frames.py" media/videos/clipped/240p8/Clipped.mp4 > log 2>&1 && fail "check-frames.py 没发现出框"
grep -q "FAIL  Clipped  0.0–0.5s  右边缘内容出框" log || fail "check-frames.py 输出不对：$(cat log)"

python3 "$T/merge-subtitles.py" concat.txt -o video.srt > log 2>&1 || fail "merge-subtitles.py"
grep -q "切线斜率等于 2x" video.srt || fail "合并后的字幕缺少第二个场景"
grep -q "00:00:02,000 --> 00:00:04,000" video.srt || fail "第二个场景的字幕没有按场景时长后移：$(cat video.srt)"

# 音画同步：两个场景各 2 秒、各一句字幕。配音时间对得上时通过；第一句配音长 0.6 秒时，第二句要报错位
cat > ts-ok.json <<'JSON'
{"total_duration_s": 4.0, "subtitles": [
 {"index": 0, "text": "用定义一步步化简。", "start_s": 0.0, "end_s": 2.0, "duration_s": 2.0},
 {"index": 1, "text": "切线斜率等于 2x。", "start_s": 2.0, "end_s": 4.0, "duration_s": 2.0}]}
JSON
python3 "$T/check-sync.py" concat.txt --timestamps ts-ok.json > log 2>&1 || fail "check-sync.py 把同步的视频报成了错位"
sed 's/"start_s": 2.0, "end_s": 4.0/"start_s": 2.6, "end_s": 4.6/; s/"total_duration_s": 4.0/"total_duration_s": 4.6/' ts-ok.json > ts-bad.json
python3 "$T/check-sync.py" concat.txt --timestamps ts-bad.json > log 2>&1 && fail "check-sync.py 没发现错位"
grep -q "FAIL  Scene2_Graph  第 1 句.*画面比配音早 0.60s" log || fail "check-sync.py 输出不对：$(cat log)"

# 拼图：每句旁白一格，打印句号到时间的对照表；按句号、按时间取单独一格；句号不存在时报错
python3 "$T/contact-sheet.py" concat.txt > log 2>&1 || fail "contact-sheet.py"
grep -q "#1   2.0–4.0s" log && grep -q "sheets/sheet-1.png  .*  #0 #1$" log || fail "contact-sheet.py 输出不对：$(cat log)"
python3 - <<'PY' || fail "contact-sheet.py 的图尺寸不对"
from PIL import Image
w, h = Image.open("sheets/sheet-1.png").size
assert w == 2 * 426 + 4 and h > 240, (w, h)
PY
python3 "$T/contact-sheet.py" concat.txt --times 3 -o one > log 2>&1 && grep -q "3.0s$" log || fail "contact-sheet.py --times：$(cat log)"
python3 "$T/contact-sheet.py" concat.txt --lines 5 > log 2>&1 && fail "contact-sheet.py 没报出不存在的句号"

# 字幕检查：wait(0) 在 manim 0.22 会报错，要提前拦下；没字幕的场景只提示，不算失败；坐标取整、格式化不能让模拟崩掉
cat > lint.py <<'PY'
from manim import *


class Zero(Scene):
    def construct(self):
        self.add_subcaption("一", duration=1.5)
        self.play(FadeIn(Square()), run_time=1.5)
        self.wait(max(0, 1.5 - 1.5))
PY
python3 "$T/lint-subtitles.py" lint.py > log 2>&1 && fail "lint-subtitles.py 没拦下 wait(0)"
grep -q "wait(0) raises ValueError" log || fail "lint-subtitles.py wait(0) 的提示不对：$(cat log)"
cat > lint.py <<'PY'
from manim import *

config.frame_rate = 15  # wait_until lands up to half a frame (0.033 s here) past a segment's end


def wait_until(scene, t):
    rest = t - scene.time
    if rest > 0.5 / config.frame_rate:
        scene.wait(rest + 0.5 / config.frame_rate)


class Title(Scene):
    def construct(self):
        self.play(FadeIn(Text("标题")), run_time=1)


class Body(Scene):
    def construct(self):
        axes = Axes()
        label = Text(f"x = {axes.c2p(1, 2)[0]:.1f}, n = {int(axes.get_x())}, {round(float(axes.width), 1)}")
        end = 0.0
        self.add_subcaption("一", duration=2.0)
        end += 2.0
        self.play(Write(label), run_time=1.2)
        wait_until(self, end)
PY
python3 "$T/lint-subtitles.py" lint.py > log 2>&1 || fail "lint-subtitles.py 把正常脚本（无字幕片头、坐标取整、wait_until）判成不通过：$(cat log)"

ffmpeg -loglevel error -y -i video_silent.mp4 -i voiceover.mp3 -i video.srt \
    -map 0:v:0 -map 1:a:0 -map 2:s:0 -c:v copy -c:a aac -c:s mov_text -metadata:s:s:0 language=chi \
    -movflags +faststart video.mp4 > log 2>&1 || fail "合入配音和字幕轨"
[ "$(ffprobe -v error -show_entries stream=codec_type -of csv=p=0 video.mp4 | sort | tr '\n' ' ')" = "audio subtitle video " ] \
    || fail "video.mp4 应该有视频、配音、字幕各一条轨"
ffmpeg -loglevel error -y -i video_silent.mp4 -i voiceover.mp3 -map 0:v:0 -map 1:a:0 \
    -vf "subtitles=video.srt:force_style='FontName=WenQuanYi Micro Hei,FontSize=18,Outline=1'" \
    -c:v libx264 -crf 23 -c:a aac burned.mp4 > log 2>&1 || fail "把字幕烧进画面"

echo "manim-skill ok"
