#!/usr/bin/env bash
# 沙箱冒烟测试：服务启动后在 sandbox 目录执行 ./smoke_test.sh .（读取 .env 里的 key）
set -u
cd "$1" || exit 1
KEY=$(grep '^SANDBOX_API_KEY=' .env | cut -d= -f2)
B=http://127.0.0.1:8090
H="X-API-Key: $KEY"
pass=0; fail=0
check() { # name expected actual
  if [[ "$3" == *"$2"* ]]; then echo "PASS  $1"; pass=$((pass+1)); else echo "FAIL  $1"; echo "      expected: $2"; echo "      got: ${3:0:400}"; fail=$((fail+1)); fi
}
ex() { curl -s "$B/v1/exec" -H "$H" -H 'Content-Type: application/json' -d "$1"; }
# 统一响应 {"code":...,"message":...,"data":...}，HTTP 状态码永远是 200；code 取 body 里的错误码
code() { curl -s "$@" | sed -n 's/^{"code":\([0-9]*\).*/\1/p'; }
# 取 exec 返回的 data.stdout（只用于单行、不含引号的输出）
stdout() { sed -n 's/.*"stdout":"\([^"]*\)".*/\1/p'; }
http() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

check "healthz" '{"code":0,"message":"ok","data":{"status":"ok"}}' "$(curl -s $B/healthz)"
check "no key -> 10001" "10001" "$(code $B/v1/exec -d '{}')"
check "errors are HTTP 200" "200" "$(http $B/v1/exec -d '{}')"
check "egress policy needs key" "10001" "$(code $B/v1/egress)"
check "unknown route -> 10006" "10006" "$(code $B/v1/nope -H "$H")"
check "wrong key -> 10001" "10001" "$(code $B/v1/exec -H 'X-API-Key: wrongwrongwrongwrong' -d '{}')"
check "bad scope -> 10004" "10004" "$(code $B/v1/exec -H "$H" -d '{"scope":"../etc","language":"python","code":"print(1)"}')"
check "bad language -> 20001" "20001" "$(code $B/v1/exec -H "$H" -d '{"scope":"a","language":"ruby","code":"x"}')"

r=$(ex '{"scope":"a","language":"python","code":"import os,getpass,sys\nprint(os.getcwd(), os.getuid(), sys.version.split()[0])\nopen(\"hello.txt\",\"w\").write(\"hi from python\")"}')
check "python exec + cwd/uid" '/opt/workspace 1000 3.13' "$r"
check "python exit 0" '"exit_code":0' "$r"
c1=$(ex '{"scope":"a","language":"bash","code":"cat /etc/hostname"}')
c2=$(ex '{"scope":"a","language":"bash","code":"cat /etc/hostname"}')
check "container reused for same user" 'SAME' "$(h1=$(stdout <<<"$c1"); [ -n "$h1" ] && [ "$h1" = "$(stdout <<<"$c2")" ] && echo SAME)"
check "node exec" 'v22' "$(ex '{"scope":"a","language":"node","code":"console.log(process.version)"}')"
check "bash sees python file" 'hi from python' "$(ex '{"scope":"a","language":"bash","code":"cat hello.txt"}')"
check "ffmpeg present" 'ffmpeg version' "$(ex '{"scope":"a","language":"bash","code":"ffmpeg -version | head -1"}')"
check "cli tools present" 'git curl wget zip unzip jq' "$(ex '{"scope":"a","language":"bash","code":"for c in git curl wget zip unzip jq; do command -v $c >/dev/null && printf \"%s \" $c; done"}')"
check "git init + commit" 'GITOK' "$(ex '{"scope":"a","language":"bash","code":"rm -rf g && mkdir g && cd g && git init -q && git commit -q --allow-empty -m x && echo GIT\"OK\""}')"
check "zip roundtrip + jq" 'ZIPOK 2' "$(ex '{"scope":"a","language":"bash","code":"echo zz > z.txt && zip -q z.zip z.txt && rm z.txt && unzip -q z.zip && cat z.txt | grep -q zz && echo ZIP\"OK\" $(echo [1,2] | jq length)"}')"
check "db clients present" 'sqlite3 psql mysql redis-cli' "$(ex '{"scope":"a","language":"bash","code":"for c in sqlite3 psql mysql redis-cli; do command -v $c >/dev/null && printf \"%s \" $c; done"}')"
check "db python libs import" 'DBOK' "$(ex '{"scope":"a","language":"python","code":"import sqlalchemy, psycopg, pymysql, oracledb, pymssql, redis, pymongo, duckdb, clickhouse_connect\nprint(\"DB\" + \"OK\")"}')"
check "sqlalchemy + sqlite + duckdb" '42 42' "$(ex '{"scope":"a","language":"python","code":"import sqlalchemy as sa, duckdb\ne = sa.create_engine(\"sqlite:///t.db\")\nwith e.begin() as c:\n    c.execute(sa.text(\"create table if not exists t(v int)\")); c.execute(sa.text(\"delete from t\")); c.execute(sa.text(\"insert into t values (42)\"))\nprint(e.connect().execute(sa.text(\"select v from t\")).scalar(), duckdb.connect().execute(\"select 42\").fetchone()[0])"}')"
check "stderr + exit code" '"exit_code":3' "$(ex '{"scope":"a","language":"bash","code":"echo oops >&2; exit 3"}')"
check "env passthrough" 'BAR' "$(ex '{"scope":"a","language":"bash","code":"echo $FOO","env":{"FOO":"BAR"}}')"

