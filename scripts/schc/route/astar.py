#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 方向感知 A* 搜索。

状态是 ``(节点, 进入方向)``，代价 = 长度 + 折弯代价 + 动态冲突代价。
启发式用曼哈顿距离（在单位长度代价为 1 时是可采纳的），因此结果是最短
正交路径；折弯代价使结果趋向「少拐弯」的卷面风格。
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

from ..geometry import Point
from .hanan import HananGrid

EdgeCost = Callable[[int, int, int, float], "float | None"]


@dataclass
class SearchResult:
    """A* result: node path and its total cost."""

    path: list[int]
    cost: float

    def points(self, grid: HananGrid) -> list[Point]:
        return grid.path_points(self.path)


def astar(grid: HananGrid, start: int, goals: Iterable[int],
          edge_cost: EdgeCost, bend_cost: float = 2.0,
          max_expansions: int = 250_000,
          turn_allowed: Callable[[int, int, int], bool] | None = None
          ) -> SearchResult | None:
    """Find the cheapest orthogonal path from ``start`` to any node in ``goals``.

    Args:
        grid: Hanan visibility graph.
        start: start node id.
        goals: target node ids (multi-terminal Steiner tree nodes allowed).
        edge_cost: ``(from_node, to_node, direction, length) -> cost|None``;
            ``None`` means the edge is blocked. The returned value should
            already include the base length cost.
        bend_cost: extra cost when the travel direction changes.
        max_expansions: safety cap.

    Returns:
        SearchResult or None when no path exists / the cap is hit.
    """
    goal_set = {int(g) for g in goals}
    if not goal_set:
        return None
    if start in goal_set:
        return SearchResult(path=[start], cost=0.0)
    nx = getattr(grid, "node_x", None)
    ny = getattr(grid, "node_y", None)
    if nx is not None and ny is not None:
        gx = [nx[g] for g in goal_set]
        gy = [ny[g] for g in goal_set]
    else:
        goal_points = [grid.point_of(g) for g in goal_set]
        gx = [p.x for p in goal_points]
        gy = [p.y for p in goal_points]
    goal_count = len(gx)
    h_cache = [-1.0] * (getattr(grid, "node_count", 0) or 0)

    def heuristic(node: int) -> float:
        if 0 <= node < len(h_cache):
            cached = h_cache[node]
            if cached >= 0.0:
                return cached
        if nx is not None and ny is not None:
            x = nx[node]
            y = ny[node]
        else:
            point = grid.point_of(node)
            x = point.x
            y = point.y
        best = float("inf")
        for index in range(goal_count):
            distance = abs(x - gx[index]) + abs(y - gy[index])
            if distance < best:
                best = distance
        if 0 <= node < len(h_cache):
            h_cache[node] = best
        return best

    # state = node * 3 + (direction + 1), direction -1 means "not moved yet".
    start_state = start * 3
    heap: list[tuple[float, float, int, int, int]] = []
    counter = 0
    heapq.heappush(heap, (heuristic(start), 0.0, counter, start, -1))
    best_cost: dict[int, float] = {start_state: 0.0}
    prev: dict[int, int | None] = {start_state: None}
    expansions = 0

    while heap:
        _f, cost, _counter, node, direction = heapq.heappop(heap)
        state = node * 3 + direction + 1
        if cost > best_cost.get(state, float("inf")) + 1e-12:
            continue
        if node in goal_set:
            path: list[int] = []
            current: int | None = state
            while current is not None:
                path.append(current // 3)
                current = prev[current]
            path.reverse()
            return SearchResult(path=path, cost=cost)
        expansions += 1
        if expansions > max_expansions:
            return None
        for neighbor, edge_dir, length in grid.neighbors(node):
            extra = edge_cost(node, neighbor, edge_dir, length)
            if extra is None:
                continue
            step = extra
            if direction != -1 and edge_dir != direction:
                if turn_allowed is not None and not turn_allowed(node, direction, edge_dir):
                    continue
                step += bend_cost
            new_cost = cost + step
            new_state = neighbor * 3 + edge_dir + 1
            if new_cost >= best_cost.get(new_state, float("inf")) - 1e-12:
                continue
            best_cost[new_state] = new_cost
            prev[new_state] = state
            counter += 1
            heapq.heappush(heap, (new_cost + heuristic(neighbor), new_cost,
                                  counter, neighbor, edge_dir))
    return None

def path_cost(grid: HananGrid, path: Sequence[int], bend_cost: float = 2.0) -> float:
    """Length + bend cost of a node path (dynamic penalties excluded)."""
    total = 0.0
    direction = -1
    for index in range(len(path) - 1):
        a = grid.point_of(path[index])
        b = grid.point_of(path[index + 1])
        if abs(a.x - b.x) < 1e-9 and abs(a.y - b.y) < 1e-9:
            continue
        edge_dir = 0 if abs(a.y - b.y) < 1e-9 else 1
        total += abs(a.x - b.x) + abs(a.y - b.y)
        if direction != -1 and direction != edge_dir:
            total += bend_cost
        direction = edge_dir
    return total


__all__ = ["SearchResult", "astar", "path_cost", "EdgeCost"]
