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
	"os"
	"sync"
	"syscall"
	"time"
	"unicode/utf8"
)

// 命令日志：服务端把每次 exec 和文件操作追加到工作目录下的 .journal.jsonl，模型用 ctx journal 查看。
// agent 异常退出、没来得及把进展写进 ctx 时，接手的对话据此知道上次实际做到了哪一步。
//
//   - 位置：对话目录（容器里的 /opt/workspace）；不带 session 的调用写在 scope 的长期空间
//   - exec 开始前先写 exec_start，结束后写 exec_end：执行中服务重启或容器被重置，日志里也有这条命令，只是没有 end
//   - 文件由服务进程创建，对沙箱用户只读；沙箱用户删掉或换成自己的文件、符号链接、硬链接时，下次写入重新创建
//   - 命令、输出、错误信息都先脱敏；命令最多保留 journalCodeBytes，输出只保留尾部 journalTailBytes
//   - 超过 SANDBOX_JOURNAL_MAX_KB 时只保留后一半；为 0 时不记录
//   - 写日志失败只记 warn，不影响请求本身

const (
	journalFile      = ".journal.jsonl"
	journalCodeBytes = 8 << 10
	journalTailBytes = 2 << 10
)

type journalEntry struct {
	ID    string `json:"id"`
	TS    string `json:"ts"`
	Event string `json:"event"` // exec_start / exec_end / file_write / file_edit / file_delete / file_read

	Language      string `json:"language,omitempty"`
	Code          string `json:"code,omitempty"`
	CodeTruncated bool   `json:"code_truncated,omitempty"`
	Timeout       int    `json:"timeout,omitempty"`

	ExitCode        *int     `json:"exit_code,omitempty"`
	TimedOut        bool     `json:"timed_out,omitempty"`
	DurationMs      int64    `json:"duration_ms,omitempty"`
	Stdout          string   `json:"stdout,omitempty"`
	Stderr          string   `json:"stderr,omitempty"`
	OutputTruncated bool     `json:"output_truncated,omitempty"` // stdout / stderr 只保留了尾部
	Blocked         []string `json:"blocked,omitempty"`          // 被白名单代理拦截的 host:port
	Error           string   `json:"error,omitempty"`

	Path         string `json:"path,omitempty"`
	Size         *int64 `json:"size,omitempty"`
	Replacements *int   `json:"replacements,omitempty"`
	Lines        string `json:"lines,omitempty"` // file_read 读取的行范围，如 1-200/350
}

var journalLocks [64]sync.Mutex

func lockJournal(dir string) func() {
	h := fnv.New32a()
	_, _ = h.Write([]byte(dir))
	mu := &journalLocks[h.Sum32()%uint32(len(journalLocks))]
	mu.Lock()
	return mu.Unlock
}

func newJournalID() string { return rand.Text()[:10] }

func journalNow() string { return time.Now().UTC().Format("2006-01-02T15:04:05.000Z") }

// journalExecStart 在执行前记录命令，返回这次执行的 id
func (m *Manager) journalExecStart(req *ExecRequest, mk *masker) string {
	if m.cfg.JournalMaxBytes <= 0 {
		return ""
	}
	code, cut := headBytes(mk.mask(req.Code), journalCodeBytes)
	e := journalEntry{
		ID: newJournalID(), TS: journalNow(), Event: "exec_start",
		Language: req.Language, Code: code, CodeTruncated: cut, Timeout: req.Timeout,
	}
	m.appendJournal(req.Scope, req.Session, e)
	return e.ID
}

// journalExecEnd 记录执行结果；res 和 err 来自 exec，输出已经脱敏过
func (m *Manager) journalExecEnd(req *ExecRequest, id string, mk *masker, res *ExecResult, err error) {
	if id == "" {
		return
	}
	e := journalEntry{ID: id, TS: journalNow(), Event: "exec_end"}
	if err != nil {
		e.Error = mk.mask(err.Error())
	}
	if res != nil {
		exit := res.ExitCode
		e.ExitCode = &exit
		e.TimedOut = res.TimedOut
		e.DurationMs = res.DurationMs
		var outCut, errCut bool
		e.Stdout, outCut = tailBytes(res.Stdout, journalTailBytes)
		e.Stderr, errCut = tailBytes(res.Stderr, journalTailBytes)
		e.OutputTruncated = outCut || errCut || res.Truncated
		for _, a := range res.NeedsUserAction {
			e.Blocked = append(e.Blocked, fmt.Sprintf("%s:%d", a.Host, a.Port))
		}
	}
	m.appendJournal(req.Scope, req.Session, e)
}

