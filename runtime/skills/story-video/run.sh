#!/bin/sh
# story-video：做有配音的故事动画（基于 flipbook）。镜像构建时装成 /usr/local/bin/story-video。
#   story-video new <目录> [--example three-little-pigs]   新建作品（模板或完整示例）
#   story-video voice <目录>                               lines.json → 配音 + timeline.json + narration.js
#   story-video voices                                     列出可用音色
#   story-video check|snapshot|render|audio <目录> [参数]  交给 flipbook；render 按容器的 CPU / 内存配额定并发页数
set -eu
SKILL=/opt/skills/story-video

usage() {
    sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'
}

# 容器的 CPU 配额（cgroup），os.availableParallelism() 看到的是宿主机核数
cpu_quota() {
    n=$(nproc 2>/dev/null || echo 1)
    if [ -r /sys/fs/cgroup/cpu.max ]; then
        read -r q p < /sys/fs/cgroup/cpu.max
        if [ "$q" != "max" ]; then n2=$(( (q + p - 1) / p )); [ "$n2" -lt "$n" ] && n=$n2; fi
    fi
    [ "$n" -lt 1 ] && n=1
    echo "$n"
}
# 容器的内存上限（MB），没有限制时用物理内存；STORY_VIDEO_MEM_MB 可以指定（test.sh 用它测内存不够时的降级）
mem_mb() {
    if [ -n "${STORY_VIDEO_MEM_MB:-}" ]; then echo "$STORY_VIDEO_MEM_MB"; return; fi
    if [ -r /sys/fs/cgroup/memory.max ] && [ "$(cat /sys/fs/cgroup/memory.max)" != "max" ]; then
        echo $(( $(cat /sys/fs/cgroup/memory.max) / 1048576 ))
    else
        awk '/MemTotal/ { print int($2 / 1024) }' /proc/meminfo
    fi
}
# 渲染时每页要多少内存（MB）：按 agent-sandbox 实测（1 核、1 页：1920x1080 峰值约 1520MB，1280x720 约 880MB）
# 拟合成 固定 400 + 每像素 0.00056，再留 100 的余量。flipbook 自己的估算（300 + 24 x 像素 x 4 字节）在这里偏小一倍多。
page_mb() { echo $(( $1 * $2 * 56 / 100000 + 100 )); }

plan_jobs() {
    cpu=$(( $(cpu_quota) - 1 )); [ "$cpu" -lt 1 ] && cpu=1
    mem=$(( ($(mem_mb) - 400) / $(page_mb "$1" "$2") )); [ "$mem" -lt 1 ] && mem=1
    j=$cpu; [ "$mem" -lt "$j" ] && j=$mem; [ "$j" -gt 6 ] && j=6
    echo "$j"
}

cmd=${1:-}
[ $# -gt 0 ] && shift
case "$cmd" in
    new)
        [ $# -ge 1 ] || { usage >&2; exit 2; }
        dir=$1; shift
        src=$SKILL/template
        if [ "${1:-}" = "--example" ]; then
            [ -n "${2:-}" ] && [ -d "$SKILL/examples/$2" ] || { echo "没有这个示例：${2:-}（有：$(ls "$SKILL/examples" | tr '\n' ' ')）" >&2; exit 2; }
            src=$SKILL/examples/$2
        fi
        if [ -e "$dir/index.html" ] || [ -e "$dir/lines.json" ]; then
            echo "$dir 里已经有作品（index.html 或 lines.json），换一个目录" >&2; exit 2
        fi
        mkdir -p "$dir/assets"
        cp "$src"/index.html "$src"/lines.json "$src"/story.json "$dir/"
        cp "$SKILL/template/storykit.js" "$dir/"
        echo "已建好 $dir：lines.json（台词）、story.json（故事）、index.html（画面）、storykit.js（绘图工具箱）"
        echo "下一步：改 lines.json 和 story.json，然后 story-video voice $dir"
        ;;
    voice)
        exec python3 -I "$SKILL/tools/voice.py" "$@"
        ;;
    voices)
        exec python3 -I /opt/skills/manim-skill/tools/tts-generate.py --list-voices
        ;;
    render)
        case " $* " in
            *" --jobs "*|*" --jobs="*) exec flipbook render "$@" ;;
        esac
        dir=""
        for a in "$@"; do case "$a" in -*) ;; *) [ -z "$dir" ] && dir=$a ;; esac; done
        w=1920; h=1080
        if [ -n "$dir" ] && [ -f "$dir/timeline.json" ]; then
            w=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1])).get("width", 1920))' "$dir/timeline.json")
            h=$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1])).get("height", 1080))' "$dir/timeline.json")
        fi
        size=""
        case " $* " in *" --size "*|*" --size="*) ;; *)
            # 内存放不下一页 1080p 时，按短边 720 渲染（1920x1080 → 1280x720，竖屏 1080x1920 → 720x1280）
            short=$w; [ "$h" -lt "$short" ] && short=$h
            if [ "$short" -gt 720 ] && [ $(( $(mem_mb) - 400 )) -lt "$(page_mb "$w" "$h")" ]; then
                w=$(( w * 720 / short / 2 * 2 )); h=$(( h * 720 / short / 2 * 2 )); size="${w}x${h}"
            fi ;;
        esac
        jobs=$(plan_jobs "$w" "$h")
        echo "story-video：按容器配额（CPU $(cpu_quota) 核，内存 $(mem_mb) MB）同时渲染 $jobs 页${size:+，内存不够 1080p，改成 $size}" >&2
        if [ -n "$size" ]; then exec flipbook render "$@" --size "$size" --jobs "$jobs"; fi
        exec flipbook render "$@" --jobs "$jobs"
        ;;
    check|snapshot|audio|doctor)
        exec flipbook "$cmd" "$@"
        ;;
    -h|--help|help|"")
        usage
        ;;
    *)
        echo "未知命令：$cmd" >&2; usage >&2; exit 2
        ;;
esac
