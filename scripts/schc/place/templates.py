#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 块内局部布局模板。

每个块（blocks.Block）在这里展开成一组局部 pose：
  * 串联/分压类：竖排（ladder）或横排；
  * 对地滤波：前段横放 + 末件竖放落地（L 型）；
  * 电桥：左右两列四臂 + 供电件左列；
  * 差分对：两管双列 + 集电极负载上挂 + 尾件下挂；
  * 反相器链：门横向串联；
  * 运放/单管级：有源件居中，负载/反馈环绕；
  * cluster：按外接矩形做通用货架打包（保证不重叠）。

两类关键取向都由**网络连接关系**决定，而不是拍脑袋的固定角度：
  * 串联件：让它接“来向网络”的那个引脚朝向链的进入方向（竖链朝上、横链朝左），
    因此分压器的中点、极性件（二极管/电解电容/电源）方向与网表一致；
  * 对地/对轨件：接地引脚朝下，供电引脚朝上。

本模块不写任何**符号几何字面量**：宽高与引脚位置全部从 PartShape（即
SymbolSpec）变换得到；间距只用 config（gap/grid）。局部 y 向上，块归一化为
bbox 从 (0,0) 开始。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from ..geometry import Point, Rect
from .blocks import Block
from .graph import DesignGraph, ROLE_TWO_TERMINAL, world_shape

EPS = 1e-9


@dataclass
class Layout:
    poses: dict[str, dict[str, Any]]
    bbox: Rect
    net_pins: dict[str, list[Point]] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 形状测量与取向
# ---------------------------------------------------------------------------
def _half_extents(graph: DesignGraph, ref: str, rot: int,
                  config: Mapping[str, Any]) -> tuple[float, float]:
    world = world_shape(graph.shape(ref), 0.0, 0.0, rot, 0,
                        str(config["mirror_axis"]))
    return world.bbox.width / 2.0, world.bbox.height / 2.0


def _pin_offsets(graph: DesignGraph, ref: str, rot: int, mirror: int,
                 config: Mapping[str, Any]) -> dict[str, Point]:
    world = world_shape(graph.shape(ref), 0.0, 0.0, rot, mirror,
                        str(config["mirror_axis"]))
    return world.pins


def _pick_pin(offsets: Mapping[str, Point], axis: str, side: str) -> str:
    key = (lambda item: item[1].x) if axis == "x" else (lambda item: item[1].y)
    ordered = sorted(offsets.items(), key=lambda item: (key(item), item[0]))
    return (ordered[-1] if side == "max" else ordered[0])[0]


def _facing_rot(graph: DesignGraph, ref: str, net: str, side: str,
                config: Mapping[str, Any]) -> int | None:
    """找一个 rot，使接在 net 上的那个引脚落在 side 一侧（按位移取极值）。"""
    pins = graph.pins.get(ref, {})
    names = [name for name, name_net in pins.items() if name_net == net]
    if len(names) != 1:
        return None
    name = names[0]
    axis = "y" if side in ("up", "down") else "x"
    positive = side in ("up", "right")
    best_rot: int | None = None
    best_score: float | None = None
    for rot in (0, 90, 180, 270):
        offsets = _pin_offsets(graph, ref, rot, 0, config)
        values = [p.x if axis == "x" else p.y for p in offsets.values()]
        if max(values) - min(values) < 1e-9:
            continue          # 该轴没有展开：这个 rot 无法定向
        value = offsets[name].x if axis == "x" else offsets[name].y
        score = value if positive else -value
        if best_score is None or score > best_score + EPS:
            best_rot, best_score = rot, score
    return best_rot


def _vertical_rot(graph: DesignGraph, ref: str,
                  entry_net: str | None,
                  config: Mapping[str, Any]) -> int:
    """竖放取向：地网朝下；否则来向网络朝上；再否则按两端件默认。"""
    ground_nets = sorted({net for net in graph.pins.get(ref, {}).values()
                          if graph.is_ground(net)})
    if len(ground_nets) == 1:
        rot = _facing_rot(graph, ref, ground_nets[0], "down", config)
        if rot is not None:
            return rot
    if entry_net is not None:
        rot = _facing_rot(graph, ref, entry_net, "up", config)
        if rot is not None:
            return rot
    return 270 if graph.roles.get(ref) == ROLE_TWO_TERMINAL else 0


