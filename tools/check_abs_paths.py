#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B5 发布卫生：扫描源码目录，禁止出现开发机专属绝对路径字样。

验收口径（v1.7.1 D 发布卫生）：对三个禁词做 grep 必须 0 命中。
退出码：0 = 无命中；1 = 有命中（打印每个命中的 file:line:content）。

故意排除的目录：
  - test/out/（运行时产物，历史证据文件不算）
  - docs/（文档里提到开发机名正常）
  - *.md（文档类）、*.json（运行时快照）
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

SCAN_ROOTS = [
    os.path.join(ROOT, "scripts"),
    os.path.join(ROOT, "tools"),
    os.path.join(ROOT, "lib"),
    os.path.join(ROOT, "index.js"),
]

# v1.7.1 D 发布卫生：三个禁词（运行时拼接，避免自命中）
_PARTS = [
    "mech" + "-iteration",
    "v17" + "-probe",
    "DSH" + "work",
]
PATTERN = re.compile("|".join(_PARTS), re.IGNORECASE)

ALLOWED_EXTS = {".py", ".js", ".mjs", ".cjs", ".ts"}
ALLOWED_NAMES = {"index.js"}

EXCLUDE_DIRS = {"out", "tmp", "__pycache__", ".pylibs"}


def check(root):
    hits = []
    if os.path.isfile(root):
        files = [root]
    else:
        files = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
            for fname in filenames:
                ext = os.path.splitext(fname)[1].lower()
                if ext in ALLOWED_EXTS or fname in ALLOWED_NAMES:
                    files.append(os.path.join(dirpath, fname))
    for path in files:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for ln, line in enumerate(handle, 1):
                    if PATTERN.search(line):
                        hits.append((path, ln, line.rstrip()))
        except OSError:
            pass
    return hits


def main():
    total = []
    for root in SCAN_ROOTS:
        if os.path.exists(root):
            total.extend(check(root))
    if total:
        for path, ln, content in total:
            rel = os.path.relpath(path, ROOT)
            print("  %s:%d  %s" % (rel, ln, content[:160]))
        print("\nB5 绝对路径检查：**命中 %d 条**（必须为 0）" % len(total))
        return 1
    print("B5 绝对路径检查：0 命中（三个禁词）—— 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
