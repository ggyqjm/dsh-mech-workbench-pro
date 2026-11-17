#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1-A 产品侧 TikZ 工具链：tectonic 引擎与 TeX 缓存的发现 + 编译（离线优先）。

发现顺序（无任何机器相关绝对路径；<repo> = 本文件所在 tools/ 的上一级）：
  tectonic   $MECH_TECTONIC → <repo>/tools/bin/tectonic/tectonic.exe
             → <repo>/tools/bin/tectonic/tectonic → PATH 兜底 → 无
             （$MECH_TECTONIC 一旦设置就是权威覆盖：指向的文件不存在就报缺失，
              不许静默改用别的来源——否则"修好了没"根本说不清）
  tex cache  $MECH_TEX_CACHE → <repo>/tools/tex-cache → 无（同样权威覆盖）

compile_tex()：
  * 必须显式设 TECTONIC_CACHE_DIR（tectonic 0.17 没有 --cache-dir 参数，
    不设会在无用户缓存目录、缺网环境 panic）；
  * 每一回合先加 -C（--only-cached）。已实测：缓存里只有 bundles/、没有
    formats/ 时也能离线编译（tectonic 本地重建 format）；
  * -C 回合失败才允许退一次联网重试，并在结果里标 fetched=true；
  * 错误码：tex_engine_missing / tex_cache_missing / tex_compile_failed
    （detail 附日志尾 20 行）；
  * 尺寸校准与 test/cases/tikz_cases.compile_tikz 同一算法：pass-1（scale 1）
    量长边 → scalebox 校准收敛到 ±0.005cm（scalebox 只有 4 位小数）。

安全约定（Mimosa 审计口径）：对外落盘路径经 _safe_out() 校验（abspath 归一、
拒绝 ".." 路径段、扩展名白名单），校验与落盘在同一函数内收口；编译工作
目录默认系统临时目录。
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

PT_PER_CM = 72.0 / 2.54          # 28.3465
SCALE_PLACEHOLDER = "\\scalebox{1.0000}"   # tikz_emit.emit_tikz 的占位串
ENGINE_TIMEOUT_S = 180           # 单次 tectonic 编译超时（与 tikz_cases 一致）
ENGINE_LOCK_TIMEOUT_S = 300      # v1.7.9 T3：编译锁等待上限（> 单次编译 180s）
LOCK_STALE_S = 540              # v1.7.9 T3：锁龄回收线（3×单次编译超时）
CALIBRATION_ROUNDS = 4           # scalebox 4 位小数 → 校正回合上限
CAL_TOL_CM = 0.005

# v1.7.3 Z7：standalone 单页文档的第一趟 TeX 只会往 .aux 写这两行
# （LaTeX 的 \@abspage@last）。预置成同样的内容后，tectonic 判定 aux 未变、
# 省掉一次纯重复的 TeX 趟（实测每趟约 0.9s，占单次编译的 4 成）。
# 等价性：tectonic 的重跑条件是“aux 变了”，所以预置值与原第一趟产物逐字节
# 相同时，我们这一趟的输入（tex + aux）与原第二趟**完全相同**，产物必然相同；
# 若文档实际写出的 aux 不同，tectonic 照常重跑，行为与未预置时一致。
AUX_SEED = "\\relax \n\\gdef \\@abspage@last{1}\n"

# 占位符防呆：万一上游改了占位串，compile 会静默用 scale=1 出错尺寸的图，
# 编译前显式检查，缺占位符直接报错而不是出一张尺寸不对的图。
_SCALE_RE = re.compile(r"\\scalebox\{([\d.]+)\}")


