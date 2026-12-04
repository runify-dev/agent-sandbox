package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestGrantAPI(t *testing.T) {
	e := newTestEnv(t)
	cfg := e.m.cfg
	cfg.Network = "proxy"
	cfg.EgressAllowlist = []string{"pypi.org"}
	cfg.EgressPorts = map[string]bool{"443": true}
	cfg.EgressGrantTTL = 30 * 24 * time.Hour
	cfg.EgressGrantMaxTTL = 60 * 24 * time.Hour

	// 没有开启用户授权
	if code, _ := e.do(t, "PUT", "/v1/scopes/u1/egress/api.github.com", ""); code != CodeEgressApprovalOff {
		t.Fatalf("approval off: got %d", code)
	}
	cfg.EgressApprovable = mustRules(t, "*")

	expiry := func(out map[string]any) time.Duration {
		ts, _ := time.Parse(time.RFC3339, out["expires_at"].(string))
		return time.Until(ts)
	}
	code, out := e.do(t, "PUT", "/v1/scopes/u1/egress/API.GitHub.com.", "")
	if d := expiry(out); code != CodeOK || out["domain"] != "api.github.com" || d < 29*24*time.Hour || d > 30*24*time.Hour {
		t.Fatalf("default ttl: %d %v", code, out)
	}
	code, out = e.do(t, "PUT", "/v1/scopes/u1/egress/*.openai.com", `{"ttl_seconds":3600}`)
	if d := expiry(out); code != CodeOK || d < 59*time.Minute || d > time.Hour {
		t.Fatalf("ttl 3600: %d %v", code, out)
	}
	code, out = e.do(t, "PUT", "/v1/scopes/u1/egress/1.2.3.4", `{"ttl_seconds":999999999}`)
	if d := expiry(out); code != CodeOK || d > 60*24*time.Hour || d < 59*24*time.Hour {
		t.Fatalf("ttl capped: %d %v", code, out)
	}
	// 授权 * 默认最多 1 天
	code, out = e.do(t, "PUT", "/v1/scopes/u2/egress/*", "")
	if d := expiry(out); code != CodeOK || d > 24*time.Hour || d < 23*time.Hour {
		t.Fatalf("wildcard ttl: %d %v", code, out)
	}

	for _, c := range []struct {
		path, body string
		code       int
	}{
		{"/v1/scopes/u1/egress/a%20b", "", CodeInvalidDomain},
		{"/v1/scopes/u1/egress/-x.com", "", CodeInvalidDomain},
		{"/v1/scopes/u1/egress/a.*.com", "", CodeInvalidDomain},
		{"/v1/scopes/u1/egress/x.com", `{"ttl_seconds":-1}`, CodeInvalidTTL},
		{"/v1/scopes/u1/egress/x.com", `{"ttl":1}`, CodeInvalidBody},
		{"/v1/scopes/..x/egress/x.com", "", CodeInvalidScope},
	} {
		if code, out := e.do(t, "PUT", c.path, c.body); code != c.code {
			t.Errorf("PUT %s %s: got %d %v, want %d", c.path, c.body, code, out, c.code)
		}
	}

	// 过期的授权不返回、不生效
	store, _ := e.m.loadEgress("u1")
	store.Grants["old.example.com"] = &egressGrant{CreatedAt: time.Now().Add(-2 * time.Hour), ExpiresAt: time.Now().Add(-time.Hour)}
	if err := e.m.saveEgress("u1", store); err != nil {
		t.Fatal(err)
	}
	code, out = e.do(t, "GET", "/v1/scopes/u1/egress", "")
	var domains []string
	for _, g := range out["grants"].([]any) {
		domains = append(domains, g.(map[string]any)["domain"].(string))
	}
	if code != CodeOK || strings.Join(domains, ",") != "*.openai.com,1.2.3.4,api.github.com" || out["mode"] != "proxy" {
		t.Fatalf("list: %d %v", code, out)
	}
	if a, _ := json.Marshal(out["allowlist"]); string(a) != `["pypi.org"]` {
		t.Fatalf("list allowlist: %s", a)
	}
	if e.m.grantedTo("u1", "old.example.com") || !e.m.grantedTo("u1", "chat.openai.com") || e.m.grantedTo("u1", "openai.com") || e.m.grantedTo("u2x", "api.github.com") {
		t.Fatal("grantedTo mismatch")
	}
	if !e.m.grantedTo("u2", "anything.test") {
		t.Fatal("grant * should match everything")
	}
	fi, err := os.Stat(filepath.Join(e.root, "u1", "config", egressFileName))
	if err != nil || fi.Mode().Perm() != 0o600 {
		t.Fatalf("egress.json perm: %v %v", fi, err)
	}

	if code, _ := e.do(t, "DELETE", "/v1/scopes/u1/egress/api.github.com", ""); code != CodeOK {
		t.Fatalf("delete: %d", code)
	}
	if code, _ := e.do(t, "DELETE", "/v1/scopes/u1/egress/api.github.com", ""); code != CodeGrantNotFound {
		t.Fatalf("delete again: %d", code)
	}
	if code, _ := e.do(t, "DELETE", "/v1/scopes/u1/egress/old.example.com", ""); code != CodeGrantNotFound {
		t.Fatalf("delete expired: %d", code)
	}

	for i := 0; i < maxGrants; i++ {
		if code, _ := e.do(t, "PUT", fmt.Sprintf("/v1/scopes/u3/egress/h%d.test", i), ""); code != CodeOK {
			t.Fatalf("grant %d: %d", i, code)
		}
	}
	if code, _ := e.do(t, "PUT", "/v1/scopes/u3/egress/one-more.test", ""); code != CodeTooManyGrants {
		t.Fatalf("over limit: %d", code)
	}
	if code, _ := e.do(t, "PUT", "/v1/scopes/u3/egress/h0.test", ""); code != CodeOK {
		t.Fatalf("refresh existing at limit: %d", code)
	}

	// 关闭用户授权后已有的授权不再生效
	cfg.EgressApprovable = nil
	if e.m.grantedTo("u2", "anything.test") {
		t.Fatal("grants must not apply when approval is off")
	}
}

