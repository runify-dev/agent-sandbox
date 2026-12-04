package main

import (
	"fmt"
	"net"
	"strings"
)

// hostRules 是 SANDBOX_EGRESS_APPROVABLE：用户可以自己批准开通的范围。
// 写法和白名单一样（*、*.example.com、example.com、单个 IP），另外支持 IP 网段（203.0.113.0/24）。
// 为 nil 或空时不开启用户授权
type hostRules struct {
	names []string     // *、*.example.com、example.com、单个 IP，按 matchAllowlist 匹配
	nets  []*net.IPNet // 网段
	raw   []string     // 规范化后的原始写法，GET /v1/egress 原样返回
}

// parseHostRules 解析逗号分隔后的配置项，有一项不合法就报错
func parseHostRules(items []string) (*hostRules, error) {
	r := &hostRules{}
	for _, item := range items {
		d, ok := normalizeTarget(item)
		switch {
		case !ok && strings.Contains(item, "/"):
			return nil, fmt.Errorf("invalid CIDR %q", item)
		case !ok:
			return nil, fmt.Errorf("invalid entry %q: use *, example.com, *.example.com, an IP or a CIDR", item)
		case strings.Contains(d, "/"):
			_, n, _ := net.ParseCIDR(d)
			r.nets = append(r.nets, n)
		default:
			r.names = append(r.names, d)
		}
		r.raw = append(r.raw, d)
	}
	return r, nil
}

func (r *hostRules) enabled() bool { return r != nil && len(r.raw) > 0 }

// list 返回配置的写法，没有配置时返回空数组
func (r *hostRules) list() []string {
	if r == nil {
		return []string{}
	}
	return append([]string{}, r.raw...)
}

// match 判断请求的目标（域名或 IP）是否在范围内
func (r *hostRules) match(host string) bool {
	if !r.enabled() {
		return false
	}
	if matchAllowlist(host, r.names) {
		return true
	}
	if ip := net.ParseIP(host); ip != nil {
		for _, n := range r.nets {
			if n.Contains(ip) {
				return true
			}
		}
	}
	return false
}

// covers 判断一条授权的写法是否完全落在范围内：
//   - 授权 * 只有范围里有 * 才行
//   - 授权 *.a.com 需要范围里有 * 或者 *.a.com、*.com 这样更大的通配
//   - 授权网段需要范围里有包含整个网段的网段
//   - 授权具体的域名或 IP 按 match 判断
func (r *hostRules) covers(domain string) bool {
	if !r.enabled() {
		return false
	}
	for _, n := range r.names {
		if n == "*" {
			return true
		}
	}
	if domain == "*" {
		return false
	}
	if suffix, ok := strings.CutPrefix(domain, "*."); ok {
		for _, n := range r.names {
			if base, ok := strings.CutPrefix(n, "*."); ok && (suffix == base || strings.HasSuffix(suffix, "."+base)) {
				return true
			}
		}
		return false
	}
	if strings.Contains(domain, "/") {
		_, g, err := net.ParseCIDR(domain)
		if err != nil {
			return false
		}
		gOnes, gBits := g.Mask.Size()
		for _, n := range r.nets {
			ones, bits := n.Mask.Size()
			if bits == gBits && ones <= gOnes && n.Contains(g.IP) {
				return true
			}
		}
		return false
	}
	return r.match(domain)
}
