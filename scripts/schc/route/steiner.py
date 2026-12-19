#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 多端子 Steiner 树。

对每个 net 的端子做 Prim 式增长：每次选择「到当前树 A* 距离最短」的端子，
把该最短路径并入树。树共享主干，因此结果是一棵正交 Steiner 树；共享点
（度数 ≥3）由 :mod:`cleanup` 识别为 junction。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from ..geometry import Point
from .astar import SearchResult, astar
from .bundle import BundleRegistry
from .conflicts import RouteStore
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

    edge_cache: dict[tuple[int, int], float | None] = {}

    def edge_cost(from_node: int, to_node: int, direction: int, length: float) -> float | None:
        key = (from_node, to_node) if from_node <= to_node else (to_node, from_node)
        if key in edge_cache:
            return edge_cache[key]
        a = grid.point_of(from_node)
        b = grid.point_of(to_node)
        blocked, extra, _crossings = store.check_edge(
            net.name, a, b, config.cross_cost, config.allow_crossings,
            config.wire_clearance, getattr(config, "pin_clearance", 0.0),
            allow_node_crossings=True)
        if blocked:
            edge_cache[key] = None
            return None
        reward = bundles.reward(net.name, a, b, config.grid, store,
                                config.bundle_discount)
        value = config.length_cost * length + extra - reward
        soft = getattr(grid, "soft_rects", None)
        if soft:
            soft_edges = getattr(grid, "soft_edges", None)
            if soft_edges is not None:
                hit_soft = key in soft_edges
            else:
                from ..geometry import segment_rect_intersects
                hit_soft = any(segment_rect_intersects(a, b, rect)
                               for rect in soft)
            if hit_soft:
                value += float(getattr(grid, "soft_penalty", 12.0)) * length
        edge_cache[key] = value
        return value

    def turn_allowed(node: int, prev_dir: int, new_dir: int) -> bool:
        if prev_dir == new_dir:
            return True
        return not store.point_on_foreign_segment(net.name, grid.point_of(node))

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
        for terminal, node in remaining:
            found = astar(grid, node, tree_nodes, edge_cost,
                          bend_cost=config.bend_cost,
                          max_expansions=config.max_expansions,
                          turn_allowed=turn_allowed)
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
