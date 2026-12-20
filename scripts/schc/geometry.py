#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 唯一几何库。

所有坐标单位为“格”（cell）。本模块不得 import 其它 schc 子模块。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

EPS = 1e-9


@dataclass(frozen=True)
class Point:
    x: float
    y: float

    def __add__(self, other: "Point") -> "Point":
        return Point(self.x + other.x, self.y + other.y)

    def __sub__(self, other: "Point") -> "Point":
        return Point(self.x - other.x, self.y - other.y)

    def __mul__(self, k: float) -> "Point":
        return Point(self.x * k, self.y * k)

    def distance_to(self, other: "Point") -> float:
        return math.hypot(self.x - other.x, self.y - other.y)

    def manhattan_to(self, other: "Point") -> float:
        return abs(self.x - other.x) + abs(self.y - other.y)

    def as_tuple(self) -> tuple[float, float]:
        return (self.x, self.y)


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        if self.x0 > self.x1:
            object.__setattr__(self, "x0", self.x1)
            object.__setattr__(self, "x1", self.x0)
        if self.y0 > self.y1:
            object.__setattr__(self, "y0", self.y1)
            object.__setattr__(self, "y1", self.y0)

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def center(self) -> Point:
        return Point((self.x0 + self.x1) / 2.0, (self.y0 + self.y1) / 2.0)

    def expand(self, d: float) -> "Rect":
        return Rect(self.x0 - d, self.y0 - d, self.x1 + d, self.y1 + d)

    def contains(self, p: Point) -> bool:
        return (self.x0 - EPS <= p.x <= self.x1 + EPS
                and self.y0 - EPS <= p.y <= self.y1 + EPS)

    def intersects(self, other: "Rect") -> bool:
        return not (self.x1 < other.x0 - EPS or other.x1 < self.x0 - EPS
                    or self.y1 < other.y0 - EPS or other.y1 < self.y0 - EPS)

    def union(self, other: "Rect") -> "Rect":
        return Rect(min(self.x0, other.x0), min(self.y0, other.y0),
                    max(self.x1, other.x1), max(self.y1, other.y1))

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


def orientation(a: Point, b: Point, c: Point) -> float:
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)


def on_segment(a: Point, b: Point, p: Point) -> bool:
    if abs(orientation(a, b, p)) > EPS:
        return False
    return (min(a.x, b.x) - EPS <= p.x <= max(a.x, b.x) + EPS
            and min(a.y, b.y) - EPS <= p.y <= max(a.y, b.y) + EPS)


def segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    """True for proper crossing and collinear overlap; touching counts."""
    o1 = orientation(a, b, c)
    o2 = orientation(a, b, d)
    o3 = orientation(c, d, a)
    o4 = orientation(c, d, b)
    if ((o1 > EPS and o2 < -EPS) or (o1 < -EPS and o2 > EPS)) and \
       ((o3 > EPS and o4 < -EPS) or (o3 < -EPS and o4 > EPS)):
        return True
    return (on_segment(a, b, c) or on_segment(a, b, d)
            or on_segment(c, d, a) or on_segment(c, d, b))


def point_segment_distance(p: Point, a: Point, b: Point) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    if abs(dx) < EPS and abs(dy) < EPS:
        return p.distance_to(a)
    if dy == 0.0:
        # Exact same arithmetic as the generic projection below, without the
        # two Point allocations; schematic segments are axis-aligned.
        t = ((p.x - a.x) * dx) / (dx * dx)
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        return math.hypot(p.x - (a.x + t * dx), p.y - a.y)
    if dx == 0.0:
        t = ((p.y - a.y) * dy) / (dy * dy)
        if t < 0.0:
            t = 0.0
        elif t > 1.0:
            t = 1.0
        return math.hypot(p.x - a.x, p.y - (a.y + t * dy))
    t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    proj = Point(a.x + t * dx, a.y + t * dy)
    return p.distance_to(proj)


def segment_rect_intersects(a: Point, b: Point, rect: Rect) -> bool:
    """Liang-Barsky; a segment touching the boundary counts as intersecting."""
    x0, y0, x1, y1 = rect.x0, rect.y0, rect.x1, rect.y1
    ax, ay, bx, by = a.x, a.y, b.x, b.y
    # Cheap bbox rejection before the 4-edge slab loop; exact for arbitrary
    # segments because a segment lies wholly inside its endpoint bbox.
    if ((ax < x0 - EPS and bx < x0 - EPS)
            or (ax > x1 + EPS and bx > x1 + EPS)
            or (ay < y0 - EPS and by < y0 - EPS)
            or (ay > y1 + EPS and by > y1 + EPS)):
        return False
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if abs(p) < EPS:
            if q < -EPS:
                return False
        else:
            r = q / p
            if p < 0:
                if r > t1 + EPS:
                    return False
                if r > t0:
                    t0 = r
            else:
                if r < t0 - EPS:
                    return False
                if r < t1:
                    t1 = r
    return True


def rects_overlap(a: Rect, b: Rect, margin: float = 0.0) -> bool:
    return not (a.x1 + margin < b.x0 - EPS or b.x1 + margin < a.x0 - EPS
                or a.y1 + margin < b.y0 - EPS or b.y1 + margin < a.y0 - EPS)


def polyline_length(points: Sequence[Point]) -> float:
    return sum(points[i].distance_to(points[i + 1]) for i in range(len(points) - 1))


def simplify_collinear(points: Sequence[Point]) -> list[Point]:
    out: list[Point] = []
    for p in points:
        if out and p.distance_to(out[-1]) < EPS:
            continue
        out.append(p)
        while len(out) >= 3:
            a, b, c = out[-3], out[-2], out[-1]
            if abs(orientation(a, b, c)) < EPS or \
               (abs(a.x - b.x) < EPS and abs(b.x - c.x) < EPS) or \
               (abs(a.y - b.y) < EPS and abs(b.y - c.y) < EPS):
                out.pop(-2)
            else:
                break
    return out


def is_orthogonal(points: Sequence[Point]) -> bool:
    return all(abs(points[i].x - points[i + 1].x) < EPS
               or abs(points[i].y - points[i + 1].y) < EPS
               for i in range(len(points) - 1))


def path_rect_hits(points: Sequence[Point], rect: Rect) -> bool:
    return any(segment_rect_intersects(points[i], points[i + 1], rect)
               for i in range(len(points) - 1))


def bbox_of_points(points: Iterable[Point]) -> Rect:
    pts = list(points)
    if not pts:
        return Rect(0, 0, 0, 0)
    return Rect(min(p.x for p in pts), min(p.y for p in pts),
                max(p.x for p in pts), max(p.y for p in pts))
