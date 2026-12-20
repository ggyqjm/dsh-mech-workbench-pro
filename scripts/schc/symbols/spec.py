#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — SymbolSpec 数据模型与校验。

SymbolSpec 是符号几何的**唯一真源**（v3 契约 §1）：

    {
      "kind": "Q_npn",
      "class": "transistor",
      "anchor_frame": "circuitikz",
      "pins": [{"name": "B", "number": "1", "etype": "passive",
                "at": [-0.60, 0.0], "dir": "left"}, ...],
      "body": [{"op": "circle", "c": [0.135, 0.0], "r": 0.378}, ...],
      "bbox": [-0.60, -0.55, 0.60, 0.55],
      "native": {"c_down": false},
      "variants": {"ansi": {"body": [...], "pins": [...], "bbox": [...]},
                   "iec":  {"body": [...], "pins": [...], "bbox": [...]}},
      "dynamic_pins": {"template": "ic", "names_from": "params.pins"},
      "texts": [],
      "capability": "both"
    }

约定：
  * `pins[].at` 是**连接点**（外端），单位格；Q/M/J/U 与门用实测锚点。
  * `variants` 是完整可替换几何（body + pins + 自己的 bbox），默认几何
    必须与 `variants.ansi` 一致（门类）；没有变体的类别可以省略。
  * `dynamic_pins` 让 IC/Block/Header/R_array/MIXER_RING 从网表 params
    展开引脚；静态 `pins` 只作默认。
  * `bbox` 必须包含 pins ∪ body/text 墨迹。
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..geometry import Point, Rect

PRIM_OPS = {"line", "polyline", "polygon", "rect", "circle", "arc", "text"}
ANCHOR_FRAMES = ("block", "circuitikz")
DYNAMIC_TEMPLATES = ("ic", "block", "header", "r_array", "mixer_ring")
_CIRCUITIKZ_KINDS = {
    "Q_npn", "Q_pnp", "Q_photo", "M_nmos", "M_pmos", "M_nmos_d", "M_pmos_d",
    "J_njfet", "J_pjfet", "U",
    "AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER", "TRI",
    "SCHMITT",
}


def _default_anchor_frame(kind: str) -> str:
    return "circuitikz" if kind in _CIRCUITIKZ_KINDS else "block"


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
    anchor_frame: str = ""
    dynamic_pins: dict[str, Any] = field(default_factory=dict)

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
        return _prim_points(self.body + self.texts)

    def ink_bbox(self) -> Rect:
        pts = list(self.pin_points().values()) + self.body_points()
        if not pts:
            return self.bbox_rect
        return Rect(min(p.x for p in pts), min(p.y for p in pts),
                    max(p.x for p in pts), max(p.y for p in pts))

    # ---- variants ------------------------------------------------------
    def variant_names(self) -> list[str]:
        return sorted(self.variants)

    def variant_spec(self, name: str) -> "SymbolSpec":
        """把某个变体展开为一个独立 SymbolSpec（用于渲染/校验）。"""
        key = str(name or "").strip().lower()
        if key not in self.variants:
            raise KeyError("symbol %s has no variant %r" % (self.kind, name))
        data = self.variants[key]
        bbox = data.get("bbox") or self.bbox
        return SymbolSpec(
            kind=self.kind, klass=self.klass,
            pins=[dict(p) for p in data.get("pins", [])],
            body=[dict(b) for b in data.get("body", [])],
            native=dict(self.native), bbox=[float(v) for v in bbox],
            texts=[dict(t) for t in data.get("texts", self.texts)],
            variants={}, capability=self.capability,
            description=self.description,
            anchor_frame=self.anchor_frame,
            dynamic_pins={})

    # ---- serialization --------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        data = {"kind": self.kind, "class": self.klass,
                "anchor_frame": self.anchor_frame or _default_anchor_frame(self.kind),
                "pins": [dict(p) for p in self.pins],
                "body": [dict(b) for b in self.body],
                "native": dict(self.native), "bbox": list(self.bbox),
                "texts": [dict(t) for t in self.texts],
                "variants": _json_copy(self.variants),
                "capability": self.capability, "description": self.description}
        if self.dynamic_pins:
            data["dynamic_pins"] = _json_copy(self.dynamic_pins)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SymbolSpec":
        kind = str(data["kind"])
        return cls(kind=kind,
                   klass=str(data.get("class") or data.get("klass") or "passive"),
                   pins=[dict(p) for p in data.get("pins", [])],
                   body=[dict(b) for b in data.get("body", [])],
                   native=dict(data.get("native", {})),
                   bbox=[float(v) for v in data.get("bbox", [-0.5, -0.5, 0.5, 0.5])],
                   texts=[dict(t) for t in data.get("texts", [])],
                   variants=_json_copy(data.get("variants", {})),
                   capability=str(data.get("capability", "both")),
                   description=str(data.get("description", "")),
                   anchor_frame=str(data.get("anchor_frame")
                                    or _default_anchor_frame(kind)),
                   dynamic_pins=dict(data.get("dynamic_pins", {})))


