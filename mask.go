package main

import (
	"slices"
	"strings"
)

// 输出脱敏：exec 输出、read_file 内容、edit_file 的 diff 里出现 secret 环境变量的原值时替换成 ***，
// 防止 key 被无意中打印出来（env、报错信息、调试日志）进入对话记录和日志。
// 只做原文精确匹配，换个编码输出就能绕过，不是安全边界，见 docs/auth-api.md 3.5。

const (
	maskText   = "***"
	minMaskLen = 8 // 太短的值跳过，避免误伤正常输出
)

type masker struct {
	frags  []string // 要替换的片段
	maxLen int      // 最长片段的字节数
}

// newMasker 多行的值（如 PEM 私钥）按行拆开匹配，替换后不改变行数，read_file 的行号仍然正确
func newMasker(secrets []string) *masker {
	mk := &masker{}
	seen := map[string]bool{}
	for _, s := range secrets {
		for _, line := range strings.Split(s, "\n") {
			line = strings.TrimSuffix(line, "\r")
			if len(line) < minMaskLen || seen[line] {
				continue
			}
			seen[line] = true
			mk.frags = append(mk.frags, line)
			mk.maxLen = max(mk.maxLen, len(line))
		}
	}
	return mk
}

// extra 是截断前需要多采集的字节数，保证截断位置上的 secret 能被完整识别
func (mk *masker) extra() int {
	if mk == nil {
		return 0
	}
	return mk.maxLen
}

func (mk *masker) mask(s string) string {
	out, _ := mk.apply(s, -1)
	return out
}

// apply 替换 s 里的 secret。limit >= 0 时只保留原文前 limit 字节对应的内容，
// 跨过 limit 的 secret 整个替换掉，不会漏出前半截；返回是否丢弃了内容
func (mk *masker) apply(s string, limit int) (string, bool) {
	var spans [][2]int
	if mk != nil {
		for _, f := range mk.frags {
			spans = appendMatches(spans, s, f)
		}
	}
	if len(spans) == 0 {
		if limit >= 0 && len(s) > limit {
			return s[:limit], true
		}
		return s, false
	}
	slices.SortFunc(spans, func(a, b [2]int) int { return a[0] - b[0] })
	merged := spans[:1]
	for _, sp := range spans[1:] {
		if last := &merged[len(merged)-1]; sp[0] <= last[1] {
			last[1] = max(last[1], sp[1])
		} else {
			merged = append(merged, sp)
		}
	}

	var b strings.Builder
	pos := 0
	for _, sp := range merged {
		if limit >= 0 && sp[0] >= limit {
			break
		}
		b.WriteString(s[pos:sp[0]])
		b.WriteString(maskText)
		pos = sp[1]
	}
	end := len(s)
	if limit >= 0 && end > limit {
		end = max(limit, pos)
	}
	b.WriteString(s[pos:end])
	return b.String(), end < len(s)
}

// appendMatches 追加 f 在 s 里出现的区间，同一个片段重叠出现时合并成一个区间
func appendMatches(spans [][2]int, s, f string) [][2]int {
	base := len(spans)
	for i := 0; i <= len(s)-len(f); {
		j := strings.Index(s[i:], f)
		if j < 0 {
			break
		}
		start, end := i+j, i+j+len(f)
		if n := len(spans); n > base && start <= spans[n-1][1] {
			spans[n-1][1] = end
		} else {
			spans = append(spans, [2]int{start, end})
		}
		i = start + 1
	}
	return spans
}
