#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 合法化（网格对齐 / 去重叠 / 边界收敛）。

契约要求：布局必须无重叠、无越界，且坐标可复现。合法化分三步：
  1. `snap_blocks`：以**块**为单位把块 bbox 左下角对齐到网格（保住块内相对关系）；
  2. `resolve_overlaps`：安全网。跨块重叠整块平移，块内重叠只挪单件；
  3. `check_layout`：返回重叠对与越界件，供上层诊断/严格模式使用。

重叠判定用 bbox 的严格相交（相切算接触不算重叠），与 geometry.rects_overlap
同一口径；所有遍历按 ref 排序，结果确定。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from ..geometry import Rect
from .graph import DesignGraph, world_shape

EPS = 1e-9


@dataclass
class CheckResult:
    overlaps: list[tuple[str, str]] = field(default_factory=list)
    out_of_bounds: list[str] = field(default_factory=list)


def world_box(graph: DesignGraph, ref: str, pose: Mapping[str, Any],
              mirror_axis: str = "x") -> Rect:
    return world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                       int(pose["rot"]), int(pose["mirror"]), mirror_axis).bbox


def content_bbox(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
                 mirror_axis: str = "x") -> Rect:
    boxes = [world_box(graph, ref, pose, mirror_axis)
             for ref, pose in sorted(poses.items())]
    if not boxes:
        return Rect(0.0, 0.0, 0.0, 0.0)
    return Rect(min(b.x0 for b in boxes), min(b.y0 for b in boxes),
                max(b.x1 for b in boxes), max(b.y1 for b in boxes))


def _shift(poses: dict[str, dict[str, Any]], refs: Iterable[str],
           dx: float, dy: float) -> None:
    for ref in refs:
        pose = poses[ref]
        poses[ref] = {"x": round(float(pose["x"]) + dx, 6),
                      "y": round(float(pose["y"]) + dy, 6),
                      "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}


def _snap_value(value: float, grid: float) -> float:
    if grid <= 0:
        return value
    return round(round(value / grid) * grid, 6)


def snap_blocks(poses: dict[str, dict[str, Any]], graph: DesignGraph,
                config: Mapping[str, Any],
                block_of: Mapping[str, str] | None = None) -> None:
    """块级对齐：把每块 bbox 左下角放到网格上；无块信息时逐件对齐。"""
    grid = float(config["grid"])
    if grid <= 0:
        return
    mirror_axis = str(config["mirror_axis"])
    groups: dict[str, list[str]] = {}
    if block_of:
        for ref in sorted(poses):
            groups.setdefault(str(block_of.get(ref, ref)), []).append(ref)
    else:
        for ref in sorted(poses):
            groups[ref] = [ref]
    for key in sorted(groups):
        refs = groups[key]
        box = content_bbox({ref: poses[ref] for ref in refs}, graph, mirror_axis)
        dx = _snap_value(box.x0, grid) - box.x0
        dy = _snap_value(box.y0, grid) - box.y0
        if abs(dx) > EPS or abs(dy) > EPS:
            _shift(poses, refs, dx, dy)


def _separation(a: Rect, b: Rect) -> tuple[float, float]:
    """沿 x/y 的有符号间距：>=0 表示分离，<0 表示穿透深度。"""
    sx = max(a.x0 - b.x1, b.x0 - a.x1)
    sy = max(a.y0 - b.y1, b.y0 - a.y1)
    return sx, sy


def _grid_amount(penetration: float, step: float) -> float:
    """把需要推开的距离向上取整到步长倍数，保证整块推移后仍在网格上。"""
    if step <= 0:
        return penetration + 1e-6
    import math
    amount = math.ceil((penetration - 1e-9) / step) * step
    if amount < penetration:
        amount += step
    return round(amount, 6)


def resolve_overlaps(poses: dict[str, dict[str, Any]], graph: DesignGraph,
                     config: Mapping[str, Any],
                     block_of: Mapping[str, str] | None = None) -> list[tuple[str, str]]:
    """反复分离重叠件；返回仍存在的重叠对（正常应为空）。"""
    mirror_axis = str(config["mirror_axis"])
    grid = float(config["grid"])
    step = grid if grid > 0 else float(config["gap"])
    max_rounds = int(config.get("max_legalize_rounds", 200))
    block_of = dict(block_of or {})
    block_refs: dict[str, list[str]] = {}
    for ref in sorted(poses):
        block_refs.setdefault(str(block_of.get(ref, ref)), []).append(ref)
    for _ in range(max_rounds):
        boxes = {ref: world_box(graph, ref, poses[ref], mirror_axis)
                 for ref in sorted(poses)}
        moved = False
        refs = sorted(poses)
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                sx, sy = _separation(boxes[a], boxes[b])
                if sx >= -EPS or sy >= -EPS:
                    continue  # 至少一个轴已分离 → 不重叠
                block_a = str(block_of.get(a, a))
                block_b = str(block_of.get(b, b))
                if block_a == block_b:
                    victims, dx, dy = [b], 0.0, 0.0
                else:
                    victims = block_refs.get(block_b, [b])
                    dx = dy = 0.0
                if sx >= sy:
                    amount = _grid_amount(-sx, step)
                    dx = amount if boxes[b].center.x >= boxes[a].center.x else -amount
                else:
                    amount = _grid_amount(-sy, step)
                    dy = amount if boxes[b].center.y >= boxes[a].center.y else -amount
                _shift(poses, victims, dx, dy)
                for ref in victims:
                    boxes[ref] = world_box(graph, ref, poses[ref], mirror_axis)
                moved = True
        if not moved:
            break
    boxes = {ref: world_box(graph, ref, poses[ref], mirror_axis)
             for ref in sorted(poses)}
    remaining: list[tuple[str, str]] = []
    refs = sorted(poses)
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            sx, sy = _separation(boxes[a], boxes[b])
            if sx < -EPS and sy < -EPS:
                remaining.append((a, b))
    return remaining


def check_layout(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
                 bounds: Rect | None = None,
                 mirror_axis: str = "x") -> CheckResult:
    boxes = {ref: world_box(graph, ref, pose, mirror_axis)
             for ref, pose in sorted(poses.items())}
    result = CheckResult()
    refs = sorted(boxes)
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            sx, sy = _separation(boxes[a], boxes[b])
            if sx < -EPS and sy < -EPS:
                result.overlaps.append((a, b))
    if bounds is not None:
        for ref in refs:
            box = boxes[ref]
            if box.x0 < bounds.x0 - EPS or box.x1 > bounds.x1 + EPS \
                    or box.y0 < bounds.y0 - EPS or box.y1 > bounds.y1 + EPS:
                result.out_of_bounds.append(ref)
    return result


__all__ = ["CheckResult", "world_box", "content_bbox", "snap_blocks",
           "resolve_overlaps", "check_layout"]