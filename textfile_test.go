package main

import (
	"encoding/json"
	"io"
	"math/rand/v2"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func ptr(s string) *string { return &s }

func TestApplyEdits(t *testing.T) {
	src := "def foo(x):\n    return x\n\nDEBUG = True\nx = 1\nx = 1\n"
	cases := []struct {
		name    string
		edits   []fileEdit
		want    string
		count   int
		errIdx  int
		matches int
	}{
		{
			name:  "sequential edits",
			edits: []fileEdit{{Old: ptr("    return x\n"), New: ptr("    return x * 2\n")}, {Old: ptr("DEBUG = True"), New: ptr("DEBUG = False")}},
			want:  "def foo(x):\n    return x * 2\n\nDEBUG = False\nx = 1\nx = 1\n", count: 2, errIdx: -1,
		},
		{
			name:  "later edit sees earlier result",
			edits: []fileEdit{{Old: ptr("DEBUG = True"), New: ptr("DEBUG = 1")}, {Old: ptr("DEBUG = 1"), New: ptr("DEBUG = 2")}},
			want:  strings.Replace(src, "DEBUG = True", "DEBUG = 2", 1), count: 2, errIdx: -1,
		},
		{
			name:  "replace_all",
			edits: []fileEdit{{Old: ptr("x = 1"), New: ptr("x = 2"), ReplaceAll: true}},
			want:  strings.ReplaceAll(src, "x = 1", "x = 2"), count: 2, errIdx: -1,
		},
		{name: "not unique", edits: []fileEdit{{Old: ptr("x = 1"), New: ptr("x = 2")}}, errIdx: 0, matches: 2},
		{name: "not found", edits: []fileEdit{{Old: ptr("DEBUG = True"), New: ptr("D")}, {Old: ptr("nope"), New: ptr("")}}, errIdx: 1, matches: 0},
		{name: "delete", edits: []fileEdit{{Old: ptr("\nDEBUG = True"), New: ptr("")}}, want: strings.Replace(src, "\nDEBUG = True", "", 1), count: 1, errIdx: -1},
	}
	for _, c := range cases {
		got, n, err := applyEdits(src, c.edits)
		if c.errIdx >= 0 {
			if err == nil || err.index != c.errIdx || err.matches != c.matches {
				t.Errorf("%s: got err %+v, want index %d matches %d", c.name, err, c.errIdx, c.matches)
			}
			continue
		}
		if err != nil || got != c.want || n != c.count {
			t.Errorf("%s: got %q, %d, %+v; want %q, %d", c.name, got, n, err, c.want, c.count)
		}
	}
}

func TestApplyEditsCRLF(t *testing.T) {
	src := "a = 1\r\nb = 2\r\nc = 3\r\n"
	got, n, err := applyEdits(src, []fileEdit{{Old: ptr("a = 1\nb = 2"), New: ptr("a = 1\nb = 20\nb2 = 21")}})
	if err != nil || n != 1 {
		t.Fatalf("got %d, %+v", n, err)
	}
	if want := "a = 1\r\nb = 20\r\nb2 = 21\r\nc = 3\r\n"; got != want {
		t.Fatalf("got %q, want %q", got, want)
	}
}

func TestUnifiedDiff(t *testing.T) {
	got, truncated := unifiedDiff("f.txt", "a\nb\nc\nd\ne\nf\ng\nh\n", "a\nb\nc\nD\ne\nf\ng\nh\n")
	want := "--- a/f.txt\n+++ b/f.txt\n@@ -1,7 +1,7 @@\n a\n b\n c\n-d\n+D\n e\n f\n g\n"
	if got != want || truncated {
		t.Errorf("single change:\n%s\nwant:\n%s", got, want)
	}

	got, _ = unifiedDiff("f.txt", "x\ny", "x\nz")
	want = "--- a/f.txt\n+++ b/f.txt\n@@ -1,2 +1,2 @@\n x\n-y\n\\ No newline at end of file\n+z\n\\ No newline at end of file\n"
	if got != want {
		t.Errorf("no newline at end:\n%s\nwant:\n%s", got, want)
	}

	got, _ = unifiedDiff("f.txt", "", "new\n")
	want = "--- a/f.txt\n+++ b/f.txt\n@@ -0,0 +1 @@\n+new\n"
	if got != want {
		t.Errorf("insert into empty:\n%s\nwant:\n%s", got, want)
	}

	var lines []string
	for i := 1; i <= 20; i++ {
		lines = append(lines, "line"+string(rune('a'+i))+"\n")
	}
	before := strings.Join(lines, "")
	changed := slices2(lines)
	changed[1], changed[17] = "two\n", "eighteen\n"
	got, _ = unifiedDiff("f.txt", before, strings.Join(changed, ""))
	if c := strings.Count(got, "@@ -"); c != 2 || !strings.Contains(got, "@@ -1,5 +1,5 @@") || !strings.Contains(got, "@@ -15,6 +15,6 @@") {
		t.Errorf("two far apart changes should give two hunks:\n%s", got)
	}

	if got, _ := unifiedDiff("f.txt", "same\n", "same\n"); got != "" {
		t.Errorf("identical content should give empty diff, got %q", got)
	}
}

func slices2(s []string) []string { return append([]string(nil), s...) }

func TestUnifiedDiffTruncated(t *testing.T) {
	var a, b strings.Builder
	for i := range 5000 {
		a.WriteString(strings.Repeat("a", 20) + string(rune('0'+i%10)) + "\n")
		b.WriteString(strings.Repeat("b", 20) + string(rune('0'+i%10)) + "\n")
	}
	got, truncated := unifiedDiff("f.txt", a.String(), b.String())
	if !truncated || len(got) > maxDiffBytes || !strings.HasSuffix(got, "\n") {
		t.Fatalf("truncated=%v len=%d", truncated, len(got))
	}
}

// lcsLen 用动态规划计算最长公共子序列长度，用来验证 Myers 的结果是最短编辑序列
func lcsLen(a, b []string) int {
	dp := make([][]int, len(a)+1)
	for i := range dp {
		dp[i] = make([]int, len(b)+1)
	}
	for i := len(a) - 1; i >= 0; i-- {
		for j := len(b) - 1; j >= 0; j-- {
			if a[i] == b[j] {
				dp[i][j] = dp[i+1][j+1] + 1
			} else {
				dp[i][j] = max(dp[i+1][j], dp[i][j+1])
			}
		}
	}
	return dp[0][0]
}

func TestMyersDiff(t *testing.T) {
	rng := rand.New(rand.NewPCG(1, 2))
	randLines := func(n int) []string {
		s := make([]string, n)
		for i := range s {
			s[i] = string(rune('a' + rng.IntN(4)))
		}
		return s
	}
	check := func(a, b []string, wantMinimal bool) {
		t.Helper()
		ops := myersDiff(a, b)
		var gotA, gotB []string
		changes := 0
		for _, op := range ops {
			if op.kind != '+' {
				gotA = append(gotA, op.line)
			}
			if op.kind != '-' {
				gotB = append(gotB, op.line)
			}
			if op.kind != ' ' {
				changes++
			}
		}
		if strings.Join(gotA, ",") != strings.Join(a, ",") || strings.Join(gotB, ",") != strings.Join(b, ",") {
			t.Fatalf("ops do not reconstruct inputs: a=%v b=%v ops=%v", a, b, ops)
		}
		if want := len(a) + len(b) - 2*lcsLen(a, b); wantMinimal && changes != want {
			t.Fatalf("not minimal: %d changes, want %d (a=%v b=%v)", changes, want, a, b)
		}
	}
	for range 2000 {
		check(randLines(rng.IntN(15)), randLines(rng.IntN(15)), true)
	}
	// 编辑距离超过 maxDiffEdits 时退化成整段替换，结果仍然正确
	a, b := make([]string, 600), make([]string, 600)
	for i := range a {
		a[i], b[i] = "a"+string(rune(i)), "b"+string(rune(i))
	}
	check(a, b, false)
}

// ---------- HTTP ----------

type testEnv struct {
	srv  *httptest.Server
	root string
	key  string
	m    *Manager
}

func newTestEnv(t *testing.T) *testEnv {
	t.Helper()
	cfg := &Config{
		APIKey: "test-key-0123456789", DataRoot: t.TempDir(),
		UID: os.Getuid(), GID: os.Getgid(), MaxUploadBytes: 1 << 20,
		SecretKey: []byte("0123456789abcdef0123456789abcdef"),
	}
	m := &Manager{cfg: cfg, sandboxes: map[sandboxKey]*sandbox{}}
	srv := httptest.NewServer(newHandler(cfg, m))
	t.Cleanup(srv.Close)
	return &testEnv{srv: srv, root: cfg.DataRoot, key: cfg.APIKey, m: m}
}

// sessionFile 在 scope=u1、session=c1 的目录里创建文件，返回宿主机路径
func (e *testEnv) sessionFile(t *testing.T, rel, content string, perm os.FileMode) string {
	t.Helper()
	p := filepath.Join(e.root, "u1", "sessions", "c1", rel)
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(content), perm); err != nil {
		t.Fatal(err)
	}
	return p
}

