#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布局引擎（place）公共入口。

    place.solve(design, symbols, config) -> Placement

Placement（契约 §4，附加键均为向后兼容的诊断/下游提示）：

    {
      "poses": {"R1": {"x": 1.0, "y": 2.0, "rot": 0, "mirror": 0}, ...},
      "sheet_sizes": {"main": {"w": 10.0, "h": 14.0}, ...},
      "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0},
      # —— v2.1 附加（非契约必需，消费方可忽略）——
      "page_of": {"R1": "main"},
      "pages": [{"id": "main", "sheet": "main", "refs": [...],
                 "w": 10.0, "h": 14.0, "bands": {...}, "blocks": [...]}],
      "blocks": [{"id": "chain_R1", "kind": "rail_chain", "page": "main",
                  "refs": ["R1", "R2"], "rect": [x0, y0, x1, y1]}],
      "bands": {"main": {"top": 13.75, "bottom": 0.75,
                         "left": 0.5, "right": 9.5}},
      "diagnostics": {"overlaps": [], "out_of_bounds": [],
                      "warnings": [], "page_overflow": [], "ok": True}
    }

坐标单位是格。**单页**时 poses 的坐标相对页面左下角，sheet_sizes 的键是
DesignIR 的 sheet id；**多页**时键是 ``"<sheet>:p<n>"``，每页坐标各自从页内
(0,0) 起算，用 ``page_of``/``pages`` 还原归属。

