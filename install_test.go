package main

import (
	"os"
	"regexp"
	"testing"
)

// install.sh 里的 compose 要把服务支持的配置都传进容器，生成的 .env 里也要列出来，否则用户改了不生效或不知道能改
func TestInstallScriptCoversConfig(t *testing.T) {
	read := func(name string) string {
		b, err := os.ReadFile(name)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	config, script := read("config.go"), read("install.sh")
	// 安装脚本固定好的，不给用户改
	internal := map[string]bool{
		"SANDBOX_LISTEN": true, "SANDBOX_IMAGE": true, "SANDBOX_MOUNT_TARGET": true, "SANDBOX_USER_MOUNT_TARGET": true,
		"SANDBOX_UID": true, "SANDBOX_GID": true,
		"SANDBOX_PROXY_LISTEN": true, "SANDBOX_PROXY_NETWORK": true, "SANDBOX_PROXY_URL": true,
	}
	seen := map[string]bool{}
	for _, m := range regexp.MustCompile(`"(SANDBOX_[A-Z_]+)"`).FindAllStringSubmatch(config, -1) {
		name := m[1]
		if seen[name] || internal[name] {
			continue
		}
		seen[name] = true
		c := regexp.MustCompile(`(?m)^      ` + name + `: \$\{` + name + `(?::[-?]([^}]*))?\}`).FindStringSubmatch(script)
		if c == nil {
			t.Errorf("%s 没有写进 install.sh 的 write_compose", name)
			continue
		}
		e := regexp.MustCompile(`(?m)^` + name + `=(.*)$`).FindStringSubmatch(script)
		if e == nil {
			t.Errorf("%s 没有写进 install.sh 生成的 .env", name)
			continue
		}
		// 值里有 $ 的是安装时生成的，不是固定默认值
		if !regexp.MustCompile(`\$`).MatchString(e[1]) && e[1] != c[1] {
			t.Errorf("%s 的默认值不一致：compose 是 %q，.env 是 %q", name, c[1], e[1])
		}
	}
	if len(seen) < 20 {
		t.Fatalf("只在 config.go 里找到 %d 个配置，检查正则", len(seen))
	}
}
