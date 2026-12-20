#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""三运放网络教材模板回归（仪用放大器 / 状态变量滤波器）。

检查：
  * 三运放单页横向编排，不再拆成多页；
  * 网表/DRC/ERC 全绿、标签无重叠/压线、leader 受控；
  * 仪用放大器两个输入缓冲上下叠放、共享 Rg 竖直位于二者之间；
    状态变量链序 U3→U1→U2。
"""
import copy
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for p in (os.path.join(ROOT, ".pylibs"), os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import schc.api  # noqa: E402
from schc.frontend import elaborate  # noqa: E402
from schc.place import solve as solve_placement  # noqa: E402
from schc.symbols import LIBRARY_DIR, load_library  # noqa: E402

OUT_DIR = os.path.join(ROOT, "test", "out", "schc-opamp-network")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-60s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def C(etype, name, nodes, value=None, **kw):
    item = {"type": etype, "name": name, "nodes": list(nodes)}
    if value is not None:
        item["value"] = value
    item.update(kw)
    return item


def P(name, node):
    return {"type": "Port", "name": name, "nodes": [str(node)]}


def instrumentation_amp():
    return {
        "title": "三运放仪用放大器",
        "netlist": [
            C("V", "V1", ["INP", "0"], "1V"),
            C("V", "V2", ["INN", "0"], "-1V"),
            C("U", "U1", ["X", "INP", "OA"]),
            C("R", "Rf1", ["OA", "X"], "10k"),
            C("U", "U2", ["Y", "INN", "OB"]),
            C("R", "Rf2", ["OB", "Y"], "10k"),
            C("R", "Rg", ["X", "Y"], "1k"),
            C("R", "R3", ["OA", "N1"], "10k"),
            C("R", "R4", ["N1", "OUT"], "10k"),
            C("R", "R5", ["OB", "N2"], "10k"),
            C("R", "R6", ["N2", "0"], "10k"),
            C("U", "U3", ["N1", "N2", "OUT"]),
            C("R", "RL", ["OUT", "0"], "10k"),
            P("OUT", "OUT"),
        ],
    }


def state_variable_filter():
    return {
        "title": "三运放状态变量有源滤波器",
        "netlist": [
            C("V", "Vin", ["IN", "0"], "1V"),
            P("IN", "IN"),
            C("R", "R1", ["HP", "N1"], "10k"),
            C("C", "C1", ["N1", "BP"], "10n"),
            C("U", "U1", ["N1", "0", "BP"]),
            C("R", "R2", ["BP", "N2"], "10k"),
            C("C", "C2", ["N2", "LP"], "10n"),
            C("U", "U2", ["N2", "0", "LP"]),
            C("R", "R3", ["IN", "NSUM"], "10k"),
            C("R", "R4", ["BP", "NSUM"], "10k"),
            C("R", "R5", ["LP", "NSUM"], "10k"),
            C("R", "Rf", ["NSUM", "HP"], "10k"),
            C("U", "U3", ["NSUM", "0", "HP"]),
            C("R", "RL", ["LP", "0"], "10k"),
            P("HP", "HP"), P("BP", "BP"), P("LP", "LP"),
        ],
    }


def poses_of(spec):
    config = {"margin": 0.3, "port_labels_outside": False}
    design = elaborate(copy.deepcopy(spec))
    placement = solve_placement(design, load_library(LIBRARY_DIR), config)
    return placement.get("poses") or {}


def main():
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    for cid, spec, max_w, max_leader in (
            ("instrumentation_amp", instrumentation_amp(), 15.0, 1),
            ("state_variable_filter", state_variable_filter(), 18.0, 3)):
        full = dict(spec)
        full.update({"out": os.path.join(OUT_DIR, cid + ".png"),
                     "engine": "schc", "render_backend": "svg"})
        res = schc.api.render(full)
        report = res.get("report") or {}
        read = report.get("readability") or {}
        stats = res.get("label_stats") or {}
        page = res.get("page_cm") or {}
        check("%s 单页出图且 ok=true" % cid,
              bool(res.get("ok")) and float(page.get("w", 99)) <= max_w,
              "%s x %s" % (page.get("w"), page.get("h")))
        check("%s 横向布局且 DRC/ERC 0 error" % cid,
              float(page.get("w", 0)) > float(page.get("h", 0))
              and not ((report.get("drc") or {}).get("errors") or [])
              and not ((report.get("erc") or {}).get("errors") or []))
        check("%s 标签无重叠/压线且 leader 受控" % cid,
              stats.get("overlap") == 0 and stats.get("on_wire") == 0
              and int(stats.get("leader") or 0) <= max_leader,
              str({k: stats.get(k) for k in ("leader", "overlap", "on_wire")}))
        check("%s 可读性分数 ≥65" % cid, (read.get("score") or 0) >= 65,
              str(read))
        poses = poses_of(spec)
        if cid == "instrumentation_amp":
            x1, y1 = float(poses["U1"]["x"]), float(poses["U1"]["y"])
            x2, y2 = float(poses["U2"]["x"]), float(poses["U2"]["y"])
            xg, yg = float(poses["Rg"]["x"]), float(poses["Rg"]["y"])
            check("%s 输入缓冲上下叠放且 Rg 竖直居中" % cid,
                  abs(x1 - x2) <= 0.1 and y2 < yg < y1,
                  "U1=(%.2f,%.2f) Rg=(%.2f,%.2f) U2=(%.2f,%.2f)" %
                  (x1, y1, xg, yg, x2, y2))
        else:
            xs = [float(poses[r]["x"]) for r in ("U3", "U1", "U2")]
            check("%s 运放链序 U3<U1<U2" % cid, xs[0] < xs[1] < xs[2],
                  str([round(x, 2) for x in xs]))
    print("== schc-opamp-network: %d checks, %d failure(s) ==" %
          (CHECKS, len(FAILURES)))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
