package main

import (
	"bufio"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func newJournalManager(t *testing.T, maxBytes int64) *Manager {
	t.Helper()
	cfg := &Config{DataRoot: t.TempDir(), UID: os.Getuid(), GID: os.Getgid(), JournalMaxBytes: maxBytes}
	return &Manager{cfg: cfg, sandboxes: map[sandboxKey]*sandbox{}}
}

func readJournal(t *testing.T, path string) []journalEntry {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	var out []journalEntry
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 1<<20), 1<<20)
	for sc.Scan() {
		var e journalEntry
		if err := json.Unmarshal(sc.Bytes(), &e); err != nil {
			t.Fatalf("bad journal line %q: %v", sc.Text(), err)
		}
		out = append(out, e)
	}
	return out
}

func TestJournalExecStartEnd(t *testing.T) {
	m := newJournalManager(t, 1<<20)
	mk := newMasker([]string{"sk-very-secret-value"})
	req := &ExecRequest{Scope: "u1", Session: "c1", Language: "bash", Code: "echo sk-very-secret-value\n" + strings.Repeat("x", journalCodeBytes), Timeout: 30}

	id := m.journalExecStart(req, mk)
	path := filepath.Join(m.cfg.DataRoot, "u1", "sessions", "c1", journalFile)
	// 执行前就已经记下命令
	got := readJournal(t, path)
	if len(got) != 1 || got[0].Event != "exec_start" || got[0].ID != id {
		t.Fatalf("after start: %+v", got)
	}
	if strings.Contains(got[0].Code, "sk-very-secret-value") || !strings.HasPrefix(got[0].Code, "echo ***\n") {
		t.Fatalf("code not masked: %.40q", got[0].Code)
	}
	if !got[0].CodeTruncated || len(got[0].Code) > journalCodeBytes {
		t.Fatalf("code not truncated: len=%d truncated=%v", len(got[0].Code), got[0].CodeTruncated)
	}

	res := &ExecResult{
		ExitCode: 0, DurationMs: 42, Stdout: strings.Repeat("a", journalTailBytes) + "END", Stderr: "warn",
		NeedsUserAction: []userAction{{Host: "example.com", Port: 443}},
	}
	m.journalExecEnd(req, id, mk, res, nil)
	got = readJournal(t, path)
	if len(got) != 2 {
		t.Fatalf("want 2 entries, got %d", len(got))
	}
	end := got[1]
	if end.Event != "exec_end" || end.ID != id || end.ExitCode == nil || *end.ExitCode != 0 || end.DurationMs != 42 {
		t.Fatalf("bad end entry: %+v", end)
	}
	if !strings.HasSuffix(end.Stdout, "END") || len(end.Stdout) > journalTailBytes || !end.OutputTruncated {
		t.Fatalf("stdout should keep the tail: len=%d truncated=%v", len(end.Stdout), end.OutputTruncated)
	}
	if end.Stderr != "warn" || len(end.Blocked) != 1 || end.Blocked[0] != "example.com:443" {
		t.Fatalf("bad end entry: %+v", end)
	}

	// 出错时记下脱敏后的错误
	id2 := m.journalExecStart(req, mk)
	m.journalExecEnd(req, id2, mk, nil, errors.New("create exec: token sk-very-secret-value rejected"))
	got = readJournal(t, path)
	if e := got[len(got)-1]; e.Error != "create exec: token *** rejected" || e.ExitCode != nil {
		t.Fatalf("bad error entry: %+v", e)
	}

	fi, err := os.Stat(path)
	if err != nil || fi.Mode().Perm() != 0o644 {
		t.Fatalf("journal should be 0644: %v %v", fi.Mode(), err)
	}
}

func TestJournalNoSessionGoesToScopeWorkspace(t *testing.T) {
	m := newJournalManager(t, 1<<20)
	m.journalExecStart(&ExecRequest{Scope: "u1", Language: "bash", Code: "ls"}, nil)
	if got := readJournal(t, filepath.Join(m.cfg.DataRoot, "u1", "workspace", journalFile)); len(got) != 1 {
		t.Fatalf("want 1 entry in scope workspace, got %d", len(got))
	}
}

func TestJournalDisabled(t *testing.T) {
	m := newJournalManager(t, 0)
	if id := m.journalExecStart(&ExecRequest{Scope: "u1", Session: "c1", Language: "bash", Code: "ls"}, nil); id != "" {
		t.Fatalf("disabled journal returned id %q", id)
	}
	m.journalFileOp(fileTarget{Scope: "u1", Session: "c1"}, "file_write", "a.txt", nil)
	if _, err := os.Stat(filepath.Join(m.cfg.DataRoot, "u1", "sessions", "c1", journalFile)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("journal should not exist: %v", err)
	}
}

