#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.13.0 S1+：tex 层"翻转镜像"快速门（只读 .tex，不编译）。

抓什么：端子落在锚点的**反侧**——即 `sign(端子相对节点中心的纵向偏移)`
与 `sign(锚点纵向偏移)` 相反。这是"镜像开关取反"的指纹：
  G18 QP（pnp, flip=True）旧代码多发了一次 yscale=-1 → C 端子在下方、
  C 锚点被翻到上方 → 引线从一端拉到另一端、纵贯整个晶体管。
判据口径（与用户独立探针一致）：
  * 只判上下脚（npn/pnp 的 C/E、nmos/pmos/njfet/pjfet 的 D/S）；
  * **不判"端子比锚点更外侧"**（那是正常长引线，G1/G13/G15/G17 均为这种）；
  * 锚点原生偏移与镜像开关**同源**：镜像 = `NATIVE_C_DOWN[shape]` 判定，
    由 tex 里的 `yscale=-1` 读回，不另建一份真值。
MUT：把 NATIVE_C_DOWN["pnp"] 改回 False（错误原生朝向）→ G18 必红并点名 QP。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_symbols as syms  # noqa: E402
import tikz_cases as tc  # noqa: E402

SCHEMATIC_IDS = (["G%d" % i for i in range(1, 27)]
                 + ["L%d" % i for i in range(1, 6)]
                 + ["F%d" % i for i in range(1, 4)])

SHAPE_OF_KIND = {
    "Q_npn": "npn", "Q_pnp": "pnp",
    "M_nmos": "nmos", "M_pmos": "pmos",
    "J_njfet": "njfet", "J_pjfet": "pjfet",
}
KIND_OF_SHAPE = {v: k for k, v in SHAPE_OF_KIND.items()}
# 上下脚名（判纵向反侧）；B/G 是侧脚，不在此门口径内。
TB_PINS = ("C", "E", "D", "S")

_NODE = re.compile(r"\\node\[([^\]]*)\]\s*\((\w+)\)\s*at\s*"
                   r"\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)")
_LEAD = re.compile(r"\\draw\s+\((-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\)"
                   r"\s*--\s*\((\w+)\.([A-Za-z0-9]+)\)")


def _native_dy(shape, pin):
    """锚点在**未镜像** tikz 坐标（y 向上）里的纵向偏移；未知 → None。"""
    kind = KIND_OF_SHAPE.get(shape)
    if kind is None:
        return None
    if kind in syms.TIKZ_ANCHORS:
        table = syms.TIKZ_ANCHORS[kind]
        return table[pin][1] if pin in table else None
    # Q：原生 C/E 同 0.7701，pnp 上下相反（probe 实测）
    if pin not in ("C", "E"):
        return None
    sign = -1.0 if shape == "pnp" else 1.0
    return sign * (0.7701 if pin == "C" else -0.7701)


def scan_tex_flip(tex, terminals=None):
    """tex → 反侧引线列表 [(block, pin, sign_term, sign_anchor)]。

    `terminals`：{块名: {脚名: (tikz_x, tikz_y)}}（由 drawing 的端子算）。
    P0 之后 Q/M/J/U 的 `\\draw (x,y) -- (QP.C)` 声明引线已被删（端子=锚点），
    反侧判据改量"布局端子 vs 由 tex 的 `yscale=-1` 推出的字形锚点"。
    """
    nodes = {}
    for m in _NODE.finditer(tex):
        opts, name, x, y = m.groups()
        shape = opts.split(",")[0].strip()
        mirror = "yscale=-1" in opts
        nodes[name] = (shape, mirror, float(x), float(y))
    hits = []
    for m in _LEAD.finditer(tex):
        tx, ty, bname, pin = m.groups()
        if bname not in nodes or pin not in TB_PINS:
            continue
        shape, mirror, nx, ny = nodes[bname]
        ndy = _native_dy(shape, pin)
        if ndy is None:
            continue
        ady = -ndy if mirror else ndy
        tdy = float(ty) - ny
        if abs(tdy) < 1e-6 or abs(ady) < 1e-6:
            continue
        if (tdy > 0) != (ady > 0):
            hits.append((bname, pin, 1 if tdy > 0 else -1,
                         1 if ady > 0 else -1))
    for bname, pins in (terminals or {}).items():
        if bname not in nodes:
            continue
        shape, mirror, nx, ny = nodes[bname]
        for pin, (tx, ty) in pins.items():
            if pin not in TB_PINS:
                continue
            ndy = _native_dy(shape, pin)
            if ndy is None:
                continue
            ady = -ndy if mirror else ndy
            tdy = ty - ny
            if abs(tdy) < 1e-6 or abs(ady) < 1e-6:
                continue
            if (tdy > 0) != (ady > 0):
                hits.append((bname, pin, 1 if tdy > 0 else -1,
                             1 if ady > 0 else -1))
    return hits


def _terminals_tikz(drawing):
    """块端子 → tikz 坐标（与 emit 的 engine→tikz 同一帧）。"""
    x0, y0 = tc.labels_layer.engine_to_tikz_frame(drawing)
    out = {}
    for blk in drawing.get("blocks") or []:
        out[str(blk.get("name"))] = {
            str(k): (p[0] - x0, -(p[1] - y0))
            for k, p in (blk.get("terminals") or {}).items()}
    return out


def _emit(cid):
    spec, _el, drawing = tc.build_drawing(
        cid, pitch=2.0, bridge_style=("diamond" if cid == "G12" else None))
    return tc.emit_tikz(drawing, spec), _terminals_tikz(drawing), drawing


def main():
    problems = []
    checked = 0
    for cid in SCHEMATIC_IDS:
        try:
            tex, terms, _drawing = _emit(cid)
        except Exception as exc:  # noqa: BLE001
            if "netlist 为空" in str(exc):
                continue
            problems.append("%s 建图/发射失败：%s" % (cid, str(exc)[:120]))
            continue
        checked += 1
        hits = scan_tex_flip(tex, terms)
        if hits:
            problems.append("%s 反侧引线 %d 条：%s" % (cid, len(hits), hits[:4]))
    # MUT-A4'：只改发射端 mirror（不动锚点表）；注入必须真的改变 tex。
    import tikz_emit as _te
    clean_tex, _t18, _d18 = _emit("G18")
    _old_flag = _te._MUT_MIRROR_FLIP
    try:
        _te._MUT_MIRROR_FLIP = True
        mut_tex, _t18b, _d18b = _emit("G18")
    finally:
        _te._MUT_MIRROR_FLIP = _old_flag
    if mut_tex == clean_tex:
        raise AssertionError("MUT-A4' 注入未改变 tex（死变异）")
    mut_hits = scan_tex_flip(mut_tex, _t18b)
    mut_ok = any(h[0] == "QP" for h in mut_hits)
    if not mut_ok:
        problems.append("MUT 未命中：发射端 mirror 取反后 G18 报 %d 条" % len(mut_hits))

    if problems:
        print("== TEX-FLIP GATE: FAIL ==")
        for p in problems:
            print("  -", p)
        return 1
    print("== TEX-FLIP GATE: PASS（%d 张，反侧=0；MUT G18 → QP %d 条）=="
          % (checked, len(mut_hits)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
