#!/bin/sh
# promo-video：做科技感产品宣传片 / 发布会动效视频（基于 HyperFrames）。镜像构建时装成 /usr/local/bin/promo-video。
#   promo-video new <目录>                         从模板新建作品（虚构品牌 Nova 的 40 秒发布片，三段功能 + 片尾字标）
#   promo-video music <目录>                       按 audio/cues.json 合成配乐和音效（assets/audio/music.wav、sfx.wav）
#   promo-video check <目录>                       检查：语法、运行、版式（重叠 / 出框）、动效、对比度、音频
#   promo-video snapshot <目录> --at 1,5.5,12      截这几秒的画面到 <目录>/out/snapshot/（附联系表 contact-sheet.jpg）
#   promo-video render <目录> [--start 秒 --end 秒] [--draft] [--bg-scale 0.5]   渲染成 <目录>/out/video.mp4
#   promo-video review <目录>                      审片素材：每场的联系表、闪烁嫌疑、响度、结尾黑场，写到 <目录>/out/review/
set -eu
SKILL=/opt/skills/promo-video
APP=/opt/hyperframes/app
HF=$APP/node_modules/.bin/hyperframes

usage() {
    sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
}

# 容器的 CPU 配额（cgroup）：nproc 和 Node 看到的是宿主机核数
cpu_quota() {
    n=$(nproc 2>/dev/null || echo 1)
    if [ -r /sys/fs/cgroup/cpu.max ]; then
        read -r q p < /sys/fs/cgroup/cpu.max
        if [ "$q" != "max" ]; then n2=$(( (q + p - 1) / p )); [ "$n2" -lt "$n" ] && n=$n2; fi
    fi
    [ "$n" -lt 1 ] && n=1
    echo "$n"
}
# 背景着色器的渲染分辨率（相对 1920x1080）：沙箱没有 GPU，WebGL 走 SwiftShader 软件渲染，计算量和像素数成正比。
# 实测（模板，每秒成片的渲染耗时）：1 核 全分辨率 72 秒、0.75 倍 41 秒、0.5 倍 19 秒；4 核 全分辨率约 10 秒。
# 多开渲染进程没有用（SwiftShader 自己已经用满所有核），所以固定 1 个进程，按核数选分辨率。
bg_scale() {
    c=$(cpu_quota)
    if [ "$c" -ge 4 ]; then echo 1; elif [ "$c" -ge 2 ]; then echo 0.75; else echo 0.5; fi
}
# 预计耗时（分钟，粗估）= 成片秒数 × 每秒耗时 ÷ 等效核数（4 核实测约是 1 核的 7 倍快：1 核时还要和编码抢 CPU）
est_min() { # 秒数 分辨率
    c=$(cpu_quota)
    awk -v d="$1" -v s="$2" -v c="$c" 'BEGIN { k = (s >= 1 ? 72 : (s >= 0.75 ? 41 : 19)); e = (c >= 4 ? 7 : (c >= 2 ? 2 : 1)); printf "%.0f", d * k / e / 60 + 0.5 }'
}

# HyperFrames 的环境：关掉遥测、更新检查、自动安装和技能同步（沙箱断网或只走白名单代理），用镜像里 Playwright 的 Chromium headless shell
hf_env() {
    export DO_NOT_TRACK=1 HYPERFRAMES_NO_TELEMETRY=1 HYPERFRAMES_NO_UPDATE_CHECK=1 HYPERFRAMES_NO_AUTO_INSTALL=1 HYPERFRAMES_SKIP_SKILLS=1
    if [ -z "${HYPERFRAMES_BROWSER_PATH:-}" ]; then
        for b in "${PLAYWRIGHT_BROWSERS_PATH:-/opt/ms-playwright}"/chromium_headless_shell-*/chrome-*/chrome-headless-shell; do
            [ -x "$b" ] && HYPERFRAMES_BROWSER_PATH=$b
        done
    fi
    [ -n "${HYPERFRAMES_BROWSER_PATH:-}" ] || { echo "找不到 Chromium headless shell（/opt/ms-playwright），把这个告诉用户：镜像缺浏览器" >&2; exit 78; }
    export HYPERFRAMES_BROWSER_PATH PRODUCER_HEADLESS_SHELL_PATH="$HYPERFRAMES_BROWSER_PATH"
}

