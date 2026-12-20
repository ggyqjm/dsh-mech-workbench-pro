#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 全局排布与约束求解。

模型：块内布局是**刚体**（templates 已定死相对关系），求解只做块级平移：
  1. 流向约束：块按 flow.rank 分层，层内按稳定键排序（左→右为 rank 增）；
  2. 货架约束：按页内容宽度切行，行内块左→右排、垂直居中；
  3. 轨对齐约束：同排里只挂单侧轨的块，向另一块的电源/地引脚行对齐
     （位移会检查不产生新重叠）；
  4. 分离约束：任意两块的外接矩形之间至少留 config.gap；
  5. 变体：层内按高度降序的重排（减少行高浪费），与基础排布比较代价后择优。

所有约束都是确定性的投影式求解，不做随机搜索；不修改输入。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ..geometry import Point, Rect, rects_overlap
from .blocks import Block
from .config import normalize_config
from .flow import FlowInfo
from .graph import DesignGraph, world_shape
from .templates import Layout


@dataclass
class Arrangement:
    poses: dict[str, dict[str, Any]]
    content: Rect
    block_rects: dict[str, Rect] = field(default_factory=dict)
    rows: list[list[str]] = field(default_factory=list)
    row_of: dict[str, int] = field(default_factory=dict)



def _block_rank_key(block: Block, flow: FlowInfo) -> tuple[Any, ...]:
    """块排序键：先按电气连通组（flow.groups），再按流向层号，最后稳定键。

    同一连通组的块排在一起，既缩短走线也让分页/布线阶段少跨组冲突。
    """
    group = min(int(flow.groups.get(ref, 0)) for ref in block.refs)
    return (group, flow.rank(block.refs[0]),
            min(flow.rank(r) for r in block.refs), block.kind, block.bid)


def _rows_by_width(blocks: list[Block], layouts: Mapping[str, Layout],
                   gap: float, width_limit: float | None) -> list[list[Block]]:
    rows: list[list[Block]] = []
    current: list[Block] = []
    width = 0.0
    for block in blocks:
        w = layouts[block.bid].bbox.width
        need = w if not current else gap + w
        if current and width_limit is not None and width + need > width_limit + 1e-9:
            rows.append(current)
            current = [block]
            width = w
        else:
            current.append(block)
            width += need
    if current:
        rows.append(current)
    return rows


def _rows_first_fit(blocks: list[Block], layouts: Mapping[str, Layout],
                    gap: float, width_limit: float | None) -> list[list[Block]]:
    """First-fit row packing in flow order: fill earlier row gaps with small blocks."""
    rows: list[list[Block]] = []
    widths: list[float] = []
    used: list[float] = []
    for block in blocks:
        w = layouts[block.bid].bbox.width
        placed = False
        for index, row in enumerate(rows):
            need = gap if row else 0.0
            if width_limit is None or used[index] + need + w <= width_limit + 1e-9:
                row.append(block)
                used[index] += need + w
                placed = True
                break
        if not placed:
            rows.append([block])
            used.append(w)
    return rows


def ordered_blocks(blocks: list[Block], flow: FlowInfo) -> list[Block]:
    """按流向层号 + 稳定键排序（左→右的块顺序）。"""
    return sorted(blocks, key=lambda b: _block_rank_key(b, flow))


def rows_by_width(blocks: list[Block], layouts: Mapping[str, Layout],
                  gap: float, width_limit: float | None) -> list[list[Block]]:
    """按页宽切行（分页与排布共用同一口径）。"""
    return _rows_by_width(blocks, layouts, gap, width_limit)


def _world_bbox(graph: DesignGraph, ref: str, pose: Mapping[str, Any],
                config: Mapping[str, Any]) -> Rect:
    return world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                       int(pose["rot"]), int(pose["mirror"]),
                       str(config["mirror_axis"])).bbox


def _any_overlap(graph: DesignGraph, poses: Mapping[str, Mapping[str, Any]],
                 config: Mapping[str, Any]) -> bool:
    refs = sorted(poses)
    boxes = {ref: _world_bbox(graph, ref, poses[ref], config) for ref in refs}
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            if rects_overlap(boxes[a], boxes[b], 0.0):
                return True
    return False


