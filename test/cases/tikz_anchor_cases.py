#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.13.0 S1+：锚点表 vs circuitikz 真锚点（真编译、真读 \\pgfpointanchor）。

    python test/cases/tikz_anchor_cases.py

做什么：
  1) 用随包 tectonic 编译 tools/anchor_probe.tex（离线缓存 -C 不强制，交给
     引擎按 cache 命中）；
  2) 从编译输出里解析 `ANCHOR <shape>.<pin> <x>pt <y>pt` 与
     `FLIP ...` 行；
  3) 与 scripts/schematic_symbols.py:TIKZ_ANCHORS 逐值比对（容差 0.01pt），
     并验证 yscale=-1 时锚点 y 取反。

为什么要这条门：circuitikz 升级/换样式会让锚点漂移；若表不跟着重测，
引线会静默变斜（v1.13.0 前的 0.5573 常数就是这么来的）。此门先红，
渲染端不再允许补常数。
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_symbols as syms  # noqa: E402
import tikz_toolchain as tt  # noqa: E402

CM_TO_PT = 72.27 / 2.54          # TeX pt（1cm = 28.4527...pt）
TOL_PT = 0.01

SHAPE_OF_KIND = {
    "Q_npn": "npn", "Q_pnp": "pnp",
    "M_nmos": "nmos", "M_pmos": "pmos",
    "J_njfet": "njfet", "J_pjfet": "pjfet",
}


def _compile_probe():
    engine = tt.find_tectonic()
    if not engine.get("path"):
        raise RuntimeError("找不到 tectonic（来源 %s）；锚点门无法测真值"
                           % engine.get("source"))
    cache = tt.find_tex_cache()
    if not cache.get("path") or not cache.get("has_bundles"):
        raise RuntimeError("TeX 缓存不可用（%r）" % (cache.get("path"),))
    repo_tmp = os.path.join(ROOT, "tools", "tex-cache", "tmp")
    os.makedirs(repo_tmp, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix="anchor-probe-", dir=repo_tmp)
    env = dict(os.environ,
               TECTONIC_CACHE_DIR=os.path.join(ROOT, "tools", "tex-cache"),
               TEMP=repo_tmp, TMP=repo_tmp)
    probe = os.path.join(ROOT, "tools", "anchor_probe.tex")
    proc = subprocess.run([engine["path"], "-X", "compile", "--keep-logs",
                           probe, "--outdir", workdir],
                          cwd=workdir, env=env, capture_output=True,
                          timeout=300, shell=False)
    out = ((proc.stdout or b"") + (proc.stderr or b"")).decode(
        "utf-8", errors="replace")
    log_path = os.path.join(workdir, "anchor_probe.log")
    if os.path.isfile(log_path):
        with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
            out += "\n" + fh.read()
    pdf = os.path.join(workdir, "anchor_probe.pdf")
    if not os.path.isfile(pdf) or os.path.getsize(pdf) <= 0:
        raise RuntimeError("探针编译失败：%s" % out[-1500:])
    return out


def _parse(out):
    rows = {}
    pat = re.compile(r"^\s*(ANCHOR|FLIP)\s+([A-Za-z]+)\.([A-Za-z0-9]+)\s+"
                     r"(-?\d+(?:\.\d+)?)pt\s+(-?\d+(?:\.\d+)?)pt\s*$")
    for line in out.splitlines():
        m = pat.match(line)
        if m:
            rows[(m.group(1), m.group(2), m.group(3))] = (
                float(m.group(4)), float(m.group(5)))
    return rows


def main():
    out = _compile_probe()
    rows = _parse(out)
    problems = []
    checked = 0
    for kind, table in sorted(syms.TIKZ_ANCHORS.items()):
        shape = SHAPE_OF_KIND.get(kind)
        if shape is None:
            problems.append("%s 没有对应的 circuitikz 形状名" % kind)
            continue
        for pin, (dx, dy) in sorted(table.items()):
            got = rows.get(("ANCHOR", shape, pin))
            if got is None:
                problems.append("探针没输出 %s.%s" % (shape, pin))
                continue
            want = (dx * CM_TO_PT, dy * CM_TO_PT)
            if (abs(got[0] - want[0]) > TOL_PT
                    or abs(got[1] - want[1]) > TOL_PT):
                problems.append(
                    "%s.%s 表 (%.4f, %.4f)pt / 实测 (%.4f, %.4f)pt 差 (%.4f, %.4f)pt"
                    % (shape, pin, want[0], want[1], got[0], got[1],
                       got[0] - want[0], got[1] - want[1]))
            checked += 1
    # yscale=-1：锚点 y 取反（flip 的高侧管）
    for shape in ("nmos", "njfet"):
        for pin in ("G", "D", "S"):
            base = rows.get(("ANCHOR", shape, pin))
            flip = rows.get(("FLIP", shape, pin))
            if base is None or flip is None:
                problems.append("探针缺 %s.%s 的 ANCHOR/FLIP" % (shape, pin))
                continue
            if (abs(flip[0] - base[0]) > TOL_PT
                    or abs(flip[1] + base[1]) > TOL_PT):
                problems.append("%s.%s flip=(%.4f, %.4f) 不是 (%.4f, -%.4f)"
                                % (shape, pin, flip[0], flip[1],
                                   base[0], base[1]))
            checked += 1
    if problems:
        print("== ANCHOR GATE: FAIL ==")
        for p in problems:
            print("  -", p)
        return 1
    print("== ANCHOR GATE: PASS（%d 项，容差 %.2fpt）==" % (checked, TOL_PT))
    for kind, table in sorted(syms.TIKZ_ANCHORS.items()):
        print("  %-8s %s" % (kind, {k: tuple(v) for k, v in table.items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