def _json_copy(value: Any) -> Any:
    """JSON 深拷贝（避免 dataclass 之间共享嵌套 dict/list）。"""
    return json.loads(json.dumps(value, ensure_ascii=False))


def _prim_points(prims: Iterable[dict[str, Any]]) -> list[Point]:
    pts: list[Point] = []
    for prim in prims:
        op = prim.get("op")
        if op in ("line", "polyline", "polygon"):
            pts.extend(Point(float(x), float(y)) for x, y in prim.get("pts", []))
        elif op == "rect":
            x, y, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
            pts.extend([Point(x, y), Point(x1, y), Point(x1, y1), Point(x, y1)])
        elif op == "circle":
            cx, cy = [float(v) for v in prim.get("c", [0, 0])]
            r = float(prim.get("r", 0))
            pts.extend([Point(cx - r, cy - r), Point(cx + r, cy + r)])
        elif op == "arc":
            cx, cy = [float(v) for v in prim.get("c", [0, 0])]
            r = float(prim.get("r", 0))
            ry = float(prim.get("ry", r))
            a1 = float(prim.get("start", 0.0))
            a2 = float(prim.get("end", 0.0))
            for idx in range(33):
                ang = math.radians(a1 + (a2 - a1) * idx / 32.0)
                pts.append(Point(cx + r * math.cos(ang),
                                 cy + ry * math.sin(ang)))
        elif op == "text":
            x, y = [float(v) for v in prim.get("at", [0, 0])]
            pts.append(Point(x, y))
    return pts


def _bbox_of(pins: Iterable[dict[str, Any]], prims: Iterable[dict[str, Any]]) -> Rect | None:
    pts = list(_prim_points(prims))
    for pin in pins:
        try:
            pts.append(Point(float(pin["at"][0]), float(pin["at"][1])))
        except (KeyError, TypeError, ValueError):
            continue
    if not pts:
        return None
    return Rect(min(p.x for p in pts), min(p.y for p in pts),
                max(p.x for p in pts), max(p.y for p in pts))


def _validate_pin_list(kind: str, pins: list[dict[str, Any]], where: str) -> list[str]:
    errors: list[str] = []
    names = [str(p.get("name")) for p in pins]
    if len(names) != len(set(names)):
        errors.append("%s%s: duplicate pin names" % (kind, where))
    for p in pins:
        if "at" not in p or not isinstance(p["at"], (list, tuple)) or len(p["at"]) != 2:
            errors.append("%s%s: pin %s missing at[x,y]" % (kind, where, p.get("name")))
            continue
        try:
            float(p["at"][0]), float(p["at"][1])
        except (TypeError, ValueError):
            errors.append("%s%s: pin %s non-numeric at" % (kind, where, p.get("name")))
        if p.get("dir") not in ("left", "right", "up", "down"):
            errors.append("%s%s: pin %s has bad dir %r"
                          % (kind, where, p.get("name"), p.get("dir")))
    return errors


def _validate_geometry(kind: str, pins: list[dict[str, Any]],
                       body: list[dict[str, Any]], texts: list[dict[str, Any]],
                       bbox: list[float], where: str = "") -> list[str]:
    errors: list[str] = []
    for idx, prim in enumerate(body):
        if prim.get("op") not in PRIM_OPS:
            errors.append("%s%s: body[%d] unknown op %r"
                          % (kind, where, idx, prim.get("op")))
    if not (len(bbox) == 4 and float(bbox[0]) <= float(bbox[2])
            and float(bbox[1]) <= float(bbox[3])):
        errors.append("%s%s: bad bbox %r" % (kind, where, bbox))
        return errors
    rect = Rect(*[float(v) for v in bbox])
    bb = rect.expand(0.02)
    for p in pins:
        try:
            px, py = float(p["at"][0]), float(p["at"][1])
        except (KeyError, TypeError, ValueError):
            continue
        if not bb.contains(Point(px, py)):
            errors.append("%s%s: pin %s outside bbox"
                          % (kind, where, p.get("name")))
    ink = _bbox_of(pins, list(body) + list(texts))
    if ink is not None:
        ink = ink.expand(0.02)
        if ink.x0 < bb.x0 - 1e-9 or ink.y0 < bb.y0 - 1e-9 \
                or ink.x1 > bb.x1 + 1e-9 or ink.y1 > bb.y1 + 1e-9:
            errors.append("%s%s: body ink %r outside bbox %r"
                          % (kind, where, ink.as_tuple(), list(bbox)))
    return errors