def _horizontal_rot(graph: DesignGraph, ref: str,
                    entry_net: str | None,
                    config: Mapping[str, Any]) -> int:
    """横放取向：地网朝右；否则来向网络朝左；再否则 0。"""
    ground_nets = sorted({net for net in graph.pins.get(ref, {}).values()
                          if graph.is_ground(net)})
    if len(ground_nets) == 1:
        rot = _facing_rot(graph, ref, ground_nets[0], "right", config)
        if rot is not None:
            return rot
    if entry_net is not None:
        rot = _facing_rot(graph, ref, entry_net, "left", config)
        if rot is not None:
            return rot
    return 0


def _pose_at_pin(graph: DesignGraph, ref: str, rot: int, pin: str,
                 target: Point, config: Mapping[str, Any]) -> dict[str, Any]:
    offsets = _pin_offsets(graph, ref, rot, 0, config)
    off = offsets[pin]
    return {"x": target.x - off.x, "y": target.y - off.y,
            "rot": int(rot), "mirror": 0}


def _place(grid: dict[str, dict[str, Any]], ref: str, rot: int,
           x: float, y: float, mirror: int = 0) -> None:
    grid[ref] = {"x": float(x), "y": float(y), "rot": int(rot),
                 "mirror": int(mirror)}


def _ref_bbox(graph: DesignGraph, ref: str, pose: Mapping[str, Any],
              config: Mapping[str, Any]) -> Rect:
    return world_shape(graph.shape(ref), float(pose["x"]), float(pose["y"]),
                       int(pose["rot"]), int(pose["mirror"]),
                       str(config["mirror_axis"])).bbox


_NON_CHAIN_ROLES = ("supply", "ground_symbol", "port_symbol")


def _chain_order(block: Block) -> tuple[list[str], list[str], dict[str, str]]:
    """链块的 (顺序, 节点网, ref→来向网)；供电/地符号不属于链身。"""
    order = [ref for ref in (block.info.get("order") or block.refs)
             if block.roles.get(ref) not in _NON_CHAIN_ROLES]
    nodes = list(block.info.get("nodes") or [])
    entries = dict(block.info.get("entries") or {})
    if not entries:
        entries = {ref: nodes[index] for index, ref in enumerate(order)
                   if index < len(nodes)}
    else:
        entries = {ref: entries[ref] for ref in order if ref in entries}
    return order, nodes, entries


# ---------------------------------------------------------------------------
# 基本排布
# ---------------------------------------------------------------------------
def _stack_vertical(items: Sequence[tuple[str, str | None]], graph: DesignGraph,
                    config: Mapping[str, Any],
                    grid: dict[str, dict[str, Any]], top_y: float = 0.0,
                    x_center: float = 0.0) -> float:
    cursor = top_y
    gap = float(config["gap"])
    for ref, entry in items:
        rot = _vertical_rot(graph, ref, entry, config)
        _, hh = _half_extents(graph, ref, rot, config)
        cy = cursor - hh
        _place(grid, ref, rot, x_center, cy)
        cursor = cy - hh - gap
    return cursor + gap


def _stack_horizontal(items: Sequence[tuple[str, str | None]],
                      graph: DesignGraph, config: Mapping[str, Any],
                      grid: dict[str, dict[str, Any]], left_x: float = 0.0,
                      y_center: float = 0.0) -> float:
    cursor = left_x
    gap = float(config["gap"])
    for ref, entry in items:
        rot = _horizontal_rot(graph, ref, entry, config)
        hw, _ = _half_extents(graph, ref, rot, config)
        cx = cursor + hw
        _place(grid, ref, rot, cx, y_center)
        cursor = cx + hw + gap
    return cursor - gap


