#!/bin/sh
# agent-sandbox 加的（不是上游文件）：生成 → 校验 → 转 PDF → 转图片，一条命令做完，哪一步失败就停在哪一步。
#
#   sh /opt/skills/pptx/scripts/build.sh gen.js output/deck.pptx
#   sh /opt/skills/pptx/scripts/build.sh output/deck.pptx                    已经生成好了，只校验和渲染
#   sh /opt/skills/pptx/scripts/build.sh gen.js output/deck.pptx --original template.pptx
#   sh /opt/skills/pptx/scripts/build.sh gen.js output/deck.pptx --no-render  只生成和校验
#
# 渲染出的图片放在 preview/<文件名>/slide-N.jpg（不放进 output/，免得和交付文件一起上传），
# 每次先清掉旧图；最后打印每张图的绝对路径，直接拿去看。分辨率默认 150 dpi，用环境变量 DPI 改。
set -eu
s=$(cd "$(dirname "$0")" && pwd)

gen= deck= orig= render=1
while [ $# -gt 0 ]; do
	case "$1" in
		--original) orig=$2; shift 2 ;;
		--no-render) render=0; shift ;;
		*.js|*.cjs) gen=$1; shift ;;
		*.pptx) deck=$1; shift ;;
		*) echo "build.sh：不认识的参数 $1。用法：build.sh [gen.js] deck.pptx [--original 模板.pptx] [--no-render]" >&2; exit 2 ;;
	esac
done
[ -n "$deck" ] || { echo "build.sh：要给出 .pptx 文件路径" >&2; exit 2; }

if [ -n "$gen" ]; then
	echo "== 生成：node $gen"
	stamp=$(mktemp)
	trap 'rm -f "$stamp"' EXIT
	node "$gen" || { echo "build.sh：$gen 运行失败（见上面的报错），没有往下做" >&2; exit 1; }
	if [ ! -f "$deck" ] || [ ! "$deck" -nt "$stamp" ]; then
		echo "build.sh：$gen 跑完了，但没有写出新的 $deck。检查 writeFile 的 fileName 和这里给的路径是否一致" >&2
		exit 1
	fi
fi
[ -f "$deck" ] || { echo "build.sh：找不到 $deck" >&2; exit 1; }

echo "== 校验：validate.py"
if [ -n "$orig" ]; then
	python3 "$s/office/validate.py" "$deck" --original "$orig" || { echo "build.sh：validate.py 没通过，按上面的提示改生成脚本再重跑" >&2; exit 1; }
else
	python3 "$s/office/validate.py" "$deck" || { echo "build.sh：validate.py 没通过，按上面的提示改生成脚本再重跑" >&2; exit 1; }
fi

[ "$render" = 1 ] || exit 0

name=$(basename "$deck" .pptx)
out="${PREVIEW_DIR:-preview}/$name"
mkdir -p "$out"
rm -f "$out"/slide-*.jpg "$out/$name.pdf"
echo "== 渲染：PDF → JPG（${DPI:-150} dpi）"
python3 "$s/office/soffice.py" --headless --convert-to pdf --outdir "$out" "$deck" >/dev/null 2>"$out/soffice.log" \
	|| { cat "$out/soffice.log" >&2; echo "build.sh：转 PDF 失败" >&2; exit 1; }
[ -s "$out/$name.pdf" ] || { cat "$out/soffice.log" >&2; echo "build.sh：没有生成 $out/$name.pdf" >&2; exit 1; }
pdftoppm -jpeg -r "${DPI:-150}" "$out/$name.pdf" "$out/slide"
out_abs=$(cd "$out" && pwd)
ls -1 "$out_abs"/slide-*.jpg
