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


def _bucket_token(bx: int, by: int) -> int:
    """Pack two signed 32-bit bucket coordinates into one small int key."""
    return (bx << 32) ^ (by & 0xFFFFFFFF)


def _bucket_key(x: float, y: float) -> int:
    return _bucket_token(int(math.floor(x / _BUCKET)), int(math.floor(y / _BUCKET)))


def _bucket_range(rect: Rect) -> Iterable[int]:
    x0 = int(math.floor(rect.x0 / _BUCKET))
    x1 = int(math.floor(rect.x1 / _BUCKET))
    y0 = int(math.floor(rect.y0 / _BUCKET))
    y1 = int(math.floor(rect.y1 / _BUCKET))
    for bx in range(x0, x1 + 1):
        for by in range(y0, y1 + 1):
            yield _bucket_token(bx, by)


def _axis_dist(px: float, py: float, sx0: float, sy0: float, sx1: float,
               sy1: float, horizontal: bool, clearance: float) -> float:
    """Exact axis-aligned point->segment distance without allocating Points.

    Near the clearance boundary (where floating rounding could flip <= vs >)
    fall back to the shared geometry routine to preserve bit-for-bit decisions.
    """
    if horizontal:
        if px < sx0:
            dx = px - sx0
        elif px > sx1:
            dx = px - sx1
        else:
            dx = 0.0
        d = math.hypot(dx, py - sy0)
    else:
        if py < sy0:
            dy = py - sy0
        elif py > sy1:
            dy = py - sy1
        else:
            dy = 0.0
        d = math.hypot(px - sx0, dy)
    if abs(d - clearance) <= 1e-9:
        p = Point(px, py)
        if horizontal:
            return point_segment_distance(p, Point(sx0, sy0), Point(sx1, sy1))
        return point_segment_distance(p, Point(sx0, sy0), Point(sx0, sy1))
    return d


def _edge_meta(ax: float, ay: float, bx: float, by: float,
               orientation: int | None, wire_clearance: float) -> tuple:
    """Precompute immutable bucket/bbox data for one candidate grid edge."""
    if ax <= bx:
        cx0, cx1 = ax, bx
    else:
        cx0, cx1 = bx, ax
    if ay <= by:
        cy0, cy1 = ay, by
    else:
        cy0, cy1 = by, ay
    if orientation is None:
        ch = abs(ay - by) < EPS
        cv = abs(ax - bx) < EPS
    else:
        ch = orientation == 0
        cv = not ch
    pad = wire_clearance if wire_clearance > 0.01 else 0.01
    qx0, qy0 = cx0 - pad, cy0 - pad
    qx1, qy1 = cx1 + pad, cy1 + pad
    floor = math.floor
    bx0 = floor(qx0)
    bx1 = floor(qx1)
    by0 = floor(qy0)
    by1 = floor(qy1)
    multi_bucket = bx1 > bx0 or by1 > by0
    if multi_bucket:
        tokens = tuple((bx_i << 32) ^ (by_i & 0xFFFFFFFF)
                       for bx_i in range(bx0, bx1 + 1)
                       for by_i in range(by0, by1 + 1))
    else:
        tokens = ((bx0 << 32) ^ (by0 & 0xFFFFFFFF),)
    return (cx0, cx1, cy0, cy1, qx0, qy0, qx1, qy1, tokens,
            multi_bucket, ch, cv)