# scope env：系统每次 exec 自动注入，exec 的 env 覆盖同名变量，删除后下一次 exec 生效
check "scope env put" '"value":"from-scope"' "$(curl -s -X PUT $B/v1/scopes/envs/env/GREETING -H "$H" -d '{"value":"from-scope"}')"
check "scope env injected" 'from-scope' "$(ex '{"scope":"envs","language":"bash","code":"echo $GREETING"}')"
check "exec env overrides scope env" 'from-exec' "$(ex '{"scope":"envs","language":"bash","code":"echo $GREETING","env":{"GREETING":"from-exec"}}')"
check "scope env reserved name -> 40002" "40002" "$(code -X PUT $B/v1/scopes/envs/env/PATH -H "$H" -d '{"value":"x"}')"
check "exec env reserved name -> 40002" "40002" "$(code $B/v1/exec -H "$H" -d '{"scope":"envs","language":"bash","code":"echo","env":{"HTTP_PROXY":"x"}}')"
check "scope env delete" 'deleted' "$(curl -s -X DELETE $B/v1/scopes/envs/env/GREETING -H "$H")"
check "deleted scope env gone" 'EMPTY' "$(ex '{"scope":"envs","language":"bash","code":"[ -z \"$GREETING\" ] && echo EMPTY"}')"
# secret：加密保存、注入真实值，输出和 read_file 里替换成 ***（需要 .env 里配置 SANDBOX_SECRET_KEY）
if grep -q '^SANDBOX_SECRET_KEY=.' .env; then
  tok=tok-smoke-0123456789
  check "secret put returns hint only" '"value_hint"' "$(curl -s -X PUT $B/v1/scopes/envs/env/MY_TOKEN -H "$H" -d '{"value":"'$tok'","secret":true}')"
  check "secret list hides value" 'NOLEAK' "$(r=$(curl -s $B/v1/scopes/envs/env -H "$H"); [[ "$r" == *MY_TOKEN* && "$r" != *$tok* ]] && echo NOLEAK)"
  r=$(ex '{"scope":"envs","language":"bash","code":"echo key=$MY_TOKEN len=${#MY_TOKEN}; echo \"tok=$MY_TOKEN\" > leak.txt"}')
  check "secret masked in exec output" 'key=*** len=20' "$r"
  check "secret not in exec response" 'NOLEAK' "$([[ "$r" != *$tok* ]] && echo NOLEAK)"
  r=$(curl -s "$B/v1/files/envs/leak.txt?view=text" -H "$H")
  check "secret masked in read_file" 'tok=***' "$r"
  check "file keeps real value" "tok=$tok" "$(curl -s "$B/v1/files/envs/leak.txt" -H "$H")"
else
  echo "SKIP  secret env checks (SANDBOX_SECRET_KEY not set in .env)"
fi
curl -s -X DELETE "$B/v1/scopes/envs?purge=true" -H "$H" >/dev/null