def _block_pins(arr: Arrangement, block: Block, graph: DesignGraph,
                config: Mapping[str, Any]) -> list[Point]:
    pins: list[Point] = []
    for ref in block.refs:
        pose = arr.poses.get(ref)
        if pose is None:
            continue
        world = world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                            int(pose["rot"]), int(pose["mirror"]),
                            str(config["mirror_axis"]))
        pins.extend(world.pins.values())
    return pins


def _align_rail_blocks(arr: Arrangement, block_list: list[Block],
                       graph: DesignGraph, config: Mapping[str, Any]) -> None:
    """同排内：只挂单侧轨的块，向其电源/地引脚所在行对齐（有重叠风险则放弃）。

    每次都用**当前**世界坐标重算引脚，避免块平移后仍用旧行位。
    """
    if not block_list:
        return
    order = sorted(block_list, key=lambda b: (arr.row_of.get(b.bid, 0), b.bid))
    row_of = {block.bid: arr.row_of.get(block.bid) for block in order}
    nets_of = {block.bid: {net for ref in block.refs
                           for _, net in graph.pins.get(ref, {}).items()}
               for block in order}

    def has_power(bid: str) -> bool:
        return any(graph.is_power(net) for net in nets_of[bid])

    def has_ground(bid: str) -> bool:
        return any(graph.is_ground(net) for net in nets_of[bid])

    for block in order:
        row = row_of[block.bid]
        if row is None or block.kind == "supply":
            continue
        power_side, ground_side = has_power(block.bid), has_ground(block.bid)
        if not (power_side ^ ground_side):
            continue
        pins = _block_pins(arr, block, graph, config)
        if not pins:
            continue
        current = (max(p.y for p in pins) if power_side
                   else min(p.y for p in pins))
        candidates = [current]
        for other in order:
            if other is block or row_of[other.bid] != row:
                continue
            other_pins = _block_pins(arr, other, graph, config)
            if not other_pins:
                continue
            if power_side and has_power(other.bid):
                candidates.append(max(p.y for p in other_pins))
            elif ground_side and has_ground(other.bid):
                candidates.append(min(p.y for p in other_pins))
        if len(candidates) < 2:
            continue
        target = max(candidates) if power_side else min(candidates)
        dy = target - current
        # 轨对齐只按网格步长平移，保证块原点始终落在网格上（可复现布局）
        grid = float(config.get("grid", 0.0) or 0.0)
        if grid > 0:
            dy = round(dy / grid) * grid
        if abs(dy) < 1e-9:
            continue
        moved = {ref: {"x": arr.poses[ref]["x"],
                       "y": round(arr.poses[ref]["y"] + dy, 6),
                       "rot": arr.poses[ref]["rot"],
                       "mirror": arr.poses[ref]["mirror"]}
                 for ref in block.refs if ref in arr.poses}
        trial = dict(arr.poses)
        trial.update(moved)
        if _any_overlap(graph, trial, config):
            continue
        for ref, pose in moved.items():
            arr.poses[ref] = pose
        rect = arr.block_rects[block.bid]
        arr.block_rects[block.bid] = Rect(rect.x0, rect.y0 + dy,
                                          rect.x1, rect.y1 + dy)