def _l_chain(block: Block, graph: DesignGraph, config: Mapping[str, Any],
             grid: dict[str, dict[str, Any]]) -> None:
    """前 n-1 件横放，末件竖放并把来向引脚对上最后一个串联引脚。"""
    order, nodes, entries = _chain_order(block)
    if len(order) == 1:
        _stack_vertical([(order[0], entries.get(order[0]))], graph, config, grid)
        return
    series, shunt = order[:-1], order[-1]
    items = [(ref, entries.get(ref)) for ref in series]
    _stack_horizontal(items, graph, config, grid, left_x=0.0, y_center=0.0)
    last = series[-1]
    last_pose = grid[last]
    last_pins = _pin_offsets(graph, last, int(last_pose["rot"]), 0, config)
    right_pin = _pick_pin(last_pins, "x", "max")
    target = Point(float(last_pose["x"]) + last_pins[right_pin].x,
                   float(last_pose["y"]) + last_pins[right_pin].y)
    entry = entries.get(shunt) or (nodes[1] if len(nodes) > 1 else None)
    rot = _vertical_rot(graph, shunt, entry, config)
    sh_offsets = _pin_offsets(graph, shunt, rot, 0, config)
    if entry is not None and len([1 for net in graph.pins.get(shunt, {}).values()
                                  if net == entry]) == 1:
        pin = [name for name, net in graph.pins[shunt].items() if net == entry][0]
    else:
        pin = _pick_pin(sh_offsets, "y", "max")
    pose = _pose_at_pin(graph, shunt, rot, pin,
                        Point(target.x, target.y - float(config["gap"])), config)
    _place(grid, shunt, rot, pose["x"], pose["y"])


def _grid_pack(refs: list[str], graph: DesignGraph, config: Mapping[str, Any],
               grid: dict[str, dict[str, Any]]) -> None:
    """通用货架打包：逐行左→右，行内顶对齐；保证 bbox 两两不重叠。"""
    gap = float(config["gap"])
    if not refs:
        return
    cols = max(1, int(len(refs) ** 0.5 + 0.999))
    rows: list[list[str]] = [refs[i:i + cols] for i in range(0, len(refs), cols)]
    y_cursor = 0.0
    for row in rows:
        heights = []
        cursor_x = 0.0
        for ref in row:
            rot = _vertical_rot(graph, ref, None, config) \
                if graph.roles.get(ref) == ROLE_TWO_TERMINAL else 0
            hw, hh = _half_extents(graph, ref, rot, config)
            heights.append(hh * 2.0)
            _place(grid, ref, rot, cursor_x + hw, y_cursor - hh)
            cursor_x += hw * 2.0 + gap
        y_cursor -= (max(heights) if heights else 0.0) + gap


def _place_supplies_left(block: Block, graph: DesignGraph,
                         config: Mapping[str, Any],
                         grid: dict[str, dict[str, Any]],
                         others: Iterable[str]) -> None:
    """把供电件竖放到内容左列，纵向居中于内容。"""
    supplies = [ref for ref in block.refs if block.roles.get(ref) == "supply"]
    if not supplies:
        return
    gap = float(config["gap"])
    boxes = [_ref_bbox(graph, ref, grid[ref], config) for ref in others
             if ref in grid]
    if not boxes:
        return
    top = max(box.y1 for box in boxes)
    bottom = min(box.y0 for box in boxes)
    x = min(box.x0 for box in boxes)
    for ref in sorted(supplies):
        rot = _vertical_rot(graph, ref, None, config)
        hw, _ = _half_extents(graph, ref, rot, config)
        x -= gap + hw * 2.0
        _place(grid, ref, rot, x + hw, (top + bottom) / 2.0)


def _terminal_rot(graph: DesignGraph, ref: str, direction: tuple[float, float],
                  config: Mapping[str, Any]) -> int:
    """单引脚符号定向：让引脚朝 direction（单位向量）一侧。"""
    pins = graph.pins.get(ref, {})
    if len(pins) != 1:
        return 0
    name = next(iter(pins))
    dx, dy = direction
    best_rot, best_score = 0, None
    for rot in (0, 90, 180, 270):
        offsets = _pin_offsets(graph, ref, rot, 0, config)
        off = offsets[name]
        score = dx * off.x + dy * off.y
        if best_score is None or score > best_score + EPS:
            best_rot, best_score = rot, score
    return best_rot


