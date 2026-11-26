#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1-D：viz_schematic backend 三值路由用例（D1–D6，不可自证——全走子进程产品接口）。

D1  backend 三值各出一张 G1，backend 字段必须分别是 "circuitikz"/"mpl-grid"/"schemdraw-matplotlib"，
    三张 PNG 都落盘，circuitikz 的 page_cm 长边在 [8.7, 9.3]。
D2  auto + 工具链可用时：backend 必须 "circuitikz"，且没有 backend_fallback 字段。
D3  把 MECH_TECTONIC 指到不存在的路径后强制 circuitikz：ok=false、
    error_code 必须是 tex_engine_missing、不出图（PNG 不存在）。
D4  同一坏 env 下 auto：ok=true、backend 是 mpl-grid、
    backend_fallback.reason 必须是 tex_engine_missing。
D5  bundles-only 缓存（临时复制删 formats）→ -C 离线编译成功（fetched=false）。
D6  源码 grep tex-spike（scripts/ tools/ index.js）== 0。
D7  （v1.8.3 R2 4A）返回体通道定性：mpl → backend_note 以 legacy-mpl 开头且
    明说“不保证排版”；circuitikz → backend_note 为 null。

判据口径说明：D1 任务书原文 page_cm.w∈[8.7,9.3]，但已签字的 B21-5 金标准 G1 为竖版
[7.418, 9.004]——按"长边 9cm 校准目标"执行（与签字输出一致），报告里单列说明。
环境说明：用例不自己设 MECH_TECTONIC/MECH_TEX_CACHE（继承运行环境）；仅 D3/D4 显式
注入坏值、D5 显式注入临时缓存。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
SCRIPT = os.path.join(ROOT, "scripts", "schematic.py")
OUT_DIR = os.path.join(ROOT, "test", "out", "backend-cases")
sys.path.insert(0, HERE)

import schematic_specs as specs  # noqa: E402


def _run_cli(spec, env=None):
    """跑产品内核，返回 stdout JSON（capture_output + utf-8，GBK 控制台安全）。"""
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run(
        [sys.executable, SCRIPT, "--spec-json", payload],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=600)
    try:
        return json.loads(proc.stdout)
    except Exception as exc:
        return {"ok": False, "error": "stdout 非法 JSON（%s）" % exc,
                "stderr_tail": (proc.stderr or "")[-300:]}


def _g1_spec(name, **extra):
    spec = specs.with_out(specs.GOLDEN["G1"], os.path.join(OUT_DIR, name))
    spec.update(extra)
    return spec


def _check(cond, message, failures):
    print(("PASS " if cond else "FAIL ") + message)
    if not cond:
        failures.append(message)