def _digital_stage(blocks: list[Block], graph: DesignGraph) -> dict[str, int]:
    """数字块的级深度：块输出网 → 下游块输入网的最长路（0 起）。

    纯逻辑页的 flow.rank 往往被“多输入门共享输入端口”压平成同一层（最短
    路口径），单靠它会让 X1/A1/X2/A2 挤进同一列。这里只看**块与块之间**
    的驱动关系，得到教科书式的门级：X1/A1=0, X2/A2=1, O1=2。
    """
    inputs: dict[str, set[str]] = {block.bid: set() for block in blocks}
    outputs: dict[str, set[str]] = {block.bid: set() for block in blocks}
    for block in blocks:
        for ref in block.refs:
            for pin, net in graph.pins.get(ref, {}).items():
                if graph.is_rail(net):
                    continue
                if pin == "out" or pin.startswith("out"):
                    outputs[block.bid].add(net)
                elif pin.startswith("in"):
                    inputs[block.bid].add(net)
    producer: dict[str, str] = {}
    for block in sorted(blocks, key=lambda b: b.bid):
        for net in sorted(outputs[block.bid]):
            producer.setdefault(net, block.bid)
    stage = {block.bid: 0 for block in blocks}
    # 最长路松弛；迭代上限保证反馈环也终止（环节点退化为同列）。
    for _ in range(len(blocks) + 1):
        changed = False
        for block in sorted(blocks, key=lambda b: b.bid):
            preds = sorted({producer[net] for net in inputs[block.bid]
                            if net in producer and producer[net] != block.bid})
            value = max((stage[pred] + 1 for pred in preds), default=0)
            if value != stage[block.bid]:
                stage[block.bid] = value
                changed = True
        if not changed:
            break
    return stage


def _digital_edges(blocks: list[Block], graph: DesignGraph
                   ) -> tuple[dict[str, set[str]], dict[str, set[str]],
                              dict[str, set[str]], dict[str, set[str]]]:
    """Build block-level dependency edges on signal nets.

    Returns ``(inputs, outputs, predecessors, successors)`` keyed by block
    id.  Only component pins participate; page ports are ignored, so a gate
    whose input comes straight from a primary port has no predecessor.
    """
    inputs: dict[str, set[str]] = {block.bid: set() for block in blocks}
    outputs: dict[str, set[str]] = {block.bid: set() for block in blocks}
    for block in blocks:
        for ref in block.refs:
            for pin, net in graph.pins.get(ref, {}).items():
                if graph.is_rail(net):
                    continue
                if pin == "out" or pin.startswith("out"):
                    outputs[block.bid].add(net)
                elif pin.startswith("in"):
                    inputs[block.bid].add(net)
    producer: dict[str, str] = {}
    for block in sorted(blocks, key=lambda b: b.bid):
        for net in sorted(outputs[block.bid]):
            producer.setdefault(net, block.bid)
    preds: dict[str, set[str]] = {block.bid: set() for block in blocks}
    succs: dict[str, set[str]] = {block.bid: set() for block in blocks}
    for block in blocks:
        for net in inputs[block.bid]:
            owner = producer.get(net)
            if owner is not None and owner != block.bid:
                preds[block.bid].add(owner)
                succs[owner].add(block.bid)
    return inputs, outputs, preds, succs


def _reverse_stage_columns(blocks: list[Block], graph: DesignGraph,
                           layouts: Mapping[str, Layout], gap: float,
                           config: Mapping[str, Any]) -> list[list[Block]] | None:
    """Output-oriented column order for pure-gate logic pages.

    Forward longest-path depth alone puts a two-level decoder into three
    uneven columns when one product gate happens to use un-inverted primary
    inputs: its output gate lands in the middle column while sibling output
    gates land in the last column, causing long return wires around gates.
    Grouping by longest distance to a sink (and keeping primary-input
    inverters in a dedicated left column) recovers the textbook
    input-inverters / product-terms / output-terms layering.
    """
    if len(blocks) < 4:
        return None
    if any(block.kind not in ("gate", "inverter_chain") for block in blocks):
        return None
    inputs, outputs, preds, succs = _digital_edges(blocks, graph)
    # A plain NOT / single-input buffer fed straight by a primary input:
    # these belong to the left input-conditioning column.
    primary_inverters: set[str] = set()
    for block in blocks:
        ins = inputs[block.bid]
        outs = outputs[block.bid]
        if len(ins) == 1 and len(outs) == 1:
            net = next(iter(ins))
            if not any(net in outputs[other.bid] for other in blocks
                       if other.bid != block.bid):
                primary_inverters.add(block.bid)
    others = [block for block in blocks if block.bid not in primary_inverters]
    if len(others) < 2:
        return None
    # Longest downstream path to a sink block (feedback cycles stay bounded).
    rev = {block.bid: 0 for block in others}
    allowed = {block.bid for block in others}
    for _ in range(len(blocks) + 1):
        changed = False
        for block in sorted(others, key=lambda b: b.bid):
            value = max((rev[s] + 1 for s in succs[block.bid] if s in allowed),
                        default=0)
            if value != rev[block.bid]:
                rev[block.bid] = value
                changed = True
        if not changed:
            break
    max_rev = max(rev.values(), default=0)
    offset = 1 if primary_inverters else 0
    col: dict[str, int] = {}
    for block in blocks:
        if block.bid in primary_inverters:
            col[block.bid] = 0
        else:
            col[block.bid] = offset + (max_rev - rev[block.bid])
    by_col: dict[int, list[Block]] = {}
    for block in sorted(blocks, key=lambda b: (col[b.bid], b.bid)):
        by_col.setdefault(col[block.bid], []).append(block)
    ordered = [by_col[index] for index in sorted(by_col)]
    return ordered



