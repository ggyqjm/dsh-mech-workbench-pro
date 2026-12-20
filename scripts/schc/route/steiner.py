#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 多端子 Steiner 树。

对每个 net 的端子做 Prim 式增长：每次选择「到当前树 A* 距离最短」的端子，
把该最短路径并入树。树共享主干，因此结果是一棵正交 Steiner 树；共享点
（度数 ≥3）由 :mod:`cleanup` 识别为 junction。
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Sequence

from ..geometry import EPS, Point
from .astar import SearchResult, _manhattan_field, astar
from .bundle import BundleRegistry
from .conflicts import RouteStore, _edge_meta
from .config import RouteConfig
from .hanan import HananGrid
from .model import NetSpec


@dataclass(frozen=True)
class Terminal:
    """A net terminal: the real pin plus its escape point on the routing grid."""

    pin_point: Point
    route_point: Point
    stub: tuple[tuple[Point, Point], ...] | None = None


@dataclass
class NetRouteResult:
    """Raw routing result for one net (before cleanup)."""

    net: str
    segments: list[tuple[Point, Point]] = field(default_factory=list)
    failed_pins: list[Point] = field(default_factory=list)
    terminal_count: int = 0

    @property
    def ok(self) -> bool:
        return not self.failed_pins


def route_net(net: NetSpec, terminals: Sequence[Terminal], grid: HananGrid,
              store: RouteStore, config: RouteConfig,
              bundles: BundleRegistry) -> NetRouteResult:
    """Route one multi-terminal net as an orthogonal Steiner tree."""
    result = NetRouteResult(net=net.name, terminal_count=len(terminals))
    if len(terminals) <= 1:
        return result

    active: list[tuple[Terminal, int]] = []
    for terminal in terminals:
        node = grid.node_at(terminal.route_point)
        if node is None:
            result.failed_pins.append(terminal.pin_point)
        else:
            active.append((terminal, node))

    if len(active) <= 1:
        result.failed_pins.extend(term.pin_point for term, _ in active[:1])
        return result

    # Flat per-edge cache indexed by HananGrid edge id.  Replacing the old
    # (from, to) tuple dict removes millions of dict hashes and Point lookups
    # on busy pages while preserving the exact same cost values.
    unset = object()
    edge_costs: list[object] = [unset] * grid.edge_count
    node_x = grid.node_x
    node_y = grid.node_y
    net_name = net.name
    cross_cost = config.cross_cost
    allow_crossings = config.allow_crossings
    wire_clearance = config.wire_clearance
    pin_clearance = getattr(config, "pin_clearance", 0.0)
    length_cost = config.length_cost
    grid_step = config.grid
    bundle_discount = config.bundle_discount
    soft = getattr(grid, "soft_rects", None)
    soft_edges = getattr(grid, "soft_edges", None) if soft else None
    soft_penalty = float(getattr(grid, "soft_penalty", 12.0))
    has_bundle = bundles.bundle_of(net_name) is not None
    check_edge_xy = store.check_edge_xy
    check_edge_grid = store.check_edge_grid
    # Bucket/bbox metadata depends only on the grid edge and clearance, so it
    # is cached on the grid and shared across every net and rip-up attempt.
    meta_cache = getattr(grid, "_edge_conflict_meta", None)
    if meta_cache is not None and meta_cache[0] == wire_clearance:
        edge_metas = meta_cache[1]
    else:
        edge_metas = [None] * grid.edge_count
        if meta_cache is None:
            grid._edge_conflict_meta = (wire_clearance, edge_metas)

    def edge_cost(from_node: int, to_node: int, direction: int, length: float,
                  edge_id: int) -> float | None:
        cached = edge_costs[edge_id]
        if cached is not unset:
            return cached  # type: ignore[return-value]
        ax = node_x[from_node]
        ay = node_y[from_node]
        bx = node_x[to_node]
        by = node_y[to_node]
        meta = edge_metas[edge_id]
        if meta is None:
            meta = _edge_meta(ax, ay, bx, by, direction, wire_clearance)
            edge_metas[edge_id] = meta
        blocked, extra, _crossings = check_edge_grid(
            net_name, meta, ax, ay, bx, by, cross_cost, allow_crossings,
            wire_clearance, pin_clearance, allow_node_crossings=True)
        if blocked:
            edge_costs[edge_id] = None
            return None
        reward = 0.0
        if has_bundle:
            reward = bundles.reward(net_name, grid.point_of(from_node),
                                    grid.point_of(to_node), grid_step, store,
                                    bundle_discount)
        value = length_cost * length + extra - reward
        if soft:
            if soft_edges is not None:
                key = (from_node, to_node) if from_node <= to_node else (to_node, from_node)
                hit_soft = key in soft_edges
            else:
                from ..geometry import Point, segment_rect_intersects
                a = Point(ax, ay)
                b = Point(bx, by)
                hit_soft = any(segment_rect_intersects(a, b, rect)
                               for rect in soft)
            if hit_soft:
                value += soft_penalty * length
        edge_costs[edge_id] = value
        return value

    # Precompute which grid nodes lie on a foreign wire.  A* asks this on every
    # bend; marking nodes directly from the foreign segments is far cheaper
    # than re-querying the spatial hash bucket for each expansion.
    turn_blocked = bytearray(grid.node_count)
    xs, ys = grid.xs, grid.ys
    nx = grid.nx
    for segment in store.all_segments():
        if segment.net == net.name:
            continue
        if segment.horizontal:
            y = segment.y0
            j0 = bisect.bisect_left(ys, y - EPS)
            j1 = bisect.bisect_right(ys, y + EPS)
            i0 = bisect.bisect_left(xs, segment.x0 - EPS)
            i1 = bisect.bisect_right(xs, segment.x1 + EPS)
            if j0 < j1 and i0 < i1:
                ones = b"\x01" * (i1 - i0)
                for j in range(j0, j1):
                    base = j * nx
                    turn_blocked[base + i0:base + i1] = ones
        elif segment.vertical:
            x = segment.x0
            i0 = bisect.bisect_left(xs, x - EPS)
            i1 = bisect.bisect_right(xs, x + EPS)
            j0 = bisect.bisect_left(ys, segment.y0 - EPS)
            j1 = bisect.bisect_right(ys, segment.y1 + EPS)
            for j in range(j0, j1):
                base = j * nx
                for i in range(i0, i1):
                    turn_blocked[base + i] = 1

    def turn_allowed(node: int, prev_dir: int, new_dir: int) -> bool:
        if prev_dir == new_dir:
            return True
        return not turn_blocked[node]

    (first_terminal, first_node) = active[0]
    tree_nodes: set[int] = {first_node}
    connected_terminals: list[Terminal] = [first_terminal]
    remaining: list[tuple[Terminal, int]] = []
    for terminal, node in active[1:]:
        if node in tree_nodes:
            connected_terminals.append(terminal)
        else:
            remaining.append((terminal, node))

    while remaining:
        best: tuple[Terminal, int, SearchResult] | None = None
        # All terminals in this round search toward the same tree: compute
        # the exact Manhattan distance field once instead of per expansion.
        h_field = _manhattan_field(grid, tree_nodes)
        for terminal, node in remaining:
            found = astar(grid, node, tree_nodes, edge_cost,
                          bend_cost=config.bend_cost,
                          max_expansions=config.max_expansions,
                          turn_allowed=turn_allowed,
                          turn_blocked=turn_blocked,
                          heuristic_field=h_field,
                          cost_table=edge_costs, cost_unset=unset)
            if found is None:
                continue
            if best is None or found.cost < best[2].cost:
                best = (terminal, node, found)
        if best is None:
            # No remaining terminal can reach the tree.
            for terminal, _node in remaining:
                result.failed_pins.append(terminal.pin_point)
            break
        terminal, _node, path_result = best
        path = path_result.path
        for left, right in zip(path, path[1:]):
            result.segments.append((grid.point_of(left), grid.point_of(right)))
        tree_nodes.update(path)
        connected_terminals.append(terminal)
        remaining = [item for item in remaining if item[0] is not terminal]

    for terminal in connected_terminals:
        if terminal.stub is not None:
            result.segments.extend(terminal.stub)
    return result


__all__ = ["Terminal", "NetRouteResult", "route_net"]
