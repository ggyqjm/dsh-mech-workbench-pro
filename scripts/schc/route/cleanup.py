#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布线清理、junction 计算与连通图导出。

清理管线：

1. **去重/合并共线重叠**（Steiner 树可能多次经过同一主干）；
2. **在所有端点、引脚点与交叉点打断**，得到严格端点相接的图；
3. **裁掉死端**：任何不属于引脚的叶子分支全部剪除（无悬空）；
4. **丢弃不含引脚的连通分量**（失败布线的残段）；
5. **链式追踪**成折线（branch 点处断开），并去掉共线中点；
6. 图节点度数 ≥ 3 的位置即 **junction**。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..geometry import EPS, Point, Rect, on_segment, simplify_collinear
from .conflicts import classify_orthogonal


def _key(point: Point, digits: int = 6) -> tuple[float, float]:
    return (round(point.x, digits), round(point.y, digits))


def merge_collinear(segments: Sequence[tuple[Point, Point]]) -> list[tuple[Point, Point]]:
    """Merge overlapping/touching collinear segments (same line only)."""
    horizontal: dict[float, list[tuple[float, float]]] = {}
    vertical: dict[float, list[tuple[float, float]]] = {}
    for a, b in segments:
        if abs(a.x - b.x) < EPS and abs(a.y - b.y) < EPS:
            continue
        if abs(a.y - b.y) < EPS:
            horizontal.setdefault(round(a.y, 6), []).append(
                (min(a.x, b.x), max(a.x, b.x)))
        elif abs(a.x - b.x) < EPS:
            vertical.setdefault(round(a.x, 6), []).append(
                (min(a.y, b.y), max(a.y, b.y)))
        else:
            raise ValueError("non-orthogonal segment: %r -> %r" % (a, b))
    out: list[tuple[Point, Point]] = []
    for y, intervals in horizontal.items():
        intervals.sort()
        current: list[float] | None = None
        for lo, hi in intervals:
            if current is None:
                current = [lo, hi]
            elif lo <= current[1] + EPS:
                current[1] = max(current[1], hi)
            else:
                out.append((Point(current[0], y), Point(current[1], y)))
                current = [lo, hi]
        if current is not None:
            out.append((Point(current[0], y), Point(current[1], y)))
    for x, intervals in vertical.items():
        intervals.sort()
        current = None
        for lo, hi in intervals:
            if current is None:
                current = [lo, hi]
            elif lo <= current[1] + EPS:
                current[1] = max(current[1], hi)
            else:
                out.append((Point(x, current[0]), Point(x, current[1])))
                current = [lo, hi]
        if current is not None:
            out.append((Point(x, current[0]), Point(x, current[1])))
    return out


def _collect_split_points(segments: Sequence[tuple[Point, Point]],
                          extra_points: Sequence[Point]) -> dict[int, list[Point]]:
    points_by_segment: dict[int, list[Point]] = {i: [] for i in range(len(segments))}
    all_points = list(extra_points)
    for a, b in segments:
        all_points.extend([a, b])
    # Endpoints / explicit points lying on each segment.
    for index, (a, b) in enumerate(segments):
        for point in all_points:
            if on_segment(a, b, point):
                points_by_segment[index].append(point)
    # Interior perpendicular crossings.
    for i in range(len(segments)):
        a, b = segments[i]
        ah = abs(a.y - b.y) < EPS
        for j in range(i + 1, len(segments)):
            c, d = segments[j]
            ch = abs(c.y - d.y) < EPS
            if ah == ch:
                continue
            if ah:
                x, y = c.x, a.y
                if (min(a.x, b.x) - EPS <= x <= max(a.x, b.x) + EPS
                        and min(c.y, d.y) - EPS <= y <= max(c.y, d.y) + EPS):
                    crossing = Point(x, y)
                    points_by_segment[i].append(crossing)
                    points_by_segment[j].append(crossing)
            else:
                x, y = a.x, c.y
                if (min(a.y, b.y) - EPS <= y <= max(a.y, b.y) + EPS
                        and min(c.x, d.x) - EPS <= x <= max(c.x, d.x) + EPS):
                    crossing = Point(x, y)
                    points_by_segment[i].append(crossing)
                    points_by_segment[j].append(crossing)
    return points_by_segment


def split_segments(segments: Sequence[tuple[Point, Point]],
                   extra_points: Sequence[Point] = ()) -> list[tuple[Point, Point]]:
    """Split every segment at all endpoints / crossings lying on it."""
    points_by_segment = _collect_split_points(segments, extra_points)
    out: list[tuple[Point, Point]] = []
    for index, (a, b) in enumerate(segments):
        horizontal = abs(a.y - b.y) < EPS
        params: list[float] = []
        for point in points_by_segment[index]:
            params.append(point.x if horizontal else point.y)
        params.extend([a.x if horizontal else a.y, b.x if horizontal else b.y])
        params = sorted({round(value, 6) for value in params})
        for left, right in zip(params, params[1:]):
            if right - left < EPS:
                continue
            if horizontal:
                out.append((Point(left, a.y), Point(right, a.y)))
            else:
                out.append((Point(a.x, left), Point(a.x, right)))
    return out


def build_graph(segments: Sequence[tuple[Point, Point]]
                ) -> tuple[dict[tuple[float, float], set[tuple[float, float]]],
                           dict[tuple[float, float], Point]]:
    adjacency: dict[tuple[float, float], set[tuple[float, float]]] = {}
    points: dict[tuple[float, float], Point] = {}
    for a, b in segments:
        ka, kb = _key(a), _key(b)
        if ka == kb:
            continue
        points.setdefault(ka, Point(ka[0], ka[1]))
        points.setdefault(kb, Point(kb[0], kb[1]))
        adjacency.setdefault(ka, set()).add(kb)
        adjacency.setdefault(kb, set()).add(ka)
    return adjacency, points


