#!/usr/bin/env python3
"""按清单下载模型文件并校验 SHA256（构建镜像时用）。

用法：python3 fetch-model.py <清单.sha256> <下载根地址> <目标目录>
清单每行是 `sha256  相对路径`（sha256sum 的格式）。文件从 <下载根地址>/<相对路径> 下载，
任何一个文件下载失败或校验不一致，退出码就不是 0，构建随之失败。
"""
import hashlib
import os
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def fetch(base, dest, sha, rel):
    out = os.path.join(dest, rel)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    url = base.rstrip("/") + "/" + urllib.parse.quote(rel)
    for attempt in range(5):
        try:
            h = hashlib.sha256()
            with urllib.request.urlopen(url, timeout=120) as r, open(out, "wb") as f:
                for chunk in iter(lambda: r.read(1 << 20), b""):
                    h.update(chunk)
                    f.write(chunk)
            if h.hexdigest() == sha:
                return None
            err = "SHA256 不一致"
        except Exception as e:  # 网络错误重试
            err = repr(e)
        time.sleep(2 * (attempt + 1))
    return f"{rel}: {err}"


def main():
    manifest, base, dest = sys.argv[1:4]
    items = []
    for line in open(manifest, encoding="utf-8"):
        sha, rel = line.rstrip("\n").split("  ", 1)
        if rel.startswith("/") or ".." in rel.split("/"):
            sys.exit(f"清单里有不安全的路径：{rel}")
        items.append((sha, rel))
    with ThreadPoolExecutor(8) as ex:
        errors = [e for e in ex.map(lambda it: fetch(base, dest, *it), items) if e]
    if errors:
        print("下载或校验失败：", *errors[:20], sep="\n  ", file=sys.stderr)
        sys.exit(1)
    print(f"{len(items)} 个文件下载完成，SHA256 全部一致 → {dest}")


if __name__ == "__main__":
    main()
