#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 多 sheet / 多页分页（页感知）。

策略（v2 行为保留）：
  1. 块数少于 `pagination_min_blocks` 的小图不拆页（拆页会破坏读图与连线）；
  2. 否则先按单页排布（宽度=页内容宽）；内容在 页内容 + `page_tolerance` 内 → 一页；
  3. 仍放不下时把块按流向顺序切行，再按高度把行分页（每页内部重新排布）；
  4. `pagination="off"` 时不分页，画布随内容增长；
  5. 页数超 `max_pages` 时把余量压到最后一页并记 warning（不静默丢件）。

v3 增加：
  * **page 约束**：`{"type": "page", "refs": [...], "page": 1|"p2"}` 把器件固定
    到同一页组；每个页组单独走上面的分页算法，组与组之间**绝不混页**，
    每页坐标空间互相独立；跨页组的约束（align/symmetry/...）由上层报错。
  * **PageSpec**：`Sheet.page` 或 `config.page_spec` 给出固定页尺寸
    （w/h/margin/frame/title_block）；`page_mode="fixed"` 时按固定页排，
    内容超页才扩页并标 overflow。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ..geometry import Rect
from .blocks import Block
from .constraints import (EmbedError, PlaceConstraint, normalize_page_token,
                          page_groups, page_tokens_in_order)
from .flow import FlowInfo
from .graph import DesignGraph
from .legalize import content_bbox
from .solver import arrange
from .templates import compose


