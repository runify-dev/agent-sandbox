package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// 沙箱容器只接入一个 internal 网络，唯一的出口是这个代理：
// 只放行白名单里的域名和端口，并在真正建立连接时校验目标 IP，
// 即使白名单域名被解析到内网地址（DNS rebinding）也无法访问内网。

// 默认禁止访问的地址段：内网、回环、链路本地（含云厂商元数据 169.254.169.254）、组播、保留地址
var blockedNets = mustParseCIDRs(
	"0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
	"172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/4", "240.0.0.0/4",
	"::/128", "::1/128", "fc00::/7", "fe80::/10", "ff00::/8",
)

// errBlockedAddr 表示目标 IP 落在禁止访问的地址段
var errBlockedAddr = errors.New("private or reserved address")

// hop-by-hop 头只在一跳内有效，转发 HTTP 请求时要去掉
var hopHeaders = []string{
	"Connection", "Proxy-Connection", "Keep-Alive", "Proxy-Authenticate", "Proxy-Authorization",
	"Te", "Trailer", "Transfer-Encoding", "Upgrade",
}

type egressProxy struct {
	events      *egressMonitor // 记录拦截事件，exec 返回时放进 needs_user_action；可以为 nil
	scopes      egressScopes   // 按来源 IP 找 scope、查 scope 的网络授权；可以为 nil
	approvable  *hostRules     // SANDBOX_EGRESS_APPROVABLE
	allowlist   []string
	ports       map[string]bool
	privateNets []*net.IPNet // 白名单里允许访问的内网地址段，比如内部 PyPI 镜像
	dialer      *net.Dialer
	transport   *http.Transport
}

func newEgressProxy(cfg *Config, events *egressMonitor, scopes egressScopes) *egressProxy {
	p := &egressProxy{events: events, scopes: scopes, approvable: cfg.EgressApprovable, allowlist: cfg.EgressAllowlist, ports: cfg.EgressPorts, privateNets: cfg.EgressPrivateNets}
	p.dialer = &net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second, Control: p.checkDialAddr}
	p.transport = &http.Transport{
		DialContext:           p.dialer.DialContext,
		MaxIdleConns:          100,
		IdleConnTimeout:       90 * time.Second,
		ResponseHeaderTimeout: 60 * time.Second,
	}
	return p
}

func (p *egressProxy) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	switch {
	case r.Method == http.MethodConnect:
		p.handleConnect(w, r)
	case r.URL.IsAbs() && r.URL.Scheme == "http":
		p.handleHTTP(w, r)
	default:
		p.fail(w, r, &egressDenial{code: CodeEgressBadRequest, msg: "only proxy requests are supported"}, false)
	}
}

// egressDenial 是代理拒绝或者连不上目标的原因，code 见 response.go 的 5000x
type egressDenial struct {
	code       int
	host       string
	port       int
	msg        string
	approvable bool // 用户能否自己批准，见 checkAccess
}

func (d *egressDenial) Error() string { return d.msg }

// splitTarget 拆出小写的域名和端口
func splitTarget(hostport, defaultPort string) (string, string) {
	host, port, err := net.SplitHostPort(hostport)
	if err != nil {
		host, port = hostport, defaultPort
	}
	return strings.TrimSuffix(strings.ToLower(host), "."), port
}

// checkTarget 校验 host:port 是否在白名单内，不通过时返回 *egressDenial
func (p *egressProxy) checkTarget(hostport, defaultPort string) error {
	host, port := splitTarget(hostport, defaultPort)
	portNum, _ := strconv.Atoi(port)
	if !p.ports[port] {
		return &egressDenial{code: CodeEgressPortDenied, host: host, port: portNum, msg: fmt.Sprintf(
			"port %s is not allowed (SANDBOX_EGRESS_PORTS); do not retry, tell the user an administrator must allow %s:%s", port, host, port)}
	}
	if !matchAllowlist(host, p.allowlist) {
		return &egressDenial{code: CodeEgressHostDenied, host: host, port: portNum, msg: fmt.Sprintf(
			"host %s is not in allowlist (SANDBOX_EGRESS_ALLOWLIST); do not retry, tell the user an administrator must allow %s", host, host)}
	}
	return nil
}

