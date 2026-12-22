#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""动态引脚机制（v3 契约 §1）。

`dynamic_pins` 让参数化符号从网表/params 生成引脚与外形，而不是把每个
实例都固化进符号库：

    "dynamic_pins": {
      "template": "ic",
      "names_from": "params.pins",
      "defaults": {"width": 1.0, "height": 0.8,
                   "pins": [["in", "left", 0.0],
                            ["out", "right", 0.0],
                            ["gnd", "bottom", 0.0]]}
    }

模板（与 `spec.DYNAMIC_TEMPLATES` 同源）：
  * ``ic``          — 矩形 IC 框，pin = [name, side, offset]，offset ∈ [-1, 1]
  * ``block``       — 功能块，同 IC 但默认尺寸不同
  * ``header``      — 排针，按 cols/rows 生成 p1..pN
  * ``r_array``     — 排阻，按 count 生成 a1..aN / b1..bN
  * ``mixer_ring``  — 环形混频器，按 ports 生成 rf/lo/if

所有模板的**默认展开**必须与 SymbolSpec 的静态 pins 完全一致（门禁检查）。
"""
from __future__ import annotations

import math
from typing import Any, Iterable

from .spec import SymbolSpec

TEMPLATES = ("ic", "block", "header", "r_array", "mixer_ring")

_ETYPE_BY_SIDE = {
    "left": "input", "right": "output", "top": "power_in",
    "bottom": "power_in",
}


def _pin(name: Any, x: float, y: float, direction: str,
         etype: str | None = None) -> dict[str, Any]:
    return {"name": str(name), "number": "", "etype": etype or "passive",
            "at": [round(float(x), 6), round(float(y), 6)], "dir": direction}


def _box(w: float, h: float, width: float = 1.4) -> list[dict[str, Any]]:
    return [{"op": "polygon",
             "pts": [[-w, -h], [w, -h], [w, h], [-w, h], [-w, -h]],
             "width": width}]


def _normalize_pin(item: Any) -> tuple[str, str, float]:
    """[name, side, offset] 或 {name, side, offset} → 三元组。"""
    if isinstance(item, dict):
        name = str(item.get("name"))
        side = str(item.get("side") or "left").lower()
        offset = float(item.get("offset", 0.0))
    else:
        seq = list(item)
        name = str(seq[0])
        side = str(seq[1] if len(seq) > 1 else "left").lower()
        offset = float(seq[2] if len(seq) > 2 else 0.0)
    if side not in ("left", "right", "top", "bottom"):
        raise ValueError("unknown pin side %r for %s" % (side, name))
    return name, side, offset


def _defaults(spec: SymbolSpec) -> dict[str, Any]:
    return dict((spec.dynamic_pins or {}).get("defaults") or {})


def _expand_ic(spec: SymbolSpec, params: dict[str, Any], *,
               default_w: float, default_h: float,
               default_pins: list[Any]) -> tuple[list[dict[str, Any]],
                                                 list[dict[str, Any]],
                                                 list[float]]:
    base = _defaults(spec)
    w = float(params.get("width", base.get("width", default_w)))
    h = float(params.get("height", base.get("height", default_h)))
    config = params.get("pins", base.get("pins"))
    if config is None:
        config = default_pins
    pins = []
    body = _box(w, h)
    for item in config:
        name, side, offset = _normalize_pin(item)
        if side == "left":
            pins.append(_pin(name, -w, offset * h, "left"))
            body.append({"op": "text", "at": [-w + 0.16, round(offset * h, 6)],
                         "text": str(name), "size": 0.42})
        elif side == "right":
            pins.append(_pin(name, w, offset * h, "right"))
            body.append({"op": "text", "at": [w - 0.16, round(offset * h, 6)],
                         "text": str(name), "size": 0.42})
        elif side == "top":
            pins.append(_pin(name, offset * w, h, "up"))
            body.append({"op": "text", "at": [round(offset * w, 6), h - 0.14],
                         "text": str(name), "size": 0.42})
        else:
            pins.append(_pin(name, offset * w, -h, "down"))
            body.append({"op": "text", "at": [round(offset * w, 6), -h + 0.16],
                         "text": str(name), "size": 0.42})
    label = params.get("type")
    if label not in (None, ""):
        body.append({"op": "text", "at": [0.0, 0.0], "text": str(label),
                     "size": 0.80})
    return body, pins, [-w, -h, w, h]


def _expand_header(spec: SymbolSpec, params: dict[str, Any]
                   ) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                              list[float]]:
    base = _defaults(spec)
    cols = int(params.get("cols", base.get("cols", 4)))
    rows = int(params.get("rows", base.get("rows", 1)))
    cols = max(1, cols)
    rows = max(1, rows)
    pitch = float(params.get("pitch", base.get("pitch", 0.2)))
    body_w = (cols - 1) * pitch / 2.0 + 0.12
    body_bottom = -0.1 - (rows - 1) * 0.3
    body = [{"op": "polygon",
             "pts": [[-body_w, body_bottom], [body_w, body_bottom],
                     [body_w, 0.3], [-body_w, 0.3], [-body_w, body_bottom]],
             "width": 1.4}]
    pins = []
    index = 1
    for row in range(rows):
        y_pin = -0.4 - row * 0.3
        y_body = -0.1 - row * 0.3
        for col in range(cols):
            x = (col - (cols - 1) / 2.0) * pitch
            name = "p%d" % index
            pins.append(_pin(name, x, y_pin, "down"))
            body.append({"op": "polyline", "pts": [[x, y_body], [x, y_pin + 0.06]],
                         "width": 1.4})
            index += 1
    bbox = [-body_w, min(p["at"][1] for p in pins),
            body_w, max(0.3, max(p["at"][1] for p in pins))]
    return body, pins, bbox


def _expand_r_array(spec: SymbolSpec, params: dict[str, Any]
                    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                               list[float]]:
    base = _defaults(spec)
    count = max(1, int(params.get("count", base.get("count", 4))))
    span = 0.9 if count > 1 else 0.0
    rows = [0.45 - span * idx / (count - 1) if count > 1 else 0.0
            for idx in range(count)]
    y_edge = max([abs(y) for y in rows] + [0.0]) + 0.08
    body: list[dict[str, Any]] = [
        {"op": "polygon", "pts": [[-0.42, -y_edge], [0.42, -y_edge],
                                   [0.42, y_edge], [-0.42, y_edge],
                                   [-0.42, -y_edge]], "width": 1.4}]
    pins = []
    for idx, y in enumerate(rows):
        name_a, name_b = "a%d" % (idx + 1), "b%d" % (idx + 1)
        pins.append(_pin(name_a, -0.6, y, "left"))
        pins.append(_pin(name_b, 0.6, y, "right"))
        body.append({"op": "polyline", "pts": [[-0.6, y], [-0.22, y]],
                     "width": 1.4})
        body.append({"op": "polyline", "pts": [[0.22, y], [0.6, y]],
                     "width": 1.4})
        body.append({"op": "polygon",
                     "pts": [[-0.22, y - 0.065], [0.22, y - 0.065],
                             [0.22, y + 0.065], [-0.22, y + 0.065],
                             [-0.22, y - 0.065]], "width": 1.12})
    return body, pins, [-0.6, -y_edge, 0.6, y_edge]


def _expand_mixer(spec: SymbolSpec, params: dict[str, Any]
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                             list[float]]:
    base = _defaults(spec)
    ports = params.get("ports", base.get("ports"))
    if ports is None:
        ports = [["rf", "left", 0.0], ["lo", "left", 0.8], ["if", "right", 0.0]]
    r = float(params.get("radius", base.get("radius", 0.3)))
    body: list[dict[str, Any]] = [{"op": "circle", "c": [0.0, 0.0], "r": r,
                                   "width": 1.4, "fill": False}]
    pins = []
    y_max = 0.0
    for item in ports:
        name, side, offset = _normalize_pin(item)
        y = round(offset * 0.24, 6)
        y_max = max(y_max, abs(y))
        sign = -1.0 if side in ("left", "top") else 1.0
        # 端口引线接到圆周上（不许悬空）
        x_circle = math.copysign(math.sqrt(max(0.0, r * r - y * y)), sign)
        pins.append(_pin(name, sign * 0.5, y, "left" if sign < 0 else "right"))
        body.append({"op": "polyline",
                     "pts": [[sign * 0.5, y], [x_circle, y]], "width": 1.4})
    bbox = [-0.5, -max(r, y_max), 0.5, max(r, y_max)]
    return body, pins, bbox


def expand_dynamic(spec: SymbolSpec, params: dict[str, Any] | None = None
                   ) -> SymbolSpec:
    """按动态模板展开一个实例化的 SymbolSpec（params 缺省 = 静态默认）。"""
    if not spec.dynamic_pins:
        return SymbolSpec.from_dict(spec.as_dict())
    params = dict(params or {})
    template = str(spec.dynamic_pins.get("template") or "")
    if template == "ic":
        body, pins, bbox = _expand_ic(
            spec, params, default_w=1.0, default_h=0.8,
            default_pins=[["in", "left", 0.0], ["out", "right", 0.0],
                          ["gnd", "bottom", 0.0]])
    elif template == "block":
        body, pins, bbox = _expand_ic(
            spec, params, default_w=1.1, default_h=1.0,
            default_pins=[["in", "left", 0.0], ["out", "right", 0.0]])
    elif template == "header":
        body, pins, bbox = _expand_header(spec, params)
    elif template == "r_array":
        body, pins, bbox = _expand_r_array(spec, params)
    elif template == "mixer_ring":
        body, pins, bbox = _expand_mixer(spec, params)
    else:
        raise KeyError("unknown dynamic template %r for %s"
                       % (template, spec.kind))
    return SymbolSpec(kind=spec.kind, klass=spec.klass, pins=pins, body=body,
                      native=dict(spec.native), bbox=bbox, texts=[],
                      variants={}, capability=spec.capability,
                      description=spec.description,
                      anchor_frame=spec.anchor_frame,
                      dynamic_pins=dict(spec.dynamic_pins))


def check_dynamic(spec: SymbolSpec) -> list[str]:
    """动态模板自检：默认展开必须与静态 pins 完全一致。"""
    if not spec.dynamic_pins:
        return []
    errors: list[str] = []
    template = str(spec.dynamic_pins.get("template") or "")
    if template not in TEMPLATES:
        return ["%s: unknown dynamic template %r" % (spec.kind, template)]
    try:
        expanded = expand_dynamic(spec)
    except Exception as exc:  # noqa: BLE001
        return ["%s: dynamic expansion failed: %r" % (spec.kind, exc)]
    got = {str(p["name"]): (float(p["at"][0]), float(p["at"][1]))
           for p in expanded.pins}
    want = {str(p["name"]): (float(p["at"][0]), float(p["at"][1]))
            for p in spec.pins}
    if set(got) != set(want):
        errors.append("%s: dynamic default pins %s != static %s"
                      % (spec.kind, sorted(got), sorted(want)))
        return errors
    for name in sorted(want):
        if abs(got[name][0] - want[name][0]) > 1e-6 \
                or abs(got[name][1] - want[name][1]) > 1e-6:
            errors.append("%s: dynamic default pin %s %r != static %r"
                          % (spec.kind, name, got[name], want[name]))
    return errors


def expand_library(specs: Iterable[SymbolSpec],
                   params: dict[str, dict[str, Any]] | None = None
                   ) -> dict[str, SymbolSpec]:
    """整库动态展开（没有 dynamic_pins 的类别原样返回）。"""
    params = params or {}
    out = {}
    for spec in specs:
        out[spec.kind] = expand_dynamic(spec, params.get(spec.kind)) \
            if spec.dynamic_pins else spec
    return out


__all__ = ["TEMPLATES", "expand_dynamic", "check_dynamic", "expand_library"]