def _ensure_layouts(blocks: Sequence[Block],
                    layouts: Mapping[str, Mapping[str, Any]],
                    graph: DesignGraph,
                    config: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """page 约束拆块后会产生新的 block id，按需补 compose。"""
    out = dict(layouts)
    for block in blocks:
        if block.bid not in out:
            out[block.bid] = compose(block, graph, config)
    return out


@dataclass
class PagePlan:
    page_id: str
    sheet_id: str
    blocks: list[Block]
    warnings: list[str] = field(default_factory=list)
    page_token: str = ""
    number: int = 1
    total: int = 1
    page_spec: dict[str, Any] | None = None


def content_box(config: Mapping[str, Any]) -> Rect:
    """单页可容纳的内容区（已预留取整余量：内容平移按 grid 向上取整）。

    ``publish_max_extent`` 是出版侧 10cm 长边上限折算的页长边（格）：默认
    cell_cm=1.0 时 12 格 ≈ 12cm 画布，publish 缩放后 cell_cm 仍 ≥0.8（质量门
    要求 0.80–1.00）。超长图必须切页，不能靠整体缩小压到 10cm。
    ``edge_clearance`` 让器件 bbox/引脚与页边多留净空（布线引脚逃逸空间），
    内容区收缩而页尺寸不变。
    """
    page = config["page"]
    margin = float(config["margin"])
    edge = float(config.get("edge_clearance", 0.0))
    band = float(config["rail_band"])
    grid = float(config["grid"])
    slack = grid if grid > 0 else 0.0
    page_h = min(float(page["h"]), float(config.get("publish_max_extent",
                                                    page["h"]) or page["h"]))
    return Rect(margin + edge, margin + band + edge,
                float(page["w"]) - margin - edge - slack,
                page_h - margin - band - edge - slack)


def sheet_page_spec(sheet: Any, config: Mapping[str, Any]
                    ) -> dict[str, Any] | None:
    """从 Sheet.page / config.page_spec / config.page_mode 解析页规格。"""
    raw = getattr(sheet, "page", None)
    if raw is not None and not isinstance(raw, Mapping):
        as_dict = getattr(raw, "as_dict", None)
        if callable(as_dict):
            raw = as_dict()
    if raw is None and isinstance(config.get("page"), Mapping):
        mode = str(config.get("page_mode", "auto"))
        if mode == "fixed":
            candidate = config.get("page_spec")
            if isinstance(candidate, Mapping):
                raw = dict(candidate)
            else:
                raw = {"w": config["page"]["w"], "h": config["page"]["h"],
                       "margin": config["margin"]}
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise EmbedError("Sheet.page must be a mapping, got %r"
                         % (type(raw).__name__,))
    out = dict(raw)
    if "w" not in out or "h" not in out:
        raise EmbedError("Sheet.page requires w and h, got %r" % (out,))
    out["w"] = float(out["w"])
    out["h"] = float(out["h"])
    out.setdefault("margin", float(config["margin"]))
    out["margin"] = float(out["margin"])
    out.setdefault("frame", "box")
    out.setdefault("title_block", {})
    return out


def _split_block(block: Block, refs: Sequence[str], token: str) -> Block:
    """page 约束跨块时按页拆块；保留链/节点的逐件映射（info.entries）。"""
    ref_set = set(refs)
    order = list(block.info.get("order") or [])
    nodes = list(block.info.get("nodes") or [])
    entries = {ref: nodes[index] for index, ref in enumerate(order)
               if index < len(nodes)}
    info: dict[str, Any] = {}
    for key, value in block.info.items():
        if key == "nodes":
            info[key] = list(value) if isinstance(value, list) else value
        elif isinstance(value, list):
            if all(isinstance(item, str) for item in value):
                info[key] = [item for item in value if item in ref_set]
            else:
                info[key] = list(value)
        else:
            info[key] = value
    if entries:
        info["entries"] = {ref: entries[ref] for ref in refs if ref in entries}
    return Block(bid="%s@%s" % (block.bid, token), kind=block.kind,
                 refs=list(refs),
                 roles={ref: block.roles.get(ref, "member") for ref in refs},
                 info=info, rank=int(block.rank))


def _paginate_blocks(blocks: list[Block], layouts: Mapping[str, Mapping[str, Any]],
                     graph: DesignGraph, flow: FlowInfo,
                     config: Mapping[str, Any]) -> list[list[Block]]:
    """v2 分页算法：输入一组块，输出按页切好的块组（不含页 id）。"""
    blocks = list(blocks)
    if any(block.bid not in layouts for block in blocks):
        layouts = _ensure_layouts(blocks, layouts, graph, config)
    if str(config["pagination"]) == "off":
        return [list(blocks)]
    if not blocks:
        return [[]]
    if len(blocks) < int(config.get("pagination_min_blocks", 4)):
        return [list(blocks)]
    box = content_box(config)
    tolerance = float(config.get("page_tolerance", 0.5))
    probe = arrange(blocks, layouts, graph, flow, config,
                    width_limit=box.width)
    if probe.content.width <= box.width + tolerance + 1e-9 and \
            probe.content.height <= box.height + tolerance + 1e-9:
        return [list(blocks)]

    gap = float(config["gap"])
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
            # Keep a connected group on one sheet only when the resulting
            # page still fits within the page tolerance; splitting connected
            # groups creates inter-page ports and can leave nets unrouted.
            margin = float(config["margin"])
            edge = float(config.get("edge_clearance", 0.0))
            band = float(config["rail_band"])
            keep_limit = (float(config["page"]["h"]) + tolerance
                          - 2.0 * (margin + band + edge))
            if unit_h <= keep_limit + 1e-9:
                units.append((group, unit_w, unit_h))
            else:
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
    return page_groups


def _split_oversized_blocks(blocks: list[Block],
                            layouts: Mapping[str, Mapping[str, Any]],
                            graph: DesignGraph,
                            config: Mapping[str, Any]
                            ) -> tuple[list[Block], dict[str, Mapping[str, Any]]]:
    """把单个超大块（如 30 级 NOT 链）按链序切成能放进一页的段。

    v2 的分页只在“块”边界切；一个 30 级反相器链是**一个块**，不切就会得到
    一张超页大图。这里按 `info["order"]` 贪心分段，每段重新 compose 后仍保留
    链序与逐件节点映射（见 `_split_block` 的 info.entries）。
    """
    box = content_box(config)
    tolerance = 0.0  # 切块必须真正放进内容区；page_tolerance 只用于整页判定
    out: list[Block] = []
    out_layouts: dict[str, Mapping[str, Any]] = dict(layouts)
    for block in blocks:
        layout = layouts.get(block.bid)
        if layout is None:
            out.append(block)
            continue
        if (layout.bbox.width <= box.width + tolerance + 1e-9
                and layout.bbox.height <= box.height + tolerance + 1e-9):
            out.append(block)
            continue
        # Only chain-like blocks carry an explicit ``info["order"]`` that is
        # meaningful to split.  Structured templates (opamp_stage, diff_pair,
        # amp_stage, bridge, ...) rely on named roles: cutting them by ref
        # strips those roles and used to crash compose() with StopIteration.
        # Passive ladders also carry order/nodes/shunts as a coherent unit and
        # must not be cut by ref (their shunts belong to path nodes).
        if not block.info.get("order") or block.kind == "passive_ladder":
            out.append(block)
            continue
        order = [ref for ref in block.info.get("order") or []
                 if ref in block.refs]
        if len(order) < 2:
            out.append(block)
            continue
        others = [ref for ref in block.refs if ref not in set(order)]

        def fits(refs: list[str]) -> bool:
            candidate = _split_block(block, refs + others, "fit")
            try:
                candidate_layout = compose(candidate, graph, config)
            except Exception:  # 结构块无法安全拆段时保守放弃切块
                return False
            return (candidate_layout.bbox.width <= box.width + tolerance + 1e-9
                    and candidate_layout.bbox.height <= box.height + tolerance + 1e-9)

        chunks: list[list[str]] = []
        current: list[str] = []
        for ref in order:
            trial = current + [ref]
            if current and not fits(trial):
                chunks.append(current)
                current = [ref]
            else:
                current = trial
        if current:
            chunks.append(current)
        if len(chunks) <= 1:
            out.append(block)
            continue
        for index, chunk in enumerate(chunks):
            refs = chunk + (others if index == 0 else [])
            sub = _split_block(block, refs, "seg%d" % (index + 1))
            sub.info["segmented"] = True
            out.append(sub)
            out_layouts[sub.bid] = compose(sub, graph, config)
    return out, out_layouts


def plan_pages(blocks: list[Block], layouts: Mapping[str, Mapping[str, Any]],
               graph: DesignGraph, flow: FlowInfo,
               config: Mapping[str, Any],
               sheet_id: str,
               constraints: Sequence[PlaceConstraint] = (),
               page_spec: Mapping[str, Any] | None = None) -> list[PagePlan]:
    """把块组排成页；page 约束的每个页组独立分页、独立坐标空间。"""
    blocks, layouts = _split_oversized_blocks(list(blocks), layouts, graph, config)
    groups = page_groups(constraints)
    if groups:
        layouts = _ensure_layouts(blocks, layouts, graph, config)
        buckets: dict[str, list[Block]] = {token: [] for token in groups}
        auto: list[Block] = []
        for block in blocks:
            by_token: dict[str, list[str]] = {}
            for ref in block.refs:
                token = None
                for forced_token, refs in groups.items():
                    if ref in refs:
                        token = forced_token
                        break
                if token is None:
                    by_token.setdefault("", []).append(ref)
                else:
                    by_token.setdefault(token, []).append(ref)
            for token in sorted(by_token):
                refs = by_token[token]
                if token == "":
                    auto.append(block if len(refs) == len(block.refs)
                                else _split_block(block, refs, "auto"))
                elif len(refs) == len(block.refs):
                    buckets[token].append(block)
                else:
                    buckets[token].append(_split_block(block, refs, token))
        ordered: list[tuple[str, list[Block]]] = []
        total_pages = 0
        for token in page_tokens_in_order(constraints):
            page_blocks = _paginate_blocks(buckets.get(token, []), layouts,
                                           graph, flow, config)
            total_pages += len(page_blocks)
            ordered.extend((token, group) for group in page_blocks)
        if auto:
            auto_pages = _paginate_blocks(auto, layouts, graph, flow, config)
            total_pages += len(auto_pages)
            ordered.extend(("auto", group) for group in auto_pages)
        max_pages = int(config["max_pages"])
        if total_pages > max_pages:
            raise EmbedError("page constraints require %d pages but max_pages=%d; "
                             "increase config.max_pages" % (total_pages, max_pages))
        plans: list[PagePlan] = []
        for index, (token, group) in enumerate(ordered):
            page_id = (str(sheet_id) if len(ordered) == 1
                       else "%s:p%d" % (sheet_id, index + 1))
            plans.append(PagePlan(page_id=page_id, sheet_id=str(sheet_id),
                                  blocks=list(group), page_token=token,
                                  number=index + 1, total=len(ordered),
                                  page_spec=dict(page_spec) if page_spec else None))
        return plans

    page_groups_list = _paginate_blocks(blocks, layouts, graph, flow, config)
    plans = []
    for index, group in enumerate(page_groups_list):
        page_id = (str(sheet_id) if len(page_groups_list) == 1
                   else "%s:p%d" % (sheet_id, index + 1))
        plans.append(PagePlan(page_id=page_id, sheet_id=str(sheet_id),
                              blocks=list(group), page_token="",
                              number=index + 1, total=len(page_groups_list),
                              page_spec=dict(page_spec) if page_spec else None))
    return plans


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


def page_geometry(plan: PagePlan, poses: Mapping[str, Mapping[str, Any]],
                  graph: DesignGraph, config: Mapping[str, Any],
                  page_spec: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """由页内内容 bbox 决定画布尺寸、整体平移量与电源轨行。

    ``page_spec`` 给出固定页时保持该尺寸（内容超页才扩页并标 overflow）；
    否则沿用 v2 的“画布随内容收缩”行为。所有坐标最终都落在 bounds 内。
    """
    margin = float(config["margin"])
    edge = float(config.get("edge_clearance", 0.0))
    band = float(config["rail_band"])
    grid = float(config["grid"])
    min_sheet = config["min_sheet"]
    spec = page_spec if isinstance(page_spec, Mapping) else None
    if spec:
        margin = float(spec.get("margin", margin))
    content = content_bbox(poses, graph, str(config["mirror_axis"]))

    def ceil_to(value: float) -> float:
        if grid <= 0:
            return value
        return round(math.ceil(value / grid - 1e-9) * grid, 6)

    dx = ceil_to(margin + edge - content.x0)
    dy = ceil_to((margin + band + edge) - content.y0)
    natural_w = content.x1 + dx + margin + edge
    natural_h = content.y1 + dy + margin + band + edge
    if spec:
        width = max(float(spec["w"]), natural_w)
        height = max(float(spec["h"]), natural_h)
        if content.width > float(spec["w"]) - 2.0 * (margin + edge) + 1e-9 or \
                content.height > float(spec["h"]) - 2.0 * (margin + edge) - band + 1e-9:
            overflow = True
        else:
            overflow = False
    else:
        width = max(float(min_sheet["w"]), natural_w)
        height = max(float(min_sheet["h"]), natural_h)
        page_box = config["page"]
        # 网格向上取整（每边至多 1 格 slack）会带来小幅尺寸余量，按
        # page_tolerance 判定溢出，避免把正常的取整余量误报成页溢出。
        tolerance = float(config.get("page_tolerance", 0.5))
        overflow = (width > float(page_box["w"]) + tolerance + 1e-9
                    or height > float(page_box["h"]) + tolerance + 1e-9)
    bounds = Rect(margin + edge, margin + edge,
                  width - margin - edge, height - margin - edge)
    return {"w": round(width, 6), "h": round(height, 6),
            "dx": round(dx, 6), "dy": round(dy, 6),
            "bounds": bounds, "content": content, "overflow": overflow,
            "bands": {"top": round(height - margin - band / 2.0, 6),
                      "bottom": round(margin + band / 2.0, 6),
                      "left": round(margin, 6),
                      "right": round(width - margin, 6)},
            "page_spec": dict(spec) if spec else None}


__all__ = ["PagePlan", "plan_pages", "page_geometry", "content_box",
           "sheet_page_spec"]
