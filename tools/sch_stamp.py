# -*- coding: utf-8 -*-
"""B21-2：几何新鲜度戳（sch_render_golden 生产、sch_lint 校验）。

sch_lint 不渲染，只读 test/out/schematic/v2-progress/ 的 render-report.json +
*.geom.json。若几何是旧代码渲染的，lint 会给假分数（B21 之前实测：同一工作区
拿到 blocker=23，真实终态是 10）。所以：
  * render_one 落盘时带上 {"head": <git rev-parse HEAD>,
    "code_mtime_max": <scripts/*.py 与 tools/*.py 顶层 mtime 最大值>}；
  * sch_lint 启动时比对：HEAD 不同或代码比渲染新 → 不打分，exit 2。

沙箱禁管道：所有 subprocess 一律重定向落盘再读（任务书 §1.2）。
"""
import os
import subprocess
import tempfile

_GIT_FALLBACK = r"C:\Users\GGY10\.dsh\dsh-ops\bash-ipc\a8b698804f9679eb8ec94e0a\bin\git.exe"


def _git_out(args, cwd):
    """跑 git 子命令并返回 stdout（重定向落盘，不用 capture_output）。"""
    last_err = None
    for exe in ("git", _GIT_FALLBACK):
        tmpdir = tempfile.mkdtemp(prefix="schstamp-")
        out_path = os.path.join(tmpdir, "out.txt")
        err_path = os.path.join(tmpdir, "err.txt")
        try:
            with open(out_path, "w", encoding="utf-8") as fo, \
                    open(err_path, "w", encoding="utf-8") as fe:
                proc = subprocess.run([exe] + args, cwd=cwd, stdout=fo,
                                      stderr=fe)
            if proc.returncode == 0:
                with open(out_path, "r", encoding="utf-8",
                          errors="replace") as fh:
                    return fh.read().strip()
            last_err = "exit %d" % proc.returncode
        except OSError as exc:  # git 不在 PATH 等
            last_err = str(exc)
    raise RuntimeError("git %s 失败：%s" % (args, last_err))


def head(cwd):
    """当前 HEAD sha；git 不可用返回 None（校验侧视为过期，fail-closed）。"""
    try:
        return _git_out(["rev-parse", "HEAD"], cwd) or None
    except RuntimeError:
        return None


def code_mtime_max(root):
    """scripts/ 与 tools/ 顶层 *.py 的最大 mtime（int 秒）。只看顶层——
    tools/probes_v2 等子目录是别的车道，不参与新鲜度。"""
    latest = 0.0
    for sub in ("scripts", "tools"):
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for name in os.listdir(base):
            if name.endswith(".py"):
                try:
                    latest = max(latest, os.path.getmtime(os.path.join(base,
                                                                       name)))
                except OSError:
                    pass
    return int(latest)


def build(root):
    """渲染侧：生成 stamp。git 不可用时 head 记 "unknown"（校验侧 fail-closed）。"""
    try:
        sha = head(root) or "unknown"
    except Exception:
        sha = "unknown"
    return {"head": sha, "code_mtime_max": code_mtime_max(root)}


def is_stale(root, stamp):
    """校验侧。stamp 缺失/损坏/HEAD 不一致/代码比渲染新 → True（不许静默打分）。"""
    if not isinstance(stamp, dict) or not stamp.get("head") \
            or "code_mtime_max" not in stamp:
        return True
    if stamp["head"] == "unknown":
        return True
    if head(root) != stamp["head"]:
        return True
    return code_mtime_max(root) > int(stamp["code_mtime_max"])