# 上传 -> ffmpeg 处理 -> 下载
printf 'uploaded-content' > /tmp/sbx-up.txt
check "upload file" '"size":16' "$(curl -s -X PUT $B/v1/files/a/in/sub/up.txt -H "$H" --data-binary @/tmp/sbx-up.txt)"
check "container sees upload" 'uploaded-content' "$(ex '{"scope":"a","language":"bash","code":"cat in/sub/up.txt; ls -ln in/sub"}')"
check "uploaded file owned by 1000" ' 1000 1000 ' "$(ex '{"scope":"a","language":"bash","code":"ls -ln in/sub"}')"
r=$(ex '{"scope":"a","language":"bash","timeout":120,"code":"ffmpeg -loglevel error -y -f lavfi -i testsrc=duration=2:size=320x240:rate=25 -pix_fmt yuv420p in.mp4 && ffmpeg -loglevel error -y -i in.mp4 -vf scale=160:-2 out.mp4 && ls -l out.mp4"}')
check "ffmpeg transcode" 'out.mp4' "$r"
curl -s $B/v1/files/a/out.mp4 -H "$H" -o /tmp/sbx-out.mp4
check "download video (mp4 magic)" 'ftyp' "$(head -c 8 /tmp/sbx-out.mp4 | tail -c 4)"
check "range request -> 206" "206" "$(http $B/v1/files/a/out.mp4 -H "$H" -H 'Range: bytes=0-99')"
check "list dir" '"name":"out.mp4"' "$(curl -s $B/v1/files/a/ -H "$H")"
check "view=list on a file -> 30018" "30018" "$(code "$B/v1/files/a/out.mp4?view=list" -H "$H")"
check "missing -> 30003" "30003" "$(code $B/v1/files/a/nope.txt -H "$H")"

# 对话隔离：同一个 scope 下，每个 session 有自己的容器和 /opt/workspace，/opt/user 共享
ex '{"scope":"a","session":"chatA","language":"bash","code":"echo slides-from-A > deck.pptx; echo note-for-all > /opt/user/shared.txt"}' >/dev/null
check "session sees own file" 'slides-from-A' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"cat deck.pptx"}')"
check "other session cannot see it" 'ISOLATED' "$(ex '{"scope":"a","session":"chatB","language":"bash","code":"ls /opt/workspace; [ -z \"$(find / -name deck.pptx 2>/dev/null)\" ] && echo ISOLATED"}')"
check "user space shared across sessions" 'note-for-all' "$(ex '{"scope":"a","session":"chatB","language":"bash","code":"cat /opt/user/shared.txt"}')"
check "no-session workspace is user space" 'note-for-all' "$(ex '{"scope":"a","language":"bash","code":"cat shared.txt"}')"
ha=$(ex '{"scope":"a","session":"chatA","language":"bash","code":"cat /etc/hostname"}' | stdout)
hb=$(ex '{"scope":"a","session":"chatB","language":"bash","code":"cat /etc/hostname"}' | stdout)
check "separate container per session" 'DIFFERENT' "$( [ -n "$ha" ] && [ -n "$hb" ] && [ "$ha" != "$hb" ] && echo DIFFERENT)"
check "pip user base in user space" '/opt/user/.local' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"echo $PYTHONUSERBASE"}')"
# 用户命令：上传到 bin/ 的脚本可执行，任何对话里都能直接调用；PATH 末尾，不能覆盖系统命令
curl -s -X PUT "$B/v1/files/a/bin/sbx-hello" -H "$H" --data-binary $'#!/bin/sh\necho user-bin-ok\n' >/dev/null
check "user bin command runs" 'user-bin-ok' "$(ex '{"scope":"a","session":"chatB","language":"bash","code":"sbx-hello"}')"
check "user bin cannot shadow system commands" '/usr/' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"printf \"#!/bin/sh\\necho hijacked\\n\" > /opt/user/bin/ls; chmod +x /opt/user/bin/ls; command -v ls; rm /opt/user/bin/ls"}')"
check "file API reads session dir" 'slides-from-A' "$(curl -s "$B/v1/files/a/deck.pptx?session=chatA" -H "$H")"
check "file API without session misses it" "30003" "$(code "$B/v1/files/a/deck.pptx" -H "$H")"
check "upload into session" '"size":3' "$(curl -s -X PUT "$B/v1/files/a/in.txt?session=chatB" -H "$H" --data-binary 'abc')"
check "session sees uploaded file" 'abc' "$(ex '{"scope":"a","session":"chatB","language":"bash","code":"cat in.txt"}')"
check "invalid session -> 10005" "10005" "$(code $B/v1/exec -H "$H" -d '{"scope":"a","session":"../x","language":"bash","code":"id"}')"
check "invalid session in file API -> 10005" "10005" "$(code "$B/v1/files/a/x?session=..%2Fx" -H "$H")"
# ctx：镜像内置的上下文工具。对话级随对话隔离，用户级跨对话共享，不传 session 时只有用户级
check "ctx installed" 'CTXOK' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"command -v ctx >/dev/null && python3 -c \"import ctx\" && echo CTX\"OK\""}')"
ex '{"scope":"a","session":"chatA","language":"bash","code":"ctx add \"orders table lives in the sales database\" -k fact --scope user && ctx add \"this chat only covers east region orders\" -k task"}' >/dev/null
check "ctx recall merges session + user" '"stdout":"#s #u' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"ctx recall \"sales orders east region\" | grep -oE \"^#[su]\" | sort | tr \"\\n\" \" \""}')"
check "ctx other session sees user level only" '"stdout":"#u' "$(ex '{"scope":"a","session":"chatB","language":"bash","code":"ctx recall \"sales orders east region\" | grep -oE \"^#[su]\" | sort | tr \"\\n\" \" \""}')"
check "ctx no session is user level" '"stdout":"#u' "$(ex '{"scope":"a","language":"bash","code":"ctx recall \"sales orders east region\" | grep -oE \"^#[su]\" | sort | tr \"\\n\" \" \""}')"
# 命令日志：服务端自动记录在沙箱挂载之外，只读挂到 /opt/journal，ctx journal 查看
ex '{"scope":"a","session":"chatA","language":"bash","code":"echo journal-marker; exit 3"}' >/dev/null
check "journal records exec" 'journal-marker' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"ctx journal --failed"}')"
check "journal keeps exit code" 'exit=3' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"ctx journal --failed"}')"
check "journal read-only for sandbox" 'RO RO RO' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"f=$CTX_JOURNAL; (echo x >> $f) 2>/dev/null || printf \"R\"\"O \"; rm -f $f 2>/dev/null; [ -s $f ] && printf \"R\"\"O \"; touch /opt/journal/x 2>/dev/null || echo R\"O\""}')"
check "journal not in workspace" 'NOJOURNAL' "$(ex '{"scope":"a","session":"chatA","language":"bash","code":"[ ! -e journal.jsonl ] && [ ! -e /opt/user/journal.jsonl ] && echo NO\"JOURNAL\""}')"
check "journal per session" '"stdout":"1\n' "$(ex '{"scope":"a","session":"chatJ","language":"bash","code":"ctx journal -n 0 | grep -c \"^#\""}')"
check "purge session" '"removed"' "$(curl -s -X DELETE "$B/v1/scopes/a/sessions/chatA?purge=true" -H "$H")"
check "purged session data gone" "30003" "$(code "$B/v1/files/a/deck.pptx?session=chatA" -H "$H")"
check "other session untouched" 'abc' "$(curl -s "$B/v1/files/a/in.txt?session=chatB" -H "$H")"

