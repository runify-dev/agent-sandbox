package main

import (
	"crypto/rand"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"net/http"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

// 工作区里的文件都是沙箱用户写的，可能包含指向宿主机任意位置的符号链接。
// 所有文件操作都通过 os.Root 进行，路径无法逃出工作区（包括 ../ 和符号链接）。

type fileEntry struct {
	Name    string    `json:"name"`
	IsDir   bool      `json:"is_dir"`
	Size    int64     `json:"size"`
	ModTime time.Time `json:"mod_time"`
}

func registerFileRoutes(mux *http.ServeMux, cfg *Config, m *Manager) {
	mux.Handle("PUT /v1/files/{scope}/{path...}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleUpload(cfg, m, w, r)
	})))
	mux.Handle("GET /v1/files/{scope}/{path...}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleDownload(m, w, r)
	})))
	mux.Handle("DELETE /v1/files/{scope}/{path...}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleDeleteFile(m, w, r)
	})))
	// 按字符串替换修改文本文件，见 textfile.go
	mux.Handle("PATCH /v1/files/{scope}/{path...}", requireKey(cfg, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		handleEdit(m, w, r)
	})))
}

// fileTarget 是文件接口操作的目录和其中的相对路径
type fileTarget struct {
	Scope   string
	Session string // 为空时操作 scope 的长期空间，否则操作这个对话的目录
	Rel     string // 目录内的相对路径，根目录为 "."
}

// parseFileTarget 解析 /v1/files/{scope}/{path...}?session=<session>
func parseFileTarget(w http.ResponseWriter, r *http.Request) (t fileTarget, ok bool) {
	t.Scope, t.Session = r.PathValue("scope"), r.URL.Query().Get("session")
	if !validName(w, "scope", t.Scope, false) || !validName(w, "session", t.Session, true) {
		return t, false
	}
	p := r.PathValue("path")
	if strings.ContainsRune(p, 0) {
		writeError(w, CodeInvalidPath, "invalid path")
		return t, false
	}
	rel := strings.TrimPrefix(path.Clean("/"+p), "/")
	if rel == "" {
		rel = "."
	}
	t.Rel = filepath.FromSlash(rel)
	return t, true
}

func (m *Manager) openWorkspace(t fileTarget) (*os.Root, error) {
	dir, err := m.workspaceDir(t.Scope, t.Session)
	if err != nil {
		return nil, err
	}
	return os.OpenRoot(dir)
}

// handleUpload 以请求体原始字节流写入文件，先写临时文件再改名，避免读到写了一半的文件
func handleUpload(cfg *Config, m *Manager, w http.ResponseWriter, r *http.Request) {
	t, ok := parseFileTarget(w, r)
	if !ok {
		return
	}
	rel := t.Rel
	if rel == "." {
		writeError(w, CodePathRequired, "file path is required")
		return
	}
	root, err := m.openWorkspace(t)
	if err != nil {
		writeError(w, CodeInternal, err.Error())
		return
	}
	defer root.Close()

	dir := filepath.Dir(rel)
	if err := m.mkdirAllOwned(root, dir); err != nil {
		writeError(w, CodeFileAccess, "create directory: "+err.Error())
		return
	}
	tmp := filepath.Join(dir, ".upload-"+rand.Text())
	perm := fileModeFor(t, 0o644)
	f, err := root.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, perm)
	if err != nil {
		writeError(w, CodeFileAccess, "create file: "+err.Error())
		return
	}
	body := http.MaxBytesReader(w, r.Body, cfg.MaxUploadBytes)
	n, copyErr := f.ReadFrom(body)
	closeErr := f.Close()
	if err := errors.Join(copyErr, closeErr); err != nil {
		_ = root.Remove(tmp)
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			writeError(w, CodeFileTooLarge, fmt.Sprintf("file too large (limit is %d bytes)", cfg.MaxUploadBytes))
			return
		}
		writeError(w, CodeInternal, "write file: "+err.Error())
		return
	}
	// 创建时的权限受 umask 影响，这里再设置一次
	if err := root.Chmod(tmp, perm); err != nil {
		slog.Warn("chmod uploaded file failed", "scope", t.Scope, "session", t.Session, "path", rel, "error", err)
	}
	if err := root.Chown(tmp, m.cfg.UID, m.cfg.GID); err != nil {
		slog.Warn("chown uploaded file failed", "scope", t.Scope, "session", t.Session, "path", rel, "error", err)
	}
	if err := root.Rename(tmp, rel); err != nil {
		_ = root.Remove(tmp)
		writeError(w, CodeFileAccess, "save file: "+err.Error())
		return
	}
	m.repeats.filesChanged(t.Scope, t.Session)
	m.journalFileOp(t, "file_write", filepath.ToSlash(rel), func(e *journalEntry) { e.Size = &n })
	writeOK(w, map[string]any{"path": filepath.ToSlash(rel), "size": n})
}