def _block_pin_nets(arr: Arrangement, block: Block, graph: DesignGraph,
                    config: Mapping[str, Any]) -> dict[str, list[tuple[str, Point]]]:
    out: dict[str, list[tuple[str, Point]]] = {}
    for ref in block.refs:
        pose = arr.poses.get(ref)
        if pose is None:
            continue
        world = world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                            int(pose["rot"]), int(pose["mirror"]),
                            str(config["mirror_axis"]))
        for pin, net in graph.pins.get(ref, {}).items():
            point = world.pins.get(pin)
            if point is not None:
                out.setdefault(net, []).append((pin, point))
    return out


def _align_column_pins(arr: Arrangement, ordered_columns: list[list[Block]],
                       graph: DesignGraph, config: Mapping[str, Any]) -> None:
    """Shift whole gate columns vertically so driver/load pins line up.

    Every column used to be centred independently around y=0.  For a 3-input
    gate (input pins at y=-0.24,0,+0.24) feeding a 2-input gate this created a
    systematic tiny dogleg on every inter-column net.  Shifting each column
    by the median driver-output to load-input y difference (or the mean of
    both sides when a column sits in the middle) makes most nets horizontal
    at their pins; intra-column spacing is untouched and columns cannot
    overlap because they are horizontally disjoint.
    """
    if len(ordered_columns) < 2:
        return
    col_of: dict[str, int] = {}
    pins_by_bid: dict[str, dict[str, list[tuple[str, Point]]]] = {}
    for ci, members in enumerate(ordered_columns):
        for block in members:
            col_of[block.bid] = ci
            pins_by_bid[block.bid] = _block_pin_nets(arr, block, graph, config)
    # Build block-level edges from block pins (output->input on same net).
    edges: list[tuple[int, int, float]] = []
    producer_nets: dict[str, list[tuple[str, Point]]] = {}
    for ci, members in enumerate(ordered_columns):
        for block in members:
            for net, plist in pins_by_bid[block.bid].items():
                if graph.is_rail(net):
                    continue
                outs = [p for pin, p in plist
                        if pin == "out" or pin.startswith("out")]
                if outs:
                    producer_nets[net] = [(block.bid, p) for p in outs]
    for ci, members in enumerate(ordered_columns):
        for block in members:
            for net, plist in pins_by_bid[block.bid].items():
                if graph.is_rail(net) or net not in producer_nets:
                    continue
                ins = [p for pin, p in plist if pin.startswith("in")]
                if not ins:
                    continue
                for src_bid, src_p in producer_nets[net]:
                    if src_bid == block.bid:
                        continue
                    sci = col_of.get(src_bid)
                    if sci is None:
                        continue
                    for dst_p in ins:
                        # positive means the load should move down (+y) to meet
                        # the driver; in schematic y down in page coords.
                        if sci < ci:
                            edges.append((sci, ci, dst_p.y - src_p.y))
                        elif sci > ci:
                            edges.append((ci, sci, dst_p.y - src_p.y))
    if not edges:
        return
    # Sweep columns left to right; for each column collect shifts from left
    # neighbours (move load to driver) and from right neighbours (move driver
    # to load).  Median is robust to multi-pin gates sharing a column.
    for ci in range(1, len(ordered_columns)):
        deltas = []
        for left, right, delta in edges:
            if right == ci:
                deltas.append(delta)
            elif left == ci:
                deltas.append(-delta)
        if not deltas:
            continue
        deltas.sort()
        mid = len(deltas) // 2
        dy = deltas[mid] if len(deltas) % 2 else (deltas[mid - 1] + deltas[mid]) / 2.0
        if abs(dy) < 1e-6:
            continue
        for block in ordered_columns[ci]:
            for ref in block.refs:
                pose = arr.poses.get(ref)
                if pose is not None:
                    pose["y"] = round(float(pose["y"]) + dy, 6)
            rect = arr.block_rects.get(block.bid)
            if rect is not None:
                arr.block_rects[block.bid] = Rect(rect.x0, rect.y0 + dy,
                                                  rect.x1, rect.y1 + dy)
        # Recompute this column's pin points for subsequent edges.
        for block in ordered_columns[ci]:
            pins_by_bid[block.bid] = _block_pin_nets(arr, block, graph, config)
    if arr.block_rects:
        arr.content = Rect(min(r.x0 for r in arr.block_rects.values()),
                           min(r.y0 for r in arr.block_rects.values()),
                           max(r.x1 for r in arr.block_rects.values()),
                           max(r.y1 for r in arr.block_rects.values()))