need_dir() {
    [ $# -ge 1 ] || { usage >&2; exit 2; }
    [ -f "$1/index.html" ] || { echo "$1 不是作品目录（没有 index.html），先 promo-video new $1" >&2; exit 2; }
}

cmd=${1:-}
[ $# -gt 0 ] && shift
case "$cmd" in
    new)
        [ $# -ge 1 ] || { usage >&2; exit 2; }
        dir=$1
        if [ -e "$dir/index.html" ]; then echo "$dir 里已经有作品（index.html），换一个目录" >&2; exit 2; fi
        mkdir -p "$dir"
        cp -R "$SKILL/template/." "$dir/"
        mkdir -p "$dir/assets/js" "$dir/assets/fonts" "$dir/assets/audio"
        cp "$APP/node_modules/gsap/dist/gsap.min.js" "$dir/assets/js/"
        for f in Outfit-Regular.ttf Outfit-Bold.ttf Outfit-OFL.txt; do cp /opt/skills/canvas-design/canvas-fonts/$f "$dir/assets/fonts/"; done
        chmod -R u+w "$dir"
        python3 -I "$SKILL/tools/music.py" "$dir"
        echo "已建好 $dir：index.html（全片配置和场景表）、compositions/（五个场景）、assets/js/bg.js（背景着色器）、audio/cues.json（配乐和音效）"
        echo "下一步：按 SKILL.md 改文案、换 Logo，然后 promo-video check $dir"
        ;;
    music)
        need_dir "$@"
        exec python3 -I "$SKILL/tools/music.py" "$1"
        ;;
    check)
        need_dir "$@"; hf_env
        cd "$1"; shift
        exec "$HF" check "$@"
        ;;
    snapshot)
        need_dir "$@"; hf_env
        dir=$1; shift
        rm -rf "$dir/out/snapshot"; mkdir -p "$dir/out"
        cd "$dir"
        exec "$HF" snapshot "$@" --no-end -o out/snapshot
        ;;
    render)
        need_dir "$@"; hf_env
        dir=$1; shift
        draft=""; scale=""; args=""; start=0; end=""
        while [ $# -gt 0 ]; do
            case "$1" in
                --draft) draft=1 ;;
                --bg-scale) scale=$2; shift ;;
                --bg-scale=*) scale=${1#*=} ;;
                --start) start=$2; args="$args $1 $2"; shift ;;
                --end) end=$2; args="$args $1 $2"; shift ;;
                *) args="$args $1" ;;
            esac
            shift
        done
        [ -n "$scale" ] || { if [ -n "$draft" ]; then scale=0.5; else scale=$(bg_scale); fi; }
        case "$scale" in 0.25|0.5|0.75|1|1.0) ;; *) echo "--bg-scale 只能是 0.25、0.5、0.75、1" >&2; exit 2 ;; esac
        full=$(sed -n 's/.*data-composition-id="main"[^>]*data-duration="\([0-9.]*\)".*/\1/p' "$dir/index.html" | head -1)
        len=$(awk -v s="$start" -v e="${end:-${full:-40}}" 'BEGIN { print e - s }')
        # 渲染时的设置写到 assets/js/render-env.js（index.html 在 bg.js 之前加载它），渲染完恢复成全分辨率，snapshot 看到的总是全分辨率
        env_js="$(cd "$dir" && pwd)/assets/js/render-env.js"
        printf '// promo-video render 渲染时写入，渲染完恢复。不要手改\nwindow.PROMO_RENDER = { bgScale: %s };\n' "$scale" > "$env_js"
        trap 'printf "// promo-video render 渲染时写入，渲染完恢复。不要手改\nwindow.PROMO_RENDER = { bgScale: 1 };\n" > "$env_js"' EXIT
        mkdir -p "$dir/out"
        f=30; [ -n "$draft" ] && f=15
        echo "promo-video：CPU $(cpu_quota) 核，背景按 ${scale} 倍分辨率渲染${draft:+（草稿：15 fps、低码率）}，${len} 秒成片预计约 $(est_min "$len" "$scale") 分钟" >&2
        [ "$scale" != 1 ] && [ -z "$draft" ] && echo "promo-video：背景不是全分辨率（核数少），光晕和星点会略软；要全分辨率加 --bg-scale 1（更慢）" >&2
        cd "$dir"
        q=""; [ -n "$draft" ] && q="--quality draft --fps 15"
        # shellcheck disable=SC2086
        "$HF" render -o out/video.mp4 --workers 1 $q $args
        ;;
    review)
        need_dir "$@"
        exec python3 -I "$SKILL/tools/review.py" "$1"
        ;;
    -h|--help|help|"")
        usage
        ;;
    *)
        echo "未知命令：$cmd" >&2; usage >&2; exit 2
        ;;
esac