// checkAccess 在全局白名单之外再看请求来源所属 scope 的网络授权。
// 不在白名单也没有授权时，如果认得出 scope、目标又在 SANDBOX_EGRESS_APPROVABLE 范围内，
// 拦截事件标记为 approvable，业务后端可以问用户是否允许
func (p *egressProxy) checkAccess(r *http.Request, hostport, defaultPort string) *egressDenial {
	err := p.checkTarget(hostport, defaultPort)
	if err == nil {
		return nil
	}
	d := err.(*egressDenial)
	if d.code != CodeEgressHostDenied || p.scopes == nil {
		return d
	}
	client, _, _ := net.SplitHostPort(r.RemoteAddr)
	scope := p.scopes.scopeOfIP(client)
	if p.scopes.grantedTo(scope, d.host) {
		return nil
	}
	switch {
	case scope != "" && p.approvable.match(d.host):
		d.approvable = true
		d.msg = fmt.Sprintf("host %s is not in allowlist and has not been approved; do not retry, tell the user that %s needs to be allowed", d.host, d.host)
	case p.approvable.enabled():
		d.msg = fmt.Sprintf("host %s is not in allowlist and cannot be approved by the user (not in SANDBOX_EGRESS_APPROVABLE); do not retry, tell the user an administrator must allow %s", d.host, d.host)
	}
	return d
}

// dialDenial 把连接目标时的错误转成 egressDenial：解析到内网地址是 50003，其他是 50004
func dialDenial(hostport, defaultPort string, err error) *egressDenial {
	host, port := splitTarget(hostport, defaultPort)
	portNum, _ := strconv.Atoi(port)
	if errors.Is(err, errBlockedAddr) {
		dest := "a private or reserved address"
		var oe *net.OpError
		if errors.As(err, &oe) && oe.Addr != nil {
			if ip, _, e := net.SplitHostPort(oe.Addr.String()); e == nil {
				dest = ip + ", a private or reserved address"
			}
		}
		return &egressDenial{code: CodeEgressAddrDenied, host: host, port: portNum, msg: fmt.Sprintf(
			"host %s resolves to %s, which sandboxes cannot reach", host, dest)}
	}
	return &egressDenial{code: CodeEgressUpstream, host: host, port: portNum, msg: fmt.Sprintf("cannot connect to %s:%s: %v", host, port, err)}
}

// checkDialAddr 在 connect 之前校验实际要连接的 IP
func (p *egressProxy) checkDialAddr(_, address string, _ syscall.RawConn) error {
	host, _, err := net.SplitHostPort(address)
	if err != nil {
		return err
	}
	ip := net.ParseIP(host)
	if ip == nil {
		return fmt.Errorf("invalid address %s", address)
	}
	for _, n := range p.privateNets {
		if n.Contains(ip) {
			return nil
		}
	}
	for _, n := range blockedNets {
		if n.Contains(ip) {
			return fmt.Errorf("destination %s is a %w", ip, errBlockedAddr)
		}
	}
	return nil
}

