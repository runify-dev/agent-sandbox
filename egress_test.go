package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"testing"
)

func TestMatchAllowlist(t *testing.T) {
	allowlist := []string{"pypi.org", "*.pythonhosted.org", "10.0.0.5"}
	cases := map[string]bool{
		"pypi.org":               true,
		"files.pythonhosted.org": true,
		"a.b.pythonhosted.org":   true,
		"pythonhosted.org":       false,
		"evilpythonhosted.org":   false,
		"pypi.org.evil.com":      false,
		"evil-pypi.org":          false,
		"10.0.0.5":               true,
		"example.com":            false,
	}
	for host, want := range cases {
		if got := matchAllowlist(host, allowlist); got != want {
			t.Errorf("matchAllowlist(%q) = %v, want %v", host, got, want)
		}
	}
	for _, host := range []string{"example.com", "a.b.c", "1.2.3.4"} {
		if !matchAllowlist(host, []string{"*"}) {
			t.Errorf("matchAllowlist(%q, [*]) = false, want true", host)
		}
	}
}

func TestWildcardKeepsPrivateAndPortChecks(t *testing.T) {
	p := &egressProxy{allowlist: []string{"*"}, ports: map[string]bool{"443": true}}
	if err := p.checkTarget("example.com:443", "443"); err != nil {
		t.Errorf("checkTarget with * unexpected error: %v", err)
	}
	if err := p.checkTarget("example.com:22", "443"); err == nil {
		t.Error("checkTarget with * must still enforce ports")
	}
	if err := p.checkDialAddr("tcp", "169.254.169.254:443", nil); !errors.Is(err, errBlockedAddr) {
		t.Errorf("checkDialAddr with * must still block private addresses, got %v", err)
	}
}

func TestCheckTarget(t *testing.T) {
	p := &egressProxy{allowlist: []string{"pypi.org"}, ports: map[string]bool{"443": true, "80": true}}
	ok := []string{"pypi.org:443", "PyPI.org.:443", "pypi.org"}
	for _, target := range ok {
		if err := p.checkTarget(target, "443"); err != nil {
			t.Errorf("checkTarget(%q) unexpected error: %v", target, err)
		}
	}
	bad := []string{"pypi.org:22", "example.com:443", "127.0.0.1:443"}
	for _, target := range bad {
		if err := p.checkTarget(target, "443"); err == nil {
			t.Errorf("checkTarget(%q) expected error", target)
		}
	}
}

func TestCheckDialAddr(t *testing.T) {
	_, internalMirror, _ := net.ParseCIDR("10.0.0.5/32")
	p := &egressProxy{privateNets: []*net.IPNet{internalMirror}}
	allowed := []string{"151.101.0.223:443", "[2a04:4e42::223]:443", "10.0.0.5:443"}
	for _, addr := range allowed {
		if err := p.checkDialAddr("tcp", addr, nil); err != nil {
			t.Errorf("checkDialAddr(%q) unexpected error: %v", addr, err)
		}
	}
	blocked := []string{
		"127.0.0.1:443", "10.0.0.6:443", "172.17.0.2:443", "192.168.1.1:80", "169.254.169.254:80",
		"100.64.0.1:443", "0.0.0.0:443", "[::1]:443", "[fd00::1]:443", "[::ffff:127.0.0.1]:443",
	}
	for _, addr := range blocked {
		if err := p.checkDialAddr("tcp", addr, nil); err == nil {
			t.Errorf("checkDialAddr(%q) expected error", addr)
		}
	}
}

