#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布局代价（wirelength / crossings / area）。

放置阶段的代价只用于**比较候选排布**，不是最终布线结果：
  * wirelength：每个网络引脚集合的最小生成树（Prim）长度之和（直线度量）；
  * crossings：每个网络取“相距最远的两引脚”作为代表线段，统计互不共引脚
    的两条代表线段的真交叉数（含相切），是布线前的保守估计；
  * area：所有页面面积之和（sheet_sizes）。

全部纯函数、确定性；不修改输入。
"""
from __future__ import annotations

from typing import Any, Mapping

from ..geometry import Point, segments_intersect
from .graph import DesignGraph, world_shape


def net_points(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
               net: str, mirror_axis: str = "x") -> list[Point]:
    points: list[Point] = []
    for ref, pin in graph.net_pins.get(net, []):
        pose = poses.get(ref)
        if pose is None:
            continue
        world = world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                            int(pose["rot"]), int(pose["mirror"]), mirror_axis)
        point = world.pins.get(pin)
        if point is not None:
            points.append(point)
    return points


def _mst_length(points: list[Point]) -> float:
    if len(points) < 2:
        return 0.0
    count = len(points)
    best = [float("inf")] * count
    used = [False] * count
    best[0] = 0.0
    total = 0.0
    for _ in range(count):
        pick = -1
        for index in range(count):
            if not used[index] and (pick < 0 or best[index] < best[pick]):
                pick = index
        used[pick] = True
        total += best[pick]
        for index in range(count):
            if not used[index]:
                dist = points[pick].distance_to(points[index])
                if dist < best[index]:
                    best[index] = dist
    return total


def wire_length(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
                mirror_axis: str = "x") -> float:
    total = 0.0
    for net in sorted(graph.net_pins):
        total += _mst_length(net_points(poses, graph, net, mirror_axis))
    return round(total, 6)


def _representative_segment(points: list[Point]) -> tuple[Point, Point] | None:
    if len(points) < 2:
        return None
    far_pair = (points[0], points[1])
    best = points[0].distance_to(points[1])
    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            dist = points[i].distance_to(points[j])
            if dist > best + 1e-12:
                best = dist
                far_pair = (points[i], points[j])
    if best < 1e-9:
        return None
    return far_pair


def crossings(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
              mirror_axis: str = "x") -> int:
    segments: dict[str, tuple[Point, Point]] = {}
    pins_of_net: dict[str, set[tuple[str, str]]] = {}
    for net in sorted(graph.net_pins):
        points = net_points(poses, graph, net, mirror_axis)
        seg = _representative_segment(points)
        if seg is not None:
            segments[net] = seg
            pins_of_net[net] = set(graph.net_pins.get(net, []))
    names = sorted(segments)
    count = 0
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if pins_of_net[a] & pins_of_net[b]:
                continue
            if segments_intersect(segments[a][0], segments[a][1],
                                  segments[b][0], segments[b][1]):
                count += 1
    return count


def area(sheet_sizes: Mapping[str, Mapping[str, Any]]) -> float:
    return round(sum(float(box["w"]) * float(box["h"])
                     for box in sheet_sizes.values()), 6)


def page_cost(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
              config: Mapping[str, Any]) -> dict[str, Any]:
    mirror_axis = str(config["mirror_axis"])
    return {"wirelength": wire_length(poses, graph, mirror_axis),
            "crossings": crossings(poses, graph, mirror_axis)}


def score(cost: Mapping[str, Any], config: Mapping[str, Any]) -> float:
    weights = config.get("cost_weights") or {}
    return (float(cost.get("wirelength", 0.0)) * float(weights.get("wirelength", 1.0))
            + float(cost.get("crossings", 0)) * float(weights.get("crossings", 0.0))
            + float(cost.get("area", 0.0)) * float(weights.get("area", 0.0)))


__all__ = ["net_points", "wire_length", "crossings", "area", "page_cost",
           "score"]