// journalFileOp 记录文件接口的操作，只记路径和大小，不记内容
func (m *Manager) journalFileOp(t fileTarget, event, path string, fill func(*journalEntry)) {
	if m.cfg.JournalMaxBytes <= 0 {
		return
	}
	e := journalEntry{ID: newJournalID(), TS: journalNow(), Event: event, Path: path}
	if fill != nil {
		fill(&e)
	}
	m.appendJournal(t.Scope, t.Session, e)
}

func (m *Manager) appendJournal(scope, session string, entries ...journalEntry) {
	if err := m.writeJournal(scope, session, entries); err != nil {
		slog.Warn("write journal failed", "scope", scope, "session", session, "error", err)
	}
}

func (m *Manager) writeJournal(scope, session string, entries []journalEntry) error {
	var buf bytes.Buffer
	for _, e := range entries {
		line, err := json.Marshal(e)
		if err != nil {
			return err
		}
		buf.Write(line)
		buf.WriteByte('\n')
	}
	dir, err := m.workspaceDir(scope, session)
	if err != nil {
		return err
	}
	// 同一个日志文件的追加和轮转串行执行。不能和 edit_file 共用 editLocks：
	// edit_file 持有文件锁时会写日志，两个 key 落在同一个槽上就会死锁
	defer lockJournal(dir)()
	root, err := os.OpenRoot(dir)
	if err != nil {
		return err
	}
	defer root.Close()

	f, err := openJournal(root)
	if err != nil {
		return err
	}
	_, werr := f.Write(buf.Bytes())
	fi, serr := f.Stat()
	cerr := f.Close()
	if err := errors.Join(werr, serr, cerr); err != nil {
		return err
	}
	if fi.Size() > m.cfg.JournalMaxBytes {
		return rotateJournal(root, m.cfg.JournalMaxBytes)
	}
	return nil
}

// openJournal 打开日志准备追加。现有文件不是服务进程自己的普通文件（被沙箱用户换掉了）时删掉重建
func openJournal(root *os.Root) (*os.File, error) {
	if fi, err := root.Lstat(journalFile); err == nil && !journalOwned(fi) {
		if err := root.Remove(journalFile); err != nil {
			return nil, fmt.Errorf("remove foreign journal: %w", err)
		}
	}
	// O_NOFOLLOW：不跟随符号链接；O_NONBLOCK：防止 FIFO 让 open 一直阻塞
	f, err := root.OpenFile(journalFile, os.O_WRONLY|os.O_APPEND|os.O_CREATE|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0o644)
	if err != nil {
		return nil, err
	}
	// 检查和打开之间文件可能又被换掉，打开后再确认一次
	fi, err := f.Stat()
	if err != nil || !journalOwned(fi) {
		f.Close()
		return nil, errors.New("journal is not a regular file owned by the server")
	}
	_ = f.Chmod(0o644) // 不受 umask 影响，沙箱用户可读
	return f, nil
}

// journalOwned 是服务进程创建的、只有一个链接的普通文件
func journalOwned(fi fs.FileInfo) bool {
	if !fi.Mode().IsRegular() {
		return false
	}
	st, ok := fi.Sys().(*syscall.Stat_t)
	return ok && int(st.Uid) == os.Geteuid() && st.Nlink == 1
}

// rotateJournal 只保留后一半（从整行开始），先写临时文件再改名
func rotateJournal(root *os.Root, maxBytes int64) error {
	f, err := root.OpenFile(journalFile, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return err
	}
	data, err := io.ReadAll(f)
	f.Close()
	if err != nil {
		return err
	}
	keep := data[len(data)-int(min(int64(len(data)), maxBytes/2)):]
	if i := bytes.IndexByte(keep, '\n'); i >= 0 && len(keep) < len(data) {
		keep = keep[i+1:]
	}
	tmp := journalFile + ".tmp-" + rand.Text()
	out, err := root.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		return err
	}
	_, werr := out.Write(keep)
	if err := errors.Join(werr, out.Chmod(0o644), out.Close()); err != nil {
		_ = root.Remove(tmp)
		return err
	}
	if err := root.Rename(tmp, journalFile); err != nil {
		_ = root.Remove(tmp)
		return err
	}
	return nil
}

// headBytes 保留开头最多 n 字节，不切断 UTF-8 字符
func headBytes(s string, n int) (string, bool) {
	if len(s) <= n {
		return s, false
	}
	for n > 0 && !utf8.RuneStart(s[n]) {
		n--
	}
	return s[:n], true
}

// tailBytes 保留结尾最多 n 字节，不切断 UTF-8 字符
func tailBytes(s string, n int) (string, bool) {
	if len(s) <= n {
		return s, false
	}
	i := len(s) - n
	for i < len(s) && !utf8.RuneStart(s[i]) {
		i++
	}
	return s[i:], true
}
