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
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from ..geometry import EPS, Point, Rect, on_segment, point_segment_distance

_BUCKET = 1.0


@dataclass(frozen=True)
class WireSegment:
    net: str
    a: Point
    b: Point
    _x0: float = field(init=False, repr=False, compare=False)
    _x1: float = field(init=False, repr=False, compare=False)
    _y0: float = field(init=False, repr=False, compare=False)
    _y1: float = field(init=False, repr=False, compare=False)
    _horizontal: bool = field(init=False, repr=False, compare=False)
    _vertical: bool = field(init=False, repr=False, compare=False)
    _length: float = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        ax, ay, bx, by = self.a.x, self.a.y, self.b.x, self.b.y
        object.__setattr__(self, "_x0", ax if ax <= bx else bx)
        object.__setattr__(self, "_x1", bx if ax <= bx else ax)
        object.__setattr__(self, "_y0", ay if ay <= by else by)
        object.__setattr__(self, "_y1", by if ay <= by else ay)
        object.__setattr__(self, "_horizontal", abs(ay - by) < EPS)
        object.__setattr__(self, "_vertical", abs(ax - bx) < EPS)
        object.__setattr__(self, "_length", abs(ax - bx) + abs(ay - by))

    @property
    def horizontal(self) -> bool:
        return self._horizontal

    @property
    def vertical(self) -> bool:
        return self._vertical

    @property
    def x0(self) -> float:
        return self._x0

    @property
    def x1(self) -> float:
        return self._x1

    @property
    def y0(self) -> float:
        return self._y0

    @property
    def y1(self) -> float:
        return self._y1

    @property
    def length(self) -> float:
        return self._length

    def bbox(self) -> Rect:
        return Rect(self._x0, self._y0, self._x1, self._y1)

    def intersects_bounds(self, x0: float, y0: float, x1: float, y1: float) -> bool:
        return not (self._x1 < x0 - EPS or x1 < self._x0 - EPS
                    or self._y1 < y0 - EPS or y1 < self._y0 - EPS)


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
        self._segments: dict[str, list[tuple[int, WireSegment]]] = {}
        self._segment_objects: dict[int, WireSegment] = {}
        self._next_segment_id = 0
        self._pin_points: dict[str, list[Point]] = {}
        self._seg_buckets: dict[tuple[int, int], dict[int, WireSegment]] = {}
        self._pin_buckets: dict[tuple[int, int], set[str]] = {}

    # -- population ---------------------------------------------------------
    def set_pin_points(self, net: str, points: Sequence[Point]) -> None:
        self._clear_pins(net)
        self._pin_points[net] = list(points)
        for point in points:
            bucket = _bucket_key(point.x, point.y)
            self._pin_buckets.setdefault(bucket, set()).add(net)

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
        stored: list[tuple[int, WireSegment]] = []
        for a, b in segments:
            if abs(a.x - b.x) < EPS and abs(a.y - b.y) < EPS:
                continue
            segment = WireSegment(net=net, a=a, b=b)
            sid = self._next_segment_id
            self._next_segment_id += 1
            stored.append((sid, segment))
            self._segment_objects[sid] = segment
            for bucket in _bucket_range(segment.bbox()):
                self._seg_buckets.setdefault(bucket, {})[sid] = segment
        if stored:
            self._segments[net] = stored

    def remove_net(self, net: str) -> None:
        old = self._segments.pop(net, None)
        if not old:
            return
        for sid, segment in old:
            self._segment_objects.pop(sid, None)
            for bucket in _bucket_range(segment.bbox()):
                entries = self._seg_buckets.get(bucket)
                if entries is not None:
                    entries.pop(sid, None)
                    if not entries:
                        self._seg_buckets.pop(bucket, None)

    def segments_of(self, net: str) -> list[WireSegment]:
        return [segment for _sid, segment in self._segments.get(net, ())]

    def all_segments(self) -> list[WireSegment]:
        out: list[WireSegment] = []
        for items in self._segments.values():
            out.extend(segment for _sid, segment in items)
        return out

    def nets_near(self, rect: Rect) -> set[str]:
        found: set[str] = set()
        seen: set[int] = set()
        x0, x1, y0, y1 = rect.x0, rect.x1, rect.y0, rect.y1
        for bucket in _bucket_range(rect):
            for sid, segment in self._seg_buckets.get(bucket, {}).items():
                if sid in seen:
                    continue
                seen.add(sid)
                if segment.intersects_bounds(x0, y0, x1, y1):
                    found.add(segment.net)
        return found

    # -- queries ------------------------------------------------------------
    def point_on_foreign_segment(self, net: str, point: Point) -> bool:
        """True if any other net's wire passes through ``point``."""
        x, y = point.x, point.y
        bucket = _bucket_key(x, y)
        entries = self._seg_buckets.get(bucket)
        if not entries:
            return False
        for segment in entries.values():
            if segment.net == net:
                continue
            if segment._x1 < x - EPS or x < segment._x0 - EPS:
                continue
            if segment._y1 < y - EPS or y < segment._y0 - EPS:
                continue
            if segment._horizontal:
                if abs(segment._y0 - y) <= EPS and segment._x0 - EPS <= x <= segment._x1 + EPS:
                    return True
            elif segment._vertical:
                if abs(segment._x0 - x) <= EPS and segment._y0 - EPS <= y <= segment._y1 + EPS:
                    return True
        return False

    def check_edge(self, net: str, a: Point, b: Point, cross_cost: float,
                   allow_crossings: bool, wire_clearance: float = 0.0,
                   pin_clearance: float = 0.0,
                   allow_node_crossings: bool = False
                   ) -> tuple[bool, float, int]:
        """Check a candidate segment against all other nets.

        Returns ``(blocked, extra_cost, crossing_count)``.

        ``allow_node_crossings`` lets a grid edge end at a point that lies in
        the *strict interior* of a perpendicular foreign segment.  The A*
        search only permits such a node as a straight-through crossing (never
        a turn or endpoint), so the final geometry is a legal schematic
        crossover, not a T-junction.
        """
        ax, ay = a.x, a.y
        bx, by = b.x, b.y
        cx0 = ax if ax <= bx else bx
        cx1 = bx if ax <= bx else ax
        cy0 = ay if ay <= by else by
        cy1 = by if ay <= by else ay
        ch = abs(ay - by) < EPS
        cv = abs(ax - bx) < EPS
        pad = wire_clearance if wire_clearance > 0.01 else 0.01
        qx0, qy0 = cx0 - pad, cy0 - pad
        qx1, qy1 = cx1 + pad, cy1 + pad
        bx0 = int(math.floor(qx0 / _BUCKET))
        bx1 = int(math.floor(qx1 / _BUCKET))
        by0 = int(math.floor(qy0 / _BUCKET))
        by1 = int(math.floor(qy1 / _BUCKET))
        multi_bucket = bx1 > bx0 or by1 > by0

        extra = 0.0
        crossings = 0
        seen_segments: set[int] | None = set() if multi_bucket else None
        segments_by_bucket = self._seg_buckets
        for bx_i in range(bx0, bx1 + 1):
            for by_i in range(by0, by1 + 1):
                bucket = segments_by_bucket.get((bx_i, by_i))
                if not bucket:
                    continue
                for sid, other in bucket.items():
                    if seen_segments is not None:
                        if sid in seen_segments:
                            continue
                        seen_segments.add(sid)
                    if other.net == net:
                        continue
                    ox0 = other.x0
                    ox1 = other.x1
                    oy0 = other.y0
                    oy1 = other.y1
                    if (ox1 < qx0 - EPS or qx1 < ox0 - EPS
                            or oy1 < qy0 - EPS or qy1 < oy0 - EPS):
                        continue
                    relation = classify_orthogonal(a, b, other.a, other.b)
                    if relation == "overlap":
                        return True, 0.0, 0
                    if relation == "touch":
                        allowed_cross = False
                        if (allow_node_crossings and allow_crossings
                                and ch != other.horizontal):
                            # Candidate is perpendicular to the foreign
                            # segment.  A legal grid crossing touches the
                            # foreign segment at an endpoint of this edge;
                            # the contact point must be strictly interior to
                            # the foreign segment.
                            if ch:  # candidate horizontal, other vertical
                                cx, cy = other.a.x, a.y
                                if (other.y0 + EPS < cy < other.y1 - EPS
                                        and abs(cy - a.y) <= EPS
                                        and min(a.x, b.x) - EPS <= cx <= max(a.x, b.x) + EPS):
                                    allowed_cross = True
                            else:  # candidate vertical, other horizontal
                                cx, cy = a.x, other.a.y
                                if (other.x0 + EPS < cx < other.x1 - EPS
                                        and abs(cx - a.x) <= EPS
                                        and min(a.y, b.y) - EPS <= cy <= max(a.y, b.y) + EPS):
                                    allowed_cross = True
                        if allowed_cross:
                            crossings += 1
                            extra += cross_cost * 0.5
                            continue
                        return True, 0.0, 0
                    if relation == "cross":
                        if not allow_crossings:
                            return True, 0.0, 0
                        crossings += 1
                        extra += cross_cost
                        continue
                    if wire_clearance > 0.0:
                        if ch and other.horizontal:
                            distance = abs(ay - other.a.y)
                            overlap_end = cx1 if cx1 < ox1 else ox1
                            overlap_start = cx0 if cx0 > ox0 else ox0
                            if (EPS < distance < wire_clearance - EPS
                                    and overlap_end - overlap_start > EPS):
                                return True, 0.0, 0
                        if cv and other.vertical:
                            distance = abs(ax - other.a.x)
                            overlap_end = cy1 if cy1 < oy1 else oy1
                            overlap_start = cy0 if cy0 > oy0 else oy0
                            if (EPS < distance < wire_clearance - EPS
                                    and overlap_end - overlap_start > EPS):
                                return True, 0.0, 0
                        # Near-miss endpoint clearance: DRC flags an endpoint
                        # within 0.03 of a foreign segment even when the two
                        # segments do not intersect.
                        oa, ob = other.a, other.b
                        if (point_segment_distance(a, oa, ob) <= wire_clearance
                                or point_segment_distance(b, oa, ob) <= wire_clearance
                                or point_segment_distance(oa, a, b) <= wire_clearance
                                or point_segment_distance(ob, a, b) <= wire_clearance):
                            return True, 0.0, 0
        # Never pass through another net's pin.
        checked_pin_nets: set[str] = set()
        pin_buckets = self._pin_buckets
        if pin_buckets:
            pin_points = self._pin_points
            for bx_i in range(bx0, bx1 + 1):
                for by_i in range(by0, by1 + 1):
                    pin_bucket = pin_buckets.get((bx_i, by_i))
                    if not pin_bucket:
                        continue
                    for pin_net in pin_bucket:
                        if pin_net == net or pin_net in checked_pin_nets:
                            continue
                        checked_pin_nets.add(pin_net)
                        for point in pin_points.get(pin_net, ()):
                            if on_segment(a, b, point):
                                return True, 0.0, 0
                            if pin_clearance > 0.0:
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