def validate_symbol(spec: SymbolSpec) -> list[str]:
    errors: list[str] = []
    if not spec.kind:
        errors.append("empty kind")
    if (spec.anchor_frame or _default_anchor_frame(spec.kind)) not in ANCHOR_FRAMES:
        errors.append("%s: bad anchor_frame %r" % (spec.kind, spec.anchor_frame))
    errors.extend(_validate_pin_list(spec.kind, spec.pins, ""))
    errors.extend(_validate_geometry(spec.kind, spec.pins, spec.body, spec.texts,
                                     spec.bbox))
    # 变体：完整几何，必须自带 body/pins；bbox 缺省继承主几何。
    if spec.variants:
        if not isinstance(spec.variants, dict):
            errors.append("%s: variants must be a mapping" % spec.kind)
        else:
            for name, variant in spec.variants.items():
                label = "[%s]" % name
                if not isinstance(variant, dict):
                    errors.append("%s%s: variant must be a mapping" % (spec.kind, label))
                    continue
                vbody = [dict(b) for b in variant.get("body", [])]
                vpins = [dict(p) for p in variant.get("pins", [])]
                vtexts = [dict(t) for t in variant.get("texts", [])]
                if not vbody:
                    errors.append("%s%s: empty variant body" % (spec.kind, label))
                if not vpins:
                    errors.append("%s%s: empty variant pins" % (spec.kind, label))
                errors.extend(_validate_pin_list(spec.kind, vpins, label))
                vbbox = [float(v) for v in (variant.get("bbox") or spec.bbox)]
                errors.extend(_validate_geometry(spec.kind, vpins, vbody, vtexts,
                                                 vbbox, label))
    # 动态引脚：模板必须在册；names_from 若给出必须是非空字符串。
    if spec.dynamic_pins:
        if not isinstance(spec.dynamic_pins, dict):
            errors.append("%s: dynamic_pins must be a mapping" % spec.kind)
        else:
            template = str(spec.dynamic_pins.get("template") or "")
            if template not in DYNAMIC_TEMPLATES:
                errors.append("%s: dynamic_pins template %r not in %s"
                              % (spec.kind, template, list(DYNAMIC_TEMPLATES)))
            names_from = spec.dynamic_pins.get("names_from")
            if names_from is not None and not str(names_from).strip():
                errors.append("%s: dynamic_pins names_from empty" % spec.kind)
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


_LIBRARY_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], dict[str, SymbolSpec]]] = {}


def _library_signature(directory: str) -> tuple[tuple[str, int, int], ...]:
    """Cheap fingerprint (name, mtime_ns, size) used to invalidate the cache.

    The bundled symbol library is 200 JSON files; re-parsing them on every
    schematic compile cost ~0.5 s while the files are immutable during a
    process run.  Stat is ~1 ms; if a test / generator edits a symbol file,
    mtime or size changes and the library is reloaded transparently.
    """
    entries: list[tuple[str, int, int]] = []
    with os.scandir(directory) as it:
        for entry in it:
            if not entry.name.endswith(".json") or not entry.is_file():
                continue
            st = entry.stat()
            entries.append((entry.name, st.st_mtime_ns, st.st_size))
    entries.sort()
    return tuple(entries)


def load_library(directory: str) -> dict[str, SymbolSpec]:
    registry: dict[str, SymbolSpec] = {}
    if not os.path.isdir(directory):
        return registry
    key = os.path.abspath(directory)
    signature = _library_signature(directory)
    cached = _LIBRARY_CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return dict(cached[1])
    for name, _mtime, _size in signature:
        for spec in load_symbol_file(os.path.join(directory, name)):
            if spec.kind in registry:
                raise ValueError("duplicate symbol kind %r in %s" % (spec.kind, name))
            registry[spec.kind] = spec
    # Bound the cache so exotic callers creating many temporary libraries do
    # not retain specs forever.
    if len(_LIBRARY_CACHE) >= 16:
        _LIBRARY_CACHE.clear()
    _LIBRARY_CACHE[key] = (signature, registry)
    return dict(registry)


def save_library(directory: str, specs: Iterable[SymbolSpec]) -> None:
    os.makedirs(directory, exist_ok=True)
    for spec in specs:
        path = os.path.join(directory, "%s.json" % spec.kind)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(spec.as_dict(), handle, ensure_ascii=False, indent=2)
            handle.write("\n")


__all__ = ["PRIM_OPS", "ANCHOR_FRAMES", "DYNAMIC_TEMPLATES", "SymbolSpec",
           "validate_symbol", "load_symbol_file", "load_library", "save_library"]
