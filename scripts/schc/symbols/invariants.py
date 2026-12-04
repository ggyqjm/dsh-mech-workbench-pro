#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SymbolSpec 不变量检查（v2 符号库门禁的核心）。

与 spec.validate_symbol（结构校验）互补，本模块检查**几何语义**：

  * PIN_UNATTACHED   —— 引脚外端没有接触任何本体墨迹（悬空引脚）。
  * LEAD_LOOSE_END   —— 一条引线一端接在引脚上，另一端悬空（没接到本体）。
  * PIN_OFF_BOUNDARY —— 引脚外端不在 bbox 边界上（外端应是最外侧点）。
  * PIN_DIR_SIDE     —— 引脚 dir 与它在 bbox 上的位置不一致（左引脚不在左边）。
  * PIN_DUPLICATE_POS—— 两个引脚落在同一点。
  * BODY_EMPTY / BAD_OP / BAD_ETYPE / BAD_CAPABILITY / NONFINITE。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from ..geometry import Point, Rect
from .calibrate import _prim_segments, ink_segments, point_distance_to_segments
from .spec import PRIM_OPS, SymbolSpec, validate_symbol

ETYPES = {"input", "output", "bidirectional", "power_in", "passive",
          "no_connect"}
CAPABILITIES = {"both", "tikz-only", "svg-only"}
EPS = 1e-6


@dataclass(frozen=True)
class Issue:
    kind: str
    code: str
    message: str
    severity: str = "error"

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "code": self.code, "severity": self.severity,
                "message": self.message}


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _points_of(prim: dict[str, Any]) -> list[Point]:
    op = prim.get("op")
    if op in ("line", "polyline", "polygon"):
        return [Point(float(x), float(y)) for x, y in prim.get("pts", [])]
    if op == "rect":
        x0, y0, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
        return [Point(x0, y0), Point(x1, y1)]
    if op in ("circle", "arc"):
        cx, cy = [float(v) for v in prim.get("c", [0, 0])]
        r = float(prim.get("r", 0.0))
        ry = float(prim.get("ry", r))
        return [Point(cx - r, cy - ry), Point(cx + r, cy + ry)]
    if op == "text":
        x, y = [float(v) for v in prim.get("at", [0, 0])]
        return [Point(x, y)]
    return []


def _bbox_edge_distance(p: Point, bbox: Rect) -> float:
    return min(abs(p.x - bbox.x0), abs(p.x - bbox.x1),
               abs(p.y - bbox.y0), abs(p.y - bbox.y1))


def _side_ok(p: Point, direction: str, bbox: Rect, tol: float) -> bool:
    if direction == "left":
        return abs(p.x - bbox.x0) <= tol and bbox.y0 - tol <= p.y <= bbox.y1 + tol
    if direction == "right":
        return abs(p.x - bbox.x1) <= tol and bbox.y0 - tol <= p.y <= bbox.y1 + tol
    if direction == "down":
        return abs(p.y - bbox.y0) <= tol and bbox.x0 - tol <= p.x <= bbox.x1 + tol
    if direction == "up":
        return abs(p.y - bbox.y1) <= tol and bbox.x0 - tol <= p.x <= bbox.x1 + tol
    return False


def _segment_distance(p: Point, segs: Sequence[tuple[Point, Point]]) -> float:
    if not segs:
        return float("inf")
    return point_distance_to_segments(p, segs)[0]


