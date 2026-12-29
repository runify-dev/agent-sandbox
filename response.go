package main

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
)

// 统一响应：HTTP 状态码永远是 200，结果看 body 里的 code，0 表示成功。
//
//	{"code": 0, "message": "ok", "data": {...}}
//	{"code": 30003, "message": "not found", "data": null}
//
// 唯一的例外是下载文件成功时直接返回文件内容（带 Content-Disposition: attachment），
// Range 请求按 HTTP 标准返回 206 / 416。
//
// 错误码按模块分段：1xxxx 通用，2xxxx 执行和沙箱，3xxxx 文件，4xxxx 环境变量。
// 已经发布的错误码不能改含义，只能新增。
const (
	CodeOK = 0

	// 通用
	CodeInternal       = 10000 // 服务内部错误，message 里是原始错误
	CodeUnauthorized   = 10001 // API key 缺失或错误
	CodeInvalidBody    = 10002 // 请求体不是合法 JSON、字段类型不对或包含未知字段
	CodeBodyTooLarge   = 10003 // 请求体超过大小限制
	CodeInvalidScope   = 10004 // scope 格式不对
	CodeInvalidSession = 10005 // session 格式不对
	CodeRouteNotFound  = 10006 // 接口不存在，或者 HTTP 方法不对
	CodeForbidden      = 10007 // 请求来自沙箱网络，不允许调用管理接口

	// 执行和沙箱
	CodeInvalidLanguage  = 20001 // language 不是 python / node / bash
	CodeCodeRequired     = 20002 // code 为空
	CodeTooManySandboxes = 20003 // 活跃容器数达到 SANDBOX_MAX_CONTAINERS
	CodeSandboxBusy      = 20004 // 沙箱正在执行代码，不能销毁
	CodeSandboxError     = 20005 // 创建、执行或销毁容器时 Docker 出错
	CodeRepeatedExec     = 20006 // 同样的代码已经连续多次得到相同输出，不再执行，见 repeat.go

	// 文件
	CodeInvalidPath      = 30001 // 路径包含非法字符
	CodePathRequired     = 30002 // 需要文件路径，传的是根目录
	CodeNotFound         = 30003 // 文件或目录不存在
	CodeIsDirectory      = 30004 // 需要文件，路径是目录
	CodeNotRegularFile   = 30005 // 路径是 FIFO、设备等特殊文件
	CodeIsSymlink        = 30006 // 不能通过符号链接编辑文件
	CodeBinaryFile       = 30007 // 文本接口遇到二进制文件
	CodeNotUTF8          = 30008 // 文本接口遇到非 UTF-8 文件
	CodeFileTooLarge     = 30009 // 上传超过 SANDBOX_MAX_UPLOAD_BYTES，或文本文件超过 10MB
	CodeDeleteRoot       = 30010 // 不能删除工作区根目录
	CodeInvalidLineRange = 30011 // offset / limit 不是正整数
	CodeOffsetOutOfRange = 30012 // offset 超过文件行数
	CodeInvalidEdits     = 30013 // edits 为空、过多，或某条 old / new 不合法
	CodeEditNotFound     = 30014 // 某条编辑的 old 在文件里找不到，data 里有 edit_index
	CodeEditNotUnique    = 30015 // 某条编辑的 old 匹配到多处，data 里有 edit_index 和 matches
	CodeInvalidView      = 30016 // view 不是 text / list
	CodeFileAccess       = 30017 // 打开、创建、删除失败，包括路径通过符号链接逃出工作区
	CodeNotDirectory     = 30018 // view=list 但路径是文件

	// 环境变量
	CodeInvalidEnvName   = 40001 // 变量名不合法
	CodeReservedEnvName  = 40002 // 变量名是系统保留的
	CodeEnvValueRequired = 40003 // 缺少 value
	CodeEnvValueTooLarge = 40004 // value 超过 64KB
	CodeEnvValueInvalid  = 40005 // value 包含 NUL
	CodeTooManyEnvVars   = 40006 // 每个 scope 最多 100 个变量
	CodeEnvNotFound      = 40007 // 要删除的变量不存在
	CodeSecretKeyMissing = 40008 // 没有配置 SANDBOX_SECRET_KEY，不能使用 secret 变量
	CodeSecretDecrypt    = 40009 // secret 解密失败，一般是 SANDBOX_SECRET_KEY 换过

	// 网络（沙箱里的代码通过白名单代理访问外网时）。这些不是接口错误：
	// 出现在代理返回给沙箱里程序的响应里，以及 exec 返回的 data.needs_user_action 里
	CodeEgressHostDenied = 50001 // 域名不在白名单（SANDBOX_EGRESS_ALLOWLIST）
	CodeEgressPortDenied = 50002 // 端口不在允许范围（SANDBOX_EGRESS_PORTS）
	CodeEgressAddrDenied = 50003 // 域名解析到内网或保留地址，沙箱不能访问
	CodeEgressUpstream   = 50004 // 允许访问，但连接失败：DNS 解析失败、连接超时、对方拒绝连接等
	CodeEgressBadRequest = 50005 // 发给代理的不是代理请求

	// 网络授权接口
	CodeEgressApprovalOff = 50101 // 没有开启用户授权（SANDBOX_EGRESS_APPROVABLE 为空）
	CodeInvalidDomain     = 50102 // 域名格式不对
	CodeTooManyGrants     = 50103 // 每个 scope 最多 100 条授权
	CodeGrantNotFound     = 50104 // 要撤销的授权不存在
	CodeInvalidTTL        = 50105 // ttl_seconds 不是非负整数
	CodeNotApprovable     = 50106 // 要授权的地址不在 SANDBOX_EGRESS_APPROVABLE 范围内
)

type response struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Data    any    `json:"data"`
}

// apiError 带错误码的错误，handler 用 writeAPIError 返回给调用方
type apiError struct {
	code int
	msg  string
}

func (e *apiError) Error() string { return e.msg }

func writeResponse(w http.ResponseWriter, resp response) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_ = json.NewEncoder(w).Encode(resp)
}

func writeOK(w http.ResponseWriter, data any) {
	writeResponse(w, response{Code: CodeOK, Message: "ok", Data: data})
}

func writeError(w http.ResponseWriter, code int, msg string) {
	writeResponse(w, response{Code: code, Message: msg})
}

// writeErrorData 返回错误，同时在 data 里带上错误的细节
func writeErrorData(w http.ResponseWriter, code int, msg string, data any) {
	writeResponse(w, response{Code: code, Message: msg, Data: data})
}

// writeAPIError 返回 err 的错误码，不是 apiError 时按 fallback 返回
func writeAPIError(w http.ResponseWriter, err error, fallback int) {
	var ae *apiError
	if errors.As(err, &ae) {
		writeError(w, ae.code, ae.msg)
		return
	}
	writeError(w, fallback, err.Error())
}

// decodeJSON 解析 JSON 请求体，不允许未知字段，失败时写好错误响应并返回 false
func decodeJSON(w http.ResponseWriter, r *http.Request, limit int64, v any) bool {
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, limit))
	dec.DisallowUnknownFields()
	err := dec.Decode(v)
	if err == nil {
		return true
	}
	var tooLarge *http.MaxBytesError
	switch {
	case errors.As(err, &tooLarge):
		writeError(w, CodeBodyTooLarge, "request body too large")
	case errors.Is(err, io.EOF):
		writeError(w, CodeInvalidBody, "invalid request body: empty body")
	default:
		writeError(w, CodeInvalidBody, "invalid request body: "+err.Error())
	}
	return false
}
