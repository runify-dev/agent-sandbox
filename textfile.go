package main

import (
	"bytes"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"hash/fnv"
	"io"
	"io/fs"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"unicode/utf8"
)

// 给 AI agent 用的文本文件读写：
//   - GET   /v1/files/{scope}/{path}?view=text&offset=&limit=  带行号读取（read_file）
//   - PATCH /v1/files/{scope}/{path}                           按字符串替换修改（edit_file）
//
// 错误信息是写给模型看的，要说清楚错在哪、下一步该怎么做。

const (
	maxTextFileBytes = 10 << 20  // 文本视图和编辑接口能处理的文件大小上限
	maxReadLines     = 2000      // 一次最多返回的行数
	maxReadBytes     = 256 << 10 // 一次最多返回的内容大小
	maxLineChars     = 2000      // 单行超过这个字符数会被截断
	maxEdits         = 50        // 一次请求最多的编辑条数
	maxDiffBytes     = 32 << 10  // 返回的 diff 大小上限
	maxDiffEdits     = 1000      // Myers 算法最多计算的编辑距离，超过后退化成整段替换
	diffContext      = 3         // diff 的上下文行数
)

// apiError 带 HTTP 状态码的错误
type apiError struct {
	status int
	msg    string
}

func (e *apiError) Error() string { return e.msg }

func writeAPIError(w http.ResponseWriter, err error) {
	var ae *apiError
	if errors.As(err, &ae) {
		writeError(w, ae.status, ae.msg)
		return
	}
	writeError(w, http.StatusInternalServerError, err.Error())
}

// readTextFile 读取工作区里的 UTF-8 文本文件（会跟随工作区内的符号链接）
func readTextFile(root *os.Root, rel string) (string, fs.FileInfo, error) {
	// O_NONBLOCK：防止沙箱用户放一个 FIFO 让服务在 open 时一直阻塞
	f, err := root.OpenFile(rel, os.O_RDONLY|syscall.O_NONBLOCK, 0)
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return "", nil, &apiError{http.StatusNotFound, "not found"}
		}
		return "", nil, &apiError{http.StatusBadRequest, "open: " + err.Error()}
	}
	defer f.Close()
	fi, err := f.Stat()
	if err != nil {
		return "", nil, err
	}
	switch {
	case fi.IsDir():
		return "", nil, &apiError{http.StatusBadRequest, "path is a directory; list it with ls instead"}
	case !fi.Mode().IsRegular():
		return "", nil, &apiError{http.StatusBadRequest, "not a regular file"}
	case fi.Size() > maxTextFileBytes:
		return "", nil, tooLargeError(fi.Size())
	}
	data, err := io.ReadAll(io.LimitReader(f, maxTextFileBytes+1))
	if err != nil {
		return "", nil, err
	}
	if len(data) > maxTextFileBytes {
		return "", nil, tooLargeError(int64(len(data)))
	}
	if bytes.IndexByte(data, 0) >= 0 {
		return "", nil, &apiError{http.StatusBadRequest, "binary file; inspect it with the exec tool instead"}
	}
	if !utf8.Valid(data) {
		return "", nil, &apiError{http.StatusBadRequest, "file is not valid UTF-8 text"}
	}
	return string(data), fi, nil
}

func tooLargeError(size int64) error {
	return &apiError{http.StatusBadRequest, fmt.Sprintf("file is too large (%d bytes, limit is %d bytes)", size, maxTextFileBytes)}
}

// splitLines 按行切分，每行保留结尾的换行符；末尾没有换行的最后一行也算一行
func splitLines(s string) []string {
	if s == "" {
		return nil
	}
	lines := strings.SplitAfter(s, "\n")
	if lines[len(lines)-1] == "" {
		lines = lines[:len(lines)-1]
	}
	return lines
}

// ---------- read_file ----------

func parsePositiveInt(w http.ResponseWriter, name, value string, def int) (int, bool) {
	if value == "" {
		return def, true
	}
	n, err := strconv.Atoi(value)
	if err != nil || n < 1 {
		writeError(w, http.StatusBadRequest, name+" must be a positive integer")
		return 0, false
	}
	return n, true
}

