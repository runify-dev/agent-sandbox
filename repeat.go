package main

import (
	"crypto/sha256"
	"fmt"
	"strconv"
	"sync"
)

// 同一个对话里，模型偶尔会退化成反复发同一条命令：代码一字不差，输出也一模一样，
// 中间没有任何新的推理（见过一次连续 130 次、27 分钟，最后什么都没交付）。
// 外层的 agent 平台不一定有防护，所以在工具这一层打断：
// 连续第 repeatNoticeAt 次得到相同输出时，在结果里加 notice；
// 已经连续 repeatRefuseAt-1 次相同时，同样的代码不再执行，直接返回错误。
// 代码有任何改动、输出有任何变化（比如轮询时进度变了），计数都从头开始；
// 通过文件接口写入或编辑了文件也从头开始：改完脚本再跑同一条命令是正常的调试，不是重复。
const (
	repeatNoticeAt = 3
	repeatRefuseAt = 6
)

type repeatState struct {
	code   [32]byte // language + code
	output [32]byte // stdout + stderr + exit_code + timed_out
	count  int      // 相同代码连续得到相同输出的次数
}

// repeatTracker 零值可用
type repeatTracker struct {
	mu sync.Mutex
	m  map[sandboxKey]*repeatState
}

func repeatCodeHash(req *ExecRequest) [32]byte {
	return sha256.Sum256([]byte(req.Language + "\x00" + req.Code))
}

func repeatOutputHash(res *ExecResult) [32]byte {
	return sha256.Sum256([]byte(res.Stdout + "\x00" + res.Stderr + "\x00" +
		strconv.Itoa(res.ExitCode) + "\x00" + strconv.FormatBool(res.TimedOut)))
}

// check 在执行前调用：同样的代码已经连续多次得到相同输出时返回错误，不再执行
func (t *repeatTracker) check(key sandboxKey, req *ExecRequest) error {
	t.mu.Lock()
	defer t.mu.Unlock()
	st := t.m[key]
	if st == nil || st.code != repeatCodeHash(req) || st.count < repeatRefuseAt-1 {
		return nil
	}
	return &apiError{code: CodeRepeatedExec, msg: fmt.Sprintf(
		"refused: this exact code already ran %d times in a row with identical output; running it again cannot change the result. "+
			"这段代码已经连续执行了 %d 次，输出完全相同，没有再执行。不要再发同样的代码：换一种思路检查问题，"+
			"或者停下来，把目前的结果、卡在哪里告诉用户。", st.count, st.count)}
}

// record 在执行成功后调用，更新计数；连续相同次数达到阈值时在 res 里加 notice
func (t *repeatTracker) record(key sandboxKey, req *ExecRequest, res *ExecResult) {
	code, out := repeatCodeHash(req), repeatOutputHash(res)
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.m == nil {
		t.m = map[sandboxKey]*repeatState{}
	}
	st := t.m[key]
	if st == nil || st.code != code || st.output != out {
		t.m[key] = &repeatState{code: code, output: out, count: 1}
		return
	}
	st.count++
	if st.count >= repeatNoticeAt {
		res.Notice = fmt.Sprintf(
			"这段代码已经连续执行了 %d 次，输出完全相同，再执行一次结果也不会变。"+
				"不要再发同样的代码：换一种思路，或者停下来把目前的结果和卡住的地方告诉用户。"+
				"连续 %d 次相同后会拒绝执行。", st.count, repeatRefuseAt-1)
	}
}

// filesChanged 在文件接口写入或编辑文件后调用，受影响的对话重新计数。
// 长期空间（session 为空）对这个 scope 的所有对话可见，所以全部重新计数
func (t *repeatTracker) filesChanged(scope, session string) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if session != "" {
		delete(t.m, sandboxKey{Scope: scope, Session: session})
		return
	}
	for k := range t.m {
		if k.Scope == scope {
			delete(t.m, k)
		}
	}
}

// reset 在执行出错（服务端错误不算一次结果）和容器销毁时调用
func (t *repeatTracker) reset(key sandboxKey) {
	t.mu.Lock()
	delete(t.m, key)
	t.mu.Unlock()
}
