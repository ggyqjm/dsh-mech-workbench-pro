# -*- coding: utf-8 -*-
r"""`.pylibs` 纯度门（P0）：随包 vendored 依赖只许放**纯 Python** 包。

为什么要有这道门
----------------
`lib/python.js` 会把 `.pylibs` 插到子进程 `sys.path` 的最前面，于是 `.pylibs` 里
任何**同名的编译型包都会遮蔽解释器自带的那个**。2026-11-07 就踩过一次：有人为了
装 pymupdf 把 numpy 2.5.4（cp313 wheel）解进了 `.pylibs`，结果随包的 Python 3.12
`import numpy` 直接失败（`No module named 'numpy._core._multiarray_umath'`），
`resolvePython()` 从此拒绝随包运行时、**静默**把全部 Python 调用改派到别的插件
（vision-toolkit）的 3.13 venv。功能看着还能用，但只要那个 venv 消失，全学科 op 一起挂。

判据
----
1. `.pylibs/numpy*` 必须不存在（numpy 一律来自解释器，不 vendor）。
2. `sys.path` 里加入 `.pylibs` 后，`numpy` 必须**从 .pylibs 之外**解析到。
3. 上一步解析到的 numpy 必须能真正 import（ABI 与当前解释器匹配）。
4. `.pylibs` 里的二进制扩展（.pyd/.so/.dll）只允许出现在白名单包内。
5. 白名单之外一旦出现 `.pyd`，报出全部路径，便于直接删。

退出码：全过 0；任一项不过 1。
"""
import importlib
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PYLIBS = os.path.join(ROOT, ".pylibs")

# 唯一允许带二进制的包：pymupdf（tikz 链要它把 PDF 转 PNG，且它是 cp313-only，
# 只能在解析出的 3.13 解释器里用）。任何新增项都必须在这里登记并说明理由。
BINARY_ALLOW = {"pymupdf"}

BIN_EXT = (".pyd", ".so", ".dll")

failures = []
checks = []


def check(name, ok, detail=""):
    checks.append((name, bool(ok), detail))
    if not ok:
        failures.append((name, detail))


def main():
    # 1) .pylibs 里不许有 numpy 的任何形态
    offenders = []
    if os.path.isdir(PYLIBS):
        for entry in sorted(os.listdir(PYLIBS)):
            low = entry.lower()
            if low == "numpy" or low.startswith("numpy.") or low.startswith("numpy-"):
                offenders.append(entry)
    check("`.pylibs` 内无 numpy（numpy 必须来自解释器）", not offenders,
          "发现：%s" % ", ".join(offenders) if offenders else "干净")

    # 2) 把 .pylibs 插到 sys.path 最前，numpy 仍须解析到 .pylibs 之外
    if PYLIBS not in sys.path:
        sys.path.insert(0, PYLIBS)
    spec = importlib.util.find_spec("numpy")
    origin = getattr(spec, "origin", None) or ""
    outside = bool(origin) and not os.path.abspath(origin).startswith(os.path.abspath(PYLIBS))
    check("numpy 解析结果在 .pylibs 之外", outside, "origin=%s" % origin)

    # 3) 解析到的 numpy 必须真的能 import（ABI 匹配）
    ver, err = None, None
    try:
        importlib.invalidate_caches()
        np = importlib.import_module("numpy")
        ver = getattr(np, "__version__", "?")
    except Exception as exc:  # noqa: BLE001 —— 这里就是要抓任何导入失败
        err = "%s: %s" % (type(exc).__name__, str(exc)[:200])
    check("numpy 能真正 import", ver is not None, "版本 %s" % ver if ver else err)

    # 4/5) 二进制扩展只许出现在白名单包内
    bad_bins = []
    if os.path.isdir(PYLIBS):
        for dirpath, _dirnames, filenames in os.walk(PYLIBS):
            for fn in filenames:
                if not fn.lower().endswith(BIN_EXT):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fn), PYLIBS)
                top = rel.replace("\\", "/").split("/", 1)[0]
                if top not in BINARY_ALLOW:
                    bad_bins.append(rel.replace("\\", "/"))
    check("二进制扩展只在白名单包内（%s）" % ", ".join(sorted(BINARY_ALLOW)),
          not bad_bins,
          "越界 %d 个：%s" % (len(bad_bins), ", ".join(bad_bins[:8])) if bad_bins else "干净")

    width = 78
    print("=" * width)
    print(".pylibs 纯度门（随包 vendored 依赖只许纯 Python）")
    print("=" * width)
    for name, ok, detail in checks:
        print("%s  %s" % ("PASS" if ok else "FAIL", name))
        if detail:
            print("      %s" % detail)
    print("-" * width)
    if failures:
        print("pylibs 纯度门：%d/%d 通过，%d 项失败" % (len(checks) - len(failures), len(checks), len(failures)))
        print("修法：删掉越界的目录/文件；需要新包请进 BINARY_ALLOW 并写明理由。")
        return 1
    print("pylibs 纯度门：%d/%d 通过" % (len(checks), len(checks)))
    return 0


if __name__ == "__main__":
    sys.exit(main())