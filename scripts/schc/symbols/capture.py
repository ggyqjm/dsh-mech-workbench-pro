#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从旧 `scripts/schematic_symbols.py` 的 REGISTRY 捕获符号几何 → SymbolSpec。

原理：旧注册表的每个 Symbol 都带一个 paint(ax, style, params) 画法，调用的
是模块级绘图助手 `_line/_poly/_arc/_circle/_text/_dot/_arrow_head`。本模块
在捕获期间把这些助手替换成记录器，把绘制指令原样翻译成 SymbolSpec 的
声明式 body 图元，**不重画、不改旧代码**——保证 v2 符号库与 v1 产品字形
同源。

只读旧模块（不写、不 import matplotlib）；捕获结束后恢复原函数。
"""
from __future__ import annotations

import math
import os
import sys
from contextlib import contextmanager
from typing import Any, Iterator

from .spec import SymbolSpec

_HERE = os.path.dirname(os.path.abspath(__file__))
_SCRIPTS = os.path.dirname(os.path.dirname(_HERE))
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)


class _Recorder:
    """旧绘图助手的记录目标（伪装成 matplotlib Axes）。"""

    def __init__(self) -> None:
        self.prims: list[dict[str, Any]] = []
        self.texts: list[dict[str, Any]] = []

    # matplotlib Axes 表面（旧助手 _poly/_line/_dashed_line 会直接调用）
    def plot(self, xs: Any, ys: Any, **kw: Any) -> None:
        if kw.get("marker") == "o":
            for x, y in zip(xs, ys):
                self.prims.append({"op": "circle", "c": [round(float(x), 6),
                                                         round(float(y), 6)],
                                   "r": 0.025, "fill": True})
            return
        pts = [[round(float(x), 6), round(float(y), 6)] for x, y in zip(xs, ys)]
        if len(pts) < 2 or all(abs(p[0] - pts[0][0]) < 1e-9
                               and abs(p[1] - pts[0][1]) < 1e-9 for p in pts):
            return
        closed = (len(pts) >= 3 and abs(pts[0][0] - pts[-1][0]) < 1e-9
                  and abs(pts[0][1] - pts[-1][1]) < 1e-9)
        prim: dict[str, Any] = {"op": "polygon" if closed else "polyline",
                                "pts": pts}
        if kw.get("lw") is not None:
            prim["width"] = round(float(kw["lw"]), 4)
        linestyle = kw.get("linestyle")
        if isinstance(linestyle, (tuple, list)) and len(linestyle) == 2:
            prim["dash"] = [round(float(v), 4) for v in linestyle[1]]
        self.prims.append(prim)

    def fill(self, xs: Any, ys: Any, **kw: Any) -> None:
        pts = [[round(float(x), 6), round(float(y), 6)] for x, y in zip(xs, ys)]
        if len(pts) >= 3:
            self.prims.append({"op": "polygon", "pts": pts, "fill": True})

    def text(self, x: float, y: float, text: str, **kw: Any) -> None:
        self.texts.append(_text_prim(x, y, text, kw))


def _text_prim(x: float, y: float, text: str, kw: dict[str, Any]) -> dict[str, Any]:
    prim: dict[str, Any] = {"op": "text",
                            "at": [round(float(x), 6), round(float(y), 6)],
                            "text": str(text)}
    fs = kw.get("fontsize")
    if fs is not None:
        prim["size"] = round(float(fs) / 9.0, 4)
    if kw.get("rotation"):
        prim["rotation"] = round(float(kw["rotation"]), 4)
    if kw.get("weight") and str(kw["weight"]) != "normal":
        prim["weight"] = str(kw["weight"])
    if kw.get("ha") and str(kw["ha"]) != "center":
        prim["ha"] = str(kw["ha"])
    return prim


@contextmanager
def _patched_helpers(module: Any) -> Iterator[_Recorder]:
    """把 module 的绘图助手替换为记录器；退出时恢复。"""
    probe = _Recorder()
    saved = {name: getattr(module, name) for name in
             ("_arc", "_circle", "_text", "_dot", "_arrow_head")}

    def _arc(ax: _Recorder, cx: float, cy: float, rx: float, ry: float,
             a1: float, a2: float, color: str, lw: float, samples: int = 20) -> None:
        ax.prims.append({"op": "arc", "c": [round(cx, 6), round(cy, 6)],
                         "r": round(rx, 6), "ry": round(ry, 6),
                         "start": round(float(a1), 4), "end": round(float(a2), 4),
                         "width": round(float(lw), 4)})

    def _circle(ax: _Recorder, cx: float, cy: float, r: float, color: str,
                lw: float, fill: bool = False) -> None:
        ax.prims.append({"op": "circle", "c": [round(cx, 6), round(cy, 6)],
                         "r": round(float(r), 6), "width": round(float(lw), 4),
                         "fill": bool(fill)})

    def _text(ax: _Recorder, x: float, y: float, text: str, color: str,
              fs: float, rotation: float = 0, weight: str = "normal",
              ha: str = "center") -> None:
        ax.texts.append(_text_prim(x, y, text, {
            "fontsize": fs, "rotation": rotation, "weight": weight, "ha": ha}))

    def _dot(ax: _Recorder, x: float, y: float, color: str) -> None:
        ax.prims.append({"op": "circle", "c": [round(x, 6), round(y, 6)],
                         "r": 0.025, "fill": True})

    def _arrow_head(ax: _Recorder, p_from: Any, p_to: Any, color: str, lw: float,
                    size: float = 0.16, fill: bool = False, at: float = 0.6) -> None:
        dx, dy = p_to[0] - p_from[0], p_to[1] - p_from[1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            return
        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux
        bx, by = p_from[0] + dx * at, p_from[1] + dy * at
        tip = (bx + ux * size, by + uy * size)
        b1 = (bx + nx * size * 0.55, by + ny * size * 0.55)
        b2 = (bx - nx * size * 0.55, by - ny * size * 0.55)
        ax.prims.append({"op": "polygon",
                         "pts": [[round(tip[0], 6), round(tip[1], 6)],
                                 [round(b1[0], 6), round(b1[1], 6)],
                                 [round(b2[0], 6), round(b2[1], 6)]],
                         "fill": bool(fill), "width": round(float(lw), 4)})

    try:
        module._arc = _arc
        module._circle = _circle
        module._text = _text
        module._dot = _dot
        module._arrow_head = _arrow_head
        yield probe
    finally:
        for name, func in saved.items():
            setattr(module, name, func)


# ---------------------------------------------------------------------------
# 分类（SymbolSpec.class；v2 布局器按类识别模拟块/数字块）
# ---------------------------------------------------------------------------
CLASS_BY_KIND: dict[str, str] = {}
for _k in ("R", "R_pot", "R_array", "C", "C_pol", "L", "L_var", "L_core",
           "FUSE", "LAMP", "RESONATOR", "THERMISTOR", "PHOTORESISTOR",
           "ATTENUATOR", "DELAY_LINE", "SPARK_GAP", "SAW", "RES_LC", "XTAL",
           "JUMP", "SW", "SW_push"):
    CLASS_BY_KIND[_k] = "passive"
for _k in ("V", "VAC", "I", "E", "F", "G", "H", "VREF", "BATTERY"):
    CLASS_BY_KIND[_k] = "source"
for _k in ("D", "D_zener", "D_schottky", "D_led", "D_var", "D_photo",
           "D_tvs", "DIAC"):
    CLASS_BY_KIND[_k] = "diode"
for _k in ("Q_npn", "Q_pnp", "Q_photo", "M_nmos", "M_pmos", "M_nmos_d",
           "M_pmos_d", "J_njfet", "J_pjfet", "IGBT", "SCR", "TRIAC"):
    CLASS_BY_KIND[_k] = "transistor"
for _k in ("U", "Diff", "CMP", "MULT", "OTA", "FILTER"):
    CLASS_BY_KIND[_k] = "amplifier"
for _k in ("AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR", "BUFFER", "TRI",
           "SCHMITT", "TG", "DFF", "JKFF", "DLatch", "TFF", "RS", "MUX", "DEC",
           "ENC", "HA", "FA", "SRG", "COUNTER", "RAM", "MEM"):
    CLASS_BY_KIND[_k] = "logic"
for _k in ("Block", "IC", "Sum", "Bus", "MIXER_RING"):
    CLASS_BY_KIND[_k] = "block"
for _k in ("HEADER", "port", "TP", "Probe", "NC"):
    CLASS_BY_KIND[_k] = "connector"
for _k in ("ground", "Rail"):
    CLASS_BY_KIND[_k] = "power"
for _k in ("OPTO", "HALL", "RELAY", "MOTOR", "STEPPER", "SPEAKER", "MIC",
           "THERMOCOUPLE", "TRANSFORMER", "TRANSFORMER_RF"):
    CLASS_BY_KIND[_k] = "transducer"

# 旧注册表原生朝向（与 schematic_symbols.NATIVE_C_DOWN 同口径）
_C_DOWN = {"Q_npn": False, "Q_pnp": True, "M_nmos": False, "M_pmos": True,
           "J_njfet": False, "J_pjfet": True, "Q_photo": False,
           "M_nmos_d": False, "M_pmos_d": True}
# 动态尺寸符号的缺省参数（写进 native，供布局/渲染按需展开）
_DYNAMIC_DEFAULTS = {"Block": {"width": 1.1, "height": 1.0},
                     "IC": {"width": 1.0, "height": 0.8}}


def pin_dir(x: float, y: float) -> str:
    """由引脚局部位置推断外法线（取主方向；对角端子优先水平）。"""
    ax, ay = abs(float(x)), abs(float(y))
    if ax >= ay and ax > 1e-9:
        return "right" if x > 0 else "left"
    if ay > 1e-9:
        return "up" if y > 0 else "down"
    return "left"


def _describe(kind: str, module: Any) -> str:
    zh = (module.BRIEF_ZH or {}).get(kind, "")
    std = (module.STD_REF or {}).get(kind, "")
    if zh and std:
        return "%s｜%s" % (zh, std)
    return zh or std or kind


def capture_symbol(kind: str, module: Any, *, style: dict[str, Any] | None = None
                   ) -> SymbolSpec:
    """捕获单个旧符号 → 未校准的 SymbolSpec。"""
    symbol = module.get(kind)
    if not symbol.supported:
        raise ValueError("symbol %s is a P1 placeholder" % kind)
    style = style or {"color": "#000000", "lw": 1.4, "glyph_fs": 9}
    # 旧 painter 的 glyph_fs 以 9 为基准；记录器据此折算 size。
    probe = None
    with _patched_helpers(module) as recorder:
        probe = recorder
        symbol.painter(recorder, style, {})
    body = list(probe.prims) + list(probe.texts)
    pin_defs = {str(d["name"]): d for d in module.pin_defs(kind)}
    pins = []
    for index, (name, x, y) in enumerate(module.pins(kind, {}, "h")):
        meta = pin_defs.get(str(name), {})
        number = meta.get("num")
        pin: dict[str, Any] = {
            "name": str(name),
            "number": str(number if number is not None else index + 1),
            "etype": str(meta.get("etype") or "passive"),
            "at": [round(float(x), 6), round(float(y), 6)],
            "dir": pin_dir(x, y),
        }
        flags = list(meta.get("flags") or [])
        if flags:
            pin["flags"] = flags
        pins.append(pin)
    native: dict[str, Any] = {"anchor": "center"}
    if kind in _C_DOWN:
        native["c_down"] = _C_DOWN[kind]
    if kind in _DYNAMIC_DEFAULTS:
        native["defaults"] = dict(_DYNAMIC_DEFAULTS[kind])
    return SymbolSpec(kind=kind,
                      klass=CLASS_BY_KIND.get(kind, "misc"),
                      pins=pins, body=body, native=native,
                      bbox=[float(v) for v in symbol.bbox],
                      texts=[], variants={}, capability="both",
                      description=_describe(kind, module))


def capture_library(*, style: dict[str, Any] | None = None,
                    module: Any = None) -> dict[str, SymbolSpec]:
    """捕获旧 REGISTRY 全库 → {kind: SymbolSpec}（未校准）。"""
    if module is None:
        import schematic_symbols as module  # type: ignore  # noqa: F401
    registry = getattr(module, "REGISTRY", {})
    return {kind: capture_symbol(kind, module, style=style)
            for kind in sorted(registry)}


__all__ = ["CLASS_BY_KIND", "pin_dir", "capture_symbol", "capture_library"]