本模块只依赖 schc.ir / schc.geometry 与 place 子包，不 import render/route。
输入对象只读：solve 返回全新 dict，绝不回写 DesignIR（契约 §6.5）。
`Design.styles` 不参与布局（grid/page 由 config 控制）；`Sheet.constraints`
目前只作为 warning 记录，尚未参与求解（v2.1）。
"""
from __future__ import annotations

from typing import Any, Mapping

from ..ir import Design
from .blocks import recognize
from .config import normalize_config
from .cost import page_cost, score
from .flow import analyse_flow
from .graph import build_graph
from .legalize import (check_layout, content_bbox, resolve_overlaps,
                       snap_blocks)
from .paginate import content_box, page_geometry, plan_pages
from .solver import arrange
from .templates import compose

__all__ = ["solve", "normalize_config"]


def _translate(poses: Mapping[str, Mapping[str, Any]], dx: float,
               dy: float) -> dict[str, dict[str, Any]]:
    return {ref: {"x": round(float(pose["x"]) + dx, 6),
                  "y": round(float(pose["y"]) + dy, 6),
                  "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}
            for ref, pose in sorted(poses.items())}


def _place_page(plan: Any, layouts: Mapping[str, Any], graph: Any,
                flow: Any, cfg: Mapping[str, Any]) -> dict[str, Any]:
    """单页：候选排布 → 合法化 → 评级；返回最优解。"""
    box = content_box(cfg)
    variants = max(1, int(cfg["variants"]))
    best: dict[str, Any] | None = None
    for variant in range(variants):
        arr = arrange(plan.blocks, layouts, graph, flow, cfg,
                      width_limit=box.width, variant=variant)
        if not arr.poses:
            geo = page_geometry(plan, {}, graph, cfg)
            result = {"poses": {}, "geo": geo,
                      "check": check_layout({}, graph),
                      "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0},
                      "variant": variant, "score": 0.0}
            if best is None:
                best = result
            continue
        poses = dict(arr.poses)
        block_of = {ref: block.bid for block in plan.blocks for ref in block.refs}
        snap_blocks(poses, graph, cfg, block_of)
        resolve_overlaps(poses, graph, cfg, block_of)
        geo = page_geometry(plan, poses, graph, cfg)
        moved = _translate(poses, geo["dx"], geo["dy"])
        check = check_layout(moved, graph, geo["bounds"],
                             str(cfg["mirror_axis"]))
        page_cost_value = page_cost(moved, graph, cfg)
        page_cost_value["area"] = round(float(geo["w"]) * float(geo["h"]), 6)
        page_score = score(page_cost_value, cfg)
        if best is None or (page_score, variant) < (best["score"], best["variant"]):
            best = {"poses": moved, "geo": geo, "check": check,
                    "cost": page_cost_value, "variant": variant,
                    "score": page_score}
    assert best is not None
    return best


def solve(design: Design, symbols: Mapping[str, Any] | None = None,
          config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """把 DesignIR 排成 Placement（纯函数、确定性、无外部依赖）。"""
    if not isinstance(design, Design):
        raise TypeError("place.solve expects schc.ir.Design, got %r"
                        % (type(design).__name__,))
    cfg = normalize_config(config)
    registry = dict(symbols or {})
    poses: dict[str, dict[str, Any]] = {}
    sheet_sizes: dict[str, dict[str, float]] = {}
    page_of: dict[str, str] = {}
    bands: dict[str, dict[str, float]] = {}
    pages: list[dict[str, Any]] = []
    blocks_out: list[dict[str, Any]] = []
    diagnostics: dict[str, Any] = {"overlaps": [], "out_of_bounds": [],
                                   "warnings": [], "page_overflow": [],
                                   "derived_shapes": [], "ok": True}
    total = {"wirelength": 0.0, "crossings": 0, "area": 0.0}

    for sheet in design.sheets:
        graph = build_graph(sheet, registry, cfg)
        diagnostics["warnings"].extend(graph.warnings)
        for constraint in sheet.constraints:
            diagnostics["warnings"].append(
                "sheet %s: Sheet.constraints entry %r is advisory only and not "
                "consumed by place v2.1" % (sheet.id, constraint))
        diagnostics["derived_shapes"].extend(
            sorted(ref for ref, shape in graph.shapes.items() if shape.derived))
        flow = analyse_flow(graph, cfg)
        block_list = recognize(graph, flow, cfg)
        layouts = {block.bid: compose(block, graph, cfg) for block in block_list}
        plans = plan_pages(block_list, layouts, graph, flow, cfg, sheet.id)
        for plan in plans:
            best = _place_page(plan, layouts, graph, flow, cfg)
            geo = best["geo"]
            page_poses = best["poses"]
            moved_blocks = []
            for block in plan.blocks:
                if not block.refs:
                    continue
                block_box = content_bbox(
                    {ref: page_poses[ref] for ref in block.refs}, graph,
                    str(cfg["mirror_axis"]))
                moved_blocks.append(block.bid)
                blocks_out.append({
                    "id": block.bid, "kind": block.kind, "page": plan.page_id,
                    "refs": sorted(block.refs), "rank": int(block.rank),
                    "rect": [round(block_box.x0, 6), round(block_box.y0, 6),
                             round(block_box.x1, 6), round(block_box.y1, 6)],
                })
            for ref, pose in page_poses.items():
                if ref in poses:
                    raise ValueError(
                        "place.solve: component ref %r appears on more than one "
                        "sheet/page; Placement.poses is keyed by ref, so refs must "
                        "be globally unique across DesignIR.sheets" % (ref,))
                poses[ref] = pose
                page_of[ref] = plan.page_id
            sheet_sizes[plan.page_id] = {"w": float(geo["w"]),
                                         "h": float(geo["h"])}
            bands[plan.page_id] = dict(geo["bands"])
            page_refs = sorted(ref for block in plan.blocks for ref in block.refs)
            pages.append({
                "id": plan.page_id, "sheet": sheet.id,
                "w": float(geo["w"]), "h": float(geo["h"]),
                "refs": page_refs, "blocks": moved_blocks,
                "bands": dict(geo["bands"]),
                "bounds": [round(v, 6) for v in geo["bounds"].as_tuple()],
                "overflow": bool(geo["overflow"]),
            })
            total["wirelength"] += float(best["cost"]["wirelength"])
            total["crossings"] += int(best["cost"]["crossings"])
            total["area"] += float(best["cost"]["area"])
            for other, ref in best["check"].overlaps:
                diagnostics["overlaps"].append(
                    {"page": plan.page_id, "a": other, "b": ref})
            for ref in best["check"].out_of_bounds:
                diagnostics["out_of_bounds"].append(
                    {"page": plan.page_id, "ref": ref})
            for warning in plan.warnings:
                diagnostics["warnings"].append(
                    "%s: %s" % (plan.page_id, warning))
            if geo["overflow"]:
                diagnostics["page_overflow"].append(plan.page_id)

    diagnostics["ok"] = (not diagnostics["overlaps"]
                         and not diagnostics["out_of_bounds"])
    if cfg["strict"] and not diagnostics["ok"]:
        raise ValueError("place.solve: layout violations %r"
                         % (diagnostics,))
    return {
        "poses": poses,
        "sheet_sizes": sheet_sizes,
        "cost": {"wirelength": round(total["wirelength"], 6),
                 "crossings": int(total["crossings"]),
                 "area": round(total["area"], 6)},
        "page_of": page_of,
        "pages": pages,
        "blocks": blocks_out,
        "bands": bands,
        "diagnostics": diagnostics,
    }