# read_file / edit_file
printf 'def foo(x):\n    return x\n\nDEBUG = True\n' > /tmp/sbx-app.py
curl -s -X PUT "$B/v1/files/a/src/app.py?session=chatE" -H "$H" --data-binary @/tmp/sbx-app.py >/dev/null
check "read text view" '"content":"     1\tdef foo(x):' "$(curl -s "$B/v1/files/a/src/app.py?session=chatE&view=text" -H "$H")"
check "read text total lines" '"total_lines":4' "$(curl -s "$B/v1/files/a/src/app.py?session=chatE&view=text&offset=2&limit=1" -H "$H")"
r=$(curl -s -X PATCH "$B/v1/files/a/src/app.py?session=chatE" -H "$H" -d '{"edits":[{"old":"    return x\n","new":"    return x * 2\n"},{"old":"DEBUG = True","new":"DEBUG = False"}]}')
check "edit returns diff" '+    return x * 2' "$r"
check "edit replacements" '"replacements":2' "$r"
check "container sees edit" 'DEBUG = False' "$(ex '{"scope":"a","session":"chatE","language":"bash","code":"cat src/app.py"}')"
check "edited file owned by 1000" ' 1000 1000 ' "$(ex '{"scope":"a","session":"chatE","language":"bash","code":"ls -ln src"}')"
check "edit not found -> 30014" "30014" "$(code -X PATCH "$B/v1/files/a/src/app.py?session=chatE" -H "$H" -d '{"edits":[{"old":"missing","new":"x"}]}')"
check "purge edit session" '"removed"' "$(curl -s -X DELETE "$B/v1/scopes/a/sessions/chatE?purge=true" -H "$H")"

