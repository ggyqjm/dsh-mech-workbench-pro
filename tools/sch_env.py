#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B0：viz_schematic 环境自检（把环境类返工挡在开工前）。

用法：
    python tools/sch_env.py [--json out.json]

检查项：
  1. Python 版本与解释器路径（出图必须用带 matplotlib 的 3.13 解释器）
  2. matplotlib 版本（期望 3.x，基线 3.11.2）
  3. .pylibs 存在且 schemdraw 可导入（并被要求只在旧路径使用）
  4. 沙箱禁 CreatePipe：subprocess capture_output 是否可用（失败不算错，
     但必须显式告诉调用方改走 MECH_NO_PIPE=1 落盘重定向）
  5. 输出目录可写（临时目录 + test/out）
  6. 配置文件/字体链（figure.resolve_math_options）可调用
"""
import json
import os
import subprocess
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PYLIBS = os.path.join(ROOT, ".pylibs")


def _check(name, ok, note):
    return {"name": name, "pass": bool(ok), "note": str(note)}


def main(argv):
    out_json = None
    if "--json" in argv:
        idx = argv.index("--json")
        if idx + 1 < len(argv):
            out_json = argv[idx + 1]
    checks = []

    checks.append(_check("python>=3.9", sys.version_info >= (3, 9),
                         sys.version.split()[0]))
    checks.append(_check("解释器绝对路径", os.path.isabs(sys.executable), sys.executable))

    try:
        import matplotlib
        checks.append(_check("matplotlib 可导入", True, matplotlib.__version__))
        mpl_ver = matplotlib.__version__
    except Exception as exc:
        checks.append(_check("matplotlib 可导入", False, "%s: %s" % (type(exc).__name__, exc)))
        mpl_ver = None

    checks.append(_check(".pylibs 存在", os.path.isdir(PYLIBS), PYLIBS))
    if PYLIBS not in sys.path:
        sys.path.insert(0, PYLIBS)
    try:
        import schemdraw
        checks.append(_check("schemdraw 可导入（仅旧路径）", True,
                             getattr(schemdraw, "__version__", "?")))
    except Exception as exc:
        checks.append(_check("schemdraw 可导入（仅旧路径）", False,
                             "%s: %s" % (type(exc).__name__, exc)))

    # 沙箱 pipe 能力：只探测，不要求通过
    pipe_ok, pipe_note = True, "subprocess pipe 可用"
    try:
        proc = subprocess.run([sys.executable, "-c", "print('ok')"],
                              capture_output=True, text=True, timeout=15)
        pipe_ok = proc.returncode == 0 and "ok" in (proc.stdout or "")
        if not pipe_ok:
            pipe_note = "退出码 %s / stdout=%r" % (proc.returncode, (proc.stdout or "")[:60])
    except Exception as exc:
        pipe_ok = False
        pipe_note = "%s: %s" % (type(exc).__name__, exc)
    checks.append(_check("subprocess capture_output（可用则无需 MECH_NO_PIPE）",
                         pipe_ok, pipe_note))

    # 落盘重定向（MECH_NO_PIPE 模式的实际机制）
    redirect_ok, redirect_note = True, "临时文件重定向可用"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            stdout_path = os.path.join(tmp, "o.txt")
            stderr_path = os.path.join(tmp, "e.txt")
            with open(stdout_path, "w", encoding="utf-8") as fo, \
                    open(stderr_path, "w", encoding="utf-8") as fe:
                proc = subprocess.run([sys.executable, "-c", "print('ok')"],
                                      stdout=fo, stderr=fe, timeout=15)
            with open(stdout_path, "r", encoding="utf-8") as handle:
                redirect_ok = proc.returncode == 0 and "ok" in handle.read()
    except Exception as exc:
        redirect_ok = False
        redirect_note = "%s: %s" % (type(exc).__name__, exc)
    checks.append(_check("MECH_NO_PIPE 落盘重定向", redirect_ok, redirect_note))

    out_dir = os.path.join(ROOT, "test", "out", "schematic", "v2-progress")
    try:
        os.makedirs(out_dir, exist_ok=True)
        probe = os.path.join(out_dir, ".write_probe")
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        os.remove(probe)
        checks.append(_check("输出目录可写", True, out_dir))
    except Exception as exc:
        checks.append(_check("输出目录可写", False, "%s: %s" % (type(exc).__name__, exc)))

    # 字体链
    try:
        scripts = os.path.join(ROOT, "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import figure
        fontset, family, usetex, notes = figure.resolve_math_options({}, None)
        checks.append(_check("figure.resolve_math_options 可调用", True,
                             "family=%s usetex=%s" % (family, usetex)))
    except Exception as exc:
        checks.append(_check("figure.resolve_math_options 可调用", False,
                             "%s: %s" % (type(exc).__name__, exc)))

    ok = all(item["pass"] for item in checks
             if item["name"] != "subprocess capture_output（可用则无需 MECH_NO_PIPE）")
    report = {"ok": ok, "python": sys.executable, "matplotlib": mpl_ver,
              "root": ROOT, "pylibs": PYLIBS,
              "mech_no_pipe_recommended": not pipe_ok,
              "checks": checks}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if out_json:
        with open(out_json, "w", encoding="utf-8") as handle:
            handle.write(text)
    sys.stdout.write(text)
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        sys.stdout.write(json.dumps({"ok": False, "trace": traceback.format_exc()},
                                    ensure_ascii=False))
        sys.exit(1)
