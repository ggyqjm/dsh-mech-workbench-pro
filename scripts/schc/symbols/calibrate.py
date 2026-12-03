#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SymbolSpec 锚点校准与锚点清单。

校准做三件事（全部可重复、幂等）：
1. **引脚吸附**：引脚若落在本体墨迹 bbox 内 0.08 格以内，吸附到本体边界
   （v1 里 MUX/COUNTER 的引脚陷在框内 0.05，v2 统一拉到框沿）。
2. **补引线**：引脚若未接触任何本体墨迹，自动补一条正交引线到最近墨迹点
   ——保证 SymbolSpec 的 `inscribe` 不变量（每条引线终止于引脚/本体）。
3. **bbox 收紧**：bbox = 全部引脚 ∪ 本体墨迹（含文字锚点）的并集。

产物 `symbols/anchors/manifest.json`：每类的引脚锚点、墨迹 bbox、规格校验和；
门禁重算不一致即红（防手改 JSON）。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from typing import Any, Iterable, Sequence

from ..geometry import Point, Rect
from .spec import SymbolSpec


def _n(v: float) -> float:
    return round(float(v), 6)


# ---------------------------------------------------------------------------
# 采样
# ---------------------------------------------------------------------------
def sample_primitive(prim: dict[str, Any], *, circle_samples: int = 48,
                     arc_samples: int = 32) -> list[Point]:
    """图元 → 采样点（直线端点 / 弧与圆折线近似 / 文字锚点）。"""
    op = prim.get("op")
    if op in ("line", "polyline", "polygon"):
        return [Point(_n(x), _n(y)) for x, y in prim.get("pts", [])]
    if op == "rect":
        x0, y0, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
        return [Point(x0, y0), Point(x1, y0), Point(x1, y1), Point(x0, y1)]
    if op in ("circle", "arc"):
        cx, cy = [float(v) for v in prim.get("c", [0, 0])]
        r = float(prim.get("r", 0.0))
        ry = float(prim.get("ry", r))
        if op == "circle":
            a1, a2, samples = 0.0, 360.0, circle_samples
            angles = [a1 + (a2 - a1) * i / samples for i in range(samples + 1)]
        else:
            a1 = float(prim.get("start", 0.0))
            a2 = float(prim.get("end", 0.0))
            angles = [a1 + (a2 - a1) * i / arc_samples
                      for i in range(arc_samples + 1)]
            # 补上落在弧段内的四个基数角，保证 bbox 精确
            lo, hi = min(a1, a2), max(a1, a2)
            for base in (0.0, 90.0, 180.0, 270.0, 360.0):
                for cand in (base, base - 360.0, base + 360.0):
                    if lo - 1e-9 <= cand <= hi + 1e-9:
                        angles.append(cand)
        pts = []
        for ang_deg in angles:
            ang = math.radians(ang_deg)
            pts.append(Point(_n(cx + r * math.cos(ang)),
                             _n(cy + ry * math.sin(ang))))
        return pts
    if op == "text":
        x, y = [float(v) for v in prim.get("at", [0, 0])]
        return [Point(_n(x), _n(y))]
    raise ValueError("unknown primitive op %r" % (op,))


def sample_spec(spec: SymbolSpec, *, include_text: bool = True) -> list[Point]:
    pts: list[Point] = []
    for prim in spec.body:
        pts.extend(sample_primitive(prim))
    if include_text:
        for prim in spec.texts:
            pts.extend(sample_primitive(prim))
    return pts


def ink_bbox(spec: SymbolSpec) -> Rect:
    pts = sample_spec(spec)
    if not pts:
        return Rect(0.0, 0.0, 0.0, 0.0)
    return Rect(min(p.x for p in pts), min(p.y for p in pts),
                max(p.x for p in pts), max(p.y for p in pts))


def ink_segments(spec: SymbolSpec) -> list[tuple[Point, Point]]:
    """所有墨迹（不含文字）→ 线段列表；圆/弧按采样折线展开。"""
    segs: list[tuple[Point, Point]] = []
    for prim in spec.body:
        op = prim.get("op")
        if op == "text":
            continue
        pts = sample_primitive(prim)
        if op == "rect":
            pts = pts + [pts[0]]
        if op == "polygon":
            pts = pts + [pts[0]]
        for idx in range(len(pts) - 1):
            segs.append((pts[idx], pts[idx + 1]))
    return segs


def point_distance_to_segments(p: Point,
                               segs: Sequence[tuple[Point, Point]]) -> tuple[float, Point]:
    """点到墨迹的最近距离与最近点。"""
    best = (float("inf"), p)
    for a, b in segs:
        dx, dy = b.x - a.x, b.y - a.y
        if abs(dx) < 1e-12 and abs(dy) < 1e-12:
            q = a
        else:
            t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy)
            t = max(0.0, min(1.0, t))
            q = Point(a.x + t * dx, a.y + t * dy)
        dist = p.distance_to(q)
        if dist < best[0]:
            best = (dist, q)
    return best