func TestProxyHonorsGrants(t *testing.T) {
	e := newTestEnv(t)
	e.m.netIndex = newNetIndex()
	upstream, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer upstream.Close()
	go func() {
		for {
			c, err := upstream.Accept()
			if err != nil {
				return
			}
			c.Close()
		}
	}()
	_, upPort, _ := net.SplitHostPort(upstream.Addr().String())
	_, loopback, _ := net.ParseCIDR("127.0.0.1/32")
	cfg := e.m.cfg
	cfg.Network = "proxy"
	cfg.EgressAllowlist = []string{"pypi.org"}
	cfg.EgressPorts = map[string]bool{"443": true, upPort: true}
	cfg.EgressPrivateNets = []*net.IPNet{loopback}
	cfg.EgressApprovable = mustRules(t, "*")
	cfg.EgressGrantTTL, cfg.EgressGrantMaxTTL = time.Hour, time.Hour

	mon := newEgressMonitor()
	srv := httptest.NewServer(newEgressProxy(cfg, mon, e.m))
	t.Cleanup(srv.Close)
	addr := strings.TrimPrefix(srv.URL, "http://")
	connect := func(target string) *http.Response {
		t.Helper()
		conn, err := net.Dial("tcp", addr)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { conn.Close() })
		fmt.Fprintf(conn, "CONNECT %s HTTP/1.1\r\nHost: %s\r\n\r\n", target, target)
		resp, err := http.ReadResponse(bufio.NewReader(conn), &http.Request{Method: "CONNECT"})
		if err != nil {
			t.Fatal(err)
		}
		return resp
	}
	target := "127.0.0.1:" + upPort

	// 来源 IP 不属于任何沙箱：不能批准
	actions, stop := mon.watch("127.0.0.1")
	if resp := connect(target); resp.StatusCode != 403 || resp.Header.Get("X-Sandbox-Code") != strconv.Itoa(CodeEgressHostDenied) {
		t.Fatalf("unknown source: %s", resp.Status)
	}
	// 来源 IP 属于 scope u1：可以批准
	e.m.netIndex.set("c1", "127.0.0.1", "u1")
	if resp := connect(target); resp.StatusCode != 403 || !strings.Contains(resp.Status, "has not been approved") {
		t.Fatalf("approvable: %s", resp.Status)
	}
	stop()
	got := actions.list()
	if len(got) != 1 || got[0].Approvable { // 同一个地址去重，保留第一次（不可批准）的
		t.Fatalf("actions: %+v", got)
	}
	actions, stop = mon.watch("127.0.0.1")
	e.m.netIndex.remove("c1")
	e.m.netIndex.set("c2", "127.0.0.1", "u1")
	connect(target)
	stop()
	if got := actions.list(); len(got) != 1 || !got[0].Approvable || !strings.Contains(got[0].Message, "needs to be allowed") {
		t.Fatalf("approvable action: %+v", got)
	}

	// 授权后放行
	if code, out := e.do(t, "PUT", "/v1/scopes/u1/egress/127.0.0.1", ""); code != CodeOK {
		t.Fatalf("grant: %d %v", code, out)
	}
	if resp := connect(target); resp.StatusCode != 200 {
		t.Fatalf("after grant: %s", resp.Status)
	}
	// 授权只对这个 scope 有效
	e.m.netIndex.remove("c2")
	e.m.netIndex.set("c3", "127.0.0.1", "u2")
	if resp := connect(target); resp.StatusCode != 403 {
		t.Fatalf("other scope: %s", resp.Status)
	}
	// 端口限制不受授权影响
	e.m.netIndex.set("c3", "127.0.0.1", "u1")
	if resp := connect("127.0.0.1:22"); resp.StatusCode != 403 || resp.Header.Get("X-Sandbox-Code") != strconv.Itoa(CodeEgressPortDenied) {
		t.Fatalf("port still enforced: %s", resp.Status)
	}
	// 不在可批准范围内：approvable 为 false，message 说明需要管理员
	e.m.cfg.EgressApprovable = mustRules(t, "*.github.com")
	p2 := newEgressProxy(e.m.cfg, mon, e.m)
	srv2 := httptest.NewServer(p2)
	t.Cleanup(srv2.Close)
	actions, stop = mon.watch("127.0.0.1")
	conn, err := net.Dial("tcp", strings.TrimPrefix(srv2.URL, "http://"))
	if err != nil {
		t.Fatal(err)
	}
	fmt.Fprintf(conn, "CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
	resp, err := http.ReadResponse(bufio.NewReader(conn), &http.Request{Method: "CONNECT"})
	conn.Close()
	if err != nil {
		t.Fatal(err)
	}
	stop()
	if got := actions.list(); resp.StatusCode != 403 || len(got) != 1 || got[0].Approvable || !strings.Contains(got[0].Message, "cannot be approved by the user") {
		t.Fatalf("outside range: %s %+v", resp.Status, got)
	}
	e.m.cfg.EgressApprovable = mustRules(t, "*")

	// 撤销后拒绝
	if code, _ := e.do(t, "DELETE", "/v1/scopes/u1/egress/127.0.0.1", ""); code != CodeOK {
		t.Fatal("revoke")
	}
	if resp := connect(target); resp.StatusCode != 403 {
		t.Fatalf("after revoke: %s", resp.Status)
	}
}

