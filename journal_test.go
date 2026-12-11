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
	path := filepath.Join(m.cfg.DataRoot, "u1", "journal", "c1", journalFile)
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

func TestJournalNoSessionGoesToScopeDir(t *testing.T) {
	m := newJournalManager(t, 1<<20)
	m.journalExecStart(&ExecRequest{Scope: "u1", Language: "bash", Code: "ls"}, nil)
	if got := readJournal(t, filepath.Join(m.cfg.DataRoot, "u1", "journal", journalScopeDir, journalFile)); len(got) != 1 {
		t.Fatalf("want 1 entry in scope journal dir, got %d", len(got))
	}
}

func TestJournalDisabled(t *testing.T) {
	m := newJournalManager(t, 0)
	if id := m.journalExecStart(&ExecRequest{Scope: "u1", Session: "c1", Language: "bash", Code: "ls"}, nil); id != "" {
		t.Fatalf("disabled journal returned id %q", id)
	}
	m.journalFileOp(fileTarget{Scope: "u1", Session: "c1"}, "file_write", "a.txt", nil)
	if _, err := os.Stat(filepath.Join(m.cfg.DataRoot, "u1", "journal", "c1", journalFile)); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("journal should not exist: %v", err)
	}
}

// 日志写在沙箱挂载之外：对话目录和长期空间里都不会出现日志，旧版本留在对话目录里的 .journal.jsonl 不会再被写入
func TestJournalOutsideSandboxMounts(t *testing.T) {
	m := newJournalManager(t, 1<<20)
	work, err := m.workspaceDir("u1", "c1")
	if err != nil {
		t.Fatal(err)
	}
	legacy := filepath.Join(work, ".journal.jsonl")
	if err := os.WriteFile(legacy, []byte("old\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	m.journalFileOp(fileTarget{Scope: "u1", Session: "c1"}, "file_delete", "a.txt", nil)
	m.journalExecStart(&ExecRequest{Scope: "u1", Language: "bash", Code: "ls"}, nil)

	if b, _ := os.ReadFile(legacy); string(b) != "old\n" {
		t.Fatalf("legacy journal in session dir was written: %q", b)
	}
	for _, dir := range []string{work, filepath.Join(m.cfg.DataRoot, "u1", "workspace")} {
		if _, err := os.Stat(filepath.Join(dir, journalFile)); !errors.Is(err, os.ErrNotExist) {
			t.Fatalf("journal must not be inside a sandbox mount (%s): %v", dir, err)
		}
	}
	if got := readJournal(t, filepath.Join(m.cfg.DataRoot, "u1", "journal", "c1", journalFile)); len(got) != 1 || got[0].Path != "a.txt" {
		t.Fatalf("session journal: %+v", got)
	}
}

// 删除对话目录时，这个对话的日志一起删除；其他对话的日志保留
func TestRemoveSessionPurgesJournal(t *testing.T) {
	m := newJournalManager(t, 1<<20)
	for _, s := range []string{"c1", "c2"} {
		m.journalFileOp(fileTarget{Scope: "u1", Session: s}, "file_write", "a.txt", nil)
	}
	if err := m.Remove("u1", "c1", true); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(m.cfg.DataRoot, "u1", "journal", "c1")); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("c1 journal should be removed: %v", err)
	}
	if got := readJournal(t, filepath.Join(m.cfg.DataRoot, "u1", "journal", "c2", journalFile)); len(got) != 1 {
		t.Fatalf("c2 journal should be kept, got %d entries", len(got))
	}
}

func TestJournalRotation(t *testing.T) {
	m := newJournalManager(t, 4096)
	target := fileTarget{Scope: "u1", Session: "c1"}
	for i := 0; i < 200; i++ {
		m.journalFileOp(target, "file_write", strings.Repeat("p", 50), nil)
	}
	path := filepath.Join(m.cfg.DataRoot, "u1", "journal", "c1", journalFile)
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
	got := readJournal(t, filepath.Join(e.root, "u1", "journal", "c1", journalFile))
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