// handleDownload 路径是文件时返回文件内容（支持 Range），是目录时返回文件列表；
// ?view=list 时只列目录，路径是文件时返回错误；?view=text 时返回带行号的文本，见 textfile.go
func handleDownload(m *Manager, w http.ResponseWriter, r *http.Request) {
	view := r.URL.Query().Get("view")
	switch view {
	case "", "list":
	case "text":
		handleReadText(m, w, r)
		return
	default:
		writeError(w, CodeInvalidView, "view must be text or list")
		return
	}
	t, ok := parseFileTarget(w, r)
	if !ok {
		return
	}
	rel := t.Rel
	root, err := m.openWorkspace(t)
	if err != nil {
		writeError(w, CodeInternal, err.Error())
		return
	}
	defer root.Close()

	// O_NONBLOCK：防止沙箱用户放一个 FIFO 让服务在 open 时一直阻塞
	f, err := root.OpenFile(rel, os.O_RDONLY|syscall.O_NONBLOCK, 0)
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			writeError(w, CodeNotFound, "not found")
			return
		}
		writeError(w, CodeFileAccess, "open: "+err.Error())
		return
	}
	defer f.Close()
	fi, err := f.Stat()
	if err != nil {
		writeError(w, CodeInternal, err.Error())
		return
	}

	switch {
	case fi.IsDir():
		names, err := f.Readdirnames(-1)
		if err != nil {
			writeError(w, CodeInternal, err.Error())
			return
		}
		entries := make([]fileEntry, 0, len(names))
		for _, name := range names {
			info, err := root.Lstat(filepath.Join(rel, name))
			if err != nil {
				continue
			}
			entries = append(entries, fileEntry{Name: name, IsDir: info.IsDir(), Size: info.Size(), ModTime: info.ModTime()})
		}
		writeOK(w, map[string]any{"path": filepath.ToSlash(rel), "entries": entries})
	case view == "list":
		writeError(w, CodeNotDirectory, "path is a file, not a directory")
	case fi.Mode().IsRegular():
		w.Header().Set("Content-Disposition", "attachment; filename*=UTF-8''"+url.PathEscape(fi.Name()))
		http.ServeContent(w, r, fi.Name(), fi.ModTime(), f)
	default:
		writeError(w, CodeNotRegularFile, "not a regular file")
	}
}

func handleDeleteFile(m *Manager, w http.ResponseWriter, r *http.Request) {
	t, ok := parseFileTarget(w, r)
	if !ok {
		return
	}
	rel := t.Rel
	if rel == "." {
		writeError(w, CodeDeleteRoot, "cannot delete workspace root")
		return
	}
	root, err := m.openWorkspace(t)
	if err != nil {
		writeError(w, CodeInternal, err.Error())
		return
	}
	defer root.Close()
	// 符号链接只删除链接本身，不会删除它指向的目标
	if err := root.RemoveAll(rel); err != nil {
		writeError(w, CodeFileAccess, "delete: "+err.Error())
		return
	}
	m.journalFileOp(t, "file_delete", filepath.ToSlash(rel), nil)
	writeOK(w, map[string]string{"status": "deleted"})
}

// userBinDir 是长期空间里放命令的目录，容器里是 /opt/user/bin，在 PATH 末尾
const userBinDir = "bin"

// fileModeFor 返回写入文件时使用的权限：长期空间 bin/ 下的文件加上可执行位，
// 上传或编辑后直接就能当命令用；其他文件保持 perm 不变
func fileModeFor(t fileTarget, perm fs.FileMode) fs.FileMode {
	if t.Session == "" && strings.HasPrefix(filepath.ToSlash(t.Rel), userBinDir+"/") {
		return perm | 0o111
	}
	return perm
}

// mkdirAllOwned 逐级创建目录，新建的目录 chown 给沙箱用户，保证容器内可写
func (m *Manager) mkdirAllOwned(root *os.Root, dir string) error {
	if dir == "." {
		return nil
	}
	cur := ""
	for _, part := range strings.Split(filepath.ToSlash(dir), "/") {
		cur = filepath.Join(cur, part)
		err := root.Mkdir(cur, 0o755)
		if err == nil {
			if err := root.Chown(cur, m.cfg.UID, m.cfg.GID); err != nil {
				slog.Warn("chown directory failed", "path", cur, "error", err)
			}
			continue
		}
		if !errors.Is(err, fs.ErrExist) {
			return err
		}
	}
	return nil
}
