#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.0：8 张模板图（C1-C3/L6/S1-S4）走产品路径的路由回归门。

这 8 张不是电路图（无 netlist）：C1-C3 是曲线、L6 是时序波形、S1-S4 是
器件剖面。它们必须**先于** engine/backend 路由命中专用渲染器
（schematic_curve / schematic_wave / schematic_struct）。

本用例固定回归的缺陷：`scripts/schematic.py` 原先先判断
``engine in ("schc", ...)``，导致 template spec + ``engine="schc"`` 被送进
``schc.api.render``（要求 netlist）并失败。判据：

  * 8 张全部 ok=true，PNG 落盘；
  * 返回体有明确的后端标记 ``backend="figure"``（且 kind 证明走对渲染器）；
  * 同一批 spec 显式传 ``engine="schc"`` 仍成功走专用渲染器；
  * 非 auto backend（``backend="mpl"``）只被忽略并显式 warning，不让路。

用法：python test/cases/schc_template_cases.py
"""
import json
import os
import shutil
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(ROOT, "scripts", "schematic.py")
OUT_DIR = os.path.join(ROOT, "test", "out", "schc-template-cases")
for _p in (os.path.join(ROOT, "scripts"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schematic_specs as specs  # noqa: E402

SPECIALS = ["C1", "C2", "C3", "L6", "S1", "S2", "S3", "S4"]
EXPECTED_KIND = {
    "C1": "curve:bode",
    "C2": "curve:bjt_output",
    "C3": "curve:mos_io",
    "L6": "waveform",
    "S1": "struct:nmos",
    "S2": "struct:pmos",
    "S3": "struct:pn",
    "S4": "struct:npn",
}

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-70s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def _run_cli(spec):
    """跑产品内核（与 run_all/backend_cases 相同口径：subprocess + UTF-8）。"""
    proc = subprocess.run(
        [sys.executable, SCRIPT, "--spec-json",
         json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600)
    try:
        return json.loads(proc.stdout or "")
    except Exception as exc:
        return {"ok": False,
                "error": "stdout 非法 JSON（%s）" % exc,
                "stderr_tail": (proc.stderr or "")[-300:]}


def render(cid, suffix, **extra):
    os.makedirs(OUT_DIR, exist_ok=True)
    out_png = os.path.join(OUT_DIR, cid + suffix + ".png")
    spec = specs.with_out(specs.GOLDEN[cid], out_png)
    spec.update(extra)
    result = _run_cli(spec)
    kind = str(result.get("kind") or "")
    backend = str(result.get("backend") or "")
    check("%s%s ok=true（err=%s）" % (cid, suffix, str(result.get("error") or "")[:70]),
          bool(result.get("ok")), backend)
    check("%s%s PNG 落盘" % (cid, suffix),
          os.path.isfile(out_png) and os.path.getsize(out_png) > 0,
          out_png)
    check("%s%s backend 标记 figure（got %r）" % (cid, suffix, backend),
          backend.startswith("figure"), backend)
    check("%s%s 专用渲染器 kind=%s（got %r）" % (cid, suffix, EXPECTED_KIND[cid], kind),
          kind == EXPECTED_KIND[cid], kind)
    return result


def main():
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)

    print("== 8 张模板图走产品路径（auto） ==")
    for cid in SPECIALS:
        render(cid, "")

    print("== 同一批模板图显式 engine=schc：必须先命中专用渲染器 ==")
    for cid in SPECIALS:
        render(cid, "_schc", engine="schc")

    print("== 非 auto backend：专用渲染器不让路，但显式 warning ==")
    result = render("C1", "_mpl", backend="mpl")
    warnings = result.get("warnings") or []
    check("C1_mpl warning 明说 backend 被忽略",
          any("backend" in str(w) and "忽略" in str(w) for w in warnings),
          warnings)

    print("== schc-template routing: %d checks, %d failure(s) ==" %
          (CHECKS, len(FAILURES)))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
