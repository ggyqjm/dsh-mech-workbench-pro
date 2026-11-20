#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""逻辑门皮肤表（v1.10.0 T8）：一处开关、一张形状表。

用户裁定（2026-11-20）：默认 **ANSI/IEEE 异形**（学校常用），`iec` 矩形门
作为显式可选皮肤保留（国内教材题）。发射器与判据都只读本表——禁止两套
发射逻辑（历史教训：两处各写必然分叉）。

几何来源：netlistsvg 默认皮肤（MIT）的**比例**，按 0.70 格体高重画：
25 个皮肤单位 = 0.70 格 → u = 0.028 格。本仓库不包含 netlistsvg 的任何
文件（详见 docs/ansi-gate-reference.md）。

坐标约定：本表内部一律用**皮肤单位**（y 向下，原点 = 门体左上角）；
`geometry()` 出口换算成格坐标。
"""

import math

U = 0.028                      # 1 皮肤单位 = 0.028 格（0.70 格 / 25 单位）
SKINS = ("ansi", "iec")
DEFAULT_SKIN = "ansi"

GATE_TYPES = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER")
BUBBLE_TYPES = ("NAND", "NOR", "XNOR", "NOT")


# ---------------------------------------------------------------------------
# SVG 圆弧端点参数化（rot=0）→ 折线采样
# ---------------------------------------------------------------------------
def arc_points(p0, p1, rx, ry, large, sweep, n=24):
    """SVG `A rx ry 0 large sweep x y` 的折线近似（皮肤单位）。

    产品墨迹只留直线段（tools/schematic_oracle.parse_svg 不采样 C/Q/A），
    所以门轮廓必须由**自己的发射器**画成短折线——这同时是"不许用
    \\node[ieeestd ...] 绕过"红线的落地方式。
    """
    x0, y0 = p0
    x1, y1 = p1
    rx, ry = abs(rx), abs(ry)
    x1p = (x0 - x1) / 2.0
    y1p = (y0 - y1) / 2.0
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    coef = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)
    cx = cxp + (x0 + x1) / 2.0
    cy = cyp + (y0 + y1) / 2.0
    ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = math.atan2(uy, ux)
    dtheta = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
    if not sweep and dtheta > 0:
        dtheta -= 2.0 * math.pi
    if sweep and dtheta < 0:
        dtheta += 2.0 * math.pi
    return [(cx + rx * math.cos(theta1 + dtheta * i / n),
             cy + ry * math.sin(theta1 + dtheta * i / n))
            for i in range(n + 1)]


def _join(*parts):
    """多段折线首尾相接（去重复点）。"""
    out = []
    for part in parts:
        for pt in part:
            if not out or (abs(out[-1][0] - pt[0]) > 1e-9
                           or abs(out[-1][1] - pt[1]) > 1e-9):
                out.append(pt)
    return out


# ---------------------------------------------------------------------------
# ANSI/IEEE 异形（皮肤单位，y 向下）
# ---------------------------------------------------------------------------
_AND_BODY = _join(
    [(0, 0), (0, 25), (15, 25)],
    arc_points((15, 25), (15, 0), 15, 12.5, 0, 0),
    [(0, 0)],
)
_OR_BODY = _join(
    arc_points((0, 0), (0, 25), 30, 25, 0, 1),
    arc_points((0, 25), (30, 12.5), 30, 25, 0, 0),
    arc_points((30, 12.5), (0, 0), 30, 25, 0, 0),
)
_XOR_FRONT = arc_points((0, 0), (0, 25), 30, 25, 0, 1)
_XOR_BODY = [(x + 3, y) for x, y in _OR_BODY]
_NOT_BODY = [(0, 0), (0, 20), (20, 10), (0, 0)]

_ANSI = {
    "AND": {
        "w": 30, "h": 25, "paths": [_AND_BODY],
        "family": "and", "in_dx": 0, "in_ys": (6.25, 18.75),
        "out_dx": 0, "out_y": 12.5, "bubble": None, "op": None,
    },
    "NAND": {
        "w": 30, "h": 25, "paths": [_AND_BODY],
        "family": "and", "in_dx": 0, "in_ys": (6.25, 18.75),
        "out_dx": 7, "out_y": 12.5, "bubble": (34, 12.5, 3), "op": None,
    },
    "OR": {
        "w": 30, "h": 25, "paths": [_OR_BODY],
        "family": "or", "in_dx": 3.062, "in_ys": (6.25, 18.75),
        "out_dx": 0, "out_y": 12.5, "bubble": None, "op": None,
    },
    "NOR": {
        "w": 30, "h": 25, "paths": [_OR_BODY],
        "family": "or", "in_dx": 3.062, "in_ys": (6.25, 18.75),
        "out_dx": 7, "out_y": 12.5, "bubble": (34, 12.5, 3), "op": None,
    },
    "XOR": {
        "w": 33, "h": 25, "paths": [_XOR_BODY, _XOR_FRONT],
        "family": "xor", "in_dx": 3.062, "in_ys": (6.25, 18.75),
        "out_dx": 0, "out_y": 12.5, "bubble": None, "op": None,
    },
    "XNOR": {
        "w": 33, "h": 25, "paths": [_XOR_BODY, _XOR_FRONT],
        "family": "xor", "in_dx": 3.062, "in_ys": (6.25, 18.75),
        "out_dx": 7, "out_y": 12.5, "bubble": (37, 12.5, 3), "op": None,
    },
    "NOT": {
        "w": 20, "h": 20, "paths": [_NOT_BODY],
        "family": "not", "in_dx": 0, "in_ys": (10,),
        "out_dx": 7, "out_y": 10, "bubble": (24, 10, 3), "op": None,
    },
    "BUFFER": {
        "w": 20, "h": 20, "paths": [_NOT_BODY],
        "family": "buffer", "in_dx": 0, "in_ys": (10,),
        "out_dx": 0, "out_y": 10, "bubble": None, "op": None,
    },
}

# IEC/GB 矩形门（v1.7.6–v1.9 的既有画法）：体 1.0×0.7（NOT/BUFFER 0.5），
# 体内运算符 + 输出反相泡。保留原样，仅作为显式皮肤。
_IEC_OP = {
    "AND": "\\&", "NAND": "\\&",
    "OR": "$\\geq 1$", "NOR": "$\\geq 1$",
    "XOR": "$=1$", "XNOR": "$=1$",
    "NOT": "$1$", "BUFFER": "$1$",
}
_IEC = {}
for _t in GATE_TYPES:
    _w = 10 if _t in ("NOT", "BUFFER") else 20        # 皮肤单位 1.0/0.5 格
    _h = 14                                           # 0.7 格 / 0.05 = 14 单位
    _u = 0.05                                         # IEC 单位：0.05 格
    _IEC[_t] = {
        "w": _w, "h": _h,
        "paths": [[(0, 0), (0, _h), (_w, _h), (_w, 0), (0, 0)]],
        "family": ("not" if _t == "NOT" else
                   "buffer" if _t == "BUFFER" else
                   "and" if _t in ("AND", "NAND") else
                   "or" if _t in ("OR", "NOR") else "xor"),
        "in_dx": 0, "in_ys": (4, 10) if _t not in ("NOT", "BUFFER") else (7,),
        # IEC 的反相泡直径 0.12 格：输出端子落在泡外缘（+2.4 单位）
        "out_dx": 2.4 if _t in BUBBLE_TYPES else 0, "out_y": 7,
        "bubble": ((_w + 1.2, 7, 1.2) if _t in BUBBLE_TYPES else None),
        "op": _IEC_OP[_t],
        "_unit": _u,
    }

GATE_SKINS = {"ansi": (_ANSI, U), "iec": (_IEC, 0.05)}


def normalize_skin(style):
    s = str(style or DEFAULT_SKIN).strip().lower()
    return s if s in GATE_SKINS else DEFAULT_SKIN


def raw(style, gtype):
    """皮肤单位原始条目（判据用；含 family/bubble/op）。"""
    table, _unit = GATE_SKINS[normalize_skin(style)]
    return table.get(str(gtype).upper())


def _x_on_path(pts, y):
    """折线在 y 处的 x（输入引线落点用；落不到返回 None）。"""
    for a, b in zip(pts, pts[1:]):
        if abs(a[1] - b[1]) < 1e-12:
            continue
        if (a[1] - y) * (b[1] - y) <= 0:
            t = (y - a[1]) / (b[1] - a[1])
            return a[0] + t * (b[0] - a[0])
    return None


def geometry(style, gtype):
    """发射器出口：格坐标（y 向下，原点 = 门体左上角）。

    paths     折线列表（每条是 [(x,y), ...]，格）
    bubble    (cx, cy, r) 或 None（格）
    pins      {"in1"/"in"/"out": (dx, dy)} 相对门体左上角的格偏移

    v1.11.0 S2b：输入锚点**按各自皮肤在已画出的轮廓上求交**——
    OR/XOR 落在后弧（XOR 取最外侧那条弧，不许插在双弧之间），
    AND/NOT/BUFFER 落在平直后沿；两套皮肤同一算法、互不借用。
    """
    table, unit = GATE_SKINS[normalize_skin(style)]
    e = table.get(str(gtype).upper())
    if e is None:
        raise KeyError("未知门型：%r" % (gtype,))
    paths = [[(x * unit, y * unit) for x, y in pts] for pts in e["paths"]]
    bubble = None
    if e.get("bubble"):
        cx, cy, r = e["bubble"]
        bubble = (cx * unit, cy * unit, r * unit)
    fam = e["family"]
    in_path = None
    if fam == "or":
        in_path = paths[0]
    elif fam == "xor":
        # 双弧：paths[0] 是门体（后弧 +3u），paths[1] 是最外侧前弧；
        # 输入引线止于**后弧**（最外侧那条）。IEC 单矩形体只有一条路径。
        in_path = paths[1] if len(paths) > 1 else paths[0]
    ins = []
    for _dx, y in ((e["in_dx"], y) for y in e["in_ys"]):
        yy = y * unit
        xx = None
        if in_path is not None:
            xx = _x_on_path(in_path, yy)
        if xx is None:
            xx = _dx * unit
        ins.append((xx, yy))
    w = e["w"] * unit
    h = e["h"] * unit
    out = ((e["w"] + e["out_dx"]) * unit, e["out_y"] * unit)
    pins = {"out": out}
    if len(ins) == 1:
        pins["in"] = ins[0]
    else:
        pins["in1"], pins["in2"] = ins
    return {"style": normalize_skin(style), "type": str(gtype).upper(),
            "w": w, "h": h, "paths": paths, "bubble": bubble,
            "pins": pins, "family": e["family"], "op": e.get("op"),
            "unit": unit, "raw": e}
