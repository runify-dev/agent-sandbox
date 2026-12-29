package main

import (
	"errors"
	"slices"
	"strings"
	"testing"
)

func TestRepeatTracker(t *testing.T) {
	var tr repeatTracker
	key := sandboxKey{Scope: "u", Session: "c"}
	req := &ExecRequest{Language: "bash", Code: "python3 check.py"}
	run := func(stdout string) (*ExecResult, error) {
		if err := tr.check(key, req); err != nil {
			return nil, err
		}
		res := &ExecResult{Stdout: stdout}
		tr.record(key, req, res)
		return res, nil
	}

	for i := 1; i < repeatRefuseAt; i++ {
		res, err := run("corr -0.98\n")
		if err != nil {
			t.Fatalf("run %d refused: %v", i, err)
		}
		if got := res.Notice != ""; got != (i >= repeatNoticeAt) {
			t.Fatalf("run %d: notice=%q", i, res.Notice)
		}
	}
	_, err := run("corr -0.98\n")
	var ae *apiError
	if !errors.As(err, &ae) || ae.code != CodeRepeatedExec {
		t.Fatalf("run %d: want CodeRepeatedExec, got %v", repeatRefuseAt, err)
	}

	// 换一段代码就能执行，计数从头开始
	other := &ExecRequest{Language: "bash", Code: "python3 check.py --rescale"}
	if err := tr.check(key, other); err != nil {
		t.Fatalf("different code refused: %v", err)
	}
	res := &ExecResult{Stdout: "ok"}
	tr.record(key, other, res)
	if res.Notice != "" {
		t.Fatalf("different code got notice %q", res.Notice)
	}
	if err := tr.check(key, req); err != nil {
		t.Fatalf("original code still refused after a different one: %v", err)
	}
}

func TestRepeatTrackerOutputChangeResets(t *testing.T) {
	var tr repeatTracker
	key := sandboxKey{Scope: "u", Session: "c"}
	req := &ExecRequest{Language: "bash", Code: "tail -1 render.log"}
	// 轮询：输出在变就不算重复
	for i := range repeatRefuseAt * 2 {
		if err := tr.check(key, req); err != nil {
			t.Fatalf("poll %d refused: %v", i, err)
		}
		res := &ExecResult{Stdout: strings.Repeat("#", i)}
		tr.record(key, req, res)
		if res.Notice != "" {
			t.Fatalf("poll %d got notice", i)
		}
	}
}

func TestRepeatTrackerSessionsIndependent(t *testing.T) {
	var tr repeatTracker
	req := &ExecRequest{Language: "bash", Code: "ls"}
	a, b := sandboxKey{Scope: "u", Session: "a"}, sandboxKey{Scope: "u", Session: "b"}
	for range repeatRefuseAt - 1 {
		tr.record(a, req, &ExecResult{Stdout: "x"})
	}
	if tr.check(a, req) == nil {
		t.Fatal("session a should be refused")
	}
	if err := tr.check(b, req); err != nil {
		t.Fatalf("session b refused: %v", err)
	}
	tr.reset(a)
	if err := tr.check(a, req); err != nil {
		t.Fatalf("session a refused after reset: %v", err)
	}
}

// 改完文件再跑同一条命令是正常的调试，写入和编辑后都要重新计数
func TestRepeatTrackerFileChangeResets(t *testing.T) {
	c1, c2 := sandboxKey{Scope: "u1", Session: "c1"}, sandboxKey{Scope: "u1", Session: "c2"}
	other := sandboxKey{Scope: "u2", Session: "c1"}
	req := &ExecRequest{Language: "bash", Code: "python3 build.py"}
	const (
		write = "print(1)\n"
		edit  = `{"edits":[{"old":"1","new":"2"}]}`
		noop  = `{"edits":[{"old":"1","new":"2"},{"old":"2","new":"1"}]}`
		miss  = `{"edits":[{"old":"nope","new":"2"}]}`
	)
	for _, tc := range []struct {
		name, method, path, body string
		reset                    []sandboxKey
	}{
		{"write", "PUT", "/v1/files/u1/build.py?session=c1", write, []sandboxKey{c1}},
		{"edit", "PATCH", "/v1/files/u1/build.py?session=c1", edit, []sandboxKey{c1}},
		{"edit without change", "PATCH", "/v1/files/u1/build.py?session=c1", noop, nil},
		{"failed edit", "PATCH", "/v1/files/u1/build.py?session=c1", miss, nil},
		{"read", "GET", "/v1/files/u1/build.py?session=c1&view=text", "", nil},
		{"write user space", "PUT", "/v1/files/u1/lib.py", write, []sandboxKey{c1, c2}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			e := newTestEnv(t)
			e.sessionFile(t, "build.py", write, 0o644)
			keys := []sandboxKey{c1, c2, other}
			for _, k := range keys {
				for range repeatRefuseAt - 1 {
					e.m.repeats.record(k, req, &ExecResult{Stderr: "same error"})
				}
				if e.m.repeats.check(k, req) == nil {
					t.Fatalf("%v should be refused before the request", k)
				}
			}
			e.do(t, tc.method, tc.path, tc.body)
			for _, k := range keys {
				allowed := e.m.repeats.check(k, req) == nil
				if want := slices.Contains(tc.reset, k); allowed != want {
					t.Errorf("%v: allowed=%v, want %v", k, allowed, want)
				}
			}
		})
	}
}
