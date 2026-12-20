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


def _manhattan_field(grid: HananGrid, goal_set: set[int]) -> float:
    """Exact obstacle-free Manhattan distance to the nearest goal on the grid.

    Hanan coordinates form a Cartesian product graph.  A forward + backward
    dynamic-programming sweep over the grid computes the same value as
    ``min(abs(x-gx) + abs(y-gy) for g in goals)`` for every node in O(nx*ny).
    The border cells are peeled out of the inner loop to remove two branches
    per grid cell while keeping the exact same arithmetic order.
    """
    xs = grid.xs
    ys = grid.ys
    nx = grid.nx
    ny = grid.ny
    node_count = nx * ny
    inf = float("inf")
    field = [inf] * node_count
    for g in goal_set:
        field[g] = 0.0
    dx = [xs[i + 1] - xs[i] for i in range(nx - 1)]
    dy = [ys[j + 1] - ys[j] for j in range(ny - 1)]
    # Forward pass: propagate from left and above.
    for i in range(1, nx):
        cand = field[i - 1] + dx[i - 1]
        if cand < field[i]:
            field[i] = cand
    for j in range(1, ny):
        base = j * nx
        dyp = dy[j - 1]
        cand = field[base - nx] + dyp
        if cand < field[base]:
            field[base] = cand
        idx = base + 1
        end = base + nx
        i = 1
        while idx < end:
            v = field[idx]
            cand = field[idx - 1] + dx[i - 1]
            if cand < v:
                v = cand
            cand = field[idx - nx] + dyp
            if cand < v:
                v = cand
            field[idx] = v
            idx += 1
            i += 1
    # Backward pass: propagate from right and below.
    last = (ny - 1) * nx
    for i in range(nx - 2, -1, -1):
        idx = last + i
        cand = field[idx + 1] + dx[i]
        if cand < field[idx]:
            field[idx] = cand
    for j in range(ny - 2, -1, -1):
        base = j * nx
        dyp = dy[j]
        idx = base + nx - 1
        cand = field[idx + nx] + dyp
        if cand < field[idx]:
            field[idx] = cand
        i = nx - 2
        while i >= 0:
            idx = base + i
            v = field[idx]
            cand = field[idx + 1] + dx[i]
            if cand < v:
                v = cand
            cand = field[idx + nx] + dyp
            if cand < v:
                v = cand
            field[idx] = v
            i -= 1
    return field  # type: ignore[return-value]

def astar(grid: HananGrid, start: int, goals: Iterable[int],
          edge_cost: EdgeCost, bend_cost: float = 2.0,
          max_expansions: int = 250_000,
          turn_allowed: Callable[[int, int, int], bool] | None = None,
          heuristic_field: Sequence[float] | None = None,
          cost_table: list | None = None,
          cost_unset: object | None = None,
          turn_blocked: Sequence[int] | None = None
          ) -> SearchResult | None:
    """Find the cheapest orthogonal path from ``start`` to any node in ``goals``.

    Args:
        grid: Hanan visibility graph.
        start: start node id.
        goals: target node ids (multi-terminal Steiner tree nodes allowed).
        edge_cost: ``(from_node, to_node, direction, length, edge_id) -> cost|None``;
            ``None`` means the edge is blocked. The returned value should
            already include the base length cost.
        bend_cost: extra cost when the travel direction changes.
        max_expansions: safety cap.
        turn_allowed: optional ``(node, prev_dir, new_dir) -> bool`` predicate.
        heuristic_field: optional precomputed Manhattan distance field from
            :func:`_manhattan_field`; avoids recomputing it for repeated A*
            calls against the same target tree.
        cost_table: optional flat per-edge cache.  Entries equal to
            ``cost_unset`` are resolved through ``edge_cost`` and written back;
            hot A* expansions read the table directly instead of calling back
            into Python for every neighbour probe.

    Returns:
        SearchResult or None when no path exists / the cap is hit.
    """
    node_count = getattr(grid, "node_count", 0)
    goal_list = [int(g) for g in goals]
    if not goal_list:
        return None
    goal_set = set(goal_list)
    if start in goal_set:
        return SearchResult(path=[start], cost=0.0)
    if heuristic_field is not None:
        h = heuristic_field
    else:
        h = _manhattan_field(grid, goal_set)
    goal_flags = bytearray(node_count)
    for g in goal_set:
        if 0 <= g < node_count:
            goal_flags[g] = 1
    # Direction is encoded as state = (node << 2) + (direction+1):
    # 0=unmoved, 1=horizontal, 2=vertical.  Power-of-two packing replaces the
    # hot-loop //3 and *3 with shifts/masks while keeping the same state
    # ordering and search result.
    state_count = node_count << 2
    inf = float("inf")
    best_cost = [inf] * state_count
    prev = [-1] * state_count
    start_state = start << 2
    best_cost[start_state] = 0.0
    heap: list[tuple[float, float, int, int]] = [(h[start], 0.0, 0, start_state)]
    counter = 0
    expansions = 0
    neighbor_table = grid._neighbor_table
    heappush = heapq.heappush
    heappop = heapq.heappop
    epsilon = 1e-12
    allowed = turn_allowed
    blocked_turn = turn_blocked
    use_table = cost_table is not None

    while heap:
        _f, cost, _counter, state = heappop(heap)
        if cost > best_cost[state] + epsilon:
            continue
        node = state >> 2
        if goal_flags[node]:
            path: list[int] = []
            current = state
            while current >= 0:
                path.append(current >> 2)
                current = prev[current]
            path.reverse()
            return SearchResult(path=path, cost=cost)
        direction = (state & 3) - 1
        expansions += 1
        if expansions > max_expansions:
            return None
        for neighbor, edge_dir, length, edge_id in neighbor_table[node]:
            if use_table:
                extra = cost_table[edge_id]  # type: ignore[index]
                if extra is cost_unset:
                    extra = edge_cost(node, neighbor, edge_dir, length, edge_id)
                    cost_table[edge_id] = extra  # type: ignore[index]
            else:
                extra = edge_cost(node, neighbor, edge_dir, length, edge_id)
            if extra is None:
                continue
            step = extra
            if direction != -1 and edge_dir != direction:
                if blocked_turn is not None:
                    if blocked_turn[node]:
                        continue
                elif allowed is not None and not allowed(node, direction, edge_dir):
                    continue
                step += bend_cost
            new_cost = cost + step
            new_state = (neighbor << 2) + edge_dir + 1
            if new_cost >= best_cost[new_state] - epsilon:
                continue
            best_cost[new_state] = new_cost
            prev[new_state] = state
            counter += 1
            heappush(heap, (new_cost + h[neighbor], new_cost, counter, new_state))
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