def _net_points_among(grid: Mapping[str, Mapping[str, Any]], graph: DesignGraph,
                      refs: Iterable[str], net: str,
                      config: Mapping[str, Any]) -> list[Point]:
    points: list[Point] = []
    for other in refs:
        pose = grid.get(other)
        if pose is None:
            continue
        for pin, pin_net in graph.pins.get(other, {}).items():
            if pin_net != net:
                continue
            offsets = _pin_offsets(graph, other, int(pose["rot"]),
                                   int(pose["mirror"]), config)
            if pin in offsets:
                points.append(Point(float(pose["x"]) + offsets[pin].x,
                                    float(pose["y"]) + offsets[pin].y))
    return points


def _place_terminals(block: Block, graph: DesignGraph,
                     config: Mapping[str, Any],
                     grid: dict[str, dict[str, Any]]) -> None:
    """地/端口等单端符号：地符号落到宿主最低点下方，端口符号落到左右侧。"""
    gap = float(config["gap"])
    terminals = [ref for ref in sorted(block.refs)
                 if block.roles.get(ref) in ("ground_symbol", "port_symbol")]
    if not terminals:
        return
    placed = [ref for ref in grid if ref not in terminals]
    for index, ref in enumerate(terminals):
        nets = list(graph.pins.get(ref, {}).values())
        if not nets or not placed:
            _place(grid, ref, 0, 0.0, 0.0)
            continue
        net = nets[0]
        points = _net_points_among(grid, graph, placed, net, config)
        if not points:
            _place(grid, ref, 0, 0.0, 0.0)
            continue
        pin_name = next(iter(graph.pins[ref]))
        hw, hh = _half_extents(graph, ref, 0, config)
        if block.roles.get(ref) == "ground_symbol":
            base = min(points, key=lambda p: (p.y, p.x))
            target = Point(base.x + index * (2.0 * hw + gap), base.y - gap)
            rot = _terminal_rot(graph, ref, (0.0, 1.0), config)
        else:
            boxes = [_ref_bbox(graph, other, grid[other], config) for other in placed]
            left = min(box.x0 for box in boxes)
            right = max(box.x1 for box in boxes)
            dirs = {port.direction for port in graph.ports.get(net, [])}
            y = sum(p.y for p in points) / len(points)
            if "out" in dirs and "in" not in dirs:
                target = Point(right + gap, y)
                rot = _terminal_rot(graph, ref, (-1.0, 0.0), config)
            else:
                target = Point(left - gap, y)
                rot = _terminal_rot(graph, ref, (1.0, 0.0), config)
        pose = _pose_at_pin(graph, ref, rot, pin_name, target, config)
        _place(grid, ref, rot, pose["x"], pose["y"])


def _pack_below(refs: list[str], graph: DesignGraph, config: Mapping[str, Any],
                grid: dict[str, dict[str, Any]]) -> None:
    """兜底：未落位的器件打包到内容下方（不覆盖已布局内容）。"""
    if not refs:
        return
    gap = float(config["gap"])
    temp: dict[str, dict[str, Any]] = {}
    _grid_pack(refs, graph, config, temp)
    if not temp:
        return
    boxes = [_ref_bbox(graph, ref, pose, config) for ref, pose in temp.items()]
    if grid:
        base = min(_ref_bbox(graph, ref, pose, config).y0
                   for ref, pose in grid.items())
    else:
        base = 0.0
    dy = (base - gap) - max(box.y1 for box in boxes)
    for ref, pose in temp.items():
        grid[ref] = {"x": pose["x"], "y": round(float(pose["y"]) + dy, 6),
                     "rot": pose["rot"], "mirror": pose["mirror"]}


# ---------------------------------------------------------------------------
# 各类块
# ---------------------------------------------------------------------------
def _ladder(block: Block, graph: DesignGraph,
            config: Mapping[str, Any], grid: dict[str, dict[str, Any]]) -> None:
    order, _nodes, entries = _chain_order(block)
    items = [(ref, entries.get(ref)) for ref in order]
    _stack_vertical(items, graph, config, grid, top_y=0.0)
    _place_supplies_left(block, graph, config, grid, order)


