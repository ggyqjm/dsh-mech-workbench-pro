#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — SymbolSpec 数据模型与校验。

库文件是 JSON（避免 PyYAML 运行依赖）。每个文件可以是单个 symbol 对象，
也可以是 {"symbols": [...]}。
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..geometry import Point, Rect

PRIM_OPS = {"line", "polyline", "polygon", "rect", "circle", "arc", "text"}


@dataclass
class SymbolSpec:
    kind: str
    klass: str = "passive"
    pins: list[dict[str, Any]] = field(default_factory=list)
    body: list[dict[str, Any]] = field(default_factory=list)
    native: dict[str, Any] = field(default_factory=dict)
    bbox: list[float] = field(default_factory=lambda: [-0.5, -0.5, 0.5, 0.5])
    texts: list[dict[str, Any]] = field(default_factory=list)
    variants: dict[str, Any] = field(default_factory=dict)
    capability: str = "both"
    description: str = ""

    # ---- accessors -----------------------------------------------------
    def pin(self, name: str) -> dict[str, Any]:
        for p in self.pins:
            if str(p.get("name")) == str(name):
                return p
        raise KeyError("symbol %s has no pin %r" % (self.kind, name))

    @property
    def bbox_rect(self) -> Rect:
        return Rect(*self.bbox)

    def pin_point(self, name: str) -> Point:
        p = self.pin(name)
        return Point(float(p["at"][0]), float(p["at"][1]))

    def pin_points(self) -> dict[str, Point]:
        return {str(p["name"]): Point(float(p["at"][0]), float(p["at"][1]))
                for p in self.pins}

    def body_points(self) -> list[Point]:
        pts: list[Point] = []
        for prim in self.body:
            op = prim.get("op")
            if op in ("line", "polyline", "polygon"):
                pts.extend(Point(float(x), float(y)) for x, y in prim.get("pts", []))
            elif op == "rect":
                x, y, x1, y1 = prim.get("rect", [0, 0, 0, 0])
                pts.extend([Point(x, y), Point(x1, y)])
            elif op == "circle":
                cx, cy = prim.get("c", [0, 0])
                r = float(prim.get("r", 0))
                pts.extend([Point(cx - r, cy - r), Point(cx + r, cy + r)])
            elif op == "arc":
                cx, cy = prim.get("c", [0, 0])
                r = float(prim.get("r", 0))
                ry = float(prim.get("ry", r))
                a1 = float(prim.get("start", 0.0))
                a2 = float(prim.get("end", 0.0))
                for idx in range(17):
                    ang = math.radians(a1 + (a2 - a1) * idx / 16.0)
                    pts.append(Point(cx + r * math.cos(ang),
                                     cy + ry * math.sin(ang)))
            elif op == "text":
                pts.append(Point(*prim.get("at", [0, 0])))
        return pts

    def ink_bbox(self) -> Rect:
        pts = list(self.pin_points().values()) + self.body_points()
        if not pts:
            return self.bbox_rect
        return Rect(min(p.x for p in pts), min(p.y for p in pts),
                    max(p.x for p in pts), max(p.y for p in pts))

    # ---- serialization --------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "class": self.klass,
                "pins": [dict(p) for p in self.pins],
                "body": [dict(b) for b in self.body],
                "native": dict(self.native), "bbox": list(self.bbox),
                "texts": [dict(t) for t in self.texts],
                "variants": dict(self.variants),
                "capability": self.capability, "description": self.description}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SymbolSpec":
        return cls(kind=str(data["kind"]),
                   klass=str(data.get("class") or data.get("klass") or "passive"),
                   pins=[dict(p) for p in data.get("pins", [])],
                   body=[dict(b) for b in data.get("body", [])],
                   native=dict(data.get("native", {})),
                   bbox=[float(v) for v in data.get("bbox", [-0.5, -0.5, 0.5, 0.5])],
                   texts=[dict(t) for t in data.get("texts", [])],
                   variants=dict(data.get("variants", {})),
                   capability=str(data.get("capability", "both")),
                   description=str(data.get("description", "")))


def validate_symbol(spec: SymbolSpec) -> list[str]:
    errors: list[str] = []
    if not spec.kind:
        errors.append("empty kind")
    names = [str(p.get("name")) for p in spec.pins]
    if len(names) != len(set(names)):
        errors.append("%s: duplicate pin names" % spec.kind)
    for p in spec.pins:
        if "at" not in p or len(p["at"]) != 2:
            errors.append("%s: pin %s missing at[x,y]" % (spec.kind, p.get("name")))
        if p.get("dir") not in ("left", "right", "up", "down"):
            errors.append("%s: pin %s has bad dir %r"
                          % (spec.kind, p.get("name"), p.get("dir")))
    for idx, prim in enumerate(spec.body):
        if prim.get("op") not in PRIM_OPS:
            errors.append("%s: body[%d] unknown op %r" % (spec.kind, idx, prim.get("op")))
    if not (len(spec.bbox) == 4 and spec.bbox[0] <= spec.bbox[2] and spec.bbox[1] <= spec.bbox[3]):
        errors.append("%s: bad bbox %r" % (spec.kind, spec.bbox))
        return errors
    bb = spec.bbox_rect.expand(0.02)
    for p in spec.pins:
        if not bb.contains(spec.pin_point(str(p["name"]))):
            errors.append("%s: pin %s outside bbox" % (spec.kind, p["name"]))
    ink = spec.ink_bbox().expand(0.02)
    if ink.x0 < bb.x0 or ink.y0 < bb.y0 or ink.x1 > bb.x1 or ink.y1 > bb.y1:
        errors.append("%s: body ink %r outside bbox %r" % (spec.kind, ink.as_tuple(), spec.bbox))
    return errors


def load_symbol_file(path: str) -> list[SymbolSpec]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict) and "symbols" in data:
        items = data["symbols"]
    elif isinstance(data, list):
        items = data
    else:
        items = [data]
    return [SymbolSpec.from_dict(item) for item in items]


def load_library(directory: str) -> dict[str, SymbolSpec]:
    registry: dict[str, SymbolSpec] = {}
    if not os.path.isdir(directory):
        return registry
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".json"):
            continue
        for spec in load_symbol_file(os.path.join(directory, name)):
            if spec.kind in registry:
                raise ValueError("duplicate symbol kind %r in %s" % (spec.kind, name))
            registry[spec.kind] = spec
    return registry


def save_library(directory: str, specs: Iterable[SymbolSpec]) -> None:
    os.makedirs(directory, exist_ok=True)
    for spec in specs:
        path = os.path.join(directory, "%s.json" % spec.kind)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(spec.as_dict(), handle, ensure_ascii=False, indent=2)
            handle.write("\n")


__all__ = ["PRIM_OPS", "SymbolSpec", "validate_symbol", "load_symbol_file",
           "load_library", "save_library"]