# 安全
check "scope b isolated from a" 'No such file' "$(ex '{"scope":"b","language":"bash","code":"cat /opt/workspace/hello.txt 2>&1; ls /opt"}')"
ex '{"scope":"a","language":"bash","code":"ln -sf /etc/passwd leak; ln -sfn / rootlink; ln -sfn .. up; mkfifo fifo 2>/dev/null; true"}' >/dev/null
check "symlink to /etc/passwd blocked" "30017" "$(code $B/v1/files/a/leak -H "$H")"
check "symlink to / blocked" "30017" "$(code $B/v1/files/a/rootlink/etc/passwd -H "$H")"
check "symlink .. blocked" "30017" "$(code $B/v1/files/a/up/a/workspace -H "$H")"
check "upload through symlink blocked" "30017" "$(code -X PUT $B/v1/files/a/rootlink/tmp/pwn -H "$H" --data-binary x)"
check "read text through symlink blocked" "30017" "$(code "$B/v1/files/a/rootlink/etc/passwd?view=text" -H "$H")"
check "edit through symlink blocked" "30006" "$(code -X PATCH $B/v1/files/a/leak -H "$H" -d '{"edits":[{"old":"root","new":"x"}]}')"
check "fifo not editable, no hang" "30005" "$(code -m 5 -X PATCH $B/v1/files/a/fifo -H "$H" -d '{"edits":[{"old":"a","new":"b"}]}')"
check "url ../ normalized" "10006" "$(code -L --path-as-is $B/v1/files/a/../../etc/passwd -H "$H")"
check "fifo not readable, no hang" "30005" "$(code -m 5 $B/v1/files/a/fifo -H "$H")"
check "network disabled" 'NETFAIL' "$(ex '{"scope":"a","language":"python","timeout":10,"code":"import urllib.request\ntry:\n  urllib.request.urlopen(\"http://1.1.1.1\", timeout=3)\n  print(\"NETOK\")\nexcept Exception:\n  print(\"NETFAIL\")"}')"
check "rootfs read-only" 'Read-only' "$(ex '{"scope":"a","language":"bash","code":"touch /usr/x 2>&1"}')"
check "no root" 'uid=1000' "$(ex '{"scope":"a","language":"bash","code":"id"}')"
r=$(ex '{"scope":"a","language":"bash","timeout":2,"code":"sleep 100 & sleep 100"}')
check "timeout kills process group" '"timed_out":true' "$r"
check "no leftover sleep" 'CLEAN' "$(ex '{"scope":"a","language":"bash","code":"pgrep -x sleep | grep -v \"^1$\" | wc -l | grep -q \"^1$\" && echo CLEAN || ps -ef"}')"