def prune_graph(adjacency: dict[tuple[float, float], set[tuple[float, float]]],
                points: dict[tuple[float, float], Point],
                terminal_keys: set[tuple[float, float]]
                ) -> tuple[dict[tuple[float, float], set[tuple[float, float]]],
                           dict[tuple[float, float], Point]]:
    """Remove dangling leaves that are not terminals, then terminal-free components."""
    adjacency = {node: set(neighbors) for node, neighbors in adjacency.items()}
    queue = [node for node, neighbors in adjacency.items() if len(neighbors) <= 1]
    while queue:
        node = queue.pop()
        if node not in adjacency:
            continue
        if len(adjacency[node]) == 1 and node not in terminal_keys:
            neighbor = next(iter(adjacency[node]))
            adjacency[neighbor].discard(node)
            del adjacency[node]
            queue.append(neighbor)
    # Isolated terminal nodes stay only if they have no edges; they are harmless.
    for node in list(adjacency):
        if not adjacency[node] and node not in terminal_keys:
            del adjacency[node]
    # Keep only components containing at least one terminal.
    visited: set[tuple[float, float]] = set()
    for start in list(adjacency):
        if start in visited:
            continue
        component: list[tuple[float, float]] = []
        stack = [start]
        visited.add(start)
        while stack:
            node = stack.pop()
            component.append(node)
            for neighbor in adjacency.get(node, ()):  # type: ignore[arg-type]
                if neighbor not in visited:
                    visited.add(neighbor)
                    stack.append(neighbor)
        if not any(node in terminal_keys for node in component):
            for node in component:
                adjacency.pop(node, None)
    points = {node: points[node] for node in adjacency if node in points}
    return adjacency, points


def trace_polylines(adjacency: dict[tuple[float, float], set[tuple[float, float]]],
                    points: dict[tuple[float, float], Point]) -> list[list[Point]]:
    """Trace maximal polylines between branch/leaf nodes."""
    visited_edges: set[frozenset[tuple[float, float]]] = set()
    polylines: list[list[Point]] = []

    def walk(start: tuple[float, float], first: tuple[float, float]) -> list[Point]:
        path = [start, first]
        visited_edges.add(frozenset((start, first)))
        previous, current = start, first
        while len(adjacency.get(current, ())) == 2:  # type: ignore[arg-type]
            neighbors = [n for n in adjacency[current] if n != previous]
            if not neighbors:
                break
            nxt = neighbors[0]
            edge = frozenset((current, nxt))
            if edge in visited_edges:
                break
            visited_edges.add(edge)
            path.append(nxt)
            previous, current = current, nxt
        return path

    starts = [node for node, neighbors in adjacency.items() if len(neighbors) != 2]
    starts.sort()
    for start in starts:
        for neighbor in sorted(adjacency[start]):
            if frozenset((start, neighbor)) in visited_edges:
                continue
            polylines.append(walk(start, neighbor))
    # Remaining components are cycles (all degree 2).
    for start in sorted(adjacency):
        for neighbor in sorted(adjacency[start]):
            if frozenset((start, neighbor)) in visited_edges:
                continue
            polylines.append(walk(start, neighbor))
    result: list[list[Point]] = []
    for path in polylines:
        if len(path) < 2:
            continue
        simplified = simplify_collinear([points[key] for key in path if key in points])
        if len(simplified) >= 2:
            result.append(simplified)
    return result


@dataclass
class CleanResult:
    """Cleanup result for one net."""

    wires: list[list[Point]]
    junctions: list[Point]
    segment_count: int


def cleanup_net(segments: Sequence[tuple[Point, Point]],
                terminal_points: Sequence[Point]) -> CleanResult:
    """Clean one net's raw Steiner segments into polylines + junction points."""
    merged = merge_collinear(segments)
    split = split_segments(merged, terminal_points)
    adjacency, points = build_graph(split)
    terminal_keys = {_key(p) for p in terminal_points}
    adjacency, points = prune_graph(adjacency, points, terminal_keys)
    wires = trace_polylines(adjacency, points)
    junctions = [points[node] for node, neighbors in adjacency.items()
                 if len(neighbors) >= 3]
    junctions.sort(key=lambda p: (p.y, p.x))
    return CleanResult(wires=wires, junctions=junctions, segment_count=len(split))


def segments_from_wires(wires: Sequence[Sequence[Point]]) -> list[tuple[Point, Point]]:
    """Flatten polylines into segments."""
    out: list[tuple[Point, Point]] = []
    for wire in wires:
        for a, b in zip(wire, wire[1:]):
            if abs(a.x - b.x) > EPS or abs(a.y - b.y) > EPS:
                out.append((a, b))
    return out


def junctions_from_wires(wires: Sequence[Sequence[Point]]) -> list[Point]:
    """Independently recompute junction points from output polylines."""
    segments = segments_from_wires(wires)
    merged = merge_collinear(segments)
    split = split_segments(merged)
    adjacency, points = build_graph(split)
    result = [points[node] for node, neighbors in adjacency.items()
              if len(neighbors) >= 3]
    result.sort(key=lambda p: (p.y, p.x))
    return result


__all__ = [
    "CleanResult", "cleanup_net", "merge_collinear", "split_segments",
    "build_graph", "prune_graph", "trace_polylines", "segments_from_wires",
    "junctions_from_wires",
]
