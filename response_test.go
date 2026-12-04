package main

import (
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"
)

func TestResponseCodes(t *testing.T) {
	e := newTestEnv(t)
	e.sessionFile(t, "a.txt", "hello\n", 0o644)

	// 没有 key：同样是 HTTP 200 + code
	resp, err := http.Post(e.srv.URL+"/v1/exec", "application/json", strings.NewReader(`{}`))
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	var out response
	if resp.StatusCode != 200 || json.Unmarshal(raw, &out) != nil || out.Code != CodeUnauthorized || out.Data != nil {
		t.Fatalf("no key: %d %s", resp.StatusCode, raw)
	}

	for _, c := range []struct {
		method, path, body string
		code               int
		msg                string
	}{
		{"GET", "/healthz", "", CodeOK, ""},
		{"GET", "/v1/nope", "", CodeRouteNotFound, "no such endpoint"},
		{"GET", "/v1/exec", "", CodeRouteNotFound, "no such endpoint: GET /v1/exec"},
		{"POST", "/v1/exec", "", CodeInvalidBody, "empty body"},
		{"POST", "/v1/exec", `{"scope":"u1","language":"python","code":"1","x":1}`, CodeInvalidBody, "unknown field"},
		{"POST", "/v1/exec", `{"scope":"../x","language":"python","code":"1"}`, CodeInvalidScope, "invalid scope"},
		{"POST", "/v1/exec", `{"scope":"u1","session":"a/b","language":"python","code":"1"}`, CodeInvalidSession, "invalid session"},
		{"POST", "/v1/exec", `{"scope":"u1","language":"ruby","code":"1"}`, CodeInvalidLanguage, "language"},
		{"POST", "/v1/exec", `{"scope":"u1","language":"bash","code":""}`, CodeCodeRequired, "code is required"},
		{"POST", "/v1/exec", `{"scope":"u1","language":"bash","code":"1","env":{"A=B":"x"}}`, CodeInvalidEnvName, "invalid env name"},
		{"POST", "/v1/exec", `{"scope":"u1","language":"bash","code":"1","code2":"` + strings.Repeat("x", 11<<20) + `"}`, CodeBodyTooLarge, "too large"},
		{"GET", "/v1/files/u1/?session=c1&view=list", "", CodeOK, ""},
		{"GET", "/v1/files/u1/nope?session=c1", "", CodeNotFound, "not found"},
		{"DELETE", "/v1/files/u1/?session=c1", "", CodeDeleteRoot, "root"},
		{"PUT", "/v1/files/u1/?session=c1", "x", CodePathRequired, "required"},
		{"PUT", "/v1/files/u1/big?session=c1", strings.Repeat("x", 1<<20+1), CodeFileTooLarge, "too large"},
		{"DELETE", "/v1/scopes/..x", "", CodeInvalidScope, "invalid scope"},
	} {
		code, out := e.do(t, c.method, c.path, c.body)
		if msg, _ := out["error"].(string); code != c.code || !strings.Contains(msg, c.msg) {
			t.Errorf("%s %s: got %d %v, want %d %q", c.method, c.path, code, out, c.code, c.msg)
		}
	}

	// 下载文件成功时直接返回文件内容
	if got := e.raw(t, "GET", "/v1/files/u1/a.txt?session=c1"); got != "hello\n" {
		t.Fatalf("download: %q", got)
	}
	_, out2 := e.do(t, "GET", "/v1/files/u1/?session=c1", "")
	if entries, _ := out2["entries"].([]any); len(entries) != 1 {
		t.Fatalf("list: %v", out2)
	}
}

func TestEditMatchErrorData(t *testing.T) {
	e := newTestEnv(t)
	e.sessionFile(t, "a.txt", "x x\n", 0o644)
	req, _ := http.NewRequest("PATCH", e.srv.URL+"/v1/files/u1/a.txt?session=c1", strings.NewReader(`{"edits":[{"old":"x","new":"y"}]}`))
	req.Header.Set("X-API-Key", e.key)
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)
	want := `{"code":30015,"message":"edits[0]: old matched 2 times; include more surrounding lines to make it unique, or set replace_all","data":{"edit_index":0,"matches":2}}` + "\n"
	if string(raw) != want {
		t.Fatalf("got  %s\nwant %s", raw, want)
	}
}