// handleReadText 返回带行号的文本内容，格式和 cat -n 一样：右对齐的行号 + tab + 行内容
func handleReadText(m *Manager, w http.ResponseWriter, r *http.Request) {
	t, ok := parseFileTarget(w, r)
	if !ok {
		return
	}
	q := r.URL.Query()
	offset, ok := parsePositiveInt(w, "offset", q.Get("offset"), 1)
	if !ok {
		return
	}
	limit, ok := parsePositiveInt(w, "limit", q.Get("limit"), maxReadLines)
	if !ok {
		return
	}
	limit = min(limit, maxReadLines)

	root, err := m.openWorkspace(t)
	if err != nil {
		writeError(w, http.StatusInternalServerError, err.Error())
		return
	}
	defer root.Close()
	data, _, err := readTextFile(root, t.Rel)
	if err != nil {
		writeAPIError(w, err)
		return
	}

	lines := splitLines(data)
	total := len(lines)
	if total == 0 {
		if offset > 1 {
			writeError(w, http.StatusBadRequest, fmt.Sprintf("offset %d is beyond end of file (file is empty)", offset))
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{
			"path": filepath.ToSlash(t.Rel), "content": "", "start_line": 0, "end_line": 0, "total_lines": 0, "truncated": false,
		})
		return
	}
	if offset > total {
		writeError(w, http.StatusBadRequest, fmt.Sprintf("offset %d is beyond end of file (%d lines)", offset, total))
		return
	}

	var sb strings.Builder
	end := offset - 1
	for i := offset - 1; i < total && i < offset-1+limit; i++ {
		line := strings.TrimSuffix(strings.TrimSuffix(lines[i], "\n"), "\r")
		if cut, ok := truncateRunes(line, maxLineChars); ok {
			line = cut + "…[line truncated]"
		}
		entry := fmt.Sprintf("%6d\t%s\n", i+1, line)
		if i > offset-1 && sb.Len()+len(entry) > maxReadBytes {
			break
		}
		sb.WriteString(entry)
		end = i + 1
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"path":        filepath.ToSlash(t.Rel),
		"content":     sb.String(),
		"start_line":  offset,
		"end_line":    end,
		"total_lines": total,
		"truncated":   end < total,
	})
}

// truncateRunes 字符数超过 n 时截断到 n 个字符
func truncateRunes(s string, n int) (string, bool) {
	if len(s) <= n {
		return s, false
	}
	count := 0
	for i := range s {
		if count == n {
			return s[:i], true
		}
		count++
	}
	return s, false
}

// ---------- edit_file ----------

type fileEdit struct {
	Old        *string `json:"old"`
	New        *string `json:"new"`
	ReplaceAll bool    `json:"replace_all"`
}

type editRequest struct {
	Edits []fileEdit `json:"edits"`
}

// editLocks 让同一个文件的编辑请求串行执行，避免两个请求同时读改写时丢失修改
var editLocks [64]sync.Mutex

func lockFile(key string) func() {
	h := fnv.New32a()
	_, _ = h.Write([]byte(key))
	mu := &editLocks[h.Sum32()%uint32(len(editLocks))]
	mu.Lock()
	return mu.Unlock
}

// editMatchError 某条编辑的 old 没有找到或者不唯一
type editMatchError struct {
	index   int
	matches int
}

func (e *editMatchError) message() string {
	if e.matches == 0 {
		msg := fmt.Sprintf("edits[%d]: old not found in file; re-read the file and copy the exact text including indentation", e.index)
		if e.index > 0 {
			msg += " (earlier edits in this request are applied first)"
		}
		return msg
	}
	return fmt.Sprintf("edits[%d]: old matched %d times; include more surrounding lines to make it unique, or set replace_all", e.index, e.matches)
}