def _layout_columns(ordered_columns: list[list[Block]],
                    layouts: Mapping[str, Layout],
                    graph: DesignGraph, config: Mapping[str, Any],
                    gap_x: float | None = None) -> Arrangement | None:
    """Place pre-grouped gate columns left-to-right, centred vertically."""
    gap = float(config["gap"])
    gx = gap if gap_x is None else float(gap_x)
    page_h = float(config["page"]["h"])
    max_h = (page_h + float(config.get("page_tolerance", 0.5))
             - 2.0 * (float(config["margin"])
                      + float(config["rail_band"])
                      + float(config.get("edge_clearance", 0.0))))

    def inverter_extra(members: list[Block], max_members: int) -> float:
        inverter_column = all(
            all(str(graph.components.get(ref).kind if graph.components.get(ref) else '')
                in ('NOT', 'BUFFER', 'TRI', 'SCHMITT') for ref in block.refs)
            for block in members)
        return (0.5 if inverter_column and len(members) >= 2
                and len(members) * 2 <= max_members
                and max_members >= 4 else 0.0)

    poses: dict[str, dict[str, Any]] = {}
    rects: dict[str, Rect] = {}
    row_of: dict[str, int] = {}
    cursor_x = 0.0
    max_members = max((len(m) for m in ordered_columns), default=1)
    # Compact tall gate columns by shrinking only their vertical gap (never
    # the horizontal channel that carries inter-column routing).
    gap_v = gap
    for _ in range(40):
        worst = 0.0
        for members in ordered_columns:
            if not members:
                continue
            cg = gap_v + inverter_extra(members, max_members)
            total = (sum(layouts[b.bid].bbox.height for b in members)
                     + cg * (len(members) - 1))
            worst = max(worst, total)
        if worst <= max_h + 1e-9 or gap_v <= 0.15:
            break
        gap_v = max(0.15, round(gap_v - 0.1, 6))
    for column_index, members in enumerate(ordered_columns):
        if not members:
            continue
        column_w = max(layouts[block.bid].bbox.width for block in members)
        col_gap = gap_v + inverter_extra(members, max_members)
        total_h = (sum(layouts[block.bid].bbox.height for block in members)
                   + col_gap * (len(members) - 1))
        y_cursor = total_h / 2.0
        for block in members:
            layout = layouts[block.bid]
            center_y = y_cursor - layout.bbox.height / 2.0
            dx = cursor_x - layout.bbox.x0
            dy = center_y - (layout.bbox.y0 + layout.bbox.y1) / 2.0
            for ref, pose in layout.poses.items():
                poses[ref] = {"x": round(float(pose["x"]) + dx, 6),
                              "y": round(float(pose["y"]) + dy, 6),
                              "rot": int(pose["rot"]),
                              "mirror": int(pose["mirror"])}
            bbox = layout.bbox
            rects[block.bid] = Rect(bbox.x0 + dx, bbox.y0 + dy,
                                    bbox.x1 + dx, bbox.y1 + dy)
            row_of[block.bid] = column_index
            y_cursor -= layout.bbox.height + col_gap
        cursor_x += column_w + gx
    if not poses:
        return None
    content = Rect(min(r.x0 for r in rects.values()),
                   min(r.y0 for r in rects.values()),
                   max(r.x1 for r in rects.values()),
                   max(r.y1 for r in rects.values()))
    arr = Arrangement(poses=poses, content=content, block_rects=rects,
                      rows=[[block.bid for block in members]
                            for members in ordered_columns],
                      row_of=row_of)
    _align_column_pins(arr, ordered_columns, graph, config)
    return arr


