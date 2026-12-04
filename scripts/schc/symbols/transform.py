#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SymbolSpec 位姿变换：平移 / 90° 旋转 / x 轴镜像 / 缩放。

符号库里的几何都是“局部坐标”（原点 = 符号中心，+x 右，+y 上，1 单位 = 1 格）。
本模块把局部几何变换到图纸坐标，供 TikZ / SVG 编译器与锚点校验共用。

约定（与 DesignIR.Pose 一致）：
  * 先做 x 轴镜像（y -> -y），再逆时针旋转 rot ∈ {0,90,180,270}，最后平移；
  * 文本只变换锚点，字身始终保持正立（旋转角随位姿累加）。
"""
from __future__ import annotations

import math
from typing import Any, Iterable

from .spec import SymbolSpec

FOUR_ANGLES = (0, 90, 180, 270)


def check_pose(rot: int, mirror: int, scale: float) -> None:
    if int(rot) not in FOUR_ANGLES:
        raise ValueError("rot must be 0/90/180/270, got %r" % (rot,))
    if int(mirror) not in (0, 1):
        raise ValueError("mirror must be 0 or 1")
    if float(scale) <= 0:
        raise ValueError("scale must be positive")


def transform_point(x: float, y: float, *, rot: int = 0, mirror: int = 0,
                    scale: float = 1.0, origin: tuple[float, float] = (0.0, 0.0)
                    ) -> tuple[float, float]:
    """局部点 → 图纸点。mirror = x 轴镜像（y 取反），rot 逆时针（度）。"""
    check_pose(rot, mirror, scale)
    px, py = float(x) * scale, float(y) * scale
    if mirror:
        py = -py
    if rot == 90:
        px, py = -py, px
    elif rot == 180:
        px, py = -px, -py
    elif rot == 270:
        px, py = py, -px
    return (round(origin[0] + px, 6), round(origin[1] + py, 6))


def _transform_pts(pts: Iterable[Iterable[float]], **kw: Any) -> list[list[float]]:
    return [list(transform_point(float(x), float(y), **kw)) for x, y in pts]


def transform_primitive(prim: dict[str, Any], *, rot: int = 0, mirror: int = 0,
                        scale: float = 1.0,
                        origin: tuple[float, float] = (0.0, 0.0)) -> dict[str, Any]:
    """单个 body 图元 → 变换后的图元（不修改输入）。"""
    op = prim.get("op")
    out = dict(prim)
    if op in ("line", "polyline", "polygon"):
        out["pts"] = _transform_pts(prim.get("pts", []), rot=rot, mirror=mirror,
                                    scale=scale, origin=origin)
        if "width" in prim:
            out["width"] = round(float(prim["width"]) * scale, 4)
    elif op == "rect":
        x0, y0, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
        corners = _transform_pts([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                                 rot=rot, mirror=mirror, scale=scale, origin=origin)
        xs = [p[0] for p in corners]
        ys = [p[1] for p in corners]
        out["rect"] = [min(xs), min(ys), max(xs), max(ys)]
        if "width" in prim:
            out["width"] = round(float(prim["width"]) * scale, 4)
    elif op in ("circle", "arc"):
        cx, cy = [float(v) for v in prim.get("c", [0, 0])]
        out["c"] = list(transform_point(cx, cy, rot=rot, mirror=mirror,
                                        scale=scale, origin=origin))
        if "r" in prim:
            out["r"] = round(float(prim["r"]) * scale, 6)
        if "ry" in prim:
            out["ry"] = round(float(prim["ry"]) * scale, 6)
        if op == "arc":
            a1 = float(prim.get("start", 0.0))
            a2 = float(prim.get("end", 0.0))
            if mirror:
                a1, a2 = -a2, -a1
            out["start"] = round(a1 + rot, 4)
            out["end"] = round(a2 + rot, 4)
        if "width" in prim:
            out["width"] = round(float(prim["width"]) * scale, 4)
    elif op == "text":
        x, y = [float(v) for v in prim.get("at", [0, 0])]
        out["at"] = list(transform_point(x, y, rot=rot, mirror=mirror,
                                         scale=scale, origin=origin))
        out["rotation"] = round(float(prim.get("rotation", 0.0)) + rot, 4)
        if "size" in prim:
            out["size"] = round(float(prim["size"]) * scale, 4)
    else:
        raise ValueError("unknown primitive op %r" % (op,))
    return out


def transform_spec(spec: SymbolSpec, *, rot: int = 0, mirror: int = 0,
                   scale: float = 1.0,
                   origin: tuple[float, float] = (0.0, 0.0)) -> SymbolSpec:
    """返回变换后的新 SymbolSpec（引脚/本体/bbox 全部变换）。"""
    check_pose(rot, mirror, scale)
    pins = []
    for pin in spec.pins:
        p = dict(pin)
        x, y = [float(v) for v in pin["at"]]
        p["at"] = list(transform_point(x, y, rot=rot, mirror=mirror,
                                       scale=scale, origin=origin))
        p["dir"] = transform_dir(str(pin.get("dir", "left")), rot, mirror)
        pins.append(p)
    body = [transform_primitive(prim, rot=rot, mirror=mirror, scale=scale,
                               origin=origin) for prim in spec.body]
    texts = [transform_primitive(prim, rot=rot, mirror=mirror, scale=scale,
                                origin=origin) for prim in spec.texts]
    bbox = _transform_bbox(spec.bbox, rot=rot, mirror=mirror, scale=scale,
                           origin=origin)
    return SymbolSpec(kind=spec.kind, klass=spec.klass, pins=pins, body=body,
                      native=dict(spec.native), bbox=bbox, texts=texts,
                      variants=dict(spec.variants), capability=spec.capability,
                      description=spec.description,
                      anchor_frame=spec.anchor_frame,
                      dynamic_pins=dict(spec.dynamic_pins))


def transform_dir(direction: str, rot: int = 0, mirror: int = 0) -> str:
    """把外法线方向做同样的位姿变换。"""
    vectors = {"left": (-1, 0), "right": (1, 0), "up": (0, 1), "down": (0, -1)}
    if direction not in vectors:
        return direction
    x, y = vectors[direction]
    if mirror:
        y = -y
    if rot == 90:
        x, y = -y, x
    elif rot == 180:
        x, y = -x, -y
    elif rot == 270:
        x, y = y, -x
    if abs(x) >= abs(y):
        return "right" if x > 0 else "left"
    return "up" if y > 0 else "down"


def _transform_bbox(bbox: list[float], *, rot: int, mirror: int, scale: float,
                    origin: tuple[float, float]) -> list[float]:
    x0, y0, x1, y1 = [float(v) for v in bbox]
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    pts = [transform_point(x, y, rot=rot, mirror=mirror, scale=scale, origin=origin)
           for x, y in corners]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def pin_pose(spec: SymbolSpec, name: str, *, rot: int = 0, mirror: int = 0,
             scale: float = 1.0,
             origin: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
    """引脚外端在图纸坐标中的位置。"""
    p = spec.pin(name)
    return transform_point(float(p["at"][0]), float(p["at"][1]), rot=rot,
                           mirror=mirror, scale=scale, origin=origin)


__all__ = ["FOUR_ANGLES", "check_pose", "transform_point", "transform_primitive",
           "transform_spec", "transform_dir", "pin_pose"]
