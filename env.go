package main

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"time"
)

// scope 级环境变量：用户通过接口配置、长期保存，每次 exec 时由服务注入（见 docs/auth-api.md）。
//   - PUT    /v1/scopes/{scope}/env/{name}  {"value": "...", "secret": false}
//   - GET    /v1/scopes/{scope}/env
//   - DELETE /v1/scopes/{scope}/env/{name}
//
// 保存在 <DataRoot>/<scope>/config/env.json，这个目录不挂进容器。
// secret 的值用 SANDBOX_SECRET_KEY 做 AES-256-GCM 加密，查询时只返回掩码，exec 等接口的输出里出现原值时替换成 ***。

const (
	maxEnvVars     = 100      // 每个 scope 最多的变量数
	maxEnvValue    = 64 << 10 // 单个值的最大字节数
	envFileName    = "env.json"
	envCipherLabel = "agent-sandbox/env/v1"
)

var envNamePattern = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]{0,127}$`)

// 系统自己设置的变量，exec 的 env 和 scope env 都不能设置
var reservedEnvNames = map[string]bool{
	"PATH": true, "HOME": true, "USER": true, "LOGNAME": true, "SHELL": true, "PWD": true, "HOSTNAME": true,
	"NODE_USE_ENV_PROXY": true, "PYTHONUSERBASE": true,
	"GIT_CONFIG_GLOBAL": true, "GIT_CONFIG_SYSTEM": true, "GIT_CONFIG_NOSYSTEM": true,
	"GIT_ASKPASS": true, "GIT_SSH": true, "GIT_SSH_COMMAND": true, "SSH_AUTH_SOCK": true,
}

// 代理变量大小写都有程序在读，不区分大小写
var reservedEnvNamesFold = []string{"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"}

var reservedEnvPrefixes = []string{"LD_", "SANDBOX_"}

func reservedEnvName(name string) bool {
	if reservedEnvNames[name] {
		return true
	}
	for _, n := range reservedEnvNamesFold {
		if strings.EqualFold(name, n) {
			return true
		}
	}
	for _, p := range reservedEnvPrefixes {
		if strings.HasPrefix(name, p) {
			return true
		}
	}
	return false
}

var errNoSecretKey = &apiError{CodeSecretKeyMissing, "SANDBOX_SECRET_KEY is not configured, secret env vars are unavailable"}

type envVar struct {
	Value     string    `json:"value,omitempty"`  // secret 为 false 时的明文
	Cipher    string    `json:"cipher,omitempty"` // secret 为 true 时的密文：base64(nonce || ciphertext)
	Hint      string    `json:"hint,omitempty"`   // secret 的掩码，用于界面显示
	Secret    bool      `json:"secret"`
	UpdatedAt time.Time `json:"updated_at"`
}

type envStore struct {
	Vars map[string]*envVar `json:"vars"`
}

func registerEnvRoutes(mux *http.ServeMux, cfg *Config, m *Manager) {
	mux.Handle("PUT /v1/scopes/{scope}/env/{name}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handlePutEnv(m, w, r)
	})))
	mux.Handle("GET /v1/scopes/{scope}/env", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleListEnv(m, w, r)
	})))
	mux.Handle("DELETE /v1/scopes/{scope}/env/{name}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleDeleteEnv(m, w, r)
	})))
}

// parseEnvTarget 校验路径里的 scope 和变量名
func parseEnvTarget(w http.ResponseWriter, r *http.Request) (scope, name string, ok bool) {
	scope, name = r.PathValue("scope"), r.PathValue("name")
	if !validName(w, "scope", scope, false) {
		return "", "", false
	}
	if !envNamePattern.MatchString(name) {
		writeError(w, CodeInvalidEnvName, "invalid env name: must match "+envNamePattern.String())
		return "", "", false
	}
	if reservedEnvName(name) {
		writeError(w, CodeReservedEnvName, "env name is reserved: "+name)
		return "", "", false
	}
	return scope, name, true
}

func handlePutEnv(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope, name, ok := parseEnvTarget(w, r)
	if !ok {
		return
	}
	// JSON 转义后可能比原值大很多
	var req struct {
		Value  *string `json:"value"`
		Secret bool    `json:"secret"`
	}
	if !decodeJSON(w, r, 8*maxEnvValue, &req) {
		return
	}
	switch {
	case req.Value == nil:
		writeError(w, CodeEnvValueRequired, "value is required")
		return
	case len(*req.Value) > maxEnvValue:
		writeError(w, CodeEnvValueTooLarge, fmt.Sprintf("value is too large (max %d bytes)", maxEnvValue))
		return
	case strings.ContainsRune(*req.Value, 0):
		writeError(w, CodeEnvValueInvalid, "value must not contain NUL")
		return
	}

	v := &envVar{Secret: req.Secret, UpdatedAt: time.Now().UTC()}
	if req.Secret {
		c, err := m.encryptEnv(scope, name, *req.Value)
		if err != nil {
			writeAPIError(w, err, CodeInternal)
			return
		}
		v.Cipher, v.Hint = c, secretHint(*req.Value)
	} else {
		v.Value = *req.Value
	}

	defer lockFile("env\x00" + scope)()
	store, err := m.loadEnv(scope)
	if err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	if _, exists := store.Vars[name]; !exists && len(store.Vars) >= maxEnvVars {
		writeError(w, CodeTooManyEnvVars, fmt.Sprintf("too many env vars (max %d per scope)", maxEnvVars))
		return
	}
	store.Vars[name] = v
	if err := m.saveEnv(scope, store); err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	writeOK(w, envView(name, v))
}

func handleListEnv(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope := r.PathValue("scope")
	if !validName(w, "scope", scope, false) {
		return
	}
	store, err := m.loadEnv(scope)
	if err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	out := make([]map[string]any, 0, len(store.Vars))
	for _, name := range slices.Sorted(maps.Keys(store.Vars)) {
		out = append(out, envView(name, store.Vars[name]))
	}
	writeOK(w, map[string]any{"env": out})
}

func handleDeleteEnv(m *Manager, w http.ResponseWriter, r *http.Request) {
	scope, name, ok := parseEnvTarget(w, r)
	if !ok {
		return
	}
	defer lockFile("env\x00" + scope)()
	store, err := m.loadEnv(scope)
	if err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	if _, exists := store.Vars[name]; !exists {
		writeError(w, CodeEnvNotFound, "env var not found: "+name)
		return
	}
	delete(store.Vars, name)
	if err := m.saveEnv(scope, store); err != nil {
		writeAPIError(w, err, CodeInternal)
		return
	}
	writeOK(w, map[string]string{"status": "deleted"})
}

func envView(name string, v *envVar) map[string]any {
	out := map[string]any{"name": name, "secret": v.Secret, "updated_at": v.UpdatedAt}
	if v.Secret {
		out["value_hint"] = v.Hint
	} else {
		out["value"] = v.Value
	}
	return out
}

// secretHint 返回界面上显示的掩码，只露出很少的字符
func secretHint(v string) string {
	r := []rune(v)
	switch n := len(r); {
	case n >= 16:
		return string(r[:3]) + "…" + string(r[n-3:])
	case n >= 8:
		return "…" + string(r[n-2:])
	default:
		return "…"
	}
}

// scopeConfigDir 返回 <DataRoot>/<scope>/config，create 为 false 且目录不存在时返回 fs.ErrNotExist
func (m *Manager) scopeConfigDir(scope string, create bool) (string, error) {
	parts := []string{m.cfg.DataRoot, scope, "config"}
	dir := filepath.Join(parts...)
	if create {
		if err := os.MkdirAll(dir, 0o700); err != nil {
			return "", err
		}
	}
	// 和 workspaceDir 一样，数据根目录以下的每一级都必须是真实目录
	for i := 2; i <= len(parts); i++ {
		p := filepath.Join(parts[:i]...)
		fi, err := os.Lstat(p)
		if err != nil {
			return "", err
		}
		if fi.Mode()&os.ModeSymlink != 0 || !fi.IsDir() {
			return "", fmt.Errorf("%s is not a regular directory", p)
		}
	}
	return dir, nil
}

func (m *Manager) loadEnv(scope string) (*envStore, error) {
	store := &envStore{Vars: map[string]*envVar{}}
	data, err := m.readScopeConfig(scope, envFileName)
	if err != nil || data == nil {
		return store, err
	}
	if err := json.Unmarshal(data, store); err != nil {
		return nil, fmt.Errorf("parse %s: %w", envFileName, err)
	}
	if store.Vars == nil {
		store.Vars = map[string]*envVar{}
	}
	return store, nil
}

func (m *Manager) saveEnv(scope string, store *envStore) error {
	data, err := json.Marshal(store)
	if err != nil {
		return err
	}
	return m.writeScopeConfig(scope, envFileName, data)
}

// readScopeConfig 读取 scope 的配置文件，不存在时返回 nil, nil
func (m *Manager) readScopeConfig(scope, name string) ([]byte, error) {
	dir, err := m.scopeConfigDir(scope, false)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(filepath.Join(dir, name))
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	return data, err
}

// writeScopeConfig 先写临时文件再改名，读的一方不需要加锁
func (m *Manager) writeScopeConfig(scope, name string, data []byte) error {
	dir, err := m.scopeConfigDir(scope, true)
	if err != nil {
		return err
	}
	tmp := filepath.Join(dir, ".tmp-"+rand.Text())
	f, err := os.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		return err
	}
	_, werr := f.Write(data)
	serr := f.Sync()
	if err := errors.Join(werr, serr, f.Close()); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	if err := os.Rename(tmp, filepath.Join(dir, name)); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	return nil
}

// scopeEnv 返回要注入 exec 的变量（secret 已解密）和需要在输出里脱敏的 secret 原值
func (m *Manager) scopeEnv(scope string) (map[string]string, []string, error) {
	store, err := m.loadEnv(scope)
	if err != nil {
		return nil, nil, err
	}
	vals := make(map[string]string, len(store.Vars))
	var secrets []string
	for name, v := range store.Vars {
		if !v.Secret {
			vals[name] = v.Value
			continue
		}
		plain, err := m.decryptEnv(scope, name, v.Cipher)
		if err != nil {
			return nil, nil, err
		}
		vals[name] = plain
		secrets = append(secrets, plain)
	}
	return vals, secrets, nil
}

// secretMasker 返回这个 scope 的输出脱敏器
func (m *Manager) secretMasker(scope string) (*masker, error) {
	_, secrets, err := m.scopeEnv(scope)
	if err != nil {
		return nil, err
	}
	return newMasker(secrets), nil
}

func (m *Manager) envAEAD() (cipher.AEAD, error) {
	if len(m.cfg.SecretKey) == 0 {
		return nil, errNoSecretKey
	}
	block, err := aes.NewCipher(m.cfg.SecretKey)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCM(block)
}

// envAAD 把密文和 scope、变量名绑定，防止被复制到别的 scope 或别的变量名下解密
func envAAD(scope, name string) []byte {
	return []byte(envCipherLabel + "\x00" + scope + "\x00" + name)
}

func (m *Manager) encryptEnv(scope, name, value string) (string, error) {
	aead, err := m.envAEAD()
	if err != nil {
		return "", err
	}
	nonce := make([]byte, aead.NonceSize())
	if _, err := rand.Read(nonce); err != nil {
		return "", err
	}
	return base64.StdEncoding.EncodeToString(aead.Seal(nonce, nonce, []byte(value), envAAD(scope, name))), nil
}

func (m *Manager) decryptEnv(scope, name, enc string) (string, error) {
	aead, err := m.envAEAD()
	if err != nil {
		return "", err
	}
	data, err := base64.StdEncoding.DecodeString(enc)
	if err != nil || len(data) < aead.NonceSize() {
		return "", &apiError{CodeSecretDecrypt, "cannot decrypt secret env " + name + " (invalid ciphertext)"}
	}
	plain, err := aead.Open(nil, data[:aead.NonceSize()], data[aead.NonceSize():], envAAD(scope, name))
	if err != nil {
		return "", &apiError{CodeSecretDecrypt, "cannot decrypt secret env " + name + " (wrong SANDBOX_SECRET_KEY?)"}
	}
	return string(plain), nil
}

// execEnv 合并 scope env 和 exec 请求里的 env，同名时以请求为准
func execEnv(scopeVals, reqEnv map[string]string) []string {
	merged := maps.Clone(scopeVals)
	if merged == nil {
		merged = map[string]string{}
	}
	maps.Copy(merged, reqEnv)
	env := make([]string, 0, len(merged))
	for _, k := range slices.Sorted(maps.Keys(merged)) {
		env = append(env, k+"="+merged[k])
	}
	return env
}
