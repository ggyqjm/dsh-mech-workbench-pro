#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 多 sheet / 多页分页。

策略：
  1. 块数少于 `pagination_min_blocks` 的小图不拆页（拆页会破坏读图与连线）；
  2. 否则先按单页排布（宽度=页内容宽）；内容在 页内容 + `page_tolerance` 内 → 一页；
  3. 仍放不下时把块按流向顺序切行，再按高度把行分页（每页内部重新排布）；
  4. `pagination="off"` 时不分页，画布随内容增长；
  5. 页数超 `max_pages` 时把余量压到最后一页并记 warning（不静默丢件）。

页尺寸 = 内容 + 四边留白（顶部/底部多留 `rail_band` 给电源轨/端口）。
poses 是页内坐标；跨页由返回的 `page_of` 索引还原归属。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from ..geometry import Rect
from .blocks import Block
from .flow import FlowInfo
from .graph import DesignGraph
from .legalize import content_bbox
from .solver import arrange


@dataclass
class PagePlan:
    page_id: str
    sheet_id: str
    blocks: list[Block]
    warnings: list[str] = field(default_factory=list)


def content_box(config: Mapping[str, Any]) -> Rect:
    """单页可容纳的内容区（已预留取整余量：内容平移按 grid 向上取整）。"""
    page = config["page"]
    margin = float(config["margin"])
    band = float(config["rail_band"])
    grid = float(config["grid"])
    slack = grid if grid > 0 else 0.0
    return Rect(margin, margin + band,
                float(page["w"]) - margin - slack,
                float(page["h"]) - margin - band - slack)


def _connected_groups(blocks: list[Block], graph: DesignGraph,
                      flow: FlowInfo) -> list[list[Block]]:
    """按非轨网络把块并成“电气连通组”，分页只在组边界切（网不跨页）。"""
    parent: dict[str, str] = {block.bid: block.bid for block in blocks}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_net: dict[str, list[str]] = {}
    for block in blocks:
        for ref in block.refs:
            for net in {n for _, n in graph.pins.get(ref, {}).items()}:
                if graph.is_rail(net):
                    continue      # 电源/地可以跨页（页内各自画轨）
                by_net.setdefault(net, []).append(block.bid)
    for net in sorted(by_net):
        bids = sorted(set(by_net[net]))
        for other in bids[1:]:
            union(bids[0], other)
    groups: dict[str, list[Block]] = {}
    for block in blocks:
        groups.setdefault(find(block.bid), []).append(block)
    ordered = [sorted(groups[root], key=lambda b: b.bid) for root in sorted(groups)]
    ordered.sort(key=lambda group: (min(flow.rank(b.refs[0]) for b in group),
                                    min(b.bid for b in group)))
    return ordered


def _unit_rows(units: list[tuple[list[Block], float, float]], gap: float,
               width_limit: float) -> list[list[tuple[list[Block], float, float]]]:
    rows: list[list[tuple[list[Block], float, float]]] = []
    current: list[tuple[list[Block], float, float]] = []
    width = 0.0
    for unit in units:
        need = unit[1] if not current else gap + unit[1]
        if current and width + need > width_limit + 1e-9:
            rows.append(current)
            current = [unit]
            width = unit[1]
        else:
            current.append(unit)
            width += need
    if current:
        rows.append(current)
    return rows