def is_pin_attached(spec: SymbolSpec, pin: dict[str, Any], tol: float = 0.03) -> bool:
    p = Point(float(pin["at"][0]), float(pin["at"][1]))
    dist, _ = point_distance_to_segments(p, ink_segments(spec))
    return dist <= tol


# ---------------------------------------------------------------------------
# 校准
# ---------------------------------------------------------------------------
def _snap_pin(pin: dict[str, Any], bbox: Rect, tol: float) -> None:
    x, y = [float(v) for v in pin["at"]]
    direction = str(pin.get("dir", "left"))
    if direction == "left" and bbox.x0 < x < bbox.x1 and x - bbox.x0 <= tol:
        if bbox.y0 - 1e-9 <= y <= bbox.y1 + 1e-9:
            x = bbox.x0
    elif direction == "right" and bbox.x0 < x < bbox.x1 and bbox.x1 - x <= tol:
        if bbox.y0 - 1e-9 <= y <= bbox.y1 + 1e-9:
            x = bbox.x1
    elif direction == "down" and bbox.y0 < y < bbox.y1 and y - bbox.y0 <= tol:
        if bbox.x0 - 1e-9 <= x <= bbox.x1 + 1e-9:
            y = bbox.y0
    elif direction == "up" and bbox.y0 < y < bbox.y1 and bbox.y1 - y <= tol:
        if bbox.x0 - 1e-9 <= x <= bbox.x1 + 1e-9:
            y = bbox.y1
    pin["at"] = [_n(x), _n(y)]


def _lead_path(pin: dict[str, Any], nearest: Point) -> list[list[float]] | None:
    """从引脚到最近墨迹点的正交折线；重合则返回 None。"""
    px, py = [float(v) for v in pin["at"]]
    qx, qy = nearest.x, nearest.y
    if abs(px - qx) < 1e-9 and abs(py - qy) < 1e-9:
        return None
    direction = str(pin.get("dir", "left"))
    if abs(px - qx) < 1e-9 or abs(py - qy) < 1e-9:
        return [[_n(px), _n(py)], [_n(qx), _n(qy)]]
    if direction in ("left", "right"):
        elbow = (qx, py)
    else:
        elbow = (px, qy)
    return [[_n(px), _n(py)], [_n(elbow[0]), _n(elbow[1])], [_n(qx), _n(qy)]]


def _prim_segments(prim: dict[str, Any]) -> list[tuple[Point, Point]]:
    op = prim.get("op")
    if op == "text":
        return []
    pts = sample_primitive(prim)
    if op == "rect" or op == "polygon":
        pts = pts + [pts[0]]
    return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


def _pin_at(spec: SymbolSpec, point: Point, tol: float = 1e-4) -> bool:
    return any(abs(point.x - float(p["at"][0])) <= tol
               and abs(point.y - float(p["at"][1])) <= tol
               for p in spec.pins)


def _repair_loose_leads(spec: SymbolSpec, *, tol: float = 0.03) -> None:
    """把“一端接引脚、另一端悬空”的旧画法引线补到最近墨迹上。

    只修这一种情况：老画笔里有少数符号（BATTERY/NC）引线没画到本体，
    会让 inscribe 不变量红。补线取最近墨迹点，按引脚朝向做正交折线。
    """
    for idx, prim in enumerate(list(spec.body)):
        if prim.get("op") not in ("line", "polyline"):
            continue
        pts = [Point(float(x), float(y)) for x, y in prim.get("pts", [])]
        if len(pts) < 2:
            continue
        others: list[tuple[Point, Point]] = []
        for jdx, other in enumerate(spec.body):
            if jdx == idx:
                continue
            others.extend(_prim_segments(other))
        if not others:
            continue
        for end_index in (0, -1):
            end = pts[end_index]
            if not _pin_at(spec, end):
                continue
            other = pts[-1] if end_index == 0 else pts[0]
            dist, nearest = point_distance_to_segments(other, others)
            if dist <= tol:
                continue
            # 用最近墨迹点生成正交补线；从引脚端向自由端方向走
            pin = next(p for p in spec.pins
                       if abs(end.x - float(p["at"][0])) <= 1e-4
                       and abs(end.y - float(p["at"][1])) <= 1e-4)
            pdir = str(pin.get("dir", "left"))
            if abs(other.x - nearest.x) < 1e-9 or abs(other.y - nearest.y) < 1e-9:
                extra = [[_n(nearest.x), _n(nearest.y)]]
            else:
                if pdir in ("left", "right"):
                    elbow = (nearest.x, other.y)
                else:
                    elbow = (other.x, nearest.y)
                extra = [[_n(elbow[0]), _n(elbow[1])],
                         [_n(nearest.x), _n(nearest.y)]]
            if end_index == 0:
                # 引脚在首点 → 自由端是尾点 → 追加
                prim["pts"] = prim["pts"] + extra
            else:
                # 引脚在尾点 → 自由端是首点 → 前插
                prim["pts"] = extra[::-1] + prim["pts"]
            break


