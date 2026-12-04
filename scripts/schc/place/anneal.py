#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 布局局部搜索 / 模拟退火。

输入是已经合法（无重叠、无越界）的页内排布。搜索单位是**布局簇**：

* 同一个识别块（block）内的器件默认同簇平移，保持块内相对关系；
* 被 align / symmetry / proximity 约束连在一起的器件并成同簇，保证约束
  在平移下天然守恒；
* keepout / bounds / proximity 在每次候选后重新检查，破坏则拒绝；
* align / symmetry 在候选后重新投影（对簇内个别器件做微调）并再次校验。

代价 = ``cost.page_cost``（wirelength/crossings）+ bbox 面积，权重来自
``config.cost_weights``。搜索严格确定性：局部 ``random.Random(seed)``、
所有遍历按名字排序、坐标 round 到 1e-6。默认返回**不劣于**输入的排布。
"""
from __future__ import annotations

import math
import random
from typing import Any, Mapping, Sequence

from ..geometry import Rect
from . import constraints as constraint_mod
from .constraints import EmbedError, PlaceConstraint
from .cost import page_cost, score as weighted_score
from .graph import DesignGraph
from .legalize import content_bbox, resolve_overlaps


class _UnionFind:
    def __init__(self, refs: Sequence[str]) -> None:
        self.parent = {ref: ref for ref in refs}

    def find(self, ref: str) -> str:
        root = ref
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[ref] != root:
            nxt = self.parent[ref]
            self.parent[ref] = root
            ref = nxt
        return root

    def union(self, left: str, right: str) -> None:
        ra, rb = self.find(left), self.find(right)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def layout_units(poses: Mapping[str, Mapping[str, Any]],
                 constraints: Sequence[PlaceConstraint],
                 block_of: Mapping[str, str] | None = None) -> list[list[str]]:
    """把器件并成平移簇：block 内同簇 + 约束相连的同簇。"""
    refs = sorted(poses)
    union = _UnionFind(refs)
    if block_of:
        groups: dict[str, list[str]] = {}
        for ref in refs:
            groups.setdefault(str(block_of.get(ref, ref)), []).append(ref)
        for members in groups.values():
            for other in members[1:]:
                union.union(members[0], other)
    for constraint in constraints:
        if constraint.type in ("align", "symmetry", "proximity"):
            for other in constraint.refs[1:]:
                if constraint.refs[0] in union.parent and other in union.parent:
                    union.union(constraint.refs[0], other)
    buckets: dict[str, list[str]] = {}
    for ref in refs:
        buckets.setdefault(union.find(ref), []).append(ref)
    return [sorted(members) for _root, members in sorted(buckets.items())]


def _score(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
           config: Mapping[str, Any]) -> float:
    cost = dict(page_cost(poses, graph, config))
    box = content_bbox(poses, graph, str(config.get("mirror_axis", "x")))
    cost["area"] = round(box.width * box.height, 6)
    return round(weighted_score(cost, config), 6)


def _shift(poses: dict[str, dict[str, Any]], refs: Sequence[str],
           dx: float, dy: float) -> None:
    for ref in refs:
        pose = poses[ref]
        poses[ref] = {"x": round(float(pose["x"]) + dx, 6),
                      "y": round(float(pose["y"]) + dy, 6),
                      "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}


def _feasible(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
              constraints: Sequence[PlaceConstraint], config: Mapping[str, Any],
              bounds: Rect | None,
              anchors: Mapping[str, float]) -> tuple[bool, dict[str, Any]]:
    clearance = float(config.get("anneal_min_clearance",
                                 config.get("gap", 0.0)) or 0.0)
    report = constraint_mod.evaluate(poses, graph, constraints, config,
                                     bounds, anchors,
                                     min_clearance=clearance)
    return bool(report["ok"]), report


def _try_move(current: dict[str, dict[str, Any]], refs: Sequence[str],
              dx: float, dy: float, graph: DesignGraph,
              constraints: Sequence[PlaceConstraint], config: Mapping[str, Any],
              bounds: Rect | None, anchors: Mapping[str, float]
              ) -> tuple[dict[str, dict[str, Any]], dict[str, float]] | None:
    trial = {ref: dict(pose) for ref, pose in current.items()}
    _shift(trial, refs, dx, dy)
    try:
        trial, new_anchors = constraint_mod.project(
            trial, graph, constraints, config, anchors)
    except EmbedError:
        return None
    feasible, _report = _feasible(trial, graph, constraints, config, bounds,
                                  new_anchors)
    return (trial, new_anchors) if feasible else None


def optimise(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
             constraints: Sequence[PlaceConstraint],
             config: Mapping[str, Any], bounds: Rect | None = None,
             block_of: Mapping[str, str] | None = None,
             anchors: Mapping[str, float] | None = None) -> dict[str, Any]:
    """模拟退火 + 贪心局部搜索；返回不劣于输入的姿势与统计。"""
    current = {ref: dict(pose) for ref, pose in poses.items()}
    initial_score = _score(current, graph, config)
    frozen = dict(anchors or {})
    if constraints:
        current, frozen = constraint_mod.project(
            current, graph, constraints, config, frozen)
    best = {ref: dict(pose) for ref, pose in current.items()}
    best_score = _score(best, graph, config)
    steps = int(config.get("anneal_steps", 0) or 0)
    units = layout_units(current, constraints, block_of)
    stats = {"steps": steps, "accepted": 0, "moves": 0,
             "initial_score": initial_score,
             "anneal_score": best_score, "final_score": best_score,
             "improved": False}
    if steps <= 0 or len(units) < 2 or len(current) < 2:
        return {"poses": best, "anchors": frozen, "stats": stats}

    rng = random.Random(int(config.get("anneal_seed", 20261204)))
    grid = float(config.get("grid", 0.0) or 0.5)
    max_step = max(1, int(config.get("anneal_max_step", 2)))
    temperature = float(config.get("anneal_start_temp", 0.8))
    cooling = float(config.get("anneal_cooling", 0.96))
    temperature = max(temperature, 1e-6)
    accepted = 0
    for step in range(steps):
        unit = units[rng.randrange(len(units))]
        choices = [value for value in range(-max_step, max_step + 1)
                   if value != 0]
        dx = rng.choice(choices) * grid
        dy = rng.choice(choices) * grid
        if dx == 0 and dy == 0:
            dy = grid
        candidate = _try_move(current, unit, dx, dy, graph, constraints,
                              config, bounds, frozen)
        if candidate is None:
            temperature *= cooling
            continue
        trial, trial_anchors = candidate
        stats["moves"] += 1
        trial_score = _score(trial, graph, config)
        delta = trial_score - _score(current, graph, config)
        if delta <= 0 or rng.random() < math.exp(-delta / temperature):
            current = trial
            frozen = trial_anchors
            accepted += 1
            if trial_score < best_score - 1e-9:
                best = {ref: dict(pose) for ref, pose in trial.items()}
                best_score = trial_score
        temperature *= cooling
    stats["accepted"] = accepted
    stats["anneal_score"] = best_score

    # 贪心局部搜索：逐簇尝试八方向小步，只接受严格改进
    passes = max(0, int(config.get("local_search_passes", 1)))
    for _pass in range(passes):
        improved = False
        for unit in units:
            best_move: tuple[float, dict[str, dict[str, Any]],
                             dict[str, float]] | None = None
            for distance in (grid, 2.0 * grid):
                for dx, dy in ((distance, 0.0), (-distance, 0.0),
                               (0.0, distance), (0.0, -distance)):
                    candidate = _try_move(current, unit, dx, dy, graph,
                                          constraints, config, bounds, frozen)
                    if candidate is None:
                        continue
                    trial, trial_anchors = candidate
                    value = _score(trial, graph, config)
                    if value < best_score - 1e-9 and (
                            best_move is None or value < best_move[0]):
                        best_move = (value, trial, trial_anchors)
            if best_move is not None:
                best_score, current, frozen = best_move
                best = {ref: dict(pose) for ref, pose in current.items()}
                improved = True
        if not improved:
            break
    stats["final_score"] = best_score
    stats["improved"] = best_score < initial_score - 1e-9
    return {"poses": best, "anchors": frozen, "stats": stats}


def compact(poses: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
            constraints: Sequence[PlaceConstraint],
            config: Mapping[str, Any], bounds: Rect | None = None,
            block_of: Mapping[str, str] | None = None,
            anchors: Mapping[str, float] | None = None) -> dict[str, Any]:
    """仅做贪心局部搜索（anneal_steps=0），给需要快速合法化的调用方。"""
    cfg = dict(config)
    cfg["anneal_steps"] = 0
    cfg["local_search_passes"] = max(1, int(config.get("local_search_passes", 1)))
    return optimise(poses, graph, constraints, cfg, bounds, block_of, anchors)


__all__ = ["layout_units", "optimise", "compact"]
