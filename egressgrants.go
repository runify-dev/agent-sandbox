package main

import (
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"net"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"
)

// 网络授权：在全局白名单之外，允许某个 scope 访问用户批准过的网站。
// 授权由业务后端在用户同意后调用接口写入，不经过 AI；只能授权 SANDBOX_EGRESS_APPROVABLE 范围内的地址。
// 代理按请求的来源 IP 找到容器所属的 scope，再看这个 scope 有没有对应的授权。

const (
	egressFileName = "egress.json"
	maxGrants      = 100
	wildcardTTL    = 24 * time.Hour // 授权 *（所有网站）时的默认有效期上限
)

// 域名：可选的 "*." 前缀加普通域名；单独的 "*"、IP 和网段另外处理
var domainPattern = regexp.MustCompile(`^(\*\.)?([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)*[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?$`)

type egressGrant struct {
	CreatedAt time.Time `json:"created_at"`
	ExpiresAt time.Time `json:"expires_at"`
}

type egressStore struct {
	Grants map[string]*egressGrant `json:"grants"`
}

func registerEgressRoutes(mux *http.ServeMux, cfg *Config, m *Manager) {
	mux.Handle("GET /v1/egress", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		writeOK(w, currentEgressPolicy(cfg))
	})))
	mux.Handle("PUT /v1/scopes/{scope}/egress/{domain}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handlePutGrant(m, w, r)
	})))
	mux.Handle("PUT /v1/scopes/{scope}/egress", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handlePutGrants(m, w, r)
	})))
	mux.Handle("GET /v1/scopes/{scope}/egress", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleListGrants(m, w, r)
	})))
	mux.Handle("DELETE /v1/scopes/{scope}/egress/{domain}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleDeleteGrant(m, w, r)
	})))
}

// normalizeDomain 统一小写、去掉末尾的点，校验格式：*、*.example.com、example.com 或 IP
func normalizeDomain(d string) (string, bool) {
	d = strings.TrimSuffix(strings.ToLower(strings.TrimSpace(d)), ".")
	if d == "*" || net.ParseIP(d) != nil {
		return d, true
	}
	return d, len(d) <= 253 && domainPattern.MatchString(d)
}

// normalizeTarget 在 normalizeDomain 的基础上支持 IP 网段，网段统一成 203.0.113.0/24 这样的写法
func normalizeTarget(d string) (string, bool) {
	d = strings.TrimSpace(d)
	if strings.Contains(d, "/") {
		_, n, err := net.ParseCIDR(d)
		if err != nil {
			return d, false
		}
		return n.String(), true
	}
	return normalizeDomain(d)
}

const invalidTargetMsg = "invalid domain %q: use example.com, *.example.com, *, an IP or a CIDR"

func parseGrantTarget(w http.ResponseWriter, r *http.Request) (scope, domain string, ok bool) {
	scope = r.PathValue("scope")
	if !validName(w, "scope", scope, false) {
		return "", "", false
	}
	raw := r.PathValue("domain")
	domain, ok = normalizeTarget(raw)
	if !ok {
		writeErrorData(w, CodeInvalidDomain, fmt.Sprintf(invalidTargetMsg, raw), map[string]string{"domain": raw})
		return "", "", false
	}
	return scope, domain, true
}

// handlePutGrant 授权一个地址：PUT /v1/scopes/{scope}/egress/{domain}，请求体可以为空
func handlePutGrant(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope, domain, ok := parseGrantTarget(w, r)
	if !ok {
		return
	}
	var req struct {
		TTLSeconds *int64 `json:"ttl_seconds"`
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 4<<10))
	if err != nil {
		writeError(w, CodeBodyTooLarge, "request body too large")
		return
	}
	if len(strings.TrimSpace(string(body))) > 0 {
		dec := json.NewDecoder(strings.NewReader(string(body)))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&req); err != nil {
			writeError(w, CodeInvalidBody, "invalid request body: "+err.Error())
			return
		}
	}
	if views, ok := m.addGrants(w, scope, []string{domain}, req.TTLSeconds); ok {
		writeOK(w, views[0])
	}
}