def case_d1_three_backends(failures):
    """D1：backend 三值各出一张（G1 走 circuitikz / mpl-grid；v1 通道需要单环网表，
    用教科书最小分压环出 schemdraw-matplotlib 那张）。"""
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONPATH", os.path.join(ROOT, ".pylibs"))
    divider = {
        "out": os.path.join(OUT_DIR, "d1_v1.png"), "title": "分压器",
        "ground": "0", "backend": "mpl",
        "netlist": [
            {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 12},
            {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": "10k"},
            {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": "4.7k"},
        ],
    }
    for label, spec, expected in (
            ("circuitikz", _g1_spec("d1_circuitikz.png", backend="circuitikz"), "circuitikz"),
            ("mpl", _g1_spec("d1_mpl.png", backend="mpl"), "mpl-grid"),
            ("mpl(v1 单环)", divider, "schemdraw-matplotlib")):
        out = _run_cli(spec, env=env)
        ok = (out.get("ok") and out.get("backend") == expected
              and os.path.isfile(out.get("out") or ""))
        _check(ok, "D1 %s：backend=%s 且 PNG 落盘（err=%s）"
               % (label, out.get("backend"), out.get("error")), failures)
        if label == "circuitikz" and out.get("ok"):
            page = out.get("page_cm") or {}
            long_e = max(page.get("w", 0), page.get("h", 0))
            cell = out.get("cell_cm")
            # v1.14.0 S4/S-7：size_cm 从"目标页宽"改为**上限**（缺省 9cm）。
            # 页面随内容定尺，cell 固定 0.90；不许靠缩 cell 去凑页宽。
            # v1.14.1（lead ③）：上限与模拟族 I28/数字族统一为 **10.05cm**
            # ——cell 固定时竖长内容（P1 分压 9 级 6.96×9.34）可以超请求的
            # 9cm，但撞 10.05 硬顶时必须整体缩。
            _lim = 10.05
            _check(long_e <= _lim,
                   "D1 circuitikz page_cm 长边 %.3f ≤ 10.05cm（请求 %.1f，page=%s）"
                   % (long_e, float(spec.get("size_cm") or 9.0), page), failures)
            _check(cell is not None and 0.80 <= float(cell) <= 1.00,
                   "D1 circuitikz cell_cm %.3f ∈ [0.80,1.00]" % float(cell or 0),
                   failures)
    # v1.14.0 S4：size_cm=3 必须显式拒答（too_dense），不许静默超限出图
    _mut = _g1_spec("d1_size3.png", backend="circuitikz", size_cm=3)
    _out = _run_cli(_mut, env=env)
    _check(_out.get("ok") is False and _out.get("error_code") == "too_dense",
           "D1 size_cm=3 必须 too_dense 拒答（got ok=%s code=%s）"
           % (_out.get("ok"), _out.get("error_code")), failures)
    return failures


def case_d2_auto_uses_tikz(failures):
    """D2：auto + 工具链可用 → circuitikz、无 backend_fallback。"""
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONPATH", os.path.join(ROOT, ".pylibs"))
    out = _run_cli(_g1_spec("d2_auto.png", backend="auto"), env=env)
    _check(out.get("ok") and out.get("backend") == "circuitikz",
           "D2 auto 出图 backend=circuitikz（got %s / ok=%s / err=%s）"
           % (out.get("backend"), out.get("ok"), out.get("error")), failures)
    _check("backend_fallback" not in out,
           "D2 auto 无 backend_fallback 字段", failures)
    return failures


def case_d3_forced_missing_engine(failures):
    """D3：env 指向不存在 + 强制 circuitikz → 可读错误、不出图。"""
    env = dict(os.environ)
    env["MECH_TECTONIC"] = os.path.join(ROOT, "tools", "nonexistent-tectonic.exe")
    env["MECH_TEX_CACHE"] = os.path.join(ROOT, "tools", "tex-cache")
    out = _run_cli(_g1_spec("d3_missing.png", backend="circuitikz"), env=env)
    _check(out.get("ok") is False and out.get("error_code") == "tex_engine_missing",
           "D3 强制缺引擎：ok=false + error_code=tex_engine_missing（got %s / %s）"
           % (out.get("ok"), out.get("error_code")), failures)
    _check(not os.path.isfile(os.path.join(OUT_DIR, "d3_missing.png")),
           "D3 不出图（PNG 未落盘）", failures)
    return failures


def case_d4_auto_fallback(failures):
    """D4（v1.8.0 F4/D1② 新契约）：同坏 env + auto → ok=false + tex_engine_missing，
    不静默降级出图（v1.7.9 的"auto 退 mpl-grid + backend_fallback"契约已废除，
    裁决见 docs/tech-debt-v180.md；判据 fail_loud_cases.L1 同源）。"""
    env = dict(os.environ)
    env["MECH_TECTONIC"] = os.path.join(ROOT, "tools", "nonexistent-tectonic.exe")
    env["MECH_TEX_CACHE"] = os.path.join(ROOT, "tools", "tex-cache")
    out = _run_cli(_g1_spec("d4_auto.png", backend="auto"), env=env)
    _check(out.get("ok") is False and out.get("error_code") == "tex_engine_missing",
           "D4 auto 缺引擎 → ok=false + tex_engine_missing（got %s / %s / err=%s）"
           % (out.get("ok"), out.get("error_code"),
              str(out.get("error"))[:60]), failures)
    _check("backend_fallback" not in out,
           "D4 无 backend_fallback 字段（不再静默降级）", failures)
    _check(not os.path.isfile(os.path.join(OUT_DIR, "d4_auto.png")),
           "D4 不出图（PNG 未落盘）", failures)
    return failures


def case_d5_bundles_only_cache(failures, tmp_root):
    """D5：只有 bundles、没有 formats 的临时缓存 → -C 离线编译成功。"""
    env = dict(os.environ)
    env["MECH_TECTONIC"] = os.environ.get("MECH_TECTONIC", "")
    src = os.path.join(ROOT, "tools", "tex-cache", "bundles")
    tmp_cache = os.path.join(tmp_root, "bundles-only-cache")
    if os.path.isdir(tmp_cache):
        shutil.rmtree(tmp_cache, ignore_errors=True)
    os.makedirs(tmp_cache, exist_ok=True)
    shutil.copytree(src, os.path.join(tmp_cache, "bundles"))
    env["MECH_TEX_CACHE"] = tmp_cache
    out = _run_cli(_g1_spec("d5_bundles_only.png", backend="circuitikz"), env=env)
    _check(out.get("ok") and out.get("backend") == "circuitikz",
           "D5 bundles-only 缓存离线编译成功（got %s / err=%s）"
           % (out.get("ok"), out.get("error")), failures)
    _check(not out.get("fetched"), "D5 fetched=false（纯 -C 离线）", failures)
    return failures


def case_d6_no_tex_spike_paths(failures):
    """D6：scripts/ tools/ index.js 里 grep tex-spike 必须 0 命中。"""
    import io
    hits = []
    targets = []
    scripts_dir = os.path.join(ROOT, "scripts")
    tools_dir = os.path.join(ROOT, "tools")
    for base in (scripts_dir, tools_dir):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "probes_v2")]
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            dirnames[:] = [d for d in dirnames if d not in ("bin", "tex-cache")]
            for fn in filenames:
                if fn.endswith((".py", ".js", ".mjs")):
                    targets.append(os.path.join(dirpath, fn))
    index_js = os.path.join(ROOT, "index.js")
    if os.path.isfile(index_js):
        targets.append(index_js)
    needle = "tex-spike"
    for path in targets:
        try:
            with io.open(path, "r", encoding="utf-8", errors="replace") as handle:
                for lineno, line in enumerate(handle, 1):
                    if needle in line:
                        hits.append("%s:%d" % (path, lineno))
        except OSError:
            continue
    _check(not hits, "D6 tex-spike 命中数=0（命中：%s）" % (hits[:3] or "无"), failures)
    return failures


