#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布线冲突模型。

规则（与旧引擎的电气口径一致）：

* **异网共线重叠** → 禁止（会画成一条线，短路）。
* **异网 T 接 / 端点相触** → 禁止（视觉上等价于 junction）。
* **异网正交十字交叉** → 允许（原理图中不画点即不连接），但计入交叉代价。
* **异网引脚点** → 禁止任何导线穿过（会被读成接线）。
* **同网**：允许重叠/相触/交叉，这些正是 Steiner 树的合并点。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

from ..geometry import EPS, Point, Rect, on_segment

_BUCKET = 1.0


@dataclass(frozen=True)
class WireSegment:
    net: str
    a: Point
    b: Point

    @property
    def horizontal(self) -> bool:
        return abs(self.a.y - self.b.y) < EPS

    @property
    def vertical(self) -> bool:
        return abs(self.a.x - self.b.x) < EPS

    @property
    def x0(self) -> float:
        return min(self.a.x, self.b.x)

    @property
    def x1(self) -> float:
        return max(self.a.x, self.b.x)

    @property
    def y0(self) -> float:
        return min(self.a.y, self.b.y)

    @property
    def y1(self) -> float:
        return max(self.a.y, self.b.y)

    @property
    def length(self) -> float:
        return abs(self.a.x - self.b.x) + abs(self.a.y - self.b.y)

    def bbox(self) -> Rect:
        return Rect(self.x0, self.y0, self.x1, self.y1)


def classify_orthogonal(a: Point, b: Point, c: Point, d: Point) -> str | None:
    """Classify two axis-aligned segments.

    Returns one of ``"overlap"``, ``"touch"``, ``"cross"`` or ``None``.
    """
    ah = abs(a.y - b.y) < EPS
    bh = abs(c.y - d.y) < EPS
    if ah and bh:
        if abs(a.y - c.y) > EPS:
            return None
        ax0, ax1 = min(a.x, b.x), max(a.x, b.x)
        cx0, cx1 = min(c.x, d.x), max(c.x, d.x)
        overlap = min(ax1, cx1) - max(ax0, cx0)
        if overlap > EPS:
            return "overlap"
        if abs(overlap) <= EPS:
            return "touch"
        return None
    if not ah and not bh:
        if abs(a.x - c.x) > EPS:
            return None
        ay0, ay1 = min(a.y, b.y), max(a.y, b.y)
        cy0, cy1 = min(c.y, d.y), max(c.y, d.y)
        overlap = min(ay1, cy1) - max(ay0, cy0)
        if overlap > EPS:
            return "overlap"
        if abs(overlap) <= EPS:
            return "touch"
        return None
    if ah:
        hx0, hx1 = min(a.x, b.x), max(a.x, b.x)
        hy = a.y
        vx = c.x
        vy0, vy1 = min(c.y, d.y), max(c.y, d.y)
        if not (hx0 - EPS <= vx <= hx1 + EPS and vy0 - EPS <= hy <= vy1 + EPS):
            return None
        strict_h = hx0 + EPS < vx < hx1 - EPS
        strict_v = vy0 + EPS < hy < vy1 - EPS
        return "cross" if (strict_h and strict_v) else "touch"
    # a-b vertical, c-d horizontal
    vx = a.x
    vy0, vy1 = min(a.y, b.y), max(a.y, b.y)
    hy = c.y
    hx0, hx1 = min(c.x, d.x), max(c.x, d.x)
    if not (hx0 - EPS <= vx <= hx1 + EPS and vy0 - EPS <= hy <= vy1 + EPS):
        return None
    strict_v = vy0 + EPS < hy < vy1 - EPS
    strict_h = hx0 + EPS < vx < hx1 - EPS
    return "cross" if (strict_v and strict_h) else "touch"


def _bucket_key(x: float, y: float) -> tuple[int, int]:
    return (int(math.floor(x / _BUCKET)), int(math.floor(y / _BUCKET)))


def _bucket_range(rect: Rect) -> Iterable[tuple[int, int]]:
    x0 = int(math.floor(rect.x0 / _BUCKET))
    x1 = int(math.floor(rect.x1 / _BUCKET))
    y0 = int(math.floor(rect.y0 / _BUCKET))
    y1 = int(math.floor(rect.y1 / _BUCKET))
    for bx in range(x0, x1 + 1):
        for by in range(y0, y1 + 1):
            yield (bx, by)