// applyEdits 在内存中按顺序应用所有编辑，返回新内容和总替换次数
func applyEdits(content string, edits []fileEdit) (string, int, *editMatchError) {
	total := 0
	for i, e := range edits {
		old, repl := *e.Old, *e.New
		n := strings.Count(content, old)
		// 模型基本不会写 \r：文件是 CRLF 换行时，按 CRLF 再匹配一次
		if n == 0 && strings.Contains(old, "\n") && !strings.Contains(old, "\r\n") && strings.Contains(content, "\r\n") {
			crlfOld := strings.ReplaceAll(old, "\n", "\r\n")
			if c := strings.Count(content, crlfOld); c > 0 {
				old, n = crlfOld, c
				repl = strings.ReplaceAll(strings.ReplaceAll(repl, "\r\n", "\n"), "\n", "\r\n")
			}
		}
		if n == 0 || (n > 1 && !e.ReplaceAll) {
			return "", 0, &editMatchError{index: i, matches: n}
		}
		if e.ReplaceAll {
			content = strings.ReplaceAll(content, old, repl)
		} else {
			content = strings.Replace(content, old, repl, 1)
		}
		total += n
	}
	return content, total, nil
}

func validateEdits(edits []fileEdit) error {
	if len(edits) == 0 {
		return &apiError{http.StatusBadRequest, "edits is required"}
	}
	if len(edits) > maxEdits {
		return &apiError{http.StatusBadRequest, fmt.Sprintf("too many edits (%d, limit is %d)", len(edits), maxEdits)}
	}
	for i, e := range edits {
		switch {
		case e.Old == nil || *e.Old == "":
			return &apiError{http.StatusBadRequest, fmt.Sprintf("edits[%d]: old must not be empty", i)}
		case e.New == nil:
			return &apiError{http.StatusBadRequest, fmt.Sprintf("edits[%d]: new is required (use an empty string to delete)", i)}
		case *e.Old == *e.New:
			return &apiError{http.StatusBadRequest, fmt.Sprintf("edits[%d]: old and new are identical", i)}
		}
	}
	return nil
}

// handleEdit 按字符串替换修改已有的文本文件：全部编辑都成功才写入，先写临时文件再改名
func handleEdit(m *Manager, w http.ResponseWriter, r *http.Request) {
	t, ok := parseFileTarget(w, r)
	if !ok {
		return
	}
	rel := t.Rel
	if rel == "." {
		writeError(w, http.StatusBadRequest, "file path is required")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 2*maxTextFileBytes)
	var req editRequest
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			writeError(w, http.StatusRequestEntityTooLarge, "request body too large")
			return
		}
		writeError(w, http.StatusBadRequest, "invalid request body: "+err.Error())
		return
	}
	if err := validateEdits(req.Edits); err != nil {
		writeAPIError(w, err)
		return
	}

	dir, err := m.workspaceDir(t.Scope, t.Session)
	if err != nil {
		writeError(w, http.StatusInternalServerError, err.Error())
		return
	}
	defer lockFile(filepath.Join(dir, rel))()
	root, err := os.OpenRoot(dir)
	if err != nil {
		writeError(w, http.StatusInternalServerError, err.Error())
		return
	}
	defer root.Close()

	// 改名会把符号链接本身替换成普通文件，所以不支持通过符号链接编辑
	if li, err := root.Lstat(rel); err == nil && li.Mode()&os.ModeSymlink != 0 {
		writeError(w, http.StatusBadRequest, "path is a symlink; edit the file it points to instead")
		return
	}
	before, fi, err := readTextFile(root, rel)
	if err != nil {
		writeAPIError(w, err)
		return
	}
	after, replacements, matchErr := applyEdits(before, req.Edits)
	if matchErr != nil {
		writeJSON(w, http.StatusUnprocessableEntity, map[string]any{
			"error": matchErr.message(), "edit_index": matchErr.index, "matches": matchErr.matches,
		})
		return
	}
	if len(after) > maxTextFileBytes {
		writeAPIError(w, tooLargeError(int64(len(after))))
		return
	}
	if after != before {
		if err := m.replaceFile(root, rel, after, fi.Mode().Perm()); err != nil {
			writeError(w, http.StatusInternalServerError, "save file: "+err.Error())
			return
		}
	}
	diff, truncated := unifiedDiff(filepath.ToSlash(rel), before, after)
	writeJSON(w, http.StatusOK, map[string]any{
		"path":           filepath.ToSlash(rel),
		"replacements":   replacements,
		"diff":           diff,
		"diff_truncated": truncated,
	})
}