def case_d7_backend_note(failures):
    """D7（v1.8.3 R2 4A）：返回体必须带机器可读的通道定性。

    mpl / fallback → backend_note 以 "legacy-mpl:" 开头且明说"不保证排版"；
    circuitikz → backend_note 为 null。防止 mpl 出图被当成主通道。
    """
    mpl = _run_cli(_g1_spec("d7_mpl.png", backend="mpl"))
    note = str(mpl.get("backend_note") or "")
    _check(mpl.get("ok") and note.startswith("legacy-mpl:"),
           "D7 mpl: backend_note 以 legacy-mpl 开头（got %s/%s）"
           % (note, mpl.get("backend")), failures)
    _check("不保证排版" in note,
           "D7 mpl: backend_note 明说“不保证排版”（got %s）" % (note,), failures)
    tikz = _run_cli(_g1_spec("d7_tikz.png", backend="circuitikz"))
    _check(tikz.get("ok") and tikz.get("backend_note") is None,
           "D7 circuitikz: 主通道 backend_note 为 null（got %s/%s）"
           % (tikz.get("backend_note"), tikz.get("backend")), failures)
    return failures


def main():
    failures = []
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    tmp_root = tempfile.mkdtemp(prefix="d5-")
    try:
        # D1 会清空 OUT_DIR，必须最先单独跑；D2-D6 各自产物/环境互不相干
        # （坏引擎 env 是逐次传入，不改进程全局），故 5 并发（v1.7.3 T3）。
        from concurrent.futures import ThreadPoolExecutor
        case_d1_three_backends(failures)
        jobs = (case_d2_auto_uses_tikz,
                case_d3_forced_missing_engine,
                case_d4_auto_fallback,
                lambda f: case_d5_bundles_only_cache(f, tmp_root),
                case_d6_no_tex_spike_paths,
                case_d7_backend_note)
        with ThreadPoolExecutor(max_workers=6) as pool:
            out = list(pool.map(lambda fn: fn([]), jobs))
        for local in out:
            failures.extend(local)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    print("=" * 70)
    if failures:
        print("FAIL %d 项：" % len(failures))
        for item in failures:
            print("  -", item)
        return 1
    print("ALL PASS：D1-D6 全绿（backend 三值路由 / auto 降级 / 错误码 / bundles-only 离线 / 源码洁净）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