// fail 把错误返回给沙箱里的程序，被白名单拦截时（5000x 中除 50004、50005 外）同时记录事件。
//
// HTTPS 走 CONNECT，客户端基本只显示状态行，看不到响应体，所以把错误码和原因写进状态行的
// reason phrase，比如 Python requests 会报 "Tunnel connection failed: 403 sandbox egress denied [50001]: ..."。
// 普通 HTTP 请求返回和 API 一样格式的 JSON。两种响应都带 X-Sandbox-Code 头。
func (p *egressProxy) fail(w http.ResponseWriter, r *http.Request, d *egressDenial, tunnel bool) {
	status, kind := http.StatusForbidden, "denied"
	switch d.code {
	case CodeEgressUpstream:
		status, kind = http.StatusBadGateway, "error"
	case CodeEgressBadRequest:
		status, kind = http.StatusBadRequest, "error"
	}
	text := fmt.Sprintf("sandbox egress %s [%d]: %s", kind, d.code, d.msg)
	slog.Warn("egress "+kind, "client", r.RemoteAddr, "host", d.host, "port", d.port, "code", d.code, "reason", d.msg)
	if status == http.StatusForbidden {
		client, _, _ := net.SplitHostPort(r.RemoteAddr)
		p.events.report(client, userAction{Type: "egress", Code: d.code, Message: d.msg, Host: d.host, Port: d.port, Approvable: d.approvable})
	}

	body, _ := json.Marshal(response{Code: d.code, Message: text, Data: map[string]any{"host": d.host, "port": d.port}})
	if tunnel {
		if hj, ok := w.(http.Hijacker); ok {
			if conn, buf, err := hj.Hijack(); err == nil {
				// net/http 不能自定义 reason phrase，只能自己写状态行
				fmt.Fprintf(buf, "HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nX-Sandbox-Code: %d\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s",
					status, reasonPhrase(text), d.code, len(body), body)
				_ = buf.Flush()
				_ = conn.Close()
				return
			}
		}
	}
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("X-Sandbox-Code", strconv.Itoa(d.code))
	w.WriteHeader(status)
	_, _ = w.Write(body)
}

// reasonPhrase 只保留可打印的 ASCII，避免换行等字符破坏状态行
func reasonPhrase(s string) string {
	b := []byte(s)
	for i, c := range b {
		if c < 0x20 || c > 0x7e {
			b[i] = '?'
		}
	}
	if len(b) > 400 {
		b = append(b[:397], "..."...)
	}
	return string(b)
}

func (p *egressProxy) handleConnect(w http.ResponseWriter, r *http.Request) {
	target := r.Host
	if d := p.checkAccess(r, target, "443"); d != nil {
		p.fail(w, r, d, true)
		return
	}
	upstream, err := p.dialer.DialContext(r.Context(), "tcp", target)
	if err != nil {
		p.fail(w, r, dialDenial(target, "443", err), true)
		return
	}
	hj, ok := w.(http.Hijacker)
	if !ok {
		upstream.Close()
		http.Error(w, "hijack not supported", http.StatusInternalServerError)
		return
	}
	client, buf, err := hj.Hijack()
	if err != nil {
		upstream.Close()
		return
	}
	if _, err := client.Write([]byte("HTTP/1.1 200 Connection Established\r\n\r\n")); err != nil {
		client.Close()
		upstream.Close()
		return
	}
	// 客户端可能已经提前发出了 TLS ClientHello，先把缓冲里的数据转给上游
	if n := buf.Reader.Buffered(); n > 0 {
		pending, _ := buf.Reader.Peek(n)
		if _, err := upstream.Write(pending); err != nil {
			client.Close()
			upstream.Close()
			return
		}
	}
	done := make(chan struct{}, 2)
	go func() { copyHalf(upstream, client); done <- struct{}{} }()
	go func() { copyHalf(client, upstream); done <- struct{}{} }()
	<-done
	<-done
	client.Close()
	upstream.Close()
}

// copyHalf 把 src 拷到 dst，src 读完后只关闭 dst 的写方向，另一个方向继续传输
func copyHalf(dst, src net.Conn) {
	_, _ = io.Copy(dst, src)
	if tc, ok := dst.(interface{ CloseWrite() error }); ok {
		_ = tc.CloseWrite()
	} else {
		_ = dst.Close()
	}
}

