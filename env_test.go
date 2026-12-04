package main

import (
	"errors"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestReservedEnvName(t *testing.T) {
	for name, want := range map[string]bool{
		"PATH": true, "HOME": true, "HTTP_PROXY": true, "http_proxy": true, "Https_Proxy": true, "no_proxy": true,
		"LD_PRELOAD": true, "LD_LIBRARY_PATH": true, "SANDBOX_TCP_FORWARDS": true, "SANDBOX_X": true,
		"GIT_CONFIG_GLOBAL": true, "GIT_SSH_COMMAND": true, "SSH_AUTH_SOCK": true, "PYTHONUSERBASE": true,
		"path": false, "FOO": false, "OPENAI_API_KEY": false, "GIT_AUTHOR_NAME": false, "PIP_INDEX_URL": false,
		"PYTHONPATH": false, "SSH_HOST": false,
	} {
		if got := reservedEnvName(name); got != want {
			t.Errorf("reservedEnvName(%q) = %v, want %v", name, got, want)
		}
	}
}

func TestSecretHint(t *testing.T) {
	for in, want := range map[string]string{
		"sk-abcdefghijklmnopxyz": "sk-…xyz",
		"12345678":               "…78",
		"short":                  "…",
		"":                       "…",
	} {
		if got := secretHint(in); got != want {
			t.Errorf("secretHint(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestMasker(t *testing.T) {
	mk := newMasker([]string{"sk-secret-0001", "short", "-----BEGIN KEY-----\r\nAAAABBBBCCCC\nDD\n-----END KEY-----\n", "sk-secret-0001"})
	if want := []string{"sk-secret-0001", "-----BEGIN KEY-----", "AAAABBBBCCCC", "-----END KEY-----"}; !slices.Equal(mk.frags, want) {
		t.Fatalf("frags = %q, want %q", mk.frags, want)
	}
	for in, want := range map[string]string{
		"":                                 "",
		"no secrets here, short":           "no secrets here, short",
		"KEY=sk-secret-0001\n":             "KEY=***\n",
		"sk-secret-0001sk-secret-0001 end": "*** end", // 相邻的合并成一个
		"-----BEGIN KEY-----\nAAAABBBBCCCC\nDD\n-----END KEY-----\n": "***\n***\nDD\n***\n", // 行数不变
	} {
		if got := mk.mask(in); got != want {
			t.Errorf("mask(%q) = %q, want %q", in, got, want)
		}
	}

	// 重叠出现的片段合并成一个区间
	if got := newMasker([]string{"aaaaaaaa"}).mask("xaaaaaaaaaay"); got != "x***y" {
		t.Errorf("overlapping = %q", got)
	}
	// 不同片段互相重叠
	if got := newMasker([]string{"abcdefgh", "efghijkl"}).mask("_abcdefghijkl_"); got != "_***_" {
		t.Errorf("overlapping frags = %q", got)
	}

	var nilMasker *masker
	if got, cut := nilMasker.apply("abcdef", 3); got != "abc" || !cut {
		t.Errorf("nil masker apply = %q %v", got, cut)
	}
}

func TestMaskerLimit(t *testing.T) {
	mk := newMasker([]string{"SECRET-123"})
	cases := []struct {
		in    string
		limit int
		want  string
		cut   bool
	}{
		{"0123456789", 20, "0123456789", false},
		{"0123456789", 4, "0123", true},
		{"ab SECRET-123 cd", 16, "ab *** cd", false},
		// secret 跨过截断位置：整个替换，不漏出前半截
		{"ab SECRET-123 cd", 6, "ab ***", true},
		// secret 从截断位置开始：不输出
		{"abcdefSECRET-123", 6, "abcdef", true},
		// 前面的 secret 替换后变短，后面截断位置之外的部分 secret 不能挪进来
		{"SECRET-123 xxSECRET-1", 12, "*** x", true},
		{"SECRET-123", 10, "***", false},
	}
	for _, c := range cases {
		got, cut := mk.apply(c.in, c.limit)
		if got != c.want || cut != c.cut {
			t.Errorf("apply(%q, %d) = %q %v, want %q %v", c.in, c.limit, got, cut, c.want, c.cut)
		}
	}
}

func TestExecEnv(t *testing.T) {
	got := execEnv(map[string]string{"A": "scope", "B": "scope"}, map[string]string{"B": "req", "C": ""})
	if want := []string{"A=scope", "B=req", "C="}; !slices.Equal(got, want) {
		t.Errorf("execEnv = %q, want %q", got, want)
	}
	if got := execEnv(nil, nil); len(got) != 0 {
		t.Errorf("execEnv(nil, nil) = %q", got)
	}
}

func TestEnvAPI(t *testing.T) {
	e := newTestEnv(t)
	const secret = "sk-live-abcdefghijklmnop"

	if code, out := e.do(t, "PUT", "/v1/scopes/u1/env/PIP_INDEX_URL", `{"value":"https://mirror/simple"}`); code != CodeOK || out["value"] != "https://mirror/simple" || out["secret"] != false {
		t.Fatalf("put plain: %d %v", code, out)
	}
	code, out := e.do(t, "PUT", "/v1/scopes/u1/env/OPENAI_API_KEY", `{"value":"`+secret+`","secret":true}`)
	if code != CodeOK || out["value_hint"] != "sk-…nop" || out["value"] != nil {
		t.Fatalf("put secret: %d %v", code, out)
	}

	code, out = e.do(t, "GET", "/v1/scopes/u1/env", "")
	list, _ := out["env"].([]any)
	if code != CodeOK || len(list) != 2 || list[0].(map[string]any)["name"] != "OPENAI_API_KEY" || list[1].(map[string]any)["value"] != "https://mirror/simple" {
		t.Fatalf("list: %d %v", code, out)
	}
	if strings.Contains(e.raw(t, "GET", "/v1/scopes/u1/env"), secret) {
		t.Fatal("list leaks the secret")
	}
	stored, err := os.ReadFile(filepath.Join(e.root, "u1", "config", envFileName))
	if err != nil || strings.Contains(string(stored), secret) {
		t.Fatalf("env file must exist and not contain the plaintext secret: %v", err)
	}
	if fi, _ := os.Stat(filepath.Join(e.root, "u1", "config", envFileName)); fi.Mode().Perm() != 0o600 {
		t.Errorf("env file mode = %v", fi.Mode().Perm())
	}

	vals, secrets, err := e.m.scopeEnv("u1")
	if err != nil || vals["OPENAI_API_KEY"] != secret || vals["PIP_INDEX_URL"] != "https://mirror/simple" || !slices.Equal(secrets, []string{secret}) {
		t.Fatalf("scopeEnv = %v %v %v", vals, secrets, err)
	}
	if vals, _, err := e.m.scopeEnv("other"); err != nil || len(vals) != 0 {
		t.Fatalf("scopeEnv(other) = %v %v", vals, err)
	}

	// 改成非 secret 后返回明文
	if code, out := e.do(t, "PUT", "/v1/scopes/u1/env/OPENAI_API_KEY", `{"value":"plain"}`); code != CodeOK || out["value"] != "plain" {
		t.Fatalf("overwrite: %d %v", code, out)
	}

	for _, c := range []struct {
		method, path, body string
		code               int
		wantErr            string
	}{
		{"PUT", "/v1/scopes/u1/env/PATH", `{"value":"x"}`, CodeReservedEnvName, "reserved"},
		{"PUT", "/v1/scopes/u1/env/http_proxy", `{"value":"x"}`, CodeReservedEnvName, "reserved"},
		{"PUT", "/v1/scopes/u1/env/LD_PRELOAD", `{"value":"x"}`, CodeReservedEnvName, "reserved"},
		{"PUT", "/v1/scopes/u1/env/1BAD", `{"value":"x"}`, CodeInvalidEnvName, "invalid env name"},
		{"PUT", "/v1/scopes/u1/env/A-B", `{"value":"x"}`, CodeInvalidEnvName, "invalid env name"},
		{"PUT", "/v1/scopes/u1/env/FOO", `{}`, CodeEnvValueRequired, "value is required"},
		{"PUT", "/v1/scopes/u1/env/FOO", `{"value":"a\u0000b"}`, CodeEnvValueInvalid, "NUL"},
		{"PUT", "/v1/scopes/u1/env/FOO", `{"value":"x","extra":1}`, CodeInvalidBody, "unknown field"},
		{"PUT", "/v1/scopes/u1/env/FOO", `{"value":"` + strings.Repeat("x", maxEnvValue+1) + `"}`, CodeEnvValueTooLarge, "too large"},
		{"PUT", "/v1/scopes/..%2Fx/env/FOO", `{"value":"x"}`, CodeInvalidScope, "invalid scope"},
		{"DELETE", "/v1/scopes/u1/env/PATH", "", CodeReservedEnvName, "reserved"},
	} {
		if code, out := e.do(t, c.method, c.path, c.body); code != c.code || !strings.Contains(out["error"].(string), c.wantErr) {
			t.Errorf("%s %s: %d %v, want %d %q", c.method, c.path, code, out, c.code, c.wantErr)
		}
	}

	if code, _ := e.do(t, "DELETE", "/v1/scopes/u1/env/OPENAI_API_KEY", ""); code != CodeOK {
		t.Fatalf("delete: %d", code)
	}
	if code, _ := e.do(t, "DELETE", "/v1/scopes/u1/env/OPENAI_API_KEY", ""); code != CodeEnvNotFound {
		t.Fatalf("delete again: %d", code)
	}
	if vals, _, _ := e.m.scopeEnv("u1"); len(vals) != 1 {
		t.Fatalf("after delete: %v", vals)
	}
}

func TestEnvLimit(t *testing.T) {
	e := newTestEnv(t)
	store := &envStore{Vars: map[string]*envVar{}}
	for i := range maxEnvVars {
		store.Vars["V"+strings.Repeat("X", i)] = &envVar{Value: "x"}
	}
	if err := e.m.saveEnv("u1", store); err != nil {
		t.Fatal(err)
	}
	if code, out := e.do(t, "PUT", "/v1/scopes/u1/env/NEW", `{"value":"x"}`); code != CodeTooManyEnvVars || !strings.Contains(out["error"].(string), "too many") {
		t.Fatalf("over limit: %d %v", code, out)
	}
	// 修改已有的变量不受数量限制
	if code, _ := e.do(t, "PUT", "/v1/scopes/u1/env/V", `{"value":"y"}`); code != CodeOK {
		t.Fatalf("update existing: %d", code)
	}
}

func TestEnvSecretKey(t *testing.T) {
	e := newTestEnv(t)
	if code, _ := e.do(t, "PUT", "/v1/scopes/u1/env/TOKEN", `{"value":"tok-0123456789","secret":true}`); code != CodeOK {
		t.Fatal(code)
	}

	// 密文绑定了 scope 和变量名，复制到别处不能解密
	store, _ := e.m.loadEnv("u1")
	store.Vars["OTHER"] = &envVar{Secret: true, Cipher: store.Vars["TOKEN"].Cipher}
	if err := e.m.saveEnv("u2", store); err != nil {
		t.Fatal(err)
	}
	if _, _, err := e.m.scopeEnv("u2"); err == nil {
		t.Fatal("ciphertext copied to another scope must not decrypt")
	}

	// 换了密钥：解密失败，返回 4000x 错误码
	var ae *apiError
	e.m.cfg.SecretKey = []byte("ffffffffffffffffffffffffffffffff")
	if _, _, err := e.m.scopeEnv("u1"); !errors.As(err, &ae) || ae.code != CodeSecretDecrypt || !strings.Contains(ae.msg, "wrong SANDBOX_SECRET_KEY") {
		t.Fatalf("wrong key: %v", err)
	}

	// 没有配置密钥：不能保存 secret，已有的 secret 无法读取，返回 4000x 错误码
	e.m.cfg.SecretKey = nil
	if code, out := e.do(t, "PUT", "/v1/scopes/u1/env/TOKEN2", `{"value":"x","secret":true}`); code != CodeSecretKeyMissing {
		t.Fatalf("put secret without key: %d %v", code, out)
	}
	if code, _ := e.do(t, "PUT", "/v1/scopes/u1/env/PLAIN", `{"value":"x"}`); code != CodeOK {
		t.Fatalf("plain without key: %d", code)
	}
	if _, _, err := e.m.scopeEnv("u1"); !errors.As(err, &ae) || ae.code != CodeSecretKeyMissing {
		t.Fatalf("scopeEnv without key: %v", err)
	}
	if err := os.MkdirAll(filepath.Join(e.root, "u1", "workspace"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(e.root, "u1", "workspace", "a.txt"), []byte("hi\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if code, _ := e.do(t, "GET", "/v1/files/u1/a.txt?view=text", ""); code != CodeSecretKeyMissing {
		t.Fatalf("read_file without key: %d", code)
	}
	// 列表不需要解密
	if code, _ := e.do(t, "GET", "/v1/scopes/u1/env", ""); code != CodeOK {
		t.Fatalf("list without key: %d", code)
	}
}

func TestMaskFileTools(t *testing.T) {
	e := newTestEnv(t)
	const secret = "sk-live-abcdefghijklmnop"
	if code, _ := e.do(t, "PUT", "/v1/scopes/u1/env/OPENAI_API_KEY", `{"value":"`+secret+`","secret":true}`); code != CodeOK {
		t.Fatal(code)
	}
	e.sessionFile(t, "app.py", "import os\nKEY = \""+secret+"\"\nprint(KEY)\n", 0o644)

	code, out := e.do(t, "GET", "/v1/files/u1/app.py?view=text&session=c1", "")
	if code != CodeOK || strings.Contains(out["content"].(string), secret) || !strings.Contains(out["content"].(string), "     2\tKEY = \"***\"\n") || out["total_lines"] != float64(3) {
		t.Fatalf("read_file: %d %v", code, out)
	}

	code, out = e.do(t, "PATCH", "/v1/files/u1/app.py?session=c1", `{"edits":[{"old":"print(KEY)","new":"print(KEY[:3])"}]}`)
	diff, _ := out["diff"].(string)
	if code != CodeOK || strings.Contains(diff, secret) || !strings.Contains(diff, " KEY = \"***\"") || !strings.Contains(diff, "+print(KEY[:3])") {
		t.Fatalf("edit: %d %v", code, out)
	}
	// 文件本身没有被脱敏
	if data, _ := os.ReadFile(filepath.Join(e.root, "u1", "sessions", "c1", "app.py")); !strings.Contains(string(data), secret) {
		t.Fatal("file content must keep the real value")
	}
}

func TestExecRejectsReservedEnv(t *testing.T) {
	e := newTestEnv(t)
	code, out := e.do(t, "POST", "/v1/exec", `{"scope":"u1","language":"bash","code":"echo","env":{"LD_PRELOAD":"/x.so"}}`)
	if code != CodeReservedEnvName || !strings.Contains(out["error"].(string), "reserved") {
		t.Fatalf("exec reserved env: %d %v", code, out)
	}
}

func (e *testEnv) raw(t *testing.T, method, path string) string {
	t.Helper()
	req, _ := http.NewRequest(method, e.srv.URL+path, nil)
	req.Header.Set("X-API-Key", e.key)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(resp.Body)
	return string(data)
}