def check_symbol(spec: SymbolSpec, *, tol: float = 0.03) -> list[Issue]:
    """返回该符号的全部不变量问题；空列表 = 通过。"""
    issues: list[Issue] = []
    for message in validate_symbol(spec):
        issues.append(Issue(spec.kind, "SPEC", message))

    if not spec.body:
        issues.append(Issue(spec.kind, "BODY_EMPTY", "symbol has empty body"))
    if spec.capability not in CAPABILITIES:
        issues.append(Issue(spec.kind, "BAD_CAPABILITY",
                            "capability %r not in %s" % (spec.capability,
                                                         sorted(CAPABILITIES))))

    bbox = spec.bbox_rect
    seen_pos: dict[tuple[int, int], str] = {}
    for pin in spec.pins:
        name = str(pin.get("name"))
        etype = str(pin.get("etype", ""))
        if etype not in ETYPES:
            issues.append(Issue(spec.kind, "BAD_ETYPE",
                                "pin %s has etype %r" % (name, etype)))
        try:
            p = Point(float(pin["at"][0]), float(pin["at"][1]))
        except (KeyError, TypeError, ValueError):
            continue
        key = (round(p.x * 1000), round(p.y * 1000))
        if key in seen_pos:
            issues.append(Issue(spec.kind, "PIN_DUPLICATE_POS",
                                "pins %s and %s share position %r"
                                % (seen_pos[key], name, p.as_tuple())))
        seen_pos[key] = name
        if _bbox_edge_distance(p, bbox) > tol:
            issues.append(Issue(spec.kind, "PIN_OFF_BOUNDARY",
                                "pin %s at %r is not on bbox boundary %r"
                                % (name, p.as_tuple(), bbox.as_tuple())))
        direction = str(pin.get("dir", ""))
        if direction not in ("left", "right", "up", "down"):
            issues.append(Issue(spec.kind, "BAD_DIR",
                                "pin %s has dir %r" % (name, direction)))
        elif not _side_ok(p, direction, bbox, max(tol, 0.06)):
            issues.append(Issue(spec.kind, "PIN_DIR_SIDE",
                                "pin %s dir=%s but sits at %r in bbox %r"
                                % (name, direction, p.as_tuple(), bbox.as_tuple())))

    # 引线：一端落在引脚上的开放路径，另一端必须接其它墨迹或另一个引脚
    pin_tol = 1e-4
    prim_segs = [_prim_segments(prim) for prim in spec.body]
    for idx, prim in enumerate(spec.body):
        if prim.get("op") not in ("line", "polyline"):
            continue
        pts = _points_of(prim)
        if len(pts) < 2:
            continue
        for end_index in (0, -1):
            end = pts[end_index]
            if not any(abs(end.x - float(p["at"][0])) <= pin_tol
                       and abs(end.y - float(p["at"][1])) <= pin_tol
                       for p in spec.pins):
                continue
            other = pts[-1] if end_index == 0 else pts[0]
            if any(abs(other.x - float(p["at"][0])) <= pin_tol
                   and abs(other.y - float(p["at"][1])) <= pin_tol
                   for p in spec.pins):
                continue
            others = [seg for jdx, segs in enumerate(prim_segs) if jdx != idx
                      for seg in segs]
            if _segment_distance(other, others) > tol:
                issues.append(Issue(spec.kind, "LEAD_LOOSE_END",
                                    "lead from pin at %r ends free at %r"
                                    % (end.as_tuple(), other.as_tuple())))

    # 引脚附着：每个引脚必须接触墨迹
    segs = ink_segments(spec)
    for pin in spec.pins:
        try:
            p = Point(float(pin["at"][0]), float(pin["at"][1]))
        except (KeyError, TypeError, ValueError):
            continue
        if _segment_distance(p, segs) > tol:
            issues.append(Issue(spec.kind, "PIN_UNATTACHED",
                                "pin %s at %r does not touch body ink"
                                % (pin.get("name"), p.as_tuple())))

    # 坐标有限性与图元结构
    for idx, prim in enumerate(spec.body):
        op = prim.get("op")
        if op not in PRIM_OPS:
            issues.append(Issue(spec.kind, "BAD_OP",
                                "body[%d] unknown op %r" % (idx, op)))
            continue
        for p in _points_of(prim):
            if not (_finite(p.x) and _finite(p.y)):
                issues.append(Issue(spec.kind, "NONFINITE",
                                    "body[%d] non-finite coordinate" % idx))
        if op == "text" and not str(prim.get("text", "")):
            issues.append(Issue(spec.kind, "TEXT_EMPTY",
                                "body[%d] text primitive has empty text" % idx))
    # v3：变体几何逐套跑同一组不变量（门皮肤 ANSI/IEC 不许有死引脚）
    for name in sorted(spec.variants):
        try:
            variant = spec.variant_spec(name)
        except Exception as exc:  # noqa: BLE001
            issues.append(Issue(spec.kind, "VARIANT_BROKEN",
                                "variant %s cannot expand: %r" % (name, exc)))
            continue
        for issue in check_symbol(variant):
            issues.append(Issue(spec.kind, issue.code,
                                "variant[%s]: %s" % (name, issue.message)))
    # v3：动态模板默认展开必须等于静态 pins
    if spec.dynamic_pins:
        from .dynamic import check_dynamic
        for message in check_dynamic(spec):
            issues.append(Issue(spec.kind, "DYNAMIC_MISMATCH", message))
    return issues


def check_library(specs: Iterable[SymbolSpec]) -> dict[str, list[Issue]]:
    return {spec.kind: check_symbol(spec) for spec in specs}


def issue_count(report: dict[str, list[Issue]]) -> int:
    return sum(len(v) for v in report.values())


def format_report(report: dict[str, list[Issue]], limit: int = 40) -> str:
    lines: list[str] = []
    for kind in sorted(report):
        for issue in report[kind]:
            lines.append("[%s] %s: %s" % (issue.severity, kind, issue.message))
    if len(lines) > limit:
        lines = lines[:limit] + ["... (%d more)" % (len(lines) - limit)]
    return "\n".join(lines)


__all__ = ["ETYPES", "CAPABILITIES", "Issue", "check_symbol", "check_library",
           "issue_count", "format_report"]
