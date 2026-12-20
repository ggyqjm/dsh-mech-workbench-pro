#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — Hanan 网格 / 可见性图。

候选坐标集合 = 全部引脚坐标 ∪ 逃离点坐标 ∪ 器件本体外扩矩形的边界坐标
∪ 图纸边界 ∪ 均匀栅格。这正是正交布线理论中的 **Hanan 网格**：条带内任意
拐点都可以平移到这些关键坐标而不劣化目标，因此在其上求最短路径是完备的。

图中只连接同一行/列上相邻的候选点（两点之间若没有器件本体阻挡即为一条
「可见」边），所以本结构同时是 Hanan 网格与正交可见性图。
"""
from __future__ import annotations

import bisect
from typing import Iterable, Sequence

from ..geometry import EPS, Point, Rect, segment_rect_intersects


def _round(v: float) -> float:
    return round(float(v), 6)


def _unique(values: Iterable[float]) -> list[float]:
    seen: set[float] = set()
    out: list[float] = []
    for value in values:
        key = _round(value)
        if key not in seen:
            seen.add(key)
            out.append(key)
    out.sort()
    return out


def _point_strictly_inside(point: Point, rect: Rect) -> bool:
    return (rect.x0 + EPS < point.x < rect.x1 - EPS
            and rect.y0 + EPS < point.y < rect.y1 - EPS)


def _segment_hits_interior(a: Point, b: Point, rect: Rect) -> bool:
    inner = Rect(rect.x0 + EPS, rect.y0 + EPS, rect.x1 - EPS, rect.y1 - EPS)
    if inner.width <= 0.0 or inner.height <= 0.0:
        return False
    return segment_rect_intersects(a, b, inner)


class HananGrid:
    """Sparse orthogonal visibility graph over a Hanan candidate grid."""

    def __init__(self, xs: Sequence[float], ys: Sequence[float],
                 obstacles: Sequence[Rect] = ()) -> None:
        self.xs = _unique(xs)
        self.ys = _unique(ys)
        if len(self.xs) < 2 or len(self.ys) < 2:
            raise ValueError("HananGrid needs at least 2 distinct x and y coordinates")
        self.nx = len(self.xs)
        self.ny = len(self.ys)
        self.obstacles = [Rect(r.x0, r.y0, r.x1, r.y1) for r in obstacles]
        self._node_ids: dict[tuple[float, float], int] = {}
        for j, y in enumerate(self.ys):
            for i, x in enumerate(self.xs):
                self._node_ids[(x, y)] = j * self.nx + i
        self._build_passability()
        self._build_edges()
        # Precompute immutable per-node query data once; A* runs hundreds of
        # searches over the same grid and previously rebuilt Points and
        # neighbour lists on every expansion.
        self._points = [Point(self.xs[i], self.ys[j])
                        for j in range(self.ny) for i in range(self.nx)]
        self.node_x = [p.x for p in self._points]
        self.node_y = [p.y for p in self._points]
        # Assign each undirected grid edge a compact id so A* callers can cache
        # per-net edge costs in a flat list instead of hashing node pairs on
        # every expansion.
        h_eid: list[list[int]] = [[-1] * self.ny for _ in range(self.nx - 1)]
        v_eid: list[list[int]] = [[-1] * (self.ny - 1) for _ in range(self.nx)]
        edge_id = 0
        for i in range(self.nx - 1):
            for j in range(self.ny):
                if self.h_open[i][j]:
                    h_eid[i][j] = edge_id
                    edge_id += 1
        for i in range(self.nx):
            for j in range(self.ny - 1):
                if self.v_open[i][j]:
                    v_eid[i][j] = edge_id
                    edge_id += 1
        self.edge_count = edge_id
        self._neighbor_table: list[list[tuple[int, int, float, int]]] = []
        for node in range(self.node_count):
            i = node % self.nx
            j = node // self.nx
            out: list[tuple[int, int, float, int]] = []
            if i > 0 and self.h_open[i - 1][j]:
                out.append((node - 1, 0, self.xs[i] - self.xs[i - 1],
                            h_eid[i - 1][j]))
            if i < self.nx - 1 and self.h_open[i][j]:
                out.append((node + 1, 0, self.xs[i + 1] - self.xs[i],
                            h_eid[i][j]))
            if j > 0 and self.v_open[i][j - 1]:
                out.append((node - self.nx, 1, self.ys[j] - self.ys[j - 1],
                            v_eid[i][j - 1]))
            if j < self.ny - 1 and self.v_open[i][j]:
                out.append((node + self.nx, 1, self.ys[j + 1] - self.ys[j],
                            v_eid[i][j]))
            self._neighbor_table.append(out)

    # -- construction -----------------------------------------------------
    def _build_passability(self) -> None:
        blocked = bytearray(self.nx * self.ny)
        xs, ys, nx = self.xs, self.ys, self.nx
        for rect in self.obstacles:
            # Same strict-interior predicate as _point_strictly_inside, but
            # mark the affected index window instead of scanning every node
            # against every obstacle.
            x0, x1 = rect.x0 + EPS, rect.x1 - EPS
            y0, y1 = rect.y0 + EPS, rect.y1 - EPS
            if x1 <= x0 or y1 <= y0:
                continue
            i0 = bisect.bisect_right(xs, x0)
            i1 = bisect.bisect_left(xs, x1)
            j0 = bisect.bisect_right(ys, y0)
            j1 = bisect.bisect_left(ys, y1)
            for j in range(j0, j1):
                base = j * nx
                for i in range(i0, i1):
                    blocked[base + i] = 1
        self._blocked = blocked

    def _build_edges(self) -> None:
        nx, ny = self.nx, self.ny
        # Pre-shrink obstacles once (previously every edge rebuilt the inner
        # Rect in _segment_hits_interior).  A tiny conservative slack keeps
        # the per-row/per-column active sets a pure prefilter: exact tests
        # still go through segment_rect_intersects on every possible hit.
        slack = 1e-6
        inners: list[tuple[float, float, float, float, Rect]] = []
        for rect in self.obstacles:
            inner = Rect(rect.x0 + EPS, rect.y0 + EPS,
                         rect.x1 - EPS, rect.y1 - EPS)
            if inner.width > 0.0 and inner.height > 0.0:
                inners.append((inner.y0, inner.y1, inner.x0, inner.x1, inner))
        self.h_open: list[list[bool]] = [[False] * ny for _ in range(nx - 1)]
        for j, y in enumerate(self.ys):
            active = [item[4] for item in inners
                      if item[0] - slack <= y <= item[1] + slack]
            row_base = j * nx
            for i in range(nx - 1):
                if self._blocked[row_base + i] or self._blocked[row_base + i + 1]:
                    continue
                if not active:
                    self.h_open[i][j] = True
                    continue
                xa, xb = self.xs[i], self.xs[i + 1]
                hit = False
                for inner in active:
                    if xb < inner.x0 - slack or xa > inner.x1 + slack:
                        continue
                    if segment_rect_intersects(Point(xa, y), Point(xb, y), inner):
                        hit = True
                        break
                if not hit:
                    self.h_open[i][j] = True
        self.v_open: list[list[bool]] = [[False] * (ny - 1) for _ in range(nx)]
        for i, x in enumerate(self.xs):
            active = [item[4] for item in inners
                      if item[2] - slack <= x <= item[3] + slack]
            for j in range(ny - 1):
                if self._blocked[j * nx + i] or self._blocked[(j + 1) * nx + i]:
                    continue
                if not active:
                    self.v_open[i][j] = True
                    continue
                ya, yb = self.ys[j], self.ys[j + 1]
                hit = False
                for inner in active:
                    if yb < inner.y0 - slack or ya > inner.y1 + slack:
                        continue
                    if segment_rect_intersects(Point(x, ya), Point(x, yb), inner):
                        hit = True
                        break
                if not hit:
                    self.v_open[i][j] = True

    # -- queries ------------------------------------------------------------
    def point_of(self, node: int) -> Point:
        return self._points[node]

    def node_at(self, point: Point) -> int | None:
        key = (_round(point.x), _round(point.y))
        node = self._node_ids.get(key)
        if node is not None:
            return node
        # Tolerant lookup for coordinates produced by float arithmetic.
        i = self._nearest_index(self.xs, point.x)
        j = self._nearest_index(self.ys, point.y)
        if i is None or j is None:
            return None
        if abs(self.xs[i] - point.x) <= 1e-6 and abs(self.ys[j] - point.y) <= 1e-6:
            return j * self.nx + i
        return None

    @staticmethod
    def _nearest_index(values: Sequence[float], target: float) -> int | None:
        import bisect

        if not values:
            return None
        pos = bisect.bisect_left(values, target)
        candidates = [k for k in (pos - 1, pos) if 0 <= k < len(values)]
        if not candidates:
            return None
        return min(candidates, key=lambda k: abs(values[k] - target))

    def is_blocked(self, node: int) -> bool:
        return bool(self._blocked[node])

    def neighbors(self, node: int) -> list[tuple[int, int, float, int]]:
        """Return (neighbour_node, direction, length, edge_id); direction 0=H, 1=V."""
        return self._neighbor_table[node]

    def path_points(self, path: Sequence[int]) -> list[Point]:
        return [self.point_of(node) for node in path]

    @property
    def node_count(self) -> int:
        return self.nx * self.ny


__all__ = ["HananGrid"]
