#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3 canonical 符号几何（SymbolSpec 单一真源）。

本模块只做三件事：
1. **Q/M/J/U 晶体管与运放**：引脚取自 ``scripts/symbols_anchors.json`` 的
   实测 circuitikz 锚点，body 按锚点重画（引线正好落在锚点上）。
   JFET 是 v1.17 起的国标自绘字形（`_JFET_GLYPH_PINS`，G 在 y=0），
   circuitikz 的 njfet/pjfet 默认字形不是国标，故不采用其 G 的 0.1925 偏移。
2. **10 个门**：AND/NAND/OR/NOR/XOR/XNOR/NOT/BUFFER 直接用
   ``scripts/gate_skins.geometry(style, type)`` 的 ANSI 默认 + IEC 变体；
   TRI/SCHMITT 没有 gate_skins 条目，按同一比例补画（ANSI 异形 + IEC 矩形）。
3. **动态引脚**：给 IC/Block/HEADER/R_array/MIXER_RING 挂 `dynamic_pins`
   元数据（默认展开与静态 pins 相同，见 `dynamic.check_dynamic`）。

非 canonical 类别仍由旧 REGISTRY 捕获（capture + calibrate），保证 104 类
产品字形不漂移；v3 新增类在 `extras.py` 里声明。
"""
from __future__ import annotations

import json
import math
import os
import sys
from typing import Any, Iterable

from .spec import SymbolSpec

_HERE = os.path.dirname(os.path.abspath(__file__))
_SCRIPTS = os.path.dirname(os.path.dirname(_HERE))
_ROOT = os.path.dirname(_SCRIPTS)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

ANCHOR_PATH = os.path.join(_SCRIPTS, "symbols_anchors.json")

# v1.17 国标 JFET 自绘字形端子（与 scripts/schematic_symbols._JFET_GLYPH_PINS 同口径）
JFET_GLYPH_PINS = {
    "J_njfet": {"G": (-0.70, 0.0), "D": (0.0, 0.55), "S": (0.0, -0.55)},
    "J_pjfet": {"G": (-0.70, 0.0), "D": (0.0, -0.55), "S": (0.0, 0.55)},
}

GATE_KINDS = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER",
              "TRI", "SCHMITT")
DYNAMIC_META: dict[str, dict[str, Any]] = {
    "IC": {"template": "ic", "names_from": "params.pins",
           "defaults": {"width": 1.0, "height": 0.8}},
    "Block": {"template": "block", "names_from": "params.pins",
              "defaults": {"width": 1.1, "height": 1.0}},
    "HEADER": {"template": "header", "names_from": "params.pins",
               "defaults": {"cols": 4, "rows": 1, "pitch": 0.2}},
    "R_array": {"template": "r_array", "names_from": "params.pins",
                "defaults": {"count": 4}},
    "MIXER_RING": {"template": "mixer_ring", "names_from": "params.ports",
                   "defaults": {"radius": 0.3,
                                "ports": [["rf", "left", 0.0],
                                          ["lo", "left", 1.0],
                                          ["if", "right", 0.0]]}},
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _pt(x: float, y: float) -> list[float]:
    return [round(float(x), 6), round(float(y), 6)]


def _poly(pts: Iterable[Iterable[float]], width: float = 1.4) -> dict[str, Any]:
    return {"op": "polyline", "pts": [_pt(x, y) for x, y in pts], "width": width}


def _polygon(pts: Iterable[Iterable[float]], width: float = 1.4,
             fill: bool = False) -> dict[str, Any]:
    prim: dict[str, Any] = {"op": "polygon",
                            "pts": [_pt(x, y) for x, y in pts], "width": width}
    if fill:
        prim["fill"] = True
    return prim


def _circle(cx: float, cy: float, r: float, width: float = 1.4,
            fill: bool = False) -> dict[str, Any]:
    return {"op": "circle", "c": _pt(cx, cy), "r": round(float(r), 6),
            "width": width, "fill": bool(fill)}


def _text(x: float, y: float, text: str, size: float = 0.9,
          rotation: float = 0.0) -> dict[str, Any]:
    prim: dict[str, Any] = {"op": "text", "at": _pt(x, y), "text": str(text),
                            "size": round(float(size), 4)}
    if rotation:
        prim["rotation"] = round(float(rotation), 4)
    return prim


def _tight_bbox(pins: Iterable[dict[str, Any]],
                body: Iterable[dict[str, Any]]) -> list[float]:
    """pins ∪ body 墨迹的紧 bbox（外轮廓采样误差也计入）。"""
    pts: list[tuple[float, float]] = []
    for prim in body:
        op = prim.get("op")
        if op in ("line", "polyline", "polygon"):
            pts.extend((float(x), float(y)) for x, y in prim.get("pts", []))
        elif op == "rect":
            x0, y0, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
            pts.extend([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        elif op == "circle":
            cx, cy = [float(v) for v in prim.get("c", [0, 0])]
            r = float(prim.get("r", 0.0))
            pts.extend([(cx - r, cy - r), (cx + r, cy + r)])
        elif op == "arc":
            cx, cy = [float(v) for v in prim.get("c", [0, 0])]
            r = float(prim.get("r", 0.0))
            ry = float(prim.get("ry", r))
            a1 = float(prim.get("start", 0.0))
            a2 = float(prim.get("end", 0.0))
            for idx in range(33):
                ang = math.radians(a1 + (a2 - a1) * idx / 32.0)
                pts.append((cx + r * math.cos(ang), cy + ry * math.sin(ang)))
        elif op == "text":
            pts.append(tuple(float(v) for v in prim.get("at", [0, 0])))
    for pin in pins:
        pts.append((float(pin["at"][0]), float(pin["at"][1])))
    return [round(min(p[0] for p in pts), 6), round(min(p[1] for p in pts), 6),
            round(max(p[0] for p in pts), 6), round(max(p[1] for p in pts), 6)]


def _pin(name: str, x: float, y: float, direction: str, number: int | str,
         etype: str = "passive") -> dict[str, Any]:
    return {"name": str(name), "number": str(number), "etype": etype,
            "at": _pt(x, y), "dir": direction}


def _arrow_head(p_from: Iterable[float], p_to: Iterable[float], *,
                at: float = 0.82, size: float = 0.12,
                width: float = 1.4) -> dict[str, Any]:
    """在 p_from→p_to 线段 `at` 处画实心箭头（尖端沿方向）。"""
    x0, y0 = float(p_from[0]), float(p_from[1])
    x1, y1 = float(p_to[0]), float(p_to[1])
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return _polygon([[x0, y0], [x0, y0], [x0, y0]], width=width, fill=True)
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    tipx, tipy = x0 + dx * at, y0 + dy * at
    basex, basey = tipx - ux * size, tipy - uy * size
    return _polygon([[tipx, tipy],
                     [basex + nx * size * 0.55, basey + ny * size * 0.55],
                     [basex - nx * size * 0.55, basey - ny * size * 0.55]],
                    width=width, fill=True)


def load_measured_anchors(path: str | None = None) -> dict[str, Any]:
    with open(path or ANCHOR_PATH, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data.get("shapes") or {}


def _anchor(shapes: dict[str, Any], shape: str, pin: str,
            flip: bool = False) -> tuple[float, float]:
    entry = shapes[shape][pin]
    key = "flip" if flip and "flip" in entry else "native"
    value = entry[key]
    return float(value[0]), float(value[1])


# ---------------------------------------------------------------------------
# Q / M / J / U
# ---------------------------------------------------------------------------
def _bjt(kind: str, shapes: dict[str, Any], *, pnp: bool,
         photo: bool = False) -> SymbolSpec:
    shape = "pnp" if pnp else "npn"
    B = _anchor(shapes, shape, "B")
    C = _anchor(shapes, shape, "C")
    E = _anchor(shapes, shape, "E")
    # 引线按引脚实际所在半区接线：PNP 的 C 在下方、E 在上方，不能固定
    # “上端接 C、下端接 E”，否则两根斜引线在基极条与管壳之间交叉成 X。
    c_top = C[1] > 0.0
    top_pin, bot_pin = (C, E) if c_top else (E, C)
    e_sign = 1.0 if E[1] > 0.0 else -1.0
    e_stub = (-0.25, 0.18 * e_sign)
    body: list[dict[str, Any]] = [
        _circle(0.135, 0.0, 0.378, 1.4),
        _poly([(-0.25, -0.30), (-0.25, 0.30)], 1.96),
        _poly([B, (-0.25, 0.0)]),
        _poly([(-0.25, 0.18), top_pin]),
        _poly([(-0.25, -0.18), bot_pin]),
    ]
    if pnp:
        # 发射极在上方，箭头指向基极（由 E 指向基极条）
        body.append(_arrow_head(E, e_stub, at=0.36, size=0.10))
    else:
        body.append(_arrow_head(e_stub, E, at=0.86, size=0.11))
    if photo:
        # 光敏 BJT：右上两束入射光（避开集电极斜引线与管壳）
        body.append(_poly([(0.52, 0.54), (0.36, 0.38)]))
        body.append(_arrow_head((0.52, 0.54), (0.36, 0.38), at=0.92, size=0.09))
        body.append(_poly([(0.60, 0.42), (0.44, 0.26)]))
        body.append(_arrow_head((0.60, 0.42), (0.44, 0.26), at=0.92, size=0.09))
    pins = [_pin("B", B[0], B[1], "left", 1),
            _pin("C", C[0], C[1], "up" if C[1] > 0 else "down", 2),
            _pin("E", E[0], E[1], "up" if E[1] > 0 else "down", 3)]
    return SymbolSpec(kind=kind, klass="transistor", pins=pins, body=body,
                      native={"anchor": "center", "c_down": pnp},
                      bbox=[min(B[0], -0.25), min(C[1], E[1]),
                            max(0.60, C[0], E[0]), max(C[1], E[1])],
                      anchor_frame="circuitikz",
                      description="三极管（实测 circuitikz 锚点）" if not photo
                      else "光敏三极管（实测 circuitikz 锚点）")


def _mos(kind: str, shapes: dict[str, Any], *, pmos: bool,
         depletion: bool = False) -> SymbolSpec:
    shape = "pmos" if pmos else "nmos"
    G = _anchor(shapes, shape, "G")
    D = _anchor(shapes, shape, "D")
    S = _anchor(shapes, shape, "S")
    body: list[dict[str, Any]] = [
        _poly([G, (-0.35, 0.0)]),
        _poly([(-0.35, -0.30), (-0.35, 0.30)], 1.96),
    ]
    if depletion:
        body.append(_poly([(-0.27, -0.30), (-0.27, 0.30)], 1.96))
    else:
        body.extend([
            _poly([(-0.27, -0.30), (-0.27, -0.10)], 1.96),
            _poly([(-0.27, -0.05), (-0.27, 0.05)], 1.96),
            _poly([(-0.27, 0.10), (-0.27, 0.30)], 1.96),
        ])
    # 漏/源引线按引脚实际所在半区接线：PMOS 的 D 在下方、S 在上方。
    d_top = D[1] > 0.0
    top_pin, bot_pin = (D, S) if d_top else (S, D)
    s_sign = 1.0 if S[1] > 0.0 else -1.0
    s_stub = (-0.27, 0.25 * s_sign)
    body.append(_poly([(-0.27, 0.25), top_pin]))
    body.append(_poly([(-0.27, -0.25), bot_pin]))
    if pmos:
        # 源极在上方，箭头指向沟道（由 S 指向沟道条）
        body.append(_arrow_head(S, s_stub, at=0.55, size=0.10))
    else:
        body.append(_arrow_head(s_stub, S, at=0.72, size=0.11))
    pins = [_pin("G", G[0], G[1], "left", 1),
            _pin("D", D[0], D[1], "up" if D[1] > 0 else "down", 2),
            _pin("S", S[0], S[1], "up" if S[1] > 0 else "down", 3)]
    return SymbolSpec(kind=kind, klass="transistor", pins=pins, body=body,
                      native={"anchor": "center", "c_down": pmos},
                      bbox=[G[0], min(D[1], S[1]), D[0], max(D[1], S[1])],
                      anchor_frame="circuitikz",
                      description="MOSFET（实测 circuitikz 锚点）")


def _jfet(kind: str, *, pnp: bool) -> SymbolSpec:
    pins_table = JFET_GLYPH_PINS[kind]
    G = pins_table["G"]
    D = pins_table["D"]
    S = pins_table["S"]
    body: list[dict[str, Any]] = [
        _poly([G, (-0.40, 0.0)]),
        _poly([(-0.40, -0.25), (-0.40, 0.25)], 1.96),
        _poly([(-0.27, -0.30), (-0.27, 0.30)], 1.96),
        _poly([(-0.27, 0.25), D if D[1] > 0.0 else S]),
        _poly([(-0.27, -0.25), S if D[1] > 0.0 else D]),
    ]
    if pnp:
        body.append(_arrow_head((-0.27, 0.0), (-0.40, 0.0), at=0.55, size=0.11))
    else:
        body.append(_arrow_head((-0.40, 0.0), (-0.27, 0.0), at=0.55, size=0.11))
    pins = [_pin("G", G[0], G[1], "left", 1),
            _pin("D", D[0], D[1], "up" if D[1] > 0 else "down", 2),
            _pin("S", S[0], S[1], "up" if S[1] > 0 else "down", 3)]
    return SymbolSpec(kind=kind, klass="transistor", pins=pins, body=body,
                      native={"anchor": "center", "c_down": pnp},
                      bbox=[G[0], min(D[1], S[1]), D[0], max(D[1], S[1])],
                      anchor_frame="circuitikz",
                      description="JFET（国标自绘字形，v1.17 口径）")


def _opamp(shapes: dict[str, Any]) -> SymbolSpec:
    in1 = _anchor(shapes, "op amp", "in1")
    in2 = _anchor(shapes, "op amp", "in2")
    out = _anchor(shapes, "op amp", "out")
    body = [
        _polygon([(-0.60, 0.55), (-0.60, -0.55), (0.60, 0.0), (-0.60, 0.55)]),
        _poly([in1, (-0.60, in1[1])]),
        _poly([in2, (-0.60, in2[1])]),
        _poly([(0.60, 0.0), out]),
        _text(-0.48, 0.28, "-", 0.8),
        _text(-0.48, -0.28, "+", 0.8),
    ]
    pins = [_pin("in1", in1[0], in1[1], "left", 1, "input"),
            _pin("in2", in2[0], in2[1], "left", 2, "input"),
            _pin("out", out[0], out[1], "right", 3, "output")]
    return SymbolSpec(kind="U", klass="amplifier", pins=pins, body=body,
                      native={"anchor": "center"},
                      bbox=[in1[0], -0.55, out[0], 0.55],
                      anchor_frame="circuitikz",
                      description="运算放大器（op amp 实测锚点）")


def canonical_transistors() -> dict[str, SymbolSpec]:
    shapes = load_measured_anchors()
    specs = {
        "Q_npn": _bjt("Q_npn", shapes, pnp=False),
        "Q_pnp": _bjt("Q_pnp", shapes, pnp=True),
        "Q_photo": _bjt("Q_photo", shapes, pnp=False, photo=True),
        "M_nmos": _mos("M_nmos", shapes, pmos=False),
        "M_pmos": _mos("M_pmos", shapes, pmos=True),
        "M_nmos_d": _mos("M_nmos_d", shapes, pmos=False, depletion=True),
        "M_pmos_d": _mos("M_pmos_d", shapes, pmos=True, depletion=True),
        "J_njfet": _jfet("J_njfet", pnp=False),
        "J_pjfet": _jfet("J_pjfet", pnp=True),
        "U": _opamp(shapes),
    }
    # 描述里带上旧 REGISTRY 的中文名，保持符号表可读。
    try:
        import schematic_symbols as _old
        for kind, spec in specs.items():
            old = _old.REGISTRY.get(kind)
            if old is not None:
                spec.description = _old.BRIEF_ZH.get(kind, spec.description)
    except Exception:  # noqa: BLE001 - 描述只是装饰
        pass
    return specs


# ---------------------------------------------------------------------------
# 门（ANSI 默认 + IEC 变体）
# ---------------------------------------------------------------------------
def _gate_variant(kind: str, style: str) -> dict[str, Any]:
    import gate_skins as _skins

    g = _skins.geometry(style, kind)
    h = float(g["h"])
    body: list[dict[str, Any]] = []
    for path in g["paths"]:
        body.append(_poly([(x, h / 2.0 - y) for x, y in path]))
    bubble = g.get("bubble")
    if bubble:
        body.append(_circle(bubble[0], h / 2.0 - bubble[1], bubble[2]))
    pins: list[dict[str, Any]] = []
    in_items = [(name, pos) for name, pos in g["pins"].items() if name != "out"]
    in_items.sort(key=lambda item: item[1][1])
    pin_x0 = -0.10
    for idx, (name, pos) in enumerate(in_items):
        yy = h / 2.0 - float(pos[1])
        pins.append(_pin(name, pin_x0, yy, "left", idx + 1, "input"))
        body.append(_poly([(pin_x0, yy), (float(pos[0]), yy)]))
    out_x, out_y = g["pins"]["out"]
    out_x = float(out_x)
    out_y = h / 2.0 - float(out_y)
    number = len(pins) + 1
    pins.append(_pin("out", out_x, out_y, "right", number, "output"))
    if bubble:
        body.append(_poly([(float(g["w"]), out_y),
                           (float(bubble[0]) - float(bubble[2]), out_y)]))
    if g.get("op"):
        op_text = str(g["op"])
        if op_text == "\\&":  # gate_skins 的 LaTeX 转义 → 纯文本 &（发射器自己转义）
            op_text = "&"
        body.append(_text(float(g["w"]) / 2.0, out_y, op_text, 0.85))
    bbox = _tight_bbox(pins, body)
    return {"style": style, "body": body, "pins": pins, "bbox": bbox}


def _tri_variant(style: str) -> dict[str, Any]:
    if style == "ansi":
        body = [
            _polygon([(0.0, 0.28), (0.0, -0.28), (0.56, 0.0), (0.0, 0.28)]),
            _poly([(0.28, -0.42), (0.28, -0.14)]),
            _text(0.38, -0.34, "EN", 0.55),
        ]
        pins = [_pin("in", -0.10, 0.0, "left", 1, "input"),
                _pin("en", 0.28, -0.42, "down", 2, "input"),
                _pin("out", 0.56, 0.0, "right", 3, "output")]
        body.append(_poly([(-0.10, 0.0), (0.0, 0.0)]))
        return {"style": style, "body": body, "pins": pins,
                "bbox": _tight_bbox(pins, body)}
    body = [
        _polygon([(0.0, 0.35), (0.0, -0.35), (0.8, -0.35), (0.8, 0.35),
                  (0.0, 0.35)]),
        _text(0.4, 0.0, "TRI", 0.75),
        _poly([(0.4, -0.55), (0.4, -0.35)]),
        _poly([(-0.10, 0.0), (0.0, 0.0)]),
    ]
    pins = [_pin("in", -0.10, 0.0, "left", 1, "input"),
            _pin("en", 0.4, -0.55, "down", 2, "input"),
            _pin("out", 0.8, 0.0, "right", 3, "output")]
    return {"style": style, "body": body, "pins": pins,
            "bbox": _tight_bbox(pins, body)}


def _schmitt_variant(style: str) -> dict[str, Any]:
    if style == "ansi":
        body = [
            _polygon([(0.0, 0.28), (0.0, -0.28), (0.56, 0.0), (0.0, 0.28)]),
            _poly([(0.13, -0.06), (0.24, -0.06), (0.24, 0.06),
                   (0.35, 0.06)], 1.2),
            _poly([(0.21, -0.14), (0.30, -0.14), (0.30, -0.02),
                   (0.39, -0.02)], 1.0),
            _poly([(-0.10, 0.0), (0.0, 0.0)]),
        ]
        pins = [_pin("in", -0.10, 0.0, "left", 1, "input"),
                _pin("out", 0.56, 0.0, "right", 2, "output")]
        return {"style": style, "body": body, "pins": pins,
                "bbox": _tight_bbox(pins, body)}
    body = [
        _polygon([(0.0, 0.35), (0.0, -0.35), (0.8, -0.35), (0.8, 0.35),
                  (0.0, 0.35)]),
        _poly([(0.24, -0.08), (0.34, -0.08), (0.34, 0.08),
               (0.44, 0.08)], 1.2),
        _poly([(0.32, -0.16), (0.42, -0.16), (0.42, 0.0),
               (0.52, 0.0)], 1.0),
        _poly([(-0.10, 0.0), (0.0, 0.0)]),
    ]
    pins = [_pin("in", -0.10, 0.0, "left", 1, "input"),
            _pin("out", 0.8, 0.0, "right", 2, "output")]
    return {"style": style, "body": body, "pins": pins,
            "bbox": _tight_bbox(pins, body)}


def _gate_spec(kind: str) -> SymbolSpec:
    if kind == "TRI":
        ansi, iec = _tri_variant("ansi"), _tri_variant("iec")
    elif kind == "SCHMITT":
        ansi, iec = _schmitt_variant("ansi"), _schmitt_variant("iec")
    else:
        ansi, iec = _gate_variant(kind, "ansi"), _gate_variant(kind, "iec")
    variants = {
        "ansi": {k: ansi[k] for k in ("body", "pins", "bbox")},
        "iec": {k: iec[k] for k in ("body", "pins", "bbox")},
    }
    description = "逻辑门（ANSI 默认 / IEC 变体）"
    try:
        import schematic_symbols as _old
        description = _old.BRIEF_ZH.get(kind, description)
    except Exception:  # noqa: BLE001
        pass
    return SymbolSpec(kind=kind, klass="logic",
                      pins=[dict(p) for p in ansi["pins"]],
                      body=[dict(b) for b in ansi["body"]],
                      native={"anchor": "center"},
                      bbox=list(ansi["bbox"]), texts=[],
                      variants=variants, anchor_frame="circuitikz",
                      description=description)


def canonical_gates() -> dict[str, SymbolSpec]:
    return {kind: _gate_spec(kind) for kind in GATE_KINDS}


# ---------------------------------------------------------------------------
# 动态引脚
# ---------------------------------------------------------------------------
def attach_dynamic_pins(specs: dict[str, SymbolSpec]) -> dict[str, SymbolSpec]:
    from .dynamic import check_dynamic

    for kind, meta in DYNAMIC_META.items():
        spec = specs.get(kind)
        if spec is None:
            raise KeyError("dynamic symbol %r missing from library" % kind)
        spec.dynamic_pins = json.loads(json.dumps(meta, ensure_ascii=False))
        errors = check_dynamic(spec)
        if errors:
            raise ValueError("dynamic_pins default mismatch: " + "; ".join(errors))
    return specs


# ---------------------------------------------------------------------------
# 整库
# ---------------------------------------------------------------------------
def canonical_overrides() -> dict[str, SymbolSpec]:
    specs = canonical_transistors()
    specs.update(canonical_gates())
    return specs


def build_base_library() -> dict[str, SymbolSpec]:
    """旧 104 类的 canonical 版本（capture 基线 + v3 canonical 覆盖）。"""
    from .calibrate import calibrate_symbol
    from .capture import capture_library

    raw = capture_library()
    specs = {kind: calibrate_symbol(spec) for kind, spec in raw.items()}
    specs.update(canonical_overrides())
    attach_dynamic_pins(specs)
    return specs


def build_canonical_library(*, include_extras: bool = True) -> dict[str, SymbolSpec]:
    specs = build_base_library()
    if include_extras:
        from .extras import build_extras
        extras = build_extras()
        overlap = sorted(set(extras) & set(specs))
        if overlap:
            raise ValueError("extras collide with base library: %s" % overlap)
        specs.update(extras)
        from .msi import build_msi_overrides, build_analog_block_overrides
        specs.update(build_msi_overrides())
        specs.update(build_analog_block_overrides())
    return specs


def anchor_expectations() -> dict[str, dict[str, tuple[float, float]]]:
    """v3 门禁的锚点真源：Q/M/U 用实测 JSON，J 用国标自绘表。"""
    shapes = load_measured_anchors()
    out: dict[str, dict[str, tuple[float, float]]] = {}
    for kind, shape, names in (
            ("Q_npn", "npn", ("B", "C", "E")),
            ("Q_pnp", "pnp", ("B", "C", "E")),
            ("M_nmos", "nmos", ("G", "D", "S")),
            ("M_pmos", "pmos", ("G", "D", "S")),
            ("U", "op amp", ("in1", "in2", "out"))):
        out[kind] = {pin: _anchor(shapes, shape, pin) for pin in names}
    out["J_njfet"] = dict(JFET_GLYPH_PINS["J_njfet"])
    out["J_pjfet"] = dict(JFET_GLYPH_PINS["J_pjfet"])
    return out


__all__ = ["ANCHOR_PATH", "JFET_GLYPH_PINS", "GATE_KINDS", "DYNAMIC_META",
           "load_measured_anchors", "canonical_transistors", "canonical_gates",
           "attach_dynamic_pins", "canonical_overrides", "build_base_library",
           "build_canonical_library", "anchor_expectations"]