def plan_pages(blocks: list[Block], layouts: Mapping[str, Mapping[str, Any]],
               graph: DesignGraph, flow: FlowInfo,
               config: Mapping[str, Any],
               sheet_id: str) -> list[PagePlan]:
    box = content_box(config)
    single = PagePlan(page_id=str(sheet_id), sheet_id=str(sheet_id),
                      blocks=list(blocks))
    if str(config["pagination"]) == "off":
        return [single]
    if not blocks:
        return [single]
    if len(blocks) < int(config.get("pagination_min_blocks", 4)):
        single.warnings.append("small circuit kept on one page (%d block(s))"
                               % len(blocks))
        return [single]
    tolerance = float(config.get("page_tolerance", 0.5))
    probe = arrange(blocks, layouts, graph, flow, config,
                    width_limit=box.width)
    if probe.content.width <= box.width + tolerance + 1e-9 and \
            probe.content.height <= box.height + tolerance + 1e-9:
        return [single]

    gap = float(config["gap"])
    # 以“电气连通组”为分页单位：网的引脚不跨页；单组过大时才退回按块切。
    groups = _connected_groups(blocks, graph, flow)
    units: list[tuple[list[Block], float, float]] = []
    for group in groups:
        if len(group) == 1:
            unit_w = layouts[group[0].bid].bbox.width
            unit_h = layouts[group[0].bid].bbox.height
        else:
            arr = arrange(group, layouts, graph, flow, config,
                          width_limit=box.width)
            unit_w, unit_h = arr.content.width, arr.content.height
        if unit_h > box.height + 1e-9:
            for block in group:      # 单组超过一页：只能按块切
                units.append(([block], layouts[block.bid].bbox.width,
                              layouts[block.bid].bbox.height))
        else:
            units.append((group, unit_w, unit_h))
    rows = _unit_rows(units, gap, box.width)
    page_groups: list[list[Block]] = []
    current_blocks: list[Block] = []
    height = 0.0
    for row in rows:
        row_h = max(unit[2] for unit in row) if row else 0.0
        need = row_h + (gap if current_blocks else 0.0)
        if current_blocks and height + need > box.height + 1e-9:
            page_groups.append(current_blocks)
            current_blocks = [block for unit in row for block in unit[0]]
            height = row_h
        else:
            current_blocks.extend(block for unit in row for block in unit[0])
            height += need
    if current_blocks:
        page_groups.append(current_blocks)
    max_pages = int(config["max_pages"])
    warnings: list[str] = []
    if len(page_groups) > max_pages:
        overflow_blocks = [b for group in page_groups[max_pages:]
                           for b in group]
        warnings.append("pages exceed max_pages=%d; %d block(s) merged into last page"
                        % (max_pages, len(overflow_blocks)))
        page_groups = (page_groups[:max_pages - 1]
                       + [page_groups[max_pages - 1] + overflow_blocks])
    plans: list[PagePlan] = []
    for index, group in enumerate(page_groups):
        page_id = (str(sheet_id) if len(page_groups) == 1
                   else "%s:p%d" % (sheet_id, index + 1))
        plans.append(PagePlan(page_id=page_id, sheet_id=str(sheet_id),
                              blocks=list(group), warnings=list(warnings)))
    return plans


def page_geometry(plan: PagePlan, poses: Mapping[str, Mapping[str, Any]],
                  graph: DesignGraph, config: Mapping[str, Any]) -> dict[str, Any]:
    """由页内内容 bbox 决定画布尺寸、整体平移量与电源轨行。

    平移量按 grid **向上**取整：内容至少留出 margin（左/下）与
    margin+rail_band（上下轨带），再据平移后的内容反推画布尺寸，
    因此内容永远落在 bounds 内、且块原点保持网格对齐。
    """
    margin = float(config["margin"])
    band = float(config["rail_band"])
    grid = float(config["grid"])
    min_sheet = config["min_sheet"]
    content = content_bbox(poses, graph, str(config["mirror_axis"]))

    def ceil_to(value: float) -> float:
        if grid <= 0:
            return value
        return round(math.ceil(value / grid - 1e-9) * grid, 6)

    dx = ceil_to(margin - content.x0)
    dy = ceil_to((margin + band) - content.y0)
    width = max(float(min_sheet["w"]), content.x1 + dx + margin)
    height = max(float(min_sheet["h"]), content.y1 + dy + margin + band)
    bounds = Rect(margin, margin, width - margin, height - margin)
    page_box = config["page"]
    overflow = (width > float(page_box["w"]) + 1e-9
                or height > float(page_box["h"]) + 1e-9)
    return {"w": round(width, 6), "h": round(height, 6),
            "dx": round(dx, 6), "dy": round(dy, 6),
            "bounds": bounds, "content": content, "overflow": overflow,
            "bands": {"top": round(height - margin - band / 2.0, 6),
                      "bottom": round(margin + band / 2.0, 6),
                      "left": round(margin, 6),
                      "right": round(width - margin, 6)}}


__all__ = ["PagePlan", "plan_pages", "page_geometry", "content_box"]