// handlePutGrants 一次授权多个地址：PUT /v1/scopes/{scope}/egress，{"domains": [...], "ttl_seconds": 3600}。
// 全部校验通过才写入，有一个不行就都不写，data.domain 是出错的那一项
func handlePutGrants(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope := r.PathValue("scope")
	if !validName(w, "scope", scope, false) {
		return
	}
	var req struct {
		Domains    []string `json:"domains"`
		TTLSeconds *int64   `json:"ttl_seconds"`
	}
	if !decodeJSON(w, r, 64<<10, &req) {
		return
	}
	if len(req.Domains) == 0 {
		writeError(w, CodeInvalidBody, "invalid request body: domains is required")
		return
	}
	if len(req.Domains) > maxGrants {
		writeError(w, CodeTooManyGrants, fmt.Sprintf("too many grants (max %d per scope)", maxGrants))
		return
	}
	var domains []string
	for _, raw := range req.Domains {
		d, ok := normalizeTarget(raw)
		if !ok {
			writeErrorData(w, CodeInvalidDomain, fmt.Sprintf(invalidTargetMsg, raw), map[string]string{"domain": raw})
			return
		}
		if !slices.Contains(domains, d) {
			domains = append(domains, d)
		}
	}
	if views, ok := m.addGrants(w, scope, domains, req.TTLSeconds); ok {
		writeOK(w, struct {
			Grants []grantView `json:"grants"`
		}{views})
	}
}

// addGrants 校验并写入授权，出错时已经写好了响应
func (m *Manager) addGrants(w http.ResponseWriter, scope string, domains []string, ttlSeconds *int64) ([]grantView, bool) {
	approvable := m.cfg.EgressApprovable
	if !approvable.enabled() {
		writeError(w, CodeEgressApprovalOff, "user approval is disabled (SANDBOX_EGRESS_APPROVABLE is empty); ask an administrator to add the site to SANDBOX_EGRESS_ALLOWLIST")
		return nil, false
	}
	for _, d := range domains {
		if !approvable.covers(d) {
			writeErrorData(w, CodeNotApprovable, d+" is not within SANDBOX_EGRESS_APPROVABLE; ask an administrator to allow it", map[string]string{"domain": d})
			return nil, false
		}
	}
	if ttlSeconds != nil && *ttlSeconds < 0 {
		writeError(w, CodeInvalidTTL, "ttl_seconds must be >= 0 (0 means the default)")
		return nil, false
	}
	ttlFor := func(domain string) time.Duration {
		if ttlSeconds != nil && *ttlSeconds > 0 {
			return time.Duration(min(*ttlSeconds, int64(m.cfg.EgressGrantMaxTTL/time.Second))) * time.Second
		}
		if domain == "*" {
			return min(m.cfg.EgressGrantTTL, wildcardTTL)
		}
		return m.cfg.EgressGrantTTL
	}

	defer lockFile("egress\x00" + scope)()
	store, err := m.loadEgress(scope)
	if err != nil {
		writeAPIError(w, err, CodeInternal)
		return nil, false
	}
	now := time.Now().UTC().Truncate(time.Second)
	pruneGrants(store, now)
	added := 0
	for _, d := range domains {
		if _, exists := store.Grants[d]; !exists {
			added++
		}
	}
	if len(store.Grants)+added > maxGrants {
		writeError(w, CodeTooManyGrants, fmt.Sprintf("too many grants (max %d per scope, %d in use)", maxGrants, len(store.Grants)))
		return nil, false
	}
	views := make([]grantView, 0, len(domains))
	for _, d := range domains {
		g := &egressGrant{CreatedAt: now, ExpiresAt: now.Add(ttlFor(d))}
		store.Grants[d] = g
		views = append(views, newGrantView(d, g))
	}
	if err := m.saveEgress(scope, store); err != nil {
		writeAPIError(w, err, CodeInternal)
		return nil, false
	}
	return views, true
}

func handleListGrants(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope := r.PathValue("scope")
	if !validName(w, "scope", scope, false) {
		return
	}
	store, err := m.loadEgress(scope)
	if err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	pruneGrants(store, time.Now())
	grants := make([]grantView, 0, len(store.Grants))
	for _, d := range slices.Sorted(maps.Keys(store.Grants)) {
		grants = append(grants, newGrantView(d, store.Grants[d]))
	}
	p := currentEgressPolicy(m.cfg)
	writeOK(w, scopeEgressView{Mode: p.Mode, Allowlist: p.Allowlist, Grants: grants, Approvable: p.Approvable, Ports: p.Ports})
}