def _barycentric_order(columns: list[list[Block]],
                       blocks: list[Block],
                       graph: DesignGraph) -> list[list[Block]]:
    """Order gates inside each column by neighbour barycenter (2 sweeps).

    Stable ordering by bid ignores which input signals come from which y row;
    sorting by the average row of connected gates in the neighbouring columns
    removes most avoidable crossings (e.g. comparator GT/LT branches crossing
    XNOR/EQ branches).
    """
    if not columns:
        return columns
    col_of: dict[str, int] = {}
    pos: dict[str, float] = {}
    for ci, members in enumerate(columns):
        for idx, block in enumerate(members):
            col_of[block.bid] = ci
            pos[block.bid] = float(idx)
    # Build neighbour map around shared signal nets.
    net_blocks: dict[str, set[str]] = {}
    for block in blocks:
        for ref in block.refs:
            for _pin, net in graph.pins.get(ref, {}).items():
                if graph.is_rail(net):
                    continue
                net_blocks.setdefault(net, set()).add(block.bid)
    neighbours: dict[str, set[str]] = {b.bid: set() for b in blocks}
    for bids in net_blocks.values():
        for a in bids:
            for b in bids:
                if a != b:
                    neighbours[a].add(b)
    ordered = [list(m) for m in columns]
    for sweep in range(2):
        rng = range(1, len(ordered)) if sweep == 0 else range(len(ordered) - 2, -1, -1)
        for ci in rng:
            ref_ci = ci - 1 if sweep == 0 else ci + 1
            def key(block: Block) -> tuple[float, int, str]:
                ys = [pos[n] for n in neighbours[block.bid]
                      if col_of.get(n) == ref_ci]
                bary = sum(ys) / len(ys) if ys else pos[block.bid]
                return (bary, int(col_of.get(block.bid, 0)), block.bid)
            ordered[ci] = sorted(ordered[ci], key=key)
            for idx, block in enumerate(ordered[ci]):
                pos[block.bid] = float(idx)
    return ordered