// do 发送请求并检查统一响应格式：HTTP 状态码必须是 200。
// 返回 body 里的 code 和 data；出错时把 message 放进 out["error"] 方便断言。
func (e *testEnv) do(t *testing.T, method, path, body string) (int, map[string]any) {
	t.Helper()
	req, err := http.NewRequest(method, e.srv.URL+path, strings.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("X-API-Key", e.key)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)
	var env struct {
		Code    *int           `json:"code"`
		Message string         `json:"message"`
		Data    map[string]any `json:"data"`
	}
	if resp.StatusCode != 200 || json.Unmarshal(raw, &env) != nil || env.Code == nil {
		t.Fatalf("%s %s: want HTTP 200 with {code,message,data}, got %d %q", method, path, resp.StatusCode, raw)
	}
	out := env.Data
	if out == nil {
		out = map[string]any{}
	}
	if *env.Code != CodeOK {
		out["error"] = env.Message
	} else if env.Message != "ok" {
		t.Fatalf("%s %s: success message %q", method, path, env.Message)
	}
	return *env.Code, out
}

func TestReadText(t *testing.T) {
	e := newTestEnv(t)
	e.sessionFile(t, "src/app.py", "def foo(x):\r\n    return x\n\nDEBUG = True", 0o644)

	code, out := e.do(t, "GET", "/v1/files/u1/src/app.py?session=c1&view=text", "")
	want := "     1\tdef foo(x):\n     2\t    return x\n     3\t\n     4\tDEBUG = True\n"
	if code != CodeOK || out["content"] != want || out["total_lines"] != 4.0 || out["end_line"] != 4.0 || out["truncated"] != false {
		t.Fatalf("got %d %v", code, out)
	}

	code, out = e.do(t, "GET", "/v1/files/u1/src/app.py?session=c1&view=text&offset=2&limit=2", "")
	if code != CodeOK || out["content"] != "     2\t    return x\n     3\t\n" || out["start_line"] != 2.0 || out["end_line"] != 3.0 || out["truncated"] != true {
		t.Fatalf("offset/limit: got %d %v", code, out)
	}

	e.sessionFile(t, "long.txt", strings.Repeat("中", maxLineChars+5)+"\n", 0o644)
	_, out = e.do(t, "GET", "/v1/files/u1/long.txt?session=c1&view=text", "")
	if c, _ := out["content"].(string); !strings.HasSuffix(c, strings.Repeat("中", 3)+"…[line truncated]\n") || strings.Count(c, "中") != maxLineChars {
		t.Fatalf("long line not truncated: %q", c[len(c)-40:])
	}

	e.sessionFile(t, "empty.txt", "", 0o644)
	e.sessionFile(t, "bin.dat", "a\x00b", 0o644)
	e.sessionFile(t, "gbk.txt", "\xc4\xe3\xba\xc3", 0o644)
	for _, c := range []struct {
		path string
		code int
		msg  string
	}{
		{"empty.txt?session=c1&view=text", CodeOK, ""},
		{"src/app.py?session=c1&view=text&offset=5", CodeOffsetOutOfRange, "offset 5 is beyond end of file (4 lines)"},
		{"src/app.py?session=c1&view=text&offset=0", CodeInvalidLineRange, "offset must be a positive integer"},
		{"src?session=c1&view=text", CodeIsDirectory, "path is a directory"},
		{"bin.dat?session=c1&view=text", CodeBinaryFile, "binary file"},
		{"gbk.txt?session=c1&view=text", CodeNotUTF8, "not valid UTF-8"},
		{"nope.txt?session=c1&view=text", CodeNotFound, "not found"},
		{"src/app.py?view=text", CodeNotFound, "not found"}, // 不带 session 读的是 scope 的长期空间
		{"src/app.py?session=c1&view=raw", CodeInvalidView, "view must be text or list"},
		{"src/app.py?session=c1&view=list", CodeNotDirectory, "not a directory"},
	} {
		code, out := e.do(t, "GET", "/v1/files/u1/"+c.path, "")
		if msg, _ := out["error"].(string); code != c.code || !strings.Contains(msg, c.msg) {
			t.Errorf("%s: got %d %v, want %d %q", c.path, code, out, c.code, c.msg)
		}
	}
}