class RouteStore:
    """Spatially indexed store of already routed wires + pin points."""

    def __init__(self) -> None:
        self._segments: dict[str, list[tuple[int, WireSegment]]] = {}
        self._segment_objects: dict[int, WireSegment] = {}
        self._next_segment_id = 0
        self._pin_points: dict[str, list[Point]] = {}
        self._seg_buckets: dict[int, dict[int, WireSegment]] = {}
        self._pin_buckets: dict[int, set[str]] = {}
        # Generation stamps for de-duplicating a segment seen in several
        # spatial buckets during one check_edge call (avoids allocating a set
        # for every multi-bucket probe).
        self._seen_stamp: list[int] = []
        self._query_epoch = 0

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
            self._seen_stamp.append(0)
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
        return self.check_edge_xy(net, a.x, a.y, b.x, b.y, cross_cost,
                                  allow_crossings, wire_clearance,
                                  pin_clearance, allow_node_crossings)

    def check_edge_xy(self, net: str, ax: float, ay: float, bx: float, by: float,
                      cross_cost: float, allow_crossings: bool,
                      wire_clearance: float = 0.0, pin_clearance: float = 0.0,
                      allow_node_crossings: bool = False,
                      orientation: int | None = None
                      ) -> tuple[bool, float, int]:
        """Check a candidate segment against all other nets.

        Returns ``(blocked, extra_cost, crossing_count)``.  The ``_xy`` form
        accepts raw coordinates; grid callers pass cached metadata through
        :meth:`check_edge_grid` to avoid recomputing bucket bounds on every
        A* probe.
        """
        meta = _edge_meta(ax, ay, bx, by, orientation, wire_clearance)
        return self.check_edge_grid(
            net, meta, ax, ay, bx, by, cross_cost, allow_crossings,
            wire_clearance, pin_clearance, allow_node_crossings)

    def check_edge_grid(self, net: str, meta: tuple, ax: float, ay: float,
                        bx: float, by: float, cross_cost: float,
                        allow_crossings: bool, wire_clearance: float = 0.0,
                        pin_clearance: float = 0.0,
                        allow_node_crossings: bool = False
                        ) -> tuple[bool, float, int]:
        """Check a grid edge using precomputed bucket/bounds metadata."""
        eps = EPS
        axis_dist = _axis_dist
        psd = point_segment_distance
        classify = classify_orthogonal
        point_cls = Point
        on_seg = on_segment
        (cx0, cx1, cy0, cy1, qx0, qy0, qx1, qy1, tokens, multi_bucket,
         ch, cv) = meta
        a_point = None
        b_point = None
        extra = 0.0
        crossings = 0
        segments_by_bucket = self._seg_buckets
        if multi_bucket:
            self._query_epoch += 1
            epoch = self._query_epoch
            stamps = self._seen_stamp
        for bucket_key in tokens:
            bucket = segments_by_bucket.get(bucket_key)
            if not bucket:
                continue
            for sid, other in bucket.items():
                if multi_bucket:
                    if stamps[sid] == epoch:
                        continue
                    stamps[sid] = epoch
                if other.net == net:
                    continue
                ox0 = other._x0
                ox1 = other._x1
                oy0 = other._y0
                oy1 = other._y1
                if (ox1 < qx0 - eps or qx1 < ox0 - eps
                        or oy1 < qy0 - eps or qy1 < oy0 - eps):
                    continue
                oh = other._horizontal
                # Inline orthogonal classification, identical to
                # classify(a, b, other.a, other.b).
                relation: str | None = None
                if ch:
                    if oh:
                        if abs(ay - oy0) <= eps:
                            overlap = (cx1 if cx1 < ox1 else ox1) - (
                                cx0 if cx0 > ox0 else ox0)
                            if overlap > eps:
                                return True, 0.0, 0
                            if abs(overlap) <= eps:
                                relation = "touch"
                    else:
                        vx = ox0
                        if (cx0 - eps <= vx <= cx1 + eps
                                and oy0 - eps <= ay <= oy1 + eps):
                            if cx0 + eps < vx < cx1 - eps and oy0 + eps < ay < oy1 - eps:
                                relation = "cross"
                            else:
                                relation = "touch"
                elif cv:
                    if oh:
                        if (ox0 - eps <= ax <= ox1 + eps
                                and cy0 - eps <= oy0 <= cy1 + eps):
                            if cy0 + eps < oy0 < cy1 - eps and ox0 + eps < ax < ox1 - eps:
                                relation = "cross"
                            else:
                                relation = "touch"
                    elif abs(ax - ox0) <= eps:
                        overlap = (cy1 if cy1 < oy1 else oy1) - (
                            cy0 if cy0 > oy0 else oy0)
                        if overlap > eps:
                            return True, 0.0, 0
                        if abs(overlap) <= eps:
                            relation = "touch"
                else:
                    # Candidate segments are always orthogonal; keep the
                    # original classifier as a defensive fallback.
                    if a_point is None:
                        a_point = point_cls(ax, ay)
                        b_point = point_cls(bx, by)
                    relation = classify(a_point, b_point, other.a, other.b)
                if relation is None:
                    if wire_clearance > 0.0:
                        if ch and oh:
                            distance = abs(ay - oy0)
                            overlap_end = cx1 if cx1 < ox1 else ox1
                            overlap_start = cx0 if cx0 > ox0 else ox0
                            if (eps < distance < wire_clearance - eps
                                    and overlap_end - overlap_start > eps):
                                return True, 0.0, 0
                        if cv and not oh:
                            distance = abs(ax - ox0)
                            overlap_end = cy1 if cy1 < oy1 else oy1
                            overlap_start = cy0 if cy0 > oy0 else oy0
                            if (eps < distance < wire_clearance - eps
                                    and overlap_end - overlap_start > eps):
                                return True, 0.0, 0
                        oa = other.a
                        ob = other.b
                        if ch or cv:
                            if ch:
                                # candidate horizontal; other horizontal or vertical
                                if axis_dist(ax, ay, ox0, oy0, ox1, oy1, oh, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                                if axis_dist(bx, by, ox0, oy0, ox1, oy1, oh, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                                if axis_dist(oa.x, oa.y, cx0, ay, cx1, ay, True, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                                if axis_dist(ob.x, ob.y, cx0, ay, cx1, ay, True, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                            else:
                                if axis_dist(ax, ay, ox0, oy0, ox1, oy1, oh, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                                if axis_dist(bx, by, ox0, oy0, ox1, oy1, oh, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                                if axis_dist(oa.x, oa.y, ax, cy0, ax, cy1, False, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                                if axis_dist(ob.x, ob.y, ax, cy0, ax, cy1, False, wire_clearance) <= wire_clearance:
                                    return True, 0.0, 0
                        else:
                            if a_point is None:
                                a_point = point_cls(ax, ay)
                                b_point = point_cls(bx, by)
                            if (psd(a_point, oa, ob) <= wire_clearance
                                    or psd(b_point, oa, ob) <= wire_clearance
                                    or psd(oa, a_point, b_point) <= wire_clearance
                                    or psd(ob, a_point, b_point) <= wire_clearance):
                                return True, 0.0, 0
                    continue
                if relation == "overlap":
                    return True, 0.0, 0
                if relation == "touch":
                    allowed_cross = False
                    if (allow_node_crossings and allow_crossings and ch != oh):
                        if ch:  # candidate horizontal, other vertical
                            if (oy0 + eps < ay < oy1 - eps
                                    and cx0 - eps <= ox0 <= cx1 + eps):
                                allowed_cross = True
                        else:  # candidate vertical, other horizontal
                            if (ox0 + eps < ax < ox1 - eps
                                    and cy0 - eps <= oy0 <= cy1 + eps):
                                allowed_cross = True
                    if allowed_cross:
                        crossings += 1
                        extra += cross_cost * 0.5
                        continue
                    return True, 0.0, 0
                # relation == "cross"
                if not allow_crossings:
                    return True, 0.0, 0
                crossings += 1
                extra += cross_cost
                continue
        # Never pass through another net's pin.
        pin_buckets = self._pin_buckets
        if pin_buckets:
            checked_pin_nets = None
            pin_points = self._pin_points
            for bucket_key in tokens:
                pin_bucket = pin_buckets.get(bucket_key)
                if not pin_bucket:
                    continue
                if multi_bucket and checked_pin_nets is None:
                    checked_pin_nets = set()
                for pin_net in pin_bucket:
                    if pin_net == net:
                        continue
                    if checked_pin_nets is not None:
                        if pin_net in checked_pin_nets:
                            continue
                        checked_pin_nets.add(pin_net)
                    for point in pin_points.get(pin_net, ()):
                        if ch:
                            if abs(point.y - ay) <= eps and cx0 - eps <= point.x <= cx1 + eps:
                                return True, 0.0, 0
                        elif cv:
                            if abs(point.x - ax) <= eps and cy0 - eps <= point.y <= cy1 + eps:
                                return True, 0.0, 0
                        else:
                            if a_point is None:
                                a_point = point_cls(ax, ay)
                                b_point = point_cls(bx, by)
                            if on_seg(a_point, b_point, point):
                                return True, 0.0, 0
                        if pin_clearance > 0.0:
                            if ch or cv:
                                if ch:
                                    if axis_dist(point.x, point.y, cx0, ay, cx1, ay, True, wire_clearance) <= pin_clearance + eps:
                                        return True, 0.0, 0
                                else:
                                    if axis_dist(point.x, point.y, ax, cy0, ax, cy1, False, wire_clearance) <= pin_clearance + eps:
                                        return True, 0.0, 0
                            else:
                                if a_point is None:
                                    a_point = point_cls(ax, ay)
                                    b_point = point_cls(bx, by)
                                if psd(point, a_point, b_point) <= pin_clearance + eps:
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
