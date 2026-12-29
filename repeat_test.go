package main

import (
	"errors"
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