def _arrange_digital_columns(blocks: list[Block],
                             layouts: Mapping[str, Layout],
                             graph: DesignGraph, flow: FlowInfo,
                             config: Mapping[str, Any]) -> Arrangement | None:
    """纯数字页：尝试多组门级列候选并择优。

    候选包括：自然最长路列（输出门只要求在前驱之后，不一定去最右列）、
    输出门强制末列、反向汇点列；每组先做列内重心排序，再用较宽的列间
    通道（给多分支输入留平行走线空间）和引脚 y 对齐。评分同时考虑
    线长、交叉数和输入端口跨距，避免为了“输出靠边”把输出门拉到最右列
    而导致输入线横穿整图（旧版 D36 的根因）。
    """
    if len(blocks) < 4:
        return None
    if any(block.kind not in ("gate", "inverter_chain") for block in blocks):
        return None
    stage = _digital_stage(blocks, graph)
    _ins, _outs, _preds, _succs = _digital_edges(blocks, graph)
    output_port_nets = {net for net, ports in graph.ports.items()
                        if ports and not graph.is_rail(net)}

    def natural_column_map() -> dict[str, int]:
        col: dict[str, int] = {}
        for block in blocks:
            flow_column = min(int(flow.rank(ref)) for ref in block.refs)
            col[block.bid] = max(flow_column, int(stage.get(block.bid, 0)))
        return col

    def forced_output_column_map(base: dict[str, int]) -> dict[str, int]:
        col = dict(base)
        if output_port_nets and col:
            last_col = max(col.values())
            for block in blocks:
                if _outs[block.bid] & output_port_nets:
                    col[block.bid] = last_col
        return col

    def columns_from_map(col_map: dict[str, int]) -> list[list[Block]]:
        values = sorted(set(col_map.values()))
        compact = {value: index for index, value in enumerate(values)}
        groups: dict[int, list[Block]] = {}
        for block in sorted(blocks, key=lambda b: (compact[col_map[b.bid]], b.bid)):
            groups.setdefault(compact[col_map[block.bid]], []).append(block)
        return [groups[i] for i in range(len(groups))]

    candidates: list[list[list[Block]]] = []
    seen: set[tuple[tuple[str, ...], ...]] = set()

    def add_candidate(cols: list[list[Block]]) -> None:
        if not cols:
            return
        bary = _barycentric_order(cols, blocks, graph)
        sig = tuple(tuple(b.bid for b in col) for col in bary)
        if sig not in seen:
            seen.add(sig)
            candidates.append(bary)
        # Also keep the plain bid-ordered variant; barycentric can tie in
        # symmetric pages where stable order gives a cleaner bus grid.
        sig2 = tuple(tuple(b.bid for b in col) for col in cols)
        if sig2 not in seen:
            seen.add(sig2)
            candidates.append(cols)

    base_cols = columns_from_map(natural_column_map())
    add_candidate(base_cols)
    add_candidate(columns_from_map(forced_output_column_map(natural_column_map())))
    alt_columns = _reverse_stage_columns(blocks, graph, layouts,
                                          float(config["gap"]), config)
    if alt_columns is not None:
        add_candidate(alt_columns)
    # Textbook input-conditioning column: pull primary-input inverters/NOTs
    # into their own left column so XNOR/AND/etc. do not share rows with a
    # tall stack of inverters (this cuts comparator page height nearly in
    # half and keeps inverted-signal traces local to their consumers).
    primary_inverters: set[str] = set()
    for block in blocks:
        if len(block.refs) != 1:
            continue
        ref = block.refs[0]
        comp = graph.components.get(ref)
        if comp is None or str(comp.kind) not in ("NOT", "BUFFER", "TRI", "SCHMITT"):
            continue
        ins = {net for pin, net in graph.pins.get(ref, {}).items()
               if pin.startswith("in")}
        if ins and not any(src in {b.bid for b in blocks if b.bid != block.bid}
                           for net in ins
                           for src, _p in graph.net_pins.get(net, [])
                           if src in {b.refs[0] for b in blocks
                                      if b.bid != block.bid}):
            primary_inverters.add(block.bid)
    if primary_inverters and len(primary_inverters) < len(blocks):
        ext: dict[str, int] = {}
        for block in blocks:
            if block.bid in primary_inverters:
                ext[block.bid] = 0
            else:
                ext[block.bid] = 1 + int(stage.get(block.bid, 0))
        add_candidate(columns_from_map(ext))
    if not candidates:
        return None

    from .cost import page_cost, score
    output_nets = {
        str(net)
        for pins in graph.pins.values()
        for pin, net in pins.items()
        if pin == "out" or pin.startswith("out")
    }
    ref_to_bid = {ref: block.bid for block in blocks for ref in block.refs}

    def input_port_span(arr: Arrangement) -> float:
        total = 0.0
        for net, ports in graph.ports.items():
            if not ports or net in output_nets or graph.is_rail(net):
                continue
            xs = []
            for ref, _pin in graph.net_pins.get(net, []):
                bid = ref_to_bid.get(ref)
                rect = arr.block_rects.get(bid) if bid else None
                if rect is not None:
                    xs.append((rect.x0 + rect.x1) / 2.0)
            if xs:
                total += max(xs) - arr.content.x0
        return total

    def _score(arr: Arrangement) -> float:
        cost = page_cost(arr.poses, graph, config)
        cost["area"] = round(float(arr.content.width * arr.content.height), 6)
        cost["input_span"] = round(input_port_span(arr), 6)
        return (score(cost, config) + 1.5 * cost["input_span"]
                + 1.5 * float(cost.get("crossings", 0.0)))

    best: Arrangement | None = None
    best_score = float("inf")
    for cols in candidates:
        ncol = len(cols)
        gap_x = (1.8 if ncol <= 2 else 1.55 if ncol == 3
                 else 1.35 if ncol == 4 else 1.15)
        arr = _layout_columns(cols, layouts, graph, config, gap_x=gap_x)
        if arr is None:
            continue
        sc = _score(arr)
        if best is None or sc < best_score - 1e-9:
            best, best_score = arr, sc
    return best