func (p *egressProxy) handleHTTP(w http.ResponseWriter, r *http.Request) {
	target := r.URL.Host
	if d := p.checkAccess(r, target, "80"); d != nil {
		p.fail(w, r, d, false)
		return
	}
	out := r.Clone(r.Context())
	out.RequestURI = ""
	for _, h := range hopHeaders {
		out.Header.Del(h)
	}
	resp, err := p.transport.RoundTrip(out)
	if err != nil {
		p.fail(w, r, dialDenial(target, "80", err), false)
		return
	}
	defer resp.Body.Close()
	for _, h := range hopHeaders {
		resp.Header.Del(h)
	}
	for k, vs := range resp.Header {
		for _, v := range vs {
			w.Header().Add(k, v)
		}
	}
	w.WriteHeader(resp.StatusCode)
	_, _ = io.Copy(w, resp.Body)
}

// matchAllowlist：精确匹配域名或 IP；"*.example.com" 匹配所有子域名（不含 example.com 本身）
// 单独一个 "*" 放行所有域名，但内网地址和端口限制仍然生效（见 checkDialAddr、checkTarget）
func matchAllowlist(host string, allowlist []string) bool {
	for _, entry := range allowlist {
		if entry == "*" {
			return true
		}
		if suffix, ok := strings.CutPrefix(entry, "*"); ok && strings.HasPrefix(suffix, ".") {
			if strings.HasSuffix(host, suffix) {
				return true
			}
		} else if host == entry {
			return true
		}
	}
	return false
}

// rejectNetworks 拒绝来自沙箱网络的 API 请求：沙箱容器能连到服务所在的 internal 网络，不能让它调用管理接口
func rejectNetworks(nets []*net.IPNet, next http.Handler) http.Handler {
	if len(nets) == 0 {
		return next
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		host, _, _ := net.SplitHostPort(r.RemoteAddr)
		if ip := net.ParseIP(host); ip != nil {
			for _, n := range nets {
				if n.Contains(ip) {
					writeError(w, CodeForbidden, "forbidden")
					return
				}
			}
		}
		next.ServeHTTP(w, r)
	})
}

func mustParseCIDRs(cidrs ...string) []*net.IPNet {
	nets := make([]*net.IPNet, 0, len(cidrs))
	for _, c := range cidrs {
		_, n, err := net.ParseCIDR(c)
		if err != nil {
			panic(err)
		}
		nets = append(nets, n)
	}
	return nets
}

// egressPolicy 是 GET /v1/egress 返回的网络策略，给业务后端和模型查询沙箱能访问哪些网站。
// 不返回 SANDBOX_EGRESS_PRIVATE_CIDRS：放行的内网地址段属于内部网络信息
type egressPolicy struct {
	// proxy：只能访问白名单；none：完全断网；unrestricted：直接使用 Docker 网络，不做限制
	Mode       string         `json:"mode"`
	Allowlist  []string       `json:"allowlist"`  // 所有 scope 都能直接访问的域名，写法见 matchAllowlist
	Approvable []string       `json:"approvable"` // 用户可以自己批准开通的范围（SANDBOX_EGRESS_APPROVABLE），[] 表示不能批准
	Ports      []int          `json:"ports"`      // 允许访问的端口
	Presets    []egressPreset `json:"presets"`    // 管理员配置的一组域名（比如 GitHub），还没有实现，目前为空
}

type egressPreset struct {
	Name    string   `json:"name"`
	Domains []string `json:"domains"`
}

func currentEgressPolicy(cfg *Config) egressPolicy {
	p := egressPolicy{Allowlist: []string{}, Approvable: []string{}, Ports: []int{}, Presets: []egressPreset{}}
	switch cfg.Network {
	case "proxy":
		p.Mode = "proxy"
		p.Allowlist = append(p.Allowlist, cfg.EgressAllowlist...)
		for port, ok := range cfg.EgressPorts {
			if n, err := strconv.Atoi(port); ok && err == nil {
				p.Ports = append(p.Ports, n)
			}
		}
		slices.Sort(p.Ports)
		p.Approvable = cfg.EgressApprovable.list()
	case "none", "":
		p.Mode = "none"
	default:
		p.Mode = "unrestricted"
	}
	return p
}