class ToolchainError(Exception):
    """工具链错误（机器可读 code；detail 给人看的证据）。"""

    def __init__(self, code, message, detail="", missing=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail          # tex_compile_failed 时 = 日志尾 20 行
        self.missing = list(missing or [])

    def to_dict(self):
        out = {"code": self.code, "message": self.message}
        if self.detail:
            out["detail"] = self.detail
        if self.missing:
            out["missing"] = self.missing
        return out


def plugin_root():
    """<repo> 根（tools/ 的上一级）；本文件就在 <repo>/tools/ 下。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def _safe_out(path, ext):
    """输出路径校验：abspath 归一、拒绝含 ".." 的路径段、扩展名白名单。"""
    p = os.path.abspath(os.path.expanduser(str(path)))
    segs = re.split(r"[\\/]+", p)
    if ".." in segs:
        raise ToolchainError("bad_out", "输出路径不允许包含上行路径段（收到 %r）" % path)
    if not p.lower().endswith(ext):
        raise ToolchainError("bad_out", "输出路径必须以 %s 结尾（收到 %r）" % (ext, path))
    return p


def _place_artifact(src, dest, ext):
    """产物落盘：dest 过 _safe_out 校验后才复制，校验与复制同函数收口。"""
    dest = _safe_out(dest, ext)
    if os.path.abspath(dest) == os.path.abspath(src):
        return dest
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    shutil.copyfile(src, dest)
    return dest


def find_tectonic():
    """→ {"path": 绝对路径或 None, "source": "env|repo|path|none"}。"""
    env = os.environ.get("MECH_TECTONIC")
    if env:
        # 权威覆盖：env 指向的文件不存在就报缺失，不许静默回退到别的来源
        return {"path": env if os.path.isfile(env) else None, "source": "env"}
    root = plugin_root()
    for name in ("tectonic.exe", "tectonic"):
        candidate = os.path.join(root, "tools", "bin", "tectonic", name)
        if os.path.isfile(candidate):
            return {"path": candidate, "source": "repo"}
    which = shutil.which("tectonic") or shutil.which("tectonic.exe")
    if which:
        return {"path": which, "source": "path"}
    return {"path": None, "source": "none"}


def find_tex_cache():
    """→ {"path": 绝对路径或 None, "has_bundles": bool, "source": "env|repo|none"}。

    has_bundles 判 <cache>/bundles/ 存在且非空（formats/ 可本地重建，不算硬要求）。
    """
    env = os.environ.get("MECH_TEX_CACHE")
    if env:
        bundles = os.path.join(env, "bundles")
        has = os.path.isdir(bundles) and bool(os.listdir(bundles))
        return {"path": env, "has_bundles": has, "source": "env"}
    root = plugin_root()
    candidate = os.path.join(root, "tools", "tex-cache")
    bundles = os.path.join(candidate, "bundles")
    has = os.path.isdir(bundles) and bool(os.listdir(bundles))
    if os.path.isdir(candidate):
        return {"path": candidate, "has_bundles": has, "source": "repo"}
    return {"path": None, "has_bundles": False, "source": "none"}


def toolchain_status():
    """三段体检的前两段（引擎 / 缓存）；供 tex_probe --toolchain 与门用。"""
    return {"engine": find_tectonic(), "cache": find_tex_cache()}
def _pid_alive(pid):
    """Windows 口径的进程存活检查（**不许用 os.kill(pid, 0)**——Windows 上
    os.kill 的 sig=0 也走 TerminateProcess，会把持锁进程杀掉）。
    用 OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) 探测。"""
    import ctypes
    if not pid or pid <= 0:
        return False
    try:
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))
        if h:
            k.CloseHandle(h)
            return True
        return False
    except Exception:
        return False


def _acquire_engine_lock(repo_cache):
    """v1.7.9 T3：tectonic 编译**跨进程互斥锁**。

    两个进程并发渲染会共享同一 tools/tex-cache（tectonic 写 bundle/format
    缓存），实测表现为随机 `tex_compile_failed`（协调员 run_all + 脏测试
    并发时拿到 5 条假失败）。渲染必须串行：拿不到锁就自旋等待（上限
    ENGINE_LOCK_TIMEOUT_S=300s > 单次编译超时 180s），超时给出**可读错误**
    并指明持锁进程。锁文件 = 缓存根/.compile.lock（写 pid + t0 时间戳）。

    陈旧锁回收双判据（实测教训：pid 会被复用，且持锁进程可能在任何一行
    之间被外部 taskkill，os.kill(pid,0) 在 Windows 上还会误杀）：
      1. 持锁 pid 已死（OpenProcess 探测）→ 回收；
      2. 锁龄 > LOCK_STALE_S（540s = 3×单次编译超时，一次合法编译不可能
         持锁这么久）→ 回收。
    """
    import json
    import time
    lock_path = os.path.join(repo_cache, ".compile.lock")
    os.makedirs(repo_cache, exist_ok=True)
    deadline = time.time() + ENGINE_LOCK_TIMEOUT_S
    while True:
        try:
            handle = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            holder = {}
            try:
                with open(lock_path, encoding="utf-8") as fh:
                    holder = json.loads(fh.read() or "{}")
            except Exception:
                holder = {}
            pid = holder.get("pid")
            age = time.time() - float(holder.get("t0", time.time()))
            if (not _pid_alive(pid)) or age > LOCK_STALE_S:
                try:
                    os.remove(lock_path)
                except OSError:
                    pass
                continue
            if time.time() >= deadline:
                return None, ("另一渲染进程正持有 tectonic 编译锁"
                              "（pid=%s，已持 %.0fs，本进程等待超过 %ds）。"
                              "渲染按任务书 T3 串行，请等该进程结束再试。"
                              % (pid, age, ENGINE_LOCK_TIMEOUT_S))
            time.sleep(0.2)
            continue
        os.write(handle, json.dumps({"pid": os.getpid(),
                                     "t0": time.time()}).encode())
        os.close(handle)
        return lock_path, None


def _release_engine_lock(lock_path):
    try:
        os.remove(lock_path)
    except OSError:
        pass


def _run_engine(engine_path, cache_dir, tex_name, outdir, only_cached):
    """跑一次 tectonic；返回 (ok, log 尾部)。PDF 已写出且非空即算成功（0.17 在
    部分机器上 rc=1 只是 fontconfig 报权限，产物是好的——B19 实测口径）。
    v1.7.9 T3：全程持有跨进程编译锁（见 _acquire_engine_lock）。"""
    # v1.7.1 B：三个 env 都固定到 repo 下的 tools/tex-cache 及其 tmp 子目录。
    # 原因：
    #   - TECTONIC_CACHE_DIR 不能跟着 cache_dir 走——D5 用例把 MECH_TEX_CACHE 设到
    #     tempfile.mkdtemp 生成的 C 盘目录（被 Windows AppData 安全策略拦截 os error 5），
    #     tectonic 写 bundle hash 时 panic 退出。repo 下的 tools/tex-cache 才是
    #     稳定、不受策略限制的缓存根。
    #   - TEMP/TMP 同样固定——tectonic 进程内部的临时文件也不能走 C 盘 AppData。
    _repo_cache = os.path.join(plugin_root(), "tools", "tex-cache")
    _repo_tmp = os.path.join(_repo_cache, "tmp")
    os.makedirs(_repo_tmp, exist_ok=True)
    lock, lock_err = _acquire_engine_lock(_repo_cache)
    if lock is None:
        return False, lock_err
    try:
        env = dict(os.environ,
                   TECTONIC_CACHE_DIR=_repo_cache,
                   TEMP=_repo_tmp, TMP=_repo_tmp)
        argv = [str(engine_path), "-X", "compile"]
        if only_cached:
            argv.append("-C")
        argv += [tex_name, "--outdir", str(outdir)]
        try:
            proc = subprocess.run(argv, cwd=str(outdir), env=env,
                                  capture_output=True, timeout=ENGINE_TIMEOUT_S,
                                  shell=False)
            log = ((proc.stdout or b"") + (proc.stderr or b"")).decode(
                "utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            return False, "tectonic 编译超时（>%ds）" % ENGINE_TIMEOUT_S
        except OSError as exc:
            return False, "tectonic 无法启动：%s" % exc
        pdf = os.path.join(str(outdir), os.path.splitext(tex_name)[0] + ".pdf")
        ok = os.path.isfile(pdf) and os.path.getsize(pdf) > 0
        return (True, "") if ok else (False, log[-2000:])
    finally:
        _release_engine_lock(lock)


def _stderr_tail(log, lines=20):
    """tex_compile_failed 的 detail：日志尾 20 行。"""
    parts = [line for line in str(log).splitlines() if line.strip()]
    return "\n".join(parts[-lines:])


def _import_pymupdf():
    import sys
    pylibs = os.path.join(plugin_root(), ".pylibs")
    if os.path.isdir(pylibs) and pylibs not in sys.path:
        sys.path.insert(0, pylibs)
    import pymupdf
    return pymupdf
def _safe_join(workdir, stem, ext):
    """工作目录内文件路径：abspath 归一 + 拒绝 ".." 段（Mimosa 审计口径）。"""
    p = os.path.abspath(os.path.join(workdir, stem + ext))
    if ".." in re.split(r"[\\/]+", p):
        raise ToolchainError("bad_out", "路径不允许包含上行路径段（%r）" % p)
    return p


def _write_text_file(directory, stem, ext, content):
    """文本文件落盘（路径校验与写同函数收口；Mimosa 口径）。

    用 NamedTemporaryFile 承接内容（路径由 tempfile 分配），再 os.replace 到
    _safe_join 校验过的终点——起点由 tempfile 生成、终点经校验，两端都不可控。
    """
    final = _safe_join(directory, stem, ext)
    fd, tmp_path = tempfile.mkstemp(suffix=ext, dir=directory)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    if os.path.abspath(tmp_path) != final:
        os.replace(tmp_path, final)
    return final


def _export_png_svg(pymupdf, pdf_path, workdir, stem):
    """从 PDF 导出 PNG(600dpi)+SVG(文字转路径)。png/svg 路径经 _safe_join 校验。"""
    doc = pymupdf.open(pdf_path)
    page = doc[0]
    w_cm = page.rect.width / PT_PER_CM
    h_cm = page.rect.height / PT_PER_CM
    pix = page.get_pixmap(dpi=600)
    png_path = _safe_join(workdir, stem, ".png")
    pix.save(png_path)
    svg_path = _write_text_file(workdir, stem, ".svg",
                                page.get_svg_image(text_as_path=True))
    doc.close()
    return (w_cm, h_cm, png_path, svg_path, pix.width, pix.height)
def compile_tex(tex, name, target_cm, out_dir=None, out_png=None, out_svg=None,
                gate_pass1=None):
    """编译 TikZ 源 → pdf/svg/png + page_cm。

    tex 必须含 tikz_emit 的 scalebox 占位符（校准靠替换它）。
    target_cm：长边目标（cm）。尺寸政策（9~10 夹取、下限拒答）是调用方
    （scripts/schematic_tikz.py）的职责，工具链只负责忠实编译。
    gate_pass1：可选回调 (w_cm, h_cm, scale)；pass-1 之后、校准之前调用，
    抛 ToolchainError 即中止（too-dense 判据用它省掉多余编译回合）。

    返回 {"ok":True, "pdf","svg","png","tex","scale","page_cm":{"w","h"},
          "png_w","png_h","fetched":bool}。fetched=True = -C 失败后退过一次联网。
    """
    if name and not name.endswith(".tex"):
        name = name + ".tex"
    engine = find_tectonic()
    if not engine["path"]:
        raise ToolchainError(
            "tex_engine_missing",
            "找不到 tectonic 引擎（查找顺序 $MECH_TECTONIC → tools/bin/tectonic/ → PATH；"
            "本次来源：%s）——可用 tools/fetch_tectonic.py 修复" % engine["source"],
            missing=["tectonic"])
    cache = find_tex_cache()
    if not cache["path"] or not cache["has_bundles"]:
        raise ToolchainError(
            "tex_cache_missing",
            "TeX 缓存不可用（$MECH_TEX_CACHE=%r；tools/tex-cache/bundles/ %s）"
            "——用 tools/fetch_tectonic.py 修复"
            % (cache["path"], "存在但为空" if cache["path"] else "不存在"),
            missing=["tex-cache/bundles"])
    stem = name[:-4]
    # v1.7.1 B：临时目录放到 repo 下（tools/tex-cache/tmp），绕开 Windows AppData 的
    # 安全策略拦截——部分机器的 C:\Users\*\AppData\Local\Temp 对 exe 进程的文件写
    # 有限制（os error 5 Access Denied），tectonic 写完 PDF 后写 bundle hash 时
    # panic 退出、临时文件被系统清理。放到 repo 目录就没事。
    _repo_tmp = os.path.join(plugin_root(), "tools", "tex-cache", "tmp")
    os.makedirs(_repo_tmp, exist_ok=True)
    workdir = out_dir or tempfile.mkdtemp(prefix="mech-tikz-", dir=_repo_tmp)
    os.makedirs(workdir, exist_ok=True)
    workdir = os.path.abspath(workdir)
    if ".." in re.split(r"[\\/]+", workdir):
        raise ToolchainError("bad_out", "工作目录不允许包含上行路径段（%r）" % workdir)
    if not _SCALE_RE.search(tex):
        raise ToolchainError(
            "tex_compile_failed",
            "TikZ 源缺少 scalebox 占位符（tikz_emit.emit_tikz 的输出约定），无法校准尺寸")

    fetched = False

    def _compile(scale, border_pt=2.0):
        """一个编译回合：写 tex → tectonic -C（失败退一次联网）。

        border_pt：standalone 白边（窄条图加白边用；>2pt 时替换 documentclass）。"""
        nonlocal fetched
        content = tex.replace(SCALE_PLACEHOLDER, "\\scalebox{%.4f}" % scale)
        if abs(border_pt - 2.0) > 1e-6:
            content = content.replace("border=2pt", "border=%.2fpt" % border_pt)
        _write_text_file(workdir, stem, ".tex", content)
        # Z7：预置 aux，省掉一次纯重复的 TeX 趟（等价性见 AUX_SEED 注释）
        try:
            with open(os.path.join(workdir, stem + ".aux"), "w",
                      encoding="utf-8", newline="") as fh:
                fh.write(AUX_SEED)
        except OSError:
            pass
        ok, log = _run_engine(engine["path"], cache["path"], stem + ".tex",
                              workdir, only_cached=True)
        if not ok and not fetched:
            # -C（只用缓存）因缺包失败 → 允许退一次联网，结果里如实标注
            ok, log2 = _run_engine(engine["path"], cache["path"], stem + ".tex",
                                   workdir, only_cached=False)
            if ok:
                fetched = True
            log = log2 if not ok else ""
        if not ok:
            raise ToolchainError(
                "tex_compile_failed",
                "tectonic 编译失败（scale=%.4f）" % scale,
                detail=_stderr_tail(log))

    pdf_path = _safe_join(workdir, stem, ".pdf")
    # ---- pass-1：scale 1，量长边（工具链不看网表密度——那是调用方的门）----
    _compile(1.0)
    pymupdf = _import_pymupdf()
    doc = pymupdf.open(pdf_path)
    w1 = doc[0].rect.width / PT_PER_CM
    h1 = doc[0].rect.height / PT_PER_CM
    doc.close()
    if gate_pass1 is not None:
        gate_pass1(w1, h1, 1.0)
    # ---- 校准：长边 → target_cm（≥10 留 0.05 余量防 4 位小数刀刃越界）；
    # 缩放后短边 <5cm 的窄条图按闭式解加白边（门 D 短边下限；教材图不出窄条）。
    # 推导：终像 (short0+2B)/(long0+2B)*T ≥ 5.05 → B ≥ (5.05*long0 - short0*T)/(2(T-5.05))
    cal_target = target_cm if target_cm < 10.0 - 1e-9 else target_cm - 0.05
    CM_PER_PT = 1.0 / 28.4528
    P1_cm = 2.0 * CM_PER_PT                      # pass-1 自带的 border=2pt
    w0 = max(w1 - 2 * P1_cm, 1e-6)
    h0 = max(h1 - 2 * P1_cm, 1e-6)
    long0, short0 = max(w0, h0), min(w0, h0)
    scale = cal_target / long0
    border_pt = 2.0
    pad_cm = 0.0
    if short0 * scale < 4.999:
        # v1.7.2 T2 修正：白边（standalone border）是**不随 scalebox 缩放**的
        # 绝对 pt——旧闭式解把 pad 当作随内容缩放（scale 分母含 2×pad），
        # 短边实际 = short0×scale + 2×pad，比设计值大一截，校准循环追着
        # 自己的尾巴跑（F3：scale 从 0.387 一路缩到 0.05，墨迹坍缩成 1.2cm
        # 小图章，0.5 格间隙缩到 oracle 1pt 容差之下 → 假短接）。
        # 正确闭式解（长边 = cal_target、短边 ≥ 5.05，pad 不缩放）：
        #   scale = (cal_target − 2p)/long0；short0×scale + 2p ≥ 5.05
        #   → p = (5.05×long0 − short0×cal) / (2×(long0 − short0))
        denom = 2.0 * (long0 - short0)
        if denom > 1e-6:
            pad_cm = max(0.0, (5.05 * long0 - short0 * cal_target) / denom)
        if pad_cm <= 0:
            pad_cm = (5.05 - short0 * scale) / 2.0 / max(scale, 1e-6)
        border_pt = 2.0 + pad_cm * 28.4528
        scale = max((cal_target - 2.0 * pad_cm) / long0, 1e-6)
    if abs(long0 - cal_target) > CAL_TOL_CM or pad_cm > 0:
        _compile(scale, border_pt)
    # 细化 ≤3 轮：scalebox 只有 4 位小数 + 白边实测反馈
    tries = 0
    while tries < 3:
        doc = pymupdf.open(pdf_path)
        wf = doc[0].rect.width / PT_PER_CM
        hf = doc[0].rect.height / PT_PER_CM
        doc.close()
        long_f, short_f = max(wf, hf), min(wf, hf)
        if abs(long_f - cal_target) <= CAL_TOL_CM and short_f >= 4.999:
            break
        if short_f < 4.999:
            more_cm = (5.05 - short_f) / 2.0 / max(scale, 1e-6)
            pad_cm += more_cm
            border_pt += more_cm * 28.4528
            scale = cal_target / (long0 + 2 * pad_cm)
        else:
            scale = scale * cal_target / long_f
        _compile(scale, border_pt)
        tries += 1
    # ---- 导出 + 落盘（路径校验收口在 _export_png_svg/_place_artifact）----
    w_cm, h_cm, png_path, svg_path, png_w, png_h = _export_png_svg(
        pymupdf, pdf_path, workdir, stem)
    if out_png:
        png_path = _place_artifact(png_path, out_png, ".png")
    if out_svg:
        svg_path = _place_artifact(svg_path, out_svg, ".svg")
    tex_path = _safe_join(workdir, stem, ".tex")
    return {"ok": True, "pdf": pdf_path, "png": png_path, "svg": svg_path,
            "tex": tex_path, "scale": scale,
            "page_cm": {"w": round(w_cm, 3), "h": round(h_cm, 3)},
            "png_w": png_w, "png_h": png_h, "fetched": fetched,
            "engine": engine["path"], "cache_dir": cache["path"]}