def calibrate_symbol(spec: SymbolSpec, *, snap_tol: float = 0.08,
                     attach_tol: float = 0.03,
                     lead_width: float = 1.4) -> SymbolSpec:
    """返回校准后的新 SymbolSpec（幂等）。"""
    out = SymbolSpec.from_dict(spec.as_dict())
    bbox = ink_bbox(out)
    for pin in out.pins:
        _snap_pin(pin, bbox, snap_tol)
    # 只为“未接触墨迹”的引脚补引线；最近点按原始墨迹算
    segs = ink_segments(out)
    leads: list[dict[str, Any]] = []
    for pin in out.pins:
        p = Point(float(pin["at"][0]), float(pin["at"][1]))
        dist, nearest = point_distance_to_segments(p, segs)
        if dist <= attach_tol:
            continue
        path = _lead_path(pin, nearest)
        if path and len(path) >= 2:
            leads.append({"op": "polyline", "pts": path, "width": lead_width})
    if leads:
        out.body.extend(leads)
    _repair_loose_leads(out, tol=attach_tol)
    # bbox = pins ∪ 墨迹
    pts = sample_spec(out)
    pts += [Point(float(p["at"][0]), float(p["at"][1])) for p in out.pins]
    if pts:
        out.bbox = [_n(min(p.x for p in pts)), _n(min(p.y for p in pts)),
                    _n(max(p.x for p in pts)), _n(max(p.y for p in pts))]
    return out


def calibrate_library(specs: Iterable[SymbolSpec]) -> list[SymbolSpec]:
    return [calibrate_symbol(spec) for spec in specs]


# ---------------------------------------------------------------------------
# 锚点清单（symbols/anchors/manifest.json）
# ---------------------------------------------------------------------------
def spec_checksum(spec: SymbolSpec) -> str:
    blob = json.dumps(spec.as_dict(), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def build_manifest(specs: Iterable[SymbolSpec]) -> dict[str, Any]:
    items = sorted(specs, key=lambda s: s.kind)
    symbols: dict[str, Any] = {}
    for spec in items:
        ink = ink_bbox(spec)
        symbols[spec.kind] = {
            "class": spec.klass,
            "bbox": [_n(v) for v in spec.bbox],
            "ink_bbox": [_n(v) for v in ink.as_tuple()],
            "pins": {str(p["name"]): [_n(p["at"][0]), _n(p["at"][1])]
                     for p in spec.pins},
            "pin_count": len(spec.pins),
            "body_prims": len(spec.body),
            "checksum": spec_checksum(spec),
        }
    library_blob = json.dumps(symbols, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":")).encode("utf-8")
    return {
        "schema": 2,
        "tool": "scripts/schc/symbols/calibrate.py",
        "units": {"geometry": "cell"},
        "count": len(items),
        "library_sha256": hashlib.sha256(library_blob).hexdigest(),
        "symbols": symbols,
    }


def write_manifest(specs: Iterable[SymbolSpec], path: str) -> dict[str, Any]:
    payload = build_manifest(specs)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return payload


def verify_manifest(specs: Iterable[SymbolSpec], path: str) -> list[str]:
    """重算清单并与文件比对；返回问题列表（空 = 一致）。"""
    errors: list[str] = []
    if not os.path.isfile(path):
        return ["anchor manifest missing: %s" % path]
    with open(path, "r", encoding="utf-8") as handle:
        old = json.load(handle)
    new = build_manifest(specs)
    if int(old.get("count", -1)) != new["count"]:
        errors.append("manifest count %r != %d" % (old.get("count"), new["count"]))
    if old.get("library_sha256") != new["library_sha256"]:
        errors.append("manifest library_sha256 stale (specs changed, rerun generate)")
    old_symbols = old.get("symbols") or {}
    for kind, entry in new["symbols"].items():
        got = old_symbols.get(kind)
        if got is None:
            errors.append("manifest missing symbol %s" % kind)
            continue
        for field in ("bbox", "pins", "checksum", "class", "pin_count"):
            if got.get(field) != entry[field]:
                errors.append("manifest %s.%s mismatch" % (kind, field))
    extra = sorted(set(old_symbols) - set(new["symbols"]))
    if extra:
        errors.append("manifest has extra symbols: %s" % ", ".join(extra))
    return errors


__all__ = ["sample_primitive", "sample_spec", "ink_bbox", "ink_segments",
           "point_distance_to_segments", "is_pin_attached", "calibrate_symbol",
           "calibrate_library", "spec_checksum", "build_manifest",
           "write_manifest", "verify_manifest"]