func TestEdit(t *testing.T) {
	e := newTestEnv(t)
	p := e.sessionFile(t, "src/app.py", "def foo(x):\n    return x\n\nDEBUG = True\n", 0o755)

	body := `{"edits":[{"old":"def foo(x):\n    return x","new":"def foo(x):\n    return x * 2"},{"old":"DEBUG = True","new":"DEBUG = False","replace_all":false}]}`
	code, out := e.do(t, "PATCH", "/v1/files/u1/src/app.py?session=c1", body)
	wantDiff := "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,4 +1,4 @@\n def foo(x):\n-    return x\n+    return x * 2\n \n-DEBUG = True\n+DEBUG = False\n"
	if code != CodeOK || out["replacements"] != 2.0 || out["diff"] != wantDiff || out["diff_truncated"] != false || out["path"] != "src/app.py" {
		t.Fatalf("got %d %v", code, out)
	}
	data, _ := os.ReadFile(p)
	if string(data) != "def foo(x):\n    return x * 2\n\nDEBUG = False\n" {
		t.Fatalf("file content: %q", data)
	}
	if fi, _ := os.Stat(p); fi.Mode().Perm() != 0o755 {
		t.Fatalf("permission not preserved: %v", fi.Mode())
	}
	if entries, _ := os.ReadDir(filepath.Dir(p)); len(entries) != 1 {
		t.Fatalf("temp file left behind: %v", entries)
	}

	// 第二条失败时第一条也不能写入
	code, out = e.do(t, "PATCH", "/v1/files/u1/src/app.py?session=c1", `{"edits":[{"old":"DEBUG = False","new":"DEBUG = 1"},{"old":"missing","new":"x"}]}`)
	if msg, _ := out["error"].(string); code != CodeEditNotFound || out["edit_index"] != 1.0 || out["matches"] != 0.0 || !strings.Contains(msg, "edits[1]: old not found") {
		t.Fatalf("not found: got %d %v", code, out)
	}
	if after, _ := os.ReadFile(p); string(after) != string(data) {
		t.Fatalf("file modified after failed edit: %q", after)
	}

	e.sessionFile(t, "dup.txt", "x\nx\n", 0o644)
	code, out = e.do(t, "PATCH", "/v1/files/u1/dup.txt?session=c1", `{"edits":[{"old":"x","new":"y"}]}`)
	if msg, _ := out["error"].(string); code != CodeEditNotUnique || out["matches"] != 2.0 || !strings.Contains(msg, "matched 2 times") {
		t.Fatalf("not unique: got %d %v", code, out)
	}
	code, out = e.do(t, "PATCH", "/v1/files/u1/dup.txt?session=c1", `{"edits":[{"old":"x","new":"y","replace_all":true}]}`)
	if code != CodeOK || out["replacements"] != 2.0 {
		t.Fatalf("replace_all: got %d %v", code, out)
	}

	if err := os.Symlink("dup.txt", filepath.Join(filepath.Dir(p), "..", "link.txt")); err != nil {
		t.Fatal(err)
	}
	e.sessionFile(t, "bin.dat", "a\x00b", 0o644)
	for _, c := range []struct {
		path, body string
		code       int
		msg        string
	}{
		{"nope.txt?session=c1", `{"edits":[{"old":"a","new":"b"}]}`, CodeNotFound, "not found"},
		{"link.txt?session=c1", `{"edits":[{"old":"y","new":"z"}]}`, CodeIsSymlink, "symlink"},
		{"bin.dat?session=c1", `{"edits":[{"old":"a","new":"b"}]}`, CodeBinaryFile, "binary file"},
		{"src?session=c1", `{"edits":[{"old":"a","new":"b"}]}`, CodeIsDirectory, "directory"},
		{"dup.txt?session=c1", `{"edits":[]}`, CodeInvalidEdits, "edits is required"},
		{"dup.txt?session=c1", `{"edits":[{"old":"","new":"b"}]}`, CodeInvalidEdits, "old must not be empty"},
		{"dup.txt?session=c1", `{"edits":[{"old":"y"}]}`, CodeInvalidEdits, "new is required"},
		{"dup.txt?session=c1", `{"edits":[{"old":"y","new":"y"}]}`, CodeInvalidEdits, "identical"},
		{"dup.txt?session=c1", `{"edits":[{"old":"y","new":"z","extra":1}]}`, CodeInvalidBody, "invalid request body"},
		{"?session=c1", `{"edits":[{"old":"y","new":"z"}]}`, CodePathRequired, "file path is required"},
	} {
		code, out := e.do(t, "PATCH", "/v1/files/u1/"+c.path, c.body)
		if msg, _ := out["error"].(string); code != c.code || !strings.Contains(msg, c.msg) {
			t.Errorf("%s %s: got %d %v, want %d %q", c.path, c.body, code, out, c.code, c.msg)
		}
	}
	if code, _ := e.do(t, "PATCH", "/v1/files/u1/dup.txt?session=..", `{"edits":[{"old":"y","new":"z"}]}`); code != CodeInvalidSession {
		t.Errorf("invalid session: got %d", code)
	}
}