func TestNetIndex(t *testing.T) {
	x := newNetIndex()
	x.set("a", "10.0.0.2", "u1")
	x.set("a", "10.0.0.3", "u1") // 同一个容器换了 IP
	if x.scope("10.0.0.2") != "" || x.scope("10.0.0.3") != "u1" {
		t.Fatal("ip change")
	}
	x.remove("a")
	if x.scope("10.0.0.3") != "" {
		t.Fatal("remove")
	}
	var nilIdx *netIndex
	nilIdx.set("a", "1.1.1.1", "u")
	nilIdx.remove("a")
	if nilIdx.scope("1.1.1.1") != "" {
		t.Fatal("nil index")
	}
}

func TestBatchGrants(t *testing.T) {
	e := newTestEnv(t)
	cfg := e.m.cfg
	cfg.Network = "proxy"
	cfg.EgressGrantTTL, cfg.EgressGrantMaxTTL = time.Hour, 2*time.Hour
	cfg.EgressApprovable = mustRules(t, "*.github.com,203.0.113.0/24")

	// 一个不在范围内就都不写，data.domain 指出是哪一项
	code, out := e.do(t, "PUT", "/v1/scopes/u1/egress", `{"domains":["api.github.com","example.com"]}`)
	if code != CodeNotApprovable || out["domain"] != "example.com" {
		t.Fatalf("partial: %d %v", code, out)
	}
	if e.m.grantedTo("u1", "api.github.com") {
		t.Fatal("nothing should be written when one domain is rejected")
	}
	code, out = e.do(t, "PUT", "/v1/scopes/u1/egress", `{"domains":["bad domain"]}`)
	if code != CodeInvalidDomain || out["domain"] != "bad domain" {
		t.Fatalf("invalid: %d %v", code, out)
	}
	for _, body := range []string{`{}`, `{"domains":[]}`, ``, `{"domains":["a.github.com"],"x":1}`} {
		if code, _ := e.do(t, "PUT", "/v1/scopes/u1/egress", body); code != CodeInvalidBody {
			t.Errorf("body %q: got %d", body, code)
		}
	}
	if code, _ := e.do(t, "PUT", "/v1/scopes/u1/egress", `{"domains":["a.github.com"],"ttl_seconds":-1}`); code != CodeInvalidTTL {
		t.Fatalf("ttl: %d", code)
	}

	code, out = e.do(t, "PUT", "/v1/scopes/u1/egress",
		`{"domains":["API.GitHub.com","api.github.com","*.raw.github.com","203.0.113.7","203.0.113.128/25"],"ttl_seconds":600}`)
	gs, _ := out["grants"].([]any)
	if code != CodeOK || len(gs) != 4 {
		t.Fatalf("batch: %d %v", code, out)
	}
	if d := gs[3].(map[string]any)["domain"]; d != "203.0.113.128/25" {
		t.Fatalf("order/normalize: %v", gs)
	}
	for host, want := range map[string]bool{
		"api.github.com": true, "x.raw.github.com": true, "203.0.113.7": true, "203.0.113.200": true,
		"203.0.113.8": false, "github.com": false,
	} {
		if got := e.m.grantedTo("u1", host); got != want {
			t.Errorf("grantedTo(%q) = %v, want %v", host, got, want)
		}
	}
	// 网段必须整个落在范围内
	if code, out := e.do(t, "PUT", "/v1/scopes/u1/egress", `{"domains":["203.0.112.0/23"]}`); code != CodeNotApprovable {
		t.Fatalf("wider cidr: %d %v", code, out)
	}
	// 单个接口也能用 %2F 授权和撤销网段
	if code, out := e.do(t, "PUT", "/v1/scopes/u2/egress/203.0.113.0%2F26", ""); code != CodeOK || out["domain"] != "203.0.113.0/26" {
		t.Fatalf("single cidr: %d %v", code, out)
	}
	if code, out := e.do(t, "DELETE", "/v1/scopes/u1/egress/203.0.113.128%2F25", ""); code != CodeOK {
		t.Fatalf("delete cidr: %d %v", code, out)
	}
	if e.m.grantedTo("u1", "203.0.113.200") {
		t.Fatal("revoked cidr still applies")
	}

	// 超过 100 条上限：整批拒绝
	var many []string
	for i := range 98 {
		many = append(many, fmt.Sprintf("h%d.github.com", i))
	}
	b, _ := json.Marshal(map[string]any{"domains": many})
	if code, out := e.do(t, "PUT", "/v1/scopes/u1/egress", string(b)); code != CodeTooManyGrants {
		t.Fatalf("limit: %d %v", code, out)
	}
	_, out = e.do(t, "GET", "/v1/scopes/u1/egress", "")
	if gs := out["grants"].([]any); len(gs) != 3 {
		t.Fatalf("limit must not write: %v", gs)
	}
}