func handleDeleteGrant(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope, domain, ok := parseGrantTarget(w, r)
	if !ok {
		return
	}
	defer lockFile("egress\x00" + scope)()
	store, err := m.loadEgress(scope)
	if err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	pruneGrants(store, time.Now())
	if _, exists := store.Grants[domain]; !exists {
		writeError(w, CodeGrantNotFound, "grant not found: "+domain)
		return
	}
	delete(store.Grants, domain)
	if err := m.saveEgress(scope, store); err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	writeOK(w, map[string]string{"status": "deleted"})
}

type grantView struct {
	Domain    string    `json:"domain"`
	CreatedAt time.Time `json:"created_at"`
	ExpiresAt time.Time `json:"expires_at"`
}

// scopeEgressView 是 GET /v1/scopes/{scope}/egress 的返回：这个 scope 能访问 allowlist + grants
type scopeEgressView struct {
	Mode       string      `json:"mode"`
	Allowlist  []string    `json:"allowlist"`
	Grants     []grantView `json:"grants"`
	Approvable []string    `json:"approvable"`
	Ports      []int       `json:"ports"`
}

func newGrantView(domain string, g *egressGrant) grantView {
	return grantView{Domain: domain, CreatedAt: g.CreatedAt, ExpiresAt: g.ExpiresAt}
}

// pruneGrants 去掉已经过期的授权
func pruneGrants(store *egressStore, now time.Time) {
	for d, g := range store.Grants {
		if !now.Before(g.ExpiresAt) {
			delete(store.Grants, d)
		}
	}
}

func (m *Manager) loadEgress(scope string) (*egressStore, error) {
	store := &egressStore{Grants: map[string]*egressGrant{}}
	data, err := m.readScopeConfig(scope, egressFileName)
	if err != nil || data == nil {
		return store, err
	}
	if err := json.Unmarshal(data, store); err != nil {
		return nil, fmt.Errorf("parse %s: %w", egressFileName, err)
	}
	if store.Grants == nil {
		store.Grants = map[string]*egressGrant{}
	}
	return store, nil
}

func (m *Manager) saveEgress(scope string, store *egressStore) error {
	data, err := json.Marshal(store)
	if err != nil {
		return err
	}
	return m.writeScopeConfig(scope, egressFileName, data)
}

// ---------- 代理按来源 IP 识别 scope ----------

// netIndex 记录容器 IP 属于哪个 scope。容器销毁时先删除映射再删除容器，Docker 复用 IP 时不会串到别的 scope
type netIndex struct {
	mu   sync.Mutex
	byIP map[string]string // IP -> scope
	byID map[string]string // 容器 ID -> IP
}

func newNetIndex() *netIndex {
	return &netIndex{byIP: map[string]string{}, byID: map[string]string{}}
}

func (x *netIndex) set(containerID, ip, scope string) {
	if x == nil || ip == "" {
		return
	}
	x.mu.Lock()
	defer x.mu.Unlock()
	if old, ok := x.byID[containerID]; ok && old != ip {
		delete(x.byIP, old)
	}
	x.byID[containerID] = ip
	x.byIP[ip] = scope
}

func (x *netIndex) remove(containerID string) {
	if x == nil {
		return
	}
	x.mu.Lock()
	defer x.mu.Unlock()
	if ip, ok := x.byID[containerID]; ok {
		delete(x.byIP, ip)
		delete(x.byID, containerID)
	}
}

func (x *netIndex) scope(ip string) string {
	if x == nil {
		return ""
	}
	x.mu.Lock()
	defer x.mu.Unlock()
	return x.byIP[ip]
}

// egressScopes 是代理需要的两个查询，由 Manager 实现
type egressScopes interface {
	scopeOfIP(ip string) string
	grantedTo(scope, host string) bool
}

func (m *Manager) scopeOfIP(ip string) string { return m.netIndex.scope(ip) }

// grantedTo 判断 scope 是否有访问 host 的有效授权；授权的匹配规则和全局白名单一样。
// 管理员缩小 SANDBOX_EGRESS_APPROVABLE 后，超出新范围的授权不再生效（数据保留）
func (m *Manager) grantedTo(scope, host string) bool {
	approvable := m.cfg.EgressApprovable
	if scope == "" || !approvable.enabled() {
		return false
	}
	store, err := m.loadEgress(scope)
	if err != nil {
		return false
	}
	pruneGrants(store, time.Now())
	var active []string
	for d := range store.Grants {
		if approvable.covers(d) {
			active = append(active, d)
		}
	}
	rules, err := parseHostRules(active)
	return err == nil && rules.match(host)
}