def _bridge(block: Block, graph: DesignGraph, config: Mapping[str, Any],
            grid: dict[str, dict[str, Any]]) -> None:
    gap = float(config["gap"])
    roles = block.roles
    top = block.info.get("top")
    left_tap = block.info.get("left")
    right_tap = block.info.get("right")
    left = [ref for ref, role in roles.items() if role in ("top_left", "bottom_left")]
    right = [ref for ref, role in roles.items() if role in ("top_right", "bottom_right")]
    left.sort(key=lambda r: 0 if roles.get(r) == "top_left" else 1)
    right.sort(key=lambda r: 0 if roles.get(r) == "top_right" else 1)
    left_items = [(left[0], top), (left[1], left_tap)] if len(left) == 2 else \
        [(ref, top) for ref in left]
    right_items = [(right[0], top), (right[1], right_tap)] if len(right) == 2 else \
        [(ref, top) for ref in right]
    left_hw = max((_half_extents(graph, r, _vertical_rot(graph, r, e, config),
                                 config)[0]
                   for r, e in left_items), default=0.0)
    right_hw = max((_half_extents(graph, r, _vertical_rot(graph, r, e, config),
                                  config)[0]
                    for r, e in right_items), default=0.0)
    _stack_vertical(left_items, graph, config, grid, top_y=0.0, x_center=0.0)
    _stack_vertical(right_items, graph, config, grid, top_y=0.0,
                    x_center=left_hw + gap + right_hw)
    others = [ref for ref in block.refs if roles.get(ref) != "supply"]
    _place_supplies_left(block, graph, config, grid, others)


def _diff_pair(block: Block, graph: DesignGraph, config: Mapping[str, Any],
               grid: dict[str, dict[str, Any]]) -> None:
    gap = float(config["gap"])
    roles = block.roles
    left = next(ref for ref, role in roles.items() if role == "pair_left")
    right = next(ref for ref, role in roles.items() if role == "pair_right")
    _place(grid, left, 0, 0.0, 0.0)
    lw, _ = _half_extents(graph, left, 0, config)
    rw, _ = _half_extents(graph, right, 0, config)
    x_right = lw + gap + rw
    _place(grid, right, 0, x_right, 0.0)

    for ref, side in ((left, "load_left"), (right, "load_right")):
        load = next((r for r, role in roles.items() if role == side), None)
        if load is None:
            continue
        drain_pins = [name for name, net in graph.pins[ref].items()
                      if name in ("C", "D")]
        drain_net = graph.pins[ref][drain_pins[0]] if drain_pins else None
        top_pin = _pick_pin(_pin_offsets(graph, ref, 0, 0, config), "y", "max")
        pin = _pin_offsets(graph, ref, 0, 0, config)[top_pin]
        target = Point(float(grid[ref]["x"]) + pin.x,
                       float(grid[ref]["y"]) + pin.y + gap)
        rot = _vertical_rot(graph, load, None, config)
        if drain_net is not None:
            facing = _facing_rot(graph, load, drain_net, "down", config)
            rot = facing if facing is not None else rot
        pin_name = _pin_at_side(graph, load, rot, "down", config)
        pose = _pose_at_pin(graph, load, rot, pin_name, target, config)
        _place(grid, load, rot, pose["x"], pose["y"])

    tail = next((r for r, role in roles.items() if role == "tail"), None)
    if tail is not None:
        emit_pins = [name for name, net in graph.pins[left].items()
                     if name in ("E", "S")]
        tail_net = graph.pins[left][emit_pins[0]] if emit_pins else None
        p1 = _pin_offsets(graph, left, 0, 0, config)[
            _pick_pin(_pin_offsets(graph, left, 0, 0, config), "y", "min")]
        p2 = _pin_offsets(graph, right, 0, 0, config)[
            _pick_pin(_pin_offsets(graph, right, 0, 0, config), "y", "min")]
        y_min = min(float(grid[left]["y"]) + p1.y, float(grid[right]["y"]) + p2.y)
        x_mid = (float(grid[left]["x"]) + p1.x + float(grid[right]["x"]) + p2.x) / 2.0
        rot = _vertical_rot(graph, tail, None, config)
        if tail_net is not None:
            facing = _facing_rot(graph, tail, tail_net, "up", config)
            rot = facing if facing is not None else rot
        top_pin = _pin_at_side(graph, tail, rot, "up", config)
        pose = _pose_at_pin(graph, tail, rot, top_pin,
                            Point(x_mid, y_min - gap), config)
        _place(grid, tail, rot, pose["x"], pose["y"])

    others = [ref for ref in block.refs if roles.get(ref) != "supply"]
    _place_supplies_left(block, graph, config, grid, others)


