package main

import (
	"strings"
	"testing"
	"time"
)

func mustRules(t *testing.T, s string) *hostRules {
	t.Helper()
	r, err := parseHostRules(splitList(s))
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestParseHostRules(t *testing.T) {
	r := mustRules(t, " API.GitHub.com. , *.openai.com, 203.0.113.10, 198.51.100.7/24, 2001:db8::/32 ")
	if got := strings.Join(r.list(), ","); got != "api.github.com,*.openai.com,203.0.113.10,198.51.100.0/24,2001:db8::/32" {
		t.Fatalf("list: %s", got)
	}
	for _, bad := range []string{"a b", "-x.com", "a.*.com", "10.0.0.0/33", "1.2.3.4/x"} {
		if _, err := parseHostRules([]string{bad}); err == nil {
			t.Errorf("%q should be rejected", bad)
		}
	}
	var nilRules *hostRules
	if nilRules.enabled() || mustRules(t, "").enabled() || nilRules.match("a.com") || nilRules.covers("a.com") || len(nilRules.list()) != 0 {
		t.Fatal("empty rules must be disabled")
	}
}

func TestHostRulesMatchAndCovers(t *testing.T) {
	r := mustRules(t, "github.com,*.github.com,203.0.113.10,198.51.100.0/24,2001:db8::/32")
	for host, want := range map[string]bool{
		"github.com": true, "api.github.com": true, "a.b.github.com": true, "evilgithub.com": false,
		"203.0.113.10": true, "203.0.113.11": false, "198.51.100.200": true, "198.51.101.1": false,
		"2001:db8::1": true, "example.com": false,
	} {
		if got := r.match(host); got != want {
			t.Errorf("match(%q) = %v, want %v", host, got, want)
		}
	}
	for domain, want := range map[string]bool{
		"api.github.com": true, "*.github.com": true, "*.api.github.com": true, "github.com": true,
		"*.com": false, "*": false, "example.com": false, "198.51.100.9": true, "198.51.99.9": false,
	} {
		if got := r.covers(domain); got != want {
			t.Errorf("covers(%q) = %v, want %v", domain, got, want)
		}
	}
	star := mustRules(t, "*")
	if !star.covers("*") || !star.covers("*.x.com") || !star.match("1.2.3.4") {
		t.Fatal("* covers everything")
	}
	// 只有 *.github.com 时不包括 github.com 本身
	sub := mustRules(t, "*.github.com")
	if sub.covers("github.com") || !sub.covers("*.github.com") {
		t.Fatal("*.github.com must not cover github.com")
	}
}

func TestGrantWithinApprovableRange(t *testing.T) {
	e := newTestEnv(t)
	cfg := e.m.cfg
	cfg.Network = "proxy"
	cfg.EgressGrantTTL, cfg.EgressGrantMaxTTL = time.Hour, time.Hour
	cfg.EgressApprovable = mustRules(t, "*.github.com,203.0.113.0/24")

	_, out := e.do(t, "GET", "/v1/egress", "")
	if a := out["approvable"].([]any); len(a) != 2 || a[0] != "*.github.com" || a[1] != "203.0.113.0/24" {
		t.Fatalf("policy approvable: %v", out["approvable"])
	}
	for path, want := range map[string]int{
		"/v1/scopes/u1/egress/api.github.com": CodeOK,
		"/v1/scopes/u1/egress/*.github.com":   CodeOK,
		"/v1/scopes/u1/egress/203.0.113.5":    CodeOK,
		"/v1/scopes/u1/egress/github.com":     CodeNotApprovable,
		"/v1/scopes/u1/egress/example.com":    CodeNotApprovable,
		"/v1/scopes/u1/egress/*":              CodeNotApprovable,
		"/v1/scopes/u1/egress/203.0.114.5":    CodeNotApprovable,
		"/v1/scopes/u1/egress/*.com":          CodeNotApprovable,
		"/v1/scopes/u1/egress/raw.github.com": CodeOK,
	} {
		if code, out := e.do(t, "PUT", path, ""); code != want {
			t.Errorf("PUT %s: got %d %v, want %d", path, code, out, want)
		}
	}
	if !e.m.grantedTo("u1", "api.github.com") || !e.m.grantedTo("u1", "203.0.113.5") {
		t.Fatal("grants should apply")
	}
	// 管理员缩小范围后，超出范围的授权不再生效
	cfg.EgressApprovable = mustRules(t, "203.0.113.0/24")
	if e.m.grantedTo("u1", "api.github.com") || !e.m.grantedTo("u1", "203.0.113.5") {
		t.Fatal("narrowed range")
	}
}