func TestUserBinExecutable(t *testing.T) {
	e := newTestEnv(t)
	mode := func(p string) os.FileMode {
		t.Helper()
		fi, err := os.Stat(p)
		if err != nil {
			t.Fatal(err)
		}
		return fi.Mode().Perm()
	}

	// 长期空间 bin/ 下上传的文件可执行
	if code, out := e.do(t, "PUT", "/v1/files/u1/bin/hello", "#!/bin/sh\necho hi\n"); code != CodeOK {
		t.Fatalf("upload: %d %v", code, out)
	}
	bin := filepath.Join(e.root, "u1", "workspace", "bin", "hello")
	if got := mode(bin); got != 0o755 {
		t.Fatalf("bin/hello mode %o, want 755", got)
	}

	// 以前传上来、没有可执行位的文件，编辑后也会变成可执行
	if err := os.Chmod(bin, 0o644); err != nil {
		t.Fatal(err)
	}
	if code, out := e.do(t, "PATCH", "/v1/files/u1/bin/hello", `{"edits":[{"old":"hi","new":"hello"}]}`); code != CodeOK {
		t.Fatalf("edit: %d %v", code, out)
	}
	if got := mode(bin); got != 0o755 {
		t.Fatalf("edited bin/hello mode %o, want 755", got)
	}

	// 其他位置（包括对话目录里的 bin/、长期空间里的 binx/）保持 644
	for _, p := range []string{"/v1/files/u1/notes/a.md", "/v1/files/u1/binx/a", "/v1/files/u1/bin/x?session=c1"} {
		if code, out := e.do(t, "PUT", p, "x"); code != CodeOK {
			t.Fatalf("upload %s: %d %v", p, code, out)
		}
	}
	for _, p := range []string{"workspace/notes/a.md", "workspace/binx/a", "sessions/c1/bin/x"} {
		if got := mode(filepath.Join(e.root, "u1", p)); got != 0o644 {
			t.Errorf("%s mode %o, want 644", p, got)
		}
	}
}