// 沙箱用户把日志换成符号链接或自己的文件时，服务端不能写到链接目标里，而是重建自己的文件
func TestJournalReplacesForeignFiles(t *testing.T) {
	m := newJournalManager(t, 1<<20)
	dir, err := m.workspaceDir("u1", "c1")
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, journalFile)
	outside := filepath.Join(t.TempDir(), "victim")
	if err := os.WriteFile(outside, []byte("keep\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(outside, path); err != nil {
		t.Fatal(err)
	}
	m.journalFileOp(fileTarget{Scope: "u1", Session: "c1"}, "file_delete", "a.txt", nil)
	if b, _ := os.ReadFile(outside); string(b) != "keep\n" {
		t.Fatalf("symlink target was written: %q", b)
	}
	if li, err := os.Lstat(path); err != nil || !li.Mode().IsRegular() {
		t.Fatalf("journal should be a regular file again: %v %v", li, err)
	}

	// 硬链接：两个链接的文件不是服务端自己独占的，重建
	other := filepath.Join(dir, "other")
	if err := os.Link(path, other); err != nil {
		t.Fatal(err)
	}
	m.journalFileOp(fileTarget{Scope: "u1", Session: "c1"}, "file_delete", "b.txt", nil)
	if got := readJournal(t, other); len(got) != 1 {
		t.Fatalf("hard-linked file should not receive new entries, got %d", len(got))
	}
	if got := readJournal(t, path); len(got) != 1 || got[0].Path != "b.txt" {
		t.Fatalf("journal should be recreated: %+v", got)
	}
}

func TestJournalRotation(t *testing.T) {
	m := newJournalManager(t, 4096)
	target := fileTarget{Scope: "u1", Session: "c1"}
	for i := 0; i < 200; i++ {
		m.journalFileOp(target, "file_write", strings.Repeat("p", 50), nil)
	}
	path := filepath.Join(m.cfg.DataRoot, "u1", "sessions", "c1", journalFile)
	fi, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if fi.Size() > 4096 {
		t.Fatalf("journal not rotated: %d bytes", fi.Size())
	}
	// 每一行都是完整的 JSON（readJournal 会校验）
	if got := readJournal(t, path); len(got) == 0 {
		t.Fatal("rotation dropped everything")
	}
	if matches, _ := filepath.Glob(path + ".tmp-*"); len(matches) != 0 {
		t.Fatalf("temp files left behind: %v", matches)
	}
}

// 文件接口的操作都会记录
func TestJournalFileEndpoints(t *testing.T) {
	e := newTestEnv(t)
	e.m.cfg.JournalMaxBytes = 1 << 20
	if code, _ := e.do(t, "PUT", "/v1/files/u1/gen.py?session=c1", "print(1)\n"); code != 0 {
		t.Fatalf("upload code %d", code)
	}
	if code, _ := e.do(t, "GET", "/v1/files/u1/gen.py?session=c1&view=text", ""); code != 0 {
		t.Fatalf("read code %d", code)
	}
	if code, _ := e.do(t, "PATCH", "/v1/files/u1/gen.py?session=c1", `{"edits":[{"old":"1","new":"2"}]}`); code != 0 {
		t.Fatalf("edit code %d", code)
	}
	if code, _ := e.do(t, "DELETE", "/v1/files/u1/gen.py?session=c1", ""); code != 0 {
		t.Fatalf("delete code %d", code)
	}
	got := readJournal(t, filepath.Join(e.root, "u1", "sessions", "c1", journalFile))
	var events []string
	for _, j := range got {
		events = append(events, j.Event+":"+j.Path)
	}
	want := "file_write:gen.py file_read:gen.py file_edit:gen.py file_delete:gen.py"
	if strings.Join(events, " ") != want {
		t.Fatalf("events = %v, want %s", events, want)
	}
	if got[0].Size == nil || *got[0].Size != 9 || got[1].Lines != "1-1/1" || got[2].Replacements == nil || *got[2].Replacements != 1 {
		t.Fatalf("bad details: %+v", got)
	}
}

func TestHeadTailBytesKeepUTF8(t *testing.T) {
	s := "中文中文"
	if h, cut := headBytes(s, 4); h != "中" || !cut {
		t.Fatalf("headBytes = %q %v", h, cut)
	}
	if tl, cut := tailBytes(s, 4); tl != "文" || !cut {
		t.Fatalf("tailBytes = %q %v", tl, cut)
	}
	if h, cut := headBytes("ab", 4); h != "ab" || cut {
		t.Fatalf("headBytes short = %q %v", h, cut)
	}
}