# 预装包
check "preinstalled packages" 'IMPORTOK' "$(ex '{"scope":"a","language":"python","timeout":60,"code":"import docx, pptx, pypdf, pdfplumber, reportlab, openpyxl, cv2, sklearn, scipy, bs4, yaml, httpx\nprint(\"IMPORTOK\")"}')"
check "office python libs" 'OFFICEOK' "$(ex '{"scope":"a","language":"python","timeout":60,"code":"import docxtpl, docx2python, mammoth, xlsxwriter, xlwt, pyxlsb, odf, pikepdf, pdf2image, fpdf, weasyprint, pypandoc, pytesseract, html2text\nprint(\"OFFICE\" + \"OK\")"}')"
r=$(ex '{"scope":"a","session":"office","language":"python","timeout":180,"code":"import subprocess, docx, pypandoc, pytesseract, weasyprint\nfrom pdf2image import convert_from_path\nd = docx.Document(); d.add_paragraph(\"你好 MaxKB 沙箱\"); d.save(\"t.docx\")\nsubprocess.run([\"soffice\", \"--headless\", \"--convert-to\", \"pdf\", \"t.docx\"], check=True, capture_output=True, timeout=150)\nprint(\"SOFFICE\", len(open(\"t.pdf\", \"rb\").read()) > 1000)\nimg = convert_from_path(\"t.pdf\", dpi=150)[0]; img.save(\"t.png\")\nprint(\"PDF2IMAGE\", img.size[0] > 500)\nprint(\"OCR\", \"MaxKB\" in pytesseract.image_to_string(img, lang=\"chi_sim+eng\"))\npypandoc.convert_text(\"# 标题\", \"docx\", format=\"md\", outputfile=\"t2.docx\")\nprint(\"PANDOC\", len(open(\"t2.docx\", \"rb\").read()) > 1000)\nweasyprint.HTML(string=\"<h1>中文</h1>\").write_pdf(\"t3.pdf\")\nprint(\"WEASY\", len(open(\"t3.pdf\", \"rb\").read()) > 1000)"}')
for tool in "SOFFICE True" "PDF2IMAGE True" "OCR True" "PANDOC True" "WEASY True"; do check "office: ${tool% *}" "$tool" "$r"; done
curl -s -X DELETE "$B/v1/scopes/a/sessions/office?purge=true" -H "$H" >/dev/null
check "matplotlib chinese font" 'WenQuanYi' "$(ex '{"scope":"a","language":"python","code":"import matplotlib\nprint(matplotlib.rcParams[\"font.sans-serif\"][0])"}')"

# 白名单代理（SANDBOX_NETWORK=proxy 时）
if docker compose logs --no-log-prefix sandbox-server 2>/dev/null | grep 'sandbox server listening' | tail -n 1 | grep -q '"network":"proxy"'; then
  check "pip install from allowlisted pypi" 'PIPOK' "$(ex '{"scope":"a","language":"bash","timeout":120,"code":"pip install --user -q cowsay 2>&1 | tail -3; python3 -c \"import cowsay; print(\\\"PIP\\\" + \\\"OK\\\")\""}')"
  check "non-allowlisted host denied (50001 in error)" 'Tunnel connection failed: 403 sandbox egress denied [50001]' "$(ex '{"scope":"a","language":"python","timeout":30,"code":"import requests\ntry:\n  requests.get(\"https://example.com\", timeout=10)\n  print(\"REACHED\")\nexcept Exception as e:\n  print(e)"}')"
  # web-research：webfetch 走白名单代理，被拦时报出原因；websearch 从 SANDBOX_TCP_FORWARDS 找到 SearXNG
  r=$(ex '{"scope":"a","language":"bash","timeout":120,"code":"webfetch https://example.com/ 2>&1; echo rc=$?"}')
  check "webfetch reports egress denial" '被沙箱白名单拦下：[50001]' "$r"
  check "webfetch denial exit code" 'rc=4' "$r"
  if docker compose ps --status running --services 2>/dev/null | grep -qx searxng; then
    # 搜索引擎可能限流或连不上（退出码 3），这里只确认连到了 SearXNG（连不上是 1）
    check "websearch reaches searxng" 'REACHED' "$(ex '{"scope":"a","language":"bash","timeout":60,"code":"websearch python -n 3 >/dev/null 2>&1; [ $? -ne 1 ] && echo REACHED"}')"
  else
    check "websearch finds searxng forward" '连不上搜索服务 http://sandbox-egress-proxy:8888' "$(ex '{"scope":"a","language":"bash","timeout":60,"code":"websearch python 2>&1; true"}')"
  fi
  r=$(curl -s $B/v1/egress -H "$H")
  check "egress policy mode" '{"code":0,"message":"ok","data":{"mode":"proxy","allowlist":[' "$r"
  check "egress policy ports" '"ports":[' "$r"
  check "egress policy hides private cidrs" 'HIDDEN' "$([[ "$r" != *cidr* && "$r" != *private* ]] && echo HIDDEN)"
  r=$(ex '{"scope":"a","language":"bash","timeout":30,"code":"curl -sS https://example.com/ 2>&1; curl -sS https://example.com/x 2>&1; true"}')
  check "curl sees 403" 'CONNECT tunnel failed, response 403' "$r"
  check "exec reports blocked host" '"needs_user_action":[{"type":"egress","code":50001,' "$r"
  check "blocked host deduplicated" 'ONCE' "$([ "$(grep -o '"host":"example.com"' <<<"$r" | wc -l | tr -d ' ')" = 1 ] && echo ONCE)"
  check "allowed exec has no needs_user_action" 'ABSENT' "$(r=$(ex '{"scope":"a","language":"bash","code":"echo hi"}'); [[ "$r" != *needs_user_action* ]] && echo ABSENT)"
  # 网络授权：SANDBOX_EGRESS_APPROVABLE 范围内的网站用户批准后可以访问，只对这个 scope 生效
  pol=$(curl -s $B/v1/egress -H "$H")
  if [[ "$pol" == *'"approvable":[]'* ]]; then
    check "grant disabled -> 50101" "50101" "$(code -X PUT $B/v1/scopes/grant/egress/example.com -H "$H")"
  elif [[ "$pol" != *'"approvable":["*"]'* ]]; then
    check "grant outside approvable -> 50106" "50106" "$(code -X PUT $B/v1/scopes/grant/egress/not-approvable.example.org -H "$H")"
    check "batch grant all-or-nothing -> 50106" '"code":50106,"message":"not-approvable.example.org' \
      "$(curl -s -X PUT $B/v1/scopes/grant/egress -H "$H" -d '{"domains":["example.com","not-approvable.example.org"]}')"
    check "host outside approvable not approvable" '"host":"not-approvable.example.org","port":443,"approvable":false' \
      "$(ex '{"scope":"grant","language":"bash","timeout":30,"code":"curl -sS https://not-approvable.example.org/ 2>&1; true"}')"
  fi
  if [[ "$pol" == *'"approvable":["*"]'* || "$pol" == *'"approvable":['*'"example.com"'* ]]; then
    get='{"scope":"grant","language":"bash","timeout":30,"code":"curl -sS -o /dev/null -w \"HTTP %{http_code}\\n\" https://example.com/ 2>&1; true"}'
    r=$(ex "$get")
    check "blocked host is approvable" '"host":"example.com","port":443,"approvable":true' "$r"
    check "grant example.com" '"domain":"example.com"' "$(curl -s -X PUT $B/v1/scopes/grant/egress/example.com -H "$H")"
    r=$(ex "$get")
    check "granted host reachable" 'HTTP 200' "$r"
    check "granted host not reported" 'ABSENT' "$([[ "$r" != *needs_user_action* ]] && echo ABSENT)"
    check "grant listed" '"grants":[{"domain":"example.com"' "$(curl -s $B/v1/scopes/grant/egress -H "$H")"
    check "grant is per scope" '"host":"example.com"' "$(ex "${get/\"grant\"/\"grant2\"}")"
    check "batch grant" '"grants":[{"domain":"example.com"' "$(curl -s -X PUT $B/v1/scopes/grant/egress -H "$H" -d '{"domains":["EXAMPLE.com","example.com"]}')"
    check "revoke grant" '"deleted"' "$(curl -s -X DELETE $B/v1/scopes/grant/egress/example.com -H "$H")"
    check "revoked host blocked again" '"host":"example.com"' "$(ex "$get")"
    curl -s -X DELETE "$B/v1/scopes/grant?purge=true" -H "$H" >/dev/null
    curl -s -X DELETE "$B/v1/scopes/grant2?purge=true" -H "$H" >/dev/null
  fi
  check "bypassing proxy fails" 'DIRECTFAIL' "$(ex '{"scope":"a","language":"python","timeout":30,"code":"import requests\ns = requests.Session(); s.trust_env = False\ntry:\n  s.get(\"https://pypi.org\", timeout=5)\n  print(\"REACHED\")\nexcept Exception:\n  print(\"DIRECTFAIL\")"}')"
  check "sandbox cannot call management API" 'CODE 10007' "$(ex '{"scope":"a","language":"python","timeout":30,"code":"import requests\ns = requests.Session(); s.trust_env = False\nprint(\"CODE\", s.get(\"http://sandbox-egress-proxy:8090/healthz\", timeout=5).json()[\"code\"])"}')"
  check "proxy refuses internal targets" 'not in allowlist' "$(ex '{"scope":"a","language":"python","timeout":30,"code":"import requests\ntry:\n  requests.get(\"http://sandbox-egress-proxy:8090/healthz\", timeout=5)\n  print(\"REACHED\")\nexcept Exception as e:\n  print(e)\nr = requests.get(\"http://169.254.169.254/latest/meta-data/\", timeout=5)\nprint(r.status_code, r.text)"}')"
fi

check "delete file" '"deleted"' "$(curl -s -X DELETE $B/v1/files/a/in -H "$H")"
check "delete root refused" "30010" "$(code -X DELETE $B/v1/files/a/ -H "$H")"
check "remove scope" '"removed"' "$(curl -s -X DELETE $B/v1/scopes/b -H "$H")"
check "purge whole scope" '"removed"' "$(curl -s -X DELETE "$B/v1/scopes/purgeme?purge=true" -H "$H")"
echo "== $pass passed, $fail failed"
