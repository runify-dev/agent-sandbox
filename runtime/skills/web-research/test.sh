#!/bin/sh
# web-research 技能的测试：构建镜像时用沙箱用户跑，不连外网。
# - websearch：起一个假的 SearXNG（本地 HTTP 服务返回固定 JSON），检查输出、--json、没结果、没配置
# - webfetch：用本地 HTTP 服务上的网页检查 crawl4ai + Chromium 能启动、执行页面脚本、去掉导航只留正文、存文件
set -eu
t=$(mktemp -d)
trap 'kill $(cat "$t/pid" 2>/dev/null) 2>/dev/null || true; rm -rf "$t"' EXIT
cd "$t"
fail() { echo "web-research 测试失败：$*" >&2; exit 1; }

mkdir site
cat >site/search.json <<'EOF'
{"query": "测试", "results": [
  {"title": "第一条 结果", "url": "https://example.com/a", "content": "这是  第一条的\n摘要", "engines": ["bing", "baidu"], "publishedDate": "2026-03-01T00:00:00"},
  {"title": "第二条", "url": "https://example.org/b", "content": "", "engine": "sogou"},
  {"title": "没有网址的会被跳过"}
], "unresponsive_engines": [["google", "timeout"]], "suggestions": []}
EOF
cat >site/article.html <<'EOF'
<!doctype html><html><head><meta charset="utf-8"><title>测试文章标题</title></head><body>
<nav><a href="/">首页</a> <a href="/news">新闻</a> <a href="/about">关于我们</a> 导航栏文字</nav>
<article>
<h1>测试文章标题</h1>
<p>第一段正文：沙箱里的 webfetch 用 crawl4ai 打开网页，把正文转成 Markdown，去掉导航栏、页脚和广告这些和正文无关的内容。</p>
<p>第二段正文：动态加载的页面也能读，因为页面里的脚本会在无界面 Chromium 里执行，等内容出现以后再提取，所以单页应用也没有问题。</p>
<p id="dyn"></p>
<p>第四段正文：长文章会截断打印，全文可以用 -o 参数存成文件，再按需要分段阅读，避免一次把很长的内容都放进上下文里。</p>
<a href="/news/2">下一篇文章</a>
</article>
<footer>版权所有 页脚文字 备案号 联系方式</footer>
<script>document.getElementById("dyn").textContent = "第三段正文：这一段由脚本动态插入，用来验证页面脚本确实执行了。";</script>
</body></html>
EOF

# 本地 HTTP 服务：/search 返回假 SearXNG 的 JSON（query 里有 empty 时返回空结果），其他路径是静态文件
cat >srv.py <<'EOF'
import http.server, json, sys, urllib.parse
root = sys.argv[1]
class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k): super().__init__(*a, directory=root, **k)
    def log_message(self, *a): pass
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/search":
            q = urllib.parse.parse_qs(u.query)
            assert q.get("format") == ["json"], q
            body = open(root + "/search.json", "rb").read()
            if "empty" in q["q"][0]:
                body = json.dumps({"results": [], "unresponsive_engines": [["bing", "timeout"]], "suggestions": ["别的词"]}).encode()
            if "site:gov.cn" in q["q"][0] and q.get("time_range") != ["month"]:
                self.send_error(400); return
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(body); return
        super().do_GET()
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
print(s.server_address[1], flush=True)
s.serve_forever()
EOF
python3 srv.py "$t/site" >port & echo $! >pid
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s port ] && break; sleep 0.3; done
port=$(cat port)
[ -n "$port" ] || fail "本地 HTTP 服务没起来"

# ---- websearch ----
export SEARXNG_URL="http://127.0.0.1:$port"
websearch "测试" >s.txt || fail "websearch 返回非 0"
grep -q "^1. 第一条 结果" s.txt || fail "websearch 输出没有第一条：$(cat s.txt)"
grep -q "https://example.org/b" s.txt || fail "websearch 输出没有第二条"
grep -q "这是 第一条的 摘要" s.txt || fail "摘要空白没有合并"
grep -q "bing, baidu, 2026-03-01" s.txt || fail "引擎和日期没有输出"
grep -q "google（timeout）" s.txt || fail "没有列出不响应的引擎"
grep -q "没有网址" s.txt && fail "没有网址的结果应该跳过"
websearch "测试" --site gov.cn --time month -n 1 --json >s.json || fail "websearch --json 返回非 0"
python3 -c 'import json,sys; d=json.load(open("s.json")); assert len(d["results"]) == 1 and d["results"][0]["engines"] == ["bing", "baidu"], d' \
  || fail "websearch --json 的结果不对"
rc=0; websearch "empty" 2>e.txt || rc=$?
[ "$rc" = 3 ] || fail "没结果时退出码应该是 3，实际 $rc"
grep -q "别的词" e.txt || fail "没结果时没有给出建议词"
rc=0; env -u SEARXNG_URL SANDBOX_TCP_FORWARDS= websearch "x" 2>e.txt || rc=$?
[ "$rc" = 1 ] && grep -q "没有配置搜索服务" e.txt || fail "没配置搜索服务时的提示不对：$(cat e.txt)"
# 从沙箱服务注入的转发提示里找 SearXNG（这里转发到一个没人监听的端口，应报连不上）
rc=0; env -u SEARXNG_URL SANDBOX_TCP_FORWARDS="sandbox-egress-proxy:5432->10.0.0.8:5432,127.0.0.1:9->searxng:8080" \
  websearch "x" 2>e.txt || rc=$?
[ "$rc" = 1 ] && grep -q "连不上搜索服务 http://127.0.0.1:9" e.txt || fail "没有从 SANDBOX_TCP_FORWARDS 找到 SearXNG：$(cat e.txt)"

# ---- webfetch ----
url="http://127.0.0.1:$port/article.html"
webfetch "$url" >f.txt 2>f.err || fail "webfetch 返回非 0：$(cat f.txt f.err)"
grep -q "^# 测试文章标题" f.txt || fail "webfetch 没取到标题：$(cat f.txt)"
grep -q "第一段正文" f.txt || fail "webfetch 没取到正文"
grep -q "第三段正文" f.txt || fail "webfetch 没执行页面脚本（动态插入的段落缺失）"
grep -q "导航栏文字" f.txt && fail "webfetch 没去掉导航栏"
grep -q "备案号" f.txt && fail "webfetch 没去掉页脚"
webfetch "$url" -o out/a.md --max-chars 20 >f2.txt || fail "webfetch -o 返回非 0"
grep -q "第四段正文" out/a.md || fail "-o 存的不是全文"
grep -q "只显示了前 20 字符" f2.txt || fail "--max-chars 没有截断提示"
webfetch "$url" --links --json >f.json || fail "webfetch --json 返回非 0"
python3 -c 'import json; d=json.load(open("f.json"))[0]; assert d["ok"] and any(l["href"].endswith("/news/2") for l in d["links"]), d' \
  || fail "webfetch --links 没有列出链接"
rc=0; webfetch "$url" "http://127.0.0.1:$port/missing.html" >f3.txt 2>&1 || rc=$?
[ "$rc" = 2 ] && grep -q "HTTP 404" f3.txt || fail "一个成功一个 404 时退出码应为 2：$rc $(cat f3.txt)"

echo "web-research ok"