// replaceFile 先写临时文件再改名，保留原文件权限，并 chown 给沙箱用户
func (m *Manager) replaceFile(root *os.Root, rel, content string, perm fs.FileMode) error {
	tmp := filepath.Join(filepath.Dir(rel), ".edit-"+rand.Text())
	f, err := root.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, perm)
	if err != nil {
		return err
	}
	_, writeErr := io.WriteString(f, content)
	if err := errors.Join(writeErr, f.Close()); err != nil {
		_ = root.Remove(tmp)
		return err
	}
	// 创建时的权限受 umask 影响，这里再设置一次
	if err := root.Chmod(tmp, perm); err != nil {
		slog.Warn("chmod edited file failed", "path", rel, "error", err)
	}
	if err := root.Chown(tmp, m.cfg.UID, m.cfg.GID); err != nil {
		slog.Warn("chown edited file failed", "path", rel, "error", err)
	}
	if err := root.Rename(tmp, rel); err != nil {
		_ = root.Remove(tmp)
		return err
	}
	return nil
}

// ---------- unified diff ----------

type diffOp struct {
	kind byte // ' ' 不变，'-' 删除，'+' 新增
	line string
}

// unifiedDiff 生成 unified diff（3 行上下文），超过 maxDiffBytes 时截断
func unifiedDiff(name, before, after string) (string, bool) {
	a, b := splitLines(before), splitLines(after)
	// 先去掉公共的开头和结尾，只对中间变化的部分跑 diff 算法
	pre := 0
	for pre < len(a) && pre < len(b) && a[pre] == b[pre] {
		pre++
	}
	suf := 0
	for suf < len(a)-pre && suf < len(b)-pre && a[len(a)-1-suf] == b[len(b)-1-suf] {
		suf++
	}
	if pre == len(a) && pre == len(b) {
		return "", false
	}
	ctxStart := max(pre-diffContext, 0)
	var ops []diffOp
	for _, l := range a[ctxStart:pre] {
		ops = append(ops, diffOp{' ', l})
	}
	ops = append(ops, myersDiff(a[pre:len(a)-suf], b[pre:len(b)-suf])...)
	for _, l := range a[len(a)-suf : len(a)-suf+min(suf, diffContext)] {
		ops = append(ops, diffOp{' ', l})
	}
	return formatHunks(name, ops, ctxStart)
}

// myersStep 计算 Myers 算法第 d 步在对角线 k 上的起点 x，以及它来自哪条对角线。
// get 返回第 d-1 步各对角线到达的最远 x，-1 表示不可达；只考虑编辑图范围内的点。
func myersStep(get func(k int) int, k, d, n, m int) (x, from int, ok bool) {
	x = -1
	if k < d { // 从 k+1 向下走一步：插入
		if p := get(k + 1); p >= 0 && p-k <= m {
			x, from = p, k+1
		}
	}
	if k > -d { // 从 k-1 向右走一步：删除
		if p := get(k - 1); p >= 0 && p+1 <= n && p+1 > x {
			x, from = p+1, k-1
		}
	}
	return x, from, x >= 0
}

// myersDiff 用 Myers 算法计算最短编辑序列；编辑距离超过 maxDiffEdits 时退化成先全部删除再全部插入
func myersDiff(a, b []string) []diffOp {
	n, m := len(a), len(b)
	maxD := min(n+m, maxDiffEdits)
	off := maxD + 1
	v := make([]int, 2*maxD+3)
	for i := range v {
		v[i] = -1
	}
	get := func(k int) int { return v[off+k] }
	var trace [][]int // trace[d][k+d] 是第 d 步对角线 k 到达的最远 x
	for d := 0; d <= maxD; d++ {
		for k := -d; k <= d; k += 2 {
			x := 0
			if d > 0 {
				var ok bool
				if x, _, ok = myersStep(get, k, d, n, m); !ok {
					v[off+k] = -1
					continue
				}
			}
			y := x - k
			for x < n && y < m && a[x] == b[y] {
				x, y = x+1, y+1
			}
			v[off+k] = x
			if x == n && y == m {
				trace = append(trace, slices.Clone(v[off-d:off+d+1]))
				return myersBacktrack(a, b, trace)
			}
		}
		trace = append(trace, slices.Clone(v[off-d:off+d+1]))
	}
	ops := make([]diffOp, 0, n+m)
	for _, l := range a {
		ops = append(ops, diffOp{'-', l})
	}
	for _, l := range b {
		ops = append(ops, diffOp{'+', l})
	}
	return ops
}

