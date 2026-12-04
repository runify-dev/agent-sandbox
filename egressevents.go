package main

import (
	"fmt"
	"sync"
)

// 代理拦截了沙箱里程序的网络请求时，程序看到的报错五花八门（requests 的 ProxyError、curl 的
// "CONNECT tunnel failed, response 403"），而且经常被脚本自己吞掉或者淹没在调用栈里。
// 所以代理按来源 IP 记下拦截事件，exec 执行期间收集这个容器的事件，放进返回结果的
// needs_user_action，调用方和模型不用解析输出也能知道哪些地址被拦了、为什么。

const maxUserActions = 20 // 一次 exec 最多返回的条数

// userAction 是需要用户（或管理员）处理才能继续的操作
type userAction struct {
	Type       string `json:"type"`       // 目前只有 egress
	Code       int    `json:"code"`       // 5000x，见 response.go
	Message    string `json:"message"`    // 写给模型和人看的说明
	Host       string `json:"host"`       // 被拦截的域名或 IP
	Port       int    `json:"port"`       // 被拦截的端口
	Approvable bool   `json:"approvable"` // 用户能否自己批准：目标在 SANDBOX_EGRESS_APPROVABLE 范围内，且认得出请求来自哪个 scope
}

// actionCollector 收集一次 exec 期间的事件，按 code + host + port 去重
type actionCollector struct {
	mu    sync.Mutex
	items []userAction
	seen  map[string]bool
}

func (c *actionCollector) add(a userAction) {
	c.mu.Lock()
	defer c.mu.Unlock()
	key := fmt.Sprintf("%d\x00%s\x00%d", a.Code, a.Host, a.Port)
	if c.seen[key] || len(c.items) >= maxUserActions {
		return
	}
	if c.seen == nil {
		c.seen = map[string]bool{}
	}
	c.seen[key] = true
	c.items = append(c.items, a)
}

func (c *actionCollector) list() []userAction {
	c.mu.Lock()
	defer c.mu.Unlock()
	return append([]userAction(nil), c.items...)
}

// egressMonitor 把代理的拦截事件分发给正在执行的 exec。没有 exec 在等的事件直接丢弃，不保存
type egressMonitor struct {
	mu       sync.Mutex
	watchers map[string]map[*actionCollector]struct{} // 容器 IP -> 正在执行的 exec
}

func newEgressMonitor() *egressMonitor {
	return &egressMonitor{watchers: map[string]map[*actionCollector]struct{}{}}
}

// watch 开始收集来自 ip 的事件，执行结束后调用 stop。monitor 为 nil 或 ip 为空时什么也不收集
func (m *egressMonitor) watch(ip string) (c *actionCollector, stop func()) {
	c = &actionCollector{}
	if m == nil || ip == "" {
		return c, func() {}
	}
	m.mu.Lock()
	if m.watchers[ip] == nil {
		m.watchers[ip] = map[*actionCollector]struct{}{}
	}
	m.watchers[ip][c] = struct{}{}
	m.mu.Unlock()
	return c, func() {
		m.mu.Lock()
		delete(m.watchers[ip], c)
		if len(m.watchers[ip]) == 0 {
			delete(m.watchers, ip)
		}
		m.mu.Unlock()
	}
}

// report 记录一次来自 ip 的拦截，同一个容器里同时有多个 exec 时都会收到
func (m *egressMonitor) report(ip string, a userAction) {
	if m == nil || ip == "" {
		return
	}
	m.mu.Lock()
	cs := make([]*actionCollector, 0, len(m.watchers[ip]))
	for c := range m.watchers[ip] {
		cs = append(cs, c)
	}
	m.mu.Unlock()
	for _, c := range cs {
		c.add(a)
	}
}