def _pin_at_side(graph: DesignGraph, ref: str, rot: int, side: str,
                 config: Mapping[str, Any]) -> str:
    offsets = _pin_offsets(graph, ref, rot, 0, config)
    return _pick_pin(offsets, "y" if side in ("up", "down") else "x",
                     "max" if side in ("up", "right") else "min")


def _gate_chain(block: Block, graph: DesignGraph, config: Mapping[str, Any],
                grid: dict[str, dict[str, Any]]) -> None:
    order = list(block.info.get("order") or block.refs)
    _stack_horizontal([(ref, None) for ref in order], graph, config, grid)


def _amp_stage(block: Block, graph: DesignGraph, config: Mapping[str, Any],
               grid: dict[str, dict[str, Any]]) -> None:
    gap = float(config["gap"])
    roles = block.roles
    active = next(ref for ref, role in roles.items() if role == "active")
    _place(grid, active, 0, 0.0, 0.0)
    load = next((r for r, role in roles.items() if role == "load"), None)
    if load is not None:
        drain_pins = [name for name, net in graph.pins[active].items()
                      if name in ("C", "D")]
        drain_net = graph.pins[active][drain_pins[0]] if drain_pins else None
        pin = _pin_offsets(graph, active, 0, 0, config)[
            _pick_pin(_pin_offsets(graph, active, 0, 0, config), "y", "max")]
        target = Point(pin.x, pin.y + gap)
        rot = _vertical_rot(graph, load, None, config)
        if drain_net is not None:
            facing = _facing_rot(graph, load, drain_net, "down", config)
            rot = facing if facing is not None else rot
        pin_name = _pin_at_side(graph, load, rot, "down", config)
        pose = _pose_at_pin(graph, load, rot, pin_name, target, config)
        _place(grid, load, rot, pose["x"], pose["y"])
    leg = next((r for r, role in roles.items() if role == "leg"), None)
    if leg is not None:
        emit_pins = [name for name, net in graph.pins[active].items()
                     if name in ("E", "S")]
        emit_net = graph.pins[active][emit_pins[0]] if emit_pins else None
        pin = _pin_offsets(graph, active, 0, 0, config)[
            _pick_pin(_pin_offsets(graph, active, 0, 0, config), "y", "min")]
        target = Point(pin.x, pin.y - gap)
        rot = _vertical_rot(graph, leg, None, config)
        if emit_net is not None:
            facing = _facing_rot(graph, leg, emit_net, "up", config)
            rot = facing if facing is not None else rot
        pin_name = _pin_at_side(graph, leg, rot, "up", config)
        pose = _pose_at_pin(graph, leg, rot, pin_name, target, config)
        _place(grid, leg, rot, pose["x"], pose["y"])


def _bjt_ce_amp(block: Block, graph: DesignGraph,
                config: Mapping[str, Any],
                grid: dict[str, dict[str, Any]]) -> None:
    """Textbook single-stage common-emitter layout.

    One rigid textbook block: VCC rail on top, ground rail below, the bias
    divider on the input/base side, the transistor in the middle, the output
    coupling/load branch on the right, and the emitter leg (with optional
    bypass capacitor) below the device.  Keeping the whole stage in one block
    prevents the generic chain packer from scattering R1/R2, C1/C2, CE and RL
    into unrelated rows.
    """
    roles = block.roles
    active = next(ref for ref, role in roles.items() if role == "active")
    # Keep the transistor upright; all other coordinates are relative to it.
    _place(grid, active, 0, 0.0, 0.0)
    rc = next((ref for ref, role in roles.items()
               if role == "collector_load"), None)
    if rc is not None:
        _place(grid, rc, 270, 0.0, 1.9)
    lower = next((ref for ref, role in roles.items()
                  if role == "lower_bias"), None)
    upper = next((ref for ref, role in roles.items()
                  if role == "upper_bias"), None)
    # Fixed-bias stages have no lower divider leg: align the single base
    # resistor with the input capacitor's right-hand escape column so its
    # vertical lead lands straight on the base wire (no equal-cost dogleg).
    bias_x = -1.7 if lower is not None else -2.3
    if upper is not None:
        _place(grid, upper, 270, bias_x, 1.6)
    if lower is not None:
        _place(grid, lower, 270, bias_x, -1.7)
    c_in = next((ref for ref, role in roles.items()
                 if role == "input_cap"), None)
    if c_in is not None:
        _place(grid, c_in, 0, -3.3, 0.0)
    re = next((ref for ref, role in roles.items()
               if role == "emitter_leg"), None)
    if re is not None:
        _place(grid, re, 270, 0.0, -1.7)
    ce = next((ref for ref, role in roles.items()
               if role == "emitter_bypass"), None)
    if ce is not None:
        _place(grid, ce, 270, 1.5, -1.7)
    c_out = next((ref for ref, role in roles.items()
                  if role == "output_cap"), None)
    if c_out is not None:
        _place(grid, c_out, 0, 2.6, 0.9)
    load = next((ref for ref, role in roles.items()
                 if role == "load"), None)
    if load is not None:
        _place(grid, load, 270, 3.5, -1.0)