func TestEgressDenialCodes(t *testing.T) {
	_, loopback, _ := net.ParseCIDR("127.0.0.1/32")
	cfg := &Config{
		EgressAllowlist: []string{"allowed.test", "localhost", "127.0.0.1"},
		EgressPorts:     map[string]bool{"80": true, "443": true, "1": true},
	}
	mon := newEgressMonitor()
	p := newEgressProxy(cfg, mon, nil)
	srv := httptest.NewServer(p)
	t.Cleanup(srv.Close)
	addr := strings.TrimPrefix(srv.URL, "http://")

	actions, stop := mon.watch("127.0.0.1")

	// HTTPS：错误码写在 CONNECT 响应的状态行里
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
	for _, c := range []struct {
		target string
		status int
		code   int
		reason string
	}{
		{"example.com:443", 403, CodeEgressHostDenied, "sandbox egress denied [50001]: host example.com is not in allowlist"},
		{"example.com:443", 403, CodeEgressHostDenied, "[50001]"}, // 重复的事件只记一次
		{"allowed.test:22", 403, CodeEgressPortDenied, "sandbox egress denied [50002]: port 22 is not allowed"},
		{"localhost:443", 403, CodeEgressAddrDenied, "sandbox egress denied [50003]: host localhost resolves to "},
	} {
		resp := connect(c.target)
		if resp.StatusCode != c.status || resp.Header.Get("X-Sandbox-Code") != strconv.Itoa(c.code) || !strings.Contains(resp.Status, c.reason) {
			t.Errorf("CONNECT %s: got %q code=%s, want %d %q", c.target, resp.Status, resp.Header.Get("X-Sandbox-Code"), c.status, c.reason)
		}
	}

	// 普通 HTTP：返回和 API 一样格式的 JSON
	proxyURL, _ := url.Parse(srv.URL)
	client := &http.Client{Transport: &http.Transport{Proxy: http.ProxyURL(proxyURL)}}
	resp, err := client.Get("http://example.com/data")
	if err != nil {
		t.Fatal(err)
	}
	var body response
	_ = json.NewDecoder(resp.Body).Decode(&body)
	resp.Body.Close()
	if resp.StatusCode != 403 || body.Code != CodeEgressHostDenied || !strings.Contains(body.Message, "not in allowlist") {
		t.Errorf("http: got %d %+v", resp.StatusCode, body)
	}

	// 允许访问但连不上：502 + 50004，不算需要用户处理的事件
	p.privateNets = []*net.IPNet{loopback}
	if resp := connect("127.0.0.1:1"); resp.StatusCode != 502 || !strings.Contains(resp.Status, "[50004]: cannot connect to 127.0.0.1:1") {
		t.Errorf("upstream: got %q", resp.Status)
	}
	// 不是代理请求
	resp, err = http.Get(srv.URL + "/x")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != 400 || resp.Header.Get("X-Sandbox-Code") != "50005" {
		t.Errorf("non-proxy request: got %d %s", resp.StatusCode, resp.Header.Get("X-Sandbox-Code"))
	}

	stop()
	connect("other.test:443") // 停止收集之后的事件不会再记录
	got := actions.list()
	want := []userAction{
		{Type: "egress", Code: CodeEgressHostDenied, Host: "example.com", Port: 443},
		{Type: "egress", Code: CodeEgressPortDenied, Host: "allowed.test", Port: 22},
		{Type: "egress", Code: CodeEgressAddrDenied, Host: "localhost", Port: 443},
		{Type: "egress", Code: CodeEgressHostDenied, Host: "example.com", Port: 80},
	}
	if len(got) != len(want) {
		t.Fatalf("actions: got %+v", got)
	}
	for i := range want {
		if got[i].Type != want[i].Type || got[i].Code != want[i].Code || got[i].Host != want[i].Host || got[i].Port != want[i].Port || got[i].Message == "" || got[i].Approvable {
			t.Errorf("actions[%d]: got %+v, want %+v", i, got[i], want[i])
		}
	}
	if len(mon.watchers) != 0 {
		t.Errorf("watchers not cleaned up: %v", mon.watchers)
	}
}

func TestEgressMonitorLimitAndNil(t *testing.T) {
	var nilMon *egressMonitor
	c, stop := nilMon.watch("10.0.0.1")
	nilMon.report("10.0.0.1", userAction{Code: 1})
	stop()
	if len(c.list()) != 0 {
		t.Fatal("nil monitor must collect nothing")
	}
	mon := newEgressMonitor()
	c, stop = mon.watch("10.0.0.1")
	defer stop()
	for i := 0; i < maxUserActions+5; i++ {
		mon.report("10.0.0.1", userAction{Type: "egress", Code: CodeEgressHostDenied, Host: fmt.Sprintf("h%d.test", i), Port: 443})
	}
	mon.report("10.0.0.2", userAction{Type: "egress", Code: CodeEgressHostDenied, Host: "other.test", Port: 443})
	if n := len(c.list()); n != maxUserActions {
		t.Fatalf("got %d actions, want %d", n, maxUserActions)
	}
}

func TestEgressPolicyAPI(t *testing.T) {
	e := newTestEnv(t)
	cfg := e.m.cfg
	cfg.Network = "proxy"
	cfg.EgressAllowlist = []string{"pypi.org", "*.github.com"}
	cfg.EgressPorts = map[string]bool{"8080": true, "443": true, "80": true}
	_, private, _ := net.ParseCIDR("10.1.2.0/24")
	cfg.EgressPrivateNets = []*net.IPNet{private}

	code, out := e.do(t, "GET", "/v1/egress", "")
	got, _ := json.Marshal(out)
	want := `{"allowlist":["pypi.org","*.github.com"],"approvable":[],"mode":"proxy","ports":[80,443,8080],"presets":[]}`
	if code != CodeOK || string(got) != want {
		t.Fatalf("proxy: got %d %s\nwant %s", code, got, want)
	}
	cfg.EgressApprovable = mustRules(t, "*")
	_, out = e.do(t, "GET", "/v1/egress", "")
	if got, _ := json.Marshal(out["approvable"]); string(got) != `["*"]` {
		t.Fatalf("approvable *: got %s", got)
	}
	cfg.EgressApprovable = nil

	for network, mode := range map[string]string{"none": "none", "bridge": "unrestricted"} {
		cfg.Network = network
		_, out = e.do(t, "GET", "/v1/egress", "")
		got, _ = json.Marshal(out)
		want = `{"allowlist":[],"approvable":[],"mode":"` + mode + `","ports":[],"presets":[]}`
		if string(got) != want {
			t.Errorf("%s: got %s, want %s", network, got, want)
		}
	}

	// 需要 key
	resp, err := http.Get(e.srv.URL + "/v1/egress")
	if err != nil {
		t.Fatal(err)
	}
	var body response
	_ = json.NewDecoder(resp.Body).Decode(&body)
	resp.Body.Close()
	if body.Code != CodeUnauthorized {
		t.Errorf("no key: got %+v", body)
	}
}