def arrange(blocks: list[Block], layouts: Mapping[str, Layout],
            graph: DesignGraph, flow: FlowInfo,
            config: Mapping[str, Any], width_limit: float | None,
            variant: int = 0) -> Arrangement:
    """把块排成货架；variant=1 时同一层内按高度降序（减少行高浪费）。"""
    cfg = normalize_config(config)
    digital = _arrange_digital_columns(blocks, layouts, graph, flow, cfg)
    if digital is not None:
        return digital
    gap = float(cfg["gap"])
    ordered = sorted(blocks, key=lambda b: _block_rank_key(b, flow))
    if variant == 1:
        groups: dict[tuple[int, int], list[Block]] = {}
        for block in ordered:
            key = (min(int(flow.groups.get(ref, 0)) for ref in block.refs),
                   flow.rank(block.refs[0]))
            groups.setdefault(key, []).append(block)
        ordered = []
        for key in sorted(groups):
            ordered.extend(sorted(groups[key],
                                  key=lambda b: (-layouts[b.bid].bbox.height, b.bid)))
    if variant == 2:
        rows = _rows_first_fit(ordered, layouts, gap, width_limit)
    else:
        rows = _rows_by_width(ordered, layouts, gap, width_limit)
    poses: dict[str, dict[str, Any]] = {}
    rects: dict[str, Rect] = {}
    row_of: dict[str, int] = {}
    y_cursor = 0.0
    for row_index, row in enumerate(rows):
        heights = [layouts[b.bid].bbox.height for b in row]
        row_h = max(heights) if heights else 0.0
        row_center = y_cursor - row_h / 2.0
        cursor_x = 0.0
        for block in row:
            layout = layouts[block.bid]
            dx = cursor_x - layout.bbox.x0
            dy = row_center - (layout.bbox.y0 + layout.bbox.y1) / 2.0
            for ref, pose in layout.poses.items():
                poses[ref] = {"x": round(float(pose["x"]) + dx, 6),
                              "y": round(float(pose["y"]) + dy, 6),
                              "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}
            bbox = layout.bbox
            rects[block.bid] = Rect(bbox.x0 + dx, bbox.y0 + dy,
                                    bbox.x1 + dx, bbox.y1 + dy)
            row_of[block.bid] = row_index
            cursor_x += bbox.width + gap
        y_cursor -= row_h + gap
    if not poses:
        return Arrangement(poses={}, content=Rect(0, 0, 0, 0), block_rects={},
                           rows=[], row_of={})
    content = Rect(min(r.x0 for r in rects.values()),
                   min(r.y0 for r in rects.values()),
                   max(r.x1 for r in rects.values()),
                   max(r.y1 for r in rects.values()))
    arr = Arrangement(poses=poses, content=content, block_rects=rects,
                      rows=[[b.bid for b in row] for row in rows], row_of=row_of)
    _align_rail_blocks(arr, blocks, graph, cfg)
    return arr


__all__ = ["Arrangement", "arrange", "ordered_blocks", "rows_by_width"]