class RouteStore:
    """Spatially indexed store of already routed wires + pin points."""

    def __init__(self) -> None:
        self._segments: dict[str, list[WireSegment]] = {}
        self._pin_points: dict[str, list[Point]] = {}
        self._seg_buckets: dict[tuple[int, int], set[str]] = {}
        self._pin_buckets: dict[tuple[int, int], set[str]] = {}

    # -- population ---------------------------------------------------------
    def set_pin_points(self, net: str, points: Sequence[Point]) -> None:
        self._clear_pins(net)
        self._pin_points[net] = list(points)
        for point in points:
            self._pin_buckets.setdefault(_bucket_key(point.x, point.y), set()).add(net)

    def _clear_pins(self, net: str) -> None:
        for point in self._pin_points.pop(net, []):
            bucket = _bucket_key(point.x, point.y)
            entries = self._pin_buckets.get(bucket)
            if entries is not None:
                entries.discard(net)
                if not entries:
                    self._pin_buckets.pop(bucket, None)

    def add_net(self, net: str, segments: Sequence[tuple[Point, Point]]) -> None:
        self.remove_net(net)
        stored: list[WireSegment] = []
        for a, b in segments:
            if abs(a.x - b.x) < EPS and abs(a.y - b.y) < EPS:
                continue
            segment = WireSegment(net=net, a=a, b=b)
            stored.append(segment)
            for bucket in _bucket_range(segment.bbox()):
                self._seg_buckets.setdefault(bucket, set()).add(net)
        if stored:
            self._segments[net] = stored

    def remove_net(self, net: str) -> None:
        old = self._segments.pop(net, None)
        if not old:
            return
        for segment in old:
            for bucket in _bucket_range(segment.bbox()):
                entries = self._seg_buckets.get(bucket)
                if entries is not None:
                    entries.discard(net)
                    if not entries:
                        self._seg_buckets.pop(bucket, None)

    def segments_of(self, net: str) -> list[WireSegment]:
        return list(self._segments.get(net, []))

    def all_segments(self) -> list[WireSegment]:
        out: list[WireSegment] = []
        for segments in self._segments.values():
            out.extend(segments)
        return out

    def nets_near(self, rect: Rect) -> set[str]:
        found: set[str] = set()
        for bucket in _bucket_range(rect):
            for net in self._seg_buckets.get(bucket, ()):
                if net in found:
                    continue
                if any(segment.bbox().intersects(rect)
                       for segment in self._segments.get(net, [])):
                    found.add(net)
        return found

    # -- queries ------------------------------------------------------------
    def check_edge(self, net: str, a: Point, b: Point, cross_cost: float,
                   allow_crossings: bool, wire_clearance: float = 0.0,
                   pin_clearance: float = 0.0
                   ) -> tuple[bool, float, int]:
        """Check a candidate segment against all other nets.

        Returns ``(blocked, extra_cost, crossing_count)``.
        """
        candidate = WireSegment(net=net, a=a, b=b)
        query_rect = candidate.bbox().expand(max(wire_clearance, 0.01))
        extra = 0.0
        crossings = 0
        checked_nets: set[str] = set()
        for bucket in _bucket_range(query_rect):
            for other_net in self._seg_buckets.get(bucket, ()):
                if other_net == net or other_net in checked_nets:
                    continue
                checked_nets.add(other_net)
                for other in self._segments.get(other_net, []):
                    if not other.bbox().intersects(query_rect):
                        continue
                    relation = classify_orthogonal(a, b, other.a, other.b)
                    if relation in ("overlap", "touch"):
                        return True, 0.0, 0
                    if relation == "cross":
                        if not allow_crossings:
                            return True, 0.0, 0
                        crossings += 1
                        extra += cross_cost
                        continue
                    if wire_clearance > 0.0:
                        if _parallel_too_close(candidate, other, wire_clearance):
                            return True, 0.0, 0
                        # Near-miss endpoint clearance: DRC flags an endpoint
                        # within 0.03 of a foreign segment even when the two
                        # segments do not intersect.
                        from ..geometry import point_segment_distance
                        for point in (a, b):
                            if point_segment_distance(point, other.a,
                                                      other.b) <= wire_clearance:
                                return True, 0.0, 0
                        for point in (other.a, other.b):
                            if point_segment_distance(point, a, b) <= wire_clearance:
                                return True, 0.0, 0
        # Never pass through another net's pin.
        checked_pin_nets: set[str] = set()
        for bucket in _bucket_range(query_rect):
            for pin_net in self._pin_buckets.get(bucket, ()):
                if pin_net == net or pin_net in checked_pin_nets:
                    continue
                checked_pin_nets.add(pin_net)
                for point in self._pin_points.get(pin_net, []):
                    if on_segment(a, b, point):
                        return True, 0.0, 0
                    if pin_clearance > 0.0:
                        from ..geometry import point_segment_distance
                        if point_segment_distance(point, a, b) <= pin_clearance + EPS:
                            return True, 0.0, 0
        return False, extra, crossings


def _parallel_too_close(a: WireSegment, b: WireSegment, clearance: float) -> bool:
    if a.horizontal and b.horizontal:
        distance = abs(a.a.y - b.a.y)
        if EPS < distance < clearance - EPS:
            return min(a.x1, b.x1) - max(a.x0, b.x0) > EPS
    if a.vertical and b.vertical:
        distance = abs(a.a.x - b.a.x)
        if EPS < distance < clearance - EPS:
            return min(a.y1, b.y1) - max(a.y0, b.y0) > EPS
    return False


__all__ = ["WireSegment", "RouteStore", "classify_orthogonal"]