func myersBacktrack(a, b []string, trace [][]int) []diffOp {
	n, m := len(a), len(b)
	x, y := n, m
	var ops []diffOp
	for d := len(trace) - 1; d > 0; d-- {
		prev := trace[d-1]
		get := func(k int) int {
			if i := k + d - 1; i >= 0 && i < len(prev) {
				return prev[i]
			}
			return -1
		}
		k := x - y
		_, from, _ := myersStep(get, k, d, n, m)
		px := get(from)
		py := px - from
		// 走完这一步之后的位置，再往后是一段相同的行
		mx := px + 1
		if from == k+1 {
			mx = px
		}
		for x > mx {
			ops = append(ops, diffOp{' ', a[x-1]})
			x, y = x-1, y-1
		}
		if from == k+1 {
			ops = append(ops, diffOp{'+', b[py]})
		} else {
			ops = append(ops, diffOp{'-', a[px]})
		}
		x, y = px, py
	}
	for x > 0 {
		ops = append(ops, diffOp{' ', a[x-1]})
		x--
	}
	slices.Reverse(ops)
	return ops
}

// formatHunks 把编辑序列格式化成 unified diff，base 是 ops 之前两边都有的相同行数
func formatHunks(name string, ops []diffOp, base int) (string, bool) {
	aAt := make([]int, len(ops)+1) // aAt[i]：ops[:i] 里旧文件的行数
	bAt := make([]int, len(ops)+1)
	for i, op := range ops {
		aAt[i+1], bAt[i+1] = aAt[i], bAt[i]
		if op.kind != '+' {
			aAt[i+1]++
		}
		if op.kind != '-' {
			bAt[i+1]++
		}
	}

	var sb strings.Builder
	sb.WriteString("--- a/" + name + "\n+++ b/" + name + "\n")
	for i := 0; i < len(ops); {
		for i < len(ops) && ops[i].kind == ' ' {
			i++
		}
		if i == len(ops) {
			break
		}
		// 两处修改之间相同的行不超过 2*diffContext 时合并成一个 hunk
		start, end := max(i-diffContext, 0), i+1
		for j := i + 1; j < len(ops); j++ {
			if ops[j].kind != ' ' {
				end = j + 1
			} else if j-end+1 > 2*diffContext {
				break
			}
		}
		stop := min(end+diffContext, len(ops))

		var hunk strings.Builder
		fmt.Fprintf(&hunk, "@@ -%s +%s @@\n",
			hunkRange(base+aAt[start], aAt[stop]-aAt[start]),
			hunkRange(base+bAt[start], bAt[stop]-bAt[start]))
		for _, op := range ops[start:stop] {
			hunk.WriteByte(op.kind)
			hunk.WriteString(op.line)
			if !strings.HasSuffix(op.line, "\n") {
				hunk.WriteString("\n\\ No newline at end of file\n")
			}
		}
		if sb.Len()+hunk.Len() > maxDiffBytes {
			rest := hunk.String()[:maxDiffBytes-sb.Len()]
			sb.WriteString(rest[:strings.LastIndexByte(rest, '\n')+1])
			return sb.String(), true
		}
		sb.WriteString(hunk.String())
		i = stop
	}
	return sb.String(), false
}

// hunkRange 格式化 hunk 头里的行范围，skipped 是这个范围之前的行数
func hunkRange(skipped, count int) string {
	switch count {
	case 0:
		return fmt.Sprintf("%d,0", skipped)
	case 1:
		return strconv.Itoa(skipped + 1)
	default:
		return fmt.Sprintf("%d,%d", skipped+1, count)
	}
}