def _opamp_stage(block: Block, graph: DesignGraph, config: Mapping[str, Any],
                 grid: dict[str, dict[str, Any]]) -> None:
    gap = float(config["gap"])
    opamp = next(ref for ref, role in block.roles.items() if role == "opamp")
    _place(grid, opamp, 0, 0.0, 0.0)
    opamp_box = _ref_bbox(graph, opamp, grid[opamp], config)
    opamp_nets = set(graph.pins.get(opamp, {}).values())
    out_net = graph.pins.get(opamp, {}).get("out")
    in_nets = {net for pin, net in graph.pins.get(opamp, {}).items()
               if pin.startswith("in")}
    feedback: list[str] = []
    inputs: list[str] = []
    for ref in sorted(r for r, role in block.roles.items() if role == "feedback"):
        nets = {net for _, net in graph.pins.get(ref, {}).items()}
        if out_net is not None and out_net in nets and nets & in_nets:
            feedback.append(ref)
        else:
            inputs.append(ref)
    cursor_x = opamp_box.x0
    for ref in feedback:
        rot = _horizontal_rot(graph, ref, None, config)
        hw, hh = _half_extents(graph, ref, rot, config)
        _place(grid, ref, rot, cursor_x + hw, opamp_box.y1 + gap + hh)
        cursor_x += hw * 2.0 + gap
    # 输入侧件（反馈网络里的串/并件）竖直成列，避免多件共用同一锚点重叠
    if inputs:
        anchor_y = opamp_box.center.y
        target = sorted({net for ref in inputs
                         for _, net in graph.pins.get(ref, {}).items()} & opamp_nets)
        if target:
            for pin, net in graph.pins.get(opamp, {}).items():
                if net == target[0]:
                    offsets = _pin_offsets(graph, opamp,
                                           int(grid[opamp]["rot"]), 0, config)
                    anchor_y = float(grid[opamp]["y"]) + offsets[pin].y
                    break
        entries = []
        for ref in inputs:
            rot = _horizontal_rot(graph, ref, None, config)
            hw, hh = _half_extents(graph, ref, rot, config)
            entries.append((ref, rot, hw, hh))
        total = sum(2.0 * item[3] for item in entries) + gap * (len(entries) - 1)
        cursor = anchor_y + total / 2.0
        edge_x = opamp_box.x0 - gap
        for ref, rot, hw, hh in entries:
            cy = cursor - hh
            _place(grid, ref, rot, edge_x - hw, cy)
            cursor = cy - hh - gap


