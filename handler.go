package main

import (
	"crypto/subtle"
	"errors"
	"log/slog"
	"net/http"
	"regexp"
	"strings"
)

// scope 和 session 只允许字母数字、下划线、短横线，杜绝 ../ 之类的路径穿越
var namePattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`)

// validName 校验 scope / session，session 允许为空
func validName(w http.ResponseWriter, field, value string, optional bool) bool {
	if (optional && value == "") || namePattern.MatchString(value) {
		return true
	}
	code := CodeInvalidScope
	if field == "session" {
		code = CodeInvalidSession
	}
	writeError(w, code, "invalid "+field)
	return false
}

func newHandler(cfg *Config, m *Manager) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		writeOK(w, map[string]string{"status": "ok"})
	})
	// 其余路径（包括方法不对）也返回统一格式，而不是 ServeMux 默认的纯文本 404 / 405
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		writeError(w, CodeRouteNotFound, "no such endpoint: "+r.Method+" "+r.URL.Path)
	})
	mux.Handle("POST /v1/exec", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleExec(cfg, m, w, r)
	})))
	// 销毁整个 scope 的容器，?purge=true 时同时删除 scope 的全部数据
	mux.Handle("DELETE /v1/scopes/{scope}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleRemove(m, w, r)
	})))
	// 销毁某次对话的容器，?purge=true 时同时删除这个对话的目录
	mux.Handle("DELETE /v1/scopes/{scope}/sessions/{session}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleRemove(m, w, r)
	})))
	registerFileRoutes(mux, cfg, m)
	registerEnvRoutes(mux, cfg, m)
	// 网络策略和网络授权，见 egress.go、egressgrants.go
	registerEgressRoutes(mux, cfg, m)
	return rejectNetworks(m.egressNets, mux)
}

// requireKey 校验 X-API-Key 或 Authorization: Bearer <key>
func requireKey(cfg *Config, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		key := r.Header.Get("X-API-Key")
		if key == "" {
			key = strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
		}
		if subtle.ConstantTimeCompare([]byte(key), []byte(cfg.APIKey)) != 1 {
			writeError(w, CodeUnauthorized, "invalid api key")
			return
		}
		next.ServeHTTP(w, r)
	})
}

func handleExec(cfg *Config, m *Manager, w http.ResponseWriter, r *http.Request) {
	var req ExecRequest
	if !decodeJSON(w, r, 10<<20, &req) {
		return
	}
	if !validName(w, "scope", req.Scope, false) || !validName(w, "session", req.Session, true) {
		return
	}
	if _, ok := interpreters[req.Language]; !ok {
		writeError(w, CodeInvalidLanguage, "language must be one of: python, node, bash")
		return
	}
	if req.Code == "" {
		writeError(w, CodeCodeRequired, "code is required")
		return
	}
	if req.Timeout <= 0 {
		req.Timeout = cfg.DefaultTimeout
	}
	req.Timeout = min(req.Timeout, cfg.MaxTimeout)
	for k := range req.Env {
		if k == "" || strings.ContainsAny(k, "=\x00") {
			writeError(w, CodeInvalidEnvName, "invalid env name: "+k)
			return
		}
		if reservedEnvName(k) {
			writeError(w, CodeReservedEnvName, "env name is reserved: "+k)
			return
		}
	}

	res, err := m.Exec(r.Context(), &req)
	if err != nil {
		if errors.Is(err, ErrTooManySandboxes) {
			writeError(w, CodeTooManySandboxes, err.Error())
			return
		}
		if ae := (*apiError)(nil); errors.As(err, &ae) && ae.code == CodeRepeatedExec {
			writeError(w, ae.code, ae.msg) // 模型在重复同一条命令，不是服务出错，不记错误日志
			return
		}
		slog.Error("exec failed", "scope", req.Scope, "session", req.Session, "error", err)
		writeAPIError(w, err, CodeSandboxError) // secret 读取失败时是 4000x，其余是 Docker 错误
		return
	}
	writeOK(w, res)
}

func handleRemove(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope, session := r.PathValue("scope"), r.PathValue("session")
	if !validName(w, "scope", scope, false) || !validName(w, "session", session, true) {
		return
	}
	if err := m.Remove(scope, session, r.URL.Query().Get("purge") == "true"); err != nil {
		if errors.Is(err, ErrSandboxBusy) {
			writeError(w, CodeSandboxBusy, err.Error())
			return
		}
		writeError(w, CodeSandboxError, err.Error())
		return
	}
	writeOK(w, map[string]string{"status": "removed"})
}
