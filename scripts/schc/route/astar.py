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
          max_expansions: int = 250_000) -> SearchResult | None:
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
    goal_points = [grid.point_of(g) for g in goal_set]
    gx = [p.x for p in goal_points]
    gy = [p.y for p in goal_points]

    def heuristic(node: int) -> float:
        point = grid.point_of(node)
        best = float("inf")
        for x, y in zip(gx, gy):
            distance = abs(point.x - x) + abs(point.y - y)
            if distance < best:
                best = distance
        return best

    # state = (node, direction), direction -1 means "not moved yet".
    start_state = (start, -1)
    heap: list[tuple[float, float, int, int, int]] = []
    counter = 0
    heapq.heappush(heap, (heuristic(start), 0.0, counter, start, -1))
    best_cost: dict[tuple[int, int], float] = {start_state: 0.0}
    prev: dict[tuple[int, int], tuple[int, int] | None] = {start_state: None}
    expansions = 0

    while heap:
        _f, cost, _counter, node, direction = heapq.heappop(heap)
        state = (node, direction)
        if cost > best_cost.get(state, float("inf")) + 1e-12:
            continue
        if node in goal_set:
            path: list[int] = []
            current: tuple[int, int] | None = state
            while current is not None:
                path.append(current[0])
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
                step += bend_cost
            new_cost = cost + step
            new_state = (neighbor, edge_dir)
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