# ---------------------------------------------------------------------------
# 归一化 + 入口
# ---------------------------------------------------------------------------
def _normalize(grid: dict[str, dict[str, Any]], graph: DesignGraph,
               config: Mapping[str, Any]) -> Layout:
    if not grid:
        raise ValueError("empty block layout")
    boxes = {ref: _ref_bbox(graph, ref, pose, config)
             for ref, pose in grid.items()}
    x0 = min(box.x0 for box in boxes.values())
    y0 = min(box.y0 for box in boxes.values())
    poses: dict[str, dict[str, Any]] = {}
    for ref, pose in grid.items():
        poses[ref] = {"x": round(float(pose["x"]) - x0, 6),
                      "y": round(float(pose["y"]) - y0, 6),
                      "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}
    net_pins: dict[str, list[Point]] = {}
    for ref, pose in poses.items():
        world = world_shape(graph.shape(ref), float(pose["x"]),
                            float(pose["y"]), int(pose["rot"]),
                            int(pose["mirror"]), str(config["mirror_axis"]))
        for pin, net in sorted(graph.pins.get(ref, {}).items()):
            point = world.pins.get(pin)
            if point is not None:
                net_pins.setdefault(net, []).append(point)
    boxes = {ref: _ref_bbox(graph, ref, pose, config) for ref, pose in poses.items()}
    bbox = Rect(min(b.x0 for b in boxes.values()), min(b.y0 for b in boxes.values()),
                max(b.x1 for b in boxes.values()), max(b.y1 for b in boxes.values()))
    return Layout(poses=poses, bbox=bbox, net_pins=net_pins)


def compose(block: Block, graph: DesignGraph,
            config: Mapping[str, Any]) -> Layout:
    """把一个块展开成局部布局。"""
    grid: dict[str, dict[str, Any]] = {}
    kind = block.kind
    if kind in ("inverter_chain", "gate"):
        _gate_chain(block, graph, config, grid)
    elif kind == "bridge" and sum(1 for role in block.roles.values()
                                   if role in ("top_left", "bottom_left")) >= 2 \
            and sum(1 for role in block.roles.values()
                    if role in ("top_right", "bottom_right")) >= 2:
        _bridge(block, graph, config, grid)
    elif (kind == "diff_pair"
          and "pair_left" in block.roles and "pair_right" in block.roles):
        _diff_pair(block, graph, config, grid)
    elif kind in ("current_mirror", "matched_pair"):
        pairs = [ref for ref, role in block.roles.items()
                 if role in ("mirror_left", "mirror_right", "pair_left", "pair_right")]
        pairs.sort()
        if len(pairs) >= 2:
            _stack_horizontal([(ref, None) for ref in pairs], graph, config, grid)
            _place_supplies_left(block, graph, config, grid, pairs)
        else:
            _grid_pack(list(block.refs), graph, config, grid)
    elif kind == "opamp_stage" and "opamp" in block.roles.values():
        _opamp_stage(block, graph, config, grid)
        others = [ref for ref, role in block.roles.items()
                  if role in ("opamp", "feedback")]
        _place_supplies_left(block, graph, config, grid, others)
    elif kind == "amp_stage" and "active" in block.roles.values():
        _amp_stage(block, graph, config, grid)
        others = [ref for ref, role in block.roles.items()
                  if role in ("active", "load", "leg")]
        _place_supplies_left(block, graph, config, grid, others)
    elif kind == "bjt_ce_amp" and "active" in block.roles.values():
        _bjt_ce_amp(block, graph, config, grid)
    elif kind == "rail_chain":
        _ladder(block, graph, config, grid)
    elif kind == "shunt_chain":
        _l_chain(block, graph, config, grid)
        others = [ref for ref in block.refs if block.roles.get(ref) != "supply"]
        _place_supplies_left(block, graph, config, grid, others)
    elif kind == "series_chain":
        order, _nodes, entries = _chain_order(block)
        _stack_horizontal([(ref, entries.get(ref)) for ref in order],
                          graph, config, grid)
    elif kind == "supply":
        ref = block.refs[0]
        nets = {net for _, net in graph.pins[ref].items()}
        if len(nets) == 2 and all(graph.is_rail(n) for n in nets):
            _place(grid, ref, _vertical_rot(graph, ref, None, config), 0.0, 0.0)
        else:
            _place(grid, ref, _horizontal_rot(graph, ref, None, config), 0.0, 0.0)
    elif kind == "cluster":
        _grid_pack(list(block.info.get("order") or block.refs), graph, config, grid)
    elif kind == "terminal":
        pass  # 由 _place_terminals 兜底
    else:
        _grid_pack(list(block.refs), graph, config, grid)
    # 公共收尾：地/端口符号吸附 + 任何未落位器件的兜底打包
    _place_terminals(block, graph, config, grid)
    missing = [ref for ref in block.refs if ref not in grid]
    _pack_below(missing, graph, config, grid)
    return _normalize(grid, graph, config)


__all__ = ["Layout", "compose"]